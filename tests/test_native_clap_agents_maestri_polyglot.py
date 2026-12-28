"""Testes automatizados para Duas Palmas, Background Queue, Agentes, Maestri, Poliglota, Conectores, Doctor e HUD v5.0."""

from __future__ import annotations

import json
import math
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from core.background import BackgroundTaskManager
from core.config import IntegrationsConfig, VoiceConfig
from core.events import EventBus
from core.logging_config import AuditLogger
from core.polyglot import PolyglotEvolutionEngine
from integrations.agents.factory import AgentFactory
from integrations.maestri.bridge import MaestriBridge
from integrations.messaging import EmailConnector, WhatsAppConnector
from main import build_jarvis
from ui.server import JarvisHUDServer
from voice.clap_detector import DoubleClapDetector
from voice.hands_free import HandsFreeVoiceCoordinator, encode_pcm16_wav


def _make_silence(n: int = 512) -> list[float]:
    return [0.002 * math.sin(i * 0.1) for i in range(n)]


def _make_clap(n: int = 512, amp: float = 0.72) -> list[float]:
    """Gera um transiente curto de alta frequência típico de uma palma seca."""
    frame = [0.002 for _ in range(n)]
    for i in range(20, 68):
        decay = math.exp(-(i - 20) / 14.0)
        sign = 1.0 if i % 2 == 0 else -1.0
        frame[i] = amp * decay * sign
    return frame


class TestNativeClapAgentsMaestriPolyglot(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.docs_dir = self.root / "docs"
        self.docs_dir.mkdir()
        (self.root / "modules" / "polyglot").mkdir(parents=True, exist_ok=True)
        # Copia o módulo fast_sys_probe.mjs real para testar execução poliglota no diretório isolado
        real_probe = Path(__file__).resolve().parent.parent / "modules" / "polyglot" / "fast_sys_probe.mjs"
        if real_probe.exists():
            (self.root / "modules" / "polyglot" / "fast_sys_probe.mjs").write_text(
                real_probe.read_text(encoding="utf-8"),
                encoding="utf-8",
            )

        self.cfg_path = self.root / "config.json"
        self.env_path = self.root / ".env"

        config_payload = {
            "assistant": {
                "name": "JARVIS",
                "user_title": "Senhor",
                "wake_word": "jarvis",
                "require_wake_word_in_terminal": False,
            },
            "llm": {"provider": "groq", "model": "llama-3.3-70b-versatile", "groq_api_keys": [], "local_first_mode": "off"},
            "ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False},
            "pc_control": {
                "apps": {"bloco de notas": {"command": "notepad.exe", "args": [], "aliases": ["notepad"]}},
                "app_search_paths": [],
                "allowed_directories": {"docs": str(self.docs_dir)},
                "blocked_file_extensions": [".bat"],
                "protected_processes": ["lsass.exe"],
                "confirmation_required_actions": ["delete_file"],
                "approved_routines": {},
            },
            "knowledge_base": {"fallback_subdir": "kb_fallback", "obsidian_compatible": True},
            "memory": {"short_term_limit": 10, "database_filename": "mem.db"},
            "sensors": {"default_city": "São Paulo", "http_timeout_seconds": 2},
            "voice": {
                "mode": "text",
                "tts_engine": "none",
                "stt_engine": "none",
                "double_clap": {
                    "enabled": True,
                    "sensitivity": 0.7,
                    "min_gap_ms": 180,
                    "max_gap_ms": 900,
                    "cooldown_seconds": 1.5,
                },
            },
            "daemon": {"proactive_briefing_on_greeting": True},
        }
        self.cfg_path.write_text(json.dumps(config_payload), encoding="utf-8")
        self.env_path.write_text(
            f"LOCAL_DATA_DIR={self.root / 'data'}\nEXTERNAL_DRIVE_PATH=\n",
            encoding="utf-8",
        )
        self.jarvis = build_jarvis(
            config_path=self.cfg_path,
            env_path=self.env_path,
            base_dir=self.root,
            dry_run_pc=True,
        )

    def tearDown(self) -> None:
        self.jarvis.shutdown()
        self._tmp.cleanup()

    def test_double_clap_detector_timing_echo_and_cooldown(self) -> None:
        bus = EventBus()
        events: list[str] = []
        bus.subscribe("clap.first", lambda e: events.append(e.name))
        bus.subscribe("clap.double_detected", lambda e: events.append(e.name))
        fired = []

        det = DoubleClapDetector(
            voice_config=VoiceConfig(
                double_clap_enabled=True,
                double_clap_sensitivity=0.7,
                double_clap_min_gap_ms=180,
                double_clap_max_gap_ms=850,
                double_clap_cooldown_seconds=1.5,
            ),
            event_bus=bus,
            on_double_clap=lambda: fired.append(True),
        )

        # Calibra piso de ruído com silêncio
        for i in range(5):
            self.assertIsNone(det.process_frame(_make_silence(), now=1.0 + i * 0.03))

        # 1ª palma em t=2.0
        self.assertEqual(det.process_frame(_make_clap(), now=2.00), "first_clap")
        # Eco muito próximo (<95ms) deve ser ignorado pelo debounce
        self.assertIsNone(det.process_frame(_make_clap(), now=2.04))
        # 2ª palma válida 320ms depois -> double_clap!
        self.assertEqual(det.process_frame(_make_clap(), now=2.32), "double_clap")
        # Durante cooldown (t=2.8) ignora
        self.assertIsNone(det.process_frame(_make_clap(), now=2.80))

        # Depois do cooldown: 1ª palma e intervalo maior que max_gap_ms (1.2s) reinicia como 1ª palma
        self.assertEqual(det.process_frame(_make_clap(), now=5.00), "first_clap")
        self.assertEqual(det.process_frame(_make_clap(), now=6.30), "first_clap")

        time.sleep(0.05)
        self.assertIn("clap.first", events)
        self.assertIn("clap.double_detected", events)
        self.assertTrue(len(fired) >= 1)

        ok, msg = det.set_sensitivity(85)
        self.assertTrue(ok)
        self.assertEqual(det.sensitivity, 0.85)
        self.assertIn("85%", msg)

    def test_background_task_manager_async_events(self) -> None:
        bus = EventBus()
        seen: list[str] = []
        bus.subscribe("task.started", lambda e: seen.append(e.name))
        bus.subscribe("task.completed", lambda e: seen.append(e.name))

        bg = BackgroundTaskManager(event_bus=bus, max_workers=2)
        try:
            rec = bg.submit("Teste Async", lambda: "Resultado OK", category="test")
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                tasks = bg.list_tasks(limit=5)
                if tasks and tasks[0]["status"] == "done":
                    break
                time.sleep(0.03)
            tasks = bg.list_tasks(limit=5)
            self.assertEqual(tasks[0]["task_id"], rec.task_id)
            self.assertEqual(tasks[0]["status"], "done")
            self.assertEqual(tasks[0]["summary"], "Resultado OK")
            self.assertIn("task.completed", seen)
        finally:
            bg.shutdown()

    def test_agent_factory_create_persist_dispatch_and_remove(self) -> None:
        storage = self.root / "data" / "agents_test.json"
        factory = AgentFactory(storage)
        names = [a["name"] for a in factory.list_detailed()]
        self.assertIn("pesquisador", names)
        self.assertIn("engenheiro", names)
        self.assertIn("organizador", names)

        ok, _msg, bp = factory.create_agent("analista_teste", "Análise de métricas", "Seja objetivo", "typescript")
        self.assertTrue(ok)
        self.assertIsNotNone(bp)
        self.assertTrue(storage.exists())

        # Recarrega do disco para validar persistência
        factory2 = AgentFactory(storage)
        self.assertIsNotNone(factory2.get("analista_teste"))

        # Built-in não pode ser removido
        ok_rm_builtin, _ = factory2.remove_agent("engenheiro")
        self.assertFalse(ok_rm_builtin)

        # Customizado pode ser removido
        ok_rm, _ = factory2.remove_agent("analista_teste")
        self.assertTrue(ok_rm)

        # Despacho real via skill para o agente 'organizador' (diagnóstico sem precisar LLM)
        resp = self.jarvis.handle_input("JARVIS, despachar agente organizador verificar saude do pc")
        self.assertTrue(resp.success)
        self.assertIn("CPU", resp.text)

    def test_maestri_bridge_sync_roles_export(self) -> None:
        bridge = MaestriBridge(IntegrationsConfig(), project_dir=self.root, dry_run=True)
        bps = self.jarvis.sub_agents.list_detailed()
        res = bridge.sync_agents_to_maestri_roles(bps)
        self.assertGreaterEqual(res["count"], 5)
        self.assertTrue((self.root / ".maestri" / "roles" / "jarvis-engenheiro" / "ROLE.md").exists())

        resp = self.jarvis.handle_input("JARVIS, sincronizar papeis maestri")
        self.assertTrue(resp.success)
        self.assertIn("papel", resp.text.lower())

    def test_polyglot_node_execution_and_safe_evolution_rollback(self) -> None:
        audit = AuditLogger(self.root / "data" / "logs")
        engine = PolyglotEvolutionEngine(
            base_dir=self.root,
            polyglot_dir=self.root / "modules" / "polyglot",
            data_dir=self.root / "data",
            audit_logger=audit,
            dry_run=False,
        )
        runtimes = engine.detect_runtimes()
        self.assertTrue(runtimes["python"]["available"])

        # Executa módulo Python criado dinamicamente
        ok, _msg, _path = engine.create_module("calc_pi", "python", "print('POLYGLOT_PY_OK=42')")
        self.assertTrue(ok)
        run_py = engine.run_module("calc_pi")
        self.assertTrue(run_py.success)
        self.assertIn("POLYGLOT_PY_OK=42", run_py.stdout)

        # Se Node.js estiver disponível na máquina, testa fast_sys_probe.mjs real!
        if runtimes["node"]["available"] and (self.root / "modules" / "polyglot" / "fast_sys_probe.mjs").exists():
            run_js = engine.run_module("fast_sys_probe")
            self.assertTrue(run_js.success, msg=run_js.stderr)
            parsed = json.loads(run_js.stdout)
            self.assertIn("runtime", parsed)
            self.assertIn("cpus", parsed)
            self.assertIn("ram_used_pct", parsed)

        # Auto-evolução segura: bloqueia .env, valida sintaxe Python, exige confirmação, grava backup e permite rollback
        blocked = engine.propose_safe_evolution(".env", "SECRET=1", "teste proibido")
        self.assertFalse(blocked.success)

        bad_syntax = engine.propose_safe_evolution("demo_mod.py", "def broken(:\n pass", "sintaxe ruim")
        self.assertFalse(bad_syntax.success)

        demo_file = self.root / "demo_mod.py"
        demo_file.write_text("VALUE = 1\n", encoding="utf-8")

        proposal = engine.propose_safe_evolution("demo_mod.py", "VALUE = 2\n", "upgrade seguro")
        self.assertTrue(proposal.requires_confirmation)
        self.assertIsNotNone(proposal.pending_confirmation)
        assert proposal.pending_confirmation is not None
        applied = proposal.pending_confirmation.execute_callback()
        self.assertTrue(applied.success)
        self.assertEqual(demo_file.read_text(encoding="utf-8"), "VALUE = 2\n")

        ok_rb, rb_msg = engine.rollback_last_evolution()
        self.assertTrue(ok_rb, msg=rb_msg)
        self.assertEqual(demo_file.read_text(encoding="utf-8"), "VALUE = 1\n")

    def test_connectors_two_step_confirmation_and_take_control_mode(self) -> None:
        audit = AuditLogger(self.root / "data" / "logs")
        cfg = IntegrationsConfig(
            email_smtp_host="smtp.example.com",
            email_address="jarvis@example.com",
            email_password="app-password",
        )
        em = EmailConnector(cfg, audit, dry_run=True)
        res_em = em.request_send_email("destino@example.com", "Relatório", "Tudo operacional.")
        self.assertTrue(res_em.requires_confirmation)
        assert res_em.pending_confirmation is not None
        sent = res_em.pending_confirmation.execute_callback()
        self.assertTrue(sent.success)

        wa = WhatsAppConnector(IntegrationsConfig(), audit, dry_run=True)
        res_wa = wa.request_send_message("5575999999999", "Olá do JARVIS")
        self.assertTrue(res_wa.requires_confirmation)
        assert res_wa.pending_confirmation is not None
        sent_wa = res_wa.pending_confirmation.execute_callback()
        self.assertTrue(sent_wa.success)

        # Modo Assumir Controle exige confirmação em 2 etapas
        r_tc = self.jarvis.handle_input("JARVIS, assumir controle do pc")
        self.assertTrue(r_tc.requires_confirmation)
        self.assertFalse(self.jarvis.pc_controller.take_control_active)

        r_yes = self.jarvis.handle_input("sim")
        self.assertTrue(r_yes.success)
        self.assertTrue(self.jarvis.pc_controller.take_control_active)

        r_off = self.jarvis.handle_input("JARVIS, liberar controle")
        self.assertTrue(r_off.success)
        self.assertFalse(self.jarvis.pc_controller.take_control_active)

    def test_doctor_and_hud_v5_new_endpoints(self) -> None:
        # Doctor via comando
        doc_cmd = self.jarvis.handle_input("JARVIS, jarvis doctor")
        self.assertTrue(doc_cmd.success)
        self.assertIn("JARVIS DOCTOR", doc_cmd.text)

        # HUD v5 endpoints
        hud = JarvisHUDServer(self.jarvis, host="127.0.0.1", port=0)
        hud.start(open_browser=False, blocking=False)
        try:
            with urlopen(f"{hud.url}/api/status", timeout=5) as r_st:
                st = json.loads(r_st.read().decode("utf-8"))
                self.assertIn("clap", st)
                self.assertIn("agents", st)
                self.assertIn("maestri", st)
                self.assertIn("polyglot", st)
                self.assertIn("tasks", st)

            with urlopen(f"{hud.url}/api/doctor", timeout=8) as r_doc:
                doc_data = json.loads(r_doc.read().decode("utf-8"))
                self.assertIn("checks", doc_data)
                self.assertGreaterEqual(len(doc_data["checks"]), 8)

            req_create = Request(
                f"{hud.url}/api/agents/create",
                data=json.dumps({"name": "hud_agent", "specialty": "Teste HUD v5"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                method="POST",
            )
            with urlopen(req_create, timeout=5) as r_ag:
                ag_data = json.loads(r_ag.read().decode("utf-8"))
                self.assertTrue(ag_data["ok"])
                self.assertEqual(ag_data["agent"]["name"], "hud_agent")

            # Verifica que /api/status em cache responde ultrarrápido (<250ms) e HTML está em PT-BR + inclui core3d.js
            t0 = time.perf_counter()
            with urlopen(f"{hud.url}/api/status", timeout=5) as r_fast:
                json.loads(r_fast.read().decode("utf-8"))
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertLess(elapsed_ms, 250.0)

            with urlopen(f"{hud.url}/", timeout=5) as r_html:
                html = r_html.read().decode("utf-8")
                self.assertIn("core3d.js", html)
                self.assertIn("GESTÃO DIÁRIA", html)
                self.assertIn("TELEMETRIA GLOBAL", html)
                self.assertNotIn("LIFE &amp; DAILY MANAGEMENT", html)
        finally:
            hud.stop()

    def test_hands_free_voice_cycle_records_transcribes_and_executes(self) -> None:
        wav = encode_pcm16_wav([0.0, 0.25, -0.25, 0.1] * 400, sample_rate=16000)
        self.assertTrue(wav.startswith(b"RIFF"))

        transcripts: list[str] = []
        hf_responses: list[dict] = []
        self.jarvis.event_bus.subscribe("voice.transcript", lambda e: transcripts.append(e.payload["text"]))
        self.jarvis.event_bus.subscribe("hands_free.response", lambda e: hf_responses.append(e.payload))

        # Mocka STT e gravador VAD para validar o pipeline hands-free ponta a ponta sem microfone físico
        orig_transcribe = self.jarvis.voice.transcribe_audio_bytes
        self.jarvis.voice.transcribe_audio_bytes = lambda _b, filename="hands_free.wav": ("JARVIS, listar agentes", "mock_stt")
        try:
            hf = HandsFreeVoiceCoordinator(
                orchestrator=self.jarvis,
                has_hud_clients=lambda: True,
                recorder_fn=lambda **_kw: (wav, {"speech_detected": True, "duration_s": 0.9}),
                chime_fn=lambda _t: True,
            )
            started = hf.trigger_async(source="double_clap")
            self.assertTrue(started)

            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not hf_responses:
                time.sleep(0.03)

            self.assertEqual(transcripts, ["JARVIS, listar agentes"])
            self.assertEqual(len(hf_responses), 1)
            self.assertIn("pesquisador", hf_responses[0]["text"].lower())
        finally:
            self.jarvis.voice.transcribe_audio_bytes = orig_transcribe


if __name__ == "__main__":
    unittest.main()
