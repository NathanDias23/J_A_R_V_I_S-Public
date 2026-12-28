"""Contratos e stubs limpos para futura integração com Google Workspace."""

from integrations.google.contracts import (
    CalendarEvent,
    DriveFileSummary,
    EmailSummary,
    GoogleCalendarAdapter,
    GoogleDriveAdapter,
    GoogleGmailAdapter,
    GoogleWorkspaceFacade,
)

__all__ = [
    "CalendarEvent",
    "DriveFileSummary",
    "EmailSummary",
    "GoogleCalendarAdapter",
    "GoogleDriveAdapter",
    "GoogleGmailAdapter",
    "GoogleWorkspaceFacade",
]
