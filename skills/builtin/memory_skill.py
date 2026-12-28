"""Skill de memória contínua: preferências, rotina diária, aprendizados e histórico."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from core.router import extract_original_tail
from skills.base import BaseSkill

_LEARN_RE = re.compile(
    r"^(?:lembrar\s+que|lembre\s+que|anotar\s+que|registrar\s+(?:aprendizado|nota|habito|correcao|decisao|preferencia))\s+(.+)$"
)
_SET_PREF_RE = re.compile(
    r"^(?:definir|salvar|ajustar)\s+preferencia\s+([a-z0-9_.-]+)\s*(?:=|:|para|como)\s+(.+)$"
)
_ADD_ROUTINE_RE = re.compile(
    r"^(?:adicionar|incluir|registrar)\s+(?:na\s+)?rotina\s+(\d{1,2}[:h]\d{2})\s+(.+)$"
)
_SEARCH_HIST_RE = re.compile(r"^(?:buscar|procurar)\s+(?:no\s+)?historico\s+(.+)$")
_RECALL_RE = re.compile(r"^(?:o\s+que\s+voce\s+lembra\s+sobre|lembrar\s+sobre|buscar\s+aprendizados?)\s+(.+)$")
_DEL_PREF_RE = re.compile(r"^(?:remover|apagar|deletar|excluir)\s+preferencia\s+([a-z0-9_.-]+)$")
_DEL_LEARN_RE = re.compile(r"^(?:esquecer|remover|apagar|deletar|excluir)\s+(?:o\s+)?aprendizado\s+(.+)$")
_DEL_ROUTINE_RE = re.compile(r"^(?:remover|apagar|deletar|excluir)\s+(?:da\s+|item\s+da\s+)?rotina\s+(.+)$")

_ADD_REMINDER_RE = re.compile(
    r"^(?:me\s+lembr(?:a|e)(?:\s+de|\s+que)?|criar\s+lembrete|novo\s+lembrete|adicionar\s+lembrete)\s+(.+)$"
)
_DONE_REMINDER_RE = re.compile(
    r"^(?:concluir|finalizar|completar|marcar(?:\s+como\s+feito)?)\s+lembrete\s+(.+)$"
)
_DEL_REMINDER_RE = re.compile(r"^(?:remover|apagar|deletar|excluir)\s+lembrete\s+(.+)$")

_ADD_SCHED_RE = re.compile(
    r"^(?:agendar(?:\s+tarefa|\s+rotina)?|programar\s+tarefa)\s+(todo\s+dia\s+\d{1,2}(?:[:h]\d{2}|h)|a\s+cada\s+\d+\s*(?:minutos?|horas?|segundos?)|(?:toda\s+)?(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)\s+\d{1,2}(?:[:h]\d{2}|h))\s+(.+)$"
)
_DEL_SCHED_RE = re.compile(r"^(?:remover|cancelar|apagar|deletar)\s+agendamento\s+(.+)$")
_LIST_SCHED = {
    "agendamentos",
    "meus agendamentos",
    "listar agendamentos",
    "ver agendamentos",
    "tarefas agendadas",
}

_LIST_PREFS = {"preferencias", "listar preferencias", "minhas preferencias"}
_LIST_LEARNINGS = {"aprendizados", "listar aprendizados", "meus aprendizados", "memoria"}
_LIST_ROUTINE = {"minha rotina", "ver rotina", "listar rotina", "rotina"}
_LIST_HISTORY = {"historico", "ultimas conversas", "ver historico"}
_LIST_REMINDERS = {
    "lembretes",
    "meus lembretes",
    "listar lembretes",
    "ver lembretes",
    "abrir lembretes",
    "central de lembretes",
    "quais sao meus lembretes",
}
_DUE_TIME_RE = re.compile(
    r"^(?:daqui\s+(?:a\s+)?\d+\s*(?:seg(?:undo)?s?|min(?:uto)?s?|h(?:ora)?s?|dias?)|em\s+\d+\s*(?:seg(?:undo)?s?|min(?:uto)?s?|h(?:ora)?s?|dias?))\b|"
    r"^(?:(?:hoje|amanh[ãa]|depois\s+de\s+amanh[ãa]|segunda|ter[çc]a|quarta|quinta|sexta|s[áa]bado|domingo)\s*(?:[àa]s\s*)?)?(?:\d{1,2}[:h]\d{2}|\d{1,2}h)\b|"
    r"^(?:hoje|amanh[ãa]|depois\s+de\s+amanh[ãa]|segunda|ter[çc]a|quarta|quinta|sexta|s[áa]bado|domingo)\b",
    flags=re.IGNORECASE,
)


class MemoryAndRoutineSkill(BaseSkill):
    name = "memory_routine"
    description = "Gerencia memória contínua, preferências, rotina diária, aprendizados e histórico."
    priority = 40
    examples = (
        "lembrar que prefiro respostas objetivas",
        "registrar decisão Migrar projetos Python para venv dedicado",
        "definir preferencia cidade = Curitiba",
        "adicionar rotina 08:30 Revisar pendências do dia",
        "minha rotina",
        "aprendizados",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _LIST_PREFS
            or text in _LIST_LEARNINGS
            or text in _LIST_ROUTINE
            or text in _LIST_HISTORY
            or text in _LIST_REMINDERS
            or text in _LIST_SCHED
        ):
            return 0.96
        if (
            _LEARN_RE.match(text)
            or _SET_PREF_RE.match(text)
            or _ADD_ROUTINE_RE.match(text)
            or _ADD_REMINDER_RE.match(text)
            or _DONE_REMINDER_RE.match(text)
            or _DEL_REMINDER_RE.match(text)
            or _ADD_SCHED_RE.match(text)
            or _DEL_SCHED_RE.match(text)
            or _SEARCH_HIST_RE.match(text)
            or _RECALL_RE.match(text)
            or _DEL_PREF_RE.match(text)
            or _DEL_LEARN_RE.match(text)
            or _DEL_ROUTINE_RE.match(text)
        ):
            return 0.95
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        mem = context.memory

        if norm in _LIST_PREFS:
            prefs = mem.list_preferences()
            if not prefs:
                return ActionResult(
                    success=True,
                    message="Nenhuma preferência definida ainda. Use 'definir preferencia <chave> = <valor>'.",
                )
            lines = ["Preferências registradas:"]
            lines.extend(f"  - {p.key} = {p.value} (atualizado em {p.updated_at[:10]})" for p in prefs)
            return ActionResult(success=True, message="\n".join(lines))

        if norm in _LIST_LEARNINGS:
            items = mem.list_learnings(limit=15)
            if not items:
                return ActionResult(
                    success=True,
                    message="Nenhum aprendizado registrado ainda. Use 'lembrar que ...' ou 'registrar decisao ...'.",
                )
            lines = [f"Últimos {len(items)} aprendizado(s) registrado(s):"]
            lines.extend(f"  - [#{it.id}][{it.category}] {it.content} ({it.created_at[:10]})" for it in items)
            return ActionResult(success=True, message="\n".join(lines))

        if norm in _LIST_ROUTINE:
            items = mem.list_routine()
            if not items:
                return ActionResult(
                    success=True,
                    message="Sua rotina diária está vazia. Use 'adicionar rotina 08:00 Planejamento diário'.",
                )
            lines = ["Rotina diária cadastrada:"]
            lines.extend(f"  - [#{it.id}] {it.time_label} — {it.title}" for it in items)
            return ActionResult(success=True, message="\n".join(lines))

        if norm in _LIST_SCHED:
            jobs = mem.list_scheduled_jobs() if hasattr(mem, "list_scheduled_jobs") else []
            if not jobs:
                return ActionResult(
                    success=True,
                    message="Nenhuma rotina recorrente agendada. Ex.: 'agendar tarefa todo dia 08:00 bom dia'.",
                    data={"scheduled_jobs": []},
                )
            lines = [f"Agendamentos recorrentes ativos ({len(jobs)}):"]
            for j in jobs:
                nxt = (j.get("next_run_at") or "-")[:16].replace("T", " ")
                lines.append(f"  - [#{j['id']}] ({j['schedule_spec']}) {j['command_text']} — próxima: {nxt}")
            return ActionResult(success=True, message="\n".join(lines), data={"scheduled_jobs": jobs})

        if match := _ADD_SCHED_RE.match(norm):
            spec = match.group(1).strip()
            cmd_txt = self._extract_original_tail(raw, match.group(2))
            job = mem.add_scheduled_job(name=cmd_txt[:40], schedule_spec=spec, command_text=cmd_txt)
            nxt = (job.get("next_run_at") or "-")[:16].replace("T", " ")
            return ActionResult(
                success=True,
                message=f"Tarefa recorrente agendada [#{job['id']}]: ({job['schedule_spec']}) '{job['command_text']}' — próxima execução: {nxt}.",
                data={"scheduled_job": job},
            )

        if match := _DEL_SCHED_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            count = mem.delete_scheduled_job(target)
            return ActionResult(
                success=count > 0,
                message=(
                    f"{count} agendamento(s) removido(s)."
                    if count > 0
                    else f"Nenhum agendamento encontrado para '{target}'."
                ),
            )

        if norm in _LIST_REMINDERS:
            rems = mem.list_reminders(status="pending", limit=15) if hasattr(mem, "list_reminders") else []
            if not rems:
                return ActionResult(
                    success=True,
                    message="Você não tem lembretes pendentes. Diga 'me lembra amanhã 13:00 revisar proposta'.",
                    data={"reminders": [], "ui_action": {"action": "open_island", "card": "reminders"}},
                )
            lines = [f"Central de Lembretes ({len(rems)} pendente(s)):"]
            lines.extend(f"  - [#{r['id']}] ({r['due_label']}) {r['title']}" for r in rems)
            return ActionResult(
                success=True,
                message="\n".join(lines),
                data={"reminders": rems, "ui_action": {"action": "open_island", "card": "reminders"}},
            )

        if match := _ADD_REMINDER_RE.match(norm):
            body = self._extract_original_tail(raw, match.group(1))
            due_label = "hoje"
            title = body
            dm = _DUE_TIME_RE.match(body)
            if dm:
                due_label = dm.group(0).strip()
                rest = body[dm.end() :].strip(" ,:-")
                rest = re.sub(r"^(?:de|que|para)\s+", "", rest, flags=re.IGNORECASE).strip()
                if rest:
                    title = rest
            rem = mem.add_reminder(title=title, due_label=due_label)
            due_hint = f" — alerta em {rem['due_at'][:16].replace('T', ' ')}" if rem.get("due_at") else ""
            return ActionResult(
                success=True,
                message=f"Lembrete criado [#{rem['id']}]: ({rem['due_label']}) {rem['title']}{due_hint}.",
                data={"reminder": rem, "ui_action": {"action": "open_island", "card": "reminders"}},
            )

        if match := _DONE_REMINDER_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            count = mem.complete_reminder(target)
            return ActionResult(
                success=count > 0,
                message=(
                    f"{count} lembrete(s) marcado(s) como concluído(s)."
                    if count > 0
                    else f"Nenhum lembrete pendente encontrado para '{target}'."
                ),
                data={"ui_action": {"action": "open_island", "card": "reminders"}},
            )

        if match := _DEL_REMINDER_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            count = mem.delete_reminder(target)
            return ActionResult(
                success=count > 0,
                message=(
                    f"{count} lembrete(s) removido(s)."
                    if count > 0
                    else f"Nenhum lembrete encontrado para '{target}'."
                ),
            )

        if norm in _LIST_HISTORY:
            turns = mem.get_recent_turns(limit=8)
            if not turns:
                return ActionResult(success=True, message="Ainda não há histórico registrado nesta sessão.")
            lines = [f"Últimas {len(turns)} interação(ões):"]
            for t in turns:
                summary = (t.assistant_text.splitlines() or [""])[0][:90]
                lines.append(f"  - [{t.timestamp[11:19]}] Você: {t.user_text[:70]} -> JARVIS: {summary}")
            return ActionResult(success=True, message="\n".join(lines))

        if match := _SET_PREF_RE.match(norm):
            key = match.group(1).strip()
            val = self._extract_original_tail(raw, match.group(2))
            pref = mem.set_preference(key, val)
            return ActionResult(
                success=True,
                message=f"Preferência salva: {pref.key} = {pref.value}.",
                data={"key": pref.key, "value": pref.value},
            )

        if match := _ADD_ROUTINE_RE.match(norm):
            time_label = match.group(1).replace("h", ":").zfill(5)
            title = self._extract_original_tail(raw, match.group(2))
            item = mem.add_routine_item(time_label=time_label, title=title)
            return ActionResult(
                success=True,
                message=f"Rotina atualizada: {item.time_label} — {item.title}.",
                data={"id": item.id},
            )

        if match := _LEARN_RE.match(norm):
            content = self._extract_original_tail(raw, match.group(1))
            category = "nota"
            for candidate in ("decisao", "habito", "correcao", "preferencia"):
                if f"registrar {candidate}" in norm:
                    category = candidate
                    break
            entry = mem.add_learning(content=content, category=category, context=request.channel.value)
            return ActionResult(
                success=True,
                message=f"Registrado na memória contínua [{entry.category}]: {entry.content}",
                data={"id": entry.id, "category": entry.category},
            )

        if match := _SEARCH_HIST_RE.match(norm):
            query = self._extract_original_tail(raw, match.group(1))
            turns = mem.search_history(query=query, limit=8)
            if not turns:
                return ActionResult(success=True, message=f"Nenhum registro no histórico para '{query}'.")
            lines = [f"Ocorrências no histórico para '{query}':"]
            for t in turns:
                lines.append(f"  - [{t.timestamp[:16]}] Você: {t.user_text[:80]}")
            return ActionResult(success=True, message="\n".join(lines))

        if match := _RECALL_RE.match(norm):
            query = self._extract_original_tail(raw, match.group(1))
            entries = mem.search_learnings(query=query, limit=10)
            if not entries:
                return ActionResult(success=True, message=f"Não encontrei aprendizados registrados sobre '{query}'.")
            lines = [f"Aprendizados encontrados sobre '{query}':"]
            lines.extend(f"  - [#{e.id}][{e.category}] {e.content} ({e.created_at[:10]})" for e in entries)
            return ActionResult(success=True, message="\n".join(lines))

        if match := _DEL_PREF_RE.match(norm):
            key = match.group(1).strip()
            removed = mem.delete_preference(key)
            return ActionResult(
                success=removed,
                message=f"Preferência '{key}' removida." if removed else f"Preferência '{key}' não encontrada.",
            )

        if match := _DEL_LEARN_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            count = mem.delete_learning(target)
            return ActionResult(
                success=count > 0,
                message=(
                    f"{count} aprendizado(s) removido(s) da memória."
                    if count > 0
                    else f"Nenhum aprendizado encontrado para '{target}'."
                ),
            )

        if match := _DEL_ROUTINE_RE.match(norm):
            target = self._extract_original_tail(raw, match.group(1))
            count = mem.deactivate_routine_item(target)
            return ActionResult(
                success=count > 0,
                message=(
                    f"{count} item(ns) removido(s) da rotina."
                    if count > 0
                    else f"Nenhum item ativo de rotina encontrado para '{target}'."
                ),
            )

        return ActionResult(success=False, message="Comando de memória não identificado.")

    @staticmethod
    def _extract_original_tail(raw_text: str, normalized_tail: str) -> str:
        return extract_original_tail(raw_text, normalized_tail)
