import os
import pytest
import tkinter as tk
from unittest.mock import MagicMock
from idm_gui.dialogs import DownloadCompleteDialog, OptionsDialog
from idm_gui.dialog_widgets import modal_surface_palette
from idm_gui.i18n import settings
from idm_gui.theme import THEME


@pytest.fixture(scope="module")
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()


@pytest.mark.unit_stub
def test_download_complete_dialog_modern_ui(tk_root):
    """E2E pair: test_e2e_setting_show_complete_dialog."""
    settings.set_language("id")
    dlg = DownloadCompleteDialog(
        parent=tk_root,
        title="Sample_Video_4K.mp4",
        output_path="C:/Downloads/Sample_Video_4K.mp4",
        total_bytes=1024 * 1024 * 150,
    )

    assert dlg.top is not None
    assert dlg.top.cget("bg") == modal_surface_palette()["modal"]
    assert hasattr(dlg, "btn_open")
    assert hasattr(dlg, "btn_folder")
    assert hasattr(dlg, "btn_done")

    # Verify buttons have rounded modern callbacks and localized labels
    assert dlg.btn_open.cget("text") == "Buka berkas"
    assert dlg.btn_folder.cget("text") == "Buka folder"
    assert dlg.btn_done.cget("text") == "Selesai"

    dlg.close()


def test_options_dialog_theme_tokens_and_notebook(tk_root):
    from idm_gui.dialog_widgets import GlassSegmentedTabButton, GlassSegmentedSelector
    from idm_gui.i18n import CATEGORY_KEYS

    dlg = OptionsDialog(parent=tk_root)
    try:
        assert dlg.top is not None
        assert dlg.top.cget("bg") == modal_surface_palette()["modal"]
        assert dlg.top.title() in ("Settings", "Pengaturan")
        assert len(dlg._tab_buttons) == 4
        assert all(isinstance(b, GlassSegmentedTabButton) for b in dlg._tab_buttons.values())
        assert hasattr(dlg, "cb_brave_var")
        assert isinstance(dlg.conn_selector, GlassSegmentedSelector)
        assert dlg.conn_selector.values == ["8", "16", "24", "32"]

        # Check all 7 category path fields + temp browse button + action buttons
        assert len(dlg.cat_path_fields) == len(CATEGORY_KEYS)
        assert len(dlg._browse_btns) == len(CATEGORY_KEYS) + 1
        assert hasattr(dlg, "btn_temp_browse")
        assert hasattr(dlg, "btn_save")
        assert hasattr(dlg, "btn_cancel")
    finally:
        dlg.top.destroy()
