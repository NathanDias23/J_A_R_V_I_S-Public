"""Testes da arquitetura de AudioGate anti-eco, LLM baixa latência/Gemini, OS nativo Windows e banco D:\\."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from core.config import KnowledgeBaseConfig, PCControlConfig, VoiceConfig
from core.llm import GeminiLLMClient, LLMMessage, ToolCall, wants_detailed_response
from core.logging_config import AuditLogger
from core.models import AssistantState
from core.permissions import PermissionPolicy
from core.polyglot import PolyglotEvolutionEngine
from core.router import normalize_text, parse_user_request
from core.tools import should_attach_tools
from integrations.windows.native_os import organize_directory_files, score_shortcut_match
from integrations.windows.pc_controller import WindowsPCController
from knowledge_base.storage import ExternalDriveManager
from main import build_jarvis
from memory.manager import MemoryManager
from ui.server import JarvisHUDServer
from voice.audio_gate import AudioGateController
from voice.clap_detector import DoubleClapDetector
from voice.hands_free import HandsFreeVoiceCoordinator, encode_pcm16_wav


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, delta: float) -> None:
        self.t += delta


def _make_clap_frame() -> list[float]:
    arr = [0.002] * 512
    for i in range(40, 56):
        arr[i] = 0.85 if i % 2 == 0 else -0.78
    return arr


class TestAudioGateLowLatencyNativeOSAndDriveD(unittest.TestCase):
    def test_audio_gate_blocks_clap_during_speech_and_post_speech_cooldown(self) -> None:
        clk = _FakeClock(100.0)
        gate = AudioGateController(post_speech_cooldown_ms=650, clock=clk)
        det = DoubleClapDetector(
            voice_config=VoiceConfig(double_clap_enabled=True, double_clap_sensitivity=0.7),
            audio_gate=gate,
        )

        # Calibra silêncio
        for _ in range(5):
            self.assertIsNone(det.process_frame([0.001] * 512, now=clk()))
            clk.advance(0.03)

        # Durante fala do JARVIS: qualquer áudio/palma é descartado
        sid = gate.begin_speaking(text="Pois não, Senhor. Todos os sistemas operacionais.", source="hud")
        self.assertTrue(gate.is_speaking())
        self.assertEqual(gate.is_mic_blocked(), (True, "speaking"))
        self.assertIsNone(det.process_frame(_make_clap_frame(), now=clk()))

        # Ao terminar fala: período de guarda pós-fala (650ms) continua bloqueando
        gate.end_speaking(session_id=sid, source="hud")
        self.assertFalse(gate.is_speaking())
        self.assertEqual(gate.is_mic_blocked(), (True, "post_speech_cooldown"))
        self.assertIsNone(det.process_frame(_make_clap_frame(), now=clk()))

        # Após 700ms de cooldown: microfone libera normalmente
        clk.advance(0.70)
        self.assertEqual(gate.is_mic_blocked(), (False, "open"))
        self.assertEqual(det.process_frame(_make_clap_frame(), now=clk()), "first_clap")

        # Filtro anti-eco descarta transcrição que repete fala recente do próprio JARVIS
        self.assertTrue(gate.is_probable_echo("Pois não, Senhor."))
        self.assertTrue(gate.is_probable_echo("Todos os sistemas operacionais"))
        self.assertFalse(gate.is_probable_echo("esvaziar lixeira agora"))

    def test_hands_free_drops_echo_transcript_and_enters_wake_detected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(json.dumps({"voice": {"mode": "text", "tts_engine": "none"}}), encoding="utf-8")
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True)
            try:
                states: list[str] = []
                transcripts: list[str] = []
                jarvis.event_bus.subscribe("state.changed", lambda e: states.append(e.payload["state"]))
                jarvis.event_bus.subscribe("voice.transcript", lambda e: transcripts.append(e.payload["text"]))

                # Simula fala recente do próprio JARVIS no AudioGate
                assert jarvis.audio_gate is not None
                sid = jarvis.audio_gate.begin_speaking(text="Pois não, Senhor. Às suas ordens.", source="local")
                jarvis.audio_gate.end_speaking(session_id=sid, cooldown_ms=0, source="local")

                wav = encode_pcm16_wav([0.0, 0.2, -0.2] * 300)
                jarvis.voice.transcribe_audio_bytes = lambda _b, **_kw: ("Pois não, Senhor.", "mock_stt")  # type: ignore[method-assign]

                hf = HandsFreeVoiceCoordinator(
                    orchestrator=jarvis,
                    has_hud_clients=lambda: False,
                    recorder_fn=lambda **_kw: (wav, {"speech_detected": True, "duration_s": 0.6}),
                    chime_fn=lambda _t: True,
                )
                self.assertTrue(hf.trigger_async(source="double_clap"))
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and hf.is_listening:
                    time.sleep(0.02)

                self.assertIn(AssistantState.WAKE_DETECTED.value, states)
                # Eco descartado: nenhuma transcrição fantasma injetada
                self.assertEqual(transcripts, [])
            finally:
                jarvis.shutdown()

    def test_hud_playback_endpoint_locks_and_releases_audio_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}, "voice": {"post_speech_cooldown_ms": 500}}), encoding="utf-8")
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True)
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                req_start = Request(
                    f"{hud.url}/api/voice/playback",
                    data=json.dumps({"event": "start", "session_id": "hud_1", "text": "Olá Senhor"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_start, timeout=5) as r1:
                    d1 = json.loads(r1.read().decode("utf-8"))
                    self.assertTrue(d1["ok"])
                    self.assertTrue(d1["audio_gate"]["mic_blocked"])
                    self.assertEqual(d1["audio_gate"]["block_reason"], "speaking")

                req_end = Request(
                    f"{hud.url}/api/voice/playback",
                    data=json.dumps({"event": "end", "session_id": "hud_1"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req_end, timeout=5) as r2:
                    d2 = json.loads(r2.read().decode("utf-8"))
                    self.assertTrue(d2["ok"])
                    self.assertFalse(d2["audio_gate"]["speaking"])
                    self.assertEqual(d2["audio_gate"]["block_reason"], "post_speech_cooldown")
            finally:
                hud.stop()
                jarvis.shutdown()

    def test_gemini_thought_signature_and_cross_provider_flatten_and_fast_gates(self) -> None:
        captured_payloads: list[dict] = []

        def fake_transport(_url, _headers, payload, _timeout):
            captured_payloads.append(payload)
            return (
                200,
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "functionCall": {"name": "get_weather", "args": {"city": "Salvador"}},
                                        "thoughtSignature": "sig_abc123",
                                    }
                                ]
                            }
                        }
                    ]
                },
                {},
            )

        client = GeminiLLMClient(api_keys=("AIzaTestKey1234567890",), model="gemini-3.5-flash-lite", transport=fake_transport)
        r1 = client.chat([LLMMessage(role="user", content="clima em Salvador")])
        self.assertTrue(r1.success)
        self.assertEqual(r1.tool_calls[0].thought_signature, "sig_abc123")

        # 1) Turno com thought_signature presente: preserva assinatura e agrupa 2 tool responses num único user turn
        msgs_signed = [
            LLMMessage(role="user", content="clima e dólar"),
            LLMMessage(
                role="assistant",
                content="",
                tool_calls=(
                    ToolCall(id="c1", name="get_weather", arguments={"city": "Salvador"}, thought_signature="sig_1"),
                    ToolCall(id="c2", name="get_market_data", arguments={}, thought_signature="sig_2"),
                ),
            ),
            LLMMessage(role="tool", name="get_weather", tool_call_id="c1", content='{"temp":28}'),
            LLMMessage(role="tool", name="get_market_data", tool_call_id="c2", content='{"usd":5.1}'),
        ]
        _sp, contents_signed = GeminiLLMClient._build_gemini_contents(msgs_signed)
        self.assertEqual(contents_signed[1]["parts"][0]["thoughtSignature"], "sig_1")
        self.assertEqual(contents_signed[2]["role"], "user")
        self.assertEqual(len(contents_signed[2]["parts"]), 2)
        self.assertIn("functionResponse", contents_signed[2]["parts"][0])

        # 2) Failover Groq -> Gemini sem thought_signature: achata em texto (evita HTTP 400 thought_signature!)
        msgs_unsigned = [
            LLMMessage(role="user", content="clima"),
            LLMMessage(role="assistant", content="", tool_calls=(ToolCall(id="g1", name="get_weather", arguments={}),)),
            LLMMessage(role="tool", name="get_weather", tool_call_id="g1", content='{"temp":29}'),
        ]
        _sp2, contents_flat = GeminiLLMClient._build_gemini_contents(msgs_unsigned)
        self.assertNotIn("functionCall", contents_flat[1]["parts"][0])
        self.assertIn("text", contents_flat[2]["parts"][0])

        # 3) Normalização PT-BR + Smart tool gate + Concise detector
        self.assertEqual(normalize_text("Sim."), "sim")
        self.assertEqual(normalize_text("Não."), "nao")
        self.assertEqual(parse_user_request("quem criou o jarvis?").cleaned_text, "quem criou o jarvis?")
        self.assertFalse(wants_detailed_response("Qual a capital da Bahia?"))
        self.assertTrue(wants_detailed_response("Faça uma análise completa e detalhada da arquitetura"))
        self.assertFalse(should_attach_tools("me conte uma piada curta"))
        self.assertTrue(should_attach_tools("esvazie a lixeira e abra o chrome"))

    def test_native_os_direct_vs_safe_mode_and_shortcut_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            desktop = root / "Desktop"
            desktop.mkdir()
            (desktop / "foto.png").write_bytes(b"png")
            (desktop / "relatorio.pdf").write_bytes(b"pdf")
            (desktop / "atalho.lnk").write_bytes(b"lnk")

            # Organizador inteligente mantém atalhos .lnk intactos e move arquivos por categoria
            ok, msg, data = organize_directory_files(desktop, keep_shortcuts=True, dry_run=False)
            self.assertTrue(ok, msg)
            self.assertEqual(data["moved"], 2)
            self.assertTrue((desktop / "Imagens" / "foto.png").exists())
            self.assertTrue((desktop / "Documentos" / "relatorio.pdf").exists())
            self.assertTrue((desktop / "atalho.lnk").exists())

            # Ranqueamento de atalhos: 'Google Chrome' vence 'Área de trabalho remota do Google Chrome'
            s_chrome = score_shortcut_match("google chrome", "chrome")
            s_remote = score_shortcut_match("area de trabalho remota do google chrome", "chrome")
            self.assertGreater(s_chrome, s_remote)

            # Modo direto vs modo seguro em WindowsPCController
            pc_cfg = PCControlConfig(
                allowed_directories={"desktop": desktop},
                protected_processes=("system", "lsass.exe"),
                confirmation_required_actions=("delete_file", "empty_recycle_bin", "restart_pc"),
                execution_mode="direct",
                full_filesystem_access=True,
                protected_system_paths=(Path(r"C:\Windows\System32"),),
            )
            policy = PermissionPolicy(pc_cfg)
            audit = AuditLogger(root / "logs")
            ctrl = WindowsPCController(pc_cfg, policy, audit, dry_run=True)

            # Proteção de processo system.exe mesmo com "system" na lista
            self.assertFalse(policy.check_process_termination("system.exe").allowed)
            # Proteção absoluta de System32 mesmo com full_filesystem_access=True
            self.assertFalse(policy.check_path_access(r"C:\Windows\System32\cmd.exe", action="delete_file").allowed)

            # Segurança Fase 3: mesmo em modo direto, ações destrutivas (lixeira/reiniciar) NUNCA pulam confirmação
            r_bin = ctrl.empty_recycle_bin()
            self.assertTrue(r_bin.success)
            self.assertTrue(r_bin.requires_confirmation)

            r_rst = ctrl.restart_computer(delay_seconds=5)
            self.assertTrue(r_rst.success)
            self.assertTrue(r_rst.requires_confirmation)

            # Alterna dinamicamente para modo seguro: mantém confirmação em 2 etapas
            ctrl.set_execution_mode("safe")
            r_bin_safe = ctrl.empty_recycle_bin()
            self.assertTrue(r_bin_safe.requires_confirmation)

            r_rst_safe = ctrl.restart_computer(delay_seconds=5)
            self.assertTrue(r_rst_safe.requires_confirmation)

    def test_memory_unified_on_external_drive_with_fallback_sync_and_polyglot_fs_indexer(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fb_dir = root / "data" / "knowledge_fallback"
            fb_mem = root / "data" / "jarvis_memory.db"
            ext_dir = root / "sim_drive_D" / "JARVIS_KB"

            # 1) Primeiro salva dados em fallback local (disco externo ainda não existe/configurado)
            local_mem = MemoryManager(database_path=fb_mem, short_term_limit=10)
            local_mem.record_turn("oi jarvis", "Olá, Senhor.", skill_name="greeting_help", channel="hud")
            local_mem.set_preference("estilo", "sucinto")
            local_mem.add_learning("Usar disco D para banco", category="decisao")

            # 2) Conecta disco externo simulado (como D:\JARVIS_KB): migra automaticamente e passa a gravar lá
            kb_cfg = KnowledgeBaseConfig(external_drive_path=ext_dir, fallback_dir=fb_dir)
            storage = ExternalDriveManager(kb_cfg)
            ext_mem = MemoryManager(
                database_path=fb_mem,
                short_term_limit=10,
                storage_manager=storage,
                database_filename="jarvis_memory.db",
            )
            self.assertTrue(ext_mem.using_external_drive)
            self.assertEqual(ext_mem.database_path, (ext_dir / "jarvis_memory.db").resolve())
            self.assertEqual(ext_mem.get_preference("estilo"), "sucinto")
            self.assertEqual(len(ext_mem.get_recent_turns(limit=5)), 1)
            self.assertEqual(len(ext_mem.list_learnings()), 1)

            # 3) Testa módulo poliglota fast_fs_indexer.mjs (Node.js)
            if shutil.which("node"):
                poly = PolyglotEvolutionEngine(
                    base_dir=Path.cwd(),
                    polyglot_dir=Path.cwd() / "modules" / "polyglot",
                    data_dir=root / "data",
                    audit_logger=AuditLogger(root / "logs"),
                    dry_run=False,
                )
                run_res = poly.run_module("fast_fs_indexer", args=[str(ext_dir)], timeout=10)
                self.assertTrue(run_res.success, run_res.stderr)
                parsed = json.loads(run_res.stdout)
                self.assertGreaterEqual(parsed["files"], 1)

    def test_startup_banner_works_and_does_not_crash_on_agent_factory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text("{}", encoding="utf-8")
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True)
            try:
                banner = jarvis.startup_banner()
                self.assertIn("Agentes:", banner)
                self.assertIn("JARVIS", banner)
            finally:
                jarvis.shutdown()


if __name__ == "__main__":
    unittest.main()
