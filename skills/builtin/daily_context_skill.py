"""Skill de contexto diário: clima, câmbio USD/BRL, notícias, status do sistema e briefing."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest, local_now
from skills.base import BaseSkill

_WEATHER_RE = re.compile(
    r"^(?:(?:me\s+(?:diz|diga|fala|fale|informe|mostra)\s+)?(?:qual\s+(?:e\s+)?(?:o|a)\s+|como\s+(?:esta|ta|anda|fica)\s+(?:o|a)\s+)?)?"
    r"(?:clima|tempo|temperatura|previsao(?:\s+do\s+tempo)?)"
    r"(?:\s+(?:hoje|agora|aqui|atual|no\s+momento))*"
    r"(?:\s+(?:em|de|para|no|na)\s+(.+?))?"
    r"(?:\s+(?:hoje|agora|aqui|atual|no\s+momento))*$"
)
_RAIN_QUERY_RE = re.compile(
    r"^(?:vai\s+chover|tem\s+previsao\s+de\s+chuva|esta\s+chovendo|chance\s+de\s+chuva)"
    r"(?:\s+(?:hoje|agora|aqui))*"
    r"(?:\s+(?:em|de|para|no|na)\s+(.+?))?"
    r"(?:\s+(?:hoje|agora|aqui))*$"
)
_NEWS_RE = re.compile(
    r"^(?:(?:quais\s+(?:sao\s+)?as\s+|me\s+(?:diz|diga|fala|fale|mostra)\s+as\s+)?)?"
    r"(?:noticias|manchetes|novidades)(?:\s+(?:de\s+hoje|atuais|recentes|do\s+dia))?"
    r"(?:\s+(?:sobre|de|em)\s+(.+))?$"
)
_FINANCE_WORD_RE = re.compile(r"\b(?:dolar|cotacao|cambio|usd|euro|eur|bitcoin|btc|eur/brl|usd/brl|btc/brl)\b")
_CONVERSATIONAL_FINANCE_BLOCK_RE = re.compile(
    r"\b(?:vale\s+a\s+pena|como\s+funciona|o\s+que\s+e|explica|explique|historia|biblia|investir|comprar|vender|devo|melhor|porque|por\s+que)\b"
)
_BRIEFING_TRIGGERS = {
    "resumo do dia",
    "briefing",
    "briefing matinal",
    "resumo matinal",
    "contexto diario",
    "meu dia",
    "resumo diario",
}
_STATUS_TRIGGERS = {
    "status",
    "status do sistema",
    "status do pc",
    "status pc",
    "saude do sistema",
    "diagnostico",
    "diagnostico do sistema",
}


class DailyContextSkill(BaseSkill):
    name = "daily_context"
    description = "Consulta clima, câmbio (USD/BRL, EUR/BRL), notícias, status do PC e briefing diário."
    priority = 30
    examples = (
        "resumo do dia",
        "clima em Curitiba",
        "cotação do dólar",
        "notícias sobre tecnologia",
        "status do sistema",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if text in _BRIEFING_TRIGGERS:
            return 0.96
        if text in _STATUS_TRIGGERS:
            return 0.94
        if _WEATHER_RE.match(text) or _RAIN_QUERY_RE.match(text):
            return 0.94
        if _NEWS_RE.match(text):
            return 0.92
        if _FINANCE_WORD_RE.search(text):
            if _CONVERSATIONAL_FINANCE_BLOCK_RE.search(text) and "cotacao" not in text and "quanto" not in text:
                return 0.0
            if len(text.split()) > 10 and "cotacao" not in text and "cambio" not in text:
                return 0.0
            return 0.90
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        text = request.normalized_text

        if text in _BRIEFING_TRIGGERS:
            return self._daily_briefing(context)

        if text in _STATUS_TRIGGERS:
            return self._system_status(context)

        if match := (_WEATHER_RE.match(text) or _RAIN_QUERY_RE.match(text)):
            city = match.group(1).strip().rstrip("?!") if match.group(1) else None
            # Remove advérbios temporais que não são nome de cidade
            if city and city.lower() in {"hoje", "agora", "aqui", "atual", "no momento", "amanha"}:
                city = None
            # Preserva capitalização e acentos originais quando houver cidade explícita
            if city:
                raw_tail = re.sub(
                    r"^.*?(?:previs[aã]o\s+do\s+tempo|previs[aã]o\s+de\s+chuva|chance\s+de\s+chuva|temperatura|clima|tempo|chover|chovendo)\s*",
                    "",
                    request.cleaned_text.strip(),
                    flags=re.IGNORECASE,
                )
                raw_city_m = re.search(
                    r"\b(?:em|para|no|na|de)\s+(.+?)(?:\s+(?:hoje|agora|aqui|atual))?[?!.]*$",
                    raw_tail or request.cleaned_text.strip(),
                    re.IGNORECASE,
                )
                if raw_city_m:
                    extracted = raw_city_m.group(1).strip().rstrip("?!.")
                    if extracted.lower() not in {"hoje", "agora", "aqui", "tempo", "chuva"}:
                        city = extracted
            return self._weather(context, city=city)

        if match := _NEWS_RE.match(text):
            topic = match.group(1).strip() if match.group(1) else None
            return self._news(context, topic=topic)

        if _FINANCE_WORD_RE.search(text):
            if re.search(r"\b(?:bitcoin|btc|btc/brl)\b", text):
                pair = "BTC-BRL"
            elif re.search(r"\b(?:euro|eur|eur/brl)\b", text):
                pair = "EUR-BRL"
            else:
                pair = "USD-BRL"
            return self._finance(context, pair=pair)

        return ActionResult(success=False, message="Consulta de contexto diário não identificada.")

    @staticmethod
    def _weather(context: Any, city: str | None = None) -> ActionResult:
        sensor = context.sensors["weather"]
        if not city and hasattr(context.config, "gods_eye") and context.config.gods_eye.focus_city:
            ge_cfg = context.config.gods_eye
            report, err = sensor.get_weather_by_coords(
                lat=ge_cfg.focus_lat,
                lon=ge_cfg.focus_lon,
                city=ge_cfg.focus_city,
                region=ge_cfg.focus_region,
                country=ge_cfg.focus_country,
            )
        else:
            report, err = sensor.get_weather(city=city)
        if err or report is None:
            return ActionResult(success=False, message=err or "Clima indisponível no momento.")

        location = ", ".join(part for part in (report.city, report.region, report.country) if part)
        extras = []
        if report.feels_like_c is not None:
            extras.append(f"sensação {report.feels_like_c:.1f}°C")
        if report.humidity_pct is not None:
            extras.append(f"umidade {report.humidity_pct}%")
        if report.wind_kmh is not None:
            extras.append(f"vento {report.wind_kmh:.0f} km/h")
        if report.cloud_cover_pct is not None:
            extras.append(f"nuvens {report.cloud_cover_pct}%")
        if report.rain_prob_pct is not None:
            extras.append(f"chance de chuva {report.rain_prob_pct}%")
        if report.temp_min_c is not None and report.temp_max_c is not None:
            extras.append(f"mín {report.temp_min_c:.1f}°C / máx {report.temp_max_c:.1f}°C")

        extra_str = f" ({', '.join(extras)})" if extras else ""
        return ActionResult(
            success=True,
            message=(
                f"Clima em {location}: {report.temperature_c:.1f}°C, {report.condition}{extra_str}. "
                f"[Fonte: {report.source}]"
            ),
            data={"weather": report.__dict__},
        )

    @staticmethod
    def _finance(context: Any, pair: str = "USD-BRL") -> ActionResult:
        sensor = context.sensors["finance"]
        quote, err = sensor.get_quote(pair=pair)
        if err or quote is None:
            return ActionResult(success=False, message=err or "Cotação indisponível no momento.")

        var_str = f" | variação: {quote.pct_change:+.2f}%" if quote.pct_change is not None else ""
        return ActionResult(
            success=True,
            message=(
                f"Cotação {quote.pair}: R$ {quote.bid:.4f}{var_str} "
                f"(atualizado: {quote.observed_at}, fonte: {quote.source})."
            ),
            data={"quote": quote.__dict__},
        )

    @staticmethod
    def _news(context: Any, topic: str | None = None) -> ActionResult:
        sensor = context.sensors["web_research"]
        items, err = sensor.fetch_headlines(topic=topic, limit=5)
        if err:
            return ActionResult(success=False, message=err)
        if not items:
            return ActionResult(success=True, message="Nenhuma manchete encontrada no momento.")

        header = f"Principais notícias sobre '{topic}':" if topic else "Principais manchetes do momento:"
        lines = [header]
        for idx, item in enumerate(items, start=1):
            lines.append(f"  {idx}. {item.title} [{item.source}]")
        return ActionResult(success=True, message="\n".join(lines), data={"count": len(items)})

    @staticmethod
    def _system_status(context: Any) -> ActionResult:
        snap = context.sensors["system"].collect()
        kb_status = context.knowledge_base.get_status(refresh=True)
        mem_stats = context.memory.get_stats()
        google = context.sensors.get("google")

        ram_str = (
            f"{snap.ram_used_gb:.1f}/{snap.ram_total_gb:.1f} GB ({snap.ram_percent:.0f}%)"
            if snap.ram_total_gb is not None and snap.ram_used_gb is not None and snap.ram_percent is not None
            else "indisponível (instale psutil para detalhes)"
        )
        cpu_str = f"{snap.cpu_percent:.0f}% ({snap.cpu_cores} núcleos)" if snap.cpu_percent is not None else f"{snap.cpu_cores} núcleos"

        lines = [
            f"Status do Sistema ({snap.observed_at}):",
            f"  - Host/SO: {snap.hostname} | {snap.os_info} | Python {snap.python_version}",
            f"  - CPU: {cpu_str} | RAM: {ram_str}",
            f"  - Disco local: {snap.disk_free_gb:.1f} GB livres de {snap.disk_total_gb:.1f} GB ({snap.disk_used_percent:.1f}% em uso)",
            f"  - Base de Conhecimento: {'HD externo conectado' if kb_status.using_external_drive else 'Fallback local'} ({kb_status.active_root})",
            f"  - Memória: {mem_stats['conversations']} turnos, {mem_stats['learnings']} aprendizados, {mem_stats['routine_items']} itens de rotina",
            f"  - Voz: {context.voice.status_summary()}",
        ]
        if google is not None:
            lines.append(f"  - Google Workspace: {'configurado' if google.is_configured() else 'pronto para configurar via .env'}")

        return ActionResult(success=True, message="\n".join(lines))

    def _daily_briefing(self, context: Any) -> ActionResult:
        now = local_now()
        title = context.config.assistant.user_title
        lines = [f"Briefing Diário para {title} — {now.strftime('%d/%m/%Y %H:%M')}:"]

        weather_res = self._weather(context)
        lines.append(f"  - {weather_res.message}")

        finance_res = self._finance(context, pair="USD-BRL")
        lines.append(f"  - {finance_res.message}")

        news_items, news_err = context.sensors["web_research"].fetch_headlines(limit=3)
        if not news_err and news_items:
            lines.append("  - Destaques de notícias:")
            for item in news_items:
                lines.append(f"      * {item.title} [{item.source}]")

        kb_status = context.knowledge_base.get_status(refresh=True)
        pending_txt = (
            f" ({kb_status.pending_sync_count} pendência(s) para sincronizar)"
            if kb_status.pending_sync_count
            else ""
        )
        storage_txt = (
            f"HD externo ativo{pending_txt}"
            if kb_status.using_external_drive
            else f"Fallback local ativo (HD externo desconectado){pending_txt}"
        )
        lines.append(f"  - Segundo Cérebro / HD: {storage_txt}")

        if context.spotify is not None:
            lines.append(f"  - {context.spotify.status_summary()}")

        google = context.sensors.get("google")
        if google is not None:
            if google.is_configured():
                events, g_err = google.list_upcoming_events(max_results=3)
                if not g_err and events:
                    lines.append("  - Próximos compromissos (Google Agenda):")
                    for ev in events:
                        lines.append(f"      * {ev.start_iso[:16].replace('T', ' ')} — {ev.summary}")
                else:
                    lines.append(f"  - Google Workspace: conectado ({g_err or 'agenda sem compromissos próximos'})")
                mails, m_err = google.list_unread_messages(max_results=3)
                if not m_err and mails:
                    lines.append(f"  - Gmail ({len(mails)} não lido(s) recente(s)):")
                    for m in mails:
                        lines.append(f"      * {m.subject} — {m.sender[:40]}")
            else:
                lines.append("  - Google Workspace (Agenda/Gmail/Drive): pronto para configurar no .env")

        routine_items = context.memory.list_routine()
        if routine_items:
            lines.append("  - Rotina cadastrada:")
            for item in routine_items[:6]:
                lines.append(f"      * {item.time_label} — {item.title}")
        else:
            lines.append("  - Rotina: nenhum item cadastrado (use 'adicionar rotina 08:00 Revisar tarefas').")

        return ActionResult(success=True, message="\n".join(lines))
