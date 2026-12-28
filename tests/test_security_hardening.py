"""Testes de abuso e blindagem da Fase 3 (HTTP Fortress, Canais Remotos, Confirmação 2 Etapas e PII)."""

from __future__ import annotations

import http.client
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import main as jarvis_main
from core.bootstrap import build_jarvis
from core.config import LLMConfig, PCControlConfig
from core.llm import (
    AnthropicLLMClient,
    GeminiLLMClient,
    MultiProviderLLMRouter,
    OpenAICompatibleLLMClient,
)
from core.llm_types import LLMMessage, LLMResponse, ToolCall
from core.logging_config import AuditLogger, setup_logging, shutdown_logging
from core.models import ChannelType
from core.multi_ai import MultiAIOrchestrator
from core.permissions import PermissionPolicy
from core.security import HUDRequestSecurityGuard
from core.tools import JarvisToolExecutor
from integrations.openjarvis.telemetry import OpenJarvisTraceStore, TraceRecord
from integrations.openultron.pilot import UltronPilotEngine
from integrations.windows.pc_controller import WindowsPCController
from ui.server import JarvisHUDServer

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _raw_http_get(
    port: int,
    path: str,
    *,
    host_header: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        headers: dict[str, str] = {}
        if host_header is not None:
            headers["Host"] = host_header
        if extra_headers:
            headers.update(extra_headers)
        conn.putrequest("GET", path, skip_host=(host_header is not None))
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read(2048) if path != "/api/events" or resp.status != 200 else resp.fp.readline() + resp.fp.readline()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


class TestPhase3SecurityHardening(unittest.TestCase):
    def test_http_host_origin_and_token_block_abuse_on_sensitive_gets_and_sse(self) -> None:
        # 1) Guarda de Host aceita SOMENTE 127.0.0.1 ou localhost na porta exata (ignora bind_host não-loopback)
        guard = HUDRequestSecurityGuard(bind_host="192.168.1.50")
        self.assertTrue(guard.validate_host_header("127.0.0.1:8765", 8765))
        self.assertTrue(guard.validate_host_header("localhost:8765", 8765))
        self.assertFalse(guard.validate_host_header("192.168.1.50:8765", 8765))
        self.assertFalse(guard.validate_host_header("evil.com:8765", 8765))
        self.assertFalse(guard.validate_host_header("127.0.0.1:9999", 8765))
        self.assertFalse(guard.validate_host_header("localhost", 8765))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}}),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")

            jarvis = build_jarvis(
                config_path=cfg_path,
                env_path=env_path,
                base_dir=root,
                dry_run_pc=True,
                lazy_services=True,
            )
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            # Evita lockout 429 durante o bateria de >20 vetores de abuso consecutivos a partir do mesmo 127.0.0.1
            hud._security._lockout_threshold = 100
            hud.start(open_browser=False, blocking=False)
            try:
                port = hud._port
                token = hud.session_token

                # 2) Host inválido / porta errada -> 403
                st_evil_host, _, _ = _raw_http_get(port, "/api/connections", host_header=f"evil.attacker:{port}", extra_headers={"X-Jarvis-Token": token})
                self.assertEqual(st_evil_host, 403)
                st_wrong_port, _, _ = _raw_http_get(port, "/api/connections", host_header="127.0.0.1:9999", extra_headers={"X-Jarvis-Token": token})
                self.assertEqual(st_wrong_port, 403)

                # 3) GETs sensíveis e SSE SEM token -> 403
                sensitive_paths = (
                    "/api/connections",
                    "/api/history",
                    "/api/reminders",
                    "/api/office/state",
                    "/api/workspaces/status",
                    "/api/fusion/status",
                    "/api/multi-ai/status",
                    "/api/briefing?private=1",
                    "/api/events",
                )
                for sp in sensitive_paths:
                    with self.subTest(unauthenticated_get=sp):
                        st_no_tok, _, _ = _raw_http_get(port, sp, host_header=f"127.0.0.1:{port}")
                        self.assertEqual(st_no_tok, 403, f"GET {sp} sem token deveria retornar 403!")

                # 4) Token inválido -> 403
                st_bad_tok, _, _ = _raw_http_get(
                    port,
                    "/api/connections",
                    host_header=f"127.0.0.1:{port}",
                    extra_headers={"X-Jarvis-Token": "token_falso_123"},
                )
                self.assertEqual(st_bad_tok, 403)

                # 5) Origin cross-site / Origin: null / Sec-Fetch-Site: cross-site mesmo COM token -> 403
                for evil_hdrs in (
                    {"X-Jarvis-Token": token, "Origin": "https://evil.example.com"},
                    {"X-Jarvis-Token": token, "Origin": "null"},
                    {"X-Jarvis-Token": token, "Origin": "http://127.0.0.1:9999"},
                    {"X-Jarvis-Token": token, "Sec-Fetch-Site": "cross-site"},
                ):
                    with self.subTest(evil_origin=evil_hdrs):
                        st_orig, _, _ = _raw_http_get(port, "/api/history", host_header=f"127.0.0.1:{port}", extra_headers=evil_hdrs)
                        self.assertEqual(st_orig, 403)
                        st_sse_orig, _, _ = _raw_http_get(
                            port,
                            "/api/events",
                            host_header=f"127.0.0.1:{port}",
                            extra_headers={"Cookie": f"jarvis_sid={token}", **{k: v for k, v in evil_hdrs.items() if k != "X-Jarvis-Token"}},
                        )
                        self.assertEqual(st_sse_orig, 403)

                # 6) Fluxo legítimo do navegador (localhost + token/cookie) funciona!
                st_root, hdrs_root, body_root = _raw_http_get(port, "/", host_header=f"localhost:{port}")
                self.assertEqual(st_root, 200)
                self.assertIn(f"jarvis_sid={token}", hdrs_root.get("set-cookie", ""))
                self.assertIn("jarvis-csrf-token", body_root.decode("utf-8", errors="ignore"))

                st_ok_hdr, _, _ = _raw_http_get(
                    port,
                    "/api/connections",
                    host_header=f"localhost:{port}",
                    extra_headers={"X-Jarvis-Token": token, "Origin": f"http://localhost:{port}"},
                )
                self.assertEqual(st_ok_hdr, 200)

                st_ok_sse, hdrs_sse, body_sse = _raw_http_get(
                    port,
                    "/api/events",
                    host_header=f"127.0.0.1:{port}",
                    extra_headers={"Cookie": f"jarvis_sid={token}", "Origin": f"http://127.0.0.1:{port}"},
                )
                self.assertEqual(st_ok_sse, 200)
                self.assertIn("text/event-stream", hdrs_sse.get("content-type", ""))
                self.assertIn(b"state.changed", body_sse)
            finally:
                hud.stop()
                jarvis.shutdown()

    def test_remote_channel_denies_pilot_files_and_pc_until_local_confirmation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "proj"
            proj.mkdir()
            secret_doc = proj / "segredo.txt"
            secret_doc.write_text("conteudo importante", encoding="utf-8")

            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps(
                    {
                        "pc_control": {
                            "execution_mode": "safe",
                            "allowed_directories": {"projeto": str(proj)},
                        },
                        "openultron": {"enabled": True, "pilot_require_confirmation": True},
                    }
                ),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")

            jarvis = build_jarvis(
                config_path=cfg_path,
                env_path=env_path,
                base_dir=root,
                dry_run_pc=True,
                lazy_services=True,
            )
            try:
                # 1) Pilot via Telegram -> NEGADO por padrão
                r_pilot = jarvis.handle_input("pilot abrir calculadora", channel=ChannelType.TELEGRAM, user_id="tg_777")
                self.assertFalse(r_pilot.success)
                self.assertIn("negado", r_pilot.text.lower())
                m_id = re.search(r"(rem-[a-f0-9]+)", r_pilot.text)
                self.assertIsNotNone(m_id, f"Esperava código de aprovação local em: {r_pilot.text}")
                approval_id = m_id.group(1)  # type: ignore[union-attr]

                # 2) Arquivos / PC via Telegram -> NEGADO por padrão
                r_files = jarvis.handle_input("listar pasta projeto", channel=ChannelType.TELEGRAM, user_id="tg_777")
                self.assertFalse(r_files.success)
                self.assertIn("negado", r_files.text.lower())

                r_del = jarvis.handle_input("excluir arquivo projeto/segredo.txt", channel=ChannelType.TELEGRAM, user_id="tg_777")
                self.assertFalse(r_del.success)
                self.assertTrue(secret_doc.exists())

                # 3) Tentativa de auto-aprovação pelo próprio Telegram -> BLOQUEADA!
                jarvis.handle_input("sim", channel=ChannelType.TELEGRAM, user_id="tg_777")
                self.assertTrue(secret_doc.exists())
                r_self_approve = jarvis.handle_input(
                    f"aprovar remoto {approval_id}",
                    channel=ChannelType.TELEGRAM,
                    user_id="tg_777",
                )
                self.assertFalse(r_self_approve.success)
                self.assertIn("local", r_self_approve.text.lower())

                # 4) Bypass via ToolExecutor (LLM Function Calling) em canal remoto -> BLOQUEADO!
                tool_exec = JarvisToolExecutor(jarvis._context, user_id="tg_777", channel="telegram")
                out_tool = json.loads(
                    tool_exec.execute_call(
                        ToolCall(id="t1", name="control_pc_system", arguments={"action": "run_powershell", "command": "whoami"})
                    )
                )
                self.assertFalse(out_tool["ok"])
                self.assertIn("remoto", out_tool["error"].lower())

                # 5) Confirmação LOCAL no terminal libera a solicitação remota (retornando plano/execução autorizada)
                r_local_ok = jarvis.handle_input(
                    f"aprovar remoto {approval_id}",
                    channel=ChannelType.TERMINAL,
                    user_id="local_user",
                )
                self.assertTrue(r_local_ok.success, r_local_ok.text)
            finally:
                jarvis.shutdown()

    def test_two_step_confirmation_never_skipped_even_in_direct_mode_pilot_or_cmd(self) -> None:
        # 1) config.json padrão usa execution_mode = safe
        cfg_data = json.loads((PROJECT_ROOT / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg_data["pc_control"]["execution_mode"], "safe")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "proj"
            proj.mkdir()
            target_file = proj / "importante.txt"
            target_file.write_text("nao apagar sem confirmacao", encoding="utf-8")

            # 2) Mesmo forçando execution_mode="direct", ações destrutivas NUNCA pulam confirmação
            pc_cfg = PCControlConfig(
                allowed_directories={"projeto": proj},
                protected_processes=("system", "lsass.exe"),
                confirmation_required_actions=(
                    "delete_file",
                    "move_files",
                    "terminate_process",
                    "run_routine",
                    "empty_recycle_bin",
                    "restart_pc",
                    "shutdown_pc",
                    "run_system_command",
                ),
                execution_mode="direct",
                full_filesystem_access=True,
                protected_system_paths=(Path(r"C:\Windows\System32"),),
            )
            policy = PermissionPolicy(pc_cfg)
            audit = AuditLogger(root / "logs")
            ctrl = WindowsPCController(pc_cfg, policy, audit, dry_run=False)

            r_del = ctrl.request_delete_file("projeto/importante.txt")
            self.assertTrue(r_del.requires_confirmation)
            self.assertTrue(target_file.exists(), "request_delete_file jamais pode pular confirmação!")

            r_ps = ctrl.run_system_command("Get-Date")
            self.assertTrue(r_ps.requires_confirmation)

            r_bin = ctrl.empty_recycle_bin()
            self.assertTrue(r_bin.requires_confirmation)

            r_rst = ctrl.restart_computer(delay_seconds=5)
            self.assertTrue(r_rst.requires_confirmation)

            # 3) Mesmo com require_confirmation=False + execution_mode="direct", Pilot NUNCA pula confirmação
            pilot = UltronPilotEngine(
                permissions=policy,
                audit_logger=audit,
                pc_controller=ctrl,
                require_confirmation=False,
                allow_desktop_input=False,
                dry_run=True,
            )
            with patch.object(pilot, "_execute_plan") as mock_exec:
                r_pilot = pilot.request_execution("abrir calculadora")
            self.assertTrue(r_pilot.requires_confirmation)
            self.assertIsNotNone(r_pilot.pending_confirmation)
            mock_exec.assert_not_called()

            # 4) Via main.py --cmd: ação sensível (Pilot e apagar arquivo) NUNCA executa sem confirmação
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps(
                    {
                        "pc_control": {"execution_mode": "direct", "allowed_directories": {"projeto": str(proj)}},
                        "openultron": {"enabled": True, "pilot_require_confirmation": False},
                    }
                ),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")

            out_cmd = io.StringIO()
            with redirect_stdout(out_cmd):
                jarvis_main.main(
                    [
                        "--cmd",
                        "excluir arquivo projeto/importante.txt",
                        "--config",
                        str(cfg_path),
                        "--env",
                        str(env_path),
                    ]
                )
            self.assertTrue(target_file.exists(), "--cmd jamais pode apagar arquivo sem confirmação em 2 etapas!")
            self.assertIn("confirm", out_cmd.getvalue().lower())

            out_pilot = io.StringIO()
            with (
                patch.object(UltronPilotEngine, "_execute_plan") as mock_cmd_pilot_exec,
                redirect_stdout(out_pilot),
            ):
                jarvis_main.main(
                    [
                        "--cmd",
                        "pilot abrir calculadora",
                        "--config",
                        str(cfg_path),
                        "--env",
                        str(env_path),
                        "--dry-run-pc",
                    ]
                )
            mock_cmd_pilot_exec.assert_not_called()
            self.assertIn("confirm", out_pilot.getvalue().lower())

    def test_pii_scrubber_runs_before_cloud_llm_multi_ai_logs_and_traces(self) -> None:
        sensitive_text = (
            "CPF 123.456.789-01, cartao 4532 0151 1283 0366, "
            "código de verificação é 482913, "
            "chave nvapi-abcdefghijklmnopqrstuv1234, "
            "cerebras csk-1234567890abcdefghijklmnop, "
            "github ghp_1234567890abcdefghijklmnop"
        )
        forbidden_tokens = (
            "123.456.789-01",
            "4532 0151 1283 0366",
            "482913",
            "nvapi-abcdefghijklmnopqrstuv1234",
            "csk-1234567890abcdefghijklmnop",
            "ghp_1234567890abcdefghijklmnop",
        )

        # 1) OpenAI-compatible nuvem (Groq) -> sanitiza antes de enviar HTTP
        cloud_payloads: list[str] = []

        def capture_openai(_url, _headers, payload, _timeout):
            cloud_payloads.append(json.dumps(payload, ensure_ascii=False))
            return 200, {"model": "openai/gpt-oss-20b", "choices": [{"message": {"content": "OK."}}]}, {}

        oa = OpenAICompatibleLLMClient(
            provider_name="groq",
            model="openai/gpt-oss-20b",
            base_url="https://api.groq.com/openai/v1",
            api_keys=("gsk_fake_key_1234",),
            transport=capture_openai,
        )
        oa.chat([LLMMessage(role="user", content=sensitive_text)])
        self.assertEqual(len(cloud_payloads), 1)
        for tok in forbidden_tokens:
            self.assertNotIn(tok, cloud_payloads[0], f"PII vazou na chamada OpenAI-compatível: {tok}")

        # 2) Gemini nuvem (chat + analyze_image) -> sanitiza antes de enviar HTTP
        gem_payloads: list[str] = []

        def capture_gemini(_url, _headers, payload, _timeout):
            gem_payloads.append(json.dumps(payload, ensure_ascii=False))
            return 200, {"candidates": [{"content": {"parts": [{"text": "OK."}]}}]}, {}

        gem = GeminiLLMClient(api_keys=("AIzaFakeKey1234567890",), model="gemini-3.5-flash-lite", transport=capture_gemini)
        gem.chat([LLMMessage(role="user", content=sensitive_text)])
        gem.analyze_image(b"\xff\xd8\xff\xd9", prompt=sensitive_text)
        self.assertEqual(len(gem_payloads), 2)
        for body in gem_payloads:
            for tok in forbidden_tokens:
                self.assertNotIn(tok, body, f"PII vazou na chamada Gemini: {tok}")

        # 3) Anthropic Claude -> sanitiza antes de enviar HTTP
        cl_payloads: list[str] = []

        def capture_claude(_url, _headers, payload, _timeout):
            cl_payloads.append(json.dumps(payload, ensure_ascii=False))
            return 200, {"model": "claude-haiku-5-5", "content": [{"type": "text", "text": "OK."}]}, {}

        cl = AnthropicLLMClient(api_keys=("sk-ant-fake-1234",), transport=capture_claude)
        cl.chat([LLMMessage(role="user", content=sensitive_text)])
        for tok in forbidden_tokens:
            self.assertNotIn(tok, cl_payloads[0], f"PII vazou na chamada Claude: {tok}")

        # 4) Multi-IA -> sanitiza antes de enviar aos provedores (inclusive mocks sem filtro próprio)
        seen_multi: list[str] = []

        class _SpyProvider:
            def __init__(self, name: str) -> None:
                self.provider_name = name
                self._model = "spy-model"

            def is_configured(self) -> bool:
                return True

            def status_report(self) -> dict:
                return {"provider": self.provider_name, "model": self._model}

            def chat(self, messages, **_kwargs) -> LLMResponse:
                seen_multi.append(" ".join(m.content for m in messages))
                return LLMResponse(success=True, content="OK", provider=self.provider_name, model=self._model)

        router = MultiProviderLLMRouter(
            LLMConfig(local_first_mode="off"),
            providers=[_SpyProvider("groq"), _SpyProvider("gemini")],
        )
        multi = MultiAIOrchestrator(llm_router=router)
        multi.query_parallel(sensitive_text, mode="consensus", synthesize=False)
        self.assertTrue(seen_multi)
        for sent in seen_multi:
            for tok in forbidden_tokens:
                self.assertNotIn(tok, sent, f"PII vazou no Multi-IA: {tok}")

        # 5) Logs (jarvis.log + AuditLogger) e Traces (OpenJarvisTraceStore) -> zero vazamento de PII
        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = Path(tmp) / "logs"
            logger = setup_logging(logs_dir, level="INFO", console_verbose=False)
            try:
                logger.info("Entrada recebida: %s", sensitive_text)
                audit = AuditLogger(logs_dir)
                audit.record("pii_test", sensitive_text, "ok", sensitive_text)
            finally:
                shutdown_logging()

            log_txt = (logs_dir / "jarvis.log").read_text(encoding="utf-8")
            audit_txt = (logs_dir / "pc_audit.jsonl").read_text(encoding="utf-8")
            for tok in forbidden_tokens:
                self.assertNotIn(tok, log_txt, f"PII vazou em jarvis.log: {tok}")
                self.assertNotIn(tok, audit_txt, f"PII vazou em pc_audit.jsonl: {tok}")

            store = OpenJarvisTraceStore(Path(tmp) / "traces.db")
            try:
                store.record(
                    TraceRecord(
                        query=sensitive_text,
                        agent="test_agent",
                        provider="groq",
                        model="openai/gpt-oss-20b",
                        is_local=False,
                        latency_ms=12.0,
                        tokens_est=25,
                        result_preview=sensitive_text,
                        metadata={"raw": sensitive_text},
                    )
                )
                rows = store.recent(limit=1)
                self.assertEqual(len(rows), 1)
                row_dump = json.dumps(rows[0], ensure_ascii=False)
                for tok in forbidden_tokens:
                    self.assertNotIn(tok, row_dump, f"PII vazou no OpenJarvisTraceStore: {tok}")
            finally:
                store.close()

    def test_stale_tab_lockout_blocks_invalid_tokens_but_never_dos_valid_session_or_root_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}}),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(
                config_path=cfg_path,
                env_path=env_path,
                base_dir=root,
                dry_run_pc=True,
                lazy_services=True,
            )
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud._security._lockout_threshold = 5
            hud.start(open_browser=False, blocking=False)
            try:
                port = hud._port
                token = hud.session_token

                # Simula aba antiga disparando 5 tentativas com token expirado -> dispara lockout
                for _ in range(5):
                    st_bad, _, _ = _raw_http_get(
                        port,
                        "/api/connections",
                        host_header=f"127.0.0.1:{port}",
                        extra_headers={"X-Jarvis-Token": "token_antigo_expirado"},
                    )
                    self.assertEqual(st_bad, 403)

                # 6ª tentativa inválida continua bloqueada (429)
                st_locked, _, body_locked = _raw_http_get(
                    port,
                    "/api/connections",
                    host_header=f"127.0.0.1:{port}",
                    extra_headers={"X-Jarvis-Token": "token_antigo_expirado"},
                )
                self.assertEqual(st_locked, 429)
                self.assertIn("temporariamente bloqueado", body_locked.decode("utf-8", errors="ignore"))

                # Mas recarregar GET / para obter token novo continua funcionando (200)
                st_root, _, _ = _raw_http_get(port, "/", host_header=f"127.0.0.1:{port}")
                self.assertEqual(st_root, 200)

                # E a sessão legítima (header X-Jarvis-Token ou cookie por porta jarvis_sid_{port}) nunca sofre DoS!
                st_ok, _, _ = _raw_http_get(
                    port,
                    "/api/connections",
                    host_header=f"127.0.0.1:{port}",
                    extra_headers={"X-Jarvis-Token": token, "Origin": f"http://127.0.0.1:{port}"},
                )
                self.assertEqual(st_ok, 200)

                st_port_cookie, _, _ = _raw_http_get(
                    port,
                    "/api/connections",
                    host_header=f"127.0.0.1:{port}",
                    extra_headers={"Cookie": f"jarvis_sid_{port}={token}", "Origin": f"http://127.0.0.1:{port}"},
                )
                self.assertEqual(st_port_cookie, 200)
            finally:
                hud.stop()
                jarvis.shutdown()

    def test_gesture_3d_landmark_classifier_supports_tasks_api_landmarks(self) -> None:
        from types import SimpleNamespace

        from sensors.gesture_3d import GestureTelemetryController

        def make_lm(thumb_xy: tuple[float, float], idx_xy: tuple[float, float], pinky_xy: tuple[float, float]) -> list:
            pts = [SimpleNamespace(x=0.5, y=0.5, z=0.0) for _ in range(21)]
            pts[4] = SimpleNamespace(x=thumb_xy[0], y=thumb_xy[1], z=0.0)
            pts[8] = SimpleNamespace(x=idx_xy[0], y=idx_xy[1], z=0.0)
            pts[20] = SimpleNamespace(x=pinky_xy[0], y=pinky_xy[1], z=0.0)
            return pts

        f_spread = GestureTelemetryController._build_frame_from_landmarks(make_lm((0.1, 0.5), (0.3, 0.2), (0.6, 0.5)))
        self.assertEqual(f_spread.gesture, "spread_explode")
        self.assertGreater(f_spread.explode, 0.0)

        f_pinch = GestureTelemetryController._build_frame_from_landmarks(make_lm((0.5, 0.5), (0.51, 0.51), (0.65, 0.5)))
        self.assertEqual(f_pinch.gesture, "pinch_zoom")
        self.assertGreater(f_pinch.zoom, 1.0)

        f_palm = GestureTelemetryController._build_frame_from_landmarks(make_lm((0.4, 0.5), (0.5, 0.3), (0.6, 0.5)))
        self.assertEqual(f_palm.gesture, "palm_rotate")


if __name__ == "__main__":
    unittest.main()
