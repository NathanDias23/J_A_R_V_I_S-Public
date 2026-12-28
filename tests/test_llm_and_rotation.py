"""Testes de rotação automática de chaves Groq, cooldown e contexto do Segundo Cérebro."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from core.config import KnowledgeBaseConfig, LLMConfig
from core.llm import (
    APIKeyRotator,
    GeminiLLMClient,
    GroqLLMClient,
    LLMMessage,
    MultiProviderLLMRouter,
    build_second_brain_messages,
)
from knowledge_base import ExternalDriveManager, KnowledgeBaseRepository
from memory import MemoryManager


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestGroqRotationAndSecondBrain(unittest.TestCase):
    def test_rotates_on_429_and_recovers_after_cooldown(self) -> None:
        clock = _FakeClock()
        rotator = APIKeyRotator(["gsk_key_alpha_1111", "gsk_key_beta_2222"], default_cooldown_seconds=30, clock=clock)

        slot1 = rotator.acquire()
        self.assertIsNotNone(slot1)
        assert slot1 is not None
        self.assertEqual(slot1.index, 0)

        rotator.mark_failure(slot1.index, "HTTP 429", cooldown_seconds=30)

        # Próxima chamada deve pular a chave em cooldown e ir direto para a chave #2
        slot2 = rotator.acquire()
        assert slot2 is not None
        self.assertEqual(slot2.index, 1)

        # Avança o relógio além do cooldown -> chave #1 volta a ficar saudável
        clock.advance(35)
        rep = rotator.status_report()
        self.assertEqual(rep["healthy_keys"], 2)

    def test_llm_client_failover_across_three_keys(self) -> None:
        clock = _FakeClock()
        calls: list[str] = []

        def fake_transport(
            url: str,
            headers: dict[str, str],
            payload: dict[str, Any],
            timeout: int,
        ) -> tuple[int, dict[str, Any], dict[str, str]]:
            auth = headers.get("Authorization", "")
            calls.append(auth)
            if "key_one" in auth:
                return 429, {"error": {"message": "rate limit"}}, {"Retry-After": "45"}
            if "key_two" in auth:
                return 401, {"error": {"message": "invalid key"}}, {}
            return (
                200,
                {"model": "llama-3.3-70b-versatile", "choices": [{"message": {"content": "Tudo pronto, Senhor."}}]},
                {},
            )

        cfg = LLMConfig(
            provider="groq",
            model="llama-3.3-70b-versatile",
            groq_api_keys=("gsk_key_one_aaaa", "gsk_key_two_bbbb", "gsk_key_three_cccc"),
            key_cooldown_seconds=60,
        )
        client = GroqLLMClient(cfg, transport=fake_transport, clock=clock)
        resp = client.chat([LLMMessage(role="user", content="Status?")])

        self.assertTrue(resp.success)
        self.assertEqual(resp.content, "Tudo pronto, Senhor.")
        self.assertEqual(resp.rotations, 2)
        self.assertEqual(len(calls), 3)
        self.assertEqual(client.status_report()["healthy_keys"], 1)

    def test_second_brain_context_injection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = MemoryManager(root / "mem.db")
            mem.set_preference("editor", "VS Code")
            mem.add_learning("Usar Clean Architecture no projeto JARVIS", category="decisao")
            mem.add_routine_item("08:00", "Briefing matinal")

            kb = KnowledgeBaseRepository(
                ExternalDriveManager(KnowledgeBaseConfig(external_drive_path=None, fallback_dir=root / "kb"))
            )
            kb.save_entry(
                topic="Arquitetura",
                title="Clean Architecture",
                summary="Mantém o núcleo isolado de frameworks.",
                content="Detalhes de estudo.",
            )

            msgs = build_second_brain_messages(
                system_prompt="Você é JARVIS.",
                user_message="Revise minha arquitetura",
                memory=mem,
                knowledge_base=kb,
            )
            system_text = msgs[0].content
            self.assertIn("editor=VS Code", system_text)
            self.assertIn("Clean Architecture", system_text)
            self.assertIn("08:00 Briefing matinal", system_text)

    def test_multi_provider_failover_from_groq_to_google_gemini(self) -> None:
        clock = _FakeClock()
        visited_urls: list[str] = []

        def fake_transport(
            url: str,
            headers: dict[str, str],
            payload: dict[str, Any],
            timeout: int,
        ) -> tuple[int, dict[str, Any], dict[str, str]]:
            visited_urls.append(url)
            if "api.groq.com" in url:
                return 429, {"error": {"message": "groq rate limit"}}, {"Retry-After": "60"}
            if "generativelanguage.googleapis.com" in url:
                self.assertIn("x-goog-api-key", headers)
                self.assertIn("systemInstruction", payload)
                return (
                    200,
                    {"candidates": [{"content": {"parts": [{"text": "Respondendo via Google Gemini, Senhor."}]}}]},
                    {},
                )
            return 500, {}, {}

        cfg = LLMConfig(
            provider_order=("groq", "gemini"),
            groq_api_keys=("gsk_demo_key_1111",),
            gemini_api_keys=("AIzaSyDemoGeminiKey9999",),
            gemini_model="gemini-2.5-flash",
        )
        router = MultiProviderLLMRouter(cfg, transport=fake_transport, clock=clock)
        resp = router.chat(
            [
                LLMMessage(role="system", content="Você é JARVIS."),
                LLMMessage(role="user", content="Qual o plano?"),
            ]
        )
        self.assertTrue(resp.success)
        self.assertEqual(resp.provider, "gemini")
        self.assertEqual(resp.failovers, 1)
        self.assertIn("Google Gemini", resp.content)
        self.assertEqual(len(visited_urls), 2)

    def test_gemini_client_rotates_multiple_keys(self) -> None:
        clock = _FakeClock()

        def fake_transport(
            url: str,
            headers: dict[str, str],
            payload: dict[str, Any],
            timeout: int,
        ) -> tuple[int, dict[str, Any], dict[str, str]]:
            if headers.get("x-goog-api-key", "").endswith("1111"):
                return 429, {"error": {"message": "quota exceeded"}}, {}
            return 200, {"candidates": [{"content": {"parts": [{"text": "Segunda chave Gemini ativa."}]}}]}, {}

        client = GeminiLLMClient(
            api_keys=("AIzaSyKeyOne1111", "AIzaSyKeyTwo2222"),
            transport=fake_transport,
            clock=clock,
        )
        resp = client.chat([LLMMessage(role="user", content="Teste")])
        self.assertTrue(resp.success)
        self.assertEqual(resp.rotations, 1)
        self.assertIn("Segunda chave", resp.content)


if __name__ == "__main__":
    unittest.main()
