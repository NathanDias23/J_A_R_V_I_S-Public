"""Captura de voz hands-free nativa com máquina de estados rígida e bloqueio total de auto-escuta.

Fluxo garantido:
  IDLE -> WAKE_DETECTED (confirmação breve 'Pois não, senhor.' + cooldown)
       -> LISTENING (VAD com descarte estrito se AudioGate bloqueado)
       -> THINKING (Whisper + filtro de eco/texto fantasma)
       -> EXECUTING -> SPEAKING (microfone bloqueado até término + post-speech cooldown) -> IDLE
"""

from __future__ import annotations

import inspect
import io
import logging
import queue
import threading
import time
import wave
from collections import deque
from typing import Any, Callable

from core.ack import FastAckEngine
from core.events import Event
from core.models import AssistantState, ChannelType
from core.router import normalize_text
from voice.neural_wake import AdaptiveSpeechVad

_PHANTOM_STT_TRANSCRIPTS: frozenset[str] = frozenset(
    {
        "obrigado",
        "obrigada",
        "obrigado por assistir",
        "legendas pela comunidade",
        "legendas",
        "amara org",
        "subtitles by",
        "thank you",
        "thanks for watching",
    }
)

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:
    _np = None


def encode_pcm16_wav(samples: Any, sample_rate: int = 16000) -> bytes:
    """Converte amostras mono float32 [-1.0, 1.0] em bytes WAV PCM 16-bit em memória."""
    buf = io.BytesIO()
    if _np is not None:
        arr = _np.asarray(samples, dtype=_np.float32).reshape(-1)
        clipped = _np.clip(arr, -1.0, 1.0)
        pcm16 = (clipped * 32767.0).astype(_np.int16).tobytes()
    else:
        import struct

        pcm_list = [max(-32767, min(32767, int(float(x) * 32767.0))) for x in samples]
        pcm16 = struct.pack(f"<{len(pcm_list)}h", *pcm_list)

    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16)
    return buf.getvalue()


def play_activation_chime(tone: str = "wake", sample_rate: int = 22050) -> bool:
    """Reproduz um sinal sonoro futurista ultrarrápido (~160ms) sem abrir PowerShell nem consumir RAM."""
    if _np is None:
        return False
    try:
        import sounddevice as sd  # type: ignore[import-not-found]

        dur = 0.16
        t = _np.linspace(0.0, dur, int(sample_rate * dur), endpoint=False, dtype=_np.float32)
        env = _np.sin(_np.pi * (t / dur)) ** 0.7 * _np.exp(-t * 5.0)
        if tone == "wake":
            f1, f2 = 587.33, 880.0
            wave_data = (
                0.22 * _np.sin(2.0 * _np.pi * f1 * t)
                + 0.16 * _np.sin(2.0 * _np.pi * f2 * t * (1.0 + 0.25 * t / dur))
            ) * env
        else:
            f1, f2 = 740.0, 523.25
            wave_data = (0.18 * _np.sin(2.0 * _np.pi * f1 * t) + 0.12 * _np.sin(2.0 * _np.pi * f2 * t)) * env

        sd.play(wave_data.astype(_np.float32), samplerate=sample_rate, blocking=True)
        return True
    except Exception:  # noqa: BLE001
        return False


def record_speech_vad(
    mic_device_index: int | None = None,
    sample_rate: int = 16000,
    frame_size: int = 512,
    wait_for_speech_seconds: float = 5.5,
    silence_after_speech_seconds: float = 0.95,
    max_record_seconds: float = 14.0,
    is_blocked_fn: Callable[[], tuple[bool, str]] | None = None,
    on_level: Callable[[float], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[bytes | None, dict[str, Any]]:
    """Grava a fala do usuário com VAD automático, descartando qualquer áudio se AudioGate estiver bloqueado."""
    if _np is None:
        return None, {"speech_detected": False, "error": "numpy não instalado."}
    try:
        import sounddevice as sd  # type: ignore[import-not-found]
    except ImportError:
        return None, {"speech_detected": False, "error": "sounddevice não instalado."}

    audio_q: queue.Queue[Any] = queue.Queue(maxsize=200)

    def _cb(indata, _frames, _time_info, _status) -> None:
        if is_blocked_fn is not None:
            blocked, _ = is_blocked_fn()
            if blocked:
                return
        if indata is not None and len(indata) > 0:
            mono = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
            try:
                audio_q.put_nowait(mono)
            except queue.Full:
                pass

    frame_dur = frame_size / float(sample_rate)
    pre_buffer: deque[Any] = deque(maxlen=max(6, int(0.32 / frame_dur)))
    captured: list[Any] = []

    noise_samples: list[float] = []
    noise_floor = 0.012
    spectral_vad = AdaptiveSpeechVad(base_threshold=0.015, speech_ratio_min=0.40)
    speech_started = False
    voiced_streak = 0
    silence_frames = 0
    silence_limit_frames = max(8, int(silence_after_speech_seconds / frame_dur))
    settle_frames = max(3, int(0.10 / frame_dur))  # descarta clique inicial de abertura do microfone
    calibration_frames = settle_frames + max(4, int(0.18 / frame_dur))

    started_at = time.monotonic()
    speech_started_at = 0.0
    last_level_emit_at = 0.0
    frame_idx = 0

    try:
        with sd.InputStream(
            device=mic_device_index,
            channels=1,
            samplerate=sample_rate,
            blocksize=frame_size,
            dtype="float32",
            callback=_cb,
        ):
            while True:
                now = time.monotonic()
                if cancel_event is not None and cancel_event.is_set():
                    return None, {"speech_detected": False, "cancelled": True}
                if is_blocked_fn is not None:
                    blocked, reason = is_blocked_fn()
                    if blocked:
                        return None, {"speech_detected": False, "blocked": True, "reason": reason}

                if not speech_started and (now - started_at) > wait_for_speech_seconds:
                    break
                if speech_started and (now - speech_started_at) > max_record_seconds:
                    break

                try:
                    chunk = audio_q.get(timeout=0.12)
                except queue.Empty:
                    continue

                frame_idx += 1
                if frame_idx <= settle_frames:
                    continue

                rms = float(_np.sqrt(_np.mean(chunk * chunk)))

                if on_level is not None and (now - last_level_emit_at) >= 0.065:
                    last_level_emit_at = now
                    norm_lvl = min(1.0, max(0.0, rms * 11.5))
                    try:
                        on_level(norm_lvl)
                    except Exception:  # noqa: BLE001
                        pass

                # Calibração rápida do ruído ambiente (~180ms após settle)
                if frame_idx <= calibration_frames:
                    noise_samples.append(rms)
                    pre_buffer.append(chunk)
                    if frame_idx == calibration_frames and noise_samples:
                        noise_floor = max(0.005, min(0.055, float(sum(noise_samples) / len(noise_samples))))
                    continue

                speech_thresh = max(0.014, noise_floor * 2.35)
                vad_ok, _vad_score = spectral_vad.evaluate(chunk, sample_rate=sample_rate)
                # Combina VAD espectral (300-3400Hz) com piso RMS para rejeitar ventoinha/teclado
                is_voiced = vad_ok or (rms >= max(0.028, speech_thresh * 1.45))

                if not speech_started:
                    pre_buffer.append(chunk)
                    if is_voiced:
                        voiced_streak += 1
                        if voiced_streak >= 2:
                            speech_started = True
                            speech_started_at = now
                            captured.extend(pre_buffer)
                            silence_frames = 0
                    else:
                        voiced_streak = 0
                        noise_floor = max(0.004, min(0.065, noise_floor * 0.94 + rms * 0.06))
                else:
                    captured.append(chunk)
                    if is_voiced:
                        silence_frames = 0
                    else:
                        silence_frames += 1
                        if silence_frames >= silence_limit_frames:
                            break
    except Exception as exc:  # noqa: BLE001
        return None, {"speech_detected": False, "error": str(exc)}

    if not speech_started or not captured:
        return None, {"speech_detected": False, "duration_s": 0.0}

    full_audio = _np.concatenate(captured)
    duration_s = round(len(full_audio) / float(sample_rate), 2)
    if duration_s < 0.22:
        return None, {"speech_detected": False, "duration_s": duration_s}

    wav_bytes = encode_pcm16_wav(full_audio, sample_rate=sample_rate)
    return wav_bytes, {"speech_detected": True, "duration_s": duration_s, "noise_floor": round(noise_floor, 4)}


class HandsFreeVoiceCoordinator:
    """Coordena o ciclo completo com máquina de estados rígida e proteção zero auto-escuta."""

    def __init__(
        self,
        orchestrator: Any,
        has_hud_clients: Callable[[], bool] | None = None,
        recorder_fn: Callable[..., tuple[bytes | None, dict[str, Any]]] | None = None,
        chime_fn: Callable[[str], bool] | None = None,
    ) -> None:
        self._orch = orchestrator
        self._has_hud_clients = has_hud_clients or (lambda: False)
        self._recorder = recorder_fn or record_speech_vad
        self._chime = chime_fn or play_activation_chime
        self._busy_lock = threading.Lock()
        self._resume_lock = threading.Lock()
        self._pending_resume_clap = False
        self._pending_resume_wake = False
        self._active = False
        self._cancel_event = threading.Event()
        self._logger = logging.getLogger("jarvis.voice.hands_free")

    def set_hud_clients_probe(self, probe: Callable[[], bool]) -> None:
        self._has_hud_clients = probe

    @property
    def is_listening(self) -> bool:
        return self._active

    def emit_audio_level(self, level: float, source: str = "mic") -> None:
        """Publica nível de volume normalizado [0.0, 1.0] no EventBus para reatividade do HUD."""
        clamped = round(max(0.0, min(1.0, float(level))), 3)
        self._orch.event_bus.publish(
            Event(
                name="audio.level",
                payload={"level": clamped, "source": source},
                source="hands_free",
            )
        )

    def cancel_listening(self) -> bool:
        """Cancela imediatamente uma escuta hands-free em andamento e volta para repouso."""
        was_active = self._active
        self._cancel_event.set()
        self.emit_audio_level(0.0, source="mic")
        cur_state = getattr(self._orch, "state", None)
        if was_active or cur_state in {AssistantState.LISTENING, AssistantState.WAKE_DETECTED}:
            self._orch.set_state(AssistantState.IDLE, "Escuta cancelada.")
        return was_active

    def _get_audio_gate(self) -> Any:
        gate = getattr(self._orch, "audio_gate", None)
        if gate is None and getattr(self._orch, "voice", None) is not None:
            gate = getattr(self._orch.voice, "audio_gate", None)
        return gate

    def trigger_async(self, source: str = "double_clap") -> bool:
        """Dispara uma sessão hands-free em thread dedicada respeitando o AudioGate."""
        gate = self._get_audio_gate()
        # Nunca inicia escuta automática por duas palmas enquanto JARVIS está falando ou em cooldown
        if source == "double_clap" and gate is not None:
            blocked, reason = gate.is_mic_blocked()
            if blocked:
                self._logger.debug("Trigger double_clap ignorado porque microfone está bloqueado (%s).", reason)
                return False

        if not self._busy_lock.acquire(blocking=False):
            return False
        self._cancel_event.clear()
        self._active = True
        threading.Thread(
            target=self._run_session_guarded,
            args=(source,),
            daemon=True,
            name="jarvis-hands-free",
        ).start()
        return True

    def _run_session_guarded(self, source: str) -> None:
        clap = getattr(self._orch, "clap_detector", None)
        wake = getattr(self._orch, "wake_listener", None)
        gate = self._get_audio_gate()
        if gate is not None:
            gate.set_mic_session_active(True)
        was_running = clap.pause() if clap is not None else False
        wake_was_running = bool(wake is not None and getattr(wake, "is_running", False))
        with self._resume_lock:
            if was_running:
                self._pending_resume_clap = True
            if wake_was_running:
                self._pending_resume_wake = True
        if wake_was_running and wake is not None:
            try:
                wake.stop(keep_enabled_flag=True)
            except TypeError:
                wake.stop()
            except Exception:  # noqa: BLE001
                pass
        try:
            self._execute_turn(source=source, allow_confirm_followup=True)
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro na sessão de voz hands-free: %s", exc)
            self._orch.set_state(AssistantState.IDLE, "Pronto.")
        finally:
            self._active = False
            with self._resume_lock:
                should_resume_clap = self._pending_resume_clap and clap is not None and getattr(clap, "enabled", True)
                should_resume_wake = self._pending_resume_wake and wake is not None and getattr(wake, "is_enabled", True)
            if gate is not None:
                gate.set_mic_session_active(False)
                # Só retoma sensores contínuos DEPOIS que o JARVIS terminar de falar + cooldown pós-fala!
                if should_resume_clap or should_resume_wake:
                    if gate.is_mic_blocked()[0]:
                        threading.Thread(
                            target=self._resume_sensors_after_gate,
                            args=(clap if should_resume_clap else None, wake if should_resume_wake else None, gate),
                            daemon=True,
                            name="jarvis-sensors-resume-waiter",
                        ).start()
                    else:
                        self._commit_sensor_resume(clap if should_resume_clap else None, wake if should_resume_wake else None)
            else:
                self._commit_sensor_resume(clap if should_resume_clap else None, wake if should_resume_wake else None)
            self._busy_lock.release()

    def _commit_sensor_resume(self, clap: Any, wake: Any) -> None:
        with self._resume_lock:
            if self._active:
                return
            do_clap = clap is not None and self._pending_resume_clap and getattr(clap, "enabled", True)
            do_wake = wake is not None and self._pending_resume_wake and getattr(wake, "is_enabled", True)
            if do_clap:
                self._pending_resume_clap = False
            if do_wake:
                self._pending_resume_wake = False
        if do_clap:
            clap.resume(restart_if_was_running=True)
        if do_wake:
            wake.start()

    def _resume_sensors_after_gate(self, clap: Any, wake: Any, gate: Any) -> None:
        gate.wait_until_clear(timeout_s=35.0)
        if not self._active and not gate.is_mic_blocked()[0]:
            self._commit_sensor_resume(clap, wake)

    def _execute_turn(self, source: str, allow_confirm_followup: bool) -> None:
        voice = self._orch.voice
        gate = self._get_audio_gate()

        # Se o usuário clicou manualmente no núcleo para falar, interrompe a fala anterior
        if source == "core_click" and voice is not None:
            voice.stop_speaking()

        # 1) Estado WAKE_DETECTED: confirmação breve ao acordar por duas palmas (com bloqueio estrito do microfone)
        if source == "double_clap":
            wake_greeting = getattr(self._orch.config.voice, "double_clap_greeting", "Pois não, senhor.")
            self._orch.set_state(AssistantState.WAKE_DETECTED, wake_greeting)
            if voice is not None and voice.mode.value != "text" and voice.tts_engine_name != "none":
                self._orch.set_state(AssistantState.SPEAKING, wake_greeting)
                spoken_ok = voice.speak_cached_phrase(wake_greeting)
                if not spoken_ok:
                    self._chime("wake")
                    if gate is not None:
                        gate.apply_cooldown(cooldown_ms=220)
            elif voice is None or voice.mode.value != "text":
                self._chime("wake")
                if gate is not None:
                    gate.apply_cooldown(cooldown_ms=220)
        elif source != "confirmation_followup":
            if voice is None or voice.mode.value != "text":
                self._chime("wake")
                if gate is not None:
                    gate.apply_cooldown(cooldown_ms=180)

        # Aguarda estritamente o término de qualquer fala + post-speech cooldown antes de abrir o microfone!
        if gate is not None:
            gate.wait_until_clear(timeout_s=25.0)

        # 2) Estado LISTENING: captura voz real com VAD e proteção contínua contra TTS concorrente
        if self._cancel_event.is_set():
            self._orch.set_state(AssistantState.IDLE, "Escuta cancelada.")
            return

        detail_msg = (
            "Pode falar, Senhor..."
            if source in {"double_clap", "core_click"}
            else "Aguardando sua confirmação ('sim' ou 'não'), Senhor..."
        )
        self._orch.set_state(AssistantState.LISTENING, detail_msg)

        rec_kwargs: dict[str, Any] = {
            "mic_device_index": self._orch.config.voice.mic_device_index,
            "is_blocked_fn": gate.is_mic_blocked if gate is not None else None,
        }
        try:
            sig = inspect.signature(self._recorder)
            params = sig.parameters
            accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
            if accepts_var_kw or "on_level" in params:
                rec_kwargs["on_level"] = lambda lvl: self.emit_audio_level(lvl, source="mic")
            if accepts_var_kw or "cancel_event" in params:
                rec_kwargs["cancel_event"] = self._cancel_event
        except (TypeError, ValueError):
            pass

        try:
            wav_bytes, meta = self._recorder(**rec_kwargs)
        finally:
            self.emit_audio_level(0.0, source="mic")

        if meta.get("cancelled") or self._cancel_event.is_set():
            self._orch.set_state(AssistantState.IDLE, "Escuta cancelada.")
            return
        if meta.get("blocked"):
            self._logger.debug("Captura VAD descartada por AudioGate (%s).", meta.get("reason"))
            return
        if not wav_bytes or not meta.get("speech_detected"):
            self._orch.set_state(AssistantState.IDLE, "Nenhuma fala detectada.")
            return

        # 3) Estado THINKING: transcrição via Whisper (Groq / Local)
        if voice is None:
            self._orch.set_state(AssistantState.IDLE, "Motor de voz indisponível.")
            return

        if gate is not None:
            blocked, reason = gate.is_mic_blocked()
            if blocked:
                self._logger.debug("Transcrição abortada por AudioGate (%s).", reason)
                self._orch.set_state(AssistantState.IDLE, "Pronto.")
                return

        self._orch.set_state(AssistantState.THINKING, "Transcrevendo comando de voz...")
        transcript, engine_or_err = voice.transcribe_audio_bytes(
            wav_bytes,
            filename="hands_free.wav",
        )
        if not transcript or not transcript.strip():
            self._orch.event_bus.publish(
                Event(
                    name="voice.notice",
                    payload={"message": f"Não entendi o áudio ({engine_or_err}). Tente falar um pouco mais próximo."},
                    source="hands_free",
                )
            )
            self._orch.set_state(AssistantState.IDLE, "Não foi possível transcrever.")
            return

        clean_text = transcript.strip()
        norm_clean = normalize_text(clean_text)

        # Descarta ruído/alucinações fantasma de Whisper em silêncio
        if len(norm_clean) < 2 or norm_clean in _PHANTOM_STT_TRANSCRIPTS:
            self._logger.info("Transcrição fantasma/ruído descartada: '%s'", clean_text[:60])
            self._orch.set_state(AssistantState.IDLE, "Ruído ignorado. Pronto.")
            return

        # Filtro anti-eco/texto fantasma: nunca injeta fala residual do próprio JARVIS na fila do usuário
        if gate is not None and gate.is_probable_echo(clean_text):
            self._logger.info("Transcrição descartada por proteção anti-eco: '%s'", clean_text[:80])
            self._orch.set_state(AssistantState.IDLE, "Eco ignorado. Pronto.")
            return

        self._orch.event_bus.publish(
            Event(
                name="voice.transcript",
                payload={"text": clean_text, "source": source, "engine": engine_or_err},
                source="hands_free",
            )
        )

        # 4) Estágio 1 de voz (ACK imediato em tarefas longas no modo voz local) + execução no orquestrador
        hud_connected = bool(self._has_hud_clients())
        ack = FastAckEngine.decide(clean_text, user_title=self._orch.config.assistant.user_title)
        if (
            not hud_connected
            and ack.is_long_task
            and ack.speak_ack
            and voice is not None
            and voice.mode.value != "text"
            and voice.tts_engine_name != "none"
        ):
            self._orch.set_state(AssistantState.SPEAKING, ack.ack_text)
            voice.speak_cached_phrase(ack.ack_text)

        channel = ChannelType.HUD if hud_connected else ChannelType.VOICE
        user_id = "hud_user" if hud_connected else "local_user"
        resp = self._orch.handle_input(clean_text, channel=channel, user_id=user_id)

        if hud_connected:
            tts_ready = bool(
                resp.should_speak
                and voice is not None
                and voice.mode.value != "text"
                and voice.tts_engine_name != "none"
            )
            # Pré-bloqueia o microfone ANTES de publicar o evento para o HUD — watchdog curto (8s, renovado pelo HUD em /playback start)
            if tts_ready and gate is not None and resp.text:
                gate.begin_speaking(text=resp.text, source="hud_pending", max_duration_s=8.0)

            self._orch.event_bus.publish(
                Event(
                    name="hands_free.response",
                    payload={
                        "text": resp.text,
                        "skill_name": resp.skill_name,
                        "requires_confirmation": resp.requires_confirmation,
                        "pending_confirmation": self._orch.get_pending_confirmation_summary("hud_user"),
                        "ui_action": resp.ui_action,
                        "tts_ready": tts_ready,
                    },
                    source="hands_free",
                )
            )

        # 5) Se pediu confirmação em 2 etapas, espera o JARVIS TERMINAR DE FALAR + cooldown antes de ouvir "sim"/"não"!
        if resp.requires_confirmation and allow_confirm_followup:
            if gate is not None:
                gate.wait_until_clear(timeout_s=28.0)
            else:
                time.sleep(0.8)
            self._execute_turn(source="confirmation_followup", allow_confirm_followup=False)
