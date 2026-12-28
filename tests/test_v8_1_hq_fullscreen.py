"""Testes v8.1: HQ Isométrico Realista em Tela Cheia, Quadro de Fluxos, Comms Dock + Duplex Guard e Maestri Bidirecional."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from core.config import load_config
from core.events import EventBus
from core.logging_config import AuditLogger
from integrations.agents.office import AgentOfficeHub
from integrations.maestri import MaestriBridge
from main import build_jarvis
from ui import JarvisHUDServer


def _write_isolated_env(tmp_dir: Path) -> Path:
    env_file = tmp_dir / ".env"
    env_file.write_text(
        "\n".join(
            [
                f"LOCAL_DATA_DIR={tmp_dir / 'data'}",
                f"EXTERNAL_DRIVE_PATH={tmp_dir / 'ext_kb'}",
                "MEMORY_USE_EXTERNAL_DRIVE=false",
                "VOICE_MODE=text",
                "VOICE_TTS_ENGINE=none",
                "VOICE_STT_ENGINE=none",
                "VOICE_POST_SPEECH_COOLDOWN_MS=650",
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
        ),
        encoding="utf-8",
    )
    return env_file


class V81HqFullscreenTests(unittest.TestCase):
    def test_01_office_flow_board_stages_links_latency_and_last_delivery(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            bus = EventBus()
            audit = AuditLogger(tmp_dir / "logs")
            office = AgentOfficeHub(event_bus=bus, audit_logger=audit, dry_run=True)
            office.register_agent_desk("pesquisador", "Pesquisa")
            office.register_agent_desk("engenheiro", "Código")
            office.register_agent_desk("qa_revisor", "QA")

            office.update_desk("pesquisador", state="queued", progress=10, goal="Estudar WebGL", detail="Na fila")
            office.update_desk("pesquisador", state="delegated", progress=25, detail="Briefing no Maestro")
            office.update_desk("pesquisador", state="running", progress=60, detail="Coletando fontes")
            office.update_desk("pesquisador", state="review", progress=85, detail="Revisão QA")
            office.update_desk("engenheiro", state="running", progress=45, goal="Refatorar HUD", detail="Editando canvas")

            board_mid = office.flow_board()
            stage_keys = [s["key"] for s in board_mid["stages"]]
            self.assertEqual(stage_keys, ["queued", "delegated", "running", "review", "delivered"])
            self.assertEqual(board_mid["active_count"], 2)
            self.assertTrue(any(lk["from"] == "pesquisador" and lk["to"] == "qa_revisor" for lk in board_mid["links"]))

            art = tmp_dir / "relatorio_v81.md"
            art.write_text("# Relatório HQ v8.1\nValidado com sucesso.\n", encoding="utf-8")
            rec = office.deliver_artifact(agent_name="pesquisador", title="Relatório v8.1", file_path=str(art), auto_open=True)
            self.assertFalse(rec.opened)  # dry-run nunca finge abertura

            board_end = office.flow_board()
            self.assertEqual(board_end["total_deliveries"], 1)
            self.assertIsNotNone(board_end["last_delivery"])
            self.assertEqual(board_end["last_delivery"]["delivery_id"], rec.delivery_id)
            delivered_lane = next(s for s in board_end["stages"] if s["key"] == "delivered")
            self.assertTrue(any(a["agent_name"] == "pesquisador" for a in delivered_lane["agents"]))

    def test_02_maestri_bidirectional_status_inbox_pull(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            env_file = _write_isolated_env(tmp_dir)
            cfg = load_config(env_path=env_file)
            bridge = MaestriBridge(cfg.integrations, project_dir=tmp_dir, dry_run=True)
            office = AgentOfficeHub(audit_logger=AuditLogger(tmp_dir / "logs"), dry_run=True)
            office.register_agent_desk("engenheiro", "Código")
            office.register_agent_desk("qa_revisor", "QA")

            inbox = tmp_dir / ".maestri" / "status_inbox.json"
            inbox.parent.mkdir(parents=True, exist_ok=True)
            inbox.write_text(
                json.dumps(
                    {
                        "updates": [
                            {"agent_name": "engenheiro", "state": "running", "progress": 72, "detail": "Refatorando HQ"},
                            {"agent_name": "qa_revisor", "state": "review", "progress": 88, "detail": "Auditando diff"},
                            {"agent_name": "invalido", "state": "hack_state", "progress": 99},
                        ]
                    }
                ),
                encoding="utf-8",
            )

            res1 = bridge.pull_status_inbox(office)
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["applied"], 2)
            self.assertFalse(inbox.exists())
            self.assertTrue(inbox.with_name("status_inbox.processed.json").exists())

            snap = office.snapshot()
            eng = next(d for d in snap["desks"] if d["agent_name"] == "engenheiro")
            self.assertEqual(eng["state"], "running")
            self.assertEqual(eng["progress"], 72)
            self.assertIn("[Maestri]", eng["detail"])

            # Reexecutar sem inbox pendente deve aplicar 0
            res2 = bridge.pull_status_inbox(office)
            self.assertEqual(res2["applied"], 0)

    def test_03_transcribe_strict_duplex_guard_blocks_during_speaking_and_cooldown(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            orch = build_jarvis(dry_run_pc=True, env_path=_write_isolated_env(tmp_dir))
            hud = JarvisHUDServer(orch, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                base = hud.url
                tok = hud.session_token

                # 1) Gate inicialmente livre
                g0 = json.loads(urlopen(f"{base}/api/voice/gate", timeout=5).read().decode("utf-8"))
                self.assertTrue(g0["ok"])
                self.assertFalse(g0["audio_gate"]["mic_blocked"])

                # 2) Inicia reprodução TTS -> AudioGate trava microfone
                req_start = Request(
                    f"{base}/api/voice/playback",
                    data=json.dumps({"event": "start", "session_id": "hq_test_tts", "text": "Pois não, Senhor."}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": tok},
                    method="POST",
                )
                urlopen(req_start, timeout=5).read()

                g1 = json.loads(urlopen(f"{base}/api/voice/gate", timeout=5).read().decode("utf-8"))
                self.assertTrue(g1["audio_gate"]["speaking"])
                self.assertTrue(g1["audio_gate"]["mic_blocked"])

                # 3) Comms Dock tenta transcrever com X-Respect-Gate: 1 durante SPEAKING -> BLOQUEADO!
                req_stt1 = Request(
                    f"{base}/api/voice/transcribe",
                    data=b"FAKE_WEBM_AUDIO_PAYLOAD" * 40,
                    headers={"X-Jarvis-Token": tok, "X-Audio-Filename": "hq_comms.webm", "X-Respect-Gate": "1"},
                    method="POST",
                )
                out1 = json.loads(urlopen(req_stt1, timeout=5).read().decode("utf-8"))
                self.assertFalse(out1["ok"])
                self.assertTrue(out1["blocked"])
                self.assertEqual(out1["block_reason"], "speaking")

                # 4) Encerra fala -> entra em cooldown pós-fala -> ainda BLOQUEADO!
                req_end = Request(
                    f"{base}/api/voice/playback",
                    data=json.dumps({"event": "end", "session_id": "hq_test_tts"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": tok},
                    method="POST",
                )
                urlopen(req_end, timeout=5).read()

                req_stt2 = Request(
                    f"{base}/api/voice/transcribe",
                    data=b"FAKE_WEBM_AUDIO_PAYLOAD" * 40,
                    headers={"X-Jarvis-Token": tok, "X-Audio-Filename": "hq_comms.webm", "X-Respect-Gate": "1"},
                    method="POST",
                )
                out2 = json.loads(urlopen(req_stt2, timeout=5).read().decode("utf-8"))
                self.assertFalse(out2["ok"])
                self.assertTrue(out2["blocked"])
                self.assertEqual(out2["block_reason"], "post_speech_cooldown")
            finally:
                hud.stop()
                orch.shutdown()

    def test_04_hud_v8_1_hq_fullscreen_dom_assets_flow_and_maestri_sync(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tmp_dir = Path(tmp)
            orch = build_jarvis(dry_run_pc=True, env_path=_write_isolated_env(tmp_dir))
            hud = JarvisHUDServer(orch, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                base = hud.url
                tok = hud.session_token
                html = urlopen(f"{base}/", timeout=5).read().decode("utf-8")

                for marker in (
                    "office-hq-shell",
                    "office-fullscreen-btn",
                    "office-quality-btn",
                    "office-maestri-sync-btn",
                    "hq-fs-topbar",
                    "hq-fs-exit-btn",
                    "hq-flow-overlay",
                    "hq-flow-stages",
                    "hq-flow-links",
                    "hq-flow-open-last",
                    "hq-comms-dock",
                    "hq-comms-target",
                    "hq-comms-feed",
                    "hq-comms-input",
                    "hq-comms-mic-btn",
                    "hq-comms-gate-badge",
                ):
                    self.assertIn(marker, html, f"Elemento v8.1 ausente no HTML: {marker}")

                iso_js = urlopen(f"{base}/static/js/office_iso.js", timeout=5).read().decode("utf-8")
                for sym in (
                    "createIsometricOffice",
                    "gridToScreen",
                    "buildStatic",
                    "drawCoffeeCounter",
                    "drawRouter",
                    "drawWallScreens",
                    "findPath",
                    "adaptQuality",
                    "IntersectionObserver",
                ):
                    self.assertIn(sym, iso_js, f"Símbolo ausente em office_iso.js: {sym}")

                voice_js = urlopen(f"{base}/static/js/voice_tts.js", timeout=5).read().decode("utf-8")
                self.assertIn("startGatedRecording", voice_js)
                self.assertIn("X-Respect-Gate", voice_js)

                office_js = urlopen(f"{base}/static/js/office.js", timeout=5).read().decode("utf-8")
                for sym in ("toggleFullscreen", "renderFlowBoard", "sendCommsMessage", "updateCommsGateBadge"):
                    self.assertIn(sym, office_js)

                # Endpoints REST v8.1
                flow = json.loads(urlopen(f"{base}/api/office/flow", timeout=5).read().decode("utf-8"))
                self.assertTrue(flow["ok"])
                self.assertEqual(len(flow["stages"]), 5)
                self.assertIn("audio_gate", flow)

                req_pull = Request(f"{base}/api/maestri/pull", headers={"X-Jarvis-Token": tok}, method="POST")
                pull_res = json.loads(urlopen(req_pull, timeout=5).read().decode("utf-8"))
                self.assertTrue(pull_res["ok"])
            finally:
                hud.stop()
                orch.shutdown()


if __name__ == "__main__":
    unittest.main()
