# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenUltron (https://github.com/codeWithNitish01/OpenUltron), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): loopback-only OmniRoute guard, config.json model IDs and AuditLogger SHA-256.
"""Adaptador OpenUltron Engine unificado (Pilot DSL + Privacy Guard + Rotinas + OmniRoute/NIM)."""

from __future__ import annotations

import logging
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from core.config import get_default_model_id
from core.logging_config import AuditLogger
from core.models import ActionResult
from core.permissions import PermissionPolicy
from integrations.openultron.pilot import UltronPilotEngine
from integrations.openultron.privacy_guard import is_sensitive_window, scrub_sensitive_data
from integrations.openultron.routines import VoiceRoutineStore


@dataclass(frozen=True)
class OpenUltronConfig:
    """Configuração do adaptador OpenUltron Engine (chave liga/desliga no config.json)."""

    enabled: bool = True
    pilot_require_confirmation: bool = True
    allow_desktop_input: bool = False
    pilot_max_rounds: int = 8
    pilot_idle_timeout_seconds: int = 300
    privacy_scrubber_enabled: bool = True
    omniroute_url: str = "http://127.0.0.1:20128"
    nvidia_api_key: str = ""
    nvidia_model: str = field(
        default_factory=lambda: get_default_model_id("openultron", "nvidia_model")
        or get_default_model_id("llm", "nvidia_model")
    )


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
        return host in {"127.0.0.1", "localhost", "::1"}
    except ValueError:
        return False


def _probe_loopback(url: str, timeout: float = 0.25) -> bool:
    if not _is_loopback_url(url):
        return False
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class OpenUltronAdapter:
    """Encapsula os diferenciais do OpenUltron sob PermissionPolicy, AuditLogger e Fortress Guard."""

    def __init__(
        self,
        config: OpenUltronConfig,
        *,
        data_dir: Path,
        permissions: PermissionPolicy,
        audit_logger: AuditLogger,
        pc_controller: Any = None,
        llm: Any = None,
        dry_run: bool = False,
    ) -> None:
        self._config = config
        self._enabled = bool(config.enabled)
        self._permissions = permissions
        self._audit = audit_logger
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.integrations.openultron")

        # Loopback estrito para OmniRoute (Fortress Guard)
        self._omniroute_url = (
            config.omniroute_url if _is_loopback_url(config.omniroute_url) else "http://127.0.0.1:20128"
        )
        self._nvidia_configured = bool((config.nvidia_api_key or "").strip())

        self.pilot = UltronPilotEngine(
            permissions=permissions,
            audit_logger=audit_logger,
            pc_controller=pc_controller,
            llm=llm,
            max_rounds=config.pilot_max_rounds,
            idle_timeout_seconds=config.pilot_idle_timeout_seconds,
            require_confirmation=config.pilot_require_confirmation,
            allow_desktop_input=config.allow_desktop_input,
            dry_run=dry_run,
        )
        self.routines = VoiceRoutineStore(Path(data_dir) / "ultron_routines.json")

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def omniroute_url(self) -> str:
        return self._omniroute_url

    def set_enabled(self, enabled: bool, *, user_id: str = "local_user", channel: str = "terminal") -> tuple[bool, str]:
        self._enabled = bool(enabled)
        if not self._enabled and self.pilot.armed:
            self.pilot.set_armed(False, user_id=user_id, channel=channel)
        self._audit.record(
            action="openultron_toggle",
            target="openultron_engine",
            status="success",
            details=f"OpenUltron Engine {'ativado' if self._enabled else 'desativado'}.",
            user_id=user_id,
            channel=channel,
        )
        return True, f"OpenUltron Engine {'ATIVADO' if self._enabled else 'DESATIVADO'}."

    def scrub_outbound(self, text: str) -> tuple[str, list[str]]:
        """Aplica o Escudo OWASP LLM02 em saídas para nuvem/logs quando habilitado."""
        if not self._enabled or not self._config.privacy_scrubber_enabled:
            return text, []
        return scrub_sensitive_data(text)

    def check_window_safe(self, window_title: str, process_name: str = "") -> bool:
        return not is_sensitive_window(window_title, process_name)

    def request_pilot_task(
        self,
        goal: str,
        *,
        user_id: str = "local_user",
        channel: str = "terminal",
        active_window_title: str = "",
    ) -> ActionResult:
        if not self._enabled:
            return ActionResult(
                success=False,
                message="OpenUltron Engine está desativado. Use 'ativar openultron' ou a aba CONEXÕES.",
            )
        return self.pilot.request_execution(
            goal,
            user_id=user_id,
            channel=channel,
            active_window_title=active_window_title,
        )

    def try_run_voice_routine(self, normalized_input: str, executor: Callable[[str], Any]) -> dict[str, Any] | None:
        if not self._enabled:
            return None
        matched = self.routines.match(normalized_input)
        if matched is None:
            return None
        res = self.routines.run_routine(matched.trigger, executor)
        self._audit.record(
            action="ultron_voice_routine",
            target=matched.trigger,
            status="success" if res.get("ok") else "partial",
            details=f"{res.get('steps', 0)} passo(s) executados.",
        )
        return res

    def status_dict(self, probe_gateway: bool = False) -> dict[str, Any]:
        omni_online = _probe_loopback(self._omniroute_url, timeout=0.2) if probe_gateway else False
        return {
            "enabled": self._enabled,
            "pilot_armed": self.pilot.armed,
            "allow_desktop_input": self.pilot.allow_desktop_input,
            "require_confirmation": self._config.pilot_require_confirmation,
            "privacy_scrubber_enabled": self._config.privacy_scrubber_enabled,
            "routines_count": len(self.routines.list_routines()),
            "omniroute_url": self._omniroute_url,
            "omniroute_online": omni_online,
            "nvidia_nim_configured": self._nvidia_configured,
            "nvidia_model": self._config.nvidia_model,
        }
