"""Conectores reais de fontes de ofertas/catálogo para o Radar de Afiliados (Mercado Livre BR + Fallback)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote_plus


class AffiliateMarketSources:
    """Coleta ofertas reais de catálogos públicos (Mercado Livre MLB) com fallback estruturado seguro."""

    ML_SEARCH_URL = "https://api.mercadolibre.com/sites/MLB/search?q={q}&limit={limit}"

    def __init__(self, http_client: Any = None, dry_run: bool = False) -> None:
        self._http = http_client
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.business.sources")

    @staticmethod
    def parse_mercadolivre_payload(data: dict[str, Any], niche: str = "") -> list[dict[str, Any]]:
        """Converte payload oficial da API Mercado Livre (MLB) em itens normalizados de afiliados."""
        results = data.get("results")
        if not isinstance(results, list):
            return []
        offers: list[dict[str, Any]] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            price = float(item.get("price") or 0.0)
            if not title or price <= 0:
                continue
            orig_raw = item.get("original_price")
            orig = float(orig_raw) if orig_raw and float(orig_raw) > price else price
            discount_pct = round(((orig - price) / orig) * 100.0, 1) if orig > price else 0.0
            url = str(item.get("permalink") or "").strip()
            # Estimativa realista de comissão Mercado Livre Afiliados (8%–16% conforme categoria/desconto)
            comm_pct = 12.0 if discount_pct >= 15.0 else 10.0
            conv_pct = round(min(7.5, 3.4 + (discount_pct * 0.12)), 1)
            angle = (
                f"Queda de {discount_pct:.0f}% (de R$ {orig:.2f} por R$ {price:.2f}) — ideal para grupo de ofertas"
                if discount_pct >= 10.0
                else f"Produto popular em {niche or 'destaque'} com liquidez alta"
            )
            offers.append(
                {
                    "title": title[:160],
                    "program": "Mercado Livre Afiliados",
                    "source": "mercadolivre_api",
                    "url": url,
                    "price_brl": round(price, 2),
                    "original_price_brl": round(orig, 2),
                    "discount_pct": discount_pct,
                    "commission_pct": comm_pct,
                    "conversion_est_pct": conv_pct,
                    "angle": angle,
                }
            )
        return offers

    def fetch_mercadolivre_offers(self, query: str, limit: int = 6) -> list[dict[str, Any]]:
        if self._dry_run or self._http is None or not query.strip():
            return []
        url = self.ML_SEARCH_URL.format(q=quote_plus(query.strip()), limit=max(1, min(15, int(limit))))
        try:
            resp = self._http.get_json(url)
            if resp.ok and isinstance(resp.data, dict):
                return self.parse_mercadolivre_payload(resp.data, niche=query)
        except Exception as exc:  # noqa: BLE001
            self._logger.debug("Mercado Livre API indisponível para '%s': %s", query, exc)
        return []

    def collect_offers(self, niche: str, limit: int = 6) -> tuple[list[dict[str, Any]], str]:
        """Tenta fontes reais primeiro; cai com transparência para catálogo estruturado se offline/dry-run."""
        live = self.fetch_mercadolivre_offers(niche, limit=limit)
        if live:
            return live, "mercadolivre_api"

        clean = niche.strip().title() or "Tecnologia"
        fallback = [
            {
                "title": f"Kit Produtividade / Setup — {clean}",
                "program": "Amazon Associados / Mercado Livre",
                "source": "structured_fallback",
                "url": "",
                "price_brl": 289.90,
                "original_price_brl": 349.90,
                "discount_pct": 17.1,
                "commission_pct": 11.0,
                "conversion_est_pct": 4.2,
                "angle": "Review rápido + comparativo custo-benefício",
            },
            {
                "title": f"Assinatura Ferramenta SaaS / IA — {clean}",
                "program": "Programa Recorrente B2B/SaaS",
                "source": "structured_fallback",
                "url": "",
                "price_brl": 149.00,
                "original_price_brl": 149.00,
                "discount_pct": 0.0,
                "commission_pct": 30.0,
                "conversion_est_pct": 2.8,
                "angle": "Receita recorrente mensal com tutorial prático",
            },
            {
                "title": f"Acessório Best-Seller com Cupom — {clean}",
                "program": "Shopee / Magalu / Amazon",
                "source": "structured_fallback",
                "url": "",
                "price_brl": 129.90,
                "original_price_brl": 169.90,
                "discount_pct": 23.5,
                "commission_pct": 14.0,
                "conversion_est_pct": 5.5,
                "angle": "Lista de ofertas relâmpago para Telegram/WhatsApp",
            },
        ]
        return fallback, "structured_fallback"
