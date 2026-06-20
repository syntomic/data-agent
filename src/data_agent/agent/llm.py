"""LLM 客户端抽象(README §3.4 模型策略)。

规划 + SQL 生成用强模型(Claude 系列)。本模块提供 Anthropic 后端(lazy import),
缺失 SDK / API key 时返回 None,上层自动回退到确定性 heuristics —— 保证可离线。
"""

from __future__ import annotations

import json
import os
from typing import Optional, Protocol


class LLMClient(Protocol):
    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str: ...


class AnthropicClient:
    def __init__(self, model: str = "claude-fable-5"):
        import anthropic  # lazy

        self._client = anthropic.Anthropic()
        self.model = model

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str:
        msg = self._client.messages.create(
            model=self.model,
            max_tokens=2048,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        text = "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")
        if json_mode:
            return _extract_json(text)
        return text


def _extract_json(text: str) -> str:
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidate = text[start : end + 1]
        try:
            json.loads(candidate)
            return candidate
        except json.JSONDecodeError:
            pass
    return text


def get_llm(model: Optional[str] = None) -> Optional[LLMClient]:
    """有 anthropic SDK + ANTHROPIC_API_KEY 才返回客户端,否则 None。"""
    if not os.getenv("ANTHROPIC_API_KEY"):
        return None
    try:
        return AnthropicClient(model=model or "claude-fable-5")
    except Exception:  # noqa: BLE001
        return None
