"""Hub de Parceria de Crescimento: Radar de Afiliados, Relatórios de Receita, Templates e Envios Auditados."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from core.models import ActionResult, PendingConfirmation, local_now
from integrations.business.sources import AffiliateMarketSources


class BusinessGrowthHub:
    """Coordena pipelines de afiliados, métricas de receita, templates e envios externos com auditoria."""

    def __init__(
        self,
        memory: Any,
        knowledge_base: Any,
        web_research: Any = None,
        pc_controller: Any = None,
        audit_logger: Any = None,
        office: Any = None,
        polyglot: Any = None,
        http_client: Any = None,
        default_currency: str = "BRL",
        affiliate_niches: tuple[str, ...] = ("tecnologia", "produtividade", "ia"),
        auto_open_artifacts: bool = True,
        dry_run: bool = False,
    ) -> None:
        self._memory = memory
        self._kb = knowledge_base
        self._web = web_research
        self._pc = pc_controller
        self._audit = audit_logger
        self._office = office
        self._polyglot = polyglot
        self._sources = AffiliateMarketSources(http_client=http_client, dry_run=dry_run)
        self._currency = default_currency
        self._niches = affiliate_niches
        self._auto_open = bool(auto_open_artifacts)
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.business")

    def _score_offers(self, offers: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
        """Pontua ofertas de afiliados usando módulo poliglota TypeScript (se disponível) ou motor Python."""
        if self._polyglot is not None and hasattr(self._polyglot, "run_module_json"):
            ok, data, _err = self._polyglot.run_module_json(
                "affiliate_score_calc.ts",
                {"offers": offers},
                timeout_seconds=10,
            )
            if ok and isinstance(data, dict) and isinstance(data.get("ranked"), list):
                return data["ranked"], "typescript"

        ranked: list[dict[str, Any]] = []
        for o in offers:
            price = float(o.get("price_brl", 199.0))
            comm = float(o.get("commission_pct", 10.0))
            conv = float(o.get("conversion_est_pct", 3.2))
            epc = round((price * (comm / 100.0)) * (conv / 100.0), 2)
            score = round(min(100.0, epc * 12.0 + comm * 1.4 + conv * 4.0), 1)
            ranked.append({**o, "epc_brl": epc, "score": score})
        ranked.sort(key=lambda x: x["score"], reverse=True)
        return ranked, "python"

    def run_affiliate_radar(
        self,
        niche: str = "",
        auto_open: bool | None = None,
        user_id: str = "local_user",
        channel: str = "business",
    ) -> dict[str, Any]:
        """Executa pipeline de Radar de Ofertas/Afiliados, salva relatório no Segundo Cérebro e aciona entrega."""
        clean_niche = (niche.strip() or (self._niches[0] if self._niches else "tecnologia"))
        if self._office is not None:
            self._office.update_desk(
                "afiliados",
                state="running",
                progress=35,
                goal=f"Radar de ofertas: {clean_niche}",
                detail=f"Coletando tendências e oportunidades de '{clean_niche}'...",
            )

        live_summary = ""
        live_url = ""
        if self._web is not None and not self._dry_run:
            try:
                res = self._web.research_topic(f"melhores produtos e ofertas {clean_niche}")
                if res.success:
                    live_summary = res.summary
                    live_url = res.source_url
            except Exception as exc:  # noqa: BLE001
                self._logger.debug("Pesquisa web de afiliados indisponível (%s); usando matriz estruturada.", exc)

        # Coleta ofertas reais via Mercado Livre API (com fallback transparente se offline/dry-run)
        raw_offers, feed_source = self._sources.collect_offers(clean_niche, limit=6)
        ranked, scorer_engine = self._score_offers(raw_offers)

        # Compara contra histórico persistido no SQLite para detectar quedas reais de preço
        price_drops: list[dict[str, Any]] = []
        for item in ranked:
            prev_price = (
                self._memory.get_previous_offer_price(item.get("title", ""), item.get("url", ""))
                if hasattr(self._memory, "get_previous_offer_price")
                else None
            )
            cur_price = float(item.get("price_brl", 0.0))
            drop_pct = 0.0
            if prev_price and prev_price > cur_price > 0:
                drop_pct = round(((prev_price - cur_price) / prev_price) * 100.0, 1)
            item["previous_price_brl"] = prev_price
            item["price_drop_pct"] = drop_pct
            if drop_pct >= 5.0:
                price_drops.append(item)
            if hasattr(self._memory, "record_affiliate_offer"):
                self._memory.record_affiliate_offer(
                    niche=clean_niche,
                    title=str(item.get("title", "")),
                    price_brl=cur_price,
                    source=str(item.get("source") or feed_source),
                    url=str(item.get("url") or ""),
                    original_price_brl=float(item.get("original_price_brl") or cur_price),
                    discount_pct=float(item.get("discount_pct") or 0.0),
                    commission_pct=float(item.get("commission_pct") or 0.0),
                    score=float(item.get("score") or 0.0),
                )

        ts = local_now().strftime("%Y-%m-%d %H:%M")
        md_lines = [
            f"# Radar de Ofertas & Afiliados — {clean_niche.title()}",
            "",
            f"- **Gerado em:** {ts}",
            f"- **Fonte de Catálogo:** `{feed_source}`",
            f"- **Motor de Score:** `{scorer_engine}`",
            f"- **Alertas de Queda de Preço Detectados:** {len(price_drops)}",
            "- **Política de Envio:** Somente rascunho/relatório; qualquer disparo externo exige confirmação explícita.",
            "",
        ]
        if price_drops:
            md_lines.append("## Alertas de Queda Real de Preço (vs Histórico)")
            md_lines.append("")
            for d in price_drops:
                md_lines.append(
                    f"- **{d['title']}**: caiu **{d['price_drop_pct']:.1f}%** "
                    f"(de R$ {d['previous_price_brl']:.2f} → **R$ {d['price_brl']:.2f}**)"
                )
            md_lines.append("")
        if live_summary:
            md_lines.extend(["## Contexto Web Atual", "", live_summary, (f"Fonte: {live_url}" if live_url else ""), ""])

        md_lines.append("## Oportunidades Ranqueadas (ROI / EPC estimado)")
        md_lines.append("")
        md_lines.append("| # | Oferta | Programa | Ticket (R$) | Desc. | Comissão | EPC Est. | Score |")
        md_lines.append("|---|---|---|---:|---:|---:|---:|---:|")
        for idx, item in enumerate(ranked, start=1):
            md_lines.append(
                f"| {idx} | {item['title']} | {item['program']} | {item['price_brl']:.2f} | "
                f"{float(item.get('discount_pct', 0.0)):.0f}% | {item['commission_pct']:.0f}% | "
                f"R$ {item['epc_brl']:.2f} | **{item['score']}** |"
            )

        md_lines.extend(
            [
                "",
                "## Rascunho de Copy Pronta para Canal (Requer Aprovação antes de Enviar)",
                "",
                f"> Destaque de hoje em **{clean_niche.title()}**: *{ranked[0]['title']}* — "
                f"ângulo recomendado: {ranked[0]['angle']}. "
                f"Potencial estimado: comissão {ranked[0]['commission_pct']:.0f}% (score {ranked[0]['score']}/100).",
            ]
        )
        body = "\n".join(md_lines)
        summary_txt = f"Top oferta ({scorer_engine}): {ranked[0]['title']} — score {ranked[0]['score']}/100, EPC R$ {ranked[0]['epc_brl']:.2f}."

        entry, _ = self._kb.save_entry(
            topic="afiliados",
            title=f"Radar de Afiliados — {clean_niche.title()}",
            summary=summary_txt,
            content=body,
            source="jarvis_growth",
            source_url=live_url,
            tags=("afiliados", "ofertas", clean_niche.lower().replace(" ", "_")),
        )

        if self._audit is not None:
            self._audit.record(
                action="affiliate_radar_run",
                target=clean_niche,
                status="success",
                details=f"scorer={scorer_engine} file={entry.markdown_path}",
                user_id=user_id,
                channel=channel,
            )

        delivery_dict: dict[str, Any] | None = None
        should_open = self._auto_open if auto_open is None else bool(auto_open)
        if self._office is not None:
            rec = self._office.deliver_artifact(
                agent_name="afiliados",
                title=f"Radar de Afiliados — {clean_niche.title()}",
                file_path=entry.markdown_path,
                auto_open=should_open,
                pc_controller=self._pc,
                user_id=user_id,
                channel=channel,
            )
            delivery_dict = rec.to_dict(include_preview=True)

        open_msg = ""
        if delivery_dict:
            open_msg = (
                f"\nArquivo aberto automaticamente: {delivery_dict['file_path']}"
                if delivery_dict["opened"]
                else f"\nRelatório salvo em: {delivery_dict['file_path']} ({delivery_dict['fallback_reason'] or delivery_dict['open_mode']})"
            )

        return {
            "success": True,
            "niche": clean_niche,
            "feed_source": feed_source,
            "scorer_engine": scorer_engine,
            "price_drops": price_drops,
            "ranked_offers": ranked,
            "file_path": entry.markdown_path,
            "delivery": delivery_dict,
            "ui_action": {"action": "open_artifact", "delivery": delivery_dict} if delivery_dict else None,
            "message": (
                f"Radar de Ofertas concluído para '{clean_niche}' (fonte: {feed_source}, score: {scorer_engine}).\n"
                f"- #1: {ranked[0]['title']} — Score {ranked[0]['score']}/100 (EPC est. R$ {ranked[0]['epc_brl']:.2f})"
                + (f"\n- Quedas reais de preço detectadas: {len(price_drops)}" if price_drops else "")
                + open_msg
            ),
        }

    def generate_revenue_report(
        self,
        period: str = "mensal",
        auto_open: bool | None = None,
        user_id: str = "local_user",
        channel: str = "business",
    ) -> dict[str, Any]:
        """Gera relatório consolidado de projetos, clientes e receita/performance."""
        if self._office is not None:
            self._office.update_desk(
                "operacoes",
                state="running",
                progress=45,
                goal=f"Relatório de receita ({period})",
                detail="Consolidando projetos e métricas financeiras...",
            )

        projects = self._memory.list_projects(limit=50)
        metrics = self._memory.list_metrics(limit=50)
        rev = self._memory.summarize_revenue(period=None if period == "geral" else period)
        ts = local_now().strftime("%Y-%m-%d %H:%M")

        lines = [
            f"# Relatório Executivo de Receita & Performance ({period.title()})",
            "",
            f"- **Gerado em:** {ts}",
            f"- **Projetos monitorados:** {rev['projects_count']}",
            f"- **Receita em projetos:** R$ {rev['projects_revenue_brl']:.2f}",
            f"- **Receita em métricas ({period}):** R$ {rev['metrics_revenue_brl']:.2f}",
            f"- **Receita consolidada estimada:** **R$ {rev['combined_revenue_brl']:.2f}**",
            "",
            "## Projetos & Clientes",
            "",
        ]
        if projects:
            lines.append("| Projeto | Cliente | Status | Receita (R$) | Atualizado |")
            lines.append("|---|---|---|---:|---|")
            for p in projects:
                lines.append(
                    f"| {p['name']} | {p['client'] or '-'} | {p['status']} | {p['revenue_brl']:.2f} | {p['updated_at'][:10]} |"
                )
        else:
            lines.append("_Nenhum projeto cadastrado ainda. Use `registrar projeto <nome> | <cliente> | <valor>`._")

        lines.extend(["", "## Métricas Recentes", ""])
        if metrics:
            for m in metrics[:15]:
                lines.append(
                    f"- [{m['created_at'][:10]}] **{m['project_name']}** · `{m['metric_name']}` = {m['value']:.2f} {m['unit']} ({m['period']})"
                    + (f" — {m['notes']}" if m["notes"] else "")
                )
        else:
            lines.append("_Nenhuma métrica registrada ainda. Use `registrar receita <projeto> | <valor>`._")

        body = "\n".join(lines)
        summary_txt = (
            f"Receita consolidada ({period}): R$ {rev['combined_revenue_brl']:.2f} em {rev['projects_count']} projeto(s)."
        )
        entry, _ = self._kb.save_entry(
            topic="negocios_receita",
            title=f"Relatório de Receita — {period.title()}",
            summary=summary_txt,
            content=body,
            source="jarvis_growth",
            tags=("negocios", "receita", period.lower()),
        )

        delivery_dict: dict[str, Any] | None = None
        should_open = self._auto_open if auto_open is None else bool(auto_open)
        if self._office is not None:
            rec = self._office.deliver_artifact(
                agent_name="operacoes",
                title=f"Relatório de Receita ({period.title()})",
                file_path=entry.markdown_path,
                auto_open=should_open,
                pc_controller=self._pc,
                user_id=user_id,
                channel=channel,
            )
            delivery_dict = rec.to_dict(include_preview=True)

        if self._audit is not None:
            self._audit.record(
                action="revenue_report_generated",
                target=period,
                status="success",
                details=f"combined_brl={rev['combined_revenue_brl']} file={entry.markdown_path}",
                user_id=user_id,
                channel=channel,
            )

        open_note = ""
        if delivery_dict:
            open_note = (
                f"\nAberto automaticamente: {delivery_dict['file_path']}"
                if delivery_dict["opened"]
                else f"\nSalvo em: {delivery_dict['file_path']} ({delivery_dict['fallback_reason'] or delivery_dict['open_mode']})"
            )

        return {
            "success": True,
            "summary": rev,
            "file_path": entry.markdown_path,
            "delivery": delivery_dict,
            "ui_action": {"action": "open_artifact", "delivery": delivery_dict} if delivery_dict else None,
            "message": summary_txt + open_note,
        }

    def save_reusable_template(
        self,
        title: str,
        content: str,
        category: str = "cliente",
        auto_open: bool = False,
    ) -> dict[str, Any]:
        """Salva template reutilizável (proposta, onboarding, campanha, contrato) no Segundo Cérebro / HD externo."""
        clean_cat = (category.strip().lower() or "cliente")[:30]
        clean_title = title.strip() or f"Template {clean_cat}"
        entry, status = self._kb.save_entry(
            topic="templates",
            title=f"[{clean_cat.upper()}] {clean_title}",
            summary=content.strip()[:220].replace("\n", " "),
            content=content.strip(),
            source="jarvis_growth",
            tags=("template", clean_cat),
        )
        delivery_dict: dict[str, Any] | None = None
        if self._office is not None:
            rec = self._office.deliver_artifact(
                agent_name="operacoes",
                title=f"Template: {clean_title}",
                file_path=entry.markdown_path,
                auto_open=auto_open,
                pc_controller=self._pc,
            )
            delivery_dict = rec.to_dict(include_preview=True)
        return {
            "success": True,
            "entry_id": entry.id,
            "file_path": entry.markdown_path,
            "using_external_drive": status.using_external_drive,
            "delivery": delivery_dict,
            "message": f"Template reutilizável '{clean_title}' salvo em {entry.markdown_path}.",
        }

    def list_templates(self, limit: int = 15) -> list[dict[str, Any]]:
        entries = self._kb.list_by_topic("templates", limit=limit) if hasattr(self._kb, "list_by_topic") else []
        if not entries:
            entries = self._kb.search("template", limit=limit)
        return [
            {
                "id": e.id,
                "title": e.title,
                "summary": e.summary[:160],
                "file_path": e.markdown_path,
                "created_at": e.created_at,
            }
            for e in entries
        ]

    def prepare_external_dispatch(
        self,
        channel: str,
        target: str,
        message: str,
        subject: str = "",
        email_connector: Any = None,
        whatsapp_connector: Any = None,
        user_id: str = "local_user",
        source_channel: str = "terminal",
    ) -> ActionResult:
        """Prepara envio externo auditado (WhatsApp/E-mail) exigindo sempre confirmação explícita."""
        ch = channel.strip().lower()
        clean_target = target.strip()
        clean_msg = message.strip()
        if not clean_target or not clean_msg:
            return ActionResult(success=False, message="Informe destinatário e mensagem para preparar o envio.")

        def _execute_send() -> ActionResult:
            if ch == "whatsapp":
                if whatsapp_connector is None:
                    return ActionResult(success=False, message="Conector WhatsApp não inicializado.")
                ok, out = whatsapp_connector.send_message(clean_target, clean_msg)
            elif ch in {"email", "e-mail"}:
                if email_connector is None:
                    return ActionResult(success=False, message="Conector de E-mail não inicializado.")
                ok, out = email_connector.send_email(clean_target, subject or "Mensagem J.A.R.V.I.S.", clean_msg)
            else:
                return ActionResult(success=False, message=f"Canal externo '{channel}' não suportado.")

            if self._audit is not None:
                self._audit.record(
                    action="business_external_dispatch",
                    target=f"{ch}:{clean_target}",
                    status="success" if ok else "failed",
                    details=out[:220],
                    user_id=user_id,
                    channel=source_channel,
                )
            return ActionResult(success=ok, message=out, audit_logged=True)

        pending = PendingConfirmation(
            action_id=uuid.uuid4().hex[:8],
            action_type=f"send_{ch}",
            target=clean_target,
            summary=f"Enviar via {ch.upper()} para {clean_target}: '{clean_msg[:90]}'",
            execute_callback=_execute_send,
        )
        if self._audit is not None:
            self._audit.record(
                action="business_external_dispatch",
                target=f"{ch}:{clean_target}",
                status="pending_confirmation",
                details=f"Aguardando aprovação explícita ({len(clean_msg)} chars).",
                user_id=user_id,
                channel=source_channel,
            )
        return ActionResult(
            success=True,
            message=(
                f"Confirmação obrigatória antes do envio real via {ch.upper()} para '{clean_target}':\n"
                f"\"{clean_msg[:220]}\"\nResponda 'sim' para autorizar ou 'não' para cancelar."
            ),
            requires_confirmation=True,
            pending_confirmation=pending,
            data={"ui_action": {"action": "open_island", "card": "confirmation"}},
            audit_logged=True,
        )

    def summary(self) -> dict[str, Any]:
        rev = self._memory.summarize_revenue()
        projects = self._memory.list_projects(limit=6)
        templates = self.list_templates(limit=6)
        return {
            "currency": self._currency,
            "niches": list(self._niches),
            "revenue": rev,
            "projects": projects,
            "templates_count": len(templates),
        }
