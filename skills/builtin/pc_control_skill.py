"""Skill de controle local do PC (aplicativos, pastas, arquivos, rotinas e ações sensíveis)."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from core.router import extract_original_tail, normalize_text
from skills.base import BaseSkill

_LIST_APPS_PHRASES = {"listar apps", "apps", "aplicativos", "apps disponiveis", "aplicativos configurados"}
_LIST_DIRS_PHRASES = {
    "pastas permitidas",
    "diretorios permitidos",
    "listar pastas permitidas",
    "pastas autorizadas",
}
_LIST_ROUTINES_PHRASES = {"rotinas aprovadas", "listar rotinas", "rotinas"}
_PC_HEALTH_PHRASES = {
    "diagnostico pc",
    "diagnostico do pc",
    "saude do pc",
    "saude pc",
    "verificar saude do pc",
    "verificar pc",
    "checar pc",
    "auditoria de saude",
}
_TEMP_CLEANUP_PHRASES = {
    "limpar temporarios",
    "limpar arquivos temporarios",
    "limpeza segura",
    "limpar cache",
    "limpar cache do pc",
    "limpar temp",
}
_TAKE_CONTROL_ON_PHRASES = {
    "assumir controle",
    "assumir controle do pc",
    "modo assumir controle",
    "ativar controle total",
}
_TAKE_CONTROL_OFF_PHRASES = {
    "liberar controle",
    "liberar controle do pc",
    "sair do modo controle",
    "desativar controle total",
}
_VOL_UP_PHRASES = {"aumentar volume", "subir volume", "volume mais", "aumentar volume do pc"}
_VOL_DOWN_PHRASES = {"diminuir volume", "abaixar volume", "baixar volume", "volume menos", "diminuir volume do pc"}
_VOL_MUTE_PHRASES = {"mutar volume", "mutar pc", "silenciar pc", "tirar som do pc"}

_EMPTY_RECYCLE_PHRASES = {
    "esvaziar lixeira",
    "esvaziar a lixeira",
    "limpar lixeira",
    "limpar a lixeira",
    "esvazia lixeira",
    "esvazia a lixeira",
    "apagar lixeira",
    "limpa a lixeira",
}
_STATUS_RECYCLE_PHRASES = {
    "status lixeira",
    "status da lixeira",
    "quanto tem na lixeira",
    "ver lixeira",
    "checar lixeira",
}
_RESTART_PC_PHRASES = {
    "reiniciar pc",
    "reiniciar o pc",
    "reiniciar computador",
    "reiniciar o computador",
    "reiniciar maquina",
    "reiniciar a maquina",
    "reinicia o pc",
    "reinicia o computador",
}
_SHUTDOWN_PC_PHRASES = {
    "desligar pc",
    "desligar o pc",
    "desligar computador",
    "desligar o computador",
    "desliga o pc",
    "desliga o computador",
}
_ABORT_POWER_PHRASES = {
    "cancelar reinicio",
    "cancelar desligamento",
    "abortar reinicio",
    "abortar desligamento",
    "nao reiniciar",
    "nao desligar",
}
_LOCK_PC_PHRASES = {
    "bloquear pc",
    "bloquear o pc",
    "bloquear computador",
    "bloquear o computador",
    "bloquear tela",
    "bloquear a tela",
    "trancar pc",
    "trancar tela",
}
_SLEEP_PC_PHRASES = {
    "suspender pc",
    "suspender o pc",
    "suspender computador",
    "suspender o computador",
    "colocar pc para dormir",
    "hibernar pc",
}
_DIRECT_MODE_PHRASES = {"modo direto", "modo autonomo", "ativar modo direto", "controle direto"}
_SAFE_MODE_PHRASES = {"modo seguro", "ativar modo seguro", "controle seguro"}
_PRIVILEGE_STATUS_PHRASES = {"status privilegios", "status admin", "sou administrador", "verificar privilegios"}
_ELEVATE_PHRASES = {"elevar privilegios", "rodar como administrador", "abrir como administrador", "modo administrador"}
_LIST_WINDOWS_PHRASES = {
    "janelas abertas",
    "listar janelas",
    "quais janelas estao abertas",
    "ver janelas abertas",
    "janelas",
}
_SCREEN_VISION_PHRASES = {
    "ver tela",
    "ver minha tela",
    "olhar tela",
    "olhar minha tela",
    "o que tem na minha tela",
    "o que esta na minha tela",
    "o que aparece na minha tela",
    "analisar tela",
    "analisar minha tela",
    "ler minha tela",
    "ler tela",
}
_SCREEN_VISION_RE = re.compile(
    r"^(?:ver|olhar|analisar|analise|ler|leia|explicar|explique)\s+(?:a\s+|minha\s+)?tela(?:\s+(?:e\s+)?(.+))?$"
)
_WINDOW_CONTROL_RE = re.compile(
    r"^(focar|foque|trazer|alternar|ir\s+para|minimizar|minimize|maximizar|maximize|fechar|feche)\s+(?:a\s+)?janela\s+(.+)$"
)

_ORGANIZE_DIR_RE = re.compile(
    r"^(?:organizar|organize|arrumar|arrume)\s+(?:o\s+|a\s+)?(?:pasta\s+|diretorio\s+)?(.+)$"
)
_CREATE_DIR_RE = re.compile(r"^(?:criar|crie|nova)\s+(?:a\s+)?(?:pasta|diretorio)\s+(.+)$")
_RUN_PS_RE = re.compile(r"^(?:executar|rodar|rode)\s+(?:comando|powershell|ps|terminal)\s+(.+)$")

_OPEN_URL_RE = re.compile(r"^(?:abre|abrir)\s+(?:o\s+)?(?:site|url|link)\s+(.+)$")

_OPEN_APP_OR_PATH_RE = re.compile(r"^(?:abre|abrir|iniciar|inicia|lancar|executa)\s+(?:o\s+|a\s+)?(.+)$")
_OPEN_FOLDER_RE = re.compile(r"^(?:abre|abrir)\s+(?:a\s+)?(?:pasta|diretorio)\s+(.+)$")
_OPEN_FILE_RE = re.compile(r"^(?:abre|abrir)\s+(?:o\s+)?(?:arquivo|documento)\s+(.+)$")
_LIST_DIR_RE = re.compile(
    r"^(?:listar|lista|ver|mostrar|conteudo(?:\s+de|\s+da)?)\s+(?:a\s+)?(?:pasta|diretorio|arquivos\s+(?:de|da|em))?\s*(.+)$"
)
_READ_FILE_RE = re.compile(r"^(?:ler|leia|mostrar|ver)\s+(?:o\s+)?(?:arquivo|documento)\s+(.+)$")
_FIND_FILE_RE = re.compile(
    r"^(?:procurar|buscar|encontrar|achar)\s+(?:o\s+)?(?:arquivo|arquivos|documento)\s+(.+)$"
)
_DELETE_FILE_RE = re.compile(
    r"^(?:excluir|exclua|apagar|apague|deletar|delete|remover|remova)\s+(?:o\s+|a\s+)?(?:arquivo|documento|pasta|diretorio)\s+(.+)$"
)
_MOVE_FILE_RE = re.compile(
    r"^(?:mover|mova)\s+(?:o\s+|a\s+)?(?:arquivo\s+|pasta\s+)?(.+?)\s+para\s+(.+)$"
)
_KILL_PROC_RE = re.compile(
    r"^(?:encerrar|fechar|finalizar|matar)\s+(?:o\s+)?(?:processo|programa|app)\s+(.+)$"
)
_RUN_ROUTINE_RE = re.compile(r"^(?:executar|rodar|rode)\s+(?:a\s+)?rotina\s+(.+)$")
_CREATE_PDF_RE = re.compile(r"^(?:criar|gerar)\s+(?:um\s+)?pdf\s+(.+)$")
_CREATE_DOC_RE = re.compile(r"^(?:criar|gerar)\s+(?:um\s+)?(?:documento|arquivo)\s+(.+)$")


class PCControlSkill(BaseSkill):
    name = "pc_control"
    description = "Controla aplicativos, pastas, arquivos e rotinas aprovadas do PC com auditoria."
    priority = 20
    examples = (
        "JARVIS, abre o bloco de notas",
        "listar pasta documentos",
        "abrir arquivo projeto/README.md",
        "excluir arquivo projeto/rascunho.txt",
        "executar rotina diagnostico_rede",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _LIST_APPS_PHRASES
            or text in _LIST_DIRS_PHRASES
            or text in _LIST_ROUTINES_PHRASES
            or text in _PC_HEALTH_PHRASES
            or text in _TEMP_CLEANUP_PHRASES
            or text in _TAKE_CONTROL_ON_PHRASES
            or text in _TAKE_CONTROL_OFF_PHRASES
            or text in _VOL_UP_PHRASES
            or text in _VOL_DOWN_PHRASES
            or text in _VOL_MUTE_PHRASES
            or text in _EMPTY_RECYCLE_PHRASES
            or text in _STATUS_RECYCLE_PHRASES
            or text in _RESTART_PC_PHRASES
            or text in _SHUTDOWN_PC_PHRASES
            or text in _ABORT_POWER_PHRASES
            or text in _LOCK_PC_PHRASES
            or text in _SLEEP_PC_PHRASES
            or text in _DIRECT_MODE_PHRASES
            or text in _SAFE_MODE_PHRASES
            or text in _PRIVILEGE_STATUS_PHRASES
            or text in _ELEVATE_PHRASES
            or text in _LIST_WINDOWS_PHRASES
            or text in _SCREEN_VISION_PHRASES
        ):
            return 0.98
        if _WINDOW_CONTROL_RE.match(text) or _SCREEN_VISION_RE.match(text):
            return 0.97
        if _ORGANIZE_DIR_RE.match(text) or _CREATE_DIR_RE.match(text) or _RUN_PS_RE.match(text):
            return 0.97
        if _OPEN_URL_RE.match(text):
            return 0.96
        if _DELETE_FILE_RE.match(text) or _MOVE_FILE_RE.match(text) or _KILL_PROC_RE.match(text):
            return 0.97
        if _RUN_ROUTINE_RE.match(text) or _FIND_FILE_RE.match(text) or _READ_FILE_RE.match(text):
            return 0.95
        if _CREATE_PDF_RE.match(text) or _CREATE_DOC_RE.match(text):
            return 0.96
        if _OPEN_FOLDER_RE.match(text) or _OPEN_FILE_RE.match(text):
            return 0.95
        if text.startswith(("listar pasta ", "listar diretorio ", "ver pasta ", "conteudo da pasta ", "conteudo de ")):
            return 0.94
        if match := _OPEN_APP_OR_PATH_RE.match(text):
            candidate = match.group(1).strip()
            # Evita capturar frases conversacionais longas destinadas ao LLM
            if "/" in candidate or "\\" in candidate or len(candidate.split()) <= 4:
                return 0.88
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        pc = context.pc_controller
        uid = request.user_id
        ch = request.channel.value

        if norm in _EMPTY_RECYCLE_PHRASES:
            return pc.empty_recycle_bin(user_id=uid, channel=ch)

        if norm in _STATUS_RECYCLE_PHRASES:
            return pc.get_recycle_bin_status(user_id=uid, channel=ch)

        if norm in _RESTART_PC_PHRASES:
            return pc.restart_computer(delay_seconds=5, user_id=uid, channel=ch)

        if norm in _SHUTDOWN_PC_PHRASES:
            return pc.shutdown_computer(delay_seconds=5, user_id=uid, channel=ch)

        if norm in _ABORT_POWER_PHRASES:
            return pc.abort_power_action(user_id=uid, channel=ch)

        if norm in _LOCK_PC_PHRASES:
            return pc.lock_computer(user_id=uid, channel=ch)

        if norm in _SLEEP_PC_PHRASES:
            return pc.sleep_computer(user_id=uid, channel=ch)

        if norm in _DIRECT_MODE_PHRASES:
            return pc.set_execution_mode("direct", user_id=uid, channel=ch)

        if norm in _SAFE_MODE_PHRASES:
            return pc.set_execution_mode("safe", user_id=uid, channel=ch)

        if norm in _PRIVILEGE_STATUS_PHRASES:
            return pc.get_privilege_status(user_id=uid, channel=ch)

        if norm in _ELEVATE_PHRASES:
            return pc.request_elevation(user_id=uid, channel=ch)

        if norm in _LIST_WINDOWS_PHRASES:
            return pc.list_windows(user_id=uid, channel=ch)

        if match := _WINDOW_CONTROL_RE.match(norm):
            verb = match.group(1).strip()
            win_query = self._extract_original_tail(raw, match.group(2))
            action_map = {
                "focar": "focus",
                "foque": "focus",
                "trazer": "focus",
                "alternar": "focus",
                "ir para": "focus",
                "minimizar": "minimize",
                "minimize": "minimize",
                "maximizar": "maximize",
                "maximize": "maximize",
                "fechar": "close",
                "feche": "close",
            }
            return pc.control_window(win_query, action_map.get(verb, "focus"), user_id=uid, channel=ch)

        if norm in _SCREEN_VISION_PHRASES:
            return pc.analyze_screen("", llm=context.llm, user_id=uid, channel=ch)

        if match := _SCREEN_VISION_RE.match(norm):
            tail_q = self._extract_original_tail(raw, match.group(1)) if match.group(1) else ""
            return pc.analyze_screen(tail_q, llm=context.llm, user_id=uid, channel=ch)

        if match := _ORGANIZE_DIR_RE.match(norm):
            raw_dir = self._extract_original_tail(raw, match.group(1))
            alias_map = {
                "area de trabalho": "desktop",
                "área de trabalho": "desktop",
                "meu desktop": "desktop",
                "meus downloads": "downloads",
                "meus documentos": "documentos",
            }
            target_dir = alias_map.get(normalize_text(raw_dir), raw_dir)
            return pc.organize_directory(target_dir, user_id=uid, channel=ch)

        if match := _CREATE_DIR_RE.match(norm):
            target_dir = self._extract_original_tail(raw, match.group(1))
            return pc.create_directory(target_dir, user_id=uid, channel=ch)

        if match := _RUN_PS_RE.match(norm):
            cmd = self._extract_original_tail(raw, match.group(1))
            return pc.run_system_command(cmd, user_id=uid, channel=ch)

        if norm in _PC_HEALTH_PHRASES:
            return pc.diagnose_pc_health(
                system_sensor=context.sensors["system"],
                knowledge_base=context.knowledge_base,
                user_id=uid,
                channel=ch,
            )

        if norm in _TEMP_CLEANUP_PHRASES:
            return pc.request_safe_temp_cleanup(user_id=uid, channel=ch)

        if norm in _TAKE_CONTROL_ON_PHRASES:
            return pc.request_take_control_mode(enable=True, user_id=uid, channel=ch)

        if norm in _TAKE_CONTROL_OFF_PHRASES:
            return pc.request_take_control_mode(enable=False, user_id=uid, channel=ch)

        if norm in _VOL_UP_PHRASES:
            return pc.adjust_system_volume("up", user_id=uid, channel=ch)

        if norm in _VOL_DOWN_PHRASES:
            return pc.adjust_system_volume("down", user_id=uid, channel=ch)

        if norm in _VOL_MUTE_PHRASES:
            return pc.adjust_system_volume("mute", user_id=uid, channel=ch)

        if match := _OPEN_URL_RE.match(norm):
            target_url = self._extract_original_tail(raw, match.group(1))
            return pc.open_url(target_url, user_id=uid, channel=ch)

        if norm in _LIST_APPS_PHRASES:
            apps = pc.list_configured_apps()
            if not apps:
                return ActionResult(success=True, message="Nenhum aplicativo configurado no config.json.")
            lines = ["Aplicativos configurados no config.json:"]
            for app in apps:
                aliases = f" (aliases: {', '.join(app.aliases)})" if app.aliases else ""
                lines.append(f"  - {app.name}: {app.description or app.command}{aliases}")
            return ActionResult(success=True, message="\n".join(lines))

        if norm in _LIST_DIRS_PHRASES:
            dirs = pc.list_allowed_directories()
            lines = ["Diretórios autorizados para consulta e manipulação:"]
            for alias, path in dirs.items():
                status = "OK" if path.exists() else "não encontrado"
                lines.append(f"  - {alias}: {path} [{status}]")
            return ActionResult(success=True, message="\n".join(lines))

        if norm in _LIST_ROUTINES_PHRASES:
            routines = context.config.pc_control.approved_routines
            if not routines:
                return ActionResult(success=True, message="Nenhuma rotina aprovada cadastrada no config.json.")
            lines = ["Rotinas locais aprovadas:"]
            for r in routines.values():
                conf = "requer confirmação" if r.requires_confirmation else "execução direta"
                lines.append(f"  - {r.name}: {r.description} ({conf})")
            return ActionResult(success=True, message="\n".join(lines))

        # Ações sensíveis
        if match := _DELETE_FILE_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            return pc.request_delete_file(target, user_id=uid, channel=ch)

        if match := _MOVE_FILE_RE.match(norm):
            raw_move = re.match(
                r"^(?:mover|mova)\s+(?:o\s+)?(?:arquivo\s+)?(.+?)\s+para\s+(.+)$",
                raw,
                re.IGNORECASE,
            )
            src = raw_move.group(1).strip() if raw_move else match.group(1).strip()
            dst = raw_move.group(2).strip() if raw_move else match.group(2).strip()
            return pc.request_move_file(src, dst, user_id=uid, channel=ch)

        if match := _KILL_PROC_RE.match(norm):
            proc = self._extract_original_tail(raw, match.group(1))
            return pc.request_terminate_process(proc, user_id=uid, channel=ch)

        if match := _RUN_ROUTINE_RE.match(norm):
            routine_name = match.group(1).strip()
            return pc.run_approved_routine(routine_name, user_id=uid, channel=ch)

        # Criação de PDFs e documentos locais (com salvamento no HD externo ou pasta autorizada)
        if match := _CREATE_PDF_RE.match(norm):
            payload = self._extract_original_tail(raw, match.group(1))
            dir_alias: str | None = None
            target_dir = context.knowledge_base.get_docs_dir()

            in_dir = re.match(r"^(?:em|na\s+pasta)\s+([a-zA-Z0-9_-]+)\s*[:|]\s*(.+)$", payload, re.IGNORECASE)
            if in_dir:
                dir_alias = in_dir.group(1).strip()
                payload = in_dir.group(2).strip()
                target_dir = None

            if "|" in payload:
                title, content = (p.strip() for p in payload.split("|", 1))
            elif ":" in payload:
                title, content = (p.strip() for p in payload.split(":", 1))
            else:
                title = payload[:60].strip() or "Relatorio_JARVIS"
                content = payload.strip()

            res = pc.create_pdf(
                title=title,
                content=content,
                target_directory=target_dir,
                directory_alias=dir_alias,
                user_id=uid,
                channel=ch,
            )
            if res.success and target_dir is not None and res.data.get("path"):
                from pathlib import Path

                context.knowledge_base.notify_document_created(Path(str(res.data["path"])))
            return res

        if match := _CREATE_DOC_RE.match(norm):
            payload = self._extract_original_tail(raw, match.group(1))
            if "|" in payload:
                target_path, content = (p.strip() for p in payload.split("|", 1))
            elif ":" in payload:
                target_path, content = (p.strip() for p in payload.split(":", 1))
            else:
                return ActionResult(
                    success=False,
                    message="Use o formato: criar documento documentos/plano.md | Conteúdo do documento.",
                )
            return pc.create_document(raw_target=target_path, content=content, user_id=uid, channel=ch)

        # Leitura / busca de arquivos
        if match := _READ_FILE_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            return pc.read_text_preview(target, user_id=uid, channel=ch)

        if match := _FIND_FILE_RE.match(norm):
            raw_arg = self._extract_original_tail(raw, match.group(1))
            # Suporta "procurar arquivo relatorio em documentos"
            split_in = re.match(r"^(.+?)\s+(?:em|na\s+pasta|no\s+diretorio)\s+(.+)$", raw_arg, re.IGNORECASE)
            if split_in:
                return pc.find_files(
                    pattern=split_in.group(1).strip(),
                    directory_alias=split_in.group(2).strip(),
                    user_id=uid,
                    channel=ch,
                )
            return pc.find_files(pattern=raw_arg, user_id=uid, channel=ch)

        # Abertura explícita de pasta ou arquivo
        if match := _OPEN_FOLDER_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            return pc.open_path(target, user_id=uid, channel=ch)

        if match := _OPEN_FILE_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            return pc.open_path(target, user_id=uid, channel=ch)

        # Listagem de diretório
        if norm.startswith(("listar pasta ", "listar diretorio ", "ver pasta ", "conteudo da pasta ", "conteudo de ")):
            if match := _LIST_DIR_RE.match(norm):
                target = self._extract_original_tail(raw, match.group(1))
                return pc.list_directory(target, user_id=uid, channel=ch)

        # Comando genérico "abre <alvo>" -> decide de forma inteligente entre App vs Pasta/Arquivo autorizado
        if match := _OPEN_APP_OR_PATH_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            target_norm = normalize_text(target)

            # Se contém separador de caminho ou extensão clara de arquivo, trata como caminho
            if "/" in target or "\\" in target or target_norm in pc.list_allowed_directories():
                return pc.open_path(target, user_id=uid, channel=ch)

            # Tenta primeiro como aplicativo configurado ou busca controlada
            app_entry, shortcut = pc.resolve_app(target)
            if app_entry is not None or shortcut is not None:
                return pc.open_application(target, user_id=uid, channel=ch)

            # Fallback: se for um arquivo existente dentro dos diretórios permitidos
            decision = context.permissions.check_path_access(target, action="open_file")
            if decision.allowed and decision.resolved_path and decision.resolved_path.exists():
                return pc.open_path(target, user_id=uid, channel=ch)

            return pc.open_application(target, user_id=uid, channel=ch)

        return ActionResult(success=False, message="Comando de controle local não reconhecido.")

    @staticmethod
    def _extract_original_tail(raw_text: str, normalized_tail: str) -> str:
        """Recupera a cauda preservando caixa e caminhos reais (ex.: C:\\Pasta\\Arquivo.txt)."""
        return extract_original_tail(raw_text, normalized_tail, strip_quotes=True)
