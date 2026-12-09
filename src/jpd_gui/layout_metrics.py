"""Pure responsive layout geometry metrics, sidebar width constants, and byte/glyph formatters."""

from __future__ import annotations

from typing import Any

SIDEBAR_WIDTH_EXPANDED = 232
SIDEBAR_WIDTH_COMPACT = 56
DETAILS_PANEL_WIDTH = 296
DETAILS_DOCK_MIN_WIN_W = 900
DETAILS_CENTER_MIN_W = 420


def scale_dim(val: int, scale: float = 1.0) -> int:
    """Scales an integer pixel dimension cleanly while preserving exact identity at 100% DPI."""
    if abs(scale - 1.0) < 0.01:
        return int(val)
    if val == 0:
        return 0
    sign = -1 if val < 0 else 1
    return sign * max(1, int(round(abs(val) * scale)))


def get_sidebar_width_expanded(scale: float = 1.0) -> int:
    return scale_dim(SIDEBAR_WIDTH_EXPANDED, scale)


def get_sidebar_width_compact(scale: float = 1.0) -> int:
    return scale_dim(SIDEBAR_WIDTH_COMPACT, scale)


def get_details_panel_width(scale: float = 1.0) -> int:
    return scale_dim(DETAILS_PANEL_WIDTH, scale)


def compute_header_layout(
    header_w: int,
    title_w: int,
    add_w: int,
    opts_w: int = 38,
    scale: float = 1.0,
) -> tuple[int, int]:
    """Single source of truth for header title font size and responsive Search width."""
    title_font_sz = 14 if header_w < scale_dim(620, scale) else 16
    avail = header_w - title_w - add_w - opts_w - scale_dim(28, scale)
    min_search = scale_dim(78, scale) if header_w < scale_dim(540, scale) else scale_dim(135, scale)
    search_w = max(min_search, min(scale_dim(260, scale), avail))
    return title_font_sz, search_w


def compute_contextual_bar_metrics(avail_w: int, scale: float = 1.0) -> dict[str, Any]:
    """Single source of truth for contextual bar padding, gaps, & compact Start-all mode.

    At narrow center widths (< 680*scale px), btn_start_all_queued switches to compact icon-only
    mode while preserving its full tooltip so no toolbar item clips or overflows the right edge.
    """
    ultra_tight = avail_w < scale_dim(490, scale)
    tight = avail_w < scale_dim(580, scale)
    return {
        "btn_padx": scale_dim(5 if ultra_tight else (7 if tight else 11), scale),
        "gap_sel": scale_dim(4 if ultra_tight else (6 if tight else 10), scale),
        "gap_p": scale_dim(4 if tight else 6, scale),
        "gap_d": scale_dim(4 if ultra_tight else (5 if tight else 8), scale),
        "gap_sep": scale_dim(4 if ultra_tight else (5 if tight else 8), scale),
        "gap_c": scale_dim(4 if ultra_tight else (5 if tight else 6), scale),
        "compact_start_all": avail_w < scale_dim(680, scale),
    }


def compute_details_layout_metrics(
    win_w: int,
    win_h: int,
    cw: int,
    ch: int,
    sb_vis: bool,
    sb_w: int,
    details_w: int,
    scale: float = 1.0,
) -> dict[str, Any]:
    """Single source of truth for docked vs narrow-overlay Details panel geometry."""
    outer_pad = scale_dim(16, scale)
    det_full_w = get_details_panel_width(scale)
    dock_min_w = scale_dim(DETAILS_DOCK_MIN_WIN_W, scale)
    center_min_w = scale_dim(DETAILS_CENTER_MIN_W, scale)

    rx_rel = (sb_w + outer_pad) if sb_vis else 0
    rx = outer_pad + rx_rel
    avail = max(scale_dim(120, scale), cw - rx_rel)
    vlay = compute_right_vertical_layout(win_h, scale=scale)
    tc_y = vlay["tc_y"]
    tc_y_rel = max(0, tc_y - outer_pad)
    overlay_mode = (win_w < dock_min_w) or ((avail - (det_full_w + outer_pad)) < center_min_w)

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
            "det_x": outer_pad + cw,
            "det_y": outer_pad,
            "det_h": ch,
            "gap": 0,
        }

    if overlay_mode:
        det_w = min(int(details_w), max(scale_dim(180, scale), avail - outer_pad))
        det_x_rel = cw - det_w
        det_y_rel = min(tc_y_rel, max(0, ch - scale_dim(140, scale)))
        det_h = max(scale_dim(120, scale), ch - det_y_rel)
        return {
            "open": True,
            "overlay": True,
            "rx_rel": rx_rel,
            "rx": rx,
            "center_w": avail,
            "det_w": det_w,
            "det_x_rel": det_x_rel,
            "det_y_rel": det_y_rel,
            "det_x": outer_pad + det_x_rel,
            "det_y": outer_pad + det_y_rel,
            "det_h": det_h,
            "gap": 0,
        }

    eff_w = max(0, int(details_w))
    gap = min(outer_pad, int(round(outer_pad * eff_w / max(1, det_full_w))))
    center_w = max(scale_dim(160, scale), avail - eff_w - gap)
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
        "det_x": outer_pad + det_x_rel,
        "det_y": outer_pad,
        "det_h": max(scale_dim(120, scale), ch),
        "gap": gap,
    }


def compute_transfer_strip_height(win_h: int, scale: float = 1.0) -> int:
    """Single source of truth for Transfer Strip height (compact 1-row at small window height)."""
    if win_h <= 0:
        return scale_dim(92, scale)
    return scale_dim(52, scale) if win_h < scale_dim(560, scale) else scale_dim(92, scale)


def compute_right_vertical_layout(win_h: int, scale: float = 1.0) -> dict[str, int]:
    """Single source of truth for vertical Y geometry of the right pane (both live UI and resize overlay)."""
    strip_h = compute_transfer_strip_height(win_h, scale=scale)
    outer_pad = scale_dim(16, scale)
    header_h = scale_dim(40, scale)
    header_gap = scale_dim(14, scale)
    strip_y = outer_pad + header_h + header_gap
    strip_bot = strip_y + strip_h
    ctx_y = strip_bot + scale_dim(14, scale)
    ctx_h = scale_dim(32, scale)
    ctx_mid_y = ctx_y + (ctx_h // 2)
    tc_y = ctx_y + ctx_h + scale_dim(12, scale)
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
