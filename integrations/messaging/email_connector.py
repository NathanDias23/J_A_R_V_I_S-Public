"""Conector universal de E-mail (IMAP/SMTP stdlib) com triagem inteligente e envio em 2 etapas."""

from __future__ import annotations

import email
import imaplib
import logging
import smtplib
import ssl
import uuid
from dataclasses import dataclass
from email.header import decode_header
from email.message import EmailMessage
from typing import Any

from core.config import IntegrationsConfig
from core.logging_config import AuditLogger
from core.models import ActionResult, PendingConfirmation

_URGENT_KEYWORDS = (
    "urgente", "vencimento", "fatura", "pagamento", "boleto", "alerta", "seguranca",
    "segurança", "confirmacao", "confirmação", "prazo", "assembleia", "stripe", "banco",
    "pix", "entrevista", "reuniao", "reunião", "imediata", "bloqueio",
)


@dataclass(frozen=True)
class TriagedEmail:
    uid: str
    sender: str
    subject: str
    date: str
    needs_attention: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "sender": self.sender,
            "subject": self.subject,
            "date": self.date,
            "needs_attention": self.needs_attention,
            "reason": self.reason,
        }


def _decode_mime_header(raw_value: str | None) -> str:
    if not raw_value:
        return ""
    parts = decode_header(raw_value)
    decoded: list[str] = []
    for text, enc in parts:
        if isinstance(text, bytes):
            decoded.append(text.decode(enc or "utf-8", errors="replace"))
        else:
            decoded.append(str(text))
    return "".join(decoded).strip()


class EmailConnector:
    """Lê/triaga caixa de entrada via IMAP e envia e-mails via SMTP mediante confirmação explícita."""

    def __init__(
        self,
        config: IntegrationsConfig,
        audit_logger: AuditLogger,
        dry_run: bool = False,
    ) -> None:
        self._config = config
        self._audit = audit_logger
        self._dry_run = dry_run
        self._logger = logging.getLogger("jarvis.integrations.email")

    def is_imap_configured(self) -> bool:
        return bool(self._config.email_imap_host and self._config.email_address and self._config.email_password)

    def is_smtp_configured(self) -> bool:
        return bool(self._config.email_smtp_host and self._config.email_address and self._config.email_password)

    def triage_unread(self, limit: int = 12) -> tuple[list[TriagedEmail], str | None]:
        """Inspeciona cabeçalhos de e-mails não lidos e classifica o que pede atenção vs consolidado."""
        if not self.is_imap_configured():
            return [], "E-mail IMAP não configurado no .env (defina EMAIL_IMAP_HOST, EMAIL_ADDRESS e EMAIL_APP_PASSWORD)."

        try:
            tls_ctx = ssl.create_default_context()
            with imaplib.IMAP4_SSL(
                self._config.email_imap_host,
                self._config.email_imap_port,
                ssl_context=tls_ctx,
                timeout=10,
            ) as conn:
                conn.login(self._config.email_address, self._config.email_password)
                conn.select("INBOX", readonly=True)
                status, data = conn.search(None, "UNSEEN")
                if status != "OK" or not data or not data[0]:
                    return [], None
                ids = data[0].split()[-max(1, limit) :]
                items: list[TriagedEmail] = []
                for uid in reversed(ids):
                    st, msg_data = conn.fetch(uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                    if st != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                        continue
                    parsed = email.message_from_bytes(msg_data[0][1])
                    sender = _decode_mime_header(parsed.get("From"))[:80]
                    subject = _decode_mime_header(parsed.get("Subject")) or "(Sem assunto)"
                    date_str = _decode_mime_header(parsed.get("Date"))[:30]
                    low = f"{sender} {subject}".lower()
                    urgent = any(kw in low for kw in _URGENT_KEYWORDS)
                    items.append(
                        TriagedEmail(
                            uid=uid.decode("ascii", errors="ignore"),
                            sender=sender,
                            subject=subject,
                            date=date_str,
                            needs_attention=urgent,
                            reason="Palavra-chave prioritária/financeira" if urgent else "Informativo",
                        )
                    )
                return items, None
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro na triagem IMAP: %s", exc)
            return [], f"Falha ao conectar no servidor IMAP: {exc}"

    def request_send_email(
        self,
        to_addr: str,
        subject: str,
        body: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Exige confirmação explícita em 2 etapas antes de disparar qualquer e-mail real."""
        clean_to = to_addr.strip()
        if "@" not in clean_to:
            return ActionResult(success=False, message=f"Endereço de e-mail inválido: '{to_addr}'.")
        if not self.is_smtp_configured():
            return ActionResult(
                success=False,
                message="SMTP não configurado no .env. Defina EMAIL_SMTP_HOST, EMAIL_ADDRESS e EMAIL_APP_PASSWORD.",
            )

        def _execute_send() -> ActionResult:
            try:
                if not self._dry_run:
                    msg = EmailMessage()
                    msg["From"] = self._config.email_address
                    msg["To"] = clean_to
                    msg["Subject"] = subject.strip() or "(Sem assunto)"
                    msg.set_content(body.strip())
                    tls_ctx = ssl.create_default_context()
                    if int(self._config.email_smtp_port) == 465:
                        with smtplib.SMTP_SSL(
                            self._config.email_smtp_host,
                            self._config.email_smtp_port,
                            context=tls_ctx,
                            timeout=15,
                        ) as srv:
                            srv.login(self._config.email_address, self._config.email_password)
                            srv.send_message(msg)
                    else:
                        with smtplib.SMTP(self._config.email_smtp_host, self._config.email_smtp_port, timeout=15) as srv:
                            srv.starttls(context=tls_ctx)
                            srv.login(self._config.email_address, self._config.email_password)
                            srv.send_message(msg)
                self._audit.record(
                    action="send_email",
                    target=clean_to,
                    status="dry_run" if self._dry_run else "success",
                    details=f"Assunto: {subject[:80]}",
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(
                    success=True,
                    message=f"E-mail enviado{' (simulação)' if self._dry_run else ''} para {clean_to} (assunto: {subject}).",
                    audit_logged=True,
                )
            except Exception as exc:  # noqa: BLE001
                self._audit.record(
                    action="send_email",
                    target=clean_to,
                    status="error",
                    details=str(exc),
                    user_id=user_id,
                    channel=channel,
                )
                return ActionResult(success=False, message=f"Erro ao enviar e-mail: {exc}")

        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="send_email",
            target=clean_to,
            summary=f"Enviar e-mail para '{clean_to}' com assunto '{subject[:60]}'",
            execute_callback=_execute_send,
        )
        return ActionResult(
            success=True,
            message=(
                f"Confirmação necessária: enviar e-mail para {clean_to}\n"
                f"  - Assunto: {subject}\n"
                f"  - Prévia: {body[:180]}\n"
                "Responda 'sim' para enviar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
        )
