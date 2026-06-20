"""语义层门面(Source of Truth)。

对上层(Agent / MCP)暴露稳定 API:list_metrics / get_dimensions / compile。
内部委托 MetricCompiler 做确定性编译。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from data_agent.semantic.compiler import MetricCompiler
from data_agent.semantic.models import MDL, Metric
from data_agent.types import MetricSelect, UserContext


class SemanticLayer:
    def __init__(self, mdl: MDL, dialect: str = "duckdb"):
        self.mdl = mdl
        self.dialect = dialect
        self.compiler = MetricCompiler(mdl, dialect=dialect)

    @classmethod
    def from_file(cls, path: str | Path, dialect: str = "duckdb") -> "SemanticLayer":
        return cls(MDL.load(path), dialect=dialect)

    # ---- discovery ----
    def list_metrics(self) -> list[dict]:
        return [
            {
                "name": m.name,
                "display_name": m.display_name or m.name,
                "base_model": m.base_model,
                "description": m.description,
                "dimensions": m.dimensions,
            }
            for m in self.mdl.metrics
        ]

    def get_metric(self, name: str) -> Optional[Metric]:
        return self.mdl.metric(name)

    def get_dimensions(self, metric: str) -> list[str]:
        m = self.mdl.metric(metric)
        return list(m.dimensions) if m else []

    def list_models(self) -> list[dict]:
        return [
            {
                "name": m.name,
                "table": m.table_reference.qualified,
                "columns": [
                    {"name": c.name, "type": c.type, "comment": c.comment}
                    for c in m.columns
                ],
                "primary_key": m.primary_key,
            }
            for m in self.mdl.models
        ]

    # ---- compile(确定性 metric → SQL) ----
    def compile_metric_select(
        self,
        select: MetricSelect,
        *,
        rbac_filters: Optional[list[str]] = None,
        row_limit: Optional[int] = None,
        dialect: Optional[str] = None,
    ) -> str:
        return self.compiler.compile(
            select,
            dialect=dialect,
            rbac_filters=rbac_filters,
            row_limit=row_limit,
        )

    def logical_table_for(self, model_name: str) -> Optional[str]:
        m = self.mdl.model(model_name)
        return m.table_reference.qualified if m else None
