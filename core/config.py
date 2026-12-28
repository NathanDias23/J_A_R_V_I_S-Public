"""Carregamento seguro e tipado de configurações (.env + config.json)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from core.models import AppEntry, RoutineEntry
from core.version import VERSION_TAG

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


@lru_cache(maxsize=4)
def _load_canonical_config_json(path_str: str = "") -> dict[str, Any]:
    """Lê o config.json canônico do repositório (fonte única dos IDs de modelo padrão)."""
    target = Path(path_str) if path_str else _DEFAULT_CONFIG_PATH
    if not target.exists() or not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def get_default_model_id(section: str, key: str, *, config_path: Path | None = None) -> str:
    """Retorna um ID de modelo padrão diretamente do config.json (zero IDs hardcoded no código)."""
    raw = _load_canonical_config_json(str(config_path) if config_path is not None else "")
    sec = raw.get(section)
    if isinstance(sec, dict):
        val = sec.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _read_dotenv_file(env_path: Path) -> dict[str, str]:
    """Lê pares CHAVE=VALOR de um arquivo .env sem mutar o ambiente global do processo.

    Usa python-dotenv (`dotenv_values`) quando instalado; caso contrário, utiliza
    parser nativo compatível com comentários (#) e aspas simples/duplas.
    """
    if not env_path.exists() or not env_path.is_file():
        return {}

    try:
        from dotenv import dotenv_values  # type: ignore[import-not-found]

        return {str(k): str(v) for k, v in dotenv_values(env_path).items() if k and v is not None}
    except ImportError:
        pass

    parsed: dict[str, str] = {}
    try:
        content = env_path.read_text(encoding="utf-8")
    except OSError:
        return parsed

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        parsed[key] = value
    return parsed


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    lowered = str(value).strip().lower()
    if lowered in {"1", "true", "yes", "sim", "on"}:
        return True
    if lowered in {"0", "false", "no", "nao", "não", "off"}:
        return False
    return default


def _parse_csv_list(raw: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple)):
        items = [str(item).strip() for item in raw if str(item).strip()]
    else:
        items = [part.strip() for part in str(raw).split(",") if part.strip()]
    # Preserva ordem eliminando duplicatas exatas
    seen: set[str] = set()
    unique: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return tuple(unique)


def _expand_path(raw_path: str, base_dir: Path) -> Path:
    """Expande variáveis de ambiente e `~`, resolvendo caminhos relativos ao projeto."""
    expanded = os.path.expandvars(os.path.expanduser(raw_path.strip()))
    candidate = Path(expanded)
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    return candidate.resolve()


@dataclass(frozen=True)
class AssistantConfig:
    name: str = "JARVIS"
    user_title: str = "Senhor"
    wake_word: str = "jarvis"
    require_wake_word_in_terminal: bool = False
    language: str = "pt-BR"
    tone: str = "calmo, inteligente, objetivo, leal e prestativo"
    greeting: str = "JARVIS online. Todos os sistemas operacionais, Senhor. À disposição."
    system_prompt: str = (
        "Você é JARVIS, um assistente pessoal calmo, inteligente, objetivo e leal. "
        "Trate o usuário como '{user_title}'. Responda em português do Brasil sem enrolação."
    )


@dataclass(frozen=True)
class LLMConfig:
    provider: str = "groq"
    provider_order: tuple[str, ...] = ("groq", "gemini", "nvidia", "claude", "openai", "openrouter", "cerebras", "ollama")
    model: str = field(default_factory=lambda: get_default_model_id("llm", "model"))
    fast_model: str = field(default_factory=lambda: get_default_model_id("llm", "fast_model"))
    fast_routing_enabled: bool = True
    thinking_enabled_by_default: bool = False
    concise_max_tokens: int = 420
    streaming_enabled: bool = True
    base_url: str = "https://api.groq.com/openai/v1"
    groq_api_keys: tuple[str, ...] = ()
    groq_vision_model: str = field(default_factory=lambda: get_default_model_id("llm", "groq_vision_model"))
    gemini_api_keys: tuple[str, ...] = ()
    gemini_model: str = field(default_factory=lambda: get_default_model_id("llm", "gemini_model"))
    gemini_deep_model: str = field(default_factory=lambda: get_default_model_id("llm", "gemini_deep_model"))
    claude_api_keys: tuple[str, ...] = ()
    claude_model: str = field(default_factory=lambda: get_default_model_id("llm", "claude_model"))
    claude_base_url: str = "https://api.anthropic.com/v1"
    openai_api_keys: tuple[str, ...] = ()
    openai_model: str = field(default_factory=lambda: get_default_model_id("llm", "openai_model"))
    openai_base_url: str = "https://api.openai.com/v1"
    openrouter_api_keys: tuple[str, ...] = ()
    openrouter_model: str = field(default_factory=lambda: get_default_model_id("llm", "openrouter_model"))
    openrouter_vision_model: str = field(default_factory=lambda: get_default_model_id("llm", "openrouter_vision_model"))
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    cerebras_api_keys: tuple[str, ...] = ()
    cerebras_model: str = field(default_factory=lambda: get_default_model_id("llm", "cerebras_model"))
    cerebras_base_url: str = "https://api.cerebras.ai/v1"
    nvidia_api_keys: tuple[str, ...] = ()
    nvidia_model: str = field(default_factory=lambda: get_default_model_id("llm", "nvidia_model") or get_default_model_id("openultron", "nvidia_model"))
    nvidia_base_url: str = "https://integrate.api.nvidia.com/v1"
    ollama_enabled: bool = False
    ollama_api_keys: tuple[str, ...] = ()
    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    ollama_model: str = field(default_factory=lambda: get_default_model_id("llm", "ollama_model"))
    local_first_mode: str = "auto"  # off | auto | eco | local_first | local_only
    local_ollama_base_url: str = "http://127.0.0.1:11434/v1"
    local_ollama_model: str = field(default_factory=lambda: get_default_model_id("llm", "local_ollama_model"))
    generic_api_key: str = ""
    temperature: float = 0.35
    max_tokens: int = 2048
    timeout_seconds: int = 16
    key_cooldown_seconds: int = 60


@dataclass(frozen=True)
class UIConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    title: str = "J.A.R.V.I.S. // Neural HUD"
    custom_face_path: str = ""
    open_browser_on_start: bool = True


@dataclass(frozen=True)
class PCControlConfig:
    apps: dict[str, AppEntry] = field(default_factory=dict)
    app_search_paths: tuple[Path, ...] = ()
    allowed_directories: dict[str, Path] = field(default_factory=dict)
    blocked_file_extensions: tuple[str, ...] = ()
    blocked_file_names: tuple[str, ...] = (".env", ".env.local", ".env.production", "id_rsa", "id_ed25519")
    protected_processes: tuple[str, ...] = ()
    confirmation_required_actions: tuple[str, ...] = ()
    approved_routines: dict[str, RoutineEntry] = field(default_factory=dict)
    safe_temp_directories: tuple[Path, ...] = ()
    temp_cleanup_min_age_hours: int = 24
    execution_mode: str = "safe"  # "direct" (autonomia imediata) | "safe" (confirmação em 2 etapas)
    full_filesystem_access: bool = False
    protected_system_paths: tuple[Path, ...] = ()


@dataclass(frozen=True)
class KnowledgeBaseConfig:
    external_drive_path: Path | None = None
    database_filename: str = "jarvis_knowledge.db"
    notes_folder: str = "study_notes"
    snapshots_folder: str = "snapshots"
    docs_folder: str = "generated_docs"
    fallback_dir: Path = Path("data/knowledge_fallback")
    obsidian_compatible: bool = True
    auto_save_research: bool = False


@dataclass(frozen=True)
class MemoryConfig:
    short_term_limit: int = 20
    database_path: Path = Path("data/jarvis_memory.db")
    database_filename: str = "jarvis_memory.db"
    use_external_drive: bool = True


@dataclass(frozen=True)
class SensorsConfig:
    default_city: str = "São Paulo"
    default_region: str = "SP"
    default_country: str = "Brasil"
    default_lat: float = -23.5505
    default_lon: float = -46.6333
    http_timeout_seconds: int = 8
    currency_pairs: tuple[str, ...] = ("USD-BRL", "EUR-BRL", "BTC-BRL")


@dataclass(frozen=True)
class GodsEyeConfig:
    enabled: bool = True
    focus_city: str = "São Paulo"
    focus_region: str = "SP"
    focus_country: str = "Brasil"
    focus_lat: float = -23.5505
    focus_lon: float = -46.6333
    default_layers: tuple[str, ...] = ("weather_events", "market", "news_intel", "space_infra")
    market_indices: tuple[dict[str, str], ...] = (
        {"symbol": "^BVSP", "label": "Ibovespa", "region": "BR"},
        {"symbol": "^GSPC", "label": "S&P 500", "region": "US"},
        {"symbol": "^IXIC", "label": "Nasdaq", "region": "US"},
    )
    watchlist: tuple[dict[str, str], ...] = (
        {"symbol": "PETR4.SA", "label": "Petrobras", "region": "BR"},
        {"symbol": "VALE3.SA", "label": "Vale", "region": "BR"},
        {"symbol": "AAPL", "label": "Apple", "region": "US"},
        {"symbol": "NVDA", "label": "NVIDIA", "region": "US"},
    )
    news_topics: tuple[str, ...] = ("Brasil economia", "tecnologia inteligencia artificial")
    cache_ttl_seconds: int = 120


@dataclass(frozen=True)
class VoiceConfig:
    mode: str = "text"
    tts_engine: str = "none"
    stt_engine: str = "none"
    rate: int = 175
    volume: float = 0.9
    whisper_local_model: str = field(default_factory=lambda: get_default_model_id("voice", "whisper_local_model"))
    whisper_groq_model: str = field(default_factory=lambda: get_default_model_id("voice", "whisper_groq_model"))
    edge_tts_voice: str = field(default_factory=lambda: get_default_model_id("voice", "edge_tts_voice"))
    edge_tts_rate: str = "-4%"
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""
    elevenlabs_model_id: str = field(default_factory=lambda: get_default_model_id("voice", "elevenlabs_model_id"))
    fish_audio_api_key: str = ""
    fish_audio_voice_id: str = ""
    double_clap_enabled: bool = True
    double_clap_sensitivity: float = 0.65
    double_clap_min_gap_ms: int = 180
    double_clap_max_gap_ms: int = 650
    double_clap_cooldown_seconds: float = 2.5
    double_clap_greeting: str = "Pois não, Senhor."
    post_speech_cooldown_ms: int = 650
    wake_word_listener_enabled: bool = False
    trigger_mode: str = "strict_wake"  # strict_wake | push_to_talk
    wake_min_confidence: float = 0.65
    mic_device_index: int | None = None


@dataclass(frozen=True)
class Gesture3DConfig:
    enabled: bool = False  # Desligado por padrão para zero peso no boot sem câmera/SDK
    camera_index: int = 0
    fps_limit: int = 15
    sensitivity: float = 0.7


@dataclass(frozen=True)
class BusinessConfig:
    default_currency: str = "BRL"
    affiliate_niches: tuple[str, ...] = ("tecnologia", "inteligencia artificial", "produtividade")
    auto_open_delivered_artifacts: bool = True


@dataclass(frozen=True)
class DaemonConfig:
    autostart_on_boot: bool = False
    native_window_on_start: bool = True
    system_tray_enabled: bool = True
    proactive_briefing_on_greeting: bool = True
    polyglot_dir: Path = Path("modules/polyglot")


@dataclass(frozen=True)
class IntegrationsConfig:
    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_redirect_uri: str = "http://127.0.0.1:8888/callback"
    google_credentials_path: str = ""
    google_token_path: str = ""
    google_calendar_id: str = "primary"
    telegram_bot_token: str = ""
    telegram_allowed_chat_ids: tuple[str, ...] = ()
    email_imap_host: str = ""
    email_imap_port: int = 993
    email_smtp_host: str = ""
    email_smtp_port: int = 587
    email_address: str = ""
    email_password: str = ""
    whatsapp_mode: str = "web"  # web | evolution | cloud_api
    whatsapp_api_url: str = ""
    whatsapp_api_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_instance: str = "jarvis"
    maestri_cli_path: str = ""
    maestri_app_path: str = ""
    github_token: str = ""
    notion_token: str = ""
    llm_provider: str = ""
    llm_api_key: str = ""


@dataclass(frozen=True)
class MausBotSettings:
    enabled: bool = False
    api_url: str = "http://127.0.0.1:43110"
    app_path: str = ""
    require_confirmation: bool = True
    allow_desktop_input: bool = False
    timeout_seconds: int = 12


@dataclass(frozen=True)
class BibleConfig:
    default_translation: str = "nvi"
    api_token: str = ""
    cache_in_external_drive: bool = True


@dataclass(frozen=True)
class CyberLabConfig:
    enabled: bool = True
    wsl_distro: str = ""
    strict_localhost_only: bool = True
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost", "::1")


@dataclass(frozen=True)
class OpenJarvisSettings:
    enabled: bool = True
    local_engine_url: str = "http://127.0.0.1:11434"
    default_preset: str = "chat-simple"
    trace_store_enabled: bool = True
    loop_guard_max_identical: int = 3
    loop_guard_poll_budget: int = 5
    skills_dir: str = "skills/openjarvis"


@dataclass(frozen=True)
class OpenUltronSettings:
    enabled: bool = True
    pilot_require_confirmation: bool = True
    allow_desktop_input: bool = False
    pilot_max_rounds: int = 8
    pilot_idle_timeout_seconds: int = 300
    privacy_scrubber_enabled: bool = True
    omniroute_url: str = "http://127.0.0.1:20128"
    nvidia_api_key: str = ""
    nvidia_model: str = field(default_factory=lambda: get_default_model_id("openultron", "nvidia_model") or get_default_model_id("llm", "nvidia_model"))


@dataclass(frozen=True)
class JarvisConfig:
    base_dir: Path
    data_dir: Path
    logs_dir: Path
    log_level: str
    environment: str
    assistant: AssistantConfig
    llm: LLMConfig
    ui: UIConfig
    pc_control: PCControlConfig
    knowledge_base: KnowledgeBaseConfig
    memory: MemoryConfig
    sensors: SensorsConfig
    gods_eye: GodsEyeConfig
    voice: VoiceConfig
    integrations: IntegrationsConfig
    daemon: DaemonConfig = field(default_factory=DaemonConfig)
    gesture_3d: Gesture3DConfig = field(default_factory=Gesture3DConfig)
    business: BusinessConfig = field(default_factory=BusinessConfig)
    mausbot: MausBotSettings = field(default_factory=MausBotSettings)
    bible: BibleConfig = field(default_factory=BibleConfig)
    cyber_lab: CyberLabConfig = field(default_factory=CyberLabConfig)
    openjarvis: OpenJarvisSettings = field(default_factory=OpenJarvisSettings)
    openultron: OpenUltronSettings = field(default_factory=OpenUltronSettings)


def load_config(
    config_path: str | Path | None = None,
    env_path: str | Path | None = None,
    base_dir: str | Path | None = None,
) -> JarvisConfig:
    """Carrega e valida a configuração completa do JARVIS a partir de .env e config.json."""
    resolved_base = Path(base_dir).resolve() if base_dir else Path(__file__).resolve().parent.parent
    resolved_env = Path(env_path) if env_path else resolved_base / ".env"
    resolved_config = Path(config_path) if config_path else resolved_base / "config.json"

    dotenv_vars = _read_dotenv_file(resolved_env)
    env_map: dict[str, str] = {**dotenv_vars, **os.environ}

    def getenv(key: str, default: str | None = None) -> str | None:
        return env_map.get(key, default)

    raw_cfg: dict[str, Any] = {}
    if resolved_config.exists():
        raw_cfg = json.loads(resolved_config.read_text(encoding="utf-8"))

    data_dir_raw = getenv("LOCAL_DATA_DIR", "./data") or "./data"
    data_dir = _expand_path(data_dir_raw, resolved_base)
    logs_dir = data_dir / "logs"

    # Assistant section
    assistant_raw = raw_cfg.get("assistant", {})
    persona_raw = assistant_raw.get("persona", {})
    user_title = (getenv("JARVIS_USER_TITLE") or assistant_raw.get("user_title", "Senhor")).strip() or "Senhor"
    default_greeting = f"JARVIS {VERSION_TAG} online. Todos os sistemas operacionais, {user_title}. À disposição."
    raw_greeting = str(persona_raw.get("greeting", default_greeting))
    greeting = raw_greeting.replace("{user_title}", user_title).replace("{version}", VERSION_TAG)

    assistant = AssistantConfig(
        name=(getenv("JARVIS_NAME") or assistant_raw.get("name", "JARVIS")).strip() or "JARVIS",
        user_title=user_title,
        wake_word=(getenv("JARVIS_WAKE_WORD") or assistant_raw.get("wake_word", "jarvis")).strip().lower()
        or "jarvis",
        require_wake_word_in_terminal=_parse_bool(
            getenv("JARVIS_REQUIRE_WAKE_WORD"),
            bool(assistant_raw.get("require_wake_word_in_terminal", False)),
        ),
        language=str(assistant_raw.get("language", "pt-BR")),
        tone=str(persona_raw.get("tone", "calmo, inteligente, objetivo, leal e prestativo")),
        greeting=greeting,
        system_prompt=str(
            persona_raw.get(
                "system_prompt",
                AssistantConfig.system_prompt,
            )
        )
        .replace("{user_title}", user_title)
        .replace("{version}", VERSION_TAG),
    )

    # LLM section (Pool multi-provedor com rotação automática de chaves: Groq, Gemini, OpenRouter, Cerebras, Ollama)
    llm_raw = raw_cfg.get("llm", {})
    env_groq_keys = _parse_csv_list(getenv("GROQ_API_KEYS"))
    cfg_groq_keys = _parse_csv_list(llm_raw.get("groq_api_keys"))
    combined_groq_keys = _parse_csv_list(list(env_groq_keys) + list(cfg_groq_keys))

    env_gemini_keys = _parse_csv_list(getenv("GEMINI_API_KEYS") or getenv("GOOGLE_AI_API_KEYS"))
    cfg_gemini_keys = _parse_csv_list(llm_raw.get("gemini_api_keys"))
    combined_gemini_keys = _parse_csv_list(list(env_gemini_keys) + list(cfg_gemini_keys))

    env_claude_keys = _parse_csv_list(getenv("ANTHROPIC_API_KEYS") or getenv("ANTHROPIC_API_KEY") or getenv("CLAUDE_API_KEYS"))
    cfg_claude_keys = _parse_csv_list(llm_raw.get("claude_api_keys"))
    combined_claude_keys = _parse_csv_list(list(env_claude_keys) + list(cfg_claude_keys))

    env_openai_keys = _parse_csv_list(getenv("OPENAI_API_KEYS") or getenv("OPENAI_API_KEY"))
    cfg_openai_keys = _parse_csv_list(llm_raw.get("openai_api_keys"))
    combined_openai_keys = _parse_csv_list(list(env_openai_keys) + list(cfg_openai_keys))

    env_or_keys = _parse_csv_list(getenv("OPENROUTER_API_KEYS"))
    cfg_or_keys = _parse_csv_list(llm_raw.get("openrouter_api_keys"))
    combined_or_keys = _parse_csv_list(list(env_or_keys) + list(cfg_or_keys))

    env_cerebras_keys = _parse_csv_list(getenv("CEREBRAS_API_KEYS") or getenv("CEREBRAS_API_KEY"))
    cfg_cerebras_keys = _parse_csv_list(llm_raw.get("cerebras_api_keys"))
    combined_cerebras_keys = _parse_csv_list(list(env_cerebras_keys) + list(cfg_cerebras_keys))

    env_nvidia_keys = _parse_csv_list(getenv("NVIDIA_API_KEYS") or getenv("NVIDIA_API_KEY"))
    cfg_nvidia_keys = _parse_csv_list(llm_raw.get("nvidia_api_keys"))
    combined_nvidia_keys = _parse_csv_list(list(env_nvidia_keys) + list(cfg_nvidia_keys))

    env_ollama_keys = _parse_csv_list(getenv("OLLAMA_API_KEYS") or getenv("OLLAMA_API_KEY"))
    cfg_ollama_keys = _parse_csv_list(llm_raw.get("ollama_api_keys"))
    combined_ollama_keys = _parse_csv_list(list(env_ollama_keys) + list(cfg_ollama_keys))

    raw_ollama_enabled = getenv("OLLAMA_ENABLED")
    if raw_ollama_enabled is not None and raw_ollama_enabled.strip() != "":
        ollama_enabled = _parse_bool(raw_ollama_enabled, False)
    else:
        ollama_enabled = bool(llm_raw.get("ollama_enabled", False)) or bool(combined_ollama_keys)
    default_ollama_url = "https://ollama.com/v1" if combined_ollama_keys else "http://127.0.0.1:11434/v1"
    ollama_base_url = (
        getenv("OLLAMA_BASE_URL") or str(llm_raw.get("ollama_base_url") or default_ollama_url)
    ).strip().rstrip("/")
    ollama_model = (
        getenv("OLLAMA_MODEL") or str(llm_raw.get("ollama_model") or get_default_model_id("llm", "ollama_model"))
    ).strip()
    local_first_mode = (
        getenv("LLM_LOCAL_FIRST_MODE")
        or getenv("LOCAL_FIRST_MODE")
        or getenv("LLM_ROUTING_MODE")
        or str(llm_raw.get("local_first_mode", "auto"))
    ).strip().lower()
    if local_first_mode not in {"off", "auto", "eco", "local_first", "local_only"}:
        local_first_mode = "auto"
    local_ollama_base_url = (
        getenv("LOCAL_OLLAMA_BASE_URL")
        or str(llm_raw.get("local_ollama_base_url", "http://127.0.0.1:11434/v1"))
    ).strip().rstrip("/")
    if local_ollama_base_url and not local_ollama_base_url.endswith("/v1"):
        local_ollama_base_url = f"{local_ollama_base_url}/v1"
    local_ollama_model = (
        getenv("LOCAL_OLLAMA_MODEL")
        or str(llm_raw.get("local_ollama_model") or get_default_model_id("llm", "local_ollama_model"))
    ).strip()
    order_raw = getenv("LLM_PROVIDER_ORDER")
    provider_order = _parse_csv_list(
        order_raw
        if order_raw
        else llm_raw.get("provider_order", ["groq", "gemini", "nvidia", "claude", "openai", "openrouter", "cerebras", "ollama"])
    ) or ("groq", "gemini", "nvidia", "claude", "openai", "openrouter", "cerebras", "ollama")

    try:
        llm_temp = float(llm_raw.get("temperature", 0.35))
    except (TypeError, ValueError):
        llm_temp = 0.35
    try:
        llm_max_tokens = int(llm_raw.get("max_tokens", 2048))
    except (TypeError, ValueError):
        llm_max_tokens = 2048
    try:
        llm_concise_tokens = int(
            getenv("LLM_CONCISE_MAX_TOKENS") or llm_raw.get("concise_max_tokens", 420)
        )
    except (TypeError, ValueError):
        llm_concise_tokens = 420
    try:
        llm_timeout = int(llm_raw.get("timeout_seconds", 16))
    except (TypeError, ValueError):
        llm_timeout = 16
    try:
        key_cooldown = int(getenv("GROQ_KEY_COOLDOWN_SECONDS") or llm_raw.get("key_cooldown_seconds", 60))
    except (TypeError, ValueError):
        key_cooldown = 60

    ou_raw_early = raw_cfg.get("openultron", {}) if isinstance(raw_cfg.get("openultron"), dict) else {}
    resolved_nvidia_model = (
        getenv("NVIDIA_MODEL")
        or getenv("ULTRON_NVIDIA_MODEL")
        or str(llm_raw.get("nvidia_model") or ou_raw_early.get("nvidia_model") or get_default_model_id("llm", "nvidia_model") or get_default_model_id("openultron", "nvidia_model"))
    ).strip()

    llm = LLMConfig(
        provider=(getenv("LLM_PROVIDER") or str(llm_raw.get("provider", "groq"))).strip().lower() or "groq",
        provider_order=tuple(p.lower() for p in provider_order),
        model=(getenv("GROQ_MODEL") or str(llm_raw.get("model") or get_default_model_id("llm", "model"))).strip(),
        fast_model=(getenv("GROQ_FAST_MODEL") or str(llm_raw.get("fast_model") or get_default_model_id("llm", "fast_model"))).strip(),
        fast_routing_enabled=_parse_bool(
            getenv("LLM_FAST_ROUTING"),
            bool(llm_raw.get("fast_routing_enabled", True)),
        ),
        thinking_enabled_by_default=_parse_bool(
            getenv("LLM_THINKING_DEFAULT"),
            bool(llm_raw.get("thinking_enabled_by_default", False)),
        ),
        concise_max_tokens=max(120, min(2048, llm_concise_tokens)),
        streaming_enabled=_parse_bool(
            getenv("LLM_STREAMING_ENABLED"),
            bool(llm_raw.get("streaming_enabled", True)),
        ),
        base_url=(getenv("GROQ_BASE_URL") or str(llm_raw.get("base_url", "https://api.groq.com/openai/v1")))
        .strip()
        .rstrip("/"),
        groq_api_keys=combined_groq_keys,
        groq_vision_model=(
            getenv("GROQ_VISION_MODEL")
            or str(llm_raw.get("groq_vision_model") or get_default_model_id("llm", "groq_vision_model"))
        ).strip(),
        gemini_api_keys=combined_gemini_keys,
        gemini_model=(
            getenv("GEMINI_MODEL") or str(llm_raw.get("gemini_model") or get_default_model_id("llm", "gemini_model"))
        ).strip(),
        gemini_deep_model=(
            getenv("GEMINI_DEEP_MODEL")
            or str(llm_raw.get("gemini_deep_model") or get_default_model_id("llm", "gemini_deep_model"))
        ).strip(),
        claude_api_keys=combined_claude_keys,
        claude_model=(
            getenv("CLAUDE_MODEL")
            or getenv("ANTHROPIC_MODEL")
            or str(llm_raw.get("claude_model") or get_default_model_id("llm", "claude_model"))
        ).strip(),
        claude_base_url=(getenv("ANTHROPIC_BASE_URL") or str(llm_raw.get("claude_base_url", "https://api.anthropic.com/v1"))).strip().rstrip("/"),
        openai_api_keys=combined_openai_keys,
        openai_model=(
            getenv("OPENAI_MODEL") or str(llm_raw.get("openai_model") or get_default_model_id("llm", "openai_model"))
        ).strip(),
        openai_base_url=(getenv("OPENAI_BASE_URL") or str(llm_raw.get("openai_base_url", "https://api.openai.com/v1"))).strip().rstrip("/"),
        openrouter_api_keys=combined_or_keys,
        openrouter_model=(
            getenv("OPENROUTER_MODEL")
            or str(llm_raw.get("openrouter_model") or get_default_model_id("llm", "openrouter_model"))
        ).strip(),
        openrouter_vision_model=(
            getenv("OPENROUTER_VISION_MODEL")
            or str(llm_raw.get("openrouter_vision_model") or get_default_model_id("llm", "openrouter_vision_model"))
        ).strip(),
        openrouter_base_url=(
            getenv("OPENROUTER_BASE_URL") or str(llm_raw.get("openrouter_base_url", "https://openrouter.ai/api/v1"))
        )
        .strip()
        .rstrip("/"),
        cerebras_api_keys=combined_cerebras_keys,
        cerebras_model=(
            getenv("CEREBRAS_MODEL") or str(llm_raw.get("cerebras_model") or get_default_model_id("llm", "cerebras_model"))
        ).strip(),
        cerebras_base_url=(
            getenv("CEREBRAS_BASE_URL") or str(llm_raw.get("cerebras_base_url", "https://api.cerebras.ai/v1"))
        )
        .strip()
        .rstrip("/"),
        nvidia_api_keys=combined_nvidia_keys,
        nvidia_model=resolved_nvidia_model,
        nvidia_base_url=(
            getenv("NVIDIA_BASE_URL") or str(llm_raw.get("nvidia_base_url", "https://integrate.api.nvidia.com/v1"))
        )
        .strip()
        .rstrip("/"),
        ollama_enabled=ollama_enabled,
        ollama_api_keys=combined_ollama_keys,
        ollama_base_url=ollama_base_url,
        ollama_model=ollama_model,
        local_first_mode=local_first_mode,
        local_ollama_base_url=local_ollama_base_url,
        local_ollama_model=local_ollama_model,
        generic_api_key=(getenv("LLM_API_KEY", "") or "").strip(),
        temperature=max(0.0, min(1.5, llm_temp)),
        max_tokens=max(128, min(8192, llm_max_tokens)),
        timeout_seconds=max(5, llm_timeout),
        key_cooldown_seconds=max(5, key_cooldown),
    )

    # UI / HUD section
    ui_raw = raw_cfg.get("ui", {})
    try:
        ui_port = int(getenv("HUD_PORT") or ui_raw.get("port", 8765))
    except (TypeError, ValueError):
        ui_port = 8765
    ui = UIConfig(
        host=(getenv("HUD_HOST") or str(ui_raw.get("host", "127.0.0.1"))).strip() or "127.0.0.1",
        port=max(1024, min(65535, ui_port)),
        title=str(ui_raw.get("title", "J.A.R.V.I.S. // Neural HUD")),
        custom_face_path=(getenv("UI_CUSTOM_FACE_PATH") or str(ui_raw.get("custom_face_path", ""))).strip(),
        open_browser_on_start=bool(ui_raw.get("open_browser_on_start", True)),
    )

    # PC Control section
    pc_raw = raw_cfg.get("pc_control", {})
    apps: dict[str, AppEntry] = {}
    for app_key, app_data in pc_raw.get("apps", {}).items():
        if not isinstance(app_data, dict) or not app_data.get("command"):
            continue
        apps[app_key.strip().lower()] = AppEntry(
            name=app_key.strip(),
            command=os.path.expandvars(str(app_data["command"])),
            args=tuple(str(a) for a in app_data.get("args", [])),
            aliases=tuple(str(al).strip().lower() for al in app_data.get("aliases", [])),
            description=str(app_data.get("description", "")),
            working_dir=(
                os.path.expandvars(str(app_data["working_dir"]))
                if app_data.get("working_dir")
                else None
            ),
        )

    app_search_paths = tuple(
        _expand_path(str(p), resolved_base) for p in pc_raw.get("app_search_paths", []) if str(p).strip()
    )

    allowed_directories: dict[str, Path] = {}
    for alias, dir_str in pc_raw.get("allowed_directories", {}).items():
        if not str(dir_str).strip():
            continue
        allowed_directories[alias.strip().lower()] = _expand_path(str(dir_str), resolved_base)

    approved_routines: dict[str, RoutineEntry] = {}
    for routine_key, routine_data in pc_raw.get("approved_routines", {}).items():
        if not isinstance(routine_data, dict) or not routine_data.get("command"):
            continue
        approved_routines[routine_key.strip().lower()] = RoutineEntry(
            name=routine_key.strip(),
            command=os.path.expandvars(str(routine_data["command"])),
            args=tuple(str(a) for a in routine_data.get("args", [])),
            description=str(routine_data.get("description", "")),
            requires_confirmation=bool(routine_data.get("requires_confirmation", True)),
        )

    safe_temp_raw = pc_raw.get("safe_temp_directories", ["%TEMP%", "%LOCALAPPDATA%\\Temp"])
    safe_temp_dirs: list[Path] = []
    seen_temp: set[str] = set()
    for tdir in safe_temp_raw:
        if not str(tdir).strip():
            continue
        resolved_tdir = _expand_path(str(tdir), resolved_base)
        key = str(resolved_tdir).lower()
        if key not in seen_temp:
            seen_temp.add(key)
            safe_temp_dirs.append(resolved_tdir)

    try:
        temp_min_age = max(0, int(pc_raw.get("temp_cleanup_min_age_hours", 24)))
    except (TypeError, ValueError):
        temp_min_age = 24

    blocked_names_raw = pc_raw.get(
        "blocked_file_names",
        [".env", ".env.local", ".env.production", "id_rsa", "id_ed25519"],
    )
    pc_exec_mode = (
        getenv("JARVIS_PC_EXECUTION_MODE") or str(pc_raw.get("execution_mode", "safe"))
    ).strip().lower()
    if pc_exec_mode not in {"direct", "safe"}:
        pc_exec_mode = "safe"
    pc_full_fs = _parse_bool(
        getenv("JARVIS_PC_FULL_ACCESS"),
        bool(pc_raw.get("full_filesystem_access", False)),
    )
    default_protected_sys = [r"C:\Windows\System32", r"C:\Windows\SysWOW64", r"C:\Windows\Boot"]
    protected_sys_raw = pc_raw.get("protected_system_paths", default_protected_sys)
    protected_sys_paths = tuple(
        _expand_path(str(p), resolved_base) for p in protected_sys_raw if str(p).strip()
    )

    pc_control = PCControlConfig(
        apps=apps,
        app_search_paths=app_search_paths,
        allowed_directories=allowed_directories,
        blocked_file_extensions=tuple(
            str(ext).strip().lower() for ext in pc_raw.get("blocked_file_extensions", [])
        ),
        blocked_file_names=tuple(str(n).strip().lower() for n in blocked_names_raw if str(n).strip()),
        protected_processes=tuple(
            str(proc).strip().lower() for proc in pc_raw.get("protected_processes", [])
        ),
        confirmation_required_actions=tuple(
            str(act).strip().lower() for act in pc_raw.get("confirmation_required_actions", [])
        ),
        approved_routines=approved_routines,
        safe_temp_directories=tuple(safe_temp_dirs),
        temp_cleanup_min_age_hours=temp_min_age,
        execution_mode=pc_exec_mode,
        full_filesystem_access=pc_full_fs,
        protected_system_paths=protected_sys_paths,
    )

    # Knowledge Base section
    kb_raw = raw_cfg.get("knowledge_base", {})
    ext_drive_raw = getenv("EXTERNAL_DRIVE_PATH")
    if ext_drive_raw is None:
        ext_drive_env = str(kb_raw.get("external_drive_path", "") or "").strip()
    else:
        ext_drive_env = ext_drive_raw.strip()
    external_drive_path = (
        Path(os.path.expandvars(os.path.expanduser(ext_drive_env))) if ext_drive_env else None
    )
    fallback_subdir = str(kb_raw.get("fallback_subdir", "knowledge_fallback"))
    knowledge_base = KnowledgeBaseConfig(
        external_drive_path=external_drive_path,
        database_filename=str(kb_raw.get("database_filename", "jarvis_knowledge.db")),
        notes_folder=str(kb_raw.get("notes_folder", "study_notes")),
        snapshots_folder=str(kb_raw.get("snapshots_folder", "snapshots")),
        docs_folder=str(kb_raw.get("docs_folder", "generated_docs")),
        fallback_dir=(data_dir / fallback_subdir).resolve(),
        obsidian_compatible=bool(kb_raw.get("obsidian_compatible", True)),
        auto_save_research=bool(kb_raw.get("auto_save_research", False)),
    )

    # Memory section
    mem_raw = raw_cfg.get("memory", {})
    mem_db_name = str(mem_raw.get("database_filename", "jarvis_memory.db"))
    try:
        short_term_lim = max(5, int(mem_raw.get("short_term_limit", 20)))
    except (TypeError, ValueError):
        short_term_lim = 20
    memory = MemoryConfig(
        short_term_limit=short_term_lim,
        database_path=(data_dir / mem_db_name).resolve(),
        database_filename=mem_db_name,
        use_external_drive=_parse_bool(
            getenv("MEMORY_USE_EXTERNAL_DRIVE"),
            bool(mem_raw.get("use_external_drive", True)),
        ),
    )

    # Sensors section
    sensors_raw = raw_cfg.get("sensors", {})
    timeout_raw = getenv("JARVIS_HTTP_TIMEOUT")
    try:
        http_timeout = max(2, int(timeout_raw)) if timeout_raw else int(sensors_raw.get("http_timeout_seconds", 8))
    except ValueError:
        http_timeout = 8

    default_city = getenv("JARVIS_DEFAULT_CITY") or str(sensors_raw.get("default_city", "São Paulo"))
    default_region = getenv("JARVIS_DEFAULT_REGION") or str(sensors_raw.get("default_region", "BA"))
    default_country = getenv("JARVIS_DEFAULT_COUNTRY") or str(sensors_raw.get("default_country", "Brasil"))
    try:
        default_lat = float(getenv("JARVIS_DEFAULT_LAT") or sensors_raw.get("default_lat", -23.5505))
    except (TypeError, ValueError):
        default_lat = -23.5505
    try:
        default_lon = float(getenv("JARVIS_DEFAULT_LON") or sensors_raw.get("default_lon", -46.6333))
    except (TypeError, ValueError):
        default_lon = -46.6333

    sensors = SensorsConfig(
        default_city=default_city,
        default_region=default_region,
        default_country=default_country,
        default_lat=default_lat,
        default_lon=default_lon,
        http_timeout_seconds=http_timeout,
        currency_pairs=tuple(str(p) for p in sensors_raw.get("currency_pairs", ["USD-BRL", "EUR-BRL", "BTC-BRL"])),
    )

    # God's Eye ("Olho de Deus") situational intelligence config
    ge_raw = raw_cfg.get("gods_eye", {})
    ge_city = (getenv("GODS_EYE_CITY") or str(ge_raw.get("focus_city") or default_city)).strip() or default_city
    ge_region = (getenv("GODS_EYE_REGION") or str(ge_raw.get("focus_region") or default_region)).strip()
    ge_country = (getenv("GODS_EYE_COUNTRY") or str(ge_raw.get("focus_country") or default_country)).strip()
    try:
        ge_lat = float(getenv("GODS_EYE_LAT") or ge_raw.get("focus_lat", default_lat))
    except (TypeError, ValueError):
        ge_lat = default_lat
    try:
        ge_lon = float(getenv("GODS_EYE_LON") or ge_raw.get("focus_lon", default_lon))
    except (TypeError, ValueError):
        ge_lon = default_lon
    try:
        ge_ttl = max(30, int(ge_raw.get("cache_ttl_seconds", 120)))
    except (TypeError, ValueError):
        ge_ttl = 120

    def _parse_asset_entries(raw_items: Any, fallback: tuple[dict[str, str], ...]) -> tuple[dict[str, str], ...]:
        if not isinstance(raw_items, list) or not raw_items:
            return fallback
        parsed_items: list[dict[str, str]] = []
        for entry in raw_items:
            if isinstance(entry, dict) and entry.get("symbol"):
                parsed_items.append(
                    {
                        "symbol": str(entry["symbol"]).strip(),
                        "label": str(entry.get("label") or entry["symbol"]).strip(),
                        "region": str(entry.get("region") or "GLOBAL").strip().upper(),
                    }
                )
            elif isinstance(entry, str) and entry.strip():
                sym = entry.strip()
                parsed_items.append({"symbol": sym, "label": sym, "region": "GLOBAL"})
        return tuple(parsed_items) if parsed_items else fallback

    env_watchlist = _parse_csv_list(getenv("GODS_EYE_WATCHLIST"))
    if env_watchlist:
        watchlist = tuple({"symbol": s, "label": s, "region": "CUSTOM"} for s in env_watchlist)
    else:
        watchlist = _parse_asset_entries(ge_raw.get("watchlist"), GodsEyeConfig.watchlist)

    gods_eye = GodsEyeConfig(
        enabled=_parse_bool(getenv("GODS_EYE_ENABLED"), bool(ge_raw.get("enabled", True))),
        focus_city=ge_city,
        focus_region=ge_region,
        focus_country=ge_country,
        focus_lat=ge_lat,
        focus_lon=ge_lon,
        default_layers=_parse_csv_list(ge_raw.get("default_layers")) or GodsEyeConfig.default_layers,
        market_indices=_parse_asset_entries(ge_raw.get("market_indices"), GodsEyeConfig.market_indices),
        watchlist=watchlist,
        news_topics=_parse_csv_list(ge_raw.get("news_topics")) or GodsEyeConfig.news_topics,
        cache_ttl_seconds=ge_ttl,
    )

    # Voice section (Whisper + ElevenLabs + Fish Audio + local)
    voice_raw = raw_cfg.get("voice", {})
    try:
        voice_rate = int(getenv("VOICE_RATE") or str(voice_raw.get("rate", 185)))
    except ValueError:
        voice_rate = 185
    try:
        voice_volume = float(getenv("VOICE_VOLUME") or str(voice_raw.get("volume", 0.9)))
    except ValueError:
        voice_volume = 0.9
    voice_volume = min(1.0, max(0.0, voice_volume))

    clap_raw = voice_raw.get("double_clap", {}) if isinstance(voice_raw.get("double_clap"), dict) else {}
    try:
        clap_sens = float(getenv("DOUBLE_CLAP_SENSITIVITY") or clap_raw.get("sensitivity", 0.65))
    except (TypeError, ValueError):
        clap_sens = 0.65
    try:
        clap_min_gap = max(80, int(getenv("DOUBLE_CLAP_MIN_GAP_MS") or clap_raw.get("min_gap_ms", 180)))
    except (TypeError, ValueError):
        clap_min_gap = 180
    try:
        clap_max_gap = max(clap_min_gap + 100, int(getenv("DOUBLE_CLAP_MAX_GAP_MS") or clap_raw.get("max_gap_ms", 650)))
    except (TypeError, ValueError):
        clap_max_gap = 650
    try:
        clap_cooldown = max(0.5, float(clap_raw.get("cooldown_seconds", 2.5)))
    except (TypeError, ValueError):
        clap_cooldown = 2.5
    raw_mic_idx = getenv("VOICE_MIC_DEVICE_INDEX")
    mic_idx: int | None = None
    if raw_mic_idx is not None and raw_mic_idx.strip() != "":
        try:
            mic_idx = int(raw_mic_idx.strip())
        except ValueError:
            mic_idx = None

    try:
        post_speech_cd = max(
            250,
            min(3000, int(getenv("VOICE_POST_SPEECH_COOLDOWN_MS") or voice_raw.get("post_speech_cooldown_ms", 650))),
        )
    except (TypeError, ValueError):
        post_speech_cd = 650

    clap_greeting = str(
        clap_raw.get("wake_greeting", f"Pois não, {user_title}.")
    ).replace("{user_title}", user_title)

    trigger_mode = (
        getenv("VOICE_TRIGGER_MODE") or str(voice_raw.get("trigger_mode", "strict_wake"))
    ).strip().lower()
    if trigger_mode not in {"strict_wake", "push_to_talk"}:
        trigger_mode = "strict_wake"
    try:
        wake_min_conf = max(
            0.40,
            min(0.95, float(getenv("VOICE_WAKE_MIN_CONFIDENCE") or voice_raw.get("wake_min_confidence", 0.65))),
        )
    except (TypeError, ValueError):
        wake_min_conf = 0.65

    voice = VoiceConfig(
        mode=(getenv("VOICE_MODE") or str(voice_raw.get("mode", "text"))).strip().lower(),
        tts_engine=(getenv("VOICE_TTS_ENGINE") or str(voice_raw.get("tts_engine", "none"))).strip().lower(),
        stt_engine=(getenv("VOICE_STT_ENGINE") or str(voice_raw.get("stt_engine", "none"))).strip().lower(),
        rate=voice_rate,
        volume=voice_volume,
        whisper_local_model=(
            getenv("WHISPER_LOCAL_MODEL") or str(voice_raw.get("whisper_local_model") or get_default_model_id("voice", "whisper_local_model"))
        ).strip(),
        whisper_groq_model=(
            getenv("WHISPER_GROQ_MODEL") or str(voice_raw.get("whisper_groq_model") or get_default_model_id("voice", "whisper_groq_model"))
        ).strip(),
        edge_tts_voice=(
            getenv("EDGE_TTS_VOICE") or str(voice_raw.get("edge_tts_voice") or get_default_model_id("voice", "edge_tts_voice"))
        ).strip(),
        edge_tts_rate=(
            getenv("EDGE_TTS_RATE") or str(voice_raw.get("edge_tts_rate", "-4%"))
        ).strip(),
        elevenlabs_api_key=(getenv("ELEVENLABS_API_KEY", "") or "").strip(),
        elevenlabs_voice_id=(
            getenv("ELEVENLABS_VOICE_ID") or str(voice_raw.get("elevenlabs_voice_id", ""))
        ).strip(),
        elevenlabs_model_id=(
            getenv("ELEVENLABS_MODEL_ID")
            or str(voice_raw.get("elevenlabs_model_id") or get_default_model_id("voice", "elevenlabs_model_id"))
        ).strip(),
        fish_audio_api_key=(getenv("FISH_AUDIO_API_KEY", "") or "").strip(),
        fish_audio_voice_id=(
            getenv("FISH_AUDIO_VOICE_ID") or str(voice_raw.get("fish_audio_voice_id", ""))
        ).strip(),
        double_clap_enabled=_parse_bool(
            getenv("DOUBLE_CLAP_ENABLED"),
            bool(clap_raw.get("enabled", True)),
        ),
        double_clap_sensitivity=max(0.1, min(1.0, clap_sens)),
        double_clap_min_gap_ms=clap_min_gap,
        double_clap_max_gap_ms=clap_max_gap,
        double_clap_cooldown_seconds=clap_cooldown,
        double_clap_greeting=clap_greeting,
        post_speech_cooldown_ms=post_speech_cd,
        wake_word_listener_enabled=_parse_bool(
            getenv("VOICE_WAKE_LISTENER_ENABLED"),
            bool(voice_raw.get("wake_word_listener_enabled", False)),
        ),
        trigger_mode=trigger_mode,
        wake_min_confidence=wake_min_conf,
        mic_device_index=mic_idx,
    )

    # Daemon & Native Desktop config
    daemon_raw = raw_cfg.get("daemon", {})
    daemon = DaemonConfig(
        autostart_on_boot=_parse_bool(getenv("JARVIS_AUTOSTART_BOOT"), bool(daemon_raw.get("autostart_on_boot", False))),
        native_window_on_start=_parse_bool(
            getenv("JARVIS_NATIVE_WINDOW"), bool(daemon_raw.get("native_window_on_start", True))
        ),
        system_tray_enabled=_parse_bool(
            getenv("JARVIS_SYSTEM_TRAY"), bool(daemon_raw.get("system_tray_enabled", True))
        ),
        proactive_briefing_on_greeting=_parse_bool(
            getenv("JARVIS_PROACTIVE_BRIEFING"),
            bool(daemon_raw.get("proactive_briefing_on_greeting", True)),
        ),
        polyglot_dir=_expand_path(str(daemon_raw.get("polyglot_dir", "modules/polyglot")), resolved_base),
    )

    # Integrations (via .env only — never hardcoded)
    allowed_chat_ids = _parse_csv_list(getenv("TELEGRAM_ALLOWED_CHAT_IDS"))
    try:
        imap_port = int(getenv("EMAIL_IMAP_PORT") or 993)
    except ValueError:
        imap_port = 993
    try:
        smtp_port = int(getenv("EMAIL_SMTP_PORT") or 587)
    except ValueError:
        smtp_port = 587

    raw_google_creds = (getenv("GOOGLE_CREDENTIALS_PATH", "") or "").strip()
    if not raw_google_creds:
        # Autodetecta credentials.json local (gitignored) sem precisar sobrescrever o .env do usuário
        default_cred_candidate = (
            (Path(env_path).resolve().parent / "credentials.json")
            if env_path is not None
            else (resolved_base / "credentials.json")
        )
        if default_cred_candidate.exists():
            raw_google_creds = str(default_cred_candidate)

    raw_google_token = (getenv("GOOGLE_TOKEN_PATH", "") or "").strip()
    if not raw_google_token and raw_google_creds:
        raw_google_token = str(data_dir / "google_token.json")

    integrations = IntegrationsConfig(
        spotify_client_id=(getenv("SPOTIFY_CLIENT_ID", "") or "").strip(),
        spotify_client_secret=(getenv("SPOTIFY_CLIENT_SECRET", "") or "").strip(),
        spotify_redirect_uri=(
            getenv("SPOTIFY_REDIRECT_URI") or "http://127.0.0.1:8888/callback"
        ).strip(),
        google_credentials_path=raw_google_creds,
        google_token_path=raw_google_token,
        google_calendar_id=(getenv("GOOGLE_CALENDAR_ID", "primary") or "primary").strip() or "primary",
        telegram_bot_token=(getenv("TELEGRAM_BOT_TOKEN", "") or "").strip(),
        telegram_allowed_chat_ids=allowed_chat_ids,
        email_imap_host=(getenv("EMAIL_IMAP_HOST", "") or "").strip(),
        email_imap_port=imap_port,
        email_smtp_host=(getenv("EMAIL_SMTP_HOST", "") or "").strip(),
        email_smtp_port=smtp_port,
        email_address=(getenv("EMAIL_ADDRESS", "") or "").strip(),
        email_password=(getenv("EMAIL_APP_PASSWORD") or getenv("EMAIL_PASSWORD") or "").strip(),
        whatsapp_mode=(getenv("WHATSAPP_MODE", "web") or "web").strip().lower(),
        whatsapp_api_url=(getenv("WHATSAPP_API_URL", "") or "").strip().rstrip("/"),
        whatsapp_api_token=(getenv("WHATSAPP_API_TOKEN", "") or "").strip(),
        whatsapp_phone_number_id=(getenv("WHATSAPP_PHONE_NUMBER_ID", "") or "").strip(),
        whatsapp_instance=(getenv("WHATSAPP_INSTANCE", "jarvis") or "jarvis").strip(),
        maestri_cli_path=(getenv("MAESTRI_CLI") or getenv("MAESTRI_CLI_PATH") or "").strip(),
        maestri_app_path=(getenv("MAESTRI_APP_PATH", "") or "").strip(),
        github_token=(getenv("GITHUB_TOKEN", "") or "").strip(),
        notion_token=(getenv("NOTION_API_KEY") or getenv("NOTION_TOKEN") or "").strip(),
        llm_provider=llm.provider,
        llm_api_key=llm.generic_api_key,
    )

    # Gesture 3D (opcional, desligado por padrão para não pesar o boot)
    g3d_raw = raw_cfg.get("gesture_3d", {}) if isinstance(raw_cfg.get("gesture_3d"), dict) else {}
    try:
        g3d_cam = int(getenv("GESTURE_3D_CAMERA_INDEX") or g3d_raw.get("camera_index", 0))
    except (TypeError, ValueError):
        g3d_cam = 0
    try:
        g3d_fps = max(5, min(30, int(getenv("GESTURE_3D_FPS_LIMIT") or getenv("GESTURE_3D_FPS") or g3d_raw.get("fps_limit", 15))))
    except (TypeError, ValueError):
        g3d_fps = 15
    try:
        g3d_sens = max(0.2, min(1.0, float(getenv("GESTURE_3D_SENSITIVITY") or g3d_raw.get("sensitivity", 0.7))))
    except (TypeError, ValueError):
        g3d_sens = 0.7
    gesture_3d = Gesture3DConfig(
        enabled=_parse_bool(getenv("GESTURE_3D_ENABLED"), bool(g3d_raw.get("enabled", False))),
        camera_index=g3d_cam,
        fps_limit=g3d_fps,
        sensitivity=g3d_sens,
    )

    # Business / Growth / Delivery Contract config
    biz_raw = raw_cfg.get("business", {}) if isinstance(raw_cfg.get("business"), dict) else {}
    business = BusinessConfig(
        default_currency=(getenv("JARVIS_BUSINESS_CURRENCY") or str(biz_raw.get("default_currency", "BRL"))).strip().upper() or "BRL",
        affiliate_niches=_parse_csv_list(getenv("JARVIS_AFFILIATE_NICHES") or biz_raw.get("affiliate_niches"))
        or ("tecnologia", "inteligencia artificial", "produtividade"),
        auto_open_delivered_artifacts=_parse_bool(
            getenv("JARVIS_AUTO_OPEN_ARTIFACTS"),
            bool(biz_raw.get("auto_open_delivered_artifacts", True)),
        ),
    )

    # OpenMausBot (automação assistida sob PermissionPolicy + Fortress Guard)
    mb_raw = raw_cfg.get("mausbot", {}) if isinstance(raw_cfg.get("mausbot"), dict) else {}
    mausbot = MausBotSettings(
        enabled=_parse_bool(getenv("MAUSBOT_ENABLED"), bool(mb_raw.get("enabled", False))),
        api_url=(getenv("MAUSBOT_API_URL") or str(mb_raw.get("api_url", "http://127.0.0.1:43110"))).strip().rstrip("/"),
        app_path=(getenv("MAUSBOT_APP_PATH") or str(mb_raw.get("app_path", ""))).strip(),
        require_confirmation=_parse_bool(
            getenv("MAUSBOT_REQUIRE_CONFIRMATION"),
            bool(mb_raw.get("require_confirmation", True)),
        ),
        allow_desktop_input=_parse_bool(
            getenv("MAUSBOT_ALLOW_DESKTOP_INPUT"),
            bool(mb_raw.get("allow_desktop_input", False)),
        ),
        timeout_seconds=max(3, int(mb_raw.get("timeout_seconds", 12))),
    )

    # Módulo Teológico & Bíblico v9.0 (múltiplas traduções + cache HD externo)
    bible_raw = raw_cfg.get("bible", {}) if isinstance(raw_cfg.get("bible"), dict) else {}
    bible_cfg = BibleConfig(
        default_translation=(
            getenv("BIBLE_DEFAULT_TRANSLATION") or str(bible_raw.get("default_translation", "nvi"))
        ).strip().lower()
        or "nvi",
        api_token=(getenv("BIBLE_API_TOKEN", "") or "").strip(),
        cache_in_external_drive=_parse_bool(
            getenv("BIBLE_CACHE_EXTERNAL"),
            bool(bible_raw.get("cache_in_external_drive", True)),
        ),
    )

    # Laboratório de Cibersegurança WSL (Defesa Blue Team + OWASP Educacional em Lab Local)
    cyber_raw = raw_cfg.get("cyber_lab", {}) if isinstance(raw_cfg.get("cyber_lab"), dict) else {}
    cyber_lab = CyberLabConfig(
        enabled=_parse_bool(getenv("CYBER_LAB_ENABLED"), bool(cyber_raw.get("enabled", True))),
        wsl_distro=(getenv("CYBER_LAB_WSL_DISTRO") or str(cyber_raw.get("wsl_distro", ""))).strip(),
        strict_localhost_only=True,
        allowed_hosts=("127.0.0.1", "localhost", "::1"),
    )

    # OpenJarvis Core Adapter (v10.1 — Local-First, LoopGuard, TraceStore FTS5, SKILL.md, Conductor DAG)
    oj_raw = raw_cfg.get("openjarvis", {}) if isinstance(raw_cfg.get("openjarvis"), dict) else {}
    openjarvis_cfg = OpenJarvisSettings(
        enabled=_parse_bool(getenv("OPENJARVIS_ENABLED"), bool(oj_raw.get("enabled", True))),
        local_engine_url=(
            getenv("OPENJARVIS_LOCAL_ENGINE_URL")
            or str(oj_raw.get("local_engine_url", "http://127.0.0.1:11434"))
        ).strip().rstrip("/"),
        default_preset=(
            getenv("OPENJARVIS_DEFAULT_PRESET") or str(oj_raw.get("default_preset", "chat-simple"))
        ).strip().lower()
        or "chat-simple",
        trace_store_enabled=_parse_bool(
            getenv("OPENJARVIS_TRACE_STORE"),
            bool(oj_raw.get("trace_store_enabled", True)),
        ),
        loop_guard_max_identical=max(2, int(oj_raw.get("loop_guard_max_identical", 3))),
        loop_guard_poll_budget=max(3, int(oj_raw.get("loop_guard_poll_budget", 5))),
        skills_dir=str(oj_raw.get("skills_dir", "skills/openjarvis")).strip() or "skills/openjarvis",
    )

    # OpenUltron Engine Adapter (v10.1 — Pilot UIA-First + OWASP LLM02 PII Scrubber + Rotinas Zero-LLM)
    ou_raw = raw_cfg.get("openultron", {}) if isinstance(raw_cfg.get("openultron"), dict) else {}
    openultron_cfg = OpenUltronSettings(
        enabled=_parse_bool(getenv("OPENULTRON_ENABLED"), bool(ou_raw.get("enabled", True))),
        pilot_require_confirmation=_parse_bool(
            getenv("OPENULTRON_PILOT_CONFIRMATION"),
            bool(ou_raw.get("pilot_require_confirmation", True)),
        ),
        allow_desktop_input=_parse_bool(
            getenv("OPENULTRON_ALLOW_DESKTOP_INPUT"),
            bool(ou_raw.get("allow_desktop_input", False)),
        ),
        pilot_max_rounds=max(1, min(12, int(ou_raw.get("pilot_max_rounds", 8)))),
        pilot_idle_timeout_seconds=max(30, int(ou_raw.get("pilot_idle_timeout_seconds", 300))),
        privacy_scrubber_enabled=_parse_bool(
            getenv("OPENULTRON_PRIVACY_SCRUBBER"),
            bool(ou_raw.get("privacy_scrubber_enabled", True)),
        ),
        omniroute_url=(
            getenv("OMNIROUTE_URL") or str(ou_raw.get("omniroute_url", "http://127.0.0.1:20128"))
        ).strip().rstrip("/"),
        nvidia_api_key=(getenv("NVIDIA_API_KEY", "") or "").strip(),
        nvidia_model=resolved_nvidia_model,
    )

    return JarvisConfig(
        base_dir=resolved_base,
        data_dir=data_dir,
        logs_dir=logs_dir,
        log_level=(getenv("JARVIS_LOG_LEVEL", "INFO") or "INFO").upper(),
        environment=(getenv("JARVIS_ENV", "development") or "development").lower(),
        assistant=assistant,
        llm=llm,
        ui=ui,
        pc_control=pc_control,
        knowledge_base=knowledge_base,
        memory=memory,
        sensors=sensors,
        gods_eye=gods_eye,
        voice=voice,
        integrations=integrations,
        daemon=daemon,
        gesture_3d=gesture_3d,
        business=business,
        mausbot=mausbot,
        bible=bible_cfg,
        cyber_lab=cyber_lab,
        openjarvis=openjarvis_cfg,
        openultron=openultron_cfg,
    )
