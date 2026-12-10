"""S5 Bagian A: Real keyboard accessibility & focus-ring E2E verification across main window and all dialogs."""

from __future__ import annotations

import os
import tempfile
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from jpd_scheduler.queue import TaskStatus
from jpd_gui.settings import settings
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import (
    AddUrlDialog,
    BrowserConflictConfirmDialog,
    ClipboardConsentDialog,
    DownloadCompleteDialog,
    DownloadInfoDialog,
    DownloadProgressDialog,
    OptionsDialog,
)
from jpd_gui.theme import is_keyboard_focus_visible


def _pump(root: tk.Misc, ticks: int = 4) -> None:
    for _ in range(ticks):
        try:
            root.update_idletasks()
            root.update()
        except Exception:
            break


def _focus_chain(start_widget: tk.Widget, max_steps: int = 60) -> list[tk.Widget]:
    """Walks Tk's actual tk_focusNext() traversal order starting from `start_widget`."""
    chain: list[tk.Widget] = [start_widget]
    cur = start_widget
    for _ in range(max_steps):
        nxt = cur.tk_focusNext()
        if nxt is None or nxt is start_widget:
            break
        chain.append(nxt)
        cur = nxt
    return chain


@pytest.fixture
def isolated_app(tmp_path: Path, monkeypatch):
    orig_data = dict(settings.data)
    orig_cfg = settings.config_path
    orig_tasks = settings.get_tasks_filepath

    cfg_dir = tmp_path / "cfg"
    dl_dir = tmp_path / "downloads"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    dl_dir.mkdir(parents=True, exist_ok=True)

    settings.config_path = str(cfg_dir / "settings.json")
    monkeypatch.setattr(settings, "get_tasks_filepath", lambda: str(cfg_dir / "tasks.json"))
    settings.data["language"] = "en"
    settings.data["start_minimized"] = False
    settings.data["close_to_tray"] = False
    settings.data["reduced_motion"] = True
    settings.data["category_paths"] = {
        "Umum": str(dl_dir),
        "Video": str(dl_dir),
        "Musik": str(dl_dir),
        "Gambar": str(dl_dir),
        "Program": str(dl_dir),
        "Dokumen": str(dl_dir),
        "Berkas Terkompresi": str(dl_dir),
    }

    root = tk.Tk()
    app = JPDApp(root, ipc_port=0)
    _pump(root, 6)
    try:
        yield app, dl_dir
    finally:
        try:
            app._shutting_down = True
            if getattr(app, "server", None):
                app.server.stop()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        settings.config_path = orig_cfg
        settings.data.clear()
        settings.data.update(orig_data)


def test_s5a_main_window_keyboard_reachability_tab_order_and_focus_rings(isolated_app):
    app, dl_dir = isolated_app
    root = app.root

    # 1. Startup initial focus rests on download table without keyboard focus ring
    assert (root.focus_get() or root.focus_lastfor()) is app.tree.viewport
    assert getattr(root, "_focus_visible_keyboard", True) is False
    assert is_keyboard_focus_visible(app.tree.viewport) is False
    assert not app.tree.viewport.find_withtag("focus_ring")
    app.tree.viewport.focus_force()
    _pump(root, 2)

    # 2. Empty table Enter/Space invokes Add URL action
    add_calls = []
    orig_cb = app.tree.on_add_url_click
    app.tree.on_add_url_click = lambda: add_calls.append("add")
    try:
        app.tree.viewport.focus_set()
        _pump(root, 2)
        app.tree.viewport.event_generate("<Return>")
        _pump(root, 2)
        assert add_calls == ["add"]
    finally:
        app.tree.on_add_url_click = orig_cb

    # 3. Keyboard Tab activates cyan keyboard-only focus ring; mouse press hides it
    root.event_generate("<KeyPress-Tab>")
    _pump(root, 3)
    assert getattr(root, "_focus_visible_keyboard", False) is True
    app.tree.viewport.focus_set()
    _pump(root, 2)
    assert app.tree.viewport.find_withtag("focus_ring")

    app.btn_add.event_generate("<ButtonPress-1>", x=5, y=5)
    _pump(root, 2)
    assert getattr(root, "_focus_visible_keyboard", True) is False
    assert not app.tree.viewport.find_withtag("focus_ring")

    # 4. Sidebar hamburger (GlassButtonCanvas) reachable & Space toggles compact mode + takefocus sync
    assert bool(int(str(app.btn_hamburger.cget("takefocus")))) is True
    assert bool(int(str(app.storage_card.btn_open.cget("takefocus")))) is True
    assert bool(int(str(app.btn_compact_folder.cget("takefocus")))) is False
    app.btn_hamburger.focus_set()
    _pump(root, 2)
    app.btn_hamburger.event_generate("<space>")
    _pump(root, 4)
    assert app.sidebar_compact is True
    assert bool(int(str(app.btn_compact_folder.cget("takefocus")))) is True
    assert bool(int(str(app.storage_card.btn_open.cget("takefocus")))) is False
    app.btn_hamburger.event_generate("<Return>")
    _pump(root, 4)
    assert app.sidebar_compact is False
    assert bool(int(str(app.storage_card.btn_open.cget("takefocus")))) is True
    assert bool(int(str(app.btn_compact_folder.cget("takefocus")))) is False

    # 5. SidebarNavItem keyboard navigation: Down steps focus, Space activates filter
    nav_all = app.sidebar_items["all"]
    nav_inprog = app.sidebar_items["in_progress"]
    nav_all.focus_set()
    _pump(root, 2)
    nav_all.event_generate("<Down>")
    _pump(root, 2)
    assert (root.focus_get() or root.focus_lastfor()) is nav_inprog
    assert getattr(root, "_focus_visible_keyboard", False) is True
    nav_inprog.event_generate("<space>")
    _pump(root, 3)
    assert app.active_category_filter == "in_progress"
    nav_all.focus_set()
    nav_all.event_generate("<Return>")
    _pump(root, 3)
    assert app.active_category_filter == "all"

    # 6. Logical Tab order: sidebar (hamburger -> nav -> storage) -> header (search -> settings -> add)
    chain = _focus_chain(app.btn_hamburger, max_steps=80)
    idx_ham = chain.index(app.btn_hamburger)
    idx_nav = chain.index(nav_all)
    idx_open = chain.index(app.storage_card.btn_open)
    idx_search = chain.index(app.search_entry)
    idx_opts = chain.index(app.btn_opts)
    idx_add = chain.index(app.btn_add)
    idx_table = chain.index(app.tree.viewport)
    assert idx_ham < idx_nav < idx_open < idx_search < idx_opts < idx_add < idx_table
    # Disabled toolbar buttons are skipped from Tab traversal
    assert app.btn_delete not in chain
    assert app.btn_toggle_pause_resume not in chain

    # 7. Search entry Escape clears query first, second Escape returns focus to table
    app.search_entry.focus_set()
    _pump(root, 2)
    app.search_entry.delete(0, tk.END)
    app.search_entry.insert(0, "ubuntu")
    _pump(root, 2)
    assert app.search_entry_capsule.get() == "ubuntu"
    app.search_entry.event_generate("<Escape>")
    _pump(root, 2)
    assert app.search_entry_capsule.get() == ""
    app.search_entry.event_generate("<Escape>")
    _pump(root, 2)
    assert (root.focus_get() or root.focus_lastfor()) is app.tree.viewport

    # 8. Details panel keyboard navigation: Tab cycles actions & exits cleanly (no focus trap), Space invokes action, Esc closes
    f1 = dl_dir / "sample.zip"
    f1.write_bytes(b"zip-payload")
    tid = app.queue.add_task(url="https://example.com/sample.zip", output_path=str(f1))
    task = app.queue.get_task(tid)
    task.status = TaskStatus.PAUSED
    task.total_size = 1024
    task.downloaded_size = 256
    app._tick_ui()
    app.tree.selection_set(tid)
    app._sync_contextual_toolbar()
    _pump(root, 6)

    assert app.details_panel.is_visible_target is True
    assert bool(int(str(app.details_panel.cget("takefocus")))) is True
    assert bool(int(str(app.btn_delete.cget("takefocus")))) is True

    app.details_panel.focus_set()
    root.event_generate("<KeyPress-Tab>")
    _pump(root, 3)
    btns = app.details_panel._ordered_focusable_buttons()
    assert len(btns) >= 3
    assert app.details_panel._focused_btn == btns[0]
    assert app.details_panel.find_withtag("det_focus_ring")

    # Step across all buttons inside Details panel and confirm no focus trap on last Tab
    for expected in btns[1:]:
        res = app.details_panel._on_key_tab(1)
        assert res == "break"
        assert app.details_panel._focused_btn == expected
    exit_res = app.details_panel._on_key_tab(1)
    assert exit_res is None  # Allows Tk Tab traversal to leave Details panel cleanly

    # Trigger Copy link via keyboard Space on Details panel
    app.details_panel.focus_set()
    app.details_panel._focused_btn = "copy"
    app.details_panel.event_generate("<space>")
    _pump(root, 2)
    assert app.details_panel.copied_feedback_active is True

    # Trigger Close via Escape on Details panel
    app.details_panel.event_generate("<Escape>")
    _pump(root, 5)
    assert app._details_dismissed is True


def test_s5a_add_url_dialog_keyboard_navigation_and_initial_focus():
    root = tk.Tk()
    root.withdraw()
    submitted: list[str] = []
    try:
        dlg = AddUrlDialog(root, on_submit=lambda u: submitted.append(u))
        _pump(root, 5)

        # Initial focus on url_entry without keyboard focus ring
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg.url_entry
        assert getattr(dlg.top, "_focus_visible_keyboard", True) is False
        dlg.url_entry.focus_force()
        _pump(root, 2)

        # Logical Tab order: url_entry -> btn_cancel -> btn_ok
        chain = _focus_chain(dlg.url_entry, max_steps=16)
        assert chain.index(dlg.url_entry) < chain.index(dlg.btn_cancel) < chain.index(dlg.btn_ok)

        # Enter on btn_cancel cancels (never submits)
        dlg.btn_cancel.focus_set()
        _pump(root, 2)
        dlg.btn_cancel.event_generate("<Return>")
        _pump(root, 4)
        assert not dlg.top.winfo_exists()
        assert submitted == []

        # Enter on url_entry with valid URL submits exactly once
        dlg2 = AddUrlDialog(root, on_submit=lambda u: submitted.append(u))
        _pump(root, 5)
        dlg2.url_var.set("https://example.com/archive.zip")
        dlg2.url_entry.focus_set()
        _pump(root, 2)
        dlg2.url_entry.event_generate("<Return>")
        _pump(root, 4)
        assert not dlg2.top.winfo_exists()
        assert submitted == ["https://example.com/archive.zip"]
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_s5a_new_download_dialog_dropdown_escape_and_inline_rename(tmp_path: Path):
    root = tk.Tk()
    root.withdraw()
    try:
        dlg = DownloadInfoDialog(
            root,
            url="https://example.com/archive.zip",
            title="archive.zip",
            category="Umum",
            default_folder=str(tmp_path),
            probed_size=4096,
            is_probing=False,
        )
        _pump(root, 6)

        # Initial focus rests on Start download without startup ring
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg.btn_start
        assert getattr(dlg.top, "_focus_visible_keyboard", True) is False
        dlg.btn_start.focus_force()
        _pump(root, 2)

        # Open Category dropdown via Space, then Escape must close ONLY dropdown (keep dialog open!)
        dlg._cat_select.focus_set()
        _pump(root, 2)
        dlg._cat_select.event_generate("<space>")
        _pump(root, 3)
        assert dlg._cat_select.is_popup_open() is True
        dlg._cat_select.event_generate("<Escape>")
        _pump(root, 3)
        assert dlg._cat_select.is_popup_open() is False
        assert bool(dlg.top.winfo_exists()) is True

        # Inline filename rename: F2 enters edit mode, Esc cancels ONLY edit mode (keeps dialog open!)
        dlg._filename_field.focus_set()
        _pump(root, 2)
        dlg._filename_field.event_generate("<F2>")
        _pump(root, 3)
        assert dlg._filename_field.is_editing() is True
        dlg.name_var.set("renamed_temp")
        dlg.name_entry.event_generate("<Escape>")
        _pump(root, 3)
        assert dlg._filename_field.is_editing() is False
        assert dlg.name_var.get() == "archive"
        assert bool(dlg.top.winfo_exists()) is True

        # Space toggles Remember checkbox (starts True because folder matches saved default)
        assert dlg.remember_var.get() is True
        dlg.cb_remember._box.focus_set()
        _pump(root, 2)
        dlg.cb_remember._box.event_generate("<space>")
        _pump(root, 2)
        assert dlg.remember_var.get() is False
        dlg.cb_remember._box.event_generate("<space>")
        _pump(root, 2)
        assert dlg.remember_var.get() is True

        # Final Escape closes dialog
        dlg.top.event_generate("<Escape>")
        _pump(root, 4)
        assert not dlg.top.winfo_exists()
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_s5a_settings_dialog_4_tabs_arrows_space_dropdown_escape_and_tab_order(tmp_path: Path):
    orig_data = dict(settings.data)
    orig_fp = settings.config_path
    settings.config_path = str(tmp_path / "settings.json")
    settings.data["language"] = "en"
    root = tk.Tk()
    root.withdraw()
    dlg = None
    try:
        dlg = OptionsDialog(root, settings_mgr=settings, ipc_active=True, ipc_port=19900)
        _pump(root, 6)
        dlg._focus_first_widget()
        _pump(root, 3)

        # Initial focus on General tab button without keyboard ring
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg._tab_buttons["general"]
        assert getattr(dlg.top, "_focus_visible_keyboard", True) is False
        dlg._tab_buttons["general"].focus_force()
        _pump(root, 2)

        # Left/Right arrows cycle across all 4 segmented tabs & show keyboard focus ring
        dlg._tab_buttons["general"].event_generate("<Right>")
        _pump(root, 3)
        assert dlg._active_tab == "file_types"
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg._tab_buttons["file_types"]
        assert getattr(dlg.top, "_focus_visible_keyboard", False) is True

        # Pressing Return on a segmented tab button MUST NOT save/close Settings!
        dlg._tab_buttons["file_types"].event_generate("<Return>")
        _pump(root, 3)
        assert bool(dlg.top.winfo_exists()) is True
        assert dlg._active_tab == "file_types"

        # Tab 2 multiline GlassTextAreaBox has NO Tab focus trap
        dlg.exts_entry.focus_set()
        _pump(root, 2)
        dlg.exts_entry.event_generate("<Tab>")
        _pump(root, 2)
        cur_after_tab = dlg.top.focus_get() or dlg.top.focus_lastfor()
        assert cur_after_tab is not dlg.exts_entry
        assert cur_after_tab is dlg.exceptions_entry

        # Step Right to Save to, then Connection
        dlg._tab_buttons["file_types"].focus_set()
        dlg._tab_buttons["file_types"].event_generate("<Right>")
        _pump(root, 2)
        assert dlg._active_tab == "save_to"
        dlg._tab_buttons["save_to"].event_generate("<Right>")
        _pump(root, 2)
        assert dlg._active_tab == "connection"

        # Tab 4: Connection Type dropdown Escape closes ONLY dropdown (dialog stays open!)
        dlg.conn_type_select.focus_set()
        _pump(root, 2)
        dlg.conn_type_select.event_generate("<space>")
        _pump(root, 3)
        assert dlg.conn_type_select.is_popup_open() is True
        dlg.conn_type_select.event_generate("<Escape>")
        _pump(root, 3)
        assert dlg.conn_type_select.is_popup_open() is False
        assert bool(dlg.top.winfo_exists()) is True

        # Tab 4: Left/Right arrows move segmented selectors (8-32 and 1-5)
        before_conn = dlg.conn_var.get()
        dlg.conn_selector.focus_set()
        _pump(root, 2)
        dlg.conn_selector.event_generate("<Right>")
        _pump(root, 2)
        assert dlg.conn_var.get() != before_conn

        before_simul = dlg.simul_var.get()
        dlg.simul_selector.focus_set()
        _pump(root, 2)
        dlg.simul_selector.event_generate("<Right>")
        _pump(root, 2)
        assert dlg.simul_var.get() != before_simul

        # Step back to General (wrap Right -> general)
        dlg._tab_buttons["connection"].focus_set()
        dlg._tab_buttons["connection"].event_generate("<Right>")
        _pump(root, 2)
        assert dlg._active_tab == "general"

        # Tab 1: Space toggles GlassSwitch and GlassBrowserChip
        before_chip = dlg.cb_chrome_var.get()
        dlg._browser_chips["chrome"].focus_set()
        _pump(root, 2)
        dlg._browser_chips["chrome"].event_generate("<space>")
        _pump(root, 2)
        assert dlg.cb_chrome_var.get() is (not before_chip)

        # Tab 1: Language dropdown Escape closes ONLY dropdown
        dlg.lang_select.focus_set()
        _pump(root, 2)
        dlg.lang_select.event_generate("<space>")
        _pump(root, 3)
        assert dlg.lang_select.is_popup_open() is True
        dlg.lang_select.event_generate("<Escape>")
        _pump(root, 3)
        assert dlg.lang_select.is_popup_open() is False
        assert bool(dlg.top.winfo_exists()) is True

        # Logical Tab order: tabs -> body -> footer (Cancel -> Save)
        chain = _focus_chain(dlg._tab_buttons["general"], max_steps=60)
        assert chain.index(dlg._tab_buttons["general"]) < chain.index(dlg._browser_chips["chrome"])
        assert chain.index(dlg._browser_chips["chrome"]) < chain.index(dlg.btn_cancel) < chain.index(dlg.btn_save)

        # Escape closes Settings dialog when no dropdown is open
        dlg.top.event_generate("<Escape>")
        _pump(root, 4)
        assert not dlg.top.winfo_exists()
    finally:
        if dlg is not None:
            try:
                if dlg.top.winfo_exists():
                    dlg._close_modal()
            except Exception:
                pass
        try:
            root.destroy()
        except Exception:
            pass
        settings.config_path = orig_fp
        settings.data.clear()
        settings.data.update(orig_data)


def test_s5a_progress_dialog_3_tabs_arrows_checkbox_space_and_escape(tmp_path: Path):
    root = tk.Tk()
    root.withdraw()
    dlg = None
    try:
        dlg = DownloadProgressDialog(
            parent=root,
            task_id="s5a-prog",
            url="https://example.com/file.iso",
            output_path=str(tmp_path / "file.iso"),
            total_bytes=1024 * 1024,
            parts=4,
            preview_demo=True,
        )
        _pump(root, 6)

        # Initial focus rests on Pause without startup ring
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg.btn_pause
        assert getattr(dlg.top, "_focus_visible_keyboard", True) is False
        assert dlg.active_tab == 1
        dlg.btn_pause.focus_force()
        _pump(root, 2)

        # Left/Right arrows switch across Status -> Speed limit -> When done
        dlg.lbl_tab1.focus_set()
        _pump(root, 2)
        dlg.lbl_tab1.event_generate("<Right>")
        _pump(root, 3)
        assert dlg.active_tab == 2
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg.lbl_tab2
        assert getattr(dlg.top, "_focus_visible_keyboard", False) is True

        # Tab 2: Space toggles speed-limit GlassCheckBox
        assert dlg.speed_limit_enabled_var.get() is False
        dlg.chk_speed_limit._box.focus_set()
        _pump(root, 2)
        dlg.chk_speed_limit._box.event_generate("<space>")
        _pump(root, 2)
        assert dlg.speed_limit_enabled_var.get() is True

        # Right arrow moves to Tab 3 (When done)
        dlg.lbl_tab2.focus_set()
        _pump(root, 2)
        dlg.lbl_tab2.event_generate("<Right>")
        _pump(root, 3)
        assert dlg.active_tab == 3
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg.lbl_tab3

        # Tab 3: Space toggles auto-close GlassCheckBox
        before_ac = dlg.cb_auto_close_var.get()
        dlg.chk_auto_close._box.focus_set()
        _pump(root, 2)
        dlg.chk_auto_close._box.event_generate("<space>")
        _pump(root, 2)
        assert dlg.cb_auto_close_var.get() is (not before_ac)
        assert dlg._autoclose_user_overridden is True

        # Left arrow steps back to Tab 2
        dlg.lbl_tab3.focus_set()
        _pump(root, 2)
        dlg.lbl_tab3.event_generate("<Left>")
        _pump(root, 3)
        assert dlg.active_tab == 2
        assert (dlg.top.focus_get() or dlg.top.focus_lastfor()) is dlg.lbl_tab2

        # Escape closes progress dialog cleanly
        dlg.top.event_generate("<Escape>")
        _pump(root, 4)
        assert not dlg.top.winfo_exists()
    finally:
        if dlg is not None:
            try:
                if dlg.top.winfo_exists():
                    dlg.close()
            except Exception:
                pass
        try:
            root.destroy()
        except Exception:
            pass


def test_s5a_complete_consent_and_conflict_dialogs_keyboard(tmp_path: Path):
    root = tk.Tk()
    root.withdraw()
    try:
        # 1. DownloadCompleteDialog
        f = tmp_path / "report.pdf"
        f.write_bytes(b"%PDF-1.4\n")
        comp = DownloadCompleteDialog(root, title="report.pdf", output_path=str(f), total_bytes=1024)
        _pump(root, 5)
        assert (comp.top.focus_get() or comp.top.focus_lastfor()) is comp.btn_open
        assert getattr(comp.top, "_focus_visible_keyboard", True) is False
        comp.btn_open.focus_force()
        _pump(root, 2)
        chain = _focus_chain(comp.cb_dont_show._box, max_steps=16)
        assert (
            chain.index(comp.cb_dont_show._box)
            < chain.index(comp.btn_done)
            < chain.index(comp.btn_folder)
            < chain.index(comp.btn_open)
        )
        # Bypass 500ms accidental-input guard and toggle checkbox via Space, then Esc closes
        comp._shown_monotonic = time.monotonic() - 2.0
        comp.cb_dont_show._box.focus_set()
        _pump(root, 2)
        comp.cb_dont_show._box.event_generate("<space>")
        _pump(root, 2)
        assert comp.dont_show_var.get() is True
        comp.dont_show_var.set(False)  # Don't persist setting mutation
        comp.top.event_generate("<Escape>")
        _pump(root, 4)
        assert not comp.top.winfo_exists()

        # 2. ClipboardConsentDialog: initial focus Cancel, Tab order Cancel -> Enable, Enter on Cancel cancels
        res_clip: list[bool] = []
        cdlg = ClipboardConsentDialog(root, on_result=lambda ok: res_clip.append(ok))
        _pump(root, 5)
        assert (cdlg.top.focus_get() or cdlg.top.focus_lastfor()) is cdlg.btn_cancel
        assert getattr(cdlg.top, "_focus_visible_keyboard", True) is False
        cdlg.btn_cancel.focus_force()
        _pump(root, 2)
        c_chain = _focus_chain(cdlg.btn_cancel, max_steps=10)
        assert c_chain.index(cdlg.btn_cancel) < c_chain.index(cdlg.btn_enable)
        cdlg.btn_cancel.event_generate("<Return>")
        _pump(root, 4)
        assert not cdlg.top.winfo_exists()
        assert res_clip == [False]

        res_clip2: list[bool] = []
        cdlg2 = ClipboardConsentDialog(root, on_result=lambda ok: res_clip2.append(ok))
        _pump(root, 5)
        cdlg2.btn_enable.focus_set()
        _pump(root, 2)
        cdlg2.btn_enable.event_generate("<space>")
        _pump(root, 4)
        assert res_clip2 == [True]

        # 3. BrowserConflictConfirmDialog: initial focus Cancel, Tab order Cancel -> Use this app
        conflicts = {
            r"Software\Google\Chrome\NativeMessagingHosts\com.justpressdownload.host": {
                "current_value": r"C:\OtherApp\manifest.json",
                "browsers": ["chrome"],
            }
        }
        res_conf: list[bool] = []
        bdlg = BrowserConflictConfirmDialog(root, conflicts=conflicts, on_result=lambda ok: res_conf.append(ok))
        _pump(root, 5)
        assert (bdlg.top.focus_get() or bdlg.top.focus_lastfor()) is bdlg.btn_cancel
        assert getattr(bdlg.top, "_focus_visible_keyboard", True) is False
        bdlg.btn_cancel.focus_force()
        _pump(root, 2)
        b_chain = _focus_chain(bdlg.btn_cancel, max_steps=10)
        assert b_chain.index(bdlg.btn_cancel) < b_chain.index(bdlg.btn_confirm)
        bdlg.top.event_generate("<Escape>")
        _pump(root, 4)
        assert not bdlg.top.winfo_exists()
        assert res_conf == [False]

        res_conf2: list[bool] = []
        bdlg2 = BrowserConflictConfirmDialog(root, conflicts=conflicts, on_result=lambda ok: res_conf2.append(ok))
        _pump(root, 5)
        bdlg2.btn_confirm.focus_set()
        _pump(root, 2)
        bdlg2.btn_confirm.event_generate("<Return>")
        _pump(root, 4)
        assert res_conf2 == [True]
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_s5a_readme_documents_existing_accelerators():
    readme = Path(__file__).resolve().parent.parent / "README.md"
    txt = readme.read_text(encoding="utf-8")
    for token in (
        "Ctrl+N",
        "Ctrl+,",
        "Ctrl+A",
        "Tab",
        "Shift+Tab",
        "Space",
        "Enter",
        "Delete",
        "Esc",
        "Alt+F4",
        "F2",
        "Left",
        "Right",
    ):
        assert token in txt, f"README.md missing documented accelerator: {token}"
