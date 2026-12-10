from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import socket
import socketserver
import threading
import time
from typing import Any, Callable, Optional
import urllib.parse

from jpd_core.browser_ident import (
    compute_server_ping_proof,
    is_browser_enabled_in_settings,
    verify_ipc_token,
)
from jpd_core.extension_allowlist import (
    get_allowed_chromium_extension_ids,
    is_valid_moz_extension_origin,
)
from jpd_core.security import (
    InvalidDownloadUrlError,
    UnsafePathError,
    detect_download_category,
    evaluate_filename_security,
    get_filename_warning_tier,
    resolve_safe_output_path,
    sanitize_client_filename,
    strip_url_for_motw,
    validate_client_category,
    validate_download_url,
)
from jpd_scheduler.queue import DownloadQueue

MAX_IPC_BODY_BYTES = 65536  # 64 KB
IPC_SOCKET_TIMEOUT_S = 10.0
MAX_CONCURRENT_IPC_CONNS = 32

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_WIN_PATH_IN_TEXT_RE = re.compile(r"(?:\\\\\?\\)?[A-Za-z]:\\[^\r\n\"'<>]*")
_POSIX_ABS_PATH_RE = re.compile(r"(?<=\s)/(?:home|Users|tmp|var|etc)/[^\s\"'<>]+")


def sanitize_status_url(raw_url: Optional[str]) -> str:
    """Strips query parameters, fragments, and userinfo credentials from a task URL."""
    if not raw_url:
        return ""
    stripped = strip_url_for_motw(str(raw_url))
    if stripped:
        return stripped
    try:
        p = urllib.parse.urlsplit(str(raw_url))
        host = p.hostname or ""
        port_sfx = f":{p.port}" if p.port else ""
        return urllib.parse.urlunsplit((p.scheme, f"{host}{port_sfx}", p.path, "", ""))
    except Exception:
        return ""


def sanitize_status_error(raw_error: Optional[str]) -> Optional[str]:
    """Strips URL query secrets and local filesystem paths from error strings exposed on `/api/status`."""
    if raw_error is None:
        return None
    txt = str(raw_error)
    txt = _URL_IN_TEXT_RE.sub(lambda m: sanitize_status_url(m.group(0)), txt)
    txt = _WIN_PATH_IN_TEXT_RE.sub("<local-path>", txt)
    txt = _POSIX_ABS_PATH_RE.sub("<local-path>", txt)
    return txt


class _TokenBucketLimiter:
    """Thread-safe token bucket rate limiter for loopback IPC endpoints."""

    def __init__(self, rate_per_sec: float = 20.0, burst: int = 30):
        self._rate = float(rate_per_sec)
        self._burst = float(burst)
        self._tokens = float(burst)
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        now = time.monotonic()
        with self._lock:
            elapsed = max(0.0, now - self._last)
            self._last = now
            self._tokens = min(self._burst, self._tokens + elapsed * self._rate)
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return True
            return False


class _NonceReplayGuard:
    """Bounded thread-safe single-use nonce tracker with short TTL for `/api/ping?nonce=...`."""

    def __init__(self, ttl_s: float = 60.0, max_entries: int = 4096):
        self._ttl_s = max(1.0, float(ttl_s))
        self._max_entries = max(64, int(max_entries))
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def register_once(self, nonce: str) -> bool:
        """Returns True if `nonce` is fresh and records it; returns False on replay within TTL."""
        now = time.monotonic()
        with self._lock:
            expired = [k for k, exp in self._seen.items() if exp <= now]
            for k in expired:
                self._seen.pop(k, None)
            if nonce in self._seen:
                return False
            if len(self._seen) >= self._max_entries:
                oldest_k = min(self._seen, key=self._seen.get)  # type: ignore[arg-type]
                self._seen.pop(oldest_k, None)
            self._seen[nonce] = now + self._ttl_s
            return True


class PortInUseError(OSError):
    """Raised when the configured loopback IPC port is already occupied by another program."""

    def __init__(self, port: int, cause: Optional[BaseException] = None):
        self.port = int(port)
        self.cause = cause
        super().__init__(f"Port {self.port} is in use by another program")


class _BoundedThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    """Multi-threaded loopback HTTP server with exclusive port bind, socket timeout, and max connection cap."""

    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        *,
        rate_limiter: Optional[_TokenBucketLimiter] = None,
        max_connections: int = MAX_CONCURRENT_IPC_CONNS,
        request_timeout_s: float = IPC_SOCKET_TIMEOUT_S,
    ):
        self.rate_limiter = rate_limiter or _TokenBucketLimiter()
        self.nonce_guard = _NonceReplayGuard(ttl_s=60.0, max_entries=4096)
        self._conn_sem = threading.BoundedSemaphore(max(1, int(max_connections)))
        self._request_timeout_s = float(request_timeout_s)
        super().__init__(server_address, RequestHandlerClass)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._conn_sem.acquire(blocking=False):
            try:
                self.close_request(request)
            except Exception:
                pass
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._conn_sem.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            try:
                request.settimeout(self._request_timeout_s)
            except Exception:
                pass
            super().process_request_thread(request, client_address)
        finally:
            self._conn_sem.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Suppress normal client disconnect / socket timeout noise on loopback
        pass


class LocalServerHandler(BaseHTTPRequestHandler):
    """Hardened loopback IPC request handler (zero CORS/PNA, Host/Origin/Token/Rate guards)."""

    queue: Optional[DownloadQueue] = None
    on_task_added: Optional[Callable[[str, dict], None]] = None

    def _write_json(self, status_code: int, body: dict[str, Any], extra_headers: Optional[dict[str, str]] = None) -> None:
        raw = json.dumps(body).encode("utf-8")
        try:
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if extra_headers:
                for hk, hv in extra_headers.items():
                    self.send_header(hk, hv)
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError, OSError):
            pass

    def _validate_host_header(self) -> bool:
        host_hdr = (self.headers.get("Host") or "").strip().lower()
        if not host_hdr:
            return False
        port = getattr(self.server, "server_port", 19900)
        allowed_hosts = {
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            "127.0.0.1",
            "localhost",
        }
        return host_hdr in allowed_hosts

    def _validate_origin_header(self) -> tuple[bool, str, str]:
        """Validates `Origin`.

        Returns `(allowed, origin_kind, detail)`:
        - `origin_kind` in `{'none', 'chromium', 'firefox'}` when `allowed` is True.
        - `http://`, `https://`, `file://`, and `null` are ALWAYS rejected (`403`).
        """
        raw_origin = (self.headers.get("Origin") or "").strip()
        if not raw_origin:
            return True, "none", ""

        low = raw_origin.lower()
        if low == "null" or low.startswith(("http://", "https://", "file://", "ftp://", "ws://", "wss://")):
            return False, "web", "Web page origins are strictly forbidden"

        if low.startswith("chrome-extension://"):
            ext_id = low.split("chrome-extension://", 1)[1].rstrip("/").strip()
            if ext_id in get_allowed_chromium_extension_ids():
                return True, "chromium", ext_id
            return False, "chromium", "Unallowlisted Chromium extension origin"

        if low.startswith("moz-extension://"):
            if is_valid_moz_extension_origin(low):
                return True, "firefox", low
            return False, "firefox", "Malformed moz-extension origin"

        return False, "unknown", "Unsupported Origin scheme"

    def _check_common_guards(self) -> Optional[str]:
        """Runs Host, Origin, and Rate-Limit checks; writes error response and returns None if blocked."""
        if not self._validate_host_header():
            self._write_json(403, {"status": "error", "code": "invalid_host", "message": "Forbidden Host header"})
            return None

        ok_orig, orig_kind, orig_msg = self._validate_origin_header()
        if not ok_orig:
            self._write_json(403, {"status": "error", "code": "forbidden_origin", "message": orig_msg})
            return None

        limiter = getattr(self.server, "rate_limiter", None)
        if limiter is not None and not limiter.allow():
            self._write_json(
                429,
                {"status": "error", "code": "rate_limited", "message": "Too many requests"},
                extra_headers={"Retry-After": "1"},
            )
            return None

        return orig_kind

    def _authenticate_ipc_caller(self, orig_kind: str) -> Optional[str]:
        """Verifies `X-JPD-Token`, Origin/browser family consistency, and live Settings browser chip."""
        raw_tok = (self.headers.get("X-JPD-Token") or "").strip()
        ok_tok, tok_browser, _ = verify_ipc_token(raw_tok)
        if not ok_tok:
            self._write_json(
                401,
                {
                    "status": "error",
                    "code": "unauthorized",
                    "message": "Invalid or missing IPC token. Please update or reload the browser extension.",
                },
            )
            return None

        # Cross-bind Origin scheme <-> token browser family
        if orig_kind == "firefox" and tok_browser != "firefox":
            self._write_json(
                403,
                {"status": "error", "code": "origin_token_mismatch", "message": "moz-extension requires Firefox token"},
            )
            return None
        if orig_kind == "chromium" and tok_browser == "firefox":
            self._write_json(
                403,
                {"status": "error", "code": "origin_token_mismatch", "message": "chrome-extension rejects Firefox token"},
            )
            return None

        # Live enforcement of Settings per-browser chip
        if not is_browser_enabled_in_settings(tok_browser):
            self._write_json(
                403,
                {
                    "status": "error",
                    "code": "browser_disabled",
                    "message": f"Browser integration for '{tok_browser}' is disabled in Just Press Download Settings.",
                },
            )
            return None

        return tok_browser

    def do_OPTIONS(self) -> None:
        # Never emit CORS or Access-Control-Allow-Private-Network headers; reject all preflights with 403.
        self._write_json(
            403,
            {"status": "error", "code": "cors_forbidden", "message": "Cross-origin preflight is forbidden"},
        )

    def do_GET(self) -> None:
        orig_kind = self._check_common_guards()
        if orig_kind is None:
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/ping":
            lang = "id"
            try:
                from jpd_gui.settings import settings

                lang = settings.get_language()
            except Exception:
                pass
            resp_body: dict[str, Any] = {
                "status": "ok",
                "app": "Just Press Download",
                "version": "2.0.0",
                "minExtensionVersion": "1.3.0",
                "language": lang,
            }
            query = urllib.parse.parse_qs(parsed.query)
            raw_nonce = (query.get("nonce") or [""])[0].strip()
            if raw_nonce:
                if not (8 <= len(raw_nonce) <= 128) or not raw_nonce.isalnum():
                    self._write_json(400, {"status": "error", "code": "invalid_nonce", "message": "Malformed nonce"})
                    return
                guard = getattr(self.server, "nonce_guard", None)
                if guard is not None and not guard.register_once(raw_nonce):
                    self._write_json(
                        403,
                        {"status": "error", "code": "nonce_replayed", "message": "Ping nonce has already been used"},
                    )
                    return
                resp_body["nonce"] = raw_nonce
                resp_body["proof"] = compute_server_ping_proof(raw_nonce)
            self._write_json(200, resp_body)
            return

        if path == "/api/rules":
            if self._authenticate_ipc_caller(orig_kind) is None:
                return
            try:
                from jpd_core.rules import (
                    compute_rules_version,
                    parse_exception_patterns,
                    parse_file_type_patterns,
                )
                from jpd_gui.settings import settings

                raw_ft = settings.get_file_types()
                raw_ex = settings.get_exceptions()
                self._write_json(
                    200,
                    {
                        "status": "ok",
                        "rulesVersion": compute_rules_version(raw_ft, raw_ex),
                        "fileTypes": raw_ft,
                        "exceptions": raw_ex,
                        "fileTypePatterns": parse_file_type_patterns(raw_ft),
                        "exceptionPatterns": parse_exception_patterns(raw_ex),
                    },
                )
            except Exception:
                self._write_json(500, {"status": "error", "message": "Failed to load rules"})
            return

        if path == "/api/status":
            if self._authenticate_ipc_caller(orig_kind) is None:
                return
            query = urllib.parse.parse_qs(parsed.query)
            task_id = (query.get("taskId") or [""])[0]
            if self.queue and task_id:
                task = self.queue.get_task(task_id)
                if task:
                    self._write_json(
                        200,
                        {
                            "status": "ok",
                            "task": {
                                "id": task.task_id,
                                "url": sanitize_status_url(task.url),
                                "status": task.status.value,
                                "bytesDownloaded": task.bytes_downloaded,
                                "totalBytes": task.total_bytes,
                                "error": sanitize_status_error(task.error),
                            },
                        },
                    )
                    return

            self._write_json(404, {"status": "error", "message": "Task not found"})
            return

        self._write_json(404, {"status": "error", "message": "Not found"})

    def do_POST(self) -> None:
        orig_kind = self._check_common_guards()
        if orig_kind is None:
            return

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/shutdown":
            # Strictly local native process only (no browser Origin) + valid HMAC IPC secret
            if orig_kind != "none":
                self._write_json(403, {"status": "error", "code": "forbidden_origin", "message": "Shutdown requires local native caller"})
                return
            raw_tok = (self.headers.get("X-JPD-Token") or "").strip()
            ok_tok, _tok_browser, _ = verify_ipc_token(raw_tok)
            if not ok_tok:
                self._write_json(401, {"status": "error", "code": "unauthorized", "message": "Invalid or missing IPC token"})
                return
            self._write_json(200, {"status": "ok", "action": "shutting_down"})
            cb = getattr(self, "on_shutdown_requested", None)
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass
            return

        if path != "/api/download":
            self._write_json(404, {"status": "error", "message": "Not found"})
            return

        # Strict Content-Type check before body parsing (blocks HTML form / text/plain Simple-Request CSRF)
        raw_ctype = self.headers.get("Content-Type") or ""
        media_type = raw_ctype.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            self._write_json(
                415,
                {"status": "error", "code": "unsupported_media_type", "message": "Content-Type must be application/json"},
            )
            return

        # Strict numeric Content-Length cap (<= 64 KB) before reading socket stream
        raw_clen = self.headers.get("Content-Length")
        if raw_clen is None:
            self._write_json(411, {"status": "error", "code": "length_required", "message": "Content-Length required"})
            return
        try:
            content_len = int(raw_clen.strip())
        except ValueError:
            self._write_json(400, {"status": "error", "code": "bad_length", "message": "Invalid Content-Length"})
            return
        if content_len <= 0:
            self._write_json(400, {"status": "error", "code": "empty_body", "message": "Request body cannot be empty"})
            return
        if content_len > MAX_IPC_BODY_BYTES:
            self._write_json(
                413,
                {"status": "error", "code": "payload_too_large", "message": f"Payload exceeds {MAX_IPC_BODY_BYTES} bytes"},
            )
            return

        # Authenticate token & enforce live per-browser Settings chip
        caller_browser = self._authenticate_ipc_caller(orig_kind)
        if caller_browser is None:
            return

        try:
            raw_bytes = self.rfile.read(content_len)
        except (TimeoutError, OSError):
            self._write_json(408, {"status": "error", "code": "timeout", "message": "Request body read timed out"})
            return

        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            self._write_json(400, {"status": "error", "code": "invalid_json", "message": "Malformed JSON payload"})
            return
        if not isinstance(payload, dict):
            self._write_json(400, {"status": "error", "code": "invalid_json_type", "message": "JSON root must be an object"})
            return

        try:
            url = validate_download_url(payload.get("url"))
        except InvalidDownloadUrlError as exc:
            self._write_json(400, {"status": "error", "message": str(exc)})
            return

        raw_title = payload.get("title")
        raw_title_str = raw_title if isinstance(raw_title, str) else ""
        raw_cat = payload.get("category")
        if raw_cat is not None and str(raw_cat).strip() != "":
            category = validate_client_category(raw_cat, default="Umum")
        else:
            category = detect_download_category(url, raw_title_str)
        clean_title = sanitize_client_filename(raw_title, url=url, category=category)
        is_susp, sec_code, sec_params = evaluate_filename_security(clean_title, raw_filename=raw_title_str)
        sec_tier = get_filename_warning_tier(clean_title, raw_filename=raw_title_str)
        try:
            from jpd_core.rules import parse_exception_patterns, parse_file_type_patterns
            from jpd_gui.settings import settings

            referer_raw = str(payload.get("referer") or "")
            auto_intercept = bool(payload.get("auto_intercept", False))
            raw_ft = settings.get_file_types()
            raw_ex = settings.get_exceptions()
            ft_pats = parse_file_type_patterns(raw_ft)
            ex_pats = parse_exception_patterns(raw_ex)
            is_excluded = settings.is_url_excluded(url, referer_raw)
            if auto_intercept and is_excluded:
                self._write_json(
                    403,
                    {
                        "status": "ignored",
                        "code": "site_excluded",
                        "message": "URL or referer matches configured site exceptions",
                        "fileTypes": raw_ft,
                        "exceptions": raw_ex,
                        "fileTypePatterns": ft_pats,
                        "exceptionPatterns": ex_pats,
                    },
                )
                return
            if auto_intercept and not settings.matches_file_type(url, clean_title if raw_title else ""):
                self._write_json(
                    403,
                    {
                        "status": "ignored",
                        "code": "file_type_not_matched",
                        "message": "File extension does not match configured auto-intercept file types",
                        "fileTypes": raw_ft,
                        "exceptions": raw_ex,
                        "fileTypePatterns": ft_pats,
                        "exceptionPatterns": ex_pats,
                    },
                )
                return

            cat_dir = settings.get_category_path(category)
            out_path = resolve_safe_output_path(cat_dir, clean_title)
        except UnsafePathError as exc:
            self._write_json(400, {"status": "error", "message": str(exc)})
            return

        clean_payload = dict(payload)
        clean_payload.pop("folder", None)
        clean_payload["url"] = url
        clean_payload["category"] = category
        clean_payload["title"] = clean_title if raw_title else ""
        clean_payload["raw_title"] = raw_title_str
        clean_payload["caller_browser"] = caller_browser
        clean_payload["security_tier"] = sec_tier
        if is_excluded and not auto_intercept:
            clean_payload["auto_start"] = False
        if sec_tier == "hard":
            clean_payload["auto_start"] = False
            clean_payload["is_suspicious"] = True
            clean_payload["security_reason_code"] = sec_code
            clean_payload["security_reason_params"] = sec_params
        elif sec_tier == "info":
            clean_payload["is_suspicious"] = True
            clean_payload["security_reason_code"] = sec_code
            clean_payload["security_reason_params"] = sec_params

        task_id = "unknown"
        if self.queue:
            task_id = self.queue.add_task(url=url, output_path=out_path)

        if self.on_task_added:
            try:
                self.on_task_added(task_id, clean_payload)
            except Exception:
                pass

        self._write_json(
            200,
            {
                "status": "ok",
                "taskId": task_id,
                "fileTypes": raw_ft,
                "exceptions": raw_ex,
                "fileTypePatterns": ft_pats,
                "exceptionPatterns": ex_pats,
            },
        )

    def log_message(self, format: str, *args: Any) -> None:
        pass


class LocalDownloadServer:
    """Hardened multi-threaded loopback IPC server on `127.0.0.1`."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 19900,
        queue: Optional[DownloadQueue] = None,
        on_task_added: Optional[Callable[[str, dict], None]] = None,
        on_shutdown_requested: Optional[Callable[[], None]] = None,
    ):
        self.host = host
        self.port = port
        self.queue = queue
        self.on_task_added = on_task_added
        self.on_shutdown_requested = on_shutdown_requested
        self.server: Optional[_BoundedThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.bind_error: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return bool(self.server is not None and (self.thread is None or self.thread.is_alive()))

    def start(self) -> None:
        _on_task_cb = self.on_task_added
        _on_shutdown_cb = self.on_shutdown_requested

        class Handler(LocalServerHandler):
            queue = self.queue
            on_task_added = staticmethod(_on_task_cb) if _on_task_cb is not None else None
            on_shutdown_requested = staticmethod(_on_shutdown_cb) if _on_shutdown_cb is not None else None

        self.bind_error = None
        limiter = _TokenBucketLimiter(rate_per_sec=20.0, burst=30)
        try:
            self.server = _BoundedThreadingHTTPServer(
                (self.host, self.port),
                Handler,
                rate_limiter=limiter,
            )
        except OSError as exc:
            self.server = None
            self.thread = None
            self.bind_error = f"Port {self.port} is in use by another program"
            raise PortInUseError(self.port, exc) from exc

        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        srv = getattr(self, "server", None)
        th = getattr(self, "thread", None)
        self.server = None
        self.thread = None
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        if th is not None and th.is_alive():
            try:
                th.join(timeout=1.5)
            except Exception:
                pass
