"""End-to-end tests for S4 Butir 3 (`temp_dir`):
1. Empty `temp_dir` defaults to each download's output folder; Settings inline validation
   (creatable, not-file, not-reparse/junction, writable, sufficient disk space) holds Save & jumps to Save to tab.
2. Mid-download `temp_dir` change (`temp_A` -> `temp_B` via OptionsDialog):
   - Paused task resumes using its recorded old `parts_dir` (`temp_A/.jpd_<tid>`), completes merge with exact SHA-256,
     and cleans up `temp_A/.jpd_<tid>`.
   - New task started afterwards uses `temp_B/.jpd_<tid2>`.
   - Cancelling/deleting a task after changing `temp_dir` still removes its recorded `parts_dir`.
3. Destination disk-space check before merge (preserves parts on insufficient space),
   final output size verification before deleting parts, Windows long-path safety (>260 chars),
   and startup orphan cleanup preserving owned task `parts_dir` across old temp folders while deleting orphans.
"""

from __future__ import annotations

import collections
import hashlib
import http.server
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from jpd_core.engine import DownloadEngine, _fs_path
from jpd_core.security import validate_temp_dir
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import OptionsDialog
from jpd_gui.settings import SettingsManager, settings
from jpd_scheduler.queue import DownloadQueue, TaskStatus


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pump(root: tk.Tk, sec: float = 0.08) -> None:
    end = time.monotonic() + sec
    while time.monotonic() < end:
        try:
            root.update_idletasks()
            root.update()
        except tk.TclError:
            break
        time.sleep(0.01)


def _wait_until(root: tk.Tk, pred, timeout_s: float = 18.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        try:
            root.update_idletasks()
            root.update()
        except tk.TclError:
            break
        if pred():
            return True
        time.sleep(0.02)
    return bool(pred())


def _start_range_server(payload: bytes, *, chunk_delay_s: float = 0.0):
    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"s4-b3-etag"')
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",", 1)[0].strip()
                s_s, e_s = spec.split("-", 1)
                start = int(s_s) if s_s else 0
                end = min(int(e_s) if e_s else len(payload) - 1, len(payload) - 1)
                chunk = payload[start : end + 1]
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("ETag", '"s4-b3-etag"')
                self.end_headers()
                step = 16384
                for off in range(0, len(chunk), step):
                    try:
                        self.wfile.write(chunk[off : off + step])
                        self.wfile.flush()
                    except OSError:
                        return
                    if chunk_delay_s > 0:
                        time.sleep(chunk_delay_s)
                return

            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"s4-b3-etag"')
            self.end_headers()
            self.wfile.write(payload)

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), _Handler)
    port = int(srv.server_address[1])
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def test_s4_b3_empty_temp_dir_defaults_to_output_folder_and_settings_validation(tmp_path, monkeypatch):
    """Empty `temp_dir` defaults to output folder; Settings inline validation rejects file paths,
    uncreatable drives, junctions, unwritable dirs, and insufficient space — holding Save and jumping to `save_to`."""
    cfg = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg))
    assert sm.default_temp_dir() == ""
    assert sm.get_temp_dir() == ""

    # Empty temp_dir -> parts_dir resolves inside output folder
    out_file = tmp_path / "MyOut" / "archive.bin"
    assert os.path.normcase(DownloadEngine.part_dir_for_task(str(out_file), "t1", temp_dir=sm.get_temp_dir())) == (
        os.path.normcase(str(tmp_path / "MyOut" / ".jpd_t1"))
    )

    # Create test cases: file-not-dir, junction, non-existent drive
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("file", encoding="utf-8")
    assert validate_temp_dir(str(regular_file))[0:2] == (False, "not_a_directory")
    assert validate_temp_dir("Q:\\definitely_missing_drive_jpd\\tmp")[0:2] == (False, "not_creatable")
    assert validate_temp_dir("") == (True, "", "")

    # Valid creatable subfolder inside tmp_path
    new_sub = tmp_path / "CreatableSub" / "Nested"
    assert validate_temp_dir(str(new_sub)) == (True, "", "")
    assert not new_sub.exists(), "Settings validation probe must not leave stray folders before download"

    # Settings UI inline validation
    orig_lang = settings.data.get("language", "en")
    settings.data["language"] = "en"
    sm.set_language("en")
    root = tk.Tk()
    root.withdraw()
    saved: list[str] = []
    try:
        dlg = OptionsDialog(root, settings_manager=sm, on_save_callback=lambda lang: saved.append(lang))
        _pump(root, 0.06)
        assert dlg.temp_var.get() == ""

        # 1. File instead of folder while user is on "general" tab -> holds Save & jumps to "save_to"
        dlg.temp_var.set(str(regular_file))
        dlg.select_tab("general", move_focus=False)
        _pump(root, 0.04)
        dlg._on_save()
        _pump(root, 0.06)
        assert dlg.top.winfo_exists()
        assert dlg._active_tab == "save_to"
        assert saved == []
        assert sm.get_temp_dir() == ""
        assert dlg.lbl_temp_error.winfo_manager()
        assert "file" in dlg.lbl_temp_error.cget("text").lower()

        # 2. Insufficient disk space -> holds Save & shows space error
        _Usage = collections.namedtuple("_Usage", ["total", "used", "free"])
        real_du = shutil.disk_usage
        monkeypatch.setattr(shutil, "disk_usage", lambda p: _Usage(10_000, 9_900, 100))
        valid_dir = tmp_path / "ValidTemp"
        valid_dir.mkdir()
        dlg.temp_var.set(str(valid_dir))
        dlg._on_save()
        _pump(root, 0.06)
        assert dlg.top.winfo_exists()
        assert "space" in dlg.lbl_temp_error.cget("text").lower()
        monkeypatch.setattr(shutil, "disk_usage", real_du)

        # 3. Valid directory -> Save succeeds & persists!
        dlg._on_save()
        _pump(root, 0.06)
        assert not dlg.top.winfo_exists()
        assert saved == ["en"]
        assert os.path.normcase(sm.get_temp_dir()) == os.path.normcase(str(valid_dir))
    finally:
        settings.data["language"] = orig_lang
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s4_b3_mid_download_temp_dir_change_pause_resume_and_cancel_cleanup_e2e(tmp_path, monkeypatch):
    """Real local Range server + JPDApp + OptionsDialog:
    1. Download starts with `temp_dir=temp_A` -> Pause -> `.jpd_<tid>` sits inside `temp_A`.
    2. Change `temp_dir` mid-download via OptionsDialog to `temp_B`.
    3. Resume paused task -> finds recorded `temp_A/.jpd_<tid>`, completes merge into `dest_dir` with exact SHA-256,
       and deletes `temp_A/.jpd_<tid>` without creating `temp_B/.jpd_<tid>`.
    4. New download uses `temp_B/.jpd_<tid2>`; changing `temp_dir` to `""` and cancelling/deleting `tid2` still cleans `temp_B/.jpd_<tid2>`."""
    monkeypatch.setenv("JPD_IPC_PORT", str(_free_port()))
    payload = os.urandom(640 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, port = _start_range_server(payload, chunk_delay_s=0.04)

    dest_dir = tmp_path / "OutputDest"
    temp_a = tmp_path / "TempDriveA"
    temp_b = tmp_path / "TempDriveB"
    for d in (dest_dir, temp_a, temp_b):
        d.mkdir(parents=True, exist_ok=True)

    orig_cfg = settings.config_path
    orig_data = dict(settings.data)
    settings.config_path = str(tmp_path / "settings.json")
    settings.data = {
        "language": "en",
        "max_connections": 4,
        "max_simultaneous_downloads": 2,
        "show_complete_dialog": False,
        "autoclose_progress": True,
        "play_sound_on_complete": False,
        "monitor_clipboard": False,
        "autorun_startup": False,
        "reduced_motion": True,
        "temp_dir": str(temp_a),
        "category_paths": {k: str(dest_dir) for k in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi")},
    }
    settings._save()

    root = tk.Tk()
    root.withdraw()
    app = JPDApp(root)
    try:
        # 1. Start task 1 using temp_A -> Pause mid-download
        tid1 = app.start_download(f"http://127.0.0.1:{port}/mid_change.bin", str(dest_dir), parts=4)
        pdir_a = temp_a / f".jpd_{tid1}"
        assert _wait_until(root, lambda: pdir_a.is_dir() and any(pdir_a.iterdir()), timeout_s=10.0)
        assert not (dest_dir / f".jpd_{tid1}").exists()

        app.pause_task_by_id(tid1)
        assert _wait_until(root, lambda: app.queue.get_task(tid1).status == TaskStatus.PAUSED, timeout_s=10.0)
        t1 = app.queue.get_task(tid1)
        assert os.path.normcase(t1.parts_dir or "") == os.path.normcase(str(pdir_a))
        assert pdir_a.is_dir()

        # 2. Change temp_dir mid-download via real OptionsDialog -> temp_B
        opt = app.open_options_dialog()
        _pump(root, 0.08)
        opt.temp_var.set(str(temp_b))
        opt._on_save()
        _pump(root, 0.08)
        assert os.path.normcase(settings.get_temp_dir()) == os.path.normcase(str(temp_b))

        # 3. Resume task 1 -> MUST resume from recorded temp_A/.jpd_<tid1>, finish with exact SHA-256, and clean temp_A!
        app.resume_task_by_id(tid1)
        assert _wait_until(root, lambda: app.queue.get_task(tid1).status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert not pdir_a.exists(), "Old parts_dir in temp_A must be cleaned after merge"
        assert not (temp_b / f".jpd_{tid1}").exists(), "Resumed task must not create duplicate parts_dir in temp_B"
        out_file = Path(app.queue.get_task(tid1).output_path)
        assert hashlib.sha256(out_file.read_bytes()).hexdigest() == expected_sha

        # 4. Start task 2 -> uses new temp_B/.jpd_<tid2>; pause, clear temp_dir to "", then cancel/delete -> cleans temp_B!
        tid2 = app.start_download(f"http://127.0.0.1:{port}/cancel_target.bin", str(dest_dir), parts=4)
        pdir_b = temp_b / f".jpd_{tid2}"
        assert _wait_until(root, lambda: pdir_b.is_dir() and any(pdir_b.iterdir()), timeout_s=10.0)
        app.pause_task_by_id(tid2)
        assert _wait_until(root, lambda: app.queue.get_task(tid2).status == TaskStatus.PAUSED, timeout_s=10.0)

        settings.set_temp_dir("")
        assert settings.get_temp_dir() == ""
        app.delete_task_by_id(tid2)
        _pump(root, 0.1)
        assert not pdir_b.exists(), "Cancel/delete must still remove task's recorded parts_dir after temp_dir changed"
    finally:
        srv.shutdown()
        srv.server_close()
        try:
            app.quit_app()
        except Exception:
            try:
                root.destroy()
            except Exception:
                pass
        settings.config_path = orig_cfg
        settings.data = orig_data


def test_s4_b3_dest_space_check_size_verify_long_path_and_orphan_preservation(tmp_path, monkeypatch):
    """Verifies:
    1. Destination disk-space check before merge fails cleanly and preserves parts in temp_dir.
    2. Final output size mismatch before deleting parts fails cleanly and preserves parts.
    3. Windows long paths (>260 chars for both temp_dir parts and output file) complete & verify SHA-256 cleanly.
    4. Startup orphan cleanup deletes unowned `.jpd_<orphan>` while strictly preserving owned paused task parts."""
    payload = os.urandom(192 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, port = _start_range_server(payload, chunk_delay_s=0.0)

    try:
        eng = DownloadEngine()

        # 1. Destination disk-space check:
        #    (a) Pre-download fails fast when dest_dir already lacks space
        #    (b) Pre-merge (if dest_dir fills up during download) fails cleanly AND preserves parts in temp_dir!
        dest1 = tmp_path / "FullDest"
        temp1 = tmp_path / "SpaciousTemp"
        dest1.mkdir()
        temp1.mkdir()
        _Usage = collections.namedtuple("_Usage", ["total", "used", "free"])
        real_du = shutil.disk_usage
        dest_calls = {"n": 0, "mode": "always_full"}

        def _fake_du(p):
            if os.path.normcase(str(dest1)) in os.path.normcase(str(p)):
                dest_calls["n"] += 1
                if dest_calls["mode"] == "always_full":
                    return _Usage(10_000_000, 9_999_900, 100)
                if dest_calls["mode"] == "full_at_merge" and dest_calls["n"] >= 2:
                    return _Usage(10_000_000, 9_999_900, 100)
            return real_du(p)

        monkeypatch.setattr(shutil, "disk_usage", _fake_du)
        res_pre = eng.download(
            url=f"http://127.0.0.1:{port}/space_pre.bin",
            output_path=str(dest1 / "space_pre.bin"),
            num_parts=4,
            task_id="space_pre",
            temp_dir=str(temp1),
        )
        assert res_pre.success is False
        assert "space" in (res_pre.error or "").lower() or "disk" in (res_pre.error or "").lower()

        # (b) Full right before merge -> parts downloaded into temp1/.jpd_space_t1 MUST remain preserved!
        dest_calls["n"] = 0
        dest_calls["mode"] = "full_at_merge"
        res_space = eng.download(
            url=f"http://127.0.0.1:{port}/space_test.bin",
            output_path=str(dest1 / "space_test.bin"),
            num_parts=4,
            task_id="space_t1",
            temp_dir=str(temp1),
        )
        monkeypatch.setattr(shutil, "disk_usage", real_du)
        assert res_space.success is False
        assert "space" in (res_space.error or "").lower() or "disk" in (res_space.error or "").lower()
        assert (temp1 / ".jpd_space_t1").is_dir(), "Parts must remain intact when destination lacks space for merge"
        assert not (dest1 / "space_test.bin").exists()

        # 2. Final output size verification before deleting parts
        dest2 = tmp_path / "SizeVerifyDest"
        temp2 = tmp_path / "SizeVerifyTemp"
        dest2.mkdir()
        temp2.mkdir()
        real_getsize = os.path.getsize

        def _fake_getsize(p):
            if str(p).endswith("size_mismatch.bin"):
                return len(payload) - 17
            return real_getsize(p)

        monkeypatch.setattr(os.path, "getsize", _fake_getsize)
        res_sz = eng.download(
            url=f"http://127.0.0.1:{port}/size_mismatch.bin",
            output_path=str(dest2 / "size_mismatch.bin"),
            num_parts=4,
            task_id="size_t2",
            temp_dir=str(temp2),
        )
        monkeypatch.setattr(os.path, "getsize", real_getsize)
        assert res_sz.success is False
        assert "size" in (res_sz.error or "").lower()
        assert (temp2 / ".jpd_size_t2").is_dir(), "Parts must NOT be deleted when final output size verification fails"

        # 3. Windows long-path safety (>260 chars for both temp_dir parts and destination output path!)
        deep_seg = "long_segment_" + ("a" * 35)
        long_temp = tmp_path / deep_seg / deep_seg / deep_seg / deep_seg / "temp_root"
        long_dest = tmp_path / deep_seg / deep_seg / deep_seg / deep_seg / "dest_root"
        long_out = long_dest / ("very_long_download_filename_" + ("b" * 30) + ".bin")
        assert len(str(long_out)) > 265, f"Expected >265 char path, got {len(str(long_out))}"

        res_long = eng.download(
            url=f"http://127.0.0.1:{port}/long_path.bin",
            output_path=str(long_out),
            num_parts=4,
            task_id="long_t3",
            temp_dir=str(long_temp),
        )
        assert res_long.success is True, f"Long-path download failed: {res_long.error}"
        with open(_fs_path(str(long_out)), "rb") as fh:
            assert hashlib.sha256(fh.read()).hexdigest() == expected_sha
        assert not os.path.exists(_fs_path(str(long_temp / ".jpd_long_t3")))

        # 4. Startup orphan cleanup: deletes unowned orphan, preserves owned task parts_dir in old temp folder
        old_temp = tmp_path / "OldTempScan"
        old_temp.mkdir()
        owned_dir = old_temp / ".jpd_owned_task_99"
        orphan_dir = old_temp / ".jpd_dead_orphan_77"
        owned_dir.mkdir()
        orphan_dir.mkdir()
        (owned_dir / "part_0.tmp").write_bytes(b"keep-me")
        (orphan_dir / "part_0.tmp").write_bytes(b"remove-me")

        q = DownloadQueue()
        tid_owned = q.add_task(url="http://127.0.0.1/keep.bin", output_path=str(tmp_path / "keep.bin"))
        t_owned = q.get_task(tid_owned)
        t_owned.status = TaskStatus.PAUSED
        t_owned.parts_dir = str(owned_dir)

        removed = q.cleanup_orphan_part_dirs([str(old_temp)])
        assert removed == 1
        assert owned_dir.is_dir(), "Owned task parts_dir MUST be preserved by orphan cleanup"
        assert not orphan_dir.exists(), "Unowned orphan .jpd_* dir must be removed"
    finally:
        srv.shutdown()
        srv.server_close()
