"""Tipos base, utilitários HTTP e rotacionador de chaves para o Cérebro Multi-LLM do JARVIS."""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.security import validate_http_url

HttpTransport = Callable[
    [str, dict[str, str], dict[str, Any], int],
    tuple[int, dict[str, Any], dict[str, str]],
]

StreamTransport = Callable[
    [str, dict[str, str], dict[str, Any], int],
    tuple[int, dict[str, str], Iterator[str]],
]

_THINKING_BLOCK_RE = re.compile(
    r"<(think|thinking|thought|reasoning)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_UNCLOSED_THINKING_RE = re.compile(
    r"<(think|thinking|thought|reasoning)\b[^>]*>.*\Z",
    re.IGNORECASE | re.DOTALL,
)
_STRAY_CLOSING_THINKING_RE = re.compile(
    r"</(?:think|thinking|thought|reasoning)\s*>",
    re.IGNORECASE,
)

_MODEL_ERROR_CODES = frozenset(
    {
        "model_decommissioned",
        "model_not_found",
        "not_found_error",
        "not_found",
    }
)
_MODEL_ERROR_PHRASES = (
    "has been decommissioned",
    "decommissioned",
    "model_decommissioned",
    "model_not_found",
    "model not found",
    "does not exist",
    "not found for api version",
    "is not supported for generatecontent",
    "unknown model",
    "no such model",
    "has been retired",
    "deprecated and no longer available",
)


def strip_model_reasoning(text: str) -> str:
    """Remove qualquer bloco de raciocínio interno (<think>/<thinking>/<thought>/<reasoning>)."""
    if not text:
        return ""
    cleaned = _THINKING_BLOCK_RE.sub("", text)
    cleaned = _UNCLOSED_THINKING_RE.sub("", cleaned)
    cleaned = _STRAY_CLOSING_THINKING_RE.sub("", cleaned)
    return cleaned.strip()


class ThinkingStreamFilter:
    """Filtro stateful de streaming SSE que impede vazamento de tags de raciocínio mesmo quebradas entre chunks."""

    _TAG_NAMES = ("think", "thinking", "thought", "reasoning")
    _OPEN_RE = re.compile(r"<(think|thinking|thought|reasoning)\b[^>]*>", re.IGNORECASE)

    def __init__(self) -> None:
        self._buf = ""
        self._inside_tag: str | None = None

    def feed(self, chunk: str) -> str:
        if not chunk:
            return ""
        self._buf += chunk
        out_parts: list[str] = []

        while self._buf:
            if self._inside_tag is not None:
                close_pat = re.compile(rf"</{self._inside_tag}\s*>", re.IGNORECASE)
                m_close = close_pat.search(self._buf)
                if m_close is not None:
                    self._buf = self._buf[m_close.end() :]
                    self._inside_tag = None
                    continue
                # Mantém apenas a cauda suficiente para reconhecer o fechamento dividido entre chunks
                keep = len(self._inside_tag) + 4
                if len(self._buf) > keep:
                    self._buf = self._buf[-keep:]
                break

            lt_pos = self._buf.find("<")
            if lt_pos == -1:
                out_parts.append(self._buf)
                self._buf = ""
                break

            if lt_pos > 0:
                out_parts.append(self._buf[:lt_pos])
                self._buf = self._buf[lt_pos:]

            # Verifica tag de fechamento solta (</think>)
            m_stray = _STRAY_CLOSING_THINKING_RE.match(self._buf)
            if m_stray is not None:
                self._buf = self._buf[m_stray.end() :]
                continue

            # Verifica tag de abertura completa (<think>, <thinking>, ...)
            m_open = self._OPEN_RE.match(self._buf)
            if m_open is not None:
                self._inside_tag = m_open.group(1).lower()
                self._buf = self._buf[m_open.end() :]
                continue

            # Se ainda não chegou '>', pode ser prefixo parcial de tag de raciocínio
            gt_pos = self._buf.find(">")
            if gt_pos == -1:
                low = self._buf.lower()
                is_prefix = any(
                    f"<{name}".startswith(low)
                    or low.startswith(f"<{name}")
                    or f"</{name}".startswith(low)
                    or low.startswith(f"</{name}")
                    for name in self._TAG_NAMES
                )
                if is_prefix and len(self._buf) < 32:
                    break
                out_parts.append(self._buf)
                self._buf = ""
                break

            # Tag comum (não é raciocínio): libera incluindo '>'
            out_parts.append(self._buf[: gt_pos + 1])
            self._buf = self._buf[gt_pos + 1 :]

        return "".join(out_parts)

    def flush(self) -> str:
        if self._inside_tag is not None:
            self._buf = ""
            return ""
        rem = strip_model_reasoning(self._buf)
        self._buf = ""
        return rem


def is_model_not_found_error(status_code: int, data: Any = None, error_text: str = "") -> bool:
    """Identifica se um erro HTTP do provedor indica modelo desligado, inexistente ou indisponível."""
    if status_code == 404:
        return True
    if status_code not in {400, 404, 410, 422}:
        return False

    codes: list[str] = []
    messages: list[str] = [error_text or ""]
    if isinstance(data, dict):
        err_obj = data.get("error")
        if isinstance(err_obj, dict):
            for k in ("code", "type", "status"):
                if err_obj.get(k):
                    codes.append(str(err_obj[k]).strip().lower())
            if err_obj.get("message"):
                messages.append(str(err_obj["message"]))
        elif isinstance(err_obj, str):
            messages.append(err_obj)
        if data.get("message"):
            messages.append(str(data["message"]))

    if any(c in _MODEL_ERROR_CODES for c in codes):
        return True

    combined = " ".join(messages).lower()
    if any(phrase in combined for phrase in _MODEL_ERROR_PHRASES):
        return True
    return False


def _default_http_stream(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: int,
) -> tuple[int, dict[str, str], Iterator[str]]:
    """Executa POST SSE via stdlib retornando (status, headers, iterador_de_linhas)."""
    ok_url, reason = validate_http_url(url, allow_http=True)
    if not ok_url:
        raise ConnectionError(reason)
    body = json.dumps(payload).encode("utf-8")
    req = Request(url, data=body, headers=headers, method="POST")
    try:
        resp = urlopen(req, timeout=timeout_seconds)  # noqa: S310
    except HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            resp_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
            code = int(exc.code)
        finally:
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
        return code, resp_headers, iter([raw] if raw else [])
    except URLError as exc:
        raise ConnectionError(f"Host inacessível ({exc.reason})") from exc

    resp_headers = {k: v for k, v in resp.headers.items()}
    status = int(getattr(resp, "status", 200))

    def _line_iter() -> Iterator[str]:
        try:
            for raw_line in resp:
                yield raw_line.decode("utf-8", errors="replace")
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass

    return status, resp_headers, _line_iter()


def mask_api_key(key: str) -> str:
    """Mascara uma chave de API para exibição segura em logs e diagnósticos."""
    cleaned = key.strip()
    if cleaned == "ollama-local":
        return "local"
    if len(cleaned) <= 8:
        return "***"
    return f"{cleaned[:4]}...{cleaned[-4:]}"


def _default_http_post(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: int,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    ok_url, reason = validate_http_url(url, allow_http=True)
    if not ok_url:
        raise ConnectionError(reason)
    body = json.dumps(payload).encode("utf-8")
    req = Request(url, data=body, headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout_seconds) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            resp_headers = {k: v for k, v in resp.headers.items()}
            return int(getattr(resp, "status", 200)), parsed, resp_headers
    except HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            resp_headers = {k: v for k, v in exc.headers.items()} if exc.headers else {}
            code = int(exc.code)
        finally:
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"error": {"message": raw[:200]}}
        return code, parsed, resp_headers
    except URLError as exc:
        raise ConnectionError(f"Host inacessível ({exc.reason})") from exc


def _parse_retry_after(headers: dict[str, str]) -> float | None:
    for k, v in headers.items():
        if k.lower() == "retry-after":
            try:
                return max(1.0, float(v.strip()))
            except ValueError:
                return None
    return None


@dataclass
class KeySlot:
    """Estado de saúde de uma chave de API na fila de rotação."""

    index: int
    secret: str
    masked: str
    cooldown_until: float = 0.0
    success_count: int = 0
    failure_count: int = 0
    last_error: str = ""


@dataclass(frozen=True)
class ToolCall:
    """Chamada de ferramenta solicitada pelo modelo LLM (Function Calling)."""

    id: str
    name: str
    arguments: dict[str, Any]
    thought_signature: str = ""


@dataclass(frozen=True)
class LLMMessage:
    role: str
    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str = ""
    name: str = ""


@dataclass(frozen=True)
class LLMResponse:
    success: bool
    content: str = ""
    model: str = ""
    provider: str = ""
    key_used: str = ""
    rotations: int = 0
    failovers: int = 0
    error: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    model_unavailable: bool = False
    warnings: tuple[str, ...] = ()


class LLMProvider(Protocol):
    provider_name: str

    def is_configured(self) -> bool: ...
    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse: ...
    def status_report(self) -> dict[str, Any]: ...


class APIKeyRotator:
    """Gerencia múltiplas chaves de API com round-robin e cooldown automático em erros/limites."""

    def __init__(
        self,
        api_keys: tuple[str, ...] | list[str],
        default_cooldown_seconds: int = 60,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._cooldown_default = max(5, int(default_cooldown_seconds))
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._cursor = 0
        self._slots: list[KeySlot] = [
            KeySlot(index=idx, secret=key.strip(), masked=mask_api_key(key))
            for idx, key in enumerate(api_keys)
            if key and key.strip()
        ]

    @property
    def total_keys(self) -> int:
        return len(self._slots)

    def has_keys(self) -> bool:
        return bool(self._slots)

    def acquire(self, excluded_indices: set[int] | None = None) -> KeySlot | None:
        excluded = excluded_indices or set()
        now = self._clock()
        with self._lock:
            if not self._slots:
                return None

            n = len(self._slots)
            for offset in range(n):
                idx = (self._cursor + offset) % n
                slot = self._slots[idx]
                if idx in excluded:
                    continue
                if slot.cooldown_until <= now:
                    self._cursor = (idx + 1) % n
                    return slot

            candidates = [s for s in self._slots if s.index not in excluded]
            if not candidates:
                return None
            best = min(candidates, key=lambda s: s.cooldown_until)
            self._cursor = (best.index + 1) % n
            return best

    def mark_success(self, slot_index: int) -> None:
        with self._lock:
            if 0 <= slot_index < len(self._slots):
                slot = self._slots[slot_index]
                slot.success_count += 1
                slot.cooldown_until = 0.0
                slot.last_error = ""

    def mark_failure(
        self,
        slot_index: int,
        reason: str,
        cooldown_seconds: float | None = None,
    ) -> None:
        now = self._clock()
        cd = self._cooldown_default if cooldown_seconds is None else max(1.0, float(cooldown_seconds))
        with self._lock:
            if 0 <= slot_index < len(self._slots):
                slot = self._slots[slot_index]
                slot.failure_count += 1
                slot.cooldown_until = now + cd
                slot.last_error = reason[:160]

    def status_report(self) -> dict[str, Any]:
        now = self._clock()
        with self._lock:
            healthy = sum(1 for s in self._slots if s.cooldown_until <= now)
            slots_info = [
                {
                    "index": s.index + 1,
                    "key": s.masked,
                    "status": "ativa" if s.cooldown_until <= now else f"cooldown ({int(s.cooldown_until - now)}s)",
                    "success": s.success_count,
                    "failures": s.failure_count,
                }
                for s in self._slots
            ]
        return {
            "total_keys": len(self._slots),
            "healthy_keys": healthy,
            "cooling_keys": len(self._slots) - healthy,
            "slots": slots_info,
        }
