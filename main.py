"""Ponto de entrada (CLI + Neural HUD launcher) do J.A.R.V.I.S."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.bootstrap import (
    build_core,
    build_integrations,
    build_jarvis,
    build_ui,
    build_voice,
)
from core.daemon import (
    install_windows_boot_autostart,
    uninstall_windows_boot_autostart,
)
from core.doctor import DoctorCheck, JarvisDoctor
from core.models import ChannelType
from core.orchestrator import JarvisOrchestrator
from core.setup_connectors import ConnectorSetupAssistant
from core.version import VERSION_TAG
from integrations.channels import TelegramBotChannel

_TELEGRAM_ENV_HINT = (
    "Falha ao iniciar o canal Telegram: configure TELEGRAM_BOT_TOKEN e "
    "TELEGRAM_ALLOWED_CHAT_IDS no arquivo .env."
)

__all__ = [
    "build_core",
    "build_integrations",
    "build_voice",
    "build_ui",
    "build_jarvis",
    "run_terminal_loop",
    "main",
]

_EXIT_COMMANDS = {"sair", "exit", "quit", "encerrar", "desligar jarvis"}


def _configure_stdio() -> None:
    """Garante saída UTF-8 limpa no terminal Windows PowerShell/CMD."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except OSError:
                pass


def run_terminal_loop(orchestrator: JarvisOrchestrator) -> int:
    """Executa o loop interativo no terminal."""
    print("=" * 76)
    print(orchestrator.startup_banner())
    print("=" * 76)

    while True:
        try:
            user_input = input("\nVocê > ").strip()
        except (EOFError, KeyboardInterrupt):
            print(f"\nJARVIS > Encerrando sessão, {orchestrator.config.assistant.user_title}. Até breve.")
            return 0

        if not user_input:
            continue

        if user_input.lower() in _EXIT_COMMANDS:
            print(f"JARVIS > Encerrando sessão com segurança, {orchestrator.config.assistant.user_title}. Até breve.")
            return 0

        try:
            response = orchestrator.handle_input(user_input, channel=ChannelType.TERMINAL)
        except KeyboardInterrupt:
            print(
                f"\nJARVIS > Resposta interrompida (Ctrl+C), {orchestrator.config.assistant.user_title}. "
                "Sessão mantida — digite o próximo comando ou 'sair'."
            )
            continue
        except Exception as exc:  # noqa: BLE001
            print(
                f"JARVIS > Erro inesperado ao processar comando ({exc}). "
                "Sessão mantida — tente novamente ou digite 'sair'."
            )
            continue
        print(f"JARVIS > {response.text}")


def _validate_args(args: argparse.Namespace) -> str | None:
    """Valida combinações inválidas ou contraditórias de flags CLI com erro claro."""
    if args.install_boot and args.uninstall_boot:
        return "As opções --install-boot e --uninstall-boot são mutuamente exclusivas."

    has_ui_mode = bool(args.hud or args.island or args.daemon)
    ui_only_flags: list[str] = []
    if args.widget:
        ui_only_flags.append("--widget")
    if args.native:
        ui_only_flags.append("--native")
    if args.claps:
        ui_only_flags.append("--claps")
    if args.no_browser:
        ui_only_flags.append("--no-browser")
    if args.hud_port is not None:
        ui_only_flags.append("--hud-port")

    if ui_only_flags and not has_ui_mode:
        return f"As opções {', '.join(ui_only_flags)} exigem --hud, --island ou --daemon."

    if args.hud_port is not None and not (0 <= args.hud_port <= 65535):
        return f"Valor inválido para --hud-port ({args.hud_port}). Use uma porta entre 0 e 65535."

    if args.cmd is not None:
        if not args.cmd.strip():
            return "A opção --cmd não pode ser vazia. Informe um comando válido."
        conflicts: list[str] = []
        if args.hud:
            conflicts.append("--hud")
        if args.island:
            conflicts.append("--island")
        if args.daemon:
            conflicts.append("--daemon")
        if args.telegram:
            conflicts.append("--telegram")
        if conflicts:
            return f"A opção --cmd não pode ser usada junto com {', '.join(conflicts)}."

    return None


def _run_degraded_doctor(config_path: str | None, error: Exception) -> int:
    """Executa diagnóstico mínimo sem crashar quando o config.json está corrompido/quebrado."""
    cfg_label = config_path or "config.json"
    checks = [
        DoctorCheck(
            name="Configuração (config.json)",
            status="FAIL",
            detail=f"Falha ao carregar {cfg_label}: {error}",
            fix="Corrija a sintaxe JSON do config.json ou restaure a partir do histórico Git.",
        ),
        JarvisDoctor._check_python_deps(),
    ]
    ok_count = sum(1 for c in checks if c.status == "OK")
    warn_count = sum(1 for c in checks if c.status == "WARN")
    fail_count = sum(1 for c in checks if c.status == "FAIL")
    report = {
        "checks": [c.to_dict() for c in checks],
        "ok": ok_count,
        "warn": warn_count,
        "fail": fail_count,
        "healthy": False,
        "summary": f"{ok_count} OK, {warn_count} aviso(s), {fail_count} falha(s)",
    }
    print(JarvisDoctor(None).format_report(report))
    return 1


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jarvis",
        description=f"J.A.R.V.I.S. {VERSION_TAG} — Assistente Pessoal Modular em Python (CLI + Neural HUD 3D)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"J.A.R.V.I.S. {VERSION_TAG}",
        help="Exibe a versão atual do J.A.R.V.I.S. e encerra.",
    )
    parser.add_argument("--hud", action="store_true", help=f"Inicia o Neural HUD 3D {VERSION_TAG}.")
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Executa o JARVIS como serviço nativo residente (bandeja do Windows + Duas Palmas + HUD local).",
    )
    parser.add_argument(
        "--native",
        action="store_true",
        help="Abre o HUD em janela desktop dedicada (Edge/Chrome --app) sem barras de navegador.",
    )
    parser.add_argument(
        "--claps",
        action="store_true",
        help="Ativa o detector acústico nativo de duas palmas no microfone ao subir o HUD.",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Executa diagnóstico completo do ambiente (pacotes, áudio, palmas, Docker, WSL, Maestri, HD e boot).",
    )
    parser.add_argument(
        "--setup-connectors",
        action="store_true",
        help="Abre o assistente de auditoria e configuração dos conectores externos (.env).",
    )
    parser.add_argument(
        "--auth-google",
        action="store_true",
        help="Autoriza OAuth2 no navegador para Google Drive, Google Calendar e Gmail (gera data/google_token.json).",
    )
    parser.add_argument(
        "--install-boot",
        action="store_true",
        help="Configura o JARVIS para iniciar automaticamente ao ligar o Windows.",
    )
    parser.add_argument(
        "--uninstall-boot",
        action="store_true",
        help="Remove o JARVIS da inicialização automática do Windows.",
    )
    parser.add_argument(
        "--hud-port",
        type=int,
        default=None,
        help="Porta opcional para o servidor do Neural HUD (padrão: 8765).",
    )
    parser.add_argument(
        "--widget",
        action="store_true",
        help="Abre o Neural HUD diretamente no modo Widget Compacto flutuante.",
    )
    parser.add_argument(
        "--island",
        action="store_true",
        help="Abre o Neural HUD diretamente no modo Ilha Dinâmica flutuante no topo da tela.",
    )
    parser.add_argument(
        "--telegram",
        action="store_true",
        help="Ativa o canal Telegram Bot (requer TELEGRAM_BOT_TOKEN e TELEGRAM_ALLOWED_CHAT_IDS no .env).",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Não abre o navegador automaticamente ao iniciar o HUD.",
    )
    parser.add_argument(
        "--cmd",
        type=str,
        default=None,
        help="Executa um único comando e encerra (útil para atalhos e automações).",
    )
    parser.add_argument("--config", type=str, default=None, help="Caminho alternativo para o config.json.")
    parser.add_argument("--env", type=str, default=None, help="Caminho alternativo para o arquivo .env.")
    parser.add_argument(
        "--dry-run-pc",
        action="store_true",
        help="Simula ações no PC sem abrir janelas nem alterar arquivos reais.",
    )
    parser.add_argument("--debug", action="store_true", help="Exibe logs detalhados também no console.")
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = _build_arg_parser().parse_args(argv)

    validation_err = _validate_args(args)
    if validation_err is not None:
        print(f"Erro de argumentos: {validation_err}", file=sys.stderr)
        return 2

    # Boot autostart não depende do config.json (funciona mesmo com config.json quebrado) e respeita --dry-run-pc
    if args.uninstall_boot:
        ok, msg = uninstall_windows_boot_autostart(dry_run=args.dry_run_pc)
        print(msg)
        return 0 if ok else 1

    if args.install_boot:
        project_dir = Path(__file__).resolve().parent
        ok, msg = install_windows_boot_autostart(
            project_dir,
            include_telegram=args.telegram,
            dry_run=args.dry_run_pc,
        )
        print(msg)
        return 0 if ok else 1

    # Lazy Init: comandos leves de CLI não sobem threads de voz, scheduler nem câmera/gestos
    is_lightweight_cli = bool(
        args.doctor
        or args.setup_connectors
        or args.auth_google
        or args.cmd
    ) and not (args.hud or args.daemon or args.island)

    try:
        orchestrator = build_jarvis(
            config_path=args.config,
            env_path=args.env,
            dry_run_pc=args.dry_run_pc,
            console_verbose=args.debug,
            lazy_services=is_lightweight_cli,
        )
    except (json.JSONDecodeError, ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
        if args.doctor:
            return _run_degraded_doctor(args.config, exc)
        raise

    telegram_bot: TelegramBotChannel | None = None
    try:
        if args.doctor:
            doctor = orchestrator.doctor
            if doctor is None:
                print("Módulo JARVIS Doctor não inicializado.")
                return 1
            report = doctor.run_all()
            print(doctor.format_report(report))
            return 0 if report.get("healthy") else 1

        if args.setup_connectors:
            return ConnectorSetupAssistant.run_interactive_cli(orchestrator.config, orchestrator.sensors)

        if args.auth_google:
            google = orchestrator.sensors.get("google")
            if google is None:
                print("Adaptador Google Workspace não inicializado.")
                return 1
            ok, msg = google.authorize_interactive()
            print(msg)
            return 0 if ok else 1

        if args.daemon:
            ui_bundle = build_ui(
                orchestrator,
                hud_port=args.hud_port,
                with_daemon=True,
                with_telegram=args.telegram,
            )
            telegram_bot = ui_bundle.telegram_bot
            if args.telegram and (telegram_bot is None or not telegram_bot.is_configured()):
                print(_TELEGRAM_ENV_HINT, file=sys.stderr)
                return 1
            if ui_bundle.daemon is None:
                print("Daemon residente não pôde ser inicializado.")
                return 1
            return ui_bundle.daemon.run(
                open_window=args.native or not args.no_browser,
                widget_mode=args.widget,
                island_mode=args.island,
            )

        if args.telegram and not (args.hud or args.island):
            ui_bundle = build_ui(
                orchestrator,
                hud_port=args.hud_port,
                with_daemon=False,
                with_telegram=True,
            )
            telegram_bot = ui_bundle.telegram_bot
            if telegram_bot is None or not telegram_bot.is_configured():
                print(_TELEGRAM_ENV_HINT, file=sys.stderr)
                return 1
            try:
                telegram_bot.start(orchestrator.handle_input)
            except Exception as exc:  # noqa: BLE001
                print(f"{_TELEGRAM_ENV_HINT} Detalhe: {exc}", file=sys.stderr)
                return 1
            return 0

        if args.hud or args.island:
            ui_bundle = build_ui(
                orchestrator,
                hud_port=args.hud_port,
                with_daemon=False,
                with_telegram=args.telegram,
            )
            telegram_bot = ui_bundle.telegram_bot
            if args.telegram:
                started = False
                start_err = ""
                if telegram_bot is not None and telegram_bot.is_configured():
                    try:
                        started = bool(telegram_bot.start_background(orchestrator.handle_input))
                    except Exception as exc:  # noqa: BLE001
                        start_err = f" Detalhe: {exc}"
                if not started:
                    print(f"{_TELEGRAM_ENV_HINT}{start_err}", file=sys.stderr)
                    return 1
                print("JARVIS Telegram Bot ativo em segundo plano junto com o Neural HUD.")

            if args.claps and orchestrator.clap_detector is not None:
                ok_c, msg_c = orchestrator.clap_detector.start()
                print(f"Duas Palmas: {msg_c}" if ok_c else f"Aviso Duas Palmas: {msg_c}")

            ui_bundle.hud_server.start(
                open_browser=not args.no_browser,
                blocking=True,
                widget_mode=args.widget,
                native_window=args.native or args.island,
                island_mode=args.island,
            )
            return 0

        if args.cmd is not None:
            response = orchestrator.handle_input(args.cmd.strip(), channel=ChannelType.TERMINAL)
            print(response.text)
            if response.requires_confirmation:
                print(
                    "Nota de segurança: --cmd nunca pula confirmação em 2 etapas; "
                    "use o terminal interativo ou o HUD para revisar e confirmar."
                )
            return 0 if response.success else 1

        return run_terminal_loop(orchestrator)
    finally:
        if telegram_bot is not None:
            try:
                telegram_bot.stop()
            except Exception as exc:  # noqa: BLE001
                print(f"Aviso: falha ao encerrar Telegram Bot ({exc}).", file=sys.stderr)
        orchestrator.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
