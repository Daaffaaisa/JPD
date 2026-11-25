"""Stage F-1a verification tests: redesigned DownloadInfoDialog ('New download')."""

import ctypes
import os
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import patch
import pytest

import idm_gui.theme as theme_mod
from idm_gui.theme import THEME
from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import DialogAction, DownloadInfoDialog
from idm_gui.settings import settings
from idm_scheduler.queue import DownloadQueue


def _pump(root: tk.Misc, sec: float = 0.08):
    end = time.perf_counter() + sec
    while time.perf_counter() < end:
        try:
            root.update()
        except Exception:
            break
        time.sleep(0.01)


def _real_click(root: tk.Misc, widget: tk.Widget):
    """Verifies hit-testing at widget center and dispatches real mouse press/release."""
    root.update_idletasks()
    cx = widget.winfo_rootx() + widget.winfo_width() // 2
    cy = widget.winfo_rooty() + widget.winfo_height() // 2
    hit = root.winfo_containing(cx, cy)
    assert hit is widget, f"Expected {widget!r} at ({cx},{cy}), got {hit!r}"
    lx = cx - widget.winfo_rootx()
    ly = cy - widget.winfo_rooty()
    widget.event_generate("<Enter>", x=lx, y=ly)
    widget.event_generate("<ButtonPress-1>", x=lx, y=ly, rootx=cx, rooty=cy)
    widget.event_generate("<ButtonRelease-1>", x=lx, y=ly, rootx=cx, rooty=cy)
    root.update()


def _send_key(widget_or_top: tk.Misc, keysym: str, root: tk.Misc | None = None):
    target = widget_or_top
    try:
        cur = widget_or_top.focus_get()
        if cur is not None:
            target = cur
    except Exception:
        pass
    target.event_generate(keysym)
    if root is not None:
        root.update()


@pytest.fixture
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


@pytest.fixture
def visible_app(monkeypatch):
    monkeypatch.setattr(DownloadQueue, "load_from_file", lambda self, *a, **kw: None)
    monkeypatch.setattr(DownloadQueue, "save_to_file", lambda self, *a, **kw: None)
    orig_lang = settings.get_language()
    root = tk.Tk()
    root.geometry("980x640+80+60")
    root.deiconify()
    app = IDMGUIApp(root)
    app.set_language("en")
    _pump(root, 0.15)
    yield root, app
    settings.set_language(orig_lang)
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


def test_f1a_modal_centering_and_hidden_incomplete_controls(tk_root):
    parent = tk.Toplevel(tk_root)
    parent.geometry("960x680+120+80")
    parent.deiconify()
    parent.update()
    try:
        dlg = DownloadInfoDialog(
            parent=parent,
            url="https://example.com/demo.mp4",
            title="demo.mp4",
            category="Video",
            is_probing=False,
        )
        dlg.top.update()
        # Redundant subfolder box removed; unfinished Description and '+' category button kept in code but hidden
        assert not hasattr(dlg, "lbl_sub_folder")
        assert dlg.cb_remember._suffix_full == dlg.cat_folder
        assert hasattr(dlg, "desc_entry")
        assert dlg._desc_sec.winfo_ismapped() == 0
        assert len(dlg._desc_sec.grid_info()) == 0
        assert hasattr(dlg, "btn_add_cat")
        assert dlg.btn_add_cat.winfo_ismapped() == 0
        assert dlg.btn_add_cat.winfo_manager() == ""

        # Centered over visible parent
        px = parent.winfo_rootx() + parent.winfo_width() // 2
        py = parent.winfo_rooty() + parent.winfo_height() // 2
        dx = dlg.top.winfo_rootx() + dlg.top.winfo_width() // 2
        dy = dlg.top.winfo_rooty() + dlg.top.winfo_height() // 2
        assert abs(dx - px) <= 60
        assert abs(dy - py) <= 60

        # Non-overlapping footer strictly below file card
        dlg.top.update_idletasks()
        card_bottom = dlg.info_frame.winfo_y() + dlg.info_frame.winfo_height()
        footer_top = dlg.btn_frame.winfo_y()
        assert card_bottom <= footer_top
        dlg.close()
    finally:
        parent.destroy()


def test_f1a_edited_url_updates_task_url_and_derived_filename(visible_app):
    root, app = visible_app
    with tempfile.TemporaryDirectory() as tmpdir:
        app.queue._tasks.clear()
        captured = []

        def _fake_run(task_id, parts=None, progress_dlg=None):
            captured.append(task_id)

        with patch.object(app, "_run_task_thread", side_effect=_fake_run), \
             patch("idm_gui.app.DownloadProgressDialog") as mock_prog:
            mock_prog.return_value = None
            app._show_download_info_for_url("https://example.com/original_video.mp4")
            dlg = None
            for child in root.winfo_children():
                if isinstance(child, tk.Toplevel):
                    dlg = child
                    break
            assert dlg is not None
            # Find controller instance attached via Dialog: edit Link via url_entry
            info_dlg = None
            for obj in __import__("gc").get_objects():
                if isinstance(obj, DownloadInfoDialog) and obj.top is dlg:
                    info_dlg = obj
                    break
            assert info_dlg is not None

            info_dlg.path_var.set(os.path.join(tmpdir, "original_video.mp4"))
            # User edits Link field -> derived filename & path basename update cleanly
            info_dlg.url_var.set("https://cdn.example.org/releases/custom_archive.zip?token=abc")
            root.update_idletasks()
            assert os.path.basename(info_dlg.path_var.get()) == "custom_archive.zip"

            _real_click(root, info_dlg.btn_start)
            root.update()
            assert len(captured) == 1
            t = app.queue.get_task(captured[0])
            assert t is not None
            assert t.url == "https://cdn.example.org/releases/custom_archive.zip?token=abc"
            assert os.path.basename(t.output_path) == "custom_archive.zip"

        # Also test _on_server_task_added path updates task.url when edited in dialog
        captured.clear()
        with patch.object(app, "_run_task_thread", side_effect=_fake_run), \
             patch("idm_gui.app.DownloadProgressDialog") as mock_prog:
            mock_prog.return_value = None
            srv_tid = app.queue.add_task(url="https://example.com/server_old.mp4", output_path="")
            app._on_server_task_added(srv_tid, {
                "url": "https://example.com/server_old.mp4",
                "title": "server_old.mp4",
                "file_size": 2048,
            })
            _pump(root, 0.15)
            info_dlg2 = None
            for obj in __import__("gc").get_objects():
                if isinstance(obj, DownloadInfoDialog):
                    try:
                        if obj.top.winfo_exists():
                            info_dlg2 = obj
                            break
                    except Exception:
                        pass
            assert info_dlg2 is not None
            info_dlg2.path_var.set(os.path.join(tmpdir, "server_old.mp4"))
            info_dlg2.url_var.set("https://mirror.example.org/builds/updated_tool.exe")
            root.update_idletasks()
            assert os.path.basename(info_dlg2.path_var.get()) == "updated_tool.exe"

            _real_click(root, info_dlg2.btn_start)
            root.update()
            assert len(captured) == 1
            assert captured[0] == srv_tid
            t2 = app.queue.get_task(srv_tid)
            assert t2 is not None
            assert t2.url == "https://mirror.example.org/builds/updated_tool.exe"
            assert os.path.basename(t2.output_path) == "updated_tool.exe"


def test_f1a_real_keyboard_focus_tab_shift_tab_enter_esc_and_modal_guard(visible_app):
    root, app = visible_app
    seen = []

    dlg = DownloadInfoDialog(
        parent=root,
        url="https://example.com/movie.mp4",
        title="movie.mp4",
        on_action=lambda act, u, p, parts: seen.append((act, u, p)),
        is_probing=False,
    )
    _pump(root, 0.12)

    # 1. Initial focus is on Link entry field
    assert dlg.top.focus_get() is dlg.url_entry
    assert dlg.top.grab_current() is dlg.top

    # 2. Modal guard: attempting to close main window underneath does NOT close root
    root_closed = {"closed": False}
    orig_quit = app.quit_app
    app.quit_app = lambda: root_closed.__setitem__("closed", True)
    try:
        app._on_close()
        _pump(root, 0.05)
        assert root.winfo_exists() == 1
        assert root_closed["closed"] is False
    finally:
        app.quit_app = orig_quit

    # Clicking main window button underneath while modal is grabbed does NOT trigger main action
    main_btn_x = app.btn_opts.winfo_rootx() + app.btn_opts.winfo_width() // 2
    main_btn_y = app.btn_opts.winfo_rooty() + app.btn_opts.winfo_height() // 2
    assert root.winfo_containing(main_btn_x, main_btn_y) is app.btn_opts
    # Even clicking dialog's own visible Browse / Remember works directly
    assert root.winfo_containing(
        dlg.btn_browse.winfo_rootx() + dlg.btn_browse.winfo_width() // 2,
        dlg.btn_browse.winfo_rooty() + dlg.btn_browse.winfo_height() // 2,
    ) is dlg.btn_browse

    # 3. Tab sequentially visits ALL 8 visible controls in exact top-to-bottom order
    expected_order = [
        dlg.url_entry,
        dlg._cat_select,
        dlg.path_entry,
        dlg.btn_browse,
        dlg.cb_remember._box,
        dlg.btn_cancel,
        dlg.btn_later,
        dlg.btn_start,
    ]
    observed = [dlg.top.focus_get()]
    for _ in range(len(expected_order) - 1):
        _send_key(dlg.top, "<Tab>", root)
        observed.append(dlg.top.focus_get())
    assert observed == expected_order, f"Tab order mismatch: {observed} != {expected_order}"

    # Shift+Tab walks sequentially backward back to url_entry
    reverse_observed = []
    for _ in range(len(expected_order) - 1):
        _send_key(dlg.top, "<Shift-Tab>", root)
        reverse_observed.append(dlg.top.focus_get())
    assert reverse_observed == list(reversed(expected_order[:-1]))
    assert dlg.top.focus_get() is dlg.url_entry

    # 4. Category dropdown keyboard navigation: Down/Up navigates popup, Return selects without starting/closing dialog, Esc closes popup ONLY
    _send_key(dlg.top, "<Tab>", root)  # move focus to Category GlassSelectBox
    assert dlg.top.focus_get() is dlg._cat_select
    _send_key(dlg.top, "<Down>", root)
    assert dlg._cat_select.is_popup_open() is True
    _send_key(dlg.top, "<Escape>", root)
    assert dlg._cat_select.is_popup_open() is False
    assert dlg.top.winfo_exists() == 1
    assert len(seen) == 0

    _send_key(dlg.top, "<Down>", root)  # opens & highlights next item ("Music")
    assert dlg._cat_select.is_popup_open() is True
    _send_key(dlg.top, "<Down>", root)  # highlights "Pictures"
    _send_key(dlg.top, "<Up>", root)    # back up to "Music"
    _send_key(dlg.top, "<Return>", root)
    assert dlg._cat_select.is_popup_open() is False
    assert dlg.cat_var.get() == "Music"
    assert dlg.top.winfo_exists() == 1
    assert len(seen) == 0

    # 5. Esc cancels dialog when popup is closed
    _send_key(dlg.top, "<Escape>", root)
    assert seen == [(DialogAction.CANCEL, "https://example.com/movie.mp4", dlg.path_var.get().strip())]

    # 6. Reopen, press Enter in url_entry -> triggers Start download directly
    seen.clear()
    dlg2 = DownloadInfoDialog(
        parent=root,
        url="https://example.com/fast.zip",
        title="fast.zip",
        on_action=lambda act, u, p, parts: seen.append((act, u, p)),
        is_probing=False,
    )
    _pump(root, 0.08)
    assert dlg2.top.focus_get() is dlg2.url_entry
    _send_key(dlg2.top, "<Return>", root)
    assert len(seen) == 1
    assert seen[0][0] == DialogAction.START

    # 7. Tab to Cancel button and press Enter -> cancels via focused button instead of starting
    seen.clear()
    dlg3 = DownloadInfoDialog(
        parent=root,
        url="https://example.com/third.zip",
        title="third.zip",
        on_action=lambda act, u, p, parts: seen.append((act, u, p)),
        is_probing=False,
    )
    _pump(root, 0.08)
    for _ in range(5):  # url -> cat -> path -> browse -> remember -> cancel
        _send_key(dlg3.top, "<Tab>", root)
    assert dlg3.top.focus_get() is dlg3.btn_cancel
    _send_key(dlg3.top, "<Return>", root)
    _pump(root, 0.16)
    assert len(seen) == 1
    assert seen[0][0] == DialogAction.CANCEL


def test_f1a_url_edit_and_inline_validation_without_footer_clipping(tk_root):
    seen = []

    def _on_action(act, u, p, parts):
        seen.append((act, u, p, parts))

    with tempfile.TemporaryDirectory() as tmpdir:
        existing_file = Path(tmpdir) / "already.mp4"
        existing_file.write_bytes(b"123")

        dlg = DownloadInfoDialog(
            parent=tk_root,
            url="https://example.com/old.mp4",
            title="already.mp4",
            default_folder=tmpdir,
            on_action=_on_action,
            is_probing=False,
        )
        dlg.path_var.set(str(existing_file))
        dlg.top.update_idletasks()
        assert dlg._lbl_path_warn.winfo_ismapped() == 1

        dlg.url_var.set("invalid-link")
        dlg._on_start()
        dlg.top.update_idletasks()
        assert dlg._lbl_url_err.winfo_ismapped() == 1
        assert len(seen) == 0
        assert dlg.btn_start.winfo_y() + dlg.btn_start.winfo_height() <= dlg.btn_frame.winfo_height()
        assert dlg.btn_frame.winfo_y() + dlg.btn_frame.winfo_height() <= dlg.top.winfo_height() + 4

        dlg.url_var.set("https://example.com/updated_file.mp4")
        dlg.path_var.set("Q:\\__missing_drive_root__\\sub\\updated_file.mp4")
        dlg._on_start()
        dlg.top.update_idletasks()
        assert dlg._lbl_path_err.winfo_ismapped() == 1
        assert len(seen) == 0

        target_ok = str(Path(tmpdir) / "updated_file.mp4")
        dlg.path_var.set(target_ok)
        dlg._on_start()
        assert len(seen) == 1
        assert seen[0][0] == DialogAction.START
        assert seen[0][1] == "https://example.com/updated_file.mp4"
        assert os.path.abspath(seen[0][2]) == os.path.abspath(target_ok)


def test_f1a_shimmer_timers_opaque_reduced_motion_and_dpis(tk_root, monkeypatch):
    orig_dpi = theme_mod.get_window_dpi
    monkeypatch.setenv("REDUCED_MOTION", "0")
    monkeypatch.setenv("OPAQUE_MODE", "0")

    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/vid.mp4",
        title="vid.mp4",
        is_probing=True,
    )
    dlg.top.update_idletasks()
    assert dlg._shimmer_canvas.winfo_ismapped() == 1
    assert dlg._shimmer_after_id is not None

    dlg.update_probed_size(1024 * 1024 * 12)
    dlg.top.update_idletasks()
    assert dlg._shimmer_after_id is None
    assert dlg._shimmer_canvas.winfo_ismapped() == 0

    dlg.close()
    assert len(dlg._timers._ids) == 0

    monkeypatch.setenv("REDUCED_MOTION", "1")
    monkeypatch.setenv("OPAQUE_MODE", "1")
    try:
        for dpi_val in (96, 120, 144):
            theme_mod.get_window_dpi = lambda window=None, _d=dpi_val: _d
            tk_root.tk.call("tk", "scaling", dpi_val / 72.0)
            d = DownloadInfoDialog(
                parent=tk_root,
                url="https://example.com/archive.zip",
                title="archive.zip",
                is_probing=True,
            )
            d.top.update_idletasks()
            assert d.top.cget("bg") == THEME["surface"]
            assert d._shimmer_after_id is None
            assert d.btn_frame.winfo_y() + d.btn_frame.winfo_height() <= d.top.winfo_height() + 4
            d.close()
            assert len(d._timers._ids) == 0
    finally:
        theme_mod.get_window_dpi = orig_dpi
        tk_root.tk.call("tk", "scaling", 96 / 72.0)


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 DWM dark titlebar applies only on Windows")
def test_f1a_dialog_dwm_dark_titlebar_applied(tk_root):
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/movie.mp4",
        title="movie.mp4",
        is_probing=False,
    )
    dlg.top.deiconify()
    dlg.top.update()
    assert getattr(dlg.top, "_dark_titlebar_applied", False) is True
    hwnd = dlg.top.winfo_id()
    top_hwnd = ctypes.windll.user32.GetAncestor(hwnd, 2) or hwnd
    val = ctypes.c_int(0)
    ok = False
    for attr in (20, 19):
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(top_hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        if hr == 0 and val.value == 1:
            ok = True
            break
    assert ok is True
    dlg.close()
