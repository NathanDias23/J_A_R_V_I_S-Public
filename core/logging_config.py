"""Logging estruturado com redação automática de segredos e trilha de auditoria JSONL com cadeia SHA-256."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import asdict
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from core.models import AuditRecord, local_now
from core.security import SecretRedactingFilter, redact_pii_and_secrets


def setup_logging(logs_dir: Path, level: str = "INFO", console_verbose: bool = False) -> logging.Logger:
    """Configura o logger principal do JARVIS com arquivo rotativo, redação de segredos e console limpo."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = logs_dir / "jarvis.log"

    logger = logging.getLogger("jarvis")
    effective_level = logging.DEBUG if console_verbose else getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(effective_level)
    logger.propagate = False

    if logger.handlers:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)

    secret_filter = SecretRedactingFilter()

    file_formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=2 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(file_formatter)
    file_handler.addFilter(secret_filter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.DEBUG if console_verbose else logging.ERROR)
    console_handler.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
    console_handler.addFilter(secret_filter)
    logger.addHandler(console_handler)

    return logger


def shutdown_logging() -> None:
    """Fecha e libera todos os handlers de arquivo do logger principal do JARVIS."""
    logger = logging.getLogger("jarvis")
    for handler in list(logger.handlers):
        try:
            handler.flush()
            handler.close()
        finally:
            logger.removeHandler(handler)


class AuditLogger:
    """Registra operações locais em JSONL thread-safe com encadeamento criptográfico SHA-256 anti-adulteração."""

    _MAX_AUDIT_BYTES = 5 * 1024 * 1024

    def __init__(self, logs_dir: Path, filename: str = "pc_audit.jsonl") -> None:
        self._logs_dir = logs_dir
        self._logs_dir.mkdir(parents=True, exist_ok=True)
        self._audit_path = self._logs_dir / filename
        self._logger = logging.getLogger("jarvis.audit")
        self._lock = threading.Lock()
        self._last_hash = self._load_last_hash()

    @property
    def audit_path(self) -> Path:
        return self._audit_path

    def _load_last_hash(self) -> str:
        if not self._audit_path.exists():
            return "GENESIS"
        try:
            lines = self._audit_path.read_text(encoding="utf-8").splitlines()
            for line in reversed(lines):
                if not line.strip():
                    continue
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("entry_hash"):
                    return str(obj["entry_hash"])
                return "LEGACY"
        except (OSError, json.JSONDecodeError):
            pass
        return "GENESIS"

    @staticmethod
    def _compute_entry_hash(payload: dict[str, Any], prev_hash: str) -> str:
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(f"{prev_hash}|{canonical}".encode("utf-8")).hexdigest()[:32]

    def _rotate_if_needed_locked(self) -> None:
        try:
            if self._audit_path.exists() and self._audit_path.stat().st_size > self._MAX_AUDIT_BYTES:
                backup = self._audit_path.with_suffix(".jsonl.1")
                if backup.exists():
                    backup.unlink(missing_ok=True)
                self._audit_path.rename(backup)
                self._last_hash = "GENESIS"
        except OSError:
            pass

    def record(
        self,
        action: str,
        target: str,
        status: str,
        details: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> AuditRecord:
        """Persiste uma linha JSON redatada (segredos + PII) e assinada na cadeia SHA-256."""
        safe_target = redact_pii_and_secrets(target)
        safe_details = redact_pii_and_secrets(details)
        entry = AuditRecord(
            timestamp=local_now().isoformat(timespec="seconds"),
            action=action,
            target=safe_target,
            status=status,
            details=safe_details,
            user_id=user_id,
            channel=channel,
        )
        base_dict = asdict(entry)
        with self._lock:
            self._rotate_if_needed_locked()
            prev_hash = self._last_hash
            entry_hash = self._compute_entry_hash(base_dict, prev_hash)
            full_record = {**base_dict, "prev_hash": prev_hash, "entry_hash": entry_hash}
            try:
                with self._audit_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(full_record, ensure_ascii=False) + "\n")
                self._last_hash = entry_hash
            except OSError as exc:
                self._logger.error("Falha ao gravar trilha de auditoria: %s", exc)

        self._logger.info(
            "AUDIT action=%s target=%s status=%s details=%s",
            action,
            safe_target,
            status,
            safe_details,
        )
        return entry

    def verify_integrity(self) -> tuple[bool, int, str]:
        """Verifica se nenhuma linha assinada da trilha de auditoria foi adulterada."""
        if not self._audit_path.exists():
            return True, 0, "Trilha ainda sem registros."
        try:
            lines = self._audit_path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            return False, 0, f"Erro ao ler trilha: {exc}"

        prev_hash = "GENESIS"
        checked = 0
        for idx, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                return False, checked, f"Linha {idx} corrompida (JSON inválido)."
            if not isinstance(obj, dict):
                return False, checked, f"Linha {idx} inválida."
            # Entradas antigas pré-chain só são aceitas ANTES do início da cadeia SHA-256
            if "entry_hash" not in obj:
                if checked > 0:
                    return False, checked, f"Possível adulteração na linha {idx}: registro sem assinatura após início da cadeia SHA-256."
                prev_hash = "LEGACY"
                continue
            stored_prev = str(obj.get("prev_hash") or "")
            stored_hash = str(obj.get("entry_hash") or "")
            if stored_prev != prev_hash:
                return False, checked, f"Quebra na cadeia de auditoria na linha {idx}."
            base = {k: v for k, v in obj.items() if k not in {"prev_hash", "entry_hash"}}
            expected = self._compute_entry_hash(base, stored_prev)
            if expected != stored_hash:
                return False, checked, f"Possível adulteração detectada na linha {idx}."
            prev_hash = stored_hash
            checked += 1

        return True, checked, f"Integridade verificada ({checked} registro(s) encadeados via SHA-256)."

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        """Retorna os últimos registros de auditoria gravados."""
        if not self._audit_path.exists():
            return []
        try:
            with self._lock:
                lines = self._audit_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

        records: list[dict[str, Any]] = []
        for line in lines[-max(1, limit) :]:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return records
