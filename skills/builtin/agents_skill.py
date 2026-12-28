"""Skill para Fábrica de Agentes Especializados, Fila Background e Orquestração Maestri."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from skills.base import BaseSkill

_LIST_AGENTS_PHRASES = {
    "listar agentes",
    "meus agentes",
    "agentes",
    "agentes disponiveis",
    "ver agentes",
    "abrir agentes",
    "painel agentes",
}
_MAESTRI_STATUS_PHRASES = {
    "status maestri",
    "maestri status",
    "maestri",
    "verificar maestri",
}
_MAESTRI_OPEN_PHRASES = {
    "abrir maestri",
    "iniciar maestri",
    "abre o maestri",
    "abre maestri",
}
_MAESTRI_SYNC_PHRASES = {
    "sincronizar papeis maestri",
    "sincronizar maestri",
    "exportar agentes maestri",
    "exportar papeis maestri",
}
_MAESTRI_LIST_PHRASES = {
    "maestri listar",
    "listar canvas maestri",
    "agentes maestri",
}
_MAESTRI_WORKSPACES_PHRASES = {
    "maestri workspaces",
    "listar workspaces maestri",
    "workspaces maestri",
}
_TASK_QUEUE_PHRASES = {
    "fila de tarefas",
    "tarefas em andamento",
    "tarefas background",
    "tarefas",
    "status tarefas",
}

_OFFICE_PHRASES = {
    "escritorio",
    "escritorio de agentes",
    "abrir escritorio",
    "abrir escritorio de agentes",
    "grafo de agentes",
    "mapa de agentes",
    "status escritorio",
}
_DELIVERIES_PHRASES = {
    "entregas",
    "entregas dos agentes",
    "ver entregas",
    "listar entregas",
}
_OPEN_DELIVERY_RE = re.compile(r"^abrir\s+entrega\s+([a-z0-9_-]+)$")
_LIST_PIPELINES_PHRASES = {"pipelines", "listar pipelines", "pipelines agentes", "ver pipelines"}
_RUN_PIPELINE_RE = re.compile(
    r"^(?:executar\s+pipeline|rodar\s+pipeline|pipeline\s+agentes|pipeline)\s+([a-z0-9_-]+)(?:\s+(.+))?$"
)

_CREATE_AGENT_RE = re.compile(r"^(?:criar|novo|registrar)\s+agente\s+(.+)$")
_REMOVE_AGENT_RE = re.compile(r"^(?:remover|excluir|deletar)\s+agente\s+([a-z0-9_-]+)$")
_DISPATCH_AGENT_RE = re.compile(
    r"^(?:despachar\s+agente|executar\s+agente|acionar\s+agente|chamar\s+agente|usar\s+agente|agente)\s+([a-z0-9_-]+)\s+(.+)$"
)
_NON_AGENT_SECOND_WORDS = {
    "pode", "vai", "esta", "tem", "precisa", "consegue", "faz", "faca", "sera",
    "que", "de", "do", "da", "com", "para", "nao", "e", "ou", "como", "se", "me", "te",
}
_MAESTRI_ASK_RE = re.compile(r"^maestri\s+(?:perguntar|pedir|falar|ask)\s+([a-z0-9_-]+)\s+(.+)$")
_MAESTRI_RECRUIT_RE = re.compile(r"^maestri\s+(?:recrutar|criar|recruit)\s+([a-z0-9_-]+)(?:\s+(.+))?$")


class AgentsAndMaestriSkill(BaseSkill):
    name = "agents_maestri"
    description = "Cria e despacha sub-agentes especializados, acompanha tarefas async e integra o Maestri."
    priority = 26
    examples = (
        "listar agentes",
        "criar agente analista_dados | Analisa métricas | Seja direto",
        "despachar agente organizador diagnosticar saude do pc",
        "sincronizar papeis maestri",
        "fila de tarefas",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _LIST_AGENTS_PHRASES
            or text in _OFFICE_PHRASES
            or text in _DELIVERIES_PHRASES
            or text in _LIST_PIPELINES_PHRASES
            or text in _MAESTRI_STATUS_PHRASES
            or text in _MAESTRI_OPEN_PHRASES
            or text in _MAESTRI_SYNC_PHRASES
            or text in _MAESTRI_LIST_PHRASES
            or text in _MAESTRI_WORKSPACES_PHRASES
            or text in _TASK_QUEUE_PHRASES
        ):
            return 0.98
        if (
            _CREATE_AGENT_RE.match(text)
            or _REMOVE_AGENT_RE.match(text)
            or _OPEN_DELIVERY_RE.match(text)
            or _RUN_PIPELINE_RE.match(text)
            or _MAESTRI_ASK_RE.match(text)
            or _MAESTRI_RECRUIT_RE.match(text)
        ):
            return 0.96
        if m_disp := _DISPATCH_AGENT_RE.match(text):
            if text.startswith("agente ") and m_disp.group(1).strip() in _NON_AGENT_SECOND_WORDS:
                return 0.0
            return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        factory = context.sub_agents
        maestri = getattr(context, "maestri", None)
        bg = getattr(context, "background", None)
        office = getattr(context, "office", None)

        # 0) Escritório de Agentes em Miniatura & Entregas
        if norm in _OFFICE_PHRASES:
            if office is None:
                return ActionResult(success=False, message="Escritório de Agentes não inicializado.")
            snap = office.snapshot()
            lines = [
                f"Escritório de Agentes — {len(snap['desks'])} estação(ões) | "
                f"Ativos agora: {snap['active_count']} | Entregas totais: {snap['total_deliveries']}:"
            ]
            for d in snap["desks"]:
                lines.append(
                    f"  - {d['agent_name']} ({d['role']}): {d['state_label']} [{d['progress']}%] — {d['detail']}"
                )
            return ActionResult(
                success=True,
                message="\n".join(lines),
                data={"office": snap, "ui_action": {"action": "switch_view", "view": "agents"}},
            )

        if norm in _DELIVERIES_PHRASES:
            if office is None:
                return ActionResult(success=False, message="Escritório de Agentes não inicializado.")
            items = office.list_deliveries(limit=10, include_preview=False)
            if not items:
                return ActionResult(
                    success=True,
                    message="Nenhuma entrega de arquivo registrada ainda. Despache um agente para gerar um relatório, plano ou código.",
                    data={"deliveries": []},
                )
            lines = [f"Entregas registradas pelos agentes ({len(items)}):"]
            for it in items:
                st = "aberto" if it["opened"] else it["open_mode"]
                lines.append(
                    f"  - [{it['delivery_id']}] {it['agent_name']}: {it['title']} ({it['file_name']}) — {st}"
                )
            lines.append("Use 'abrir entrega <id>' para reabrir qualquer documento.")
            return ActionResult(
                success=True,
                message="\n".join(lines),
                data={"deliveries": items, "ui_action": {"action": "switch_view", "view": "agents"}},
            )

        if m_del := _OPEN_DELIVERY_RE.match(norm):
            if office is None:
                return ActionResult(success=False, message="Escritório de Agentes não inicializado.")
            ok, msg, payload = office.open_delivery(m_del.group(1), user_id=request.user_id, channel=request.channel.value)
            data_out: dict[str, Any] = {"delivery": payload}
            if payload:
                data_out["ui_action"] = {"action": "open_artifact", "delivery": payload}
            return ActionResult(success=ok or bool(payload), message=msg, data=data_out)

        if norm in _LIST_PIPELINES_PHRASES:
            from integrations.agents.pipelines import AgentPipelineRunner

            tpls = AgentPipelineRunner.list_templates()
            lines = ["Pipelines encadeados (DAG com Selo QA automático):"]
            for t in tpls:
                chain = " → ".join(s["agent_name"] for s in t["stages"])
                lines.append(f"  - {t['name']}: {chain} — {t['description']}")
            lines.append("Use: 'pipeline campanha_afiliados <nicho>' ou 'pipeline entrega_tecnica <tema>'.")
            return ActionResult(success=True, message="\n".join(lines), data={"pipelines": tpls})

        if m_pipe := _RUN_PIPELINE_RE.match(norm):
            if factory is None or not hasattr(factory, "run_pipeline"):
                return ActionResult(success=False, message="Executor de pipelines não disponível.")
            pipe_name = m_pipe.group(1).strip()
            topic_raw = re.sub(
                r"^(?:executar\s+pipeline|rodar\s+pipeline|pipeline\s+agentes|pipeline)\s+\S+\s*",
                "",
                raw,
                flags=re.IGNORECASE,
            ).strip()
            out = factory.run_pipeline(pipe_name, topic_raw or "tecnologia", context=context)
            return ActionResult(success=bool(out.get("success", False)), message=str(out.get("message", "")), data=out)

        # 1) Listar agentes + abrir aba Agentes no HUD se solicitado
        if norm in _LIST_AGENTS_PHRASES:
            if factory is None:
                return ActionResult(success=False, message="Fábrica de agentes não inicializada.")
            items = factory.list_detailed() if hasattr(factory, "list_detailed") else []
            lines = [f"Agentes especializados ativos no J.A.R.V.I.S. ({len(items)}):"]
            for ag in items:
                tag = "núcleo" if ag.get("builtin") else "custom"
                lines.append(
                    f"  - {ag['name']} [{tag} | {ag.get('preferred_language', 'python')}]: {ag['specialty']}"
                )
            lines.append("Use 'despachar agente <nome> <tarefa>' ou 'criar agente <nome> | <especialidade>'.")
            data: dict[str, Any] = {"agents": items}
            if norm in {"abrir agentes", "painel agentes"}:
                data["ui_action"] = {"action": "switch_view", "view": "agents"}
            return ActionResult(success=True, message="\n".join(lines), data=data)

        # 2) Criar agente customizado
        if _CREATE_AGENT_RE.match(norm):
            if factory is None or not hasattr(factory, "create_agent"):
                return ActionResult(success=False, message="Fábrica de agentes não disponível.")
            payload = re.sub(r"^(?:criar|novo|registrar)\s+agente\s+", "", raw, flags=re.IGNORECASE).strip()
            parts = [p.strip() for p in payload.split("|")]
            if len(parts) < 2:
                return ActionResult(
                    success=False,
                    message=(
                        "Use o formato: criar agente <nome> | <especialidade> [| <instruções>] [| <linguagem>]\n"
                        "Exemplo: criar agente devops | Automação Docker e WSL | Gere scripts limpos e seguros | bash"
                    ),
                )
            name = parts[0]
            specialty = parts[1]
            instructions = parts[2] if len(parts) >= 3 else ""
            pref_lang = parts[3] if len(parts) >= 4 else "python"
            ok, msg, bp = factory.create_agent(name, specialty, instructions, preferred_language=pref_lang)
            return ActionResult(success=ok, message=msg, data={"agent": bp.to_dict() if bp else None})

        # 3) Remover agente customizado
        if match := _REMOVE_AGENT_RE.match(norm):
            if factory is None or not hasattr(factory, "remove_agent"):
                return ActionResult(success=False, message="Fábrica de agentes não disponível.")
            ok, msg = factory.remove_agent(match.group(1))
            return ActionResult(success=ok, message=msg)

        # 4) Despachar agente (suporta modo em segundo plano)
        if match := _DISPATCH_AGENT_RE.match(norm):
            if factory is None or not hasattr(factory, "dispatch"):
                return ActionResult(success=False, message="Fábrica de agentes não disponível.")
            agent_name = match.group(1).strip()
            raw_goal = re.sub(
                r"^(?:despachar\s+agente|executar\s+agente|acionar\s+agente|chamar\s+agente|usar\s+agente|agente)\s+\S+\s+",
                "",
                raw,
                flags=re.IGNORECASE,
            ).strip()
            run_bg = any(
                flag in norm for flag in ("em segundo plano", "no background", "em background", "assincrono")
            )
            clean_goal = re.sub(
                r"\b(?:em\s+segundo\s+plano|no\s+background|em\s+background|ass[ií]ncrono)\b",
                "",
                raw_goal,
                flags=re.IGNORECASE,
            ).strip(" ,.-")
            out = factory.dispatch(agent_name=agent_name, goal=clean_goal or raw_goal, context=context, background=run_bg)
            if isinstance(out, dict) and out.get("async"):
                return ActionResult(success=True, message=str(out["message"]), data=out)
            return ActionResult(
                success=out.success,
                message=out.summary,
                data={**(out.data or {}), "agent_name": out.agent_name, "artifacts": list(out.artifacts)},
                requires_confirmation=out.pending_confirmation is not None,
                pending_confirmation=out.pending_confirmation,
            )

        # 5) Fila de tarefas assíncronas
        if norm in _TASK_QUEUE_PHRASES:
            if bg is None:
                return ActionResult(success=True, message="Fila de tarefas assíncronas inativa.")
            tasks = bg.list_tasks(limit=10)
            if not tasks:
                return ActionResult(
                    success=True,
                    message="Nenhuma tarefa em segundo plano registrada no momento.",
                    data={"tasks": []},
                )
            lines = [f"Fila de tarefas assíncronas ({bg.active_count()} em execução):"]
            for t in tasks:
                extra = f" — {t['summary'][:90]}" if t.get("summary") else (f" — ERRO: {t['error']}" if t.get("error") else "")
                lines.append(f"  - [{t['status'].upper()}] #{t['task_id']} {t['title']}{extra}")
            return ActionResult(success=True, message="\n".join(lines), data={"tasks": tasks})

        # 6) Maestri Bridge
        if maestri is None:
            return ActionResult(success=False, message="Ponte Maestri não inicializada.")

        if norm in _MAESTRI_STATUS_PHRASES:
            st = maestri.status_dict()
            conn = "CONECTADO ao Canvas (MAESTRI_PIPE ativo)" if st["canvas_connected"] else "Standalone (pronto para lançar/sincronizar papéis)"
            return ActionResult(
                success=True,
                message=(
                    f"Integração Maestri — {conn}\n"
                    f"  - Aplicativo: {'Instalado (' + st['app_path'] + ')' if st['app_installed'] else 'Não localizado'}\n"
                    f"  - CLI nativa: {'Pronta (' + st['cli_path'] + ')' if st['cli_available'] else 'Ausente'}\n"
                    f"  - Papéis exportados (.maestri/roles): {st['exported_roles']}\n"
                    "Comandos: 'abrir maestri', 'sincronizar papeis maestri', 'maestri listar', 'maestri perguntar <agente> <texto>'."
                ),
                data={"maestri": st, "ui_action": {"action": "switch_view", "view": "agents"}},
            )

        if norm in _MAESTRI_OPEN_PHRASES:
            ok, msg = maestri.launch_app()
            return ActionResult(success=ok, message=msg)

        if norm in _MAESTRI_SYNC_PHRASES:
            bps = factory.list_detailed() if (factory is not None and hasattr(factory, "list_detailed")) else []
            res = maestri.sync_agents_to_maestri_roles(bps)
            return ActionResult(success=True, message=res["message"], data=res)

        if norm in _MAESTRI_LIST_PHRASES:
            ok, out = maestri.list_canvas()
            return ActionResult(success=ok, message=out)

        if norm in _MAESTRI_WORKSPACES_PHRASES:
            ok, out = maestri.list_workspaces()
            return ActionResult(success=ok, message=out)

        if match := _MAESTRI_ASK_RE.match(norm):
            target_agent = match.group(1)
            raw_prompt = re.sub(
                r"^maestri\s+(?:perguntar|pedir|falar|ask)\s+\S+\s+",
                "",
                raw,
                flags=re.IGNORECASE,
            ).strip()
            ok, out = maestri.ask_agent(target_agent, raw_prompt)
            return ActionResult(success=ok, message=out)

        if match := _MAESTRI_RECRUIT_RE.match(norm):
            codename = match.group(1)
            role = (match.group(2) or "").strip()
            ok, out = maestri.recruit_agent(codename=codename, role=role)
            return ActionResult(success=ok, message=out)

        return ActionResult(success=False, message="Comando de agentes/Maestri não reconhecido.")
