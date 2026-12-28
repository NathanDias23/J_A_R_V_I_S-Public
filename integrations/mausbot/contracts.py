"""Contratos da integração OpenMausBot (automação assistida de desktop/fluxos + Approval Broker)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class MausBotConfig:
    """Configuração tipada do adaptador OpenMausBot."""

    enabled: bool = False
    api_url: str = "http://127.0.0.1:43110"
    app_path: str = ""
    require_confirmation: bool = True
    allow_desktop_input: bool = False
    timeout_seconds: int = 12


@dataclass(frozen=True)
class MausBotFlowStep:
    """Etapa declarativa de um fluxo assistido (mouse/teclado/app/agente)."""

    action: str  # move_mouse | click | type_text | open_app | open_url | wait | agent_prompt
    target: str = ""
    x: int | None = None
    y: int | None = None
    value: str = ""
    delay_ms: int = 150


@dataclass(frozen=True)
class MausBotResult:
    """Resultado auditável de uma operação no adaptador OpenMausBot."""

    ok: bool
    mode: str  # harness_api | local_assisted | dry_run | disabled | blocked
    message: str
    data: dict[str, Any] = field(default_factory=dict)
