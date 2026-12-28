"""Skill de controle e automação assistida via OpenMausBot sob PermissionPolicy e AuditLogger."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from skills.base import BaseSkill

_STATUS_TRIGGERS = {"status mausbot", "status openmausbot", "mausbot status", "openmausbot"}
_ENABLE_TRIGGERS = {"ativar mausbot", "ligar mausbot", "ativar openmausbot", "habilitar mausbot"}
_DISABLE_TRIGGERS = {"desativar mausbot", "desligar mausbot", "desativar openmausbot"}
_LAUNCH_TRIGGERS = {"abrir mausbot", "abrir openmausbot", "iniciar mausbot"}
_DISPATCH_RE = re.compile(r"^(?:mausbot|openmausbot)\s+(.+)$")


class MausBotSkill(BaseSkill):
    name = "mausbot_automation"
    description = "Automação assistida de desktop, mouse e fluxos via OpenMausBot com Approval Broker."
    priority = 25
    examples = (
        "status mausbot",
        "ativar mausbot",
        "desativar mausbot",
        "abrir mausbot",
        "mausbot organizar abas do projeto",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if text in _STATUS_TRIGGERS or text in _ENABLE_TRIGGERS or text in _DISABLE_TRIGGERS or text in _LAUNCH_TRIGGERS:
            return 0.98
        if _DISPATCH_RE.match(text):
            return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        mausbot = getattr(context, "mausbot", None)
        if mausbot is None:
            return ActionResult(success=False, message="Adaptador OpenMausBot não inicializado.")

        if norm in _STATUS_TRIGGERS:
            st = mausbot.status_dict()
            return ActionResult(
                success=True,
                message=(
                    f"OpenMausBot: {'ATIVADO' if st['enabled'] else 'DESATIVADO'} | "
                    f"Harness ({st['api_url']}): {'ONLINE' if st['harness_reachable'] else 'offline'} | "
                    f"App local: {'detectado' if st['app_installed'] else 'não instalado'} | "
                    f"Confirmação 2 etapas: {'obrigatória' if st['require_confirmation'] else 'direta'}."
                ),
                data=st,
            )

        if norm in _ENABLE_TRIGGERS:
            ok, msg = mausbot.set_enabled(True, user_id=request.user_id, channel=request.channel.value)
            return ActionResult(success=ok, message=msg, data=mausbot.status_dict())

        if norm in _DISABLE_TRIGGERS:
            ok, msg = mausbot.set_enabled(False, user_id=request.user_id, channel=request.channel.value)
            return ActionResult(success=ok, message=msg, data=mausbot.status_dict())

        if norm in _LAUNCH_TRIGGERS:
            ok, msg = mausbot.launch_app(user_id=request.user_id, channel=request.channel.value)
            return ActionResult(success=ok, message=msg, data=mausbot.status_dict())

        if m := _DISPATCH_RE.match(norm):
            goal = re.sub(r"^(?:mausbot|openmausbot)\s+", "", raw.strip(), flags=re.IGNORECASE).strip() or m.group(1)
            return mausbot.request_dispatch_task(
                goal=goal,
                user_id=request.user_id,
                channel=request.channel.value,
            )

        return ActionResult(success=False, message="Comando OpenMausBot não reconhecido.")
