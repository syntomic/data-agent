"""数据仓库连接与沙箱执行(Mini profile: DuckDB)。

只读语义靠验证层保证(禁 DDL/DML);此处负责:连接、EXPLAIN(dry-run)、
带 LIMIT/timeout 的取数。生产环境换成 BigQuery/Snowflake/Doris 时,只需替换本类
+ sqlglot transpile,上层不动。
"""

from __future__ import annotations

import threading
from typing import Optional

import duckdb

from data_agent.types import QueryResult


class QueryTimeout(RuntimeError):
    pass


class Warehouse:
    def __init__(self, path: str = ":memory:"):
        self._conn = duckdb.connect(path)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #
    def explain(self, sql: str) -> str:
        """dry-run:验证可执行性,不取数。"""
        with self._lock:
            rows = self._conn.execute(f"EXPLAIN {sql}").fetchall()
        return "\n".join(str(r[-1]) for r in rows)

    def estimate_cost(self, sql: str) -> Optional[float]:
        """用 EXPLAIN 的基数估算近似 cost(扫描行量级)。"""
        try:
            with self._lock:
                rows = self._conn.execute(f"EXPLAIN {sql}").fetchall()
        except duckdb.Error:
            return None
        text = "\n".join(str(r[-1]) for r in rows)
        # DuckDB EXPLAIN 里形如 "~1234" 的基数估计;取最大值作为粗略 cost
        import re

        cards = [int(x) for x in re.findall(r"~(\d+)", text)]
        return float(max(cards)) if cards else None

    def execute(
        self,
        sql: str,
        *,
        limit: Optional[int] = None,
        timeout_s: Optional[int] = None,
    ) -> QueryResult:
        """带超时与可选 LIMIT 的取数。"""
        run_sql = sql
        if limit is not None and " limit " not in sql.lower():
            run_sql = f"SELECT * FROM ({sql.rstrip(';')}) AS _q LIMIT {limit}"

        result: dict = {}
        error: dict = {}

        def _run() -> None:
            try:
                with self._lock:
                    cur = self._conn.cursor()
                    cur.execute(run_sql)
                    cols = [d[0] for d in cur.description] if cur.description else []
                    rows = cur.fetchall()
                result["cols"] = cols
                result["rows"] = rows
            except Exception as e:  # noqa: BLE001 - 透传给上层处理
                error["e"] = e

        if timeout_s:
            t = threading.Thread(target=_run, daemon=True)
            t.start()
            t.join(timeout_s)
            if t.is_alive():
                try:
                    self._conn.interrupt()
                except Exception:  # noqa: BLE001
                    pass
                raise QueryTimeout(f"query exceeded {timeout_s}s")
        else:
            _run()

        if error:
            raise error["e"]

        cols = result.get("cols", [])
        rows = [list(r) for r in result.get("rows", [])]
        truncated = limit is not None and len(rows) >= limit
        return QueryResult(columns=cols, rows=rows, row_count=len(rows), truncated=truncated)

    # ------------------------------------------------------------------ #
    def distinct_values(self, schema: str, table: str, column: str, cap: int = 1000) -> list:
        with self._lock:
            rows = self._conn.execute(
                f'SELECT DISTINCT "{column}" FROM "{schema}"."{table}" '
                f'WHERE "{column}" IS NOT NULL LIMIT {cap}'
            ).fetchall()
        return [r[0] for r in rows]

    def table_exists(self, schema: str, table: str) -> bool:
        with self._lock:
            rows = self._conn.execute(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = ? AND table_name = ?",
                [schema, table],
            ).fetchall()
        return bool(rows)

    def raw(self) -> duckdb.DuckDBPyConnection:
        return self._conn
