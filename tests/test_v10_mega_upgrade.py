"""Testes unitários da v10.0: Bootstrap Lazy, Roteador <300ms, Multi-IA, 20+ Agentes 6 Andares, Globo 3D e Conexões."""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core.bootstrap import build_core, build_integrations, build_jarvis, build_ui, build_voice
from core.config import LLMConfig
from core.connections_manager import ConnectionsManager
from core.events import EventBus
from core.llm import FastModelRouter, GeminiLLMClient, MultiProviderLLMRouter
from core.llm_types import LLMMessage, LLMResponse
from core.multi_ai import MultiAIOrchestrator
from core.prompts import build_jarvis_system_prompt, detect_sagacious_intent
from integrations.agents import AgentFactory, AgentOfficeHub
from ui.server import JarvisHUDServer
from voice.speech_prep import normalize_biblical_references_for_speech


class _FakeAIProvider:
    """Provedor de IA simulado com latência controlada para validar execução paralela Multi-IA."""

    def __init__(self, name: str, model: str, answer: str, delay_s: float = 0.03) -> None:
        self.provider_name = name
        self._model = model
        self._answer = answer
        self._delay_s = delay_s
        self.calls = 0

    def is_configured(self) -> bool:
        return True

    def status_report(self) -> dict:
        return {"provider": self.provider_name, "model": self._model, "configured": True, "total_keys": 1, "healthy_keys": 1}

    def chat(self, messages, temperature=None, max_tokens=None, tools=None, enable_thinking=False):
        self.calls += 1
        time.sleep(self._delay_s)
        return LLMResponse(
            success=True,
            content=self._answer,
            provider=self.provider_name,
            model=self._model,
        )


class TestV10MegaUpgrade(unittest.TestCase):
    # ------------------------------------------------------------------
    # ETAPA 0: Fábricas Modulares + Lazy Init + Public Runtime Attach
    # ------------------------------------------------------------------
    def test_etapa0_modular_bootstrap_and_lazy_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.json"
            env = root / ".env"
            cfg.write_text(json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}}), encoding="utf-8")
            env.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\nVOICE_WAKE_LISTENER_ENABLED=true\n", encoding="utf-8")

            # Fábricas individuais funcionam de forma desacoplada
            core_b = build_core(config_path=cfg, env_path=env, base_dir=root)
            int_b = build_integrations(core_b, dry_run_pc=True, lazy_services=True)
            voice_b = build_voice(core_b, lazy_services=True)
            self.assertIsNotNone(core_b.multi_ai)
            self.assertFalse(int_b.gesture_3d.running)
            self.assertFalse(voice_b.wake_listener.is_running)

            # build_jarvis com lazy_services=True NÃO sobe scheduler nem wake_listener
            orch = build_jarvis(config_path=cfg, env_path=env, base_dir=root, dry_run_pc=True, lazy_services=True)
            try:
                self.assertIsNotNone(orch.doctor)
                self.assertIsNotNone(orch.scheduler)
                assert orch.scheduler is not None
                self.assertFalse(orch.scheduler.running)
                assert orch.wake_listener is not None
                self.assertFalse(orch.wake_listener.is_running)
                ui_b = build_ui(orch, hud_port=0)
                self.assertIsNotNone(ui_b.hud_server)
            finally:
                orch.shutdown()

    # ------------------------------------------------------------------
    # ETAPA 1: Roteador Ultrarrápido (<300ms), Zero Thinking & Intelecto Sagaz
    # ------------------------------------------------------------------
    def test_etapa1_fast_router_under_300ms_zero_thinking_and_sagacious_mode(self) -> None:
        # 1) Pedido rotineiro/voz -> tier fast, thinking=False, latência << 300ms
        simple_msgs = [LLMMessage(role="user", content="Qual é a capital do Texas?")]
        t0 = time.perf_counter()
        dec_voice = FastModelRouter.decide(simple_msgs, voice_mode=True)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 300.0)
        self.assertLess(dec_voice.latency_ms, 300.0)
        self.assertEqual(dec_voice.tier, "fast")
        self.assertFalse(dec_voice.reasoning_enabled)

        # 2) Pedido "qual é a verdade?" -> ativa Modo Sagaz & pensamento crítico + thinking
        truth_prompt = "JARVIS, qual é a verdade sobre trabalhar remoto nos EUA?"
        self.assertTrue(detect_sagacious_intent(truth_prompt))
        dec_truth = FastModelRouter.decide([LLMMessage(role="user", content=truth_prompt)], voice_mode=True)
        self.assertEqual(dec_truth.tier, "deep")
        self.assertTrue(dec_truth.reasoning_enabled)
        self.assertTrue(dec_truth.sagacious_mode)

        sys_prompt = build_jarvis_system_prompt("", truth_prompt, user_title="Senhor")
        self.assertIn("MODO SAGAZ", sys_prompt)
        self.assertIn("Evidências", sys_prompt)

        # 3) GeminiLLMClient envia thinkingLevel="minimal" no Gemini 3.5 Flash-Lite quando enable_thinking=False
        captured_payloads: list[dict] = []

        def fake_transport(_url, _headers, payload, _timeout):
            captured_payloads.append(payload)
            return 200, {"candidates": [{"content": {"parts": [{"text": "Austin."}]}}]}, {}

        gem = GeminiLLMClient(api_keys=("AIzaFakeKey123456789012345",), model="gemini-3.5-flash-lite", transport=fake_transport)
        resp = gem.chat(simple_msgs, enable_thinking=False)
        self.assertTrue(resp.success)
        self.assertEqual(captured_payloads[0]["generationConfig"].get("thinkingConfig"), {"thinkingLevel": "minimal"})

        # 4) Normalização bíblica preservada na v10.0
        self.assertEqual(
            normalize_biblical_references_for_speech("Mateus 12:10"),
            "Mateus, capítulo 12, versículo 10",
        )

    # ------------------------------------------------------------------
    # ETAPA 1b: Orquestração Multi-IA Simultânea (Paralelismo & Consenso)
    # ------------------------------------------------------------------
    def test_etapa1_multi_ai_parallel_orchestration_and_consensus(self) -> None:
        p_groq = _FakeAIProvider("groq", "llama-3.1-8b-instant", "Resposta consolidada: Python é excelente para automação e IA.", delay_s=0.04)
        p_gemini = _FakeAIProvider("gemini", "gemini-3.5-flash-lite", "Python lidera automação, dados e IA moderna com vasto ecossistema.", delay_s=0.04)
        p_claude = _FakeAIProvider("claude", "claude-3-5-haiku-latest", "Python combina clareza sintática com bibliotecas sólidas para automação e IA.", delay_s=0.04)

        router = MultiProviderLLMRouter(
            llm_config=LLMConfig(local_first_mode="off"),
            providers=[p_groq, p_gemini, p_claude],
        )
        bus = EventBus()
        seen_events: list[str] = []
        for ev_name in ("multi_ai.started", "multi_ai.provider_done", "multi_ai.completed"):
            bus.subscribe(ev_name, lambda ev, n=ev_name: seen_events.append(n))

        multi = MultiAIOrchestrator(llm_router=router, event_bus=bus, max_parallel=4)
        res = multi.query_parallel("Por que usar Python em automação?", mode="consensus", synthesize=True)

        self.assertTrue(res.success)
        self.assertEqual(len(res.providers_used), 3)
        self.assertEqual(set(res.providers_used), {"groq", "gemini", "claude"})
        self.assertGreater(res.agreement_score, 0.3)
        self.assertIn("multi_ai.started", seen_events)
        self.assertIn("multi_ai.provider_done", seen_events)
        self.assertIn("multi_ai.completed", seen_events)
        self.assertTrue(res.final_answer)

    # ------------------------------------------------------------------
    # ETAPA 2: 20+ Agentes Especializados nos 6 Andares (1F–6F)
    # ------------------------------------------------------------------
    def test_etapa2_twenty_plus_agents_across_six_floors(self) -> None:
        expected_22 = {
            # 1F
            "jarvis_maestro": 1, "triagem": 1, "agenda_rotina": 1, "sentinela": 1,
            # 2F
            "engenheiro_python": 2, "arquiteto_poliglota": 2, "qa_revisor": 2, "devops_docker": 2,
            # 3F
            "radar_shopee": 3, "radar_ml": 3, "copy_video": 3, "estrategista_receita": 3,
            # 4F
            "blue_team": 4, "red_team_edu": 4, "auditor_codigo": 4,
            # 5F
            "scout_dallas": 5, "tutor_ads": 5, "coach_ingles": 5,
            # 6F
            "pesquisador_web": 6, "teologo_biblico": 6, "produtor_musical": 6, "curador_memoria": 6,
        }
        with tempfile.TemporaryDirectory() as tmp:
            factory = AgentFactory(storage_path=Path(tmp) / "agents.json")
            detailed = factory.list_detailed()
            self.assertGreaterEqual(len(detailed), 22)
            by_name = {a["name"]: a for a in detailed}

            for ag_name, expected_floor in expected_22.items():
                self.assertIn(ag_name, by_name, f"Agente obrigatório ausente: {ag_name}")
                self.assertEqual(by_name[ag_name]["floor"], expected_floor, f"Andar incorreto para {ag_name}")

            office = AgentOfficeHub(dry_run=True)
            office.sync_from_factory(factory)
            snap = office.snapshot()
            self.assertEqual(len(snap["floors"]), 6)
            floors_present = {d["floor"] for d in snap["desks"]}
            self.assertEqual(floors_present, {1, 2, 3, 4, 5, 6})

    # ------------------------------------------------------------------
    # ETAPAS 3 & 4: Globo 3D, Glassmorphism & Endpoints Seguros da Aba CONEXÕES
    # ------------------------------------------------------------------
    def test_etapa3_and_4_globe_3d_glassmorphism_and_secure_connections_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}, "mausbot": {"enabled": False}}),
                encoding="utf-8",
            )
            env_path.write_text(
                "# Comentário preservado do usuário\n"
                f"LOCAL_DATA_DIR={root / 'data'}\n"
                "EXTERNAL_DRIVE_PATH=\n"
                "CUSTOM_USER_KEY=NAO_DEVE_SUMIR_123\n"
                "GROQ_API_KEYS=gsk_secret_real_value_99887766\n",
                encoding="utf-8",
            )

            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True, lazy_services=True)
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            # Injeta mock HTTP determinístico na ConnectionsManager isolada para este teste
            hud.connections_manager = ConnectionsManager(
                jarvis,
                env_path=env_path,
                config_path=cfg_path,
                http_probe=lambda url, _hdrs, _t: (200, "OK"),
            )
            hud.start(open_browser=False, blocking=False)
            try:
                # 1) HTML + Assets Etapa 3 & 4 (Globo 3D, Glassmorphism CSS, 6 Andares, Aba Conexões)
                with urlopen(f"{hud.url}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                for marker in (
                    "glassmorphism_v10.css",
                    "gods_eye_globe.js",
                    "connections_v10.js",
                    "tab-connections",
                    "view-connections",
                    "globe-fly-dallas",
                    "5F Dallas/ADS",
                    "6F Biblioteca",
                    "deep-mode-btn",
                    "multi-ai-btn",
                ):
                    self.assertIn(marker, html, f"Marcador ausente no HTML: {marker}")

                for asset in ("/static/js/gods_eye_globe.js", "/static/css/glassmorphism_v10.css", "/static/js/connections_v10.js"):
                    with urlopen(f"{hud.url}{asset}", timeout=5) as r:
                        self.assertEqual(r.status, 200)
                        self.assertGreater(len(r.read()), 500)

                # 2) GET /api/connections exige token de sessão e mascara segredos (NUNCA expõe valor real!)
                req_conns = Request(
                    f"{hud.url}/api/connections",
                    headers={"X-Jarvis-Token": hud.session_token},
                    method="GET",
                )
                with urlopen(req_conns, timeout=5) as r:
                    raw_body = r.read().decode("utf-8")
                self.assertNotIn("gsk_secret_real_value_99887766", raw_body)
                conn_data = json.loads(raw_body)
                self.assertTrue(conn_data["ok"])
                ids = {c["id"] for c in conn_data["connections"]}
                for req_id in (
                    "groq", "gemini", "claude", "openai", "openrouter", "ollama",
                    "elevenlabs", "fish_audio", "whatsapp", "telegram", "email",
                    "google", "github", "notion", "spotify", "maestri",
                    "antigravity", "mausbot", "external_drive",
                ):
                    self.assertIn(req_id, ids)

                # 3) POST /api/connections/save SEM token de segurança -> BLOQUEADO (HTTP 403)
                req_no_tok = Request(
                    f"{hud.url}/api/connections/save",
                    data=json.dumps({"service_id": "github", "values": {"GITHUB_TOKEN": "ghp_hack"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx_err:
                    urlopen(req_no_tok, timeout=5)
                self.assertEqual(ctx_err.exception.code, 403)
                ctx_err.exception.close()

                # 4) POST /api/connections/save COM token -> grava preservando chaves/comentários antigos!
                req_save = Request(
                    f"{hud.url}/api/connections/save",
                    data=json.dumps({"service_id": "github", "values": {"GITHUB_TOKEN": "ghp_valid_token_123456"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_save, timeout=5) as r:
                    save_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(save_res["ok"])
                env_after = env_path.read_text(encoding="utf-8")
                self.assertIn("# Comentário preservado do usuário", env_after)
                self.assertIn("CUSTOM_USER_KEY=NAO_DEVE_SUMIR_123", env_after)
                self.assertIn("GROQ_API_KEYS=gsk_secret_real_value_99887766", env_after)
                self.assertIn("GITHUB_TOKEN=ghp_valid_token_123456", env_after)

                # 5) POST /api/connections/test valida com feedback imediato
                req_test = Request(
                    f"{hud.url}/api/connections/test",
                    data=json.dumps({"service_id": "github"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_test, timeout=5) as r:
                    test_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(test_res["ok"])

                # 6) POST /api/connections/disconnect limpa apenas o serviço solicitado
                req_disc = Request(
                    f"{hud.url}/api/connections/disconnect",
                    data=json.dumps({"service_id": "github"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_disc, timeout=5) as r:
                    disc_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(disc_res["ok"])
                self.assertFalse(disc_res["connection"]["connected"])
                self.assertIn("GROQ_API_KEYS=gsk_secret_real_value_99887766", env_path.read_text(encoding="utf-8"))

                # 7) POST /api/llm/deep-mode alterna Modo Sagaz/Profundo
                req_deep = Request(
                    f"{hud.url}/api/llm/deep-mode",
                    data=json.dumps({"enabled": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_deep, timeout=5) as r:
                    deep_res = json.loads(r.read().decode("utf-8"))
                self.assertTrue(deep_res["ok"])
                self.assertTrue(deep_res["deep_mode"])
            finally:
                hud.stop()
                jarvis.shutdown()


if __name__ == "__main__":
    unittest.main()
