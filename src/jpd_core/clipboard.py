"""CPU-friendly, privacy-preserving Win32 clipboard monitoring helpers.

Design guarantees:
- Uses `GetClipboardSequenceNumber()` so unchanged clipboards cost ~1 us without opening the clipboard.
- Reads ONLY `CF_UNICODETEXT` (never images, files, or arbitrary binary formats), bounded to `MAX_CLIPBOARD_CHARS` (4096)
  so massive clipboard payloads never allocate large buffers or stall the UI.
- NEVER logs clipboard contents anywhere.
- Single-line valid `http://` or `https://` URLs only; matched against `jpd_core.rules` (`file_types` + `exceptions`)
  plus a lightweight offline Stream HD domain/URL recognizer.
- Tracks internal application copies (`mark_internal_clipboard_copy`) to prevent self-triggering.
- Detects fullscreen foreground windows belonging to other processes so fullscreen games/videos are not interrupted.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time
import urllib.parse
from typing import Optional

from jpd_core.rules import (
    extract_normalized_hostname,
    is_url_excluded,
    matches_file_type,
)
from jpd_core.security import InvalidDownloadUrlError, validate_download_url


MAX_CLIPBOARD_CHARS = 4096
DEFAULT_CLIPBOARD_POLL_MS = 700
CF_UNICODETEXT = 13

# Microsoft Learn: Cloud Clipboard and Clipboard History Formats
# https://learn.microsoft.com/en-us/windows/win32/dataxchg/clipboard-formats#cloud-clipboard-and-clipboard-history-formats
FMT_EXCLUDE_MONITOR_PROCESSING = "ExcludeClipboardContentFromMonitorProcessing"
FMT_CAN_INCLUDE_IN_HISTORY = "CanIncludeInClipboardHistory"
FMT_CAN_UPLOAD_TO_CLOUD = "CanUploadToCloudClipboard"
# Password manager convention (KeePass, Bitwarden, 1Password, etc.)
FMT_CLIPBOARD_VIEWER_IGNORE = "Clipboard Viewer Ignore"

# Setup 64-bit-safe Win32 ctypes bindings
_IS_WIN = sys.platform == "win32"
if _IS_WIN:
    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _u32.GetClipboardSequenceNumber.argtypes = []
    _u32.GetClipboardSequenceNumber.restype = wt.DWORD

    _u32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
    _u32.IsClipboardFormatAvailable.restype = wt.BOOL

    _u32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
    _u32.RegisterClipboardFormatW.restype = wt.UINT

    _u32.OpenClipboard.argtypes = [wt.HWND]
    _u32.OpenClipboard.restype = wt.BOOL

    _u32.CloseClipboard.argtypes = []
    _u32.CloseClipboard.restype = wt.BOOL

    _u32.GetClipboardData.argtypes = [wt.UINT]
    _u32.GetClipboardData.restype = wt.HANDLE

    _k32.GlobalLock.argtypes = [wt.HGLOBAL]
    _k32.GlobalLock.restype = ctypes.c_void_p

    _k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    _k32.GlobalUnlock.restype = wt.BOOL

    _k32.GlobalSize.argtypes = [wt.HGLOBAL]
    _k32.GlobalSize.restype = ctypes.c_size_t

    _u32.GetForegroundWindow.argtypes = []
    _u32.GetForegroundWindow.restype = wt.HWND

    _u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wt.DWORD

    _u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _u32.GetClassNameW.restype = ctypes.c_int

    _u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _u32.GetWindowRect.restype = wt.BOOL

    _u32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
    _u32.MonitorFromWindow.restype = wt.HMONITOR

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("rcMonitor", wt.RECT),
            ("rcWork", wt.RECT),
            ("dwFlags", wt.DWORD),
        ]

    _u32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _u32.GetMonitorInfoW.restype = wt.BOOL
else:
    _u32 = None
    _k32 = None
    _MONITORINFO = None


_SHELL_DESKTOP_CLASSES: frozenset[str] = frozenset(
    {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}
)

_SENSITIVE_FMT_IDS: dict[str, int] = {}


def _get_registered_clipboard_format(name: str) -> int:
    if not _IS_WIN or _u32 is None:
        return 0
    fid = _SENSITIVE_FMT_IDS.get(name)
    if fid is not None:
        return fid
    try:
        fid = int(_u32.RegisterClipboardFormatW(name) or 0)
    except Exception:
        fid = 0
    if fid > 0:
        _SENSITIVE_FMT_IDS[name] = fid
    return fid


def _read_open_clipboard_dword(fmt_id: int) -> Optional[int]:
    """Reads a 4-byte little-endian DWORD from an already-opened clipboard format."""
    if not _IS_WIN or _u32 is None or _k32 is None or fmt_id <= 0:
        return None
    try:
        h_mem = _u32.GetClipboardData(fmt_id)
        if not h_mem:
            return None
        byte_size = int(_k32.GlobalSize(h_mem) or 0)
        if byte_size < 4:
            return None
        ptr = _k32.GlobalLock(h_mem)
        if not ptr:
            return None
        try:
            raw = ctypes.string_at(ptr, 4)
        finally:
            _k32.GlobalUnlock(h_mem)
        return int.from_bytes(raw, byteorder="little", signed=False)
    except Exception:
        return None


def _is_open_clipboard_sensitive() -> bool:
    """Checks sensitive/private clipboard markers on an already-opened Win32 clipboard.

    Skips clipboard items marked sensitive by the source application:
    - `ExcludeClipboardContentFromMonitorProcessing` (presence alone excludes)
    - `Clipboard Viewer Ignore` (presence alone excludes; password manager convention)
    - `CanIncludeInClipboardHistory` == DWORD(0)
    - `CanUploadToCloudClipboard` == DWORD(0)
    """
    if not _IS_WIN or _u32 is None:
        return False
    for presence_name in (FMT_EXCLUDE_MONITOR_PROCESSING, FMT_CLIPBOARD_VIEWER_IGNORE):
        fid = _get_registered_clipboard_format(presence_name)
        if fid > 0 and _u32.IsClipboardFormatAvailable(fid):
            return True
    for dword_name in (FMT_CAN_INCLUDE_IN_HISTORY, FMT_CAN_UPLOAD_TO_CLOUD):
        fid = _get_registered_clipboard_format(dword_name)
        if fid > 0 and _u32.IsClipboardFormatAvailable(fid):
            val = _read_open_clipboard_dword(fid)
            if val is None or val == 0:
                return True
    return False


def get_clipboard_sequence_number() -> int:
    """Returns the Win32 clipboard sequence counter (0 on non-Windows)."""
    if not _IS_WIN or _u32 is None:
        return 0
    try:
        return int(_u32.GetClipboardSequenceNumber())
    except Exception:
        return 0


def read_clipboard_unicode_text(*, max_chars: int = MAX_CLIPBOARD_CHARS) -> Optional[str]:
    """Reads `CF_UNICODETEXT` from the Win32 clipboard, bounded to `max_chars`.

    Returns:
    - `str` if clipboard currently holds Unicode text with length `<= max_chars`.
    - `None` if clipboard does not have `CF_UNICODETEXT` (e.g. image/files/empty),
      if the text exceeds `max_chars`, or if the clipboard is temporarily locked.
    NEVER logs clipboard text.
    """
    if not _IS_WIN or _u32 is None or _k32 is None:
        return None
    limit = max(1, int(max_chars))
    try:
        if not _u32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        # Fast-path exclusion without opening clipboard for presence-only sensitive formats
        for presence_name in (FMT_EXCLUDE_MONITOR_PROCESSING, FMT_CLIPBOARD_VIEWER_IGNORE):
            fid = _get_registered_clipboard_format(presence_name)
            if fid > 0 and _u32.IsClipboardFormatAvailable(fid):
                return None
    except Exception:
        return None

    opened = False
    for attempt in range(2):
        try:
            if _u32.OpenClipboard(None):
                opened = True
                break
        except Exception:
            break
        if attempt == 0:
            time.sleep(0.005)
    if not opened:
        return None

    try:
        # Check sensitive/private clipboard flags BEFORE reading CF_UNICODETEXT
        if _is_open_clipboard_sensitive():
            return None
        h_mem = _u32.GetClipboardData(CF_UNICODETEXT)
        if not h_mem:
            return None
        byte_size = int(_k32.GlobalSize(h_mem) or 0)
        ptr = _k32.GlobalLock(h_mem)
        if not ptr:
            return None
        try:
            # Bounded UTF-16LE read: inspect at most (limit + 1) code units so huge pastes never spike memory
            max_units = limit + 2
            avail_units = (byte_size // 2) if byte_size > 0 else max_units
            read_units = min(avail_units, max_units)
            if read_units <= 0:
                return ""
            raw_bytes = ctypes.string_at(ptr, read_units * 2)
        finally:
            _k32.GlobalUnlock(h_mem)
    except Exception:
        return None
    finally:
        try:
            _u32.CloseClipboard()
        except Exception:
            pass

    try:
        decoded = raw_bytes.decode("utf-16-le", errors="ignore")
    except Exception:
        return None

    nul_idx = decoded.find("\x00")
    if nul_idx >= 0:
        text = decoded[:nul_idx]
    else:
        # No NUL terminator found within read_units
        if len(decoded) > limit:
            return None
        text = decoded

    if len(text) > limit:
        return None
    return text


def is_other_app_fullscreen(*, own_pid: Optional[int] = None) -> bool:
    """Returns True if another application currently owns a fullscreen foreground window.

    Excludes windows owned by `own_pid` (defaults to `os.getpid()`) and Windows shell desktop windows.
    """
    if not _IS_WIN or _u32 is None or _MONITORINFO is None:
        return False
    try:
        fg = _u32.GetForegroundWindow()
        if not fg:
            return False
        pid = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        cur_pid = os.getpid() if own_pid is None else int(own_pid)
        if int(pid.value) == cur_pid:
            return False

        cls_buf = ctypes.create_unicode_buffer(64)
        _u32.GetClassNameW(fg, cls_buf, 64)
        if cls_buf.value in _SHELL_DESKTOP_CLASSES:
            return False

        wrect = wt.RECT()
        if not _u32.GetWindowRect(fg, ctypes.byref(wrect)):
            return False
        if (wrect.right - wrect.left) <= 0 or (wrect.bottom - wrect.top) <= 0:
            return False

        hmon = _u32.MonitorFromWindow(fg, 2)  # MONITOR_DEFAULTTONEAREST
        if not hmon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not _u32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return False

        mrect = mi.rcMonitor
        # Allow 2 px tolerance for borderless fullscreen games/players
        return (
            wrect.left <= mrect.left + 2
            and wrect.top <= mrect.top + 2
            and wrect.right >= mrect.right - 2
            and wrect.bottom >= mrect.bottom - 2
        )
    except Exception:
        return False


def is_own_process_foreground(*, own_pid: Optional[int] = None) -> bool:
    """Returns True if the OS foreground window currently belongs to this process."""
    if not _IS_WIN or _u32 is None:
        return True
    try:
        fg = _u32.GetForegroundWindow()
        if not fg:
            return False
        pid = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        cur_pid = os.getpid() if own_pid is None else int(own_pid)
        return int(pid.value) == cur_pid
    except Exception:
        return False


def _host_is(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def is_supported_stream_hd_url(url: str) -> bool:
    """Lightweight offline recognizer for Stream HD URLs supported by yt-dlp in JPD.

    Matches well-known video/stream hosts + concrete video paths (avoiding bare homepages
    like `https://www.youtube.com/`), as well as direct `.m3u8` / `.mpd` stream manifests.
    """
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False

    host = extract_normalized_hostname(raw)
    if not host:
        return False
    path = (parsed.path or "").strip()
    path_low = path.lower()
    query = urllib.parse.parse_qs(parsed.query or "")

    # Direct HLS / DASH manifest URLs
    if path_low.endswith(".m3u8") or path_low.endswith(".mpd"):
        return True

    # YouTube
    if _host_is(host, "youtube.com"):
        if path_low.startswith("/watch") and bool(query.get("v")):
            return True
        if any(path_low.startswith(p) and len(path_low) > len(p) for p in ("/shorts/", "/live/", "/embed/")):
            return True
        return False
    if host == "youtu.be":
        return len(path.strip("/")) >= 4

    # TikTok
    if _host_is(host, "tiktok.com"):
        if host in ("vm.tiktok.com", "vt.tiktok.com"):
            return len(path.strip("/")) >= 2
        return "/video/" in path_low or path_low.startswith("/t/")

    # Vimeo
    if _host_is(host, "vimeo.com"):
        segs = [s for s in path_low.split("/") if s]
        if any(s.isdigit() for s in segs):
            return True
        return path_low.startswith("/video/") and len(segs) >= 2

    # Instagram Reels / Posts / TV
    if _host_is(host, "instagram.com"):
        return any(path_low.startswith(p) and len(path_low) > len(p) for p in ("/reel/", "/reels/", "/p/", "/tv/"))

    # Facebook Watch / Reels / Videos
    if host == "fb.watch":
        return len(path.strip("/")) >= 2
    if _host_is(host, "facebook.com"):
        return (
            path_low.startswith("/watch")
            or path_low.startswith("/reel/")
            or "/videos/" in path_low
        )

    # X / Twitter status posts (video/media tweets)
    if _host_is(host, "x.com") or _host_is(host, "twitter.com"):
        return "/status/" in path_low

    # Twitch VODs / Clips
    if host == "clips.twitch.tv":
        return len(path.strip("/")) >= 3
    if _host_is(host, "twitch.tv"):
        return path_low.startswith("/videos/") or "/clip/" in path_low

    # Dailymotion / SoundCloud / Bilibili
    if _host_is(host, "dailymotion.com"):
        return path_low.startswith("/video/") and len(path_low) > 7
    if host == "dai.ly":
        return len(path.strip("/")) >= 3
    if _host_is(host, "soundcloud.com"):
        segs = [s for s in path_low.split("/") if s]
        return len(segs) >= 2 and segs[0] not in ("discover", "stream", "search", "you", "upload", "settings")
    if _host_is(host, "bilibili.com"):
        return path_low.startswith("/video/") and len(path_low) > 7
    if host == "b23.tv":
        return len(path.strip("/")) >= 3

    return False


def extract_clipboard_download_url(
    raw_text: Optional[str],
    *,
    file_types: str,
    exceptions: str,
    max_chars: int = MAX_CLIPBOARD_CHARS,
) -> Optional[str]:
    """Validates and filters raw clipboard text into a downloadable URL or `None`.

    Rules:
    - Non-empty string, `<= max_chars`
    - Strictly single-line (no `\\n` or `\\r` inside) and no embedded whitespace
    - Valid `http://` or `https://` URL (`validate_download_url`)
    - NOT excluded by `exceptions` (`jpd_core.rules.is_url_excluded`)
    - Matches `file_types` (`jpd_core.rules.matches_file_type`) OR `is_supported_stream_hd_url`
    """
    if not isinstance(raw_text, str):
        return None
    if len(raw_text) > max_chars:
        return None
    stripped = raw_text.strip()
    if not stripped:
        return None
    if any(ch in stripped for ch in ("\r", "\n", "\t", " ")):
        return None
    try:
        clean_url = validate_download_url(stripped)
    except InvalidDownloadUrlError:
        return None
    if is_url_excluded(clean_url, exceptions):
        return None
    if matches_file_type(clean_url, file_types) or is_supported_stream_hd_url(clean_url):
        return clean_url
    return None


class InternalClipboardGuard:
    """Tracks clipboard writes initiated by JPD itself so the watcher never self-triggers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_text: str = ""
        self._last_seq: int = -1
        self._last_marked_at: float = 0.0

    def mark_copy(self, text: str = "", *, seq: Optional[int] = None) -> None:
        cur_seq = get_clipboard_sequence_number() if seq is None else int(seq)
        with self._lock:
            self._last_text = str(text or "").strip()
            self._last_seq = cur_seq
            self._last_marked_at = time.monotonic()

    def is_internal(self, text: str, *, seq: Optional[int] = None) -> bool:
        norm = str(text or "").strip()
        if not norm:
            return False
        cur_seq = get_clipboard_sequence_number() if seq is None else int(seq)
        with self._lock:
            if not self._last_text:
                return False
            if norm != self._last_text:
                return False
            # Same exact sequence OR within 1.5s of internal clipboard_append (Win32 delayed render/seq bump)
            if cur_seq > 0 and self._last_seq > 0 and abs(cur_seq - self._last_seq) <= 2:
                return True
            if (time.monotonic() - self._last_marked_at) <= 1.5:
                return True
            return False

    def reset(self) -> None:
        with self._lock:
            self._last_text = ""
            self._last_seq = -1
            self._last_marked_at = 0.0


_GLOBAL_CLIPBOARD_GUARD = InternalClipboardGuard()


def mark_internal_clipboard_copy(text: str = "", *, seq: Optional[int] = None) -> None:
    """Marks a clipboard write performed by JPD itself (Copy link, menus, dialogs) to avoid self-triggering."""
    _GLOBAL_CLIPBOARD_GUARD.mark_copy(text, seq=seq)


def is_internal_clipboard_copy(text: str, *, seq: Optional[int] = None) -> bool:
    """Returns True if `(text, seq)` matches a clipboard copy made by JPD itself."""
    return _GLOBAL_CLIPBOARD_GUARD.is_internal(text, seq=seq)


def reset_internal_clipboard_guard() -> None:
    _GLOBAL_CLIPBOARD_GUARD.reset()
