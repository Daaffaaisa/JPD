"""Real-application E2E & hostile-server tests for PERBAIKAN A (real-server Range/Resume diagnostics & Stream HD)."""
from __future__ import annotations

import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
import socket
import threading
import time
import tkinter as tk
from typing import Any, Callable

import pytest

from jpd_gui.app import JPDApp
from jpd_gui.settings import settings
from jpd_gui.theme import AmbientMeshEngine
from jpd_scheduler.queue import TaskStatus

PAYLOAD_4MIB = (b"JPD-HOSTILE-4MIB-BLOCK-0123456789ABCDEF\n" * 27000)[: 1024 * 1024] * 4
assert len(PAYLOAD_4MIB) == 4 * 1024 * 1024
SHA_4MIB = hashlib.sha256(PAYLOAD_4MIB).hexdigest()

PAYLOAD_4MIB_V2 = (b"JPD-HOSTILE-V2-CHANGED-9876543210FEDCBA\n" * 27000)[: 1024 * 1024] * 4
assert len(PAYLOAD_4MIB_V2) == 4 * 1024 * 1024
SHA_4MIB_V2 = hashlib.sha256(PAYLOAD_4MIB_V2).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _create_app(tmp_dir: str, *, max_conns: int = 8, lang: str = "en"):
    settings.set_language(lang)
    settings.set_max_connections(max_conns)
    settings.set_show_complete_dialog(False)
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)
    dl_dir = os.path.join(tmp_dir, "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    settings.set_category_path("Umum", dl_dir)
    root = tk.Tk()
    root.geometry("1120x680+20+20")
    app = JPDApp(root)
    app.apply_language(lang)
    root.deiconify()
    root.update()
    return root, app


def _destroy_app(root: tk.Tk, app: JPDApp):
    try:
        app.quit_app()
    except Exception:
        pass
    try:
        if root.winfo_exists():
            root.destroy()
    except Exception:
        pass
    try:
        AmbientMeshEngine.get_shared().stop_animation()
        AmbientMeshEngine.get_shared().invalidate_caches()
    except Exception:
        pass


def _pump_until(app: JPDApp, pred: Callable[[], bool], timeout_s: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app.root.update()
            app._tick_ui()
        except tk.TclError:
            break
        if pred():
            return True
        time.sleep(0.015)
    try:
        app.root.update()
        app._tick_ui()
    except Exception:
        pass
    return bool(pred())


class _HostileServerState:
    def __init__(self, payload: bytes = PAYLOAD_4MIB):
        self.lock = threading.Lock()
        self.payload = payload
        self.etag: str | None = '"strong-v1"'
        self.last_modified: str | None = "Wed, 26 Nov 2026 10:00:00 GMT"
        self.send_accept_ranges_header: str | None = "bytes"  # None => OMIT header entirely!
        self.reject_weak_if_range_with_200 = False
        self.ignore_range_return_200 = False
        self.omit_content_length_in_head = False
        self.chunked_206_star = False
        self.lowercase_headers = False
        self.force_gzip_encoding = False
        self.content_disposition: str | None = None
        self.redirect_target: str | None = None
        self.expired_paths: dict[str, int] = {}
        self.edge_etags: dict[str, str] = {}
        self.head_error_code: int | None = None
        self.rate_limit_once_code: int | None = None
        self.rate_limit_retry_after: str = "0.1"
        self.force_416_once = False
        self.mid_drop_bytes_cap: int | None = None
        self.chunk_size = 65536
        self.chunk_delay_s = 0.0
        self.bytes_sent = 0
        self.requests_log: list[dict[str, Any]] = []


def _start_hostile_server(state: _HostileServerState):
    class HostileHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _force_drop(self):
            self.close_connection = True
            for fn in (
                lambda: self.wfile.close(),
                lambda: self.request.shutdown(socket.SHUT_RDWR),
                lambda: self.request.close(),
            ):
                try:
                    fn()
                except Exception:
                    pass

        def _common_headers(self, etag_override: str | None = None):
            k_ar = "accept-ranges" if state.lowercase_headers else "Accept-Ranges"
            k_et = "etag" if state.lowercase_headers else "ETag"
            k_lm = "last-modified" if state.lowercase_headers else "Last-Modified"
            with state.lock:
                ar_hdr = state.send_accept_ranges_header
                etag = etag_override if etag_override is not None else state.etag
                lm = state.last_modified
                cd = state.content_disposition
            if ar_hdr is not None:
                self.send_header(k_ar, ar_hdr)
            if etag:
                self.send_header(k_et, etag)
            if lm:
                self.send_header(k_lm, lm)
            if cd:
                self.send_header("content-disposition" if state.lowercase_headers else "Content-Disposition", cd)

        def do_HEAD(self):
            with state.lock:
                state.requests_log.append({"method": "HEAD", "path": self.path})
                exp_code = state.expired_paths.get(self.path)
                if exp_code:
                    self.send_response(exp_code)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if state.redirect_target and self.path == "/entry":
                    self.send_response(302)
                    self.send_header("Location", state.redirect_target)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if state.head_error_code:
                    self.send_response(state.head_error_code)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                data = state.payload
                edge_et = state.edge_etags.get(self.path)
                omit_cl = state.omit_content_length_in_head
            self.send_response(200)
            if not omit_cl:
                self.send_header("content-length" if state.lowercase_headers else "Content-Length", str(len(data)))
            self._common_headers(edge_et)
            self.end_headers()

        def do_GET(self):
            range_hdr = self.headers.get("Range")
            if_range_hdr = self.headers.get("If-Range")
            with state.lock:
                rec = {
                    "method": "GET",
                    "path": self.path,
                    "range": range_hdr,
                    "if_range": if_range_hdr,
                }
                state.requests_log.append(rec)

                exp_code = state.expired_paths.get(self.path)
                if exp_code:
                    rec["status"] = exp_code
                    self.send_response(exp_code)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if state.redirect_target and self.path == "/entry":
                    rec["status"] = 302
                    self.send_response(302)
                    self.send_header("Location", state.redirect_target)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if state.rate_limit_once_code is not None:
                    sc_rl = state.rate_limit_once_code
                    state.rate_limit_once_code = None
                    rec["status"] = sc_rl
                    self.send_response(sc_rl)
                    self.send_header("Retry-After", state.rate_limit_retry_after)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if state.force_416_once and range_hdr:
                    state.force_416_once = False
                    rec["status"] = 416
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(state.payload)}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                data = state.payload
                edge_et = state.edge_etags.get(self.path)
                cur_etag = edge_et if edge_et is not None else state.etag
                cur_lm = state.last_modified
                ar_hdr = state.send_accept_ranges_header
                reject_weak = state.reject_weak_if_range_with_200
                ign_range = state.ignore_range_return_200
                chunked_star = state.chunked_206_star
                force_gzip = state.force_gzip_encoding

            if force_gzip:
                gz = gzip.compress(data)
                rec["status"] = 200
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(gz)))
                self._common_headers(edge_et)
                self.end_headers()
                self.wfile.write(gz)
                self.wfile.flush()
                with state.lock:
                    state.bytes_sent += len(gz)
                return

            allow_range = (ar_hdr != "none") and (not ign_range)
            use_206 = False
            start = 0
            end = len(data) - 1
            if allow_range and range_hdr and range_hdr.startswith("bytes="):
                if_range_ok = True
                if if_range_hdr:
                    ir = if_range_hdr.strip()
                    if reject_weak and ir.lower().startswith("w/"):
                        if_range_ok = False
                    else:
                        if_range_ok = ir in (cur_etag or "", cur_lm or "")
                if if_range_ok:
                    spec = range_hdr.split("=", 1)[1].split(",")[0].strip()
                    s_p, e_p = spec.split("-", 1)
                    start = int(s_p) if s_p else 0
                    end = int(e_p) if e_p else len(data) - 1
                    end = min(end, len(data) - 1)
                    if 0 <= start <= end < len(data):
                        use_206 = True

            body_view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
            rec["status"] = 206 if use_206 else 200
            self.send_response(206 if use_206 else 200)
            k_cr = "content-range" if state.lowercase_headers else "Content-Range"
            k_cl = "content-length" if state.lowercase_headers else "Content-Length"

            if chunked_star:
                if use_206:
                    self.send_header(k_cr, f"bytes {start}-{end}/*")
                self.send_header("Transfer-Encoding", "chunked")
                self.close_connection = True
            else:
                if use_206:
                    self.send_header(k_cr, f"bytes {start}-{end}/{len(data)}")
                self.send_header(k_cl, str(len(body_view)))
            self._common_headers(edge_et)
            self.end_headers()

            pos = 0
            n = len(body_view)
            while pos < n:
                with state.lock:
                    if state.mid_drop_bytes_cap is not None and state.bytes_sent >= state.mid_drop_bytes_cap:
                        state.mid_drop_bytes_cap = None
                        self._force_drop()
                        return
                    step = min(state.chunk_size, n - pos)
                    delay_s = state.chunk_delay_s
                chunk = bytes(body_view[pos : pos + step])
                try:
                    if chunked_star:
                        self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
                    else:
                        self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    return
                with state.lock:
                    state.bytes_sent += len(chunk)
                pos += step
                if delay_s > 0:
                    time.sleep(delay_s)
            if chunked_star:
                try:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except Exception:
                    pass

        def log_message(self, format, *args):
            pass

    class QuietServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            pass

    srv = QuietServer(("127.0.0.1", 0), HostileHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th


def test_hostile_a_weak_etag_resumes_with_and_without_last_modified_and_flags_mismatch(tmp_path, caplog):
    """(a) Weak ETag W/"..." is NEVER sent in If-Range; resumes cleanly via Last-Modified or size, and diagnoses weak ETag mismatch."""
    caplog.set_level(logging.INFO, logger="jpd_core.engine")
    state = _HostileServerState(PAYLOAD_4MIB)
    state.etag = 'W/"weak-v1"'
    state.reject_weak_if_range_with_200 = True
    state.chunk_size = 32768
    state.chunk_delay_s = 0.012
    srv, th = _start_hostile_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        # Case 1: Weak ETag + Last-Modified -> uses Last-Modified (no W/ in If-Range) and resumes cleanly
        out1 = os.path.join(str(tmp_path), "weak1.bin")
        tid1 = app.queue.add_task(f"http://127.0.0.1:{port}/weak1.bin", out1)
        t1 = app.queue.get_task(tid1)
        app._run_task_thread(tid1, parts=4)
        assert _pump_until(app, lambda: t1.bytes_downloaded >= 512 * 1024, timeout_s=10.0)
        app.pause_task_by_id(tid1)
        assert _pump_until(app, lambda: t1.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
        app.resume_task_by_id(tid1)
        assert _pump_until(app, lambda: t1.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert _sha256_file(out1) == SHA_4MIB
        assert not any((r.get("if_range") or "").lower().startswith("w/") for r in state.requests_log)
        assert state.bytes_sent <= int(len(PAYLOAD_4MIB) * 1.05)
        assert "Resumed from " in (t1.resume_notice or "")
        assert "Resumed from " in app.lbl_resume_notice.cget("text")

        # Case 2: Weak ETag WITHOUT Last-Modified -> omits If-Range, validates size, resumes cleanly
        with state.lock:
            state.last_modified = None
            state.bytes_sent = 0
            state.chunk_size = 32768
            state.chunk_delay_s = 0.012
            state.requests_log.clear()
        out2 = os.path.join(str(tmp_path), "weak2.bin")
        tid2 = app.queue.add_task(f"http://127.0.0.1:{port}/weak2.bin", out2)
        t2 = app.queue.get_task(tid2)
        app._run_task_thread(tid2, parts=4)
        assert _pump_until(app, lambda: t2.bytes_downloaded >= 512 * 1024, timeout_s=10.0)
        app.pause_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
        app.resume_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert _sha256_file(out2) == SHA_4MIB
        assert all((r["if_range"] or "") == "" for r in state.requests_log if r["method"] == "GET")
        assert state.bytes_sent <= int(len(PAYLOAD_4MIB) * 1.05)
        assert any("Range=bytes=" in rec.message for rec in caplog.records)
        assert any("HTTP 206" in rec.message for rec in caplog.records)
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_hostile_b_expired_signed_url_reresolves_and_cdn_edge_etag_variance_resumes(tmp_path):
    """(b) Redirect/signed final_url expires (403) while paused -> tries final_url first, re-resolves entry URL to new edge with different ETag & matching LM/size -> RESUMES cleanly without restarting."""
    state = _HostileServerState(PAYLOAD_4MIB)
    state.redirect_target = "/cdn_node_a?sig=token1"
    state.edge_etags = {
        "/cdn_node_a?sig=token1": '"nodeA-111"',
        "/cdn_node_b?sig=token2": '"nodeB-999"',
    }
    state.chunk_size = 32768
    state.chunk_delay_s = 0.012
    srv, th = _start_hostile_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        out_path = os.path.join(str(tmp_path), "signed.bin")
        tid = app.queue.add_task(f"http://127.0.0.1:{port}/entry", out_path)
        task = app.queue.get_task(tid)
        app._run_task_thread(tid, parts=4)
        assert _pump_until(app, lambda: task.bytes_downloaded >= 768 * 1024, timeout_s=12.0)
        app.pause_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.PAUSED, timeout_s=5.0)
        assert task.final_url and "/cdn_node_a?sig=token1" in task.final_url

        # Expire token1 (403) and rotate /entry to edge node B with different ETag & identical Last-Modified/size
        with state.lock:
            state.expired_paths["/cdn_node_a?sig=token1"] = 403
            state.redirect_target = "/cdn_node_b?sig=token2"
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
            state.requests_log.clear()

        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert _sha256_file(out_path) == SHA_4MIB
        # Must have tried expired cached final_url first, then re-resolved /entry -> /cdn_node_b and resumed!
        paths_hit = [r["path"] for r in state.requests_log]
        assert any("/cdn_node_a?sig=token1" in p for p in paths_hit)
        assert any("/cdn_node_b?sig=token2" in p for p in paths_hit)
        assert state.bytes_sent <= int(len(PAYLOAD_4MIB) * 1.06)
        assert "Resumed from " in (task.resume_notice or "")

        # Verify persistent 403/410 on BOTH final_url and original URL reports exact signed URL expired diagnostic
        out_exp = os.path.join(str(tmp_path), "signed_dead.bin")
        with state.lock:
            state.expired_paths.clear()
            state.redirect_target = "/cdn_node_a?sig=token1"
            state.chunk_size = 32768
            state.chunk_delay_s = 0.012
        tid2 = app.queue.add_task(f"http://127.0.0.1:{port}/entry", out_exp)
        task2 = app.queue.get_task(tid2)
        app._run_task_thread(tid2, parts=4)
        assert _pump_until(app, lambda: task2.bytes_downloaded >= 512 * 1024, timeout_s=12.0)
        app.pause_task_by_id(tid2)
        assert _pump_until(app, lambda: task2.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.expired_paths["/cdn_node_a?sig=token1"] = 410
            state.expired_paths["/entry"] = 410
        app.resume_task_by_id(tid2)
        assert _pump_until(app, lambda: task2.status == TaskStatus.FAILED, timeout_s=10.0)
        assert "signed URL expired (403/410)" in (task2.resume_notice or "")
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_hostile_c_no_validators_omitted_accept_ranges_resumes_and_cl_change_restarts(tmp_path):
    """(c) Server sends NO ETag, NO Last-Modified, and OMITS Accept-Ranges on HEAD -> probes Range 0-0 & resumes cleanly; Content-Length change triggers exact diagnostic."""
    state = _HostileServerState(PAYLOAD_4MIB)
    state.etag = None
    state.last_modified = None
    state.send_accept_ranges_header = None  # Omitted completely!
    state.chunk_size = 32768
    state.chunk_delay_s = 0.012
    srv, th = _start_hostile_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        out_path = os.path.join(str(tmp_path), "noval.bin")
        tid = app.queue.add_task(f"http://127.0.0.1:{port}/noval.bin", out_path)
        task = app.queue.get_task(tid)
        app._run_task_thread(tid, parts=4)
        assert _pump_until(app, lambda: task.bytes_downloaded >= 768 * 1024, timeout_s=12.0)
        app.pause_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.PAUSED, timeout_s=5.0)
        assert task.resume_supported is True
        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert _sha256_file(out_path) == SHA_4MIB
        assert state.bytes_sent <= int(len(PAYLOAD_4MIB) * 1.05)

        # Mutating Content-Length while paused must report exact Content-Length changed diagnostic
        new_small = PAYLOAD_4MIB_V2[: 3 * 1024 * 1024]
        with state.lock:
            state.chunk_size = 32768
            state.chunk_delay_s = 0.012
        out2 = os.path.join(str(tmp_path), "noval_cl.bin")
        tid2 = app.queue.add_task(f"http://127.0.0.1:{port}/noval_cl.bin", out2)
        t2 = app.queue.get_task(tid2)
        app._run_task_thread(tid2, parts=4)
        assert _pump_until(app, lambda: t2.bytes_downloaded >= 512 * 1024, timeout_s=12.0)
        app.pause_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.payload = new_small
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
        app.resume_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert "Content-Length changed" in (t2.resume_notice or "")
        assert _sha256_file(out2) == hashlib.sha256(new_small).hexdigest()
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_hostile_d_and_f_200_override_416_retry_after_and_tooltip_reason(tmp_path, caplog):
    """(d & f) Server flipping to 200 on Resume, 416 invalid offset, and 503 Retry-After all recover and expose specific tooltip/status/log reason."""
    caplog.set_level(logging.INFO, logger="jpd_core.engine")
    state = _HostileServerState(PAYLOAD_4MIB)
    state.chunk_size = 32768
    state.chunk_delay_s = 0.012
    srv, th = _start_hostile_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        # (d) Server ignores Range and starts returning 200 upon Resume
        out_d = os.path.join(str(tmp_path), "flip200.bin")
        tid_d = app.queue.add_task(f"http://127.0.0.1:{port}/flip200.bin", out_d)
        td = app.queue.get_task(tid_d)
        app._run_task_thread(tid_d, parts=4)
        assert _pump_until(app, lambda: td.bytes_downloaded >= 512 * 1024, timeout_s=12.0)
        app.pause_task_by_id(tid_d)
        assert _pump_until(app, lambda: td.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.ignore_range_return_200 = True
            state.send_accept_ranges_header = None
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
        app.resume_task_by_id(tid_d)
        assert _pump_until(app, lambda: td.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert _sha256_file(out_d) == SHA_4MIB
        assert "server returned 200 instead of 206" in (td.resume_notice or "")
        assert "server returned 200 instead of 206" in app.lbl_resume_notice.cget("text")
        app._tick_ui()
        app.root.update()
        assert "server returned 200 instead of 206" in (app.tree._data[tid_d]["meta"].get("resume_notice") or "")
        # Also verify actual table hover tooltip renders diagnostic reason over row status badge
        app.tree._render_viewport()
        sb = app.tree._status_hover_bounds.get(tid_d)
        assert sb is not None
        ev = tk.Event()
        ev.x = (sb["x1"] + sb["x2"]) // 2
        ev.y = (sb["y1"] + sb["y2"]) // 2
        ev.x_root = 300
        ev.y_root = 300
        app.tree._on_mouse_move(ev)
        assert app.tree._url_tooltip_win is not None
        assert "server returned 200 instead of 206" in (app.tree._hover_tip_key or "")
        assert any("200" in rec.message for rec in caplog.records)

        # (f) 416 + mid-stream socket drop + 503 Retry-After all recover to exact SHA-256
        with state.lock:
            state.ignore_range_return_200 = False
            state.send_accept_ranges_header = "bytes"
            state.chunk_size = 32768
            state.chunk_delay_s = 0.012
            state.bytes_sent = 0
        out_f = os.path.join(str(tmp_path), "resilient.bin")
        tid_f = app.queue.add_task(f"http://127.0.0.1:{port}/resilient.bin", out_f)
        tf = app.queue.get_task(tid_f)
        app._run_task_thread(tid_f, parts=4)
        assert _pump_until(app, lambda: tf.bytes_downloaded >= 512 * 1024, timeout_s=12.0)
        app.pause_task_by_id(tid_f)
        assert _pump_until(app, lambda: tf.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.force_416_once = True
            state.rate_limit_once_code = 503
            state.rate_limit_retry_after = "0.1"
            state.mid_drop_bytes_cap = state.bytes_sent + 128 * 1024
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
        app.resume_task_by_id(tid_f)
        assert _pump_until(app, lambda: tf.status == TaskStatus.COMPLETED, timeout_s=20.0)
        assert _sha256_file(out_f) == SHA_4MIB
        assert "part file missing or invalid" in (tf.resume_notice or "")
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_hostile_e_quirks_chunked_star_case_cd_and_gzip_stream(tmp_path):
    """(e) HTTP quirks: Transfer-Encoding chunked + Content-Range /* + omitted CL/Accept-Ranges + lowercase headers + Content-Disposition + gzip Content-Encoding."""
    small_payload = PAYLOAD_4MIB[: 512 * 1024]
    small_sha = hashlib.sha256(small_payload).hexdigest()
    state = _HostileServerState(small_payload)
    state.send_accept_ranges_header = None
    state.omit_content_length_in_head = True
    state.chunked_206_star = True
    state.lowercase_headers = True
    state.content_disposition = "attachment; filename*=UTF-8''quirk%20payload.bin"
    state.chunk_size = 16384
    state.chunk_delay_s = 0.015
    srv, th = _start_hostile_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=1, lang="en")
    try:
        fname = app.engine.get_filename(f"http://127.0.0.1:{port}/download?id=99")
        assert fname == "quirk payload.bin"

        # Chunked unknown-total stream with omitted Accept-Ranges still supports single-stream Range resume!
        out_c = os.path.join(str(tmp_path), fname)
        tid = app.queue.add_task(f"http://127.0.0.1:{port}/download?id=99", out_c)
        task = app.queue.get_task(tid)
        app._run_task_thread(tid, parts=1)
        assert _pump_until(app, lambda: task.bytes_downloaded >= 96 * 1024, timeout_s=10.0)
        app.pause_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 65536
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert _sha256_file(out_c) == small_sha
        assert state.bytes_sent <= int(len(small_payload) * 1.1)

        # Dynamically gzipped response ignoring Accept-Encoding: identity still completes clean decompressed file
        with state.lock:
            state.chunked_206_star = False
            state.omit_content_length_in_head = False
            state.force_gzip_encoding = True
        out_gz = os.path.join(str(tmp_path), "gzipped.bin")
        tid_gz = app.queue.add_task(f"http://127.0.0.1:{port}/gzipped.bin", out_gz)
        t_gz = app.queue.get_task(tid_gz)
        app._run_task_thread(tid_gz, parts=1)
        assert _pump_until(app, lambda: t_gz.status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(out_gz) == small_sha
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_s3b_stream_hd_real_ytdlp_local_progressive_and_hls_resume(tmp_path, monkeypatch):
    """A.4 REAL un-stubbed yt-dlp Pause & Resume via JPDApp on local HTTP Range progressive MP4 and local HLS .m3u8 fragments."""
    import shutil as _shutil

    # This test serves synthetic random bytes for `.ts` segments to verify exact byte-count fragment
    # concatenation on resume; disable FFmpeg discovery so yt-dlp does not invoke FFmpegFixupM3u8 on
    # non-video random bytes when ffmpeg is installed on the host/CI runner.
    monkeypatch.setenv("JPD_FFMPEG_PATH", "none")
    _orig_which = _shutil.which
    monkeypatch.setattr(
        _shutil,
        "which",
        lambda cmd, *a, **kw: None if str(cmd or "").lower().startswith(("ffmpeg", "ffprobe", "avconv", "avprobe")) else _orig_which(cmd, *a, **kw),
    )
    mp4_payload = (b"\x00\x00\x00\x20ftypisom" + os.urandom(128 * 1024) * 8)  # ~1 MiB valid binary payload
    mp4_sha = hashlib.sha256(mp4_payload).hexdigest()
    hls_segs = [os.urandom(96 * 1024) for _ in range(8)]
    hls_total = sum(len(s) for s in hls_segs)
    hls_playlist = (
        "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:2\n#EXT-X-MEDIA-SEQUENCE:0\n"
        + "".join(f"#EXTINF:2.0,\nseg{i}.ts\n" for i in range(len(hls_segs)))
        + "#EXT-X-ENDLIST\n"
    ).encode("utf-8")

    lock = threading.Lock()
    reqs: list[tuple[str, str | None]] = []
    delay_holder = {"s": 0.015}

    class StreamHandler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_HEAD(self):
            if self.path == "/clip.mp4":
                self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(mp4_payload)))
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            with lock:
                reqs.append((self.path, rng))
                d_s = delay_holder["s"]
            if self.path == "/playlist.m3u8":
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(hls_playlist)))
                self.end_headers()
                self.wfile.write(hls_playlist)
                return
            if self.path.startswith("/seg") and self.path.endswith(".ts"):
                idx = int(self.path[4:-3])
                data = hls_segs[idx]
            elif self.path == "/clip.mp4":
                data = mp4_payload
            else:
                self.send_response(404)
                self.end_headers()
                return

            start = 0
            end = len(data) - 1
            use_206 = False
            if rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",")[0].strip()
                sp, ep = spec.split("-", 1)
                start = int(sp) if sp else 0
                end = int(ep) if ep else len(data) - 1
                end = min(end, len(data) - 1)
                if 0 <= start <= end < len(data):
                    use_206 = True
            view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
            self.send_response(206 if use_206 else 200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "video/mp4" if self.path == "/clip.mp4" else "video/mp2t")
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(len(view)))
            self.end_headers()
            pos = 0
            while pos < len(view):
                chunk = bytes(view[pos : pos + 32768])
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    return
                pos += len(chunk)
                if d_s > 0:
                    time.sleep(d_s)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), StreamHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        # 1) Progressive generic extractor with Pause -> .part preserved -> Range Resume
        out_mp4 = os.path.join(str(tmp_path), "Downloads", "prog_stream.mp4")
        tid_p = app.queue.add_task(f"http://127.0.0.1:{port}/clip.mp4", out_mp4)
        tp = app.queue.get_task(tid_p)
        tp.is_stream = True
        app._run_task_thread(tid_p, parts=4)
        assert _pump_until(app, lambda: tp.bytes_downloaded >= 128 * 1024, timeout_s=15.0)
        app.pause_task_by_id(tid_p)
        assert _pump_until(
            app,
            lambda: tp.status == TaskStatus.PAUSED and (tid_p not in app.active_threads or not app.active_threads[tid_p].is_alive()),
            timeout_s=8.0,
        )
        assert os.path.isfile(out_mp4 + ".part")

        with lock:
            delay_holder["s"] = 0.0
            reqs.clear()
        app.resume_task_by_id(tid_p)
        assert _pump_until(app, lambda: tp.status == TaskStatus.COMPLETED, timeout_s=20.0)
        assert tp.resume_supported is True
        assert "Resumed from " in (tp.resume_notice or "")
        assert _sha256_file(tp.output_path) == mp4_sha
        assert any(p == "/clip.mp4" and r and r != "bytes=0-" for p, r in reqs), f"Expected non-zero Range on yt-dlp progressive resume, got {reqs}"

        # 2) HLS .m3u8 multi-fragment Pause -> .part & .ytdl kept -> Resume skips already completed fragments
        with lock:
            delay_holder["s"] = 0.02
            reqs.clear()
        out_hls = os.path.join(str(tmp_path), "Downloads", "hls_stream.mp4")
        tid_h = app.queue.add_task(f"http://127.0.0.1:{port}/playlist.m3u8", out_hls)
        th_task = app.queue.get_task(tid_h)
        app._run_task_thread(tid_h, parts=4)
        assert _pump_until(app, lambda: th_task.bytes_downloaded >= 320 * 1024, timeout_s=15.0)
        app.pause_task_by_id(tid_h)
        assert _pump_until(
            app,
            lambda: th_task.status == TaskStatus.PAUSED and (tid_h not in app.active_threads or not app.active_threads[tid_h].is_alive()),
            timeout_s=8.0,
        )
        with lock:
            reqs_before = {p for p, _ in reqs if p.startswith("/seg")}
            delay_holder["s"] = 0.0
            reqs.clear()
        app.resume_task_by_id(tid_h)
        assert _pump_until(app, lambda: th_task.status == TaskStatus.COMPLETED, timeout_s=25.0)
        with lock:
            reqs_after = [p for p, _ in reqs if p.startswith("/seg")]
        assert th_task.resume_supported is True
        assert os.path.getsize(th_task.output_path) == hls_total
        assert len(reqs_after) < len(hls_segs), f"Expected HLS resume to skip completed segments; before={reqs_before}, after={reqs_after}"
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_probe_429_and_timeout_preserve_resume_supported_none(tmp_path):
    """429 rate-limit and socket-timeout probe failures fail cleanly with resume_supported=None (not False)."""
    mode_lock = threading.Lock()
    state = {"rate_limit": True, "gets_during_429": 0}
    timeout_stop = threading.Event()

    class ProbeFailHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            return

        def do_HEAD(self):
            if self.path == "/hang.bin":
                timeout_stop.wait(timeout=1.2)
                return
            with mode_lock:
                rl = state["rate_limit"]
            if rl:
                self.send_response(429)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"rl-recovered-v1"')
            self.send_header("Content-Length", str(len(PAYLOAD_4MIB)))
            self.end_headers()

        def do_GET(self):
            if self.path == "/hang.bin":
                timeout_stop.wait(timeout=1.2)
                return
            with mode_lock:
                rl = state["rate_limit"]
                if rl:
                    state["gets_during_429"] += 1
            if rl:
                self.send_response(429)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",")[0].strip()
                sp, ep = spec.split("-", 1)
                start = int(sp) if sp else 0
                end = int(ep) if ep else len(PAYLOAD_4MIB) - 1
                end = min(end, len(PAYLOAD_4MIB) - 1)
                view = memoryview(PAYLOAD_4MIB)[start : end + 1]
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"rl-recovered-v1"')
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(PAYLOAD_4MIB)}")
                self.send_header("Content-Length", str(len(view)))
                self.end_headers()
                self.wfile.write(view)
                return
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"rl-recovered-v1"')
            self.send_header("Content-Length", str(len(PAYLOAD_4MIB)))
            self.end_headers()
            self.wfile.write(PAYLOAD_4MIB)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), ProbeFailHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        out_rl = os.path.join(str(tmp_path), "Downloads", "rl_test.bin")
        tid = app.queue.add_task(f"http://127.0.0.1:{port}/rl.bin", out_rl)
        t = app.queue.get_task(tid)
        app._run_task_thread(tid, parts=4)
        assert _pump_until(app, lambda: t.status == TaskStatus.FAILED, timeout_s=12.0)
        assert t.resume_supported is None, f"429 probe failure must not store resume_supported=False, got {t.resume_supported!r}"
        assert "server has no Accept-Ranges" not in (t.probe_reason or "")
        assert "does not support resume" not in (t.resume_notice or "").lower()
        assert not os.path.exists(out_rl)

        # Recover once 429 clears and verify Retry completes cleanly
        with mode_lock:
            state["rate_limit"] = False
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: t.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert t.resume_supported is True
        assert _sha256_file(out_rl) == SHA_4MIB

        # Probe timeout (status_code=0) via engine.download directly with tight timeout
        out_hang = os.path.join(str(tmp_path), "Downloads", "hang_test.bin")
        hang_res = app.engine.download(
            f"http://127.0.0.1:{port}/hang.bin",
            out_hang,
            num_parts=4,
            timeout=(0.15, 0.25),
        )
        assert hang_res.success is False
        assert hang_res.resume_supported is None
        assert (hang_res.probe_reason or "") != "server has no Accept-Ranges"
        assert not os.path.exists(out_hang)
    finally:
        timeout_stop.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)
