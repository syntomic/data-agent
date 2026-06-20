"""检索 / 上下文层(Retrieval)。README §3.3。

三类检索:(a) schema linking、(b) value/cell、(c) few-shot 范例。
embedding 可选(BGE-zh);缺失时回退到 lexical 相似度(中文 char n-gram + token 重叠),
保证可离线运行。
"""

from data_agent.retrieval.embeddings import LexicalScorer, get_scorer
from data_agent.retrieval.exemplar import ExemplarStore
from data_agent.retrieval.retriever import Retriever
from data_agent.retrieval.schema_linking import SchemaLinker
from data_agent.retrieval.value_index import ValueIndex

__all__ = [
    "ExemplarStore",
    "LexicalScorer",
    "Retriever",
    "SchemaLinker",
    "ValueIndex",
    "get_scorer",
]
