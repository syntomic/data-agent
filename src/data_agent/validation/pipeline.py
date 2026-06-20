"""验证/执行闸门编排:static → dry-run(EXPLAIN+cost)→ sandbox → sanity。

任何闸门 fatal 失败即短路返回(ValidationResult.ok = False),交给 Agent 的
Repair 节点处理。成功则返回 QueryResult。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from data_agent.config import Settings
from data_agent.execution.warehouse import QueryTimeout, Warehouse
from data_agent.types import (
    QueryResult,
    ValidationIssue,
    ValidationResult,
    ValidationStage,
)
from data_agent.validation.catalog import Catalog
from data_agent.validation.sanity import sanity_check
from data_agent.validation.static_check import static_check


@dataclass
class GateOutcome:
    validation: ValidationResult
    result: Optional[QueryResult] = None
    compiled_sql: Optional[str] = None


class ValidationPipeline:
    def __init__(
        self,
        warehouse: Warehouse,
        *,
        catalog: Optional[Catalog] = None,
        settings: Optional[Settings] = None,
    ):
        self.wh = warehouse
        self.catalog = catalog
        self.settings = settings or Settings()

    def run(
        self,
        sql: str,
        *,
        read_dialect: str = "duckdb",
        expect_rows: bool = True,
        execute: bool = True,
    ) -> GateOutcome:
        s = self.settings

        # --- 闸门 1:静态 ---
        vr, compiled = static_check(
            sql,
            catalog=self.catalog,
            settings=s,
            read_dialect=read_dialect,
            target_dialect=s.dialect,
        )
        if not vr.ok:
            return GateOutcome(validation=vr, compiled_sql=compiled)

        run_sql = compiled or sql

        # --- 闸门 2:dry-run / EXPLAIN + cost ---
        try:
            vr.explain = self.wh.explain(run_sql)
        except Exception as e:  # noqa: BLE001
            vr.add(
                ValidationIssue(
                    stage=ValidationStage.DRY_RUN,
                    code="explain_failed",
                    message=f"EXPLAIN 失败,SQL 不可执行: {e}",
                )
            )
            return GateOutcome(validation=vr, compiled_sql=compiled)

        cost = self.wh.estimate_cost(run_sql)
        vr.estimated_cost = cost
        if cost is not None and cost > s.cost_threshold:
            vr.add(
                ValidationIssue(
                    stage=ValidationStage.DRY_RUN,
                    code="cost_exceeded",
                    message=f"估算扫描量 {cost:.0f} 超阈值 {s.cost_threshold:.0f}",
                )
            )
            return GateOutcome(validation=vr, compiled_sql=compiled)

        if not execute:
            return GateOutcome(validation=vr, compiled_sql=compiled)

        # --- 闸门 3:sandbox 执行(LIMIT + timeout)---
        try:
            result = self.wh.execute(
                run_sql,
                limit=s.sandbox_row_limit,
                timeout_s=s.sandbox_timeout_s,
            )
        except QueryTimeout as e:
            vr.add(
                ValidationIssue(
                    stage=ValidationStage.DRY_RUN,
                    code="timeout",
                    message=str(e),
                )
            )
            return GateOutcome(validation=vr, compiled_sql=compiled)
        except Exception as e:  # noqa: BLE001
            vr.add(
                ValidationIssue(
                    stage=ValidationStage.DRY_RUN,
                    code="exec_error",
                    message=f"执行失败: {e}",
                )
            )
            return GateOutcome(validation=vr, compiled_sql=compiled)

        # --- 闸门 4:结果合理性 ---
        svr = sanity_check(result, settings=s, expect_rows=expect_rows)
        for iss in svr.issues:
            vr.add(iss)

        return GateOutcome(validation=vr, result=result, compiled_sql=compiled)
