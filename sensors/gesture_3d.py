"""Módulo opcional e desacoplado de Telemetria Gestual / 3D (desligado por padrão para zero peso no boot)."""

from __future__ import annotations

import importlib.util
import logging
import math
import os
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.config import Gesture3DConfig
from core.events import Event, EventBus
from core.models import local_now

HAND_LANDMARKER_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/1/hand_landmarker.task"
)

VALID_GESTURES = {
    "idle",
    "palm_rotate",
    "pinch_zoom",
    "spread_explode",
    "fist_reset",
    "wave_wake",
}


@dataclass(frozen=True)
class GestureFrame:
    """Telemetria normalizada enviada ao núcleo holográfico 3D do HUD."""

    gesture: str
    dx: float = 0.0  # -1.0..1.0 rotação horizontal
    dy: float = 0.0  # -1.0..1.0 inclinação vertical
    zoom: float = 1.0  # 0.5..2.0 escala
    explode: float = 0.0  # 0.0..1.0 separação/explosão dos anéis/partículas
    confidence: float = 1.0
    simulated: bool = False
    timestamp: str = field(default_factory=lambda: local_now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "gesture": self.gesture,
            "dx": round(self.dx, 3),
            "dy": round(self.dy, 3),
            "zoom": round(self.zoom, 3),
            "explode": round(self.explode, 3),
            "confidence": round(self.confidence, 3),
            "simulated": self.simulated,
            "timestamp": self.timestamp,
        }


class GestureTelemetryController:
    """Controlador 100% lazy de visão gestual 3D (OpenCV + MediaPipe opcionais).

    Quando desativado ou sem câmera/SDK instalado, não importa OpenCV/MediaPipe e tem custo 0 no boot.
    Também suporta gestos simulados via API/HUD para manipulação 3D interativa sem webcam.
    """

    def __init__(
        self,
        config: Gesture3DConfig,
        event_bus: EventBus | None = None,
    ) -> None:
        self._config = config
        self._bus = event_bus
        self._logger = logging.getLogger("jarvis.sensors.gesture_3d")
        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_frame = GestureFrame(gesture="idle", simulated=True)
        self._reason = "Desativado por padrão (zero impacto no boot)."

    @staticmethod
    def detect_sdk() -> dict[str, bool]:
        """Inspeciona disponibilidade de OpenCV/MediaPipe sem carregar módulos pesados na RAM."""
        cv2_ok = importlib.util.find_spec("cv2") is not None
        mp_ok = importlib.util.find_spec("mediapipe") is not None
        return {
            "opencv_installed": cv2_ok,
            "mediapipe_installed": mp_ok,
            "sdk_available": cv2_ok and mp_ok,
        }

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled)

    @property
    def running(self) -> bool:
        return self._running

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._running:
                return True, "Telemetria gestual 3D já está ativa."
            sdk = self.detect_sdk()
            if not sdk["sdk_available"]:
                self._reason = (
                    "SDK opcional ausente (instale 'pip install opencv-python mediapipe' para usar webcam). "
                    "Controles 3D interativos continuam disponíveis no HUD."
                )
                return False, self._reason
            self._stop_event.clear()
            self._running = True
            self._reason = f"Capturando gestos na câmera #{self._config.camera_index}."
            self._thread = threading.Thread(
                target=self._capture_loop,
                daemon=True,
                name="jarvis-gesture-3d",
            )
            self._thread.start()
            return True, self._reason

    def stop(self) -> tuple[bool, str]:
        with self._lock:
            if not self._running:
                self._reason = "Telemetria gestual 3D em standby."
                return True, self._reason
            self._stop_event.set()
            t = self._thread
            self._running = False
            self._reason = "Telemetria gestual 3D desligada."
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        return True, "Telemetria gestual 3D parada."

    def toggle(self, enable: bool) -> tuple[bool, str]:
        return self.start() if enable else self.stop()

    def emit_simulated_gesture(
        self,
        gesture: str = "spread_explode",
        dx: float = 0.0,
        dy: float = 0.0,
        zoom: float = 1.0,
        explode: float = 0.0,
    ) -> dict[str, Any]:
        """Emite um quadro gestual validado para o holograma 3D (útil sem webcam ou em testes)."""
        clean_g = gesture.strip().lower()
        if clean_g not in VALID_GESTURES:
            clean_g = "palm_rotate"
        frame = GestureFrame(
            gesture=clean_g,
            dx=max(-1.0, min(1.0, float(dx))),
            dy=max(-1.0, min(1.0, float(dy))),
            zoom=max(0.5, min(2.0, float(zoom))),
            explode=max(0.0, min(1.0, float(explode))),
            confidence=1.0,
            simulated=True,
        )
        with self._lock:
            self._last_frame = frame
        payload = frame.to_dict()
        if self._bus is not None:
            self._bus.publish(Event(name="gesture.telemetry", payload=payload, source="gesture_3d"))
        return payload

    @staticmethod
    def _build_frame_from_landmarks(lm: Any) -> GestureFrame:
        """Converte os 21 marcos da mão (MediaPipe Solutions ou Tasks) em GestureFrame."""
        wrist = lm[0]
        thumb = lm[4]
        index_tip = lm[8]
        pinky_tip = lm[20]

        pinch_dist = math.hypot(thumb.x - index_tip.x, thumb.y - index_tip.y)
        spread_dist = math.hypot(thumb.x - pinky_tip.x, thumb.y - pinky_tip.y)
        dx = max(-1.0, min(1.0, (0.5 - wrist.x) * 2.2))
        dy = max(-1.0, min(1.0, (0.5 - wrist.y) * 2.2))

        if spread_dist > 0.34:
            gesture = "spread_explode"
            explode = min(1.0, (spread_dist - 0.20) * 2.4)
            zoom = 1.15
        elif pinch_dist < 0.06:
            gesture = "pinch_zoom"
            explode = 0.0
            zoom = 1.45
        else:
            gesture = "palm_rotate"
            explode = 0.0
            zoom = 1.0

        return GestureFrame(
            gesture=gesture,
            dx=dx,
            dy=dy,
            zoom=zoom,
            explode=explode,
            confidence=0.9,
            simulated=False,
        )

    def _publish_frame(self, frame: GestureFrame) -> None:
        with self._lock:
            self._last_frame = frame
        if self._bus is not None:
            self._bus.publish(Event(name="gesture.telemetry", payload=frame.to_dict(), source="gesture_3d"))

    @staticmethod
    def _resolve_hand_landmarker_model() -> Path:
        """Localiza ou baixa uma única vez o modelo oficial hand_landmarker.task para MediaPipe Tasks."""
        env_path = os.environ.get("JARVIS_HAND_LANDMARKER_MODEL", "").strip()
        if env_path:
            p = Path(env_path)
            if p.is_file() and p.stat().st_size > 100_000:
                return p

        cache_dir = Path.home() / ".cache" / "jarvis"
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / "hand_landmarker.task"
        if target.is_file() and target.stat().st_size > 100_000:
            return target

        tmp_path = cache_dir / "hand_landmarker.task.tmp"
        with urllib.request.urlopen(HAND_LANDMARKER_MODEL_URL, timeout=25) as resp:  # noqa: S310
            tmp_path.write_bytes(resp.read())
        tmp_path.replace(target)
        return target

    def _capture_loop(self) -> None:
        """Loop isolado de captura de mão via MediaPipe (Tasks 1.x ou Solutions legado)."""
        cap = None
        try:
            import cv2  # type: ignore[import-not-found]
            import mediapipe as mp  # type: ignore[import-not-found]

            cap = cv2.VideoCapture(self._config.camera_index)
            if not cap or not cap.isOpened():
                with self._lock:
                    self._running = False
                    self._reason = f"Câmera #{self._config.camera_index} não encontrada ou ocupada."
                return

            frame_delay = 1.0 / max(4, min(30, int(self._config.fps_limit)))

            if hasattr(mp, "solutions") and hasattr(mp.solutions, "hands"):
                mp_hands = mp.solutions.hands
                with mp_hands.Hands(
                    max_num_hands=1,
                    min_detection_confidence=0.65,
                    min_tracking_confidence=0.6,
                ) as hands:
                    while not self._stop_event.is_set():
                        ok, bgr = cap.read()
                        if not ok:
                            time.sleep(0.15)
                            continue
                        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                        res = hands.process(rgb)
                        if res.multi_hand_landmarks:
                            self._publish_frame(self._build_frame_from_landmarks(res.multi_hand_landmarks[0].landmark))
                        time.sleep(frame_delay)
            else:
                # MediaPipe >= 0.10.30 / 1.x (Tasks API: HandLandmarker)
                model_path = self._resolve_hand_landmarker_model()
                vision = mp.tasks.vision
                options = vision.HandLandmarkerOptions(
                    base_options=mp.tasks.BaseOptions(model_asset_path=str(model_path)),
                    running_mode=vision.RunningMode.VIDEO,
                    num_hands=1,
                    min_hand_detection_confidence=0.65,
                    min_tracking_confidence=0.6,
                )
                last_ts_ms = 0
                with vision.HandLandmarker.create_from_options(options) as landmarker:
                    while not self._stop_event.is_set():
                        ok, bgr = cap.read()
                        if not ok:
                            time.sleep(0.15)
                            continue
                        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                        ts_ms = max(last_ts_ms + 1, int(time.monotonic() * 1000))
                        last_ts_ms = ts_ms
                        res = landmarker.detect_for_video(mp_image, ts_ms)
                        if res.hand_landmarks:
                            self._publish_frame(self._build_frame_from_landmarks(res.hand_landmarks[0]))
                        time.sleep(frame_delay)
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Loop gestual 3D encerrado: %s", exc)
            with self._lock:
                self._reason = f"Falha na captura gestual: {exc}"
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:  # noqa: BLE001
                    pass
            with self._lock:
                self._running = False

    def status_dict(self) -> dict[str, Any]:
        sdk = self.detect_sdk()
        with self._lock:
            return {
                "enabled": self.enabled,
                "running": self._running,
                "camera_index": self._config.camera_index,
                "target_fps": self._config.fps_limit,
                "fps_limit": self._config.fps_limit,
                "reason": self._reason,
                "last_frame": self._last_frame.to_dict(),
                **sdk,
            }
