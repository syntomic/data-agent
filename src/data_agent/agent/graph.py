"""Agent 编排:LangGraph 状态机(README §3.4)。

为什么状态机而非裸 ReAct:data agent 需要在 validate/repair 节点做强控制
(限制修复次数、强制澄清、卡 cost)。本类实现 README 状态图的显式 runner,
并在装有 langgraph 时提供等价的 StateGraph(复用同一组 node 函数)。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from data_agent.agent import nodes
from data_agent.agent.llm import get_llm
from data_agent.agent.nodes import AgentContext
from data_agent.config import Settings
from data_agent.governance.audit import AuditLog, AuditRecord, Tracer
from data_agent.governance.rbac import AccessPolicy, PolicyEngine
from data_agent.ontology.glossary import Glossary
from data_agent.retrieval.exemplar import ExemplarStore
from data_agent.retrieval.embeddings import get_scorer
from data_agent.retrieval.retriever import Retriever
from data_agent.retrieval.schema_linking import SchemaLinker
from data_agent.retrieval.value_index import ValueIndex
from data_agent.semantic.layer import SemanticLayer
from data_agent.execution.warehouse import Warehouse
from data_agent.types import AgentState, UserContext
from data_agent.validation.catalog import Catalog
from data_agent.validation.pipeline import ValidationPipeline


class DataAgent:
    def __init__(
        self,
        ctx: AgentContext,
        *,
        audit: Optional[AuditLog] = None,
        exemplars: Optional[ExemplarStore] = None,
    ):
        self.ctx = ctx
        self.audit = audit or AuditLog()
        self.exemplars = exemplars

    # ------------------------------------------------------------------ #
    # 显式状态机 runner(README 的 stateDiagram)
    # ------------------------------------------------------------------ #
    def run(self, question: str, identity: UserContext) -> AgentState:
        tracer = Tracer()
        state = AgentState(
            question=question,
            user_identity=identity,
            max_repairs=self.ctx.settings.max_repairs,
            trace_id=tracer.trace_id,
        )

        try:
            self._run_inner(state, tracer)
        finally:
            self._audit(state, tracer)
        return state

    def _run_inner(self, state: AgentState, tracer: Tracer) -> None:
        c = self.ctx
        nodes.node_intent(state, c)
        tracer.mark("intent", intent=state.intent)

        if state.intent in ("chitchat", "refuse"):
            state.answer = (
                "我是数仓分析助手,可以帮你查询业务指标和探查数据。"
                if state.intent == "chitchat"
                else "该请求涉及非只读/敏感操作,已拒绝。"
            )
            return

        # Clarify:歧义则反问,不猜
        nodes.node_clarify(state, c)
        if state.clarification:
            tracer.mark("clarify")
            return

        nodes.node_plan(state, c)

        # generate → validate → (repair → validate)*  bounded
        # repair 把具体错误反馈进 generated 并重新走闸门(README §3.4 修复闭环)
        nodes.node_generate(state, c)
        tracer.mark("generate", route=state.generated.route if state.generated else None)
        while True:
            nodes.node_compile_and_validate(state, c)
            tracer.mark("validate", ok=state.validation.ok if state.validation else None)

            if state.validation and state.validation.ok:
                break
            # RBAC 拒绝不重试(重试也不会有权限)
            if any(i.code == "permission_denied" for i in (state.validation.issues if state.validation else [])):
                state.failed = True
                state.failure_reason = "; ".join(state.validation.fatal_messages)
                state.answer = "权限不足:" + state.failure_reason
                return
            if state.repair_count >= state.max_repairs:
                state.failed = True
                state.failure_reason = "; ".join(
                    state.validation.fatal_messages if state.validation else ["unknown"]
                )
                state.answer = f"多次修复后仍失败({state.failure_reason})。"
                return
            nodes.node_repair(state, c)
            tracer.mark("repair", attempt=state.repair_count)

        nodes.node_summarize(state, c)
        tracer.mark("summarize")

        # 成功回写范例库(正反馈)
        if self.exemplars is not None and state.generated and state.generated.compiled_sql:
            metrics = (
                state.generated.metric_select.metrics
                if state.generated.metric_select
                else []
            )
            self.exemplars.add(
                state.question,
                state.generated.compiled_sql,
                metrics=metrics,
                tables=state.plan.tables if state.plan else [],
            )
            tracer.mark("store_exemplar")

    def _audit(self, state: AgentState, tracer: Tracer) -> None:
        gen = state.generated
        self.audit.write(
            AuditRecord(
                trace_id=state.trace_id,
                user_id=state.user_identity.user_id,
                question=state.question,
                intent=state.intent,
                route=gen.route if gen else None,
                sql=gen.compiled_sql if gen else None,
                metrics=(gen.metric_select.metrics if gen and gen.metric_select else []),
                repair_count=state.repair_count,
                row_count=state.result.row_count if state.result else None,
                success=bool(state.answer and not state.failed and not state.clarification),
                latency_ms=tracer.elapsed_ms,
                error=state.failure_reason,
            )
        )

    # ------------------------------------------------------------------ #
    # 可选:构建等价的 LangGraph StateGraph(复用同一组 node 函数)
    # ------------------------------------------------------------------ #
    def build_langgraph(self):  # pragma: no cover - 需要 langgraph
        from langgraph.graph import END, START, StateGraph

        c = self.ctx

        def _intent(s: AgentState):
            return nodes.node_intent(s, c)

        def _clarify(s: AgentState):
            return nodes.node_clarify(s, c)

        def _plan(s: AgentState):
            return nodes.node_plan(s, c)

        def _generate(s: AgentState):
            return nodes.node_generate(s, c)

        def _validate(s: AgentState):
            return nodes.node_compile_and_validate(s, c)

        def _repair(s: AgentState):
            return nodes.node_repair(s, c)

        def _summarize(s: AgentState):
            return nodes.node_summarize(s, c)

        g = StateGraph(AgentState)
        for name, fn in [
            ("intent", _intent), ("clarify", _clarify), ("plan", _plan),
            ("generate", _generate), ("validate", _validate),
            ("repair", _repair), ("summarize", _summarize),
        ]:
            g.add_node(name, fn)

        g.add_edge(START, "intent")
        g.add_conditional_edges(
            "intent",
            lambda s: "end" if s.intent in ("chitchat", "refuse") else "clarify",
            {"end": END, "clarify": "clarify"},
        )
        g.add_conditional_edges(
            "clarify",
            lambda s: "end" if s.clarification else "plan",
            {"end": END, "plan": "plan"},
        )
        g.add_edge("plan", "generate")
        g.add_edge("generate", "validate")

        def _after_validate(s: AgentState):
            if s.validation and s.validation.ok:
                return "summarize"
            if s.repair_count >= s.max_repairs:
                return "end"
            if any(i.code == "permission_denied" for i in (s.validation.issues if s.validation else [])):
                return "end"
            return "repair"

        g.add_conditional_edges(
            "validate", _after_validate,
            {"summarize": "summarize", "repair": "repair", "end": END},
        )
        # repair 调整 generated 后直接重走闸门(与显式 runner 一致)
        g.add_edge("repair", "validate")
        g.add_edge("summarize", END)
        return g.compile()


# --------------------------------------------------------------------------- #
# 组装:从配置 + warehouse 构建一个可用 agent
# --------------------------------------------------------------------------- #
def build_agent(
    warehouse: Warehouse,
    *,
    settings: Optional[Settings] = None,
    policy: Optional[AccessPolicy] = None,
    audit_path: Optional[str | Path] = None,
    use_llm: bool = True,
    use_embeddings: bool = False,
) -> DataAgent:
    settings = settings or Settings()
    semantic = SemanticLayer.from_file(settings.mdl_path, dialect=settings.dialect)
    glossary = Glossary.from_file(settings.glossary_path)

    scorer = get_scorer(settings.embedding_model if use_embeddings else None)
    schema_linker = SchemaLinker(semantic.mdl, scorer=scorer)
    value_index = ValueIndex(scorer=scorer).build(
        semantic.mdl, warehouse, low_cardinality_max=settings.low_cardinality_max
    )
    exemplars = ExemplarStore(settings.exemplar_store_path, scorer=scorer)
    retriever = Retriever(schema_linker, value_index, exemplars, glossary, settings)

    catalog = Catalog.from_warehouse(warehouse)
    pipeline = ValidationPipeline(warehouse, catalog=catalog, settings=settings)

    policy_engine = PolicyEngine(policy or AccessPolicy())

    table_to_model = {
        m.table_reference.qualified.lower(): m.name for m in semantic.mdl.models
    }
    # 也允许只用表名映射
    for m in semantic.mdl.models:
        table_to_model[m.table_reference.table.lower()] = m.name

    ctx = AgentContext(
        semantic=semantic,
        glossary=glossary,
        retriever=retriever,
        pipeline=pipeline,
        policy=policy_engine,
        settings=settings,
        llm=get_llm(settings.anthropic_model) if use_llm else None,
        table_to_model=table_to_model,
    )
    audit = AuditLog(audit_path)
    return DataAgent(ctx, audit=audit, exemplars=exemplars)
