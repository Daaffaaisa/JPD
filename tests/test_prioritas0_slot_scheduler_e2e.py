import hashlib
import os
import socketserver
import threading
import time
import tkinter as tk
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import pytest

from idm_gui.app import IDMGUIApp
from idm_gui.i18n import tr
from idm_gui.settings import SettingsManager, settings
from idm_scheduler.queue import DownloadQueue, TaskStatus


class _QuietThreadingHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


def _make_slow_throttled_server(
    payload: bytes,
    *,
    probe_delay_s: float = 1.05,
    first_byte_delay_s: float = 1.05,
    chunk_size: int = 32768,
    chunk_delay_s: float = 0.06,
):
    """Local HTTP/1.1 Range server mimicking a slow real-world server.

    Measures server-side concurrency directly inside HTTP handlers (never UI status):
      - active_files: distinct URL paths currently in HEAD/probe or GET body transfer
      - active_body_files: distinct URL paths currently streaming GET payload bytes
      - peak_concurrent_files: max simultaneous distinct URL paths active on the server
      - peak_body_files: max simultaneous distinct URL paths streaming GET body bytes
    """
    lock = threading.Lock()
    stats = {
        "active_file_refs": {},      # path -> active handler count (probe + GET)
        "active_body_refs": {},      # path -> active GET body stream count
        "peak_concurrent_files": 0,
        "peak_body_files": 0,
        "total_head_requests": 0,
        "total_get_requests": 0,
        "timeline": [],
        "probe_delay_s": probe_delay_s,
        "first_byte_delay_s": first_byte_delay_s,
        "chunk_delay_s": chunk_delay_s,
    }

    def _enter(map_key: str, peak_key: str, path_key: str):
        with lock:
            d = stats[map_key]
            d[path_key] = d.get(path_key, 0) + 1
            cur_distinct = len(d)
            if cur_distinct > stats[peak_key]:
                stats[peak_key] = cur_distinct
            stats["timeline"].append((round(time.monotonic(), 3), peak_key, cur_distinct, list(d.keys())))

    def _exit(map_key: str, path_key: str):
        with lock:
            d = stats[map_key]
            rem = d.get(path_key, 0) - 1
            if rem <= 0:
                d.pop(path_key, None)
            else:
                d[path_key] = rem

    def _reset_peaks():
        with lock:
            stats["peak_concurrent_files"] = len(stats["active_file_refs"])
            stats["peak_body_files"] = len(stats["active_body_refs"])
            stats["timeline"].clear()

    class SlowRealNetHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_HEAD(self):
            path_key = self.path.split("?", 1)[0]
            with lock:
                stats["total_head_requests"] += 1
                p_delay = float(stats["probe_delay_s"])
            _enter("active_file_refs", "peak_concurrent_files", path_key)
            try:
                if p_delay > 0:
                    time.sleep(p_delay)
                self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("ETag", '"p0-slow-v1"')
                self.send_header("Connection", "close")
                self.end_headers()
            except Exception:
                pass
            finally:
                self.close_connection = True
                _exit("active_file_refs", path_key)

        def do_GET(self):
            path_key = self.path.split("?", 1)[0]
            rng = (self.headers.get("Range") or "").strip()
            is_probe_get = rng == "bytes=0-0"
            with lock:
                stats["total_get_requests"] += 1
                p_delay = float(stats["probe_delay_s"])
                fb_delay = float(stats["first_byte_delay_s"])
                c_delay = float(stats["chunk_delay_s"])

            _enter("active_file_refs", "peak_concurrent_files", path_key)
            if not is_probe_get:
                _enter("active_body_refs", "peak_body_files", path_key)
            try:
                if is_probe_get:
                    if p_delay > 0:
                        time.sleep(p_delay)
                elif fb_delay > 0:
                    time.sleep(fb_delay)

                start, end = 0, len(payload) - 1
                use_206 = False
                if rng.startswith("bytes="):
                    sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                    start = int(sp) if sp else 0
                    end = min(int(ep) if ep else len(payload) - 1, len(payload) - 1)
                    use_206 = 0 <= start <= end < len(payload)

                view = memoryview(payload)[start : end + 1] if use_206 else memoryview(payload)
                self.send_response(206 if use_206 else 200)
                self.send_header("Accept-Ranges", "bytes")
                if use_206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length", str(len(view)))
                self.send_header("ETag", '"p0-slow-v1"')
                self.send_header("Connection", "close")
                self.end_headers()

                if is_probe_get:
                    self.wfile.write(bytes(view))
                    self.wfile.flush()
                    return

                sent = 0
                while sent < len(view):
                    chunk = bytes(view[sent : sent + chunk_size])
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    sent += len(chunk)
                    if sent < len(view) and c_delay > 0:
                        time.sleep(c_delay)
            except Exception:
                pass
            finally:
                self.close_connection = True
                if not is_probe_get:
                    _exit("active_body_refs", path_key)
                _exit("active_file_refs", path_key)

    srv = _QuietThreadingHTTPServer(("127.0.0.1", 0), SlowRealNetHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, stats, _reset_peaks, lock


def _create_real_app(tmp_dir: str, *, max_conns: int = 1, lang: str = "en"):
    cfg_path = os.path.join(tmp_dir, "settings.json")
    dl_dir = os.path.join(tmp_dir, "downloads")
    os.makedirs(dl_dir, exist_ok=True)
    settings.config_path = cfg_path
    settings.data["language"] = lang
    settings.data["max_connections"] = max_conns
    settings.data["max_simultaneous_downloads"] = 3
    settings.data["show_complete_dialog"] = False
    settings.data["play_sound_on_complete"] = False
    settings.data["confirm_on_delete"] = False
    settings.data["reduced_motion"] = True
    for cat in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.data.setdefault("category_paths", {})[cat] = dl_dir
    settings._save()

    root = tk.Tk()
    root.geometry("1180x720+30+30")
    app = IDMGUIApp(root)
    app.apply_language(lang)
    root.update()
    return root, app, dl_dir


def _pump_until(app: IDMGUIApp, pred, timeout_s: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app._drain_main_callbacks()
            app._tick_ui()
            app.root.update()
            app._drain_main_callbacks()
        except Exception:
            pass
        if pred():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.timeout(120)
def test_p0_step1_repro_slow_network_7_queued_server_peak_never_exceeds_3(tmp_path):
    """Reproduces Prioritas 0 on a realistic slow server (1.05s probe + 1.05s first byte + throttled rate) with 7 Queued items.

    Measures peak concurrency strictly at the HTTP server (not UI status):
      A) Selecting all 7 Queued rows and clicking Start (start_selected / Space) must cap server peak_body_files <= 3.
      B) Importing / starting URLs whose HEAD probe takes >1s + clicking Start all must cap server peak_concurrent_files <= 3.
      C) Clicking toolbar 'Start all (7)' must cap server peak_body_files == 3, show live-updating 'Started 3 of 7, 4 waiting'
         status bar notice, and expose 'Waiting for a free slot' tooltip on waiting items until all 7 match SHA-256.
    """
    payload = os.urandom(192 * 1024)  # 192 KiB -> 6 chunks * 0.06s + 1.05s first byte = ~1.4s per file
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, stats, reset_peaks, _ = _make_slow_throttled_server(
        payload,
        probe_delay_s=1.05,
        first_byte_delay_s=1.05,
        chunk_size=32768,
        chunk_delay_s=0.06,
    )
    port = srv.server_address[1]
    root, app, dl_dir = _create_real_app(str(tmp_path), max_conns=1, lang="en")
    try:
        # --- Sub-case A: 7 Queued items -> Multi-selection (Ctrl+A) -> Toolbar Start ---
        tids_a = []
        for i in range(7):
            tid = app.queue.add_task(
                f"http://127.0.0.1:{port}/batch_a_{i}.bin",
                os.path.join(dl_dir, f"batch_a_{i}.bin"),
            )
            t = app.queue.get_task(tid)
            t.status = TaskStatus.QUEUED
            t.total_bytes = len(payload)
            t.resume_supported = True
            t.probed_at = time.time()
            tids_a.append(tid)
        app._tick_ui()
        root.update()
        app.tree.selection_set(tids_a)
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert app.btn_toggle_pause_resume.cget("text") == "Start"

        reset_peaks()
        app.btn_toggle_pause_resume.command()
        app._tick_ui()
        root.update()

        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in tids_a),
            timeout_s=40.0,
        )
        assert stats["peak_body_files"] <= 3, (
            f"Multi-select Start bypassed concurrency cap at server: peak_body_files={stats['peak_body_files']} (> 3)"
        )
        assert stats["peak_concurrent_files"] <= 3, (
            f"Multi-select Start exceeded server concurrency cap: peak_concurrent_files={stats['peak_concurrent_files']} (> 3)"
        )
        for i, tid in enumerate(tids_a):
            out_p = os.path.join(dl_dir, f"batch_a_{i}.bin")
            assert hashlib.sha256(open(out_p, "rb").read()).hexdigest() == expected_sha
        app.delete_completed(confirm=False)

        # --- Sub-case B: Slow 1.05s HEAD probe via start_download/import + Start all click during probe ---
        txt_list = tmp_path / "urls.txt"
        urls_b = [f"http://127.0.0.1:{port}/batch_b_{i}.bin" for i in range(7)]
        txt_list.write_text("\n".join(urls_b) + "\n", encoding="utf-8")

        reset_peaks()
        app.import_from_text_file(str(txt_list))
        time.sleep(0.15)  # Inside the 1.05s HEAD probe window on a real slow network!
        app._tick_ui()
        root.update()
        # Even if user also clicks Start all while probes are in flight, server concurrency must stay <= 3
        app.start_all_queued()

        tids_b = [t.task_id for t in app.queue.list_tasks()]
        assert len(tids_b) == 7
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in tids_b),
            timeout_s=45.0,
        )
        assert stats["peak_body_files"] <= 3, (
            f"Slow-probe import/Start all exceeded server body cap: peak_body_files={stats['peak_body_files']} (> 3)"
        )
        assert stats["peak_concurrent_files"] <= 3, (
            f"Slow-probe import/Start all exceeded server probe+body cap: peak_concurrent_files={stats['peak_concurrent_files']} (> 3)"
        )
        app.delete_completed(confirm=False)

        # --- Sub-case C: 7 unprobed Queued items -> Click 'Start all (7)' button -> live statusbar & waiting tooltip ---
        tids_c = []
        for i in range(7):
            tid = app.queue.add_task(
                f"http://127.0.0.1:{port}/batch_c_{i}.bin",
                os.path.join(dl_dir, f"batch_c_{i}.bin"),
            )
            t = app.queue.get_task(tid)
            t.status = TaskStatus.QUEUED
            # Unprobed (mimicking user clicking 'Download later' before slow probe returned!)
            t.resume_supported = None
            tids_c.append(tid)

        app.tree.selection_set(())
        app._tick_ui()
        root.update()
        assert app.btn_start_all_queued.cget("state") == "normal"
        assert "7" in app._start_all_full_label

        reset_peaks()
        app.btn_start_all_queued.command()
        app._tick_ui()
        root.update()

        # Immediate batch notice: "Started 3 of 7, 4 waiting"
        assert app._resume_notice_full_text == "Started 3 of 7, 4 waiting"

        # Waiting items (#4..#7) must show "Waiting for a free slot" on status hover tooltip
        app.tree._render_viewport()
        waiting_tid = tids_c[4]
        sb_wait = app.tree._status_hover_bounds.get(waiting_tid)
        assert sb_wait is not None
        ev_w = tk.Event()
        ev_w.x = (sb_wait["x1"] + sb_wait["x2"]) // 2
        ev_w.y = (sb_wait["y1"] + sb_wait["y2"]) // 2
        ev_w.x_root, ev_w.y_root = 320, 320
        app.tree._on_mouse_move(ev_w)
        assert "Waiting for a free slot" in (app.tree._hover_tip_key or "")

        seen_notices = {app._resume_notice_full_text}
        deadline_c = time.monotonic() + 45.0
        while time.monotonic() < deadline_c:
            app._tick_ui()
            root.update()
            if app._resume_notice_full_text:
                seen_notices.add(app._resume_notice_full_text)
            if all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in tids_c):
                break
            time.sleep(0.03)

        assert all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in tids_c)
        assert stats["peak_body_files"] == 3
        assert stats["peak_concurrent_files"] <= 3
        # Verify statusbar notice updated live as waiting queue decreased!
        assert any("waiting" in n and n != "Started 3 of 7, 4 waiting" for n in seen_notices), (
            f"Expected live waiting count updates in status bar, only saw: {seen_notices}"
        )
        for i, tid in enumerate(tids_c):
            out_p = os.path.join(dl_dir, f"batch_c_{i}.bin")
            assert hashlib.sha256(open(out_p, "rb").read()).hexdigest() == expected_sha
    finally:
        try:
            app.quit_app()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(120)
def test_p0_step3_menu_tray_mixed_statuses_and_single_manual_slot_accounting(tmp_path):
    """Verifies Resume All (menu & tray), mixed Failed+Paused+Queued batch, and single-item manual Start slot accounting."""
    payload = os.urandom(160 * 1024)
    srv, stats, reset_peaks, lock = _make_slow_throttled_server(
        payload,
        probe_delay_s=0.35,
        first_byte_delay_s=0.65,
        chunk_size=32768,
        chunk_delay_s=0.06,
    )
    port = srv.server_address[1]
    root, app, dl_dir = _create_real_app(str(tmp_path), max_conns=1, lang="en")
    try:
        # 1. Mixed 2 Failed + 3 Paused + 2 Queued via Tray 'Resume all' action -> capped at 3
        tids = []
        statuses = [
            TaskStatus.FAILED,
            TaskStatus.FAILED,
            TaskStatus.PAUSED,
            TaskStatus.PAUSED,
            TaskStatus.PAUSED,
            TaskStatus.QUEUED,
            TaskStatus.QUEUED,
        ]
        for i, st in enumerate(statuses):
            tid = app.queue.add_task(
                f"http://127.0.0.1:{port}/mix_{i}.bin",
                os.path.join(dl_dir, f"mix_{i}.bin"),
            )
            t = app.queue.get_task(tid)
            t.status = st
            if st == TaskStatus.FAILED:
                t.error = "Connection closed by server"
            t.total_bytes = len(payload)
            t.resume_supported = True
            t.probed_at = time.time()
            tids.append(tid)

        reset_peaks()
        # Invoke via same entry point wired to system tray "Resume all" & Downloads menu "Resume All"
        app.resume_all()
        app._tick_ui()
        root.update()

        assert app.get_reserved_slot_count() == 3
        assert app._resume_notice_full_text == "Started 3 of 7, 4 waiting"
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in tids),
            timeout_s=35.0,
        )
        assert stats["peak_body_files"] <= 3
        assert stats["peak_concurrent_files"] <= 3
        assert app.get_reserved_slot_count() == 0
        app.delete_completed(confirm=False)

        # 2. Single-item manual Start always allowed even when 3 slots full, AND counts toward occupied slots!
        with lock:
            stats["first_byte_delay_s"] = 2.4
            stats["chunk_delay_s"] = 0.45
        batch_tids = []
        for i in range(5):
            tid = app.queue.add_task(
                f"http://127.0.0.1:{port}/man_{i}.bin",
                os.path.join(dl_dir, f"man_{i}.bin"),
            )
            t = app.queue.get_task(tid)
            t.status = TaskStatus.QUEUED
            t.total_bytes = len(payload)
            t.resume_supported = False
            t.probed_at = time.time()
            batch_tids.append(tid)

        # Start all (5) -> 3 running (0,1,2), 2 waiting (3,4)
        app.start_all_queued()
        app._tick_ui()
        root.update()
        assert app.get_reserved_slot_count() == 3
        assert app.queue.get_task(batch_tids[3]).status == TaskStatus.QUEUED
        assert app.queue.get_task(batch_tids[4]).status == TaskStatus.QUEUED

        # User explicitly selects ONLY batch_tids[3] (1 item!) and clicks Start:
        # Single manual item is allowed immediately (4 active slots), while batch_tids[4] remains waiting!
        app.tree.selection_set((batch_tids[3],))
        app._sync_contextual_toolbar(allow_animate=False)
        app.start_selected()
        app._tick_ui()
        root.update()
        assert app.queue.get_task(batch_tids[3]).status == TaskStatus.DOWNLOADING
        assert app.get_reserved_slot_count() == 4
        assert app.queue.get_task(batch_tids[4]).status == TaskStatus.QUEUED

        # Pause 1 item (4 -> 3 occupied slots == cap 3): batch_tids[4] MUST STILL WAIT because 3 slots are occupied!
        app.pause_task_by_id(batch_tids[0])
        assert _pump_until(app, lambda: app.get_reserved_slot_count() == 3, timeout_s=3.5)
        assert app.queue.get_task(batch_tids[4]).status == TaskStatus.QUEUED

        # Pause a 2nd item (3 -> 2 occupied slots < cap 3): now 1 free slot opens -> batch_tids[4] auto-starts (2 -> 3)!
        app.pause_task_by_id(batch_tids[1])
        assert _pump_until(
            app,
            lambda: app.queue.get_task(batch_tids[4]).status == TaskStatus.DOWNLOADING,
            timeout_s=5.0,
        )
        assert app.get_reserved_slot_count() == 3

        # Mass Resume (>1 selected: batch_tids[0] & batch_tids[1]) while all 3 slots are full MUST queue for free slots!
        app.tree.selection_set((batch_tids[0], batch_tids[1]))
        app._sync_contextual_toolbar(allow_animate=False)
        app.resume_selected()
        app._tick_ui()
        root.update()
        assert app.queue.get_task(batch_tids[0]).status == TaskStatus.QUEUED
        assert app.queue.get_task(batch_tids[1]).status == TaskStatus.QUEUED
        assert app.is_waiting_for_slot(batch_tids[0]) is True
        assert app.is_waiting_for_slot(batch_tids[1]) is True
        assert app.get_reserved_slot_count() == 3

        # Explicit single-item Resume (1 Paused item) and Retry (1 Failed item) ALWAYS run immediately AND count in slots!
        tid_one_paused = app.queue.add_task(
            f"http://127.0.0.1:{port}/one_paused.bin",
            os.path.join(dl_dir, "one_paused.bin"),
        )
        tp1 = app.queue.get_task(tid_one_paused)
        tp1.status = TaskStatus.PAUSED
        tp1.total_bytes = len(payload)
        tp1.resume_supported = False
        tp1.probed_at = time.time()

        tid_one_failed = app.queue.add_task(
            f"http://127.0.0.1:{port}/one_failed.bin",
            os.path.join(dl_dir, "one_failed.bin"),
        )
        tf1 = app.queue.get_task(tid_one_failed)
        tf1.status = TaskStatus.FAILED
        tf1.error = "Connection reset"
        tf1.total_bytes = len(payload)
        tf1.resume_supported = False
        tf1.probed_at = time.time()
        app._tick_ui()
        root.update()

        app.tree.selection_set((tid_one_paused,))
        app._sync_contextual_toolbar(allow_animate=False)
        assert app.btn_toggle_pause_resume.cget("text") == "Resume"
        app.btn_toggle_pause_resume.command()
        app._tick_ui()
        root.update()
        assert tp1.status == TaskStatus.DOWNLOADING
        assert app.get_reserved_slot_count() == 4
        assert app.queue.get_task(batch_tids[0]).status == TaskStatus.QUEUED  # batch still waits!

        app.tree.selection_set((tid_one_failed,))
        app._sync_contextual_toolbar(allow_animate=False)
        assert app.btn_toggle_pause_resume.cget("text") == "Retry"
        app.btn_toggle_pause_resume.command()
        app._tick_ui()
        root.update()
        assert tf1.status == TaskStatus.DOWNLOADING
        assert app.get_reserved_slot_count() == 5
        assert app.queue.get_task(batch_tids[0]).status == TaskStatus.QUEUED  # batch still waits!

        # Speed up transfer so remaining active + queued items finish promptly -> slot count returns strictly to 0
        with lock:
            stats["first_byte_delay_s"] = 0.05
            stats["chunk_delay_s"] = 0.01
        all_check_ids = batch_tids + [tid_one_paused, tid_one_failed]
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in all_check_ids),
            timeout_s=35.0,
        )
        assert app.get_reserved_slot_count() == 0
    finally:
        try:
            app.quit_app()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(120)
def test_p0_step2_and_4_pause_cancel_remove_exception_and_stream_hd_zero_leak(tmp_path):
    """Verifies Pause, Remove/Cancel, uncaught worker exception, and Stream HD all reserve & release slots with zero leak."""
    payload = os.urandom(192 * 1024)
    srv, stats, reset_peaks, lock = _make_slow_throttled_server(
        payload,
        probe_delay_s=0.35,
        first_byte_delay_s=1.8,
        chunk_size=32768,
        chunk_delay_s=0.40,
    )
    port = srv.server_address[1]
    root, app, dl_dir = _create_real_app(str(tmp_path), max_conns=1, lang="en")
    try:
        # 1 Stream HD task + 5 HTTP tasks = 6 Queued tasks total
        tid_stream = app.queue.add_task(
            f"http://127.0.0.1:{port}/stream_video.mp4",
            os.path.join(dl_dir, "stream_video.mp4"),
        )
        t_stream = app.queue.get_task(tid_stream)
        t_stream.is_stream = True
        t_stream.status = TaskStatus.QUEUED

        http_tids = []
        for i in range(5):
            tid = app.queue.add_task(
                f"http://127.0.0.1:{port}/slot_{i}.bin",
                os.path.join(dl_dir, f"slot_{i}.bin"),
            )
            t = app.queue.get_task(tid)
            t.status = TaskStatus.QUEUED
            t.total_bytes = len(payload)
            t.resume_supported = True
            t.probed_at = time.time()
            http_tids.append(tid)

        reset_peaks()
        app.start_all_queued()
        app._tick_ui()
        root.update()

        # Stream HD + first 2 HTTP tasks occupy the 3 slots!
        assert app.get_reserved_slot_count() == 3
        assert t_stream.status == TaskStatus.DOWNLOADING
        assert app.queue.get_task(http_tids[0]).status == TaskStatus.DOWNLOADING
        assert app.queue.get_task(http_tids[1]).status == TaskStatus.DOWNLOADING
        assert app.queue.get_task(http_tids[2]).status == TaskStatus.QUEUED

        # Pause HTTP #0 -> frees slot -> HTTP #2 auto-starts!
        app.pause_task_by_id(http_tids[0])
        assert _pump_until(
            app,
            lambda: app.queue.get_task(http_tids[2]).status == TaskStatus.DOWNLOADING,
            timeout_s=5.0,
        )
        assert app.get_reserved_slot_count() == 3

        # Delete/Cancel HTTP #1 while running -> frees slot -> HTTP #3 auto-starts!
        app.delete_task_by_id(http_tids[1])
        assert _pump_until(
            app,
            lambda: app.queue.get_task(http_tids[3]).status == TaskStatus.DOWNLOADING,
            timeout_s=5.0,
        )
        assert app.get_reserved_slot_count() == 3

        # Simulate unexpected RuntimeError inside engine.download for HTTP #4 when it advances
        orig_dl = app.engine.download

        def crash_on_slot4(url, *a, **kw):
            if "slot_4.bin" in url:
                raise RuntimeError("synthetic boom in worker")
            return orig_dl(url, *a, **kw)

        with lock:
            stats["probe_delay_s"] = 0.02
            stats["first_byte_delay_s"] = 0.05
            stats["chunk_delay_s"] = 0.01

        with patch.object(app.engine, "download", side_effect=crash_on_slot4):
            assert _pump_until(
                app,
                lambda: (
                    t_stream.status == TaskStatus.COMPLETED
                    and app.queue.get_task(http_tids[2]).status == TaskStatus.COMPLETED
                    and app.queue.get_task(http_tids[3]).status == TaskStatus.COMPLETED
                    and app.queue.get_task(http_tids[4]).status == TaskStatus.FAILED
                ),
                timeout_s=40.0,
            )

        assert stats["peak_body_files"] <= 3
        assert stats["peak_concurrent_files"] <= 3
        # Paused (#0), Deleted (#1), Completed (stream, #2, #3), Crashed/Failed (#4) -> 0 leaked slots!
        assert app.get_reserved_slot_count() == 0
    finally:
        try:
            app.quit_app()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(120)
def test_p0_step5_settings_max_simultaneous_downloads_ui_persist_normalize_and_live_apply(tmp_path):
    """Verifies Settings -> Connection 'Max simultaneous downloads' (1..5, default 3) persistence, normalization, and immediate live apply."""
    # 1. Normalization contract
    assert SettingsManager.normalize_max_simultaneous_downloads(3) == (3, False)
    assert SettingsManager.normalize_max_simultaneous_downloads("5") == (5, False)
    assert SettingsManager.normalize_max_simultaneous_downloads(1) == (1, False)
    assert SettingsManager.normalize_max_simultaneous_downloads(0)[0] == 1
    assert SettingsManager.normalize_max_simultaneous_downloads(-5)[0] == 1
    assert SettingsManager.normalize_max_simultaneous_downloads(99)[0] == 5
    assert SettingsManager.normalize_max_simultaneous_downloads("invalid") == (3, True)
    assert SettingsManager.normalize_max_simultaneous_downloads(True) == (3, True)

    payload = os.urandom(192 * 1024)
    srv, stats, reset_peaks, _ = _make_slow_throttled_server(
        payload,
        probe_delay_s=0.2,
        first_byte_delay_s=1.1,
        chunk_size=32768,
        chunk_delay_s=0.08,
    )
    port = srv.server_address[1]
    root, app, dl_dir = _create_real_app(str(tmp_path), max_conns=1, lang="en")
    try:
        # 2. Open real Settings dialog -> Connection tab -> select "2" -> Save
        opt_dlg = app.open_options_dialog()
        root.update()
        assert opt_dlg is not None
        opt_dlg.select_tab("connection")
        opt_dlg.top.update()
        assert opt_dlg.simul_var.get() == "3"
        assert "BATCH AND AUTOMATIC STARTS" in opt_dlg.hdr_max_simul.winfo_children()[0].cget("text")
        assert "one item" in opt_dlg._simul_selector_tip.text.lower()
        opt_dlg.simul_selector.select("2")
        opt_dlg.top.update()
        opt_dlg.btn_save.command()
        root.update()

        assert settings.get_max_simultaneous_downloads() == 2
        reloaded = SettingsManager(config_path=settings.config_path)
        assert reloaded.get_max_simultaneous_downloads() == 2

        # 3. Queue 6 items and click Start all -> strictly 2 start ("Started 2 of 6, 4 waiting")
        tids = []
        for i in range(6):
            tid = app.queue.add_task(
                f"http://127.0.0.1:{port}/cfg_{i}.bin",
                os.path.join(dl_dir, f"cfg_{i}.bin"),
            )
            t = app.queue.get_task(tid)
            t.status = TaskStatus.QUEUED
            t.total_bytes = len(payload)
            t.resume_supported = True
            t.probed_at = time.time()
            tids.append(tid)

        reset_peaks()
        app.start_all_queued()
        app._tick_ui()
        root.update()
        assert app.get_reserved_slot_count() == 2
        assert app._resume_notice_full_text == "Started 2 of 6, 4 waiting"
        time.sleep(0.35)
        assert stats["peak_body_files"] <= 2

        # 4. Live apply: open Settings while 2 are running & 4 waiting -> raise to "4" -> Save -> immediately advances to 4!
        opt_dlg2 = app.open_options_dialog()
        root.update()
        assert opt_dlg2 is not None
        opt_dlg2.select_tab("connection")
        opt_dlg2.simul_selector.select("4")
        opt_dlg2.top.update()
        opt_dlg2.btn_save.command()
        root.update()

        assert settings.get_max_simultaneous_downloads() == 4
        assert app.get_reserved_slot_count() == 4
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in tids),
            timeout_s=40.0,
        )
        assert stats["peak_body_files"] <= 4
        assert stats["peak_concurrent_files"] <= 4
        assert app.get_reserved_slot_count() == 0
    finally:
        try:
            app.quit_app()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()



def test_a4_options_dialog_4_tabs_uniform_height_and_no_clipping_100_125_150_dpi(tmp_path, monkeypatch):
    """Verifies uniform height across all 4 Settings tabs and zero label clipping in EN/ID at 100%, 125%, and 150% DPI."""
    import idm_gui.dialogs as dialogs_mod
    import idm_gui.dialog_widgets as dw_mod
    from idm_gui.dialogs import OptionsDialog

    def _walk_labels(w: tk.Widget):
        out = [w] if isinstance(w, tk.Label) else []
        for ch in w.winfo_children():
            out.extend(_walk_labels(ch))
        return out

    root, app, _ = _create_real_app(str(tmp_path), max_conns=1, lang="en")
    tk_root = root
    try:
        cfg = str(tmp_path / "opts_dpi.json")
        sm = SettingsManager(config_path=cfg)
        for lang, expected_hdr, expected_tip_kw in (
            ("en", "MAX SIMULTANEOUS DOWNLOADS (BATCH AND AUTOMATIC STARTS)", "one item"),
            ("id", "MAKS. UNDUHAN BERSAMAAN (MULAI MASSAL DAN OTOMATIS)", "satu item"),
        ):
            settings.set_language(lang)
            sm.set_language(lang)
            for scale in (1.0, 1.25, 1.5):
                monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                dlg = OptionsDialog(tk_root, settings_manager=sm)
                dlg.top.update()
                try:
                    assert dlg.hdr_max_simul.winfo_children()[0].cget("text") == expected_hdr
                    assert expected_tip_kw in dlg._simul_selector_tip.text.lower()

                    tc_heights = set()
                    win_sizes = set()
                    for tkey in ("general", "file_types", "save_to", "connection"):
                        dlg.select_tab(tkey)
                        dlg.top.update_idletasks()
                        dlg.top.update()
                        tc_h = dlg.tab_content.winfo_height()
                        tc_x2 = dlg.tab_content.winfo_rootx() + dlg.tab_content.winfo_width()
                        tc_y2 = dlg.tab_content.winfo_rooty() + tc_h
                        fr = dlg._tab_frames[tkey]
                        assert fr.winfo_reqheight() <= tc_h, f"{lang}@{scale} {tkey} reqheight {fr.winfo_reqheight()} > {tc_h}"
                        tc_heights.add(tc_h)
                        win_sizes.add((dlg.top.winfo_width(), dlg.top.winfo_height()))

                        for lbl in _walk_labels(fr):
                            if not lbl.winfo_ismapped() or not lbl.cget("text"):
                                continue
                            assert lbl.winfo_reqwidth() <= lbl.winfo_width() + 2, f"H-clip {lang}@{scale} {tkey}: {lbl.cget('text')!r}"
                            assert lbl.winfo_reqheight() <= lbl.winfo_height() + 2, f"V-clip {lang}@{scale} {tkey}: {lbl.cget('text')!r}"
                            assert lbl.winfo_rootx() + lbl.winfo_width() <= tc_x2 + 2
                            assert lbl.winfo_rooty() + lbl.winfo_height() <= tc_y2 + 2

                    assert len(tc_heights) == 1, f"Non-uniform tab_content heights at {lang}@{scale}: {tc_heights}"
                    assert len(win_sizes) == 1, f"Window resized across tabs at {lang}@{scale}: {win_sizes}"
                finally:
                    dlg.top.destroy()
                    tk_root.update()
    finally:
        try:
            app.quit_app()
        except Exception:
            pass
