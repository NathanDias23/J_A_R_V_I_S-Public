"""Skill de Parceria de Crescimento: Radar de Afiliados, Projetos, Receita e Templates Reutilizáveis."""

from __future__ import annotations

import re
from typing import Any

from core.models import ActionResult, UserRequest
from core.router import extract_original_tail
from skills.base import BaseSkill

_RADAR_RE = re.compile(
    r"^(?:radar\s+de\s+ofertas|pipeline\s+afiliados?|ofertas\s+afiliados?|radar\s+afiliados?)(?:\s+(.+))?$"
)
_REG_PROJ_RE = re.compile(r"^(?:registrar|salvar|atualizar|novo)\s+projeto\s+(.+)$")
_REG_REV_RE = re.compile(r"^(?:registrar|lancar|anotar)\s+(?:receita|faturamento)\s+(.+)$")
_REG_METRIC_RE = re.compile(r"^(?:registrar|lancar|anotar)\s+metrica\s+(.+)$")
_REV_REPORT_RE = re.compile(r"^(?:relatorio\s+de\s+receita|relatorio\s+financeiro|relatorio\s+negocios)(?:\s+(.+))?$")
_SAVE_TPL_RE = re.compile(r"^(?:salvar|criar|registrar)\s+template\s+(.+)$")

_LIST_PROJECTS = {"meus projetos", "listar projetos", "projetos", "ver projetos"}
_LIST_TEMPLATES = {"meus templates", "listar templates", "templates", "ver templates"}


def _parse_float(raw: str) -> float:
    cleaned = re.sub(r"[^\d,.-]", "", raw.strip())
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


class BusinessGrowthSkill(BaseSkill):
    name = "business_growth"
    description = "Pipelines de afiliados, gestão de projetos/clientes, relatórios de receita e templates."
    priority = 27
    examples = (
        "radar de ofertas tecnologia",
        "registrar projeto Site Cliente X | Empresa X | 4500",
        "registrar receita Site Cliente X | 4500 | Pagamento 1a parcela",
        "relatorio de receita mensal",
        "salvar template proposta | Proposta Comercial | Escopo e prazos...",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if text in _LIST_PROJECTS or text in _LIST_TEMPLATES:
            return 0.97
        if (
            _RADAR_RE.match(text)
            or _REG_PROJ_RE.match(text)
            or _REG_REV_RE.match(text)
            or _REG_METRIC_RE.match(text)
            or _REV_REPORT_RE.match(text)
            or _SAVE_TPL_RE.match(text)
        ):
            return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        biz = getattr(context, "business", None)
        mem = context.memory

        if m := _RADAR_RE.match(norm):
            if biz is None:
                return ActionResult(success=False, message="Módulo de negócios/afiliados não inicializado.")
            niche = extract_original_tail(raw, m.group(1) or "") if m.group(1) else ""
            out = biz.run_affiliate_radar(
                niche=niche,
                user_id=request.user_id,
                channel=request.channel.value,
            )
            return ActionResult(success=bool(out.get("success", True)), message=str(out["message"]), data=out)

        if m := _REV_REPORT_RE.match(norm):
            if biz is None:
                return ActionResult(success=False, message="Módulo de negócios não inicializado.")
            period = (m.group(1) or "mensal").strip()
            out = biz.generate_revenue_report(
                period=period,
                user_id=request.user_id,
                channel=request.channel.value,
            )
            return ActionResult(success=bool(out.get("success", True)), message=str(out["message"]), data=out)

        if norm in _LIST_PROJECTS:
            projects = mem.list_projects(limit=20) if hasattr(mem, "list_projects") else []
            if not projects:
                return ActionResult(
                    success=True,
                    message="Nenhum projeto cadastrado. Use 'registrar projeto <nome> | <cliente> | <valor>'.",
                    data={"projects": []},
                )
            lines = [f"Projetos cadastrados ({len(projects)}):"]
            for p in projects:
                lines.append(
                    f"  - {p['name']} [{p['status']}] — Cliente: {p['client'] or '-'} | Receita: R$ {p['revenue_brl']:.2f}"
                )
            return ActionResult(success=True, message="\n".join(lines), data={"projects": projects})

        if norm in _LIST_TEMPLATES:
            if biz is None:
                return ActionResult(success=False, message="Módulo de templates não inicializado.")
            tpls = biz.list_templates(limit=15)
            if not tpls:
                return ActionResult(
                    success=True,
                    message="Nenhum template salvo ainda. Use 'salvar template <categoria> | <título> | <conteúdo>'.",
                    data={"templates": []},
                )
            lines = [f"Templates reutilizáveis ({len(tpls)}):"]
            for t in tpls:
                lines.append(f"  - {t['title']}: {t['summary'][:90]}")
            return ActionResult(success=True, message="\n".join(lines), data={"templates": tpls})

        if _REG_PROJ_RE.match(norm):
            tail = re.sub(r"^(?:registrar|salvar|atualizar|novo)\s+projeto\s+", "", raw, flags=re.IGNORECASE).strip()
            parts = [p.strip() for p in tail.split("|")]
            name = parts[0] if parts else ""
            if not name:
                return ActionResult(
                    success=False,
                    message="Use: registrar projeto <nome> | <cliente> [| <receita_brl>] [| <notas>]",
                )
            client = parts[1] if len(parts) >= 2 else ""
            rev = _parse_float(parts[2]) if len(parts) >= 3 else 0.0
            notes = parts[3] if len(parts) >= 4 else ""
            proj = mem.upsert_project(name=name, client=client, revenue_brl=rev, notes=notes)
            return ActionResult(
                success=True,
                message=f"Projeto salvo: {proj['name']} (Cliente: {proj['client'] or '-'}, Receita: R$ {proj['revenue_brl']:.2f}).",
                data={"project": proj},
            )

        if _REG_REV_RE.match(norm):
            tail = re.sub(
                r"^(?:registrar|lan[çc]ar|anotar)\s+(?:receita|faturamento)\s+", "", raw, flags=re.IGNORECASE
            ).strip()
            parts = [p.strip() for p in tail.split("|")]
            if len(parts) < 2:
                return ActionResult(
                    success=False,
                    message="Use: registrar receita <projeto> | <valor> [| <observação>]",
                )
            proj_name = parts[0]
            val = _parse_float(parts[1])
            notes = parts[2] if len(parts) >= 3 else ""
            met = mem.record_metric(project_name=proj_name, metric_name="receita", value=val, unit="BRL", notes=notes)
            return ActionResult(
                success=True,
                message=f"Receita registrada para '{met['project_name']}': R$ {met['value']:.2f}.",
                data={"metric": met},
            )

        if _REG_METRIC_RE.match(norm):
            tail = re.sub(
                r"^(?:registrar|lan[çc]ar|anotar)\s+m[ée]trica\s+", "", raw, flags=re.IGNORECASE
            ).strip()
            parts = [p.strip() for p in tail.split("|")]
            if len(parts) < 3:
                return ActionResult(
                    success=False,
                    message="Use: registrar metrica <projeto> | <indicador> | <valor> [| <unidade>]",
                )
            met = mem.record_metric(
                project_name=parts[0],
                metric_name=parts[1],
                value=_parse_float(parts[2]),
                unit=parts[3] if len(parts) >= 4 else "UN",
            )
            return ActionResult(
                success=True,
                message=f"Métrica registrada: {met['project_name']} · {met['metric_name']} = {met['value']:.2f} {met['unit']}.",
                data={"metric": met},
            )

        if _SAVE_TPL_RE.match(norm):
            if biz is None:
                return ActionResult(success=False, message="Módulo de templates não inicializado.")
            tail = re.sub(r"^(?:salvar|criar|registrar)\s+template\s+", "", raw, flags=re.IGNORECASE).strip()
            parts = [p.strip() for p in tail.split("|")]
            if len(parts) < 2:
                return ActionResult(
                    success=False,
                    message="Use: salvar template <categoria> | <título> | <conteúdo> (ou <título> | <conteúdo>)",
                )
            if len(parts) == 2:
                cat, title, content = "cliente", parts[0], parts[1]
            else:
                cat, title, content = parts[0], parts[1], " | ".join(parts[2:])
            out = biz.save_reusable_template(title=title, content=content, category=cat)
            return ActionResult(success=True, message=out["message"], data=out)

        return ActionResult(success=False, message="Comando de negócios não identificado.")
