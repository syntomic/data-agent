"""LLM prompt 渲染与解析(metric 路径)。

强模型只需在受控空间里"做选择":输出 {metrics, dimensions, filters} 的 JSON,
由语义层确定性编译成 SQL。不让模型直接吐 SQL —— 这是绕过性能悬崖的关键。
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from data_agent.types import Filter, MetricSelect

if TYPE_CHECKING:
    from data_agent.agent.nodes import AgentContext
    from data_agent.types import AgentState

_SYSTEM = """你是数仓分析助手的"选择器"。你不写 SQL。
你的唯一任务:把用户问题映射成语义层里已定义的 metric / dimension / filter 的结构化选择。
只能使用提供给你的 metric 名、dimension 名、字面枚举值。严格输出 JSON,无多余文字。
JSON schema:
{"metrics": [str], "dimensions": [str], "filters": [{"field": str, "op": str, "value": any}]}
op ∈ {"=","!=",">",">=","<","<=","in","not_in","between","like"}。"""


def render_generate_prompt(state: "AgentState", ctx: "AgentContext") -> tuple[str, str]:
    metrics = ctx.semantic.list_metrics()
    metric_lines = [
        f"- {m['name']}: {m['display_name']}({m['description'] or ''}),可用维度: {m['dimensions']}"
        for m in metrics
    ]
    value_lines = [
        f"- {v.model}.{v.column} 实际枚举值候选: {v.actual_value}" for v in state.retrieved.values
    ] if state.retrieved else []
    gloss_lines = [
        f"- “{g.term}” → {g.maps_to} ({g.kind})" for g in (state.retrieved.glossary if state.retrieved else [])
    ]
    exemplar_lines = [
        f"- 问: {e.question} → metrics={e.metrics}" for e in (state.retrieved.exemplars if state.retrieved else [])
    ]

    user = f"""用户问题: {state.question}

可用 metric:
{chr(10).join(metric_lines)}

术语映射(glossary):
{chr(10).join(gloss_lines) or '(无)'}

字面值候选(value 检索):
{chr(10).join(value_lines) or '(无)'}

相似历史范例:
{chr(10).join(exemplar_lines) or '(无)'}

只输出 JSON。"""
    return _SYSTEM, user


def parse_metric_select_response(raw: str) -> MetricSelect:
    data = json.loads(raw)
    filters = [Filter(**f) for f in data.get("filters", [])]
    return MetricSelect(
        metrics=list(data["metrics"]),
        dimensions=list(data.get("dimensions", [])),
        filters=filters,
    )
