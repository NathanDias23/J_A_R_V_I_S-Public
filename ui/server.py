"""Servidor web local (stdlib) do Neural HUD e painel 'Olho de Deus' com SSE e proteção CSRF."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import queue
import threading
import time
import webbrowser
from collections import deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from core.connections_manager import ConnectionsManager
from core.daemon import (
    install_windows_boot_autostart,
    is_boot_autostart_installed,
    launch_native_hud_window,
    uninstall_windows_boot_autostart,
)
from core.events import Event
from core.models import AssistantState, ChannelType
from core.security import HUD_SECURITY_HEADERS, HUDRequestSecurityGuard
from core.version import APP_VERSION, VERSION_TAG
from skills.builtin.greeting_skill import build_proactive_briefing

_FACE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")
_SHUTDOWN_SENTINEL = "__JARVIS_SSE_CLOSE__"


class _SSEBroker:
    """Distribui eventos do EventBus para todos os navegadores conectados ao HUD via SSE."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: list[queue.Queue[str]] = []

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=512)
        with self._lock:
            self._clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            if q in self._clients:
                self._clients.remove(q)

    def broadcast(self, event_name: str, payload: dict[str, Any]) -> None:
        frame = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        with self._lock:
            dead: list[queue.Queue[str]] = []
            for client_q in self._clients:
                try:
                    client_q.put_nowait(frame)
                except queue.Full:
                    # Backpressure seguro: descarta evento mais antigo sem zumbificar conexão SSE ativa
                    try:
                        client_q.get_nowait()
                        client_q.put_nowait(frame)
                    except (queue.Empty, queue.Full):
                        dead.append(client_q)
            for dq in dead:
                try:
                    dq.put_nowait(_SHUTDOWN_SENTINEL)
                except queue.Full:
                    pass
                self._clients.remove(dq)

    def has_clients(self) -> bool:
        with self._lock:
            return len(self._clients) > 0

    def close_all(self) -> None:
        with self._lock:
            for client_q in self._clients:
                try:
                    client_q.put_nowait(_SHUTDOWN_SENTINEL)
                except queue.Full:
                    pass
            self._clients.clear()


class JarvisHUDServer:
    """Expõe o HUD futurista, Olho de Deus e API REST/SSE local desacoplados do orquestrador."""

    def __init__(self, orchestrator: Any, host: str | None = None, port: int | None = None) -> None:
        self._orchestrator = orchestrator
        self._config = orchestrator.config
        raw_host = (host or self._config.ui.host or "127.0.0.1").strip()
        # Blindagem: bloqueia exposição acidental na rede local (0.0.0.0) salvo opt-in explícito no ambiente
        if raw_host in {"0.0.0.0", "::", "*"} and os.environ.get("JARVIS_ALLOW_LAN_BIND", "").lower() not in {"1", "true", "yes"}:
            raw_host = "127.0.0.1"
        self._host = raw_host
        self._port = int(self._config.ui.port if port is None else port)
        self._security = HUDRequestSecurityGuard(bind_host=self._host)
        self._ui_dir = Path(__file__).resolve().parent
        self._static_dir = self._ui_dir / "static"
        self._assets_dir = self._ui_dir / "assets"
        self._assets_dir.mkdir(parents=True, exist_ok=True)
        self._broker = _SSEBroker()
        self._server: ThreadingHTTPServer | None = None
        self._logger = logging.getLogger("jarvis.ui.hud")
        self._telemetry_history: deque[dict[str, float]] = deque(maxlen=20)
        self._state_lock = threading.RLock()
        self._slow_cache_ts: float = 0.0
        self._slow_cache: dict[str, Any] = {}
        self.connections_manager = ConnectionsManager(orchestrator)

        # Conecta o coordenador hands-free ao estado de clientes SSE ativos (evita TTS duplicado)
        hf = getattr(self._orchestrator, "hands_free", None)
        if hf is not None and hasattr(hf, "set_hud_clients_probe"):
            hf.set_hud_clients_probe(self._broker.has_clients)

        # Inscreve o HUD nos eventos de estado, resposta, streaming LLM, navegação visual, duas palmas, voz e tarefas
        self._subscribed_events = (
            "state.changed",
            "response.ack",
            "response.generated",
            "response.async_completed",
            "llm.token",
            "llm.sentence",
            "ui.action",
            "clap.first",
            "clap.double_detected",
            "audio.level",
            "voice.transcript",
            "voice.notice",
            "hands_free.response",
            "task.started",
            "task.completed",
            "task.failed",
            "agent.office.update",
            "agent.artifact.delivered",
            "agent.pipeline.update",
            "reminder.due",
            "scheduler.job_ran",
            "evolution.status",
            "gesture.telemetry",
            "multi_ai.started",
            "multi_ai.provider_done",
            "multi_ai.completed",
        )
        for ev_name in self._subscribed_events:
            self._orchestrator.event_bus.subscribe(ev_name, self._on_core_event)

    @property
    def url(self) -> str:
        return f"http://{self._host}:{self._port}"

    @property
    def session_token(self) -> str:
        return self._security.session_token

    def _on_core_event(self, event: Event) -> None:
        self._broker.broadcast(event.name, event.payload)

    def resolve_custom_face_path(self) -> Path | None:
        """Resolve imagem customizada do rosto configurada no .env/config.json ou em ui/assets/."""
        raw = self._config.ui.custom_face_path
        if raw:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = (self._config.base_dir / candidate).resolve()
            if candidate.exists() and candidate.is_file():
                return candidate

        for ext in _FACE_EXTENSIONS:
            candidate = self._assets_dir / f"custom_face{ext}"
            if candidate.exists() and candidate.is_file():
                return candidate
        return None

    def _connectors_summary(self) -> dict[str, str]:
        kb_status = self._orchestrator.knowledge_base.get_status(refresh=False)
        google = self._orchestrator.sensors.get("google")
        llm_rep = self._orchestrator.llm.status_report() if self._orchestrator.llm is not None else {}
        local_llm = llm_rep.get("local_ollama") or {}
        email_conn = getattr(self._orchestrator, "email_connector", None)
        wa_conn = getattr(self._orchestrator, "whatsapp_connector", None)
        maestri = getattr(self._orchestrator, "maestri", None)
        openjarvis = getattr(self._orchestrator, "openjarvis", None)
        openultron = getattr(self._orchestrator, "openultron", None)
        return {
            "LLM Nuvem": llm_rep.get("provider", "offline") if llm_rep.get("healthy_keys", 0) > 0 else "standby",
            "Ollama Local": f"ONLINE ({local_llm.get('model')})" if local_llm.get("reachable") else "offline",
            "OpenJarvis Core": f"ativo ({openjarvis.active_preset})" if (openjarvis and openjarvis.enabled) else "standby",
            "OpenUltron Engine": "ativo (PII+Pilot)" if (openultron and openultron.enabled) else "standby",
            "HD Externo": "conectado" if kb_status.using_external_drive else "fallback local",
            "Maestri": "canvas" if (maestri and maestri.is_canvas_connected()) else ("instalado" if (maestri and maestri.resolve_app_path()) else "standby"),
            "E-mail IMAP/SMTP": "conectado" if (email_conn and email_conn.is_imap_configured()) else "standby (.env)",
            "WhatsApp": "API ativa" if (wa_conn and wa_conn.is_api_configured()) else "Web fallback",
            "Spotify": "API" if (self._orchestrator.spotify and self._orchestrator.spotify.is_api_configured()) else "mídia local",
            "Google Workspace": "conectado" if (google and google.is_configured()) else "standby (.env)",
            "Telegram": "configurado" if self._config.integrations.telegram_bot_token else "standby (.env)",
            "Voz": f"{self._orchestrator.voice.tts_engine_name}/{self._orchestrator.voice.stt_engine_name}",
        }

    def _get_cached_slow_status(self, force: bool = False) -> dict[str, Any]:
        """Cacheia metadados de disco/rede/runtimes por 20s para manter /api/status em <2ms e CPU ~0%."""
        now = time.monotonic()
        with self._state_lock:
            if not force and self._slow_cache and (now - self._slow_cache_ts) < 20.0:
                return self._slow_cache

        kb_status = self._orchestrator.knowledge_base.get_status(refresh=True)
        kb_topics = self._orchestrator.knowledge_base.list_topics()
        mem_stats = self._orchestrator.memory.get_stats()
        llm_status = (
            self._orchestrator.llm.status_report()
            if self._orchestrator.llm is not None
            else {
                "configured": False,
                "provider": "none",
                "model": "-",
                "healthy_keys": 0,
                "total_keys": 0,
                "local_first_mode": "off",
                "local_ollama": {"reachable": False, "model": "-", "calls": 0, "cloud_quota_saved": 0},
            }
        )
        google = self._orchestrator.sensors.get("google")
        maestri = getattr(self._orchestrator, "maestri", None)
        poly = getattr(self._orchestrator, "polyglot", None)
        email_conn = getattr(self._orchestrator, "email_connector", None)
        wa_conn = getattr(self._orchestrator, "whatsapp_connector", None)
        biz = getattr(self._orchestrator, "business", None)
        reminders = (
            self._orchestrator.memory.list_reminders(status="pending", limit=12)
            if hasattr(self._orchestrator.memory, "list_reminders")
            else []
        )

        with self._state_lock:
            self._slow_cache = {
                "kb_status": kb_status,
                "kb_topics": kb_topics,
                "mem_stats": mem_stats,
                "llm_status": llm_status,
                "maestri": maestri.status_dict() if maestri is not None else {"app_installed": False, "cli_available": False, "canvas_connected": False, "exported_roles": 0},
                "polyglot": {
                    "runtimes": poly.detect_runtimes() if poly is not None else {},
                    "modules": poly.list_modules() if poly is not None else [],
                },
                "business": biz.summary() if biz is not None else {},
                "reminders": reminders,
                "boot_autostart": is_boot_autostart_installed(),
                "integrations": {
                    "spotify": self._orchestrator.spotify.is_api_configured()
                    if self._orchestrator.spotify
                    else False,
                    "google": google.is_configured() if google else False,
                    "telegram": bool(self._config.integrations.telegram_bot_token),
                    "email_imap": bool(email_conn and email_conn.is_imap_configured()),
                    "email_smtp": bool(email_conn and email_conn.is_smtp_configured()),
                    "whatsapp_api": bool(wa_conn and wa_conn.is_api_configured()),
                    "maestri": bool(maestri and (maestri.resolve_app_path() or maestri.resolve_cli_path())),
                },
            }
            self._slow_cache_ts = now
            return self._slow_cache

    def build_status_payload(self, force_refresh: bool = False) -> dict[str, Any]:
        """Monta snapshot leve (<2ms) de telemetria para os painéis do HUD sem travar CPU/disco."""
        snap = self._orchestrator.sensors["system"].collect()
        slow = self._get_cached_slow_status(force=force_refresh)
        kb_status = slow["kb_status"]
        kb_topics = slow["kb_topics"]
        mem_stats = slow["mem_stats"]
        llm_status = slow["llm_status"]
        voice_status = self._orchestrator.voice.status_dict()
        face_path = self.resolve_custom_face_path()
        try:
            face_mtime = int(face_path.stat().st_mtime) if face_path else 0
        except OSError:
            face_mtime = 0

        with self._state_lock:
            self._telemetry_history.append(
                {
                    "cpu": float(snap.cpu_percent or 0.0),
                    "ram": float(snap.ram_percent or 0.0),
                }
            )
            telemetry_copy = list(self._telemetry_history)

        clap = getattr(self._orchestrator, "clap_detector", None)
        wake_listener = getattr(self._orchestrator, "wake_listener", None)
        sub_agents = getattr(self._orchestrator, "sub_agents", None)
        bg = getattr(self._orchestrator, "background", None)
        hf = getattr(self._orchestrator, "hands_free", None)
        office = getattr(self._orchestrator, "office", None)
        gesture_3d = getattr(self._orchestrator, "gesture_3d", None)
        scheduler = getattr(self._orchestrator, "scheduler", None)
        routine_items = [
            {"time": r.time_label, "title": r.title, "notes": r.notes}
            for r in self._orchestrator.memory.list_routine()[:8]
        ]

        mausbot = getattr(self._orchestrator, "mausbot", None)
        cyber_lab = getattr(self._orchestrator, "cyber_lab", None)
        bible_srv = self._orchestrator.sensors.get("bible")
        multi_ai = getattr(self._orchestrator, "multi_ai", None)
        return {
            "version": APP_VERSION,
            "version_tag": VERSION_TAG,
            "assistant_name": self._config.assistant.name,
            "user_title": self._config.assistant.user_title,
            "title": self._config.ui.title,
            "state": self._orchestrator.state.value,
            "state_detail": self._orchestrator.state_detail,
            "has_custom_face": face_path is not None,
            "face_version": face_mtime,
            "pending_confirmation": self._orchestrator.get_pending_confirmation_summary("hud_user"),
            "gods_eye": {
                "enabled": self._config.gods_eye.enabled,
                "focus_city": self._config.gods_eye.focus_city,
                "focus_region": self._config.gods_eye.focus_region,
                "focus_country": self._config.gods_eye.focus_country,
                "focus_lat": self._config.gods_eye.focus_lat,
                "focus_lon": self._config.gods_eye.focus_lon,
                "default_layers": list(self._config.gods_eye.default_layers),
            },
            "system": {
                "hostname": snap.hostname,
                "os": snap.os_info,
                "cpu_cores": snap.cpu_cores,
                "cpu_percent": snap.cpu_percent,
                "ram_used_gb": snap.ram_used_gb,
                "ram_total_gb": snap.ram_total_gb,
                "ram_percent": snap.ram_percent,
                "disk_free_gb": snap.disk_free_gb,
                "disk_total_gb": snap.disk_total_gb,
                "disk_used_percent": snap.disk_used_percent,
                "uptime_hours": snap.uptime_hours,
                "battery_percent": snap.battery_percent,
                "battery_plugged": snap.battery_plugged,
                "network_ping_ms": snap.network_ping_ms,
                "history": telemetry_copy,
                "take_control_active": bool(getattr(self._orchestrator.pc_controller, "take_control_active", False)),
                "pc_execution_mode": getattr(self._orchestrator.pc_controller, "execution_mode", "safe"),
                "boot_autostart": slow["boot_autostart"],
            },
            "knowledge_base": {
                "using_external_drive": kb_status.using_external_drive,
                "external_available": kb_status.external_available,
                "active_root": str(kb_status.active_root),
                "pending_sync_count": kb_status.pending_sync_count,
                "entries": sum(c for _, c in kb_topics),
                "topics": len(kb_topics),
                "status_message": kb_status.status_message,
            },
            "llm": llm_status,
            "voice": {
                **voice_status,
                "hands_free_listening": bool(hf and hf.is_listening),
            },
            "clap": clap.status_dict() if clap is not None else {"enabled": False, "running": False, "sensitivity": 0.65},
            "wake_listener": wake_listener.status_dict() if wake_listener is not None else {"enabled": False, "running": False, "trigger_mode": "strict_wake"},
            "agents": sub_agents.list_detailed() if (sub_agents is not None and hasattr(sub_agents, "list_detailed")) else [],
            "office": office.snapshot() if office is not None else {"desks": [], "active_count": 0, "total_deliveries": 0, "deliveries": [], "recent_events": []},
            "maestri": slow["maestri"],
            "tasks": {
                "active": bg.active_count() if bg is not None else 0,
                "items": bg.list_tasks(limit=10) if bg is not None else [],
            },
            "polyglot": slow["polyglot"],
            "business": slow.get("business", {}),
            "mausbot": mausbot.status_dict() if mausbot is not None else {"enabled": False, "harness_reachable": False},
            "cyber_lab": {"enabled": cyber_lab is not None, "guard_policy": "STRICT_LOOPBACK_ONLY"},
            "multi_ai": multi_ai.status_dict() if multi_ai is not None else {"ready": False, "providers_count": 0, "providers": []},
            "bible": {
                "default_translation": getattr(bible_srv, "default_translation", "nvi"),
                "translations": bible_srv.list_translations() if (bible_srv and hasattr(bible_srv, "list_translations")) else [],
            },
            "reminders": slow.get("reminders", []),
            "scheduler": scheduler.status_dict() if scheduler is not None else {"running": False, "scheduled_jobs_count": 0},
            "gesture_3d": gesture_3d.status_dict() if gesture_3d is not None else {"enabled": False, "running": False, "sdk_available": False},
            "routine": routine_items,
            "memory": mem_stats,
            "integrations": slow["integrations"],
            "security": self._security.status_dict(),
        }

    def start(
        self,
        open_browser: bool | None = None,
        blocking: bool = True,
        widget_mode: bool = False,
        native_window: bool = False,
        island_mode: bool = False,
    ) -> ThreadingHTTPServer:
        """Inicia o servidor HUD local (modo bloqueante para CLI ou background para testes)."""
        hud = self

        class HUDRequestHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                hud._logger.debug("HUD HTTP: " + format, *args)

            def _apply_security_headers(self) -> None:
                for hk, hv in HUD_SECURITY_HEADERS.items():
                    self.send_header(hk, hv)

            def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK, close_conn: bool = False) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self._apply_security_headers()
                if close_conn:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                self.end_headers()
                self.wfile.write(raw)

            def _send_bytes(
                self,
                data: bytes,
                mime: str,
                status: int = HTTPStatus.OK,
                extra_headers: dict[str, str] | list[tuple[str, str]] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                # Aplica headers de segurança padrão, permitindo override explícito (ex.: CSP sandbox em SVG)
                extra_pairs = list(extra_headers.items()) if isinstance(extra_headers, dict) else list(extra_headers or [])
                override_keys = {k.lower() for k, _ in extra_pairs}
                for hk, hv in HUD_SECURITY_HEADERS.items():
                    if hk.lower() not in override_keys:
                        self.send_header(hk, hv)
                for hk, hv in extra_pairs:
                    self.send_header(hk, hv)
                self.end_headers()
                self.wfile.write(data)

            def _read_body(self, max_bytes: int = 12 * 1024 * 1024) -> bytes:
                raw_len = self.headers.get("Content-Length", "0") or "0"
                try:
                    length = int(raw_len)
                except ValueError:
                    self.close_connection = True
                    return b""
                if length <= 0:
                    return b""
                if length > max_bytes:
                    # Fecha a conexão HTTP/1.1 em vez de dessincronizar o buffer keep-alive
                    self.close_connection = True
                    return b""
                return self.rfile.read(length)

            def _guard_get_security(self, *, require_token: bool = False) -> bool:
                client_ip = str(self.client_address[0]) if self.client_address else "127.0.0.1"
                ok, reason = hud._security.validate_read_request(
                    client_ip=client_ip,
                    host_header=self.headers.get("Host"),
                    origin=self.headers.get("Origin"),
                    referer=self.headers.get("Referer"),
                    sec_fetch_site=self.headers.get("Sec-Fetch-Site"),
                    header_token=self.headers.get("X-Jarvis-Token"),
                    cookie_header=self.headers.get("Cookie"),
                    active_port=hud._port,
                    require_token=require_token,
                )
                if not ok:
                    status_code = HTTPStatus.TOO_MANY_REQUESTS if "Limite" in reason or "temporariamente" in reason else HTTPStatus.FORBIDDEN
                    self._send_json({"error": reason}, status_code, close_conn=True)
                    return False
                return True

            def _guard_post_security(self, require_json: bool = True) -> bool:
                client_ip = str(self.client_address[0]) if self.client_address else "127.0.0.1"
                ok, reason = hud._security.validate_mutating_request(
                    client_ip=client_ip,
                    host_header=self.headers.get("Host"),
                    origin=self.headers.get("Origin"),
                    referer=self.headers.get("Referer"),
                    sec_fetch_site=self.headers.get("Sec-Fetch-Site"),
                    sec_fetch_mode=self.headers.get("Sec-Fetch-Mode"),
                    header_token=self.headers.get("X-Jarvis-Token"),
                    cookie_header=self.headers.get("Cookie"),
                    active_port=hud._port,
                )
                if not ok:
                    status_code = HTTPStatus.TOO_MANY_REQUESTS if "Limite" in reason or "temporariamente" in reason else HTTPStatus.FORBIDDEN
                    self._send_json({"error": reason}, status_code, close_conn=True)
                    return False
                if require_json:
                    ctype = (self.headers.get("Content-Type") or "").lower()
                    if "application/json" not in ctype:
                        self._send_json(
                            {"error": "Content-Type deve ser application/json."},
                            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                        )
                        return False
                return True

            def do_GET(self) -> None:  # noqa: N802
                if not self._guard_get_security(require_token=False):
                    return
                parsed = urlparse(self.path)
                path = parsed.path

                if path in {"/", "/index.html"}:
                    index_file = hud._static_dir / "index.html"
                    html_txt = index_file.read_text(encoding="utf-8").replace("{{JARVIS_VERSION}}", VERSION_TAG)
                    meta_tag = (
                        f'<meta name="jarvis-csrf-token" content="{hud._security.session_token}" />\n'
                        f'  <meta name="jarvis-version" content="{APP_VERSION}" />'
                    )
                    if "</head>" in html_txt:
                        html_txt = html_txt.replace("</head>", f"  {meta_tag}\n</head>", 1)
                    self._send_bytes(
                        html_txt.encode("utf-8"),
                        "text/html; charset=utf-8",
                        extra_headers=[
                            ("Set-Cookie", f"jarvis_sid_{hud._port}={hud._security.session_token}; HttpOnly; SameSite=Strict; Path=/"),
                            ("Set-Cookie", f"jarvis_sid={hud._security.session_token}; HttpOnly; SameSite=Strict; Path=/"),
                        ],
                    )
                    return

                if path.startswith("/static/"):
                    rel = path.removeprefix("/static/").strip("/")
                    target = (hud._static_dir / rel).resolve()
                    if not target.is_relative_to(hud._static_dir.resolve()) or not target.is_file():
                        self._send_json({"error": "Arquivo estático não encontrado."}, HTTPStatus.NOT_FOUND)
                        return
                    mime, _ = mimetypes.guess_type(str(target))
                    self._send_bytes(target.read_bytes(), mime or "application/octet-stream")
                    return

                # Todos os GETs sensíveis (/api/*) e o SSE (/api/events) exigem Host, Origin e token de sessão
                if path.startswith("/api/"):
                    if not self._guard_get_security(require_token=True):
                        return

                if path == "/api/status":
                    self._send_json(hud.build_status_payload())
                    return

                if path == "/api/doctor":
                    doc = getattr(hud._orchestrator, "doctor", None)
                    if doc is None:
                        self._send_json({"error": "Módulo Doctor indisponível."}, HTTPStatus.SERVICE_UNAVAILABLE)
                        return
                    self._send_json(doc.run_all())
                    return

                if path == "/api/office/state":
                    office = getattr(hud._orchestrator, "office", None)
                    sub_agents = getattr(hud._orchestrator, "sub_agents", None)
                    if office is None:
                        self._send_json({"desks": [], "active_count": 0, "total_deliveries": 0, "deliveries": [], "recent_events": []})
                        return
                    if sub_agents is not None:
                        office.sync_from_factory(sub_agents)
                    self._send_json(office.snapshot())
                    return

                if path == "/api/office/flow":
                    office = getattr(hud._orchestrator, "office", None)
                    sub_agents = getattr(hud._orchestrator, "sub_agents", None)
                    gate = getattr(hud._orchestrator, "audio_gate", None)
                    if office is None:
                        self._send_json({"ok": False, "stages": [], "failed": [], "links": [], "active_count": 0, "total_deliveries": 0})
                        return
                    if sub_agents is not None:
                        office.sync_from_factory(sub_agents)
                    board = office.flow_board() if hasattr(office, "flow_board") else {"stages": [], "failed": [], "links": []}
                    self._send_json({"ok": True, **board, "audio_gate": gate.status_dict() if gate is not None else None})
                    return

                if path == "/api/voice/gate":
                    gate = getattr(hud._orchestrator, "audio_gate", None)
                    self._send_json(
                        {
                            "ok": True,
                            "audio_gate": gate.status_dict()
                            if gate is not None
                            else {"speaking": False, "mic_blocked": False, "block_reason": "open", "remaining_cooldown_ms": 0},
                        }
                    )
                    return

                if path == "/api/office/artifact":
                    office = getattr(hud._orchestrator, "office", None)
                    qs = parse_qs(parsed.query)
                    did = (qs.get("id", [""])[0] or "").strip()
                    if office is None or not did:
                        self._send_json({"error": "ID de entrega inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    rec = office.get_delivery(did)
                    if rec is None:
                        self._send_json({"error": f"Entrega '{did}' não encontrada."}, HTTPStatus.NOT_FOUND)
                        return
                    self._send_json({"ok": True, "delivery": rec})
                    return

                if path == "/api/reminders":
                    qs = parse_qs(parsed.query)
                    st = (qs.get("status", ["pending"])[0] or "pending").strip()
                    rems = (
                        hud._orchestrator.memory.list_reminders(status=st, limit=30)
                        if hasattr(hud._orchestrator.memory, "list_reminders")
                        else []
                    )
                    self._send_json({"ok": True, "reminders": rems})
                    return

                if path == "/api/business/summary":
                    biz = getattr(hud._orchestrator, "business", None)
                    self._send_json({"ok": True, "business": biz.summary() if biz is not None else {}})
                    return

                if path == "/api/gesture/status":
                    g3d = getattr(hud._orchestrator, "gesture_3d", None)
                    self._send_json(
                        {"ok": True, "gesture_3d": g3d.status_dict() if g3d is not None else {"enabled": False, "running": False, "sdk_available": False}}
                    )
                    return

                if path == "/api/office/pipelines":
                    from integrations.agents.pipelines import AgentPipelineRunner

                    self._send_json({"ok": True, "pipelines": AgentPipelineRunner.list_templates()})
                    return

                if path == "/api/scheduler/jobs":
                    jobs = (
                        hud._orchestrator.memory.list_scheduled_jobs()
                        if hasattr(hud._orchestrator.memory, "list_scheduled_jobs")
                        else []
                    )
                    sched = getattr(hud._orchestrator, "scheduler", None)
                    self._send_json(
                        {
                            "ok": True,
                            "jobs": jobs,
                            "status": sched.status_dict() if sched is not None else {"running": False},
                        }
                    )
                    return

                if path == "/api/connectors/audit":
                    from core.setup_connectors import ConnectorSetupAssistant

                    items = ConnectorSetupAssistant.audit_all(hud._config, hud._orchestrator.sensors)
                    self._send_json({"ok": True, "connectors": items})
                    return

                if path == "/api/evolution/snapshots":
                    evo = getattr(hud._orchestrator, "self_evolution", None)
                    snaps = evo.list_snapshots(limit=15) if evo is not None else []
                    self._send_json({"ok": True, "snapshots": snaps})
                    return

                if path == "/api/google/status":
                    google = hud._orchestrator.sensors.get("google")
                    self._send_json(
                        {
                            "ok": True,
                            "configured": bool(google and google.is_configured()),
                            "authorized": bool(google and hasattr(google, "has_active_token") and google.has_active_token()),
                            "apis": ["Google Drive API", "Google Calendar API", "Gmail API"],
                            "summary": google.status_summary() if google else "Indisponível.",
                        }
                    )
                    return

                if path == "/api/briefing":
                    qs = parse_qs(parsed.query)
                    include_priv = qs.get("private", ["0"])[0].lower() in {"1", "true", "sim"}
                    briefing = build_proactive_briefing(
                        hud._orchestrator._context,
                        include_private_details=include_priv,
                    )
                    self._send_json(briefing)
                    return

                if path == "/api/gods-eye":
                    sensor = hud._orchestrator.sensors.get("gods_eye")
                    if sensor is None:
                        self._send_json({"error": "Módulo Olho de Deus não inicializado."}, HTTPStatus.SERVICE_UNAVAILABLE)
                        return
                    qs = parse_qs(parsed.query)
                    raw_layers = qs.get("layers", [""])[0]
                    layers = [x.strip() for x in raw_layers.split(",") if x.strip()] if raw_layers else None
                    refresh = qs.get("refresh", ["0"])[0].lower() in {"1", "true", "sim"}
                    city = qs.get("city", [""])[0].strip() or None
                    snap = sensor.collect_snapshot(
                        layers=layers,
                        force_refresh=refresh,
                        city_override=city,
                        runtime_status=hud._connectors_summary(),
                    )
                    self._send_json(snap)
                    return

                if path == "/api/connections":
                    items = hud.connections_manager.list_connections()
                    self._send_json(
                        {
                            "ok": True,
                            "total": len(items),
                            "connected": sum(1 for c in items if c.get("connected")),
                            "connections": items,
                        }
                    )
                    return

                if path == "/api/multi-ai/status":
                    mai = getattr(hud._orchestrator, "multi_ai", None)
                    self._send_json(
                        {"ok": True, **(mai.status_dict() if mai is not None else {"ready": False, "providers_count": 0, "providers": []})}
                    )
                    return

                if path == "/api/fusion/status":
                    oj = getattr(hud._orchestrator, "openjarvis", None)
                    ou = getattr(hud._orchestrator, "openultron", None)
                    self._send_json(
                        {
                            "ok": True,
                            "openjarvis": oj.status_dict(probe_engines=False) if oj is not None else {"enabled": False},
                            "openultron": ou.status_dict(probe_gateway=False) if ou is not None else {"enabled": False},
                        }
                    )
                    return

                if path == "/api/history":
                    turns = hud._orchestrator.memory.get_recent_turns(limit=20)
                    self._send_json(
                        {
                            "turns": [
                                {
                                    "timestamp": t.timestamp,
                                    "user_text": t.user_text,
                                    "assistant_text": t.assistant_text,
                                    "skill_name": t.skill_name,
                                }
                                for t in turns
                            ]
                        }
                    )
                    return

                if path == "/api/ui/face":
                    face_path = hud.resolve_custom_face_path()
                    if face_path is None:
                        self.send_response(HTTPStatus.NO_CONTENT)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    mime, _ = mimetypes.guess_type(str(face_path))
                    extra = {"Content-Security-Policy": "sandbox"} if face_path.suffix.lower() == ".svg" else None
                    self._send_bytes(face_path.read_bytes(), mime or "image/png", extra_headers=extra)
                    return

                if path.startswith("/api/voice/audio/"):
                    audio_id = path.removeprefix("/api/voice/audio/").strip("/")
                    cached = hud._orchestrator.voice.get_cached_audio(audio_id)
                    if cached is None:
                        self._send_json({"error": "Áudio expirado ou inexistente."}, HTTPStatus.NOT_FOUND)
                        return
                    audio_bytes, mime = cached
                    self._send_bytes(audio_bytes, mime)
                    return

                if path == "/api/workspaces/status":
                    maestri = getattr(hud._orchestrator, "maestri", None)
                    mausbot = getattr(hud._orchestrator, "mausbot", None)
                    bg = getattr(hud._orchestrator, "background", None)
                    office = getattr(hud._orchestrator, "office", None)
                    briefings_dir = hud._orchestrator.config.data_dir / "briefings"
                    recent_briefings: list[dict[str, Any]] = []
                    if briefings_dir.exists():
                        for bf in sorted(briefings_dir.glob("*.md"), reverse=True)[:10]:
                            try:
                                recent_briefings.append(
                                    {
                                        "name": bf.name,
                                        "path": str(bf),
                                        "preview": bf.read_text(encoding="utf-8", errors="replace")[:320],
                                    }
                                )
                            except OSError:
                                pass
                    self._send_json(
                        {
                            "maestri": maestri.status_dict() if maestri else {},
                            "mausbot": mausbot.status_dict() if mausbot else {"enabled": False},
                            "tasks": bg.list_tasks(limit=12) if bg else [],
                            "deliveries": (office.snapshot().get("deliveries") or [])[:10] if office else [],
                            "briefings": recent_briefings,
                        }
                    )
                    return

                if path == "/api/mausbot/status":
                    mb = getattr(hud._orchestrator, "mausbot", None)
                    self._send_json(mb.status_dict() if mb else {"enabled": False})
                    return

                if path == "/api/cyber/status":
                    lab = getattr(hud._orchestrator, "cyber_lab", None)
                    if lab is None:
                        self._send_json({"ok": False, "error": "Lab Cibersegurança não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(
                        {
                            "ok": True,
                            "environment": lab.environment_status(),
                            "owasp_topics": lab.list_owasp_topics(),
                            "hardening": lab.audit_logs_and_hardening(),
                        }
                    )
                    return

                if path == "/api/bible/status":
                    b = hud._orchestrator.sensors.get("bible")
                    self._send_json(
                        {
                            "ok": b is not None,
                            "default_translation": getattr(b, "default_translation", "nvi"),
                            "translations": b.list_translations() if b and hasattr(b, "list_translations") else [],
                            "theology_topics": b.list_theology_topics() if b and hasattr(b, "list_theology_topics") else [],
                            "books_count": len(b.list_canon_books()) if b and hasattr(b, "list_canon_books") else 66,
                        }
                    )
                    return

                if path == "/api/events":
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Connection", "keep-alive")
                    self._apply_security_headers()
                    self.end_headers()

                    client_q = hud._broker.subscribe()
                    try:
                        initial = {
                            "state": hud._orchestrator.state.value,
                            "detail": hud._orchestrator.state_detail,
                        }
                        self.wfile.write(
                            f"event: state.changed\ndata: {json.dumps(initial, ensure_ascii=False)}\n\n".encode(
                                "utf-8"
                            )
                        )
                        self.wfile.flush()
                        while True:
                            try:
                                frame = client_q.get(timeout=15.0)
                                if frame == _SHUTDOWN_SENTINEL:
                                    break
                                self.wfile.write(frame.encode("utf-8"))
                                self.wfile.flush()
                            except queue.Empty:
                                self.wfile.write(b": keepalive\n\n")
                                self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    finally:
                        hud._broker.unsubscribe(client_q)
                    return

                self._send_json({"error": "Endpoint não encontrado."}, HTTPStatus.NOT_FOUND)

            def do_POST(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path

                if path == "/api/command":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    text = str(payload.get("text") or "").strip()
                    if bool(payload.get("async")):
                        resp = hud._orchestrator.handle_input_async(
                            text,
                            channel=ChannelType.HUD,
                            user_id="hud_user",
                        )
                    else:
                        resp = hud._orchestrator.handle_input(
                            text,
                            channel=ChannelType.HUD,
                            user_id="hud_user",
                        )
                    voice_obj = hud._orchestrator.voice
                    tts_ready = bool(
                        resp.should_speak
                        and voice_obj is not None
                        and voice_obj.mode.value != "text"
                        and voice_obj.tts_engine_name != "none"
                    )
                    streamed_sentences = int((resp.data or {}).get("streamed_sentences", 0)) if isinstance(resp.data, dict) else 0
                    gate = getattr(hud._orchestrator, "audio_gate", None)
                    if tts_ready and gate is not None and resp.text and streamed_sentences == 0:
                        gate.begin_speaking(text=resp.text, source="hud_pending", max_duration_s=8.0)
                    hud._slow_cache_ts = 0.0
                    self._send_json(
                        {
                            "text": resp.text,
                            "success": resp.success,
                            "skill_name": resp.skill_name,
                            "requires_confirmation": resp.requires_confirmation,
                            "pending_confirmation": hud._orchestrator.get_pending_confirmation_summary("hud_user"),
                            "audio_url": f"/api/voice/audio/{resp.audio_id}" if resp.audio_id else None,
                            "tts_ready": tts_ready,
                            "streamed_sentences": streamed_sentences,
                            "delivery": (resp.data or {}).get("delivery") if isinstance(resp.data, dict) else None,
                            "ui_action": resp.ui_action,
                            "state": hud._orchestrator.state.value,
                            "timestamp": resp.timestamp.isoformat(timespec="seconds"),
                        }
                    )
                    return

                if path == "/api/state":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                        target_state = AssistantState(str(payload.get("state", "idle")).strip().lower())
                        detail = str(payload.get("detail") or "")
                    except (json.JSONDecodeError, ValueError):
                        self._send_json({"error": "Estado inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    hud._orchestrator.set_state(target_state, detail)
                    self._send_json({"ok": True, "state": target_state.value})
                    return

                if path == "/api/llm/mode":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    mode = str(payload.get("mode") or "").strip()
                    if hud._orchestrator.llm is None or not hasattr(hud._orchestrator.llm, "set_local_first_mode"):
                        self._send_json({"ok": False, "error": "Roteador LLM indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg = hud._orchestrator.llm.set_local_first_mode(mode)
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": ok, "message": msg, "llm": hud._orchestrator.llm.status_report()})
                    return

                if path == "/api/clap/toggle":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    clap = getattr(hud._orchestrator, "clap_detector", None)
                    if clap is None:
                        self._send_json({"ok": False, "error": "Detector de duas palmas não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    if "sensitivity" in payload:
                        try:
                            sens_val = float(payload["sensitivity"])
                        except (TypeError, ValueError):
                            self._send_json({"ok": False, "error": "Valor de sensibilidade inválido."}, HTTPStatus.BAD_REQUEST)
                            return
                        ok, msg = clap.set_sensitivity(sens_val)
                        self._send_json({"ok": ok, "message": msg, "clap": clap.status_dict()})
                        return
                    if "min_gap_ms" in payload and "max_gap_ms" in payload:
                        try:
                            ok, msg = clap.set_gap_window(int(payload["min_gap_ms"]), int(payload["max_gap_ms"]))
                        except (TypeError, ValueError):
                            self._send_json({"ok": False, "error": "Janela de palmas inválida."}, HTTPStatus.BAD_REQUEST)
                            return
                        self._send_json({"ok": ok, "message": msg, "clap": clap.status_dict()})
                        return
                    desired = bool(payload.get("enabled", not clap.running))
                    ok, msg = clap.set_enabled(desired)
                    self._send_json({"ok": ok, "message": msg, "clap": clap.status_dict()})
                    return

                if path in {"/api/clap/calibrate", "/api/claps/calibrate"}:
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    clap = getattr(hud._orchestrator, "clap_detector", None)
                    if clap is None:
                        self._send_json({"ok": False, "error": "Detector de duas palmas não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    try:
                        dur = float(payload.get("duration_seconds", 2.0))
                    except (TypeError, ValueError):
                        dur = 2.0
                    report = clap.calibrate(duration_seconds=dur)
                    self._send_json({**report, "clap": clap.status_dict()})
                    return

                if path == "/api/voice/trigger-mode":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    wl = getattr(hud._orchestrator, "wake_listener", None)
                    if wl is None:
                        self._send_json({"ok": False, "error": "Listener de wake-word não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg = wl.set_trigger_mode(str(payload.get("mode") or "strict_wake"))
                    self._send_json({"ok": ok, "message": msg, "wake_listener": wl.status_dict()})
                    return

                if path == "/api/agents/create":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    factory = getattr(hud._orchestrator, "sub_agents", None)
                    if factory is None or not hasattr(factory, "create_agent"):
                        self._send_json({"ok": False, "error": "Fábrica de agentes indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg, bp = factory.create_agent(
                        name=str(payload.get("name") or ""),
                        specialty=str(payload.get("specialty") or ""),
                        instructions=str(payload.get("instructions") or ""),
                        preferred_language=str(payload.get("preferred_language") or "python"),
                    )
                    self._send_json({"ok": ok, "message": msg, "agent": bp.to_dict() if bp else None, "agents": factory.list_detailed()})
                    return

                if path == "/api/agents/dispatch":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    factory = getattr(hud._orchestrator, "sub_agents", None)
                    if factory is None or not hasattr(factory, "dispatch"):
                        self._send_json({"ok": False, "error": "Fábrica de agentes indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = factory.dispatch(
                        agent_name=str(payload.get("agent_name") or ""),
                        goal=str(payload.get("goal") or ""),
                        context=hud._orchestrator._context,
                        background=bool(payload.get("background", False)),
                    )
                    if isinstance(out, dict):
                        self._send_json({"ok": True, **out})
                    else:
                        self._send_json({"ok": out.success, "agent_name": out.agent_name, "summary": out.summary, "data": out.data})
                    return

                if path == "/api/office/open-artifact":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    office = getattr(hud._orchestrator, "office", None)
                    did = str(payload.get("delivery_id") or "").strip()
                    if office is None or not did:
                        self._send_json({"ok": False, "error": "Entrega ou Escritório indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg, rec = office.open_delivery(did, user_id="hud_user", channel="hud")
                    self._send_json({"ok": ok, "message": msg, "delivery": rec})
                    return

                if path == "/api/office/pipeline":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    factory = getattr(hud._orchestrator, "sub_agents", None)
                    if factory is None or not hasattr(factory, "run_pipeline"):
                        self._send_json({"ok": False, "error": "Executor de pipelines indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = factory.run_pipeline(
                        pipeline_name=str(payload.get("pipeline") or "campanha_afiliados"),
                        topic=str(payload.get("topic") or "tecnologia"),
                        context=hud._orchestrator._context,
                        auto_open_final=bool(payload.get("auto_open", True)),
                    )
                    self._send_json({"ok": bool(out.get("success", False)), **out})
                    return

                if path == "/api/scheduler/jobs":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    spec = str(payload.get("schedule_spec") or "").strip()
                    cmd = str(payload.get("command_text") or "").strip()
                    if not spec or not cmd:
                        self._send_json({"ok": False, "error": "Informe schedule_spec e command_text."}, HTTPStatus.BAD_REQUEST)
                        return
                    job = hud._orchestrator.memory.add_scheduled_job(
                        name=str(payload.get("name") or cmd[:40]),
                        schedule_spec=spec,
                        command_text=cmd,
                    )
                    jobs = hud._orchestrator.memory.list_scheduled_jobs()
                    self._send_json({"ok": True, "job": job, "jobs": jobs})
                    return

                if path == "/api/voice/barge-in":
                    if not self._guard_post_security(require_json=False):
                        return
                    gate = getattr(hud._orchestrator, "audio_gate", None)
                    info = {"interrupted": False}
                    if gate is not None and hasattr(gate, "request_barge_in"):
                        info = gate.request_barge_in(stop_tts_fn=hud._orchestrator.voice.stop_speaking)
                    else:
                        hud._orchestrator.voice.stop_speaking()
                    hf = getattr(hud._orchestrator, "hands_free", None)
                    started_listen = bool(hf and hf.trigger_async(source="core_click"))
                    self._send_json({"ok": True, "started_listening": started_listen, **info})
                    return

                if path == "/api/voice/headset-mode":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    gate = getattr(hud._orchestrator, "audio_gate", None)
                    if gate is None or not hasattr(gate, "set_headset_mode"):
                        self._send_json({"ok": False, "error": "AudioGate indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    desired = bool(payload.get("enabled", not gate.headset_mode))
                    gate.set_headset_mode(desired)
                    self._send_json({"ok": True, "headset_mode": gate.headset_mode, "audio_gate": gate.status_dict()})
                    return

                if path == "/api/ui/island-pin":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    from ui.native_island import pin_window_always_on_top

                    ok, msg = pin_window_always_on_top(
                        topmost=bool(payload.get("topmost", True)),
                        borderless=bool(payload.get("borderless", False)),
                        center_top=bool(payload.get("center_top", False)),
                        dry_run=bool(getattr(hud._orchestrator.pc_controller, "_dry_run", False)),
                    )
                    self._send_json({"ok": ok, "message": msg})
                    return

                if path == "/api/reminders":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    title = str(payload.get("title") or "").strip()
                    if not title:
                        self._send_json({"ok": False, "error": "Informe o título do lembrete."}, HTTPStatus.BAD_REQUEST)
                        return
                    due_label = str(payload.get("due_label") or "hoje").strip()
                    notes = str(payload.get("notes") or "").strip()
                    rem = hud._orchestrator.memory.add_reminder(title=title, due_label=due_label, notes=notes)
                    hud._slow_cache_ts = 0.0
                    rems = hud._orchestrator.memory.list_reminders(status="pending", limit=25)
                    self._send_json({"ok": True, "reminder": rem, "reminders": rems})
                    return

                if path == "/api/reminders/complete":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    target = str(payload.get("id") or payload.get("target") or "").strip()
                    count = hud._orchestrator.memory.complete_reminder(target)
                    hud._slow_cache_ts = 0.0
                    rems = hud._orchestrator.memory.list_reminders(status="pending", limit=25)
                    self._send_json({"ok": count > 0, "count": count, "reminders": rems})
                    return

                if path == "/api/business/affiliate-radar":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    biz = getattr(hud._orchestrator, "business", None)
                    if biz is None:
                        self._send_json({"ok": False, "error": "Módulo de negócios indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = biz.run_affiliate_radar(
                        niche=str(payload.get("niche") or ""),
                        auto_open=payload.get("auto_open"),
                        user_id="hud_user",
                        channel="hud",
                    )
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": bool(out.get("success", True)), **out})
                    return

                if path == "/api/gesture/toggle":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    g3d = getattr(hud._orchestrator, "gesture_3d", None)
                    if g3d is None:
                        self._send_json({"ok": False, "error": "Módulo gestual 3D não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    desired = bool(payload.get("enabled", not g3d.running))
                    ok, msg = g3d.toggle(desired)
                    self._send_json({"ok": ok, "message": msg, "gesture_3d": g3d.status_dict()})
                    return

                if path == "/api/gesture/simulate":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    g3d = getattr(hud._orchestrator, "gesture_3d", None)
                    if g3d is None:
                        self._send_json({"ok": False, "error": "Módulo gestual 3D não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    frame = g3d.emit_simulated_gesture(
                        gesture=str(payload.get("gesture") or "spread_explode"),
                        dx=float(payload.get("dx", 0.0)),
                        dy=float(payload.get("dy", 0.0)),
                        zoom=float(payload.get("zoom", 1.0)),
                        explode=float(payload.get("explode", 0.0)),
                    )
                    self._send_json({"ok": True, "frame": frame})
                    return

                if path == "/api/maestri/sync":
                    if not self._guard_post_security(require_json=False):
                        return
                    maestri = getattr(hud._orchestrator, "maestri", None)
                    factory = getattr(hud._orchestrator, "sub_agents", None)
                    office = getattr(hud._orchestrator, "office", None)
                    if maestri is None:
                        self._send_json({"ok": False, "error": "Maestri indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    bps = factory.list_detailed() if (factory is not None and hasattr(factory, "list_detailed")) else []
                    res = maestri.sync_agents_to_maestri_roles(bps)
                    pulled = maestri.pull_status_inbox(office) if (office is not None and hasattr(maestri, "pull_status_inbox")) else {"applied": 0}
                    if office is not None and hasattr(maestri, "mirror_office_state"):
                        maestri.mirror_office_state(office.snapshot())
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": True, **res, "pulled": pulled, "maestri": maestri.status_dict()})
                    return

                if path == "/api/maestri/pull":
                    if not self._guard_post_security(require_json=False):
                        return
                    maestri = getattr(hud._orchestrator, "maestri", None)
                    office = getattr(hud._orchestrator, "office", None)
                    if maestri is None or office is None or not hasattr(maestri, "pull_status_inbox"):
                        self._send_json({"ok": False, "error": "Sincronização reversa Maestri indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    res = maestri.pull_status_inbox(office)
                    if hasattr(maestri, "mirror_office_state"):
                        maestri.mirror_office_state(office.snapshot())
                    hud._slow_cache_ts = 0.0
                    self._send_json({**res, "office": office.snapshot()})
                    return

                if path == "/api/maestri/launch":
                    if not self._guard_post_security(require_json=False):
                        return
                    maestri = getattr(hud._orchestrator, "maestri", None)
                    if maestri is None:
                        self._send_json({"ok": False, "error": "Maestri indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg = maestri.launch_app()
                    self._send_json({"ok": ok, "message": msg})
                    return

                if path == "/api/maestri/delegate":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    maestri = getattr(hud._orchestrator, "maestri", None)
                    if maestri is None or not hasattr(maestri, "delegate_to_external_ai"):
                        self._send_json({"ok": False, "error": "Ponte Maestri/Antigravity indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = maestri.delegate_to_external_ai(
                        target=str(payload.get("target") or "antigravity"),
                        prompt=str(payload.get("prompt") or ""),
                        module_hint=str(payload.get("module_hint") or ""),
                        data_dir=hud._config.data_dir,
                    )
                    self._send_json(out)
                    return

                if path == "/api/evolution/plan":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    evo = getattr(hud._orchestrator, "self_evolution", None)
                    if evo is None:
                        self._send_json({"ok": False, "error": "Motor de auto-evolução indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = evo.evolve_goal(
                        str(payload.get("goal") or ""),
                        user_id="hud_user",
                        channel="hud",
                        auto_open=bool(payload.get("auto_open", True)),
                    )
                    self._send_json(out)
                    return

                if path == "/api/evolution/antigravity":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    evo = getattr(hud._orchestrator, "self_evolution", None)
                    if evo is None:
                        self._send_json({"ok": False, "error": "Motor de auto-evolução indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = evo.open_antigravity_for_module(
                        module_query=str(payload.get("module") or "office"),
                        improvement_hint=str(payload.get("hint") or ""),
                    )
                    self._send_json(out)
                    return

                if path == "/api/evolution/rollback":
                    if not self._guard_post_security(require_json=False):
                        return
                    evo = getattr(hud._orchestrator, "self_evolution", None)
                    if evo is None:
                        self._send_json({"ok": False, "error": "Motor de auto-evolução indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg = evo.rollback_last()
                    self._send_json({"ok": ok, "message": msg})
                    return

                if path == "/api/polyglot/run":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    poly = getattr(hud._orchestrator, "polyglot", None)
                    if poly is None:
                        self._send_json({"ok": False, "error": "Motor poliglota indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    res = poly.run_module(
                        module_name=str(payload.get("module_name") or ""),
                        user_id="hud_user",
                        channel="hud",
                    )
                    self._send_json({"ok": res.success, **res.__dict__})
                    return

                if path == "/api/polyglot/create":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    poly = getattr(hud._orchestrator, "polyglot", None)
                    if poly is None:
                        self._send_json({"ok": False, "error": "Motor poliglota indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg, path_obj = poly.create_module(
                        name=str(payload.get("name") or ""),
                        language=str(payload.get("language") or "python"),
                        code=str(payload.get("code") or ""),
                        user_id="hud_user",
                        channel="hud",
                    )
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": ok, "message": msg, "path": str(path_obj) if path_obj else "", "modules": poly.list_modules()})
                    return

                if path == "/api/boot/toggle":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    enable = bool(payload.get("enabled", not is_boot_autostart_installed()))
                    if enable:
                        ok, msg = install_windows_boot_autostart(hud._config.base_dir)
                    else:
                        ok, msg = uninstall_windows_boot_autostart()
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": ok, "message": msg, "boot_autostart": is_boot_autostart_installed()})
                    return

                if path == "/api/gods-eye/save":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    kb = hud._orchestrator.knowledge_base
                    if payload.get("save_snapshot"):
                        sensor = hud._orchestrator.sensors.get("gods_eye")
                        if sensor is None:
                            self._send_json({"ok": False, "error": "Olho de Deus indisponível."}, HTTPStatus.BAD_REQUEST)
                            return
                        snap = sensor.collect_snapshot(force_refresh=False, runtime_status=hud._connectors_summary())
                        snap_path, kb_st = kb.save_snapshot("olho_de_deus", snap)
                        self._send_json(
                            {
                                "ok": True,
                                "path": str(snap_path),
                                "using_external": kb_st.using_external_drive,
                                "message": f"Snapshot arquivado em {snap_path}",
                            }
                        )
                        return

                    title = str(payload.get("title") or "").strip()
                    if not title:
                        self._send_json({"ok": False, "error": "Título obrigatório."}, HTTPStatus.BAD_REQUEST)
                        return
                    topic = str(payload.get("topic") or "olho_de_deus").strip()
                    summary = str(payload.get("summary") or title).strip()
                    content = str(payload.get("content") or summary).strip()
                    source = str(payload.get("source") or "Olho de Deus").strip()
                    source_url = str(payload.get("source_url") or "").strip()
                    entry, kb_st = kb.save_entry(
                        topic=topic,
                        title=title,
                        summary=summary,
                        content=content,
                        source=source,
                        source_url=source_url,
                        tags=("olho-de-deus", "radar"),
                    )
                    self._send_json(
                        {
                            "ok": True,
                            "entry_id": entry.id,
                            "path": entry.markdown_path,
                            "using_external": kb_st.using_external_drive,
                            "message": f"Salvo no {'HD externo' if kb_st.using_external_drive else 'fallback local'}: {entry.markdown_path}",
                        }
                    )
                    return

                if path == "/api/gods-eye/watchlist":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    sensor = hud._orchestrator.sensors.get("gods_eye")
                    if sensor is None:
                        self._send_json({"ok": False, "error": "Olho de Deus indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg = sensor.add_watchlist_symbol(
                        symbol=str(payload.get("symbol") or ""),
                        label=str(payload.get("label") or ""),
                    )
                    self._send_json({"ok": ok, "message": msg})
                    return

                if path == "/api/voice/speak":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    text = str(payload.get("text") or "").strip()
                    if not text:
                        self._send_json({"ok": False, "audio_url": None})
                        return
                    audio_ref = hud._orchestrator.voice.synthesize_for_channel(text)
                    if audio_ref is None:
                        self._send_json({"ok": False, "audio_url": None})
                        return
                    audio_id, mime = audio_ref
                    self._send_json({"ok": True, "audio_url": f"/api/voice/audio/{audio_id}", "mime": mime})
                    return

                if path == "/api/voice/playback":
                    if not self._guard_post_security(require_json=False):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        payload = {}
                    ev = str(payload.get("event") or "").strip().lower()
                    sid = str(payload.get("session_id") or "hud_browser").strip()
                    spoken_txt = str(payload.get("text") or "")
                    gate = getattr(hud._orchestrator, "audio_gate", None)
                    if gate is not None:
                        if ev == "start":
                            gate.begin_speaking(session_id=sid, text=spoken_txt, source="hud", max_duration_s=90.0)
                            hud._orchestrator.set_state(AssistantState.SPEAKING, "Respondendo em voz...")
                        elif ev == "end":
                            gate.end_speaking(session_id=sid, source="hud")
                            if hud._orchestrator.state == AssistantState.SPEAKING:
                                hud._orchestrator.set_state(AssistantState.IDLE, "Pronto.")
                    self._send_json({"ok": True, "audio_gate": gate.status_dict() if gate is not None else None})
                    return

                if path == "/api/voice/stop":
                    if not self._guard_post_security(require_json=False):
                        return
                    cancelled = False
                    hf = getattr(hud._orchestrator, "hands_free", None)
                    if hf is not None and hasattr(hf, "cancel_listening"):
                        cancelled = bool(hf.cancel_listening())
                    hud._orchestrator.voice.stop_speaking()
                    hud._orchestrator.set_state(
                        AssistantState.IDLE,
                        "Escuta cancelada." if cancelled else "Pronto.",
                    )
                    self._send_json({"ok": True, "cancelled_listening": cancelled})
                    return

                if path == "/api/voice/listen-now":
                    if not self._guard_post_security(require_json=False):
                        return
                    hf = getattr(hud._orchestrator, "hands_free", None)
                    if hf is None:
                        self._send_json({"ok": False, "error": "Escuta hands-free indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    started = hf.trigger_async(source="core_click")
                    self._send_json(
                        {
                            "ok": started,
                            "message": "Ouvindo você no microfone, Senhor!" if started else "Já estou ouvindo no momento.",
                        }
                    )
                    return

                if path == "/api/voice/transcribe":
                    if not self._guard_post_security(require_json=False):
                        return
                    audio_bytes = self._read_body()
                    filename = self.headers.get("X-Audio-Filename", "push_to_talk.webm")
                    strict_gate = self.headers.get("X-Respect-Gate", "") == "1"
                    manual_ptt = (self.headers.get("X-Manual-PTT", "") == "1") and not strict_gate
                    gate = getattr(hud._orchestrator, "audio_gate", None)
                    if not manual_ptt and gate is not None:
                        blocked, reason = gate.is_mic_blocked()
                        if blocked:
                            rem_ms = gate.remaining_cooldown_ms()
                            self._send_json(
                                {
                                    "ok": False,
                                    "text": "",
                                    "blocked": True,
                                    "block_reason": reason,
                                    "remaining_cooldown_ms": rem_ms,
                                    "error": f"Duplex Guard ativo ({reason}): STT bloqueado para evitar auto-escuta.",
                                }
                            )
                            return
                    text, engine_or_err = hud._orchestrator.voice.transcribe_audio_bytes(
                        audio_bytes,
                        filename=filename,
                        respect_gate=not manual_ptt,
                    )
                    if text and not manual_ptt and gate is not None and gate.is_probable_echo(text):
                        self._send_json({"ok": False, "text": "", "blocked": True, "error": "Eco do próprio TTS descartado."})
                        return
                    if text:
                        self._send_json({"ok": True, "text": text, "engine": engine_or_err})
                    else:
                        self._send_json({"ok": False, "text": "", "error": engine_or_err})
                    return

                if path == "/api/mausbot/toggle":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    mb = getattr(hud._orchestrator, "mausbot", None)
                    if mb is None:
                        self._send_json({"ok": False, "error": "OpenMausBot não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    desired = bool(payload.get("enabled", not mb.enabled))
                    ok, msg = mb.set_enabled(desired, user_id="hud_user", channel="hud")
                    self._send_json({"ok": ok, "message": msg, "mausbot": mb.status_dict()})
                    return

                if path == "/api/mausbot/dispatch":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    mb = getattr(hud._orchestrator, "mausbot", None)
                    if mb is None:
                        self._send_json({"ok": False, "error": "OpenMausBot não inicializado."}, HTTPStatus.BAD_REQUEST)
                        return
                    res = mb.request_dispatch_task(
                        goal=str(payload.get("goal") or ""),
                        agent=str(payload.get("agent") or "default"),
                        user_id="hud_user",
                        channel="hud",
                    )
                    if res.requires_confirmation and res.pending_confirmation is not None:
                        with hud._orchestrator._lock:
                            hud._orchestrator._pending_confirmations["hud_user"] = res.pending_confirmation
                    self._send_json(
                        {
                            "ok": res.success,
                            "message": res.message,
                            "requires_confirmation": res.requires_confirmation,
                            "pending_confirmation": hud._orchestrator.get_pending_confirmation_summary("hud_user"),
                            "data": res.data,
                        }
                    )
                    return

                if path == "/api/workspaces/delegate":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    target = str(payload.get("target") or "antigravity").strip().lower()
                    prompt = str(payload.get("prompt") or "").strip()
                    module_hint = str(payload.get("module_hint") or "").strip()
                    maestri = getattr(hud._orchestrator, "maestri", None)
                    if maestri is None:
                        self._send_json({"ok": False, "error": "Bridge Maestri/Workspaces indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = maestri.delegate_to_external_ai(
                        target=target,
                        prompt=prompt or "Analisar workspace do J.A.R.V.I.S.",
                        module_hint=module_hint,
                        data_dir=hud._orchestrator.config.data_dir,
                    )
                    self._send_json(out)
                    return

                if path == "/api/cyber/blue/ports":
                    if not self._guard_post_security(require_json=True):
                        return
                    lab = getattr(hud._orchestrator, "cyber_lab", None)
                    if lab is None:
                        self._send_json({"ok": False, "error": "Lab Cyber indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(lab.audit_local_ports())
                    return

                if path == "/api/cyber/blue/hardening":
                    if not self._guard_post_security(require_json=True):
                        return
                    lab = getattr(hud._orchestrator, "cyber_lab", None)
                    if lab is None:
                        self._send_json({"ok": False, "error": "Lab Cyber indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(lab.audit_logs_and_hardening())
                    return

                if path == "/api/cyber/blue/headers":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    lab = getattr(hud._orchestrator, "cyber_lab", None)
                    if lab is None:
                        self._send_json({"ok": False, "error": "Lab Cyber indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    target_url = str(payload.get("target") or f"http://127.0.0.1:{hud._port}")
                    self._send_json(lab.audit_local_http_headers(target_url))
                    return

                if path == "/api/cyber/blue/static":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    lab = getattr(hud._orchestrator, "cyber_lab", None)
                    if lab is None:
                        self._send_json({"ok": False, "error": "Lab Cyber indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(lab.audit_static_code_hygiene(str(payload.get("file") or "ui/server.py")))
                    return

                if path == "/api/cyber/red/lesson":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    lab = getattr(hud._orchestrator, "cyber_lab", None)
                    if lab is None:
                        self._send_json({"ok": False, "error": "Lab Cyber indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    self._send_json(
                        lab.get_red_team_lesson(
                            topic=str(payload.get("topic") or "injection"),
                            target_url=str(payload.get("target") or "").strip() or None,
                        )
                    )
                    return

                if path == "/api/bible/lookup":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    b = hud._orchestrator.sensors.get("bible")
                    if b is None:
                        self._send_json({"ok": False, "error": "Serviço bíblico indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ref = str(payload.get("reference") or "").strip()
                    ver = str(payload.get("translation") or "").strip() or None
                    p = b.lookup_passage(ref, translation=ver)
                    self._send_json(
                        {
                            "ok": p.available,
                            "passage": p.__dict__,
                            "cross_references": b.get_cross_references(p.reference) if p.available else [],
                        }
                    )
                    return

                if path == "/api/llm/deep-mode":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    llm = hud._orchestrator.llm
                    if llm is None or not hasattr(llm, "set_deep_mode"):
                        self._send_json({"ok": False, "error": "Roteador LLM indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    desired = bool(payload.get("enabled", not getattr(llm, "deep_mode", False)))
                    ok, msg = llm.set_deep_mode(desired)
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": ok, "deep_mode": desired, "message": msg, "llm": llm.status_report()})
                    return

                if path == "/api/multi-ai/ask":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    mai = getattr(hud._orchestrator, "multi_ai", None)
                    if mai is None:
                        self._send_json({"ok": False, "error": "Orquestrador Multi-IA indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    prompt_txt = str(payload.get("prompt") or "").strip()
                    if not prompt_txt:
                        self._send_json({"ok": False, "error": "Informe o prompt para consulta Multi-IA."}, HTTPStatus.BAD_REQUEST)
                        return
                    mode = str(payload.get("mode") or "consensus").strip().lower()
                    if mode not in {"consensus", "race"}:
                        mode = "consensus"
                    provs_sub = payload.get("providers") if isinstance(payload.get("providers"), list) else None
                    res = mai.query_parallel(
                        prompt=prompt_txt,
                        system_prompt=hud._config.assistant.system_prompt,
                        mode=mode,
                        providers_subset=provs_sub,
                    )
                    self._send_json({"ok": res.success, **res.to_dict()})
                    return

                if path == "/api/connections/save":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = hud.connections_manager.save_connection(
                        service_id=str(payload.get("service_id") or ""),
                        values=payload.get("values") or {},
                        user_id="hud_user",
                        channel="hud",
                    )
                    hud._slow_cache_ts = 0.0
                    self._send_json(out, HTTPStatus.OK if out.get("ok") else HTTPStatus.BAD_REQUEST)
                    return

                if path == "/api/connections/disconnect":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = hud.connections_manager.disconnect_connection(
                        service_id=str(payload.get("service_id") or ""),
                        user_id="hud_user",
                        channel="hud",
                    )
                    hud._slow_cache_ts = 0.0
                    self._send_json(out, HTTPStatus.OK if out.get("ok") else HTTPStatus.BAD_REQUEST)
                    return

                if path == "/api/connections/test":
                    if not self._guard_post_security(require_json=True):
                        return
                    raw = self._read_body()
                    try:
                        payload = json.loads(raw.decode("utf-8")) if raw else {}
                    except json.JSONDecodeError:
                        self._send_json({"error": "JSON inválido."}, HTTPStatus.BAD_REQUEST)
                        return
                    out = hud.connections_manager.test_connection(str(payload.get("service_id") or ""))
                    self._send_json(out)
                    return

                if path == "/api/connections/google-oauth":
                    if not self._guard_post_security(require_json=False):
                        return
                    google = hud._orchestrator.sensors.get("google")
                    if google is None:
                        self._send_json({"ok": False, "message": "Adaptador Google Workspace indisponível."}, HTTPStatus.BAD_REQUEST)
                        return
                    ok, msg = google.authorize_interactive()
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": ok, "message": msg})
                    return

                if path == "/api/ui/face":
                    if not self._guard_post_security(require_json=False):
                        return
                    raw = self._read_body(max_bytes=5 * 1024 * 1024)
                    ext = Path(self.headers.get("X-Image-Filename", "custom_face.png")).suffix.lower()
                    if ext not in _FACE_EXTENSIONS or not raw:
                        self._send_json(
                            {"ok": False, "error": "Envie uma imagem válida (.png, .jpg, .webp, .gif ou .svg)."},
                            HTTPStatus.BAD_REQUEST,
                        )
                        return
                    for old_ext in _FACE_EXTENSIONS:
                        (hud._assets_dir / f"custom_face{old_ext}").unlink(missing_ok=True)
                    dest = hud._assets_dir / f"custom_face{ext}"
                    dest.write_bytes(raw)
                    self._send_json({"ok": True, "path": str(dest)})
                    return

                if not self._guard_post_security(require_json=False):
                    return
                self._send_json({"error": "Endpoint POST não encontrado."}, HTTPStatus.NOT_FOUND)

            def do_DELETE(self) -> None:  # noqa: N802
                if not self._guard_post_security(require_json=False):
                    return
                del_path = urlparse(self.path).path
                if del_path == "/api/ui/face":
                    for ext in _FACE_EXTENSIONS:
                        (hud._assets_dir / f"custom_face{ext}").unlink(missing_ok=True)
                    self._send_json({"ok": True})
                    return
                if del_path.startswith("/api/reminders/"):
                    rid = del_path.removeprefix("/api/reminders/").strip("/")
                    count = hud._orchestrator.memory.delete_reminder(rid) if rid else 0
                    hud._slow_cache_ts = 0.0
                    self._send_json({"ok": count > 0, "count": count})
                    return
                if del_path.startswith("/api/scheduler/jobs/"):
                    jid = del_path.removeprefix("/api/scheduler/jobs/").strip("/")
                    count = hud._orchestrator.memory.delete_scheduled_job(jid) if jid else 0
                    self._send_json({"ok": count > 0, "count": count})
                    return
                self._send_json({"error": "Endpoint DELETE não encontrado."}, HTTPStatus.NOT_FOUND)

        requested_port = self._port
        if requested_port == 0:
            self._server = ThreadingHTTPServer((self._host, 0), HUDRequestHandler)
        else:
            last_error: OSError | None = None
            candidate_ports = [*range(requested_port, min(requested_port + 25, 65535)), 0]
            for candidate_port in candidate_ports:
                try:
                    self._server = ThreadingHTTPServer((self._host, candidate_port), HUDRequestHandler)
                    break
                except OSError as exc:
                    last_error = exc
            if self._server is None:
                raise last_error if last_error is not None else OSError(
                    f"Não foi possível abrir o servidor HUD em {self._host}:{requested_port}."
                )
        self._server.daemon_threads = True
        self._port = int(self._server.server_address[1])
        if requested_port > 0 and self._port != requested_port:
            msg = (
                f"Aviso: porta {requested_port} já está em uso ou reservada no sistema; "
                f"HUD iniciado automaticamente na porta {self._port}."
            )
            self._logger.warning(msg)
            print(msg)

        if island_mode:
            open_url = f"{self.url}/?mode=island"
        elif widget_mode:
            open_url = f"{self.url}/?mode=widget"
        else:
            open_url = self.url
        should_open = self._config.ui.open_browser_on_start if open_browser is None else open_browser
        if should_open:
            if native_window:
                threading.Timer(
                    0.6,
                    lambda: launch_native_hud_window(self.url, widget_mode=widget_mode, island_mode=island_mode),
                ).start()
            else:
                threading.Timer(0.6, lambda: webbrowser.open(open_url)).start()

        if blocking:
            print(f"JARVIS Neural HUD ativo em {open_url} (pressione Ctrl+C para encerrar)")
            try:
                self._server.serve_forever()
            except KeyboardInterrupt:
                print("\nJARVIS > Encerrando servidor HUD com segurança.")
            finally:
                self.stop()
        else:
            thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            thread.start()

        return self._server

    def stop(self) -> None:
        for ev_name in self._subscribed_events:
            self._orchestrator.event_bus.unsubscribe(ev_name, self._on_core_event)
        self._broker.close_all()
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except OSError:
                pass
            self._server = None
