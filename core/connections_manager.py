"""Gerenciador seguro da aba CONEXÕES (Plug-and-Play) para atualizar .env e config.json sem expor segredos."""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from core.config import _read_dotenv_file, get_default_model_id
from core.logging_config import AuditLogger
from core.security import redact_secrets
from core.version import user_agent


@dataclass(frozen=True)
class ConnectorFieldSpec:
    env_key: str
    label: str
    secret: bool = True
    placeholder: str = ""
    default: str = ""


@dataclass(frozen=True)
class ConnectorSpec:
    id: str
    name: str
    category: str  # ai | productivity | system
    icon: str
    description: str
    fields: tuple[ConnectorFieldSpec, ...]
    required_keys: tuple[str, ...]
    supports_oauth: bool = False
    supports_toggle: bool = False


CONNECTOR_CATALOG: tuple[ConnectorSpec, ...] = (
    # ==================== IAs ====================
    ConnectorSpec(
        id="groq",
        name="Groq (Ultra-Rápido)",
        category="ai",
        icon="⚡",
        description="Inferência ultrarrápida com rotação de chaves gratuitas e modelo fast (IDs em config.json).",
        fields=(
            ConnectorFieldSpec("GROQ_API_KEYS", "Chave(s) Groq (vírgula para várias)", secret=True, placeholder="gsk_..."),
            ConnectorFieldSpec("GROQ_FAST_MODEL", "Modelo Rápido", secret=False, default=get_default_model_id("llm", "fast_model")),
            ConnectorFieldSpec("GROQ_MODEL", "Modelo Principal", secret=False, default=get_default_model_id("llm", "model")),
        ),
        required_keys=("GROQ_API_KEYS",),
    ),
    ConnectorSpec(
        id="gemini",
        name="Google Gemini",
        category="ai",
        icon="✨",
        description="Google AI Studio com camada gratuita, multimodal (visão de tela) e streaming.",
        fields=(
            ConnectorFieldSpec("GEMINI_API_KEYS", "Chave(s) Gemini API", secret=True, placeholder="AIza..."),
            ConnectorFieldSpec("GEMINI_MODEL", "Modelo Gemini", secret=False, default=get_default_model_id("llm", "gemini_model")),
        ),
        required_keys=("GEMINI_API_KEYS",),
    ),
    ConnectorSpec(
        id="claude",
        name="Anthropic Claude",
        category="ai",
        icon="🧠",
        description="API Messages da Anthropic para raciocínio de alta precisão e consenso Multi-IA.",
        fields=(
            ConnectorFieldSpec("ANTHROPIC_API_KEY", "Chave Anthropic API", secret=True, placeholder="sk-ant-..."),
            ConnectorFieldSpec("CLAUDE_MODEL", "Modelo Claude", secret=False, default=get_default_model_id("llm", "claude_model")),
        ),
        required_keys=("ANTHROPIC_API_KEY",),
    ),
    ConnectorSpec(
        id="openai",
        name="OpenAI / GPT",
        category="ai",
        icon="🤖",
        description="Modelos OpenAI integrados ao roteador e consenso Multi-IA.",
        fields=(
            ConnectorFieldSpec("OPENAI_API_KEY", "Chave OpenAI API", secret=True, placeholder="sk-..."),
            ConnectorFieldSpec("OPENAI_MODEL", "Modelo OpenAI", secret=False, default=get_default_model_id("llm", "openai_model")),
        ),
        required_keys=("OPENAI_API_KEY",),
    ),
    ConnectorSpec(
        id="openrouter",
        name="OpenRouter",
        category="ai",
        icon="🌐",
        description="Gateway multi-modelos com camada ':free' e failover automático.",
        fields=(
            ConnectorFieldSpec("OPENROUTER_API_KEYS", "Chave(s) OpenRouter", secret=True, placeholder="sk-or-v1-..."),
            ConnectorFieldSpec("OPENROUTER_MODEL", "Modelo OpenRouter", secret=False, default=get_default_model_id("llm", "openrouter_model")),
        ),
        required_keys=("OPENROUTER_API_KEYS",),
    ),
    ConnectorSpec(
        id="cerebras",
        name="Cerebras Inference",
        category="ai",
        icon="🔥",
        description="Inferência OpenAI-compatível de alta vazão para roteamento e consenso Multi-IA.",
        fields=(
            ConnectorFieldSpec("CEREBRAS_API_KEYS", "Chave(s) Cerebras API", secret=True, placeholder="csk-..."),
            ConnectorFieldSpec("CEREBRAS_MODEL", "Modelo Cerebras", secret=False, default=get_default_model_id("llm", "cerebras_model")),
        ),
        required_keys=("CEREBRAS_API_KEYS",),
    ),
    ConnectorSpec(
        id="ollama",
        name="Ollama (Local 100% Offline)",
        category="ai",
        icon="🦙",
        description="LLM rodando localmente em 127.0.0.1:11434 para privacidade total e economia de cota.",
        fields=(
            ConnectorFieldSpec("LOCAL_OLLAMA_BASE_URL", "URL Local Ollama", secret=False, default="http://127.0.0.1:11434/v1"),
            ConnectorFieldSpec("LOCAL_OLLAMA_MODEL", "Modelo Local", secret=False, default=get_default_model_id("llm", "local_ollama_model")),
            ConnectorFieldSpec("LLM_LOCAL_FIRST_MODE", "Política (auto|eco|local_first|off)", secret=False, default="auto"),
        ),
        required_keys=("LOCAL_OLLAMA_BASE_URL",),
    ),
    ConnectorSpec(
        id="elevenlabs",
        name="ElevenLabs TTS",
        category="ai",
        icon="🎙",
        description="Síntese de voz neural ultra-realista com timbre humano natural.",
        fields=(
            ConnectorFieldSpec("ELEVENLABS_API_KEY", "API Key ElevenLabs", secret=True, placeholder="sk_..."),
            ConnectorFieldSpec("ELEVENLABS_VOICE_ID", "Voice ID", secret=False, placeholder="Ex.: pNInz6obpgDQGcFmaJgB"),
        ),
        required_keys=("ELEVENLABS_API_KEY", "ELEVENLABS_VOICE_ID"),
    ),
    ConnectorSpec(
        id="fish_audio",
        name="Fish Audio TTS",
        category="ai",
        icon="🔊",
        description="Motor de voz neural alternativo de baixa latência e prosódia expressiva.",
        fields=(
            ConnectorFieldSpec("FISH_AUDIO_API_KEY", "API Key Fish Audio", secret=True, placeholder="Token Fish Audio"),
            ConnectorFieldSpec("FISH_AUDIO_VOICE_ID", "Reference / Voice ID", secret=False, placeholder="ID do modelo de voz"),
        ),
        required_keys=("FISH_AUDIO_API_KEY", "FISH_AUDIO_VOICE_ID"),
    ),
    # ==================== COMUNICAÇÃO & PRODUTIVIDADE ====================
    ConnectorSpec(
        id="whatsapp",
        name="WhatsApp (Evolution / Cloud)",
        category="productivity",
        icon="💬",
        description="Envio e triagem auditada de WhatsApp via Evolution API local ou Cloud API.",
        fields=(
            ConnectorFieldSpec("WHATSAPP_MODE", "Modo (web|evolution|cloud_api)", secret=False, default="evolution"),
            ConnectorFieldSpec("WHATSAPP_API_URL", "URL da API", secret=False, default="http://127.0.0.1:8080"),
            ConnectorFieldSpec("WHATSAPP_API_TOKEN", "Token da API", secret=True, placeholder="Token Evolution / Meta"),
            ConnectorFieldSpec("WHATSAPP_INSTANCE", "Instância", secret=False, default="jarvis"),
        ),
        required_keys=("WHATSAPP_API_URL", "WHATSAPP_API_TOKEN"),
    ),
    ConnectorSpec(
        id="telegram",
        name="Telegram Bot",
        category="productivity",
        icon="✈",
        description="Controle remoto seguro do J.A.R.V.I.S. pelo celular via Telegram.",
        fields=(
            ConnectorFieldSpec("TELEGRAM_BOT_TOKEN", "Bot Token (@BotFather)", secret=True, placeholder="123456:ABC..."),
            ConnectorFieldSpec("TELEGRAM_ALLOWED_CHAT_IDS", "Chat IDs Autorizados", secret=False, placeholder="Ex.: 987654321"),
        ),
        required_keys=("TELEGRAM_BOT_TOKEN",),
    ),
    ConnectorSpec(
        id="email",
        name="E-mail (IMAP / SMTP)",
        category="productivity",
        icon="📧",
        description="Triagem executiva e envio confirmado em 2 etapas para Gmail, Outlook ou Yahoo.",
        fields=(
            ConnectorFieldSpec("EMAIL_IMAP_HOST", "Servidor IMAP", secret=False, placeholder="imap.gmail.com"),
            ConnectorFieldSpec("EMAIL_SMTP_HOST", "Servidor SMTP", secret=False, placeholder="smtp.gmail.com"),
            ConnectorFieldSpec("EMAIL_ADDRESS", "Seu E-mail", secret=False, placeholder="voce@gmail.com"),
            ConnectorFieldSpec("EMAIL_APP_PASSWORD", "Senha de App (16 dígitos)", secret=True, placeholder="xxxx xxxx xxxx xxxx"),
        ),
        required_keys=("EMAIL_IMAP_HOST", "EMAIL_ADDRESS", "EMAIL_APP_PASSWORD"),
    ),
    ConnectorSpec(
        id="google",
        name="Google Workspace (OAuth)",
        category="productivity",
        icon="📅",
        description="Integração nativa OAuth2 com Google Calendar, Drive e Gmail em 1 clique.",
        fields=(
            ConnectorFieldSpec("GOOGLE_CREDENTIALS_PATH", "Caminho credentials.json", secret=False, default="./credentials.json"),
            ConnectorFieldSpec("GOOGLE_CALENDAR_ID", "ID do Calendário", secret=False, default="primary"),
        ),
        required_keys=("GOOGLE_CREDENTIALS_PATH",),
        supports_oauth=True,
    ),
    ConnectorSpec(
        id="github",
        name="GitHub",
        category="productivity",
        icon="🐙",
        description="Token pessoal (PAT) para consultas de repositórios, issues, PRs e automações dev.",
        fields=(
            ConnectorFieldSpec("GITHUB_TOKEN", "Personal Access Token (PAT)", secret=True, placeholder="ghp_... ou github_pat_..."),
        ),
        required_keys=("GITHUB_TOKEN",),
    ),
    ConnectorSpec(
        id="notion",
        name="Notion",
        category="productivity",
        icon="📝",
        description="Conector de integração interna do Notion para páginas, bancos e segundo cérebro.",
        fields=(
            ConnectorFieldSpec("NOTION_API_KEY", "Internal Integration Secret", secret=True, placeholder="ntn_... ou secret_..."),
        ),
        required_keys=("NOTION_API_KEY",),
    ),
    ConnectorSpec(
        id="spotify",
        name="Spotify Web API",
        category="productivity",
        icon="🎵",
        description="Controle avançado de playlists, busca e reprodução (além das teclas de mídia locais).",
        fields=(
            ConnectorFieldSpec("SPOTIFY_CLIENT_ID", "Client ID", secret=False, placeholder="Spotify Client ID"),
            ConnectorFieldSpec("SPOTIFY_CLIENT_SECRET", "Client Secret", secret=True, placeholder="Spotify Client Secret"),
            ConnectorFieldSpec("SPOTIFY_REDIRECT_URI", "Redirect URI", secret=False, default="http://127.0.0.1:8888/callback"),
        ),
        required_keys=("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"),
    ),
    # ==================== AUTOMAÇÃO & SISTEMA ====================
    ConnectorSpec(
        id="maestri",
        name="Maestri Canvas",
        category="system",
        icon="🎼",
        description="Espelho bidirecional de agentes (.maestri/office_mirror.json) e CLI do Canvas.",
        fields=(
            ConnectorFieldSpec("MAESTRI_APP_PATH", "Caminho Maestri.exe (opcional)", secret=False, placeholder="Autodetectado"),
            ConnectorFieldSpec("MAESTRI_CLI_PATH", "Caminho CLI maestri.exe", secret=False, placeholder="Autodetectado"),
        ),
        required_keys=(),
    ),
    ConnectorSpec(
        id="antigravity",
        name="Antigravity IDE",
        category="system",
        icon="🚀",
        description="Delegação direta de tarefas de código e auto-evolução assistida com briefings prontos.",
        fields=(
            ConnectorFieldSpec("ANTIGRAVITY_APP_PATH", "Caminho Antigravity IDE (opcional)", secret=False, placeholder="Autodetectado"),
        ),
        required_keys=(),
    ),
    ConnectorSpec(
        id="mausbot",
        name="OpenMausBot",
        category="system",
        icon="🖱",
        description="Automação assistida local em 127.0.0.1 protegida por Approval Broker em 2 etapas.",
        fields=(
            ConnectorFieldSpec("MAUSBOT_ENABLED", "Ativo (true|false)", secret=False, default="false"),
            ConnectorFieldSpec("MAUSBOT_API_URL", "Harness URL (Loopback)", secret=False, default="http://127.0.0.1:43110"),
            ConnectorFieldSpec("MAUSBOT_APP_PATH", "Caminho OpenMausBot (opcional)", secret=False, placeholder="Autodetectado"),
        ),
        required_keys=(),
        supports_toggle=True,
    ),
    ConnectorSpec(
        id="openjarvis_core",
        name="OpenJarvis Core (Local-First)",
        category="system",
        icon="⚙",
        description="Conductor DAG local-first, LoopGuard anti-ciclo, TraceStore FTS5 e catálogo SKILL.md.",
        fields=(
            ConnectorFieldSpec("OPENJARVIS_ENABLED", "Ativo (true|false)", secret=False, default="true"),
            ConnectorFieldSpec("OPENJARVIS_LOCAL_ENGINE_URL", "URL Motor Local (Loopback)", secret=False, default="http://127.0.0.1:11434"),
            ConnectorFieldSpec("OPENJARVIS_DEFAULT_PRESET", "Preset (chat-simple|deep-research|code-assistant)", secret=False, default="chat-simple"),
        ),
        required_keys=(),
        supports_toggle=True,
    ),
    ConnectorSpec(
        id="openultron_engine",
        name="OpenUltron Engine (Pilot & PII)",
        category="system",
        icon="🦾",
        description="Pilot UIA-First com Kill-Switch, Escudo PII OWASP LLM02, Rotinas Zero-LLM e OmniRoute/NVIDIA NIM.",
        fields=(
            ConnectorFieldSpec("OPENULTRON_ENABLED", "Ativo (true|false)", secret=False, default="true"),
            ConnectorFieldSpec("OPENULTRON_ALLOW_DESKTOP_INPUT", "Permitir Input Real Pilot (true|false)", secret=False, default="false"),
            ConnectorFieldSpec("OMNIROUTE_URL", "OmniRoute URL (Loopback)", secret=False, default="http://127.0.0.1:20128"),
            ConnectorFieldSpec("NVIDIA_API_KEY", "NVIDIA NIM API Key (opcional)", secret=True, placeholder="nvapi-..."),
        ),
        required_keys=(),
        supports_toggle=True,
    ),
    ConnectorSpec(
        id="external_drive",
        name="HD Externo / Segundo Cérebro",
        category="system",
        icon="💾",
        description="Armazenamento persistente Obsidian Vault + SQLite FTS5 em D:\\JARVIS_KB.",
        fields=(
            ConnectorFieldSpec("EXTERNAL_DRIVE_PATH", "Caminho do Cofre (HD)", secret=False, default="D:/JARVIS_KB"),
            ConnectorFieldSpec("MEMORY_USE_EXTERNAL_DRIVE", "Unificar Memória no HD (true|false)", secret=False, default="true"),
        ),
        required_keys=("EXTERNAL_DRIVE_PATH",),
    ),
)

_CATALOG_BY_ID: dict[str, ConnectorSpec] = {c.id: c for c in CONNECTOR_CATALOG}
_ALLOWED_ENV_KEYS: frozenset[str] = frozenset(
    f.env_key for spec in CONNECTOR_CATALOG for f in spec.fields
)
_ENV_LINE_KEY_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def mask_secret_value(raw: str) -> str:
    """Mascara um segredo mantendo apenas prefixo/sufixo seguros (nunca retorna o valor real)."""
    val = (raw or "").strip()
    if not val:
        return ""
    if len(val) <= 6:
        return "••••••"
    if len(val) <= 12:
        return f"{val[:2]}••••{val[-2:]}"
    return f"{val[:4]}••••••{val[-4:]}"


def _sanitize_env_value(value: str) -> str:
    """Impede injeção de novas linhas ou caracteres de controle no arquivo .env."""
    clean = str(value or "").replace("\r", "").replace("\n", "").strip()
    return clean[:512]


def _tcp_probe(url: str, timeout: float = 0.8) -> bool:
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class ConnectionsManager:
    """Lê status mascarado, grava credenciais com segurança no .env e testa conexões."""

    def __init__(
        self,
        orchestrator: Any,
        env_path: Path | None = None,
        config_path: Path | None = None,
        http_probe: Callable[[str, dict[str, str], float], tuple[int, str]] | None = None,
    ) -> None:
        self._orch = orchestrator
        self._base_dir = Path(orchestrator.config.base_dir).resolve()
        self._env_path = (env_path or (self._base_dir / ".env")).resolve()
        self._config_path = (config_path or (self._base_dir / "config.json")).resolve()
        self._audit: AuditLogger | None = getattr(orchestrator, "audit_logger", None)
        self._http_probe = http_probe or self._default_http_probe
        self._lock = threading.RLock()
        self._logger = logging.getLogger("jarvis.core.connections")

    @staticmethod
    def _default_http_probe(url: str, headers: dict[str, str], timeout: float) -> tuple[int, str]:
        req = Request(url, headers={"User-Agent": user_agent("Connector-Test"), **headers}, method="GET")
        try:
            with urlopen(req, timeout=timeout) as resp:  # noqa: S310
                return int(getattr(resp, "status", 200)), "OK"
        except HTTPError as exc:
            code = int(exc.code)
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
            return code, f"HTTP {code}"
        except (URLError, OSError) as exc:
            return 0, redact_secrets(str(exc))

    def _current_env_map(self) -> dict[str, str]:
        """Lê .env local mesclado com variáveis herdadas do processo sem expor fora desta classe."""
        file_vars = _read_dotenv_file(self._env_path)
        merged = dict(file_vars)
        for k in _ALLOWED_ENV_KEYS:
            if k not in merged and k in os.environ and os.environ[k].strip():
                merged[k] = os.environ[k]
        # Compatibilidade com CEREBRAS_API_KEY (singular)
        if not (merged.get("CEREBRAS_API_KEYS") or "").strip():
            single_cb = (file_vars.get("CEREBRAS_API_KEY") or os.environ.get("CEREBRAS_API_KEY") or "").strip()
            if single_cb:
                merged["CEREBRAS_API_KEYS"] = single_cb
        return merged

    def _update_dotenv_atomic(self, updates: dict[str, str | None]) -> None:
        """Atualiza somente as chaves permitidas no .env preservando comentários e demais chaves reais."""
        with self._lock:
            existing_lines: list[str] = []
            if self._env_path.exists():
                existing_lines = self._env_path.read_text(encoding="utf-8", errors="replace").splitlines()

            remaining = {k: v for k, v in updates.items() if k in _ALLOWED_ENV_KEYS}
            new_lines: list[str] = []
            seen_keys: set[str] = set()

            for line in existing_lines:
                m = _ENV_LINE_KEY_RE.match(line)
                if m and m.group(1) in remaining:
                    key = m.group(1)
                    seen_keys.add(key)
                    new_val = remaining[key]
                    if new_val is None:
                        new_lines.append(f"{key}=")
                    else:
                        new_lines.append(f"{key}={_sanitize_env_value(new_val)}")
                else:
                    new_lines.append(line)

            added = [k for k in remaining if k not in seen_keys]
            if added:
                if new_lines and new_lines[-1].strip():
                    new_lines.append("")
                for key in added:
                    val = remaining[key]
                    new_lines.append(f"{key}={'' if val is None else _sanitize_env_value(val)}")

            self._env_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._env_path.with_name(f"{self._env_path.name}.tmp")
            tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
            tmp.replace(self._env_path)

    def _update_config_json_safe(self, section: str, key: str, value: Any) -> None:
        """Atualiza exclusivamente flags não-secretas no config.json (nunca grava chaves de API lá)."""
        with self._lock:
            if not self._config_path.exists():
                return
            try:
                raw = json.loads(self._config_path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    return
                sec = raw.get(section)
                if not isinstance(sec, dict):
                    sec = {}
                    raw[section] = sec
                sec[key] = value
                tmp = self._config_path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                tmp.replace(self._config_path)
            except (OSError, json.JSONDecodeError) as exc:
                self._logger.debug("Não foi possível atualizar %s.%s no config.json: %s", section, key, exc)

    def _is_spec_connected(self, spec: ConnectorSpec, env_map: dict[str, str]) -> tuple[bool, str]:
        sid = spec.id
        if sid == "ollama":
            url = env_map.get("LOCAL_OLLAMA_BASE_URL") or self._orch.config.llm.local_ollama_base_url
            up = _tcp_probe(url, timeout=0.35)
            return up, f"ONLINE em {url}" if up else f"Offline ({url})"
        if sid == "google":
            google = self._orch.sensors.get("google")
            has_token = bool(google and hasattr(google, "has_active_token") and google.has_active_token())
            has_creds = bool(google and google.is_configured()) or bool(env_map.get("GOOGLE_CREDENTIALS_PATH"))
            if has_token:
                return True, "OAuth autorizado (Drive, Calendar, Gmail)"
            if has_creds:
                return False, "credentials.json detectado — clique em Autorizar OAuth"
            return False, "Aguardando credentials.json"
        if sid == "maestri":
            m = getattr(self._orch, "maestri", None)
            st = m.status_dict() if m else {}
            if st.get("canvas_connected"):
                return True, "Conectado ao Canvas Maestri"
            if st.get("app_installed") or st.get("cli_available"):
                return True, "Instalado localmente (espelho ativo)"
            return False, "Não localizado automaticamente"
        if sid == "antigravity":
            m = getattr(self._orch, "maestri", None)
            st = m.status_dict() if m else {}
            if st.get("antigravity_installed"):
                return True, f"Detectado ({Path(st.get('antigravity_path', '')).name})"
            return False, "Briefings prontos em data/briefings/"
        if sid == "mausbot":
            mb = getattr(self._orch, "mausbot", None)
            st = mb.status_dict() if mb else {}
            if st.get("enabled") and st.get("harness_reachable"):
                return True, f"Harness online ({st.get('api_url')})"
            if st.get("enabled"):
                return True, "Ativado (aguardando Harness local)"
            return False, "Desativado (chave liga/desliga)"
        if sid == "openjarvis_core":
            oj = getattr(self._orch, "openjarvis", None)
            st = oj.status_dict(probe_engines=False) if oj else {}
            if st.get("enabled"):
                eff = st.get("efficiency") or {}
                return True, f"Ativo | Preset={st.get('active_preset')} | SKILL.md={st.get('catalog_skills_count', 0)} | Traces={eff.get('total_traces', 0)}"
            return False, "Desativado (chave liga/desliga)"
        if sid == "openultron_engine":
            ou = getattr(self._orch, "openultron", None)
            st = ou.status_dict(probe_gateway=False) if ou else {}
            if st.get("enabled"):
                mode_txt = "input real" if st.get("allow_desktop_input") else "simulação segura"
                return True, f"Ativo | Pilot ({mode_txt}) | PII OWASP LLM02 | Rotinas={st.get('routines_count', 0)}"
            return False, "Desativado (chave liga/desliga)"
        if sid == "external_drive":
            kb_st = self._orch.knowledge_base.get_status(refresh=True)
            if kb_st.using_external_drive:
                return True, f"HD externo ativo em {kb_st.active_root}"
            return False, f"Fallback local ({kb_st.active_root})"

        # Demais serviços baseados em chaves obrigatórias
        missing = [k for k in spec.required_keys if not (env_map.get(k) or "").strip()]
        if not missing:
            return True, "Credenciais configuradas"
        return False, "Desconectado"

    def list_connections(self) -> list[dict[str, Any]]:
        """Retorna todos os cartões da aba CONEXÕES com valores secretos estritamente mascarados."""
        env_map = self._current_env_map()
        items: list[dict[str, Any]] = []
        for spec in CONNECTOR_CATALOG:
            connected, detail = self._is_spec_connected(spec, env_map)
            fields_out: list[dict[str, Any]] = []
            for f in spec.fields:
                raw_val = (env_map.get(f.env_key) or "").strip()
                fields_out.append(
                    {
                        "env_key": f.env_key,
                        "label": f.label,
                        "secret": f.secret,
                        "placeholder": f.placeholder,
                        "default": f.default,
                        "has_value": bool(raw_val),
                        # NUNCA retorna segredo em texto plano — apenas máscara!
                        "display_value": mask_secret_value(raw_val) if f.secret else (raw_val or f.default),
                    }
                )
            items.append(
                {
                    "id": spec.id,
                    "name": spec.name,
                    "category": spec.category,
                    "icon": spec.icon,
                    "description": spec.description,
                    "connected": connected,
                    "status_label": "Conectado" if connected else "Desconectado",
                    "status_detail": detail,
                    "supports_oauth": spec.supports_oauth,
                    "supports_toggle": spec.supports_toggle,
                    "fields": fields_out,
                }
            )
        return items

    def save_connection(
        self,
        service_id: str,
        values: dict[str, Any],
        *,
        user_id: str = "hud_user",
        channel: str = "hud",
    ) -> dict[str, Any]:
        """Grava com segurança os campos de um conector no .env preservando todas as demais chaves."""
        spec = _CATALOG_BY_ID.get((service_id or "").strip().lower())
        if spec is None:
            return {"ok": False, "error": f"Serviço '{service_id}' desconhecido."}
        if not isinstance(values, dict):
            return {"ok": False, "error": "Payload 'values' inválido."}

        allowed_for_spec = {f.env_key: f for f in spec.fields}
        updates: dict[str, str | None] = {}
        updated_keys: list[str] = []

        for key, raw_val in values.items():
            if key not in allowed_for_spec:
                continue
            field_spec = allowed_for_spec[key]
            clean_val = _sanitize_env_value(str(raw_val or ""))
            # Se campo secreto veio vazio ou mascarado (••••), preserva valor atual no .env
            if field_spec.secret and (not clean_val or "••••" in clean_val):
                continue
            # Valida loopback estrito para serviços locais (Fortress Guard)
            if key in {"MAUSBOT_API_URL", "OPENJARVIS_LOCAL_ENGINE_URL", "OMNIROUTE_URL"} and clean_val:
                host = (urlparse(clean_val).hostname or "").lower()
                if host not in {"127.0.0.1", "localhost", "::1"}:
                    return {"ok": False, "error": f"Segurança Fortress: {key} só permite loopback (127.0.0.1 / localhost)."}
            updates[key] = clean_val
            updated_keys.append(key)

        if not updates:
            return {"ok": False, "error": "Nenhum campo novo informado para salvar."}

        self._update_dotenv_atomic(updates)

        # Sincroniza toggle não-secreto do OpenMausBot em runtime e config.json
        if spec.id == "mausbot" and "MAUSBOT_ENABLED" in updates:
            en_flag = str(updates["MAUSBOT_ENABLED"]).lower() in {"1", "true", "yes", "sim", "on"}
            mb = getattr(self._orch, "mausbot", None)
            if mb is not None:
                mb.set_enabled(en_flag, user_id=user_id, channel=channel)
            self._update_config_json_safe("mausbot", "enabled", en_flag)

        if spec.id == "openjarvis_core":
            oj = getattr(self._orch, "openjarvis", None)
            if "OPENJARVIS_ENABLED" in updates:
                en_flag = str(updates["OPENJARVIS_ENABLED"]).lower() in {"1", "true", "yes", "sim", "on"}
                if oj is not None:
                    oj.set_enabled(en_flag, user_id=user_id, channel=channel)
                self._update_config_json_safe("openjarvis", "enabled", en_flag)
            if "OPENJARVIS_DEFAULT_PRESET" in updates and updates["OPENJARVIS_DEFAULT_PRESET"]:
                preset = str(updates["OPENJARVIS_DEFAULT_PRESET"]).strip().lower()
                if oj is not None:
                    oj.set_preset(preset, user_id=user_id, channel=channel)
                self._update_config_json_safe("openjarvis", "default_preset", preset)

        if spec.id == "openultron_engine":
            ou = getattr(self._orch, "openultron", None)
            if "OPENULTRON_ENABLED" in updates:
                en_flag = str(updates["OPENULTRON_ENABLED"]).lower() in {"1", "true", "yes", "sim", "on"}
                if ou is not None:
                    ou.set_enabled(en_flag, user_id=user_id, channel=channel)
                self._update_config_json_safe("openultron", "enabled", en_flag)
            if "OPENULTRON_ALLOW_DESKTOP_INPUT" in updates:
                inp_flag = str(updates["OPENULTRON_ALLOW_DESKTOP_INPUT"]).lower() in {"1", "true", "yes", "sim", "on"}
                self._update_config_json_safe("openultron", "allow_desktop_input", inp_flag)

        if self._audit is not None:
            self._audit.record(
                action="connection_save",
                target=spec.id,
                status="success",
                details=f"Campos atualizados: {', '.join(updated_keys)}",
                user_id=user_id,
                channel=channel,
            )

        updated_card = next((c for c in self.list_connections() if c["id"] == spec.id), None)
        return {
            "ok": True,
            "service_id": spec.id,
            "updated_keys": updated_keys,
            "message": f"Conexão '{spec.name}' salva com segurança no .env ({len(updated_keys)} campo(s)).",
            "connection": updated_card,
        }

    def disconnect_connection(
        self,
        service_id: str,
        *,
        user_id: str = "hud_user",
        channel: str = "hud",
    ) -> dict[str, Any]:
        """Desconecta um serviço limpando suas chaves secretas no .env (ou desativando toggle)."""
        spec = _CATALOG_BY_ID.get((service_id or "").strip().lower())
        if spec is None:
            return {"ok": False, "error": f"Serviço '{service_id}' desconhecido."}

        updates: dict[str, str | None] = {}
        if spec.id == "mausbot":
            updates["MAUSBOT_ENABLED"] = "false"
            mb = getattr(self._orch, "mausbot", None)
            if mb is not None:
                mb.set_enabled(False, user_id=user_id, channel=channel)
            self._update_config_json_safe("mausbot", "enabled", False)
        elif spec.id == "openjarvis_core":
            updates["OPENJARVIS_ENABLED"] = "false"
            oj = getattr(self._orch, "openjarvis", None)
            if oj is not None:
                oj.set_enabled(False, user_id=user_id, channel=channel)
            self._update_config_json_safe("openjarvis", "enabled", False)
        elif spec.id == "openultron_engine":
            updates["OPENULTRON_ENABLED"] = "false"
            updates["NVIDIA_API_KEY"] = None
            ou = getattr(self._orch, "openultron", None)
            if ou is not None:
                ou.set_enabled(False, user_id=user_id, channel=channel)
            self._update_config_json_safe("openultron", "enabled", False)
        else:
            for f in spec.fields:
                if f.secret or f.env_key in spec.required_keys:
                    updates[f.env_key] = None

        if updates:
            self._update_dotenv_atomic(updates)

        if self._audit is not None:
            self._audit.record(
                action="connection_disconnect",
                target=spec.id,
                status="success",
                details=f"Conexão '{spec.id}' desconectada pelo usuário.",
                user_id=user_id,
                channel=channel,
            )

        updated_card = next((c for c in self.list_connections() if c["id"] == spec.id), None)
        return {
            "ok": True,
            "service_id": spec.id,
            "message": f"Conexão '{spec.name}' desconectada com segurança.",
            "connection": updated_card,
        }

    def test_connection(self, service_id: str) -> dict[str, Any]:
        """Valida a conexão de um serviço com feedback imediato e sem expor credenciais."""
        spec = _CATALOG_BY_ID.get((service_id or "").strip().lower())
        if spec is None:
            return {"ok": False, "message": f"Serviço '{service_id}' desconhecido."}

        env_map = self._current_env_map()
        sid = spec.id

        # Testes locais sem rede externa
        if sid == "ollama":
            url = env_map.get("LOCAL_OLLAMA_BASE_URL") or self._orch.config.llm.local_ollama_base_url
            up = _tcp_probe(url, timeout=0.8)
            return {
                "ok": up,
                "service_id": sid,
                "message": f"Ollama local ONLINE em {url}." if up else f"Ollama local não respondeu em {url}. Inicie o Ollama ou rode `docker compose --profile local-llm up -d`.",
            }
        if sid == "mausbot":
            url = env_map.get("MAUSBOT_API_URL") or "http://127.0.0.1:43110"
            up = _tcp_probe(url, timeout=0.6)
            return {
                "ok": up,
                "service_id": sid,
                "message": f"OpenMausBot Harness ONLINE em {url}." if up else f"Harness OpenMausBot offline em {url} (ative e inicie o app local).",
            }
        if sid == "openjarvis_core":
            oj = getattr(self._orch, "openjarvis", None)
            if oj is None:
                return {"ok": False, "service_id": sid, "message": "Adaptador OpenJarvis Core indisponível."}
            st = oj.status_dict(probe_engines=True)
            online = ", ".join(st["online_local_engines"]) or "nenhum local online (fallback rápido ativo)"
            return {
                "ok": bool(st["enabled"]),
                "service_id": sid,
                "message": (
                    f"OpenJarvis Core {'ATIVADO' if st['enabled'] else 'DESATIVADO'} | "
                    f"Preset={st['active_preset']} | SKILL.md={st['catalog_skills_count']} | Motores 127.0.0.1: {online}."
                ),
            }
        if sid == "openultron_engine":
            ou = getattr(self._orch, "openultron", None)
            if ou is None:
                return {"ok": False, "service_id": sid, "message": "Adaptador OpenUltron Engine indisponível."}
            st = ou.status_dict(probe_gateway=True)
            nv_key = (env_map.get("NVIDIA_API_KEY") or "").split(",")[0].strip()
            nv_txt = "standby"
            nv_ok = True
            if nv_key:
                nv_base = getattr(self._orch.config.llm, "nvidia_base_url", "https://integrate.api.nvidia.com/v1").rstrip("/")
                status_nv, info_nv = self._http_probe(f"{nv_base}/models", {"Authorization": f"Bearer {nv_key}"}, 5.0)
                nv_ok = 200 <= status_nv < 300
                nv_txt = f"OK (HTTP {status_nv})" if nv_ok else f"falhou ({info_nv})"
            return {
                "ok": bool(st["enabled"]) and nv_ok,
                "service_id": sid,
                "message": (
                    f"OpenUltron Engine {'ATIVADO' if st['enabled'] else 'DESATIVADO'} | "
                    f"Escudo PII OWASP LLM02={'OK' if st['privacy_scrubber_enabled'] else 'off'} | "
                    f"Rotinas={st['routines_count']} | OmniRoute={'ONLINE' if st['omniroute_online'] else 'standby'} | "
                    f"NVIDIA NIM={nv_txt}."
                ),
            }
        if sid == "whatsapp":
            url = (env_map.get("WHATSAPP_API_URL") or "").strip()
            if not url:
                return {"ok": False, "service_id": sid, "message": "Defina WHATSAPP_API_URL para testar a Evolution/Cloud API."}
            up = _tcp_probe(url, timeout=0.9)
            return {
                "ok": up,
                "service_id": sid,
                "message": f"Endpoint WhatsApp acessível em {url}." if up else f"Endpoint WhatsApp inacessível em {url}.",
            }
        if sid == "external_drive":
            raw_path = (env_map.get("EXTERNAL_DRIVE_PATH") or "D:/JARVIS_KB").strip()
            p = Path(os.path.expandvars(os.path.expanduser(raw_path)))
            exists = p.exists() or p.parent.exists()
            return {
                "ok": exists,
                "service_id": sid,
                "message": f"Unidade/pasta acessível: {p}." if exists else f"Unidade não detectada ({p}); fallback local protegido ativo.",
            }
        if sid == "google":
            google = self._orch.sensors.get("google")
            if google is None:
                return {"ok": False, "service_id": sid, "message": "Adaptador Google indisponível."}
            authorized = bool(hasattr(google, "has_active_token") and google.has_active_token())
            return {
                "ok": authorized,
                "service_id": sid,
                "message": google.status_summary(),
            }
        if sid in {"maestri", "antigravity"}:
            connected, detail = self._is_spec_connected(spec, env_map)
            return {"ok": connected, "service_id": sid, "message": f"{spec.name}: {detail}"}

        # Verifica presença das chaves obrigatórias antes de testar API
        missing = [k for k in spec.required_keys if not (env_map.get(k) or "").strip()]
        if missing:
            return {
                "ok": False,
                "service_id": sid,
                "message": f"Faltam credenciais para {spec.name}: {', '.join(missing)}.",
            }

        # Probes HTTP autenticados leves (somente leitura)
        first_key = lambda k: (env_map.get(k) or "").split(",")[0].strip()  # noqa: E731
        probe_map: dict[str, tuple[str, dict[str, str]]] = {
            "groq": ("https://api.groq.com/openai/v1/models", {"Authorization": f"Bearer {first_key('GROQ_API_KEYS')}"}),
            "openai": ("https://api.openai.com/v1/models", {"Authorization": f"Bearer {first_key('OPENAI_API_KEY')}"}),
            "openrouter": ("https://openrouter.ai/api/v1/models", {"Authorization": f"Bearer {first_key('OPENROUTER_API_KEYS')}"}),
            "cerebras": ("https://api.cerebras.ai/v1/models", {"Authorization": f"Bearer {first_key('CEREBRAS_API_KEYS')}"}),
            "gemini": ("https://generativelanguage.googleapis.com/v1beta/models", {"x-goog-api-key": first_key("GEMINI_API_KEYS")}),
            "claude": ("https://api.anthropic.com/v1/models", {"x-api-key": first_key("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"}),
            "github": ("https://api.github.com/user", {"Authorization": f"Bearer {first_key('GITHUB_TOKEN')}", "Accept": "application/vnd.github+json"}),
            "notion": ("https://api.notion.com/v1/users/me", {"Authorization": f"Bearer {first_key('NOTION_API_KEY')}", "Notion-Version": "2022-06-28"}),
            "elevenlabs": ("https://api.elevenlabs.io/v1/user", {"xi-api-key": first_key("ELEVENLABS_API_KEY")}),
        }
        if sid in probe_map:
            url, hdrs = probe_map[sid]
            status, info = self._http_probe(url, hdrs, 5.0)
            ok = 200 <= status < 300
            return {
                "ok": ok,
                "service_id": sid,
                "http_status": status,
                "message": (
                    f"{spec.name} validado com sucesso (HTTP {status})."
                    if ok
                    else f"{spec.name} recusou/falhou na validação ({info}). Verifique a chave salva."
                ),
            }

        if sid == "telegram":
            tok = first_key("TELEGRAM_BOT_TOKEN")
            status, info = self._http_probe(f"https://api.telegram.org/bot{tok}/getMe", {}, 5.0)
            ok = 200 <= status < 300
            return {
                "ok": ok,
                "service_id": sid,
                "message": "Telegram Bot validado com sucesso!" if ok else f"Telegram recusou o token ({info}).",
            }

        # Email / Spotify / Fish Audio: credenciais estruturalmente presentes
        return {
            "ok": True,
            "service_id": sid,
            "message": f"{spec.name}: credenciais configuradas no .env e prontas para uso.",
        }
