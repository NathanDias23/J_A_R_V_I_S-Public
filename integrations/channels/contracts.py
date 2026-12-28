"""Protocolos para múltiplos canais de interação desacoplados do orquestrador."""

from __future__ import annotations

from typing import Callable, Protocol

from core.config import IntegrationsConfig
from core.models import AssistantResponse, ChannelType

MessageCallback = Callable[[str, ChannelType, str], AssistantResponse]


class ChannelAdapter(Protocol):
    """Qualquer canal (terminal, voz, Telegram, WhatsApp, HTTP) implementa este contrato."""

    channel_type: ChannelType

    def start(self, on_message: MessageCallback) -> None:
        """Inicia o loop/escuta do canal encaminhando entradas para o orquestrador."""
        ...

    def send_output(self, user_id: str, response: AssistantResponse) -> None:
        """Entrega a resposta do JARVIS no canal de destino."""
        ...


class TelegramBotChannelStub:
    """Gancho arquitetural pronto para integração futura com Telegram Bot API."""

    channel_type = ChannelType.TELEGRAM

    def __init__(self, config: IntegrationsConfig) -> None:
        self._config = config

    def is_configured(self) -> bool:
        return bool(self._config.telegram_bot_token)

    def is_chat_authorized(self, chat_id: str) -> bool:
        if not self._config.telegram_allowed_chat_ids:
            return False
        return str(chat_id) in self._config.telegram_allowed_chat_ids

    def start(self, on_message: MessageCallback) -> None:
        if not self.is_configured():
            raise RuntimeError(
                "Telegram não configurado. Defina TELEGRAM_BOT_TOKEN e "
                "TELEGRAM_ALLOWED_CHAT_IDS no arquivo .env."
            )
        raise NotImplementedError(
            "Plugue aqui python-telegram-bot ou polling HTTP chamando "
            "on_message(text, ChannelType.TELEGRAM, chat_id) após validar is_chat_authorized(chat_id)."
        )

    def send_output(self, user_id: str, response: AssistantResponse) -> None:
        raise NotImplementedError("Envio via Telegram será ativado quando o adaptador for plugado.")
