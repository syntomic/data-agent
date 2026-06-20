"""检索编排:并行调三类检索 + 本体 glossary,组装 RetrievedContext。

对应 Agent 的 Retrieve 节点(README §3.4)。
"""

from __future__ import annotations

from typing import Optional

from data_agent.config import Settings
from data_agent.ontology.glossary import Glossary
from data_agent.retrieval.exemplar import ExemplarStore
from data_agent.retrieval.schema_linking import SchemaLinker
from data_agent.retrieval.value_index import ValueIndex
from data_agent.types import RetrievedContext


class Retriever:
    def __init__(
        self,
        schema_linker: SchemaLinker,
        value_index: ValueIndex,
        exemplars: ExemplarStore,
        glossary: Glossary,
        settings: Optional[Settings] = None,
    ):
        self.schema_linker = schema_linker
        self.value_index = value_index
        self.exemplars = exemplars
        self.glossary = glossary
        self.settings = settings or Settings()

    def retrieve(self, question: str) -> RetrievedContext:
        s = self.settings
        gloss_hits = self.glossary.lookup(question)
        ctx = RetrievedContext(
            columns=self.schema_linker.link(question, top_k=s.schema_top_k),
            values=self.value_index.search(
                question, glossary=self.glossary, top_k=s.value_top_k
            ),
            exemplars=self.exemplars.search(question, top_k=s.exemplar_top_k),
            glossary=gloss_hits,
            ambiguities=self.glossary.ambiguities(gloss_hits),
        )
        return ctx
