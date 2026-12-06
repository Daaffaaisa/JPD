import ctypes
import os
import sys
import time
import tkinter as tk
from unittest.mock import MagicMock

import pytest

from jpd_gui import dialogs as dialogs_mod
from jpd_gui import dialog_widgets as dw_mod
from jpd_gui import theme as theme_mod
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import AddUrlDialog, DownloadCompleteDialog, OptionsDialog
from jpd_gui.settings import settings
from jpd_scheduler.queue import TaskStatus


@pytest.fixture
def tk_root():
    settings.set_language("en")
    root = tk.Tk()
    root.geometry("960x680+120+80")
    root.update()
    yield root
    try:
        root.destroy()
    except Exception:
        pass
    settings.set_language("id")


def _click_widget(widget: tk.Widget, root: tk.Misc, x: int | None = None, y: int | None = None):
    widget.update_idletasks()
    cx = max(2, widget.winfo_width() // 2) if x is None else x
    cy = max(2, widget.winfo_height() // 2) if y is None else y
    widget.event_generate("<Enter>", x=cx, y=cy)
    widget.event_generate("<Motion>", x=cx, y=cy)
    widget.event_generate("<ButtonPress-1>", x=cx, y=cy)
    widget.event_generate("<ButtonRelease-1>", x=cx, y=cy, state=0x0100)
    root.update()


def _pump(root: tk.Misc, seconds: float = 0.08):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        root.update()
        time.sleep(0.01)


def _seed_completed_task(app: JPDApp, file_path: str, size: int = 1024):
    tid = app.queue.add_task(url=f"https://example.com/{os.path.basename(file_path)}", output_path=file_path)
    task = app.queue.get_task(tid)
    task.status = TaskStatus.COMPLETED
    task.total_bytes = size
    task.bytes_downloaded = size
    return task


@pytest.mark.unit_stub
def test_f1b_complete_dialog_ui_tokens_dpi_i18n_opaque_reduced_motion_and_dwm(tk_root, tmp_path, monkeypatch):
    """E2E pair: test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save."""
    sample = tmp_path / "video_release_v2.mp4"
    sample.write_bytes(b"hello-world")

    dwm_calls = []
    if hasattr(ctypes, "windll") and hasattr(ctypes.windll, "dwmapi"):
        orig_dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute

        def spy_dwm(hwnd, attr, ref, sz):
            dwm_calls.append(attr)
            return orig_dwm(hwnd, attr, ref, sz)

        monkeypatch.setattr(ctypes.windll.dwmapi, "DwmSetWindowAttribute", spy_dwm)

    # Glass + Reduced motion + ID/EN across 100%, 125%, 150% DPI
    settings.data["reduced_motion"] = True
    try:
        for opaque in (False, True):
            settings.data["opaque_mode"] = opaque
            for lang in ("en", "id"):
                settings.set_language(lang)
                for scale in (1.0, 1.25, 1.5):
                    monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                    monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                    dlg = DownloadCompleteDialog(
                        parent=tk_root,
                        title=sample.name,
                        output_path=str(sample),
                        total_bytes=18_318_000,
                    )
                    tk_root.update()
                    try:
                        expected_bg = "#121722" if opaque else "#0e141f"
                        assert dlg.top.cget("bg") == expected_bg
                        assert dlg.top.cget("bg") == dlg._pal["modal"]
                        # Exact 500px scaled width (not wider) and compact ~250px height
                        exp_w = max(1, int(round(500 * scale)))
                        assert dlg.top.winfo_width() == exp_w
                        if scale == 1.0:
                            assert dlg.top.winfo_height() <= 255
                        # Single-line checkbox for EN (all DPIs) and ID normal (all DPIs)
                        assert int(dlg.cb_dont_show._lbl.cget("wraplength")) == 0
                        # Folder-only display (never includes filename) with full-folder tooltip
                        assert sample.name not in dlg.lbl_path.cget("text")
                        assert dlg._path_tip.text == dlg.folder_display
                        # Uniform dark card & clean cyan primary (no top highlight cut) + 34/38px button heights
                        assert dlg.btn_open.top_highlight == ""
                        assert dlg.btn_done.total_h == max(1, int(round(34 * scale)))
                        assert dlg.btn_folder.total_h == max(1, int(round(34 * scale)))
                        assert dlg.btn_open.total_h == max(1, int(round(38 * scale)))
                        # Enqueue second item to guarantee ID "Berikutnya" + EN "Next" also fit inside exact 500px*scale
                        dlg.enqueue_item({"task_id": "q2", "title": "other.zip", "output_path": str(tmp_path / "other.zip"), "total_bytes": 123})
                        dlg.top.update()
                        assert dlg.top.winfo_width() == exp_w
                        if lang == "en":
                            assert int(dlg.cb_dont_show._lbl.cget("wraplength")) == 0
                        # No footer clipping & single-line non-overlapping buttons
                        assert dlg.btn_open.winfo_rootx() + dlg.btn_open.winfo_width() <= (
                            dlg.top.winfo_rootx() + dlg.top.winfo_width() - 4
                        )
                        assert dlg.btn_open.winfo_rooty() + dlg.btn_open.winfo_height() <= (
                            dlg.top.winfo_rooty() + dlg.top.winfo_height() + 2
                        )
                        assert dlg.btn_done.winfo_rootx() + dlg.btn_done.winfo_width() < dlg.btn_folder.winfo_rootx()
                        assert dlg.btn_folder.winfo_rootx() + dlg.btn_folder.winfo_width() < dlg.btn_open.winfo_rootx()
                        assert dlg.cb_dont_show.winfo_rootx() + dlg.cb_dont_show.winfo_width() <= dlg.btn_done.winfo_rootx() + 4
                        if sys.platform == "win32":
                            assert 20 in dwm_calls or 19 in dwm_calls
                            assert getattr(dlg.top, "_dark_titlebar_applied", False) is True
                            if getattr(sys.getwindowsversion(), "build", 0) >= 22000:
                                assert 35 in dwm_calls and 34 in dwm_calls and 36 in dwm_calls
                        # Initial programmatic focus without showing keyboard ring before Tab
                        assert dlg.top.grab_current() is None
                        assert dlg.top.focus_get() is dlg.btn_open
                        assert dlg.btn_open._should_show_focus_ring() is False
                        assert dlg.cb_dont_show._focused is False
                        # Clicking checkbox toggles WITHOUT leaving a cyan keyboard focus ring
                        _click_widget(dlg.cb_dont_show._box, dlg.top)
                        assert dlg.dont_show_var.get() is True
                        assert getattr(dlg.top, "_focus_visible_keyboard", False) is False
                        assert dw_mod.is_keyboard_focus_visible(dlg.cb_dont_show._box) is False
                        _click_widget(dlg.cb_dont_show._box, dlg.top)
                        assert dlg.dont_show_var.get() is False
                    finally:
                        dlg.close()
                    assert len(dlg._timers._ids) == 0
    finally:
        settings.set_show_complete_dialog(True)
        settings.data["reduced_motion"] = False
        settings.data["opaque_mode"] = False
        settings.set_language("id")

    # Windows 10 fallback check (build < 22000 uses attr 20/19 only, without calling 34/35/36)
    if sys.platform == "win32":
        from types import SimpleNamespace
        dwm_calls.clear()
        monkeypatch.setattr(sys, "getwindowsversion", lambda: SimpleNamespace(build=19045))
        d_w10 = DownloadCompleteDialog(parent=tk_root, title=sample.name, output_path=str(sample), total_bytes=100)
        tk_root.update()
        try:
            assert getattr(d_w10.top, "_dark_titlebar_applied", False) is True
            assert (20 in dwm_calls or 19 in dwm_calls)
            assert 34 not in dwm_calls and 35 not in dwm_calls and 36 not in dwm_calls
        finally:
            d_w10.close()


@pytest.mark.unit_stub
def test_f1b_complete_dialog_real_clicks_keyboard_tab_esc_and_500ms_guard(tk_root, tmp_path, monkeypatch):
    """E2E pair: test_e2e_setting_show_complete_dialog."""
    settings.set_language("en")
    target = tmp_path / "movie_clip.mp4"
    target.write_bytes(b"payload")

    opened = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(os.path.abspath(p)), raising=False)

    # 1. Verify 500ms Enter/Space guard immediately after pop-up prevents accidental open
    dlg = DownloadCompleteDialog(
        parent=tk_root,
        title=target.name,
        output_path=str(target),
        total_bytes=7,
        input_guard_sec=0.50,
    )
    tk_root.update()
    try:
        assert dlg.top.focus_get() is dlg.btn_open
        assert dlg.btn_open._should_show_focus_ring() is False
        dlg.btn_open.event_generate("<KeyPress-Return>")
        dlg.btn_open.event_generate("<KeyPress-space>")
        dlg.top.update()
        assert opened == []
        assert dlg.top.winfo_exists() == 1

        # Exact left-to-right Tab traversal across footer controls AND keyboard-only focus ring becomes active
        expected_ring = [dlg.cb_dont_show._box, dlg.btn_done, dlg.btn_folder, dlg.btn_open]
        for expected in expected_ring:
            dlg.top.focus_get().event_generate("<Tab>")
            dlg.top.update()
            assert dlg.top.focus_get() is expected
            assert getattr(dlg.top, "_focus_visible_keyboard", False) is True
            if expected is dlg.btn_open:
                assert dlg.btn_open._should_show_focus_ring() is True

        # Shift+Tab walks in exact reverse
        dlg.top.focus_get().event_generate("<Shift-Tab>")
        dlg.top.update()
        assert dlg.top.focus_get() is dlg.btn_folder

        # After 500ms guard expires, Enter on btn_open launches file and closes
        time.sleep(0.55)
        dlg.btn_open.focus_set()
        dlg.top.update()
        dlg.btn_open.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert opened == [os.path.abspath(str(target))]
        assert dlg.top.winfo_exists() == 0
    finally:
        if dlg.top.winfo_exists():
            dlg.close()

    # 2. Real clicks on Open folder & Done & Esc
    opened.clear()
    dlg2 = DownloadCompleteDialog(parent=tk_root, title=target.name, output_path=str(target), total_bytes=7)
    tk_root.update()
    _click_widget(dlg2.btn_folder, dlg2.top)
    assert opened == [os.path.abspath(str(tmp_path))]
    assert dlg2.top.winfo_exists() == 0

    opened.clear()
    dlg3 = DownloadCompleteDialog(parent=tk_root, title=target.name, output_path=str(target), total_bytes=7)
    tk_root.update()
    _click_widget(dlg3.btn_done, dlg3.top)
    assert opened == []
    assert dlg3.top.winfo_exists() == 0

    closed_root = []
    tk_root.protocol("WM_DELETE_WINDOW", lambda: closed_root.append(True))
    dlg4 = DownloadCompleteDialog(parent=tk_root, title=target.name, output_path=str(target), total_bytes=7)
    tk_root.update()
    dlg4.btn_open.event_generate("<KeyPress-Escape>")
    tk_root.update()
    assert dlg4.top.winfo_exists() == 0
    assert closed_root == []
    assert tk_root.winfo_exists() == 1

    # 3. Smart activation: focus_force ONLY when own app is foreground (still guarded for 500ms!)
    ff_calls = []
    orig_ff = tk.Misc.focus_force
    monkeypatch.setattr(tk.Misc, "focus_force", lambda self: (ff_calls.append(True), orig_ff(self))[1])
    monkeypatch.setattr(dialogs_mod, "_is_own_process_foreground", lambda *_a, **_kw: False)
    dlg_bg = DownloadCompleteDialog(parent=tk_root, title=target.name, output_path=str(target), total_bytes=7)
    tk_root.update()
    assert ff_calls == []
    dlg_bg.close()

    monkeypatch.setattr(dialogs_mod, "_is_own_process_foreground", lambda *_a, **_kw: True)
    dlg_fg = DownloadCompleteDialog(parent=tk_root, title=target.name, output_path=str(target), total_bytes=7)
    tk_root.update()
    assert len(ff_calls) == 1
    assert dlg_fg.btn_open._should_show_focus_ring() is False
    dlg_fg.btn_open.event_generate("<KeyPress-Return>")
    dlg_fg.top.update()
    assert opened == []  # 500ms key guard protects even when activated!
    dlg_fg.close()


@pytest.mark.unit_stub
def test_f1b_complete_dialog_missing_file_inline_notice_and_nearest_folder(tk_root, tmp_path, monkeypatch):
    """E2E pair: test_e2e_setting_show_complete_dialog."""
    settings.set_language("en")
    opened = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(os.path.abspath(p)), raising=False)

    # Case A: File & immediate subfolder missing -> shows "File not found", disables Open file, opens nearest existing ancestor
    deleted_sub = tmp_path / "MovedSubfolder"
    missing_path = deleted_sub / "missing_build.zip"
    dlg = DownloadCompleteDialog(parent=tk_root, title="missing_build.zip", output_path=str(missing_path), total_bytes=5000)
    tk_root.update()
    try:
        assert dlg.lbl_file_status.winfo_ismapped() == 1
        assert "File not found" in dlg.lbl_file_status.cget("text")
        assert str(dlg.btn_open.cget("state")) == "disabled"
        _click_widget(dlg.btn_folder, dlg.top)
        assert opened == [os.path.abspath(str(tmp_path))]
    finally:
        if dlg.top.winfo_exists():
            dlg.close()

    # Case B: File existed initially, then deleted BEFORE user clicks Open file -> caught cleanly without silent error
    opened.clear()
    ephemeral = tmp_path / "ephemeral.zip"
    ephemeral.write_bytes(b"123")
    dlg2 = DownloadCompleteDialog(parent=tk_root, title=ephemeral.name, output_path=str(ephemeral), total_bytes=3)
    tk_root.update()
    try:
        assert str(dlg2.btn_open.cget("state")) == "normal"
        ephemeral.unlink()
        _click_widget(dlg2.btn_open, dlg2.top)
        assert dlg2.top.winfo_exists() == 1
        assert dlg2.lbl_file_status.winfo_ismapped() == 1
        assert "File not found" in dlg2.lbl_file_status.cget("text")
        assert str(dlg2.btn_open.cget("state")) == "disabled"
        assert opened == []
    finally:
        if dlg2.top.winfo_exists():
            dlg2.close()


@pytest.mark.unit_stub
def test_f1b_dont_show_again_saves_on_close_re_enabled_in_options_and_sound_tray_stay_active(tk_root, tmp_path, monkeypatch):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_setting_show_complete_dialog & test_e2e_setting_play_sound_on_complete."""
    app_win = tk.Toplevel(tk_root)
    app_win.geometry("1120x680+60+40")
    app = JPDApp(app_win)
    app.tray_icon = MagicMock()
    beeps = []
    monkeypatch.setattr("winsound.MessageBeep", lambda *a: beeps.append(a), raising=False)

    f1 = tmp_path / "first.mp4"
    f1.write_bytes(b"aaa")
    f2 = tmp_path / "second.mp4"
    f2.write_bytes(b"bbb")

    try:
        # 1. Both EN and ID: checking checkbox while dialog open must NOT persist until dialog closes
        for lang in ("en", "id"):
            settings.set_language(lang)
            settings.set_show_complete_dialog(True)
            d = DownloadCompleteDialog(parent=tk_root, title=f1.name, output_path=str(f1), total_bytes=3)
            tk_root.update()
            _click_widget(d.cb_dont_show._box, d.top)
            assert d.dont_show_var.get() is True
            assert settings.get_show_complete_dialog() is True  # Not saved yet on check alone!
            _click_widget(d.btn_done, d.top)
            assert settings.get_show_complete_dialog() is False  # Saved cleanly upon close!

        # 2. With show_complete_dialog=False, completing download skips dialog BUT sound + tray notify still run
        settings.set_language("id")
        settings.set_play_sound_on_complete(True)
        t2 = _seed_completed_task(app, str(f2), 3)
        app._on_download_complete(t2, None)
        _pump(app_win, 0.08)
        assert app._complete_dialog is None
        assert len(beeps) == 1
        app.tray_icon.notify.assert_called_once()

        # 3. Options General tab restores show_complete_dialog
        opts = OptionsDialog(parent=app_win, settings_manager=settings)
        app_win.update()
        assert opts.cb_show_complete_var.get() is False
        opts.cb_show_complete_var.set(True)
        opts._on_save()
        app_win.update()
        assert settings.get_show_complete_dialog() is True

        # Next download displays DownloadCompleteDialog again
        t3 = _seed_completed_task(app, str(f1), 3)
        app._on_download_complete(t3, None)
        _pump(app_win, 0.08)
        assert app._complete_dialog is not None and app._complete_dialog.top.winfo_exists() == 1
    finally:
        app.quit_app()


@pytest.mark.unit_stub
def test_f1b_modal_queueing_concurrent_batch_orphan_prevention_tray_and_quit(tk_root, tmp_path):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_setting_show_complete_dialog & test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save."""
    app_win = tk.Toplevel(tk_root)
    app_win.geometry("1120x680+60+40")
    app = JPDApp(app_win)
    app.tray_icon = MagicMock()

    p1 = tmp_path / "one.zip"
    p2 = tmp_path / "two.zip"
    p3 = tmp_path / "orphan.zip"
    for p in (p1, p2, p3):
        p.write_bytes(b"data")

    try:
        # 1. Open AddUrlDialog modal -> complete tasks 1, 2, 3 while modal is active -> ZERO stealing or stacking
        add_dlg = AddUrlDialog(parent=app_win, initial_url="https://example.com/pending.zip")
        app_win.update()
        assert app._is_blocking_modal_open() is True

        t1 = _seed_completed_task(app, str(p1), 10)
        t2 = _seed_completed_task(app, str(p2), 20)
        t3 = _seed_completed_task(app, str(p3), 30)
        app._on_download_complete(t1, None)
        app._on_download_complete(t2, None)
        app._on_download_complete(t3, None)
        _pump(app_win, 0.08)
        assert app._complete_dialog is None
        assert len(app._complete_queue) == 3

        # Delete orphan task t3 BEFORE modal closes -> purged cleanly
        app.delete_task_by_id(t3.task_id)
        assert len(app._complete_queue) == 2

        # Close AddUrlDialog -> pump opens SINGLE DownloadCompleteDialog with "1 of 2" and Next button
        add_dlg.close()
        _pump(app_win, 0.28)
        dlg = app._complete_dialog
        assert dlg is not None and dlg.top.winfo_exists() == 1
        assert len(dlg._items) == 2
        assert dlg.title == "one.zip"
        assert "1" in dlg._queue_badge.cget("text") and "2" in dlg._queue_badge.cget("text")
        assert dlg.btn_done.cget("text") in ("Next", "Berikutnya")

        # Click Next -> advances in-place to "2 of 2" ("two.zip") and Done/Selesai
        _click_widget(dlg.btn_done, dlg.top)
        assert dlg.title == "two.zip"
        assert dlg.btn_done.cget("text") in ("Done", "Selesai")
        _click_widget(dlg.btn_done, dlg.top)
        assert app._complete_dialog is None

        # 2. Download completing while minimized to tray MUST show DownloadCompleteDialog immediately
        #    without forcing main window to restore from tray.
        app.minimize_to_tray()
        app_win.update()
        t4 = _seed_completed_task(app, str(p1), 10)
        app._on_download_complete(t4, None)
        _pump(app_win, 0.15)
        assert app._complete_dialog is not None and app._complete_dialog.top.winfo_exists() == 1
        assert app._complete_dialog.top.winfo_viewable() == 1
        assert app_win.state() == "withdrawn"
        assert app._complete_dialog.top.transient() == ""

        app.restore_from_tray()
        _pump(app_win, 0.12)
        assert app._complete_dialog is not None and app._complete_dialog.top.winfo_exists() == 1
        # Complete dialog remains an independent minimizable window (never re-attached as transient)
        assert app._complete_dialog.top.transient() == ""

        # 3. Active DownloadCompleteDialog stays non-blocking on minimize_to_tray and quits cleanly
        app.minimize_to_tray()
        app_win.update()
        assert app._complete_dialog is not None and app._complete_dialog.top.winfo_exists() == 1
        app.quit_app()
        assert app._complete_dialog is None
        assert app._complete_queue == []
    finally:
        try:
            if app_win.winfo_exists():
                app.quit_app()
        except Exception:
            pass
