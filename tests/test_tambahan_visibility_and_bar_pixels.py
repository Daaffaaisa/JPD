"""Automated tests for Tambahan (pre-c3):
1. True geometric occlusion check (`is_window_effectively_visible` via `GW_HWNDPREV` + `DWMWA_EXTENDED_FRAME_BOUNDS`
   + exact rectangle subtraction): partial cover still updates, full cover & minimized skip redraws (0 redraws),
   restoring/lifting flushes latest values immediately without waiting for next tick, safe on multi-monitor
   (negative virtual coordinates) and `WS_EX_TOPMOST` windows.
2. Progress bar 4 px quantization pixel verification at 0%, 50%, 99%, and 100% for DPI 100% and 125%:
   - 0%: zero fill pixels
   - 50%: half filled, half track
   - 99%: strictly < width (visible unfilled tip at right end)
   - 100%: exact full width (zero right-edge gap, never truncated to `w & ~3`) with zero waiting step from 99% -> 100%.
"""

from __future__ import annotations

import tkinter as tk
import pytest

from jpd_gui.dialog_widgets import (
    GlassGradientProgressBar,
    _is_rect_fully_covered,
    is_window_effectively_visible,
    modal_surface_palette,
    quantize_progress_fill_width,
    render_progress_composite_pil,
)
from jpd_gui.dialogs import DownloadProgressDialog
from jpd_gui.theme import composite_rgba_hex, parse_rgba, scale_px


def _rgb_dist(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> int:
    return abs(c1[0] - c2[0]) + abs(c1[1] - c2[1]) + abs(c1[2] - c2[2])


def test_occlusion_rect_subtraction_partial_full_multimonitor():
    """Pure geometric occlusion logic must handle partial overlap, multi-window union,
    and negative multi-monitor virtual screen coordinates accurately."""
    # Primary monitor dialog rect (100, 100) -> (700, 500)
    dlg = (100, 100, 700, 500)

    # 1. No occluders -> NOT covered
    assert _is_rect_fully_covered(dlg, []) is False

    # 2. Partial overlap (covers left 80%, leaves right 20% visible) -> NOT covered
    assert _is_rect_fully_covered(dlg, [(50, 50, 580, 550)]) is False

    # 3. Nearly covered (leaves 1 px strip at right edge) -> NOT covered
    assert _is_rect_fully_covered(dlg, [(100, 100, 699, 500)]) is False

    # 4. Single window fully covering dialog -> COVERED
    assert _is_rect_fully_covered(dlg, [(100, 100, 700, 500)]) is True
    assert _is_rect_fully_covered(dlg, [(80, 80, 720, 520)]) is True

    # 5. Two side-by-side windows jointly covering 100% -> COVERED
    assert _is_rect_fully_covered(dlg, [(100, 100, 400, 500), (400, 100, 700, 500)]) is True

    # 6. Two side-by-side windows with a 2 px gap between them -> NOT covered
    assert _is_rect_fully_covered(dlg, [(100, 100, 399, 500), (401, 100, 700, 500)]) is False

    # 7. Multi-monitor negative coordinates (dialog on left secondary monitor at x in [-1600, -1000])
    dlg_left_mon = (-1600, 120, -1000, 520)
    # Full-screen window on primary monitor [0, 1920] does NOT cover secondary monitor dialog
    assert _is_rect_fully_covered(dlg_left_mon, [(0, 0, 1920, 1080)]) is False
    # Partial window on left monitor -> NOT covered
    assert _is_rect_fully_covered(dlg_left_mon, [(-1700, 0, -1100, 600)]) is False
    # Full window on left monitor covering entire dialog -> COVERED
    assert _is_rect_fully_covered(dlg_left_mon, [(-1700, 0, -900, 700)]) is True


@pytest.mark.desktop_focus
def test_progress_dialog_occlusion_partial_full_minimized_topmost_and_instant_restore():
    """Verifies real Win32 window visibility/occlusion on DownloadProgressDialog:
    - Partially covered -> still updates & redraws canvas
    - Fully covered -> 0 canvas redraws
    - Brought to front -> latest values flush immediately without waiting for next tick
    - Topmost window (partial vs full) -> respects WS_EX_TOPMOST Z-order safely
    - Minimized -> 0 canvas redraws; deiconified -> latest values flush immediately
    """
    root = tk.Tk()
    root.geometry("300x200+40+40")
    root.update()
    dlg = None
    cover = None
    try:
        dlg = DownloadProgressDialog(
            parent=root,
            task_id="t_occ_e2e",
            url="https://example.com/archive.iso",
            output_path="C:\\temp\\archive.iso",
            total_bytes=100_000,
            parts=4,
        )
        dlg.top.geometry("+140+90")
        dlg.top.lift()
        root.update()
        dlg.top.update()

        assert is_window_effectively_visible(dlg.top) is True
        dlg.update_progress(10_000, 100_000, 2000)
        root.update()
        assert dlg.progress_bar.fraction == pytest.approx(0.10)

        dx = dlg.top.winfo_rootx()
        dy = dlg.top.winfo_rooty()
        dw = max(400, dlg.top.winfo_width())
        dh = max(300, dlg.top.winfo_height())

        # Create an opaque cover window
        cover = tk.Toplevel(root)
        cover.configure(bg="#222222")

        # (a) PARTIALLY covered: cover sits over right half only -> dialog MUST still update!
        cover.geometry(f"{dw}x{dh + 60}+{dx + dw // 2}+{max(0, dy - 30)}")
        cover.deiconify()
        cover.lift()
        root.update()
        assert is_window_effectively_visible(dlg.top) is True
        before_partial = dlg._canvas_redraw_count
        dlg.update_progress(25_000, 100_000, 4000)
        root.update()
        assert dlg._canvas_redraw_count > before_partial
        assert dlg.progress_bar.fraction == pytest.approx(0.25)

        # (b) FULLY covered by opaque upper window -> 0 canvas redraws!
        cover.geometry(f"{dw + 140}x{dh + 140}+{max(0, dx - 70)}+{max(0, dy - 70)}")
        cover.lift()
        root.update()
        assert is_window_effectively_visible(dlg.top) is False
        before_full = dlg._canvas_redraw_count
        dlg.update_progress(60_000, 100_000, 8000)
        root.update()
        assert dlg._canvas_redraw_count == before_full
        assert dlg._canvas_dirty is True
        # Bar rendering was deferred while occluded (still at 25%), label holds latest 60%
        assert dlg.progress_bar.fraction == pytest.approx(0.25)
        assert dlg.lbl_pct.cget("text") == "60%"

        # (c) Brought to front -> INSTANT flush without calling update_progress again!
        dlg.top.lift()
        dlg.top.focus_force()
        root.update()
        dlg.top.update()
        assert is_window_effectively_visible(dlg.top) is True
        assert dlg._canvas_dirty is False
        assert dlg._canvas_redraw_count > before_full
        assert dlg.progress_bar.fraction == pytest.approx(0.60)
        assert dlg.lbl_pct.cget("text") == "60%"

        # (d) Topmost window (`-topmost` / WS_EX_TOPMOST):
        # Partial topmost cover -> still visible & updates
        cover.attributes("-topmost", True)
        cover.geometry(f"{dw}x{dh + 60}+{dx + dw // 2}+{max(0, dy - 30)}")
        cover.lift()
        root.update()
        assert is_window_effectively_visible(dlg.top) is True
        before_tm_partial = dlg._canvas_redraw_count
        dlg.update_progress(70_000, 100_000, 8500)
        root.update()
        assert dlg._canvas_redraw_count > before_tm_partial
        assert dlg.progress_bar.fraction == pytest.approx(0.70)

        # Full topmost cover -> occluded, 0 redraws even if dlg tries to stay normal
        cover.geometry(f"{dw + 140}x{dh + 140}+{max(0, dx - 70)}+{max(0, dy - 70)}")
        cover.lift()
        cover.focus_force()
        root.update()
        assert is_window_effectively_visible(dlg.top) is False
        before_tm_full = dlg._canvas_redraw_count
        dlg.update_progress(78_000, 100_000, 9000)
        root.update()
        assert dlg._canvas_redraw_count == before_tm_full
        assert dlg._canvas_dirty is True

        # Remove topmost cover and restore dialog -> instant flush via OS FocusIn/Activate without waiting for next tick
        cover.attributes("-topmost", False)
        cover.withdraw()
        dlg.top.lift()
        dlg.top.focus_force()
        root.update()
        dlg.top.update()
        assert dlg._canvas_dirty is False
        assert dlg.progress_bar.fraction == pytest.approx(0.78)

        # (e) Minimized (`iconic`) -> 0 redraws, then `deiconify()` -> instant flush without next tick!
        # First test parent minimize (transient dialog hides with parent), then direct non-transient iconify!
        root.iconify()
        root.update()
        assert is_window_effectively_visible(dlg.top) is False
        before_parent_min = dlg._canvas_redraw_count
        dlg.update_progress(86_000, 100_000, 9200)
        root.update()
        assert dlg._canvas_redraw_count == before_parent_min
        assert dlg._canvas_dirty is True

        root.deiconify()
        dlg.top.lift()
        dlg.top.focus_force()
        root.update()
        dlg.top.update()
        assert is_window_effectively_visible(dlg.top) is True
        assert dlg._canvas_dirty is False
        assert dlg._canvas_redraw_count > before_parent_min
        assert dlg.progress_bar.fraction == pytest.approx(0.86)

        # Direct iconify on the dialog itself (detached transient) -> 0 redraws -> deiconify instant flush
        dlg.top.transient("")
        dlg.top.iconify()
        root.update()
        assert is_window_effectively_visible(dlg.top) is False
        before_min = dlg._canvas_redraw_count
        dlg.update_progress(92_000, 100_000, 9500)
        root.update()
        assert dlg._canvas_redraw_count == before_min
        assert dlg._canvas_dirty is True
        assert dlg.progress_bar.fraction == pytest.approx(0.86)

        dlg.top.deiconify()
        dlg.top.lift()
        dlg.top.focus_force()
        root.update()
        dlg.top.update()
        assert is_window_effectively_visible(dlg.top) is True
        assert dlg._canvas_dirty is False
        assert dlg._canvas_redraw_count > before_min
        assert dlg.progress_bar.fraction == pytest.approx(0.92)
        assert dlg.lbl_pct.cget("text") == "92%"
    finally:
        if cover is not None:
            try:
                cover.destroy()
            except Exception:
                pass
        if dlg is not None:
            try:
                dlg.close()
            except Exception:
                pass
        try:
            root.destroy()
        except Exception:
            pass


@pytest.mark.parametrize("dpi_scale", [1.0, 1.25])
def test_progress_bar_quantization_pixels_0_50_99_100(dpi_scale: float, monkeypatch):
    """Pixel-verifies 4 px quantized progress bar at 0%, 50%, 99%, and 100% for DPI 100% & 125%:
    - 100% fills completely to the right edge with ZERO track gap (even when width is not divisible by 4,
      such as 574 px @ 100% DPI and 718 px @ 125% DPI)
    - 99% is strictly < width with visible track tip, transitioning directly to 100% with zero waiting step."""
    pal = modal_surface_palette()
    parent_bg = pal["modal"]
    track_hex = composite_rgba_hex((255, 255, 255, 26), parent_bg)
    track_rgb = parse_rgba(track_hex)[:3]
    fill_left_hex = "#3b8bff"
    fill_right_hex = "#56ccf2"
    fill_left_rgb = parse_rgba(fill_left_hex)[:3]
    fill_right_rgb = parse_rgba(fill_right_hex)[:3]

    # Hero progress bar dimensions at 100% (574x8) and 125% (718x10) — intentionally NOT multiples of 4!
    w = scale_px(574, scale=dpi_scale)
    h = max(4, scale_px(8, scale=dpi_scale))
    assert (w % 4) != 0, f"Expected non-multiple-of-4 bar width to stress quantization edge, got w={w}"
    mid_y = h // 2

    # 1. Exact quantization boundary math
    fw_0 = quantize_progress_fill_width(w, h, 0.0, step=4)
    fw_50 = quantize_progress_fill_width(w, h, 0.50, step=4)
    fw_99 = quantize_progress_fill_width(w, h, 0.99, step=4)
    fw_100 = quantize_progress_fill_width(w, h, 1.00, step=4)

    assert fw_0 == 0
    assert (w // 2 - 4) <= fw_50 <= (w // 2 + 4)
    assert fw_99 < w, f"99% must remain strictly < w ({fw_99} vs {w})"
    assert fw_100 == w, f"100% must reach exact edge w={w}, got {fw_100}"

    # 2. Pixel check at 0%: entire interior center scanline is track color (zero blue fill pixels)
    im_0 = render_progress_composite_pil(w, h, fw_0, track_hex, fill_left_hex, fill_right_hex, parent_bg, supersample=2)
    assert im_0 is not None
    for x in range(h, w - h):
        px = im_0.getpixel((x, mid_y))
        assert _rgb_dist(px, track_rgb) <= 6, f"0% pixel at x={x} should be track {track_rgb}, got {px}"

    # 3. Pixel check at 50%: left quarter filled with gradient, right quarter is track
    im_50 = render_progress_composite_pil(w, h, fw_50, track_hex, fill_left_hex, fill_right_hex, parent_bg, supersample=2)
    assert im_50 is not None
    px_left = im_50.getpixel((h, mid_y))
    px_right = im_50.getpixel((w - h, mid_y))
    assert _rgb_dist(px_left, fill_left_rgb) < _rgb_dist(px_left, track_rgb)
    assert _rgb_dist(px_right, track_rgb) <= 6

    # 4. Pixel check at 99%: filled up to fw_99 - h, rightmost tip (w - 2) is STILL unfilled track!
    im_99 = render_progress_composite_pil(w, h, fw_99, track_hex, fill_left_hex, fill_right_hex, parent_bg, supersample=2)
    assert im_99 is not None
    px_99_mid = im_99.getpixel((w // 2, mid_y))
    px_99_end = im_99.getpixel((w - 2, mid_y))
    assert _rgb_dist(px_99_mid, track_rgb) > 40
    assert _rgb_dist(px_99_end, track_rgb) <= 25, f"99% right tip should still be track-like, got {px_99_end}"
    assert _rgb_dist(px_99_end, fill_right_rgb) > 80

    # 5. Pixel check at 100%: ZERO track gap all the way to the right cap (x = w - 2 and w - 1)!
    im_100 = render_progress_composite_pil(w, h, fw_100, track_hex, fill_left_hex, fill_right_hex, parent_bg, supersample=2)
    assert im_100 is not None
    for x in range(1, w - 1):
        px = im_100.getpixel((x, mid_y))
        # Every pixel along the center scanline must be far from dark track and close to the blue/cyan gradient
        assert _rgb_dist(px, track_rgb) > 90, f"100% gap detected at x={x}/{w}: pixel={px}, track={track_rgb}"
    px_100_right = im_100.getpixel((w - 2, mid_y))
    assert _rgb_dist(px_100_right, fill_right_rgb) <= 20, f"100% right cap should match {fill_right_rgb}, got {px_100_right}"

    # 6. Live GlassGradientProgressBar widget: direct 99% -> 100% transition with zero waiting step!
    monkeypatch.setattr("jpd_gui.dialog_widgets.get_dpi_scale", lambda _w=None: dpi_scale)
    root = tk.Tk()
    root.withdraw()
    try:
        bar = GlassGradientProgressBar(root, height_px=8, parent_bg=parent_bg)
        bar.configure(width=w)
        bar.pack()
        root.update_idletasks()
        bar.set_progress(0.99)
        key_99 = bar._last_key
        assert key_99 is not None and key_99[3] < w
        bar.set_progress(1.0)
        key_100 = bar._last_key
        assert key_100 is not None and key_100[3] == w
        assert key_100 != key_99
    finally:
        try:
            root.destroy()
        except Exception:
            pass
