"""Barramento de eventos interno thread-safe (Pub/Sub) para desacoplar o núcleo de UI, voz e logs."""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

from core.models import local_now

EventHandler = Callable[["Event"], None]


@dataclass(frozen=True)
class Event:
    """Evento estruturado trafegado entre módulos do JARVIS."""

    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    source: str = "core"
    timestamp: datetime = field(default_factory=local_now)


class EventBus:
    """Barramento Pub/Sub leve, thread-safe e com isolamento de falhas por subscriber."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[str, list[EventHandler]] = defaultdict(list)
        self._logger = logging.getLogger("jarvis.events")

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        """Inscreve um listener para um evento específico ou '*' (todos)."""
        with self._lock:
            if handler not in self._subscribers[event_name]:
                self._subscribers[event_name].append(handler)

    def unsubscribe(self, event_name: str, handler: EventHandler) -> None:
        """Remove um listener previamente inscrito."""
        with self._lock:
            handlers = self._subscribers.get(event_name)
            if handlers and handler in handlers:
                handlers.remove(handler)

    def publish(self, event: Event) -> None:
        """Dispara o evento para todos os listeners interessados sem deixar exceções propagarem."""
        with self._lock:
            named = list(self._subscribers.get(event.name, ()))
            wildcards = list(self._subscribers.get("*", ())) if event.name != "*" else []

        seen_ids: set[int] = set()
        for handler in (*named, *wildcards):
            hid = id(handler)
            if hid in seen_ids:
                continue
            seen_ids.add(hid)
            try:
                handler(event)
            except Exception as exc:  # noqa: BLE001 — isolamento de falhas no bus
                self._logger.exception(
                    "Erro no listener %s ao processar evento '%s': %s",
                    getattr(handler, "__name__", repr(handler)),
                    event.name,
                    exc,
                )
