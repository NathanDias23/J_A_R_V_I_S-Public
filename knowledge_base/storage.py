"""Detector e gerenciador de armazenamento em HD externo com fallback local e fila de sincronização."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

from core.config import KnowledgeBaseConfig
from knowledge_base.models import StorageStatus


class ExternalDriveManager:
    """Verifica disponibilidade do HD externo e garante fallback seguro quando desconectado."""

    def __init__(self, kb_config: KnowledgeBaseConfig, probe_ttl_seconds: float = 15.0) -> None:
        self._config = kb_config
        self._probe_ttl = max(0.0, float(probe_ttl_seconds))
        self._lock = threading.RLock()
        self._last_probe: tuple[float, bool, str] | None = None
        self._logger = logging.getLogger("jarvis.knowledge_base.storage")

    @property
    def configured_external_path(self) -> Path | None:
        return self._config.external_drive_path

    @property
    def fallback_root(self) -> Path:
        return self._config.fallback_dir

    @property
    def obsidian_compatible(self) -> bool:
        return self._config.obsidian_compatible

    def _pending_manifest_path(self) -> Path:
        return self._config.fallback_dir / "pending_sync.json"

    def record_pending_sync(self, item_title: str, item_type: str = "knowledge") -> int:
        """Registra uma pendência de sincronização quando gravado em fallback local."""
        with self._lock:
            manifest = self._pending_manifest_path()
            manifest.parent.mkdir(parents=True, exist_ok=True)
            items = self._load_pending_items()
            items.append({"title": item_title, "type": item_type})
            try:
                manifest.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError as exc:
                self._logger.warning("Falha ao atualizar pending_sync.json: %s", exc)
            return len(items)

    def clear_pending_sync(self) -> None:
        with self._lock:
            manifest = self._pending_manifest_path()
            if manifest.exists():
                try:
                    manifest.unlink()
                except OSError:
                    pass

    def get_pending_sync_count(self) -> int:
        with self._lock:
            return len(self._load_pending_items())

    def _load_pending_items(self) -> list[dict[str, str]]:
        manifest = self._pending_manifest_path()
        if not manifest.exists():
            return []
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def check_external_availability(self, force: bool = False) -> tuple[bool, str]:
        """Valida se o HD externo / unidade D: configurada está montada e aceita escrita (com TTL curto)."""
        ext_path = self._config.external_drive_path
        if ext_path is None:
            return False, "EXTERNAL_DRIVE_PATH não configurado; operando em fallback local."

        with self._lock:
            now = time.monotonic()
            if not force and self._last_probe is not None and self._probe_ttl > 0:
                ts, cached_ok, cached_msg = self._last_probe
                if (now - ts) < self._probe_ttl:
                    anchor = Path(ext_path.anchor) if ext_path.anchor else ext_path.parent
                    if anchor.exists() == cached_ok:
                        return cached_ok, cached_msg

            try:
                anchor = Path(ext_path.anchor) if ext_path.anchor else ext_path.parent
                if not anchor.exists():
                    msg = (
                        f"HD externo indisponível (unidade '{anchor}' não encontrada). "
                        "Fallback local ativo com fila de sincronização."
                    )
                    self._last_probe = (now, False, msg)
                    return False, msg

                ext_path.mkdir(parents=True, exist_ok=True)
                probe_file = ext_path / f".jarvis_write_probe_{os.getpid()}_{threading.get_ident()}"
                probe_file.write_text("ok", encoding="utf-8")
                probe_file.unlink(missing_ok=True)
                msg = f"Unidade externa conectada e gravável em '{ext_path}'."
                self._last_probe = (now, True, msg)
                return True, msg
            except OSError as exc:
                self._logger.warning("HD externo inacessível em '%s': %s", ext_path, exc)
                msg = f"HD externo inacessível em '{ext_path}' ({exc}). Fallback local seguro ativo."
                self._last_probe = (now, False, msg)
                return False, msg

    def resolve_memory_database_path(
        self,
        filename: str = "jarvis_memory.db",
        fallback_path: Path | None = None,
        force_probe: bool = False,
    ) -> tuple[Path, bool]:
        """Resolve o banco de memória contínua no disco D:/HD externo ou em fallback local seguro."""
        ext_ok, _reason = self.check_external_availability(force=force_probe)
        if ext_ok and self._config.external_drive_path is not None:
            try:
                self._config.external_drive_path.mkdir(parents=True, exist_ok=True)
                return (self._config.external_drive_path / filename).resolve(), True
            except OSError:
                pass
        fb = fallback_path if fallback_path is not None else (self._config.fallback_dir.parent / filename)
        fb.parent.mkdir(parents=True, exist_ok=True)
        return fb.resolve(), False

    def _prepare_root(self, root: Path) -> tuple[Path, Path, Path, Path]:
        root.mkdir(parents=True, exist_ok=True)
        notes_dir = root / self._config.notes_folder
        snapshots_dir = root / self._config.snapshots_folder
        docs_dir = root / self._config.docs_folder
        notes_dir.mkdir(parents=True, exist_ok=True)
        snapshots_dir.mkdir(parents=True, exist_ok=True)
        docs_dir.mkdir(parents=True, exist_ok=True)

        readme_vault = root / "README_Vault.md"
        if self._config.obsidian_compatible and not readme_vault.exists():
            try:
                readme_vault.write_text(
                    "# JARVIS — Segundo Cérebro (Vault Obsidian)\n\n"
                    "Esta pasta pode ser aberta diretamente como um **Vault no Obsidian**.\n\n"
                    "- `study_notes/`: notas Markdown organizadas por tópico e data com YAML frontmatter.\n"
                    "- `generated_docs/`: documentos e PDFs gerados sob comando.\n"
                    "- `snapshots/`: snapshots estruturados em JSON.\n"
                    "- `jarvis_knowledge.db`: índice SQLite próprio do JARVIS.\n"
                    "- [[MOC_Index]]: mapa de conteúdo atualizado automaticamente.\n",
                    encoding="utf-8",
                )
            except OSError:
                pass

        db_path = root / self._config.database_filename
        return db_path, notes_dir, snapshots_dir, docs_dir

    def resolve_storage(self, force_probe: bool = False) -> StorageStatus:
        """Retorna o destino ativo (HD externo se disponível; fallback local caso contrário)."""
        pending = self.get_pending_sync_count()
        ext_ok, reason = self.check_external_availability(force=force_probe)
        if ext_ok and self._config.external_drive_path is not None:
            try:
                active_root = self._config.external_drive_path
                db_path, notes_dir, snapshots_dir, docs_dir = self._prepare_root(active_root)
                return StorageStatus(
                    configured_external_path=self._config.external_drive_path,
                    external_available=True,
                    using_external_drive=True,
                    active_root=active_root,
                    database_path=db_path,
                    notes_dir=notes_dir,
                    snapshots_dir=snapshots_dir,
                    docs_dir=docs_dir,
                    status_message=reason,
                    pending_sync_count=pending,
                )
            except OSError as exc:
                self._logger.warning("Falha ao preparar HD externo, ativando fallback: %s", exc)
                reason = f"Erro ao inicializar HD externo ({exc}). Fallback local ativado."

        fallback_root = self._config.fallback_dir
        db_path, notes_dir, snapshots_dir, docs_dir = self._prepare_root(fallback_root)
        return StorageStatus(
            configured_external_path=self._config.external_drive_path,
            external_available=False,
            using_external_drive=False,
            active_root=fallback_root,
            database_path=db_path,
            notes_dir=notes_dir,
            snapshots_dir=snapshots_dir,
            docs_dir=docs_dir,
            status_message=reason,
            pending_sync_count=pending,
        )

    def get_fallback_database_path(self) -> Path:
        return self._config.fallback_dir / self._config.database_filename

    def get_fallback_docs_dir(self) -> Path:
        return self._config.fallback_dir / self._config.docs_folder

    def get_fallback_snapshots_dir(self) -> Path:
        return self._config.fallback_dir / self._config.snapshots_folder

    def has_local_fallback_data(self) -> bool:
        fb_db = self.get_fallback_database_path()
        return fb_db.exists() and os.path.getsize(fb_db) > 0
