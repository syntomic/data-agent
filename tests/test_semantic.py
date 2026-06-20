from data_agent.types import Filter, FilterOp, MetricSelect


def test_metric_compile_deterministic(semantic):
    sel = MetricSelect(metrics=["gmv"], dimensions=["Customer.region"])
    a = semantic.compile_metric_select(sel)
    b = semantic.compile_metric_select(sel)
    assert a == b  # 同一问题永远同一 SQL
    assert "dwd_order_detail" in a
    assert "dim_customer" in a  # 自动 join


def test_metric_filter_folded_into_aggregate(semantic):
    sql = semantic.compile_metric_select(MetricSelect(metrics=["gmv"]))
    # gmv 口径过滤应折叠进聚合(FILTER 或 CASE),而非全局 WHERE
    assert "FILTER" in sql or "CASE" in sql
    assert "refunded" in sql


def test_unknown_metric_raises(semantic):
    from data_agent.semantic.compiler import CompileError
    import pytest

    with pytest.raises(CompileError):
        semantic.compile_metric_select(MetricSelect(metrics=["nonexistent"]))


def test_dimension_whitelist_enforced(semantic):
    from data_agent.semantic.compiler import CompileError
    import pytest

    with pytest.raises(CompileError):
        semantic.compile_metric_select(
            MetricSelect(metrics=["gmv"], dimensions=["Customer.signup_at"])
        )


def test_time_grain_and_filters(semantic):
    sel = MetricSelect(
        metrics=["order_count"],
        dimensions=["created_at__quarter"],
        filters=[Filter(field="Customer.tier", op=FilterOp.EQ, value="VIP")],
    )
    sql = semantic.compile_metric_select(sel)
    assert "DATE_TRUNC" in sql.upper()
    assert "VIP" in sql


def test_transpile_dialect(semantic):
    sql = semantic.compile_metric_select(
        MetricSelect(metrics=["gmv"], dimensions=["Customer.region"]), dialect="bigquery"
    )
    assert "`" in sql  # bigquery 用反引号
