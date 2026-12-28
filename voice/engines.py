"""Implementações plugáveis de TTS (ElevenLabs, Fish Audio, pyttsx3, Windows SAPI) e STT (Whisper local/Groq)."""

from __future__ import annotations

import io
import json
import logging
import os
import platform
import subprocess
import tempfile
import threading
import uuid
import wave
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from core.config import get_default_model_id
from core.router import normalize_text
from core.version import user_agent
from voice.speech_prep import split_text_for_speech

_ALLOWED_AUDIO_SUFFIXES = {".wav", ".mp3", ".webm", ".ogg", ".m4a", ".flac", ".mp4"}

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PLAYBACK_LOCK = threading.Lock()
_ACTIVE_PLAYBACK_PROCS: list[subprocess.Popen[Any]] = []


def stop_active_local_playback() -> None:
    """Interrompe imediatamente qualquer processo PowerShell/SAPI de reprodução local em andamento."""
    with _PLAYBACK_LOCK:
        procs = list(_ACTIVE_PLAYBACK_PROCS)
        _ACTIVE_PLAYBACK_PROCS.clear()
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except OSError:
            pass


def _concat_wav_chunks(wav_chunks: list[bytes]) -> bytes:
    """Concatena múltiplos buffers WAV PCM idênticos em um único arquivo WAV contínuo."""
    if not wav_chunks:
        return b""
    if len(wav_chunks) == 1:
        return wav_chunks[0]
    out = io.BytesIO()
    params = None
    frames: list[bytes] = []
    for raw in wav_chunks:
        try:
            with wave.open(io.BytesIO(raw), "rb") as w_in:
                if params is None:
                    params = w_in.getparams()
                frames.append(w_in.readframes(w_in.getnframes()))
        except wave.Error:
            continue
    if params is None or not frames:
        return wav_chunks[0]
    with wave.open(out, "wb") as w_out:
        w_out.setparams(params)
        for fr in frames:
            w_out.writeframes(fr)
    return out.getvalue()


def _play_wav_bytes_windows(audio_bytes: bytes) -> bool:
    """Reproduz áudio WAV em memória no Windows via winsound (0ms de cold-start, sem PowerShell!)."""
    if platform.system().lower() != "windows" or not audio_bytes:
        return False
    try:
        import winsound

        winsound.PlaySound(audio_bytes, winsound.SND_MEMORY)
        return True
    except Exception:  # noqa: BLE001
        return False


def _play_mp3_bytes_windows(audio_bytes: bytes, volume: float = 0.9) -> bool:
    """Reproduz áudio MP3 no Windows via PresentationCore MediaPlayer (sem janela preta e interrompível)."""
    if platform.system().lower() != "windows" or not audio_bytes:
        return False
    tmp_path: Path | None = None
    proc: subprocess.Popen[Any] | None = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tf:
            tf.write(audio_bytes)
            tmp_path = Path(tf.name)
        env = os.environ.copy()
        env["JARVIS_AUDIO_FILE"] = tmp_path.resolve().as_uri()
        vol_clamped = max(0.0, min(1.0, float(volume)))
        script = (
            "Add-Type -AssemblyName presentationCore; "
            "$p = New-Object System.Windows.Media.MediaPlayer; "
            f"$p.Volume = {vol_clamped:.2f}; "
            "$p.Open([System.Uri]::new($env:JARVIS_AUDIO_FILE)); "
            "Start-Sleep -Milliseconds 120; "
            "$p.Play(); "
            "$tries = 0; "
            "while (-not $p.NaturalDuration.HasTimeSpan -and $tries -lt 25) { Start-Sleep -Milliseconds 80; $tries++ }; "
            "if ($p.NaturalDuration.HasTimeSpan) { "
            "  $ms = [int]$p.NaturalDuration.TimeSpan.TotalMilliseconds + 140; "
            "  if ($ms -gt 180000) { $ms = 180000 }; "
            "  Start-Sleep -Milliseconds $ms "
            "} else { Start-Sleep -Seconds 3 }; "
            "$p.Close()"
        )
        proc = subprocess.Popen(  # noqa: S603, S607
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
        )
        with _PLAYBACK_LOCK:
            _ACTIVE_PLAYBACK_PROCS.append(proc)
        rc = proc.wait(timeout=190)
        return rc == 0
    except (OSError, subprocess.SubprocessError):
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        return False
    finally:
        if proc is not None:
            with _PLAYBACK_LOCK:
                if proc in _ACTIVE_PLAYBACK_PROCS:
                    _ACTIVE_PLAYBACK_PROCS.remove(proc)
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


class KeywordWakeWordDetector:
    """Detector textual/fonético simples baseado na palavra de ativação configurada."""

    def __init__(self, wake_word: str = "jarvis") -> None:
        self._wake_norm = normalize_text(wake_word) or "jarvis"

    def contains_wake_word(self, text: str) -> bool:
        norm = normalize_text(text)
        return self._wake_norm in norm.split() or norm.startswith(self._wake_norm)


class NullTTSEngine:
    """Motor nulo utilizado no modo texto puro / fallback silencioso."""

    name = "none"

    def is_available(self) -> bool:
        return True

    def speak(self, text: str, rate: int = 185, volume: float = 0.9) -> bool:
        return False

    def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9) -> tuple[bytes, str] | None:
        return None

    def stop(self) -> None:
        return None


class ElevenLabsTTSEngine:
    """Síntese neural via ElevenLabs REST API (usa ELEVENLABS_API_KEY + ELEVENLABS_VOICE_ID do .env)."""

    name = "elevenlabs"

    def __init__(
        self,
        api_key: str,
        voice_id: str,
        model_id: str | None = None,
        timeout_seconds: int = 20,
    ) -> None:
        self._api_key = api_key.strip()
        self._voice_id = voice_id.strip()
        self._model_id = (model_id or "").strip() or get_default_model_id("voice", "elevenlabs_model_id")
        self._timeout = max(5, int(timeout_seconds))
        self._logger = logging.getLogger("jarvis.voice.elevenlabs")

    def is_available(self) -> bool:
        return bool(self._api_key and self._voice_id)

    def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9) -> tuple[bytes, str] | None:
        if not self.is_available() or not text.strip():
            return None

        url = f"https://api.elevenlabs.io/v1/text-to-speech/{quote(self._voice_id, safe='')}"
        headers = {
            "xi-api-key": self._api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
            "User-Agent": user_agent("Assistant"),
        }
        chunks = split_text_for_speech(text, chunk_chars=850, max_total_chars=6000)
        audio_parts: list[bytes] = []
        for chunk in chunks:
            payload = json.dumps(
                {
                    "text": chunk,
                    "model_id": self._model_id,
                    "voice_settings": {
                        "stability": 0.48,
                        "similarity_boost": 0.82,
                        "style": 0.28,
                        "use_speaker_boost": True,
                    },
                }
            ).encode("utf-8")
            req = Request(url, data=payload, headers=headers, method="POST")
            try:
                with urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
                    part = resp.read()
                    if part:
                        audio_parts.append(part)
            except (HTTPError, URLError, OSError) as exc:
                self._logger.warning("Falha na síntese ElevenLabs (fallback silencioso ativo): %s", exc)
                break
        if audio_parts:
            return b"".join(audio_parts), "audio/mpeg"
        return None

    def speak(self, text: str, rate: int = 185, volume: float = 0.9) -> bool:
        chunks = split_text_for_speech(text, chunk_chars=700, max_total_chars=6000)
        if not chunks:
            return False
        played_any = False
        for chunk in chunks:
            result = self.synthesize_bytes(chunk, rate=rate, volume=volume)
            if result is None:
                return played_any
            audio_bytes, _mime = result
            if _play_mp3_bytes_windows(audio_bytes, volume=volume):
                played_any = True
            else:
                break
        return played_any

    def stop(self) -> None:
        stop_active_local_playback()


class FishAudioTTSEngine:
    """Síntese neural via Fish Audio REST API (usa FISH_AUDIO_API_KEY + FISH_AUDIO_VOICE_ID do .env)."""

    name = "fish_audio"

    def __init__(
        self,
        api_key: str,
        voice_id: str,
        timeout_seconds: int = 20,
    ) -> None:
        self._api_key = api_key.strip()
        self._voice_id = voice_id.strip()
        self._timeout = max(5, int(timeout_seconds))
        self._logger = logging.getLogger("jarvis.voice.fish_audio")

    def is_available(self) -> bool:
        return bool(self._api_key and self._voice_id)

    def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9) -> tuple[bytes, str] | None:
        if not self.is_available() or not text.strip():
            return None

        url = "https://api.fish.audio/v1/tts"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
            "User-Agent": user_agent("Assistant"),
        }
        chunks = split_text_for_speech(text, chunk_chars=850, max_total_chars=6000)
        audio_parts: list[bytes] = []
        for chunk in chunks:
            payload = json.dumps(
                {
                    "text": chunk,
                    "reference_id": self._voice_id,
                    "format": "mp3",
                    "latency": "balanced",
                }
            ).encode("utf-8")
            req = Request(url, data=payload, headers=headers, method="POST")
            try:
                with urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
                    part = resp.read()
                    if part:
                        audio_parts.append(part)
            except (HTTPError, URLError, OSError) as exc:
                self._logger.warning("Falha na síntese Fish Audio (fallback silencioso ativo): %s", exc)
                break
        if audio_parts:
            return b"".join(audio_parts), "audio/mpeg"
        return None

    def speak(self, text: str, rate: int = 185, volume: float = 0.9) -> bool:
        chunks = split_text_for_speech(text, chunk_chars=700, max_total_chars=6000)
        if not chunks:
            return False
        played_any = False
        for chunk in chunks:
            result = self.synthesize_bytes(chunk, rate=rate, volume=volume)
            if result is None:
                return played_any
            audio_bytes, _mime = result
            if _play_mp3_bytes_windows(audio_bytes, volume=volume):
                played_any = True
            else:
                break
        return played_any

    def stop(self) -> None:
        stop_active_local_playback()


class EdgeNeuralTTSEngine:
    """Voz neural natural gratuita da Microsoft via edge-tts (ex.: pt-BR-AntonioNeural), sem API key."""

    name = "edge_tts"

    def __init__(
        self,
        voice_name: str | None = None,
        rate_offset: str = "+2%",
        pitch_offset: str = "-1Hz",
    ) -> None:
        self._voice_name = (voice_name or "").strip() or get_default_model_id("voice", "edge_tts_voice")
        self._rate_offset = rate_offset.strip() or "+2%"
        self._pitch_offset = pitch_offset.strip() or "-1Hz"
        self._logger = logging.getLogger("jarvis.voice.edge_tts")

    def is_available(self) -> bool:
        try:
            import edge_tts  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    def synthesize_bytes(self, text: str, rate: int = 175, volume: float = 0.9) -> tuple[bytes, str] | None:
        if not self.is_available() or not text.strip():
            return None
        try:
            import asyncio

            import edge_tts  # type: ignore[import-not-found]

            # Calcula taxa proporcional em % a partir de rate (175 wpm -> padrão configurado)
            pct = int(round(((rate - 180) / 180.0) * 40))
            rate_str = f"{pct:+d}%" if rate != 175 else self._rate_offset
            text_chunks = split_text_for_speech(text, chunk_chars=750, max_total_chars=6000)

            async def _collect() -> bytes:
                chunks: list[bytes] = []
                for part_text in text_chunks:
                    comm = edge_tts.Communicate(
                        part_text,
                        voice=self._voice_name,
                        rate=rate_str,
                        pitch=self._pitch_offset,
                    )
                    async for chunk in comm.stream():
                        if chunk.get("type") == "audio" and chunk.get("data"):
                            chunks.append(chunk["data"])
                return b"".join(chunks)

            audio = asyncio.run(_collect())
            if audio:
                return audio, "audio/mpeg"
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Falha na síntese Edge Neural TTS: %s", exc)
        return None

    def speak(self, text: str, rate: int = 175, volume: float = 0.9) -> bool:
        result = self.synthesize_bytes(text, rate=rate, volume=volume)
        if result is None:
            return False
        audio_bytes, _mime = result
        return _play_mp3_bytes_windows(audio_bytes, volume=volume)

    def stop(self) -> None:
        stop_active_local_playback()


class Pyttsx3TTSEngine:
    """Adaptador offline para pyttsx3 (ativado automaticamente quando instalado)."""

    name = "pyttsx3"

    def __init__(self) -> None:
        self._logger = logging.getLogger("jarvis.voice.pyttsx3")
        self._engine = None

    def is_available(self) -> bool:
        try:
            import pyttsx3  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    def _get_engine(self):
        if self._engine is None:
            import pyttsx3  # type: ignore[import-not-found]

            self._engine = pyttsx3.init()
            try:
                for voice in self._engine.getProperty("voices") or []:
                    meta = f"{getattr(voice, 'name', '')} {getattr(voice, 'id', '')}".lower()
                    if "portuguese" in meta or "brazil" in meta or "pt-br" in meta or "maria" in meta:
                        self._engine.setProperty("voice", voice.id)
                        break
            except Exception:  # noqa: BLE001
                pass
        return self._engine

    def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9) -> tuple[bytes, str] | None:
        return None

    def speak(self, text: str, rate: int = 185, volume: float = 0.9) -> bool:
        if not text.strip():
            return False
        try:
            engine = self._get_engine()
            engine.setProperty("rate", max(80, min(320, int(rate))))
            engine.setProperty("volume", max(0.0, min(1.0, float(volume))))
            engine.say(text)
            engine.runAndWait()
            return True
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro no motor pyttsx3: %s", exc)
            return False

    def stop(self) -> None:
        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception:  # noqa: BLE001
                pass


class WindowsSapiTTSEngine:
    """Síntese nativa do Windows via System.Speech (sem dependências Python externas)."""

    name = "windows_sapi"

    def __init__(self) -> None:
        self._logger = logging.getLogger("jarvis.voice.sapi")

    def is_available(self) -> bool:
        return platform.system().lower() == "windows"

    def synthesize_bytes(self, text: str, rate: int = 185, volume: float = 0.9) -> tuple[bytes, str] | None:
        """Gera áudio WAV via Windows SAPI para reprodução direta no navegador HUD."""
        if not self.is_available() or not text.strip():
            return None
        sapi_rate = max(-10, min(10, int(round((rate - 180) / 15))))
        sapi_volume = max(0, min(100, int(round(volume * 100))))
        text_chunks = split_text_for_speech(text, chunk_chars=900, max_total_chars=6000)
        wav_parts: list[bytes] = []
        for chunk in text_chunks:
            tmp_wav: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tf:
                    tmp_wav = Path(tf.name)
                env = os.environ.copy()
                env["JARVIS_TTS_TEXT"] = chunk
                env["JARVIS_TTS_WAV"] = str(tmp_wav)
                script = (
                    "Add-Type -AssemblyName System.Speech; "
                    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                    f"$s.Rate = {sapi_rate}; "
                    f"$s.Volume = {sapi_volume}; "
                    "$s.SetOutputToWaveFile($env:JARVIS_TTS_WAV); "
                    "$s.Speak($env:JARVIS_TTS_TEXT); "
                    "$s.Dispose()"
                )
                completed = subprocess.run(  # noqa: S603, S607
                    ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
                    env=env,
                    capture_output=True,
                    timeout=35,
                    check=False,
                    creationflags=_CREATE_NO_WINDOW,
                )
                if completed.returncode == 0 and tmp_wav.exists() and tmp_wav.stat().st_size > 44:
                    wav_parts.append(tmp_wav.read_bytes())
            except (OSError, subprocess.SubprocessError) as exc:
                self._logger.debug("Falha ao sintetizar WAV SAPI: %s", exc)
                break
            finally:
                if tmp_wav is not None:
                    tmp_wav.unlink(missing_ok=True)
        if wav_parts:
            return _concat_wav_chunks(wav_parts), "audio/wav"
        return None

    def speak(self, text: str, rate: int = 185, volume: float = 0.9) -> bool:
        if not self.is_available() or not text.strip():
            return False

        sapi_rate = max(-10, min(10, int(round((rate - 180) / 15))))
        sapi_volume = max(0, min(100, int(round(volume * 100))))
        env = os.environ.copy()
        env["JARVIS_TTS_TEXT"] = text[:5500]
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {sapi_rate}; "
            f"$s.Volume = {sapi_volume}; "
            "$s.Speak($env:JARVIS_TTS_TEXT); "
            "$s.Dispose()"
        )
        proc: subprocess.Popen[Any] | None = None
        try:
            proc = subprocess.Popen(  # noqa: S603, S607
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=_CREATE_NO_WINDOW,
            )
            with _PLAYBACK_LOCK:
                _ACTIVE_PLAYBACK_PROCS.append(proc)
            return proc.wait(timeout=120) == 0
        except (OSError, subprocess.SubprocessError) as exc:
            self._logger.warning("Erro ao sintetizar voz via Windows SAPI: %s", exc)
            if proc is not None and proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
            return False
        finally:
            if proc is not None:
                with _PLAYBACK_LOCK:
                    if proc in _ACTIVE_PLAYBACK_PROCS:
                        _ACTIVE_PLAYBACK_PROCS.remove(proc)

    def stop(self) -> None:
        stop_active_local_playback()


class NullSTTEngine:
    """Motor nulo de STT quando o reconhecimento de voz não está ativado."""

    name = "none"

    def is_available(self) -> bool:
        return False

    def listen(self, timeout_seconds: float = 6.0) -> str | None:
        return None

    def transcribe_bytes(self, audio_bytes: bytes, filename: str = "recording.webm") -> str | None:
        return None


class LocalWhisperSTTEngine:
    """Transcrição local e gratuita via faster-whisper ou openai-whisper (quando instalados)."""

    name = "whisper_local"

    def __init__(self, model_size: str = "base", language: str = "pt") -> None:
        self._model_size = model_size
        self._language = language
        self._backend: str | None = None
        self._model: Any = None
        self._model_lock = threading.Lock()
        self._logger = logging.getLogger("jarvis.voice.whisper_local")

    def is_available(self) -> bool:
        for pkg in ("faster_whisper", "whisper"):
            try:
                __import__(pkg)
                self._backend = pkg
                return True
            except ImportError:
                continue
        return False

    def _ensure_model(self) -> None:
        with self._model_lock:
            if self._model is not None:
                return
            if not self.is_available():
                return
            if self._backend == "faster_whisper":
                from faster_whisper import WhisperModel  # type: ignore[import-not-found]

                self._model = WhisperModel(self._model_size, device="cpu", compute_type="int8")
            elif self._backend == "whisper":
                import whisper  # type: ignore[import-not-found]

                self._model = whisper.load_model(self._model_size)

    def listen(self, timeout_seconds: float = 6.0) -> str | None:
        return None

    def transcribe_bytes(self, audio_bytes: bytes, filename: str = "recording.webm") -> str | None:
        if not audio_bytes or not self.is_available():
            return None
        raw_suffix = Path(filename).suffix.lower()
        suffix = raw_suffix if raw_suffix in _ALLOWED_AUDIO_SUFFIXES else ".webm"
        tmp_path: Path | None = None
        try:
            self._ensure_model()
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tf:
                tf.write(audio_bytes)
                tmp_path = Path(tf.name)

            if self._backend == "faster_whisper":
                segments, _info = self._model.transcribe(str(tmp_path), language=self._language)
                return " ".join(seg.text.strip() for seg in segments).strip() or None
            if self._backend == "whisper":
                res = self._model.transcribe(str(tmp_path), language=self._language)
                return str(res.get("text") or "").strip() or None
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro no Whisper local: %s", exc)
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
        return None


class GroqWhisperSTTEngine:
    """Transcrição via Groq Whisper API reaproveitando a rotação de chaves (modelo no config.json)."""

    name = "whisper_groq"

    def __init__(
        self,
        key_rotator: Any,
        base_url: str = "https://api.groq.com/openai/v1",
        model: str | None = None,
        language: str = "pt",
        timeout_seconds: int = 25,
    ) -> None:
        self._rotator = key_rotator
        self._base_url = base_url.rstrip("/")
        self._model = (model or "").strip() or get_default_model_id("voice", "whisper_groq_model")
        self._language = language
        self._timeout = max(5, int(timeout_seconds))
        self._logger = logging.getLogger("jarvis.voice.whisper_groq")

    def is_available(self) -> bool:
        return self._rotator is not None and self._rotator.has_keys()

    def listen(self, timeout_seconds: float = 6.0) -> str | None:
        return None

    def transcribe_bytes(self, audio_bytes: bytes, filename: str = "recording.webm") -> str | None:
        if not audio_bytes or not self.is_available():
            return None

        boundary = f"----JarvisWhisper{uuid.uuid4().hex}"
        body = self._build_multipart(boundary, audio_bytes, filename)
        url = f"{self._base_url}/audio/transcriptions"

        tried: set[int] = set()
        for _ in range(self._rotator.total_keys):
            slot = self._rotator.acquire(excluded_indices=tried)
            if slot is None:
                break
            tried.add(slot.index)
            headers = {
                "Authorization": f"Bearer {slot.secret}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": user_agent("Assistant"),
            }
            req = Request(url, data=body, headers=headers, method="POST")
            try:
                with urlopen(req, timeout=self._timeout) as resp:  # noqa: S310
                    parsed = json.loads(resp.read().decode("utf-8", errors="replace"))
                    text = str(parsed.get("text") or "").strip()
                    self._rotator.mark_success(slot.index)
                    return text or None
            except HTTPError as exc:
                code = exc.code
                try:
                    exc.close()
                except Exception:  # noqa: BLE001
                    pass
                if code in {429, 401, 403} or code >= 500:
                    self._rotator.mark_failure(slot.index, f"Whisper HTTP {code}")
                    continue
                self._logger.warning("Erro HTTP Whisper Groq: %s", code)
                break
            except (URLError, OSError, json.JSONDecodeError) as exc:
                self._logger.warning("Falha de rede no Whisper Groq: %s", exc)
                self._rotator.mark_failure(slot.index, str(exc), cooldown_seconds=20)
                continue
        return None

    def _build_multipart(self, boundary: str, audio_bytes: bytes, filename: str) -> bytes:
        crlf = b"\r\n"
        parts: list[bytes] = []

        def add_field(name: str, value: str) -> None:
            parts.append(f"--{boundary}".encode("ascii") + crlf)
            parts.append(f'Content-Disposition: form-data; name="{name}"'.encode("ascii") + crlf + crlf)
            parts.append(value.encode("utf-8") + crlf)

        add_field("model", self._model)
        add_field("language", self._language)

        safe_filename = "".join(ch for ch in Path(filename).name if ch.isalnum() or ch in "._-") or "audio.webm"
        parts.append(f"--{boundary}".encode("ascii") + crlf)
        parts.append(
            f'Content-Disposition: form-data; name="file"; filename="{safe_filename}"'.encode("utf-8") + crlf
        )
        parts.append(b"Content-Type: application/octet-stream" + crlf + crlf)
        parts.append(audio_bytes + crlf)
        parts.append(f"--{boundary}--".encode("ascii") + crlf)
        return b"".join(parts)


class SpeechRecognitionSTTEngine:
    """Adaptador plugável para SpeechRecognition (pt-BR) quando instalado."""

    name = "speech_recognition"

    def __init__(self, language: str = "pt-BR") -> None:
        self._language = language
        self._logger = logging.getLogger("jarvis.voice.stt")

    def is_available(self) -> bool:
        try:
            import speech_recognition  # type: ignore[import-not-found]  # noqa: F401

            return True
        except ImportError:
            return False

    def listen(self, timeout_seconds: float = 6.0) -> str | None:
        if not self.is_available():
            return None
        try:
            import speech_recognition as sr  # type: ignore[import-not-found]

            recognizer = sr.Recognizer()
            with sr.Microphone() as source:
                recognizer.adjust_for_ambient_noise(source, duration=0.4)
                audio = recognizer.listen(source, timeout=timeout_seconds, phrase_time_limit=10)
            return str(recognizer.recognize_google(audio, language=self._language))
        except Exception as exc:  # noqa: BLE001
            self._logger.debug("Captura de fala não concluída: %s", exc)
            return None

    def transcribe_bytes(self, audio_bytes: bytes, filename: str = "recording.webm") -> str | None:
        return None
