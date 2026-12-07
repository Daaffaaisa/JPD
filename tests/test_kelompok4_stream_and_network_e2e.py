"""Real-application E2E tests for Kelompok 4 (Items 10 & 11):
- Item 10: Stream HD separate video + 2nd audio track (real yt-dlp + real ffmpeg):
  - Pause during 2nd audio track -> monotonic progress (never drops below completed video track),
    resumes 2nd audio track while skipping completed video track (0 video re-downloads), merges valid A/V .mp4.
  - Pause during 2nd audio track + expired/403 source on Resume -> honest restart notice
    ("Stream HD source cannot resume, restarting") and valid merged A/V .mp4.
  - Pause during ffmpeg merge phase -> safely deferred/ignored without corrupting output or stranding task in PAUSED,
    with clear visible notice ("Finishing merge, cannot pause now" / "Menyelesaikan penggabungan, tidak dapat dijeda sekarang").
- Item 11: Network mid-stream socket close & unresponsive server timeout:
  - Abrupt TCP socket close mid-stream -> FAILED status, preserved part bytes, specific visible diagnostic
    ("Connection closed mid-transfer, resume available" / "Connection closed by server") across status bar,
    DownloadProgressDialog, row tooltip, and DetailsPanel "Last event", followed by clean Resume & exact SHA-256.
  - Unresponsive stalled server (read timeout) -> FAILED status, preserved part bytes, specific visible diagnostic
    ("Server timed out (no response), resume available"), followed by clean Resume & exact SHA-256.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket
import struct
import subprocess
import threading
import time
import tkinter as tk
from typing import Callable

import pytest

from jpd_gui.app import JPDApp
from jpd_gui.details_panel import build_details_snapshot
from jpd_gui.dialogs import DownloadProgressDialog
from jpd_gui.settings import settings
from jpd_gui.theme import AmbientMeshEngine, drain_deferred_tk_gc
from jpd_scheduler.queue import TaskStatus

PAYLOAD_2M = (b"JPD-K4-2MIB-NETWORK-DROP-TIMEOUT-BLOCK!\n" * 55000)[: 2 * 1024 * 1024]
assert len(PAYLOAD_2M) == 2 * 1024 * 1024
SHA_2M = hashlib.sha256(PAYLOAD_2M).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(262144)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


class _SingleCloseHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("Connection", "close")
        self.close_connection = True
        super().end_headers()


def _create_app(tmp_dir: str, *, max_conns: int = 8, lang: str = "en", geom: str = "1120x680+35+35"):
    settings.config_path = os.path.join(tmp_dir, "settings.json")
    settings.set_language(lang)
    settings.set_max_connections(max_conns)
    settings.set_show_complete_dialog(False)
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)
    settings.data["autoclose_progress"] = False
    dl_dir = os.path.join(tmp_dir, "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    for cat_key in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat_key, dl_dir)
    root = tk.Tk()
    root.geometry(geom)
    app = JPDApp(root)
    app.apply_language(lang)
    root.deiconify()
    root.state("normal")
    for _ in range(5):
        root.update()
        time.sleep(0.01)
    return root, app, dl_dir


def _destroy_app(root: tk.Tk, app: JPDApp):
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
        app.progress_dialogs.clear()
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


def _pump_until(app: JPDApp, pred: Callable[[], bool], timeout_s: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app._drain_main_callbacks()
            app.root.update()
            app._tick_ui()
        except tk.TclError:
            break
        if pred():
            # Drain any callbacks enqueued by the worker between _drain_main_callbacks() and pred()
            try:
                app._drain_main_callbacks()
                app.root.update()
                app._tick_ui()
            except tk.TclError:
                pass
            return True
        time.sleep(0.015)
    try:
        app._drain_main_callbacks()
        app.root.update()
        app._tick_ui()
    except Exception:
        pass
    return bool(pred())


def _generate_dual_track_hls_media(srv_dir: str) -> None:
    """Uses real ffmpeg to generate separate H.264 video HLS + AAC audio HLS + master.m3u8."""
    os.makedirs(srv_dir, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=3:size=320x180:rate=15",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "8",
            "-hls_time",
            "0.5",
            "-hls_playlist_type",
            "vod",
            os.path.join(srv_dir, "vid.m3u8"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-hls_time",
            "0.5",
            "-hls_playlist_type",
            "vod",
            os.path.join(srv_dir, "aud.m3u8"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    with open(os.path.join(srv_dir, "master.m3u8"), "w", encoding="utf-8") as mf:
        mf.write(
            "#EXTM3U\n"
            "#EXT-X-VERSION:3\n"
            '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aac",NAME="MainAudio",DEFAULT=YES,AUTOSELECT=YES,URI="aud.m3u8"\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=600000,CODECS="avc1.42e01e,mp4a.40.2",AUDIO="aac"\n'
            "vid.m3u8\n"
        )


def _probe_av_streams(media_path: str) -> tuple[bool, bool]:
    """Verifies via real ffmpeg -i that media_path decodes cleanly and contains both Video and Audio streams."""
    proc = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", media_path, "-f", "null", "-"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    info = (proc.stderr or "") + (proc.stdout or "")
    has_video = "Video:" in info and proc.returncode == 0
    has_audio = "Audio:" in info and proc.returncode == 0
    return has_video, has_audio


# ==============================================================================
# ITEM 10A: Stream HD Pause During 2nd Audio Track -> Resume & Expired Restart
# ==============================================================================


def test_k4_item10_stream_hd_second_audio_track_pause_resume_and_expired_restart(tmp_path):
    srv_dir = os.path.join(str(tmp_path), "hls_srv")
    _generate_dual_track_hls_media(srv_dir)

    state_lock = threading.Lock()
    req_log: list[str] = []
    audio_delay = {"s": 0.14}
    expire_audio_once = {"armed": False}
    audio_seg_hits = {"count": 0}

    class DualTrackHLSHandler(_SingleCloseHandler):
        def do_GET(self):
            rel = self.path.split("?", 1)[0].lstrip("/")
            full_p = os.path.join(srv_dir, rel)
            if not os.path.isfile(full_p):
                self.send_response(404)
                self.end_headers()
                return
            with state_lock:
                req_log.append(rel)
                if rel.startswith("aud") and rel.endswith(".ts"):
                    if expire_audio_once["armed"]:
                        expire_audio_once["armed"] = False
                        self.send_response(403)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    audio_seg_hits["count"] += 1
                d_s = audio_delay["s"] if (rel.startswith("aud") and rel.endswith(".ts")) else 0.0

            data = open(full_p, "rb").read()
            self.send_response(200)
            ctype = "application/vnd.apple.mpegurl" if rel.endswith(".m3u8") else "video/mp2t"
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if d_s > 0:
                time.sleep(d_s)
            try:
                self.wfile.write(data)
                self.wfile.flush()
            except Exception:
                pass

    srv = _QuietServer(("127.0.0.1", 0), DualTrackHLSHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]
    root, app, dl_dir = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        # --- Case 1: Pause during 2nd audio track -> Resume skips video track #1 & resumes audio track #2 ---
        out_mp4 = os.path.join(dl_dir, "dual_resume.mp4")
        tid = app.queue.add_task(f"http://127.0.0.1:{port}/master.m3u8", out_mp4)
        task = app.queue.get_task(tid)
        task.is_stream = True
        prog_dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid,
            url=task.url,
            output_path=out_mp4,
            total_bytes=0,
            parts=1,
            on_pause=app.pause_task_by_id,
            on_cancel=app.delete_task_by_id,
            on_resume=app.resume_task_by_id,
        )
        app.progress_dialogs[tid] = prog_dlg

        peak_bytes_seen = {"v": 0}
        dropped_backwards = {"flag": False}

        app._run_task_thread(tid, parts=4, progress_dlg=prog_dlg)

        def _in_second_audio_track() -> bool:
            cur_b = int(task.bytes_downloaded or 0)
            if cur_b < peak_bytes_seen["v"] - 1024:
                dropped_backwards["flag"] = True
            peak_bytes_seen["v"] = max(peak_bytes_seen["v"], cur_b)
            with state_lock:
                return audio_seg_hits["count"] >= 2

        assert _pump_until(app, _in_second_audio_track, timeout_s=20.0), "Never reached 2nd audio track segments"
        # Sample a couple more ticks during 2nd audio track to catch any backwards byte reset
        for _ in range(4):
            app.root.update()
            cur_b = int(task.bytes_downloaded or 0)
            if cur_b < peak_bytes_seen["v"] - 1024:
                dropped_backwards["flag"] = True
            peak_bytes_seen["v"] = max(peak_bytes_seen["v"], cur_b)
            time.sleep(0.04)

        assert not dropped_backwards["flag"], (
            f"Stream HD bytes_downloaded regressed backwards when entering 2nd audio track (peak={peak_bytes_seen['v']}, cur={task.bytes_downloaded})"
        )

        app.pause_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: task.status == TaskStatus.PAUSED and tid not in app.active_threads,
            timeout_s=10.0,
        )
        # Video track #1 file must already be finished on disk while audio track #2 .part remains
        dl_files = os.listdir(dl_dir)
        assert any(f.startswith("dual_resume.f") and f.endswith(".mp4") and ".part" not in f for f in dl_files), (
            f"Expected completed video track file in {dl_files}"
        )
        assert any(".part" in f for f in dl_files), f"Expected partial 2nd audio track file in {dl_files}"

        total_aud_segs = len([f for f in os.listdir(srv_dir) if f.startswith("aud") and f.endswith(".ts")])
        with state_lock:
            audio_delay["s"] = 0.0
            req_log.clear()

        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=25.0)

        with state_lock:
            vid_reqs_after = [r for r in req_log if r.startswith("vid") and r.endswith(".ts")]
            aud_reqs_after = [r for r in req_log if r.startswith("aud") and r.endswith(".ts")]

        assert vid_reqs_after == [], f"Completed video track #1 should not be re-downloaded on Resume, got {vid_reqs_after}"
        assert len(aud_reqs_after) < total_aud_segs, (
            f"2nd audio track should resume from saved fragment (< {total_aud_segs}), got {aud_reqs_after}"
        )
        assert "Resumed from " in (task.resume_notice or "")
        has_v, has_a = _probe_av_streams(task.output_path)
        assert has_v and has_a, f"Merged output missing valid video/audio stream: v={has_v}, a={has_a}"

        # --- Case 2: Pause during 2nd audio track, then 403 on Resume -> honest restart notice ---
        with state_lock:
            audio_delay["s"] = 0.14
            audio_seg_hits["count"] = 0
            req_log.clear()

        out_exp = os.path.join(dl_dir, "dual_restart.mp4")
        tid2 = app.queue.add_task(f"http://127.0.0.1:{port}/master.m3u8", out_exp)
        t2 = app.queue.get_task(tid2)
        t2.is_stream = True
        app._run_task_thread(tid2, parts=4)
        assert _pump_until(app, lambda: audio_seg_hits["count"] >= 2, timeout_s=20.0)
        app.pause_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.PAUSED and tid2 not in app.active_threads, timeout_s=10.0)

        with state_lock:
            audio_delay["s"] = 0.0
            expire_audio_once["armed"] = True

        app.resume_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.COMPLETED, timeout_s=30.0)
        assert "Stream HD source cannot resume, restarting" in (t2.resume_notice or "")
        has_v2, has_a2 = _probe_av_streams(t2.output_path)
        assert has_v2 and has_a2
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)


# ==============================================================================
# ITEM 10B: Stream HD Pause During ffmpeg Merge -> Deferred Safely + Honest Notice
# ==============================================================================


def test_k4_item10_stream_hd_pause_during_ffmpeg_merge_defers_with_honest_notice(tmp_path, monkeypatch):
    import yt_dlp.postprocessor.ffmpeg as ydl_ffmpeg

    srv_dir = os.path.join(str(tmp_path), "hls_merge_srv")
    _generate_dual_track_hls_media(srv_dir)

    class MergeHLSHandler(_SingleCloseHandler):
        def do_GET(self):
            rel = self.path.split("?", 1)[0].lstrip("/")
            full_p = os.path.join(srv_dir, rel)
            if not os.path.isfile(full_p):
                self.send_response(404)
                self.end_headers()
                return
            data = open(full_p, "rb").read()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = _QuietServer(("127.0.0.1", 0), MergeHLSHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]

    entered_ffmpeg_merge = threading.Event()
    release_ffmpeg_merge = threading.Event()
    orig_real_run = ydl_ffmpeg.FFmpegPostProcessor.real_run_ffmpeg

    def _slow_real_run_ffmpeg(self_pp, input_path_opts, output_path_opts, *, expected_retcodes=(0,)):
        entered_ffmpeg_merge.set()
        release_ffmpeg_merge.wait(timeout=5.0)
        return orig_real_run(self_pp, input_path_opts, output_path_opts, expected_retcodes=expected_retcodes)

    monkeypatch.setattr(ydl_ffmpeg.FFmpegPostProcessor, "real_run_ffmpeg", _slow_real_run_ffmpeg)

    root, app, dl_dir = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        out_mp4 = os.path.join(dl_dir, "ffmpeg_merge_guard.mp4")
        tid = app.queue.add_task(f"http://127.0.0.1:{port}/master.m3u8", out_mp4)
        task = app.queue.get_task(tid)
        task.is_stream = True
        prog_dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid,
            url=task.url,
            output_path=out_mp4,
            total_bytes=0,
            parts=1,
            on_pause=app.pause_task_by_id,
            on_cancel=app.delete_task_by_id,
            on_resume=app.resume_task_by_id,
        )
        app.progress_dialogs[tid] = prog_dlg
        app._run_task_thread(tid, parts=4, progress_dlg=prog_dlg)

        assert _pump_until(app, entered_ffmpeg_merge.is_set, timeout_s=20.0), "Real ffmpeg merge never started"
        assert app._task_phases.get(tid) == "merging", (
            f"Expected task phase 'merging' during ffmpeg postprocessor, got {app._task_phases.get(tid)!r}"
        )

        # User clicks Pause right in the middle of ffmpeg muxing!
        app.pause_task_by_id(tid)
        app.root.update()
        app._tick_ui()

        assert task.status != TaskStatus.PAUSED, "Pause during ffmpeg merge must be deferred, not mark task PAUSED!"
        assert app._resume_notice_full_text == "Finishing merge, cannot pause now"
        assert "Finishing merge, cannot pause now" in prog_dlg.notice_row.get_full_text()

        # Verify Indonesian live translation of merge deferral notice
        app.apply_language("id")
        app.root.update()
        assert app._resume_notice_full_text == "Menyelesaikan penggabungan, tidak dapat dijeda sekarang"
        app.apply_language("en")
        app.root.update()

        release_ffmpeg_merge.set()
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=20.0), (
            f"Expected ffmpeg merge to finish COMPLETED after deferred Pause, got status={task.status} err={task.error}"
        )
        has_v, has_a = _probe_av_streams(task.output_path)
        assert has_v and has_a, "Output .mp4 corrupted or missing A/V streams after Pause during ffmpeg merge!"
    finally:
        release_ffmpeg_merge.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)


# ==============================================================================
# ITEM 11A: Server Closes Socket Mid-Stream -> Status, Visible Message, Resume + SHA-256
# ==============================================================================


def test_k4_item11_server_closes_socket_midstream_multipart_and_single_resume_sha256(tmp_path):
    lock = threading.Lock()
    drop_cfg = {"drop_at_part_bytes": 131072, "armed": True, "accept_ranges": True}

    class MidDropHandler(_SingleCloseHandler):
        def _abort_sock(self):
            try:
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("HH", 1, 0))
            except Exception:
                pass
            try:
                self.connection.close()
            except Exception:
                pass

        def do_HEAD(self):
            with lock:
                ar = drop_cfg["accept_ranges"]
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes" if ar else "none")
            self.send_header("Content-Length", str(len(PAYLOAD_2M)))
            self.send_header("ETag", '"k4-drop-v1"')
            self.end_headers()

        def do_GET(self):
            rng = (self.headers.get("Range") or "").strip()
            with lock:
                ar = drop_cfg["accept_ranges"]
                armed = drop_cfg["armed"]
                drop_limit = drop_cfg["drop_at_part_bytes"]
            start, end = 0, len(PAYLOAD_2M) - 1
            use_206 = False
            if ar and rng.startswith("bytes="):
                sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(PAYLOAD_2M) - 1, len(PAYLOAD_2M) - 1)
                use_206 = 0 <= start <= end < len(PAYLOAD_2M)
            view = memoryview(PAYLOAD_2M)[start : end + 1] if use_206 else memoryview(PAYLOAD_2M)
            self.send_response(206 if use_206 else 200)
            self.send_header("Accept-Ranges", "bytes" if ar else "none")
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(PAYLOAD_2M)}")
            self.send_header("Content-Length", str(len(view)))
            self.send_header("ETag", '"k4-drop-v1"')
            self.end_headers()

            if rng == "bytes=0-0":
                self.wfile.write(bytes(view))
                self.wfile.flush()
                return

            eff_drop = max(16384, min(drop_limit, len(view) // 2)) if len(view) > 16384 else 1
            sent = 0
            while sent < len(view):
                if armed and sent >= eff_drop:
                    time.sleep(0.03)
                    self._abort_sock()
                    return
                step_sz = min(16384, eff_drop - sent) if (armed and sent < eff_drop) else 32768
                chunk = bytes(view[sent : sent + step_sz])
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    return
                sent += len(chunk)
                if armed:
                    time.sleep(0.003)

    srv = _QuietServer(("127.0.0.1", 0), MidDropHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]
    root, app, dl_dir = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        # Reduce connection preset retries via "high" (fast fail) so socket drop surfaces quickly
        settings.data["connection_type"] = "high"

        # 1. Multi-part Range download: server drops socket mid-stream -> FAILED + visible diagnostic + Resume + SHA-256
        out_mp = os.path.join(dl_dir, "drop_mp.bin")
        tid_mp = app.queue.add_task(f"http://127.0.0.1:{port}/drop_mp.bin", out_mp)
        t_mp = app.queue.get_task(tid_mp)
        prog_dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid_mp,
            url=t_mp.url,
            output_path=out_mp,
            total_bytes=len(PAYLOAD_2M),
            parts=8,
            on_pause=app.pause_task_by_id,
            on_cancel=app.delete_task_by_id,
            on_resume=app.resume_task_by_id,
        )
        app.progress_dialogs[tid_mp] = prog_dlg
        app._run_task_thread(tid_mp, parts=8, progress_dlg=prog_dlg)

        assert _pump_until(app, lambda: t_mp.status == TaskStatus.FAILED and tid_mp not in app.active_threads, timeout_s=20.0)
        assert t_mp.bytes_downloaded > 0
        assert t_mp.resume_supported is True
        expected_en = "Connection closed mid-transfer, resume available"
        assert t_mp.error == expected_en
        assert t_mp.resume_notice == expected_en
        assert app._resume_notice_full_text == expected_en
        assert expected_en in prog_dlg.notice_row.get_full_text()

        # Check row status tooltip, DetailsPanel "Last event", & Indonesian translation
        app.tree._render_viewport()
        sb_mp = app.tree._status_hover_bounds.get(tid_mp)
        assert sb_mp is not None
        ev_mp = tk.Event()
        ev_mp.x = (sb_mp["x1"] + sb_mp["x2"]) // 2
        ev_mp.y = (sb_mp["y1"] + sb_mp["y2"]) // 2
        ev_mp.x_root, ev_mp.y_root = 320, 320
        app.tree._on_mouse_move(ev_mp)
        assert expected_en in (app.tree._hover_tip_key or "")

        app.tree.selection_set(tid_mp)
        app._sync_contextual_toolbar(allow_animate=False)
        app.root.update()
        snap_mp = build_details_snapshot(app, [t_mp], lang="en")
        assert snap_mp["has_last_event"] is True
        assert snap_mp["last_event_text"] == expected_en
        app.apply_language("id")
        app.root.update()
        assert app._resume_notice_full_text == "Koneksi terputus di tengah unduhan, dapat dilanjutkan"
        app.apply_language("en")
        app.root.update()

        # Disarm socket drop -> Resume completes and matches SHA-256!
        with lock:
            drop_cfg["armed"] = False
        app.resume_task_by_id(tid_mp)
        assert _pump_until(app, lambda: t_mp.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert "Resumed from " in (t_mp.resume_notice or "")
        assert _sha256_file(out_mp) == SHA_2M

        # 2. Non-Range single-connection download: server drops socket mid-stream -> FAILED ("Connection closed by server") -> Retry restarts honestly + SHA-256
        with lock:
            drop_cfg["accept_ranges"] = False
            drop_cfg["armed"] = True
            drop_cfg["drop_at_part_bytes"] = 262144
        out_nr = os.path.join(dl_dir, "drop_norange.bin")
        tid_nr = app.queue.add_task(f"http://127.0.0.1:{port}/drop_norange.bin", out_nr)
        t_nr = app.queue.get_task(tid_nr)
        app._run_task_thread(tid_nr, parts=8)

        assert _pump_until(app, lambda: t_nr.status == TaskStatus.FAILED and tid_nr not in app.active_threads, timeout_s=15.0)
        assert t_nr.error == "Connection closed by server"
        assert t_nr.resume_notice == "Connection closed by server"

        with lock:
            drop_cfg["armed"] = False
        app.resume_task_by_id(tid_nr)
        assert _pump_until(app, lambda: t_nr.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert _sha256_file(out_nr) == SHA_2M
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)


# ==============================================================================
# ITEM 11B: Unresponsive Server Timeout -> Status, Visible Message, Resume + SHA-256
# ==============================================================================


def test_k4_item11_server_unresponsive_timeout_status_message_and_resume_sha256(tmp_path, monkeypatch):
    lock = threading.Lock()
    stall_cfg = {"armed": True, "stall_after_bytes": 131072}
    release_stall = threading.Event()

    class UnresponsiveHandler(_SingleCloseHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(PAYLOAD_2M)))
            self.send_header("ETag", '"k4-timeout-v1"')
            self.end_headers()

        def do_GET(self):
            rng = (self.headers.get("Range") or "").strip()
            with lock:
                armed = stall_cfg["armed"]
                stall_after = stall_cfg["stall_after_bytes"]
            start, end = 0, len(PAYLOAD_2M) - 1
            use_206 = False
            if rng.startswith("bytes="):
                sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(PAYLOAD_2M) - 1, len(PAYLOAD_2M) - 1)
                use_206 = 0 <= start <= end < len(PAYLOAD_2M)
            view = memoryview(PAYLOAD_2M)[start : end + 1] if use_206 else memoryview(PAYLOAD_2M)
            self.send_response(206 if use_206 else 200)
            self.send_header("Accept-Ranges", "bytes")
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(PAYLOAD_2M)}")
            self.send_header("Content-Length", str(len(view)))
            self.send_header("ETag", '"k4-timeout-v1"')
            self.end_headers()

            if rng == "bytes=0-0":
                self.wfile.write(bytes(view))
                self.wfile.flush()
                return

            sent = 0
            while sent < len(view):
                if armed and sent >= stall_after:
                    # Server hangs silently without sending more bytes or closing socket!
                    release_stall.wait(timeout=5.0)
                    return
                chunk = bytes(view[sent : sent + 32768])
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    return
                sent += len(chunk)

    srv = _QuietServer(("127.0.0.1", 0), UnresponsiveHandler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    port = srv.server_address[1]

    root, app, dl_dir = _create_app(str(tmp_path), max_conns=4, lang="en")
    try:
        # Override engine.download default timeout inside worker via tight preset monkeypatch so test finishes in ~2s
        orig_dl = app.engine.download

        def _fast_timeout_download(*args, **kwargs):
            kwargs["timeout"] = (0.3, 0.35)
            kwargs["max_retries"] = 1
            kwargs["backoff_factor"] = 0.05
            return orig_dl(*args, **kwargs)

        monkeypatch.setattr(app.engine, "download", _fast_timeout_download)

        out_to = os.path.join(dl_dir, "timeout_mp.bin")
        tid = app.queue.add_task(f"http://127.0.0.1:{port}/timeout_mp.bin", out_to)
        task = app.queue.get_task(tid)
        prog_dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid,
            url=task.url,
            output_path=out_to,
            total_bytes=len(PAYLOAD_2M),
            parts=4,
            on_pause=app.pause_task_by_id,
            on_cancel=app.delete_task_by_id,
            on_resume=app.resume_task_by_id,
        )
        app.progress_dialogs[tid] = prog_dlg
        app._run_task_thread(tid, parts=4, progress_dlg=prog_dlg)

        assert _pump_until(app, lambda: task.status == TaskStatus.FAILED and tid not in app.active_threads, timeout_s=15.0)
        assert task.bytes_downloaded >= 256 * 1024
        assert task.resume_supported is True
        expected_en = "Server timed out (no response), resume available"
        assert task.error == expected_en
        assert task.resume_notice == expected_en
        assert app._resume_notice_full_text == expected_en
        assert expected_en in prog_dlg.notice_row.get_full_text()

        app.tree._render_viewport()
        sb_to = app.tree._status_hover_bounds.get(tid)
        assert sb_to is not None
        ev_to = tk.Event()
        ev_to.x = (sb_to["x1"] + sb_to["x2"]) // 2
        ev_to.y = (sb_to["y1"] + sb_to["y2"]) // 2
        ev_to.x_root, ev_to.y_root = 320, 320
        app.tree._on_mouse_move(ev_to)
        assert expected_en in (app.tree._hover_tip_key or "")

        app.tree.selection_set(tid)
        app._sync_contextual_toolbar(allow_animate=False)
        app.root.update()
        snap_to = build_details_snapshot(app, [task], lang="en")
        assert snap_to["has_last_event"] is True
        assert snap_to["last_event_text"] == expected_en

        app.apply_language("id")
        app.root.update()
        assert app._resume_notice_full_text == "Waktu tunggu server habis (tidak merespons), dapat dilanjutkan"
        app.apply_language("en")
        app.root.update()

        # Unstall server -> Resume completes from saved parts and matches SHA-256!
        with lock:
            stall_cfg["armed"] = False
        release_stall.set()
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: task.status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert "Resumed from " in (task.resume_notice or "")
        assert _sha256_file(out_to) == SHA_2M
    finally:
        release_stall.set()
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        srv_th.join(timeout=2.0)
