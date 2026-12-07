"""E2E tests for Perbaikan Kecil (post-S4 hardening):
1. Single-source `DEFAULT_FILE_TYPES` (exact original 53-item list) synced into `extension/background.js`.
2. Win32 clipboard sensitive-format exclusion (`ExcludeClipboardContentFromMonitorProcessing`,
   `CanIncludeInClipboardHistory=0`, `CanUploadToCloudClipboard=0`, `Clipboard Viewer Ignore`).
3. Hidden attribute (`FILE_ATTRIBUTE_HIDDEN`) on `.jpd_<task_id>` inside output folder when `temp_dir` is empty,
   with resume, cancel cleanup, and simulated crash recovery.
4. `Retry-After` (429 & 503) with upper cap (`11.0s`) vs fixed preset backoff across probe, single-connection,
   and multi-part downloads after S4 Butir 4.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import http.server
import json
import os
from pathlib import Path
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import tkinter as tk

import pytest

from jpd_core.clipboard import (
    CF_UNICODETEXT,
    FMT_CAN_INCLUDE_IN_HISTORY,
    FMT_CAN_UPLOAD_TO_CLOUD,
    FMT_CLIPBOARD_VIEWER_IGNORE,
    FMT_EXCLUDE_MONITOR_PROCESSING,
    read_clipboard_unicode_text,
)
from jpd_core.engine import DownloadEngine, get_connection_preset
from jpd_core.rules import (
    DEFAULT_EXCEPTIONS,
    DEFAULT_FILE_TYPES,
    generate_extension_default_rules_js,
    parse_exception_patterns,
    parse_file_type_patterns,
)
from jpd_gui.app import JPDApp
from jpd_gui.settings import SettingsManager, settings
from jpd_scheduler.queue import TaskStatus

REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_SLEEP = time.sleep

EXPECTED_ORIGINAL_DEFAULT_FILE_TYPES = (
    "3GP 7Z AAC ACE AIF ARJ ASF AVI BIN BZ2 EXE GZ GZIP IMG ISO LZH M4A M4V "
    "MKV MOV MP3 MP4 MPA MPE MPEG MPG MSI MSU OGG OGV PDF PLJ PPS PPT PPTX "
    "QT R0* R1* RA RAR RPM SEA SIT SITX TAR TIF TIFF TXT WAV WMA WMV Z ZIP"
)


def _set_win32_clipboard_with_extra_format(text: str, extra_formats: dict[str, bytes]) -> None:
    """Writes `CF_UNICODETEXT` plus registered custom formats atomically to the real Win32 clipboard."""
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    u32.OpenClipboard.argtypes = [wt.HWND]
    u32.OpenClipboard.restype = wt.BOOL
    u32.EmptyClipboard.argtypes = []
    u32.EmptyClipboard.restype = wt.BOOL
    u32.CloseClipboard.argtypes = []
    u32.CloseClipboard.restype = wt.BOOL
    u32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
    u32.RegisterClipboardFormatW.restype = wt.UINT
    u32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    u32.SetClipboardData.restype = wt.HANDLE

    k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    k32.GlobalAlloc.restype = wt.HGLOBAL
    k32.GlobalLock.argtypes = [wt.HGLOBAL]
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
    k32.GlobalUnlock.restype = wt.BOOL

    GMEM_MOVEABLE = 0x0002

    def _put_bytes(fmt_id: int, raw: bytes) -> None:
        h = k32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(raw)))
        assert h, "GlobalAlloc failed"
        p = k32.GlobalLock(h)
        assert p, "GlobalLock failed"
        try:
            ctypes.memmove(p, raw, len(raw))
        finally:
            k32.GlobalUnlock(h)
        res = u32.SetClipboardData(fmt_id, h)
        assert res, f"SetClipboardData failed for format {fmt_id}"

    opened = False
    for _ in range(10):
        if u32.OpenClipboard(None):
            opened = True
            break
        _REAL_SLEEP(0.02)
    assert opened, "Could not open Win32 clipboard"
    try:
        assert u32.EmptyClipboard()
        _put_bytes(CF_UNICODETEXT, (text + "\x00").encode("utf-16-le"))
        for fmt_name, payload in extra_formats.items():
            fid = int(u32.RegisterClipboardFormatW(fmt_name))
            assert fid > 0, f"RegisterClipboardFormatW failed for {fmt_name}"
            _put_bytes(fid, payload)
    finally:
        u32.CloseClipboard()


def _pump_until(app: JPDApp, pred, timeout_s: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app._drain_main_callbacks()
            app.root.update()
        except Exception:
            break
        if pred():
            try:
                app._drain_main_callbacks()
                app.root.update()
            except Exception:
                pass
            return True
        _REAL_SLEEP(0.02)
    return bool(pred())


def test_pk_default_file_types_exact_original_53_and_single_source_extension_parity():
    """DEFAULT_FILE_TYPES matches the exact original 53-item UI list (no PNG/XLSX/DOCX/FLAC/WEBM)
    and is generated verbatim into extension/background.js from one single source."""
    assert DEFAULT_FILE_TYPES == EXPECTED_ORIGINAL_DEFAULT_FILE_TYPES
    assert SettingsManager.DEFAULT_FILE_TYPES == EXPECTED_ORIGINAL_DEFAULT_FILE_TYPES

    expected_patterns = parse_file_type_patterns(EXPECTED_ORIGINAL_DEFAULT_FILE_TYPES)
    expected_exceptions = parse_exception_patterns(DEFAULT_EXCEPTIONS)
    assert len(expected_patterns) == 53
    for forbidden in ("png", "xlsx", "docx", "flac", "webm", "jpg", "jpeg", "apk", "webp"):
        assert forbidden not in expected_patterns

    # Generated block must be embedded verbatim in extension/background.js (zero manual drift)
    bg_src = (REPO_ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    gen_block = generate_extension_default_rules_js()
    assert gen_block in bg_src, "extension/background.js is out of sync with jpd_core/rules.py DEFAULT_FILE_TYPES!"

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not available")

    js_check = f"""
const fs = require("fs");
const vm = require("vm");
const crypto = require("crypto");
const compatSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "compat.js"))}, "utf8");
const bgSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "background.js"))}, "utf8");
const ctx = vm.createContext({{
  URL, Set, Promise, Uint8Array, TextEncoder, AbortController, setTimeout, clearTimeout, console,
  fetch: () => Promise.reject(new Error("offline")),
  crypto: crypto.webcrypto,
  navigator: {{ userAgent: "Chrome/130" }},
  chrome: {{
    runtime: {{
      lastError: null,
      onInstalled: {{ addListener: () => {{}} }},
      onMessage: {{ addListener: () => {{}} }},
      sendNativeMessage: (h, m, cb) => cb({{ status: "error", error: "offline" }})
    }},
    storage: {{ local: {{ get: (k, cb) => cb({{}}) }}, session: {{ get: (k, cb) => cb({{}}), set: () => {{}} }}, onChanged: {{ addListener: () => {{}} }} }},
    permissions: {{ contains: (p, cb) => cb(false) }},
    cookies: {{ getAll: (q, cb) => cb([]) }},
    contextMenus: {{ removeAll: (cb) => cb && cb(), create: () => {{}}, onClicked: {{ addListener: () => {{}} }} }},
    notifications: {{ create: () => {{}} }},
    tabs: {{ onRemoved: {{ addListener: () => {{}} }}, sendMessage: () => Promise.resolve() }},
    webRequest: {{ onResponseStarted: {{ addListener: () => {{}} }} }},
    downloads: {{ onDeterminingFilename: {{ addListener: () => {{}} }} }}
  }}
}});
ctx.globalThis = ctx;
vm.runInContext(compatSrc, ctx);
vm.runInContext(bgSrc, ctx);
const out = vm.runInContext(`(() => ({{
  ft: DEFAULT_FILE_TYPE_PATTERNS,
  ex: DEFAULT_EXCEPTION_PATTERNS,
  m_zip: matchesInterceptExtension("zip"),
  m_r01: matchesInterceptExtension("r01"),
  m_r19: matchesInterceptExtension("r19"),
  m_png: matchesInterceptExtension("png"),
  m_docx: matchesInterceptExtension("docx"),
  m_xlsx: matchesInterceptExtension("xlsx"),
  m_flac: matchesInterceptExtension("flac"),
  m_webm: matchesInterceptExtension("webm"),
}}))()`, ctx);
console.log(JSON.stringify(out));
"""
    proc = subprocess.run([node_bin, "-e", js_check], capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    assert res["ft"] == expected_patterns
    assert res["ex"] == expected_exceptions
    assert res["m_zip"] is True
    assert res["m_r01"] is True
    assert res["m_r19"] is True
    assert res["m_png"] is False
    assert res["m_docx"] is False
    assert res["m_xlsx"] is False
    assert res["m_flac"] is False
    assert res["m_webm"] is False


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 clipboard sensitive format test")
def test_pk_clipboard_skips_win32_sensitive_formats_and_allows_explicit_opt_in():
    """Real Win32 clipboard formats: skips sensitive content (ExcludeClipboardContentFromMonitorProcessing,
    CanIncludeInClipboardHistory=0, CanUploadToCloudClipboard=0, Clipboard Viewer Ignore),
    while allowing explicit DWORD(1) opt-in and normal text; docs/PRIVACY.md & SECURITY.md updated."""
    sample_url = "https://cdn.example.org/secret_archive.zip"
    prev_text = read_clipboard_unicode_text()

    dword_0 = (0).to_bytes(4, byteorder="little", signed=False)
    dword_1 = (1).to_bytes(4, byteorder="little", signed=False)
    try:
        # 1. ExcludeClipboardContentFromMonitorProcessing -> MUST skip (returns None)
        _set_win32_clipboard_with_extra_format(sample_url, {FMT_EXCLUDE_MONITOR_PROCESSING: b"\x00\x00\x00\x00"})
        assert read_clipboard_unicode_text() is None

        # 2. Clipboard Viewer Ignore -> MUST skip (returns None)
        _set_win32_clipboard_with_extra_format(sample_url, {FMT_CLIPBOARD_VIEWER_IGNORE: b"\x00"})
        assert read_clipboard_unicode_text() is None

        # 3. CanIncludeInClipboardHistory == DWORD(0) -> MUST skip
        _set_win32_clipboard_with_extra_format(sample_url, {FMT_CAN_INCLUDE_IN_HISTORY: dword_0})
        assert read_clipboard_unicode_text() is None

        # 4. CanUploadToCloudClipboard == DWORD(0) -> MUST skip
        _set_win32_clipboard_with_extra_format(sample_url, {FMT_CAN_UPLOAD_TO_CLOUD: dword_0})
        assert read_clipboard_unicode_text() is None

        # 5. Both CanIncludeInClipboardHistory==1 and CanUploadToCloudClipboard==1 -> ALLOWED
        _set_win32_clipboard_with_extra_format(
            sample_url,
            {FMT_CAN_INCLUDE_IN_HISTORY: dword_1, FMT_CAN_UPLOAD_TO_CLOUD: dword_1},
        )
        assert read_clipboard_unicode_text() == sample_url

        # 6. Plain CF_UNICODETEXT -> ALLOWED
        _set_win32_clipboard_with_extra_format(sample_url, {})
        assert read_clipboard_unicode_text() == sample_url
    finally:
        try:
            _set_win32_clipboard_with_extra_format(prev_text or "", {})
        except Exception:
            pass

    # Verify PRIVACY.md & SECURITY.md documentation
    privacy_md = (REPO_ROOT / "docs" / "PRIVACY.md").read_text(encoding="utf-8")
    security_md = (REPO_ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8")
    for token in (
        "ExcludeClipboardContentFromMonitorProcessing",
        "CanIncludeInClipboardHistory",
        "CanUploadToCloudClipboard",
        "Clipboard Viewer Ignore",
        "learn.microsoft.com",
        "/api/rules",
    ):
        assert token in privacy_md, f"Missing '{token}' in docs/PRIVACY.md"
    assert "/api/rules" in security_md and "storage.local" in security_md


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 FILE_ATTRIBUTE_HIDDEN test")
def test_pk_hidden_parts_dir_when_temp_dir_empty_resume_cleanup_and_crash_recovery(tmp_path):
    """When temp_dir is empty, `.jpd_<task_id>` inside output folder gets FILE_ATTRIBUTE_HIDDEN,
    resumes cleanly, cleans up on complete/cancel, and recovers after simulated app crash."""
    FILE_ATTRIBUTE_HIDDEN = 0x02
    k32 = ctypes.windll.kernel32

    payload = os.urandom(256 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()
    state = {"chunk_delay_s": 0.04, "first_chunk": threading.Event()}

    class _RangeHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"pk-hidden-v1"')
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            start, end = 0, len(payload) - 1
            use_206 = False
            if rng and rng.startswith("bytes="):
                s_p, e_p = rng.split("=", 1)[1].split(",", 1)[0].strip().split("-", 1)
                start = int(s_p) if s_p else 0
                end = min(int(e_p) if e_p else len(payload) - 1, len(payload) - 1)
                use_206 = True
            view = payload[start : end + 1]
            self.send_response(206 if use_206 else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("ETag", '"pk-hidden-v1"')
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
            self.send_header("Content-Length", str(len(view)))
            self.end_headers()
            step = 8192
            for off in range(0, len(view), step):
                try:
                    self.wfile.write(view[off : off + step])
                    self.wfile.flush()
                    state["first_chunk"].set()
                except OSError:
                    return
                if state["chunk_delay_s"] > 0:
                    _REAL_SLEEP(state["chunk_delay_s"])

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), _RangeHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    settings.set_temp_dir("")
    settings.set_category_path("Umum", str(dl_dir))
    settings.set_show_complete_dialog(False)
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)

    root = tk.Tk()
    root.withdraw()
    app = JPDApp(root)
    try:
        # 1. Pause mid-download -> `.jpd_<tid>` exists in dl_dir AND has FILE_ATTRIBUTE_HIDDEN -> Resume -> Complete & cleaned
        tid1 = app.start_download(f"http://127.0.0.1:{port}/hidden_resume.bin", str(dl_dir), parts=2)
        t1 = app.queue.get_task(tid1)
        assert state["first_chunk"].wait(timeout=8.0)
        _REAL_SLEEP(0.05)
        app.pause_task_by_id(tid1)
        assert _pump_until(app, lambda: t1.status == TaskStatus.PAUSED and tid1 not in app.active_threads, timeout_s=10.0)

        pdir1 = Path(t1.parts_dir)
        assert pdir1.parent.resolve() == dl_dir.resolve()
        assert pdir1.is_dir()
        attrs1 = int(k32.GetFileAttributesW(str(pdir1)))
        assert attrs1 & FILE_ATTRIBUTE_HIDDEN, f"Expected FILE_ATTRIBUTE_HIDDEN on {pdir1}, attrs=0x{attrs1:x}"

        # Resume hidden parts_dir -> completes cleanly and deletes hidden folder
        state["chunk_delay_s"] = 0.0
        app.resume_task_by_id(tid1)
        assert _pump_until(app, lambda: t1.status == TaskStatus.COMPLETED and tid1 not in app.active_threads, timeout_s=15.0)
        assert not pdir1.exists(), "Hidden parts_dir must be removed on completion"
        assert hashlib.sha256((dl_dir / "hidden_resume.bin").read_bytes()).hexdigest() == expected_sha

        # 2. Cancel while paused removes hidden `.jpd_<tid>`
        state["chunk_delay_s"] = 0.04
        state["first_chunk"].clear()
        tid2 = app.start_download(f"http://127.0.0.1:{port}/hidden_cancel.bin", str(dl_dir), parts=2)
        t2 = app.queue.get_task(tid2)
        assert state["first_chunk"].wait(timeout=8.0)
        _REAL_SLEEP(0.05)
        app.pause_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.PAUSED and tid2 not in app.active_threads, timeout_s=10.0)
        pdir2 = Path(t2.parts_dir)
        assert pdir2.is_dir() and (int(k32.GetFileAttributesW(str(pdir2))) & FILE_ATTRIBUTE_HIDDEN)
        app.delete_task_by_id(tid2)
        _pump_until(app, lambda: not pdir2.exists(), timeout_s=5.0)
        assert not pdir2.exists(), "Hidden parts_dir must be removed on cancel/delete"

        # 3. Simulated crash recovery: pause task3, persist state as DOWNLOADING (simulating sudden crash),
        #    relaunch a fresh JPDApp -> reconciles hidden parts_dir -> resumes to exact SHA-256!
        state["chunk_delay_s"] = 0.04
        state["first_chunk"].clear()
        tid3 = app.start_download(f"http://127.0.0.1:{port}/hidden_crash.bin", str(dl_dir), parts=2)
        t3 = app.queue.get_task(tid3)
        assert state["first_chunk"].wait(timeout=8.0)
        _REAL_SLEEP(0.05)
        app.pause_task_by_id(tid3)
        assert _pump_until(app, lambda: t3.status == TaskStatus.PAUSED and tid3 not in app.active_threads, timeout_s=10.0)
        pdir3 = Path(t3.parts_dir)
        assert pdir3.is_dir() and (int(k32.GetFileAttributesW(str(pdir3))) & FILE_ATTRIBUTE_HIDDEN)

        # Mark task as DOWNLOADING on disk after clean shutdown of app1 to simulate sudden hard crash
        tasks_file = settings.get_tasks_filepath()
        app.quit_app()
        root = None
        raw_tasks = json.loads(Path(tasks_file).read_text(encoding="utf-8"))
        entries = raw_tasks["tasks"] if isinstance(raw_tasks, dict) and "tasks" in raw_tasks else raw_tasks
        for entry in entries:
            if isinstance(entry, dict) and entry.get("task_id") == tid3:
                entry["status"] = "downloading"
        Path(tasks_file).write_text(json.dumps(raw_tasks, indent=2), encoding="utf-8")

        # Relaunch fresh JPDApp -> must keep hidden parts_dir and recover task as PAUSED -> Resume completes!
        state["chunk_delay_s"] = 0.0
        root2 = tk.Tk()
        root2.withdraw()
        app2 = JPDApp(root2)
        try:
            t3_rec = app2.queue.get_task(tid3)
            assert t3_rec is not None
            assert t3_rec.status == TaskStatus.PAUSED
            assert pdir3.is_dir() and (int(k32.GetFileAttributesW(str(pdir3))) & FILE_ATTRIBUTE_HIDDEN)
            app2.resume_task_by_id(tid3)
            assert _pump_until(
                app2,
                lambda: t3_rec.status == TaskStatus.COMPLETED and tid3 not in app2.active_threads,
                timeout_s=15.0,
            )
            assert not pdir3.exists()
            assert hashlib.sha256((dl_dir / "hidden_crash.bin").read_bytes()).hexdigest() == expected_sha
        finally:
            try:
                app2.quit_app()
            except Exception:
                pass
    finally:
        srv.shutdown()
        srv.server_close()
        if root is not None:
            try:
                app.quit_app()
            except Exception:
                pass


def test_pk_retry_after_429_and_503_capped_in_probe_single_and_multipart_downloads(tmp_path, monkeypatch):
    """After S4 Butir 4, Retry-After on HTTP 429 & 503 is honored (and capped at 11.0s) in probe,
    single-connection, and multi-part downloads, while HTTP 500 uses the fixed preset backoff."""
    payload = os.urandom(64 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()

    recorded_sleeps: list[float] = []
    monkeypatch.setattr("jpd_core.engine.time.sleep", lambda s: recorded_sleeps.append(round(float(s), 4)))

    # Programmed response sequences per path/method
    plans: dict[tuple[str, str], list[tuple[int, str | None]]] = {
        ("HEAD", "/probe_ra.bin"): [(429, "0.4"), (503, "99999")],
        ("HEAD", "/probe_500.bin"): [(500, "9")],
        ("GET", "/single_ra.bin"): [(429, "0.4"), (503, "99999")],
        ("GET", "/multi_ra.bin"): [(503, "0.5")],
    }
    lock = threading.Lock()

    class _RaHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _pop_plan(self, method: str):
            with lock:
                seq = plans.get((method, self.path))
                if seq:
                    return seq.pop(0)
            return None

        def do_HEAD(self):
            forced = self._pop_plan("HEAD")
            if forced is not None:
                code, ra = forced
                self.send_response(code)
                if ra is not None:
                    self.send_header("Retry-After", ra)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Accept-Ranges", "none" if self.path == "/single_ra.bin" else "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            # For multi_ra.bin, inject 503 Retry-After only on part 0 (bytes=0-...)
            if self.path != "/multi_ra.bin" or (rng and rng.startswith("bytes=0-")):
                forced = self._pop_plan("GET")
                if forced is not None:
                    code, ra = forced
                    self.send_response(code)
                    if ra is not None:
                        self.send_header("Retry-After", ra)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

            if rng and rng.startswith("bytes=") and self.path != "/single_ra.bin":
                s_p, e_p = rng.split("=", 1)[1].split(",", 1)[0].strip().split("-", 1)
                start = int(s_p) if s_p else 0
                end = min(int(e_p) if e_p else len(payload) - 1, len(payload) - 1)
                chunk = payload[start : end + 1]
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
                return

            self.send_response(200)
            self.send_header("Accept-Ranges", "none" if self.path == "/single_ra.bin" else "bytes")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), _RaHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        engine = DownloadEngine()
        to_h, ret_h, bo_h = get_connection_preset("high")

        # 1. Probe 429 Retry-After: 0.4 then 503 Retry-After: 99999 (capped at 11.0s) -> succeeds!
        recorded_sleeps.clear()
        info_ra = engine.probe_info(
            f"http://127.0.0.1:{port}/probe_ra.bin",
            timeout=to_h,
            max_retries=ret_h,
            backoff_factor=bo_h,
        )
        assert info_ra["ok"] is True and info_ra["content_length"] == len(payload)
        assert recorded_sleeps == [0.4, 11.0], f"Probe Retry-After mismatch: {recorded_sleeps}"

        # 2. Probe 500 with stray Retry-After: 9 -> ignores Retry-After and uses fixed preset backoff [0.3]
        recorded_sleeps.clear()
        info_500 = engine.probe_info(
            f"http://127.0.0.1:{port}/probe_500.bin",
            timeout=to_h,
            max_retries=ret_h,
            backoff_factor=bo_h,
        )
        assert info_500["ok"] is True
        assert recorded_sleeps == [0.3], f"HTTP 500 should use preset backoff 0.3, got {recorded_sleeps}"

        # 3. Single-connection download 429 (0.4s) + 503 (99999s -> 11.0s cap) -> completes with exact SHA-256
        recorded_sleeps.clear()
        out_single = tmp_path / "single_ra.bin"
        res_s = engine.download(
            f"http://127.0.0.1:{port}/single_ra.bin",
            str(out_single),
            num_parts=1,
            task_id="pk_single_ra",
            timeout=to_h,
            max_retries=ret_h,
            backoff_factor=bo_h,
        )
        assert res_s.success is True, res_s.error
        assert recorded_sleeps == [0.4, 11.0], f"Single-conn Retry-After mismatch: {recorded_sleeps}"
        assert hashlib.sha256(out_single.read_bytes()).hexdigest() == expected_sha

        # 4. Multi-part download 503 Retry-After: 0.5 -> honors 0.5s and completes with exact SHA-256
        recorded_sleeps.clear()
        out_multi = tmp_path / "multi_ra.bin"
        res_m = engine.download(
            f"http://127.0.0.1:{port}/multi_ra.bin",
            str(out_multi),
            num_parts=2,
            task_id="pk_multi_ra",
            timeout=to_h,
            max_retries=ret_h,
            backoff_factor=bo_h,
        )
        assert res_m.success is True, res_m.error
        assert 0.5 in recorded_sleeps, f"Multi-part Retry-After 0.5s not observed: {recorded_sleeps}"
        assert hashlib.sha256(out_multi.read_bytes()).hexdigest() == expected_sha
    finally:
        srv.shutdown()
        srv.server_close()
