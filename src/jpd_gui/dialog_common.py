"""Shared dialog constants, validation helpers, and facade-aware DPI/Win32 bridges."""

from __future__ import annotations

from enum import Enum
import os
import sys
import urllib.parse
from typing import Any, Optional

from jpd_core.security import (
    evaluate_filename_security,
    get_filename_warning_tier,
)
from jpd_gui.i18n import tr
from jpd_gui.theme import get_dpi_scale as _theme_get_dpi_scale


def get_dpi_scale(widget: Any = None) -> float:
    """Delegates to `jpd_gui.dialogs.get_dpi_scale` when loaded so test monkeypatches apply."""
    mod = sys.modules.get("jpd_gui.dialogs")
    fn = getattr(mod, "get_dpi_scale", None) if mod is not None else None
    if callable(fn) and fn is not get_dpi_scale:
        return fn(widget)
    return _theme_get_dpi_scale(widget)


def resolve_own_process_foreground(*args: Any, **kwargs: Any) -> bool:
    """Delegates to `jpd_gui.dialogs._is_own_process_foreground` so test monkeypatches apply."""
    mod = sys.modules.get("jpd_gui.dialogs")
    fn = getattr(mod, "_is_own_process_foreground", None) if mod is not None else None
    if callable(fn) and fn is not _is_own_process_foreground:
        return bool(fn(*args, **kwargs))
    return _is_own_process_foreground(*args, **kwargs)


class DialogAction(str, Enum):
    START = "START"
    LATER = "LATER"
    CANCEL = "CANCEL"


def format_file_security_warning(
    filename: str,
    *,
    raw_filename: Optional[str] = None,
) -> tuple[str, str]:
    """Single-source localized two-tier warning formatter returning `(tier, message)`.

    `tier` is `"none"`, `"info"`, or `"hard"`.
    """
    is_susp, reason_code, params = evaluate_filename_security(filename, raw_filename=raw_filename)
    tier = get_filename_warning_tier(filename, raw_filename=raw_filename)
    if not is_susp or tier == "none":
        return "none", ""
    if tier == "info":
        return "info", tr("sec_warn_info_program")
    if reason_code == "double_ext":
        return "hard", tr("sec_warn_double_ext", **params)
    if reason_code == "obfuscated_chars":
        return "hard", tr("sec_warn_obfuscated_chars")
    if reason_code == "trailing_dot_space":
        return "hard", tr("sec_warn_trailing_dot_space")
    return "hard", tr("sec_warn_risky_ext", **params)


WINDOWS_FORBIDDEN_NAME_CHARS = set('<>:"/\\|?*')
WINDOWS_RESERVED_STEMS = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
DYNAMIC_ENDPOINT_EXTS = {".php", ".asp", ".aspx", ".jsp", ".jspx", ".cgi", ".do", ".action", ".cfm"}
MAX_WINDOWS_PATH_LEN = 260


def _is_writable_folder(folder_str: str) -> bool:
    p = (folder_str or "").strip()
    if not p:
        return False
    try:
        if any(ord(c) < 32 or c in '*?"<>|' for c in p):
            return False
        abs_p = os.path.abspath(p)
        drive, tail = os.path.splitdrive(abs_p)
        if ":" in tail:
            return False
        if not drive and abs_p.startswith("\\\\"):
            return False
        probe_dir = abs_p
        while probe_dir and not os.path.exists(probe_dir):
            parent = os.path.dirname(probe_dir)
            if parent == probe_dir:
                return False
            probe_dir = parent
        if not probe_dir or not os.path.isdir(probe_dir):
            return False
        return os.access(probe_dir, os.W_OK)
    except Exception:
        return False


def _split_initial_name_and_ext(title: str, url: str) -> tuple[str, str, bool]:
    clean = (title or "").strip()
    is_stream = any(d in (url or "") for d in ["youtube.com", "youtu.be", "tiktok.com", "vimeo.com"])
    stem, raw_ext = os.path.splitext(clean)
    if is_stream:
        if not raw_ext or raw_ext.lower() in DYNAMIC_ENDPOINT_EXTS:
            return (stem or "video"), ".mp4", True
        return (stem or "video"), raw_ext, True
    if not raw_ext or raw_ext.lower() in DYNAMIC_ENDPOINT_EXTS:
        return (stem or "download"), "", False
    return (stem or "download"), raw_ext, True


def _strip_duplicate_ext(base_name: str, ext_with_dot: str) -> str:
    if ext_with_dot and base_name.lower().endswith(ext_with_dot.lower()):
        return base_name[: -len(ext_with_dot)]
    return base_name


def _validate_base_name(raw_base: str, short: bool = False) -> Optional[str]:
    if not raw_base or not raw_base.strip():
        return tr("dlg_info_err_name_empty")
    if raw_base.endswith(".") or raw_base.endswith(" "):
        return tr("dlg_info_err_name_trailing")
    if any(ord(c) < 32 or c in WINDOWS_FORBIDDEN_NAME_CHARS for c in raw_base):
        return tr("dlg_info_err_name_chars")
    first_seg = raw_base.strip().split(".", 1)[0].strip().upper()
    if first_seg in WINDOWS_RESERVED_STEMS:
        return tr("dlg_info_err_name_reserved_short") if short else tr("dlg_info_err_name_reserved")
    return None


def _validate_custom_ext(raw_ext: str) -> tuple[Optional[str], str]:
    s = (raw_ext or "").strip()
    if not s or s == ".":
        return None, ""
    if any(ord(c) < 32 or c in WINDOWS_FORBIDDEN_NAME_CHARS or c.isspace() for c in s):
        return tr("dlg_info_err_ext_invalid"), ""
    clean = s.lstrip(".")
    if not clean or "." in clean or clean.endswith((".", " ")):
        return tr("dlg_info_err_ext_invalid"), ""
    return None, f".{clean}"



def _is_valid_http_url(url: str) -> bool:
    u = (url or "").strip()
    if not u or any(c.isspace() for c in u):
        return False
    if not (u.startswith("http://") or u.startswith("https://")):
        return False
    try:
        from jpd_core.security import validate_download_url

        validate_download_url(u)
        return True
    except Exception:
        return False


def _format_source_display(url: str) -> str:
    """Formats download source without scheme prefix for compact header subtitle."""
    raw = str(url or "").strip()
    if "://" in raw:
        raw = raw.split("://", 1)[1]
    return raw


def _folder_display_path(path: str) -> str:
    """Returns the normalized folder path (with trailing separator) for DownloadCompleteDialog."""
    if not path:
        return ""
    try:
        if os.path.isdir(path):
            d = path
        else:
            d = os.path.dirname(path)
        if not d:
            return ""
        if not d.endswith(("\\", "/")):
            d = d + os.sep
        return d
    except Exception:
        return os.path.dirname(path)


def _is_own_process_foreground(parent: Any = None) -> bool:
    """Returns True on Windows when the OS foreground window belongs to our own process
    and parent is not withdrawn (so activating DownloadCompleteDialog won't steal external focus).
    """
    if sys.platform != "win32":
        return False
    try:
        if parent is not None and hasattr(parent, "winfo_exists") and parent.winfo_exists():
            try:
                if parent.state() in ("withdrawn", "iconic"):
                    return False
            except Exception:
                pass
        import ctypes
        user32 = ctypes.windll.user32
        fg_hwnd = user32.GetForegroundWindow()
        if not fg_hwnd:
            return False
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()
    except Exception:
        return False


def _nearest_existing_folder(path: str) -> Optional[str]:
    if not path:
        return None
    try:
        cur = os.path.dirname(os.path.abspath(path))
        while cur and not os.path.isdir(cur):
            parent = os.path.dirname(cur)
            if parent == cur:
                return None
            cur = parent
        return cur if cur and os.path.isdir(cur) else None
    except Exception:
        return None
