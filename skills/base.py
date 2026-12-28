"""Classe base de skills e registro com descoberta automática de plugins customizados."""

from __future__ import annotations

import importlib.util
import inspect
import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from core.models import ActionResult, SkillProtocol, UserRequest


class BaseSkill(ABC):
    """Classe abstrata recomendada para todas as skills do JARVIS."""

    name: str = "unnamed_skill"
    description: str = ""
    priority: int = 50
    examples: tuple[str, ...] = ()

    @abstractmethod
    def match_score(self, request: UserRequest) -> float:
        """Retorna confiança entre 0.0 e 1.0 indicando se esta skill atende o pedido."""

    @abstractmethod
    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        """Executa a ação da skill usando os serviços disponíveis em `context`."""


class SkillRegistry:
    """Gerencia registro explícito e descoberta dinâmica de skills customizadas."""

    def __init__(self) -> None:
        self._skills: dict[str, SkillProtocol] = {}
        self._logger = logging.getLogger("jarvis.skills")

    def register(self, skill: SkillProtocol) -> None:
        self._skills[skill.name] = skill

    def list_skills(self) -> list[SkillProtocol]:
        return sorted(self._skills.values(), key=lambda s: (s.priority, s.name))

    def discover_custom_skills(self, custom_dir: Path) -> int:
        """Carrega automaticamente subclasses de BaseSkill encontradas em `skills/custom/*.py`."""
        if not custom_dir.exists() or not custom_dir.is_dir():
            return 0

        loaded = 0
        for py_file in sorted(custom_dir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            module_name = f"skills.custom.{py_file.stem}"
            try:
                spec = importlib.util.spec_from_file_location(module_name, py_file)
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                for _obj_name, obj in inspect.getmembers(module, inspect.isclass):
                    if issubclass(obj, BaseSkill) and obj is not BaseSkill:
                        instance = obj()
                        self.register(instance)
                        loaded += 1
                        self._logger.info("Skill customizada carregada: %s (%s)", instance.name, py_file.name)
            except Exception as exc:  # noqa: BLE001 — erro em plugin customizado não derruba o sistema
                self._logger.error("Falha ao carregar skill customizada '%s': %s", py_file.name, exc)
        return loaded
