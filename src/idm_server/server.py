import json
import os
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Any, Callable, Optional
import urllib.parse

from idm_core.security import (
    InvalidDownloadUrlError,
    UnsafePathError,
    detect_download_category,
    evaluate_filename_security,
    resolve_safe_output_path,
    sanitize_client_filename,
    validate_client_category,
    validate_download_url,
)
from idm_scheduler.queue import DownloadQueue


class LocalServerHandler(BaseHTTPRequestHandler):
    queue: Optional[DownloadQueue] = None
    on_task_added: Optional[Callable[[str, dict], None]] = None

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, Access-Control-Request-Private-Network")
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/ping":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            lang = "id"
            try:
                from idm_gui.settings import settings
                lang = settings.get_language()
            except Exception:
                pass
            data = {
                "status": "ok",
                "app": "Just Press Download (IDM Integration)",
                "version": "2.0.0",
                "language": lang,
            }
            self.wfile.write(json.dumps(data).encode("utf-8"))
            return

        if path == "/api/status":
            query = urllib.parse.parse_qs(parsed.query)
            task_id = query.get("taskId", [""])[0]
            if self.queue and task_id:
                task = self.queue.get_task(task_id)
                if task:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self._send_cors_headers()
                    self.end_headers()
                    data = {
                        "status": "ok",
                        "task": {
                            "id": task.task_id,
                            "url": task.url,
                            "status": task.status.value,
                            "bytesDownloaded": task.bytes_downloaded,
                            "totalBytes": task.total_bytes,
                            "error": task.error,
                        },
                    }
                    self.wfile.write(json.dumps(data).encode("utf-8"))
                    return

            self.send_response(404)
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"status": "error", "message": "Task not found"}).encode("utf-8"))
            return

        self.send_response(404)
        self._send_cors_headers()
        self.end_headers()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/download":
            content_len = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_len).decode("utf-8", errors="replace")
            try:
                payload = json.loads(body)
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}

            try:
                url = validate_download_url(payload.get("url"))
            except InvalidDownloadUrlError as exc:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(exc)}).encode("utf-8"))
                return

            # Never trust client-supplied 'folder'; validate category to canonical keys only (unknown -> 'Umum')
            raw_title = payload.get("title")
            raw_cat = payload.get("category")
            if raw_cat is not None and str(raw_cat).strip() != "":
                category = validate_client_category(raw_cat, default="Umum")
            else:
                category = detect_download_category(url, str(raw_title or ""))
            clean_title = sanitize_client_filename(raw_title, url=url, category=category)
            is_susp, sec_code, sec_params = evaluate_filename_security(clean_title)
            try:
                from idm_gui.settings import settings

                cat_dir = settings.get_category_path(category)
                out_path = resolve_safe_output_path(cat_dir, clean_title)
            except UnsafePathError as exc:
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self._send_cors_headers()
                self.end_headers()
                self.wfile.write(json.dumps({"status": "error", "message": str(exc)}).encode("utf-8"))
                return

            clean_payload = dict(payload)
            clean_payload.pop("folder", None)
            clean_payload["url"] = url
            clean_payload["category"] = category
            clean_payload["title"] = clean_title if raw_title else ""
            if is_susp:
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

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok", "taskId": task_id}).encode("utf-8"))
            return

        if path == "/api/settings":
            content_len = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_len).decode("utf-8")
            try:
                payload = json.loads(body)
            except Exception:
                payload = {}
            if "language" in payload:
                new_lang = payload["language"]
                try:
                    from idm_gui.settings import settings
                    settings.set_language(new_lang)
                except Exception:
                    pass
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self._send_cors_headers()
            self.end_headers()
            self.wfile.write(json.dumps({"status": "ok"}).encode("utf-8"))
            return

        self.send_response(404)
        self._send_cors_headers()
        self.end_headers()

    def log_message(self, format, *args):
        pass


class LocalDownloadServer:
    """Lightweight loopback server on 127.0.0.1 for browser extension IPC."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 19900,
        queue: Optional[DownloadQueue] = None,
        on_task_added: Optional[Callable[[str, dict], None]] = None,
    ):
        self.host = host
        self.port = port
        self.queue = queue
        self.on_task_added = on_task_added
        self.server: Optional[HTTPServer] = None
        self.thread: Optional[threading.Thread] = None

    def start(self):
        class Handler(LocalServerHandler):
            queue = self.queue
            on_task_added = self.on_task_added

        # Try designated port, or if in use, pick an available port
        try:
            self.server = HTTPServer((self.host, self.port), Handler)
        except OSError:
            # Fallback to dynamic port if 1001 is busy
            self.server = HTTPServer((self.host, 0), Handler)
            
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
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
