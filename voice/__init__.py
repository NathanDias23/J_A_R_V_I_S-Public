"""Módulo de voz modular (AudioGate anti-eco, TTS neural/local, Whisper STT, Duas Palmas e Hands-Free)."""

from voice.audio_gate import AudioGateController
from voice.clap_detector import DoubleClapDetector
from voice.contracts import STTEngine, TTSEngine, VoiceMode, WakeWordDetector
from voice.controller import VoiceController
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
)
from voice.hands_free import (
    HandsFreeVoiceCoordinator,
    encode_pcm16_wav,
    play_activation_chime,
    record_speech_vad,
)
from voice.neural_wake import AdaptiveSpeechVad, NeuralWakeWordDetector, detect_neural_voice_backends
from voice.speech_prep import sanitize_text_for_speech, split_text_for_speech
from voice.wake_listener import VoiceWakeWordListener

__all__ = [
    "AdaptiveSpeechVad",
    "AudioGateController",
    "DoubleClapDetector",
    "EdgeNeuralTTSEngine",
    "ElevenLabsTTSEngine",
    "FishAudioTTSEngine",
    "GroqWhisperSTTEngine",
    "HandsFreeVoiceCoordinator",
    "KeywordWakeWordDetector",
    "LocalWhisperSTTEngine",
    "NeuralWakeWordDetector",
    "NullSTTEngine",
    "NullTTSEngine",
    "Pyttsx3TTSEngine",
    "STTEngine",
    "SpeechRecognitionSTTEngine",
    "TTSEngine",
    "VoiceController",
    "VoiceMode",
    "VoiceWakeWordListener",
    "WakeWordDetector",
    "WindowsSapiTTSEngine",
    "detect_neural_voice_backends",
    "encode_pcm16_wav",
    "play_activation_chime",
    "record_speech_vad",
    "sanitize_text_for_speech",
    "split_text_for_speech",
]
