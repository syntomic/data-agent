"""Metric 编译器:metric-select → 确定性 SQL(README §2 metric 路径)。

同一问题永远编译成同一 SQL —— 口径、join、过滤全部收敛到语义层一处。
基于 sqlglot 的 AST 构建,保证列限定正确、可跨方言 transpile。

关键设计:
- 多个 metric 可能有不同口径过滤 → 用 `agg FILTER (WHERE ...)` 折叠进聚合,
  这样不同口径的 metric 能放进同一条 GROUP BY 查询(sqlglot 会按方言 transpile
  成 FILTER 或 CASE WHEN)。
- 维度支持时间粒度 `col__grain`、跨模型 `Model.col`、本模型 `col` 三种引用。
- RBAC 行级过滤在编译期注入 WHERE —— 未授权数据根本不会被读取(compile-time 强制)。
"""

from __future__ import annotations

from typing import Optional

import sqlglot
from sqlglot import exp

from data_agent.semantic.models import MDL, Metric, Model
from data_agent.types import Filter, FilterOp, MetricSelect

_TIME_GRAINS = {"year", "quarter", "month", "week", "day", "hour", "date"}


class CompileError(ValueError):
    """metric-select 无法编译(口径/维度非法、跨模型无 join 路径等)。"""


def _safe_alias(field: str) -> str:
    return field.replace(".", "_").replace("__", "_")


def _qualify_bare_columns(node: exp.Expression, alias: str) -> exp.Expression:
    """把表达式里未限定的列绑定到给定别名;已限定的统一 quote 以匹配别名。"""
    for col in node.find_all(exp.Column):
        if not col.table:
            col.set("table", exp.to_identifier(alias, quoted=True))
        else:
            col.set("table", exp.to_identifier(col.table, quoted=True))
    return node


class MetricCompiler:
    def __init__(self, mdl: MDL, dialect: str = "duckdb"):
        self.mdl = mdl
        self.dialect = dialect

    # ------------------------------------------------------------------ #
    def compile(
        self,
        select: MetricSelect,
        *,
        dialect: Optional[str] = None,
        rbac_filters: Optional[list[str]] = None,
        row_limit: Optional[int] = None,
    ) -> str:
        dialect = dialect or self.dialect
        if not select.metrics:
            raise CompileError("metric-select 必须至少包含一个 metric")

        metrics = [self._get_metric(m) for m in select.metrics]
        base_name = metrics[0].base_model
        if any(m.base_model != base_name for m in metrics):
            raise CompileError(
                "PoC 暂不支持跨 base_model 的 metric 组合:" f"{[m.name for m in metrics]}"
            )
        base = self.mdl.model(base_name)
        if base is None:
            raise CompileError(f"未知 base_model: {base_name}")

        needed_models: set[str] = set()
        projections: list[exp.Expression] = []
        group_by: list[exp.Expression] = []

        # --- 维度投影(校验白名单)---
        allowed_dims = set().union(*[set(m.dimensions) for m in metrics]) if metrics else set()
        for dim in select.dimensions:
            if allowed_dims and dim not in allowed_dims:
                raise CompileError(
                    f"维度 {dim!r} 不在 metric {select.metrics} 的允许切片白名单内"
                )
            expr, model_ref = self._resolve_dimension(dim, base)
            if model_ref and model_ref != base_name:
                needed_models.add(model_ref)
            projections.append(exp.alias_(expr.copy(), _safe_alias(dim)))
            group_by.append(expr.copy())

        # --- metric 投影(口径折叠进 FILTER)---
        for m in metrics:
            agg = sqlglot.parse_one(m.expression, read=dialect)
            _qualify_bare_columns(agg, base_name)
            if m.filter:
                cond = sqlglot.parse_one(m.filter, read=dialect)
                _qualify_bare_columns(cond, base_name)
                agg = exp.Filter(this=agg, expression=exp.Where(this=cond))
            projections.append(exp.alias_(agg, m.name))

        # --- WHERE:用户过滤 + RBAC 行级过滤 ---
        where_conds: list[exp.Expression] = []
        for f in select.filters:
            cond, model_ref = self._resolve_filter(f, base)
            if model_ref and model_ref != base_name:
                needed_models.add(model_ref)
            where_conds.append(cond)
        for raw in rbac_filters or []:
            cond = sqlglot.parse_one(raw, read=dialect)
            # RBAC 条件已用 Model.col 限定,补齐未限定列到 base
            _qualify_bare_columns(cond, base_name)
            where_conds.append(cond)
            for c in cond.find_all(exp.Column):
                if c.table and c.table != base_name and self.mdl.model(c.table):
                    needed_models.add(c.table)

        # --- 组装 SELECT ---
        query = exp.select(*projections).from_(
            exp.alias_(self._table(base), base_name, table=True, quoted=True)
        )
        for model_name in sorted(needed_models):
            query = self._add_join(query, base, model_name)
        if where_conds:
            query = query.where(*where_conds)
        if group_by:
            query = query.group_by(*group_by)
        for ob in select.order_by:
            query = query.order_by(ob)

        limit = select.limit or row_limit
        if limit is not None:
            query = query.limit(limit)

        return query.sql(dialect=dialect, pretty=True)

    # ------------------------------------------------------------------ #
    def _get_metric(self, name: str) -> Metric:
        m = self.mdl.metric(name)
        if m is None:
            raise CompileError(f"未知 metric: {name}")
        return m

    def _table(self, model: Model) -> exp.Table:
        ref = model.table_reference
        return exp.table_(ref.table, db=ref.schema_ or None)

    def _resolve_dimension(self, dim: str, base: Model) -> tuple[exp.Expression, Optional[str]]:
        """返回 (sql 表达式, 涉及的非 base 模型名 or None)。"""
        grain: Optional[str] = None
        core = dim
        if "__" in dim:
            core, grain = dim.rsplit("__", 1)
            if grain not in _TIME_GRAINS:
                raise CompileError(f"未知时间粒度: {grain}")

        model_ref = base.name
        if "." in core:
            model_ref, col = core.split(".", 1)
            if self.mdl.model(model_ref) is None:
                raise CompileError(f"维度引用了未知模型: {model_ref}")
        else:
            col = core

        column = exp.column(col, table=exp.to_identifier(model_ref, quoted=True))
        if grain:
            return (
                exp.func("DATE_TRUNC", exp.Literal.string(grain), column),
                model_ref,
            )
        return column, model_ref

    def _resolve_filter(self, f: Filter, base: Model) -> tuple[exp.Expression, Optional[str]]:
        col_expr, model_ref = self._resolve_dimension(f.field, base)
        op = f.op
        if op == FilterOp.IN:
            vals = [exp.convert(v) for v in f.value]
            return exp.In(this=col_expr, expressions=vals), model_ref
        if op == FilterOp.NOT_IN:
            vals = [exp.convert(v) for v in f.value]
            return exp.Not(this=exp.In(this=col_expr, expressions=vals)), model_ref
        if op == FilterOp.BETWEEN:
            lo, hi = f.value
            return (
                exp.Between(this=col_expr, low=exp.convert(lo), high=exp.convert(hi)),
                model_ref,
            )
        if op == FilterOp.LIKE:
            return exp.Like(this=col_expr, expression=exp.convert(f.value)), model_ref

        binop = {
            FilterOp.EQ: exp.EQ,
            FilterOp.NE: exp.NEQ,
            FilterOp.GT: exp.GT,
            FilterOp.GTE: exp.GTE,
            FilterOp.LT: exp.LT,
            FilterOp.LTE: exp.LTE,
        }[op]
        return binop(this=col_expr, expression=exp.convert(f.value)), model_ref

    def _add_join(self, query: exp.Select, base: Model, model_name: str) -> exp.Select:
        rel = self.mdl.relationship_between(base.name, model_name)
        if rel is None:
            raise CompileError(
                f"模型 {base.name} 与 {model_name} 之间没有定义 join 关系"
            )
        target = self.mdl.model(model_name)
        on = sqlglot.parse_one(rel.condition, read=self.dialect)
        # condition 里的 Model.col 模型名即别名:统一 quote,避免 "Order" 等保留字冲突
        for col in on.find_all(exp.Column):
            if col.table:
                col.set("table", exp.to_identifier(col.table, quoted=True))
        joined = exp.alias_(self._table(target), model_name, table=True, quoted=True)
        return query.join(joined, on=on, join_type="LEFT")
