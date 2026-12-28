"""Cliente HTTP resiliente baseado em stdlib com validação de esquema, limite de tamanho e retry."""

from __future__ import annotations

import http.client
import json
import logging
import time
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request

from core.security import validate_http_url

_RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024  # 8 MB anti-DoS


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Revalida cada salto de redirect HTTP contra esquemas perigosos e SSRF."""

    def __init__(self, block_private_ips: bool = True) -> None:
        self._block_private_ips = block_private_ips

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        ok, reason = validate_http_url(newurl, allow_http=True, block_private_ips=self._block_private_ips)
        if not ok:
            raise URLError(f"Redirect bloqueado: {reason}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass(frozen=True)
class HttpResponse:
    """Envelope padronizado de resposta HTTP."""

    ok: bool
    status_code: int | None = None
    data: Any = None
    text: str = ""
    error: str | None = None


class ResilientHttpClient:
    """Executa chamadas GET seguras sem derrubar o sistema em falhas de rede."""

    DEFAULT_HEADERS = {
        "User-Agent": "JARVIS-Personal-Assistant/5.0 (+local-python)",
        "Accept": "application/json, text/xml, application/xml, text/plain, */*",
    }

    def __init__(
        self,
        timeout_seconds: int = 8,
        retries: int = 1,
        max_bytes: int = _MAX_RESPONSE_BYTES,
        block_private_ips: bool = True,
    ) -> None:
        self._timeout = max(2, int(timeout_seconds))
        self._retries = max(0, min(3, int(retries)))
        self._max_bytes = max(1024, int(max_bytes))
        self._block_private_ips = bool(block_private_ips)
        self._opener = urllib.request.build_opener(_SafeRedirectHandler(block_private_ips=self._block_private_ips))
        self._logger = logging.getLogger("jarvis.sensors.http")

    def _build_url(self, url: str, params: dict[str, Any] | None = None) -> str:
        if not params:
            return url
        query = urlencode(params, doseq=True)
        separator = "&" if "?" in url else "?"
        return f"{url}{separator}{query}"

    def get_text(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        full_url = self._build_url(url, params)
        ok_url, reason = validate_http_url(full_url, allow_http=True, block_private_ips=self._block_private_ips)
        if not ok_url:
            return HttpResponse(ok=False, error=reason)

        req_headers = dict(self.DEFAULT_HEADERS)
        if headers:
            req_headers.update(headers)

        last_resp = HttpResponse(ok=False, error="Falha de rede desconhecida.")
        for attempt in range(self._retries + 1):
            request = Request(full_url, headers=req_headers, method="GET")
            try:
                with self._opener.open(request, timeout=self._timeout) as resp:  # noqa: S310 — URL+redirects validados
                    raw_bytes = resp.read(self._max_bytes + 1)
                    if len(raw_bytes) > self._max_bytes:
                        return HttpResponse(
                            ok=False,
                            status_code=getattr(resp, "status", 200),
                            error=f"Resposta excedeu limite de segurança ({self._max_bytes // (1024 * 1024)} MB).",
                        )
                    charset = resp.headers.get_content_charset() or "utf-8"
                    try:
                        body = raw_bytes.decode(charset, errors="replace")
                    except LookupError:
                        body = raw_bytes.decode("utf-8", errors="replace")
                    return HttpResponse(ok=True, status_code=getattr(resp, "status", 200), text=body)
            except HTTPError as exc:
                code = exc.code
                reason_txt = exc.reason
                try:
                    exc.close()
                except Exception:  # noqa: BLE001
                    pass
                self._logger.debug("HTTP %s em %s", code, full_url)
                last_resp = HttpResponse(ok=False, status_code=code, error=f"HTTP {code}: {reason_txt}")
                if code in _RETRYABLE_STATUS_CODES and attempt < self._retries:
                    time.sleep(0.35 * (attempt + 1))
                    continue
                return last_resp
            except URLError as exc:
                self._logger.debug("Falha de conexão em %s: %s", full_url, exc.reason)
                last_resp = HttpResponse(ok=False, error=f"Sem conexão ou host inacessível ({exc.reason}).")
            except TimeoutError:
                last_resp = HttpResponse(ok=False, error=f"Tempo limite excedido ({self._timeout}s).")
            except (http.client.HTTPException, LookupError, ValueError, OSError) as exc:
                last_resp = HttpResponse(ok=False, error=f"Erro de rede: {exc}")

            if attempt < self._retries:
                time.sleep(0.35 * (attempt + 1))
        return last_resp

    def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        resp = self.get_text(url, params=params, headers=headers)
        if not resp.ok:
            return resp
        try:
            parsed = json.loads(resp.text)
            return HttpResponse(
                ok=True,
                status_code=resp.status_code,
                data=parsed,
                text=resp.text,
            )
        except json.JSONDecodeError as exc:
            return HttpResponse(
                ok=False,
                status_code=resp.status_code,
                text=resp.text,
                error=f"Resposta JSON inválida: {exc}",
            )
