"""Controlador de voz: coordena TTS (ElevenLabs/Fish Audio/SAPI/pyttsx3), Whisper STT e cache HUD."""

from __future__ import annotations

import logging
import threading
import uuid
from collections import OrderedDict
from typing import Any

from core.config import VoiceConfig
from voice.audio_gate import AudioGateController
from voice.contracts import STTEngine, TTSEngine, VoiceMode, WakeWordDetector
from voice.engines import (
    EdgeNeuralTTSEngine,
    ElevenLabsTTSEngine,
    FishAudioTTSEngine,
    GroqWhisperSTTEngine,
    KeywordWakeWordDetector,
    LocalWhisperSTTEngine,
    NullSTTEngine,
    NullTTSEngine,
    Pyttsx3TTSEngine,
    SpeechRecognitionSTTEngine,
    WindowsSapiTTSEngine,
    _play_mp3_bytes_windows,
    _play_wav_bytes_windows,
    stop_active_local_playback,
)
from voice.speech_prep import sanitize_text_for_speech


class VoiceController:
    """Orquestra saída falada (TTS), transcrição (Whisper/STT), push-to-talk e fallback seguro."""

    def __init__(
        self,
        voice_config: VoiceConfig,
        wake_word: str = "jarvis",
        groq_key_rotator: Any = None,
        groq_base_url: str = "https://api.groq.com/openai/v1",
        tts_engine: TTSEngine | None = None,
        stt_engine: STTEngine | None = None,
        wake_detector: WakeWordDetector | None = None,
        audio_gate: AudioGateController | None = None,
    ) -> None:
        self._logger = logging.getLogger("jarvis.voice")
        self._config = voice_config
        self._groq_rotator = groq_key_rotator
        self._groq_base_url = groq_base_url
        self._audio_gate = audio_gate

        self._mode = self._parse_mode(voice_config.mode)
        self._rate = max(80, min(320, voice_config.rate))
        self._volume = max(0.0, min(1.0, voice_config.volume))
        self._wake_detector = wake_detector or KeywordWakeWordDetector(wake_word=wake_word)
        self._tts: TTSEngine = tts_engine or self._build_tts_engine(voice_config.tts_engine)
        self._stt: STTEngine = stt_engine or self._build_stt_engine(voice_config.stt_engine)
        self._audio_cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self._phrase_cache: dict[tuple[str, str], tuple[bytes, str]] = {}
        self._cache_lock = threading.Lock()
        self._edge_ready_cached = EdgeNeuralTTSEngine().is_available()
        auto_stt = self._build_stt_engine("auto")
        self._whisper_ready_cached = auto_stt.is_available() and auto_stt.name in {"whisper_local", "whisper_groq"}

    @staticmethod
    def _parse_mode(raw: str) -> VoiceMode:
        try:
            return VoiceMode(raw.strip().lower())
        except ValueError:
            return VoiceMode.TEXT

    def _build_tts_engine(self, engine_name: str) -> TTSEngine:
        name = engine_name.strip().lower()
        eleven = ElevenLabsTTSEngine(
            api_key=self._config.elevenlabs_api_key,
            voice_id=self._config.elevenlabs_voice_id,
            model_id=self._config.elevenlabs_model_id,
        )
        fish = FishAudioTTSEngine(
            api_key=self._config.fish_audio_api_key,
            voice_id=self._config.fish_audio_voice_id,
        )
        edge = EdgeNeuralTTSEngine(
            voice_name=self._config.edge_tts_voice,
            rate_offset=self._config.edge_tts_rate,
        )
        pyttsx = Pyttsx3TTSEngine()
        sapi = WindowsSapiTTSEngine()

        if name == "none":
            return NullTTSEngine()
        if name == "elevenlabs":
            return eleven if eleven.is_available() else NullTTSEngine()
        if name == "fish_audio":
            return fish if fish.is_available() else NullTTSEngine()
        if name == "edge_tts":
            return edge if edge.is_available() else NullTTSEngine()
        if name == "pyttsx3":
            return pyttsx if pyttsx.is_available() else NullTTSEngine()
        if name == "windows_sapi":
            return sapi if sapi.is_available() else NullTTSEngine()

        # Modo 'auto': ElevenLabs -> Fish Audio -> Edge Neural (gratuito) -> pyttsx3 -> Windows SAPI
        for candidate in (eleven, fish, edge, pyttsx, sapi):
            if candidate.is_available():
                return candidate
        return NullTTSEngine()

    def _build_stt_engine(self, engine_name: str) -> STTEngine:
        name = engine_name.strip().lower()
        local_whisper = LocalWhisperSTTEngine(model_size=self._config.whisper_local_model)
        groq_whisper = GroqWhisperSTTEngine(
            key_rotator=self._groq_rotator,
            base_url=self._groq_base_url,
            model=getattr(self._config, "whisper_groq_model", None),
        )
        sr_engine = SpeechRecognitionSTTEngine()

        if name == "none":
            return NullSTTEngine()
        if name == "whisper_local":
            return local_whisper if local_whisper.is_available() else NullSTTEngine()
        if name == "whisper_groq":
            return groq_whisper if groq_whisper.is_available() else NullSTTEngine()
        if name == "speech_recognition":
            return sr_engine if sr_engine.is_available() else NullSTTEngine()

        # Modo 'auto': Whisper local (gratuito) -> Whisper via Groq (chaves rotativas) -> SpeechRecognition -> none
        for candidate in (local_whisper, groq_whisper, sr_engine):
            if candidate.is_available():
                return candidate
        return NullSTTEngine()

    @property
    def mode(self) -> VoiceMode:
        return self._mode

    @property
    def rate(self) -> int:
        return self._rate

    @property
    def volume(self) -> float:
        return self._volume

    @property
    def tts_engine_name(self) -> str:
        return self._tts.name

    @property
    def stt_engine_name(self) -> str:
        return self._stt.name

    def set_mode(self, mode_name: str) -> tuple[bool, str]:
        """Alterna dinamicamente entre modo 'text', 'hybrid' (TTS) e 'voice' (STT+TTS)."""
        mapping = {
            "texto": VoiceMode.TEXT,
            "text": VoiceMode.TEXT,
            "hibrido": VoiceMode.HYBRID,
            "híbrido": VoiceMode.HYBRID,
            "hybrid": VoiceMode.HYBRID,
            "voz": VoiceMode.VOICE,
            "voice": VoiceMode.VOICE,
        }
        target = mapping.get(mode_name.strip().lower())
        if target is None:
            return False, "Modo de voz inválido. Use: 'texto', 'hibrido' ou 'voz'."

        if target in {VoiceMode.HYBRID, VoiceMode.VOICE} and self._tts.name == "none":
            self._tts = self._build_tts_engine("auto")

        if target == VoiceMode.VOICE and not self._stt.is_available():
            self._stt = self._build_stt_engine("auto")
            if not self._stt.is_available():
                self._mode = VoiceMode.HYBRID if self._tts.name != "none" else VoiceMode.TEXT
                return (
                    False,
                    "Nenhum motor STT local/API ativo no momento (Whisper local, Groq Whisper ou SpeechRecognition). "
                    f"No HUD web o push-to-talk (Espaço) usa reconhecimento do navegador; modo ajustado para '{self._mode.value}'.",
                )

        self._mode = target
        return True, f"Modo de interação atualizado para '{self._mode.value}' (TTS: {self._tts.name}, STT: {self._stt.name})."

    def set_tts_engine(self, engine_name: str) -> tuple[bool, str]:
        """Permite alternar dinamicamente o motor TTS (elevenlabs, fish_audio, windows_sapi, pyttsx3, none, auto)."""
        candidate = self._build_tts_engine(engine_name)
        requested = engine_name.strip().lower()
        if requested != "none" and requested != "auto" and candidate.name != requested:
            return (
                False,
                f"Motor TTS '{requested}' não está disponível/configurado no .env. "
                f"Mantendo motor atual: {self._tts.name}.",
            )
        self._tts = candidate
        if self._tts.name != "none" and self._mode == VoiceMode.TEXT:
            self._mode = VoiceMode.HYBRID
        return True, f"Motor TTS definido para '{self._tts.name}' (modo: {self._mode.value})."

    def set_volume(self, volume: float) -> tuple[bool, str]:
        if volume > 1.0:
            volume = volume / 100.0
        self._volume = max(0.0, min(1.0, round(volume, 2)))
        return True, f"Volume da voz ajustado para {int(self._volume * 100)}%."

    def set_rate(self, rate: int) -> tuple[bool, str]:
        self._rate = max(80, min(320, int(rate)))
        return True, f"Velocidade da voz ajustada para {self._rate} palavras/min."

    @property
    def audio_gate(self) -> AudioGateController | None:
        return self._audio_gate

    def set_audio_gate(self, gate: AudioGateController) -> None:
        self._audio_gate = gate

    def _tts_failover_chain(self) -> list[TTSEngine]:
        """Retorna cadeia ordenada de motores TTS (motor ativo + fallbacks locais) para resiliência em runtime."""
        chain: list[TTSEngine] = [self._tts]
        if self._tts.name not in {"windows_sapi", "none"}:
            sapi = WindowsSapiTTSEngine()
            if sapi.is_available():
                chain.append(sapi)
        return chain

    def speak_if_enabled(self, text: str) -> bool:
        """Sintetiza e reproduz localmente a resposta completa bloqueando o microfone durante toda a fala."""
        if self._mode == VoiceMode.TEXT or self._tts.name == "none":
            return False
        spoken_text = sanitize_text_for_speech(text, max_chars=6000)
        if not spoken_text:
            return False
        sid = (
            self._audio_gate.begin_speaking(text=spoken_text, source="local", max_duration_s=185.0)
            if self._audio_gate is not None
            else None
        )
        try:
            for engine in self._tts_failover_chain():
                try:
                    if engine.speak(spoken_text, rate=self._rate, volume=self._volume):
                        return True
                except Exception as exc:  # noqa: BLE001
                    self._logger.warning("Falha controlada no TTS '%s' (tentando fallback): %s", engine.name, exc)
            return False
        finally:
            if self._audio_gate is not None:
                self._audio_gate.end_speaking(session_id=sid, source="local")

    def speak_cached_phrase(self, phrase: str) -> bool:
        """Fala uma frase curta de confirmação (ex.: 'Pois não, senhor.') com cache em RAM e bloqueio de microfone."""
        if self._mode == VoiceMode.TEXT or self._tts.name == "none" or not phrase.strip():
            return False
        clean = sanitize_text_for_speech(phrase, max_chars=240)
        if not clean:
            return False
        cache_key = (self._tts.name, clean)
        sid = (
            self._audio_gate.begin_speaking(text=clean, source="wake_confirm", max_duration_s=15.0)
            if self._audio_gate is not None
            else None
        )
        try:
            with self._cache_lock:
                cached = self._phrase_cache.get(cache_key)
            if cached is None:
                for engine in self._tts_failover_chain():
                    synthesized = engine.synthesize_bytes(clean, rate=self._rate, volume=self._volume)
                    if synthesized is not None:
                        with self._cache_lock:
                            self._phrase_cache[cache_key] = synthesized
                        cached = synthesized
                        break
            if cached is not None:
                if cached[1] == "audio/wav" and _play_wav_bytes_windows(cached[0]):
                    return True
                if cached[1] == "audio/mpeg":
                    return _play_mp3_bytes_windows(cached[0], volume=self._volume)
            return self._tts.speak(clean, rate=self._rate, volume=self._volume)
        except Exception as exc:  # noqa: BLE001
            self._logger.debug("Falha na confirmação falada rápida: %s", exc)
            return False
        finally:
            if self._audio_gate is not None:
                self._audio_gate.end_speaking(session_id=sid, source="wake_confirm")

    def synthesize_for_channel(self, text: str) -> tuple[str, str] | None:
        """Sintetiza bytes de áudio completos com failover automático para o HUD."""
        if self._mode == VoiceMode.TEXT or self._tts.name == "none":
            return None
        try:
            spoken_text = sanitize_text_for_speech(text, max_chars=6000)
            if not spoken_text:
                return None
            res = None
            for engine in self._tts_failover_chain():
                res = engine.synthesize_bytes(spoken_text, rate=self._rate, volume=self._volume)
                if res is not None:
                    break
            if res is None:
                return None
            audio_bytes, mime = res
            audio_id = uuid.uuid4().hex[:12]
            with self._cache_lock:
                self._audio_cache[audio_id] = (audio_bytes, mime)
                while len(self._audio_cache) > 6:
                    self._audio_cache.popitem(last=False)
            return audio_id, mime
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Falha ao sintetizar áudio para o HUD: %s", exc)
            return None

    def get_cached_audio(self, audio_id: str) -> tuple[bytes, str] | None:
        with self._cache_lock:
            return self._audio_cache.get(audio_id)

    def stop_speaking(self) -> None:
        try:
            self._tts.stop()
        except Exception:  # noqa: BLE001
            pass
        stop_active_local_playback()
        if self._audio_gate is not None:
            self._audio_gate.force_clear(cooldown_ms=150)

    def transcribe_audio_bytes(
        self,
        audio_bytes: bytes,
        filename: str = "recording.webm",
        respect_gate: bool = False,
    ) -> tuple[str | None, str]:
        """Transcreve áudio gravado (push-to-talk / hands-free) com failover Whisper local -> Groq Whisper."""
        if respect_gate and self._audio_gate is not None:
            blocked, reason = self._audio_gate.is_mic_blocked()
            if blocked:
                return None, f"Microfone bloqueado ({reason}) para evitar auto-escuta."
        if not audio_bytes:
            return None, "Áudio vazio recebido."
        candidates: list[STTEngine] = []
        if self._stt.is_available() and self._stt.name != "speech_recognition":
            candidates.append(self._stt)
        for fallback_name in ("whisper_local", "whisper_groq"):
            fb = self._build_stt_engine(fallback_name)
            if fb.is_available() and all(c.name != fb.name for c in candidates):
                candidates.append(fb)
        if not candidates:
            return None, "Whisper local e Groq Whisper não estão configurados/instalados."
        last_name = candidates[0].name
        for stt in candidates:
            last_name = stt.name
            text = stt.transcribe_bytes(audio_bytes, filename=filename)
            if text:
                return text, stt.name
        return None, f"Não foi possível transcrever fala via {last_name}."

    def listen_command(self, require_wake_word: bool = False, timeout_seconds: float = 6.0) -> str | None:
        if not self._stt.is_available():
            return None
        spoken = self._stt.listen(timeout_seconds=timeout_seconds)
        if not spoken:
            return None
        if require_wake_word and not self._wake_detector.contains_wake_word(spoken):
            return None
        return spoken

    def status_summary(self) -> str:
        return (
            f"modo={self._mode.value}, TTS={self._tts.name}, STT={self._stt.name}, "
            f"vel={self._rate}, vol={int(self._volume * 100)}%"
        )

    def status_dict(self) -> dict[str, Any]:
        return {
            "mode": self._mode.value,
            "tts_engine": self._tts.name,
            "stt_engine": self._stt.name,
            "rate": self._rate,
            "volume": self._volume,
            "elevenlabs_ready": bool(self._config.elevenlabs_api_key and self._config.elevenlabs_voice_id),
            "fish_audio_ready": bool(self._config.fish_audio_api_key and self._config.fish_audio_voice_id),
            "edge_tts_ready": self._edge_ready_cached,
            "whisper_ready": self._whisper_ready_cached,
            "audio_gate": self._audio_gate.status_dict() if self._audio_gate is not None else None,
        }
