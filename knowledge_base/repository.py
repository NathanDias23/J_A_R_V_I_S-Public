"""Repositório SQLite + Segundo Cérebro Obsidian (Markdown com YAML frontmatter e MOC)."""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

from core.models import local_now
from core.security import redact_secrets
from knowledge_base.models import KnowledgeEntry, StorageStatus
from knowledge_base.storage import ExternalDriveManager
from memory.semantic import HybridSemanticIndex, reciprocal_rank_fusion


def _slugify(value: str, fallback: str = "geral") -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_str = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_str.lower()).strip("-")
    return slug[:60] or fallback


def _yaml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()


class KnowledgeBaseRepository:
    """Persiste e consulta o Segundo Cérebro no HD externo com failover automático."""

    def __init__(self, storage_manager: ExternalDriveManager) -> None:
        self._storage = storage_manager
        self._logger = logging.getLogger("jarvis.knowledge_base")
        self._lock = threading.RLock()
        self._mutation_version = 0
        self._semantic = HybridSemanticIndex()
        self._initialized_dbs: set[Path] = set()
        self._status = self._storage.resolve_storage(force_probe=True)
        self._ensure_schema(self._status.database_path)

    def get_status(self, refresh: bool = True, force_probe: bool = False) -> StorageStatus:
        """Reavalia a presença do HD externo e retorna o status atualizado sem rodar DDL redundante."""
        with self._lock:
            if refresh:
                new_status = self._storage.resolve_storage(force_probe=force_probe)
                db_changed = new_status.database_path != self._status.database_path
                if db_changed:
                    self._logger.info(
                        "Destino da base de conhecimento alterado: %s -> %s",
                        self._status.active_root,
                        new_status.active_root,
                    )
                self._status = new_status
                if db_changed or new_status.database_path not in self._initialized_dbs or not new_status.database_path.exists():
                    self._ensure_schema(self._status.database_path)
            else:
                self._status = replace(
                    self._status,
                    pending_sync_count=self._storage.get_pending_sync_count(),
                )
            return self._status

    def get_docs_dir(self) -> Path:
        """Retorna a pasta ativa para documentos e PDFs gerados (HD externo ou fallback)."""
        return self.get_status(refresh=True).docs_dir

    def notify_document_created(self, doc_path: Path) -> StorageStatus:
        """Registra pendência de sincronização caso o documento tenha sido salvo em fallback."""
        status = self.get_status(refresh=False)
        if not status.using_external_drive:
            self._storage.record_pending_sync(doc_path.name, item_type="document")
        return self.get_status(refresh=False)

    @contextmanager
    def _connect(self, db_path: Path) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(db_path, timeout=10.0)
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

    def _ensure_schema(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect(db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS knowledge_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT '',
                    source_url TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '',
                    markdown_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_kb_topic ON knowledge_entries(topic);
                CREATE INDEX IF NOT EXISTS idx_kb_title ON knowledge_entries(title);
                CREATE INDEX IF NOT EXISTS idx_kb_created ON knowledge_entries(created_at);
                """
            )
            # Índice Full-Text Search (FTS5 + BM25 + remoção de acentos) + Vetores Semânticos
            self._semantic.ensure_schema(conn)
            try:
                conn.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                        topic,
                        title,
                        summary,
                        content,
                        tags,
                        content='knowledge_entries',
                        content_rowid='id',
                        tokenize='unicode61 remove_diacritics 2'
                    );

                    CREATE TRIGGER IF NOT EXISTS kb_fts_ai AFTER INSERT ON knowledge_entries BEGIN
                        INSERT INTO knowledge_fts(rowid, topic, title, summary, content, tags)
                        VALUES (new.id, new.topic, new.title, new.summary, new.content, new.tags);
                    END;

                    CREATE TRIGGER IF NOT EXISTS kb_fts_ad AFTER DELETE ON knowledge_entries BEGIN
                        INSERT INTO knowledge_fts(knowledge_fts, rowid, topic, title, summary, content, tags)
                        VALUES ('delete', old.id, old.topic, old.title, old.summary, old.content, old.tags);
                    END;

                    CREATE TRIGGER IF NOT EXISTS kb_fts_au AFTER UPDATE ON knowledge_entries BEGIN
                        INSERT INTO knowledge_fts(knowledge_fts, rowid, topic, title, summary, content, tags)
                        VALUES ('delete', old.id, old.topic, old.title, old.summary, old.content, old.tags);
                        INSERT INTO knowledge_fts(rowid, topic, title, summary, content, tags)
                        VALUES (new.id, new.topic, new.title, new.summary, new.content, new.tags);
                    END;
                    """
                )
                # Garante que registros antigos pré-FTS5 também sejam indexados (usa docsize real da FTS5)
                total_main = int(conn.execute("SELECT COUNT(*) FROM knowledge_entries").fetchone()[0])
                total_indexed = int(conn.execute("SELECT COUNT(*) FROM knowledge_fts_docsize").fetchone()[0])
                if total_main > 0 and total_indexed == 0:
                    conn.execute("INSERT INTO knowledge_fts(knowledge_fts) VALUES ('rebuild')")
            except sqlite3.OperationalError as exc:
                self._logger.debug("SQLite FTS5 indisponível neste build, usando busca LIKE: %s", exc)
        self._initialized_dbs.add(db_path)

    def save_entry(
        self,
        topic: str,
        title: str,
        summary: str,
        content: str,
        source: str = "usuario",
        source_url: str = "",
        tags: tuple[str, ...] = (),
    ) -> tuple[KnowledgeEntry, StorageStatus]:
        """Grava no SQLite e gera nota Markdown compatível com Obsidian (frontmatter + MOC)."""
        status = self.get_status(refresh=True)
        now = local_now()
        date_prefix = now.strftime("%Y-%m-%d")
        timestamp_iso = now.isoformat(timespec="seconds")

        clean_topic = topic.strip() or "geral"
        clean_title = redact_secrets(title.strip() or "nota-sem-titulo")
        clean_summary = redact_secrets(summary.strip())
        clean_content = redact_secrets(content.strip())
        clean_tags = tuple(dict.fromkeys([t.strip().lower() for t in tags if t.strip()] + [_slugify(clean_topic)]))

        with self._lock:
            topic_slug = _slugify(clean_topic, fallback="geral")
            topic_dir = status.notes_dir / topic_slug
            topic_dir.mkdir(parents=True, exist_ok=True)

            md_filename = f"{date_prefix}_{_slugify(clean_title, fallback='estudo')}.md"
            md_path = topic_dir / md_filename
            counter = 2
            while md_path.exists():
                md_path = topic_dir / f"{date_prefix}_{_slugify(clean_title, fallback='estudo')}_{counter}.md"
                counter += 1

            frontmatter_tags = "\n".join(f"  - {t}" for t in clean_tags)
            md_body = (
                "---\n"
                f'title: "{_yaml_escape(clean_title)}"\n'
                f'topic: "{_yaml_escape(clean_topic)}"\n'
                f'source: "{_yaml_escape(source or "local")}"\n'
                f'source_url: "{_yaml_escape(source_url)}"\n'
                f"created: {timestamp_iso}\n"
                "tags:\n"
                f"{frontmatter_tags}\n"
                "---\n\n"
                f"# {clean_title}\n\n"
                f"> Tópico: [[{clean_topic}]] | Índice: [[MOC_Index]]\n\n"
                f"- **Data:** {timestamp_iso}\n"
                f"- **Fonte:** {source or 'não informada'}\n"
                + (f"- **URL:** {source_url}\n" if source_url else "")
                + f"\n## Resumo\n\n{clean_summary}\n\n"
                f"## Detalhes\n\n{clean_content}\n"
            )
            md_path.write_text(md_body, encoding="utf-8")

            with self._connect(status.database_path) as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO knowledge_entries
                        (topic, title, summary, content, source, source_url, tags, markdown_path, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_topic,
                        clean_title,
                        clean_summary,
                        clean_content,
                        source.strip(),
                        source_url.strip(),
                        ",".join(clean_tags),
                        str(md_path),
                        timestamp_iso,
                    ),
                )
                entry_id = int(cursor.lastrowid) if cursor.lastrowid is not None else 0
                if entry_id:
                    self._semantic.upsert(
                        conn,
                        "kb_entry",
                        entry_id,
                        f"{clean_topic} {clean_title} {clean_summary} {' '.join(clean_tags)}",
                    )

            if not status.using_external_drive:
                self._storage.record_pending_sync(clean_title, item_type="knowledge")

            if self._storage.obsidian_compatible:
                self._rebuild_moc_index(status)
            self._mutation_version += 1

        entry = KnowledgeEntry(
            id=entry_id,
            topic=clean_topic,
            title=clean_title,
            summary=clean_summary,
            content=clean_content,
            source=source.strip(),
            source_url=source_url.strip(),
            tags=clean_tags,
            markdown_path=str(md_path),
            created_at=timestamp_iso,
        )
        return entry, self.get_status(refresh=False)

    def _rebuild_moc_index(self, status: StorageStatus) -> None:
        """Mantém o arquivo MOC_Index.md (Map of Content) atualizado para navegação no Obsidian."""
        try:
            with self._connect(status.database_path) as conn:
                rows = conn.execute(
                    "SELECT topic, title, markdown_path, created_at FROM knowledge_entries ORDER BY topic ASC, id DESC"
                ).fetchall()
            grouped: dict[str, list[sqlite3.Row]] = {}
            for row in rows:
                grouped.setdefault(str(row["topic"]), []).append(row)

            lines = [
                "---",
                'title: "MOC - Segundo Cérebro JARVIS"',
                f"updated: {local_now().isoformat(timespec='seconds')}",
                "tags:",
                "  - moc",
                "  - jarvis",
                "---",
                "",
                "# Mapa de Conteúdo — Segundo Cérebro JARVIS",
                "",
                f"Total de registros indexados: **{len(rows)}**",
                "",
            ]
            for topic, items in grouped.items():
                lines.append(f"## {topic} ({len(items)})")
                for item in items:
                    stem = Path(str(item["markdown_path"])).stem if item["markdown_path"] else str(item["title"])
                    safe_title = str(item["title"]).replace("|", "-")
                    lines.append(f"- [[{stem}|{safe_title}]] — _{str(item['created_at'])[:10]}_")
                lines.append("")

            (status.active_root / "MOC_Index.md").write_text("\n".join(lines), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            self._logger.debug("Não foi possível atualizar MOC_Index.md: %s", exc)

    def save_snapshot(self, name: str, payload: dict[str, Any]) -> tuple[Path, StorageStatus]:
        """Salva um snapshot JSON datado na pasta snapshots do destino ativo."""
        status = self.get_status(refresh=True)
        date_stamp = local_now().strftime("%Y-%m-%d_%H%M%S")
        snap_path = status.snapshots_dir / f"{date_stamp}_{_slugify(name, fallback='snapshot')}.json"
        snap_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        if not status.using_external_drive:
            self._storage.record_pending_sync(snap_path.name, item_type="snapshot")
        return snap_path, self.get_status(refresh=False)

    @staticmethod
    def _build_fts_query(raw_query: str) -> str:
        tokens = re.findall(r"[A-Za-zÀ-ÿ0-9_-]{2,}", raw_query.strip())
        if not tokens:
            return ""
        # Prefixo por termo com OR para tolerar variações morfológicas (BM25 ordena quem casa mais termos primeiro)
        escaped = [f'"{t.replace(chr(34), "")}"*' for t in tokens[:8]]
        return " OR ".join(escaped)

    def search(self, query: str, topic: str | None = None, limit: int = 10) -> list[KnowledgeEntry]:
        """Busca documentos na base ativa usando SQLite FTS5 (BM25) com fallback automático para LIKE."""
        status = self.get_status(refresh=True)
        clean_q = query.strip()
        if not clean_q:
            return self.list_recent(limit=limit)

        fts_expr = self._build_fts_query(clean_q)
        lim = max(1, limit)
        with self._connect(status.database_path) as conn:
            lex_rows: list[sqlite3.Row] = []
            if fts_expr:
                try:
                    if topic:
                        lex_rows = conn.execute(
                            """
                            SELECT ke.*
                            FROM knowledge_fts f
                            JOIN knowledge_entries ke ON ke.id = f.rowid
                            WHERE knowledge_fts MATCH ? AND LOWER(ke.topic) = LOWER(?)
                            ORDER BY bm25(knowledge_fts), ke.id DESC
                            LIMIT ?
                            """,
                            (fts_expr, topic.strip(), lim),
                        ).fetchall()
                    else:
                        lex_rows = conn.execute(
                            """
                            SELECT ke.*
                            FROM knowledge_fts f
                            JOIN knowledge_entries ke ON ke.id = f.rowid
                            WHERE knowledge_fts MATCH ?
                            ORDER BY bm25(knowledge_fts), ke.id DESC
                            LIMIT ?
                            """,
                            (fts_expr, lim),
                        ).fetchall()
                except sqlite3.OperationalError:
                    lex_rows = []

            if not lex_rows:
                # Fallback seguro via LIKE (escapando wildcards % e _)
                escaped_q = clean_q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{escaped_q}%"
                if topic:
                    lex_rows = conn.execute(
                        """
                        SELECT * FROM knowledge_entries
                        WHERE LOWER(topic) = LOWER(?)
                          AND (title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\')
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (topic.strip(), pattern, pattern, pattern, pattern, lim),
                    ).fetchall()
                else:
                    lex_rows = conn.execute(
                        """
                        SELECT * FROM knowledge_entries
                        WHERE topic LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\' OR tags LIKE ? ESCAPE '\\'
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (pattern, pattern, pattern, pattern, pattern, lim),
                    ).fetchall()

            # Fusão Híbrida: FTS5/LIKE + Vetores Semânticos Locais (RRF)
            sem_hits = self._semantic.search_similar(conn, "kb_entry", clean_q, limit=lim * 2, min_score=0.25)
            if sem_hits:
                lex_ids = [int(r["id"]) for r in lex_rows]
                fused_ids = reciprocal_rank_fusion(lex_ids, sem_hits, limit=lim * 2)
                if fused_ids:
                    ph = ",".join("?" for _ in fused_ids)
                    fetched = conn.execute(f"SELECT * FROM knowledge_entries WHERE id IN ({ph})", fused_ids).fetchall()
                    by_id = {int(r["id"]): r for r in fetched}
                    merged: list[sqlite3.Row] = []
                    for eid in fused_ids:
                        row = by_id.get(eid)
                        if row is None:
                            continue
                        if topic and str(row["topic"]).lower() != topic.strip().lower():
                            continue
                        merged.append(row)
                        if len(merged) >= lim:
                            break
                    if merged:
                        return [self._row_to_entry(r) for r in merged]

            return [self._row_to_entry(r) for r in lex_rows]

    def reindex_vault_markdown(self) -> dict[str, Any]:
        """Sincronização bidirecional: importa/atualiza no SQLite notas .md criadas ou editadas no Obsidian."""
        with self._lock:
            status = self.get_status(refresh=True, force_probe=True)
            imported = 0
            updated = 0
            scanned = 0

            if not status.notes_dir.exists():
                return {"imported": 0, "updated": 0, "scanned": 0, "message": "Pasta de notas ainda vazia."}

            with self._connect(status.database_path) as conn:
                for md_file in sorted(status.notes_dir.rglob("*.md")):
                    if md_file.name.lower() in {"moc_index.md", "readme_vault.md"}:
                        continue
                    scanned += 1
                    try:
                        raw = md_file.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue

                    meta, parsed_summary, parsed_content = self._parse_markdown_note(
                        raw, fallback_topic=md_file.parent.name, fallback_title=md_file.stem
                    )
                    summary = parsed_summary or parsed_content[:260] or meta["title"]
                    md_path_str = str(md_file.resolve())

                    existing = conn.execute(
                        "SELECT id, content, title, summary FROM knowledge_entries WHERE markdown_path = ? OR LOWER(markdown_path) = LOWER(?) LIMIT 1",
                        (str(md_file), md_path_str),
                    ).fetchone()
                    if existing:
                        if (
                            str(existing["content"]) != parsed_content
                            or str(existing["title"]) != meta["title"]
                            or str(existing["summary"]) != summary
                        ):
                            conn.execute(
                                """
                                UPDATE knowledge_entries
                                SET topic = ?, title = ?, summary = ?, content = ?, tags = ?
                                WHERE id = ?
                                """,
                                (meta["topic"], meta["title"], summary, parsed_content, meta["tags"], int(existing["id"])),
                            )
                            updated += 1
                    else:
                        conn.execute(
                            """
                            INSERT INTO knowledge_entries
                                (topic, title, summary, content, source, source_url, tags, markdown_path, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                meta["topic"],
                                meta["title"],
                                summary,
                                parsed_content,
                                meta["source"] or "obsidian",
                                meta["source_url"],
                                meta["tags"],
                                str(md_file),
                                meta["created"] or local_now().isoformat(timespec="seconds"),
                            ),
                        )
                        imported += 1

            if self._storage.obsidian_compatible and (imported > 0 or updated > 0):
                self._rebuild_moc_index(status)
            if imported > 0 or updated > 0:
                self._mutation_version += 1

            return {
                "scanned": scanned,
                "imported": imported,
                "updated": updated,
                "active_root": str(status.active_root),
                "message": (
                    f"Reindexação Obsidian concluída ({status.active_root}): "
                    f"{scanned} arquivo(s) verificado(s), {imported} nova(s) nota(s) importada(s) e {updated} atualizada(s)."
                ),
            }

    @staticmethod
    def _parse_markdown_note(
        raw_text: str,
        fallback_topic: str,
        fallback_title: str,
    ) -> tuple[dict[str, str], str, str]:
        meta: dict[str, str] = {
            "title": fallback_title.replace("-", " ").replace("_", " ").strip(),
            "topic": fallback_topic.strip() or "geral",
            "source": "obsidian",
            "source_url": "",
            "created": "",
            "tags": _slugify(fallback_topic),
        }
        normalized_raw = raw_text.replace("\r\n", "\n")
        body = normalized_raw
        if normalized_raw.startswith("---\n"):
            end_idx = normalized_raw.find("\n---", 4)
            if end_idx != -1:
                fm_block = normalized_raw[4:end_idx]
                body = normalized_raw[end_idx + 4 :].lstrip("\r\n")
                tags: list[str] = []
                in_tags = False
                for line in fm_block.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("tags:"):
                        in_tags = True
                        inline = stripped[5:].strip().strip("[]")
                        if inline:
                            tags.extend(t.strip().strip('"').strip("'") for t in inline.split(",") if t.strip())
                            in_tags = False
                        continue
                    if in_tags and stripped.startswith("- "):
                        tags.append(stripped[2:].strip().strip('"').strip("'"))
                        continue
                    in_tags = False
                    if ":" in stripped:
                        k, v = stripped.split(":", 1)
                        key = k.strip().lower()
                        val = v.strip().strip('"').strip("'")
                        if key in meta and val:
                            meta[key] = val
                if tags:
                    meta["tags"] = ",".join(dict.fromkeys(t.lower() for t in tags if t))

        # Se não tinha título no frontmatter, tenta extrair do primeiro heading '# '
        for ln in body.splitlines():
            if ln.startswith("# "):
                if meta["title"] == fallback_title.replace("-", " ").replace("_", " ").strip():
                    meta["title"] = ln[2:].strip()
                break

        # Preserva Resumo/Detalhes originais em notas geradas pelo JARVIS (evita corromper summary no reindex!)
        clean_body = body.strip()
        m_jarvis = re.search(r"(?s)##\s+Resumo\s*\n+(.*?)\n+##\s+Detalhes\s*\n+(.*)$", clean_body)
        if m_jarvis:
            return meta, m_jarvis.group(1).strip(), m_jarvis.group(2).strip()
        return meta, clean_body[:260], clean_body

    def list_recent(self, limit: int = 10) -> list[KnowledgeEntry]:
        """Retorna os últimos registros salvos na base ativa."""
        status = self.get_status(refresh=True)
        with self._connect(status.database_path) as conn:
            rows = conn.execute(
                "SELECT * FROM knowledge_entries ORDER BY id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def list_topics(self) -> list[tuple[str, int]]:
        """Retorna os tópicos existentes e a quantidade de entradas em cada um."""
        status = self.get_status(refresh=True)
        with self._connect(status.database_path) as conn:
            rows = conn.execute(
                """
                SELECT topic, COUNT(*) AS total
                FROM knowledge_entries
                GROUP BY topic
                ORDER BY total DESC, topic ASC
                """
            ).fetchall()
        return [(str(r["topic"]), int(r["total"])) for r in rows]

    def sync_fallback_to_external(self) -> dict[str, Any]:
        """Sincroniza notas SQLite/Markdown, documentos gerados e snapshots do fallback para o HD externo."""
        with self._lock:
            status = self.get_status(refresh=True, force_probe=True)
            if not status.using_external_drive:
                return {
                    "synced": 0,
                    "docs_synced": 0,
                    "snapshots_synced": 0,
                    "skipped": 0,
                    "success": False,
                    "message": "HD externo não está conectado no momento; pendência mantida no fallback local.",
                }

            fb_db = self._storage.get_fallback_database_path()
            synced = 0
            skipped = 0
            docs_synced = 0
            snapshots_synced = 0

            if fb_db.exists() and fb_db.resolve() != status.database_path.resolve():
                self._ensure_schema(fb_db)
                with self._connect(fb_db) as fb_conn, self._connect(status.database_path) as ext_conn:
                    fb_rows = fb_conn.execute("SELECT * FROM knowledge_entries ORDER BY id ASC").fetchall()
                    for row in fb_rows:
                        exists = ext_conn.execute(
                            "SELECT 1 FROM knowledge_entries WHERE title = ? AND created_at = ? LIMIT 1",
                            (row["title"], row["created_at"]),
                        ).fetchone()
                        if exists:
                            skipped += 1
                            continue

                        ext_md_path = str(row["markdown_path"])
                        fb_root = self._storage.get_fallback_database_path().parent.resolve()
                        src_md = Path(str(row["markdown_path"])).resolve()
                        if src_md.exists() and src_md.is_file() and src_md.is_relative_to(fb_root):
                            dest_dir = status.notes_dir / _slugify(str(row["topic"]))
                            dest_dir.mkdir(parents=True, exist_ok=True)
                            dest_md = dest_dir / src_md.name
                            counter = 2
                            while dest_md.exists():
                                dest_md = dest_dir / f"{src_md.stem}_{counter}{src_md.suffix}"
                                counter += 1
                            shutil.copy2(src_md, dest_md)
                            ext_md_path = str(dest_md)

                        ext_conn.execute(
                            """
                            INSERT INTO knowledge_entries
                                (topic, title, summary, content, source, source_url, tags, markdown_path, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                row["topic"],
                                row["title"],
                                row["summary"],
                                row["content"],
                                row["source"],
                                row["source_url"],
                                row["tags"],
                                ext_md_path,
                                row["created_at"],
                            ),
                        )
                        synced += 1

            # Sincroniza documentos/PDFs criados em fallback
            fb_docs = self._storage.get_fallback_docs_dir()
            if fb_docs.exists() and fb_docs.resolve() != status.docs_dir.resolve():
                for doc in fb_docs.iterdir():
                    if doc.is_file():
                        dest = status.docs_dir / doc.name
                        if not dest.exists():
                            shutil.copy2(doc, dest)
                            docs_synced += 1

            # Sincroniza snapshots JSON criados em fallback (ex.: Olho de Deus / Saúde do PC)
            fb_snaps = self._storage.get_fallback_snapshots_dir()
            if fb_snaps.exists() and fb_snaps.resolve() != status.snapshots_dir.resolve():
                for snap in fb_snaps.iterdir():
                    if snap.is_file():
                        dest = status.snapshots_dir / snap.name
                        if not dest.exists():
                            shutil.copy2(snap, dest)
                            snapshots_synced += 1

            if self._storage.obsidian_compatible:
                self._rebuild_moc_index(status)
            self._storage.clear_pending_sync()
            self._status = replace(self._status, pending_sync_count=0)
            self._mutation_version += 1

            return {
                "synced": synced,
                "docs_synced": docs_synced,
                "snapshots_synced": snapshots_synced,
                "skipped": skipped,
                "success": True,
                "message": (
                    f"Sincronização concluída: {synced} nota(s), {docs_synced} documento(s) e "
                    f"{snapshots_synced} snapshot(s) transferido(s) para o HD externo ({skipped} já existente(s))."
                ),
            }

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> KnowledgeEntry:
        raw_tags = str(row["tags"] or "")
        tags = tuple(t.strip() for t in raw_tags.split(",") if t.strip())
        return KnowledgeEntry(
            id=int(row["id"]),
            topic=str(row["topic"]),
            title=str(row["title"]),
            summary=str(row["summary"]),
            content=str(row["content"]),
            source=str(row["source"]),
            source_url=str(row["source_url"]),
            tags=tags,
            markdown_path=str(row["markdown_path"]),
            created_at=str(row["created_at"]),
        )
