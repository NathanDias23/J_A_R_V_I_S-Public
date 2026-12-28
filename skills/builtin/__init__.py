"""Registro das skills built-in do JARVIS."""

from __future__ import annotations

from skills.base import SkillRegistry
from skills.builtin.agents_skill import AgentsAndMaestriSkill
from skills.builtin.brain_chat_skill import BrainChatSkill
from skills.builtin.business_skill import BusinessGrowthSkill
from skills.builtin.cyber_lab_skill import CyberLabSkill
from skills.builtin.daily_context_skill import DailyContextSkill
from skills.builtin.fusion_engines_skill import FusionEnginesSkill
from skills.builtin.gods_eye_skill import GodsEyeSkill
from skills.builtin.google_skill import GoogleWorkspaceSkill
from skills.builtin.greeting_skill import GreetingAndHelpSkill
from skills.builtin.mausbot_skill import MausBotSkill
from skills.builtin.memory_skill import MemoryAndRoutineSkill
from skills.builtin.pc_control_skill import PCControlSkill
from skills.builtin.polyglot_skill import PolyglotAndConnectorsSkill
from skills.builtin.project_wizard_skill import GuidedProjectWizardSkill
from skills.builtin.research_skill import ResearchAndKnowledgeSkill
from skills.builtin.spiritual_mentor_skill import SpiritualAndDailyMentorSkill
from skills.builtin.spotify_skill import SpotifyControlSkill
from skills.builtin.voice_skill import VoiceControlSkill


def register_builtin_skills(registry: SkillRegistry) -> None:
    """Registra todas as skills padrão no SkillRegistry."""
    for skill in (
        GreetingAndHelpSkill(),
        GuidedProjectWizardSkill(),
        GoogleWorkspaceSkill(),
        PCControlSkill(),
        MausBotSkill(),
        FusionEnginesSkill(),
        CyberLabSkill(),
        SpotifyControlSkill(),
        GodsEyeSkill(),
        AgentsAndMaestriSkill(),
        BusinessGrowthSkill(),
        PolyglotAndConnectorsSkill(),
        SpiritualAndDailyMentorSkill(),
        DailyContextSkill(),
        ResearchAndKnowledgeSkill(),
        MemoryAndRoutineSkill(),
        VoiceControlSkill(),
        BrainChatSkill(),
    ):
        registry.register(skill)
