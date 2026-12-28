"""Testes da Fase 1 (Modelos e Provedores) com HTTP 100% simulado (sem rede/PC/contas reais)."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from core.config import LLMConfig, load_config
from core.doctor import JarvisDoctor
from core.events import EventBus
from core.llm import (
    AnthropicLLMClient,
    GeminiLLMClient,
    MultiProviderLLMRouter,
    OpenAICompatibleLLMClient,
)
from core.llm_types import LLMMessage
from core.models import ChannelType, UserRequest
from skills.builtin.brain_chat_skill import BrainChatSkill
from voice.speech_prep import sanitize_text_for_speech, split_text_for_speech

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestPhase1ModelsAndProviders(unittest.TestCase):
    def test_config_json_uses_current_models_and_no_hardcoded_ids_in_code(self) -> None:
        cfg_data = json.loads((PROJECT_ROOT / "config.json").read_text(encoding="utf-8"))
        llm_cfg = cfg_data["llm"]
        voice_cfg = cfg_data["voice"]
        ou_cfg = cfg_data["openultron"]

        self.assertEqual(llm_cfg["fast_model"], "openai/gpt-oss-20b")
        self.assertNotEqual(llm_cfg["fast_model"], "llama-3.1-8b-instant")
        self.assertEqual(llm_cfg["gemini_model"], "gemini-3.5-flash-lite")
        self.assertEqual(llm_cfg["gemini_deep_model"], "gemini-3.8-flash")
        self.assertNotIn("gemini-2.5", llm_cfg["gemini_model"])
        self.assertNotIn("gemini-2.5", llm_cfg["gemini_deep_model"])
        self.assertEqual(llm_cfg["claude_model"], "claude-haiku-5-5")
        self.assertTrue(llm_cfg.get("groq_vision_model"))
        self.assertTrue(llm_cfg.get("openrouter_vision_model"))
        self.assertTrue(voice_cfg.get("whisper_groq_model"))
        self.assertTrue(ou_cfg.get("nvidia_model"))

        forbidden_literals = (
            "llama-3.1-8b-instant",
            "gemini-2.5-flash",
            "gemini-2.5-pro",
            "gemini-3.5-flash-lite",
            "gemini-3.8-flash",
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "claude-3-5-haiku-latest",
            "claude-haiku-5-5",
            "gpt-4o-mini",
            "openrouter/free",
            "llama-3.3-70b",
            "meta-llama/llama-4-scout-17b-16e-instruct",
            "google/gemini-2.0-flash-exp:free",
            "nvidia/nemotron-3.5-lightning-30b-a3b",
            "whisper-large-v3-turbo",
        )
        pattern = re.compile(
            r"""(['"])(?:""" + "|".join(re.escape(m) for m in forbidden_literals) + r""")\1"""
        )

        offenders: list[str] = []
        for folder in ("core", "integrations", "skills", "voice"):
            for py_file in (PROJECT_ROOT / folder).rglob("*.py"):
                text = py_file.read_text(encoding="utf-8", errors="ignore")
                for lineno, line in enumerate(text.splitlines(), 1):
                    stripped = line.strip()
                    if stripped.startswith("#"):
                        continue
                    # Permite referência ao padrão regex/verificação de família no algoritmo de thinkingLevel
                    if pattern.search(line):
                        rel = py_file.relative_to(PROJECT_ROOT).as_posix()
                        offenders.append(f"{rel}:{lineno}: {stripped}")

        self.assertEqual(
            offenders,
            [],
            "IDs de modelo devem viver apenas no config.json; encontrados no código:\n" + "\n".join(offenders),
        )

    def test_groq_fast_model_uses_gpt_oss_20b_with_reasoning_effort_low(self) -> None:
        captured: list[dict[str, Any]] = []

        def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
            captured.append(payload)
            return (
                200,
                {
                    "model": payload["model"],
                    "choices": [{"message": {"content": "Brasília."}}],
                },
                {},
            )

        cfg = LLMConfig(
            provider="groq",
            provider_order=("groq",),
            groq_api_keys=("gsk_fake_test_key_1234",),
            local_first_mode="off",
        )
        router = MultiProviderLLMRouter(cfg, transport=fake_transport)
        resp = router.chat([LLMMessage(role="user", content="Qual a capital do Brasil?")])

        self.assertTrue(resp.success)
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["model"], "openai/gpt-oss-20b")
        self.assertEqual(captured[0].get("reasoning_effort"), "low")

    def test_gemini_3_uses_thinking_level_and_never_sends_minimal_to_3_8_flash(self) -> None:
        payloads: list[dict[str, Any]] = []

        def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
            payloads.append(payload)
            return 200, {"candidates": [{"content": {"parts": [{"text": "OK."}]}}]}, {}

        # 1) gemini-3.5-flash-lite aceita "minimal"
        c_lite = GeminiLLMClient(
            api_keys=("AIzaFakeKey1234567890",),
            model="gemini-3.5-flash-lite",
            transport=fake_transport,
        )
        r1 = c_lite.chat([LLMMessage(role="user", content="Oi")], enable_thinking=False)
        self.assertTrue(r1.success)
        tc1 = payloads[-1]["generationConfig"].get("thinkingConfig")
        self.assertEqual(tc1, {"thinkingLevel": "minimal"})
        self.assertNotIn("thinkingBudget", tc1 or {})

        # 2) gemini-3.8-flash NÃO aceita "minimal" -> deve usar "low"
        c_38 = GeminiLLMClient(
            api_keys=("AIzaFakeKey1234567890",),
            model="gemini-3.8-flash",
            transport=fake_transport,
        )
        r2 = c_38.chat([LLMMessage(role="user", content="Oi")], enable_thinking=False)
        self.assertTrue(r2.success)
        tc2 = payloads[-1]["generationConfig"].get("thinkingConfig")
        self.assertEqual(tc2, {"thinkingLevel": "low"})

        # 3) gemini-3.8-flash com enable_thinking=True -> "high"
        r3 = c_38.chat([LLMMessage(role="user", content="Analise")], enable_thinking=True)
        self.assertTrue(r3.success)
        tc3 = payloads[-1]["generationConfig"].get("thinkingConfig")
        self.assertEqual(tc3, {"thinkingLevel": "high"})

        # 4) gemini-3.1-pro-preview também não deve receber "minimal"
        c_pro = GeminiLLMClient(
            api_keys=("AIzaFakeKey1234567890",),
            model="gemini-3.1-pro-preview",
            transport=fake_transport,
        )
        r4 = c_pro.chat([LLMMessage(role="user", content="Oi")], enable_thinking=False)
        self.assertTrue(r4.success)
        tc4 = payloads[-1]["generationConfig"].get("thinkingConfig")
        self.assertEqual(tc4, {"thinkingLevel": "low"})

        # 5) Stream SSE do gemini-3.8-flash também envia thinkingLevel="low"
        stream_payloads: list[dict[str, Any]] = []

        def fake_stream(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
            stream_payloads.append(payload)
            lines = [
                'data: {"candidates":[{"content":{"parts":[{"text":"Stream OK."}]}}]}\n',
            ]
            return 200, {}, iter(lines)

        c_38_stream = GeminiLLMClient(
            api_keys=("AIzaFakeKey1234567890",),
            model="gemini-3.8-flash",
            stream_transport=fake_stream,
        )
        deltas: list[str] = []
        r5 = c_38_stream.chat_stream([LLMMessage(role="user", content="Oi")], on_delta=deltas.append, enable_thinking=False)
        self.assertTrue(r5.success)
        self.assertEqual(stream_payloads[0]["generationConfig"].get("thinkingConfig"), {"thinkingLevel": "low"})
        self.assertEqual("".join(deltas), "Stream OK.")

    def test_decommissioned_model_triggers_fallback_and_visible_warning_sync(self) -> None:
        calls: list[tuple[str, str]] = []

        def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
            if "api.groq.com" in url:
                model = payload.get("model", "")
                calls.append(("groq", model))
                if model == "modelo-desligado-groq":
                    return (
                        400,
                        {
                            "error": {
                                "code": "model_decommissioned",
                                "message": "The model `modelo-desligado-groq` has been decommissioned.",
                            }
                        },
                        {},
                    )
                return (
                    404,
                    {"error": {"code": "model_not_found", "message": "Model not found."}},
                    {},
                )
            if "generativelanguage.googleapis.com" in url:
                calls.append(("gemini", "gemini-3.5-flash-lite"))
                return (
                    200,
                    {"candidates": [{"content": {"parts": [{"text": "Resposta via fallback Gemini."}]}}]},
                    {},
                )
            return 500, {}, {}

        cfg = LLMConfig(
            provider="groq",
            provider_order=("groq", "gemini"),
            model="modelo-inexistente-groq",
            fast_model="modelo-desligado-groq",
            groq_api_keys=("gsk_fake_key_1111",),
            gemini_api_keys=("AIzaFakeGeminiKey2222",),
            gemini_model="gemini-3.5-flash-lite",
            local_first_mode="off",
        )
        router = MultiProviderLLMRouter(cfg, transport=fake_transport)
        resp = router.chat([LLMMessage(role="user", content="Qual a hora em Tóquio?")])

        self.assertTrue(resp.success)
        self.assertEqual(resp.provider, "gemini")
        self.assertEqual(resp.content, "Resposta via fallback Gemini.")
        self.assertTrue(resp.warnings, "Erro de modelo desligado/inexistente deve gerar aviso visível.")
        joined_warnings = " ".join(resp.warnings).lower()
        self.assertIn("fallback", joined_warnings)
        self.assertTrue(
            "modelo-desligado-groq" in joined_warnings or "modelo-inexistente-groq" in joined_warnings
        )
        # Não desperdiçou retry 400 em cima do modelo já marcado como decommissioned
        self.assertEqual(calls.count(("groq", "modelo-desligado-groq")), 1)

        # Verifica que BrainChatSkill expõe o aviso visivelmente ao usuário e via evento
        bus = EventBus()
        emitted_warnings: list[dict[str, Any]] = []
        bus.subscribe("llm.warning", lambda ev: emitted_warnings.append(ev.payload))

        fake_mem = SimpleNamespace(
            list_preferences=lambda: [],
            list_learnings=lambda limit=5: [],
            search_learnings=lambda q, limit=3: [],
            list_routine=lambda: [],
            get_recent_turns=lambda limit=4: [],
        )
        fake_kb = SimpleNamespace(search=lambda q, limit=2: [])
        fake_ctx = SimpleNamespace(
            llm=router,
            multi_ai=None,
            openultron=None,
            openjarvis=None,
            memory=fake_mem,
            knowledge_base=fake_kb,
            event_bus=bus,
            config=SimpleNamespace(
                assistant=SimpleNamespace(user_title="Senhor", system_prompt="Você é JARVIS."),
                llm=cfg,
            ),
        )
        req = UserRequest(
            raw_text="Qual a capital do Japão?",
            cleaned_text="Qual a capital do Japão?",
            normalized_text="qual a capital do japao",
            channel=ChannelType.TERMINAL,
            user_id="local_user",
        )
        result = BrainChatSkill().execute(req, fake_ctx)
        self.assertTrue(result.success)
        self.assertIn("Aviso", result.message)
        self.assertIn("Resposta via fallback Gemini.", result.message)
        self.assertTrue(result.data.get("warnings"))
        self.assertTrue(emitted_warnings)

    def test_decommissioned_model_triggers_fallback_and_visible_warning_streaming(self) -> None:
        stream_calls: list[str] = []

        def fake_stream(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
            stream_calls.append(url)
            if "api.groq.com" in url:
                return (
                    404,
                    {},
                    iter(['{"error":{"code":"model_not_found","message":"The model does not exist"}}']),
                )
            if "generativelanguage.googleapis.com" in url:
                return (
                    200,
                    {},
                    iter(
                        [
                            'data: {"candidates":[{"content":{"parts":[{"text":"Olá, "}]}}]}\n',
                            'data: {"candidates":[{"content":{"parts":[{"text":"fallback stream!"}]}}]}\n',
                        ]
                    ),
                )
            return 500, {}, iter([])

        def unexpected_sync_transport(*_args, **_kwargs):
            raise AssertionError("HTTP 404 de modelo no streaming não deve re-tentar self.chat() no mesmo modelo!")

        cfg = LLMConfig(
            provider="groq",
            provider_order=("groq", "gemini"),
            model="modelo-inexistente",
            fast_model="modelo-inexistente",
            groq_api_keys=("gsk_fake_key_1111",),
            gemini_api_keys=("AIzaFakeGeminiKey2222",),
            gemini_model="gemini-3.5-flash-lite",
            local_first_mode="off",
        )
        router = MultiProviderLLMRouter(cfg, transport=unexpected_sync_transport, stream_transport=fake_stream)
        deltas: list[str] = []
        resp = router.chat([LLMMessage(role="user", content="Teste stream")], on_delta=deltas.append)

        self.assertTrue(resp.success)
        self.assertEqual(resp.provider, "gemini")
        self.assertEqual("".join(deltas), "Olá, fallback stream!")
        self.assertEqual(resp.content, "Olá, fallback stream!")
        self.assertTrue(resp.warnings)
        self.assertIn("modelo-inexistente", " ".join(resp.warnings))
        self.assertEqual(len(stream_calls), 2)

    def test_reasoning_never_leaks_to_response_streaming_or_tts(self) -> None:
        # 1) OpenAI-compatible sync: campo reasoning + tag <think> inline
        def fake_openai_sync(_url, _headers, _payload, _timeout):
            return (
                200,
                {
                    "model": "openai/gpt-oss-20b",
                    "choices": [
                        {
                            "message": {
                                "reasoning": "RACIOCINIO_SECRETO_CAMPO",
                                "reasoning_content": "RACIOCINIO_SECRETO_CONTENT",
                                "content": "<think>PENSAMENTO_INLINE_SECRETO</think>\nResposta final limpa.",
                            }
                        }
                    ],
                },
                {},
            )

        oa_sync = OpenAICompatibleLLMClient(
            provider_name="groq",
            model="openai/gpt-oss-20b",
            base_url="https://api.groq.com/openai/v1",
            api_keys=("gsk_fake_1234",),
            transport=fake_openai_sync,
        )
        r_sync = oa_sync.chat([LLMMessage(role="user", content="Oi")])
        self.assertTrue(r_sync.success)
        self.assertEqual(r_sync.content, "Resposta final limpa.")
        self.assertNotIn("SECRETO", r_sync.content)

        # 2) OpenAI-compatible SSE streaming: delta.reasoning + <think> quebrado entre chunks
        def fake_openai_stream(_url, _headers, _payload, _timeout):
            chunks = [
                'data: {"choices":[{"delta":{"reasoning":"SEGREDO_DELTA_1"}}]}\n',
                'data: {"choices":[{"delta":{"reasoning_content":"SEGREDO_DELTA_2"}}]}\n',
                'data: {"choices":[{"delta":{"content":"<thi"}}]}\n',
                'data: {"choices":[{"delta":{"content":"nk>CADEIA_INTERNA_OCULTA</th"}}]}\n',
                'data: {"choices":[{"delta":{"content":"ink>Olá, "}}]}\n',
                'data: {"choices":[{"delta":{"content":"Senhor!"}}]}\n',
                "data: [DONE]\n",
            ]
            return 200, {}, iter(chunks)

        oa_stream = OpenAICompatibleLLMClient(
            provider_name="groq",
            model="openai/gpt-oss-20b",
            base_url="https://api.groq.com/openai/v1",
            api_keys=("gsk_fake_1234",),
            stream_transport=fake_openai_stream,
        )
        oa_deltas: list[str] = []
        r_stream = oa_stream.chat_stream([LLMMessage(role="user", content="Oi")], on_delta=oa_deltas.append)
        self.assertTrue(r_stream.success)
        self.assertEqual("".join(oa_deltas).strip(), "Olá, Senhor!")
        self.assertEqual(r_stream.content, "Olá, Senhor!")
        self.assertNotIn("SEGREDO", "".join(oa_deltas))
        self.assertNotIn("CADEIA_INTERNA", "".join(oa_deltas))

        # 3) Gemini sync & stream: part.thought=True e <thought> inline
        def fake_gemini_stream(_url, _headers, _payload, _timeout):
            chunks = [
                'data: {"candidates":[{"content":{"parts":[{"text":"PENSAMENTO_GEMINI","thought":true}]}}]}\n',
                'data: {"candidates":[{"content":{"parts":[{"text":"<thought>OCULTO_TAG</thought>Resposta Gemini."}]}}]}\n',
            ]
            return 200, {}, iter(chunks)

        gem = GeminiLLMClient(
            api_keys=("AIzaFakeKey1234567890",),
            model="gemini-3.5-flash-lite",
            stream_transport=fake_gemini_stream,
        )
        gem_deltas: list[str] = []
        r_gem = gem.chat_stream([LLMMessage(role="user", content="Oi")], on_delta=gem_deltas.append)
        self.assertTrue(r_gem.success)
        self.assertEqual("".join(gem_deltas).strip(), "Resposta Gemini.")
        self.assertEqual(r_gem.content, "Resposta Gemini.")
        self.assertNotIn("PENSAMENTO_GEMINI", "".join(gem_deltas))
        self.assertNotIn("OCULTO_TAG", "".join(gem_deltas))

        # 4) Anthropic Claude: ignora blocos type="thinking" e tags <thinking>
        def fake_claude(_url, _headers, _payload, _timeout):
            return (
                200,
                {
                    "model": "claude-haiku-5-5",
                    "content": [
                        {"type": "thinking", "thinking": "BLOCO_CLAUDE_SECRETO"},
                        {"type": "text", "text": "<thinking>TAG_CLAUDE_SECRETA</thinking>Resposta Claude."},
                    ],
                },
                {},
            )

        cl = AnthropicLLMClient(api_keys=("sk-ant-fake-1234",), transport=fake_claude)
        r_cl = cl.chat([LLMMessage(role="user", content="Oi")])
        self.assertTrue(r_cl.success)
        self.assertEqual(r_cl.content, "Resposta Claude.")

        # 5) Defesa em profundidade no TTS (sanitize_text_for_speech / split_text_for_speech)
        tts_in = "<think>raciocínio interno que nunca deve ser falado</think> Bom dia, Senhor."
        tts_out = sanitize_text_for_speech(tts_in)
        self.assertEqual(tts_out, "Bom dia, Senhor.")
        self.assertNotIn("raciocínio", tts_out.lower())
        self.assertEqual(split_text_for_speech(tts_in), ["Bom dia, Senhor."])

    def test_doctor_validates_configured_models_against_provider_catalog(self) -> None:
        llm_cfg = LLMConfig(
            provider="groq",
            provider_order=("groq", "gemini", "nvidia"),
            model="openai/gpt-oss-120b",
            fast_model="openai/gpt-oss-20b",
            groq_api_keys=("gsk_fake_key_1234",),
            gemini_api_keys=("AIzaFakeKey1234567890",),
            gemini_model="gemini-3.5-flash-lite",
            gemini_deep_model="gemini-3.8-flash",
            nvidia_api_keys=("nvapi-fake-key-1234",),
            nvidia_model="nvidia/nemotron-3.5-lightning-30b-a3b",
            local_first_mode="off",
        )
        fake_orch = SimpleNamespace(
            config=SimpleNamespace(
                llm=llm_cfg,
                openultron=SimpleNamespace(
                    nvidia_api_key="nvapi-fake-key-1234",
                    nvidia_model="nvidia/nemotron-3.5-lightning-30b-a3b",
                ),
            ),
            llm=SimpleNamespace(
                is_local_reachable=lambda: False,
                status_report=lambda: {"configured": True},
            ),
        )

        # Caso A: todos os modelos existem nas listas dos provedores
        def fake_get_all_ok(url: str, headers: dict[str, str], timeout: float):
            if "api.groq.com" in url:
                return 200, {
                    "data": [
                        {"id": "openai/gpt-oss-120b"},
                        {"id": "openai/gpt-oss-20b"},
                        {"id": "meta-llama/llama-4-scout-17b-16e-instruct"},
                    ]
                }
            if "generativelanguage.googleapis.com" in url:
                return 200, {
                    "models": [
                        {"name": "models/gemini-3.5-flash-lite", "baseModelId": "gemini-3.5-flash-lite"},
                        {"name": "models/gemini-3.8-flash", "baseModelId": "gemini-3.8-flash"},
                    ]
                }
            if "integrate.api.nvidia.com" in url:
                return 200, {"data": [{"id": "nvidia/nemotron-3.5-lightning-30b-a3b"}]}
            return 404, {}

        doc_ok = JarvisDoctor(fake_orch, http_get=fake_get_all_ok)
        chk_ok = doc_ok._check_configured_models()
        self.assertEqual(chk_ok.status, "OK", chk_ok.detail)
        self.assertIn("openai/gpt-oss-20b", chk_ok.detail)
        self.assertIn("gemini-3.5-flash-lite", chk_ok.detail)

        # Caso B: modelo fast da Groq desligado (ausente na lista da API) -> FAIL explícito
        def fake_get_missing_groq(url: str, headers: dict[str, str], timeout: float):
            if "api.groq.com" in url:
                return 200, {"data": [{"id": "openai/gpt-oss-120b"}]}
            return fake_get_all_ok(url, headers, timeout)

        doc_fail = JarvisDoctor(fake_orch, http_get=fake_get_missing_groq)
        chk_fail = doc_fail._check_configured_models()
        self.assertEqual(chk_fail.status, "FAIL")
        self.assertIn("openai/gpt-oss-20b", chk_fail.detail)
        self.assertIn("groq", chk_fail.detail.lower())

    def test_nvidia_nim_provider_wired_in_config_and_router_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env.test"
            env_file.write_text("NVIDIA_API_KEY=nvapi-test-isolated-123456\n", encoding="utf-8")
            cfg = load_config(
                config_path=PROJECT_ROOT / "config.json",
                env_path=env_file,
                base_dir=root,
            )
            self.assertEqual(cfg.openultron.nvidia_api_key, "nvapi-test-isolated-123456")
            self.assertIn("nvapi-test-isolated-123456", cfg.llm.nvidia_api_keys)

            captured_urls: list[str] = []

            def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
                captured_urls.append(url)
                return (
                    200,
                    {"model": payload["model"], "choices": [{"message": {"content": "Resposta NVIDIA NIM."}}]},
                    {},
                )

            router = MultiProviderLLMRouter(cfg.llm, transport=fake_transport)
            resp = router.chat([LLMMessage(role="user", content="Teste NVIDIA")])
            self.assertTrue(resp.success)
            self.assertEqual(resp.provider, "nvidia")
            self.assertEqual(resp.content, "Resposta NVIDIA NIM.")
            self.assertTrue(any("integrate.api.nvidia.com" in u for u in captured_urls))


if __name__ == "__main__":
    unittest.main()
