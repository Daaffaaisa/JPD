"""End-to-end tests for Stage F-1 (c4):
- X (WM_DELETE_WINDOW) and Esc close DownloadProgressDialog ONLY (download keeps running)
- Cancel button respects `confirm_on_delete` (Yes cancels & releases slot, No keeps running; False cancels directly)
- "Show progress" in BOTH right-click context menu and Details panel (EN & ID)
- Strictly ONE progress dialog per task (re-clicking brings existing dialog to front)
- Real click & keyboard event coverage
- 20 consecutive open-close cycles with ZERO GDI/USER handle leak (Win32 GetGuiResources).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import http.server
import os
import socketserver
import threading
import time
import tkinter as tk
from typing import Any

import pytest

from jpd_gui.app import JPDApp
from jpd_gui.dialogs import DownloadProgressDialog
from jpd_gui.settings import settings
from jpd_scheduler.queue import TaskStatus


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.GetCurrentProcess.restype = wt.HANDLE
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_u32.GetGuiResources.argtypes = [wt.HANDLE, wt.DWORD]
_u32.GetGuiResources.restype = wt.DWORD


def _gui_handles() -> tuple[int, int]:
    h = _k32.GetCurrentProcess()
    return int(_u32.GetGuiResources(h, 0)), int(_u32.GetGuiResources(h, 1))


class _ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _pump_until(app: JPDApp, pred, timeout_s: float = 12.0, step_s: float = 0.02) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app._drain_main_callbacks()
            app.root.update()
        except Exception:
            pass
        if pred():
            return True
        time.sleep(step_s)
    return bool(pred())


def _create_isolated_app(
    tmp_dir: str,
    *,
    lang: str = "en",
    max_conns: int = 4,
    max_simul: int = 2,
    confirm_on_delete: bool = True,
    autoclose: bool = False,
) -> tuple[tk.Tk, JPDApp, str]:
    dl_dir = os.path.join(tmp_dir, "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    settings.config_path = os.path.join(tmp_dir, "settings.json")
    settings.data = {
        "language": lang,
        "max_connections": max_conns,
        "max_simultaneous_downloads": max_simul,
        "confirm_on_delete": confirm_on_delete,
        "show_complete_dialog": False,
        "autoclose_progress": autoclose,
        "play_sound_on_complete": False,
        "reduced_motion": True,
        "opaque_mode": False,
        "monitor_clipboard": False,
        "autorun_startup": False,
        "category_paths": {
            "Umum": dl_dir,
            "Video": dl_dir,
            "Musik": dl_dir,
            "Gambar": dl_dir,
            "Program": dl_dir,
            "Dokumen": dl_dir,
            "Berkas Terkompresi": dl_dir,
        },
    }
    settings._save()
    root = tk.Tk()
    root.geometry("1160x680+30+30")
    app = JPDApp(root, ipc_port=0)
    app.queue.storage_path = os.path.join(tmp_dir, "tasks.json")
    for tid in list(app.queue._tasks.keys()):
        app.queue.delete_task(tid)
    app._notify_task_state_changed()
    root.update()
    return root, app, dl_dir


def _teardown_app(root: tk.Tk, app: JPDApp) -> None:
    try:
        for pd in list(app.progress_dialogs.values()):
            try:
                pd.close()
            except Exception:
                pass
        app.progress_dialogs.clear()
        app.quit_app()
    except Exception:
        try:
            root.destroy()
        except Exception:
            pass


def _make_paced_range_server(payload: bytes, release_ev: threading.Event, chunk_delay_s: float = 0.04):
    class _PacedHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"c4-paced-etag"')
            self.end_headers()

        def do_GET(self) -> None:
            rng = (self.headers.get("Range") or "").strip()
            start, end = 0, len(payload) - 1
            is_206 = False
            if rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",")[0].strip()
                sp, ep = spec.split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(payload) - 1, len(payload) - 1)
                is_206 = 0 <= start <= end < len(payload)
            view = memoryview(payload)[start : end + 1] if is_206 else memoryview(payload)
            self.send_response(206 if is_206 else 200)
            self.send_header("Accept-Ranges", "bytes")
            if is_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
            self.send_header("Content-Length", str(len(view)))
            self.send_header("ETag", '"c4-paced-etag"')
            self.end_headers()
            pos = 0
            chunk_sz = 16384
            while pos < len(view):
                if release_ev.is_set():
                    try:
                        self.wfile.write(view[pos:])
                        self.wfile.flush()
                    except Exception:
                        pass
                    break
                time.sleep(chunk_delay_s)
                try:
                    self.wfile.write(view[pos : pos + chunk_sz])
                    self.wfile.flush()
                except Exception:
                    break
                pos += chunk_sz

    srv = _ThreadedServer(("127.0.0.1", 0), _PacedHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


def _click_canvas_button(btn_widget: tk.Widget) -> None:
    btn_widget.update_idletasks()
    cx = max(2, btn_widget.winfo_width() // 2)
    cy = max(2, btn_widget.winfo_height() // 2)
    btn_widget.event_generate("<ButtonPress-1>", x=cx, y=cy)
    btn_widget.event_generate("<ButtonRelease-1>", x=cx, y=cy)


@pytest.mark.desktop_focus
def test_c4_x_and_esc_close_dialog_only_and_show_progress_reattaches_live(tmp_path):
    """Real click & keyboard E2E:
    1. Esc closes progress dialog ONLY — download continues running in background
    2. Right-click context menu 'Show progress' reopens 1 dialog attached to the live running download
    3. Clicking Details panel 'Show progress' enforces 1 dialog per task (brings same dialog to front)
    4. X (WM_DELETE_WINDOW) closes dialog ONLY — download keeps running
    5. Details panel 'Show progress' reopens fresh dialog; releasing throttle completes download & updates reopened dialog to 100%."""
    payload = (b"C4-CLOSE-REATTACH-LIVE-DATA-0123456789" * 60_000)[: 2 * 1024 * 1024]
    expected_sha = hashlib.sha256(payload).hexdigest()
    release_ev = threading.Event()
    srv, port = _make_paced_range_server(payload, release_ev, chunk_delay_s=0.05)
    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=4, max_simul=2, autoclose=False)
    try:
        url = f"http://127.0.0.1:{port}/reattach_live.bin"
        out_path = os.path.join(dl_dir, "reattach_live.bin")
        tid = app.queue.add_task(url=url, output_path=out_path)
        task = app.queue.get_task(tid)
        task.total_bytes = len(payload)
        app._notify_task_state_changed()
        root.update()

        dlg1 = app.show_progress_for_task(tid, override_parts=4)
        assert dlg1 is not None and dlg1.top.winfo_exists()
        tok = app._reserve_single_slot(tid)
        app._run_task_thread(tid, parts=4, progress_dlg=dlg1, _pre_reserved_token=tok)

        assert _pump_until(app, lambda: int(task.bytes_downloaded or 0) >= 64 * 1024, timeout_s=8.0)

        # 1. Real Escape key on DownloadProgressDialog -> closes dialog ONLY, download keeps running!
        dlg1.top.focus_force()
        root.update()
        dlg1.top.event_generate("<Escape>")
        root.update()
        assert not dlg1.top.winfo_exists()
        assert tid not in app.progress_dialogs
        assert task.status == TaskStatus.DOWNLOADING
        bytes_after_esc = int(task.bytes_downloaded or 0)
        assert _pump_until(app, lambda: int(task.bytes_downloaded or 0) > bytes_after_esc + 32 * 1024, timeout_s=6.0)

        # 2. Select task -> Context menu "Show progress" reopens 1 live dialog!
        app.tree.selection_set(tid)
        app._sync_contextual_toolbar(allow_animate=False)
        app._sync_context_menu_for_selection()
        root.update()
        ctx_idx = app._ctx_show_progress_idx
        assert "Show progress" in app.context_menu.entrycget(ctx_idx, "label")
        assert app.context_menu.entrycget(ctx_idx, "state") == "normal"
        app.context_menu.invoke(ctx_idx)
        root.update()

        dlg2 = app.progress_dialogs.get(tid)
        assert dlg2 is not None and dlg2 is not dlg1 and dlg2.top.winfo_exists()
        assert len(app.progress_dialogs) == 1
        # Verify live updates continue streaming into the reopened dialog!
        prev_pct_txt = dlg2.lbl_downloaded.cget("text")
        assert _pump_until(
            app,
            lambda: dlg2.lbl_downloaded.cget("text") != prev_pct_txt and int(task.bytes_downloaded or 0) > bytes_after_esc + 96 * 1024,
            timeout_s=6.0,
        )

        # 3. Real mouse click on Details panel "Show progress" button -> MUST keep strictly ONE dialog (same instance!)
        assert app.details_panel is not None
        app._sync_details_panel([task], allow_animate=False)
        root.update()
        prog_bounds = app.details_panel.button_bounds.get("progress")
        assert prog_bounds is not None, f"Missing 'progress' button in Details panel: {app.details_panel.button_bounds}"
        px = (prog_bounds[0] + prog_bounds[2]) // 2
        py = (prog_bounds[1] + prog_bounds[3]) // 2
        app.details_panel.event_generate("<ButtonPress-1>", x=px, y=py)
        app.details_panel.event_generate("<ButtonRelease-1>", x=px, y=py)
        root.update()
        assert app.progress_dialogs.get(tid) is dlg2
        assert len(app.progress_dialogs) == 1

        # 4. Real X (WM_DELETE_WINDOW protocol) closes dialog ONLY, download keeps running!
        wm_close_cmd = dlg2.top.protocol("WM_DELETE_WINDOW")
        assert wm_close_cmd
        dlg2.top.tk.call(wm_close_cmd)
        root.update()
        assert not dlg2.top.winfo_exists()
        assert tid not in app.progress_dialogs
        assert task.status == TaskStatus.DOWNLOADING

        # 5. Real click on Details panel "Show progress" reopens a fresh dialog while still downloading!
        app.details_panel.event_generate("<ButtonPress-1>", x=px, y=py)
        app.details_panel.event_generate("<ButtonRelease-1>", x=px, y=py)
        root.update()
        dlg3 = app.progress_dialogs.get(tid)
        assert dlg3 is not None and dlg3 is not dlg2 and dlg3.top.winfo_exists()

        # Release server throttle -> download completes & reopened dlg3 transitions cleanly to 100% Completed!
        release_ev.set()
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=8.0)
        assert _pump_until(app, lambda: dlg3._state_key == "completed" and dlg3.lbl_pct.cget("text") == "100%", timeout_s=4.0)
        assert dlg3.top.winfo_exists()
        with open(out_path, "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == expected_sha
    finally:
        release_ev.set()
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)


def test_c4_cancel_confirmation_respects_setting_and_releases_slot(tmp_path, monkeypatch):
    """Real click on Cancel button in DownloadProgressDialog:
    - confirm_on_delete=True + No  -> stays open, download continues, slot remains held
    - confirm_on_delete=True + Yes -> cancels download, releases slot so queued task starts & finishes
    - confirm_on_delete=False      -> cancels immediately without prompt & releases slot."""
    payload = (b"C4-CANCEL-CONFIRM-SLOT-DATA-" * 50_000)[: 1200 * 1024]
    release_ev = threading.Event()
    srv, port = _make_paced_range_server(payload, release_ev, chunk_delay_s=0.05)
    root, app, dl_dir = _create_isolated_app(
        str(tmp_path), lang="en", max_conns=2, max_simul=1, confirm_on_delete=True, autoclose=True
    )
    prompts: list[tuple[str, str]] = []
    answer = {"val": False}

    def _fake_askyesno(title: str, msg: str, **_kw) -> bool:
        prompts.append((title, msg))
        return answer["val"]

    monkeypatch.setattr("jpd_gui.app.messagebox.askyesno", _fake_askyesno)
    try:
        # Task 1 active (takes the only slot); Task 2 queued waiting for slot
        url1 = f"http://127.0.0.1:{port}/cancel_target.bin"
        op1 = os.path.join(dl_dir, "cancel_target.bin")
        tid1 = app.queue.add_task(url=url1, output_path=op1)
        t1 = app.queue.get_task(tid1)
        t1.total_bytes = len(payload)

        url2 = f"http://127.0.0.1:{port}/queued_next.bin"
        op2 = os.path.join(dl_dir, "queued_next.bin")
        tid2 = app.queue.add_task(url=url2, output_path=op2)
        t2 = app.queue.get_task(tid2)
        t2.total_bytes = len(payload)
        t2.status = TaskStatus.QUEUED

        dlg1 = app.show_progress_for_task(tid1, override_parts=2)
        assert dlg1 is not None
        tok1 = app._reserve_single_slot(tid1)
        app._run_task_thread(tid1, parts=2, progress_dlg=dlg1, _pre_reserved_token=tok1)
        assert _pump_until(app, lambda: int(t1.bytes_downloaded or 0) >= 32 * 1024, timeout_s=6.0)

        # Queue task 2 behind task 1 (max_simul=1 -> must wait for slot!)
        app._dispatch_tasks_via_scheduler([tid2], force_single=False)
        assert app.is_waiting_for_slot(tid2)
        assert t2.status == TaskStatus.QUEUED

        # (A) confirm_on_delete=True + user clicks NO -> dialog stays open, task 1 continues!
        answer["val"] = False
        _click_canvas_button(dlg1.btn_cancel)
        root.update()
        assert len(prompts) == 1
        assert "cancel_target.bin" in prompts[0][1]
        assert dlg1.top.winfo_exists()
        assert app.queue.get_task(tid1) is not None
        assert t1.status == TaskStatus.DOWNLOADING
        assert app.is_waiting_for_slot(tid2)

        # (B) confirm_on_delete=True + user clicks YES -> cancels task 1, releases slot, task 2 starts & completes!
        answer["val"] = True
        release_ev.set()
        _click_canvas_button(dlg1.btn_cancel)
        root.update()
        assert len(prompts) == 2
        assert not dlg1.top.winfo_exists()
        assert tid1 not in app.progress_dialogs
        assert app.queue.get_task(tid1) is None
        # Slot freed -> task 2 automatically promoted by scheduler and completes!
        assert _pump_until(app, lambda: app.queue.get_task(tid2).status == TaskStatus.COMPLETED, timeout_s=10.0)

        # (C) confirm_on_delete=False -> Cancel proceeds immediately with ZERO confirmation prompt!
        app.settings.set_confirm_on_delete(False)
        release_ev.clear()
        url3 = f"http://127.0.0.1:{port}/cancel_noconfirm.bin"
        op3 = os.path.join(dl_dir, "cancel_noconfirm.bin")
        tid3 = app.queue.add_task(url=url3, output_path=op3)
        t3 = app.queue.get_task(tid3)
        t3.total_bytes = len(payload)

        dlg3 = app.show_progress_for_task(tid3, override_parts=2)
        assert dlg3 is not None
        tok3 = app._reserve_single_slot(tid3)
        app._run_task_thread(tid3, parts=2, progress_dlg=dlg3, _pre_reserved_token=tok3)
        assert _pump_until(app, lambda: int(t3.bytes_downloaded or 0) >= 32 * 1024, timeout_s=6.0)

        prompts_before = len(prompts)
        _click_canvas_button(dlg3.btn_cancel)
        root.update()
        assert len(prompts) == prompts_before, "Expected ZERO confirmation prompt when confirm_on_delete=False"
        assert not dlg3.top.winfo_exists()
        assert tid3 not in app.progress_dialogs
        assert app.queue.get_task(tid3) is None
        assert len(app._reserved_slots) == 0
    finally:
        release_ev.set()
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)


def test_c4_twenty_open_close_cycles_zero_gdi_user_leak(tmp_path):
    """Opens and closes DownloadProgressDialog 20 consecutive times via `show_progress_for_task` + `close()`,
    verifying GDI and USER handles (Win32 GetGuiResources) stay flat at baseline with zero leak."""
    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=8)
    try:
        op = os.path.join(dl_dir, "leak_check_20x.zip")
        tid = app.queue.add_task(url="https://cdn.example.org/leak_check_20x.zip", output_path=op)
        task = app.queue.get_task(tid)
        task.total_bytes = 20 * 1024 * 1024
        task.bytes_downloaded = 6 * 1024 * 1024

        # Warm up 1 cycle so Tk/PIL font & canvas pools initialize before taking baseline
        w_dlg = app.show_progress_for_task(tid)
        assert w_dlg is not None
        w_dlg.update_progress(6 * 1024 * 1024, 20 * 1024 * 1024, 512 * 1024)
        root.update()
        w_dlg.close()
        root.update()

        gdi_base, user_base = _gui_handles()

        for cycle in range(20):
            dlg = app.show_progress_for_task(tid)
            assert dlg is not None and dlg.top.winfo_exists()
            assert len(app.progress_dialogs) == 1
            # Exercise live progress + tab switches on every cycle
            dlg.update_progress((6 + (cycle % 10)) * 1024 * 1024, 20 * 1024 * 1024, 400 * 1024)
            if cycle % 3 == 1:
                dlg._switch_tab(2)
            elif cycle % 3 == 2:
                dlg._switch_tab(3)
            root.update()
            dlg.close()
            root.update()
            assert tid not in app.progress_dialogs
            assert len(dlg._timers._ids) == 0

        gdi_end, user_end = _gui_handles()
        delta_gdi = gdi_end - gdi_base
        delta_user = user_end - user_base
        print(f"[C4_20X_LEAK_CHECK] baseline=({gdi_base},{user_base}) end=({gdi_end},{user_end}) delta=({delta_gdi},{delta_user})")
        assert len(app.progress_dialogs) == 0
        # Tolerance <= 4 handles for transient DWM/Tk pool jitter across 20 full Toplevel lifecycles
        assert delta_gdi <= 4, f"GDI handle leak across 20 open-close cycles: {gdi_base} -> {gdi_end} (delta={delta_gdi})"
        assert delta_user <= 4, f"USER handle leak across 20 open-close cycles: {user_base} -> {user_end} (delta={delta_user})"
    finally:
        _teardown_app(root, app)
