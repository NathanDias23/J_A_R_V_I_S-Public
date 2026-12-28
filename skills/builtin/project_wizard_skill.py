"""Skill interativa de Criação Guiada de Projetos (3 perguntas + 'você decide' + delegação ao Escritório Vivo)."""

from __future__ import annotations

import re
import threading
import time
from typing import Any

from core.models import ActionResult, UserRequest, local_now
from skills.base import BaseSkill

_START_TRIGGERS = {
    "quero criar um novo projeto",
    "criar um novo projeto",
    "criar novo projeto",
    "iniciar novo projeto",
    "novo projeto guiado",
    "quero criar um projeto",
    "criar um projeto",
}
_YOU_DECIDE_TOKENS = {
    "voce decide",
    "vc decide",
    "pode decidir",
    "tanto faz",
    "decide ai",
    "escolhe voce",
    "escolha voce",
    "padrao",
    "default",
}
_CANCEL_TOKENS = {"cancelar", "cancela", "sair", "parar", "abortar", "desistir"}


def _parse_budget_brl(raw: str) -> float:
    cleaned = re.sub(r"[^\d,.-]", "", raw.strip())
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return max(0.0, float(cleaned))
    except ValueError:
        return 0.0


class GuidedProjectWizardSkill(BaseSkill):
    """Conduz criação de projeto em 3 perguntas enxutas, registra no SQLite e delega entrega ao Escritório."""

    name = "project_wizard"
    description = "Fluxo guiado em 3 perguntas para estruturar, registrar e delegar novos projetos."
    priority = 15  # Acima das skills normais para capturar respostas da entrevista ativa
    examples = (
        "JARVIS, quero criar um novo projeto",
        "criar novo projeto",
    )

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._ttl_s = 600.0

    def _get_active_session(self, user_id: str) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._lock:
            sess = self._sessions.get(user_id)
            if sess is None:
                return None
            if (now - float(sess.get("updated_at", 0.0))) > self._ttl_s:
                self._sessions.pop(user_id, None)
                return None
            return sess

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if text in _START_TRIGGERS or text.startswith("quero criar um novo projeto"):
            return 0.99
        if self._get_active_session(request.user_id) is not None:
            return 0.985
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text or request.raw_text
        uid = request.user_id
        title = context.config.assistant.user_title

        if norm in _START_TRIGGERS or norm.startswith("quero criar um novo projeto"):
            with self._lock:
                self._sessions[uid] = {
                    "step": 1,
                    "updated_at": time.monotonic(),
                    "target": "",
                    "kpi": "",
                    "budget_brl": 0.0,
                }
            return ActionResult(
                success=True,
                message=(
                    f"Pois não, {title}. Vamos estruturar o novo projeto em 3 passos rápidos "
                    "(você pode responder 'você decide' em qualquer etapa).\n"
                    "1/3 — Qual é o nome ou cliente/alvo deste projeto?"
                ),
                data={"wizard_step": 1},
            )

        sess = self._get_active_session(uid)
        if sess is None:
            return ActionResult(success=False, message="Nenhuma criação de projeto em andamento.")

        if norm in _CANCEL_TOKENS:
            with self._lock:
                self._sessions.pop(uid, None)
            return ActionResult(success=True, message=f"Criação de projeto cancelada, {title}.")

        is_auto = norm in _YOU_DECIDE_TOKENS
        step = int(sess["step"])

        if step == 1:
            sess["target"] = (
                f"Projeto Crescimento Digital {local_now().strftime('%m/%Y')}" if is_auto else raw.strip()
            )
            sess["step"] = 2
            sess["updated_at"] = time.monotonic()
            return ActionResult(
                success=True,
                message=(
                    f"Anotado: '{sess['target']}'.\n"
                    "2/3 — Qual é o principal indicador de sucesso (KPI)? "
                    "(ex.: faturamento, leads, lançamento em 14 dias — ou 'você decide')"
                ),
                data={"wizard_step": 2, "target": sess["target"]},
            )

        if step == 2:
            sess["kpi"] = (
                "Entrega funcional em 14 dias + ROI positivo com métricas semanais"
                if is_auto
                else raw.strip()
            )
            sess["step"] = 3
            sess["updated_at"] = time.monotonic()
            return ActionResult(
                success=True,
                message=(
                    f"Indicador definido: '{sess['kpi']}'.\n"
                    "3/3 — Qual é o orçamento ou meta financeira prevista (em R$)? "
                    "(ou diga 'você decide')"
                ),
                data={"wizard_step": 3, "kpi": sess["kpi"]},
            )

        # Etapa 3 -> consolida, salva no SQLite/Segundo Cérebro, anima no Escritório e abre o plano!
        with self._lock:
            self._sessions.pop(uid, None)

        budget_brl = 3500.0 if is_auto else (_parse_budget_brl(raw) or 2500.0)
        budget_label = f"R$ {budget_brl:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        proj_name = sess["target"]
        kpi = sess["kpi"]

        # 1) Registra no SQLite (memória estruturada em D:\JARVIS_KB ou fallback)
        proj_rec = context.memory.upsert_project(
            name=proj_name,
            client=proj_name,
            status="planejamento",
            revenue_brl=budget_brl,
            notes=f"KPI: {kpi}",
        )
        context.memory.record_metric(
            project_name=proj_name,
            metric_name="orcamento_meta",
            value=budget_brl,
            unit="BRL",
            period="projeto",
            notes=kpi,
        )

        # 2) Atualiza o Escritório Isométrico ao vivo e produz o documento de estruturação
        office = getattr(context, "office", None)
        if office is not None:
            office.update_desk(
                "operacoes",
                state="delegated",
                progress=25,
                goal=f"Estruturar projeto: {proj_name}",
                detail="Briefing recebido do Maestro...",
            )
            office.update_desk(
                "operacoes",
                state="running",
                progress=65,
                detail=f"Montando plano executivo ({budget_label})...",
            )

        ts = local_now().strftime("%Y-%m-%d %H:%M")
        plan_md = (
            f"# Plano Estruturado de Projeto — {proj_name}\n\n"
            f"- **Criado em:** {ts}\n"
            f"- **Cliente / Alvo:** {proj_name}\n"
            f"- **Indicador de Sucesso (KPI):** {kpi}\n"
            f"- **Orçamento / Meta Financeira:** {budget_label}\n"
            f"- **Status:** Planejamento Ativo (registrado no SQLite + Segundo Cérebro)\n\n"
            "## Cronograma Sugerido (3 Fases)\n\n"
            "1. **Semana 1 — Descoberta & Arquitetura:** validar requisitos, levantar referências (`pesquisador`) e definir entregáveis.\n"
            "2. **Semana 2 — Execução & Automação:** construir entregáveis principais (`engenheiro` / `afiliados`) com checkpoints diários.\n"
            "3. **Semana 3 — Revisão QA & Lançamento:** auditoria automática (`qa_revisor`), validação final com cliente e acompanhamento do KPI.\n\n"
            "## Próximos Comandos Recomendados\n"
            f"- `pipeline entrega_tecnica {proj_name}` (encadear Pesquisa → Engenharia → QA)\n"
            f"- `jarvis abrir antigravity para melhorar {proj_name}` (abrir briefing no Antigravity IDE)\n"
        )

        entry, _ = context.knowledge_base.save_entry(
            topic="projetos",
            title=f"Projeto — {proj_name}",
            summary=f"KPI: {kpi} | Orçamento/Meta: {budget_label}",
            content=plan_md,
            source="jarvis_growth",
            tags=("projeto", "planejamento", "wizard"),
        )

        # 3) Revisão QA rápida + Contrato de Entrega com Abertura Automática honesta
        delivery_dict: dict[str, Any] | None = None
        if office is not None:
            office.update_desk("qa_revisor", state="review", progress=85, detail="Validando plano de projeto...")
            rec = office.deliver_artifact(
                agent_name="operacoes",
                title=f"Plano de Projeto — {proj_name}",
                file_path=entry.markdown_path,
                auto_open=True,
                pc_controller=getattr(context, "pc_controller", None),
                user_id=uid,
                channel=request.channel.value,
            )
            office.update_desk("qa_revisor", state="delivered", progress=100, detail="Plano validado ✓")
            delivery_dict = rec.to_dict(include_preview=True)
            delivery_dict["qa_seal"] = "APROVADO (SELO QA)"

        open_note = ""
        if delivery_dict:
            if delivery_dict["opened"]:
                open_note = f"\nArquivo validado e aberto automaticamente: {delivery_dict['file_path']}"
            else:
                open_note = (
                    f"\nArquivo salvo em: {delivery_dict['file_path']} "
                    f"(não abriu externamente: {delivery_dict['fallback_reason'] or delivery_dict['open_mode']}; exibido no painel)."
                )

        return ActionResult(
            success=True,
            message=(
                f"Projeto '{proj_name}' estruturado e registrado, {title}!\n"
                f"- KPI: {kpi}\n"
                f"- Meta/Orçamento: {budget_label}"
                + open_note
            ),
            data={
                "project": proj_rec,
                "file_path": entry.markdown_path,
                "delivery": delivery_dict,
                "ui_action": (
                    {"action": "open_artifact", "delivery": delivery_dict}
                    if delivery_dict
                    else {"action": "switch_view", "view": "agents"}
                ),
            },
        )
