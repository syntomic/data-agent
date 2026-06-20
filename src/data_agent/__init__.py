"""数仓分析型 Data Agent — NL → Insight.

实现 README.md 的 Mini/PoC Profile:双轨查询(metric 确定性路径 + SQL 探查路径)
+ 执行前验证闭环(parse → schema check → dry-run → sandbox → sanity)+ 权限继承
+ 可观测 trace + execution-accuracy eval。

重依赖(langgraph / anthropic / mcp / sentence-transformers)全部可选,缺失时核心
闭环以确定性 fallback 运行,保证可离线、可测试。
"""

from data_agent.types import (
    AgentState,
    GeneratedQuery,
    QueryPlan,
    QueryResult,
    RetrievedContext,
    UserContext,
    ValidationResult,
)

__version__ = "0.1.0"

__all__ = [
    "AgentState",
    "GeneratedQuery",
    "QueryPlan",
    "QueryResult",
    "RetrievedContext",
    "UserContext",
    "ValidationResult",
    "__version__",
]
