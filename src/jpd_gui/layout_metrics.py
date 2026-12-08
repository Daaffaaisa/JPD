"""Pure responsive layout geometry metrics, sidebar width constants, and byte/glyph formatters."""

from __future__ import annotations

from typing import Any

from jpd_gui.details_panel import (
    DETAILS_CENTER_MIN_W,
    DETAILS_DOCK_MIN_WIN_W,
    DETAILS_PANEL_WIDTH,
)

SIDEBAR_WIDTH_EXPANDED = 232
SIDEBAR_WIDTH_COMPACT = 56


def compute_header_layout(header_w: int, title_w: int, add_w: int, opts_w: int = 38) -> tuple[int, int]:
    """Single source of truth for header title font size and responsive Search width."""
    title_font_sz = 14 if header_w < 620 else 16
    avail = header_w - title_w - add_w - opts_w - 28
    min_search = 78 if header_w < 540 else 135
    search_w = max(min_search, min(260, avail))
    return title_font_sz, search_w


def compute_contextual_bar_metrics(avail_w: int) -> dict[str, Any]:
    """Single source of truth for contextual bar padding, gaps, & compact Start-all mode.

    At narrow center widths (< 680 px, e.g. minimum 840x500 window or 1040x650 with docked Details),
    btn_start_all_queued switches to compact icon-only mode while preserving its full tooltip so
    no toolbar item clips or overflows the right edge.
    """
    ultra_tight = avail_w < 490
    tight = avail_w < 580
    return {
        "btn_padx": 5 if ultra_tight else (7 if tight else 11),
        "gap_sel": 4 if ultra_tight else (6 if tight else 10),
        "gap_p": 4 if tight else 6,
        "gap_d": 4 if ultra_tight else (5 if tight else 8),
        "gap_sep": 4 if ultra_tight else (5 if tight else 8),
        "gap_c": 4 if ultra_tight else (5 if tight else 6),
        "compact_start_all": avail_w < 680,
    }


def compute_details_layout_metrics(
    win_w: int,
    win_h: int,
    cw: int,
    ch: int,
    sb_vis: bool,
    sb_w: int,
    details_w: int,
) -> dict[str, Any]:
    """Single source of truth for docked vs narrow-overlay Details panel geometry."""
    rx_rel = (sb_w + 16) if sb_vis else 0
    rx = 16 + rx_rel
    avail = max(120, cw - rx_rel)
    vlay = compute_right_vertical_layout(win_h)
    tc_y = vlay["tc_y"]
    tc_y_rel = max(0, tc_y - 16)
    overlay_mode = (win_w < DETAILS_DOCK_MIN_WIN_W) or ((avail - (DETAILS_PANEL_WIDTH + 16)) < DETAILS_CENTER_MIN_W)

    if details_w <= 0:
        return {
            "open": False,
            "overlay": overlay_mode,
            "rx_rel": rx_rel,
            "rx": rx,
            "center_w": avail,
            "det_w": 0,
            "det_x_rel": cw,
            "det_y_rel": 0,
            "det_x": 16 + cw,
            "det_y": 16,
            "det_h": ch,
            "gap": 0,
        }

    if overlay_mode:
        det_w = min(int(details_w), max(180, avail - 16))
        det_x_rel = cw - det_w
        det_y_rel = min(tc_y_rel, max(0, ch - 140))
        det_h = max(120, ch - det_y_rel)
        return {
            "open": True,
            "overlay": True,
            "rx_rel": rx_rel,
            "rx": rx,
            "center_w": avail,
            "det_w": det_w,
            "det_x_rel": det_x_rel,
            "det_y_rel": det_y_rel,
            "det_x": 16 + det_x_rel,
            "det_y": 16 + det_y_rel,
            "det_h": det_h,
            "gap": 0,
        }

    eff_w = max(0, int(details_w))
    gap = min(16, int(round(16 * eff_w / max(1, DETAILS_PANEL_WIDTH))))
    center_w = max(160, avail - eff_w - gap)
    det_x_rel = cw - eff_w
    return {
        "open": True,
        "overlay": False,
        "rx_rel": rx_rel,
        "rx": rx,
        "center_w": center_w,
        "det_w": eff_w,
        "det_x_rel": det_x_rel,
        "det_y_rel": 0,
        "det_x": 16 + det_x_rel,
        "det_y": 16,
        "det_h": max(120, ch),
        "gap": gap,
    }


def compute_transfer_strip_height(win_h: int) -> int:
    """Single source of truth for Transfer Strip height (compact 1-row at small window height < 560px)."""
    if win_h <= 0:
        return 92
    return 52 if win_h < 560 else 92


def compute_right_vertical_layout(win_h: int) -> dict[str, int]:
    """Single source of truth for vertical Y geometry of the right pane (both live UI and resize overlay)."""
    strip_h = compute_transfer_strip_height(win_h)
    strip_y = 70
    strip_bot = strip_y + strip_h
    ctx_y = strip_bot + 14
    ctx_mid_y = ctx_y + 16
    tc_y = ctx_y + 32 + 12
    return {
        "strip_y": strip_y,
        "strip_h": strip_h,
        "strip_bot": strip_bot,
        "ctx_y": ctx_y,
        "ctx_mid_y": ctx_mid_y,
        "tc_y": tc_y,
    }


def format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    elif num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    elif num_bytes < 1024 * 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.1f} MB"
    else:
        return f"{num_bytes / (1024 * 1024 * 1024):.2f} GB"


def get_file_type_glyph(category: str, filename: str = "") -> str:
    """Returns a modern semantic glyph matching the file category and extension."""
    c = category.lower()
    fn = filename.lower()
    if "video" in c or fn.endswith((".mp4", ".mkv", ".webm", ".avi", ".mov", ".flv")):
        return "🎬"
    elif "musik" in c or "audio" in c or fn.endswith((".mp3", ".m4a", ".flac", ".wav", ".aac", ".ogg")):
        return "🎵"
    elif "gambar" in c or "image" in c or fn.endswith((".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".ico", ".avif")):
        return "🖼️"
    elif "program" in c or fn.endswith((".exe", ".msi", ".iso", ".bat", ".cmd")):
        return "📦"
    elif "dokumen" in c or fn.endswith((".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt")):
        return "📄"
    elif "kompres" in c or "zip" in c or fn.endswith((".zip", ".rar", ".7z", ".tar", ".gz", ".bz2")):
        return "🗜️"
    return "📄"
