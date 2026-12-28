"""Fonte única da versão do J.A.R.V.I.S., lida diretamente do pyproject.toml."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - fallback apenas para Python < 3.11
    tomllib = None  # type: ignore[assignment]

_PYPROJECT_PATH = Path(__file__).resolve().parent.parent / "pyproject.toml"
_VERSION_RE = re.compile(r'^\s*version\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)


@lru_cache(maxsize=4)
def get_app_version(pyproject_path: Path | None = None) -> str:
    """Lê `[project].version` do `pyproject.toml` (fonte única da versão)."""
    target = pyproject_path or _PYPROJECT_PATH
    if not target.exists() or not target.is_file():
        return "0.0.0-dev"

    raw_bytes = target.read_bytes()
    if tomllib is not None:
        try:
            data = tomllib.loads(raw_bytes.decode("utf-8"))
            project = data.get("project")
            if isinstance(project, dict):
                version = str(project.get("version") or "").strip()
                if version:
                    return version
        except Exception:  # noqa: BLE001
            pass

    match = _VERSION_RE.search(raw_bytes.decode("utf-8", errors="replace"))
    if match:
        return match.group(1).strip()
    return "0.0.0-dev"


APP_VERSION: str = get_app_version()
_version_parts = APP_VERSION.split(".")
APP_VERSION_SHORT: str = ".".join(_version_parts[:2]) if len(_version_parts) >= 2 else APP_VERSION
VERSION_TAG: str = f"v{APP_VERSION}"
VERSION_TAG_SHORT: str = f"v{APP_VERSION_SHORT}"


def user_agent(component: str = "Assistant") -> str:
    """Retorna header HTTP User-Agent padronizado com a versão única do projeto."""
    clean = (component or "Assistant").strip() or "Assistant"
    return f"JARVIS-{clean}/{APP_VERSION}"
