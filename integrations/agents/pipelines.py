"""Pipelines Encadeados Multi-Agente (DAG: Pesquisa -> Produção -> QA Automático com Selo QA)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.events import Event
from core.models import local_now
from core.security import redact_secrets


@dataclass(frozen=True)
class PipelineStageSpec:
    stage_id: str
    agent_name: str
    role_label: str
    prompt_template: str


@dataclass(frozen=True)
class PipelineTemplate:
    name: str
    title: str
    description: str
    stages: tuple[PipelineStageSpec, ...]


BUILTIN_PIPELINES: dict[str, PipelineTemplate] = {
    "campanha_afiliados": PipelineTemplate(
        name="campanha_afiliados",
        title="Pipeline Campanha de Afiliados (Pesquisa → Afiliados → QA)",
        description="Coleta contexto de mercado, gera radar/ranking de ofertas com score TS e audita entrega via QA.",
        stages=(
            PipelineStageSpec(
                stage_id="pesquisa",
                agent_name="pesquisador",
                role_label="Pesquisa de Mercado",
                prompt_template="Levante tendências, dores de compra e diferenciais do nicho: {topic}",
            ),
            PipelineStageSpec(
                stage_id="producao",
                agent_name="afiliados",
                role_label="Radar & Copy de Afiliados",
                prompt_template="radar de ofertas {topic}",
            ),
            PipelineStageSpec(
                stage_id="qa",
                agent_name="qa_revisor",
                role_label="Auditoria & Selo QA",
                prompt_template="Revise consistência, segurança e qualidade da campanha de afiliados para: {topic}",
            ),
        ),
    ),
    "entrega_tecnica": PipelineTemplate(
        name="entrega_tecnica",
        title="Pipeline Entrega Técnica (Pesquisa → Engenharia → QA)",
        description="Pesquisa referências técnicas, elabora plano/código e passa por auditoria automática de QA.",
        stages=(
            PipelineStageSpec(
                stage_id="pesquisa",
                agent_name="pesquisador",
                role_label="Referências Técnicas",
                prompt_template="Pesquise melhores práticas e arquitetura para: {topic}",
            ),
            PipelineStageSpec(
                stage_id="producao",
                agent_name="engenheiro",
                role_label="Arquitetura & Código",
                prompt_template="Produza documento de arquitetura e plano técnico acionável para: {topic}\nContexto anterior:\n{previous_summary}",
            ),
            PipelineStageSpec(
                stage_id="qa",
                agent_name="qa_revisor",
                role_label="Revisão QA & Segurança",
                prompt_template="Audite riscos, testes e lacunas da entrega técnica sobre: {topic}",
            ),
        ),
    ),
    "relatorio_executivo": PipelineTemplate(
        name="relatorio_executivo",
        title="Pipeline Relatório Executivo (Operações → QA)",
        description="Consolida projetos, clientes e receita e valida integridade antes da entrega final.",
        stages=(
            PipelineStageSpec(
                stage_id="producao",
                agent_name="operacoes",
                role_label="Consolidação de Receita",
                prompt_template="relatorio de receita {topic}",
            ),
            PipelineStageSpec(
                stage_id="qa",
                agent_name="qa_revisor",
                role_label="Auditoria Executiva QA",
                prompt_template="Valide integridade e números do relatório executivo ({topic})",
            ),
        ),
    ),
}


@dataclass
class PipelineStageOutcome:
    stage_id: str
    agent_name: str
    role_label: str
    success: bool
    summary: str
    artifacts: list[str] = field(default_factory=list)


class AgentPipelineRunner:
    """Orquestra pipelines encadeados (DAG linear) no Escritório de Agentes com selo QA automático."""

    @staticmethod
    def list_templates() -> list[dict[str, Any]]:
        return [
            {
                "name": tpl.name,
                "title": tpl.title,
                "description": tpl.description,
                "stages": [{"stage_id": s.stage_id, "agent_name": s.agent_name, "role_label": s.role_label} for s in tpl.stages],
            }
            for tpl in BUILTIN_PIPELINES.values()
        ]

    @staticmethod
    def _audit_artifacts_qa(artifacts: list[str], context: Any) -> tuple[bool, list[str]]:
        """Executa checklist determinístico de QA nos arquivos produzidos pelo pipeline."""
        checks: list[str] = []
        all_ok = True

        # 1) Verifica trilha de auditoria SHA-256 do núcleo
        audit_logger = getattr(context, "audit_logger", None)
        if audit_logger is not None and hasattr(audit_logger, "verify_integrity"):
            ver = audit_logger.verify_integrity()
            ok_chain = bool(ver[0])
            checks.append(f"- Integridade SHA-256 da Auditoria: {'APROVADO' if ok_chain else 'ALERTA'} ({ver[-1]})")
            if not ok_chain:
                all_ok = False

        # 2) Valida existência, tamanho e ausência de segredos expostos nos artefatos gerados
        if not artifacts:
            checks.append("- Artefatos intermediários: nenhum arquivo gerado nas etapas anteriores (será consolidado no documento final).")
        for raw_p in artifacts:
            p = Path(raw_p)
            if not p.exists() or not p.is_file():
                checks.append(f"- Arquivo ausente `{p.name}`: FALHA")
                all_ok = False
                continue
            size = p.stat().st_size
            txt = p.read_text(encoding="utf-8", errors="replace")[:8000]
            has_secret_leak = redact_secrets(txt) != txt
            if size < 20 or has_secret_leak:
                checks.append(
                    f"- Artefato `{p.name}` ({size} bytes): {'SEGREDO DETECTADO' if has_secret_leak else 'CONTEÚDO INSUFICIENTE'}"
                )
                all_ok = False
            else:
                checks.append(f"- Artefato `{p.name}` ({size} bytes): APROVADO (conteúdo íntegro e sem vazamento de credenciais)")
        return all_ok, checks

    def run(
        self,
        factory: Any,
        pipeline_name: str,
        topic: str,
        context: Any,
        auto_open_final: bool = True,
    ) -> dict[str, Any]:
        key = pipeline_name.strip().lower().replace("-", "_").replace(" ", "_")
        tpl = BUILTIN_PIPELINES.get(key)
        if tpl is None:
            avail = ", ".join(sorted(BUILTIN_PIPELINES))
            return {
                "success": False,
                "message": f"Pipeline '{pipeline_name}' não encontrado. Disponíveis: {avail}.",
            }

        clean_topic = topic.strip() or "geral"
        run_id = uuid.uuid4().hex[:8]
        office = getattr(context, "office", None)
        bus = getattr(context, "event_bus", None)

        # Marca todas as mesas do pipeline na fila para feedback visual imediato no Grafo Radial
        if office is not None:
            for stg in tpl.stages:
                office.update_desk(
                    stg.agent_name,
                    state="queued",
                    progress=10,
                    goal=f"[{tpl.name}] {clean_topic}",
                    detail=f"Na fila do pipeline ({stg.role_label})",
                    run_id=run_id,
                )

        def _publish_pipeline(status: str, current_stage: str, outcomes_list: list[PipelineStageOutcome]) -> None:
            if bus is not None:
                bus.publish(
                    Event(
                        name="agent.pipeline.update",
                        payload={
                            "run_id": run_id,
                            "pipeline": tpl.name,
                            "title": tpl.title,
                            "topic": clean_topic,
                            "status": status,
                            "current_stage": current_stage,
                            "stages": [
                                {
                                    "stage_id": o.stage_id,
                                    "agent_name": o.agent_name,
                                    "role_label": o.role_label,
                                    "success": o.success,
                                }
                                for o in outcomes_list
                            ],
                        },
                        source="agent_pipeline",
                    )
                )

        outcomes: list[PipelineStageOutcome] = []
        collected_artifacts: list[str] = []
        previous_summary = ""
        qa_passed = True
        qa_checklist: list[str] = []

        _publish_pipeline("running", tpl.stages[0].stage_id, outcomes)

        for stg in tpl.stages:
            if stg.stage_id == "qa":
                if office is not None:
                    office.update_desk(
                        stg.agent_name,
                        state="review",
                        progress=75,
                        goal=f"[QA] {clean_topic}",
                        detail="Executando checklist automático de qualidade e segurança...",
                        run_id=run_id,
                    )
                qa_passed, qa_checklist = self._audit_artifacts_qa(collected_artifacts, context)
                qa_summary = (
                    f"Selo QA: {'APROVADO' if qa_passed else 'COM RESSALVAS'}\n" + "\n".join(qa_checklist)
                )
                outcomes.append(
                    PipelineStageOutcome(
                        stage_id=stg.stage_id,
                        agent_name=stg.agent_name,
                        role_label=stg.role_label,
                        success=qa_passed,
                        summary=qa_summary,
                    )
                )
                if office is not None:
                    office.update_desk(
                        stg.agent_name,
                        state="delivered" if qa_passed else "failed",
                        progress=100,
                        detail="Selo QA: APROVADO" if qa_passed else "Selo QA: COM RESSALVAS",
                        run_id=run_id,
                    )
                _publish_pipeline("running", stg.stage_id, outcomes)
                continue

            prompt = stg.prompt_template.format(topic=clean_topic, previous_summary=previous_summary[:600])
            res = factory.dispatch(
                agent_name=stg.agent_name,
                goal=prompt,
                context=context,
                background=False,
                auto_open_artifact=False,  # Só abre automaticamente na entrega final consolidada com selo QA!
            )
            stage_ok = bool(getattr(res, "success", True))
            stage_sum = str(getattr(res, "summary", ""))
            stage_arts = list(getattr(res, "artifacts", ()) or ())
            if not stage_arts and isinstance(getattr(res, "data", None), dict):
                fp = res.data.get("file_path")
                if fp:
                    stage_arts.append(str(fp))
            collected_artifacts.extend(stage_arts)
            previous_summary = stage_sum or previous_summary
            outcomes.append(
                PipelineStageOutcome(
                    stage_id=stg.stage_id,
                    agent_name=stg.agent_name,
                    role_label=stg.role_label,
                    success=stage_ok,
                    summary=stage_sum,
                    artifacts=stage_arts,
                )
            )
            _publish_pipeline("running", stg.stage_id, outcomes)

        # Consolida documento final do pipeline com Selo QA e entrega via Contrato Auto-Open
        seal_label = "APROVADO (SELO QA)" if qa_passed else "COM RESSALVAS (REVISAR QA)"
        md_parts = [
            f"# {tpl.title} — {clean_topic.title()}",
            "",
            f"- **Execução:** `{run_id}` em {local_now().strftime('%Y-%m-%d %H:%M')}",
            f"- **Selo de Revisão:** **{seal_label}**",
            f"- **Etapas concluídas:** {sum(1 for o in outcomes if o.success)}/{len(outcomes)}",
            "",
        ]
        for idx, o in enumerate(outcomes, start=1):
            md_parts.extend(
                [
                    f"## Etapa {idx}: {o.role_label} (`{o.agent_name}`) — {'OK' if o.success else 'ATENÇÃO'}",
                    "",
                    o.summary or "_Sem saída textual._",
                    "",
                ]
            )
        final_body = "\n".join(md_parts)

        final_path = ""
        delivery_dict: dict[str, Any] | None = None
        kb = getattr(context, "knowledge_base", None)
        if kb is not None:
            entry, _ = kb.save_entry(
                topic=f"pipeline_{tpl.name}",
                title=f"[{seal_label}] {tpl.name}: {clean_topic.title()}",
                summary=f"Pipeline {tpl.name} concluído ({seal_label}) com {len(outcomes)} etapas.",
                content=final_body,
                source="jarvis_growth",
                tags=("pipeline", tpl.name, "qa_aprovado" if qa_passed else "qa_ressalvas"),
            )
            final_path = entry.markdown_path
            if office is not None and final_path:
                rec = office.deliver_artifact(
                    agent_name="qa_revisor",
                    title=f"[{seal_label}] {clean_topic.title()}",
                    file_path=final_path,
                    auto_open=auto_open_final,
                    pc_controller=getattr(context, "pc_controller", None),
                )
                delivery_dict = rec.to_dict(include_preview=True)
                delivery_dict["qa_seal"] = seal_label

        _publish_pipeline("completed", "done", outcomes)

        stage_lines = " → ".join(f"{o.agent_name}({'OK' if o.success else '!'})" for o in outcomes)
        return {
            "success": True,
            "run_id": run_id,
            "pipeline": tpl.name,
            "topic": clean_topic,
            "qa_passed": qa_passed,
            "qa_seal": seal_label,
            "stages": [
                {
                    "stage_id": o.stage_id,
                    "agent_name": o.agent_name,
                    "role_label": o.role_label,
                    "success": o.success,
                    "artifacts": o.artifacts,
                }
                for o in outcomes
            ],
            "file_path": final_path,
            "delivery": delivery_dict,
            "ui_action": {"action": "open_artifact", "delivery": delivery_dict} if delivery_dict else None,
            "message": (
                f"Pipeline '{tpl.name}' concluído para '{clean_topic}' — **{seal_label}**.\n"
                f"- Fluxo: {stage_lines}\n"
                + (f"- Documento final: {final_path}" if final_path else "")
            ),
        }
