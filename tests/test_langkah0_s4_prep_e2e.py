"""End-to-end verification tests for LANGKAH 0 (S4 preparation):
1. Single-connection HTTP (Accept-Ranges: none) live speed limit measurement + live unthrottle + SHA-256
2. Stream HD (yt-dlp ratelimit) throttled throughput measurement against a local HTTP server + honest
   Tab 2 resume-only note (EN & ID) vs absence on direct HTTP dialogs
3. 20 consecutive open-close cycles with zero GDI/USER handle leaks across Settings (OptionsDialog),
   New download (DownloadInfoDialog), Add URL (AddUrlDialog), Complete (DownloadCompleteDialog),
   and the Details panel (selection open/close).
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import gc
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
from jpd_gui.dialogs import (
    AddUrlDialog,
    DownloadCompleteDialog,
    DownloadInfoDialog,
    DownloadProgressDialog,
    OptionsDialog,
)
from jpd_gui.i18n import tr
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
        "confirm_on_delete": True,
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
    settings.data["language"] = lang
    root = tk.Tk()
    root.geometry("1040x660+30+30")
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


def _make_single_conn_server(payload: bytes, content_type: str = "application/octet-stream"):
    """Local HTTP server that explicitly forbids Range requests (Accept-Ranges: none)
    so the engine must take the 1-connection streaming path."""

    class _SingleConnHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Accept-Ranges", "none")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Accept-Ranges", "none")
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            view = memoryview(payload)
            pos = 0
            chunk_sz = 16384
            while pos < len(view):
                try:
                    self.wfile.write(view[pos : pos + chunk_sz])
                    self.wfile.flush()
                except Exception:
                    break
                pos += chunk_sz

    srv = _ThreadedServer(("127.0.0.1", 0), _SingleConnHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, srv.server_address[1]


@pytest.mark.timing
def test_langkah0_single_conn_live_speed_limit_and_unthrottle(tmp_path):
    """Single-connection HTTP (Accept-Ranges: none):
    - Live speed limit (200 KB/s) throttles throughput into [120, 290] KB/s over a 2.0 s window
    - Tab 2 does NOT display the Stream HD resume-only note
    - Disabling the speed limit live immediately unthrottles and completes with exact SHA-256."""
    payload = (b"L0-SINGLE-CONN-LIVE-LIMIT-DATA-0123456789" * 110_000)[: 4 * 1024 * 1024]
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, port = _make_single_conn_server(payload)
    orig_cfg = settings.config_path
    orig_data = dict(settings.data)
    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=4, autoclose=False)
    try:
        out_path = os.path.join(dl_dir, "single_conn_live.bin")
        url = f"http://127.0.0.1:{port}/single_conn_live.bin"
        tid = app.queue.add_task(url=url, output_path=out_path)
        task = app.queue.get_task(tid)
        task.total_bytes = len(payload)
        task.speed_limit_bps = 200 * 1024

        dlg = app.show_progress_for_task(tid, override_parts=4)
        assert dlg is not None
        # Direct HTTP supports live speed limit -> Stream HD resume-only note must NOT be shown
        assert dlg.is_stream_hd is False
        assert dlg.lbl_speed_limit_note.cget("text") == ""
        assert not dlg.lbl_speed_limit_note.winfo_manager()

        tok = app._reserve_single_slot(tid)
        app._run_task_thread(tid, parts=4, progress_dlg=dlg, _pre_reserved_token=tok)

        # Wait until single-connection stream starts delivering bytes
        assert _pump_until(app, lambda: int(task.bytes_downloaded or 0) >= 64 * 1024, timeout_s=8.0)

        # Measure real steady-state throughput over 2.0 s at 200 KB/s cap
        b0 = int(task.bytes_downloaded or 0)
        t0 = time.monotonic()
        while time.monotonic() - t0 < 2.0:
            app._drain_main_callbacks()
            root.update()
            time.sleep(0.03)
        dt = time.monotonic() - t0
        b1 = int(task.bytes_downloaded or 0)
        measured_kbps = ((b1 - b0) / 1024.0) / max(dt, 0.001)

        assert task.status == TaskStatus.DOWNLOADING, f"Unexpectedly finished early at {measured_kbps:.1f} KB/s"
        print(f"[LANGKAH 0] single-conn 200 KB/s cap measured = {measured_kbps:.1f} KB/s")
        assert 120.0 <= measured_kbps <= 290.0, (
            f"Single-conn 200 KB/s live limit out of tolerance [120, 290]: measured {measured_kbps:.1f} KB/s"
        )

        # Disable speed limit LIVE via Tab 2 checkbox -> must complete rapidly!
        dlg._switch_tab(2)
        dlg.speed_limit_enabled_var.set(False)
        dlg._apply_speed_limit(commit=True)
        root.update()
        assert int(getattr(task, "speed_limit_bps", -1)) == 0

        t_unthrottle = time.monotonic()
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=5.0)
        assert time.monotonic() - t_unthrottle < 4.0
        with open(out_path, "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == expected_sha
    finally:
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)
        settings.config_path = orig_cfg
        settings.data = orig_data


@pytest.mark.timing
def test_langkah0_stream_hd_ytdlp_ratelimit_and_resume_note(tmp_path):
    """Stream HD (yt-dlp) path:
    - Progress dialog Tab 2 shows the honest 'Applies when the download is resumed' note in EN and ID
    - yt-dlp receives `ratelimit` from `task.speed_limit_bps` and throttles a local HTTP video stream
      into explicit tolerance [140, 380] KB/s (for a 256 KB/s cap) with exact output SHA-256."""
    # 1.25 MB payload: uncapped localhost takes < 0.25s; capped at 256 KB/s takes ~4.5-5.0s!
    payload = (b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"S" * 1000) * 1300
    payload = payload[: 1280 * 1024]
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, port = _make_single_conn_server(payload, content_type="video/mp4")
    orig_cfg = settings.config_path
    orig_data = dict(settings.data)
    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=4, autoclose=False)
    try:
        out_path = os.path.join(dl_dir, "local_stream_clip.mp4")
        url = f"http://127.0.0.1:{port}/local_stream_clip.mp4"
        tid = app.queue.add_task(url=url, output_path=out_path)
        task = app.queue.get_task(tid)
        task.is_stream = True
        task.total_bytes = len(payload)
        task.speed_limit_bps = 256 * 1024

        dlg = app.show_progress_for_task(tid, override_parts=1)
        assert dlg is not None
        assert dlg.is_stream_hd is True
        dlg._switch_tab(2)
        root.update()
        note_lbl = getattr(dlg, "lbl_speed_limit_note", None)
        assert note_lbl is not None
        assert "resumed" in note_lbl.cget("text").lower()
        assert note_lbl.cget("text") == tr("prog_limiter_resume_note")

        # Verify bilingual refresh (ID) updates the resume-only note cleanly
        settings.data["language"] = "id"
        dlg.refresh_language()
        root.update()
        assert "dilanjutkan" in note_lbl.cget("text").lower()
        settings.data["language"] = "en"
        dlg.refresh_language()
        root.update()

        t_start = time.monotonic()
        tok = app._reserve_single_slot(tid)
        app._run_task_thread(tid, parts=1, progress_dlg=dlg, _pre_reserved_token=tok)

        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=15.0)
        elapsed_s = time.monotonic() - t_start
        avg_kbps = (len(payload) / 1024.0) / max(elapsed_s, 0.001)
        print(f"[LANGKAH 0] stream-hd yt-dlp 256 KB/s cap measured = {avg_kbps:.1f} KB/s ({elapsed_s:.2f}s)")

        assert 140.0 <= avg_kbps <= 380.0, (
            f"Stream HD yt-dlp 256 KB/s ratelimit out of tolerance [140, 380]: "
            f"measured {avg_kbps:.1f} KB/s ({elapsed_s:.2f}s for {len(payload)} B)"
        )
        assert os.path.isfile(task.output_path)
        with open(task.output_path, "rb") as f:
            assert hashlib.sha256(f.read()).hexdigest() == expected_sha
    finally:
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)
        settings.config_path = orig_cfg
        settings.data = orig_data


def test_langkah0_twenty_open_close_cycles_all_dialogs_and_details_zero_gdi_leak(tmp_path):
    """20 consecutive open-close cycles on Settings, New download, Add URL, Complete,
    and Details panel must not leak Win32 GDI or USER handles (delta <= 4 each)."""
    orig_cfg = settings.config_path
    orig_data = dict(settings.data)
    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=4, autoclose=False)
    try:
        sample_file = os.path.join(dl_dir, "sample.zip")
        with open(sample_file, "wb") as f:
            f.write(b"JPD-GDI-TEST" * 100)

        tid = app.queue.add_task(url="http://127.0.0.1/details_leak.zip", output_path=sample_file)
        task = app.queue.get_task(tid)
        task.total_bytes = 1200
        app._notify_task_state_changed()
        root.update()

        def _pump(n: int = 3) -> None:
            for _ in range(n):
                root.update_idletasks()
                root.update()

        def _check_20_cycles(label: str, cycle_fn) -> tuple[int, int]:
            # Warm up 1 cycle so one-time caches stabilize
            cycle_fn()
            gc.collect()
            _pump(4)
            g0, u0 = _gui_handles()
            for _ in range(20):
                cycle_fn()
            gc.collect()
            _pump(4)
            g1, u1 = _gui_handles()
            dg, du = g1 - g0, u1 - u0
            assert dg <= 4, f"{label}: GDI handle leak detected after 20 cycles ({g0} -> {g1}, delta={dg:+d})"
            assert du <= 4, f"{label}: USER handle leak detected after 20 cycles ({u0} -> {u1}, delta={du:+d})"
            return dg, du

        def _cyc_options():
            d = OptionsDialog(root)
            _pump(2)
            d._on_cancel()
            _pump(2)

        def _cyc_info():
            d = DownloadInfoDialog(
                root,
                "http://127.0.0.1/test.zip",
                title="test.zip",
                probed_size=1024 * 1024,
                default_folder=dl_dir,
                is_probing=False,
            )
            _pump(2)
            d._on_cancel()
            _pump(2)

        def _cyc_addurl():
            d = AddUrlDialog(root)
            _pump(2)
            d._on_cancel()
            _pump(2)

        def _cyc_complete():
            d = DownloadCompleteDialog(
                root,
                title="sample.zip",
                output_path=sample_file,
                total_bytes=1200,
                input_guard_sec=0.0,
            )
            _pump(2)
            d.close()
            _pump(2)

        def _cyc_details():
            app.tree.selection_set(tid)
            app._sync_contextual_toolbar(allow_animate=False)
            _pump(2)
            app.tree.selection_set(())
            app._sync_contextual_toolbar(allow_animate=False)
            _pump(2)

        _check_20_cycles("OptionsDialog", _cyc_options)
        _check_20_cycles("DownloadInfoDialog", _cyc_info)
        _check_20_cycles("AddUrlDialog", _cyc_addurl)
        _check_20_cycles("DownloadCompleteDialog", _cyc_complete)
        _check_20_cycles("DetailsPanel", _cyc_details)
    finally:
        _teardown_app(root, app)
        settings.config_path = orig_cfg
        settings.data = orig_data
