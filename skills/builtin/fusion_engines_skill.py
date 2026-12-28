# SPDX-License-Identifier: Apache-2.0
# Integrates components derived/adapted from OpenJarvis and OpenUltron (Apache License 2.0).
# Modified for J.A.R.V.I.S. (2026): unified command skill under PermissionPolicy and Fortress guards.
"""Skill unificada dos motores plugáveis OpenJarvis Core e OpenUltron Engine."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from skills.base import BaseSkill

_OJ_STATUS = {
    "status openjarvis",
    "openjarvis status",
    "openjarvis",
    "eficiencia openjarvis",
    "telemetria openjarvis",
}
_OJ_ENABLE = {"ativar openjarvis", "ligar openjarvis", "habilitar openjarvis"}
_OJ_DISABLE = {"desativar openjarvis", "desligar openjarvis"}
_OJ_SKILLS = {"skills openjarvis", "catalogo openjarvis", "listar skills openjarvis"}
_OJ_PRESET_RE = re.compile(r"^(?:preset\s+openjarvis|openjarvis\s+preset)\s+([a-z0-9_-]+)$")
_OJ_TRACES_RE = re.compile(r"^(?:traces\s+openjarvis|openjarvis\s+traces)(?:\s+(.+))?$")
_OJ_CONDUCTOR_RE = re.compile(r"^(?:openjarvis|conductor(?:\s+dag)?)\s+(.+)$")

_OU_STATUS = {
    "status openultron",
    "openultron status",
    "status ultron",
    "ultron status",
    "openultron",
}
_OU_ENABLE = {"ativar openultron", "ligar openultron", "habilitar openultron", "ativar ultron"}
_OU_DISABLE = {"desativar openultron", "desligar openultron", "desativar ultron"}
_OU_ARM_PILOT = {"armar pilot", "ativar pilot", "ligar pilot", "ativar modo pilot"}
_OU_DISARM_PILOT = {"desarmar pilot", "desativar pilot", "desligar pilot", "parar pilot"}
_OU_ROUTINES_LIST = {"rotinas ultron", "listar rotinas ultron", "minhas rotinas ultron"}
_OU_ROUTINE_CREATE_RE = re.compile(
    r"^(?:criar\s+rotina\s+ultron|nova\s+rotina\s+ultron)\s+([^=:]+?)\s*(?:=|:)\s*(.+)$"
)
_OU_ROUTINE_WHEN_RE = re.compile(r"^quando\s+eu\s+disser\s+([^,:=]+?)\s*(?:,|faca|execute|->|=|:)\s*(.+)$")
_OU_ROUTINE_DEL_RE = re.compile(r"^(?:remover|apagar|deletar)\s+rotina\s+ultron\s+(.+)$")
_OU_PRIVACY_RE = re.compile(r"^(?:ultron\s+privacidade|scrub\s+ultron|privacidade\s+ultron)\s+(.+)$")
_OU_PILOT_RE = re.compile(r"^(?:(?:ultron|openultron)\s+pilot|modo\s+pilot|pilot)\s+(.+)$")


class FusionEnginesSkill(BaseSkill):
    """Controla OpenJarvis Core (Local-First/DAG/Traces/SKILL.md) e OpenUltron Engine (Pilot/PII/Rotinas)."""

    name = "fusion_engines"
    description = "Orquestra OpenJarvis Core (Conductor DAG, LoopGuard, TraceStore, SKILL.md) e OpenUltron Engine (Pilot, Privacy Scrubber, Rotinas Zero-LLM)."
    priority = 24
    examples = (
        "status openjarvis",
        "openjarvis analisar arquitetura de automacao",
        "preset openjarvis deep-research",
        "skills openjarvis",
        "status openultron",
        "pilot abrir calculadora",
        "criar rotina ultron modo foco = volume 30; abrir vscode",
        "ultron privacidade meu otp e 482913",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _OJ_STATUS
            or text in _OJ_ENABLE
            or text in _OJ_DISABLE
            or text in _OJ_SKILLS
            or text in _OU_STATUS
            or text in _OU_ENABLE
            or text in _OU_DISABLE
            or text in _OU_ARM_PILOT
            or text in _OU_DISARM_PILOT
            or text in _OU_ROUTINES_LIST
        ):
            return 0.99
        for pat in (
            _OJ_PRESET_RE,
            _OJ_TRACES_RE,
            _OJ_CONDUCTOR_RE,
            _OU_ROUTINE_CREATE_RE,
            _OU_ROUTINE_WHEN_RE,
            _OU_ROUTINE_DEL_RE,
            _OU_PRIVACY_RE,
            _OU_PILOT_RE,
        ):
            if pat.match(text):
                return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        uid = request.user_id
        ch = request.channel.value

        oj = getattr(context, "openjarvis", None)
        ou = getattr(context, "openultron", None)

        # ==================== OPENJARVIS CORE ====================
        if norm in _OJ_STATUS:
            if oj is None:
                return ActionResult(success=False, message="Adaptador OpenJarvis Core não inicializado.")
            st = oj.status_dict(probe_engines=True)
            eff = st["efficiency"]
            engines_up = ", ".join(st["online_local_engines"]) or "nenhum (fallback nuvem rápido)"
            return ActionResult(
                success=True,
                message=(
                    f"OpenJarvis Core: {'ATIVADO' if st['enabled'] else 'DESATIVADO'} | "
                    f"Preset={st['active_preset']} | Motores locais (127.0.0.1): {engines_up} | "
                    f"Catálogo SKILL.md={st['catalog_skills_count']} | "
                    f"Traces={eff['total_traces']} (local={eff['local_ratio_pct']}%, latência média={eff['avg_latency_ms']}ms, "
                    f"custo est.=${eff['estimated_cost_usd']:.4f}, {eff['tokens_per_joule']} tok/J)."
                ),
                data=st,
            )

        if norm in _OJ_ENABLE:
            if oj is None:
                return ActionResult(success=False, message="Adaptador OpenJarvis Core não inicializado.")
            ok, msg = oj.set_enabled(True, user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data=oj.status_dict())

        if norm in _OJ_DISABLE:
            if oj is None:
                return ActionResult(success=False, message="Adaptador OpenJarvis Core não inicializado.")
            ok, msg = oj.set_enabled(False, user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data=oj.status_dict())

        if norm in _OJ_SKILLS:
            if oj is None:
                return ActionResult(success=False, message="Adaptador OpenJarvis Core não inicializado.")
            skills = oj.skill_catalog.refresh()
            safe_skills = [s for s in skills if not s.security_flagged]
            if not safe_skills:
                return ActionResult(
                    success=True,
                    message="Nenhuma skill SKILL.md/.toml instalada em skills/openjarvis/. Adicione pastas com SKILL.md no padrão agentskills.io.",
                    data={"skills": []},
                )
            lines = [f"- {s.name} (v{s.version}): {s.description}" for s in safe_skills[:12]]
            return ActionResult(
                success=True,
                message=f"Catálogo OpenJarvis ({len(safe_skills)} skill(s) validadas pela Fortress):\n" + "\n".join(lines),
                data={"skills": [s.to_dict() for s in safe_skills]},
            )

        if m := _OJ_PRESET_RE.match(norm):
            if oj is None:
                return ActionResult(success=False, message="Adaptador OpenJarvis Core não inicializado.")
            ok, msg = oj.set_preset(m.group(1), user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data=oj.status_dict())

        if m := _OJ_TRACES_RE.match(norm):
            if oj is None:
                return ActionResult(success=False, message="Adaptador OpenJarvis Core não inicializado.")
            query = (m.group(1) or "").strip()
            rows = oj.trace_store.search(query, limit=6) if query else oj.trace_store.recent(limit=6)
            if not rows:
                return ActionResult(success=True, message="Nenhum trace registrado no OpenJarvis TraceStore ainda.", data={"traces": []})
            lines = [
                f"- [{r['trace_id']}] ({r['provider']}/{r['model']}, {r['latency_ms']}ms) {r['query'][:60]}"
                for r in rows
            ]
            return ActionResult(
                success=True,
                message=f"Traces OpenJarvis ({len(rows)} registro(s)):\n" + "\n".join(lines),
                data={"traces": rows},
            )

        if m := _OJ_CONDUCTOR_RE.match(norm):
            if oj is None:
                return ActionResult(success=False, message="Adaptador OpenJarvis Core não inicializado.")
            goal = re.sub(r"^(?:openjarvis|conductor(?:\s+dag)?)\s+", "", raw.strip(), flags=re.IGNORECASE).strip() or m.group(1)
            res = oj.run_conductor_plan(goal, user_id=uid, channel=ch)
            return ActionResult(success=bool(res.get("ok")), message=str(res.get("text", "")), data=res)

        # ==================== OPENULTRON ENGINE ====================
        if norm in _OU_STATUS:
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            st = ou.status_dict(probe_gateway=True)
            return ActionResult(
                success=True,
                message=(
                    f"OpenUltron Engine: {'ATIVADO' if st['enabled'] else 'DESATIVADO'} | "
                    f"Pilot={'ARMADO' if st['pilot_armed'] else 'standby'} (input real={'sim' if st['allow_desktop_input'] else 'simulação segura'}) | "
                    f"Escudo PII OWASP LLM02={'ativo' if st['privacy_scrubber_enabled'] else 'off'} | "
                    f"Rotinas Zero-LLM={st['routines_count']} | "
                    f"OmniRoute ({st['omniroute_url']}): {'ONLINE' if st['omniroute_online'] else 'offline'} | "
                    f"NVIDIA NIM: {'configurado' if st['nvidia_nim_configured'] else 'standby (.env)'}."
                ),
                data=st,
            )

        if norm in _OU_ENABLE:
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            ok, msg = ou.set_enabled(True, user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data=ou.status_dict())

        if norm in _OU_DISABLE:
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            ok, msg = ou.set_enabled(False, user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data=ou.status_dict())

        if norm in _OU_ARM_PILOT:
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            if not ou.enabled:
                return ActionResult(success=False, message="Ative o OpenUltron Engine primeiro ('ativar openultron').")
            ok, msg = ou.pilot.set_armed(True, user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data=ou.status_dict())

        if norm in _OU_DISARM_PILOT:
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            ok, msg = ou.pilot.set_armed(False, user_id=uid, channel=ch)
            return ActionResult(success=ok, message=msg, data=ou.status_dict())

        if norm in _OU_ROUTINES_LIST:
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            items = ou.routines.list_routines()
            if not items:
                return ActionResult(
                    success=True,
                    message="Nenhuma rotina Ultron cadastrada. Exemplo: 'criar rotina ultron modo foco = volume 30; abrir vscode'.",
                    data={"routines": []},
                )
            lines = [f"- '{r.trigger}' ({r.run_count}x): {' -> '.join(r.actions)}" for r in items]
            return ActionResult(
                success=True,
                message=f"Rotinas Zero-LLM OpenUltron ({len(items)}):\n" + "\n".join(lines),
                data={"routines": [r.to_dict() for r in items]},
            )

        for pat in (_OU_ROUTINE_CREATE_RE, _OU_ROUTINE_WHEN_RE):
            m = pat.match(norm)
            if m:
                if ou is None:
                    return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
                trig = m.group(1).strip()
                raw_actions = m.group(2).strip()
                actions = [a.strip() for a in re.split(r"\s*;\s*|\s+e\s+depois\s+", raw_actions) if a.strip()]
                ok, msg = ou.routines.register(trig, actions)
                return ActionResult(success=ok, message=msg, data={"trigger": trig, "actions": actions})

        if m := _OU_ROUTINE_DEL_RE.match(norm):
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            ok, msg = ou.routines.delete(m.group(1).strip())
            return ActionResult(success=ok, message=msg)

        if m := _OU_PRIVACY_RE.match(norm):
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            sample = re.sub(
                r"^(?:ultron\s+privacidade|scrub\s+ultron|privacidade\s+ultron)\s+",
                "",
                raw.strip(),
                flags=re.IGNORECASE,
            ).strip()
            cleaned, hits = ou.scrub_outbound(sample)
            return ActionResult(
                success=True,
                message=(
                    f"Escudo PII OWASP LLM02 ({len(hits)} item(ns) redigido(s): {', '.join(hits) or 'nenhum'}):\n{cleaned}"
                ),
                data={"cleaned": cleaned, "findings": hits},
            )

        if m := _OU_PILOT_RE.match(norm):
            if ou is None:
                return ActionResult(success=False, message="Adaptador OpenUltron Engine não inicializado.")
            goal = re.sub(
                r"^(?:(?:ultron|openultron)\s+pilot|modo\s+pilot|pilot)\s+",
                "",
                raw.strip(),
                flags=re.IGNORECASE,
            ).strip() or m.group(1)
            return ou.request_pilot_task(goal, user_id=uid, channel=ch)

        return ActionResult(success=False, message="Comando dos motores OpenJarvis/OpenUltron não reconhecido.")
