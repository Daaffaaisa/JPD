"""Regression tests for window-resize cache stability, lifecycle safety, shimmer resume,
and GlassTableView canvas item reuse."""

import os
import sys
import tempfile
import time
import types
import tkinter as tk
import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from jpd_gui.app import JPDApp
from jpd_gui.glass_table import GlassTableView
from jpd_gui.settings import settings
from jpd_gui.theme import AmbientMeshEngine, GLASS_FILL_RGBA, TABLE_SURFACE_RGBA
from jpd_scheduler.queue import TaskStatus


def _create_isolated_app(geom: str = "1280x800+30+30", tk_scaling: float | None = None):
    tmp_dir = tempfile.mkdtemp(prefix="jpd_resize_test_")
    settings.config_path = os.path.join(tmp_dir, "settings.json")
    settings.data = {
        "category_paths": {},
        "max_connections": 8,
        "language": "en",
        "reduced_motion": False,
        "opaque_mode": False,
    }
    root = tk.Tk()
    if tk_scaling is not None:
        root.tk.call("tk", "scaling", tk_scaling)
    root.geometry(geom)
    app = JPDApp(root)
    app.set_language("en")
    root.deiconify()
    root.state("normal")
    root.geometry(geom)
    root.update()
    time.sleep(0.18)
    for _ in range(4):
        root.update()
        time.sleep(0.01)
    return root, app


def _close_app(root, app):
    try:
        app.server.stop()
    except Exception:
        pass
    try:
        if app.tray_icon:
            app.tray_icon.stop()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


def test_glass_cache_keys_independent_of_window_size():
    root = tk.Tk()
    try:
        eng = AmbientMeshEngine.get_shared()
        p1 = eng.create_glass_panel_pil(
            w=232, h=400, r=20, root_x=16, root_y=16,
            tint_rgba=GLASS_FILL_RGBA, win_w=1280, win_h=800, opaque_bg=(10, 13, 20),
        )
        p2 = eng.create_glass_panel_pil(
            w=232, h=400, r=20, root_x=16, root_y=16,
            tint_rgba=GLASS_FILL_RGBA, win_w=840, win_h=500, opaque_bg=(10, 13, 20),
        )
        assert p1 is p2

        # 16px quantized root coordinates should hit the exact same cached backdrop entry
        eng.create_glass_backdrop(w=300, h=200, root_x=18, root_y=18, tint_rgba=TABLE_SURFACE_RGBA, win_w=1280, win_h=800)
        b_key = (304, 208, 16, 16, TABLE_SURFACE_RGBA, False)
        assert b_key in eng._backdrop_img_cache
        eng._backdrop_img_cache.move_to_end(b_key, last=False)
        before_obj = eng._backdrop_img_cache[b_key]
        eng.create_glass_backdrop(w=300, h=200, root_x=24, root_y=28, tint_rgba=TABLE_SURFACE_RGBA, win_w=840, win_h=500)
        assert eng._backdrop_img_cache[b_key] is before_obj
    finally:
        root.destroy()


def test_resize_lifecycle_never_stuck_and_ignores_degenerate_configure():
    root, app = _create_isolated_app("1280x800+30+30")
    try:
        assert getattr(root, "_window_resizing", False) is False
        assert app._resize_overlay.active is False

        # Degenerate 0x0, 1x1, non-root widget, and unchanged (1280, 800) Configure events
        cur_w, cur_h = app._last_root_dims
        for ev in (
            types.SimpleNamespace(widget=root, width=0, height=0),
            types.SimpleNamespace(widget=root, width=1, height=1),
            types.SimpleNamespace(widget=app.sidebar_frame, width=100, height=100),
            types.SimpleNamespace(widget=root, width=cur_w, height=cur_h),
        ):
            app._on_root_configure(ev)
            assert getattr(root, "_window_resizing", False) is False
            assert app._resize_overlay.active is False
            assert bool(app.paned.container.winfo_ismapped()) is True

        # Trigger live resize -> settle (< 200 ms) restores normal full-quality UI cleanly
        root.geometry("960x640+30+30")
        root.update()
        assert getattr(root, "_window_resizing", False) is True
        assert app._resize_overlay.active is True

        time.sleep(0.18)
        root.update()
        root.update_idletasks()
        assert getattr(root, "_window_resizing", False) is False
        assert app._resize_overlay.active is False
        assert bool(app.paned.container.winfo_ismapped()) is True
        assert bool(app.statusbar_outer.winfo_ismapped()) is True
    finally:
        _close_app(root, app)


def test_resize_maximize_restore_and_minimize_tray_shimmer_resume():
    root, app = _create_isolated_app("1280x800+30+30")
    try:
        tid = app.queue.add_task(url="https://example.org/movie.mp4", output_path="C:/Downloads/movie.mp4")
        t = app.queue.get_task(tid)
        t.status = TaskStatus.DOWNLOADING
        t.bytes_downloaded = 25 * 1024 * 1024
        t.total_bytes = 100 * 1024 * 1024
        app._tick_ui()
        root.update()

        # 1. Single-Configure Maximize -> settle -> Restore -> settle
        root.state("zoomed")
        root.update()
        time.sleep(0.20)
        root.update()
        assert getattr(root, "_window_resizing", False) is False
        assert app._resize_overlay.active is False
        assert app.tree._shimmer_paused is False

        root.state("normal")
        root.geometry("1280x800+30+30")
        root.update()
        time.sleep(0.20)
        root.update()
        assert getattr(root, "_window_resizing", False) is False
        assert app._resize_overlay.active is False
        assert app.tree._shimmer_paused is False

        # 2. Mid-drag minimize to tray must immediately clear resize state and pause shimmer,
        #    and restore from tray must resume shimmer cleanly.
        root.geometry("920x560+30+30")
        root.update()
        assert getattr(root, "_window_resizing", False) is True
        assert app.tree._shimmer_paused is True

        app.minimize_to_tray()
        root.update()
        assert getattr(root, "_window_resizing", False) is False
        assert app._resize_overlay.active is False
        assert app.tree._shimmer_paused is True

        app.restore_from_tray()
        time.sleep(0.05)
        root.update()
        assert getattr(root, "_window_resizing", False) is False
        assert app._resize_overlay.active is False
        assert bool(app.paned.container.winfo_ismapped()) is True
        assert app.tree._shimmer_paused is False

        # 3. Mid-drag window iconify/deiconify (<Unmap>/<Map>) lifecycle check
        root.geometry("880x540+30+30")
        root.update()
        assert getattr(root, "_window_resizing", False) is True
        root.iconify()
        root.update()
        assert getattr(root, "_window_resizing", False) is False
        assert app._resize_overlay.active is False

        root.deiconify()
        root.state("normal")
        time.sleep(0.05)
        root.update()
        assert getattr(root, "_window_resizing", False) is False
        assert app.tree._shimmer_paused is False
    finally:
        _close_app(root, app)


def test_post_settle_visual_state_matches_fresh_render():
    root_ref, app_ref = _create_isolated_app("960x640+40+40")
    try:
        app_ref.queue.add_task(url="https://example.org/a.zip", output_path="C:/Downloads/a.zip")
        app_ref._tick_ui()
        root_ref.update()
        time.sleep(0.18)
        root_ref.update()
        ref_state = (
            app_ref.sidebar_frame._panel_cache_key,
            app_ref.stat_bar._cache_key,
            app_ref.stat_bar._spark_visible,
            app_ref.table_container._panel_cache_key,
            app_ref.tree._header_glass_key,
            app_ref.tree._viewport_glass_key,
            app_ref.tree._col_config["name"]["width"],
            app_ref.tree._col_config["status"]["width"],
            app_ref.tree._col_config["speed"]["width"],
        )
    finally:
        _close_app(root_ref, app_ref)

    root_drag, app_drag = _create_isolated_app("1280x800+40+40")
    try:
        app_drag.queue.add_task(url="https://example.org/a.zip", output_path="C:/Downloads/a.zip")
        app_drag._tick_ui()
        root_drag.update()
        for w, h in ((1100, 700), (840, 500), (960, 640)):
            root_drag.geometry(f"{w}x{h}+40+40")
            root_drag.update()
        time.sleep(0.18)
        root_drag.update()
        drag_state = (
            app_drag.sidebar_frame._panel_cache_key,
            app_drag.stat_bar._cache_key,
            app_drag.stat_bar._spark_visible,
            app_drag.table_container._panel_cache_key,
            app_drag.tree._header_glass_key,
            app_drag.tree._viewport_glass_key,
            app_drag.tree._col_config["name"]["width"],
            app_drag.tree._col_config["status"]["width"],
            app_drag.tree._col_config["speed"]["width"],
        )
        assert drag_state == ref_state
    finally:
        _close_app(root_drag, app_drag)


def test_glass_table_reuses_canvas_items_during_resize():
    root = tk.Tk()
    try:
        root.geometry("920x480+20+20")
        table = GlassTableView(root)
        table.pack(fill=tk.BOTH, expand=True)
        for i in range(4):
            table.insert(
                "",
                "end",
                iid=f"r{i}",
                values=(
                    f"presentation_video_{i}.mp4",
                    "Downloading" if i == 0 else "Completed",
                    "120 MB",
                    "12.4 MB/s" if i == 0 else "—",
                ),
                tags=("downloading",) if i == 0 else ("completed",),
                meta={
                    "url": f"https://cdn.example.org/assets/presentation_video_{i}.mp4",
                    "pct": 55.0 if i == 0 else 100.0,
                    "eta_text": "~5 s left" if i == 0 else "",
                },
            )
        root.update()
        before_ids = {k: v for k, v in table._row_widgets["r0"].items() if k != "all"}
        before_name_w = table._col_config["name"]["width"]

        table.set_resizing(True, resume_shimmer=False)
        root.geometry("680x400+20+20")
        root.update()
        mid_ids = {k: v for k, v in table._row_widgets["r0"].items() if k != "all"}
        mid_name_w = table._col_config["name"]["width"]
        assert mid_ids == before_ids
        assert mid_name_w != before_name_w

        table.set_resizing(False, resume_shimmer=True)
        root.geometry("880x460+20+20")
        root.update()
        after_ids = {k: v for k, v in table._row_widgets["r0"].items() if k != "all"}
        assert after_ids == before_ids
    finally:
        root.destroy()


def _get_win32_hwnd(root: tk.Tk) -> int:
    import ctypes
    user32 = ctypes.WinDLL("user32", use_last_error=False)
    fid = root.wm_frame()
    if fid and fid != "0x0":
        try:
            return int(fid, 16)
        except Exception:
            pass
    hwnd_c = root.winfo_id()
    parent = user32.GetParent(hwnd_c)
    return parent if parent else hwnd_c


def _capture_client_printwindow(root: tk.Tk):
    import ctypes
    import ctypes.wintypes as wt
    from PIL import Image

    class _BMIH(ctypes.Structure):
        _fields_ = [
            ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
            ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
            ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
            ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
        ]

    class _BMI(ctypes.Structure):
        _fields_ = [("bmiHeader", _BMIH), ("bmiColors", wt.DWORD * 3)]

    user32 = ctypes.WinDLL("user32", use_last_error=False)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=False)
    hwnd = _get_win32_hwnd(root)
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)
    hdc_win = user32.GetWindowDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old = gdi32.SelectObject(hdc_mem, hbmp)
    ok = user32.PrintWindow(hwnd, hdc_mem, 2)
    if not ok:
        user32.PrintWindow(hwnd, hdc_mem, 0)
    bmi = _BMI()
    bmi.bmiHeader.biSize = ctypes.sizeof(_BMIH)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
    gdi32.SelectObject(hdc_mem, old)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(hdc_mem)
    user32.ReleaseDC(hwnd, hdc_win)
    full_img = Image.frombuffer("RGBA", (w, h), bytes(buf), "raw", "BGRA", 0, 1).convert("RGB")

    pt = wt.POINT(0, 0)
    user32.ClientToScreen(root.winfo_id(), ctypes.byref(pt))
    crect = wt.RECT()
    user32.GetClientRect(root.winfo_id(), ctypes.byref(crect))
    cx = max(0, pt.x - rect.left)
    cy = max(0, pt.y - rect.top)
    cw = max(1, crect.right - crect.left)
    ch = max(1, crect.bottom - crect.top)
    return full_img.crop((cx, cy, min(w, cx + cw), min(h, cy + ch)))


def _populate_deterministic_tasks(app: JPDApp):
    from collections import deque

    specs = [
        ("release_bundle_alpha.zip", TaskStatus.COMPLETED, 24_000_000, 1.0),
        ("stream_capture_clip.mp4", TaskStatus.DOWNLOADING, 48_000_000, 0.62),
        ("design_system_tokens.pdf", TaskStatus.QUEUED, 15_000_000, 0.0),
        ("installer_setup_x64.exe", TaskStatus.COMPLETED, 16_000_000, 1.0),
        ("patch_notes_v2.pdf", TaskStatus.PAUSED, 8_000_000, 0.40),
        ("broken_archive_part.7z", TaskStatus.FAILED, 12_000_000, 0.25),
        ("dataset_part_01.tar.gz", TaskStatus.COMPLETED, 32_000_000, 1.0),
    ]
    for name, status, total, frac in specs:
        tid = app.queue.add_task(url=f"https://cdn.example.org/{name}", output_path=f"C:/Downloads/{name}")
        t = app.queue.get_task(tid)
        t.status = status
        t.total_bytes = total
        t.bytes_downloaded = int(total * frac)
        t.speed_bps = 0.0
        if status == TaskStatus.DOWNLOADING:
            app.task_speeds[tid] = 3_600_000.0
            app.last_bytes[tid] = t.bytes_downloaded
            app.last_time[tid] = time.time() + 999.0
    app.speed_history = deque([0.0] * 60, maxlen=60)
    app._tick_ui()


def _pump_until(root: tk.Tk, pred, timeout_s: float = 2.0):
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        root.update()
        if pred():
            return True
        time.sleep(0.01)
    root.update()
    return bool(pred())


def _diff_images_strict(im_a, im_b):
    from PIL import ImageChops

    assert im_a.size == im_b.size, f"Size mismatch {im_a.size} != {im_b.size}"
    diff = ImageChops.difference(im_a, im_b)
    w, h = im_a.size
    px = diff.get_flattened_data() if hasattr(diff, "get_flattened_data") else diff.getdata()
    changed_coords = []
    max_ch = 0
    for idx, (dr, dg, db) in enumerate(px):
        m = max(dr, dg, db)
        if m > max_ch:
            max_ch = m
        if m > 8:
            changed_coords.append((idx % w, idx // w))
    changed_pct = (len(changed_coords) / float(w * h)) * 100.0
    return changed_pct, max_ch, changed_coords


@pytest.mark.desktop_focus
@pytest.mark.skipif(sys.platform != "win32", reason="Win32 PrintWindow and SC_SIZE modal drag test")
def test_real_modal_drag_settled_matches_fresh_render_pixel_diff():
    import ctypes
    import ctypes.wintypes as wt
    import threading

    user32 = ctypes.WinDLL("user32", use_last_error=False)
    WM_SYSCOMMAND = 0x0112
    SC_SIZE_BR = 0xF008
    WM_KEYDOWN = 0x0100
    VK_RETURN = 0x0D
    VK_LEFT = 0x25
    VK_UP = 0x26

    # Fit initial geometry inside active display height so Win32 PrintWindow never clips
    # the bottom statusbar on 1366x768 displays or 1024x768 CI runners.
    _tmp_probe = tk.Tk()
    _tmp_probe.withdraw()
    _sw = max(800, int(_tmp_probe.winfo_screenwidth() or 1280))
    _sh = max(600, int(_tmp_probe.winfo_screenheight() or 800))
    _tmp_probe.destroy()
    _init_w = min(1280, max(760, _sw - 60))
    _init_h = min(800, max(540, _sh - 108))
    _pos_xy = "+20+10"
    root_drag, app_drag = _create_isolated_app(f"{_init_w}x{_init_h}{_pos_xy}")
    during_imgs = []
    settled_snapshots = []
    worker_err = []

    try:
        _populate_deterministic_tasks(app_drag)
        for _ in range(6):
            root_drag.update()
            time.sleep(0.015)

        root_drag.lift()
        root_drag.focus_force()
        root_drag.update()

        hwnd = _get_win32_hwnd(root_drag)
        rect0 = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect0))
        nc_dx = (rect0.right - rect0.left) - root_drag.winfo_width()
        nc_dy = (rect0.bottom - rect0.top) - root_drag.winfo_height()

        worker_done = [False]

        def drag_driver():
            try:
                time.sleep(0.15)
                # Pattern 1: Fast shrink burst -> clamped minimum -> capture DURING + release
                user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_SIZE_BR, 0)
                time.sleep(0.05)
                for cw, ch in ((min(1100, _init_w), min(700, _init_h)), (880, min(560, _init_h)), (740, 480), (640, 430)):
                    user32.SetWindowPos(hwnd, 0, 0, 0, cw + nc_dx, ch + nc_dy, 0x0016)
                    time.sleep(0.012)
                during_imgs.append(("fast_shrink", _capture_client_printwindow(root_drag)))
                for _ in range(18):
                    user32.PostMessageW(hwnd, WM_KEYDOWN, VK_LEFT, 0)
                    user32.PostMessageW(hwnd, WM_KEYDOWN, VK_UP, 0)
                    time.sleep(0.004)
                user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0)
            except Exception as exc:
                worker_err.append(exc)
            finally:
                worker_done[0] = True

        def pump_wait_min():
            if worker_done[0] and not app_drag._in_native_sizemove and not app_drag._resize_overlay.active:
                root_drag.quit()
                return
            root_drag.after(15, pump_wait_min)

        th = threading.Thread(target=drag_driver, daemon=True)
        th.start()
        root_drag.after(15, pump_wait_min)
        root_drag.mainloop()
        th.join(timeout=3.0)
        assert not worker_err, f"Worker error: {worker_err}"

        assert _pump_until(
            root_drag,
            lambda: (not app_drag._resize_overlay.active) and (not getattr(root_drag, "_window_resizing", True)),
            timeout_s=1.5,
        )
        time.sleep(0.06)
        root_drag.update()

        # Verify during-drag capture had zero green or cyan progress bars protruding past right border (x >= w - 15)
        for tag, im_dur in during_imgs:
            dw, dh = im_dur.size
            leaked_margin_px = 0
            px_dur = im_dur.load()
            for y in range(120, dh - 32):
                for x in range(dw - 14, dw):
                    r, g, b = px_dur[x, y]
                    if (g > 165 and r < 110) or (b > 185 and r < 110):
                        leaked_margin_px += 1
            assert leaked_margin_px == 0, f"Progress pixels protruded into right outer margin during {tag}: {leaked_margin_px}"

        # Verify GlassTableView did NOT accumulate duplicate canvas items
        expected_items = (
            1
            + sum(len(rw["all"]) for rw in app_drag.tree._row_widgets.values())
            + len(app_drag.tree.viewport.find_withtag("scroll_fade"))
        )
        assert len(app_drag.tree.viewport.find_all()) == expected_items

        settled_snapshots.append((
            "min_clamped",
            (root_drag.winfo_width(), root_drag.winfo_height()),
            _capture_client_printwindow(root_drag),
        ))

        # Pattern 2: Zig-zag -> enlarge -> shrink to 840x500 -> settle
        worker_done2 = [False]

        def drag_driver_zz():
            try:
                user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_SIZE_BR, 0)
                time.sleep(0.05)
                for cw, ch in ((min(980, _init_w), min(620, _init_h)), (680, 450), (min(1180, _init_w), min(740, _init_h)), (840, 500)):
                    user32.SetWindowPos(hwnd, 0, 0, 0, cw + nc_dx, ch + nc_dy, 0x0016)
                    time.sleep(0.014)
                during_imgs.append(("zigzag", _capture_client_printwindow(root_drag)))
                user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0)
            except Exception as exc:
                worker_err.append(exc)
            finally:
                worker_done2[0] = True

        def pump_wait_zz():
            if worker_done2[0] and not app_drag._in_native_sizemove and not app_drag._resize_overlay.active:
                root_drag.quit()
                return
            root_drag.after(15, pump_wait_zz)

        th2 = threading.Thread(target=drag_driver_zz, daemon=True)
        th2.start()
        root_drag.after(15, pump_wait_zz)
        root_drag.mainloop()
        th2.join(timeout=3.0)
        assert not worker_err, f"Worker error: {worker_err}"

        assert _pump_until(
            root_drag,
            lambda: (not app_drag._resize_overlay.active) and (not getattr(root_drag, "_window_resizing", True)),
            timeout_s=1.5,
        )
        time.sleep(0.06)
        root_drag.update()
        expected_items_zz = (
            1
            + sum(len(rw["all"]) for rw in app_drag.tree._row_widgets.values())
            + len(app_drag.tree.viewport.find_withtag("scroll_fade"))
        )
        assert len(app_drag.tree.viewport.find_all()) == expected_items_zz
        settled_snapshots.append((
            "zigzag_end",
            (root_drag.winfo_width(), root_drag.winfo_height()),
            _capture_client_printwindow(root_drag),
        ))
    finally:
        _close_app(root_drag, app_drag)

    # Pixel-diff each settled PrintWindow screenshot against a fresh render at exact same (w, h)
    for label, (fw, fh), dragged_im in settled_snapshots:
        root_f, app_f = _create_isolated_app(f"{fw}x{fh}{_pos_xy}")
        try:
            _populate_deterministic_tasks(app_f)
            for _ in range(6):
                root_f.update()
                time.sleep(0.015)
            fresh_im = _capture_client_printwindow(root_f)
            changed_pct, max_ch, coords = _diff_images_strict(dragged_im, fresh_im)
            outer_diff = [
                (x, y) for (x, y) in coords
                if x < 12 or x >= fw - 12 or y < 12 or y >= fh - 32
            ]
            assert len(outer_diff) == 0, f"[{label}] Pixels outside panels differ after settle: {outer_diff[:10]}"
            assert changed_pct <= 0.15, (
                f"[{label}] Settled UI pixel diff too high vs fresh {fw}x{fh}: "
                f"changed_pct={changed_pct:.3f}%, max_delta={max_ch}, sample={coords[:10]}"
            )
        finally:
            _close_app(root_f, app_f)


@pytest.mark.desktop_focus
@pytest.mark.timing
@pytest.mark.skipif(sys.platform != "win32", reason="Win32 SetWinEventHook modal drag and watchdog test")
def test_native_sizemove_hook_and_300ms_watchdog():
    import ctypes
    import ctypes.wintypes as wt
    import threading

    user32 = ctypes.WinDLL("user32", use_last_error=False)
    WM_SYSCOMMAND = 0x0112
    SC_SIZE_BR = 0xF008
    WM_KEYDOWN = 0x0100
    VK_RETURN = 0x0D

    root, app = _create_isolated_app("1080x680+50+50")
    try:
        assert app._orig_wndproc is not None
        assert app._wndproc_hwnd != 0

        hwnd = _get_win32_hwnd(root)
        rect0 = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect0))
        nc_dx = (rect0.right - rect0.left) - root.winfo_width()
        nc_dy = (rect0.bottom - rect0.top) - root.winfo_height()

        try:
            root.deiconify()
            root.lift()
            root.focus_force()
            root.update()
        except Exception:
            pass

        mid_state = {}
        err = []

        def hold_and_release():
            try:
                time.sleep(0.10)
                user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_SIZE_BR, 0)
                # Wait up to 0.5s (monotonic) for WM_ENTERSIZEMOVE to enter native modal loop under load
                enter_deadline = time.monotonic() + 0.5
                while time.monotonic() < enter_deadline and not app._in_native_sizemove:
                    time.sleep(0.01)
                user32.SetWindowPos(hwnd, 0, 0, 0, 860 + nc_dx, 540 + nc_dy, 0x0016)
                time.sleep(0.22)  # Exceeds old 125ms settle timer while still inside modal drag!
                mid_state["ov_active"] = bool(app._resize_overlay.active)
                mid_state["in_native"] = bool(app._in_native_sizemove)
                mid_state["exit_t0"] = time.perf_counter()
                user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0)
            except Exception as exc:
                err.append(exc)

        loop_deadline = time.monotonic() + 3.0

        def poll_done():
            if "exit_t0" in mid_state and not app._in_native_sizemove and not app._resize_overlay.active:
                mid_state["settle_ms"] = (time.perf_counter() - mid_state["exit_t0"]) * 1000.0
                root.quit()
                return
            if time.monotonic() >= loop_deadline:
                root.quit()
                return
            root.after(10, poll_done)

        th = threading.Thread(target=hold_and_release, daemon=True)
        th.start()
        root.after(10, poll_done)
        root.mainloop()
        th.join(timeout=3.0)
        assert not err, f"Worker error: {err}"
        assert mid_state.get("ov_active") is True
        assert mid_state.get("in_native") is True
        assert mid_state.get("settle_ms", 9999.0) < 250.0
        assert app._resize_overlay.active is False
        assert getattr(root, "_window_resizing", False) is False

        # Safety watchdog test: simulate missed MOVESIZEEND (> 300ms idle & mouse button released)
        app.root.geometry("820x520+50+50")
        app.root.update()
        assert app._resize_overlay.active is True
        app._in_native_sizemove = True
        app._drag_had_lbutton = True
        app._last_configure_ts = time.monotonic() - 0.35
        app._is_lbutton_down = lambda: False  # type: ignore[method-assign]
        app._check_resize_watchdog()
        assert app._in_native_sizemove is False
        assert app._resize_overlay.active is False
        assert getattr(app.root, "_window_resizing", False) is False
        assert app.tree._shimmer_paused is False
    finally:
        _close_app(root, app)


def _widget_bbox_rel(widget: tk.Widget, root: tk.Tk) -> tuple[int, int, int, int]:
    rx = root.winfo_rootx()
    ry = root.winfo_rooty()
    wx1 = widget.winfo_rootx() - rx
    wy1 = widget.winfo_rooty() - ry
    wx2 = wx1 + widget.winfo_width()
    wy2 = wy1 + widget.winfo_height()
    return (max(0, wx1), max(0, wy1), max(1, wx2), max(1, wy2))


def _measure_overlay_vs_settled_areas(root: tk.Tk, app: JPDApp) -> tuple[dict[str, float], Any, Any]:
    """Captures settled UI vs forced-active Option B overlay at the exact same window size
    and returns per-area changed_pct plus full settled/overlay PrintWindow images."""
    # Freeze 1s sampler & task timestamps so no async _tick_ui mutates state between captures
    app._last_spark_sample_ts = time.time() + 999.0
    for tid in list(app.last_time.keys()):
        app.last_time[tid] = time.time() + 999.0

    cw, ch = root.winfo_width(), root.winfo_height()
    areas = {
        "sidebar": _widget_bbox_rel(app.sidebar_frame, root),
        "header": _widget_bbox_rel(app.header_frame, root),
        "transfer_strip": _widget_bbox_rel(app.stat_bar, root),
        "contextual_toolbar": _widget_bbox_rel(app.contextual_bar, root),
        "table": _widget_bbox_rel(app.table_container, root),
        "statusbar": _widget_bbox_rel(app.statusbar_outer, root),
    }
    if getattr(app, "details_panel", None) is not None and app.details_panel.cur_width > 0 and app.details_panel.winfo_ismapped():
        det_box = _widget_bbox_rel(app.details_panel, root)
        areas["details"] = det_box
        if app.details_panel.overlay_mode:
            tx1, ty1, _tx2, ty2 = areas["table"]
            areas["table_left"] = (tx1, ty1, max(tx1 + 10, det_box[0] - 2), ty2)

    app._force_win32_repaint()
    root.update()
    im_settled = _capture_client_printwindow(root)

    root._window_resizing = True  # type: ignore[attr-defined]
    app.tree.set_resizing(True, resume_shimmer=False)
    app._resize_overlay.begin_or_update(cw, ch)
    root.update_idletasks()
    root.update()
    time.sleep(0.02)
    app._force_win32_repaint()
    root.update()
    im_overlay = _capture_client_printwindow(root)

    diffs: dict[str, float] = {}
    for name, (x1, y1, x2, y2) in areas.items():
        cs = im_settled.crop((x1, y1, min(cw, x2), min(ch, y2)))
        co = im_overlay.crop((x1, y1, min(cw, x2), min(ch, y2)))
        pct, _max_d, _coords = _diff_images_strict(cs, co)
        diffs[name] = pct
    return diffs, im_settled, im_overlay


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 PrintWindow pixel parity test")
def test_overlay_parity_sizes_and_dpis():
    import jpd_gui.theme as theme_mod
    from collections import deque

    orig_dpi = theme_mod.get_window_dpi
    try:
        # 1. Per-area pixel parity across sizes x DPIs (100/125/150%)
        cases = (
            (1280, 800, 96),
            (1040, 650, 96),
            (840, 500, 96),
            (1040, 650, 120),
            (840, 500, 120),
            (1040, 650, 144),
            (840, 500, 144),
        )
        for w, h, dpi_val in cases:
            theme_mod.get_window_dpi = lambda window=None, _d=dpi_val: _d
            root, app = _create_isolated_app(f"{w}x{h}+30+30", tk_scaling=dpi_val / 72.0)
            try:
                _populate_deterministic_tasks(app)
                app.speed_history = deque([2e6, 5e6, 9e6, 12e6] * 15, maxlen=60)
                app._tick_ui()
                for _ in range(6):
                    root.update()
                    time.sleep(0.015)

                diffs, im_s, im_o = _measure_overlay_vs_settled_areas(root, app)
                for area_name in ("sidebar", "header", "transfer_strip", "contextual_toolbar", "statusbar"):
                    assert diffs[area_name] <= 0.50, (
                        f"[{w}x{h} @ {dpi_val}dpi] {area_name} diff={diffs[area_name]:.3f}% > 0.50%"
                    )
                if w >= 1040:
                    assert diffs["table"] <= 0.50, (
                        f"[{w}x{h} @ {dpi_val}dpi] table diff={diffs['table']:.3f}% > 0.50%"
                    )
                else:
                    # Narrow 840x500: ensure bottom table rim band (below last full row) has zero violet orb leakage
                    cw, ch = im_s.size
                    bot_s = im_s.crop((270, ch - 50, cw - 20, ch - 42))
                    bot_o = im_o.crop((270, ch - 50, cw - 20, ch - 42))
                    bot_pct, _bm, _bc = _diff_images_strict(bot_s, bot_o)
                    assert bot_pct <= 0.20, f"[{w}x{h} @ {dpi_val}dpi] table bottom orb leak: {bot_pct:.3f}%"
                    sample_rgb = im_o.getpixel((cw // 2, ch - 46))
                    assert (sample_rgb[2] - sample_rgb[0]) < 35, f"Violet orb bled into table bottom: {sample_rgb}"
            finally:
                _close_app(root, app)

        # 2. Shifted pill rounded-corner alpha mask verification (larger -> 960x580)
        theme_mod.get_window_dpi = lambda window=None: 96
        r_ref, a_ref = _create_isolated_app("960x580+10+10")
        try:
            scr_w = int(r_ref.winfo_screenwidth() or 1920)
            scr_h = int(r_ref.winfo_screenheight() or 1080)
            _populate_deterministic_tasks(a_ref)
            for _ in range(6):
                r_ref.update()
                time.sleep(0.015)
            ref_boxes = {
                "add": _widget_bbox_rel(a_ref.btn_add, r_ref),
                "opts": _widget_bbox_rel(a_ref.btn_opts, r_ref),
                "search": _widget_bbox_rel(a_ref.search_entry_capsule, r_ref),
                "open": _widget_bbox_rel(a_ref.storage_card.btn_open, r_ref),
                "hamburger": _widget_bbox_rel(a_ref.btn_hamburger, r_ref),
            }
            im_ref = _capture_client_printwindow(r_ref)
        finally:
            _close_app(r_ref, a_ref)

        start_w = min(1280, max(1000, scr_w - 24))
        start_h = min(800, max(660, scr_h - 80))
        r_sh, a_sh = _create_isolated_app(f"{start_w}x{start_h}+10+10")
        try:
            _populate_deterministic_tasks(a_sh)
            for _ in range(6):
                r_sh.update()
                time.sleep(0.015)
            r_sh._window_resizing = True  # type: ignore[attr-defined]
            a_sh.tree.set_resizing(True, resume_shimmer=False)
            a_sh._resize_overlay.begin_or_update(r_sh.winfo_width(), r_sh.winfo_height())
            r_sh.geometry("960x580+10+10")
            r_sh.update()
            a_sh._resize_overlay.begin_or_update(960, 580)
            r_sh.update_idletasks()
            a_sh._force_win32_repaint()
            r_sh.update()
            im_shifted = _capture_client_printwindow(r_sh)

            for key, (x1, y1, x2, y2) in ref_boxes.items():
                cs = im_ref.crop((max(0, x1 - 3), max(0, y1 - 3), min(960, x2 + 3), min(580, y2 + 3)))
                co = im_shifted.crop((max(0, x1 - 3), max(0, y1 - 3), min(960, x2 + 3), min(580, y2 + 3)))
                pct, _md, _coords = _diff_images_strict(cs, co)
                # Verify extreme outer corner pixels (0,0) and (w-1,h-1) match clean settled background
                assert pct <= 2.50, f"Shifted {key} corner diff too high: {pct:.3f}%"
                for cx_p, cy_p in ((0, 0), (cs.width - 1, 0), (0, cs.height - 1), (cs.width - 1, cs.height - 1)):
                    p_ref = cs.getpixel((cx_p, cy_p))
                    p_ov = co.getpixel((cx_p, cy_p))
                    assert max(abs(a - b) for a, b in zip(p_ref, p_ov)) <= 8, (
                        f"Shifted {key} outer corner ({cx_p},{cy_p}) leaked stale background: {p_ov} != {p_ref}"
                    )
        finally:
            _close_app(r_sh, a_sh)
    finally:
        theme_mod.get_window_dpi = orig_dpi


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 PrintWindow scenario parity test")
def test_overlay_parity_scenarios():
    from collections import deque

    scenarios = (
        "selected_rows",
        "mixed_long_selected",
        "search_focused_query",
        "indonesian_lang",
        "opaque_mode",
        "reduced_motion",
        "compact_sidebar",
        "button_hover",
    )
    for sc in scenarios:
        root, app = _create_isolated_app("1040x650+40+40")
        try:
            _populate_deterministic_tasks(app)
            if sc == "mixed_long_selected":
                long_name = "extremely_long_enterprise_release_archive_build_2026_11_final_candidate_signed_bundle_x64.tar.gz"
                tl = app.queue.add_task(url=f"https://artifacts.long-cdn-example.org/builds/{long_name}", output_path=f"C:/Downloads/{long_name}")
                t_obj = app.queue.get_task(tl)
                t_obj.status = TaskStatus.DOWNLOADING
                t_obj.total_bytes = 256_000_000
                t_obj.bytes_downloaded = 96_000_000
                app.task_speeds[tl] = 17_600_000.0
                app.last_time[tl] = time.time()
            app.speed_history = deque([3e6, 6e6, 11e6, 8e6] * 15, maxlen=60)
            app._tick_ui()

            if sc in ("selected_rows", "mixed_long_selected"):
                children = app.tree.get_children("")
                app.tree.selection_set(*children[:2])
                app._sync_contextual_toolbar()
            elif sc == "search_focused_query":
                app.search_entry_capsule.entry.configure(insertontime=0, insertofftime=1000)
                app.search_entry_capsule._on_focus_in(None)
                app.search_entry_capsule.entry_var.set("release")
            elif sc == "indonesian_lang":
                app.set_language("id")
            elif sc == "opaque_mode":
                settings.data["opaque_mode"] = True
                app.refresh_theme_surfaces()
            elif sc == "reduced_motion":
                settings.data["reduced_motion"] = True
                app.refresh_theme_surfaces()
            elif sc == "compact_sidebar":
                app.toggle_sidebar_compact()
            elif sc == "button_hover":
                app.btn_add._glow_alpha = 1.0
                app.btn_add._draw(app.btn_add.bg_hover, glow_alpha=1.0)
                app.btn_opts._glow_alpha = 1.0
                app.btn_opts._draw(app.btn_opts.bg_hover, glow_alpha=1.0)

            for _ in range(8):
                root.update()
                time.sleep(0.015)

            diffs, _im_s, _im_o = _measure_overlay_vs_settled_areas(root, app)
            req_areas = ["sidebar", "header", "transfer_strip", "contextual_toolbar", "statusbar"]
            if sc in ("selected_rows", "mixed_long_selected"):
                req_areas.append("details")
            for area_name in req_areas:
                assert diffs[area_name] <= 0.50, (
                    f"[scenario={sc}] {area_name} diff={diffs[area_name]:.3f}% > 0.50% (all={diffs})"
                )
        finally:
            settings.data["opaque_mode"] = False
            settings.data["reduced_motion"] = False
            _close_app(root, app)


@pytest.mark.desktop_focus
@pytest.mark.timing
@pytest.mark.skipif(sys.platform != "win32", reason="Win32 SC_SIZE long live modal drag test")
def test_long_modal_drag_5s_live_download_and_selection_changes():
    import ctypes
    import ctypes.wintypes as wt
    import threading
    from collections import deque

    user32 = ctypes.WinDLL("user32", use_last_error=False)
    WM_SYSCOMMAND = 0x0112
    SC_SIZE_BR = 0xF008
    WM_KEYDOWN = 0x0100
    VK_RETURN = 0x0D

    root, app = _create_isolated_app("1120x700+40+40")
    observations: dict[str, Any] = {}
    worker_err = []

    try:
        _populate_deterministic_tasks(app)
        dl_task = next(t for t in app.queue.list_tasks() if t.status == TaskStatus.DOWNLOADING)
        dl_tid = dl_task.task_id
        app.speed_history = deque([1e6] * 60, maxlen=60)
        app._tick_ui()
        root.lift()
        root.focus_force()
        for _ in range(6):
            root.update()
            time.sleep(0.015)

        hwnd = _get_win32_hwnd(root)
        try:
            user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        rect0 = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect0))
        nc_dx = (rect0.right - rect0.left) - root.winfo_width()
        nc_dy = (rect0.bottom - rect0.top) - root.winfo_height()

        phase = {"step": 1, "done": False}

        def advance_live_state():
            if phase["done"]:
                return
            st = phase["step"]
            phase["step"] = st + 1
            if st == 1:
                observations["init_speed"] = app._resize_overlay.canvas.itemcget(
                    app._resize_overlay._items["sp_n"], "text"
                )
                observations["init_sel"] = app._resize_overlay.canvas.itemcget(
                    app._resize_overlay._items["ctx_sel"], "text"
                )
                observations["init_pause_img"] = str(
                    app._resize_overlay.canvas.itemcget(app._resize_overlay._items["ctx_p_img"], "image")
                )
                # Advance downloading task + push sparkline sample
                dl_task.bytes_downloaded += 12_500_000
                app.task_speeds[dl_tid] = 12_500_000.0
                app.speed_history.append(12_500_000.0)
                app._last_spark_sample_ts = time.time()
                app._tick_ui()
                observations["live_speed"] = (
                    app._resize_overlay.canvas.itemcget(app._resize_overlay._items["sp_n"], "text")
                    + " "
                    + app._resize_overlay.canvas.itemcget(app._resize_overlay._items["sp_u"], "text")
                )
                observations["live_status_left"] = app._resize_overlay.canvas.itemcget(
                    app._resize_overlay._items["sb_l"], "text"
                )
            elif st == 2:
                # Select downloading row -> Pause becomes enabled ("1 selected")
                app.tree.selection_set(dl_tid)
                app._sync_contextual_toolbar()
                observations["sel1_txt"] = app._resize_overlay.canvas.itemcget(
                    app._resize_overlay._items["ctx_sel"], "text"
                )
                observations["sel1_pause_img"] = str(
                    app._resize_overlay.canvas.itemcget(app._resize_overlay._items["ctx_p_img"], "image")
                )
                observations["sel1_row_bg_state"] = app._resize_overlay.canvas.itemcget(
                    app._resize_overlay._tbl_ov_state["row_pool"][dl_tid]["bg_rect"], "state"
                )
            elif st == 3:
                # Pause selected task mid-drag -> button flips to Resume live!
                app.pause_selected()
                app._tick_ui()
                observations["resumed_pause_img"] = str(
                    app._resize_overlay.canvas.itemcget(app._resize_overlay._items["ctx_p_img"], "image")
                )
                observations["resumed_pause_txt_snap"] = app._resize_overlay._snap["pause_txt"]
                observations["mid_ov_active"] = bool(app._resize_overlay.active)
                observations["mid_native"] = bool(app._in_native_sizemove)
            if not phase["done"] and phase["step"] <= 3:
                root.after(1050, advance_live_state)

        def long_drag_worker():
            try:
                time.sleep(0.10)
                user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_SIZE_BR, 0)
                time.sleep(0.06)
                t_start = time.monotonic()
                sizes = [(1040, 650), (960, 600), (880, 540), (940, 580), (1080, 670), (1000, 620)]
                idx = 0
                while (time.monotonic() - t_start) < 5.35:
                    cw, ch = sizes[idx % len(sizes)]
                    idx += 1
                    user32.SetWindowPos(hwnd, 0, 0, 0, cw + nc_dx, ch + nc_dy, 0x0016)
                    time.sleep(0.22)
                observations["drag_elapsed_s"] = round(time.monotonic() - t_start, 2)
                observations["exit_t0"] = time.perf_counter()
                user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0)
            except Exception as exc:
                worker_err.append(exc)
            finally:
                phase["done"] = True

        def poll_end():
            if phase["done"] and not app._in_native_sizemove and not app._resize_overlay.active:
                observations["settle_ms"] = (time.perf_counter() - observations.get("exit_t0", time.perf_counter())) * 1000.0
                root.quit()
                return
            root.after(20, poll_end)

        th = threading.Thread(target=long_drag_worker, daemon=True)
        th.start()
        root.after(900, advance_live_state)
        root.after(20, poll_end)
        root.mainloop()
        th.join(timeout=3.0)

        assert not worker_err, f"Worker error: {worker_err}"
        assert observations.get("drag_elapsed_s", 0.0) >= 5.0
        assert observations.get("mid_ov_active") is True
        assert observations.get("mid_native") is True
        assert "11.9 MB/s" in observations.get("live_speed", "") or "MB/s" in observations.get("live_speed", "")
        assert "MB/s" in observations.get("live_status_left", "")
        assert observations.get("init_sel") != observations.get("sel1_txt")
        assert observations.get("sel1_row_bg_state") == "normal"
        assert observations.get("sel1_pause_img") != observations.get("init_pause_img")
        assert observations.get("resumed_pause_img") != observations.get("sel1_pause_img")
        assert observations.get("resumed_pause_txt_snap") == "Resume"
        assert observations.get("settle_ms", 9999.0) < 250.0
        assert app._resize_overlay.active is False
        assert getattr(root, "_window_resizing", False) is False
    finally:
        _close_app(root, app)


def test_overlay_inherits_glass_table_cell_renderer():
    root, app = _create_isolated_app("1040x650+30+30")
    try:
        _populate_deterministic_tasks(app)
        root.update()

        calls: list[tuple[str, bool]] = []
        orig_paint_row = app.tree._paint_row_items

        def tracked_paint_row(canvas, rw, rsig, **kwargs):
            out_rw, out_rsig = orig_paint_row(canvas, rw, rsig, **kwargs)
            calls.append((kwargs["item_id"], canvas is app._resize_overlay.canvas))
            return out_rw, out_rsig

        app.tree._paint_row_items = tracked_paint_row  # type: ignore[method-assign]
        root._window_resizing = True  # type: ignore[attr-defined]
        app._resize_overlay.begin_or_update(1040, 650)
        root.update()
        app._resize_overlay.begin_or_update(920, 560)
        root.update()

        ov_calls = [c for c in calls if c[1] is True]
        assert len(ov_calls) >= len(app.tree._items), (
            f"Expected overlay to render rows via GlassTableView._paint_row_items, got {ov_calls}"
        )
        assert set(app._resize_overlay._tbl_ov_state["row_pool"].keys()) >= set(app.tree._items[:4])
    finally:
        if app._resize_overlay.active:
            app._resize_overlay.finish(restore_ui=False, resume_shimmer=False)
        _close_app(root, app)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 PrintWindow Details parity test")
def test_overlay_parity_details_sizes_and_dpis():
    """Verifies resize-overlay pixel parity with Details panel (single/multi/hidden)
    across 1280x800, 1040x650, and 840x500 at 100%, 125%, and 150% DPI."""
    import jpd_gui.theme as theme_mod
    from collections import deque

    orig_dpi = theme_mod.get_window_dpi
    try:
        cases = (
            (1280, 800, 96),
            (1040, 650, 96),
            (840, 500, 96),
            (1040, 650, 120),
            (840, 500, 120),
            (1040, 650, 144),
            (840, 500, 144),
        )
        modes = ("details_single", "details_multi", "details_hidden")
        for w, h, dpi_val in cases:
            theme_mod.get_window_dpi = lambda window=None, _d=dpi_val: _d
            root, app = _create_isolated_app(f"{w}x{h}+30+30", tk_scaling=dpi_val / 72.0)
            try:
                _populate_deterministic_tasks(app)
                app.speed_history = deque([2e6, 5e6, 9e6, 12e6] * 15, maxlen=60)
                app._tick_ui()
                children = app.tree.get_children("")

                for mode in modes:
                    if mode == "details_single":
                        app.tree.selection_set(children[0])
                    elif mode == "details_multi":
                        app.tree.selection_set(*children[:2])
                    else:
                        app.tree.selection_clear()
                    app._sync_contextual_toolbar(allow_animate=False)
                    for _ in range(6):
                        root.update()
                        time.sleep(0.015)

                    diffs, _im_s, _im_o = _measure_overlay_vs_settled_areas(root, app)
                    check_areas = ["sidebar", "header", "transfer_strip", "contextual_toolbar", "statusbar"]
                    if mode in ("details_single", "details_multi"):
                        check_areas.append("details")
                        if w >= 1040:
                            check_areas.append("table")
                        else:
                            check_areas.append("table_left")
                    elif w >= 1040:
                        check_areas.append("table")

                    for area_name in check_areas:
                        assert diffs[area_name] <= 0.50, (
                            f"[{w}x{h} @ {dpi_val}dpi, {mode}] {area_name} diff={diffs[area_name]:.3f}% > 0.50% (all={diffs})"
                        )

                    if app._resize_overlay.active:
                        app._resize_overlay.finish(restore_ui=True, resume_shimmer=False)
            finally:
                _close_app(root, app)
    finally:
        theme_mod.get_window_dpi = orig_dpi
