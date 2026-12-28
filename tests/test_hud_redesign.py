"""Testes seguros (offline / loopback) da Fase 1+ do Redesign do HUD do J.A.R.V.I.S.

Verifica:
- Fontes Oxanium e Exo 2 salvas localmente em ui/static/vendor/ com manifesto e licença OFL;
- Zero URLs externas de CDN em HTML/CSS/JS do HUD;
- Tokens visuais exatos (#050A18, #0E1A33, #E8F4FF, #9FB3D1 e 6 cores de estado);
- Cabeçalho unificado 64px, palco principal estilo protótipo, painéis sob demanda,
  popover [Mais], abertura animada pulável, loop único JarvisRAF e entrega HTTP local.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from core.bootstrap import build_jarvis
from core.models import AssistantState
from ui.server import JarvisHUDServer
from voice.hands_free import HandsFreeVoiceCoordinator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "ui" / "static"


class TestHudRedesignPhase1(unittest.TestCase):
    def test_vendored_fonts_manifest_license_and_zero_cdn(self) -> None:
        vendor_dir = STATIC_DIR / "vendor"
        manifest_path = vendor_dir / "VENDOR_MANIFEST.json"
        self.assertTrue(manifest_path.exists(), "VENDOR_MANIFEST.json ausente em ui/static/vendor/")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = manifest.get("packages", [])
        self.assertGreaterEqual(len(entries), 2, "Manifesto deve listar Oxanium e Exo 2")

        by_name = {e["name"]: e for e in entries}
        for font_pkg in ("@fontsource/oxanium", "@fontsource/exo-2"):
            self.assertIn(font_pkg, by_name, f"Fonte vendored ausente no manifesto: {font_pkg}")
            entry = by_name[font_pkg]
            self.assertTrue(entry.get("version"), f"Versão fixada ausente para {font_pkg}")
            lic = vendor_dir / entry["license_file"]
            self.assertTrue(lic.exists(), f"Arquivo de licença ausente: {lic}")
            files = entry.get("files", [])
            self.assertGreaterEqual(len(files), 4, f"Arquivos .woff2 insuficientes para {font_pkg}")
            for fmeta in files:
                fpath = vendor_dir / fmeta["file"]
                self.assertTrue(fpath.exists(), f"Fonte local ausente: {fpath}")
                raw = fpath.read_bytes()
                self.assertEqual(len(raw), fmeta["bytes"])
                self.assertTrue(
                    hashlib.sha256(raw).hexdigest().startswith(fmeta["sha256"]),
                    f"SHA-256 divergente para {fpath}",
                )

        # Garante zero referências a CDN em todo ui/static/ (HTML, CSS, JS)
        forbidden_cdns = (
            "fonts.googleapis.com",
            "fonts.gstatic.com",
            "cdnjs.cloudflare.com",
            "unpkg.com",
            "cdn.jsdelivr.net",
        )
        for ext in ("*.html", "*.css", "*.js"):
            for asset in STATIC_DIR.rglob(ext):
                text = asset.read_text(encoding="utf-8", errors="ignore")
                for cdn in forbidden_cdns:
                    self.assertNotIn(cdn, text, f"Referência CDN proibida ({cdn}) em {asset}")

    def test_tokens_css_has_exact_palette_and_state_colors(self) -> None:
        tokens_css = (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")
        required_hex = (
            "#050A18",
            "#0E1A33",
            "#E8F4FF",
            "#9FB3D1",
            "#22D3EE",  # repouso
            "#34F5A0",  # ouvindo
            "#A78BFA",  # pensando
            "#FFB547",  # falando
            "#F472B6",  # executando
            "#FF4D6D",  # erro
        )
        upper = tokens_css.upper()
        for hex_code in required_hex:
            self.assertIn(hex_code, upper, f"Cor obrigatória ausente em tokens.css: {hex_code}")

        self.assertIn('font-family: "Oxanium"', tokens_css)
        self.assertIn('font-family: "Exo 2"', tokens_css)
        self.assertIn("prefers-reduced-motion: reduce", tokens_css)

    def test_hud_serves_phase1_assets_and_prototype_dom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}, "mausbot": {"enabled": False}}),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")

            jarvis = build_jarvis(
                config_path=cfg_path,
                env_path=env_path,
                base_dir=root,
                dry_run_pc=True,
                lazy_services=True,
            )
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                with urlopen(f"{hud.url}/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")

                for marker in (
                    "/static/css/tokens.css",
                    "/static/js/raf_scheduler.js",
                    "hud-boot-intro",
                    "boot-skip-btn",
                    "hud-topbar",
                    "state-pill-text",
                    "hud-fps-pill",
                    "drawer-chat",
                    "drawer-hoje",
                    "drawer-mundo",
                    "btn-more-actions",
                    "more-actions-popover",
                    "hud-toast-stack",
                    "GESTÃO DIÁRIA",
                    "TELEMETRIA GLOBAL",
                ):
                    self.assertIn(marker, html, f"Marcador Fase 1 ausente no HTML: {marker}")

                for asset, expected_mime_part in (
                    ("/static/css/tokens.css", "text/css"),
                    ("/static/js/raf_scheduler.js", "javascript"),
                    ("/static/js/state_machine.js", "javascript"),
                    ("/static/vendor/fonts/oxanium-latin-700-normal.woff2", "font/woff2"),
                    ("/static/vendor/fonts/exo-2-latin-400-normal.woff2", "font/woff2"),
                ):
                    with urlopen(f"{hud.url}{asset}", timeout=5) as resp:
                        self.assertEqual(resp.status, 200, f"Falha ao servir {asset}")
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        self.assertIn(expected_mime_part, ctype, f"MIME inesperado para {asset}: {ctype}")
                        self.assertGreater(len(resp.read()), 500)
            finally:
                hud.stop()
                jarvis.shutdown()


class TestHudRedesignPhase2(unittest.TestCase):
    def test_state_machine_demo_analyser_and_core_profiles(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        for marker in (
            "/static/js/state_machine.js",
            "listening-alert-bar",
            "listening-level-fill",
            "cancel-listening-btn",
            "demo-states-bar",
            'data-demo-state="idle"',
            'data-demo-state="listening"',
            'data-demo-state="thinking"',
            'data-demo-state="speaking"',
            'data-demo-state="acting"',
            'data-demo-state="error"',
            "demo-clap-btn",
            "demo-auto-btn",
        ):
            self.assertIn(marker, html, f"Marcador Fase 2 ausente em index.html: {marker}")

        sm_js = (STATIC_DIR / "js" / "state_machine.js").read_text(encoding="utf-8")
        for token in ("REPOUSO", "OUVINDO", "PENSANDO", "FALANDO", "EXECUTANDO", "ERRO", "estados", "triggerWakeAlert"):
            self.assertIn(token, sm_js)

        voice_js = (STATIC_DIR / "js" / "voice_tts.js").read_text(encoding="utf-8")
        for token in ("createAnalyser", "createMediaStreamSource", "createMediaElementSource", "getByteTimeDomainData", "cancelListening"):
            self.assertIn(token, voice_js)

        core_js = (STATIC_DIR / "core3d.js").read_text(encoding="utf-8")
        for state_key in ("idle:", "listening:", "thinking:", "speaking:", "acting:", "error:", "uShock1", "uShock2"):
            self.assertIn(state_key, core_js)

    def test_audio_level_sse_subscription_and_voice_stop_cancels_listening(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}, "mausbot": {"enabled": False}}),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")

            jarvis = build_jarvis(
                config_path=cfg_path,
                env_path=env_path,
                base_dir=root,
                dry_run_pc=True,
                lazy_services=True,
            )

            started_ev = threading.Event()
            seen_levels: list[dict] = []
            jarvis.event_bus.subscribe("audio.level", lambda ev: seen_levels.append(dict(ev.payload)))

            def fake_recorder(mic_device_index=None, is_blocked_fn=None, on_level=None, cancel_event=None):
                started_ev.set()
                if on_level:
                    on_level(0.68)
                if cancel_event is not None:
                    cancel_event.wait(timeout=3.0)
                    if cancel_event.is_set():
                        return None, {"speech_detected": False, "cancelled": True}
                return None, {"speech_detected": False}

            jarvis.hands_free = HandsFreeVoiceCoordinator(
                jarvis,
                recorder_fn=fake_recorder,
                chime_fn=lambda _tone: False,
            )

            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            self.assertIn("audio.level", hud._subscribed_events)
            hud.start(open_browser=False, blocking=False)
            try:
                self.assertTrue(jarvis.hands_free.trigger_async(source="core_click"))
                self.assertTrue(started_ev.wait(timeout=3.0), "fake_recorder não iniciou a tempo")

                req = Request(
                    f"{hud.url}/api/voice/stop",
                    data=b"{}",
                    headers={
                        "Content-Type": "application/json",
                        "X-Jarvis-Token": hud.session_token,
                        "Origin": hud.url,
                    },
                    method="POST",
                )
                with urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.loads(resp.read().decode("utf-8"))

                self.assertTrue(body.get("ok"))
                self.assertTrue(body.get("cancelled_listening"))

                # Aguarda thread hands-free encerrar após cancel_event
                deadline = time.monotonic() + 3.0
                while jarvis.hands_free.is_listening and time.monotonic() < deadline:
                    time.sleep(0.02)

                self.assertFalse(jarvis.hands_free.is_listening)
                self.assertEqual(jarvis.state, AssistantState.IDLE)
                self.assertTrue(any(item.get("level", 0) >= 0.6 for item in seen_levels), f"audio.level não publicado: {seen_levels}")
                self.assertEqual(seen_levels[-1].get("level"), 0.0)
            finally:
                hud.stop()
                jarvis.shutdown()


class TestHudRedesignPhase3(unittest.TestCase):
    def test_natural_earth_vendored_locally_and_served_http(self) -> None:
        vendor_dir = STATIC_DIR / "vendor"
        manifest = json.loads((vendor_dir / "VENDOR_MANIFEST.json").read_text(encoding="utf-8"))
        by_name = {p["name"]: p for p in manifest.get("packages", [])}
        self.assertIn("natural-earth-110m-land", by_name)

        entry = by_name["natural-earth-110m-land"]
        self.assertTrue((vendor_dir / entry["license_file"]).exists())
        geo_meta = entry["files"][0]
        geo_path = vendor_dir / geo_meta["file"]
        raw = geo_path.read_bytes()
        self.assertEqual(len(raw), geo_meta["bytes"])
        self.assertTrue(hashlib.sha256(raw).hexdigest().startswith(geo_meta["sha256"]))

        geo_data = json.loads(raw.decode("utf-8"))
        self.assertGreaterEqual(len(geo_data.get("rings", [])), 100)

        # Verifica entrega local via JarvisHUDServer (zero CDN)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}, "mausbot": {"enabled": False}}),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True, lazy_services=True)
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                with urlopen(f"{hud.url}/static/vendor/geo/ne_110m_land.json", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertIn("json", (resp.headers.get("Content-Type") or "").lower())
                    self.assertEqual(len(resp.read()), geo_meta["bytes"])
            finally:
                hud.stop()
                jarvis.shutdown()

    def test_gods_eye_fixes_stuck_loading_and_removes_invented_fallbacks(self) -> None:
        globe_js = (STATIC_DIR / "js" / "gods_eye_globe.js").read_text(encoding="utf-8")
        for token in ("ne_110m_land.json", "computeSubsolarVec3", "drawSolarTerminator", "JarvisRAF", "flyTo"):
            self.assertIn(token, globe_js)

        app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn("renderGodsEyePanel(lastGodsEye)", app_js)
        self.assertIn("godsEyeInFlight", app_js)
        self.assertIn("renderGodsEyeError", app_js)

        v9_js = (STATIC_DIR / "js" / "v9_panels.js").read_text(encoding="utf-8")
        for invented in ("|| 2560", "|| 1350", "|| 1750", '|| "85k'):
            self.assertNotIn(invented, v9_js, f"Número inventado ainda presente em v9_panels.js: {invented}")


class TestHudRedesignPhase4(unittest.TestCase):
    def test_hq_lateral_elevator_distinct_floor_colors_and_raf(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        for marker in (
            "hq-with-elevator",
            "hq-elevator-sidebar",
            "hq-elev-cabin",
            "hq-canvas-stage",
            "1F Comando",
            "2F Eng/RPA",
            "3F Negócios",
            "4F Cyber WSL",
            "5F Dallas/ADS",
            "6F Biblioteca",
            "hq-fs-topbar",
            "hq-fs-exit-btn",
        ):
            self.assertIn(marker, html, f"Marcador Fase 4 ausente em index.html: {marker}")

        css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
        for fl in range(1, 7):
            self.assertIn(f'#office-hq-shell[data-floor="{fl}"]', css)
            self.assertIn(f'.hq-floor-btn[data-floor="{fl}"]', css)

        iso_js = (STATIC_DIR / "js" / "office_iso.js").read_text(encoding="utf-8")
        for token in (
            "floorTransProgress",
            "floorBannerFlashUntil",
            "JarvisRAF",
            '"office-iso"',
            "isWorking",
            "DALLAS / TX",
            "66 LIVROS",
        ):
            self.assertIn(token, iso_js, f"Recurso Fase 4 ausente em office_iso.js: {token}")


class TestHudRedesignPhase5(unittest.TestCase):
    def test_phase5_assets_served_and_dom_markers_present(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        for marker in (
            "/static/js/ui_sounds.js",
            "/static/js/card_tilt.js",
            "/static/js/command_palette.js",
            "ui-sounds-btn",
            "cyber-score-card",
            "cyber-health-arc",
            "cyber-health-score",
            "cyber-scan-bar",
            "doctor-progress-wrap",
            "doctor-progress-bar",
            "cmd-palette-modal",
            "cmd-palette-input",
            "cmd-palette-list",
        ):
            self.assertIn(marker, html, f"Marcador Fase 5 ausente em index.html: {marker}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "config.json"
            env_path = root / ".env"
            cfg_path.write_text(
                json.dumps({"ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False}, "mausbot": {"enabled": False}}),
                encoding="utf-8",
            )
            env_path.write_text(f"LOCAL_DATA_DIR={root / 'data'}\nEXTERNAL_DRIVE_PATH=\n", encoding="utf-8")
            jarvis = build_jarvis(config_path=cfg_path, env_path=env_path, base_dir=root, dry_run_pc=True, lazy_services=True)
            hud = JarvisHUDServer(jarvis, host="127.0.0.1", port=0)
            hud.start(open_browser=False, blocking=False)
            try:
                for asset in (
                    "/static/js/ui_sounds.js",
                    "/static/js/card_tilt.js",
                    "/static/js/command_palette.js",
                ):
                    with urlopen(f"{hud.url}{asset}", timeout=5) as resp:
                        self.assertEqual(resp.status, 200, f"Falha ao servir {asset}")
                        self.assertIn("javascript", (resp.headers.get("Content-Type") or "").lower())
                        self.assertGreater(len(resp.read()), 400)
            finally:
                hud.stop()
                jarvis.shutdown()

    def test_phase5_features_sounds_palette_transitions_and_tabs(self) -> None:
        sounds_js = (STATIC_DIR / "js" / "ui_sounds.js").read_text(encoding="utf-8")
        self.assertIn("let enabled = false;", sounds_js)
        self.assertIn('st === "listening"', sounds_js)
        self.assertIn("isMicListening", sounds_js)

        palette_js = (STATIC_DIR / "js" / "command_palette.js").read_text(encoding="utf-8")
        for token in ("ArrowDown", "ArrowUp", 'String(e.key).toLowerCase() === "k"', "createCommandPalette"):
            self.assertIn(token, palette_js)

        tilt_js = (STATIC_DIR / "js" / "card_tilt.js").read_text(encoding="utf-8")
        self.assertIn('dataset?.perf === "eco"', tilt_js)
        self.assertIn("isReducedMotion", tilt_js)

        app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
        self.assertIn("startViewTransition", app_js)
        self.assertIn("doctor-check-ico", app_js)
        self.assertIn("Marcando item", app_js)

        v9_js = (STATIC_DIR / "js" / "v9_panels.js").read_text(encoding="utf-8")
        for token in ("ws-tool-icon-lg", "ws-timeline", "updateCyberHealthRing", "Como corrigir", "cyber-score-count"):
            self.assertIn(token, v9_js)

        conn_js = (STATIC_DIR / "js" / "connections_v10.js").read_text(encoding="utf-8")
        for token in ("conn-card-form", 'for="${inputId}"', "conn-test-ring", "✕ Falha — Causa:", "✓ Sucesso:"):
            self.assertIn(token, conn_js)


class TestHudRedesignPhase6(unittest.TestCase):
    @staticmethod
    def _luminance(hex_color: str) -> float:
        h = hex_color.lstrip("#")
        chans = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in chans]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def _contrast(self, fg: str, bg: str) -> float:
        a, b = sorted((self._luminance(fg), self._luminance(bg)), reverse=True)
        return (a + 0.05) / (b + 0.05)

    def test_wcag_aa_contrast_for_palette_and_state_colors(self) -> None:
        for fg in ("#E8F4FF", "#9FB3D1"):
            for bg in ("#050A18", "#0E1A33"):
                self.assertGreaterEqual(self._contrast(fg, bg), 4.5, f"{fg} sobre {bg} abaixo de AA")
        for state_color in ("#22D3EE", "#34F5A0", "#A78BFA", "#FFB547", "#F472B6", "#FF4D6D"):
            self.assertGreaterEqual(self._contrast(state_color, "#050A18"), 4.5, f"{state_color} sobre fundo abaixo de AA")

    def test_no_backdrop_blur_on_scrolling_cards_outside_maximo_and_aurora_paused(self) -> None:
        tokens = (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")
        self.assertIn('body:not([data-perf="maximo"]) .glass-card', tokens)
        self.assertIn('body:not([data-view="core"]) .hud-aurora-layer', tokens)
        self.assertIn("animation-play-state: paused", tokens)
        self.assertIn("prefers-reduced-motion: reduce", tokens)
        self.assertIn(":focus-visible", tokens)

    def test_raf_tasks_are_keyed_and_transient_tasks_unregister(self) -> None:
        raf_js = (STATIC_DIR / "js" / "raf_scheduler.js").read_text(encoding="utf-8")
        self.assertIn("tasks.set(id,", raf_js)
        self.assertIn("getActiveTaskCount", raf_js)
        self.assertIn("document.hidden", raf_js)

        # Nenhum requestAnimationFrame solto fora do escalonador, do núcleo 3D, do fallback do globo e do HQ.
        allowed = {"raf_scheduler.js", "core3d.js", "gods_eye_globe.js", "office_iso.js", "office.js"}
        for js in list(STATIC_DIR.glob("*.js")) + list((STATIC_DIR / "js").glob("*.js")):
            if js.name in allowed:
                continue
            text = js.read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn("requestAnimationFrame(", text, f"requestAnimationFrame solto em {js.name}")

    def test_palette_dialog_accessibility_and_toasts_are_announced(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('role="dialog" aria-modal="true"', html)
        self.assertIn('aria-live="polite"', html)


if __name__ == "__main__":
    unittest.main()
