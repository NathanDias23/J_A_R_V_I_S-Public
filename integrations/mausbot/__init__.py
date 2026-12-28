"""Integração OpenMausBot para automação assistida de desktop/fluxos sob Fortress Guard."""

from integrations.mausbot.adapter import OpenMausBotAdapter
from integrations.mausbot.contracts import MausBotConfig, MausBotFlowStep, MausBotResult

__all__ = ["MausBotConfig", "MausBotFlowStep", "MausBotResult", "OpenMausBotAdapter"]
