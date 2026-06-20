"""LangGraph 节点实现(README §3.4)。

每个节点是 (AgentState, AgentContext) -> AgentState 的纯函数式步骤。被显式 runner
和(可选)LangGraph 引擎共用,保证两种执行方式行为一致。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from data_agent.agent import heuristics
from data_agent.agent.llm import LLMClient
from data_agent.agent.llm_prompts import (
    parse_metric_select_response,
    render_generate_prompt,
)
from data_agent.config import Settings
from data_agent.governance.rbac import PermissionError, PolicyEngine
from data_agent.ontology.glossary import Glossary
from data_agent.retrieval.retriever import Retriever
from data_agent.semantic.compiler import CompileError
from data_agent.semantic.layer import SemanticLayer
from data_agent.types import (
    AgentState,
    GeneratedQuery,
    ValidationIssue,
    ValidationResult,
    ValidationStage,
)
from data_agent.validation.pipeline import ValidationPipeline
from data_agent.validation.static_check import referenced_columns


@dataclass
class AgentContext:
    semantic: SemanticLayer
    glossary: Glossary
    retriever: Retriever
    pipeline: ValidationPipeline
    policy: PolicyEngine
    settings: Settings
    llm: Optional[LLMClient] = None
    # 物理表 fqn(小写) -> model 名,供 SQL 路径 RBAC 映射
    table_to_model: Optional[dict[str, str]] = None


# --------------------------------------------------------------------------- #
def node_intent(state: AgentState, ctx: AgentContext) -> AgentState:
    state.retrieved = ctx.retriever.retrieve(state.question)
    state.intent = heuristics.classify_intent(state.question, state.retrieved)
    state.log("IntentClassify", intent=state.intent)
    return state


def node_clarify(state: AgentState, ctx: AgentContext) -> AgentState:
    """歧义时反问,不猜(README §3.4 Clarify)。"""
    amb = state.retrieved.ambiguities if state.retrieved else {}
    if amb:
        lines = [
            f"“{term}”可能指:{', '.join(cands)}" for term, cands in amb.items()
        ]
        state.clarification = "你的问题存在歧义,请明确:\n" + "\n".join(lines)
        state.log("Clarify", ambiguities=amb)
    return state


def node_plan(state: AgentState, ctx: AgentContext) -> AgentState:
    assert state.retrieved is not None
    state.plan = heuristics.plan(
        state.question, state.retrieved, ctx.glossary, state.intent or "metric"
    )
    state.log("Plan", metrics=state.plan.metrics, dimensions=state.plan.dimensions)
    return state


def node_generate(state: AgentState, ctx: AgentContext) -> AgentState:
    assert state.retrieved is not None
    route = state.intent if state.intent in ("metric", "sql") else "metric"

    if route == "metric":
        select = None
        # 优先 LLM(若可用),失败回退 heuristics
        if ctx.llm is not None:
            try:
                sys, usr = render_generate_prompt(state, ctx)
                raw = ctx.llm.complete(sys, usr, json_mode=True)
                select = parse_metric_select_response(raw)
            except Exception:  # noqa: BLE001
                select = None
        if select is None:
            select = heuristics.generate_metric_select(
                state.question, state.retrieved, ctx.glossary
            )
        state.generated = GeneratedQuery(route="metric", metric_select=select)
    else:
        sql = heuristics.generate_sql(state.question, state.retrieved, ctx.semantic)
        state.generated = GeneratedQuery(route="sql", sql=sql)

    state.log("Generate", route=route, generated=state.generated.model_dump(exclude_none=True))
    return state


def node_compile_and_validate(state: AgentState, ctx: AgentContext) -> AgentState:
    """编译(metric 路径)+ RBAC(compile-time)+ 全验证闸门。"""
    assert state.generated is not None
    gen = state.generated
    vr = ValidationResult()

    try:
        if gen.route == "metric":
            assert gen.metric_select is not None
            models = _models_for_select(gen.metric_select, ctx)
            ctx.policy.check_model_access(state.user_identity, models)
            ctx.policy.check_column_access(
                state.user_identity, _columns_for_select(gen.metric_select, ctx)
            )
            rbac_filters = ctx.policy.row_filters(state.user_identity, models)
            sql = ctx.semantic.compile_metric_select(
                gen.metric_select,
                rbac_filters=rbac_filters,
                row_limit=ctx.settings.sandbox_row_limit,
            )
            gen.compiled_sql = sql
        else:
            assert gen.sql is not None
            # SQL 路径:表/列级 RBAC 门禁(行级仅 metric 路径强制,见 README §9 权衡)
            refs = referenced_columns(gen.sql)
            models = _models_for_sql(gen.sql, ctx)
            ctx.policy.check_model_access(state.user_identity, models)
            ctx.policy.check_column_access(
                state.user_identity, _map_refs_to_models(refs, ctx)
            )
            gen.compiled_sql = gen.sql
    except PermissionError as e:
        vr.add(
            ValidationIssue(
                stage=ValidationStage.RBAC, code="permission_denied", message=str(e)
            )
        )
        state.validation = vr
        state.log("RBAC", denied=str(e))
        return state
    except CompileError as e:
        vr.add(
            ValidationIssue(
                stage=ValidationStage.STATIC, code="compile_error", message=str(e)
            )
        )
        state.validation = vr
        state.log("Compile", error=str(e))
        return state

    outcome = ctx.pipeline.run(gen.compiled_sql, expect_rows=(gen.route == "metric"))
    state.validation = outcome.validation
    if outcome.result is not None:
        state.result = outcome.result
    state.log(
        "Validate",
        ok=outcome.validation.ok,
        issues=outcome.validation.fatal_messages,
        cost=outcome.validation.estimated_cost,
    )
    return state


def node_repair(state: AgentState, ctx: AgentContext) -> AgentState:
    assert state.generated is not None and state.validation is not None
    state.repair_count += 1
    errors = state.validation.fatal_messages or [
        i.message for i in state.validation.issues
    ]
    state.generated = heuristics.repair(state.generated, errors, state.retrieved)
    state.log("Repair", attempt=state.repair_count, errors=errors)
    return state


def node_summarize(state: AgentState, ctx: AgentContext) -> AgentState:
    assert state.result is not None and state.generated is not None
    state.answer = heuristics.summarize(state.question, state.result, state.generated)
    if state.generated.route == "sql":
        state.answer += "\n\n⚠️ 探查性结果,建议人工复核(未走确定性 metric 口径)。"
    state.log("Summarize")
    return state


# --------------------------------------------------------------------------- #
# RBAC 辅助:确定涉及哪些 model / column
# --------------------------------------------------------------------------- #
def _models_for_select(select, ctx: AgentContext) -> list[str]:
    models: set[str] = set()
    for mname in select.metrics:
        m = ctx.semantic.get_metric(mname)
        if m:
            models.add(m.base_model)
    for d in select.dimensions:
        core = d.split("__")[0]
        if "." in core:
            models.add(core.split(".")[0])
    for f in select.filters:
        core = f.field.split("__")[0]
        if "." in core:
            models.add(core.split(".")[0])
    return sorted(models)


def _columns_for_select(select, ctx: AgentContext) -> list[tuple[str, str]]:
    refs: list[tuple[str, str]] = []
    for d in select.dimensions:
        core = d.split("__")[0]
        if "." in core:
            model, col = core.split(".", 1)
            refs.append((model, col))
    for f in select.filters:
        core = f.field.split("__")[0]
        if "." in core:
            model, col = core.split(".", 1)
            refs.append((model, col))
    return refs


def _models_for_sql(sql: str, ctx: AgentContext) -> list[str]:
    import sqlglot
    from sqlglot import exp

    out: set[str] = set()
    tree = sqlglot.parse_one(sql, read=ctx.settings.dialect)
    for tbl in tree.find_all(exp.Table):
        fqn = f"{tbl.db}.{tbl.name}".lower() if tbl.db else tbl.name.lower()
        m = (ctx.table_to_model or {}).get(fqn)
        if m:
            out.add(m)
    return sorted(out)


def _map_refs_to_models(refs: list[tuple[str, str]], ctx: AgentContext) -> list[tuple[str, str]]:
    # SQL 路径里 col.table 多为物理表别名/名;尽力映射回 model
    out = []
    t2m = ctx.table_to_model or {}
    for tbl, col in refs:
        model = t2m.get(tbl.lower(), tbl)
        out.append((model, col))
    return out
