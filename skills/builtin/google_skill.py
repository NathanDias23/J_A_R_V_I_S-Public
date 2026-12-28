"""Skill dedicada do Google Workspace (Google Drive, Google Calendar e Gmail) com OAuth2 local."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from core.models import ActionResult, UserRequest, local_now
from core.router import extract_original_tail
from core.scheduler import parse_ptbr_due_datetime
from skills.base import BaseSkill

_AUTH_PHRASES = {
    "autorizar google",
    "conectar google",
    "login google",
    "autenticar google",
    "status google",
    "google workspace",
}
_CALENDAR_LIST_PHRASES = {
    "minha agenda google",
    "agenda google",
    "eventos google",
    "compromissos google",
    "ler agenda",
}
_GMAIL_LIST_PHRASES = {
    "meus emails google",
    "emails gmail",
    "ver gmail",
    "ler gmail",
    "gmail",
}
_DRIVE_LIST_PHRASES = {
    "meu google drive",
    "google drive",
    "arquivos drive",
    "listar drive",
}
_DRIVE_SEARCH_RE = re.compile(r"^(?:buscar|procurar|pesquisar)\s+(?:no\s+)?(?:google\s+)?drive\s+(.+)$")
_CAL_CREATE_RE = re.compile(r"^(?:agendar\s+no\s+google|criar\s+evento\s+google)\s+(.+)$")


class GoogleWorkspaceSkill(BaseSkill):
    name = "google_workspace"
    description = "Acessa Google Drive, Google Calendar e Gmail via OAuth2 autorizado localmente."
    priority = 24
    examples = (
        "status google",
        "autorizar google",
        "meu google drive",
        "buscar no drive proposta",
        "minha agenda google",
        "ver gmail",
        "criar evento google amanha 15:00 | Reunião Cliente",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _AUTH_PHRASES
            or text in _CALENDAR_LIST_PHRASES
            or text in _GMAIL_LIST_PHRASES
            or text in _DRIVE_LIST_PHRASES
        ):
            return 0.97
        if _DRIVE_SEARCH_RE.match(text) or _CAL_CREATE_RE.match(text):
            return 0.96
        return 0.0

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        google = context.sensors.get("google")
        if google is None:
            return ActionResult(success=False, message="Adaptador Google Workspace não inicializado.")

        if norm in {"status google", "google workspace"}:
            return ActionResult(
                success=True,
                message=google.status_summary(),
                data={"configured": google.is_configured(), "authorized": google.has_active_token()},
            )

        if norm in _AUTH_PHRASES:
            ok, msg = google.authorize_interactive()
            return ActionResult(success=ok, message=msg)

        if norm in _CALENDAR_LIST_PHRASES:
            events, err = google.list_upcoming_events(max_results=6)
            if err:
                return ActionResult(success=False, message=f"{err} (Dica: rode `python main.py --auth-google` ou diga 'autorizar google').")
            if not events:
                return ActionResult(success=True, message="Sua Google Agenda está livre nos próximos compromissos, Senhor.")
            lines = [f"Próximos compromissos no Google Calendar ({len(events)}):"]
            for ev in events:
                lines.append(f"  - {ev.start_iso[:16].replace('T', ' ')} — {ev.summary}")
            return ActionResult(success=True, message="\n".join(lines), data={"events": [e.__dict__ for e in events]})

        if norm in _GMAIL_LIST_PHRASES:
            msgs, err = google.list_unread_messages(max_results=6)
            if err:
                return ActionResult(success=False, message=f"{err} (Dica: rode `python main.py --auth-google` ou diga 'autorizar google').")
            if not msgs:
                return ActionResult(success=True, message="Nenhum e-mail não lido no Gmail agora, Senhor.")
            lines = [f"E-mails não lidos no Gmail ({len(msgs)}):"]
            for m in msgs:
                lines.append(f"  - {m.subject} (de: {m.sender[:45]})")
            return ActionResult(success=True, message="\n".join(lines), data={"emails": [m.__dict__ for m in msgs]})

        if norm in _DRIVE_LIST_PHRASES:
            files, err = google.search_drive_files(query="", max_results=8)
            if err:
                return ActionResult(success=False, message=f"{err} (Dica: rode `python main.py --auth-google` ou diga 'autorizar google').")
            if not files:
                return ActionResult(success=True, message="Nenhum arquivo recente listado no Google Drive.")
            lines = [f"Arquivos recentes no Google Drive ({len(files)}):"]
            for f in files:
                lines.append(f"  - {f.name} ({f.mime_type.split('.')[-1]})")
            return ActionResult(success=True, message="\n".join(lines), data={"files": [f.__dict__ for f in files]})

        if m := _DRIVE_SEARCH_RE.match(norm):
            q = extract_original_tail(raw, m.group(1))
            files, err = google.search_drive_files(query=q, max_results=8)
            if err:
                return ActionResult(success=False, message=f"{err} (Dica: rode `python main.py --auth-google`).")
            if not files:
                return ActionResult(success=True, message=f"Nenhum arquivo encontrado no Google Drive para '{q}'.")
            lines = [f"Resultados no Google Drive para '{q}' ({len(files)}):"]
            for f in files:
                lines.append(f"  - {f.name} — {f.web_view_link or f.id}")
            return ActionResult(success=True, message="\n".join(lines), data={"files": [f.__dict__ for f in files]})

        if _CAL_CREATE_RE.match(norm):
            tail = re.sub(r"^(?:agendar\s+no\s+google|criar\s+evento\s+google)\s+", "", raw, flags=re.IGNORECASE).strip()
            parts = [p.strip() for p in tail.split("|")]
            if len(parts) < 2:
                return ActionResult(
                    success=False,
                    message="Use: criar evento google <quando> | <título> [| <descrição>]",
                )
            start_dt = parse_ptbr_due_datetime(parts[0]) or (local_now() + timedelta(hours=1))
            end_dt = start_dt + timedelta(hours=1)
            ok, msg, created = google.create_calendar_event(
                summary=parts[1],
                start_iso=start_dt.isoformat(),
                end_iso=end_dt.isoformat(),
                description=parts[2] if len(parts) >= 3 else "",
            )
            return ActionResult(success=ok, message=msg, data={"event": created})

        return ActionResult(success=False, message="Comando Google Workspace não reconhecido.")
