"""Centralized URL, category, filename, handle-verified path, and MOTW security module.

Covers S3c-1 and Langkah 0 security guarantees:
- Strict `http`/`https` URL validation (`validate_download_url`)
- Strict canonical category validation (`validate_client_category`, unknown -> `"Umum"`)
- Single-source dangerous extension catalog (`DANGEROUS_EXEC_EXTS` + `evaluate_filename_security`)
- Basename-only filename sanitization (`sanitize_client_filename`) preserving dangerous/double exts
- Pre-open (`resolve_safe_output_path`) AND post-open handle verification (`GetFinalPathNameByHandleW`
  via `verify_open_file_handle` / `verify_existing_file_in_dir`) closing TOCTOU junction swaps
- Mark of the Web (`apply_mark_of_the_web`) writing `:Zone.Identifier` without query string or userinfo
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import stat
import sys
from typing import IO, Any, Optional
import urllib.parse

logger = logging.getLogger(__name__)


class UnsafePathError(ValueError):
    """Raised when a filename, directory, or open file handle escapes the trusted category path."""


class InvalidDownloadUrlError(ValueError):
    """Raised when a download URL uses a disallowed scheme or contains unsafe characters."""


_BIDI_CHARS_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_WIN_FORBIDDEN_RE = re.compile(r'[<>:"/\\|?*]')

_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"COM{i}" for i in range(0, 10)),
        *(f"LPT{i}" for i in range(0, 10)),
        "COM\u00b9",
        "COM\u00b2",
        "COM\u00b3",
        "LPT\u00b9",
        "LPT\u00b2",
        "LPT\u00b3",
    }
)

CANONICAL_CATEGORIES: tuple[str, ...] = (
    "Video",
    "Musik",
    "Gambar",
    "Program",
    "Dokumen",
    "Berkas Terkompresi",
    "Umum",
)

_CLIENT_CATEGORY_ALIASES: dict[str, str] = {
    "video": "Video",
    "musik": "Musik",
    "music": "Musik",
    "audio": "Musik",
    "gambar": "Gambar",
    "pictures": "Gambar",
    "picture": "Gambar",
    "images": "Gambar",
    "image": "Gambar",
    "foto": "Gambar",
    "photo": "Gambar",
    "program": "Program",
    "programs": "Program",
    "dokumen": "Dokumen",
    "documents": "Dokumen",
    "document": "Dokumen",
    "berkas terkompresi": "Berkas Terkompresi",
    "terkompresi": "Berkas Terkompresi",
    "compressed": "Berkas Terkompresi",
    "archive": "Berkas Terkompresi",
    "zip": "Berkas Terkompresi",
    "umum": "Umum",
    "general": "Umum",
}

# Complete single-source two-tier file security catalog (UI, server, and extension).
# HARD tier (27 extensions): scripts, shell shortcuts, Windows control/handler files, and
# obfuscated/double-extension disguises. Always blocks silent download & requires 2-step confirmation.
HARD_WARNING_EXTENSIONS = frozenset(
    {
        "bat",
        "cmd",
        "ps1",
        "psm1",
        "vbs",
        "vbe",
        "js",
        "jse",
        "wsf",
        "wsh",
        "hta",
        "scr",
        "pif",
        "com",
        "lnk",
        "url",
        "scf",
        "reg",
        "cpl",
        "inf",
        "application",
        "appref-ms",
        "settingcontent-ms",
        "library-ms",
        "sct",
        "shb",
        "msc",
    }
)

# INFO tier (9 extensions): standard Windows program/installer/library formats.
# Shown as a non-blocking single-line info banner (unless disguised with double-ext/RTLO/trailing dots).
INFO_WARNING_EXTENSIONS = frozenset(
    {
        "exe",
        "msi",
        "msp",
        "msix",
        "appx",
        "appxbundle",
        "msixbundle",
        "dll",
        "jar",
    }
)

# Complete union of all executable/script/shortcut/installer/shell extensions.
# Every extension in this set MUST NEVER be hidden or stripped during sanitization.
DANGEROUS_EXEC_EXTS = HARD_WARNING_EXTENSIONS | INFO_WARNING_EXTENSIONS

# Backwards-compatible aliases kept for legacy callers
RISKY_SCRIPT_OR_SHORTCUT_EXTS = DANGEROUS_EXEC_EXTS
INSTALLER_CAUTION_EXTS = INFO_WARNING_EXTENSIONS

DOCUMENT_OR_MEDIA_DECOY_EXTS = frozenset(
    {
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "txt",
        "rtf",
        "csv",
        "jpg",
        "jpeg",
        "png",
        "gif",
        "webp",
        "svg",
        "mp4",
        "mkv",
        "mp3",
        "wav",
        "zip",
        "rar",
        "7z",
    }
)

KNOWN_SAFE_EXTS = frozenset(
    {
        "jpg",
        "jpeg",
        "png",
        "webp",
        "gif",
        "bmp",
        "svg",
        "avif",
        "ico",
        "mp4",
        "mkv",
        "webm",
        "avi",
        "mov",
        "flv",
        "ts",
        "m4v",
        "mp3",
        "m4a",
        "wav",
        "flac",
        "aac",
        "ogg",
        "opus",
        "pdf",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "txt",
        "csv",
        "rtf",
        "epub",
        "zip",
        "rar",
        "7z",
        "tar",
        "gz",
        "bz2",
        "xz",
        "zst",
        "iso",
        "bin",
        "dmg",
        "apk",
        "json",
        "xml",
    }
)

ALL_RECOGNIZED_EXTS = KNOWN_SAFE_EXTS | DANGEROUS_EXEC_EXTS

SCRIPT_ENDPOINT_EXTS = frozenset(
    {"php", "asp", "aspx", "jsp", "jspx", "cgi", "do", "action", "cfm"}
)

CATEGORY_FALLBACK_EXT = {
    "Gambar": ".jpg",
    "Video": ".mp4",
    "Musik": ".mp3",
    "Dokumen": ".pdf",
    "Berkas Terkompresi": ".zip",
    "Program": ".exe",
}


def validate_client_category(raw_category: Any, *, default: str = "Umum") -> str:
    """Validates a client-supplied category strictly to canonical keys; unknown falls back to `default`."""
    safe_default = _CLIENT_CATEGORY_ALIASES.get(str(default or "").strip().lower(), "Umum")
    if not isinstance(raw_category, str):
        return safe_default
    cleaned = raw_category.strip().lower()
    if not cleaned:
        return safe_default
    return _CLIENT_CATEGORY_ALIASES.get(cleaned, safe_default)


def detect_download_category(url: str, title: str = "") -> str:
    """Classifies a download into one of the 7 canonical category keys."""
    lower = f"{url or ''} {title or ''}".lower()
    if any(
        x in lower
        for x in (
            "video",
            ".mp4",
            ".mkv",
            ".webm",
            ".avi",
            ".flv",
            "youtube.com",
            "youtu.be",
            "googlevideo",
            "vimeo",
            "tiktok.com",
            "tiktokcdn",
        )
    ):
        return "Video"
    if any(x in lower for x in (".mp3", ".m4a", ".wav", ".flac", ".aac", "audio")):
        return "Musik"
    if any(
        x in lower
        for x in (
            ".jpg",
            ".jpeg",
            ".png",
            ".webp",
            ".gif",
            ".bmp",
            ".svg",
            ".ico",
            ".avif",
            "image",
            "photo",
            "foto",
            "picture",
        )
    ):
        return "Gambar"
    if any(x in lower for x in (".zip", ".rar", ".7z", ".tar", ".gz")):
        return "Berkas Terkompresi"
    if any(x in lower for x in (".exe", ".msi", ".msp", ".msix", ".appx", ".iso")):
        return "Program"
    if any(x in lower for x in (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt")):
        return "Dokumen"
    return "Umum"


def _detect_raw_filename_obfuscation(raw_value: Optional[str]) -> tuple[bool, str]:
    """Detects RTLO/bidi overrides, control characters, or trailing dots/spaces on a raw filename."""
    if not isinstance(raw_value, str) or not raw_value:
        return False, ""
    if _BIDI_CHARS_RE.search(raw_value) or _CONTROL_CHARS_RE.search(raw_value):
        return True, "obfuscated_chars"
    # Extract the final path segment WITHOUT stripping trailing dots or spaces
    raw_parts = [p for p in re.split(r"[\\/]+", raw_value) if p != ""]
    if raw_parts:
        raw_seg = raw_parts[-1]
        if raw_seg and raw_seg != raw_seg.rstrip(". "):
            return True, "trailing_dot_space"
    return False, ""


def evaluate_filename_security(
    filename: str,
    *,
    raw_filename: Optional[str] = None,
) -> tuple[bool, str, dict[str, str]]:
    """Single-source two-tier filename security evaluator for UI, server, and extension.

    Returns `(is_suspicious, reason_code, format_params)` where `reason_code` is:
    - `"obfuscated_chars"` (RTLO/bidi override or control characters) -> hard tier
    - `"trailing_dot_space"` (trailing dots/spaces spoofing file type) -> hard tier
    - `"double_ext"` with `{"penultimate_ext": ..., "last_ext": ...}` -> hard tier
    - `"risky_ext"` with `{"ext": ...}` -> hard tier if in `HARD_WARNING_EXTENSIONS`,
      info tier if in `INFO_WARNING_EXTENSIONS`
    - `""` when benign.
    """
    for candidate in (raw_filename, filename):
        is_obf, obf_code = _detect_raw_filename_obfuscation(candidate)
        if is_obf:
            return True, obf_code, {"filename": (filename or "").strip()}

    lower = (filename or "").strip().lower()
    parts = [p for p in lower.split(".") if p]
    if len(parts) < 2:
        return False, "", {}

    last_ext = parts[-1]
    if last_ext not in DANGEROUS_EXEC_EXTS:
        return False, "", {}

    if len(parts) >= 3:
        penultimate = parts[-2]
        if (
            penultimate in DOCUMENT_OR_MEDIA_DECOY_EXTS
            or penultimate in KNOWN_SAFE_EXTS
            or penultimate in DANGEROUS_EXEC_EXTS
            or (1 <= len(penultimate) <= 12 and penultimate.isalpha())
        ):
            return True, "double_ext", {"penultimate_ext": penultimate, "last_ext": last_ext}

    return True, "risky_ext", {"ext": last_ext}


def get_filename_warning_tier(
    filename: str,
    *,
    raw_filename: Optional[str] = None,
) -> str:
    """Returns canonical two-tier classification: `'none'`, `'info'`, or `'hard'`."""
    is_susp, reason_code, params = evaluate_filename_security(filename, raw_filename=raw_filename)
    if not is_susp:
        return "none"
    if reason_code in ("double_ext", "obfuscated_chars", "trailing_dot_space"):
        return "hard"
    if reason_code == "risky_ext" and params.get("ext") in INFO_WARNING_EXTENSIONS:
        return "info"
    return "hard"


def get_filename_warning_severity(
    filename: str,
    *,
    raw_filename: Optional[str] = None,
) -> str:
    """Canonical alias for `get_filename_warning_tier` (`'none'`, `'info'`, or `'hard'`)."""
    return get_filename_warning_tier(filename, raw_filename=raw_filename)


_GENERATED_SECURITY_RULES_RE = re.compile(
    r"// === BEGIN_GENERATED_SECURITY_RULES ===[\s\S]*?// === END_GENERATED_SECURITY_RULES ===",
    re.MULTILINE,
)


def generate_extension_security_rules_js() -> str:
    """Generates the single-source JS security rules block consumed by `extension/background.js`."""
    import json

    hard_js = json.dumps(sorted(HARD_WARNING_EXTENSIONS))
    info_js = json.dumps(sorted(INFO_WARNING_EXTENSIONS))
    decoy_js = json.dumps(sorted(DOCUMENT_OR_MEDIA_DECOY_EXTS))
    safe_js = json.dumps(sorted(KNOWN_SAFE_EXTS))
    return (
        "// === BEGIN_GENERATED_SECURITY_RULES ===\n"
        "// Auto-generated from security.py — DO NOT EDIT MANUALLY.\n"
        "const JPD_SECURITY_RULES = {\n"
        f"  hardExtensions: new Set({hard_js}),\n"
        f"  infoExtensions: new Set({info_js}),\n"
        f"  decoyExtensions: new Set({decoy_js}),\n"
        f"  knownSafeExtensions: new Set({safe_js})\n"
        "};\n"
        "// === END_GENERATED_SECURITY_RULES ==="
    )


def sync_extension_security_rules(bg_source: str) -> str:
    """Replaces the generated security rules block in `background.js` with the canonical output from `security.py`."""
    block = generate_extension_security_rules_js()
    if not _GENERATED_SECURITY_RULES_RE.search(bg_source):
        raise ValueError("Missing BEGIN_GENERATED_SECURITY_RULES / END_GENERATED_SECURITY_RULES markers in background.js")
    return _GENERATED_SECURITY_RULES_RE.sub(lambda _m: block, bg_source, count=1)


def validate_download_url(raw_url: Any, *, max_len: int = 4096) -> str:
    """Validates that `raw_url` is a clean `http://` or `https://` URL with a valid host."""
    if not isinstance(raw_url, str):
        raise InvalidDownloadUrlError("URL must be a string")
    u = raw_url.strip()
    if not u:
        raise InvalidDownloadUrlError("Missing URL")
    if len(u) > max_len:
        raise InvalidDownloadUrlError(f"URL exceeds maximum length ({max_len})")
    if _CONTROL_CHARS_RE.search(u) or _BIDI_CHARS_RE.search(u):
        raise InvalidDownloadUrlError("URL contains control or bidirectional override characters")
    if any(ch.isspace() for ch in u):
        raise InvalidDownloadUrlError("URL cannot contain whitespace")

    try:
        parsed = urllib.parse.urlsplit(u)
    except Exception as exc:
        raise InvalidDownloadUrlError(f"Malformed URL: {exc}") from exc

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise InvalidDownloadUrlError(f"Unsupported URL scheme {scheme!r}; only http and https are allowed")
    if not parsed.hostname:
        raise InvalidDownloadUrlError("URL is missing a hostname")

    return u


def _extract_safe_single_segment(raw_value: str) -> str:
    """Extracts the final filename component after stripping UNC, drive letters, paths, ADS, bidi, and control chars."""
    s = _BIDI_CHARS_RE.sub("", raw_value or "")
    s = _CONTROL_CHARS_RE.sub("", s).strip()
    if not s:
        return ""

    if s.startswith("\\\\") or s.startswith("//"):
        s = re.sub(r"^(?:\\\\+|//+ )[^\\/]+[\\/]+[^\\/]+[\\/]*", "", s)
        s = re.sub(r"^(?:\\\\+|//+)[^\\/]+[\\/]+[^\\/]+[\\/]*", "", s)

    if re.match(r"^[A-Za-z]:[\\/]", s) or re.match(r"^[A-Za-z]:[^:\\/]+\.[A-Za-z0-9-]{1,20}(?::.*)?$", s):
        s = s[2:]

    parts = [p for p in re.split(r"[\\/]+", s) if p]
    if not parts:
        return ""
    seg = parts[-1]
    if seg in (".", ".."):
        return ""

    if ":" in seg:
        seg = seg.split(":", 1)[0]

    seg = _WIN_FORBIDDEN_RE.sub("_", seg)
    seg = seg.lstrip(" ").rstrip(". ")
    if seg in ("", ".", ".."):
        return ""
    return seg


def _escape_reserved_windows_name(name: str) -> str:
    if not name:
        return name
    first_part = name.split(".", 1)[0].strip(" .")
    if first_part.upper() in _WINDOWS_RESERVED_NAMES:
        return f"_{name}"
    return name


def _clamp_filename_preserving_ext(name: str, max_len: int) -> str:
    if len(name) <= max_len:
        return name

    parts = name.split(".")
    ext_suffix = ""
    if len(parts) >= 3 and 1 <= len(parts[-1]) <= 20 and 1 <= len(parts[-2]) <= 16:
        cand_suffix = f".{parts[-2]}.{parts[-1]}"
        if len(cand_suffix) < max_len - 4:
            ext_suffix = cand_suffix
    if not ext_suffix and len(parts) >= 2 and 1 <= len(parts[-1]) <= 20:
        cand_suffix = f".{parts[-1]}"
        if len(cand_suffix) < max_len - 4:
            ext_suffix = cand_suffix

    budget = max(1, max_len - len(ext_suffix))
    stem = name[: len(name) - len(ext_suffix)][:budget].rstrip(". ")
    if not stem or stem in (".", ".."):
        stem = "download"[:budget]
    combined = _escape_reserved_windows_name(f"{stem}{ext_suffix}")
    if len(combined) > max_len:
        stem = stem[: max(1, max_len - len(ext_suffix) - 1)].rstrip(". ") or "f"
        combined = _escape_reserved_windows_name(f"{stem}{ext_suffix}")
    return combined


def sanitize_client_filename(
    raw_title: Any,
    *,
    url: str = "",
    category: str = "",
    default_stem: str = "download",
    max_len: int = 200,
) -> str:
    """Produces a safe, single-segment Windows filename<=`max_len` without hiding dangerous extensions."""
    raw_str = str(raw_title) if raw_title is not None else ""
    url_str = str(url or "")
    parsed_url_host = ""
    parsed_url_path_seg = ""
    if url_str:
        try:
            _pu = urllib.parse.urlsplit(url_str)
            parsed_url_host = (_pu.hostname or "").strip().lower()
            parsed_url_path_seg = _extract_safe_single_segment(urllib.parse.unquote(_pu.path or ""))
        except Exception:
            parsed_url_host = ""
            parsed_url_path_seg = ""

    # If raw_title itself is an HTTP(S) URL (e.g. a bare domain like `https://www.google.com`),
    # extract ONLY its path component so a `.com` TLD in the hostname is never treated as a `.com` executable.
    raw_trimmed = raw_str.strip()
    if re.match(r"^https?://", raw_trimmed, re.IGNORECASE):
        try:
            _rt = urllib.parse.urlsplit(raw_trimmed)
            raw_str = urllib.parse.unquote(_rt.path or "")
        except Exception:
            raw_str = ""

    clean = _extract_safe_single_segment(raw_str)
    # Likewise, if raw_title is simply the bare hostname of a pathless URL (e.g. "www.google.com"),
    # do not turn the domain name into a `.com` executable filename.
    if clean and parsed_url_host and not parsed_url_path_seg and clean.lower() == parsed_url_host:
        clean = ""
    norm_cat = validate_client_category(category, default="") if category else ""

    has_recognized_ext = False
    if "." in clean:
        ext_part = clean.rsplit(".", 1)[-1].lower()
        if ext_part in ALL_RECOGNIZED_EXTS:
            has_recognized_ext = True
        elif ext_part in SCRIPT_ENDPOINT_EXTS:
            clean = clean.rsplit(".", 1)[0].rstrip(". ")

    if not has_recognized_ext:
        url_str = str(url or "")
        is_stream = any(
            d in url_str.lower()
            for d in ("youtube.com", "youtu.be", "tiktok.com", "vimeo.com", "googlevideo", "tiktokcdn")
        )
        if is_stream:
            ext = CATEGORY_FALLBACK_EXT.get(norm_cat, ".mp4")
            base = clean or "video"
            clean = f"{base}{ext}"
            has_recognized_ext = True
        else:
            url_seg = ""
            if url_str:
                try:
                    parsed = urllib.parse.urlsplit(url_str)
                    unquoted_path = urllib.parse.unquote(parsed.path or "")
                    url_seg = _extract_safe_single_segment(unquoted_path)
                except Exception:
                    url_seg = ""

            if url_seg and "." in url_seg:
                u_ext = url_seg.rsplit(".", 1)[-1].lower()
                u_stem = url_seg.rsplit(".", 1)[0].rstrip(". ")
                if u_ext in ALL_RECOGNIZED_EXTS:
                    base = clean or u_stem or "download"
                    clean = f"{base}.{u_ext}"
                    has_recognized_ext = True
                elif u_ext in SCRIPT_ENDPOINT_EXTS and not clean and u_stem:
                    clean = u_stem
            elif url_seg and not clean:
                clean = url_seg

            if not has_recognized_ext and norm_cat in CATEGORY_FALLBACK_EXT:
                ext = CATEGORY_FALLBACK_EXT[norm_cat]
                base = clean or _extract_safe_single_segment(default_stem) or "download"
                if base.lower().endswith(ext.lower()):
                    clean = base
                else:
                    clean = f"{base}{ext}"
                has_recognized_ext = True

    if not clean:
        clean = _extract_safe_single_segment(default_stem) or "download"

    clean = _escape_reserved_windows_name(clean)
    clean = _clamp_filename_preserving_ext(clean, max(16, int(max_len)))
    clean = clean.lstrip(" ").rstrip(". ")
    if not clean or clean in (".", ".."):
        clean = "download"
    return clean


def _win_fs_path(path: str) -> str:
    """Adds Windows extended-length prefix (\\\\?\\) when a path approaches MAX_PATH."""
    abs_p = os.path.abspath(_strip_extended_win_prefix(path))
    if os.name == "nt" and len(abs_p) >= 240 and not abs_p.startswith("\\\\?\\"):
        if abs_p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_p[2:]
        return "\\\\?\\" + abs_p
    return abs_p


def _is_reparse_or_symlink(path: str) -> bool:
    try:
        fs_p = _win_fs_path(path)
        if os.path.islink(fs_p):
            return True
        st = os.lstat(fs_p)
        if getattr(st, "st_reparse_tag", 0) != 0:
            return True
    except OSError:
        return False
    return False


def _strip_extended_win_prefix(p: str) -> str:
    if p.startswith("\\\\?\\UNC\\"):
        return "\\" + p[7:]
    if p.startswith("\\\\?\\"):
        return p[4:]
    return p


if sys.platform == "win32":
    from ctypes import wintypes as _wt

    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _GetFinalPathNameByHandleW = _KERNEL32.GetFinalPathNameByHandleW
    _GetFinalPathNameByHandleW.argtypes = [_wt.HANDLE, _wt.LPWSTR, _wt.DWORD, _wt.DWORD]
    _GetFinalPathNameByHandleW.restype = _wt.DWORD
else:
    _GetFinalPathNameByHandleW = None


def get_final_path_by_handle(fh: IO[Any]) -> str:
    """Resolves the kernel-verified final filesystem path of an open file handle (`GetFinalPathNameByHandleW`)."""
    if sys.platform == "win32" and _GetFinalPathNameByHandleW is not None:
        import msvcrt

        osf = msvcrt.get_osfhandle(fh.fileno())
        buf_len = 512
        buf = ctypes.create_unicode_buffer(buf_len)
        res = _GetFinalPathNameByHandleW(osf, buf, buf_len, 0x0)
        if res >= buf_len:
            buf = ctypes.create_unicode_buffer(res + 2)
            res = _GetFinalPathNameByHandleW(osf, buf, res + 2, 0x0)
        if res == 0:
            err = ctypes.get_last_error()
            raise UnsafePathError(f"GetFinalPathNameByHandleW failed (winerr={err})")
        return os.path.abspath(_strip_extended_win_prefix(buf.value))

    name = getattr(fh, "name", "")
    if not isinstance(name, str) or not name:
        raise UnsafePathError("Cannot determine path from open file handle")
    return os.path.realpath(name)


def verify_directory_not_reparse(dir_path: str) -> str:
    """Ensures `dir_path` is not a symlink or NTFS junction and returns its canonical realpath."""
    if not isinstance(dir_path, str) or not dir_path.strip():
        raise UnsafePathError("Missing destination directory")
    abs_dir = os.path.abspath(_strip_extended_win_prefix(dir_path))
    fs_dir = _win_fs_path(abs_dir)
    if os.path.lexists(fs_dir) and _is_reparse_or_symlink(fs_dir):
        raise UnsafePathError(f"Destination directory is a symlink or NTFS junction: {abs_dir}")
    return _strip_extended_win_prefix(os.path.realpath(fs_dir))


def verify_open_file_handle(
    fh: IO[Any],
    trusted_dir_real: str,
    *,
    expected_dir_path: Optional[str] = None,
    allow_subdir: bool = False,
) -> str:
    """Verifies AFTER opening/creating `fh` that its kernel handle resolves strictly inside `trusted_dir_real`."""
    if expected_dir_path:
        fs_exp = _win_fs_path(expected_dir_path)
        if os.path.lexists(fs_exp) and _is_reparse_or_symlink(fs_exp):
            raise UnsafePathError(f"Directory swapped to symlink or NTFS junction: {expected_dir_path}")

    final_path = _strip_extended_win_prefix(get_final_path_by_handle(fh))
    trusted_norm = _strip_extended_win_prefix(os.path.abspath(trusted_dir_real))

    try:
        common = os.path.commonpath([trusted_norm, final_path])
    except ValueError as exc:
        raise UnsafePathError(f"Open handle escaped onto another volume: {final_path}") from exc

    if os.path.normcase(common) != os.path.normcase(trusted_norm):
        raise UnsafePathError(
            f"TOCTOU escape blocked: handle resolved to {final_path!r} outside {trusted_norm!r}"
        )
    if not allow_subdir and os.path.normcase(os.path.dirname(final_path)) != os.path.normcase(trusted_norm):
        raise UnsafePathError(
            f"TOCTOU escape blocked: handle parent {os.path.dirname(final_path)!r} != {trusted_norm!r}"
        )
    return final_path


def verify_existing_file_in_dir(
    file_path: str,
    trusted_dir_real: str,
    *,
    expected_dir_path: Optional[str] = None,
) -> str:
    """Verifies an existing finalized file on disk is neither a reparse point nor outside `trusted_dir_real`."""
    clean_p = _strip_extended_win_prefix(os.path.abspath(file_path))
    fs_p = _win_fs_path(clean_p)
    if _is_reparse_or_symlink(fs_p):
        raise UnsafePathError(f"Final file is a symlink or NTFS reparse point: {clean_p}")
    with open(fs_p, "rb") as fh:
        return verify_open_file_handle(
            fh,
            trusted_dir_real,
            expected_dir_path=expected_dir_path,
            allow_subdir=False,
        )


def validate_temp_dir(
    raw_path: str,
    *,
    required_bytes: int = 0,
    min_free_bytes: int = 1024 * 1024,
    create_if_missing: bool = False,
) -> tuple[bool, str, str]:
    """Validates a configured temporary directory (exists/creatable, not reparse, writable, sufficient space).

    Empty string is valid and signifies storing `.jpd_<task_id>` inside each download's output folder.
    Returns `(ok, error_code, detail)` where `error_code` is one of:
    `""`, `"invalid_path"`, `"not_a_directory"`, `"reparse_point"`, `"not_creatable"`,
    `"not_writable"`, `"insufficient_space"`.
    """
    import shutil
    import threading

    cleaned = str(raw_path or "").strip()
    if not cleaned:
        return True, "", ""

    if _CONTROL_CHARS_RE.search(cleaned):
        return False, "invalid_path", "Path contains control characters"

    # Reject forbidden Windows path characters outside drive prefix (e.g. C:\...)
    tail = cleaned[2:] if (os.name == "nt" and len(cleaned) >= 2 and cleaned[1] == ":" and cleaned[0].isalpha()) else cleaned
    if any(ch in tail for ch in ('<', '>', '"', '|', '?', '*', ':')):
        return False, "invalid_path", "Path contains invalid characters"

    try:
        abs_p = os.path.abspath(_strip_extended_win_prefix(cleaned))
    except Exception as exc:
        return False, "invalid_path", str(exc)

    fs_p = _win_fs_path(abs_p)

    # Check existing path vs nearest existing ancestor
    if os.path.lexists(fs_p):
        if _is_reparse_or_symlink(fs_p):
            return False, "reparse_point", f"Temporary folder cannot be a symlink or NTFS junction: {abs_p}"
        if not os.path.isdir(fs_p):
            return False, "not_a_directory", f"Path is a file, not a folder: {abs_p}"
        probe_dir = abs_p
    else:
        # Walk up to nearest existing ancestor to check creatability & writability without leaving stray empty dirs
        anc = os.path.dirname(abs_p)
        while anc and not os.path.lexists(_win_fs_path(anc)):
            parent = os.path.dirname(anc)
            if parent == anc:
                break
            anc = parent
        fs_anc = _win_fs_path(anc) if anc else ""
        if not anc or not os.path.lexists(fs_anc):
            return False, "not_creatable", f"Drive or parent folder does not exist: {abs_p}"
        if _is_reparse_or_symlink(fs_anc):
            return False, "reparse_point", f"Parent folder is a symlink or NTFS junction: {anc}"
        if not os.path.isdir(fs_anc):
            return False, "not_creatable", f"Parent path is not a folder: {anc}"

        if create_if_missing:
            try:
                os.makedirs(fs_p, exist_ok=True)
                verify_directory_not_reparse(abs_p)
                probe_dir = abs_p
            except UnsafePathError as exc:
                return False, "reparse_point", str(exc)
            except OSError as exc:
                return False, "not_creatable", str(exc)
        else:
            probe_dir = anc

    # Write-permission probe (atomic create + immediate delete)
    probe_name = f".jpd_write_probe_{os.getpid()}_{threading.get_ident()}"
    probe_file = _win_fs_path(os.path.join(probe_dir, probe_name))
    try:
        with open(probe_file, "wb") as fh:
            fh.write(b"ok")
    except OSError as exc:
        return False, "not_writable", str(exc)
    finally:
        try:
            if os.path.exists(probe_file):
                os.remove(probe_file)
        except OSError:
            pass

    # Disk space check
    needed = max(int(required_bytes or 0), int(min_free_bytes or 0))
    if needed > 0:
        try:
            free_b = int(shutil.disk_usage(_win_fs_path(probe_dir)).free)
            if free_b < needed:
                return False, "insufficient_space", f"Need {needed} bytes, available {free_b} bytes"
        except OSError as exc:
            return False, "not_creatable", str(exc)

    return True, "", ""


def resolve_safe_output_path(
    category_dir: str,
    filename: str,
    *,
    trusted_root: Optional[str] = None,
) -> str:
    """Resolves `category_dir / filename` and rejects traversal, ADS, symlink, or NTFS junction escapes."""
    if not isinstance(category_dir, str) or not category_dir.strip():
        raise UnsafePathError("Missing category directory")
    if not isinstance(filename, str) or not filename:
        raise UnsafePathError("Missing filename")

    if (
        "/" in filename
        or "\\" in filename
        or ":" in filename
        or filename in (".", "..")
        or filename.endswith((".", " "))
        or _CONTROL_CHARS_RE.search(filename)
        or _BIDI_CHARS_RE.search(filename)
        or os.path.basename(filename) != filename
    ):
        raise UnsafePathError(f"Unsafe filename rejected: {filename!r}")

    first_comp = filename.split(".", 1)[0].strip(" .")
    if first_comp.upper() in _WINDOWS_RESERVED_NAMES:
        raise UnsafePathError(f"Reserved Windows device name rejected: {filename!r}")

    abs_cat = os.path.abspath(category_dir)

    if trusted_root is not None:
        abs_root = os.path.abspath(trusted_root)
        root_real = os.path.realpath(abs_root)
        cat_real_prelim = os.path.realpath(abs_cat)
        try:
            common_r = os.path.commonpath([root_real, cat_real_prelim])
        except ValueError as exc:
            raise UnsafePathError("Category folder is on a different drive from trusted root") from exc
        if os.path.normcase(common_r) != os.path.normcase(root_real):
            raise UnsafePathError("Category folder escapes trusted root")

        cur = abs_cat
        while True:
            if os.path.lexists(cur) and _is_reparse_or_symlink(cur):
                raise UnsafePathError(f"Reparse point or junction rejected: {cur}")
            if os.path.normcase(cur) == os.path.normcase(abs_root):
                break
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent

    if os.path.lexists(abs_cat) and _is_reparse_or_symlink(abs_cat):
        raise UnsafePathError(f"Category directory cannot be a symlink or junction: {abs_cat}")

    cat_real = _strip_extended_win_prefix(os.path.realpath(abs_cat))
    candidate = os.path.join(cat_real, filename)

    for probe_p in (candidate, f"{candidate}.part"):
        if os.path.lexists(probe_p):
            if _is_reparse_or_symlink(probe_p):
                raise UnsafePathError(f"Target file is a symlink or NTFS reparse point: {probe_p}")
            try:
                st_p = os.lstat(probe_p)
                if stat.S_ISDIR(st_p.st_mode):
                    raise UnsafePathError(f"Target file collides with an existing directory: {probe_p}")
            except OSError:
                pass

    target_real = _strip_extended_win_prefix(os.path.realpath(candidate))
    try:
        common = os.path.commonpath([cat_real, target_real])
    except ValueError as exc:
        raise UnsafePathError("Target path escaped onto another drive") from exc

    if os.path.normcase(common) != os.path.normcase(cat_real):
        raise UnsafePathError(f"Target path escaped category directory: {target_real}")
    if os.path.normcase(os.path.dirname(target_real)) != os.path.normcase(cat_real):
        raise UnsafePathError(f"Target parent differs from category directory: {target_real}")
    if os.path.normcase(os.path.basename(target_real)) != os.path.normcase(filename):
        raise UnsafePathError(f"Target basename altered during resolution: {target_real}")

    return target_real


def validate_cli_output_path(raw_output: str) -> str:
    """Validates an explicit CLI `-o/--output` path for control chars, ADS, reserved names, and symlinks."""
    if not isinstance(raw_output, str) or not raw_output.strip():
        raise UnsafePathError("Output path cannot be empty")
    if _CONTROL_CHARS_RE.search(raw_output) or _BIDI_CHARS_RE.search(raw_output):
        raise UnsafePathError("Output path contains control or bidirectional characters")

    abs_out = os.path.abspath(raw_output)
    parent = os.path.dirname(abs_out)
    base = os.path.basename(abs_out)
    if not base or base in (".", "..") or ":" in base or base.endswith((".", " ")):
        raise UnsafePathError(f"Invalid output filename: {base!r}")
    if base.split(".", 1)[0].strip(" .").upper() in _WINDOWS_RESERVED_NAMES:
        raise UnsafePathError(f"Reserved Windows device name rejected: {base!r}")
    return resolve_safe_output_path(parent, base)


_PROTOCOL_FORBIDDEN_RAW_RE = re.compile(r'[\s"\'<>|^`]')
_BAD_PERCENT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_ALLOWED_PROTOCOL_QUERY_KEYS: frozenset[str] = frozenset({"url", "title", "referer"})


def parse_protocol_invocation(raw_uri: str, *, max_len: int = 2048) -> tuple[str, str, str]:
    """Parses `justpressdownload://download?url=...&title=...&referer=...` with strict shell-injection guards."""
    if not isinstance(raw_uri, str) or not raw_uri:
        raise InvalidDownloadUrlError("Empty protocol URI")
    if len(raw_uri) > max_len:
        raise InvalidDownloadUrlError("Protocol URI exceeds maximum length")
    if _CONTROL_CHARS_RE.search(raw_uri) or _BIDI_CHARS_RE.search(raw_uri):
        raise InvalidDownloadUrlError("Protocol URI contains control or bidirectional characters")
    if _PROTOCOL_FORBIDDEN_RAW_RE.search(raw_uri):
        raise InvalidDownloadUrlError("Protocol URI contains forbidden whitespace, quotes, or shell metacharacters")
    if _BAD_PERCENT_RE.search(raw_uri):
        raise InvalidDownloadUrlError("Malformed percent-encoding in protocol URI")

    parsed = urllib.parse.urlsplit(raw_uri)
    if (parsed.scheme or "").lower() != "justpressdownload":
        raise InvalidDownloadUrlError(f"Unexpected protocol scheme: {parsed.scheme!r}")
    if (parsed.netloc or "").lower() != "download":
        raise InvalidDownloadUrlError(f"Unexpected protocol authority: {parsed.netloc!r}")
    if parsed.path not in ("", "/"):
        raise InvalidDownloadUrlError(f"Unexpected protocol path: {parsed.path!r}")
    if parsed.fragment:
        raise InvalidDownloadUrlError("Protocol URI must not include a URL fragment")
    if not parsed.query:
        raise InvalidDownloadUrlError("Protocol URI missing query parameters")

    try:
        pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise InvalidDownloadUrlError(f"Malformed protocol query string: {exc}") from exc

    qmap: dict[str, str] = {}
    for k, v in pairs:
        if k not in _ALLOWED_PROTOCOL_QUERY_KEYS:
            raise InvalidDownloadUrlError(f"Unsupported protocol query parameter: {k!r}")
        if k in qmap:
            raise InvalidDownloadUrlError(f"Duplicate protocol query parameter: {k!r}")
        qmap[k] = v

    target_url = validate_download_url(qmap.get("url", ""))
    raw_title = qmap.get("title", "")
    clean_title = sanitize_client_filename(raw_title, url=target_url) if raw_title else ""

    raw_ref = qmap.get("referer", "").strip()
    clean_ref = ""
    if raw_ref:
        clean_ref = validate_download_url(raw_ref)

    return target_url, clean_title, clean_ref


def parse_protocol_argv(argv: list[str] | tuple[str, ...], *, max_len: int = 2048) -> tuple[str, str, str]:
    """Enforces exact single-URI CLI invocation `[exe, 'justpressdownload://download?...']`."""
    if not isinstance(argv, (list, tuple)) or len(argv) != 2:
        raise InvalidDownloadUrlError(
            f"Protocol handler requires exactly 1 URI argument (received {len(argv) - 1 if isinstance(argv, (list, tuple)) else 0})"
        )
    return parse_protocol_invocation(argv[1], max_len=max_len)


def strip_url_for_motw(raw_url: Any) -> str:
    """Strips query string, fragment, and userinfo (`user:pass@`) from an `http`/`https` URL for MOTW."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        return ""
    u = _BIDI_CHARS_RE.sub("", _CONTROL_CHARS_RE.sub("", raw_url.strip()))
    try:
        parsed = urllib.parse.urlsplit(u)
    except Exception:
        return ""
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return ""
    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port is not None else host
    path = parsed.path or "/"
    return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))


def apply_mark_of_the_web(
    file_path: str,
    *,
    host_url: str,
    referrer_url: str = "",
    enabled: Optional[bool] = None,
) -> bool:
    """Writes Windows Mark of the Web (`:Zone.Identifier`) with ZoneId=3 and sanitized URLs.

    - Never leaks query strings, fragments, or userinfo (`user:pass@`).
    - Never overwrites an existing `:Zone.Identifier` stream (`"xb"` exclusive creation).
    - Fails silently at `DEBUG` log level on filesystems without NTFS ADS support (FAT/exFAT).
    """
    if enabled is None:
        try:
            from jpd_gui.settings import settings

            enabled = settings.get_write_motw()
        except Exception:
            enabled = True
    if not enabled:
        logger.debug("MOTW disabled by settings; skipping Zone.Identifier for %s", file_path)
        return False

    if os.name != "nt":
        logger.debug("Non-Windows platform; skipping Zone.Identifier for %s", file_path)
        return False

    if not isinstance(file_path, str) or not file_path.strip():
        return False
    abs_file = _strip_extended_win_prefix(os.path.abspath(file_path))
    if not os.path.isfile(_win_fs_path(abs_file)):
        return False

    clean_host = strip_url_for_motw(host_url)
    clean_ref = strip_url_for_motw(referrer_url)

    lines = ["[ZoneTransfer]", "ZoneId=3"]
    if clean_ref:
        lines.append(f"ReferrerUrl={clean_ref}")
    if clean_host:
        lines.append(f"HostUrl={clean_host}")
    payload = ("\r\n".join(lines) + "\r\n").encode("utf-8")

    ads_target = abs_file
    if len(ads_target) >= 248 and not ads_target.startswith("\\\\?\\"):
        ads_target = "\\\\?\\" + ads_target
    ads_stream_path = f"{ads_target}:Zone.Identifier"

    try:
        if os.path.exists(ads_stream_path):
            logger.debug("Zone.Identifier already exists on %s; keeping existing stream", abs_file)
            return False
        with open(ads_stream_path, "xb") as ads_fh:
            ads_fh.write(payload)
        return True
    except FileExistsError:
        logger.debug("Zone.Identifier already exists on %s; keeping existing stream", abs_file)
        return False
    except OSError as exc:
        logger.debug(
            "Skipping Zone.Identifier on %s (filesystem may lack ADS support): %s",
            abs_file,
            exc,
        )
        return False


_LOG_URL_RE = re.compile(
    r"\b(?:https?|wss?|ftp|justpressdownload)://[^\s\"'<>]+",
    re.IGNORECASE,
)
_LOG_HTTP_REQ_TARGET_RE = re.compile(
    r"\b(GET|HEAD|POST|PUT|DELETE|OPTIONS|PATCH)(\s+)(/[^\s\"'?#]*)[?#][^\s\"']*",
)
_LOG_IPC_TOKEN_RE = re.compile(
    r"\bv1\.[a-z0-9_]{2,24}\.[0-9a-fA-F]{6,20}\.[A-Za-z0-9_-]{24,80}\b",
)
_LOG_QUOTED_SECRET_KV_RE = re.compile(
    r"(['\"])(x-jpd-token|cookie|set-cookie|authorization|proxy-authorization|proofkey|proof_key|ipc_secret)\1(\s*:\s*)(['\"])[^'\"]*\4",
    re.IGNORECASE,
)
_LOG_SINGLE_SECRET_KV_RE = re.compile(
    r"\b(X-JPD-Token|proofKey|proof_key|ipc_secret)(\s*[:=]\s*)(?!<redacted>)([^\s|,\"'}\]]+)",
    re.IGNORECASE,
)
_LOG_HEADER_SECRET_KV_RE = re.compile(
    r"\b(Cookie|Set-Cookie|Authorization|Proxy-Authorization)(\s*[:=]\s*)(?!<redacted>)([^\r\n|\"'}\]]+)",
    re.IGNORECASE,
)
_LOG_QUERY_SECRET_KV_RE = re.compile(
    r"([?&](?:token|access_token|auth|sig|signature|key|api_key|apikey|secret|password|passwd|session|sid|cookie|jwt|x-amz-signature|x-amz-security-token|x-goog-signature)=)(?!<redacted>)([^&\s\"'<>)\],;]+)",
    re.IGNORECASE,
)
_LOG_SCRUBBER_LOCK = threading.Lock() if "threading" in globals() else None
_LOG_SCRUBBER_INSTALLED = False


def redact_url_for_log(raw_url: Optional[str]) -> str:
    """Strips query strings, fragments, and userinfo credentials from a URL before logging."""
    if not raw_url:
        return ""
    u = _BIDI_CHARS_RE.sub("", _CONTROL_CHARS_RE.sub("", str(raw_url).strip()))
    if not u:
        return ""
    try:
        parsed = urllib.parse.urlsplit(u)
        scheme = (parsed.scheme or "").lower()
        if scheme and (parsed.hostname or scheme == "justpressdownload"):
            host = parsed.hostname or ""
            if ":" in host and not host.startswith("["):
                host = f"[{host}]"
            try:
                port = parsed.port
            except ValueError:
                port = None
            netloc = f"{host}:{port}" if (host and port is not None) else host
            path = parsed.path or ""
            return urllib.parse.urlunsplit((scheme, netloc, path, "", ""))
    except Exception:
        pass
    # Fallback for malformed URLs: drop userinfo and anything after ? or #
    u = re.sub(r"://[^/?#\s@]+@", "://", u, count=1)
    return re.split(r"[?#]", u, maxsplit=1)[0]


def _replace_url_match_in_log(match: re.Match[str]) -> str:
    full = match.group(0)
    trimmed = full.rstrip(".,;:)]}")
    suffix = full[len(trimmed) :]
    return redact_url_for_log(trimmed) + suffix


def scrub_secrets_from_log_text(text: Any) -> str:
    """Redacts URL query/fragment/userinfo secrets, IPC tokens, proof keys, and auth/cookie headers."""
    if text is None:
        return ""
    s = str(text)
    if not s:
        return s
    s = _LOG_QUOTED_SECRET_KV_RE.sub(r"\1\2\1\3\4<redacted>\4", s)
    s = _LOG_SINGLE_SECRET_KV_RE.sub(r"\1\2<redacted>", s)
    s = _LOG_HEADER_SECRET_KV_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}<redacted>" + (" " if m.group(3).endswith(" ") else ""),
        s,
    )
    s = _LOG_IPC_TOKEN_RE.sub("v1.<redacted-token>", s)
    s = _LOG_URL_RE.sub(_replace_url_match_in_log, s)
    s = _LOG_HTTP_REQ_TARGET_RE.sub(r"\1\2\3", s)
    s = _LOG_QUERY_SECRET_KV_RE.sub(r"\1<redacted>", s)
    return s


def _scrub_log_record_inplace(record: logging.LogRecord) -> None:
    """Scrubs both formatted message and any attached exception traceback on a LogRecord."""
    try:
        rendered = record.getMessage()
        record.msg = scrub_secrets_from_log_text(rendered)
        record.args = None
    except Exception:
        pass
    try:
        if record.exc_info:
            import traceback as _tb

            exc_txt = "".join(_tb.format_exception(*record.exc_info)).rstrip()
            record.exc_text = scrub_secrets_from_log_text(exc_txt)
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = scrub_secrets_from_log_text(record.exc_text)
    except Exception:
        pass


class SecretScrubbingLogFilter(logging.Filter):
    """Logging filter that scrubs URL query secrets, userinfo, tokens, and cookies from LogRecords."""

    def filter(self, record: logging.LogRecord) -> bool:
        _scrub_log_record_inplace(record)
        return True


def install_global_log_scrubber() -> None:
    """Installs process-wide LogRecord scrubbing across all Python loggers (including `urllib3`)."""
    global _LOG_SCRUBBER_INSTALLED
    if _LOG_SCRUBBER_INSTALLED:
        return
    prev_factory = logging.getLogRecordFactory()
    if getattr(prev_factory, "_jpd_log_scrubber", False):
        _LOG_SCRUBBER_INSTALLED = True
        return

    def _scrubbing_record_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = prev_factory(*args, **kwargs)
        _scrub_log_record_inplace(record)
        return record

    setattr(_scrubbing_record_factory, "_jpd_log_scrubber", True)
    logging.setLogRecordFactory(_scrubbing_record_factory)
    _LOG_SCRUBBER_INSTALLED = True


install_global_log_scrubber()

