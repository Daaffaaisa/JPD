"""One-command interactive desktop real-click verification for Just Press Download (S3b / Kelompok 1–5).

Usage (from repository root):
    uv run python scripts/repro_s3b_real_clicks.py
    # or:
    .\\.venv\\Scripts\\python.exe scripts\\repro_s3b_real_clicks.py
    # optional offline-only mode (skips ~5.6 MB public Ubuntu mirror check):
    uv run python scripts/repro_s3b_real_clicks.py --offline-only

Safety guarantees:
1. NEVER reads or writes the user's real ~/.idm_clone/settings.json or tasks.json
   (hashes both files before and after execution and asserts byte-for-byte invariance).
2. Public server check downloads a ~5.63 MiB file from cdimage.ubuntu.com (strictly capped < 15 MiB,
   well below the ~30 MB budget) inside an auto-cleaned temporary directory.
3. Drives the REAL JPDApp inside root.mainloop() using OS-level Win32 SendInput mouse & keyboard
   events when run on an unlocked interactive Windows desktop (with automatic diagnostic reporting).
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import sys
import tempfile
import threading
import time
import tkinter as tk
from typing import Any, Callable, Optional

# Ensure local src/ is importable when invoked directly via `python scripts/repro_s3b_real_clicks.py`
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

os.environ.setdefault("JPD_ISOLATED_BOOT", "1")

from jpd_gui.app import JPDApp
from jpd_gui.details_panel import build_details_snapshot
from jpd_gui.dialogs import AddUrlDialog, DownloadInfoDialog, DownloadProgressDialog
from jpd_gui.settings import get_default_app_data_dir, settings
from jpd_gui.theme import AmbientMeshEngine, drain_deferred_tk_gc
from jpd_scheduler.queue import TaskStatus

PUBLIC_UBUNTU_URL = (
    "https://cdimage.ubuntu.com/ubuntu/releases/24.04/release/"
    "ubuntu-24.04.3-live-server-arm64+largemem.iso.zsync"
)
PUBLIC_EXPECTED_BYTES = 5_904_863
MAX_PUBLIC_BUDGET_BYTES = 15 * 1024 * 1024  # Hard cap < 15 MiB (well under ~30 MB limit)

LOCAL_PAYLOAD_1M = (b"JPD-REPRO-S3B-1MIB-VERIFICATION-LINE!\n" * 28000)[: 1024 * 1024]
LOCAL_SHA_1M = hashlib.sha256(LOCAL_PAYLOAD_1M).hexdigest()


def _file_fingerprint(path: str) -> Optional[tuple[int, str]]:
    if not os.path.exists(path):
        return None
    h = hashlib.sha256()
    sz = 0
    with open(path, "rb") as fh:
        while True:
            b = fh.read(131072)
            if not b:
                break
            sz += len(b)
            h.update(b)
    return (sz, h.hexdigest())


# ==============================================================================
# Win32 SendInput Driver (Interactive Desktop Mouse & Keyboard)
# ==============================================================================

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
KEYEVENTF_KEYUP = 0x0002
VK_SPACE = 0x20
VK_RETURN = 0x0D


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class _InputDriver:
    def __init__(self) -> None:
        self.sendinput_ok_count = 0
        self.fallback_count = 0
        self.user32 = ctypes.windll.user32 if sys.platform == "win32" else None

    @property
    def mode_summary(self) -> str:
        if self.sendinput_ok_count > 0 and self.fallback_count == 0:
            return f"WIN32_SENDINPUT ({self.sendinput_ok_count} OS events)"
        if self.sendinput_ok_count > 0:
            return f"MIXED (SendInput={self.sendinput_ok_count}, Fallback={self.fallback_count})"
        return f"TK_EVENT_FALLBACK ({self.fallback_count} events; desktop non-interactive)"

    def focus_window(self, win: tk.Misc) -> None:
        try:
            top = win.winfo_toplevel()
            top.deiconify()
            top.lift()
            top.focus_force()
            if self.user32 is not None:
                hwnd = int(top.wm_frame(), 16) if top.wm_frame() != "0x0" else top.winfo_id()
                self.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def click_widget(self, widget: tk.Widget) -> None:
        widget.update_idletasks()
        w = max(4, widget.winfo_width())
        h = max(4, widget.winfo_height())
        sx = widget.winfo_rootx() + w // 2
        sy = widget.winfo_rooty() + h // 2
        self.focus_window(widget)

        used_os = False
        if self.user32 is not None:
            self.user32.SetCursorPos(int(sx), int(sy))
            time.sleep(0.03)
            down = INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)))
            up = INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)))
            arr = (INPUT * 2)(down, up)
            sent = self.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT))
            # Verify OS did not silently block SendInput on a locked/headless station
            pt = wintypes.POINT()
            self.user32.GetCursorPos(ctypes.byref(pt))
            if sent == 2 and abs(pt.x - sx) <= 4 and abs(pt.y - sy) <= 4:
                self.sendinput_ok_count += 2
                used_os = True
        if not used_os:
            self.fallback_count += 1
            cx, cy = w // 2, h // 2
            widget.event_generate("<Enter>", x=cx, y=cy)
            widget.event_generate("<ButtonPress-1>", x=cx, y=cy)
            widget.event_generate("<ButtonRelease-1>", x=cx, y=cy)

    def press_key(self, target_widget: tk.Widget, vk_code: int, tk_keysym: str) -> None:
        self.focus_window(target_widget)
        target_widget.focus_force()
        time.sleep(0.02)
        used_os = False
        if self.user32 is not None:
            fg = self.user32.GetForegroundWindow()
            top = target_widget.winfo_toplevel()
            top_hwnd = int(top.wm_frame(), 16) if top.wm_frame() != "0x0" else top.winfo_id()
            if fg and (fg == top_hwnd or fg == top.winfo_id()):
                kd = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk_code, 0, 0, 0, 0)))
                ku = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk_code, 0, KEYEVENTF_KEYUP, 0, 0)))
                arr = (INPUT * 2)(kd, ku)
                if self.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT)) == 2:
                    self.sendinput_ok_count += 2
                    used_os = True
        if not used_os:
            self.fallback_count += 1
            target_widget.event_generate(tk_keysym)


# ==============================================================================
# Local Deterministic Test HTTP Server (Range & Non-Range Endpoints)
# ==============================================================================


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass


def _start_local_server(throttle_state: dict[str, Any]):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def end_headers(self):
            self.send_header("Connection", "close")
            self.close_connection = True
            super().end_headers()

        def do_HEAD(self):
            is_norange = self.path.startswith("/norange")
            self.send_response(200)
            self.send_header("Accept-Ranges", "none" if is_norange else "bytes")
            self.send_header("Content-Length", str(len(LOCAL_PAYLOAD_1M)))
            self.send_header("ETag", '"repro-s3b-v1"')
            self.end_headers()

        def do_GET(self):
            is_norange = self.path.startswith("/norange")
            rng = (self.headers.get("Range") or "").strip()
            start, end = 0, len(LOCAL_PAYLOAD_1M) - 1
            use_206 = False
            if (not is_norange) and rng.startswith("bytes="):
                sp, ep = rng.split("=", 1)[1].split(",")[0].strip().split("-", 1)
                start = int(sp) if sp else 0
                end = min(int(ep) if ep else len(LOCAL_PAYLOAD_1M) - 1, len(LOCAL_PAYLOAD_1M) - 1)
                use_206 = 0 <= start <= end < len(LOCAL_PAYLOAD_1M)
            view = memoryview(LOCAL_PAYLOAD_1M)[start : end + 1] if use_206 else memoryview(LOCAL_PAYLOAD_1M)
            self.send_response(206 if use_206 else 200)
            self.send_header("Accept-Ranges", "none" if is_norange else "bytes")
            if use_206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(LOCAL_PAYLOAD_1M)}")
            self.send_header("Content-Length", str(len(view)))
            self.send_header("ETag", '"repro-s3b-v1"')
            self.end_headers()

            if rng == "bytes=0-0":
                self.wfile.write(bytes(view))
                self.wfile.flush()
                return

            pos = 0
            while pos < len(view):
                delay_s = float(throttle_state.get("delay_s", 0.0))
                chunk = bytes(view[pos : pos + 16384])
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except Exception:
                    return
                pos += len(chunk)
                if delay_s > 0:
                    time.sleep(delay_s)

    srv = _QuietServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th


# ==============================================================================
# Main Real-Click Orchestrator Inside Live root.mainloop()
# ==============================================================================


def run_repro(offline_only: bool = False) -> int:
    real_cfg_dir = os.path.join(os.path.expanduser("~"), ".idm_clone")
    real_appdata_dir = get_default_app_data_dir()
    real_settings_path = os.path.join(real_cfg_dir, "settings.json")
    real_tasks_path = os.path.join(real_cfg_dir, "tasks.json")
    appdata_settings_path = os.path.join(real_appdata_dir, "settings.json")
    appdata_tasks_path = os.path.join(real_appdata_dir, "tasks.json")
    before_settings_fp = _file_fingerprint(real_settings_path)
    before_tasks_fp = _file_fingerprint(real_tasks_path)
    before_appdata_settings_fp = _file_fingerprint(appdata_settings_path)
    before_appdata_tasks_fp = _file_fingerprint(appdata_tasks_path)

    results: list[tuple[str, bool, str]] = []
    public_bytes_downloaded = {"total": 0}
    driver = _InputDriver()
    throttle_state = {"delay_s": 0.03}
    srv, srv_th = _start_local_server(throttle_state)
    port = srv.server_address[1]

    with tempfile.TemporaryDirectory(prefix="jpd_repro_s3b_") as tmp_dir:
        dl_dir = os.path.join(tmp_dir, "Downloads")
        os.makedirs(dl_dir, exist_ok=True)
        settings.config_path = os.path.join(tmp_dir, "isolated_settings.json")
        settings.data = {
            "settings_version": 1,
            "language": "en",
            "category_paths": {
                k: dl_dir
                for k in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi")
            },
            "max_connections": 8,
            "connection_type": "high",
            "browser_integration": {"chrome": True, "edge": True, "firefox": True, "opera": False, "brave": True},
            "autorun_startup": False,
            "close_to_tray": False,
            "start_minimized": False,
            "play_sound_on_complete": False,
            "confirm_on_delete": False,
            "autoclose_progress": False,
            "show_complete_dialog": False,
            "monitor_clipboard": False,
            "reduced_motion": False,
            "opaque_mode": False,
            "file_types": "ZIP RAR MP4 PDF ZSYNC GZ BIN",
            "exceptions": "",
            "temp_dir": os.path.join(tmp_dir, "Temp"),
        }
        settings._save()

        root = tk.Tk()
        root.geometry("1080x660+60+60")
        app = JPDApp(root)
        app.apply_language("en")
        root.deiconify()
        root.state("normal")

        done_ev = threading.Event()
        fatal_err: list[str] = []

        def _call_on_ui(fn: Callable[[], Any], timeout_s: float = 8.0) -> Any:
            box: dict[str, Any] = {}
            ev = threading.Event()

            def _wrapped():
                try:
                    box["val"] = fn()
                except Exception as exc:
                    box["err"] = exc
                finally:
                    ev.set()

            root.after(0, _wrapped)
            if not ev.wait(timeout=timeout_s):
                raise TimeoutError("Timed out waiting for UI callback")
            if "err" in box:
                raise box["err"]
            return box.get("val")

        def _wait_ui(pred: Callable[[], bool], timeout_s: float = 20.0) -> bool:
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                if _call_on_ui(lambda: (app._tick_ui(), bool(pred()))[1]):
                    return True
                time.sleep(0.05)
            return False

        def _find_dialog(cls_type: type) -> Optional[Any]:
            def _lookup():
                import gc
                for ch in root.winfo_children():
                    if isinstance(ch, tk.Toplevel) and ch.winfo_exists():
                        owner = getattr(ch, "_owner_dialog", None)
                        if isinstance(owner, cls_type):
                            return owner
                for obj in gc.get_objects():
                    if isinstance(obj, cls_type) and getattr(obj, "top", None) is not None:
                        try:
                            if obj.top.winfo_exists():
                                return obj
                        except Exception:
                            pass
                return None

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                found = _call_on_ui(_lookup)
                if found is not None:
                    return found
                time.sleep(0.04)
            return None

        def _record(name: str, ok: bool, detail: str) -> None:
            results.append((name, ok, detail))
            tag = "PASS" if ok else "FAIL"
            print(f"[{tag}] {name}: {detail}", flush=True)

        def _click_ui(widget_getter: Callable[[], tk.Widget]) -> None:
            coords = _call_on_ui(
                lambda: (
                    widget_getter().update_idletasks(),
                    driver.focus_window(widget_getter()),
                    (
                        widget_getter(),
                        max(4, widget_getter().winfo_width()),
                        max(4, widget_getter().winfo_height()),
                        widget_getter().winfo_rootx() + max(4, widget_getter().winfo_width()) // 2,
                        widget_getter().winfo_rooty() + max(4, widget_getter().winfo_height()) // 2,
                    ),
                )[2]
            )
            w_ref, w, h, sx, sy = coords
            used_os = False
            if driver.user32 is not None:
                driver.user32.SetCursorPos(int(sx), int(sy))
                time.sleep(0.03)
                down = INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)))
                up = INPUT(type=INPUT_MOUSE, u=_INPUTUNION(mi=MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)))
                arr = (INPUT * 2)(down, up)
                sent = driver.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT))
                pt = wintypes.POINT()
                driver.user32.GetCursorPos(ctypes.byref(pt))
                if sent == 2 and abs(pt.x - sx) <= 6 and abs(pt.y - sy) <= 6:
                    driver.sendinput_ok_count += 2
                    used_os = True
            if not used_os:
                driver.fallback_count += 1
                cx, cy = w // 2, h // 2

                def _tk_fallback():
                    try:
                        w_ref.event_generate("<Enter>", x=cx, y=cy)
                        w_ref.event_generate("<ButtonPress-1>", x=cx, y=cy)
                        w_ref.event_generate("<ButtonRelease-1>", x=cx, y=cy)
                    except Exception:
                        pass

                root.after(0, _tk_fallback)
            time.sleep(0.12)

        def _press_key_ui(widget_getter: Callable[[], tk.Widget], vk_code: int, tk_keysym: str) -> None:
            w_ref, top_hwnd, top_id = _call_on_ui(
                lambda: (
                    driver.focus_window(widget_getter()),
                    widget_getter().focus_force(),
                    (
                        widget_getter(),
                        int(widget_getter().winfo_toplevel().wm_frame(), 16)
                        if widget_getter().winfo_toplevel().wm_frame() != "0x0"
                        else widget_getter().winfo_toplevel().winfo_id(),
                        widget_getter().winfo_toplevel().winfo_id(),
                    ),
                )[2]
            )
            time.sleep(0.03)
            used_os = False
            if driver.user32 is not None:
                fg = driver.user32.GetForegroundWindow()
                if fg and (fg == top_hwnd or fg == top_id):
                    kd = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk_code, 0, 0, 0, 0)))
                    ku = INPUT(type=INPUT_KEYBOARD, u=_INPUTUNION(ki=KEYBDINPUT(vk_code, 0, KEYEVENTF_KEYUP, 0, 0)))
                    arr = (INPUT * 2)(kd, ku)
                    if driver.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(INPUT)) == 2:
                        driver.sendinput_ok_count += 2
                        used_os = True
            if not used_os:
                driver.fallback_count += 1
                root.after(0, lambda: w_ref.event_generate(tk_keysym))
            time.sleep(0.10)

        def _scenario_worker():
            try:
                os.environ["JPD_FORCE_DIALOG_PROBE"] = "1"
                time.sleep(0.35)
                # 1. Click "+ Add URL" -> New download -> click "Download later" -> Queued + Start all (1)
                _call_on_ui(lambda: root.clipboard_clear())
                _click_ui(lambda: app.btn_add)
                add_dlg = _find_dialog(AddUrlDialog)
                assert add_dlg is not None, "AddUrlDialog did not open on real click"
                url_q = f"http://127.0.0.1:{port}/range_item1.bin"
                _call_on_ui(lambda: add_dlg.url_var.set(url_q))
                time.sleep(0.08)
                _click_ui(lambda: add_dlg.btn_ok)

                info_dlg = _find_dialog(DownloadInfoDialog)
                assert info_dlg is not None, "DownloadInfoDialog did not open after + Download click"
                _wait_ui(lambda: info_dlg.probed_size == len(LOCAL_PAYLOAD_1M), timeout_s=5.0)
                _click_ui(lambda: info_dlg.btn_later)
                ok_q = _wait_ui(
                    lambda: len(app.queue.list_tasks(status=TaskStatus.QUEUED)) == 1
                    and app.btn_start_all_queued.cget("state") == "normal"
                    and app.btn_start_all_queued.cget("text") == "Start all (1)",
                    timeout_s=5.0,
                )
                _record(
                    "1. Add URL -> Download later -> Start all (1)",
                    ok_q,
                    f"toolbar={_call_on_ui(lambda: app.btn_start_all_queued.cget('text'))!r}",
                )

                # 2. Real click on "Start all (1)" -> Space Pause -> Space Resume -> SHA-256 + visible "Resumed from xx%"
                t1 = app.queue.list_tasks()[0]
                throttle_state["delay_s"] = 0.04
                _click_ui(lambda: app.btn_start_all_queued)
                _wait_ui(lambda: t1.status == TaskStatus.DOWNLOADING and t1.bytes_downloaded >= 96 * 1024, timeout_s=8.0)
                _call_on_ui(lambda: (app.tree.selection_set(t1.task_id), app._sync_contextual_toolbar(allow_animate=False)))
                _press_key_ui(lambda: app.tree.viewport, VK_SPACE, "<space>")
                ok_paused = _wait_ui(lambda: t1.status == TaskStatus.PAUSED and t1.task_id not in app.active_threads, timeout_s=6.0)
                throttle_state["delay_s"] = 0.0
                _press_key_ui(lambda: app.tree.viewport, VK_SPACE, "<space>")
                ok_done1 = _wait_ui(lambda: t1.status == TaskStatus.COMPLETED, timeout_s=12.0)
                sha_ok1 = os.path.isfile(t1.output_path) and hashlib.sha256(open(t1.output_path, "rb").read()).hexdigest() == LOCAL_SHA_1M
                snap1 = _call_on_ui(lambda: build_details_snapshot(app, [t1], lang="en"))
                _record(
                    "2. Start all click + Space Pause/Resume + Last event",
                    bool(ok_paused and ok_done1 and sha_ok1 and "Resumed from " in (t1.resume_notice or "")),
                    f"notice={t1.resume_notice!r} details_last_event={snap1.get('last_event_text')!r} sha_ok={sha_ok1}",
                )

                # 3. Non-Range server -> honest single-connection notice & honest restart notice on Resume
                throttle_state["delay_s"] = 0.035
                url_nr = f"http://127.0.0.1:{port}/norange_item.bin"
                root.after(0, lambda: app._show_download_info_for_url(url_nr))
                info_nr = _find_dialog(DownloadInfoDialog)
                assert info_nr is not None, "DownloadInfoDialog for non-range URL did not open"
                _wait_ui(lambda: info_nr.probed_size == len(LOCAL_PAYLOAD_1M), timeout_s=5.0)
                _click_ui(lambda: info_nr.btn_start)
                _wait_ui(lambda: any(t.url == url_nr for t in app.queue.list_tasks()), timeout_s=5.0)
                t_nr = next(t for t in app.queue.list_tasks() if t.url == url_nr)
                _wait_ui(lambda: t_nr.bytes_downloaded >= 96 * 1024, timeout_s=8.0)
                prog_nr = _call_on_ui(lambda: app.progress_dialogs.get(t_nr.task_id))
                assert prog_nr is not None
                _click_ui(lambda: prog_nr.btn_pause)
                _wait_ui(lambda: t_nr.status == TaskStatus.PAUSED and t_nr.task_id not in app.active_threads, timeout_s=6.0)
                throttle_state["delay_s"] = 0.0
                _click_ui(lambda: prog_nr.btn_pause)
                ok_nr = _wait_ui(lambda: t_nr.status == TaskStatus.COMPLETED, timeout_s=12.0)
                sha_nr = os.path.isfile(t_nr.output_path) and hashlib.sha256(open(t_nr.output_path, "rb").read()).hexdigest() == LOCAL_SHA_1M
                _record(
                    "3. Non-Range Pause/Resume honest restart notice",
                    bool(ok_nr and sha_nr and "does not support resume, restarting" in (t_nr.resume_notice or "").lower()),
                    f"notice={t_nr.resume_notice!r} sha_ok={sha_nr}",
                )

                # 4. Minimum 840x500 window compact Start all + batch cap 3 ("Started 3 of 4, 1 waiting")
                throttle_state["delay_s"] = 0.05
                batch_ids: list[str] = []

                def _seed_4_queued():
                    root.geometry("840x500+60+60")
                    for idx in range(4):
                        tid_b = app.queue.add_task(
                            f"http://127.0.0.1:{port}/batch_{idx}.bin",
                            os.path.join(dl_dir, f"batch_{idx}.bin"),
                        )
                        batch_ids.append(tid_b)
                    app._tick_ui()

                _call_on_ui(_seed_4_queued)
                time.sleep(0.25)
                no_overflow = _call_on_ui(
                    lambda: app.btn_start_all_queued.winfo_x() + app.btn_start_all_queued.winfo_width()
                    <= app.contextual_bar.winfo_width() + 1
                )
                _click_ui(lambda: app.btn_start_all_queued)
                ok_cap = _wait_ui(
                    lambda: sum(1 for x in batch_ids if app.queue.get_task(x).status == TaskStatus.DOWNLOADING) == 3
                    and "Started 3 of 4, 1 waiting" in (app._resume_notice_full_text or ""),
                    timeout_s=6.0,
                )
                throttle_state["delay_s"] = 0.0
                ok_batch_done = _wait_ui(
                    lambda: all(app.queue.get_task(x).status == TaskStatus.COMPLETED for x in batch_ids),
                    timeout_s=20.0,
                )
                _call_on_ui(lambda: root.geometry("1080x660+60+60"))
                _record(
                    "4. Narrow 840x500 toolbar fit + Batch cap (3 of 4)",
                    bool(no_overflow and ok_cap and ok_batch_done),
                    f"840px_no_overflow={no_overflow} cap3_notice_ok={ok_cap} all_completed={ok_batch_done}",
                )

                # 5. Live public server (~5.63 MiB Ubuntu mirror, strictly < 15 MiB) Pause -> Resume -> verify
                if offline_only:
                    _record("5. Public server Pause/Resume (skipped --offline-only)", True, "offline-only requested")
                else:
                    out_pub = os.path.join(dl_dir, "ubuntu_live.zsync")
                    tid_pub = _call_on_ui(lambda: app.queue.add_task(PUBLIC_UBUNTU_URL, out_pub))
                    t_pub = app.queue.get_task(tid_pub)
                    _call_on_ui(lambda: app.resume_task_by_id(tid_pub))
                    got_partial = _wait_ui(
                        lambda: t_pub.bytes_downloaded >= 512 * 1024 or t_pub.status in (TaskStatus.COMPLETED, TaskStatus.FAILED),
                        timeout_s=25.0,
                    )
                    if t_pub.bytes_downloaded > MAX_PUBLIC_BUDGET_BYTES:
                        _call_on_ui(lambda: app.pause_task_by_id(tid_pub))
                        raise RuntimeError(f"Public download exceeded safety cap: {t_pub.bytes_downloaded}")
                    if t_pub.status == TaskStatus.DOWNLOADING:
                        _call_on_ui(lambda: (app.tree.selection_set(tid_pub), app._sync_contextual_toolbar(allow_animate=False)))
                        _click_ui(lambda: app.btn_toggle_pause_resume)
                        _wait_ui(lambda: t_pub.status == TaskStatus.PAUSED and tid_pub not in app.active_threads, timeout_s=8.0)
                        _click_ui(lambda: app.btn_toggle_pause_resume)
                    ok_pub = _wait_ui(lambda: t_pub.status == TaskStatus.COMPLETED, timeout_s=60.0)
                    pub_sz = os.path.getsize(out_pub) if os.path.isfile(out_pub) else 0
                    public_bytes_downloaded["total"] = pub_sz
                    hdr_magic = b""
                    if os.path.isfile(out_pub):
                        with open(out_pub, "rb") as fz:
                            hdr_magic = fz.read(6)
                    ok_pub_valid = bool(
                        got_partial
                        and ok_pub
                        and pub_sz == PUBLIC_EXPECTED_BYTES
                        and hdr_magic == b"zsync:"
                        and pub_sz <= MAX_PUBLIC_BUDGET_BYTES
                    )
                    _record(
                        "5. Live public Ubuntu CDN (5.63 MiB) Pause -> Resume",
                        ok_pub_valid,
                        f"size={pub_sz}/{PUBLIC_EXPECTED_BYTES} header={hdr_magic!r} notice={t_pub.resume_notice!r}",
                    )
            except Exception as exc:
                fatal_err.append(f"{type(exc).__name__}: {exc}")
            finally:
                done_ev.set()
                try:
                    root.after(0, root.quit)
                except Exception:
                    pass

        worker = threading.Thread(target=_scenario_worker, daemon=True)
        worker.start()
        root.mainloop()
        worker.join(timeout=5.0)

        try:
            for dlg in list(getattr(app, "progress_dialogs", {}).values()):
                try:
                    dlg.close()
                except Exception:
                    pass
            app.quit_app()
            if root.winfo_exists():
                root.destroy()
            AmbientMeshEngine.get_shared().stop_animation()
            drain_deferred_tk_gc()
        except Exception:
            pass

    srv.shutdown()
    srv.server_close()
    srv_th.join(timeout=2.0)

    after_settings_fp = _file_fingerprint(real_settings_path)
    after_tasks_fp = _file_fingerprint(real_tasks_path)
    after_appdata_settings_fp = _file_fingerprint(appdata_settings_path)
    after_appdata_tasks_fp = _file_fingerprint(appdata_tasks_path)
    settings_untouched = (
        (before_settings_fp == after_settings_fp)
        and (before_tasks_fp == after_tasks_fp)
        and (before_appdata_settings_fp == after_appdata_settings_fp)
        and (before_appdata_tasks_fp == after_appdata_tasks_fp)
    )
    _record(
        "6. User real settings.json & tasks.json untouched",
        settings_untouched,
        f"legacy_unchanged={before_settings_fp == after_settings_fp and before_tasks_fp == after_tasks_fp} appdata_unchanged={before_appdata_settings_fp == after_appdata_settings_fp and before_appdata_tasks_fp == after_appdata_tasks_fp}",
    )

    pub_mib = public_bytes_downloaded["total"] / (1024 * 1024)
    all_passed = (not fatal_err) and all(ok for _, ok, _ in results) and len(results) >= 6

    print("\n" + "=" * 76)
    print("JUST PRESS DOWNLOAD — S3b REAL-CLICK VERIFICATION REPORT")
    print("=" * 76)
    print(f"Input driver mode     : {driver.mode_summary}")
    print(f"Public data downloaded: {pub_mib:.2f} MiB (cap <= 15.00 MiB / ~30 MB)")
    print(f"Real settings.json    : {'UNTOUCHED (verified SHA-256)' if settings_untouched else 'MODIFIED (!)'}")
    if fatal_err:
        print(f"Fatal error           : {fatal_err[0]}")
    print("-" * 76)
    for name, ok, detail in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name} -> {detail}")
    print("=" * 76)
    print(f"OVERALL RESULT: {'ALL CHECKS PASSED (exit 0)' if all_passed else 'FAILED (exit 1)'}")
    print("=" * 76)
    return 0 if all_passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Run real-click S3b E2E verification on interactive desktop.")
    parser.add_argument(
        "--offline-only",
        action="store_true",
        help="Run only local HTTP server checks (skip ~5.63 MiB public Ubuntu CDN check).",
    )
    args = parser.parse_args()
    return run_repro(offline_only=args.offline_only)


if __name__ == "__main__":
    sys.exit(main())
