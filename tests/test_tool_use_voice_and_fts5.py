"""Testes de Function Calling (OpenAI + Gemini), navegação HUD por voz, TTS completo sem cortes, FTS5 e Telegram."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from core.config import IntegrationsConfig, KnowledgeBaseConfig, LLMConfig
from core.llm import GeminiLLMClient, LLMMessage, MultiProviderLLMRouter
from core.router import IntentRouter, parse_user_request
from core.tools import run_llm_with_tools
from integrations.channels import TelegramBotChannel
from knowledge_base import ExternalDriveManager, KnowledgeBaseRepository
from main import build_jarvis
from sensors.finance import FinanceSensor
from sensors.gods_eye import GodsEyeSensor
from sensors.http_client import HttpResponse
from sensors.weather import WeatherSensor
from sensors.web_research import WebResearchSensor
from skills.base import SkillRegistry
from skills.builtin import register_builtin_skills
from ui.server import JarvisHUDServer
from voice.speech_prep import sanitize_text_for_speech, split_text_for_speech


class _SimpleWeatherHttp:
    def get_json(self, url: str, params=None, headers=None) -> HttpResponse:
        if "api.open-meteo.com" in url:
            return HttpResponse(
                ok=True,
                status_code=200,
                data={
                    "current": {
                        "temperature_2m": 27.5,
                        "apparent_temperature": 29.0,
                        "relative_humidity_2m": 70,
                        "precipitation": 0.0,
                        "cloud_cover": 25,
                        "weather_code": 1,
                        "wind_speed_10m": 12.0,
                        "wind_gusts_10m": 18.0,
                        "time": "2026-12-07T17:00",
                    },
                    "daily": {
                        "temperature_2m_max": [30.5],
                        "temperature_2m_min": [21.8],
                        "precipitation_probability_max": [35],
                    },
                },
            )
        return HttpResponse(ok=False, error="mock")

    def get_text(self, url: str, params=None, headers=None) -> HttpResponse:
        return HttpResponse(ok=False, error="mock")


class TestVoiceFullLengthHudNavToolUseAndFts5(unittest.TestCase):
    def test_speech_prep_does_not_truncate_long_answers(self) -> None:
        long_answer = " ".join(
            f"Frase número {i} explicando detalhadamente a resposta completa para o Senhor."
            for i in range(1, 35)
        )
        self.assertGreater(len(long_answer), 2000)

        sanitized = sanitize_text_for_speech(long_answer)
        self.assertIn("Frase número 34", sanitized)

        chunks = split_text_for_speech(long_answer, chunk_chars=500)
        self.assertGreaterEqual(len(chunks), 4)
        self.assertIn("Frase número 1", chunks[0])
        self.assertIn("Frase número 34", chunks[-1])
        self.assertTrue(all(len(c) <= 520 for c in chunks))

    def test_natural_weather_and_gods_eye_navigation_routing(self) -> None:
        registry = SkillRegistry()
        register_builtin_skills(registry)
        router = IntentRouter(registry.list_skills())

        for cmd in (
            "qual é o clima?",
            "qual é o clima hoje?",
            "como está o tempo agora?",
            "vai chover hoje em São Paulo?",
            "qual a temperatura aqui?",
            "quais são as notícias de hoje?",
        ):
            match = router.route(parse_user_request(cmd))
            self.assertIsNotNone(match, msg=cmd)
            assert match is not None
            self.assertEqual(match.skill.name, "daily_context", msg=f"Esperado daily_context para: {cmd}")

        for cmd in (
            "entrar em modo olho de deus",
            "entra no modo olho de deus",
            "ativar modo olho de deus",
            "voltar para o núcleo",
            "sair do olho de deus",
            "modo widget",
            "expandir hud",
        ):
            match = router.route(parse_user_request(cmd))
            self.assertIsNotNone(match, msg=cmd)
            assert match is not None
            self.assertEqual(match.skill.name, "gods_eye", msg=f"Esperado gods_eye para: {cmd}")

    def test_hud_command_returns_ui_action_for_gods_eye_auto_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps(
                    {
                        "assistant": {"name": "JARVIS", "user_title": "Senhor"},
                        "ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False},
                        "gods_eye": {"focus_city": "São Paulo", "focus_region": "SP"},
                        "voice": {"mode": "text", "tts_engine": "none", "stt_engine": "none"},
                    }
                ),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True)
            fake_http = _SimpleWeatherHttp()
            jarvis.sensors["weather"] = WeatherSensor(fake_http, default_city="São Paulo")  # type: ignore[arg-type]
            jarvis.sensors["gods_eye"] = GodsEyeSensor(
                config=jarvis.config.gods_eye,
                http_client=fake_http,  # type: ignore[arg-type]
                weather_sensor=jarvis.sensors["weather"],
                finance_sensor=FinanceSensor(fake_http),  # type: ignore[arg-type]
                web_research_sensor=WebResearchSensor(fake_http),  # type: ignore[arg-type]
                memory=jarvis.memory,
            )

            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                req = Request(
                    f"{hud.url}/api/command",
                    data=json.dumps({"text": "JARVIS, entrar em modo olho de deus"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req, timeout=5) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    self.assertTrue(payload["success"])
                    self.assertIsNotNone(payload["ui_action"])
                    self.assertEqual(payload["ui_action"]["action"], "switch_view")
                    self.assertEqual(payload["ui_action"]["view"], "gods-eye")

                req_back = Request(
                    f"{hud.url}/api/command",
                    data=json.dumps({"text": "JARVIS, voltar para o núcleo"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_back, timeout=5) as resp_back:
                    p_back = json.loads(resp_back.read().decode("utf-8"))
                    self.assertEqual(p_back["ui_action"]["view"], "core")
            finally:
                hud.stop()
                jarvis.shutdown()

    def test_llm_function_calling_loop_fetches_weather_and_switches_hud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps(
                    {
                        "assistant": {"name": "JARVIS", "user_title": "Senhor"},
                        "gods_eye": {"focus_city": "São Paulo", "focus_region": "SP"},
                        "voice": {"mode": "text", "tts_engine": "none", "stt_engine": "none"},
                    }
                ),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True)
            fake_http = _SimpleWeatherHttp()
            jarvis.sensors["weather"] = WeatherSensor(fake_http, default_city="São Paulo")  # type: ignore[arg-type]

            step = {"n": 0}

            def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
                step["n"] += 1
                if step["n"] == 1:
                    self.assertIn("tools", payload)
                    return (
                        200,
                        {
                            "model": "openai/gpt-oss-120b",
                            "choices": [
                                {
                                    "message": {
                                        "content": "",
                                        "tool_calls": [
                                            {
                                                "id": "tc_1",
                                                "type": "function",
                                                "function": {"name": "get_weather", "arguments": '{"city": ""}'},
                                            },
                                            {
                                                "id": "tc_2",
                                                "type": "function",
                                                "function": {"name": "switch_hud_view", "arguments": '{"view": "gods-eye"}'},
                                            },
                                        ],
                                    }
                                }
                            ],
                        },
                        {},
                    )
                # Segunda chamada já contém a resposta da tool de clima com 27.5°C
                serialized = json.dumps(payload)
                self.assertIn("27.5", serialized)
                return (
                    200,
                    {
                        "model": "openai/gpt-oss-120b",
                        "choices": [
                            {
                                "message": {
                                    "content": "Em São Paulo faz 27,5°C agora, Senhor, e já abri o Olho de Deus."
                                }
                            }
                        ],
                    },
                    {},
                )

            router = MultiProviderLLMRouter(
                LLMConfig(provider_order=("groq",), groq_api_keys=("gsk_test_key_1234",), local_first_mode="off"),
                transport=fake_transport,
            )
            try:
                resp, ui_action, tools_used = run_llm_with_tools(
                    llm=router,
                    messages=[
                        LLMMessage("system", "Você é JARVIS."),
                        LLMMessage("user", "Me fala se está quente aqui e abre o painel radar"),
                    ],
                    context=jarvis._context,
                )
                self.assertTrue(resp.success)
                self.assertIn("27,5°C", resp.content)
                self.assertEqual(tools_used, ["get_weather", "switch_hud_view"])
                self.assertEqual(ui_action, {"action": "switch_view", "view": "gods-eye"})
            finally:
                jarvis.shutdown()

    def test_gemini_function_calling_parsing(self) -> None:
        def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
            self.assertIn("tools", payload)
            return (
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"functionCall": {"name": "get_weather", "args": {"city": "Salvador"}}}
                                ]
                            }
                        }
                    ]
                },
                {},
            )

        client = GeminiLLMClient(api_keys=("AIzaSyDemo1234",), transport=fake_transport)
        resp = client.chat(
            [LLMMessage("user", "Clima em Salvador?")],
            tools=[{"type": "function", "function": {"name": "get_weather", "description": "Clima", "parameters": {"type": "object", "properties": {}}}}],
        )
        self.assertTrue(resp.success)
        self.assertEqual(len(resp.tool_calls), 1)
        self.assertEqual(resp.tool_calls[0].name, "get_weather")
        self.assertEqual(resp.tool_calls[0].arguments["city"], "Salvador")

    def test_kb_fts5_accent_insensitive_and_obsidian_reindex(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fb_dir = Path(tmp) / "vault"
            repo = KnowledgeBaseRepository(ExternalDriveManager(KnowledgeBaseConfig(external_drive_path=None, fallback_dir=fb_dir)))
            repo.save_entry(
                topic="Arquitetura",
                title="Decisão sobre Microsserviços",
                summary="Adotamos arquitetura modular monolítica primeiro.",
                content="Comunicação limpa por eventos.",
            )

            # Busca sem acento ("decisao") encontra "Decisão" via FTS5 unicode61 remove_diacritics
            hits = repo.search("decisao modular")
            self.assertGreaterEqual(len(hits), 1)
            self.assertIn("Microsserviços", hits[0].title)

            # Cria nota manualmente como no Obsidian e reindexa bidirecionalmente
            manual_dir = fb_dir / "study_notes" / "ia"
            manual_dir.mkdir(parents=True, exist_ok=True)
            (manual_dir / "nota_obsidian.md").write_text(
                '---\ntitle: "Agentes Autônomos"\ntopic: "IA"\ntags:\n  - agentes\n  - rag\n---\n\n# Agentes Autônomos\n\nUso de Function Calling e memória vetorial.\n',
                encoding="utf-8",
            )
            re_res = repo.reindex_vault_markdown()
            self.assertEqual(re_res["imported"], 1)

            hits_obs = repo.search("autonomos")
            self.assertTrue(any("Agentes Autônomos" in h.title for h in hits_obs))

    def test_telegram_channel_whitelist(self) -> None:
        tg = TelegramBotChannel(
            IntegrationsConfig(telegram_bot_token="123:ABC", telegram_allowed_chat_ids=("999001",))
        )
        self.assertTrue(tg.is_configured())
        self.assertTrue(tg.is_chat_authorized("999001"))
        self.assertFalse(tg.is_chat_authorized("111222"))


if __name__ == "__main__":
    unittest.main()
