"""Regression E2E tests proving the native Windows Minimize button works on all three
standalone download dialogs — DownloadInfoDialog (confirmation), DownloadProgressDialog,
and DownloadCompleteDialog — both when the main window is visible AND when minimized to tray."""

from __future__ import annotations

import ctypes
import os
import sys
import time
import tkinter as tk

import pytest

from jpd_gui.dialogs import DownloadCompleteDialog, DownloadInfoDialog, DownloadProgressDialog


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 WS_MINIMIZEBOX / SC_MINIMIZE test")
@pytest.mark.parametrize("parent_mode", ["visible", "withdrawn"])
def test_download_dialogs_native_minimize_button_works(tmp_path, parent_mode: str):
    """All three standalone download dialogs must:
    - have WS_MINIMIZEBOX enabled, WS_MAXIMIZEBOX disabled, WS_EX_APPWINDOW enabled
    - have no transient owner or grab_set blocking SC_MINIMIZE
    - actually minimize (`IsIconic == True`, `state == 'iconic'`) on native WM_SYSCOMMAND(SC_MINIMIZE)
      and on `top.iconify()`, without minimizing the main window, and restore cleanly on `deiconify()`."""
    user32 = ctypes.windll.user32
    GWL_STYLE = -16
    GWL_EXSTYLE = -20
    WS_MINIMIZEBOX = 0x00020000
    WS_MAXIMIZEBOX = 0x00010000
    WS_EX_APPWINDOW = 0x00040000
    WM_SYSCOMMAND = 0x0112
    SC_MINIMIZE = 0xF020

    fp = tmp_path / "sample_archive.zip"
    fp.write_bytes(b"minimize-regression-payload" * 16)

    root = tk.Tk()
    if parent_mode == "withdrawn":
        root.withdraw()
    else:
        root.geometry("520x360+40+40")
        root.deiconify()
    root.update()
    root_hwnd = int(user32.GetAncestor(int(root.winfo_id()), 2) or root.winfo_id())

    factories = [
        (
            "DownloadInfoDialog",
            lambda: DownloadInfoDialog(
                parent=root,
                url="https://cdn.example.org/sample_archive.zip",
                title="sample_archive.zip",
                probed_size=1024 * 1024,
                category="Umum",
                on_action=lambda *a: None,
            ),
        ),
        (
            "DownloadProgressDialog",
            lambda: DownloadProgressDialog(
                parent=root,
                task_id="t_min_prog",
                url="https://cdn.example.org/sample_archive.zip",
                output_path=str(fp),
                total_bytes=1024 * 1024,
                parts=4,
            ),
        ),
        (
            "DownloadCompleteDialog",
            lambda: DownloadCompleteDialog(
                parent=root,
                title="sample_archive.zip",
                output_path=str(fp),
                total_bytes=fp.stat().st_size,
            ),
        ),
    ]

    try:
        for name, make_dlg in factories:
            dlg = make_dlg()
            try:
                for _ in range(4):
                    root.update()
                    time.sleep(0.015)

                raw_id = int(dlg.top.winfo_id())
                hwnd = int(user32.GetAncestor(raw_id, 2) or user32.GetParent(raw_id) or raw_id)
                style = int(user32.GetWindowLongW(hwnd, GWL_STYLE) or 0) & 0xFFFFFFFF
                ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE) or 0) & 0xFFFFFFFF

                assert dlg.top.transient() == "", f"{name} ({parent_mode}) must not be transient"
                assert dlg.top.grab_status() is None, f"{name} ({parent_mode}) must not hold grab_set"
                assert bool(style & WS_MINIMIZEBOX), f"{name} ({parent_mode}) missing WS_MINIMIZEBOX"
                assert not bool(style & WS_MAXIMIZEBOX), f"{name} ({parent_mode}) should disable WS_MAXIMIZEBOX"
                assert bool(ex_style & WS_EX_APPWINDOW), f"{name} ({parent_mode}) missing WS_EX_APPWINDOW"

                # 1. Native titlebar Minimize action (WM_SYSCOMMAND SC_MINIMIZE)
                user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not user32.IsIconic(hwnd):
                    root.update()
                    time.sleep(0.015)
                assert bool(user32.IsIconic(hwnd)), f"{name} ({parent_mode}) failed to minimize on SC_MINIMIZE"
                assert dlg.top.state() == "iconic"
                if parent_mode == "visible":
                    assert not bool(user32.IsIconic(root_hwnd)), f"Minimizing {name} must not minimize main window"

                # 2. Restore cleanly
                dlg.top.deiconify()
                for _ in range(4):
                    root.update()
                    time.sleep(0.015)
                assert not bool(user32.IsIconic(hwnd))
                assert dlg.top.state() == "normal"

                # 3. Direct Tk iconify() must also succeed without TclError
                dlg.top.iconify()
                for _ in range(4):
                    root.update()
                    time.sleep(0.015)
                assert bool(user32.IsIconic(hwnd))
                assert dlg.top.state() == "iconic"
            finally:
                dlg.close()
                root.update()
    finally:
        try:
            root.destroy()
        except Exception:
            pass
