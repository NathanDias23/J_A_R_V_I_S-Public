"""Engine de Resposta em 2 Estágios: ACK instantâneo (<400ms) + Streaming por sentença para TTS/HUD."""

from __future__ import annotations

import re
from dataclasses import dataclass

from core.router import normalize_text

_DELEGATION_HINTS = (
    "despachar agente",
    "acionar agente",
    "executar agente",
    "chamar agente",
    "usar agente",
    "radar de ofertas",
    "pipeline afiliados",
    "relatorio de receita",
    "relatorio receita",
    "escritorio",
)
_SENSOR_HINTS = (
    "olho de deus",
    "radar",
    "clima",
    "tempo",
    "mercado",
    "bolsa",
    "dolar",
    "euro",
    "bitcoin",
    "noticias",
    "manchetes",
    "pesquisar",
    "estudar",
    "triagem",
    "bom dia",
    "boa tarde",
    "boa noite",
    "briefing",
)
_DIAGNOSTIC_HINTS = (
    "jarvis doctor",
    "doctor",
    "diagnostico",
    "saude do pc",
    "auditoria",
    "sincronizar hd",
    "reindexar",
)
_PC_ACTION_HINTS = (
    "abrir ",
    "abre ",
    "esvaziar lixeira",
    "organizar ",
    "criar pdf",
    "criar documento",
    "executar modulo",
    "rodar modulo",
    "ver tela",
    "analisar tela",
    "enviar email",
    "enviar whatsapp",
)
_LONG_TASK_HINTS = (
    "despachar agente",
    "acionar agente",
    "pesquisar e salvar",
    "jarvis doctor",
    "olho de deus",
    "radar de ofertas",
    "pipeline afiliados",
    "relatorio de receita",
    "diagnostico pc",
    "saude do pc",
    "briefing proativo",
    "reindexar",
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+|\n+")


@dataclass(frozen=True)
class FastAckDecision:
    """Decisão ultrarrápida (<1ms) emitida antes da execução da skill/LLM."""

    ack_text: str
    category: str  # delegation | sensor | diagnostic | pc_action | quick | conversation
    is_long_task: bool
    speak_ack: bool


class FastAckEngine:
    """Classifica pedidos em <1ms para emitir confirmação imediata (Estágio 1) sem travar UX."""

    @staticmethod
    def decide(raw_text: str, user_title: str = "Senhor") -> FastAckDecision:
        norm = normalize_text(raw_text)
        if not norm:
            return FastAckDecision(
                ack_text=f"Pois não, {user_title}.",
                category="quick",
                is_long_task=False,
                speak_ack=False,
            )

        # Confirmações curtas ('sim'/'não') não devem gerar ACK falado redundante
        if norm in {"s", "sim", "confirmo", "ok", "n", "nao", "cancelar", "ajuda", "status"}:
            return FastAckDecision(
                ack_text="Entendido.",
                category="quick",
                is_long_task=False,
                speak_ack=False,
            )

        is_long = any(h in norm for h in _LONG_TASK_HINTS) or len(norm.split()) >= 14

        if any(h in norm for h in _DELEGATION_HINTS):
            return FastAckDecision(
                ack_text=f"Delegado, {user_title}.",
                category="delegation",
                is_long_task=True,
                speak_ack=True,
            )
        if any(h in norm for h in _DIAGNOSTIC_HINTS):
            return FastAckDecision(
                ack_text=f"Auditando os sistemas, {user_title}.",
                category="diagnostic",
                is_long_task=True,
                speak_ack=True,
            )
        if any(h in norm for h in _SENSOR_HINTS):
            return FastAckDecision(
                ack_text=f"Consultando os sensores, {user_title}.",
                category="sensor",
                is_long_task=is_long,
                speak_ack=is_long,
            )
        if any(norm.startswith(h) or h in norm for h in _PC_ACTION_HINTS):
            return FastAckDecision(
                ack_text=f"Em andamento, {user_title}.",
                category="pc_action",
                is_long_task=is_long,
                speak_ack=False,
            )
        return FastAckDecision(
            ack_text=f"Pois não, {user_title}.",
            category="conversation",
            is_long_task=is_long,
            speak_ack=False,
        )


class SentenceStreamBuffer:
    """Agrupa deltas de streaming do LLM em sentenças completas para síntese TTS incremental."""

    def __init__(self, min_sentence_chars: int = 24) -> None:
        self._min_chars = max(8, int(min_sentence_chars))
        self._buf = ""
        self._emitted_count = 0

    def push(self, delta: str) -> list[tuple[int, str]]:
        """Adiciona um fragmento de texto e retorna lista de `(index, sentence)` prontas para falar."""
        if not delta:
            return []
        self._buf += delta
        out: list[tuple[int, str]] = []
        while True:
            m = _SENTENCE_SPLIT_RE.search(self._buf)
            if not m:
                break
            candidate = self._buf[: m.start()].strip()
            rest = self._buf[m.end() :]
            # Se a frase ficou curta demais (ex.: "Dr." ou "1."), acumula com a próxima
            if len(candidate) < self._min_chars and rest:
                next_m = _SENTENCE_SPLIT_RE.search(rest)
                if not next_m:
                    break
                candidate = (candidate + " " + rest[: next_m.start()]).strip()
                rest = rest[next_m.end() :]
            self._buf = rest
            if candidate:
                out.append((self._emitted_count, candidate))
                self._emitted_count += 1
        return out

    def flush(self) -> list[tuple[int, str]]:
        """Libera o restante acumulado ao encerrar o stream."""
        rem = self._buf.strip()
        self._buf = ""
        if not rem:
            return []
        idx = self._emitted_count
        self._emitted_count += 1
        return [(idx, rem)]
