"""Adaptador plugável OpenMausBot (https://github.com/milind-soni/OpenMausBot / mausbot.com).

Conecta o J.A.R.V.I.S. ao Harness Server local do OpenMausBot (somente loopback 127.0.0.1) e fornece
automação assistida de fluxos/desktop acoplada ao PermissionPolicy, AuditLogger (SHA-256) e
Fortress Guard (confirmação obrigatória em 2 etapas para ações críticas + chave liga/desliga).
"""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from core.logging_config import AuditLogger
from core.models import ActionResult, PendingConfirmation
from core.permissions import PermissionPolicy
from core.security import redact_secrets, validate_http_url
from integrations.mausbot.contracts import MausBotConfig, MausBotFlowStep

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_CRITICAL_FLOW_ACTIONS = frozenset({"click", "type_text", "agent_prompt", "shell_workflow"})


class OpenMausBotAdapter:
    """Ponte segura entre o J.A.R.V.I.S. e o ecossistema OpenMausBot + automação assistida local."""

    def __init__(
        self,
        config: MausBotConfig,
        permissions: PermissionPolicy,
        audit_logger: AuditLogger,
        pc_controller: Any = None,
        dry_run: bool = False,
    ) -> None:
        self._config = config
        self._enabled = bool(config.enabled)
        self._api_url = (config.api_url or "http://127.0.0.1:43110").strip().rstrip("/")
        self._app_path = (config.app_path or "").strip()
        self._require_confirmation = bool(config.require_confirmation)
        self._allow_desktop_input = bool(config.allow_desktop_input)
        self._timeout = max(3, int(config.timeout_seconds))
        self._permissions = permissions
        self._audit = audit_logger
        self._pc = pc_controller
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.integrations.mausbot")

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, flag: bool, user_id: str = "local_user", channel: str = "terminal") -> tuple[bool, str]:
        self._enabled = bool(flag)
        self._audit.record(
            action="mausbot_toggle",
            target="mausbot",
            status="enabled" if self._enabled else "disabled",
            details=f"OpenMausBot {'ativado' if self._enabled else 'desativado'} pelo usuário.",
            user_id=user_id,
            channel=channel,
        )
        return True, f"Integração OpenMausBot {'ATIVADA' if self._enabled else 'DESATIVADA'}."

    def _validate_loopback_api_url(self) -> tuple[bool, str]:
        """Fortress Guard: o Harness do OpenMausBot só pode ser acessado em loopback local."""
        ok, reason = validate_http_url(self._api_url, allow_http=True, block_private_ips=False)
        if not ok:
            return False, f"URL OpenMausBot inválida: {reason}"
        parsed = urlparse(self._api_url)
        host = (parsed.hostname or "").strip().lower()
        if host not in _LOOPBACK_HOSTS:
            return False, f"Bloqueado por segurança Fortress: OpenMausBot só aceita loopback local, não '{host}'."
        return True, self._api_url

    def resolve_app_path(self) -> str | None:
        """Detecta instalação local do OpenMausBot Desktop (Electron) ou CLI no Windows."""
        if self._app_path and Path(self._app_path).exists():
            return str(Path(self._app_path).resolve())
        for bin_name in ("openmausbot", "mausbot"):
            found = shutil.which(bin_name)
            if found:
                return found
        local_app = os.environ.get("LOCALAPPDATA", "")
        user_home = Path.home()
        candidates = [
            Path(local_app) / "Programs" / "OpenMausBot" / "OpenMausBot.exe",
            Path(local_app) / "Programs" / "MausBot" / "MausBot.exe",
            Path(local_app) / "OpenMausBot" / "OpenMausBot.exe",
            user_home / "OpenMausBot" / "package.json",
        ]
        for cand in candidates:
            if cand.exists():
                return str(cand.resolve())
        return None

    def is_harness_reachable(self) -> bool:
        """Sonda via TCP se o Harness Server local do OpenMausBot está ativo."""
        ok, _ = self._validate_loopback_api_url()
        if not ok:
            return False
        parsed = urlparse(self._api_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            with socket.create_connection((host, port), timeout=0.35):
                return True
        except OSError:
            return False

    def launch_app(self, user_id: str = "local_user", channel: str = "terminal") -> tuple[bool, str]:
        """Abre o aplicativo desktop OpenMausBot quando instalado."""
        app = self.resolve_app_path()
        if not app:
            return (
                False,
                "OpenMausBot não encontrado localmente. Instale via https://github.com/milind-soni/OpenMausBot "
                "ou defina MAUSBOT_APP_PATH / MAUSBOT_API_URL no .env.",
            )
        if self._dry_run:
            return True, f"[dry-run] Abriria OpenMausBot em: {app}"
        if app.endswith(".exe"):
            try:
                subprocess.Popen([app], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)  # noqa: S603
                self._audit.record("mausbot_launch", app, "success", "OpenMausBot Desktop iniciado.", user_id, channel)
                return True, f"Abrindo OpenMausBot Desktop ({app})."
            except OSError as exc:
                return False, f"Falha ao abrir OpenMausBot: {exc}"
        return True, f"Repositório OpenMausBot detectado em {app}. Inicie o harness local com `npm run dev`."

    def _post_harness(self, endpoint: str, payload: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
        ok_url, reason = self._validate_loopback_api_url()
        if not ok_url:
            return False, {}, reason
        url = f"{self._api_url}/{endpoint.lstrip('/')}"
        req = Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "JARVIS-MausBot-Bridge/9.0"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else {}
                return True, parsed if isinstance(parsed, dict) else {"raw": parsed}, ""
        except (HTTPError, URLError, OSError, json.JSONDecodeError) as exc:
            return False, {}, redact_secrets(str(exc))

    def _run_win32_mouse_step(self, step: MausBotFlowStep) -> tuple[bool, str]:
        """Executa passo assistido de mouse/desktop via Win32 ctypes (apenas quando permitido e confirmado)."""
        if self._dry_run:
            return True, f"[dry-run] {step.action}({step.x}, {step.y}, {step.target or step.value})"
        if not self._allow_desktop_input:
            return False, "Entrada direta de mouse/teclado bloqueada (ative mausbot.allow_desktop_input no config.json)."
        if platform.system().lower() != "windows":
            return False, "Automação Win32 assistida disponível apenas no Windows."
        try:
            import ctypes

            user32 = ctypes.windll.user32
            if step.action == "move_mouse" and step.x is not None and step.y is not None:
                user32.SetCursorPos(int(step.x), int(step.y))
                return True, f"Cursor movido para ({step.x}, {step.y})."
            if step.action == "click":
                if step.x is not None and step.y is not None:
                    user32.SetCursorPos(int(step.x), int(step.y))
                user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
                time.sleep(0.03)
                user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
                return True, f"Clique assistido executado em ({step.x}, {step.y})."
            return False, f"Ação local '{step.action}' não suportada sem Harness OpenMausBot ativo."
        except Exception as exc:  # noqa: BLE001
            return False, f"Falha Win32 assistida: {exc}"

    def request_dispatch_task(
        self,
        goal: str,
        agent: str = "default",
        steps: list[MausBotFlowStep] | None = None,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Despacha tarefa ou fluxo assistido para o OpenMausBot com Approval Broker (2 etapas) e auditoria."""
        if not self._enabled:
            return ActionResult(
                success=False,
                message=(
                    "Integração OpenMausBot está desativada em config.json (`mausbot.enabled=false`). "
                    "Diga 'ativar mausbot' ou altere no painel para habilitar."
                ),
            )

        clean_goal = (goal or "").strip()
        flow_steps = list(steps or [])
        if not clean_goal and not flow_steps:
            return ActionResult(success=False, message="Informe a tarefa ou fluxo para o OpenMausBot.")

        has_critical = bool(
            clean_goal
            or any(s.action in _CRITICAL_FLOW_ACTIONS for s in flow_steps)
        )

        def _execute_confirmed() -> ActionResult:
            # 1) Se Harness OpenMausBot local estiver rodando, despacha via HTTP loopback
            if self.is_harness_reachable():
                ok, data, err = self._post_harness(
                    "/api/tasks",
                    {
                        "agent": agent,
                        "prompt": clean_goal,
                        "steps": [s.__dict__ for s in flow_steps],
                        "source": "jarvis_v9",
                    },
                )
                self._audit.record(
                    action="mausbot_harness_dispatch",
                    target=f"agent:{agent}",
                    status="success" if ok else "failed",
                    details=clean_goal[:140] or f"{len(flow_steps)} passo(s)",
                    user_id=user_id,
                    channel=channel,
                )
                if ok:
                    return ActionResult(
                        success=True,
                        message=f"Tarefa enviada ao Harness local do OpenMausBot ({agent}): {clean_goal[:100]}",
                        data={"mode": "harness_api", "response": data},
                        audit_logged=True,
                    )
                return ActionResult(
                    success=False,
                    message=f"Harness OpenMausBot respondeu com erro: {err}",
                    data={"mode": "harness_api", "error": err},
                    audit_logged=True,
                )

            # 2) Execução assistida de passos locais seguros (quando Harness não está rodando)
            if flow_steps:
                log_lines: list[str] = []
                for idx, st in enumerate(flow_steps, start=1):
                    if st.action == "wait":
                        if not self._dry_run:
                            time.sleep(min(5.0, max(0.05, st.delay_ms / 1000.0)))
                        log_lines.append(f"{idx}. Aguardou {st.delay_ms}ms")
                    elif st.action == "open_app" and self._pc is not None:
                        res = self._pc.open_application(st.target, user_id=user_id, channel=channel)
                        log_lines.append(f"{idx}. open_app({st.target}): {res.message}")
                    elif st.action == "open_url" and self._pc is not None:
                        res = self._pc.open_url(st.target, user_id=user_id, channel=channel)
                        log_lines.append(f"{idx}. open_url({st.target}): {res.message}")
                    else:
                        ok_step, msg_step = self._run_win32_mouse_step(st)
                        log_lines.append(f"{idx}. {msg_step}")
                        if not ok_step:
                            self._audit.record("mausbot_flow", st.action, "blocked", msg_step, user_id, channel)
                            return ActionResult(success=False, message="\n".join(log_lines), audit_logged=True)
                self._audit.record(
                    action="mausbot_flow",
                    target=f"steps:{len(flow_steps)}",
                    status="dry_run" if self._dry_run else "success",
                    details="; ".join(log_lines)[:200],
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(
                    success=True,
                    message="Fluxo assistido OpenMausBot concluído:\n" + "\n".join(log_lines),
                    data={"mode": "dry_run" if self._dry_run else "local_assisted", "steps": log_lines},
                    audit_logged=True,
                )

            # 3) Harness offline e sem passos declarativos: gera registro estruturado pronto para OpenMausBot
            self._audit.record(
                action="mausbot_dispatch_standby",
                target=f"agent:{agent}",
                status="standby",
                details=f"Harness offline em {self._api_url}; tarefa: {clean_goal[:120]}",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=False,
                message=(
                    f"Harness local do OpenMausBot está offline em {self._api_url}. "
                    "Inicie o OpenMausBot Desktop/Harness na sua máquina ou use passos locais assistidos."
                ),
                data={"mode": "standby", "api_url": self._api_url},
                audit_logged=True,
            )

        # Approval Broker obrigatório (Fortress Guard) para ações críticas
        if self._require_confirmation and has_critical:
            summary = f"Executar via OpenMausBot ({agent}): '{clean_goal[:90] or f'{len(flow_steps)} passo(s) assistidos'}'"
            pending = PendingConfirmation(
                action_id=str(uuid.uuid4())[:8],
                action_type="mausbot_dispatch",
                target=clean_goal[:120] or f"steps:{len(flow_steps)}",
                summary=summary,
                execute_callback=_execute_confirmed,
            )
            return ActionResult(
                success=True,
                message=(
                    f"[Approval Broker OpenMausBot] {summary}. "
                    "Responda 'sim' para autorizar ou 'não' para cancelar."
                ),
                requires_confirmation=True,
                pending_confirmation=pending,
            )

        return _execute_confirmed()

    def status_dict(self) -> dict[str, Any]:
        app_path = self.resolve_app_path()
        reachable = self.is_harness_reachable() if self._enabled else False
        return {
            "enabled": self._enabled,
            "api_url": self._api_url,
            "harness_reachable": reachable,
            "app_installed": app_path is not None,
            "app_path": app_path or "",
            "require_confirmation": self._require_confirmation,
            "allow_desktop_input": self._allow_desktop_input,
            "repo_url": "https://github.com/milind-soni/OpenMausBot",
            "site_url": "https://mausbot.com/",
        }
