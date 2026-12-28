"""Testes de integração do Orquestrador, Memória, Wake Word, Skills e Confirmação em 2 etapas."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.router import parse_user_request
from main import build_jarvis


class TestOrchestratorAndMemory(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.docs_dir = self.root / "docs"
        self.docs_dir.mkdir()
        self.temp_file = self.docs_dir / "rascunho.txt"
        self.temp_file.write_text("apagar no teste", encoding="utf-8")

        self.cfg_path = self.root / "config.json"
        self.env_path = self.root / ".env"

        config_payload = {
            "assistant": {
                "name": "JARVIS",
                "wake_word": "jarvis",
                "require_wake_word_in_terminal": False,
                "persona": {"greeting": "JARVIS online. À disposição."},
            },
            "pc_control": {
                "apps": {
                    "bloco de notas": {
                        "command": "notepad.exe",
                        "args": [],
                        "aliases": ["notepad"],
                        "description": "Bloco de Notas",
                    }
                },
                "app_search_paths": [],
                "allowed_directories": {"docs": str(self.docs_dir)},
                "blocked_file_extensions": [".bat"],
                "protected_processes": ["lsass.exe"],
                "confirmation_required_actions": ["delete_file", "move_files", "terminate_process"],
                "approved_routines": {},
            },
            "knowledge_base": {"fallback_subdir": "kb_fallback"},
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
            dry_run_pc=False,
        )

    def tearDown(self) -> None:
        self.jarvis.shutdown()
        self._tmp.cleanup()

    def test_wake_word_parsing(self) -> None:
        req1 = parse_user_request("JARVIS, abre o bloco de notas")
        self.assertTrue(req1.wake_word_detected)
        self.assertEqual(req1.cleaned_text, "abre o bloco de notas")

        req2 = parse_user_request("Ei JARVIS")
        self.assertTrue(req2.wake_word_detected)
        self.assertEqual(req2.cleaned_text, "")

    def test_wake_word_only_responds_in_persona(self) -> None:
        resp = self.jarvis.handle_input("JARVIS")
        self.assertTrue(resp.success)
        self.assertIn("Sim", resp.text)

    def test_memory_learnings_preferences_and_routine(self) -> None:
        r1 = self.jarvis.handle_input("JARVIS, lembrar que prefiro café sem açúcar")
        self.assertTrue(r1.success)

        r2 = self.jarvis.handle_input("definir preferencia editor = VS Code")
        self.assertTrue(r2.success)

        r3 = self.jarvis.handle_input("adicionar rotina 08:30 Revisar arquitetura")
        self.assertTrue(r3.success)

        r_list = self.jarvis.handle_input("aprendizados")
        self.assertIn("café sem açúcar", r_list.text)

        r_pref = self.jarvis.handle_input("preferencias")
        self.assertIn("editor = VS Code", r_pref.text)

        r_rot = self.jarvis.handle_input("minha rotina")
        self.assertIn("08:30", r_rot.text)

    def test_two_step_confirmation_cancel_and_confirm_delete(self) -> None:
        # 1) Solicita exclusão e cancela
        r_req = self.jarvis.handle_input("JARVIS, excluir arquivo docs/rascunho.txt")
        self.assertTrue(r_req.requires_confirmation)
        self.assertTrue(self.temp_file.exists())

        r_cancel = self.jarvis.handle_input("não")
        self.assertTrue(r_cancel.success)
        self.assertIn("cancelada", r_cancel.text.lower())
        self.assertTrue(self.temp_file.exists())

        # 2) Solicita exclusão e confirma
        r_req2 = self.jarvis.handle_input("JARVIS, excluir arquivo docs/rascunho.txt")
        self.assertTrue(r_req2.requires_confirmation)

        r_confirm = self.jarvis.handle_input("sim")
        self.assertTrue(r_confirm.success)
        self.assertFalse(self.temp_file.exists())

    def test_voice_and_manual_kb_note_flow(self) -> None:
        r_note = self.jarvis.handle_input(
            "salvar nota arquitetura | SOLID | Princípios de design orientado a objetos."
        )
        self.assertTrue(r_note.success)

        r_search = self.jarvis.handle_input("consultar base SOLID")
        self.assertTrue(r_search.success)
        self.assertIn("SOLID", r_search.text)

        r_vol = self.jarvis.handle_input("volume voz 75")
        self.assertTrue(r_vol.success)
        self.assertIn("75%", r_vol.text)


if __name__ == "__main__":
    unittest.main()
