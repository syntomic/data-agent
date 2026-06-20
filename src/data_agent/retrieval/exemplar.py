"""Few-shot 范例检索 + 成功回写(README §3.3c / §3.4 末节)。

向量库存 (问题, 验证通过的 SQL, 用到的 metric/table)。成功执行的查询自动回写,
形成正反馈 —— agent 越用越准。这里用 JSONL 持久化 + lexical/embedding 召回。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from data_agent.retrieval.embeddings import LexicalScorer, Scorer
from data_agent.types import ExemplarHit


class ExemplarStore:
    def __init__(self, path: Optional[str | Path] = None, scorer: Optional[Scorer] = None):
        self.path = Path(path) if path else None
        self.scorer = scorer or LexicalScorer()
        self._items: list[dict] = []
        if self.path and self.path.exists():
            self._load()

    def _load(self) -> None:
        assert self.path is not None
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                self._items.append(json.loads(line))

    def add(
        self,
        question: str,
        sql: str,
        *,
        metrics: Optional[list[str]] = None,
        tables: Optional[list[str]] = None,
        persist: bool = True,
    ) -> None:
        item = {
            "question": question,
            "sql": sql,
            "metrics": metrics or [],
            "tables": tables or [],
        }
        # 去重:同问题只保留最新
        self._items = [i for i in self._items if i["question"] != question]
        self._items.append(item)
        if persist and self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")

    def search(self, question: str, top_k: int = 3) -> list[ExemplarHit]:
        if not self._items:
            return []
        texts = [i["question"] for i in self._items]
        ranked = self.scorer.rank(question, texts)
        out: list[ExemplarHit] = []
        for idx, score in ranked[:top_k]:
            if score <= 0:
                continue
            it = self._items[idx]
            out.append(
                ExemplarHit(
                    question=it["question"],
                    sql=it["sql"],
                    metrics=it.get("metrics", []),
                    tables=it.get("tables", []),
                    score=round(score, 4),
                )
            )
        return out

    def __len__(self) -> int:
        return len(self._items)
