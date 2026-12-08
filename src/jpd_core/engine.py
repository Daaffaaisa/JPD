from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import errno
import hashlib
import logging
import os
import re
import shutil
import sys
import threading
import time
from typing import Any, Callable, Optional
import urllib.parse

from jpd_core.error_messages import (
    ERR_DISK_FULL,
    ERR_FILE_REMOVED,
    ERR_INVALID_URL,
    ERR_UNSAFE_PATH,
    classify_user_error,
    contains_sensitive_or_raw_details,
    format_user_error,
    log_download_error,
)
from jpd_core.security import (
    InvalidDownloadUrlError,
    UnsafePathError,
    apply_mark_of_the_web,
    redact_url_for_log,
    resolve_safe_output_path,
    scrub_secrets_from_log_text,
    validate_download_url,
    verify_directory_not_reparse,
    verify_existing_file_in_dir,
    verify_open_file_handle,
)

logger = logging.getLogger(__name__)

_REQUESTS_MOD: Any = None


def _requests() -> Any:
    """Lazy-imports `requests` (+ urllib3/ssl/charset_normalizer) on first actual HTTP use."""
    global _REQUESTS_MOD
    if _REQUESTS_MOD is None:
        import requests as _req
        _REQUESTS_MOD = _req
    return _REQUESTS_MOD


def __getattr__(name: str) -> Any:
    if name == "requests":
        return _requests()
    if name in ("HTTPAdapter", "Retry"):
        from requests.adapters import HTTPAdapter, Retry
        return HTTPAdapter if name == "HTTPAdapter" else Retry
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

_COMPRESSED_ENCODINGS = frozenset({"gzip", "x-gzip", "deflate", "br", "zstd", "compress"})
_ACTIVE_TARGET_WRITERS_LOCK = threading.Lock()
_ACTIVE_TARGET_WRITERS: set[str] = set()


def _drain_nonblocking_response_bytes(resp: Any, max_bytes: int) -> bytes:
    """Drains already-received bytes from BufferedReader / OS SO_RCVBUF without blocking or triggering urllib3 close."""
    if resp is None or max_bytes <= 0:
        return b""
    out = bytearray()
    try:
        hdrs = getattr(resp, "headers", None)
        if "chunked" in _hdr(hdrs, "Transfer-Encoding").lower():
            return b""
        if _hdr(hdrs, "Content-Encoding").strip().lower() in _COMPRESSED_ENCODINGS:
            return b""
        raw = getattr(resp, "raw", None)
        fp = getattr(raw, "_fp", None)
        buf_fp = getattr(fp, "fp", None)
        raw_io = getattr(buf_fp, "raw", None)
        sock = getattr(raw_io, "_sock", None)
        if sock is None or buf_fp is None:
            return b""
        sock.setblocking(False)
        cap = min(int(max_bytes), 524288)
        for _ in range(16):
            rem = cap - len(out)
            if rem <= 0:
                break
            try:
                extra = buf_fp.read1(min(65536, rem))
            except BlockingIOError:
                break
            if not extra:
                break
            out.extend(extra)
        return bytes(out)
    except Exception:
        return bytes(out) if out else b""


def _abort_stream_response(resp: Any) -> None:
    """Immediately closes the underlying socket with abortive TCP RST (SO_LINGER 1,0) on stop/pause."""
    if resp is None:
        return
    try:
        import socket
        import struct

        raw = getattr(resp, "raw", None)
        fp = getattr(raw, "_fp", None)
        buf_fp = getattr(fp, "fp", None)
        raw_io = getattr(buf_fp, "raw", None)
        sock = getattr(raw_io, "_sock", None)
        if sock is not None and sock.fileno() != -1:
            linger_fmt = "HH" if os.name == "nt" else "ii"
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack(linger_fmt, 1, 0))
            except Exception:
                pass
    except Exception:
        pass
    try:
        resp.close()
    except Exception:
        pass


def _classify_network_error(
    exc_or_msg: Any,
    *,
    resumable: bool,
    has_saved_bytes: bool,
) -> Optional[str]:
    """Maps mid-stream socket drops and server timeouts to clear canonical user-facing diagnostics."""
    msg = str(exc_or_msg or "")
    low = msg.lower()
    req_mod = sys.modules.get("requests")
    timeout_types = (req_mod.exceptions.Timeout, TimeoutError) if req_mod is not None else (TimeoutError,)
    is_timeout = isinstance(exc_or_msg, timeout_types) or any(
        tok in low for tok in ("timed out", "readtimeout", "connecttimeout")
    )
    if is_timeout:
        if resumable and has_saved_bytes:
            return "Server timed out (no response), resume available"
        return "Server timed out (no response)"

    conn_closed_types = (
        (
            req_mod.exceptions.ChunkedEncodingError,
            ConnectionResetError,
            ConnectionAbortedError,
            BrokenPipeError,
        )
        if req_mod is not None
        else (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)
    )
    is_conn_closed = isinstance(exc_or_msg, conn_closed_types) or any(
        tok in low
        for tok in (
            "incomplete part transfer",
            "incomplete stream",
            "connection broken",
            "forcibly closed",
            "connection reset",
            "connection aborted",
            "incompleteread",
            "prematurely",
            "remote end closed",
        )
    )
    if is_conn_closed:
        if resumable and has_saved_bytes:
            return "Connection closed mid-transfer, resume available"
        return "Connection closed by server"

    return None


def _hdr(headers: Any, name: str, default: str = "") -> str:
    """Case-insensitive safe HTTP header lookup tolerant of plain dicts and mocks."""
    if headers is None:
        return default
    val: Any = None
    try:
        val = headers.get(name)
    except Exception:
        val = None
    if val is None and hasattr(headers, "items"):
        target = name.lower()
        try:
            for k, v in headers.items():
                if isinstance(k, str) and k.lower() == target:
                    val = v
                    break
        except Exception:
            val = None
    if isinstance(val, (bytes, bytearray)):
        try:
            return val.decode("latin-1").strip()
        except Exception:
            return default
    if isinstance(val, str):
        return val.strip()
    return default


def _is_compressed_encoding(enc: Optional[str]) -> bool:
    norm = (enc or "").strip().lower()
    if not norm or norm in ("identity", "none"):
        return False
    tokens = [tok.strip() for tok in norm.split(",") if tok.strip() and tok.strip() != "identity"]
    return any(tok in _COMPRESSED_ENCODINGS for tok in tokens) or bool(tokens)


def _is_weak_etag(etag: Optional[str]) -> bool:
    return bool(etag and etag.strip().lower().startswith("w/"))


def _strong_etag(etag: Optional[str]) -> Optional[str]:
    clean = (etag or "").strip()
    if not clean or _is_weak_etag(clean):
        return None
    return clean


def _choose_if_range(etag: Optional[str], last_modified: Optional[str]) -> Optional[str]:
    """Selects a valid RFC 7233 If-Range validator (never a weak W/ ETag)."""
    strong = _strong_etag(etag)
    if strong:
        return strong
    lm = (last_modified or "").strip()
    return lm or None


def _parse_content_range(header_val: str) -> Optional[tuple[Optional[int], Optional[int], Optional[int]]]:
    """Parses Content-Range into (start, end, total_or_none_for_star)."""
    if not header_val:
        return None
    txt = header_val.strip()
    m = re.match(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$", txt, re.IGNORECASE)
    if m:
        s = int(m.group(1))
        e = int(m.group(2))
        tot = int(m.group(3)) if m.group(3) != "*" else None
        return s, e, tot
    m_star = re.match(r"^bytes\s+\*/(\d+|\*)$", txt, re.IGNORECASE)
    if m_star:
        tot = int(m_star.group(1)) if m_star.group(1) != "*" else None
        return None, None, tot
    return None


def _parse_retry_after(header_val: Optional[str], max_wait_s: float = 10.0) -> Optional[float]:
    if not header_val:
        return None
    raw = header_val.strip()
    if not raw:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        return max(0.05, min(max_wait_s, float(raw)))
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        delay = dt.timestamp() - time.time()
        return max(0.05, min(max_wait_s, delay))
    except Exception:
        return None


def _parse_content_disposition_filename(cd_val: str) -> Optional[str]:
    if not cd_val:
        return None
    m_ext = re.search(r"filename\*\s*=\s*(?:[A-Za-z0-9_-]+''|\s*)([^;\r\n]+)", cd_val, re.IGNORECASE)
    if m_ext:
        raw = m_ext.group(1).strip().strip('"').strip("'")
        name = urllib.parse.unquote(raw).replace("\x00", "")
        base = os.path.basename(name)
        if base:
            return base
    m = re.search(r'filename\s*=\s*"([^"\r\n]+)"|filename\s*=\s*([^;\r\n]+)', cd_val, re.IGNORECASE)
    if m:
        raw = (m.group(1) or m.group(2) or "").strip().strip('"').strip("'")
        name = urllib.parse.unquote(raw).replace("\x00", "")
        base = os.path.basename(name)
        if base:
            return base
    return None


def _format_resume_pct(saved_bytes: int, total_bytes: int) -> str:
    if total_bytes <= 0 or saved_bytes <= 0:
        return "0"
    pct = max(0.0, min(100.0, (float(saved_bytes) / float(total_bytes)) * 100.0))
    rounded = round(pct)
    if abs(pct - rounded) < 0.05 or pct >= 99.95:
        return str(int(rounded))
    return f"{pct:.1f}".rstrip("0").rstrip(".")


def _fs_path(path: str) -> str:
    """Normalizes path and adds Windows extended-length prefix (\\\\?\\) when needed."""
    abs_p = os.path.abspath(path)
    if os.name == "nt" and len(abs_p) >= 240 and not abs_p.startswith("\\\\?\\"):
        if abs_p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_p[2:]
        return "\\\\?\\" + abs_p
    return abs_p


def _is_disk_full_oserror(exc: BaseException) -> bool:
    if isinstance(exc, InsufficientDiskSpaceError):
        return True
    err_no = getattr(exc, "errno", None)
    win_err = getattr(exc, "winerror", None)
    return err_no == errno.ENOSPC or win_err in (112, 39)


def _check_disk_space(dest_dir: str, needed_bytes: int) -> None:
    if needed_bytes <= 0:
        return
    probe_dir = os.path.abspath(dest_dir)
    while probe_dir and not os.path.exists(_fs_path(probe_dir)):
        parent = os.path.dirname(probe_dir)
        if parent == probe_dir:
            break
        probe_dir = parent
    if not probe_dir or not os.path.exists(_fs_path(probe_dir)):
        return
    usage = shutil.disk_usage(_fs_path(probe_dir))
    if usage.free < needed_bytes:
        logger.warning(
            "Insufficient disk space: need=%d bytes free=%d bytes",
            needed_bytes,
            usage.free,
        )
        raise InsufficientDiskSpaceError(
            format_user_error(ERR_DISK_FULL, lang="en")
        )


def _set_dir_hidden_win32(path: str) -> None:
    """Marks a directory with Win32 `FILE_ATTRIBUTE_HIDDEN` (best-effort, no-op on non-Windows)."""
    if os.name != "nt" or not path:
        return
    try:
        import ctypes

        FILE_ATTRIBUTE_HIDDEN = 0x02
        INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
        k32 = ctypes.windll.kernel32
        fs_p = _fs_path(path)
        attrs = int(k32.GetFileAttributesW(fs_p))
        if attrs != INVALID_FILE_ATTRIBUTES and not (attrs & FILE_ATTRIBUTE_HIDDEN):
            k32.SetFileAttributesW(fs_p, attrs | FILE_ATTRIBUTE_HIDDEN)
    except Exception:
        pass


def _ensure_parts_dir(parts_dir: str, *, hide_in_output: bool = False) -> None:
    os.makedirs(_fs_path(parts_dir), exist_ok=True)
    if hide_in_output:
        _set_dir_hidden_win32(parts_dir)


def _safe_remove_dir(path: Optional[str]) -> None:
    if not path:
        return
    fs_p = _fs_path(path)
    if os.path.exists(fs_p):
        shutil.rmtree(fs_p, ignore_errors=True)


def _safe_remove_file(path: Optional[str]) -> None:
    if not path:
        return
    fs_p = _fs_path(path)
    try:
        if os.path.isfile(fs_p):
            os.remove(fs_p)
    except Exception:
        pass


CONNECTION_PRESETS: dict[str, tuple[tuple[float, float], int, float]] = {
    "high": ((8.0, 15.0), 3, 0.3),
    "medium": ((10.0, 30.0), 5, 0.75),
    "low": ((15.0, 60.0), 8, 1.5),
}


def get_connection_preset(conn_type: Any) -> tuple[tuple[float, float], int, float]:
    """Single-source `connection_type` preset resolver (`((connect_s, read_s), max_retries, backoff_s)`).

    Corrupt or unknown values always fall back cleanly to `"high"` (`(8s/15s), 3 retries, 0.3s backoff`).
    """
    if isinstance(conn_type, str):
        key = conn_type.strip().lower()
        if key in CONNECTION_PRESETS:
            return CONNECTION_PRESETS[key]
    return CONNECTION_PRESETS["high"]


@dataclass
class DownloadResult:
    success: bool
    bytes_downloaded: int
    num_parts: int
    output_path: str
    error: Optional[str] = None
    final_url: Optional[str] = None
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    resume_supported: Optional[bool] = None
    parts_dir: Optional[str] = None
    part_ranges: Optional[list[dict]] = None
    notice: Optional[str] = None
    content_encoding: Optional[str] = None
    transfer_encoding: Optional[str] = None
    probe_reason: Optional[str] = None
    probed_at: Optional[float] = None

    def __post_init__(self) -> None:
        if self.error:
            self.error = scrub_secrets_from_log_text(self.error)
            if contains_sensitive_or_raw_details(self.error):
                self.error = format_user_error(self.error, lang="en")


class Non206RangeResponseError(Exception):
    pass


class FileChangedOnServerError(Exception):
    pass


class ResumeNotSupportedError(Exception):
    pass


class SignedUrlExpiredError(Exception):
    pass


class PartFileInvalidError(Exception):
    pass


class InsufficientDiskSpaceError(OSError):
    pass


def _validate_resume_validators(
    *,
    old_etag: Optional[str],
    old_lm: Optional[str],
    old_total: int,
    old_enc: Optional[str],
    new_etag: Optional[str],
    new_lm: Optional[str],
    new_total: Optional[int],
    new_enc: Optional[str],
) -> Optional[str]:
    """Returns a specific restart-reason string if remote resource changed, else None."""
    norm_old_enc = (old_enc or "").strip().lower()
    if norm_old_enc == "identity":
        norm_old_enc = ""
    norm_new_enc = (new_enc or "").strip().lower()
    if norm_new_enc == "identity":
        norm_new_enc = ""
    if _is_compressed_encoding(norm_new_enc) or (norm_old_enc and norm_new_enc and norm_old_enc != norm_new_enc):
        return "File changed on server, restarting: Content-Encoding changed"

    if old_total > 0 and new_total is not None and new_total > 0 and new_total != old_total:
        return "File changed on server, restarting: Content-Length changed"

    clean_old_lm = (old_lm or "").strip() or None
    clean_new_lm = (new_lm or "").strip() or None
    if clean_old_lm and clean_new_lm and clean_new_lm != clean_old_lm:
        return "File changed on server, restarting: Last-Modified changed"

    # Strong ETag change is tolerated ONLY when Last-Modified & size both explicitly match (CDN edge-node variance)
    lm_explicit_match = bool(clean_old_lm and clean_new_lm and clean_old_lm == clean_new_lm)
    size_explicit_match = bool(old_total > 0 and new_total is not None and new_total == old_total)
    same_edge_resource = lm_explicit_match and (size_explicit_match or new_total is None or new_total <= 0)

    old_strong = _strong_etag(old_etag)
    new_strong = _strong_etag(new_etag)
    if old_strong and new_strong and old_strong != new_strong and not same_edge_resource:
        return "File changed on server, restarting: ETag mismatch"

    # Weak ETags never cause restart if Last-Modified or Content-Length validates the resource;
    # only flag weak ETag mismatch when neither Last-Modified nor size confirms continuity.
    if (
        (old_etag and new_etag)
        and (_is_weak_etag(old_etag) or _is_weak_etag(new_etag))
        and old_etag.strip() != new_etag.strip()
        and not lm_explicit_match
        and not size_explicit_match
    ):
        return "File changed on server, restarting: ETag mismatch (weak ETag)"

    return None


class _PartRateOrRangeRejectedError(Exception):
    pass


class _LiveSpeedLimiter:
    """Thread-safe shared token-bucket rate limiter supporting live rate changes across 1..N parts."""

    def __init__(self, rate_provider: Callable[[], int]):
        self._rate_provider = rate_provider
        self._lock = threading.Lock()
        self._last_ts = time.monotonic()
        self._tokens = 0.0
        self._last_rate = 0

    def current_rate(self) -> int:
        try:
            return max(0, int(self._rate_provider() or 0))
        except Exception:
            return 0

    def is_active(self) -> bool:
        return self.current_rate() > 0

    def throttle(self, n_bytes: int, stop_event: Optional[threading.Event] = None) -> bool:
        """Consumes `n_bytes` from the shared bucket, sleeping in <=60 ms interruptible slices if needed.
        Returns True if interrupted by `stop_event`, False otherwise."""
        if n_bytes <= 0:
            return bool(stop_event and stop_event.is_set())
        charged = False
        while True:
            rate = self.current_rate()
            if rate <= 0:
                if charged:
                    with self._lock:
                        self._tokens = 0.0
                        self._last_rate = 0
                        self._last_ts = time.monotonic()
                return bool(stop_event and stop_event.is_set())
            now = time.monotonic()
            with self._lock:
                burst = float(max(16384, min(rate // 4, 32768)))
                if self._last_rate != rate:
                    self._tokens = max(-burst, min(burst, self._tokens))
                    self._last_ts = now
                    self._last_rate = rate
                else:
                    elapsed = max(0.0, now - self._last_ts)
                    self._tokens = min(burst, self._tokens + elapsed * float(rate))
                    self._last_ts = now
                if not charged:
                    self._tokens -= float(n_bytes)
                    charged = True
                if self._tokens >= 0.0:
                    return bool(stop_event and stop_event.is_set())
                wait_s = (-self._tokens) / float(rate)
            slice_s = min(wait_s, 0.06)
            if stop_event is not None:
                if stop_event.wait(slice_s):
                    return True
            else:
                time.sleep(slice_s)


class DownloadEngine:
    """Core download engine supporting parallel chunked downloads via HTTP Range + safe Resume."""

    MERGE_BUFFER_SIZE = 16 * 1024 * 1024  # 16 MB streaming merge buffer
    PROBE_FRESH_TTL_S = 60.0  # Freshness window (seconds) before re-verifying Range support

    def _create_session(self) -> Any:
        req = _requests()
        from requests.adapters import HTTPAdapter, Retry
        s = req.Session()
        adapter = HTTPAdapter(
            pool_connections=32,
            pool_maxsize=32,
            max_retries=Retry(
                total=0,
                connect=1,
                read=0,
                status=0,
            ),
        )
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
            "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        })
        return s

    def __init__(self, session: Optional[Any] = None):
        self._session: Optional[Any] = session

    @property
    def session(self) -> Any:
        if self._session is None:
            self._session = self._create_session()
        return self._session

    @session.setter
    def session(self, value: Optional[Any]) -> None:
        self._session = value

    def close(self) -> None:
        """Closes the engine's pooled HTTP session deterministically to avoid socket/handle leaks."""
        sess = getattr(self, "_session", None)
        if sess is not None:
            try:
                sess.close()
            except Exception:
                pass
            self._session = None

    def get_filename(self, url: str) -> str:
        """Determines proper filename from Content-Disposition, URL path, query params, or MIME type."""
        try:
            parsed = urllib.parse.urlparse(url)
            base = os.path.basename(parsed.path)

            qs = urllib.parse.parse_qs(parsed.query)
            query_ext = ""
            for k in ["format", "ext", "extension"]:
                if k in qs and qs[k][0]:
                    fmt = qs[k][0].lower().strip(".")
                    if fmt in ["jpg", "jpeg", "png", "webp", "gif", "svg", "avif", "mp4", "mp3", "pdf", "zip"]:
                        query_ext = f".{fmt}"
                        break

            resp = self.session.head(url, headers={"Accept-Encoding": "identity"}, allow_redirects=True, timeout=10)
            if resp.status_code >= 400:
                resp = self.session.get(url, headers={"Accept-Encoding": "identity"}, stream=True, allow_redirects=True, timeout=10)

            try:
                cd_name = _parse_content_disposition_filename(_hdr(resp.headers, "Content-Disposition"))
                if cd_name:
                    return cd_name

                final_parsed = urllib.parse.urlparse(resp.url or url)
                final_base = os.path.basename(final_parsed.path) or base

                if final_base and "." in final_base:
                    return urllib.parse.unquote(final_base)

                if query_ext:
                    fname = final_base if final_base else "image"
                    return f"{fname}{query_ext}"

                ct = _hdr(resp.headers, "Content-Type").split(";")[0].strip().lower()
                mime_map = {
                    "image/jpeg": ".jpg",
                    "image/jpg": ".jpg",
                    "image/png": ".png",
                    "image/webp": ".webp",
                    "image/gif": ".gif",
                    "image/svg+xml": ".svg",
                    "image/avif": ".avif",
                    "image/bmp": ".bmp",
                    "image/x-icon": ".ico",
                    "video/mp4": ".mp4",
                    "video/webm": ".webm",
                    "video/x-matroska": ".mkv",
                    "audio/mpeg": ".mp3",
                    "audio/mp4": ".m4a",
                    "audio/ogg": ".ogg",
                    "audio/wav": ".wav",
                    "application/zip": ".zip",
                    "application/x-rar-compressed": ".rar",
                    "application/x-7z-compressed": ".7z",
                    "application/pdf": ".pdf",
                }
                ext = mime_map.get(ct, "")
                if final_base and ext:
                    return f"{final_base}{ext}"
                if ext:
                    prefix = "image" if "image" in ct else "download"
                    return f"{prefix}{ext}"
                return final_base if final_base else "download.bin"
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        except Exception:
            parsed = urllib.parse.urlparse(url)
            base = os.path.basename(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)
            for k in ["format", "ext", "extension"]:
                if k in qs and qs[k][0]:
                    fmt = qs[k][0].lower().strip(".")
                    if fmt in ["jpg", "jpeg", "png", "webp", "gif", "svg", "avif", "mp4", "mp3", "pdf", "zip"]:
                        fname = base if base else "image"
                        return f"{fname}.{fmt}"
            return base if base else "download.bin"

    def verify_range_lightweight(
        self,
        url: str,
        headers: Optional[dict] = None,
        timeout: tuple[float, float] = (5.0, 10.0),
        session: Optional[requests.Session] = None,
    ) -> dict:
        """Lightweight single-request Range verification (GET Range: bytes=0-0, immediate close).

        Requires HTTP 206 with a valid Content-Range starting at 0 and identity Content-Encoding
        before reporting accept_ranges=True. Returns accept_ranges=None on transient/network errors.
        """
        s = session or self.session
        probe_hdrs = {"Accept-Encoding": "identity", "Range": "bytes=0-0"}
        if headers:
            probe_hdrs.update(headers)
        resp = None
        try:
            resp = s.get(url, headers=probe_hdrs, stream=True, allow_redirects=True, timeout=timeout)
            for _ra_try in range(2):
                r_sc = int(getattr(resp, "status_code", 0) or 0)
                if r_sc not in (429, 503):
                    break
                ra_delay = _parse_retry_after(_hdr(resp.headers, "Retry-After"), max_wait_s=11.0)
                if ra_delay is None:
                    break
                try:
                    resp.close()
                except Exception:
                    pass
                time.sleep(ra_delay)
                resp = s.get(url, headers=probe_hdrs, stream=True, allow_redirects=True, timeout=timeout)

            sc = int(getattr(resp, "status_code", 0) or 0)
            resp_url = getattr(resp, "url", None)
            f_url = resp_url if isinstance(resp_url, str) and resp_url else url
            etag_v = _hdr(resp.headers, "ETag") or None
            lm_v = _hdr(resp.headers, "Last-Modified") or None
            enc_v = _hdr(resp.headers, "Content-Encoding").lower()
            te_v = _hdr(resp.headers, "Transfer-Encoding").lower()
            ar_hdr = _hdr(resp.headers, "Accept-Ranges").lower() or None
            cr_hdr = _hdr(resp.headers, "Content-Range")
            parsed_cr = _parse_content_range(cr_hdr)
            raw_cl = _hdr(resp.headers, "Content-Length", "0")
            cl_num = int(raw_cl) if raw_cl.isdigit() else 0
            compressed = _is_compressed_encoding(enc_v)

            accept_ranges: Optional[bool] = None
            probe_reason: Optional[str] = None
            total_cl = 0

            if sc == 206:
                if compressed:
                    accept_ranges = False
                    probe_reason = "content-encoding not resumable"
                elif parsed_cr is not None and parsed_cr[0] == 0:
                    accept_ranges = True
                    if parsed_cr[2] is not None and parsed_cr[2] > 0:
                        total_cl = int(parsed_cr[2])
                else:
                    accept_ranges = False
                    probe_reason = "missing or invalid Content-Range"
            elif sc == 200:
                accept_ranges = False
                if not compressed and cl_num > 0:
                    total_cl = cl_num
                if compressed:
                    probe_reason = "content-encoding not resumable"
                elif ar_hdr == "none":
                    probe_reason = "server has no Accept-Ranges"
                elif te_v == "chunked":
                    probe_reason = "chunked transfer without Range"
                else:
                    probe_reason = "server returned 200 instead of 206"
            elif sc == 416:
                if parsed_cr and parsed_cr[2] == 0:
                    total_cl = 0
                accept_ranges = False
                probe_reason = "server has no Accept-Ranges"
            elif sc in (400, 405, 501):
                accept_ranges = False
                probe_reason = "server has no Accept-Ranges"
            elif sc >= 400 or sc == 0:
                accept_ranges = None

            ok = 0 < sc < 400
            return {
                "ok": ok,
                "status_code": sc,
                "final_url": f_url,
                "content_length": total_cl,
                "accept_ranges": accept_ranges,
                "accept_ranges_header": ar_hdr,
                "etag": etag_v,
                "etag_is_weak": _is_weak_etag(etag_v),
                "last_modified": lm_v,
                "content_encoding": enc_v,
                "transfer_encoding": te_v,
                "content_disposition_filename": _parse_content_disposition_filename(
                    _hdr(resp.headers, "Content-Disposition")
                ),
                "used_get": True,
                "range_probe_status": sc,
                "probe_reason": probe_reason,
                "probed_at": time.time() if ok else None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "status_code": 0,
                "final_url": url,
                "content_length": 0,
                "accept_ranges": None,
                "accept_ranges_header": None,
                "etag": None,
                "etag_is_weak": False,
                "last_modified": None,
                "content_encoding": "",
                "transfer_encoding": "",
                "content_disposition_filename": None,
                "used_get": True,
                "range_probe_status": None,
                "probe_reason": None,
                "probed_at": None,
                "error": scrub_secrets_from_log_text(exc),
            }
        finally:
            if resp is not None:
                try:
                    resp.close()
                except Exception:
                    pass

    def probe_info(
        self,
        url: str,
        headers: Optional[dict] = None,
        timeout: tuple[float, float] = (8.0, 15.0),
        session: Optional[requests.Session] = None,
        allow_get_fallback: bool = True,
        allow_range_probe: bool = True,
        max_retries: int = 0,
        backoff_factor: float = 0.3,
        stop_event: Optional[threading.Event] = None,
    ) -> dict:
        """Probes URL via HEAD + Range bytes=0-0 verification for size, tri-state Range support, validators, and redirects."""
        s = session or self.session
        req_headers = {"Accept-Encoding": "identity"}
        if headers:
            req_headers.update(headers)

        def _extract_meta(resp_obj: Any, prev: Optional[dict] = None) -> dict:
            base = dict(prev or {})
            raw_cl = _hdr(resp_obj.headers, "Content-Length", "0")
            try:
                cl = max(0, int(raw_cl))
            except Exception:
                cl = 0
            cr_hdr = _hdr(resp_obj.headers, "Content-Range")
            parsed_cr = _parse_content_range(cr_hdr)
            if parsed_cr and parsed_cr[2] is not None and parsed_cr[2] > 0:
                total_cl = parsed_cr[2]
            elif getattr(resp_obj, "status_code", 0) == 206:
                total_cl = int(base.get("content_length", 0) or 0)
            else:
                total_cl = cl if cl > 0 else int(base.get("content_length", 0) or 0)

            ar_hdr = _hdr(resp_obj.headers, "Accept-Ranges").lower()
            if ar_hdr:
                base["accept_ranges_header"] = ar_hdr
            etag_v = _hdr(resp_obj.headers, "ETag") or base.get("etag") or None
            lm_v = _hdr(resp_obj.headers, "Last-Modified") or base.get("last_modified") or None
            enc_v = _hdr(resp_obj.headers, "Content-Encoding").lower()
            te_v = _hdr(resp_obj.headers, "Transfer-Encoding").lower()
            cd_name = _parse_content_disposition_filename(_hdr(resp_obj.headers, "Content-Disposition")) or base.get("content_disposition_filename")
            sc = int(getattr(resp_obj, "status_code", 0) or 0)
            resp_u = getattr(resp_obj, "url", None)
            f_url = resp_u if isinstance(resp_u, str) and resp_u else (base.get("final_url") or url)

            ar_val: Optional[bool] = base.get("accept_ranges")
            p_reason: Optional[str] = base.get("probe_reason")
            if ar_hdr == "none":
                ar_val = False
                p_reason = p_reason or "server has no Accept-Ranges"
            elif sc == 206:
                if parsed_cr is not None and parsed_cr[0] == 0:
                    ar_val = True
                else:
                    ar_val = False
                    p_reason = "missing or invalid Content-Range"
            elif ar_hdr == "bytes":
                ar_val = True

            if _is_compressed_encoding(enc_v):
                ar_val = False
                p_reason = "content-encoding not resumable"
                total_cl = 0

            ok_flag = 0 < sc < 400
            return {
                "ok": ok_flag,
                "status_code": sc,
                "final_url": f_url,
                "content_length": total_cl,
                "accept_ranges": ar_val,
                "accept_ranges_header": base.get("accept_ranges_header"),
                "etag": etag_v,
                "etag_is_weak": _is_weak_etag(etag_v),
                "last_modified": lm_v,
                "content_encoding": enc_v,
                "transfer_encoding": te_v,
                "content_disposition_filename": cd_name,
                "used_get": bool(base.get("used_get", False)),
                "range_probe_status": base.get("range_probe_status"),
                "probe_reason": p_reason,
                "probed_at": time.time() if ok_flag else None,
            }

        try:
            validate_download_url(url)
            retries_n = max(0, int(max_retries or 0))
            bo_val = max(0.0, float(backoff_factor if backoff_factor is not None else 0.3))

            def _sleep_interruptible(sec: float) -> bool:
                if sec <= 0:
                    return bool(stop_event and stop_event.is_set())
                if stop_event is not None:
                    return bool(stop_event.wait(sec))
                time.sleep(sec)
                return False

            def _do_req_with_ra(method: str, target_url: str, hdrs: dict, *, stream_flag: bool = False):
                last_exc: Optional[BaseException] = None
                last_resp = None
                for attempt in range(retries_n + 1):
                    if stop_event is not None and stop_event.is_set():
                        raise DownloadAborted("Download stopped by user")
                    try:
                        r = (
                            s.head(target_url, headers=hdrs, allow_redirects=True, timeout=timeout)
                            if method == "HEAD"
                            else s.get(target_url, headers=hdrs, stream=stream_flag, allow_redirects=True, timeout=timeout)
                        )
                    except _requests().RequestException as exc:
                        last_exc = exc
                        if attempt < retries_n:
                            wait_s = min(5.0, bo_val * (2 ** attempt))
                            if _sleep_interruptible(wait_s):
                                raise DownloadAborted("Download stopped by user") from exc
                            continue
                        raise

                    r_sc = int(getattr(r, "status_code", 0) or 0)
                    # Retry-After (429/503) even when max_retries==0 (legacy behavior up to 2 RA hops)
                    if r_sc in (429, 503):
                        ra_delay = _parse_retry_after(_hdr(r.headers, "Retry-After"), max_wait_s=11.0)
                        if ra_delay is not None and (attempt < retries_n or (retries_n == 0 and attempt < 2)):
                            try:
                                r.close()
                            except Exception:
                                pass
                            if _sleep_interruptible(ra_delay):
                                raise DownloadAborted("Download stopped by user")
                            if retries_n == 0:
                                # Preserve 2-hop Retry-After even when caller left default max_retries=0
                                r = (
                                    s.head(target_url, headers=hdrs, allow_redirects=True, timeout=timeout)
                                    if method == "HEAD"
                                    else s.get(target_url, headers=hdrs, stream=stream_flag, allow_redirects=True, timeout=timeout)
                                )
                                return r
                            continue
                    if r_sc in (429, 500, 502, 503, 504) and attempt < retries_n:
                        try:
                            r.close()
                        except Exception:
                            pass
                        wait_s = min(5.0, bo_val * (2 ** attempt))
                        if _sleep_interruptible(wait_s):
                            raise DownloadAborted("Download stopped by user")
                        continue
                    last_resp = r
                    return r

                if last_resp is not None:
                    return last_resp
                if last_exc is not None:
                    raise last_exc
                raise _requests().RequestException("Probe failed")

            resp = _do_req_with_ra("HEAD", url, req_headers)
            meta: dict = {}
            try:
                head_sc = int(getattr(resp, "status_code", 0) or 0)
                if 0 < head_sc < 400:
                    meta = _extract_meta(resp)
                    ar_hdr = meta.get("accept_ranges_header") or ""
                    enc_v = meta.get("content_encoding") or ""
                    te_v = meta.get("transfer_encoding") or ""
                    head_cl = int(meta.get("content_length", 0) or 0)
                    # Verify via lightweight Range: bytes=0-0 when HEAD omitted Accept-Ranges, omitted Content-Length, or is chunked
                    if (
                        allow_get_fallback
                        and allow_range_probe
                        and ar_hdr != "none"
                        and not _is_compressed_encoding(enc_v)
                        and (not ar_hdr or head_cl <= 0 or te_v == "chunked")
                    ):
                        resp.close()
                        vinfo = self.verify_range_lightweight(
                            meta["final_url"] or url,
                            headers=headers,
                            timeout=timeout,
                            session=s,
                        )
                        if not vinfo.get("ok") and vinfo.get("accept_ranges") is None:
                            v_sc = int(vinfo.get("status_code", 0) or 0)
                            meta["ok"] = False
                            meta["status_code"] = v_sc
                            meta["used_get"] = True
                            meta["range_probe_status"] = v_sc
                            meta["accept_ranges"] = None
                            meta["probe_reason"] = None
                            meta["probed_at"] = None
                            meta["error"] = vinfo.get("error") or (
                                f"HTTP {v_sc} probing Range" if v_sc else "Network error probing Range"
                            )
                        elif vinfo.get("status_code"):
                            meta["used_get"] = True
                            meta["range_probe_status"] = vinfo.get("status_code")
                            meta["accept_ranges"] = vinfo.get("accept_ranges")
                            meta["probe_reason"] = vinfo.get("probe_reason")
                            if vinfo.get("content_length", 0) > 0 or _is_compressed_encoding(vinfo.get("content_encoding") or ""):
                                meta["content_length"] = vinfo.get("content_length", 0)
                            meta["final_url"] = vinfo.get("final_url") or meta.get("final_url") or url
                            meta["etag"] = vinfo.get("etag") or meta.get("etag")
                            meta["last_modified"] = vinfo.get("last_modified") or meta.get("last_modified")
                            meta["content_encoding"] = vinfo.get("content_encoding") or meta.get("content_encoding") or ""
                            meta["transfer_encoding"] = vinfo.get("transfer_encoding") or meta.get("transfer_encoding") or ""
                            meta["content_disposition_filename"] = (
                                vinfo.get("content_disposition_filename") or meta.get("content_disposition_filename")
                            )
                            meta["probed_at"] = vinfo.get("probed_at") or meta.get("probed_at")
                    elif ar_hdr == "none":
                        meta["accept_ranges"] = False
                        meta["probe_reason"] = "server has no Accept-Ranges"
                    logger.info(
                        "Probe %s -> status=%s final_url=%s accept_ranges=%s cl=%s etag=%s lm=%s enc=%s",
                        redact_url_for_log(url),
                        meta.get("status_code"),
                        redact_url_for_log(meta.get("final_url")),
                        meta.get("accept_ranges"),
                        meta.get("content_length"),
                        meta.get("etag") or "-",
                        meta.get("last_modified") or "-",
                        meta.get("content_encoding") or "identity",
                    )
                    return meta

                if (
                    allow_get_fallback
                    and head_sc not in (401, 403, 404, 408, 410, 429)
                    and not (head_sc >= 500 and head_sc != 501)
                ):
                    resp.close()
                    if allow_range_probe:
                        vinfo = self.verify_range_lightweight(url, headers=headers, timeout=timeout, session=s)
                        if vinfo.get("status_code") not in (400, 416, 501):
                            logger.info(
                                "Probe(GET-Range) %s -> status=%s final_url=%s accept_ranges=%s cl=%s etag=%s lm=%s",
                                redact_url_for_log(url),
                                vinfo.get("status_code"),
                                redact_url_for_log(vinfo.get("final_url")),
                                vinfo.get("accept_ranges"),
                                vinfo.get("content_length"),
                                vinfo.get("etag") or "-",
                                vinfo.get("last_modified") or "-",
                            )
                            return vinfo
                    resp = _do_req_with_ra("GET", url, req_headers, stream_flag=True)
                    g_sc = int(getattr(resp, "status_code", 0) or 0)
                    meta = _extract_meta(resp, {"used_get": True, "range_probe_status": None})
                    if g_sc == 200:
                        meta["accept_ranges"] = False
                        meta["probe_reason"] = meta.get("probe_reason") or "server has no Accept-Ranges"
                    elif g_sc >= 400:
                        meta["ok"] = False
                        meta["accept_ranges"] = None
                        meta["content_length"] = 0
                        meta["probed_at"] = None
                        meta["error"] = log_download_error(
                            logger,
                            "Probe(GET) HTTP error",
                            f"HTTP {g_sc} probing URL",
                            url=url,
                            status_code=g_sc,
                        )
                    logger.info(
                        "Probe(GET) %s -> status=%s final_url=%s accept_ranges=%s cl=%s etag=%s lm=%s",
                        redact_url_for_log(url),
                        meta.get("status_code"),
                        redact_url_for_log(meta.get("final_url")),
                        meta.get("accept_ranges"),
                        meta.get("content_length"),
                        meta.get("etag") or "-",
                        meta.get("last_modified") or "-",
                    )
                    return meta

                resp_u = getattr(resp, "url", None)
                head_err = log_download_error(
                    logger,
                    "Probe HTTP error",
                    f"HTTP {head_sc} probing URL",
                    url=url,
                    status_code=head_sc,
                )
                return {
                    "ok": False,
                    "status_code": head_sc,
                    "final_url": resp_u if isinstance(resp_u, str) and resp_u else url,
                    "content_length": 0,
                    "accept_ranges": None,
                    "accept_ranges_header": None,
                    "etag": None,
                    "etag_is_weak": False,
                    "last_modified": None,
                    "content_encoding": "",
                    "transfer_encoding": "",
                    "content_disposition_filename": None,
                    "used_get": False,
                    "range_probe_status": None,
                    "probe_reason": None,
                    "probed_at": None,
                    "error": head_err,
                }
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        except Exception as exc:
            probe_err = log_download_error(logger, "Probe failed", exc, url=url)
            return {
                "ok": False,
                "status_code": 0,
                "final_url": url,
                "content_length": 0,
                "accept_ranges": None,
                "accept_ranges_header": None,
                "etag": None,
                "etag_is_weak": False,
                "last_modified": None,
                "content_encoding": "",
                "transfer_encoding": "",
                "content_disposition_filename": None,
                "used_get": False,
                "range_probe_status": None,
                "probe_reason": None,
                "probed_at": None,
                "error": probe_err,
            }

    def probe(
        self,
        url: str,
        headers: Optional[dict] = None,
        timeout: tuple[float, float] = (8.0, 15.0),
        max_retries: int = 0,
        backoff_factor: float = 0.3,
        stop_event: Optional[threading.Event] = None,
    ) -> tuple[int, bool]:
        """Probes the remote URL for Content-Length and Range support."""
        info = self.probe_info(
            url,
            headers=headers,
            timeout=timeout,
            max_retries=max_retries,
            backoff_factor=backoff_factor,
            stop_event=stop_event,
        )
        return int(info.get("content_length", 0) or 0), bool(info.get("accept_ranges", False))

    @staticmethod
    def part_dir_for_task(
        output_path: str,
        task_id: Optional[str],
        temp_dir: Optional[str] = None,
    ) -> str:
        if temp_dir and str(temp_dir).strip():
            base_dir = os.path.abspath(str(temp_dir).strip())
        else:
            base_dir = os.path.dirname(os.path.abspath(output_path))
        if task_id:
            safe_tid = re.sub(r"[^A-Za-z0-9_-]", "_", str(task_id))
            return os.path.join(base_dir, f".jpd_{safe_tid}")
        digest = hashlib.sha1(os.path.abspath(output_path).encode("utf-8", errors="ignore")).hexdigest()[:10]
        return os.path.join(base_dir, f".jpd_direct_{digest}")

    @staticmethod
    def reconcile_part_file(part_file: str, recorded_bytes: int, max_len: int = 0) -> int:
        """Ensures part_file size matches recorded_bytes; truncates overshoot, updates undershoot."""
        rec = max(0, int(recorded_bytes or 0))
        if max_len > 0:
            rec = min(rec, max_len)
        fs_pf = _fs_path(part_file)
        if os.path.exists(fs_pf):
            actual = os.path.getsize(fs_pf)
            if actual > rec:
                with open(fs_pf, "r+b") as f:
                    f.truncate(rec)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                return rec
            return actual
        return 0

    @staticmethod
    def _parse_content_range_total(header_val: str) -> Optional[int]:
        parsed = _parse_content_range(header_val)
        return parsed[2] if parsed else None

    @staticmethod
    def _sleep_interruptible(stop_event: Optional[threading.Event], delay_s: float) -> bool:
        """Sleeps up to delay_s checking stop_event frequently; returns True if stopped."""
        if delay_s <= 0:
            return bool(stop_event and stop_event.is_set())
        if stop_event is not None:
            return stop_event.wait(delay_s)
        time.sleep(delay_s)
        return False

    def _download_part(
        self,
        url: str,
        start: int,
        end: int,
        part_file: str,
        progress_callback=None,
        stop_event: Optional[threading.Event] = None,
        headers: Optional[dict] = None,
        direct_write: bool = False,
        session: Optional[requests.Session] = None,
        speed_limit_bps: int = 0,
        *,
        existing_bytes: int = 0,
        if_range: Optional[str] = None,
        expected_etag: Optional[str] = None,
        expected_last_modified: Optional[str] = None,
        expected_total: int = 0,
        expected_encoding: Optional[str] = None,
        is_resuming: bool = False,
        validate_existing: bool = False,
        timeout: tuple[float, float] = (8.0, 15.0),
        max_retries: int = 3,
        backoff_factor: float = 0.3,
        meta_sink: Optional[dict] = None,
        allow_long_retry_after: bool = True,
        abort_attempt_event: Optional[threading.Event] = None,
        trusted_dest_real: Optional[str] = None,
        expected_dir_path: Optional[str] = None,
        speed_limiter: Optional[_LiveSpeedLimiter] = None,
    ) -> int:
        part_len = max(0, end - start + 1)
        fs_pf = _fs_path(part_file)
        cur_written = self.reconcile_part_file(part_file, existing_bytes, max_len=part_len) if validate_existing else max(0, int(existing_bytes or 0))
        if cur_written >= part_len and part_len > 0:
            return part_len

        s = session or self.session
        last_err: Optional[Exception] = None
        safe_if_range = _choose_if_range(
            if_range if if_range and not _is_weak_etag(if_range) else expected_etag,
            expected_last_modified,
        )

        for attempt in range(max(0, int(max_retries)) + 1):
            if (stop_event and stop_event.is_set()) or (abort_attempt_event and abort_attempt_event.is_set()):
                return cur_written

            # Re-check disk size on retry so only missing tail bytes are requested
            if attempt > 0 and not direct_write:
                cur_written = os.path.getsize(fs_pf) if os.path.exists(fs_pf) else 0
                cur_written = min(cur_written, part_len)
                if cur_written >= part_len and part_len > 0:
                    return part_len

            req_start = start + cur_written
            req_headers = {
                "Range": f"bytes={req_start}-{end}",
                "Accept-Encoding": "identity",
            }
            had_saved_data = bool(is_resuming or cur_written > 0)
            if had_saved_data and safe_if_range:
                req_headers["If-Range"] = safe_if_range
            if headers:
                req_headers.update(headers)

            resp = None
            retry_delay_override: Optional[float] = None
            try:
                logger.info(
                    "HTTP GET %s [part %s-%s] Range=%s If-Range=%s",
                    redact_url_for_log(url),
                    start,
                    end,
                    req_headers.get("Range", "-"),
                    req_headers.get("If-Range", "(none)"),
                )
                resp = s.get(url, headers=req_headers, stream=True, allow_redirects=True, timeout=timeout)
                if (stop_event and stop_event.is_set()) or (abort_attempt_event and abort_attempt_event.is_set()):
                    return cur_written

                sc = int(getattr(resp, "status_code", 0) or 0)
                resp_etag = _hdr(resp.headers, "ETag") or None
                resp_lm = _hdr(resp.headers, "Last-Modified") or None
                resp_enc = _hdr(resp.headers, "Content-Encoding").lower()
                resp_te = _hdr(resp.headers, "Transfer-Encoding").lower()
                resp_cr = _hdr(resp.headers, "Content-Range")
                resp_cl_str = _hdr(resp.headers, "Content-Length")
                resp_cl = int(resp_cl_str) if resp_cl_str.isdigit() else None

                logger.info(
                    "HTTP %s %s Content-Range=%s Content-Length=%s ETag=%s Last-Modified=%s Content-Encoding=%s Transfer-Encoding=%s",
                    sc,
                    redact_url_for_log(getattr(resp, "url", None) or url),
                    resp_cr or "-",
                    resp_cl_str or "-",
                    resp_etag or "-",
                    resp_lm or "-",
                    resp_enc or "-",
                    resp_te or "-",
                )

                if sc == 200:
                    if had_saved_data:
                        if abort_attempt_event is not None:
                            abort_attempt_event.set()
                        reason = _validate_resume_validators(
                            old_etag=expected_etag,
                            old_lm=expected_last_modified,
                            old_total=expected_total,
                            old_enc=expected_encoding,
                            new_etag=resp_etag,
                            new_lm=resp_lm,
                            new_total=resp_cl,
                            new_enc=resp_enc,
                        )
                        if reason:
                            raise FileChangedOnServerError(reason)
                        raise ResumeNotSupportedError(
                            "Server does not support resume, restarting: server returned 200 instead of 206"
                        )
                    if req_start > 0 or (expected_total > 0 and end < expected_total - 1):
                        if abort_attempt_event is not None:
                            abort_attempt_event.set()
                        raise Non206RangeResponseError(
                            "Server returned 200 instead of 206 (server ignores Range)"
                        )

                if sc in (401, 403, 410) and had_saved_data:
                    if abort_attempt_event is not None:
                        abort_attempt_event.set()
                    raise SignedUrlExpiredError(f"Resume failed, restarting: signed URL expired ({sc})")

                if sc == 412 and had_saved_data:
                    if abort_attempt_event is not None:
                        abort_attempt_event.set()
                    raise FileChangedOnServerError("File changed on server, restarting: precondition failed (412)")

                if sc == 416 and had_saved_data:
                    if abort_attempt_event is not None:
                        abort_attempt_event.set()
                    cr_416 = _parse_content_range(resp_cr)
                    cr_tot_416 = cr_416[2] if cr_416 else None
                    if cr_tot_416 is not None and expected_total > 0 and cr_tot_416 != expected_total:
                        raise FileChangedOnServerError("File changed on server, restarting: Content-Length changed")
                    raise PartFileInvalidError("Resume failed, restarting: part file missing or invalid")

                if sc in (429, 503):
                    ra_s = _parse_retry_after(_hdr(resp.headers, "Retry-After"), max_wait_s=11.0)
                    # On high-concurrency multi-part transfers, long Retry-After (>=2s) should
                    # step down concurrency immediately instead of sleeping every doomed socket.
                    if ra_s is not None and attempt < max_retries and (allow_long_retry_after or ra_s < 2.0):
                        retry_delay_override = ra_s
                        logger.warning("HTTP %s with Retry-After=%.2fs on %s", sc, ra_s, redact_url_for_log(url))
                        raise _requests().exceptions.HTTPError(f"HTTP {sc} rate limited", response=resp)
                    resp.raise_for_status()

                resp.raise_for_status()

                if sc == 206:
                    parsed_cr = _parse_content_range(resp_cr)
                    if isinstance(resp, _requests().Response) and parsed_cr is None:
                        if abort_attempt_event is not None:
                            abort_attempt_event.set()
                        raise Non206RangeResponseError("Server returned 206 without valid Content-Range")
                    cr_start = parsed_cr[0] if parsed_cr else None
                    cr_total = parsed_cr[2] if parsed_cr else None
                    if cr_start is not None and cr_start != req_start:
                        if abort_attempt_event is not None:
                            abort_attempt_event.set()
                        raise Non206RangeResponseError(
                            f"Server returned mismatched Content-Range start ({cr_start} != {req_start})"
                        )
                    if had_saved_data:
                        reason = _validate_resume_validators(
                            old_etag=expected_etag,
                            old_lm=expected_last_modified,
                            old_total=expected_total,
                            old_enc=expected_encoding,
                            new_etag=resp_etag,
                            new_lm=resp_lm,
                            new_total=cr_total,
                            new_enc=resp_enc,
                        )
                        if reason:
                            if abort_attempt_event is not None:
                                abort_attempt_event.set()
                            raise FileChangedOnServerError(reason)

                if meta_sink is not None:
                    resp_u = getattr(resp, "url", None)
                    if isinstance(resp_u, str) and resp_u:
                        meta_sink["final_url"] = resp_u
                    if resp_etag and not meta_sink.get("etag"):
                        meta_sink["etag"] = resp_etag
                    if resp_lm and not meta_sink.get("last_modified"):
                        meta_sink["last_modified"] = resp_lm

                if direct_write:
                    open_mode = "r+b"
                elif cur_written > 0 and os.path.exists(fs_pf):
                    open_mode = "ab"
                else:
                    open_mode = "wb"

                part_parent = os.path.dirname(os.path.abspath(part_file))
                os.makedirs(_fs_path(part_parent), exist_ok=True)
                hook = getattr(self, "_pre_open_hook", None)
                if callable(hook):
                    hook(part_file)
                if expected_dir_path:
                    verify_directory_not_reparse(expected_dir_path)
                verify_directory_not_reparse(part_parent)

                verify_failed_new = False
                try:
                    with open(fs_pf, open_mode) as f:
                        if trusted_dest_real:
                            try:
                                verify_open_file_handle(
                                    f,
                                    trusted_dest_real,
                                    expected_dir_path=expected_dir_path,
                                    allow_subdir=True,
                                )
                            except UnsafePathError:
                                if open_mode == "wb":
                                    verify_failed_new = True
                                raise
                        try:
                            if direct_write:
                                f.seek(req_start)
                            for chunk in resp.iter_content(chunk_size=16384):
                                if not chunk:
                                    if stop_event and stop_event.is_set():
                                        return cur_written
                                    continue
                                remaining = part_len - cur_written
                                if remaining <= 0:
                                    break
                                if len(chunk) > remaining:
                                    chunk = chunk[:remaining]
                                if speed_limiter is not None:
                                    if speed_limiter.is_active():
                                        if speed_limiter.throttle(len(chunk), stop_event):
                                            f.write(chunk)
                                            cur_written += len(chunk)
                                            if progress_callback:
                                                progress_callback(len(chunk))
                                            return cur_written
                                elif speed_limit_bps and speed_limit_bps > 0:
                                    delay = min(0.2, len(chunk) / float(speed_limit_bps))
                                    if self._sleep_interruptible(stop_event, delay):
                                        f.write(chunk)
                                        cur_written += len(chunk)
                                        if progress_callback:
                                            progress_callback(len(chunk))
                                        return cur_written
                                f.write(chunk)
                                cur_written += len(chunk)
                                if progress_callback:
                                    progress_callback(len(chunk))
                                limit_active = (
                                    speed_limiter.is_active()
                                    if speed_limiter is not None
                                    else bool(speed_limit_bps and speed_limit_bps > 0)
                                )
                                if cur_written >= part_len or (stop_event and stop_event.is_set()) or (abort_attempt_event and abort_attempt_event.is_set()):
                                    if (stop_event and stop_event.is_set()) and not (abort_attempt_event and abort_attempt_event.is_set()) and not limit_active and cur_written < part_len:
                                        drained = _drain_nonblocking_response_bytes(resp, part_len - cur_written)
                                        if drained:
                                            f.write(drained)
                                            cur_written += len(drained)
                                            if progress_callback:
                                                progress_callback(len(drained))
                                    if (stop_event and stop_event.is_set()) or (abort_attempt_event and abort_attempt_event.is_set()):
                                        _abort_stream_response(resp)
                                    break
                        finally:
                            try:
                                f.flush()
                                os.fsync(f.fileno())
                            except Exception:
                                pass
                finally:
                    if verify_failed_new:
                        try:
                            if os.path.isfile(fs_pf) and os.path.getsize(fs_pf) == 0:
                                os.remove(fs_pf)
                        except OSError:
                            pass

                if (stop_event and stop_event.is_set()) or (abort_attempt_event and abort_attempt_event.is_set()):
                    return cur_written
                if part_len > 0 and cur_written < part_len:
                    raise _requests().exceptions.ChunkedEncodingError(
                        f"Incomplete part transfer ({cur_written}/{part_len} bytes)"
                    )
                return cur_written

            except (
                Non206RangeResponseError,
                FileChangedOnServerError,
                ResumeNotSupportedError,
                SignedUrlExpiredError,
                PartFileInvalidError,
                InsufficientDiskSpaceError,
                UnsafePathError,
            ):
                raise
            except _requests().exceptions.HTTPError as exc:
                status_c = getattr(getattr(exc, "response", None), "status_code", 0) or 0
                if status_c in (401, 403, 404, 410):
                    raise
                if status_c in (429, 503) and retry_delay_override is None:
                    raise
                last_err = exc
            except OSError as exc:
                if _is_disk_full_oserror(exc):
                    raise InsufficientDiskSpaceError(str(exc)) from exc
                last_err = exc
            except Exception as exc:
                if _is_disk_full_oserror(exc):
                    raise InsufficientDiskSpaceError(str(exc)) from exc
                last_err = exc
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

            if stop_event and stop_event.is_set():
                return cur_written
            if attempt < max_retries:
                wait_s = retry_delay_override if retry_delay_override is not None else min(5.0, float(backoff_factor) * (2 ** attempt))
                if self._sleep_interruptible(stop_event, wait_s):
                    return cur_written

        if last_err is not None:
            raise last_err
        return cur_written

    def download(
        self,
        url: str,
        output_path: str,
        num_parts: int = 4,
        progress_callback: Optional[Callable[[int], None]] = None,
        stop_event: Optional[threading.Event] = None,
        headers: Optional[dict] = None,
        known_size: Optional[int] = None,
        part_progress_callback: Optional[Callable[[list[dict]], None]] = None,
        speed_limit_bps: int = 0,
        *,
        task_id: Optional[str] = None,
        resume_state: Optional[dict] = None,
        metadata_callback: Optional[Callable[[dict], None]] = None,
        notice_callback: Optional[Callable[[str], None]] = None,
        phase_callback: Optional[Callable[[str], None]] = None,
        timeout: tuple[float, float] = (8.0, 15.0),
        max_retries: int = 3,
        backoff_factor: float = 0.3,
        temp_dir: Optional[str] = None,
        speed_limit_provider: Optional[Callable[[], int]] = None,
    ) -> DownloadResult:
        live_limiter = _LiveSpeedLimiter(
            speed_limit_provider if speed_limit_provider is not None else (lambda _bps=int(speed_limit_bps or 0): _bps)
        )
        abs_out = os.path.abspath(output_path)
        dest_dir = os.path.dirname(abs_out)
        parts_dir = (resume_state or {}).get("parts_dir") or self.part_dir_for_task(
            abs_out,
            task_id,
            temp_dir=temp_dir,
        )
        parts_parent = os.path.dirname(os.path.abspath(parts_dir))

        if stop_event and stop_event.is_set():
            prev_dl = int((resume_state or {}).get("bytes_downloaded", 0) or 0)
            return DownloadResult(
                success=False,
                bytes_downloaded=prev_dl,
                num_parts=num_parts,
                output_path=abs_out,
                error="Download stopped by user",
                parts_dir=parts_dir,
            )

        try:
            validate_download_url(url)
        except InvalidDownloadUrlError as url_exc:
            err_msg = log_download_error(
                logger,
                "Invalid download URL",
                url_exc,
                url=url,
                task_id=task_id,
                code=ERR_INVALID_URL,
            )
            return DownloadResult(
                success=False,
                bytes_downloaded=int((resume_state or {}).get("bytes_downloaded", 0) or 0),
                num_parts=num_parts,
                output_path=abs_out,
                error=err_msg,
                resume_supported=False,
                parts_dir=parts_dir,
            )

        writer_keys = (
            os.path.normcase(abs_out),
            os.path.normcase(os.path.abspath(parts_dir)),
        )
        with _ACTIVE_TARGET_WRITERS_LOCK:
            if any(wk in _ACTIVE_TARGET_WRITERS for wk in writer_keys):
                prev_dl = int((resume_state or {}).get("bytes_downloaded", 0) or 0)
                busy_msg = "Still stopping, try again"
                logger.warning("Blocked concurrent writer for %s (%s): previous worker still active", abs_out, parts_dir)
                if notice_callback:
                    try:
                        notice_callback(busy_msg)
                    except Exception:
                        pass
                return DownloadResult(
                    success=False,
                    bytes_downloaded=prev_dl,
                    num_parts=num_parts,
                    output_path=abs_out,
                    error="Concurrent writer blocked: previous worker still active",
                    parts_dir=parts_dir,
                    notice=busy_msg,
                )
            _ACTIVE_TARGET_WRITERS.update(writer_keys)

        active_session = self._create_session()
        active_url = url
        saved_resume = dict(resume_state or {})
        saved_ranges = saved_resume.get("part_ranges")
        has_saved_ranges = bool(isinstance(saved_ranges, list) and len(saved_ranges) > 0 and saved_resume.get("parts_dir"))
        was_non_resumable = saved_resume.get("resume_supported") is False

        etag_val: Optional[str] = saved_resume.get("etag")
        lm_val: Optional[str] = saved_resume.get("last_modified")
        enc_val: Optional[str] = saved_resume.get("content_encoding")
        te_val: Optional[str] = saved_resume.get("transfer_encoding")
        final_url_val: str = saved_resume.get("final_url") or url
        expected_prior_bytes = int(saved_resume.get("bytes_downloaded", 0) or 0)
        saved_ar: Optional[bool] = saved_resume.get("resume_supported") if isinstance(saved_resume.get("resume_supported"), bool) else None
        saved_probed_at: Optional[float] = (
            float(saved_resume["probed_at"])
            if isinstance(saved_resume.get("probed_at"), (int, float))
            else None
        )
        is_probe_fresh = bool(saved_probed_at is not None and (time.time() - saved_probed_at) <= self.PROBE_FRESH_TTL_S)
        notice_msg: Optional[str] = None
        is_resuming_parts = False
        probe_had_4xx = False
        probe_reason: Optional[str] = saved_resume.get("probe_reason")
        probed_at_val: Optional[float] = saved_probed_at
        cdn_etag_varied = False

        def emit_notice(msg: str):
            nonlocal notice_msg
            notice_msg = msg
            if notice_callback:
                try:
                    notice_callback(msg)
                except Exception:
                    pass

        def emit_meta(payload: dict):
            if metadata_callback:
                try:
                    metadata_callback(payload)
                except Exception:
                    pass

        def emit_phase(phase: str):
            if phase_callback:
                try:
                    phase_callback(phase)
                except Exception:
                    pass

        try:
            if not os.path.lexists(_fs_path(dest_dir)):
                os.makedirs(_fs_path(dest_dir), exist_ok=True)
            trusted_dest_real = verify_directory_not_reparse(dest_dir)
            resolve_safe_output_path(dest_dir, os.path.basename(abs_out))
            if os.path.normcase(parts_parent) != os.path.normcase(dest_dir):
                from jpd_core.security import validate_temp_dir

                ok_td, code_td, detail_td = validate_temp_dir(
                    parts_parent,
                    required_bytes=0,
                    min_free_bytes=0,
                    create_if_missing=True,
                )
                if not ok_td:
                    if code_td == "reparse_point":
                        raise UnsafePathError(detail_td)
                    raise OSError(f"Invalid temporary directory ({code_td}): {detail_td}")
                trusted_parts_root_real = verify_directory_not_reparse(parts_parent)
            else:
                trusted_parts_root_real = trusted_dest_real
            if os.path.lexists(_fs_path(parts_dir)):
                verify_directory_not_reparse(parts_dir)
            emit_phase("downloading")

            stream_part_path = os.path.join(parts_dir, "stream.part")
            has_saved_stream = bool(
                (not has_saved_ranges)
                and (not was_non_resumable)
                and os.path.isfile(_fs_path(stream_part_path))
                and os.path.getsize(_fs_path(stream_part_path)) > 0
            )

            if was_non_resumable:
                disk_prior = 0
                if os.path.isdir(_fs_path(parts_dir)):
                    for _fn in os.listdir(_fs_path(parts_dir)):
                        _fp = os.path.join(parts_dir, _fn)
                        if os.path.isfile(_fs_path(_fp)):
                            disk_prior += os.path.getsize(_fs_path(_fp))
                had_prior_parts = bool(expected_prior_bytes > 0 or saved_resume.get("parts_dir") or disk_prior > 0)
                _safe_remove_dir(parts_dir)
                saved_ranges = None
                has_saved_ranges = False
                if had_prior_parts:
                    prev_notice = (saved_resume.get("resume_notice") or "").strip()
                    prev_probe_reason = (saved_resume.get("probe_reason") or "").strip()
                    if prev_notice and "restarting" in prev_notice.lower():
                        reason = prev_notice
                    elif prev_probe_reason:
                        reason = f"Server does not support resume, restarting: {prev_probe_reason}"
                    else:
                        reason = "Server does not support resume, restarting: server has no Accept-Ranges"
                    logger.warning("Restarting %s from 0%%: %s", abs_out, reason)
                    emit_notice(reason)
                    if progress_callback:
                        progress_callback(-1)
            elif has_saved_ranges:
                expected_range_sum = sum(max(0, int(pr.get("downloaded", 0) or 0)) for pr in saved_ranges)
                disk_sum = 0
                for idx_p, pr in enumerate(saved_ranges):
                    pf = pr.get("part_file") or os.path.join(parts_dir, f"part_{idx_p}.tmp")
                    if os.path.isfile(_fs_path(pf)):
                        disk_sum += os.path.getsize(_fs_path(pf))
                if (expected_prior_bytes > 0 or expected_range_sum > 0) and (not os.path.isdir(_fs_path(parts_dir)) or disk_sum <= 0):
                    _safe_remove_dir(parts_dir)
                    saved_ranges = None
                    has_saved_ranges = False
                    reason = "Resume failed, restarting: part file missing or invalid"
                    logger.warning("Restarting %s from 0%%: %s", abs_out, reason)
                    emit_notice(reason)
                    if progress_callback:
                        progress_callback(-1)
            elif expected_prior_bytes > 0 and not has_saved_stream:
                _safe_remove_dir(parts_dir)
                reason = "Resume failed, restarting: part file missing or invalid"
                logger.warning("Restarting %s from 0%%: %s", abs_out, reason)
                emit_notice(reason)
                if progress_callback:
                    progress_callback(-1)

            if has_saved_ranges:
                total_size = int(saved_resume.get("total_bytes") or known_size or 0)
                probe_target = final_url_val or url
                reuse_cached_range_ok = bool(saved_ar is True and is_probe_fresh)
                head_chk = self.probe_info(
                    probe_target,
                    headers=headers,
                    timeout=timeout,
                    session=active_session,
                    allow_get_fallback=True,
                    allow_range_probe=not reuse_cached_range_ok,
                    max_retries=max_retries,
                    backoff_factor=backoff_factor,
                    stop_event=stop_event,
                )
                if stop_event and stop_event.is_set():
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=expected_prior_bytes,
                        num_parts=len(saved_ranges),
                        output_path=abs_out,
                        error="Download stopped by user",
                        final_url=final_url_val,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=True,
                        parts_dir=parts_dir,
                        part_ranges=saved_ranges,
                        content_encoding=enc_val,
                        probed_at=probed_at_val,
                    )

                # Expired signed URL fallback: re-resolve original URL before discarding parts
                if (not head_chk.get("ok")) and int(head_chk.get("status_code", 0) or 0) in (401, 403, 410) and probe_target != url:
                    logger.info(
                        "Cached final_url %s returned HTTP %s; re-resolving initial URL %s",
                        redact_url_for_log(probe_target),
                        head_chk.get("status_code"),
                        redact_url_for_log(url),
                    )
                    head_chk = self.probe_info(
                        url,
                        headers=headers,
                        timeout=timeout,
                        session=active_session,
                        allow_get_fallback=True,
                        allow_range_probe=True,
                        max_retries=max_retries,
                        backoff_factor=backoff_factor,
                        stop_event=stop_event,
                    )
                    if not head_chk.get("ok") and int(head_chk.get("status_code", 0) or 0) in (401, 403, 410):
                        reason = "Resume failed, restarting: signed URL expired (403/410)"
                        logger.warning("Resume stopped on %s: %s", abs_out, reason)
                        emit_notice(reason)
                        return DownloadResult(
                            success=False,
                            bytes_downloaded=expected_prior_bytes,
                            num_parts=len(saved_ranges),
                            output_path=abs_out,
                            error=reason,
                            final_url=final_url_val,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=True,
                            parts_dir=parts_dir,
                            part_ranges=saved_ranges,
                            notice=notice_msg,
                            content_encoding=enc_val,
                            probed_at=probed_at_val,
                        )

                if head_chk.get("ok"):
                    new_etag = head_chk.get("etag")
                    new_lm = head_chk.get("last_modified")
                    new_cl = int(head_chk.get("content_length") or 0)
                    new_enc = head_chk.get("content_encoding") or ""
                    if head_chk.get("accept_ranges") is None and reuse_cached_range_ok and not _is_compressed_encoding(new_enc):
                        new_ar = True
                    else:
                        new_ar = bool(head_chk.get("accept_ranges"))
                        if head_chk.get("probed_at"):
                            probed_at_val = head_chk.get("probed_at")
                    probe_reason = head_chk.get("probe_reason")

                    if not new_ar:
                        _safe_remove_dir(parts_dir)
                        saved_ranges = None
                        has_saved_ranges = False
                        reason = (
                            f"Server does not support resume, restarting: {probe_reason}"
                            if probe_reason
                            else "Server does not support resume, restarting: server has no Accept-Ranges"
                        )
                        logger.warning("Restarting %s from 0%%: %s", abs_out, reason)
                        emit_notice(reason)
                        if progress_callback:
                            progress_callback(-1)
                        total_size = new_cl
                        range_supported = False
                        etag_val = new_etag
                        lm_val = new_lm
                        enc_val = new_enc
                        final_url_val = head_chk.get("final_url") or url
                    else:
                        mismatch_reason = _validate_resume_validators(
                            old_etag=etag_val,
                            old_lm=lm_val,
                            old_total=total_size,
                            old_enc=enc_val,
                            new_etag=new_etag,
                            new_lm=new_lm,
                            new_total=new_cl,
                            new_enc=new_enc,
                        )
                        if mismatch_reason:
                            _safe_remove_dir(parts_dir)
                            saved_ranges = None
                            has_saved_ranges = False
                            logger.warning("Restarting %s from 0%%: %s", abs_out, mismatch_reason)
                            emit_notice(mismatch_reason)
                            if progress_callback:
                                progress_callback(-1)
                            total_size = new_cl
                            range_supported = new_ar
                            etag_val = new_etag
                            lm_val = new_lm
                            enc_val = new_enc
                            final_url_val = head_chk.get("final_url") or url
                        else:
                            # Tolerate CDN edge-node ETag variance when size & Last-Modified match
                            if etag_val and new_etag and _strong_etag(etag_val) and _strong_etag(new_etag) and etag_val != new_etag:
                                cdn_etag_varied = True
                                etag_val = None
                            else:
                                etag_val = new_etag or etag_val
                            lm_val = new_lm or lm_val
                            enc_val = new_enc or enc_val
                            if total_size <= 0 and new_cl > 0:
                                total_size = new_cl
                            final_url_val = head_chk.get("final_url") or final_url_val
                            range_supported = True
                            is_resuming_parts = True
                else:
                    # Probe transient error or 405/501: rely on Range + safe If-Range GET directly
                    range_supported = True
                    is_resuming_parts = True
            elif was_non_resumable and is_probe_fresh and not has_saved_stream:
                total_size = int(known_size or saved_resume.get("total_bytes") or 0)
                range_supported = False
            elif (
                saved_ar is True
                and is_probe_fresh
                and int(known_size or saved_resume.get("total_bytes") or 0) > 0
                and not has_saved_stream
            ):
                total_size = int(known_size or saved_resume.get("total_bytes") or 0)
                range_supported = True
            else:
                probe_overridden = getattr(self.probe, "__func__", None) is not DownloadEngine.probe
                if probe_overridden:
                    if known_size and known_size > 0 and not was_non_resumable and not has_saved_stream:
                        # Subclass/unit-mock overrode probe(); still verify lightweight Range when session is real
                        if isinstance(active_session, _requests().Session):
                            vinfo = self.verify_range_lightweight(
                                final_url_val or url,
                                headers=headers,
                                timeout=timeout,
                                session=active_session,
                            )
                            total_size = int(vinfo.get("content_length") or known_size)
                            range_supported = bool(vinfo.get("accept_ranges") is True)
                            etag_val = vinfo.get("etag") or etag_val
                            lm_val = vinfo.get("last_modified") or lm_val
                            enc_val = vinfo.get("content_encoding") or enc_val or ""
                            te_val = vinfo.get("transfer_encoding") or te_val or ""
                            final_url_val = vinfo.get("final_url") or final_url_val or url
                            probe_reason = vinfo.get("probe_reason") or probe_reason
                            probed_at_val = vinfo.get("probed_at") or probed_at_val
                        else:
                            total_size = int(known_size)
                            range_supported = True
                    else:
                        total_size, range_supported = self.probe(
                            url,
                            headers=headers,
                            timeout=timeout,
                            max_retries=max_retries,
                            backoff_factor=backoff_factor,
                            stop_event=stop_event,
                        )
                        final_url_val = url
                elif known_size and known_size > 0 and not was_non_resumable and not has_saved_stream:
                    # Never assume range_supported=True solely from known_size > 0:
                    # verify Range: bytes=0-0 returns 206 + valid Content-Range when accept_ranges is None or stale.
                    vinfo = self.verify_range_lightweight(
                        final_url_val or url,
                        headers=headers,
                        timeout=timeout,
                        session=active_session,
                    )
                    v_cl = int(vinfo.get("content_length", 0) or 0)
                    v_enc = vinfo.get("content_encoding") or ""
                    total_size = 0 if _is_compressed_encoding(v_enc) else (v_cl if v_cl > 0 else int(known_size))
                    range_supported = bool(vinfo.get("accept_ranges") is True)
                    etag_val = vinfo.get("etag") or etag_val
                    lm_val = vinfo.get("last_modified") or lm_val
                    enc_val = v_enc or enc_val or ""
                    te_val = vinfo.get("transfer_encoding") or te_val or ""
                    final_url_val = vinfo.get("final_url") or final_url_val or url
                    probe_reason = vinfo.get("probe_reason") or probe_reason
                    probed_at_val = vinfo.get("probed_at") or probed_at_val
                    probe_sc = int(vinfo.get("status_code", 0) or 0)
                    probe_had_4xx = not vinfo.get("ok", True)
                    probe_failed_err = vinfo.get("error") or (
                        f"HTTP {probe_sc} probing URL" if probe_sc else "Network error probing URL"
                    )
                else:
                    reuse_stream_range_ok = bool(has_saved_stream and saved_ar is True and is_probe_fresh)
                    pinfo = self.probe_info(
                        url,
                        headers=headers,
                        timeout=timeout,
                        session=active_session,
                        allow_range_probe=not reuse_stream_range_ok,
                        max_retries=max_retries,
                        backoff_factor=backoff_factor,
                        stop_event=stop_event,
                    )
                    total_size = int(pinfo.get("content_length", 0) or 0)
                    enc_val = pinfo.get("content_encoding") or ""
                    if pinfo.get("accept_ranges") is None and reuse_stream_range_ok and not _is_compressed_encoding(enc_val):
                        range_supported = True
                    else:
                        range_supported = bool(pinfo.get("accept_ranges") is True)
                    etag_val = pinfo.get("etag")
                    lm_val = pinfo.get("last_modified")
                    te_val = pinfo.get("transfer_encoding") or ""
                    final_url_val = pinfo.get("final_url") or url
                    probe_reason = pinfo.get("probe_reason")
                    probed_at_val = pinfo.get("probed_at") or probed_at_val
                    probe_sc = int(pinfo.get("status_code", 0) or 0)
                    probe_had_4xx = not pinfo.get("ok", True)
                    probe_failed_err = pinfo.get("error") or (
                        f"HTTP {probe_sc} probing URL" if probe_sc else "Network error probing URL"
                    )
                    if has_saved_stream:
                        if not pinfo.get("ok"):
                            err_probe = pinfo.get("error") or f"HTTP {probe_sc or 'error'} probing URL"
                            return DownloadResult(
                                success=False,
                                bytes_downloaded=expected_prior_bytes,
                                num_parts=1,
                                output_path=abs_out,
                                error=err_probe,
                                final_url=final_url_val,
                                etag=etag_val,
                                last_modified=lm_val,
                                resume_supported=True,
                                parts_dir=parts_dir,
                                notice=notice_msg,
                                content_encoding=enc_val,
                                transfer_encoding=te_val,
                                probe_reason=probe_reason,
                                probed_at=probed_at_val,
                            )
                        if not range_supported:
                            _safe_remove_file(stream_part_path)
                            reason = (
                                f"Server does not support resume, restarting: {probe_reason}"
                                if probe_reason
                                else "Server does not support resume, restarting: server has no Accept-Ranges"
                            )
                            logger.warning("Restarting %s from 0%%: %s", abs_out, reason)
                            emit_notice(reason)
                            if progress_callback:
                                progress_callback(-1)

            active_url = final_url_val or url

            if stop_event and stop_event.is_set():
                return DownloadResult(
                    success=False,
                    bytes_downloaded=int(saved_resume.get("bytes_downloaded", 0) or 0),
                    num_parts=num_parts,
                    output_path=abs_out,
                    error="Download stopped by user",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=range_supported if range_supported is False else None,
                    parts_dir=parts_dir,
                )

            if is_resuming_parts and saved_ranges:
                effective_parts = len(saved_ranges)
            elif total_size > 0:
                if total_size < 1000:
                    effective_parts = 1
                elif total_size < 5 * 1024 * 1024:
                    effective_parts = min(num_parts, 8)
                else:
                    effective_parts = num_parts
            else:
                effective_parts = num_parts

            # Disk space check before starting/resuming transfer
            if total_size > 0:
                saved_so_far = 0
                if is_resuming_parts and saved_ranges:
                    saved_so_far = sum(
                        self.reconcile_part_file(
                            pr.get("part_file") or os.path.join(parts_dir, f"part_{i}.tmp"),
                            int(pr.get("downloaded", 0) or 0),
                            max(0, int(pr.get("end_byte", pr.get("end", -1)) or -1) - int(pr.get("start_byte", pr.get("start", 0)) or 0) + 1),
                        )
                        for i, pr in enumerate(saved_ranges)
                    )
                needed_before_start = max(0, total_size - saved_so_far)
                try:
                    _check_disk_space(dest_dir, needed_before_start)
                    if os.path.normcase(parts_parent) != os.path.normcase(dest_dir):
                        _check_disk_space(parts_parent, needed_before_start)
                except InsufficientDiskSpaceError as exc:
                    err_d = log_download_error(logger, "Download disk full", exc, url=active_url, task_id=task_id, code=ERR_DISK_FULL)
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=saved_so_far,
                        num_parts=effective_parts,
                        output_path=abs_out,
                        error=err_d,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=range_supported,
                        parts_dir=parts_dir,
                        part_ranges=saved_ranges,
                        notice=notice_msg,
                    )

            def _do_single_stream(resume_supported_flag: bool = False) -> DownloadResult:
                nonlocal active_url, etag_val, lm_val, enc_val
                _in_output_dir = os.path.normcase(os.path.abspath(parts_parent)) == os.path.normcase(os.path.abspath(dest_dir))
                _ensure_parts_dir(parts_dir, hide_in_output=_in_output_dir)
                stream_part = os.path.join(parts_dir, "stream.part")
                fs_stream_part = _fs_path(stream_part)
                downloaded = 0
                try:
                    existing_stream_bytes = (
                        os.path.getsize(fs_stream_part)
                        if (resume_supported_flag and os.path.isfile(fs_stream_part))
                        else 0
                    )
                    resuming_stream = existing_stream_bytes > 0
                    if total_size > 0:
                        _check_disk_space(parts_parent, max(0, total_size - existing_stream_bytes))

                    def _open_stream_resp(target_url: str, offset: int) -> Any:
                        sh = {"Accept-Encoding": "identity"}
                        if offset > 0:
                            sh["Range"] = f"bytes={offset}-"
                            safe_ir = _choose_if_range(etag_val, lm_val)
                            if safe_ir:
                                sh["If-Range"] = safe_ir
                        if headers:
                            sh.update(headers)
                        retries_n = max(0, int(max_retries or 0))
                        bo_val = max(0.0, float(backoff_factor if backoff_factor is not None else 0.3))
                        for attempt in range(retries_n + 1):
                            if stop_event and stop_event.is_set():
                                raise DownloadAborted("Download stopped by user")
                            logger.info(
                                "HTTP GET %s [stream] Range=%s If-Range=%s",
                                redact_url_for_log(target_url),
                                sh.get("Range", "-"),
                                sh.get("If-Range", "(none)"),
                            )
                            try:
                                r = active_session.get(
                                    target_url,
                                    headers=sh,
                                    stream=True,
                                    allow_redirects=True,
                                    timeout=timeout,
                                )
                            except _requests().RequestException as exc:
                                if attempt < retries_n:
                                    wait_s = min(5.0, bo_val * (2 ** attempt))
                                    if stop_event is not None:
                                        if stop_event.wait(wait_s):
                                            raise DownloadAborted("Download stopped by user") from exc
                                    else:
                                        time.sleep(wait_s)
                                    continue
                                raise
                            r_sc = int(getattr(r, "status_code", 0) or 0)
                            if r_sc in (429, 500, 502, 503, 504) and attempt < retries_n:
                                ra_s = (
                                    _parse_retry_after(_hdr(r.headers, "Retry-After"), max_wait_s=11.0)
                                    if r_sc in (429, 503)
                                    else None
                                )
                                try:
                                    r.close()
                                except Exception:
                                    pass
                                wait_s = ra_s if ra_s is not None else min(5.0, bo_val * (2 ** attempt))
                                if stop_event is not None:
                                    if stop_event.wait(wait_s):
                                        raise DownloadAborted("Download stopped by user")
                                else:
                                    time.sleep(wait_s)
                                continue
                            return r
                        raise _requests().RequestException("Single-stream request failed")

                    resp = _open_stream_resp(active_url, existing_stream_bytes if resuming_stream else 0)
                    sc = int(getattr(resp, "status_code", 0) or 0)
                    if sc in (401, 403, 410) and resuming_stream and active_url != url:
                        try:
                            resp.close()
                        except Exception:
                            pass
                        resp = _open_stream_resp(url, existing_stream_bytes)
                        sc = int(getattr(resp, "status_code", 0) or 0)

                    try:
                        if sc in (401, 403, 410) and resuming_stream:
                            reason = f"Resume failed, restarting: signed URL expired (403/410)"
                            emit_notice(reason)
                            raise SignedUrlExpiredError(reason)

                        if sc == 416 and resuming_stream:
                            resp.close()
                            _safe_remove_file(stream_part)
                            existing_stream_bytes = 0
                            resuming_stream = False
                            emit_notice("Resume failed, restarting: part file missing or invalid")
                            if progress_callback:
                                progress_callback(-1)
                            resp = _open_stream_resp(url, 0)
                            sc = int(getattr(resp, "status_code", 0) or 0)

                        resp.raise_for_status()
                        active_url = getattr(resp, "url", None) or active_url
                        resp_etag = _hdr(resp.headers, "ETag") or None
                        resp_lm = _hdr(resp.headers, "Last-Modified") or None
                        resp_enc = _hdr(resp.headers, "Content-Encoding").lower()
                        resp_te = _hdr(resp.headers, "Transfer-Encoding").lower()
                        resp_cr = _hdr(resp.headers, "Content-Range")
                        cl_hdr = _hdr(resp.headers, "Content-Length")
                        cl_num = int(cl_hdr) if cl_hdr.isdigit() else 0
                        ar_hdr = _hdr(resp.headers, "Accept-Ranges").lower() == "bytes"
                        compressed = _is_compressed_encoding(resp_enc)

                        logger.info(
                            "HTTP %s %s [stream] Content-Range=%s Content-Length=%s ETag=%s Last-Modified=%s Content-Encoding=%s Transfer-Encoding=%s",
                            sc,
                            redact_url_for_log(active_url),
                            resp_cr or "-",
                            cl_hdr or "-",
                            resp_etag or "-",
                            resp_lm or "-",
                            resp_enc or "-",
                            resp_te or "-",
                        )

                        appending_mode = False
                        if resuming_stream:
                            if sc == 206:
                                parsed_cr = _parse_content_range(resp_cr)
                                cr_start = parsed_cr[0] if parsed_cr else None
                                cr_tot = parsed_cr[2] if parsed_cr else None
                                reason = _validate_resume_validators(
                                    old_etag=etag_val,
                                    old_lm=lm_val,
                                    old_total=total_size,
                                    old_enc=enc_val,
                                    new_etag=resp_etag,
                                    new_lm=resp_lm,
                                    new_total=cr_tot,
                                    new_enc=resp_enc,
                                )
                                if cr_start is not None and cr_start != existing_stream_bytes:
                                    reason = "Resume failed, restarting: part file missing or invalid"
                                if reason:
                                    resp.close()
                                    _safe_remove_file(stream_part)
                                    emit_notice(reason)
                                    if progress_callback:
                                        progress_callback(-1)
                                    resp = _open_stream_resp(url, 0)
                                    resp.raise_for_status()
                                    sc = int(getattr(resp, "status_code", 0) or 0)
                                    active_url = getattr(resp, "url", None) or url
                                    resp_etag = _hdr(resp.headers, "ETag") or None
                                    resp_lm = _hdr(resp.headers, "Last-Modified") or None
                                    resp_enc = _hdr(resp.headers, "Content-Encoding").lower()
                                    cl_hdr = _hdr(resp.headers, "Content-Length")
                                    cl_num = int(cl_hdr) if cl_hdr.isdigit() else 0
                                    compressed = _is_compressed_encoding(resp_enc)
                                else:
                                    appending_mode = True
                                    downloaded = existing_stream_bytes
                                    if cr_tot and cr_tot > 0:
                                        stream_total = cr_tot
                                        pct_s = _format_resume_pct(downloaded, stream_total)
                                        emit_notice(f"Resumed from {pct_s}%")
                                    else:
                                        stream_total = 0
                                        emit_notice("Resumed from partial stream")
                                    if progress_callback:
                                        progress_callback(-1)
                                        progress_callback(downloaded)
                            elif sc == 200:
                                reason = _validate_resume_validators(
                                    old_etag=etag_val,
                                    old_lm=lm_val,
                                    old_total=total_size,
                                    old_enc=enc_val,
                                    new_etag=resp_etag,
                                    new_lm=resp_lm,
                                    new_total=cl_num if not compressed else None,
                                    new_enc=resp_enc,
                                ) or "Server does not support resume, restarting: server returned 200 instead of 206"
                                logger.warning("Restarting %s from 0%%: %s", abs_out, reason)
                                emit_notice(reason)
                                if progress_callback:
                                    progress_callback(-1)

                        if not appending_mode:
                            parsed_fresh_cr = _parse_content_range(resp_cr)
                            if sc == 206 and parsed_fresh_cr and parsed_fresh_cr[2]:
                                stream_total = int(parsed_fresh_cr[2])
                            elif compressed:
                                # Decompressed iter_content() bytes do not match compressed wire Content-Length
                                stream_total = 0
                            else:
                                stream_total = cl_num if cl_num > 0 else total_size

                        etag_val = resp_etag or etag_val
                        lm_val = resp_lm or lm_val
                        enc_val = resp_enc or enc_val
                        res_flag = False if compressed else bool(resume_supported_flag or ar_hdr or appending_mode)
                        if stream_total > 0:
                            rem_bytes = max(0, stream_total - downloaded)
                            _check_disk_space(dest_dir, rem_bytes)
                            if os.path.normcase(parts_parent) != os.path.normcase(dest_dir):
                                _check_disk_space(parts_parent, rem_bytes)

                        emit_meta({
                            "final_url": active_url,
                            "etag": etag_val,
                            "last_modified": lm_val,
                            "content_encoding": enc_val,
                            "total_bytes": stream_total,
                            "resume_supported": res_flag,
                            "num_parts": 1,
                            "parts_dir": parts_dir,
                            "part_ranges": None,
                            "probed_at": probed_at_val,
                        })

                        open_mode = "r+b" if appending_mode else "wb"
                        hook = getattr(self, "_pre_open_hook", None)
                        if callable(hook):
                            hook(stream_part)
                        verify_directory_not_reparse(parts_parent)
                        verify_directory_not_reparse(os.path.dirname(os.path.abspath(stream_part)))
                        stream_verify_failed_new = False
                        try:
                            with open(fs_stream_part, open_mode) as f:
                                try:
                                    verify_open_file_handle(
                                        f,
                                        trusted_parts_root_real,
                                        expected_dir_path=parts_parent,
                                        allow_subdir=True,
                                    )
                                except UnsafePathError:
                                    if open_mode == "wb":
                                        stream_verify_failed_new = True
                                    raise
                                if appending_mode:
                                    f.seek(downloaded)
                                    f.truncate(downloaded)
                                try:
                                    for chunk in resp.iter_content(chunk_size=16384):
                                        if chunk:
                                            if live_limiter.is_active():
                                                if live_limiter.throttle(len(chunk), stop_event):
                                                    f.write(chunk)
                                                    downloaded += len(chunk)
                                                    if progress_callback:
                                                        progress_callback(len(chunk))
                                                    break
                                            f.write(chunk)
                                            downloaded += len(chunk)
                                            if progress_callback:
                                                progress_callback(len(chunk))
                                            if part_progress_callback:
                                                part_progress_callback([{
                                                    "id": 1,
                                                    "start_byte": 0,
                                                    "end_byte": stream_total - 1 if stream_total > 0 else downloaded,
                                                    "downloaded": downloaded,
                                                    "status": "Menerima data...",
                                                }])
                                        if stop_event and stop_event.is_set():
                                            _abort_stream_response(resp)
                                            break
                                finally:
                                    try:
                                        f.flush()
                                        os.fsync(f.fileno())
                                    except Exception:
                                        pass
                        finally:
                            if stream_verify_failed_new:
                                try:
                                    if os.path.isfile(fs_stream_part) and os.path.getsize(fs_stream_part) == 0:
                                        os.remove(fs_stream_part)
                                except OSError:
                                    pass

                        if stop_event and stop_event.is_set():
                            emit_meta({
                                "bytes_downloaded": downloaded,
                                "resume_supported": res_flag,
                                "parts_dir": parts_dir,
                                "probe_reason": probe_reason,
                                "probed_at": probed_at_val,
                            })
                            return DownloadResult(
                                success=False,
                                bytes_downloaded=downloaded,
                                num_parts=1,
                                output_path=abs_out,
                                error="Download stopped by user",
                                final_url=active_url,
                                etag=etag_val,
                                last_modified=lm_val,
                                resume_supported=res_flag,
                                parts_dir=parts_dir,
                                notice=notice_msg,
                                content_encoding=enc_val,
                                probe_reason=probe_reason,
                                probed_at=probed_at_val,
                            )

                        if (not compressed) and stream_total > 0 and downloaded != stream_total:
                            raise _requests().exceptions.ChunkedEncodingError(
                                f"Incomplete stream ({downloaded}/{stream_total} bytes)"
                            )

                        emit_phase("merging")
                        _check_disk_space(dest_dir, downloaded)
                        verify_directory_not_reparse(dest_dir)
                        _in_merge_replace = False
                        try:
                            _in_merge_replace = True
                            os.replace(fs_stream_part, _fs_path(abs_out))
                            _in_merge_replace = False
                        except OSError as move_exc:
                            if move_exc.errno != errno.EXDEV and getattr(move_exc, "winerror", None) != 17:
                                raise
                            _in_merge_replace = False
                            tid_tag = re.sub(r"[^A-Za-z0-9_-]", "_", str(task_id or "direct"))
                            move_tmp = os.path.join(dest_dir, f".{os.path.basename(abs_out)}.{tid_tag}.moving.tmp")
                            fs_move = _fs_path(move_tmp)
                            try:
                                verify_directory_not_reparse(dest_dir)
                                with open(fs_move, "wb") as dst_f:
                                    verify_open_file_handle(
                                        dst_f,
                                        trusted_dest_real,
                                        expected_dir_path=dest_dir,
                                        allow_subdir=False,
                                    )
                                    with open(fs_stream_part, "rb") as src_f:
                                        while True:
                                            buf = src_f.read(self.MERGE_BUFFER_SIZE)
                                            if not buf:
                                                break
                                            dst_f.write(buf)
                                    dst_f.flush()
                                    try:
                                        os.fsync(dst_f.fileno())
                                    except Exception:
                                        pass
                                if os.path.getsize(fs_move) != downloaded:
                                    raise OSError(
                                        f"Moved output size mismatch ({os.path.getsize(fs_move)} != {downloaded})"
                                    )
                                verify_directory_not_reparse(dest_dir)
                                _in_merge_replace = True
                                os.replace(fs_move, _fs_path(abs_out))
                                _in_merge_replace = False
                            except Exception:
                                _safe_remove_file(move_tmp)
                                raise
                        verify_existing_file_in_dir(abs_out, trusted_dest_real, expected_dir_path=dest_dir)
                        final_sz = os.path.getsize(_fs_path(abs_out))
                        if final_sz != downloaded:
                            raise OSError(f"Final output size verification failed ({final_sz} != {downloaded})")
                        apply_mark_of_the_web(
                            abs_out,
                            host_url=active_url or url,
                            referrer_url=str((headers or {}).get("Referer") or ""),
                        )
                        # Cleanup parts ONLY AFTER final output size verified
                        _safe_remove_dir(parts_dir)
                        emit_phase("completed")
                        if part_progress_callback:
                            part_progress_callback([{
                                "id": 1,
                                "start_byte": 0,
                                "end_byte": stream_total - 1 if stream_total > 0 else downloaded,
                                "downloaded": downloaded,
                                "status": "Selesai",
                            }])
                        return DownloadResult(
                            success=True,
                            bytes_downloaded=downloaded,
                            num_parts=1,
                            output_path=abs_out,
                            final_url=active_url,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=res_flag,
                            notice=notice_msg,
                            content_encoding=enc_val,
                        )
                    finally:
                        try:
                            resp.close()
                        except Exception:
                            pass
                except UnsafePathError as ex:
                    err_u = log_download_error(logger, "Single-stream unsafe path", ex, url=active_url, task_id=task_id, code=ERR_UNSAFE_PATH)
                    if "toctou escape blocked" in str(ex).lower():
                        err_u = "TOCTOU escape blocked: destination path is outside the allowed folder."
                    emit_meta({"bytes_downloaded": downloaded, "resume_supported": False, "parts_dir": parts_dir})
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=downloaded,
                        num_parts=1,
                        output_path=abs_out,
                        error=err_u,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=False,
                        parts_dir=parts_dir,
                        notice=notice_msg,
                        content_encoding=enc_val,
                    )
                except InsufficientDiskSpaceError as ex:
                    err_d = log_download_error(logger, "Single-stream disk full", ex, url=active_url, task_id=task_id, code=ERR_DISK_FULL)
                    emit_meta({"bytes_downloaded": downloaded, "resume_supported": False, "parts_dir": parts_dir})
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=downloaded,
                        num_parts=1,
                        output_path=abs_out,
                        error=err_d,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=False,
                        parts_dir=parts_dir,
                        notice=notice_msg,
                        content_encoding=enc_val,
                    )
                except OSError as ex:
                    if _is_disk_full_oserror(ex):
                        err_d = log_download_error(logger, "Single-stream disk full", ex, url=active_url, task_id=task_id, code=ERR_DISK_FULL)
                        emit_meta({"bytes_downloaded": downloaded, "resume_supported": False, "parts_dir": parts_dir})
                        return DownloadResult(
                            success=False,
                            bytes_downloaded=downloaded,
                            num_parts=1,
                            output_path=abs_out,
                            error=err_d,
                            final_url=active_url,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=False,
                            parts_dir=parts_dir,
                            notice=notice_msg,
                            content_encoding=enc_val,
                        )
                    resume_supported_out = True if resume_supported_flag else (False if range_supported is False else None)
                    diag = _classify_network_error(
                        ex,
                        resumable=bool(resume_supported_out),
                        has_saved_bytes=(downloaded > 0),
                    )
                    ctx_hint = "merge_replace" if locals().get("_in_merge_replace") else "file_transfer"
                    err_out = diag or log_download_error(
                        logger,
                        "Single-stream OS error",
                        ex,
                        url=active_url,
                        task_id=task_id,
                        context=ctx_hint,
                    )
                    if diag:
                        log_download_error(logger, "Single-stream network drop", ex, url=active_url, task_id=task_id)
                        emit_notice(diag)
                    emit_meta({"bytes_downloaded": downloaded, "resume_supported": resume_supported_out, "parts_dir": parts_dir})
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=downloaded,
                        num_parts=1,
                        output_path=abs_out,
                        error=err_out,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=resume_supported_out,
                        parts_dir=parts_dir,
                        notice=notice_msg,
                        content_encoding=enc_val,
                        probe_reason=probe_reason,
                    )
                except Exception as ex:
                    resume_supported_out = True if resume_supported_flag else (False if range_supported is False else None)
                    diag = _classify_network_error(
                        ex,
                        resumable=bool(resume_supported_out),
                        has_saved_bytes=(downloaded > 0),
                    )
                    if diag:
                        log_download_error(logger, "Single-stream network error", ex, url=active_url, task_id=task_id)
                        err_out = diag
                        emit_notice(diag)
                    elif isinstance(ex, SignedUrlExpiredError):
                        log_download_error(logger, "Single-stream signed URL expired", ex, url=active_url, task_id=task_id)
                        err_out = str(ex)
                    else:
                        err_out = log_download_error(logger, "Single-stream download failed", ex, url=active_url, task_id=task_id)
                    emit_meta({"bytes_downloaded": downloaded, "resume_supported": resume_supported_out, "parts_dir": parts_dir})
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=downloaded,
                        num_parts=1,
                        output_path=abs_out,
                        error=err_out,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=resume_supported_out,
                        parts_dir=parts_dir,
                        notice=notice_msg,
                        content_encoding=enc_val,
                        probe_reason=probe_reason,
                    )

            if (not range_supported) or total_size <= 0 or (has_saved_stream and not is_resuming_parts):
                if probe_had_4xx:
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=0,
                        num_parts=1,
                        output_path=abs_out,
                        error=probe_failed_err if "probe_failed_err" in locals() else "HTTP error probing URL",
                        final_url=active_url,
                        resume_supported=None,
                        probe_reason=probe_reason,
                        probed_at=probed_at_val,
                    )
                if not range_supported and not notice_msg:
                    if probe_reason == "server returned 200 instead of 206":
                        single_reason = "Server ignores Range, switching to single connection"
                    elif probe_reason == "content-encoding not resumable" or _is_compressed_encoding(enc_val):
                        single_reason = "Single connection mode: content-encoding not resumable"
                    elif (te_val or "").lower() == "chunked" or "chunked" in (probe_reason or "").lower():
                        single_reason = "Single connection mode: chunked transfer without Range"
                    elif probe_reason:
                        single_reason = f"Single connection mode: {probe_reason}"
                    else:
                        single_reason = "Single connection mode: server has no Accept-Ranges"
                    logger.info("Using single connection on %s: %s", abs_out, single_reason)
                    emit_notice(single_reason)
                return _do_single_stream(resume_supported_flag=bool(range_supported))

            def _attempt_multi_part(
                parts_count: int,
                existing_ranges: Optional[list[dict]] = None,
                *,
                resuming_flag: bool = False,
                max_workers_cap: Optional[int] = None,
            ) -> tuple[bool, Optional[str], str, int, list[dict]]:
                nonlocal active_url, etag_val, lm_val
                _in_output_dir = os.path.normcase(os.path.abspath(parts_parent)) == os.path.normcase(os.path.abspath(dest_dir))
                _ensure_parts_dir(parts_dir, hide_in_output=_in_output_dir)
                try:
                    existing_on_disk = sum(
                        int(pr.get("downloaded", 0) or 0) for pr in (existing_ranges or [])
                    )
                    _check_disk_space(parts_parent, max(0, total_size - existing_on_disk))
                except InsufficientDiskSpaceError as sp_exc:
                    return False, str(sp_exc), "disk_full", 0, list(existing_ranges or [])

                part_progress_data: list[dict] = []
                if existing_ranges and len(existing_ranges) == parts_count:
                    for i, pr in enumerate(existing_ranges):
                        s = int(pr.get("start_byte", pr.get("start", 0)) or 0)
                        e = int(pr.get("end_byte", pr.get("end", 0)) or 0)
                        pf = pr.get("part_file") or os.path.join(parts_dir, f"part_{i}.tmp")
                        rec = int(pr.get("downloaded", 0) or 0)
                        p_len = max(0, e - s + 1)
                        verified = self.reconcile_part_file(pf, rec, max_len=p_len)
                        part_progress_data.append({
                            "id": i + 1,
                            "start_byte": s,
                            "end_byte": e,
                            "downloaded": verified,
                            "part_file": pf,
                            "status": "Selesai" if (p_len > 0 and verified >= p_len) else "Menerima data...",
                        })
                else:
                    part_size = total_size // parts_count
                    for i in range(parts_count):
                        s = i * part_size
                        e = total_size - 1 if i == parts_count - 1 else (i + 1) * part_size - 1
                        pf = os.path.join(parts_dir, f"part_{i}.tmp")
                        part_progress_data.append({
                            "id": i + 1,
                            "start_byte": s,
                            "end_byte": e,
                            "downloaded": 0,
                            "part_file": pf,
                            "status": "Menerima data...",
                        })

                reconciled_total = sum(int(item["downloaded"]) for item in part_progress_data)
                if resuming_flag and progress_callback:
                    # Sync caller counter cleanly to disk-verified offset before adding new chunks
                    progress_callback(-1)
                    if reconciled_total > 0:
                        progress_callback(reconciled_total)
                if resuming_flag and reconciled_total > 0 and total_size > 0:
                    pct_s = _format_resume_pct(reconciled_total, total_size)
                    logger.info("Resuming %s from offset %s/%s (%s%%)", abs_out, reconciled_total, total_size, pct_s)
                    emit_notice(f"Resumed from {pct_s}%")

                meta_sink = {
                    "final_url": active_url,
                    "etag": etag_val,
                    "last_modified": lm_val,
                    "content_encoding": enc_val,
                }
                emit_meta({
                    "final_url": active_url,
                    "etag": etag_val,
                    "last_modified": lm_val,
                    "content_encoding": enc_val,
                    "total_bytes": total_size,
                    "resume_supported": True,
                    "num_parts": parts_count,
                    "parts_dir": parts_dir,
                    "part_ranges": [dict(item) for item in part_progress_data],
                    "bytes_downloaded": reconciled_total,
                    "probed_at": probed_at_val,
                })

                part_lock = threading.Lock()
                thread_speed = (speed_limit_bps // max(1, parts_count)) if (speed_limit_bps and speed_limit_bps > 0) else 0

                def make_part_cb(p_idx: int):
                    def _part_cb(chunk_len: int):
                        with part_lock:
                            part_progress_data[p_idx]["downloaded"] += chunk_len
                            part_progress_data[p_idx]["status"] = "Menerima data..."
                            snap = [dict(item) for item in part_progress_data]
                        if part_progress_callback:
                            part_progress_callback(snap)
                        emit_meta({
                            "part_ranges": snap,
                            "final_url": meta_sink.get("final_url") or active_url,
                            "etag": meta_sink.get("etag") or etag_val,
                            "last_modified": meta_sink.get("last_modified") or lm_val,
                            "content_encoding": meta_sink.get("content_encoding") or enc_val,
                        })
                        if progress_callback:
                            progress_callback(chunk_len)
                    return _part_cb

                active_workers = max(1, min(parts_count, int(max_workers_cap))) if max_workers_cap else parts_count
                if_range_header = _choose_if_range(None if cdn_etag_varied else etag_val, lm_val)
                executor = ThreadPoolExecutor(max_workers=active_workers)
                abort_attempt_event = threading.Event()
                last_flush_err: Optional[Exception] = None
                failure_kind = "network"
                failure_rank = 0
                _KIND_PRIORITY = {
                    "file_changed": 90,
                    "signed_expired": 85,
                    "no_resume": 80,
                    "part_invalid": 75,
                    "disk_full": 70,
                    "non206": 60,
                    "rate_limit": 50,
                    "http": 40,
                    "network": 10,
                }

                def _record_part_failure(ex_obj: Exception, kind_key: str):
                    nonlocal last_flush_err, failure_kind, failure_rank
                    rank = _KIND_PRIORITY.get(kind_key, 10)
                    if last_flush_err is None or rank > failure_rank:
                        last_flush_err = ex_obj
                        failure_kind = kind_key
                        failure_rank = rank

                try:
                    futures = []
                    batch_size = min(8, active_workers)
                    for batch_start in range(0, parts_count, batch_size):
                        if (stop_event and stop_event.is_set()) or abort_attempt_event.is_set():
                            break
                        batch_items = part_progress_data[batch_start : batch_start + batch_size]
                        for idx, item in enumerate(batch_items, start=batch_start):
                            f = executor.submit(
                                self._download_part,
                                active_url,
                                int(item["start_byte"]),
                                int(item["end_byte"]),
                                item["part_file"],
                                make_part_cb(idx),
                                stop_event,
                                headers,
                                False,
                                active_session,
                                thread_speed,
                                existing_bytes=int(item["downloaded"]),
                                if_range=if_range_header,
                                expected_etag=None if cdn_etag_varied else etag_val,
                                expected_last_modified=lm_val,
                                expected_total=total_size,
                                expected_encoding=enc_val,
                                is_resuming=resuming_flag,
                                validate_existing=False,
                                timeout=timeout,
                                max_retries=max_retries,
                                backoff_factor=backoff_factor,
                                meta_sink=meta_sink,
                                allow_long_retry_after=(active_workers <= 2),
                                abort_attempt_event=abort_attempt_event,
                                trusted_dest_real=trusted_parts_root_real,
                                expected_dir_path=parts_parent,
                                speed_limiter=live_limiter,
                            )
                            futures.append((idx, f))
                        if batch_start + batch_size < parts_count:
                            if self._sleep_interruptible(stop_event, 0.25) or abort_attempt_event.is_set():
                                break

                    for idx, future in futures:
                        try:
                            actual_part_bytes = future.result()
                            with part_lock:
                                part_progress_data[idx]["downloaded"] = max(
                                    int(part_progress_data[idx]["downloaded"]),
                                    int(actual_part_bytes),
                                )
                                p_len = int(part_progress_data[idx]["end_byte"]) - int(part_progress_data[idx]["start_byte"]) + 1
                                if part_progress_data[idx]["downloaded"] >= p_len:
                                    part_progress_data[idx]["status"] = "Selesai"
                        except SignedUrlExpiredError as ex:
                            _record_part_failure(ex, "signed_expired")
                        except PartFileInvalidError as ex:
                            _record_part_failure(ex, "part_invalid")
                        except FileChangedOnServerError as ex:
                            _record_part_failure(ex, "file_changed")
                        except ResumeNotSupportedError as ex:
                            _record_part_failure(ex, "no_resume")
                        except Non206RangeResponseError as ex:
                            _record_part_failure(ex, "non206")
                        except InsufficientDiskSpaceError as ex:
                            _record_part_failure(ex, "disk_full")
                        except UnsafePathError as ex:
                            _record_part_failure(ex, "unsafe_path")
                        except _requests().exceptions.HTTPError as ex:
                            sc = getattr(getattr(ex, "response", None), "status_code", 0) or 0
                            if sc in (401, 403, 410):
                                _record_part_failure(ex, "signed_expired")
                            elif sc in (429, 503):
                                _record_part_failure(ex, "rate_limit")
                            else:
                                _record_part_failure(ex, "http")
                        except Exception as ex:
                            _record_part_failure(ex, "disk_full" if _is_disk_full_oserror(ex) else "network")

                    executor.shutdown(wait=True)

                    with part_lock:
                        for i, item in enumerate(part_progress_data):
                            pf = item["part_file"]
                            p_len = int(item["end_byte"]) - int(item["start_byte"]) + 1
                            sz = os.path.getsize(_fs_path(pf)) if os.path.exists(_fs_path(pf)) else 0
                            sz = min(sz, p_len)
                            item["downloaded"] = sz
                            item["status"] = "Selesai" if sz >= p_len else ("Dijeda" if (stop_event and stop_event.is_set()) else item["status"])
                        snap_final = [dict(item) for item in part_progress_data]
                    saved_sum = sum(int(item["downloaded"]) for item in snap_final)

                    active_url = meta_sink.get("final_url") or active_url
                    etag_val = meta_sink.get("etag") or etag_val
                    lm_val = meta_sink.get("last_modified") or lm_val
                    emit_meta({
                        "final_url": active_url,
                        "etag": etag_val,
                        "last_modified": lm_val,
                        "total_bytes": total_size,
                        "resume_supported": True,
                        "num_parts": parts_count,
                        "parts_dir": parts_dir,
                        "part_ranges": snap_final,
                        "bytes_downloaded": saved_sum,
                        "probed_at": probed_at_val,
                    })
                    if part_progress_callback:
                        part_progress_callback(snap_final)

                    if last_flush_err is not None and failure_kind in (
                        "file_changed",
                        "no_resume",
                        "non206",
                        "disk_full",
                        "rate_limit",
                        "signed_expired",
                        "part_invalid",
                        "unsafe_path",
                    ):
                        if failure_kind == "disk_full":
                            err_str = log_download_error(logger, "Multi-part disk full", last_flush_err, url=active_url, task_id=task_id, code=ERR_DISK_FULL)
                        elif failure_kind == "unsafe_path":
                            err_str = log_download_error(logger, "Multi-part unsafe path", last_flush_err, url=active_url, task_id=task_id, code=ERR_UNSAFE_PATH)
                            if "toctou escape blocked" in str(last_flush_err).lower():
                                err_str = "TOCTOU escape blocked: destination path is outside the allowed folder."
                        else:
                            err_str = str(last_flush_err)
                        return False, err_str, failure_kind, saved_sum, snap_final

                    if stop_event and stop_event.is_set():
                        # NEVER delete parts on pause; return verified saved progress cleanly
                        return False, "Download stopped by user", "paused", saved_sum, snap_final

                    if last_flush_err is not None:
                        diag_flush = _classify_network_error(
                            last_flush_err,
                            resumable=True,
                            has_saved_bytes=(saved_sum > 0),
                        )
                        if diag_flush:
                            log_download_error(logger, "Multi-part network error", last_flush_err, url=active_url, task_id=task_id)
                            emit_notice(diag_flush)
                            return False, diag_flush, failure_kind, saved_sum, snap_final
                        err_clean = log_download_error(
                            logger,
                            "Multi-part transfer failed",
                            last_flush_err,
                            url=active_url,
                            task_id=task_id,
                            context="file_transfer",
                        )
                        return False, err_clean, failure_kind, saved_sum, snap_final

                    # Verify every single part before merging
                    for item in snap_final:
                        p_len = int(item["end_byte"]) - int(item["start_byte"]) + 1
                        if int(item["downloaded"]) != p_len or not os.path.exists(_fs_path(item["part_file"])):
                            err_miss = log_download_error(
                                logger,
                                "Part file missing before merge",
                                FileNotFoundError("Incomplete part detected before merge"),
                                url=active_url,
                                task_id=task_id,
                                code=ERR_FILE_REMOVED,
                            )
                            return False, err_miss, "network", saved_sum, snap_final

                    # Check disk space before merging, ignore Pause once atomic merge starts
                    emit_phase("merging")
                    _check_disk_space(dest_dir, total_size)
                    tid_tag = re.sub(r"[^A-Za-z0-9_-]", "_", str(task_id or "direct"))
                    merge_tmp = os.path.join(dest_dir, f".{os.path.basename(abs_out)}.{tid_tag}.merging.tmp")
                    fs_merge = _fs_path(merge_tmp)
                    _mp_in_replace = False
                    try:
                        hook = getattr(self, "_pre_open_hook", None)
                        if callable(hook):
                            hook(merge_tmp)
                        verify_directory_not_reparse(dest_dir)
                        with open(fs_merge, "wb") as outfile:
                            verify_open_file_handle(
                                outfile,
                                trusted_dest_real,
                                expected_dir_path=dest_dir,
                                allow_subdir=False,
                            )
                            for item in snap_final:
                                with open(_fs_path(item["part_file"]), "rb") as infile:
                                    while True:
                                        buf = infile.read(self.MERGE_BUFFER_SIZE)
                                        if not buf:
                                            break
                                        outfile.write(buf)
                            outfile.flush()
                            try:
                                os.fsync(outfile.fileno())
                            except Exception:
                                pass

                        merged_sz = os.path.getsize(fs_merge)
                        if merged_sz != total_size:
                            _safe_remove_file(merge_tmp)
                            return False, f"Merged size mismatch ({merged_sz} != {total_size})", "network", saved_sum, snap_final

                        verify_directory_not_reparse(dest_dir)
                        _mp_in_replace = True
                        os.replace(fs_merge, _fs_path(abs_out))
                        _mp_in_replace = False
                        verify_existing_file_in_dir(abs_out, trusted_dest_real, expected_dir_path=dest_dir)
                    except UnsafePathError as ex:
                        _safe_remove_file(merge_tmp)
                        err_u = log_download_error(logger, "Merge unsafe path", ex, url=active_url, task_id=task_id, code=ERR_UNSAFE_PATH)
                        if "toctou escape blocked" in str(ex).lower():
                            err_u = "TOCTOU escape blocked: destination path is outside the allowed folder."
                        return False, err_u, "unsafe_path", saved_sum, snap_final
                    except Exception as ex:
                        _safe_remove_file(merge_tmp)
                        if _is_disk_full_oserror(ex):
                            err_d = log_download_error(logger, "Merge disk full", ex, url=active_url, task_id=task_id, code=ERR_DISK_FULL)
                            return False, err_d, "disk_full", saved_sum, snap_final
                        err_m = log_download_error(
                            logger,
                            "Merge failed",
                            ex,
                            url=active_url,
                            task_id=task_id,
                            context="merge_replace" if _mp_in_replace else "file_transfer",
                        )
                        return False, err_m, "network", saved_sum, snap_final

                    if os.path.getsize(_fs_path(abs_out)) != total_size:
                        return False, "Final output size verification failed", "network", saved_sum, snap_final

                    apply_mark_of_the_web(
                        abs_out,
                        host_url=active_url or url,
                        referrer_url=str((headers or {}).get("Referer") or ""),
                    )

                    # Cleanup parts ONLY AFTER output size verified
                    _safe_remove_dir(parts_dir)
                    emit_phase("completed")
                    return True, None, "ok", total_size, snap_final
                except Exception as ex:
                    executor.shutdown(wait=True)
                    if _is_disk_full_oserror(ex):
                        err_d = log_download_error(logger, "Multi-part disk full", ex, url=active_url, task_id=task_id, code=ERR_DISK_FULL)
                        return False, err_d, "disk_full", sum(int(i["downloaded"]) for i in part_progress_data), part_progress_data
                    err_o = log_download_error(logger, "Multi-part download failed", ex, url=active_url, task_id=task_id, context="file_transfer")
                    return False, err_o, "network", sum(int(i["downloaded"]) for i in part_progress_data), part_progress_data

            # Attempt 1 (resuming saved ranges or starting fresh)
            ok, err, kind, saved_b, snap_r = _attempt_multi_part(
                effective_parts,
                existing_ranges=saved_ranges if is_resuming_parts else None,
                resuming_flag=is_resuming_parts,
            )
            if ok:
                return DownloadResult(
                    success=True,
                    bytes_downloaded=total_size,
                    num_parts=effective_parts,
                    output_path=abs_out,
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    notice=notice_msg,
                    probed_at=probed_at_val,
                )

            if kind == "paused" or (stop_event and stop_event.is_set()):
                return DownloadResult(
                    success=False,
                    bytes_downloaded=saved_b,
                    num_parts=effective_parts,
                    output_path=abs_out,
                    error="Download stopped by user",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    parts_dir=parts_dir,
                    part_ranges=snap_r,
                    notice=notice_msg,
                    content_encoding=enc_val,
                    probed_at=probed_at_val,
                )

            if kind == "signed_expired":
                if active_url != url:
                    logger.info(
                        "Final URL %s expired during transfer; re-resolving initial URL %s",
                        redact_url_for_log(active_url),
                        redact_url_for_log(url),
                    )
                    re_info = self.probe_info(
                        url,
                        headers=headers,
                        timeout=timeout,
                        session=active_session,
                        allow_get_fallback=True,
                        allow_range_probe=True,
                        max_retries=max_retries,
                        backoff_factor=backoff_factor,
                        stop_event=stop_event,
                    )
                    if re_info.get("ok"):
                        mismatch = _validate_resume_validators(
                            old_etag=etag_val,
                            old_lm=lm_val,
                            old_total=total_size,
                            old_enc=enc_val,
                            new_etag=re_info.get("etag"),
                            new_lm=re_info.get("last_modified"),
                            new_total=int(re_info.get("content_length") or 0),
                            new_enc=re_info.get("content_encoding") or "",
                        )
                        if not mismatch and re_info.get("accept_ranges"):
                            active_url = re_info.get("final_url") or url
                            if etag_val and re_info.get("etag") and etag_val != re_info.get("etag"):
                                cdn_etag_varied = True
                                etag_val = None
                            lm_val = re_info.get("last_modified") or lm_val
                            ok_re, err_re, kind_re, saved_re, snap_re = _attempt_multi_part(
                                effective_parts,
                                existing_ranges=snap_r,
                                resuming_flag=True,
                            )
                            if ok_re:
                                return DownloadResult(
                                    success=True,
                                    bytes_downloaded=total_size,
                                    num_parts=effective_parts,
                                    output_path=abs_out,
                                    final_url=active_url,
                                    etag=etag_val,
                                    last_modified=lm_val,
                                    resume_supported=True,
                                    notice=notice_msg,
                                    content_encoding=enc_val,
                                )
                            err, kind, saved_b, snap_r = err_re, kind_re, saved_re, snap_re
                        else:
                            kind = "file_changed" if mismatch else "no_resume"
                            err = mismatch or "Server does not support resume, restarting: server has no Accept-Ranges"
                    else:
                        reason = "Resume failed, restarting: signed URL expired (403/410)"
                        logger.warning("Resume failed on %s: %s", abs_out, reason)
                        emit_notice(reason)
                        return DownloadResult(
                            success=False,
                            bytes_downloaded=saved_b,
                            num_parts=effective_parts,
                            output_path=abs_out,
                            error=reason,
                            final_url=active_url,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=True,
                            parts_dir=parts_dir,
                            part_ranges=snap_r,
                            notice=notice_msg,
                            content_encoding=enc_val,
                        )
                else:
                    reason = "Resume failed, restarting: signed URL expired (403/410)"
                    logger.warning("Resume failed on %s: %s", abs_out, reason)
                    emit_notice(reason)
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=saved_b,
                        num_parts=effective_parts,
                        output_path=abs_out,
                        error=reason,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=True,
                        parts_dir=parts_dir,
                        part_ranges=snap_r,
                        notice=notice_msg,
                        content_encoding=enc_val,
                    )

            if kind in ("file_changed", "part_invalid"):
                _safe_remove_dir(parts_dir)
                restart_reason = err or (
                    "Resume failed, restarting: part file missing or invalid"
                    if kind == "part_invalid"
                    else "File changed on server, restarting"
                )
                logger.warning("Restarting %s from 0%%: %s", abs_out, restart_reason)
                emit_notice(restart_reason)
                if progress_callback:
                    progress_callback(-1)
                pinfo = self.probe_info(
                    url,
                    headers=headers,
                    timeout=timeout,
                    session=active_session,
                    max_retries=max_retries,
                    backoff_factor=backoff_factor,
                    stop_event=stop_event,
                )
                total_size = int(pinfo.get("content_length", 0) or 0)
                range_supported = bool(pinfo.get("accept_ranges", False))
                etag_val = pinfo.get("etag")
                lm_val = pinfo.get("last_modified")
                enc_val = pinfo.get("content_encoding") or ""
                active_url = pinfo.get("final_url") or url
                if not range_supported or total_size <= 0:
                    return _do_single_stream(resume_supported_flag=bool(range_supported))
                new_parts = min(num_parts, 8) if total_size < 5 * 1024 * 1024 else num_parts
                if total_size < 1000:
                    new_parts = 1
                ok_re, err_re, kind_re, saved_re, snap_re = _attempt_multi_part(new_parts, existing_ranges=None, resuming_flag=False)
                if ok_re:
                    return DownloadResult(
                        success=True,
                        bytes_downloaded=total_size,
                        num_parts=new_parts,
                        output_path=abs_out,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=True,
                        notice=notice_msg,
                        content_encoding=enc_val,
                    )
                return DownloadResult(
                    success=False,
                    bytes_downloaded=saved_re,
                    num_parts=new_parts,
                    output_path=abs_out,
                    error=err_re or "Restart failed",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    parts_dir=parts_dir,
                    part_ranges=snap_re,
                    notice=notice_msg,
                    content_encoding=enc_val,
                )

            if kind == "no_resume" or (is_resuming_parts and kind == "non206"):
                _safe_remove_dir(parts_dir)
                if err and ("does not support resume" in err.lower() or "file changed" in err.lower()):
                    restart_reason = err
                else:
                    restart_reason = "Server does not support resume, restarting: server returned 200 instead of 206"
                logger.warning("Restarting %s from 0%%: %s", abs_out, restart_reason)
                emit_notice(restart_reason)
                if progress_callback:
                    progress_callback(-1)
                return _do_single_stream(resume_supported_flag=False)

            if kind in ("disk_full", "network", "http"):
                # Keep parts intact for Resume after resolving disk/network issue!
                if kind == "network":
                    diag_mp = _classify_network_error(
                        err,
                        resumable=True,
                        has_saved_bytes=(saved_b > 0),
                    )
                    if diag_mp:
                        err = diag_mp
                        emit_notice(diag_mp)
                return DownloadResult(
                    success=False,
                    bytes_downloaded=saved_b,
                    num_parts=effective_parts,
                    output_path=abs_out,
                    error=err or "Download failed",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    parts_dir=parts_dir,
                    part_ranges=snap_r,
                    notice=notice_msg,
                )

            # Lossless concurrency backoff ladder (8 -> 4 -> 2 -> 1 workers) keeping all written bytes on disk!
            if kind == "rate_limit":
                cur_cap = effective_parts
                for next_workers in (8, 4, 2, 1):
                    if cur_cap <= next_workers:
                        continue
                    if stop_event and stop_event.is_set():
                        break
                    logger.info("Rate limit encountered at %s workers on %s; stepping down to %s workers (keeping %s bytes)", cur_cap, abs_out, next_workers, saved_b)
                    if self._sleep_interruptible(stop_event, 0.35):
                        break
                    ok_w, err_w, kind_w, saved_w, snap_w = _attempt_multi_part(
                        effective_parts,
                        existing_ranges=snap_r,
                        resuming_flag=any(int(x.get("downloaded", 0) or 0) > 0 for x in snap_r),
                        max_workers_cap=next_workers,
                    )
                    err, kind, saved_b, snap_r = err_w, kind_w, saved_w, snap_w
                    cur_cap = next_workers
                    if ok_w:
                        return DownloadResult(
                            success=True,
                            bytes_downloaded=total_size,
                            num_parts=effective_parts,
                            output_path=abs_out,
                            final_url=active_url,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=True,
                            notice=notice_msg,
                            content_encoding=enc_val,
                        )
                    if kind_w == "paused" or (stop_event and stop_event.is_set()):
                        return DownloadResult(
                            success=False,
                            bytes_downloaded=saved_b,
                            num_parts=effective_parts,
                            output_path=abs_out,
                            error="Download stopped by user",
                            final_url=active_url,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=True,
                            parts_dir=parts_dir,
                            part_ranges=snap_r,
                            notice=notice_msg,
                            content_encoding=enc_val,
                        )
                    if kind_w != "rate_limit":
                        break

            if not is_resuming_parts and kind == "non206":
                fallback_reason = "Server ignores Range, switching to single connection"
                logger.warning("Multi-part Range rejected on %s (%s); %s", abs_out, err or "HTTP 200", fallback_reason)
                emit_notice(fallback_reason)
                _safe_remove_dir(parts_dir)
                if progress_callback:
                    progress_callback(-1)
                return _do_single_stream(resume_supported_flag=False)

            return DownloadResult(
                success=False,
                bytes_downloaded=saved_b,
                num_parts=effective_parts,
                output_path=abs_out,
                error=err or "Download failed",
                final_url=active_url,
                etag=etag_val,
                last_modified=lm_val,
                resume_supported=True,
                parts_dir=parts_dir,
                part_ranges=snap_r,
                notice=notice_msg,
            )
        except UnsafePathError as ex:
            err_u = log_download_error(logger, "Download unsafe path", ex, url=active_url, task_id=task_id, code=ERR_UNSAFE_PATH)
            return DownloadResult(
                success=False,
                bytes_downloaded=0,
                num_parts=num_parts,
                output_path=abs_out,
                error=err_u,
                resume_supported=False,
            )
        except (InsufficientDiskSpaceError, OSError) as ex:
            err_os = log_download_error(logger, "Download OS/folder error", ex, url=active_url, task_id=task_id, context="folder")
            return DownloadResult(
                success=False,
                bytes_downloaded=int((resume_state or {}).get("bytes_downloaded", 0) or 0),
                num_parts=num_parts,
                output_path=abs_out,
                error=err_os,
                parts_dir=parts_dir,
            )
        finally:
            with _ACTIVE_TARGET_WRITERS_LOCK:
                for wk in writer_keys:
                    _ACTIVE_TARGET_WRITERS.discard(wk)
            try:
                active_session.close()
            except Exception:
                pass
