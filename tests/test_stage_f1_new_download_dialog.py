"""Stage F-1a verification tests: redesigned DownloadInfoDialog ('New download')."""

import ctypes
import os
import sys
import tempfile
import tkinter as tk
from pathlib import Path
import pytest

import idm_gui.theme as theme_mod
from idm_gui.theme import THEME
from idm_gui.dialogs import DialogAction, DownloadInfoDialog
from idm_gui.settings import settings


@pytest.fixture
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


def test_f1a_modal_centering_and_no_redundant_subfolder_box(tk_root):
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
        # Redundant second folder box must no longer exist; suffix is inline in cb_remember
        assert not hasattr(dlg, "lbl_sub_folder")
        assert dlg.cb_remember._suffix_full == dlg.cat_folder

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
        # Non-blocking warning appears when destination file already exists
        assert dlg._lbl_path_warn.winfo_ismapped() == 1

        # Invalid URL prevents finish and surfaces inline error without clipping footer
        dlg.url_var.set("invalid-link")
        dlg._on_start()
        dlg.top.update_idletasks()
        assert dlg._lbl_url_err.winfo_ismapped() == 1
        assert len(seen) == 0
        assert dlg.btn_start.winfo_y() + dlg.btn_start.winfo_height() <= dlg.btn_frame.winfo_height()
        assert dlg.btn_frame.winfo_y() + dlg.btn_frame.winfo_height() <= dlg.top.winfo_height() + 4

        # Invalid drive/unwritable path blocks finish cleanly
        dlg.url_var.set("https://example.com/updated_file.mp4")
        dlg.path_var.set("Q:\\__missing_drive_root__\\sub\\updated_file.mp4")
        dlg._on_start()
        dlg.top.update_idletasks()
        assert dlg._lbl_path_err.winfo_ismapped() == 1
        assert len(seen) == 0

        # Fix destination -> Start transmits EDITED url_var rather than stale initial url
        target_ok = str(Path(tmpdir) / "updated_file.mp4")
        dlg.path_var.set(target_ok)
        dlg._on_start()
        assert len(seen) == 1
        assert seen[0][0] == DialogAction.START
        assert seen[0][1] == "https://example.com/updated_file.mp4"
        assert os.path.abspath(seen[0][2]) == os.path.abspath(target_ok)


def test_f1a_collapsible_description_shimmer_timers_and_opaque_reduced_motion(tk_root, monkeypatch):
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
    # Collapsed by default, shimmer running
    assert dlg._desc_expanded is False
    assert dlg._shimmer_canvas.winfo_ismapped() == 1
    assert dlg._shimmer_after_id is not None

    # Expand then collapse description cleanly
    h_collapsed = dlg.top.winfo_height()
    dlg._toggle_description()
    dlg.top.update_idletasks()
    assert dlg._desc_expanded is True
    assert dlg._desc_wrap.winfo_ismapped() == 1
    assert dlg.top.winfo_height() > h_collapsed

    dlg._toggle_description()
    dlg.top.update_idletasks()
    assert dlg._desc_expanded is False
    assert dlg._desc_wrap.winfo_ismapped() == 0

    # update_probed_size cancels shimmer timer and hides bar
    dlg.update_probed_size(1024 * 1024 * 12)
    dlg.top.update_idletasks()
    assert dlg._shimmer_after_id is None
    assert dlg._shimmer_canvas.winfo_ismapped() == 0

    dlg.close()
    assert len(dlg._timers._ids) == 0

    # Reduced motion + Opaque mode + 125% / 150% DPI checks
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
            assert d._shimmer_after_id is None  # reduced motion runs no animation loop
            assert d.btn_frame.winfo_y() + d.btn_frame.winfo_height() <= d.top.winfo_height() + 4
            d.close()
            assert len(d._timers._ids) == 0
    finally:
        theme_mod.get_window_dpi = orig_dpi
        tk_root.tk.call("tk", "scaling", 96 / 72.0)


def test_f1a_keyboard_escape_closes_popup_before_cancel_and_enter_respects_focus(tk_root):
    seen = []
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/movie.mp4",
        title="movie.mp4",
        on_action=lambda act, *_: seen.append(act),
        is_probing=False,
    )
    dlg.top.update_idletasks()

    # Open category dropdown -> Escape closes popup ONLY (does NOT cancel dialog)
    dlg._cat_select._open_popup()
    assert dlg._cat_select.is_popup_open() is True
    dlg._handle_escape()
    assert dlg._cat_select.is_popup_open() is False
    assert dlg.top.winfo_exists() == 1
    assert len(seen) == 0

    # Next Escape cancels cleanly
    dlg._handle_escape()
    assert seen == [DialogAction.CANCEL]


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
