import os
import tempfile
import tkinter as tk
import pytest

from jpd_gui.settings import SettingsManager


@pytest.mark.unit_stub
def test_options_dialog_saves_category_path(monkeypatch):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_setting_category_folders."""
    from jpd_gui.dialogs import OptionsDialog

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg = os.path.join(tmpdir, "test_settings.json")
        sm = SettingsManager(config_path=cfg)

        root = tk.Tk()
        root.withdraw()

        dlg = OptionsDialog(parent=root, settings_manager=sm)

        # Select category 'Video' and set a new path
        new_video_dir = os.path.join(tmpdir, "MyCustomVideoFolder")
        dlg.cat_var.set("Video")
        dlg._on_cat_change()
        dlg.path_var.set(new_video_dir)

        # Click OK / Simpan
        dlg._on_save()

        # Check that it's persisted in the settings manager
        assert sm.get_category_path("Video") == os.path.abspath(new_video_dir)

        root.destroy()


@pytest.mark.unit_stub
def test_options_dialog_saves_max_connections():
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_setting_max_parallel_connections."""
    from jpd_gui.dialogs import OptionsDialog

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg = os.path.join(tmpdir, "test_settings.json")
        sm = SettingsManager(config_path=cfg)

        root = tk.Tk()
        root.withdraw()

        dlg = OptionsDialog(parent=root, settings_manager=sm)
        assert dlg.conn_var.get() in ("8", "16", "32")

        # Change connection limit to 32
        dlg.conn_var.set("32")
        dlg._on_save()

        assert sm.get_max_connections() == 32
        root.destroy()


def test_options_dialog_has_expected_tabs():
    from jpd_gui.dialogs import OptionsDialog
    from jpd_gui.dialog_widgets import GlassSegmentedTabButton, GlassSegmentedSelector, GlassBrowserChip, GlassSwitch

    root = tk.Tk()
    root.withdraw()

    dlg = OptionsDialog(parent=root)
    try:
        assert len(dlg._tab_buttons) == 4
        assert all(isinstance(btn, GlassSegmentedTabButton) for btn in dlg._tab_buttons.values())
        tab_names = [btn.cget("text") for btn in dlg._tab_buttons.values()]
        assert any("Umum" in t or "General" in t for t in tab_names)
        assert any("Jenis berkas" in t or "File types" in t for t in tab_names)
        assert any("Simpan" in t or "Save" in t for t in tab_names)
        assert any("Koneksi" in t or "Connection" in t for t in tab_names)

        # Verify equal tab content height across all 4 tabs and new widgets
        dlg.top.update()
        base_h = dlg.tab_content.winfo_height()
        assert base_h >= 420
        for tkey in ("file_types", "save_to", "connection", "general"):
            dlg.select_tab(tkey)
            dlg.top.update()
            assert dlg.tab_content.winfo_height() == base_h

        assert isinstance(dlg.conn_selector, GlassSegmentedSelector)
        assert dlg.conn_selector.values == ["8", "16", "24", "32"]
        gen_widgets = []
        def _walk(w):
            gen_widgets.append(w)
            for c in w.winfo_children():
                _walk(c)
        _walk(dlg._tab_frames["general"])
        assert sum(1 for w in gen_widgets if isinstance(w, GlassBrowserChip)) == 6
        assert any(isinstance(w, GlassSwitch) for w in gen_widgets)
    finally:
        dlg.top.destroy()
        root.destroy()


@pytest.mark.unit_stub
def test_options_dialog_saves_and_loads_browser_and_autorun_settings():
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_setting_launch_on_windows_startup (browser_integration pending S4)."""
    import json
    from jpd_gui.dialogs import OptionsDialog

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg = os.path.join(tmpdir, "test_settings.json")
        # Seed legacy settings.json without "brave" and with a custom extra key
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "browser_integration": {"chrome": True, "edge": True, "firefox": True, "opera": False, "custom_keep": 42},
                    "autorun_startup": True,
                },
                f,
            )
        sm = SettingsManager(config_path=cfg)
        assert sm.data["browser_integration"]["brave"] is True
        assert sm.data["browser_integration"]["other_chromium"] is True
        assert sm.data["browser_integration"]["custom_keep"] == 42

        root = tk.Tk()
        root.withdraw()

        dlg = OptionsDialog(parent=root, settings_manager=sm)
        try:
            # Disabling Chrome must not affect Brave or Other Chromium; toggling saves cleanly
            dlg.cb_chrome_var.set(False)
            dlg.cb_brave_var.set(True)
            dlg.cb_opera_var.set(True)
            dlg.cb_other_chromium_var.set(False)
            dlg.cb_startup_var.set(False)
            dlg.cb_clipboard_var.set(False)

            dlg._on_save()
        finally:
            if dlg.top.winfo_exists():
                dlg.top.destroy()

        # Check saved data in SettingsManager (and legacy extra key preserved)
        assert sm.data["browser_integration"]["chrome"] is False
        assert sm.data["browser_integration"]["brave"] is True
        assert sm.data["browser_integration"]["opera"] is True
        assert sm.data["browser_integration"]["other_chromium"] is False
        assert sm.data["browser_integration"]["custom_keep"] == 42
        assert sm.data["autorun_startup"] is False
        assert sm.data["monitor_clipboard"] is False

        # Open second dialog and verify values are restored
        dlg2 = OptionsDialog(parent=root, settings_manager=sm)
        try:
            assert dlg2.cb_chrome_var.get() is False
            assert dlg2.cb_brave_var.get() is True
            assert dlg2.cb_opera_var.get() is True
            assert dlg2.cb_other_chromium_var.get() is False
            assert dlg2.cb_startup_var.get() is False
            assert dlg2.cb_clipboard_var.get() is False
        finally:
            dlg2.top.destroy()
            root.destroy()

        # Verify corrupt browser_integration falls back cleanly without crash
        cfg_bad = os.path.join(tmpdir, "bad_settings.json")
        with open(cfg_bad, "w", encoding="utf-8") as f:
            json.dump({"browser_integration": ["corrupt"], "keep_extra": "ok"}, f)
        sm_bad = SettingsManager(config_path=cfg_bad)
        assert sm_bad.data["keep_extra"] == "ok"
        assert sm_bad.get_browser_integration() == SettingsManager.DEFAULT_BROWSER_INTEGRATION


def test_options_dialog_modern_theme_and_buttons():
    from jpd_gui.dialogs import OptionsDialog
    from jpd_gui.dialog_widgets import modal_surface_palette

    root = tk.Tk()
    root.withdraw()

    dlg = OptionsDialog(parent=root)
    try:
        assert dlg.top.cget("bg") == modal_surface_palette()["modal"]
        assert dlg.top.title() in ("Settings", "Pengaturan")
        assert hasattr(dlg, "btn_save")
        assert hasattr(dlg, "btn_cancel")
        assert dlg.btn_save.cget("text") in ("Simpan", "Save")

        # Verify buttons are packed inside footer and guaranteed visible
        assert bool(dlg.btn_save.pack_info()) is True
        assert bool(dlg.btn_cancel.pack_info()) is True

        # Verify high-DPI friendly window size (scaled >= 720x570 at 100%+)
        min_w, min_h = dlg.top.minsize()
        assert min_w >= 720
        assert min_h >= 570
    finally:
        dlg.top.destroy()
        root.destroy()


@pytest.mark.unit_stub
def test_options_dialog_language_selection():
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_saved_language_persists_across_app_restart."""
    from jpd_gui.dialogs import OptionsDialog

    with tempfile.TemporaryDirectory() as tmpdir:
        cfg = os.path.join(tmpdir, "test_settings.json")
        sm = SettingsManager(config_path=cfg)

        root = tk.Tk()
        root.withdraw()

        dlg = OptionsDialog(parent=root, settings_manager=sm)
        assert hasattr(dlg, "lang_combo")
        assert dlg.lang_var.get() in ("Bahasa Indonesia", "English")

        # Switch to English
        dlg.lang_var.set("English")
        dlg._on_save()

        assert sm.get_language() == "en"
        root.destroy()



