"""Diagnóstico de saúde do PC e limpeza segura de arquivos temporários com confirmação e auditoria."""

from __future__ import annotations

import csv
import io
import logging
import os
import platform
import re
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.config import PCControlConfig
from core.logging_config import AuditLogger
from core.models import ActionResult, PendingConfirmation, local_now

_FORBIDDEN_CLEANUP_NAMES = {"windows", "system32", "program files", "program files (x86)", "users"}


@dataclass(frozen=True)
class TempScanSummary:
    """Resumo da inspeção de diretórios temporários seguros do usuário."""

    directories_scanned: tuple[str, ...]
    total_files: int
    eligible_files: int
    eligible_bytes: int
    skipped_recent_files: int
    min_age_hours: int
    eligible_paths: tuple[Path, ...]

    @property
    def eligible_mb(self) -> float:
        return round(self.eligible_bytes / (1024 * 1024), 2)


@dataclass(frozen=True)
class PCHealthReport:
    """Relatório estruturado de saúde, desempenho e higiene do computador."""

    score: int
    status_label: str
    hostname: str
    os_info: str
    cpu_cores: int
    cpu_percent: float | None
    ram_used_gb: float | None
    ram_total_gb: float | None
    ram_percent: float | None
    disk_free_gb: float
    disk_total_gb: float
    disk_used_percent: float
    uptime_hours: float | None
    top_processes: tuple[dict[str, Any], ...]
    temp_summary: TempScanSummary
    recommendations: tuple[str, ...]
    observed_at: str


class SystemMaintenanceManager:
    """Executa diagnóstico completo de saúde do PC e limpeza segura de temporários em 2 etapas."""

    def __init__(self, pc_config: PCControlConfig) -> None:
        self._config = pc_config
        self._logger = logging.getLogger("jarvis.integrations.windows.maintenance")

    @staticmethod
    def _is_safe_temp_root(path: Path) -> bool:
        """Garante que o diretório alvo nunca seja raiz de disco nem pasta crítica do SO."""
        try:
            resolved = path.resolve()
        except OSError:
            return False
        if not resolved.exists() or not resolved.is_dir():
            return False
        # Nunca aceitar raiz de unidade (ex.: C:\) ou pastas de 1 nível do sistema
        if resolved == resolved.parent:
            return False
        if resolved.name.lower() in _FORBIDDEN_CLEANUP_NAMES:
            return False
        if len(resolved.parts) <= 2:
            return False
        return True

    def scan_temp_directories(
        self,
        min_age_hours: int | None = None,
        max_files: int = 3000,
    ) -> TempScanSummary:
        """Inspeciona somente pastas temporárias seguras sem apagar nenhum arquivo."""
        age_hours = self._config.temp_cleanup_min_age_hours if min_age_hours is None else max(0, int(min_age_hours))
        cutoff = time.time() - (age_hours * 3600)

        scanned_dirs: list[str] = []
        eligible_paths: list[Path] = []
        total_files = 0
        eligible_bytes = 0
        skipped_recent = 0

        for raw_dir in self._config.safe_temp_directories:
            if not self._is_safe_temp_root(raw_dir):
                continue
            resolved_dir = raw_dir.resolve()
            scanned_dirs.append(str(resolved_dir))
            try:
                for root, _dirs, files in os.walk(resolved_dir):
                    for fname in files:
                        fpath = Path(root) / fname
                        if fpath.is_symlink():
                            continue
                        total_files += 1
                        try:
                            st = fpath.stat()
                        except OSError:
                            continue
                        if age_hours > 0 and st.st_mtime > cutoff:
                            skipped_recent += 1
                            continue
                        if len(eligible_paths) < max_files:
                            eligible_bytes += st.st_size
                            eligible_paths.append(fpath)
            except OSError as exc:
                self._logger.debug("Erro parcial ao inspecionar temp '%s': %s", resolved_dir, exc)

        return TempScanSummary(
            directories_scanned=tuple(scanned_dirs),
            total_files=total_files,
            eligible_files=len(eligible_paths),
            eligible_bytes=eligible_bytes,
            skipped_recent_files=skipped_recent,
            min_age_hours=age_hours,
            eligible_paths=tuple(eligible_paths),
        )

    def list_top_processes(self, limit: int = 6) -> list[dict[str, Any]]:
        """Lista os processos que mais consomem RAM (usa psutil ou fallback nativo tasklist)."""
        try:
            import psutil  # type: ignore[import-not-found]

            procs: list[dict[str, Any]] = []
            for p in psutil.process_iter(["pid", "name", "memory_info"]):
                try:
                    mem = p.info.get("memory_info")
                    mem_mb = round((mem.rss if mem else 0) / (1024 * 1024), 1)
                    procs.append({"name": str(p.info.get("name") or "?"), "pid": int(p.info["pid"]), "ram_mb": mem_mb})
                except Exception:  # noqa: BLE001
                    continue
            procs.sort(key=lambda x: x["ram_mb"], reverse=True)
            return procs[: max(1, limit)]
        except ImportError:
            pass

        if platform.system().lower() != "windows":
            return []

        try:
            completed = subprocess.run(  # noqa: S603, S607
                ["tasklist", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if completed.returncode != 0 or not completed.stdout:
                return []
            agg: dict[str, dict[str, Any]] = {}
            reader = csv.reader(io.StringIO(completed.stdout))
            for row in reader:
                if len(row) < 5:
                    continue
                name = row[0].strip()
                pid_str = row[1].strip()
                mem_digits = re.sub(r"[^\d]", "", row[4])
                if not name or not mem_digits:
                    continue
                mem_mb = round(int(mem_digits) / 1024.0, 1)
                if name in agg:
                    agg[name]["ram_mb"] = round(agg[name]["ram_mb"] + mem_mb, 1)
                    agg[name]["instances"] += 1
                else:
                    agg[name] = {
                        "name": name,
                        "pid": int(pid_str) if pid_str.isdigit() else 0,
                        "ram_mb": mem_mb,
                        "instances": 1,
                    }
            ranked = sorted(agg.values(), key=lambda x: x["ram_mb"], reverse=True)
            return ranked[: max(1, limit)]
        except (OSError, subprocess.SubprocessError):
            return []

    def run_health_diagnostic(
        self,
        system_sensor: Any,
        knowledge_base: Any = None,
    ) -> PCHealthReport:
        """Executa diagnóstico completo de saúde do PC sem modificar nenhum arquivo."""
        snap = system_sensor.collect()
        temp_summary = self.scan_temp_directories()
        top_procs = self.list_top_processes(limit=6)

        score = 100
        recs: list[str] = []

        if snap.cpu_percent is not None:
            if snap.cpu_percent >= 90:
                score -= 22
                recs.append(f"Uso de CPU muito alto ({snap.cpu_percent:.0f}%): verifique processos intensivos.")
            elif snap.cpu_percent >= 75:
                score -= 10
                recs.append(f"CPU em carga elevada ({snap.cpu_percent:.0f}%).")

        if snap.ram_percent is not None:
            if snap.ram_percent >= 90:
                score -= 25
                recs.append(f"Memória RAM crítica ({snap.ram_percent:.0f}%): feche abas ou aplicativos ociosos.")
            elif snap.ram_percent >= 80:
                score -= 12
                recs.append(f"Uso de RAM elevado ({snap.ram_percent:.0f}%).")

        if snap.disk_used_percent >= 92:
            score -= 25
            recs.append(f"Disco local quase cheio ({snap.disk_used_percent:.1f}% em uso, {snap.disk_free_gb:.1f} GB livres).")
        elif snap.disk_used_percent >= 82:
            score -= 10
            recs.append(f"Espaço em disco ficando restrito ({snap.disk_free_gb:.1f} GB livres).")

        if temp_summary.eligible_mb >= 500:
            score -= 12
            recs.append(
                f"{temp_summary.eligible_mb:.1f} MB de temporários antigos ({temp_summary.eligible_files} arquivos). "
                "Use 'limpar temporarios' para revisão e limpeza segura."
            )
        elif temp_summary.eligible_mb >= 100:
            score -= 5
            recs.append(
                f"{temp_summary.eligible_mb:.1f} MB recuperáveis em pastas temporárias (comando 'limpar temporarios')."
            )

        if snap.uptime_hours is not None and snap.uptime_hours >= 168:
            score -= 5
            recs.append(f"Sistema ligado há {snap.uptime_hours:.0f}h (~{snap.uptime_hours / 24:.1f} dias): considere reiniciar em breve.")

        if knowledge_base is not None:
            try:
                kb_st = knowledge_base.get_status(refresh=False)
                if kb_st.pending_sync_count > 0:
                    recs.append(
                        f"Há {kb_st.pending_sync_count} item(ns) no fallback local aguardando 'sincronizar hd'."
                    )
            except Exception:  # noqa: BLE001
                pass

        if not recs:
            recs.append("Todos os indicadores principais estão saudáveis e dentro da normalidade.")

        score = max(0, min(100, score))
        status_label = "Excelente" if score >= 85 else ("Atenção" if score >= 65 else "Crítico")

        return PCHealthReport(
            score=score,
            status_label=status_label,
            hostname=snap.hostname,
            os_info=snap.os_info,
            cpu_cores=snap.cpu_cores,
            cpu_percent=snap.cpu_percent,
            ram_used_gb=snap.ram_used_gb,
            ram_total_gb=snap.ram_total_gb,
            ram_percent=snap.ram_percent,
            disk_free_gb=snap.disk_free_gb,
            disk_total_gb=snap.disk_total_gb,
            disk_used_percent=snap.disk_used_percent,
            uptime_hours=snap.uptime_hours,
            top_processes=tuple(top_procs),
            temp_summary=temp_summary,
            recommendations=tuple(recs),
            observed_at=local_now().strftime("%Y-%m-%d %H:%M:%S"),
        )

    @staticmethod
    def format_health_report(report: PCHealthReport) -> str:
        cpu_txt = (
            f"{report.cpu_percent:.1f}% ({report.cpu_cores} núcleos)"
            if report.cpu_percent is not None
            else f"{report.cpu_cores} núcleos"
        )
        ram_txt = (
            f"{report.ram_used_gb:.1f}/{report.ram_total_gb:.1f} GB ({report.ram_percent:.0f}%)"
            if report.ram_total_gb is not None and report.ram_used_gb is not None and report.ram_percent is not None
            else "indisponível"
        )
        uptime_txt = f" | Uptime: {report.uptime_hours:.1f}h" if report.uptime_hours is not None else ""

        lines = [
            f"Diagnóstico de Saúde do PC — Pontuação: {report.score}/100 ({report.status_label})",
            f"  - Host/SO: {report.hostname} | {report.os_info}{uptime_txt}",
            f"  - CPU: {cpu_txt} | RAM: {ram_txt}",
            f"  - Disco Local: {report.disk_free_gb:.1f} GB livres de {report.disk_total_gb:.1f} GB ({report.disk_used_percent:.1f}% em uso)",
            (
                f"  - Temporários seguros (> {report.temp_summary.min_age_hours}h): "
                f"{report.temp_summary.eligible_files} arquivo(s) elegível(is) (~{report.temp_summary.eligible_mb:.2f} MB) "
                f"de {report.temp_summary.total_files} inspecionado(s)"
            ),
        ]
        if report.top_processes:
            top_str = ", ".join(f"{p['name']} ({p['ram_mb']:.0f} MB)" for p in report.top_processes[:5])
            lines.append(f"  - Maiores consumos de RAM: {top_str}")

        lines.append("  - Recomendações:")
        for rec in report.recommendations:
            lines.append(f"      * {rec}")
        return "\n".join(lines)

    def request_safe_temp_cleanup(
        self,
        audit_logger: AuditLogger,
        dry_run: bool = False,
        min_age_hours: int | None = None,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> ActionResult:
        """Gera pré-relatório de limpeza segura de temporários e exige confirmação explícita."""
        summary = self.scan_temp_directories(min_age_hours=min_age_hours)
        if not summary.directories_scanned:
            return ActionResult(
                success=False,
                message="Nenhum diretório temporário seguro encontrado ou configurado em pc_control.safe_temp_directories.",
            )

        if summary.eligible_files == 0:
            audit_logger.record(
                action="temp_cleanup",
                target=", ".join(summary.directories_scanned),
                status="noop",
                details=f"Nenhum arquivo temporário elegível (> {summary.min_age_hours}h).",
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=(
                    f"Pastas temporárias já estão limpas ({summary.skipped_recent_files} arquivo(s) recente(s) "
                    f"com menos de {summary.min_age_hours}h preservado(s) por segurança)."
                ),
                data={"eligible_files": 0, "eligible_mb": 0.0},
                audit_logged=True,
            )

        eligible_snapshot = list(summary.eligible_paths)
        safe_roots = [Path(d).resolve() for d in summary.directories_scanned]

        def _execute_cleanup() -> ActionResult:
            removed_count = 0
            skipped_locked = 0
            freed_bytes = 0

            for fpath in eligible_snapshot:
                try:
                    resolved = fpath.resolve()
                    if not any(resolved.is_relative_to(root) for root in safe_roots):
                        skipped_locked += 1
                        continue
                    if not resolved.exists() or not resolved.is_file() or resolved.is_symlink():
                        continue
                    fsize = resolved.stat().st_size
                    if not dry_run:
                        resolved.unlink()
                    removed_count += 1
                    freed_bytes += fsize
                except OSError:
                    skipped_locked += 1

            # Remove apenas subpastas vazias criadas dentro dos diretórios temporários (nunca a raiz)
            if not dry_run:
                for root in safe_roots:
                    try:
                        for dirpath, _dirnames, _filenames in os.walk(root, topdown=False):
                            d = Path(dirpath).resolve()
                            if d != root and d.is_relative_to(root):
                                try:
                                    d.rmdir()
                                except OSError:
                                    pass
                    except OSError:
                        pass

            freed_mb = round(freed_bytes / (1024 * 1024), 2)
            details = (
                f"{removed_count} arquivo(s) removido(s) ({freed_mb:.2f} MB liberados), "
                f"{skipped_locked} em uso/ignorado(s)."
            )
            audit_logger.record(
                action="temp_cleanup",
                target=", ".join(summary.directories_scanned),
                status="dry_run" if dry_run else "success",
                details=details,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(
                success=True,
                message=(
                    f"Limpeza segura concluída{' (simulação)' if dry_run else ''}: "
                    f"{removed_count} arquivo(s) removido(s), ~{freed_mb:.2f} MB liberados "
                    f"({skipped_locked} arquivo(s) em uso preservado(s))."
                ),
                data={
                    "removed_files": removed_count,
                    "skipped_locked": skipped_locked,
                    "freed_mb": freed_mb,
                    "dry_run": dry_run,
                },
                audit_logged=True,
            )

        target_desc = f"{summary.eligible_files} temporário(s) (~{summary.eligible_mb:.2f} MB)"
        pending = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type="temp_cleanup",
            target=", ".join(summary.directories_scanned),
            summary=(
                f"Limpar {target_desc} com mais de {summary.min_age_hours}h em: "
                + ", ".join(summary.directories_scanned)
            ),
            execute_callback=_execute_cleanup,
        )
        audit_logger.record(
            action="temp_cleanup",
            target=", ".join(summary.directories_scanned),
            status="pending_confirmation",
            details=f"Pré-análise: {target_desc}; {summary.skipped_recent_files} recente(s) preservado(s).",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=(
                f"Pré-relatório de Limpeza Segura:\n"
                f"  - Pastas alvo: {', '.join(summary.directories_scanned)}\n"
                f"  - Elegíveis (> {summary.min_age_hours}h): {summary.eligible_files} arquivo(s) (~{summary.eligible_mb:.2f} MB)\n"
                f"  - Preservados (recentes): {summary.skipped_recent_files} arquivo(s)\n"
                "Deseja executar a limpeza segura agora? Responda 'sim' para confirmar ou 'não' para cancelar."
            ),
            data={
                "eligible_files": summary.eligible_files,
                "eligible_mb": summary.eligible_mb,
                "directories": list(summary.directories_scanned),
            },
            requires_confirmation=True,
            pending_confirmation=pending,
            audit_logged=True,
        )
