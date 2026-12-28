"""Skill Poliglota, Auto-Aperfeiçoamento Seguro, Doctor, Boot e Conectores (E-mail/WhatsApp/Triagem)."""

from __future__ import annotations

import re
from typing import Any

from core.daemon import (
    install_windows_boot_autostart,
    is_boot_autostart_installed,
    uninstall_windows_boot_autostart,
)
from core.models import ActionResult, UserRequest
from skills.base import BaseSkill

_POLYGLOT_STATUS_PHRASES = {
    "status poliglota",
    "linguagens disponiveis",
    "linguagens",
    "listar modulos",
    "modulos poliglotas",
    "abrir poliglota",
    "painel poliglota",
}
_DOCTOR_PHRASES = {
    "jarvis doctor",
    "doctor",
    "verificar ambiente",
    "checar ambiente",
    "diagnostico ambiente",
    "diagnostico completo",
}
_ROLLBACK_PHRASES = {
    "reverter evolucao",
    "rollback evolucao",
    "desfazer evolucao",
}
_EVO_HISTORY_PHRASES = {
    "historico evolucao",
    "snapshots evolucao",
    "backups evolucao",
}
_EVOLVE_RE = re.compile(r"^(?:evoluir|auto\s*evoluir|melhorar\s+jarvis)\s+(.+)$")
_OPEN_AGY_RE = re.compile(r"^abrir\s+antigravity(?:\s+para\s+melhorar|\s+no\s+modulo|\s+modulo)?\s+(.+)$")
_DELEGATE_EXT_RE = re.compile(r"^delegar\s+para\s+(antigravity|claude|maestri)\s+(.+)$")
_BOOT_INSTALL_PHRASES = {"instalar boot", "ativar boot", "iniciar com o windows"}
_BOOT_REMOVE_PHRASES = {"remover boot", "desativar boot", "nao iniciar com o windows"}
_BOOT_STATUS_PHRASES = {"status boot", "boot status"}
_TRIAGE_PHRASES = {
    "triagem",
    "triagem de emails",
    "triagem de mensagens",
    "triagem executiva",
    "checar emails",
    "verificar emails",
    "emails nao lidos",
}
_PRIVATE_OBS_PHRASES = {
    "ler observacoes privadas",
    "mostrar observacoes privadas",
    "ver observacoes privadas",
    "detalhes privados",
}

_RUN_MODULE_RE = re.compile(r"^(?:executar|rodar|rode)\s+(?:o\s+)?modulo\s+([a-z0-9_.-]+)(?:\s+(.+))?$")
_CREATE_MODULE_RE = re.compile(r"^(?:criar|gerar)\s+modulo\s+([a-z0-9+#]+)\s+([a-z0-9_-]+)\s*[|:]\s*(.+)$", re.DOTALL)
_SEND_EMAIL_RE = re.compile(r"^(?:enviar|mandar)\s+(?:um\s+)?e-?mail\s+(?:para\s+)?(.+)$", re.DOTALL)
_SEND_WHATSAPP_RE = re.compile(r"^(?:enviar|mandar)\s+(?:uma\s+mensagem\s+no\s+|no\s+)?whatsapp\s+(?:para\s+)?(.+)$", re.DOTALL)


class PolyglotAndConnectorsSkill(BaseSkill):
    name = "polyglot_evolution"
    description = "Execução poliglota, auto-evolução segura com rollback, doctor, boot e conectores de comunicação."
    priority = 27
    examples = (
        "jarvis doctor",
        "status poliglota",
        "executar modulo fast_sys_probe",
        "triagem",
        "enviar email destino@exemplo.com | Assunto | Mensagem",
        "enviar whatsapp 5575999999999 | Olá!",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _POLYGLOT_STATUS_PHRASES
            or text in _DOCTOR_PHRASES
            or text in _ROLLBACK_PHRASES
            or text in _EVO_HISTORY_PHRASES
            or text in _BOOT_INSTALL_PHRASES
            or text in _BOOT_REMOVE_PHRASES
            or text in _BOOT_STATUS_PHRASES
            or text in _TRIAGE_PHRASES
            or text in _PRIVATE_OBS_PHRASES
        ):
            return 0.98
        if (
            _RUN_MODULE_RE.match(text)
            or _CREATE_MODULE_RE.match(text)
            or _EVOLVE_RE.match(text)
            or _OPEN_AGY_RE.match(text)
            or _DELEGATE_EXT_RE.match(text)
            or _SEND_EMAIL_RE.match(text)
            or _SEND_WHATSAPP_RE.match(text)
        ):
            return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        uid = request.user_id
        ch = request.channel.value

        poly = getattr(context, "polyglot", None)
        doctor = getattr(context, "doctor", None)
        triage = getattr(context, "triage", None)
        email_conn = getattr(context, "email_connector", None)
        wa_conn = getattr(context, "whatsapp_connector", None)

        # 1) JARVIS Doctor
        if norm in _DOCTOR_PHRASES:
            if doctor is None:
                return ActionResult(success=False, message="Módulo Doctor não inicializado.")
            report = doctor.run_all()
            return ActionResult(
                success=True,
                message=doctor.format_report(report),
                data={"doctor": report},
            )

        # 2) Boot Windows
        if norm in _BOOT_STATUS_PHRASES:
            active = is_boot_autostart_installed()
            return ActionResult(
                success=True,
                message=(
                    "Inicialização automática no boot do Windows: ATIVA."
                    if active
                    else "Inicialização automática no boot do Windows: INATIVA (use 'instalar boot' ou 'python main.py --install-boot')."
                ),
                data={"boot_autostart": active},
            )
        if norm in _BOOT_INSTALL_PHRASES:
            ok, msg = install_windows_boot_autostart(context.config.base_dir)
            return ActionResult(success=ok, message=msg, data={"boot_autostart": ok})
        if norm in _BOOT_REMOVE_PHRASES:
            ok, msg = uninstall_windows_boot_autostart()
            return ActionResult(success=ok, message=msg, data={"boot_autostart": False})

        # 3) Triagem e Observações Privadas
        if norm in _TRIAGE_PHRASES:
            if triage is None:
                return ActionResult(success=False, message="Central de triagem não inicializada.")
            rep = triage.run_triage(include_private_details=False)
            return ActionResult(success=True, message=triage.format_summary(rep), data={"triage": rep})

        if norm in _PRIVATE_OBS_PHRASES:
            if triage is None:
                return ActionResult(success=False, message="Central de triagem não inicializada.")
            rep = triage.run_triage(include_private_details=True)
            obs = rep.get("private_observations") or []
            if not obs:
                return ActionResult(
                    success=True,
                    message="Nenhuma observação privada pendente no momento, Senhor.",
                    data={"triage": rep},
                )
            lines = ["Observações privadas autorizadas:"]
            lines.extend(f"  - {item}" for item in obs)
            return ActionResult(success=True, message="\n".join(lines), data={"triage": rep})

        # 4) Enviar E-mail (com confirmação em 2 etapas)
        if _SEND_EMAIL_RE.match(norm):
            if email_conn is None:
                return ActionResult(success=False, message="Conector de e-mail não inicializado.")
            tail = re.sub(r"^(?:enviar|mandar)\s+(?:um\s+)?e-?mail\s+(?:para\s+)?", "", raw, flags=re.IGNORECASE).strip()
            parts = [p.strip() for p in tail.split("|")]
            if len(parts) < 3:
                return ActionResult(
                    success=False,
                    message="Use o formato: enviar email destino@dominio.com | Assunto | Corpo da mensagem",
                )
            return email_conn.request_send_email(
                to_addr=parts[0],
                subject=parts[1],
                body="|".join(parts[2:]).strip(),
                user_id=uid,
                channel=ch,
            )

        # 5) Enviar WhatsApp (com confirmação em 2 etapas)
        if _SEND_WHATSAPP_RE.match(norm):
            if wa_conn is None:
                return ActionResult(success=False, message="Conector WhatsApp não inicializado.")
            tail = re.sub(
                r"^(?:enviar|mandar)\s+(?:uma\s+mensagem\s+no\s+|no\s+)?whatsapp\s+(?:para\s+)?",
                "",
                raw,
                flags=re.IGNORECASE,
            ).strip()
            if "|" not in tail:
                return ActionResult(
                    success=False,
                    message="Use o formato: enviar whatsapp 5575999999999 | Texto da mensagem",
                )
            phone, msg_text = (p.strip() for p in tail.split("|", 1))
            return wa_conn.request_send_message(phone=phone, text=msg_text, user_id=uid, channel=ch)

        # 5b) Auto-Evolução Segura v8.0 & Delegação Antigravity / Claude
        self_evo = getattr(context, "self_evolution", None)
        maestri = getattr(context, "maestri", None)

        if norm in _EVO_HISTORY_PHRASES:
            if self_evo is None:
                return ActionResult(success=False, message="Motor de auto-evolução não inicializado.")
            snaps = self_evo.list_snapshots(limit=10)
            if not snaps:
                return ActionResult(success=True, message="Nenhum snapshot de auto-evolução registrado em backups/evolution/ ainda.")
            lines = [f"Snapshots de auto-evolução ({len(snaps)}):"]
            for s in snaps:
                lines.append(
                    f"  - [{s.get('status', '?').upper()}] {s.get('snapshot_id')} → {s.get('relative_target')} ({s.get('reason', '')[:60]})"
                )
            return ActionResult(success=True, message="\n".join(lines), data={"snapshots": snaps})

        if _EVOLVE_RE.match(norm):
            if self_evo is None:
                return ActionResult(success=False, message="Motor de auto-evolução não inicializado.")
            goal_raw = re.sub(r"^(?:evoluir|auto\s*evoluir|melhorar\s+jarvis)\s+", "", raw, flags=re.IGNORECASE).strip()
            out = self_evo.evolve_goal(goal_raw, user_id=uid, channel=ch)
            return ActionResult(success=bool(out.get("ok")), message=str(out.get("message", "")), data=out)

        if _OPEN_AGY_RE.match(norm):
            if self_evo is None:
                return ActionResult(success=False, message="Motor de auto-evolução não inicializado.")
            mod_raw = re.sub(
                r"^abrir\s+antigravity(?:\s+para\s+melhorar|\s+no\s+m[óo]dulo|\s+m[óo]dulo)?\s+",
                "",
                raw,
                flags=re.IGNORECASE,
            ).strip()
            out = self_evo.open_antigravity_for_module(mod_raw)
            return ActionResult(success=bool(out.get("ok")), message=str(out.get("message", "")), data=out)

        if m_del := _DELEGATE_EXT_RE.match(norm):
            if maestri is None or not hasattr(maestri, "delegate_to_external_ai"):
                return ActionResult(success=False, message="Ponte de delegação externa não inicializada.")
            target_ai = m_del.group(1).strip()
            task_raw = re.sub(r"^delegar\s+para\s+\S+\s+", "", raw, flags=re.IGNORECASE).strip()
            out = maestri.delegate_to_external_ai(target=target_ai, prompt=task_raw, data_dir=context.config.data_dir)
            return ActionResult(success=bool(out.get("ok")), message=str(out.get("message", "")), data=out)

        # 6) Motor Poliglota & Auto-Evolução Segura
        if norm in _ROLLBACK_PHRASES:
            if self_evo is not None:
                ok_s, msg_s = self_evo.rollback_last()
                if ok_s:
                    return ActionResult(success=True, message=msg_s)
            if poly is None:
                return ActionResult(success=False, message="Motor poliglota não inicializado.")
            ok, msg = poly.rollback_last_evolution()
            return ActionResult(success=ok, message=msg)

        if poly is None:
            return ActionResult(success=False, message="Motor poliglota não inicializado.")

        if norm in _POLYGLOT_STATUS_PHRASES:
            runtimes = poly.detect_runtimes()
            modules = poly.list_modules()
            avail = [f"{k} ({v['mode']})" for k, v in runtimes.items() if v.get("available")]
            lines = [
                "Motor Poliglota & Auto-Aperfeiçoamento Seguro:",
                f"  - Linguagens prontas: {', '.join(avail)}",
                f"  - Módulos em modules/polyglot ({len(modules)}): "
                + (", ".join(m["name"] for m in modules) or "(nenhum)"),
                "Comandos: 'executar modulo fast_sys_probe', 'criar modulo typescript <nome> | <codigo>', 'reverter evolucao'.",
            ]
            data: dict[str, Any] = {"runtimes": runtimes, "modules": modules}
            if norm in {"abrir poliglota", "painel poliglota"}:
                data["ui_action"] = {"action": "switch_view", "view": "polyglot"}
            return ActionResult(success=True, message="\n".join(lines), data=data)

        if norm in _ROLLBACK_PHRASES:
            ok, msg = poly.rollback_last_evolution()
            return ActionResult(success=ok, message=msg)

        if match := _RUN_MODULE_RE.match(norm):
            mod_name = match.group(1).strip()
            extra = match.group(2).strip().split() if match.group(2) else []
            res = poly.run_module(mod_name, args=extra, user_id=uid, channel=ch)
            if res.success:
                out_txt = res.stdout or "(executado sem saída)"
                return ActionResult(
                    success=True,
                    message=f"Módulo poliglota '{mod_name}' ({res.language} via {res.runtime_used}):\n{out_txt}",
                    data=res.__dict__,
                )
            return ActionResult(
                success=False,
                message=f"Falha ao executar módulo '{mod_name}' ({res.language}): {res.stderr or res.stdout}",
                data=res.__dict__,
            )

        if _CREATE_MODULE_RE.match(norm):
            m_raw = re.match(
                r"^(?:criar|gerar)\s+m[oó]dulo\s+([a-zA-Z0-9+#]+)\s+([a-zA-Z0-9_-]+)\s*[|:]\s*(.+)$",
                raw,
                re.IGNORECASE | re.DOTALL,
            )
            if not m_raw:
                return ActionResult(
                    success=False,
                    message="Use o formato: criar modulo <linguagem> <nome> | <codigo>",
                )
            lang = m_raw.group(1).strip()
            name = m_raw.group(2).strip()
            code = m_raw.group(3).strip()
            ok, msg, path = poly.create_module(name=name, language=lang, code=code, user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data={"path": str(path) if path else ""})

        return ActionResult(success=False, message="Comando poliglota/conector não reconhecido.")
