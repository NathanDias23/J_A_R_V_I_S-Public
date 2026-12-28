# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenJarvis (https://github.com/open-jarvis/OpenJarvis), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): lazy SQLite WAL/FTS5 initialization and OWASP LLM02 PII redaction on traces.
"""Armazenamento SQLite FTS5 de traces e telemetria Intelligence-per-Watt (derivado do OpenJarvis).

Recursos absorvidos:
- TraceStore SQLite WAL + FTS5 com triggers de sincronização INSERT/DELETE/UPDATE (sem índice órfão);
- Métricas de eficiência: latência, tokens/s, razão local vs nuvem, custo estimado USD e estimativa
  de eficiência energética (tokens/Joule estimado) para acompanhar o objetivo local-first;
- Inicialização preguiçosa da conexão SQLite (zero custo no boot do JARVIS).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.security import redact_pii_and_secrets

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS oj_traces (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id        TEXT NOT NULL UNIQUE,
    query           TEXT NOT NULL DEFAULT '',
    agent           TEXT NOT NULL DEFAULT '',
    provider        TEXT NOT NULL DEFAULT '',
    model           TEXT NOT NULL DEFAULT '',
    is_local        INTEGER NOT NULL DEFAULT 0,
    result_preview  TEXT NOT NULL DEFAULT '',
    outcome         TEXT NOT NULL DEFAULT 'ok',
    latency_ms      REAL NOT NULL DEFAULT 0.0,
    tokens_est      INTEGER NOT NULL DEFAULT 0,
    cost_usd_est    REAL NOT NULL DEFAULT 0.0,
    energy_joules   REAL NOT NULL DEFAULT 0.0,
    created_at      REAL NOT NULL DEFAULT 0.0,
    metadata        TEXT NOT NULL DEFAULT '{}'
);

CREATE VIRTUAL TABLE IF NOT EXISTS oj_traces_fts USING fts5(
    trace_id, query, result_preview, agent,
    content='oj_traces',
    content_rowid='rowid',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS oj_traces_fts_ai AFTER INSERT ON oj_traces BEGIN
    INSERT INTO oj_traces_fts(rowid, trace_id, query, result_preview, agent)
    VALUES (new.rowid, new.trace_id, new.query, new.result_preview, new.agent);
END;

CREATE TRIGGER IF NOT EXISTS oj_traces_fts_ad AFTER DELETE ON oj_traces BEGIN
    INSERT INTO oj_traces_fts(oj_traces_fts, rowid, trace_id, query, result_preview, agent)
    VALUES ('delete', old.rowid, old.trace_id, old.query, old.result_preview, old.agent);
END;

CREATE TRIGGER IF NOT EXISTS oj_traces_fts_au AFTER UPDATE ON oj_traces BEGIN
    INSERT INTO oj_traces_fts(oj_traces_fts, rowid, trace_id, query, result_preview, agent)
    VALUES ('delete', old.rowid, old.trace_id, old.query, old.result_preview, old.agent);
    INSERT INTO oj_traces_fts(rowid, trace_id, query, result_preview, agent)
    VALUES (new.rowid, new.trace_id, new.query, new.result_preview, new.agent);
END;
"""

# Custos médios estimados em USD por 1M tokens (referência comparativa de economia local vs nuvem)
_COST_PER_1M_TOKENS: dict[str, float] = {
    "ollama": 0.0,
    "local": 0.0,
    "groq": 0.15,
    "gemini": 0.10,
    "openrouter": 0.0,
    "cerebras": 0.10,
    "nvidia": 0.0,
    "omniroute": 0.0,
    "openai": 0.60,
    "claude": 1.25,
}


@dataclass(frozen=True)
class TraceRecord:
    """Registro de uma execução rastreada pelo núcleo OpenJarvis."""

    query: str
    agent: str
    provider: str
    model: str
    is_local: bool
    result_preview: str
    latency_ms: float
    tokens_est: int
    outcome: str = "ok"
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def estimated_cost_usd(self) -> float:
        rate = _COST_PER_1M_TOKENS.get((self.provider or "").lower(), 0.25)
        return round((max(0, self.tokens_est) / 1_000_000.0) * rate, 6)

    @property
    def estimated_energy_joules(self) -> float:
        # Estimativa conservadora de potência média (local CPU/GPU ~25W vs rede/nuvem cliente ~6W)
        watts = 25.0 if self.is_local else 6.0
        return round(watts * max(0.001, self.latency_ms / 1000.0), 4)


@dataclass(frozen=True)
class EfficiencySnapshot:
    """Resumo agregado de eficiência estilo Intelligence-Per-Watt."""

    total_traces: int
    local_traces: int
    cloud_traces: int
    local_ratio_pct: float
    avg_latency_ms: float
    total_tokens_est: int
    avg_tokens_per_sec: float
    estimated_cost_usd: float
    estimated_energy_joules: float
    tokens_per_joule: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_traces": self.total_traces,
            "local_traces": self.local_traces,
            "cloud_traces": self.cloud_traces,
            "local_ratio_pct": self.local_ratio_pct,
            "avg_latency_ms": self.avg_latency_ms,
            "total_tokens_est": self.total_tokens_est,
            "avg_tokens_per_sec": self.avg_tokens_per_sec,
            "estimated_cost_usd": self.estimated_cost_usd,
            "estimated_energy_joules": self.estimated_energy_joules,
            "tokens_per_joule": self.tokens_per_joule,
        }


class OpenJarvisTraceStore:
    """Armazenamento local SQLite WAL + FTS5 thread-safe e com abertura preguiçosa."""

    def __init__(self, db_path: Path | str) -> None:
        self._db_path = ":memory:" if str(db_path) == ":memory:" else str(Path(db_path))
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def _ensure_conn(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
        self._conn = conn
        return conn

    @classmethod
    def _scrub_meta(cls, value: Any) -> Any:
        if isinstance(value, str):
            return redact_pii_and_secrets(value)
        if isinstance(value, dict):
            return {str(k): cls._scrub_meta(v) for k, v in value.items()}
        if isinstance(value, list):
            return [cls._scrub_meta(v) for v in value]
        return value

    def record(self, trace: TraceRecord) -> str:
        """Persiste um trace já sanitizado (sem segredos nem PII) no SQLite FTS5."""
        safe_query = redact_pii_and_secrets(trace.query)[:1000]
        safe_preview = redact_pii_and_secrets(trace.result_preview)[:1200]
        safe_meta = self._scrub_meta(trace.metadata or {})
        meta_json = json.dumps(safe_meta, ensure_ascii=False)
        with self._lock:
            conn = self._ensure_conn()
            conn.execute(
                """
                INSERT OR REPLACE INTO oj_traces (
                    trace_id, query, agent, provider, model, is_local,
                    result_preview, outcome, latency_ms, tokens_est,
                    cost_usd_est, energy_joules, created_at, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trace.trace_id,
                    safe_query,
                    trace.agent,
                    trace.provider,
                    trace.model,
                    1 if trace.is_local else 0,
                    safe_preview,
                    trace.outcome,
                    float(trace.latency_ms),
                    int(trace.tokens_est),
                    trace.estimated_cost_usd,
                    trace.estimated_energy_joules,
                    float(trace.created_at),
                    meta_json,
                ),
            )
            conn.commit()
        return trace.trace_id

    def search(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        """Busca traces anteriores usando índice invertido FTS5."""
        terms = [t.strip() for t in (query or "").split() if len(t.strip()) >= 2]
        if not terms:
            return self.recent(limit=limit)
        fts_query = " OR ".join(f'"{t.replace(chr(34), "")}"' for t in terms[:8])
        with self._lock:
            conn = self._ensure_conn()
            try:
                rows = conn.execute(
                    """
                    SELECT t.*
                    FROM oj_traces_fts f
                    JOIN oj_traces t ON t.rowid = f.rowid
                    WHERE oj_traces_fts MATCH ?
                    ORDER BY t.created_at DESC
                    LIMIT ?
                    """,
                    (fts_query, max(1, int(limit))),
                ).fetchall()
            except sqlite3.OperationalError:
                return self.recent(limit=limit)
            return [dict(r) for r in rows]

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._ensure_conn()
            rows = conn.execute(
                "SELECT * FROM oj_traces ORDER BY created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [dict(r) for r in rows]

    def efficiency_snapshot(self) -> EfficiencySnapshot:
        """Calcula métricas consolidadas de latência, local-first, custo e tokens/Joule."""
        with self._lock:
            if self._conn is None and self._db_path != ":memory:" and not Path(self._db_path).exists():
                return EfficiencySnapshot(0, 0, 0, 0.0, 0.0, 0, 0.0, 0.0, 0.0, 0.0)
            conn = self._ensure_conn()
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN is_local = 1 THEN 1 ELSE 0 END) AS local_n,
                    AVG(latency_ms) AS avg_lat,
                    SUM(tokens_est) AS tot_tok,
                    SUM(latency_ms) AS tot_lat,
                    SUM(cost_usd_est) AS tot_cost,
                    SUM(energy_joules) AS tot_energy
                FROM oj_traces
                """
            ).fetchone()
        total = int(row["total"] or 0)
        if total == 0:
            return EfficiencySnapshot(0, 0, 0, 0.0, 0.0, 0, 0.0, 0.0, 0.0, 0.0)
        local_n = int(row["local_n"] or 0)
        cloud_n = total - local_n
        tot_tok = int(row["tot_tok"] or 0)
        tot_lat_s = max(0.001, float(row["tot_lat"] or 0.0) / 1000.0)
        tot_energy = float(row["tot_energy"] or 0.0)
        return EfficiencySnapshot(
            total_traces=total,
            local_traces=local_n,
            cloud_traces=cloud_n,
            local_ratio_pct=round((local_n / total) * 100.0, 1),
            avg_latency_ms=round(float(row["avg_lat"] or 0.0), 1),
            total_tokens_est=tot_tok,
            avg_tokens_per_sec=round(tot_tok / tot_lat_s, 1),
            estimated_cost_usd=round(float(row["tot_cost"] or 0.0), 5),
            estimated_energy_joules=round(tot_energy, 3),
            tokens_per_joule=round(tot_tok / tot_energy, 2) if tot_energy > 0 else 0.0,
        )

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
