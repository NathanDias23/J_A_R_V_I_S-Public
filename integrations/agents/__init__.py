"""Contratos, Escritório Radial, Pipelines DAG e Fábrica para orquestração de sub-agentes especializados."""

from integrations.agents.contracts import SubAgentProtocol, SubAgentRegistry, SubAgentResult, SubAgentTask
from integrations.agents.factory import AgentBlueprint, AgentFactory, DynamicSpecialistAgent
from integrations.agents.office import AgentDeskStatus, AgentOfficeHub, ArtifactDeliveryRecord
from integrations.agents.pipelines import BUILTIN_PIPELINES, AgentPipelineRunner

__all__ = [
    "AgentBlueprint",
    "AgentDeskStatus",
    "AgentFactory",
    "AgentOfficeHub",
    "AgentPipelineRunner",
    "ArtifactDeliveryRecord",
    "BUILTIN_PIPELINES",
    "DynamicSpecialistAgent",
    "SubAgentProtocol",
    "SubAgentRegistry",
    "SubAgentResult",
    "SubAgentTask",
]
