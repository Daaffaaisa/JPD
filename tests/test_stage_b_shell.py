import os
import tkinter as tk
from unittest.mock import MagicMock
import pytest

from jpd_gui.app import JPDApp, SIDEBAR_WIDTH_EXPANDED, TransferStripPanel
from jpd_gui.i18n import tr
from jpd_gui.theme import THEME
from jpd_scheduler.queue import TaskStatus


@pytest.fixture
def gui_app():
    root = tk.Tk()
    root.geometry("1280x800+10+10")
    app = JPDApp(root)
    root.update()
    yield root, app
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


@pytest.mark.unit_stub
def test_stage_b_header_gear_settings_and_no_legacy_toolbar(gui_app):
    """E2E pair: test_e2e_single_instance_options_dialog_and_close_paths."""
    root, app = gui_app
    app.set_language("en")
    root.update()

    # Legacy 8-button bar & Stop toolbar button removed; Stop All remains in Downloads menu
    assert not hasattr(app, "toolbar_frame")
    assert not hasattr(app, "btn_stop")
    assert not hasattr(app, "btn_overflow")

    # Downloads menu still provides Stop All
    dl_menu_idx = 2  # Tasks=0, File=1, Downloads=2
    dl_menu_name = app.menubar.entrycget(dl_menu_idx, "menu")
    dl_menu = app.root.nametowidget(dl_menu_name)
    labels = [
        dl_menu.entrycget(i, "label")
        for i in range((dl_menu.index("end") or 0) + 1)
        if dl_menu.type(i) == "command"
    ]
    assert any("Stop" in lbl or "Hentikan" in lbl for lbl in labels)

    # Header controls match Stage B dimensions
    assert app.lbl_page_title.cget("text") == "All downloads"
    assert app.search_entry_capsule.entry_width == 260
    assert int(app.btn_opts.cget("width")) == 38
    assert int(app.btn_opts.cget("height")) == 38
    assert app.btn_opts.cget("icon") == "settings"
    assert app.btn_opts.tooltip_obj.text != ""
    assert app.btn_add.cget("text") == "Add URL"


@pytest.mark.unit_stub
def test_stage_b_transfer_strip_sparkline_primary_speed_color_and_small_window(gui_app):
    """E2E pair: test_e2e_language_switch_id_to_en_and_en_to_id_via_real_settings_save."""
    root, app = gui_app
    app.set_language("en")
    t1 = app.queue.add_task("https://example.com/a.mp4", "a.mp4")
    t2 = app.queue.add_task("https://example.com/b.zip", "b.zip")
    app.queue.get_task(t1).status = TaskStatus.DOWNLOADING
    app.queue.get_task(t2).status = TaskStatus.QUEUED
    app.task_speeds[t1] = 17.6 * 1024 * 1024
    app._last_spark_sample_ts = 0.0
    app._tick_ui()
    root.update()

    assert isinstance(app.stat_bar, TransferStripPanel)
    assert len(app.speed_history) == 60
    assert max(app.speed_history) > 0

    # Active speed number uses primary #eef2f8 (NOT completed green)
    strip_text_items = app.stat_bar.find_withtag("strip_fg")
    assert len(strip_text_items) > 0
    num_ids = [i for i in strip_text_items if app.stat_bar.type(i) == "text" and app.stat_bar.itemcget(i, "text") == "17.6"]
    assert num_ids
    assert app.stat_bar.itemcget(num_ids[0], "fill").lower() == THEME["text_primary"].lower()

    # Large 1280x800 shows 92px strip + sparkline + untruncated RUNNING/QUEUED/FILES labels
    assert int(app.stat_bar.cget("height")) == 92
    assert app.stat_bar._spark_visible is True
    texts_1280 = [app.stat_bar.itemcget(i, "text") for i in strip_text_items if app.stat_bar.type(i) == "text"]
    assert "RUNNING" in texts_1280
    assert "QUEUED" in texts_1280
    assert "FILES" in texts_1280

    # Shrink to 840x500 (< 560px height -> item 9c condenses strip to 52px single row): sparkline hides, ZERO truncation in EN and ID
    root.geometry("840x500+10+10")
    root.update()
    app._flush_paned_geometry()
    app.stat_bar._redraw(force=True)
    root.update()

    assert int(app.stat_bar.cget("height")) == 52
    assert app.stat_bar._spark_visible is False
    small_texts_en = [
        app.stat_bar.itemcget(i, "text")
        for i in app.stat_bar.find_withtag("strip_fg")
        if app.stat_bar.type(i) == "text"
    ]
    assert "RUNNING" in small_texts_en
    assert "QUEUED" in small_texts_en
    assert "FILES" in small_texts_en
    assert not any("…" in s or "..." in s for s in small_texts_en)

    # Switch to Indonesian at 840x500: zero truncation on strip or search
    app.set_language("id")
    root.update()
    app.stat_bar._redraw(force=True)
    root.update()
    small_texts_id = [
        app.stat_bar.itemcget(i, "text")
        for i in app.stat_bar.find_withtag("strip_fg")
        if app.stat_bar.type(i) == "text"
    ]
    assert "BERJALAN" in small_texts_id
    assert "ANTREAN" in small_texts_id
    assert "BERKAS" in small_texts_id
    assert not any("…" in s or "..." in s for s in small_texts_id)
    assert 135 <= app.search_entry_capsule.entry_width <= 260
    assert app.btn_add.winfo_x() + app.btn_add.winfo_width() <= app.header_frame.winfo_width()


@pytest.mark.unit_stub
def test_stage_b_sidebar_library_categories_and_small_window_accessibility(gui_app, monkeypatch):
    """E2E pair: test_e2e_setting_category_folders."""
    root, app = gui_app
    app.set_language("en")
    assert SIDEBAR_WIDTH_EXPANDED == 232

    # Mixed task statuses: in_progress = downloading + paused + queued; failed = failed
    t_dl = app.queue.add_task("https://example.com/v.mp4", "v.mp4")
    t_ps = app.queue.add_task("https://example.com/doc.pdf", "doc.pdf")
    t_qd = app.queue.add_task("https://example.com/a.zip", "a.zip")
    t_ok = app.queue.add_task("https://example.com/app.exe", "app.exe")
    t_fl = app.queue.add_task("https://example.com/bad.tar.gz", "bad.tar.gz")
    app.queue.get_task(t_dl).status = TaskStatus.DOWNLOADING
    app.queue.get_task(t_ps).status = TaskStatus.PAUSED
    app.queue.get_task(t_qd).status = TaskStatus.QUEUED
    app.queue.get_task(t_ok).status = TaskStatus.COMPLETED
    app.queue.get_task(t_fl).status = TaskStatus.FAILED
    app._tick_ui()

    assert app.sidebar_items["all"].count == 5
    assert app.sidebar_items["in_progress"].count == 3
    assert app.sidebar_items["finished"].count == 1
    assert app.sidebar_items["failed"].count == 1
    assert app.sidebar_items["documents"].count == 1
    assert app.sidebar_items["compressed"].count == 2

    # Filtering by In progress & Failed updates table and page title
    app._on_sidebar_item_click("in_progress")
    assert app.lbl_page_title.cget("text") == "In progress"
    assert set(app.tree.get_children("")) == {t_dl, t_ps, t_qd}

    app._on_sidebar_item_click("failed")
    assert app.lbl_page_title.cget("text") == "Failed"
    assert set(app.tree.get_children("")) == {t_fl}

    app._on_sidebar_item_click("all")

    # Open folder falls back to General downloads directory when nothing selected
    opened_dirs = []
    monkeypatch.setattr(os, "startfile", lambda p: opened_dirs.append(p))
    app.tree.selection_clear()
    app.open_selected_folder()
    assert len(opened_dirs) == 1

    # Shrink to 840x500: ALL categories (Documents & Compressed) and Open folder remain inside sidebar bounds
    root.geometry("840x500+10+10")
    root.update()
    app._flush_paned_geometry()
    root.update()

    sb_top = app.sidebar_frame.winfo_rooty()
    sb_bot = sb_top + app.sidebar_frame.winfo_height()
    for key in ("all", "in_progress", "finished", "failed", "video", "music", "pictures", "programs", "documents", "compressed"):
        w = app.sidebar_items[key]
        wy = w.winfo_rooty()
        wh = w.winfo_height()
        assert wy >= sb_top
        assert wy + wh <= app.sidebar_bottom.winfo_rooty() + 2, f"Sidebar item {key} clipped by footer at 840x500"
    assert app.storage_card.btn_open.winfo_rooty() + app.storage_card.btn_open.winfo_height() <= sb_bot


@pytest.mark.unit_stub
def test_stage_b_contextual_toolbar_states_and_statusbar(gui_app):
    """E2E pair: test_e2e_language_switch_id_to_en_and_en_to_id_via_real_settings_save."""
    root, app = gui_app
    app.set_language("en")

    t_dl = app.queue.add_task("https://example.com/v.mp4", "v.mp4")
    t_ps = app.queue.add_task("https://example.com/i.iso", "i.iso")
    t_ok = app.queue.add_task("https://example.com/c.zip", "c.zip")
    app.queue.get_task(t_dl).status = TaskStatus.DOWNLOADING
    app.queue.get_task(t_ps).status = TaskStatus.PAUSED
    app.queue.get_task(t_ok).status = TaskStatus.COMPLETED
    app._tick_ui()
    root.update()

    # No selection: Pause & Remove disabled; Clear finished enabled because finished > 0
    assert app.lbl_selection_count.cget("text") == "No selection"
    assert app.btn_toggle_pause_resume.cget("state") == "disabled"
    assert app.btn_delete.cget("state") == "disabled"
    assert app.btn_clean.cget("state") == "normal"

    # Select active downloading item -> dynamic button shows Pause, clicking pauses it & flips to Resume
    app.tree.selection_set(t_dl)
    assert app.lbl_selection_count.cget("text") == "1 selected"
    assert app.btn_toggle_pause_resume.cget("text") == "Pause"
    assert app.btn_toggle_pause_resume.cget("state") == "normal"
    assert app.btn_delete.cget("state") == "normal"

    app.btn_toggle_pause_resume.command()
    assert app.queue.get_task(t_dl).status == TaskStatus.PAUSED
    assert app.btn_toggle_pause_resume.cget("text") == "Resume"

    # Multi-select shows 2 selected
    app.tree.selection_set([t_dl, t_ps])
    assert app.lbl_selection_count.cget("text") == "2 selected"
    assert app.btn_toggle_pause_resume.cget("text") == "Resume"

    # Statusbar 28px with IPC badge (always bound cleanly to an isolated test port — never depends on real 19900)
    assert app.statusbar_container.winfo_height() >= 26
    assert "3 downloads" in app.statusbar.cget("text")
    assert not getattr(app, "_ipc_bind_failed", False)
    assert app.server.is_running is True
    assert app.lbl_status_ipc.cget("text") == f"IPC 127.0.0.1:{app._ipc_port}"
    assert app.lbl_status_ipc.cget("fg") == THEME["accent_glow"]


def test_sidebar_transition_overlay_matches_live_title_speed_unit_and_folder_icon(gui_app):
    """Transition overlay must match live 'All downloads' position, separate muted B/s unit font, and 14px HD folder icon."""
    from jpd_gui.layout_metrics import SIDEBAR_WIDTH_COMPACT, SIDEBAR_WIDTH_EXPANDED

    root, app = gui_app
    root.geometry("1120x660+30+30")
    root.update_idletasks()
    root.update()

    cont_top = app.paned.container.winfo_rooty()
    live_title_cy = (app.lbl_page_title.winfo_rooty() - cont_top) + (app.lbl_page_title.winfo_height() // 2)

    ov = app._transition_overlay
    ok = ov.begin("compact", 0, SIDEBAR_WIDTH_EXPANDED, 1.0, False, SIDEBAR_WIDTH_COMPACT, True)
    assert ok is True
    try:
        h = ov._rp_handles
        c = ov.canvas
        rx = SIDEBAR_WIDTH_EXPANDED + 16
        # 1. 'All downloads' title coordinates match live lbl_page_title center & x offset
        tx, ty = c.coords(h["page_title"])
        assert int(round(tx)) == rx + 3
        assert int(round(ty)) == live_title_cy

        # 2. Speed number & unit are separate items with TransferStripPanel's exact fonts & muted unit fill
        assert c.itemcget(h["strip_speed_num"], "text") == app.stat_bar._speed_num
        assert c.itemcget(h["strip_speed_unit"], "text") == app.stat_bar._speed_unit
        assert c.itemcget(h["strip_speed_num"], "fill") == THEME["text_primary"]
        assert c.itemcget(h["strip_speed_unit"], "fill") == THEME["text_muted"]
        assert c.itemcget(h["strip_speed_num"], "font") != c.itemcget(h["strip_speed_unit"], "font")

        # 3. Compact transition frame renders HD 14px folder image (NOT raw emoji text)
        ov.render(0, SIDEBAR_WIDTH_COMPACT, 1.0, True)
        assert ov._photos.get("folder_ico") is not None
        sb_texts = [
            c.itemcget(cid, "text")
            for cid in c.find_withtag("ov_sb")
            if c.type(cid) == "text"
        ]
        assert "📁" not in sb_texts
        sb_imgs = [
            cid for cid in c.find_withtag("ov_sb") if c.type(cid) == "image"
        ]
        assert len(sb_imgs) >= 1
    finally:
        ov.hide()
