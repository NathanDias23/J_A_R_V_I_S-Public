"""Cérebro LLM multi-provedor (Groq, Google Gemini, OpenRouter, Cerebras, Ollama) com rotação automática."""

from __future__ import annotations

import base64
import json
import logging
import re
import socket
import threading
import time
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlparse

from core.config import LLMConfig, get_default_model_id
from core.llm_context import (
    _COMPLEX_TASK_KEYWORDS as _COMPLEX_TASK_KEYWORDS,
)
from core.llm_context import (
    _DETAIL_REQUEST_KEYWORDS as _DETAIL_REQUEST_KEYWORDS,
)
from core.llm_context import (
    _PT_STOPWORDS as _PT_STOPWORDS,
)
from core.llm_context import (
    _TRUSTED_KB_SOURCES as _TRUSTED_KB_SOURCES,
)
from core.llm_context import (
    FastModelRouter,
    RouteDecision,
)
from core.llm_context import (
    build_second_brain_messages as build_second_brain_messages,
)
from core.llm_context import (
    classify_task_complexity as classify_task_complexity,
)
from core.llm_context import (
    invalidate_second_brain_cache as invalidate_second_brain_cache,
)
from core.llm_context import (
    wants_detailed_response as wants_detailed_response,
)
from core.llm_types import (
    APIKeyRotator,
    HttpTransport,
    LLMMessage,
    LLMProvider,
    LLMResponse,
    StreamTransport,
    ThinkingStreamFilter,
    ToolCall,
    _default_http_post,
    _default_http_stream,
    _parse_retry_after,
    is_model_not_found_error,
    strip_model_reasoning,
)
from core.llm_types import (
    KeySlot as KeySlot,
)
from core.llm_types import (
    mask_api_key as mask_api_key,
)
from core.security import redact_pii_and_secrets
from core.version import user_agent


def _is_loopback_base_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
        return host in {"127.0.0.1", "localhost", "::1"}
    except ValueError:
        return False


def _scrub_nested_pii(value: Any) -> Any:
    if isinstance(value, str):
        return redact_pii_and_secrets(value)
    if isinstance(value, dict):
        return {k: _scrub_nested_pii(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_nested_pii(v) for v in value]
    return value


def _scrub_messages_for_cloud(messages: list[LLMMessage]) -> list[LLMMessage]:
    """Aplica filtro de PII/segredos OWASP LLM02 em TODAS as mensagens antes de enviá-las à nuvem."""
    sanitized: list[LLMMessage] = []
    for m in messages:
        clean_tcs = tuple(
            ToolCall(
                id=tc.id,
                name=tc.name,
                arguments=_scrub_nested_pii(tc.arguments),
                thought_signature=tc.thought_signature,
            )
            for tc in m.tool_calls
        )
        sanitized.append(
            LLMMessage(
                role=m.role,
                content=redact_pii_and_secrets(m.content),
                tool_calls=clean_tcs,
                tool_call_id=m.tool_call_id,
                name=m.name,
            )
        )
    return sanitized


class OpenAICompatibleLLMClient:
    """Cliente compatível com APIs OpenAI (Groq, OpenRouter, Cerebras, Ollama local)."""

    def __init__(
        self,
        provider_name: str,
        model: str,
        base_url: str,
        api_keys: tuple[str, ...] | list[str],
        temperature: float = 0.4,
        max_tokens: int = 900,
        timeout_seconds: int = 25,
        key_cooldown_seconds: int = 60,
        extra_headers: dict[str, str] | None = None,
        transport: HttpTransport | None = None,
        stream_transport: StreamTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.provider_name = provider_name
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._timeout = max(5, int(timeout_seconds))
        self._cooldown = max(5, int(key_cooldown_seconds))
        self._extra_headers = dict(extra_headers or {})
        self._transport = transport or _default_http_post
        self._stream_transport = stream_transport
        self._logger = logging.getLogger(f"jarvis.core.llm.{provider_name}")
        self._rotator = APIKeyRotator(api_keys=api_keys, default_cooldown_seconds=self._cooldown, clock=clock)

    @property
    def rotator(self) -> APIKeyRotator:
        return self._rotator

    def is_configured(self) -> bool:
        return self._rotator.has_keys()

    def status_report(self) -> dict[str, Any]:
        rep = self._rotator.status_report()
        rep.update(
            {
                "provider": self.provider_name,
                "model": self._model,
                "base_url": self._base_url,
                "configured": self.is_configured(),
            }
        )
        return rep

    @staticmethod
    def _serialize_messages(messages: list[LLMMessage]) -> list[dict[str, Any]]:
        serialized: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "tool":
                serialized.append(
                    {
                        "role": "tool",
                        "tool_call_id": m.tool_call_id or "call_0",
                        "name": m.name or "tool",
                        "content": m.content,
                    }
                )
            elif m.role == "assistant" and m.tool_calls:
                serialized.append(
                    {
                        "role": "assistant",
                        "content": m.content or None,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in m.tool_calls
                        ],
                    }
                )
            else:
                serialized.append({"role": m.role, "content": m.content})
        return serialized

    @staticmethod
    def _flatten_tool_history(messages: list[LLMMessage]) -> list[dict[str, Any]]:
        """Achata histórico de tool calls para retry limpo quando o provedor recusa 'tools' (HTTP 400)."""
        flattened: list[dict[str, Any]] = []
        for m in messages:
            if m.role == "tool":
                flattened.append({"role": "user", "content": f"[Resultado {m.name or 'ferramenta'}]: {m.content[:1500]}"})
            elif m.role == "assistant" and m.tool_calls:
                calls_desc = ", ".join(f"{tc.name}({json.dumps(tc.arguments, ensure_ascii=False)})" for tc in m.tool_calls)
                prefix = f"{m.content}\n" if m.content else ""
                flattened.append({"role": "assistant", "content": f"{prefix}[Ferramentas acionadas: {calls_desc}]"})
            else:
                flattened.append({"role": m.role, "content": m.content})
        return flattened

    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        model_override: str | None = None,
        timeout_override: int | None = None,
        enable_thinking: bool = False,
    ) -> LLMResponse:
        if not self.is_configured():
            return LLMResponse(
                success=False,
                provider=self.provider_name,
                model=model_override or self._model,
                error=f"Provedor '{self.provider_name}' sem chave configurada.",
            )

        active_model = (model_override or self._model).strip() or self._model
        active_timeout = max(5, int(timeout_override)) if timeout_override is not None else self._timeout
        endpoint = f"{self._base_url}/chat/completions"
        outbound_messages = messages if _is_loopback_base_url(self._base_url) else _scrub_messages_for_cloud(messages)
        payload: dict[str, Any] = {
            "model": active_model,
            "messages": self._serialize_messages(outbound_messages),
            "temperature": self._temperature if temperature is None else temperature,
            "max_tokens": self._max_tokens if max_tokens is None else max_tokens,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        # Desativa raciocínio estendido por padrão em modelos de reasoning para respostas ultrarrápidas
        if not enable_thinking and any(tag in active_model.lower() for tag in ("gpt-oss", "r1", "qwq", "reasoning")):
            payload["reasoning_effort"] = "low"

        tried: set[int] = set()
        last_error = "Falha desconhecida ao consultar LLM."
        rotations = 0
        model_unavail = False

        for attempt in range(self._rotator.total_keys):
            slot = self._rotator.acquire(excluded_indices=tried)
            if slot is None:
                break
            tried.add(slot.index)
            if attempt > 0:
                rotations += 1

            headers = {
                "Authorization": f"Bearer {slot.secret}",
                "Content-Type": "application/json",
                "User-Agent": user_agent("Assistant"),
                **self._extra_headers,
            }
            try:
                status_code, data, resp_headers = self._transport(endpoint, headers, payload, active_timeout)
            except Exception as exc:  # noqa: BLE001
                last_error = f"Erro de rede ({self.provider_name}): {exc}"
                self._logger.warning("Falha na chave %s (%s). Rotacionando...", slot.masked, last_error)
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue

            if is_model_not_found_error(status_code, data):
                err_msg = ""
                if isinstance(data, dict) and isinstance(data.get("error"), dict):
                    err_msg = str(data["error"].get("message") or "")
                last_error = (
                    f"Modelo '{active_model}' indisponível/desligado em {self.provider_name} "
                    f"(HTTP {status_code}: {err_msg or 'model_not_found'})."
                )
                model_unavail = True
                break

            # Se o modelo recusar 'tools' ou 'reasoning_effort' (HTTP 400), tenta novamente limpo
            if status_code == 400 and (
                tools
                or "reasoning_effort" in payload
                or any(m.role == "tool" or m.tool_calls for m in messages)
            ):
                fallback_payload = {
                    k: v for k, v in payload.items() if k not in {"tools", "tool_choice", "reasoning_effort"}
                }
                fallback_payload["messages"] = self._flatten_tool_history(outbound_messages)
                try:
                    status_code, data, resp_headers = self._transport(
                        endpoint, headers, fallback_payload, active_timeout
                    )
                except Exception as exc:  # noqa: BLE001
                    last_error = f"Erro de rede ({self.provider_name}): {exc}"
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                    continue
                if is_model_not_found_error(status_code, data):
                    err_msg = ""
                    if isinstance(data, dict) and isinstance(data.get("error"), dict):
                        err_msg = str(data["error"].get("message") or "")
                    last_error = (
                        f"Modelo '{active_model}' indisponível/desligado em {self.provider_name} "
                        f"(HTTP {status_code}: {err_msg or 'model_not_found'})."
                    )
                    model_unavail = True
                    break

            if 200 <= status_code < 300:
                text, parsed_tools = self._extract_message_and_tools(data)
                if text or parsed_tools:
                    self._rotator.mark_success(slot.index)
                    return LLMResponse(
                        success=True,
                        content=text,
                        model=str(data.get("model") or active_model),
                        provider=self.provider_name,
                        key_used=slot.masked,
                        rotations=rotations,
                        tool_calls=parsed_tools,
                    )
                last_error = "Resposta vazia do provedor LLM."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=15)
                continue

            retry_after = _parse_retry_after(resp_headers)
            if status_code == 429:
                last_error = f"Limite de requisições atingido em {self.provider_name} (HTTP 429)."
                cd = retry_after or self._cooldown
                self._logger.warning("Rate limit na chave %s. Cooldown %ss e rotação.", slot.masked, cd)
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=cd)
                continue
            if status_code in {401, 403}:
                last_error = f"Chave rejeitada em {self.provider_name} (HTTP {status_code})."
                self._logger.warning("Chave %s inválida (HTTP %s). Rotacionando.", slot.masked, status_code)
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=3600)
                continue
            if status_code >= 500:
                last_error = f"Instabilidade temporária em {self.provider_name} (HTTP {status_code})."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=30)
                continue

            err_msg = ""
            if isinstance(data, dict) and isinstance(data.get("error"), dict):
                err_msg = str(data["error"].get("message") or "")
            last_error = f"Erro HTTP {status_code} ({self.provider_name}): {err_msg or 'requisição recusada.'}"
            break

        return LLMResponse(
            success=False,
            provider=self.provider_name,
            model=active_model,
            rotations=rotations,
            error=last_error,
            model_unavailable=model_unavail,
        )

    def chat_stream(
        self,
        messages: list[LLMMessage],
        on_delta: Callable[[str], None] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        model_override: str | None = None,
        timeout_override: int | None = None,
        enable_thinking: bool = False,
    ) -> LLMResponse:
        """Streaming SSE puro via stdlib (sem vazar raciocínio) com fallback limpo para modelo indisponível."""
        if not self.is_configured():
            return LLMResponse(
                success=False,
                provider=self.provider_name,
                model=model_override or self._model,
                error=f"Provedor '{self.provider_name}' sem chave configurada.",
            )
        # Se houver apenas transport síncrono customizado (sem stream_transport), delega preservando enable_thinking
        if self._stream_transport is None and self._transport is not _default_http_post:
            resp = self.chat(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=None,
                model_override=model_override,
                timeout_override=timeout_override,
                enable_thinking=enable_thinking,
            )
            if resp.success and resp.content and on_delta is not None:
                on_delta(resp.content)
            return resp

        active_model = (model_override or self._model).strip() or self._model
        active_timeout = max(5, int(timeout_override)) if timeout_override is not None else self._timeout
        eff_max_tokens = self._max_tokens if max_tokens is None else max_tokens
        if enable_thinking and any(tag in active_model.lower() for tag in ("gpt-oss", "r1", "reasoning", "qwq")) and eff_max_tokens < 900:
            eff_max_tokens = 900
        endpoint = f"{self._base_url}/chat/completions"
        outbound_messages = messages if _is_loopback_base_url(self._base_url) else _scrub_messages_for_cloud(messages)
        payload: dict[str, Any] = {
            "model": active_model,
            "messages": self._serialize_messages(outbound_messages),
            "temperature": self._temperature if temperature is None else temperature,
            "max_tokens": eff_max_tokens,
            "stream": True,
        }
        if not enable_thinking and any(tag in active_model.lower() for tag in ("gpt-oss", "r1", "qwq", "reasoning")):
            payload["reasoning_effort"] = "low"

        stream_fn = self._stream_transport or _default_http_stream
        tried: set[int] = set()
        last_error = "Falha no streaming LLM."
        rotations = 0
        model_unavail = False

        for attempt in range(self._rotator.total_keys):
            slot = self._rotator.acquire(excluded_indices=tried)
            if slot is None:
                break
            tried.add(slot.index)
            if attempt > 0:
                rotations += 1

            headers = {
                "Authorization": f"Bearer {slot.secret}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "User-Agent": user_agent("Assistant"),
                **self._extra_headers,
            }
            parts: list[str] = []
            resolved_model = active_model
            think_filter = ThinkingStreamFilter()
            try:
                status_code, resp_headers, line_iter = stream_fn(endpoint, headers, payload, active_timeout)
            except (URLError, OSError, TimeoutError, ConnectionError) as exc:
                last_error = f"Erro de rede stream ({self.provider_name}): {exc}"
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue

            if not (200 <= status_code < 300):
                raw_err = "".join(line_iter)
                try:
                    parsed_err: Any = json.loads(raw_err) if raw_err.strip() else {}
                except json.JSONDecodeError:
                    parsed_err = {"error": {"message": raw_err[:240]}}

                if is_model_not_found_error(status_code, parsed_err, raw_err):
                    err_msg = ""
                    if isinstance(parsed_err, dict) and isinstance(parsed_err.get("error"), dict):
                        err_msg = str(parsed_err["error"].get("message") or "")
                    last_error = (
                        f"Modelo '{active_model}' indisponível/desligado em {self.provider_name} "
                        f"(HTTP {status_code}: {err_msg or 'model_not_found'})."
                    )
                    model_unavail = True
                    break

                retry_after = _parse_retry_after(resp_headers)
                if status_code == 429:
                    last_error = f"Limite de requisições atingido em {self.provider_name} (HTTP 429)."
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=retry_after or self._cooldown)
                    continue
                if status_code in {401, 403}:
                    last_error = f"Chave rejeitada em {self.provider_name} (HTTP {status_code})."
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=3600)
                    continue
                if status_code >= 500:
                    last_error = f"Instabilidade temporária em {self.provider_name} (HTTP {status_code})."
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=30)
                    continue
                # Fallback síncrono apenas para HTTP 400 genérico (ex.: streaming recusado pelo modelo)
                return self.chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=None,
                    model_override=active_model,
                    timeout_override=active_timeout,
                    enable_thinking=enable_thinking,
                )

            try:
                for raw_line in line_iter:
                    line = raw_line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(chunk, dict):
                        if chunk.get("model"):
                            resolved_model = str(chunk["model"])
                        choices = chunk.get("choices") or []
                        if choices and isinstance(choices[0], dict):
                            delta = choices[0].get("delta") or {}
                            # Nunca lê delta.reasoning / delta.reasoning_content
                            content_delta = delta.get("content")
                            if isinstance(content_delta, str) and content_delta:
                                safe_delta = think_filter.feed(content_delta)
                                if safe_delta:
                                    parts.append(safe_delta)
                                    if on_delta is not None:
                                        try:
                                            on_delta(safe_delta)
                                        except Exception:  # noqa: BLE001
                                            pass
                tail = think_filter.flush()
                if tail:
                    parts.append(tail)
                    if on_delta is not None:
                        try:
                            on_delta(tail)
                        except Exception:  # noqa: BLE001
                            pass
            except (URLError, OSError, TimeoutError, ConnectionError) as exc:
                last_error = f"Erro de rede stream ({self.provider_name}): {exc}"
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue

            full_text = strip_model_reasoning("".join(parts))
            if full_text:
                self._rotator.mark_success(slot.index)
                return LLMResponse(
                    success=True,
                    content=full_text,
                    model=resolved_model,
                    provider=self.provider_name,
                    key_used=slot.masked,
                    rotations=rotations,
                )
            last_error = "Stream vazio do provedor LLM."
            self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=15)

        return LLMResponse(
            success=False,
            provider=self.provider_name,
            model=active_model,
            rotations=rotations,
            error=last_error,
            model_unavailable=model_unavail,
        )

    @staticmethod
    def _extract_message_and_tools(data: dict[str, Any]) -> tuple[str, tuple[ToolCall, ...]]:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return "", ()
        msg = choices[0].get("message")
        if not isinstance(msg, dict):
            return "", ()
        raw_content = msg.get("content")
        if isinstance(raw_content, list):
            text_parts = [
                str(b.get("text") or "")
                for b in raw_content
                if isinstance(b, dict) and str(b.get("type") or "text").lower() == "text"
            ]
            raw_text = "\n".join(p for p in text_parts if p)
        else:
            raw_text = str(raw_content or "")
        # Nunca expõe msg['reasoning'] / msg['reasoning_content'] nem tags <think>...</think>
        text = strip_model_reasoning(raw_text)
        raw_tcs = msg.get("tool_calls") or []
        calls: list[ToolCall] = []
        if isinstance(raw_tcs, list):
            for idx, tc in enumerate(raw_tcs):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                if not isinstance(fn, dict) or not fn.get("name"):
                    continue
                raw_args = fn.get("arguments")
                if isinstance(raw_args, dict):
                    args_dict = raw_args
                elif isinstance(raw_args, str) and raw_args.strip():
                    try:
                        parsed = json.loads(raw_args)
                        args_dict = parsed if isinstance(parsed, dict) else {}
                    except json.JSONDecodeError:
                        args_dict = {}
                else:
                    args_dict = {}
                calls.append(
                    ToolCall(
                        id=str(tc.get("id") or f"call_{idx}"),
                        name=str(fn["name"]).strip(),
                        arguments=args_dict,
                    )
                )
        return text, tuple(calls)


class GroqLLMClient(OpenAICompatibleLLMClient):
    """Especialização compatível para Groq (mantém retrocompatibilidade com assinatura via LLMConfig)."""

    def __init__(
        self,
        llm_config: LLMConfig,
        transport: HttpTransport | None = None,
        stream_transport: StreamTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        keys = list(llm_config.groq_api_keys)
        if not keys and llm_config.generic_api_key:
            keys = [llm_config.generic_api_key]
        super().__init__(
            provider_name="groq",
            model=llm_config.model,
            base_url=llm_config.base_url,
            api_keys=keys,
            temperature=llm_config.temperature,
            max_tokens=llm_config.max_tokens,
            timeout_seconds=llm_config.timeout_seconds,
            key_cooldown_seconds=llm_config.key_cooldown_seconds,
            transport=transport,
            stream_transport=stream_transport,
            clock=clock,
        )
        self._fast_model = (llm_config.fast_model or "").strip()

    @property
    def fast_model(self) -> str:
        return self._fast_model


class GeminiLLMClient:
    """Cliente nativo para Google Gemini API (Google AI Studio) com rotação automática de chaves."""

    provider_name = "gemini"
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_keys: tuple[str, ...] | list[str],
        model: str | None = None,
        deep_model: str | None = None,
        temperature: float = 0.4,
        max_tokens: int = 900,
        timeout_seconds: int = 25,
        key_cooldown_seconds: int = 60,
        transport: HttpTransport | None = None,
        stream_transport: StreamTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._model = (model or "").strip() or get_default_model_id("llm", "gemini_model")
        self._deep_model = (deep_model or "").strip() if deep_model is not None else ""
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._timeout = max(5, int(timeout_seconds))
        self._cooldown = max(5, int(key_cooldown_seconds))
        self._transport = transport or _default_http_post
        self._stream_transport = stream_transport
        self._logger = logging.getLogger("jarvis.core.llm.gemini")
        self._rotator = APIKeyRotator(api_keys=api_keys, default_cooldown_seconds=self._cooldown, clock=clock)

    @property
    def deep_model(self) -> str:
        return self._deep_model

    @staticmethod
    def _is_gemini_3_or_newer(model: str) -> bool:
        return bool(re.search(r"gemini-(?:[3-9]|\d{2,})(?:\.\d+)?", (model or "").strip().lower()))

    @staticmethod
    def _supports_minimal_thinking(model: str) -> bool:
        """Retorna True apenas para variantes Gemini 3 que aceitam thinkingLevel='minimal' (ex.: flash-lite e flash < 3.8)."""
        m = (model or "").strip().lower()
        if "flash-lite" in m:
            return True
        match = re.search(r"gemini-3(?:\.(\d+))?-flash(?:-|$)", m)
        if match is not None:
            minor = int(match.group(1)) if match.group(1) is not None else 0
            return minor < 8
        return False

    @classmethod
    def _build_thinking_config(cls, model: str, enable_thinking: bool) -> dict[str, Any] | None:
        """Monta thinkingConfig oficial: thinkingLevel no Gemini 3+ ('minimal' só onde aceito; caso contrário 'low')."""
        m = (model or "").strip().lower()
        if cls._is_gemini_3_or_newer(m):
            if enable_thinking:
                return {"thinkingLevel": "high"}
            level = "minimal" if cls._supports_minimal_thinking(m) else "low"
            return {"thinkingLevel": level}
        # Compatibilidade para modelos 2.5 legados se explicitamente configurados
        if not enable_thinking and "2.5" in m:
            return {"thinkingBudget": 0}
        return None

    @property
    def rotator(self) -> APIKeyRotator:
        return self._rotator

    def is_configured(self) -> bool:
        return self._rotator.has_keys()

    def status_report(self) -> dict[str, Any]:
        rep = self._rotator.status_report()
        rep.update(
            {
                "provider": self.provider_name,
                "model": self._model,
                "base_url": self.BASE_URL,
                "configured": self.is_configured(),
            }
        )
        return rep

    @staticmethod
    def _build_gemini_contents(
        messages: list[LLMMessage],
        flatten_tools: bool = False,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """Serializa histórico para Gemini respeitando thought_signature e agrupamento de functionResponse."""
        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        # Se alguma chamada de ferramenta veio de outro provedor (ex.: Groq) sem thought_signature,
        # achata chamadas/respostas em texto estruturado para evitar Gemini HTTP 400 thought_signature!
        has_unsigned_calls = any(
            m.role == "assistant" and m.tool_calls and any(not tc.thought_signature for tc in m.tool_calls)
            for m in messages
        )
        effective_flatten = flatten_tools or has_unsigned_calls

        i = 0
        n = len(messages)
        while i < n:
            msg = messages[i]
            if msg.role == "system":
                system_parts.append(msg.content)
                i += 1
                continue

            if effective_flatten:
                if msg.role == "tool":
                    text_part = f"[Resultado da ferramenta {msg.name or 'tool'}]: {msg.content[:1800]}"
                    if contents and contents[-1]["role"] == "user":
                        contents[-1]["parts"].append({"text": text_part})
                    else:
                        contents.append({"role": "user", "parts": [{"text": text_part}]})
                    i += 1
                    continue
                if msg.role == "assistant" and msg.tool_calls:
                    calls_txt = ", ".join(
                        f"{tc.name}({json.dumps(tc.arguments, ensure_ascii=False)})" for tc in msg.tool_calls
                    )
                    combined = f"{msg.content}\n[Ferramentas chamadas: {calls_txt}]".strip()
                    contents.append({"role": "model", "parts": [{"text": combined}]})
                    i += 1
                    continue

            if msg.role == "tool":
                # Agrupa todas as respostas de ferramenta consecutivas num único turno 'user' (contrato Gemini)
                tool_parts: list[dict[str, Any]] = []
                while i < n and messages[i].role == "tool":
                    tm = messages[i]
                    tool_parts.append(
                        {
                            "functionResponse": {
                                "name": tm.name or "tool",
                                "response": {"result": tm.content},
                            }
                        }
                    )
                    i += 1
                contents.append({"role": "user", "parts": tool_parts})
                continue

            if msg.role == "assistant" and msg.tool_calls:
                parts: list[dict[str, Any]] = []
                if msg.content:
                    parts.append({"text": msg.content})
                for tc in msg.tool_calls:
                    fc_part: dict[str, Any] = {"functionCall": {"name": tc.name, "args": tc.arguments}}
                    if tc.thought_signature:
                        fc_part["thoughtSignature"] = tc.thought_signature
                    parts.append(fc_part)
                contents.append({"role": "model", "parts": parts})
                i += 1
                continue

            role = "model" if msg.role == "assistant" else "user"
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].append({"text": msg.content})
            else:
                contents.append({"role": role, "parts": [{"text": msg.content}]})
            i += 1

        if not contents:
            contents.append({"role": "user", "parts": [{"text": "Olá"}]})
        return system_parts, contents

    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        enable_thinking: bool = False,
        model_override: str | None = None,
    ) -> LLMResponse:
        active_model = (model_override or self._model).strip() or self._model
        if not self.is_configured():
            return LLMResponse(
                success=False,
                provider=self.provider_name,
                model=active_model,
                error="Nenhuma chave GEMINI_API_KEYS configurada.",
            )

        outbound_messages = _scrub_messages_for_cloud(messages)
        system_parts, contents = self._build_gemini_contents(outbound_messages, flatten_tools=False)

        gen_cfg: dict[str, Any] = {
            "temperature": self._temperature if temperature is None else temperature,
            "maxOutputTokens": self._max_tokens if max_tokens is None else max_tokens,
        }
        thinking_cfg = self._build_thinking_config(active_model, enable_thinking=enable_thinking)
        if thinking_cfg:
            gen_cfg["thinkingConfig"] = thinking_cfg
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        if tools:
            declarations = [
                {
                    "name": t["function"]["name"],
                    "description": t["function"].get("description", ""),
                    "parameters": t["function"].get("parameters", {"type": "object", "properties": {}}),
                }
                for t in tools
                if isinstance(t, dict) and isinstance(t.get("function"), dict)
            ]
            if declarations:
                payload["tools"] = [{"functionDeclarations": declarations}]

        endpoint = f"{self.BASE_URL}/{active_model}:generateContent"
        tried: set[int] = set()
        last_error = "Falha ao consultar Google Gemini."
        rotations = 0
        model_unavail = False

        for attempt in range(self._rotator.total_keys):
            slot = self._rotator.acquire(excluded_indices=tried)
            if slot is None:
                break
            tried.add(slot.index)
            if attempt > 0:
                rotations += 1

            headers = {
                "x-goog-api-key": slot.secret,
                "Content-Type": "application/json",
                "User-Agent": user_agent("Assistant"),
            }
            try:
                status_code, data, resp_headers = self._transport(endpoint, headers, payload, self._timeout)
            except Exception as exc:  # noqa: BLE001
                last_error = f"Erro de rede (Gemini): {exc}"
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue

            if is_model_not_found_error(status_code, data):
                err_msg = ""
                if isinstance(data, dict) and isinstance(data.get("error"), dict):
                    err_msg = str(data["error"].get("message") or "")
                last_error = (
                    f"Modelo '{active_model}' indisponível/desligado em Gemini "
                    f"(HTTP {status_code}: {err_msg or 'model_not_found'})."
                )
                model_unavail = True
                break

            if status_code == 400 and (
                "tools" in payload
                or "thinkingConfig" in payload.get("generationConfig", {})
                or any(m.role == "tool" or m.tool_calls for m in messages)
            ):
                _sp, flat_contents = self._build_gemini_contents(outbound_messages, flatten_tools=True)
                fallback_payload = {k: v for k, v in payload.items() if k != "tools"}
                fallback_gen = dict(payload.get("generationConfig") or {})
                fallback_gen.pop("thinkingConfig", None)
                fallback_payload["generationConfig"] = fallback_gen
                fallback_payload["contents"] = flat_contents
                try:
                    status_code, data, resp_headers = self._transport(
                        endpoint, headers, fallback_payload, self._timeout
                    )
                except Exception as exc:  # noqa: BLE001
                    last_error = f"Erro de rede (Gemini): {exc}"
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                    continue
                if is_model_not_found_error(status_code, data):
                    err_msg = ""
                    if isinstance(data, dict) and isinstance(data.get("error"), dict):
                        err_msg = str(data["error"].get("message") or "")
                    last_error = (
                        f"Modelo '{active_model}' indisponível/desligado em Gemini "
                        f"(HTTP {status_code}: {err_msg or 'model_not_found'})."
                    )
                    model_unavail = True
                    break

            if 200 <= status_code < 300:
                text, parsed_tools = self._extract_gemini_text_and_tools(data)
                if text or parsed_tools:
                    self._rotator.mark_success(slot.index)
                    return LLMResponse(
                        success=True,
                        content=text,
                        model=active_model,
                        provider=self.provider_name,
                        key_used=slot.masked,
                        rotations=rotations,
                        tool_calls=parsed_tools,
                    )
                last_error = "Gemini retornou resposta vazia."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=15)
                continue

            retry_after = _parse_retry_after(resp_headers)
            if status_code == 429:
                last_error = "Limite gratuito do Google Gemini atingido (HTTP 429)."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=retry_after or self._cooldown)
                continue
            if status_code in {400, 401, 403}:
                err_msg = ""
                if isinstance(data, dict) and isinstance(data.get("error"), dict):
                    err_msg = str(data["error"].get("message") or "")
                last_error = f"Gemini HTTP {status_code}: {err_msg or 'chave ou requisição inválida.'}"
                if status_code in {401, 403}:
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=3600)
                    continue
                break
            if status_code >= 500:
                last_error = f"Instabilidade temporária no Gemini (HTTP {status_code})."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=30)
                continue

            err_msg = ""
            if isinstance(data, dict) and isinstance(data.get("error"), dict):
                err_msg = str(data["error"].get("message") or "")
            last_error = f"Gemini HTTP {status_code}: {err_msg or 'requisição recusada.'}"
            break

        return LLMResponse(
            success=False,
            provider=self.provider_name,
            model=active_model,
            rotations=rotations,
            error=last_error,
            model_unavailable=model_unavail,
        )

    def chat_stream(
        self,
        messages: list[LLMMessage],
        on_delta: Callable[[str], None] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        enable_thinking: bool = False,
        model_override: str | None = None,
    ) -> LLMResponse:
        """Streaming SSE nativo do Google Gemini (`:streamGenerateContent?alt=sse`) sem vazar pensamentos."""
        active_model = (model_override or self._model).strip() or self._model
        if not self.is_configured():
            return LLMResponse(
                success=False,
                provider=self.provider_name,
                model=active_model,
                error="Nenhuma chave GEMINI_API_KEYS configurada.",
            )
        if self._stream_transport is None and self._transport is not _default_http_post:
            resp = self.chat(
                messages,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=None,
                enable_thinking=enable_thinking,
                model_override=active_model,
            )
            if resp.success and resp.content and on_delta is not None:
                on_delta(resp.content)
            return resp

        outbound_messages = _scrub_messages_for_cloud(messages)
        system_parts, contents = self._build_gemini_contents(outbound_messages, flatten_tools=True)
        gen_cfg: dict[str, Any] = {
            "temperature": self._temperature if temperature is None else temperature,
            "maxOutputTokens": self._max_tokens if max_tokens is None else max_tokens,
        }
        thinking_cfg = self._build_thinking_config(active_model, enable_thinking=enable_thinking)
        if thinking_cfg:
            gen_cfg["thinkingConfig"] = thinking_cfg
        payload: dict[str, Any] = {
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

        endpoint = f"{self.BASE_URL}/{active_model}:streamGenerateContent?alt=sse"
        stream_fn = self._stream_transport or _default_http_stream
        tried: set[int] = set()
        last_error = "Falha no streaming Gemini."
        rotations = 0
        model_unavail = False

        for attempt in range(self._rotator.total_keys):
            slot = self._rotator.acquire(excluded_indices=tried)
            if slot is None:
                break
            tried.add(slot.index)
            if attempt > 0:
                rotations += 1

            headers = {
                "x-goog-api-key": slot.secret,
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "User-Agent": user_agent("Assistant"),
            }
            parts: list[str] = []
            think_filter = ThinkingStreamFilter()
            try:
                status_code, resp_headers, line_iter = stream_fn(endpoint, headers, payload, self._timeout)
            except (URLError, OSError, TimeoutError, ConnectionError) as exc:
                last_error = f"Erro de rede stream Gemini: {exc}"
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue

            if not (200 <= status_code < 300):
                raw_err = "".join(line_iter)
                try:
                    parsed_err: Any = json.loads(raw_err) if raw_err.strip() else {}
                except json.JSONDecodeError:
                    parsed_err = {"error": {"message": raw_err[:240]}}
                if is_model_not_found_error(status_code, parsed_err, raw_err):
                    err_msg = ""
                    if isinstance(parsed_err, dict) and isinstance(parsed_err.get("error"), dict):
                        err_msg = str(parsed_err["error"].get("message") or "")
                    last_error = (
                        f"Modelo '{active_model}' indisponível/desligado em Gemini "
                        f"(HTTP {status_code}: {err_msg or 'model_not_found'})."
                    )
                    model_unavail = True
                    break
                retry_after = _parse_retry_after(resp_headers)
                if status_code == 429:
                    last_error = "Limite gratuito do Google Gemini atingido (HTTP 429)."
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=retry_after or self._cooldown)
                    continue
                if status_code in {401, 403}:
                    last_error = f"Gemini HTTP {status_code}: chave rejeitada."
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=3600)
                    continue
                if status_code >= 500:
                    last_error = f"Instabilidade temporária no Gemini (HTTP {status_code})."
                    self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=30)
                    continue
                return self.chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=None,
                    enable_thinking=enable_thinking,
                    model_override=active_model,
                )

            try:
                for raw_line in line_iter:
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    text_piece, _ = self._extract_gemini_text_and_tools(chunk, strip_reasoning=False)
                    if text_piece:
                        safe_piece = think_filter.feed(text_piece)
                        if safe_piece:
                            parts.append(safe_piece)
                            if on_delta is not None:
                                try:
                                    on_delta(safe_piece)
                                except Exception:  # noqa: BLE001
                                    pass
                tail = think_filter.flush()
                if tail:
                    parts.append(tail)
                    if on_delta is not None:
                        try:
                            on_delta(tail)
                        except Exception:  # noqa: BLE001
                            pass
            except (URLError, OSError, TimeoutError, ConnectionError) as exc:
                last_error = f"Erro de rede stream Gemini: {exc}"
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue

            full_text = strip_model_reasoning("".join(parts))
            if full_text:
                self._rotator.mark_success(slot.index)
                return LLMResponse(
                    success=True,
                    content=full_text,
                    model=active_model,
                    provider=self.provider_name,
                    key_used=slot.masked,
                    rotations=rotations,
                )
            last_error = "Stream Gemini vazio."
            self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=15)

        return LLMResponse(
            success=False,
            provider=self.provider_name,
            model=active_model,
            rotations=rotations,
            error=last_error,
            model_unavailable=model_unavail,
        )

    @staticmethod
    def _extract_gemini_text_and_tools(
        data: dict[str, Any],
        *,
        strip_reasoning: bool = True,
    ) -> tuple[str, tuple[ToolCall, ...]]:
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
            return "", ()
        content = candidates[0].get("content")
        if not isinstance(content, dict):
            return "", ()
        parts = content.get("parts") or []
        texts: list[str] = []
        calls: list[ToolCall] = []
        for idx, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            if part.get("text") and not part.get("thought"):
                texts.append(str(part["text"]))
            fc = part.get("functionCall")
            if isinstance(fc, dict) and fc.get("name"):
                args = fc.get("args")
                sig = str(part.get("thoughtSignature") or part.get("thought_signature") or "")
                calls.append(
                    ToolCall(
                        id=f"gemini_call_{idx}",
                        name=str(fc["name"]).strip(),
                        arguments=args if isinstance(args, dict) else {},
                        thought_signature=sig,
                    )
                )
        raw_joined = "\n".join(texts)
        cleaned = strip_model_reasoning(raw_joined) if strip_reasoning else raw_joined
        return cleaned, tuple(calls)

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        mime_type: str = "image/jpeg",
        max_tokens: int = 550,
    ) -> LLMResponse:
        """Análise multimodal nativa via Google Gemini Vision (inlineData base64)."""
        if not self.is_configured():
            return LLMResponse(
                success=False,
                provider=self.provider_name,
                model=self._model,
                error="Nenhuma chave GEMINI_API_KEYS configurada para visão multimodal.",
            )
        b64_img = base64.b64encode(image_bytes).decode("ascii")
        safe_prompt = redact_pii_and_secrets(prompt)
        payload: dict[str, Any] = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": safe_prompt},
                        {"inlineData": {"mimeType": mime_type, "data": b64_img}},
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.25,
                "maxOutputTokens": max_tokens,
            },
        }
        endpoint = f"{self.BASE_URL}/{self._model}:generateContent"
        tried: set[int] = set()
        last_error = "Falha na análise visual Gemini."
        rotations = 0
        for attempt in range(self._rotator.total_keys):
            slot = self._rotator.acquire(excluded_indices=tried)
            if slot is None:
                break
            tried.add(slot.index)
            if attempt > 0:
                rotations += 1
            headers = {
                "x-goog-api-key": slot.secret,
                "Content-Type": "application/json",
                "User-Agent": user_agent("Assistant"),
            }
            try:
                status_code, data, resp_headers = self._transport(endpoint, headers, payload, max(self._timeout, 30))
            except Exception as exc:  # noqa: BLE001
                last_error = f"Erro de rede (Gemini Vision): {exc}"
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue
            if 200 <= status_code < 300:
                text, _ = self._extract_gemini_text_and_tools(data)
                if text:
                    self._rotator.mark_success(slot.index)
                    return LLMResponse(
                        success=True,
                        content=text,
                        model=self._model,
                        provider=f"{self.provider_name}_vision",
                        key_used=slot.masked,
                        rotations=rotations,
                    )
                last_error = "Gemini Vision retornou resposta vazia."
                continue
            retry_after = _parse_retry_after(resp_headers)
            if status_code == 429:
                last_error = "Limite gratuito do Gemini Vision atingido (HTTP 429)."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=retry_after or self._cooldown)
                continue
            if status_code in {401, 403}:
                last_error = f"Gemini Vision HTTP {status_code}: chave rejeitada."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=3600)
                continue
            err_msg = ""
            if isinstance(data, dict) and isinstance(data.get("error"), dict):
                err_msg = str(data["error"].get("message") or "")
            last_error = f"Gemini Vision HTTP {status_code}: {err_msg or 'erro na análise de imagem.'}"
            break
        return LLMResponse(
            success=False,
            provider=f"{self.provider_name}_vision",
            model=self._model,
            rotations=rotations,
            error=last_error,
        )


class AnthropicLLMClient:
    """Cliente nativo para Anthropic Claude Messages API (zero thinking por padrão)."""

    provider_name = "claude"

    def __init__(
        self,
        api_keys: tuple[str, ...] | list[str],
        model: str | None = None,
        base_url: str = "https://api.anthropic.com/v1",
        temperature: float = 0.35,
        max_tokens: int = 900,
        timeout_seconds: int = 20,
        key_cooldown_seconds: int = 60,
        transport: HttpTransport | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._model = (model or "").strip() or get_default_model_id("llm", "claude_model")
        self._base_url = base_url.rstrip("/")
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._timeout = max(5, int(timeout_seconds))
        self._cooldown = max(5, int(key_cooldown_seconds))
        self._transport = transport or _default_http_post
        self._rotator = APIKeyRotator(api_keys=api_keys, default_cooldown_seconds=self._cooldown, clock=clock)

    @property
    def rotator(self) -> APIKeyRotator:
        return self._rotator

    def is_configured(self) -> bool:
        return self._rotator.has_keys()

    def status_report(self) -> dict[str, Any]:
        rep = self._rotator.status_report()
        rep.update(
            {
                "provider": self.provider_name,
                "model": self._model,
                "base_url": self._base_url,
                "configured": self.is_configured(),
            }
        )
        return rep

    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        enable_thinking: bool = False,
    ) -> LLMResponse:
        _ = tools  # Claude usa o formato Messages limpo; tool-calling usa provedor principal ou flatten
        if not self.is_configured():
            return LLMResponse(
                success=False,
                provider=self.provider_name,
                model=self._model,
                error="Nenhuma chave ANTHROPIC_API_KEY / CLAUDE_API_KEYS configurada.",
            )
        outbound_messages = _scrub_messages_for_cloud(messages)
        system_parts: list[str] = []
        chat_msgs: list[dict[str, str]] = []
        for m in outbound_messages:
            if m.role == "system":
                system_parts.append(m.content)
            elif m.role == "tool":
                chat_msgs.append({"role": "user", "content": f"[Resultado {m.name or 'tool'}]: {m.content[:1500]}"})
            else:
                role = "assistant" if m.role == "assistant" else "user"
                if chat_msgs and chat_msgs[-1]["role"] == role:
                    chat_msgs[-1]["content"] += "\n" + m.content
                else:
                    chat_msgs.append({"role": role, "content": m.content})
        if not chat_msgs or chat_msgs[0]["role"] != "user":
            chat_msgs.insert(0, {"role": "user", "content": "Olá"})

        eff_max = self._max_tokens if max_tokens is None else max_tokens
        payload: dict[str, Any] = {
            "model": self._model,
            "max_tokens": eff_max,
            "messages": chat_msgs,
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if enable_thinking and eff_max >= 1200:
            payload["thinking"] = {"type": "enabled", "budget_tokens": 512}
        else:
            payload["temperature"] = self._temperature if temperature is None else temperature

        endpoint = f"{self._base_url}/messages"
        tried: set[int] = set()
        last_error = "Falha ao consultar Anthropic Claude."
        rotations = 0
        model_unavail = False
        for attempt in range(self._rotator.total_keys):
            slot = self._rotator.acquire(excluded_indices=tried)
            if slot is None:
                break
            tried.add(slot.index)
            if attempt > 0:
                rotations += 1
            headers = {
                "x-api-key": slot.secret,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
                "User-Agent": user_agent("Assistant"),
            }
            try:
                status_code, data, resp_headers = self._transport(endpoint, headers, payload, self._timeout)
            except Exception as exc:  # noqa: BLE001
                last_error = f"Erro de rede (Claude): {exc}"
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=20)
                continue
            if 200 <= status_code < 300 and isinstance(data, dict):
                blocks = data.get("content") or []
                texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
                joined = strip_model_reasoning("\n".join(t for t in texts if t))
                if joined:
                    self._rotator.mark_success(slot.index)
                    return LLMResponse(
                        success=True,
                        content=joined,
                        model=str(data.get("model") or self._model),
                        provider=self.provider_name,
                        key_used=slot.masked,
                        rotations=rotations,
                    )
            if is_model_not_found_error(status_code, data):
                err_msg = ""
                if isinstance(data, dict) and isinstance(data.get("error"), dict):
                    err_msg = str(data["error"].get("message") or "")
                last_error = (
                    f"Modelo '{self._model}' indisponível/desligado em Claude "
                    f"(HTTP {status_code}: {err_msg or 'model_not_found'})."
                )
                model_unavail = True
                break
            retry_after = _parse_retry_after(resp_headers)
            if status_code == 429:
                last_error = "Rate limit Anthropic Claude (HTTP 429)."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=retry_after or self._cooldown)
                continue
            if status_code in {401, 403}:
                last_error = f"Claude HTTP {status_code}: chave rejeitada."
                self._rotator.mark_failure(slot.index, last_error, cooldown_seconds=3600)
                continue
            last_error = f"Claude HTTP {status_code}."
            break
        return LLMResponse(
            success=False,
            provider=self.provider_name,
            model=self._model,
            rotations=rotations,
            error=last_error,
            model_unavailable=model_unavail,
        )


def _probe_tcp_endpoint(base_url: str, timeout_seconds: float = 0.35) -> bool:
    """Verifica rapidamente via TCP se um endpoint local (ex.: Ollama 127.0.0.1:11434) está ouvindo."""
    try:
        parsed = urlparse(base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout_seconds):
            return True
    except OSError:
        return False


class MultiProviderLLMRouter:
    """Pool inteligente multi-provedor + Modo Local-First / Economia de Cota (estilo OpenJarvis)."""

    VALID_LOCAL_MODES = ("off", "auto", "eco", "local_first", "local_only")

    def __init__(
        self,
        llm_config: LLMConfig,
        providers: list[LLMProvider] | None = None,
        transport: HttpTransport | None = None,
        stream_transport: StreamTransport | None = None,
        clock: Callable[[], float] | None = None,
        local_probe: Callable[[str], bool] | None = None,
    ) -> None:
        self._config = llm_config
        self._clock = clock or time.monotonic
        self._logger = logging.getLogger("jarvis.core.llm.router")
        self._groq_rotator: APIKeyRotator | None = None
        self._local_probe = local_probe or _probe_tcp_endpoint
        self._local_probe_cache: tuple[float, bool] | None = None
        self._stats_lock = threading.Lock()
        self._local_first_mode = (
            llm_config.local_first_mode
            if llm_config.local_first_mode in self.VALID_LOCAL_MODES
            else "auto"
        )
        self._cloud_calls = 0
        self._local_calls = 0
        self._cloud_quota_saved = 0
        self._deep_mode = bool(getattr(llm_config, "thinking_enabled_by_default", False))
        self._last_route_decision: RouteDecision | None = None

        self._custom_providers_injected = providers is not None
        if providers is not None:
            self._providers = providers
        else:
            self._providers = self._build_providers(
                llm_config,
                transport=transport,
                stream_transport=stream_transport,
                clock=clock,
            )

        self._local_client = OpenAICompatibleLLMClient(
            provider_name="ollama_local",
            model=llm_config.local_ollama_model,
            base_url=llm_config.local_ollama_base_url,
            api_keys=("ollama-local",),
            temperature=llm_config.temperature,
            max_tokens=llm_config.max_tokens,
            timeout_seconds=min(llm_config.timeout_seconds, 20),
            key_cooldown_seconds=15,
            transport=transport,
            stream_transport=stream_transport,
            clock=clock,
        )

    def _build_providers(
        self,
        cfg: LLMConfig,
        transport: HttpTransport | None,
        stream_transport: StreamTransport | None,
        clock: Callable[[], float] | None,
    ) -> list[LLMProvider]:
        built: list[LLMProvider] = []
        builders: dict[str, Callable[[], LLMProvider | None]] = {
            "groq": lambda: self._make_groq(cfg, transport, stream_transport, clock),
            "gemini": lambda: (
                GeminiLLMClient(
                    api_keys=cfg.gemini_api_keys,
                    model=cfg.gemini_model,
                    deep_model=getattr(cfg, "gemini_deep_model", ""),
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout_seconds=cfg.timeout_seconds,
                    key_cooldown_seconds=cfg.key_cooldown_seconds,
                    transport=transport,
                    stream_transport=stream_transport,
                    clock=clock,
                )
                if cfg.gemini_api_keys
                else None
            ),
            "nvidia": lambda: (
                OpenAICompatibleLLMClient(
                    provider_name="nvidia",
                    model=cfg.nvidia_model,
                    base_url=cfg.nvidia_base_url,
                    api_keys=cfg.nvidia_api_keys,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout_seconds=cfg.timeout_seconds,
                    key_cooldown_seconds=cfg.key_cooldown_seconds,
                    transport=transport,
                    stream_transport=stream_transport,
                    clock=clock,
                )
                if cfg.nvidia_api_keys
                else None
            ),
            "claude": lambda: (
                AnthropicLLMClient(
                    api_keys=cfg.claude_api_keys,
                    model=cfg.claude_model,
                    base_url=cfg.claude_base_url,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout_seconds=cfg.timeout_seconds,
                    key_cooldown_seconds=cfg.key_cooldown_seconds,
                    transport=transport,
                    clock=clock,
                )
                if cfg.claude_api_keys
                else None
            ),
            "openai": lambda: (
                OpenAICompatibleLLMClient(
                    provider_name="openai",
                    model=cfg.openai_model,
                    base_url=cfg.openai_base_url,
                    api_keys=cfg.openai_api_keys,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout_seconds=cfg.timeout_seconds,
                    key_cooldown_seconds=cfg.key_cooldown_seconds,
                    transport=transport,
                    stream_transport=stream_transport,
                    clock=clock,
                )
                if cfg.openai_api_keys
                else None
            ),
            "openrouter": lambda: (
                OpenAICompatibleLLMClient(
                    provider_name="openrouter",
                    model=cfg.openrouter_model,
                    base_url=cfg.openrouter_base_url,
                    api_keys=cfg.openrouter_api_keys,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout_seconds=cfg.timeout_seconds,
                    key_cooldown_seconds=cfg.key_cooldown_seconds,
                    extra_headers={"HTTP-Referer": "http://localhost/jarvis", "X-Title": "JARVIS Assistant"},
                    transport=transport,
                    stream_transport=stream_transport,
                    clock=clock,
                )
                if cfg.openrouter_api_keys
                else None
            ),
            "cerebras": lambda: (
                OpenAICompatibleLLMClient(
                    provider_name="cerebras",
                    model=cfg.cerebras_model,
                    base_url=cfg.cerebras_base_url,
                    api_keys=cfg.cerebras_api_keys,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout_seconds=cfg.timeout_seconds,
                    key_cooldown_seconds=cfg.key_cooldown_seconds,
                    transport=transport,
                    stream_transport=stream_transport,
                    clock=clock,
                )
                if cfg.cerebras_api_keys
                else None
            ),
            "ollama": lambda: (
                OpenAICompatibleLLMClient(
                    provider_name="ollama",
                    model=cfg.ollama_model,
                    base_url=cfg.ollama_base_url,
                    api_keys=cfg.ollama_api_keys if cfg.ollama_api_keys else ("ollama-local",),
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout_seconds=cfg.timeout_seconds,
                    key_cooldown_seconds=15,
                    transport=transport,
                    stream_transport=stream_transport,
                    clock=clock,
                )
                if cfg.ollama_enabled
                else None
            ),
        }

        seen: set[str] = set()
        for name in cfg.provider_order:
            key = name.strip().lower()
            if key in seen or key not in builders:
                continue
            seen.add(key)
            client = builders[key]()
            if client is not None and client.is_configured():
                built.append(client)
        # Se NVIDIA_API_KEY foi configurada mas 'nvidia' não estava no provider_order customizado, inclui no fim
        if "nvidia" not in seen and cfg.nvidia_api_keys:
            nv_client = builders["nvidia"]()
            if nv_client is not None and nv_client.is_configured():
                built.append(nv_client)
        return built

    def _make_groq(
        self,
        cfg: LLMConfig,
        transport: HttpTransport | None,
        stream_transport: StreamTransport | None,
        clock: Callable[[], float] | None,
    ) -> GroqLLMClient | None:
        client = GroqLLMClient(cfg, transport=transport, stream_transport=stream_transport, clock=clock)
        if client.is_configured():
            self._groq_rotator = client.rotator
            return client
        return None

    @property
    def groq_rotator(self) -> APIKeyRotator | None:
        return self._groq_rotator

    @property
    def local_first_mode(self) -> str:
        return self._local_first_mode

    @property
    def deep_mode(self) -> bool:
        return self._deep_mode

    def set_deep_mode(self, enabled: bool) -> tuple[bool, str]:
        """Ativa/desativa o Modo Sagaz/Profundo (thinking/reasoning estendido)."""
        self._deep_mode = bool(enabled)
        msg = (
            "Modo Sagaz/Profundo ATIVADO: raciocínio estendido e análise crítica habilitados."
            if self._deep_mode
            else "Modo Rápido ATIVADO: zero thinking por padrão para respostas diretas de baixa latência."
        )
        return True, msg

    def route_request(
        self,
        messages: list[LLMMessage],
        *,
        voice_mode: bool = False,
        force_deep: bool | None = None,
    ) -> RouteDecision:
        """Executa o roteador determinístico local para escolher tier e thinking."""
        decision = FastModelRouter.decide(
            messages,
            voice_mode=voice_mode,
            force_deep=self._deep_mode if force_deep is None else bool(force_deep),
            thinking_default=bool(getattr(self._config, "thinking_enabled_by_default", False)),
            concise_max_tokens=self._config.concise_max_tokens,
            deep_max_tokens=self._config.max_tokens,
        )
        self._last_route_decision = decision
        return decision

    def set_local_first_mode(self, mode: str) -> tuple[bool, str]:
        """Alterna em tempo de execução a política de roteamento local vs nuvem."""
        aliases = {
            "off": "off",
            "nuvem": "off",
            "cloud": "off",
            "cloud_only": "off",
            "auto": "auto",
            "hibrido": "eco",
            "eco": "eco",
            "economico": "eco",
            "econômico": "eco",
            "local_first": "local_first",
            "local-first": "local_first",
            "local": "local_first",
            "local_only": "local_only",
            "offline": "local_only",
        }
        resolved = aliases.get(mode.strip().lower())
        if resolved is None:
            return False, "Modo LLM inválido. Use: 'auto', 'eco', 'local', 'offline' ou 'nuvem'."
        self._local_first_mode = resolved
        self._local_probe_cache = None
        reachable = self.is_local_reachable(force=True)
        local_hint = (
            f"Ollama local acessível ({self._config.local_ollama_model})."
            if reachable
            else f"Ollama local offline em {self._config.local_ollama_base_url} (fallback automático para nuvem ativo, exceto em local_only)."
        )
        return True, f"Modo de roteamento LLM definido para '{resolved}'. {local_hint}"

    def is_local_reachable(self, force: bool = False) -> bool:
        """Verifica com cache curto (20s) se o Ollama local está ativo para evitar latência."""
        if self._local_first_mode == "off":
            return False
        now = self._clock()
        if not force and self._local_probe_cache is not None:
            ts, cached = self._local_probe_cache
            if (now - ts) < 20.0:
                return cached
        ok = bool(self._local_probe(self._config.local_ollama_base_url))
        self._local_probe_cache = (now, ok)
        return ok

    def is_configured(self) -> bool:
        if any(p.is_configured() for p in self._providers):
            return True
        return self._local_first_mode != "off" and self.is_local_reachable()

    def _try_local(
        self,
        messages: list[LLMMessage],
        temperature: float | None,
        max_tokens: int | None,
        count_as_quota_saved: bool = False,
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMResponse | None:
        if not self.is_local_reachable():
            return None
        resp = self._local_client.chat(messages, temperature=temperature, max_tokens=max_tokens, tools=tools)
        if resp.success:
            with self._stats_lock:
                self._local_calls += 1
                if count_as_quota_saved:
                    self._cloud_quota_saved += 1
            return resp
        # Marca probe como offline para não insistir imediatamente
        self._local_probe_cache = (self._clock(), False)
        return resp

    def _call_provider(
        self,
        provider: LLMProvider,
        messages: list[LLMMessage],
        temperature: float | None,
        max_tokens: int | None,
        tools: list[dict[str, Any]] | None,
        complexity: str,
        on_delta: Callable[[str], None] | None = None,
        enable_thinking: bool = False,
    ) -> LLMResponse:
        """Executa chamada com fast-model routing, fallback intra-provedor com aviso visível e streaming opcional."""
        use_fast = (
            complexity == "simple"
            and not enable_thinking
            and not self._custom_providers_injected
            and self._config.fast_routing_enabled
            and isinstance(provider, GroqLLMClient)
            and bool(provider.fast_model)
            and provider.fast_model != provider._model
        )
        local_warnings: list[str] = []

        def _with_warnings(resp: LLMResponse) -> LLMResponse:
            merged = tuple(dict.fromkeys([*local_warnings, *getattr(resp, "warnings", ())]))
            if merged == getattr(resp, "warnings", ()):
                return resp
            return LLMResponse(
                success=resp.success,
                content=resp.content,
                model=resp.model,
                provider=resp.provider,
                key_used=resp.key_used,
                rotations=resp.rotations,
                failovers=resp.failovers,
                error=resp.error,
                tool_calls=resp.tool_calls,
                model_unavailable=resp.model_unavailable,
                warnings=merged,
            )

        # Streaming direto quando não há tools e callback foi fornecido
        if on_delta is not None and not tools and hasattr(provider, "chat_stream"):
            if use_fast:
                try:
                    fast_resp = provider.chat_stream(
                        messages,
                        on_delta=on_delta,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        model_override=provider.fast_model,
                        timeout_override=12,
                        enable_thinking=False,
                    )
                except TypeError:
                    fast_resp = provider.chat_stream(
                        messages,
                        on_delta=on_delta,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        model_override=provider.fast_model,
                        timeout_override=12,
                    )
                if fast_resp.success:
                    return fast_resp
                if fast_resp.model_unavailable:
                    warn_msg = f"{fast_resp.error} Fallback acionado para '{provider._model}'."
                    self._logger.warning(warn_msg)
                    local_warnings.append(warn_msg)
            try:
                primary_stream = provider.chat_stream(  # type: ignore[call-arg]
                    messages,
                    on_delta=on_delta,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    enable_thinking=enable_thinking,
                )
            except TypeError:
                primary_stream = provider.chat_stream(  # type: ignore[call-arg]
                    messages,
                    on_delta=on_delta,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            return _with_warnings(primary_stream)

        if use_fast:
            try:
                fast_resp = provider.chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    model_override=provider.fast_model,
                    timeout_override=12,
                    enable_thinking=False,
                )
            except TypeError:
                fast_resp = provider.chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    model_override=provider.fast_model,
                    timeout_override=12,
                )
            if fast_resp.success:
                return fast_resp
            if fast_resp.model_unavailable:
                warn_msg = f"{fast_resp.error} Fallback acionado para '{provider._model}'."
                self._logger.warning(warn_msg)
                local_warnings.append(warn_msg)
            else:
                self._logger.debug("Fast model '%s' falhou (%s); tentando modelo primário.", provider.fast_model, fast_resp.error)

        # No Gemini, usa deep_model configurado em modo profundo/thinking quando disponível
        gemini_model_override: str | None = None
        if (
            isinstance(provider, GeminiLLMClient)
            and enable_thinking
            and provider.deep_model
            and not self._custom_providers_injected
        ):
            gemini_model_override = provider.deep_model

        try:
            if gemini_model_override is not None:
                primary_resp = provider.chat(
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    enable_thinking=enable_thinking,
                    model_override=gemini_model_override,
                )
            else:
                primary_resp = provider.chat(  # type: ignore[call-arg]
                    messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    enable_thinking=enable_thinking,
                )
        except TypeError:
            primary_resp = provider.chat(messages, temperature=temperature, max_tokens=max_tokens, tools=tools)
        return _with_warnings(primary_resp)

    def chat(
        self,
        messages: list[LLMMessage],
        temperature: float | None = None,
        max_tokens: int | None = None,
        tools: list[dict[str, Any]] | None = None,
        on_delta: Callable[[str], None] | None = None,
        voice_mode: bool = False,
        enable_thinking: bool | None = None,
    ) -> LLMResponse:
        if not self.is_configured():
            return LLMResponse(
                success=False,
                provider="none",
                model="-",
                error=(
                    "Nenhum provedor LLM configurado nem Ollama local ativo. "
                    "Adicione GROQ_API_KEYS/GEMINI_API_KEYS no .env ou inicie Ollama em http://127.0.0.1:11434."
                ),
            )

        mode = self._local_first_mode
        decision = self.route_request(messages, voice_mode=voice_mode)
        complexity = "simple" if decision.tier == "fast" else decision.complexity
        eff_thinking = decision.reasoning_enabled if enable_thinking is None else bool(enable_thinking)

        # 1) Modo estritamente offline/local
        if mode == "local_only":
            local_resp = self._try_local(
                messages, temperature, max_tokens, count_as_quota_saved=True, tools=tools
            )
            if local_resp is not None and local_resp.success:
                if on_delta is not None and local_resp.content:
                    on_delta(local_resp.content)
                return local_resp
            return LLMResponse(
                success=False,
                provider="ollama_local",
                model=self._config.local_ollama_model,
                error=(
                    f"Modo 'local_only' ativo, mas Ollama local não respondeu em "
                    f"{self._config.local_ollama_base_url}. Inicie o serviço Ollama ou alterne com 'modo auto'."
                ),
            )

        # 2) Modos Local-First ou Eco (para tarefas simples): tenta modelo local antes da nuvem
        prefer_local = mode == "local_first" or (mode == "eco" and complexity == "simple")
        local_attempted = False
        errors: list[str] = []
        warnings: list[str] = []
        total_rotations = 0

        if prefer_local:
            local_attempted = True
            local_resp = self._try_local(
                messages, temperature, max_tokens, count_as_quota_saved=True, tools=tools
            )
            if local_resp is not None and local_resp.success:
                if on_delta is not None and local_resp.content:
                    on_delta(local_resp.content)
                return local_resp
            if local_resp is not None and local_resp.error:
                errors.append(f"ollama_local: {local_resp.error}")
                if local_resp.model_unavailable:
                    warnings.append(
                        f"Modelo local '{local_resp.model}' indisponível no Ollama; fallback acionado."
                    )

        # 3) Pool de provedores de nuvem configurados com failover automático
        for idx, provider in enumerate(self._providers):
            resp = self._call_provider(
                provider=provider,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tools,
                complexity=complexity,
                on_delta=on_delta,
                enable_thinking=eff_thinking,
            )
            total_rotations += resp.rotations
            for w in getattr(resp, "warnings", ()):
                if w and w not in warnings:
                    warnings.append(w)
            if resp.success:
                with self._stats_lock:
                    self._cloud_calls += 1
                final_warnings = [
                    (
                        f"{w} (respondido via fallback {resp.provider}/{resp.model})"
                        if f"{resp.provider}/{resp.model}" not in w and "fallback acionado para" not in w.lower()
                        else w
                    )
                    for w in warnings
                ]
                return LLMResponse(
                    success=True,
                    content=resp.content,
                    model=resp.model,
                    provider=resp.provider,
                    key_used=resp.key_used,
                    rotations=total_rotations,
                    failovers=idx + (1 if local_attempted and errors else 0),
                    tool_calls=resp.tool_calls,
                    warnings=tuple(dict.fromkeys(final_warnings)),
                )
            err = resp.error or f"Falha em {provider.provider_name}"
            errors.append(f"{provider.provider_name}: {err}")
            if resp.model_unavailable:
                warn_msg = f"{err} Fallback acionado para o próximo provedor."
                if warn_msg not in warnings:
                    warnings.append(warn_msg)
            self._logger.warning("Failover de provedor após falha em '%s': %s", provider.provider_name, err)

        # 4) Fallback de emergência para Ollama local quando a nuvem esgotar cota / falhar
        if not local_attempted and mode in {"auto", "eco"}:
            local_resp = self._try_local(
                messages, temperature, max_tokens, count_as_quota_saved=True, tools=tools
            )
            if local_resp is not None and local_resp.success:
                if on_delta is not None and local_resp.content:
                    on_delta(local_resp.content)
                return LLMResponse(
                    success=True,
                    content=local_resp.content,
                    model=local_resp.model,
                    provider=local_resp.provider,
                    key_used="local",
                    rotations=total_rotations,
                    failovers=len(self._providers),
                    tool_calls=local_resp.tool_calls,
                    warnings=tuple(dict.fromkeys(warnings)),
                )
            if local_resp is not None and local_resp.error:
                errors.append(f"ollama_local: {local_resp.error}")

        return LLMResponse(
            success=False,
            provider=",".join(p.provider_name for p in self._providers) or "ollama_local",
            model="-",
            rotations=total_rotations,
            failovers=max(0, len(self._providers) - 1),
            error=" | ".join(errors) or "Nenhum provedor respondeu.",
            model_unavailable=bool(warnings),
            warnings=tuple(dict.fromkeys(warnings)),
        )

    def status_report(self) -> dict[str, Any]:
        provider_reports = [p.status_report() for p in self._providers]
        total_keys = sum(int(r.get("total_keys", 0)) for r in provider_reports)
        healthy_keys = sum(int(r.get("healthy_keys", 0)) for r in provider_reports)
        cooling_keys = sum(int(r.get("cooling_keys", 0)) for r in provider_reports)
        local_reachable = self.is_local_reachable()

        if provider_reports:
            primary_label = "+".join(str(r["provider"]) for r in provider_reports)
            primary_model = str(provider_reports[0].get("model", "-"))
        elif local_reachable:
            primary_label = "ollama_local"
            primary_model = self._config.local_ollama_model
        else:
            primary_label = self._config.provider
            primary_model = self._config.model

        with self._stats_lock:
            cloud_calls = self._cloud_calls
            local_calls = self._local_calls
            quota_saved = self._cloud_quota_saved

        return {
            "configured": self.is_configured(),
            "provider": primary_label,
            "model": primary_model,
            "total_keys": total_keys,
            "healthy_keys": healthy_keys,
            "cooling_keys": cooling_keys,
            "local_first_mode": self._local_first_mode,
            "deep_mode": self._deep_mode,
            "thinking_default": bool(getattr(self._config, "thinking_enabled_by_default", False)),
            "last_route": (
                {
                    "tier": self._last_route_decision.tier,
                    "reasoning_enabled": self._last_route_decision.reasoning_enabled,
                    "latency_ms": self._last_route_decision.latency_ms,
                    "reason": self._last_route_decision.reason,
                }
                if self._last_route_decision is not None
                else None
            ),
            "local_ollama": {
                "base_url": self._config.local_ollama_base_url,
                "model": self._config.local_ollama_model,
                "reachable": local_reachable,
                "calls": local_calls,
                "cloud_calls": cloud_calls,
                "cloud_quota_saved": quota_saved,
            },
            "providers": provider_reports,
            "slots": [slot for r in provider_reports for slot in r.get("slots", [])],
        }

    def analyze_image(
        self,
        image_bytes: bytes,
        prompt: str,
        mime_type: str = "image/jpeg",
        max_tokens: int = 550,
    ) -> LLMResponse:
        """Executa visão computacional multimodal (prioriza Google Gemini Vision, com fallback Groq/OpenRouter Vision)."""
        if not image_bytes:
            return LLMResponse(success=False, provider="vision", error="Imagem vazia para análise.")

        errors: list[str] = []
        # 1) Prioriza provedores Gemini (multimodal nativo sem custo extra)
        for provider in self._providers:
            if isinstance(provider, GeminiLLMClient) and provider.is_configured():
                resp = provider.analyze_image(
                    image_bytes=image_bytes,
                    prompt=prompt,
                    mime_type=mime_type,
                    max_tokens=max_tokens,
                )
                if resp.success:
                    with self._stats_lock:
                        self._cloud_calls += 1
                    return resp
                errors.append(f"gemini: {resp.error}")

        # 2) Fallback OpenAI-compatible Vision (IDs vindos exclusivamente do config.json)
        b64_img = base64.b64encode(image_bytes).decode("ascii")
        safe_vision_prompt = redact_pii_and_secrets(prompt)
        vision_models = {
            "groq": self._config.groq_vision_model,
            "openrouter": self._config.openrouter_vision_model,
        }
        for provider in self._providers:
            if not isinstance(provider, OpenAICompatibleLLMClient) or not provider.is_configured():
                continue
            v_model = vision_models.get(provider.provider_name)
            if not v_model:
                continue
            slot = provider.rotator.acquire()
            if slot is None:
                continue
            endpoint = f"{provider._base_url}/chat/completions"
            headers = {
                "Authorization": f"Bearer {slot.secret}",
                "Content-Type": "application/json",
                "User-Agent": user_agent("Assistant"),
                **provider._extra_headers,
            }
            payload = {
                "model": v_model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": safe_vision_prompt},
                            {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_img}"}},
                        ],
                    }
                ],
                "temperature": 0.25,
                "max_tokens": max_tokens,
            }
            try:
                status_code, data, _hdr = provider._transport(endpoint, headers, payload, 30)
                if 200 <= status_code < 300:
                    text, _ = provider._extract_message_and_tools(data)
                    if text:
                        provider.rotator.mark_success(slot.index)
                        with self._stats_lock:
                            self._cloud_calls += 1
                        return LLMResponse(
                            success=True,
                            content=text,
                            model=v_model,
                            provider=f"{provider.provider_name}_vision",
                            key_used=slot.masked,
                        )
                errors.append(f"{provider.provider_name}_vision: HTTP {status_code}")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{provider.provider_name}_vision: {exc}")

        return LLMResponse(
            success=False,
            provider="vision",
            model="-",
            error=" | ".join(errors) or "Nenhum provedor multimodal (Gemini/Groq Vision) configurado no .env.",
        )
