"""Testes unitários do Bloco 2 (v9.0): OpenMausBot, Bíblia v2, Poliglota 11 Langs, Olho de Deus Dallas/TX, Lab Cyber WSL e HUD v9.0."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen

from core.config import PCControlConfig
from core.logging_config import AuditLogger
from core.permissions import PermissionPolicy
from core.polyglot import PolyglotEvolutionEngine
from integrations.cyber_lab import CyberSecurityLabEngine, LabTargetGuard
from integrations.mausbot import MausBotConfig, MausBotFlowStep, OpenMausBotAdapter
from main import build_jarvis
from sensors.bible import BibleWisdomService
from sensors.gods_eye import GodsEyeSensor
from sensors.weather import WeatherReport
from ui.server import JarvisHUDServer


class _OfflineHttpStub:
    def get_json(self, _url: str, **_kw):
        return SimpleNamespace(ok=False, data=None, error="offline_test")

    def get_text(self, _url: str, **_kw):
        return SimpleNamespace(ok=False, text="", error="offline_test")


class TestV9Bloco2SuperModules(unittest.TestCase):
    # ------------------------------------------------------------------
    # 5. OpenMausBot Adapter (Approval Broker + Loopback Guard + Toggle)
    # ------------------------------------------------------------------
    def test_openmausbot_guard_toggle_and_two_step_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit = AuditLogger(root / "logs")
            perms = PermissionPolicy(PCControlConfig())
            mb = OpenMausBotAdapter(
                config=MausBotConfig(enabled=False, api_url="http://127.0.0.1:43110", require_confirmation=True),
                permissions=perms,
                audit_logger=audit,
                dry_run=True,
            )

            # Desligado por padrão em config.json
            res_off = mb.request_dispatch_task("organizar janelas")
            self.assertFalse(res_off.success)
            self.assertIn("desativada", res_off.message.lower())

            # Liga em runtime e exige confirmação em 2 etapas (Approval Broker)
            mb.set_enabled(True)
            res_req = mb.request_dispatch_task(
                goal="",
                steps=[MausBotFlowStep(action="click", x=100, y=200)],
            )
            self.assertTrue(res_req.success)
            self.assertTrue(res_req.requires_confirmation)
            self.assertIsNotNone(res_req.pending_confirmation)
            exec_res = res_req.pending_confirmation.execute_callback()
            self.assertTrue(exec_res.success)
            self.assertIn("dry-run", exec_res.message.lower())

            # Bloqueia qualquer URL externa não-loopback por Fortress Guard
            mb_ext = OpenMausBotAdapter(
                config=MausBotConfig(enabled=True, api_url="https://evil.example.com:443"),
                permissions=perms,
                audit_logger=audit,
                dry_run=True,
            )
            ok_lb, err_lb = mb_ext._validate_loopback_api_url()
            self.assertFalse(ok_lb)
            self.assertIn("loopback", err_lb.lower())

    # ------------------------------------------------------------------
    # 9. Módulo Teológico & Bíblico Avançado (Múltiplas Traduções + Cache + Estudos)
    # ------------------------------------------------------------------
    def test_bible_v2_multi_translation_theology_cross_refs_and_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp) / "bible_cache"
            bible = BibleWisdomService(
                http_client=_OfflineHttpStub(),  # type: ignore[arg-type]
                default_translation="nvi",
                fallback_cache_dir=cache_dir,
            )
            self.assertEqual(len(bible.list_canon_books()), 66)
            self.assertEqual(bible.default_translation, "nvi")

            # Mateus 12:10 em múltiplas traduções offline
            p_nvi = bible.lookup_passage("Mateus 12:10", translation="nvi")
            p_kjv = bible.lookup_passage("Mateus 12:10", translation="kjv")
            self.assertTrue(p_nvi.available)
            self.assertTrue(p_kjv.available)
            self.assertIn("sábado", p_nvi.text.lower())
            self.assertIn("sabbath", p_kjv.text.lower())

            # Comparação multi-tradução + referências cruzadas
            comp = bible.compare_translations("João 3:16", versions=("nvi", "ara", "ntlh", "kjv"))
            self.assertEqual(len(comp["comparisons"]), 4)
            self.assertGreaterEqual(len(comp["cross_references"]), 3)

            # Estudos teológicos estruturados (Bíblia, Jesus, Criação e contexto de livro)
            for topic in ("biblia", "jesus", "criacao", "Mateus"):
                study = bible.get_theology_study(topic)
                self.assertIsNotNone(study)
                assert study is not None
                self.assertTrue(study["overview"])

    # ------------------------------------------------------------------
    # 11. Motor Poliglota Expandido (11 linguagens, incluindo SQL Sandbox, Java e C#)
    # ------------------------------------------------------------------
    def test_polyglot_expanded_11_languages_and_sql_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit = AuditLogger(root / "logs")
            poly = PolyglotEvolutionEngine(
                base_dir=root,
                polyglot_dir=root / "modules" / "polyglot",
                data_dir=root / "data",
                audit_logger=audit,
                dry_run=False,
            )
            runtimes = poly.detect_runtimes(force=True)
            for lang in ("python", "node", "typescript", "sql", "powershell", "bash", "go", "rust", "c", "cpp", "java", "csharp"):
                self.assertIn(lang, runtimes)
            self.assertTrue(runtimes["sql"]["available"])

            ok, _msg, path = poly.create_module(
                name="demo_metrics",
                language="sql",
                code="CREATE TABLE m (k TEXT, v INT); INSERT INTO m VALUES ('dallas', 100); SELECT k, v FROM m;",
            )
            self.assertTrue(ok)
            self.assertIsNotNone(path)
            run_res = poly.run_module("demo_metrics")
            self.assertTrue(run_res.success)
            parsed = json.loads(run_res.stdout)
            self.assertEqual(parsed["results"][0]["rows"], [["dallas", 100]])

    # ------------------------------------------------------------------
    # 7. Olho de Deus v2 — 3 Pilares (Dallas/Texas + Brasil + Mundo)
    # ------------------------------------------------------------------
    def test_gods_eye_v2_dallas_brasil_world_pillars(self) -> None:
        from core.config import GodsEyeConfig

        fake_weather = SimpleNamespace(
            get_weather_by_coords=lambda **kw: (
                WeatherReport(
                    city=kw.get("city", "Dallas"),
                    region=kw.get("region", "TX"),
                    country=kw.get("country", "EUA"),
                    temperature_c=23.5,
                    feels_like_c=24.0,
                    humidity_pct=52,
                    wind_kmh=12.0,
                    condition="Céu limpo",
                    source="Mock",
                    observed_at="2026-12-20T14:00",
                    lat=kw.get("lat"),
                    lon=kw.get("lon"),
                ),
                None,
            ),
            get_weather=lambda city=None: (None, "mock"),
        )
        fake_finance = SimpleNamespace(
            get_market_overview=lambda **_kw: {
                "currencies": [{"pair": "USD-BRL", "bid": 5.80, "pct_change": 0.4, "available": True, "source": "Mock"}],
                "indices": [
                    {"symbol": "^BVSP", "label": "Ibovespa", "region": "BR", "price": 128000, "change_pct": 0.8, "currency": "BRL", "available": True},
                    {"symbol": "^GSPC", "label": "S&P 500", "region": "US", "price": 5950, "change_pct": 0.5, "currency": "USD", "available": True},
                ],
                "watchlist": [],
            }
        )
        fake_web = SimpleNamespace(
            fetch_headlines=lambda topic=None, limit=4: (
                [SimpleNamespace(title=f"Notícia {topic}", source="MockRSS", published_at="2026-12-20", link="https://example.com")],
                None,
            )
        )
        ge = GodsEyeSensor(
            config=GodsEyeConfig(default_layers=("weather_events", "market", "news_intel", "space_infra", "dallas_focus")),
            http_client=_OfflineHttpStub(),  # type: ignore[arg-type]
            weather_sensor=fake_weather,  # type: ignore[arg-type]
            finance_sensor=fake_finance,  # type: ignore[arg-type]
            web_research_sensor=fake_web,  # type: ignore[arg-type]
        )
        snap = ge.collect_snapshot(layers=("market", "dallas_focus"), force_refresh=True)
        self.assertIn("pillars", snap)
        dallas = snap["pillars"]["dallas_tx"]
        self.assertEqual(dallas["city"], "Dallas")
        self.assertEqual(dallas["state"], "Texas")
        self.assertGreaterEqual(len(dallas["immigration_official_portals"]), 3)
        self.assertGreaterEqual(len(dallas["job_portals"]), 2)
        self.assertEqual(dallas["cost_of_living"]["usd_brl_rate"], 5.80)
        self.assertGreater(dallas["cost_of_living"]["estimated_monthly_single_brl"], 10000)

    # ------------------------------------------------------------------
    # 10. Lab Cibersegurança WSL (Trava Estrita 127.0.0.1 + Blue Team + Red Team OWASP)
    # ------------------------------------------------------------------
    def test_cyber_lab_strict_localhost_guard_blue_and_red_educational(self) -> None:
        # Trava obrigatória bloqueia qualquer IP/domínio externo
        for forbidden in ("https://google.com", "http://8.8.8.8", "http://192.168.1.1:80", "scanme.nmap.org"):
            ok, msg = LabTargetGuard.validate_http_target(forbidden)
            self.assertFalse(ok, f"Deveria bloquear alvo externo: {forbidden}")
            self.assertIn("BLOQUEADO", msg)

        # Alvos locais autorizados são aceitos
        for local_ok in ("http://127.0.0.1:8765", "http://localhost:3000", "127.0.0.1:8080"):
            ok, normalized = LabTargetGuard.validate_http_target(local_ok)
            self.assertTrue(ok, f"Deveria permitir alvo local: {local_ok}")
            self.assertTrue(normalized.startswith("http"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sample_py = root / "sample.py"
            sample_py.write_text("def f(x):\n    return eval(x)\n", encoding="utf-8")
            audit = AuditLogger(root / "logs")
            lab = CyberSecurityLabEngine(base_dir=root, audit_logger=audit, dry_run=True)

            # Blue Team bloqueia tentativa de auditar alvo externo
            blocked_res = lab.audit_local_http_headers("https://example.com")
            self.assertFalse(blocked_res["ok"])
            self.assertTrue(blocked_res["blocked"])

            # Blue Team análise estática defensiva detecta eval()
            static_res = lab.audit_static_code_hygiene("sample.py")
            self.assertTrue(static_res["ok"])
            self.assertGreaterEqual(static_res["findings_count"], 1)

            # Red Team Educacional OWASP ensina conceito + defesa e bloqueia alvo externo
            red_ok = lab.get_red_team_lesson("injection")
            self.assertTrue(red_ok["ok"])
            self.assertEqual(red_ok["mode"], "educational_threat_modeling_only")
            self.assertIn("secure_pattern", red_ok["lesson"])

            red_blocked = lab.get_red_team_lesson("xss", target_url="https://google.com")
            self.assertFalse(red_blocked["ok"])
            self.assertTrue(red_blocked["blocked"])

    # ------------------------------------------------------------------
    # 6 & 8. HUD v9.0 End-to-End: HQ 5 Andares, Workspaces IA, Cyber Lab e Skills
    # ------------------------------------------------------------------
    def test_hud_v9_all_supermodule_endpoints_and_ui_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}}), encoding="utf-8")
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True)
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                # 1) HTML possui todas as novas abas e Elevador 5F
                with urlopen(f"{hud.url}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                for marker in (
                    "tab-workspaces",
                    "tab-cyber-lab",
                    "hq-elevator-bar",
                    "ge-dallas-weather",
                    "v9_panels.js",
                    "4F Cyber WSL",
                    "5F Biblioteca",
                ):
                    self.assertIn(marker, html)

                # 2) office_iso.js possui os 5 andares + heliponto + setFloor
                with urlopen(f"{hud.url}/static/js/office_iso.js", timeout=5) as r:
                    iso_js = r.read().decode("utf-8")
                self.assertIn("HQ_FLOORS", iso_js)
                self.assertIn("Laboratório de Cibersegurança", iso_js)
                self.assertIn("setFloor", iso_js)

                # 3) Endpoints REST v9.0 respondem corretamente
                for ep in ("/api/workspaces/status", "/api/cyber/status", "/api/mausbot/status", "/api/bible/status"):
                    with urlopen(f"{hud.url}{ep}", timeout=5) as r:
                        data = json.loads(r.read().decode("utf-8"))
                    self.assertIsInstance(data, dict)

                # 4) Endpoint POST /api/cyber/blue/headers bloqueia alvo externo com trava de segurança
                req_blk = Request(
                    f"{hud.url}/api/cyber/blue/headers",
                    data=json.dumps({"target": "https://example.com"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_blk, timeout=5) as r:
                    out_blk = json.loads(r.read().decode("utf-8"))
                self.assertFalse(out_blk["ok"])
                self.assertTrue(out_blk["blocked"])

                # 5) Skills v9.0 integradas no orquestrador (sem sequestro de "ler arquivo relatorio 2")
                r_bib = jarvis.handle_input("comparar versoes Mateus 12:10")
                self.assertTrue(r_bib.success)
                self.assertIn("NVI", r_bib.text)

                r_file = jarvis.handle_input("ler arquivo relatorio 2")
                self.assertNotEqual(r_file.skill_name, "spiritual_mentor")

                r_cyber = jarvis.handle_input("red team owasp ssrf")
                self.assertTrue(r_cyber.success)
                self.assertIn("SSRF", r_cyber.text)

                r_mb = jarvis.handle_input("status mausbot")
                self.assertTrue(r_mb.success)
                self.assertIn("OpenMausBot", r_mb.text)
            finally:
                hud.stop()
                jarvis.shutdown()


if __name__ == "__main__":
    unittest.main()
