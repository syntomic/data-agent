from data_agent.types import UserContext

ADMIN = UserContext(user_id="admin", roles=["admin"])


def test_metric_path_end_to_end(agent):
    st = agent.run("各大区的GMV", ADMIN)
    assert st.intent == "metric"
    assert st.generated.route == "metric"
    assert st.result is not None and st.result.row_count == 3
    assert not st.failed


def test_rbac_row_restriction(agent):
    analyst = UserContext(user_id="alice", roles=["analyst"], attributes={"region": "EU"})
    st = agent.run("各大区的GMV", analyst)
    # 行级权限:只能看 EU,故结果仅 1 行
    assert st.result is not None and st.result.row_count == 1
    assert st.result.rows[0][0] == "EU"


def test_clarify_on_ambiguity(agent):
    st = agent.run("这个金额是多少", ADMIN)
    assert st.clarification is not None
    assert st.result is None


def test_refuse_destructive(agent):
    st = agent.run("帮我 drop 掉订单表", ADMIN)
    assert st.intent == "refuse"
    assert st.result is None


def test_repair_loop_recovers_from_zero_rows(agent):
    # 2099 年无数据 → zero_rows → repair 去掉时间过滤 → 恢复出数
    st = agent.run("2099年各大区的GMV", ADMIN)
    assert st.repair_count >= 1
    assert st.result is not None and st.result.row_count == 3
    assert not st.failed


def test_exemplar_writeback(agent):
    before = len(agent.exemplars)
    agent.run("各客户等级的GMV", ADMIN)
    assert len(agent.exemplars) > before


def test_sql_path_marked_exploratory(agent):
    st = agent.run("列出一些订单明细看看", ADMIN)
    assert st.generated.route == "sql"
    assert st.answer is not None and "复核" in st.answer
