"""Modelos de dados do sistema de memória do JARVIS."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConversationTurn:
    """Um turno completo (usuário -> assistente) armazenado na memória."""

    id: int | None
    timestamp: str
    channel: str
    user_text: str
    assistant_text: str
    skill_name: str


@dataclass(frozen=True)
class UserPreference:
    """Preferência persistente do usuário."""

    key: str
    value: str
    updated_at: str


@dataclass(frozen=True)
class LearningEntry:
    """Aprendizado contínuo: hábito, preferência, correção ou decisão registrada."""

    id: int
    category: str
    content: str
    context: str
    created_at: str


@dataclass(frozen=True)
class RoutineItem:
    """Item da rotina diária do usuário."""

    id: int
    time_label: str
    title: str
    notes: str
    active: bool
    created_at: str
