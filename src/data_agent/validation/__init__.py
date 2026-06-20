"""验证 / 执行层(安全闸门)。README §3.5。

任何 SQL 落到仓库前必须过完所有闸门:
static(parse+lint+schema) → dry-run(EXPLAIN+cost) → sandbox(LIMIT/timeout) → sanity。
"""

from data_agent.validation.catalog import Catalog
from data_agent.validation.pipeline import ValidationPipeline
from data_agent.validation.sanity import sanity_check
from data_agent.validation.static_check import static_check

__all__ = ["Catalog", "ValidationPipeline", "sanity_check", "static_check"]
