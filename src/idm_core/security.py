"""Centralized URL, filename, path, and reparse-point security sanitization (S3c-1).

All untrusted download entrypoints (`/api/download`, Native Messaging Host & Broker,
`justpressdownload://` protocol handler, CLI arguments, and text-file URL imports) MUST
validate URLs and resolve destination paths exclusively through this module.
"""

from __future__ import annotations

import os
import re
import stat
from typing import Any, Optional
import urllib.parse


class UnsafePathError(ValueError):
    """Raised when a filename or destination path attempts traversal, ADS, or reparse escape."""


class InvalidDownloadUrlError(ValueError):
    """Raised when a download URL uses a disallowed scheme or contains unsafe characters."""


# Bidirectional text override/isolate characters (e.g. U+202E RTLO extension spoofing)
_BIDI_CHARS_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")

# ASCII C0 and C1 control characters (0x00..0x1F, 0x7F..0x9F)
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")

# Forbidden Windows filename characters
_WIN_FORBIDDEN_RE = re.compile(r'[<>:"/\\|?*]')

# UNC share prefix: \\server\share\... or //server/share/...
_UNC_PREFIX_RE = re.compile(r"^(?:\\\\+|//+ )?[^\\/]+[\\/]+[^\\/]+[\\/]*")

# Windows reserved device names (case-insensitive, with or without extension)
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

# Dangerous Windows executable, script, shortcut, and system-config extensions (NEVER hide or strip!)
DANGEROUS_EXEC_EXTS = frozenset(
    {
        "exe",
        "msi",
        "msp",
        "bat",
        "cmd",
        "com",
        "scr",
        "vbs",
        "vbe",
        "js",
        "jse",
        "wsf",
        "wsh",
        "ps1",
        "pif",
        "hta",
        "jar",
        "cpl",
        "reg",
        "lnk",
        "inf",
        "sct",
        "shb",
        "msc",
    }
)

# Auto-executing scripts/shortcuts/screensavers/registry files that warrant immediate UI warning even without double-ext
RISKY_SCRIPT_OR_SHORTCUT_EXTS = frozenset(
    {
        "vbs",
        "vbe",
        "scr",
        "pif",
        "hta",
        "bat",
        "cmd",
        "ps1",
        "lnk",
        "reg",
        "cpl",
        "wsf",
        "wsh",
        "jse",
        "sct",
        "shb",
        "com",
    }
)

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


def detect_download_category(url: str, title: str = "") -> str:
    """Classifies a download into one of the canonical category keys."""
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
    if any(x in lower for x in (".exe", ".msi", ".iso")):
        return "Program"
    if any(x in lower for x in (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt")):
        return "Dokumen"
    return "Umum"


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

    # Strip UNC share prefix `\\server\share\` or `//server/share/`
    if s.startswith("\\\\") or s.startswith("//"):
        s = re.sub(r"^(?:\\\\+|//+ )[^\\/]+[\\/]+[^\\/]+[\\/]*", "", s)
        s = re.sub(r"^(?:\\\\+|//+)[^\\/]+[\\/]+[^\\/]+[\\/]*", "", s)

    # Strip leading Windows drive prefix (`C:\...`, `C:/...`, or drive-relative `C:autorun.exe`)
    if re.match(r"^[A-Za-z]:[\\/]", s) or re.match(r"^[A-Za-z]:[^:\\/]+\.[A-Za-z0-9]{1,10}(?::.*)?$", s):
        s = s[2:]

    # Split on both `/` and `\` and keep only the final non-empty segment
    parts = [p for p in re.split(r"[\\/]+", s) if p]
    if not parts:
        return ""
    seg = parts[-1]
    if seg in (".", ".."):
        return ""

    # Strip NTFS Alternate Data Stream (`x.exe:zone` -> `x.exe`, `doc.pdf.exe:$DATA` -> `doc.pdf.exe`)
    if ":" in seg:
        seg = seg.split(":", 1)[0]

    # Replace remaining forbidden Windows characters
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
    if len(parts) >= 3 and 1 <= len(parts[-1]) <= 10 and 1 <= len(parts[-2]) <= 10:
        cand_suffix = f".{parts[-2]}.{parts[-1]}"
        if len(cand_suffix) < max_len - 4:
            ext_suffix = cand_suffix
    if not ext_suffix and len(parts) >= 2 and 1 <= len(parts[-1]) <= 12:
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
    clean = _extract_safe_single_segment(raw_str)

    # Check if `clean` already carries a recognized or dangerous extension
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
            ext = CATEGORY_FALLBACK_EXT.get(category, ".mp4")
            base = clean or "video"
            clean = f"{base}{ext}"
            has_recognized_ext = True
        else:
            # Inspect URL path segment safely (decoding %2F / %5C / %2E before stripping directories!)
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

            if not has_recognized_ext and category in CATEGORY_FALLBACK_EXT:
                ext = CATEGORY_FALLBACK_EXT[category]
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


def _is_reparse_or_symlink(path: str) -> bool:
    try:
        if os.path.islink(path):
            return True
        st = os.lstat(path)
        if getattr(st, "st_reparse_tag", 0) != 0:
            return True
    except OSError:
        return False
    return False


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

        # Check every existing directory between abs_cat and abs_root for reparse points / junctions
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

    cat_real = os.path.realpath(abs_cat)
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

    target_real = os.path.realpath(candidate)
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


def parse_protocol_invocation(raw_uri: str, *, max_len: int = 2048) -> tuple[str, str, str]:
    """Parses `justpressdownload://download?url=...&title=...&referer=...` safely.

    Returns `(validated_url, sanitized_title_or_empty, validated_referer_or_empty)`.
    Raises `InvalidDownloadUrlError` or `UnsafePathError` on invalid inputs.
    """
    if not isinstance(raw_uri, str) or not raw_uri:
        raise InvalidDownloadUrlError("Empty protocol URI")
    if len(raw_uri) > max_len:
        raise InvalidDownloadUrlError("Protocol URI exceeds maximum length")
    if _CONTROL_CHARS_RE.search(raw_uri) or _BIDI_CHARS_RE.search(raw_uri):
        raise InvalidDownloadUrlError("Protocol URI contains control or bidirectional characters")

    parsed = urllib.parse.urlsplit(raw_uri)
    if (parsed.scheme or "").lower() != "justpressdownload":
        raise InvalidDownloadUrlError(f"Unexpected protocol scheme: {parsed.scheme!r}")

    params = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
    target_url = validate_download_url((params.get("url") or [""])[0])
    raw_title = (params.get("title") or [""])[0]
    clean_title = sanitize_client_filename(raw_title, url=target_url) if raw_title else ""

    raw_ref = (params.get("referer") or [""])[0].strip()
    clean_ref = ""
    if raw_ref:
        try:
            clean_ref = validate_download_url(raw_ref)
        except InvalidDownloadUrlError:
            clean_ref = ""

    return target_url, clean_title, clean_ref
