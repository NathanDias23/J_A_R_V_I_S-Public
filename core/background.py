"""Fila assíncrona de tarefas em background para manter o JARVIS veloz e responsivo."""

from __future__ import annotations

import logging
import threading
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

from core.events import Event, EventBus
from core.models import local_now


@dataclass
class BackgroundTaskRecord:
    task_id: str
    title: str
    category: str
    status: str  # queued | running | done | failed
    created_at: str
    started_at: str = ""
    finished_at: str = ""
    summary: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "title": self.title,
            "category": self.category,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "summary": self.summary,
            "error": self.error,
        }


class BackgroundTaskManager:
    """Executa operações pesadas (agentes, builds poliglotas, estudos profundos) sem travar a conversa."""

    def __init__(self, event_bus: EventBus | None = None, max_workers: int = 4) -> None:
        self._bus = event_bus
        self._pool = ThreadPoolExecutor(max_workers=max(2, max_workers), thread_name_prefix="jarvis-bg")
        self._lock = threading.Lock()
        self._tasks: dict[str, BackgroundTaskRecord] = {}
        self._order: deque[str] = deque(maxlen=40)
        self._logger = logging.getLogger("jarvis.core.background")

    def submit(
        self,
        title: str,
        fn: Callable[[], str],
        category: str = "general",
    ) -> BackgroundTaskRecord:
        task_id = uuid.uuid4().hex[:8]
        rec = BackgroundTaskRecord(
            task_id=task_id,
            title=title,
            category=category,
            status="queued",
            created_at=local_now().isoformat(timespec="seconds"),
        )
        with self._lock:
            self._tasks[task_id] = rec
            self._order.append(task_id)
        self._pool.submit(self._run_task, rec, fn)
        return rec

    def _run_task(self, rec: BackgroundTaskRecord, fn: Callable[[], str]) -> None:
        with self._lock:
            rec.status = "running"
            rec.started_at = local_now().isoformat(timespec="seconds")
        if self._bus is not None:
            self._bus.publish(Event(name="task.started", payload=rec.to_dict(), source="background"))
        try:
            summary = str(fn() or "Concluído.")
            with self._lock:
                rec.status = "done"
                rec.summary = summary[:600]
                rec.finished_at = local_now().isoformat(timespec="seconds")
            if self._bus is not None:
                self._bus.publish(Event(name="task.completed", payload=rec.to_dict(), source="background"))
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Tarefa background '%s' falhou: %s", rec.title, exc)
            with self._lock:
                rec.status = "failed"
                rec.error = str(exc)[:300]
                rec.finished_at = local_now().isoformat(timespec="seconds")
            if self._bus is not None:
                self._bus.publish(Event(name="task.failed", payload=rec.to_dict(), source="background"))

    def list_tasks(self, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(self._order)[-max(1, limit) :]
            return [self._tasks[tid].to_dict() for tid in reversed(ids) if tid in self._tasks]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for t in self._tasks.values() if t.status in {"queued", "running"})

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
