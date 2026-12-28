# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenJarvis (https://github.com/open-jarvis/OpenJarvis), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): stdlib frontmatter parser and Fortress prompt-injection scanning.
"""Catálogo leve de skills no padrão aberto agentskills.io (SKILL.md e .toml) derivado do OpenJarvis.

Implementação 100% stdlib (compatível Python 3.14, sem exigir PyYAML) com varredura automática
anti-prompt-injection via camada Fortress antes de expor qualquer skill ao agente.
"""

from __future__ import annotations

import logging
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.security import detect_prompt_injection

_FRONTMATTER_KV_RE = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$")


@dataclass(frozen=True)
class AgentSkillManifest:
    """Representação normalizada de uma skill declarativa (SKILL.md ou .toml)."""

    name: str
    description: str
    instructions: str
    source_path: str
    version: str = "1.0.0"
    tags: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    security_flagged: bool = False
    security_reason: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "tags": list(self.tags),
            "required_capabilities": list(self.required_capabilities),
            "source_path": self.source_path,
            "security_flagged": self.security_flagged,
            "security_reason": self.security_reason,
        }


def _parse_simple_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    """Extrai bloco YAML simples (--- ... ---) e corpo Markdown usando apenas stdlib."""
    text = raw.lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, text.strip()
    lines = text.splitlines()
    end_idx = -1
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx == -1:
        return {}, text.strip()

    meta: dict[str, Any] = {}
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _FRONTMATTER_KV_RE.match(stripped)
        if not m:
            continue
        key = m.group(1).strip().lower()
        val = m.group(2).strip().strip('"').strip("'")
        if val.startswith("[") and val.endswith("]"):
            inner = [x.strip().strip('"').strip("'") for x in val[1:-1].split(",") if x.strip()]
            meta[key] = inner
        else:
            meta[key] = val

    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


class OpenSkillCatalog:
    """Descobre, valida e consulta skills declarativas SKILL.md / .toml com blindagem Fortress."""

    def __init__(self, search_dirs: list[Path] | tuple[Path, ...]) -> None:
        self._search_dirs = [Path(p) for p in search_dirs]
        self._cache: dict[str, AgentSkillManifest] = {}
        self._loaded = False
        self._logger = logging.getLogger("jarvis.openjarvis.skills")

    def refresh(self) -> list[AgentSkillManifest]:
        """Varre diretórios configurados buscando SKILL.md e manifestos .toml."""
        found: dict[str, AgentSkillManifest] = {}
        for root in self._search_dirs:
            if not root.exists() or not root.is_dir():
                continue
            for md_file in sorted(root.rglob("SKILL.md")):
                manifest = self._load_markdown(md_file)
                if manifest is not None:
                    found[manifest.name.lower()] = manifest
            for toml_file in sorted(root.rglob("*.toml")):
                manifest = self._load_toml(toml_file)
                if manifest is not None:
                    found[manifest.name.lower()] = manifest
        self._cache = found
        self._loaded = True
        return list(found.values())

    def list_skills(self, include_flagged: bool = False) -> list[AgentSkillManifest]:
        if not self._loaded:
            self.refresh()
        if include_flagged:
            return list(self._cache.values())
        return [s for s in self._cache.values() if not s.security_flagged]

    def get(self, name: str) -> AgentSkillManifest | None:
        if not self._loaded:
            self.refresh()
        item = self._cache.get((name or "").strip().lower())
        if item and item.security_flagged:
            return None
        return item

    def search(self, query: str, limit: int = 5) -> list[AgentSkillManifest]:
        tokens = [t for t in re.findall(r"[a-z0-9_-]{2,}", (query or "").lower())]
        skills = self.list_skills(include_flagged=False)
        if not tokens:
            return skills[:limit]
        scored: list[tuple[int, AgentSkillManifest]] = []
        for s in skills:
            hay = f"{s.name} {s.description} {' '.join(s.tags)} {s.instructions[:400]}".lower()
            score = sum(3 if t in s.name.lower() else (2 if t in s.description.lower() else 1) for t in tokens if t in hay)
            if score > 0:
                scored.append((score, s))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [s for _, s in scored[:limit]]

    def _load_markdown(self, path: Path) -> AgentSkillManifest | None:
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            self._logger.debug("Falha lendo %s: %s", path, exc)
            return None
        meta, body = _parse_simple_frontmatter(raw)
        name = str(meta.get("name") or path.parent.name or path.stem).strip()
        desc = str(meta.get("description") or f"Skill declarativa '{name}'").strip()
        tags_raw = meta.get("tags", [])
        tags = tuple(str(t) for t in (tags_raw if isinstance(tags_raw, list) else [tags_raw]) if str(t).strip())
        caps_raw = meta.get("required_capabilities", [])
        caps = tuple(str(c) for c in (caps_raw if isinstance(caps_raw, list) else [caps_raw]) if str(c).strip())
        findings = detect_prompt_injection(f"{desc}\n{body}")
        return AgentSkillManifest(
            name=name,
            description=desc,
            instructions=body[:6000],
            source_path=str(path),
            version=str(meta.get("version") or "1.0.0"),
            tags=tags,
            required_capabilities=caps,
            security_flagged=bool(findings),
            security_reason=", ".join(findings) if findings else "",
            metadata=meta,
        )

    def _load_toml(self, path: Path) -> AgentSkillManifest | None:
        try:
            with path.open("rb") as fh:
                data = tomllib.load(fh)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            self._logger.debug("Falha lendo manifesto TOML %s: %s", path, exc)
            return None
        skill = data.get("skill")
        if not isinstance(skill, dict):
            return None
        name = str(skill.get("name") or path.stem).strip()
        desc = str(skill.get("description") or f"Skill TOML '{name}'").strip()
        steps = skill.get("steps") or []
        instructions = "\n".join(
            f"- {st.get('tool_name') or st.get('skill_name')}: {st.get('arguments_template', '{}')}"
            for st in steps
            if isinstance(st, dict)
        )
        findings = detect_prompt_injection(f"{desc}\n{instructions}")
        return AgentSkillManifest(
            name=name,
            description=desc,
            instructions=instructions[:6000],
            source_path=str(path),
            version=str(skill.get("version") or "1.0.0"),
            tags=tuple(str(t) for t in (skill.get("tags") or [])),
            required_capabilities=tuple(str(c) for c in (skill.get("required_capabilities") or [])),
            security_flagged=bool(findings),
            security_reason=", ".join(findings) if findings else "",
            metadata=dict(skill.get("metadata") or {}),
        )
