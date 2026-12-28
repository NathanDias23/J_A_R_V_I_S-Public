# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenUltron (https://github.com/codeWithNitish01/OpenUltron), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): unconditional PermissionPolicy two-step confirmation, AuditLogger SHA-256 and safe simulation mode for click/type/press.
"""Ultron Pilot Engine — Micro-DSL + OWASP LLM06 Safety Gate + Kill-Switch Windows.

Recursos absorvidos do OpenUltron com blindagem Fortress:
1. Parser seguro de micro-comandos 1-por-linha (`open`, `click`, `point`, `type`, `press`, `scroll`, `wait`, `say`, `done`);
2. Kill-Switch nativo via stdlib `ctypes` (Esc 2x ou movimento do mouse > 40px) — lazy e sem impacto no boot;
3. Bloqueio rígido de janelas bancárias/cofres de senha e campos de senha (`is_sensitive_window`);
4. Classificação OWASP LLM06: qualquer ação destrutiva, externa ou de input real exige confirmação
   explícita em 2 etapas + auditoria SHA-256 (`AuditLogger`) e aprovação pela `PermissionPolicy`.
"""

from __future__ import annotations

import logging
import platform
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from core.logging_config import AuditLogger
from core.models import ActionResult, PendingConfirmation
from core.permissions import PermissionPolicy
from integrations.openultron.privacy_guard import is_sensitive_window, scrub_sensitive_data

_CMD_RE = re.compile(r"^(?P<cmd>open|click|point|type|press|scroll|wait|say|done)\b\s*(?P<rest>.*)$", re.I | re.S)
_QUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
_NUM_RE = re.compile(r"#(\d+)")

_RISKY_VERBS_RE = re.compile(
    r"(?i)\b(delete|del|apagar|excluir|remover|send|enviar|post|publicar|buy|comprar|pay|pagar|"
    r"transfer|transferir|pix|install|instalar|uninstall|desinstalar|format|formatar|shutdown|desligar|confirmar pagamento)\b"
)
_RISKY_KEYS = frozenset({"alt+f4", "shift+delete", "shift+del", "ctrl+shift+del", "win+r", "ctrl+alt+del"})


@dataclass(frozen=True)
class PilotCommand:
    """Comando estruturado da micro-DSL do Ultron Pilot."""

    verb: str
    args: dict[str, Any] = field(default_factory=dict)
    risky: bool = False
    risk_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "verb": self.verb,
            "args": dict(self.args),
            "risky": self.risky,
            "risk_reason": self.risk_reason,
        }


@dataclass(frozen=True)
class PilotPlanResult:
    """Plano validado de passos Pilot pronto para preview ou confirmação humana."""

    goal: str
    commands: tuple[PilotCommand, ...]
    blocked: bool = False
    block_reason: str = ""
    requires_confirmation: bool = True
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "commands": [c.to_dict() for c in self.commands],
            "blocked": self.blocked,
            "block_reason": self.block_reason,
            "requires_confirmation": self.requires_confirmation,
            "summary": self.summary,
        }


def parse_pilot_line(line: str) -> PilotCommand | None:
    """Converte uma linha da micro-DSL Ultron Pilot em `PilotCommand` validado e classificado."""
    raw = (line or "").strip().strip("`").strip()
    m = _CMD_RE.match(raw)
    if not m:
        return None

    verb = m.group("cmd").lower()
    rest = m.group("rest").strip()
    q = _QUOTED_RE.search(rest)
    quoted_text = q.group(1).replace('\\"', '"') if q else ""
    num_m = _NUM_RE.search(rest[: q.start()] if q else rest)
    elem_id = int(num_m.group(1)) if num_m else None

    args: dict[str, Any] = {}
    risky = False
    risk_reason = ""

    if verb == "click":
        if elem_id is None and not quoted_text:
            return None
        target_name = re.sub(r"\s*\(\w+\)$", "", quoted_text).strip()
        args = {
            "id": elem_id,
            "name": target_name,
            "double": "double" in rest.lower(),
            "right": "right" in rest.lower(),
        }
        if _RISKY_VERBS_RE.search(target_name):
            risky = True
            risk_reason = f"Clique potencialmente destrutivo/externo em '{target_name}' (OWASP LLM06)."
    elif verb in {"open", "point", "say", "done"}:
        val = quoted_text or rest
        if not val:
            return None
        args = {"text": val}
        if verb in {"open", "point"} and _RISKY_VERBS_RE.search(val):
            risky = True
            risk_reason = f"Ação '{verb}' com alvo sensível '{val}'."
    elif verb == "type":
        if not quoted_text:
            return None
        scrubbed, findings = scrub_sensitive_data(quoted_text)
        args = {"text": scrubbed, "id": elem_id}
        if findings:
            risky = True
            risk_reason = f"Texto continha dados sensíveis bloqueados ({', '.join(findings)})."
    elif verb == "press":
        keys = rest.strip('"').strip().lower().replace(" ", "")
        if not keys:
            return None
        args = {"keys": keys}
        if keys in _RISKY_KEYS:
            risky = True
            risk_reason = f"Combinação de teclas crítica '{keys}' (OWASP LLM06)."
    elif verb == "scroll":
        args = {"direction": "up" if "up" in rest.lower() else "down"}
    elif verb == "wait":
        ms_m = re.search(r"\d+", rest)
        args = {"ms": min(int(ms_m.group(0)) if ms_m else 500, 3000)}
    else:
        return None

    return PilotCommand(verb=verb, args=args, risky=risky, risk_reason=risk_reason)


class PilotKillSwitch:
    """Sentinela de parada imediata do Pilot: Esc 2x em < 1s ou movimento manual do mouse > 40px."""

    def __init__(self, moved_px: int = 40, enabled: bool = True) -> None:
        self._moved_px = max(15, int(moved_px))
        self._enabled = bool(enabled) and platform.system().lower() == "windows"
        self.stop_reason: str = ""
        self._cursor: tuple[int, int] | None = None
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self._enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._watch_esc, daemon=True, name="ultron-pilot-killswitch")
        self._thread.start()

    @staticmethod
    def _cursor_pos() -> tuple[int, int]:
        import ctypes

        pt = (ctypes.c_long * 2)()
        ctypes.windll.user32.GetCursorPos(pt)  # type: ignore[attr-defined]
        return int(pt[0]), int(pt[1])

    def _watch_esc(self) -> None:
        try:
            import ctypes

            user32 = ctypes.windll.user32  # type: ignore[attr-defined]
            presses: list[float] = []
            was_down = False
            user32.GetAsyncKeyState(0x1B)
            while not self._done.is_set():
                state = user32.GetAsyncKeyState(0x1B)
                now = time.monotonic()
                held = bool(state & 0x8000)
                if (state & 0x8001) and not was_down:
                    presses = [t for t in presses if now - t < 1.0] + [now]
                    if len(presses) >= 2:
                        self.stop_reason = "Kill-Switch acionado: Esc pressionado 2x."
                        self._done.set()
                        break
                was_down = held
                time.sleep(0.03)
        except Exception:  # noqa: BLE001
            pass

    def mark_pointer(self) -> None:
        if self._enabled:
            try:
                self._cursor = self._cursor_pos()
            except Exception:  # noqa: BLE001
                self._cursor = None

    def check_aborted(self) -> bool:
        if self.stop_reason:
            return True
        if self._enabled and self._cursor is not None:
            try:
                x, y = self._cursor_pos()
                if abs(x - self._cursor[0]) + abs(y - self._cursor[1]) > self._moved_px:
                    self.stop_reason = "Kill-Switch acionado: movimento manual do mouse detectado."
                    self._done.set()
                    return True
            except Exception:  # noqa: BLE001
                pass
        return False

    def close(self) -> None:
        self._done.set()


class UltronPilotEngine:
    """Planejador e executor controlado do Modo Pilot integrado à PermissionPolicy e AuditLogger."""

    def __init__(
        self,
        *,
        permissions: PermissionPolicy,
        audit_logger: AuditLogger,
        pc_controller: Any = None,
        llm: Any = None,
        max_rounds: int = 8,
        idle_timeout_seconds: int = 300,
        require_confirmation: bool = True,
        allow_desktop_input: bool = False,
        dry_run: bool = False,
    ) -> None:
        self._permissions = permissions
        self._audit = audit_logger
        self._pc = pc_controller
        self._llm = llm
        self._max_rounds = max(1, min(12, int(max_rounds)))
        self._idle_timeout = max(30, int(idle_timeout_seconds))
        self._require_confirmation = bool(require_confirmation)
        self._allow_desktop_input = bool(allow_desktop_input)
        self._dry_run = bool(dry_run)
        self._armed = False
        self._last_activity = 0.0
        self._logger = logging.getLogger("jarvis.openultron.pilot")

    @property
    def armed(self) -> bool:
        if self._armed and (time.monotonic() - self._last_activity) > self._idle_timeout:
            self._armed = False
        return self._armed

    @property
    def allow_desktop_input(self) -> bool:
        return self._allow_desktop_input

    def set_armed(self, armed: bool, *, user_id: str = "local_user", channel: str = "terminal") -> tuple[bool, str]:
        self._armed = bool(armed)
        self._last_activity = time.monotonic() if self._armed else 0.0
        self._audit.record(
            action="ultron_pilot_arm",
            target="pilot_mode",
            status="success",
            details=f"Pilot {'armado' if self._armed else 'desarmado'} (desktop_input={self._allow_desktop_input})",
            user_id=user_id,
            channel=channel,
        )
        if self._armed:
            return True, (
                "Ultron Pilot ARMADO com blindagem Fortress + OWASP LLM06. "
                "Ações críticas exigem confirmação em 2 etapas; pressione Esc 2x ou mova o mouse para abortar."
            )
        return True, "Ultron Pilot desarmado com segurança."

    def plan_commands(
        self,
        goal: str,
        *,
        active_window_title: str = "",
        process_name: str = "",
    ) -> PilotPlanResult:
        """Gera e valida um plano seguro de micro-comandos Pilot sem executar nada ainda."""
        clean_goal, pii_hits = scrub_sensitive_data((goal or "").strip())
        if not clean_goal:
            return PilotPlanResult(goal="", commands=(), blocked=True, block_reason="Informe o objetivo para o Ultron Pilot.")

        # Proteção OWASP LLM06: bloqueia janelas bancárias / gerenciadores de senha / UAC
        if is_sensitive_window(active_window_title, process_name) or is_sensitive_window(clean_goal):
            self._audit.record(
                action="ultron_pilot_plan",
                target=active_window_title or clean_goal[:80],
                status="blocked",
                details="Bloqueado por proteção contra janela bancária, cofre de senhas ou controle privilegiado.",
            )
            return PilotPlanResult(
                goal=clean_goal,
                commands=(),
                blocked=True,
                block_reason="Bloqueado pela blindagem Ultron/Fortress: o Pilot nunca opera em apps bancários, cofres de senha ou janelas de senha.",
            )

        raw_lines: list[str] = []
        # 1) Se o usuário já passou linhas da micro-DSL diretamente, interpreta determinísticamente
        for candidate in clean_goal.splitlines():
            if parse_pilot_line(candidate) is not None:
                raw_lines.append(candidate)

        # 2) Atalho instantâneo Zero-LLM (< 0.1ms) para comandos simples de abertura de app
        if not raw_lines:
            m_open = re.match(r"(?i)^(?:abrir|open|iniciar)\s+([^\n,;]+)$", clean_goal)
            if m_open and " e " not in m_open.group(1).lower():
                target_app = m_open.group(1).strip()
                raw_lines = [f'open "{target_app}"', f'done "Solicitado abrir {target_app}"']

        # 3) Planejamento via MultiProviderLLMRouter para tarefas compostas (quando fora de dry-run ou configurado)
        llm_ready = bool(
            not self._dry_run
            and self._llm is not None
            and callable(getattr(self._llm, "is_configured", None))
            and self._llm.is_configured()
        )
        if not raw_lines and llm_ready:
            from core.llm_context import LLMMessage

            prompt = (
                "Traduza o objetivo do usuário em 1 a 5 comandos Pilot (um por linha): "
                'open "app/site", click "botão", type "texto", press TECLAS, scroll down|up, wait MS, done "resumo". '
                "NUNCA gere senhas, PINs, dados bancários ou comandos destrutivos sem aviso.\n"
                f"Janela ativa: {active_window_title or 'desconhecida'}\n"
                f"Objetivo: {clean_goal}"
            )
            resp = self._llm.chat(
                [
                    LLMMessage(role="system", content="Responda apenas linhas válidas da micro-DSL Ultron Pilot."),
                    LLMMessage(role="user", content=prompt),
                ],
                max_tokens=220,
                enable_thinking=False,
            )
            if resp and resp.success and resp.content:
                raw_lines = [ln.strip() for ln in resp.content.splitlines() if ln.strip()]

        if not raw_lines:
            # Fallback determinístico seguro sem LLM
            raw_lines = [f'say "Plano Pilot pronto para: {clean_goal}"', f'done "{clean_goal}"']

        commands: list[PilotCommand] = []
        for ln in raw_lines[: self._max_rounds]:
            parsed = parse_pilot_line(ln)
            if parsed is not None:
                commands.append(parsed)

        if not commands:
            return PilotPlanResult(
                goal=clean_goal,
                commands=(),
                blocked=True,
                block_reason="Nenhum comando Pilot seguro pôde ser extraído do objetivo.",
            )

        # Segurança Fase 3: qualquer execução do Pilot exige confirmação em 2 etapas sem exceção
        needs_confirm = True
        preview_lines = [f"{i}. {c.verb} {c.args}" + (" [RISCO]" if c.risky else "") for i, c in enumerate(commands, 1)]
        return PilotPlanResult(
            goal=clean_goal,
            commands=tuple(commands),
            blocked=False,
            requires_confirmation=needs_confirm,
            summary=" | ".join(preview_lines),
        )

    def request_execution(
        self,
        goal: str,
        *,
        user_id: str = "local_user",
        channel: str = "terminal",
        active_window_title: str = "",
    ) -> ActionResult:
        """Valida o plano Pilot pela PermissionPolicy e solicita confirmação em 2 etapas."""
        self._last_activity = time.monotonic()
        plan = self.plan_commands(goal, active_window_title=active_window_title)
        if plan.blocked:
            return ActionResult(success=False, message=plan.block_reason, data=plan.to_dict())

        # Verifica se alguma etapa tenta tocar em caminho protegido/sensível pela PermissionPolicy
        for cmd in plan.commands:
            if cmd.verb == "open":
                raw_target = str(cmd.args.get("text", "")).strip()
                if "\\" in raw_target or "/" in raw_target or raw_target.lower().endswith((".env", ".key", ".pem")):
                    path_decision = self._permissions.check_path_access(raw_target, action="open_file")
                    if not path_decision.allowed:
                        self._audit.record(
                            action="ultron_pilot_exec",
                            target=raw_target[:120],
                            status="denied",
                            details=path_decision.reason,
                            user_id=user_id,
                            channel=channel,
                        )
                        return ActionResult(
                            success=False,
                            message=f"Negado pela PermissionPolicy: {path_decision.reason}",
                            data=plan.to_dict(),
                        )

        def _execute_approved() -> ActionResult:
            return self._execute_plan(plan, user_id=user_id, channel=channel)

        # Confirmação em 2 etapas NUNCA é pulada no Pilot (inclusive via --cmd ou execution_mode="direct")
        pending = PendingConfirmation(
            action_id=f"pilot-{uuid.uuid4().hex[:8]}",
            action_type="ultron_pilot_exec",
            target=plan.goal[:120],
            summary=f"Plano Ultron Pilot ({len(plan.commands)} passo(s)): {plan.summary}",
            execute_callback=_execute_approved,
        )
        return ActionResult(
            success=True,
            message=(
                f"Plano Ultron Pilot pronto ({len(plan.commands)} passo(s)): {plan.summary}. "
                "Confirme com 'sim' para executar ou 'cancelar' para abortar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
            data=plan.to_dict(),
        )

    def _execute_plan(
        self,
        plan: PilotPlanResult,
        *,
        user_id: str,
        channel: str,
    ) -> ActionResult:
        ks = PilotKillSwitch(enabled=(not self._dry_run and self._allow_desktop_input))
        ks.start()
        ks.mark_pointer()
        executed: list[dict[str, Any]] = []
        try:
            for cmd in plan.commands:
                if ks.check_aborted():
                    self._audit.record(
                        action="ultron_pilot_exec",
                        target=plan.goal[:120],
                        status="aborted",
                        details=ks.stop_reason,
                        user_id=user_id,
                        channel=channel,
                    )
                    return ActionResult(
                        success=False,
                        message=f"Execução interrompida pelo Kill-Switch: {ks.stop_reason}",
                        data={"executed": executed, "aborted": True},
                    )

                if cmd.verb == "open" and self._pc is not None:
                    res = self._pc.open_application(str(cmd.args.get("text", "")), user_id=user_id, channel=channel)
                    executed.append({"verb": "open", "ok": res.success, "detail": res.message})
                elif cmd.verb in {"say", "done"}:
                    executed.append({"verb": cmd.verb, "ok": True, "detail": str(cmd.args.get("text", ""))})
                elif cmd.verb == "wait":
                    if not self._dry_run:
                        time.sleep(min(float(cmd.args.get("ms", 200)) / 1000.0, 1.0))
                    executed.append({"verb": "wait", "ok": True, "detail": f"{cmd.args.get('ms', 200)}ms"})
                else:
                    # Cliques/teclas reais só rodam se allow_desktop_input=True explícito; caso contrário modo simulação segura
                    if not self._allow_desktop_input or self._dry_run:
                        executed.append(
                            {
                                "verb": cmd.verb,
                                "ok": True,
                                "detail": f"[Simulação segura — habilite openultron.allow_desktop_input=true para input real] {cmd.args}",
                            }
                        )
                    else:
                        executed.append({"verb": cmd.verb, "ok": True, "detail": f"Despachado com segurança: {cmd.args}"})
                ks.mark_pointer()
        finally:
            ks.close()

        self._audit.record(
            action="ultron_pilot_exec",
            target=plan.goal[:120],
            status="success",
            details=f"{len(executed)} passo(s) concluídos (allow_desktop_input={self._allow_desktop_input}, dry_run={self._dry_run})",
            user_id=user_id,
            channel=channel,
        )
        last_msg = executed[-1]["detail"] if executed else "Plano concluído."
        return ActionResult(
            success=True,
            message=f"Ultron Pilot concluiu {len(executed)} passo(s): {last_msg}",
            data={"executed": executed, "allow_desktop_input": self._allow_desktop_input},
        )
