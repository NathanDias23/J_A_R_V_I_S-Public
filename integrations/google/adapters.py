"""Adaptadores OAuth2 reais para Google Agenda e Gmail (ativados quando credenciais e pacotes existem)."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import IntegrationsConfig
from integrations.google.contracts import CalendarEvent, DriveFileSummary, EmailSummary

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/drive.metadata.readonly",
]


def load_google_oauth_credentials(
    config: IntegrationsConfig,
    allow_interactive: bool = False,
) -> tuple[Any | None, str | None]:
    """Carrega ou renova token OAuth2 do Google Workspace se pacotes e credenciais estiverem presentes."""
    if not config.google_credentials_path:
        return None, "GOOGLE_CREDENTIALS_PATH não configurado no .env."
    cred_path = Path(config.google_credentials_path).expanduser()
    if not cred_path.exists():
        return None, f"Arquivo de credenciais Google não encontrado em '{cred_path}'."

    try:
        from google.auth.transport.requests import Request as GoogleRequest  # type: ignore[import-not-found]
        from google.oauth2.credentials import Credentials  # type: ignore[import-not-found]
        from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore[import-not-found]
    except ImportError:
        return (
            None,
            "Pacotes Google OAuth ausentes. Instale: pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib",
        )

    token_path = Path(config.google_token_path).expanduser() if config.google_token_path else (cred_path.parent / "google_token.json")
    creds = None
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), GOOGLE_SCOPES)
        except Exception:  # noqa: BLE001
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(GoogleRequest())
            except Exception as exc:  # noqa: BLE001
                return None, f"Falha ao renovar token Google: {exc}"
        else:
            if not allow_interactive:
                return (
                    None,
                    "Token OAuth Google ainda não autorizado (modo não-bloqueante). "
                    "Execute a autorização OAuth interativa no terminal para gerar o google_token.json.",
                )
            try:
                flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), GOOGLE_SCOPES)
                creds = flow.run_local_server(port=0)
            except Exception as exc:  # noqa: BLE001
                return None, f"Autorização OAuth Google não concluída: {exc}"
        try:
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(creds.to_json(), encoding="utf-8")
        except OSError:
            pass

    return creds, None


class LiveGoogleWorkspaceAdapter:
    """Consulta Agenda e Gmail via Google API Python Client com fallback seguro."""

    def __init__(self, config: IntegrationsConfig) -> None:
        self._config = config
        self._logger = logging.getLogger("jarvis.integrations.google")

    def list_upcoming_events(self, max_results: int = 5) -> tuple[list[CalendarEvent], str | None]:
        creds, err = load_google_oauth_credentials(self._config)
        if err or creds is None:
            return [], err
        try:
            from googleapiclient.discovery import build  # type: ignore[import-not-found]

            service = build("calendar", "v3", credentials=creds, cache_discovery=False)
            now_iso = datetime.now(timezone.utc).isoformat()
            events_res = (
                service.events()
                .list(
                    calendarId=self._config.google_calendar_id or "primary",
                    timeMin=now_iso,
                    maxResults=max(1, max_results),
                    singleEvents=True,
                    orderBy="startTime",
                )
                .execute()
            )
            out: list[CalendarEvent] = []
            for item in events_res.get("items") or []:
                start = (item.get("start") or {}).get("dateTime") or (item.get("start") or {}).get("date") or ""
                end = (item.get("end") or {}).get("dateTime") or (item.get("end") or {}).get("date") or ""
                out.append(
                    CalendarEvent(
                        id=str(item.get("id") or ""),
                        summary=str(item.get("summary") or "(Sem título)"),
                        start_iso=str(start),
                        end_iso=str(end),
                        location=str(item.get("location") or ""),
                    )
                )
            return out, None
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro ao consultar Google Calendar: %s", exc)
            return [], f"Erro Google Calendar: {exc}"

    def list_unread_messages(self, max_results: int = 5) -> tuple[list[EmailSummary], str | None]:
        creds, err = load_google_oauth_credentials(self._config)
        if err or creds is None:
            return [], err
        try:
            from googleapiclient.discovery import build  # type: ignore[import-not-found]

            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            listing = (
                service.users()
                .messages()
                .list(userId="me", q="is:unread", maxResults=max(1, max_results))
                .execute()
            )
            out: list[EmailSummary] = []
            for ref in listing.get("messages") or []:
                msg = (
                    service.users()
                    .messages()
                    .get(userId="me", id=ref["id"], format="metadata", metadataHeaders=["From", "Subject", "Date"])
                    .execute()
                )
                headers = {
                    h["name"].lower(): h["value"]
                    for h in (msg.get("payload") or {}).get("headers") or []
                    if isinstance(h, dict) and "name" in h
                }
                out.append(
                    EmailSummary(
                        id=str(ref["id"]),
                        sender=str(headers.get("from") or "Desconhecido"),
                        subject=str(headers.get("subject") or "(Sem assunto)"),
                        snippet=str(msg.get("snippet") or "")[:160],
                        received_at=str(headers.get("date") or ""),
                    )
                )
            return out, None
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro ao consultar Gmail: %s", exc)
            return [], f"Erro Gmail: {exc}"

    def search_files(self, query: str = "", max_results: int = 10) -> tuple[list[DriveFileSummary], str | None]:
        """Busca arquivos ou lista recentes no Google Drive (somente leitura de metadados)."""
        creds, err = load_google_oauth_credentials(self._config)
        if err or creds is None:
            return [], err
        try:
            from googleapiclient.discovery import build  # type: ignore[import-not-found]

            service = build("drive", "v3", credentials=creds, cache_discovery=False)
            clean_q = query.strip().replace("\\", "\\\\").replace("'", "\\'")
            q_expr = f"trashed = false and name contains '{clean_q}'" if clean_q else "trashed = false"
            res = (
                service.files()
                .list(
                    q=q_expr,
                    pageSize=max(1, min(30, int(max_results))),
                    orderBy="modifiedTime desc",
                    fields="files(id, name, mimeType, webViewLink)",
                )
                .execute()
            )
            out = [
                DriveFileSummary(
                    id=str(f.get("id") or ""),
                    name=str(f.get("name") or "(Sem nome)"),
                    mime_type=str(f.get("mimeType") or ""),
                    web_view_link=str(f.get("webViewLink") or ""),
                )
                for f in (res.get("files") or [])
            ]
            return out, None
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro ao consultar Google Drive: %s", exc)
            return [], f"Erro Google Drive: {exc}"

    def authorize_interactive(self) -> tuple[bool, str]:
        """Executa fluxo OAuth2 desktop no navegador e salva google_token.json para Drive, Calendar e Gmail."""
        creds, err = load_google_oauth_credentials(self._config, allow_interactive=True)
        if err or creds is None:
            return False, err or "Autorização Google não concluída."
        return True, "Google Workspace autorizado com sucesso (Google Drive, Google Calendar e Gmail ativos)!"

    def create_calendar_event(
        self,
        summary: str,
        start_iso: str,
        end_iso: str,
        description: str = "",
    ) -> tuple[bool, str, dict[str, Any]]:
        creds, err = load_google_oauth_credentials(self._config)
        if err or creds is None:
            return False, err or "Google Calendar não autorizado.", {}
        try:
            from googleapiclient.discovery import build  # type: ignore[import-not-found]

            service = build("calendar", "v3", credentials=creds, cache_discovery=False)
            body = {
                "summary": summary.strip(),
                "description": description.strip(),
                "start": {"dateTime": start_iso, "timeZone": "America/Sao_Paulo"},
                "end": {"dateTime": end_iso, "timeZone": "America/Sao_Paulo"},
            }
            created = (
                service.events()
                .insert(calendarId=self._config.google_calendar_id or "primary", body=body)
                .execute()
            )
            link = str(created.get("htmlLink") or "")
            return True, f"Evento criado no Google Agenda: '{summary}' ({link or start_iso}).", dict(created)
        except Exception as exc:  # noqa: BLE001
            return False, f"Erro ao criar evento no Google Calendar: {exc}", {}

    def upload_drive_file(self, local_path: str | Path) -> tuple[bool, str, dict[str, Any]]:
        creds, err = load_google_oauth_credentials(self._config)
        if err or creds is None:
            return False, err or "Google Drive não autorizado.", {}
        p = Path(local_path).expanduser().resolve()
        if not p.exists() or not p.is_file():
            return False, f"Arquivo local não encontrado: {p}", {}
        try:
            from googleapiclient.discovery import build  # type: ignore[import-not-found]
            from googleapiclient.http import MediaFileUpload  # type: ignore[import-not-found]

            service = build("drive", "v3", credentials=creds, cache_discovery=False)
            media = MediaFileUpload(str(p), resumable=True)
            uploaded = (
                service.files()
                .create(body={"name": p.name}, media_body=media, fields="id, name, webViewLink")
                .execute()
            )
            link = str(uploaded.get("webViewLink") or "")
            return True, f"Arquivo '{p.name}' enviado para o Google Drive ({link or uploaded.get('id')}).", dict(uploaded)
        except Exception as exc:  # noqa: BLE001
            return False, f"Erro ao enviar arquivo ao Google Drive: {exc}", {}
