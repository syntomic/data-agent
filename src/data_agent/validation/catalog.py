"""物理 schema catalog:供静态 schema 一致性校验用。

可由 MDL(物理 tableReference)构建,也可由 warehouse information_schema 构建。
"""

from __future__ import annotations

from data_agent.semantic.models import MDL


class Catalog:
    def __init__(self, tables: dict[str, set[str]]):
        # key 一律小写 "schema.table";value 为小写列名集合
        self.tables = {k.lower(): {c.lower() for c in v} for k, v in tables.items()}

    def has_table(self, fqn: str) -> bool:
        return self._norm(fqn) in self.tables

    def has_column(self, fqn: str, column: str) -> bool:
        t = self.tables.get(self._norm(fqn))
        return t is not None and column.lower() in t

    def resolve(self, name: str) -> str | None:
        """按后缀匹配 table 名(允许只给 table 不给 schema)。"""
        n = self._norm(name)
        if n in self.tables:
            return n
        cands = [k for k in self.tables if k.endswith("." + n) or k == n]
        return cands[0] if len(cands) == 1 else None

    @staticmethod
    def _norm(fqn: str) -> str:
        return fqn.replace('"', "").replace("`", "").lower()

    @classmethod
    def from_mdl(cls, mdl: MDL) -> "Catalog":
        tables: dict[str, set[str]] = {}
        for m in mdl.models:
            tables[m.table_reference.qualified] = set(m.column_names)
        return cls(tables)

    @classmethod
    def from_warehouse(cls, wh) -> "Catalog":  # type: ignore[no-untyped-def]
        rows = wh.raw().execute(
            "SELECT table_schema, table_name, column_name FROM information_schema.columns"
        ).fetchall()
        tables: dict[str, set[str]] = {}
        for schema, table, col in rows:
            tables.setdefault(f"{schema}.{table}", set()).add(col)
        return cls(tables)
