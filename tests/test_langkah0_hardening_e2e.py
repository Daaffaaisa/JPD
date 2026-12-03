from http.server import BaseHTTPRequestHandler, HTTPServer
import logging
import os
import socketserver
import subprocess
import sys
import threading
import time
import tkinter as tk
import pytest
import requests

from idm_broker.broker import NativeMessageBroker
from idm_core.engine import DownloadEngine
from idm_core.security import (
    CANONICAL_CATEGORIES,
    DANGEROUS_EXEC_EXTS,
    UnsafePathError,
    apply_mark_of_the_web,
    evaluate_filename_security,
    get_final_path_by_handle,
    sanitize_client_filename,
    validate_client_category,
)
from idm_core.stream_fragment import (
    YTDLP_FALLBACK_SEQUENTIAL_NOTICE,
    check_ytdlp_patch_compatibility,
    resolve_fragment_concurrency,
)
from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import DownloadInfoDialog
from idm_gui.settings import settings
from idm_scheduler.queue import DownloadQueue, TaskStatus
from idm_server.server import LocalDownloadServer


class _ThreadedServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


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


def _read_zone_identifier_powershell(file_path: str) -> str:
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            f"Get-Content -LiteralPath '{file_path}' -Stream Zone.Identifier -Raw",
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout


@pytest.mark.timeout(90)
def test_l0_item1_ytdlp_contract_guard_and_out_of_range_fallback_to_sequential(tmp_path, monkeypatch):
    """Item 1 (updated in Langkah 0b): Non-expiring contract + self-test guard + safe fallback to concurrent=1 on contract change."""
    import idm_core.stream_fragment as sf_mod

    # 1. Verify pyproject.toml pins yt-dlp>=2026.10.21 WITHOUT an expiring calendar upper cap
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pyproject_txt = open(os.path.join(root_dir, "pyproject.toml"), encoding="utf-8").read()
    assert "yt-dlp>=2026.10.21" in pyproject_txt
    assert "<2027" not in pyproject_txt

    # 2. Hard contract + self-test check against installed yt-dlp internals (must pass on supported build)
    ok_compat, detail_compat = check_ytdlp_patch_compatibility()
    assert ok_compat is True, f"Installed yt-dlp broke FragmentFD patch contract: {detail_compat}"
    conc_ok, reason_ok = resolve_fragment_concurrency(desired=4)
    assert conc_ok == 4 and reason_ok is None

    # 2b. Future calendar version (e.g. 2099.01.01) MUST NOT expire or downgrade when contract still holds!
    import yt_dlp.version

    monkeypatch.setattr(yt_dlp.version, "__version__", "2099.01.01")
    sf_mod.reset_fragment_self_test_cache()
    conc_future, reason_future = resolve_fragment_concurrency(desired=4)
    assert conc_future == 4 and reason_future is None

    # 3. Simulate future yt-dlp internal contract change -> must NOT crash; must fall back to concurrent=1 with notice
    hls_dir = tmp_path / "hls_fallback"
    hls_dir.mkdir()
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=10:duration=4",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-f",
            "hls",
            "-hls_time",
            "1",
            "-hls_list_size",
            "0",
            "-hls_segment_filename",
            str(hls_dir / "seg_%03d.ts"),
            str(hls_dir / "stream.m3u8"),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    lock = threading.Lock()
    active_segs = 0
    peak_segs = 0

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            nonlocal active_segs, peak_segs
            rel = self.path.lstrip("/").split("?", 1)[0]
            fp = hls_dir / rel
            if not fp.is_file():
                self.send_response(404)
                self.end_headers()
                return
            is_seg = rel.endswith(".ts")
            if is_seg:
                with lock:
                    active_segs += 1
                    peak_segs = max(peak_segs, active_segs)
            try:
                if is_seg:
                    time.sleep(0.06)
                data = fp.read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
            finally:
                if is_seg:
                    with lock:
                        active_segs -= 1

    srv = _ThreadedServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(
        sf_mod,
        "REQUIRED_FRAGMENTFD_PARAMS",
        sf_mod.REQUIRED_FRAGMENTFD_PARAMS + ("future_breaking_param",),
    )
    sf_mod.reset_fragment_self_test_cache()
    conc_fb, reason_fb = resolve_fragment_concurrency(desired=4)
    assert conc_fb == 1 and reason_fb is not None and "future_breaking_param" in reason_fb

    settings.config_path = str(tmp_path / "settings.json")
    settings.data["language"] = "en"
    settings.data["show_complete_dialog"] = False
    settings.data["play_sound_on_complete"] = False
    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir()
    for cat in CANONICAL_CATEGORIES:
        settings.set_category_path(cat, str(dl_dir))

    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)
    app.server.stop()
    try:
        tid = app.queue.add_task(
            f"http://127.0.0.1:{srv.server_address[1]}/stream.m3u8",
            str(dl_dir / "fallback_seq.mp4"),
        )
        t = app.queue.get_task(tid)
        t.is_stream = True
        app.resume_task_by_id(tid)
        assert _pump_until(app, lambda: t.status == TaskStatus.COMPLETED, timeout_s=20.0)
        assert peak_segs == 1, f"Expected fallback to sequential concurrent=1, observed peak={peak_segs}"
        assert t.resume_notice == YTDLP_FALLBACK_SEQUENTIAL_NOTICE
        assert os.path.isfile(t.output_path) and os.path.getsize(t.output_path) > 0
    finally:
        monkeypatch.undo()
        sf_mod.reset_fragment_self_test_cache()
        app.quit_app()
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(60)
def test_l0_item2_client_category_validation_canonical_and_unknown_fallback(tmp_path):
    """Item 2: Client `category` is validated strictly to canonical keys; unknown falls back to 'Umum'."""
    assert validate_client_category("Video") == "Video"
    assert validate_client_category("music") == "Musik"
    assert validate_client_category("Pictures") == "Gambar"
    assert validate_client_category("programs") == "Program"
    assert validate_client_category("Documents") == "Dokumen"
    assert validate_client_category("Compressed") == "Berkas Terkompresi"
    assert validate_client_category("General") == "Umum"

    for hostile_cat in ("..\\SimulatedStartup", "C:\\Windows\\System32", "UnknownCat", None, 42, "   "):
        assert validate_client_category(hostile_cat) == "Umum"

    umum_dir = tmp_path / "CatUmum"
    vid_dir = tmp_path / "CatVideo"
    startup_dir = tmp_path / "SimulatedStartup"
    umum_dir.mkdir()
    vid_dir.mkdir()
    startup_dir.mkdir()

    settings.config_path = str(tmp_path / "settings.json")
    for cat in CANONICAL_CATEGORIES:
        settings.set_category_path(cat, str(umum_dir))
    settings.set_category_path("Video", str(vid_dir))

    # settings.get_category_path itself also refuses to join unknown traversal category names
    fallback_p = settings.get_category_path("..\\SimulatedStartup", default_base=str(tmp_path / "Base"))
    assert "SimulatedStartup" not in fallback_p

    # Broker & LocalDownloadServer enforce canonical category fallback
    q = DownloadQueue()
    broker = NativeMessageBroker()
    r_b = broker.handle_command(
        {
            "action": "download",
            "url": "https://example.org/archive.dat",
            "title": "data.dat",
            "category": "..\\SimulatedStartup",
        },
        queue=q,
    )
    assert r_b["status"] == "ok"
    assert r_b["category"] == "Umum"
    assert os.path.dirname(os.path.realpath(q.get_task(r_b["taskId"]).output_path)) == os.path.realpath(str(umum_dir))

    srv_ipc = LocalDownloadServer(host="127.0.0.1", port=0, queue=q)
    srv_ipc.start()
    try:
        from idm_core.browser_ident import issue_ipc_token

        resp = requests.post(
            f"http://127.0.0.1:{srv_ipc.port}/api/download",
            headers={"X-JPD-Token": issue_ipc_token("chrome")},
            json={
                "url": "https://example.org/item.dat",
                "title": "item.dat",
                "category": "..\\SimulatedStartup",
            },
            timeout=3,
        )
        assert resp.status_code == 200
        t_srv = q.get_task(resp.json()["taskId"])
        assert os.path.dirname(os.path.realpath(t_srv.output_path)) == os.path.realpath(str(umum_dir))
    finally:
        srv_ipc.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junction & GetFinalPathNameByHandleW test requires Windows")
@pytest.mark.timeout(60)
def test_l0_item3_post_open_handle_verification_blocks_toctou_junction_swap(tmp_path):
    """Item 3: Post-open GetFinalPathNameByHandleW verification closes TOCTOU junction swap on single & multi-part."""
    payload = b"SENSITIVE_PAYLOAD_" * 4096

    class RangeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                s_s, e_s = rng.split("=", 1)[1].split("-", 1)
                st = int(s_s) if s_s else 0
                en = min(int(e_s) if e_s else len(payload) - 1, len(payload) - 1)
                body = payload[st : en + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {st}-{en}/{len(payload)}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

    srv = _ThreadedServer(("127.0.0.1", 0), RangeHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/file.bin"

    try:
        # 1. Direct kernel handle test: open file via NTFS junction, prove GetFinalPathNameByHandleW exposes real target
        real_outside = tmp_path / "OutsideTarget"
        real_outside.mkdir()
        junc_dir = tmp_path / "JunctionAlias"
        subprocess.check_call(
            ["cmd", "/c", "mklink", "/J", str(junc_dir), str(real_outside)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            probe_f = junc_dir / "handle_probe.txt"
            with open(probe_f, "wb") as fh:
                resolved_by_handle = get_final_path_by_handle(fh)
            assert os.path.normcase(os.path.dirname(resolved_by_handle)) == os.path.normcase(
                os.path.realpath(str(real_outside))
            )
            probe_f.unlink()
        finally:
            subprocess.call(["cmd", "/c", "rmdir", str(junc_dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # 2. TOCTOU Race on Single-Connection (parts=1) & Multi-Part Merge (parts=4):
        # SafeCat is a normal folder at T=0; a background racer thread swaps the directory into an NTFS junction
        # pointing to OutsideEvil right before file creation!
        for mode_parts in (1, 4):
            safe_cat = tmp_path / f"SafeCat_{mode_parts}"
            outside_evil = tmp_path / f"OutsideEvil_{mode_parts}"
            safe_cat.mkdir()
            outside_evil.mkdir()

            eng = DownloadEngine()
            swapped = threading.Event()

            def _racer_swap(target_file_to_open: str, _mp=mode_parts, _sc=safe_cat, _oe=outside_evil, _ev=swapped):
                # For multi-part (4), swap SafeCat_4 right before final merge open (after parts finished)
                if _mp == 4 and not target_file_to_open.endswith(".merging.tmp"):
                    return
                if _ev.is_set():
                    return
                _ev.set()

                def _swap_in_thread():
                    import shutil

                    target_dir = str(_sc) if _mp == 4 else os.path.dirname(os.path.abspath(target_file_to_open))
                    shutil.rmtree(target_dir, ignore_errors=True)
                    subprocess.check_call(
                        ["cmd", "/c", "mklink", "/J", target_dir, str(_oe)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )

                t_race = threading.Thread(target=_swap_in_thread)
                t_race.start()
                t_race.join(timeout=3.0)

            eng._pre_open_hook = _racer_swap  # type: ignore[attr-defined]
            try:
                res = eng.download(
                    url,
                    str(safe_cat / "victim.bin"),
                    num_parts=mode_parts,
                    task_id=f"toctou_{mode_parts}",
                )
                assert res.success is False, f"Expected TOCTOU junction swap to abort download (parts={mode_parts})"
                assert list(outside_evil.iterdir()) == [], (
                    f"TOCTOU EXPLOIT WROTE INTO JUNCTION TARGET: {list(outside_evil.iterdir())}"
                )
            finally:
                subprocess.call(["cmd", "/c", "rmdir", str(safe_cat)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # 3. Pure post-open GetFinalPathNameByHandleW TOCTOU race:
        # Swap happens AFTER pre-open `verify_directory_not_reparse` already passed and RIGHT BEFORE `builtins.open`
        # creates the kernel handle — proving `GetFinalPathNameByHandleW` catches the hijacked handle & writes 0 bytes!
        pure_safe = tmp_path / "PureHandleSafe"
        pure_evil = tmp_path / "PureHandleEvil"
        pure_safe.mkdir()
        pure_evil.mkdir()
        orig_open = open
        did_pure_swap = threading.Event()

        def _race_right_before_kernel_open(file, mode="r", *args, **kwargs):
            if (
                not did_pure_swap.is_set()
                and isinstance(file, str)
                and "PureHandleSafe" in file
                and "w" in str(mode)
            ):
                did_pure_swap.set()

                def _swap_now():
                    import shutil

                    p_dir = os.path.dirname(os.path.abspath(file.replace("\\\\?\\", "")))
                    shutil.rmtree(p_dir, ignore_errors=True)
                    subprocess.check_call(
                        ["cmd", "/c", "mklink", "/J", p_dir, str(pure_evil)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )

                th_s = threading.Thread(target=_swap_now)
                th_s.start()
                th_s.join(timeout=3.0)
            return orig_open(file, mode, *args, **kwargs)

        import builtins

        builtins.open = _race_right_before_kernel_open  # type: ignore[assignment]
        try:
            eng_pure = DownloadEngine()
            res_pure = eng_pure.download(url, str(pure_safe / "pure_victim.bin"), num_parts=1, task_id="pure1")
            assert did_pure_swap.is_set()
            assert res_pure.success is False
            assert "TOCTOU escape blocked" in (res_pure.error or "")
            assert list(pure_evil.iterdir()) == []
        finally:
            builtins.open = orig_open  # type: ignore[assignment]
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(60)
def test_l0_item4_complete_dangerous_extensions_single_source_server_and_ui(tmp_path):
    """Item 4: All 31 required dangerous extensions + double extensions share one catalog, are never hidden, and warn."""
    required_exts = [
        "exe",
        "scr",
        "com",
        "pif",
        "bat",
        "cmd",
        "ps1",
        "psm1",
        "vbs",
        "vbe",
        "js",
        "jse",
        "wsf",
        "wsh",
        "hta",
        "msi",
        "msp",
        "msix",
        "appx",
        "lnk",
        "url",
        "scf",
        "reg",
        "dll",
        "jar",
        "cpl",
        "inf",
        "application",
        "appref-ms",
        "settingcontent-ms",
        "library-ms",
    ]
    for ext in required_exts:
        assert ext in DANGEROUS_EXEC_EXTS, f"Missing required dangerous extension: {ext}"

    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)
    app.server.stop()
    try:
        for ext in required_exts:
            fname = f"sample_payload.{ext}"
            clean = sanitize_client_filename(fname, url="https://example.org/dl", category="Dokumen")
            assert clean.endswith(f".{ext}"), f"Extension .{ext} was hidden/altered: {clean}"

            # Long >200 char filename still preserves even 17-char '.settingcontent-ms'
            long_clean = sanitize_client_filename("A" * 260 + f".{ext}", url="https://example.org/dl")
            assert len(long_clean) <= 200 and long_clean.endswith(f".{ext}")

            is_susp_core, code_core, _ = evaluate_filename_security(clean)
            is_susp_ui, msg_ui = app._check_file_security(clean)
            assert is_susp_core is True and code_core == "risky_ext", f"Server evaluator missed .{ext}"
            assert is_susp_ui is True and msg_ui, f"UI warning missed .{ext}"

        for dbl in (
            "invoice.pdf.exe",
            "report.docx.settingcontent-ms",
            "photo.jpg.appref-ms",
            "archive.zip.library-ms",
            "sheet.xlsx.psm1",
        ):
            clean_d = sanitize_client_filename(dbl, url="https://example.org/dl", category="Dokumen")
            assert clean_d == dbl
            is_susp_c, code_c, _ = evaluate_filename_security(clean_d)
            is_susp_u, msg_u = app._check_file_security(clean_d)
            assert is_susp_c is True and code_c == "double_ext"
            assert is_susp_u is True and msg_u
    finally:
        app.quit_app()


@pytest.mark.timeout(90)
def test_l0_item5_stream_hd_sanitizes_hostile_titles_and_escapes_percent(tmp_path):
    """Item 5: Stream HD (yt-dlp) sanitizes ..\\, :, RTLO, reserved device names, and escapes % in stem."""
    src_mp4 = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=10:duration=2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(src_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    clip_bytes = src_mp4.read_bytes()

    class ClipHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(clip_bytes)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(clip_bytes)

    srv = _ThreadedServer(("127.0.0.1", 0), ClipHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    clip_url = f"http://127.0.0.1:{srv.server_address[1]}/video.mp4"

    dl_dir = tmp_path / "CategoryVideos"
    outside_dir = tmp_path / "OutsideEscape"
    dl_dir.mkdir()
    outside_dir.mkdir()

    settings.config_path = str(tmp_path / "settings.json")
    settings.data["show_complete_dialog"] = False
    settings.data["play_sound_on_complete"] = False
    for cat in CANONICAL_CATEGORIES:
        settings.set_category_path(cat, str(dl_dir))

    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)
    app.server.stop()
    try:
        hostile_cases = [
            ("..\\OutsideEscape\\CON:zone", "_CON.mp4"),
            ("video_\u202e100%(id)s_test.mp4", "video_100%(id)s_test.mp4"),
        ]
        for raw_bad_name, expected_basename in hostile_cases:
            # Even if task.output_path has raw hostile stem/percent chars, Stream HD worker sanitizes & escapes %
            clean_initial = sanitize_client_filename(raw_bad_name, url=clip_url, category="Video")
            tid = app.queue.add_task(clip_url, os.path.join(str(dl_dir), clean_initial))
            t = app.queue.get_task(tid)
            t.is_stream = True
            app.resume_task_by_id(tid)
            assert _pump_until(app, lambda: t.status == TaskStatus.COMPLETED, timeout_s=20.0)
            assert list(outside_dir.iterdir()) == []
            assert os.path.dirname(os.path.realpath(t.output_path)) == os.path.realpath(str(dl_dir))
            assert os.path.basename(t.output_path) == expected_basename
            assert os.path.isfile(t.output_path) and os.path.getsize(t.output_path) == len(clip_bytes)
    finally:
        app.quit_app()
        srv.shutdown()
        srv.server_close()


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS Zone.Identifier stream test requires Windows")
@pytest.mark.timeout(90)
def test_l0_item6_mark_of_the_web_zone_identifier_all_paths_no_query_or_userinfo(tmp_path, monkeypatch, caplog):
    """Item 6: Zone.Identifier written on multi-part, single-conn, and Stream HD without query/userinfo, read via PowerShell."""
    src_mp4 = tmp_path / "motw_stream.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x90:rate=10:duration=2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(src_mp4),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    payload = src_mp4.read_bytes() + (b"MOTW_PAD_" * 2048)

    class DualModeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_HEAD(self):
            is_no_range = self.path.startswith("/single/")
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Accept-Ranges", "none" if is_no_range else "bytes")
            self.send_header("Connection", "close")
            self.end_headers()

        def do_GET(self):
            is_no_range = self.path.startswith("/single/")
            rng = self.headers.get("Range")
            if not is_no_range and rng and rng.startswith("bytes="):
                s_s, e_s = rng.split("=", 1)[1].split("-", 1)
                st = int(s_s) if s_s else 0
                en = min(int(e_s) if e_s else len(payload) - 1, len(payload) - 1)
                chunk = payload[st : en + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {st}-{en}/{len(payload)}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(chunk)
                return
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "none" if is_no_range else "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

    srv = _ThreadedServer(("127.0.0.1", 0), DualModeHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]

    dl_dir = tmp_path / "MOTWDownloads"
    dl_dir.mkdir()
    settings.config_path = str(tmp_path / "settings.json")
    settings.data["show_complete_dialog"] = False
    settings.data["play_sound_on_complete"] = False
    settings.set_write_motw(True)
    for cat in CANONICAL_CATEGORIES:
        settings.set_category_path(cat, str(dl_dir))

    secret_ref = "https://portalUser:portalPass@portal.example.org/downloads/page?session=SESS_SECRET_999#frag"
    eng = DownloadEngine()

    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)
    app.server.stop()
    try:
        # 1. Multi-part path
        mp_out = str(dl_dir / "multipart_file.bin")
        mp_url = f"http://alice:TOPSECRET_PW@127.0.0.1:{port}/multi/pkg.bin?token=QUERY_TOKEN_123&sig=abc#hash"
        res_mp = eng.download(mp_url, mp_out, num_parts=4, headers={"Referer": secret_ref}, task_id="motw_mp")
        assert res_mp.success is True

        # 2. Single-connection path
        sc_out = str(dl_dir / "single_file.bin")
        sc_url = f"http://bob:PW2@127.0.0.1:{port}/single/pkg.bin?api_key=SINGLE_SECRET_456"
        res_sc = eng.download(sc_url, sc_out, num_parts=4, headers={"Referer": secret_ref}, task_id="motw_sc")
        assert res_sc.success is True

        # 3. Stream HD (yt-dlp) path
        st_out = str(dl_dir / "stream_motw.mp4")
        st_url = f"http://127.0.0.1:{port}/multi/clip.mp4?stream_tok=STREAM_SECRET_789"
        tid_st = app.queue.add_task(st_url, st_out)
        t_st = app.queue.get_task(tid_st)
        t_st.is_stream = True
        app.task_referers[tid_st] = secret_ref
        app.resume_task_by_id(tid_st)
        assert _pump_until(app, lambda: t_st.status == TaskStatus.COMPLETED, timeout_s=20.0)

        expected_checks = [
            (mp_out, f"http://127.0.0.1:{port}/multi/pkg.bin"),
            (sc_out, f"http://127.0.0.1:{port}/single/pkg.bin"),
            (t_st.output_path, f"http://127.0.0.1:{port}/multi/clip.mp4"),
        ]
        for fpath, exp_host_url in expected_checks:
            ads_txt = _read_zone_identifier_powershell(fpath)
            assert "[ZoneTransfer]" in ads_txt, f"Missing [ZoneTransfer] on {fpath}: {ads_txt!r}"
            assert "ZoneId=3" in ads_txt
            assert f"HostUrl={exp_host_url}" in ads_txt
            assert "ReferrerUrl=https://portal.example.org/downloads/page" in ads_txt
            for forbidden_leak in (
                "?",
                "#",
                "alice",
                "TOPSECRET_PW",
                "bob",
                "PW2",
                "portalUser",
                "portalPass",
                "QUERY_TOKEN_123",
                "SINGLE_SECRET_456",
                "STREAM_SECRET_789",
                "SESS_SECRET_999",
            ):
                assert forbidden_leak not in ads_txt, f"Leaked {forbidden_leak!r} in Zone.Identifier: {ads_txt!r}"

        # 4. Never overwrite pre-existing Zone.Identifier
        pre_file = dl_dir / "already_tagged.bin"
        pre_file.write_bytes(b"DATA")
        with open(f"{pre_file}:Zone.Identifier", "wb") as fh_ads:
            fh_ads.write(b"[ZoneTransfer]\r\nZoneId=4\r\nCustomMarker=KEEP_ME\r\n")
        wrote = apply_mark_of_the_web(str(pre_file), host_url="https://example.org/new?tok=1")
        assert wrote is False
        kept_txt = _read_zone_identifier_powershell(str(pre_file))
        assert "ZoneId=4" in kept_txt and "CustomMarker=KEEP_ME" in kept_txt

        # 5. Hidden setting `write_motw_zone_identifier = False` disables writing ADS
        settings.set_write_motw(False)
        disabled_out = str(dl_dir / "motw_disabled.bin")
        res_dis = eng.download(mp_url, disabled_out, num_parts=2, task_id="motw_dis")
        assert res_dis.success is True
        assert _read_zone_identifier_powershell(disabled_out) == ""
        settings.set_write_motw(True)

        # 6. Simulated FAT32/exFAT (OSError EINVAL on `:Zone.Identifier`) fails silently at DEBUG level
        fat_sim = dl_dir / "fat32_simulated.bin"
        fat_sim.write_bytes(b"FATDATA")
        orig_open = open

        def _fake_fat_open(p, *a, **kw):
            if isinstance(p, str) and p.endswith(":Zone.Identifier"):
                raise OSError(22, "Invalid argument (simulated FAT32/exFAT without ADS)")
            return orig_open(p, *a, **kw)

        monkeypatch.setattr("builtins.open", _fake_fat_open)
        with caplog.at_level(logging.DEBUG, logger="idm_core.security"):
            ok_fat = apply_mark_of_the_web(str(fat_sim), host_url="https://example.org/f.bin", enabled=True)
        assert ok_fat is False
        assert any("Skipping Zone.Identifier" in rec.message and rec.levelno == logging.DEBUG for rec in caplog.records)
    finally:
        settings.set_write_motw(True)
        app.quit_app()
        srv.shutdown()
        srv.server_close()
