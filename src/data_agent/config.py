"""集中配置。所有路径/阈值/开关收敛于此,便于 Mini ↔ Production profile 切换。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = PROJECT_ROOT / "examples"


@dataclass
class Settings:
    # --- 数据源(Mini profile: DuckDB) ---
    duckdb_path: str = ":memory:"
    dialect: str = "duckdb"

    # --- 语义层 / 本体 ---
    mdl_path: Path = EXAMPLES_DIR / "semantic" / "ecommerce.mdl.json"
    glossary_path: Path = EXAMPLES_DIR / "semantic" / "glossary.yaml"

    # --- 检索 ---
    schema_top_k: int = 12
    value_top_k: int = 5
    exemplar_top_k: int = 3
    # 低基数列阈值:distinct 数 <= 该值才进 value index 的精确倒排
    low_cardinality_max: int = 200

    # --- 验证 / 执行闸门 ---
    max_repairs: int = 3
    sandbox_row_limit: int = 1000
    sandbox_timeout_s: int = 30
    cost_threshold: float = 1e8  # dry-run 估算 cost 上限(行数量级)
    forbid_select_star: bool = True
    require_limit: bool = True

    # --- 结果合理性 ---
    sanity_max_null_ratio: float = 0.9

    # --- 模型(可选;缺失则用确定性 fallback) ---
    anthropic_model: str = "claude-fable-5"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"

    # --- 范例库回写 ---
    exemplar_store_path: Path = EXAMPLES_DIR / "exemplars.jsonl"

    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        s = cls()
        if v := os.getenv("DATA_AGENT_DUCKDB"):
            s.duckdb_path = v
        if v := os.getenv("DATA_AGENT_DIALECT"):
            s.dialect = v
        if v := os.getenv("DATA_AGENT_MDL"):
            s.mdl_path = Path(v)
        return s
