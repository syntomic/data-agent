"""确定性"大脑":意图分类 / metric 选择 / SQL 生成 / 总结。

这是离线可运行的 fallback,也是 metric 路径"在受控语义空间里做选择"的实现:
不自由写 SQL,而是把问题落到 glossary 归一化后的 metric/dimension/filter 上,
再交给语义层确定性编译。装了 LLM 时 nodes 会优先用 LLM,失败再回退到这里。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Optional

from data_agent.ontology.glossary import Glossary
from data_agent.semantic.layer import SemanticLayer
from data_agent.types import (
    Filter,
    FilterOp,
    GeneratedQuery,
    Intent,
    MetricSelect,
    QueryPlan,
    QueryResult,
    RetrievedContext,
)

# 路由信号词
_EXPLORE_WORDS = ["明细", "样例", "看看", "列出", "哪些订单", "具体", "原始", "逐条", "raw"]
_CHITCHAT_WORDS = ["你好", "您好", "hi", "hello", "谢谢", "你是谁", "thanks"]
_REFUSE_WORDS = ["删除", "drop", "delete", "更新表", "改库", "密码", "信用卡号"]

_TIME_GRAIN_WORDS = {
    "year": ["按年", "每年", "年度", "逐年"],
    "quarter": ["按季", "每季", "季度趋势", "逐季"],
    "month": ["按月", "每月", "月度", "逐月"],
    "day": ["按天", "每天", "每日", "逐日", "按日"],
}

_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "1": 1, "2": 2, "3": 3, "4": 4}


# --------------------------------------------------------------------------- #
# 意图分类
# --------------------------------------------------------------------------- #
def classify_intent(question: str, retrieved: RetrievedContext) -> Intent:
    q = question.lower()
    if any(w in q for w in _REFUSE_WORDS):
        return "refuse"
    if any(w in q for w in _CHITCHAT_WORDS) and not retrieved.glossary:
        return "chitchat"
    metric_terms = [h for h in retrieved.glossary if h.kind == "metric"]
    if metric_terms and not any(w in q for w in _EXPLORE_WORDS):
        return "metric"
    if any(w in q for w in _EXPLORE_WORDS) or retrieved.columns:
        return "sql"
    if metric_terms:
        return "metric"
    return "chitchat"


# --------------------------------------------------------------------------- #
# 规划
# --------------------------------------------------------------------------- #
def plan(question: str, retrieved: RetrievedContext, glossary: Glossary, route: str) -> QueryPlan:
    metrics = glossary.normalized_metrics(retrieved.glossary)
    dims = glossary.normalized_dimensions(retrieved.glossary)
    tables = sorted({c.model for c in retrieved.columns})
    return QueryPlan(
        route=route,  # type: ignore[arg-type]
        metrics=metrics,
        dimensions=dims,
        tables=tables,
        rationale="glossary 归一化 + schema linking 结果",
    )


# --------------------------------------------------------------------------- #
# metric 路径:生成 metric-select
# --------------------------------------------------------------------------- #
def generate_metric_select(
    question: str,
    retrieved: RetrievedContext,
    glossary: Glossary,
    *,
    ref_date: Optional[date] = None,
) -> MetricSelect:
    metrics = glossary.normalized_metrics(retrieved.glossary)
    if not metrics:
        raise ValueError("没有可用的 metric 命中,无法走 metric 路径")

    dimensions = list(glossary.normalized_dimensions(retrieved.glossary))
    # 时间粒度维度
    grain = _detect_time_grain(question)
    if grain:
        dimensions.insert(0, f"created_at__{grain}")

    filters: list[Filter] = []
    # 类目/区域/等级等 categorical 过滤(来自 value 检索,强命中)
    by_col: dict[tuple[str, str], list[str]] = {}
    for v in retrieved.values:
        if v.score >= 0.9:
            by_col.setdefault((v.model, v.column), []).append(v.actual_value)
    for (model, column), vals in by_col.items():
        field = f"{model}.{column}"
        vals = sorted(set(vals))
        if len(vals) == 1:
            filters.append(Filter(field=field, op=FilterOp.EQ, value=vals[0]))
        else:
            filters.append(Filter(field=field, op=FilterOp.IN, value=vals))

    # 时间范围过滤
    tr = _parse_time_range(question, ref_date or date(2025, 12, 31))
    if tr:
        filters.append(
            Filter(field="Order.created_at", op=FilterOp.BETWEEN, value=[tr[0], tr[1]])
        )

    return MetricSelect(metrics=metrics, dimensions=dimensions, filters=filters)


# --------------------------------------------------------------------------- #
# SQL 路径:生成探查 SQL(对着逻辑模型/物理表)
# --------------------------------------------------------------------------- #
def generate_sql(
    question: str,
    retrieved: RetrievedContext,
    semantic: SemanticLayer,
    *,
    limit: int = 100,
) -> str:
    # 选最相关的 model
    if retrieved.columns:
        model_name = retrieved.columns[0].model
    else:
        model_name = semantic.mdl.models[0].name
    model = semantic.mdl.model(model_name)
    assert model is not None
    table = model.table_reference.qualified

    # 选取与问题相关的列(top 命中 + 主键),避免 SELECT *
    cols = [c.column for c in retrieved.columns if c.model == model_name]
    if model.primary_key and model.primary_key not in cols:
        cols.insert(0, model.primary_key)
    cols = cols[:6] or [c.name for c in model.columns[:6]]
    col_list = ", ".join(f'"{c}"' for c in cols)

    where = ""
    conds = []
    for v in retrieved.values:
        if v.model == model_name and v.score >= 0.9:
            conds.append(f'"{v.column}" = \'{v.actual_value}\'')
    if conds:
        where = " WHERE " + " AND ".join(conds)

    schema = model.table_reference.schema_
    fqn = f'"{schema}"."{model.table_reference.table}"' if schema else f'"{model.table_reference.table}"'
    return f"SELECT {col_list} FROM {fqn}{where} LIMIT {limit}"


# --------------------------------------------------------------------------- #
# Repair:基于具体错误调整
# --------------------------------------------------------------------------- #
def repair(generated: GeneratedQuery, errors: list[str], retrieved: RetrievedContext) -> GeneratedQuery:
    """确定性修复:对常见错误做有界调整。"""
    text = " ".join(errors)
    if generated.route == "metric" and generated.metric_select:
        sel = generated.metric_select.model_copy(deep=True)
        # 0 行 → 放宽:去掉时间范围过滤再试
        if "zero_rows" in text or "0 行" in text:
            sel.filters = [f for f in sel.filters if f.op != FilterOp.BETWEEN]
        return GeneratedQuery(route="metric", metric_select=sel, notes="repair: 放宽过滤")
    if generated.route == "sql" and generated.sql:
        sql = generated.sql
        # SELECT * → 不该发生(heuristic 不产生);no_limit → 补 LIMIT
        if "no_limit" in text and " limit " not in sql.lower():
            sql = sql.rstrip(";") + " LIMIT 100"
        return GeneratedQuery(route="sql", sql=sql, notes="repair: 补 LIMIT")
    return generated


# --------------------------------------------------------------------------- #
# 总结
# --------------------------------------------------------------------------- #
def summarize(question: str, result: QueryResult, generated: GeneratedQuery) -> str:
    if result.row_count == 0:
        return "未查询到符合条件的数据。"
    if result.row_count == 1 and len(result.columns) <= 3:
        parts = [f"{c}={result.rows[0][i]}" for i, c in enumerate(result.columns)]
        return "查询结果:" + ", ".join(parts) + "。"
    head = result.rows[:5]
    lines = [", ".join(f"{c}={r[i]}" for i, c in enumerate(result.columns)) for r in head]
    more = f"(共 {result.row_count} 行,展示前 {len(head)} 行)" if result.row_count > len(head) else ""
    return f"查询返回 {result.row_count} 行{more}:\n" + "\n".join(lines)


# --------------------------------------------------------------------------- #
# 时间解析
# --------------------------------------------------------------------------- #
def _detect_time_grain(question: str) -> Optional[str]:
    for grain, words in _TIME_GRAIN_WORDS.items():
        if any(w in question for w in words):
            return grain
    return None


def _quarter_range(year: int, q: int) -> tuple[str, str]:
    start_month = (q - 1) * 3 + 1
    start = date(year, start_month, 1)
    end_month = start_month + 2
    if end_month == 12:
        end = date(year, 12, 31)
    else:
        end = date(year, end_month + 1, 1)
        end = date(end.year, end.month, 1)
        from datetime import timedelta

        end = end - timedelta(days=1)
    return start.isoformat(), f"{end.isoformat()} 23:59:59"


def _parse_time_range(question: str, ref: date) -> Optional[tuple[str, str]]:
    # 年份
    ym = re.search(r"(20\d{2})\s*年", question)
    year = int(ym.group(1)) if ym else None

    # 季度
    qm = re.search(r"(?:第)?\s*([一二三四1-4])\s*季度", question)
    if not qm:
        qm2 = re.search(r"Q([1-4])", question, re.IGNORECASE)
        q = int(qm2.group(1)) if qm2 else None
    else:
        q = _CN_NUM[qm.group(1)]

    # 相对
    if "去年" in question:
        year = (year or ref.year) - 1 if not ym else year - 1
        year = (ref.year - 1) if not ym else year
    if "今年" in question or "本年" in question:
        year = ref.year

    if "上季度" in question:
        cq = (ref.month - 1) // 3 + 1
        if cq == 1:
            return _quarter_range(ref.year - 1, 4)
        return _quarter_range(ref.year, cq - 1)

    if q is not None:
        return _quarter_range(year or ref.year, q)

    # 月份
    mm = re.search(r"(\d{1,2})\s*月", question)
    if mm:
        y = year or ref.year
        m = int(mm.group(1))
        start = date(y, m, 1)
        from datetime import timedelta

        nxt = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
        end = nxt - timedelta(days=1)
        return start.isoformat(), f"{end.isoformat()} 23:59:59"

    if year is not None:
        return f"{year}-01-01", f"{year}-12-31 23:59:59"

    return None
