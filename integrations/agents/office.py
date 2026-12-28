"""Escritório de Agentes em Miniatura (Grafo Radial) + Contrato de Entrega com Abertura Automática."""

from __future__ import annotations

import logging
import mimetypes
import os
import platform
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.events import Event, EventBus
from core.models import local_now

STATE_LABELS_PT: dict[str, str] = {
    "idle": "Disponível",
    "queued": "Na fila",
    "delegated": "Delegado",
    "running": "Executando",
    "review": "Revisão",
    "delivered": "Entregue",
    "failed": "Falhou",
}

HQ_FLOORS_META: tuple[dict[str, Any], ...] = (
    {"floor": 1, "code": "1F", "name": "Comando, Triagem & Rotina", "agents": ["jarvis_maestro", "triagem", "agenda_rotina", "sentinela", "openultron_pilot"]},
    {"floor": 2, "code": "2F", "name": "Engenharia, RPA & Poliglota", "agents": ["engenheiro_python", "arquiteto_poliglota", "qa_revisor", "devops_docker", "openjarvis_core", "engenheiro", "organizador"]},
    {"floor": 3, "code": "3F", "name": "Negócios, Afiliados & Conteúdo", "agents": ["radar_shopee", "radar_ml", "copy_video", "estrategista_receita", "afiliados", "operacoes"]},
    {"floor": 4, "code": "4F", "name": "Cibersegurança (Lab WSL)", "agents": ["blue_team", "red_team_edu", "auditor_codigo"]},
    {"floor": 5, "code": "5F", "name": "Expansão Global (Dallas/TX), Carreira & Estudos", "agents": ["scout_dallas", "tutor_ads", "coach_ingles"]},
    {"floor": 6, "code": "6F", "name": "Biblioteca, Teologia, Música & Segundo Cérebro", "agents": ["pesquisador_web", "teologo_biblico", "produtor_musical", "curador_memoria", "pesquisador"]},
)

_AGENT_VISUAL_META: dict[str, dict[str, str]] = {
    # 1F — Comando, Triagem & Rotina
    "jarvis_maestro":      {"role": "Orquestrador Central",     "icon": "crown",     "accent": "#00f0ff", "floor": "1"},
    "triagem":             {"role": "WhatsApp/E-mail/Telegram", "icon": "mail",      "accent": "#fb7185", "floor": "1"},
    "agenda_rotina":       {"role": "Calendário & Lembretes",   "icon": "calendar",  "accent": "#38bdf8", "floor": "1"},
    "sentinela":           {"role": "Saúde PC & Olho de Deus",  "icon": "eye",       "accent": "#2dd4bf", "floor": "1"},
    # 2F — Engenharia, RPA & Poliglota
    "engenheiro_python":   {"role": "Python / RPA / CleanArch", "icon": "code",      "accent": "#22d3ee", "floor": "2"},
    "arquiteto_poliglota": {"role": "TS/Go/Rust/C++/SQL",       "icon": "cpu",       "accent": "#818cf8", "floor": "2"},
    "qa_revisor":          {"role": "Testes / uTest / QA",      "icon": "shield",    "accent": "#34d399", "floor": "2"},
    "devops_docker":       {"role": "WSL / Docker / Deploy",    "icon": "container", "accent": "#60a5fa", "floor": "2"},
    "engenheiro":          {"role": "Poliglota 11 Langs",       "icon": "code",      "accent": "#0ea5e9", "floor": "2"},
    "organizador":         {"role": "Manutenção & RPA",         "icon": "folder",    "accent": "#3b82f6", "floor": "2"},
    # 3F — Negócios, Afiliados & Conteúdo
    "radar_shopee":        {"role": "Achadinhos & Shopee",      "icon": "bag",       "accent": "#fb923c", "floor": "3"},
    "radar_ml":            {"role": "Mercado Livre & Preços",   "icon": "radar",     "accent": "#facc15", "floor": "3"},
    "copy_video":          {"role": "Reels / TikTok / Vídeos",  "icon": "video",     "accent": "#f472b6", "floor": "3"},
    "estrategista_receita":{"role": "Métricas / EPC / ROI",     "icon": "briefcase", "accent": "#a78bfa", "floor": "3"},
    "afiliados":           {"role": "Afiliados & Radar",        "icon": "radar",     "accent": "#f59e0b", "floor": "3"},
    "operacoes":           {"role": "Operações & Projetos",     "icon": "briefcase", "accent": "#8b5cf6", "floor": "3"},
    # 4F — Cibersegurança (Lab WSL)
    "blue_team":           {"role": "Blue Team (Defesa WSL)",   "icon": "shield",    "accent": "#10b981", "floor": "4"},
    "red_team_edu":        {"role": "Red Team (OWASP 127.0.0.1)","icon": "bug",      "accent": "#f43f5e", "floor": "4"},
    "red_team":            {"role": "Red Team (OWASP Lab)",     "icon": "bug",       "accent": "#f43f5e", "floor": "4"},
    "auditor_codigo":      {"role": "SAST / Análise Estática",  "icon": "scan",      "accent": "#14b8a6", "floor": "4"},
    # 5F — Expansão Global (Dallas/TX), Carreira & Estudos
    "scout_dallas":        {"role": "Vagas TI & Imigração TX",  "icon": "globe",     "accent": "#38bdf8", "floor": "5"},
    "tutor_ads":           {"role": "ADS UNINTER & Computação", "icon": "book",      "accent": "#a855f7", "floor": "5"},
    "coach_ingles":        {"role": "Inglês Técnico & Entrev.", "icon": "message",   "accent": "#f59e0b", "floor": "5"},
    # 6F — Biblioteca, Teologia, Música & Segundo Cérebro
    "pesquisador_web":     {"role": "Pesquisa Profunda Web",    "icon": "search",    "accent": "#38bdf8", "floor": "6"},
    "teologo_biblico":     {"role": "66 Livros & Traduções",    "icon": "bible",     "accent": "#fbbf24", "floor": "6"},
    "produtor_musical":    {"role": "Guitarra, Timbres & EQ",   "icon": "music",     "accent": "#ec4899", "floor": "6"},
    "curador_memoria":     {"role": "Obsidian & D:\\JARVIS_KB", "icon": "brain",     "accent": "#a855f7", "floor": "6"},
    "pesquisador":         {"role": "Pesquisa & Teologia",      "icon": "search",    "accent": "#0284c7", "floor": "6"},
    # Fusão v10.1 — Motores Plugáveis
    "openjarvis_core":     {"role": "OpenJarvis Core (Local)",  "icon": "cpu",       "accent": "#06b6d4", "floor": "2"},
    "openultron_pilot":    {"role": "OpenUltron Pilot & PII",   "icon": "shield",    "accent": "#ef4444", "floor": "1"},
}

_TEXT_EXTENSIONS = {
    ".md",
    ".markdown",
    ".txt",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".json",
    ".yaml",
    ".yml",
    ".csv",
    ".html",
    ".css",
    ".ps1",
    ".sh",
    ".rs",
    ".go",
    ".sql",
    ".log",
}


@dataclass
class AgentDeskStatus:
    """Estado ao vivo de uma estação/mesa de agente no Escritório em Miniatura."""

    agent_name: str
    role: str
    specialty: str
    state: str = "idle"  # idle | queued | delegated | running | review | delivered | failed
    progress: int = 0  # 0..100
    current_goal: str = ""
    detail: str = "Em prontidão."
    run_id: str = ""
    accent: str = "#38bdf8"
    icon: str = "bot"
    floor: int = 1
    deliveries_count: int = 0
    last_artifact_id: str = ""
    last_artifact_path: str = ""
    updated_at: str = field(default_factory=lambda: local_now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_name": self.agent_name,
            "role": self.role,
            "specialty": self.specialty,
            "state": self.state,
            "state_label": STATE_LABELS_PT.get(self.state, self.state),
            "progress": self.progress,
            "current_goal": self.current_goal,
            "detail": self.detail,
            "run_id": self.run_id,
            "accent": self.accent,
            "icon": self.icon,
            "floor": self.floor,
            "deliveries_count": self.deliveries_count,
            "last_artifact_id": self.last_artifact_id,
            "last_artifact_path": self.last_artifact_path,
            "updated_at": self.updated_at,
        }


@dataclass
class ArtifactDeliveryRecord:
    """Contrato auditável de entrega de documento/plano/código por um agente."""

    delivery_id: str
    agent_name: str
    title: str
    file_path: str
    exists: bool
    size_bytes: int
    mime_hint: str
    preview: str
    auto_open_attempted: bool
    opened: bool
    open_mode: str  # os_default | hud_preview | dry_run | failed | skipped
    fallback_reason: str = ""
    delivered_at: str = field(default_factory=lambda: local_now().isoformat(timespec="seconds"))

    def to_dict(self, include_preview: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "delivery_id": self.delivery_id,
            "agent_name": self.agent_name,
            "title": self.title,
            "file_path": self.file_path,
            "file_name": Path(self.file_path).name if self.file_path else "",
            "exists": self.exists,
            "size_bytes": self.size_bytes,
            "mime_hint": self.mime_hint,
            "auto_open_attempted": self.auto_open_attempted,
            "opened": self.opened,
            "open_mode": self.open_mode,
            "fallback_reason": self.fallback_reason,
            "delivered_at": self.delivered_at,
        }
        if include_preview:
            data["preview"] = self.preview
        return data


class AgentOfficeHub:
    """Mantém o estado em tempo real do Escritório de Agentes e executa o Contrato de Entrega."""

    def __init__(
        self,
        event_bus: EventBus | None = None,
        audit_logger: Any = None,
        pc_controller: Any = None,
        auto_open_default: bool = True,
        dry_run: bool = False,
    ) -> None:
        self._bus = event_bus
        self._audit = audit_logger
        self._pc_controller = pc_controller
        self._auto_open_default = bool(auto_open_default)
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.agents.office")
        self._lock = threading.RLock()
        self._desks: dict[str, AgentDeskStatus] = {}
        self._deliveries: dict[str, ArtifactDeliveryRecord] = {}
        self._delivery_order: deque[str] = deque(maxlen=60)
        self._events: deque[dict[str, Any]] = deque(maxlen=80)
        self._total_deliveries = 0
        # v8.1 — Rastreamento de fluxo (latência por etapa e duração total da execução)
        self._stage_started: dict[str, float] = {}
        self._run_started: dict[str, float] = {}
        self._last_run_ms: dict[str, int] = {}
        self._flow_links: deque[dict[str, Any]] = deque(maxlen=24)

    def _mark_stage_unlocked(self, key: str, prev_state: str, new_state: str) -> None:
        """Registra início de etapa, início de execução e conexões (agente→Maestro, agente→QA)."""
        if prev_state == new_state and key in self._stage_started:
            return
        now = time.monotonic()
        self._stage_started[key] = now
        active = {"queued", "delegated", "running", "review"}
        if new_state in active and prev_state not in active:
            self._run_started[key] = now
        if new_state in {"delivered", "failed"} and key in self._run_started:
            self._last_run_ms[key] = int((now - self._run_started.pop(key)) * 1000)
        target = ""
        if new_state in {"queued", "delegated"}:
            target = "jarvis"
        elif new_state == "review" and key != "qa_revisor":
            target = "qa_revisor"
        if target:
            self._flow_links.appendleft(
                {
                    "from": key,
                    "to": target,
                    "state": new_state,
                    "timestamp": local_now().isoformat(timespec="seconds"),
                }
            )

    def register_agent_desk(
        self,
        agent_name: str,
        specialty: str = "",
        role: str = "",
        floor: int | None = None,
    ) -> AgentDeskStatus:
        key = agent_name.strip().lower()
        meta = _AGENT_VISUAL_META.get(key, {})
        resolved_floor = int(floor) if floor is not None else int(meta.get("floor", "1"))
        with self._lock:
            existing = self._desks.get(key)
            if existing is not None:
                if specialty:
                    existing.specialty = specialty
                if role:
                    existing.role = role
                if floor is not None:
                    existing.floor = resolved_floor
                return existing
            desk = AgentDeskStatus(
                agent_name=key,
                role=role or meta.get("role") or key.replace("_", " ").title(),
                specialty=specialty or meta.get("role") or "Especialista",
                accent=meta.get("accent", "#38bdf8"),
                icon=meta.get("icon", "bot"),
                floor=max(1, min(6, resolved_floor)),
            )
            self._desks[key] = desk
            return desk

    def sync_from_factory(self, factory: Any) -> None:
        """Sincroniza todas as mesas do escritório com os blueprints cadastrados na AgentFactory."""
        if factory is None or not hasattr(factory, "list_detailed"):
            return
        for bp in factory.list_detailed():
            self.register_agent_desk(
                agent_name=str(bp.get("name", "")),
                specialty=str(bp.get("specialty", "")),
                floor=int(bp.get("floor", 1)) if bp.get("floor") is not None else None,
            )

    def _record_event(
        self,
        agent_name: str,
        state: str,
        message: str,
        delivery_id: str = "",
    ) -> dict[str, Any]:
        evt = {
            "id": uuid.uuid4().hex[:8],
            "timestamp": local_now().isoformat(timespec="seconds"),
            "agent_name": agent_name,
            "state": state,
            "state_label": STATE_LABELS_PT.get(state, state),
            "message": message[:240],
            "delivery_id": delivery_id,
        }
        self._events.appendleft(evt)
        return evt

    def update_desk(
        self,
        agent_name: str,
        state: str,
        progress: int,
        goal: str = "",
        detail: str = "",
        run_id: str = "",
    ) -> dict[str, Any]:
        key = agent_name.strip().lower()
        clamped_progress = max(0, min(100, int(progress)))
        clean_state = state if state in STATE_LABELS_PT else "running"
        with self._lock:
            desk = self._desks.get(key) or self.register_agent_desk(key)
            self._mark_stage_unlocked(key, desk.state, clean_state)
            desk.state = clean_state
            desk.progress = clamped_progress
            if goal:
                desk.current_goal = goal[:180]
            desk.detail = (detail or STATE_LABELS_PT.get(clean_state, clean_state))[:220]
            if run_id:
                desk.run_id = run_id
            desk.updated_at = local_now().isoformat(timespec="seconds")
            evt = self._record_event(
                agent_name=key,
                state=clean_state,
                message=f"[{desk.role}] {STATE_LABELS_PT.get(clean_state, clean_state)}: {desk.detail}",
            )
            payload = {
                "desk": desk.to_dict(),
                "event": evt,
                "total_deliveries": self._total_deliveries,
                "active_count": self._active_count_unlocked(),
            }
        if self._bus is not None:
            self._bus.publish(Event(name="agent.office.update", payload=payload, source="agent_office"))
        return payload

    def deliver_artifact(
        self,
        agent_name: str,
        title: str,
        file_path: str | Path,
        auto_open: bool | None = None,
        pc_controller: Any = None,
        user_id: str = "local_user",
        channel: str = "agent_office",
    ) -> ArtifactDeliveryRecord:
        """Executa o Contrato de Entrega: valida existência, gera prévia, abre no app padrão ou reporta fallback explícito."""
        key = agent_name.strip().lower()
        should_open = self._auto_open_default if auto_open is None else bool(auto_open)
        delivery_id = uuid.uuid4().hex[:10]
        raw_path = str(file_path).strip()
        resolved = Path(raw_path).expanduser()
        try:
            resolved = resolved.resolve()
        except OSError:
            pass

        exists = resolved.exists() and resolved.is_file()
        size_bytes = 0
        preview = ""
        mime_hint = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"

        if exists:
            try:
                size_bytes = int(resolved.stat().st_size)
            except OSError:
                size_bytes = 0
            if resolved.suffix.lower() in _TEXT_EXTENSIONS:
                try:
                    preview = resolved.read_text(encoding="utf-8", errors="replace")[:4500]
                    if mime_hint == "application/octet-stream":
                        mime_hint = "text/markdown" if resolved.suffix.lower() == ".md" else "text/plain"
                except OSError as exc:
                    preview = f"(Não foi possível ler prévia textual: {exc})"

        auto_open_attempted = False
        opened = False
        open_mode = "skipped"
        fallback_reason = ""

        if not exists:
            open_mode = "failed"
            fallback_reason = f"Arquivo declarado não foi encontrado no disco: {resolved}"
        elif should_open:
            auto_open_attempted = True
            opened, open_mode, fallback_reason = self._attempt_open_path(
                resolved,
                has_preview=bool(preview),
                pc_controller=pc_controller or self._pc_controller,
                user_id=user_id,
                channel=channel,
            )
        else:
            open_mode = "hud_preview" if preview else "skipped"

        record = ArtifactDeliveryRecord(
            delivery_id=delivery_id,
            agent_name=key,
            title=title.strip() or resolved.name,
            file_path=str(resolved),
            exists=exists,
            size_bytes=size_bytes,
            mime_hint=mime_hint,
            preview=preview,
            auto_open_attempted=auto_open_attempted,
            opened=opened,
            open_mode=open_mode,
            fallback_reason=fallback_reason,
        )

        with self._lock:
            desk = self._desks.get(key) or self.register_agent_desk(key)
            self._deliveries[delivery_id] = record
            self._delivery_order.append(delivery_id)
            if exists:
                self._total_deliveries += 1
                desk.deliveries_count += 1
                self._mark_stage_unlocked(key, desk.state, "delivered")
                desk.state = "delivered"
                desk.progress = 100
                desk.last_artifact_id = delivery_id
                desk.last_artifact_path = str(resolved)
                open_note = (
                    "aberto automaticamente"
                    if opened
                    else (f"fallback ({fallback_reason[:80]})" if fallback_reason else "pronto no painel")
                )
                desk.detail = f"Entregue: {resolved.name} ({open_note})"
            else:
                self._mark_stage_unlocked(key, desk.state, "failed")
                desk.state = "failed"
                desk.detail = fallback_reason[:200]
            desk.updated_at = local_now().isoformat(timespec="seconds")
            evt = self._record_event(
                agent_name=key,
                state=desk.state,
                message=f"[{desk.role}] Entrega '{record.title}' ({resolved.name}) — {open_mode}",
                delivery_id=delivery_id,
            )
            snapshot_payload = {
                "delivery": record.to_dict(include_preview=True),
                "desk": desk.to_dict(),
                "event": evt,
                "total_deliveries": self._total_deliveries,
            }

        if self._audit is not None:
            self._audit.record(
                action="agent_artifact_deliver",
                target=str(resolved),
                status="opened" if opened else open_mode,
                details=f"agent={key} title={record.title[:80]} fallback={fallback_reason[:120]}",
                user_id=user_id,
                channel=channel,
            )

        if self._bus is not None:
            self._bus.publish(Event(name="agent.artifact.delivered", payload=snapshot_payload, source="agent_office"))
            self._bus.publish(
                Event(
                    name="agent.office.update",
                    payload={
                        "desk": snapshot_payload["desk"],
                        "event": evt,
                        "total_deliveries": self._total_deliveries,
                        "active_count": self.active_count(),
                    },
                    source="agent_office",
                )
            )
        return record

    def _attempt_open_path(
        self,
        resolved: Path,
        has_preview: bool,
        pc_controller: Any,
        user_id: str,
        channel: str,
    ) -> tuple[bool, str, str]:
        """Tenta abrir o arquivo no app padrão com total honestidade (nunca finge sucesso)."""
        if self._dry_run:
            return (
                False,
                "dry_run",
                "Modo dry-run ativo: arquivo validado no disco e exibido no painel sem abrir app externo.",
            )

        if pc_controller is not None and hasattr(pc_controller, "open_path"):
            res = pc_controller.open_path(str(resolved), user_id=user_id, channel=channel)
            if res.success:
                if isinstance(res.data, dict) and res.data.get("dry_run"):
                    return (
                        False,
                        "dry_run",
                        "Controlador do PC em modo dry-run: prévia disponível no HUD sem janela externa.",
                    )
                return True, "os_default", ""
            # Fallback honesto se política de pastas bloqueou ou o SO recusou abrir
            mode = "hud_preview" if has_preview else "failed"
            return False, mode, res.message or "Política local impediu abertura automática no aplicativo padrão."

        if platform.system().lower() == "windows" and hasattr(os, "startfile"):
            try:
                os.startfile(str(resolved))  # type: ignore[attr-defined]
                return True, "os_default", ""
            except OSError as exc:
                mode = "hud_preview" if has_preview else "failed"
                return False, mode, f"Falha do Windows ao abrir '{resolved.name}': {exc}"

        mode = "hud_preview" if has_preview else "failed"
        return False, mode, "Abertura nativa indisponível neste ambiente; exibido no painel do HUD."

    def open_delivery(
        self,
        delivery_id: str,
        user_id: str = "hud_user",
        channel: str = "hud",
    ) -> tuple[bool, str, dict[str, Any] | None]:
        with self._lock:
            rec = self._deliveries.get(delivery_id.strip())
        if rec is None:
            return False, f"Entrega '{delivery_id}' não encontrada.", None
        resolved = Path(rec.file_path)
        if not resolved.exists() or not resolved.is_file():
            return False, f"Arquivo não encontrado no disco: {resolved}", rec.to_dict(include_preview=True)

        opened, mode, reason = self._attempt_open_path(
            resolved=resolved,
            has_preview=bool(rec.preview),
            pc_controller=self._pc_controller,
            user_id=user_id,
            channel=channel,
        )
        with self._lock:
            rec.auto_open_attempted = True
            rec.opened = opened
            rec.open_mode = mode
            rec.fallback_reason = reason
            payload = rec.to_dict(include_preview=True)
        msg = (
            f"Arquivo aberto no aplicativo padrão: {resolved}"
            if opened
            else f"Não foi possível abrir no app padrão ({reason}). Prévia mantida no painel."
        )
        return opened, msg, payload

    def get_delivery(self, delivery_id: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._deliveries.get(delivery_id.strip())
            return rec.to_dict(include_preview=True) if rec is not None else None

    def list_deliveries(self, limit: int = 15, include_preview: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(self._delivery_order)[-max(1, limit) :]
            return [
                self._deliveries[did].to_dict(include_preview=include_preview)
                for did in reversed(ids)
                if did in self._deliveries
            ]

    def _active_count_unlocked(self) -> int:
        return sum(1 for d in self._desks.values() if d.state in {"queued", "delegated", "running", "review"})

    def active_count(self) -> int:
        with self._lock:
            return self._active_count_unlocked()

    def snapshot(self) -> dict[str, Any]:
        """Retorna fotografia completa do Escritório para HUD nativo e web."""
        with self._lock:
            desks = [d.to_dict() for d in sorted(self._desks.values(), key=lambda x: (x.floor, x.agent_name))]
            return {
                "desks": desks,
                "floors": list(HQ_FLOORS_META),
                "active_count": self._active_count_unlocked(),
                "total_deliveries": self._total_deliveries,
                "deliveries": self.list_deliveries(limit=12, include_preview=False),
                "recent_events": list(self._events)[:20],
            }

    def flow_board(self) -> dict[str, Any]:
        """Quadro de Fluxos (HQ Fullscreen): colunas por etapa, conexões ativas, latências e última entrega."""
        order = ["queued", "delegated", "running", "review", "delivered"]
        now = time.monotonic()
        with self._lock:
            columns: dict[str, list[dict[str, Any]]] = {s: [] for s in order}
            failed: list[dict[str, Any]] = []
            for desk in sorted(self._desks.values(), key=lambda d: d.agent_name):
                if desk.state not in columns and desk.state != "failed":
                    continue
                started = self._stage_started.get(desk.agent_name)
                card = {
                    "agent_name": desk.agent_name,
                    "role": desk.role,
                    "state": desk.state,
                    "state_label": STATE_LABELS_PT.get(desk.state, desk.state),
                    "progress": desk.progress,
                    "detail": desk.detail,
                    "accent": desk.accent,
                    "stage_elapsed_ms": int((now - started) * 1000) if started else 0,
                    "last_run_ms": self._last_run_ms.get(desk.agent_name, 0),
                    "last_artifact_id": desk.last_artifact_id,
                }
                if desk.state == "failed":
                    failed.append(card)
                else:
                    columns[desk.state].append(card)
            active_names = {c["agent_name"] for s in ("queued", "delegated", "running", "review") for c in columns[s]}
            links = [lk for lk in self._flow_links if lk["from"] in active_names][:10]
            last_delivery = None
            if self._delivery_order:
                rec = self._deliveries.get(self._delivery_order[-1])
                if rec is not None:
                    last_delivery = rec.to_dict(include_preview=False)
            run_times = [v for v in self._last_run_ms.values() if v > 0]
            return {
                "stages": [{"key": s, "label": STATE_LABELS_PT[s], "agents": columns[s]} for s in order],
                "failed": failed,
                "links": links,
                "active_count": self._active_count_unlocked(),
                "total_deliveries": self._total_deliveries,
                "avg_run_ms": int(sum(run_times) / len(run_times)) if run_times else 0,
                "last_delivery": last_delivery,
            }
