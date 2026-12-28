"""Ponte de integração real entre o JARVIS e o Maestri (https://www.themaestri.app/pt-br)."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any

from core.config import IntegrationsConfig
from core.models import local_now

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_DEFAULT_CLI_CANDIDATES = (
    r"C:\Program Files\Maestri\resources\cli\maestri.exe",
    r"C:\Program Files (x86)\Maestri\resources\cli\maestri.exe",
)
_DEFAULT_APP_CANDIDATES = (
    r"C:\Program Files\Maestri\Maestri.exe",
    r"C:\Program Files (x86)\Maestri\Maestri.exe",
)
_DEFAULT_ANTIGRAVITY_CANDIDATES = (
    r"%LOCALAPPDATA%\Programs\Antigravity IDE\Antigravity IDE.exe",
    r"%LOCALAPPDATA%\Programs\Antigravity\Antigravity.exe",
    r"C:\Program Files\Antigravity IDE\Antigravity IDE.exe",
)


class MaestriBridge:
    """Coordena agentes, papéis e workspaces no Maestri via CLI nativa ou exportação de roles."""

    def __init__(self, config: IntegrationsConfig, project_dir: Path, dry_run: bool = False) -> None:
        self._config = config
        self._project_dir = project_dir
        self._dry_run = dry_run
        self._logger = logging.getLogger("jarvis.integrations.maestri")

    def resolve_cli_path(self) -> Path | None:
        for candidate in (
            self._config.maestri_cli_path,
            os.environ.get("MAESTRI_CLI", ""),
            shutil.which("maestri") or "",
            *_DEFAULT_CLI_CANDIDATES,
        ):
            if candidate and Path(candidate).exists():
                return Path(candidate)
        return None

    def resolve_app_path(self) -> Path | None:
        for candidate in (self._config.maestri_app_path, *_DEFAULT_APP_CANDIDATES):
            if candidate and Path(candidate).exists():
                return Path(candidate)
        return None

    @staticmethod
    def resolve_antigravity_path() -> Path | None:
        env_path = os.environ.get("ANTIGRAVITY_APP_PATH", "").strip()
        for raw in (env_path, shutil.which("antigravity") or "", shutil.which("agy") or "", *_DEFAULT_ANTIGRAVITY_CANDIDATES):
            if not raw:
                continue
            expanded = Path(os.path.expandvars(raw)).expanduser()
            if expanded.exists():
                return expanded
        return None

    @staticmethod
    def resolve_claude_cli_path() -> Path | None:
        env_path = os.environ.get("CLAUDE_CLI_PATH", "").strip()
        for raw in (env_path, shutil.which("claude") or ""):
            if raw and Path(raw).exists():
                return Path(raw)
        return None

    def is_canvas_connected(self) -> bool:
        """Retorna True quando o JARVIS está rodando dentro de um terminal/canvas ativo do Maestri."""
        return bool(os.environ.get("MAESTRI_PIPE")) and self.resolve_cli_path() is not None

    def status_dict(self) -> dict[str, Any]:
        cli = self.resolve_cli_path()
        app = self.resolve_app_path()
        agy = self.resolve_antigravity_path()
        claude = self.resolve_claude_cli_path()
        roles_dir = self._project_dir / ".maestri" / "roles"
        exported_roles = len(list(roles_dir.glob("*/ROLE.md"))) if roles_dir.exists() else 0
        return {
            "app_installed": app is not None,
            "app_path": str(app) if app else "",
            "cli_available": cli is not None,
            "cli_path": str(cli) if cli else "",
            "canvas_connected": self.is_canvas_connected(),
            "exported_roles": exported_roles,
            "antigravity_installed": agy is not None,
            "antigravity_path": str(agy) if agy else "",
            "claude_cli_available": claude is not None,
            "claude_cli_path": str(claude) if claude else "",
        }

    def mirror_office_state(self, office_snapshot: dict[str, Any]) -> Path | None:
        """Espelha atomicamente o estado vivo do Escritório de Agentes para `.maestri/office_mirror.json`."""
        try:
            maestri_dir = (self._project_dir / ".maestri").resolve()
            maestri_dir.mkdir(parents=True, exist_ok=True)
            mirror_file = maestri_dir / "office_mirror.json"
            payload = {
                "updated_at": local_now().isoformat(timespec="seconds"),
                "project_dir": str(self._project_dir),
                "active_count": office_snapshot.get("active_count", 0),
                "total_deliveries": office_snapshot.get("total_deliveries", 0),
                "desks": office_snapshot.get("desks", []),
                "deliveries": (office_snapshot.get("deliveries") or [])[:8],
            }
            tmp_file = maestri_dir / f"office_mirror.{os.getpid()}.{threading.get_ident()}.tmp"
            try:
                tmp_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp_file.replace(mirror_file)
                return mirror_file
            except OSError:
                tmp_file.unlink(missing_ok=True)
                raise
        except OSError as exc:
            self._logger.debug("Falha ao espelhar estado do escritório para Maestri: %s", exc)
            return None

    def pull_status_inbox(self, office: Any, max_items: int = 40) -> dict[str, Any]:
        """Sincronização reversa (Maestri → JARVIS): aplica `.maestri/status_inbox.json` no Escritório.

        Formato aceito: lista (ou {"updates": [...]}) de objetos
        {"agent_name": "engenheiro", "state": "running", "progress": 40, "detail": "..."}.
        O arquivo é consumido (renomeado para `.processed.json`) para evitar reaplicação.
        """
        inbox = (self._project_dir / ".maestri" / "status_inbox.json").resolve()
        maestri_dir = (self._project_dir / ".maestri").resolve()
        if not inbox.is_relative_to(maestri_dir) or not inbox.exists():
            return {"ok": True, "applied": 0, "message": "Nenhuma atualização pendente do Maestri."}
        try:
            raw = json.loads(inbox.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return {"ok": False, "applied": 0, "message": f"status_inbox.json inválido: {exc}"}
        items = raw.get("updates", []) if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return {"ok": False, "applied": 0, "message": "Formato inválido: esperado lista de atualizações."}

        allowed_states = {"idle", "queued", "delegated", "running", "review", "delivered", "failed"}
        applied: list[str] = []
        for item in items[: max(1, int(max_items))]:
            if not isinstance(item, dict):
                continue
            name = re.sub(r"[^a-z0-9_-]+", "", str(item.get("agent_name") or "").strip().lower())[:40]
            state = str(item.get("state") or "").strip().lower()
            if not name or state not in allowed_states or office is None:
                continue
            try:
                progress = int(item.get("progress", 0))
            except (TypeError, ValueError):
                progress = 0
            office.update_desk(
                name,
                state=state,
                progress=progress,
                goal=str(item.get("goal") or "")[:180],
                detail=f"[Maestri] {str(item.get('detail') or state)[:180]}",
            )
            applied.append(name)
        try:
            inbox.replace(inbox.with_name("status_inbox.processed.json"))
        except OSError:
            pass
        return {
            "ok": True,
            "applied": len(applied),
            "agents": applied,
            "message": f"{len(applied)} atualização(ões) do Maestri aplicada(s) no Escritório.",
        }

    def delegate_to_external_ai(
        self,
        target: str,
        prompt: str,
        module_hint: str = "",
        data_dir: Path | None = None,
    ) -> dict[str, Any]:
        """Delega tarefa pesada de código/arquitetura para Antigravity IDE, Claude Code ou Maestri com briefing estruturado."""
        clean_target = (target or "antigravity").strip().lower()
        clean_prompt = prompt.strip()
        if not clean_prompt:
            return {"ok": False, "target": clean_target, "message": "Informe a tarefa para delegação."}

        brief_dir = ((data_dir or (self._project_dir / "data")) / "briefings").resolve()
        brief_dir.mkdir(parents=True, exist_ok=True)
        stamp = local_now().strftime("%Y%m%d_%H%M%S")
        slug = re.sub(r"[^a-z0-9_-]+", "_", (module_hint or clean_target).lower()).strip("_")[:32] or "task"
        brief_file = brief_dir / f"{stamp}_{clean_target}_{slug}.md"

        brief_content = (
            f"# Briefing Técnico Delegado — J.A.R.V.I.S. → {clean_target.upper()}\n\n"
            f"- **Gerado em:** {local_now().isoformat(timespec='seconds')}\n"
            f"- **Workspace:** `{self._project_dir}`\n"
            + (f"- **Módulo foco:** `{module_hint}`\n" if module_hint else "")
            + "\n## Prompt Pronto\n\n"
            f"{clean_prompt}\n\n"
            "## Regras Obrigatórias\n"
            "- Preservar integralmente o arquivo `.env` real.\n"
            "- Rodar `python -m unittest discover -s tests` após qualquer alteração.\n"
        )
        brief_file.write_text(brief_content, encoding="utf-8")

        launched = False
        mode = "briefing_only"
        details = ""

        if clean_target == "antigravity":
            agy = self.resolve_antigravity_path()
            if agy is not None:
                if self._dry_run:
                    launched = False
                    mode = "dry_run"
                    details = f"[dry-run] Abriria Antigravity IDE ({agy.name}) no workspace com {brief_file.name}."
                else:
                    try:
                        subprocess.Popen(  # noqa: S603
                            [str(agy), str(self._project_dir), str(brief_file)],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            close_fds=True,
                        )
                        launched = True
                        mode = "antigravity_ide"
                        details = f"Antigravity IDE aberto no workspace com briefing pronto: {brief_file.name}."
                    except OSError as exc:
                        details = f"Antigravity localizado mas falhou ao abrir ({exc}); briefing salvo em {brief_file}."
            else:
                details = f"Antigravity IDE não localizado automaticamente; briefing estruturado salvo em {brief_file}."

        elif clean_target == "claude":
            claude = self.resolve_claude_cli_path()
            if claude is not None and not self._dry_run:
                try:
                    proc = subprocess.run(  # noqa: S603
                        [str(claude), "-p", clean_prompt],
                        cwd=str(self._project_dir),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=60,
                        check=False,
                        creationflags=_CREATE_NO_WINDOW,
                    )
                    launched = proc.returncode == 0
                    mode = "claude_cli"
                    out_txt = (proc.stdout or proc.stderr or "").strip()[:1200]
                    details = out_txt or f"Claude CLI finalizado (código {proc.returncode})."
                except (OSError, subprocess.SubprocessError) as exc:
                    details = f"Falha ao acionar Claude CLI ({exc}); briefing salvo em {brief_file}."
            else:
                mode = "dry_run" if self._dry_run else "briefing_saved"
                details = (
                    f"Claude CLI {'(dry-run)' if self._dry_run else 'não instalado no PATH'}; "
                    f"briefing estruturado pronto em {brief_file} (você pode colar no Claude ou instalar `@anthropic-ai/claude-code`)."
                )

        elif clean_target == "maestri":
            if self.is_canvas_connected():
                ok_ask, out_ask = self.ask_agent(module_hint or "engenheiro", clean_prompt)
                launched = ok_ask
                mode = "maestri_canvas"
                details = out_ask
            else:
                ok_app, msg_app = self.launch_app()
                launched = ok_app and not self._dry_run
                mode = "maestri_desktop" if ok_app else "briefing_saved"
                details = f"{msg_app} Briefing salvo em {brief_file}."
        else:
            details = f"Alvo '{clean_target}' desconhecido; briefing salvo em {brief_file}."

        return {
            "ok": True,
            "target": clean_target,
            "launched": launched,
            "mode": mode,
            "briefing_path": str(brief_file),
            "message": details,
        }

    def launch_app(self) -> tuple[bool, str]:
        app = self.resolve_app_path()
        if app is None:
            return False, "Maestri Desktop não foi encontrado em C:\\Program Files\\Maestri\\Maestri.exe."
        if not self._dry_run:
            try:
                subprocess.Popen(  # noqa: S603
                    [str(app)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
            except OSError as exc:
                return False, f"Falha ao abrir Maestri: {exc}"
        return True, f"Abrindo Maestri Desktop ({app.name})."

    def _run_cli(self, args: list[str], timeout: int = 30) -> tuple[bool, str]:
        cli = self.resolve_cli_path()
        if cli is None:
            return False, "CLI do Maestri não encontrada neste computador."
        if not os.environ.get("MAESTRI_PIPE"):
            return (
                False,
                "CLI do Maestri encontrada, porém MAESTRI_PIPE não está ativo neste terminal. "
                "Para orquestração direta no canvas, execute o JARVIS a partir de um terminal dentro do Maestri "
                "ou use 'sincronizar papeis maestri' para exportar os agentes para .maestri/roles/.",
            )
        if self._dry_run:
            return True, f"[dry-run] maestri {' '.join(args)}"
        try:
            completed = subprocess.run(  # noqa: S603
                [str(cli), *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
                creationflags=_CREATE_NO_WINDOW,
            )
            out = (completed.stdout or completed.stderr or "").strip()
            return completed.returncode == 0, out or "(sem saída)"
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"Erro ao executar maestri CLI: {exc}"

    def list_canvas(self) -> tuple[bool, str]:
        return self._run_cli(["list"], timeout=15)

    def list_workspaces(self) -> tuple[bool, str]:
        return self._run_cli(["workspace", "list"], timeout=15)

    def ask_agent(self, agent_name: str, prompt: str) -> tuple[bool, str]:
        clean_agent = re.sub(r"[^a-zA-Z0-9._-]+", "", agent_name.strip()).lstrip("-")
        clean_prompt = prompt.strip()
        if not clean_agent or not clean_prompt:
            return False, "Informe nome do agente e mensagem válidos."
        return self._run_cli(["ask", clean_agent, clean_prompt], timeout=90)

    def recruit_agent(self, codename: str, role: str = "", preset: str = "") -> tuple[bool, str]:
        clean_code = re.sub(r"[^a-zA-Z0-9._-]+", "", codename.strip()).lstrip("-")
        if not clean_code:
            return False, "Informe um codinome válido para o agente."
        cmd = ["recruit", clean_code]
        clean_preset = re.sub(r"[^a-zA-Z0-9._-]+", "", preset.strip()).lstrip("-")
        if clean_preset:
            cmd.extend(["--preset", clean_preset])
        if role.strip():
            cmd.extend(["--role", role.strip().lstrip("-")])
        return self._run_cli(cmd, timeout=30)

    def sync_agents_to_maestri_roles(self, blueprints: list[dict[str, Any]]) -> dict[str, Any]:
        """Exporta agentes do JARVIS como arquivos de papel (.maestri/roles/<nome>/ROLE.md) com sanitização anti-traversal."""
        roles_root = (self._project_dir / ".maestri" / "roles").resolve()
        roles_root.mkdir(parents=True, exist_ok=True)
        written: list[str] = []

        for bp in blueprints:
            raw_name = str(bp.get("name") or "agent").strip().lower()
            slug = re.sub(r"[^a-z0-9_-]+", "-", raw_name).strip("-_") or "agent"
            role_dir = (roles_root / f"jarvis-{slug}").resolve()
            if not role_dir.is_relative_to(roles_root):
                continue
            role_dir.mkdir(parents=True, exist_ok=True)
            role_file = role_dir / "ROLE.md"
            content = (
                f"# JARVIS Specialist: {slug}\n\n"
                f"**Especialidade:** {bp.get('specialty', '')}\n"
                f"**Linguagem preferida:** {bp.get('preferred_language', 'python')}\n\n"
                f"## Instruções\n{bp.get('instructions', '')}\n\n"
                "## Integração com o Canvas Maestri\n"
                "- Execute `maestri list` antes de delegar tarefas para colegas conectados.\n"
                "- Reporte conclusões e artefatos de volta ao Maestro via `maestri ask`.\n"
            )
            role_file.write_text(content, encoding="utf-8")
            written.append(str(role_file))

            # Se estiver conectado ao canvas Maestri em tempo real, registra o papel na CLI também
            if self.is_canvas_connected() and not self._dry_run:
                self._run_cli(["role", "create", f"JARVIS {slug}", content[:1200]], timeout=10)

        return {
            "count": len(written),
            "roles_dir": str(roles_root),
            "files": written,
            "canvas_synced": self.is_canvas_connected(),
            "message": (
                f"{len(written)} papel(is) de agentes sincronizado(s) para o Maestri em {roles_root}."
            ),
        }
