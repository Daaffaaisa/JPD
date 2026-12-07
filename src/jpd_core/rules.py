"""Single-source `file_types` and `exceptions` rule parser, validator, and matcher.

Used consistently across:
- Settings persistence & inline Settings UI validation (`jpd_gui.settings`, `jpd_gui.dialogs`)
- Loopback IPC server (`/api/download` interception & `/api/rules` sync) (`jpd_server.server`)
- Native Messaging host (`host_app.py`, `jpd_broker.broker`)
- Clipboard monitor & protocol handler (`jpd_gui.app`, `main_app.py`)
- Browser extension mirror (`extension/background.js`, synced live via `GET /api/rules`).

Semantics:
- Token separators: whitespace (space / newline / tab), comma, or semicolon.
- Case-insensitive fnmatch wildcards (`R0*`, `*.speedtest.net`).
- `exceptions` matches **hostname only** (ignores scheme, userinfo, port, path, query, fragment),
  supports multi-level subdomains (`a.b.speedtest.net` matches `*.speedtest.net` and `speedtest.net`),
  and normalizes IDN Unicode domains to ASCII punycode (`münchen.de` -> `xn--mnchen-3ya.de`).
- Validation rejects bare wildcards (`*`, `**`, `*.`, `*.*`), path characters (`/`, `\\`),
  full URLs (`://`), ports (`:`), and userinfo (`@`).
"""

from __future__ import annotations

import fnmatch
import hashlib
import ipaddress
import os
import re
import urllib.parse
from typing import Iterable


DEFAULT_FILE_TYPES = (
    "3GP 7Z AAC ACE AIF ARJ ASF AVI BIN BZ2 EXE GZ GZIP IMG ISO LZH M4A M4V "
    "MKV MOV MP3 MP4 MPA MPE MPEG MPG MSI MSU OGG OGV PDF PLJ PPS PPT PPTX "
    "QT R0* R1* RA RAR RPM SEA SIT SITX TAR TIF TIFF TXT WAV WMA WMV Z ZIP"
)

DEFAULT_EXCEPTIONS = "*.speedtest.net *.fast.com"

_GENERATED_DEFAULT_RULES_RE = re.compile(
    r"// === BEGIN_GENERATED_DEFAULT_FILE_TYPES ===[\s\S]*?// === END_GENERATED_DEFAULT_FILE_TYPES ===",
    re.MULTILINE,
)

_TOKEN_SPLIT_RE = re.compile(r"[\s,;]+")
_EXT_ALLOWED_RE = re.compile(r"^[a-z0-9_*?+\-\[\]]+$")
_DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_WILDCARD_LABEL_RE = re.compile(r"^[a-z0-9*?\[\]-]{1,63}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def _split_tokens(raw: str) -> list[str]:
    if not isinstance(raw, str):
        return []
    return [tok.strip() for tok in _TOKEN_SPLIT_RE.split(raw) if tok.strip()]


def normalize_hostname_to_punycode(host: str) -> str:
    """Normalizes a hostname (including Unicode IDN) to lowercase ASCII punycode.

    Raises `ValueError` if the input is empty or not a valid hostname / IP literal.
    """
    raw = str(host or "").strip()
    if not raw or _CONTROL_RE.search(raw):
        raise ValueError("invalid_host")
    if any(ch in raw for ch in ("/", "\\", "@", "?", "#", " ", "\t", "\r", "\n")):
        raise ValueError("invalid_host")

    # Strip IPv6 brackets if present
    candidate = raw[1:-1] if (raw.startswith("[") and raw.endswith("]")) else raw
    try:
        ip_obj = ipaddress.ip_address(candidate)
        return str(ip_obj).lower()
    except ValueError:
        pass

    if ":" in raw:
        raise ValueError("invalid_host")

    trimmed = raw.rstrip(".")
    if not trimmed or trimmed.startswith(".") or ".." in trimmed:
        raise ValueError("invalid_host")

    labels = trimmed.split(".")
    ascii_labels: list[str] = []
    for label in labels:
        if not label:
            raise ValueError("invalid_host")
        try:
            enc = label.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise ValueError("invalid_host") from exc
        if not _DNS_LABEL_RE.match(enc):
            raise ValueError("invalid_host")
        ascii_labels.append(enc)

    out = ".".join(ascii_labels)
    if len(out) > 253:
        raise ValueError("invalid_host")
    return out


def normalize_file_type_pattern(token: str) -> str:
    """Validates and normalizes a single `file_types` token (e.g. `ZIP`, `.mp4`, `*.r0*`, `R0*`).

    Raises `ValueError(reason_code)` for bare wildcards, full URLs, path characters, or invalid syntax.
    """
    raw = str(token or "").strip()
    if not raw or _CONTROL_RE.search(raw):
        raise ValueError("invalid_pattern")
    if "://" in raw:
        raise ValueError("full_url_not_allowed")
    if "/" in raw or "\\" in raw or ":" in raw:
        raise ValueError("path_not_allowed")

    t = raw.lower()
    if t.startswith("*."):
        t = t[2:]
    elif t.startswith("."):
        t = t[1:]

    if not t:
        raise ValueError("bare_wildcard")
    # Reject bare wildcards like *, **, ?, *.*, ??? (must include at least one alphanumeric character)
    if not any(ch.isalnum() for ch in t):
        raise ValueError("bare_wildcard")
    if "." in t:
        raise ValueError("invalid_pattern")
    if not _EXT_ALLOWED_RE.match(t):
        raise ValueError("invalid_pattern")
    return t


def validate_file_types_input(raw: str) -> tuple[bool, list[tuple[str, str]]]:
    """Validates a raw `file_types` text field.

    Returns `(is_valid, errors)` where `errors` is a list of `(offending_token, error_code)`.
    Empty input is valid (disables extension auto-interception).
    """
    errors: list[tuple[str, str]] = []
    for tok in _split_tokens(raw):
        try:
            normalize_file_type_pattern(tok)
        except ValueError as exc:
            errors.append((tok, str(exc) or "invalid_pattern"))
    return (len(errors) == 0), errors


def parse_file_type_patterns(raw: str) -> list[str]:
    """Defensively parses valid normalized extension patterns from raw settings text."""
    out: list[str] = []
    seen: set[str] = set()
    for tok in _split_tokens(raw):
        try:
            norm = normalize_file_type_pattern(tok)
        except ValueError:
            continue
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def normalize_exception_pattern(token: str) -> str:
    """Validates and normalizes a single hostname-only `exceptions` pattern.

    Supports exact hosts (`fast.com`), wildcard subdomains (`*.speedtest.net`),
    wildcard labels (`cdn*.example.com`), and Unicode IDN domains (`*.münchen.de` -> `*.xn--mnchen-3ya.de`).
    Rejects bare wildcards (`*`, `*.`, `*.*`), full URLs (`http://...`), path characters (`/`, `\\`),
    userinfo (`@`), ports (`:`), and invalid hostnames.
    """
    raw = str(token or "").strip()
    if not raw or _CONTROL_RE.search(raw):
        raise ValueError("invalid_host")
    if "://" in raw:
        raise ValueError("full_url_not_allowed")
    if "/" in raw or "\\" in raw:
        raise ValueError("path_not_allowed")
    if "@" in raw or ":" in raw or "#" in raw:
        raise ValueError("invalid_host")

    # Strip trailing FQDN dot, preserve leading `*.`
    trimmed = raw.rstrip(".")
    if not trimmed:
        raise ValueError("bare_wildcard")

    if trimmed in ("*", "**", "*.*", "?"):
        raise ValueError("bare_wildcard")

    has_star_prefix = trimmed.startswith("*.")
    body = trimmed[2:] if has_star_prefix else trimmed
    if not body or body.startswith(".") or ".." in body:
        raise ValueError("bare_wildcard" if has_star_prefix and not body else "invalid_host")

    # Reject patterns with no concrete alphanumeric domain content (e.g. `*.*`, `*.*.*`, `?.?`)
    if not any(ch.isalnum() for ch in body):
        raise ValueError("bare_wildcard")

    # Plain IPv4 address exception (no wildcards)
    if not has_star_prefix and not any(ch in body for ch in ("*", "?", "[", "]")):
        try:
            ip_obj = ipaddress.ip_address(body)
            return str(ip_obj).lower()
        except ValueError:
            pass

    labels = body.split(".")
    norm_labels: list[str] = []
    for label in labels:
        if not label:
            raise ValueError("invalid_host")
        if any(ch in label for ch in ("*", "?", "[", "]")):
            low_lbl = label.lower()
            if not _WILDCARD_LABEL_RE.match(low_lbl):
                raise ValueError("invalid_host")
            norm_labels.append(low_lbl)
        else:
            try:
                enc = label.encode("idna").decode("ascii").lower()
            except UnicodeError as exc:
                raise ValueError("invalid_host") from exc
            if not _DNS_LABEL_RE.match(enc):
                raise ValueError("invalid_host")
            norm_labels.append(enc)

    norm_body = ".".join(norm_labels)
    if len(norm_body) > 253:
        raise ValueError("invalid_host")
    return f"*.{norm_body}" if has_star_prefix else norm_body


def validate_exceptions_input(raw: str) -> tuple[bool, list[tuple[str, str]]]:
    """Validates a raw `exceptions` text field (hostname-only patterns).

    Returns `(is_valid, errors)` where `errors` is a list of `(offending_token, error_code)`.
    Empty input is valid (no excluded sites).
    """
    errors: list[tuple[str, str]] = []
    for tok in _split_tokens(raw):
        try:
            normalize_exception_pattern(tok)
        except ValueError as exc:
            errors.append((tok, str(exc) or "invalid_host"))
    return (len(errors) == 0), errors


def parse_exception_patterns(raw: str) -> list[str]:
    """Defensively parses valid normalized punycode hostname exception patterns."""
    out: list[str] = []
    seen: set[str] = set()
    for tok in _split_tokens(raw):
        try:
            norm = normalize_exception_pattern(tok)
        except ValueError:
            continue
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def extract_normalized_hostname(raw_url_or_host: str) -> str:
    """Extracts and punycode-normalizes ONLY the hostname from a URL (ignoring scheme, userinfo, port, path, query)."""
    cand = str(raw_url_or_host or "").strip()
    if not cand:
        return ""
    host_raw = ""
    if "://" in cand:
        try:
            parsed = urllib.parse.urlparse(cand)
            host_raw = parsed.hostname or ""
        except Exception:
            return ""
    else:
        # Treat as bare host only if it has no path/scheme separators
        if "/" in cand or "\\" in cand:
            return ""
        host_raw = cand
    if not host_raw:
        return ""
    try:
        return normalize_hostname_to_punycode(host_raw)
    except ValueError:
        return ""


def _coerce_file_type_patterns(raw_or_patterns: str | Iterable[str]) -> list[str]:
    if isinstance(raw_or_patterns, str):
        return parse_file_type_patterns(raw_or_patterns)
    out: list[str] = []
    for p in raw_or_patterns:
        try:
            out.append(normalize_file_type_pattern(str(p)))
        except ValueError:
            continue
    return out


def _coerce_exception_patterns(raw_or_patterns: str | Iterable[str]) -> list[str]:
    if isinstance(raw_or_patterns, str):
        return parse_exception_patterns(raw_or_patterns)
    out: list[str] = []
    for p in raw_or_patterns:
        try:
            out.append(normalize_exception_pattern(str(p)))
        except ValueError:
            continue
    return out


def matches_file_type(
    url_or_filename: str,
    raw_or_patterns: str | Iterable[str],
    *,
    filename: str = "",
) -> bool:
    """Returns True if `filename` or the URL path's extension matches any `file_types` fnmatch pattern."""
    patterns = _coerce_file_type_patterns(raw_or_patterns)
    if not patterns:
        return False

    candidates: list[str] = []
    if filename and str(filename).strip():
        candidates.append(os.path.basename(str(filename).strip()))
    raw_url = str(url_or_filename or "").strip()
    if raw_url:
        try:
            parsed = urllib.parse.urlparse(raw_url)
            if parsed.scheme.lower() in ("http", "https", "ftp"):
                seg = urllib.parse.unquote(parsed.path or "").rstrip("/").split("/")[-1]
                if seg:
                    candidates.append(seg)
            else:
                candidates.append(os.path.basename(raw_url))
        except Exception:
            candidates.append(os.path.basename(raw_url))

    for name in candidates:
        if "." not in name:
            continue
        ext = name.rsplit(".", 1)[-1].strip().lower()
        if not ext:
            continue
        for pat in patterns:
            if fnmatch.fnmatchcase(ext, pat):
                return True
    return False


def is_host_excluded(hostname: str, raw_or_patterns: str | Iterable[str]) -> bool:
    """Matches a normalized hostname against hostname-only `exceptions` patterns."""
    norm_host = extract_normalized_hostname(hostname)
    if not norm_host:
        return False
    patterns = _coerce_exception_patterns(raw_or_patterns)
    if not patterns:
        return False

    for pat in patterns:
        if pat.startswith("*."):
            apex = pat[2:]
            if not apex:
                continue
            # Match apex (`speedtest.net`) AND any single/multi-level subdomain (`a.b.speedtest.net`),
            # while never matching `evilspeedtest.net` or `speedtest.net.evil.com`.
            if not any(ch in apex for ch in ("*", "?", "[")):
                if norm_host == apex or norm_host.endswith("." + apex):
                    return True
            else:
                if fnmatch.fnmatchcase(norm_host, apex) or fnmatch.fnmatchcase(norm_host, pat):
                    return True
        elif not any(ch in pat for ch in ("*", "?", "[")):
            if norm_host == pat or norm_host.endswith("." + pat):
                return True
        else:
            if fnmatch.fnmatchcase(norm_host, pat):
                return True
    return False


def is_url_excluded(
    url: str,
    raw_or_patterns: str | Iterable[str],
    *,
    referer: str = "",
) -> bool:
    """Returns True if the hostname of `url` or `referer` matches any `exceptions` pattern.

    Strictly hostname-only: scheme, userinfo, port, path, query, and fragment are ignored.
    IDN Unicode hosts are normalized to ASCII punycode before matching.
    """
    patterns = _coerce_exception_patterns(raw_or_patterns)
    if not patterns:
        return False

    for raw in (url, referer):
        if not raw or not str(raw).strip():
            continue
        host = extract_normalized_hostname(str(raw))
        if host and is_host_excluded(host, patterns):
            return True
    return False


def should_auto_intercept(
    url: str,
    *,
    filename: str = "",
    referer: str = "",
    file_types: str | Iterable[str] = DEFAULT_FILE_TYPES,
    exceptions: str | Iterable[str] = DEFAULT_EXCEPTIONS,
) -> tuple[bool, str]:
    """Single-source auto-interception decision used by server, clipboard, protocol, and extension.

    Returns `(allowed, reason_code)` where `reason_code` is one of:
    - `"ok"`
    - `"site_excluded"`
    - `"file_type_not_matched"`
    """
    if is_url_excluded(url, exceptions, referer=referer):
        return False, "site_excluded"
    if not matches_file_type(url, file_types, filename=filename):
        return False, "file_type_not_matched"
    return True, "ok"


def compute_rules_version(file_types: str, exceptions: str) -> str:
    """Returns a short deterministic digest of the normalized active rules."""
    ft = " ".join(parse_file_type_patterns(file_types))
    ex = " ".join(parse_exception_patterns(exceptions))
    payload = f"ft={ft}\nex={ex}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:16]


def generate_extension_default_rules_js() -> str:
    """Generates the single-source JS default `file_types` & `exceptions` block for `extension/background.js`."""
    import json

    ft_list = parse_file_type_patterns(DEFAULT_FILE_TYPES)
    ex_list = parse_exception_patterns(DEFAULT_EXCEPTIONS)
    return (
        "// === BEGIN_GENERATED_DEFAULT_FILE_TYPES ===\n"
        "// Auto-generated from jpd_core/rules.py — DO NOT EDIT MANUALLY.\n"
        f"const DEFAULT_FILE_TYPE_PATTERNS = {json.dumps(ft_list)};\n"
        f"const DEFAULT_EXCEPTION_PATTERNS = {json.dumps(ex_list)};\n"
        "const INTERCEPT_EXTENSIONS = new Set(DEFAULT_FILE_TYPE_PATTERNS.filter((p) => !/[*?\\[\\]]/.test(p)));\n"
        "// === END_GENERATED_DEFAULT_FILE_TYPES ==="
    )


def sync_extension_default_rules(bg_source: str) -> str:
    """Replaces the generated default file_types/exceptions block in `background.js` from `jpd_core/rules.py`."""
    block = generate_extension_default_rules_js()
    if not _GENERATED_DEFAULT_RULES_RE.search(bg_source):
        raise ValueError(
            "Missing BEGIN_GENERATED_DEFAULT_FILE_TYPES / END_GENERATED_DEFAULT_FILE_TYPES markers in background.js"
        )
    return _GENERATED_DEFAULT_RULES_RE.sub(lambda _m: block, bg_source, count=1)
