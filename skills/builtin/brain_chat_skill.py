"""Skill do Cérebro LLM (Groq com rotação de chaves) integrada ao Segundo Cérebro."""

from __future__ import annotations

import re
import time
import uuid
from typing import Any

from core.ack import SentenceStreamBuffer
from core.events import Event
from core.llm import FastModelRouter, build_second_brain_messages, wants_detailed_response
from core.models import ActionResult, ChannelType, UserRequest
from core.prompts import detect_sagacious_intent
from core.tools import run_llm_with_tools, should_attach_tools
from skills.base import BaseSkill

_DEEP_MODE_ON_TRIGGERS = {"modo sagaz", "modo profundo", "ativar modo sagaz", "ativar modo profundo", "ativar thinking"}
_DEEP_MODE_OFF_TRIGGERS = {"modo rapido", "modo veloz", "desativar modo sagaz", "desativar modo profundo", "desativar thinking"}
_MULTI_AI_STATUS_TRIGGERS = {"status multi ia", "multi ia status", "ias conectadas"}
_MULTI_AI_QUERY_RE = re.compile(
    r"^(?:multi\s*ia|consenso\s+ia|consultar\s+(?:todas\s+as\s+)?ias?|revisao\s+cruzada\s+ia)\s+(.+)$"
)

_LLM_STATUS_TRIGGERS = {
    "status ia",
    "status llm",
    "status cerebro",
    "status groq",
    "status chaves",
    "chaves groq",
}
_LLM_MODE_TRIGGERS: dict[str, str] = {
    "modo economico": "eco",
    "modo eco": "eco",
    "economia de cota": "eco",
    "modo local": "local_first",
    "modo local first": "local_first",
    "modo offline": "local_only",
    "modo somente local": "local_only",
    "modo nuvem": "off",
    "modo cloud": "off",
    "modo auto": "auto",
    "modo automatico": "auto",
}


class BrainChatSkill(BaseSkill):
    name = "brain_llm"
    description = "Cérebro conversacional multi-LLM + modo Local-First (Ollama) conectado ao Segundo Cérebro."
    priority = 90
    examples = (
        "status ia",
        "modo economico",
        "modo local",
        "JARVIS, o que você acha de estruturar meu dia em blocos?",
        "JARVIS, revise minhas prioridades com base na minha rotina",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _LLM_STATUS_TRIGGERS
            or text in _LLM_MODE_TRIGGERS
            or text in _DEEP_MODE_ON_TRIGGERS
            or text in _DEEP_MODE_OFF_TRIGGERS
            or text in _MULTI_AI_STATUS_TRIGGERS
        ):
            return 0.97
        if _MULTI_AI_QUERY_RE.match(text):
            return 0.97
        # Baixa prioridade: captura conversação livre que nenhuma skill determinística assumiu
        return 0.20

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        llm = context.llm
        title = context.config.assistant.user_title

        if request.normalized_text in _DEEP_MODE_ON_TRIGGERS:
            if llm is None or not hasattr(llm, "set_deep_mode"):
                return ActionResult(success=False, message="Controle de Modo Sagaz/Profundo indisponível.")
            ok, msg = llm.set_deep_mode(True)
            return ActionResult(success=ok, message=msg, data={"deep_mode": True})

        if request.normalized_text in _DEEP_MODE_OFF_TRIGGERS:
            if llm is None or not hasattr(llm, "set_deep_mode"):
                return ActionResult(success=False, message="Controle de Modo Sagaz/Profundo indisponível.")
            ok, msg = llm.set_deep_mode(False)
            return ActionResult(success=ok, message=msg, data={"deep_mode": False})

        multi_ai = getattr(context, "multi_ai", None)
        if request.normalized_text in _MULTI_AI_STATUS_TRIGGERS:
            if multi_ai is None:
                return ActionResult(success=False, message="Orquestrador Multi-IA não inicializado.")
            st = multi_ai.status_dict()
            provs = ", ".join(f"{p['provider']} ({p['model']})" for p in st["providers"]) or "nenhuma"
            return ActionResult(
                success=True,
                message=f"Multi-IA Simultânea: {st['providers_count']} IA(s) ativa(s) [{provs}] | Paralelo/Consenso: {'pronto' if st['parallel_capable'] else '1 provedor'}.",
                data=st,
            )

        if m_multi := _MULTI_AI_QUERY_RE.match(request.normalized_text):
            if multi_ai is None:
                return ActionResult(success=False, message="Orquestrador Multi-IA não inicializado.")
            raw_q = re.sub(
                r"^(?:multi\s*ia|consenso\s+ia|consultar\s+(?:todas\s+as\s+)?ias?|revis[aã]o\s+cruzada\s+ia)\s+",
                "",
                (request.cleaned_text or request.raw_text).strip(),
                flags=re.IGNORECASE,
            ).strip() or m_multi.group(1)
            res = multi_ai.query_parallel(
                prompt=raw_q,
                system_prompt=context.config.assistant.system_prompt,
                mode="consensus",
            )
            if res.success:
                provs_txt = ", ".join(res.providers_used)
                header = f"[Multi-IA Consenso: {provs_txt} • {res.total_latency_ms:.0f}ms • convergência {int(res.agreement_score * 100)}%]\n"
                return ActionResult(success=True, message=header + res.final_answer, data=res.to_dict())
            return ActionResult(success=False, message=res.error or "Falha na consulta Multi-IA.", data=res.to_dict())

        if request.normalized_text in _LLM_MODE_TRIGGERS:
            if llm is None or not hasattr(llm, "set_local_first_mode"):
                return ActionResult(success=False, message="Módulo de roteamento local-first não disponível.")
            target_mode = _LLM_MODE_TRIGGERS[request.normalized_text]
            ok, msg = llm.set_local_first_mode(target_mode)
            return ActionResult(success=ok, message=msg, data={"local_first_mode": target_mode})

        if request.normalized_text in _LLM_STATUS_TRIGGERS:
            if llm is None:
                return ActionResult(success=False, message="Módulo LLM não inicializado.")
            rep = llm.status_report()
            local_info = rep.get("local_ollama") or {}
            lines = [
                f"Status do Cérebro LLM (pool: {rep['provider']}):",
                f"  - Configurado: {'sim' if rep['configured'] else 'não'}",
                f"  - Chaves saudáveis no pool nuvem: {rep['healthy_keys']}/{rep['total_keys']} (em cooldown: {rep['cooling_keys']})",
                (
                    f"  - Modo Local-First (OpenJarvis): {rep.get('local_first_mode', 'auto')} | "
                    f"Ollama local ({local_info.get('model', context.config.llm.local_ollama_model)}): "
                    f"{'ONLINE' if local_info.get('reachable') else 'offline'} "
                    f"| chamadas locais={local_info.get('calls', 0)} (cota nuvem economizada: {local_info.get('cloud_quota_saved', 0)})"
                ),
            ]
            providers = rep.get("providers") or []
            if providers:
                for prov in providers:
                    lines.append(
                        f"  * [{prov['provider']}] modelo={prov['model']} "
                        f"({prov['healthy_keys']}/{prov['total_keys']} chaves ativas)"
                    )
                    for slot in prov.get("slots", []):
                        lines.append(
                            f"      - Chave #{slot['index']} ({slot['key']}): {slot['status']} "
                            f"| ok={slot['success']} falhas={slot['failures']}"
                        )
            else:
                for slot in rep.get("slots", []):
                    lines.append(
                        f"  - Chave #{slot['index']} ({slot['key']}): {slot['status']} "
                        f"| sucessos={slot['success']} falhas={slot['failures']}"
                    )
            if not rep["configured"]:
                lines.append(
                    "  - Dica: adicione GROQ_API_KEYS, GEMINI_API_KEYS ou OPENROUTER_API_KEYS no .env."
                )
            return ActionResult(success=True, message="\n".join(lines), data=rep)

        if llm is not None and llm.is_configured():
            t0_llm = time.perf_counter()
            raw_prompt = request.cleaned_text or request.raw_text
            openultron = getattr(context, "openultron", None)
            if openultron is not None and openultron.enabled:
                user_prompt, _pii_hits = openultron.scrub_outbound(raw_prompt)
            else:
                user_prompt = raw_prompt
            voice_channel = request.channel == ChannelType.VOICE
            sagacious = detect_sagacious_intent(user_prompt)
            deep_active = bool(getattr(llm, "deep_mode", False)) or sagacious
            detailed = wants_detailed_response(user_prompt) or deep_active
            concise = not detailed
            messages = build_second_brain_messages(
                system_prompt=context.config.assistant.system_prompt,
                user_message=user_prompt,
                memory=context.memory,
                knowledge_base=context.knowledge_base,
                concise=concise,
                voice_mode=voice_channel,
                deep_mode=deep_active,
            )
            route_decision = (
                llm.route_request(messages, voice_mode=voice_channel, force_deep=deep_active)
                if hasattr(llm, "route_request")
                else FastModelRouter.decide(messages, voice_mode=voice_channel, force_deep=deep_active)
            )
            max_tok = (
                context.config.llm.max_tokens
                if detailed
                else min(route_decision.recommended_max_tokens, getattr(context.config.llm, "concise_max_tokens", 420))
            )

            # Streaming ao vivo de tokens + sentenças (TTS incremental) para HUD e voz
            stream_id = uuid.uuid4().hex[:8]
            stream_enabled = bool(
                getattr(context.config.llm, "streaming_enabled", True)
                and request.channel in {ChannelType.HUD, ChannelType.VOICE}
                and getattr(context, "event_bus", None) is not None
            )
            sentence_buffer = SentenceStreamBuffer(min_sentence_chars=22) if stream_enabled else None
            streamed_sentences = 0

            def _emit_delta(delta: str) -> None:
                nonlocal streamed_sentences
                if stream_enabled and delta:
                    context.event_bus.publish(
                        Event(
                            name="llm.token",
                            payload={"stream_id": stream_id, "delta": delta, "done": False},
                            source="brain_llm",
                        )
                    )
                    if sentence_buffer is not None:
                        for s_idx, sent in sentence_buffer.push(delta):
                            streamed_sentences += 1
                            context.event_bus.publish(
                                Event(
                                    name="llm.sentence",
                                    payload={
                                        "stream_id": stream_id,
                                        "index": s_idx,
                                        "sentence": sent,
                                        "done": False,
                                    },
                                    source="brain_llm",
                                )
                            )

            attach_tools = should_attach_tools(user_prompt)
            resp, ui_action, tools_used = run_llm_with_tools(
                llm=llm,
                messages=messages,
                context=context,
                user_id=request.user_id,
                channel=request.channel.value,
                max_rounds=3,
                max_tokens=max_tok,
                enable_tools=attach_tools,
                on_delta=_emit_delta if stream_enabled else None,
                voice_mode=voice_channel,
                enable_thinking=route_decision.reasoning_enabled,
            )
            if stream_enabled:
                if sentence_buffer is not None:
                    for s_idx, sent in sentence_buffer.flush():
                        streamed_sentences += 1
                        context.event_bus.publish(
                            Event(
                                name="llm.sentence",
                                payload={
                                    "stream_id": stream_id,
                                    "index": s_idx,
                                    "sentence": sent,
                                    "done": False,
                                },
                                source="brain_llm",
                            )
                        )
                    context.event_bus.publish(
                        Event(
                            name="llm.sentence",
                            payload={
                                "stream_id": stream_id,
                                "index": streamed_sentences,
                                "sentence": "",
                                "done": True,
                            },
                            source="brain_llm",
                        )
                    )
                context.event_bus.publish(
                    Event(
                        name="llm.token",
                        payload={"stream_id": stream_id, "delta": "", "done": True},
                        source="brain_llm",
                    )
                )

            if resp is not None and resp.success:
                llm_latency_ms = round((time.perf_counter() - t0_llm) * 1000.0, 1)
                warnings = list(getattr(resp, "warnings", ()) or ())
                if warnings and getattr(context, "event_bus", None) is not None:
                    context.event_bus.publish(
                        Event(
                            name="llm.warning",
                            payload={
                                "warnings": warnings,
                                "provider": resp.provider,
                                "model": resp.model,
                            },
                            source="brain_llm",
                        )
                    )
                openjarvis = getattr(context, "openjarvis", None)
                if openjarvis is not None and openjarvis.enabled:
                    openjarvis.record_execution_trace(
                        query=user_prompt,
                        agent="brain_chat",
                        provider=resp.provider,
                        model=resp.model,
                        result_text=resp.content,
                        latency_ms=llm_latency_ms,
                        metadata={"route_tier": route_decision.tier, "channel": request.channel.value},
                    )
                data: dict[str, Any] = {
                    "provider": resp.provider,
                    "model": resp.model,
                    "key_used": resp.key_used,
                    "rotations": resp.rotations,
                    "tools_used": tools_used,
                    "stream_id": stream_id if stream_enabled else "",
                    "streamed_sentences": streamed_sentences,
                    "route_tier": route_decision.tier,
                    "reasoning_enabled": route_decision.reasoning_enabled,
                    "route_latency_ms": route_decision.latency_ms,
                    "latency_ms": llm_latency_ms,
                    "warnings": warnings,
                }
                if ui_action:
                    data["ui_action"] = ui_action
                pending_conf = getattr(resp, "_pending_confirmation", None)
                visible_message = resp.content
                if warnings:
                    warn_banner = "\n".join(f"[Aviso] {w}" for w in warnings)
                    visible_message = f"{warn_banner}\n{visible_message}"
                return ActionResult(
                    success=True,
                    message=visible_message,
                    data=data,
                    requires_confirmation=pending_conf is not None,
                    pending_confirmation=pending_conf,
                )

            # Se o LLM falhou na rede/cota, tenta fallback rápido na KB local antes de devolver erro
            kb_fallback = context.knowledge_base.search(user_prompt, limit=2)
            if kb_fallback:
                lines = [f"Cérebro na nuvem indisponível no momento, {title}, mas encontrei na sua base local:"]
                for hit in kb_fallback:
                    lines.append(f"- [{hit.topic}] {hit.title}: {hit.summary[:180]}")
                return ActionResult(success=True, message="\n".join(lines), data={"offline_fallback": True})

            err_txt = resp.error if resp is not None else "sem resposta"
            return ActionResult(
                success=False,
                message=(
                    f"Sem resposta do cérebro LLM agora, {title} ({err_txt}). "
                    "Meus comandos locais continuam operando."
                ),
                error=err_txt,
            )

        # Fallback inteligente offline usando o Segundo Cérebro local antes de orientar sobre Groq
        query = request.cleaned_text or request.raw_text
        kb_hits = context.knowledge_base.search(query, limit=3)
        if kb_hits:
            lines = [f"Encontrei no seu Segundo Cérebro local, {title}:"]
            for hit in kb_hits:
                lines.append(f"  - [{hit.topic}] {hit.title}: {hit.summary[:200]}")
            return ActionResult(success=True, message="\n".join(lines))

        return ActionResult(
            success=True,
            message=(
                f"Ainda não tenho uma chave Groq configurada para conversa livre, {title}. "
                "Adicione GROQ_API_KEYS no .env para ativar o cérebro LLM com rotação de chaves, "
                "ou use 'pesquisar <tema>' / 'ajuda' para meus comandos locais imediatos."
            ),
        )
