"""Listener de Wake-Word contínua v9.0 ('Ei, JARVIS') com validação rígida anti-falsos-disparos e AudioGate."""

from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable

from core.config import VoiceConfig
from core.router import normalize_text
from voice.audio_gate import AudioGateController
from voice.hands_free import encode_pcm16_wav
from voice.neural_wake import AdaptiveSpeechVad, NeuralWakeWordDetector

try:
    import numpy as np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

try:
    import sounddevice as sd  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    sd = None  # type: ignore[assignment]

# Alucinações clássicas do Whisper em silêncio/ruído de fundo que NUNCA devem acionar comandos
_WHISPER_PHANTOM_NOISE: frozenset[str] = frozenset(
    {
        "obrigado",
        "obrigada",
        "obrigado por assistir",
        "legendas pela comunidade",
        "legendas",
        "tchau",
        "ate logo",
        "inscreva se",
        "amara org",
        "subtitles by",
        "thank you",
        "thanks for watching",
    }
)


class VoiceWakeWordListener:
    """Escuta contínua local-VAD para wake-word ('Ei, JARVIS') com proteção rígida contra falsos disparos.

    Regras v9.0 anti-falsos-disparos:
    - Respeita `trigger_mode`: em `'push_to_talk'`, nunca ativa escuta contínua automática;
    - Exige correspondência rígida de wake-word NO INÍCIO da fala (opcional saudação 'ei/oi/olá/hey/ok/fala'
      + vírgula opcional) ou vocativo final explícito com vírgula; descarta menções casuais no meio de
      conversas aleatórias (ex.: 'eu assisti um vídeo sobre o jarvis ontem' -> DESCARTADO);
    - Exige score/confiança mínima de VAD espectral + duração mínima vocal (>= 240ms) antes de transcrever;
    - Usa block_size=1280 (80ms @ 16kHz), exatamente compatível com openWakeWord ONNX;
    - Bloqueia 100% durante SPEAKING + cooldown pós-fala via AudioGate.
    """

    def __init__(
        self,
        voice_config: VoiceConfig,
        wake_word: str,
        voice_controller: Any,
        audio_gate: AudioGateController | None = None,
        on_wake: Callable[[str], None] | None = None,
        event_bus: Any = None,
        energy_threshold: float = 0.024,
        min_confidence: float | None = None,
    ) -> None:
        self._config = voice_config
        self._wake_norm = normalize_text(wake_word or "jarvis") or "jarvis"
        self._voice = voice_controller
        self._audio_gate = audio_gate
        self._on_wake = on_wake
        self._event_bus = event_bus
        self._energy_threshold = max(0.010, float(energy_threshold))
        self._min_confidence = max(
            0.40,
            min(
                0.95,
                float(
                    min_confidence
                    if min_confidence is not None
                    else getattr(voice_config, "wake_min_confidence", 0.65)
                ),
            ),
        )
        self._trigger_mode = str(getattr(voice_config, "trigger_mode", "strict_wake") or "strict_wake").strip().lower()
        if self._trigger_mode not in {"strict_wake", "push_to_talk"}:
            self._trigger_mode = "strict_wake"
        self._enabled = (
            bool(getattr(voice_config, "wake_word_listener_enabled", False))
            and self._trigger_mode != "push_to_talk"
        )
        self._logger = logging.getLogger("jarvis.voice.wake_listener")

        self._running = False
        self._paused_for_turn = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._triggers_count = 0
        self._rejected_false_triggers = 0
        self._last_trigger_ts = 0.0
        self._last_error = ""
        self._vad = AdaptiveSpeechVad(base_threshold=self._energy_threshold, speech_ratio_min=0.45)
        self._neural_wake = NeuralWakeWordDetector(
            wake_word=f"hey_{self._wake_norm}",
            threshold=self._min_confidence,
        )

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def trigger_mode(self) -> str:
        return self._trigger_mode

    def set_trigger_mode(self, mode: str) -> tuple[bool, str]:
        """Alterna entre `'strict_wake'` (wake-word rígido) e `'push_to_talk'` (somente botão manual)."""
        clean = (mode or "").strip().lower()
        aliases = {
            "strict_wake": "strict_wake",
            "strict": "strict_wake",
            "wake": "strict_wake",
            "push_to_talk": "push_to_talk",
            "ptt": "push_to_talk",
            "manual": "push_to_talk",
        }
        resolved = aliases.get(clean)
        if resolved is None:
            return False, "Modo de disparo inválido. Use 'strict_wake' ou 'push_to_talk'."
        self._trigger_mode = resolved
        if resolved == "push_to_talk" and self._running:
            self.stop()
            return True, "Modo Push-to-Talk ativado: escuta contínua desligada (zero falsos disparos)."
        return True, f"Modo de disparo de voz definido para '{resolved}'."

    def extract_wake_command(
        self,
        transcript: str,
        vad_confidence: float = 1.0,
    ) -> tuple[bool, str]:
        """Valida de forma RÍGIDA se a transcrição inicia com a wake-word (ou vocativo explícito).

        Descarta:
        - Eco recente do próprio JARVIS;
        - Alucinações conhecidas do Whisper em ruído de fundo;
        - Menções casuais à palavra 'jarvis' no meio de uma conversa aleatória;
        - Quadros abaixo do limiar mínimo de confiança espectral (`min_confidence`).
        """
        clean = (transcript or "").strip()
        if not clean:
            return False, ""
        if vad_confidence < (self._min_confidence * 0.75):
            self._rejected_false_triggers += 1
            return False, ""
        if self._audio_gate is not None and self._audio_gate.is_probable_echo(clean):
            return False, ""

        norm = normalize_text(clean)
        if not norm or norm in _WHISPER_PHANTOM_NOISE:
            self._rejected_false_triggers += 1
            return False, ""

        # Regra rígida 1: wake-word DEVE estar no início da frase (com saudação curta opcional + vírgula opcional)
        strict_start = re.compile(
            rf"^(?:(?:ei|ey|oi|ola|ok|hey|fala)[,!]?\s+)?{re.escape(self._wake_norm)}\b[\s,.:;!?-]*(.*)$"
        )
        m = strict_start.match(norm)
        if m:
            inline_norm = m.group(1).strip()
            raw_match = re.search(
                rf"^(?:(?:ei|ey|oi|ol[aá]|ok|hey|fala)[,!]?\s+)?{re.escape(self._wake_norm)}\b[\s,.:;!?-]*(.*)$",
                clean,
                re.IGNORECASE,
            )
            inline_raw = raw_match.group(1).strip() if raw_match else inline_norm
            return True, inline_raw

        # Regra rígida 2: vocativo final APENAS se precedido por vírgula explícita e frase curta de comando (<= 7 palavras)
        m_voc = re.match(
            rf"^([^,]{{2,70}}),\s*{re.escape(self._wake_norm)}[\s?!.]*$",
            clean,
            re.IGNORECASE,
        )
        if m_voc:
            candidate_cmd = m_voc.group(1).strip()
            if 1 <= len(candidate_cmd.split()) <= 7:
                return True, candidate_cmd

        # Qualquer menção casual no meio de conversa aleatória é descartada!
        self._rejected_false_triggers += 1
        return False, ""

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._trigger_mode == "push_to_talk":
                self._enabled = False
                return False, "Modo Push-to-Talk ativo. Altere para 'strict_wake' para habilitar escuta contínua."
            if self._running:
                return True, "Escuta contínua de wake-word já está ativa."
            if self._thread is not None and self._thread.is_alive():
                return False, "Thread anterior de wake-word ainda está encerrando; tente novamente em 1 segundo."
            if sd is None or np is None:
                self._last_error = "sounddevice/numpy não instalados."
                return False, "Escuta contínua indisponível: instale sounddevice e numpy."
            self._enabled = True
            self._paused_for_turn = False
            self._stop_event.clear()
            self._running = True
            self._last_error = ""
            self._thread = threading.Thread(target=self._run_loop, name="jarvis-wake-word", daemon=True)
            self._thread.start()
        return True, (
            f"Escuta contínua rígida ativada (diga 'Ei, {self._wake_norm.upper()}' — "
            f"confiança mín. {int(self._min_confidence * 100)}% + bloqueio anti-eco ativo)."
        )

    def stop(self, keep_enabled_flag: bool = False) -> tuple[bool, str]:
        with self._lock:
            if not keep_enabled_flag:
                self._enabled = False
            self._paused_for_turn = bool(keep_enabled_flag)
            self._running = False
            self._stop_event.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.5)
        return True, "Escuta contínua de wake-word desativada."

    def set_enabled(self, enabled: bool) -> tuple[bool, str]:
        return self.start() if enabled else self.stop()

    def _run_loop(self) -> None:
        sample_rate = 16000
        block_size = 1280  # 80ms @ 16kHz — tamanho exato esperado por openWakeWord
        max_clip_blocks = 28  # ~2.24s max por janela de wake-word
        silence_blocks_to_end = 6  # ~480ms silêncio encerra clipe
        min_voiced_blocks = 3  # >= 240ms de fala espectral contínua para evitar ruídos soltos

        while not self._stop_event.is_set():
            if self._trigger_mode == "push_to_talk":
                break
            if self._audio_gate is not None and self._audio_gate.is_mic_blocked()[0]:
                time.sleep(0.12)
                continue
            try:
                frames: list[Any] = []
                vad_scores: list[float] = []
                speech_started = False
                speech_streak = 0
                silence_streak = 0

                neural_ready = self._neural_wake.load_if_available()
                neural_triggered = False

                with sd.InputStream(  # type: ignore[union-attr]
                    samplerate=sample_rate,
                    channels=1,
                    dtype="int16",
                    blocksize=block_size,
                    device=self._config.mic_device_index,
                ) as stream:
                    while not self._stop_event.is_set():
                        data, _overflow = stream.read(block_size)
                        if self._audio_gate is not None and self._audio_gate.is_mic_blocked()[0]:
                            # Continua drenando o buffer do stream sem acumular frames durante fala/cooldown!
                            frames.clear()
                            vad_scores.clear()
                            speech_started = False
                            speech_streak = 0
                            silence_streak = 0
                            continue
                        arr = data[:, 0] if data.ndim > 1 else data
                        if neural_ready:
                            hit, n_score = self._neural_wake.score_frame(arr)
                            if hit and n_score >= self._min_confidence:
                                neural_triggered = True
                                break
                        arr_f = arr.astype(np.float32) / 32768.0  # type: ignore[union-attr]
                        is_voiced, vscore = self._vad.evaluate(arr_f, sample_rate=sample_rate)
                        if not speech_started:
                            if is_voiced:
                                speech_streak += 1
                                frames.append(arr.copy())
                                vad_scores.append(vscore)
                                if speech_streak >= min_voiced_blocks:
                                    speech_started = True
                                    silence_streak = 0
                            else:
                                speech_streak = 0
                                frames.clear()
                                vad_scores.clear()
                        else:
                            frames.append(arr.copy())
                            if is_voiced:
                                vad_scores.append(vscore)
                                silence_streak = 0
                            else:
                                silence_streak += 1
                            if silence_streak >= silence_blocks_to_end or len(frames) >= max_clip_blocks:
                                break

                if self._stop_event.is_set():
                    continue
                if self._audio_gate is not None and self._audio_gate.is_mic_blocked()[0]:
                    continue
                # Cooldown entre ativações (2.5s)
                if (time.monotonic() - self._last_trigger_ts) < 2.5:
                    continue

                if neural_triggered:
                    matched, inline_cmd = True, ""
                else:
                    if not speech_started or len(frames) < 5 or not vad_scores:
                        continue
                    avg_vad_conf = sum(vad_scores) / float(len(vad_scores))
                    if avg_vad_conf < (self._min_confidence * 0.75):
                        self._rejected_false_triggers += 1
                        continue
                    float_samples = np.concatenate(frames).astype(np.float32) / 32768.0  # type: ignore[union-attr]
                    wav_bytes = encode_pcm16_wav(float_samples, sample_rate=sample_rate)
                    transcript, _engine_or_err = self._voice.transcribe_audio_bytes(wav_bytes, filename="wake.wav")
                    if not transcript or not transcript.strip():
                        continue
                    matched, inline_cmd = self.extract_wake_command(transcript, vad_confidence=avg_vad_conf)

                if matched:
                    self._triggers_count += 1
                    self._last_trigger_ts = time.monotonic()
                    self._logger.info("Wake-word '%s' detectada (inline=%r).", self._wake_norm, inline_cmd)
                    if self._event_bus is not None:
                        try:
                            from core.events import Event

                            self._event_bus.publish(
                                Event(
                                    name="voice.wake_word",
                                    payload={"wake_word": self._wake_norm, "inline_command": inline_cmd},
                                )
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    if self._on_wake is not None:
                        try:
                            self._on_wake(inline_cmd)
                        except Exception as exc:  # noqa: BLE001
                            self._logger.warning("Erro no callback de wake-word: %s", exc)
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                self._logger.warning("Erro no loop de escuta contínua: %s", exc)
                time.sleep(1.0)

        self._running = False

    def status_dict(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "running": self._running,
            "trigger_mode": self._trigger_mode,
            "min_confidence": self._min_confidence,
            "wake_word": self._wake_norm,
            "triggers_count": self._triggers_count,
            "rejected_false_triggers": self._rejected_false_triggers,
            "available": sd is not None and np is not None,
            "neural_wake": self._neural_wake.status_dict(),
            "last_error": self._last_error,
        }
