"""Testes completos das novas funcionalidades: Olho de Deus, Local-First LLM, Saúde do PC, Limpeza Segura e Segurança."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core.config import GodsEyeConfig, KnowledgeBaseConfig, LLMConfig, PCControlConfig
from core.llm import LLMMessage, MultiProviderLLMRouter, build_second_brain_messages, classify_task_complexity
from core.logging_config import AuditLogger
from core.permissions import PermissionPolicy
from core.router import IntentRouter, parse_user_request
from integrations.windows.pc_controller import WindowsPCController
from knowledge_base.repository import KnowledgeBaseRepository
from knowledge_base.storage import ExternalDriveManager
from main import build_jarvis
from memory.manager import MemoryManager
from sensors.finance import FinanceSensor
from sensors.gods_eye import GodsEyeSensor, haversine_km
from sensors.http_client import HttpResponse
from sensors.weather import WeatherSensor
from sensors.web_research import WebResearchSensor
from skills.base import SkillRegistry
from skills.builtin import register_builtin_skills
from ui.server import JarvisHUDServer


class _FakeHttpClient:
    """Stub determinístico de ResilientHttpClient para testar Olho de Deus 100% offline."""

    def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        if "api.open-meteo.com" in url:
            return HttpResponse(
                ok=True,
                status_code=200,
                data={
                    "current": {
                        "temperature_2m": 28.4,
                        "apparent_temperature": 30.1,
                        "relative_humidity_2m": 66,
                        "precipitation": 0.0,
                        "cloud_cover": 35,
                        "weather_code": 2,
                        "wind_speed_10m": 14.2,
                        "wind_gusts_10m": 22.0,
                        "time": "2026-12-07T16:00",
                    },
                    "daily": {
                        "temperature_2m_max": [31.0],
                        "temperature_2m_min": [22.5],
                        "precipitation_probability_max": [40],
                    },
                },
            )
        if "earthquake.usgs.gov" in url:
            return HttpResponse(
                ok=True,
                status_code=200,
                data={
                    "features": [
                        {
                            "id": "us_demo_1",
                            "properties": {
                                "mag": 5.2,
                                "place": "40 km W of Tarauaca, Brazil",
                                "time": 1765120000000,
                                "tsunami": 0,
                                "url": "https://earthquake.usgs.gov/demo",
                            },
                            "geometry": {"coordinates": [-71.1, -8.1, 610.0]},
                        }
                    ]
                },
            )
        if "eonet.gsfc.nasa.gov" in url:
            return HttpResponse(
                ok=True,
                status_code=200,
                data={
                    "events": [
                        {
                            "id": "EONET_DEMO_1",
                            "title": "Foco de Incêndio Florestal - Bahia",
                            "categories": [{"id": "wildfires", "title": "Wildfires"}],
                            "sources": [{"url": "https://firms.modaps.eosdis.nasa.gov/"}],
                            "geometry": [{"date": "2026-12-07T14:00:00Z", "coordinates": [-41.3, -12.5]}],
                        }
                    ]
                },
            )
        if "awesomeapi.com.br" in url:
            if "USD-BRL" in url:
                return HttpResponse(ok=True, status_code=200, data={"USDBRL": {"bid": "5.75", "pctChange": "-0.42", "create_date": "2026-12-07 16:00"}})
            if "EUR-BRL" in url:
                return HttpResponse(ok=True, status_code=200, data={"EURBRL": {"bid": "6.12", "pctChange": "0.18", "create_date": "2026-12-07 16:00"}})
            return HttpResponse(ok=True, status_code=200, data={"BTCBRL": {"bid": "520000", "pctChange": "1.95", "create_date": "2026-12-07 16:00"}})
        if "query1.finance.yahoo.com" in url:
            return HttpResponse(
                ok=True,
                status_code=200,
                data={
                    "chart": {
                        "result": [
                            {
                                "meta": {
                                    "regularMarketPrice": 129500.0 if "BVSP" in url else 6025.5,
                                    "chartPreviousClose": 128000.0 if "BVSP" in url else 5990.0,
                                    "currency": "BRL" if ("BVSP" in url or ".SA" in url) else "USD",
                                }
                            }
                        ]
                    }
                },
            )
        if "wheretheiss.at" in url:
            return HttpResponse(
                ok=True,
                status_code=200,
                data={
                    "latitude": -14.2,
                    "longitude": -38.5,
                    "altitude": 421.3,
                    "velocity": 27580.4,
                    "visibility": "daylight",
                },
            )
        if "swpc.noaa.gov" in url:
            return HttpResponse(
                ok=True,
                status_code=200,
                data=[
                    ["time_tag", "Kp", "a_running", "station_count"],
                    ["2026-12-07 15:00:00", "2.67", "12", "8"],
                ],
            )
        return HttpResponse(ok=False, error="endpoint não mockado")

    def get_text(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        if "news.google.com" in url:
            xml = (
                "<rss><channel>"
                "<item><title>Avanço de IA local reduz custos de nuvem</title>"
                "<link>https://example.com/news1</link><pubDate>Mon, 07 Dec 2026 15:00:00 GMT</pubDate>"
                "<source>TechBR</source></item>"
                "</channel></rss>"
            )
            return HttpResponse(ok=True, status_code=200, text=xml)
        return HttpResponse(ok=False, error="não mockado")


class TestLocalFirstLLMAndRoutingFixes(unittest.TestCase):
    def test_complexity_classifier_and_eco_mode_quota_saving(self) -> None:
        self.assertEqual(classify_task_complexity([LLMMessage("user", "Qual a capital da Bahia?")]), "simple")
        self.assertEqual(
            classify_task_complexity([LLMMessage("user", "Analise detalhadamente a arquitetura Python deste módulo")]),
            "complex",
        )

        called_urls: list[str] = []

        def fake_transport(
            url: str,
            headers: dict[str, str],
            payload: dict[str, Any],
            timeout: int,
        ) -> tuple[int, dict[str, Any], dict[str, str]]:
            called_urls.append(url)
            if "11434" in url:
                return 200, {"model": "llama3.2", "choices": [{"message": {"content": "Resposta local econômica."}}]}, {}
            return 200, {"model": "openai/gpt-oss-120b", "choices": [{"message": {"content": "Resposta pesada da nuvem."}}]}, {}

        cfg = LLMConfig(
            provider_order=("groq",),
            groq_api_keys=("gsk_demo_key_1234",),
            local_first_mode="eco",
            local_ollama_base_url="http://127.0.0.1:11434/v1",
            local_ollama_model="llama3.2",
        )
        router = MultiProviderLLMRouter(cfg, transport=fake_transport, local_probe=lambda _u: True)

        # Tarefa simples em modo eco -> vai direto ao Ollama local e economiza cota da nuvem
        r_simple = router.chat([LLMMessage("user", "Me dê um bom dia curto")])
        self.assertTrue(r_simple.success)
        self.assertEqual(r_simple.provider, "ollama_local")
        self.assertEqual(router.status_report()["local_ollama"]["cloud_quota_saved"], 1)

        # Tarefa complexa em modo eco -> usa nuvem
        r_complex = router.chat([LLMMessage("user", "Faça uma análise detalhada de arquitetura e segurança em Python")])
        self.assertTrue(r_complex.success)
        self.assertEqual(r_complex.provider, "groq")
        self.assertEqual(len(called_urls), 2)

    def test_auto_mode_falls_back_to_local_when_cloud_exhausted(self) -> None:
        def fake_transport(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int):
            if "api.groq.com" in url:
                return 429, {"error": {"message": "rate limit"}}, {}
            return 200, {"model": "llama3.2", "choices": [{"message": {"content": "Fallback local ativo, Senhor."}}]}, {}

        cfg = LLMConfig(
            provider_order=("groq",),
            groq_api_keys=("gsk_demo_key_1234",),
            local_first_mode="auto",
        )
        router = MultiProviderLLMRouter(cfg, transport=fake_transport, local_probe=lambda _u: True)
        resp = router.chat([LLMMessage("user", "Explique detalhadamente a arquitetura de microsserviços")])
        self.assertTrue(resp.success)
        self.assertEqual(resp.provider, "ollama_local")
        self.assertIn("Fallback local", resp.content)

    def test_second_brain_stopwords_filtered_in_kb_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = MemoryManager(root / "mem.db")
            kb = KnowledgeBaseRepository(
                ExternalDriveManager(KnowledgeBaseConfig(external_drive_path=None, fallback_dir=root / "kb"))
            )
            kb.save_entry(
                topic="Engenharia",
                title="Kubernetes Observabilidade",
                summary="Métricas e logs estruturados em clusters.",
                content="Detalhes completos.",
            )
            msgs = build_second_brain_messages(
                system_prompt="Você é JARVIS.",
                user_message="Como posso melhorar hoje meu estudo de Kubernetes?",
                memory=mem,
                knowledge_base=kb,
            )
            self.assertIn("Kubernetes Observabilidade", msgs[0].content)

    def test_routing_collision_fixes(self) -> None:
        registry = SkillRegistry()
        register_builtin_skills(registry)
        router = IntentRouter(registry.list_skills())

        # BUG-01 corrigido: "neurociência" e "Europa" não devem acionar cotação do Euro
        m_neuro = router.route(parse_user_request("pesquisar neurociência"))
        self.assertIsNotNone(m_neuro)
        assert m_neuro is not None
        self.assertEqual(m_neuro.skill.name, "research_knowledge")

        m_europa = router.route(parse_user_request("o que é Europa?"))
        self.assertIsNotNone(m_europa)
        assert m_europa is not None
        self.assertEqual(m_europa.skill.name, "research_knowledge")

        # Cotação legítima do euro continua funcionando
        m_euro = router.route(parse_user_request("cotação do euro"))
        assert m_euro is not None
        self.assertEqual(m_euro.skill.name, "daily_context")

        # Frase conversacional iniciada com "iniciar" não tenta abrir app inexistente
        m_conv = router.route(parse_user_request("iniciar uma reflexão profunda sobre metas anuais"))
        assert m_conv is not None
        self.assertEqual(m_conv.skill.name, "brain_llm")

        # Novos comandos Olho de Deus, Saúde do PC e Modo Econômico
        for cmd, expected in (
            ("olho de deus", "gods_eye"),
            ("mercado financeiro", "gods_eye"),
            ("onde está a ISS?", "gods_eye"),
            ("diagnostico pc", "pc_control"),
            ("limpar temporarios", "pc_control"),
            ("modo economico", "brain_llm"),
        ):
            match = router.route(parse_user_request(cmd))
            assert match is not None
            self.assertEqual(match.skill.name, expected, msg=f"Falha no roteamento para: {cmd}")


class TestGodsEyePCSecurityAndSnapshots(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.proj_dir = self.root / "proj"
        self.temp_dir = self.root / "user_data" / "safe_temp"
        self.ext_dir = self.root / "sim_ext_hdd" / "JARVIS_KB"
        self.proj_dir.mkdir(parents=True)
        self.temp_dir.mkdir(parents=True)

        # Cria .env simulado dentro do diretório permitido para validar bloqueio de segurança
        (self.proj_dir / ".env").write_text("GROQ_API_KEYS=SEGREDO_TESTE\n", encoding="utf-8")
        (self.proj_dir / "normal.txt").write_text("Arquivo comum", encoding="utf-8")

        # Cria arquivos temporários antigos (>24h) e recentes (<1h)
        self.old_temp = self.temp_dir / "antigo.tmp"
        self.old_temp.write_text("x" * 2048, encoding="utf-8")
        old_ts = time.time() - (48 * 3600)
        os.utime(self.old_temp, (old_ts, old_ts))

        self.recent_temp = self.temp_dir / "recente.tmp"
        self.recent_temp.write_text("em uso", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_gods_eye_all_layers_and_watchlist(self) -> None:
        http = _FakeHttpClient()
        mem = MemoryManager(self.root / "mem.db")
        ge_cfg = GodsEyeConfig(focus_city="São Paulo", focus_region="SP", focus_country="Brasil")
        sensor = GodsEyeSensor(
            config=ge_cfg,
            http_client=http,  # type: ignore[arg-type]
            weather_sensor=WeatherSensor(http, default_city="São Paulo"),  # type: ignore[arg-type]
            finance_sensor=FinanceSensor(http),  # type: ignore[arg-type]
            web_research_sensor=WebResearchSensor(http),  # type: ignore[arg-type]
            memory=mem,
        )

        ok, msg = sensor.add_watchlist_symbol("BBAS3.SA", "Banco do Brasil")
        self.assertTrue(ok)
        self.assertIn("BBAS3.SA", msg)

        snap = sensor.collect_snapshot(force_refresh=True, runtime_status={"LLM": "groq"})
        self.assertEqual(snap["focus"]["city"], "São Paulo")
        self.assertIn("weather_events", snap["layers"])
        self.assertIn("market", snap["layers"])
        self.assertIn("news_intel", snap["layers"])
        self.assertIn("space_infra", snap["layers"])

        we = snap["layers"]["weather_events"]
        self.assertEqual(we["weather"]["temperature_c"], 28.4)
        self.assertEqual(len(we["earthquakes"]), 1)
        self.assertEqual(len(we["natural_events"]), 1)

        mk = snap["layers"]["market"]
        self.assertEqual(len(mk["currencies"]), 3)
        self.assertTrue(any(a["symbol"] == "BBAS3.SA" for a in mk["watchlist"]))

        si = snap["layers"]["space_infra"]
        self.assertEqual(si["iss"]["altitude_km"], 421.3)
        self.assertEqual(si["space_weather"]["kp_index"], 2.67)

        brief = sensor.format_briefing_text(snap)
        self.assertIn("OLHO DE DEUS", brief)
        self.assertIn("São Paulo", brief)
        self.assertIn("ISS ao vivo", brief)
        self.assertGreater(haversine_km(-3.11, -60.02, -23.55, -46.63), 1200)

    def test_security_blocks_env_read_and_dangerous_move_ext(self) -> None:
        pc_cfg = PCControlConfig(
            allowed_directories={"projeto": self.proj_dir},
            blocked_file_extensions=(".bat", ".ps1"),
            blocked_file_names=(".env", ".env.local"),
            protected_processes=("lsass.exe",),
            safe_temp_directories=(self.temp_dir,),
            temp_cleanup_min_age_hours=24,
        )
        policy = PermissionPolicy(pc_cfg)
        audit = AuditLogger(self.root / "logs")
        pc = WindowsPCController(pc_cfg, policy, audit, dry_run=False)

        # Leitura do .env deve ser bloqueada mesmo dentro de diretório permitido
        res_env = pc.read_text_preview("projeto/.env")
        self.assertFalse(res_env.success)
        self.assertIn("bloqueado", res_env.message.lower())

        # Mover .txt para .bat deve ser bloqueado
        res_move = pc.request_move_file("projeto/normal.txt", "projeto/malicioso.bat")
        self.assertFalse(res_move.success)

        # Auto-proteção de python.exe
        res_py = pc.request_terminate_process("python.exe")
        self.assertFalse(res_py.success)

    def test_safe_temp_cleanup_two_step_and_preserves_recent_files(self) -> None:
        pc_cfg = PCControlConfig(
            allowed_directories={"projeto": self.proj_dir},
            safe_temp_directories=(self.temp_dir,),
            temp_cleanup_min_age_hours=24,
        )
        policy = PermissionPolicy(pc_cfg)
        audit = AuditLogger(self.root / "logs")
        pc = WindowsPCController(pc_cfg, policy, audit, dry_run=False)

        req = pc.request_safe_temp_cleanup()
        self.assertTrue(req.success)
        self.assertTrue(req.requires_confirmation)
        self.assertIsNotNone(req.pending_confirmation)
        self.assertEqual(req.data["eligible_files"], 1)
        # Antes da confirmação nada foi removido
        self.assertTrue(self.old_temp.exists())
        self.assertTrue(self.recent_temp.exists())

        assert req.pending_confirmation is not None
        exec_res = req.pending_confirmation.execute_callback()
        self.assertTrue(exec_res.success)
        self.assertEqual(exec_res.data["removed_files"], 1)
        self.assertFalse(self.old_temp.exists())
        # Arquivo recente (<24h) preservado por segurança
        self.assertTrue(self.recent_temp.exists())

    def test_kb_sync_includes_snapshots_and_updates_pending_count(self) -> None:
        fb_dir = self.root / "kb_fb"
        cfg_off = KnowledgeBaseConfig(external_drive_path=None, fallback_dir=fb_dir)
        repo_off = KnowledgeBaseRepository(ExternalDriveManager(cfg_off))
        snap_path, st = repo_off.save_snapshot("olho_de_deus", {"focus": "São Paulo"})
        self.assertTrue(snap_path.exists())
        self.assertEqual(st.pending_sync_count, 1)

        cfg_on = KnowledgeBaseConfig(external_drive_path=self.ext_dir, fallback_dir=fb_dir)
        repo_on = KnowledgeBaseRepository(ExternalDriveManager(cfg_on))
        sync_res = repo_on.sync_fallback_to_external()
        self.assertTrue(sync_res["success"])
        self.assertEqual(sync_res["snapshots_synced"], 1)
        self.assertTrue((self.ext_dir / "snapshots" / snap_path.name).exists())

    def test_hud_gods_eye_endpoints_and_csrf_protection(self) -> None:
        cfg_path = self.root / "config.json"
        env_path = self.root / ".env"
        cfg_path.write_text(
            json.dumps(
                {
                    "assistant": {"name": "JARVIS", "user_title": "Senhor"},
                    "ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False},
                    "pc_control": {
                        "allowed_directories": {"projeto": str(self.proj_dir)},
                        "safe_temp_directories": [str(self.temp_dir)],
                    },
                    "gods_eye": {"focus_city": "São Paulo", "focus_region": "SP"},
                    "voice": {"mode": "text", "tts_engine": "none", "stt_engine": "none"},
                }
            ),
            encoding="utf-8",
        )
        env_path.write_text(f"LOCAL_DATA_DIR={self.root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")

        jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=self.root, dry_run_pc=True)
        # Injeta HTTP fake no Olho de Deus para teste 100% determinístico
        fake_http = _FakeHttpClient()
        jarvis.sensors["gods_eye"] = GodsEyeSensor(
            config=jarvis.config.gods_eye,
            http_client=fake_http,  # type: ignore[arg-type]
            weather_sensor=WeatherSensor(fake_http),  # type: ignore[arg-type]
            finance_sensor=FinanceSensor(fake_http),  # type: ignore[arg-type]
            web_research_sensor=WebResearchSensor(fake_http),  # type: ignore[arg-type]
            memory=jarvis.memory,
        )

        hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
        hud.start(open_browser=False, blocking=False)
        try:
            # 1) GET /api/gods-eye exige token de sessão e retorna as 4 camadas
            ge_req = Request(
                f"{hud.url}/api/gods-eye?refresh=1",
                headers={"X-Jarvis-Token": hud.session_token},
                method="GET",
            )
            with urlopen(ge_req, timeout=5) as r_ge:
                ge_data = json.loads(r_ge.read().decode("utf-8"))
                self.assertEqual(ge_data["focus"]["city"], "São Paulo")
                self.assertIn("weather_events", ge_data["layers"])

            # 2) POST /api/gods-eye/save grava nota no Segundo Cérebro
            save_req = Request(
                f"{hud.url}/api/gods-eye/save",
                data=json.dumps({"title": "Alerta Radar BA", "summary": "Teste de arquivamento"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                method="POST",
            )
            with urlopen(save_req, timeout=5) as r_save:
                save_data = json.loads(r_save.read().decode("utf-8"))
                self.assertTrue(save_data["ok"])
                self.assertTrue(Path(save_data["path"]).exists())

            # 3) Proteção CSRF: origem externa deve retornar HTTP 403
            evil_req = Request(
                f"{hud.url}/api/command",
                data=json.dumps({"text": "ajuda"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": "https://evil.example.com"},
                method="POST",
            )
            with self.assertRaises(HTTPError) as ctx:
                urlopen(evil_req, timeout=5)
            self.assertEqual(ctx.exception.code, 403)
            ctx.exception.close()
        finally:
            hud.stop()
            jarvis.shutdown()


if __name__ == "__main__":
    unittest.main()
