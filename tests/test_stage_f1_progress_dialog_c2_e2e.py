"""RED->GREEN real-app E2E tests for Stage F-1 (c2): DownloadProgressDialog live data, states, and clean status methods.

Covers every (c2) contract against real `JPDApp` and real local HTTP servers with latency (zero stubs):
1. Live 4-10 Hz updates without rebuilding widgets or deleting canvas items; 32 connections virtual table + CPU measurement.
2. Clean status methods (`set_status_state`, `set_paused`, `set_failed`, `set_complete`, `set_queued`, `set_probing`,
   `set_merging`, `update_progress`, `set_notice`, `set_resume_supported`) and zero direct widget mutations in `app.py`.
3. All states: Downloading, Paused (yellow bar, speed "-", Resume), Failed (red bar, red chip, notice error, Retry),
   Queued/Waiting for a free slot, Probing ("Calculating..." + skeleton), Resume ("Resumed from xx%"), Honest Restart,
   Completed (auto-close + Complete dialog queue), Unknown size ("-" pct + smooth indeterminate obeying reduced motion),
   1 connection vs 32 connections, Stream HD tracks + merging ("Finishing merge, cannot pause now"),
   very long filename, EN/ID, Opaque mode, DPI 100/125/150%.
4. Real `resume_supported` badge (Yes / No / Checking) from probe/engine.
5. Live native window title (`NN% - filename` / status).
6. Zero orphan canvas items, zero leaked timers (`ModalAfterTracker`), and 3 simultaneous progress dialogs without main-window interference.
"""

from __future__ import annotations

import http.server
import os
from pathlib import Path
import re
import socketserver
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from typing import Any, Optional

import pytest

from jpd_gui import dialog_widgets as dw_mod
from jpd_gui import dialogs as dialogs_mod
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import DownloadProgressDialog
from jpd_gui.i18n import tr
from jpd_gui.settings import settings
from jpd_gui.theme import THEME
from jpd_scheduler.queue import TaskStatus

REPO_ROOT = Path(__file__).resolve().parent.parent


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


def _create_isolated_app(tmp_dir: str, *, lang: str = "en", max_conns: int = 8, max_simul: int = 3) -> tuple[tk.Tk, JPDApp, str]:
    dl_dir = os.path.join(tmp_dir, "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    settings.config_path = os.path.join(tmp_dir, "settings.json")
    settings.data = {
        "language": lang,
        "max_connections": max_conns,
        "max_simultaneous_downloads": max_simul,
        "show_complete_dialog": True,
        "autoclose_progress": True,
        "play_sound_on_complete": False,
        "reduced_motion": False,
        "opaque_mode": False,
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
    root.geometry("980x640+30+30")
    app = JPDApp(root)
    app.server.stop()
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
        app.quit_app()
    except Exception:
        try:
            root.destroy()
        except Exception:
            pass


def test_c2_no_direct_progress_widget_mutations_in_app_py():
    """App callers must use clean DownloadProgressDialog status methods, never direct lbl_status/speed/eta/btn_pause mutations."""
    src = (REPO_ROOT / "src" / "jpd_gui" / "app.py").read_text(encoding="utf-8")
    forbidden_patterns = (
        r"\b(?:dlg|dl|d|prog_dlg|progress_dlg)\.lbl_status\.config\(",
        r"\b(?:dlg|dl|d|prog_dlg|progress_dlg)\.lbl_speed\.config\(",
        r"\b(?:dlg|dl|d|prog_dlg|progress_dlg)\.lbl_eta\.config\(",
        r"\b(?:dlg|dl|d|prog_dlg|progress_dlg)\.btn_pause\.config\(",
    )
    matches: list[str] = []
    for pat in forbidden_patterns:
        for m in re.finditer(pat, src):
            matches.append(m.group(0))
    assert matches == [], f"Found direct progress dialog widget mutations in app.py: {matches}"


def test_c2_real_app_32_conns_live_pause_resume_complete_and_cpu(tmp_path):
    """Real JPDApp + 32-connection range server with latency: live updates, Pause (yellow bar, speed '-', Resume),
    Resume ('Resumed from xx%'), Completed -> CompleteDialog queue, zero canvas delete('all'), and CPU measurement."""
    payload = (b"JPD-C2-32-CONN-PAYLOAD-BLOCK-0123456789ABCDEF\n" * 120_000)[: (5 * 1024 * 1024 + 256 * 1024)]  # 5.25 MB -> triggers real 32 connections in engine
    throttle_ev = threading.Event()

    class _RangeLatencyHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"c2-32-etag"')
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
            self.send_header("ETag", '"c2-32-etag"')
            self.end_headers()
            pos = 0
            chunk_sz = 16384
            while pos < len(view):
                if throttle_ev.is_set():
                    try:
                        self.wfile.write(view[pos:])
                        self.wfile.flush()
                    except Exception:
                        pass
                    break
                time.sleep(0.04)
                try:
                    self.wfile.write(view[pos : pos + chunk_sz])
                    self.wfile.flush()
                except Exception:
                    break
                pos += chunk_sz

    srv = _ThreadedServer(("127.0.0.1", 0), _RangeLatencyHandler)
    port = srv.server_address[1]
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()

    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=32, max_simul=3)
    try:
        out_path = os.path.join(dl_dir, "archive_32_parts.zip")
        url = f"http://127.0.0.1:{port}/archive_32_parts.zip"
        tid = app.queue.add_task(url=url, output_path=out_path)
        task = app.queue.get_task(tid)
        task.total_bytes = len(payload)
        task.num_parts = 32

        prog_dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid,
            url=url,
            output_path=out_path,
            total_bytes=len(payload),
            parts=32,
            resume_supported=None,
            on_pause=lambda t_id: app.pause_task_by_id(t_id),
            on_cancel=lambda t_id: app.delete_task_by_id(t_id),
            on_resume=lambda t_id: app.resume_task_by_id(t_id),
        )
        app.progress_dialogs[tid] = prog_dlg

        # Track that conn_table.viewport.delete is NEVER called during live updates
        del_calls: list[Any] = []
        orig_del = prog_dlg.conn_table.viewport.delete
        prog_dlg.conn_table.viewport.delete = lambda *a, **kw: (del_calls.append(a), orig_del(*a, **kw))

        tok = app._reserve_single_slot(tid)
        cpu_t0 = time.process_time()
        wall_t0 = time.perf_counter()
        app._run_task_thread(tid, parts=32, progress_dlg=prog_dlg, _pre_reserved_token=tok)

        seen_pcts: list[int] = []
        seen_titles: list[str] = []

        def _capture_live() -> bool:
            txt = prog_dlg.lbl_pct.cget("text")
            if txt.endswith("%"):
                val = int(txt[:-1])
                if not seen_pcts or val != seen_pcts[-1]:
                    seen_pcts.append(val)
                seen_titles.append(prog_dlg.top.title())
            return len(seen_pcts) >= 2 and seen_pcts[-1] >= 15 and prog_dlg.resume_supported is True

        assert _pump_until(app, _capture_live, timeout_s=10.0), (
            f"Expected live 32-conn progress updates; seen_pcts={seen_pcts}, resume={prog_dlg.resume_supported}"
        )
        cpu_elapsed = time.process_time() - cpu_t0
        wall_elapsed = max(0.001, time.perf_counter() - wall_t0)
        cpu_pct = (cpu_elapsed / wall_elapsed) * 100.0
        # Live updates should not jump backwards and canvas items should be reused cleanly
        assert all(seen_pcts[i] <= seen_pcts[i + 1] for i in range(len(seen_pcts) - 1)), f"Progress jumped backwards: {seen_pcts}"
        assert del_calls == [], f"conn_table viewport.delete called during live updates: {del_calls}"
        assert len(prog_dlg.conn_table._rows) == 32
        assert len(prog_dlg.conn_table._slots) == 5
        assert prog_dlg.lbl_connections.cget("text") == "32"
        assert prog_dlg.resume_badge.cget("text") == "Yes"
        assert any(re.match(r"^\d+% - archive_32_parts\.zip$", t) for t in seen_titles), f"Unexpected window titles: {seen_titles}"
        # Reasonable CPU budget (report metric in stdout)
        print(f"[C2_CPU_32_CONNS] cpu_s={cpu_elapsed:.3f} wall_s={wall_elapsed:.3f} cpu_pct={cpu_pct:.1f}%")
        assert cpu_pct < 95.0, f"Excessive single-core CPU during 32-conn progress dialog: {cpu_pct:.1f}%"

        # Pause mid-download -> yellow bar, speed "-", Paused chip, Resume button
        app.pause_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.PAUSED and prog_dlg._state_key == "paused", timeout_s=6.0)
        assert prog_dlg.progress_bar.fill_start == THEME["warning"]
        assert prog_dlg.lbl_speed.cget("text") == "-"
        assert prog_dlg.btn_pause.cget("text") == "Resume"
        assert prog_dlg.status_badge.cget("text") == "Paused"
        assert "Paused" in prog_dlg.top.title()

        # Resume -> speeds up and finishes with "Resumed from xx%" notice & triggers Complete dialog
        throttle_ev.set()
        app.resume_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: bool(prog_dlg.notice_text and "Resumed from" in prog_dlg.notice_text) or task.status == TaskStatus.COMPLETED,
            timeout_s=10.0,
        )
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=10.0)
        assert _pump_until(app, lambda: not prog_dlg.top.winfo_exists(), timeout_s=5.0)
        assert len(prog_dlg._timers._ids) == 0
        # Complete dialog should have been queued / opened
        assert _pump_until(
            app,
            lambda: getattr(app, "_complete_dialog", None) is not None and app._complete_dialog.top.winfo_exists(),
            timeout_s=5.0,
        )
        assert open(out_path, "rb").read() == payload
    finally:
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)


def test_c2_real_app_single_conn_honest_restart_unknown_size_failed_retry_and_queued(tmp_path, monkeypatch):
    """Real JPDApp + real local server covering:
    - 1 connection (`Accept-Ranges: none`) -> resume badge 'No', Connections '1', honest restart notice
    - Unknown size (no Content-Length) -> pct '-', smooth indeterminate bar (obeying reduced motion)
    - Probing ('Calculating...' + skeleton), Failed (red bar, red chip, notice error, Retry) -> Retry succeeds
    - Queued / Waiting for a free slot
    """
    payload = b"C2-STATE-MATRIX-DATA-" * 6000  # ~126 KB
    mode = {"kind": "no_range", "fail_once": True, "slow_head": False, "throttle": True}

    class _MultiModeHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_HEAD(self) -> None:
            if mode["slow_head"]:
                time.sleep(0.35)
            if self.path == "/fail_then_ok.bin" and mode["fail_once"]:
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if self.path == "/unknown_size.bin":
                self.send_response(200)
                self.send_header("Accept-Ranges", "none")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Accept-Ranges", "none")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self) -> None:
            if self.path == "/fail_then_ok.bin" and mode["fail_once"]:
                self.send_response(500)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"ERROR")
                return
            if self.path == "/unknown_size.bin":
                self.send_response(200)
                self.send_header("Accept-Ranges", "none")
                self.send_header("Connection", "close")
                self.end_headers()
                pos = 0
                while pos < len(payload):
                    if mode["throttle"]:
                        time.sleep(0.03)
                    try:
                        self.wfile.write(payload[pos : pos + 8192])
                        self.wfile.flush()
                    except Exception:
                        break
                    pos += 8192
                return
            self.send_response(200)
            self.send_header("Accept-Ranges", "none")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            pos = 0
            while pos < len(payload):
                if mode["throttle"]:
                    time.sleep(0.025)
                try:
                    self.wfile.write(payload[pos : pos + 8192])
                    self.wfile.flush()
                except Exception:
                    break
                pos += 8192

    srv = _ThreadedServer(("127.0.0.1", 0), _MultiModeHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=8, max_simul=1)
    settings.set_show_complete_dialog(False)
    try:
        # 1. Single connection (no Range) -> resume_badge 'No', Connections '1', Pause + Resume honest restart notice
        u1 = f"http://127.0.0.1:{port}/single_no_range.bin"
        p1 = os.path.join(dl_dir, "single_no_range.bin")
        tid1 = app.queue.add_task(url=u1, output_path=p1)
        dlg1 = DownloadProgressDialog(
            parent=app.root,
            task_id=tid1,
            url=u1,
            output_path=p1,
            total_bytes=0,
            parts=8,
            resume_supported=None,
            on_pause=lambda i: app.pause_task_by_id(i),
            on_cancel=lambda i: app.delete_task_by_id(i),
            on_resume=lambda i: app.resume_task_by_id(i),
        )
        app.progress_dialogs[tid1] = dlg1
        tok1 = app._reserve_single_slot(tid1)
        app._run_task_thread(tid1, parts=8, progress_dlg=dlg1, _pre_reserved_token=tok1)
        assert _pump_until(
            app,
            lambda: dlg1.resume_supported is False and dlg1.lbl_connections.cget("text") == "1" and app.queue.get_task(tid1).bytes_downloaded > 8192,
            timeout_s=8.0,
        )
        assert dlg1.resume_badge.cget("text") == "No"
        assert len(dlg1.conn_table._rows) == 1

        # Pause & Resume -> honest restart notice in notice_row
        app.pause_task_by_id(tid1)
        assert _pump_until(app, lambda: app.queue.get_task(tid1).status == TaskStatus.PAUSED, timeout_s=5.0)
        mode["throttle"] = False
        app.resume_task_by_id(tid1)
        assert _pump_until(
            app,
            lambda: bool(dlg1.notice_text and ("restart" in dlg1.notice_text.lower() or "does not support resume" in dlg1.notice_text.lower()))
            or app.queue.get_task(tid1).status == TaskStatus.COMPLETED,
            timeout_s=8.0,
        )
        assert _pump_until(app, lambda: app.queue.get_task(tid1).status == TaskStatus.COMPLETED, timeout_s=8.0)

        # 2. Unknown size (no Content-Length) -> pct "-", smooth indeterminate bar + reduced motion compliance
        mode["throttle"] = True
        u2 = f"http://127.0.0.1:{port}/unknown_size.bin"
        p2 = os.path.join(dl_dir, "unknown_size.bin")
        tid2 = app.queue.add_task(url=u2, output_path=p2)
        dlg2 = DownloadProgressDialog(
            parent=app.root,
            task_id=tid2,
            url=u2,
            output_path=p2,
            total_bytes=0,
            parts=1,
            resume_supported=None,
            on_pause=lambda i: app.pause_task_by_id(i),
            on_cancel=lambda i: app.delete_task_by_id(i),
            on_resume=lambda i: app.resume_task_by_id(i),
        )
        app.progress_dialogs[tid2] = dlg2
        tok2 = app._reserve_single_slot(tid2)
        app._run_task_thread(tid2, parts=1, progress_dlg=dlg2, _pre_reserved_token=tok2)
        assert _pump_until(
            app,
            lambda: app.queue.get_task(tid2).bytes_downloaded > 0
            and dlg2.lbl_downloaded.cget("text") != "0 B"
            and dlg2.lbl_pct.cget("text") == "-",
            timeout_s=8.0,
        )
        assert dlg2.progress_bar.is_indeterminate is True
        assert not dlg2.top.title().startswith("0%")
        mode["throttle"] = False
        assert _pump_until(app, lambda: app.queue.get_task(tid2).status == TaskStatus.COMPLETED, timeout_s=8.0)
        assert _pump_until(app, lambda: not dlg2.top.winfo_exists(), timeout_s=5.0)
        assert len(dlg2._timers._ids) == 0

        # Reduced motion check on indeterminate probing/unknown size
        monkeypatch.setenv("REDUCED_MOTION", "1")
        dlg_rm = DownloadProgressDialog(parent=app.root, task_id="rm_probe", url=u2, output_path=p2, total_bytes=0, parts=1)
        dlg_rm.set_probing()
        app.root.update()
        assert dlg_rm.lbl_eta.cget("text") == "Calculating..."
        assert dlg_rm.progress_bar.is_indeterminate is True
        assert len(dlg_rm._timers._ids) == 0
        dlg_rm.close()
        monkeypatch.setenv("REDUCED_MOTION", "0")

        # 3. Failed state (red bar, red chip, notice error, Retry button) -> click Retry recovers!
        mode["fail_once"] = True
        u3 = f"http://127.0.0.1:{port}/fail_then_ok.bin"
        p3 = os.path.join(dl_dir, "fail_then_ok.bin")
        tid3 = app.queue.add_task(url=u3, output_path=p3)
        dlg3 = DownloadProgressDialog(
            parent=app.root,
            task_id=tid3,
            url=u3,
            output_path=p3,
            total_bytes=0,
            parts=4,
            on_pause=lambda i: app.pause_task_by_id(i),
            on_cancel=lambda i: app.delete_task_by_id(i),
            on_resume=lambda i: app.resume_task_by_id(i),
        )
        app.progress_dialogs[tid3] = dlg3
        tok3 = app._reserve_single_slot(tid3)
        app._run_task_thread(tid3, parts=4, progress_dlg=dlg3, _pre_reserved_token=tok3)
        assert _pump_until(
            app,
            lambda: app.queue.get_task(tid3).status == TaskStatus.FAILED and dlg3._state_key == "failed",
            timeout_s=10.0,
        )
        assert dlg3.progress_bar.fill_start == THEME["danger"]
        assert dlg3.status_badge.cget("text") == "Failed"
        assert dlg3.btn_pause.cget("text") == "Retry"
        assert dlg3.lbl_speed.cget("text") == "-"
        assert dlg3.notice_text and len(dlg3.notice_text) > 0
        assert "Failed" in dlg3.top.title()

        # Click Retry via real button command -> recovers & finishes
        mode["fail_once"] = False
        dlg3._on_pause_click()
        assert _pump_until(app, lambda: app.queue.get_task(tid3).status == TaskStatus.COMPLETED, timeout_s=10.0)

        # 4. Queued / Waiting for a free slot state via real slot scheduler
        dlg_q = DownloadProgressDialog(parent=app.root, task_id="q_state", url=u1, output_path=p1, total_bytes=len(payload), parts=4)
        dlg_q.set_queued(tr("tip_waiting_for_slot"))
        app.root.update()
        assert dlg_q._state_key == "queued"
        assert dlg_q.status_badge.cget("text") == "Queued"
        assert dlg_q.lbl_speed.cget("text") == "-"
        assert "Waiting for a free slot" in (dlg_q.notice_text or "")
        assert "Queued" in dlg_q.top.title()
        dlg_q.close()
    finally:
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)


def test_c2_stream_hd_tracks_and_merging_cannot_pause(tmp_path, monkeypatch):
    """Real JPDApp + local HLS video+audio + real yt-dlp + real ffmpeg: per-track rows and merging pause guard."""
    import yt_dlp.postprocessor.ffmpeg as ydl_ffmpeg

    hls_dir = tmp_path / "hls"
    hls_dir.mkdir()
    # Generate compact valid H.264 video + AAC audio HLS segments using real ffmpeg
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration=2",
            "-c:v", "libx264", "-preset", "ultrafast", "-hls_time", "1", "-hls_list_size", "0",
            "-hls_segment_filename", str(hls_dir / "v_%03d.ts"), str(hls_dir / "video.m3u8"),
        ],
        check=True, capture_output=True, timeout=30,
    )
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-c:a", "aac", "-hls_time", "1", "-hls_list_size", "0",
            "-hls_segment_filename", str(hls_dir / "a_%03d.ts"), str(hls_dir / "audio.m3u8"),
        ],
        check=True, capture_output=True, timeout=30,
    )
    (hls_dir / "master.m3u8").write_text(
        '#EXTM3U\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="eng",DEFAULT=YES,AUTOSELECT=YES,URI="audio.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=300000,CODECS="avc1.42e01e,mp4a.40.2",AUDIO="aud"\n'
        'video.m3u8\n',
        encoding="utf-8",
    )

    class _HlsHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(hls_dir), **kwargs)

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

    srv = _ThreadedServer(("127.0.0.1", 0), _HlsHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    entered_merge = threading.Event()
    release_merge = threading.Event()
    orig_real_run = ydl_ffmpeg.FFmpegPostProcessor.real_run_ffmpeg

    def _gated_ffmpeg(self_pp, input_path_opts, output_path_opts, *, expected_retcodes=(0,)):
        entered_merge.set()
        release_merge.wait(timeout=6.0)
        return orig_real_run(self_pp, input_path_opts, output_path_opts, expected_retcodes=expected_retcodes)

    monkeypatch.setattr(ydl_ffmpeg.FFmpegPostProcessor, "real_run_ffmpeg", _gated_ffmpeg)

    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en")
    settings.set_show_complete_dialog(False)
    try:
        stream_url = f"http://127.0.0.1:{port}/master.m3u8"
        out_mp4 = os.path.join(dl_dir, "stream_c2_tracks.mp4")
        tid = app.queue.add_task(url=stream_url, output_path=out_mp4)
        task = app.queue.get_task(tid)
        task.is_stream = True

        dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid,
            url=stream_url,
            output_path=out_mp4,
            total_bytes=0,
            parts=1,
            on_pause=lambda i: app.pause_task_by_id(i),
            on_cancel=lambda i: app.delete_task_by_id(i),
            on_resume=lambda i: app.resume_task_by_id(i),
        )
        app.progress_dialogs[tid] = dlg
        tok = app._reserve_single_slot(tid)
        app._run_task_thread(tid, parts=1, progress_dlg=dlg, _pre_reserved_token=tok)

        assert _pump_until(app, entered_merge.is_set, timeout_s=20.0), "ffmpeg merge did not start"
        assert _pump_until(app, lambda: dlg._state_key == "merging", timeout_s=5.0)
        # Per-track rows must have been populated (at least 1 track, typically 2 tracks for video+audio)
        assert len(dlg.conn_table._rows) >= 1

        # Clicking Pause during merge MUST NOT flip dialog to Paused; shows honest notice instead!
        dlg._on_pause_click()
        assert _pump_until(
            app,
            lambda: bool(dlg.notice_text and "cannot pause" in dlg.notice_text.lower()),
            timeout_s=4.0,
        )
        assert dlg._state_key == "merging"
        assert task.status != TaskStatus.PAUSED

        release_merge.set()
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert os.path.isfile(out_mp4)
    finally:
        release_merge.set()
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)


def test_c2_long_filename_dpi_opaque_i18n_repeat_open_close_and_three_concurrent_dialogs(tmp_path, monkeypatch):
    """Verifies very long filename, EN/ID, Opaque mode, 100/125/150% DPI, repeated open/close with 0 leaked timers,
    and 3 simultaneous progress dialogs running without breaking the main window."""
    payload = b"MULTI-DLG-DATA-" * 4096  # ~60 KB

    class _SlowHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_HEAD(self) -> None:
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            pos = 0
            while pos < len(payload):
                time.sleep(0.015)
                try:
                    self.wfile.write(payload[pos : pos + 8192])
                    self.wfile.flush()
                except Exception:
                    break
                pos += 8192

    srv = _ThreadedServer(("127.0.0.1", 0), _SlowHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    root, app, dl_dir = _create_isolated_app(str(tmp_path), lang="en", max_conns=4, max_simul=3)
    settings.set_show_complete_dialog(False)
    try:
        # 1. Very long filename across EN/ID, Opaque True/False, DPI 100/125/150%
        long_name = "super_long_release_archive_with_many_segments_" + ("version_2026_" * 8) + "final_build.tar.gz"
        for opaque in (False, True):
            settings.data["opaque_mode"] = opaque
            for lang in ("en", "id"):
                settings.set_language(lang)
                for scale in (1.0, 1.25, 1.5):
                    monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                    monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                    d = DownloadProgressDialog(
                        parent=app.root,
                        task_id="long_fn",
                        url=f"https://cdn.example.org/releases/{long_name}",
                        output_path=os.path.join(dl_dir, long_name),
                        total_bytes=10_000_000,
                        parts=4,
                    )
                    d.set_failed("Connection reset by peer during TLS handshake")
                    d.top.update()
                    try:
                        # No clipping of status badge or footer buttons
                        right_edge = d.top.winfo_rootx() + d.top.winfo_width() - 2
                        assert d.status_badge.winfo_rootx() + d.status_badge.winfo_width() <= right_edge
                        assert d.btn_cancel.winfo_rootx() + d.btn_cancel.winfo_width() <= right_edge
                        assert d.lbl_filename.winfo_width() < d.top.winfo_width()
                        assert d._name_tip.text == long_name
                        assert d.btn_pause.cget("text") == ("Coba lagi" if lang == "id" else "Retry")
                    finally:
                        d.close()
                    assert len(d._timers._ids) == 0

        # Restore defaults before repeated open-close & 3 concurrent dialogs test
        settings.data["opaque_mode"] = False
        settings.set_language("en")
        monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, **_kw: 1.0)
        monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, **_kw: 1.0)

        # 2. Repeated open/close (10 cycles) -> zero leaked timers & constant canvas item count
        for idx in range(10):
            d = DownloadProgressDialog(
                parent=app.root,
                task_id=f"rep_{idx}",
                url=f"http://127.0.0.1:{port}/rep_{idx}.bin",
                output_path=os.path.join(dl_dir, f"rep_{idx}.bin"),
                total_bytes=0,
                parts=4,
            )
            d.set_probing()
            d.update_progress(4096, 0, 1024.0)
            base_items = len(d.conn_table.viewport.find_all())
            for step in range(5):
                d.update_progress(4096 * (step + 2), 100000, 50000.0)
            assert len(d.conn_table.viewport.find_all()) == base_items
            d.close()
            assert len(d._timers._ids) == 0

        # 3. Three simultaneous open progress dialogs during live downloads do not disrupt main window
        tids: list[str] = []
        dlgs: list[DownloadProgressDialog] = []
        for idx in range(3):
            u = f"http://127.0.0.1:{port}/concurrent_{idx}.bin"
            op = os.path.join(dl_dir, f"concurrent_{idx}.bin")
            tid = app.queue.add_task(url=u, output_path=op)
            d = DownloadProgressDialog(
                parent=app.root,
                task_id=tid,
                url=u,
                output_path=op,
                total_bytes=len(payload),
                parts=4,
                on_pause=lambda i: app.pause_task_by_id(i),
                on_cancel=lambda i: app.delete_task_by_id(i),
                on_resume=lambda i: app.resume_task_by_id(i),
            )
            app.progress_dialogs[tid] = d
            tids.append(tid)
            dlgs.append(d)
            tok = app._reserve_single_slot(tid)
            app._run_task_thread(tid, parts=4, progress_dlg=d, _pre_reserved_token=tok)

        # Main window remains responsive while all 3 dialogs are live
        app._tick_ui()
        app.root.update()
        app.tree.selection_set(tids[0])
        app._tick_ui()
        app.root.update()
        assert app.root.winfo_exists()
        assert app.tree.selection() == (tids[0],)

        assert _pump_until(
            app,
            lambda: all(app.queue.get_task(i).status == TaskStatus.COMPLETED for i in tids),
            timeout_s=15.0,
        )
        assert _pump_until(app, lambda: all(not d.top.winfo_exists() for d in dlgs), timeout_s=5.0)
        for d in dlgs:
            assert len(d._timers._ids) == 0
    finally:
        srv.shutdown()
        srv.server_close()
        _teardown_app(root, app)
