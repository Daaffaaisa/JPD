import os
import tkinter as tk
from unittest.mock import MagicMock
import pytest

from jpd_gui.i18n import (
    tr,
    get_current_lang,
    format_size_id,
    format_time_left,
    get_category_display_name,
    get_canonical_category_key,
    CATEGORY_KEYS,
)
from jpd_gui.settings import SettingsManager
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import (
    DownloadInfoDialog,
    DownloadProgressDialog,
    OptionsDialog,
    DownloadCompleteDialog,
)


@pytest.fixture
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


def test_i18n_formatters_and_category_helpers():
    # 1. format_size_id in ID and EN
    assert format_size_id(0, lang="id") == "Tidak diketahui"
    assert format_size_id(0, lang="en") == "Unknown"
    assert format_size_id(int(337.84 * 1024 * 1024), lang="id") == "337,84 MB"
    assert format_size_id(int(337.84 * 1024 * 1024), lang="en") == "337.84 MB"

    # 2. format_time_left in ID and EN
    assert format_time_left(0, lang="id") in ("Selesai", "✓ Selesai")
    assert format_time_left(0, lang="en") in ("Complete", "Finished", "✓ Completed")
    assert format_time_left(45, lang="id") == "45 detik"
    assert format_time_left(45, lang="en") == "45 sec"
    assert format_time_left(13 * 60 + 58, lang="id") == "13 menit 58 detik"
    assert format_time_left(13 * 60 + 58, lang="en") == "13 min 58 sec"
    assert format_time_left(3600 + 120, lang="id") == "1 jam 2 menit"
    assert format_time_left(3600 + 120, lang="en") == "1 hr 2 min"

    # 3. Category display names
    assert get_category_display_name("Musik", lang="id") == "Musik"
    assert get_category_display_name("Musik", lang="en") == "Music"
    assert get_category_display_name("Berkas Terkompresi", lang="id") in ("Terkompresi", "Berkas Terkompresi")
    assert get_category_display_name("Berkas Terkompresi", lang="en") == "Compressed"
    assert get_category_display_name("Gambar", lang="en") == "Pictures"

    # 4. Canonical category key mapping
    assert get_canonical_category_key("Music") == "Musik"
    assert get_canonical_category_key("Musik") == "Musik"
    assert get_canonical_category_key("Compressed") == "Berkas Terkompresi"
    assert get_canonical_category_key("Terkompresi") == "Berkas Terkompresi"
    assert get_canonical_category_key("Pictures") == "Gambar"
    assert get_canonical_category_key("Programs") == "Program"
    assert get_canonical_category_key("General") == "Umum"


@pytest.mark.unit_stub
def test_main_window_full_language_switching(tk_root):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_language_switch_id_to_en_and_en_to_id_via_real_settings_save."""
    app = JPDApp(tk_root)

    # Switch to English
    app.set_language("en")

    # 1. Header & Contextual toolbar texts & tooltips
    assert app.lbl_page_title.cget("text") == "All downloads"
    assert app.btn_add.cget("text") == "Add URL"
    assert app.btn_add.tooltip_obj.text == "Add new URL (Ctrl+N)"
    assert app.btn_opts.cget("icon") == "settings"
    assert app.btn_opts.cget("text") == ""
    assert app.btn_opts.tooltip_obj.text == "Just Press Download settings (Ctrl+,)"
    assert app.lbl_selection_count.cget("text") == "No selection"
    assert app.btn_toggle_pause_resume.cget("text") == "Pause"
    assert app.btn_toggle_pause_resume.tooltip_obj.text == "Pause selected download (Space)"
    assert app.btn_delete.cget("text") == "Remove"
    assert app.btn_delete.tooltip_obj.text == "Remove selected download (Del)"
    assert app.btn_clean.cget("text") == "Clear finished (0)"
    assert app.btn_clean.tooltip_obj.text == "Remove all finished downloads from the list"
    assert app.btn_start_all_queued.cget("text") == "Start all (0)"
    assert app.btn_start_all_queued.tooltip_obj.text == "Start all queued downloads"
    assert app.btn_hamburger.tooltip_obj.text == "Left click: toggle sidebar; right click: menu"

    # 2. Sidebar headers and items
    assert app.lbl_sec_pustaka.cget("text") == "LIBRARY"
    assert app.lbl_sec_kategori.cget("text") == "CATEGORIES"
    assert app.sidebar_items["all"].raw_text == "All downloads"
    assert app.sidebar_items["in_progress"].raw_text == "In progress"
    assert app.sidebar_items["finished"].raw_text == "Finished"
    assert app.sidebar_items["failed"].raw_text == "Failed"
    assert app.sidebar_items["music"].raw_text == "Music"
    assert app.sidebar_items["pictures"].raw_text == "Pictures"
    assert app.sidebar_items["compressed"].raw_text == "Compressed"

    # 3. Storage card
    assert app.storage_card.lbl_title.cget("text") == "Saving to"
    assert app.storage_card.btn_open.cget("text") == "Open folder"
    assert app.storage_card.btn_open.tooltip_obj.text == "Open selected file folder"

    # 4. Table headings & Transfer strip
    assert app.card_speed.lbl_title.cget("text") == "DOWNLOAD SPEED"
    assert list(app.tree.columns_keys) == ["name", "status", "size", "speed"]
    assert app.tree.heading("name", "text") == "Name"
    assert app.tree.heading("status", "text") == "Status"
    assert app.tree.heading("size", "text") == "Size"
    assert app.tree.heading("speed", "text") == "Speed"

    # 5. Context menu & menubar commands
    assert "Resume download" in app.context_menu.entrycget(0, "label")
    assert "Open file" in app.context_menu.entrycget(3, "label")

    # 6. Tray menu if available
    if hasattr(app, "tray_menu_items") and app.tray_menu_items:
        labels = [item.text for item in app.tray_menu_items if hasattr(item, "text")]
        assert any("Open Just Press Download" in l for l in labels)
        assert any("Resume all downloads" in l for l in labels)

    # 7. Tray notification strings
    assert tr("tray_notify_minimized", lang="en") == "Application minimized to system tray"
    assert tr("tray_notify_minimized", lang="id") == "Aplikasi diminimalkan ke baki sistem"

    mock_tray = MagicMock()
    app.tray_icon = mock_tray
    app.set_language("en")
    app.minimize_to_tray()
    mock_tray.notify.assert_called_with("Application minimized to system tray", "Just Press Download")

    app.set_language("id")
    app.minimize_to_tray()
    mock_tray.notify.assert_called_with("Aplikasi diminimalkan ke baki sistem", "Just Press Download")

    # Switch back to Indonesian
    app.set_language("id")
    assert app.lbl_page_title.cget("text") == "Semua unduhan"
    assert app.btn_add.cget("text") == "Tambah URL"
    assert app.btn_add.tooltip_obj.text == "Tambah URL baru (Ctrl+N)"
    assert app.lbl_sec_pustaka.cget("text") == "PUSTAKA"
    assert app.lbl_sec_kategori.cget("text") == "KATEGORI"
    assert app.sidebar_items["in_progress"].raw_text == "Dalam proses"
    assert app.sidebar_items["failed"].raw_text == "Gagal"
    assert app.sidebar_items["music"].raw_text == "Musik"
    assert app.sidebar_items["compressed"].raw_text in ("Terkompresi", "Berkas Terkompresi")
    assert app.storage_card.lbl_title.cget("text") == "Disimpan ke"
    assert app.storage_card.btn_open.cget("text") == "Buka folder"
    assert app.btn_delete.cget("text") == "Hapus"
    assert app.btn_clean.cget("text") == "Bersihkan selesai (0)"


@pytest.mark.unit_stub
def test_download_info_dialog_language(tk_root):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save."""
    from jpd_gui.settings import settings

    # Test in English
    settings.set_language("en")
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/test.zip",
        title="test.zip",
        probed_size=1024 * 1024 * 10,
        category="Berkas Terkompresi",
    )
    assert dlg.top.title() == "New download"
    assert "Music" in dlg.cat_cb["values"]
    assert "Compressed" in dlg.cat_cb["values"]
    assert dlg.cat_var.get() == "Compressed"
    assert dlg.btn_add_cat.tooltip_obj.text == "Add new category..."
    assert dlg.btn_browse.tooltip_obj.text == "Select save folder..."
    assert "Remember this folder for Compressed" in dlg.cb_remember.cget("text")
    dlg.top.destroy()

    # Test in Indonesian
    settings.set_language("id")
    dlg2 = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/test.zip",
        title="test.zip",
        probed_size=1024 * 1024 * 10,
        category="Berkas Terkompresi",
    )
    assert dlg2.top.title() == "Unduhan baru"
    assert "Musik" in dlg2.cat_cb["values"]
    assert "Terkompresi" in dlg2.cat_cb["values"] or "Berkas Terkompresi" in dlg2.cat_cb["values"]
    assert dlg2.btn_add_cat.tooltip_obj.text == "Tambah kategori baru..."
    assert dlg2.btn_browse.tooltip_obj.text == "Pilih folder penyimpanan..."
    dlg2.top.destroy()


@pytest.mark.unit_stub
def test_download_progress_dialog_language(tk_root):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save."""
    from jpd_gui.settings import settings

    # Test in English
    settings.set_language("en")
    dlg = DownloadProgressDialog(
        parent=tk_root,
        task_id="t_i18n",
        url="https://example.com/movie.mp4",
        output_path="C:/Downloads/movie.mp4",
        total_bytes=1000000,
        parts=4,
    )
    assert dlg.lbl_tab1.cget("text") == "Status"
    assert dlg.lbl_tab2.cget("text") == "Speed limit"
    assert dlg.lbl_tab3.cget("text") == "When done"
    assert dlg.btn_cancel.cget("text") == "Cancel"
    assert dlg.btn_pause.cget("text") == "Pause"
    assert dlg.btn_toggle.cget("text") == ("Hide details" if dlg.show_details else "Show details")
    dlg._toggle_details()
    assert dlg.btn_toggle.cget("text") == ("Hide details" if dlg.show_details else "Show details")
    assert tuple(dlg.conn_table._headers) == ("NAME", "PROGRESS", "SIZE", "STATUS")
    dlg.close()

    # Test in Indonesian
    settings.set_language("id")
    dlg2 = DownloadProgressDialog(
        parent=tk_root,
        task_id="t_i18n_id",
        url="https://example.com/movie.mp4",
        output_path="C:/Downloads/movie.mp4",
        total_bytes=1000000,
        parts=4,
    )
    assert dlg2.lbl_tab1.cget("text") == "Status"
    assert dlg2.lbl_tab2.cget("text") == "Batas kecepatan"
    assert dlg2.lbl_tab3.cget("text") == "Saat selesai"
    assert dlg2.btn_cancel.cget("text") == "Batal"
    assert dlg2.btn_pause.cget("text") == "Jeda"
    assert dlg2.btn_toggle.cget("text") == ("Sembunyikan detail" if dlg2.show_details else "Tampilkan detail")
    dlg2._toggle_details()
    assert dlg2.btn_toggle.cget("text") == ("Sembunyikan detail" if dlg2.show_details else "Tampilkan detail")
    assert tuple(dlg2.conn_table._headers) == ("NAMA", "PROGRES", "UKURAN", "STATUS")
    dlg2.close()


@pytest.mark.unit_stub
def test_options_dialog_full_language_and_live_sync(tk_root):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_language_switch_id_to_en_and_en_to_id_via_real_settings_save."""
    from jpd_gui.settings import settings

    # Set to English and verify S2 Settings labels and Cancel discards changes
    settings.set_language("en")
    settings.set_reduced_motion(False)
    settings.set_opaque_mode(False)

    dlg = OptionsDialog(parent=tk_root, settings_manager=settings)
    try:
        assert dlg.top.title() == "Settings"
        assert dlg.btn_save.cget("text") == "Save"
        assert dlg.btn_cancel.cget("text") == "Cancel"
        assert dlg._tab_buttons["general"].cget("text") == "General"
        assert dlg._tab_buttons["file_types"].cget("text") == "File types"
        assert dlg._tab_buttons["save_to"].cget("text") == "Save to"
        assert dlg._tab_buttons["connection"].cget("text") == "Connection"
        assert "Music" in dlg.categories
        assert "Compressed" in dlg.categories
        assert set(dlg.cat_path_fields.keys()) == set(CATEGORY_KEYS)

        # Modify language/reduced_motion/opaque_mode then Cancel -> nothing persists
        dlg.lang_var.set("Bahasa Indonesia")
        dlg.cb_reduced_motion_var.set(True)
        dlg.cb_opaque_mode_var.set(True)
        dlg._on_cancel()
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()

    assert settings.get_language() == "en"
    assert settings.get_reduced_motion() is False
    assert settings.get_opaque_mode() is False

    # Open again, change values and Save -> applies cleanly on Save
    saved_langs = []
    dlg_save = OptionsDialog(
        parent=tk_root,
        settings_manager=settings,
        on_save_callback=lambda lang: saved_langs.append(lang),
    )
    dlg_save.lang_var.set("Bahasa Indonesia")
    dlg_save.cb_reduced_motion_var.set(True)
    dlg_save.cb_opaque_mode_var.set(True)
    dlg_save._on_save()

    assert saved_langs == ["id"]
    assert settings.get_language() == "id"
    assert settings.get_reduced_motion() is True
    assert settings.get_opaque_mode() is True

    # Reopen in Indonesian and check localized labels
    dlg2 = OptionsDialog(parent=tk_root, settings_manager=settings)
    try:
        assert dlg2.top.title() == "Pengaturan"
        assert dlg2.btn_save.cget("text") == "Simpan"
        assert dlg2.btn_cancel.cget("text") == "Batal"
        assert dlg2._tab_buttons["general"].cget("text") == "Umum"
        assert dlg2._tab_buttons["file_types"].cget("text") == "Jenis berkas"
        assert dlg2._tab_buttons["save_to"].cget("text") == "Simpan ke"
        assert dlg2._tab_buttons["connection"].cget("text") == "Koneksi"
    finally:
        dlg2.top.destroy()
