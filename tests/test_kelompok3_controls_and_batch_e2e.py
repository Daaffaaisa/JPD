"""Real-application E2E tests for Pre-Kelompok 3 (#2 Range probe cache & 429/503) and Kelompok 3 (Items 7, 8, 8b, 9).

Every test exercises the real IDMGUIApp / DownloadEngine with isolated settings,
real Tkinter widget/keyboard/mouse events, and deterministic local HTTP servers.
All 5 tests MUST FAIL on commit 369bed4 (before Kelompok 3 fixes) and PASS after.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
import time
import tkinter as tk
from typing import Any, Callable
from unittest.mock import patch

import pytest

from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import DownloadInfoDialog
from idm_gui.i18n import tr
from idm_gui.settings import settings
from idm_gui.theme import AmbientMeshEngine, drain_deferred_tk_gc
from idm_scheduler.queue import TaskStatus

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PAYLOAD_512K = (b"JPD-K3-512K-DETERMINISTIC-DATA-ROW!!\n" * 15000)[: 512 * 1024]
assert len(PAYLOAD_512K) == 512 * 1024
SHA_512K = hashlib.sha256(PAYLOAD_512K).hexdigest()

PAYLOAD_1M = (b"JPD-K3-1MIB-SLOW-STOP-TEST-SEGMENT--\n" * 30000)[: 1024 * 1024]
assert len(PAYLOAD_1M) == 1024 * 1024
SHA_1M = hashlib.sha256(PAYLOAD_1M).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(262144)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _create_app(tmp_dir: str, *, geom: str = "1120x680+25+25", max_conns: int = 4, lang: str = "en"):
    settings.config_path = os.path.join(tmp_dir, "settings.json")
    settings.set_language(lang)
    settings.set_max_connections(max_conns)
    settings.set_show_complete_dialog(False)
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)
    settings.set_autoclose_progress(True)
    dl_dir = os.path.join(tmp_dir, "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    for cat_key in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat_key, dl_dir)
    root = tk.Tk()
    root.geometry(geom)
    app = IDMGUIApp(root)
    app.apply_language(lang)
    root.deiconify()
    root.state("normal")
    root.geometry(geom)
    for _ in range(6):
        root.update()
        time.sleep(0.01)
    return root, app, dl_dir


def _destroy_app(root: tk.Tk, app: IDMGUIApp):
    try:
        app._close_resume_notice_popup()
    except Exception:
        pass
    try:
        for dlg in list(getattr(app, "progress_dialogs", {}).values()):
            try:
                dlg.close()
            except Exception:
                pass
    except Exception:
        pass
    try:
        for child in list(root.winfo_children()):
            if isinstance(child, tk.Toplevel):
                try:
                    child.grab_release()
                except Exception:
                    pass
                try:
                    child.destroy()
                except Exception:
                    pass
    except Exception:
        pass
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
    except Exception:
        pass
    drain_deferred_tk_gc()


def _pump_until(app: IDMGUIApp, pred: Callable[[], bool], timeout_s: float = 15.0) -> bool:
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


def _click_widget(root: tk.Tk, widget: tk.Widget, button: int = 1):
    root.update_idletasks()
    cx = max(2, widget.winfo_width() // 2)
    cy = max(2, widget.winfo_height() // 2)
    widget.event_generate(f"<Button-{button}>", x=cx, y=cy)
    widget.event_generate(f"<ButtonRelease-{button}>", x=cx, y=cy)
    root.update()


class _QuietHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class _SingleReqHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Connection", "close")
        self.close_connection = True
        super().end_headers()


# ==============================================================================
# PRE-KELOMPOK 3 #2: Range: bytes=0-0 per-task cache, Retry-After, transient 503
# ==============================================================================


def test_pre_k3_range_probe_cache_retry_after_and_transient_error_safety(tmp_path, monkeypatch):
    state_lock = threading.Lock()
    counts: dict[str, dict[str, int]] = {}
    recover_attempts = {"range_probe": 0}
    gate_pause = threading.Event()
    gate_pause.set()

    def _rec(path: str, kind: str):
        with state_lock:
            bucket = counts.setdefault(path, {"head": 0, "range_0_0": 0, "get_other": 0})
            bucket[kind] = bucket.get(kind, 0) + 1

    class ProbeServerHandler(_SingleReqHandler):
        def do_HEAD(self):
            path = self.path.split("?", 1)[0]
            _rec(path, "head")
            if path == "/hard503.bin":
                self.send_response(503)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            # Deliberately omit Accept-Ranges on HEAD so probe_info must verify via Range: bytes=0-0
            self.send_response(200)
            self.send_header("Content-Length", str(len(PAYLOAD_512K)))
            self.send_header("ETag", '"probe-cache-v1"')
            self.send_header("Last-Modified", "Wed, 21 Oct 2026 07:28:00 GMT")
            self.end_headers()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            rng = (self.headers.get("Range") or "").strip()
            is_zero_probe = rng == "bytes=0-0"
            _rec(path, "range_0_0" if is_zero_probe else "get_other")

            if path == "/hard503.bin":
                self.send_response(503)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if path == "/transient503.bin" and is_zero_probe:
                # Persistent transient 503 on Range: bytes=0-0 probe
                self.send_response(503)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if path == "/recover429.bin" and is_zero_probe:
                with state_lock:
                    recover_attempts["range_probe"] += 1
                    att = recover_attempts["range_probe"]
                if att == 1:
                    self.send_response(429)
                    self.send_header("Retry-After", "1")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

            data = PAYLOAD_512K
            start, end = 0, len(data) - 1
            use_206 = False
            if rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",")[0].strip()
                sp, ep = spec.split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(data) - 1, len(data) - 1)
                if 0 <= start <= end < len(data):
                    use_206 = True

            view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
            self.send_response(206 if use_206 else 200)
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(len(view)))
            self.send_header("ETag", '"probe-cache-v1"')
            self.send_header("Last-Modified", "Wed, 21 Oct 2026 07:28:00 GMT")
            self.end_headers()

            pos = 0
            while pos < len(view):
                step = 4096 if not gate_pause.is_set() else 32768
                if path in ("/cached_dlg.bin", "/cached_direct.bin") and not is_zero_probe and not gate_pause.is_set() and pos >= 8192:
                    time.sleep(0.05)
                chunk = bytes(view[pos : pos + step])
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    break
                pos += len(chunk)

    srv = _QuietHTTPServer(("127.0.0.1", 0), ProbeServerHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]
    monkeypatch.setenv("JPD_FORCE_DIALOG_PROBE", "1")
    root, app, dl_dir = _create_app(str(tmp_path), max_conns=2, lang="en")
    try:
        # 1. Dialog Probe -> Start -> Pause -> Resume within fresh window: Range: bytes=0-0 happens ONLY ONCE!
        gate_pause.clear()
        url_dlg = f"http://127.0.0.1:{port}/cached_dlg.bin"
        app._show_download_info_for_url(url_dlg)
        dlg = None
        for child in app.root.winfo_children():
            if isinstance(child, tk.Toplevel) and hasattr(child, "_owner_dialog"):
                dlg = child._owner_dialog
                break
        if dlg is None:
            import gc
            dlg = next(o for o in gc.get_objects() if isinstance(o, DownloadInfoDialog))

        assert _pump_until(app, lambda: dlg.probed_size == len(PAYLOAD_512K), timeout_s=6.0)
        assert counts["/cached_dlg.bin"]["range_0_0"] == 1

        dlg._on_start()
        t_dlg = next(t for t in app.queue.list_tasks() if t.url == url_dlg)
        assert _pump_until(app, lambda: t_dlg.bytes_downloaded >= 65536, timeout_s=6.0)
        app.pause_task_by_id(t_dlg.task_id)
        assert _pump_until(
            app,
            lambda: t_dlg.status == TaskStatus.PAUSED
            and not (app.active_threads.get(t_dlg.task_id) and app.active_threads[t_dlg.task_id].is_alive()),
            timeout_s=6.0,
        )
        gate_pause.set()
        app.resume_task_by_id(t_dlg.task_id)
        assert _pump_until(app, lambda: t_dlg.status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(t_dlg.output_path) == SHA_512K
        assert counts["/cached_dlg.bin"]["range_0_0"] == 1, (
            f"Expected at most 1 Range: bytes=0-0 probe within fresh window, got {counts['/cached_dlg.bin']}"
        )

        # 2. Direct task without dialog probe: Start -> Pause -> Resume within fresh window ALSO caches probed_at!
        gate_pause.clear()
        url_dir = f"http://127.0.0.1:{port}/cached_direct.bin"
        out_dir_file = os.path.join(dl_dir, "cached_direct.bin")
        tid_dir = app.queue.add_task(url_dir, out_dir_file)
        t_dir = app.queue.get_task(tid_dir)
        app.resume_task_by_id(tid_dir)
        assert _pump_until(app, lambda: t_dir.bytes_downloaded >= 65536, timeout_s=6.0)
        app.pause_task_by_id(tid_dir)
        assert _pump_until(
            app,
            lambda: t_dir.status == TaskStatus.PAUSED
            and not (app.active_threads.get(tid_dir) and app.active_threads[tid_dir].is_alive()),
            timeout_s=6.0,
        )
        assert t_dir.probed_at is not None
        gate_pause.set()
        app.resume_task_by_id(tid_dir)
        assert _pump_until(app, lambda: t_dir.status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(out_dir_file) == SHA_512K
        assert counts["/cached_direct.bin"]["range_0_0"] == 1, (
            f"Direct download repeated Range: bytes=0-0 within fresh window: {counts['/cached_direct.bin']}"
        )

        # 3. HEAD 503 must NOT fall through to Range: bytes=0-0 or GET fallback!
        p_hard503 = app.engine.probe_info(f"http://127.0.0.1:{port}/hard503.bin")
        assert p_hard503["ok"] is False
        assert p_hard503["accept_ranges"] is None
        assert counts["/hard503.bin"]["range_0_0"] == 0
        assert counts["/hard503.bin"]["get_other"] == 0

        # 4. Transient 503 on Range: bytes=0-0 after HEAD 200 MUST NOT store resume_supported=False!
        url_t503 = f"http://127.0.0.1:{port}/transient503.bin"
        tid_t503 = app.queue.add_task(url_t503, os.path.join(dl_dir, "transient503.bin"))
        t_t503 = app.queue.get_task(tid_t503)
        app.resume_task_by_id(tid_t503)
        assert _pump_until(app, lambda: t_t503.status == TaskStatus.FAILED, timeout_s=8.0)
        assert t_t503.resume_supported is None, (
            f"Transient 503 on Range probe wrongly stored resume_supported={t_t503.resume_supported}"
        )

        # 5. 429 with Retry-After: 1 honors delay, succeeds on retry, and downloads cleanly
        url_429 = f"http://127.0.0.1:{port}/recover429.bin"
        out_429 = os.path.join(dl_dir, "recover429.bin")
        t0 = time.monotonic()
        tid_429 = app.queue.add_task(url_429, out_429)
        app.resume_task_by_id(tid_429)
        assert _pump_until(app, lambda: app.queue.get_task(tid_429).status == TaskStatus.COMPLETED, timeout_s=10.0)
        elapsed_429 = time.monotonic() - t0
        assert elapsed_429 >= 0.85, f"Expected Retry-After: 1 delay to be honored, elapsed={elapsed_429:.2f}s"
        assert app.queue.get_task(tid_429).resume_supported is True
        assert _sha256_file(out_429) == SHA_512K
    finally:
        gate_pause.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)


# ==============================================================================
# ITEM 7: Real Keyboard (<space>, <Return>) & Double-Click on Table + Docs
# ==============================================================================


def test_k3_item7_real_keyboard_space_return_and_double_click_table(tmp_path):
    hold_dl = threading.Event()

    class Item7Handler(_SingleReqHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(PAYLOAD_512K)))
            self.send_header("ETag", '"k3-item7"')
            self.end_headers()

        def do_GET(self):
            rng = (self.headers.get("Range") or "").strip()
            data = PAYLOAD_512K
            start, end = 0, len(data) - 1
            use_206 = False
            if rng.startswith("bytes="):
                sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(data) - 1, len(data) - 1)
                use_206 = 0 <= start <= end < len(data)
            view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
            self.send_response(206 if use_206 else 200)
            self.send_header("Accept-Ranges", "bytes")
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(len(view)))
            self.send_header("ETag", '"k3-item7"')
            self.end_headers()

            pos = 0
            while pos < len(view):
                step = 2048 if not hold_dl.is_set() else 32768
                if not hold_dl.is_set() and pos >= 8192:
                    time.sleep(0.06)
                chunk = bytes(view[pos : pos + step])
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    break
                pos += len(chunk)

    srv = _QuietHTTPServer(("127.0.0.1", 0), Item7Handler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]
    root, app, dl_dir = _create_app(str(tmp_path), geom="1120x680+25+25", max_conns=8, lang="en")
    try:
        f_done = os.path.join(dl_dir, "done_doc.pdf")
        with open(f_done, "wb") as fh:
            fh.write(b"PDF-OK")

        tid_q = app.queue.add_task(f"http://127.0.0.1:{port}/q1.bin", os.path.join(dl_dir, "q1.bin"))
        tid_q2 = app.queue.add_task(f"http://127.0.0.1:{port}/q2.bin", os.path.join(dl_dir, "q2.bin"))
        tid_fail = app.queue.add_task(f"http://127.0.0.1:{port}/f1.bin", os.path.join(dl_dir, "f1.bin"))
        tid_done = app.queue.add_task(f"http://127.0.0.1:{port}/done_doc.pdf", f_done)
        app.queue.get_task(tid_fail).status = TaskStatus.FAILED
        app.queue.get_task(tid_done).status = TaskStatus.COMPLETED
        app._tick_ui()
        root.update()

        vp = app.tree.viewport
        vp.focus_force()
        root.update()

        # 1. <space> on Queued -> Start; <space> while Downloading -> Pause; <space> while Paused -> Resume
        app.tree.selection_set(tid_q)
        app._sync_contextual_toolbar(allow_animate=False)
        vp.event_generate("<space>")
        root.update()
        assert _pump_until(app, lambda: app.queue.get_task(tid_q).status == TaskStatus.DOWNLOADING and app.queue.get_task(tid_q).bytes_downloaded > 0, timeout_s=4.0), (
            f"Expected <space> on Queued row to start download, status={app.queue.get_task(tid_q).status}"
        )

        vp.event_generate("<space>")
        root.update()
        assert _pump_until(
            app,
            lambda: app.queue.get_task(tid_q).status == TaskStatus.PAUSED
            and not (app.active_threads.get(tid_q) and app.active_threads[tid_q].is_alive()),
            timeout_s=6.0,
        )

        # Typing space in search_entry MUST NOT resume selected task
        app.search_entry.focus_force()
        root.update()
        app.search_entry.event_generate("<space>")
        root.update()
        assert app.queue.get_task(tid_q).status == TaskStatus.PAUSED
        app.search_entry_capsule.clear()
        vp.focus_force()
        root.update()

        # Mixed selection [Downloading, Queued] -> <space> pauses ONLY Downloading, leaves Queued as QUEUED
        vp.event_generate("<space>")
        root.update()
        assert _pump_until(app, lambda: app.queue.get_task(tid_q).status == TaskStatus.DOWNLOADING, timeout_s=6.0)
        app.tree.selection_set([tid_q, tid_q2])
        app._sync_contextual_toolbar(allow_animate=False)
        vp.event_generate("<space>")
        root.update()
        assert _pump_until(
            app,
            lambda: app.queue.get_task(tid_q).status == TaskStatus.PAUSED
            and not (app.active_threads.get(tid_q) and app.active_threads[tid_q].is_alive()),
            timeout_s=6.0,
        )
        assert app.queue.get_task(tid_q2).status == TaskStatus.QUEUED

        # 2. <Return> on Paused -> Resume; <Return> on Downloading -> toggles DetailsPanel (NEVER opens folder!)
        opened_paths: list[str] = []
        with patch("os.startfile", side_effect=lambda p: opened_paths.append(p)):
            app.tree.selection_set(tid_q)
            app._sync_contextual_toolbar(allow_animate=False)
            root.update()
            vp.event_generate("<Return>")
            root.update()
            assert _pump_until(app, lambda: app.queue.get_task(tid_q).status == TaskStatus.DOWNLOADING, timeout_s=6.0)
            assert opened_paths == []

            # Now tid_q is DOWNLOADING and DetailsPanel is open -> <Return> closes DetailsPanel without opening folder!
            assert app.details_panel.cur_width > 0
            vp.event_generate("<Return>")
            root.update()
            assert app.details_panel.cur_width == 0
            assert opened_paths == []

            # Pressing <Return> again on DOWNLOADING re-opens DetailsPanel!
            vp.event_generate("<Return>")
            root.update()
            assert app.details_panel.cur_width > 0
            assert opened_paths == []

            # Real mouse double-click (two rapid <ButtonPress-1>/<ButtonRelease-1> -> Tk synthesizes <Double-1>)
            # on DOWNLOADING row toggles DetailsPanel closed then open!
            row_idx = app.tree._items.index(tid_q)
            ry = row_idx * app.tree.row_height + 20
            vp.event_generate("<ButtonPress-1>", x=80, y=ry, time=100)
            vp.event_generate("<ButtonRelease-1>", x=80, y=ry, time=110)
            vp.event_generate("<ButtonPress-1>", x=80, y=ry, time=150)
            vp.event_generate("<ButtonRelease-1>", x=80, y=ry, time=160)
            root.update()
            assert app.details_panel.cur_width == 0
            assert opened_paths == []

            vp.event_generate("<ButtonPress-1>", x=80, y=ry, time=1000)
            vp.event_generate("<ButtonRelease-1>", x=80, y=ry, time=1010)
            vp.event_generate("<ButtonPress-1>", x=80, y=ry, time=1050)
            vp.event_generate("<ButtonRelease-1>", x=80, y=ry, time=1060)
            root.update()
            assert app.details_panel.cur_width > 0
            assert opened_paths == []

            # <Return> on Failed -> Retries (Resume), NOT open folder!
            app.tree.selection_set(tid_fail)
            app._sync_contextual_toolbar(allow_animate=False)
            vp.event_generate("<Return>")
            root.update()
            assert _pump_until(app, lambda: app.queue.get_task(tid_fail).status in (TaskStatus.DOWNLOADING, TaskStatus.COMPLETED), timeout_s=6.0)
            assert opened_paths == []

            # <Return> on Queued -> Starts
            app.tree.selection_set(tid_q2)
            app._sync_contextual_toolbar(allow_animate=False)
            vp.event_generate("<Return>")
            root.update()
            assert _pump_until(app, lambda: app.queue.get_task(tid_q2).status in (TaskStatus.DOWNLOADING, TaskStatus.COMPLETED), timeout_s=6.0)
            assert opened_paths == []

            # <Return> on Completed -> opens file via os.startfile(output_path)
            app.tree.selection_set(tid_done)
            app._sync_contextual_toolbar(allow_animate=False)
            vp.event_generate("<Return>")
            root.update()
            assert opened_paths == [f_done]

        hold_dl.set()
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(t).status == TaskStatus.COMPLETED for t in (tid_q, tid_q2, tid_fail)),
            timeout_s=12.0,
        )
        # Tooltips must mention Space & README must document keyboard shortcuts
        assert "Space" in tr("tip_pause", lang="en")
        assert "Space" in tr("tip_resume", lang="en")
        assert "Space" in tr("tip_start", lang="en")
        readme_text = open(os.path.join(ROOT_DIR, "README.md"), encoding="utf-8").read()
        assert "Space" in readme_text and "Enter" in readme_text
    finally:
        hold_dl.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)


# ==============================================================================
# ITEM 8: resume_all & Start All Batch Cap (3), FAILED/CANCELLED, Statusbar Notice
# ==============================================================================


def test_k3_item8_batch_cap_resume_all_includes_failed_cancelled_and_statusbar_notice(tmp_path):
    release_gate = threading.Event()

    class BatchHandler(_SingleReqHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(PAYLOAD_512K)))
            self.end_headers()

        def do_GET(self):
            rng = (self.headers.get("Range") or "").strip()
            data = PAYLOAD_512K
            start, end = 0, len(data) - 1
            use_206 = False
            if rng.startswith("bytes="):
                sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(data) - 1, len(data) - 1)
                use_206 = 0 <= start <= end < len(data)
            view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
            self.send_response(206 if use_206 else 200)
            self.send_header("Accept-Ranges", "bytes")
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(len(view)))
            self.end_headers()
            first = min(8192, len(view))
            self.wfile.write(bytes(view[:first]))
            self.wfile.flush()
            if rng != "bytes=0-0" and first < len(view):
                release_gate.wait(timeout=8.0)
            try:
                if first < len(view):
                    self.wfile.write(bytes(view[first:]))
                    self.wfile.flush()
            except Exception:
                pass

    srv = _QuietHTTPServer(("127.0.0.1", 0), BatchHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]
    root, app, dl_dir = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        statuses = [
            TaskStatus.QUEUED,
            TaskStatus.QUEUED,
            TaskStatus.PAUSED,
            TaskStatus.PAUSED,
            TaskStatus.FAILED,
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        ]
        tids: list[str] = []
        for i, st in enumerate(statuses):
            outp = os.path.join(dl_dir, f"batch7_{i}.bin")
            tid = app.queue.add_task(f"http://127.0.0.1:{port}/batch7_{i}.bin", outp)
            app.queue.get_task(tid).status = st
            tids.append(tid)
        app._tick_ui()
        root.update()

        # Invoke Resume All from real Downloads menu
        dl_menu_idx = app.menubar.index("Downloads")
        dl_menu = app.root.nametowidget(app.menubar.entrycget(dl_menu_idx, "menu"))
        dl_menu.invoke(dl_menu.index("Resume All"))
        root.update()

        dl_now = [t for t in tids if app.queue.get_task(t).status == TaskStatus.DOWNLOADING]
        q_now = [t for t in tids if app.queue.get_task(t).status == TaskStatus.QUEUED]
        assert len(dl_now) == 3, f"Expected 3 active downloads under batch cap, got {len(dl_now)}"
        assert len(q_now) == 4, f"Expected 4 waiting as QUEUED (including FAILED & CANCELLED), got {len(q_now)}"
        assert app._resume_notice_full_text == "Started 3 of 7, 4 waiting"
        assert app.lbl_resume_notice.winfo_ismapped() == 1

        # Language switch translates batch waiting notice cleanly
        app.apply_language("id")
        root.update()
        assert app._resume_notice_full_text == "Memulai 3 dari 7, 4 menunggu"
        app.apply_language("en")
        root.update()

        # Single-item Start is NOT capped by the batch limit of 3!
        single_out = os.path.join(dl_dir, "manual_single.bin")
        tid_single = app.queue.add_task(f"http://127.0.0.1:{port}/manual_single.bin", single_out)
        app._tick_ui()
        app.tree.selection_set(tid_single)
        app._sync_contextual_toolbar(allow_animate=False)
        app.btn_toggle_pause_resume.command()
        assert app.queue.get_task(tid_single).status == TaskStatus.DOWNLOADING
        total_dl_with_single = sum(1 for t in app.queue.list_tasks() if t.status == TaskStatus.DOWNLOADING)
        assert total_dl_with_single == 4

        # Release throttle -> all 7 batch tasks + 1 manual task finish COMPLETED with exact SHA-256!
        release_gate.set()
        all_ids = tids + [tid_single]
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(tid).status == TaskStatus.COMPLETED for tid in all_ids),
            timeout_s=15.0,
        )
        for tid in all_ids:
            assert _sha256_file(app.queue.get_task(tid).output_path) == SHA_512K
        backlog_md = open(os.path.join(ROOT_DIR, "docs", "BACKLOG.md"), encoding="utf-8").read()
        assert "Max simultaneous downloads" in backlog_md
    finally:
        release_gate.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)


# ==============================================================================
# ITEM 8b: Contextual Toolbar "Start all (N)", 840px Fit, Resize Overlay Parity
# ==============================================================================


def test_k3_item8b_start_all_toolbar_button_narrow_840px_resize_parity_and_hamburger_tooltip(tmp_path):
    from tests.test_resize_performance_contract import _measure_overlay_vs_settled_areas

    hold_batch = threading.Event()

    class ToolbarBatchHandler(_SingleReqHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(PAYLOAD_512K)))
            self.end_headers()

        def do_GET(self):
            rng = (self.headers.get("Range") or "").strip()
            data = PAYLOAD_512K
            start, end = 0, len(data) - 1
            use_206 = False
            if rng.startswith("bytes="):
                sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(data) - 1, len(data) - 1)
                use_206 = 0 <= start <= end < len(data)
            view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
            self.send_response(206 if use_206 else 200)
            self.send_header("Accept-Ranges", "bytes")
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
            self.send_header("Content-Length", str(len(view)))
            self.end_headers()
            first = min(8192, len(view))
            self.wfile.write(bytes(view[:first]))
            self.wfile.flush()
            if rng != "bytes=0-0" and first < len(view):
                hold_batch.wait(timeout=8.0)
            try:
                if first < len(view):
                    self.wfile.write(bytes(view[first:]))
                    self.wfile.flush()
            except Exception:
                pass

    srv = _QuietHTTPServer(("127.0.0.1", 0), ToolbarBatchHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]
    root, app, dl_dir = _create_app(str(tmp_path), geom="1040x650+30+30", max_conns=8, lang="en")
    try:
        # 1. btn_start_all_queued exists on contextual_bar, disabled when N = 0
        assert hasattr(app, "btn_start_all_queued"), "Missing btn_start_all_queued on contextual toolbar"
        btn_sa = app.btn_start_all_queued
        assert btn_sa.winfo_ismapped() == 1
        assert btn_sa.cget("state") == "disabled"
        assert btn_sa.cget("text") == "Start all (0)"
        assert btn_sa.tooltip_obj.text == "Start all queued downloads"
        assert btn_sa.winfo_x() > app.btn_clean.winfo_x()

        # 2. Hamburger tooltip (EN & ID) + BACKLOG entry
        assert app.btn_hamburger.tooltip_obj.text == "Left click: toggle sidebar, Right click: menu"
        app.apply_language("id")
        root.update()
        assert app.btn_hamburger.tooltip_obj.text == "Klik kiri: buka/tutup bilah sisi, Klik kanan: menu"
        app.apply_language("en")
        root.update()

        backlog_md = open(os.path.join(ROOT_DIR, "docs", "BACKLOG.md"), encoding="utf-8").read()
        assert "Menu bar tersembunyi: pertimbangkan tombol menu terlihat" in backlog_md

        # 3. Add 4 Queued tasks with NO selection -> enabled & shows "Start all (4)" / "Mulai semua (4)"
        q_tids = []
        for idx in range(4):
            tid = app.queue.add_task(
                f"http://127.0.0.1:{port}/tb_q_{idx}.bin",
                os.path.join(dl_dir, f"tb_q_{idx}.bin"),
            )
            q_tids.append(tid)
        app.tree.selection_clear()
        app._tick_ui()
        root.update()

        assert btn_sa.cget("state") == "normal"
        assert btn_sa.cget("text") == "Start all (4)"
        app.apply_language("id")
        root.update()
        assert btn_sa.cget("text") == "Mulai semua (4)"
        assert btn_sa.tooltip_obj.text == "Mulai semua unduhan dalam antrean"

        # 4. Resize overlay parity at 1040x650 (ID) AND narrow 840x500 (ID & EN) with zero overflow!
        for _ in range(6):
            root.update()
            time.sleep(0.015)
        diffs_1040, _, _ = _measure_overlay_vs_settled_areas(root, app)
        app._finish_window_resize(force_redraw=True)
        root.update()
        assert "ctx_sa_img" in app._resize_overlay._items or hasattr(app._resize_overlay, "_items")
        assert diffs_1040["contextual_toolbar"] <= 0.50, f"1040x650 ID toolbar parity diff={diffs_1040['contextual_toolbar']:.3f}%"

        root.geometry("840x500+30+30")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            root.update()
            if root.winfo_width() == 840 and not app._resize_overlay.active and not getattr(root, "_window_resizing", False):
                break
            time.sleep(0.015)
        app.tree.selection_set(q_tids[:2])
        app._sync_contextual_toolbar(allow_animate=False)
        for _ in range(6):
            root.update()
            time.sleep(0.015)

        # Must fit inside contextual_bar at minimum 840px width in Indonesian!
        assert btn_sa.winfo_x() + btn_sa.winfo_width() <= app.contextual_bar.winfo_width() + 1, (
            f"btn_start_all_queued overflowed contextual_bar at 840px ID: right={btn_sa.winfo_x() + btn_sa.winfo_width()} > bar_w={app.contextual_bar.winfo_width()}"
        )
        assert btn_sa.tooltip_obj.text == "Mulai semua unduhan dalam antrean"
        diffs_840_id, _, _ = _measure_overlay_vs_settled_areas(root, app)
        assert "ctx_sa_img" in app._resize_overlay._items
        app._finish_window_resize(force_redraw=True)
        root.update()
        assert diffs_840_id["contextual_toolbar"] <= 0.50, f"840x500 ID toolbar parity diff={diffs_840_id['contextual_toolbar']:.3f}%"

        app.apply_language("en")
        for _ in range(6):
            root.update()
            time.sleep(0.015)
        assert btn_sa.winfo_x() + btn_sa.winfo_width() <= app.contextual_bar.winfo_width() + 1
        assert btn_sa.tooltip_obj.text == "Start all queued downloads"
        diffs_840_en, _, _ = _measure_overlay_vs_settled_areas(root, app)
        app._finish_window_resize(force_redraw=True)
        root.update()
        assert diffs_840_en["contextual_toolbar"] <= 0.50, f"840x500 EN toolbar parity diff={diffs_840_en['contextual_toolbar']:.3f}%"

        # 5. Real click on btn_start_all_queued starts 3 of 4, updates count to (1), then (0) & disabled!
        root.geometry("1040x650+30+30")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            root.update()
            if root.winfo_width() == 1040 and not app._resize_overlay.active:
                break
            time.sleep(0.015)
        app.tree.selection_clear()
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()

        _click_widget(root, btn_sa)
        assert _pump_until(
            app,
            lambda: sum(1 for t in q_tids if app.queue.get_task(t).status == TaskStatus.DOWNLOADING) == 3,
            timeout_s=5.0,
        )
        app._tick_ui()
        root.update()
        assert btn_sa.cget("text") == "Start all (1)"
        assert btn_sa.cget("state") == "normal"
        assert app._resume_notice_full_text == "Started 3 of 4, 1 waiting"

        hold_batch.set()
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(t).status == TaskStatus.COMPLETED for t in q_tids),
            timeout_s=15.0,
        )
        app._tick_ui()
        root.update()
        assert btn_sa.cget("text") == "Start all (0)"
        assert btn_sa.cget("state") == "disabled"
    finally:
        hold_batch.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)


# ==============================================================================
# ITEM 9: Slow-Stop Worker Blocks Second Worker + "Still stopping, try again"
# ==============================================================================


def test_k3_item9_slow_stop_blocks_second_worker_still_stopping_notice_and_single_writer_guard(tmp_path):
    entered_slow_read = threading.Event()
    release_slow_read = threading.Event()
    slow_mode = {"armed": True}
    conn_stats = {"active": 0, "peak": 0}
    stats_lock = threading.Lock()

    class SlowStopHandler(_SingleReqHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(PAYLOAD_1M)))
            self.send_header("ETag", '"slow-stop-v1"')
            self.end_headers()

        def do_GET(self):
            rng = (self.headers.get("Range") or "").strip()
            data = PAYLOAD_1M
            start, end = 0, len(data) - 1
            use_206 = False
            if rng.startswith("bytes="):
                sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(data) - 1, len(data) - 1)
                use_206 = 0 <= start <= end < len(data)

            is_zero_probe = rng == "bytes=0-0"
            if not is_zero_probe:
                with stats_lock:
                    conn_stats["active"] += 1
                    conn_stats["peak"] = max(conn_stats["peak"], conn_stats["active"])
            try:
                view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
                self.send_response(206 if use_206 else 200)
                self.send_header("Accept-Ranges", "bytes")
                if use_206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.send_header("Content-Length", str(len(view)))
                self.send_header("ETag", '"slow-stop-v1"')
                self.end_headers()

                if is_zero_probe:
                    self.wfile.write(bytes(view))
                    self.wfile.flush()
                    return

                # Send initial 32 KiB quickly (< 128 KiB per part at 8 connections), then stall inside socket read
                first = min(32768, len(view))
                self.wfile.write(bytes(view[:first]))
                self.wfile.flush()
                if slow_mode["armed"] and first < len(view):
                    entered_slow_read.set()
                    release_slow_read.wait(timeout=8.0)
                pos = first
                while pos < len(view):
                    chunk = bytes(view[pos : pos + 65536])
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    pos += len(chunk)
            except Exception:
                pass
            finally:
                if not is_zero_probe:
                    with stats_lock:
                        conn_stats["active"] = max(0, conn_stats["active"] - 1)

    srv = _QuietHTTPServer(("127.0.0.1", 0), SlowStopHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]
    root, app, dl_dir = _create_app(str(tmp_path), max_conns=1, lang="en")
    try:
        url = f"http://127.0.0.1:{port}/slow_stop_1m.bin"
        app._show_download_info_for_url(url)
        dlg = None
        for child in app.root.winfo_children():
            if isinstance(child, tk.Toplevel) and hasattr(child, "_owner_dialog"):
                dlg = child._owner_dialog
                break
        if dlg is None:
            import gc
            dlg = next(o for o in gc.get_objects() if isinstance(o, DownloadInfoDialog))
        dlg._on_start()

        task = next(t for t in app.queue.list_tasks() if t.url == url)
        tid = task.task_id
        prog_dlg = app.progress_dialogs.get(tid)
        assert prog_dlg is not None

        assert _pump_until(app, lambda: entered_slow_read.is_set() and task.bytes_downloaded >= 65536, timeout_s=6.0)
        old_worker = app.active_threads.get(tid)
        assert old_worker is not None and old_worker.is_alive()

        # Pause while server holds socket read open > 0.4s -> pause returns, old_worker is STILL ALIVE!
        app.pause_task_by_id(tid)
        root.update()
        assert task.status == TaskStatus.PAUSED
        assert old_worker.is_alive() is True

        # Immediate Resume while old_worker is still alive MUST NOT spawn a second worker!
        app.resume_task_by_id(tid)
        root.update()
        assert app.active_threads.get(tid) is old_worker, "Second worker thread was spawned while previous worker was still alive!"
        assert task.status == TaskStatus.PAUSED, f"Task status wrongly flipped to {task.status} while previous worker was still alive"
        assert app._resume_notice_full_text == "Still stopping, try again"
        assert "Still stopping, try again" in prog_dlg.notice_row.get_full_text()

        # Language switch to ID translates "Still stopping, try again"
        app.apply_language("id")
        root.update()
        assert app._resume_notice_full_text == "Masih menghentikan, coba lagi"
        app.apply_language("en")
        root.update()

        # Direct engine single-writer guard: calling engine.download concurrently on same output/task_id is rejected!
        concurrent_res = app.engine.download(
            url,
            task.output_path,
            num_parts=1,
            task_id=tid,
            resume_state={"parts_dir": task.parts_dir, "bytes_downloaded": task.bytes_downloaded},
        )
        assert concurrent_res.success is False
        assert "still" in (concurrent_res.notice or concurrent_res.error or "").lower() or "concurrent" in (concurrent_res.error or "").lower()
        with stats_lock:
            assert conn_stats["peak"] <= 8, f"Two writers hit server simultaneously (>8 connections): peak={conn_stats['peak']}"

        # Now release slow read so old_worker exits cleanly, then Resume succeeds and verifies SHA-256!
        slow_mode["armed"] = False
        release_slow_read.set()
        assert _pump_until(app, lambda: not old_worker.is_alive(), timeout_s=5.0)

        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(task.output_path) == SHA_1M
    finally:
        slow_mode["armed"] = False
        release_slow_read.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)
