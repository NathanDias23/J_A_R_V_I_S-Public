"""Testes abrangentes da evolução v8.0 (Escritório Habbo Isométrico, Google Workspace, Projeto Guiado e Auto-Evolução Segura)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from core.config import load_config
from core.events import Event, EventBus
from core.logging_config import AuditLogger
from core.models import ChannelType
from core.self_evolution import SelfEvolutionEngine
from integrations.maestri import MaestriBridge
from main import build_jarvis
from skills.builtin.greeting_skill import build_proactive_briefing
from ui import JarvisHUDServer


def _write_isolated_env(tmp_dir: Path, extra_lines: list[str] | None = None) -> Path:
    lines = [
        f"LOCAL_DATA_DIR={tmp_dir / 'data'}",
        f"EXTERNAL_DRIVE_PATH={tmp_dir / 'ext_kb'}",
        "MEMORY_USE_EXTERNAL_DRIVE=false",
        "VOICE_MODE=text",
        "VOICE_TTS_ENGINE=none",
        "VOICE_STT_ENGINE=none",
        "DOUBLE_CLAP_ENABLED=false",
        "VOICE_WAKE_LISTENER_ENABLED=false",
        "GESTURE_3D_ENABLED=false",
        "GROQ_API_KEYS=",
        "GEMINI_API_KEYS=",
        "OPENROUTER_API_KEYS=",
        "CEREBRAS_API_KEYS=",
        "OLLAMA_ENABLED=false",
        "LLM_LOCAL_FIRST_MODE=off",
    ]
    if extra_lines:
        lines.extend(extra_lines)
    env_file = tmp_dir / ".env"
    env_file.write_text("\n".join(lines), encoding="utf-8")
    return env_file


class V8HabboEvolutionAndGoogleTests(unittest.TestCase):
    def test_01_google_workspace_autodetect_and_skill(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            env_file = _write_isolated_env(tmp_dir)
            creds_file = tmp_dir / "credentials.json"
            creds_file.write_text(
                json.dumps(
                    {
                        "installed": {
                            "client_id": "test-client.apps.googleusercontent.com",
                            "project_id": "test-project",
                            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                            "token_uri": "https://oauth2.googleapis.com/token",
                        }
                    }
                ),
                encoding="utf-8",
            )

            cfg = load_config(env_path=env_file)
            self.assertEqual(Path(cfg.integrations.google_credentials_path).resolve(), creds_file.resolve())
            self.assertTrue(cfg.integrations.google_token_path.endswith("google_token.json"))

            orch = build_jarvis(dry_run_pc=True, env_path=env_file)
            try:
                google = orch.sensors.get("google")
                self.assertIsNotNone(google)
                self.assertTrue(google.is_configured())
                self.assertFalse(google.has_active_token())

                resp = orch.handle_input("status google", channel=ChannelType.TERMINAL, user_id="t1")
                self.assertEqual(resp.skill_name, "google_workspace")
                self.assertIn("Drive", resp.text)
                self.assertIn("Calendar", resp.text)
                self.assertIn("Gmail", resp.text)
            finally:
                orch.shutdown()

    def test_02_guided_project_wizard_full_flow_and_cancel(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            env_file = _write_isolated_env(tmp_dir)
            orch = build_jarvis(dry_run_pc=True, env_path=env_file)
            try:
                r1 = orch.handle_input("JARVIS, quero criar um novo projeto", channel=ChannelType.HUD, user_id="u_wiz")
                self.assertEqual(r1.skill_name, "project_wizard")
                self.assertIn("1/3", r1.text)

                r2 = orch.handle_input("Portal SaaS Clientes", channel=ChannelType.HUD, user_id="u_wiz")
                self.assertEqual(r2.skill_name, "project_wizard")
                self.assertIn("2/3", r2.text)

                r3 = orch.handle_input("você decide", channel=ChannelType.HUD, user_id="u_wiz")
                self.assertEqual(r3.skill_name, "project_wizard")
                self.assertIn("3/3", r3.text)

                r4 = orch.handle_input("R$ 7.500,00", channel=ChannelType.HUD, user_id="u_wiz")
                self.assertEqual(r4.skill_name, "project_wizard")
                self.assertIn("Portal SaaS Clientes", r4.text)
                self.assertIn("7.500,00", r4.text)

                projects = orch.memory.list_projects(limit=10)
                self.assertTrue(any(p["name"] == "Portal SaaS Clientes" for p in projects))

                delivery = (r4.data or {}).get("delivery")
                self.assertIsInstance(delivery, dict)
                self.assertTrue(Path(delivery["file_path"]).exists())
                # Em dry-run nunca finge abertura externa bem-sucedida
                self.assertFalse(delivery["opened"])

                # Testa cancelamento limpo
                rc1 = orch.handle_input("criar novo projeto", channel=ChannelType.HUD, user_id="u_cancel")
                self.assertIn("1/3", rc1.text)
                rc2 = orch.handle_input("cancelar", channel=ChannelType.HUD, user_id="u_cancel")
                self.assertIn("cancelada", rc2.text.lower())
            finally:
                orch.shutdown()

    def test_03_self_evolution_security_snapshot_pass_rollback_and_auto_rollback(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            repo = Path(tmp)
            target = repo / "sample_mod.py"
            target.write_text("VALUE = 1\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
            (repo / "core").mkdir(parents=True, exist_ok=True)
            (repo / "core" / "security.py").write_text("# protected\n", encoding="utf-8")

            bus = EventBus()
            evo_events: list[Event] = []
            bus.subscribe("evolution.status", evo_events.append)
            audit = AuditLogger(repo / "data" / "audit.jsonl")
            engine = SelfEvolutionEngine(
                base_dir=repo,
                audit_logger=audit,
                event_bus=bus,
                data_dir=repo / "data",
                dry_run=True,
            )

            # 1) Bloqueios Fortress (.env, core/security.py, path traversal, código perigoso, sintaxe)
            self.assertFalse(engine.apply_patch_with_validation(".env", "HACK=1", "bad")["ok"])
            self.assertFalse(engine.apply_patch_with_validation("core/security.py", "x=1", "bad")["ok"])
            self.assertFalse(engine.apply_patch_with_validation("../escape.py", "x=1", "bad")["ok"])
            self.assertFalse(
                engine.apply_patch_with_validation("sample_mod.py", "import os\nos.system('rm -rf /')\n", "danger")["ok"]
            )
            self.assertFalse(engine.apply_patch_with_validation("sample_mod.py", "def broken(:\n", "syntax")["ok"])
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 1\n")

            # 2) Caminho PASS: cria snapshot, aplica, valida testes e depois rollback manual restaura!
            res_ok = engine.apply_patch_with_validation(
                "sample_mod.py",
                "VALUE = 2\n",
                reason="Atualiza constante para 2",
                test_command=[sys.executable, "-c", "import sample_mod; assert sample_mod.VALUE == 2"],
            )
            self.assertTrue(res_ok["ok"], res_ok.get("message"))
            self.assertFalse(res_ok["rolled_back"])
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 2\n")
            snaps = engine.list_snapshots()
            self.assertEqual(len(snaps), 1)
            self.assertEqual(snaps[0]["status"], "applied")

            rb_ok, rb_msg = engine.rollback_last()
            self.assertTrue(rb_ok, rb_msg)
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 1\n")

            # 3) Caminho FAIL: testes falham -> ROLLBACK AUTOMÁTICO restaura exatamente o arquivo original!
            res_fail = engine.apply_patch_with_validation(
                "sample_mod.py",
                "VALUE = 999\n",
                reason="Patch que quebra teste",
                test_command=[sys.executable, "-c", "import sample_mod; assert sample_mod.VALUE == 1"],
            )
            self.assertFalse(res_fail["ok"])
            self.assertTrue(res_fail["rolled_back"])
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 1\n")
            self.assertEqual(engine.list_snapshots()[0]["status"], "auto_rolled_back")
            self.assertTrue(any(e.payload.get("status") == "rolled_back" for e in evo_events))

    def test_04_maestri_mirror_and_external_ai_delegation(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            env_file = _write_isolated_env(tmp_dir)
            cfg = load_config(env_path=env_file)
            bridge = MaestriBridge(cfg.integrations, project_dir=tmp_dir, dry_run=True)

            mirror = bridge.mirror_office_state(
                {
                    "active_count": 2,
                    "total_deliveries": 4,
                    "desks": [{"name": "engenheiro", "state": "running", "progress": 60}],
                    "deliveries": [],
                }
            )
            self.assertIsNotNone(mirror)
            self.assertTrue(mirror.exists())
            parsed = json.loads(mirror.read_text(encoding="utf-8"))
            self.assertEqual(parsed["active_count"], 2)
            self.assertEqual(parsed["total_deliveries"], 4)

            d_agy = bridge.delegate_to_external_ai(
                target="antigravity",
                prompt="Refatorar camada de telemetria",
                module_hint="office",
                data_dir=tmp_dir / "data",
            )
            self.assertTrue(d_agy["ok"])
            self.assertFalse(d_agy["launched"])
            self.assertTrue(Path(d_agy["briefing_path"]).exists())

            d_claude = bridge.delegate_to_external_ai(
                target="claude",
                prompt="Escrever testes de carga",
                module_hint="llm",
                data_dir=tmp_dir / "data",
            )
            self.assertTrue(d_claude["ok"])
            self.assertTrue(Path(d_claude["briefing_path"]).exists())

    def test_05_proactive_briefing_and_evolution_commands(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            env_file = _write_isolated_env(tmp_dir)
            orch = build_jarvis(dry_run_pc=True, env_path=env_file)
            try:
                orch.memory.add_reminder("Fechar parceria comercial", due_label="hoje 17:00")
                orch.memory.upsert_project("Projeto Alpha", client="Alpha", status="ativo", revenue_brl=4200.0)

                briefing = build_proactive_briefing(orch._context, include_private_details=True)
                self.assertIn("quick_actions", briefing)
                self.assertIn("Lembretes (1)", briefing["spoken_summary"])
                self.assertIn("Fechar parceria comercial", briefing["spoken_summary"])
                self.assertIn("4200.00", briefing["spoken_summary"])
                self.assertIn("Spotify", briefing["spoken_summary"])

                r_evo = orch.handle_input(
                    "jarvis evoluir otimizar telemetria local",
                    channel=ChannelType.TERMINAL,
                    user_id="t_evo",
                )
                self.assertEqual(r_evo.skill_name, "polyglot_evolution")
                self.assertIn("auto-evolução", r_evo.text.lower())

                r_agy = orch.handle_input(
                    "jarvis abrir antigravity para melhorar office",
                    channel=ChannelType.TERMINAL,
                    user_id="t_evo",
                )
                self.assertEqual(r_agy.skill_name, "polyglot_evolution")
                self.assertEqual((r_agy.data or {}).get("module"), "ui/static/js/office_iso.js")
                self.assertIn("office_iso", r_agy.text)
            finally:
                orch.shutdown()

    def test_06_hud_v8_habbo_office_assets_and_api_e2e(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            env_file = _write_isolated_env(tmp_dir)
            orch = build_jarvis(dry_run_pc=True, env_path=env_file)
            hud = JarvisHUDServer(orch, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                url = hud.url
                token = hud.session_token
                html = urlopen(url, timeout=5).read().decode("utf-8")

                # Elementos do Escritório Isométrico Habbo + Drawer Interativo
                for marker in (
                    "agents-iso-canvas",
                    "office-mode-iso",
                    "office-mode-radial",
                    "agent-drawer-modal",
                    "agent-drawer-antigravity",
                    "agent-drawer-claude",
                    "/static/js/office_iso.js",
                ):
                    self.assertIn(marker, html, f"Marcador ausente no HTML: {marker}")

                iso_js = urlopen(f"{url}/static/js/office_iso.js", timeout=5).read().decode("utf-8")
                self.assertIn("createIsometricOffice", iso_js)
                self.assertIn("gridToScreen", iso_js)

                # GET /api/google/status e /api/evolution/snapshots
                g_st = json.loads(urlopen(f"{url}/api/google/status", timeout=5).read().decode("utf-8"))
                self.assertTrue(g_st["ok"])
                self.assertEqual(len(g_st["apis"]), 3)

                snaps_st = json.loads(urlopen(f"{url}/api/evolution/snapshots", timeout=5).read().decode("utf-8"))
                self.assertTrue(snaps_st["ok"])
                self.assertIsInstance(snaps_st["snapshots"], list)

                def _post_json(path: str, payload: dict) -> dict:
                    req = Request(
                        f"{url}{path}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Jarvis-Token": token},
                        method="POST",
                    )
                    return json.loads(urlopen(req, timeout=8).read().decode("utf-8"))

                d_res = _post_json(
                    "/api/maestri/delegate",
                    {"target": "antigravity", "prompt": "Revisar HUD isométrico", "module_hint": "office"},
                )
                self.assertTrue(d_res["ok"])
                self.assertTrue(Path(d_res["briefing_path"]).exists())

                e_res = _post_json(
                    "/api/evolution/plan",
                    {"goal": "melhorar painel isométrico", "auto_open": False},
                )
                self.assertTrue(e_res["ok"])
                self.assertTrue(Path(e_res["file_path"]).exists())

                a_res = _post_json(
                    "/api/evolution/antigravity",
                    {"module": "office", "hint": "adicionar novos móveis futuristas"},
                )
                self.assertTrue(a_res["ok"])
                self.assertIn("office_iso.js", a_res["module"])
            finally:
                hud.stop()
                orch.shutdown()


if __name__ == "__main__":
    unittest.main()
