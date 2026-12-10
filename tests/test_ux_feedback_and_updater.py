"""Regression & E2E tests for the 5 real-world testing fixes:
1. Video downloads without ffmpeg + blob: URL fallback in extension.
2. Progress modal close options (keep downloading in background vs stop & close).
3. Clean install folder removal on uninstall + /AUTOUPDATE support in installer.iss.
4. GitHub Releases auto-updater (semver, SHA-256 verification, loopback download, Settings UI).
5. Split notification settings (download notifications vs system tray/other notifications).
"""

from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import threading
import time
import tkinter as tk
import tomllib
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Video downloads without ffmpeg + blob: URL fallback
# ---------------------------------------------------------------------------

def test_video_download_no_ffmpeg_format_and_stream_detection(monkeypatch):
    from jpd_core.stream_fragment import (
        build_ytdlp_format_opts,
        is_stream_video_url,
        resolve_ffmpeg_executable,
    )

    monkeypatch.setenv("JPD_FFMPEG_PATH", "none")
    assert resolve_ffmpeg_executable() is None

    no_ff_opts = build_ytdlp_format_opts(None)
    assert "merge_output_format" not in no_ff_opts
    assert "+" not in no_ff_opts["format"]
    assert no_ff_opts["extractor_args"]["youtube"]["player_client"] == ["android", "web"]

    with_ff_opts = build_ytdlp_format_opts(r"C:\Tools\ffmpeg.exe")
    assert with_ff_opts["merge_output_format"] == "mp4"
    assert "+" in with_ff_opts["format"]
    assert with_ff_opts["ffmpeg_location"].lower().endswith("tools")

    assert is_stream_video_url("https://www.youtube.com/watch?v=jNQXAC9IVRw") is True
    assert is_stream_video_url("https://www.instagram.com/reel/abc123/") is True
    assert is_stream_video_url("https://x.com/user/status/123456") is True
    assert is_stream_video_url("https://cdn.example.com/playlist.m3u8") is True
    assert is_stream_video_url("https://video.example.com/watch/999", is_media_page=True) is True
    assert is_stream_video_url("https://cdn.example.com/archive.zip", is_media_page=True) is False
    assert is_stream_video_url("https://cdn.example.com/movie.mp4", is_media_page=True) is False


def test_extension_content_js_avoids_blob_dispatch():
    content_js = (REPO_ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    assert "isHttpUrl" in content_js
    assert 'action: "get_media"' in content_js
    assert "is_media_page: true" in content_js

    bg_js = (REPO_ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    assert "is_media_page: Boolean(isMediaPage)" in bg_js


# ---------------------------------------------------------------------------
# 2. Progress modal close options
# ---------------------------------------------------------------------------

def test_progress_dialog_close_options_active_vs_finished():
    from jpd_gui.dialog_progress import DownloadProgressDialog

    root = tk.Tk()
    root.withdraw()
    try:
        # Case A: Active download -> clicking X shows prompt; choosing "background" closes without pausing
        paused_ids: list[str] = []
        closed_ids: list[str] = []
        dlg = DownloadProgressDialog(
            root,
            task_id="t-bg",
            url="https://example.com/file.bin",
            output_path=r"C:\Downloads\file.bin",
            total_bytes=1024 * 1024,
            on_pause=lambda tid: paused_ids.append(tid),
            on_close=lambda tid: closed_ids.append(tid),
        )
        root.update()
        dlg._on_user_close_request()
        root.update()
        confirm = getattr(dlg, "_close_confirm_dlg", None)
        assert confirm is not None and confirm.top.winfo_exists()
        assert dlg._closed is False

        # Cancel keeps modal open
        confirm._on_cancel()
        root.update()
        assert dlg._closed is False
        assert paused_ids == []

        # Background keeps downloading (no pause), closes modal
        dlg._on_user_close_request()
        root.update()
        dlg._close_confirm_dlg._on_background()
        root.update()
        assert dlg._closed is True
        assert paused_ids == []
        assert closed_ids == ["t-bg"]

        # Case B: Choosing "stop" calls on_pause AND closes modal
        paused_ids2: list[str] = []
        dlg2 = DownloadProgressDialog(
            root,
            task_id="t-stop",
            url="https://example.com/file2.bin",
            output_path=r"C:\Downloads\file2.bin",
            total_bytes=1024 * 1024,
            on_pause=lambda tid: paused_ids2.append(tid),
        )
        root.update()
        dlg2._on_user_close_request()
        root.update()
        dlg2._close_confirm_dlg._on_stop()
        root.update()
        assert dlg2._closed is True
        assert paused_ids2 == ["t-stop"]

        # Case C: Already paused/completed -> clicking X closes immediately with no prompt
        dlg3 = DownloadProgressDialog(
            root,
            task_id="t-done",
            url="https://example.com/done.bin",
            output_path=r"C:\Downloads\done.bin",
            total_bytes=100,
        )
        dlg3.set_paused()
        root.update()
        dlg3._on_user_close_request()
        root.update()
        assert dlg3._closed is True
        assert getattr(dlg3, "_close_confirm_dlg", None) is None
    finally:
        root.destroy()


# ---------------------------------------------------------------------------
# 3. Clean install folder removal on uninstall + /AUTOUPDATE in installer.iss
# ---------------------------------------------------------------------------

def test_installer_iss_clean_dir_uninstall_and_autoupdate_contract():
    iss = (REPO_ROOT / "packaging" / "windows" / "installer.iss").read_text(encoding="utf-8")
    assert 'Type: dirifempty; Name: "{app}"' in iss
    assert 'Type: filesandordirs; Name: "{app}\\manifests"' in iss
    assert "RemoveDir(AppDir)" in iss
    assert "IsAutoUpdate" in iss
    assert "ShouldRunInitialApply" in iss
    assert "/AUTOUPDATE" in iss


# ---------------------------------------------------------------------------
# 4. GitHub Releases auto-updater (semver, loopback download, SHA-256)
# ---------------------------------------------------------------------------

def test_updater_version_comparison_and_sha256_parsing():
    from jpd_core.updater import (
        APP_VERSION,
        is_newer_version,
        is_trusted_release_url,
        parse_sha256_sums,
    )

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert APP_VERSION == pyproject["project"]["version"]

    assert is_newer_version("v1.0.1", "1.0.0") is True
    assert is_newer_version("1.1.0", "1.0.0") is True
    assert is_newer_version("1.0.0", "1.0.0") is False
    assert is_newer_version("0.9.9", "1.0.0") is False
    assert is_newer_version("1.0.1", "1.0.1-rc1") is True
    assert is_newer_version("1.0.1-rc1", "1.0.1") is False

    assert is_trusted_release_url("https://github.com/Daaffaaisa/JPD/releases/download/v1.0.1/JustPressDownload-Setup-1.0.1.exe") is True
    assert is_trusted_release_url("http://evil.example.com/Setup.exe") is False
    assert is_trusted_release_url("https://evil.example.com/Setup.exe") is False

    digest = "a" * 64
    sums_txt = f"{digest}  JustPressDownload-Setup-1.0.1.exe\n{'b'*64}  other.zip\n"
    assert parse_sha256_sums(sums_txt, "JustPressDownload-Setup-1.0.1.exe") == digest
    assert parse_sha256_sums(sums_txt, "missing.exe") == ""


def test_updater_end_to_end_loopback_with_sha256_verification(tmp_path: Path):
    from jpd_core.updater import check_for_updates, download_update_installer

    fake_exe_bytes = b"MZ" + (b"\x90" * 4096)
    good_sha = hashlib.sha256(fake_exe_bytes).hexdigest()
    bad_sha = "0" * 64
    mode = {"tamper_sha": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            base = f"http://127.0.0.1:{self.server.server_port}"
            if self.path == "/releases/latest":
                body = json.dumps({
                    "tag_name": "v1.0.1",
                    "html_url": f"{base}/releases/tag/v1.0.1",
                    "body": "Bug fixes",
                    "draft": False,
                    "prerelease": False,
                    "assets": [
                        {
                            "name": "JustPressDownload-Setup-1.0.1.exe",
                            "size": len(fake_exe_bytes),
                            "browser_download_url": f"{base}/dl/JustPressDownload-Setup-1.0.1.exe",
                        },
                        {
                            "name": "SHA256SUMS.txt",
                            "size": 120,
                            "browser_download_url": f"{base}/dl/SHA256SUMS.txt",
                        },
                    ],
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/dl/SHA256SUMS.txt":
                h = bad_sha if mode["tamper_sha"] else good_sha
                body = f"{h}  JustPressDownload-Setup-1.0.1.exe\n".encode("utf-8")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/dl/JustPressDownload-Setup-1.0.1.exe":
                self.send_response(200)
                self.send_header("Content-Length", str(len(fake_exe_bytes)))
                self.end_headers()
                self.wfile.write(fake_exe_bytes)
            else:
                self.send_response(404)
                self.end_headers()

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        api_url = f"http://127.0.0.1:{srv.server_port}/releases/latest"
        res = check_for_updates("1.0.0", api_url=api_url)
        assert res.ok is True
        assert res.update_available is True
        assert res.latest_version == "1.0.1"
        assert res.expected_sha256 == good_sha

        progress_calls: list[tuple[int, int]] = []
        dl_path = download_update_installer(
            res,
            dest_dir=str(tmp_path),
            progress_cb=lambda d, t: progress_calls.append((d, t)),
        )
        assert Path(dl_path).is_file()
        assert Path(dl_path).read_bytes() == fake_exe_bytes
        assert progress_calls and progress_calls[-1][0] == len(fake_exe_bytes)

        # Tampered SHA-256 must be rejected and not leave a corrupt file behind
        mode["tamper_sha"] = True
        res_bad = check_for_updates("1.0.0", api_url=api_url)
        assert res_bad.expected_sha256 == bad_sha
        with pytest.raises(ValueError, match="SHA-256"):
            download_update_installer(res_bad, dest_dir=str(tmp_path / "bad"))
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------------------
# 5. Split notification settings + OptionsDialog persistence
# ---------------------------------------------------------------------------

def test_split_notification_settings_and_options_dialog(tmp_path: Path):
    from jpd_gui.dialog_options import OptionsDialog
    from jpd_gui.settings import SettingsManager

    cfg_path = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg_path))
    assert sm.get_notify_download_events() is True
    assert sm.get_notify_system_tray() is True
    assert sm.get_auto_update_enabled() is True

    root = tk.Tk()
    root.withdraw()
    try:
        dlg = OptionsDialog(root, settings_manager=sm)
        root.update()
        assert dlg.cb_notify_download_var.get() is True
        assert dlg.cb_notify_tray_var.get() is True
        assert dlg.cb_auto_update_var.get() is True
        assert hasattr(dlg, "btn_check_update")

        # Toggle tray notifications OFF while keeping download notifications ON, and auto-update OFF
        dlg.cb_notify_tray_var.set(False)
        dlg.cb_auto_update_var.set(False)
        dlg._on_save()
        root.update()
    finally:
        root.destroy()

    sm2 = SettingsManager(config_path=str(cfg_path))
    assert sm2.get_notify_download_events() is True
    assert sm2.get_notify_system_tray() is False
    assert sm2.get_auto_update_enabled() is False


def test_tray_notifications_respect_split_settings(tmp_path: Path, monkeypatch):
    from jpd_gui.app import JPDApp
    from jpd_gui.settings import SettingsManager
    from jpd_scheduler.queue import DownloadTask, TaskStatus

    monkeypatch.setenv("JPD_CONFIG_DIR", str(tmp_path))
    sm = SettingsManager(config_path=str(tmp_path / "settings.json"))
    root = tk.Tk()
    root.withdraw()
    app = JPDApp(root)
    try:
        app.settings = sm
        app.tray_icon = MagicMock()
        app.tray_icon.notify = MagicMock()

        # 1. Tray notification OFF -> minimize_to_tray does NOT notify
        sm.set_notify_system_tray(False)
        app.minimize_to_tray()
        app.tray_icon.notify.assert_not_called()

        # 2. Tray notification ON -> minimize_to_tray DOES notify
        sm.set_notify_system_tray(True)
        app.minimize_to_tray()
        assert app.tray_icon.notify.call_count == 1

        # 3. Download notification OFF (while tray notification is ON) -> _on_download_complete does NOT notify
        app.tray_icon.notify.reset_mock()
        sm.set_notify_download_events(False)
        sm.set_play_sound_on_complete(False)
        sm.set_show_complete_dialog(False)
        task = DownloadTask(
            task_id="t-n1",
            url="https://example.com/a.zip",
            output_path=str(tmp_path / "a.zip"),
            status=TaskStatus.COMPLETED,
            total_bytes=1234,
        )
        app._on_download_complete(task)
        app._drain_main_callbacks()
        app.tray_icon.notify.assert_not_called()

        # 4. Download notification ON -> _on_download_complete DOES notify
        sm.set_notify_download_events(True)
        app._on_download_complete(task)
        app._drain_main_callbacks()
        assert app.tray_icon.notify.call_count == 1
    finally:
        try:
            app.server.stop()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 6. Authenticated /api/shutdown + FFmpeg auto-detect / on-demand downloader
# ---------------------------------------------------------------------------

def test_ipc_shutdown_requires_local_native_hmac_token(tmp_path: Path, monkeypatch):
    import urllib.error
    import urllib.request
    from jpd_core.browser_ident import issue_ipc_token
    from jpd_core.installer_setup import request_running_app_shutdown
    from jpd_scheduler.queue import DownloadQueue
    from jpd_server.server import LocalDownloadServer

    monkeypatch.setenv("JPD_CONFIG_DIR", str(tmp_path))
    shutdown_called = threading.Event()
    srv = LocalDownloadServer(
        host="127.0.0.1",
        port=0,
        queue=DownloadQueue(),
        on_shutdown_requested=shutdown_called.set,
    )
    srv.start()
    try:
        tok = issue_ipc_token("chrome")
        # 1. Browser Origin MUST be rejected with 403 even with valid token
        req_browser = urllib.request.Request(
            f"http://127.0.0.1:{srv.port}/api/shutdown",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "Origin": "chrome-extension://kajaphghkilckiohejdgmogjkhamomnb",
                "X-JPD-Token": tok,
            },
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_b:
            urllib.request.urlopen(req_browser, timeout=2.0)
        assert exc_b.value.code == 403
        assert not shutdown_called.is_set()

        # 2. Missing/invalid token MUST be rejected with 401
        req_bad = urllib.request.Request(
            f"http://127.0.0.1:{srv.port}/api/shutdown",
            data=b"{}",
            headers={"Content-Type": "application/json", "X-JPD-Token": "bad-token"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_u:
            urllib.request.urlopen(req_bad, timeout=2.0)
        assert exc_u.value.code == 401
        assert not shutdown_called.is_set()

        # 3. Valid native caller succeeds and fires shutdown callback
        ok = request_running_app_shutdown(port=srv.port, wait_s=0.1)
        assert ok is True
        assert shutdown_called.wait(timeout=1.5)
    finally:
        srv.stop()


def test_ffmpeg_manager_detect_and_loopback_download(tmp_path: Path, monkeypatch):
    import io
    import zipfile
    from jpd_core.ffmpeg_manager import download_lgpl_ffmpeg, find_existing_ffmpeg, is_trusted_ffmpeg_url

    monkeypatch.setenv("JPD_CONFIG_DIR", str(tmp_path / "appdata"))
    monkeypatch.delenv("JPD_FFMPEG_PATH", raising=False)

    assert is_trusted_ffmpeg_url("https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n8.1-latest-win64-lgpl-8.1.zip") is True
    assert is_trusted_ffmpeg_url("https://evil.example.com/ffmpeg.zip") is False

    # Build a small fake LGPL zip with bin/ffmpeg.exe (PE MZ header) + LICENSE.txt
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ffmpeg-n8.1-win64-lgpl/bin/ffmpeg.exe", b"MZ" + b"\x00" * 4096)
        zf.writestr("ffmpeg-n8.1-win64-lgpl/LICENSE.txt", "GNU LESSER GENERAL PUBLIC LICENSE v2.1")
    zip_bytes = buf.getvalue()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(zip_bytes)))
            self.end_headers()
            self.wfile.write(zip_bytes)

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        out_exe = download_lgpl_ffmpeg(
            dest_dir=str(tmp_path / "appdata" / "bin"),
            url=f"http://127.0.0.1:{srv.server_port}/ffmpeg.zip",
            verify_runnable=False,
        )
        assert Path(out_exe).is_file()
        assert Path(out_exe).read_bytes().startswith(b"MZ")
        assert (Path(out_exe).parent / "FFMPEG_LICENSE.txt").is_file()

        found, src = find_existing_ffmpeg()
        assert found == out_exe
        assert src == "managed"
    finally:
        srv.shutdown()
        srv.server_close()

    # Verify installer.iss has FFmpeg detection page + StopRunningJPD before uninstall
    iss = (REPO_ROOT / "packaging" / "windows" / "installer.iss").read_text(encoding="utf-8")
    assert "FFmpegPage" in iss
    assert "DetectExistingFFmpeg" in iss
    assert "StopRunningJPD" in iss
    assert "--installer-quit-running" in iss
    assert "--installer-download-ffmpeg" in iss
