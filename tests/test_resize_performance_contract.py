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

from idm_gui.app import IDMGUIApp
from idm_gui.glass_table import GlassTableView
from idm_gui.settings import settings
from idm_gui.theme import AmbientMeshEngine, GLASS_FILL_RGBA, TABLE_SURFACE_RGBA
from idm_scheduler.queue import TaskStatus


def _create_isolated_app(geom: str = "1280x800+30+30"):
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
    root.geometry(geom)
    app = IDMGUIApp(root)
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
            app_ref.tree._col_config["url"]["width"],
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
            app_drag.tree._col_config["url"]["width"],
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
                    "120 MB",
                    "Downloading" if i == 0 else "Completed",
                    "55.0%" if i == 0 else "100.0%",
                    "12.4 MB/s" if i == 0 else "--",
                    f"https://cdn.example.org/assets/presentation_video_{i}.mp4",
                ),
                tags=("downloading",) if i == 0 else ("completed",),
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


def _populate_deterministic_tasks(app: IDMGUIApp):
    from collections import deque

    specs = [
        ("release_bundle_alpha.zip", TaskStatus.COMPLETED, 24_000_000, 1.0),
        ("stream_capture_clip.mp4", TaskStatus.DOWNLOADING, 48_000_000, 0.62),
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

    root_drag, app_drag = _create_isolated_app("1280x800+50+50")
    during_imgs = []
    settled_snapshots = []
    worker_err = []

    try:
        _populate_deterministic_tasks(app_drag)
        for _ in range(6):
            root_drag.update()
            time.sleep(0.015)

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
                for cw, ch in ((1100, 700), (880, 560), (740, 480), (640, 430)):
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
        expected_items = 1 + 14 * len(app_drag.tree._row_widgets)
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
                for cw, ch in ((980, 620), (680, 450), (1180, 740), (840, 500)):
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
        assert len(app_drag.tree.viewport.find_all()) == 1 + 14 * len(app_drag.tree._row_widgets)
        settled_snapshots.append((
            "zigzag_end",
            (root_drag.winfo_width(), root_drag.winfo_height()),
            _capture_client_printwindow(root_drag),
        ))
    finally:
        _close_app(root_drag, app_drag)

    # Pixel-diff each settled PrintWindow screenshot against a fresh render at exact same (w, h)
    for label, (fw, fh), dragged_im in settled_snapshots:
        root_f, app_f = _create_isolated_app(f"{fw}x{fh}+50+50")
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

        mid_state = {}
        err = []

        def hold_and_release():
            try:
                time.sleep(0.10)
                user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_SIZE_BR, 0)
                time.sleep(0.05)
                user32.SetWindowPos(hwnd, 0, 0, 0, 860 + nc_dx, 540 + nc_dy, 0x0016)
                time.sleep(0.22)  # Exceeds old 125ms settle timer while still inside modal drag!
                mid_state["ov_active"] = bool(app._resize_overlay.active)
                mid_state["in_native"] = bool(app._in_native_sizemove)
                mid_state["exit_t0"] = time.perf_counter()
                user32.PostMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0)
            except Exception as exc:
                err.append(exc)

        def poll_done():
            if "exit_t0" in mid_state and not app._in_native_sizemove and not app._resize_overlay.active:
                mid_state["settle_ms"] = (time.perf_counter() - mid_state["exit_t0"]) * 1000.0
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
