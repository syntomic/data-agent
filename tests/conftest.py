import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from data_agent.agent.graph import build_agent  # noqa: E402
from data_agent.config import Settings  # noqa: E402
from data_agent.execution.seed import build_demo_warehouse  # noqa: E402
from data_agent.governance.rbac import AccessPolicy  # noqa: E402
from data_agent.semantic.layer import SemanticLayer  # noqa: E402


@pytest.fixture(scope="session")
def settings():
    return Settings()


@pytest.fixture(scope="session")
def warehouse():
    return build_demo_warehouse()


@pytest.fixture(scope="session")
def semantic(settings):
    return SemanticLayer.from_file(settings.mdl_path)


@pytest.fixture
def policy(settings):
    path = settings.mdl_path.parent.parent / "governance" / "access_policy.yaml"
    return AccessPolicy.from_file(path)


@pytest.fixture
def agent(warehouse, policy):
    # 用独立 exemplar store 避免污染 example 文件
    s = Settings()
    s.exemplar_store_path = Path("/tmp/data_agent_test_exemplars.jsonl")
    if s.exemplar_store_path.exists():
        s.exemplar_store_path.unlink()
    return build_agent(warehouse, settings=s, policy=policy, use_llm=False)
