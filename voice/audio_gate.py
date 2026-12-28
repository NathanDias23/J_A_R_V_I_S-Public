"""Portão rígido de áudio (AudioGateController) — garante ZERO auto-escuta (TTS -> STT/microfone).

Coordena:
- Bloqueio imediato de captura (microfone / STT / detector de duas palmas) enquanto o JARVIS fala;
- Período de guarda pós-fala configurável (post_speech_cooldown_ms, ex.: 400ms-800ms) contra eco/reverberação;
- Watchdog automático por sessão de fala (evita travamento caso uma aba HUD seja fechada durante o áudio);
- Filtro secundário de assinatura acústica/textual contra eco residual do próprio TTS;
- Sincronização determinística para reabertura segura do microfone (ex.: follow-up de confirmação).
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from typing import Any, Callable

from core.router import normalize_text


class AudioGateController:
    """Máquina de bloqueio duplex de áudio: enquanto o JARVIS fala (ou em cooldown), o microfone descarta tudo."""

    def __init__(
        self,
        post_speech_cooldown_ms: int = 650,
        echo_window_seconds: float = 4.5,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._cooldown_s = max(0.25, min(3.0, int(post_speech_cooldown_ms) / 1000.0))
        self._echo_window_s = max(1.0, float(echo_window_seconds))
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._logger = logging.getLogger("jarvis.voice.audio_gate")

        # Sessões ativas de fala: session_id -> (expires_at, source)
        self._active_sessions: dict[str, tuple[float, str]] = {}
        self._speaking_flag = False  # leitura atômica rápida para callback PortAudio
        self._cooldown_until = 0.0
        self._mic_session_active = False

        # Fingerprints recentes das falas do próprio JARVIS para bloquear eco residual
        self._recent_spoken: list[tuple[float, str, set[str]]] = []

        # Evento liberado quando não há fala ativa (usado por wait_until_clear)
        self._speech_idle_event = threading.Event()
        self._speech_idle_event.set()

        # Controle integrado opcional do detector de duas palmas (geração evita race condition pause/resume)
        self._clap_detector: Any = None
        self._clap_was_running = False
        self._clap_generation = 0
        self._resume_timer: threading.Timer | None = None
        self._extra_self_phrases: set[str] = set()
        self._headset_mode = False
        self._barge_in_count = 0

    @property
    def headset_mode(self) -> bool:
        return self._headset_mode

    def set_headset_mode(self, enabled: bool) -> None:
        """No modo fone de ouvido, barge-in fica liberado com cooldown reduzido (sem vazamento acústico)."""
        with self._lock:
            self._headset_mode = bool(enabled)

    def request_barge_in(self, stop_tts_fn: Callable[[], Any] | None = None) -> dict[str, Any]:
        """Interrompe a fala ativa com segurança (Barge-In) e libera o microfone rapidamente."""
        was_speaking = self.is_speaking()
        if stop_tts_fn is not None:
            try:
                stop_tts_fn()
            except Exception as exc:  # noqa: BLE001
                self._logger.debug("Erro ao interromper TTS em barge-in: %s", exc)
        cooldown_ms = 60 if self._headset_mode else 140
        with self._lock:
            self._barge_in_count += 1
            # Permite reduzir o cooldown anterior em Barge-In (ex.: 150ms -> 60ms no modo Fone)
            self._cooldown_until = self._clock() + (cooldown_ms / 1000.0)
        self.force_clear(cooldown_ms=cooldown_ms)
        return {
            "interrupted": was_speaking,
            "cooldown_ms": cooldown_ms,
            "headset_mode": self._headset_mode,
            "barge_in_count": self._barge_in_count,
        }

    def register_self_phrase(self, phrase: str) -> None:
        norm = normalize_text(phrase)
        if norm:
            with self._lock:
                self._extra_self_phrases.add(norm)

    @property
    def post_speech_cooldown_ms(self) -> int:
        return int(round(self._cooldown_s * 1000))

    def set_post_speech_cooldown_ms(self, ms: int) -> None:
        with self._lock:
            self._cooldown_s = max(0.25, min(3.0, int(ms) / 1000.0))

    def attach_clap_detector(self, clap_detector: Any) -> None:
        with self._lock:
            self._clap_detector = clap_detector

    def set_mic_session_active(self, active: bool) -> None:
        """Indica se o gravador hands-free (VAD) está ocupando o microfone."""
        with self._lock:
            self._mic_session_active = bool(active)

    def _prune_expired_locked(self, now: float) -> bool:
        expired = [sid for sid, (exp, _src) in self._active_sessions.items() if exp <= now]
        for sid in expired:
            self._active_sessions.pop(sid, None)
            self._logger.debug("Sessão TTS expirada por watchdog: %s", sid)
        became_idle = False
        if expired and not self._active_sessions:
            self._speaking_flag = False
            self._speech_idle_event.set()
            became_idle = True
        elif not self._active_sessions:
            self._speaking_flag = False
            self._speech_idle_event.set()
        return became_idle

    def _record_spoken_text_locked(self, text: str, now: float) -> None:
        norm = normalize_text(text)
        if not norm:
            return
        tokens = {t for t in re.findall(r"[a-z0-9]{2,}", norm)}
        self._recent_spoken.append((now, norm, tokens))
        # Mantém apenas últimas 6 falas recentes
        cutoff = now - max(20.0, self._echo_window_s * 4.0)
        self._recent_spoken = [item for item in self._recent_spoken if item[0] >= cutoff][-6:]

    def begin_speaking(
        self,
        session_id: str | None = None,
        text: str = "",
        source: str = "local",
        max_duration_s: float = 90.0,
    ) -> str:
        """Ativa o bloqueio estrito de microfone/STT enquanto o JARVIS está falando."""
        sid = (session_id or "").strip() or f"{source}_{uuid.uuid4().hex[:8]}"
        now = self._clock()
        expires_at = now + max(2.0, float(max_duration_s))

        clap_to_pause = None
        with self._lock:
            self._prune_expired_locked(now)
            if self._resume_timer is not None:
                self._resume_timer.cancel()
                self._resume_timer = None
            self._clap_generation += 1
            was_empty = not self._active_sessions
            self._active_sessions[sid] = (expires_at, source)
            self._speaking_flag = True
            self._speech_idle_event.clear()
            if text:
                self._record_spoken_text_locked(text, now)
            if was_empty and self._clap_detector is not None and not self._mic_session_active:
                clap_to_pause = self._clap_detector

        if clap_to_pause is not None:
            try:
                if clap_to_pause.running:
                    paused_ok = bool(clap_to_pause.pause())
                    if paused_ok:
                        need_immediate_resume = False
                        with self._lock:
                            if self._active_sessions:
                                self._clap_was_running = True
                            else:
                                need_immediate_resume = not self._mic_session_active
                        if need_immediate_resume:
                            self._schedule_clap_resume(self._cooldown_s + 0.05)
            except Exception as exc:  # noqa: BLE001
                self._logger.debug("Falha ao pausar clap detector durante TTS: %s", exc)

        return sid

    def apply_cooldown(self, cooldown_ms: int | None = None) -> None:
        """Aplica período de guarda pós-chime/transição SEM limpar sessões TTS concorrentes."""
        now = self._clock()
        cd_s = self._cooldown_s if cooldown_ms is None else max(0.0, min(3.0, int(cooldown_ms) / 1000.0))
        with self._lock:
            self._cooldown_until = max(self._cooldown_until, now + cd_s)

    def end_speaking(
        self,
        session_id: str | None = None,
        cooldown_ms: int | None = None,
        source: str | None = None,
    ) -> None:
        """Encerra a sessão de fala e inicia imediatamente o período de guarda pós-fala."""
        now = self._clock()
        cd_s = self._cooldown_s if cooldown_ms is None else max(0.0, min(3.0, int(cooldown_ms) / 1000.0))

        schedule_resume = False
        with self._lock:
            if session_id:
                self._active_sessions.pop(session_id, None)
            elif source:
                for sid in [k for k, (_e, s) in self._active_sessions.items() if s == source]:
                    self._active_sessions.pop(sid, None)
            else:
                self._active_sessions.clear()

            # Também limpa qualquer sessão provisória hud_pending quando o HUD confirma término
            if source == "hud" or (session_id and session_id.startswith("hud")):
                for sid in [k for k, (_e, s) in self._active_sessions.items() if s == "hud_pending"]:
                    self._active_sessions.pop(sid, None)

            self._prune_expired_locked(now)
            # Atualiza timestamp da última fala para a janela de filtro de eco
            if self._recent_spoken:
                _t, norm, tokens = self._recent_spoken[-1]
                self._recent_spoken[-1] = (now, norm, tokens)

            if not self._active_sessions:
                self._speaking_flag = False
                self._cooldown_until = max(self._cooldown_until, now + cd_s)
                self._speech_idle_event.set()
                if self._clap_detector is not None and self._clap_was_running and not self._mic_session_active:
                    schedule_resume = True

        if schedule_resume:
            self._schedule_clap_resume(cd_s + 0.05)

    def force_clear(self, cooldown_ms: int = 150) -> None:
        """Usado ao usuário interromper manualmente a fala do JARVIS (botão Silenciar / Push-to-Talk)."""
        self.end_speaking(session_id=None, cooldown_ms=cooldown_ms)

    def _schedule_clap_resume(self, delay_s: float) -> None:
        with self._lock:
            gen = self._clap_generation

        def _do_resume() -> None:
            clap = None
            with self._lock:
                if gen != self._clap_generation:
                    return
                now = self._clock()
                self._prune_expired_locked(now)
                if self._active_sessions or self._mic_session_active or now < self._cooldown_until:
                    return
                if self._clap_was_running and self._clap_detector is not None:
                    clap = self._clap_detector
                    self._clap_was_running = False
            if clap is not None:
                try:
                    clap.resume(restart_if_was_running=True)
                except Exception as exc:  # noqa: BLE001
                    self._logger.debug("Erro ao retomar clap detector após cooldown: %s", exc)

        with self._lock:
            if self._resume_timer is not None:
                self._resume_timer.cancel()
            timer = threading.Timer(max(0.05, delay_s), _do_resume)
            timer.daemon = True
            self._resume_timer = timer
            timer.start()

    def is_speaking(self) -> bool:
        """Retorna True se alguma sessão TTS (local ou HUD) está ativa."""
        if not self._speaking_flag:
            return False
        now = self._clock()
        with self._lock:
            self._prune_expired_locked(now)
            return bool(self._active_sessions)

    def is_mic_blocked(self) -> tuple[bool, str]:
        """Verificação rápida (segura para callback de áudio): bloqueia durante fala e cooldown pós-fala."""
        now = self._clock()
        schedule_resume = False
        if self._speaking_flag:
            with self._lock:
                became_idle = self._prune_expired_locked(now)
                if self._active_sessions:
                    return True, "speaking"
                if became_idle and self._clap_detector is not None and self._clap_was_running and not self._mic_session_active:
                    schedule_resume = True
        if schedule_resume:
            self._schedule_clap_resume(0.08)
        if now < self._cooldown_until:
            return True, "post_speech_cooldown"
        return False, "open"

    def remaining_cooldown_ms(self) -> int:
        rem = self._cooldown_until - self._clock()
        return max(0, int(round(rem * 1000)))

    def wait_until_clear(self, timeout_s: float = 25.0) -> bool:
        """Aguarda o término completo da fala atual + período de guarda pós-fala."""
        deadline = self._clock() + max(0.2, float(timeout_s))
        while True:
            blocked, _reason = self.is_mic_blocked()
            if not blocked:
                return True
            now = self._clock()
            if now >= deadline:
                return False
            if self.is_speaking():
                wait_slice = min(0.25, max(0.02, deadline - now))
                self._speech_idle_event.wait(timeout=wait_slice)
            else:
                rem = max(0.02, min(self._cooldown_until - now, deadline - now))
                time.sleep(min(0.15, rem))

    def is_probable_echo(self, transcript: str) -> bool:
        """Detecta eco/texto fantasma: se a transcrição reproduz a fala recém-emitida pelo JARVIS."""
        norm = normalize_text(transcript)
        if not norm:
            return True

        # Comandos curtos legítimos de confirmação nunca devem ser barrados por falsos positivos,
        # EXCETO se o microfone ainda estiver bloqueado ativamente.
        blocked, _ = self.is_mic_blocked()
        if blocked:
            return True

        now = self._clock()
        tr_tokens = [t for t in re.findall(r"[a-z0-9]{2,}", norm)]
        if not tr_tokens:
            return False

        with self._lock:
            recent = list(self._recent_spoken)
            self_phrases = {
                "pois nao senhor",
                "online as suas ordens senhor",
                "as suas ordens senhor",
                "sim senhor em que posso ajudar",
                "responda sim para confirmar ou nao para cancelar",
                "delegado senhor",
                *self._extra_self_phrases,
            }

        for ts, spoken_norm, spoken_tokens in reversed(recent):
            age = now - ts
            if age > self._echo_window_s:
                continue
            if norm in self_phrases:
                return True
            if len(norm) >= 12 and norm in spoken_norm:
                return True
            if len(tr_tokens) >= 4 and spoken_tokens:
                overlap = sum(1 for t in tr_tokens if t in spoken_tokens) / float(len(tr_tokens))
                if overlap >= 0.85:
                    return True
        return False

    def status_dict(self) -> dict[str, Any]:
        blocked, reason = self.is_mic_blocked()
        with self._lock:
            sessions = [{"id": sid, "source": src} for sid, (_exp, src) in self._active_sessions.items()]
        return {
            "speaking": self.is_speaking(),
            "mic_blocked": blocked,
            "block_reason": reason,
            "post_speech_cooldown_ms": self.post_speech_cooldown_ms,
            "remaining_cooldown_ms": self.remaining_cooldown_ms(),
            "headset_mode": self._headset_mode,
            "barge_in_count": self._barge_in_count,
            "active_sessions": sessions,
        }
