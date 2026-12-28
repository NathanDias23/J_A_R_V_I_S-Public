"""Overlay nativo Always-on-Top e Sem Bordas para a Ilha Dinâmica no Windows (pywebview ou Win32 ctypes)."""

from __future__ import annotations

import ctypes
import importlib.util
import platform
import threading
import time
from ctypes import wintypes

_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOMOVE = 0x0002
_SWP_NOSIZE = 0x0001
_SWP_SHOWWINDOW = 0x0040
_SWP_FRAMECHANGED = 0x0020
_GWL_STYLE = -16
_WS_CAPTION = 0x00C00000
_WS_THICKFRAME = 0x00040000


def is_pywebview_available() -> bool:
    return importlib.util.find_spec("webview") is not None


def _configure_user32() -> ctypes.WinDLL:
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    return user32


def pin_window_always_on_top(
    title_substring: str = "J.A.R.V.I.S.",
    topmost: bool = True,
    borderless: bool = False,
    width: int = 680,
    height: int = 240,
    center_top: bool = True,
    dry_run: bool = False,
) -> tuple[bool, str]:
    """Fixa a janela da Ilha Dinâmica/HUD sempre no topo do Windows e opcionalmente remove a barra de título."""
    if dry_run:
        return True, f"[dry-run] Janela '{title_substring}' configurada (topmost={topmost}, borderless={borderless})."
    if platform.system().lower() != "windows":
        return False, "Pin nativo Win32 disponível apenas no Windows."

    try:
        user32 = _configure_user32()
        needle = title_substring.strip().lower()
        found_hwnds: list[int] = []

        enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if needle in buf.value.lower():
                found_hwnds.append(hwnd)
            return True

        user32.EnumWindows(enum_proc_t(_enum_cb), 0)
        if not found_hwnds:
            return False, f"Nenhuma janela visível encontrada contendo '{title_substring}'."

        hwnd = found_hwnds[0]
        if borderless:
            get_wl = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
            set_wl = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
            style = get_wl(hwnd, _GWL_STYLE)
            new_style = style & ~(_WS_CAPTION | _WS_THICKFRAME)
            set_wl(hwnd, _GWL_STYLE, new_style)

        insert_after = wintypes.HWND(_HWND_TOPMOST if topmost else _HWND_NOTOPMOST)
        if center_top:
            screen_w = int(user32.GetSystemMetrics(0) or 1920)
            x = max(0, (screen_w - width) // 2)
            y = 8
            flags = _SWP_SHOWWINDOW | _SWP_FRAMECHANGED
            user32.SetWindowPos(hwnd, insert_after, x, y, width, height, flags)
        else:
            flags = _SWP_NOMOVE | _SWP_NOSIZE | _SWP_SHOWWINDOW | _SWP_FRAMECHANGED
            user32.SetWindowPos(hwnd, insert_after, 0, 0, 0, 0, flags)

        state_lbl = "fixada sempre no topo" if topmost else "desafixada do topo"
        return True, f"Ilha Dinâmica {state_lbl} com sucesso."
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha ao ajustar janela Win32: {exc}"


def schedule_island_topmost_pin(
    title_substring: str = "J.A.R.V.I.S.",
    borderless: bool = True,
    width: int = 690,
    height: int = 270,
) -> None:
    """Agenda pin automático Always-on-Top logo após o navegador abrir a janela da Ilha Dinâmica."""
    def _worker() -> None:
        for _ in range(10):
            time.sleep(0.45)
            ok, _msg = pin_window_always_on_top(
                title_substring=title_substring,
                topmost=True,
                borderless=borderless,
                width=width,
                height=height,
                center_top=True,
            )
            if ok:
                return

    threading.Thread(target=_worker, daemon=True, name="jarvis-island-pin").start()


def launch_pywebview_island_if_installed(url: str, width: int = 690, height: int = 270) -> bool:
    """Se `pywebview` estiver instalado, abre overlay nativo 100% frameless e always-on-top."""
    if not is_pywebview_available():
        return False
    try:
        import webview  # type: ignore[import-not-found]

        target_url = f"{url}/?mode=island&frameless=1" if "mode=" not in url else url

        def _run() -> None:
            webview.create_window(
                "J.A.R.V.I.S. // Ilha Dinâmica",
                target_url,
                width=width,
                height=height,
                frameless=True,
                on_top=True,
                easy_drag=True,
                resizable=True,
            )
            webview.start()

        threading.Thread(target=_run, daemon=True, name="jarvis-pywebview-island").start()
        return True
    except Exception:  # noqa: BLE001
        return False
