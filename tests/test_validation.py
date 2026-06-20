from data_agent.config import Settings
from data_agent.validation.catalog import Catalog
from data_agent.validation.sanity import sanity_check
from data_agent.validation.static_check import static_check
from data_agent.types import QueryResult


def _catalog(semantic):
    return Catalog.from_mdl(semantic.mdl)


def test_static_rejects_ddl(semantic):
    vr, _ = static_check("DROP TABLE dwd.dwd_order_detail", catalog=_catalog(semantic))
    assert not vr.ok
    assert any(i.code in ("not_readonly", "not_select") for i in vr.issues)


def test_static_rejects_select_star(semantic):
    vr, _ = static_check(
        "SELECT * FROM dwd.dwd_order_detail LIMIT 10", catalog=_catalog(semantic)
    )
    assert any(i.code == "select_star" for i in vr.issues)


def test_static_rejects_unknown_column(semantic):
    vr, _ = static_check(
        'SELECT o.not_a_col FROM dwd.dwd_order_detail AS o LIMIT 10',
        catalog=_catalog(semantic),
    )
    assert any(i.code == "unknown_column" for i in vr.issues)


def test_static_rejects_unknown_table(semantic):
    vr, _ = static_check("SELECT x FROM nope.table LIMIT 1", catalog=_catalog(semantic))
    assert any(i.code == "unknown_table" for i in vr.issues)


def test_static_transpile():
    _, compiled = static_check(
        "SELECT 1 AS a LIMIT 1", target_dialect="bigquery"
    )
    assert compiled is not None


def test_sanity_zero_rows_is_fatal():
    vr = sanity_check(QueryResult(columns=["x"], rows=[], row_count=0))
    assert not vr.ok
    assert any(i.code == "zero_rows" for i in vr.issues)
