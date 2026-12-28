"""Skill da Área de Cibersegurança integrada ao WSL (Blue Team Defesa + Red Team Educacional OWASP)."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from skills.base import BaseSkill

_OPEN_LAB_TRIGGERS = {
    "lab ciberseguranca",
    "abrir lab ciberseguranca",
    "abrir lab cyber",
    "ciberseguranca",
    "laboratorio ciberseguranca",
    "lab wsl",
}
_STATUS_TRIGGERS = {"status lab wsl", "status ciberseguranca", "status cyber lab"}
_BLUE_PORTS_TRIGGERS = {"blue team portas", "auditar portas locais", "portas locais abertas"}
_BLUE_LOGS_TRIGGERS = {"blue team logs", "blue team hardening", "auditoria blue team"}
_BLUE_HEADERS_RE = re.compile(r"^(?:blue\s+team\s+headers?|auditar\s+headers?)\s+(.+)$")
_BLUE_CODE_RE = re.compile(r"^(?:blue\s+team\s+codigo|auditar\s+codigo)\s+(.+)$")
_RED_LEARN_RE = re.compile(r"^(?:red\s+team(?:\s+owasp|\s+estudar|\s+aula)?|estudar\s+owasp|owasp)\s*(.*)$")


class CyberLabSkill(BaseSkill):
    name = "cyber_lab_wsl"
    description = "Laboratório ético de cibersegurança integrado ao WSL/Docker (Blue Team + OWASP Threat Modeling)."
    priority = 25
    examples = (
        "abrir lab cyber",
        "status lab wsl",
        "blue team portas",
        "blue team headers http://127.0.0.1:8765",
        "blue team hardening",
        "red team owasp injection",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _OPEN_LAB_TRIGGERS
            or text in _STATUS_TRIGGERS
            or text in _BLUE_PORTS_TRIGGERS
            or text in _BLUE_LOGS_TRIGGERS
        ):
            return 0.98
        if _BLUE_HEADERS_RE.match(text) or _BLUE_CODE_RE.match(text) or _RED_LEARN_RE.match(text):
            return 0.97
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        lab = getattr(context, "cyber_lab", None)
        if lab is None:
            return ActionResult(success=False, message="Motor de Laboratório de Cibersegurança não inicializado.")

        office = getattr(context, "office", None)

        if norm in _OPEN_LAB_TRIGGERS or norm in _STATUS_TRIGGERS:
            st = lab.environment_status()
            msg = (
                f"Lab Cibersegurança WSL — Trava: {st['guard_policy']}\n"
                f"• WSL: {'instalado' if st['wsl_installed'] else 'ausente'} "
                f"({', '.join(st['wsl_distros']) or 'sem distros listadas'})\n"
                f"• Docker: {'ONLINE' if st['docker_running'] else ('instalado/parado' if st['docker_installed'] else 'ausente')} "
                f"| Containers ativos: {len(st['containers'])}\n"
                "Comandos: 'blue team portas', 'blue team hardening', 'blue team headers http://127.0.0.1:8765', 'red team owasp injection'."
            )
            return ActionResult(
                success=True,
                message=msg,
                data={"environment": st, "ui_action": {"action": "switch_view", "view": "cyber-lab"}},
            )

        if norm in _BLUE_PORTS_TRIGGERS:
            if office:
                office.update_desk("blue_team", state="running", progress=60, goal="Auditoria de portas locais", detail="Inspecionando portas TCP locais...")
            rep = lab.audit_local_ports()
            if office:
                office.update_desk("blue_team", state="delivered", progress=100, detail=f"{rep['total_listening']} porta(s) auditada(s) ✓")
            top = ", ".join(f"{p['address']}:{p['port']}({p['process']})" for p in rep["ports"][:8]) or "nenhuma"
            return ActionResult(
                success=True,
                message=f"[Blue Team] {rep['total_listening']} porta(s) em escuta ({rep['exposed_non_loopback']} fora de loopback): {top}. {rep['recommendation']}",
                data=rep,
            )

        if norm in _BLUE_LOGS_TRIGGERS:
            if office:
                office.update_desk("blue_team", state="running", progress=60, goal="Auditoria logs & hardening", detail="Validando trilha SHA-256 e containers...")
            rep = lab.audit_logs_and_hardening()
            if office:
                office.update_desk("blue_team", state="delivered", progress=100, detail="Hardening auditado ✓")
            lines = ["[Blue Team] Auditoria de Logs & Hardening:"]
            for c in rep["checklist"]:
                lines.append(f"  [{c['status']}] {c['item']}: {c['detail']}")
            return ActionResult(success=True, message="\n".join(lines), data=rep)

        if m := _BLUE_HEADERS_RE.match(norm):
            raw_target = re.sub(r"^(?:blue\s+team\s+headers?|auditar\s+headers?)\s+", "", raw.strip(), flags=re.IGNORECASE).strip() or m.group(1)
            rep = lab.audit_local_http_headers(raw_target)
            return ActionResult(success=bool(rep.get("ok")), message=str(rep.get("message") or ""), data=rep)

        if m := _BLUE_CODE_RE.match(norm):
            raw_file = re.sub(r"^(?:blue\s+team\s+c[oó]digo|auditar\s+c[oó]digo)\s+", "", raw.strip(), flags=re.IGNORECASE).strip() or m.group(1)
            rep = lab.audit_static_code_hygiene(raw_file)
            return ActionResult(success=bool(rep.get("ok")), message=str(rep.get("message") or ""), data=rep)

        if m := _RED_LEARN_RE.match(norm):
            topic = (m.group(1) or "injection").strip() or "injection"
            if office:
                office.update_desk("red_team", state="running", progress=65, goal=f"OWASP Lab: {topic[:40]}", detail="Compilando guia conceitual e defesa...")
            rep = lab.get_red_team_lesson(topic=topic)
            if office:
                office.update_desk("red_team", state="delivered", progress=100, detail="Lição OWASP pronta ✓")
            if not rep.get("ok"):
                return ActionResult(success=False, message=str(rep.get("message") or ""), data=rep)
            lesson = rep["lesson"]
            msg = (
                f"[Red Team Educacional — {lesson['id']} {lesson['title']}]\n"
                f"• Como funciona: {lesson['how_it_happens']}\n"
                f"• Padrão vulnerável: {lesson['vulnerable_pattern']}\n"
                f"• Como se defender: {lesson['secure_pattern']}\n"
                f"• Detecção Blue Team: {lesson['blue_team_detection']}"
            )
            return ActionResult(success=True, message=msg, data=rep)

        return ActionResult(success=False, message="Comando do Lab de Cibersegurança não reconhecido.")
