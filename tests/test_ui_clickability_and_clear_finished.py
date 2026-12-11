import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time
import tkinter as tk
from unittest.mock import patch

import pytest

from jpd_gui import app as app_mod
from jpd_gui.app import JPDApp, SIDEBAR_WIDTH_COMPACT, SIDEBAR_WIDTH_EXPANDED
from jpd_gui.i18n import tr
from jpd_gui.settings import settings
from jpd_scheduler.queue import DownloadQueue, TaskStatus


def _pump(root: tk.Tk, sec: float):
    end = time.perf_counter() + sec
    while time.perf_counter() < end:
        root.update()
        time.sleep(0.01)


def _real_click(root: tk.Tk, widget: tk.Widget, rx: int | None = None, ry: int | None = None, button: int = 1):
    """Dispatches a mouse click at widget screen coordinates ONLY if winfo_containing resolves to widget."""
    root.update_idletasks()
    cx = widget.winfo_rootx() + (widget.winfo_width() // 2 if rx is None else rx)
    cy = widget.winfo_rooty() + (widget.winfo_height() // 2 if ry is None else ry)
    hit = root.winfo_containing(cx, cy)
    assert hit is widget, f"Expected {widget!r} at ({cx},{cy}), but hit {hit!r}"
    lx = cx - widget.winfo_rootx()
    ly = cy - widget.winfo_rooty()
    if button == 3:
        widget.event_generate("<ButtonPress-3>", x=lx, y=ly, rootx=cx, rooty=cy)
        widget.event_generate("<ButtonRelease-3>", x=lx, y=ly, rootx=cx, rooty=cy)
    else:
        widget.event_generate("<Enter>", x=lx, y=ly)
        widget.event_generate("<ButtonPress-1>", x=lx, y=ly, rootx=cx, rooty=cy)
        widget.event_generate("<ButtonRelease-1>", x=lx, y=ly, rootx=cx, rooty=cy)
        if widget.winfo_exists():
            widget.event_generate("<Leave>", x=-10, y=-10)
    root.update()


def _perform_win32_sc_size_drag(root: tk.Tk, app: JPDApp | None = None):
    try:
        root.deiconify()
        root.lift()
        root.focus_force()
        root.update()
    except Exception:
        pass
    user32 = ctypes.WinDLL("user32", use_last_error=False)
    hwnd = int(root.wm_frame(), 16) if (root.wm_frame() and root.wm_frame() != "0x0") else user32.GetParent(root.winfo_id())
    rect0 = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect0))
    nc_dx = (rect0.right - rect0.left) - root.winfo_width()
    nc_dy = (rect0.bottom - rect0.top) - root.winfo_height()

    def _worker():
        time.sleep(0.06)
        user32.PostMessageW(hwnd, 0x0112, 0xF008, 0)  # WM_SYSCOMMAND SC_SIZE bottom-right
        time.sleep(0.06)
        for cw, ch in ((920, 560), (1120, 680)):
            user32.SetWindowPos(hwnd, 0, 0, 0, cw + nc_dx, ch + nc_dy, 0x0016)
            time.sleep(0.03)
        user32.PostMessageW(hwnd, 0x0100, 0x0D, 0)  # VK_RETURN ends modal size loop

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    _pump(root, 0.45)
    th.join(timeout=2.0)
    # Wait via monotonic deadline (up to 1.5s) for Win32 SC_SIZE / DWM settle timer to finish cleanly
    settle_deadline = time.monotonic() + 1.5
    while time.monotonic() < settle_deadline:
        root.update()
        if app is None or (not app._in_native_sizemove and not app._resize_overlay.active):
            break
        time.sleep(0.015)


@pytest.fixture
def real_mode_app(monkeypatch):
    """Creates an isolated JPDApp running WITH normal GUI animations enabled (PYTEST_CURRENT_TEST unset)."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(DownloadQueue, "load_from_file", lambda self, *a, **kw: None)
    monkeypatch.setattr(DownloadQueue, "save_to_file", lambda self, *a, **kw: None)

    from jpd_core.updater import APP_VERSION

    orig_lang = settings.get_language()
    orig_confirm = settings.get_confirm_on_delete()
    orig_reduced = settings.data.get("reduced_motion", False)
    orig_ext_guide = settings.data.get("show_extension_guide_on_startup", True)
    orig_last_seen = settings.data.get("last_seen_version", "")
    orig_auto_upd = settings.data.get("auto_update_enabled", True)
    settings.data["reduced_motion"] = False
    settings.data["show_extension_guide_on_startup"] = False
    settings.data["last_seen_version"] = APP_VERSION
    settings.data["auto_update_enabled"] = False

    errors: list[tuple[str, str]] = []
    root = tk.Tk()
    root.geometry("1120x680+30+30")
    root.report_callback_exception = lambda et, ev, _tb: errors.append((et.__name__, str(ev)))
    app = JPDApp(root)
    app.set_language("en")
    _pump(root, 0.35)

    yield root, app, errors

    settings.set_language(orig_lang)
    settings.set_confirm_on_delete(orig_confirm)
    settings.data["reduced_motion"] = orig_reduced
    settings.data["show_extension_guide_on_startup"] = orig_ext_guide
    settings.data["last_seen_version"] = orig_last_seen
    settings.data["auto_update_enabled"] = orig_auto_upd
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


@pytest.mark.parametrize(
    "lifecycle_state",
    [
        "fresh",
        pytest.param(
            "after_drag",
            marks=[
                pytest.mark.desktop_focus,
                pytest.mark.skipif(sys.platform != "win32", reason="Win32 SC_SIZE drag required"),
            ],
        ),
        "after_max_restore",
    ],
)
def test_real_clicks_hamburger_and_all_main_controls(real_mode_app, monkeypatch, tmp_path, lifecycle_state):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert "PYTEST_CURRENT_TEST" not in os.environ
    root, app, errors = real_mode_app

    # Seed tasks across statuses and categories
    f_done = tmp_path / "archive.zip"
    f_done.write_bytes(b"zip-bytes")
    t_dl = app.queue.add_task("https://cdn.example.org/movie.mp4", str(tmp_path / "movie.mp4"))
    t_fail = app.queue.add_task("https://cdn.example.org/broken.iso", str(tmp_path / "broken.iso"))
    t_ok = app.queue.add_task("https://cdn.example.org/archive.zip", str(f_done))
    app.queue.get_task(t_dl).status = TaskStatus.DOWNLOADING
    app.queue.get_task(t_fail).status = TaskStatus.FAILED
    app.queue.get_task(t_ok).status = TaskStatus.COMPLETED
    app._tick_ui()
    _pump(root, 0.1)

    if lifecycle_state == "after_drag":
        _perform_win32_sc_size_drag(root, app=app)
    elif lifecycle_state == "after_max_restore":
        root.state("zoomed")
        _pump(root, 0.35)
        root.state("normal")
        _pump(root, 0.35)

    assert not app._resize_overlay.active
    assert not app._resize_overlay.canvas.winfo_ismapped()
    assert not app._transition_overlay.active
    assert not app._transition_overlay.canvas.winfo_ismapped()

    # 1. Hamburger left click (expanded -> compact -> expanded) with real transition overlay active
    app.btn_hamburger.event_generate("<Enter>", x=12, y=11)
    assert app.btn_hamburger.tooltip_obj.id_after is not None
    _real_click(root, app.btn_hamburger)
    assert app.btn_hamburger.tooltip_obj.id_after is None
    _pump(root, 0.06)
    assert app._transition_overlay.active is True, "Animated transition overlay must activate on real hamburger click"
    _pump(root, 0.42)
    assert app.btn_hamburger.tooltip_obj.tip_window is None
    assert app.sidebar_compact is True
    assert app.sidebar_frame.winfo_width() == SIDEBAR_WIDTH_COMPACT
    assert not app._transition_overlay.active
    assert not app._transition_overlay.canvas.winfo_ismapped()

    _real_click(root, app.btn_hamburger)
    _pump(root, 0.06)
    assert app._transition_overlay.active is True
    _pump(root, 0.42)
    assert app.sidebar_compact is False
    assert app.sidebar_frame.winfo_width() == SIDEBAR_WIDTH_EXPANDED
    assert not app._transition_overlay.active

    # 2. Hamburger right click opens menubar
    pop_calls = []
    with patch.object(app.menubar, "tk_popup", side_effect=lambda *a, **kw: pop_calls.append(a)):
        _real_click(root, app.btn_hamburger, button=3)
    assert len(pop_calls) == 1

    # 3. All sidebar nav & category items clickable
    for key, expected_title in (
        ("in_progress", tr("nav_in_progress", lang="en")),
        ("finished", tr("nav_finished", lang="en")),
        ("failed", tr("nav_failed", lang="en")),
        ("video", tr("cat_video", lang="en")),
        ("music", tr("cat_music", lang="en")),
        ("pictures", tr("cat_pictures", lang="en")),
        ("programs", tr("cat_programs", lang="en")),
        ("documents", tr("cat_documents", lang="en")),
        ("compressed", tr("cat_compressed", lang="en")),
        ("all", tr("nav_all", lang="en")),
    ):
        item = app.sidebar_items[key]
        if item.winfo_rooty() + item.winfo_height() > app.nav_scroller.canvas.winfo_rooty() + app.nav_scroller.canvas.winfo_height():
            app.nav_scroller.canvas.yview_moveto(1.0)
            root.update()
        else:
            app.nav_scroller.canvas.yview_moveto(0.0)
            root.update()
        _real_click(root, item)
        assert app.active_category_filter == key
        assert app.lbl_page_title.cget("text") == expected_title

    # 4. Header Settings button opens OptionsDialog
    wins_before = set(root.winfo_children())
    _real_click(root, app.btn_opts)
    _pump(root, 0.15)
    new_wins = [w for w in root.winfo_children() if w not in wins_before]
    assert len(new_wins) == 1
    for w in new_wins:
        w.destroy()
    root.update()

    # 5. Header + Add URL opens URL dialog (force empty clipboard branch)
    with patch.object(root, "clipboard_get", side_effect=tk.TclError("empty")):
        wins_before = set(root.winfo_children())
        _real_click(root, app.btn_add)
        _pump(root, 0.15)
        new_wins = [w for w in root.winfo_children() if w not in wins_before]
        assert len(new_wins) == 1
        for w in new_wins:
            w.destroy()
        root.update()

    # 6. Search input focus & query filtering
    _real_click(root, app.search_entry)
    app.search_var.set("movie")
    root.update()
    assert app.tree.get_children("") == (t_dl,)
    app.search_entry_capsule.clear()
    app.search_entry.delete(0, tk.END)
    app.search_var.set(app.search_entry_capsule.placeholder)
    app._on_search_query_changed("")
    root.update()
    assert len(app.tree.get_children("")) == 3

    # 7. Storage Open folder button
    with patch("os.startfile") as mock_start:
        _real_click(root, app.storage_card.btn_open)
        assert mock_start.called

    # 8. Click Downloading row -> wait for Details dock_sync transition -> Pause -> flips to Resume
    dl_idx = app.tree.get_children("").index(t_dl)
    row_y = dl_idx * app.tree.row_height + app.tree.row_height // 2
    _real_click(root, app.tree.viewport, rx=100, ry=row_y)
    assert app.tree.selection() == (t_dl,)
    _pump(root, 0.28)
    t_wait = time.perf_counter() + 0.6
    while time.perf_counter() < t_wait and (app._details_slide_after_id is not None or app._details_overlay.active):
        root.update()
        time.sleep(0.01)
    root.update()
    assert app.btn_toggle_pause_resume.cget("text") == "Pause"
    assert app.btn_toggle_pause_resume.cget("state") == "normal"

    _real_click(root, app.btn_toggle_pause_resume)
    assert app.queue.get_task(t_dl).status == TaskStatus.PAUSED
    assert app.btn_toggle_pause_resume.cget("text") == "Resume"

    # On narrow virtual displays (< 1040px, e.g. 1024x768 CI runner), Details opens in overlay mode over
    # the table's right edge (covering the Retry pill). Close the overlay before clicking the Retry pill.
    det_panel = getattr(app, "details_panel", None)
    if det_panel is not None and getattr(det_panel, "overlay_mode", False) and getattr(det_panel, "cur_width", 0) > 0:
        _real_click(root, app.tree.viewport, rx=100, ry=row_y)
        _pump(root, 0.28)
        t_wait_ov = time.perf_counter() + 0.6
        while time.perf_counter() < t_wait_ov and (app._details_slide_after_id is not None or app._details_overlay.active):
            root.update()
            time.sleep(0.01)
        root.update()

    # 9. Retry pill on Failed row
    app._tick_ui()
    _pump(root, 0.08)
    rx1, ry1, rx2, ry2 = app.tree._retry_bounds[t_fail]
    with patch.object(app, "resume_task_by_id") as mock_resume:
        app.tree.on_retry_click = mock_resume
        _real_click(root, app.tree.viewport, rx=(rx1 + rx2) // 2, ry=(ry1 + ry2) // 2)
        mock_resume.assert_called_once_with(t_fail)

    # 10. Remove selected row (Paused) cleanly without prompt (wait for Details close slide)
    settings.set_confirm_on_delete(False)
    _real_click(root, app.tree.viewport, rx=100, ry=row_y)
    _real_click(root, app.btn_delete)
    assert app.queue.get_task(t_dl) is None
    _pump(root, 0.28)
    t_wait_close = time.perf_counter() + 0.6
    while time.perf_counter() < t_wait_close and (app._details_slide_after_id is not None or app._details_overlay.active):
        root.update()
        time.sleep(0.01)
    root.update()

    # 11. Clear finished button works cleanly with NO row selection and preserves file on disk
    _real_click(root, app.tree.viewport, rx=100, ry=app.tree.viewport.winfo_height() - 10)
    assert app.tree.selection() == ()
    assert app.btn_clean.cget("text") == "Clear finished (1)"
    assert app.btn_clean.cget("state") == "normal"
    _real_click(root, app.btn_clean)
    assert app.queue.get_task(t_ok) is None
    assert app.btn_clean.cget("text") == "Clear finished (0)"
    assert app.btn_clean.cget("state") == "disabled"
    assert f_done.exists()
    assert not errors, f"Unexpected Tk callback errors in {lifecycle_state}: {errors}"


@pytest.mark.unit_stub
def test_clear_finished_comprehensive_contract(real_mode_app, monkeypatch, tmp_path):
    """E2E pair: test_e2e_add_url_new_download_start_to_complete."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    assert "PYTEST_CURRENT_TEST" not in os.environ
    root, app, errors = real_mode_app
    settings.set_confirm_on_delete(True)

    # Case 3: 0 Completed tasks -> disabled with (0), click does nothing
    t_dl = app.queue.add_task("https://cdn.example.org/a.bin", str(tmp_path / "a.bin"))
    t_fail = app.queue.add_task("https://cdn.example.org/b.iso", str(tmp_path / "b.iso"))
    t_paused = app.queue.add_task("https://cdn.example.org/c.tar", str(tmp_path / "c.tar"))
    app.queue.get_task(t_dl).status = TaskStatus.DOWNLOADING
    app.queue.get_task(t_fail).status = TaskStatus.FAILED
    app.queue.get_task(t_paused).status = TaskStatus.PAUSED
    app._tick_ui()
    _pump(root, 0.08)
    assert app.btn_clean.cget("state") == "disabled"
    assert app.btn_clean.cget("text") == "Clear finished (0)"
    assert app.btn_clean.tooltip_obj.text == "Remove all finished downloads from the list"

    # Case 4: Task completes -> without clicking a row, button becomes enabled & shows Clear finished (1)
    done1 = tmp_path / "one.zip"
    done1.write_bytes(b"payload-1")
    t_one = app.queue.get_task(t_dl)
    t_one.output_path = str(done1)
    t_one.status = TaskStatus.COMPLETED
    t_one.total_bytes = 9
    t_one.bytes_downloaded = 9
    with patch.object(app_mod, "DownloadCompleteDialog", return_value=None):
        app._on_download_complete(t_one, None)
        _pump(root, 0.08)
    assert app.btn_clean.cget("state") == "normal"
    assert app.btn_clean.cget("text") == "Clear finished (1)"

    # Case 1 & 2: Enabled with NO selection, and stays enabled when Failed or Paused is selected
    assert app.tree.selection() == ()
    app.tree.selection_set(t_fail)
    root.update()
    assert app.btn_clean.cget("state") == "normal"
    app.tree.selection_set(t_paused)
    root.update()
    assert app.btn_clean.cget("state") == "normal"
    app.tree.selection_clear()
    root.update()
    assert app.btn_clean.cget("state") == "normal"

    # Hover preservation across 1s _tick_ui cadence
    app.btn_clean.event_generate("<Enter>", x=10, y=10)
    _pump(root, 1.15)
    assert app.btn_clean._glow_alpha > 0.5

    # Case 7: N == 1 clears immediately WITHOUT confirmation dialog, leaving disk file untouched
    with patch.object(app_mod.messagebox, "askyesno") as mock_ask:
        _real_click(root, app.btn_clean)
        mock_ask.assert_not_called()
    assert app.queue.get_task(t_dl) is None
    assert done1.exists()
    # Case 5: after clearing, button disables & resets to (0)
    assert app.btn_clean.cget("state") == "disabled"
    assert app.btn_clean.cget("text") == "Clear finished (0)"

    # Case 6 & 8: N > 1 shows confirmation; Cancel preserves all; Confirm clears only entries & keeps files
    done_files = []
    done_ids = []
    for idx in range(3):
        fp = tmp_path / f"done_{idx}.zip"
        fp.write_bytes(b"ok")
        done_files.append(fp)
        tid = app.queue.add_task(f"https://cdn.example.org/done_{idx}.zip", str(fp))
        app.queue.get_task(tid).status = TaskStatus.COMPLETED
        done_ids.append(tid)
    app._tick_ui()
    _pump(root, 0.08)
    assert app.btn_clean.cget("text") == "Clear finished (3)"
    assert app.btn_clean.cget("state") == "normal"

    with patch.object(app_mod.messagebox, "askyesno", return_value=False) as mock_ask:
        _real_click(root, app.btn_clean)
        assert mock_ask.call_count == 1
        title_arg, msg_arg = mock_ask.call_args[0]
        assert "3" in msg_arg and "will not be deleted" in msg_arg
    for tid in done_ids:
        assert app.queue.get_task(tid) is not None
    assert app.btn_clean.cget("text") == "Clear finished (3)"

    with patch.object(app_mod.messagebox, "askyesno", return_value=True) as mock_ask:
        _real_click(root, app.btn_clean)
        assert mock_ask.call_count == 1
    for tid, fp in zip(done_ids, done_files):
        assert app.queue.get_task(tid) is None
        assert fp.exists(), f"Completed file on disk must never be deleted: {fp}"
    assert app.queue.get_task(t_fail) is not None
    assert app.btn_clean.cget("text") == "Clear finished (0)"
    assert app.btn_clean.cget("state") == "disabled"

    # Language switch & 840x500 width fit check in both EN and ID
    done_many = tmp_path / "extra.zip"
    done_many.write_bytes(b"ok")
    for idx in range(18):
        tid = app.queue.add_task(f"https://cdn.example.org/ex_{idx}.zip", str(done_many))
        app.queue.get_task(tid).status = TaskStatus.COMPLETED
    app._tick_ui()
    root.geometry("840x500+30+30")
    _pump(root, 0.35)
    assert not app._resize_overlay.active
    for lang, expected_prefix, expected_tip in (
        ("en", "Clear finished (18)", "Remove all finished downloads from the list"),
        ("id", "Bersihkan selesai (18)", "Hapus semua unduhan yang selesai dari daftar"),
    ):
        app.set_language(lang)
        root.update()
        assert app.btn_clean.cget("text") == expected_prefix
        assert app.btn_clean.tooltip_obj.text == expected_tip
        assert app.btn_clean.winfo_x() + app.btn_clean.winfo_width() <= app.contextual_bar.winfo_width()

    # Confirmation disabled setting skips popup even when N > 1
    settings.set_confirm_on_delete(False)
    with patch.object(app_mod.messagebox, "askyesno") as mock_ask:
        _real_click(root, app.btn_clean)
        mock_ask.assert_not_called()
    assert app.btn_clean.cget("text") == "Bersihkan selesai (0)"
    app.set_language("en")
    root.update()
    assert app.btn_clean.cget("text") == "Clear finished (0)"
    assert app.btn_clean.cget("state") == "disabled"
    assert done_many.exists()
    assert not errors
