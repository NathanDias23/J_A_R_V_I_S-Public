"""Modelos de dados da Base de Conhecimento / Segundo Cérebro (HD externo e fallback local)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StorageStatus:
    """Representa o estado atual de conectividade e destino ativo de armazenamento."""

    configured_external_path: Path | None
    external_available: bool
    using_external_drive: bool
    active_root: Path
    database_path: Path
    notes_dir: Path
    snapshots_dir: Path
    docs_dir: Path
    status_message: str
    pending_sync_count: int = 0


@dataclass(frozen=True)
class KnowledgeEntry:
    """Registro estruturado de conhecimento ou estudo salvo pelo JARVIS."""

    id: int
    topic: str
    title: str
    summary: str
    content: str
    source: str
    source_url: str
    tags: tuple[str, ...]
    markdown_path: str
    created_at: str
