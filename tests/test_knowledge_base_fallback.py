"""Testes da Base de Conhecimento: detecção de HD externo, fallback seguro e sincronização."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.config import KnowledgeBaseConfig
from knowledge_base.repository import KnowledgeBaseRepository
from knowledge_base.storage import ExternalDriveManager


class TestKnowledgeBaseExternalAndFallback(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fallback_dir = self.root / "fallback"
        self.external_dir = self.root / "sim_external_drive" / "JARVIS_KB"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_fallback_when_external_drive_missing(self) -> None:
        # Letra de unidade inexistente (Z:/ ou caminho inexistente sem anchor válido)
        missing_drive = Path("Z:/JARVIS_KB_INEXISTENTE_TESTE")
        if Path("Z:/").exists():
            self.skipTest("Unidade Z:/ existe neste ambiente; pulando teste de letra ausente.")

        cfg = KnowledgeBaseConfig(
            external_drive_path=missing_drive,
            fallback_dir=self.fallback_dir,
        )
        repo = KnowledgeBaseRepository(ExternalDriveManager(cfg))
        status = repo.get_status(refresh=True)

        self.assertFalse(status.external_available)
        self.assertFalse(status.using_external_drive)
        self.assertEqual(status.active_root, self.fallback_dir)

        entry, save_status = repo.save_entry(
            topic="Arquitetura",
            title="Clean Architecture",
            summary="Separação de camadas com inversão de dependência.",
            content="Detalhes completos de estudo.",
            source="Teste",
            tags=("python", "arquitetura"),
        )
        self.assertFalse(save_status.using_external_drive)
        self.assertTrue(Path(entry.markdown_path).exists())

        found = repo.search("Clean Architecture")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].topic, "Arquitetura")

    def test_external_drive_active_and_sync_from_fallback(self) -> None:
        # 1) Primeiro grava um registro no fallback local (simulando HD desconectado)
        cfg_offline = KnowledgeBaseConfig(
            external_drive_path=None,
            fallback_dir=self.fallback_dir,
        )
        repo_offline = KnowledgeBaseRepository(ExternalDriveManager(cfg_offline))
        repo_offline.save_entry(
            topic="Python",
            title="Dataclasses",
            summary="Modelos limpos e tipados em Python.",
            content="Uso de @dataclass(frozen=True).",
            source="Local",
        )

        # 2) Agora "conecta" o HD externo simulado e sincroniza o fallback para ele
        cfg_online = KnowledgeBaseConfig(
            external_drive_path=self.external_dir,
            fallback_dir=self.fallback_dir,
        )
        repo_online = KnowledgeBaseRepository(ExternalDriveManager(cfg_online))
        status = repo_online.get_status(refresh=True)
        self.assertTrue(status.external_available)
        self.assertTrue(status.using_external_drive)

        sync_res = repo_online.sync_fallback_to_external()
        self.assertTrue(sync_res["success"])
        self.assertEqual(sync_res["synced"], 1)

        found = repo_online.search("Dataclasses")
        self.assertEqual(len(found), 1)
        self.assertTrue(Path(found[0].markdown_path).exists())


if __name__ == "__main__":
    unittest.main()
