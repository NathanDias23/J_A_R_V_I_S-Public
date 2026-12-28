"""Agendador Proativo Real (Lembretes com disparo no horário + Tarefas Recorrentes / Cron PT-BR)."""

from __future__ import annotations

import logging
import platform
import re
import shutil
import subprocess
import threading
from datetime import datetime, timedelta
from typing import Any, Callable

from core.events import Event, EventBus
from core.models import local_now
from core.router import normalize_text

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_WEEKDAYS_PT: dict[str, int] = {
    "segunda": 0,
    "segunda-feira": 0,
    "terca": 1,
    "terca-feira": 1,
    "quarta": 2,
    "quarta-feira": 2,
    "quinta": 3,
    "quinta-feira": 3,
    "sexta": 4,
    "sexta-feira": 4,
    "sabado": 5,
    "domingo": 6,
}

_REL_DURATION_RE = re.compile(
    r"(?:daqui\s+(?:a\s+)?|em\s+)(\d+)\s*(seg(?:undo)?s?|min(?:uto)?s?|h(?:ora)?s?|dias?)\b"
)
_ISO_DT_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?:[T\s]+(\d{1,2})[:h](\d{2}))?\b")
_BR_DT_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?:\s+(?:as\s+)?(\d{1,2})(?:[:h](\d{2}))?)?\b")
_TIME_RE = re.compile(r"\b(\d{1,2})(?:[:h](\d{2})|h)\b")
_EVERY_SPEC_RE = re.compile(
    r"^(?:every|a\s+cada|cada)\s+(\d+)\s*(seg(?:undo)?s?|s|min(?:uto)?s?|m|h(?:ora)?s?|h)\b"
)


def _extract_hm(norm_text: str, default_hour: int = 9, default_min: int = 0) -> tuple[int, int, bool]:
    m = _TIME_RE.search(norm_text)
    if not m:
        return default_hour, default_min, False
    hh = max(0, min(23, int(m.group(1))))
    mm = max(0, min(59, int(m.group(2) or 0)))
    return hh, mm, True


def parse_ptbr_due_datetime(due_label: str, now: datetime | None = None) -> datetime | None:
    """Converte expressões naturais PT-BR ('amanhã 13:00', 'daqui a 15 minutos', 'segunda 09:00') em datetime local."""
    ref = now or local_now()
    norm = normalize_text(due_label or "")
    if not norm:
        return None

    # 1) Duração relativa ("daqui a 15 minutos", "em 2 horas", "daqui 30 segundos")
    if m := _REL_DURATION_RE.search(norm):
        amount = max(1, int(m.group(1)))
        unit = m.group(2)
        if unit.startswith("seg"):
            return ref + timedelta(seconds=amount)
        if unit.startswith("min"):
            return ref + timedelta(minutes=amount)
        if unit.startswith("h"):
            return ref + timedelta(hours=amount)
        if unit.startswith("dia"):
            return ref + timedelta(days=amount)

    # 2) ISO explícito ("2026-12-21 14:30")
    if m := _ISO_DT_RE.search(due_label.strip()):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4)) if m.group(4) else 9
        mm = int(m.group(5)) if m.group(5) else 0
        try:
            return ref.replace(year=y, month=mo, day=d, hour=hh, minute=mm, second=0, microsecond=0)
        except ValueError:
            return None

    # 3) Data BR ("21/12 14:30" ou "21/12/2026 09:00")
    if m := _BR_DT_RE.search(norm):
        d, mo = int(m.group(1)), int(m.group(2))
        y_raw = m.group(3)
        y = int(y_raw) if y_raw else ref.year
        if y < 100:
            y += 2000
        hh = int(m.group(4)) if m.group(4) else 9
        mm = int(m.group(5)) if m.group(5) else 0
        try:
            return ref.replace(year=y, month=mo, day=d, hour=hh, minute=mm, second=0, microsecond=0)
        except ValueError:
            return None

    hh, mm, has_time = _extract_hm(norm, default_hour=9, default_min=0)

    # 4) Dias relativos ("hoje", "amanha", "depois de amanha")
    if "depois de amanha" in norm:
        target_day = ref + timedelta(days=2)
        return target_day.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if "amanha" in norm:
        target_day = ref + timedelta(days=1)
        return target_day.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if "hoje" in norm:
        if has_time:
            return ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
        return (ref + timedelta(hours=1)).replace(second=0, microsecond=0)

    # 5) Dias da semana ("segunda 09:00", "sexta 18h")
    for w_name, w_idx in _WEEKDAYS_PT.items():
        if re.search(rf"\b{re.escape(w_name)}\b", norm):
            days_ahead = (w_idx - ref.weekday()) % 7
            candidate = (ref + timedelta(days=days_ahead)).replace(hour=hh, minute=mm, second=0, microsecond=0)
            if candidate <= ref:
                candidate += timedelta(days=7)
            return candidate

    # 6) Somente horário ("14:30", "18h")
    if has_time:
        candidate = ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if candidate <= ref:
            candidate += timedelta(days=1)
        return candidate

    return None


def compute_next_schedule_run(schedule_spec: str, now: datetime | None = None) -> datetime | None:
    """Calcula a próxima execução de uma rotina recorrente ('todo dia 08:00', 'a cada 60 minutos', 'toda segunda 09:00')."""
    ref = now or local_now()
    norm = normalize_text(schedule_spec or "")
    if not norm:
        return None

    # 1) Intervalo periódico ("every 30 min", "a cada 60 minutos", "a cada 2 horas")
    if m := _EVERY_SPEC_RE.search(norm):
        amount = max(1, int(m.group(1)))
        unit = m.group(2)
        if unit.startswith("seg") or unit == "s":
            return ref + timedelta(seconds=max(10, amount))
        if unit.startswith("min") or unit == "m":
            return ref + timedelta(minutes=amount)
        if unit.startswith("h"):
            return ref + timedelta(hours=amount)

    hh, mm, has_time = _extract_hm(norm, default_hour=8, default_min=0)

    # 2) Semanal por dia da semana ("toda segunda 08:00", "sexta 17:00")
    for w_name, w_idx in _WEEKDAYS_PT.items():
        if re.search(rf"\b{re.escape(w_name)}\b", norm):
            days_ahead = (w_idx - ref.weekday()) % 7
            cand = (ref + timedelta(days=days_ahead)).replace(hour=hh, minute=mm, second=0, microsecond=0)
            if cand <= ref:
                cand += timedelta(days=7)
            return cand

    # 3) Diário ("todo dia 08:00", "daily 08:00", "diario 09:30")
    if any(k in norm for k in ("todo dia", "todos os dias", "diario", "daily")) or has_time:
        cand = ref.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= ref:
            cand += timedelta(days=1)
        return cand

    return None


def send_windows_toast(title: str, body: str, dry_run: bool = False) -> bool:
    """Dispara notificação nativa discreta no Windows (NotifyIcon BalloonTip sem dependências externas)."""
    if dry_run or platform.system().lower() != "windows":
        return False
    ps = shutil.which("powershell")
    if not ps:
        return False
    safe_title = title.replace("'", "''")[:90]
    safe_body = body.replace("'", "''").replace("\n", " ")[:220]
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$n = New-Object System.Windows.Forms.NotifyIcon; "
        "$n.Icon = [System.Drawing.SystemIcons]::Information; "
        "$n.BalloonTipIcon = 'Info'; "
        f"$n.BalloonTipTitle = '{safe_title}'; "
        f"$n.BalloonTipText = '{safe_body}'; "
        "$n.Visible = $true; "
        "$n.ShowBalloonTip(5000); "
        "Start-Sleep -Milliseconds 1200; "
        "$n.Dispose()"
    )
    try:
        subprocess.Popen(  # noqa: S603
            [ps, "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
        )
        return True
    except OSError:
        return False


class ProactiveScheduler:
    """Worker leve em background que dispara lembretes no horário exato e executa rotinas recorrentes."""

    def __init__(
        self,
        memory: Any,
        command_runner: Callable[[str], Any] | None = None,
        event_bus: EventBus | None = None,
        audit_logger: Any = None,
        voice: Any = None,
        poll_interval_seconds: float = 5.0,
        dry_run: bool = False,
    ) -> None:
        self._memory = memory
        self._command_runner = command_runner
        self._bus = event_bus
        self._audit = audit_logger
        self._voice = voice
        self._poll_interval = max(1.0, float(poll_interval_seconds))
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.core.scheduler")
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._running = False
        self._fired_reminders_count = 0
        self._fired_jobs_count = 0

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> bool:
        if self._running:
            return True
        self._stop_event.clear()
        self._running = True
        self._thread = threading.Thread(
            target=self._loop,
            daemon=True,
            name="jarvis-proactive-scheduler",
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self._poll_interval):
            try:
                self.check_once()
            except Exception as exc:  # noqa: BLE001
                self._logger.debug("Tick do agendador proativo encontrou erro não-crítico: %s", exc)

    def check_once(self, now: datetime | None = None) -> dict[str, Any]:
        """Verifica lembretes vencidos e tarefas agendadas (100% determinístico para testes)."""
        ref = now or local_now()
        now_iso = ref.isoformat(timespec="seconds")
        fired_reminders: list[dict[str, Any]] = []
        fired_jobs: list[dict[str, Any]] = []

        # 1) Lembretes vencidos
        if hasattr(self._memory, "get_due_reminders"):
            for rem in self._memory.get_due_reminders(now_iso):
                self._memory.mark_reminder_notified(rem["id"])
                self._fired_reminders_count += 1
                fired_reminders.append(rem)
                send_windows_toast(
                    "J.A.R.V.I.S. — Lembrete",
                    f"({rem['due_label']}) {rem['title']}",
                    dry_run=self._dry_run,
                )
                if self._bus is not None:
                    self._bus.publish(
                        Event(
                            name="reminder.due",
                            payload={
                                **rem,
                                "message": f"Lembrete agora ({rem['due_label']}): {rem['title']}",
                            },
                            source="scheduler",
                        )
                    )
                if self._audit is not None:
                    self._audit.record(
                        action="reminder_triggered",
                        target=f"#{rem['id']}",
                        status="notified",
                        details=f"{rem['due_label']} — {rem['title'][:120]}",
                        channel="scheduler",
                    )

        # 2) Tarefas recorrentes agendadas
        if hasattr(self._memory, "get_due_scheduled_jobs"):
            for job in self._memory.get_due_scheduled_jobs(now_iso):
                next_dt = compute_next_schedule_run(job["schedule_spec"], now=ref + timedelta(seconds=1))
                next_iso = next_dt.isoformat(timespec="seconds") if next_dt else ""
                self._memory.mark_scheduled_job_ran(job["id"], last_run_at=now_iso, next_run_at=next_iso)
                self._fired_jobs_count += 1

                result_summary = ""
                if self._command_runner is not None:
                    try:
                        out = self._command_runner(job["command_text"])
                        result_summary = str(getattr(out, "text", out))[:280]
                    except Exception as exc:  # noqa: BLE001
                        result_summary = f"Erro ao executar tarefa agendada: {exc}"

                payload = {
                    **job,
                    "last_run_at": now_iso,
                    "next_run_at": next_iso,
                    "result_summary": result_summary,
                }
                fired_jobs.append(payload)
                send_windows_toast(
                    f"J.A.R.V.I.S. — Rotina '{job['name']}'",
                    result_summary or f"Comando executado: {job['command_text']}",
                    dry_run=self._dry_run,
                )
                if self._bus is not None:
                    self._bus.publish(Event(name="scheduler.job_ran", payload=payload, source="scheduler"))
                if self._audit is not None:
                    self._audit.record(
                        action="scheduled_job_run",
                        target=job["name"],
                        status="success",
                        details=f"cmd={job['command_text'][:100]} next={next_iso}",
                        channel="scheduler",
                    )

        return {
            "checked_at": now_iso,
            "fired_reminders": fired_reminders,
            "fired_jobs": fired_jobs,
        }

    def status_dict(self) -> dict[str, Any]:
        jobs = self._memory.list_scheduled_jobs() if hasattr(self._memory, "list_scheduled_jobs") else []
        return {
            "running": self._running,
            "poll_interval_seconds": self._poll_interval,
            "scheduled_jobs_count": len(jobs),
            "active_jobs_count": sum(1 for j in jobs if j.get("enabled")),
            "fired_reminders_count": self._fired_reminders_count,
            "fired_jobs_count": self._fired_jobs_count,
        }
