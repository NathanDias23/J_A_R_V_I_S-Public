"""Controlador local do PC (Windows) com políticas de segurança, confirmação e auditoria."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from core.config import PCControlConfig
from core.logging_config import AuditLogger
from core.models import ActionResult, AppEntry, PendingConfirmation
from core.permissions import PermissionPolicy
from core.router import normalize_text
from core.security import validate_http_url
from integrations.windows.native_os import (
    control_window_action,
    elevate_jarvis_as_admin,
    get_privilege_info,
    list_open_windows,
    lock_workstation,
    lookup_windows_app_path,
    organize_directory_files,
    query_recycle_bin,
    remove_path_real,
    run_powershell_command,
    schedule_power_action,
    score_shortcut_match,
)
from integrations.windows.native_os import empty_recycle_bin as native_empty_recycle_bin
from integrations.windows.native_os import sleep_computer as native_sleep_computer
from integrations.windows.pc_documents import (
    execute_analyze_screen,
    execute_create_document,
    execute_create_pdf,
)
from integrations.windows.system_maintenance import PCHealthReport, SystemMaintenanceManager

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class WindowsPCController:
    """Executa operações locais controladas no Windows com validação e log de auditoria."""

    def __init__(
        self,
        pc_config: PCControlConfig,
        permissions: PermissionPolicy,
        audit_logger: AuditLogger,
        dry_run: bool = False,
        base_dir: Path | None = None,
    ) -> None:
        self._config = pc_config
        self._permissions = permissions
        self._audit = audit_logger
        self._dry_run = dry_run
        self._base_dir = base_dir or Path.cwd()
        self._maintenance = SystemMaintenanceManager(pc_config)
        self._take_control_active = permissions.execution_mode == "direct"
        self._logger = logging.getLogger("jarvis.integrations.windows")

    @property
    def execution_mode(self) -> str:
        return self._permissions.execution_mode

    def set_execution_mode(
        self,
        mode: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        ok, msg = self._permissions.set_execution_mode(mode)
        if ok:
            self._take_control_active = self._permissions.execution_mode == "direct"
        self._audit.record(
            action="pc_execution_mode",
            target=mode,
            status="success" if ok else "failed",
            details=msg,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=ok,
            message=msg,
            data={"execution_mode": self._permissions.execution_mode},
            audit_logged=True,
        )

    def get_privilege_status(self, user_id: str = "local_user", channel: str = "terminal") -> ActionResult:
        info = get_privilege_info()
        info["execution_mode"] = self._permissions.execution_mode
        info["full_filesystem_access"] = self._permissions.full_filesystem_access
        level = "Administrador (UAC elevado)" if info["is_admin"] else "Usuário padrão"
        msg = (
            f"Privilégios: {level} ({info['username']}) | Modo PC: {info['execution_mode']} | "
            f"Acesso amplo a pastas: {'sim' if info['full_filesystem_access'] else 'restrito'}. {info['uac_guidance']}"
        )
        self._audit.record(
            action="privilege_status",
            target=info["username"],
            status="success",
            details=msg[:240],
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=True, message=msg, data=info, audit_logged=True)

    def request_elevation(self, user_id: str = "local_user", channel: str = "terminal") -> ActionResult:
        if self._dry_run:
            return ActionResult(success=True, message="[dry-run] Solicitaria elevação UAC para Administrador.")
        ok, msg = elevate_jarvis_as_admin(self._base_dir)
        self._audit.record(
            action="elevate_uac",
            target="windows_host",
            status="success" if ok else "failed",
            details=msg,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=ok, message=msg, audit_logged=True)

    # ------------------------------------------------------------------
    # Lixeira, Energia, Sessão, Organização de Desktop e Comandos SO
    # ------------------------------------------------------------------
    def get_recycle_bin_status(self, user_id: str = "local_user", channel: str = "terminal") -> ActionResult:
        info = query_recycle_bin()
        msg = (
            f"Lixeira do Windows: {info['items']} item(ns) ocupando {info['size_mb']} MB."
            if info.get("supported")
            else "Consulta nativa de lixeira disponível apenas no Windows."
        )
        self._audit.record(
            action="recycle_bin_status",
            target="recycle_bin",
            status="success" if info.get("supported") else "unsupported",
            details=msg,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=bool(info.get("supported")), message=msg, data=info, audit_logged=True)

    def empty_recycle_bin(self, user_id: str = "local_user", channel: str = "terminal") -> ActionResult:
        """Esvazia a Lixeira do Windows via Win32 SHEmptyRecycleBinW (direto ou com confirmação em modo seguro)."""
        def _do_empty() -> ActionResult:
            ok, msg, data = native_empty_recycle_bin(dry_run=self._dry_run)
            self._audit.record(
                action="empty_recycle_bin",
                target="recycle_bin",
                status="dry_run" if self._dry_run else ("success" if ok else "failed"),
                details=msg,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=ok, message=msg, data=data, audit_logged=True)

        if self._permissions.requires_confirmation_for("empty_recycle_bin"):
            before = query_recycle_bin()
            pending = PendingConfirmation(
                action_id=str(uuid.uuid4())[:8],
                action_type="empty_recycle_bin",
                target="recycle_bin",
                summary=f"Esvaziar a Lixeira ({before['items']} item(ns), {before['size_mb']} MB)",
                execute_callback=_do_empty,
            )
            self._audit.record(
                action="empty_recycle_bin",
                target="recycle_bin",
                status="pending_confirmation",
                details="Aguardando confirmação (modo seguro).",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=f"Confirma esvaziar a Lixeira ({before['items']} item(ns), {before['size_mb']} MB)? Responda 'sim' ou 'não'.",
                requires_confirmation=True,
                pending_confirmation=pending,
                audit_logged=True,
            )
        return _do_empty()

    def lock_computer(self, user_id: str = "local_user", channel: str = "terminal") -> ActionResult:
        ok, msg = lock_workstation(dry_run=self._dry_run)
        self._audit.record(
            action="lock_computer",
            target="windows_host",
            status="dry_run" if self._dry_run else ("success" if ok else "failed"),
            details=msg,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=ok, message=msg, audit_logged=True)

    def sleep_computer(self, user_id: str = "local_user", channel: str = "terminal") -> ActionResult:
        ok, msg = native_sleep_computer(dry_run=self._dry_run)
        self._audit.record(
            action="sleep_computer",
            target="windows_host",
            status="dry_run" if self._dry_run else ("success" if ok else "failed"),
            details=msg,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=ok, message=msg, audit_logged=True)

    def restart_computer(
        self,
        delay_seconds: int = 5,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        def _do_restart() -> ActionResult:
            ok, msg = schedule_power_action("restart", delay_seconds=delay_seconds, dry_run=self._dry_run)
            self._audit.record(
                action="restart_computer",
                target="windows_host",
                status="dry_run" if self._dry_run else ("success" if ok else "failed"),
                details=msg,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=ok, message=msg, data={"delay_seconds": delay_seconds}, audit_logged=True)

        if self._permissions.requires_confirmation_for("restart_pc"):
            pending = PendingConfirmation(
                action_id=str(uuid.uuid4())[:8],
                action_type="restart_pc",
                target="windows_host",
                summary=f"Reiniciar o computador (janela de {delay_seconds}s)",
                execute_callback=_do_restart,
            )
            return ActionResult(
                success=True,
                message="Confirma reiniciar o computador agora? Responda 'sim' ou 'não'.",
                requires_confirmation=True,
                pending_confirmation=pending,
                audit_logged=True,
            )
        return _do_restart()

    def shutdown_computer(
        self,
        delay_seconds: int = 5,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        def _do_shutdown() -> ActionResult:
            ok, msg = schedule_power_action("shutdown", delay_seconds=delay_seconds, dry_run=self._dry_run)
            self._audit.record(
                action="shutdown_computer",
                target="windows_host",
                status="dry_run" if self._dry_run else ("success" if ok else "failed"),
                details=msg,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=ok, message=msg, data={"delay_seconds": delay_seconds}, audit_logged=True)

        if self._permissions.requires_confirmation_for("shutdown_pc"):
            pending = PendingConfirmation(
                action_id=str(uuid.uuid4())[:8],
                action_type="shutdown_pc",
                target="windows_host",
                summary=f"Desligar o computador (janela de {delay_seconds}s)",
                execute_callback=_do_shutdown,
            )
            return ActionResult(
                success=True,
                message="Confirma desligar o computador agora? Responda 'sim' ou 'não'.",
                requires_confirmation=True,
                pending_confirmation=pending,
                audit_logged=True,
            )
        return _do_shutdown()

    def abort_power_action(self, user_id: str = "local_user", channel: str = "terminal") -> ActionResult:
        ok, msg = schedule_power_action("abort", dry_run=self._dry_run)
        self._audit.record(
            action="abort_power_action",
            target="windows_host",
            status="dry_run" if self._dry_run else ("success" if ok else "failed"),
            details=msg,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=ok, message=msg, audit_logged=True)

    def organize_directory(
        self,
        raw_target: str = "desktop",
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Organiza arquivos soltos de Desktop/Downloads/Documentos ou pasta informada por categoria."""
        decision = self._permissions.check_path_access(raw_target, action="organize_dir")
        if not decision.allowed or decision.resolved_path is None:
            self._audit.record(
                action="organize_directory",
                target=raw_target,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)

        target_dir = decision.resolved_path
        ok, msg, data = organize_directory_files(target_dir, keep_shortcuts=True, dry_run=self._dry_run)
        self._audit.record(
            action="organize_directory",
            target=str(target_dir),
            status="dry_run" if self._dry_run else ("success" if ok else "failed"),
            details=msg,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=ok, message=msg, data=data, audit_logged=True)

    def create_directory(
        self,
        raw_target: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Cria uma pasta no Desktop, Documentos ou caminho do sistema."""
        decision = self._permissions.check_path_access(raw_target, action="write")
        if not decision.allowed or decision.resolved_path is None:
            self._audit.record(
                action="create_directory",
                target=raw_target,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)
        target = decision.resolved_path
        try:
            if not self._dry_run:
                target.mkdir(parents=True, exist_ok=True)
            self._audit.record(
                action="create_directory",
                target=str(target),
                status="dry_run" if self._dry_run else "success",
                details="Diretório criado.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=True, message=f"Pasta criada: {target}", data={"path": str(target)}, audit_logged=True)
        except OSError as exc:
            return ActionResult(success=False, message=f"Erro ao criar pasta '{target}': {exc}", error=str(exc))

    def run_system_command(
        self,
        command: str,
        timeout: int = 20,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Executa automação/comando PowerShell nativo com auditoria e diagnóstico UAC."""
        def _do_run() -> ActionResult:
            ok, output, rc = run_powershell_command(command, timeout=timeout, dry_run=self._dry_run)
            self._audit.record(
                action="run_system_command",
                target=command[:180],
                status="dry_run" if self._dry_run else ("success" if ok else f"failed_rc_{rc}"),
                details=output[:300],
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=ok,
                message=output if ok else f"Falha (código {rc}): {output}",
                data={"exit_code": rc, "output": output},
                audit_logged=True,
            )

        if self._permissions.requires_confirmation_for("run_system_command"):
            pending = PendingConfirmation(
                action_id=str(uuid.uuid4())[:8],
                action_type="run_system_command",
                target=command[:120],
                summary=f"Executar comando PowerShell: {command[:100]}",
                execute_callback=_do_run,
            )
            return ActionResult(
                success=True,
                message=f"Confirma executar comando PowerShell `{command[:120]}`? Responda 'sim' ou 'não'.",
                requires_confirmation=True,
                pending_confirmation=pending,
                audit_logged=True,
            )
        return _do_run()

    @property
    def take_control_active(self) -> bool:
        return self._take_control_active

    def request_take_control_mode(
        self,
        enable: bool = True,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Ativa/desativa o modo 'Assumir Controle do PC' mediante confirmação explícita."""
        if not enable:
            self._take_control_active = False
            self._audit.record(
                action="take_control_mode",
                target="windows_host",
                status="disabled",
                details="Modo de controle ampliado encerrado pelo usuário.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message="Modo de controle ampliado desativado. Voltando ao modo assistente padrão.",
                data={"take_control_active": False},
                audit_logged=True,
            )

        def _enable_control() -> ActionResult:
            self._take_control_active = True
            self._audit.record(
                action="take_control_mode",
                target="windows_host",
                status="enabled",
                details="Modo Assumir Controle autorizado explicitamente pelo usuário.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=(
                    "Modo Assumir Controle ATIVADO. Posso abrir URLs, ajustar volume do sistema, "
                    "capturar tela, controlar janelas e executar rotinas aprovadas. "
                    "Ações destrutivas continuam exigindo confirmação. Diga 'liberar controle' para sair."
                ),
                data={"take_control_active": True},
                audit_logged=True,
            )

        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="take_control_mode",
            target="windows_host",
            summary="Ativar Modo Assumir Controle do PC (volume, navegador, captura e automação ativa)",
            execute_callback=_enable_control,
        )
        return ActionResult(
            success=True,
            message=(
                "Confirmação necessária: autoriza o JARVIS a entrar no Modo Assumir Controle do PC? "
                "Responda 'sim' para autorizar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
        )

    def adjust_system_volume(
        self,
        action: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Ajusta volume do Windows (up, down, mute) via teclas Win32."""
        import ctypes
        import platform

        vk_map = {"up": 0xAF, "down": 0xAE, "mute": 0xAD}
        act = action.strip().lower()
        vk = vk_map.get(act)
        if vk is None:
            return ActionResult(success=False, message="Ação de volume inválida (use up, down ou mute).")
        if not self._dry_run and platform.system().lower() == "windows":
            try:
                user32 = ctypes.windll.user32  # type: ignore[attr-defined]
                steps = 4 if act in {"up", "down"} else 1
                for _ in range(steps):
                    user32.keybd_event(vk, 0, 0, 0)
                    user32.keybd_event(vk, 0, 0x0002, 0)
            except Exception as exc:  # noqa: BLE001
                return ActionResult(success=False, message=f"Erro ao ajustar volume: {exc}")
        self._audit.record(
            action="system_volume",
            target=act,
            status="dry_run" if self._dry_run else "success",
            details=f"Volume ajustado ({act}).",
            user_id=user_id,
            channel=channel,
        )
        labels = {"up": "Volume aumentado.", "down": "Volume reduzido.", "mute": "Áudio silenciado/reativado."}
        return ActionResult(success=True, message=labels[act], audit_logged=True)

    def open_url(
        self,
        url: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Abre uma URL HTTP/HTTPS segura validada no navegador padrão."""
        import webbrowser

        clean = url.strip()
        if not clean:
            return ActionResult(success=False, message="Informe uma URL válida para abrir.")
        if "://" not in clean and not clean.lower().startswith(("file:", "javascript:", "data:", "ftp:", "mailto:")):
            clean = f"https://{clean}"
        ok_url, reason_or_url = validate_http_url(clean, allow_http=True)
        if not ok_url:
            self._audit.record(
                action="open_url",
                target=clean[:160],
                status="blocked",
                details=reason_or_url,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=reason_or_url, audit_logged=True)
        clean = reason_or_url
        if not self._dry_run:
            webbrowser.open(clean)
        self._audit.record(
            action="open_url",
            target=clean,
            status="dry_run" if self._dry_run else "success",
            details="URL aberta sob comando.",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=True, message=f"Abrindo no navegador: {clean}", data={"url": clean}, audit_logged=True)

    @property
    def maintenance(self) -> SystemMaintenanceManager:
        return self._maintenance

    def diagnose_pc_health(
        self,
        system_sensor: Any,
        knowledge_base: Any = None,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Executa diagnóstico completo de saúde do PC com auditoria."""
        report: PCHealthReport = self._maintenance.run_health_diagnostic(
            system_sensor=system_sensor,
            knowledge_base=knowledge_base,
        )
        self._audit.record(
            action="pc_health_diagnostic",
            target=report.hostname,
            status="success",
            details=f"Score={report.score}/100 ({report.status_label}), temp_mb={report.temp_summary.eligible_mb}",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=self._maintenance.format_health_report(report),
            data={
                "score": report.score,
                "status_label": report.status_label,
                "cpu_percent": report.cpu_percent,
                "ram_percent": report.ram_percent,
                "disk_used_percent": report.disk_used_percent,
                "uptime_hours": report.uptime_hours,
                "temp_eligible_files": report.temp_summary.eligible_files,
                "temp_eligible_mb": report.temp_summary.eligible_mb,
                "top_processes": list(report.top_processes),
                "recommendations": list(report.recommendations),
            },
            audit_logged=True,
        )

    def request_safe_temp_cleanup(
        self,
        min_age_hours: int | None = None,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Prepara limpeza segura de arquivos temporários com confirmação em 2 etapas."""
        return self._maintenance.request_safe_temp_cleanup(
            audit_logger=self._audit,
            dry_run=self._dry_run,
            min_age_hours=min_age_hours,
            user_id=user_id,
            channel=channel,
        )

    # ------------------------------------------------------------------
    # Aplicativos
    # ------------------------------------------------------------------
    def list_configured_apps(self) -> list[AppEntry]:
        """Retorna todos os aplicativos configurados no config.json."""
        return sorted(self._config.apps.values(), key=lambda app: app.name.lower())

    def resolve_app(self, query: str) -> tuple[AppEntry | None, Path | None]:
        """Localiza um aplicativo pelo mapa do config.json ou por busca controlada em caminhos configurados."""
        target_norm = normalize_text(query)
        if not target_norm:
            return None, None

        # 1) Correspondência exata por nome ou alias no config.json
        for app in self._config.apps.values():
            if normalize_text(app.name) == target_norm:
                return app, None
            for alias in app.aliases:
                if normalize_text(alias) == target_norm:
                    return app, None

        # 2) Correspondência parcial controlada nos aplicativos configurados
        for app in self._config.apps.values():
            if target_norm in normalize_text(app.name) or any(
                target_norm in normalize_text(al) for al in app.aliases
            ):
                return app, None

        # 3) Registro do Windows (App Paths), PATH e locais padrão (evita abrir Chrome Remote Desktop no lugar do Chrome!)
        win_exe = lookup_windows_app_path(target_norm)
        if win_exe is not None:
            return None, win_exe

        # 4) Busca ranqueada de atalhos (.lnk/.exe) nos app_search_paths configurados
        shortcut = self._search_controlled_app_paths(target_norm)
        if shortcut is not None:
            return None, shortcut

        return None, None

    def _search_controlled_app_paths(self, target_norm: str) -> Path | None:
        """Busca atalhos .lnk ou executáveis .exe com ranqueamento inteligente (evita falsos positivos)."""
        if len(target_norm) < 2:
            return None

        best_match: Path | None = None
        best_score = -1
        for search_root in self._config.app_search_paths:
            if not search_root.exists() or not search_root.is_dir():
                continue
            try:
                for root, _dirs, files in os.walk(search_root):
                    for filename in files:
                        path = Path(root) / filename
                        if path.suffix.lower() not in {".lnk", ".exe"}:
                            continue
                        stem_norm = normalize_text(path.stem)
                        sc = score_shortcut_match(stem_norm, target_norm)
                        if sc == 1000:
                            return path
                        if sc > best_score:
                            best_score = sc
                            best_match = path
            except OSError as exc:
                self._logger.debug("Ignorando pasta inacessível na busca de apps '%s': %s", search_root, exc)
        return best_match

    def open_application(
        self,
        app_query: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Abre um aplicativo mapeado no config.json, Registro do Windows ou atalhos autorizados."""
        if app_query.strip().lower().startswith(("http://", "https://", "www.")):
            return self.open_url(app_query, user_id=user_id, channel=channel)

        app_entry, discovered_shortcut = self.resolve_app(app_query)

        if app_entry is None and discovered_shortcut is None:
            self._audit.record(
                action="open_app",
                target=app_query,
                status="not_found",
                details="Aplicativo não encontrado no config.json nem nos caminhos controlados.",
                user_id=user_id,
                channel=channel,
            )
            available = ", ".join(a.name for a in self.list_configured_apps()) or "(nenhum configurado)"
            return ActionResult(
                success=False,
                message=(
                    f"Não encontrei o aplicativo '{app_query}'. "
                    f"Aplicativos configurados: {available}."
                ),
                audit_logged=True,
            )

        try:
            if app_entry is not None:
                cmd = [app_entry.command, *app_entry.args]
                if not self._dry_run:
                    subprocess.Popen(  # noqa: S603 — comando explicitamente whitelisted no config.json
                        cmd,
                        cwd=app_entry.working_dir or None,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        close_fds=True,
                    )
                details = f"Aplicativo '{app_entry.name}' iniciado via comando '{app_entry.command}'."
                self._audit.record(
                    action="open_app",
                    target=app_entry.name,
                    status="dry_run" if self._dry_run else "success",
                    details=details,
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(
                    success=True,
                    message=f"Abrindo {app_entry.name}.",
                    data={"app": app_entry.name, "command": app_entry.command, "dry_run": self._dry_run},
                    audit_logged=True,
                )

            assert discovered_shortcut is not None
            if not self._dry_run:
                self._open_with_os(discovered_shortcut)
            details = f"Atalho localizado em busca controlada: '{discovered_shortcut}'."
            self._audit.record(
                action="open_app_shortcut",
                target=str(discovered_shortcut),
                status="dry_run" if self._dry_run else "success",
                details=details,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=f"Abrindo '{discovered_shortcut.stem}' (localizado nos atalhos autorizados).",
                data={"shortcut": str(discovered_shortcut), "dry_run": self._dry_run},
                audit_logged=True,
            )
        except OSError as exc:
            self._logger.error("Erro ao iniciar aplicativo '%s': %s", app_query, exc)
            self._audit.record(
                action="open_app",
                target=app_query,
                status="error",
                details=str(exc),
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=False,
                message=f"Não foi possível abrir '{app_query}': {exc}",
                error=str(exc),
                audit_logged=True,
            )

    # ------------------------------------------------------------------
    # Pastas e Arquivos (com Whitelist estrita)
    # ------------------------------------------------------------------
    def list_allowed_directories(self) -> dict[str, Path]:
        return self._permissions.allowed_directories

    def list_directory(
        self,
        raw_target: str,
        limit: int = 40,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Lista arquivos e subpastas dentro de um diretório permitido."""
        decision = self._permissions.check_path_access(raw_target, action="list_dir")
        if not decision.allowed or decision.resolved_path is None:
            self._audit.record(
                action="list_dir",
                target=raw_target,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)

        target_dir = decision.resolved_path
        if not target_dir.exists():
            self._audit.record(
                action="list_dir",
                target=str(target_dir),
                status="not_found",
                details="Pasta não encontrada.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=False,
                message=f"A pasta '{target_dir}' não existe.",
                audit_logged=True,
            )

        if not target_dir.is_dir():
            return ActionResult(
                success=False,
                message=f"'{target_dir}' é um arquivo, não uma pasta.",
                audit_logged=True,
            )

        try:
            entries = sorted(target_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError as exc:
            self._audit.record(
                action="list_dir",
                target=str(target_dir),
                status="error",
                details=str(exc),
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=False,
                message=f"Sem permissão para ler '{target_dir}': {exc}",
                error=str(exc),
                audit_logged=True,
            )

        shown = entries[: max(1, limit)]
        lines = [f"Conteúdo de {target_dir} ({len(entries)} item(ns)):"]
        items_data: list[dict[str, Any]] = []
        for item in shown:
            kind = "[PASTA]" if item.is_dir() else "[ARQ]  "
            size_info = ""
            if item.is_file():
                try:
                    size_kb = item.stat().st_size / 1024
                    size_info = f" ({size_kb:.1f} KB)"
                except OSError:
                    size_info = ""
            lines.append(f"  {kind} {item.name}{size_info}")
            items_data.append({"name": item.name, "is_dir": item.is_dir(), "path": str(item)})

        if len(entries) > len(shown):
            lines.append(f"  ... e mais {len(entries) - len(shown)} item(ns).")

        self._audit.record(
            action="list_dir",
            target=str(target_dir),
            status="success",
            details=f"Listados {len(shown)} de {len(entries)} itens.",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message="\n".join(lines),
            data={"directory": str(target_dir), "items": items_data, "total": len(entries)},
            audit_logged=True,
        )

    def open_path(
        self,
        raw_target: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Abre uma pasta no Explorador ou um arquivo permitido no aplicativo padrão."""
        decision = self._permissions.check_path_access(raw_target, action="open_file")
        if not decision.allowed or decision.resolved_path is None:
            self._audit.record(
                action="open_path",
                target=raw_target,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)

        target = decision.resolved_path
        if not target.exists():
            self._audit.record(
                action="open_path",
                target=str(target),
                status="not_found",
                details="Arquivo ou pasta inexistente.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=False,
                message=f"Caminho não encontrado: '{target}'.",
                audit_logged=True,
            )

        try:
            if not self._dry_run:
                self._open_with_os(target)
            kind = "pasta" if target.is_dir() else "arquivo"
            self._audit.record(
                action="open_path",
                target=str(target),
                status="dry_run" if self._dry_run else "success",
                details=f"Abertura de {kind} autorizada.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=f"Abrindo {kind}: {target}",
                data={"path": str(target), "kind": kind, "dry_run": self._dry_run},
                audit_logged=True,
            )
        except OSError as exc:
            self._audit.record(
                action="open_path",
                target=str(target),
                status="error",
                details=str(exc),
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=False,
                message=f"Falha ao abrir '{target}': {exc}",
                error=str(exc),
                audit_logged=True,
            )

    def read_text_preview(
        self,
        raw_target: str,
        max_chars: int = 1500,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Lê uma prévia segura de um arquivo de texto dentro de diretórios permitidos."""
        decision = self._permissions.check_path_access(raw_target, action="read")
        if not decision.allowed or decision.resolved_path is None:
            self._audit.record(
                action="read_file",
                target=raw_target,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)

        target = decision.resolved_path
        if not target.exists() or not target.is_file():
            return ActionResult(success=False, message=f"Arquivo não encontrado: '{target}'.")

        try:
            content = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self._audit.record(
                action="read_file",
                target=str(target),
                status="error",
                details=str(exc),
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=f"Erro ao ler arquivo: {exc}", error=str(exc))

        truncated = len(content) > max_chars
        preview = content[:max_chars]
        suffix = "\n[... conteúdo truncado ...]" if truncated else ""
        self._audit.record(
            action="read_file",
            target=str(target),
            status="success",
            details=f"Prévia lida ({len(preview)} caracteres).",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=f"Prévia de {target.name}:\n---\n{preview}{suffix}",
            data={"path": str(target), "truncated": truncated},
            audit_logged=True,
        )

    def find_files(
        self,
        pattern: str,
        directory_alias: str | None = None,
        limit: int = 20,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Busca arquivos por nome nos diretórios autorizados (ou em um diretório específico)."""
        clean_pattern = pattern.strip().lower()
        if not clean_pattern:
            return ActionResult(success=False, message="Informe o nome ou parte do arquivo a procurar.")

        roots: list[Path] = []
        if directory_alias:
            decision = self._permissions.check_path_access(directory_alias, action="read")
            if not decision.allowed or decision.resolved_path is None:
                return ActionResult(success=False, message=decision.reason)
            roots.append(decision.resolved_path)
        else:
            roots.extend(self._permissions.allowed_directories.values())

        matches: list[Path] = []
        for root in roots:
            if not root.exists() or not root.is_dir():
                continue
            try:
                for dirpath, dirnames, filenames in os.walk(root):
                    # Ignora pastas pesadas de ambiente/git para manter busca ágil
                    dirnames[:] = [
                        d for d in dirnames if d not in {".git", ".venv", "venv", "node_modules", "__pycache__"}
                    ]
                    for fname in filenames:
                        if clean_pattern in fname.lower():
                            matches.append(Path(dirpath) / fname)
                            if len(matches) >= limit:
                                break
                    if len(matches) >= limit:
                        break
            except OSError:
                continue

        self._audit.record(
            action="find_files",
            target=pattern,
            status="success",
            details=f"{len(matches)} arquivo(s) encontrado(s).",
            user_id=user_id,
            channel=channel,
        )
        if not matches:
            return ActionResult(
                success=True,
                message=f"Nenhum arquivo correspondente a '{pattern}' foi encontrado nos diretórios autorizados.",
                data={"matches": []},
                audit_logged=True,
            )

        lines = [f"Encontrados {len(matches)} arquivo(s) para '{pattern}':"]
        lines.extend(f"  - {m}" for m in matches)
        return ActionResult(
            success=True,
            message="\n".join(lines),
            data={"matches": [str(m) for m in matches]},
            audit_logged=True,
        )

    def create_document(
        self,
        raw_target: str,
        content: str,
        title: str = "",
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Cria um documento (.md ou .txt) dentro de um diretório autorizado com auditoria."""
        return execute_create_document(self, raw_target, content, title=title, user_id=user_id, channel=channel)

    def create_pdf(
        self,
        title: str,
        content: str,
        target_directory: Path | None = None,
        directory_alias: str | None = None,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Gera um PDF formatado em diretório autorizado ou na pasta generated_docs do HD externo."""
        return execute_create_pdf(
            self,
            title=title,
            content=content,
            target_directory=target_directory,
            directory_alias=directory_alias,
            user_id=user_id,
            channel=channel,
        )

    # ------------------------------------------------------------------
    # Ações Sensíveis (Exigem confirmação explícita)
    # ------------------------------------------------------------------
    def request_delete_file(
        self,
        raw_target: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Prepara exclusão de arquivo permitido exigindo confirmação explícita."""
        decision = self._permissions.check_path_access(raw_target, action="delete_file")
        if not decision.allowed or decision.resolved_path is None:
            self._audit.record(
                action="delete_file",
                target=raw_target,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)

        target = decision.resolved_path
        if not target.exists():
            return ActionResult(success=False, message=f"Arquivo ou pasta não encontrado: '{target}'.")
        if target.is_dir() and not self._permissions.full_filesystem_access:
            return ActionResult(
                success=False,
                message="Exclusão de diretórios exige acesso completo habilitado no config.json.",
            )

        def _execute_delete() -> ActionResult:
            ok, msg = remove_path_real(target, dry_run=self._dry_run)
            self._audit.record(
                action="delete_file",
                target=str(target),
                status="dry_run" if self._dry_run else ("success" if ok else "error"),
                details=msg,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=ok,
                message=msg,
                data={"deleted": str(target), "dry_run": self._dry_run},
                audit_logged=True,
            )

        if not decision.requires_confirmation:
            return _execute_delete()

        kind = "a pasta" if target.is_dir() else "o arquivo"
        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="delete_file",
            target=str(target),
            summary=f"Excluir permanentemente {kind} '{target}'",
            execute_callback=_execute_delete,
        )
        self._audit.record(
            action="delete_file",
            target=str(target),
            status="pending_confirmation",
            details="Aguardando confirmação explícita do usuário.",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=(
                f"Confirmação necessária: deseja excluir permanentemente '{target}'? "
                "Responda 'sim' para confirmar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
            audit_logged=True,
        )

    def request_move_file(
        self,
        raw_source: str,
        raw_destination: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Prepara movimentação entre caminhos autorizados exigindo confirmação explícita."""
        src_decision = self._permissions.check_path_access(raw_source, action="move_files")
        if not src_decision.allowed or src_decision.resolved_path is None:
            self._audit.record(
                action="move_files",
                target=raw_source,
                status="denied",
                details=src_decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=src_decision.reason, audit_logged=True)

        dst_decision = self._permissions.check_path_access(raw_destination, action="move_files")
        if not dst_decision.allowed or dst_decision.resolved_path is None:
            self._audit.record(
                action="move_files",
                target=raw_destination,
                status="denied",
                details=dst_decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=dst_decision.reason, audit_logged=True)

        src = src_decision.resolved_path
        dst = dst_decision.resolved_path
        if not src.exists():
            return ActionResult(success=False, message=f"Origem não encontrada: '{src}'.")
        final_check_dst = dst / src.name if dst.is_dir() else dst
        if final_check_dst.suffix.lower() in self._config.blocked_file_extensions:
            reason = f"Movimentação bloqueada por segurança: extensão de destino '{final_check_dst.suffix}' não permitida."
            self._audit.record(
                action="move_files",
                target=f"{src} -> {final_check_dst}",
                status="denied",
                details=reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=reason, audit_logged=True)

        def _execute_move() -> ActionResult:
            try:
                final_dst = dst / src.name if dst.is_dir() else dst
                if not self._dry_run:
                    final_dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src), str(final_dst))
                self._audit.record(
                    action="move_files",
                    target=f"{src} -> {final_dst}",
                    status="dry_run" if self._dry_run else "success",
                    details="Movimentação concluída.",
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(
                    success=True,
                    message=f"Item movido: '{src.name}' -> '{final_dst}'.",
                    data={"source": str(src), "destination": str(final_dst)},
                    audit_logged=True,
                )
            except OSError as exc:
                self._audit.record(
                    action="move_files",
                    target=f"{src} -> {dst}",
                    status="error",
                    details=str(exc),
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(success=False, message=f"Erro ao mover item: {exc}", error=str(exc))

        if not src_decision.requires_confirmation and not dst_decision.requires_confirmation:
            return _execute_move()

        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="move_files",
            target=f"{src} -> {dst}",
            summary=f"Mover '{src}' para '{dst}'",
            execute_callback=_execute_move,
        )
        self._audit.record(
            action="move_files",
            target=f"{src} -> {dst}",
            status="pending_confirmation",
            details="Aguardando confirmação explícita.",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=(
                f"Confirmação necessária: deseja mover '{src}' para '{dst}'? "
                "Responda 'sim' para confirmar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
            audit_logged=True,
        )

    def request_terminate_process(
        self,
        process_name: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Encerra um processo não-crítico mediante confirmação explícita."""
        decision = self._permissions.check_process_termination(process_name)
        if not decision.allowed:
            self._audit.record(
                action="terminate_process",
                target=process_name,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)

        image_name = process_name.strip()
        if not all(ch.isalnum() or ch in "._- " for ch in image_name):
            return ActionResult(success=False, message=f"Nome de processo inválido: '{process_name}'.")
        if not image_name.lower().endswith(".exe"):
            image_name = f"{image_name}.exe"
        if image_name.lower() in {"python.exe", "pythonw.exe"}:
            return ActionResult(
                success=False,
                message="Ação bloqueada: encerrar 'python.exe' derrubaria o próprio processo do JARVIS.",
            )

        def _execute_kill() -> ActionResult:
            try:
                if self._dry_run:
                    output = f"[dry-run] taskkill /IM {image_name}"
                    ok = True
                else:
                    completed = subprocess.run(  # noqa: S603, S607
                        ["taskkill", "/IM", image_name, "/F"],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=10,
                        check=False,
                        creationflags=_CREATE_NO_WINDOW,
                    )
                    ok = completed.returncode == 0
                    output = (completed.stdout or completed.stderr or "").strip()

                self._audit.record(
                    action="terminate_process",
                    target=image_name,
                    status="success" if ok else "failed",
                    details=output or "Sem saída do comando.",
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(
                    success=ok,
                    message=(
                        f"Processo '{image_name}' encerrado."
                        if ok
                        else f"Não foi possível encerrar '{image_name}': {output}"
                    ),
                    audit_logged=True,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                self._audit.record(
                    action="terminate_process",
                    target=image_name,
                    status="error",
                    details=str(exc),
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(success=False, message=f"Erro ao encerrar '{image_name}': {exc}")

        if not decision.requires_confirmation:
            return _execute_kill()

        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="terminate_process",
            target=image_name,
            summary=f"Encerrar o processo '{image_name}'",
            execute_callback=_execute_kill,
        )
        self._audit.record(
            action="terminate_process",
            target=image_name,
            status="pending_confirmation",
            details="Aguardando confirmação explícita.",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=(
                f"Confirmação necessária: deseja encerrar o processo '{image_name}'? "
                "Responda 'sim' para confirmar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
            audit_logged=True,
        )

    def run_approved_routine(
        self,
        routine_name: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Executa uma rotina local pré-aprovada no config.json."""
        decision = self._permissions.check_routine_execution(routine_name)
        if not decision.allowed:
            self._audit.record(
                action="run_routine",
                target=routine_name,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            available = ", ".join(self._config.approved_routines.keys()) or "(nenhuma)"
            return ActionResult(
                success=False,
                message=f"{decision.reason} Rotinas disponíveis: {available}.",
                audit_logged=True,
            )

        routine = self._config.approved_routines[routine_name.strip().lower()]

        def _execute_routine() -> ActionResult:
            try:
                if self._dry_run:
                    output = f"[dry-run] {routine.command} {' '.join(routine.args)}".strip()
                    ok = True
                else:
                    completed = subprocess.run(  # noqa: S603
                        [routine.command, *routine.args],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=15,
                        check=False,
                        creationflags=_CREATE_NO_WINDOW,
                    )
                    ok = completed.returncode == 0
                    output = (completed.stdout or completed.stderr or "").strip()

                self._audit.record(
                    action="run_routine",
                    target=routine.name,
                    status="success" if ok else "failed",
                    details=output[:300],
                    user_id=user_id,
                    channel=channel,
                )
                trimmed = output[:1200] + ("\n[...]" if len(output) > 1200 else "")
                return ActionResult(
                    success=ok,
                    message=f"Rotina '{routine.name}' executada:\n{trimmed}",
                    audit_logged=True,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                self._audit.record(
                    action="run_routine",
                    target=routine.name,
                    status="error",
                    details=str(exc),
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(success=False, message=f"Falha ao executar rotina '{routine.name}': {exc}")

        if decision.requires_confirmation:
            pending = PendingConfirmation(
                action_id=str(uuid.uuid4())[:8],
                action_type="run_routine",
                target=routine.name,
                summary=f"Executar rotina '{routine.name}' ({routine.description})",
                execute_callback=_execute_routine,
            )
            self._audit.record(
                action="run_routine",
                target=routine.name,
                status="pending_confirmation",
                details="Aguardando confirmação explícita.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=(
                    f"Confirmação necessária: deseja executar a rotina '{routine.name}' "
                    f"({routine.description})? Responda 'sim' para confirmar ou 'não' para cancelar."
                ),
                requires_confirmation=True,
                pending_confirmation=pending,
                audit_logged=True,
            )

        return _execute_routine()

    # ------------------------------------------------------------------
    # Automação GUI de Janelas & Visão Computacional de Tela
    # ------------------------------------------------------------------
    def list_windows(
        self,
        limit: int = 25,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Lista janelas GUI abertas no Windows."""
        windows = list_open_windows(limit=limit)
        self._audit.record(
            action="list_windows",
            target="windows_gui",
            status="success",
            details=f"{len(windows)} janela(s) visível(is).",
            user_id=user_id,
            channel=channel,
        )
        if not windows:
            return ActionResult(
                success=True,
                message="Nenhuma janela gráfica visível encontrada no momento.",
                data={"windows": []},
                audit_logged=True,
            )
        lines = [f"Janelas abertas ({len(windows)}):"]
        for w in windows[:20]:
            state_lbl = f" [{w['state']}]" if w["state"] != "normal" else ""
            lines.append(f"  - {w['title'][:80]}{state_lbl} (PID {w['pid']})")
        return ActionResult(
            success=True,
            message="\n".join(lines),
            data={"windows": windows},
            audit_logged=True,
        )

    def control_window(
        self,
        query: str,
        action: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Foca, minimiza, maximiza ou fecha graciosamente uma janela aberta pelo título."""
        ok, msg, details = control_window_action(query=query, action=action, dry_run=self._dry_run)
        self._audit.record(
            action=f"window_{action}",
            target=query,
            status="dry_run" if self._dry_run else ("success" if ok else "failed"),
            details=msg[:240],
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=ok, message=msg, data=details, audit_logged=True)

    def analyze_screen(
        self,
        question: str,
        llm: Any,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Captura a tela em memória (sem gravar em disco) e analisa com visão multimodal."""
        return execute_analyze_screen(self, question=question, llm=llm, user_id=user_id, channel=channel)

    @staticmethod
    def _open_with_os(target: Path) -> None:
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)])  # noqa: S603, S607
