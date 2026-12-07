"""Real-application E2E tests for Stage S3b Pause/Resume, Range/If-Range validation, persistence, and crash recovery.

Every E2E test uses a real JPDApp and a real local ThreadingHTTPServer (no stubbing DownloadEngine)
with payloads >= 30 MiB (32 MiB = 33,554,432 bytes) and verifies SHA-256 hashes, bytes sent, and live thread cleanup.
"""
from __future__ import annotations

import errno
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import random
import shutil
import socket
import sys
import threading
import time
import tkinter as tk
from types import SimpleNamespace

import pytest

from jpd_gui.app import JPDApp
from jpd_gui.details_panel import build_details_snapshot
from jpd_gui.settings import settings
from jpd_gui.theme import AmbientMeshEngine
from jpd_scheduler.queue import DownloadQueue, TaskStatus

PAYLOAD_32MIB = (b"JPD-S3B-32MIB-PATTERN-0123456789ABCDEF\n" * 27000)[: 1024 * 1024] * 32
assert len(PAYLOAD_32MIB) == 32 * 1024 * 1024
SHA256_V1 = hashlib.sha256(PAYLOAD_32MIB).hexdigest()

PAYLOAD_32MIB_V2 = (b"JPD-S3B-UPDATED-V2-9876543210FEDCBA---\n" * 27000)[: 1024 * 1024] * 32
assert len(PAYLOAD_32MIB_V2) == 32 * 1024 * 1024
SHA256_V2 = hashlib.sha256(PAYLOAD_32MIB_V2).hexdigest()


class _MutableHTTPState:
    def __init__(self, payload: bytes):
        self.lock = threading.Lock()
        self.payload = payload
        self.etag = '"v1-32mib"'
        self.last_modified = "Wed, 26 Nov 2026 10:00:00 GMT"
        self.accept_ranges = True
        self.chunk_delay_s = 0.0
        self.chunk_size = 65536
        self.bytes_sent = 0
        self.head_requests = 0
        self.get_requests = 0
        self.saw_if_range: list[tuple[str, str]] = []
        self.fail_after_total_bytes: int | None = None
        self.force_drop_connections = False
        self.alt_payloads: dict[str, tuple[bytes, str]] = {}

    def switch_version(self, new_payload: bytes, new_etag: str, new_lm: str):
        with self.lock:
            self.payload = new_payload
            self.etag = new_etag
            self.last_modified = new_lm


def _start_s3b_server(state: _MutableHTTPState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _resolve_target(self) -> tuple[bytes, str, str]:
            with state.lock:
                if self.path in state.alt_payloads:
                    p, et = state.alt_payloads[self.path]
                    return p, et, state.last_modified
                return state.payload, state.etag, state.last_modified

        def _force_close_socket(self):
            self.close_connection = True
            for fn in (
                lambda: self.wfile.close(),
                lambda: self.rfile.close(),
                lambda: self.request.shutdown(socket.SHUT_RDWR),
                lambda: self.request.close(),
            ):
                try:
                    fn()
                except Exception:
                    pass

        def do_HEAD(self):
            if self.path.startswith("/redirect"):
                self.send_response(302)
                self.send_header("Location", "/file_v1.bin")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            with state.lock:
                state.head_requests += 1
                if state.force_drop_connections:
                    self._force_close_socket()
                    return
                accept_r = state.accept_ranges
                lm = state.last_modified
            data, etag, lm = self._resolve_target()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            if accept_r:
                self.send_header("Accept-Ranges", "bytes")
            else:
                self.send_header("Accept-Ranges", "none")
            if etag:
                self.send_header("ETag", etag)
            if lm:
                self.send_header("Last-Modified", lm)
            self.end_headers()

        def do_GET(self):
            if self.path.startswith("/redirect"):
                self.send_response(302)
                self.send_header("Location", "/file_v1.bin")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            with state.lock:
                state.get_requests += 1
                if state.force_drop_connections:
                    self._force_close_socket()
                    return
                accept_r = state.accept_ranges
                delay_s = state.chunk_delay_s
                csize = state.chunk_size

            data, etag, lm = self._resolve_target()
            total = len(data)
            range_hdr = self.headers.get("Range")
            if_range_hdr = self.headers.get("If-Range")
            if range_hdr:
                with state.lock:
                    state.saw_if_range.append((range_hdr, if_range_hdr or ""))

            use_206 = False
            start = 0
            end = total - 1
            if accept_r and range_hdr and range_hdr.startswith("bytes="):
                if_range_ok = True
                if if_range_hdr:
                    if_range_ok = if_range_hdr.strip() in (etag, lm)
                if if_range_ok:
                    spec = range_hdr.split("=", 1)[1].split(",")[0].strip()
                    s_part, e_part = spec.split("-", 1)
                    start = int(s_part) if s_part else 0
                    end = int(e_part) if e_part else total - 1
                    end = min(end, total - 1)
                    if 0 <= start <= end < total:
                        use_206 = True

            body_view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
            if use_206:
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            else:
                self.send_response(200)
            self.send_header("Content-Length", str(len(body_view)))
            self.send_header("Accept-Ranges", "bytes" if accept_r else "none")
            if etag:
                self.send_header("ETag", etag)
            if lm:
                self.send_header("Last-Modified", lm)
            self.end_headers()

            pos = 0
            n = len(body_view)
            while pos < n:
                with state.lock:
                    if state.force_drop_connections:
                        self._force_close_socket()
                        return
                    fail_cap = state.fail_after_total_bytes
                    if fail_cap is not None and state.bytes_sent >= fail_cap:
                        state.force_drop_connections = True
                        self._force_close_socket()
                        return
                    delay_s = state.chunk_delay_s
                    csize = state.chunk_size
                step = min(csize, n - pos)
                chunk = bytes(body_view[pos : pos + step])
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    return
                with state.lock:
                    state.bytes_sent += len(chunk)
                pos += step
                if delay_s > 0:
                    time.sleep(delay_s)

        def log_message(self, format, *args):
            pass

    class QuietHTTPServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            pass

    srv = QuietHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th


def _create_app(tmp_dir: str, max_conns: int = 8, lang: str = "en") -> tuple[tk.Tk, JPDApp]:
    settings.set_language(lang)
    settings.set_max_connections(max_conns)
    settings.set_show_complete_dialog(False)
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)
    settings.set_category_path("Umum", tmp_dir)
    root = tk.Tk()
    root.geometry("1120x680+40+40")
    app = JPDApp(root)
    app.root.deiconify()
    app.root.update()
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


def _pump_until(app: JPDApp, pred, timeout_s: float = 20.0, step_s: float = 0.015) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app._drain_main_callbacks()
            app.root.update()
        except Exception:
            break
        if pred():
            # Drain any callbacks enqueued by a worker right before pred() became True
            try:
                app._drain_main_callbacks()
                app.root.update()
            except Exception:
                pass
            return True
        time.sleep(step_s)
    try:
        app._drain_main_callbacks()
        app.root.update()
    except Exception:
        pass
    return bool(pred())


def _dir_size(path: str) -> int:
    if not path or not os.path.isdir(path):
        return 0
    return sum(os.path.getsize(os.path.join(path, fn)) for fn in os.listdir(path) if os.path.isfile(os.path.join(path, fn)))


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(4 * 1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def test_s3b_e2e_pause_resume_saves_bytes_toolbar_table_and_details(tmp_path):
    """(a) 32 MiB: Pause via toolbar keeps .jpd_<task_id> parts, updates table/Details UI; Resume completes with SHA-256 match and <= 2% byte overhead."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    state.chunk_size = 32768
    state.chunk_delay_s = 0.008  # Slow enough to pause cleanly mid-transfer
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        url = f"http://127.0.0.1:{port}/redirect_payload"
        out_path = os.path.join(str(tmp_path), "video_32m.bin")
        tid = app.queue.add_task(url=url, output_path=out_path)
        task = app.queue.get_task(tid)
        assert task is not None

        app._run_task_thread(tid, parts=8)
        assert _pump_until(app, lambda: task.bytes_downloaded >= 3 * 1024 * 1024, timeout_s=15.0)

        # Select row in main table and click Toolbar Pause button
        app._tick_ui()
        app.tree.selection_set(tid)
        app._on_tree_select()
        app.root.update()
        assert app.btn_toggle_pause_resume.cget("text") == "Pause"

        app.btn_toggle_pause_resume.command()
        assert _pump_until(
            app,
            lambda: task.status == TaskStatus.PAUSED and (tid not in app.active_threads or not app.active_threads[tid].is_alive()),
            timeout_s=5.0,
        )
        app._tick_ui()
        app.root.update()

        # Verify parts persisted on disk (in configured temp_dir, or output folder when temp_dir is empty),
        # output not merged yet, and final_url redirect captured
        base_pdir = settings.get_temp_dir() or os.path.dirname(out_path)
        expected_pdir = os.path.join(base_pdir, f".jpd_{tid}")
        assert task.parts_dir == expected_pdir
        assert os.path.isdir(expected_pdir)
        saved_disk = _dir_size(expected_pdir)
        assert 0 < saved_disk < len(PAYLOAD_32MIB)
        assert task.bytes_downloaded == saved_disk
        assert task.final_url and task.final_url.endswith("/file_v1.bin")
        assert not os.path.exists(out_path)

        # Verify Table Row + DetailsPanel + Toolbar controls when Paused
        row_rec = app.tree._data[tid]
        assert "Paused" in row_rec["values"][1]
        assert row_rec["values"][3] == "\u2014"
        assert row_rec["meta"]["eta_text"] == ""
        assert row_rec["meta"]["pct"] > 0.0
        assert row_rec["meta"]["status_tag"] == "paused"
        if tid in app.tree._row_widgets:
            assert app.tree.viewport.itemcget(app.tree._row_widgets[tid]["prog_shim"], "state") == "hidden"

        assert app.btn_toggle_pause_resume.cget("text") == "Resume"
        det_snap = build_details_snapshot(app, [task], lang="en")
        assert det_snap["primary_mode"] == "resume"
        assert det_snap["speed_text"] == "\u2014"
        assert det_snap["time_left_text"] == "\u2014"
        assert "Paused" in det_snap["status_text"]

        # Unthrottle server & click Resume via Toolbar button (single Pause/Resume for strict <= 2% byte proof)
        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 262144
        app.btn_toggle_pause_resume.command()
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=20.0)

        assert os.path.isfile(out_path)
        assert os.path.getsize(out_path) == len(PAYLOAD_32MIB)
        actual_sha = _sha256_file(out_path)
        assert actual_sha == SHA256_V1
        assert not os.path.exists(expected_pdir)

        # Prove byte savings (<= 1.02x file size) and that If-Range header was sent on resume
        toolbar_bytes_sent = state.bytes_sent
        max_allowed = int(len(PAYLOAD_32MIB) * 1.02)
        assert toolbar_bytes_sent <= max_allowed, f"Sent too many bytes: {toolbar_bytes_sent} > {max_allowed}"
        assert any(ir for _rg, ir in state.saw_if_range), "Expected If-Range header during resume GETs"

        # Also exercise right-click Context Menu Pause & Resume on a live download (menu item 0=Resume, 1=Pause)
        with state.lock:
            state.chunk_delay_s = 0.008
            state.chunk_size = 32768
        out_ctx = os.path.join(str(tmp_path), "ctx_menu_check.bin")
        tid_ctx = app.queue.add_task(url=f"http://127.0.0.1:{port}/file_v1.bin", output_path=out_ctx)
        task_ctx = app.queue.get_task(tid_ctx)
        app._run_task_thread(tid_ctx, parts=4)
        assert _pump_until(app, lambda: task_ctx.bytes_downloaded >= 512 * 1024, timeout_s=10.0)
        app._tick_ui()
        app.tree.selection_set(tid_ctx)
        app._on_tree_select()
        app.context_menu.invoke(1)  # Pause
        assert _pump_until(app, lambda: task_ctx.status == TaskStatus.PAUSED, timeout_s=5.0)
        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 524288
        app.context_menu.invoke(0)  # Resume
        assert _pump_until(app, lambda: task_ctx.status == TaskStatus.COMPLETED, timeout_s=20.0)
        assert _sha256_file(out_ctx) == SHA256_V1
        print(
            f"\n[S3B-EVIDENCE-A] bytes_sent={toolbar_bytes_sent} file_size={len(PAYLOAD_32MIB)} "
            f"ratio={toolbar_bytes_sent / len(PAYLOAD_32MIB):.4f} sha256={actual_sha[:12]} sha_match={actual_sha == SHA256_V1} "
            f"active_workers={sum(1 for th_w in app.active_threads.values() if th_w.is_alive())}"
        )
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


@pytest.mark.parametrize("num_parts", [1, 8, 16])
def test_s3b_e2e_connection_variants_and_rapid_pause_resume_stress(tmp_path, num_parts):
    """(b) Connection variants (1, 8, 16) + rapid Pause/Resume (>=12 toggles, 0-300 ms), double-Pause, double-Resume -> valid SHA-256 & zero orphan threads."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    state.chunk_size = 32768
    state.chunk_delay_s = 0.014 if num_parts >= 8 else 0.008
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=num_parts, lang="en")
    rng = random.Random(300 + num_parts)
    try:
        out_path = os.path.join(str(tmp_path), f"stress_{num_parts}.bin")
        tid = app.queue.add_task(url=f"http://127.0.0.1:{port}/stress_{num_parts}.bin", output_path=out_path)
        task = app.queue.get_task(tid)
        assert task is not None

        app._run_task_thread(tid, parts=num_parts)

        # Perform >= 12 Pause/Resume cycles (0-300 ms) on 8 parts; 4 rapid cycles on 1 & 16 parts
        cycles = 12 if num_parts == 8 else 4
        executed_cycles = 0
        for idx in range(cycles):
            wait_run = rng.uniform(0.02, 0.14)
            end_w = time.perf_counter() + wait_run
            while time.perf_counter() < end_w:
                app.root.update()
                if task.status == TaskStatus.COMPLETED or app._task_phases.get(tid) == "merging":
                    break
                time.sleep(0.01)
            if task.status == TaskStatus.COMPLETED or app._task_phases.get(tid) == "merging":
                # Pause called during merging is safely ignored so merge completes without corruption
                app.pause_task_by_id(tid)
                break

            # Rapid double-Pause (idempotent)
            app.pause_task_by_id(tid)
            app.pause_task_by_id(tid)
            app.root.update()
            if task.status == TaskStatus.COMPLETED or app._task_phases.get(tid) == "merging":
                break
            assert task.status == TaskStatus.PAUSED
            executed_cycles += 1

            wait_pause = rng.uniform(0.0, 0.08)
            if wait_pause > 0:
                time.sleep(wait_pause)

            # Rapid double-Resume (must never launch duplicate workers)
            app.resume_task_by_id(tid)
            w_first = app.active_threads.get(tid)
            app.resume_task_by_id(tid)
            assert app.active_threads.get(tid) is w_first

        if num_parts == 8:
            assert executed_cycles >= 10, f"Only ran {executed_cycles} rapid cycles before completion"

        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 524288

        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=25.0)
        actual_sha = _sha256_file(out_path)
        assert actual_sha == SHA256_V1

        worker_th = app.active_threads.get(tid)
        if worker_th is not None:
            worker_th.join(timeout=2.0)
            assert not worker_th.is_alive()
        print(f"\n[S3B-EVIDENCE-B-{num_parts}] cycles={executed_cycles} bytes_sent={state.bytes_sent} file_size={len(PAYLOAD_32MIB)} sha_match={actual_sha == SHA256_V1} worker_alive={worker_th.is_alive() if worker_th else False}")
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_s3b_e2e_etag_change_between_pause_and_resume_restarts_cleanly(tmp_path):
    """(c) Server ETag/Last-Modified changes between Pause & Resume -> detects mismatch, clears old v1 parts, notifies UI, writes exact v2 SHA-256."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    state.chunk_size = 32768
    state.chunk_delay_s = 0.008
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        out_path = os.path.join(str(tmp_path), "mutated.bin")
        tid = app.queue.add_task(url=f"http://127.0.0.1:{port}/mutated.bin", output_path=out_path)
        task = app.queue.get_task(tid)
        app._run_task_thread(tid, parts=8)

        assert _pump_until(app, lambda: task.bytes_downloaded >= 2 * 1024 * 1024, timeout_s=15.0)
        app.pause_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: task.status == TaskStatus.PAUSED and (tid not in app.active_threads or not app.active_threads[tid].is_alive()),
            timeout_s=5.0,
        )

        # Mutate payload + ETag + Last-Modified on server while paused, and verify both HEAD=200 & If-Range protection
        state.switch_version(PAYLOAD_32MIB_V2, '"v2-32mib"', "Thu, 27 Nov 2026 12:00:00 GMT")
        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 524288

        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=20.0)
        app._tick_ui()
        app.root.update()

        assert app.lbl_resume_notice.winfo_ismapped()
        assert "File changed on server, restarting" in app.lbl_resume_notice.cget("text")
        actual_sha = _sha256_file(out_path)
        assert actual_sha == SHA256_V2
        print(f"\n[S3B-EVIDENCE-C] bytes_sent={state.bytes_sent} file_size={len(PAYLOAD_32MIB_V2)} sha_v2_match={actual_sha == SHA256_V2}")
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_s3b_e2e_no_range_server_restarts_with_notice_and_completes(tmp_path):
    """(d) Server without Accept-Ranges runs single stream; Pause + Resume restarts from 0 with notice and valid SHA-256."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    state.accept_ranges = False
    state.chunk_size = 65536
    state.chunk_delay_s = 0.008
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        out_path = os.path.join(str(tmp_path), "no_range.bin")
        tid = app.queue.add_task(url=f"http://127.0.0.1:{port}/no_range.bin", output_path=out_path)
        task = app.queue.get_task(tid)
        app._run_task_thread(tid, parts=8)

        assert _pump_until(app, lambda: task.bytes_downloaded >= 1024 * 1024, timeout_s=15.0)
        app.pause_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: task.status == TaskStatus.PAUSED and (tid not in app.active_threads or not app.active_threads[tid].is_alive()),
            timeout_s=5.0,
        )
        assert task.resume_supported is False

        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 524288
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=20.0)
        app._tick_ui()
        app.root.update()

        assert app.lbl_resume_notice.winfo_ismapped()
        assert "Server does not support resume, restarting" in app.lbl_resume_notice.cget("text")
        actual_sha = _sha256_file(out_path)
        assert actual_sha == SHA256_V1
        print(f"\n[S3B-EVIDENCE-D] bytes_sent={state.bytes_sent} file_size={len(PAYLOAD_32MIB)} sha_match={actual_sha == SHA256_V1}")
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_s3b_e2e_app_restart_and_crash_part_reconciliation(tmp_path):
    """(e) App destroyed mid-download restores PAUSED across JPDApp restart, AND hard crash oversized/undersized parts reconcile without corrupting SHA-256."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    state.chunk_size = 32768
    state.chunk_delay_s = 0.008
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    tasks_path = settings.get_tasks_filepath()

    # 1. Start download in App #1, quit mid-download, restart App #2
    root1, app1 = _create_app(str(tmp_path), max_conns=8, lang="en")
    out_path = os.path.join(str(tmp_path), "restart_crash.bin")
    tid = app1.queue.add_task(url=f"http://127.0.0.1:{port}/restart.bin", output_path=out_path)
    task1 = app1.queue.get_task(tid)
    app1._run_task_thread(tid, parts=8)
    assert _pump_until(app1, lambda: task1.bytes_downloaded >= 2 * 1024 * 1024, timeout_s=15.0)
    _destroy_app(root1, app1)

    assert os.path.isfile(tasks_path)
    root2 = tk.Tk()
    root2.geometry("1120x680+40+40")
    app2 = JPDApp(root2)
    try:
        app2.root.deiconify()
        app2._tick_ui()
        app2.root.update()

        task2 = app2.queue.get_task(tid)
        assert task2 is not None
        assert task2.status == TaskStatus.PAUSED
        assert task2.bytes_downloaded > 0
        assert not (tid in app2.active_threads and app2.active_threads[tid].is_alive())
        bytes_before_restart = state.bytes_sent

        # Simulate hard crash desync before App #3 reload:
        # part_0 longer than metadata (append garbage), part_1 shorter than metadata (truncate), part_2 missing
        _destroy_app(root2, app2)
        pdir = task2.parts_dir
        assert pdir and os.path.isdir(pdir)
        rec0 = int(task2.part_ranges[0]["downloaded"])
        rec1 = int(task2.part_ranges[1]["downloaded"])
        p0 = os.path.join(pdir, "part_0.tmp")
        p1 = os.path.join(pdir, "part_1.tmp")
        p2 = os.path.join(pdir, "part_2.tmp")
        with open(p0, "ab") as f:
            f.write(b"GARBAGE-CRASH-TAIL-" * 100)
        if os.path.exists(p1) and rec1 > 4096:
            with open(p1, "r+b") as f:
                f.truncate(rec1 // 2)
        if os.path.exists(p2):
            os.remove(p2)

        # Force stored tasks.json status back to DOWNLOADING as if process was hard-killed
        import json
        raw_t = json.loads(open(tasks_path, encoding="utf-8").read())
        raw_t["tasks"][0]["status"] = "DOWNLOADING"
        open(tasks_path, "w", encoding="utf-8").write(json.dumps(raw_t, indent=2))

        root3 = tk.Tk()
        root3.geometry("1120x680+40+40")
        app3 = JPDApp(root3)
        try:
            app3.root.deiconify()
            app3._tick_ui()
            app3.root.update()

            task3 = app3.queue.get_task(tid)
            assert task3 is not None
            assert task3.status == TaskStatus.PAUSED
            assert os.path.getsize(p0) == rec0
            if os.path.exists(p1):
                assert os.path.getsize(p1) <= rec1
            assert task3.part_ranges[2]["downloaded"] == 0

            with state.lock:
                state.chunk_delay_s = 0.0
                state.chunk_size = 524288
            app3.resume_task_by_id(tid)
            assert _pump_until(app3, lambda: task3.status == TaskStatus.COMPLETED, timeout_s=20.0)
            actual_sha = _sha256_file(out_path)
            assert actual_sha == SHA256_V1
            assert state.bytes_sent <= int(len(PAYLOAD_32MIB) * 1.15)
            print(f"\n[S3B-EVIDENCE-E] bytes_sent={state.bytes_sent} file_size={len(PAYLOAD_32MIB)} sha_match={actual_sha == SHA256_V1}")
        finally:
            _destroy_app(root3, app3)
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_s3b_e2e_cancel_and_remove_while_paused_plus_orphan_cleanup(tmp_path):
    """(f) Cancel and Remove while Paused remove parts and output cleanly; startup cleans orphan .jpd_<dead> while keeping valid Paused .jpd_<tid> and legacy .idm_parts_N."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    state.chunk_size = 32768
    state.chunk_delay_s = 0.008
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    root1, app1 = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        # 1. Task A: Pause -> Cancel via progress dialog
        out_a = os.path.join(str(tmp_path), "cancel_a.bin")
        tid_a = app1.queue.add_task(url=f"http://127.0.0.1:{port}/a.bin", output_path=out_a)
        app1._run_task_thread(tid_a, parts=4)
        assert _pump_until(app1, lambda: app1.queue.get_task(tid_a).bytes_downloaded > 100000, timeout_s=10.0)
        app1.pause_task_by_id(tid_a)
        assert _pump_until(app1, lambda: app1.queue.get_task(tid_a).status == TaskStatus.PAUSED, timeout_s=5.0)
        pdir_a = app1.queue.get_task(tid_a).parts_dir
        assert os.path.isdir(pdir_a)
        app1.delete_task_by_id(tid_a)
        assert app1.queue.get_task(tid_a) is None
        assert not os.path.exists(pdir_a)
        assert not os.path.exists(out_a)

        # 2. Task B: Pause -> Remove via toolbar Remove button
        out_b = os.path.join(str(tmp_path), "remove_b.bin")
        tid_b = app1.queue.add_task(url=f"http://127.0.0.1:{port}/b.bin", output_path=out_b)
        app1._run_task_thread(tid_b, parts=4)
        assert _pump_until(app1, lambda: app1.queue.get_task(tid_b).bytes_downloaded > 100000, timeout_s=10.0)
        app1.pause_task_by_id(tid_b)
        assert _pump_until(app1, lambda: app1.queue.get_task(tid_b).status == TaskStatus.PAUSED, timeout_s=5.0)
        pdir_b = app1.queue.get_task(tid_b).parts_dir
        app1._tick_ui()
        app1.tree.selection_set(tid_b)
        app1._on_tree_select()
        app1.btn_delete.command()
        assert app1.queue.get_task(tid_b) is None
        assert not os.path.exists(pdir_b)
        assert not os.path.exists(out_b)

        # 3. Task C stays Paused + Orphan .jpd_deadbeef + legacy .idm_parts_8
        out_c = os.path.join(str(tmp_path), "keep_c.bin")
        tid_c = app1.queue.add_task(url=f"http://127.0.0.1:{port}/c.bin", output_path=out_c)
        app1._run_task_thread(tid_c, parts=4)
        assert _pump_until(app1, lambda: app1.queue.get_task(tid_c).bytes_downloaded > 100000, timeout_s=10.0)
        app1.pause_task_by_id(tid_c)
        assert _pump_until(app1, lambda: app1.queue.get_task(tid_c).status == TaskStatus.PAUSED, timeout_s=5.0)
        pdir_c = app1.queue.get_task(tid_c).parts_dir
    finally:
        _destroy_app(root1, app1)

    orphan_dir = os.path.join(str(tmp_path), ".jpd_deadbeef")
    os.makedirs(orphan_dir, exist_ok=True)
    with open(os.path.join(orphan_dir, "part_0.tmp"), "wb") as f:
        f.write(b"stale")
    legacy_dir = os.path.join(str(tmp_path), "old_user.bin.idm_parts_8")
    os.makedirs(legacy_dir, exist_ok=True)
    with open(os.path.join(legacy_dir, "part_0.tmp"), "wb") as f:
        f.write(b"legacy-user-data")

    root2 = tk.Tk()
    root2.geometry("1120x680+40+40")
    app2 = JPDApp(root2)
    try:
        assert not os.path.exists(orphan_dir)
        assert os.path.isdir(pdir_c)
        assert os.path.isdir(legacy_dir)  # never auto-deletes unverified legacy .idm_parts_N

        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 524288
        app2.resume_task_by_id(tid_c)
        task_c = app2.queue.get_task(tid_c)
        assert _pump_until(app2, lambda: task_c.status == TaskStatus.COMPLETED, timeout_s=20.0)
        actual_sha = _sha256_file(out_c)
        assert actual_sha == SHA256_V1
        print(f"\n[S3B-EVIDENCE-F] bytes_sent={state.bytes_sent} file_size={len(PAYLOAD_32MIB)} sha_match={actual_sha == SHA256_V1}")
    finally:
        _destroy_app(root2, app2)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_s3b_e2e_network_drop_and_disk_full_preserve_parts_and_resume(tmp_path, monkeypatch):
    """(g) Network disconnect & disk full yield clear Failed state while preserving .jpd_<task_id> parts; Resume completes with SHA-256 match."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    state.chunk_size = 65536
    state.fail_after_total_bytes = 4 * 1024 * 1024
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        # Reduce retries on preset temporarily? Wait: uses preset ("high": 3 retries, 0.3s -> fast ~2.1s backoff)
        out_path = os.path.join(str(tmp_path), "resilient.bin")
        tid = app.queue.add_task(url=f"http://127.0.0.1:{port}/resilient.bin", output_path=out_path)
        task = app.queue.get_task(tid)
        app._run_task_thread(tid, parts=4)

        assert _pump_until(app, lambda: task.status == TaskStatus.FAILED, timeout_s=15.0)
        assert task.error
        pdir = task.parts_dir
        assert pdir and os.path.isdir(pdir)
        saved_after_drop = _dir_size(pdir)
        assert saved_after_drop > 0

        # Restore server, then simulate disk full on Resume before merging
        with state.lock:
            state.fail_after_total_bytes = None
            state.force_drop_connections = False
            state.chunk_size = 524288

        orig_disk_usage = shutil.disk_usage
        monkeypatch.setattr(
            shutil,
            "disk_usage",
            lambda _p: SimpleNamespace(total=100 * 1024 * 1024, used=99 * 1024 * 1024, free=1024),
        )
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.FAILED, timeout_s=10.0)
        assert task.error and "space" in task.error.lower()
        assert os.path.isdir(pdir)
        assert _dir_size(pdir) == saved_after_drop

        # Restore disk space -> Resume from Failed succeeds without losing previously downloaded MBs
        monkeypatch.setattr(shutil, "disk_usage", orig_disk_usage)
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=20.0)
        actual_sha = _sha256_file(out_path)
        assert actual_sha == SHA256_V1
        print(f"\n[S3B-EVIDENCE-G] bytes_sent={state.bytes_sent} file_size={len(PAYLOAD_32MIB)} sha_match={actual_sha == SHA256_V1}")
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_s3b_e2e_duplicate_output_filenames_do_not_collide(tmp_path):
    """(h) Two tasks with identical output filename ('same.bin') maintain distinct .jpd_<task_id> dirs and complete without collision or corruption."""
    state = _MutableHTTPState(PAYLOAD_32MIB)
    with state.lock:
        state.alt_payloads["/alt_v2.bin"] = (PAYLOAD_32MIB_V2, '"alt-v2"')
        state.chunk_size = 32768
        state.chunk_delay_s = 0.008
    srv, th = _start_s3b_server(state)
    port = srv.server_address[1]
    dir1 = tmp_path / "dir1"
    dir2 = tmp_path / "dir2"
    dir1.mkdir()
    dir2.mkdir()
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        # Both inside same folder AND identical filenames in separate folders never share part dirs
        same1 = str(dir1 / "same.bin")
        same2 = str(dir1 / "same.bin")
        same3 = str(dir2 / "same.bin")
        tid1 = app.queue.add_task(url=f"http://127.0.0.1:{port}/file_v1.bin", output_path=same1)
        tid2 = app.queue.add_task(url=f"http://127.0.0.1:{port}/alt_v2.bin", output_path=same3)

        # Also test two tasks literally sharing exact same path in same directory (.jpd_<tid1> vs .jpd_<tid_extra>)
        tid_same_dir = app.queue.add_task(url=f"http://127.0.0.1:{port}/alt_v2.bin", output_path=same2)
        app.pause_task_by_id(tid_same_dir)

        app._run_task_thread(tid1, parts=4)
        app._run_task_thread(tid2, parts=4)
        assert _pump_until(
            app,
            lambda: app.queue.get_task(tid1).bytes_downloaded > 1024 * 1024 and app.queue.get_task(tid2).bytes_downloaded > 1024 * 1024,
            timeout_s=15.0,
        )
        app.pause_task_by_id(tid1)
        app.pause_task_by_id(tid2)
        assert _pump_until(
            app,
            lambda: app.queue.get_task(tid1).status == TaskStatus.PAUSED and app.queue.get_task(tid2).status == TaskStatus.PAUSED,
            timeout_s=5.0,
        )

        p1 = app.queue.get_task(tid1).parts_dir
        p2 = app.queue.get_task(tid2).parts_dir
        p_same = app.engine.part_dir_for_task(same2, tid_same_dir)
        assert p1 != p_same
        assert p1 != p2
        assert os.path.basename(p1) == f".jpd_{tid1}"
        assert os.path.basename(p2) == f".jpd_{tid2}"

        with state.lock:
            state.chunk_delay_s = 0.0
            state.chunk_size = 524288
        app.resume_task_by_id(tid1)
        app.resume_task_by_id(tid2)
        assert _pump_until(
            app,
            lambda: app.queue.get_task(tid1).status == TaskStatus.COMPLETED and app.queue.get_task(tid2).status == TaskStatus.COMPLETED,
            timeout_s=25.0,
        )
        sha1 = _sha256_file(same1)
        sha3 = _sha256_file(same3)
        assert sha1 == SHA256_V1
        assert sha3 == SHA256_V2
        print(f"\n[S3B-EVIDENCE-H] bytes_sent={state.bytes_sent} file_size_sum={2*len(PAYLOAD_32MIB)} sha1_match={sha1 == SHA256_V1} sha3_match={sha3 == SHA256_V2}")
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


@pytest.mark.unit_stub
def test_s3b_stream_hd_resume_shows_restart_notice(tmp_path, monkeypatch):
    """E2E pair: test_s3b_stream_hd_real_ytdlp_local_progressive_and_hls_resume (stub fallback when Stream HD cannot resume)."""
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    captured_opts = []

    class FakeYDL:
        def __init__(self, opts):
            self.opts = opts
            captured_opts.append(dict(opts))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def prepare_filename(self, _info):
            return str(tmp_path / "stream_clip.mp4")

        def extract_info(self, url, download=True):
            out = str(tmp_path / "stream_clip.mp4")
            part = str(tmp_path / "stream_clip.mp4.part")
            with open(part, "wb") as pf:
                pf.write(b"PART-" * 100)
            for hook in self.opts.get("progress_hooks", []):
                hook({"status": "downloading", "downloaded_bytes": 512, "total_bytes": 1024, "speed": 256.0})
            if len(captured_opts) == 1:
                app.pause_task_by_id(tid)
                for hook in self.opts.get("progress_hooks", []):
                    hook({"status": "downloading", "downloaded_bytes": 512, "total_bytes": 1024, "speed": 256.0})
            if len(captured_opts) == 2:
                # Simulate expired / unresumable URL failing continuedl=True so fallback runs continuedl=False cleanly
                raise RuntimeError("HTTP Error 403: Forbidden")
            with open(out, "wb") as f:
                f.write(b"MP4-STREAM-DATA-" * 64)
            return {"id": "fake"}

    import yt_dlp
    from jpd_core.stream_fragment import run_fragment_self_test_once

    run_fragment_self_test_once()
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    try:
        out_path = str(tmp_path / "stream_clip.mp4")
        tid = app.queue.add_task(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", output_path=out_path)
        task = app.queue.get_task(tid)

        app._run_task_thread(tid, parts=4)
        # Wait until worker thread #1 has actually exited active_threads (not just status=PAUSED),
        # otherwise resume_task_by_id hits the single-writer "still stopping" guard.
        assert _pump_until(
            app,
            lambda: task.status == TaskStatus.PAUSED and tid not in app.active_threads,
            timeout_s=10.0,
        )
        assert task.is_stream is True
        # Partial .part kept on Pause (not deleted prematurely!)
        assert os.path.exists(str(tmp_path / "stream_clip.mp4.part"))

        app.resume_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: task.status == TaskStatus.COMPLETED and tid not in app.active_threads,
            timeout_s=10.0,
        )
        app._tick_ui()
        app.root.update()
        # First resume attempted continuedl=True, then honest fallback ran continuedl=False
        assert captured_opts[1]["continuedl"] is True
        assert captured_opts[1]["overwrites"] is False
        assert captured_opts[-1]["continuedl"] is False
        assert captured_opts[-1]["overwrites"] is True
        assert app.lbl_resume_notice.winfo_ismapped()
        assert "Stream HD source cannot resume, restarting" in app.lbl_resume_notice.cget("text")
    finally:
        _destroy_app(root, app)
