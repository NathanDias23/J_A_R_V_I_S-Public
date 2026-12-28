"""Adaptador nativo de baixo nível para Windows (Win32 API via ctypes, Registro, Lixeira, Energia e Arquivos)."""

from __future__ import annotations

import ctypes
import io
import os
import platform
import shutil
import stat
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any

from core.router import normalize_text

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Flags Win32 SHEmptyRecycleBinW
_SHERB_NOCONFIRMATION = 0x00000001
_SHERB_NOPROGRESSUI = 0x00000002
_SHERB_NOSOUND = 0x00000004

# Categorias inteligentes para organização de Desktop / Downloads / Documentos
_FILE_CATEGORIES: dict[str, set[str]] = {
    "Imagens": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico", ".heic", ".tiff"},
    "Documentos": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".epub"},
    "Planilhas": {".xls", ".xlsx", ".csv", ".ods"},
    "Apresentacoes": {".ppt", ".pptx", ".odp"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".flv"},
    "Audio": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a"},
    "Compactados": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"},
    "Codigo": {".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".json", ".yml", ".yaml", ".sql", ".rs", ".go", ".c", ".cpp", ".h", ".java", ".cs", ".ps1", ".sh"},
    "Instaladores": {".exe", ".msi", ".msix", ".appx", ".iso"},
}

_NOISE_APP_TOKENS = ("remota", "remote", "uninstall", "desinstalar", "readme", "manual", "help", "ajuda", "update", "atualizar")


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]


def is_windows() -> bool:
    return platform.system().lower() == "windows"


def is_admin() -> bool:
    """Verifica nativamente via Shell32 se o processo atual possui privilégio de Administrador (UAC elevado)."""
    if not is_windows():
        return hasattr(os, "geteuid") and os.geteuid() == 0  # type: ignore[attr-defined]
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return False


def get_privilege_info() -> dict[str, Any]:
    """Retorna status de privilégios/UAC do processo atual e orientação clara caso precise elevar."""
    admin = is_admin()
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "desconhecido"
    return {
        "is_admin": admin,
        "username": user,
        "platform": platform.platform(),
        "uac_guidance": (
            "Privilégios elevados (Administrador) ativos."
            if admin
            else "Executando como usuário padrão. Para ações que exigem UAC (ex.: pasta Program Files/Windows/serviços), "
            "execute 'elevar privilegios' ou abra o PowerShell como Administrador."
        ),
    }


def elevate_jarvis_as_admin(project_dir: Path, extra_args: list[str] | None = None) -> tuple[bool, str]:
    """Solicita elevação UAC nativa do Windows via ShellExecuteW('runas') para relançar o JARVIS como Admin."""
    if not is_windows():
        return False, "Elevação UAC é exclusiva do Windows."
    if is_admin():
        return True, "O JARVIS já está executando com privilégios de Administrador."

    main_py = (project_dir / "main.py").resolve()
    args_list = [f'"{main_py}"', *(extra_args or ["--hud", "--native", "--claps"])]
    params = " ".join(args_list)
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(  # type: ignore[attr-defined]
            None,
            "runas",
            sys.executable,
            params,
            str(project_dir.resolve()),
            1,
        )
        if int(rc) > 32:
            return True, "Solicitação UAC enviada ao Windows. Aprove a janela para abrir o JARVIS como Administrador."
        return False, f"Elevação UAC cancelada ou recusada (código {rc})."
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha ao solicitar elevação UAC: {exc}"


def query_recycle_bin() -> dict[str, Any]:
    """Consulta quantidade de itens e tamanho total da Lixeira do Windows via SHQueryRecycleBinW."""
    if not is_windows():
        return {"supported": False, "items": 0, "size_bytes": 0, "size_mb": 0.0}
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(_SHQUERYRBINFO)
    try:
        hr = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))  # type: ignore[attr-defined]
        if hr == 0:
            size_b = max(0, int(info.i64Size))
            items = max(0, int(info.i64NumItems))
            return {
                "supported": True,
                "items": items,
                "size_bytes": size_b,
                "size_mb": round(size_b / (1024 * 1024), 2),
            }
        return {"supported": True, "items": 0, "size_bytes": 0, "size_mb": 0.0, "hresult": int(hr)}
    except Exception as exc:  # noqa: BLE001
        return {"supported": False, "items": 0, "size_bytes": 0, "size_mb": 0.0, "error": str(exc)}


def empty_recycle_bin(dry_run: bool = False) -> tuple[bool, str, dict[str, Any]]:
    """Esvazia a Lixeira do Windows nativamente via SHEmptyRecycleBinW (sem janela de confirmação)."""
    before = query_recycle_bin()
    if not is_windows():
        return False, "Esvaziamento nativo de lixeira disponível apenas no Windows.", before
    if dry_run:
        return (
            True,
            f"[dry-run] Lixeira seria esvaziada ({before['items']} item(ns), {before['size_mb']} MB).",
            {"before": before, "dry_run": True},
        )
    if before.get("items", 0) == 0 and before.get("size_bytes", 0) == 0:
        return True, "A lixeira já está vazia, Senhor.", {"before": before, "already_empty": True}

    flags = _SHERB_NOCONFIRMATION | _SHERB_NOPROGRESSUI | _SHERB_NOSOUND
    try:
        hr = int(ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags))  # type: ignore[attr-defined]
        # 0 = S_OK; -2147418113 (0x8000FFFF) = lixeira já estava vazia
        if hr == 0:
            return (
                True,
                f"Lixeira esvaziada com sucesso ({before['items']} item(ns), {before['size_mb']} MB liberados).",
                {"before": before, "hresult": hr},
            )
        if hr in {-2147418113, 0x8000FFFF}:
            return True, "A lixeira já estava vazia.", {"before": before, "already_empty": True}
        # Fallback PowerShell Clear-RecycleBin caso algum volume específico precise do cmdlet
        completed = subprocess.run(  # noqa: S603, S607
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", "Clear-RecycleBin -Force -ErrorAction Stop"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
        if completed.returncode == 0:
            return (
                True,
                f"Lixeira esvaziada via PowerShell ({before['items']} item(ns), {before['size_mb']} MB liberados).",
                {"before": before, "fallback": "powershell"},
            )
        err = (completed.stderr or completed.stdout or f"HRESULT {hex(hr & 0xFFFFFFFF)}").strip()
        hint = " Tente executar o JARVIS como Administrador se houver arquivos protegidos na lixeira." if not is_admin() else ""
        return False, f"Não consegui esvaziar totalmente a lixeira: {err}.{hint}", {"before": before, "hresult": hr}
    except Exception as exc:  # noqa: BLE001
        return False, f"Erro ao esvaziar a lixeira: {exc}", {"before": before}


def lock_workstation(dry_run: bool = False) -> tuple[bool, str]:
    """Bloqueia a sessão do Windows instantaneamente via user32.LockWorkStation."""
    if not is_windows():
        return False, "Bloqueio nativo de sessão disponível apenas no Windows."
    if dry_run:
        return True, "[dry-run] Tela do computador seria bloqueada."
    try:
        ok = bool(ctypes.windll.user32.LockWorkStation())  # type: ignore[attr-defined]
        return (True, "Computador bloqueado, Senhor.") if ok else (False, "O Windows recusou LockWorkStation.")
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha ao bloquear o computador: {exc}"


def sleep_computer(dry_run: bool = False) -> tuple[bool, str]:
    """Coloca o computador em suspensão via powrprof.SetSuspendState."""
    if not is_windows():
        return False, "Suspensão nativa disponível apenas no Windows."
    if dry_run:
        return True, "[dry-run] Computador entraria em suspensão."
    try:
        ok = bool(ctypes.windll.powrprof.SetSuspendState(0, 1, 0))  # type: ignore[attr-defined]
        return (True, "Colocando o computador em suspensão, Senhor.") if ok else (False, "Não foi possível suspender o PC.")
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha ao suspender o computador: {exc}"


def schedule_power_action(action: str, delay_seconds: int = 5, force: bool = False, dry_run: bool = False) -> tuple[bool, str]:
    """Reinicia (/r), desliga (/s) ou cancela (/a) ação de energia via shutdown.exe nativo do Windows."""
    if not is_windows():
        return False, "Controle nativo de energia disponível apenas no Windows."

    act = action.strip().lower()
    if act == "abort":
        if dry_run:
            return True, "[dry-run] Cancelamento de reinício/desligamento (shutdown /a)."
        res = subprocess.run(  # noqa: S603, S607
            ["shutdown.exe", "/a"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return True, "Reinício/desligamento cancelado com sucesso, Senhor."
        return False, f"Nenhum desligamento agendado para cancelar ({(res.stderr or res.stdout).strip()})."

    delay = max(0, min(3600, int(delay_seconds)))
    if act == "restart":
        cmd = ["shutdown.exe", "/r", "/t", str(delay)]
        label = f"Reiniciando o computador em {delay} segundos, Senhor. Diga 'cancelar reinicio' se mudar de ideia."
    elif act == "shutdown":
        cmd = ["shutdown.exe", "/s", "/t", str(delay)]
        label = f"Desligando o computador em {delay} segundos, Senhor. Diga 'cancelar desligamento' se mudar de ideia."
    else:
        return False, f"Ação de energia inválida: '{action}'."

    if force:
        cmd.append("/f")

    if dry_run:
        return True, f"[dry-run] {' '.join(cmd)}"

    try:
        res = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
        if res.returncode == 0:
            return True, label
        err = (res.stderr or res.stdout or f"código {res.returncode}").strip()
        if res.returncode == 5 or "denied" in err.lower() or "negado" in err.lower():
            return (
                False,
                f"O Windows exigiu privilégio elevado para '{act}' ({err}). "
                "Use 'elevar privilegios' ou rode o JARVIS como Administrador.",
            )
        return False, f"Falha ao executar '{act}': {err}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Erro ao executar ação de energia '{act}': {exc}"


def _force_remove_readonly(func: Any, path: str, _exc_info: Any) -> None:
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def remove_path_real(target: Path, dry_run: bool = False) -> tuple[bool, str]:
    """Remove arquivo ou diretório real tratando atributos somente-leitura e orientando sobre UAC se negado."""
    if not target.exists():
        return False, f"Caminho não encontrado: '{target}'."
    if dry_run:
        kind = "pasta" if target.is_dir() else "arquivo"
        return True, f"[dry-run] Removeria {kind}: {target}"
    try:
        if target.is_dir():
            shutil.rmtree(target, onerror=_force_remove_readonly)
            return True, f"Pasta removida: {target.name}."
        try:
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            pass
        target.unlink()
        return True, f"Arquivo removido: {target.name}."
    except PermissionError as exc:
        hint = (
            " Esse item exige privilégio de Administrador ou está aberto por outro programa. "
            "Use 'elevar privilegios' para rodar o JARVIS como Administrador."
            if not is_admin()
            else " O item está em uso por outro processo no Windows."
        )
        return False, f"Acesso negado ao remover '{target.name}': {exc}.{hint}"
    except OSError as exc:
        return False, f"Falha ao remover '{target}': {exc}"


def organize_directory_files(target_dir: Path, keep_shortcuts: bool = True, dry_run: bool = False) -> tuple[bool, str, dict[str, Any]]:
    """Organiza arquivos soltos de uma pasta (ex.: Desktop, Downloads) em subpastas por categoria."""
    if not target_dir.exists() or not target_dir.is_dir():
        return False, f"Pasta não encontrada: '{target_dir}'.", {}

    moved: list[dict[str, str]] = []
    skipped: int = 0
    errors: list[str] = []

    def _category_for(ext: str) -> str:
        low = ext.lower()
        for cat, exts in _FILE_CATEGORIES.items():
            if low in exts:
                return cat
        return "Outros"

    try:
        entries = list(target_dir.iterdir())
    except PermissionError as exc:
        return False, f"Sem permissão para ler '{target_dir}': {exc}.", {}

    for entry in entries:
        if entry.is_dir() or entry.name.lower() in {"desktop.ini", "thumbs.db"}:
            skipped += 1
            continue
        if keep_shortcuts and entry.suffix.lower() in {".lnk", ".url"}:
            skipped += 1
            continue
        cat = _category_for(entry.suffix)
        dest_dir = target_dir / cat
        dest = dest_dir / entry.name
        if not dry_run:
            try:
                dest_dir.mkdir(exist_ok=True)
                counter = 2
                while dest.exists():
                    dest = dest_dir / f"{entry.stem}_{counter}{entry.suffix}"
                    counter += 1
                shutil.move(str(entry), str(dest))
                moved.append({"from": entry.name, "to": f"{cat}/{dest.name}"})
            except OSError as exc:
                errors.append(f"{entry.name}: {exc}")
        else:
            moved.append({"from": entry.name, "to": f"{cat}/{entry.name}"})

    if not moved and not errors:
        return True, f"A pasta '{target_dir.name}' já está organizada (nenhum arquivo solto para mover).", {"moved": 0, "skipped": skipped}

    summary = f"Organizei '{target_dir.name}': {len(moved)} arquivo(s) movido(s) por categoria."
    if errors:
        summary += f" ({len(errors)} ignorado(s) por estar em uso/sem permissão)."
    return True, summary, {"moved": len(moved), "skipped": skipped, "errors": errors[:5], "items": moved[:30]}


def lookup_windows_app_path(query: str) -> Path | None:
    """Busca executável real via Windows Registry 'App Paths', PATH do sistema e pastas comuns."""
    if not is_windows():
        found = shutil.which(query)
        return Path(found) if found else None

    clean = query.strip().lower()
    if not clean:
        return None

    # Mapeamento rápido de nomes populares para executáveis Windows
    popular_map = {
        "chrome": "chrome.exe",
        "google chrome": "chrome.exe",
        "navegador": "chrome.exe",
        "edge": "msedge.exe",
        "microsoft edge": "msedge.exe",
        "firefox": "firefox.exe",
        "vscode": "Code.exe",
        "vs code": "Code.exe",
        "visual studio code": "Code.exe",
        "code": "Code.exe",
        "word": "WINWORD.EXE",
        "excel": "EXCEL.EXE",
        "powerpoint": "POWERPNT.EXE",
        "discord": "Discord.exe",
        "steam": "steam.exe",
        "whatsapp": "WhatsApp.exe",
        "telegram": "Telegram.exe",
        "gerenciador de tarefas": "taskmgr.exe",
        "taskmgr": "taskmgr.exe",
        "configuracoes": "ms-settings:",
        "cmd": "cmd.exe",
        "prompt": "cmd.exe",
    }
    exe_candidate = popular_map.get(clean, clean if clean.endswith(".exe") else f"{clean}.exe")

    # 1) PATH do Windows
    if not exe_candidate.endswith(":"):
        found = shutil.which(exe_candidate)
        if found:
            return Path(found)

    # 2) Registro do Windows (HKLM / HKCU App Paths)
    try:
        import winreg

        subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_candidate}"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "")
                    p = Path(str(val).strip().strip('"'))
                    if p.exists():
                        return p
            except OSError:
                continue
    except ImportError:
        pass

    # 3) Locais padrão do VS Code / Chrome / Edge
    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    direct_checks = [
        Path(prog_files) / "Google" / "Chrome" / "Application" / exe_candidate,
        Path(prog_x86) / "Google" / "Chrome" / "Application" / exe_candidate,
        Path(prog_x86) / "Microsoft" / "Edge" / "Application" / exe_candidate,
        Path(local_app) / "Programs" / "Microsoft VS Code" / exe_candidate,
    ]
    for p in direct_checks:
        if p.exists() and p.is_file():
            return p
    return None


def score_shortcut_match(stem_norm: str, target_norm: str) -> int:
    """Pontua correspondência de atalho do Menu Iniciar (evita abrir 'Chrome Remote Desktop' ao pedir 'Chrome')."""
    if stem_norm == target_norm:
        return 1000
    # Penaliza atalhos auxiliares (Remote Desktop, Uninstall, Help) se o usuário não pediu isso
    penalty = 0
    for noise in _NOISE_APP_TOKENS:
        if noise in stem_norm and noise not in target_norm:
            penalty += 250

    words = stem_norm.split()
    if stem_norm.startswith(target_norm + " ") or stem_norm.endswith(" " + target_norm):
        return 800 - penalty - len(stem_norm)
    if target_norm in words:
        return 650 - penalty - len(stem_norm)
    if target_norm in stem_norm:
        return 400 - penalty - len(stem_norm)
    return -1


def run_powershell_command(command: str, timeout: int = 20, dry_run: bool = False) -> tuple[bool, str, int]:
    """Executa comando/script PowerShell no Windows sem janela preta, em UTF-8 e com diagnóstico claro de UAC."""
    clean = command.strip()
    if not clean:
        return False, "Comando vazio.", 1
    if dry_run:
        return True, f"[dry-run] powershell: {clean}", 0
    if not is_windows():
        return False, "Execução PowerShell nativa configurada para Windows.", 1

    ps_script = f"[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; {clean}"
    try:
        completed = subprocess.run(  # noqa: S603, S607
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(3, min(120, int(timeout))),
            check=False,
            creationflags=_CREATE_NO_WINDOW,
        )
        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        output = stdout or stderr or "Comando concluído sem saída."
        if completed.returncode == 0:
            return True, output[:1600], 0
        if ("access is denied" in output.lower() or "acesso negado" in output.lower() or "unauthorizedaccess" in output.lower()) and not is_admin():
            output += "\n[Dica UAC]: Esse comando requer privilégio de Administrador. Diga 'elevar privilegios' para abrir o JARVIS elevado."
        return False, output[:1600], int(completed.returncode)
    except subprocess.TimeoutExpired:
        return False, f"O comando excedeu o limite de {timeout}s.", 124
    except OSError as exc:
        return False, f"Erro ao executar PowerShell: {exc}", 1


# ----------------------------------------------------------------------
# Automação Nativa de Janelas GUI (Win32 user32) & Visão de Tela (PIL)
# ----------------------------------------------------------------------
_SW_MINIMIZE = 6
_SW_MAXIMIZE = 3
_SW_RESTORE = 9
_WM_CLOSE = 0x0010


def _configure_user32_win64(user32: Any) -> Any:
    """Declara argtypes/restype para evitar OverflowError em HWND 64-bit no Windows."""
    if getattr(user32, "_jarvis_typed", False):
        return user32
    try:
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.IsZoomed.argtypes = [wintypes.HWND]
        user32.IsZoomed.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostMessageW.restype = wintypes.BOOL
        user32._jarvis_typed = True
    except Exception:  # noqa: BLE001
        pass
    return user32


def list_open_windows(limit: int = 30) -> list[dict[str, Any]]:
    """Lista janelas visíveis de nível superior no Windows via Win32 user32.EnumWindows."""
    if not is_windows():
        return []
    user32 = _configure_user32_win64(ctypes.windll.user32)  # type: ignore[attr-defined]
    windows: list[dict[str, Any]] = []

    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in {"Program Manager", "Default IME", "MSCTFIME UI"}:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        state = "minimized" if user32.IsIconic(hwnd) else ("maximized" if user32.IsZoomed(hwnd) else "normal")
        windows.append(
            {
                "hwnd": int(hwnd),
                "pid": int(pid.value),
                "title": title,
                "state": state,
            }
        )
        return len(windows) < max(1, limit)

    try:
        user32.EnumWindows(enum_proc_type(_callback), 0)
    except Exception:  # noqa: BLE001
        return []
    return windows


def control_window_action(query: str, action: str, dry_run: bool = False) -> tuple[bool, str, dict[str, Any]]:
    """Foca, minimiza, maximiza ou fecha graciosamente (WM_CLOSE) uma janela aberta por título."""
    clean_q = normalize_text(query)
    act = action.strip().lower()
    if not clean_q:
        return False, "Informe parte do título da janela.", {}
    if act not in {"focus", "minimize", "maximize", "close"}:
        return False, f"Ação de janela inválida: '{action}'.", {}
    if not is_windows():
        return False, "Controle nativo de janelas disponível apenas no Windows.", {}
    if dry_run:
        return True, f"[dry-run] Janela '{query}' receberia ação '{act}'.", {"query": query, "action": act, "dry_run": True}

    windows = list_open_windows(limit=60)
    best: dict[str, Any] | None = None
    best_score = -1
    for win in windows:
        title_norm = normalize_text(win["title"])
        if title_norm == clean_q:
            best = win
            best_score = 1000
            break
        if clean_q in title_norm:
            score = 500 - abs(len(title_norm) - len(clean_q))
            if score > best_score:
                best_score = score
                best = win

    if best is None:
        sample = ", ".join(w["title"][:35] for w in windows[:6]) or "(nenhuma visível)"
        return False, f"Não encontrei janela aberta com '{query}'. Abertas agora: {sample}.", {"available": windows[:10]}

    user32 = _configure_user32_win64(ctypes.windll.user32)  # type: ignore[attr-defined]
    hwnd = int(best["hwnd"])
    title = best["title"]
    try:
        if act == "focus":
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, _SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            return True, f"Janela '{title}' trazida para frente.", {"window": best, "action": act}
        if act == "minimize":
            user32.ShowWindow(hwnd, _SW_MINIMIZE)
            return True, f"Janela '{title}' minimizada.", {"window": best, "action": act}
        if act == "maximize":
            user32.ShowWindow(hwnd, _SW_MAXIMIZE)
            return True, f"Janela '{title}' maximizada.", {"window": best, "action": act}
        if act == "close":
            user32.PostMessageW(hwnd, _WM_CLOSE, 0, 0)
            return True, f"Solicitação de fechamento enviada para '{title}'.", {"window": best, "action": act}
    except Exception as exc:  # noqa: BLE001
        return False, f"Falha ao executar '{act}' em '{title}': {exc}", {"window": best}
    return False, "Ação não concluída.", {}


def capture_screen_jpeg_bytes(max_width: int = 1280, quality: int = 76) -> tuple[bytes | None, str | None, dict[str, Any]]:
    """Captura a tela atual em memória como JPEG compacto (sem salvar imagem sensível em disco)."""
    try:
        from PIL import Image, ImageGrab
    except ImportError:
        return None, "Pillow (PIL) não instalado para captura de tela. Instale com: pip install pillow.", {}

    try:
        img = ImageGrab.grab(all_screens=False)
        orig_w, orig_h = img.size
        if img.mode != "RGB":
            img = img.convert("RGB")
        if orig_w > max_width and max_width > 200:
            ratio = max_width / float(orig_w)
            new_h = max(1, int(orig_h * ratio))
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", 1)
            img = img.resize((max_width, new_h), resample)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=max(40, min(95, int(quality))), optimize=True)
        raw_bytes = buf.getvalue()
        return raw_bytes, None, {
            "original_size": f"{orig_w}x{orig_h}",
            "sent_size": f"{img.size[0]}x{img.size[1]}",
            "bytes": len(raw_bytes),
        }
    except Exception as exc:  # noqa: BLE001
        return None, f"Falha ao capturar tela: {exc}", {}
