"""Protocolos e registro de sub-agentes especializados (expansão para automações multi-etapas)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class SubAgentTask:
    """Tarefa despachada pelo orquestrador para um sub-agente especializado."""

    goal: str
    parameters: dict[str, Any] = field(default_factory=dict)
    untrusted_context: bool = False
    auto_open_artifact: bool = True


@dataclass(frozen=True)
class SubAgentResult:
    """Retorno estruturado de um sub-agente com contrato de entrega (artefato + confirmação)."""

    agent_name: str
    success: bool
    summary: str
    artifacts: tuple[str, ...] = ()
    data: dict[str, Any] = field(default_factory=dict)
    pending_confirmation: Any = None


class SubAgentProtocol(Protocol):
    name: str
    specialty: str

    def run(self, task: SubAgentTask, context: Any) -> SubAgentResult: ...


class SubAgentRegistry:
    """Registro central de sub-agentes plugáveis (ex.: pesquisa profunda, briefing, organização)."""

    def __init__(self) -> None:
        self._agents: dict[str, SubAgentProtocol] = {}

    def register(self, agent: SubAgentProtocol) -> None:
        self._agents[agent.name.strip().lower()] = agent

    def get(self, name: str) -> SubAgentProtocol | None:
        return self._agents.get(name.strip().lower())

    def list_agents(self) -> list[dict[str, str]]:
        return [{"name": a.name, "specialty": a.specialty} for a in self._agents.values()]
