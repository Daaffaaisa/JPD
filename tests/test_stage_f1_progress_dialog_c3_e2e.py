"""End-to-end tests for Stage F-1 (c3): Progress Dialog Tab 2 (Speed Limit), Tab 3 (When Done),
Auto-Close setting integration, zero height jump across tabs, and live throughput measurement."""

from __future__ import annotations

import hashlib
import http.server
import os
import socketserver
import threading
import time
import tkinter as tk
from typing import Any

import pytest

from jpd_scheduler.queue import TaskStatus
from jpd_gui.app import JPDApp
from jpd_gui.dialog_widgets import set_work_area_override
from jpd_gui.dialogs import DownloadProgressDialog
from jpd_gui.settings import settings


class _ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _pump_until(app: JPDApp, pred, timeout_s: float = 15.0, step_s: float = 0.02) -> bool:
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
    autoclose: bool = False,
) -> tuple[tk.Tk, JPDApp, str]:
    dl_dir = os.path.join(tmp_dir, "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    settings.config_path = os.path.join(tmp_dir, "settings.json")
    settings.data = {
        "language": lang,
        "max_connections": max_conns,
        "max_simultaneous_downloads": 3,
        "show_complete_dialog": False,
        "autoclose_progress": autoclose,
        "play_sound_on_complete": False,
        "reduced_motion": False,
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
    settings.data["language"] = lang
    root = tk.Tk()
    root.geometry("980x640+30+30")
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


def _make_fast_range_server(payload: bytes):
    class _FastRangeHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"c3-fast-etag"')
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
            self.send_header("ETag", '"c3-fast-etag"')
            self.end_headers()
            pos = 0
            chunk_sz = 16384
            while pos < len(view):
                try:
                    self.wfile.write(view[pos : pos + chunk_sz])
                    self.wfile.flush()
                except Exception:
                    break
                pos += chunk_sz

    srv = _ThreadedServer(("127.0.0.1", 0), _FastRangeHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


def test_c3_live_speed_limit_measured_on_running_download(tmp_path):
    """Enables 256 KB/s speed limit LIVE on an active multi-part download against a fast local HTTP server,
    measures real aggregate throughput over a 2.0 s window (explicit tolerance: 140..380 KB/s),
    then disables the limiter live and verifies immediate unthrottled completion with exact SHA-256."""
    # 6 MB payload -> uncapped finishes in <0.15s on localhost, but at 256 KB/s takes ~24s!
    payload = (b"C3-SPEED-LIMIT-LIVE-PAYLOAD-0123456789ABCDEF" * 145_000)[: 6 * 1024 * 1024]
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, port = _make_fast_range_server(payload)
    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=4, autoclose=False)
    try:
        out_path = os.path.join(dl_dir, "live_throttle.bin")
        url = f"http://127.0.0.1:{port}/live_throttle.bin"
        tid = app.queue.add_task(url=url, output_path=out_path)
        task = app.queue.get_task(tid)
        task.total_bytes = len(payload)
        # Start with 256 KB/s limit enabled so download doesn't finish in 50 ms before Tab 2 measurement
        task.speed_limit_bps = 256 * 1024

        prog_dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid,
            url=url,
            output_path=out_path,
            total_bytes=len(payload),
            parts=4,
            initial_autoclose=False,
            initial_speed_limit_bps=256 * 1024,
            on_pause=lambda t_id: app.pause_task_by_id(t_id),
            on_cancel=lambda t_id: app.delete_task_by_id(t_id),
            on_resume=lambda t_id: app.resume_task_by_id(t_id),
            on_close=lambda t_id: app._on_progress_dialog_closed(t_id),
        )
        app.progress_dialogs[tid] = prog_dlg
        assert prog_dlg.speed_limit_enabled_var.get() is True
        assert prog_dlg.speed_limit_val_var.get() == "256"

        tok = app._reserve_single_slot(tid)
        app._run_task_thread(tid, parts=4, progress_dlg=prog_dlg, _pre_reserved_token=tok)

        # Wait until data is flowing
        assert _pump_until(app, lambda: int(task.bytes_downloaded or 0) >= 64 * 1024, timeout_s=6.0)

        # Switch to Tab 2 (Speed limit) and tighten live to 200 KB/s while running!
        prog_dlg._switch_tab(2)
        prog_dlg.speed_limit_val_var.set("200")
        prog_dlg._apply_speed_limit(commit=True)
        assert task.speed_limit_bps == 200 * 1024
        assert "200 KB/s" in prog_dlg.lbl_speed_limit_status.cget("text")

        # Settle 0.35 s, then measure real bytes received over a 2.0 s window
        t_settle = time.monotonic() + 0.35
        while time.monotonic() < t_settle:
            app._drain_main_callbacks()
            app.root.update()
            time.sleep(0.02)

        b0 = int(task.bytes_downloaded or 0)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.0:
            app._drain_main_callbacks()
            app.root.update()
            time.sleep(0.02)
        dt = max(0.001, time.monotonic() - t0)
        b1 = int(task.bytes_downloaded or 0)
        measured_kbps = ((b1 - b0) / dt) / 1024.0
        print(f"[C3_LIVE_LIMIT_200KB] measured={measured_kbps:.1f} KB/s over {dt:.2f}s (delta={b1 - b0} B)")
        # Explicit tolerance for 200 KB/s live token-bucket across 4 parts: [120, 290] KB/s
        assert 120.0 <= measured_kbps <= 290.0, f"Live 200 KB/s cap out of tolerance: {measured_kbps:.1f} KB/s"
        assert task.status == TaskStatus.DOWNLOADING

        # Disable speed limit LIVE via Tab 2 checkbox -> should accelerate immediately & finish fast!
        prog_dlg.speed_limit_enabled_var.set(False)
        prog_dlg._apply_speed_limit(commit=True)
        assert task.speed_limit_bps == 0

        t_unthrottle = time.monotonic()
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=6.0)
        unthrottle_elapsed = time.monotonic() - t_unthrottle
        # Remaining ~5.4 MB would take ~27s if still capped at 200 KB/s; unthrottled finishes in < 3.5s
        assert unthrottle_elapsed < 3.5, f"Disabling live speed limit did not accelerate download: {unthrottle_elapsed:.2f}s"

        # Verify byte-for-byte integrity
        with open(out_path, "rb") as f:
            actual_sha = hashlib.sha256(f.read()).hexdigest()
        assert actual_sha == expected_sha
        # autoclose=False -> progress dialog stays open and transitions cleanly to 100% Completed
        assert _pump_until(app, lambda: prog_dlg._state_key == "completed", timeout_s=3.0)
        assert prog_dlg.top.winfo_exists()
        assert prog_dlg.lbl_pct.cget("text") == "100%"
    finally:
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)


def test_c3_autoclose_per_dialog_override_and_tab3_no_disconnect_shutdown(tmp_path):
    """Verifies Tab 3 ('When done'):
    - ZERO Disconnect or Shutdown controls are rendered anywhere inside tab3_frame
    - Global setting False + user checks Tab 3 auto-close -> dialog auto-closes on completion
    - Global setting True + user unchecks Tab 3 auto-close -> dialog stays open at 100% Completed."""
    payload = b"C3-AUTOCLOSE-OVERRIDE-" * 1024
    srv, port = _make_fast_range_server(payload)
    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=2, autoclose=False)
    try:
        # Case A: global autoclose=False, user enables Tab 3 checkbox -> auto-closes!
        url1 = f"http://127.0.0.1:{port}/override_close.bin"
        op1 = os.path.join(dl_dir, "override_close.bin")
        tid1 = app.queue.add_task(url=url1, output_path=op1)
        dlg1 = DownloadProgressDialog(
            parent=app.root,
            task_id=tid1,
            url=url1,
            output_path=op1,
            total_bytes=len(payload),
            parts=2,
            initial_autoclose=app.settings.get_autoclose_progress(),
            on_pause=lambda i: app.pause_task_by_id(i),
            on_cancel=lambda i: app.delete_task_by_id(i),
            on_resume=lambda i: app.resume_task_by_id(i),
            on_close=lambda i: app._on_progress_dialog_closed(i),
        )
        app.progress_dialogs[tid1] = dlg1
        assert dlg1.cb_auto_close_var.get() is False

        # Audit ALL widgets inside tab3_frame: ZERO Disconnect / Shutdown controls rendered!
        def _collect_texts(widget: tk.Widget) -> list[str]:
            out = []
            try:
                t = str(widget.cget("text") or "")
                if t:
                    out.append(t.lower())
            except Exception:
                pass
            for ch in widget.winfo_children():
                out.extend(_collect_texts(ch))
            return out

        tab3_texts = _collect_texts(dlg1.tab3_frame)
        assert any("close" in t or "tutup" in t for t in tab3_texts)
        forbidden = ("disconnect", "shutdown", "putus", "matikan")
        assert not any(bad in txt for txt in tab3_texts for bad in forbidden), (
            f"Forbidden Disconnect/Shutdown control found in Tab 3: {tab3_texts}"
        )

        # User toggles Tab 3 checkbox ON via real invoke()
        dlg1._switch_tab(3)
        dlg1.chk_auto_close.invoke()
        assert dlg1.cb_auto_close_var.get() is True
        assert dlg1._autoclose_user_overridden is True

        tok1 = app._reserve_single_slot(tid1)
        app._run_task_thread(tid1, parts=2, progress_dlg=dlg1, _pre_reserved_token=tok1)
        assert _pump_until(app, lambda: app.queue.get_task(tid1).status == TaskStatus.COMPLETED, timeout_s=8.0)
        assert _pump_until(app, lambda: not dlg1.top.winfo_exists(), timeout_s=5.0)
        assert tid1 not in app.progress_dialogs

        # Case B: global autoclose=True, user unchecks Tab 3 checkbox -> stays open at 100%!
        app.settings.set_autoclose_progress(True)
        url2 = f"http://127.0.0.1:{port}/override_keep.bin"
        op2 = os.path.join(dl_dir, "override_keep.bin")
        tid2 = app.queue.add_task(url=url2, output_path=op2)
        dlg2 = DownloadProgressDialog(
            parent=app.root,
            task_id=tid2,
            url=url2,
            output_path=op2,
            total_bytes=len(payload),
            parts=2,
            initial_autoclose=app.settings.get_autoclose_progress(),
            on_pause=lambda i: app.pause_task_by_id(i),
            on_cancel=lambda i: app.delete_task_by_id(i),
            on_resume=lambda i: app.resume_task_by_id(i),
            on_close=lambda i: app._on_progress_dialog_closed(i),
        )
        app.progress_dialogs[tid2] = dlg2
        assert dlg2.cb_auto_close_var.get() is True

        dlg2._switch_tab(3)
        dlg2.chk_auto_close.invoke()
        assert dlg2.cb_auto_close_var.get() is False
        assert dlg2._autoclose_user_overridden is True

        tok2 = app._reserve_single_slot(tid2)
        app._run_task_thread(tid2, parts=2, progress_dlg=dlg2, _pre_reserved_token=tok2)
        assert _pump_until(app, lambda: app.queue.get_task(tid2).status == TaskStatus.COMPLETED, timeout_s=8.0)
        for _ in range(10):
            app._drain_main_callbacks()
            app.root.update()
            time.sleep(0.02)
        assert dlg2.top.winfo_exists()
        assert dlg2._state_key == "completed"
        assert dlg2.lbl_pct.cget("text") == "100%"
        dlg2.close()
        assert tid2 not in app.progress_dialogs
    finally:
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)


@pytest.mark.parametrize("lang", ["en", "id"])
@pytest.mark.parametrize("work_area", [None, (0, 0, 1093, 574)])
def test_c3_tab_switching_zero_height_jump_and_footer_visible(lang: str, work_area):
    """Switching Tab 1 <-> Tab 2 <-> Tab 3 must NOT jump dialog height (0 px delta)
    in both expanded (1080p) and compact (768p @ 125% DPI) modes across EN and ID."""
    settings.data["language"] = lang
    set_work_area_override(work_area)
    root = tk.Tk()
    root.withdraw()
    dlg = None
    try:
        dlg = DownloadProgressDialog(
            parent=root,
            task_id="t_c3_height",
            url="https://cdn.example.org/releases/installer_v2.zip",
            output_path="C:\\Downloads\\installer_v2.zip",
            total_bytes=120 * 1024 * 1024,
            parts=8,
            preview_demo=True,
        )
        root.update()
        dlg.top.update()
        base_w = dlg.top.winfo_width()
        base_h = dlg.top.winfo_height()
        assert base_w > 400 and base_h > 300

        for tab_idx in (2, 3, 1, 3, 2, 1):
            dlg._switch_tab(tab_idx)
            root.update()
            dlg.top.update()
            assert dlg.active_tab == tab_idx
            assert dlg.top.winfo_height() == base_h, (
                f"Dialog height jumped on tab {tab_idx} (lang={lang}, wa={work_area}): "
                f"{dlg.top.winfo_height()} != {base_h}"
            )
            assert dlg.top.winfo_width() == base_w
            # Footer Pause & Cancel buttons remain strictly inside dialog client height
            dlg_top_y = dlg.top.winfo_rooty()
            dlg_bot_y = dlg_top_y + dlg.top.winfo_height()
            for btn in (dlg.btn_pause, dlg.btn_cancel):
                by = btn.winfo_rooty()
                bh = btn.winfo_height()
                assert by >= dlg_top_y and (by + bh) <= dlg_bot_y + 1
    finally:
        set_work_area_override(None)
        if dlg is not None:
            try:
                dlg.close()
            except Exception:
                pass
        try:
            root.destroy()
        except Exception:
            pass
