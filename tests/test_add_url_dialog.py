"""Stage F-1 Add URL manual dialog verification tests."""

import ctypes
import sys
import time
import tkinter as tk
import pytest

import idm_gui.theme as theme_mod
from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import AddUrlDialog
from idm_gui.settings import settings
from idm_gui.theme import THEME
from idm_scheduler.queue import DownloadQueue


def _pump(root: tk.Misc, sec: float = 0.08):
    end = time.perf_counter() + sec
    while time.perf_counter() < end:
        try:
            root.update()
        except Exception:
            break
        time.sleep(0.01)


def _send_key(top: tk.Misc, keysym: str, root: tk.Misc):
    target = top
    try:
        cur = top.focus_get()
        if cur is not None:
            target = cur
    except Exception:
        pass
    target.event_generate(keysym)
    root.update()


def _real_click(root: tk.Misc, widget: tk.Widget):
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


@pytest.fixture
def visible_app(monkeypatch):
    monkeypatch.setattr(DownloadQueue, "load_from_file", lambda self, *a, **kw: None)
    monkeypatch.setattr(DownloadQueue, "save_to_file", lambda self, *a, **kw: None)
    orig_lang = settings.get_language()
    root = tk.Tk()
    root.geometry("920x620+90+70")
    root.deiconify()
    app = IDMGUIApp(root)
    app.set_language("en")
    _pump(root, 0.14)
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


@pytest.mark.unit_stub
def test_add_url_dialog_focus_tab_enter_esc_and_validation(visible_app):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_add_url_new_download_start_to_complete."""
    root, app = visible_app
    submitted = []

    dlg = AddUrlDialog(parent=root, on_submit=lambda u: submitted.append(u))
    _pump(root, 0.10)

    # Initial focus starts on URL field with modal grab and centered over parent
    assert dlg.top.focus_get() is dlg.url_entry
    assert dlg.top.grab_current() is dlg.top
    px = root.winfo_rootx() + root.winfo_width() // 2
    py = root.winfo_rooty() + root.winfo_height() // 2
    dx = dlg.top.winfo_rootx() + dlg.top.winfo_width() // 2
    dy = dlg.top.winfo_rooty() + dlg.top.winfo_height() // 2
    assert abs(dx - px) <= 60
    assert abs(dy - py) <= 60

    # Tab / Shift-Tab sequence: url_entry -> btn_cancel -> btn_ok
    expected = [dlg.url_entry, dlg.btn_cancel, dlg.btn_ok]
    seen_tab = [dlg.top.focus_get()]
    for _ in range(2):
        _send_key(dlg.top, "<Tab>", root)
        seen_tab.append(dlg.top.focus_get())
    assert seen_tab == expected

    _send_key(dlg.top, "<Shift-Tab>", root)
    assert dlg.top.focus_get() is dlg.btn_cancel
    _send_key(dlg.top, "<Shift-Tab>", root)
    assert dlg.top.focus_get() is dlg.url_entry

    # Empty Enter triggers inline error without closing or clipping footer
    _send_key(dlg.top, "<Return>", root)
    dlg.top.update_idletasks()
    assert dlg.lbl_error.winfo_ismapped() == 1
    assert submitted == []
    assert dlg.btn_frame.winfo_y() + dlg.btn_frame.winfo_height() <= dlg.top.winfo_height() + 4

    # Invalid URL shows format error without closing
    dlg.url_var.set("ftp://bad-scheme.org/a.zip")
    _send_key(dlg.top, "<Return>", root)
    dlg.top.update_idletasks()
    assert dlg.lbl_error.winfo_ismapped() == 1
    assert submitted == []

    # Valid URL + Enter submits cleanly and cancels all timers
    dlg.url_var.set("https://example.com/manual_pkg.zip")
    _send_key(dlg.top, "<Return>", root)
    assert submitted == ["https://example.com/manual_pkg.zip"]
    assert len(dlg._timers._ids) == 0

    # Esc cancels without submitting
    submitted.clear()
    dlg2 = AddUrlDialog(parent=root, on_submit=lambda u: submitted.append(u))
    _pump(root, 0.08)
    _send_key(dlg2.top, "<Escape>", root)
    assert submitted == []
    assert len(dlg2._timers._ids) == 0


@pytest.mark.unit_stub
def test_add_url_dialog_real_click_clipboard_and_modes(visible_app, monkeypatch):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_add_url_new_download_start_to_complete."""
    root, app = visible_app
    seen_urls = []
    monkeypatch.setattr(app, "_show_download_info_for_url", lambda u: seen_urls.append(u))

    # Clipboard empty -> opens AddUrlDialog; real click Download submits valid URL
    monkeypatch.setattr(app.root, "clipboard_get", lambda: "")
    app.open_add_url_dialog()
    _pump(root, 0.10)
    dlg = app._add_url_dialog
    assert dlg is not None and dlg.top.winfo_exists()
    dlg.url_var.set("https://cdn.example.org/file_ok.mp4")
    _real_click(root, dlg.btn_ok)
    assert seen_urls == ["https://cdn.example.org/file_ok.mp4"]

    # Opaque + DPI scaling (100/125/150%) + ID/EN
    orig_dpi = theme_mod.get_window_dpi
    monkeypatch.setenv("OPAQUE_MODE", "1")
    try:
        for dpi_val in (96, 120, 144):
            theme_mod.get_window_dpi = lambda window=None, _d=dpi_val: _d
            root.tk.call("tk", "scaling", dpi_val / 72.0)
            for lang in ("en", "id"):
                settings.set_language(lang)
                d = AddUrlDialog(parent=root, on_submit=lambda *_: None)
                d.top.update_idletasks()
                assert d.top.cget("bg") == THEME["surface"]
                assert d.btn_frame.winfo_y() + d.btn_frame.winfo_height() <= d.top.winfo_height() + 4
                if sys.platform == "win32":
                    d.top.update()
                    assert getattr(d.top, "_dark_titlebar_applied", False) is True
                d.close()
                assert len(d._timers._ids) == 0
    finally:
        theme_mod.get_window_dpi = orig_dpi
        root.tk.call("tk", "scaling", 96 / 72.0)


@pytest.mark.unit_stub
def test_add_url_dialog_rejects_internal_whitespace_and_initial_invalid(visible_app):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_add_url_new_download_start_to_complete."""
    from idm_gui.dialogs import AddUrlDialog
    from idm_gui.settings import settings

    root, _app = visible_app
    settings.set_language("en")
    submitted = []
    dlg = AddUrlDialog(
        parent=root,
        on_submit=lambda u: submitted.append(u),
        initial_url="https://example.com/my file.mp4",
    )
    root.update()
    try:
        assert dlg._url_box._has_error is True
        assert dlg.lbl_error.winfo_ismapped() == 1
        dlg._on_ok()
        assert submitted == []
        assert dlg.top.winfo_exists() == 1

        # Valid pasted URL with outer whitespace should clear error and submit trimmed URL
        dlg.url_var.set("  https://example.com/clean_file.mp4  ")
        root.update()
        assert dlg._url_box._has_error is False
        assert dlg.lbl_error.winfo_ismapped() == 0
        dlg._on_ok()
        assert submitted == ["https://example.com/clean_file.mp4"]
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()
        settings.set_language("id")
