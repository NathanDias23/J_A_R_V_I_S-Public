"""Contratos de canais de interação (Terminal, Voz, Mensageria/Bots futuros)."""

from integrations.channels.contracts import ChannelAdapter, TelegramBotChannelStub
from integrations.channels.telegram_bot import TelegramBotChannel

__all__ = ["ChannelAdapter", "TelegramBotChannel", "TelegramBotChannelStub"]
