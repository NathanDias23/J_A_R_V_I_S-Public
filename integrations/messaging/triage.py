"""Central de Triagem Proativa (E-mail, Gmail, WhatsApp, Telegram, Agenda e Observações Privadas)."""

from __future__ import annotations

from typing import Any

from core.models import local_now


class CommunicationTriageHub:
    """Consolida triagem executiva para o Briefing Proativo respeitando privacidade."""

    def __init__(
        self,
        email_connector: Any,
        whatsapp_connector: Any,
        google_facade: Any,
        memory: Any,
        knowledge_base: Any,
        config: Any,
    ) -> None:
        self._email = email_connector
        self._whatsapp = whatsapp_connector
        self._google = google_facade
        self._memory = memory
        self._kb = knowledge_base
        self._config = config

    def run_triage(self, include_private_details: bool = False) -> dict[str, Any]:
        """Executa triagem rápida separando o que já foi tratado do que pede atenção/aprovação."""
        attention_emails: list[dict[str, Any]] = []
        consolidated_emails: list[dict[str, Any]] = []
        email_source = "standby"

        # 1) Tenta IMAP universal primeiro; depois Google Gmail OAuth se ativo
        if self._email is not None and self._email.is_imap_configured():
            email_source = "imap"
            items, err = self._email.triage_unread(limit=12)
            if not err:
                for it in items:
                    d = it.to_dict()
                    (attention_emails if it.needs_attention else consolidated_emails).append(d)
        elif self._google is not None and self._google.is_configured():
            email_source = "gmail_oauth"
            mails, err = self._google.list_unread_messages(max_results=8)
            if not err:
                for m in mails:
                    low = f"{m.subject} {m.snippet}".lower()
                    urgent = any(k in low for k in ("urgente", "fatura", "pagamento", "prazo", "vencimento", "alerta"))
                    d = {
                        "sender": m.sender,
                        "subject": m.subject,
                        "date": m.received_at,
                        "needs_attention": urgent,
                        "reason": "Prioridade detectada" if urgent else "Informativo",
                    }
                    (attention_emails if urgent else consolidated_emails).append(d)

        # 2) Agenda (Google Calendar + Rotina Local)
        agenda_items: list[dict[str, str]] = []
        if self._google is not None and self._google.is_configured():
            events, g_err = self._google.list_upcoming_events(max_results=5)
            if not g_err:
                for ev in events:
                    agenda_items.append(
                        {"time": ev.start_iso[11:16] if len(ev.start_iso) >= 16 else ev.start_iso[:10], "title": ev.summary, "source": "Google Agenda"}
                    )
        for item in self._memory.list_routine()[:8]:
            agenda_items.append({"time": item.time_label, "title": item.title, "source": "Rotina Local"})

        # 3) Observações sensíveis/privadas (só detalha mediante confirmação explícita!)
        private_observations: list[str] = []
        kb_st = self._kb.get_status(refresh=False)
        if kb_st.pending_sync_count > 0:
            private_observations.append(
                f"Há {kb_st.pending_sync_count} item(ns) no fallback local aguardando sincronização no HD externo."
            )
        learnings = self._memory.list_learnings(limit=5)
        for ln in learnings:
            if ln.category in {"decisao", "correcao"}:
                private_observations.append(f"[{ln.category}] {ln.content}")

        return {
            "generated_at": local_now().isoformat(timespec="seconds"),
            "email_source": email_source,
            "emails_total": len(attention_emails) + len(consolidated_emails),
            "emails_attention_count": len(attention_emails),
            "emails_attention": attention_emails if include_private_details else attention_emails[:3],
            "emails_consolidated_count": len(consolidated_emails),
            "agenda": agenda_items,
            "whatsapp_ready": bool(self._whatsapp and self._whatsapp.is_api_configured()),
            "telegram_ready": bool(self._config.integrations.telegram_bot_token),
            "private_observations_count": len(private_observations),
            "private_observations": private_observations if include_private_details else [],
            "requires_private_consent": len(private_observations) > 0 and not include_private_details,
        }

    @staticmethod
    def format_summary(triage: dict[str, Any]) -> str:
        lines = ["Triagem Executiva de Comunicações & Agenda:"]
        agenda = triage.get("agenda") or []
        if agenda:
            lines.append(f"  - Agenda ({len(agenda)} item(ns)):")
            for a in agenda[:5]:
                lines.append(f"      * {a['time']} — {a['title']} [{a['source']}]")
        else:
            lines.append("  - Agenda livre no momento, Senhor.")

        if triage.get("email_source") == "standby":
            lines.append("  - E-mails: conector em standby (defina EMAIL_IMAP_HOST ou GOOGLE_CREDENTIALS_PATH no .env).")
        else:
            att = triage.get("emails_attention") or []
            att_count = int(triage.get("emails_attention_count", len(att)))
            cons = triage.get("emails_consolidated_count", 0)
            lines.append(
                f"  - E-mails ({triage['email_source']}): {att_count} pede(m) sua atenção | {cons} já consolidado(s)."
            )
            for em in att[:3]:
                lines.append(f"      * [ATENÇÃO] {em['subject']} — {em['sender'][:45]}")

        priv_count = triage.get("private_observations_count", 0)
        if priv_count > 0:
            if triage.get("private_observations"):
                lines.append("  - Observações privadas liberadas:")
                for obs in triage["private_observations"]:
                    lines.append(f"      * {obs}")
            else:
                lines.append(
                    f"  - Há {priv_count} observação(ões) privada(s)/sensível(is) disponível(is). "
                    "Deseja ouvi-las? (diga 'ler observacoes privadas')"
                )
        return "\n".join(lines)
