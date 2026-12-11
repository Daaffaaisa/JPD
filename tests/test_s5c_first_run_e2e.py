"""S5 Bagian C: Clean first-run profile (empty temporary LOCALAPPDATA) E2E verification."""

from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import jpd_gui.settings as settings_mod
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import DownloadInfoDialog
from jpd_gui.i18n import tr
from jpd_gui.settings import SettingsManager, settings


def _pump(root: tk.Misc, ticks: int = 6) -> None:
    for _ in range(ticks):
        root.update_idletasks()
        root.update()


def test_s5c_first_run_clean_localappdata_profile(tmp_path: Path, monkeypatch):
    """Brand-new user with empty temporary LOCALAPPDATA and no settings.json:
    - No HKCU startup registry write
    - No clipboard monitor started
    - No confusing startup dialogs or corrupt-settings notice
    - Main window renders empty state + unobtrusive browser extension note with working docs link (ID & EN)
    - Category folders are created cleanly on demand (Open folder & New download)
    """
    fake_local = tmp_path / "LocalAppData"
    fake_legacy = tmp_path / "EmptyLegacy"
    fake_downloads = tmp_path / "UserDownloads"
    fake_local.mkdir(parents=True, exist_ok=True)
    fake_legacy.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("LOCALAPPDATA", str(fake_local))
    # Remove isolated-boot override inside SettingsManager(legacy_dir=...) so real LOCALAPPDATA path is used
    startup_spy = MagicMock(return_value=True)
    monkeypatch.setattr(settings_mod, "set_windows_startup", startup_spy)
    if settings_mod.winreg is not None:
        winreg_set_spy = MagicMock(side_effect=AssertionError("First run must NOT write HKCU Run registry"))
        monkeypatch.setattr(settings_mod.winreg, "SetValueEx", winreg_set_spy)

    # Fresh SettingsManager pointed at temporary LOCALAPPDATA (explicit non-existing settings.json)
    expected_app_dir = Path(settings_mod.get_default_app_data_dir())
    assert expected_app_dir == (fake_local / "JustPressDownload").resolve()
    fresh_cfg = expected_app_dir / "settings.json"
    assert not fresh_cfg.exists()

    fresh_sm = SettingsManager(config_path=str(fresh_cfg), legacy_dir=str(fake_legacy))
    assert not fresh_cfg.exists(), "Read-only first-run load should not invent corrupt files"
    assert fresh_sm.last_corrupt_backup is None
    assert fresh_sm.consume_corrupt_notice() is None
    assert fresh_sm.get_autorun_startup() is False
    assert fresh_sm.get_monitor_clipboard() is False
    assert fresh_sm.get_start_minimized() is False
    assert startup_spy.call_count == 0

    # Swap global singleton state to this fresh clean profile for JPDApp boot
    orig_data = dict(settings.data)
    orig_cfg = settings.config_path
    orig_corrupt = settings._pending_corrupt_notice
    orig_expanduser = os.path.expanduser

    def _fake_expanduser(p: str) -> str:
        if p == "~" or p.startswith("~/") or p.startswith("~\\"):
            return str(tmp_path / "FakeHome") + p[1:]
        return orig_expanduser(p)

    monkeypatch.setattr(os.path, "expanduser", _fake_expanduser)
    settings.config_path = str(fresh_cfg)
    settings.data.clear()
    settings.data.update(fresh_sm.data)
    settings.data["reduced_motion"] = True
    settings._pending_corrupt_notice = None

    msgbox_spy = MagicMock(side_effect=AssertionError("First run must NOT pop messagebox dialogs"))
    monkeypatch.setattr("tkinter.messagebox.showinfo", msgbox_spy)
    monkeypatch.setattr("tkinter.messagebox.showwarning", msgbox_spy)
    monkeypatch.setattr("tkinter.messagebox.showerror", msgbox_spy)
    monkeypatch.setattr("tkinter.messagebox.askyesno", msgbox_spy)

    opened_paths: list[str] = []
    monkeypatch.setattr(os, "startfile", lambda p: opened_paths.append(str(p)))

    root = tk.Tk()
    app = None
    try:
        app = JPDApp(root, ipc_port=0)
        _pump(root, 8)

        # 1. No startup registry write, no clipboard watcher, no confusing modal dialogs
        assert startup_spy.call_count == 0
        assert app._clipboard_after_id is None
        toplevels = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert toplevels == [], f"Unexpected startup dialogs: {toplevels}"
        assert app.lbl_settings_notice.cget("text") == ""

        # 2. Main window is visible and empty with empty-state card + unobtrusive extension note (ID default)
        assert root.state() != "withdrawn"
        assert len(app.queue.list_tasks()) == 0
        vp = app.tree.viewport
        empty_texts_id = [
            vp.itemcget(cid, "text")
            for cid in vp.find_withtag("empty_state")
            if vp.type(cid) == "text"
        ]
        assert tr("empty_title", lang="id") in empty_texts_id
        assert tr("empty_btn", lang="id") in empty_texts_id
        assert tr("empty_ext_note", lang="id") in empty_texts_id
        assert tr("empty_ext_link", lang="id") in empty_texts_id
        assert app.tree._empty_ext_link_bounds is not None

        # Verify note sits cleanly below empty card without overlap
        lx1, ly1, lx2, ly2 = app.tree._empty_ext_link_bounds
        bx1, by1, bx2, by2 = app.tree._empty_btn_bounds
        assert ly1 > by2, f"Extension note ({ly1}) overlaps empty-state button ({by2})"
        assert ly2 <= vp.winfo_height()

        # 3. Clicking the extension docs link opens the in-app Liquid Glass popup guide cleanly
        click_x = (lx1 + lx2) // 2
        click_y = (ly1 + ly2) // 2
        vp.event_generate("<Button-1>", x=click_x, y=click_y)
        _pump(root, 4)
        assert opened_paths == [], "Clicking link must open in-app popup, not external .md immediately"
        guide_dlg = getattr(app, "_ext_guide_dialog", None)
        assert guide_dlg is not None and guide_dlg.top.winfo_exists()
        assert guide_dlg.lbl_title.cget("text") == tr("ext_guide_title", lang="id")
        assert guide_dlg.current_copy_url() == "chrome://extensions"
        assert guide_dlg.lbl_step_title.cget("text") == tr("ext_guide_c_s1_title", lang="id")
        # Clicking link again reuses the existing popup (singleton)
        vp.event_generate("<Button-1>", x=click_x, y=click_y)
        _pump(root, 2)
        assert getattr(app, "_ext_guide_dialog", None) is guide_dlg
        # Optional 'Full guide' button inside popup opens docs/EXTENSION_INSTALL.md
        guide_dlg._handle_open_docs()
        assert len(opened_paths) == 1
        assert opened_paths[0].endswith(os.path.join("docs", "EXTENSION_INSTALL.md"))
        assert os.path.isfile(opened_paths[0])
        # Switching language while popup is open updates popup text live, then Esc closes cleanly
        app.set_language("en")
        _pump(root, 4)
        assert guide_dlg.lbl_title.cget("text") == tr("ext_guide_title", lang="en")
        guide_dlg.top.event_generate("<Escape>")
        _pump(root, 3)
        assert not guide_dlg.top.winfo_exists()
        assert getattr(app, "_ext_guide_dialog", None) is None

        # 4. Empty state + extension note also updated cleanly to EN
        empty_texts_en = [
            vp.itemcget(cid, "text")
            for cid in vp.find_withtag("empty_state")
            if vp.type(cid) == "text"
        ]
        assert tr("empty_title", lang="en") in empty_texts_en
        assert tr("empty_ext_note", lang="en") in empty_texts_en
        assert tr("empty_ext_link", lang="en") in empty_texts_en

        # 5. Category folders are created on demand (not required pre-existing)
        gen_dir = Path(settings.get_category_path("General"))
        vid_dir = Path(settings.get_category_path("Video"))
        assert not gen_dir.exists()
        assert not vid_dir.exists()

        # Clicking Open folder creates General folder on demand
        app.open_selected_folder()
        assert gen_dir.is_dir()
        assert str(gen_dir) in opened_paths

        # Confirming a new download in Video creates Video folder on demand
        dlg = DownloadInfoDialog(
            root,
            url="https://example.com/clip.mp4",
            title="clip.mp4",
            category="Video",
            default_folder=str(vid_dir),
            probed_size=2048,
            is_probing=False,
        )
        _pump(root, 4)
        dlg._on_later()
        _pump(root, 4)
        assert vid_dir.is_dir()

        # 6. Once a download is added, empty state + extension note disappear cleanly
        app.queue.add_task(url="https://example.com/clip.mp4", output_path=str(vid_dir / "clip.mp4"))
        app._tick_ui()
        _pump(root, 4)
        assert vp.find_withtag("empty_state") == ()
        assert app.tree._empty_ext_link_bounds is None
    finally:
        if app is not None:
            app._shutting_down = True
            if getattr(app, "server", None):
                app.server.stop()
        try:
            root.destroy()
        except Exception:
            pass
        settings.config_path = orig_cfg
        settings._pending_corrupt_notice = orig_corrupt
        settings.data.clear()
        settings.data.update(orig_data)
