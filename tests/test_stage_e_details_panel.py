"""Stage E tests for Liquid Glass Details panel, narrow overlay, i18n, and animations."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import tkinter as tk
from collections import deque
import pytest

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from jpd_gui.app import JPDApp
from jpd_gui.details_panel import DETAILS_PANEL_WIDTH
from jpd_gui.settings import settings
from jpd_scheduler.queue import TaskStatus


def _create_app(geom: str = "1280x800+30+30", lang: str = "en", reduced_motion: bool = False):
    from jpd_core.updater import APP_VERSION

    tmp_dir = tempfile.mkdtemp(prefix="jpd_stage_e_")
    settings.config_path = os.path.join(tmp_dir, "settings.json")
    settings.data = {
        "category_paths": {"General": os.path.join(tmp_dir, "Downloads", "General")},
        "max_connections": 8,
        "language": lang,
        "reduced_motion": reduced_motion,
        "opaque_mode": False,
        "show_extension_guide_on_startup": False,
        "last_seen_version": APP_VERSION,
        "auto_update_enabled": False,
    }
    os.makedirs(settings.data["category_paths"]["General"], exist_ok=True)
    root = tk.Tk()
    root.geometry(geom)
    app = JPDApp(root)
    app.set_language(lang)
    root.deiconify()
    root.state("normal")
    root.geometry(geom)
    for _ in range(6):
        root.update()
        time.sleep(0.01)
    return root, app, tmp_dir


def _close_app(root, app):
    try:
        app.quit_app()
    except Exception:
        pass
    try:
        if root.winfo_exists():
            root.destroy()
    except Exception:
        pass


def _seed_tasks(app: JPDApp, tmp_dir: str) -> dict[str, str]:
    dl_dir = os.path.join(tmp_dir, "Downloads", "General")
    os.makedirs(dl_dir, exist_ok=True)

    t1 = app.queue.add_task(
        url="https://cdn.example.com/releases/video-editing-suite-2026-win64-installer.exe?token=alpha998877",
        output_path=os.path.join(dl_dir, "video-editing-suite-2026-win64-installer.exe"),
    )
    o1 = app.queue.get_task(t1)
    o1.status = TaskStatus.DOWNLOADING
    o1.total_bytes = 200 * 1024 * 1024
    o1.bytes_downloaded = 105 * 1024 * 1024
    app.task_speeds[t1] = 12.4 * 1024 * 1024
    app.last_time[t1] = time.time()

    t2 = app.queue.add_task(
        url="https://releases.example.org/ubuntu-24.04-desktop-amd64.iso",
        output_path=os.path.join(dl_dir, "ubuntu-24.04-desktop-amd64.iso"),
    )
    o2 = app.queue.get_task(t2)
    o2.status = TaskStatus.PAUSED
    o2.total_bytes = 100 * 1024 * 1024
    o2.bytes_downloaded = 25 * 1024 * 1024

    t3 = app.queue.add_task(
        url="https://archive.example.org/docs/annual-report-2026.pdf",
        output_path=os.path.join(dl_dir, "annual-report-2026.pdf"),
    )
    o3 = app.queue.get_task(t3)
    o3.status = TaskStatus.COMPLETED
    o3.total_bytes = 18 * 1024 * 1024
    o3.bytes_downloaded = 18 * 1024 * 1024

    app.speed_history = deque([4e6, 7e6, 12e6] * 20, maxlen=60)
    app._tick_ui()
    return {"active": t1, "paused": t2, "completed": t3, "dir": dl_dir}


def test_details_hidden_when_no_selection_and_expands_table():
    root, app, tmp_dir = _create_app("1280x800+30+30")
    try:
        _seed_tasks(app, tmp_dir)
        app.tree.selection_clear()
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()

        assert app.details_panel.target_width == 0
        assert app.details_panel.cur_width == 0
        assert app.details_panel.winfo_ismapped() == 0
        paned_w = app.paned.container.winfo_width()
        sb_w = app.sidebar_frame.winfo_width()
        assert app.table_container.winfo_width() == paned_w - sb_w - 16
    finally:
        _close_app(root, app)


def test_details_single_select_fields_copy_folder_and_live_tick(monkeypatch):
    root, app, tmp_dir = _create_app("1280x800+30+30")
    opened_paths: list[str] = []
    if sys.platform == "win32":
        monkeypatch.setattr(os, "startfile", lambda p: opened_paths.append(p))
    try:
        ids = _seed_tasks(app, tmp_dir)
        app.tree.selection_set(ids["active"])
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()

        p = app.details_panel
        it = p._paint_state["items"]
        assert p.cur_width == DETAILS_PANEL_WIDTH
        assert p.overlay_mode is False
        assert "video-editing-suite" in p.itemcget(it["hero_title"], "text")
        assert p.itemcget(it["prog_sub"], "text") == "105.0 MB of 200.0 MB"
        assert "/s" in p.itemcget(it["kv_vals"][0], "text")
        assert "cdn.example.com" in p.itemcget(it["src_txt"], "text")
        assert set(p.button_bounds.keys()) >= {"primary", "secondary", "copy"}

        # Live _tick_ui updates metrics cleanly in-place with zero item churn
        ids_before = p.find_all()
        task_act = app.queue.get_task(ids["active"])
        task_act.bytes_downloaded = 150 * 1024 * 1024
        app.task_speeds[ids["active"]] = 20.0 * 1024 * 1024
        app.last_time[ids["active"]] = time.time() + 10.0
        app._tick_ui()
        root.update()
        ids_after = p.find_all()
        assert ids_before == ids_after
        assert p.itemcget(it["prog_sub"], "text") == "150.0 MB of 200.0 MB"
        assert "20.0 MB/s" in p.itemcget(it["kv_vals"][0], "text")

        # Copy button copies URL & shows brief Copied badge
        p._dispatch_button("copy")
        root.update()
        assert root.clipboard_get() == task_act.url
        assert p.copied_feedback_active is True
        assert p.itemcget(it["copied_badge"], "state") == "normal"

        # Folder button opens save directory even when task is active/incomplete
        p._dispatch_button("secondary")
        if sys.platform == "win32":
            assert opened_paths == [ids["dir"]]
    finally:
        _close_app(root, app)


def test_details_multi_select_summary_and_dlite_rules():
    root, app, tmp_dir = _create_app("1280x800+30+30")
    try:
        ids = _seed_tasks(app, tmp_dir)
        p = app.details_panel
        it = None

        # Mixed DOWNLOADING + COMPLETED -> primary is Pause, pauses active only
        app.tree.selection_set(ids["active"], ids["completed"])
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        it = p._paint_state["items"]
        snap = p.get_snapshot()
        assert snap["mode"] == "multi"
        assert snap["primary_mode"] == "pause"
        assert p.itemcget(it["hero_title"], "text") == "2 selected"
        assert p.itemcget(it["src_box"], "state") == "hidden"
        assert p.itemcget(it["btn_copy"], "state") == "hidden"
        assert "primary" in p.button_bounds
        assert "secondary" in p.button_bounds

        p._dispatch_button("primary")
        root.update()
        assert app.queue.get_task(ids["active"]).status == TaskStatus.PAUSED
        assert app.queue.get_task(ids["completed"]).status == TaskStatus.COMPLETED
        assert p.get_snapshot()["primary_mode"] == "resume"

        # Single COMPLETED -> Pause/Resume disabled in details
        app.tree.selection_set(ids["completed"])
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert p.get_snapshot()["mode"] == "single"
        assert p.get_snapshot()["primary_mode"] == "disabled"
        assert "primary" not in p.button_bounds
    finally:
        _close_app(root, app)


def test_details_narrow_overlay_mode_close_x_and_reopen():
    root, app, tmp_dir = _create_app("840x500+30+30")
    try:
        ids = _seed_tasks(app, tmp_dir)
        paned_w = app.paned.container.winfo_width()
        sb_w = app.sidebar_frame.winfo_width()
        full_tbl_w = paned_w - sb_w - 16

        app.tree.selection_set(ids["active"])
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()

        p = app.details_panel
        it = p._paint_state["items"]
        assert p.overlay_mode is True
        assert p.cur_width == DETAILS_PANEL_WIDTH
        assert "close" in p.button_bounds
        # Table is NOT squeezed horizontally when overlay opens on narrow window
        assert app.table_container.winfo_width() == full_tbl_w
        # Ensure SOURCE sunken box stays cleanly above footer buttons
        src_coords = p.coords(it["src_box"])
        assert max(src_coords[1::2]) < p.button_bounds["primary"][1]

        # Clicking X dismisses overlay without error
        p._dispatch_button("close")
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert p.cur_width == 0
        assert p.winfo_ismapped() == 0

        # Selecting a row again (even the same row click) re-opens overlay
        app.tree.event_generate("<<TreeviewSelect>>")
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert p.cur_width == DETAILS_PANEL_WIDTH

        # Escape clears selection and closes Details
        app._on_shortcut_escape()
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert p.cur_width == 0
    finally:
        _close_app(root, app)


@pytest.mark.timing
def test_details_animations_slide_delay_crossfade_stress_and_reduced_motion(monkeypatch):
    # Enable real timed animations inside this test
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    root, app, tmp_dir = _create_app("1280x800+30+30", reduced_motion=False)
    try:
        ids = _seed_tasks(app, tmp_dir)
        p = app.details_panel
        samples: list[tuple[float, int, float, float]] = []

        t_start = time.perf_counter()
        app.tree.selection_set(ids["active"])
        deadline = time.perf_counter() + 1.2
        while time.perf_counter() < deadline:
            root.update()
            slide_t0 = getattr(app, "_details_slide_t0", t_start)
            samples.append((
                (time.perf_counter() - slide_t0) * 1000.0,
                p.cur_width,
                p.panel_alpha,
                p.content_alpha,
            ))
            if app._details_slide_after_id is None and p.cur_width == DETAILS_PANEL_WIDTH:
                break
            time.sleep(0.012)

        assert p.cur_width == DETAILS_PANEL_WIDTH
        assert p.panel_alpha == pytest.approx(1.0)
        assert p.content_alpha == pytest.approx(1.0)
        early = [s for s in samples if s[0] < 75.0]
        assert early and all(s[3] == 0.0 for s in early), f"Expected 80ms delayed content fade-in, got {early}"
        assert any(0 < s[1] < DETAILS_PANEL_WIDTH for s in samples), "Expected intermediate slide widths"

        # Crossfade row -> row keeps panel open with zero orphan canvas items
        count_before = len(p.find_all())
        app.tree.selection_set(ids["paused"])
        t_xf = time.perf_counter()
        saw_mid_fade = False
        while time.perf_counter() - t_xf < 0.8:
            root.update()
            if p.content_alpha < 0.95:
                saw_mid_fade = True
            if app._details_xfade_after_id is None and p.content_alpha >= 0.999:
                break
            time.sleep(0.01)
        assert saw_mid_fade is True
        assert len(p.find_all()) == count_before
        assert "ubuntu-24.04" in p.itemcget(p._paint_state["items"]["hero_title"], "text")

        # Rapid open-close-open-close-open stress test leaves consistent final state
        for seq in ((), (ids["active"],), (), (ids["paused"], ids["completed"]), (), (ids["active"],)):
            if seq:
                app.tree.selection_set(*seq)
            else:
                app.tree.selection_clear()
            root.update()
            time.sleep(0.02)
        end_wait = time.perf_counter() + 1.2
        while time.perf_counter() < end_wait:
            root.update()
            if app._details_slide_after_id is None and app._details_xfade_after_id is None and p.cur_width == DETAILS_PANEL_WIDTH:
                break
            time.sleep(0.012)
        assert p.cur_width == DETAILS_PANEL_WIDTH
        assert p.panel_alpha == pytest.approx(1.0)
        assert p.content_alpha == pytest.approx(1.0)
        assert p.get_snapshot()["task_id"] == ids["active"]

        # Reduced motion = instant transitions (zero pending slide timer)
        settings.data["reduced_motion"] = True
        app.tree.selection_clear()
        root.update()
        assert app._details_slide_after_id is None
        assert p.cur_width == 0
        assert p.panel_alpha == 0.0
    finally:
        settings.data["reduced_motion"] = False
        _close_app(root, app)


@pytest.mark.unit_stub
def test_details_i18n_en_and_id_at_narrow_and_medium_widths():
    """E2E pair: test_e2e_details_panel_and_resize_overlay_active_during_language_switch."""
    root, app, tmp_dir = _create_app("840x500+30+30", lang="id")
    try:
        ids = _seed_tasks(app, tmp_dir)
        app.tree.selection_set(ids["active"])
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()

        p = app.details_panel
        it = p._paint_state["items"]
        assert p.itemcget(it["hdr_lbl"], "text") == "DETAIL"
        assert p.itemcget(it["kv_lbls"][0], "text") == "Kecepatan"
        assert p.itemcget(it["kv_lbls"][1], "text") == "Sisa waktu"
        assert p.itemcget(it["kv_lbls"][2], "text") == "Ukuran"
        assert p.itemcget(it["kv_lbls"][3], "text") == "Simpan ke"
        assert p.itemcget(it["src_hdr"], "text") == "SUMBER"
        assert app.btn_clean.winfo_x() + app.btn_clean.winfo_width() <= app.contextual_bar.winfo_width() + 1

        # Multi-select Indonesian label
        app.tree.selection_set(ids["active"], ids["completed"])
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert p.itemcget(it["hero_title"], "text") == "2 dipilih"

        # Docked tight width (1040x650) Indonesian contextual bar still fits cleanly
        root.geometry("1040x650+30+30")
        deadline = time.perf_counter() + 1.5
        while time.perf_counter() < deadline:
            root.update()
            if root.winfo_width() == 1040 and not app._resize_overlay.active and not getattr(root, "_window_resizing", False):
                break
            time.sleep(0.015)
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert p.overlay_mode is False
        assert app.btn_clean.winfo_x() + app.btn_clean.winfo_width() <= app.contextual_bar.winfo_width() + 1

        # Switch ID -> EN updates panel labels live
        app.set_language("en")
        root.update()
        assert p.itemcget(it["hdr_lbl"], "text") == "DETAILS"
        assert p.itemcget(it["hero_title"], "text") == "2 selected"
    finally:
        _close_app(root, app)


def test_details_animation_time_based_duration_under_slow_frames(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    root, app, tmp_dir = _create_app("840x500+30+30", reduced_motion=False)
    try:
        ids = _seed_tasks(app, tmp_dir)
        orig_slide = app._details_overlay.render_slide
        calls = [0]

        def slow_early_slide(cur_w: int, pa: float, ca: float):
            calls[0] += 1
            if calls[0] <= 2:
                time.sleep(0.055)
            return orig_slide(cur_w, pa, ca)

        monkeypatch.setattr(app._details_overlay, "render_slide", slow_early_slide)
        t0 = time.perf_counter()
        app.tree.selection_set(ids["active"])
        deadline = t0 + 1.0
        while time.perf_counter() < deadline:
            root.update()
            if (
                app._details_slide_after_id is None
                and not app._details_overlay.active
                and app.details_panel.cur_width == DETAILS_PANEL_WIDTH
            ):
                break
            time.sleep(0.008)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert calls[0] >= 3
        assert elapsed_ms <= 340.0, f"Time-based animation failed to catch up under slow frames ({elapsed_ms:.1f}ms)"
        assert app.details_panel.cur_width == DETAILS_PANEL_WIDTH
        assert app.details_panel.panel_alpha == pytest.approx(1.0)
        assert app.details_panel.content_alpha == pytest.approx(1.0)
        assert not app._details_overlay.active
    finally:
        _close_app(root, app)


def test_details_bitmap_animation_zero_table_jump_before_vs_settled(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    root, app, tmp_dir = _create_app("1280x800+30+30", reduced_motion=False)
    try:
        ids = _seed_tasks(app, tmp_dir)
        root.update()
        w_closed = app.table_container.winfo_width()
        sampled_open: list[int] = []
        sampled_close: list[int] = []
        phase = ["open"]
        orig_slide = app._details_overlay.render_slide

        def spy_slide(cur_w: int, pa: float, ca: float):
            if phase[0] == "open":
                sampled_open.append(app.table_container.winfo_width())
            else:
                sampled_close.append(app.table_container.winfo_width())
            return orig_slide(cur_w, pa, ca)

        monkeypatch.setattr(app._details_overlay, "render_slide", spy_slide)

        # Open slide: table keeps closed width on every slide frame, then commits once
        app.tree.selection_set(ids["active"])
        deadline = time.perf_counter() + 1.2
        while time.perf_counter() < deadline:
            root.update()
            if (
                app._details_slide_after_id is None
                and not app._details_overlay.active
                and app.details_panel.cur_width == DETAILS_PANEL_WIDTH
            ):
                break
            time.sleep(0.008)
        assert sampled_open and all(w == w_closed for w in sampled_open), f"Table reflowed during open slide: {sampled_open}"
        w_settled_open = app.table_container.winfo_width()
        assert w_settled_open <= w_closed - DETAILS_PANEL_WIDTH
        assert app.details_panel.winfo_width() == DETAILS_PANEL_WIDTH

        # Close slide: table keeps open width on every slide frame, then expands back once
        phase[0] = "close"
        app.tree.selection_clear()
        deadline = time.perf_counter() + 1.2
        while time.perf_counter() < deadline:
            root.update()
            if (
                app._details_slide_after_id is None
                and not app._details_overlay.active
                and app.details_panel.cur_width == 0
            ):
                break
            time.sleep(0.008)
        assert sampled_close and all(w == w_settled_open for w in sampled_close), f"Table reflowed during close slide: {sampled_close}"
        assert app.table_container.winfo_width() == w_closed
    finally:
        _close_app(root, app)


def test_details_mid_slide_interruptions_selection_resize_and_withdraw(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    root, app, tmp_dir = _create_app("1280x800+30+30", reduced_motion=False)
    try:
        ids = _seed_tasks(app, tmp_dir)
        p = app.details_panel

        # (a) Switch selection mid-slide open -> settles on new task without active overlay
        app.tree.selection_set(ids["active"])
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < 0.065:
            root.update()
            time.sleep(0.01)
        app.tree.selection_set(ids["paused"])
        deadline = time.perf_counter() + 1.2
        while time.perf_counter() < deadline:
            root.update()
            if app._details_slide_after_id is None and app._details_xfade_after_id is None and not app._details_overlay.active:
                break
            time.sleep(0.01)
        assert not app._details_overlay.active
        assert p.cur_width == DETAILS_PANEL_WIDTH
        assert p.get_snapshot()["task_id"] == ids["paused"]
        panel_items_baseline = len(p.find_all())

        # (b) Resize window mid-slide close -> settles cleanly in narrow viewport
        app.tree.selection_clear()
        t1 = time.perf_counter()
        while time.perf_counter() - t1 < 0.045:
            root.update()
            time.sleep(0.01)
        root.geometry("840x500+30+30")
        deadline = time.perf_counter() + 1.8
        while time.perf_counter() < deadline:
            root.update()
            if (
                root.winfo_width() == 840
                and not app._resize_overlay.active
                and not getattr(root, "_window_resizing", False)
                and app._details_slide_after_id is None
                and not app._details_overlay.active
            ):
                break
            time.sleep(0.012)
        assert not app._details_overlay.active
        assert p.cur_width == 0

        # (c) Withdraw / minimize mid-slide open -> cancels overlay cleanly; deiconify restores settled panel
        app.tree.selection_set(ids["completed"])
        t2 = time.perf_counter()
        while time.perf_counter() - t2 < 0.055:
            root.update()
            time.sleep(0.01)
        root.withdraw()
        for _ in range(5):
            root.update()
            time.sleep(0.01)
        assert not app._details_overlay.active
        root.deiconify()
        root.state("normal")
        deadline = time.perf_counter() + 1.2
        while time.perf_counter() < deadline:
            root.update()
            if app._details_slide_after_id is None and not app._details_overlay.active and p.cur_width == DETAILS_PANEL_WIDTH:
                break
            time.sleep(0.01)
        assert p.cur_width == DETAILS_PANEL_WIDTH
        assert p.overlay_mode is True
        assert not app._details_overlay.active
        assert len(p.find_all()) == panel_items_baseline
    finally:
        _close_app(root, app)


def test_details_wrap_memoization_and_paint_surface_fast_shift():
    import tkinter.font as tkfont
    from jpd_gui.details_panel import build_details_snapshot, paint_details_surface, wrap_lines_to_width
    from jpd_gui.theme import FONT_CODE

    root, app, tmp_dir = _create_app("1280x800+30+30")
    try:
        ids = _seed_tasks(app, tmp_dir)
        # 1. wrap_lines_to_width cache + mutation isolation
        f_code = tkfont.Font(root=root, font=FONT_CODE)
        long_url = "https://cdn.example.org/releases/2026/nightly/archive-build-with-long-query?token=xyz1234567890"
        first = wrap_lines_to_width(long_url, 220, f_code, max_lines=4)
        first_copy = list(first)
        first[0] = "MUTATED_LINE"

        orig_measure = f_code.measure
        measure_calls = [0]

        def spy_measure(s):
            measure_calls[0] += 1
            return orig_measure(s)

        f_code.measure = spy_measure  # type: ignore[method-assign]
        second = wrap_lines_to_width(long_url, 220, f_code, max_lines=4)
        assert second == first_copy
        assert measure_calls[0] == 0

        # 2. paint_details_surface fast path across horizontal ox + vertical ph shifts
        c_fast = tk.Canvas(root, width=1280, height=800, highlightthickness=0)
        c_cold = tk.Canvas(root, width=1280, height=800, highlightthickness=0)
        st_fast: dict = {}
        snap_single = build_details_snapshot(app, [app.queue.get_task(ids["active"])], lang="en")
        snap_multi = build_details_snapshot(
            app,
            [app.queue.get_task(ids["active"]), app.queue.get_task(ids["paused"])],
            lang="en",
        )

        # Warm first paint, then shift ox & ph within band, cross ultra_v (<315), then return
        paint_details_surface(c_fast, st_fast, snap_single, ox=950, oy=16, pw=296, ph=580, dpi=96, overlay_mode=False)
        t0 = time.perf_counter()
        for idx in range(40):
            ox_v = 950 - (idx % 12) * 18
            ph_v = 430 + (idx % 10) * 18
            b_fast = paint_details_surface(c_fast, st_fast, snap_single, ox=ox_v, oy=16, pw=296, ph=ph_v, dpi=96, overlay_mode=False)
        per_call_ms = ((time.perf_counter() - t0) * 1000.0) / 40.0
        assert per_call_ms < 1.0, f"Expected fast-shift paint_details_surface < 1.0 ms/call, got {per_call_ms:.3f} ms"

        # Cross compact_v/ultra_v threshold and shift back, verify exact equality with cold full paint
        paint_details_surface(c_fast, st_fast, snap_single, ox=520, oy=20, pw=296, ph=295, dpi=96, overlay_mode=True)
        b_shifted = paint_details_surface(c_fast, st_fast, snap_single, ox=844, oy=16, pw=296, ph=512, dpi=96, overlay_mode=True)
        st_cold: dict = {}
        b_cold = paint_details_surface(c_cold, st_cold, snap_single, ox=844, oy=16, pw=296, ph=512, dpi=96, overlay_mode=True)
        assert b_shifted == b_cold
        for key in ("hdr_lbl", "hero_title", "src_box", "src_txt", "btn_primary", "btn_secondary", "btn_copy", "btn_close"):
            assert c_fast.coords(st_fast["items"][key]) == c_cold.coords(st_cold["items"][key])
        assert c_fast.itemcget(st_fast["items"]["src_txt"], "text") == c_cold.itemcget(st_cold["items"]["src_txt"], "text")

        # Multi mode shift parity
        paint_details_surface(c_fast, st_fast, snap_multi, ox=950, oy=16, pw=296, ph=580, dpi=96, overlay_mode=False)
        bm_shifted = paint_details_surface(c_fast, st_fast, snap_multi, ox=780, oy=16, pw=296, ph=440, dpi=96, overlay_mode=False)
        st_mcold: dict = {}
        bm_cold = paint_details_surface(c_cold, st_mcold, snap_multi, ox=780, oy=16, pw=296, ph=440, dpi=96, overlay_mode=False)
        assert bm_shifted == bm_cold
        for key in ("hdr_lbl", "hero_title", "multi_hint", "btn_primary", "btn_secondary"):
            assert c_fast.coords(st_fast["items"][key]) == c_cold.coords(st_mcold["items"][key])
    finally:
        _close_app(root, app)


def test_details_reopen_same_size_renders_fg_and_uses_dock_sync(monkeypatch):
    """Regression test: reopening Details at the same window height must not leave blank card_bg without det_fg,
    and Docked open/close must animate in synchronized dock_sync mode like the left sidebar."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    root, app, tmp_dir = _create_app("1040x620+30+30", reduced_motion=False)
    try:
        tid_q = app.queue.add_task(
            url="https://example.com/host_test.mp4",
            output_path=os.path.join(tmp_dir, "Downloads", "General", "host_test.mp4"),
        )
        app.queue.get_task(tid_q).status = TaskStatus.QUEUED
        app._tick_ui()
        root.update()
        p = app.details_panel

        def _wait_settled(expected_w: int):
            deadline = time.perf_counter() + 1.2
            while time.perf_counter() < deadline:
                root.update()
                if (
                    app._details_slide_after_id is None
                    and app._details_xfade_after_id is None
                    and not app._details_overlay.active
                    and p.cur_width == expected_w
                ):
                    break
                time.sleep(0.01)

        def _assert_right_cards_synced_immediately():
            # Zero 30ms/35ms settle lag when dock_sync hides overlay canvas
            st_w = app.stat_bar.winfo_width()
            tbl_w = app.table_container.winfo_width()
            assert app.stat_bar._redraw_debounce_id is None
            assert app.table_container._redraw_debounce_id is None
            assert app.stat_bar._fg_sig is not None and app.stat_bar._fg_sig[0] == st_w
            st_box = app.stat_bar.bbox("card_bg")
            tbl_box = app.table_container.bbox("card_bg")
            assert st_box is not None and (st_w - 2) <= (st_box[2] - st_box[0]) <= (st_w + 1), f"stat_bar mismatch: w={st_w}, bbox={st_box}"
            assert tbl_box is not None and (tbl_w - 2) <= (tbl_box[2] - tbl_box[0]) <= (tbl_w + 1), f"table_container mismatch: w={tbl_w}, bbox={tbl_box}"

        # 1st Open (Docked dock_sync)
        app.tree.selection_set(tid_q)
        _wait_settled(DETAILS_PANEL_WIDTH)
        _assert_right_cards_synced_immediately()
        assert app._last_details_anim_stats.get("dock_sync") is True
        it = p._paint_state["items"]
        assert p.itemcget(it["hdr_lbl"], "state") == "normal"
        assert p.itemcget(it["hero_title"], "text") == "host_test.mp4"
        assert [p.itemcget(cid, "state") for cid in p.find_withtag("card_bg")] == ["normal"]

        # Animated Close -> hides both det_fg and card_bg cleanly AND resizes stat_bar/table_container cards immediately
        app.tree.selection_clear()
        _wait_settled(0)
        _assert_right_cards_synced_immediately()
        assert p.cur_width == 0
        assert p.itemcget(it["hdr_lbl"], "state") == "hidden"
        assert [p.itemcget(cid, "state") for cid in p.find_withtag("card_bg")] == ["hidden"]

        # 2nd Open at exact same window dimensions (where _last_canvas_size matches previous size)
        app.tree.selection_set(tid_q)
        _wait_settled(DETAILS_PANEL_WIDTH)
        _assert_right_cards_synced_immediately()
        assert p.cur_width == DETAILS_PANEL_WIDTH
        assert p.panel_alpha == pytest.approx(1.0)
        assert p.content_alpha == pytest.approx(1.0)
        assert p.itemcget(it["hdr_lbl"], "state") == "normal"
        assert p.itemcget(it["hero_title"], "text") == "host_test.mp4"
        assert "https://example.com/host_test.mp4" in p.itemcget(it["src_txt"], "text")
        assert [p.itemcget(cid, "state") for cid in p.find_withtag("card_bg")] == ["normal"]
        assert "primary" in p.button_bounds and "secondary" in p.button_bounds and "copy" in p.button_bounds
    finally:
        _close_app(root, app)


def test_click_selected_row_toggles_details_panel_closed(monkeypatch):
    """Clicking the already-selected single row deselects it and hides the Details panel; switching rows or double-clicking still works."""
    root, app, tmp_dir = _create_app("1280x800+30+30", reduced_motion=True)
    try:
        ids = _seed_tasks(app, tmp_dir)
        p = app.details_panel
        vp = app.tree.viewport
        children = app.tree.get_children("")
        t1 = ids["active"]
        t2 = ids["completed"]
        y1 = children.index(t1) * app.tree.row_height + app.tree.row_height // 2
        y2 = children.index(t2) * app.tree.row_height + app.tree.row_height // 2

        # 1. Click row 1 -> selects row 1 and opens Details panel
        vp.event_generate("<Button-1>", x=120, y=y1, time=1000)
        root.update()
        assert app.tree.selection() == (t1,)
        assert p.cur_width == DETAILS_PANEL_WIDTH

        # 2. Click row 1 again (>500ms later, distinct single click) -> deselects and hides Details panel
        vp.event_generate("<Button-1>", x=120, y=y1, time=2000)
        root.update()
        assert app.tree.selection() == ()
        assert p.cur_width == 0

        # 3. Click row 1 -> open -> click row 2 -> switches selection to row 2 (Details stays open) -> click row 2 again -> hides
        vp.event_generate("<Button-1>", x=120, y=y1, time=3000)
        root.update()
        assert app.tree.selection() == (t1,)
        assert p.cur_width == DETAILS_PANEL_WIDTH

        vp.event_generate("<Button-1>", x=120, y=y2, time=4000)
        root.update()
        assert app.tree.selection() == (t2,)
        assert p.cur_width == DETAILS_PANEL_WIDTH

        vp.event_generate("<Button-1>", x=120, y=y2, time=5000)
        root.update()
        assert app.tree.selection() == ()
        assert p.cur_width == 0

        # 4. Multi-select {t1, t2} -> plain click on t1 narrows to (t1,) (keeps Details open) -> second click closes
        app.tree.selection_set(t1, t2)
        root.update()
        vp.event_generate("<Button-1>", x=120, y=y1, time=6000)
        root.update()
        assert app.tree.selection() == (t1,)
        assert p.cur_width == DETAILS_PANEL_WIDTH

        vp.event_generate("<Button-1>", x=120, y=y1, time=7000)
        root.update()
        assert app.tree.selection() == ()
        assert p.cur_width == 0

        # 5. Double-click (two rapid <Button-1> clicks) on completed row still opens the file cleanly
        comp_path = app.queue.get_task(t2).output_path
        os.makedirs(os.path.dirname(comp_path), exist_ok=True)
        with open(comp_path, "wb") as _f:
            _f.write(b"ok")
        opened: list[str] = []
        monkeypatch.setattr(os, "startfile", lambda fp: opened.append(str(fp)))
        vp.event_generate("<Button-1>", x=120, y=y2, time=8000)
        vp.event_generate("<Button-1>", x=120, y=y2, time=8050)
        root.update()
        assert len(opened) == 1
        assert os.path.normcase(opened[0]) == os.path.normcase(comp_path)
    finally:
        _close_app(root, app)
