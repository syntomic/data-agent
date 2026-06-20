"""相似度打分:lexical fallback + 可选 BGE-zh embedding。

README 推荐中文用 BGE-zh;但为保证可离线/可测试,默认用 lexical scorer
(中文 char bi-gram + 英文 token 重叠的 Jaccard/Dice 混合)。装了
sentence-transformers 且指定模型时自动切换到向量余弦。
"""

from __future__ import annotations

import re
from typing import Protocol


def _tokens(text: str) -> set[str]:
    text = text.lower()
    # 英文/数字 token
    en = set(re.findall(r"[a-z0-9_]+", text))
    # 中文 char bi-gram(对中文召回更稳)
    han = re.findall(r"[一-鿿]", text)
    bigrams = {han[i] + han[i + 1] for i in range(len(han) - 1)}
    singles = set(han)
    return en | bigrams | singles


class Scorer(Protocol):
    def score(self, query: str, candidate: str) -> float: ...


class LexicalScorer:
    """无依赖的 lexical 相似度(Dice 系数 over mixed tokens)。"""

    def score(self, query: str, candidate: str) -> float:
        a, b = _tokens(query), _tokens(candidate)
        if not a or not b:
            return 0.0
        inter = len(a & b)
        return 2 * inter / (len(a) + len(b))

    def rank(self, query: str, candidates: list[str]) -> list[tuple[int, float]]:
        scored = [(i, self.score(query, c)) for i, c in enumerate(candidates)]
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored


class EmbeddingScorer:
    """可选:sentence-transformers (BGE-zh) 余弦相似度。"""

    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # lazy

        self._model = SentenceTransformer(model_name)

    def _embed(self, texts: list[str]):
        return self._model.encode(texts, normalize_embeddings=True)

    def score(self, query: str, candidate: str) -> float:
        import numpy as np

        q, c = self._embed([query, candidate])
        return float(np.dot(q, c))

    def rank(self, query: str, candidates: list[str]) -> list[tuple[int, float]]:
        import numpy as np

        if not candidates:
            return []
        qv = self._embed([query])[0]
        cv = self._embed(candidates)
        sims = cv @ qv
        order = np.argsort(-sims)
        return [(int(i), float(sims[i])) for i in order]


def get_scorer(model_name: str | None = None) -> Scorer:
    """优先用 embedding(若可用),否则 lexical。"""
    if model_name:
        try:
            return EmbeddingScorer(model_name)  # type: ignore[return-value]
        except Exception:  # noqa: BLE001 - 依赖缺失/下载失败 → 回退
            pass
    return LexicalScorer()
