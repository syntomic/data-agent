"""业务术语表 + 实体消歧(README §3.2)。

text-to-SQL grounding 里最难的是实体消歧。本层把业务术语(含同义词)映射到语义层的
model/metric/dimension;当一个 NL 词映射到多个目标时,标记为歧义 → 触发 Clarify
(而不是默默选第一个)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from data_agent.types import GlossaryHit


@dataclass
class Term:
    term: str
    kind: str  # model | metric | dimension
    maps_to: list[str]
    synonyms: list[str] = field(default_factory=list)

    def all_surfaces(self) -> list[str]:
        return [self.term, *self.synonyms]


class Glossary:
    def __init__(
        self,
        terms: list[Term],
        value_synonyms: Optional[dict[str, dict[str, str]]] = None,
        entity_resolution: Optional[list[dict]] = None,
    ):
        self.terms = terms
        self.value_synonyms = value_synonyms or {}
        self.entity_resolution = entity_resolution or []

    @classmethod
    def from_file(cls, path: str | Path) -> "Glossary":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        terms = [
            Term(
                term=t["term"],
                kind=t["kind"],
                maps_to=list(t["maps_to"]),
                synonyms=list(t.get("synonyms", [])),
            )
            for t in data.get("terms", [])
        ]
        return cls(
            terms,
            value_synonyms=data.get("value_synonyms", {}),
            entity_resolution=data.get("entity_resolution", []),
        )

    # ------------------------------------------------------------------ #
    def lookup(self, question: str) -> list[GlossaryHit]:
        """在问题里匹配术语/同义词。最长匹配优先 + span 抑制:

        "退款金额" 命中后,其覆盖的字符区间内的短词("金额")不再单独命中,
        避免把更具体的词误判成歧义词。
        """
        q = question.lower()
        surfaces: list[tuple[str, Term]] = []
        for t in self.terms:
            for s in t.all_surfaces():
                surfaces.append((s.lower(), t))
        surfaces.sort(key=lambda x: len(x[0]), reverse=True)

        claimed: list[tuple[int, int]] = []  # 已占用的字符区间
        hits: list[GlossaryHit] = []
        seen: set[str] = set()

        def overlaps(start: int, end: int) -> bool:
            return any(not (end <= s or start >= e) for s, e in claimed)

        for surface, term in surfaces:
            if not surface:
                continue
            start = q.find(surface)
            while start != -1:
                end = start + len(surface)
                if not overlaps(start, end):
                    claimed.append((start, end))
                    if term.term not in seen:
                        seen.add(term.term)
                        hits.append(
                            GlossaryHit(
                                term=term.term,
                                maps_to=term.maps_to,
                                kind=term.kind,  # type: ignore[arg-type]
                                score=1.0,
                            )
                        )
                    break
                start = q.find(surface, start + 1)
        return hits

    def ambiguities(self, hits: list[GlossaryHit]) -> dict[str, list[str]]:
        """命中里映射到多个目标的术语 = 歧义。"""
        return {h.term: h.maps_to for h in hits if len(h.maps_to) > 1}

    def resolve_value(self, model: str, column: str, nl_token: str) -> Optional[str]:
        """NL 字面值 → 列实际枚举值(如 '已退款' → 'refunded')。"""
        key = f"{model}.{column}"
        return self.value_synonyms.get(key, {}).get(nl_token)

    def normalized_metrics(self, hits: list[GlossaryHit]) -> list[str]:
        out: list[str] = []
        for h in hits:
            if h.kind == "metric" and len(h.maps_to) == 1:
                out.extend(h.maps_to)
        return out

    def normalized_dimensions(self, hits: list[GlossaryHit]) -> list[str]:
        out: list[str] = []
        for h in hits:
            if h.kind == "dimension" and len(h.maps_to) == 1:
                out.extend(h.maps_to)
        return out
