import pytest
import tkinter as tk

from idm_gui.dialogs import DownloadInfoDialog, DialogAction


@pytest.fixture
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


def test_double_extension_adware_detection():
    from idm_gui.app import IDMGUIApp
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)

    # Suspicious file: document.pdf.exe
    suspicious, warning = app._check_file_security("document.pdf.exe")
    assert suspicious is True
    assert "ekstensi ganda" in warning.lower()

    # Standalone executable: setup.exe now triggers single-source warning per Langkah 0 Item 4
    suspicious_exe, exe_warn = app._check_file_security("setup.exe")
    assert suspicious_exe is True
    assert exe_warn

    # Benign non-executable files: manual.pdf and archive.tar.gz
    suspicious_safe_pdf, _ = app._check_file_security("manual.pdf")
    assert suspicious_safe_pdf is False

    suspicious_safe_zip, _ = app._check_file_security("data.backup.tar.gz")
    assert suspicious_safe_zip is False

    app._on_close()


def test_download_info_dialog_shows_security_warning(tk_root):
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://scam-site.example/invoice.pdf.exe",
        title="invoice.pdf.exe",
        category="Program",
        is_suspicious=True,
        security_warning="Peringatan: Berkas memiliki ekstensi ganda (.pdf.exe)!",
    )

    assert hasattr(dlg, "lbl_security_warning")
    assert dlg.lbl_security_warning is not None
    assert "Peringatan" in dlg.lbl_security_warning.cget("text")
    dlg.top.destroy()


def test_download_info_dialog_uses_info_tier_for_standalone_exe_and_hard_tier_for_double_ext_or_script(tk_root):
    from idm_core.security import get_filename_warning_severity
    from idm_gui.theme import (
        THEME,
        WARN_HARD_BORDER_RGBA,
        WARN_HARD_FILL_RGBA,
        WARN_INFO_BORDER_RGBA,
        WARN_INFO_FILL_RGBA,
    )

    assert get_filename_warning_severity("setup.exe") == "info"
    assert get_filename_warning_severity("installer.msi") == "info"
    assert get_filename_warning_severity("invoice.pdf.exe") == "hard"
    assert get_filename_warning_severity("payload.vbs") == "hard"
    assert get_filename_warning_severity("script.ps1") == "hard"
    assert get_filename_warning_severity("archive.zip") == "none"

    dlg_info = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/setup.exe",
        title="setup.exe",
        category="Program",
        is_suspicious=True,
        security_severity="info",
    )
    assert dlg_info.warning_tier == "info"
    assert dlg_info._security_banner.fill_rgba == WARN_INFO_FILL_RGBA
    assert dlg_info._security_banner.border_rgba == WARN_INFO_BORDER_RGBA
    assert dlg_info.lbl_security_warning.cget("fg") == THEME["text_secondary"]
    dlg_info.top.destroy()

    dlg_hard = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/invoice.pdf.exe",
        title="invoice.pdf.exe",
        category="Program",
        is_suspicious=True,
        security_warning="Peringatan: Berkas memiliki ekstensi ganda (.pdf.exe)!",
        security_severity="hard",
    )
    assert dlg_hard.warning_tier == "hard"
    assert dlg_hard._security_banner.fill_rgba == WARN_HARD_FILL_RGBA
    assert dlg_hard._security_banner.border_rgba == WARN_HARD_BORDER_RGBA
    assert dlg_hard.lbl_security_warning.cget("fg") == THEME["text_primary"]
    dlg_hard.top.destroy()
