"""E2E tests for small-screen & DPI work-area clamping, compact Progress Dialog, and scrollable modal bodies.

Covers Tambahan 1 (a)-(c):
- Active monitor work area via Win32 MonitorFromWindow/GetMonitorInfoW / SPI_GETWORKAREA (plus production override).
- 1366x768 (work area 1366x728) and 1920x1080 (work area 1920x1040) across 100%, 125%, and 150% DPI,
  plus the machine's real active monitor.
- Main window (`JPDApp`), `DownloadProgressDialog` (full & compact & expanded-with-scroll),
  `DownloadInfoDialog`, `AddUrlDialog`, `DownloadCompleteDialog`, and `OptionsDialog`:
  outer frame (titlebar + footer) and every primary action button stay strictly inside the work area.
"""

from __future__ import annotations

import os
import tkinter as tk
from typing import Any

import pytest

from jpd_gui import dialog_widgets as dw_mod
from jpd_gui import dialogs as dialogs_mod
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import (
    AddUrlDialog,
    DownloadCompleteDialog,
    DownloadInfoDialog,
    DownloadProgressDialog,
    OptionsDialog,
)
from jpd_gui.settings import SettingsManager, settings


def _assert_inside_work_area(
    top: tk.Misc,
    buttons: list[tk.Widget],
    work_rect: tuple[int, int, int, int],
    *,
    label: str,
) -> None:
    wx, wy, ww, wh = work_rect
    nc_w, nc_h = dw_mod.get_window_frame_chrome(top)
    w = int(top.winfo_width())
    h = int(top.winfo_height())
    rx = int(top.winfo_rootx())
    ry = int(top.winfo_rooty())
    # Client size + frame chrome fits within work area
    assert w + nc_w <= ww + 2, f"{label}: outer width {w}+{nc_w} exceeds work_w {ww}"
    assert h + nc_h <= wh + 2, f"{label}: outer height {h}+{nc_h} exceeds work_h {wh}"
    # Window top-left & bottom-right stay inside work area
    assert rx >= wx, f"{label}: rootx {rx} < work_x {wx}"
    assert ry >= wy, f"{label}: rooty {ry} < work_y {wy}"
    assert rx + w <= wx + ww + 2, f"{label}: right edge {rx + w} > {wx + ww}"
    assert ry + h <= wy + wh + 2, f"{label}: bottom edge {ry + h} > {wy + wh}"

    client_right = rx + w
    client_bottom = ry + h
    for btn in buttons:
        assert btn.winfo_ismapped() == 1, f"{label}: button {btn} not mapped"
        bx = int(btn.winfo_rootx())
        by = int(btn.winfo_rooty())
        bw = int(btn.winfo_width())
        bh = int(btn.winfo_height())
        assert bw >= 20 and bh >= 18, f"{label}: button {btn} collapsed ({bw}x{bh})"
        assert bx >= rx - 1 and bx + bw <= client_right + 1, (
            f"{label}: button {btn} clipped horizontally [{bx}..{bx + bw}] vs [{rx}..{client_right}]"
        )
        assert by >= ry - 1 and by + bh <= client_bottom + 1, (
            f"{label}: button {btn} clipped vertically [{by}..{by + bh}] vs [{ry}..{client_bottom}]"
        )
        assert by + bh <= wy + wh + 1, (
            f"{label}: button {btn} bottom {by + bh} extends below work area {wy + wh}"
        )


@pytest.mark.parametrize(
    "disp_name,work_rect",
    [
        ("1366x768", (0, 0, 1366, 728)),
        ("1920x1080", (0, 0, 1920, 1040)),
    ],
)
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_workarea_clamping_all_dialogs_across_768p_1080p_and_dpis(
    tmp_path, monkeypatch, disp_name: str, work_rect: tuple[int, int, int, int], scale: float
):
    """Verifies Progress, New download, Add URL, Complete, and Settings dialogs clamp strictly inside work area."""
    monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
    monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
    dw_mod.set_work_area_override(work_rect)
    settings.set_language("en")
    settings.data["reduced_motion"] = True
    root = tk.Tk()
    root.geometry("840x500+20+20")
    root.update()
    try:
        max_w, max_h = dw_mod.max_client_size_for_work_area(root, margin_x=12, margin_y=12)
        tag = f"{disp_name}@{int(scale * 100)}%"

        # 1. DownloadProgressDialog: exact full mode if fits; compact mode (Hide details) if shorter;
        #    clicking Show details activates scrollbar while keeping Pause/Cancel inside work area!
        pd = DownloadProgressDialog(
            parent=root,
            task_id="wa_prog",
            url="https://releases.example.org/dist/package-2.4.0.zip",
            output_path=str(tmp_path / "package-2.4.0.zip"),
            total_bytes=50_000_000,
            parts=32,
            resume_supported=True,
            preview_demo=True,
        )
        pd.top.update()
        try:
            exp_full_h = max(1, int(round(672 * scale)))
            if exp_full_h <= max_h:
                assert pd._compact_by_workarea is False
                assert pd.show_details is True
                # Virtual CI monitors (e.g. 1024x768) cap native Win32 Toplevel height below simulated 1080p work_rect.
                if root.winfo_screenheight() >= exp_full_h + 60:
                    assert pd.top.winfo_height() == exp_full_h
                else:
                    assert 400 <= pd.top.winfo_height() <= exp_full_h
            else:
                assert pd._compact_by_workarea is True
                assert pd.show_details is False
                assert pd.btn_toggle.cget("text") == "Show details"
                assert pd.top.winfo_height() <= max_h
            _assert_inside_work_area(pd.top, [pd.btn_pause, pd.btn_cancel], work_rect, label=f"Progress(init) {tag}")

            # Toggle Show details in compact mode -> clamped inside work area + thin scrollbar active + footer visible!
            if not pd.show_details:
                pd._toggle_details()
                pd.top.update()
                assert pd.show_details is True
                assert pd._body_scroller.is_scrolling is True
                _assert_inside_work_area(pd.top, [pd.btn_pause, pd.btn_cancel], work_rect, label=f"Progress(expanded) {tag}")
        finally:
            pd.close()

        # 2. DownloadInfoDialog (with hard-tier banner so it is at tallest layout)
        di = DownloadInfoDialog(
            parent=root,
            url="https://files.example.org/invoice_2026.pdf.exe",
            title="invoice_2026.pdf.exe",
            probed_size=1_400_000,
            category="Program",
            on_action=lambda *_: None,
            is_suspicious=True,
            security_severity="hard",
        )
        di.top.update()
        try:
            _assert_inside_work_area(
                di.top,
                [di.btn_cancel, di.btn_later, di.btn_start],
                work_rect,
                label=f"NewDownload {tag}",
            )
        finally:
            di.top.destroy()

        # 3. AddUrlDialog
        au = AddUrlDialog(parent=root, on_submit=lambda *_: None)
        au.top.update()
        try:
            _assert_inside_work_area(au.top, [au.btn_cancel, au.btn_ok], work_rect, label=f"AddUrl {tag}")
        finally:
            au.top.destroy()

        # 4. DownloadCompleteDialog (with hard-tier banner)
        dc = DownloadCompleteDialog(
            parent=root,
            title="invoice_2026.pdf.exe",
            output_path=str(tmp_path / "invoice_2026.pdf.exe"),
            total_bytes=1_400_000,
        )
        dc.top.update()
        try:
            _assert_inside_work_area(
                dc.top,
                [dc.btn_done, dc.btn_folder, dc.btn_open],
                work_rect,
                label=f"Complete {tag}",
            )
        finally:
            dc.close()

        # 5. OptionsDialog (Settings) across all 4 tabs
        sm = SettingsManager(config_path=str(tmp_path / f"opts_{disp_name}_{scale}.json"))
        od = OptionsDialog(parent=root, settings_manager=sm)
        od.top.update()
        try:
            for tkey in ("general", "file_types", "save_to", "connection"):
                od.select_tab(tkey)
                od.top.update()
                _assert_inside_work_area(
                    od.top,
                    [od.btn_cancel, od.btn_save],
                    work_rect,
                    label=f"Settings({tkey}) {tag}",
                )
        finally:
            od.top.destroy()
    finally:
        dw_mod.set_work_area_override(None)
        settings.data["reduced_motion"] = False
        root.destroy()


@pytest.mark.parametrize(
    "disp_name,work_rect",
    [
        ("1366x768", (0, 0, 1366, 728)),
        ("1920x1080", (0, 0, 1920, 1040)),
        ("real_monitor", None),
    ],
)
def test_main_window_workarea_initial_geometry_and_minsize(tmp_path, disp_name: str, work_rect):
    """Verifies JPDApp initial size/position clamps inside work area and keeps 840x500 minsize when screen allows."""
    dw_mod.set_work_area_override(work_rect)
    settings.config_path = str(tmp_path / f"mw_{disp_name}.json")
    settings.data["language"] = "en"
    settings._save()
    root = tk.Tk()
    app = None
    try:
        app = JPDApp(root, ipc_port=0)
        root.update()
        eff_work = dw_mod.get_monitor_work_area(root)
        nc_w, nc_h = dw_mod.get_window_frame_chrome(root)
        avail_w = max(320, eff_work[2] - nc_w - 16)
        avail_h = max(240, eff_work[3] - nc_h - 16)

        exp_w = min(1040, avail_w)
        exp_h = min(620, avail_h)
        # Virtual CI monitors (e.g. 1024x768) cap Win32 window width to screenwidth+4 when work_rect simulates wider displays.
        if root.winfo_screenwidth() >= exp_w + 16:
            assert root.winfo_width() == exp_w
        else:
            assert min(840, avail_w) <= root.winfo_width() <= exp_w
        if root.winfo_screenheight() >= exp_h + 60:
            assert root.winfo_height() == exp_h
        else:
            assert min(500, avail_h) <= root.winfo_height() <= exp_h
        min_w, min_h = root.minsize()
        assert min_w == min(840, avail_w)
        assert min_h == min(500, avail_h)
        _assert_inside_work_area(root, [app.btn_add, app.btn_opts, app.statusbar], eff_work, label=f"MainWindow {disp_name}")
    finally:
        dw_mod.set_work_area_override(None)
        if app is not None:
            try:
                app.quit_app()
            except Exception:
                try:
                    root.destroy()
                except Exception:
                    pass
        else:
            try:
                root.destroy()
            except Exception:
                pass
