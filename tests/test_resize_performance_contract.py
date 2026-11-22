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
