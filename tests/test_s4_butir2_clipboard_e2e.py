"""End-to-end tests for S4 Butir 2 (`monitor_clipboard`, default OFF):
1. Settings consent dialog (EN & ID), Cancel/Esc reverts switch to OFF, Enable keeps ON, leftover True fallback fixed.
2. Real Win32 clipboard (`GetClipboardSequenceNumber`, `CF_UNICODETEXT` <= 4096 chars, non-text formats,
   multi-line, exceptions, file_types, Stream HD domains, tray/withdrawn active, zero timer when OFF, zero logging).
3. UX safeguards: anti self-trigger (Copy link in context menu & dialog), deduplication, queue max 1 while modal open,
   500 ms Enter/Space anti-focus-steal guard on DownloadInfoDialog, and fullscreen skip.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import socket
import sys
import time
import tkinter as tk
from pathlib import Path
from typing import Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from jpd_core.clipboard import (
    CF_UNICODETEXT,
    MAX_CLIPBOARD_CHARS,
    extract_clipboard_download_url,
    get_clipboard_sequence_number,
    is_supported_stream_hd_url,
    read_clipboard_unicode_text,
    reset_internal_clipboard_guard,
)
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import ClipboardConsentDialog, DownloadInfoDialog, OptionsDialog
from jpd_gui.settings import SettingsManager, settings


_u32 = ctypes.WinDLL("user32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

_u32.OpenClipboard.argtypes = [wt.HWND]
_u32.OpenClipboard.restype = wt.BOOL
_u32.CloseClipboard.argtypes = []
_u32.CloseClipboard.restype = wt.BOOL
_u32.EmptyClipboard.argtypes = []
_u32.EmptyClipboard.restype = wt.BOOL
_u32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
_u32.SetClipboardData.restype = wt.HANDLE
_u32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
_u32.RegisterClipboardFormatW.restype = wt.UINT

_k32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
_k32.GlobalAlloc.restype = wt.HGLOBAL
_k32.GlobalLock.argtypes = [wt.HGLOBAL]
_k32.GlobalLock.restype = ctypes.c_void_p
_k32.GlobalUnlock.argtypes = [wt.HGLOBAL]
_k32.GlobalUnlock.restype = wt.BOOL
_k32.GlobalFree.argtypes = [wt.HGLOBAL]
_k32.GlobalFree.restype = wt.HGLOBAL

GMEM_MOVEABLE = 0x0002


def _win32_set_clipboard_unicode(text: str) -> None:
    """Writes genuine CF_UNICODETEXT into the Windows system clipboard."""
    encoded = (text + "\x00").encode("utf-16-le")
    for _ in range(10):
        if _u32.OpenClipboard(None):
            break
        time.sleep(0.015)
    else:
        raise RuntimeError("Could not open Win32 clipboard")
    try:
        _u32.EmptyClipboard()
        h_mem = _k32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        assert h_mem
        ptr = _k32.GlobalLock(h_mem)
        assert ptr
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            _k32.GlobalUnlock(h_mem)
        if not _u32.SetClipboardData(CF_UNICODETEXT, h_mem):
            _k32.GlobalFree(h_mem)
            raise RuntimeError("SetClipboardData(CF_UNICODETEXT) failed")
    finally:
        _u32.CloseClipboard()


def _win32_set_clipboard_non_text() -> None:
    """Writes a non-text custom binary format (NO CF_UNICODETEXT) into the Windows clipboard."""
    fmt = _u32.RegisterClipboardFormatW("JPD_TEST_BINARY_ONLY_FMT")
    assert fmt != 0
    payload = b"\x89PNG\r\n\x1a\nFAKE_BINARY_IMAGE_BYTES"
    for _ in range(10):
        if _u32.OpenClipboard(None):
            break
        time.sleep(0.015)
    else:
        raise RuntimeError("Could not open Win32 clipboard")
    try:
        _u32.EmptyClipboard()
        h_mem = _k32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
        assert h_mem
        ptr = _k32.GlobalLock(h_mem)
        assert ptr
        try:
            ctypes.memmove(ptr, payload, len(payload))
        finally:
            _k32.GlobalUnlock(h_mem)
        if not _u32.SetClipboardData(fmt, h_mem):
            _k32.GlobalFree(h_mem)
            raise RuntimeError("SetClipboardData(custom) failed")
    finally:
        _u32.CloseClipboard()


def _win32_clear_clipboard() -> None:
    for _ in range(5):
        if _u32.OpenClipboard(None):
            try:
                _u32.EmptyClipboard()
            finally:
                _u32.CloseClipboard()
            return
        time.sleep(0.01)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pump(root: tk.Tk, sec: float = 0.08) -> None:
    end = time.monotonic() + sec
    while time.monotonic() < end:
        try:
            root.update_idletasks()
            root.update()
        except tk.TclError:
            break
        time.sleep(0.01)


def _wait_until(root: tk.Tk, pred, timeout_s: float = 3.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        try:
            root.update_idletasks()
            root.update()
        except tk.TclError:
            break
        if pred():
            return True
        time.sleep(0.02)
    return bool(pred())


def _click_widget_center(w: tk.Widget) -> None:
    w.update_idletasks()
    cx = max(2, w.winfo_width() // 2)
    cy = max(2, w.winfo_height() // 2)
    w.event_generate("<Button-1>", x=cx, y=cy)
    w.event_generate("<ButtonRelease-1>", x=cx, y=cy)


def test_s4_b2_stream_hd_and_url_filter_unit():
    """Unit check of offline Stream HD recognizer & bounded single-line URL filter."""
    # Stream HD concrete video/media URLs recognized offline
    for u in (
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/abc123XYZ",
        "https://www.tiktok.com/@creator/video/7123456789012345678",
        "https://vimeo.com/123456789",
        "https://www.instagram.com/reel/CxYz123/",
        "https://cdn.example.org/live/stream.m3u8",
        "https://cdn.example.org/vod/manifest.mpd",
    ):
        assert is_supported_stream_hd_url(u) is True, f"Expected Stream HD match for {u}"

    # Bare homepages / non-video links NOT matched as Stream HD
    for u in (
        "https://www.youtube.com/",
        "https://www.tiktok.com/",
        "https://vimeo.com/",
        "https://example.com/article.html",
        "ftp://example.com/file.zip",
    ):
        assert is_supported_stream_hd_url(u) is False, f"Expected non-Stream-HD for {u}"

    # Oversized (> 4096 chars) and multi-line rejected
    huge_url = "https://cdn.example.org/" + ("a" * (MAX_CLIPBOARD_CHARS + 50)) + ".zip"
    assert extract_clipboard_download_url(huge_url, file_types="ZIP", exceptions="") is None
    assert (
        extract_clipboard_download_url(
            "https://cdn.example.org/a.zip\nhttps://cdn.example.org/b.zip",
            file_types="ZIP",
            exceptions="",
        )
        is None
    )
    assert extract_clipboard_download_url("https://a.b.speedtest.net/a.zip", file_types="ZIP", exceptions="*.speedtest.net") is None
    assert extract_clipboard_download_url("https://cdn.example.org/a.r05", file_types="R0*", exceptions="") == (
        "https://cdn.example.org/a.r05"
    )


def test_s4_b2_settings_default_off_and_consent_dialog_en_id(tmp_path):
    """Settings monitor_clipboard defaults OFF (even when key missing), toggling ON shows EN/ID consent dialog,
    Cancel/Esc reverts switch to OFF, Enable keeps switch ON and saves cleanly."""
    cfg_path = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg_path))
    # Explicitly delete key to prove OptionsDialog no longer falls back to True
    sm.data.pop("monitor_clipboard", None)

    orig_lang = settings.data.get("language", "id")
    root = tk.Tk()
    root.withdraw()
    try:
        for lang, expected_body_frag in (
            ("id", "membaca teks yang kamu salin"),
            ("en", "read text you copy"),
        ):
            sm.set_language(lang)
            sm.data.pop("monitor_clipboard", None)
            settings.data["language"] = lang

            dlg = OptionsDialog(root, settings_manager=sm)
            _pump(root, 0.08)
            assert dlg.cb_clipboard_var.get() is False, "Missing monitor_clipboard key must default OFF"
            assert dlg.sw_clipboard is not None

            # 1. Click switch ON -> consent dialog opens -> click Cancel -> switch reverts OFF!
            _click_widget_center(dlg.sw_clipboard)
            _pump(root, 0.08)
            consent = dlg._active_consent_dialog
            assert isinstance(consent, ClipboardConsentDialog)
            assert consent.top.winfo_exists()
            assert expected_body_frag in consent.lbl_body.cget("text").lower()

            consent._on_cancel()
            _pump(root, 0.08)
            assert not consent.top.winfo_exists()
            assert dlg.cb_clipboard_var.get() is False, "Cancel on consent dialog must revert switch to OFF"

            # 2. Click switch ON again -> press Esc -> also reverts OFF!
            _click_widget_center(dlg.sw_clipboard)
            _pump(root, 0.08)
            consent2 = dlg._active_consent_dialog
            assert consent2 is not None and consent2.top.winfo_exists()
            consent2.top.event_generate("<Escape>")
            _pump(root, 0.08)
            assert not consent2.top.winfo_exists()
            assert dlg.cb_clipboard_var.get() is False, "Esc on consent dialog must revert switch to OFF"

            # 3. Click switch ON again -> click Enable -> stays ON -> Save persists True!
            _click_widget_center(dlg.sw_clipboard)
            _pump(root, 0.08)
            consent3 = dlg._active_consent_dialog
            assert consent3 is not None and consent3.top.winfo_exists()
            consent3._on_enable()
            _pump(root, 0.08)
            assert not consent3.top.winfo_exists()
            assert dlg.cb_clipboard_var.get() is True
            dlg._on_save()
            _pump(root, 0.06)
            assert sm.get_monitor_clipboard() is True
    finally:
        settings.data["language"] = orig_lang
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s4_b2_real_win32_clipboard_formats_tray_zero_logs_and_stop_e2e(tmp_path, monkeypatch):
    """Real Win32 clipboard + real JPDApp E2E:
    - OFF by default (zero timer, ignores clipboard)
    - Pre-existing Win32 clipboard recorded by GetClipboardSequenceNumber on enable (never pops stale URL)
    - Non-text format (no CF_UNICODETEXT), >4096 chars, multi-line, exceptions, non-matching ext -> ignored
    - Valid file_types URL & Stream HD URL -> opens DownloadInfoDialog (NEVER auto-starts), works while withdrawn in tray
    - Turning OFF cancels timer cleanly (_clipboard_after_id is None)
    - Clipboard text is NEVER written to any logger."""
    monkeypatch.setenv("JPD_IPC_PORT", str(_free_port()))
    monkeypatch.setattr("jpd_core.clipboard.is_other_app_fullscreen", lambda **kw: False)
    reset_internal_clipboard_guard()

    # Capture ALL log messages across root logger to prove zero clipboard logging
    log_records: list[str] = []

    class _LogSpy(logging.Handler):
        def emit(self, record):
            log_records.append(self.format(record))

    spy = _LogSpy()
    root_logger = logging.getLogger()
    root_logger.addHandler(spy)

    orig_cfg = settings.config_path
    orig_data = dict(settings.data)
    settings.config_path = str(tmp_path / "settings.json")
    dl_dir = str(tmp_path / "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    settings.data = {
        "language": "en",
        "max_connections": 4,
        "max_simultaneous_downloads": 2,
        "monitor_clipboard": False,
        "autorun_startup": False,
        "file_types": "ZIP R0* MYEXT",
        "exceptions": "*.speedtest.net *.münchen.de",
        "reduced_motion": True,
        "category_paths": {k: dl_dir for k in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi")},
    }
    settings._save()

    root = tk.Tk()
    root.withdraw()  # Simulate running in system tray!
    app = JPDApp(root)
    app._clipboard_poll_interval_ms = 60

    secret_urls = [
        "https://cdn.example.org/preexisting_secret_111.zip",
        "https://cdn.example.org/secret_clip_pack_222.r07",
        "https://www.youtube.com/watch?v=SecretVid333",
    ]
    try:
        # 1. OFF by default -> zero timer, copying URL does nothing
        assert app._clipboard_after_id is None
        _win32_set_clipboard_unicode(secret_urls[0])
        _pump(root, 0.16)
        assert app._clipboard_info_dialog is None
        assert len(app.queue.list_tasks()) == 0

        # 2. Enable monitor_clipboard -> records current Win32 sequence number so preexisting URL does NOT trigger
        seq_before = get_clipboard_sequence_number()
        settings.set_monitor_clipboard(True)
        app._start_clipboard_monitor()
        assert app._clipboard_after_id is not None
        assert app._last_clipboard_seq == seq_before
        _pump(root, 0.18)
        assert app._clipboard_info_dialog is None

        # 3. Non-text clipboard format (no CF_UNICODETEXT) -> read returns None, no crash, no popup
        _win32_set_clipboard_non_text()
        assert read_clipboard_unicode_text() is None
        _pump(root, 0.16)
        assert app._clipboard_info_dialog is None

        # 4. Oversized (> 4096 chars) clipboard text -> ignored safely
        _win32_set_clipboard_unicode("https://cdn.example.org/" + ("x" * 5000) + ".zip")
        assert read_clipboard_unicode_text(max_chars=MAX_CLIPBOARD_CHARS) is None
        _pump(root, 0.16)
        assert app._clipboard_info_dialog is None

        # 5. Multi-line text & excluded IDN host & non-matching extension -> all ignored
        for ignored_txt in (
            "https://cdn.example.org/a.zip\r\nhttps://cdn.example.org/b.zip",
            "https://a.b.münchen.de:8443/excluded.zip",
            "https://cdn.example.org/index.html",
            "https://www.youtube.com/",
        ):
            _win32_set_clipboard_unicode(ignored_txt)
            _pump(root, 0.16)
            assert app._clipboard_info_dialog is None, f"Should ignore clipboard text: {ignored_txt!r}"

        # 6. Valid file_types wildcard URL (while app root is withdrawn in tray!) -> opens DownloadInfoDialog
        _win32_set_clipboard_unicode(secret_urls[1])
        assert _wait_until(
            root,
            lambda: app._clipboard_info_dialog is not None and app._clipboard_info_dialog.top.winfo_exists(),
            timeout_s=2.5,
        )
        assert isinstance(app._clipboard_info_dialog, DownloadInfoDialog)
        assert app._clipboard_info_dialog.url == secret_urls[1]
        assert len(app.queue.list_tasks()) == 0, "Clipboard trigger must NEVER auto-start download"
        app._clipboard_info_dialog.close()
        _pump(root, 0.08)

        # 7. Valid Stream HD URL (YouTube watch) -> opens DownloadInfoDialog
        _win32_set_clipboard_unicode(secret_urls[2])
        assert _wait_until(
            root,
            lambda: app._clipboard_info_dialog is not None and app._clipboard_info_dialog.top.winfo_exists(),
            timeout_s=2.5,
        )
        assert app._clipboard_info_dialog.url == secret_urls[2]
        assert len(app.queue.list_tasks()) == 0
        app._clipboard_info_dialog.close()
        _pump(root, 0.08)

        # 8. Turn OFF -> timer completely cancelled, subsequent Win32 copies do nothing
        settings.set_monitor_clipboard(False)
        app._stop_clipboard_monitor()
        assert app._clipboard_after_id is None
        _win32_set_clipboard_unicode("https://cdn.example.org/after_off.zip")
        _pump(root, 0.18)
        assert app._clipboard_info_dialog is None

        # 9. Verify ZERO clipboard contents leaked into logs
        joined_logs = "\n".join(log_records)
        for s_url in secret_urls:
            assert s_url not in joined_logs, f"Clipboard URL leaked into logs: {s_url}"
    finally:
        root_logger.removeHandler(spy)
        _win32_clear_clipboard()
        try:
            app.quit_app()
        except Exception:
            try:
                root.destroy()
            except Exception:
                pass
        settings.config_path = orig_cfg
        settings.data = orig_data


def test_s4_b2_anti_self_trigger_dedup_queue_max1_input_guard_and_fullscreen(tmp_path, monkeypatch):
    """Real Win32 clipboard + real JPDApp UX safeguards:
    1. Anti self-trigger via `copy_selected_url()` and `GlassReadonlyField.trigger_copy()`
    2. Dedup same URL after closing dialog
    3. Queue max 1 while Settings modal is open (latest wins, pops immediately on modal close)
    4. 500 ms Enter/Space anti-focus-steal guard on clipboard-opened DownloadInfoDialog
    5. Skip popping when another app is fullscreen."""
    monkeypatch.setenv("JPD_IPC_PORT", str(_free_port()))
    fs_state = {"fullscreen": False}
    monkeypatch.setattr("jpd_core.clipboard.is_other_app_fullscreen", lambda **kw: fs_state["fullscreen"])
    reset_internal_clipboard_guard()

    orig_cfg = settings.config_path
    orig_data = dict(settings.data)
    settings.config_path = str(tmp_path / "settings.json")
    dl_dir = str(tmp_path / "Downloads")
    os.makedirs(dl_dir, exist_ok=True)
    settings.data = {
        "language": "en",
        "max_connections": 4,
        "max_simultaneous_downloads": 2,
        "monitor_clipboard": True,
        "autorun_startup": False,
        "file_types": "ZIP",
        "exceptions": "*.speedtest.net",
        "reduced_motion": True,
        "category_paths": {k: dl_dir for k in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi")},
    }
    settings._save()

    root = tk.Tk()
    root.geometry("980x640+30+30")
    app = JPDApp(root)
    app._clipboard_poll_interval_ms = 60
    app._start_clipboard_monitor()

    try:
        # 1. Anti self-trigger: Copy link from main app (`copy_selected_url`) MUST NOT trigger clipboard dialog
        tid = app.queue.add_task(url="https://cdn.example.org/internal_task.zip", output_path=os.path.join(dl_dir, "internal_task.zip"))
        app._notify_task_state_changed()
        _pump(root, 0.08)
        app.tree.selection_set(tid)
        app.copy_selected_url()
        _pump(root, 0.20)
        assert app._clipboard_info_dialog is None, "copy_selected_url() must not self-trigger clipboard monitor"

        # 2. Trigger valid external URL -> verify 500 ms Enter/Space guard + internal GlassReadonlyField copy!
        url_guard = "https://cdn.example.org/guard_test.zip"
        _win32_set_clipboard_unicode(url_guard)
        assert _wait_until(
            root,
            lambda: app._clipboard_info_dialog is not None and app._clipboard_info_dialog.top.winfo_exists(),
            timeout_s=2.5,
        )
        dlg_g = app._clipboard_info_dialog
        assert dlg_g._is_input_guarded() is True

        # Immediately press Enter & Space within 500 ms -> dialog must stay open & NOT start download!
        dlg_g._on_default_enter()
        dlg_g.top.event_generate("<space>")
        _pump(root, 0.06)
        assert dlg_g.top.winfo_exists(), "500ms guard must block accidental Enter/Space right after pop-up"
        assert len(app.queue.list_tasks()) == 1  # only the seeded internal_task

        # Also test internal Copy link inside DownloadInfoDialog (`_url_box.trigger_copy`) -> must NOT re-trigger after close!
        dlg_g._url_box.trigger_copy()
        _pump(root, 0.06)

        # Wait past 500 ms guard -> verify guard clears
        time.sleep(0.52)
        assert dlg_g._is_input_guarded() is False
        dlg_g.close()
        _pump(root, 0.18)
        assert app._clipboard_info_dialog is None, "Internal dialog Copy link & dedup must not re-trigger"

        # 3. Dedup same URL copied again externally -> ignored
        _win32_set_clipboard_unicode(url_guard)
        _pump(root, 0.18)
        assert app._clipboard_info_dialog is None, "Repeated copy of same URL must be deduplicated"

        # 4. Queue max 1 while OptionsDialog modal is open -> latest URL replaces earlier queued URL & pops on close!
        opt = app.open_options_dialog()
        _pump(root, 0.08)
        _win32_set_clipboard_unicode("https://cdn.example.org/queued_first.zip")
        _pump(root, 0.16)
        assert app._clipboard_info_dialog is None
        assert app._pending_clipboard_url == "https://cdn.example.org/queued_first.zip"

        _win32_set_clipboard_unicode("https://cdn.example.org/queued_latest.zip")
        _pump(root, 0.16)
        assert app._clipboard_info_dialog is None
        assert app._pending_clipboard_url == "https://cdn.example.org/queued_latest.zip"

        # Close OptionsDialog -> queued_latest.zip pops automatically!
        opt._on_cancel()
        assert _wait_until(
            root,
            lambda: app._clipboard_info_dialog is not None and app._clipboard_info_dialog.top.winfo_exists(),
            timeout_s=2.5,
        )
        assert app._clipboard_info_dialog.url == "https://cdn.example.org/queued_latest.zip"
        assert app._pending_clipboard_url is None
        app._clipboard_info_dialog.close()
        _pump(root, 0.08)

        # 5. Fullscreen skip: while another app is fullscreen, valid clipboard URL is skipped cleanly
        fs_state["fullscreen"] = True
        _win32_set_clipboard_unicode("https://cdn.example.org/during_fullscreen.zip")
        _pump(root, 0.20)
        assert app._clipboard_info_dialog is None, "Must skip auto-popup when another app is fullscreen"
    finally:
        _win32_clear_clipboard()
        try:
            app.quit_app()
        except Exception:
            try:
                root.destroy()
            except Exception:
                pass
        settings.config_path = orig_cfg
        settings.data = orig_data
