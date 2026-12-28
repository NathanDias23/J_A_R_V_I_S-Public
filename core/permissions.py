"""Política de permissões, whitelist de diretórios e proteção contra ações destrutivas."""

from __future__ import annotations

import os
from pathlib import Path

from core.config import PCControlConfig
from core.models import PermissionDecision, SecurityLevel
from core.security import is_sensitive_filename

_ALWAYS_CONFIRM_ACTIONS: frozenset[str] = frozenset(
    {
        "delete_file",
        "delete_dir",
        "move_files",
        "terminate_process",
        "run_routine",
        "empty_recycle_bin",
        "restart_pc",
        "shutdown_pc",
        "run_system_command",
        "ultron_pilot_exec",
        "send_email",
        "send_whatsapp",
    }
)


class PermissionPolicy:
    """Valida se operações no sistema operacional são permitidas ou exigem confirmação."""

    def __init__(self, pc_config: PCControlConfig) -> None:
        self._config = pc_config
        self._execution_mode = pc_config.execution_mode if pc_config.execution_mode in {"direct", "safe"} else "safe"

    @property
    def execution_mode(self) -> str:
        return self._execution_mode

    def set_execution_mode(self, mode: str) -> tuple[bool, str]:
        clean = mode.strip().lower()
        aliases = {
            "direct": "direct",
            "direto": "direct",
            "autonomo": "direct",
            "autônomo": "direct",
            "safe": "safe",
            "seguro": "safe",
            "confirmacao": "safe",
            "confirmação": "safe",
        }
        resolved = aliases.get(clean)
        if resolved is None:
            return False, "Modo inválido. Use 'direto' ou 'seguro'."
        self._execution_mode = resolved
        desc = (
            "execução imediata sob comando explícito com auditoria"
            if resolved == "direct"
            else "confirmação em 2 etapas para ações sensíveis"
        )
        return True, f"Modo de controle do PC definido para '{resolved}' ({desc})."

    @property
    def full_filesystem_access(self) -> bool:
        return bool(self._config.full_filesystem_access)

    @property
    def allowed_directories(self) -> dict[str, Path]:
        return dict(self._config.allowed_directories)

    def resolve_path(self, raw_target: str) -> Path | None:
        """Resolve apelidos de diretórios permitidos (ex.: 'documentos/notas.txt') ou caminhos."""
        cleaned = raw_target.strip().strip('"').strip("'")
        if not cleaned:
            return None

        normalized_slashes = cleaned.replace("\\", "/")
        parts = [p for p in normalized_slashes.split("/") if p]
        if parts:
            alias_key = parts[0].lower()
            if alias_key in self._config.allowed_directories:
                base = self._config.allowed_directories[alias_key]
                sub_parts = parts[1:]
                return (base.joinpath(*sub_parts)).resolve()

        expanded = os.path.expandvars(os.path.expanduser(cleaned))
        candidate = Path(expanded)
        if not candidate.is_absolute():
            # Tenta localizar dentro dos diretórios permitidos na ordem configurada
            for base_dir in self._config.allowed_directories.values():
                possible = (base_dir / candidate).resolve()
                if possible.exists() and self._is_within_allowed(possible):
                    return possible
            # Fallback para o primeiro diretório permitido (ex.: projeto/documentos) para validação posterior
            if "projeto" in self._config.allowed_directories:
                return (self._config.allowed_directories["projeto"] / candidate).resolve()
            return candidate.resolve()

        return candidate.resolve()

    def _is_protected_system_path(self, target_path: Path) -> bool:
        """Protege núcleo crítico do Windows (System32, SysWOW64, Boot) contra exclusão/alteração acidental."""
        resolved_target = target_path.resolve()
        # Nunca permitir excluir raiz inteira de unidade (ex.: C:\ ou D:\)
        if resolved_target == Path(resolved_target.anchor):
            return True
        for sys_root in self._config.protected_system_paths:
            resolved_sys = sys_root.resolve()
            if resolved_target == resolved_sys or resolved_target.is_relative_to(resolved_sys):
                return True
        return False

    def _is_within_allowed(self, target_path: Path) -> bool:
        resolved_target = target_path.resolve()
        for allowed_root in self._config.allowed_directories.values():
            resolved_root = allowed_root.resolve()
            if resolved_target == resolved_root or resolved_target.is_relative_to(resolved_root):
                return True
        return False

    def check_path_access(
        self,
        raw_target: str,
        action: str = "read",
    ) -> PermissionDecision:
        """Valida acesso a arquivos ou pastas respeitando modo direto/autônomo e proteções críticas."""
        try:
            resolved = self.resolve_path(raw_target)
        except (OSError, ValueError, RuntimeError):
            resolved = None
        if resolved is None:
            return PermissionDecision(
                allowed=False,
                security_level=SecurityLevel.BLOCKED,
                reason="Caminho vazio ou inválido.",
            )

        action_norm = action.strip().lower()
        is_mutating = action_norm in {"delete_file", "delete_dir", "move_files", "write", "organize_dir"}

        # Proteção absoluta contra destruição de System32 / raiz de disco
        if is_mutating and self._is_protected_system_path(resolved):
            return PermissionDecision(
                allowed=False,
                security_level=SecurityLevel.BLOCKED,
                reason=f"Ação bloqueada por proteção crítica do Windows: '{resolved}' é um caminho essencial do sistema.",
                resolved_path=resolved,
            )

        if not self._config.full_filesystem_access and not self._is_within_allowed(resolved):
            allowed_list = ", ".join(self._config.allowed_directories.keys()) or "(nenhum)"
            return PermissionDecision(
                allowed=False,
                security_level=SecurityLevel.BLOCKED,
                reason=(
                    f"Acesso negado: '{resolved}' está fora dos diretórios autorizados "
                    f"({allowed_list})."
                ),
                resolved_path=resolved,
            )

        # Bloqueia leitura/alteração de arquivos de segredos (.env, chaves privadas, OAuth tokens, trilha audit, etc.)
        fname_lower = resolved.name.lower()
        blocked_names = set(self._config.blocked_file_names)
        if fname_lower in blocked_names or is_sensitive_filename(
            resolved.name, resolved.suffix, resolved.parts
        ):
            return PermissionDecision(
                allowed=False,
                security_level=SecurityLevel.BLOCKED,
                reason=(
                    f"Acesso bloqueado por segurança: '{resolved.name}' é um arquivo protegido "
                    "com credenciais, chaves privadas ou auditoria."
                ),
                resolved_path=resolved,
            )

        if action_norm == "open_file" and resolved.is_file():
            ext = resolved.suffix.lower()
            if ext in self._config.blocked_file_extensions:
                return PermissionDecision(
                    allowed=False,
                    security_level=SecurityLevel.BLOCKED,
                    reason=(
                        f"Abertura bloqueada por segurança: arquivos '{ext}' não podem ser "
                        "executados diretamente pelo comando genérico de abertura."
                    ),
                    resolved_path=resolved,
                )

        if action_norm in self._config.confirmation_required_actions or action_norm in _ALWAYS_CONFIRM_ACTIONS:
            # Segurança Fase 3: a confirmação em duas etapas NUNCA é pulada em ações sensíveis/destrutivas
            return PermissionDecision(
                allowed=True,
                requires_confirmation=True,
                security_level=SecurityLevel.SENSITIVE,
                reason=f"Ação '{action_norm}' é sensível e sempre requer confirmação explícita em 2 etapas.",
                resolved_path=resolved,
            )

        return PermissionDecision(
            allowed=True,
            requires_confirmation=False,
            security_level=SecurityLevel.SAFE,
            reason="Caminho autorizado.",
            resolved_path=resolved,
        )

    def requires_confirmation_for(self, action_name: str, default_in_safe: bool = True) -> bool:
        """Indica se uma ação do SO exige confirmação; ações sensíveis NUNCA pulam confirmação em 2 etapas."""
        act = action_name.strip().lower()
        if act in self._config.confirmation_required_actions or act in _ALWAYS_CONFIRM_ACTIONS:
            return True
        if self._execution_mode == "direct":
            return False
        return default_in_safe

    def check_process_termination(self, process_name: str) -> PermissionDecision:
        """Avalia encerramento de processos, bloqueando processos críticos do sistema."""
        cleaned = Path(process_name.strip()).name.lower()
        if not cleaned:
            return PermissionDecision(
                allowed=False,
                security_level=SecurityLevel.BLOCKED,
                reason="Nome de processo inválido.",
            )

        stem = cleaned[:-4] if cleaned.endswith(".exe") else cleaned
        candidates = {cleaned, stem, f"{stem}.exe"}
        protected_raw = set(self._config.protected_processes)
        protected = set()
        for p in protected_raw:
            p_low = p.strip().lower()
            p_stem = p_low[:-4] if p_low.endswith(".exe") else p_low
            protected.update({p_low, p_stem, f"{p_stem}.exe"})

        if candidates & protected:
            return PermissionDecision(
                allowed=False,
                security_level=SecurityLevel.BLOCKED,
                reason=f"Ação bloqueada: '{process_name}' é um processo crítico protegido do Windows.",
            )

        return PermissionDecision(
            allowed=True,
            requires_confirmation=True,
            security_level=SecurityLevel.SENSITIVE,
            reason=f"Encerrar o processo '{process_name}' sempre requer confirmação explícita em 2 etapas.",
        )

    def check_routine_execution(self, routine_name: str) -> PermissionDecision:
        """Avalia execução de rotinas locais pré-aprovadas no config.json."""
        key = routine_name.strip().lower()
        routine = self._config.approved_routines.get(key)
        if routine is None:
            return PermissionDecision(
                allowed=False,
                security_level=SecurityLevel.BLOCKED,
                reason=f"Rotina '{routine_name}' não está na lista de rotinas aprovadas.",
            )

        needs_confirm = bool(routine.requires_confirmation)
        return PermissionDecision(
            allowed=True,
            requires_confirmation=needs_confirm,
            security_level=SecurityLevel.SENSITIVE if needs_confirm else SecurityLevel.MODERATE,
            reason="Rotina aprovada encontrada.",
        )
