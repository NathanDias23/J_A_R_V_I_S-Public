"""Interfaces e stubs desacoplados para Google Agenda, Gmail e Google Drive.

Quando as credenciais OAuth2 forem definidas via `.env` (`GOOGLE_CREDENTIALS_PATH` e
`GOOGLE_TOKEN_PATH`) e os pacotes `google-api-python-client` + `google-auth-oauthlib`
forem instalados, implementações concretas podem ser plugadas aqui sem tocar no `core/`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from core.config import IntegrationsConfig


@dataclass(frozen=True)
class CalendarEvent:
    id: str
    summary: str
    start_iso: str
    end_iso: str
    location: str = ""


@dataclass(frozen=True)
class EmailSummary:
    id: str
    sender: str
    subject: str
    snippet: str
    received_at: str


@dataclass(frozen=True)
class DriveFileSummary:
    id: str
    name: str
    mime_type: str
    web_view_link: str = ""


class GoogleCalendarAdapter(Protocol):
    def is_configured(self) -> bool: ...
    def list_upcoming_events(self, max_results: int = 5) -> list[CalendarEvent]: ...


class GoogleGmailAdapter(Protocol):
    def is_configured(self) -> bool: ...
    def list_unread_messages(self, max_results: int = 5) -> list[EmailSummary]: ...


class GoogleDriveAdapter(Protocol):
    def is_configured(self) -> bool: ...
    def search_files(self, query: str, max_results: int = 10) -> list[DriveFileSummary]: ...


class GoogleWorkspaceFacade:
    """Ponto único de acesso e diagnóstico para integrações Google (Agenda, Gmail, Drive)."""

    def __init__(self, config: IntegrationsConfig) -> None:
        self._config = config
        self._live_adapter = None

    def _get_live_adapter(self):
        if self._live_adapter is None:
            from integrations.google.adapters import LiveGoogleWorkspaceAdapter

            self._live_adapter = LiveGoogleWorkspaceAdapter(self._config)
        return self._live_adapter

    def is_configured(self) -> bool:
        if not self._config.google_credentials_path:
            return False
        return Path(self._config.google_credentials_path).expanduser().exists()

    def list_upcoming_events(self, max_results: int = 5) -> tuple[list[CalendarEvent], str | None]:
        if not self.is_configured():
            return [], "Google Workspace não configurado."
        return self._get_live_adapter().list_upcoming_events(max_results=max_results)

    def list_unread_messages(self, max_results: int = 5) -> tuple[list[EmailSummary], str | None]:
        if not self.is_configured():
            return [], "Google Workspace não configurado."
        return self._get_live_adapter().list_unread_messages(max_results=max_results)

    def search_drive_files(self, query: str = "", max_results: int = 10) -> tuple[list[DriveFileSummary], str | None]:
        if not self.is_configured():
            return [], "Google Workspace não configurado."
        return self._get_live_adapter().search_files(query=query, max_results=max_results)

    def has_active_token(self) -> bool:
        if not self.is_configured():
            return False
        cred_path = Path(self._config.google_credentials_path).expanduser()
        tok_path = (
            Path(self._config.google_token_path).expanduser()
            if self._config.google_token_path
            else (cred_path.parent / "google_token.json")
        )
        return tok_path.exists()

    def authorize_interactive(self) -> tuple[bool, str]:
        if not self.is_configured():
            return False, "Credenciais Google (credentials.json) não encontradas."
        return self._get_live_adapter().authorize_interactive()

    def create_calendar_event(
        self,
        summary: str,
        start_iso: str,
        end_iso: str,
        description: str = "",
    ) -> tuple[bool, str, dict]:
        if not self.is_configured():
            return False, "Google Workspace não configurado.", {}
        return self._get_live_adapter().create_calendar_event(summary, start_iso, end_iso, description)

    def upload_drive_file(self, local_path: str | Path) -> tuple[bool, str, dict]:
        if not self.is_configured():
            return False, "Google Workspace não configurado.", {}
        return self._get_live_adapter().upload_drive_file(local_path)

    def status_summary(self) -> str:
        if self.is_configured():
            if self.has_active_token():
                return "Google Workspace CONECTADO e autorizado (Drive, Calendar e Gmail ativos)."
            return (
                "Credenciais Google localizadas (Drive, Calendar e Gmail). "
                "Rode `python main.py --auth-google` ou diga 'autorizar google' uma vez para liberar o token OAuth."
            )
        return (
            "Google Workspace ainda não configurado. Defina GOOGLE_CREDENTIALS_PATH e "
            "GOOGLE_TOKEN_PATH no arquivo .env quando desejar ativar Agenda, Gmail e Drive."
        )
