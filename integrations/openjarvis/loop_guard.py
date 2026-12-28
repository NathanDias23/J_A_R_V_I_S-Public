# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenJarvis (https://github.com/open-jarvis/OpenJarvis), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): pure-Python stdlib implementation adapted to J.A.R.V.I.S. message pipeline.
"""Guarda anti-loop degenerativo derivado do OpenJarvis (pure-Python stdlib).

Proteções:
1. Detecção por hash SHA-256 de chamadas idênticas repetidas (max_identical_calls);
2. Orçamento máximo por ferramenta (poll_tool_budget);
3. Detecção de ciclos ping-pong (A-B-A-B ou A-B-C-A-B-C) em janela deslizante;
4. Modo warn_before_block (alerta na 1ª ocorrência, bloqueia na repetição);
5. Compressão de contexto em 4 estágios contra estouro de janela de mensagens.
"""

from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class LoopGuardConfig:
    """Configuração do guarda anti-loop para agentes e planos multi-passo."""

    enabled: bool = True
    max_identical_calls: int = 3
    ping_pong_window: int = 6
    poll_tool_budget: int = 5
    max_context_messages: int = 80
    warn_before_block: bool = True


@dataclass(slots=True)
class LoopVerdict:
    """Resultado de uma verificação de segurança anti-loop."""

    blocked: bool = False
    warned: bool = False
    reason: str = ""
    rule: str = ""
    _warn_key: str = field(default="", repr=False, compare=False)


class AgentLoopGuard:
    """Detecta e interrompe loops degenerativos de agentes e chamadas de ferramentas."""

    def __init__(self, config: LoopGuardConfig | None = None) -> None:
        self._config = config or LoopGuardConfig()
        self._call_counts: dict[str, int] = {}
        self._per_tool_counts: dict[str, int] = {}
        self._tool_sequence: deque[str] = deque(maxlen=max(4, self._config.ping_pong_window * 2))
        self._warned_cycles: set[str] = set()

    def reset(self) -> None:
        """Reinicia contadores para uma nova sessão/execução de agente."""
        self._call_counts.clear()
        self._per_tool_counts.clear()
        self._tool_sequence.clear()
        self._warned_cycles.clear()

    def check_call(self, tool_name: str, arguments: str = "") -> LoopVerdict:
        """Avalia se a chamada de ferramenta deve prosseguir, avisar ou bloquear."""
        if not self._config.enabled:
            return LoopVerdict()

        clean_tool = (tool_name or "").strip().lower()
        verdict = self._evaluate(clean_tool, arguments or "")
        if verdict.blocked and self._config.warn_before_block:
            key = verdict._warn_key or verdict.reason
            if key not in self._warned_cycles:
                self._warned_cycles.add(key)
                return LoopVerdict(blocked=False, warned=True, reason=verdict.reason, rule=verdict.rule)
        return verdict

    def _evaluate(self, tool_name: str, arguments: str) -> LoopVerdict:
        # 1. Hash SHA-256 de chamadas idênticas
        sig = hashlib.sha256(f"{tool_name}:{arguments}".encode("utf-8", errors="ignore")).hexdigest()[:16]
        self._call_counts[sig] = self._call_counts.get(sig, 0) + 1
        if self._call_counts[sig] > self._config.max_identical_calls:
            v = LoopVerdict(
                blocked=True,
                reason=(
                    f"Chamada idêntica a '{tool_name}' repetida {self._call_counts[sig]}x "
                    f"(limite: {self._config.max_identical_calls})."
                ),
                rule="identical_call",
            )
            v._warn_key = f"identical:{sig}"
            return v

        # 2. Orçamento máximo por ferramenta
        self._per_tool_counts[tool_name] = self._per_tool_counts.get(tool_name, 0) + 1
        if self._per_tool_counts[tool_name] > self._config.poll_tool_budget:
            v = LoopVerdict(
                blocked=True,
                reason=(
                    f"Ferramenta '{tool_name}' excedeu o orçamento de chamadas "
                    f"({self._config.poll_tool_budget})."
                ),
                rule="poll_budget",
            )
            v._warn_key = f"poll:{tool_name}"
            return v

        # 3. Detecção de padrão ping-pong (A-B-A-B ou A-B-C-A-B-C)
        self._tool_sequence.append(tool_name)
        if len(self._tool_sequence) >= self._config.ping_pong_window and self._detect_ping_pong():
            v = LoopVerdict(
                blocked=True,
                reason="Padrão repetitivo ping-pong detectado na sequência de ferramentas.",
                rule="ping_pong",
            )
            v._warn_key = "ping_pong"
            return v

        return LoopVerdict()

    def _detect_ping_pong(self) -> bool:
        seq = list(self._tool_sequence)
        n = len(seq)
        for period in (2, 3):
            if n >= period * 2:
                tail = seq[-period * 2 :]
                first_half = tail[:period]
                second_half = tail[period:]
                if first_half == second_half and len(set(first_half)) > 1:
                    return True
        return False

    def compress_context(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Compressão em 4 estágios inspirada no OpenJarvis para recuperar de estouro de contexto."""
        limit = self._config.max_context_messages
        if len(messages) <= limit:
            return list(messages)

        # Estágio 1: trunca resultados antigos de ferramentas na primeira metade
        half = len(messages) // 2
        stage1: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages):
            if idx < half and str(msg.get("role", "")).lower() == "tool":
                stage1.append({**msg, "content": "[Resultado antigo truncado pelo LoopGuard]"})
            else:
                stage1.append(dict(msg))
        if len(stage1) <= limit:
            return stage1

        # Estágio 2: preserva mensagens system + janela deslizante recente
        systems = [m for m in stage1 if str(m.get("role", "")).lower() == "system"]
        non_systems = [m for m in stage1 if str(m.get("role", "")).lower() != "system"]
        keep = max(4, limit - len(systems))
        stage2 = systems + non_systems[-keep:]
        if len(stage2) <= limit:
            return stage2

        # Estágio 3: descarta mensagens tool intermediárias
        filtered = [m for m in stage2 if str(m.get("role", "")).lower() != "tool"]
        if len(filtered) <= limit:
            return filtered

        # Estágio 4: mantém apenas system + últimas 4 interações
        return systems[:2] + non_systems[-4:]
