"""Orquestração Multi-IA Simultânea (Groq, Gemini, Claude, OpenAI/GPT, OpenRouter, Cerebras, Ollama)."""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

from core.events import Event, EventBus
from core.llm_types import LLMMessage, LLMProvider, LLMResponse
from core.prompts import build_jarvis_system_prompt
from core.security import redact_pii_and_secrets


@dataclass(frozen=True)
class ProviderRunResult:
    """Resultado individual de um provedor de IA numa consulta paralela."""

    provider: str
    model: str
    success: bool
    content: str
    latency_ms: float
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "success": self.success,
            "content": self.content,
            "latency_ms": round(self.latency_ms, 1),
            "error": self.error,
        }


@dataclass(frozen=True)
class MultiAIResult:
    """Resultado consolidado de consenso / revisão cruzada entre múltiplas IAs em paralelo."""

    success: bool
    mode: str  # consensus | race | parallel_tasks
    final_answer: str
    synthesized_by: str
    total_latency_ms: float
    providers_used: tuple[str, ...]
    individual_results: tuple[ProviderRunResult, ...] = field(default_factory=tuple)
    agreement_score: float = 1.0
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "mode": self.mode,
            "final_answer": self.final_answer,
            "synthesized_by": self.synthesized_by,
            "total_latency_ms": round(self.total_latency_ms, 1),
            "providers_used": list(self.providers_used),
            "individual_results": [r.to_dict() for r in self.individual_results],
            "agreement_score": round(self.agreement_score, 2),
            "error": self.error,
        }


def _compute_lexical_agreement(answers: list[str]) -> float:
    """Estima grau de convergência (0.0–1.0) entre respostas de múltiplos modelos."""
    if len(answers) <= 1:
        return 1.0
    token_sets = [
        {w for w in ans.lower().split() if len(w) >= 4}
        for ans in answers
        if ans.strip()
    ]
    if len(token_sets) <= 1:
        return 1.0
    scores: list[float] = []
    for i in range(len(token_sets)):
        for j in range(i + 1, len(token_sets)):
            union = token_sets[i] | token_sets[j]
            if not union:
                continue
            scores.append(len(token_sets[i] & token_sets[j]) / len(union))
    if not scores:
        return 0.5
    # Normaliza Jaccard textual para faixa intuitiva de consenso
    avg = sum(scores) / len(scores)
    return min(1.0, round(0.35 + avg * 1.15, 2))


class MultiAIOrchestrator:
    """Executa múltiplas IAs em paralelo com revisão cruzada, consenso e telemetria ao vivo."""

    def __init__(
        self,
        llm_router: Any,
        event_bus: EventBus | None = None,
        max_parallel: int = 4,
    ) -> None:
        self._router = llm_router
        self._bus = event_bus
        self._max_parallel = max(2, int(max_parallel))
        self._logger = logging.getLogger("jarvis.core.multi_ai")
        self._last_run: dict[str, Any] | None = None

    def available_providers(self) -> list[LLMProvider]:
        """Lista todos os provedores configurados (nuvem + Ollama local se acessível)."""
        providers: list[LLMProvider] = []
        raw_providers = list(getattr(self._router, "_providers", []) or [])
        for prov in raw_providers:
            if prov.is_configured():
                providers.append(prov)
        local_client = getattr(self._router, "_local_client", None)
        if (
            local_client is not None
            and hasattr(self._router, "is_local_reachable")
            and self._router.is_local_reachable()
            and all(p.provider_name != "ollama_local" for p in providers)
        ):
            providers.append(local_client)
        return providers

    def status_dict(self) -> dict[str, Any]:
        provs = self.available_providers()
        return {
            "ready": len(provs) > 0,
            "parallel_capable": len(provs) >= 2,
            "providers_count": len(provs),
            "providers": [
                {
                    "provider": p.provider_name,
                    "model": getattr(p, "_model", p.status_report().get("model", "-")),
                    "configured": p.is_configured(),
                }
                for p in provs
            ],
            "last_run": self._last_run,
        }

    def _publish(self, event_name: str, payload: dict[str, Any]) -> None:
        if self._bus is not None:
            self._bus.publish(Event(name=event_name, payload=payload, source="multi_ai"))

    @staticmethod
    def _invoke_single(
        provider: LLMProvider,
        messages: list[LLMMessage],
        *,
        max_tokens: int = 520,
        enable_thinking: bool = False,
    ) -> ProviderRunResult:
        t0 = time.perf_counter()
        try:
            try:
                resp: LLMResponse = provider.chat(  # type: ignore[call-arg]
                    messages,
                    max_tokens=max_tokens,
                    enable_thinking=enable_thinking,
                )
            except TypeError:
                resp = provider.chat(messages, max_tokens=max_tokens)
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return ProviderRunResult(
                provider=resp.provider or provider.provider_name,
                model=resp.model or getattr(provider, "_model", "-"),
                success=bool(resp.success and resp.content),
                content=(resp.content or "").strip(),
                latency_ms=dt_ms,
                error="" if resp.success else (resp.error or "Falha no provedor."),
            )
        except Exception as exc:  # noqa: BLE001
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return ProviderRunResult(
                provider=provider.provider_name,
                model=getattr(provider, "_model", "-"),
                success=False,
                content="",
                latency_ms=dt_ms,
                error=str(exc),
            )

    def query_parallel(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        mode: str = "consensus",
        providers_subset: list[str] | None = None,
        max_tokens: int = 520,
        enable_thinking: bool = False,
        synthesize: bool = True,
    ) -> MultiAIResult:
        """Consulta múltiplas IAs simultaneamente em paralelo com consenso ou corrida (race)."""
        t_start = time.perf_counter()
        all_provs = self.available_providers()
        if providers_subset:
            wanted = {p.strip().lower() for p in providers_subset if p.strip()}
            selected = [p for p in all_provs if p.provider_name.lower() in wanted]
        else:
            selected = all_provs[: self._max_parallel]

        if not selected:
            return MultiAIResult(
                success=False,
                mode=mode,
                final_answer="",
                synthesized_by="none",
                total_latency_ms=(time.perf_counter() - t_start) * 1000.0,
                providers_used=(),
                error="Nenhum provedor de IA configurado. Conecte chaves na aba CONEXÕES ou no .env.",
            )

        # Segurança Fase 3: aplica filtro de PII antes de TODA chamada Multi-IA à nuvem
        safe_prompt = redact_pii_and_secrets(prompt)
        safe_sys_base = redact_pii_and_secrets(system_prompt)
        sys_text = build_jarvis_system_prompt(
            safe_sys_base,
            safe_prompt,
            concise=(mode == "race"),
            deep_mode=(mode == "consensus"),
        )
        messages = [
            LLMMessage(role="system", content=sys_text),
            LLMMessage(role="user", content=safe_prompt),
        ]

        selected_names = [p.provider_name for p in selected]
        self._publish(
            "multi_ai.started",
            {
                "mode": mode,
                "prompt": safe_prompt[:120],
                "providers": selected_names,
            },
        )

        results: list[ProviderRunResult] = []
        with ThreadPoolExecutor(max_workers=len(selected), thread_name_prefix="jarvis-multiai") as pool:
            futs = {
                pool.submit(
                    self._invoke_single,
                    prov,
                    messages,
                    max_tokens=max_tokens,
                    enable_thinking=enable_thinking,
                ): prov
                for prov in selected
            }
            for fut in as_completed(futs):
                res = fut.result()
                results.append(res)
                self._publish("multi_ai.provider_done", res.to_dict())
                if mode == "race" and res.success:
                    break

        succeeded = [r for r in results if r.success]
        succeeded.sort(key=lambda r: r.latency_ms)

        if not succeeded:
            err_msg = " | ".join(f"{r.provider}: {r.error}" for r in results) or "Nenhuma IA respondeu."
            out = MultiAIResult(
                success=False,
                mode=mode,
                final_answer="",
                synthesized_by="none",
                total_latency_ms=(time.perf_counter() - t_start) * 1000.0,
                providers_used=tuple(selected_names),
                individual_results=tuple(results),
                agreement_score=0.0,
                error=err_msg,
            )
            self._last_run = out.to_dict()
            self._publish("multi_ai.completed", self._last_run)
            return out

        agreement = _compute_lexical_agreement([r.content for r in succeeded])

        if mode == "race" or len(succeeded) == 1:
            winner = succeeded[0]
            final_answer = winner.content
            synthesized_by = f"{winner.provider}/{winner.model}"
        else:
            final_answer, synthesized_by = self._cross_review_and_synthesize(
                prompt=prompt,
                succeeded=succeeded,
                lead_provider=selected[0],
                synthesize=synthesize,
            )

        out = MultiAIResult(
            success=True,
            mode=mode,
            final_answer=final_answer,
            synthesized_by=synthesized_by,
            total_latency_ms=(time.perf_counter() - t_start) * 1000.0,
            providers_used=tuple(r.provider for r in succeeded),
            individual_results=tuple(results),
            agreement_score=agreement,
        )
        self._last_run = out.to_dict()
        self._publish("multi_ai.completed", self._last_run)
        return out

    def _cross_review_and_synthesize(
        self,
        *,
        prompt: str,
        succeeded: list[ProviderRunResult],
        lead_provider: LLMProvider,
        synthesize: bool,
    ) -> tuple[str, str]:
        """Faz revisão cruzada entre múltiplas IAs: combina pontos fortes e sinaliza divergências."""
        if synthesize:
            dossier = "\n\n".join(
                f"[{r.provider.upper()} | {r.model} | {r.latency_ms:.0f}ms]\n{r.content}"
                for r in succeeded
            )
            synth_messages = [
                LLMMessage(
                    role="system",
                    content=(
                        "Você é o árbitro de consenso Multi-IA do J.A.R.V.I.S. "
                        "Compare as respostas independentes abaixo, elimine erros/contradições, "
                        "extraia o melhor de cada IA e entregue UMA resposta final clara, objetiva e assertiva em PT-BR."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=redact_pii_and_secrets(
                        f"Pergunta original: {prompt}\n\nRespostas paralelas:\n{dossier}"
                    ),
                ),
            ]
            synth_res = self._invoke_single(
                lead_provider,
                synth_messages,
                max_tokens=620,
                enable_thinking=False,
            )
            if synth_res.success and synth_res.content:
                return synth_res.content, f"consenso({lead_provider.provider_name})"

        # Fallback determinístico sem chamada extra: apresenta resposta líder + nota das demais IAs
        lead = succeeded[0]
        others = ", ".join(f"{r.provider} ({r.latency_ms:.0f}ms)" for r in succeeded[1:])
        combined = f"{lead.content}\n\n[Revisão cruzada Multi-IA: {lead.provider} ({lead.latency_ms:.0f}ms) + {others}]"
        return combined, f"merge({lead.provider})"

    def dispatch_parallel_tasks(self, tasks: list[tuple[str, str]]) -> list[dict[str, Any]]:
        """Distribui subtarefas independentes [(titulo, prompt), ...] entre as IAs disponíveis em paralelo."""
        provs = self.available_providers()
        if not provs or not tasks:
            return []
        outputs: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=min(len(tasks), self._max_parallel), thread_name_prefix="jarvis-multiai-task") as pool:
            futs = {}
            for idx, (title, task_prompt) in enumerate(tasks):
                prov = provs[idx % len(provs)]
                msgs = [
                    LLMMessage(role="system", content="Responda de forma objetiva e técnica em PT-BR."),
                    LLMMessage(role="user", content=redact_pii_and_secrets(task_prompt)),
                ]
                futs[pool.submit(self._invoke_single, prov, msgs, max_tokens=420, enable_thinking=False)] = (title, prov.provider_name)
            for fut in as_completed(futs):
                title, prov_name = futs[fut]
                res = fut.result()
                rec = {"title": title, "assigned_provider": prov_name, **res.to_dict()}
                outputs.append(rec)
                self._publish("multi_ai.provider_done", rec)
        return outputs
