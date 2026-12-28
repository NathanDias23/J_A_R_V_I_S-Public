# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenJarvis (https://github.com/open-jarvis/OpenJarvis), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): MultiProviderLLMRouter wiring, loopback-only probes and AuditLogger SHA-256.
"""Adaptador OpenJarvis Core integrado ao MultiProviderLLMRouter, AgentFactory e Fortress Guard."""

from __future__ import annotations

import json
import logging
import re
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from core.logging_config import AuditLogger
from core.security import redact_secrets
from integrations.openjarvis.loop_guard import AgentLoopGuard, LoopGuardConfig
from integrations.openjarvis.skill_catalog import OpenSkillCatalog
from integrations.openjarvis.telemetry import OpenJarvisTraceStore, TraceRecord

OPENJARVIS_PRESETS: dict[str, dict[str, Any]] = {
    "chat-simple": {
        "name": "Chat Local Ultra-Leve",
        "mode": "local_first",
        "max_steps": 1,
        "description": "Conversa rápida priorizando modelos locais/rápidos sem overhead de ferramentas.",
    },
    "deep-research": {
        "name": "Pesquisa Multi-Salto com Citações",
        "mode": "hybrid_dag",
        "max_steps": 4,
        "description": "Decompõe a pesquisa em subpassos, cruza fontes locais e nuvem e sintetiza evidências.",
    },
    "code-assistant": {
        "name": "Assistente de Engenharia Local-First",
        "mode": "hybrid_dag",
        "max_steps": 4,
        "description": "Análise, refatoração e validação de código com LoopGuard e auditoria Fortress.",
    },
    "morning-digest": {
        "name": "Briefing Matinal Integrado",
        "mode": "scheduled",
        "max_steps": 3,
        "description": "Consolida agenda, lembretes, finanças e notícias em resumo falado curto.",
    },
    "scheduled-monitor": {
        "name": "Monitor Contínuo com Memória",
        "mode": "continuous",
        "max_steps": 3,
        "description": "Vigilância recorrente com compressão de contexto e registro em TraceStore.",
    },
}

_LOCAL_ENGINE_DEFAULTS: tuple[tuple[str, str], ...] = (
    ("ollama", "http://127.0.0.1:11434"),
    ("vllm", "http://127.0.0.1:8000"),
    ("llamacpp", "http://127.0.0.1:8080"),
    ("lmstudio", "http://127.0.0.1:1234"),
)

_LOCAL_PROVIDERS = frozenset({"ollama", "local", "vllm", "llamacpp", "lmstudio"})


@dataclass(frozen=True)
class OpenJarvisConfig:
    """Configuração do adaptador OpenJarvis Core (chave liga/desliga no config.json)."""

    enabled: bool = True
    local_engine_url: str = "http://127.0.0.1:11434"
    default_preset: str = "chat-simple"
    trace_store_enabled: bool = True
    loop_guard_max_identical: int = 3
    loop_guard_poll_budget: int = 5
    skills_dir: str = "skills/openjarvis"


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
        return host in {"127.0.0.1", "localhost", "::1"}
    except ValueError:
        return False


def _probe_tcp_loopback(url: str, timeout: float = 0.25) -> bool:
    if not _is_loopback_url(url):
        return False
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _extract_json_block(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None


class OpenJarvisAdapter:
    """Encapsula os melhores diferenciais do OpenJarvis atrás de interface limpa e blindada."""

    def __init__(
        self,
        config: OpenJarvisConfig,
        *,
        base_dir: Path,
        data_dir: Path,
        llm: Any = None,
        audit_logger: AuditLogger | None = None,
        event_bus: Any = None,
    ) -> None:
        self._config = config
        self._enabled = bool(config.enabled)
        self._base_dir = Path(base_dir).resolve()
        self._data_dir = Path(data_dir).resolve()
        self._llm = llm
        self._audit = audit_logger
        self._event_bus = event_bus
        self._logger = logging.getLogger("jarvis.integrations.openjarvis")

        # Loopback estrito (Fortress Guard)
        self._local_url = config.local_engine_url if _is_loopback_url(config.local_engine_url) else "http://127.0.0.1:11434"
        self._active_preset = config.default_preset if config.default_preset in OPENJARVIS_PRESETS else "chat-simple"

        # Lazy TraceStore + LoopGuard + OpenSkillCatalog (zero I/O pesado no boot!)
        self.trace_store = OpenJarvisTraceStore(self._data_dir / "openjarvis_traces.db")
        self.loop_guard = AgentLoopGuard(
            LoopGuardConfig(
                enabled=True,
                max_identical_calls=max(2, int(config.loop_guard_max_identical)),
                poll_tool_budget=max(3, int(config.loop_guard_poll_budget)),
            )
        )
        skills_path = Path(config.skills_dir)
        if not skills_path.is_absolute():
            skills_path = (self._base_dir / skills_path).resolve()
        self.skill_catalog = OpenSkillCatalog([skills_path])

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def active_preset(self) -> str:
        return self._active_preset

    @property
    def local_engine_url(self) -> str:
        return self._local_url

    def set_enabled(self, enabled: bool, *, user_id: str = "local_user", channel: str = "terminal") -> tuple[bool, str]:
        self._enabled = bool(enabled)
        if self._audit is not None:
            self._audit.record(
                action="openjarvis_toggle",
                target="openjarvis_core",
                status="success",
                details=f"OpenJarvis Core {'ativado' if self._enabled else 'desativado'}.",
                user_id=user_id,
                channel=channel,
            )
        return True, f"OpenJarvis Core {'ATIVADO' if self._enabled else 'DESATIVADO'}."

    def set_preset(self, preset_name: str, *, user_id: str = "local_user", channel: str = "terminal") -> tuple[bool, str]:
        clean = (preset_name or "").strip().lower().replace("_", "-")
        if clean not in OPENJARVIS_PRESETS:
            avail = ", ".join(sorted(OPENJARVIS_PRESETS))
            return False, f"Preset '{preset_name}' inválido. Disponíveis: {avail}."
        self._active_preset = clean
        if self._audit is not None:
            self._audit.record(
                action="openjarvis_preset",
                target=clean,
                status="success",
                details=f"Preset alterado para {clean}",
                user_id=user_id,
                channel=channel,
            )
        info = OPENJARVIS_PRESETS[clean]
        return True, f"Preset OpenJarvis definido para '{clean}' ({info['name']}): {info['description']}"

    def probe_local_engines(self) -> dict[str, dict[str, Any]]:
        """Inspeciona sob demanda motores locais de inferência em 127.0.0.1 (sem rede externa)."""
        results: dict[str, dict[str, Any]] = {}
        for name, default_url in _LOCAL_ENGINE_DEFAULTS:
            url = self._local_url if name == "ollama" else default_url
            up = _probe_tcp_loopback(url, timeout=0.2)
            results[name] = {"url": url, "online": up}
        return results

    def record_execution_trace(
        self,
        *,
        query: str,
        agent: str,
        provider: str,
        model: str,
        result_text: str,
        latency_ms: float,
        outcome: str = "ok",
        metadata: dict[str, Any] | None = None,
    ) -> str | None:
        """Grava execução no TraceStore FTS5 quando habilitado."""
        if not self._enabled or not self._config.trace_store_enabled:
            return None
        tokens_est = max(1, (len(query or "") + len(result_text or "")) // 4)
        is_local = (provider or "").strip().lower() in _LOCAL_PROVIDERS
        rec = TraceRecord(
            query=query,
            agent=agent,
            provider=provider or "local",
            model=model or "unknown",
            is_local=is_local,
            result_preview=result_text,
            latency_ms=latency_ms,
            tokens_est=tokens_est,
            outcome=outcome,
            metadata=metadata or {},
        )
        return self.trace_store.record(rec)

    def run_conductor_plan(
        self,
        goal: str,
        *,
        user_id: str = "local_user",
        channel: str = "terminal",
    ) -> dict[str, Any]:
        """Executa planejamento híbrido DAG (local/rápido → nuvem) inspirado no OpenJarvis Conductor."""
        clean_goal = (goal or "").strip()
        if not self._enabled:
            return {"ok": False, "text": "OpenJarvis Core está desativado. Use 'ativar openjarvis' primeiro."}
        if not clean_goal:
            return {"ok": False, "text": "Informe o objetivo para o OpenJarvis Conductor planejar."}

        t0 = time.perf_counter()
        self.loop_guard.reset()
        verdict = self.loop_guard.check_call("conductor_plan", clean_goal[:160])
        if verdict.blocked:
            return {"ok": False, "text": f"Bloqueado pelo LoopGuard: {verdict.reason}"}

        # Descobre skills SKILL.md relevantes para enriquecer o plano
        matched_skills = self.skill_catalog.search(clean_goal, limit=2)
        skills_hint = ""
        if matched_skills:
            skills_hint = "\nSkills locais relevantes: " + "; ".join(
                f"{s.name} ({s.description})" for s in matched_skills
            )

        steps: list[dict[str, Any]] = []
        final_answer = ""
        provider_used = "local"
        model_used = "deterministic-dag"

        llm_ready = bool(
            self._llm is not None
            and callable(getattr(self._llm, "is_configured", None))
            and self._llm.is_configured()
        )
        if llm_ready:
            from core.llm_context import LLMMessage

            # Fase 1: planejamento DAG enxuto via roteador rápido (max 3 passos para baixa latência)
            planner_prompt = (
                "Decomponha o pedido abaixo em 1 a 3 passos curtos (DAG local-first). "
                'Responda APENAS JSON válido: {"steps": [{"tier": "fast"|"deep", "subtask": "..."}]}\n'
                f"Objetivo: {clean_goal}{skills_hint}"
            )
            plan_resp = self._llm.chat(
                [
                    LLMMessage(role="system", content="Você é o planejador DAG local-first do OpenJarvis Core. Responda somente JSON."),
                    LLMMessage(role="user", content=planner_prompt),
                ],
                max_tokens=260,
                enable_thinking=False,
            )
            plan_raw = plan_resp.content if (plan_resp and plan_resp.success) else ""
            parsed = _extract_json_block(plan_raw)
            raw_steps = (parsed or {}).get("steps") if isinstance(parsed, dict) else None
            if isinstance(raw_steps, list) and raw_steps:
                for idx, st in enumerate(raw_steps[:3], start=1):
                    if isinstance(st, dict) and str(st.get("subtask", "")).strip():
                        tier = "deep" if str(st.get("tier", "fast")).lower() == "deep" else "fast"
                        steps.append({"step": idx, "tier": tier, "subtask": str(st["subtask"]).strip()})

            if not steps:
                steps = [{"step": 1, "tier": "fast", "subtask": clean_goal}]

            # Fase 2: execução protegida pelo LoopGuard
            prior_context: list[str] = []
            last_resp = None
            for st in steps:
                v = self.loop_guard.check_call(f"conductor_step_{st['tier']}", st["subtask"][:120])
                if v.blocked:
                    st["output"] = f"[Interrompido pelo LoopGuard: {v.reason}]"
                    break
                ctx_block = "\n".join(prior_context[-2:])
                user_msg = (
                    f"Objetivo geral: {clean_goal}\n"
                    f"Passo atual ({st['step']}/{len(steps)}): {st['subtask']}\n"
                    + (f"Contexto anterior:\n{ctx_block}" if ctx_block else "")
                )
                last_resp = self._llm.chat(
                    [
                        LLMMessage(
                            role="system",
                            content="Execute o passo com precisão, concisão em pt-BR e sem inventar fatos.",
                        ),
                        LLMMessage(role="user", content=user_msg),
                    ],
                    max_tokens=500,
                    enable_thinking=(st["tier"] == "deep"),
                )
                out = last_resp.content if (last_resp and last_resp.success) else ""
                st["output"] = redact_secrets(out or "(sem resposta do modelo)")
                prior_context.append(f"Passo {st['step']} ({st['subtask']}): {st['output']}")

            final_answer = steps[-1].get("output", "")
            if last_resp and last_resp.success:
                provider_used = str(last_resp.provider or "cloud")
                model_used = str(last_resp.model or "llm")
            else:
                rep = self._llm.status_report()
                provider_used = str(rep.get("provider") or "cloud")
                model_used = str(rep.get("fast_model") or rep.get("model") or "llm")
        else:
            # Modo offline determinístico (sem LLM configurado)
            steps = [
                {"step": 1, "tier": "local", "subtask": f"Diagnosticar objetivo: {clean_goal}", "output": "Escopo validado localmente."},
                {"step": 2, "tier": "local", "subtask": "Consultar skills e traces locais", "output": f"{len(matched_skills)} skill(s) SKILL.md compatível(is)."},
            ]
            final_answer = (
                f"Plano DAG OpenJarvis (modo offline local-first) preparado para '{clean_goal}' "
                f"com {len(steps)} passos e {len(matched_skills)} skill(s) local(is)."
            )

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        trace_id = self.record_execution_trace(
            query=clean_goal,
            agent="openjarvis_core",
            provider=provider_used,
            model=model_used,
            result_text=final_answer,
            latency_ms=latency_ms,
            metadata={"preset": self._active_preset, "steps": len(steps)},
        )
        if self._audit is not None:
            self._audit.record(
                action="openjarvis_conductor",
                target=self._active_preset,
                status="success",
                details=f"DAG {len(steps)} passo(s) em {latency_ms}ms | trace={trace_id}",
                user_id=user_id,
                channel=channel,
            )

        return {
            "ok": True,
            "trace_id": trace_id,
            "preset": self._active_preset,
            "steps": steps,
            "latency_ms": latency_ms,
            "provider": provider_used,
            "matched_skills": [s.name for s in matched_skills],
            "text": final_answer,
        }

    def status_dict(self, probe_engines: bool = False) -> dict[str, Any]:
        eff = self.trace_store.efficiency_snapshot()
        skills = self.skill_catalog.list_skills(include_flagged=False)
        engines = self.probe_local_engines() if probe_engines else {}
        online_engines = [k for k, v in engines.items() if v.get("online")]
        return {
            "enabled": self._enabled,
            "active_preset": self._active_preset,
            "available_presets": sorted(OPENJARVIS_PRESETS.keys()),
            "local_engine_url": self._local_url,
            "local_engines": engines,
            "online_local_engines": online_engines,
            "catalog_skills_count": len(skills),
            "catalog_skills": [s.name for s in skills[:12]],
            "efficiency": eff.to_dict(),
        }

    def close(self) -> None:
        self.trace_store.close()
