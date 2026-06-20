"""静态校验:sqlglot parse → schema 一致性 → lint(README §3.5 闸门 1)。

- parse:语法合法性。
- schema:引用的表/列真实存在(对照 Catalog)。
- lint:禁 SELECT *、禁裸全表扫描(强制 LIMIT 或聚合)、只读(禁 DDL/DML)。
- 同时返回 transpile 后的目标方言 SQL。
"""

from __future__ import annotations

from typing import Optional

import sqlglot
from sqlglot import exp

from data_agent.config import Settings
from data_agent.validation.catalog import Catalog
from data_agent.types import ValidationIssue, ValidationResult, ValidationStage

_FORBIDDEN = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create,
    exp.Alter, exp.TruncateTable, exp.Merge,
)


def static_check(
    sql: str,
    *,
    catalog: Optional[Catalog] = None,
    settings: Optional[Settings] = None,
    read_dialect: str = "duckdb",
    target_dialect: Optional[str] = None,
) -> tuple[ValidationResult, Optional[str]]:
    settings = settings or Settings()
    target_dialect = target_dialect or settings.dialect
    result = ValidationResult()

    def issue(code: str, msg: str, fatal: bool = True) -> None:
        result.add(ValidationIssue(stage=ValidationStage.STATIC, code=code, message=msg, fatal=fatal))

    # --- parse ---
    try:
        tree = sqlglot.parse_one(sql, read=read_dialect)
    except Exception as e:  # noqa: BLE001
        issue("parse_error", f"SQL 解析失败: {e}")
        return result, None

    # --- 只读 ---
    if isinstance(tree, _FORBIDDEN) or any(tree.find_all(*_FORBIDDEN)):
        issue("not_readonly", "只允许只读 SELECT,禁止 DDL/DML")
    if not isinstance(tree, (exp.Select, exp.Subquery, exp.Union, exp.With)):
        issue("not_select", f"顶层语句必须是 SELECT,得到 {type(tree).__name__}")

    # --- lint: SELECT * ---
    if settings.forbid_select_star and list(tree.find_all(exp.Star)):
        issue("select_star", "禁止 SELECT *(列必须显式),避免不可控宽表扫描")

    # --- lint: 强制 LIMIT 或聚合(防全表扫描)---
    if settings.require_limit:
        has_limit = tree.args.get("limit") is not None
        has_agg = bool(list(tree.find_all(exp.AggFunc))) or tree.args.get("group") is not None
        if not has_limit and not has_agg:
            issue(
                "no_limit",
                "查询既无 LIMIT 又无聚合,可能全表扫描;请加 LIMIT 或聚合",
                fatal=False,
            )

    # --- schema 一致性 ---
    if catalog is not None:
        alias_to_table: dict[str, str] = {}
        referenced: list[str] = []
        for tbl in tree.find_all(exp.Table):
            name = tbl.name
            schema = tbl.db
            fqn = f"{schema}.{name}" if schema else name
            resolved = catalog.resolve(fqn)
            if resolved is None:
                issue("unknown_table", f"引用了不存在的表: {fqn}")
                continue
            referenced.append(resolved)
            alias = tbl.alias_or_name
            alias_to_table[alias.lower()] = resolved

        for col in tree.find_all(exp.Column):
            if not col.table:
                continue  # 无表限定的列(聚合/字面)不在此校验
            tbl_ref = col.table.lower()
            resolved = alias_to_table.get(tbl_ref)
            if resolved is None:
                # 可能是 schema.table 直接限定
                continue
            if not catalog.has_column(resolved, col.name):
                issue("unknown_column", f"表 {resolved} 不存在列 {col.name}")

    # --- transpile 到目标方言 ---
    compiled: Optional[str] = None
    try:
        compiled = tree.sql(dialect=target_dialect)
    except Exception as e:  # noqa: BLE001
        issue("transpile_error", f"方言转换失败 ({target_dialect}): {e}", fatal=False)
        compiled = sql

    return result, compiled


def referenced_columns(sql: str, read_dialect: str = "duckdb") -> list[tuple[str, str]]:
    """抽取 (alias/table, column) 引用,供列级 RBAC 检查。"""
    tree = sqlglot.parse_one(sql, read=read_dialect)
    out = []
    for col in tree.find_all(exp.Column):
        if col.table:
            out.append((col.table, col.name))
    return out
