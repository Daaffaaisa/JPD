import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import socketserver
import subprocess
import threading
import time
import tkinter as tk
import pytest

from idm_core.stream_fragment import (
    HONEST_FRAGMENT_RESTART_NOTICE,
    UNRELIABLE_FRAGMENT_REASON,
    verify_fragment_resume_files,
)
from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import DownloadProgressDialog
from idm_gui.settings import settings
from idm_scheduler.queue import TaskStatus


class _ThreadedHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


def _ffprobe_info(path: str) -> dict:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,nb_read_packets",
            "-count_packets",
            "-of",
            "json",
            path,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    streams = data.get("streams") or []
    packets = {
        s.get("codec_type"): int(s.get("nb_read_packets") or 0)
        for s in streams
        if s.get("codec_type")
    }
    return {"duration": dur, "packets": packets, "stream_count": len(streams)}


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _pump_until(app: IDMGUIApp, pred, timeout_s: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app._drain_main_callbacks()
            app._tick_ui()
            app.root.update()
        except Exception:
            pass
        if pred():
            return True
        time.sleep(0.02)
    return False


def _configure_isolated_app(tmp_path):
    settings.config_path = str(tmp_path / "settings.json")
    settings.data["language"] = "en"
    settings.data["show_complete_dialog"] = False
    settings.data["play_sound_on_complete"] = False
    out_dir = tmp_path / "Downloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    for cat in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat, str(out_dir))
    settings._save()

    root = tk.Tk()
    root.geometry("1100x700+30+30")
    app = IDMGUIApp(root)
    app.server.stop()
    root.update()
    return root, app, out_dir


@pytest.mark.timeout(120)
def test_ytdlp_case1_hls_4x_draining_pause_and_lossless_resume(tmp_path):
    """Case 1: Concurrent fragmented HLS (`concurrent_fragment_downloads = 4`) + Draining Pause.

    Proves:
    - Peak concurrent segment downloads > 1 and <= 4 (4x concurrency active).
    - Draining Pause finishes in-flight fragments cleanly and leaves `.ytdl` and `.part` 100% consistent.
    - Resume skips all already-drained segments (0 duplicate fetches of drained segments).
    - Resumed `.mp4` has identical SHA-256 AND identical `ffprobe` duration & packet counts as unpaused source!
    """
    hls_dir = tmp_path / "hls_src"
    hls_dir.mkdir()
    playlist_path = hls_dir / "stream.m3u8"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=15:duration=12",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=12",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "15",
            "-keyint_min",
            "15",
            "-sc_threshold",
            "0",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-f",
            "hls",
            "-hls_time",
            "1",
            "-hls_list_size",
            "0",
            "-hls_segment_filename",
            str(hls_dir / "seg_%03d.ts"),
            str(playlist_path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    stats_lock = threading.Lock()
    active_seg_reqs = 0
    peak_seg_reqs = 0
    phase = {"mode": "ref"}  # 'ref' -> 'before_pause' -> 'after_resume'
    reqs_before_pause: dict[str, int] = {}
    reqs_after_resume: dict[str, int] = {}

    class HLSHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            nonlocal active_seg_reqs, peak_seg_reqs
            rel = self.path.lstrip("/").split("?", 1)[0]
            fpath = hls_dir / rel
            if not fpath.is_file():
                self.send_response(404)
                self.send_header("Connection", "close")
                self.end_headers()
                return

            is_seg = rel.endswith(".ts")
            if is_seg:
                with stats_lock:
                    active_seg_reqs += 1
                    if active_seg_reqs > peak_seg_reqs:
                        peak_seg_reqs = active_seg_reqs
                    if phase["mode"] == "before_pause":
                        reqs_before_pause[rel] = reqs_before_pause.get(rel, 0) + 1
                    elif phase["mode"] == "after_resume":
                        reqs_after_resume[rel] = reqs_after_resume.get(rel, 0) + 1

            try:
                if is_seg and phase["mode"] != "ref":
                    time.sleep(0.14)
                body = fpath.read_bytes()
                ctype = "application/vnd.apple.mpegurl" if rel.endswith(".m3u8") else "video/MP2T"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
            finally:
                if is_seg:
                    with stats_lock:
                        active_seg_reqs -= 1

    srv = _ThreadedHTTPServer(("127.0.0.1", 0), HLSHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    m3u8_url = f"http://127.0.0.1:{srv.server_address[1]}/stream.m3u8"

    root, app, out_dir = _configure_isolated_app(tmp_path)
    try:
        # 1. Download unpaused reference from exact same HLS stream via IDMGUIApp
        ref_out = str(out_dir / "ref_unpaused.mp4")
        ref_tid = app.queue.add_task(m3u8_url, ref_out)
        ref_task = app.queue.get_task(ref_tid)
        ref_task.is_stream = True
        app.resume_task_by_id(ref_tid)
        assert _pump_until(app, lambda: app.queue.get_task(ref_tid).status == TaskStatus.COMPLETED, timeout_s=25.0)
        assert os.path.isfile(ref_task.output_path)

        # 2. Download with Pause -> Draining Pause -> Resume
        with stats_lock:
            peak_seg_reqs = 0
            phase["mode"] = "before_pause"

        res_out = str(out_dir / "paused_resumed.mp4")
        tid = app.queue.add_task(m3u8_url, res_out)
        task = app.queue.get_task(tid)
        task.is_stream = True
        app.resume_task_by_id(tid)

        # Wait until at least 3 segments have started/downloaded, then Pause
        assert _pump_until(
            app,
            lambda: task.bytes_downloaded > 0 and sum(reqs_before_pause.values()) >= 4,
            timeout_s=15.0,
        )
        app.pause_task_by_id(tid)

        # Wait for Draining Pause background thread to finish draining in-flight segments
        assert _pump_until(
            app,
            lambda: tid not in app.active_threads and task.status == TaskStatus.PAUSED,
            timeout_s=10.0,
        )

        # Prove 4x concurrency was used and .ytdl + .part on disk are strictly consistent
        assert 2 <= peak_seg_reqs <= 4, f"Expected 4x concurrent HLS fragment downloads, observed peak={peak_seg_reqs}"
        ok_v, reason_v, drained_idx, drained_bytes = verify_fragment_resume_files(res_out, f"{res_out}.part")
        assert ok_v, f"Expected consistent .ytdl/.part after draining pause, got: {reason_v}"
        assert 2 <= drained_idx < 12, f"Expected partial drained index in 2..11, got {drained_idx}"
        assert drained_bytes > 0

        # Switch phase and Resume
        with stats_lock:
            phase["mode"] = "after_resume"

        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: app.queue.get_task(tid).status == TaskStatus.COMPLETED, timeout_s=25.0)

        # Verify Resume notice (NOT restart) and zero re-requests of already-drained fragments 0..drained_idx-1
        assert (task.resume_notice or "").startswith("Resumed from"), f"Unexpected notice: {task.resume_notice!r}"
        for idx_done in range(drained_idx):
            seg_name = f"seg_{idx_done:03d}.ts"
            assert reqs_after_resume.get(seg_name, 0) == 0, f"Drained segment {seg_name} was re-downloaded on resume!"

        # Prove ZERO lost fragments: exact SHA-256 AND exact ffprobe duration + packet counts!
        ref_probe = _ffprobe_info(ref_task.output_path)
        res_probe = _ffprobe_info(task.output_path)
        assert abs(res_probe["duration"] - ref_probe["duration"]) < 0.001
        assert res_probe["packets"] == ref_probe["packets"]
        assert _sha256_file(task.output_path) == _sha256_file(ref_task.output_path)
    finally:
        app.quit_app()
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(120)
def test_ytdlp_case2_stalled_fragment_drain_timeout_performs_honest_track_restart(tmp_path):
    """Case 2: Multi-track HLS where Track 1 (video) finishes 100%, Track 2 (audio) stalls past drain timeout on Pause.

    Proves:
    - Pause times out cleanly without hanging forever and marks fragment state unreliable.
    - On Resume, Track 1 (100% completed `.f*.mp4` file) is PRESERVED (0 video segment re-downloads!).
    - Incomplete Track 2 is restarted cleanly from segment 0.
    - Exact notice `"Fragmented stream cannot resume reliably, restarting this track"` (and ID translation)
      is visible in Status Bar, Progress Dialog `DialogNoticeRow`, Row Tooltip, and `DetailsPanel` `Last event`.
    """
    hls_dir = tmp_path / "hls_multitrack"
    hls_dir.mkdir()

    # Generate 6s video-only HLS playlist
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=15:duration=6",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "15",
            "-keyint_min",
            "15",
            "-f",
            "hls",
            "-hls_time",
            "1",
            "-hls_list_size",
            "0",
            "-hls_segment_filename",
            str(hls_dir / "v_%03d.ts"),
            str(hls_dir / "video.m3u8"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # Generate 6s audio-only HLS playlist
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=660:sample_rate=44100:duration=6",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            "-f",
            "hls",
            "-hls_time",
            "1",
            "-hls_list_size",
            "0",
            "-hls_segment_filename",
            str(hls_dir / "a_%03d.ts"),
            str(hls_dir / "audio.m3u8"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # Write HLS Master Playlist referencing separate video + audio renditions
    (hls_dir / "master.m3u8").write_text(
        "#EXTM3U\n"
        "#EXT-X-VERSION:3\n"
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="aud",NAME="MainAudio",DEFAULT=YES,AUTOSELECT=YES,URI="audio.m3u8"\n'
        '#EXT-X-STREAM-INF:BANDWIDTH=600000,RESOLUTION=320x180,CODECS="avc1.42e01e,mp4a.40.2",AUDIO="aud"\n'
        "video.m3u8\n",
        encoding="utf-8",
    )

    stall_audio = threading.Event()
    stall_audio.set()
    entered_stalled_audio = threading.Event()
    req_lock = threading.Lock()
    video_seg_requests = 0
    audio_seg_requests = 0

    class MasterHLSHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            nonlocal video_seg_requests, audio_seg_requests
            rel = self.path.lstrip("/").split("?", 1)[0]
            fpath = hls_dir / rel
            if not fpath.is_file():
                self.send_response(404)
                self.send_header("Connection", "close")
                self.end_headers()
                return

            if rel.startswith("v_") and rel.endswith(".ts"):
                with req_lock:
                    video_seg_requests += 1
            elif rel.startswith("a_") and rel.endswith(".ts"):
                with req_lock:
                    audio_seg_requests += 1
                if stall_audio.is_set() and rel in ("a_002.ts", "a_003.ts"):
                    entered_stalled_audio.set()
                    # Stall past app._stream_frag_drain_timeout_s (0.45s), then release cleanly
                    deadline_s = time.monotonic() + 1.4
                    while stall_audio.is_set() and time.monotonic() < deadline_s:
                        time.sleep(0.03)
                else:
                    time.sleep(0.04)

            body = fpath.read_bytes()
            ctype = "application/vnd.apple.mpegurl" if rel.endswith(".m3u8") else "video/MP2T"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    srv = _ThreadedHTTPServer(("127.0.0.1", 0), MasterHLSHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    master_url = f"http://127.0.0.1:{srv.server_address[1]}/master.m3u8"

    root, app, out_dir = _configure_isolated_app(tmp_path)
    app._stream_frag_drain_timeout_s = 0.45  # Fast deterministic drain timeout for stalled fragment test
    try:
        out_file = str(out_dir / "multitrack_honest.mp4")
        tid = app.queue.add_task(master_url, out_file)
        task = app.queue.get_task(tid)
        task.is_stream = True

        prog_dlg = DownloadProgressDialog(
            parent=root,
            task_id=tid,
            url=master_url,
            output_path=out_file,
            total_bytes=0,
            parts=4,
            resume_supported=True,
            on_pause=lambda t: app.pause_task_by_id(t),
            on_cancel=lambda t: app.delete_task_by_id(t),
            on_resume=lambda t: app.resume_task_by_id(t),
        )
        app.progress_dialogs[tid] = prog_dlg

        app.resume_task_by_id(tid)

        # Wait until Track 1 (video) is 100% completed on disk AND Track 2 (audio) hits the stalled segment
        def _video_done_and_audio_stalled():
            if not entered_stalled_audio.is_set():
                return False
            return any(
                f.startswith("multitrack_honest.f")
                and ".part" not in f
                and not f.endswith(".ytdl")
                for f in os.listdir(out_dir)
            )

        assert _pump_until(app, _video_done_and_audio_stalled, timeout_s=20.0)
        completed_video_tracks = [
            f
            for f in os.listdir(out_dir)
            if f.startswith("multitrack_honest.f") and ".part" not in f and not f.endswith(".ytdl")
        ]
        assert len(completed_video_tracks) == 1

        # Trigger Pause -> drain will time out after 0.45s while a_002/a_003 is stalled
        t_pause0 = time.monotonic()
        app.pause_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: tid not in app.active_threads and task.status == TaskStatus.PAUSED,
            timeout_s=6.0,
        )
        pause_elapsed = time.monotonic() - t_pause0
        assert pause_elapsed < 3.0
        assert task.engine_resume_reason == UNRELIABLE_FRAGMENT_REASON
        # Completed video track MUST still exist on disk after Pause
        assert (out_dir / completed_video_tracks[0]).is_file()

        # Unstall audio on server and record video segment request count before Resume
        stall_audio.clear()
        # Wait briefly for stalled background executor HTTP request (if any) to close
        time.sleep(0.25)
        with req_lock:
            video_reqs_before_resume = video_seg_requests

        # Select row and open DetailsPanel so we also verify Last event UI
        app._tick_ui()
        app.tree.selection_set(tid)
        app._details_dismissed = False
        app._details_dismissed_overlay = False
        app._sync_contextual_toolbar(allow_animate=False)

        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: app.queue.get_task(tid).status == TaskStatus.COMPLETED, timeout_s=25.0)
        app._tick_ui()
        root.update()

        with req_lock:
            video_reqs_after_resume = video_seg_requests

        # 1. Completed Track 1 was NOT re-downloaded!
        assert video_reqs_after_resume == video_reqs_before_resume, (
            f"Completed video track was re-downloaded! before={video_reqs_before_resume}, after={video_reqs_after_resume}"
        )

        # 2. Exact Honest Restart notice visible across all UI surfaces + Indonesian translation
        from idm_gui.details_panel import build_details_snapshot

        assert task.resume_notice == HONEST_FRAGMENT_RESTART_NOTICE
        assert app._resume_notice_raw == HONEST_FRAGMENT_RESTART_NOTICE
        assert HONEST_FRAGMENT_RESTART_NOTICE in (prog_dlg._raw_notice_text or "")
        row_meta = (app.tree.item(tid) or {}).get("meta") or {}
        assert row_meta.get("resume_notice") == HONEST_FRAGMENT_RESTART_NOTICE
        snap_en = build_details_snapshot(app, [task], lang="en")
        assert snap_en["last_event_text"] == HONEST_FRAGMENT_RESTART_NOTICE
        snap_id = build_details_snapshot(app, [task], lang="id")
        assert snap_id["last_event_text"] == "Aliran berfragmen tidak dapat dilanjutkan dengan andal, mengulang trek ini"
        assert (
            app._translate_resume_notice(HONEST_FRAGMENT_RESTART_NOTICE, lang="id")
            == "Aliran berfragmen tidak dapat dilanjutkan dengan andal, mengulang trek ini"
        )

        # 3. Merged output has BOTH video and audio streams and full ~6s duration
        merged_probe = _ffprobe_info(task.output_path)
        assert merged_probe["stream_count"] == 2
        assert "video" in merged_probe["packets"] and "audio" in merged_probe["packets"]
        assert abs(merged_probe["duration"] - 6.0) < 0.25
    finally:
        stall_audio.clear()
        app.quit_app()
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(90)
def test_ytdlp_case3_progressive_single_http_stream_resumes_via_range_without_restart(tmp_path):
    """Case 3: Progressive single HTTP file via `yt-dlp` (e.g. Shorts / direct `.mp4`).

    Proves:
    - Pauses immediately without fragment drain delay, preserving `<stem>.mp4.part` (no `.ytdl`).
    - Resumes via HTTP `206 Partial Content` (`Range: bytes=<offset>-`) without restarting from 0.
    - Emits `"Resumed from XX.X%"` and produces exact SHA-256 + `ffprobe` duration match.
    """
    src_mp4 = tmp_path / "progressive_source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180:rate=24:duration=8",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=520:sample_rate=44100:duration=8",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-b:v",
            "900k",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(src_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    payload = src_mp4.read_bytes()
    src_sha = _sha256_file(str(src_mp4))
    src_probe = _ffprobe_info(str(src_mp4))

    range_headers_seen: list[str] = []
    full_200_count = 0

    class ProgressiveMP4Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")
            self.end_headers()

        def do_GET(self):
            nonlocal full_200_count
            rng = self.headers.get("Range")
            start = 0
            end = len(payload) - 1
            if rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",", 1)[0].strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str) if s_str else 0
                end = int(e_str) if e_str else len(payload) - 1
                end = min(end, len(payload) - 1)
                if start > 0:
                    range_headers_seen.append(rng)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
            else:
                full_200_count += 1
                self.send_response(200)

            chunk_total = end - start + 1
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(chunk_total))
            self.send_header("Connection", "close")
            self.end_headers()

            pos = start
            step = 32768
            while pos <= end:
                piece = payload[pos : min(end + 1, pos + step)]
                try:
                    self.wfile.write(piece)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                pos += len(piece)
                time.sleep(0.035)

    srv = _ThreadedHTTPServer(("127.0.0.1", 0), ProgressiveMP4Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    prog_url = f"http://127.0.0.1:{srv.server_address[1]}/shorts_clip.mp4"

    root, app, out_dir = _configure_isolated_app(tmp_path)
    try:
        out_path = str(out_dir / "shorts_progressive.mp4")
        tid = app.queue.add_task(prog_url, out_path)
        task = app.queue.get_task(tid)
        # Force stream pipeline (`yt-dlp` direct HTTP progressive download)
        task.is_stream = True

        app.resume_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: len(payload) * 0.18 <= task.bytes_downloaded < len(payload) * 0.80,
            timeout_s=15.0,
        )

        t0 = time.monotonic()
        app.pause_task_by_id(tid)
        assert _pump_until(
            app,
            lambda: tid not in app.active_threads and task.status == TaskStatus.PAUSED,
            timeout_s=3.0,
        )
        assert (time.monotonic() - t0) < 1.2
        part_file = f"{out_path}.part"
        assert os.path.isfile(part_file)
        paused_size = os.path.getsize(part_file)
        assert 0 < paused_size < len(payload)
        assert not os.path.exists(f"{out_path}.ytdl")

        # Resume -> must issue Range: bytes=<paused_size>- and NOT restart from 0
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: app.queue.get_task(tid).status == TaskStatus.COMPLETED, timeout_s=20.0)

        assert len(range_headers_seen) >= 1, "Expected HTTP Range request with start > 0 on progressive yt-dlp resume"
        assert any(rng.startswith(f"bytes={paused_size}-") for rng in range_headers_seen), (
            f"Expected Range starting at {paused_size}, saw {range_headers_seen}"
        )
        assert (task.resume_notice or "").startswith("Resumed from"), f"Unexpected notice: {task.resume_notice!r}"
        assert _sha256_file(task.output_path) == src_sha
        out_probe = _ffprobe_info(task.output_path)
        assert abs(out_probe["duration"] - src_probe["duration"]) < 0.001
    finally:
        app.quit_app()
        srv.shutdown()
        srv.server_close()
