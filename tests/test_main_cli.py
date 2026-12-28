"""Testes unitários da Fase 2 (main.py CLI) com build_jarvis e build_ui 100% simulados."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import main as jarvis_main
from core.config import IntegrationsConfig
from core.daemon import install_windows_boot_autostart, uninstall_windows_boot_autostart
from core.models import AssistantResponse
from integrations.channels.telegram_bot import TelegramBotChannel


def _make_fake_orchestrator() -> MagicMock:
    orch = MagicMock()
    orch.config = SimpleNamespace(
        base_dir=Path("."),
        assistant=SimpleNamespace(user_title="Senhor"),
        integrations=IntegrationsConfig(),
    )
    orch.startup_banner.return_value = "JARVIS ONLINE TEST"
    orch.handle_input.return_value = AssistantResponse(text="Comando executado.", success=True, skill_name="test")
    orch.clap_detector = MagicMock()
    orch.clap_detector.start.return_value = (True, "ok")
    orch.doctor = MagicMock()
    orch.doctor.run_all.return_value = {"checks": [], "ok": 1, "warn": 0, "fail": 0, "healthy": True, "summary": "1 OK"}
    orch.doctor.format_report.return_value = "JARVIS DOCTOR — OK"
    return orch


def _make_fake_ui_bundle(*, with_daemon: bool = False, with_telegram: bool = False) -> SimpleNamespace:
    hud_server = MagicMock()
    daemon = MagicMock() if with_daemon else None
    if daemon is not None:
        daemon.run.return_value = 0
    telegram_bot = MagicMock() if with_telegram else None
    if telegram_bot is not None:
        telegram_bot.is_configured.return_value = True
        telegram_bot.start_background.return_value = True
    return SimpleNamespace(hud_server=hud_server, daemon=daemon, telegram_bot=telegram_bot)


class TestMainCLI(unittest.TestCase):
    def test_ui_only_flags_without_hud_island_or_daemon_return_clear_error(self) -> None:
        invalid_cases = [
            (["--widget"], "--widget"),
            (["--native"], "--native"),
            (["--claps"], "--claps"),
            (["--no-browser"], "--no-browser"),
            (["--hud-port", "9090"], "--hud-port"),
            (["--widget", "--telegram"], "--widget"),
        ]
        for argv, expected_flag in invalid_cases:
            with self.subTest(argv=argv):
                err_buf = io.StringIO()
                out_buf = io.StringIO()
                with (
                    patch.object(jarvis_main, "build_jarvis", return_value=_make_fake_orchestrator()) as mock_build,
                    patch.object(jarvis_main, "build_ui", return_value=_make_fake_ui_bundle(with_daemon=True, with_telegram=True)),
                    patch.object(jarvis_main, "TelegramBotChannel", return_value=MagicMock()),
                    patch("builtins.input", side_effect=EOFError),
                    redirect_stdout(out_buf),
                    redirect_stderr(err_buf),
                ):
                    rc = jarvis_main.main(argv)
                self.assertNotEqual(rc, 0)
                combined = (out_buf.getvalue() + "\n" + err_buf.getvalue()).lower()
                self.assertIn(expected_flag, combined)
                self.assertIn("--hud", combined)
                mock_build.assert_not_called()

    def test_cmd_empty_or_combined_with_ui_or_telegram_returns_clear_error(self) -> None:
        invalid_cases = [
            (["--cmd", ""], "--cmd"),
            (["--cmd", "   "], "--cmd"),
            (["--cmd", "ajuda", "--hud"], "--hud"),
            (["--cmd", "ajuda", "--island"], "--island"),
            (["--cmd", "ajuda", "--daemon"], "--daemon"),
            (["--cmd", "ajuda", "--telegram"], "--telegram"),
        ]
        for argv, expected_token in invalid_cases:
            with self.subTest(argv=argv):
                err_buf = io.StringIO()
                out_buf = io.StringIO()
                with (
                    patch.object(jarvis_main, "build_jarvis", return_value=_make_fake_orchestrator()) as mock_build,
                    patch.object(jarvis_main, "build_ui", return_value=_make_fake_ui_bundle(with_daemon=True, with_telegram=True)),
                    patch.object(jarvis_main, "TelegramBotChannel", return_value=MagicMock()),
                    patch("builtins.input", side_effect=EOFError),
                    redirect_stdout(out_buf),
                    redirect_stderr(err_buf),
                ):
                    rc = jarvis_main.main(argv)
                self.assertNotEqual(rc, 0)
                combined = (out_buf.getvalue() + "\n" + err_buf.getvalue()).lower()
                self.assertIn("--cmd", combined)
                self.assertIn(expected_token, combined)
                mock_build.assert_not_called()

    def test_install_and_uninstall_boot_mutually_exclusive_and_respect_dry_run_pc(self) -> None:
        # 1) Mutuamente exclusivos
        err_buf = io.StringIO()
        out_buf = io.StringIO()
        with (
            patch.object(jarvis_main, "build_jarvis") as mock_build,
            patch.object(jarvis_main, "install_windows_boot_autostart") as mock_inst,
            patch.object(jarvis_main, "uninstall_windows_boot_autostart") as mock_uninst,
            redirect_stdout(out_buf),
            redirect_stderr(err_buf),
        ):
            rc = jarvis_main.main(["--install-boot", "--uninstall-boot", "--dry-run-pc"])
        self.assertNotEqual(rc, 0)
        combined = (out_buf.getvalue() + "\n" + err_buf.getvalue()).lower()
        self.assertIn("--install-boot", combined)
        self.assertIn("--uninstall-boot", combined)
        mock_build.assert_not_called()
        mock_inst.assert_not_called()
        mock_uninst.assert_not_called()

        # 2) --install-boot --dry-run-pc repassa dry_run=True
        with (
            patch.object(jarvis_main, "install_windows_boot_autostart", return_value=(True, "[DRY-RUN] ok")) as mock_inst,
            redirect_stdout(io.StringIO()),
        ):
            rc_inst = jarvis_main.main(["--install-boot", "--dry-run-pc"])
        self.assertEqual(rc_inst, 0)
        mock_inst.assert_called_once()
        self.assertTrue(mock_inst.call_args.kwargs.get("dry_run"))

        # 3) --uninstall-boot --dry-run-pc repassa dry_run=True
        with (
            patch.object(jarvis_main, "uninstall_windows_boot_autostart", return_value=(True, "[DRY-RUN] ok")) as mock_uninst,
            redirect_stdout(io.StringIO()),
        ):
            rc_uninst = jarvis_main.main(["--uninstall-boot", "--dry-run-pc"])
        self.assertEqual(rc_uninst, 0)
        mock_uninst.assert_called_once()
        self.assertTrue(mock_uninst.call_args.kwargs.get("dry_run"))

        # 4) Funções reais com dry_run=True não criam nem removem arquivos (isoladas em TemporaryDirectory)
        with tempfile.TemporaryDirectory() as tmp:
            fake_startup = Path(tmp) / "Startup"
            with patch("core.daemon.get_windows_startup_dir", return_value=fake_startup):
                ok_i, msg_i = install_windows_boot_autostart(Path(tmp), dry_run=True)
                self.assertTrue(ok_i)
                self.assertIn("DRY-RUN", msg_i.upper())
                self.assertFalse(fake_startup.exists())

                fake_startup.mkdir(parents=True, exist_ok=True)
                launcher = fake_startup / "JARVIS_Resident_Daemon.vbs"
                launcher.write_text("placeholder", encoding="utf-8")
                ok_u, msg_u = uninstall_windows_boot_autostart(dry_run=True)
                self.assertTrue(ok_u)
                self.assertIn("DRY-RUN", msg_u.upper())
                self.assertTrue(launcher.exists(), "uninstall_windows_boot_autostart(dry_run=True) não pode apagar o arquivo!")

    def test_doctor_and_uninstall_boot_work_with_broken_config_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken_cfg = Path(tmp) / "broken_config.json"
            broken_cfg.write_text("{json quebrado!!!", encoding="utf-8")

            # 1) --uninstall-boot funciona mesmo se build_jarvis falhar por config.json quebrado
            out_u = io.StringIO()
            with (
                patch.object(
                    jarvis_main,
                    "build_jarvis",
                    side_effect=json.JSONDecodeError("Expecting property name", "{json quebrado!!!", 1),
                ),
                patch.object(
                    jarvis_main,
                    "uninstall_windows_boot_autostart",
                    return_value=(True, "[DRY-RUN] removido"),
                ) as mock_uninst,
                redirect_stdout(out_u),
            ):
                rc_u = jarvis_main.main(["--uninstall-boot", "--dry-run-pc", "--config", str(broken_cfg)])
            self.assertEqual(rc_u, 0)
            mock_uninst.assert_called_once_with(dry_run=True)

            # 2) --doctor funciona sem traceback mesmo quando build_jarvis falha por config.json quebrado
            out_d = io.StringIO()
            err_d = io.StringIO()
            with (
                patch.object(
                    jarvis_main,
                    "build_jarvis",
                    side_effect=json.JSONDecodeError("Expecting property name", "{json quebrado!!!", 1),
                ),
                redirect_stdout(out_d),
                redirect_stderr(err_d),
            ):
                rc_d = jarvis_main.main(["--doctor", "--dry-run-pc", "--config", str(broken_cfg)])
            self.assertEqual(rc_d, 1)
            report_text = out_d.getvalue() + "\n" + err_d.getvalue()
            self.assertIn("JARVIS DOCTOR", report_text.upper())
            self.assertIn("config.json", report_text.lower())

            # 3) --doctor real com arquivo JSON quebrado isolado em tmp (sem tocar .env real)
            empty_env = Path(tmp) / ".env.empty"
            empty_env.write_text("", encoding="utf-8")
            out_real = io.StringIO()
            with redirect_stdout(out_real):
                rc_real = jarvis_main.main(
                    ["--doctor", "--dry-run-pc", "--config", str(broken_cfg), "--env", str(empty_env)]
                )
            self.assertEqual(rc_real, 1)
            self.assertIn("JARVIS DOCTOR", out_real.getvalue().upper())
            self.assertIn("broken_config.json", out_real.getvalue())

    def test_terminal_loop_survives_exception_and_ctrl_c_during_response(self) -> None:
        orch = _make_fake_orchestrator()
        seen_inputs: list[str] = []

        def fake_handle(text: str, channel=None, user_id="local_user"):
            seen_inputs.append(text)
            if text == "disparar erro":
                raise RuntimeError("falha simulada no provedor")
            if text == "interromper resposta":
                raise KeyboardInterrupt()
            return AssistantResponse(text="Sessão continua viva, Senhor.", success=True, skill_name="test")

        orch.handle_input.side_effect = fake_handle
        inputs = iter(["disparar erro", "interromper resposta", "comando seguinte", "sair"])
        out_buf = io.StringIO()
        with patch("builtins.input", side_effect=lambda _prompt="": next(inputs)), redirect_stdout(out_buf):
            rc = jarvis_main.run_terminal_loop(orch)

        self.assertEqual(rc, 0)
        self.assertEqual(seen_inputs, ["disparar erro", "interromper resposta", "comando seguinte"])
        output = out_buf.getvalue()
        self.assertIn("Sessão continua viva, Senhor.", output)

    def test_telegram_failure_returns_1_and_cites_both_env_vars(self) -> None:
        # 0) TelegramBotChannel.is_configured exige ambas as variáveis
        self.assertFalse(TelegramBotChannel(IntegrationsConfig(telegram_bot_token="123:ABC")).is_configured())
        self.assertFalse(TelegramBotChannel(IntegrationsConfig(telegram_allowed_chat_ids=("999",))).is_configured())
        self.assertTrue(
            TelegramBotChannel(
                IntegrationsConfig(telegram_bot_token="123:ABC", telegram_allowed_chat_ids=("999",))
            ).is_configured()
        )

        # 1) --telegram standalone falhando ao iniciar -> retorna 1 e cita ambas as variáveis
        orch = _make_fake_orchestrator()
        ui_bundle = _make_fake_ui_bundle(with_telegram=True)
        ui_bundle.telegram_bot.is_configured.return_value = False
        ui_bundle.telegram_bot.start.side_effect = RuntimeError("faltam credenciais")
        out_1, err_1 = io.StringIO(), io.StringIO()
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch),
            patch.object(jarvis_main, "build_ui", return_value=ui_bundle),
            redirect_stdout(out_1),
            redirect_stderr(err_1),
        ):
            rc1 = jarvis_main.main(["--telegram"])
        self.assertEqual(rc1, 1)
        msg1 = out_1.getvalue() + "\n" + err_1.getvalue()
        self.assertIn("TELEGRAM_BOT_TOKEN", msg1)
        self.assertIn("TELEGRAM_ALLOWED_CHAT_IDS", msg1)

        # 2) --hud --telegram falhando ao iniciar -> retorna 1, cita ambas e não sobe HUD
        orch2 = _make_fake_orchestrator()
        ui_bundle2 = _make_fake_ui_bundle(with_telegram=True)
        ui_bundle2.telegram_bot.start_background.return_value = False
        out_2, err_2 = io.StringIO(), io.StringIO()
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch2),
            patch.object(jarvis_main, "build_ui", return_value=ui_bundle2),
            redirect_stdout(out_2),
            redirect_stderr(err_2),
        ):
            rc2 = jarvis_main.main(["--hud", "--no-browser", "--telegram"])
        self.assertEqual(rc2, 1)
        msg2 = out_2.getvalue() + "\n" + err_2.getvalue()
        self.assertIn("TELEGRAM_BOT_TOKEN", msg2)
        self.assertIn("TELEGRAM_ALLOWED_CHAT_IDS", msg2)
        ui_bundle2.hud_server.start.assert_not_called()

        # 3) --daemon --telegram sem configuração -> retorna 1, cita ambas e não sobe daemon
        orch3 = _make_fake_orchestrator()
        ui_bundle3 = _make_fake_ui_bundle(with_daemon=True, with_telegram=True)
        ui_bundle3.telegram_bot.is_configured.return_value = False
        out_3, err_3 = io.StringIO(), io.StringIO()
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch3),
            patch.object(jarvis_main, "build_ui", return_value=ui_bundle3),
            redirect_stdout(out_3),
            redirect_stderr(err_3),
        ):
            rc3 = jarvis_main.main(["--daemon", "--telegram"])
        self.assertEqual(rc3, 1)
        msg3 = out_3.getvalue() + "\n" + err_3.getvalue()
        self.assertIn("TELEGRAM_BOT_TOKEN", msg3)
        self.assertIn("TELEGRAM_ALLOWED_CHAT_IDS", msg3)
        ui_bundle3.daemon.run.assert_not_called()

    def test_orchestrator_shutdown_runs_even_if_telegram_stop_fails(self) -> None:
        # Caso A: --telegram standalone
        orch_a = _make_fake_orchestrator()
        ui_a = _make_fake_ui_bundle(with_telegram=True)
        ui_a.telegram_bot.stop.side_effect = RuntimeError("falha no stop do telegram")
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch_a),
            patch.object(jarvis_main, "build_ui", return_value=ui_a),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            rc_a = jarvis_main.main(["--telegram"])
        self.assertEqual(rc_a, 0)
        ui_a.telegram_bot.stop.assert_called_once()
        orch_a.shutdown.assert_called_once()

        # Caso B: --hud --telegram
        orch_b = _make_fake_orchestrator()
        ui_b = _make_fake_ui_bundle(with_telegram=True)
        ui_b.telegram_bot.stop.side_effect = OSError("socket já fechado")
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch_b),
            patch.object(jarvis_main, "build_ui", return_value=ui_b),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            rc_b = jarvis_main.main(["--hud", "--no-browser", "--telegram"])
        self.assertEqual(rc_b, 0)
        ui_b.telegram_bot.stop.assert_called_once()
        orch_b.shutdown.assert_called_once()

    def test_valid_readme_cli_combinations_dispatch_cleanly_with_mocks(self) -> None:
        # 1) --cmd válido
        orch1 = _make_fake_orchestrator()
        with patch.object(jarvis_main, "build_jarvis", return_value=orch1), redirect_stdout(io.StringIO()):
            rc1 = jarvis_main.main(["--cmd", "status multi ia", "--dry-run-pc"])
        self.assertEqual(rc1, 0)
        orch1.handle_input.assert_called_once()
        orch1.shutdown.assert_called_once()

        # 2) --hud --native --claps
        orch2 = _make_fake_orchestrator()
        ui2 = _make_fake_ui_bundle()
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch2),
            patch.object(jarvis_main, "build_ui", return_value=ui2),
            redirect_stdout(io.StringIO()),
        ):
            rc2 = jarvis_main.main(["--hud", "--native", "--claps", "--dry-run-pc"])
        self.assertEqual(rc2, 0)
        orch2.clap_detector.start.assert_called_once()
        ui2.hud_server.start.assert_called_once_with(
            open_browser=True,
            blocking=True,
            widget_mode=False,
            native_window=True,
            island_mode=False,
        )

        # 3) --island
        orch3 = _make_fake_orchestrator()
        ui3 = _make_fake_ui_bundle()
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch3),
            patch.object(jarvis_main, "build_ui", return_value=ui3),
            redirect_stdout(io.StringIO()),
        ):
            rc3 = jarvis_main.main(["--island", "--dry-run-pc"])
        self.assertEqual(rc3, 0)
        ui3.hud_server.start.assert_called_once_with(
            open_browser=True,
            blocking=True,
            widget_mode=False,
            native_window=True,
            island_mode=True,
        )

        # 4) --daemon --native
        orch4 = _make_fake_orchestrator()
        ui4 = _make_fake_ui_bundle(with_daemon=True)
        with (
            patch.object(jarvis_main, "build_jarvis", return_value=orch4),
            patch.object(jarvis_main, "build_ui", return_value=ui4),
            redirect_stdout(io.StringIO()),
        ):
            rc4 = jarvis_main.main(["--daemon", "--native", "--dry-run-pc"])
        self.assertEqual(rc4, 0)
        ui4.daemon.run.assert_called_once_with(open_window=True, widget_mode=False, island_mode=False)


if __name__ == "__main__":
    unittest.main()
