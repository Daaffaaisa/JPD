"""Real-application E2E tests for PERBAIKAN B (Download later, Queued visual/contextual rules, and all Start entry points)."""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
import time
import tkinter as tk
from typing import Callable

from idm_gui.app import IDMGUIApp
from idm_gui.details_panel import build_details_snapshot
from idm_gui.dialogs import DownloadInfoDialog
from idm_gui.settings import settings
from idm_gui.theme import THEME, AmbientMeshEngine
from idm_scheduler.queue import TaskStatus

PAYLOAD_1MIB = (b"JPD-QUEUED-WORKFLOW-1MIB-TEST-BLOCK---\n" * 28000)[: 1024 * 1024]
assert len(PAYLOAD_1MIB) == 1024 * 1024
SHA_1MIB = hashlib.sha256(PAYLOAD_1MIB).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            buf = f.read(524288)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


class _QueuedServerState:
    def __init__(self, payload: bytes = PAYLOAD_1MIB):
        self.lock = threading.Lock()
        self.payload = payload
        self.chunk_size = 65536
        self.chunk_delay_s = 0.0
        self.active_get_connections = 0
        self.peak_get_connections = 0
        self.requested_paths: list[str] = []


def _start_queued_server(state: _QueuedServerState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(state.payload)))
            self.send_header("ETag", '"q-v1"')
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            with state.lock:
                state.requested_paths.append(self.path)
                state.active_get_connections += 1
                state.peak_get_connections = max(state.peak_get_connections, state.active_get_connections)
            try:
                data = state.payload
                start = 0
                end = len(data) - 1
                use_206 = False
                if rng and rng.startswith("bytes="):
                    spec = rng.split("=", 1)[1].split(",")[0].strip()
                    sp, ep = spec.split("-", 1)
                    start = int(sp) if sp else 0
                    end = min(int(ep) if ep else len(data) - 1, len(data) - 1)
                    if 0 <= start <= end < len(data):
                        use_206 = True
                view = memoryview(data)[start : end + 1] if use_206 else memoryview(data)
                self.send_response(206 if use_206 else 200)
                self.send_header("Accept-Ranges", "bytes")
                if use_206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                self.send_header("Content-Length", str(len(view)))
                self.end_headers()
                pos = 0
                while pos < len(view):
                    with state.lock:
                        step = min(state.chunk_size, len(view) - pos)
                        delay_s = state.chunk_delay_s
                    chunk = bytes(view[pos : pos + step])
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except Exception:
                        break
                    pos += len(chunk)
                    if delay_s > 0:
                        time.sleep(delay_s)
            finally:
                with state.lock:
                    state.active_get_connections = max(0, state.active_get_connections - 1)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th


def _create_app(tmp_dir: str, *, max_conns: int = 4, lang: str = "en"):
    settings.set_language(lang)
    settings.set_max_connections(max_conns)
    settings.set_show_complete_dialog(False)
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)
    dl_dir = os.path.join(tmp_dir, "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    for cat_key in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat_key, dl_dir)
    root = tk.Tk()
    root.geometry("1120x680+20+20")
    app = IDMGUIApp(root)
    app.apply_language(lang)
    root.deiconify()
    root.update()
    return root, app


def _destroy_app(root: tk.Tk, app: IDMGUIApp):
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


def test_b_e2e_download_later_persists_queued_visuals_and_never_autostarts(tmp_path):
    """(B.1 & B.4 & B.5) DownloadInfoDialog Later -> stays QUEUED, gray dot, speed '—', not Running, persists across restart, never auto-starts."""
    state = _QueuedServerState()
    srv, th = _start_queued_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
    later_url = f"http://127.0.0.1:{port}/deferred_pack.zip"
    try:
        app._show_download_info_for_url(later_url)
        dlg = None
        for child in app.root.winfo_children():
            if isinstance(child, tk.Toplevel) and hasattr(child, "_owner_dialog"):
                dlg = child._owner_dialog
                break
        if dlg is None:
            # Find DownloadInfoDialog instance bound to Later button
            import gc
            dlg = next(obj for obj in gc.get_objects() if isinstance(obj, DownloadInfoDialog))
        dlg._on_later()
        app._tick_ui()
        app.root.update()

        q_tasks = [t for t in app.queue.list_tasks() if t.url == later_url]
        assert len(q_tasks) == 1
        qt = q_tasks[0]
        assert qt.status == TaskStatus.QUEUED

        # Visual contract in EN & ID ("Queued" / "Antre", gray dot, speed "—", not Running in Transfer Strip)
        row_info = app.tree._extract_row_info(qt.task_id)
        assert row_info["kind"] == "queued"
        assert row_info["status_clean"] == "Queued"
        assert row_info["speed_str"] == "\u2014"
        assert app.stat_bar._running_count == 0
        assert app.stat_bar._queued_count == 1
        assert THEME["status_queued"] == "#aab5c7"

        app.apply_language("id")
        app._tick_ui()
        app.root.update()
        row_info_id = app.tree._extract_row_info(qt.task_id)
        assert row_info_id["kind"] == "queued"
        assert row_info_id["status_clean"] == "Antre"

        # Another download completing MUST NOT auto-start the Queued Download later task
        other_out = os.path.join(str(tmp_path), "Downloads", "other_done.bin")
        tid_other = app.queue.add_task(f"http://127.0.0.1:{port}/other_done.bin", other_out)
        app._run_task_thread(tid_other, parts=2)
        assert _pump_until(app, lambda: app.queue.get_task(tid_other).status == TaskStatus.COMPLETED, timeout_s=10.0)
        for _ in range(10):
            app.root.update()
            app._tick_ui()
            time.sleep(0.02)
        assert app.queue.get_task(qt.task_id).status == TaskStatus.QUEUED
        assert "/deferred_pack.zip" not in state.requested_paths

        # Persistence across restart: Queued stays QUEUED on reopen!
        app._persist_queue(force=True)
        saved_tid = qt.task_id
        _destroy_app(root, app)
        root, app = _create_app(str(tmp_path), max_conns=4, lang="en")
        app._tick_ui()
        app.root.update()
        reloaded = app.queue.get_task(saved_tid)
        assert reloaded is not None
        assert reloaded.status == TaskStatus.QUEUED
        assert "/deferred_pack.zip" not in state.requested_paths
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


def test_b_e2e_queued_all_entry_points_mixed_pause_and_start_all_queued(tmp_path):
    """(B.2, B.3, B.5) Verify Toolbar Start, Return, Double-Click, Right-Click Menu, DetailsPanel Start, Mixed Pause-only-Downloading, and Start All Queued concurrency cap."""
    state = _QueuedServerState()
    srv, th = _start_queued_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=2, lang="en")
    try:
        # Prepare 5 queued tasks for each of the 5 entry points
        entries = [
            ("toolbar", f"http://127.0.0.1:{port}/ep_toolbar.bin", str(tmp_path / "Downloads" / "ep_toolbar.bin")),
            ("enter", f"http://127.0.0.1:{port}/ep_enter.bin", str(tmp_path / "Downloads" / "ep_enter.bin")),
            ("dblclick", f"http://127.0.0.1:{port}/ep_dblclick.bin", str(tmp_path / "Downloads" / "ep_dblclick.bin")),
            ("ctx", f"http://127.0.0.1:{port}/ep_ctx.bin", str(tmp_path / "Downloads" / "ep_ctx.bin")),
            ("details", f"http://127.0.0.1:{port}/ep_details.bin", str(tmp_path / "Downloads" / "ep_details.bin")),
        ]
        tids = {}
        for key, url, outp in entries:
            tid = app.queue.add_task(url, outp)
            assert app.queue.get_task(tid).status == TaskStatus.QUEUED
            tids[key] = tid

        # Live active downloading task to test Mixed Downloading + Queued rule
        with state.lock:
            state.chunk_size = 16384
            state.chunk_delay_s = 0.02
        out_live = str(tmp_path / "Downloads" / "live_dl.bin")
        tid_live = app.queue.add_task(f"http://127.0.0.1:{port}/live_dl.bin", out_live)
        t_live = app.queue.get_task(tid_live)
        app._run_task_thread(tid_live, parts=1)
        assert _pump_until(app, lambda: t_live.status == TaskStatus.DOWNLOADING and t_live.bytes_downloaded > 0, timeout_s=8.0)

        app._tick_ui()
        app.root.update()

        # Queued-only selection NEVER shows Pause on Toolbar, DetailsPanel, or ContextMenu!
        app.tree.selection_set(tids["toolbar"])
        app._sync_contextual_toolbar()
        assert app.btn_toggle_pause_resume.cget("text") == "Start"
        det = build_details_snapshot(app, [app.queue.get_task(tids["toolbar"])], lang="en")
        assert det["primary_mode"] == "start"
        app._sync_context_menu_for_selection()
        assert "Start" in app.context_menu.entrycget(0, "label")
        assert app.context_menu.entrycget(0, "state") == "normal"
        assert app.context_menu.entrycget(1, "state") == "disabled"

        # Mixed Downloading + Queued -> Pause shown; clicking Pause pauses ONLY Downloading, leaves Queued as QUEUED!
        app.tree.selection_set([tid_live, tids["toolbar"]])
        app._sync_contextual_toolbar()
        assert app.btn_toggle_pause_resume.cget("text") == "Pause"
        app.btn_toggle_pause_resume.command()
        assert _pump_until(app, lambda: t_live.status == TaskStatus.PAUSED, timeout_s=5.0)
        assert app.queue.get_task(tids["toolbar"]).status == TaskStatus.QUEUED

        # Fast speed now for entry-point completion checks
        with state.lock:
            state.chunk_size = 262144
            state.chunk_delay_s = 0.0

        # 1) Start via Toolbar button
        app.tree.selection_set(tids["toolbar"])
        app._sync_contextual_toolbar()
        app.btn_toggle_pause_resume.command()
        assert _pump_until(app, lambda: app.queue.get_task(tids["toolbar"]).status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(entries[0][2]) == SHA_1MIB

        # 2) Start via Enter (<Return>)
        app.tree.selection_set(tids["enter"])
        app._sync_contextual_toolbar()
        app.tree.focus_set()
        app._on_shortcut_return()
        assert _pump_until(app, lambda: app.queue.get_task(tids["enter"]).status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(entries[1][2]) == SHA_1MIB

        # 3) Start via Double-Click
        app.tree.selection_set(tids["dblclick"])
        app._sync_contextual_toolbar()
        app.on_double_click_item(None)
        assert _pump_until(app, lambda: app.queue.get_task(tids["dblclick"]).status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(entries[2][2]) == SHA_1MIB

        # 4) Start via Context Menu
        app.tree.selection_set(tids["ctx"])
        app._sync_context_menu_for_selection()
        app.context_menu.invoke(0)
        assert _pump_until(app, lambda: app.queue.get_task(tids["ctx"]).status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(entries[3][2]) == SHA_1MIB

        # 5) Start via DetailsPanel primary Start button
        app.tree.selection_set(tids["details"])
        app._sync_contextual_toolbar(allow_animate=False)
        app.root.update()
        assert "primary" in app.details_panel.button_bounds
        app.details_panel._dispatch_button("primary")
        assert _pump_until(app, lambda: app.queue.get_task(tids["details"]).status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _sha256_file(entries[4][2]) == SHA_1MIB

        # 6) Downloads menu -> "Start All Queued" with 5 queued items caps simultaneous running tasks at 3 and completes all 5!
        with state.lock:
            state.chunk_size = 32768
            state.chunk_delay_s = 0.01
        batch_tids = []
        batch_paths = []
        for idx in range(5):
            bp = str(tmp_path / "Downloads" / f"batch_{idx}.bin")
            bt = app.queue.add_task(f"http://127.0.0.1:{port}/batch_{idx}.bin", bp)
            batch_tids.append(bt)
            batch_paths.append(bp)

        # Invoke "Start All Queued" from real Downloads cascade menu
        dl_menu_idx = app.menubar.index("Downloads")
        dl_menu = app.root.nametowidget(app.menubar.entrycget(dl_menu_idx, "menu"))
        start_all_idx = dl_menu.index("Start All Queued")
        dl_menu.invoke(start_all_idx)

        running_now = sum(1 for bt in batch_tids if app.queue.get_task(bt).status == TaskStatus.DOWNLOADING)
        queued_rem = sum(1 for bt in batch_tids if app.queue.get_task(bt).status == TaskStatus.QUEUED)
        assert running_now == 3
        assert queued_rem == 2

        with state.lock:
            state.chunk_size = 262144
            state.chunk_delay_s = 0.0
        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(bt).status == TaskStatus.COMPLETED for bt in batch_tids),
            timeout_s=20.0,
        )
        for bp in batch_paths:
            assert _sha256_file(bp) == SHA_1MIB
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)
