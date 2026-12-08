"""Centralized user-facing error classification, sanitization, and scrubbed technical logging.

S5 Bagian D guarantees:
- Common user failures (disk full, unwritable folder, invalid URL, DNS failure, TLS/SSL failure,
  HTTP 403/404/410, file deleted during download, file locked by antivirus/another app) produce
  clear, actionable messages in EN and ID stating what happened and what the user can do.
- User-visible messages NEVER contain raw Python tracebacks, internal object reprs, tokenized URLs,
  or private local filesystem paths (e.g. ``C:\\Users\\...``).
- Technical details are preserved in Python logs with URL secrets/tokens redacted.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import socket
import sys
from typing import Any, Optional

from jpd_core.security import (
    InvalidDownloadUrlError,
    UnsafePathError,
    redact_url_for_log,
    scrub_secrets_from_log_text,
)

# Canonical user-error codes
ERR_DISK_FULL = "disk_full"
ERR_FOLDER_UNWRITABLE = "folder_unwritable"
ERR_INVALID_URL = "invalid_url"
ERR_DNS_FAILED = "dns_failed"
ERR_TLS_FAILED = "tls_failed"
ERR_HTTP_403 = "http_403"
ERR_HTTP_404 = "http_404"
ERR_HTTP_410 = "http_410"
ERR_FILE_REMOVED = "file_removed"
ERR_FILE_LOCKED = "file_locked"
ERR_UNSAFE_PATH = "unsafe_path"
ERR_UNEXPECTED = "unexpected"

# Code -> i18n key in jpd_gui.i18n.STRINGS
ERROR_CODE_TO_I18N_KEY: dict[str, str] = {
    ERR_DISK_FULL: "err_user_disk_full",
    ERR_FOLDER_UNWRITABLE: "err_user_folder_unwritable",
    ERR_INVALID_URL: "err_user_invalid_url",
    ERR_DNS_FAILED: "err_user_dns_failed",
    ERR_TLS_FAILED: "err_user_tls_failed",
    ERR_HTTP_403: "err_user_http_403",
    ERR_HTTP_404: "err_user_http_404",
    ERR_HTTP_410: "err_user_http_410",
    ERR_FILE_REMOVED: "err_user_file_removed",
    ERR_FILE_LOCKED: "err_user_file_locked",
    ERR_UNSAFE_PATH: "err_user_unsafe_path",
    ERR_UNEXPECTED: "err_user_unexpected",
}

# Built-in fallback messages (identical to jpd_gui.i18n.STRINGS) for headless/CLI/core callers
FALLBACK_USER_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        ERR_DISK_FULL: "Not enough disk space. Free up space on the destination drive, then click Retry.",
        ERR_FOLDER_UNWRITABLE: "Cannot write to the destination folder. Choose a writable folder or check folder permissions, then retry.",
        ERR_INVALID_URL: "Invalid download URL. Check the link and make sure it starts with http:// or https://.",
        ERR_DNS_FAILED: "Could not resolve the server address (DNS failed). Check your internet connection and URL spelling, then click Retry.",
        ERR_TLS_FAILED: "Secure connection (TLS/SSL) failed. Check your system clock, network, or proxy settings, then click Retry.",
        ERR_HTTP_403: "Access denied by server (HTTP 403). Sign in or refresh the download link in your browser, then try again.",
        ERR_HTTP_404: "File not found on server (HTTP 404). Check whether the link is still valid or has been moved.",
        ERR_HTTP_410: "Download link has expired or been removed (HTTP 410). Request a new link from the source page and start again.",
        ERR_FILE_REMOVED: "Temporary download file was removed during transfer. Make sure no cleanup tool or antivirus deleted it, then click Retry.",
        ERR_FILE_LOCKED: "File is locked by antivirus or another app. Wait for the scan to finish or close apps using the file, then click Retry.",
        ERR_UNSAFE_PATH: "Destination path is unsafe (outside the allowed folder or uses a symlink). Choose a standard local folder and try again.",
        ERR_UNEXPECTED: "Download failed due to an unexpected error. Check your connection and destination folder, then click Retry.",
    },
    "id": {
        ERR_DISK_FULL: "Ruang penyimpanan tidak cukup. Kosongkan ruang pada drive tujuan, lalu klik Coba lagi.",
        ERR_FOLDER_UNWRITABLE: "Tidak dapat menulis ke folder tujuan. Pilih folder yang dapat ditulis atau periksa izin folder, lalu coba lagi.",
        ERR_INVALID_URL: "URL unduhan tidak valid. Periksa tautan dan pastikan diawali dengan http:// atau https://.",
        ERR_DNS_FAILED: "Alamat server tidak ditemukan (DNS gagal). Periksa koneksi internet dan ejaan URL, lalu klik Coba lagi.",
        ERR_TLS_FAILED: "Koneksi aman (TLS/SSL) gagal. Periksa jam sistem, jaringan, atau pengaturan proxy, lalu klik Coba lagi.",
        ERR_HTTP_403: "Akses ditolak oleh server (HTTP 403). Masuk ke situs atau muat ulang tautan unduhan di peramban, lalu coba lagi.",
        ERR_HTTP_404: "Berkas tidak ditemukan di server (HTTP 404). Periksa apakah tautan masih valid atau sudah dipindahkan.",
        ERR_HTTP_410: "Tautan unduhan sudah kedaluwarsa atau dihapus (HTTP 410). Ambil tautan baru dari halaman sumber lalu mulai ulang.",
        ERR_FILE_REMOVED: "Berkas sementara unduhan terhapus saat proses berlangsung. Pastikan tidak ada alat pembersih atau antivirus yang menghapusnya, lalu klik Coba lagi.",
        ERR_FILE_LOCKED: "Berkas sedang dikunci oleh antivirus atau aplikasi lain. Tunggu pemindaian selesai atau tutup aplikasi yang memakai berkas tersebut, lalu klik Coba lagi.",
        ERR_UNSAFE_PATH: "Lokasi tujuan tidak aman (di luar folder yang diizinkan atau menggunakan symlink). Pilih folder lokal biasa lalu coba lagi.",
        ERR_UNEXPECTED: "Unduhan gagal karena kesalahan tak terduga. Periksa koneksi dan folder tujuan, lalu klik Coba lagi.",
    },
}

# Canonical engine diagnostic strings that already have dedicated i18n translations in app._translate_resume_notice
_PRESERVED_DIAGNOSTIC_EXACT = frozenset(
    {
        "download stopped by user",
        "still stopping, try again",
        "finishing merge, cannot pause now",
        "connection closed mid-transfer, resume available",
        "connection closed by server",
        "server timed out (no response), resume available",
        "server timed out (no response)",
    }
)

_PRESERVED_DIAGNOSTIC_SUBSTRS = (
    "signed url expired (403/410)",
    "file changed on server",
    "does not support resume",
    "resume failed, restarting",
    "server ignores range",
    "single connection mode:",
    "stream hd source cannot resume",
    "fragmented stream cannot resume reliably",
    "yt-dlp contract changed",
    "yt-dlp version outside tested range",
)

# Regexes to detect raw tracebacks, private filesystem paths, or Python object reprs
_TRACEBACK_RE = re.compile(r"(?:traceback\s*\(most recent call last\)|file\s+\"[^\"]+\",\s*line\s+\d+)", re.IGNORECASE)
_WIN_PATH_RE = re.compile(r"(?:\\\\\?\\(?:UNC\\)?|[A-Za-z]:\\|\\\\[A-Za-z0-9_.-]+\\)[^\s'\"\)\],;]+")
_POSIX_PRIVATE_PATH_RE = re.compile(r"(?:/Users/|/home/|/var/|/tmp/|/root/|/private/)[^\s'\"\)\],;]+")
_OBJ_REPR_RE = re.compile(r"<[A-Za-z0-9_.]+ object at 0x[0-9a-fA-F]+>")


def _walk_exception_chain(exc: BaseException) -> list[BaseException]:
    """Collects an exception and all nested __cause__/__context__/args exceptions safely."""
    seen: set[int] = set()
    out: list[BaseException] = []
    stack: list[BaseException] = [exc]
    while stack:
        cur = stack.pop()
        if id(cur) in seen:
            continue
        seen.add(id(cur))
        out.append(cur)
        cause = getattr(cur, "__cause__", None)
        if isinstance(cause, BaseException):
            stack.append(cause)
        ctx = getattr(cur, "__context__", None)
        if isinstance(ctx, BaseException):
            stack.append(ctx)
        reason = getattr(cur, "reason", None)
        if isinstance(reason, BaseException):
            stack.append(reason)
        for arg in getattr(cur, "args", ()) or ():
            if isinstance(arg, BaseException):
                stack.append(arg)
    return out


def _extract_http_status(exc_or_msg: Any, explicit_status: Optional[int] = None) -> Optional[int]:
    if explicit_status is not None and int(explicit_status) > 0:
        return int(explicit_status)
    if isinstance(exc_or_msg, BaseException):
        for cur in _walk_exception_chain(exc_or_msg):
            resp = getattr(cur, "response", None)
            sc = getattr(resp, "status_code", None)
            if isinstance(sc, int) and sc > 0:
                return sc
            code_attr = getattr(cur, "code", None)
            if isinstance(code_attr, int) and 400 <= code_attr <= 599:
                return code_attr
    msg = str(exc_or_msg or "")
    for code in (403, 404, 410):
        if re.search(rf"(?:http(?:\s+error)?\s*{code}\b|\b{code}\s+(?:client\s+error|forbidden|not\s+found|gone)\b|\(http\s*{code}\))", msg, re.IGNORECASE):
            return code
    return None


def _is_preserved_diagnostic(text: str) -> bool:
    low = (text or "").strip().lower()
    if not low:
        return False
    if low in _PRESERVED_DIAGNOSTIC_EXACT:
        return True
    return any(tok in low for tok in _PRESERVED_DIAGNOSTIC_SUBSTRS)


def contains_sensitive_or_raw_details(text: Any) -> bool:
    """Returns True if text contains a Python traceback, private local path, or Python object repr."""
    s = str(text or "")
    if not s:
        return False
    return bool(
        _TRACEBACK_RE.search(s)
        or _WIN_PATH_RE.search(s)
        or _POSIX_PRIVATE_PATH_RE.search(s)
        or _OBJ_REPR_RE.search(s)
    )


def sanitize_user_text(raw: Any) -> str:
    """Strips URL tokens, tracebacks, private local paths, and object reprs from any user-facing string."""
    if raw is None:
        return ""
    s = scrub_secrets_from_log_text(str(raw)).strip()
    if not s:
        return ""
    if _TRACEBACK_RE.search(s):
        return ""
    s = _OBJ_REPR_RE.sub("", s)
    s = _WIN_PATH_RE.sub("", s)
    s = _POSIX_PRIVATE_PATH_RE.sub("", s)
    s = " ".join(s.split())
    return s


def _classify_permission_oserror(exc: OSError, *, context: Optional[str] = None) -> str:
    """Distinguishes antivirus/app file lock from unwritable destination folder."""
    win_err = getattr(exc, "winerror", None)
    err_no = getattr(exc, "errno", None)
    low = str(exc or "").lower()

    if win_err in (32, 33) or any(
        tok in low
        for tok in (
            "being used by another process",
            "sharing violation",
            "lock violation",
            "winerror 32",
            "winerror 33",
            "dikunci oleh antivirus",
            "locked by antivirus",
        )
    ):
        return ERR_FILE_LOCKED

    if context in ("file_lock", "merge_replace", "delete_file"):
        return ERR_FILE_LOCKED
    if context in ("folder", "mkdir", "dest_dir", "temp_dir"):
        return ERR_FOLDER_UNWRITABLE
    if err_no == errno.EROFS:
        return ERR_FOLDER_UNWRITABLE

    # Heuristic on Windows/POSIX: if PermissionError targets an existing regular file
    # inside a writable directory, treat as AV/app lock; otherwise unwritable folder.
    fname = getattr(exc, "filename", None)
    if isinstance(fname, str) and fname:
        try:
            if os.path.isfile(fname):
                parent = os.path.dirname(os.path.abspath(fname))
                if parent and os.path.isdir(parent) and os.access(parent, os.W_OK):
                    return ERR_FILE_LOCKED
        except Exception:
            pass
    return ERR_FOLDER_UNWRITABLE


def classify_user_error(
    exc_or_msg: Any,
    *,
    status_code: Optional[int] = None,
    context: Optional[str] = None,
) -> Optional[str]:
    """Classifies an exception or error string into a canonical `ERR_*` code.

    Returns ``None`` only for empty inputs or preserved non-generic notices
    (timeout / mid-transfer drop / resume restart notices) that have dedicated translations.
    """
    if exc_or_msg is None:
        return None

    # 1. Inspect structured exception chain first (highest accuracy)
    if isinstance(exc_or_msg, BaseException):
        chain = _walk_exception_chain(exc_or_msg)
        for cur in chain:
            cname = type(cur).__name__
            if isinstance(cur, UnsafePathError) or cname == "UnsafePathError":
                return ERR_UNSAFE_PATH
            if isinstance(cur, InvalidDownloadUrlError) or cname in (
                "InvalidDownloadUrlError",
                "InvalidURL",
                "MissingSchema",
                "InvalidSchema",
            ):
                return ERR_INVALID_URL
            if cname == "InsufficientDiskSpaceError":
                return ERR_DISK_FULL
            _ssl_mod = sys.modules.get("ssl")
            if (_ssl_mod is not None and isinstance(cur, _ssl_mod.SSLError)) or cname in (
                "SSLError",
                "SSLCertVerificationError",
                "CertificateError",
            ):
                return ERR_TLS_FAILED
            if isinstance(cur, socket.gaierror) or cname in ("gaierror", "NameResolutionError"):
                return ERR_DNS_FAILED

        sc = _extract_http_status(exc_or_msg, explicit_status=status_code)
        if sc == 403:
            return ERR_HTTP_403
        if sc == 404:
            return ERR_HTTP_404
        if sc == 410:
            return ERR_HTTP_410

        for cur in chain:
            if isinstance(cur, OSError):
                err_no = getattr(cur, "errno", None)
                win_err = getattr(cur, "winerror", None)
                if err_no == errno.ENOSPC or win_err in (112, 39):
                    return ERR_DISK_FULL
                if win_err in (32, 33):
                    return ERR_FILE_LOCKED
                if isinstance(cur, FileNotFoundError) or err_no == errno.ENOENT or win_err in (2, 3):
                    if context in ("folder", "mkdir", "dest_dir", "temp_dir"):
                        return ERR_FOLDER_UNWRITABLE
                    return ERR_FILE_REMOVED
                if isinstance(cur, PermissionError) or err_no in (errno.EACCES, errno.EPERM, errno.EROFS) or win_err in (5, 19):
                    return _classify_permission_oserror(cur, context=context)

    msg = str(exc_or_msg or "").strip()
    if not msg:
        return None
    low = msg.lower()

    # Check if already one of our canonical codes
    if low in ERROR_CODE_TO_I18N_KEY:
        return low

    # Preserve dedicated resume/timeout/disconnect notices unless they contain raw tracebacks/paths
    if _is_preserved_diagnostic(msg) and not contains_sensitive_or_raw_details(msg):
        return None

    # 2. Message-based classification (handles serialized strings from task.error / DownloadResult.error)
    if any(
        tok in low
        for tok in (
            "not enough disk space",
            "ruang penyimpanan tidak cukup",
            "insufficient disk space",
            "disk full",
            "no space left on device",
            "errno 28",
            "winerror 112",
            "winerror 39",
        )
    ):
        return ERR_DISK_FULL

    if any(
        tok in low
        for tok in (
            "unsafe path",
            "toctou escape blocked",
            "symlink",
            "reparse point",
            "escapes trusted",
            "lokasi tujuan tidak aman",
            "destination path is unsafe",
        )
    ):
        return ERR_UNSAFE_PATH

    if any(
        tok in low
        for tok in (
            "invalid download url",
            "url unduhan tidak valid",
            "unsupported url scheme",
            "no connection adapters were found",
            "invalid schema",
            "missing schema",
            "invalid url",
            "url must start with http://",
            "format url harus diawali",
        )
    ):
        return ERR_INVALID_URL

    if any(
        tok in low
        for tok in (
            "failed to resolve",
            "nameresolutionerror",
            "getaddrinfo failed",
            "errno 11001",
            "errno 11002",
            "name or service not known",
            "nodename nor servname",
            "temporary failure in name resolution",
            "dns failed",
            "dns gagal",
            "could not resolve",
            "alamat server tidak ditemukan",
        )
    ):
        return ERR_DNS_FAILED

    if any(
        tok in low
        for tok in (
            "certificate verify failed",
            "sslcertverificationerror",
            "sslerror",
            "ssl:",
            "tls/ssl",
            "tls handshake",
            "wrong version number",
            "handshake failure",
            "koneksi aman (tls/ssl) gagal",
            "secure connection (tls/ssl) failed",
        )
    ):
        return ERR_TLS_FAILED

    sc_txt = _extract_http_status(msg, explicit_status=status_code)
    if sc_txt == 403:
        return ERR_HTTP_403
    if sc_txt == 404:
        return ERR_HTTP_404
    if sc_txt == 410:
        return ERR_HTTP_410

    if any(
        tok in low
        for tok in (
            "being used by another process",
            "sharing violation",
            "lock violation",
            "winerror 32",
            "winerror 33",
            "locked by antivirus",
            "dikunci oleh antivirus",
        )
    ):
        return ERR_FILE_LOCKED

    if any(
        tok in low
        for tok in (
            "cannot write to the destination folder",
            "tidak dapat menulis ke folder tujuan",
            "read-only file system",
            "folder is not writable",
            "tidak memiliki izin tulis",
            "permission denied",
            "access is denied",
            "errno 13",
            "winerror 5",
        )
    ):
        if context in ("file_lock", "merge_replace", "delete_file"):
            return ERR_FILE_LOCKED
        return ERR_FOLDER_UNWRITABLE

    if any(
        tok in low
        for tok in (
            "temporary download file was removed",
            "berkas sementara unduhan terhapus",
            "incomplete part detected before merge",
            "part file missing",
            "no such file or directory",
            "cannot find the file specified",
            "cannot find the path specified",
            "errno 2",
            "winerror 2",
            "winerror 3",
            "filenotfounderror",
        )
    ):
        if context in ("folder", "mkdir", "dest_dir", "temp_dir"):
            return ERR_FOLDER_UNWRITABLE
        return ERR_FILE_REMOVED

    return ERR_UNEXPECTED


def get_user_error_message(code: str, *, lang: Optional[str] = None) -> str:
    """Returns the localized actionable message for a canonical `ERR_*` code."""
    norm_code = code if code in ERROR_CODE_TO_I18N_KEY else ERR_UNEXPECTED
    norm_lang = "en" if str(lang or "en").lower().startswith("en") else "id"
    i18n_key = ERROR_CODE_TO_I18N_KEY[norm_code]
    try:
        from jpd_gui.i18n import tr

        return tr(i18n_key, lang=norm_lang)
    except Exception:
        return FALLBACK_USER_MESSAGES[norm_lang][norm_code]


def format_user_error(
    exc_or_msg: Any,
    *,
    lang: Optional[str] = None,
    status_code: Optional[int] = None,
    context: Optional[str] = None,
) -> str:
    """Formats any exception or raw error string into an actionable, leak-free user message."""
    if exc_or_msg is None:
        return ""
    raw_str = str(exc_or_msg).strip()
    if not raw_str:
        return ""

    code = classify_user_error(exc_or_msg, status_code=status_code, context=context)
    if code is None:
        # Preserved non-generic notice: ensure still free of secrets/paths
        cleaned = sanitize_user_text(raw_str)
        return cleaned or get_user_error_message(ERR_UNEXPECTED, lang=lang)
    return get_user_error_message(code, lang=lang)


def log_download_error(
    log_obj: logging.Logger,
    event: str,
    exc_or_msg: Any,
    *,
    url: Optional[str] = None,
    task_id: Optional[str] = None,
    status_code: Optional[int] = None,
    code: Optional[str] = None,
    context: Optional[str] = None,
) -> str:
    """Logs full scrubbed technical details (without tokenized URLs) and returns the canonical EN user error."""
    resolved_code = code or classify_user_error(exc_or_msg, status_code=status_code, context=context)
    exc_type = type(exc_or_msg).__name__ if isinstance(exc_or_msg, BaseException) else "str"
    err_no = getattr(exc_or_msg, "errno", None) if isinstance(exc_or_msg, BaseException) else None
    win_err = getattr(exc_or_msg, "winerror", None) if isinstance(exc_or_msg, BaseException) else None
    safe_url = redact_url_for_log(url) if url else "-"
    detail = scrub_secrets_from_log_text(str(exc_or_msg or ""))
    log_obj.error(
        "%s [code=%s task=%s status=%s exc=%s errno=%s winerror=%s url=%s]: %s",
        event,
        resolved_code or "diagnostic",
        task_id or "-",
        status_code if status_code is not None else "-",
        exc_type,
        err_no if err_no is not None else "-",
        win_err if win_err is not None else "-",
        safe_url,
        detail,
    )
    if resolved_code is None:
        cleaned = sanitize_user_text(detail)
        return cleaned or get_user_error_message(ERR_UNEXPECTED, lang="en")
    return get_user_error_message(resolved_code, lang="en")
