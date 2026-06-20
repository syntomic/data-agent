"""结果合理性检查(README §3.5 闸门 4)。

enterprise text-to-SQL 的错误大多是"跑通了但答案错"(plausible but wrong)。
这层检查:行数(0 行 / 爆量都可疑)、空值率、是否全为空。异常 → 触发 Repair。
"""

from __future__ import annotations

from typing import Optional

from data_agent.config import Settings
from data_agent.types import QueryResult, ValidationIssue, ValidationResult, ValidationStage


def sanity_check(
    result: QueryResult,
    *,
    settings: Optional[Settings] = None,
    expect_rows: bool = True,
) -> ValidationResult:
    settings = settings or Settings()
    vr = ValidationResult()

    def issue(code: str, msg: str, fatal: bool = True) -> None:
        vr.add(ValidationIssue(stage=ValidationStage.SANITY, code=code, message=msg, fatal=fatal))

    # 0 行:对聚合查询通常意味着过滤过狠或 join 错
    if expect_rows and result.row_count == 0:
        issue("zero_rows", "查询返回 0 行,可能过滤过严或 join 条件错误")

    # 爆量(命中 sandbox limit 且被截断)
    if result.truncated:
        issue(
            "result_truncated",
            f"结果被截断到 {settings.sandbox_row_limit} 行,可能缺少聚合或过滤",
            fatal=False,
        )

    # 全列空值率
    if result.row_count > 0:
        for ci, col in enumerate(result.columns):
            nulls = sum(1 for r in result.rows if r[ci] is None)
            ratio = nulls / result.row_count
            if ratio > settings.sanity_max_null_ratio:
                issue(
                    "high_null_ratio",
                    f"列 {col} 空值率 {ratio:.0%} 过高,口径或 join 可能有误",
                    fatal=False,
                )

    return vr
