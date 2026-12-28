"""Adaptadores específicos para controle local em Windows."""

from integrations.windows.document_generator import build_pdf_bytes, save_pdf_document, save_text_document
from integrations.windows.native_os import (
    elevate_jarvis_as_admin,
    empty_recycle_bin,
    get_privilege_info,
    is_admin,
    lock_workstation,
    organize_directory_files,
    query_recycle_bin,
    run_powershell_command,
    schedule_power_action,
)
from integrations.windows.pc_controller import WindowsPCController
from integrations.windows.system_maintenance import PCHealthReport, SystemMaintenanceManager, TempScanSummary

__all__ = [
    "PCHealthReport",
    "SystemMaintenanceManager",
    "TempScanSummary",
    "WindowsPCController",
    "build_pdf_bytes",
    "elevate_jarvis_as_admin",
    "empty_recycle_bin",
    "get_privilege_info",
    "is_admin",
    "lock_workstation",
    "organize_directory_files",
    "query_recycle_bin",
    "run_powershell_command",
    "save_pdf_document",
    "save_text_document",
    "schedule_power_action",
]
