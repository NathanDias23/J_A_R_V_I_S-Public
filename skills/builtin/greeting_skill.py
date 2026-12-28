"""Skill de saudação, identidade, ajuda e consulta rápida à auditoria local."""

from __future__ import annotations

from typing import Any

from core.models import ActionResult, UserRequest, local_now
from skills.base import BaseSkill

_GREETINGS = {
    "oi",
    "ola",
    "bom dia",
    "boa tarde",
    "boa noite",
    "e ai",
    "fala",
    "tudo bem",
    "como vai",
    "estou aqui",
}
_PROACTIVE_BRIEFING_TRIGGERS = {
    "bom dia",
    "boa tarde",
    "boa noite",
    "briefing proativo",
    "meu briefing",
}
_HELP_TRIGGERS = {
    "ajuda",
    "help",
    "comandos",
    "menu",
    "o que voce faz",
    "o que voce pode fazer",
    "listar skills",
    "skills",
}
_IDENTITY_TRIGGERS = {
    "quem e voce",
    "qual seu nome",
    "se apresente",
    "identifique se",
}
_AUDIT_TRIGGERS = {
    "auditoria",
    "auditoria seguranca",
    "auditoria de seguranca",
    "verificar seguranca",
    "status seguranca",
    "log pc",
    "logs pc",
    "ultimas acoes",
    "acoes do pc",
}


class GreetingAndHelpSkill(BaseSkill):
    name = "greeting_help"
    description = "Ativação, apresentação, guia de comandos e consulta da auditoria do PC."
    priority = 10
    examples = (
        "JARVIS",
        "ajuda",
        "quem é você",
        "auditoria",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if text in _HELP_TRIGGERS or text.startswith("ajuda "):
            return 0.98
        if text in _AUDIT_TRIGGERS or text.startswith("auditoria "):
            return 0.96
        if text in _IDENTITY_TRIGGERS:
            return 0.95
        if text in _GREETINGS or text in _PROACTIVE_BRIEFING_TRIGGERS:
            return 0.91
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        text = request.normalized_text

        if text in _HELP_TRIGGERS or text.startswith("ajuda "):
            return self._build_help(context)

        if text in _AUDIT_TRIGGERS or text.startswith("auditoria "):
            return self._build_audit_report(context, include_security=("seguranca" in text))

        if text in _IDENTITY_TRIGGERS:
            name = context.config.assistant.name
            return ActionResult(
                success=True,
                message=(
                    f"Sou {name}, seu assistente pessoal local em arquitetura modular. "
                    "Opero controle autorizado do computador, memória contínua, base de "
                    "conhecimento em HD externo, sensores diários e pesquisa na web."
                ),
            )

        hour = local_now().hour
        if hour < 12:
            salutation = "Bom dia"
        elif hour < 18:
            salutation = "Boa tarde"
        else:
            salutation = "Boa noite"

        title = context.config.assistant.user_title
        wants_briefing = text in _PROACTIVE_BRIEFING_TRIGGERS and (
            text in {"briefing proativo", "meu briefing"}
            or getattr(context.config.daemon, "proactive_briefing_on_greeting", True)
        )
        if wants_briefing:
            briefing = build_proactive_briefing(context, salutation=salutation, include_private_details=False)
            return ActionResult(
                success=True,
                message=briefing["spoken_summary"],
                data={
                    "briefing": briefing,
                    "ui_action": {"action": "show_briefing", "briefing": briefing},
                },
            )

        return ActionResult(
            success=True,
            message=f"{salutation}, {title}. Sistemas operacionais e prontos. O que precisa agora?",
        )

    @staticmethod
    def _build_help(context: Any) -> ActionResult:
        lines = [
            "Comandos disponíveis no JARVIS (você pode prefixar com 'JARVIS, ...'):",
            "",
            "[Controle Local do PC, Saúde, Assumir Controle & Documentos]",
            "  - abrir <app> | abrir pasta <atalho/caminho> | abrir arquivo <caminho> | abrir site <url>",
            "  - assumir controle do pc | liberar controle | aumentar/diminuir/mutar volume",
            "  - listar pasta <atalho/caminho> | ler arquivo <caminho> | procurar arquivo <nome>",
            "  - criar pdf <titulo> | <conteudo> | criar documento documentos/nota.md | <conteudo>",
            "  - diagnostico pc | saude do pc | limpar temporarios (limpeza segura com confirmação)",
            "  - janelas abertas | focar/minimizar/maximizar/fechar janela <nome> | ver tela [pergunta]",
            "  - jarvis doctor | auditoria seguranca | status boot | instalar boot | remover boot",
            "  - listar apps | pastas permitidas | rotinas aprovadas | executar rotina <nome>",
            "  - excluir arquivo <caminho> | mover arquivo <origem> para <destino> (com confirmação)",
            "  - encerrar processo <nome> (com confirmação, processos críticos bloqueados)",
            "  - auditoria (exibe últimas ações registradas e verifica cadeia SHA-256)",
            "",
            "[Mentor Espiritual, Bíblia Sagrada & Mentoria do Dia a Dia]",
            "  - devocional do dia | versiculo do dia | proverbio do dia | planos de leitura biblica",
            "  - ler <livro cap:vers> (ex.: ler Salmos 23, Joao 3:16, 1 Corintios 13:4-7)",
            "  - o que a biblia diz sobre <tema> | oracao [sobre <tema>] | mentoria <desafio>",
            "  - salvar estudo biblico <tema ou passagem> (salva em D:\\JARVIS_KB\\study_notes\\biblia)",
            "",
            "[Agentes Especializados, Maestri & Motor Poliglota]",
            "  - listar agentes | criar agente <nome> | <especialidade> [| <instrucoes>]",
            "  - despachar agente <nome> <tarefa> [em segundo plano] | fila de tarefas",
            "  - status maestri | abrir maestri | sincronizar papeis maestri | maestri listar",
            "  - status poliglota | executar modulo fast_sys_probe | criar modulo <lang> <nome> | <codigo>",
            "  - reverter evolucao (restaura último backup automático)",
            "",
            "[Comunicações, Triagem & Briefing Proativo]",
            "  - bom dia / boa tarde / briefing proativo | triagem | ler observacoes privadas",
            "  - enviar email <dest> | <assunto> | <corpo> (com confirmação)",
            "  - enviar whatsapp <numero> | <mensagem> (com confirmação)",
            "",
            "[Olho de Deus (Radar Situacional Global & Regional)]",
            "  - olho de deus | radar em <cidade> | eventos naturais | terremotos | queimadas",
            "  - mercado financeiro | ibovespa | sp500 | nasdaq | adicionar ativo <TICKER>",
            "  - espaco | iss | clima espacial | salvar snapshot olho de deus",
            "",
            "[Contexto Diário, Mídia & Cérebro LLM Local-First]",
            "  - briefing matinal | resumo do dia | status do sistema | status ia",
            "  - modo economico | modo local | modo offline | modo nuvem | modo auto",
            "  - clima [em <cidade>] | cotacao [dolar|euro|bitcoin] | noticias [sobre <tema>]",
            "  - tocar musica | pausar musica | proxima musica | tocar <tema> no spotify",
            "  - pesquisar <assunto> | pesquisar e salvar <assunto> | salvar ultima pesquisa",
            "",
            "[Segundo Cérebro / HD Externo (Obsidian)]",
            "  - status hd | sincronizar hd | listar topicos | listar base",
            "  - consultar base <termo> | salvar nota <topico> | <titulo> | <conteudo>",
            "",
            "[Memória & Rotina]",
            "  - lembrar que <texto> | registrar decisao/habito/correcao <texto>",
            "  - definir preferencia <chave> = <valor> | remover preferencia <chave> | preferencias",
            "  - adicionar rotina <HH:MM> <atividade> | remover rotina <titulo> | minha rotina",
            "  - aprendizados | esquecer aprendizado <id/termo> | historico | buscar historico <termo>",
            "",
            "[Voz, Duas Palmas, Escuta Contínua & HUD]",
            "  - status voz | modo texto | modo hibrido | modo voz",
            "  - ativar/desativar duas palmas | ativar/desativar escuta continua | status palmas",
            "  - usar voz elevenlabs | usar voz fish audio | usar voz edge | usar voz windows | volume voz <0-100>",
            "",
            f"Skills ativas ({len(context.router.skills)}): "
            + ", ".join(s.name for s in context.router.skills),
        ]
        return ActionResult(success=True, message="\n".join(lines))

    @staticmethod
    def _build_audit_report(context: Any, include_security: bool = False) -> ActionResult:
        chain_ok, chained_count, integrity_msg = context.audit_logger.verify_integrity()
        integrity = {"ok": chain_ok, "chained": chained_count, "message": integrity_msg}
        records = context.audit_logger.recent(limit=10)
        lines: list[str] = []
        if include_security:
            lines.append("[Auditoria de Segurança Fortress — JARVIS]")
            lines.append(
                f"  - Cadeia criptográfica SHA-256 da auditoria: "
                f"{'ÍNTEGRA' if chain_ok else 'ALERTA DE ADULTERAÇÃO'} — {integrity_msg}"
            )
            doctor = getattr(context, "doctor", None)
            if doctor is not None and hasattr(doctor, "_check_security_posture"):
                sec_check = doctor._check_security_posture()
                st = getattr(sec_check, "status", "ok") if not isinstance(sec_check, dict) else sec_check.get("status", "ok")
                sm = getattr(sec_check, "detail", "") if not isinstance(sec_check, dict) else sec_check.get("detail", sec_check.get("summary", ""))
                lines.append(f"  - Postura de perímetro: [{st.upper()}] {sm}")
            lines.append(
                f"  - Modo de execução PC: {context.config.pc_control.execution_mode} | "
                f"Bind HUD: {context.config.ui.host}:{context.config.ui.port}"
            )
            lines.append(
                "  - Blindagens ativas: Anti-DNS-Rebinding, CSRF/Token 256-bit, CSP estrito, "
                "Rate-Limit, Redação de Segredos, Firewall Prompt-Injection e Bloqueio de Arquivos Sensíveis."
            )
            lines.append("")

        if not records:
            if not lines:
                return ActionResult(
                    success=True,
                    message="Nenhuma ação local do PC foi registrada na auditoria até o momento.",
                    data={"integrity": integrity, "records": []},
                )
            lines.append("Nenhuma ação local registrada na auditoria até o momento.")
            return ActionResult(success=True, message="\n".join(lines), data={"integrity": integrity, "records": []})

        lines.append(
            f"Últimas {len(records)} ação(ões) na trilha de auditoria ({context.audit_logger.audit_path.name} "
            f"| cadeia SHA-256: {'OK' if chain_ok else 'ALERTA'}):"
        )
        for rec in records:
            lines.append(
                f"  - [{rec.get('timestamp')}] {rec.get('action')} -> {rec.get('target')} "
                f"| status={rec.get('status')} | {rec.get('details')}"
            )
        return ActionResult(
            success=True,
            message="\n".join(lines),
            data={"records": records, "integrity": integrity},
        )


def build_proactive_briefing(
    context: Any,
    salutation: str | None = None,
    include_private_details: bool = False,
) -> dict[str, Any]:
    """Monta o pacote estruturado do Briefing Proativo (HUD v5.0 + voz concisa)."""
    now = local_now()
    if not salutation:
        salutation = "Bom dia" if now.hour < 12 else ("Boa tarde" if now.hour < 18 else "Boa noite")
    title = context.config.assistant.user_title

    # 1) Clima regional rápido (usa foco do Olho de Deus se disponível)
    weather_summary = ""
    weather_data: dict[str, Any] = {}
    try:
        ge_cfg = context.config.gods_eye
        w_rep, w_err = context.sensors["weather"].get_weather_by_coords(
            lat=ge_cfg.focus_lat,
            lon=ge_cfg.focus_lon,
            city=ge_cfg.focus_city,
            region=ge_cfg.focus_region,
            country=ge_cfg.focus_country,
        )
        if not w_err and w_rep is not None:
            wind_val = w_rep.wind_kmh if w_rep.wind_kmh is not None else 0.0
            weather_data = {
                "city": w_rep.city,
                "temperature_c": w_rep.temperature_c,
                "condition": w_rep.condition,
                "wind_kmh": w_rep.wind_kmh,
                "rain_prob": w_rep.rain_prob_pct,
            }
            weather_summary = (
                f"{w_rep.city}: {w_rep.temperature_c:.0f}°C ({w_rep.condition}), "
                f"vento {wind_val:.0f} km/h."
            )
    except Exception:  # noqa: BLE001
        pass

    # 2) Triagem de Agenda, E-mails e Observações Privadas
    triage_data: dict[str, Any] = {}
    triage_hub = getattr(context, "triage", None)
    if triage_hub is not None:
        try:
            triage_data = triage_hub.run_triage(include_private_details=include_private_details)
        except Exception:  # noqa: BLE001
            triage_data = {}

    # 3) Câmbio rápido USD-BRL
    usd_text = ""
    try:
        q, q_err = context.sensors["finance"].get_quote("USD-BRL")
        if not q_err and q is not None:
            pct_str = f" ({q.pct_change:+.2f}%)" if q.pct_change is not None else ""
            usd_text = f"Dólar a R$ {q.bid:.2f}{pct_str}"
    except Exception:  # noqa: BLE001
        pass

    # 4) Manchetes curtas (top 3)
    headlines: list[dict[str, str]] = []
    try:
        items, n_err = context.sensors["web_research"].fetch_headlines(topic=None, limit=3)
        if not n_err:
            headlines = [{"title": i.title, "source": i.source} for i in items]
    except Exception:  # noqa: BLE001
        pass

    # 5) Palavra & Sabedoria do Dia (Bíblia Sagrada — instantâneo/offline)
    daily_wisdom: dict[str, str] = {}
    bible_svc = context.sensors.get("bible")
    if bible_svc is not None:
        try:
            dev = bible_svc.get_daily_devotional(now.date())
            daily_wisdom = {
                "theme": dev.theme,
                "reference": dev.reference,
                "verse": dev.verse_text,
                "practice": dev.daily_action,
            }
        except Exception:  # noqa: BLE001
            daily_wisdom = {}

    agenda = triage_data.get("agenda") or []
    att_emails = triage_data.get("emails_attention") or []
    cons_emails = int(triage_data.get("emails_consolidated_count") or 0)
    priv_count = int(triage_data.get("private_observations_count") or 0)
    priv_obs = triage_data.get("private_observations") or []

    # Monta resposta verbal/texto clara e objetiva (zero enrolação)
    lines = [f"{salutation}, {title}. Aqui está seu Briefing Proativo ({now.strftime('%H:%M')}):"]
    if weather_summary:
        lines.append(f"  - Clima: {weather_summary}")
    if agenda:
        lines.append(f"  - Agenda ({len(agenda)}): " + "; ".join(f"{a['time']} {a['title']}" for a in agenda[:3]))
    else:
        lines.append("  - Agenda: sem compromissos pendentes registrados.")

    if triage_data.get("email_source", "standby") == "standby":
        lines.append("  - Triagem: conector de e-mail em standby (configure IMAP ou Gmail no .env quando quiser).")
    else:
        lines.append(
            f"  - Triagem de E-mails: {len(att_emails)} pede(m) atenção | {cons_emails} já consolidado(s)."
        )
        for em in att_emails[:2]:
            lines.append(f"      * {em['subject']} ({em['sender'][:35]})")

    if usd_text:
        lines.append(f"  - Mercado: {usd_text}.")
    if headlines:
        lines.append("  - Principais manchetes:")
        for h in headlines[:2]:
            lines.append(f"      * {h['title']} ({h['source']})")
    if daily_wisdom:
        lines.append(
            f"  - Palavra do Dia ({daily_wisdom['reference']}): \"{daily_wisdom['verse']}\""
        )

    # 6) Lembretes pendentes e resumo de negócios/projetos (v8.0)
    pending_rems = (
        context.memory.list_reminders(status="pending", limit=4)
        if hasattr(context.memory, "list_reminders")
        else []
    )
    if pending_rems:
        lines.append(
            f"  - Lembretes ({len(pending_rems)}): "
            + "; ".join(f"{r['due_label']} {r['title']}" for r in pending_rems[:3])
        )
    biz = getattr(context, "business", None)
    biz_summary = biz.summary() if biz is not None else {}
    rev_info = biz_summary.get("revenue") or {}
    if rev_info.get("projects_count", 0) > 0:
        lines.append(
            f"  - Negócios: {rev_info['projects_count']} projeto(s) ativo(s) | "
            f"receita consolidada R$ {rev_info.get('combined_revenue_brl', 0.0):.2f}."
        )

    if priv_count > 0:
        if include_private_details and priv_obs:
            lines.append("  - Observações privadas:")
            for o in priv_obs:
                lines.append(f"      * {o}")
        else:
            lines.append(
                f"  - Privacidade: há {priv_count} observação(ões) privada(s) disponível(is). "
                "Deseja que eu as leia? (diga 'ler observacoes privadas')"
            )

    lines.append(f"Deseja que eu leia sua agenda completa ou coloque sua playlist no Spotify agora, {title}?")

    return {
        "salutation": salutation,
        "time": now.strftime("%H:%M"),
        "weather": weather_data,
        "weather_summary": weather_summary or "Clima indisponível offline.",
        "usd_text": usd_text or "Câmbio offline.",
        "agenda": agenda,
        "reminders": pending_rems,
        "business": biz_summary,
        "quick_actions": [
            {"label": "📅 Ler Agenda", "cmd": "minha agenda google"},
            {"label": "🎵 Tocar Spotify", "cmd": "tocar musica"},
            {"label": "⚡ Radar Afiliados", "cmd": "radar de ofertas tecnologia"},
            {"label": "🏢 Escritório Vivo", "cmd": "escritorio de agentes"},
        ],
        "email_source": triage_data.get("email_source", "standby"),
        "emails_attention": att_emails,
        "emails_consolidated_count": cons_emails,
        "headlines": headlines,
        "daily_wisdom": daily_wisdom,
        "private_observations_count": priv_count,
        "private_observations": priv_obs,
        "requires_private_consent": priv_count > 0 and not include_private_details,
        "spoken_summary": "\n".join(lines),
    }
