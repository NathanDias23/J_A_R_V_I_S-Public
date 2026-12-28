"""Testes de política de permissões, controle local do PC, confirmação e auditoria."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.config import PCControlConfig
from core.logging_config import AuditLogger
from core.models import AppEntry, RoutineEntry
from core.permissions import PermissionPolicy
from integrations.windows.pc_controller import WindowsPCController


class TestPermissionsAndPCController(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.allowed_dir = self.root / "autorizado"
        self.outside_dir = self.root / "proibido"
        self.logs_dir = self.root / "logs"
        self.allowed_dir.mkdir()
        self.outside_dir.mkdir()

        self.sample_file = self.allowed_dir / "nota.txt"
        self.sample_file.write_text("Conteúdo de teste do JARVIS.", encoding="utf-8")
        self.blocked_script = self.allowed_dir / "perigo.bat"
        self.blocked_script.write_text("@echo off", encoding="utf-8")
        self.outside_file = self.outside_dir / "segredo.txt"
        self.outside_file.write_text("Fora da whitelist", encoding="utf-8")

        self.pc_config = PCControlConfig(
            apps={
                "bloco de notas": AppEntry(
                    name="bloco de notas",
                    command="notepad.exe",
                    aliases=("notepad", "notas"),
                    description="Bloco de Notas",
                )
            },
            app_search_paths=(),
            allowed_directories={"docs": self.allowed_dir},
            blocked_file_extensions=(".bat", ".ps1"),
            protected_processes=("lsass.exe", "explorer.exe"),
            confirmation_required_actions=("delete_file", "move_files", "terminate_process", "run_routine"),
            approved_routines={
                "rede": RoutineEntry(
                    name="rede",
                    command="ipconfig",
                    description="Status de rede",
                    requires_confirmation=False,
                ),
                "flush": RoutineEntry(
                    name="flush",
                    command="ipconfig",
                    args=("/flushdns",),
                    description="Limpar DNS",
                    requires_confirmation=True,
                ),
            },
        )
        self.policy = PermissionPolicy(self.pc_config)
        self.audit = AuditLogger(self.logs_dir)
        self.controller = WindowsPCController(
            pc_config=self.pc_config,
            permissions=self.policy,
            audit_logger=self.audit,
            dry_run=True,
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_blocks_path_outside_whitelist_and_traversal(self) -> None:
        decision_outside = self.policy.check_path_access(str(self.outside_file), action="read")
        self.assertFalse(decision_outside.allowed)

        traversal = self.policy.check_path_access("docs/../proibido/segredo.txt", action="read")
        self.assertFalse(traversal.allowed)

    def test_blocks_dangerous_extension_on_generic_open(self) -> None:
        decision = self.policy.check_path_access("docs/perigo.bat", action="open_file")
        self.assertFalse(decision.allowed)

    def test_open_configured_app_by_alias_and_logs_audit(self) -> None:
        res = self.controller.open_application("notepad")
        self.assertTrue(res.success)
        self.assertTrue(res.audit_logged)
        records = self.audit.recent(limit=5)
        self.assertEqual(records[-1]["action"], "open_app")
        self.assertEqual(records[-1]["target"], "bloco de notas")

    def test_list_and_read_allowed_directory(self) -> None:
        list_res = self.controller.list_directory("docs")
        self.assertTrue(list_res.success)
        self.assertIn("nota.txt", list_res.message)

        read_res = self.controller.read_text_preview("docs/nota.txt")
        self.assertTrue(read_res.success)
        self.assertIn("Conteúdo de teste", read_res.message)

    def test_delete_requires_confirmation_before_executing(self) -> None:
        req_res = self.controller.request_delete_file("docs/nota.txt")
        self.assertTrue(req_res.success)
        self.assertTrue(req_res.requires_confirmation)
        self.assertIsNotNone(req_res.pending_confirmation)
        # Arquivo ainda existe antes da confirmação
        self.assertTrue(self.sample_file.exists())

        # Confirmação executa callback (dry_run=True não remove fisicamente, mas registra auditoria)
        assert req_res.pending_confirmation is not None
        exec_res = req_res.pending_confirmation.execute_callback()
        self.assertTrue(exec_res.success)

    def test_protected_process_cannot_be_terminated(self) -> None:
        res = self.controller.request_terminate_process("lsass.exe")
        self.assertFalse(res.success)
        self.assertFalse(res.requires_confirmation)

        non_critical = self.controller.request_terminate_process("notepad")
        self.assertTrue(non_critical.success)
        self.assertTrue(non_critical.requires_confirmation)


if __name__ == "__main__":
    unittest.main()
