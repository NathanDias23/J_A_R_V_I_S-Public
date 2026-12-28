"""Skill de pesquisa/estudo na web integrada à Base de Conhecimento no HD externo."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from core.router import extract_original_tail
from sensors.web_research import ResearchResult
from skills.base import BaseSkill

_RESEARCH_AND_SAVE_RE = re.compile(
    r"^(?:pesquisar|pesquise|estudar|estude)\s+e\s+(?:salvar|salve|arquivar)\s+(.+)$"
)
_RESEARCH_EXPLICIT_RE = re.compile(
    r"^(?:pesquisar|pesquise|estudar|estude)\s+(?:sobre\s+)?(.+)$"
)
_ENCYCLOPEDIA_RE = re.compile(
    r"^(?:explique|explicar|o\s+que\s+e|quem\s+foi|quem\s+e)\s+(?:sobre\s+)?(.+)$"
)
_CONVERSATIONAL_BLOCK_RE = re.compile(
    r"\b(?:meu|minha|meus|minhas|esse|essa|este|esta|erro|tela|rotina|melhor|devo|posso|codigo|código|projeto|jarvis)\b"
)
_SAVE_LAST_RE = re.compile(
    r"^(?:salvar|salve|arquivar)\s+(?:a\s+)?ultima\s+pesquisa(?:\s+(?:em|como|no\s+topico)\s+(.+))?$"
)
_SAVE_NOTE_RE = re.compile(r"^(?:salvar|salve|registrar)\s+(?:nota|conhecimento|estudo)\s+(.+)$")
_SEARCH_KB_RE = re.compile(
    r"^(?:consultar|buscar|pesquisar)\s+(?:na\s+)?(?:base|conhecimento|hd)\s+(.+)$"
)
_STATUS_KB_TRIGGERS = {"status hd", "status base", "hd externo", "status conhecimento", "base de conhecimento"}
_SYNC_KB_TRIGGERS = {"sincronizar hd", "sincronizar base", "sincronizar conhecimento"}
_REINDEX_KB_TRIGGERS = {"reindexar base", "reindexar obsidian", "reindexar vault", "importar obsidian"}
_LIST_KB_TRIGGERS = {"listar base", "listar conhecimento", "ultimos estudos", "base recente"}
_LIST_TOPICS_TRIGGERS = {"listar topicos", "topicos da base", "topicos"}


class ResearchAndKnowledgeSkill(BaseSkill):
    name = "research_knowledge"
    description = "Pesquisa e estuda temas na web com resumo estruturado e gerencia a Base de Conhecimento no HD externo."
    priority = 35
    examples = (
        "pesquisar Clean Architecture",
        "pesquisar e salvar Python asyncio",
        "salvar ultima pesquisa em arquitetura",
        "status hd",
        "consultar base arquitetura",
        "salvar nota python | Tipagem | Type hints melhoram legibilidade e manutenção.",
    )

    def __init__(self) -> None:
        self._last_research: ResearchResult | None = None

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _STATUS_KB_TRIGGERS
            or text in _SYNC_KB_TRIGGERS
            or text in _REINDEX_KB_TRIGGERS
            or text in _LIST_KB_TRIGGERS
            or text in _LIST_TOPICS_TRIGGERS
        ):
            return 0.96
        if _SAVE_LAST_RE.match(text) or _SAVE_NOTE_RE.match(text) or _SEARCH_KB_RE.match(text):
            return 0.95
        if _RESEARCH_AND_SAVE_RE.match(text):
            return 0.95
        if _RESEARCH_EXPLICIT_RE.match(text):
            return 0.88
        if m_enc := _ENCYCLOPEDIA_RE.match(text):
            subject = m_enc.group(1).strip()
            # Não sequestra perguntas pessoais/conversacionais/longas que pertencem ao cérebro LLM!
            if len(subject.split()) <= 4 and not _CONVERSATIONAL_BLOCK_RE.search(subject):
                return 0.85
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        kb = context.knowledge_base

        if norm in _STATUS_KB_TRIGGERS:
            status = kb.get_status(refresh=True)
            topics = kb.list_topics()
            total_entries = sum(count for _, count in topics)
            mem_stats = context.memory.get_stats() if hasattr(context.memory, "get_stats") else {}
            mem_db = mem_stats.get("database_path", str(context.config.memory.database_path))
            lines = [
                "Status da Base de Conhecimento e Memória (Segundo Cérebro / Disco D:):",
                f"  - Estado: {status.status_message}",
                f"  - Unidade externa configurada: {status.configured_external_path or '(não definida no .env)'}",
                f"  - Destino ativo: {status.active_root}",
                f"  - Banco Conhecimento SQLite: {status.database_path}",
                f"  - Banco Memória SQLite: {mem_db}",
                f"  - Pasta de notas (Obsidian): {status.notes_dir}",
                f"  - Documentos/PDFs gerados: {status.docs_dir}",
                f"  - Pendências para sincronizar: {status.pending_sync_count}",
                f"  - Registros indexados: {total_entries} em {len(topics)} tópico(s)",
            ]
            return ActionResult(success=True, message="\n".join(lines))

        if norm in _SYNC_KB_TRIGGERS:
            res = kb.sync_fallback_to_external()
            mem_synced = {}
            if hasattr(context.memory, "sync_fallback_to_external"):
                mem_synced = context.memory.sync_fallback_to_external()
            msg = str(res["message"])
            total_mem = sum(int(v) for v in mem_synced.values()) if isinstance(mem_synced, dict) else 0
            if total_mem > 0:
                msg += f" Memória sincronizada (+{total_mem} registros para o disco externo)."
            res["memory_synced"] = mem_synced
            return ActionResult(success=bool(res["success"]), message=msg, data=res)

        if norm in _REINDEX_KB_TRIGGERS:
            res = kb.reindex_vault_markdown()
            return ActionResult(success=True, message=str(res["message"]), data=res)

        if norm in _LIST_TOPICS_TRIGGERS:
            topics = kb.list_topics()
            if not topics:
                return ActionResult(success=True, message="A base de conhecimento ainda não possui tópicos registrados.")
            lines = ["Tópicos registrados na Base de Conhecimento:"]
            for topic, count in topics:
                lines.append(f"  - {topic}: {count} registro(s)")
            return ActionResult(success=True, message="\n".join(lines))

        if norm in _LIST_KB_TRIGGERS:
            entries = kb.list_recent(limit=10)
            if not entries:
                return ActionResult(success=True, message="Nenhum registro salvo na base de conhecimento até agora.")
            lines = [f"Últimos {len(entries)} registro(s) na Base de Conhecimento:"]
            for e in entries:
                lines.append(f"  - [{e.topic}] {e.title} ({e.created_at[:10]}) — fonte: {e.source or 'local'}")
            return ActionResult(success=True, message="\n".join(lines))

        if match := _SEARCH_KB_RE.match(norm):
            query = self._extract_original_tail(raw, match.group(1))
            entries = kb.search(query=query, limit=8)
            if not entries:
                return ActionResult(
                    success=True,
                    message=f"Nenhum conhecimento local encontrado para '{query}'. Use 'pesquisar {query}' para buscar na web.",
                )
            lines = [f"Resultados na Base de Conhecimento para '{query}':"]
            for e in entries:
                lines.append(f"  - [{e.topic}] {e.title} ({e.created_at[:10]}): {e.summary[:160]}")
            return ActionResult(success=True, message="\n".join(lines))

        if match := _SAVE_LAST_RE.match(norm):
            if self._last_research is None or not self._last_research.success:
                return ActionResult(
                    success=False,
                    message="Não há uma pesquisa recente válida em memória para salvar.",
                )
            topic = match.group(1).strip() if match.group(1) else "estudos_web"
            return self._persist_research(kb, self._last_research, topic=topic)

        if match := _SAVE_NOTE_RE.match(norm):
            payload = self._extract_original_tail(raw, match.group(1))
            return self._save_manual_note(kb, payload)

        if match := _RESEARCH_AND_SAVE_RE.match(norm):
            query = self._extract_original_tail(raw, match.group(1))
            return self._run_research(context, query=query, auto_save=True)

        if match := (_RESEARCH_EXPLICIT_RE.match(norm) or _ENCYCLOPEDIA_RE.match(norm)):
            query = self._extract_original_tail(raw, match.group(1))
            return self._run_research(
                context,
                query=query,
                auto_save=bool(context.config.knowledge_base.auto_save_research),
            )

        return ActionResult(success=False, message="Comando de pesquisa/base não reconhecido.")

    def _run_research(self, context: Any, query: str, auto_save: bool) -> ActionResult:
        sensor = context.sensors["web_research"]
        result: ResearchResult = sensor.research_topic(query)
        self._last_research = result

        if not result.success:
            return ActionResult(
                success=False,
                message=f"Pesquisa sobre '{query}': {result.summary} ({result.error or 'sem detalhes'})",
            )

        lines = [
            f"Estudo: {result.title}",
            f"Resumo: {result.summary}",
            f"Fonte: {result.source}" + (f" ({result.source_url})" if result.source_url else ""),
            f"Consultado em: {result.fetched_at}",
        ]
        if result.related_topics:
            lines.append("Tópicos relacionados: " + ", ".join(result.related_topics))

        if auto_save:
            saved = self._persist_research(context.knowledge_base, result, topic="estudos_web")
            lines.append("")
            lines.append(saved.message)
        else:
            lines.append("Dica: diga 'salvar ultima pesquisa' para arquivar na Base de Conhecimento.")

        return ActionResult(success=True, message="\n".join(lines), data={"title": result.title, "source": result.source})

    @staticmethod
    def _persist_research(kb: Any, result: ResearchResult, topic: str) -> ActionResult:
        entry, status = kb.save_entry(
            topic=topic,
            title=result.title,
            summary=result.summary,
            content=result.details,
            source=result.source,
            source_url=result.source_url,
            tags=("pesquisa", "web"),
        )
        destino = "HD externo" if status.using_external_drive else "fallback local"
        return ActionResult(
            success=True,
            message=f"Conhecimento salvo no {destino} (ID #{entry.id}): {entry.markdown_path}",
            data={"entry_id": entry.id, "markdown_path": entry.markdown_path, "using_external": status.using_external_drive},
        )

    @staticmethod
    def _save_manual_note(kb: Any, payload: str) -> ActionResult:
        parts = [p.strip() for p in payload.split("|")]
        if len(parts) >= 3:
            topic, title, content = parts[0], parts[1], " | ".join(parts[2:])
        elif ":" in payload:
            title, content = (p.strip() for p in payload.split(":", 1))
            topic = "notas"
        else:
            topic = "notas"
            title = payload[:60].strip()
            content = payload.strip()

        entry, status = kb.save_entry(
            topic=topic,
            title=title,
            summary=content[:260],
            content=content,
            source="usuario",
            tags=("nota",),
        )
        destino = "HD externo" if status.using_external_drive else "fallback local"
        return ActionResult(
            success=True,
            message=f"Nota registrada na Base de Conhecimento ({destino}, ID #{entry.id}): {entry.markdown_path}",
            data={"entry_id": entry.id, "markdown_path": entry.markdown_path},
        )

    @staticmethod
    def _extract_original_tail(raw_text: str, normalized_tail: str) -> str:
        return extract_original_tail(raw_text, normalized_tail)
