"""Motor local de Wake-Word Neural (openWakeWord opcional) + VAD Espectral Adaptativo (numpy)."""

from __future__ import annotations

import importlib.util
import logging
from typing import Any

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:
    _np = None


def detect_neural_voice_backends() -> dict[str, bool]:
    """Inspeciona backends neurais opcionais de voz sem carregar modelos pesados no boot."""
    return {
        "openwakeword": importlib.util.find_spec("openwakeword") is not None,
        "onnxruntime": importlib.util.find_spec("onnxruntime") is not None,
        "numpy": _np is not None,
    }


class AdaptiveSpeechVad:
    """VAD espectral leve em numpy (banda vocal 300–3400 Hz + ZCR + janela Hann cacheada + piso adaptativo).

    Filtra ruído grave de ventoinha/ar-condicionado e cliques secos de teclado muito melhor que RMS puro.
    """

    def __init__(self, base_threshold: float = 0.015, speech_ratio_min: float = 0.44) -> None:
        self._noise_floor = max(0.004, float(base_threshold) * 0.7)
        self._base_threshold = max(0.006, float(base_threshold))
        self._speech_ratio_min = float(speech_ratio_min)
        self._mask_cache: dict[tuple[int, int], tuple[Any, Any]] = {}

    def _get_window_and_mask(self, n: int, sample_rate: int) -> tuple[Any, Any]:
        key = (n, sample_rate)
        cached = self._mask_cache.get(key)
        if cached is not None:
            return cached
        win = _np.hanning(n).astype(_np.float32)  # type: ignore[union-attr]
        freqs = _np.fft.rfftfreq(n, d=1.0 / float(sample_rate))  # type: ignore[union-attr]
        voice_mask = (freqs >= 300.0) & (freqs <= 3400.0)
        if len(self._mask_cache) > 8:
            self._mask_cache.clear()
        self._mask_cache[key] = (win, voice_mask)
        return win, voice_mask

    def evaluate(self, samples: Any, sample_rate: int = 16000) -> tuple[bool, float]:
        """Avalia um frame float32 [-1.0, 1.0] e retorna `(is_speech, voice_score)`."""
        if _np is None:
            return False, 0.0
        arr = _np.asarray(samples, dtype=_np.float32).reshape(-1)
        if arr.size < 64:
            return False, 0.0

        arr = arr - float(_np.mean(arr))
        rms = float(_np.sqrt(_np.mean(arr * arr)))
        if rms < 1e-6:
            return False, 0.0

        # Taxa de cruzamento por zero (ZCR): voz humana típica fica entre 0.015 e 0.24
        signs = arr >= 0.0
        zcr = float(_np.mean(signs[1:] != signs[:-1]))

        # Razão de energia na banda vocal humana (300 Hz – 3400 Hz) via rFFT com janela Hann
        win, voice_mask = self._get_window_and_mask(int(arr.size), int(sample_rate))
        spectrum = _np.abs(_np.fft.rfft(arr * win)) ** 2
        total_e = float(_np.sum(spectrum)) + 1e-12
        voice_ratio = float(_np.sum(spectrum[voice_mask])) / total_e

        dyn_thresh = max(self._base_threshold, self._noise_floor * 2.25)
        is_voice_band = voice_ratio >= self._speech_ratio_min and (0.012 <= zcr <= 0.28)
        is_speech = rms >= dyn_thresh and is_voice_band

        # Atualiza piso de ruído lentamente apenas em frames não-vocais
        if not is_speech:
            self._noise_floor = max(0.003, min(0.06, self._noise_floor * 0.94 + rms * 0.06))

        score = min(1.0, (rms / max(dyn_thresh, 1e-5)) * voice_ratio)
        return is_speech, round(float(score), 3)


class NeuralWakeWordDetector:
    """Wrapper lazy para openWakeWord local (~2MB ONNX, 0 chamadas de API até ouvir a wake-word alvo)."""

    def __init__(self, wake_word: str = "hey_jarvis", threshold: float = 0.65) -> None:
        self._wake_word = wake_word.strip().lower()
        self._target_token = self._wake_word.replace("hey_", "").replace("ei_", "").strip() or "jarvis"
        self._threshold = max(0.35, min(0.95, float(threshold)))
        self._logger = logging.getLogger("jarvis.voice.neural_wake")
        self._model: Any = None
        self._loaded = False
        self._available = detect_neural_voice_backends()["openwakeword"]

    @property
    def is_available(self) -> bool:
        return self._available

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    @property
    def threshold(self) -> float:
        return self._threshold

    def load_if_available(self) -> bool:
        if self._loaded:
            return True
        if not self._available:
            return False
        try:
            from openwakeword.model import Model  # type: ignore[import-not-found]

            self._model = Model(inference_framework="onnx")
            self._loaded = True
            return True
        except Exception as exc:  # noqa: BLE001
            self._logger.debug("openWakeWord instalado mas não carregou modelo local: %s", exc)
            self._available = False
            return False

    def score_frame(self, pcm_int16: Any) -> tuple[bool, float]:
        """Processa frame PCM int16 (1280 amostras = 80ms @ 16kHz) e retorna `(detected, score)`.

        Nunca faz fallback para modelos alheios (ex.: 'alexa'/'hey_mycroft'), evitando falsos disparos.
        """
        if not self._loaded or self._model is None or _np is None:
            return False, 0.0
        try:
            preds = self._model.predict(pcm_int16)
            if isinstance(preds, dict) and preds:
                # Filtra estritamente pelo token alvo configurado (ex.: 'jarvis')
                matching_scores = [
                    float(v)
                    for k, v in preds.items()
                    if self._target_token in str(k).lower() or self._wake_word in str(k).lower()
                ]
                if not matching_scores:
                    return False, 0.0
                top = max(matching_scores)
                return top >= self._threshold, round(top, 3)
        except Exception:  # noqa: BLE001
            pass
        return False, 0.0

    def status_dict(self) -> dict[str, Any]:
        backends = detect_neural_voice_backends()
        return {
            "wake_word": self._wake_word,
            "threshold": self._threshold,
            "neural_backend_available": backends["openwakeword"],
            "neural_model_loaded": self._loaded,
            "vad_mode": "spectral_adaptive_numpy" if backends["numpy"] else "rms_fallback",
            "backends": backends,
        }
