"""Contratos (Protocols) de síntese de voz (TTS), reconhecimento de fala (STT) e wake word."""

from __future__ import annotations

from enum import Enum
from typing import Protocol


class VoiceMode(str, Enum):
    """Modos operacionais de interação."""

    TEXT = "text"      # Apenas entrada e saída por texto
    HYBRID = "hybrid"  # Entrada por texto, resposta falada (TTS) + texto
    VOICE = "voice"    # Entrada por voz (STT / push-to-talk) + resposta falada (TTS) + texto


class TTSEngine(Protocol):
    """Interface para motores de síntese de voz plugáveis."""

    name: str

    def is_available(self) -> bool: ...
    def speak(self, text: str, rate: int = 185, volume: float = 0.9) -> bool: ...
    def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9) -> tuple[bytes, str] | None: ...
    def stop(self) -> None: ...


class STTEngine(Protocol):
    """Interface para motores de reconhecimento de fala (microfone ou áudio gravado)."""

    name: str

    def is_available(self) -> bool: ...
    def listen(self, timeout_seconds: float = 6.0) -> str | None: ...
    def transcribe_bytes(self, audio_bytes: bytes, filename: str = "recording.webm") -> str | None: ...


class WakeWordDetector(Protocol):
    """Interface para detecção da palavra de ativação ('JARVIS')."""

    def contains_wake_word(self, text: str) -> bool: ...
