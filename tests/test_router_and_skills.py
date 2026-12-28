"""Testes de roteamento, isolamento de falhas, auto-discovery de skills e controlador de voz."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from core.config import VoiceConfig
from core.events import Event, EventBus
from core.models import ActionResult, UserRequest
from core.router import IntentRouter, parse_user_request
from skills.base import BaseSkill, SkillRegistry
from skills.builtin import register_builtin_skills
from voice.controller import VoiceController


class _BrokenSkill(BaseSkill):
    name = "broken_test"
    description = "Skill defeituosa para validar resiliência."
    priority = 1

    def match_score(self, request: UserRequest) -> float:
        return 1.0 if request.normalized_text == "explodir" else 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        raise RuntimeError("Falha simulada na skill")


class TestRouterSkillsAndVoice(unittest.TestCase):
    def test_event_bus_isolates_failing_subscriber(self) -> None:
        bus = EventBus()
        received: list[str] = []

        def bad_listener(_evt: Event) -> None:
            raise ValueError("erro intencional")

        def good_listener(evt: Event) -> None:
            received.append(evt.name)

        bus.subscribe("ping", bad_listener)
        bus.subscribe("ping", good_listener)
        bus.publish(Event(name="ping"))

        self.assertEqual(received, ["ping"])

    def test_router_punctuation_and_skill_routing(self) -> None:
        registry = SkillRegistry()
        register_builtin_skills(registry)
        router = IntentRouter(registry.list_skills())

        cases = [
            ("JARVIS, quem é você?", "greeting_help"),
            ("JARVIS, ajuda!", "greeting_help"),
            ("JARVIS, abre o bloco de notas", "pc_control"),
            ("listar pasta documentos", "pc_control"),
            ("qual o clima em Curitiba?", "daily_context"),
            ("cotação do dólar", "daily_context"),
            ("o que é Clean Architecture?", "research_knowledge"),
            ("status hd", "research_knowledge"),
            ("lembrar que prefiro Python tipado", "memory_routine"),
            ("status voz", "voice_control"),
        ]
        for text, expected_skill in cases:
            req = parse_user_request(text)
            match = router.route(req)
            self.assertIsNotNone(match, msg=f"Nenhuma skill atendeu: {text}")
            assert match is not None
            self.assertEqual(match.skill.name, expected_skill, msg=f"Roteamento inesperado para: {text}")

    def test_custom_skill_auto_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            custom_dir = Path(tmp)
            plugin_file = custom_dir / "ping_custom_skill.py"
            plugin_file.write_text(
                "from typing import Any\n"
                "from core.models import ActionResult, UserRequest\n"
                "from skills.base import BaseSkill\n\n"
                "class PingCustomSkill(BaseSkill):\n"
                "    name = 'ping_custom'\n"
                "    description = 'Responde pong'\n"
                "    priority = 15\n"
                "    def match_score(self, request: UserRequest) -> float:\n"
                "        return 0.99 if request.normalized_text == 'ping custom' else 0.0\n"
                "    def execute(self, request: UserRequest, context: Any) -> ActionResult:\n"
                "        return ActionResult(success=True, message='pong')\n",
                encoding="utf-8",
            )
            registry = SkillRegistry()
            count = registry.discover_custom_skills(custom_dir)
            self.assertEqual(count, 1)
            names = [s.name for s in registry.list_skills()]
            self.assertIn("ping_custom", names)

    def test_voice_controller_bounds_and_modes(self) -> None:
        vc = VoiceController(VoiceConfig(mode="text", tts_engine="none", stt_engine="none"))
        ok, _ = vc.set_volume(80)
        self.assertTrue(ok)
        self.assertEqual(vc.volume, 0.8)

        ok, _ = vc.set_rate(500)
        self.assertTrue(ok)
        self.assertEqual(vc.rate, 320)

        # Modo voz sem STT instalado deve falhar graciosamente sem exceção
        ok, msg = vc.set_mode("voz")
        self.assertFalse(ok)
        self.assertIn("STT", msg)


if __name__ == "__main__":
    unittest.main()
