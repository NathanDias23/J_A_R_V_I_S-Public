"""Testes unitários do Bloco 1 (v9.0): Normalização Bíblica TTS, DSP Palmas 1–4kHz, Anti-Falso-Disparo, Clima e HUD."""

from __future__ import annotations

import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.request import Request, urlopen

from core.config import VoiceConfig
from core.router import parse_user_request
from main import build_jarvis
from sensors.weather import WeatherSensor
from ui.server import JarvisHUDServer
from voice.audio_gate import AudioGateController
from voice.clap_detector import DoubleClapDetector
from voice.neural_wake import NeuralWakeWordDetector
from voice.speech_prep import normalize_biblical_references_for_speech, sanitize_text_for_speech
from voice.wake_listener import VoiceWakeWordListener


def _make_bandpass_clap(sr: int = 16000, n: int = 512, amp: float = 0.72) -> list[float]:
    """Gera pulso impulsivo curto concentrado na faixa 1000–4000 Hz (assinatura de palma real)."""
    out = [0.001] * n
    for i in range(40, 96):
        decay = math.exp(-(i - 40) / 14.0)
        t = (i - 40) / float(sr)
        out[i] = amp * decay * (
            0.55 * math.sin(2.0 * math.pi * 1850.0 * t)
            + 0.45 * math.sin(2.0 * math.pi * 2900.0 * t)
        )
    return out


def _make_low_voice_or_hum(sr: int = 16000, n: int = 512, freq: float = 220.0, amp: float = 0.55) -> list[float]:
    """Gera onda grave (voz grave / hum / batida surda abaixo de 500 Hz) que NÃO deve disparar palmas."""
    return [amp * math.sin(2.0 * math.pi * freq * (i / float(sr))) for i in range(n)]


class _MockHttpClient:
    """Stub determinístico de ResilientHttpClient para testar fallback Open-Meteo -> wttr.in -> Cache."""

    def __init__(self, responder) -> None:
        self._responder = responder
        self.calls: list[str] = []

    def get_json(self, url: str, params=None):
        self.calls.append(url)
        return self._responder(url, params or {})


class TestV9Bloco1CriticalFixes(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Normalização Bíblica no TTS (66 livros + preservação de horários)
    # ------------------------------------------------------------------
    def test_biblical_reference_tts_normalization_and_time_preservation(self) -> None:
        self.assertEqual(
            normalize_biblical_references_for_speech("Mateus 12:10"),
            "Mateus, capítulo 12, versículo 10",
        )
        self.assertEqual(
            normalize_biblical_references_for_speech("João 3:16-18"),
            "João, capítulo 3, versículos 16 a 18",
        )
        self.assertEqual(
            normalize_biblical_references_for_speech("1 Coríntios 13:4-7"),
            "1 Coríntios, capítulo 13, versículos 4 a 7",
        )
        self.assertEqual(
            normalize_biblical_references_for_speech("1Co 13:4-7 e Sl 23:1"),
            "1 Coríntios, capítulo 13, versículos 4 a 7 e Salmos, capítulo 23, versículo 1",
        )
        self.assertEqual(
            normalize_biblical_references_for_speech("Salmos 23:1,4"),
            "Salmos, capítulo 23, versículos 1 e 4",
        )
        # Distinção Jó vs João
        self.assertEqual(
            normalize_biblical_references_for_speech("Jó 38:4 e Jo 3:16 e Jo 42:2"),
            "Jó, capítulo 38, versículo 4 e João, capítulo 3, versículo 16 e Jó, capítulo 42, versículo 2",
        )
        # Preservação rigorosa de horários reais (NÃO converte horas!)
        mixed = "A reunião começa às 12:10 e a leitura será em **Mateus 12:10** e João 3:16-18 antes das 14:30."
        spoken = sanitize_text_for_speech(mixed)
        self.assertIn("às 12:10", spoken)
        self.assertIn("Mateus, capítulo 12, versículo 10", spoken)
        self.assertIn("João, capítulo 3, versículos 16 a 18", spoken)
        self.assertIn("14:30", spoken)
        # Abreviações curtas em minúsculas que são palavras PT-BR ("na", "os", "as") NÃO disparam falso positivo
        self.assertEqual(
            normalize_biblical_references_for_speech("encontro na 12:10 com os 14:30"),
            "encontro na 12:10 com os 14:30",
        )
        # Mas abreviatura capitalizada funciona ("Is 41:10", "At 2:38", "Ap 21:4")
        self.assertEqual(
            normalize_biblical_references_for_speech("Is 41:10, At 2:38 e Ap 21:4"),
            "Isaías, capítulo 41, versículo 10, Atos, capítulo 2, versículo 38 e Apocalipse, capítulo 21, versículo 4",
        )

    # ------------------------------------------------------------------
    # 2. DSP Passa-Banda de Duas Palmas (1000–4000 Hz) + Calibração + AudioGate
    # ------------------------------------------------------------------
    def test_double_clap_bandpass_rejects_low_voice_and_calibrates(self) -> None:
        gate = AudioGateController(post_speech_cooldown_ms=650)
        det = DoubleClapDetector(
            voice_config=VoiceConfig(
                double_clap_enabled=True,
                double_clap_sensitivity=0.65,
                double_clap_min_gap_ms=180,
                double_clap_max_gap_ms=650,
                double_clap_cooldown_seconds=2.0,
            ),
            audio_gate=gate,
        )

        # Calibra com quadros silenciosos reais
        quiet_frames = [[0.002 * math.sin(i * 0.2) for i in range(512)] for _ in range(10)]
        cal = det.calibrate_from_frames(quiet_frames)
        self.assertTrue(cal["ok"])
        self.assertEqual(cal["bandpass_hz"], [1000, 4000])
        self.assertEqual(cal["gap_window_ms"], [180, 650])
        self.assertGreaterEqual(cal["recommended_sensitivity"], 0.65)

        # Voz grave / hum de 220 Hz NÃO pode disparar palma
        self.assertIsNone(det.process_frame(_make_low_voice_or_hum(freq=220.0), now=10.0))
        self.assertIsNone(det.process_frame(_make_low_voice_or_hum(freq=350.0), now=10.35))

        # Palmas impulsivas em 1000–4000 Hz dentro da janela 180ms–650ms disparam!
        self.assertEqual(det.process_frame(_make_bandpass_clap(), now=12.00), "first_clap")
        self.assertEqual(det.process_frame(_make_bandpass_clap(), now=12.32), "double_clap")

        # Bloqueio total durante SPEAKING via AudioGate
        sid = gate.begin_speaking(text="Falando agora, Senhor.", source="local")
        self.assertIsNone(det.process_frame(_make_bandpass_clap(), now=16.00))
        gate.end_speaking(session_id=sid, source="local")

    # ------------------------------------------------------------------
    # 3. Voz sem falsos disparos + Push-to-Talk + Router commas/dots
    # ------------------------------------------------------------------
    def test_wake_listener_rejects_random_conversation_and_supports_ptt(self) -> None:
        gate = AudioGateController(post_speech_cooldown_ms=650)
        wl = VoiceWakeWordListener(
            voice_config=VoiceConfig(trigger_mode="strict_wake", wake_min_confidence=0.65),
            wake_word="jarvis",
            voice_controller=None,
            audio_gate=gate,
        )

        # Conversas aleatórias SEM wake-word ou com menção casual no meio -> DESCARTADAS
        self.assertEqual(wl.extract_wake_command("bom dia pessoal vamos almoçar"), (False, ""))
        self.assertEqual(wl.extract_wake_command("ontem eu assisti um filme do jarvis muito bom"), (False, ""))
        self.assertEqual(wl.extract_wake_command("Obrigado."), (False, ""))
        # Confiança VAD baixa -> DESCARTADA mesmo com texto parecido
        self.assertEqual(wl.extract_wake_command("Ei, JARVIS, qual o clima?", vad_confidence=0.20), (False, ""))

        # Gatilho rígido no início -> ACEITO
        matched, cmd = wl.extract_wake_command("Ei, JARVIS, qual o clima hoje?", vad_confidence=0.85)
        self.assertTrue(matched)
        self.assertEqual(cmd, "qual o clima hoje?")

        # Modo push_to_talk impede ativação de escuta contínua automática
        ok, msg = wl.set_trigger_mode("push_to_talk")
        self.assertTrue(ok)
        self.assertIn("push_to_talk", wl.trigger_mode)
        started, _ = wl.start()
        self.assertFalse(started)

        # Router: não estoura IndexError em ". jarvis" e aceita vírgula em "Ei, JARVIS,"
        req_dot = parse_user_request(". jarvis")
        self.assertEqual(req_dot.raw_text, ". jarvis")
        req_comma = parse_user_request("Ei, JARVIS, qual o clima hoje?")
        self.assertTrue(req_comma.wake_word_detected)
        self.assertEqual(req_comma.cleaned_text, "qual o clima hoje?")

        # NeuralWakeWordDetector não dispara para modelos alheios (ex.: alexa)
        nw = NeuralWakeWordDetector(wake_word="hey_jarvis", threshold=0.65)
        nw._loaded = True
        nw._model = SimpleNamespace(predict=lambda _arr: {"alexa": 0.99, "hey_jarvis": 0.12})
        hit, score = nw.score_frame([0] * 1280)
        self.assertFalse(hit)
        self.assertLess(score, 0.65)

    # ------------------------------------------------------------------
    # 4. Clima resiliente: Open-Meteo -> wttr.in fallback -> Cache persistido
    # ------------------------------------------------------------------
    def test_weather_fallback_to_wttr_and_persisted_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "weather_cache.json"

            # Cenário A: Open-Meteo cai, wttr.in responde com sucesso e persiste cache
            def responder_wttr(url: str, _params: dict):
                if "open-meteo.com" in url:
                    return SimpleNamespace(ok=False, data=None, error="timeout")
                if "wttr.in" in url:
                    return SimpleNamespace(
                        ok=True,
                        error=None,
                        data={
                            "current_condition": [
                                {
                                    "temp_C": "27",
                                    "FeelsLikeC": "29",
                                    "humidity": "68",
                                    "windspeedKmph": "14",
                                    "precipMM": "0.0",
                                    "cloudcover": "30",
                                    "lang_pt": [{"value": "Parcialmente nublado"}],
                                    "localObsDateTime": "2026-12-20 14:00",
                                }
                            ],
                            "weather": [{"maxtempC": "30", "mintempC": "22", "hourly": [{"chanceofrain": "25"}]}],
                        },
                    )
                return SimpleNamespace(ok=False, data=None, error="unknown")

            http_a = _MockHttpClient(responder_wttr)
            ws_a = WeatherSensor(http_a, default_city="Dallas", cache_path=cache_file, retry_delays=(0.0,))
            rep, err = ws_a.get_weather("Dallas")
            self.assertIsNone(err)
            assert rep is not None
            self.assertEqual(rep.temperature_c, 27.0)
            self.assertIn("wttr.in", rep.source)
            self.assertFalse(rep.from_cache)
            self.assertTrue(cache_file.exists())

            # Cenário B: TODAS as redes falham -> nova instância recupera último dado do cache persistido com timestamp
            http_offline = _MockHttpClient(lambda _u, _p: SimpleNamespace(ok=False, data=None, error="sem internet"))
            ws_b = WeatherSensor(http_offline, default_city="Dallas", cache_path=cache_file, retry_delays=(0.0,))
            rep_cached, err_cached = ws_b.get_weather("Dallas")
            self.assertIsNone(err_cached)
            assert rep_cached is not None
            self.assertTrue(rep_cached.from_cache)
            self.assertEqual(rep_cached.temperature_c, 27.0)
            self.assertIn("Cache", rep_cached.source)

            # Cenário C: cidade nunca cacheada + offline -> retorna erro claro (nunca fica mudo)
            rep_none, err_none = ws_b.get_weather("CidadeInexistenteXYZ")
            self.assertIsNone(rep_none)
            self.assertIsNotNone(err_none)
            assert err_none is not None
            self.assertIn("CidadeInexistenteXYZ", err_none)

    # ------------------------------------------------------------------
    # 5. Layout sem sobreposição, botão Calibrar Palmas e otimização RAM
    # ------------------------------------------------------------------
    def test_hud_bloco1_layout_calibration_endpoint_and_ram_pause(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}}), encoding="utf-8")
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True)
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                # HTML tem barra flex .core-top-bar (sem colisão) e botão #calibrate-clap-btn
                with urlopen(f"{hud.url}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                self.assertIn("core-top-bar", html)
                self.assertIn("calibrate-clap-btn", html)
                self.assertIn("voice-trigger-mode-btn", html)

                # Core 3D tem setPaused com cancelAnimationFrame real
                with urlopen(f"{hud.url}/static/core3d.js", timeout=5) as r:
                    c3d = r.read().decode("utf-8")
                self.assertIn("cancelAnimationFrame", c3d)
                self.assertIn("setPaused", c3d)

                # Endpoint POST /api/voice/trigger-mode funciona
                req = Request(
                    f"{hud.url}/api/voice/trigger-mode",
                    data=json.dumps({"mode": "push_to_talk"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                    method="POST",
                )
                with urlopen(req, timeout=5) as r:
                    out = json.loads(r.read().decode("utf-8"))
                self.assertTrue(out["ok"])
                self.assertEqual(out["wake_listener"]["trigger_mode"], "push_to_talk")
            finally:
                hud.stop()
                jarvis.shutdown()


if __name__ == "__main__":
    unittest.main()
