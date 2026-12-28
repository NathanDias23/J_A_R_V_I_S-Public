"""Sensor de clima v9.0 altamente confiável: Open-Meteo -> wttr.in fallback + retry/backoff + cache persistido."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from core.models import local_now
from core.router import normalize_text
from sensors.http_client import ResilientHttpClient

_WMO_DESCRIPTIONS_PT: dict[int, str] = {
    0: "Céu limpo",
    1: "Predominantemente limpo",
    2: "Parcialmente nublado",
    3: "Nublado",
    45: "Nevoeiro",
    48: "Nevoeiro com geada",
    51: "Garoa leve",
    53: "Garoa moderada",
    55: "Garoa intensa",
    56: "Garoa congelante leve",
    57: "Garoa congelante intensa",
    61: "Chuva leve",
    63: "Chuva moderada",
    65: "Chuva forte",
    66: "Chuva congelante leve",
    67: "Chuva congelante forte",
    71: "Neve leve",
    73: "Neve moderada",
    75: "Neve forte",
    77: "Grãos de neve",
    80: "Pancadas leves de chuva",
    81: "Pancadas moderadas de chuva",
    82: "Pancadas fortes de chuva",
    85: "Pancadas leves de neve",
    86: "Pancadas fortes de neve",
    95: "Tempestade",
    96: "Tempestade com granizo leve",
    99: "Tempestade com granizo forte",
}


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    f = _safe_float(val)
    return int(round(f)) if f is not None else None


@dataclass(frozen=True)
class WeatherReport:
    """Boletim meteorológico estruturado com suporte a cache resiliente."""

    city: str
    region: str
    country: str
    temperature_c: float
    feels_like_c: float | None
    humidity_pct: int | None
    wind_kmh: float | None
    condition: str
    source: str
    observed_at: str
    precipitation_mm: float | None = None
    cloud_cover_pct: int | None = None
    wind_gusts_kmh: float | None = None
    lat: float | None = None
    lon: float | None = None
    temp_max_c: float | None = None
    temp_min_c: float | None = None
    rain_prob_pct: int | None = None
    from_cache: bool = False
    cached_at: str = ""
    stale_reason: str = ""


class WeatherSensor:
    """Consulta clima com retry/backoff curto, fallback Open-Meteo -> wttr.in e cache persistido em disco."""

    GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
    FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
    WTTR_URL_TEMPLATE = "https://wttr.in/{query}?format=j1&lang=pt"

    def __init__(
        self,
        http_client: ResilientHttpClient,
        default_city: str = "São Paulo",
        cache_path: Path | None = None,
        retry_delays: tuple[float, ...] = (0.25, 0.55),
    ) -> None:
        self._http = http_client
        self._default_city = default_city
        self._cache_path = cache_path
        self._retry_delays = tuple(max(0.0, float(d)) for d in retry_delays)
        self._logger = logging.getLogger("jarvis.sensors.weather")
        self._lock = threading.RLock()
        self._mem_cache: dict[str, dict[str, Any]] = {}
        self._geo_cache: dict[str, tuple[float, float, str, str, str]] = {}
        self._load_disk_cache()

    def _cache_key(self, city: str, lat: float | None = None, lon: float | None = None) -> str:
        norm = normalize_text(city or self._default_city)
        if norm:
            return f"city:{norm}"
        if lat is not None and lon is not None:
            return f"coords:{lat:.2f},{lon:.2f}"
        return f"city:{normalize_text(self._default_city)}"

    def _load_disk_cache(self) -> None:
        if self._cache_path is None or not self._cache_path.exists():
            return
        try:
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                with self._lock:
                    self._mem_cache.update(raw)
        except (OSError, json.JSONDecodeError) as exc:
            self._logger.debug("Cache de clima ignorado (%s): %s", self._cache_path, exc)

    def _save_to_cache(self, report: WeatherReport, extra_keys: tuple[str, ...] = ()) -> None:
        cached_at = local_now().isoformat(timespec="minutes")
        payload = asdict(report)
        payload["from_cache"] = False
        payload["cached_at"] = cached_at
        payload["stale_reason"] = ""
        keys = {self._cache_key(report.city, report.lat, report.lon), *extra_keys}
        if report.lat is not None and report.lon is not None:
            keys.add(f"coords:{report.lat:.2f},{report.lon:.2f}")

        with self._lock:
            for k in keys:
                if k:
                    self._mem_cache[k] = payload
            # Limita cache a 40 localidades para manter arquivo enxuto
            if len(self._mem_cache) > 40:
                oldest = list(self._mem_cache.keys())[: len(self._mem_cache) - 40]
                for k in oldest:
                    self._mem_cache.pop(k, None)
            snapshot = dict(self._mem_cache)

        if self._cache_path is not None:
            try:
                self._cache_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._cache_path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(self._cache_path)
            except OSError as exc:
                self._logger.debug("Falha ao persistir cache de clima: %s", exc)

    def _get_cached_fallback(
        self,
        keys: tuple[str, ...],
        failure_reason: str,
    ) -> WeatherReport | None:
        with self._lock:
            entry = None
            for k in keys:
                if k in self._mem_cache:
                    entry = self._mem_cache[k]
                    break
        if not isinstance(entry, dict):
            return None
        try:
            cached_at = str(entry.get("cached_at") or entry.get("observed_at") or "")
            return WeatherReport(
                city=str(entry.get("city") or self._default_city),
                region=str(entry.get("region") or ""),
                country=str(entry.get("country") or ""),
                temperature_c=float(entry["temperature_c"]),
                feels_like_c=_safe_float(entry.get("feels_like_c")),
                humidity_pct=_safe_int(entry.get("humidity_pct")),
                wind_kmh=_safe_float(entry.get("wind_kmh")),
                condition=f"{entry.get('condition', 'Indisponível')} (cache de {cached_at})",
                source=f"{entry.get('source', 'Open-Meteo')} [Cache offline]",
                observed_at=cached_at or str(entry.get("observed_at") or ""),
                precipitation_mm=_safe_float(entry.get("precipitation_mm")),
                cloud_cover_pct=_safe_int(entry.get("cloud_cover_pct")),
                wind_gusts_kmh=_safe_float(entry.get("wind_gusts_kmh")),
                lat=_safe_float(entry.get("lat")),
                lon=_safe_float(entry.get("lon")),
                temp_max_c=_safe_float(entry.get("temp_max_c")),
                temp_min_c=_safe_float(entry.get("temp_min_c")),
                rain_prob_pct=_safe_int(entry.get("rain_prob_pct")),
                from_cache=True,
                cached_at=cached_at,
                stale_reason=failure_reason,
            )
        except (KeyError, TypeError, ValueError):
            return None

    def _get_json_with_backoff(self, url: str, params: dict[str, Any] | None = None):
        """Executa GET JSON com retry e backoff curto em falhas transitórias."""
        resp = self._http.get_json(url, params=params)
        if resp.ok:
            return resp
        for delay in self._retry_delays:
            if delay > 0:
                time.sleep(delay)
            resp = self._http.get_json(url, params=params)
            if resp.ok:
                return resp
        return resp

    def _fetch_wttr_fallback(
        self,
        query: str,
        city_label: str,
        region: str = "",
        country: str = "",
        lat: float | None = None,
        lon: float | None = None,
    ) -> tuple[WeatherReport | None, str | None]:
        """Provedor reserva automático via wttr.in (gratuito, sem API key)."""
        url = self.WTTR_URL_TEMPLATE.format(query=quote(query.strip(), safe=",.+-"))
        resp = self._get_json_with_backoff(url)
        if not resp.ok or not isinstance(resp.data, dict):
            return None, f"wttr.in indisponível: {resp.error or 'sem resposta'}"

        curr_list = resp.data.get("current_condition") or []
        if not isinstance(curr_list, list) or not curr_list or not isinstance(curr_list[0], dict):
            return None, "wttr.in retornou dados meteorológicos incompletos."

        cur = curr_list[0]
        temp_c = _safe_float(cur.get("temp_C"))
        if temp_c is None:
            return None, "wttr.in sem temperatura atual."

        lang_pt = cur.get("lang_pt") or cur.get("weatherDesc") or []
        cond = ""
        if isinstance(lang_pt, list) and lang_pt and isinstance(lang_pt[0], dict):
            cond = str(lang_pt[0].get("value") or "").strip()
        if not cond:
            cond = "Tempo estável"

        nearest = resp.data.get("nearest_area") or []
        resolved_city = city_label
        resolved_region = region
        resolved_country = country
        resolved_lat = lat
        resolved_lon = lon
        if isinstance(nearest, list) and nearest and isinstance(nearest[0], dict):
            area = nearest[0]
            if not resolved_city and isinstance(area.get("areaName"), list) and area["areaName"]:
                resolved_city = str(area["areaName"][0].get("value") or city_label)
            if not resolved_region and isinstance(area.get("region"), list) and area["region"]:
                resolved_region = str(area["region"][0].get("value") or "")
            if not resolved_country and isinstance(area.get("country"), list) and area["country"]:
                resolved_country = str(area["country"][0].get("value") or "")
            if resolved_lat is None:
                resolved_lat = _safe_float(area.get("latitude"))
            if resolved_lon is None:
                resolved_lon = _safe_float(area.get("longitude"))

        weather_days = resp.data.get("weather") or []
        t_max = t_min = None
        rain_prob = None
        if isinstance(weather_days, list) and weather_days and isinstance(weather_days[0], dict):
            day0 = weather_days[0]
            t_max = _safe_float(day0.get("maxtempC"))
            t_min = _safe_float(day0.get("mintempC"))
            hourly = day0.get("hourly") or []
            if isinstance(hourly, list) and hourly:
                probs = [_safe_int(h.get("chanceofrain")) for h in hourly if isinstance(h, dict)]
                valid_probs = [p for p in probs if p is not None]
                if valid_probs:
                    rain_prob = max(valid_probs)

        report = WeatherReport(
            city=resolved_city or self._default_city,
            region=resolved_region,
            country=resolved_country,
            temperature_c=temp_c,
            feels_like_c=_safe_float(cur.get("FeelsLikeC")),
            humidity_pct=_safe_int(cur.get("humidity")),
            wind_kmh=_safe_float(cur.get("windspeedKmph")),
            condition=cond,
            source="wttr.in (Fallback)",
            observed_at=str(cur.get("localObsDateTime") or local_now().isoformat(timespec="minutes")),
            precipitation_mm=_safe_float(cur.get("precipMM")),
            cloud_cover_pct=_safe_int(cur.get("cloudcover")),
            lat=resolved_lat,
            lon=resolved_lon,
            temp_max_c=t_max,
            temp_min_c=t_min,
            rain_prob_pct=rain_prob,
        )
        return report, None

    def get_weather(self, city: str | None = None) -> tuple[WeatherReport | None, str | None]:
        """Obtém o clima atual (Open-Meteo -> wttr.in -> Cache persistido com timestamp)."""
        target_city = (city or self._default_city).strip() or self._default_city
        city_key = self._cache_key(target_city)

        # 1) Geocoding com cache em RAM + retry
        geo_hit = None
        with self._lock:
            geo_hit = self._geo_cache.get(city_key)

        geo_error = ""
        if geo_hit is not None:
            lat, lon, resolved_name, resolved_region, resolved_country = geo_hit
            return self.get_weather_by_coords(
                lat=lat,
                lon=lon,
                city=resolved_name,
                region=resolved_region,
                country=resolved_country,
                extra_cache_keys=(city_key,),
            )

        geo_resp = self._get_json_with_backoff(
            self.GEOCODING_URL,
            params={"name": target_city, "count": 1, "language": "pt", "format": "json"},
        )
        if geo_resp.ok and isinstance(geo_resp.data, dict):
            results = geo_resp.data.get("results") or []
            if results and isinstance(results[0], dict):
                place = results[0]
                lat = _safe_float(place.get("latitude"))
                lon = _safe_float(place.get("longitude"))
                if lat is not None and lon is not None:
                    resolved_name = str(place.get("name") or target_city)
                    resolved_region = str(place.get("admin1") or "")
                    resolved_country = str(place.get("country") or "")
                    with self._lock:
                        self._geo_cache[city_key] = (lat, lon, resolved_name, resolved_region, resolved_country)
                    return self.get_weather_by_coords(
                        lat=lat,
                        lon=lon,
                        city=resolved_name,
                        region=resolved_region,
                        country=resolved_country,
                        extra_cache_keys=(city_key,),
                    )
            geo_error = f"Cidade '{target_city}' não localizada no Open-Meteo"
        else:
            geo_error = f"Open-Meteo geocoding falhou ({geo_resp.error or 'sem resposta'})"

        # 2) Fallback automático para wttr.in direto pelo nome da cidade
        wttr_rep, wttr_err = self._fetch_wttr_fallback(query=target_city, city_label=target_city)
        if wttr_rep is not None:
            self._save_to_cache(wttr_rep, extra_keys=(city_key,))
            return wttr_rep, None

        # 3) Fallback terciário: último dado em cache persistido com timestamp claro
        reason = f"{geo_error}; {wttr_err or 'fallback indisponível'}"
        cached = self._get_cached_fallback((city_key,), failure_reason=reason)
        if cached is not None:
            return cached, None

        return None, f"Não foi possível obter clima para '{target_city}' nem recuperar cache anterior ({reason})."

    def get_weather_by_coords(
        self,
        lat: float,
        lon: float,
        city: str = "",
        region: str = "",
        country: str = "",
        extra_cache_keys: tuple[str, ...] = (),
    ) -> tuple[WeatherReport | None, str | None]:
        """Consulta clima atual por coordenadas (Open-Meteo -> wttr.in -> Cache persistido)."""
        target_label = city or self._default_city
        cache_keys = (
            self._cache_key(target_label, lat, lon),
            f"coords:{lat:.2f},{lon:.2f}",
            *extra_cache_keys,
        )

        # 1) Provedor primário: Open-Meteo com retry/backoff curto
        forecast_resp = self._get_json_with_backoff(
            self.FORECAST_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "current": (
                    "temperature_2m,relative_humidity_2m,apparent_temperature,"
                    "precipitation,cloud_cover,weather_code,wind_speed_10m,wind_gusts_10m"
                ),
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "forecast_days": 1,
                "timezone": "auto",
            },
        )
        primary_err = ""
        if forecast_resp.ok and isinstance(forecast_resp.data, dict):
            current = forecast_resp.data.get("current") or {}
            temp_c = _safe_float(current.get("temperature_2m")) if isinstance(current, dict) else None
            if temp_c is not None:
                daily = forecast_resp.data.get("daily") or {}
                max_list = daily.get("temperature_2m_max") or [] if isinstance(daily, dict) else []
                min_list = daily.get("temperature_2m_min") or [] if isinstance(daily, dict) else []
                rain_list = daily.get("precipitation_probability_max") or [] if isinstance(daily, dict) else []

                code = _safe_int(current.get("weather_code"))
                code_int = code if code is not None else -1
                condition = _WMO_DESCRIPTIONS_PT.get(code_int, f"Condição código {code_int}")

                report = WeatherReport(
                    city=target_label,
                    region=region,
                    country=country,
                    temperature_c=temp_c,
                    feels_like_c=_safe_float(current.get("apparent_temperature")),
                    humidity_pct=_safe_int(current.get("relative_humidity_2m")),
                    wind_kmh=_safe_float(current.get("wind_speed_10m")),
                    condition=condition,
                    source="Open-Meteo",
                    observed_at=str(current.get("time") or local_now().isoformat(timespec="minutes")),
                    precipitation_mm=_safe_float(current.get("precipitation")),
                    cloud_cover_pct=_safe_int(current.get("cloud_cover")),
                    wind_gusts_kmh=_safe_float(current.get("wind_gusts_kmh")),
                    lat=lat,
                    lon=lon,
                    temp_max_c=_safe_float(max_list[0]) if max_list else None,
                    temp_min_c=_safe_float(min_list[0]) if min_list else None,
                    rain_prob_pct=_safe_int(rain_list[0]) if rain_list else None,
                )
                self._save_to_cache(report, extra_keys=cache_keys)
                return report, None
            primary_err = f"Open-Meteo retornou dados incompletos para '{target_label}'"
        else:
            primary_err = f"Open-Meteo indisponível ({forecast_resp.error or 'sem resposta'})"

        # 2) Provedor reserva: wttr.in por coordenadas
        wttr_rep, wttr_err = self._fetch_wttr_fallback(
            query=f"{lat:.4f},{lon:.4f}",
            city_label=target_label,
            region=region,
            country=country,
            lat=lat,
            lon=lon,
        )
        if wttr_rep is not None:
            self._save_to_cache(wttr_rep, extra_keys=cache_keys)
            return wttr_rep, None

        # 3) Cache persistido em disco com timestamp explícito
        reason = f"{primary_err}; {wttr_err or 'fallback indisponível'}"
        cached = self._get_cached_fallback(cache_keys, failure_reason=reason)
        if cached is not None:
            return cached, None

        return None, f"Falha ao obter clima para '{target_label}' (sem cache anterior disponível): {reason}"
