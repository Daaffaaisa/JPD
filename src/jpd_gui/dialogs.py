"""Backwards-compatible public facade re-exporting all Liquid Glass dialog classes and helpers.

Actual implementations live in dedicated single-responsibility modules:
- `jpd_gui.dialog_common`
- `jpd_gui.dialog_add_url`
- `jpd_gui.dialog_consent`
- `jpd_gui.dialog_complete`
- `jpd_gui.dialog_info`
- `jpd_gui.dialog_progress`
- `jpd_gui.dialog_options`
"""

from __future__ import annotations

from typing import Any

from jpd_gui.i18n import format_size_id, format_time_left
from jpd_gui.theme import get_dpi_scale
from jpd_gui.dialog_common import (
    DYNAMIC_ENDPOINT_EXTS,
    MAX_WINDOWS_PATH_LEN,
    WINDOWS_FORBIDDEN_NAME_CHARS,
    WINDOWS_RESERVED_STEMS,
    DialogAction,
    _folder_display_path,
    _format_source_display,
    _is_own_process_foreground,
    _is_valid_http_url,
    _is_writable_folder,
    _nearest_existing_folder,
    _split_initial_name_and_ext,
    _strip_duplicate_ext,
    _validate_base_name,
    _validate_custom_ext,
    format_file_security_warning,
)


def __getattr__(name: str) -> Any:
    """Lazy-loads heavy dialog modules on first access (explicit imports keep PyInstaller static discovery intact)."""
    if name == "AddUrlDialog":
        from jpd_gui.dialog_add_url import AddUrlDialog
        globals()[name] = AddUrlDialog
        return AddUrlDialog
    if name == "BrowserConflictConfirmDialog":
        from jpd_gui.dialog_consent import BrowserConflictConfirmDialog
        globals()[name] = BrowserConflictConfirmDialog
        return BrowserConflictConfirmDialog
    if name == "ClipboardConsentDialog":
        from jpd_gui.dialog_consent import ClipboardConsentDialog
        globals()[name] = ClipboardConsentDialog
        return ClipboardConsentDialog
    if name == "DeleteConfirmDialog":
        from jpd_gui.dialog_consent import DeleteConfirmDialog
        globals()[name] = DeleteConfirmDialog
        return DeleteConfirmDialog
    if name == "DownloadCompleteDialog":
        from jpd_gui.dialog_complete import DownloadCompleteDialog
        globals()[name] = DownloadCompleteDialog
        return DownloadCompleteDialog
    if name == "ExtensionInstallGuideDialog":
        from jpd_gui.dialog_extension_guide import ExtensionInstallGuideDialog
        globals()[name] = ExtensionInstallGuideDialog
        return ExtensionInstallGuideDialog
    if name == "FeedbackDialog":
        from jpd_gui.dialog_feedback import FeedbackDialog
        globals()[name] = FeedbackDialog
        return FeedbackDialog
    if name == "WhatsNewDialog":
        from jpd_gui.dialog_whats_new import WhatsNewDialog
        globals()[name] = WhatsNewDialog
        return WhatsNewDialog
    if name == "DownloadInfoDialog":
        from jpd_gui.dialog_info import DownloadInfoDialog
        globals()[name] = DownloadInfoDialog
        return DownloadInfoDialog
    if name == "DownloadProgressDialog":
        from jpd_gui.dialog_progress import DownloadProgressDialog
        globals()[name] = DownloadProgressDialog
        return DownloadProgressDialog
    if name == "OptionsDialog":
        from jpd_gui.dialog_options import OptionsDialog
        globals()[name] = OptionsDialog
        return OptionsDialog
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "AddUrlDialog",
    "BrowserConflictConfirmDialog",
    "ClipboardConsentDialog",
    "DYNAMIC_ENDPOINT_EXTS",
    "DeleteConfirmDialog",
    "DialogAction",
    "DownloadCompleteDialog",
    "DownloadInfoDialog",
    "DownloadProgressDialog",
    "ExtensionInstallGuideDialog",
    "FeedbackDialog",
    "MAX_WINDOWS_PATH_LEN",
    "OptionsDialog",
    "WhatsNewDialog",
    "WINDOWS_FORBIDDEN_NAME_CHARS",
    "WINDOWS_RESERVED_STEMS",
    "_folder_display_path",
    "_format_source_display",
    "_is_own_process_foreground",
    "_is_valid_http_url",
    "_is_writable_folder",
    "_nearest_existing_folder",
    "_split_initial_name_and_ext",
    "_strip_duplicate_ext",
    "_validate_base_name",
    "_validate_custom_ext",
    "format_file_security_warning",
    "format_size_id",
    "format_time_left",
    "get_dpi_scale",
]
