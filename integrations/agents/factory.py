"""Fábrica e orquestração de sub-agentes especializados persistentes com execução síncrona e assíncrona."""

from __future__ import annotations

import json
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.llm import LLMMessage
from core.models import local_now
from core.tools import run_llm_with_tools
from integrations.agents.contracts import SubAgentRegistry, SubAgentResult, SubAgentTask

_DELIVERABLE_GOAL_HINTS = (
    "documento",
    "plano",
    "relatorio",
    "relatório",
    "codigo",
    "código",
    "script",
    "arquitetura",
    "proposta",
    "template",
    "estrategia",
    "estratégia",
    "estudo",
    "guia",
    "checklist",
    "arquivo",
    "radar",
    "campanha",
    "revisao",
    "revisão",
    "auditoria",
)


@dataclass
class AgentBlueprint:
    """Definição persistente de um agente especializado criado pelo JARVIS ou pelo usuário."""

    name: str
    specialty: str
    instructions: str
    tools_enabled: bool = True
    preferred_language: str = "python"
    floor: int = 1
    builtin: bool = False
    created_at: str = field(default_factory=lambda: local_now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "specialty": self.specialty,
            "instructions": self.instructions,
            "tools_enabled": self.tools_enabled,
            "preferred_language": self.preferred_language,
            "floor": self.floor,
            "builtin": self.builtin,
            "created_at": self.created_at,
        }


class DynamicSpecialistAgent:
    """Agente especialista executável via cérebro LLM + ferramentas do JARVIS ou sensores diretos."""

    def __init__(self, blueprint: AgentBlueprint) -> None:
        self.blueprint = blueprint
        self.name = blueprint.name
        self.specialty = blueprint.specialty

    def run(self, task: SubAgentTask, context: Any) -> SubAgentResult:
        goal = task.goal.strip()
        if not goal:
            return SubAgentResult(agent_name=self.name, success=False, summary="Objetivo da tarefa vazio.")

        office = getattr(context, "office", None)
        run_id = uuid.uuid4().hex[:8]
        if office is not None:
            office.update_desk(
                self.name,
                state="delegated",
                progress=20,
                goal=goal,
                detail=f"Delegado: {goal[:90]}",
                run_id=run_id,
            )

        def _finalize_with_delivery(
            result: SubAgentResult,
            deliverable_title: str = "",
            deliverable_body: str = "",
        ) -> SubAgentResult:
            artifacts = list(result.artifacts)
            data = dict(result.data or {})
            summary = result.summary
            lower_goal = goal.lower()
            wants_deliverable = bool(artifacts) or any(h in lower_goal for h in _DELIVERABLE_GOAL_HINTS)

            if result.success and not artifacts and wants_deliverable and deliverable_body and getattr(context, "knowledge_base", None) is not None:
                if office is not None:
                    office.update_desk(
                        self.name,
                        state="review",
                        progress=85,
                        detail="Consolidando entrega e validando arquivo...",
                        run_id=run_id,
                    )
                try:
                    entry, _ = context.knowledge_base.save_entry(
                        topic=f"entrega_{self.name}",
                        title=deliverable_title or f"Entrega {self.name}: {goal[:60]}",
                        summary=deliverable_body[:260].replace("\n", " "),
                        content=deliverable_body,
                        source="jarvis_growth",
                        tags=("agente", self.name, "entrega"),
                    )
                    if entry.markdown_path:
                        artifacts.append(entry.markdown_path)
                except Exception:  # noqa: BLE001
                    pass

            if result.success and artifacts and office is not None:
                auto_open_cfg = bool(getattr(getattr(context.config, "business", None), "auto_open_delivered_artifacts", True))
                rec = office.deliver_artifact(
                    agent_name=self.name,
                    title=deliverable_title or f"{self.name}: {goal[:60]}",
                    file_path=artifacts[0],
                    auto_open=bool(task.auto_open_artifact and auto_open_cfg),
                    pc_controller=getattr(context, "pc_controller", None),
                )
                rec_dict = rec.to_dict(include_preview=True)
                data["delivery"] = rec_dict
                data.setdefault("ui_action", {"action": "open_artifact", "delivery": rec_dict})
                open_status = (
                    f"aberto automaticamente ({rec.file_path})"
                    if rec.opened
                    else f"salvo em {rec.file_path} (fallback: {rec.fallback_reason or rec.open_mode})"
                )
                if rec.file_path not in summary:
                    summary = f"{summary}\n[Entrega registrada] {open_status}"
            elif office is not None:
                office.update_desk(
                    self.name,
                    state="delivered" if result.success else "failed",
                    progress=100,
                    detail="Concluído." if result.success else summary[:140],
                    run_id=run_id,
                )

            return SubAgentResult(
                agent_name=result.agent_name,
                success=result.success,
                summary=summary,
                artifacts=tuple(artifacts),
                data=data,
                pending_confirmation=result.pending_confirmation,
            )

        if office is not None:
            office.update_desk(
                self.name,
                state="running",
                progress=45,
                detail=f"Executando: {goal[:100]}",
                run_id=run_id,
            )

        # Execução direta rápida para agentes operacionais/negócios/telemetria mesmo sem LLM
        key = self.name.lower()
        business = getattr(context, "business", None)

        if key == "openjarvis_core" and getattr(context, "openjarvis", None) is not None:
            out = context.openjarvis.run_conductor_plan(goal)
            return _finalize_with_delivery(
                SubAgentResult(
                    agent_name=self.name,
                    success=bool(out.get("ok")),
                    summary=str(out.get("text", "")),
                    data=out,
                ),
                deliverable_title=f"Plano DAG OpenJarvis — {goal[:48]}",
                deliverable_body=str(out.get("text", "")),
            )

        if key == "openultron_pilot" and getattr(context, "openultron", None) is not None:
            res = context.openultron.request_pilot_task(goal)
            return SubAgentResult(
                agent_name=self.name,
                success=res.success,
                summary=res.message,
                data=res.data,
                pending_confirmation=res.pending_confirmation,
            )

        if key in {"afiliados", "radar_ml", "radar_shopee"} and business is not None:
            niche = re.sub(
                r"^(?:radar\s+de\s+ofertas|ofertas|afiliados|shopee|mercado\s+livre|pipeline|buscar|pesquisar)\s*(?:de|para|sobre)?\s*",
                "",
                goal,
                flags=re.IGNORECASE,
            ).strip() or ("achadinhos shopee" if key == "radar_shopee" else "tecnologia")
            out = business.run_affiliate_radar(niche=niche, auto_open=bool(task.auto_open_artifact))
            return SubAgentResult(
                agent_name=self.name,
                success=bool(out.get("success", True)),
                summary=str(out.get("message", "")),
                artifacts=(str(out["file_path"]),) if out.get("file_path") else (),
                data=out,
            )

        if key in {"operacoes", "estrategista_receita"} and business is not None and any(
            w in goal.lower() for w in ("receita", "faturamento", "relatorio", "relatório", "projetos", "clientes", "metricas", "métricas", "roi", "epc")
        ):
            out = business.generate_revenue_report(period="mensal", auto_open=bool(task.auto_open_artifact))
            return SubAgentResult(
                agent_name=self.name,
                success=bool(out.get("success", True)),
                summary=str(out.get("message", "")),
                artifacts=(str(out["file_path"]),) if out.get("file_path") else (),
                data=out,
            )

        if key == "blue_team" and getattr(context, "cyber_lab", None) is not None and (context.llm is None or not context.llm.is_configured()):
            rep = context.cyber_lab.audit_logs_and_hardening()
            lines = [f"[Blue Team] {c['status']} — {c['item']}: {c['detail']}" for c in rep.get("checklist", [])]
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=True, summary="\n".join(lines), data=rep),
                deliverable_title="Auditoria Blue Team WSL",
                deliverable_body="\n".join(lines),
            )

        if key in {"red_team", "red_team_edu"} and getattr(context, "cyber_lab", None) is not None and (context.llm is None or not context.llm.is_configured()):
            rep = context.cyber_lab.get_red_team_lesson(topic=goal or "injection")
            lesson = rep.get("lesson") or {}
            txt = f"[{lesson.get('id', 'OWASP')}] {lesson.get('title', '')}\nDefesa: {lesson.get('secure_pattern', '')}"
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=bool(rep.get("ok")), summary=txt, data=rep),
                deliverable_title=f"OWASP Lab — {lesson.get('id', 'Estudo')}",
                deliverable_body=txt,
            )

        if key == "auditor_codigo" and getattr(context, "cyber_lab", None) is not None and (context.llm is None or not context.llm.is_configured()):
            target_file = next((tok for tok in goal.split() if "/" in tok or tok.endswith((".py", ".js", ".ts"))), "ui/server.py")
            rep = context.cyber_lab.audit_static_code_hygiene(target_file)
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=bool(rep.get("ok")), summary=str(rep.get("message", "")), data=rep),
                deliverable_title=f"Auditoria Estática — {target_file}",
                deliverable_body=str(rep.get("message", "")),
            )

        if key == "scout_dallas" and "gods_eye" in context.sensors and (context.llm is None or not context.llm.is_configured()):
            snap = context.sensors["gods_eye"].collect_snapshot(layers=("dallas_focus", "market"))
            brief = context.sensors["gods_eye"].format_briefing_text(snap, focus_layer="dallas_focus")
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=True, summary=brief, data={"snapshot": snap}),
                deliverable_title="Inteligência Dallas/TX",
                deliverable_body=brief,
            )

        if key == "teologo_biblico" and "bible" in context.sensors and (context.llm is None or not context.llm.is_configured()):
            bible = context.sensors["bible"]
            study = bible.get_theology_study(goal)
            if study:
                txt = f"{study['title']}\n{study['overview']}"
            else:
                p = bible.lookup_passage(goal)
                txt = f"{p.reference} ({p.translation}): {p.text}" if p.available else bible.get_daily_devotional().verse_text
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=True, summary=txt),
                deliverable_title=f"Estudo Bíblico — {goal[:48]}",
                deliverable_body=txt,
            )

        if key == "agenda_rotina" and (context.llm is None or not context.llm.is_configured()):
            rems = context.memory.list_reminders(status="pending", limit=10) if hasattr(context.memory, "list_reminders") else []
            rt = context.memory.list_routine()
            lines = ["Agenda & Rotina:"]
            lines.extend(f"- {r.time_label}: {r.title}" for r in rt[:6])
            lines.extend(f"- Lembrete ({r['due_label']}): {r['title']}" for r in rems[:6])
            txt = "\n".join(lines)
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=True, summary=txt),
                deliverable_title="Agenda & Lembretes",
                deliverable_body=txt,
            )

        if key == "curador_memoria" and (context.llm is None or not context.llm.is_configured()):
            hits = context.knowledge_base.search(goal, limit=4)
            txt = "\n".join(f"- [{h.topic}] {h.title}: {h.summary[:160]}" for h in hits) or "Nenhuma nota encontrada no Segundo Cérebro."
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=True, summary=txt),
                deliverable_title=f"Curadoria Segundo Cérebro — {goal[:40]}",
                deliverable_body=txt,
            )

        if key == "qa_revisor" and (context.llm is None or not context.llm.is_configured()):
            audit_ok, audit_msg = (True, "Auditoria não configurada.")
            if getattr(context, "audit_logger", None) is not None and hasattr(context.audit_logger, "verify_integrity"):
                ver = context.audit_logger.verify_integrity()
                audit_ok = bool(ver[0])
                audit_msg = str(ver[-1])
            doctor_txt = ""
            if getattr(context, "doctor", None) is not None:
                rep = context.doctor.run_all()
                doctor_txt = context.doctor.format_report(rep)
            body = (
                f"# Revisão Técnica & QA — {goal}\n\n"
                f"- Integridade da Trilha de Auditoria SHA-256: {'OK' if audit_ok else 'ALERTA'} ({audit_msg})\n"
                + (f"\n## Diagnóstico do Sistema\n\n{doctor_txt}\n" if doctor_txt else "")
            )
            return _finalize_with_delivery(
                SubAgentResult(
                    agent_name=self.name,
                    success=audit_ok,
                    summary=f"[Agente {self.name}] Revisão concluída. Auditoria: {audit_msg}",
                    data={"audit_ok": audit_ok},
                ),
                deliverable_title=f"QA Revisão — {goal[:50]}",
                deliverable_body=body,
            )

        if key == "organizador" and any(w in goal.lower() for w in ("saude", "saúde", "pc", "diagnostico", "temporarios")):
            res = context.pc_controller.diagnose_pc_health(
                system_sensor=context.sensors["system"],
                knowledge_base=context.knowledge_base,
            )
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=res.success, summary=res.message, data=res.data),
                deliverable_title="Diagnóstico de Saúde do PC",
                deliverable_body=res.message,
            )

        if key == "sentinela" and "gods_eye" in context.sensors:
            snap = context.sensors["gods_eye"].collect_snapshot()
            brief = context.sensors["gods_eye"].format_briefing_text(snap)
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=True, summary=brief, data={"snapshot": snap}),
                deliverable_title="Briefing Olho de Deus",
                deliverable_body=brief,
            )

        if key == "triagem" and getattr(context, "triage", None) is not None:
            rep = context.triage.run_triage()
            txt = context.triage.format_summary(rep)
            return _finalize_with_delivery(
                SubAgentResult(agent_name=self.name, success=True, summary=txt, data=rep),
                deliverable_title="Triagem Executiva",
                deliverable_body=txt,
            )

        if key in {"pesquisador", "pesquisador_web"} and (context.llm is None or not context.llm.is_configured()):
            web_res = context.sensors["web_research"].research_topic(goal)
            if web_res.success:
                entry, _ = context.knowledge_base.save_entry(
                    topic="agente_pesquisador",
                    title=web_res.title,
                    summary=web_res.summary,
                    content=web_res.details,
                    source=web_res.source,
                    source_url=web_res.source_url,
                    tags=("agente", "pesquisa"),
                )
                return _finalize_with_delivery(
                    SubAgentResult(
                        agent_name=self.name,
                        success=True,
                        summary=f"[Agente {self.name}] Estudo concluído e salvo no Segundo Cérebro: {web_res.title}\n{web_res.summary}",
                        artifacts=(entry.markdown_path,),
                    ),
                    deliverable_title=web_res.title,
                    deliverable_body=web_res.details,
                )

        # Execução inteligente via LLM + Function Calling com a persona especializada do agente
        if context.llm is not None and context.llm.is_configured():
            sys_prompt = (
                f"Você é o sub-agente especializado '{self.name}' do sistema J.A.R.V.I.S.\n"
                f"Especialidade: {self.specialty}\n"
                f"Linguagem técnica preferida: {self.blueprint.preferred_language}\n"
                f"Diretrizes operacionais: {self.blueprint.instructions}\n"
                "Responda em português do Brasil de forma objetiva, técnica e acionável. "
                "Use as ferramentas disponíveis sempre que precisar de dados em tempo real."
            )
            messages = [
                LLMMessage(role="system", content=sys_prompt),
                LLMMessage(role="user", content=goal),
            ]
            if self.blueprint.tools_enabled:
                resp, ui_action, tools_used = run_llm_with_tools(
                    llm=context.llm,
                    messages=messages,
                    context=context,
                    max_rounds=2,
                    allow_agent_dispatch=False,
                    initial_untrusted=bool(task.untrusted_context),
                )
            else:
                resp = context.llm.chat(messages)
                ui_action, tools_used = None, []

            if resp.success:
                data: dict[str, Any] = {"provider": resp.provider, "tools_used": tools_used}
                if ui_action:
                    data["ui_action"] = ui_action
                pending_conf = getattr(resp, "_pending_confirmation", None)
                return _finalize_with_delivery(
                    SubAgentResult(
                        agent_name=self.name,
                        success=True,
                        summary=f"[Agente {self.name}] {resp.content}",
                        data=data,
                        pending_confirmation=pending_conf,
                    ),
                    deliverable_title=f"Entrega {self.name}: {goal[:60]}",
                    deliverable_body=resp.content,
                )
            return _finalize_with_delivery(
                SubAgentResult(
                    agent_name=self.name,
                    success=False,
                    summary=f"[Agente {self.name}] Falha ao consultar LLM: {resp.error}",
                )
            )

        return _finalize_with_delivery(
            SubAgentResult(
                agent_name=self.name,
                success=False,
                summary=f"Agente '{self.name}' requer um provedor LLM ativo ou Ollama local para executar esta tarefa.",
            )
        )


DEFAULT_BLUEPRINTS: tuple[AgentBlueprint, ...] = (
    # ==================== 1F — COMANDO, TRIAGEM & ROTINA ====================
    AgentBlueprint(
        name="jarvis_maestro",
        specialty="Orquestrador central de agentes, pipelines DAG, Multi-IA e coordenação executiva do HQ.",
        instructions="Coordene especialistas entre os 6 andares, valide entregas, sintetize respostas e mantenha o plano coeso.",
        preferred_language="python",
        floor=1,
        builtin=True,
    ),
    AgentBlueprint(
        name="triagem",
        specialty="Triagem executiva de WhatsApp, E-mail (IMAP/Gmail) e Telegram com proteção de dados sensíveis.",
        instructions="Separe itens já resolvidos dos que exigem atenção ou aprovação explícita do usuário, protegendo dados sensíveis.",
        preferred_language="python",
        floor=1,
        builtin=True,
    ),
    AgentBlueprint(
        name="agenda_rotina",
        specialty="Gestão de Calendário (Google Calendar), lembretes proativos, blocos de foco e rotinas recorrentes.",
        instructions="Organize compromissos, conflitos de horário, lembretes em PT-BR e revisões diárias de produtividade.",
        preferred_language="python",
        floor=1,
        builtin=True,
    ),
    AgentBlueprint(
        name="sentinela",
        specialty="Saúde do PC, telemetria de sistema (CPU/RAM/disco/rede) e radar situacional Olho de Deus.",
        instructions="Monitore saúde do computador, anomalias climáticas, mercado, ISS e disponibilidade dos serviços locais.",
        preferred_language="python",
        floor=1,
        builtin=True,
    ),
    # ==================== 2F — ENGENHARIA, RPA & POLIGLOTA ====================
    AgentBlueprint(
        name="engenheiro_python",
        specialty="Engenharia Python Sênior, automação RPA, Clean Architecture, performance e refatoração segura.",
        instructions="Projete e implemente código Python limpo, tipado, modular, testável e seguro seguindo Clean Architecture.",
        preferred_language="python",
        floor=2,
        builtin=True,
    ),
    AgentBlueprint(
        name="arquiteto_poliglota",
        specialty="Arquitetura poliglota multi-linguagem (TypeScript, JavaScript, Go, Rust, C/C++, Java, C#, SQL).",
        instructions="Escolha a linguagem ideal para cada carga, crie contratos JSON limpos e otimize latência e memória.",
        preferred_language="typescript",
        floor=2,
        builtin=True,
    ),
    AgentBlueprint(
        name="qa_revisor",
        specialty="QA, testes automatizados, uTest, revisão técnica de entregas e validação de auditoria SHA-256.",
        instructions="Revise documentos, planos e códigos antes da entrega final apontando riscos, casos de borda e validações.",
        preferred_language="python",
        floor=2,
        builtin=True,
    ),
    AgentBlueprint(
        name="devops_docker",
        specialty="WSL, Docker Compose, containers isolados, CI/CD, automação de ambiente e deploy seguro.",
        instructions="Estruture containers com bind 127.0.0.1, scripts WSL reproduzíveis, observabilidade e rollback seguro.",
        preferred_language="bash",
        floor=2,
        builtin=True,
    ),
    # ==================== 3F — NEGÓCIOS, AFILIADOS & CONTEÚDO ====================
    AgentBlueprint(
        name="radar_shopee",
        specialty="Caçador de achadinhos, tendências virais, ofertas de alta conversão e links de afiliado Shopee.",
        instructions="Identifique produtos virais com alto apelo visual, boa avaliação e margem atrativa sem publicar sem aprovação.",
        preferred_language="typescript",
        floor=3,
        builtin=True,
    ),
    AgentBlueprint(
        name="radar_ml",
        specialty="Radar de ofertas no Mercado Livre Brasil, monitoramento de histórico e alertas de queda real de preço.",
        instructions="Analise preços reais, histórico de descontos, EPC e potencial de comissão no Mercado Livre.",
        preferred_language="typescript",
        floor=3,
        builtin=True,
    ),
    AgentBlueprint(
        name="copy_video",
        specialty="Roteiros persuasivos, ganchos de 3 segundos e legendas para Reels, TikTok e Shopee Video.",
        instructions="Escreva roteiros curtos de alta retenção com gancho forte, demonstração clara e CTA natural.",
        preferred_language="python",
        floor=3,
        builtin=True,
    ),
    AgentBlueprint(
        name="estrategista_receita",
        specialty="Métricas comerciais, cálculo de EPC/ROI, gestão de projetos/clientes e relatórios de faturamento.",
        instructions="Consolide KPIs, projeções de receita, funis de conversão e planos executivos acionáveis.",
        preferred_language="python",
        floor=3,
        builtin=True,
    ),
    # ==================== 4F — CIBERSEGURANÇA (LAB WSL) ====================
    AgentBlueprint(
        name="blue_team",
        specialty="Defesa Cibernética (Lab WSL/Docker): auditoria local de portas, logs SHA-256 e hardening.",
        instructions="Audite exclusivamente alvos locais (127.0.0.1/localhost/containers), identifique exposições e recomende hardening.",
        preferred_language="bash",
        floor=4,
        builtin=True,
    ),
    AgentBlueprint(
        name="red_team_edu",
        specialty="AppSec & Threat Modeling Educacional (OWASP Top 10 em Lab Local 127.0.0.1): mecânica e defesa.",
        instructions="Atue exclusivamente como mentor ético de OWASP Top 10 e código seguro respeitando trava estrita 127.0.0.1.",
        preferred_language="python",
        floor=4,
        builtin=True,
    ),
    AgentBlueprint(
        name="auditor_codigo",
        specialty="Análise estática de segurança (SAST), detecção de segredos hardcoded, XSS, SSRF e SQLi.",
        instructions="Inspecione arquivos locais do projeto reportando vulnerabilidades por severidade com correção exata.",
        preferred_language="python",
        floor=4,
        builtin=True,
    ),
    # ==================== 5F — EXPANSÃO GLOBAL (DALLAS/TX), CARREIRA & ESTUDOS ====================
    AgentBlueprint(
        name="scout_dallas",
        specialty="Inteligência Dallas/Texas (EUA): vagas TI/Automação, custo de vida USD/BRL e imigração oficial.",
        instructions="Monitore vagas tech em DFW/Texas, salários, custo de vida e fontes oficiais USCIS/Visa Bulletin.",
        preferred_language="python",
        floor=5,
        builtin=True,
    ),
    AgentBlueprint(
        name="tutor_ads",
        specialty="Tutor acadêmico de ADS (UNINTER) e Ciência da Computação: algoritmos, redes, BD e engenharia.",
        instructions="Explique matérias de ADS com clareza, exemplos práticos em código, resumos de prova e exercícios resolvidos.",
        preferred_language="python",
        floor=5,
        builtin=True,
    ),
    AgentBlueprint(
        name="coach_ingles",
        specialty="Prática de Inglês Técnico, entrevistas internacionais de TI, vocabulário de código e pronúncia.",
        instructions="Conduza diálogos bilíngues práticos, corrija frases com gentileza e simule entrevistas técnicas para os EUA.",
        preferred_language="python",
        floor=5,
        builtin=True,
    ),
    # ==================== 6F — BIBLIOTECA, TEOLOGIA, MÚSICA & SEGUNDO CÉREBRO ====================
    AgentBlueprint(
        name="pesquisador_web",
        specialty="Pesquisa profunda na internet, checagem cruzada de fontes e síntese estruturada.",
        instructions="Pesquise fontes confiáveis na web, compare evidências e arquive estudos prontos no Segundo Cérebro.",
        preferred_language="python",
        floor=6,
        builtin=True,
    ),
    AgentBlueprint(
        name="teologo_biblico",
        specialty="Estudos bíblicos aprofundados (66 livros, NVI/ARA/ACF/NTLH/KJV), exegese e referências cruzadas.",
        instructions="Compare traduções com fidelidade às Escrituras, apresente contexto histórico-literário e aplicação prática.",
        preferred_language="python",
        floor=6,
        builtin=True,
    ),
    AgentBlueprint(
        name="produtor_musical",
        specialty="Teoria musical, harmonia, timbres, setups de guitarra, cadeia de pedais e regulagem de pedaleira.",
        instructions="Ajude com escalas, campos harmônicos, timbres worship/rock/blues, EQ, IRs e presets de pedaleira.",
        preferred_language="python",
        floor=6,
        builtin=True,
    ),
    AgentBlueprint(
        name="curador_memoria",
        specialty="Curadoria do Segundo Cérebro (Obsidian Vault em D:\\JARVIS_KB), tags, wikilinks e busca híbrida.",
        instructions="Organize notas Markdown, conecte aprendizados com wikilinks e mantenha o cofre D:\\JARVIS_KB limpo e pesquisável.",
        preferred_language="python",
        floor=6,
        builtin=True,
    ),
    # ==================== COMPATIBILIDADE PRESERVADA (PIPELINES & SKILLS v7–v9) ====================
    AgentBlueprint(
        name="pesquisador",
        specialty="Pesquisa profunda na internet, síntese técnica e arquivamento no Segundo Cérebro/HD externo.",
        instructions="Pesquise fontes confiáveis na web e salve resumos estruturados no Segundo Cérebro quando útil.",
        preferred_language="python",
        floor=6,
        builtin=True,
    ),
    AgentBlueprint(
        name="engenheiro",
        specialty="Arquitetura de software poliglota (11 linguagens), automação RPA, revisão de código e scripts otimizados.",
        instructions="Domine geração, análise e execução segura em Python, TypeScript, Go, Rust, C/C++, Java, C#, SQL, PowerShell e Bash.",
        preferred_language="typescript",
        floor=2,
        builtin=True,
    ),
    AgentBlueprint(
        name="organizador",
        specialty="Diagnóstico de saúde do PC, organização de pastas autorizadas e relatórios de manutenção segura.",
        instructions="Audite recursos do PC e arquivos permitidos respeitando políticas de confirmação.",
        preferred_language="powershell",
        floor=2,
        builtin=True,
    ),
    AgentBlueprint(
        name="afiliados",
        specialty="Radar de ofertas, programas de afiliados, cupons, margens e campanhas de conversão.",
        instructions="Identifique ofertas de alto potencial, calcule margens/ROI e gere relatórios estruturados.",
        preferred_language="typescript",
        floor=3,
        builtin=True,
    ),
    AgentBlueprint(
        name="operacoes",
        specialty="Operações, gestão de clientes, projetos, relatórios de receita/performance e templates reutilizáveis.",
        instructions="Organize entregas para clientes, acompanhe receita/KPIs e consolide relatórios executivos.",
        preferred_language="python",
        floor=3,
        builtin=True,
    ),
    # ==================== FUSÃO v10.1 (OPENJARVIS CORE & OPENULTRON ENGINE) ====================
    AgentBlueprint(
        name="openjarvis_core",
        specialty="Motor local-first OpenJarvis: Conductor DAG, LoopGuard anti-ciclo, TraceStore FTS5 e catálogo SKILL.md.",
        instructions="Planeje tarefas em DAG local-first priorizando modelos locais/rápidos e registrando eficiência e traces.",
        preferred_language="python",
        floor=2,
        builtin=True,
    ),
    AgentBlueprint(
        name="openultron_pilot",
        specialty="Motor OpenUltron Engine: Pilot UIA-First com Kill-Switch, Escudo PII OWASP LLM02 e Rotinas Zero-LLM.",
        instructions="Planeje automações desktop seguras em micro-DSL Pilot exigindo confirmação humana e bloqueando janelas sensíveis.",
        preferred_language="python",
        floor=1,
        builtin=True,
    ),
)


class AgentFactory(SubAgentRegistry):
    """Gerencia agentes built-in + criação/persistência dinâmica de novos agentes e despacho assíncrono."""

    def __init__(self, storage_path: Path) -> None:
        super().__init__()
        self._storage_path = storage_path
        self._blueprints: dict[str, AgentBlueprint] = {}
        self._logger = logging.getLogger("jarvis.agents.factory")
        self._load_all()

    def _load_all(self) -> None:
        for bp in DEFAULT_BLUEPRINTS:
            self._register_blueprint(bp)
        if not self._storage_path.exists():
            return
        try:
            raw = json.loads(self._storage_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict) and item.get("name"):
                        bp = AgentBlueprint(
                            name=str(item["name"]).strip(),
                            specialty=str(item.get("specialty") or "Especialista customizado").strip(),
                            instructions=str(item.get("instructions") or "").strip(),
                            tools_enabled=bool(item.get("tools_enabled", True)),
                            preferred_language=str(item.get("preferred_language") or "python").strip().lower(),
                            builtin=False,
                            created_at=str(item.get("created_at") or local_now().isoformat(timespec="seconds")),
                        )
                        self._register_blueprint(bp)
        except (OSError, json.JSONDecodeError) as exc:
            self._logger.warning("Falha ao carregar agentes customizados: %s", exc)

    def _register_blueprint(self, bp: AgentBlueprint) -> None:
        key = bp.name.strip().lower()
        self._blueprints[key] = bp
        self.register(DynamicSpecialistAgent(bp))

    def _save_custom(self) -> None:
        custom = [bp.to_dict() for bp in self._blueprints.values() if not bp.builtin]
        try:
            self._storage_path.parent.mkdir(parents=True, exist_ok=True)
            self._storage_path.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            self._logger.warning("Falha ao salvar agents_registry.json: %s", exc)

    def create_agent(
        self,
        name: str,
        specialty: str,
        instructions: str = "",
        preferred_language: str = "python",
    ) -> tuple[bool, str, AgentBlueprint | None]:
        clean_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip()).strip("_").lower()
        if not clean_name:
            return False, "Informe um nome válido para o agente (ex.: analista_dados).", None
        existing = self._blueprints.get(clean_name)
        if existing is not None and existing.builtin:
            return False, f"O nome '{clean_name}' é reservado para um agente padrão do núcleo.", None
        clean_spec = specialty.strip() or "Assistente especializado"
        clean_inst = instructions.strip() or f"Atue como especialista em {clean_spec}."
        bp = AgentBlueprint(
            name=clean_name,
            specialty=clean_spec,
            instructions=clean_inst,
            tools_enabled=True,
            preferred_language=preferred_language.strip().lower() or "python",
            builtin=False,
        )
        self._register_blueprint(bp)
        self._save_custom()
        return True, f"Agente especializado '{bp.name}' criado e pronto para despacho ({bp.specialty}).", bp

    def remove_agent(self, name: str) -> tuple[bool, str]:
        key = name.strip().lower()
        bp = self._blueprints.get(key)
        if bp is None:
            return False, f"Agente '{name}' não encontrado."
        if bp.builtin:
            return False, f"O agente '{bp.name}' faz parte do núcleo padrão e não pode ser removido."
        self._blueprints.pop(key, None)
        self._agents.pop(key, None)
        self._save_custom()
        return True, f"Agente customizado '{bp.name}' removido."

    def list_detailed(self) -> list[dict[str, Any]]:
        return [bp.to_dict() for bp in sorted(self._blueprints.values(), key=lambda x: (not x.builtin, x.name))]

    def dispatch(
        self,
        agent_name: str,
        goal: str,
        context: Any,
        background: bool = False,
        untrusted_context: bool = False,
        auto_open_artifact: bool = True,
    ) -> SubAgentResult | dict[str, Any]:
        agent = self.get(agent_name)
        if agent is None:
            available = ", ".join(sorted(self._blueprints.keys()))
            return SubAgentResult(
                agent_name=agent_name,
                success=False,
                summary=f"Agente '{agent_name}' não encontrado. Agentes disponíveis: {available}.",
            )
        task = SubAgentTask(
            goal=goal,
            untrusted_context=untrusted_context,
            auto_open_artifact=auto_open_artifact,
        )
        office = getattr(context, "office", None)
        if office is not None:
            office.update_desk(agent.name, state="queued", progress=10, goal=goal, detail="Na fila de execução...")

        bg = getattr(context, "background", None)
        if background and bg is not None:
            rec = bg.submit(
                title=f"Agente {agent.name}: {goal[:60]}",
                category="agent",
                fn=lambda: agent.run(task, context).summary,
            )
            return {
                "async": True,
                "task": rec.to_dict(),
                "message": f"Agente '{agent.name}' despachado em segundo plano (tarefa #{rec.task_id}). Avisarei ao concluir.",
            }
        return agent.run(task, context)

    def dispatch_parallel(
        self,
        assignments: list[tuple[str, str]],
        context: Any,
        auto_open_artifact: bool = False,
    ) -> list[SubAgentResult]:
        """Executa múltiplos agentes especializados em paralelo atualizando o Escritório em tempo real."""
        if not assignments:
            return []
        results: list[SubAgentResult] = []
        max_workers = min(4, max(1, len(assignments)))
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="jarvis-office-par") as pool:
            futs = [
                pool.submit(
                    self.dispatch,
                    agent_name=name,
                    goal=goal,
                    context=context,
                    background=False,
                    auto_open_artifact=auto_open_artifact,
                )
                for name, goal in assignments
            ]
            for fut in as_completed(futs):
                out = fut.result()
                if isinstance(out, SubAgentResult):
                    results.append(out)
        return results

    def run_pipeline(
        self,
        pipeline_name: str,
        topic: str,
        context: Any,
        auto_open_final: bool = True,
    ) -> dict[str, Any]:
        """Executa um pipeline encadeado (DAG: Pesquisa -> Produção -> QA Automático com Selo QA)."""
        from integrations.agents.pipelines import AgentPipelineRunner

        return AgentPipelineRunner().run(
            factory=self,
            pipeline_name=pipeline_name,
            topic=topic,
            context=context,
            auto_open_final=auto_open_final,
        )
