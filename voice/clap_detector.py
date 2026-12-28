"""Detector acústico de duas palmas (Double-Clap) v9.0 com filtro passa-banda 1000–4000 Hz, calibração e AudioGate."""

from __future__ import annotations

import logging
import math
import queue
import threading
import time
from typing import Any, Callable

from core.config import VoiceConfig
from core.events import Event, EventBus

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:
    _np = None


class DoubleClapDetector:
    """Detecta duas palmas rápidas no microfone com filtro passa-banda DSP (1000–4000 Hz) e baixa latência.

    Melhorias v9.0:
    - Filtro passa-banda espectral focado em palmas (1000–4000 Hz) com janela Hann cacheada,
      rejeitando fala humana grave (<900 Hz), ruído de ventoinha e batidas surdas;
    - Janela configurável entre palmas (padrão 180ms–650ms) + verificação de pico impulsivo curto;
    - Calibração ao vivo do ambiente (`calibrate()` / `calibrate_from_frames()`) acionável pelo HUD;
    - Integrado ao AudioGateController (zero auto-disparo durante SPEAKING + cooldown pós-fala);
    - Publicação de eventos fora do callback C do PortAudio via fila assíncrona.
    """

    CLAP_BAND_LOW_HZ = 1000.0
    CLAP_BAND_HIGH_HZ = 4000.0

    def __init__(
        self,
        voice_config: VoiceConfig,
        event_bus: EventBus | None = None,
        on_double_clap: Callable[[], None] | None = None,
        audio_gate: Any = None,
        sample_rate: int = 16000,
        frame_size: int = 512,
    ) -> None:
        self._config = voice_config
        self._bus = event_bus
        self._on_double_clap = on_double_clap
        self._audio_gate = audio_gate
        self._sample_rate = max(8000, int(sample_rate))
        self._frame_size = max(128, int(frame_size))
        self._logger = logging.getLogger("jarvis.voice.clap")

        self._enabled = bool(voice_config.double_clap_enabled)
        self._sensitivity = max(0.1, min(1.0, float(voice_config.double_clap_sensitivity)))
        self._min_gap_s = max(0.08, voice_config.double_clap_min_gap_ms / 1000.0)
        self._max_gap_s = max(self._min_gap_s + 0.1, voice_config.double_clap_max_gap_ms / 1000.0)
        self._cooldown_s = max(0.5, float(voice_config.double_clap_cooldown_seconds))
        self._mic_index = voice_config.mic_device_index

        self._lock = threading.Lock()
        self._stream_lock = threading.RLock()
        self._noise_floor = 0.012
        self._band_noise_floor = 0.008
        self._last_peak_time = 0.0
        self._first_clap_time: float | None = None
        self._last_trigger_time = 0.0
        self._last_level = 0.0
        self._last_band_ratio = 0.0
        self._triggers_count = 0
        self._last_calibration: dict[str, Any] | None = None

        self._running = False
        self._paused = False
        self._stream: Any = None
        self._last_error: str | None = None

        # Cache de janela Hann e máscaras espectrais para DSP sem alocação repetida
        self._dsp_cache: dict[tuple[int, int], tuple[Any, Any, Any]] = {}

        # Fila dedicada para tirar EventBus.publish() do callback C do PortAudio (evita deadlock)
        self._dispatch_q: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=32)
        self._dispatch_stop = threading.Event()
        self._dispatch_thread: threading.Thread | None = None

    def set_audio_gate(self, gate: Any) -> None:
        self._audio_gate = gate

    @staticmethod
    def is_backend_available() -> bool:
        if _np is None:
            return False
        try:
            import sounddevice  # noqa: F401

            return True
        except ImportError:
            return False

    @staticmethod
    def list_input_devices() -> list[dict[str, Any]]:
        try:
            import sounddevice as sd

            devices = sd.query_devices()
            raw_default = sd.default.device
            try:
                default_in = int(raw_default[0]) if hasattr(raw_default, "__getitem__") else int(raw_default)
            except (TypeError, ValueError, IndexError):
                default_in = -1
            out: list[dict[str, Any]] = []
            for idx, dev in enumerate(devices):
                if int(dev.get("max_input_channels", 0)) > 0:
                    out.append(
                        {
                            "index": idx,
                            "name": str(dev.get("name", f"Device {idx}")),
                            "channels": int(dev.get("max_input_channels", 1)),
                            "is_default": idx == default_in,
                        }
                    )
            return out
        except Exception:  # noqa: BLE001
            return []

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def running(self) -> bool:
        return self._running

    @property
    def sensitivity(self) -> float:
        return self._sensitivity

    def set_enabled(self, flag: bool) -> tuple[bool, str]:
        with self._stream_lock:
            self._enabled = bool(flag)
            if not self._enabled and self._running:
                self.stop()
                return True, "Detector de duas palmas desativado."
            if self._enabled and not self._running:
                self._paused = False
                return self.start()
            return True, f"Detector de duas palmas {'ativo' if self._enabled else 'desativado'}."

    def set_sensitivity(self, value: float) -> tuple[bool, str]:
        if value > 1.0:
            value = value / 100.0
        with self._lock:
            self._sensitivity = max(0.1, min(1.0, round(float(value), 2)))
            sens = self._sensitivity
        return True, f"Sensibilidade das duas palmas ajustada para {int(sens * 100)}%."

    def set_gap_window(self, min_gap_ms: int, max_gap_ms: int) -> tuple[bool, str]:
        """Ajusta dinamicamente a janela entre palmas (ex.: 180ms–650ms)."""
        min_ms = max(80, min(500, int(min_gap_ms)))
        max_ms = max(min_ms + 120, min(1500, int(max_gap_ms)))
        with self._lock:
            self._min_gap_s = min_ms / 1000.0
            self._max_gap_s = max_ms / 1000.0
        return True, f"Janela de duas palmas ajustada para {min_ms}ms–{max_ms}ms."

    def _compute_thresholds_locked(self) -> tuple[float, float]:
        """Calcula limiar absoluto mínimo e multiplicador sobre o ruído ambiente."""
        abs_min = 0.16 - (self._sensitivity * 0.115)  # 0.148 .. 0.045
        ratio_mult = 6.2 - (self._sensitivity * 3.0)  # 5.9 .. 3.2
        return max(0.03, abs_min), max(2.5, ratio_mult)

    def _get_dsp_masks(self, n: int) -> tuple[Any, Any, Any]:
        key = (n, self._sample_rate)
        cached = self._dsp_cache.get(key)
        if cached is not None:
            return cached
        win = _np.hanning(n).astype(_np.float32)  # type: ignore[union-attr]
        freqs = _np.fft.rfftfreq(n, d=1.0 / float(self._sample_rate))  # type: ignore[union-attr]
        band_mask = (freqs >= self.CLAP_BAND_LOW_HZ) & (freqs <= self.CLAP_BAND_HIGH_HZ)
        hf_mask = freqs >= self.CLAP_BAND_LOW_HZ
        entry = (win, band_mask, hf_mask)
        if len(self._dsp_cache) > 8:
            self._dsp_cache.clear()
        self._dsp_cache[key] = entry
        return entry

    def _analyze_frame_dsp(self, samples: Any) -> dict[str, float] | None:
        """Extrai métricas no domínio do tempo e na banda passa-faixa de palmas (1000–4000 Hz)."""
        if _np is not None:
            arr = _np.asarray(samples, dtype=_np.float32).reshape(-1)
            n = int(arr.size)
            if n < 8:
                return None
            # Remove componente DC para evitar distorção espectral
            arr = arr - float(_np.mean(arr))
            rms = float(_np.sqrt(_np.mean(arr * arr)))
            peak = float(_np.max(_np.abs(arr)))
            diff_rms = float(_np.sqrt(_np.mean(_np.diff(arr) ** 2)))

            win, band_mask, hf_mask = self._get_dsp_masks(n)
            spec = _np.fft.rfft(arr * win)
            power = (spec.real * spec.real) + (spec.imag * spec.imag)
            total_e = float(_np.sum(power)) + 1e-12
            band_e = float(_np.sum(power[band_mask]))
            hf_e = float(_np.sum(power[hf_mask]))
            band_ratio = band_e / total_e
            above_1k_ratio = hf_e / total_e

            # Sinal reconstruído estritamente na banda 1000–4000 Hz (filtro passa-banda FFT)
            bp_spec = _np.zeros_like(spec)
            bp_spec[band_mask] = spec[band_mask]
            bp_sig = _np.fft.irfft(bp_spec, n=n)
            bp_rms = float(_np.sqrt(_np.mean(bp_sig * bp_sig)))
            bp_peak = float(_np.max(_np.abs(bp_sig)))

            # Fração do quadro acima de 35% do pico: palma real é impulso CURTO (alta concentração temporal)
            imp_ratio = float(_np.mean(_np.abs(arr) >= (peak * 0.35))) if peak > 1e-6 else 1.0
        else:
            seq = [float(x) for x in samples]
            n = len(seq)
            if n < 8:
                return None
            mean_v = sum(seq) / n
            seq = [x - mean_v for x in seq]
            rms = math.sqrt(sum(x * x for x in seq) / n)
            peak = max(abs(x) for x in seq)
            diffs = [seq[i] - seq[i - 1] for i in range(1, n)]
            diff_rms = math.sqrt(sum(d * d for d in diffs) / len(diffs))
            # Aproximação leve pure-Python sem numpy
            hf_ratio_est = min(1.0, (diff_rms / (rms + 1e-6)) / 1.414)
            band_ratio = hf_ratio_est
            above_1k_ratio = hf_ratio_est
            bp_rms = rms * hf_ratio_est
            bp_peak = peak * hf_ratio_est
            imp_ratio = sum(1 for x in seq if abs(x) >= peak * 0.35) / float(n) if peak > 1e-6 else 1.0

        crest = peak / (rms + 1e-6)
        hf_ratio = diff_rms / (rms + 1e-6)
        return {
            "rms": rms,
            "peak": peak,
            "bp_rms": bp_rms,
            "bp_peak": bp_peak,
            "crest": crest,
            "hf_ratio": hf_ratio,
            "band_ratio": band_ratio,
            "above_1k_ratio": above_1k_ratio,
            "impulse_duty": imp_ratio,
        }

    def calibrate_from_frames(self, frames: list[Any]) -> dict[str, Any]:
        """Calibra piso de ruído e sensibilidade ótima a partir de quadros de áudio ambiente (determinístico)."""
        rms_vals: list[float] = []
        bp_vals: list[float] = []
        for fr in frames:
            m = self._analyze_frame_dsp(fr)
            if m is not None:
                rms_vals.append(m["rms"])
                bp_vals.append(m["bp_rms"])

        if not rms_vals:
            return {
                "ok": False,
                "message": "Nenhum quadro de áudio válido recebido para calibração.",
            }

        rms_vals.sort()
        bp_vals.sort()
        p75_idx = min(len(rms_vals) - 1, int(len(rms_vals) * 0.75))
        ambient_rms = rms_vals[p75_idx]
        ambient_bp = bp_vals[p75_idx]

        # Quanto mais ruidoso o ambiente, menor a sensibilidade automática para zerar falsos disparos
        if ambient_rms <= 0.008:
            rec_sens = 0.74
            env_label = "silencioso"
        elif ambient_rms <= 0.020:
            rec_sens = 0.65
            env_label = "normal"
        elif ambient_rms <= 0.045:
            rec_sens = 0.52
            env_label = "moderadamente ruidoso"
        else:
            rec_sens = 0.38
            env_label = "ruidoso"

        with self._lock:
            self._noise_floor = max(0.004, min(0.16, ambient_rms))
            self._band_noise_floor = max(0.003, min(0.12, ambient_bp))
            self._sensitivity = rec_sens
            self._first_clap_time = None
            report = {
                "ok": True,
                "frames_analyzed": len(rms_vals),
                "ambient_rms": round(ambient_rms, 5),
                "ambient_band_rms": round(ambient_bp, 5),
                "environment": env_label,
                "recommended_sensitivity": rec_sens,
                "sensitivity_pct": int(round(rec_sens * 100)),
                "bandpass_hz": [int(self.CLAP_BAND_LOW_HZ), int(self.CLAP_BAND_HIGH_HZ)],
                "gap_window_ms": [int(self._min_gap_s * 1000), int(self._max_gap_s * 1000)],
                "message": (
                    f"Microfone calibrado ({env_label}, ruído={ambient_rms:.4f}): "
                    f"sensibilidade ajustada para {int(round(rec_sens * 100))}% "
                    f"(filtro {int(self.CLAP_BAND_LOW_HZ)}–{int(self.CLAP_BAND_HIGH_HZ)} Hz, "
                    f"janela {int(self._min_gap_s * 1000)}–{int(self._max_gap_s * 1000)}ms)."
                ),
            }
            self._last_calibration = report
        return report

    def calibrate(self, duration_seconds: float = 2.0) -> dict[str, Any]:
        """Captura ~2s de ruído ambiente no microfone real e recalibra limiares do detector de palmas."""
        if not self.is_backend_available():
            return {
                "ok": False,
                "message": "Backend de microfone (sounddevice/numpy) indisponível para calibração.",
            }
        dur = max(0.5, min(5.0, float(duration_seconds)))
        n_frames = max(6, int((dur * self._sample_rate) / self._frame_size))

        was_running = self.pause()
        captured: list[Any] = []
        try:
            import sounddevice as sd

            with sd.InputStream(
                device=self._mic_index,
                channels=1,
                samplerate=self._sample_rate,
                blocksize=self._frame_size,
                dtype="float32",
            ) as stream:
                for _ in range(n_frames):
                    data, _ov = stream.read(self._frame_size)
                    if data is not None and len(data) > 0:
                        mono = data[:, 0].copy() if data.ndim > 1 else data.copy()
                        captured.append(mono)
            return self.calibrate_from_frames(captured)
        except Exception as exc:  # noqa: BLE001
            self._last_error = str(exc)
            return {"ok": False, "message": f"Falha ao calibrar microfone: {exc}"}
        finally:
            self.resume(restart_if_was_running=was_running)

    def _ensure_dispatcher_started(self) -> None:
        self._dispatch_stop.clear()
        if self._dispatch_thread is not None and self._dispatch_thread.is_alive():
            return
        t = threading.Thread(target=self._dispatch_loop, daemon=True, name="jarvis-clap-dispatch")
        self._dispatch_thread = t
        t.start()

    def _dispatch_loop(self) -> None:
        while not self._dispatch_stop.is_set():
            try:
                kind, payload = self._dispatch_q.get(timeout=0.4)
            except queue.Empty:
                continue
            self._emit_event_sync(kind, payload)

    def _emit_event_sync(self, kind: str, payload: dict[str, Any]) -> None:
        if kind == "first_clap":
            if self._bus is not None:
                self._bus.publish(Event(name="clap.first", payload=payload, source="clap_detector"))
        elif kind == "double_clap":
            if self._bus is not None:
                self._bus.publish(Event(name="clap.double_detected", payload=payload, source="clap_detector"))
            if self._on_double_clap is not None:
                threading.Thread(target=self._safe_fire_callback, daemon=True).start()

    def process_frame(
        self,
        samples: list[float] | Any,
        now: float | None = None,
        from_audio_callback: bool = False,
    ) -> str | None:
        """Processa um quadro de áudio mono [-1.0, 1.0] com filtro passa-banda 1000–4000 Hz.

        Retorna `'first_clap'`, `'double_clap'` ou `None`.
        """
        if not self._enabled or self._paused:
            return None

        # Bloqueio rígido contra auto-escuta: descarta tudo enquanto JARVIS fala ou em cooldown pós-fala
        if self._audio_gate is not None:
            blocked, _reason = self._audio_gate.is_mic_blocked()
            if blocked:
                with self._lock:
                    self._first_clap_time = None
                    self._last_level = 0.0
                return None

        ts = time.monotonic() if now is None else float(now)
        metrics = self._analyze_frame_dsp(samples)
        if metrics is None:
            return None

        rms = metrics["rms"]
        peak = metrics["peak"]
        bp_rms = metrics["bp_rms"]
        bp_peak = metrics["bp_peak"]
        crest = metrics["crest"]
        hf_ratio = metrics["hf_ratio"]
        band_ratio = metrics["band_ratio"]
        above_1k_ratio = metrics["above_1k_ratio"]
        impulse_duty = metrics["impulse_duty"]

        with self._lock:
            abs_min, ratio_mult = self._compute_thresholds_locked()
            self._last_level = round(min(1.0, rms * 4.5), 3)
            self._last_band_ratio = round(band_ratio, 3)

            if self._first_clap_time is not None and (ts - self._first_clap_time) > self._max_gap_s:
                self._first_clap_time = None

            dynamic_thresh = max(abs_min, self._noise_floor * ratio_mult)
            band_thresh = max(abs_min * 0.65, self._band_noise_floor * ratio_mult)

            # Critério DSP rigoroso para palma:
            # 1) Energia concentrada acima de 1000 Hz (rejeita 100% de voz humana grave, batida surda e hum 60Hz)
            # 2) Impulso curto (impulse_duty <= 0.42) e alto crest factor
            # 3) Palma natural dominante na faixa 1000–4000 Hz OU transiente agudo ultra-curto >= 1000 Hz
            is_bandpass_clap = (
                band_ratio >= 0.42
                and bp_peak >= band_thresh
                and crest >= 2.0
                and impulse_duty <= 0.45
            )
            is_sharp_hf_clap = (
                above_1k_ratio >= 0.60
                and peak >= dynamic_thresh
                and rms >= (abs_min * 0.22)
                and impulse_duty <= 0.42
                and ((crest >= 2.2 and hf_ratio >= 0.45) or crest >= 3.2)
            )
            is_clap = is_bandpass_clap or is_sharp_hf_clap

            if not is_clap:
                self._noise_floor = max(0.004, min(0.18, (self._noise_floor * 0.96) + (rms * 0.04)))
                self._band_noise_floor = max(0.003, min(0.14, (self._band_noise_floor * 0.96) + (bp_rms * 0.04)))
                return None

            # Debounce de reverberação da mesma palma (~95ms)
            if (ts - self._last_peak_time) < 0.095:
                return None
            self._last_peak_time = ts

            # Cooldown pós-ativação
            if (ts - self._last_trigger_time) < self._cooldown_s:
                return None

            if self._first_clap_time is None:
                self._first_clap_time = ts
                event_out = "first_clap"
                payload: dict[str, Any] = {"level": self._last_level, "band_ratio": self._last_band_ratio}
            else:
                gap = ts - self._first_clap_time
                if self._min_gap_s <= gap <= self._max_gap_s:
                    self._first_clap_time = None
                    self._last_trigger_time = ts
                    self._triggers_count += 1
                    event_out = "double_clap"
                    payload = {
                        "count": self._triggers_count,
                        "gap_ms": int(round(gap * 1000)),
                        "greeting": self._config.double_clap_greeting,
                    }
                else:
                    self._first_clap_time = ts
                    event_out = "first_clap"
                    payload = {"level": self._last_level, "band_ratio": self._last_band_ratio}

        if from_audio_callback:
            try:
                self._dispatch_q.put_nowait((event_out, payload))
            except queue.Full:
                pass
        else:
            self._emit_event_sync(event_out, payload)

        return event_out

    def _safe_fire_callback(self) -> None:
        try:
            assert self._on_double_clap is not None
            self._on_double_clap()
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro no callback de duas palmas: %s", exc)

    def start(self) -> tuple[bool, str]:
        """Inicia escuta contínua não-bloqueante no microfone padrão."""
        with self._stream_lock:
            if not self._enabled:
                return False, "Detector de duas palmas desabilitado em config.json."
            if self._running:
                return True, "Detector de duas palmas já está ativo."
            if not self.is_backend_available():
                self._last_error = "sounddevice/numpy não instalados."
                return False, "Instale sounddevice e numpy para ativar o detector nativo de duas palmas."

            stream = None
            try:
                import sounddevice as sd

                self._ensure_dispatcher_started()

                def _audio_cb(indata, _frames, _time_info, _status) -> None:
                    if indata is not None and len(indata) > 0:
                        mono = indata[:, 0] if indata.ndim > 1 else indata
                        self.process_frame(mono, from_audio_callback=True)

                stream = sd.InputStream(
                    device=self._mic_index,
                    channels=1,
                    samplerate=self._sample_rate,
                    blocksize=self._frame_size,
                    dtype="float32",
                    callback=_audio_cb,
                )
                stream.start()
                self._stream = stream
                self._running = True
                self._paused = False
                self._last_error = None
                self._logger.info(
                    "Detector de duas palmas ativo (1000-4000Hz, sens=%.0f%%, janela=%d-%dms).",
                    self._sensitivity * 100,
                    int(self._min_gap_s * 1000),
                    int(self._max_gap_s * 1000),
                )
                return True, (
                    f"Detector de duas palmas ativo no microfone "
                    f"(passa-banda 1000–4000 Hz, sensibilidade {int(self._sensitivity * 100)}%, "
                    f"janela {int(self._min_gap_s*1000)}–{int(self._max_gap_s*1000)}ms)."
                )
            except Exception as exc:  # noqa: BLE001
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                self._stream = None
                self._last_error = str(exc)
                self._running = False
                self._logger.warning("Não foi possível iniciar microfone para duas palmas: %s", exc)
                return False, f"Microfone indisponível para duas palmas: {exc}"

    def pause(self) -> bool:
        """Pausa e libera o stream do microfone temporariamente, drenando eventos pendentes."""
        with self._stream_lock:
            was_running = self._running
            self._paused = True
            if was_running:
                self._stop_stream_locked()
            # Drena fila pendente para evitar disparo tardio após pausa
            while True:
                try:
                    self._dispatch_q.get_nowait()
                except queue.Empty:
                    break
            return was_running

    def resume(self, restart_if_was_running: bool = True) -> None:
        """Retoma a escuta de duas palmas somente quando o áudio não estiver bloqueado."""
        with self._stream_lock:
            self._paused = False
            with self._lock:
                self._first_clap_time = None
            if restart_if_was_running and self._enabled and not self._running:
                self.start()

    def _stop_stream_locked(self) -> None:
        self._running = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:  # noqa: BLE001
                pass
            self._stream = None

    def stop(self) -> None:
        with self._stream_lock:
            self._stop_stream_locked()
            self._dispatch_stop.set()
            old_thread = self._dispatch_thread
            self._dispatch_thread = None
        if old_thread is not None and old_thread.is_alive() and old_thread is not threading.current_thread():
            old_thread.join(timeout=0.6)

    def status_dict(self) -> dict[str, Any]:
        with self._lock:
            sens = self._sensitivity
            min_ms = int(self._min_gap_s * 1000)
            max_ms = int(self._max_gap_s * 1000)
            triggers = self._triggers_count
            level = self._last_level
            band_ratio = self._last_band_ratio
            noise_floor = round(self._noise_floor, 5)
            last_cal = self._last_calibration
        return {
            "enabled": self._enabled,
            "running": self._running,
            "paused": self._paused,
            "backend_available": self.is_backend_available(),
            "sensitivity": sens,
            "min_gap_ms": min_ms,
            "max_gap_ms": max_ms,
            "bandpass_hz": [int(self.CLAP_BAND_LOW_HZ), int(self.CLAP_BAND_HIGH_HZ)],
            "noise_floor": noise_floor,
            "last_band_ratio": band_ratio,
            "last_calibration": last_cal,
            "triggers_count": triggers,
            "current_level": level,
            "last_error": self._last_error,
        }
