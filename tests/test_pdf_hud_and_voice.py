"""Testes de PDF puro, Vault Obsidian + pendências, servidor HUD HTTP, voz ElevenLabs/Fish e Spotify."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from core.config import VoiceConfig
from integrations.windows.document_generator import build_pdf_bytes
from main import build_jarvis
from ui.server import JarvisHUDServer
from voice.controller import VoiceController


class TestPDFObsidianHUDAndVoice(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.docs_dir = self.root / "docs"
        self.docs_dir.mkdir()

        self.cfg_path = self.root / "config.json"
        self.env_path = self.root / ".env"

        config_payload = {
            "assistant": {
                "name": "JARVIS",
                "user_title": "Senhor",
                "wake_word": "jarvis",
                "require_wake_word_in_terminal": False,
            },
            "llm": {"provider": "groq", "model": "llama-3.3-70b-versatile", "groq_api_keys": []},
            "ui": {"host": "127.0.0.1", "port": 0, "open_browser_on_start": False},
            "pc_control": {
                "apps": {"bloco de notas": {"command": "notepad.exe", "args": [], "aliases": ["notepad"]}},
                "app_search_paths": [],
                "allowed_directories": {"docs": str(self.docs_dir)},
                "blocked_file_extensions": [".bat"],
                "protected_processes": ["lsass.exe"],
                "confirmation_required_actions": ["delete_file"],
                "approved_routines": {},
            },
            "knowledge_base": {"fallback_subdir": "kb_fallback", "obsidian_compatible": True},
            "memory": {"short_term_limit": 10, "database_filename": "mem.db"},
            "sensors": {"default_city": "São Paulo", "http_timeout_seconds": 3},
            "voice": {"mode": "text", "tts_engine": "none", "stt_engine": "none"},
        }
        self.cfg_path.write_text(json.dumps(config_payload), encoding="utf-8")
        self.env_path.write_text(
            f"LOCAL_DATA_DIR={self.root / 'data'}\nEXTERNAL_DRIVE_PATH=\n",
            encoding="utf-8",
        )
        self.jarvis = build_jarvis(
            config_path=self.cfg_path,
            env_path=self.env_path,
            base_dir=self.root,
            dry_run_pc=True,
        )

    def tearDown(self) -> None:
        self.jarvis.shutdown()
        self._tmp.cleanup()

    def test_pure_python_pdf_generation_and_skill_command(self) -> None:
        pdf_bytes = build_pdf_bytes("Relatório Estratégico", "Conteúdo com acentuação: ação, coração, revisão.")
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertIn(b"xref", pdf_bytes)
        self.assertTrue(pdf_bytes.strip().endswith(b"%%EOF"))

        resp = self.jarvis.handle_input("JARVIS, criar pdf Plano Semanal | Foco total em entrega e estudos.")
        self.assertTrue(resp.success)
        pdf_path = Path(resp.data["path"])
        self.assertTrue(pdf_path.exists())
        self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF-1.4"))

    def test_obsidian_frontmatter_moc_and_pending_sync(self) -> None:
        resp = self.jarvis.handle_input("salvar nota ia | Agentes | Arquitetura modular com memória persistente.")
        self.assertTrue(resp.success)
        md_path = Path(resp.data["markdown_path"])
        content = md_path.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("---\n"))
        self.assertIn("[[MOC_Index]]", content)

        status = self.jarvis.knowledge_base.get_status(refresh=True)
        self.assertGreaterEqual(status.pending_sync_count, 1)
        self.assertTrue((status.active_root / "MOC_Index.md").exists())
        self.assertTrue((status.active_root / "README_Vault.md").exists())

    def test_spotify_dry_run_and_voice_fallback_engines(self) -> None:
        sp = self.jarvis.handle_input("JARVIS, tocar música")
        self.assertTrue(sp.success)

        sp_next = self.jarvis.handle_input("próxima música")
        self.assertTrue(sp_next.success)

        # Sem chaves ElevenLabs/Fish Audio deve recusar troca graciosamente sem derrubar o sistema
        vc = VoiceController(VoiceConfig(mode="text", tts_engine="none", stt_engine="none"))
        ok_el, _ = vc.set_tts_engine("elevenlabs")
        self.assertFalse(ok_el)
        ok_fish, _ = vc.set_tts_engine("fish_audio")
        self.assertFalse(ok_fish)

    def test_speech_sanitizer_removes_robotic_artifacts(self) -> None:
        from voice.speech_prep import sanitize_text_for_speech

        raw = (
            "**Status:** Cotação USD-BRL: R$ 5.42 | "
            "Salvo em C:\\Users\\User\\Desktop\\relatorio.pdf — "
            "Adicione GROQ_API_KEYS no .env (https://console.groq.com)"
        )
        spoken = sanitize_text_for_speech(raw)
        self.assertNotIn("**", spoken)
        self.assertNotIn("|", spoken)
        self.assertNotIn("https://", spoken)
        self.assertNotIn("C:\\Users", spoken)
        self.assertIn("dólar para real", spoken)
        self.assertIn("5 reais e 42 centavos", spoken)
        self.assertIn("arquivo de ambiente", spoken)

    def test_hud_http_server_status_command_and_custom_face(self) -> None:
        hud = JarvisHUDServer(self.jarvis, host="127.0.0.1", port=0)
        hud.start(open_browser=False, blocking=False)
        try:
            with urlopen(f"{hud.url}/", timeout=5) as r_home:
                html = r_home.read().decode("utf-8")
                self.assertIn("NEURAL HUD", html)

            with urlopen(f"{hud.url}/api/status", timeout=5) as r_stat:
                status_data = json.loads(r_stat.read().decode("utf-8"))
                self.assertEqual(status_data["assistant_name"], "JARVIS")
                self.assertEqual(status_data["state"], "idle")

            cmd_req = Request(
                f"{hud.url}/api/command",
                data=json.dumps({"text": "JARVIS, status ia"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Jarvis-Token": hud.session_token},
                method="POST",
            )
            with urlopen(cmd_req, timeout=5) as r_cmd:
                cmd_data = json.loads(r_cmd.read().decode("utf-8"))
                self.assertTrue(cmd_data["success"])
                self.assertIn("groq", cmd_data["text"].lower())
        finally:
            hud.stop()


if __name__ == "__main__":
    unittest.main()
