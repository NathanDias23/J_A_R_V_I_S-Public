"""Assistente interativo e auditor de conectores externos (E-mail, WhatsApp, Telegram, Google, Spotify, Ollama)."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


def _probe_tcp(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


class ConnectorSetupAssistant:
    """Audita, testa conectividade de rede/porta e gera snippets prontos para ativar conectores no .env."""

    @staticmethod
    def audit_all(config: Any, sensors: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        cfg = config.integrations
        sensors = sensors or {}
        google = sensors.get("google")

        # 1) Ollama local
        ollama_parsed = urlparse(config.llm.local_ollama_base_url or "http://127.0.0.1:11434/v1")
        o_host = ollama_parsed.hostname or "127.0.0.1"
        o_port = ollama_parsed.port or 11434
        ollama_up = _probe_tcp(o_host, o_port, timeout=0.6)

        # 2) WhatsApp API (Evolution / Cloud)
        wa_cfg = bool(cfg.whatsapp_api_url and cfg.whatsapp_api_token)
        wa_up = False
        if cfg.whatsapp_api_url:
            wp = urlparse(cfg.whatsapp_api_url)
            if wp.hostname:
                wa_up = _probe_tcp(wp.hostname, wp.port or (443 if wp.scheme == "https" else 80), timeout=0.8)

        # 3) E-mail IMAP/SMTP
        em_cfg = bool(cfg.email_imap_host and cfg.email_address and cfg.email_password)

        # 4) Telegram
        tg_cfg = bool(cfg.telegram_bot_token)

        # 5) Google Workspace
        g_cfg = bool(google and hasattr(google, "is_configured") and google.is_configured())

        # 6) Spotify
        sp_cfg = bool(cfg.spotify_client_id and cfg.spotify_client_secret)

        return [
            {
                "id": "email",
                "name": "E-mail Universal (IMAP/SMTP)",
                "configured": em_cfg,
                "status": "ACTIVE" if em_cfg else "STANDBY",
                "required_env": ["EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST", "EMAIL_ADDRESS", "EMAIL_APP_PASSWORD"],
                "env_snippet": (
                    "EMAIL_IMAP_HOST=imap.gmail.com\n"
                    "EMAIL_SMTP_HOST=smtp.gmail.com\n"
                    "EMAIL_ADDRESS=seu_email@gmail.com\n"
                    "EMAIL_APP_PASSWORD=sua_senha_de_app_16_digitos"
                ),
            },
            {
                "id": "whatsapp",
                "name": "WhatsApp (Evolution API / Cloud API)",
                "configured": wa_cfg,
                "reachable": wa_up,
                "status": "ACTIVE" if wa_cfg else "STANDBY",
                "required_env": ["WHATSAPP_MODE", "WHATSAPP_API_URL", "WHATSAPP_API_TOKEN", "WHATSAPP_INSTANCE"],
                "env_snippet": (
                    "WHATSAPP_MODE=evolution\n"
                    "WHATSAPP_API_URL=http://127.0.0.1:8080\n"
                    "WHATSAPP_API_TOKEN=seu_token_evolution\n"
                    "WHATSAPP_INSTANCE=jarvis"
                ),
            },
            {
                "id": "telegram",
                "name": "Telegram Bot Remoto",
                "configured": tg_cfg,
                "status": "ACTIVE" if tg_cfg else "STANDBY",
                "required_env": ["TELEGRAM_BOT_TOKEN", "TELEGRAM_ALLOWED_CHAT_IDS"],
                "env_snippet": (
                    "TELEGRAM_BOT_TOKEN=123456:ABC-DEF...\n"
                    "TELEGRAM_ALLOWED_CHAT_IDS=seu_chat_id_numerico"
                ),
            },
            {
                "id": "google",
                "name": "Google Workspace (Agenda / Gmail / Drive)",
                "configured": g_cfg,
                "status": "ACTIVE" if g_cfg else "STANDBY",
                "required_env": ["GOOGLE_CREDENTIALS_PATH", "GOOGLE_TOKEN_PATH"],
                "env_snippet": (
                    "GOOGLE_CREDENTIALS_PATH=./credentials.json\n"
                    "GOOGLE_TOKEN_PATH=./data/google_token.json"
                ),
            },
            {
                "id": "spotify",
                "name": "Spotify Web API (além de mídia local)",
                "configured": sp_cfg,
                "status": "ACTIVE" if sp_cfg else "STANDBY",
                "required_env": ["SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"],
                "env_snippet": (
                    "SPOTIFY_CLIENT_ID=seu_client_id\n"
                    "SPOTIFY_CLIENT_SECRET=seu_client_secret"
                ),
            },
            {
                "id": "ollama_local",
                "name": f"Ollama Local ({o_host}:{o_port})",
                "configured": ollama_up,
                "reachable": ollama_up,
                "status": "ONLINE" if ollama_up else "OFFLINE",
                "required_env": ["LOCAL_OLLAMA_BASE_URL", "LOCAL_OLLAMA_MODEL"],
                "env_snippet": (
                    "LLM_LOCAL_FIRST_MODE=auto\n"
                    "LOCAL_OLLAMA_BASE_URL=http://127.0.0.1:11434/v1\n"
                    f"LOCAL_OLLAMA_MODEL={config.llm.local_ollama_model}"
                ),
            },
        ]

    @classmethod
    def format_audit_report(cls, items: list[dict[str, Any]]) -> str:
        lines = ["=== ASSISTENTE DE CONECTORES J.A.R.V.I.S. ==="]
        for item in items:
            badge = f"[{item['status']}]".ljust(10)
            lines.append(f"  {badge} {item['name']} (vars: {', '.join(item['required_env'])})")
        lines.append("\nPara ativar um conector, copie o bloco correspondente para o seu arquivo .env (nunca versionado).")
        return "\n".join(lines)

    @classmethod
    def run_interactive_cli(cls, config: Any, sensors: dict[str, Any] | None = None) -> int:
        items = cls.audit_all(config, sensors)
        print(cls.format_audit_report(items))
        print("\nDeseja ver o snippet pronto de algum conector? Digite o id (email/whatsapp/telegram/google/spotify/ollama_local) ou ENTER para sair:")
        try:
            choice = input("Conector > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not choice:
            return 0
        match = next((x for x in items if x["id"] == choice), None)
        if match is None:
            print(f"Conector '{choice}' não encontrado.")
            return 1
        print(f"\n# --- {match['name']} (.env) ---")
        print(match["env_snippet"])
        env_path = Path(config.base_dir) / ".env"
        print(f"\nArquivo de destino local: {env_path} (mantido protegido; edite manualmente para preservar suas chaves).")
        return 0
