"""可观测:全链路 trace + audit log(README §3.7)。

每条 query 记录:谁、何时、问了什么、走哪条路径、生成的 SQL、repair 次数、
结果规模、latency。审计 + 合规 + 调优依据。
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class AuditRecord:
    trace_id: str
    user_id: str
    question: str
    intent: Optional[str] = None
    route: Optional[str] = None
    sql: Optional[str] = None
    metrics: list[str] = field(default_factory=list)
    repair_count: int = 0
    row_count: Optional[int] = None
    success: bool = False
    latency_ms: Optional[float] = None
    error: Optional[str] = None
    ts: float = field(default_factory=time.time)


class Tracer:
    """轻量 span 计时器,挂在一次请求生命周期上。"""

    def __init__(self, trace_id: Optional[str] = None):
        self.trace_id = trace_id or uuid.uuid4().hex[:16]
        self._t0 = time.perf_counter()
        self.spans: list[dict[str, Any]] = []

    def mark(self, node: str, **fields: Any) -> None:
        self.spans.append(
            {"node": node, "t_ms": round((time.perf_counter() - self._t0) * 1000, 2), **fields}
        )

    @property
    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000, 2)


class AuditLog:
    """append-only 审计日志(JSONL)。生产环境换成集中式日志/数仓表即可。"""

    def __init__(self, path: Optional[str | Path] = None):
        self.path = Path(path) if path else None
        self.records: list[AuditRecord] = []

    def write(self, record: AuditRecord) -> None:
        self.records.append(record)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
