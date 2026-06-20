"""Value / Cell 检索(README §3.3b)。

过滤条件里的字面值:问题说"已退款",得知道 status 列实际枚举是 'refunded'。
离线对低基数 categorical 列抽 distinct values 建索引;查询时把问题里的词匹配到实际值。
结合 glossary.value_synonyms 处理中文→英文枚举的映射。
"""

from __future__ import annotations

from typing import Optional

from data_agent.retrieval.embeddings import LexicalScorer, Scorer
from data_agent.semantic.models import MDL
from data_agent.types import ValueHit


class ValueIndex:
    def __init__(self, scorer: Optional[Scorer] = None):
        self.scorer = scorer or LexicalScorer()
        # (model, column) -> [values]
        self._index: dict[tuple[str, str], list[str]] = {}

    def build(self, mdl: MDL, warehouse, low_cardinality_max: int = 200) -> "ValueIndex":  # type: ignore[no-untyped-def]
        for m in mdl.models:
            ref = m.table_reference
            if not warehouse.table_exists(ref.schema_, ref.table):
                continue
            for c in m.columns:
                if not c.is_categorical:
                    continue
                vals = warehouse.distinct_values(
                    ref.schema_, ref.table, c.name, cap=low_cardinality_max + 1
                )
                if len(vals) <= low_cardinality_max:
                    self._index[(m.name, c.name)] = [str(v) for v in vals]
        return self

    def add(self, model: str, column: str, values: list[str]) -> None:
        self._index[(model, column)] = list(values)

    def search(
        self,
        question: str,
        *,
        glossary=None,
        top_k: int = 5,
        threshold: float = 0.3,
    ) -> list[ValueHit]:
        q = question.lower()
        hits: list[ValueHit] = []
        for (model, column), values in self._index.items():
            for v in values:
                vl = str(v).lower()
                score = 0.0
                # 直接子串命中(英文枚举)
                if vl in q:
                    score = 1.0
                else:
                    score = self.scorer.score(question, str(v))
                # glossary 中文 → 枚举映射
                if glossary is not None:
                    for token in _zh_tokens(question):
                        mapped = glossary.resolve_value(model, column, token)
                        if mapped is not None and str(mapped) == str(v):
                            score = max(score, 1.0)
                if score >= threshold:
                    hits.append(
                        ValueHit(
                            model=model,
                            column=column,
                            nl_token=question,
                            actual_value=str(v),
                            score=round(score, 4),
                        )
                    )
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:top_k]


def _zh_tokens(text: str) -> list[str]:
    import re

    # 简单切分:连续中文片段 + 其 2/3-gram
    spans = re.findall(r"[一-鿿]+", text)
    out: list[str] = []
    for s in spans:
        out.append(s)
        for n in (2, 3):
            for i in range(len(s) - n + 1):
                out.append(s[i : i + n])
    return out
