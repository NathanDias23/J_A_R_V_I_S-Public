"""Sensor financeiro para cotação de moedas (ex.: USD/BRL, EUR/BRL) com fallback de provedor."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from core.models import local_now
from sensors.http_client import ResilientHttpClient


@dataclass(frozen=True)
class CurrencyQuote:
    """Cotação estruturada de um par de moedas."""

    pair: str
    bid: float
    ask: float | None
    pct_change: float | None
    source: str
    observed_at: str


@dataclass(frozen=True)
class MarketAssetQuote:
    """Cotação de índice bursátil ou ativo financeiro (Ibovespa, S&P 500, Nasdaq, ações, cripto)."""

    symbol: str
    label: str
    region: str
    price: float
    change_pct: float | None
    currency: str
    source: str
    observed_at: str
    available: bool = True
    error: str | None = None


class FinanceSensor:
    """Consulta câmbio, índices globais (Ibovespa, S&P 500, Nasdaq) e ativos configuráveis."""

    AWESOME_URL = "https://economia.awesomeapi.com.br/json/last/{pair}"
    FRANKFURTER_URL = "https://api.frankfurter.app/latest"
    YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    STOOQ_URL = "https://stooq.com/q/l/"

    def __init__(self, http_client: ResilientHttpClient) -> None:
        self._http = http_client

    def get_quote(self, pair: str = "USD-BRL") -> tuple[CurrencyQuote | None, str | None]:
        """Obtém cotação de um par no formato 'USD-BRL'."""
        normalized_pair = pair.strip().upper().replace("/", "-")
        if "-" not in normalized_pair:
            normalized_pair = f"{normalized_pair}-BRL"

        # Provedor 1: AwesomeAPI (BR, inclui variação diária)
        resp = self._http.get_json(self.AWESOME_URL.format(pair=normalized_pair))
        if resp.ok and isinstance(resp.data, dict):
            key = normalized_pair.replace("-", "")
            payload = resp.data.get(key)
            if isinstance(payload, dict) and payload.get("bid"):
                try:
                    bid = float(payload["bid"])
                    ask = float(payload["ask"]) if payload.get("ask") else None
                    pct = float(payload["pctChange"]) if payload.get("pctChange") is not None else None
                    observed = str(payload.get("create_date") or local_now().strftime("%Y-%m-%d %H:%M"))
                    return (
                        CurrencyQuote(
                            pair=normalized_pair,
                            bid=bid,
                            ask=ask,
                            pct_change=pct,
                            source="AwesomeAPI",
                            observed_at=observed,
                        ),
                        None,
                    )
                except (ValueError, TypeError):
                    pass

        # Provedor 2 (Fallback): Frankfurter (Banco Central Europeu)
        base, target = normalized_pair.split("-", 1)
        fb_resp = self._http.get_json(self.FRANKFURTER_URL, params={"from": base, "to": target})
        if fb_resp.ok and isinstance(fb_resp.data, dict):
            rates = fb_resp.data.get("rates", {})
            if isinstance(rates, dict) and target in rates:
                try:
                    rate = float(rates[target])
                    return (
                        CurrencyQuote(
                            pair=normalized_pair,
                            bid=rate,
                            ask=None,
                            pct_change=None,
                            source="Frankfurter (ECB)",
                            observed_at=str(fb_resp.data.get("date") or local_now().strftime("%Y-%m-%d")),
                        ),
                        None,
                    )
                except (ValueError, TypeError):
                    pass

        err = resp.error or fb_resp.error or "Provedores de câmbio indisponíveis."
        return None, f"Não foi possível consultar a cotação {normalized_pair}: {err}"

    def get_market_asset(
        self,
        symbol: str,
        label: str = "",
        region: str = "GLOBAL",
    ) -> MarketAssetQuote:
        """Consulta índice bursátil ou ação via Yahoo Finance Chart JSON com fallback Stooq."""
        clean_sym = symbol.strip()
        clean_label = (label or clean_sym).strip()
        ts_now = local_now().strftime("%Y-%m-%d %H:%M")

        if not clean_sym:
            return MarketAssetQuote(
                symbol="",
                label=clean_label,
                region=region,
                price=0.0,
                change_pct=None,
                currency="",
                source="Finance",
                observed_at=ts_now,
                available=False,
                error="Símbolo vazio.",
            )

        # Provedor 1: Yahoo Finance Chart API pública (sem chave)
        yahoo_headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS/2.5",
            "Accept": "application/json",
        }
        y_resp = self._http.get_json(
            self.YAHOO_CHART_URL.format(symbol=quote(clean_sym, safe="")),
            params={"interval": "1d", "range": "5d"},
            headers=yahoo_headers,
        )
        if y_resp.ok and isinstance(y_resp.data, dict):
            chart = y_resp.data.get("chart") or {}
            results = chart.get("result") or []
            if results and isinstance(results[0], dict):
                meta = results[0].get("meta") or {}
                price_raw = meta.get("regularMarketPrice")
                # Prefere previousClose diário (evita distorção de 5 dias do chartPreviousClose!)
                prev_close = meta.get("previousClose") or meta.get("regularMarketPreviousClose")
                if prev_close is None:
                    try:
                        closes = [
                            float(c)
                            for c in (((results[0].get("indicators") or {}).get("quote") or [{}])[0].get("close") or [])
                            if c is not None
                        ]
                        if len(closes) >= 2:
                            prev_close = closes[-2]
                    except (TypeError, ValueError, IndexError):
                        prev_close = None
                if prev_close is None:
                    prev_close = meta.get("chartPreviousClose")
                if price_raw is not None:
                    try:
                        price = float(price_raw)
                        pct: float | None = None
                        if prev_close is not None and float(prev_close) != 0:
                            pct = round(((price - float(prev_close)) / float(prev_close)) * 100.0, 2)
                        elif meta.get("regularMarketChangePercent") is not None:
                            pct = round(float(meta["regularMarketChangePercent"]), 2)
                        currency = str(meta.get("currency") or ("BRL" if clean_sym.endswith(".SA") or clean_sym == "^BVSP" else "USD"))
                        return MarketAssetQuote(
                            symbol=clean_sym,
                            label=clean_label,
                            region=region,
                            price=round(price, 2),
                            change_pct=pct,
                            currency=currency,
                            source="Yahoo Finance",
                            observed_at=ts_now,
                            available=True,
                        )
                    except (TypeError, ValueError):
                        pass

        # Provedor 2 (Fallback): Stooq CSV
        stooq_sym = self._to_stooq_symbol(clean_sym)
        s_resp = self._http.get_text(
            self.STOOQ_URL,
            params={"s": stooq_sym, "f": "sd2t2ohlcv", "h": "", "e": "csv"},
        )
        if s_resp.ok and s_resp.text:
            lines = [ln.strip() for ln in s_resp.text.splitlines() if ln.strip()]
            if len(lines) >= 2:
                cols = [c.strip() for c in lines[1].split(",")]
                # Symbol,Date,Time,Open,High,Low,Close,Volume
                if len(cols) >= 7 and cols[6] not in {"", "N/D"}:
                    try:
                        open_px = float(cols[3]) if cols[3] not in {"", "N/D"} else None
                        close_px = float(cols[6])
                        pct = round(((close_px - open_px) / open_px) * 100.0, 2) if open_px else None
                        currency = "BRL" if clean_sym.endswith(".SA") or clean_sym == "^BVSP" else "USD"
                        return MarketAssetQuote(
                            symbol=clean_sym,
                            label=clean_label,
                            region=region,
                            price=round(close_px, 2),
                            change_pct=pct,
                            currency=currency,
                            source="Stooq",
                            observed_at=f"{cols[1]} {cols[2]}".strip() or ts_now,
                            available=True,
                        )
                    except ValueError:
                        pass

        return MarketAssetQuote(
            symbol=clean_sym,
            label=clean_label,
            region=region,
            price=0.0,
            change_pct=None,
            currency="",
            source="Mercado",
            observed_at=ts_now,
            available=False,
            error=y_resp.error or s_resp.error or "Cotação indisponível no momento.",
        )

    @staticmethod
    def _to_stooq_symbol(yahoo_symbol: str) -> str:
        mapping = {
            "^BVSP": "^bvp",
            "^GSPC": "^spx",
            "^IXIC": "^ndq",
            "^DJI": "^dji",
        }
        up = yahoo_symbol.upper()
        if up in mapping:
            return mapping[up]
        if up.endswith(".SA"):
            return up.replace(".SA", ".BR").lower()
        if "-" not in up and "." not in up:
            return f"{up.lower()}.us"
        return up.lower()

    def get_market_overview(
        self,
        currency_pairs: tuple[str, ...] = ("USD-BRL", "EUR-BRL", "BTC-BRL"),
        indices: tuple[dict[str, str], ...] = (),
        watchlist: tuple[dict[str, str], ...] = (),
    ) -> dict[str, Any]:
        """Coleta moedas, índices e ativos configuráveis em paralelo com tolerância a falhas."""
        currencies_out: list[dict[str, Any]] = []
        indices_out: list[dict[str, Any]] = []
        watchlist_out: list[dict[str, Any]] = []

        with ThreadPoolExecutor(max_workers=6) as pool:
            curr_futs = [(pair, pool.submit(self.get_quote, pair)) for pair in currency_pairs]
            idx_futs = [
                (
                    item,
                    pool.submit(
                        self.get_market_asset,
                        item["symbol"],
                        item.get("label", item["symbol"]),
                        item.get("region", "GLOBAL"),
                    ),
                )
                for item in indices
            ]
            wl_futs = [
                (
                    item,
                    pool.submit(
                        self.get_market_asset,
                        item["symbol"],
                        item.get("label", item["symbol"]),
                        item.get("region", "CUSTOM"),
                    ),
                )
                for item in watchlist
            ]

            for pair, fut in curr_futs:
                try:
                    q, err = fut.result(timeout=12)
                    if q is not None:
                        currencies_out.append(
                            {
                                "pair": q.pair,
                                "bid": round(q.bid, 4 if q.bid < 100 else 2),
                                "pct_change": q.pct_change,
                                "source": q.source,
                                "observed_at": q.observed_at,
                                "available": True,
                            }
                        )
                    else:
                        currencies_out.append({"pair": pair, "available": False, "error": err})
                except Exception as exc:  # noqa: BLE001
                    currencies_out.append({"pair": pair, "available": False, "error": str(exc)})

            for _item, fut in idx_futs:
                try:
                    asset = fut.result(timeout=12)
                    indices_out.append(asset.__dict__)
                except Exception as exc:  # noqa: BLE001
                    indices_out.append({"symbol": _item.get("symbol", ""), "label": _item.get("label", ""), "available": False, "error": str(exc)})

            for _item, fut in wl_futs:
                try:
                    asset = fut.result(timeout=12)
                    watchlist_out.append(asset.__dict__)
                except Exception as exc:  # noqa: BLE001
                    watchlist_out.append({"symbol": _item.get("symbol", ""), "label": _item.get("label", ""), "available": False, "error": str(exc)})

        return {
            "currencies": currencies_out,
            "indices": indices_out,
            "watchlist": watchlist_out,
            "observed_at": local_now().isoformat(timespec="seconds"),
        }
