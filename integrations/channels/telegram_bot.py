"""Canal Telegram real em Python stdlib (long-polling HTTP) com whitelist estrita de chat_id."""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.config import IntegrationsConfig
from core.models import AssistantResponse, ChannelType
from core.security import redact_secrets
from core.version import user_agent
from integrations.channels.contracts import MessageCallback


class TelegramBotChannel:
    """Adaptador Telegram Bot API sem dependências externas, isolado por chat_id autorizado."""

    channel_type = ChannelType.TELEGRAM
    API_BASE = "https://api.telegram.org/bot{token}/{method}"

    def __init__(self, config: IntegrationsConfig, poll_timeout: int = 20) -> None:
        self._config = config
        self._poll_timeout = max(5, int(poll_timeout))
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset = 0
        self._logger = logging.getLogger("jarvis.integrations.telegram")

    def is_configured(self) -> bool:
        return bool(self._config.telegram_bot_token) and bool(self._config.telegram_allowed_chat_ids)

    def is_chat_authorized(self, chat_id: str) -> bool:
        if not self._config.telegram_allowed_chat_ids:
            return False
        return str(chat_id) in self._config.telegram_allowed_chat_ids

    def is_message_authorized(self, chat_id: str, sender_id: str, chat_type: str = "private") -> bool:
        """Valida chat_id e, em grupos, também exige que o remetente individual (from.id) esteja na whitelist."""
        if not self.is_chat_authorized(chat_id):
            return False
        if (chat_type or "private").lower() != "private":
            return self.is_chat_authorized(sender_id)
        return True

    def _api_call(self, method: str, payload: dict[str, Any] | None = None, timeout: int = 15) -> dict[str, Any] | None:
        url = self.API_BASE.format(token=self._config.telegram_bot_token, method=method)
        body = json.dumps(payload or {}).encode("utf-8")
        req = Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "User-Agent": user_agent("Telegram")},
            method="POST",
        )
        try:
            with urlopen(req, timeout=timeout) as resp:  # noqa: S310
                parsed = json.loads(resp.read().decode("utf-8", errors="replace"))
                return parsed if isinstance(parsed, dict) else None
        except (HTTPError, URLError, OSError, json.JSONDecodeError) as exc:
            self._logger.debug("Erro na API Telegram (%s): %s", method, redact_secrets(str(exc)))
            return None

    def send_output(self, user_id: str, response: AssistantResponse) -> None:
        """Entrega a resposta em blocos de até 4000 caracteres no chat Telegram."""
        if not self.is_configured():
            return
        text = (response.text or "").strip() or "(sem resposta)"
        for start in range(0, len(text), 4000):
            chunk = text[start : start + 4000]
            self._api_call("sendMessage", {"chat_id": user_id, "text": chunk})

    def _poll_loop(self, on_message: MessageCallback) -> None:
        self._logger.info("Bot Telegram JARVIS iniciado (long-polling).")
        while not self._stop_event.is_set():
            data = self._api_call(
                "getUpdates",
                {"offset": self._offset, "timeout": self._poll_timeout, "allowed_updates": ["message"]},
                timeout=self._poll_timeout + 8,
            )
            if not data or not data.get("ok"):
                time.sleep(2.5)
                continue

            for update in data.get("result") or []:
                if not isinstance(update, dict):
                    continue
                upd_id = int(update.get("update_id", 0))
                if upd_id >= self._offset:
                    self._offset = upd_id + 1

                msg = update.get("message") or {}
                if not isinstance(msg, dict):
                    continue
                chat = msg.get("chat") or {}
                sender = msg.get("from") or {}
                chat_id = str(chat.get("id") or "")
                sender_id = str(sender.get("id") or chat_id)
                chat_type = str(chat.get("type") or "private").lower()
                text = str(msg.get("text") or "").strip()
                if not chat_id or not text:
                    continue

                # Segurança reforçada: em grupos valida também sender_id; nunca vaza variáveis do .env a invasores!
                authorized = self.is_message_authorized(chat_id, sender_id, chat_type)
                if not authorized:
                    self._logger.warning(
                        "SECURITY: Mensagem bloqueada no Telegram (chat_id=%s sender_id=%s type=%s).",
                        chat_id,
                        sender_id,
                        chat_type,
                    )
                    continue

                try:
                    resp = on_message(text, ChannelType.TELEGRAM, f"tg_{sender_id}")
                    self.send_output(chat_id, resp)
                except Exception as exc:  # noqa: BLE001
                    self._logger.exception("Erro ao processar comando Telegram: %s", redact_secrets(str(exc)))
                    self._api_call(
                        "sendMessage",
                        {"chat_id": chat_id, "text": "Ocorreu um erro interno ao processar seu comando. Consulte o log local."},
                    )

    def start(self, on_message: MessageCallback) -> None:
        if not self.is_configured():
            raise RuntimeError(
                "Telegram não configurado. Defina TELEGRAM_BOT_TOKEN e TELEGRAM_ALLOWED_CHAT_IDS no .env."
            )
        self._stop_event.clear()
        print("JARVIS Telegram Bot ativo (pressione Ctrl+C para encerrar).")
        try:
            self._poll_loop(on_message)
        except KeyboardInterrupt:
            self.stop()

    def start_background(self, on_message: MessageCallback) -> bool:
        if not self.is_configured():
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._poll_loop, args=(on_message,), daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
