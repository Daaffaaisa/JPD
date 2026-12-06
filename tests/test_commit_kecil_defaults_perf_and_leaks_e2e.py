"""E2E tests for Commit Kecil (pre-c3):
1. Privacy-first new-user defaults (`autorun_startup=False`, `monitor_clipboard=False`),
   zero HKCU Run writes on fresh install/save, and non-destructive preservation of legacy `True` settings.json.
2. Occluded/minimized `DownloadProgressDialog` skips canvas redraws and flushes immediately when visible;
   identical progress values skip redundant canvas redraws.
3. Resource leak test using real Win32 `GetGuiResources` (GDI + USER handles), canvas item counts, and Tk timers
   before and after opening/updating/closing 3 `DownloadProgressDialog` instances.
4. Idle `GlassTableView` shimmer `_step` timer stops completely when 0 rows are Downloading and wakes on Downloading row.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import gc
import json
import os
import sys
import tkinter as tk
from typing import Any

import pytest

from jpd_gui import dialog_widgets as dw_mod
from jpd_gui import settings as settings_mod
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import DownloadProgressDialog, OptionsDialog
from jpd_gui.glass_table import GlassTableView
from jpd_gui.settings import SettingsManager, settings
from jpd_gui.theme import drain_deferred_tk_gc


def _get_gui_handles() -> tuple[int, int]:
    """Returns real Win32 (gdi_handles, user_handles) for the current process."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.restype = wt.HANDLE
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    u32.GetGuiResources.argtypes = [wt.HANDLE, wt.DWORD]
    u32.GetGuiResources.restype = wt.DWORD
    hproc = k32.GetCurrentProcess()
    return int(u32.GetGuiResources(hproc, 0)), int(u32.GetGuiResources(hproc, 1))


def test_new_user_defaults_off_zero_hkcu_writes_and_legacy_true_preserved(tmp_path, monkeypatch):
    """New users get autorun_startup=False & monitor_clipboard=False with zero HKCU Run writes;
    existing legacy settings.json with True values are preserved untouched."""
    startup_calls: list[bool] = []
    monkeypatch.setattr(settings_mod, "set_windows_startup", lambda v: (startup_calls.append(bool(v)), True)[1])

    # 1. Brand-new user (no settings.json yet)
    fresh_cfg = tmp_path / "fresh" / "settings.json"
    sm_fresh = SettingsManager(config_path=str(fresh_cfg))
    assert sm_fresh.get_autorun_startup() is False
    assert sm_fresh.get_monitor_clipboard() is False
    assert startup_calls == [], f"Fresh install must never touch HKCU Run: {startup_calls}"

    # Opening Settings and clicking Save without turning Startup on must STILL make zero HKCU Run writes
    root = tk.Tk()
    root.withdraw()
    try:
        od = OptionsDialog(parent=root, settings_manager=sm_fresh)
        assert od.cb_startup_var.get() is False
        assert od.cb_clipboard_var.get() is False
        od._on_save()
        assert startup_calls == [], f"Saving untouched OFF startup must not write HKCU Run: {startup_calls}"
        assert sm_fresh.get_autorun_startup() is False
        assert sm_fresh.get_monitor_clipboard() is False

        # Explicitly enabling Startup DOES write HKCU Run
        od2 = OptionsDialog(parent=root, settings_manager=sm_fresh)
        od2.cb_startup_var.set(True)
        od2._on_save()
        assert startup_calls == [True]
        assert sm_fresh.get_autorun_startup() is True
    finally:
        root.destroy()

    # 2. Existing legacy settings.json with autorun_startup=True & monitor_clipboard=True MUST NOT be overwritten
    legacy_cfg = tmp_path / "legacy" / "settings.json"
    legacy_cfg.parent.mkdir(parents=True, exist_ok=True)
    legacy_cfg.write_text(
        json.dumps(
            {
                "language": "en",
                "autorun_startup": True,
                "monitor_clipboard": True,
                "max_connections": 16,
            }
        ),
        encoding="utf-8",
    )
    startup_calls.clear()
    sm_legacy = SettingsManager(config_path=str(legacy_cfg))
    assert sm_legacy.get_autorun_startup() is True
    assert sm_legacy.get_monitor_clipboard() is True
    assert startup_calls == []
    # Re-reading from disk confirms values were preserved
    reloaded = json.loads(legacy_cfg.read_text(encoding="utf-8"))
    assert reloaded["autorun_startup"] is True
    assert reloaded["monitor_clipboard"] is True

    # 3. Missing keys inside an existing partial settings.json default to False
    partial_cfg = tmp_path / "partial" / "settings.json"
    partial_cfg.parent.mkdir(parents=True, exist_ok=True)
    partial_cfg.write_text(json.dumps({"language": "id", "max_connections": 8}), encoding="utf-8")
    sm_partial = SettingsManager(config_path=str(partial_cfg))
    assert sm_partial.get_autorun_startup() is False
    assert sm_partial.get_monitor_clipboard() is False


def test_progress_dialog_skips_canvas_redraw_when_hidden_or_unchanged(tmp_path):
    """Minimized/withdrawn progress dialogs skip PIL/canvas redraws and flush when visible;
    identical values perform zero redundant canvas redraws."""
    root = tk.Tk()
    root.geometry("840x500+40+40")
    root.update()
    try:
        dlg = DownloadProgressDialog(
            parent=root,
            task_id="occ_test",
            url="https://example.org/file.bin",
            output_path=str(tmp_path / "file.bin"),
            total_bytes=10_000_000,
            parts=4,
        )
        dlg.top.update()

        # Visible identical updates -> first paints, repeated identical updates do 0 extra canvas redraws
        parts_snap = [
            {"id": i + 1, "start_byte": i * 2_500_000, "end_byte": (i + 1) * 2_500_000 - 1, "downloaded": 1_000_000, "status": "receiving"}
            for i in range(4)
        ]
        dlg.update_progress(4_000_000, 10_000_000, 500_000.0, part_progress=parts_snap)
        c_after_first = dlg._canvas_redraw_count
        for _ in range(10):
            dlg.update_progress(4_000_000, 10_000_000, 500_000.0, part_progress=parts_snap)
        assert dlg._canvas_redraw_count == c_after_first

        # Withdrawn / minimized dialog -> progress updates skip ALL canvas redraws (mark dirty only)
        dlg.top.withdraw()
        dlg.top.update()
        assert dw_mod.is_window_effectively_visible(dlg.top) is False
        c_before_hidden = dlg._canvas_redraw_count
        for step in range(1, 6):
            p_step = [
                {"id": i + 1, "start_byte": i * 2_500_000, "end_byte": (i + 1) * 2_500_000 - 1, "downloaded": 1_000_000 + step * 200_000, "status": "receiving"}
                for i in range(4)
            ]
            dlg.update_progress(4_000_000 + step * 800_000, 10_000_000, 600_000.0, part_progress=p_step)
        assert dlg._canvas_redraw_count == c_before_hidden, "Hidden progress dialog must not repaint canvas"
        assert dlg._canvas_dirty is True

        # Restoring visibility flushes deferred canvas immediately
        dlg.top.deiconify()
        dlg.top.lift()
        dlg.top.update()
        dlg._flush_deferred_canvas()
        assert dlg._canvas_dirty is False
        assert dlg._canvas_redraw_count > c_before_hidden

        dlg.close()
    finally:
        root.destroy()


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 GetGuiResources handle leak test")
def test_three_progress_dialogs_close_returns_gdi_user_canvas_and_timers_to_baseline(tmp_path):
    """Opening, live-updating, and closing 3 DownloadProgressDialogs returns GDI/USER handles,
    Tk timers, and canvas items to baseline (small documented tolerance for Tk internal font/cursor cache)."""
    root = tk.Tk()
    root.geometry("840x500+30+30")
    root.update()
    try:
        # Warm up one 3-dialog cycle first so one-time Tcl/Tk/DWM font & pen pools reach steady baseline
        warm_dlgs = [
            DownloadProgressDialog(
                parent=root,
                task_id=f"warm_{i}",
                url=f"https://example.org/warm_{i}.zip",
                output_path=str(tmp_path / f"warm_{i}.zip"),
                total_bytes=10_000_000,
                parts=8,
            )
            for i in range(3)
        ]
        root.update()
        for d in warm_dlgs:
            d.update_progress(2_000_000, 10_000_000, 500_000.0)
        root.update()
        for d in warm_dlgs:
            d.close()
        warm_dlgs.clear()
        root.update()
        drain_deferred_tk_gc()
        gc.collect()
        root.update()

        gdi_base, user_base = _get_gui_handles()
        timers_base = len(root.tk.splitlist(root.tk.call("after", "info")))

        # Run 2 full cycles of opening, live-updating, and closing 3 concurrent dialogs
        for cycle in range(2):
            dlgs: list[DownloadProgressDialog] = []
            for idx in range(3):
                d = DownloadProgressDialog(
                    parent=root,
                    task_id=f"leak_{cycle}_{idx}",
                    url=f"https://example.org/leak_{cycle}_{idx}.zip",
                    output_path=str(tmp_path / f"leak_{cycle}_{idx}.zip"),
                    total_bytes=20_000_000,
                    parts=16,
                )
                dlgs.append(d)
            root.update()

            # Verify constant canvas items across live updates (no orphan items accumulated)
            base_canvas_items = [len(d.conn_table.viewport.find_all()) for d in dlgs]
            for step in range(1, 15):
                for idx, d in enumerate(dlgs):
                    parts_snap = [
                        {
                            "id": p + 1,
                            "start_byte": p * 1_250_000,
                            "end_byte": (p + 1) * 1_250_000 - 1,
                            "downloaded": min(1_250_000, step * 80_000),
                            "status": "receiving",
                        }
                        for p in range(16)
                    ]
                    d.update_progress(step * 1_280_000, 20_000_000, 1_500_000.0, part_progress=parts_snap)
                root.update()

            for idx, d in enumerate(dlgs):
                assert len(d.conn_table.viewport.find_all()) == base_canvas_items[idx]

            # Close all 3 dialogs and drain GC
            for d in dlgs:
                d.close()
                assert len(d._timers._ids) == 0
            dlgs.clear()
            root.update()
            drain_deferred_tk_gc()
            gc.collect()
            root.update()

            gdi_after, user_after = _get_gui_handles()
            timers_after = len(root.tk.splitlist(root.tk.call("after", "info")))
            # Exact zero timer leakage; small <= 4 handle tolerance for Win32/Tk transient cache
            assert timers_after <= timers_base, f"Cycle {cycle}: leaked Tk timers before={timers_base}, after={timers_after}"
            assert (gdi_after - gdi_base) <= 4, f"Cycle {cycle}: GDI leak base={gdi_base}, after={gdi_after}"
            assert (user_after - user_base) <= 4, f"Cycle {cycle}: USER leak base={user_base}, after={user_after}"
    finally:
        root.destroy()


def test_glass_table_shimmer_timer_stops_when_idle_and_wakes_on_downloading(monkeypatch):
    """Main-window GlassTableView `_step` shimmer timer stops completely when 0 rows are Downloading
    (no 1 Hz idle polling) and wakes automatically when a Downloading row arrives."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    settings.data["reduced_motion"] = False
    root = tk.Tk()
    root.geometry("760x420+40+40")
    tbl = GlassTableView(root)
    tbl.pack(fill=tk.BOTH, expand=True)
    root.update()
    try:
        # Insert only a paused row -> shimmer step runs once, finds 0 Downloading rows, and STOPS (None)
        tbl.insert("", "end", iid="t_paused", values=("file.zip", "10 MB", "Paused", "40%", "-", "Now"), tags=("paused",))
        tbl._schedule_shimmer()
        # Pump past initial 100ms timer
        import time
        deadline = time.monotonic() + 0.6
        while time.monotonic() < deadline and tbl._shimmer_timer_id is not None:
            root.update()
            time.sleep(0.02)
        assert tbl._shimmer_timer_id is None, "Idle GlassTableView must stop _step shimmer timer completely"

        # Now update row to Downloading -> wakes _schedule_shimmer() immediately
        tbl.item("t_paused", values=("file.zip", "10 MB", "Downloading", "45%", "1 MB/s", "Now"), tags=("downloading",))
        assert tbl._shimmer_timer_id is not None, "Downloading row must wake shimmer timer"
        tbl.cancel_timers()
        assert tbl._shimmer_timer_id is None
    finally:
        try:
            tbl.cancel_timers()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
