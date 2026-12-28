"""Base de conhecimento dedicada ao HD externo com detecção automática e fallback seguro."""

from knowledge_base.models import KnowledgeEntry, StorageStatus
from knowledge_base.repository import KnowledgeBaseRepository
from knowledge_base.storage import ExternalDriveManager

__all__ = [
    "ExternalDriveManager",
    "KnowledgeBaseRepository",
    "KnowledgeEntry",
    "StorageStatus",
]
