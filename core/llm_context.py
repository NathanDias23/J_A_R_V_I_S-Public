"""Classificação de complexidade, cache quente coerente e injeção híbrida do Segundo Cérebro para LLMs."""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any

from core.llm_types import LLMMessage
from core.prompts import build_jarvis_system_prompt, detect_deep_reasoning_request, detect_sagacious_intent
from core.security import wrap_untrusted_content

_TRUSTED_KB_SOURCES = {"usuario", "jarvis_llm", "jarvis_mentor_biblico", "obsidian", "local", "jarvis_growth"}

_COMPLEX_TASK_KEYWORDS = (
    "arquitetura", "codigo", "código", "debug", "refator", "analise", "análise",
    "estrateg", "estratég", "plano", "relatorio", "relatório", "pesquis", "compar",
    "aprofund", "detalhad", "passo a passo", "python", "javascript", "typescript",
    "sql", "otimiz", "seguranca", "segurança", "implement", "projete", "desenhe",
)

_PT_STOPWORDS = {
    "a", "as", "o", "os", "um", "uma", "uns", "umas", "de", "do", "da", "dos", "das",
    "em", "no", "na", "nos", "nas", "por", "para", "com", "sem", "sob", "sobre",
    "que", "qual", "quais", "como", "quando", "onde", "porque", "porquê", "quem",
    "este", "esta", "isso", "isto", "esse", "essa", "aquele", "aquela", "meu", "minha",
    "meus", "minhas", "seu", "sua", "seus", "suas", "nosso", "nossa", "voce", "você",
    "voces", "vocês", "eles", "elas", "mais", "menos", "muito", "muita", "pouco",
    "pode", "posso", "quero", "preciso", "fazer", "faca", "faça", "diga", "fale",
    "estou", "está", "estar", "tenho", "ter", "hoje", "agora", "aqui", "ali",
    "tudo", "nada", "algo", "entao", "então", "tambem", "também", "ainda", "jarvis",
    "senhor", "favor", "bom", "boa", "dia", "tarde", "noite", "ola", "olá",
}

_DETAIL_REQUEST_KEYWORDS = (
    "detalhad", "aprofund", "explica tudo", "explique tudo", "passo a passo",
    "relatorio", "relatório", "analise completa", "análise completa", "completo",
    "completa", "em detalhes", "com detalhes", "codigo", "código", "arquitetura",
    "compare", "comparacao", "comparação", "tutorial", "guia completo",
)

_SECOND_BRAIN_CACHE_LOCK = threading.Lock()
_SECOND_BRAIN_CACHE: dict[tuple[Any, ...], tuple[float, list[str]]] = {}
_SECOND_BRAIN_CACHE_TTL_S = 10.0


def wants_detailed_response(text: str) -> bool:
    """Detecta se o usuário pediu explicitamente explicação longa/detalhada (caso contrário, sucinto)."""
    lowered = (text or "").strip().lower()
    if len(lowered) > 260 or lowered.count("\n") >= 2:
        return True
    return any(kw in lowered for kw in _DETAIL_REQUEST_KEYWORDS)


def classify_task_complexity(messages: list[LLMMessage]) -> str:
    """Classifica se a solicitação é 'simple' (modelo ultrarrápido/local) ou 'complex' (raciocínio pesado)."""
    user_texts = [m.content.strip() for m in messages if m.role == "user" and m.content.strip()]
    if not user_texts:
        return "simple"
    last_prompt = user_texts[-1]
    lowered = last_prompt.lower()
    if len(last_prompt) > 220 or last_prompt.count("\n") >= 2:
        return "complex"
    if any(kw in lowered for kw in _COMPLEX_TASK_KEYWORDS):
        return "complex"
    return "simple"


def invalidate_second_brain_cache() -> None:
    """Limpa o cache quente de contexto do Segundo Cérebro."""
    with _SECOND_BRAIN_CACHE_LOCK:
        _SECOND_BRAIN_CACHE.clear()


@dataclass(frozen=True)
class RouteDecision:
    """Decisão ultrarrápida (<1ms) de tier de modelo e uso de thinking/reasoning."""

    tier: str  # "fast" | "deep"
    complexity: str  # "simple" | "complex"
    reasoning_enabled: bool
    sagacious_mode: bool
    reason: str
    latency_ms: float
    recommended_max_tokens: int


class FastModelRouter:
    """Classificador determinístico local para roteamento de modelos (rápido vs profundo).

    Política padrão:
    - Zero thinking/reasoning por padrão em voz e perguntas rotineiras/rápidas;
    - Envia tarefas simples direto ao modelo rápido/local;
    - Ativa tier 'deep' + thinking apenas em pedidos complexos explícitos, perguntas filosóficas/estratégicas
      ('qual é a verdade?'), ou quando o Modo Sagaz/Profundo está ativo.
    """

    @staticmethod
    def decide(
        messages: list[LLMMessage],
        *,
        voice_mode: bool = False,
        force_deep: bool = False,
        thinking_default: bool = False,
        concise_max_tokens: int = 420,
        deep_max_tokens: int = 2048,
    ) -> RouteDecision:
        t0 = time.perf_counter()
        user_texts = [m.content.strip() for m in messages if m.role == "user" and m.content.strip()]
        last_prompt = user_texts[-1] if user_texts else ""
        complexity = classify_task_complexity(messages)
        sagacious = detect_sagacious_intent(last_prompt)
        explicit_deep = detect_deep_reasoning_request(last_prompt)

        if force_deep or sagacious or explicit_deep:
            tier = "deep"
            reasoning = True
            reason = "modo_sagaz_ou_profundo"
            rec_tokens = deep_max_tokens
        elif voice_mode:
            # Em chamadas de voz, prioriza latência mínima e zero thinking por padrão
            tier = "fast"
            reasoning = False
            reason = "voz_baixa_latencia"
            rec_tokens = min(concise_max_tokens, 360)
        elif complexity == "complex":
            tier = "deep"
            reasoning = bool(thinking_default)
            reason = "tarefa_complexa_sem_thinking_padrao"
            rec_tokens = deep_max_tokens
        else:
            tier = "fast"
            reasoning = False
            reason = "tarefa_simples_modelo_rapido"
            rec_tokens = concise_max_tokens

        dt_ms = (time.perf_counter() - t0) * 1000.0
        return RouteDecision(
            tier=tier,
            complexity=complexity,
            reasoning_enabled=reasoning,
            sagacious_mode=sagacious or force_deep,
            reason=reason,
            latency_ms=round(dt_ms, 3),
            recommended_max_tokens=rec_tokens,
        )


def build_second_brain_messages(
    system_prompt: str,
    user_message: str,
    memory: Any,
    knowledge_base: Any,
    concise: bool = True,
    voice_mode: bool = False,
    deep_mode: bool = False,
) -> list[LLMMessage]:
    """Monta prompt enxuto e rápido com cache quente em RAM e busca semântica híbrida do Segundo Cérebro."""
    raw_words = re.findall(r"[A-Za-zÀ-ÿ0-9_-]{3,}", user_message)
    filtered = [w for w in raw_words if w.lower() not in _PT_STOPWORDS]
    ranked_tokens = tuple(list(dict.fromkeys(sorted(filtered, key=len, reverse=True)))[:3])

    mem_ver = getattr(memory, "_mutation_version", None)
    kb_ver = getattr(knowledge_base, "_mutation_version", None)
    cache_key = (id(memory), id(knowledge_base), mem_ver, kb_ver, ranked_tokens)
    use_cache = mem_ver is not None or kb_ver is not None
    now = time.monotonic()

    context_sections: list[str] | None = None
    if use_cache:
        with _SECOND_BRAIN_CACHE_LOCK:
            cached = _SECOND_BRAIN_CACHE.get(cache_key)
            if cached is not None and (now - cached[0]) <= _SECOND_BRAIN_CACHE_TTL_S:
                context_sections = list(cached[1])

    if context_sections is None:
        context_sections = []
        try:
            prefs = [p for p in memory.list_preferences() if not p.key.startswith("gods_eye_")]
            if prefs:
                pref_lines = ", ".join(f"{p.key}={p.value}" for p in prefs[:10])
                context_sections.append(f"Preferências: {pref_lines}")
        except Exception:  # noqa: BLE001
            pass

        try:
            recent_learnings = list(memory.list_learnings(limit=5))
            seen_l_ids = {item.id for item in recent_learnings}
            # Busca híbrida (FTS5 + vetores semânticos locais)
            for hit in memory.search_learnings(user_message, limit=3):
                if hit.id not in seen_l_ids:
                    seen_l_ids.add(hit.id)
                    recent_learnings.append(hit)
            for token in ranked_tokens[:2]:
                for hit in memory.search_learnings(token, limit=2):
                    if hit.id not in seen_l_ids:
                        seen_l_ids.add(hit.id)
                        recent_learnings.append(hit)
            if recent_learnings:
                l_lines = "\n".join(f"- [{item.category}] {item.content}" for item in recent_learnings[:8])
                context_sections.append(f"Aprendizados:\n{l_lines}")
        except Exception:  # noqa: BLE001
            pass

        try:
            routine = memory.list_routine()
            if routine:
                r_lines = ", ".join(f"{r.time_label} {r.title}" for r in routine[:6])
                context_sections.append(f"Rotina: {r_lines}")
        except Exception:  # noqa: BLE001
            pass

        try:
            if hasattr(memory, "list_reminders"):
                reminders = memory.list_reminders(status="pending", limit=4)
                if reminders:
                    rem_lines = ", ".join(f"{r['due_label']} {r['title']}" for r in reminders)
                    context_sections.append(f"Lembretes pendentes: {rem_lines}")
        except Exception:  # noqa: BLE001
            pass

        try:
            if hasattr(memory, "list_projects"):
                projects = memory.list_projects(limit=4)
                if projects:
                    p_lines = ", ".join(
                        f"{p['name']} ({p['status']}, R$ {p['revenue_brl']:.0f})" for p in projects
                    )
                    context_sections.append(f"Projetos ativos: {p_lines}")
        except Exception:  # noqa: BLE001
            pass

        try:
            kb_hits = []
            seen_ids: set[int] = set()
            for entry in knowledge_base.search(user_message, limit=2):
                if entry.id not in seen_ids:
                    seen_ids.add(entry.id)
                    kb_hits.append(entry)
            for token in ranked_tokens:
                for entry in knowledge_base.search(token, limit=2):
                    if entry.id not in seen_ids:
                        seen_ids.add(entry.id)
                        kb_hits.append(entry)
            if kb_hits:
                kb_lines_list: list[str] = []
                for e in kb_hits[:3]:
                    line = f"- [{e.topic}] {e.title}: {e.summary[:160]}"
                    if (getattr(e, "source", "") or "").strip().lower() not in _TRUSTED_KB_SOURCES:
                        line = wrap_untrusted_content(source=f"kb:{e.source or 'web'}", content=line)
                    kb_lines_list.append(line)
                context_sections.append("Notas do Segundo Cérebro:\n" + "\n".join(kb_lines_list))
        except Exception:  # noqa: BLE001
            pass

        if use_cache:
            with _SECOND_BRAIN_CACHE_LOCK:
                if len(_SECOND_BRAIN_CACHE) > 64:
                    _SECOND_BRAIN_CACHE.clear()
                _SECOND_BRAIN_CACHE[cache_key] = (now, list(context_sections))

    full_system = build_jarvis_system_prompt(
        system_prompt,
        user_message,
        concise=concise,
        voice_mode=voice_mode,
        deep_mode=deep_mode,
    )
    if context_sections:
        full_system += "\n\n[CONTEXTO DO SEGUNDO CÉREBRO]\n" + "\n\n".join(context_sections)

    messages: list[LLMMessage] = [LLMMessage(role="system", content=full_system)]
    try:
        turn_limit = 4 if concise else 6
        char_cap = 260 if concise else 450
        for turn in memory.get_recent_turns(limit=turn_limit):
            messages.append(LLMMessage(role="user", content=turn.user_text[:char_cap]))
            messages.append(LLMMessage(role="assistant", content=turn.assistant_text[:char_cap]))
    except Exception:  # noqa: BLE001
        pass

    messages.append(LLMMessage(role="user", content=user_message))
    return messages
