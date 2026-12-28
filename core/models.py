"""Modelos de domínio e contratos centrais do JARVIS."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Protocol


def utc_now() -> datetime:
    """Retorna o timestamp atual em UTC com timezone explícito."""
    return datetime.now(timezone.utc)


def local_now() -> datetime:
    """Retorna o timestamp atual no fuso local da máquina."""
    return datetime.now().astimezone()


class SecurityLevel(str, Enum):
    """Classificação de risco de uma operação no sistema."""

    SAFE = "safe"
    MODERATE = "moderate"
    SENSITIVE = "sensitive"
    BLOCKED = "blocked"


class AssistantState(str, Enum):
    """Estados dinâmicos do núcleo do JARVIS exibidos no HUD e nos canais."""

    IDLE = "idle"
    WAKE_DETECTED = "wake_detected"
    LISTENING = "listening"
    THINKING = "thinking"
    EXECUTING = "executing"
    SPEAKING = "speaking"
    ALERT = "alert"


class ChannelType(str, Enum):
    """Canais de entrada/saída suportados ou planejados."""

    TERMINAL = "terminal"
    HUD = "hud"
    VOICE = "voice"
    TELEGRAM = "telegram"
    API = "api"


@dataclass(frozen=True)
class AppEntry:
    """Representa um aplicativo autorizado no config.json."""

    name: str
    command: str
    args: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    description: str = ""
    working_dir: str | None = None


@dataclass(frozen=True)
class RoutineEntry:
    """Representa uma rotina local pré-aprovada no config.json."""

    name: str
    command: str
    args: tuple[str, ...] = ()
    description: str = ""
    requires_confirmation: bool = True


@dataclass
class UserRequest:
    """Requisição normalizada recebida de qualquer canal."""

    raw_text: str
    cleaned_text: str
    normalized_text: str
    wake_word_detected: bool = False
    channel: ChannelType = ChannelType.TERMINAL
    user_id: str = "local_user"
    timestamp: datetime = field(default_factory=local_now)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class PendingConfirmation:
    """Ação sensível aguardando confirmação explícita do usuário."""

    action_id: str
    action_type: str
    target: str
    summary: str
    execute_callback: Callable[[], ActionResult]
    created_at: datetime = field(default_factory=utc_now)
    expires_at: datetime | None = None


@dataclass
class ActionResult:
    """Resultado padronizado de qualquer operação ou skill."""

    success: bool
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    requires_confirmation: bool = False
    pending_confirmation: PendingConfirmation | None = None
    error: str | None = None
    audit_logged: bool = False


@dataclass
class AssistantResponse:
    """Resposta final estruturada emitida pelo orquestrador."""

    text: str
    success: bool = True
    skill_name: str = "core"
    data: dict[str, Any] = field(default_factory=dict)
    should_speak: bool = True
    requires_confirmation: bool = False
    audio_id: str | None = None
    audio_mime: str | None = None
    ui_action: dict[str, Any] | None = None
    state: AssistantState = AssistantState.IDLE
    timestamp: datetime = field(default_factory=local_now)


@dataclass(frozen=True)
class AuditRecord:
    """Registro imutável de auditoria para operações locais no PC."""

    timestamp: str
    action: str
    target: str
    status: str
    details: str
    user_id: str = "local_user"
    channel: str = "terminal"


@dataclass(frozen=True)
class PermissionDecision:
    """Resultado da avaliação da política de permissões."""

    allowed: bool
    security_level: SecurityLevel
    reason: str
    requires_confirmation: bool = False
    resolved_path: Path | None = None


class SkillProtocol(Protocol):
    """Contrato que toda skill plugável deve satisfazer (Inversão de Dependência)."""

    name: str
    description: str
    priority: int
    examples: tuple[str, ...]

    def match_score(self, request: UserRequest) -> float:
        """Retorna confiança entre 0.0 (não atende) e 1.0 (correspondência exata)."""
        ...

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        """Executa a skill com o contexto de serviços injetado."""
        ...
