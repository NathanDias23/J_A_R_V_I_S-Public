# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenUltron (https://github.com/codeWithNitish01/OpenUltron), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): modular adapter facade and Fortress integration.
"""Adaptador OpenUltron Engine (Pilot DSL + OWASP LLM02 Privacy Scrubber + Rotinas Zero-LLM)."""

from integrations.openultron.adapter import OpenUltronAdapter, OpenUltronConfig
from integrations.openultron.pilot import (
    PilotCommand,
    PilotKillSwitch,
    PilotPlanResult,
    UltronPilotEngine,
    parse_pilot_line,
)
from integrations.openultron.privacy_guard import is_sensitive_window, scrub_sensitive_data
from integrations.openultron.routines import VoiceRoutine, VoiceRoutineStore

__all__ = [
    "OpenUltronAdapter",
    "OpenUltronConfig",
    "PilotCommand",
    "PilotKillSwitch",
    "PilotPlanResult",
    "UltronPilotEngine",
    "VoiceRoutine",
    "VoiceRoutineStore",
    "is_sensitive_window",
    "parse_pilot_line",
    "scrub_sensitive_data",
]
