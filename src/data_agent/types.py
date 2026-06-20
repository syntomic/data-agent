"""核心数据/接口约定(对应 README §4)。

这些类型是各层之间流转的契约。`AgentState` 是 LangGraph 状态机流转的核心对象。
全部用 pydantic dataclass-ish 的 BaseModel,既能校验又 Git/JSON-friendly。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- #
# 身份 / 权限
# --------------------------------------------------------------------------- #


class UserContext(BaseModel):
    """调用用户身份 → 权限继承的载体(README §3.7)。

    agent 永远不是超级账号:所有查询都在该身份的 row/column 权限下编译。
    """

    user_id: str
    roles: list[str] = Field(default_factory=list)
    # ABAC 属性,如 {"region": "EU", "department": "sales"}
    attributes: dict[str, Any] = Field(default_factory=dict)

    def has_role(self, role: str) -> bool:
        return role in self.roles


# --------------------------------------------------------------------------- #
# 双轨查询的请求/结果
# --------------------------------------------------------------------------- #


class FilterOp(str, Enum):
    EQ = "="
    NE = "!="
    GT = ">"
    GTE = ">="
    LT = "<"
    LTE = "<="
    IN = "in"
    NOT_IN = "not_in"
    BETWEEN = "between"
    LIKE = "like"


class Filter(BaseModel):
    """谓词。`field` 是语义层维度/列引用(如 `Customer.region`)。"""

    field: str
    op: FilterOp
    value: Any

    def __str__(self) -> str:  # 便于 trace / 调试
        return f"{self.field} {self.op.value} {self.value!r}"


class MetricSelect(BaseModel):
    """metric 路径的结构化产物(README §3.4 Generate)。

    模型不写 SQL,只在受控语义空间里"做选择",由语义层编译成确定性 SQL。
    """

    metrics: list[str]
    dimensions: list[str] = Field(default_factory=list)
    filters: list[Filter] = Field(default_factory=list)
    order_by: list[str] = Field(default_factory=list)
    limit: Optional[int] = None


class GeneratedQuery(BaseModel):
    """Generate 节点输出:metric-select 或针对逻辑模型的 SQL。"""

    route: Literal["metric", "sql"]
    metric_select: Optional[MetricSelect] = None
    sql: Optional[str] = None
    # 编译后的物理方言 SQL(metric 路径由语义层编译;sql 路径由 transpile 得到)
    compiled_sql: Optional[str] = None
    notes: Optional[str] = None


# --------------------------------------------------------------------------- #
# 检索 / grounding
# --------------------------------------------------------------------------- #


class ColumnHit(BaseModel):
    model: str
    column: str
    score: float
    comment: Optional[str] = None


class ValueHit(BaseModel):
    """字面值召回:NL 词 → 列里实际枚举值(README §3.3b)。"""

    model: str
    column: str
    nl_token: str
    actual_value: str
    score: float


class ExemplarHit(BaseModel):
    question: str
    sql: str
    metrics: list[str] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    score: float


class GlossaryHit(BaseModel):
    term: str
    maps_to: list[str]  # 可能多映射 → 触发澄清
    kind: Literal["model", "metric", "dimension"]
    score: float


class RetrievedContext(BaseModel):
    """Retrieve 节点的组装产物(README §3.3 + 本体)。"""

    columns: list[ColumnHit] = Field(default_factory=list)
    values: list[ValueHit] = Field(default_factory=list)
    exemplars: list[ExemplarHit] = Field(default_factory=list)
    glossary: list[GlossaryHit] = Field(default_factory=list)
    # 检测到的歧义:term -> 多个候选
    ambiguities: dict[str, list[str]] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# 规划
# --------------------------------------------------------------------------- #


class QueryPlan(BaseModel):
    route: Literal["metric", "sql"]
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    rationale: Optional[str] = None


# --------------------------------------------------------------------------- #
# 验证 / 执行
# --------------------------------------------------------------------------- #


class ValidationStage(str, Enum):
    STATIC = "static"
    DRY_RUN = "dry_run"
    SANITY = "sanity"
    RBAC = "rbac"


class ValidationIssue(BaseModel):
    stage: ValidationStage
    code: str
    message: str
    fatal: bool = True


class ValidationResult(BaseModel):
    ok: bool = True
    issues: list[ValidationIssue] = Field(default_factory=list)
    estimated_cost: Optional[float] = None
    explain: Optional[str] = None

    def add(self, issue: ValidationIssue) -> None:
        self.issues.append(issue)
        if issue.fatal:
            self.ok = False

    @property
    def fatal_messages(self) -> list[str]:
        return [f"[{i.stage.value}:{i.code}] {i.message}" for i in self.issues if i.fatal]


class QueryResult(BaseModel):
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = 0
    truncated: bool = False

    def to_records(self) -> list[dict[str, Any]]:
        return [dict(zip(self.columns, r)) for r in self.rows]


# --------------------------------------------------------------------------- #
# Agent State(LangGraph 流转核心对象,README §4)
# --------------------------------------------------------------------------- #


Intent = Literal["metric", "sql", "chitchat", "refuse"]


class AgentState(BaseModel):
    """LangGraph 状态机流转的核心对象。

    用 pydantic 而非 TypedDict:既能在节点间安全传递,又能直接序列化进 trace。
    """

    question: str
    user_identity: UserContext

    intent: Optional[Intent] = None
    clarification: Optional[str] = None
    retrieved: Optional[RetrievedContext] = None
    plan: Optional[QueryPlan] = None
    generated: Optional[GeneratedQuery] = None
    validation: Optional[ValidationResult] = None
    result: Optional[QueryResult] = None

    repair_count: int = 0
    max_repairs: int = 3

    answer: Optional[str] = None
    failed: bool = False
    failure_reason: Optional[str] = None

    trace_id: str = ""
    # 全链路事件,供可观测层消费
    events: list[dict[str, Any]] = Field(default_factory=list)

    def log(self, node: str, **fields: Any) -> None:
        self.events.append({"node": node, **fields})
