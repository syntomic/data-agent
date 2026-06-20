"""Schema Linking 检索(README §3.3a)。

从所有 model/column 里召回与问题相关的少数列,把上下文从"几千列"压到"几十列"。
信号:列名/注释/显示名的相似度 + 命中加权。分层(model → column)。
"""

from __future__ import annotations

from typing import Optional

from data_agent.retrieval.embeddings import LexicalScorer, Scorer
from data_agent.semantic.models import MDL
from data_agent.types import ColumnHit


class SchemaLinker:
    def __init__(self, mdl: MDL, scorer: Optional[Scorer] = None):
        self.mdl = mdl
        self.scorer = scorer or LexicalScorer()
        # 预构建候选:(model, column, 检索文本)
        self._candidates: list[tuple[str, str, str, Optional[str]]] = []
        for m in mdl.models:
            mlabel = m.display_name or m.name
            for c in m.columns:
                text = " ".join(
                    filter(None, [mlabel, m.name, c.name, c.comment or ""])
                )
                self._candidates.append((m.name, c.name, text, c.comment))

    def link(self, question: str, top_k: int = 12) -> list[ColumnHit]:
        texts = [t for _, _, t, _ in self._candidates]
        ranked = self.scorer.rank(question, texts)
        hits: list[ColumnHit] = []
        for idx, score in ranked[:top_k]:
            if score <= 0:
                continue
            model, col, _, comment = self._candidates[idx]
            hits.append(ColumnHit(model=model, column=col, score=round(score, 4), comment=comment))
        return hits
