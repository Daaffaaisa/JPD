import os
import tkinter as tk
from unittest.mock import patch

import pytest

from jpd_gui.app import JPDApp
from jpd_gui.dialogs import DeleteConfirmDialog, ExtensionInstallGuideDialog
from jpd_gui.i18n import tr
from jpd_scheduler.queue import TaskStatus


@pytest.fixture
def isolated_gui(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JPD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("JPD_DATA_DIR", str(cfg_dir))
    root = tk.Tk()
    root.geometry("1120x660+20+20")
    app = JPDApp(root, ipc_port=0)
    app.settings.data["confirm_on_delete"] = True
    root.update()
    yield root, app, tmp_path
    try:
        app.server.stop()
    except Exception:
        pass
    try:
        if getattr(app, "_ext_guide_dialog", None):
            app._ext_guide_dialog.close()
    except Exception:
        pass
    try:
        if getattr(app, "_options_dialog", None) and app._options_dialog.top.winfo_exists():
            app._options_dialog.top.destroy()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


def test_options_dialog_extension_guide_button_works_even_with_existing_downloads(isolated_gui):
    """Extension Install Guide must remain reachable from Settings even after the empty state disappears."""
    root, app, tmp_path = isolated_gui
    app.set_language("id")
    # Populate a download so the empty state link is no longer visible
    f1 = tmp_path / "sample.zip"
    f1.write_bytes(b"zip-bytes")
    tid = app.queue.add_task("https://example.com/sample.zip", str(f1))
    app.queue.get_task(tid).status = TaskStatus.COMPLETED
    app._tick_ui()
    root.update()

    dlg = app.open_options_dialog()
    root.update()
    assert hasattr(dlg, "btn_ext_guide")
    assert dlg.btn_ext_guide.cget("text") == tr("opt_btn_ext_guide")
    assert dlg.btn_ext_guide.winfo_ismapped()
    # Must sit cleanly inside OptionsDialog client bounds (no vertical clipping)
    opt_bot = dlg.top.winfo_rooty() + dlg.top.winfo_height()
    btn_bot = dlg.btn_ext_guide.winfo_rooty() + dlg.btn_ext_guide.winfo_height()
    assert btn_bot < dlg.footer.winfo_rooty() <= opt_bot

    # Clicking the Settings button opens ExtensionInstallGuideDialog parented to OptionsDialog
    dlg.btn_ext_guide.command()
    root.update()
    guide = getattr(app, "_ext_guide_dialog", None)
    assert isinstance(guide, ExtensionInstallGuideDialog)
    assert guide.top.winfo_exists()
    assert guide.parent is dlg.top
    assert guide._restore_parent_grab is True

    # Closing the guide returns cleanly to OptionsDialog without closing Settings
    guide.close()
    root.update()
    assert app._ext_guide_dialog is None
    assert dlg.top.winfo_exists()
    dlg.top.destroy()


def test_delete_confirm_dialog_list_only_vs_delete_file_from_disk(isolated_gui):
    """DeleteConfirmDialog defaults to list-only (file kept) and optionally deletes file(s) from disk."""
    root, app, tmp_path = isolated_gui
    app.set_language("en")

    f_keep = tmp_path / "keep_me.bin"
    f_keep.write_bytes(b"keep-content")
    f_del1 = tmp_path / "remove_me_1.bin"
    f_del1.write_bytes(b"del-content-1")
    f_del2 = tmp_path / "remove_me_2.bin"
    f_del2.write_bytes(b"del-content-2")

    t_keep = app.queue.add_task("https://example.com/keep_me.bin", str(f_keep))
    t_del1 = app.queue.add_task("https://example.com/remove_me_1.bin", str(f_del1))
    t_del2 = app.queue.add_task("https://example.com/remove_me_2.bin", str(f_del2))
    for tid in (t_keep, t_del1, t_del2):
        app.queue.get_task(tid).status = TaskStatus.COMPLETED
    app._tick_ui()
    root.update()

    # 1. Cancel keeps both task and file
    app.tree.selection_set(t_keep)
    root.after(40, lambda: app._last_delete_confirm_dialog._on_cancel())
    app.delete_selected()
    assert app.queue.get_task(t_keep) is not None
    assert f_keep.exists()

    # 2. Confirm with default (toggle OFF) removes from list ONLY and preserves file on disk
    def _confirm_list_only():
        dlg = app._last_delete_confirm_dialog
        assert isinstance(dlg, DeleteConfirmDialog)
        assert dlg.delete_files_var.get() is False
        assert dlg.sw_delete_files is not None
        assert dlg.btn_confirm.cget("text") == tr("confirm_delete_btn_list")
        dlg._on_confirm()

    root.after(40, _confirm_list_only)
    app.delete_selected()
    assert app.queue.get_task(t_keep) is None
    assert f_keep.exists(), "List-only removal must NOT delete the file on disk"

    # 3. Multi-select confirm with disk toggle ON removes BOTH tasks AND BOTH files from disk
    app.tree.selection_set([t_del1, t_del2])

    def _confirm_with_disk_delete():
        dlg = app._last_delete_confirm_dialog
        assert isinstance(dlg, DeleteConfirmDialog)
        assert dlg.existing_file_count == 2
        dlg._toggle_disk_switch()
        assert dlg.delete_files_var.get() is True
        assert dlg.btn_confirm.cget("text") == tr("confirm_delete_btn_disk_multi", count=2)
        dlg._on_confirm()

    root.after(40, _confirm_with_disk_delete)
    app.delete_selected()
    assert app.queue.get_task(t_del1) is None
    assert app.queue.get_task(t_del2) is None
    assert not f_del1.exists(), "Confirmed disk deletion must remove file 1"
    assert not f_del2.exists(), "Confirmed disk deletion must remove file 2"


def test_delete_confirm_dialog_when_no_file_exists_on_disk(isolated_gui):
    """When selected task has no file on disk, disk toggle is omitted and list-only note is shown."""
    root, app, tmp_path = isolated_gui
    app.set_language("id")
    missing_path = tmp_path / "never_saved.zip"
    tid = app.queue.add_task("https://example.com/never_saved.zip", str(missing_path))
    app._tick_ui()
    app.tree.selection_set(tid)

    def _check_and_confirm():
        dlg = app._last_delete_confirm_dialog
        assert isinstance(dlg, DeleteConfirmDialog)
        assert dlg.existing_file_count == 0
        assert dlg.sw_delete_files is None
        assert dlg.lbl_hint.cget("text") == tr("confirm_delete_disk_none")
        dlg._on_confirm()

    root.after(40, _check_and_confirm)
    app.delete_selected()
    assert app.queue.get_task(tid) is None
