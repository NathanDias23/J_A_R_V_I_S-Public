"""Conector modular WhatsApp (Evolution API Docker, Meta Cloud API ou fallback WhatsApp Web)."""

from __future__ import annotations

import json
import logging
import re
import uuid
import webbrowser
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from core.config import IntegrationsConfig
from core.logging_config import AuditLogger
from core.models import ActionResult, PendingConfirmation


class WhatsAppConnector:
    """Integra WhatsApp via Evolution API (Docker), Meta Cloud API ou rascunho Web com confirmação."""

    def __init__(
        self,
        config: IntegrationsConfig,
        audit_logger: AuditLogger,
        dry_run: bool = False,
    ) -> None:
        self._config = config
        self._audit = audit_logger
        self._dry_run = dry_run
        self._logger = logging.getLogger("jarvis.integrations.whatsapp")

    def is_api_configured(self) -> bool:
        return bool(self._config.whatsapp_api_url and self._config.whatsapp_api_token)

    def status_dict(self) -> dict[str, Any]:
        return {
            "mode": self._config.whatsapp_mode,
            "api_configured": self.is_api_configured(),
            "instance": self._config.whatsapp_instance,
            "api_url": self._config.whatsapp_api_url,
        }

    def request_send_message(
        self,
        phone: str,
        text: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Prepara envio de mensagem WhatsApp exigindo confirmação explícita em 2 etapas."""
        digits = re.sub(r"[^\d]", "", phone)
        if len(digits) < 10:
            return ActionResult(
                success=False,
                message="Informe um número válido com DDD/país (ex.: 5575999999999).",
            )
        clean_text = text.strip()
        if not clean_text:
            return ActionResult(success=False, message="Informe o texto da mensagem a enviar.")

        def _execute_send() -> ActionResult:
            # 1) Evolution API (self-hosted via Docker) ou Meta Cloud API
            if self.is_api_configured():
                try:
                    if not self._dry_run:
                        if self._config.whatsapp_mode == "cloud_api" and self._config.whatsapp_phone_number_id:
                            url = f"{self._config.whatsapp_api_url}/{self._config.whatsapp_phone_number_id}/messages"
                            payload = {
                                "messaging_product": "whatsapp",
                                "to": digits,
                                "type": "text",
                                "text": {"body": clean_text},
                            }
                            headers = {
                                "Authorization": f"Bearer {self._config.whatsapp_api_token}",
                                "Content-Type": "application/json",
                            }
                        else:
                            # Evolution API v2 padrão
                            url = f"{self._config.whatsapp_api_url}/message/sendText/{self._config.whatsapp_instance}"
                            payload = {"number": digits, "text": clean_text}
                            headers = {
                                "apikey": self._config.whatsapp_api_token,
                                "Content-Type": "application/json",
                            }
                        req = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
                        with urlopen(req, timeout=12) as resp:  # noqa: S310
                            resp.read()
                    self._audit.record(
                        action="whatsapp_send",
                        target=digits,
                        status="dry_run" if self._dry_run else "success",
                        details=f"mode={self._config.whatsapp_mode} | msg={clean_text[:80]}",
                        user_id=user_id,
                        channel=channel,
                    )
                    return ActionResult(
                        success=True,
                        message=f"Mensagem WhatsApp enviada{' (simulação)' if self._dry_run else ''} para {digits}.",
                        audit_logged=True,
                    )
                except (HTTPError, URLError, OSError) as exc:
                    return ActionResult(success=False, message=f"Erro na API WhatsApp: {exc}")

            # 2) Fallback seguro: abre rascunho pronto no WhatsApp Web (usuário apenas confirma o envio)
            url = f"https://wa.me/{digits}?text={quote(clean_text)}"
            if not self._dry_run:
                webbrowser.open(url)
            self._audit.record(
                action="whatsapp_web_draft",
                target=digits,
                status="dry_run" if self._dry_run else "success",
                details="Rascunho aberto no WhatsApp Web.",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=f"Rascunho aberto no WhatsApp Web para {digits} (para envio direto via API, configure WHATSAPP_API_URL/TOKEN no .env).",
                data={"url": url},
                audit_logged=True,
            )

        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="whatsapp_send",
            target=digits,
            summary=f"Enviar WhatsApp para {digits}: '{clean_text[:60]}'",
            execute_callback=_execute_send,
        )
        return ActionResult(
            success=True,
            message=(
                f"Confirmação necessária: enviar mensagem WhatsApp para {digits}?\n"
                f"  - Texto: {clean_text[:180]}\n"
                "Responda 'sim' para confirmar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
        )
