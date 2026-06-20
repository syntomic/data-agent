"""FastMCP 服务:把语义层 + 执行层标准化成统一工具接口(README §3.6)。

暴露工具:
  - list_metrics / get_dimensions  (语义层 discovery)
  - query_metrics                  (确定性 metric 路径,带 identity 权限继承)
  - validate_sql                   (静态校验 + transpile)
  - execute_sql                    (沙箱执行,LIMIT/timeout,只读)

为什么值得:M 个 agent 框架 × N 个数据源 → 收敛成 M+N。换框架/换数据源不动核心。
依赖可选:`pip install data-agent[mcp]`。
"""

from __future__ import annotations

from typing import Any, Optional

from data_agent.agent.graph import build_agent
from data_agent.config import Settings
from data_agent.execution.seed import build_demo_warehouse
from data_agent.execution.warehouse import Warehouse
from data_agent.governance.rbac import AccessPolicy, PolicyEngine
from data_agent.semantic.layer import SemanticLayer
from data_agent.types import Filter, MetricSelect, UserContext
from data_agent.validation.catalog import Catalog
from data_agent.validation.pipeline import ValidationPipeline
from data_agent.validation.static_check import static_check


def build_server(
    warehouse: Optional[Warehouse] = None,
    settings: Optional[Settings] = None,
    policy: Optional[AccessPolicy] = None,
):
    from mcp.server.fastmcp import FastMCP  # lazy import

    settings = settings or Settings()
    wh = warehouse or build_demo_warehouse(settings.duckdb_path)
    semantic = SemanticLayer.from_file(settings.mdl_path, dialect=settings.dialect)
    engine = PolicyEngine(policy or AccessPolicy())
    catalog = Catalog.from_warehouse(wh)
    pipeline = ValidationPipeline(wh, catalog=catalog, settings=settings)

    mcp = FastMCP("data-agent")

    @mcp.tool()
    def list_metrics() -> list[dict]:
        """列出语义层所有已定义 metric 及其可用维度。"""
        return semantic.list_metrics()

    @mcp.tool()
    def get_dimensions(metric: str) -> list[str]:
        """获取某 metric 允许的切片维度。"""
        return semantic.get_dimensions(metric)

    @mcp.tool()
    def query_metrics(
        metrics: list[str],
        dimensions: Optional[list[str]] = None,
        filters: Optional[list[dict]] = None,
        user_id: str = "mcp_user",
        roles: Optional[list[str]] = None,
        attributes: Optional[dict[str, Any]] = None,
    ) -> dict:
        """确定性 metric 查询(metric 路径)。identity 用于权限继承(行/列/表级)。"""
        user = UserContext(user_id=user_id, roles=roles or [], attributes=attributes or {})
        select = MetricSelect(
            metrics=metrics,
            dimensions=dimensions or [],
            filters=[Filter(**f) for f in (filters or [])],
        )
        models = sorted({(semantic.get_metric(m).base_model) for m in metrics if semantic.get_metric(m)})
        engine.check_model_access(user, models)
        rbac_filters = engine.row_filters(user, models)
        sql = semantic.compile_metric_select(
            select, rbac_filters=rbac_filters, row_limit=settings.sandbox_row_limit
        )
        outcome = pipeline.run(sql)
        res = outcome.result
        return {
            "sql": sql,
            "ok": outcome.validation.ok,
            "issues": outcome.validation.fatal_messages,
            "columns": res.columns if res else [],
            "rows": res.rows if res else [],
        }

    @mcp.tool()
    def validate_sql(sql: str, dialect: str = "duckdb") -> dict:
        """静态校验 SQL(parse + lint + schema 一致性)并 transpile 到目标方言。"""
        vr, compiled = static_check(
            sql, catalog=catalog, settings=settings, target_dialect=dialect
        )
        return {"ok": vr.ok, "issues": vr.fatal_messages, "compiled": compiled}

    @mcp.tool()
    def execute_sql(
        sql: str,
        user_id: str = "mcp_user",
        limit: int = 1000,
        timeout_s: int = 30,
    ) -> dict:
        """沙箱执行只读 SQL(强制 LIMIT/timeout)。先过验证闸门再执行。"""
        outcome = pipeline.run(sql, expect_rows=False)
        if not outcome.validation.ok:
            return {"ok": False, "issues": outcome.validation.fatal_messages}
        res = outcome.result
        return {
            "ok": True,
            "columns": res.columns if res else [],
            "rows": res.rows if res else [],
            "row_count": res.row_count if res else 0,
        }

    return mcp


def main() -> None:  # pragma: no cover - 需要 mcp + stdio runtime
    server = build_server()
    server.run()


if __name__ == "__main__":  # pragma: no cover
    main()
