"""Eval harness:execution accuracy 回归(README §5)。

EX 比 SQL 字面匹配可信:同一问题可有多种正确 SQL。做法:在同一份 seed 数据上执行
agent 结果与 gold SQL,按"结果集合相等"(order-insensitive、数值容差)判定。
还覆盖意图/澄清类断言。可进 CI:EX 掉了就卡发布。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from data_agent.agent.graph import DataAgent
from data_agent.execution.warehouse import Warehouse
from data_agent.types import QueryResult, UserContext


def _normalize_cell(v: Any) -> Any:
    if isinstance(v, (Decimal, float)):
        return round(float(v), 2)
    return v


def _result_to_multiset(result: QueryResult) -> list[tuple]:
    rows = [tuple(_normalize_cell(c) for c in r) for r in result.rows]
    return sorted(rows, key=lambda t: tuple(str(x) for x in t))


def results_match(a: QueryResult, b: QueryResult) -> bool:
    """列顺序/名字无关,比较行值多重集合(数值容差 0.01)。"""
    if a.row_count != b.row_count:
        return False
    return _result_to_multiset(a) == _result_to_multiset(b)


@dataclass
class CaseResult:
    id: str
    passed: bool
    reason: str = ""
    repair_count: int = 0
    route: Optional[str] = None


@dataclass
class EvalReport:
    cases: list[CaseResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.cases)

    @property
    def passed(self) -> int:
        return sum(1 for c in self.cases if c.passed)

    @property
    def execution_accuracy(self) -> float:
        return self.passed / self.total if self.total else 0.0

    def summary(self) -> str:
        lines = [f"Execution Accuracy: {self.passed}/{self.total} = {self.execution_accuracy:.1%}", ""]
        for c in self.cases:
            mark = "✅" if c.passed else "❌"
            extra = f" (repair={c.repair_count}, route={c.route})" if c.route else ""
            lines.append(f"  {mark} {c.id}{extra}{'' if c.passed else ' — ' + c.reason}")
        return "\n".join(lines)


class EvalHarness:
    def __init__(self, agent: DataAgent, warehouse: Warehouse):
        self.agent = agent
        self.wh = warehouse

    def run_file(self, path: str | Path) -> EvalReport:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return self.run_cases(data["cases"])

    def run_cases(self, cases: list[dict]) -> EvalReport:
        report = EvalReport()
        for case in cases:
            report.cases.append(self._run_case(case))
        return report

    def _run_case(self, case: dict) -> CaseResult:
        ident = case.get("identity", {"user_id": "admin", "roles": ["admin"]})
        user = UserContext(**ident)
        state = self.agent.run(case["question"], user)

        # 断言:拒答
        if "expect_intent" in case:
            ok = state.intent == case["expect_intent"]
            return CaseResult(case["id"], ok, "" if ok else f"intent={state.intent}", route=state.intent)

        # 断言:澄清
        if case.get("expect_clarification"):
            ok = bool(state.clarification)
            return CaseResult(case["id"], ok, "" if ok else "未触发澄清", route=state.intent)

        # 断言:execution accuracy
        if state.result is None:
            return CaseResult(
                case["id"], False,
                f"无结果(failed={state.failed}, reason={state.failure_reason})",
                state.repair_count, state.intent,
            )
        gold = self.wh.execute(case["gold_sql"])
        ok = results_match(state.result, gold)
        reason = "" if ok else f"结果不匹配 got={state.result.row_count}行 gold={gold.row_count}行"
        return CaseResult(case["id"], ok, reason, state.repair_count, state.intent)
