"""Serviço nativo residente no Windows: inicialização no boot, bandeja do sistema e janela desktop."""

from __future__ import annotations

import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

_STARTUP_VBS_NAME = "JARVIS_Resident_Daemon.vbs"


def get_windows_startup_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    return Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def get_boot_launcher_path() -> Path:
    return get_windows_startup_dir() / _STARTUP_VBS_NAME


def is_boot_autostart_installed() -> bool:
    return get_boot_launcher_path().exists()


def install_windows_boot_autostart(
    project_dir: Path,
    include_telegram: bool = False,
    dry_run: bool = False,
) -> tuple[bool, str]:
    """Instala inicialização automática silenciosa do JARVIS no logon do Windows (sem exigir admin)."""
    if platform.system().lower() != "windows":
        return False, "Instalador de boot automático implementado para Windows."

    launcher = get_boot_launcher_path()
    extra = " --telegram" if include_telegram else ""
    if dry_run:
        return (
            True,
            f"[DRY-RUN] Simulação: instalaria inicialização no boot (--daemon{extra}) em: {launcher} (nenhum arquivo alterado).",
        )

    startup_dir = get_windows_startup_dir()
    startup_dir.mkdir(parents=True, exist_ok=True)

    py_exe = Path(sys.executable)
    pythonw = py_exe.parent / "pythonw.exe"
    runner = pythonw if pythonw.exists() else py_exe
    main_py = (project_dir / "main.py").resolve()

    vbs_content = (
        'Set WshShell = CreateObject("WScript.Shell")\r\n'
        f'WshShell.CurrentDirectory = "{str(project_dir.resolve()).replace(chr(34), chr(34)*2)}"\r\n'
        f'WshShell.Run """{runner}"" ""{main_py}"" --daemon{extra}", 0, False\r\n'
    )
    try:
        # UTF-16 com BOM: obrigatório para Windows Script Host ler corretamente caminhos com acentos (ex.: ç, ã)
        launcher.write_text(vbs_content, encoding="utf-16")
        return True, f"Inicialização no boot instalada com sucesso em: {launcher}"
    except OSError as exc:
        return False, f"Falha ao instalar inicialização no boot: {exc}"


def uninstall_windows_boot_autostart(dry_run: bool = False) -> tuple[bool, str]:
    launcher = get_boot_launcher_path()
    if dry_run:
        status_txt = "encontrado" if launcher.exists() else "não encontrado"
        return (
            True,
            f"[DRY-RUN] Simulação: removeria inicialização no boot em {launcher} ({status_txt}; nenhum arquivo alterado).",
        )
    if not launcher.exists():
        return True, "Inicialização automática no boot já estava desativada."
    try:
        launcher.unlink()
        return True, f"Inicialização no boot removida: {launcher}"
    except OSError as exc:
        return False, f"Falha ao remover inicialização no boot: {exc}"


def _detect_running_browser_preference() -> str:
    """Detecta se Chrome ou Edge já está em execução para reusar o processo do navegador."""
    try:
        import psutil  # type: ignore[import-not-found]

        names = {str(p.info.get("name") or "").lower() for p in psutil.process_iter(["name"])}
        if "chrome.exe" in names and "msedge.exe" not in names:
            return "chrome"
        if "msedge.exe" in names and "chrome.exe" not in names:
            return "edge"
    except Exception:  # noqa: BLE001
        pass
    return "chrome"


def launch_native_hud_window(url: str, widget_mode: bool = False, island_mode: bool = False) -> bool:
    """Abre o HUD em janela desktop dedicada leve (com suporte a Ilha Dinâmica Always-on-Top sem bordas)."""
    if island_mode and "mode=" not in url:
        from ui.native_island import launch_pywebview_island_if_installed, schedule_island_topmost_pin

        if launch_pywebview_island_if_installed(url, width=690, height=270):
            return True
        target_url = f"{url}/?mode=island"
        size_flag = "--window-size=690,270"
    elif widget_mode and "mode=" not in url:
        target_url = f"{url}/?mode=widget"
        size_flag = "--window-size=440,660"
    else:
        target_url = url
        size_flag = "--window-size=1366,820"

    chrome_candidates = [
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    edge_candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    pref = _detect_running_browser_preference()
    candidates = (chrome_candidates + edge_candidates) if pref == "chrome" else (edge_candidates + chrome_candidates)

    for browser_path in candidates:
        if browser_path and Path(browser_path).exists():
            try:
                subprocess.Popen(  # noqa: S603
                    [
                        str(browser_path),
                        f"--app={target_url}",
                        size_flag,
                        "--disable-extensions",
                        "--disable-background-networking",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
                if island_mode:
                    from ui.native_island import schedule_island_topmost_pin

                    schedule_island_topmost_pin(title_substring="J.A.R.V.I.S.", borderless=True, width=690, height=270)
                return True
            except OSError:
                continue

    webbrowser.open(target_url)
    return True


def _build_tray_icon_image():
    """Gera dinamicamente o ícone holográfico ciano do JARVIS para a bandeja do Windows."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (64, 64), (4, 10, 22, 255))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), outline=(0, 229, 255, 255), width=3)
    draw.ellipse((14, 14, 50, 50), outline=(255, 196, 61, 230), width=2)
    draw.ellipse((24, 24, 40, 40), fill=(0, 229, 255, 255))
    return img


class JarvisResidentDaemon:
    """Executa o JARVIS como serviço nativo residente: HUD local + Duas Palmas + Bandeja do Windows."""

    def __init__(
        self,
        orchestrator: Any,
        hud_server: Any,
        clap_detector: Any = None,
        telegram_bot: Any = None,
    ) -> None:
        self._orch = orchestrator
        self._hud = hud_server
        self._clap = clap_detector
        self._telegram = telegram_bot
        self._tray_icon = None
        self._stop_event = threading.Event()
        self._logger = logging.getLogger("jarvis.daemon")

    def run(self, open_window: bool = False, widget_mode: bool = False, island_mode: bool = False) -> int:
        # 1) Inicia servidor HUD/API em background
        self._hud.start(open_browser=False, blocking=False)

        # 2) Inicia detector de duas palmas se habilitado
        if self._clap is not None and self._clap.enabled:
            ok, msg = self._clap.start()
            self._logger.info("Double-Clap daemon: %s (%s)", ok, msg)

        # 3) Inicia bot Telegram opcional em background
        if self._telegram is not None and self._telegram.is_configured():
            self._telegram.start_background(self._orch.handle_input)

        if open_window:
            threading.Timer(
                0.5,
                lambda: launch_native_hud_window(self._hud.url, widget_mode=widget_mode, island_mode=island_mode),
            ).start()

        print(f"JARVIS Daemon Nativo ativo em {self._hud.url} (bandeja do sistema + duas palmas).")

        # 4) Bandeja do sistema Windows (pystray) se disponível
        if self._orch.config.daemon.system_tray_enabled and self._run_system_tray():
            return 0

        # Fallback headless sem tray: mantém ativo até Ctrl+C
        try:
            while not self._stop_event.wait(1.0):
                pass
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
        return 0

    def _run_system_tray(self) -> bool:
        try:
            import pystray
        except ImportError:
            return False

        def _open_full(_icon, _item) -> None:
            launch_native_hud_window(self._hud.url, widget_mode=False)

        def _open_widget(_icon, _item) -> None:
            launch_native_hud_window(self._hud.url, widget_mode=True)

        def _open_island(_icon, _item) -> None:
            launch_native_hud_window(self._hud.url, island_mode=True)

        def _open_office(_icon, _item) -> None:
            launch_native_hud_window(f"{self._hud.url}/?view=agents", widget_mode=False)

        def _open_gods_eye(_icon, _item) -> None:
            launch_native_hud_window(f"{self._hud.url}/?view=gods-eye", widget_mode=False)

        def _toggle_claps(_icon, _item) -> None:
            if self._clap is not None:
                self._clap.set_enabled(not self._clap.running)

        def _toggle_boot(_icon, _item) -> None:
            if is_boot_autostart_installed():
                uninstall_windows_boot_autostart()
            else:
                install_windows_boot_autostart(self._orch.config.base_dir)

        def _quit(_icon, _item) -> None:
            self.stop()
            if self._tray_icon is not None:
                self._tray_icon.stop()

        menu = pystray.Menu(
            pystray.MenuItem("Abrir HUD Nativo (J.A.R.V.I.S.)", _open_full, default=True),
            pystray.MenuItem("Ilha Dinâmica Flutuante", _open_island),
            pystray.MenuItem("Modo Widget Compacto", _open_widget),
            pystray.MenuItem("Escritório de Agentes", _open_office),
            pystray.MenuItem("Olho de Deus (Radar)", _open_gods_eye),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Ativação por Duas Palmas",
                _toggle_claps,
                checked=lambda _item: bool(self._clap and self._clap.running),
            ),
            pystray.MenuItem(
                "Iniciar com o Windows",
                _toggle_boot,
                checked=lambda _item: is_boot_autostart_installed(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Encerrar J.A.R.V.I.S.", _quit),
        )

        self._tray_icon = pystray.Icon(
            "JARVIS",
            _build_tray_icon_image(),
            f"J.A.R.V.I.S. — {self._hud.url}",
            menu,
        )
        try:
            self._tray_icon.run()
            return True
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Falha ao iniciar ícone na bandeja do sistema: %s", exc)
            return False

    def stop(self) -> None:
        self._stop_event.set()
        if self._clap is not None:
            self._clap.stop()
        if self._telegram is not None:
            self._telegram.stop()
        self._hud.stop()
