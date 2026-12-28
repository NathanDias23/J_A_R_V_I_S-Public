"""Sensor de telemetria local do sistema (CPU, RAM, disco e ambiente)."""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from core.models import local_now


class _FileTime(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]


def _filetime_to_int(ft: _FileTime) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


@dataclass(frozen=True)
class SystemSnapshot:
    """Retrato instantâneo dos recursos do computador."""

    hostname: str
    os_info: str
    python_version: str
    cpu_cores: int
    cpu_percent: float | None
    ram_total_gb: float | None
    ram_used_gb: float | None
    ram_percent: float | None
    disk_total_gb: float
    disk_free_gb: float
    disk_used_percent: float
    observed_at: str
    uptime_hours: float | None = None
    battery_percent: int | None = None
    battery_plugged: bool | None = None
    network_ping_ms: int | None = None


class SystemStatusSensor:
    """Coleta métricas locais do PC usando psutil (se instalado) ou APIs nativas."""

    def __init__(self, disk_path: Path | None = None) -> None:
        self._disk_path = disk_path or Path.cwd()
        self._last_ping: tuple[float, int | None] | None = None
        self._ping_in_flight = False
        self._ping_lock = threading.Lock()
        # Inicializa leitura não-bloqueante do psutil para evitar sleeps de 50ms em cada coleta
        try:
            import psutil  # type: ignore[import-not-found]

            psutil.cpu_percent(interval=None)
        except ImportError:
            pass

    def collect(self) -> SystemSnapshot:
        cpu_percent: float | None = None
        ram_total_gb: float | None = None
        ram_used_gb: float | None = None
        ram_percent: float | None = None
        battery_percent: int | None = None
        battery_plugged: bool | None = None

        try:
            import psutil  # type: ignore[import-not-found]

            cpu_percent = float(psutil.cpu_percent(interval=None))
            mem = psutil.virtual_memory()
            ram_total_gb = round(mem.total / (1024**3), 2)
            ram_used_gb = round(mem.used / (1024**3), 2)
            ram_percent = float(mem.percent)
            batt = psutil.sensors_battery()
            if batt is not None:
                battery_percent = int(round(batt.percent))
                battery_plugged = bool(batt.power_plugged)
        except ImportError:
            cpu_percent = self._windows_cpu_fallback()
            ram_total_gb, ram_used_gb, ram_percent = self._windows_ram_fallback()

        uptime_hours = self._windows_uptime_hours()
        ping_ms = self._measure_ping_cached()

        usage = shutil.disk_usage(self._disk_path)
        gb = 1024**3
        disk_total_gb = round(usage.total / gb, 2)
        disk_free_gb = round(usage.free / gb, 2)
        disk_used_percent = round((usage.used / usage.total) * 100, 1) if usage.total else 0.0

        return SystemSnapshot(
            hostname=socket.gethostname(),
            os_info=f"{platform.system()} {platform.release()} ({platform.machine()})",
            python_version=platform.python_version(),
            cpu_cores=os.cpu_count() or 1,
            cpu_percent=cpu_percent,
            ram_total_gb=ram_total_gb,
            ram_used_gb=ram_used_gb,
            ram_percent=ram_percent,
            disk_total_gb=disk_total_gb,
            disk_free_gb=disk_free_gb,
            disk_used_percent=disk_used_percent,
            observed_at=local_now().strftime("%Y-%m-%d %H:%M:%S"),
            uptime_hours=uptime_hours,
            battery_percent=battery_percent,
            battery_plugged=battery_plugged,
            network_ping_ms=ping_ms,
        )

    def _measure_ping_cached(self, ttl_seconds: float = 60.0) -> int | None:
        """Retorna latência em cache sem bloquear o servidor; atualiza em thread de fundo."""
        now = time.monotonic()
        with self._ping_lock:
            cached_val = self._last_ping[1] if self._last_ping is not None else None
            stale = self._last_ping is None or (now - self._last_ping[0]) >= ttl_seconds
            if stale and not self._ping_in_flight:
                self._ping_in_flight = True
                threading.Thread(target=self._refresh_ping_bg, daemon=True, name="jarvis-ping").start()
            return cached_val

    def _refresh_ping_bg(self) -> None:
        t0 = time.perf_counter()
        ms: int | None = None
        try:
            with socket.create_connection(("1.1.1.1", 443), timeout=1.2):
                ms = max(1, int(round((time.perf_counter() - t0) * 1000)))
        except OSError:
            ms = None
        with self._ping_lock:
            self._last_ping = (time.monotonic(), ms)
            self._ping_in_flight = False

    @staticmethod
    def _windows_cpu_fallback(sample_seconds: float = 0.08) -> float | None:
        if platform.system().lower() != "windows":
            return None
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            idle1, kern1, user1 = _FileTime(), _FileTime(), _FileTime()
            idle2, kern2, user2 = _FileTime(), _FileTime(), _FileTime()
            if not k32.GetSystemTimes(ctypes.byref(idle1), ctypes.byref(kern1), ctypes.byref(user1)):
                return None
            time.sleep(sample_seconds)
            if not k32.GetSystemTimes(ctypes.byref(idle2), ctypes.byref(kern2), ctypes.byref(user2)):
                return None
            d_idle = _filetime_to_int(idle2) - _filetime_to_int(idle1)
            d_kern = _filetime_to_int(kern2) - _filetime_to_int(kern1)
            d_user = _filetime_to_int(user2) - _filetime_to_int(user1)
            total = d_kern + d_user
            if total <= 0:
                return 0.0
            busy = max(0, total - d_idle)
            return round(min(100.0, (busy / total) * 100.0), 1)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _windows_uptime_hours() -> float | None:
        if platform.system().lower() != "windows":
            return None
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            k32.GetTickCount64.restype = ctypes.c_ulonglong
            ms = int(k32.GetTickCount64())
            return round(ms / 3_600_000.0, 2)
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _windows_ram_fallback() -> tuple[float | None, float | None, float | None]:
        if platform.system().lower() != "windows":
            return None, None, None
        try:
            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                gb = 1024**3
                total = round(stat.ullTotalPhys / gb, 2)
                avail = round(stat.ullAvailPhys / gb, 2)
                used = round(total - avail, 2)
                return total, used, float(stat.dwMemoryLoad)
        except Exception:  # noqa: BLE001
            pass
        return None, None, None
