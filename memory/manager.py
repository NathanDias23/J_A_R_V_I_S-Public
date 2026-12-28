"""Gerenciador de memória contínua (curto/longo prazo) com SQLite no HD Externo (D:\\) + fallback local."""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core.models import local_now
from core.router import normalize_text
from core.security import redact_secrets
from memory.models import ConversationTurn, LearningEntry, RoutineItem, UserPreference
from memory.semantic import HybridSemanticIndex, reciprocal_rank_fusion

VALID_LEARNING_CATEGORIES = {"preferencia", "habito", "correcao", "decisao", "nota"}


class MemoryManager:
    """Gerencia buffer rápido em RAM, cache de contexto e banco persistente SQLite em D:\\ (com fallback local)."""

    def __init__(
        self,
        database_path: Path,
        short_term_limit: int = 20,
        storage_manager: Any = None,
        database_filename: str | None = None,
    ) -> None:
        self._fallback_db_path = Path(database_path).resolve()
        self._db_filename = database_filename or self._fallback_db_path.name
        self._storage = storage_manager
        self._short_term_limit = max(5, short_term_limit)
        self._short_term: deque[ConversationTurn] = deque(maxlen=self._short_term_limit)
        self._lock = threading.RLock()
        self._logger = logging.getLogger("jarvis.memory")
        self._semantic = HybridSemanticIndex()

        # Cache em RAM de contexto recente (evita 4 aberturas SQLite a cada prompt do LLM!)
        self._mutation_version = 0
        self._cache_ttl_s = 10.0
        self._prefs_cache: tuple[float, list[UserPreference]] | None = None
        self._learnings_cache: tuple[float, list[LearningEntry]] | None = None
        self._routine_cache: tuple[float, list[RoutineItem]] | None = None

        self._initialized_dbs: set[Path] = set()
        self._using_external = False
        self._db_path = self._resolve_active_db(force_probe=True)
        self._init_schema(self._db_path)

        # Se conectou em D:\ (HD externo) e existe histórico local anterior, migra/sincroniza automaticamente!
        if self._using_external and self._fallback_db_path.exists() and self._fallback_db_path != self._db_path:
            self.sync_fallback_to_external()

        self._hydrate_short_term()

    def _resolve_active_db(self, force_probe: bool = False) -> Path:
        if self._storage is not None and hasattr(self._storage, "resolve_memory_database_path"):
            path, using_ext = self._storage.resolve_memory_database_path(
                filename=self._db_filename,
                fallback_path=self._fallback_db_path,
                force_probe=force_probe,
            )
            self._using_external = using_ext
            return path
        self._using_external = False
        self._fallback_db_path.parent.mkdir(parents=True, exist_ok=True)
        return self._fallback_db_path

    @property
    def database_path(self) -> Path:
        return self._db_path

    @property
    def using_external_drive(self) -> bool:
        return self._using_external

    def storage_summary(self) -> dict[str, Any]:
        return {
            "database_path": str(self._db_path),
            "fallback_path": str(self._fallback_db_path),
            "using_external_drive": self._using_external,
        }

    def _invalidate_caches(self) -> None:
        self._prefs_cache = None
        self._learnings_cache = None
        self._routine_cache = None
        self._mutation_version += 1

    @contextmanager
    def _connect(self, db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
        target = db_path or self._db_path
        if target not in self._initialized_dbs and db_path is None:
            self._init_schema(target)
        conn = sqlite3.connect(target, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        try:
            yield conn
            conn.commit()
        except sqlite3.Error:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    user_text TEXT NOT NULL,
                    assistant_text TEXT NOT NULL,
                    skill_name TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS learnings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL,
                    content TEXT NOT NULL,
                    context TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS routine_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    time_label TEXT NOT NULL,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    due_label TEXT NOT NULL DEFAULT 'hoje',
                    due_at TEXT NOT NULL DEFAULT '',
                    notified INTEGER NOT NULL DEFAULT 0,
                    notes TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scheduled_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    schedule_spec TEXT NOT NULL,
                    command_text TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_run_at TEXT NOT NULL DEFAULT '',
                    next_run_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS affiliate_offer_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    niche TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    url TEXT NOT NULL DEFAULT '',
                    price_brl REAL NOT NULL DEFAULT 0.0,
                    original_price_brl REAL NOT NULL DEFAULT 0.0,
                    discount_pct REAL NOT NULL DEFAULT 0.0,
                    commission_pct REAL NOT NULL DEFAULT 0.0,
                    score REAL NOT NULL DEFAULT 0.0,
                    captured_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS growth_projects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    client TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ativo',
                    revenue_brl REAL NOT NULL DEFAULT 0.0,
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS growth_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_name TEXT NOT NULL DEFAULT 'geral',
                    metric_name TEXT NOT NULL,
                    value REAL NOT NULL DEFAULT 0.0,
                    unit TEXT NOT NULL DEFAULT 'BRL',
                    period TEXT NOT NULL DEFAULT 'mensal',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_conversations_ts ON conversations(timestamp);
                CREATE INDEX IF NOT EXISTS idx_learnings_category ON learnings(category);
                CREATE INDEX IF NOT EXISTS idx_routine_active_time ON routine_items(active, time_label);
                CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status, id);
                CREATE INDEX IF NOT EXISTS idx_growth_metrics_proj ON growth_metrics(project_name, created_at);
                CREATE INDEX IF NOT EXISTS idx_sched_jobs_next ON scheduled_jobs(enabled, next_run_at);
                CREATE INDEX IF NOT EXISTS idx_aff_hist_niche ON affiliate_offer_history(niche, captured_at);
                """
            )
            # Migração segura para bancos existentes em D:\JARVIS_KB sem due_at/notified
            rem_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(reminders)").fetchall()}
            if "due_at" not in rem_cols:
                conn.execute("ALTER TABLE reminders ADD COLUMN due_at TEXT NOT NULL DEFAULT ''")
            if "notified" not in rem_cols:
                conn.execute("ALTER TABLE reminders ADD COLUMN notified INTEGER NOT NULL DEFAULT 0")
            self._init_fts5(conn)
            self._semantic.ensure_schema(conn)
            conn.commit()
            self._initialized_dbs.add(db_path)
        finally:
            conn.close()

    def _init_fts5(self, conn: sqlite3.Connection) -> None:
        """Cria índices SQLite FTS5 (insensíveis a acentos) para conversas e aprendizados."""
        try:
            conn.executescript(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts USING fts5(
                    user_text,
                    assistant_text,
                    skill_name,
                    content='conversations',
                    content_rowid='id',
                    tokenize='unicode61 remove_diacritics 2'
                );
                CREATE TRIGGER IF NOT EXISTS conversations_ai AFTER INSERT ON conversations BEGIN
                    INSERT INTO conversations_fts(rowid, user_text, assistant_text, skill_name)
                    VALUES (new.id, new.user_text, new.assistant_text, new.skill_name);
                END;
                CREATE TRIGGER IF NOT EXISTS conversations_ad AFTER DELETE ON conversations BEGIN
                    INSERT INTO conversations_fts(conversations_fts, rowid, user_text, assistant_text, skill_name)
                    VALUES ('delete', old.id, old.user_text, old.assistant_text, old.skill_name);
                END;
                CREATE TRIGGER IF NOT EXISTS conversations_au AFTER UPDATE ON conversations BEGIN
                    INSERT INTO conversations_fts(conversations_fts, rowid, user_text, assistant_text, skill_name)
                    VALUES ('delete', old.id, old.user_text, old.assistant_text, old.skill_name);
                    INSERT INTO conversations_fts(rowid, user_text, assistant_text, skill_name)
                    VALUES (new.id, new.user_text, new.assistant_text, new.skill_name);
                END;

                CREATE VIRTUAL TABLE IF NOT EXISTS learnings_fts USING fts5(
                    category,
                    content,
                    context,
                    content='learnings',
                    content_rowid='id',
                    tokenize='unicode61 remove_diacritics 2'
                );
                CREATE TRIGGER IF NOT EXISTS learnings_ai AFTER INSERT ON learnings BEGIN
                    INSERT INTO learnings_fts(rowid, category, content, context)
                    VALUES (new.id, new.category, new.content, new.context);
                END;
                CREATE TRIGGER IF NOT EXISTS learnings_ad AFTER DELETE ON learnings BEGIN
                    INSERT INTO learnings_fts(learnings_fts, rowid, category, content, context)
                    VALUES ('delete', old.id, old.category, old.content, old.context);
                END;
                CREATE TRIGGER IF NOT EXISTS learnings_au AFTER UPDATE ON learnings BEGIN
                    INSERT INTO learnings_fts(learnings_fts, rowid, category, content, context)
                    VALUES ('delete', old.id, old.category, old.content, old.context);
                    INSERT INTO learnings_fts(rowid, category, content, context)
                    VALUES (new.id, new.category, new.content, new.context);
                END;
                """
            )
            # Backfill idempotente via *_fts_docsize (COUNT(*) em FTS5 external-content lê a tabela base!)
            conv_total = int(conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0])
            conv_fts_total = int(conn.execute("SELECT COUNT(*) FROM conversations_fts_docsize").fetchone()[0])
            if conv_total > 0 and conv_fts_total == 0:
                conn.execute("INSERT INTO conversations_fts(conversations_fts) VALUES('rebuild')")
            learn_total = int(conn.execute("SELECT COUNT(*) FROM learnings").fetchone()[0])
            learn_fts_total = int(conn.execute("SELECT COUNT(*) FROM learnings_fts_docsize").fetchone()[0])
            if learn_total > 0 and learn_fts_total == 0:
                conn.execute("INSERT INTO learnings_fts(learnings_fts) VALUES('rebuild')")
        except sqlite3.OperationalError as exc:
            self._logger.debug("SQLite FTS5 indisponível neste ambiente (%s); usando LIKE fallback.", exc)

    @staticmethod
    def _build_fts_query(query: str) -> str:
        tokens = [t for t in re.findall(r"[A-Za-zÀ-ÿ0-9_]{2,}", query.strip()) if t]
        if not tokens:
            return ""
        return " AND ".join(f'"{tok}"*' for tok in tokens[:6])

    def _ensure_active_target(self) -> None:
        """Verifica se o disco externo D: conectou/desconectou, sincroniza pendências e ajusta destino."""
        if self._storage is None:
            return
        with self._lock:
            prev_ext = self._using_external
            new_path = self._resolve_active_db(force_probe=False)
            if new_path != self._db_path:
                self._logger.info("Banco de memória alternado: %s -> %s", self._db_path, new_path)
                self._db_path = new_path
                if new_path not in self._initialized_dbs or not new_path.exists():
                    self._init_schema(new_path)
                if self._using_external and not prev_ext and self._fallback_db_path.exists():
                    self.sync_fallback_to_external()
                self._invalidate_caches()
                self._hydrate_short_term()

    def sync_fallback_to_external(self) -> dict[str, int]:
        """Sincroniza conversas, preferências, aprendizados, rotina, lembretes e métricas do fallback para D:\\ sem duplicar."""
        synced = {
            "conversations": 0,
            "preferences": 0,
            "learnings": 0,
            "routine_items": 0,
            "reminders": 0,
            "growth_projects": 0,
            "growth_metrics": 0,
        }
        with self._lock:
            target = self._resolve_active_db(force_probe=True)
            if not self._using_external or not self._fallback_db_path.exists() or target == self._fallback_db_path:
                return synced
            self._db_path = target
            self._init_schema(target)
            try:
                with self._connect(self._fallback_db_path) as fb_conn, self._connect(target) as ext_conn:
                    # 1) Conversas (dedup por timestamp + user_text + channel)
                    existing_conv = {
                        (str(r["timestamp"]), str(r["channel"]), str(r["user_text"]))
                        for r in ext_conn.execute("SELECT timestamp, channel, user_text FROM conversations").fetchall()
                    }
                    for r in fb_conn.execute(
                        "SELECT timestamp, channel, user_text, assistant_text, skill_name FROM conversations ORDER BY id ASC"
                    ).fetchall():
                        key = (str(r["timestamp"]), str(r["channel"]), str(r["user_text"]))
                        if key not in existing_conv:
                            ext_conn.execute(
                                "INSERT INTO conversations (timestamp, channel, user_text, assistant_text, skill_name) VALUES (?, ?, ?, ?, ?)",
                                (r["timestamp"], r["channel"], r["user_text"], r["assistant_text"], r["skill_name"]),
                            )
                            existing_conv.add(key)
                            synced["conversations"] += 1

                    # 2) Preferências (mantém mais recente)
                    for r in fb_conn.execute("SELECT key, value, updated_at FROM preferences").fetchall():
                        cur = ext_conn.execute("SELECT updated_at FROM preferences WHERE key = ?", (r["key"],)).fetchone()
                        if cur is None or str(r["updated_at"]) > str(cur["updated_at"]):
                            ext_conn.execute(
                                "INSERT INTO preferences (key, value, updated_at) VALUES (?, ?, ?) "
                                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                                (r["key"], r["value"], r["updated_at"]),
                            )
                            synced["preferences"] += 1

                    # 3) Aprendizados (dedup por category + content)
                    existing_learn = {
                        (str(r["category"]), str(r["content"]))
                        for r in ext_conn.execute("SELECT category, content FROM learnings").fetchall()
                    }
                    for r in fb_conn.execute("SELECT category, content, context, created_at FROM learnings ORDER BY id ASC").fetchall():
                        key = (str(r["category"]), str(r["content"]))
                        if key not in existing_learn:
                            ext_conn.execute(
                                "INSERT INTO learnings (category, content, context, created_at) VALUES (?, ?, ?, ?)",
                                (r["category"], r["content"], r["context"], r["created_at"]),
                            )
                            existing_learn.add(key)
                            synced["learnings"] += 1

                    # 4) Rotina (dedup por time_label + title)
                    existing_rot = {
                        (str(r["time_label"]), str(r["title"]))
                        for r in ext_conn.execute("SELECT time_label, title FROM routine_items").fetchall()
                    }
                    for r in fb_conn.execute(
                        "SELECT time_label, title, notes, active, created_at FROM routine_items ORDER BY id ASC"
                    ).fetchall():
                        key = (str(r["time_label"]), str(r["title"]))
                        if key not in existing_rot:
                            ext_conn.execute(
                                "INSERT INTO routine_items (time_label, title, notes, active, created_at) VALUES (?, ?, ?, ?, ?)",
                                (r["time_label"], r["title"], r["notes"], r["active"], r["created_at"]),
                            )
                            existing_rot.add(key)
                            synced["routine_items"] += 1

                    fb_tables = {
                        str(r[0])
                        for r in fb_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    }
                    # 5) Lembretes (dedup por title + due_label + created_at)
                    if "reminders" in fb_tables:
                        fb_rem_cols = {str(r[1]) for r in fb_conn.execute("PRAGMA table_info(reminders)").fetchall()}
                        has_due_at = "due_at" in fb_rem_cols
                        has_notified = "notified" in fb_rem_cols
                        sel_sql = (
                            "SELECT title, due_label, "
                            + ("due_at, " if has_due_at else "'' AS due_at, ")
                            + ("notified, " if has_notified else "0 AS notified, ")
                            + "notes, status, created_at FROM reminders ORDER BY id ASC"
                        )
                        existing_rem = {
                            (str(r["title"]), str(r["due_label"]), str(r["created_at"]))
                            for r in ext_conn.execute("SELECT title, due_label, created_at FROM reminders").fetchall()
                        }
                        for r in fb_conn.execute(sel_sql).fetchall():
                            key = (str(r["title"]), str(r["due_label"]), str(r["created_at"]))
                            if key not in existing_rem:
                                ext_conn.execute(
                                    "INSERT INTO reminders (title, due_label, due_at, notified, notes, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (r["title"], r["due_label"], r["due_at"], r["notified"], r["notes"], r["status"], r["created_at"]),
                                )
                                existing_rem.add(key)
                                synced["reminders"] += 1

                    # 5b) Tarefas agendadas recorrentes
                    if "scheduled_jobs" in fb_tables:
                        existing_jobs = {
                            (str(r["name"]), str(r["schedule_spec"]), str(r["command_text"]))
                            for r in ext_conn.execute("SELECT name, schedule_spec, command_text FROM scheduled_jobs").fetchall()
                        }
                        for r in fb_conn.execute(
                            "SELECT name, schedule_spec, command_text, enabled, last_run_at, next_run_at, created_at FROM scheduled_jobs ORDER BY id ASC"
                        ).fetchall():
                            key = (str(r["name"]), str(r["schedule_spec"]), str(r["command_text"]))
                            if key not in existing_jobs:
                                ext_conn.execute(
                                    "INSERT INTO scheduled_jobs (name, schedule_spec, command_text, enabled, last_run_at, next_run_at, created_at) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (r["name"], r["schedule_spec"], r["command_text"], r["enabled"], r["last_run_at"], r["next_run_at"], r["created_at"]),
                                )
                                existing_jobs.add(key)

                    # 5c) Histórico de ofertas/preços de afiliados
                    if "affiliate_offer_history" in fb_tables:
                        existing_aff = {
                            (str(r["title"]), float(r["price_brl"]), str(r["captured_at"]))
                            for r in ext_conn.execute("SELECT title, price_brl, captured_at FROM affiliate_offer_history").fetchall()
                        }
                        for r in fb_conn.execute(
                            "SELECT niche, source, title, url, price_brl, original_price_brl, discount_pct, commission_pct, score, captured_at "
                            "FROM affiliate_offer_history ORDER BY id ASC"
                        ).fetchall():
                            key = (str(r["title"]), float(r["price_brl"]), str(r["captured_at"]))
                            if key not in existing_aff:
                                ext_conn.execute(
                                    "INSERT INTO affiliate_offer_history (niche, source, title, url, price_brl, original_price_brl, discount_pct, commission_pct, score, captured_at) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    (
                                        r["niche"], r["source"], r["title"], r["url"], r["price_brl"],
                                        r["original_price_brl"], r["discount_pct"], r["commission_pct"], r["score"], r["captured_at"],
                                    ),
                                )
                                existing_aff.add(key)

                    # 6) Projetos de crescimento (mantém mais recente por name)
                    if "growth_projects" in fb_tables:
                        for r in fb_conn.execute(
                            "SELECT name, client, status, revenue_brl, notes, updated_at FROM growth_projects"
                        ).fetchall():
                            cur = ext_conn.execute(
                                "SELECT updated_at FROM growth_projects WHERE name = ?", (r["name"],)
                            ).fetchone()
                            if cur is None or str(r["updated_at"]) > str(cur["updated_at"]):
                                ext_conn.execute(
                                    "INSERT INTO growth_projects (name, client, status, revenue_brl, notes, updated_at) "
                                    "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                                    "client=excluded.client, status=excluded.status, revenue_brl=excluded.revenue_brl, "
                                    "notes=excluded.notes, updated_at=excluded.updated_at",
                                    (r["name"], r["client"], r["status"], r["revenue_brl"], r["notes"], r["updated_at"]),
                                )
                                synced["growth_projects"] += 1

                    # 7) Métricas de crescimento (dedup por project_name + metric_name + value + created_at)
                    if "growth_metrics" in fb_tables:
                        existing_met = {
                            (str(r["project_name"]), str(r["metric_name"]), float(r["value"]), str(r["created_at"]))
                            for r in ext_conn.execute(
                                "SELECT project_name, metric_name, value, created_at FROM growth_metrics"
                            ).fetchall()
                        }
                        for r in fb_conn.execute(
                            "SELECT project_name, metric_name, value, unit, period, notes, created_at FROM growth_metrics ORDER BY id ASC"
                        ).fetchall():
                            key = (str(r["project_name"]), str(r["metric_name"]), float(r["value"]), str(r["created_at"]))
                            if key not in existing_met:
                                ext_conn.execute(
                                    "INSERT INTO growth_metrics (project_name, metric_name, value, unit, period, notes, created_at) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (
                                        r["project_name"],
                                        r["metric_name"],
                                        r["value"],
                                        r["unit"],
                                        r["period"],
                                        r["notes"],
                                        r["created_at"],
                                    ),
                                )
                                existing_met.add(key)
                                synced["growth_metrics"] += 1
                self._invalidate_caches()
            except sqlite3.Error as exc:
                self._logger.warning("Falha ao sincronizar memória local -> disco externo: %s", exc)
        return synced

    def _hydrate_short_term(self) -> None:
        try:
            with self._lock, self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, timestamp, channel, user_text, assistant_text, skill_name
                    FROM conversations
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (self._short_term_limit,),
                ).fetchall()
                self._short_term.clear()
                for row in reversed(rows):
                    self._short_term.append(
                        ConversationTurn(
                            id=int(row["id"]),
                            timestamp=str(row["timestamp"]),
                            channel=str(row["channel"]),
                            user_text=str(row["user_text"]),
                            assistant_text=str(row["assistant_text"]),
                            skill_name=str(row["skill_name"]),
                        )
                    )
        except sqlite3.Error as exc:
            self._logger.warning("Não foi possível hidratar memória de curto prazo: %s", exc)

    # ------------------------------------------------------------------
    # Histórico de conversas
    # ------------------------------------------------------------------
    def record_turn(
        self,
        user_text: str,
        assistant_text: str,
        skill_name: str = "core",
        channel: str = "terminal",
    ) -> ConversationTurn:
        """Salva um turno na memória de curto e longo prazo (thread-safe)."""
        self._ensure_active_target()
        ts = local_now().isoformat(timespec="seconds")
        safe_user = redact_secrets(user_text)
        safe_assistant = redact_secrets(assistant_text)
        turn_id: int | None = None
        with self._lock:
            try:
                with self._connect() as conn:
                    cursor = conn.execute(
                        """
                        INSERT INTO conversations (timestamp, channel, user_text, assistant_text, skill_name)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (ts, channel, safe_user, safe_assistant, skill_name),
                    )
                    turn_id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
                    if turn_id:
                        self._semantic.upsert(conn, "conversation", turn_id, f"{safe_user} {safe_assistant[:400]}")
            except sqlite3.Error as exc:
                self._logger.error("Erro ao gravar conversa na memória persistente: %s", exc)
                # Se falhou no disco externo, grava no fallback local para nunca perder dados
                if self._using_external and self._db_path != self._fallback_db_path:
                    try:
                        self._init_schema(self._fallback_db_path)
                        with self._connect(self._fallback_db_path) as fb_conn:
                            cursor = fb_conn.execute(
                                "INSERT INTO conversations (timestamp, channel, user_text, assistant_text, skill_name) VALUES (?, ?, ?, ?, ?)",
                                (ts, channel, safe_user, safe_assistant, skill_name),
                            )
                            turn_id = int(cursor.lastrowid) if cursor.lastrowid is not None else None
                            if turn_id:
                                self._semantic.upsert(
                                    fb_conn, "conversation", turn_id, f"{safe_user} {safe_assistant[:400]}"
                                )
                    except sqlite3.Error:
                        pass

            turn = ConversationTurn(
                id=turn_id,
                timestamp=ts,
                channel=channel,
                user_text=safe_user,
                assistant_text=safe_assistant,
                skill_name=skill_name,
            )
            self._short_term.append(turn)
            return turn

    def get_recent_turns(self, limit: int = 10) -> list[ConversationTurn]:
        """Retorna os turnos mais recentes (da memória curta em RAM)."""
        with self._lock:
            turns = list(self._short_term)
        return turns[-max(1, limit) :]

    def search_history(self, query: str, limit: int = 10) -> list[ConversationTurn]:
        """Busca no histórico completo de conversas usando FTS5 (sem acentos, ranqueado) + fallback LIKE."""
        self._ensure_active_target()
        lim = max(1, limit)
        fts_q = self._build_fts_query(query)
        rows = []
        with self._connect() as conn:
            if fts_q:
                try:
                    rows = conn.execute(
                        """
                        SELECT c.id, c.timestamp, c.channel, c.user_text, c.assistant_text, c.skill_name
                        FROM conversations_fts f
                        JOIN conversations c ON c.id = f.rowid
                        WHERE conversations_fts MATCH ?
                        ORDER BY bm25(conversations_fts), c.id DESC
                        LIMIT ?
                        """,
                        (fts_q, lim),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            if not rows:
                escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                rows = conn.execute(
                    """
                    SELECT id, timestamp, channel, user_text, assistant_text, skill_name
                    FROM conversations
                    WHERE user_text LIKE ? ESCAPE '\\' OR assistant_text LIKE ? ESCAPE '\\'
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (pattern, pattern, lim),
                ).fetchall()

            # Fusão híbrida FTS5 + Vetores Semânticos Locais (RRF)
            sem_hits = self._semantic.search_similar(conn, "conversation", query, limit=lim, min_score=0.28)
            if sem_hits:
                lex_ids = [int(r["id"]) for r in rows]
                fused_ids = reciprocal_rank_fusion(lex_ids, sem_hits, limit=lim)
                if fused_ids:
                    ph = ",".join("?" for _ in fused_ids)
                    by_id = {
                        int(r["id"]): r
                        for r in conn.execute(
                            f"SELECT id, timestamp, channel, user_text, assistant_text, skill_name FROM conversations WHERE id IN ({ph})",
                            fused_ids,
                        ).fetchall()
                    }
                    rows = [by_id[i] for i in fused_ids if i in by_id]
        return [
            ConversationTurn(
                id=int(r["id"]),
                timestamp=str(r["timestamp"]),
                channel=str(r["channel"]),
                user_text=str(r["user_text"]),
                assistant_text=str(r["assistant_text"]),
                skill_name=str(r["skill_name"]),
            )
            for r in rows
        ]

    def clear_old_conversations(self, keep_last: int = 50) -> int:
        """Remove conversas antigas mantendo apenas os últimos `keep_last` registros."""
        self._ensure_active_target()
        keep = max(0, int(keep_last))
        with self._lock:
            with self._connect() as conn:
                if keep == 0:
                    cur = conn.execute("DELETE FROM conversations")
                else:
                    cur = conn.execute(
                        """
                        DELETE FROM conversations
                        WHERE id NOT IN (SELECT id FROM conversations ORDER BY id DESC LIMIT ?)
                        """,
                        (keep,),
                    )
                deleted = int(cur.rowcount or 0)
            self._hydrate_short_term()
            return deleted

    # ------------------------------------------------------------------
    # Preferências do usuário
    # ------------------------------------------------------------------
    def set_preference(self, key: str, value: str) -> UserPreference:
        self._ensure_active_target()
        clean_key = key.strip().lower()
        clean_val = value.strip()
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO preferences (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (clean_key, clean_val, ts),
                )
            self._prefs_cache = None
            self._mutation_version += 1
        return UserPreference(key=clean_key, value=clean_val, updated_at=ts)

    def get_preference(self, key: str, default: str | None = None) -> str | None:
        self._ensure_active_target()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM preferences WHERE key = ?",
                (key.strip().lower(),),
            ).fetchone()
        return str(row["value"]) if row else default

    def list_preferences(self) -> list[UserPreference]:
        self._ensure_active_target()
        now = time.monotonic()
        with self._lock:
            if self._prefs_cache is not None and (now - self._prefs_cache[0]) < self._cache_ttl_s:
                return list(self._prefs_cache[1])
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT key, value, updated_at FROM preferences ORDER BY key ASC"
                ).fetchall()
            out = [
                UserPreference(
                    key=str(r["key"]),
                    value=str(r["value"]),
                    updated_at=str(r["updated_at"]),
                )
                for r in rows
            ]
            self._prefs_cache = (now, out)
            return list(out)

    def delete_preference(self, key: str) -> bool:
        """Remove uma preferência salva pela chave."""
        self._ensure_active_target()
        clean_key = key.strip().lower()
        if not clean_key:
            return False
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM preferences WHERE key = ?", (clean_key,))
                removed = int(cur.rowcount or 0) > 0
            if removed:
                self._prefs_cache = None
                self._mutation_version += 1
            return removed

    # ------------------------------------------------------------------
    # Aprendizados contínuos
    # ------------------------------------------------------------------
    def add_learning(
        self,
        content: str,
        category: str = "nota",
        context: str = "",
    ) -> LearningEntry:
        self._ensure_active_target()
        cat = category.strip().lower()
        if cat not in VALID_LEARNING_CATEGORIES:
            cat = "nota"
        safe_content = redact_secrets(content.strip())
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO learnings (category, content, context, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (cat, safe_content, context.strip(), ts),
                )
                entry_id = int(cursor.lastrowid) if cursor.lastrowid is not None else 0
                if entry_id:
                    self._semantic.upsert(conn, "learning", entry_id, f"[{cat}] {safe_content} {context.strip()}")
            self._learnings_cache = None
            self._mutation_version += 1
        return LearningEntry(
            id=entry_id,
            category=cat,
            content=safe_content,
            context=context.strip(),
            created_at=ts,
        )

    def list_learnings(self, category: str | None = None, limit: int = 15) -> list[LearningEntry]:
        self._ensure_active_target()
        now = time.monotonic()
        with self._lock:
            if (
                category is None
                and limit <= 15
                and self._learnings_cache is not None
                and (now - self._learnings_cache[0]) < self._cache_ttl_s
            ):
                return list(self._learnings_cache[1][: max(1, limit)])
            with self._connect() as conn:
                if category:
                    rows = conn.execute(
                        """
                        SELECT id, category, content, context, created_at
                        FROM learnings
                        WHERE category = ?
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (category.strip().lower(), max(1, limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, category, content, context, created_at
                        FROM learnings
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (max(15, limit),),
                    ).fetchall()
            out = [
                LearningEntry(
                    id=int(r["id"]),
                    category=str(r["category"]),
                    content=str(r["content"]),
                    context=str(r["context"]),
                    created_at=str(r["created_at"]),
                )
                for r in rows
            ]
            if category is None:
                self._learnings_cache = (now, out)
            return out[: max(1, limit)]

    def search_learnings(self, query: str, limit: int = 10) -> list[LearningEntry]:
        """Busca aprendizados com FTS5 (insensível a acentos) + fallback LIKE."""
        self._ensure_active_target()
        lim = max(1, limit)
        fts_q = self._build_fts_query(query)
        rows = []
        with self._connect() as conn:
            if fts_q:
                try:
                    rows = conn.execute(
                        """
                        SELECT l.id, l.category, l.content, l.context, l.created_at
                        FROM learnings_fts f
                        JOIN learnings l ON l.id = f.rowid
                        WHERE learnings_fts MATCH ?
                        ORDER BY bm25(learnings_fts), l.id DESC
                        LIMIT ?
                        """,
                        (fts_q, lim),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            if not rows:
                escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped}%"
                rows = conn.execute(
                    """
                    SELECT id, category, content, context, created_at
                    FROM learnings
                    WHERE content LIKE ? ESCAPE '\\' OR context LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\'
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (pattern, pattern, pattern, lim),
                ).fetchall()

            # Busca Semântica Híbrida (FTS5 + Embeddings Vetoriais Locais via RRF)
            sem_hits = self._semantic.search_similar(conn, "learning", query, limit=lim, min_score=0.25)
            if sem_hits:
                lex_ids = [int(r["id"]) for r in rows]
                fused_ids = reciprocal_rank_fusion(lex_ids, sem_hits, limit=lim)
                if fused_ids:
                    ph = ",".join("?" for _ in fused_ids)
                    by_id = {
                        int(r["id"]): r
                        for r in conn.execute(
                            f"SELECT id, category, content, context, created_at FROM learnings WHERE id IN ({ph})",
                            fused_ids,
                        ).fetchall()
                    }
                    rows = [by_id[i] for i in fused_ids if i in by_id]
        return [
            LearningEntry(
                id=int(r["id"]),
                category=str(r["category"]),
                content=str(r["content"]),
                context=str(r["context"]),
                created_at=str(r["created_at"]),
            )
            for r in rows
        ]

    def delete_learning(self, target: str | int) -> int:
        """Remove aprendizado por ID numérico ou correspondência explícita no conteúdo (nunca por categoria/canal)."""
        self._ensure_active_target()
        raw = str(target).strip().lstrip("#")
        if not raw:
            return 0
        with self._lock:
            with self._connect() as conn:
                if raw.isdigit():
                    cur = conn.execute("DELETE FROM learnings WHERE id = ?", (int(raw),))
                    removed = int(cur.rowcount or 0)
                    if removed:
                        self._semantic.delete(conn, "learning", int(raw))
                else:
                    target_norm = normalize_text(raw)
                    rows = conn.execute("SELECT id, content FROM learnings ORDER BY id DESC").fetchall()
                    ids = [int(r["id"]) for r in rows if target_norm and target_norm in normalize_text(str(r["content"]))][:3]
                    if not ids:
                        return 0
                    placeholders = ",".join("?" for _ in ids)
                    cur = conn.execute(f"DELETE FROM learnings WHERE id IN ({placeholders})", ids)
                    removed = int(cur.rowcount or 0)
                    for lid in ids:
                        self._semantic.delete(conn, "learning", lid)
            if removed > 0:
                self._learnings_cache = None
                self._mutation_version += 1
            return removed

    # ------------------------------------------------------------------
    # Rotina diária
    # ------------------------------------------------------------------
    def add_routine_item(self, time_label: str, title: str, notes: str = "") -> RoutineItem:
        self._ensure_active_target()
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO routine_items (time_label, title, notes, active, created_at)
                    VALUES (?, ?, ?, 1, ?)
                    """,
                    (time_label.strip(), title.strip(), notes.strip(), ts),
                )
                item_id = int(cursor.lastrowid) if cursor.lastrowid is not None else 0
            self._routine_cache = None
            self._mutation_version += 1
        return RoutineItem(
            id=item_id,
            time_label=time_label.strip(),
            title=title.strip(),
            notes=notes.strip(),
            active=True,
            created_at=ts,
        )

    def list_routine(self, only_active: bool = True) -> list[RoutineItem]:
        self._ensure_active_target()
        now = time.monotonic()
        with self._lock:
            if only_active and self._routine_cache is not None and (now - self._routine_cache[0]) < self._cache_ttl_s:
                return list(self._routine_cache[1])
            query = (
                "SELECT id, time_label, title, notes, active, created_at FROM routine_items "
                + ("WHERE active = 1 " if only_active else "")
                + "ORDER BY time_label ASC, id ASC"
            )
            with self._connect() as conn:
                rows = conn.execute(query).fetchall()
            out = [
                RoutineItem(
                    id=int(r["id"]),
                    time_label=str(r["time_label"]),
                    title=str(r["title"]),
                    notes=str(r["notes"]),
                    active=bool(r["active"]),
                    created_at=str(r["created_at"]),
                )
                for r in rows
            ]
            if only_active:
                self._routine_cache = (now, out)
            return list(out)

    def deactivate_routine_item(self, target: str | int) -> int:
        """Desativa item(ns) da rotina diária pelo ID numérico ou trecho do título (insensível a acentos PT-BR)."""
        self._ensure_active_target()
        raw = str(target).strip().lstrip("#")
        if not raw:
            return 0
        with self._lock:
            with self._connect() as conn:
                if raw.isdigit():
                    cur = conn.execute("UPDATE routine_items SET active = 0 WHERE id = ? AND active = 1", (int(raw),))
                    updated = int(cur.rowcount or 0)
                else:
                    target_norm = normalize_text(raw)
                    rows = conn.execute("SELECT id, title FROM routine_items WHERE active = 1").fetchall()
                    ids = [int(r["id"]) for r in rows if target_norm and target_norm in normalize_text(str(r["title"]))]
                    if not ids:
                        return 0
                    placeholders = ",".join("?" for _ in ids)
                    cur = conn.execute(f"UPDATE routine_items SET active = 0 WHERE id IN ({placeholders})", ids)
                    updated = int(cur.rowcount or 0)
            if updated > 0:
                self._routine_cache = None
                self._mutation_version += 1
            return updated

    # ------------------------------------------------------------------
    # Lembretes rápidos com due_at ISO (Ilha Dinâmica + Agendador Proativo)
    # ------------------------------------------------------------------
    def add_reminder(
        self,
        title: str,
        due_label: str = "hoje",
        notes: str = "",
        due_at: str = "",
    ) -> dict[str, Any]:
        from core.scheduler import parse_ptbr_due_datetime

        self._ensure_active_target()
        clean_title = redact_secrets(title.strip())
        clean_due = (due_label.strip() or "hoje")[:60]
        clean_notes = redact_secrets(notes.strip())
        resolved_due_at = due_at.strip()
        if not resolved_due_at:
            parsed_dt = parse_ptbr_due_datetime(clean_due)
            if parsed_dt is not None:
                resolved_due_at = parsed_dt.isoformat(timespec="seconds")
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO reminders (title, due_label, due_at, notified, notes, status, created_at) VALUES (?, ?, ?, 0, ?, 'pending', ?)",
                    (clean_title, clean_due, resolved_due_at, clean_notes, ts),
                )
                rid = int(cur.lastrowid) if cur.lastrowid is not None else 0
            self._mutation_version += 1
        return {
            "id": rid,
            "title": clean_title,
            "due_label": clean_due,
            "due_at": resolved_due_at,
            "notified": False,
            "notes": clean_notes,
            "status": "pending",
            "created_at": ts,
        }

    def list_reminders(self, status: str = "pending", limit: int = 25) -> list[dict[str, Any]]:
        self._ensure_active_target()
        st = (status or "pending").strip().lower()
        with self._connect() as conn:
            if st == "all":
                rows = conn.execute(
                    "SELECT id, title, due_label, due_at, notified, notes, status, created_at FROM reminders ORDER BY status DESC, id DESC LIMIT ?",
                    (max(1, limit),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, title, due_label, due_at, notified, notes, status, created_at FROM reminders WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (st, max(1, limit)),
                ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "title": str(r["title"]),
                "due_label": str(r["due_label"]),
                "due_at": str(r["due_at"] or ""),
                "notified": bool(r["notified"]),
                "notes": str(r["notes"]),
                "status": str(r["status"]),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    def get_due_reminders(self, now_iso: str) -> list[dict[str, Any]]:
        self._ensure_active_target()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, title, due_label, due_at, notes, status, created_at FROM reminders "
                "WHERE status = 'pending' AND notified = 0 AND due_at != '' AND due_at <= ? ORDER BY due_at ASC",
                (now_iso,),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "title": str(r["title"]),
                "due_label": str(r["due_label"]),
                "due_at": str(r["due_at"]),
                "notes": str(r["notes"]),
                "status": str(r["status"]),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    def mark_reminder_notified(self, reminder_id: int) -> bool:
        self._ensure_active_target()
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute("UPDATE reminders SET notified = 1 WHERE id = ?", (int(reminder_id),))
                ok = int(cur.rowcount or 0) > 0
            if ok:
                self._mutation_version += 1
            return ok

    # ------------------------------------------------------------------
    # Tarefas Recorrentes Agendadas (Cron interno)
    # ------------------------------------------------------------------
    def add_scheduled_job(
        self,
        name: str,
        schedule_spec: str,
        command_text: str,
        next_run_at: str = "",
    ) -> dict[str, Any]:
        from core.scheduler import compute_next_schedule_run

        self._ensure_active_target()
        clean_name = redact_secrets(name.strip()) or command_text.strip()[:40]
        clean_spec = schedule_spec.strip()
        clean_cmd = redact_secrets(command_text.strip())
        resolved_next = next_run_at.strip()
        if not resolved_next:
            nxt = compute_next_schedule_run(clean_spec)
            if nxt is not None:
                resolved_next = nxt.isoformat(timespec="seconds")
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO scheduled_jobs (name, schedule_spec, command_text, enabled, last_run_at, next_run_at, created_at) "
                    "VALUES (?, ?, ?, 1, '', ?, ?)",
                    (clean_name, clean_spec, clean_cmd, resolved_next, ts),
                )
                jid = int(cur.lastrowid) if cur.lastrowid is not None else 0
            self._mutation_version += 1
        return {
            "id": jid,
            "name": clean_name,
            "schedule_spec": clean_spec,
            "command_text": clean_cmd,
            "enabled": True,
            "last_run_at": "",
            "next_run_at": resolved_next,
            "created_at": ts,
        }

    def list_scheduled_jobs(self, limit: int = 30) -> list[dict[str, Any]]:
        self._ensure_active_target()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, schedule_spec, command_text, enabled, last_run_at, next_run_at, created_at "
                "FROM scheduled_jobs ORDER BY enabled DESC, id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "name": str(r["name"]),
                "schedule_spec": str(r["schedule_spec"]),
                "command_text": str(r["command_text"]),
                "enabled": bool(r["enabled"]),
                "last_run_at": str(r["last_run_at"] or ""),
                "next_run_at": str(r["next_run_at"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    def get_due_scheduled_jobs(self, now_iso: str) -> list[dict[str, Any]]:
        self._ensure_active_target()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, schedule_spec, command_text, enabled, last_run_at, next_run_at, created_at "
                "FROM scheduled_jobs WHERE enabled = 1 AND next_run_at != '' AND next_run_at <= ? ORDER BY next_run_at ASC",
                (now_iso,),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "name": str(r["name"]),
                "schedule_spec": str(r["schedule_spec"]),
                "command_text": str(r["command_text"]),
                "enabled": True,
                "last_run_at": str(r["last_run_at"] or ""),
                "next_run_at": str(r["next_run_at"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    def mark_scheduled_job_ran(self, job_id: int, last_run_at: str, next_run_at: str) -> bool:
        self._ensure_active_target()
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "UPDATE scheduled_jobs SET last_run_at = ?, next_run_at = ? WHERE id = ?",
                    (last_run_at, next_run_at, int(job_id)),
                )
                return int(cur.rowcount or 0) > 0

    def delete_scheduled_job(self, target: str | int) -> int:
        self._ensure_active_target()
        raw = str(target).strip().lstrip("#")
        if not raw:
            return 0
        with self._lock:
            with self._connect() as conn:
                if raw.isdigit():
                    cur = conn.execute("DELETE FROM scheduled_jobs WHERE id = ?", (int(raw),))
                    removed = int(cur.rowcount or 0)
                else:
                    t_norm = normalize_text(raw)
                    rows = conn.execute("SELECT id, name FROM scheduled_jobs").fetchall()
                    ids = [int(r["id"]) for r in rows if t_norm and t_norm in normalize_text(str(r["name"]))][:3]
                    if not ids:
                        return 0
                    ph = ",".join("?" for _ in ids)
                    cur = conn.execute(f"DELETE FROM scheduled_jobs WHERE id IN ({ph})", ids)
                    removed = int(cur.rowcount or 0)
            if removed > 0:
                self._mutation_version += 1
            return removed

    # ------------------------------------------------------------------
    # Histórico de Ofertas & Preços de Afiliados (Detecção de Queda Real)
    # ------------------------------------------------------------------
    def record_affiliate_offer(
        self,
        niche: str,
        title: str,
        price_brl: float,
        source: str = "",
        url: str = "",
        original_price_brl: float = 0.0,
        discount_pct: float = 0.0,
        commission_pct: float = 0.0,
        score: float = 0.0,
    ) -> dict[str, Any]:
        self._ensure_active_target()
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "INSERT INTO affiliate_offer_history "
                    "(niche, source, title, url, price_brl, original_price_brl, discount_pct, commission_pct, score, captured_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        niche.strip().lower(),
                        source.strip(),
                        title.strip()[:220],
                        url.strip()[:500],
                        float(price_brl),
                        float(original_price_brl or price_brl),
                        float(discount_pct),
                        float(commission_pct),
                        float(score),
                        ts,
                    ),
                )
                oid = int(cur.lastrowid) if cur.lastrowid is not None else 0
        return {"id": oid, "niche": niche, "title": title, "price_brl": float(price_brl), "captured_at": ts}

    def get_previous_offer_price(self, title: str, url: str = "") -> float | None:
        """Retorna o último preço registrado para uma oferta (por URL ou título) para detectar queda real."""
        self._ensure_active_target()
        with self._connect() as conn:
            row = None
            if url.strip():
                row = conn.execute(
                    "SELECT price_brl FROM affiliate_offer_history WHERE url = ? ORDER BY id DESC LIMIT 1",
                    (url.strip(),),
                ).fetchone()
            if row is None and title.strip():
                row = conn.execute(
                    "SELECT price_brl FROM affiliate_offer_history WHERE lower(title) = lower(?) ORDER BY id DESC LIMIT 1",
                    (title.strip()[:220],),
                ).fetchone()
        return float(row["price_brl"]) if row is not None else None

    def list_affiliate_history(self, niche: str | None = None, limit: int = 25) -> list[dict[str, Any]]:
        self._ensure_active_target()
        with self._connect() as conn:
            if niche:
                rows = conn.execute(
                    "SELECT id, niche, source, title, url, price_brl, original_price_brl, discount_pct, commission_pct, score, captured_at "
                    "FROM affiliate_offer_history WHERE niche = ? ORDER BY id DESC LIMIT ?",
                    (niche.strip().lower(), max(1, limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, niche, source, title, url, price_brl, original_price_brl, discount_pct, commission_pct, score, captured_at "
                    "FROM affiliate_offer_history ORDER BY id DESC LIMIT ?",
                    (max(1, limit),),
                ).fetchall()
        return [dict(r) for r in rows]

    def complete_reminder(self, target: str | int) -> int:
        self._ensure_active_target()
        raw = str(target).strip().lstrip("#")
        if not raw:
            return 0
        with self._lock:
            with self._connect() as conn:
                if raw.isdigit():
                    cur = conn.execute("UPDATE reminders SET status = 'done' WHERE id = ? AND status != 'done'", (int(raw),))
                    updated = int(cur.rowcount or 0)
                else:
                    t_norm = normalize_text(raw)
                    rows = conn.execute("SELECT id, title FROM reminders WHERE status = 'pending'").fetchall()
                    ids = [int(r["id"]) for r in rows if t_norm and t_norm in normalize_text(str(r["title"]))][:3]
                    if not ids:
                        return 0
                    ph = ",".join("?" for _ in ids)
                    cur = conn.execute(f"UPDATE reminders SET status = 'done' WHERE id IN ({ph})", ids)
                    updated = int(cur.rowcount or 0)
            if updated > 0:
                self._mutation_version += 1
            return updated

    def delete_reminder(self, target: str | int) -> int:
        self._ensure_active_target()
        raw = str(target).strip().lstrip("#")
        if not raw:
            return 0
        with self._lock:
            with self._connect() as conn:
                if raw.isdigit():
                    cur = conn.execute("DELETE FROM reminders WHERE id = ?", (int(raw),))
                    removed = int(cur.rowcount or 0)
                else:
                    t_norm = normalize_text(raw)
                    rows = conn.execute("SELECT id, title FROM reminders").fetchall()
                    ids = [int(r["id"]) for r in rows if t_norm and t_norm in normalize_text(str(r["title"]))][:3]
                    if not ids:
                        return 0
                    ph = ",".join("?" for _ in ids)
                    cur = conn.execute(f"DELETE FROM reminders WHERE id IN ({ph})", ids)
                    removed = int(cur.rowcount or 0)
            if removed > 0:
                self._mutation_version += 1
            return removed

    # ------------------------------------------------------------------
    # Parceria de Crescimento: Projetos, Clientes e Métricas de Receita
    # ------------------------------------------------------------------
    def upsert_project(
        self,
        name: str,
        client: str = "",
        status: str = "ativo",
        revenue_brl: float = 0.0,
        notes: str = "",
    ) -> dict[str, Any]:
        self._ensure_active_target()
        clean_name = redact_secrets(name.strip())
        clean_client = redact_secrets(client.strip())
        clean_status = (status.strip().lower() or "ativo")[:32]
        clean_notes = redact_secrets(notes.strip())
        rev = float(revenue_brl)
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO growth_projects (name, client, status, revenue_brl, notes, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        client = CASE WHEN excluded.client != '' THEN excluded.client ELSE growth_projects.client END,
                        status = excluded.status,
                        revenue_brl = excluded.revenue_brl,
                        notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE growth_projects.notes END,
                        updated_at = excluded.updated_at
                    """,
                    (clean_name, clean_client, clean_status, rev, clean_notes, ts),
                )
                row = conn.execute(
                    "SELECT id, name, client, status, revenue_brl, notes, updated_at FROM growth_projects WHERE name = ?",
                    (clean_name,),
                ).fetchone()
            self._mutation_version += 1
        return {
            "id": int(row["id"]) if row else 0,
            "name": clean_name,
            "client": str(row["client"]) if row else clean_client,
            "status": str(row["status"]) if row else clean_status,
            "revenue_brl": float(row["revenue_brl"]) if row else rev,
            "notes": str(row["notes"]) if row else clean_notes,
            "updated_at": str(row["updated_at"]) if row else ts,
        }

    def list_projects(self, limit: int = 25) -> list[dict[str, Any]]:
        self._ensure_active_target()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, name, client, status, revenue_brl, notes, updated_at "
                "FROM growth_projects ORDER BY updated_at DESC, id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "name": str(r["name"]),
                "client": str(r["client"]),
                "status": str(r["status"]),
                "revenue_brl": float(r["revenue_brl"]),
                "notes": str(r["notes"]),
                "updated_at": str(r["updated_at"]),
            }
            for r in rows
        ]

    def record_metric(
        self,
        project_name: str,
        metric_name: str,
        value: float,
        unit: str = "BRL",
        period: str = "mensal",
        notes: str = "",
    ) -> dict[str, Any]:
        self._ensure_active_target()
        proj = redact_secrets((project_name or "geral").strip())
        mname = redact_secrets(metric_name.strip().lower() or "receita")
        val = float(value)
        clean_unit = (unit.strip().upper() or "BRL")[:16]
        clean_period = (period.strip().lower() or "mensal")[:24]
        clean_notes = redact_secrets(notes.strip())
        ts = local_now().isoformat(timespec="seconds")
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO growth_metrics (project_name, metric_name, value, unit, period, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (proj, mname, val, clean_unit, clean_period, clean_notes, ts),
                )
                mid = int(cur.lastrowid) if cur.lastrowid is not None else 0
            self._mutation_version += 1
        return {
            "id": mid,
            "project_name": proj,
            "metric_name": mname,
            "value": val,
            "unit": clean_unit,
            "period": clean_period,
            "notes": clean_notes,
            "created_at": ts,
        }

    def list_metrics(self, project_name: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        self._ensure_active_target()
        with self._connect() as conn:
            if project_name:
                rows = conn.execute(
                    "SELECT id, project_name, metric_name, value, unit, period, notes, created_at "
                    "FROM growth_metrics WHERE lower(project_name) = lower(?) ORDER BY id DESC LIMIT ?",
                    (project_name.strip(), max(1, limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, project_name, metric_name, value, unit, period, notes, created_at "
                    "FROM growth_metrics ORDER BY id DESC LIMIT ?",
                    (max(1, limit),),
                ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "project_name": str(r["project_name"]),
                "metric_name": str(r["metric_name"]),
                "value": float(r["value"]),
                "unit": str(r["unit"]),
                "period": str(r["period"]),
                "notes": str(r["notes"]),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        ]

    def summarize_revenue(self, period: str | None = None) -> dict[str, Any]:
        """Consolida receita de projetos e métricas registradas."""
        projects = self.list_projects(limit=100)
        metrics = self.list_metrics(limit=200)
        if period:
            p_low = period.strip().lower()
            metrics = [m for m in metrics if m["period"].lower() == p_low]
        rev_metrics = [m for m in metrics if m["unit"] == "BRL" or "receita" in m["metric_name"] or "faturamento" in m["metric_name"]]
        metrics_total = round(sum(m["value"] for m in rev_metrics), 2)
        projects_total = round(sum(p["revenue_brl"] for p in projects), 2)
        return {
            "period": period or "geral",
            "projects_count": len(projects),
            "projects_revenue_brl": projects_total,
            "metrics_revenue_brl": metrics_total,
            "combined_revenue_brl": round(max(projects_total, metrics_total) if (projects_total and metrics_total) else (projects_total + metrics_total), 2),
            "metrics_count": len(metrics),
        }

    def get_stats(self) -> dict[str, Any]:
        self._ensure_active_target()
        with self._connect() as conn:
            conv_count = int(conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0])
            pref_count = int(conn.execute("SELECT COUNT(*) FROM preferences").fetchone()[0])
            learn_count = int(conn.execute("SELECT COUNT(*) FROM learnings").fetchone()[0])
            routine_count = int(
                conn.execute("SELECT COUNT(*) FROM routine_items WHERE active = 1").fetchone()[0]
            )
            rem_count = int(
                conn.execute("SELECT COUNT(*) FROM reminders WHERE status = 'pending'").fetchone()[0]
            )
            proj_count = int(conn.execute("SELECT COUNT(*) FROM growth_projects").fetchone()[0])
            met_count = int(conn.execute("SELECT COUNT(*) FROM growth_metrics").fetchone()[0])
        return {
            "conversations": conv_count,
            "preferences": pref_count,
            "learnings": learn_count,
            "routine_items": routine_count,
            "reminders_pending": rem_count,
            "growth_projects": proj_count,
            "growth_metrics": met_count,
            "short_term_loaded": len(self._short_term),
            "using_external_drive": self._using_external,
            "database_path": str(self._db_path),
        }
