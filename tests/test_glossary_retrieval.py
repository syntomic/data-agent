from data_agent.config import Settings
from data_agent.ontology.glossary import Glossary
from data_agent.retrieval.schema_linking import SchemaLinker
from data_agent.retrieval.value_index import ValueIndex


def _glossary():
    return Glossary.from_file(Settings().glossary_path)


def test_glossary_synonym_lookup():
    g = _glossary()
    hits = g.lookup("各大区的成交额")
    terms = {h.term for h in hits}
    assert "GMV" in terms  # "成交额" 是 gmv 的同义词
    assert "大区" in terms


def test_glossary_longest_match_suppression():
    g = _glossary()
    hits = g.lookup("2025年三季度的退款金额")
    amb = g.ambiguities(hits)
    # "退款金额" 命中应抑制 "金额",不触发歧义
    assert "金额" not in amb
    assert "退款金额" in {h.term for h in hits}


def test_glossary_ambiguity_detection():
    g = _glossary()
    hits = g.lookup("这个金额是多少")
    amb = g.ambiguities(hits)
    assert "金额" in amb and len(amb["金额"]) > 1


def test_schema_linking(semantic):
    linker = SchemaLinker(semantic.mdl)
    hits = linker.link("客户所属大区", top_k=5)
    assert any(h.model == "Customer" and h.column == "region" for h in hits)


def test_value_index_resolves_chinese_enum(semantic, warehouse):
    g = _glossary()
    idx = ValueIndex().build(semantic.mdl, warehouse)
    hits = idx.search("已退款的订单", glossary=g)
    assert any(h.actual_value == "refunded" for h in hits)
