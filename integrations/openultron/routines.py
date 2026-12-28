# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenUltron (https://github.com/codeWithNitish01/OpenUltron), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): integrated with JarvisOrchestrator PermissionPolicy and local-only channel guards.
"""Motor de Rotinas de Voz Personalizadas Zero-LLM derivado do OpenUltron.

Exemplo: "quando eu disser modo foco -> volume 30; abrir vscode"
Todas as etapas são executadas passando pelo orquestrador e pela PermissionPolicy do JARVIS.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.models import local_now
from core.router import normalize_text


@dataclass
class VoiceRoutine:
    """Rotina nomeada disparada por frase exata sem custo de chamada LLM."""

    trigger: str
    normalized_trigger: str
    actions: list[str]
    created_at: str = field(default_factory=lambda: local_now().isoformat(timespec="seconds"))
    run_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger": self.trigger,
            "normalized_trigger": self.normalized_trigger,
            "actions": list(self.actions),
            "created_at": self.created_at,
            "run_count": self.run_count,
        }


class VoiceRoutineStore:
    """Persistência leve JSON de rotinas de voz personalizadas com despacho determinístico."""

    def __init__(self, storage_path: Path) -> None:
        self._path = Path(storage_path)
        self._lock = threading.RLock()
        self._routines: dict[str, VoiceRoutine] = {}
        self._loaded = False

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                for item in raw:
                    if not isinstance(item, dict):
                        continue
                    trig = str(item.get("trigger", "")).strip()
                    actions = [str(a).strip() for a in (item.get("actions") or []) if str(a).strip()]
                    norm = normalize_text(trig)
                    if norm and actions:
                        self._routines[norm] = VoiceRoutine(
                            trigger=trig,
                            normalized_trigger=norm,
                            actions=actions,
                            created_at=str(item.get("created_at") or local_now().isoformat(timespec="seconds")),
                            run_count=int(item.get("run_count", 0)),
                        )
        except (OSError, json.JSONDecodeError, ValueError):
            self._routines = {}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = [r.to_dict() for r in self._routines.values()]
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self._path)

    def register(self, trigger: str, actions: list[str]) -> tuple[bool, str]:
        clean_trigger = (trigger or "").strip()
        norm = normalize_text(clean_trigger)
        clean_actions = [a.strip() for a in actions if a and a.strip()][:8]
        if len(norm) < 2:
            return False, "Informe um nome/gatilho válido para a rotina."
        if not clean_actions:
            return False, "Informe ao menos uma ação separada por ';' ou 'e'."
        with self._lock:
            self._ensure_loaded()
            self._routines[norm] = VoiceRoutine(
                trigger=clean_trigger,
                normalized_trigger=norm,
                actions=clean_actions,
            )
            self._save()
        return True, f"Rotina '{clean_trigger}' salva com {len(clean_actions)} ação(ões): {' -> '.join(clean_actions)}."

    def delete(self, trigger: str) -> tuple[bool, str]:
        norm = normalize_text(trigger)
        with self._lock:
            self._ensure_loaded()
            removed = self._routines.pop(norm, None)
            if removed is None:
                return False, f"Rotina '{trigger}' não encontrada."
            self._save()
        return True, f"Rotina '{removed.trigger}' removida."

    def list_routines(self) -> list[VoiceRoutine]:
        with self._lock:
            self._ensure_loaded()
            return list(self._routines.values())

    def match(self, normalized_input: str) -> VoiceRoutine | None:
        norm = (normalized_input or "").strip()
        if not norm:
            return None
        with self._lock:
            self._ensure_loaded()
            return self._routines.get(norm)

    def run_routine(
        self,
        trigger: str,
        executor: Callable[[str], Any],
    ) -> dict[str, Any]:
        norm = normalize_text(trigger)
        with self._lock:
            self._ensure_loaded()
            routine = self._routines.get(norm)
            if routine is None:
                return {"ok": False, "message": f"Rotina '{trigger}' não encontrada.", "results": []}
            actions = list(routine.actions)

        results: list[dict[str, Any]] = []
        for cmd in actions:
            res = executor(cmd)
            txt = getattr(res, "text", None) or getattr(res, "message", None) or str(res)
            ok = bool(getattr(res, "success", True))
            results.append({"command": cmd, "ok": ok, "output": str(txt)})

        with self._lock:
            routine.run_count += 1
            self._save()

        summary = " | ".join(f"{r['command']}: {r['output'][:80]}" for r in results)
        return {
            "ok": all(r["ok"] for r in results),
            "trigger": routine.trigger,
            "steps": len(results),
            "results": results,
            "message": f"Rotina '{routine.trigger}' executada ({len(results)} passo(s)): {summary}",
        }
