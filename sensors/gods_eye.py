"""Módulo 'Olho de Deus' (God's Eye): inteligência situacional global e regional em camadas.

Camadas modulares configuráveis:
1. weather_events: Clima detalhado local/regional (Open-Meteo), terremotos (USGS) e
   eventos naturais como queimadas, tempestades e vulcões (NASA EONET).
2. market: Câmbio (USD/BRL, EUR/BRL, BTC/BRL), índices globais (Ibovespa, S&P 500, Nasdaq)
   e watchlist configurável de ativos.
3. news_intel: Manchetes regionais/globais via RSS com suporte a salvamento no Segundo Cérebro.
4. space_infra: Posição em tempo real da ISS, índice geomagnético (NOAA SWPC) e saúde
   de conectores/serviços (LLM, HD externo, Spotify, Google Workspace, Telegram).
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from core.config import GodsEyeConfig
from core.models import local_now
from sensors.finance import FinanceSensor
from sensors.http_client import ResilientHttpClient
from sensors.weather import WeatherSensor
from sensors.web_research import WebResearchSensor

ALL_GODS_EYE_LAYERS: tuple[str, ...] = (
    "weather_events",
    "market",
    "news_intel",
    "space_infra",
    "dallas_focus",
)

DALLAS_COORDS = (32.7767, -96.7970)

_DALLAS_COST_OF_LIVING_REF: dict[str, Any] = {
    "metro": "Dallas–Fort Worth (DFW), Texas",
    "state_income_tax": "0% (Texas não cobra imposto de renda estadual)",
    "rent_1br_center_usd": 1750,
    "rent_1br_suburb_usd": 1350,
    "groceries_single_usd": 420,
    "transport_monthly_usd": 180,
    "utilities_internet_usd": 210,
    "estimated_monthly_single_usd": 2560,
    "tech_salary_junior_mid_usd": "85.000 – 125.000 / ano",
    "tech_salary_senior_auto_usd": "135.000 – 185.000 / ano",
    "highlights": [
        "Polo crescente de TI, IA, Cloud, Defesa, FinTech e Automação (Plano, Irving, Richardson, Frisco, Dallas).",
        "0% de imposto de renda estadual no Texas.",
        "Custo de moradia ~35% menor que Califórnia (SF/SJ) e Nova York.",
    ],
}

_US_OFFICIAL_IMMIGRATION_PORTALS: tuple[dict[str, str], ...] = (
    {
        "title": "USCIS — Alertas Oficiais & Vistos de Trabalho (H-1B, EB-2 NIW, L-1, O-1)",
        "category": "Vistos & Imigração EUA",
        "urgency": "ALTA",
        "url": "https://www.uscis.gov/newsroom/all-news",
        "source": "USCIS.gov (Oficial)",
    },
    {
        "title": "U.S. Department of State — Visa Bulletin (Datas de Prioridade Green Card)",
        "category": "Visa Bulletin",
        "urgency": "ALTA",
        "url": "https://travel.state.gov/content/travel/en/legal/visa-law0/visa-bulletin.html",
        "source": "Travel.State.Gov (Oficial)",
    },
    {
        "title": "Embaixada & Consulados dos EUA no Brasil — Agendamento de Vistos & Passaporte",
        "category": "Consulado EUA Brasil",
        "urgency": "MEDIA",
        "url": "https://br.usembassy.gov/pt/visas-pt/",
        "source": "US Embassy Brazil (Oficial)",
    },
    {
        "title": "U.S. Visa Wait Times — Tempo Oficial de Espera por Consulado",
        "category": "Tempo de Entrevista",
        "urgency": "MEDIA",
        "url": "https://travel.state.gov/content/travel/en/us-visas/visa-information-resources/wait-times.html",
        "source": "Travel.State.Gov (Oficial)",
    },
)

_DALLAS_TECH_JOB_PORTALS: tuple[dict[str, str], ...] = (
    {
        "title": "Vagas de Software, Python, IA & Automação — Dallas/DFW (BuiltIn)",
        "role_focus": "Engenharia & Automação",
        "url": "https://www.builtindallas.com/jobs/dev-engineering",
        "source": "BuiltIn Dallas",
    },
    {
        "title": "Vagas Tech & RPA em Dallas, TX (LinkedIn Jobs)",
        "role_focus": "TI / Python / Cloud / RPA",
        "url": "https://www.linkedin.com/jobs/search/?keywords=Software%20Automation%20Engineer&location=Dallas%2C%20Texas",
        "source": "LinkedIn Jobs",
    },
    {
        "title": "Vagas Tecnologia & Cibersegurança em Dallas, TX (Dice)",
        "role_focus": "TI & CyberSec",
        "url": "https://www.dice.com/jobs?q=Python+Automation&location=Dallas,+TX",
        "source": "Dice Tech",
    },
)

_EONET_CATEGORY_PT: dict[str, tuple[str, str]] = {
    "wildfires": ("Queimada / Incêndio", "wildfire"),
    "severeStorms": ("Tempestade Severa", "storm"),
    "volcanoes": ("Atividade Vulcânica", "volcano"),
    "floods": ("Inundação", "flood"),
    "seaLakeIce": ("Gelo / Iceberg", "ice"),
    "earthquakes": ("Terremoto", "earthquake"),
    "drought": ("Seca Severa", "drought"),
    "landslides": ("Deslizamento", "landslide"),
    "tempExtremes": ("Temperatura Extrema", "temp"),
}


def _extract_first_lon_lat(coords: Any) -> tuple[float, float] | None:
    """Extrai recursivamente o primeiro par [lon, lat] de GeoJSON Point/LineString/Polygon/MultiPolygon."""
    if not isinstance(coords, list) or not coords:
        return None
    if len(coords) >= 2 and isinstance(coords[0], (int, float)) and isinstance(coords[1], (int, float)):
        return float(coords[0]), float(coords[1])
    for item in coords:
        found = _extract_first_lon_lat(item)
        if found is not None:
            return found
    return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula a distância aproximada em km entre duas coordenadas geográficas."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return round(2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a))), 1)


class GodsEyeSensor:
    """Agregador situacional multi-camada com cache por camada e tolerância total a falhas."""

    USGS_QUAKES_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"
    NASA_EONET_URL = "https://eonet.gsfc.nasa.gov/api/v3/events"
    ISS_API_URL = "https://api.wheretheiss.at/v1/satellites/25544"
    ISS_FALLBACK_URL = "http://api.open-notify.org/iss-now.json"
    NOAA_KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"

    def __init__(
        self,
        config: GodsEyeConfig,
        http_client: ResilientHttpClient,
        weather_sensor: WeatherSensor,
        finance_sensor: FinanceSensor,
        web_research_sensor: WebResearchSensor,
        currency_pairs: tuple[str, ...] = ("USD-BRL", "EUR-BRL", "BTC-BRL"),
        memory: Any = None,
    ) -> None:
        self._config = config
        self._http = http_client
        self._weather = weather_sensor
        self._finance = finance_sensor
        self._web = web_research_sensor
        self._currency_pairs = currency_pairs
        self._memory = memory
        self._logger = logging.getLogger("jarvis.sensors.gods_eye")
        self._cache_lock = threading.Lock()
        self._layer_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    @property
    def config(self) -> GodsEyeConfig:
        return self._config

    def get_active_watchlist(self) -> tuple[dict[str, str], ...]:
        """Retorna watchlist configurada no config.json mesclada com ativos salvos na memória."""
        base = list(self._config.watchlist)
        if self._memory is not None:
            try:
                raw_custom = self._memory.get_preference("gods_eye_watchlist")
                if raw_custom:
                    parsed = json.loads(raw_custom)
                    if isinstance(parsed, list):
                        seen = {item["symbol"].upper() for item in base}
                        for entry in parsed:
                            if isinstance(entry, dict) and entry.get("symbol"):
                                sym = str(entry["symbol"]).strip().upper()
                                if sym and sym not in seen:
                                    seen.add(sym)
                                    base.append(
                                        {
                                            "symbol": sym,
                                            "label": str(entry.get("label") or sym).strip(),
                                            "region": str(entry.get("region") or "CUSTOM").upper(),
                                        }
                                    )
            except Exception:  # noqa: BLE001
                pass
        return tuple(base)

    def add_watchlist_symbol(self, symbol: str, label: str = "") -> tuple[bool, str]:
        """Adiciona um ativo (ex.: BBAS3.SA, MSFT, BTC-USD) à watchlist persistente."""
        clean_sym = symbol.strip().upper()
        if not clean_sym:
            return False, "Informe o ticker do ativo (ex.: PETR4.SA, AAPL, BTC-USD)."
        if self._memory is None:
            return False, "Memória não conectada para persistir watchlist."

        current: list[dict[str, str]] = []
        try:
            raw_custom = self._memory.get_preference("gods_eye_watchlist")
            if raw_custom:
                parsed = json.loads(raw_custom)
                if isinstance(parsed, list):
                    current = [x for x in parsed if isinstance(x, dict) and x.get("symbol")]
        except Exception:  # noqa: BLE001
            current = []

        existing_all = {item["symbol"].upper() for item in self.get_active_watchlist()}
        if clean_sym in existing_all:
            return True, f"O ativo '{clean_sym}' já está na watchlist do Olho de Deus."

        clean_label = (label or clean_sym).strip()
        region = "BR" if clean_sym.endswith(".SA") or clean_sym == "^BVSP" else "GLOBAL"
        current.append({"symbol": clean_sym, "label": clean_label, "region": region})
        self._memory.set_preference("gods_eye_watchlist", json.dumps(current, ensure_ascii=False))
        self.invalidate_cache("market")
        return True, f"Ativo '{clean_sym}' ({clean_label}) adicionado à watchlist do Olho de Deus."

    def invalidate_cache(self, layer: str | None = None) -> None:
        with self._cache_lock:
            if layer is None:
                self._layer_cache.clear()
                return
            key = layer.strip().lower()
            if key == "space_infra":
                self._layer_cache.pop("space_telemetry", None)
                self._layer_cache.pop("space_infra", None)
            elif key == "weather_events":
                for k in [k for k in self._layer_cache if k == "weather_events" or k.startswith("weather_events:")]:
                    self._layer_cache.pop(k, None)
            else:
                self._layer_cache.pop(key, None)

    def _get_cached_or_compute(
        self,
        cache_key: str,
        ttl_seconds: float,
        force_refresh: bool,
        fn,
    ) -> dict[str, Any]:
        now = time.monotonic()
        if not force_refresh:
            with self._cache_lock:
                entry = self._layer_cache.get(cache_key)
                if entry is not None and (now - entry[0]) < ttl_seconds:
                    return entry[1]
        data = fn()
        with self._cache_lock:
            self._layer_cache[cache_key] = (now, data)
        return data

    # ------------------------------------------------------------------
    # Camada 1: Clima Regional + Eventos Naturais (USGS + NASA EONET)
    # ------------------------------------------------------------------
    def collect_weather_events(
        self,
        force_refresh: bool = False,
        city_override: str | None = None,
    ) -> dict[str, Any]:
        cache_key = f"weather_events:{(city_override or self._config.focus_city).lower()}"
        return self._get_cached_or_compute(
            cache_key=cache_key,
            ttl_seconds=max(60, self._config.cache_ttl_seconds),
            force_refresh=force_refresh,
            fn=lambda: self._fetch_weather_events_live(city_override=city_override),
        )

    def _fetch_weather_events_live(self, city_override: str | None = None) -> dict[str, Any]:
        focus_city = (city_override or self._config.focus_city).strip()
        focus_lat = self._config.focus_lat
        focus_lon = self._config.focus_lon
        focus_region = self._config.focus_region
        focus_country = self._config.focus_country

        is_override = bool(city_override and city_override.strip().lower() != self._config.focus_city.lower())

        def _fetch_local_weather() -> tuple[dict[str, Any] | None, str | None]:
            if is_override:
                rep, err = self._weather.get_weather(city=focus_city)
            else:
                rep, err = self._weather.get_weather_by_coords(
                    lat=focus_lat,
                    lon=focus_lon,
                    city=focus_city,
                    region=focus_region,
                    country=focus_country,
                )
            if err or rep is None:
                return None, err
            return rep.__dict__, None

        if is_override:
            # Resolve geocoding da cidade alvo PRIMEIRO para calcular distâncias reais de USGS/EONET
            weather_data, weather_err = _fetch_local_weather()
            if weather_data and weather_data.get("lat") is not None and weather_data.get("lon") is not None:
                focus_lat = float(weather_data["lat"])
                focus_lon = float(weather_data["lon"])
            if weather_data:
                focus_city = str(weather_data.get("city") or focus_city)
                focus_region = str(weather_data.get("region") or "")
                focus_country = str(weather_data.get("country") or "")
            with ThreadPoolExecutor(max_workers=2) as pool:
                q_fut = pool.submit(self._fetch_usgs_earthquakes, focus_lat, focus_lon)
                e_fut = pool.submit(self._fetch_nasa_eonet_events, focus_lat, focus_lon)
                quakes, quakes_err = q_fut.result()
                natural_events, eonet_err = e_fut.result()
        else:
            with ThreadPoolExecutor(max_workers=3) as pool:
                w_fut = pool.submit(_fetch_local_weather)
                q_fut = pool.submit(self._fetch_usgs_earthquakes, focus_lat, focus_lon)
                e_fut = pool.submit(self._fetch_nasa_eonet_events, focus_lat, focus_lon)

                weather_data, weather_err = w_fut.result()
                quakes, quakes_err = q_fut.result()
                natural_events, eonet_err = e_fut.result()

            if weather_data and weather_data.get("lat") is not None and weather_data.get("lon") is not None:
                focus_lat = float(weather_data["lat"])
                focus_lon = float(weather_data["lon"])

        local_alerts = self._derive_local_weather_alerts(weather_data)
        combined_events = sorted(
            [*quakes, *natural_events],
            key=lambda item: (
                item.get("severity_rank", 1),
                -(item["distance_km"] if item.get("distance_km") is not None else 99999.0),
            ),
            reverse=True,
        )

        return {
            "focus": {
                "city": (weather_data or {}).get("city") or focus_city,
                "region": (weather_data or {}).get("region") or focus_region,
                "country": (weather_data or {}).get("country") or focus_country,
                "lat": focus_lat,
                "lon": focus_lon,
            },
            "weather": weather_data,
            "weather_error": weather_err,
            "local_alerts": local_alerts,
            "earthquakes": quakes,
            "natural_events": natural_events,
            "events": combined_events[:25],
            "counts": {
                "earthquakes": len(quakes),
                "natural_events": len(natural_events),
                "local_alerts": len(local_alerts),
            },
            "errors": [e for e in (weather_err, quakes_err, eonet_err) if e],
            "observed_at": local_now().isoformat(timespec="seconds"),
        }

    @staticmethod
    def _derive_local_weather_alerts(weather_data: dict[str, Any] | None) -> list[dict[str, str]]:
        if not weather_data:
            return []
        alerts: list[dict[str, str]] = []
        temp = weather_data.get("temperature_c")
        gusts = weather_data.get("wind_gusts_kmh")
        precip = weather_data.get("precipitation_mm")
        hum = weather_data.get("humidity_pct")
        rain_prob = weather_data.get("rain_prob_pct")

        if isinstance(temp, (int, float)) and temp >= 35.0:
            alerts.append({"level": "warn", "title": "Calor Intenso", "detail": f"Temperatura em {temp:.1f}°C."})
        if isinstance(gusts, (int, float)) and gusts >= 45.0:
            alerts.append({"level": "warn", "title": "Rajadas de Vento", "detail": f"Rajadas de {gusts:.0f} km/h."})
        if isinstance(precip, (int, float)) and precip >= 5.0:
            alerts.append({"level": "warn", "title": "Precipitação Ativa", "detail": f"{precip:.1f} mm registrados."})
        elif isinstance(rain_prob, int) and rain_prob >= 70:
            alerts.append({"level": "info", "title": "Alta Chance de Chuva", "detail": f"Probabilidade de {rain_prob}% hoje."})
        if isinstance(hum, int) and hum <= 25:
            alerts.append({"level": "warn", "title": "Umidade Muito Baixa", "detail": f"Umidade relativa em {hum}%."})
        return alerts

    def _fetch_usgs_earthquakes(self, ref_lat: float, ref_lon: float) -> tuple[list[dict[str, Any]], str | None]:
        resp = self._http.get_json(self.USGS_QUAKES_URL)
        if not resp.ok or not isinstance(resp.data, dict):
            return [], f"USGS indisponível ({resp.error or 'sem resposta'})"

        features = resp.data.get("features") or []
        parsed: list[dict[str, Any]] = []
        for feat in features:
            if not isinstance(feat, dict):
                continue
            props = feat.get("properties") or {}
            geom = feat.get("geometry") or {}
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                continue
            lon, lat = float(coords[0]), float(coords[1])
            depth_km = round(float(coords[2]), 1) if len(coords) >= 3 and coords[2] is not None else None
            mag_raw = props.get("mag")
            mag = round(float(mag_raw), 1) if mag_raw is not None else 0.0
            ts_ms = props.get("time")
            iso_time = ""
            if isinstance(ts_ms, (int, float)):
                iso_time = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).astimezone().strftime("%d/%m %H:%M")

            dist = haversine_km(ref_lat, ref_lon, lat, lon)
            severity_rank = 3 if mag >= 5.5 else (2 if mag >= 4.0 else 1)
            parsed.append(
                {
                    "id": str(feat.get("id") or ""),
                    "type": "earthquake",
                    "category": "Terremoto",
                    "title": f"M{mag:.1f} — {props.get('place') or 'Local não especificado'}",
                    "magnitude": mag,
                    "depth_km": depth_km,
                    "tsunami": bool(props.get("tsunami")),
                    "lat": round(lat, 3),
                    "lon": round(lon, 3),
                    "distance_km": dist,
                    "observed_at": iso_time,
                    "source": "USGS",
                    "url": str(props.get("url") or ""),
                    "severity_rank": severity_rank,
                }
            )
        parsed.sort(key=lambda q: (q["magnitude"], -q["distance_km"]), reverse=True)
        return parsed[:14], None

    def _fetch_nasa_eonet_events(self, ref_lat: float, ref_lon: float) -> tuple[list[dict[str, Any]], str | None]:
        resp = self._http.get_json(self.NASA_EONET_URL, params={"status": "open", "limit": 20})
        if not resp.ok or not isinstance(resp.data, dict):
            return [], f"NASA EONET indisponível ({resp.error or 'sem resposta'})"

        events = resp.data.get("events") or []
        parsed: list[dict[str, Any]] = []
        for ev in events:
            if not isinstance(ev, dict):
                continue
            cats = ev.get("categories") or []
            cat_id = str(cats[0].get("id", "")) if cats and isinstance(cats[0], dict) else ""
            cat_title, ev_type = _EONET_CATEGORY_PT.get(
                cat_id,
                (str(cats[0].get("title", "Evento Natural")) if cats and isinstance(cats[0], dict) else "Evento Natural", "natural"),
            )
            geoms = ev.get("geometry") or []
            if not geoms or not isinstance(geoms[-1], dict):
                continue
            latest_geom = geoms[-1]
            pair = _extract_first_lon_lat(latest_geom.get("coordinates"))
            if pair is None:
                continue
            lon, lat = pair

            dist = haversine_km(ref_lat, ref_lon, lat, lon)
            sources = ev.get("sources") or []
            src_url = str(sources[0].get("url") or "") if sources and isinstance(sources[0], dict) else ""
            severity_rank = 3 if ev_type in {"storm", "volcano"} else (2 if ev_type in {"wildfire", "flood"} else 1)

            parsed.append(
                {
                    "id": str(ev.get("id") or ""),
                    "type": ev_type,
                    "category": cat_title,
                    "title": str(ev.get("title") or cat_title),
                    "lat": round(lat, 3),
                    "lon": round(lon, 3),
                    "distance_km": dist,
                    "observed_at": str(latest_geom.get("date") or "")[:16].replace("T", " "),
                    "source": "NASA EONET",
                    "url": src_url,
                    "severity_rank": severity_rank,
                }
            )
        parsed.sort(key=lambda item: (item["distance_km"], -item["severity_rank"]))
        return parsed[:14], None

    # ------------------------------------------------------------------
    # Camada 2: Mercado Financeiro (Câmbio, Índices e Watchlist)
    # ------------------------------------------------------------------
    def collect_market(self, force_refresh: bool = False) -> dict[str, Any]:
        return self._get_cached_or_compute(
            cache_key="market",
            ttl_seconds=max(60, self._config.cache_ttl_seconds),
            force_refresh=force_refresh,
            fn=lambda: self._finance.get_market_overview(
                currency_pairs=self._currency_pairs,
                indices=self._config.market_indices,
                watchlist=self.get_active_watchlist(),
            ),
        )

    # ------------------------------------------------------------------
    # Camada 3: Notícias & Inteligência Web
    # ------------------------------------------------------------------
    def collect_news_intel(self, force_refresh: bool = False) -> dict[str, Any]:
        return self._get_cached_or_compute(
            cache_key="news_intel",
            ttl_seconds=max(180, self._config.cache_ttl_seconds * 2),
            force_refresh=force_refresh,
            fn=self._fetch_news_intel_live,
        )

    def _fetch_news_intel_live(self) -> dict[str, Any]:
        topics: list[tuple[str, str | None]] = [
            ("Regional", f"{self._config.focus_city} {self._config.focus_region}".strip()),
            ("Brasil", None),
        ]
        for topic in self._config.news_topics[:2]:
            topics.append((topic, topic))

        headlines: list[dict[str, Any]] = []
        seen_titles: set[str] = set()
        errors: list[str] = []

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [(label, pool.submit(self._web.fetch_headlines, query, 4)) for label, query in topics]
            for label, fut in futs:
                try:
                    items, err = fut.result(timeout=10)
                    if err:
                        errors.append(f"{label}: {err}")
                        continue
                    for item in items:
                        norm_title = item.title.strip().lower()
                        if norm_title in seen_titles:
                            continue
                        seen_titles.add(norm_title)
                        headlines.append(
                            {
                                "topic": label,
                                "title": item.title,
                                "source": item.source,
                                "published_at": item.published_at,
                                "link": item.link,
                            }
                        )
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{label}: {exc}")

        return {
            "headlines": headlines[:14],
            "topics": [t[0] for t in topics],
            "errors": errors,
            "observed_at": local_now().isoformat(timespec="seconds"),
        }

    # ------------------------------------------------------------------
    # Camada 4: Espaço (ISS + Clima Espacial NOAA) & Infraestrutura
    # ------------------------------------------------------------------
    def collect_space_infra(
        self,
        force_refresh: bool = False,
        runtime_status: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        space = self._get_cached_or_compute(
            cache_key="space_telemetry",
            ttl_seconds=60.0,
            force_refresh=force_refresh,
            fn=self._fetch_space_live,
        )
        return {
            **space,
            "connectors": runtime_status or {},
            "observed_at": local_now().isoformat(timespec="seconds"),
        }

    def _fetch_space_live(self) -> dict[str, Any]:
        with ThreadPoolExecutor(max_workers=2) as pool:
            iss_fut = pool.submit(self._fetch_iss_position)
            kp_fut = pool.submit(self._fetch_noaa_kp_index)
            iss_data, iss_err = iss_fut.result()
            kp_data, kp_err = kp_fut.result()

        return {
            "iss": iss_data,
            "space_weather": kp_data,
            "errors": [e for e in (iss_err, kp_err) if e],
        }

    def _fetch_iss_position(self) -> tuple[dict[str, Any] | None, str | None]:
        resp = self._http.get_json(self.ISS_API_URL)
        if resp.ok and isinstance(resp.data, dict) and "latitude" in resp.data:
            try:
                lat = float(resp.data["latitude"])
                lon = float(resp.data["longitude"])
                alt_km = round(float(resp.data.get("altitude", 420.0)), 1)
                vel_kmh = round(float(resp.data.get("velocity", 27600.0)), 0)
                vis = str(resp.data.get("visibility") or "unknown")
                dist = haversine_km(self._config.focus_lat, self._config.focus_lon, lat, lon)
                return (
                    {
                        "name": "Estação Espacial Internacional (ISS)",
                        "lat": round(lat, 3),
                        "lon": round(lon, 3),
                        "altitude_km": alt_km,
                        "velocity_kmh": vel_kmh,
                        "visibility": "Iluminada pelo Sol" if vis == "daylight" else "Em Eclipse (Sombra)",
                        "distance_km": dist,
                        "source": "WhereTheISS.at",
                    },
                    None,
                )
            except (KeyError, TypeError, ValueError):
                pass

        # Fallback: Open Notify ISS API
        fb = self._http.get_json(self.ISS_FALLBACK_URL)
        if fb.ok and isinstance(fb.data, dict):
            pos = fb.data.get("iss_position") or {}
            if isinstance(pos, dict) and pos.get("latitude") is not None and pos.get("longitude") is not None:
                try:
                    lat = float(pos["latitude"])
                    lon = float(pos["longitude"])
                    dist = haversine_km(self._config.focus_lat, self._config.focus_lon, lat, lon)
                    return (
                        {
                            "name": "Estação Espacial Internacional (ISS)",
                            "lat": round(lat, 3),
                            "lon": round(lon, 3),
                            "altitude_km": 420.0,
                            "velocity_kmh": 27600.0,
                            "visibility": "Em órbita LEO",
                            "distance_km": dist,
                            "source": "Open-Notify",
                        },
                        None,
                    )
                except (TypeError, ValueError):
                    pass

        return None, f"Telemetria ISS indisponível ({resp.error or fb.error or 'sem resposta'})"

    def _fetch_noaa_kp_index(self) -> tuple[dict[str, Any] | None, str | None]:
        resp = self._http.get_json(self.NOAA_KP_URL)
        if not resp.ok or not isinstance(resp.data, list) or len(resp.data) < 2:
            return None, f"Clima espacial NOAA indisponível ({resp.error or 'sem resposta'})"
        try:
            latest = resp.data[-1]
            # Formato NOAA: [time_tag, Kp, a_running, station_count] ou lista de dicts
            if isinstance(latest, dict):
                kp = float(latest.get("kp_index") or latest.get("Kp") or 0.0)
                observed = str(latest.get("time_tag") or "")
            else:
                observed = str(latest[0])
                kp = float(latest[1])
            if kp >= 7:
                level = "Tempestade Geomagnética Forte (G3+)"
                status = "alert"
            elif kp >= 5:
                level = "Tempestade Geomagnética Moderada (G1-G2)"
                status = "warn"
            elif kp >= 4:
                level = "Atividade Geomagnética Elevada"
                status = "warn"
            else:
                level = "Campo Geomagnético Calmo"
                status = "ok"
            return (
                {
                    "kp_index": round(kp, 2),
                    "condition": level,
                    "status": status,
                    "observed_at": observed[:16],
                    "source": "NOAA SWPC",
                },
                None,
            )
        except (IndexError, TypeError, ValueError) as exc:
            return None, f"Dados NOAA inválidos: {exc}"

    # ------------------------------------------------------------------
    # Camada 5 (v9.0): Foco Dallas, Texas (EUA) — Vagas TI, Custo de Vida, Notícias & Imigração Oficial
    # ------------------------------------------------------------------
    def collect_dallas_focus(self, force_refresh: bool = False) -> dict[str, Any]:
        """Coleta inteligência dedicada a Dallas, Texas (vagas tech, custo de vida, clima, notícias e vistos EUA)."""

        def _compute() -> dict[str, Any]:
            dallas_lat, dallas_lon = DALLAS_COORDS
            weather_dict: dict[str, Any] | None = None
            weather_err: str | None = None
            jobs_feed: list[dict[str, Any]] = []
            local_news: list[dict[str, Any]] = []
            immigration_updates: list[dict[str, Any]] = []

            def _get_dallas_weather():
                return self._weather.get_weather_by_coords(
                    lat=dallas_lat,
                    lon=dallas_lon,
                    city="Dallas",
                    region="TX",
                    country="EUA",
                )

            def _get_topic(topic_query: str, label: str, limit: int = 4) -> list[dict[str, Any]]:
                items, _err = self._web.fetch_headlines(topic=topic_query, limit=limit)
                return [
                    {
                        "title": h.title,
                        "source": h.source,
                        "published_at": h.published_at,
                        "link": h.link,
                        "category": label,
                        "urgency": "ALTA" if any(k in h.title.lower() for k in ("visa", "uscis", "immigration", "alert", "visto", "passaporte")) else "MEDIA",
                    }
                    for h in items
                ]

            with ThreadPoolExecutor(max_workers=4) as pool:
                f_w = pool.submit(_get_dallas_weather)
                f_jobs = pool.submit(_get_topic, "Dallas Texas tech software automation jobs hiring", "Vagas TI Dallas", 4)
                f_news = pool.submit(_get_topic, "Dallas Texas local news economy technology", "Notícias Dallas/TX", 5)
                f_imm = pool.submit(_get_topic, "USCIS visa bulletin US immigration passport Brazil update", "Vistos & Imigração EUA", 5)

                try:
                    w_rep, weather_err = f_w.result(timeout=10)
                    if w_rep is not None:
                        weather_dict = w_rep.__dict__
                except Exception as exc:  # noqa: BLE001
                    weather_err = str(exc)

                for fut, target_list in ((f_jobs, jobs_feed), (f_news, local_news), (f_imm, immigration_updates)):
                    try:
                        target_list.extend(fut.result(timeout=10))
                    except Exception:  # noqa: BLE001
                        pass

            return {
                "city": "Dallas",
                "state": "Texas",
                "country": "EUA",
                "lat": dallas_lat,
                "lon": dallas_lon,
                "weather": weather_dict,
                "weather_error": weather_err,
                "cost_of_living": dict(_DALLAS_COST_OF_LIVING_REF),
                "job_portals": list(_DALLAS_TECH_JOB_PORTALS),
                "jobs_news": jobs_feed,
                "local_news": local_news,
                "immigration_official_portals": list(_US_OFFICIAL_IMMIGRATION_PORTALS),
                "immigration_updates": immigration_updates,
                "updated_at": local_now().isoformat(timespec="seconds"),
            }

        return self._get_cached_or_compute(
            cache_key="dallas_focus",
            ttl_seconds=max(180, self._config.cache_ttl_seconds * 2),
            force_refresh=force_refresh,
            fn=_compute,
        )

    # ------------------------------------------------------------------
    # Varredura consolidada das camadas selecionadas (v9.0 — 3 Pilares: Dallas/TX + Brasil + Mundo)
    # ------------------------------------------------------------------
    def collect_snapshot(
        self,
        layers: tuple[str, ...] | list[str] | None = None,
        force_refresh: bool = False,
        city_override: str | None = None,
        runtime_status: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Coleta em paralelo todas as camadas + 3 pilares (Dallas/TX, Brasil, Mundo) do Olho de Deus v2."""
        if not self._config.enabled:
            return {
                "enabled": False,
                "active_layers": [],
                "focus": {
                    "city": city_override or self._config.focus_city,
                    "region": self._config.focus_region,
                    "country": self._config.focus_country,
                    "lat": self._config.focus_lat,
                    "lon": self._config.focus_lon,
                },
                "layers": {},
                "pillars": {},
                "message": "Olho de Deus desabilitado nas configurações (gods_eye.enabled = false).",
                "generated_at": local_now().isoformat(timespec="seconds"),
            }

        default_with_dallas = tuple(dict.fromkeys([*self._config.default_layers, "dallas_focus"]))
        requested = tuple(
            layer.strip().lower()
            for layer in (layers or default_with_dallas)
            if layer.strip().lower() in ALL_GODS_EYE_LAYERS
        ) or ALL_GODS_EYE_LAYERS

        result_layers: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=5) as pool:
            futs: dict[str, Any] = {}
            if "weather_events" in requested:
                futs["weather_events"] = pool.submit(
                    self.collect_weather_events, force_refresh, city_override
                )
            if "market" in requested:
                futs["market"] = pool.submit(self.collect_market, force_refresh)
            if "news_intel" in requested:
                futs["news_intel"] = pool.submit(self.collect_news_intel, force_refresh)
            if "space_infra" in requested:
                futs["space_infra"] = pool.submit(
                    self.collect_space_infra, force_refresh, runtime_status
                )
            if "dallas_focus" in requested:
                futs["dallas_focus"] = pool.submit(self.collect_dallas_focus, force_refresh)

            for name, fut in futs.items():
                try:
                    result_layers[name] = fut.result(timeout=18)
                except Exception as exc:  # noqa: BLE001
                    self._logger.warning("Erro na camada '%s' do Olho de Deus: %s", name, exc)
                    result_layers[name] = {"error": str(exc)}

        # Monta estrutura de 3 Pilares Inteligentes (Dallas/TX + Brasil + Mundo) com taxa USD-BRL ao vivo
        mk = result_layers.get("market") or {}
        we = result_layers.get("weather_events") or {}
        ni = result_layers.get("news_intel") or {}
        si = result_layers.get("space_infra") or {}
        dl = result_layers.get("dallas_focus") or {}

        usd_brl = None
        for cur in mk.get("currencies") or []:
            if cur.get("pair") == "USD-BRL" and cur.get("available"):
                try:
                    usd_brl = float(cur["bid"])
                except (TypeError, ValueError):
                    usd_brl = None
        if isinstance(dl.get("cost_of_living"), dict) and usd_brl:
            dl["cost_of_living"]["usd_brl_rate"] = round(usd_brl, 2)
            dl["cost_of_living"]["estimated_monthly_single_brl"] = round(
                dl["cost_of_living"].get("estimated_monthly_single_usd", 2560) * usd_brl,
                0,
            )

        all_heads = ni.get("headlines") or []
        br_heads = [h for h in all_heads if any(k in (h.get("topic", "") + " " + h.get("title", "")).lower() for k in ("brasil", "regional", "bahia", "economia", "dolar", "ibovespa"))]
        world_heads = [h for h in all_heads if h not in br_heads] or all_heads[:5]

        pillars = {
            "dallas_tx": dl,
            "brasil": {
                "weather": we.get("weather"),
                "local_alerts": we.get("local_alerts") or [],
                "currencies": mk.get("currencies") or [],
                "indices_br": [i for i in (mk.get("indices") or []) if i.get("region") == "BR"],
                "stocks_br": [w for w in (mk.get("watchlist") or []) if w.get("region") == "BR"],
                "headlines": br_heads[:6],
            },
            "world": {
                "indices_global": [i for i in (mk.get("indices") or []) if i.get("region") != "BR"],
                "stocks_global": [w for w in (mk.get("watchlist") or []) if w.get("region") != "BR"],
                "events": (we.get("events") or [])[:10],
                "iss": si.get("iss"),
                "space_weather": si.get("space_weather"),
                "headlines": world_heads[:6],
            },
        }

        resolved_focus = (result_layers.get("weather_events") or {}).get("focus")
        top_focus = (
            resolved_focus
            if isinstance(resolved_focus, dict) and resolved_focus.get("city")
            else {
                "city": city_override or self._config.focus_city,
                "region": self._config.focus_region if not city_override else "",
                "country": self._config.focus_country if not city_override else "",
                "lat": self._config.focus_lat,
                "lon": self._config.focus_lon,
            }
        )

        return {
            "enabled": self._config.enabled,
            "active_layers": list(requested),
            "focus": top_focus,
            "dallas_coords": {"lat": DALLAS_COORDS[0], "lon": DALLAS_COORDS[1], "city": "Dallas, TX"},
            "layers": result_layers,
            "pillars": pillars,
            "generated_at": local_now().isoformat(timespec="seconds"),
        }

    @staticmethod
    def format_briefing_text(snapshot: dict[str, Any], focus_layer: str | None = None) -> str:
        """Formata um snapshot do Olho de Deus em relatório objetivo estilo JARVIS."""
        focus = snapshot.get("focus") or {}
        loc_label = ", ".join(p for p in (focus.get("city"), focus.get("region"), focus.get("country")) if p)
        layers = snapshot.get("layers") or {}
        lines = [f"OLHO DE DEUS — Varredura Situacional ({loc_label}) • {snapshot.get('generated_at', '')[:16]}:"]

        # 1) Clima e Eventos
        if (not focus_layer or focus_layer == "weather_events") and "weather_events" in layers:
            we = layers["weather_events"]
            lines.append("\n[1. Clima & Eventos Naturais]")
            w = we.get("weather")
            if w:
                extra = []
                if w.get("wind_kmh") is not None:
                    extra.append(f"vento {w['wind_kmh']:.0f} km/h")
                if w.get("cloud_cover_pct") is not None:
                    extra.append(f"nuvens {w['cloud_cover_pct']}%")
                if w.get("rain_prob_pct") is not None:
                    extra.append(f"chuva {w['rain_prob_pct']}%")
                extra_txt = f" ({', '.join(extra)})" if extra else ""
                lines.append(
                    f"  - Clima em {w.get('city', loc_label)}: {w['temperature_c']:.1f}°C, {w['condition']}{extra_txt}."
                )
            elif we.get("weather_error"):
                lines.append(f"  - Clima: {we['weather_error']}")

            for alert in we.get("local_alerts") or []:
                lines.append(f"  - Alerta local [{alert['title']}]: {alert['detail']}")

            quakes = we.get("earthquakes") or []
            nat = we.get("natural_events") or []
            lines.append(f"  - Monitoramento global: {len(quakes)} terremoto(s) M2.5+ (24h) e {len(nat)} evento(s) NASA EONET.")
            for ev in (we.get("events") or [])[:4]:
                lines.append(
                    f"      * [{ev['category']}] {ev['title']} (~{ev['distance_km']:.0f} km | {ev['source']})"
                )

        # 2) Mercado Financeiro
        if (not focus_layer or focus_layer == "market") and "market" in layers:
            mk = layers["market"]
            lines.append("\n[2. Mercado Financeiro]")
            for cur in mk.get("currencies") or []:
                if cur.get("available"):
                    var = f" ({cur['pct_change']:+.2f}%)" if cur.get("pct_change") is not None else ""
                    lines.append(f"  - {cur['pair']}: R$ {cur['bid']}{var} [{cur['source']}]")
            for idx in mk.get("indices") or []:
                if idx.get("available"):
                    var = f" ({idx['change_pct']:+.2f}%)" if idx.get("change_pct") is not None else ""
                    lines.append(f"  - {idx['label']} ({idx['symbol']}): {idx['price']:,.2f} {idx['currency']}{var}")
            wl_avail = [w for w in (mk.get("watchlist") or []) if w.get("available")]
            if wl_avail:
                wl_str = ", ".join(
                    f"{w['symbol']} {w['price']:.2f}"
                    + (f" ({w['change_pct']:+.1f}%)" if w.get("change_pct") is not None else "")
                    for w in wl_avail[:6]
                )
                lines.append(f"  - Watchlist: {wl_str}")

        # 3) Notícias
        if (not focus_layer or focus_layer == "news_intel") and "news_intel" in layers:
            ni = layers["news_intel"]
            lines.append("\n[3. Inteligência de Notícias]")
            heads = ni.get("headlines") or []
            if heads:
                for idx, h in enumerate(heads[:5], start=1):
                    lines.append(f"  {idx}. [{h['topic']}] {h['title']} ({h['source']})")
            else:
                lines.append("  - Nenhuma manchete coletada no momento.")

        # 4) Espaço & Infraestrutura
        if (not focus_layer or focus_layer == "space_infra") and "space_infra" in layers:
            si = layers["space_infra"]
            lines.append("\n[4. Espaço & Infraestrutura]")
            iss = si.get("iss")
            if iss:
                lines.append(
                    f"  - ISS ao vivo: lat {iss['lat']}, lon {iss['lon']} | alt {iss['altitude_km']} km | "
                    f"vel {iss['velocity_kmh']:.0f} km/h | ~{iss['distance_km']:.0f} km de você ({iss['visibility']})"
                )
            sw = si.get("space_weather")
            if sw:
                lines.append(f"  - Clima espacial (NOAA): Kp={sw['kp_index']} — {sw['condition']}")
            conns = si.get("connectors") or {}
            if conns:
                parts = [f"{k}: {v}" for k, v in conns.items()]
                lines.append("  - Conectores: " + " | ".join(parts))

        # 5) Foco Dallas, Texas (EUA)
        if (not focus_layer or focus_layer == "dallas_focus") and "dallas_focus" in layers:
            dl = layers["dallas_focus"]
            if isinstance(dl, dict) and not dl.get("error"):
                lines.append("\n[5. Foco Dallas, Texas (EUA) — Carreira, Custo & Imigração]")
                dw = dl.get("weather")
                if dw:
                    lines.append(f"  - Clima em Dallas, TX: {dw['temperature_c']:.1f}°C, {dw['condition']}.")
                col = dl.get("cost_of_living") or {}
                if col:
                    usd = col.get("estimated_monthly_single_usd")
                    brl = col.get("estimated_monthly_single_brl")
                    brl_txt = f" (~R$ {brl:,.0f})" if brl else ""
                    lines.append(f"  - Custo mensal estimado (1 pessoa): US$ {usd}{brl_txt} | Imposto estadual TX: 0%.")
                for j in (dl.get("jobs_tech_headlines") or [])[:2]:
                    lines.append(f"  - Vaga/TI TX: {j.get('title')} ({j.get('source')})")
                for im in (dl.get("immigration_updates") or [])[:2]:
                    lines.append(f"  - Imigração EUA: {im.get('title')} ({im.get('source')})")

        return "\n".join(lines)
