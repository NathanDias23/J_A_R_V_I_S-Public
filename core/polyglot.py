"""Motor Poliglota & Auto-Aperfeiçoamento Seguro com backups versionados, auditoria e rollback."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.logging_config import AuditLogger
from core.models import ActionResult, PendingConfirmation, local_now
from core.security import is_sensitive_filename, scan_script_safety

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SECRET_ENV_SUBSTRINGS = ("API_KEY", "API_KEYS", "SECRET", "TOKEN", "PASSWORD", "CREDENTIALS")


def _sanitized_polyglot_env() -> dict[str, str]:
    """Remove chaves de API/tokens/senhas do ambiente herdado por módulos poliglotas."""
    return {
        k: v
        for k, v in os.environ.items()
        if not any(s in k.upper() for s in _SECRET_ENV_SUBSTRINGS)
    }

SUPPORTED_LANGUAGES: dict[str, dict[str, str]] = {
    "python": {"ext": ".py", "label": "Python"},
    "javascript": {"ext": ".mjs", "label": "Node.js (JavaScript)"},
    "node": {"ext": ".mjs", "label": "Node.js (JavaScript)"},
    "typescript": {"ext": ".ts", "label": "TypeScript (Node 24+ nativo)"},
    "ts": {"ext": ".ts", "label": "TypeScript (Node 24+ nativo)"},
    "powershell": {"ext": ".ps1", "label": "PowerShell"},
    "bash": {"ext": ".sh", "label": "Bash (via WSL)"},
    "go": {"ext": ".go", "label": "Go (Host/WSL/Docker)"},
    "rust": {"ext": ".rs", "label": "Rust (Host/WSL/Docker)"},
    "c": {"ext": ".c", "label": "C (Host/WSL/Docker)"},
    "cpp": {"ext": ".cpp", "label": "C++ (Host/WSL/Docker)"},
    "java": {"ext": ".java", "label": "Java (Host/WSL/Docker)"},
    "csharp": {"ext": ".cs", "label": "C# (.NET Host/Docker)"},
    "cs": {"ext": ".cs", "label": "C# (.NET Host/Docker)"},
    "sql": {"ext": ".sql", "label": "SQL (SQLite Sandbox Nativo)"},
}


@dataclass(frozen=True)
class PolyglotRunResult:
    success: bool
    language: str
    runtime_used: str
    stdout: str
    stderr: str
    exit_code: int
    module_path: str = ""


class PolyglotEvolutionEngine:
    """Gera, compila e executa módulos em múltiplas linguagens + gerencia auto-evolução segura."""

    def __init__(
        self,
        base_dir: Path,
        polyglot_dir: Path,
        data_dir: Path,
        audit_logger: AuditLogger,
        dry_run: bool = False,
    ) -> None:
        self._base_dir = base_dir.resolve()
        self._polyglot_dir = polyglot_dir.resolve()
        self._polyglot_dir.mkdir(parents=True, exist_ok=True)
        self._backups_dir = (data_dir / "evolution_backups").resolve()
        self._evo_log = (data_dir / "logs" / "evolution_audit.jsonl").resolve()
        self._audit = audit_logger
        self._dry_run = dry_run
        self._logger = logging.getLogger("jarvis.core.polyglot")
        self._runtimes_cache: tuple[float, dict[str, dict[str, Any]]] | None = None

    def detect_runtimes(self, force: bool = False) -> dict[str, dict[str, Any]]:
        """Detecta toolchains disponíveis no Windows nativo, WSL e Docker (com cache de 120s)."""
        now = time.monotonic()
        if not force and self._runtimes_cache is not None and (now - self._runtimes_cache[0]) < 120.0:
            return self._runtimes_cache[1]
        node_bin = shutil.which("node")
        wsl_bin = shutil.which("wsl")
        docker_bin = shutil.which("docker")
        ps_bin = shutil.which("powershell")
        go_bin = shutil.which("go")
        rustc_bin = shutil.which("rustc")
        gcc_bin = shutil.which("gcc")
        gpp_bin = shutil.which("g++")
        javac_bin = shutil.which("javac")
        dotnet_bin = shutil.which("dotnet")

        result = {
            "python": {"available": True, "mode": "native", "binary": sys.executable},
            "node": {"available": node_bin is not None, "mode": "native", "binary": node_bin or ""},
            "typescript": {
                "available": node_bin is not None,
                "mode": "node_strip_types",
                "binary": node_bin or "",
            },
            "sql": {"available": True, "mode": "sqlite_sandbox", "binary": "sqlite3 (stdlib)"},
            "powershell": {"available": ps_bin is not None, "mode": "native", "binary": ps_bin or ""},
            "bash": {"available": wsl_bin is not None, "mode": "wsl", "binary": wsl_bin or ""},
            "go": {
                "available": bool(go_bin or docker_bin),
                "mode": "native" if go_bin else ("docker" if docker_bin else "unavailable"),
                "binary": go_bin or docker_bin or "",
            },
            "rust": {
                "available": bool(rustc_bin or docker_bin),
                "mode": "native" if rustc_bin else ("docker" if docker_bin else "unavailable"),
                "binary": rustc_bin or docker_bin or "",
            },
            "c": {
                "available": bool(gcc_bin or wsl_bin or docker_bin),
                "mode": "native" if gcc_bin else ("wsl" if wsl_bin else ("docker" if docker_bin else "unavailable")),
                "binary": gcc_bin or wsl_bin or docker_bin or "",
            },
            "cpp": {
                "available": bool(gpp_bin or wsl_bin or docker_bin),
                "mode": "native" if gpp_bin else ("wsl" if wsl_bin else ("docker" if docker_bin else "unavailable")),
                "binary": gpp_bin or wsl_bin or docker_bin or "",
            },
            "java": {
                "available": bool(javac_bin or wsl_bin or docker_bin),
                "mode": "native" if javac_bin else ("wsl" if wsl_bin else ("docker" if docker_bin else "unavailable")),
                "binary": javac_bin or wsl_bin or docker_bin or "",
            },
            "csharp": {
                "available": bool(dotnet_bin or docker_bin),
                "mode": "native" if dotnet_bin else ("docker" if docker_bin else "unavailable"),
                "binary": dotnet_bin or docker_bin or "",
            },
        }
        self._runtimes_cache = (now, result)
        return result

    def list_modules(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self._polyglot_dir.exists():
            return out
        for f in sorted(self._polyglot_dir.iterdir()):
            if f.is_file() and not f.name.startswith("."):
                out.append(
                    {
                        "name": f.name,
                        "stem": f.stem,
                        "ext": f.suffix.lower(),
                        "size_bytes": f.stat().st_size,
                        "path": str(f),
                    }
                )
        return out

    def create_module(
        self,
        name: str,
        language: str,
        code: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> tuple[bool, str, Path | None]:
        lang_key = language.strip().lower()
        if lang_key not in SUPPORTED_LANGUAGES:
            return False, f"Linguagem '{language}' não suportada. Use: {', '.join(sorted(SUPPORTED_LANGUAGES))}.", None

        clean_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip()).strip("_") or "module"
        ext = SUPPORTED_LANGUAGES[lang_key]["ext"]
        target = (self._polyglot_dir / f"{clean_stem}{ext}").resolve()
        if not target.is_relative_to(self._polyglot_dir):
            return False, "Nome de módulo bloqueado por segurança.", None

        # Scanner estático anti-malware / anti-exfiltração em scripts dinâmicos
        danger_flags = scan_script_safety(code, lang_key)
        if danger_flags:
            self._audit.record(
                action="polyglot_create_blocked",
                target=str(target),
                status="security_blocked",
                details=f"Padrões perigosos detectados: {', '.join(danger_flags)}",
                user_id=user_id,
                channel=channel,
            )
            return False, f"Criação bloqueada pelo firewall de segurança ({', '.join(danger_flags)}).", None

        # Se já existe, cria backup versionado automaticamente antes de sobrescrever
        if target.exists():
            self._backup_file(target, reason=f"update_polyglot_{clean_stem}")

        target.write_text(code, encoding="utf-8")
        self._audit.record(
            action="polyglot_create",
            target=str(target),
            status="success",
            details=f"Módulo {lang_key} criado ({len(code)} bytes).",
            user_id=user_id,
            channel=channel,
        )
        return True, f"Módulo poliglota '{target.name}' salvo em {target}.", target

    def run_module(
        self,
        module_name: str,
        args: list[str] | None = None,
        timeout: int = 20,
        user_id: str = "local_user",
        channel: str = "terminal",
        stdin_data: str | None = None,
    ) -> PolyglotRunResult:
        """Compila/executa um módulo armazenado em modules/polyglot/ usando o runtime adequado."""
        clean_name = module_name.strip()
        if not clean_name or any(ch in clean_name for ch in ("*", "?", "[", "]", "..", "/", "\\")):
            return PolyglotRunResult(
                success=False,
                language="unknown",
                runtime_used="none",
                stdout="",
                stderr=f"Nome de módulo inválido: '{module_name}'.",
                exit_code=1,
            )
        candidates = [self._polyglot_dir / clean_name]
        if "." not in clean_name:
            for ext in (".py", ".mjs", ".js", ".ts", ".ps1", ".sh", ".go", ".rs", ".c", ".cpp", ".java", ".cs", ".sql"):
                candidates.append(self._polyglot_dir / f"{clean_name}{ext}")
        target = next((c.resolve() for c in candidates if c.exists() and c.is_file()), None)
        if target is None or not target.is_relative_to(self._polyglot_dir):
            return PolyglotRunResult(
                success=False,
                language="unknown",
                runtime_used="none",
                stdout="",
                stderr=f"Módulo '{module_name}' não encontrado em {self._polyglot_dir}.",
                exit_code=1,
            )

        ext = target.suffix.lower()
        extra_args = [str(a) for a in (args or [])]
        cmd: list[str] | None = None
        runtime_label = "native"
        lang_label = ext.lstrip(".")
        temp_compiled_bin: Path | None = None

        if ext == ".py":
            cmd = [sys.executable, str(target), *extra_args]
            lang_label = "python"
        elif ext in {".js", ".mjs"}:
            node = shutil.which("node")
            if node:
                cmd = [node, str(target), *extra_args]
                lang_label = "javascript"
        elif ext == ".ts":
            node = shutil.which("node")
            if node:
                cmd = [node, "--experimental-strip-types", str(target), *extra_args]
                lang_label = "typescript"
                runtime_label = "node_ts_native"
        elif ext == ".ps1":
            ps = shutil.which("powershell")
            if ps:
                cmd = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(target), *extra_args]
                lang_label = "powershell"
        elif ext == ".sh":
            wsl = shutil.which("wsl")
            if wsl:
                wsl_path = self._to_wsl_path(target)
                cmd = [wsl, "bash", wsl_path, *extra_args]
                lang_label = "bash"
                runtime_label = "wsl"
        elif ext == ".go":
            go_bin = shutil.which("go")
            if go_bin:
                cmd = [go_bin, "run", str(target), *extra_args]
                lang_label = "go"
            elif docker := shutil.which("docker"):
                cmd = [
                    docker, "run", "--rm", "-v", f"{self._polyglot_dir}:/work",
                    "-w", "/work", "golang:alpine", "go", "run", target.name, *extra_args,
                ]
                lang_label = "go"
                runtime_label = "docker"
        elif ext == ".rs":
            rustc = shutil.which("rustc")
            if rustc:
                run_id = uuid.uuid4().hex[:8]
                temp_compiled_bin = Path(tempfile.gettempdir()) / f"jarvis_rs_{target.stem}_{run_id}.exe"
                lang_label = "rust"
                if self._dry_run:
                    cmd = [rustc, str(target), "-o", str(temp_compiled_bin), "&&", str(temp_compiled_bin), *extra_args]
                else:
                    comp_res = subprocess.run(  # noqa: S603
                        [rustc, str(target), "-o", str(temp_compiled_bin)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=max(10, timeout), check=False, creationflags=_CREATE_NO_WINDOW,
                        env=_sanitized_polyglot_env(),
                    )
                    if comp_res.returncode != 0:
                        return PolyglotRunResult(False, lang_label, runtime_label, comp_res.stdout.strip(), comp_res.stderr.strip(), comp_res.returncode, str(target))
                    cmd = [str(temp_compiled_bin), *extra_args]
            elif docker := shutil.which("docker"):
                run_id = uuid.uuid4().hex[:8]
                quoted_args = " ".join(shlex.quote(a) for a in extra_args)
                cmd = [
                    docker, "run", "--rm", "-v", f"{self._polyglot_dir}:/work",
                    "-w", "/work", "rust:alpine", "sh", "-c",
                    f"rustc {shlex.quote(target.name)} -o /tmp/mod_{run_id} && /tmp/mod_{run_id} {quoted_args}".strip(),
                ]
                lang_label = "rust"
                runtime_label = "docker"
        elif ext in {".c", ".cpp"}:
            is_cpp = ext == ".cpp"
            lang_label = "cpp" if is_cpp else "c"
            comp = shutil.which("g++" if is_cpp else "gcc")
            if comp:
                run_id = uuid.uuid4().hex[:8]
                temp_compiled_bin = Path(tempfile.gettempdir()) / f"jarvis_cc_{target.stem}_{run_id}.exe"
                runtime_label = "native"
                if self._dry_run:
                    cmd = [comp, "-O2", str(target), "-o", str(temp_compiled_bin), "&&", str(temp_compiled_bin), *extra_args]
                else:
                    comp_res = subprocess.run(  # noqa: S603
                        [comp, "-O2", str(target), "-o", str(temp_compiled_bin)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                        timeout=max(10, timeout), check=False, creationflags=_CREATE_NO_WINDOW,
                        env=_sanitized_polyglot_env(),
                    )
                    if comp_res.returncode != 0:
                        return PolyglotRunResult(False, lang_label, runtime_label, comp_res.stdout.strip(), comp_res.stderr.strip(), comp_res.returncode, str(target))
                    cmd = [str(temp_compiled_bin), *extra_args]
            elif wsl := shutil.which("wsl"):
                wsl_path = self._to_wsl_path(target)
                cc = "g++" if is_cpp else "gcc"
                run_id = uuid.uuid4().hex[:8]
                quoted_args = " ".join(shlex.quote(a) for a in extra_args)
                cmd = [
                    wsl, "bash", "-lc",
                    f"{cc} -O2 {shlex.quote(wsl_path)} -o /tmp/jarvis_mod_{run_id} && /tmp/jarvis_mod_{run_id} {quoted_args}; rc=$?; rm -f /tmp/jarvis_mod_{run_id}; exit $rc",
                ]
                runtime_label = "wsl"
            elif docker := shutil.which("docker"):
                cc = "g++" if is_cpp else "gcc"
                run_id = uuid.uuid4().hex[:8]
                quoted_args = " ".join(shlex.quote(a) for a in extra_args)
                cmd = [
                    docker, "run", "--rm", "-v", f"{self._polyglot_dir}:/work",
                    "-w", "/work", "gcc:latest", "sh", "-c",
                    f"{cc} -O2 {shlex.quote(target.name)} -o /tmp/jarvis_mod_{run_id} && /tmp/jarvis_mod_{run_id} {quoted_args}".strip(),
                ]
                runtime_label = "docker"

        elif ext == ".sql":
            lang_label = "sql"
            runtime_label = "sqlite_sandbox"
            if self._dry_run:
                return PolyglotRunResult(True, "sql", "sqlite_sandbox(dry-run)", f"[dry-run] sqlite3 :memory: < {target.name}", "", 0, str(target))
            try:
                import sqlite3

                sql_src = target.read_text(encoding="utf-8", errors="replace")
                conn = sqlite3.connect(":memory:")
                try:
                    cur = conn.cursor()
                    statements = [s.strip() for s in sql_src.split(";") if s.strip()]
                    rows_out: list[dict[str, Any]] = []
                    for stmt in statements:
                        cur.execute(stmt)
                        if cur.description:
                            cols = [d[0] for d in cur.description]
                            rows_out.append({"columns": cols, "rows": [list(r) for r in cur.fetchall()[:100]]})
                    conn.commit()
                finally:
                    conn.close()
                out_txt = json.dumps({"ok": True, "statements": len(statements), "results": rows_out}, ensure_ascii=False, indent=2)
                self._audit.record("polyglot_run", target.name, "success", "lang=sql runtime=sqlite_sandbox", user_id, channel)
                return PolyglotRunResult(True, "sql", "sqlite_sandbox", out_txt, "", 0, str(target))
            except Exception as exc:  # noqa: BLE001
                return PolyglotRunResult(False, "sql", "sqlite_sandbox", "", str(exc), 1, str(target))
        elif ext == ".java":
            lang_label = "java"
            java_bin = shutil.which("java")
            if java_bin:
                cmd = [java_bin, str(target), *extra_args]
                runtime_label = "native"
            elif wsl := shutil.which("wsl"):
                wsl_path = self._to_wsl_path(target)
                quoted_args = " ".join(shlex.quote(a) for a in extra_args)
                cmd = [wsl, "bash", "-lc", f"java {shlex.quote(wsl_path)} {quoted_args}".strip()]
                runtime_label = "wsl"
            elif docker := shutil.which("docker"):
                cmd = [
                    docker, "run", "--rm", "-v", f"{self._polyglot_dir}:/work",
                    "-w", "/work", "eclipse-temurin:21-jdk-alpine", "java", target.name, *extra_args,
                ]
                runtime_label = "docker"
        elif ext == ".cs":
            lang_label = "csharp"
            dotnet = shutil.which("dotnet")
            if dotnet:
                cmd = [dotnet, "script", str(target), *extra_args]
                runtime_label = "native"
            elif docker := shutil.which("docker"):
                quoted_args = " ".join(shlex.quote(a) for a in extra_args)
                cmd = [
                    docker, "run", "--rm", "-v", f"{self._polyglot_dir}:/work",
                    "-w", "/work", "mcr.microsoft.com/dotnet/sdk:8.0", "bash", "-lc",
                    f"mkdir -p /tmp/csapp && cd /tmp/csapp && dotnet new console --force >/dev/null && cp /work/{shlex.quote(target.name)} Program.cs && dotnet run -- {quoted_args}".strip(),
                ]
                runtime_label = "docker"

        if cmd is None:
            return PolyglotRunResult(
                success=False,
                language=lang_label,
                runtime_used="unavailable",
                stdout="",
                stderr=f"Nenhum runtime disponível para executar '{target.name}'.",
                exit_code=127,
                module_path=str(target),
            )

        if self._dry_run:
            return PolyglotRunResult(
                success=True,
                language=lang_label,
                runtime_used=f"{runtime_label}(dry-run)",
                stdout=f"[dry-run] {' '.join(cmd)}",
                stderr="",
                exit_code=0,
                module_path=str(target),
            )

        try:
            completed = subprocess.run(  # noqa: S603
                cmd,
                input=stdin_data,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max(5, timeout),
                check=False,
                cwd=str(self._polyglot_dir),
                env=_sanitized_polyglot_env(),
                creationflags=_CREATE_NO_WINDOW,
            )
            ok = completed.returncode == 0
            self._audit.record(
                action="polyglot_run",
                target=target.name,
                status="success" if ok else "failed",
                details=f"lang={lang_label} runtime={runtime_label} rc={completed.returncode}",
                user_id=user_id,
                channel=channel,
            )
            return PolyglotRunResult(
                success=ok,
                language=lang_label,
                runtime_used=runtime_label,
                stdout=(completed.stdout or "").strip(),
                stderr=(completed.stderr or "").strip(),
                exit_code=completed.returncode,
                module_path=str(target),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return PolyglotRunResult(
                success=False,
                language=lang_label,
                runtime_used=runtime_label,
                stdout="",
                stderr=str(exc),
                exit_code=1,
                module_path=str(target),
            )
        finally:
            if temp_compiled_bin is not None:
                try:
                    temp_compiled_bin.unlink(missing_ok=True)
                except OSError:
                    pass

    def run_module_json(
        self,
        module_name: str,
        payload: dict[str, Any],
        timeout_seconds: int = 15,
        user_id: str = "local_user",
        channel: str = "polyglot_json",
    ) -> tuple[bool, Any, str]:
        """Executa um módulo poliglota via contrato JSON (stdin -> stdout) com validação rigorosa."""
        raw_in = json.dumps(payload, ensure_ascii=False)
        res = self.run_module(
            module_name=module_name,
            timeout=timeout_seconds,
            user_id=user_id,
            channel=channel,
            stdin_data=raw_in,
        )
        if not res.success:
            return False, None, res.stderr or f"Exit code {res.exit_code}"
        if self._dry_run:
            return True, {"dry_run": True, "stdout": res.stdout}, ""
        text = res.stdout.strip()
        if not text:
            return False, None, "Módulo poliglota retornou stdout vazio."
        try:
            return True, json.loads(text), ""
        except json.JSONDecodeError as exc:
            return False, None, f"Saída JSON inválida do módulo '{module_name}': {exc}"

    @staticmethod
    def _to_wsl_path(win_path: Path) -> str:
        raw = str(win_path.resolve()).replace("\\", "/")
        if len(raw) >= 2 and raw[1] == ":":
            drive = raw[0].lower()
            return f"/mnt/{drive}{raw[2:]}"
        return raw

    # ------------------------------------------------------------------
    # Auto-Aperfeiçoamento Seguro (Backup + Validação + Aprovação + Rollback)
    # ------------------------------------------------------------------
    def _backup_file(self, target: Path, reason: str) -> Path:
        stamp = local_now().strftime("%Y%m%d_%H%M%S_%f")
        backup_dir = self._backups_dir / f"{stamp}_{target.stem}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        dest = backup_dir / target.name
        shutil.copy2(target, dest)
        meta = {
            "timestamp": local_now().isoformat(timespec="seconds"),
            "original_path": str(target),
            "backup_path": str(dest),
            "reason": reason,
        }
        (backup_dir / "manifest.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            self._evo_log.parent.mkdir(parents=True, exist_ok=True)
            with self._evo_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(meta, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return dest

    def propose_safe_evolution(
        self,
        relative_target: str,
        new_content: str,
        reason: str,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Propõe uma mudança de código com validação prévia, backup automático e confirmação explícita."""
        target = (self._base_dir / relative_target.strip()).resolve()
        if not target.is_relative_to(self._base_dir):
            return ActionResult(success=False, message="Bloqueado: evolução só pode atuar dentro do projeto JARVIS.")
        if is_sensitive_filename(target.name, target.suffix, target.parts) or target.name.lower() in {
            "security.py",
            "permissions.py",
        }:
            return ActionResult(
                success=False,
                message="Bloqueado por segurança: arquivos de credenciais e núcleos de segurança não podem ser alterados automaticamente.",
            )

        # Validação sintática prévia para arquivos Python
        if target.suffix.lower() == ".py":
            try:
                compile(new_content, str(target), "exec")
            except SyntaxError as exc:
                return ActionResult(success=False, message=f"Evolução rejeitada na validação sintática Python: {exc}")

        def _apply_evolution() -> ActionResult:
            backup_path: Path | None = None
            if target.exists():
                backup_path = self._backup_file(target, reason=reason)
            if not self._dry_run:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(new_content, encoding="utf-8")
            self._audit.record(
                action="safe_evolution_apply",
                target=str(target),
                status="dry_run" if self._dry_run else "success",
                details=f"reason={reason} | backup={backup_path or 'new_file'}",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=(
                    f"Evolução aplicada com segurança em '{relative_target}'. "
                    + (f"Backup salvo em: {backup_path}" if backup_path else "Novo arquivo criado.")
                ),
                data={"target": str(target), "backup": str(backup_path) if backup_path else ""},
                audit_logged=True,
            )

        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="safe_evolution",
            target=relative_target,
            summary=f"Aplicar evolução segura em '{relative_target}' ({reason}) com backup automático",
            execute_callback=_apply_evolution,
        )
        return ActionResult(
            success=True,
            message=(
                f"Evolução validada para '{relative_target}' ({reason}). "
                "Um backup automático da versão anterior será gravado. Responda 'sim' para aplicar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
        )

    def rollback_last_evolution(self) -> tuple[bool, str]:
        """Restaura o backup mais recente gravado pelo motor de auto-evolução validando perímetro."""
        if not self._backups_dir.exists():
            return False, "Nenhum backup de evolução disponível para restaurar."
        manifests = sorted(self._backups_dir.glob("*/manifest.json"), reverse=True)
        if not manifests:
            return False, "Nenhum backup de evolução disponível para restaurar."
        try:
            chosen = manifests[0]
            meta = json.loads(chosen.read_text(encoding="utf-8"))
            orig = Path(meta["original_path"]).resolve()
            bkp = Path(meta["backup_path"]).resolve()
            if not orig.is_relative_to(self._base_dir) or not bkp.is_relative_to(self._backups_dir):
                return False, "Bloqueado por segurança: caminho do manifesto de backup fora do perímetro do projeto."
            if not bkp.exists():
                return False, f"Arquivo de backup ausente: {bkp}"
            if not self._dry_run:
                shutil.copy2(bkp, orig)
                # Marca o manifesto como restaurado para permitir rollbacks sucessivos sem loop
                chosen.rename(chosen.with_name("manifest.restored.json"))
            self._audit.record(
                action="safe_evolution_rollback",
                target=str(orig),
                status="dry_run" if self._dry_run else "success",
                details=f"Restaurado a partir de {bkp}",
            )
            return True, f"Rollback concluído: '{orig.name}' restaurado a partir de {bkp.parent.name}."
        except (OSError, json.JSONDecodeError, KeyError) as exc:
            return False, f"Falha no rollback: {exc}"
