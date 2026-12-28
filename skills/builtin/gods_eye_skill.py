"""Skill do módulo 'Olho de Deus': inteligência situacional global/regional e navegação automática no HUD."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from sensors.gods_eye import GodsEyeSensor
from skills.base import BaseSkill

_FULL_SCAN_TRIGGERS = {
    "olho de deus",
    "modo olho de deus",
    "ativar olho de deus",
    "abrir olho de deus",
    "entrar em modo olho de deus",
    "entrar no modo olho de deus",
    "entrar no olho de deus",
    "entra no modo olho de deus",
    "entra em modo olho de deus",
    "entra no olho de deus",
    "ir para olho de deus",
    "mostrar olho de deus",
    "radar global",
    "radar regional",
    "painel situacional",
    "inteligencia situacional",
    "varredura global",
    "gods eye",
}
_ENTER_GODS_EYE_RE = re.compile(
    r"^(?:(?:pode\s+|por\s+favor\s+)?(?:entrar|entra|entre|ativar|ativa|ative|abrir|abra|abre|ir|va|mudar|muda|mostrar|mostra|exibir|colocar|coloca|acionar|aciona)\s+)?"
    r"(?:(?:em|no|na|para\s+o|pro)\s+)?(?:modo\s+|aba\s+|painel\s+)?(?:olho\s+de\s+deus|radar\s+global|radar\s+situacional|gods?\s*eye)(?:\s+agora|\s+por\s+favor)?$"
)
_EXIT_GODS_EYE_RE = re.compile(
    r"^(?:(?:sair|sai|saia|fechar|fecha|feche|desativar|desativa)\s+(?:do\s+)?(?:modo\s+)?(?:olho\s+de\s+deus|radar)"
    r"|(?:voltar|volta|volte|ir|mudar|muda)\s+(?:para\s+o\s+|pro\s+|ao\s+)?(?:nucleo(?:\s+neural)?|inicio|chat|tela\s+principal|hud\s+principal))$"
)
_WIDGET_MODE_RE = re.compile(
    r"^(?:(?:entrar|entra|ativar|ativa|mudar|muda|colocar|coloca)\s+(?:em\s+|no\s+|para\s+)?(?:o\s+)?)?(?:modo\s+)?widget(?:\s+compacto)?$"
)
_EXPAND_HUD_RE = re.compile(
    r"^(?:expandir\s+hud|hud\s+completo|modo\s+completo|sair\s+do\s+(?:modo\s+)?widget|maximizar\s+hud)$"
)
_EVENTS_TRIGGERS = {
    "eventos naturais",
    "terremotos",
    "queimadas",
    "alertas naturais",
    "alertas globais",
    "radar clima",
    "radar de eventos",
}
_MARKET_TRIGGERS = {
    "mercado financeiro",
    "mercado",
    "como esta o mercado",
    "como esta o mercado hoje",
    "resumo de mercado",
    "bolsas",
    "bolsas mundiais",
    "como estao as bolsas",
    "ibovespa",
    "sp500",
    "s&p 500",
    "nasdaq",
    "watchlist",
    "meus ativos",
    "ativos",
}
_SPACE_TRIGGERS = {
    "espaco",
    "estacao espacial",
    "onde esta a iss",
    "iss",
    "satelites",
    "clima espacial",
    "infraestrutura",
    "status conectores",
}
_SAVE_SNAPSHOT_TRIGGERS = {
    "salvar snapshot olho de deus",
    "salvar olho de deus",
    "arquivar olho de deus",
    "salvar radar",
}
_CITY_RADAR_RE = re.compile(
    r"^(?:(?:entrar\s+(?:em|no)\s+(?:modo\s+)?)?(?:olho\s+de\s+deus|radar))\s+(?:em|de|para)\s+(.+)$"
)
_ADD_ASSET_RE = re.compile(
    r"^(?:adicionar|acompanhar|monitorar)\s+(?:ativo|acao|ticker)\s+([a-z0-9.^_-]+)(?:\s+(.+))?$"
)


class GodsEyeSkill(BaseSkill):
    name = "gods_eye"
    description = "Painel situacional 'Olho de Deus' com abertura automática no HUD, clima/eventos, bolsas, notícias e espaço."
    priority = 28
    examples = (
        "entrar em modo olho de deus",
        "olho de deus",
        "voltar para o núcleo",
        "modo widget",
        "mercado financeiro",
        "eventos naturais",
        "onde está a ISS",
        "adicionar ativo BBAS3.SA Banco do Brasil",
        "salvar snapshot olho de deus",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _FULL_SCAN_TRIGGERS
            or text in _EVENTS_TRIGGERS
            or text in _MARKET_TRIGGERS
            or text in _SPACE_TRIGGERS
            or text in _SAVE_SNAPSHOT_TRIGGERS
            or _ENTER_GODS_EYE_RE.match(text)
            or _EXIT_GODS_EYE_RE.match(text)
            or _WIDGET_MODE_RE.match(text)
            or _EXPAND_HUD_RE.match(text)
        ):
            return 0.98
        if _CITY_RADAR_RE.match(text) or _ADD_ASSET_RE.match(text):
            return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        title = context.config.assistant.user_title

        # Comandos diretos de navegação do HUD (funcionam por voz ou texto sem precisar clicar)
        if _EXIT_GODS_EYE_RE.match(norm):
            return ActionResult(
                success=True,
                message=f"Retornando ao Núcleo Neural principal, {title}.",
                data={"ui_action": {"action": "switch_view", "view": "core"}},
            )

        if _WIDGET_MODE_RE.match(norm):
            return ActionResult(
                success=True,
                message=f"Ativando modo Widget Compacto, {title}.",
                data={"ui_action": {"action": "set_mode", "mode": "widget"}},
            )

        if _EXPAND_HUD_RE.match(norm):
            return ActionResult(
                success=True,
                message=f"Expandindo o Neural HUD para tela completa, {title}.",
                data={"ui_action": {"action": "set_mode", "mode": "full"}},
            )

        sensor: GodsEyeSensor | None = context.sensors.get("gods_eye")
        if sensor is None:
            return ActionResult(success=False, message="Módulo Olho de Deus não inicializado.")

        if match := _ADD_ASSET_RE.match(norm):
            symbol = match.group(1).strip().upper()
            label = match.group(2).strip() if match.group(2) else ""
            if label:
                raw_parts = raw.strip().split()
                if len(raw_parts) >= 4:
                    label = " ".join(raw_parts[3:]).strip()
            ok, msg = sensor.add_watchlist_symbol(symbol=symbol, label=label)
            return ActionResult(success=ok, message=msg, data={"symbol": symbol})

        connectors = self._collect_connectors_summary(context)

        if norm in _SAVE_SNAPSHOT_TRIGGERS:
            snap = sensor.collect_snapshot(force_refresh=False, runtime_status=connectors)
            snap_path, kb_status = context.knowledge_base.save_snapshot("olho_de_deus", snap)
            dest = "HD externo" if kb_status.using_external_drive else "fallback local"
            return ActionResult(
                success=True,
                message=f"Snapshot do Olho de Deus arquivado no {dest}: {snap_path}",
                data={"snapshot_path": str(snap_path), "using_external": kb_status.using_external_drive},
            )

        if norm in _EVENTS_TRIGGERS:
            snap = sensor.collect_snapshot(layers=("weather_events",), runtime_status=connectors)
            return ActionResult(
                success=True,
                message=sensor.format_briefing_text(snap, focus_layer="weather_events"),
                data={"snapshot": snap},
            )

        if match := _CITY_RADAR_RE.match(norm):
            city = match.group(1).strip().rstrip("?!")
            stripped_raw = re.sub(
                r"^(?:(?:entrar\s+(?:em|no)\s+(?:modo\s+)?)?(?:olho\s+de\s+deus|radar))\s+(?:em|de|para)\s+",
                "",
                raw.strip(),
                flags=re.IGNORECASE,
            ).strip().rstrip("?!")
            if stripped_raw and stripped_raw.lower() != raw.strip().lower():
                city = stripped_raw
            snap = sensor.collect_snapshot(
                layers=("weather_events",),
                force_refresh=True,
                city_override=city,
                runtime_status=connectors,
            )
            return ActionResult(
                success=True,
                message=sensor.format_briefing_text(snap, focus_layer="weather_events"),
                data={
                    "snapshot": snap,
                    "ui_action": {"action": "switch_view", "view": "gods-eye", "city": city, "snapshot": snap},
                },
            )

        if norm in _MARKET_TRIGGERS:
            snap = sensor.collect_snapshot(layers=("market",), runtime_status=connectors)
            return ActionResult(
                success=True,
                message=sensor.format_briefing_text(snap, focus_layer="market"),
                data={"snapshot": snap},
            )

        if norm in _SPACE_TRIGGERS:
            snap = sensor.collect_snapshot(layers=("space_infra",), runtime_status=connectors)
            return ActionResult(
                success=True,
                message=sensor.format_briefing_text(snap, focus_layer="space_infra"),
                data={"snapshot": snap},
            )

        # Varredura completa + troca automática da tela do HUD para o Olho de Deus
        snap = sensor.collect_snapshot(runtime_status=connectors)
        return ActionResult(
            success=True,
            message=f"Modo Olho de Deus ativado, {title}.\n\n" + sensor.format_briefing_text(snap),
            data={
                "snapshot": snap,
                "ui_action": {"action": "switch_view", "view": "gods-eye", "snapshot": snap},
            },
        )

    @staticmethod
    def _collect_connectors_summary(context: Any) -> dict[str, str]:
        kb_st = context.knowledge_base.get_status(refresh=False)
        llm_txt = "off"
        if context.llm is not None:
            rep = context.llm.status_report()
            mode = rep.get("local_first_mode", "auto")
            llm_txt = f"{rep.get('provider', 'none')} ({mode})"
        google = context.sensors.get("google")
        return {
            "LLM": llm_txt,
            "HD Externo": "conectado" if kb_st.using_external_drive else "fallback local",
            "Spotify": "API" if (context.spotify and context.spotify.is_api_configured()) else "mídia local",
            "Google": "ativo" if (google and google.is_configured()) else "standby (.env)",
            "Voz": context.voice.tts_engine_name if context.voice else "none",
        }
