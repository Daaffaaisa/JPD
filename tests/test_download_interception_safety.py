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


def test_download_info_dialog_uses_amber_caution_for_standalone_exe_and_red_for_double_ext_or_script(tk_root):
    from idm_core.security import get_filename_warning_severity
    from idm_gui.theme import THEME

    assert get_filename_warning_severity("setup.exe") == "caution"
    assert get_filename_warning_severity("installer.msi") == "caution"
    assert get_filename_warning_severity("invoice.pdf.exe") == "danger"
    assert get_filename_warning_severity("payload.vbs") == "danger"
    assert get_filename_warning_severity("script.ps1") == "danger"
    assert get_filename_warning_severity("archive.zip") == "none"

    dlg_caution = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/setup.exe",
        title="setup.exe",
        category="Program",
        is_suspicious=True,
        security_warning="Info keamanan: Berkas program/installer (.exe) — pastikan sumber tepercaya.",
        security_severity="caution",
    )
    assert dlg_caution.lbl_security_warning.cget("bg") == THEME["warning_surface"]
    assert dlg_caution.lbl_security_warning.cget("fg") == THEME["warning_text"]
    dlg_caution.top.destroy()

    dlg_danger = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/invoice.pdf.exe",
        title="invoice.pdf.exe",
        category="Program",
        is_suspicious=True,
        security_warning="Peringatan: Berkas memiliki ekstensi ganda (.pdf.exe)!",
        security_severity="danger",
    )
    assert dlg_danger.lbl_security_warning.cget("bg") == THEME["danger_surface"]
    assert dlg_danger.lbl_security_warning.cget("fg") == THEME["danger_text"]
    dlg_danger.top.destroy()
