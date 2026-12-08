import ctypes
import logging
import os
import re
import shutil
import sys
import math
import threading
import time
import urllib.parse
import weakref
from collections import deque
from typing import Optional, Any

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import tkinter.font as tkfont

from jpd_core.engine import DownloadEngine, DownloadResult
from jpd_core.error_messages import (
    classify_user_error,
    contains_sensitive_or_raw_details,
    format_user_error,
    log_download_error,
)
from jpd_core.security import (
    DANGEROUS_EXEC_EXTS,
    DOCUMENT_OR_MEDIA_DECOY_EXTS,
    RISKY_SCRIPT_OR_SHORTCUT_EXTS,
    InvalidDownloadUrlError,
    UnsafePathError,
    apply_mark_of_the_web,
    detect_download_category,
    evaluate_filename_security,
    get_filename_warning_severity,
    get_filename_warning_tier,
    resolve_safe_output_path,
    sanitize_client_filename,
    validate_client_category,
    validate_download_url,
    verify_directory_not_reparse,
    verify_existing_file_in_dir,
)
from jpd_scheduler.queue import DownloadQueue, DownloadTask, TaskStatus
from jpd_server.server import LocalDownloadServer
from jpd_gui.dialogs import (
    AddUrlDialog,
    DownloadInfoDialog,
    DialogAction,
    DownloadProgressDialog,
    DownloadCompleteDialog,
    OptionsDialog,
)
from jpd_gui.settings import settings
from jpd_gui.i18n import (
    tr,
    get_current_lang,
    format_size_id,
    format_time_left,
    get_category_display_name,
    get_canonical_category_key,
)
from jpd_gui.glass_table import GlassTableView
from jpd_gui.theme import (
    THEME,
    drain_deferred_tk_gc,
    GLASS_FILL_RGBA,
    GLASS_BORDER_RGBA,
    TABLE_SURFACE_RGBA,
    SUNKEN_SURFACE_RGBA,
    setup_global_ttk_theme,
    create_modern_button,
    draw_round_rectangle,
    round_rectangle_points,
    draw_liquid_glass_panel,
    RADIUS_SM,
    RADIUS_MD,
    RADIUS_LG,
    RADIUS_XL,
    RADIUS_PANEL,
    RADIUS_BTN,
    get_hd_icon_image,
    apply_window_icon,
    apply_dark_titlebar,
    bind_dark_titlebar_lifecycle,
    _apply_win32_native_icon,
    get_app_png_path,
    interpolate_color,
    is_reduced_motion,
    is_opaque_mode,
    is_keyboard_focus_visible,
    mark_focus_visible,
    AmbientMeshEngine,
    GlassSearchEntry,
    GlassThinScrollbar,
    scale_px,
    get_widget_root_coords,
    get_window_dpi,
    Tooltip,
    render_button_rgba,
    FONT_DISPLAY,
    FONT_FAMILY,
    FONT_TITLE,
    FONT_HEADING,
    FONT_BODY,
    FONT_SMALL,
    FONT_CODE,
)
from jpd_gui.details_panel import (
    DETAILS_CENTER_MIN_W,
    DETAILS_DOCK_MIN_WIN_W,
    DETAILS_PANEL_WIDTH,
    LiquidGlassDetailsPanel,
    build_details_snapshot,
    paint_details_surface,
    render_details_bitmaps,
    warm_details_fonts,
)

if sys.platform == "win32":
    from ctypes import wintypes as _wt
    _WIN_USER32 = ctypes.WinDLL("user32", use_last_error=False)
    _WIN_GDI32 = ctypes.WinDLL("gdi32", use_last_error=False)
    _WIN_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=False)
    _WIN_EVENT_PROC = ctypes.WINFUNCTYPE(
        None, _wt.HANDLE, _wt.DWORD, _wt.HWND, _wt.LONG, _wt.LONG, _wt.DWORD, _wt.DWORD
    )
    _WIN_USER32.SetWinEventHook.argtypes = [
        _wt.DWORD, _wt.DWORD, _wt.HMODULE, _WIN_EVENT_PROC, _wt.DWORD, _wt.DWORD, _wt.DWORD
    ]
    _WIN_USER32.SetWinEventHook.restype = _wt.HANDLE
    _WIN_USER32.UnhookWinEvent.argtypes = [_wt.HANDLE]
    _WIN_USER32.UnhookWinEvent.restype = _wt.BOOL

    class _OWBitmapInfoHeader(ctypes.Structure):
        _fields_ = [
            ("biSize", _wt.DWORD),
            ("biWidth", _wt.LONG),
            ("biHeight", _wt.LONG),
            ("biPlanes", _wt.WORD),
            ("biBitCount", _wt.WORD),
            ("biCompression", _wt.DWORD),
            ("biSizeImage", _wt.DWORD),
            ("biXPelsPerMeter", _wt.LONG),
            ("biYPelsPerMeter", _wt.LONG),
            ("biClrUsed", _wt.DWORD),
            ("biClrImportant", _wt.DWORD),
        ]

    class _OWBitmapInfo(ctypes.Structure):
        _fields_ = [("bmiHeader", _OWBitmapInfoHeader), ("bmiColors", _wt.DWORD * 3)]
else:
    _WIN_USER32 = None
    _WIN_GDI32 = None
    _WIN_KERNEL32 = None
    _WIN_EVENT_PROC = None


_OV_ALPHA_MASK_CACHE: dict[tuple[int, int, int, int], Any] = {}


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


def _capture_root_client_pil(root: tk.Tk, max_h: Optional[int] = None) -> Optional[Any]:
    """Captures the root window client area once via Win32 PrintWindow (RGB PIL Image)."""
    if sys.platform != "win32" or _WIN_USER32 is None or _WIN_GDI32 is None:
        return None
    try:
        from PIL import Image

        f_str = root.wm_frame()
        hwnd = int(f_str, 16) if (f_str and f_str != "0x0") else (_WIN_USER32.GetParent(root.winfo_id()) or root.winfo_id())
        if not hwnd or not _WIN_USER32.IsWindow(hwnd):
            return None

        rect = _wt.RECT()
        _WIN_USER32.GetWindowRect(hwnd, ctypes.byref(rect))
        w = max(1, rect.right - rect.left)
        h = max(1, rect.bottom - rect.top)
        hdc_win = _WIN_USER32.GetWindowDC(hwnd)
        if not hdc_win:
            return None
        hdc_mem = _WIN_GDI32.CreateCompatibleDC(hdc_win)
        hbmp = _WIN_GDI32.CreateCompatibleBitmap(hdc_win, w, h)
        old = _WIN_GDI32.SelectObject(hdc_mem, hbmp)
        try:
            ok = _WIN_USER32.PrintWindow(hwnd, hdc_mem, 2)
            if not ok:
                _WIN_USER32.PrintWindow(hwnd, hdc_mem, 0)
            bmi = _OWBitmapInfo()
            bmi.bmiHeader.biSize = ctypes.sizeof(_OWBitmapInfoHeader)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = 0
            buf = ctypes.create_string_buffer(w * h * 4)
            _WIN_GDI32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
            full = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
            full.load()
        finally:
            _WIN_GDI32.SelectObject(hdc_mem, old)
            _WIN_GDI32.DeleteObject(hbmp)
            _WIN_GDI32.DeleteDC(hdc_mem)
            _WIN_USER32.ReleaseDC(hwnd, hdc_win)

        pt = _wt.POINT(0, 0)
        _WIN_USER32.ClientToScreen(root.winfo_id(), ctypes.byref(pt))
        crect = _wt.RECT()
        _WIN_USER32.GetClientRect(root.winfo_id(), ctypes.byref(crect))
        cx = max(0, pt.x - rect.left)
        cy = max(0, pt.y - rect.top)
        cw = max(1, crect.right - crect.left)
        ch = max(1, crect.bottom - crect.top)
        crop_h = ch if max_h is None else min(ch, max(1, int(max_h)))
        return full.crop((cx, cy, min(w, cx + cw), min(h, cy + crop_h)))
    except Exception:
        return None


def _get_rounded_alpha_mask(w: int, h: int, r: int, inset: int = 1) -> Any:
    """Cached 4x SSAA quadratic-spline rounded-rectangle alpha mask matching Tk draw_round_rectangle."""
    from PIL import Image, ImageDraw

    w = max(2, int(w))
    h = max(2, int(h))
    inset = max(0, min(inset, (min(w, h) // 2) - 1))
    r = max(1, min(int(r), max(1, (min(w, h) - inset) // 2)))
    key = (w, h, r, inset)
    cached = _OV_ALPHA_MASK_CACHE.get(key)
    if cached is not None:
        return cached
    scale = 4
    sw, sh = w * scale, h * scale
    m = Image.new("L", (sw, sh), 0)
    d = ImageDraw.Draw(m)
    # Match Tk draw_round_rectangle(inset, inset, w - inset, h - inset) inclusive pixel bounds [inset .. w-1]
    x1 = float(inset * scale)
    y1 = float(inset * scale)
    x2 = float(sw - 1) if inset <= 1 else float((w - inset + 1) * scale - 1)
    y2 = float(sh - 1) if inset <= 1 else float((h - inset + 1) * scale - 1)
    # Tk create_polygon(..., smooth=True) spans corner midpoint-to-midpoint = 0.5 * r
    sr = float(r * scale) * 0.5

    def _qbez(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], steps: int = 10):
        pts = []
        for i in range(steps + 1):
            t = i / steps
            u = 1.0 - t
            pts.append((u * u * p0[0] + 2.0 * u * t * p1[0] + t * t * p2[0], u * u * p0[1] + 2.0 * u * t * p1[1] + t * t * p2[1]))
        return pts

    poly = (
        _qbez((x1 + sr, y1), (x1, y1), (x1, y1 + sr))
        + _qbez((x1, y2 - sr), (x1, y2), (x1 + sr, y2))
        + _qbez((x2 - sr, y2), (x2, y2), (x2, y2 - sr))
        + _qbez((x2, y1 + sr), (x2, y1), (x2 - sr, y1))
    )
    d.polygon(poly, fill=255)
    out = m.resize((w, h), Image.Resampling.BOX)
    if len(_OV_ALPHA_MASK_CACHE) > 96:
        _OV_ALPHA_MASK_CACHE.clear()
    _OV_ALPHA_MASK_CACHE[key] = out
    return out


_render_button_rgba_fallback = render_button_rgba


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


def _bind_redraw_cleanup(widget: tk.Widget, *attrs: str):
    """Binds a widget-scoped <Destroy> cleanup cancelling pending after() timer attributes."""
    names = attrs or ("_redraw_debounce_id",)

    def _on_destroy(event=None):
        if event is not None and getattr(event, "widget", None) is not widget:
            return
        for attr in names:
            aid = getattr(widget, attr, None)
            if aid is not None:
                try:
                    widget.after_cancel(aid)
                except Exception:
                    pass
                setattr(widget, attr, None)

    widget.bind("<Destroy>", _on_destroy, add="+")


class _CanvasTextAdapter:
    """Lightweight adapter mimicking a tk.Label interface for pure Canvas text items,
    with built-in smooth rolling / count-up animation for numeric stats."""

    def __init__(self, canvas: tk.Canvas, item_id: int, width_fn: Optional[Any] = None):
        self.canvas = canvas
        self.item_id = item_id
        self._width_fn = width_fn
        self._cur_val = ""
        self._raw_val = ""
        self._val_font: Optional[Any] = None
        self._anim_id: Optional[str] = None

    def config(self, **kwargs):
        self.configure(**kwargs)

    def configure(self, **kwargs):
        for k, v in kwargs.items():
            if k == "text":
                raw_str = str(v)
                self._raw_val = raw_str
                new_str = raw_str
                old_str = self._cur_val or (self.canvas.itemcget(self.item_id, "text") if self.canvas.winfo_exists() else "")
                # Truncate text to fit card width (with ellipsis) if canvas is a TactileCard / StatBar pod
                try:
                    card_w = int(self._width_fn()) if self._width_fn is not None else (
                        self.canvas.winfo_width() if hasattr(self.canvas, "winfo_width") else 0
                    )
                except Exception:
                    card_w = 0
                if card_w > 0:
                    new_str = self._truncate_for_card(new_str, card_w)
                self._cur_val = new_str
                if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST") or not self.canvas.winfo_exists():
                    self.canvas.itemconfigure(self.item_id, text=new_str)
                else:
                    self._animate_rolling_text(old_str, new_str)
            elif k in ("fg", "foreground", "val_fg"):
                self.canvas.itemconfigure(self.item_id, fill=v)
            elif k == "font":
                self.canvas.itemconfigure(self.item_id, font=v)

    def _animate_rolling_text(self, old_text: str, new_text: str):
        if self._anim_id is not None:
            try:
                self.canvas.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None

        if old_text == new_text:
            self.canvas.itemconfigure(self.item_id, text=new_text)
            return

        import re
        old_m = re.search(r"(\d+(?:\.\d+)?)", old_text)
        new_m = re.search(r"(\d+(?:\.\d+)?)", new_text)

        if not old_m or not new_m:
            self.canvas.itemconfigure(self.item_id, text=new_text)
            return

        try:
            start_num = float(old_m.group(1))
            target_num = float(new_m.group(1))
        except ValueError:
            self.canvas.itemconfigure(self.item_id, text=new_text)
            return

        prefix = new_text[: new_m.start(1)]
        suffix = new_text[new_m.end(1) :]
        is_float = "." in new_m.group(1)

        steps = 5

        def _step(step_idx: int):
            self._anim_id = None
            if not self.canvas.winfo_exists():
                return
            t = (step_idx + 1) / steps
            cur_num = start_num + (target_num - start_num) * t
            fmt_num = f"{cur_num:.1f}" if is_float else f"{int(round(cur_num))}"
            interp_text = f"{prefix}{fmt_num}{suffix}"
            try:
                self.canvas.itemconfigure(self.item_id, text=interp_text)
            except Exception:
                pass
            if step_idx + 1 < steps:
                self._anim_id = self.canvas.after(30, lambda: _step(step_idx + 1))
            else:
                try:
                    self.canvas.itemconfigure(self.item_id, text=new_text)
                except Exception:
                    pass

        _step(0)

    def _truncate_for_card(self, text: str, card_width: int) -> str:
        """Truncate text with ellipsis so it fits inside the card width."""
        try:
            if not text or card_width < 40:
                return text
            max_text_width = card_width - 36  # left 18 + right 18 padding
            if self._val_font is None:
                self._val_font = tkfont.Font(root=self.canvas, font=(FONT_DISPLAY, 12, "bold"))
            val_font = self._val_font
            if val_font.measure(text) <= max_text_width:
                return text
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if val_font.measure(text[:mid] + "…") <= max_text_width:
                    lo = mid
                else:
                    hi = mid - 1
            return text[:lo] + "…"
        except Exception:
            return text

    def cget(self, key: str):
        if key == "text":
            return self._cur_val or (self.canvas.itemcget(self.item_id, "text") if self.canvas.winfo_exists() else "")
        elif key in ("fg", "foreground"):
            return self.canvas.itemcget(self.item_id, "fill")
        return ""


def _is_window_resizing(widget: Any) -> bool:
    try:
        return bool(getattr(widget.winfo_toplevel(), "_window_resizing", False))
    except Exception:
        return False


def _ensure_drag_frame_items(
    canvas: tk.Canvas,
    w: int,
    h: int,
    r: int,
    border_rgba: tuple[int, int, int, int],
) -> None:
    """Maintains persistent 3x-SSAA corner cutouts + 4 hairline border items for 60+ FPS drag."""
    opaque = is_opaque_mode()
    cutouts_map = getattr(canvas, "_drag_cutouts", None)
    if cutouts_map is None:
        cutouts_map = {}
        canvas._drag_cutouts = cutouts_map  # type: ignore[attr-defined]
    ckey = (r, border_rgba, opaque)
    data = cutouts_map.get(ckey)
    if data is None:
        data = AmbientMeshEngine.get_shared().get_corner_cutout_overlays(
            r=r,
            outer_hex=THEME["bg_dark"],
            border_rgba=border_rgba,
            specular=True,
            caustic=False,
            master=canvas,
        )
        cutouts_map[ckey] = data
    p_tl, p_tr, p_bl, p_br, top_hex, bot_hex, border_hex, pad = data

    items = getattr(canvas, "_drag_frame_items", None)
    if items is None:
        items = {
            "tl": canvas.create_image(0, 0, image=p_tl, anchor=tk.NW, tags="drag_frame"),
            "tr": canvas.create_image(max(0, w - pad), 0, image=p_tr, anchor=tk.NW, tags="drag_frame"),
            "bl": canvas.create_image(0, max(0, h - pad), image=p_bl, anchor=tk.NW, tags="drag_frame"),
            "br": canvas.create_image(max(0, w - pad), max(0, h - pad), image=p_br, anchor=tk.NW, tags="drag_frame"),
            "top": canvas.create_line(pad, 0, max(pad, w - pad), 0, fill=top_hex, width=1, tags="drag_frame"),
            "bot": canvas.create_line(pad, h - 1, max(pad, w - pad), h - 1, fill=bot_hex, width=1, tags="drag_frame"),
            "left": canvas.create_line(0, pad, 0, max(pad, h - pad), fill=border_hex, width=1, tags="drag_frame"),
            "right": canvas.create_line(w - 1, pad, w - 1, max(pad, h - pad), fill=border_hex, width=1, tags="drag_frame"),
            "ckey": None,
        }
        canvas._drag_frame_items = items  # type: ignore[attr-defined]
    else:
        if items.get("ckey") != ckey:
            canvas.itemconfigure(items["tl"], image=p_tl)
            canvas.itemconfigure(items["tr"], image=p_tr)
            canvas.itemconfigure(items["bl"], image=p_bl)
            canvas.itemconfigure(items["br"], image=p_br)
            canvas.itemconfigure(items["top"], fill=top_hex)
            canvas.itemconfigure(items["bot"], fill=bot_hex)
            canvas.itemconfigure(items["left"], fill=border_hex)
            canvas.itemconfigure(items["right"], fill=border_hex)
        canvas.coords(items["tl"], 0, 0)
        canvas.coords(items["tr"], max(0, w - pad), 0)
        canvas.coords(items["bl"], 0, max(0, h - pad))
        canvas.coords(items["br"], max(0, w - pad), max(0, h - pad))
        canvas.coords(items["top"], pad, 0, max(pad, w - pad), 0)
        canvas.coords(items["bot"], pad, h - 1, max(pad, w - pad), h - 1)
        canvas.coords(items["left"], 0, pad, 0, max(pad, h - pad))
        canvas.coords(items["right"], w - 1, pad, w - 1, max(pad, h - pad))
        canvas.itemconfigure("drag_frame", state="normal")
    items["ckey"] = ckey
    canvas.tag_raise("drag_frame", "card_bg")


def _render_panel_glass_bg(
    canvas: tk.Canvas,
    w: int,
    h: int,
    r: int,
    tint_rgba: tuple[int, int, int, int] = GLASS_FILL_RGBA,
    border_rgba: tuple[int, int, int, int] = GLASS_BORDER_RGBA,
    fast: bool = False,
    force: bool = False,
    cache_attr: str = "_panel_cache_key",
) -> bool:
    """Renders or reuses a rounded Liquid Glass panel PhotoImage on `canvas`
    with zero-flicker persistent card_bg item updates and cutout+RGB drag previews."""
    try:
        from PIL import ImageTk

        opaque = is_opaque_mode()
        resizing = _is_window_resizing(canvas) and not force
        prev_key = getattr(canvas, cache_attr, None)
        old_bg = canvas.find_withtag("card_bg")
        has_bg = bool(old_bg)

        engine = AmbientMeshEngine.get_shared()
        if resizing and not fast:
            rkey = ("drag_frame", w, h, r, opaque)
            if prev_key == rkey and getattr(canvas, "_panel_photo", None) is not None and has_bg:
                return True

            dkey = getattr(canvas, "_drag_bg_key", None)
            rx, ry, _, _ = get_widget_root_coords(canvas)
            qrx = (rx // 16) * 16
            qry = (ry // 16) * 16
            reuse_bg = (
                has_bg
                and dkey is not None
                and dkey[0] >= w
                and dkey[1] >= h
                and dkey[2] == tint_rgba
                and dkey[3] == opaque
            )
            if not reuse_bg or getattr(canvas, "_panel_photo", None) is None:
                step_w = ((w + 127) // 128) * 128
                step_h = ((h + 127) // 128) * 128
                canvas._panel_photo = engine.create_glass_backdrop(  # type: ignore[attr-defined]
                    w=step_w,
                    h=step_h,
                    root_x=qrx,
                    root_y=qry,
                    tint_rgba=tint_rgba,
                    master=canvas,
                )
                canvas._drag_bg_key = (step_w, step_h, tint_rgba, opaque)  # type: ignore[attr-defined]
                if len(old_bg) == 1 and canvas.type(old_bg[0]) == "image":
                    canvas.coords(old_bg[0], 0, 0)
                    canvas.itemconfigure(old_bg[0], image=canvas._panel_photo)  # type: ignore[attr-defined]
                else:
                    canvas.create_image(0, 0, image=canvas._panel_photo, anchor=tk.NW, tags="card_bg")  # type: ignore[attr-defined]
                    if old_bg:
                        canvas.delete(*old_bg)
                canvas.tag_lower("card_bg")

            _ensure_drag_frame_items(canvas, w, h, r, border_rgba)
            setattr(canvas, cache_attr, rkey)
            return True

        rx, ry, _, _ = get_widget_root_coords(canvas)
        qrx = (rx // 16) * 16
        qry = (ry // 16) * 16
        key = (w, h, qrx, qry, fast, opaque)
        if not force and key == prev_key and getattr(canvas, "_panel_photo", None) is not None and has_bg:
            if getattr(canvas, "_drag_frame_items", None) is not None:
                canvas.itemconfigure("drag_frame", state="hidden")
            return True
        pil_im = engine.create_glass_panel_pil(
            w=w, h=h, r=r, root_x=qrx, root_y=qry,
            tint_rgba=tint_rgba, border_rgba=border_rgba, specular=True, caustic=False, fast=fast,
            opaque_bg=(10, 13, 20),
        )
        canvas._panel_pil = pil_im  # type: ignore[attr-defined]
        canvas._panel_photo = ImageTk.PhotoImage(pil_im, master=canvas)  # type: ignore[attr-defined]
        canvas._drag_bg_key = None  # type: ignore[attr-defined]
        setattr(canvas, cache_attr, key)

        if getattr(canvas, "_drag_frame_items", None) is not None:
            canvas.itemconfigure("drag_frame", state="hidden")
        if len(old_bg) == 1 and canvas.type(old_bg[0]) == "image":
            canvas.coords(old_bg[0], 0, 0)
            canvas.itemconfigure(old_bg[0], image=canvas._panel_photo)  # type: ignore[attr-defined]
        else:
            canvas.create_image(0, 0, image=canvas._panel_photo, anchor=tk.NW, tags="card_bg")  # type: ignore[attr-defined]
            if old_bg:
                canvas.delete(*old_bg)
        canvas.tag_lower("card_bg")
        return True
    except Exception:
        setattr(canvas, cache_attr, None)
        return False


logger = logging.getLogger(__name__)


def _apply_canvas_glass_backdrop(canvas: tk.Canvas, tint_rgba: tuple[int, int, int, int] = GLASS_FILL_RGBA) -> bool:
    """Renders a coordinate-aligned AmbientMeshEngine backdrop onto a Canvas without rounded mask/border."""
    try:
        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w < 4 or h < 4:
            return False
        top = canvas.winfo_toplevel()
        rx, ry, _, _ = get_widget_root_coords(canvas)
        sliding = bool(getattr(top, "_sidebar_animating", False))
        resizing = bool(getattr(top, "_window_resizing", False))
        opaque = is_opaque_mode()
        prev_key = getattr(canvas, "_bg_mesh_key", None)
        qrx = (rx // 16) * 16
        qry = (ry // 16) * 16
        req_w = max(w, 210) if sliding else w
        qw = ((req_w + 15) // 16) * 16
        qh = ((h + 15) // 16) * 16
        has_bg = canvas.find_withtag("bg_mesh")
        if sliding and prev_key is not None and has_bg:
            pw, ph, prx, pry, ptint, popq = prev_key
            if pw >= w and ph >= h and abs(prx - qrx) <= 16 and abs(pry - qry) <= 16 and ptint == tint_rgba and popq == opaque:
                canvas.tag_lower("bg_mesh")
                return True
        if resizing and prev_key is not None and has_bg:
            pw, ph, prx, pry, ptint, popq = prev_key
            if pw >= w and ph >= h and ptint == tint_rgba and popq == opaque:
                canvas.tag_lower("bg_mesh")
                return True
        if resizing:
            qw = ((req_w + 127) // 128) * 128
            qh = ((h + 127) // 128) * 128
        key = (qw, qh, qrx, qry, tint_rgba, opaque)
        if key != prev_key or getattr(canvas, "_bg_mesh_photo", None) is None:
            canvas._bg_mesh_photo = AmbientMeshEngine.get_shared().create_glass_backdrop(  # type: ignore[attr-defined]
                w=qw,
                h=qh,
                root_x=qrx,
                root_y=qry,
                tint_rgba=tint_rgba,
                master=canvas,
            )
            canvas._bg_mesh_key = key  # type: ignore[attr-defined]
            if len(has_bg) == 1 and canvas.type(has_bg[0]) == "image":
                canvas.itemconfigure(has_bg[0], image=canvas._bg_mesh_photo)  # type: ignore[attr-defined]
            else:
                canvas.create_image(0, 0, image=canvas._bg_mesh_photo, anchor=tk.NW, tags="bg_mesh")  # type: ignore[attr-defined]
                if has_bg:
                    canvas.delete(*has_bg)
            canvas.tag_lower("bg_mesh")
        else:
            canvas.tag_lower("bg_mesh")
        return True
    except Exception:
        return False


class _CanvasTextWidgetAdapter:
    """Adapter exposing Label-like config/cget/place/pack API for pure Canvas text items."""

    def __init__(self, canvas: tk.Canvas, item_id: int, text: str = "", fg: str = "#ffffff"):
        self.canvas = canvas
        self.item_id = item_id
        self._text = text
        self._fg = fg
        self._visible = True

    def config(self, **kwargs):
        self.configure(**kwargs)

    def configure(self, **kwargs):
        for k, v in kwargs.items():
            if k == "text":
                self._text = str(v)
                try:
                    self.canvas.itemconfigure(self.item_id, text=self._text)
                except Exception:
                    pass
            elif k in ("fg", "foreground"):
                self._fg = str(v)
                try:
                    self.canvas.itemconfigure(self.item_id, fill=self._fg)
                except Exception:
                    pass
            elif k == "font":
                try:
                    self.canvas.itemconfigure(self.item_id, font=v)
                except Exception:
                    pass

    def cget(self, key: str):
        if key == "text":
            return self._text
        if key in ("fg", "foreground"):
            return self._fg
        return ""

    def place(self, x: Optional[int] = None, y: Optional[int] = None, **_kwargs):
        self._visible = True
        try:
            self.canvas.itemconfigure(self.item_id, state="normal")
            if x is not None and y is not None:
                self.canvas.coords(self.item_id, x, y)
        except Exception:
            pass

    def place_forget(self):
        self._visible = False
        try:
            self.canvas.itemconfigure(self.item_id, state="hidden")
        except Exception:
            pass

    def pack(self, **_kwargs):
        self._visible = True
        try:
            self.canvas.itemconfigure(self.item_id, state="normal")
        except Exception:
            pass

    def pack_forget(self):
        self._visible = False
        try:
            self.canvas.itemconfigure(self.item_id, state="hidden")
        except Exception:
            pass


class GlassButtonCanvas(tk.Canvas):
    """Rounded translucent Liquid Glass button with coordinate-aligned mesh corners."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Optional[Any] = None,
        width: int = 30,
        height: int = 30,
        radius: int = 8,
        font: Any = (FONT_FAMILY, 8),
        tooltip: Optional[str] = None,
        tint_rgba: tuple[int, int, int, int] = GLASS_FILL_RGBA,
        fill_normal: str = "#151b26",
        fill_hover: str = "#1d2534",
        border_normal: str = THEME["border"],
        border_hover: str = THEME["accent_glow"],
        icon: Optional[str] = None,
        takefocus: bool = True,
    ):
        bg_col = parent.cget("bg") if hasattr(parent, "cget") else THEME["tree_bg"]
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=bg_col,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=takefocus,
        )
        self._text = text
        self.command = command
        self.radius = radius
        self.font = font
        self.tint_rgba = tint_rgba
        self.fill_normal = fill_normal
        self.fill_hover = fill_hover
        self.border_normal = border_normal
        self.border_hover = border_hover
        self.icon = icon
        self._icon_photo: Optional[Any] = None
        self._icon_photos: dict[tuple[str, int], Any] = {}
        self._meas_cache: dict[tuple[str, Any], int] = {}
        self._btn_font_obj: Optional[Any] = None
        self._btn_cache_key: Optional[tuple[Any, ...]] = None
        self._hovered = False
        self._pressed = False
        self._focused = False
        self._fade_alpha: Optional[float] = None
        self.tooltip_obj: Optional[Tooltip] = Tooltip(self, tooltip) if tooltip else None

        self.bind("<Configure>", lambda e: self._redraw(), add="+")
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<FocusIn>", lambda _e: self._on_focus(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._on_focus(False), add="+")
        self.bind("<space>", self._on_key_activate, add="+")
        self.bind("<Return>", self._on_key_activate, add="+")
        self._redraw()

    def set_fade(self, alpha: Optional[float], redraw: bool = True):
        new_alpha = None if (alpha is None or alpha >= 0.99) else max(0.0, min(1.0, float(alpha)))
        if new_alpha == self._fade_alpha:
            return
        self._fade_alpha = new_alpha
        if redraw:
            self._redraw()

    def _redraw(self, force: bool = False):
        w = max(self.winfo_width(), int(self.cget("width")))
        h = max(self.winfo_height(), int(self.cget("height")))
        if w < 6 or h < 6:
            return
        resizing = _is_window_resizing(self)
        opaque = is_opaque_mode()
        show_focus = self._focused and is_keyboard_focus_visible(self)
        if resizing:
            bkey = (w, h, self._hovered, self._pressed, show_focus, self._fade_alpha, self._text, self.icon, opaque, "resizing")
            prev = self._btn_cache_key
            if (
                not force
                and prev is not None
                and prev[:9] == bkey[:9]
                and self.find_withtag("btn_fg")
                and self.find_withtag("bg_mesh")
            ):
                return
        else:
            rx, ry, _, _ = get_widget_root_coords(self)
            bkey = (w, h, self._hovered, self._pressed, show_focus, self._fade_alpha, self._text, self.icon, opaque, (rx // 16) * 16, (ry // 16) * 16)
            if not force and bkey == self._btn_cache_key and self.find_withtag("btn_fg") and self.find_withtag("bg_mesh"):
                return
        self._btn_cache_key = bkey
        self.delete("btn_fg")
        _apply_canvas_glass_backdrop(self, tint_rgba=self.tint_rgba)

        a = self._fade_alpha
        if a is not None and a <= 0.03:
            return

        fill = self.fill_hover if (self._hovered or self._pressed) else self.fill_normal
        border = THEME["focus_ring"] if show_focus else (self.border_hover if (self._hovered or self._pressed) else self.border_normal)
        border_w = 2 if show_focus else 1
        glint_col = THEME["border_light"] if not self._hovered else "#8be0fa"
        text_col = THEME["text_primary"]
        if a is not None:
            base = THEME["surface_alt"]
            fill = interpolate_color(base, fill, a)
            border = interpolate_color(base, border, a)
            glint_col = interpolate_color(base, glint_col, a)
            text_col = interpolate_color(base, text_col, a)

        r = min(self.radius, (w - 2) // 2, (h - 2) // 2)
        draw_round_rectangle(self, 1, 1, w - 1, h - 1, r=r, fill=fill, outline=border, width=border_w, tags="btn_fg")
        # Subtle top specular glint
        if w > 2 * r + 4 and (a is None or a > 0.15):
            self.create_line(r + 2, 2, w - r - 2, 2, fill=glint_col, width=1, tags="btn_fg")
        icon_photo = None
        if self.icon:
            icon_photo = self._icon_photos.get((self.icon, 14))
            if icon_photo is None:
                try:
                    from PIL import ImageTk
                    pil_im = get_hd_icon_image(self.icon, size=14)
                    if pil_im:
                        icon_photo = ImageTk.PhotoImage(pil_im, master=self)
                        self._icon_photos[(self.icon, 14)] = icon_photo
                except Exception:
                    icon_photo = None
            self._icon_photo = icon_photo
        if icon_photo and self._text:
            mkey = (self._text, self.font)
            tw = self._meas_cache.get(mkey)
            if tw is None:
                try:
                    if self._btn_font_obj is None:
                        self._btn_font_obj = tkfont.Font(root=self, font=self.font)
                    tw = self._btn_font_obj.measure(self._text)
                except Exception:
                    tw = len(self._text) * 7
                self._meas_cache[mkey] = tw
            total_w = 14 + 6 + tw
            sx = max(8, (w - total_w) // 2)
            self.create_image(sx + 7, h // 2, image=icon_photo, tags="btn_fg")
            self.create_text(sx + 20, h // 2, text=self._text, fill=text_col, font=self.font, anchor=tk.W, tags="btn_fg")
        elif icon_photo:
            self.create_image(w // 2, h // 2, image=icon_photo, tags="btn_fg")
        else:
            self.create_text(w // 2, h // 2, text=self._text, fill=text_col, font=self.font, anchor=tk.CENTER, tags="btn_fg")

    def _on_enter(self, _e=None):
        self._hovered = True
        self._redraw()

    def _on_leave(self, _e=None):
        self._hovered = False
        self._pressed = False
        self._redraw()

    def _on_focus(self, focused: bool):
        self._focused = bool(focused)
        self._redraw()

    def _on_key_activate(self, _e=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        if self.command:
            self.command()
        return "break"

    def _on_press(self, _e=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        self._pressed = True
        self._redraw()

    def _on_release(self, e=None):
        was_pressed = self._pressed
        self._pressed = False
        self._redraw()
        if was_pressed and self.command:
            if e is None or (0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()):
                self.command()

    def config(self, **kwargs):
        self.configure(**kwargs)

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        if "text" in kwargs:
            self._text = str(kwargs.pop("text"))
            self._redraw()
        if "tooltip" in kwargs:
            tip_txt = str(kwargs.pop("tooltip"))
            if self.tooltip_obj:
                self.tooltip_obj.set_text(tip_txt)
            elif tip_txt:
                self.tooltip_obj = Tooltip(self, tip_txt)
        if "command" in kwargs:
            self.command = kwargs.pop("command")
        if kwargs:
            super().configure(**kwargs)

    def cget(self, key: str):
        if key == "text":
            return self._text
        if key == "tooltip":
            return self.tooltip_obj.text if self.tooltip_obj else ""
        return super().cget(key)


class TactileCard(tk.Canvas):
    """Modern 3D elevated tactile card with smooth rounded corners, specular highlight, and ambient shadow."""

    def __init__(
        self,
        parent: tk.Widget,
        title: str,
        initial_val: str,
        val_fg: str = "#ffffff",
        r: int = 12,
        height: int = 70,
    ):
        bg_col = parent.cget("bg") if hasattr(parent, "cget") else THEME["surface_alt"]
        super().__init__(parent, height=height, bg=bg_col, highlightthickness=0)
        self.r = r
        self.title_text = title
        self.val_fg = val_fg

        # Use pure canvas vector text items instead of embedded tk.Label windows
        # to eliminate Win32 GDI child clipping artifacts / black horizontal slicing
        self.item_title = self.create_text(
            16,
            21,
            text=title,
            fill=THEME["text_secondary"],
            font=(FONT_DISPLAY, 8, "bold"),
            anchor=tk.W,
            tags="card_text",
        )
        self.item_val = self.create_text(
            16,
            48,
            text=initial_val,
            fill=val_fg,
            font=(FONT_DISPLAY, 12, "bold"),
            anchor=tk.W,
            tags="card_text",
        )
        self.lbl_title = _CanvasTextAdapter(self, self.item_title)
        self.lbl_val = _CanvasTextAdapter(self, self.item_val)

        self._panel_cache_key: Optional[tuple[Any, ...]] = None
        self._sliding = False
        self._redraw_debounce_id: Optional[str] = None
        self.bind("<Configure>", self._schedule_redraw)
        _bind_redraw_cleanup(self, "_redraw_debounce_id")

    def set_sliding(self, sliding: bool):
        self._sliding = sliding
        if not sliding:
            self._redraw(force=True, fast=False)

    def _schedule_redraw(self, event=None):
        if self._sliding:
            self._redraw(fast=True)
            return
        if _is_window_resizing(self):
            if self._redraw_debounce_id is not None:
                try:
                    self.after_cancel(self._redraw_debounce_id)
                except Exception:
                    pass
                self._redraw_debounce_id = None
            self._redraw(fast=False)
            return
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
        self._redraw_debounce_id = self.after(35, self._redraw)

    def _redraw(self, event=None, force: bool = False, fast: bool = False):
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
            self._redraw_debounce_id = None
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 30 or h < 30:
            return
        if not _render_panel_glass_bg(
            self,
            w=w,
            h=h,
            r=self.r,
            tint_rgba=GLASS_FILL_RGBA,
            border_rgba=GLASS_BORDER_RGBA,
            fast=fast,
            force=force,
            cache_attr="_panel_cache_key",
        ):
            old_bg = self.find_withtag("card_bg")
            draw_liquid_glass_panel(
                self,
                x1=2,
                y1=2,
                x2=w - 2,
                y2=h - 2,
                r=self.r,
                fill=THEME["surface"],
                border=THEME["glass_border"],
                rim_highlight=THEME["glass_rim"],
                refraction=THEME["glass_refraction"],
                shadow=True,
                tags="card_bg",
            )
            self.tag_lower("card_bg")
            if old_bg:
                self.delete(*old_bg)

        # Perfectly center title and metric vertically with balanced spacing
        mid_y = h / 2.0
        title_y = int(mid_y - 10)
        val_y = int(mid_y + 10)
        self.coords(self.item_title, 18, title_y)
        self.coords(self.item_val, 18, val_y)

        # Truncate value text with ellipsis if it exceeds card width
        self._truncate_value_text(w)

    def _truncate_value_text(self, card_width: int):
        """Truncate value text with ellipsis to fit card width."""
        max_text_width = card_width - 36  # left 18 + right 18 padding
        val_text = self.itemcget(self.item_val, "text")
        # We need to measure with the value font
        try:
            from jpd_gui.theme import FONT_DISPLAY
            # Create a temporary font to measure
            import tkinter.font as tkfont
            val_font = tkfont.Font(font=(FONT_DISPLAY, 12, "bold"))
            if val_font.measure(val_text) > max_text_width:
                # Binary search for max chars that fit
                lo, hi = 0, len(val_text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if val_font.measure(val_text[:mid] + "…") <= max_text_width:
                        lo = mid
                    else:
                        hi = mid - 1
                self.itemconfig(self.item_val, text=val_text[:lo] + "…")
        except Exception:
            pass


class _MetricAdapter:
    """Lightweight label adapter exposing cget('text') and config() for TransferStripPanel."""

    def __init__(self, strip: "TransferStripPanel", getter: Any, setter: Optional[Any] = None, fg: str = THEME["text_primary"]):
        self._strip = strip
        self._getter = getter
        self._setter = setter
        self._fg = fg

    def cget(self, key: str):
        if key == "text":
            return str(self._getter())
        if key == "fg":
            return self._fg
        return ""

    def config(self, **kwargs):
        self.configure(**kwargs)

    def configure(self, **kwargs):
        if "fg" in kwargs:
            self._fg = kwargs["fg"]
        if "text" in kwargs and self._setter is not None:
            self._setter(str(kwargs["text"]))
            self._strip._redraw_fg()


class _StripCardProxy:
    """Proxy matching legacy card attributes (lbl_title, lbl_val) for compatibility."""

    def __init__(self, lbl_title: _MetricAdapter, lbl_val: _MetricAdapter):
        self.lbl_title = lbl_title
        self.lbl_val = lbl_val


class TransferStripPanel(tk.Canvas):
    """Unified 92px translucent Liquid Glass telemetry strip with speed readout,
    60-second area sparkline, and tabular Running / Queued / Files counters.
    """

    def __init__(self, parent: tk.Widget, r: int = RADIUS_PANEL, height: int = 92):
        bg_col = parent.cget("bg") if hasattr(parent, "cget") else THEME["bg_dark"]
        super().__init__(parent, height=height, bg=bg_col, highlightthickness=0, bd=0)
        self.r = r
        self._panel_photo: Optional[Any] = None
        self._panel_pil: Optional[Any] = None
        self._spark_photo: Optional[Any] = None
        self._spark_pil: Optional[Any] = None
        self._spark_sig: Optional[tuple[Any, ...]] = None
        self._cache_key: Optional[tuple[Any, ...]] = None
        self._fg_sig: Optional[tuple[Any, ...]] = None
        self._fg_items: dict[str, Any] = {}
        self._meas_cache: dict[tuple[str, str], int] = {}
        try:
            self._f_title = tkfont.Font(root=self, font=(FONT_DISPLAY, 8, "bold"))
            self._f_num = tkfont.Font(root=self, font=(FONT_DISPLAY, 20, "bold"))
            self._f_unit = tkfont.Font(root=self, font=(FONT_DISPLAY, 10, "bold"))
            self._f_m_val = tkfont.Font(root=self, font=(FONT_DISPLAY, 13, "bold"))
            self._f_num_cmp = tkfont.Font(root=self, font=(FONT_DISPLAY, 14, "bold"))
            self._f_unit_cmp = tkfont.Font(root=self, font=(FONT_DISPLAY, 9, "bold"))
            self._f_m_val_cmp = tkfont.Font(root=self, font=(FONT_DISPLAY, 11, "bold"))
        except Exception:
            self._f_title = None
            self._f_num = None
            self._f_unit = None
            self._f_m_val = None
            self._f_num_cmp = None
            self._f_unit_cmp = None
            self._f_m_val_cmp = None
        self._sliding = False
        self._redraw_debounce_id: Optional[str] = None

        self._speed_num: str = "0"
        self._speed_unit: str = "B/s"
        self._speed_title: str = tr("stat_download_speed")
        self._lbl_run_title: str = tr("stat_running")
        self._lbl_q_title: str = tr("stat_queued")
        self._lbl_files_title: str = tr("stat_files_lbl")
        self._running_count: int = 0
        self._queued_count: int = 0
        self._files_count: int = 0
        self._history: list[float] = [0.0] * 60
        self._spark_visible: bool = True

        self.lbl_stat_speed = _MetricAdapter(
            self,
            lambda: f"{self._speed_num} {self._speed_unit}",
            fg=THEME["text_primary"],
        )
        self.lbl_stat_active = _MetricAdapter(
            self,
            lambda: tr("stat_running_queued", running=self._running_count, queued=self._queued_count),
            fg=THEME["text_primary"],
        )
        self.lbl_stat_total = _MetricAdapter(
            self,
            lambda: f"{self._files_count}",
            fg=THEME["text_primary"],
        )
        self.card_speed = _StripCardProxy(
            _MetricAdapter(self, lambda: self._speed_title, lambda t: setattr(self, "_speed_title", t), fg=THEME["text_muted"]),
            self.lbl_stat_speed,
        )
        self.card_active = _StripCardProxy(
            _MetricAdapter(self, lambda: self._lbl_run_title, lambda t: setattr(self, "_lbl_run_title", t), fg=THEME["text_muted"]),
            self.lbl_stat_active,
        )
        self.card_total = _StripCardProxy(
            _MetricAdapter(self, lambda: self._lbl_files_title, lambda t: setattr(self, "_lbl_files_title", t), fg=THEME["text_muted"]),
            self.lbl_stat_total,
        )
        self.pods = [self.card_speed, self.card_active, self.card_total]

        self.bind("<Configure>", self._schedule_redraw)
        _bind_redraw_cleanup(self, "_redraw_debounce_id")

    def refresh_labels(self):
        self._speed_title = tr("stat_download_speed")
        self._lbl_run_title = tr("stat_running")
        self._lbl_q_title = tr("stat_queued")
        self._lbl_files_title = tr("stat_files_lbl")
        self._fg_sig = None
        self._redraw_fg(force=True)

    def set_metrics(
        self,
        total_speed_bps: float,
        running: int,
        queued: int,
        total_files: int,
        speed_history: Optional[list[float]] = None,
    ):
        speed_full = f"{format_bytes(int(max(0.0, total_speed_bps)))}/s"
        parts = speed_full.split(" ", 1)
        self._speed_num = parts[0]
        self._speed_unit = parts[1] if len(parts) > 1 else "B/s"
        self._running_count = int(running)
        self._queued_count = int(queued)
        self._files_count = int(total_files)
        if speed_history is not None:
            self._history = list(speed_history[-60:]) if speed_history else [0.0] * 60
        self._redraw_fg()

    def set_sliding(self, sliding: bool):
        if self._sliding == sliding:
            return
        self._sliding = sliding
        if not sliding:
            self._redraw(force=True, fast=False)

    def _schedule_redraw(self, event=None):
        if self._sliding:
            self._redraw(fast=True)
            return
        if _is_window_resizing(self):
            if self._redraw_debounce_id is not None:
                try:
                    self.after_cancel(self._redraw_debounce_id)
                except Exception:
                    pass
                self._redraw_debounce_id = None
            self._redraw(fast=False)
            return
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
        self._redraw_debounce_id = self.after(30, self._redraw)

    def _build_sparkline_photo(self, w: int, h: int, samples: list[float]) -> Optional[Any]:
        try:
            from PIL import Image, ImageDraw, ImageChops, ImageTk
            scale = 2
            sw, sh = max(4, w * scale), max(4, h * scale)
            vals = samples[-60:] if samples else [0.0] * 60
            if len(vals) < 2:
                vals = [0.0, 0.0]
            max_v = max(vals)
            base_max = max(max_v * 1.15, 1024.0)

            top_pad = 6 * scale
            bot_pad = 3 * scale
            usable_h = max(4, sh - top_pad - bot_pad)
            n = len(vals)
            pts: list[tuple[float, float]] = []
            for idx, v in enumerate(vals):
                px = (idx / max(1, n - 1)) * (sw - 4) + 2
                ratio = 0.0 if max_v <= 0.0 else min(1.0, max(0.0, float(v) / base_max))
                py = top_pad + usable_h * (1.0 - ratio)
                pts.append((px, py))

            # Vertical alpha fade mask under curve (1px column stretched for C speed)
            mask = Image.new("L", (sw, sh), 0)
            md = ImageDraw.Draw(mask)
            poly = pts + [(pts[-1][0], sh - bot_pad), (pts[0][0], sh - bot_pad)]
            md.polygon(poly, fill=255)

            min_y = int(min(p[1] for p in pts))
            bot_y = sh - bot_pad
            span = max(1.0, float(bot_y - min_y))
            grad_col = Image.new("RGBA", (1, sh), (0, 0, 0, 0))
            for row in range(max(0, min_y), min(sh, int(bot_y) + 1)):
                t = max(0.0, min(1.0, (row - min_y) / span))
                alpha = int(88 * ((1.0 - t) ** 1.35))
                grad_col.putpixel((0, row), (86, 204, 242, alpha))
            grad = grad_col.resize((sw, sh), Image.Resampling.NEAREST)

            _, _, _, a_ch = grad.split()
            a_ch = ImageChops.multiply(a_ch, mask)
            grad.putalpha(a_ch)

            sd = ImageDraw.Draw(grad)
            line_col = (86, 204, 242, 235) if max_v > 0 else (86, 204, 242, 110)
            sd.line(pts, fill=line_col, width=2 * scale)

            out = grad.resize((w, h), Image.Resampling.LANCZOS)
            self._spark_pil = out
            return ImageTk.PhotoImage(out, master=self)
        except Exception:
            return None

    def _measure_cached(self, slot: str, text: str, font_obj: Any, fallback_char_px: int) -> int:
        key = (slot, text)
        val = self._meas_cache.get(key)
        if val is not None:
            return val
        try:
            if font_obj is not None:
                val = int(font_obj.measure(text))
            else:
                val = len(text) * fallback_char_px
        except Exception:
            val = len(text) * fallback_char_px
        if len(self._meas_cache) > 256:
            self._meas_cache.clear()
        self._meas_cache[key] = val
        return val

    def _compute_layout(self, w: int, h: int) -> dict[str, Any]:
        compact = h <= 64
        stitle_w = self._measure_cached("title", self._speed_title, self._f_title, 7)
        if compact:
            pad_x = 18
            col_gap = 16
            cnum_w = self._measure_cached("num_cmp", self._speed_num, self._f_num_cmp, 11)
            cunit_w = self._measure_cached("unit_cmp", self._speed_unit, self._f_unit_cmp, 7)
            left_w = stitle_w + 8 + cnum_w + 4 + cunit_w

            c_specs = [
                (self._lbl_run_title, str(self._running_count)),
                (self._lbl_q_title, str(self._queued_count)),
                (self._lbl_files_title, str(self._files_count)),
            ]
            c_pairs: list[tuple[str, str, int, int, int]] = []
            for t_str, v_str in c_specs:
                tw = self._measure_cached("title", t_str, self._f_title, 7)
                vw = self._measure_cached("mval_cmp", v_str, self._f_m_val_cmp, 8)
                c_pairs.append((t_str, v_str, tw, vw, tw + 6 + vw))

            right_w = sum(p[4] for p in c_pairs) + col_gap * 2
            if (w - (2 * pad_x)) - left_w - right_w < 24:
                pad_x = 12
                col_gap = 10
                right_w = sum(p[4] for p in c_pairs) + col_gap * 2

            rx1 = max(pad_x + left_w + 10, w - pad_x - right_w)
            metric_rows = []
            cols_compat = []
            cur_x = rx1
            for t_str, v_str, tw, _vw, cw_i in c_pairs:
                metric_rows.append((cur_x, 0, t_str, cur_x + tw + 6, 0, v_str))
                cols_compat.append((cur_x, t_str, v_str))
                cur_x += cw_i + col_gap

            return {
                "compact": True,
                "pad_x": pad_x,
                "num_w": cnum_w,
                "left_w": left_w,
                "right_w": right_w,
                "show_spark": False,
                "spark_x1": 0,
                "spark_w": 0,
                "speed_title_pos": (pad_x, 0),
                "speed_num_pos": (pad_x + stitle_w + 8, 0),
                "speed_unit_pos": (pad_x + stitle_w + 8 + cnum_w + 4, 2),
                "font_num": (FONT_DISPLAY, 14, "bold"),
                "font_unit": (FONT_DISPLAY, 9, "bold"),
                "font_mval": (FONT_DISPLAY, 11, "bold"),
                "metric_rows": metric_rows,
                "cols": cols_compat,
            }

        pad_x = 22
        col_gap = 24
        num_w = self._measure_cached("num", self._speed_num, self._f_num, 14)
        unit_w = self._measure_cached("unit", self._speed_unit, self._f_unit, 8)
        left_w = max(stitle_w, num_w + 6 + unit_w)
        c1_w = max(self._measure_cached("title", self._lbl_run_title, self._f_title, 7),
                   self._measure_cached("mval", str(self._running_count), self._f_m_val, 10))
        c2_w = max(self._measure_cached("title", self._lbl_q_title, self._f_title, 7),
                   self._measure_cached("mval", str(self._queued_count), self._f_m_val, 10))
        c3_w = max(self._measure_cached("title", self._lbl_files_title, self._f_title, 7),
                   self._measure_cached("mval", str(self._files_count), self._f_m_val, 10))

        right_w = c1_w + col_gap + c2_w + col_gap + c3_w
        center_gap = (w - (2 * pad_x)) - left_w - right_w - 48
        show_spark = center_gap >= 210 and w >= 640
        if not show_spark and ((w - (2 * pad_x)) - left_w - right_w) < 36:
            pad_x = 14
            col_gap = 14
            right_w = c1_w + col_gap + c2_w + col_gap + c3_w

        rx1 = max(pad_x + left_w + 14, w - pad_x - right_w)
        c1_x = rx1
        c2_x = c1_x + c1_w + col_gap
        c3_x = c2_x + c2_w + col_gap
        spark_x1 = pad_x + left_w + 26
        spark_x2 = rx1 - 28
        cols_compat = [
            (c1_x, self._lbl_run_title, str(self._running_count)),
            (c2_x, self._lbl_q_title, str(self._queued_count)),
            (c3_x, self._lbl_files_title, str(self._files_count)),
        ]
        metric_rows = [(cx, -13, ct, cx, 10, cv) for (cx, ct, cv) in cols_compat]
        return {
            "compact": False,
            "pad_x": pad_x,
            "num_w": num_w,
            "left_w": left_w,
            "right_w": right_w,
            "show_spark": show_spark and (spark_x2 - spark_x1 >= 180),
            "spark_x1": spark_x1,
            "spark_w": max(0, spark_x2 - spark_x1),
            "speed_title_pos": (pad_x, -17),
            "speed_num_pos": (pad_x, 10),
            "speed_unit_pos": (pad_x + num_w + 5, 15),
            "font_num": (FONT_DISPLAY, 20, "bold"),
            "font_unit": (FONT_DISPLAY, 10, "bold"),
            "font_mval": (FONT_DISPLAY, 13, "bold"),
            "metric_rows": metric_rows,
            "cols": cols_compat,
        }

    def _ensure_fg_text(self, key: str, x: int, y: int, text: str, fill: str, font: tuple):
        item_id = self._fg_items.get(key)
        if item_id is None:
            self._fg_items[key] = self.create_text(
                x, y, text=text, fill=fill, font=font, anchor=tk.W, tags="strip_fg"
            )
        else:
            self.coords(item_id, x, y)
            self.itemconfigure(item_id, text=text, fill=fill, font=font)

    def _redraw_fg(self, force: bool = False):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 120 or h < 30:
            return
        resizing = _is_window_resizing(self)
        hist_sig = tuple(round(v, 1) for v in self._history[-60:])
        sig = (
            w, h,
            self._speed_title, self._speed_num, self._speed_unit,
            self._lbl_run_title, self._running_count,
            self._lbl_q_title, self._queued_count,
            self._lbl_files_title, self._files_count,
            hist_sig,
            "resizing" if resizing else "full",
        )
        if not force and sig == self._fg_sig and self._fg_items:
            return
        self._fg_sig = sig

        lay = self._compute_layout(w, h)
        self._spark_visible = lay["show_spark"]
        mid_y = h // 2

        st_dx, st_dy = lay["speed_title_pos"]
        sn_dx, sn_dy = lay["speed_num_pos"]
        su_dx, su_dy = lay["speed_unit_pos"]
        self._ensure_fg_text("speed_title", st_dx, mid_y + st_dy, self._speed_title, THEME["text_muted"], (FONT_DISPLAY, 8, "bold"))
        self._ensure_fg_text("speed_num", sn_dx, mid_y + sn_dy, self._speed_num, THEME["text_primary"], lay["font_num"])
        self._ensure_fg_text("speed_unit", su_dx, mid_y + su_dy, self._speed_unit, THEME["text_muted"], lay["font_unit"])

        spark_id = self._fg_items.get("spark_img")
        sline_id = self._fg_items.get("spark_line")
        if lay["show_spark"] and lay["spark_w"] >= 180:
            spark_h = max(36, h - 32)
            sx = lay["spark_x1"]
            sw_cur = lay["spark_w"]
            sy = (h - spark_h) // 2 + 2
            if resizing:
                if spark_id is not None:
                    self.itemconfigure(spark_id, state="hidden")
                vals = self._history[-60:] if self._history else [0.0] * 60
                if len(vals) < 2:
                    vals = [0.0, 0.0]
                max_v = max(vals)
                base_max = max(max_v * 1.15, 1024.0)
                usable_h = max(4, spark_h - 9)
                n = len(vals)
                pts_flat: list[float] = []
                for i_s, v in enumerate(vals):
                    px = sx + 2 + (i_s / max(1, n - 1)) * max(4, sw_cur - 4)
                    ratio = 0.0 if max_v <= 0.0 else min(1.0, max(0.0, float(v) / base_max))
                    py = sy + 6 + usable_h * (1.0 - ratio)
                    pts_flat.append(px)
                    pts_flat.append(py)
                line_hex = THEME["accent_glow"] if max_v > 0 else "#2a5d73"
                if sline_id is None:
                    self._fg_items["spark_line"] = self.create_line(
                        *pts_flat, fill=line_hex, width=2, smooth=True, tags="strip_fg"
                    )
                else:
                    self.coords(sline_id, *pts_flat)
                    self.itemconfigure(sline_id, fill=line_hex, state="normal")
            else:
                if sline_id is not None:
                    self.itemconfigure(sline_id, state="hidden")
                hist_sig = tuple(round(v, 1) for v in self._history[-60:])
                if self._spark_photo is None or self._spark_sig != (sw_cur, spark_h, hist_sig):
                    self._spark_photo = self._build_sparkline_photo(sw_cur, spark_h, self._history)
                    self._spark_sig = (sw_cur, spark_h, hist_sig)
                if self._spark_photo is not None:
                    if spark_id is None:
                        self._fg_items["spark_img"] = self.create_image(
                            sx, sy, image=self._spark_photo, anchor=tk.NW, tags="strip_fg"
                        )
                    else:
                        self.coords(spark_id, sx, sy)
                        self.itemconfigure(spark_id, image=self._spark_photo, state="normal")
                elif spark_id is not None:
                    self.itemconfigure(spark_id, state="hidden")
        else:
            if spark_id is not None:
                self.itemconfigure(spark_id, state="hidden")
            if sline_id is not None:
                self.itemconfigure(sline_id, state="hidden")

        for idx, (xt, dyt, c_title, xv, dyv, c_val) in enumerate(lay["metric_rows"]):
            self._ensure_fg_text(f"col_t_{idx}", xt, mid_y + dyt, c_title, THEME["text_muted"], (FONT_DISPLAY, 8, "bold"))
            self._ensure_fg_text(f"col_v_{idx}", xv, mid_y + dyv, c_val, THEME["text_primary"], lay["font_mval"])
        self.tag_raise("strip_fg")

    def _redraw(self, event=None, force: bool = False, fast: bool = False):
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
            self._redraw_debounce_id = None
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 120 or h < 30:
            return
        if not _render_panel_glass_bg(
            self,
            w=w,
            h=h,
            r=self.r,
            tint_rgba=GLASS_FILL_RGBA,
            border_rgba=GLASS_BORDER_RGBA,
            fast=fast,
            force=force,
            cache_attr="_cache_key",
        ):
            self._panel_photo = None
            old_bg = self.find_withtag("card_bg")
            draw_liquid_glass_panel(
                self,
                x1=1,
                y1=1,
                x2=w - 1,
                y2=h - 1,
                r=self.r,
                fill=THEME["surface"],
                border=THEME["glass_border"],
                rim_highlight=THEME["glass_rim"],
                refraction="",
                shadow=False,
                tags="card_bg",
            )
            self.tag_lower("card_bg")
            if old_bg:
                self.delete(*old_bg)
        self._redraw_fg(force=force)


TactileStatBar = TransferStripPanel


class TactileStorageCard(tk.Canvas):
    """Clean bottom sidebar storage block with subtle top divider and Open folder button."""

    def __init__(self, parent: tk.Widget, on_open_folder: Any, r: int = RADIUS_SM):
        bg_col = parent.cget("bg") if hasattr(parent, "cget") else THEME["tree_bg"]
        super().__init__(parent, height=82, bg=bg_col, highlightthickness=0, bd=0)
        self.r = r
        self.on_open_folder = on_open_folder
        self._card_photo: Optional[Any] = None
        self._card_cache_key: Optional[tuple[int, int, int, int]] = None
        self._display_path = self._resolve_default_path()

        self.item_title = self.create_text(
            12,
            15,
            text=tr("sec_saving_to"),
            fill=THEME["text_muted"],
            font=(FONT_FAMILY, 8),
            anchor=tk.W,
            tags="card_fg",
        )
        self.item_path = self.create_text(
            12,
            32,
            text=self._display_path,
            fill=THEME["text_primary"],
            font=(FONT_DISPLAY, 9, "bold"),
            anchor=tk.W,
            tags="card_fg",
        )
        self.lbl_title = _CanvasTextWidgetAdapter(self, self.item_title, text=tr("sec_saving_to"), fg=THEME["text_muted"])
        self.lbl_path = _CanvasTextWidgetAdapter(self, self.item_path, text=self._display_path, fg=THEME["text_primary"])

        self.btn_open = GlassButtonCanvas(
            self,
            text=tr("sb_open_folder"),
            command=on_open_folder,
            width=184,
            height=28,
            radius=RADIUS_BTN,
            font=(FONT_FAMILY, 8, "bold"),
            tooltip=tr("tip_folder"),
            tint_rgba=GLASS_FILL_RGBA,
            fill_normal=THEME["secondary_bg"],
            fill_hover=THEME["secondary_hover"],
            border_normal=THEME["glass_border"],
            icon="folder",
        )
        self.tooltip_open = self.btn_open.tooltip_obj
        self.btn_win_id = self.create_window(10, 48, window=self.btn_open, anchor=tk.NW, width=184, height=28)
        self._fade_alpha: Optional[float] = None

        self.bind("<Configure>", self._schedule_redraw, add="+")

    @staticmethod
    def _resolve_default_path() -> str:
        try:
            raw = settings.get_category_path("General")
            norm = os.path.normpath(raw)
            parent = os.path.basename(os.path.dirname(norm))
            leaf = os.path.basename(norm)
            if parent and leaf:
                return f"{parent}/{leaf}"
            return leaf or norm
        except Exception:
            return os.path.basename(os.path.expanduser("~")) + "/Downloads"

    def refresh_path(self):
        self._display_path = self._resolve_default_path()
        self.lbl_path.config(text=self._display_path)
        self._redraw(force=True)

    def set_fade(self, alpha: Optional[float]):
        new_alpha = None if (alpha is None or alpha >= 0.99) else max(0.0, min(1.0, float(alpha)))
        self._fade_alpha = new_alpha
        try:
            if new_alpha is None:
                self.itemconfigure("card_bg", state="normal")
                self.itemconfigure("card_fg", state="normal")
                self.itemconfigure(self.btn_win_id, state="normal")
                self.itemconfigure(self.item_title, fill=self.lbl_title.cget("fg"))
                self.itemconfigure(self.item_path, fill=self.lbl_path.cget("fg"))
                self.btn_open.set_fade(None)
            elif new_alpha <= 0.03:
                self.itemconfigure("card_bg", state="hidden")
                self.itemconfigure("card_fg", state="hidden")
                self.itemconfigure(self.btn_win_id, state="hidden")
                self.btn_open.set_fade(0.0)
            else:
                self.itemconfigure("card_bg", state="normal")
                self.itemconfigure("card_fg", state="normal")
                self.itemconfigure(self.btn_win_id, state="normal")
                base = THEME["surface_alt"]
                self.itemconfigure(self.item_title, fill=interpolate_color(base, self.lbl_title.cget("fg"), new_alpha))
                self.itemconfigure(self.item_path, fill=interpolate_color(base, self.lbl_path.cget("fg"), new_alpha))
                self.btn_open.set_fade(new_alpha)
        except Exception:
            pass

    def _schedule_redraw(self, _event=None):
        self._redraw()

    def _redraw(self, force: bool = False):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 40 or h < 36:
            return
        resizing = _is_window_resizing(self)
        opaque = is_opaque_mode()
        compact_bar = h < 70
        title_raw = self.lbl_title.cget("text")
        rx, ry, _, _ = get_widget_root_coords(self)
        qrx = (rx // 16) * 16
        qry = (ry // 16) * 16
        if force:
            self._bg_mesh_key = None  # type: ignore[attr-defined]
            self._card_cache_key = None
        card_key = (
            w, h, compact_bar, self._display_path, title_raw, self._fade_alpha, opaque,
            "resizing" if resizing else (qrx, qry),
        )
        prev_ck = getattr(self, "_card_cache_key", None)
        if not force and self.find_withtag("card_bg") and self.find_withtag("bg_mesh"):
            if prev_ck == card_key:
                return
        self._card_cache_key = card_key

        _apply_canvas_glass_backdrop(self, tint_rgba=GLASS_FILL_RGBA)
        old_bg = self.find_withtag("card_bg")
        lx2 = max(14, w - 12)
        if len(old_bg) == 1 and self.type(old_bg[0]) == "line":
            self.coords(old_bg[0], 12, 1, lx2, 1)
            self.itemconfigure(old_bg[0], fill=THEME["glass_border"])
        else:
            if old_bg:
                self.delete(*old_bg)
            self.create_line(12, 1, lx2, 1, fill=THEME["glass_border"], width=1, tags="card_bg")
        self.tag_lower("bg_mesh")
        self.tag_raise("card_bg", "bg_mesh")
        self.tag_raise("card_fg")

        btn_h = 26 if compact_bar else 28
        btn_y = max(22, h - btn_h - 4) if compact_bar else 48
        btn_w = max(40, w - 20)
        if compact_bar:
            title_txt = f"{title_raw}:"
            self.coords(self.item_title, 12, 12)
            try:
                f_ct = getattr(self, "_compact_title_font", None)
                if f_ct is None:
                    f_ct = tkfont.Font(root=self, font=(FONT_FAMILY, 8))
                    self._compact_title_font = f_ct
                title_w = f_ct.measure(title_txt + " ")
            except Exception:
                title_w = len(title_txt) * 6 + 6
            self.itemconfigure(self.item_title, text=title_txt)
            self.coords(self.item_path, 12 + title_w, 12)
        else:
            self.coords(self.item_title, 12, 15)
            self.itemconfigure(self.item_title, text=title_raw)
            self.coords(self.item_path, 12, 32)
        self.itemconfigure(self.item_path, text=self._display_path)

        self.coords(self.btn_win_id, 10, btn_y)
        self.itemconfigure(self.btn_win_id, width=btn_w, height=btn_h)
        if getattr(self, "_last_btn_dims", None) != (btn_w, btn_h):
            self._last_btn_dims = (btn_w, btn_h)
            self.btn_open.configure(width=btn_w, height=btn_h)
        if self._fade_alpha is not None and self._fade_alpha <= 0.03:
            self.itemconfigure("card_bg", state="hidden")
            self.itemconfigure("card_fg", state="hidden")
            self.itemconfigure(self.btn_win_id, state="hidden")
        else:
            self.itemconfigure("card_bg", state="normal")
            self.itemconfigure("card_fg", state="normal")
            self.itemconfigure(self.btn_win_id, state="normal")
            if force:
                self.btn_open._bg_mesh_key = None  # type: ignore[attr-defined]
            self.btn_open._redraw(force=force)
        if self._fade_alpha is not None:
            self.set_fade(self._fade_alpha)


class SidebarGlassContainer(tk.Canvas):
    """Floating Liquid Glass outer container for the left navigation panel."""

    def __init__(self, parent: tk.Widget, width: int = 220, r: int = RADIUS_LG):
        bg_col = parent.cget("bg") if hasattr(parent, "cget") else THEME["bg_dark"]
        super().__init__(parent, width=width, bg=bg_col, highlightthickness=0, bd=0)
        self.r = r
        self._animating = False
        self._panel_photo: Optional[Any] = None
        self._panel_cache_key: Optional[tuple[int, int, int, int, int]] = None

        pad_x, pad_y = self._calc_pads(width)
        self.inner_frame = tk.Frame(self, bg=THEME["tree_bg"])
        self.win_id = self.create_window(pad_x, pad_y, window=self.inner_frame, anchor=tk.NW)

        self._redraw_debounce_id: Optional[str] = None
        self.bind("<Configure>", self._on_configure)
        _bind_redraw_cleanup(self, "_redraw_debounce_id")

    def _calc_pads(self, w: int) -> tuple[int, int]:
        if w < 100:
            return 5, 11
        return 8, 10

    def set_animating(self, animating: bool):
        self._animating = animating

    def _apply_inner_bounds(self, w: int, h: int):
        pad_x, pad_y = self._calc_pads(w)
        bounds = (pad_x, pad_y, max(10, w - (pad_x * 2)), max(10, h - (pad_y * 2)))
        if getattr(self, "_last_inner_bounds", None) != bounds:
            self._last_inner_bounds = bounds
            self.coords(self.win_id, bounds[0], bounds[1])
            self.itemconfigure(self.win_id, width=bounds[2], height=bounds[3])

    def _on_configure(self, _event=None):
        w = self.winfo_width()
        h = self.winfo_height()
        if w >= 20 and h >= 20:
            self._apply_inner_bounds(w, h)
        if self._animating:
            self._redraw(fast=True)
        elif _is_window_resizing(self):
            if self._redraw_debounce_id is not None:
                try:
                    self.after_cancel(self._redraw_debounce_id)
                except Exception:
                    pass
                self._redraw_debounce_id = None
            self._redraw(fast=False)
        else:
            self._schedule_redraw()

    def _schedule_redraw(self):
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
        self._redraw_debounce_id = self.after(35, self._redraw)

    def _redraw(self, force: bool = False, fast: bool = False):
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
            self._redraw_debounce_id = None
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 24 or h < 40:
            return

        self._apply_inner_bounds(w, h)
        r = min(self.r, max(8, w // 2 - 2))
        if self._animating and fast:
            try:
                rx, ry, _, _ = get_widget_root_coords(self)
                qrx = (rx // 16) * 16
                qry = (ry // 16) * 16
                key = (w, h, r, qrx, qry, fast, is_opaque_mode())
                if not force and key == self._panel_cache_key and self._panel_photo is not None and self.find_withtag("card_bg"):
                    return
                self._panel_photo = AmbientMeshEngine.get_shared().create_sliced_panel_photo(
                    base_w=max(w, SIDEBAR_WIDTH_EXPANDED),
                    w=w,
                    h=h,
                    r=r,
                    root_x=qrx,
                    root_y=qry,
                    tint_rgba=GLASS_FILL_RGBA,
                    border_rgba=GLASS_BORDER_RGBA,
                    master=self,
                )
                self._panel_cache_key = key
                old_bg = self.find_withtag("card_bg")
                if len(old_bg) == 1 and self.type(old_bg[0]) == "image":
                    self.coords(old_bg[0], 0, 0)
                    self.itemconfigure(old_bg[0], image=self._panel_photo)
                else:
                    self.create_image(0, 0, image=self._panel_photo, anchor=tk.NW, tags="card_bg")
                    if old_bg:
                        self.delete(*old_bg)
                self.tag_lower("card_bg")
                return
            except Exception:
                pass

        if _render_panel_glass_bg(
            self,
            w=w,
            h=h,
            r=r,
            tint_rgba=GLASS_FILL_RGBA,
            border_rgba=GLASS_BORDER_RGBA,
            fast=fast,
            force=force,
            cache_attr="_panel_cache_key",
        ):
            return

        self._panel_cache_key = None
        old_bg = self.find_withtag("card_bg")
        draw_liquid_glass_panel(
            self,
            x1=1,
            y1=1,
            x2=w - 1,
            y2=h - 1,
            r=r,
            fill=THEME["tree_bg"],
            border=THEME["glass_border"],
            rim_highlight=THEME["glass_rim"],
            refraction=THEME["glass_refraction"],
            shadow=False,
            tags="card_bg",
        )
        self.tag_lower("card_bg")
        if old_bg:
            self.delete(*old_bg)


class SidebarSectionCanvas(tk.Canvas):
    """Seamless glass section header inside the sidebar navigation scroller."""

    def __init__(self, parent: tk.Widget, text: str, height: int = 22, show_divider: bool = False):
        super().__init__(parent, height=height, bg=THEME["tree_bg"], highlightthickness=0, bd=0)
        self.show_divider = show_divider
        self._fade_alpha: Optional[float] = None
        text_y = 12 if show_divider else 3
        self.item_text = self.create_text(
            10,
            text_y,
            text=text,
            fill=THEME["text_tertiary"],
            font=(FONT_DISPLAY, 7, "bold"),
            anchor=tk.NW,
            tags="sec_fg",
        )
        self.label_adapter = _CanvasTextWidgetAdapter(self, self.item_text, text=text, fg=THEME["text_tertiary"])
        self.bind("<Configure>", lambda e: self._redraw(), add="+")

    def set_fade(self, alpha: Optional[float]):
        new_alpha = None if (alpha is None or alpha >= 0.99) else max(0.0, min(1.0, float(alpha)))
        self._fade_alpha = new_alpha
        self._apply_fade_colors()

    def _apply_fade_colors(self):
        a = self._fade_alpha
        label_visible = getattr(self.label_adapter, "_visible", True)
        try:
            base = THEME["surface_alt"]
            if a is None:
                self.itemconfigure(
                    self.item_text,
                    fill=self.label_adapter.cget("fg"),
                    state="normal" if label_visible else "hidden",
                )
                self.itemconfigure("sec_div", fill=THEME["glass_border"], state="normal")
            elif a <= 0.04:
                self.itemconfigure("sec_div", state="hidden")
                self.itemconfigure(self.item_text, state="hidden")
            else:
                self.itemconfigure("sec_div", state="normal", fill=interpolate_color(base, THEME["glass_border"], a))
                if label_visible:
                    self.itemconfigure(
                        self.item_text,
                        state="normal",
                        fill=interpolate_color(base, self.label_adapter.cget("fg"), a),
                    )
                else:
                    self.itemconfigure(self.item_text, state="hidden")
        except Exception:
            pass

    def _redraw(self, force: bool = False):
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 10 or h < 6:
            return
        resizing = _is_window_resizing(self)
        opaque = is_opaque_mode()
        if force:
            self._bg_mesh_key = None  # type: ignore[attr-defined]
            self._sec_cache_key = None
        rx, ry, _, _ = get_widget_root_coords(self)
        skey = (w, self.show_divider, self._fade_alpha, opaque, "resizing" if resizing else ((rx // 16) * 16, (ry // 16) * 16))
        if not force and getattr(self, "_sec_cache_key", None) == skey and self.find_withtag("bg_mesh"):
            return
        self._sec_cache_key = skey

        _apply_canvas_glass_backdrop(self, tint_rgba=GLASS_FILL_RGBA)
        old_div = self.find_withtag("sec_div")
        if self.show_divider and w > 24:
            if len(old_div) == 1:
                self.coords(old_div[0], 10, 5, w - 10, 5)
            else:
                if old_div:
                    self.delete(*old_div)
                self.create_line(10, 5, w - 10, 5, fill=THEME["glass_border"], width=1, tags="sec_div")
        elif old_div:
            self.delete(*old_div)
        self.tag_raise("sec_div")
        self.tag_raise("sec_fg")
        self._apply_fade_colors()


class TactileTableContainer(tk.Canvas):
    """3D tactile rounded container for the downloads table with drop shadow and specular highlight."""

    INNER_PAD = 10

    def _calc_pad(self) -> int:
        return max(self.INNER_PAD, int(math.ceil(self.r * (1.0 - 1.0 / math.sqrt(2.0)))) + 3)

    def __init__(self, parent: tk.Widget, r: int = 14):
        bg_col = parent.cget("bg") if hasattr(parent, "cget") else THEME["bg_dark"]
        super().__init__(parent, bg=bg_col, highlightthickness=0)
        self.r = r

        # Inner frame to hold treeview and scrollbar, inset cleanly from rounded rim
        pad = self._calc_pad()
        self.inner_frame = tk.Frame(self, bg=THEME["tree_bg"])
        self.win_id = self.create_window(pad, pad, window=self.inner_frame, anchor=tk.NW)

        self._panel_cache_key: Optional[tuple[Any, ...]] = None
        self._sliding = False
        self._redraw_debounce_id: Optional[str] = None
        self.bind("<Configure>", self._on_configure)
        _bind_redraw_cleanup(self, "_redraw_debounce_id")

    def set_sliding(self, sliding: bool):
        self._sliding = sliding
        if not sliding:
            self._redraw(force=True, fast=False)

    def _apply_inner_bounds(self, w: int, h: int):
        pad = self._calc_pad()
        bounds = (pad, pad, max(10, w - (pad * 2)), max(10, h - (pad * 2)))
        if getattr(self, "_last_inner_bounds", None) != bounds:
            self._last_inner_bounds = bounds
            self.coords(self.win_id, bounds[0], bounds[1])
            self.itemconfigure(self.win_id, width=bounds[2], height=bounds[3])

    def _on_configure(self, _event=None):
        w = self.winfo_width()
        h = self.winfo_height()
        if w >= 20 and h >= 20:
            self._apply_inner_bounds(w, h)
        if self._sliding:
            self._redraw(fast=True)
        elif _is_window_resizing(self):
            if self._redraw_debounce_id is not None:
                try:
                    self.after_cancel(self._redraw_debounce_id)
                except Exception:
                    pass
                self._redraw_debounce_id = None
            self._redraw(fast=False)
        else:
            self._schedule_redraw()

    def _schedule_redraw(self, event=None):
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
        self._redraw_debounce_id = self.after(35, self._redraw)

    def _redraw(self, event=None, force: bool = False, fast: bool = False):
        if self._redraw_debounce_id is not None:
            try:
                self.after_cancel(self._redraw_debounce_id)
            except Exception:
                pass
            self._redraw_debounce_id = None
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 50 or h < 50:
            return
        # Always keep inner frame inset aligned cleanly when dimensions changed
        self._apply_inner_bounds(w, h)

        r = self.r
        if not _render_panel_glass_bg(
            self,
            w=w,
            h=h,
            r=r,
            tint_rgba=TABLE_SURFACE_RGBA,
            border_rgba=GLASS_BORDER_RGBA,
            fast=fast,
            force=force,
            cache_attr="_panel_cache_key",
        ):
            old_bg = self.find_withtag("card_bg")
            draw_liquid_glass_panel(
                self,
                x1=2,
                y1=2,
                x2=w - 2,
                y2=h - 2,
                r=r,
                fill=THEME["tree_bg"],
                border=THEME["glass_border"],
                rim_highlight=THEME["glass_rim"],
                refraction=THEME["glass_refraction"],
                shadow=True,
                tags="card_bg",
            )
            self.tag_lower("card_bg")
            if old_bg:
                self.delete(*old_bg)


class SidebarNavScroller(tk.Frame):
    """Scrollable container for sidebar navigation items at compact window heights.

    Wraps a canvas + inner frame with an auto-hiding GlassThinScrollbar;
    mousewheel scroll activates only while the pointer hovers the nav area.
    """

    def __init__(self, parent: tk.Widget, bg: str):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, bd=0, highlightthickness=0)
        self._bg_photo: Optional[Any] = None
        self._bg_cache_key: Optional[tuple[int, int, int, int, int]] = None
        self.scrollbar = GlassThinScrollbar(
            self,
            command=self._on_scrollbar_move,
            width=6,
            bg=bg,
            glass_backdrop=True,
            tint_rgba=GLASS_FILL_RGBA,
        )
        self._scrollbar_packed = False
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor=tk.NW)
        self.inner.bind("<Configure>", lambda e: self._update_scrollregion())
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.bind("<Enter>", self._bind_wheel, add="+")
        self.bind("<Leave>", self._unbind_wheel, add="+")

    def _redraw_backdrop(self, force: bool = False):
        try:
            w = self.canvas.winfo_width()
            h = self.canvas.winfo_height()
            if w < 10 or h < 10:
                return
            top = self.canvas.winfo_toplevel()
            rx, ry, _, _ = get_widget_root_coords(self.canvas)
            qrx = (rx // 16) * 16
            qry = (ry // 16) * 16
            cy0 = int(self.canvas.canvasy(0))
            sliding = bool(getattr(top, "_sidebar_animating", False))
            resizing = bool(getattr(top, "_window_resizing", False))
            opaque = is_opaque_mode()
            has_bg = self.canvas.find_withtag("glass_bg")
            if sliding and self._bg_cache_key is not None and has_bg:
                pw, ph, prx, pry, pcy, popq = self._bg_cache_key
                if pw >= w and ph >= h and abs(prx - qrx) <= 16 and abs(pry - qry) <= 16 and pcy == cy0 and popq == opaque:
                    self.canvas.tag_lower("glass_bg")
                    return
            if resizing and self._bg_cache_key is not None and has_bg:
                pw, ph, _prx, _pry, pcy, popq = self._bg_cache_key
                if pw >= w and ph >= h and pcy == cy0 and popq == opaque:
                    self.canvas.tag_lower("glass_bg")
                    return
            if sliding:
                qw = ((max(w, 210) + 15) // 16) * 16
                qh = ((h + 15) // 16) * 16
            elif resizing:
                qw = ((w + 127) // 128) * 128
                qh = ((h + 127) // 128) * 128
            else:
                qw = ((w + 15) // 16) * 16
                qh = ((h + 15) // 16) * 16
            key = (qw, qh, qrx, qry, cy0, opaque)
            if force or key != self._bg_cache_key or self._bg_photo is None:
                self._bg_photo = AmbientMeshEngine.get_shared().create_glass_backdrop(
                    w=qw,
                    h=qh,
                    root_x=qrx,
                    root_y=qry,
                    tint_rgba=GLASS_FILL_RGBA,
                    master=self.canvas,
                )
                self._bg_cache_key = key
                if len(has_bg) == 1 and self.canvas.type(has_bg[0]) == "image":
                    self.canvas.coords(has_bg[0], 0, cy0)
                    self.canvas.itemconfigure(has_bg[0], image=self._bg_photo)
                else:
                    self.canvas.create_image(0, cy0, image=self._bg_photo, anchor=tk.NW, tags="glass_bg")
                    if has_bg:
                        self.canvas.delete(*has_bg)
                self.canvas.tag_lower("glass_bg")
        except Exception:
            pass

    def _update_scrollregion(self):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        first, last = self.canvas.yview()
        self._on_scroll(first, last)

    def _on_scroll(self, first: float | str, last: float | str):
        f_val, l_val = float(first), float(last)
        needs_scroll = (l_val - f_val) < 0.995
        if needs_scroll and not self._scrollbar_packed:
            self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            self._scrollbar_packed = True
        elif not needs_scroll and self._scrollbar_packed:
            self.scrollbar.pack_forget()
            self._scrollbar_packed = False
        if self._scrollbar_packed:
            self.scrollbar.set(f_val, l_val)
        self._redraw_backdrop()

    def _on_scrollbar_move(self, action: str, frac_str: str):
        self.canvas.yview(action, frac_str)
        self._redraw_backdrop(force=True)
        self._refresh_children_backdrop()

    def _on_canvas_configure(self, event):
        self.canvas.itemconfigure(self._win, width=event.width)
        self._update_scrollregion()
        self._redraw_backdrop()

    def _refresh_children_backdrop(self):
        self._redraw_backdrop(force=True)
        for child in self.inner.winfo_children():
            if hasattr(child, "_redraw"):
                try:
                    child._redraw(force=True)
                except Exception:
                    pass

    def _bind_wheel(self, _event=None):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel, add="+")

    def _unbind_wheel(self, _event=None):
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except Exception:
            pass

    def _on_wheel(self, event):
        first, last = self.canvas.yview()
        if (last - first) >= 0.999:
            return "break"
        self.canvas.yview_scroll(int(-1 * (event.delta / 120.0)), "units")
        self._refresh_children_backdrop()
        return "break"


class _SidebarPipAdapter:
    """Compatibility adapter for compact mode phone notification pip assertions."""

    def __init__(self, item: "SidebarNavItem"):
        self._item = item

    def place_info(self) -> dict[str, str]:
        if self._item.is_compact and self._item.count > 0:
            return {"x": "19", "y": "3"}
        return {}


class _SidebarBadgeAdapter:
    """Compatibility adapter for lbl_badge assertions."""

    def __init__(self, item: "SidebarNavItem"):
        self._item = item

    def config(self, **kwargs):
        self.configure(**kwargs)

    def configure(self, **kwargs):
        if "text" in kwargs:
            try:
                self._item.count = int(kwargs["text"])
            except Exception:
                pass
            self._item._redraw()

    def cget(self, key: str):
        if key == "text":
            return str(self._item.count)
        if key in ("fg", "foreground"):
            return THEME["accent_glow"] if self._item.is_active else THEME["text_tertiary"]
        return ""

    def pack_info(self) -> dict[str, str]:
        if not self._item.is_compact:
            return {"side": "right"}
        return {}


class _SidebarLabelAdapter:
    """Compatibility adapter for lbl_text assertions."""

    def __init__(self, item: "SidebarNavItem"):
        self._item = item

    def config(self, **kwargs):
        self.configure(**kwargs)

    def configure(self, **kwargs):
        if "text" in kwargs:
            self._item.raw_text = str(kwargs["text"])
        if "fg" in kwargs or "foreground" in kwargs:
            self._item._fade_fg_override = str(kwargs.get("fg") or kwargs.get("foreground"))
        self._item._redraw()

    def cget(self, key: str):
        if key == "text":
            return self._item.raw_text
        if key in ("fg", "foreground"):
            return self._item._fade_fg_override or ("#ffffff" if self._item.is_active else THEME["text_secondary"])
        return ""


class SidebarNavItem(tk.Canvas):
    """Liquid Glass sidebar navigation pill item with rounded glass active state & live count capsule."""

    def __init__(
        self,
        parent: tk.Widget,
        icon: str,
        text: str,
        key: str,
        on_click: Optional[Any] = None,
        on_double_click: Optional[Any] = None,
    ):
        super().__init__(parent, bg=THEME["tree_bg"], highlightthickness=0, bd=0, cursor="hand2", height=32, takefocus=True)
        self.key = key
        self.icon_glyph = icon.replace("\ufe0f", "")
        self.raw_text = text
        self.on_click = on_click
        self.on_double_click = on_double_click
        self.is_active = False
        self.is_compact = False
        self.is_hovered = False
        self.is_focused = False
        self.count = 0
        self._fade_alpha: Optional[float] = None
        self._fade_fg_override: Optional[str] = None
        self._fade_badge_bg_override: Optional[str] = None
        self._fade_badge_fg_override: Optional[str] = None

        self.badge_pip = _SidebarPipAdapter(self)
        self.badge_canvas = self.badge_pip  # Backward compatibility alias for tests
        self.lbl_text = _SidebarLabelAdapter(self)
        self.lbl_badge = _SidebarBadgeAdapter(self)

        self.bind("<Configure>", lambda e: self._redraw(), add="+")
        self.bind("<Button-1>", self._on_pointer_click, add="+")
        self.bind("<Double-Button-1>", lambda e: self._handle_double_click(), add="+")
        self.bind("<Enter>", lambda e: self._on_enter(), add="+")
        self.bind("<Leave>", lambda e: self._on_leave(), add="+")
        self.bind("<FocusIn>", lambda _e: self._on_focus(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._on_focus(False), add="+")
        self.bind("<space>", self._on_key_activate, add="+")
        self.bind("<Return>", self._on_key_activate, add="+")
        self.bind("<Up>", lambda _e: self._step_sibling(-1), add="+")
        self.bind("<Down>", lambda _e: self._step_sibling(1), add="+")

    def set_row_height(self, height: int):
        try:
            if int(self.cget("height")) != height:
                self.configure(height=height)
        except Exception:
            pass

    def _redraw(self, force: bool = False):
        if force:
            self._bg_mesh_key = None  # type: ignore[attr-defined]
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 16 or h < 16:
            return

        mid_y = h // 2
        compact_layout = self.is_compact or w < 100
        a = self._fade_alpha
        fade_base = THEME["surface_alt"]

        sliding = False
        resizing = False
        try:
            top = self.winfo_toplevel()
            sliding = bool(getattr(top, "_sidebar_animating", False))
            resizing = bool(getattr(top, "_window_resizing", False))
        except Exception:
            pass
        if sliding or resizing:
            coord_bucket: Any = "anim"
        else:
            rx, ry, _, _ = get_widget_root_coords(self)
            coord_bucket = ((rx // 16) * 16, (ry // 16) * 16)
        show_focus = self.is_focused and is_keyboard_focus_visible(self)
        nav_state = (
            w, h, compact_layout, self.is_active, self.is_hovered, show_focus, self.count,
            a, self.raw_text, self._fade_fg_override, self._fade_badge_fg_override,
            is_opaque_mode(), coord_bucket,
        )
        prev_state = getattr(self, "_last_nav_state", None)
        if not force and self.find_withtag("nav_fg") and self.find_withtag("bg_mesh"):
            if prev_state == nav_state or (
                (sliding or resizing) and prev_state is not None and prev_state[:-1] == nav_state[:-1]
            ):
                return
        self._last_nav_state = nav_state

        self.delete("nav_fg")
        _apply_canvas_glass_backdrop(self, tint_rgba=GLASS_FILL_RGBA)

        # 1. Translucent rounded glass pill for active or hovered state
        if compact_layout:
            cx = (w // 2) if w <= 54 else 23
            px1, py1, px2, py2 = max(4, cx - 17), 2, min(w - 4, cx + 17), h - 2
        else:
            px1, py1, px2, py2 = 4, 2, w - 4, h - 2
        if self.is_active and (a is None or a > 0.03):
            pill_fill = interpolate_color(fade_base, THEME["nav_active_fill"], a) if a is not None else THEME["nav_active_fill"]
            pill_outline = THEME["focus_ring"] if show_focus else (
                interpolate_color(fade_base, THEME["nav_active_border"], a) if a is not None else THEME["nav_active_border"]
            )
            draw_round_rectangle(self, px1, py1, px2, py2, r=RADIUS_BTN, fill=pill_fill, outline=pill_outline, width=2 if show_focus else 1, tags="nav_fg")
        elif self.is_hovered and (a is None or a > 0.05):
            hov_fill = interpolate_color(fade_base, "#171e2b", a) if a is not None else "#171e2b"
            hov_outline = THEME["focus_ring"] if show_focus else (
                interpolate_color(fade_base, THEME["border"], a) if a is not None else THEME["border"]
            )
            draw_round_rectangle(self, px1, py1, px2, py2, r=RADIUS_BTN, fill=hov_fill, outline=hov_outline, width=2 if show_focus else 1, tags="nav_fg")
        elif show_focus and (a is None or a > 0.05):
            draw_round_rectangle(self, px1, py1, px2, py2, r=RADIUS_BTN, fill="", outline=THEME["focus_ring"], width=2, tags="nav_fg")

        # 2. Compact icon-only mode (for collapsed 56px sidebar rail)
        if compact_layout:
            icon_x = (w // 2) if w <= 54 else 23
            icon_fg = THEME["accent_glow"] if self.is_active else THEME["text_secondary"]
            if a is not None and self.is_active:
                icon_fg = interpolate_color(THEME["text_secondary"], THEME["accent_glow"], a)
            self.create_text(icon_x, mid_y, text=self.icon_glyph, fill=icon_fg, font=(FONT_DISPLAY, 10), anchor=tk.CENTER, tags="nav_fg")
            if self.count > 0 and (a is None or a > 0.04):
                pip_fill = interpolate_color(fade_base, THEME["danger"], a) if a is not None else THEME["danger"]
                dx = icon_x + 7
                self.create_oval(dx, 5, dx + 7, 12, fill=pip_fill, outline=THEME["tree_bg"], width=1, tags="nav_fg")
            return

        # 3. Expanded clean label + right-aligned tabular count numeral (per approved mockup)
        if a is not None and a <= 0.03:
            return
        badge_str = str(self.count)
        badge_x = w - 14
        badge_w = max(18, len(badge_str) * 7 + 8)
        badge_fg = self._fade_badge_fg_override or (THEME["accent_glow"] if self.is_active else THEME["text_muted"])
        if a is not None:
            badge_fg = self._fade_badge_fg_override or interpolate_color(fade_base, badge_fg, a)

        self.create_text(
            badge_x,
            mid_y,
            text=badge_str,
            fill=badge_fg,
            font=(FONT_DISPLAY, 9, "bold" if self.is_active else "normal"),
            anchor=tk.E,
            tags="nav_fg",
        )

        text_x = 14
        avail_w = max(20, (badge_x - badge_w) - text_x - 6)
        txt_font = (FONT_DISPLAY if self.is_active else FONT_FAMILY, 9, "bold" if self.is_active else "normal")
        disp_text = self._fit_label(self.raw_text, avail_w, txt_font)
        text_fg = self._fade_fg_override or (THEME["text_primary"] if self.is_active else THEME["text_secondary"])
        if a is not None and not self._fade_fg_override:
            text_fg = interpolate_color(fade_base, text_fg, a)
        self.create_text(text_x, mid_y, text=disp_text, fill=text_fg, font=txt_font, anchor=tk.W, tags="nav_fg")

    def _fit_label(self, text: str, max_w: int, font_spec: Any) -> str:
        cache = getattr(self, "_fit_label_cache", None)
        if cache is None:
            cache = {}
            self._fit_label_cache = cache
        ckey = (text, max_w, font_spec)
        if ckey in cache:
            return cache[ckey]
        try:
            f_map = getattr(self, "_font_cache", None)
            if f_map is None:
                f_map = {}
                self._font_cache = f_map
            f = f_map.get(font_spec)
            if f is None:
                f = tkfont.Font(root=self, font=font_spec)
                f_map[font_spec] = f
            if f.measure(text) <= max_w:
                res = text
            else:
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if f.measure(text[:mid] + "…") <= max_w:
                        lo = mid
                    else:
                        hi = mid - 1
                res = text[:lo] + "…" if lo > 0 else text
            if len(cache) > 128:
                cache.clear()
            cache[ckey] = res
            return res
        except Exception:
            return text

    def set_compact(self, compact: bool, redraw: bool = True):
        self.is_compact = compact
        if redraw:
            self._redraw(force=True)

    def set_text_fade(self, alpha: float, redraw: bool = True):
        if alpha >= 0.99:
            self._fade_alpha = None
            self._fade_fg_override = None
            self._fade_badge_bg_override = None
            self._fade_badge_fg_override = None
        else:
            a = max(0.0, min(1.0, float(alpha)))
            self._fade_alpha = a
            bg_col = THEME["nav_active_fill"] if self.is_active else THEME["surface_alt"]
            target_fg = THEME["text_primary"] if self.is_active else THEME["text_secondary"]
            target_badge_fg = THEME["accent_glow"] if self.is_active else THEME["text_tertiary"]
            self._fade_fg_override = interpolate_color(bg_col, target_fg, a)
            self._fade_badge_fg_override = interpolate_color(bg_col, target_badge_fg, a)
            self._fade_badge_bg_override = interpolate_color(bg_col, THEME["input_bg"], a)
        if redraw:
            self._redraw()

    def _on_focus(self, focused: bool):
        self.is_focused = bool(focused)
        self._redraw()

    def _on_pointer_click(self, _e=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        self._handle_click()

    def _on_key_activate(self, _e=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        self._handle_click()
        return "break"

    def _step_sibling(self, delta: int):
        try:
            siblings = [w for w in self.master.winfo_children() if isinstance(w, SidebarNavItem)]
            if self in siblings and len(siblings) > 1:
                mark_focus_visible(self.winfo_toplevel(), True)
                nxt = siblings[(siblings.index(self) + delta) % len(siblings)]
                nxt.focus_set()
                mark_focus_visible(self.winfo_toplevel(), True, refresh_widget=nxt)
        except Exception:
            pass
        return "break"

    def _handle_click(self):
        if self.on_click:
            self.on_click(self.key)

    def _handle_double_click(self):
        if self.on_double_click:
            self.on_double_click(self.key)

    def set_active(self, active: bool):
        self.is_active = active
        if not active:
            self.is_hovered = False
        self._fade_fg_override = None
        self._fade_badge_bg_override = None
        self._fade_badge_fg_override = None
        self._redraw()

    def set_count(self, count: int):
        if self.count == count:
            return
        self.count = count
        self._redraw()

    def set_label(self, new_text: str):
        self.raw_text = new_text
        self._redraw()

    def _on_enter(self):
        if not self.is_active:
            self.is_hovered = True
            self._redraw()

    def _on_leave(self):
        if self.is_hovered:
            self.is_hovered = False
            self._redraw()


SIDEBAR_WIDTH_EXPANDED = 232
SIDEBAR_WIDTH_COMPACT = 56


class ModernMainPaned:
    """Permanent place()-managed paned layout for sidebar and right pane.

    Keeps both panes in one geometry manager permanently (never unmapping right_pane
    or switching pack <-> place), eliminating Win32 DWM black expose flashes during transitions.
    """

    def __init__(self, parent: tk.Misc, bg: str):
        self.container = tk.Frame(parent, bg=bg)
        self._panes: list[tk.Widget] = []
        self._sidebar_width: int = SIDEBAR_WIDTH_EXPANDED
        self._sidebar_visible: bool = True
        self._manual_layout: bool = False
        self._details_widget: Optional[tk.Widget] = None
        self._details_width: int = 0
        self._details_overlay: bool = False
        self._hold_right_width_during_slide: bool = False
        self._on_container_resize: Optional[Any] = None
        self.container.bind("<Configure>", self._on_configure, add="+")

    def set_details(self, widget: Optional[tk.Widget], width: int, relayout: bool = True):
        self._details_widget = widget
        self._details_width = max(0, int(width))
        if relayout and not self._manual_layout:
            self.layout_now()

    def pack(self, **kwargs):
        return self.container.pack(**kwargs)

    def _on_configure(self, event=None):
        if self._on_container_resize is not None and event is not None:
            try:
                self._on_container_resize(event.width, event.height)
            except Exception:
                pass
        if not self._manual_layout:
            self.layout_now()

    def layout_now(self):
        if not self._panes:
            return
        cw = self.container.winfo_width()
        ch = self.container.winfo_height()
        sidebar = self._panes[0] if len(self._panes) >= 1 else None
        right = self._panes[1] if len(self._panes) >= 2 else None
        if cw < 20 or ch < 20:
            if sidebar is not None and self._sidebar_visible:
                sidebar.configure(width=self._sidebar_width)
            return
        if sidebar is not None:
            if self._sidebar_visible:
                sidebar.place(x=0, y=0, width=self._sidebar_width, height=ch)
            elif sidebar.winfo_manager() == "place":
                sidebar.place_forget()

        top_win = self.container.winfo_toplevel()
        win_w = top_win.winfo_width() if top_win.winfo_width() > 100 else (cw + 32)
        win_h = top_win.winfo_height() if top_win.winfo_height() > 100 else (ch + 57)
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=self._sidebar_visible,
            sb_w=self._sidebar_width,
            details_w=self._details_width if self._details_widget is not None else 0,
        )
        self._details_overlay = bool(dm["overlay"])
        if right is not None:
            if not self._hold_right_width_during_slide:
                right.place(x=dm["rx_rel"], y=0, width=max(100, dm["center_w"]), height=ch)
        if self._details_widget is not None:
            if hasattr(self._details_widget, "set_overlay_mode"):
                self._details_widget.set_overlay_mode(self._details_overlay)
            if dm["open"] and dm["det_w"] > 4:
                self._details_widget.place(
                    x=dm["det_x_rel"],
                    y=dm["det_y_rel"],
                    width=dm["det_w"],
                    height=dm["det_h"],
                )
                tk.Misc.lift(self._details_widget)
            elif self._details_widget.winfo_manager() == "place":
                self._details_widget.place_forget()

    def set_sidebar(self, visible: bool, width: Optional[int] = None):
        if width is not None:
            self._sidebar_width = int(width)
        self._sidebar_visible = bool(visible)
        self.layout_now()

    def add(self, widget: tk.Widget, **kwargs):
        if widget not in self._panes:
            if "before" in kwargs:
                self._panes.insert(0, widget)
            else:
                self._panes.append(widget)
        if len(self._panes) > 0 and widget == self._panes[0]:
            self._sidebar_visible = True
            try:
                req_w = int(widget.cget("width"))
                if req_w >= 40:
                    self._sidebar_width = req_w
            except Exception:
                pass
        self.layout_now()

    def forget(self, widget: tk.Widget):
        try:
            if self._panes and widget == self._panes[0]:
                self._sidebar_visible = False
                if widget.winfo_manager() == "place":
                    widget.place_forget()
                self.layout_now()
            elif widget.winfo_manager() == "place":
                widget.place_forget()
        except Exception:
            pass

    def panes(self) -> list[tk.Widget]:
        return list(self._panes)

    def sash_place(self, idx: int, x: int, y: int):
        if self._panes:
            try:
                self._sidebar_width = int(x)
                self._panes[0]["width"] = int(x)
                if not self._manual_layout:
                    self.layout_now()
            except Exception:
                pass

    def paneconfig(self, *args, **kwargs):
        pass

    def sash_coord(self, idx: int):
        if self._panes:
            try:
                w = self._panes[0].winfo_width()
                return (w if w > 1 else self._sidebar_width, 1)
            except Exception:
                return (self._sidebar_width, 1)
        return (self._sidebar_width, 1)


def _drain_window_paint(root: tk.Misc):
    """Flush pending Tk geometry and paint events immediately without sleeping."""
    try:
        root.update_idletasks()
        for _ in range(128):
            if not root.tk.dooneevent(38):
                break
    except Exception:
        pass


class _SidebarTransitionOverlay:
    """High-FPS stationary Canvas compositor used exclusively while animating sidebar transitions.

    Avoids resizing 15+ nested Win32 HWNDs per frame (~120-210ms) so collapse/expand/hide/show
    runs at 60+ FPS in lockstep with zero HWND unmaps, zero black blinks, and zero right-edge lag.
    """

    def __init__(self, app: "JPDApp"):
        self.app = app
        self.canvas = tk.Canvas(app.paned.container, bg=THEME["bg_dark"], highlightthickness=0, bd=0)
        self.active: bool = False
        self.mode: str = "compact"
        self.anim_dims: tuple[int, int] = (0, 0)
        self.cur_sb_x: int = 0
        self.cur_sb_w: int = SIDEBAR_WIDTH_EXPANDED
        self.cur_fade: float = 1.0
        self.cur_compact: bool = False
        self._snap: dict[str, Any] = {}
        self._photos: dict[str, Any] = {}
        self._fonts: dict[Any, tkfont.Font] = {}
        self._fit_cache: dict[tuple[Any, ...], str] = {}
        self._raw_measure: dict[tuple[str, Any], int] = {}
        self._base_ids: set[int] = set()
        self._rp_handles: dict[str, Any] = {}
        self._sb_built_sig: Optional[tuple[Any, ...]] = None
        self._sb_last_x: int = 0
        self._sb_top_id: Optional[int] = None
        self._gap_sb_id: Optional[int] = None
        self._gap_left_id: Optional[int] = None

    def _font(self, spec: Any) -> tkfont.Font:
        f = self._fonts.get(spec)
        if f is None:
            f = tkfont.Font(root=self.canvas, font=spec)
            self._fonts[spec] = f
        return f

    def _fit_text(self, text: str, max_w: int, spec: Any) -> str:
        if max_w <= 6 or not text:
            return ""
        ck = (text, max_w, spec)
        hit = self._fit_cache.get(ck)
        if hit is not None:
            return hit
        f = self._font(spec)
        rk = (text, spec)
        raw_w = self._raw_measure.get(rk)
        if raw_w is None:
            raw_w = f.measure(text)
            self._raw_measure[rk] = raw_w
        if raw_w <= max_w:
            res = text
        elif (text, spec) in getattr(self, "_prefix_tables", {}):
            pts = self._prefix_tables[(text, spec)]
            cut = 0
            for idx_p in range(1, len(pts)):
                c1, w1 = pts[idx_p]
                if w1 > max_w:
                    c0, w0 = pts[idx_p - 1]
                    frac = max(0.0, min(1.0, (max_w - w0) / max(1, w1 - w0)))
                    cut = c0 + int((c1 - c0) * frac)
                    break
                cut = c1
            res = (text[:cut] + "…") if cut > 0 else "…"
        else:
            lo = max(0, min(len(text), int(len(text) * max(0.05, (max_w - 10) / max(1, raw_w)))))
            hi = len(text)
            if f.measure(text[:lo] + "…") > max_w:
                hi = lo
                lo = 0
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if f.measure(text[:mid] + "…") <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            res = (text[:lo] + "…") if lo > 0 else "…"
        if len(self._fit_cache) > 512:
            self._fit_cache.clear()
        self._fit_cache[ck] = res
        return res

    def begin(
        self,
        mode: str,
        start_sb_x: int,
        start_sb_w: int,
        start_fade: float,
        start_compact: bool,
        target_sb_w: int,
        target_visible: bool,
    ) -> bool:
        app = self.app
        cont = app.paned.container
        cw_full = cont.winfo_width()
        ch = cont.winfo_height()
        if cw_full < 120 or ch < 80:
            return False

        # When Details is docked on the right, constrain sidebar/center transition overlay to left of Details
        det_w = int(getattr(app.paned, "_details_width", 0) or 0)
        det_docked = det_w > 0 and not bool(getattr(app.paned, "_details_overlay", False))
        cw = max(120, cw_full - (det_w + min(16, int(round(16 * det_w / max(1, DETAILS_PANEL_WIDTH)))))) if det_docked else cw_full

        retarget_ok = self.active and self.anim_dims == (cw, ch) and bool(self._snap)
        self.mode = mode
        if not retarget_ok:
            self._capture_snapshot(cw, ch, target_sb_w, target_visible)
        else:
            self._retarget_cols(target_sb_w, target_visible)

        self.cur_sb_x = int(start_sb_x)
        self.cur_sb_w = int(start_sb_w)
        self.cur_fade = float(start_fade)
        self.cur_compact = bool(start_compact)
        self.active = True

        # Render frame 0 BEFORE placing/mapping canvas so no empty black frame can ever show
        self.canvas.configure(width=cw, height=ch)
        if not retarget_ok:
            self.canvas.delete("all")
            self._base_ids.clear()
            self._rp_handles.clear()
            self._sb_built_sig = None
            self._sb_top_id = None
            self._gap_sb_id = None
            self._gap_left_id = None
        self.render(self.cur_sb_x, self.cur_sb_w, self.cur_fade, self.cur_compact)
        app.paned._manual_layout = True
        self.canvas.place(x=0, y=0, width=cw, height=ch)
        tk.Misc.lift(self.canvas)
        return True

    def _retarget_cols(self, target_sb_w: int, target_visible: bool):
        snap = self._snap
        cw = snap["cw"]
        tpad = snap["tpad"]
        sb_col_w = snap["sb_col_w"]
        target_rw = max(100, cw - ((target_sb_w + 16) if target_visible else 0))
        target_vw = max(100, target_rw - (2 * tpad) - sb_col_w)
        snap["end_cols"] = self.app.tree.compute_column_widths(target_vw)

    def _capture_snapshot(self, cw: int, ch: int, target_sb_w: int, target_visible: bool):
        app = self.app
        cont = app.paned.container
        top = app.root
        pan_rx = max(0, cont.winfo_rootx() - top.winfo_rootx())
        pan_ry = max(0, cont.winfo_rooty() - top.winfo_rooty())
        cont_top_y = cont.winfo_rooty()

        hdr_h = app.stat_bar.winfo_y() if app.stat_bar.winfo_y() >= 30 else 54
        stat_h = app.stat_bar.winfo_height()
        if stat_h < 40:
            stat_h = 92
        tc_y = app.table_container.winfo_y() if app.table_container.winfo_y() >= (hdr_h + stat_h) else (hdr_h + stat_h + 60)
        stat_gap = max(8, tc_y - (hdr_h + stat_h))
        tpad = app.table_container._calc_pad()

        eng = AmbientMeshEngine.get_shared()
        self._photos = {
            "mesh_hdr": eng.create_glass_backdrop(cw, hdr_h, pan_rx, pan_ry, GLASS_FILL_RGBA, master=self.canvas),
            "mesh_kpi": eng.create_glass_backdrop(cw, stat_h, pan_rx, pan_ry + hdr_h, GLASS_FILL_RGBA, master=self.canvas),
            "mesh_ctx": eng.create_glass_backdrop(cw, stat_gap, pan_rx, pan_ry + hdr_h + stat_h, GLASS_FILL_RGBA, master=self.canvas),
            "mesh_body": eng.create_glass_backdrop(cw, max(2, ch - tc_y), pan_rx, pan_ry + tc_y, TABLE_SURFACE_RGBA, master=self.canvas),
            "kpi_c": eng.get_corner_cutout_overlays(RADIUS_LG, THEME["bg_dark"], GLASS_BORDER_RGBA, True, False, self.canvas),
            "tbl_c": eng.get_corner_cutout_overlays(RADIUS_LG, THEME["bg_dark"], GLASS_BORDER_RGBA, True, False, self.canvas),
            "sb_tops": {},
            "empty_cards": {},
        }

        # Sidebar capture (handle case where sidebar was hidden/unmapped safely)
        sb_mapped = bool(app.sidebar_frame.winfo_ismapped())
        pad_x_ref, pad_y_ref = app.sidebar_frame._calc_pads(app.sidebar_frame.winfo_width() if sb_mapped else (SIDEBAR_WIDTH_COMPACT if app.sidebar_compact else SIDEBAR_WIDTH_EXPANDED))
        nav_top_y = (app.nav_scroller.canvas.winfo_rooty() - cont_top_y) if sb_mapped else (pad_y_ref + 26)
        sb_bot_y = (app.sidebar_bottom.winfo_rooty() - cont_top_y) if sb_mapped else max(nav_top_y + 40, ch - pad_y_ref - 82)
        nav_bot_y = (nav_top_y + app.nav_scroller.canvas.winfo_height()) if sb_mapped else sb_bot_y

        scroll_y = 0
        try:
            scroll_y = int(app.nav_scroller.canvas.canvasy(0))
        except Exception:
            scroll_y = 0

        nav_entries: list[dict[str, Any]] = []
        # Deterministic vertical offsets cleanly matching packed scroller order when unmapped
        cur_y = nav_top_y - scroll_y
        ordered_entries = [
            *[("item", app.sidebar_items[k], 32) for k in ("all", "in_progress", "finished", "failed") if k in app.sidebar_items],
            ("sec", app.frame_sec_kategori, 26),
            *[("item", app.sidebar_items[k], 32) for k in ("video", "music", "pictures", "programs", "documents", "compressed") if k in app.sidebar_items],
        ]
        for kind, widget, fallback_h in ordered_entries:
            h = widget.winfo_height() if (sb_mapped and widget.winfo_height() >= 10) else fallback_h
            wy = (widget.winfo_rooty() - cont_top_y) if sb_mapped else cur_y
            cur_y += h
            if kind == "sec":
                nav_entries.append({
                    "kind": "sec",
                    "y": wy,
                    "h": h,
                    "text": widget.label_adapter.cget("text"),
                    "fg": widget.label_adapter.cget("fg"),
                    "show_divider": bool(widget.show_divider),
                })
            else:
                nav_entries.append({
                    "kind": "item",
                    "y": wy,
                    "h": h,
                    "key": widget.key,
                    "icon": widget.icon_glyph,
                    "text": widget.raw_text,
                    "count": int(widget.count),
                    "is_active": bool(widget.is_active),
                    "is_hovered": bool(widget.is_hovered),
                })

        # Transfer strip snapshot
        strip_info = {
            "speed_title": app.stat_bar._speed_title,
            "speed_num": app.stat_bar._speed_num,
            "speed_unit": app.stat_bar._speed_unit,
            "run_title": app.stat_bar._lbl_run_title,
            "q_title": app.stat_bar._lbl_q_title,
            "files_title": app.stat_bar._lbl_files_title,
            "run_val": str(app.stat_bar._running_count),
            "q_val": str(app.stat_bar._queued_count),
            "files_val": str(app.stat_bar._files_count),
        }

        # Table metadata (rendering uses GlassTableView.paint_overlay_table single source of truth)
        tree = app.tree
        sb_col_w = tree.scrollbar.winfo_width() if tree.scrollbar.winfo_ismapped() else 8

        self.anim_dims = (cw, ch)
        self._fit_cache.clear()
        self._raw_measure.clear()
        page_title = app.lbl_page_title.cget("text") if hasattr(app, "lbl_page_title") else tr("nav_all")
        self._snap = {
            "cw": cw,
            "ch": ch,
            "pan_rx": pan_rx,
            "pan_ry": pan_ry,
            "hdr_h": hdr_h,
            "stat_h": stat_h,
            "stat_gap": stat_gap,
            "tc_y": tc_y,
            "tpad": tpad,
            "nav_top_y": nav_top_y,
            "nav_bot_y": nav_bot_y,
            "sb_bot_y": sb_bot_y,
            "page_title": page_title,
            "nav_title": tr("sec_library"),
            "nav_title_fg": app.lbl_sec_pustaka.cget("fg") if hasattr(app, "lbl_sec_pustaka") else THEME["text_tertiary"],
            "sec_storage": tr("sec_saving_to"),
            "storage_path": app.storage_card.lbl_path.cget("text"),
            "storage_btn": app.storage_card.btn_open.cget("text"),
            "nav_entries": nav_entries,
            "strip_info": strip_info,
            "sb_col_w": sb_col_w,
            "start_sb_w": max(1, int(app.sidebar_frame.winfo_width() or SIDEBAR_WIDTH_EXPANDED)),
        }

    def _create_rounded_outline(self, x1: int, y1: int, x2: int, y2: int, ckey: str, tags: str) -> dict[str, Any]:
        tl, tr_i, bl, br, top_hex, bot_hex, border_hex, pad = self._photos[ckey]
        c = self.canvas
        h = {
            "top": c.create_line(x1 + pad, y1, x2 - pad, y1, fill=top_hex, width=1, tags=tags),
            "bot": c.create_line(x1 + pad, y2 - 1, x2 - pad, y2 - 1, fill=bot_hex, width=1, tags=tags),
            "left": c.create_line(x1, y1 + pad, x1, y2 - pad, fill=border_hex, width=1, tags=tags),
            "right": c.create_line(x2 - 1, y1 + pad, x2 - 1, y2 - pad, fill=border_hex, width=1, tags=tags),
            "tl": c.create_image(x1, y1, image=tl, anchor=tk.NW, tags=tags),
            "bl": c.create_image(x1, y2 - pad, image=bl, anchor=tk.NW, tags=tags),
            "tr": c.create_image(x2 - pad, y1, image=tr_i, anchor=tk.NW, tags=tags),
            "br": c.create_image(x2 - pad, y2 - pad, image=br, anchor=tk.NW, tags=tags),
            "pad": pad,
            "vis": True,
            "lvis": True,
            "cvis": True,
        }
        return h

    def _move_rounded_outline(self, h: dict[str, Any], x1: int, y1: int, x2: int, y2: int):
        c = self.canvas
        pad = h["pad"]
        if x2 - x1 < 2 * pad + 2 or y2 - y1 < 2 * pad + 2:
            if h["vis"]:
                for k in ("top", "bot", "left", "right", "tl", "bl", "tr", "br"):
                    c.itemconfigure(h[k], state="hidden")
                h["vis"] = False
                h["lvis"] = False
                h["cvis"] = False
            return
        if not h["vis"]:
            for k in ("top", "bot", "tr", "br", "right"):
                c.itemconfigure(h[k], state="normal")
            h["vis"] = True
        c.coords(h["top"], max(0, x1 + pad), y1, x2 - pad, y1)
        c.coords(h["bot"], max(0, x1 + pad), y2 - 1, x2 - pad, y2 - 1)
        need_l = x1 >= 0
        if need_l != h["lvis"]:
            c.itemconfigure(h["left"], state="normal" if need_l else "hidden")
            h["lvis"] = need_l
        if need_l:
            c.coords(h["left"], x1, y1 + pad, x1, y2 - pad)
        c.coords(h["right"], x2 - 1, y1 + pad, x2 - 1, y2 - pad)
        need_c = x1 >= -pad
        if need_c != h["cvis"]:
            st_c = "normal" if need_c else "hidden"
            c.itemconfigure(h["tl"], state=st_c)
            c.itemconfigure(h["bl"], state=st_c)
            h["cvis"] = need_c
        if need_c:
            c.coords(h["tl"], x1, y1)
            c.coords(h["bl"], x1, y2 - pad)
        c.coords(h["tr"], x2 - pad, y1)
        c.coords(h["br"], x2 - pad, y2 - pad)

    def _draw_rounded_outline(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        ckey: str,
        tags: str = "ov_sb",
        right_edge: bool = True,
    ):
        tl, tr_i, bl, br, top_hex, bot_hex, border_hex, pad = self._photos[ckey]
        c = self.canvas
        if x2 - x1 < 2 * pad + 2 or y2 - y1 < 2 * pad + 2:
            return
        c.create_line(x1 + pad, y1, x2 - pad, y1, fill=top_hex, width=1, tags=tags)
        c.create_line(x1 + pad, y2 - 1, x2 - pad, y2 - 1, fill=bot_hex, width=1, tags=tags)
        if x1 >= 0:
            c.create_line(x1, y1 + pad, x1, y2 - pad, fill=border_hex, width=1, tags=tags)
        if right_edge:
            c.create_line(x2 - 1, y1 + pad, x2 - 1, y2 - pad, fill=border_hex, width=1, tags=tags)
        if x1 >= -pad:
            c.create_image(x1, y1, image=tl, anchor=tk.NW, tags=tags)
            c.create_image(x1, y2 - pad, image=bl, anchor=tk.NW, tags=tags)
        c.create_image(x2 - pad, y1, image=tr_i, anchor=tk.NW, tags=tags)
        c.create_image(x2 - pad, y2 - pad, image=br, anchor=tk.NW, tags=tags)

    def _draw_pill_outline(self, x1: int, y1: int, x2: int, y2: int, r: int, fill: str, outline: str, tags: str = "ov_sb"):
        draw_round_rectangle(self.canvas, x1, y1, x2, y2, r=r, fill=fill, outline=outline, width=1, tags=tags)

    def _draw_sidebar(self, sb_x: int, sb_w: int, fade_a: float, compact_inner: bool):
        c = self.canvas
        snap = self._snap
        ch = snap["ch"]
        sb_right = sb_x + sb_w

        # Fast-path horizontal drawer translation in visibility mode: 1 C move call!
        fade_bucket = 1.0 if fade_a >= 0.99 else round(fade_a, 3)
        sig = (sb_w, fade_bucket, compact_inner)
        if self.mode == "visibility" and self._sb_built_sig == sig and self._sb_built_sig is not None:
            dx = sb_x - self._sb_last_x
            if dx != 0:
                c.move("ov_sb", dx, 0)
                self._sb_last_x = sb_x
            return

        c.delete("ov_sb")
        self._sb_built_sig = sig
        self._sb_last_x = sb_x
        if sb_right <= 4:
            return

        pad_x, pad_y = (5, 11) if sb_w < 100 else (8, 10)
        inner_x = sb_x + pad_x
        inner_w = max(10, sb_w - (pad_x * 2))
        a = None if fade_a >= 0.99 else max(0.0, min(1.0, float(fade_a)))
        fade_base = THEME["surface_alt"]

        # 1. Header: LIBRARY section title + compact toggle icon
        if compact_inner:
            hx = inner_x + max(4, (inner_w - 26) // 2)
            hy = pad_y + 1
            if hx + 26 > -32:
                self._draw_pill_outline(hx, hy, hx + 26, hy + 26, 7, THEME["secondary_bg"], THEME["border"], tags="ov_sb")
                c.create_text(hx + 13, hy + 13, text="☰", fill=THEME["text_primary"], font=(FONT_DISPLAY, 9), anchor=tk.CENTER, tags="ov_sb")
        elif (a is None or a > 0.04) and inner_x + 12 < sb_right:
            tfg = snap["nav_title_fg"] if a is None else interpolate_color(fade_base, snap["nav_title_fg"], a)
            c.create_text(inner_x + 10, pad_y + 13, text=snap["nav_title"], fill=tfg, font=(FONT_DISPLAY, 7, "bold"), anchor=tk.W, tags="ov_sb")

        # 2. Nav items + Section headers clipped vertically inside scroller band
        ntop = snap["nav_top_y"]
        nbot = snap["nav_bot_y"]
        for entry in snap["nav_entries"]:
            ey = entry["y"]
            eh = entry["h"]
            if ey + eh <= ntop + 2 or ey >= nbot - 2:
                continue
            mid_y = ey + (eh // 2)
            if entry["kind"] == "sec":
                if not compact_inner and (a is None or a > 0.04):
                    sec_base = fade_base
                    if entry["show_divider"]:
                        div_col = THEME["glass_border"] if a is None else interpolate_color(sec_base, THEME["glass_border"], a)
                        if inner_x + 10 < inner_x + inner_w - 10:
                            c.create_line(inner_x + 10, ey + 5, inner_x + inner_w - 10, ey + 5, fill=div_col, width=1, tags="ov_sb")
                    s_fg = entry["fg"] if a is None else interpolate_color(sec_base, entry["fg"], a)
                    ty = ey + (12 if entry["show_divider"] else 3)
                    c.create_text(inner_x + 10, ty, text=entry["text"], fill=s_fg, font=(FONT_DISPLAY, 7, "bold"), anchor=tk.NW, tags="ov_sb")
                continue

            is_active = entry["is_active"]
            is_hovered = entry["is_hovered"]
            count = entry["count"]

            if compact_inner:
                cx = (inner_w // 2) if inner_w <= 54 else 23
                px1 = inner_x + max(4, cx - 17)
                px2 = inner_x + min(inner_w - 4, cx + 17)
            else:
                px1 = inner_x + 4
                px2 = inner_x + inner_w - 4

            if px2 > -40 and px2 - px1 >= 10:
                if is_active and (a is None or a > 0.03):
                    pfill = THEME["nav_active_fill"] if a is None else interpolate_color(fade_base, THEME["nav_active_fill"], a)
                    pout = THEME["nav_active_border"] if a is None else interpolate_color(fade_base, THEME["nav_active_border"], a)
                    self._draw_pill_outline(px1, ey + 2, px2, ey + eh - 2, RADIUS_BTN, pfill, pout, tags="ov_sb")
                elif is_hovered and (a is None or a > 0.05):
                    hfill = "#171e2b" if a is None else interpolate_color(fade_base, "#171e2b", a)
                    hout = THEME["border"] if a is None else interpolate_color(fade_base, THEME["border"], a)
                    self._draw_pill_outline(px1, ey + 2, px2, ey + eh - 2, RADIUS_BTN, hfill, hout, tags="ov_sb")

            if compact_inner:
                icon_x = inner_x + ((inner_w // 2) if inner_w <= 54 else 23)
                if icon_x < sb_right - 4:
                    icon_fg = THEME["accent_glow"] if is_active else THEME["text_secondary"]
                    if a is not None and is_active:
                        icon_fg = interpolate_color(THEME["text_secondary"], THEME["accent_glow"], a)
                    c.create_text(icon_x, mid_y, text=entry["icon"], fill=icon_fg, font=(FONT_DISPLAY, 10), anchor=tk.CENTER, tags="ov_sb")
                    if count > 0 and (a is None or a > 0.04):
                        pip_fill = THEME["danger"] if a is None else interpolate_color(fade_base, THEME["danger"], a)
                        dx = icon_x + 7
                        c.create_oval(dx, ey + 5, dx + 7, ey + 12, fill=pip_fill, outline=THEME["tree_bg"], width=1, tags="ov_sb")
            elif (a is None or a > 0.03) and inner_w >= 80:
                badge_str = str(count)
                bx2 = inner_x + inner_w - 14
                bg_base = THEME["nav_active_fill"] if is_active else fade_base
                bfg = THEME["accent_glow"] if is_active else THEME["text_muted"]
                if a is not None:
                    bfg = interpolate_color(bg_base, bfg, a)
                if bx2 > inner_x + 42:
                    c.create_text(bx2, mid_y, text=badge_str, fill=bfg, font=(FONT_DISPLAY, 9, "bold" if is_active else "normal"), anchor=tk.E, tags="ov_sb")
                text_x = inner_x + 14
                avail_w = max(10, (bx2 - max(18, len(badge_str) * 7 + 8)) - text_x - 6)
                if avail_w > 12:
                    t_spec = (FONT_DISPLAY if is_active else FONT_FAMILY, 9, "bold" if is_active else "normal")
                    disp = self._fit_text(entry["text"], avail_w, t_spec)
                    tfg = THEME["text_primary"] if is_active else THEME["text_secondary"]
                    if a is not None:
                        tfg = interpolate_color(bg_base, tfg, a)
                    c.create_text(text_x, mid_y, text=disp, fill=tfg, font=t_spec, anchor=tk.W, tags="ov_sb")

        # 3. Bottom Storage Block OR Compact Folder button
        sby = snap["sb_bot_y"]
        if compact_inner:
            if a is None or a > 0.03:
                cx1, cy1 = inner_x + max(4, (inner_w - 34) // 2), sby + 20
                fill = THEME["secondary_bg"] if a is None else interpolate_color(fade_base, THEME["secondary_bg"], a)
                brd = THEME["border"] if a is None else interpolate_color(fade_base, THEME["border"], a)
                tfg = THEME["text_primary"] if a is None else interpolate_color(fade_base, THEME["text_primary"], a)
                self._draw_pill_outline(cx1, cy1, cx1 + 34, cy1 + 34, 9, fill, brd, tags="ov_sb")
                c.create_text(cx1 + 17, cy1 + 17, text="📁", fill=tfg, font=(FONT_DISPLAY, 11), anchor=tk.CENTER, tags="ov_sb")
        else:
            if (a is None or a > 0.03) and inner_w >= 70:
                cx1, cy1, cx2 = inner_x, sby, inner_x + inner_w
                if cx2 > -20:
                    div_col = THEME["glass_border"] if a is None else interpolate_color(fade_base, THEME["glass_border"], a)
                    c.create_line(cx1 + 12, cy1 + 1, cx2 - 12, cy1 + 1, fill=div_col, width=1, tags="ov_sb")
                    st_col = THEME["text_muted"] if a is None else interpolate_color(fade_base, THEME["text_muted"], a)
                    sp_col = THEME["text_primary"] if a is None else interpolate_color(fade_base, THEME["text_primary"], a)
                    c.create_text(cx1 + 12, cy1 + 15, text=snap["sec_storage"], fill=st_col, font=(FONT_FAMILY, 8), anchor=tk.W, tags="ov_sb")
                    path_txt = self._fit_text(snap["storage_path"], max(20, inner_w - 24), (FONT_DISPLAY, 9, "bold"))
                    c.create_text(cx1 + 12, cy1 + 32, text=path_txt, fill=sp_col, font=(FONT_DISPLAY, 9, "bold"), anchor=tk.W, tags="ov_sb")
                    bx1, by1, bx2, by2 = cx1 + 10, cy1 + 48, cx2 - 10, cy1 + 76
                    if bx2 - bx1 > 20:
                        bfill = THEME["secondary_bg"] if a is None else interpolate_color(fade_base, THEME["secondary_bg"], a)
                        bbrd = THEME["glass_border"] if a is None else interpolate_color(fade_base, THEME["glass_border"], a)
                        btfg = THEME["text_primary"] if a is None else interpolate_color(fade_base, THEME["text_primary"], a)
                        self._draw_pill_outline(bx1, by1, bx2, by2, RADIUS_BTN, bfill, bbrd, tags="ov_sb")
                        bdisp = self._fit_text(snap["storage_btn"], max(16, (bx2 - bx1) - 12), (FONT_FAMILY, 8, "bold"))
                        c.create_text((bx1 + bx2) // 2, (by1 + by2) // 2, text=bdisp, fill=btfg, font=(FONT_FAMILY, 8, "bold"), anchor=tk.CENTER, tags="ov_sb")

        if sb_right >= 24:
            self._draw_rounded_outline(sb_x, 0, sb_right, ch, "tbl_c", tags="ov_sb")

    def _build_right_pane_items(self):
        c = self.canvas
        snap = self._snap
        cw = snap["cw"]
        ch = snap["ch"]
        hdr_h = snap["hdr_h"]
        stat_h = snap["stat_h"]
        stat_gap = snap["stat_gap"]
        tpad = snap["tpad"]
        gap_bg = THEME["bg_dark"]
        tc_y = snap["tc_y"]
        st_info = snap["strip_info"]

        h: dict[str, Any] = {
            "hdr_bg": c.create_rectangle(0, 0, cw, hdr_h, fill=gap_bg, outline="", tags="ov_rp"),
            "page_title": c.create_text(0, 20, text=snap["page_title"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 16, "bold"), anchor=tk.W, tags="ov_rp"),
            "strip_outline": self._create_rounded_outline(0, hdr_h, 100, hdr_h + stat_h, "kpi_c", "ov_rp"),
            "strip_speed_lbl": c.create_text(0, 0, text=st_info["speed_title"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.W, tags="ov_rp"),
            "strip_speed_num": c.create_text(0, 0, text=f"{st_info['speed_num']} {st_info['speed_unit']}", fill=THEME["text_primary"], font=(FONT_DISPLAY, 18, "bold"), anchor=tk.W, tags="ov_rp"),
            "strip_run_lbl": c.create_text(0, 0, text=st_info["run_title"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.E, tags="ov_rp"),
            "strip_run_val": c.create_text(0, 0, text=st_info["run_val"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 13, "bold"), anchor=tk.E, tags="ov_rp"),
            "ctx_bg": c.create_rectangle(0, hdr_h + stat_h, cw, tc_y, fill=gap_bg, outline="", tags="ov_rp"),
            "tbl_ov_state": {},
            "tbl_outline": None,
        }

        h["tbl_outline"] = self._create_rounded_outline(0, tc_y, cw, ch, "tbl_c", "ov_rp")
        self._rp_handles = h

    def _draw_right_pane(self, rx: int, rw: int):
        if not self._rp_handles:
            self._build_right_pane_items()
        c = self.canvas
        snap = self._snap
        h = self._rp_handles
        cw = snap["cw"]
        ch = snap["ch"]
        hdr_h = snap["hdr_h"]
        stat_h = snap["stat_h"]
        tpad = snap["tpad"]
        tc_y = snap["tc_y"]

        # 1. Header + Single Transfer Strip + Contextual Gap
        c.coords(h["hdr_bg"], rx, 0, cw, hdr_h)
        c.coords(h["page_title"], rx, max(16, hdr_h // 2 - 4))
        self._move_rounded_outline(h["strip_outline"], rx, hdr_h, rx + rw, hdr_h + stat_h)
        smid_y = hdr_h + stat_h // 2
        c.coords(h["strip_speed_lbl"], rx + 22, smid_y - 16)
        c.coords(h["strip_speed_num"], rx + 22, smid_y + 10)
        c.coords(h["strip_run_lbl"], rx + rw - 22, smid_y - 12)
        c.coords(h["strip_run_val"], rx + rw - 22, smid_y + 10)
        c.coords(h["ctx_bg"], rx, hdr_h + stat_h, cw, tc_y)

        # 2. Single-source Table via GlassTableView.paint_overlay_table
        ix = rx + tpad
        iy = tc_y + tpad
        iw = max(40, rw - (2 * tpad))
        ih = max(40, (ch - tc_y) - (2 * tpad))
        self.app.tree.paint_overlay_table(
            c,
            h["tbl_ov_state"],
            ox=ix,
            oy=iy,
            iw=iw,
            ih=ih,
            tags="ov_rp",
        )

        self._move_rounded_outline(h["tbl_outline"], rx, tc_y, cw, ch)

    def render(self, sb_x: int, sb_w: int, fade_alpha: float, compact_inner: bool):
        c = self.canvas
        snap = self._snap
        if not snap:
            return

        cw = snap["cw"]
        ch = snap["ch"]
        hdr_h = snap["hdr_h"]
        stat_h = snap["stat_h"]
        tc_y = snap["tc_y"]
        pan_rx = snap["pan_rx"]
        pan_ry = snap["pan_ry"]
        gap_bg = THEME["bg_dark"]

        self.cur_sb_x = int(sb_x)
        self.cur_sb_w = int(sb_w)
        self.cur_fade = float(fade_alpha)
        self.cur_compact = bool(compact_inner)

        # Layer order created once cleanly: ov_base -> sb_top -> ov_gaps -> ov_sb -> ov_rp
        if not self._base_ids:
            b1 = c.create_image(0, hdr_h, image=self._photos["mesh_kpi"], anchor=tk.NW, tags="ov_base")
            b2 = c.create_image(0, tc_y, image=self._photos["mesh_body"], anchor=tk.NW, tags="ov_base")
            self._sb_top_id = c.create_image(0, 0, anchor=tk.NW, state="hidden", tags="ov_base")
            self._gap_sb_id = c.create_rectangle(0, 0, 1, ch, fill=gap_bg, outline="", state="hidden", tags="ov_gaps")
            self._gap_left_id = c.create_rectangle(0, 0, 1, ch, fill=gap_bg, outline="", state="hidden", tags="ov_gaps")
            self._base_ids = {b1, b2, self._sb_top_id, self._gap_sb_id, self._gap_left_id}

        sb_right = sb_x + sb_w
        if sb_right > 0:
            vis_x = max(0, sb_x)
            vis_w = sb_right - vis_x
            if vis_w > 0:
                tkey = (vis_w, vis_x)
                sb_top = self._photos["sb_tops"].get(tkey)
                if sb_top is None:
                    sb_top = AmbientMeshEngine.get_shared().create_glass_backdrop(
                        vis_w, ch, pan_rx + vis_x, pan_ry, GLASS_FILL_RGBA, master=c
                    )
                    self._photos["sb_tops"][tkey] = sb_top
                c.itemconfigure(self._sb_top_id, image=sb_top, state="normal")
                c.coords(self._sb_top_id, vis_x, 0)
            else:
                c.itemconfigure(self._sb_top_id, state="hidden")
        else:
            c.itemconfigure(self._sb_top_id, state="hidden")

        rx = max(0, sb_right + 16)
        rw = max(100, cw - rx)
        gap_l = max(0, sb_right)
        if rx > gap_l:
            c.itemconfigure(self._gap_sb_id, state="normal")
            c.coords(self._gap_sb_id, gap_l, 0, rx, ch)
        else:
            c.itemconfigure(self._gap_sb_id, state="hidden")
        if sb_x > 0:
            c.itemconfigure(self._gap_left_id, state="normal")
            c.coords(self._gap_left_id, 0, 0, sb_x, ch)
        else:
            c.itemconfigure(self._gap_left_id, state="hidden")

        self._draw_right_pane(rx, rw)
        self._draw_sidebar(sb_x, sb_w, fade_alpha, compact_inner)

    def hide(self):
        self.active = False
        try:
            self.canvas.place_forget()
            self.canvas.delete("all")
        except Exception:
            pass
        self._base_ids.clear()
        self._rp_handles.clear()
        self._sb_built_sig = None
        self._sb_top_id = None
        self._gap_sb_id = None
        self._gap_left_id = None
        self._photos.clear()
        self._snap.clear()
        self._fit_cache.clear()
        self._raw_measure.clear()
        self._prefix_tables.clear()
        self.app.paned._manual_layout = False


class _WindowResizeOverlay:
    """High-FPS single-Canvas live resize compositor (Option B) used during active window drag.

    Captures settled controls once via Win32 PrintWindow with 4x SSAA rounded alpha masks
    (and 3-slice stretch for Search), invokes GlassTableView.paint_overlay_table and
    TransferStripPanel helpers as single sources of truth, uses actual panel heights so mesh
    crops match settled backdrops, and stays live during long drags via sync_live().
    """

    def __init__(
        self,
        app: "JPDApp",
        canvas: Optional[tk.Canvas] = None,
        right_only: bool = False,
        skip_canvas_resize: bool = False,
    ):
        self.app = app
        self.canvas = canvas if canvas is not None else tk.Canvas(app.root, bg=THEME["bg_dark"], highlightthickness=0, bd=0)
        self._right_only: bool = bool(right_only)
        self._skip_canvas_resize: bool = bool(skip_canvas_resize)
        self._pre_det_pil: Any = None
        self._pre_det_photo: Any = None
        self.active: bool = False
        self._snap: dict[str, Any] = {}
        self._items: dict[str, Any] = {}
        self._tbl_ov_state: dict[str, Any] = {}
        self._det_ov_state: dict[str, Any] = {}
        self._det_cur_overlay: bool = False
        self._nav_pool: list[dict[str, Any]] = []
        self._photos: dict[str, Any] = {}
        self._backdrop_photos: dict[tuple[Any, ...], Any] = {}
        self._crop_pils: dict[str, Any] = {}
        self._crop_sigs: dict[str, Any] = {}
        self._dyn_btn_photos: dict[tuple[Any, ...], Any] = {}
        self._spark_cache: dict[tuple[Any, ...], Any] = {}
        self._rim_masters: dict[str, Any] = {}
        self._rim_cache: dict[tuple[str, int], Any] = {}
        self._perm_cut: Any = None
        self._perm_cut_det_ov: Any = None
        self._perm_cut_opaque: Any = None
        self._bg_caps: dict[str, Any] = {}
        self._fonts: dict[Any, tkfont.Font] = {}
        self._raw_measure: dict[tuple[str, Any], int] = {}
        self._fit_cache: dict[tuple[Any, ...], str] = {}
        self._last_dims: tuple[int, int] = (0, 0)
        self._dpi: int = 96

    def _font(self, spec: Any) -> tkfont.Font:
        f = self._fonts.get(spec)
        if f is None:
            f = tkfont.Font(root=self.canvas, font=spec)
            self._fonts[spec] = f
        return f

    def _measure_raw(self, text: str, spec: Any) -> int:
        rk = (text, spec)
        v = self._raw_measure.get(rk)
        if v is None:
            v = self._font(spec).measure(text)
            self._raw_measure[rk] = v
        return v

    def _fit_text(self, text: str, max_w: int, spec: Any) -> str:
        if max_w <= 8 or not text:
            return ""
        ck = (text, (max_w // 8) * 8, spec)
        hit = self._fit_cache.get(ck)
        if hit is not None:
            return hit
        f = self._font(spec)
        rk = (text, spec)
        raw_w = self._raw_measure.get(rk)
        if raw_w is None:
            raw_w = f.measure(text)
            self._raw_measure[rk] = raw_w
        if raw_w <= max_w:
            res = text
        else:
            ell = "…"
            ell_w = self._measure_raw(ell, spec)
            if max_w < ell_w:
                res = ""
            else:
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if f.measure(text[:mid] + ell) <= max_w:
                        lo = mid
                    else:
                        hi = mid - 1
                res = (text[:lo] + ell) if lo > 0 else ell
        if len(self._fit_cache) > 1024:
            self._fit_cache.clear()
        self._fit_cache[ck] = res
        return res

    def _clip_text_raw(self, text: str, max_w: int, spec: Any) -> str:
        """Clips text without ellipsis to match tk.Entry horizontal clipping."""
        if max_w <= 4 or not text:
            return ""
        ck = ("raw_clip", text, (max_w // 4) * 4, spec)
        hit = self._fit_cache.get(ck)
        if hit is not None:
            return hit
        f = self._font(spec)
        if f.measure(text) <= max_w:
            res = text
        else:
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if f.measure(text[:mid]) <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            res = text[:lo]
        if len(self._fit_cache) > 1024:
            self._fit_cache.clear()
        self._fit_cache[ck] = res
        return res

    def _collect_nav_entries(self) -> list[dict[str, Any]]:
        app = self.app
        nav_entries: list[dict[str, Any]] = []
        lib_keys = ("all", "in_progress", "finished", "failed")
        cat_keys = ("video", "music", "pictures", "programs", "documents", "compressed")
        ordered: list[tuple[str, Any]] = []
        for k in lib_keys:
            if k in app.sidebar_items:
                ordered.append(("item", app.sidebar_items[k]))
        if hasattr(app, "frame_sec_kategori"):
            ordered.append(("sec", app.frame_sec_kategori))
        for k in cat_keys:
            if k in app.sidebar_items:
                ordered.append(("item", app.sidebar_items[k]))
        for kind, widget in ordered:
            if kind == "sec":
                nav_entries.append({
                    "kind": "sec",
                    "text": widget.label_adapter.cget("text") if hasattr(widget, "label_adapter") else tr("sec_categories"),
                    "show_divider": bool(getattr(widget, "show_divider", True)),
                })
            else:
                nav_entries.append({
                    "kind": "item",
                    "key": widget.key,
                    "icon": widget.icon_glyph,
                    "text": widget.raw_text,
                    "count": str(widget.count),
                    "count_num": int(widget.count),
                    "is_active": bool(widget.is_active),
                    "is_hovered": bool(widget.is_hovered),
                })
        return nav_entries

    def _crop_widget_rgba(
        self,
        im_win: Any,
        widget: Optional[tk.Widget],
        radius: int,
        inset: int = 1,
    ) -> tuple[Optional[Any], int, int]:
        if im_win is None or widget is None:
            return None, 0, 0
        try:
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                return None, 0, 0
            tx1, ty1, _, _ = get_widget_root_coords(widget)
            tw = int(widget.winfo_width() or 0)
            th = int(widget.winfo_height() or 0)
            tx2, ty2 = tx1 + tw, ty1 + th
            if 0 <= tx1 and 0 <= ty1 and tw >= 8 and th >= 8 and tx2 <= im_win.width and ty2 <= im_win.height:
                cropped = im_win.crop((tx1, ty1, tx2, ty2)).convert("RGBA")
                cropped.putalpha(_get_rounded_alpha_mask(tw, th, radius, inset=inset))
                return cropped, tw, th
        except Exception:
            pass
        return None, 0, 0

    def _photo_from_pil(self, key: str, pil_im: Any) -> Any:
        from PIL import ImageTk

        ph = ImageTk.PhotoImage(pil_im, master=self.canvas)
        self._photos[key] = ph
        return ph

    def _get_live_btn_photo(
        self,
        key: str,
        w: int,
        h: int,
        radius: int,
        kind: str,
        text: str,
        icon_name: Optional[str],
        state: str,
    ) -> Any:
        sig = (w, h, kind, text, icon_name, state)
        if sig == self._crop_sigs.get(key) and f"btn_{key}" in self._photos:
            return self._photos[f"btn_{key}"]
        dyn_k = (key, *sig, self._dpi)
        cached = self._dyn_btn_photos.get(dyn_k)
        if cached is None:
            from PIL import ImageTk

            pil_im = _render_button_rgba_fallback(w, h, radius, kind, text, icon_name, state=state, dpi=self._dpi)
            pil_im.putalpha(_get_rounded_alpha_mask(w, h, radius, inset=1))
            cached = ImageTk.PhotoImage(pil_im, master=self.canvas)
            if len(self._dyn_btn_photos) > 48:
                self._dyn_btn_photos.pop(next(iter(self._dyn_btn_photos)))
            self._dyn_btn_photos[dyn_k] = cached
        self._photos[f"btn_{key}_dyn"] = cached
        return cached

    def _get_search_mid_photo(self, mid_w: int) -> Optional[Any]:
        mid_col = self._crop_pils.get("search_mid")
        if mid_col is None:
            return None
        mid_w = max(1, int(mid_w))
        k = f"search_mid_{mid_w}"
        ph = self._photos.get(k)
        if ph is not None:
            return ph
        from PIL import Image, ImageTk

        tw = max(1, mid_col.width)
        if tw == 1:
            stretched = mid_col.resize((mid_w, mid_col.height), Image.Resampling.NEAREST)
        else:
            stretched = Image.new("RGBA", (mid_w, mid_col.height))
            for px in range(0, mid_w, tw):
                stretched.paste(mid_col, (px, 0))
            if mid_w > 0 and (mid_w % tw) != 0:
                pass  # Image.paste safely clips past right boundary
        ph = ImageTk.PhotoImage(stretched, master=self.canvas)
        # Keep search mid cache compact
        if len(self._photos) > 96:
            for mk in list(self._photos.keys()):
                if mk.startswith("search_mid_"):
                    self._photos.pop(mk, None)
        self._photos[k] = ph
        return ph

    def _capture_snapshot(
        self,
        win_w: int,
        win_h: int,
        *,
        pre_im_win: Any = None,
        det_override: Optional[tuple[bool, int, dict[str, Any], bool]] = None,
        skip_win_capture: bool = False,
    ):
        app = self.app
        self._dpi = get_window_dpi(app.root)
        sb_vis = bool(getattr(app, "sidebar_visible", True))
        sb_cmp = bool(getattr(app, "sidebar_compact", False))
        sb_w = (SIDEBAR_WIDTH_COMPACT if sb_cmp else SIDEBAR_WIDTH_EXPANDED) if sb_vis else 0
        sb_pad_x, sb_pad_y = app.sidebar_frame._calc_pads(sb_w if sb_vis else SIDEBAR_WIDTH_EXPANDED) if hasattr(app, "sidebar_frame") else (8, 10)
        tpad = app.table_container._calc_pad() if hasattr(app, "table_container") else 10

        search_query = ""
        search_ph = tr("tb_search_placeholder")
        search_focused = False
        if hasattr(app, "search_entry_capsule"):
            cap = app.search_entry_capsule
            search_query = cap.get().strip()
            search_ph = getattr(cap, "_full_placeholder", search_ph)
            search_focused = bool(getattr(cap, "is_focused", False))

        sb = app.stat_bar
        add_btn = app.btn_add
        opts_btn = app.btn_opts
        p_btn = app.btn_toggle_pause_resume
        d_btn = app.btn_delete
        c_btn = app.btn_clean
        sa_btn = getattr(app, "btn_start_all_queued", None)

        def _btn_dims(btn: Optional[tk.Widget], fw: int, fh: int) -> tuple[int, int]:
            if btn is None:
                return fw, fh
            try:
                bw = int(btn.winfo_width() or btn.winfo_reqwidth() or fw)
                bh = int(btn.winfo_height() or btn.winfo_reqheight() or fh)
                return max(16, bw), max(16, bh)
            except Exception:
                return fw, fh

        add_w, add_h = _btn_dims(add_btn, 100, 38)
        opts_w, opts_h = _btn_dims(opts_btn, 38, 38)
        p_w, p_h = _btn_dims(p_btn, 72, 30)
        d_w, d_h = _btn_dims(d_btn, 78, 30)
        c_w, c_h = _btn_dims(c_btn, 106, 30)
        sa_w, sa_h = _btn_dims(sa_btn, 102, 30)
        sa_cur_txt = sa_btn.cget("text") if sa_btn else tr("tb_start_all_count", count=0)
        sa_full_txt = getattr(app, "_start_all_full_label", None) or sa_cur_txt or tr("tb_start_all_count", count=0)
        sa_full_tw = self._measure_raw(sa_full_txt, FONT_BODY)
        open_btn = app.storage_card.btn_open if hasattr(app, "storage_card") and hasattr(app.storage_card, "btn_open") else None
        open_w, open_h = _btn_dims(open_btn, 196, 28)
        ham_btn = getattr(app, "btn_hamburger", None)
        ham_w, ham_h = _btn_dims(ham_btn, 30 if sb_cmp else 24, 22)
        cfolder_btn = getattr(app, "btn_compact_folder", None)
        cf_w, cf_h = _btn_dims(cfolder_btn, 34, 34)

        sel_txt = app.lbl_selection_count.cget("text") if app.lbl_selection_count else ""
        sel_req_w = int(app.lbl_selection_count.winfo_reqwidth()) if app.lbl_selection_count else self._measure_raw(sel_txt, (FONT_FAMILY, 9))
        sel_pad_delta = max(0, sel_req_w - self._measure_raw(sel_txt, (FONT_FAMILY, 9)))

        search_cap_w = int(app.search_entry_capsule.winfo_width() or 260) if hasattr(app, "search_entry_capsule") else 260
        search_cap_h = int(app.search_entry_capsule.winfo_height() or 38) if hasattr(app, "search_entry_capsule") else 38
        page_title_txt = app.lbl_page_title.cget("text") if app.lbl_page_title else ""
        try:
            _title_sz_cur = 14 if (app.header_frame.winfo_width() or win_w) < 620 else 16
            _raw_tw = self._measure_raw(page_title_txt, (FONT_DISPLAY, _title_sz_cur, "bold"))
            title_pad = max(0, int(app.lbl_page_title.winfo_reqwidth()) - _raw_tw) if app.lbl_page_title else 5
        except Exception:
            title_pad = 5

        if det_override is not None:
            det_open, det_w, det_snap, det_copied = det_override
        else:
            det_panel = getattr(app, "details_panel", None)
            det_w = int(det_panel.target_width) if det_panel is not None else 0
            det_snap = det_panel.get_snapshot() if det_panel is not None else {"mode": "hidden"}
            det_copied = bool(det_panel.copied_feedback_active) if det_panel is not None else False
            det_open = det_w > 0 and det_snap.get("mode", "hidden") != "hidden"

        self._snap = {
            "det_open": det_open,
            "det_w": det_w if det_open else 0,
            "det_snap": det_snap,
            "det_copied": det_copied,
            "sb_vis": sb_vis,
            "sb_cmp": sb_cmp,
            "sb_w": sb_w,
            "sb_pad_x": sb_pad_x,
            "sb_pad_y": sb_pad_y,
            "tpad": tpad,
            "nav_entries": [] if self._right_only else self._collect_nav_entries(),
            "storage_title": app.storage_card.lbl_title.cget("text") if hasattr(app, "storage_card") else "",
            "storage_path": getattr(app.storage_card, "_display_path", "") if hasattr(app, "storage_card") else "",
            "open_folder_txt": open_btn.cget("text") if open_btn else "",
            "page_title": page_title_txt,
            "title_pad": title_pad,
            "search_query": search_query,
            "search_ph": search_ph,
            "search_focused": search_focused,
            "search_h": search_cap_h,
            "has_query": bool(search_query),
            "add_txt": add_btn.cget("text") if add_btn else tr("tb_add_url"),
            "add_w": add_w,
            "add_h": add_h,
            "opts_w": opts_w,
            "opts_h": opts_h,
            "speed_title": sb._speed_title,
            "speed_num": sb._speed_num,
            "speed_unit": sb._speed_unit,
            "run_title": sb._lbl_run_title,
            "q_title": sb._lbl_q_title,
            "files_title": sb._lbl_files_title,
            "run_val": str(sb._running_count),
            "q_val": str(sb._queued_count),
            "files_val": str(sb._files_count),
            "history": list(sb._history[-60:]),
            "sel_txt": sel_txt,
            "sel_fg": app.lbl_selection_count.cget("fg") if app.lbl_selection_count else THEME["text_muted"],
            "sel_w": sel_req_w,
            "sel_pad_delta": sel_pad_delta,
            "pause_txt": p_btn.cget("text") if p_btn else tr("tb_pause"),
            "pause_icon": p_btn.cget("icon") if p_btn else "pause",
            "pause_state": p_btn.cget("state") if p_btn else "disabled",
            "p_w": p_w,
            "p_h": p_h,
            "del_txt": d_btn.cget("text") if d_btn else tr("tb_remove"),
            "del_state": d_btn.cget("state") if d_btn else "disabled",
            "d_w": d_w,
            "d_h": d_h,
            "clean_txt": c_btn.cget("text") if c_btn else tr("tb_clear_finished_count", count=0),
            "clean_state": c_btn.cget("state") if c_btn else "normal",
            "c_w": c_w,
            "c_h": c_h,
            "sa_cur_txt": sa_cur_txt,
            "sa_full_txt": sa_full_txt,
            "sa_full_tw": sa_full_tw,
            "sa_state": sa_btn.cget("state") if sa_btn else "disabled",
            "sa_w": sa_w,
            "sa_h": sa_h,
            "ctx_padx": int(getattr(p_btn, "padx", 11)) if p_btn else 11,
            "open_w": open_w,
            "open_h": open_h,
            "ham_w": ham_w,
            "ham_h": ham_h,
            "cf_w": cf_w,
            "cf_h": cf_h,
            "status_left": app.statusbar.cget("text") if hasattr(app, "statusbar") else "",
            "status_right": app.lbl_status_ipc.cget("text") if hasattr(app, "lbl_status_ipc") else "",
            "status_right_fg": app.lbl_status_ipc.cget("fg") if hasattr(app, "lbl_status_ipc") else THEME["accent_glow"],
        }

        eng = AmbientMeshEngine.get_shared()
        op_mode = is_opaque_mode()
        parent_ov = getattr(app, "_resize_overlay", None)
        if parent_ov is not None and parent_ov is not self and self._perm_cut is None:
            if parent_ov._perm_cut is not None and parent_ov._perm_cut_opaque == op_mode:
                self._perm_cut = parent_ov._perm_cut
                self._perm_cut_det_ov = parent_ov._perm_cut_det_ov
                self._perm_cut_opaque = parent_ov._perm_cut_opaque
            if not self._rim_masters and parent_ov._rim_masters:
                self._rim_masters = parent_ov._rim_masters
        need_det_ov_cut = not (self._right_only and self._skip_canvas_resize)
        if self._perm_cut is None or self._perm_cut_opaque != op_mode:
            self._perm_cut = eng.get_corner_cutout_overlays(
                RADIUS_PANEL, THEME["bg_dark"], GLASS_BORDER_RGBA, True, False, self.canvas
            )
            if need_det_ov_cut:
                det_ov_b = (GLASS_BORDER_RGBA[0], GLASS_BORDER_RGBA[1], GLASS_BORDER_RGBA[2], 34)
                self._perm_cut_det_ov = eng.get_corner_cutout_overlays(
                    RADIUS_PANEL, THEME["bg_dark"], det_ov_b, True, False, self.canvas
                )
            else:
                self._perm_cut_det_ov = None
            self._perm_cut_opaque = op_mode
            if parent_ov is not None and parent_ov is not self:
                if parent_ov._perm_cut is None and self._perm_cut_det_ov is not None:
                    parent_ov._perm_cut = self._perm_cut
                    parent_ov._perm_cut_det_ov = self._perm_cut_det_ov
                    parent_ov._perm_cut_opaque = op_mode
        elif need_det_ov_cut and self._perm_cut_det_ov is None:
            det_ov_b = (GLASS_BORDER_RGBA[0], GLASS_BORDER_RGBA[1], GLASS_BORDER_RGBA[2], 34)
            self._perm_cut_det_ov = eng.get_corner_cutout_overlays(
                RADIUS_PANEL, THEME["bg_dark"], det_ov_b, True, False, self.canvas
            )

        self._photos = {"cut": self._perm_cut, "cut_det_ov": self._perm_cut_det_ov}
        if not self._right_only:
            self._backdrop_photos.clear()
        self._crop_pils.clear()
        self._crop_sigs.clear()
        self._dyn_btn_photos.clear()
        self._spark_cache.clear()
        self._bg_caps.clear()

        im_win = None if skip_win_capture else (pre_im_win if pre_im_win is not None else _capture_root_client_pil(app.root))

        def _is_btn_glow(wgt: Optional[tk.Widget]) -> bool:
            if wgt is None:
                return False
            return bool(
                getattr(wgt, "_glow_alpha", 0.0) > 0.05
                or getattr(wgt, "is_focused", False)
                or getattr(wgt, "_hovered", False)
            )

        rgb_on_dark = bool(skip_win_capture and self._skip_canvas_resize)
        fb_cache = getattr(self, "_fallback_pil_cache", None)
        if rgb_on_dark:
            from PIL import Image
            _bg_hx = THEME["bg_dark"].lstrip("#")
            _bg_rgb = (int(_bg_hx[0:2], 16), int(_bg_hx[2:4], 16), int(_bg_hx[4:6], 16))
        else:
            _bg_rgb = (10, 13, 20)

        btn_specs_all = [
            ("add", add_btn, RADIUS_BTN, "primary", self._snap["add_txt"], "add", "normal", add_w, add_h),
            ("opts", opts_btn, RADIUS_BTN, "toolbar", "", "settings", "normal", opts_w, opts_h),
            ("p", p_btn, RADIUS_BTN, "toolbar", self._snap["pause_txt"], self._snap["pause_icon"], self._snap["pause_state"], p_w, p_h),
            ("d", d_btn, RADIUS_BTN, "danger", self._snap["del_txt"], "delete", self._snap["del_state"], d_w, d_h),
            ("c", c_btn, RADIUS_BTN, "toolbar", self._snap["clean_txt"], "clear", self._snap["clean_state"], c_w, c_h),
            ("sa", sa_btn, RADIUS_BTN, "toolbar", self._snap["sa_cur_txt"], "resume", self._snap["sa_state"], sa_w, sa_h),
        ]
        if not self._right_only:
            btn_specs_all.extend([
                ("open", open_btn, RADIUS_BTN, "secondary_card", self._snap["open_folder_txt"], "folder", "normal", open_w, open_h),
                ("cfolder", cfolder_btn, 9, "secondary_card", "", "folder", "normal", cf_w, cf_h),
            ])
        for bk, bwgt, br, bkind, btxt, bicon, bstate, fw, fh in btn_specs_all:
            inset_val = 0 if _is_btn_glow(bwgt) else 1
            pil_b, cw, ch = self._crop_widget_rgba(im_win, bwgt, br, inset=inset_val)
            if pil_b is None:
                fb_k = ("btn", fw, fh, br, bkind, btxt, bicon, bstate, self._dpi, op_mode, rgb_on_dark, THEME["bg_dark"])
                pil_b = fb_cache.get(fb_k) if fb_cache is not None else None
                if pil_b is None:
                    pil_b = _render_button_rgba_fallback(fw, fh, br, bkind, btxt, bicon, state=bstate, dpi=self._dpi)
                    mask_b = _get_rounded_alpha_mask(fw, fh, br, inset=1)
                    if rgb_on_dark:
                        base_b = Image.new("RGB", (fw, fh), _bg_rgb)
                        base_b.paste(pil_b, (0, 0), mask_b)
                        pil_b = base_b
                    else:
                        pil_b.putalpha(mask_b)
                    if fb_cache is not None:
                        if len(fb_cache) >= 64:
                            fb_cache.clear()
                        fb_cache[fb_k] = pil_b
                cw, ch = fw, fh
            self._crop_pils[bk] = pil_b
            self._photo_from_pil(f"btn_{bk}", pil_b)
            self._crop_sigs[bk] = (cw, ch, bkind, btxt, bicon, bstate)

        # Hamburger GlassButtonCanvas (radius=6)
        if not self._right_only:
            pil_ham, hw_c, hh_c = self._crop_widget_rgba(im_win, ham_btn, 6, inset=1)
            if pil_ham is not None:
                self._crop_pils["ham"] = pil_ham
                self._photo_from_pil("btn_ham", pil_ham)
                self._snap["ham_w"] = hw_c
                self._snap["ham_h"] = hh_c
            else:
                pil_ham = _render_button_rgba_fallback(ham_w, ham_h, 6, "secondary_card", "☰", None, state="normal", dpi=self._dpi)
                pil_ham.putalpha(_get_rounded_alpha_mask(ham_w, ham_h, 6, inset=1))
                self._crop_pils["ham"] = pil_ham
                self._photo_from_pil("btn_ham", pil_ham)

        # 3-slice RGBA Search capsule (left icon cap + 1px interior stretch + right rounded cap)
        pil_s, sw_c, sh_c = self._crop_widget_rgba(im_win, getattr(app, "search_entry_capsule", None), RADIUS_BTN, inset=1)
        if pil_s is not None and sw_c >= 44:
            left_w = min(30, sw_c - 12)
            right_w = 11
            left_cap = pil_s.crop((0, 0, left_w, sh_c))
            # [26..30) is strictly between icon (10..24) and entry (32..) and mod-4 aligned with x=30
            mid_col = pil_s.crop((26, 0, 30, sh_c)) if sw_c >= 42 else pil_s.crop((29, 0, 30, sh_c))
            right_cap = pil_s.crop((sw_c - right_w, 0, sw_c, sh_c))
            self._crop_pils["search_left"] = left_cap
            self._crop_pils["search_mid"] = mid_col
            self._crop_pils["search_right"] = right_cap
            self._photo_from_pil("search_left", left_cap)
            self._photo_from_pil("search_right", right_cap)
            self._snap["search_lw"] = left_w
            self._snap["search_rw"] = right_w
            self._snap["search_h"] = sh_c
        else:
            from PIL import Image, ImageDraw

            sh_f = max(28, search_cap_h)
            tw_f = max(80, search_cap_w)
            s_fb_k = ("search", tw_f, sh_f, search_focused, self._dpi, op_mode, rgb_on_dark, THEME["bg_dark"])
            caps_s = fb_cache.get(s_fb_k) if fb_cache is not None else None
            if caps_s is None:
                im_sf = Image.new("RGBA", (tw_f, sh_f), (0, 0, 0, 0))
                d_sf = ImageDraw.Draw(im_sf)
                bd_hex = THEME["focus_ring"] if search_focused else THEME["glass_border"]
                bg_hx = THEME["input_bg"].lstrip("#")
                bd_hx = bd_hex.lstrip("#")
                bg_rgba = (int(bg_hx[0:2], 16), int(bg_hx[2:4], 16), int(bg_hx[4:6], 16), 255)
                bd_rgba = (int(bd_hx[0:2], 16), int(bd_hx[2:4], 16), int(bd_hx[4:6], 16), 255)
                d_sf.rounded_rectangle([1, 1, tw_f - 2, sh_f - 2], radius=RADIUS_BTN, fill=bg_rgba, outline=bd_rgba, width=1)
                ic_s = get_hd_icon_image("search", size=14)
                if ic_s is not None:
                    im_sf.alpha_composite(ic_s, (10, (sh_f - 14) // 2))
                mask_s = _get_rounded_alpha_mask(tw_f, sh_f, RADIUS_BTN, inset=1)
                if rgb_on_dark:
                    base_s = Image.new("RGB", (tw_f, sh_f), _bg_rgb)
                    base_s.paste(im_sf, (0, 0), mask_s)
                    im_sf = base_s
                else:
                    im_sf.putalpha(mask_s)
                caps_s = (
                    im_sf.crop((0, 0, 30, sh_f)),
                    im_sf.crop((29, 0, 30, sh_f)),
                    im_sf.crop((tw_f - 11, 0, tw_f, sh_f)),
                )
                if fb_cache is not None:
                    if len(fb_cache) >= 64:
                        fb_cache.clear()
                    fb_cache[s_fb_k] = caps_s
            left_cap, mid_col, right_cap = caps_s
            self._crop_pils["search_left"] = left_cap
            self._crop_pils["search_mid"] = mid_col
            self._crop_pils["search_right"] = right_cap
            self._photo_from_pil("search_left", left_cap)
            self._photo_from_pil("search_right", right_cap)
            self._snap["search_lw"] = 30
            self._snap["search_rw"] = 11
            self._snap["search_h"] = sh_f

        self._ensure_backdrops(win_w, win_h)

    def _get_backdrop_photo(self, kind: str, w_q: int, h_q: int, rx: int, ry: int, tint_rgba: tuple[int, int, int, int]) -> Any:
        opaque = is_opaque_mode()
        qrx = (max(0, int(rx)) // 16) * 16
        qry = (max(0, int(ry)) // 16) * 16
        bkey = (kind, w_q, h_q, qrx, qry, opaque, tint_rgba)
        ph = self._backdrop_photos.get(bkey)
        if ph is not None:
            # Refresh LRU order so active panel backdrops are never evicted
            self._backdrop_photos[bkey] = self._backdrop_photos.pop(bkey)
            return ph
        eng = AmbientMeshEngine.get_shared()
        ph = eng.create_glass_backdrop(w_q, h_q, qrx, qry, tint_rgba, master=self.canvas)
        if len(self._backdrop_photos) >= 256:
            self._backdrop_photos.pop(next(iter(self._backdrop_photos)))
        self._backdrop_photos[bkey] = ph
        return ph

    def _ensure_backdrops(self, win_w: int, win_h: int):
        snap = self._snap
        sb_vis = snap["sb_vis"]
        sb_w = snap["sb_w"]
        body_top = 16
        body_bot = max(body_top + 120, win_h - 29 - 12)
        body_h = body_bot - body_top
        det_w_req = snap["det_w"] if snap.get("det_open") else 0
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(120, win_w - 32),
            ch=body_h,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_w_req,
        )
        rx = dm["rx"]
        rw = dm["center_w"]
        vlay = compute_right_vertical_layout(win_h)
        strip_y = vlay["strip_y"]
        strip_h = vlay["strip_h"]
        tc_y = vlay["tc_y"]
        tbl_h = max(40, body_bot - tc_y)

        eng = AmbientMeshEngine.get_shared()
        mw, mh = eng.width, eng.height
        opaque = is_opaque_mode()
        active_drag = bool(self._items)

        def _update_panel_bg(panel_k: str, item_k: str, actual_w: int, actual_h: int, px: int, py: int, tint: Any):
            qrx = (max(0, int(px)) // 16) * 16
            qry = (max(0, int(py)) // 16) * 16
            req_w = max(48, ((actual_w + 15) // 16) * 16)
            req_h = max(48, ((actual_h + 15) // 16) * 16)
            cur_cx1 = max(0, min(mw - min(req_w, mw), qrx))
            cur_cy1 = max(0, min(mh - min(req_h, mh), qry))

            prev = self._bg_caps.get(panel_k)
            if prev is not None and prev[5] == opaque and prev[6] == tint:
                pbw, pbh, pcx1, pcy1, _, _, _ = prev
                if pbw >= actual_w and pbh >= actual_h:
                    if not active_drag:
                        if pcx1 == cur_cx1 and pcy1 == cur_cy1:
                            return
                    else:
                        if abs(pcx1 - cur_cx1) < 64 and abs(pcy1 - cur_cy1) < 64:
                            return

            # Grow inside non-clamped mesh region [mw-qrx, mh-qry] without shifting (cx1, cy1)
            safe_w = max(req_w, min(mw - qrx, 1024)) if qrx + req_w <= mw else max(req_w, ((actual_w + 127) // 128) * 128)
            safe_h = max(req_h, min(mh - qry, 784)) if qry + req_h <= mh else max(req_h, ((actual_h + 127) // 128) * 128)
            if not active_drag:
                alloc_w, alloc_h = req_w, req_h
            else:
                alloc_w, alloc_h = safe_w, safe_h
            ph = self._get_backdrop_photo(panel_k, alloc_w, alloc_h, px, py, tint)
            self._photos[item_k] = ph
            act_cx1 = max(0, min(mw - min(alloc_w, mw), qrx))
            act_cy1 = max(0, min(mh - min(alloc_h, mh), qry))
            self._bg_caps[panel_k] = (alloc_w, alloc_h, act_cx1, act_cy1, qrx, opaque, tint)
            if item_k in self._items:
                self.canvas.itemconfigure(self._items[item_k], image=ph)

        if sb_vis and not self._right_only:
            _update_panel_bg("sb", "sb_bg", sb_w, body_h, 16, body_top, GLASS_FILL_RGBA)
        _update_panel_bg("strip", "strip_bg", rw, strip_h, rx, strip_y, GLASS_FILL_RGBA)
        _update_panel_bg("tbl", "tbl_bg", rw, tbl_h, rx, tc_y, TABLE_SURFACE_RGBA)
        if dm["open"]:
            if self._pre_det_photo is not None:
                self._photos["det_bg"] = self._pre_det_photo
            elif self._pre_det_pil is not None:
                from PIL import ImageTk

                self._photos["det_bg"] = ImageTk.PhotoImage(self._pre_det_pil, master=self.canvas)
            else:
                det_tint = (12, 16, 25, 228) if dm["overlay"] else GLASS_FILL_RGBA
                _update_panel_bg("det", "det_bg", dm["det_w"], dm["det_h"], dm["det_x"], dm["det_y"], det_tint)

        # Bottom table padding rim (tpad high strip matching exact tbl_bg gradient at body_bot - tpad)
        tpad = int(snap.get("tpad", 10))
        rim_w_req = max(16, rw - 2 * tpad)
        rim_qrx = (max(0, int(rx)) // 16) * 16
        rim_qry = (max(0, int(tc_y)) // 16) * 16
        rim_cx1 = max(0, min(mw - min(rim_w_req, mw), rim_qrx))
        rim_cy1 = max(0, min(mh - min(tbl_h, mh), rim_qry))
        rim_y_src = min(mh - tpad, rim_cy1 + max(0, (body_bot - tpad) - tc_y))
        rim_x_src = min(mw - 16, rim_cx1 + tpad)
        rim_alloc_w = (
            max(rim_w_req, min(mw - rim_x_src, 1024))
            if (active_drag and rim_x_src + rim_w_req <= mw)
            else rim_w_req
        )
        prev_rim = self._bg_caps.get("tbl_rim")
        reuse_rim = (
            prev_rim is not None
            and prev_rim[5] == opaque
            and prev_rim[0] >= rim_w_req
            and prev_rim[3] == rim_y_src
            and (prev_rim[2] == rim_x_src if not active_drag else abs(prev_rim[2] - rim_x_src) < 64)
        )
        if not reuse_rim:
            from PIL import ImageTk

            tinted_tbl = eng._get_tinted_mesh(TABLE_SURFACE_RGBA)
            cx2 = min(mw, rim_x_src + rim_alloc_w)
            crop = tinted_tbl.crop((rim_x_src, rim_y_src, cx2, min(mh, rim_y_src + tpad)))
            if crop.size != (rim_alloc_w, tpad):
                crop = crop.resize((rim_alloc_w, tpad))
            rim_ph = ImageTk.PhotoImage(crop, master=self.canvas)
            self._photos["m_tbl_rim"] = rim_ph
            self._bg_caps["tbl_rim"] = (rim_alloc_w, tpad, rim_x_src, rim_y_src, rim_qrx, opaque, TABLE_SURFACE_RGBA)
            if "m_tbl_rim" in self._items:
                self.canvas.itemconfigure(self._items["m_tbl_rim"], image=rim_ph)

    def _ensure_rim_masters(self):
        if self._rim_masters:
            return
        from PIL import Image

        eng = AmbientMeshEngine.get_shared()
        tmpl = eng._get_ssaa_panel_template(RADIUS_PANEL, GLASS_BORDER_RGBA, True, False)
        det_ov_b = (GLASS_BORDER_RGBA[0], GLASS_BORDER_RGBA[1], GLASS_BORDER_RGBA[2], 34)
        tmpl_ov = eng._get_ssaa_panel_template(RADIUS_PANEL, det_ov_b, True, False)
        self._rim_masters = {
            "top": Image.new("RGBA", (2200, 1), tmpl[8]),
            "bot": Image.new("RGBA", (2200, 1), tmpl[9]),
            "vert": Image.new("RGBA", (1, 1400), GLASS_BORDER_RGBA),
            "det_ov_top": Image.new("RGBA", (2200, 1), tmpl_ov[8]),
            "det_ov_bot": Image.new("RGBA", (2200, 1), tmpl_ov[9]),
            "det_ov_vert": Image.new("RGBA", (1, 1400), det_ov_b),
        }

    def _get_rim_photo(self, kind: str, length: int) -> Any:
        from PIL import ImageTk

        is_vert = kind.endswith("vert")
        length = max(1, min(length, 1400 if is_vert else 2200))
        ck = (kind, length)
        ph = self._rim_cache.get(ck)
        if ph is not None:
            # Refresh LRU order so fixed-size panels (sidebar/details) are never evicted by resizing panels
            self._rim_cache[ck] = self._rim_cache.pop(ck)
            return ph
        self._ensure_rim_masters()
        master = self._rim_masters[kind]
        crop = master.crop((0, 0, 1, length)) if is_vert else master.crop((0, 0, length, 1))
        ph = ImageTk.PhotoImage(crop, master=self.canvas)
        if len(self._rim_cache) > 2048:
            self._rim_cache.pop(next(iter(self._rim_cache)))
        self._rim_cache[ck] = ph
        return ph

    def _make_cutout_panel(self, key: str, x1: int, y1: int, x2: int, y2: int):
        p_tl, p_tr, p_bl, p_br, _top_h, _bot_h, _bdr_h, pad = self._photos["cut"]
        c = self.canvas
        sw = max(1, (x2 - x1) - 2 * pad)
        sh = max(1, (y2 - y1) - 2 * pad)
        it = {
            "tl": c.create_image(x1, y1, image=p_tl, anchor=tk.NW, tags="ov_border"),
            "tr": c.create_image(x2 - pad, y1, image=p_tr, anchor=tk.NW, tags="ov_border"),
            "bl": c.create_image(x1, y2 - pad, image=p_bl, anchor=tk.NW, tags="ov_border"),
            "br": c.create_image(x2 - pad, y2 - pad, image=p_br, anchor=tk.NW, tags="ov_border"),
            "top": c.create_image(x1 + pad, y1, image=self._get_rim_photo("top", sw), anchor=tk.NW, tags="ov_border"),
            "bot": c.create_image(x1 + pad, y2 - 1, image=self._get_rim_photo("bot", sw), anchor=tk.NW, tags="ov_border"),
            "left": c.create_image(x1, y1 + pad, image=self._get_rim_photo("vert", sh), anchor=tk.NW, tags="ov_border"),
            "right": c.create_image(x2 - 1, y1 + pad, image=self._get_rim_photo("vert", sh), anchor=tk.NW, tags="ov_border"),
            "pad": pad,
            "variant": "cut",
        }
        self._items[key] = it

    def _move_cutout_panel(self, key: str, x1: int, y1: int, x2: int, y2: int, variant: str = "cut"):
        c = self.canvas
        it = self._items[key]
        pad = it["pad"]
        sw = max(1, (x2 - x1) - 2 * pad)
        sh = max(1, (y2 - y1) - 2 * pad)
        variant_changed = it.get("variant") != variant
        if variant_changed:
            it["variant"] = variant
            p_tl, p_tr, p_bl, p_br, _th, _bh, _dh, pad = self._photos[variant]
            it["pad"] = pad
            c.itemconfigure(it["tl"], image=p_tl)
            c.itemconfigure(it["tr"], image=p_tr)
            c.itemconfigure(it["bl"], image=p_bl)
            c.itemconfigure(it["br"], image=p_br)
        pref = "det_ov_" if variant == "cut_det_ov" else ""
        c.coords(it["tl"], x1, y1)
        c.coords(it["tr"], max(x1, x2 - pad), y1)
        c.coords(it["bl"], x1, max(y1, y2 - pad))
        c.coords(it["br"], max(x1, x2 - pad), max(y1, y2 - pad))
        c.coords(it["top"], x1 + pad, y1)
        c.coords(it["bot"], x1 + pad, y2 - 1)
        c.coords(it["left"], x1, y1 + pad)
        c.coords(it["right"], x2 - 1, y1 + pad)
        if variant_changed or it.get("last_sw") != sw:
            it["last_sw"] = sw
            c.itemconfigure(it["top"], image=self._get_rim_photo(f"{pref}top", sw))
            c.itemconfigure(it["bot"], image=self._get_rim_photo(f"{pref}bot", sw))
        if variant_changed or it.get("last_sh") != sh:
            it["last_sh"] = sh
            c.itemconfigure(it["left"], image=self._get_rim_photo(f"{pref}vert", sh))
            c.itemconfigure(it["right"], image=self._get_rim_photo(f"{pref}vert", sh))

    def _build_items(self):
        c = self.canvas
        snap = self._snap
        c.delete("all")
        self._items.clear()
        self._tbl_ov_state = {}
        self._det_ov_state = {}
        self._nav_pool.clear()
        bg = THEME["bg_dark"]

        # Layer 1: Panel glass backdrops sized to actual panels
        if snap["sb_vis"] and not self._right_only:
            self._items["sb_bg"] = c.create_image(16, 16, image=self._photos["sb_bg"], anchor=tk.NW, tags="ov_bg")
        self._items["strip_bg"] = c.create_image(264, 70, image=self._photos["strip_bg"], anchor=tk.NW, tags="ov_bg")
        self._items["tbl_bg"] = c.create_image(264, 220, image=self._photos["tbl_bg"], anchor=tk.NW, tags="ov_bg")
        self._items["det_bg"] = c.create_image(0, 16, anchor=tk.NW, state="hidden", tags="ov_det_bg")

        # Layer 2: Bottom table rim clip + Opaque inner panel-gap masks + outer window margin masks
        self._items["m_tbl_rim"] = c.create_image(0, 0, anchor=tk.NW, state="hidden", tags="ov_tbl_clip")
        inner_masks = ("m_hdr", "m_ctx", "m_det_gutter") if self._right_only else ("m_gutter", "m_hdr", "m_ctx", "m_det_gutter")
        for mk in inner_masks:
            self._items[mk] = c.create_rectangle(0, 0, 1, 1, fill=bg, outline="", tags="ov_mask")
        if not self._right_only:
            for mk in ("m_top", "m_left", "m_right", "m_bot"):
                self._items[mk] = c.create_rectangle(0, 0, 1, 1, fill=bg, outline="", tags="ov_outer_mask")

        # Layer 3: SSAA corner cutouts + 1px borders
        if snap["sb_vis"] and not self._right_only:
            self._make_cutout_panel("sb_frame", 16, 16, 248, 700)
        self._make_cutout_panel("strip_frame", 264, 70, 1264, 162)
        self._make_cutout_panel("tbl_frame", 264, 220, 1264, 750)
        self._make_cutout_panel("det_frame", 0, 16, 296, 750)
        for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
            c.itemconfigure(self._items["det_frame"][fk], state="hidden", tags="ov_det_border")

        # Layer 4a: Sidebar foreground items
        if snap["sb_vis"] and not self._right_only:
            self._items["sb_lib_lbl"] = c.create_text(
                36, 39, text=tr("sec_library"), fill=THEME["text_tertiary"],
                font=(FONT_DISPLAY, 7, "bold"), anchor=tk.W, tags="ov_fg",
            )
            self._items["sb_ham_img"] = c.create_image(
                224, 28, image=self._photos["btn_ham"], anchor=tk.NW, tags="ov_fg"
            )
            for ent in snap["nav_entries"]:
                if ent["kind"] == "sec":
                    it = {
                        "kind": "sec",
                        "div": c.create_line(34, 0, 230, 0, fill=THEME["glass_border"], width=1, tags="ov_fg"),
                        "lbl": c.create_text(34, 0, text=ent["text"], fill=THEME["text_tertiary"], font=(FONT_DISPLAY, 7, "bold"), anchor=tk.NW, tags="ov_fg"),
                    }
                else:
                    act = ent["is_active"]
                    hov = ent.get("is_hovered", False)
                    pill_fill = THEME["nav_active_fill"] if act else ("#171e2b" if hov else THEME["nav_active_fill"])
                    pill_bd = THEME["nav_active_border"] if act else (THEME["border"] if hov else THEME["nav_active_border"])
                    pill = draw_round_rectangle(
                        c, 28, 0, 236, 30, r=RADIUS_BTN,
                        fill=pill_fill, outline=pill_bd, width=1,
                        tags="ov_fg",
                    )
                    if not (act or hov):
                        c.itemconfigure(pill, state="hidden")
                    it = {
                        "kind": "item",
                        "key": ent["key"],
                        "is_active": act,
                        "is_hovered": hov,
                        "count_num": int(ent.get("count_num", 0)),
                        "pill": pill,
                        "icon": c.create_text(0, 0, text=ent["icon"], fill=THEME["accent_glow"] if act else THEME["text_secondary"], font=(FONT_DISPLAY, 10), anchor=tk.CENTER, tags="ov_fg"),
                        "pip": c.create_oval(0, 0, 7, 7, fill=THEME["danger"], outline=THEME["tree_bg"], width=1, state="hidden", tags="ov_fg"),
                        "lbl": c.create_text(38, 0, text=ent["text"], fill=THEME["text_primary"] if act else THEME["text_secondary"], font=(FONT_DISPLAY if act else FONT_FAMILY, 9, "bold" if act else "normal"), anchor=tk.W, tags="ov_fg"),
                        "cnt": c.create_text(226, 0, text=ent["count"], fill=THEME["accent_glow"] if act else THEME["text_muted"], font=(FONT_DISPLAY, 9, "bold" if act else "normal"), anchor=tk.E, tags="ov_fg"),
                    }
                self._nav_pool.append(it)
            self._items["st_div"] = c.create_line(34, 0, 230, 0, fill=THEME["glass_border"], width=1, tags="ov_fg")
            self._items["st_title"] = c.create_text(34, 0, text=snap["storage_title"], fill=THEME["text_muted"], font=(FONT_FAMILY, 8), anchor=tk.W, tags="ov_fg")
            self._items["st_path"] = c.create_text(34, 0, text=snap["storage_path"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 9, "bold"), anchor=tk.W, tags="ov_fg")
            self._items["st_btn_img"] = c.create_image(34, 0, image=self._photos["btn_open"], anchor=tk.NW, tags="ov_fg")
            self._items["sb_cfolder_img"] = c.create_image(30, 0, image=self._photos["btn_cfolder"], anchor=tk.NW, state="hidden", tags="ov_fg")

        # Layer 4b: Header (captured alpha-masked buttons + 3-slice Search) & Contextual Toolbar
        self._items["hdr_title"] = c.create_text(264, 36, text=snap["page_title"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 16, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["search_left_img"] = c.create_image(0, 17, image=self._photos["search_left"], anchor=tk.NW, tags="ov_fg")
        mid_init = self._get_search_mid_photo(180)
        self._items["search_mid_img"] = c.create_image(0, 17, image=mid_init, anchor=tk.NW, tags="ov_fg")
        self._items["search_right_img"] = c.create_image(0, 17, image=self._photos["search_right"], anchor=tk.NW, tags="ov_fg")
        self._items["search_txt"] = c.create_text(0, 36, text="", fill=THEME["text_primary"] if snap["has_query"] else THEME["text_secondary"], font=FONT_BODY, anchor=tk.W, tags="ov_fg")
        self._items["search_clear"] = c.create_text(0, 36, text="✕", fill=THEME["text_tertiary"], font=(FONT_DISPLAY, 8), anchor=tk.CENTER, state="normal" if snap["has_query"] else "hidden", tags="ov_fg")
        self._items["opts_img"] = c.create_image(0, 17, image=self._photos["btn_opts"], anchor=tk.NW, tags="ov_fg")
        self._items["add_img"] = c.create_image(0, 17, image=self._photos["btn_add"], anchor=tk.NW, tags="ov_fg")

        self._items["ctx_sel"] = c.create_text(264, 192, text=snap["sel_txt"], fill=snap["sel_fg"], font=(FONT_FAMILY, 9), anchor=tk.W, tags="ov_fg")
        self._items["ctx_p_img"] = c.create_image(0, 177, image=self._photos["btn_p"], anchor=tk.NW, tags="ov_fg")
        self._items["ctx_d_img"] = c.create_image(0, 177, image=self._photos["btn_d"], anchor=tk.NW, tags="ov_fg")
        self._items["ctx_sep"] = c.create_line(0, 183, 0, 201, fill=THEME["glass_border"], width=1, tags="ov_fg")
        self._items["ctx_c_img"] = c.create_image(0, 177, image=self._photos["btn_c"], anchor=tk.NW, tags="ov_fg")
        self._items["ctx_sa_img"] = c.create_image(0, 177, image=self._photos["btn_sa"], anchor=tk.NW, tags="ov_fg")

        # Layer 4c: Transfer Strip foreground metrics & shared gradient sparkline
        self._items["sp_t"] = c.create_text(0, 0, text=snap["speed_title"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["sp_n"] = c.create_text(0, 0, text=snap["speed_num"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 20, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["sp_u"] = c.create_text(0, 0, text=snap["speed_unit"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 10, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["sp_img"] = c.create_image(0, 0, anchor=tk.NW, state="hidden", tags="ov_fg")
        for idx, (ct_k, cv_k) in enumerate((("run_title", "run_val"), ("q_title", "q_val"), ("files_title", "files_val"))):
            self._items[f"st_c{idx}_t"] = c.create_text(0, 0, text=snap[ct_k], fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.W, tags="ov_fg")
            self._items[f"st_c{idx}_v"] = c.create_text(0, 0, text=snap[cv_k], fill=THEME["text_primary"], font=(FONT_DISPLAY, 13, "bold"), anchor=tk.W, tags="ov_fg")

        # Layer 4d: Single-source Table items will be populated in render() via GlassTableView.paint_overlay_table

        # Layer 4e: Status bar
        if not self._right_only:
            self._items["sb_div"] = c.create_line(0, 0, 1, 0, fill=THEME["glass_border"], width=1, tags="ov_sb_fg")
            self._items["sb_l"] = c.create_text(16, 0, text=snap["status_left"], fill=THEME["text_muted"], font=FONT_SMALL, anchor=tk.W, tags="ov_sb_fg")
            self._items["sb_r"] = c.create_text(
                0,
                0,
                text=snap["status_right"],
                fill=snap.get("status_right_fg", THEME["accent_glow"]),
                font=FONT_SMALL,
                anchor=tk.E,
                tags="ov_sb_fg",
            )

        self._enforce_layer_order()

    def _enforce_layer_order(self):
        c = self.canvas
        c.tag_lower("ov_bg")
        if self._det_cur_overlay:
            c.tag_raise("ov_tbl_fg", "ov_bg")
            c.tag_raise("ov_tbl_clip", "ov_tbl_fg")
            c.tag_raise("ov_mask", "ov_tbl_clip")
            c.tag_raise("ov_border", "ov_mask")
            c.tag_raise("ov_fg", "ov_border")
            c.tag_raise("ov_det_bg", "ov_fg")
            c.tag_raise("ov_det_border", "ov_det_bg")
            c.tag_raise("ov_det_fg", "ov_det_border")
            if not self._right_only:
                c.tag_raise("ov_outer_mask", "ov_det_fg")
        else:
            c.tag_raise("ov_tbl_fg", "ov_bg")
            c.tag_raise("ov_tbl_clip", "ov_tbl_fg")
            c.tag_raise("ov_det_bg", "ov_tbl_clip")
            c.tag_raise("ov_mask", "ov_det_bg")
            c.tag_raise("ov_border", "ov_mask")
            c.tag_raise("ov_det_border", "ov_border")
            c.tag_raise("ov_fg", "ov_det_border")
            c.tag_raise("ov_det_fg", "ov_fg")
            if not self._right_only:
                c.tag_raise("ov_outer_mask", "ov_det_fg")
        if not self._right_only:
            c.tag_raise("ov_sb_fg", "ov_outer_mask")

    def _paint_table(self, win_w: int, win_h: int):
        app = self.app
        snap = self._snap
        sb_vis = snap["sb_vis"]
        sb_w = snap["sb_w"]
        body_bot = max(136, win_h - 29 - 12)
        det_w_req = snap["det_w"] if snap.get("det_open") else 0
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(120, win_w - 32),
            ch=body_bot - 16,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_w_req,
        )
        rx = dm["rx"]
        rw = dm["center_w"]
        vlay = compute_right_vertical_layout(win_h)
        tc_y = vlay["tc_y"]
        tpad = snap["tpad"]
        ix = rx + tpad
        iy = tc_y + tpad
        iw = max(40, rw - 2 * tpad)
        ih = max(40, (body_bot - tc_y) - 2 * tpad)
        app.tree.paint_overlay_table(
            self.canvas,
            self._tbl_ov_state,
            ox=ix,
            oy=iy,
            iw=iw,
            ih=ih,
            tags="ov_tbl_fg",
        )
        self._enforce_layer_order()

    def sync_live(self):
        """Synchronize dynamic elements from app widgets during an active drag so snapshots never go stale."""
        if not self.active or getattr(self, "_finishing", False) or not self._items:
            return
        app = self.app
        snap = self._snap
        c = self.canvas
        it = self._items

        # 1. Transfer Strip telemetry + sparkline
        sb = app.stat_bar
        snap["speed_title"] = sb._speed_title
        snap["speed_num"] = sb._speed_num
        snap["speed_unit"] = sb._speed_unit
        snap["run_title"] = sb._lbl_run_title
        snap["q_title"] = sb._lbl_q_title
        snap["files_title"] = sb._lbl_files_title
        snap["run_val"] = str(sb._running_count)
        snap["q_val"] = str(sb._queued_count)
        snap["files_val"] = str(sb._files_count)
        snap["history"] = list(sb._history[-60:])

        # 2. Contextual bar (selection label & button text/state)
        p_btn = app.btn_toggle_pause_resume
        d_btn = app.btn_delete
        c_btn = app.btn_clean
        if p_btn:
            snap["ctx_padx"] = int(getattr(p_btn, "padx", 11))
        if app.lbl_selection_count:
            new_sel = app.lbl_selection_count.cget("text")
            snap["sel_txt"] = new_sel
            snap["sel_fg"] = app.lbl_selection_count.cget("fg")
            snap["sel_w"] = self._measure_raw(new_sel, (FONT_FAMILY, 9)) + snap.get("sel_pad_delta", 0)
            c.itemconfigure(it["ctx_sel"], text=new_sel, fill=snap["sel_fg"])
        if p_btn:
            snap["pause_txt"] = p_btn.cget("text")
            snap["pause_icon"] = p_btn.cget("icon")
            snap["pause_state"] = p_btn.cget("state")
            snap["p_w"] = max(16, int(p_btn.winfo_reqwidth() or snap["p_w"]))
        if d_btn:
            snap["del_txt"] = d_btn.cget("text")
            snap["del_state"] = d_btn.cget("state")
            snap["d_w"] = max(16, int(d_btn.winfo_reqwidth() or snap["d_w"]))
        if c_btn:
            snap["clean_txt"] = c_btn.cget("text")
            snap["clean_state"] = c_btn.cget("state")
            snap["c_w"] = max(16, int(c_btn.winfo_reqwidth() or snap["c_w"]))
        sa_btn = getattr(app, "btn_start_all_queued", None)
        if sa_btn:
            sa_cur = sa_btn.cget("text")
            sa_full = getattr(app, "_start_all_full_label", None) or sa_cur or tr("tb_start_all_count", count=0)
            snap["sa_cur_txt"] = sa_cur
            snap["sa_full_txt"] = sa_full
            snap["sa_full_tw"] = self._measure_raw(sa_full, FONT_BODY)
            snap["sa_state"] = sa_btn.cget("state")
            snap["sa_w"] = max(16, int(sa_btn.winfo_reqwidth() or snap["sa_w"]))

        # 3. Header title, Search, + Add URL
        if app.lbl_page_title:
            snap["page_title"] = app.lbl_page_title.cget("text")
            c.itemconfigure(it["hdr_title"], text=snap["page_title"])
        if app.btn_add:
            snap["add_txt"] = app.btn_add.cget("text")
            snap["add_w"] = max(16, int(app.btn_add.winfo_reqwidth() or snap["add_w"]))
        if hasattr(app, "search_entry_capsule"):
            cap = app.search_entry_capsule
            snap["search_query"] = cap.get().strip()
            snap["search_ph"] = getattr(cap, "_full_placeholder", snap["search_ph"])
            snap["search_focused"] = bool(getattr(cap, "is_focused", False))
            snap["has_query"] = bool(snap["search_query"])

        # 4. Sidebar counts, active item, storage card
        if snap["sb_vis"]:
            snap["sb_cmp"] = bool(getattr(app, "sidebar_compact", False))
            snap["sb_w"] = SIDEBAR_WIDTH_COMPACT if snap["sb_cmp"] else SIDEBAR_WIDTH_EXPANDED
            if "sb_lib_lbl" in it:
                c.itemconfigure(it["sb_lib_lbl"], text=tr("sec_library"))
            fresh_entries = self._collect_nav_entries()
            snap["nav_entries"] = fresh_entries
            for nav, ent in zip(self._nav_pool, fresh_entries):
                if ent["kind"] == "sec":
                    c.itemconfigure(nav["lbl"], text=ent["text"])
                else:
                    act = ent["is_active"]
                    c.itemconfigure(nav["lbl"], text=ent["text"], fill=THEME["text_primary"] if act else THEME["text_secondary"], font=(FONT_DISPLAY if act else FONT_FAMILY, 9, "bold" if act else "normal"))
                    c.itemconfigure(nav["cnt"], text=ent["count"], fill=THEME["accent_glow"] if act else THEME["text_muted"], font=(FONT_DISPLAY, 9, "bold" if act else "normal"))
                    c.itemconfigure(nav["icon"], fill=THEME["accent_glow"] if act else THEME["text_secondary"])
                    nav["is_active"] = act
                    nav["is_hovered"] = ent.get("is_hovered", False)
                    nav["count_num"] = ent["count_num"]
            if hasattr(app, "storage_card"):
                snap["storage_title"] = app.storage_card.lbl_title.cget("text")
                snap["storage_path"] = getattr(app.storage_card, "_display_path", "")
                if hasattr(app.storage_card, "btn_open"):
                    snap["open_folder_txt"] = app.storage_card.btn_open.cget("text")

        # 5. Details Panel snapshot
        det_panel = getattr(app, "details_panel", None)
        if det_panel is not None:
            det_w = int(det_panel.target_width)
            det_snap = det_panel.get_snapshot()
            snap["det_snap"] = det_snap
            snap["det_copied"] = bool(det_panel.copied_feedback_active)
            snap["det_open"] = det_w > 0 and det_snap.get("mode", "hidden") != "hidden"
            snap["det_w"] = det_w if snap["det_open"] else 0

        # 6. Status bar
        if hasattr(app, "statusbar"):
            snap["status_left"] = app.statusbar.cget("text")
            c.itemconfigure(it["sb_l"], text=snap["status_left"])
        if hasattr(app, "lbl_status_ipc"):
            snap["status_right"] = app.lbl_status_ipc.cget("text")
            snap["status_right_fg"] = app.lbl_status_ipc.cget("fg")
            c.itemconfigure(it["sb_r"], text=snap["status_right"], fill=snap["status_right_fg"])

        win_w, win_h = self._last_dims
        if win_w >= 100 and win_h >= 100:
            self.render(win_w, win_h)

    def invalidate_text_caches(self):
        """Drops cached text/button bitmaps & table/details state after language change."""
        fb = getattr(self, "_fallback_pil_cache", None)
        if isinstance(fb, dict):
            fb.clear()
        self._dyn_btn_photos.clear()
        self._crop_sigs.clear()
        self._fit_cache.clear()
        self._raw_measure.clear()
        self._pre_det_pil = None
        self._pre_det_photo = None
        self._det_ov_state.pop("static_sig", None)
        if self.active and self._tbl_ov_state:
            try:
                self.canvas.delete("ov_tbl_fg")
            except Exception:
                pass
            self._tbl_ov_state.clear()
        if self.active and self._items:
            self.sync_live()

    def begin_or_update(self, win_w: int, win_h: int):
        if win_w < 100 or win_h < 100:
            return
        app = self.app
        if not self.active:
            ov_sb = getattr(app, "_transition_overlay", None)
            if ov_sb is not None and ov_sb.active:
                app._apply_sidebar_compact_immediate()
            if hasattr(app, "_cancel_details_animations"):
                app._cancel_details_animations(commit=True)
            self._capture_snapshot(win_w, win_h)
            self.canvas.configure(width=win_w, height=win_h)
            self._build_items()
            self.active = True
            self._last_dims = (0, 0)
            self.render(win_w, win_h)
            self.canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)
            tk.Misc.lift(self.canvas)
            try:
                app.paned.container.pack_forget()
                app.statusbar_outer.pack_forget()
            except Exception:
                pass
            return
        if (win_w, win_h) != self._last_dims:
            self.render(win_w, win_h)

    def render(self, win_w: int, win_h: int, *, paint_table: bool = True):
        if not self.active:
            return
        self._last_dims = (win_w, win_h)
        self._ensure_backdrops(win_w, win_h)
        c = self.canvas
        if not self._skip_canvas_resize:
            c.configure(width=win_w, height=win_h)
        snap = self._snap
        it = self._items

        sb_vis = snap["sb_vis"]
        sb_cmp = snap["sb_cmp"]
        sb_w = snap["sb_w"]
        body_top = 16
        body_bot = max(body_top + 120, win_h - 29 - 12)
        body_h = body_bot - body_top
        det_w_req = snap["det_w"] if snap.get("det_open") else 0
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(120, win_w - 32),
            ch=body_h,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_w_req,
        )
        self._det_cur_overlay = bool(dm["overlay"])
        rx = dm["rx"]
        rw = dm["center_w"]
        vlay = compute_right_vertical_layout(win_h)
        strip_y = vlay["strip_y"]
        strip_h = vlay["strip_h"]
        strip_bot = vlay["strip_bot"]
        ctx_mid_y = vlay["ctx_mid_y"]
        tc_y = vlay["tc_y"]

        # Panel backgrounds + opaque margin clips + SSAA borders
        if not self._right_only:
            if sb_vis:
                c.coords(it["sb_bg"], 16, body_top)
                c.coords(it["m_gutter"], 16 + sb_w, 0, rx, body_bot)
            else:
                c.coords(it["m_gutter"], 0, 0, 0, 0)
        c.coords(it["strip_bg"], rx, strip_y)
        c.coords(it["tbl_bg"], rx, tc_y)
        tpad = int(snap.get("tpad", 10))
        if "m_tbl_rim" in it and "m_tbl_rim" in self._photos:
            c.coords(it["m_tbl_rim"], rx + tpad, body_bot - tpad)
            c.itemconfigure(it["m_tbl_rim"], image=self._photos["m_tbl_rim"], state="normal")

        if not self._right_only:
            c.coords(it["m_top"], 0, 0, win_w, body_top)
            c.coords(it["m_left"], 0, 0, 16, win_h)
            c.coords(it["m_right"], win_w - 16, 0, win_w, win_h)
            c.coords(it["m_bot"], 0, body_bot, win_w, win_h)
        c.coords(it["m_hdr"], rx, 16, rx + rw, strip_y)
        c.coords(it["m_ctx"], rx, strip_bot, rx + rw, tc_y)
        if dm["open"] and not dm["overlay"]:
            c.coords(it["m_det_gutter"], rx + rw, 0, dm["det_x"], body_bot)
        else:
            c.coords(it["m_det_gutter"], 0, 0, 0, 0)

        if sb_vis and not self._right_only:
            self._move_cutout_panel("sb_frame", 16, body_top, 16 + sb_w, body_bot)
        self._move_cutout_panel("strip_frame", rx, strip_y, rx + rw, strip_bot)
        self._move_cutout_panel("tbl_frame", rx, tc_y, rx + rw, body_bot)

        det_df = it["det_frame"]
        if dm["open"]:
            det_ph = self._photos.get("det_bg")
            if det_ph is not None:
                c.itemconfigure(it["det_bg"], image=det_ph, state="normal")
            c.coords(it["det_bg"], dm["det_x"], dm["det_y"])
            if self._pre_det_pil is not None or self._pre_det_photo is not None:
                for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
                    c.itemconfigure(det_df[fk], state="hidden")
            else:
                self._move_cutout_panel(
                    "det_frame",
                    dm["det_x"],
                    dm["det_y"],
                    dm["det_x"] + dm["det_w"],
                    dm["det_y"] + dm["det_h"],
                    variant="cut_det_ov" if dm["overlay"] else "cut",
                )
                for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
                    c.itemconfigure(det_df[fk], state="normal")
        else:
            c.itemconfigure(it["det_bg"], state="hidden")
            for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
                c.itemconfigure(det_df[fk], state="hidden")

        # Sidebar nav & bottom storage card (matches expanded 232px & compact 56px identically)
        if sb_vis and not self._right_only:
            compact_rows = body_h < 490
            bot_h = 56 if compact_rows else 82
            pad_x, pad_y = (5, 11) if sb_w < 100 else (8, 10)
            in_x = 16 + pad_x
            in_w = max(40, sb_w - (pad_x * 2))
            bot_top = (body_bot - pad_y) - bot_h
            nav_top = body_top + pad_y + 26

            c.itemconfigure(it["sb_lib_lbl"], state="hidden" if sb_cmp else "normal")
            if not sb_cmp:
                c.coords(it["sb_lib_lbl"], in_x + 12, body_top + pad_y + 13)
            ham_x = in_x + (8 if sb_cmp else max(4, in_w - 28))
            c.coords(it["sb_ham_img"], ham_x, body_top + pad_y + 2)

            item_h = 26 if compact_rows else 32
            sec_h = 22 if compact_rows else 26
            cur_y = nav_top
            for nav in self._nav_pool:
                h_step = sec_h if nav["kind"] == "sec" else item_h
                visible = (cur_y + h_step <= bot_top)
                if nav["kind"] == "sec":
                    c.itemconfigure(nav["div"], state="normal" if visible else "hidden")
                    c.itemconfigure(nav["lbl"], state="normal" if (visible and not sb_cmp) else "hidden")
                    if visible:
                        c.coords(nav["div"], in_x + 10, cur_y + 5, in_x + in_w - 10, cur_y + 5)
                        if not sb_cmp:
                            c.coords(nav["lbl"], in_x + 10, cur_y + 12)
                else:
                    act = nav.get("is_active", False)
                    hov = nav.get("is_hovered", False)
                    if sb_cmp:
                        cx_i = (in_w // 2) if in_w <= 54 else 23
                        px1, py1, px2, py2 = in_x + max(4, cx_i - 17), cur_y + 2, in_x + min(in_w - 4, cx_i + 17), cur_y + h_step - 2
                    else:
                        cx_i = in_w // 2
                        px1, py1, px2, py2 = in_x + 4, cur_y + 2, in_x + in_w - 4, cur_y + h_step - 2
                    if visible and (act or hov):
                        pill_pts = round_rectangle_points(px1, py1, px2, py2, RADIUS_BTN)
                        c.coords(nav["pill"], *pill_pts)
                        c.itemconfigure(
                            nav["pill"],
                            state="normal",
                            fill=THEME["nav_active_fill"] if act else "#171e2b",
                            outline=THEME["nav_active_border"] if act else THEME["border"],
                        )
                    else:
                        c.itemconfigure(nav["pill"], state="hidden")
                    c.itemconfigure(nav["icon"], state="normal" if (visible and sb_cmp) else "hidden")
                    if visible and sb_cmp:
                        c.coords(nav["icon"], in_x + cx_i, cur_y + h_step // 2)
                        cnt_v = int(nav.get("count_num", 0))
                        if cnt_v > 0:
                            dx = in_x + cx_i + 7
                            c.coords(nav["pip"], dx, cur_y + 5, dx + 7, cur_y + 12)
                            c.itemconfigure(nav["pip"], state="normal")
                        else:
                            c.itemconfigure(nav["pip"], state="hidden")
                    else:
                        c.itemconfigure(nav["pip"], state="hidden")
                    lbl_st = "normal" if (visible and not sb_cmp) else "hidden"
                    c.itemconfigure(nav["lbl"], state=lbl_st)
                    c.itemconfigure(nav["cnt"], state=lbl_st)
                    if lbl_st == "normal":
                        c.coords(nav["lbl"], in_x + 14, cur_y + h_step // 2)
                        c.coords(nav["cnt"], in_x + in_w - 14, cur_y + h_step // 2)
                cur_y += h_step

            st_vis = "normal" if not sb_cmp else "hidden"
            for sk in ("st_div", "st_title", "st_path", "st_btn_img"):
                c.itemconfigure(it[sk], state=st_vis)
            c.itemconfigure(it["sb_cfolder_img"], state="normal" if sb_cmp else "hidden")
            if sb_cmp:
                c.coords(it["sb_cfolder_img"], in_x + 6, bot_top + 20)
            else:
                c.coords(it["st_div"], in_x + 12, bot_top + 1, in_x + in_w - 12, bot_top + 1)
                btn_h = 26 if compact_rows else 28
                btn_w = max(40, in_w - 20)
                btn_y = bot_top + (max(22, bot_h - btn_h - 4) if compact_rows else 48)
                open_ph = self._get_live_btn_photo("open", btn_w, btn_h, RADIUS_BTN, "secondary_card", snap["open_folder_txt"], "folder", "normal")
                c.coords(it["st_btn_img"], in_x + 10, btn_y)
                c.itemconfigure(it["st_btn_img"], image=open_ph)
                if compact_rows:
                    t_str = f"{snap['storage_title']}:"
                    c.coords(it["st_title"], in_x + 12, bot_top + 12)
                    c.itemconfigure(it["st_title"], text=t_str)
                    tw_st = self._measure_raw(t_str + " ", (FONT_FAMILY, 8))
                    c.coords(it["st_path"], in_x + 12 + tw_st, bot_top + 12)
                else:
                    c.coords(it["st_title"], in_x + 12, bot_top + 15)
                    c.itemconfigure(it["st_title"], text=snap["storage_title"])
                    c.coords(it["st_path"], in_x + 12, bot_top + 32)
                c.itemconfigure(it["st_path"], text=snap["storage_path"])

        # Header Row (using shared compute_header_layout + 3-slice Search + alpha-masked buttons)
        title_sz_init = 14 if rw < 620 else 16
        title_w = self._measure_raw(snap["page_title"], (FONT_DISPLAY, title_sz_init, "bold")) + snap.get("title_pad", 5)
        add_w, add_h = snap["add_w"], snap["add_h"]
        opts_w, opts_h = snap["opts_w"], snap["opts_h"]
        title_sz, sw_cap = compute_header_layout(rw, title_w, add_w, opts_w)

        c.coords(it["hdr_title"], rx + 3, 36)
        c.itemconfigure(it["hdr_title"], font=(FONT_DISPLAY, title_sz, "bold"), text=snap["page_title"])

        add_x1 = (rx + rw) - add_w
        add_y1 = 16 + max(0, (40 - add_h) // 2)
        add_ph = self._get_live_btn_photo("add", add_w, add_h, RADIUS_BTN, "primary", snap["add_txt"], "add", "normal")
        c.coords(it["add_img"], add_x1, add_y1)
        c.itemconfigure(it["add_img"], image=add_ph)

        opts_x1 = add_x1 - 8 - opts_w
        opts_y1 = 16 + max(0, (40 - opts_h) // 2)
        c.coords(it["opts_img"], opts_x1, opts_y1)

        s_h = snap["search_h"]
        s_lw = snap["search_lw"]
        s_rw = snap["search_rw"]
        sx2 = opts_x1 - 8
        sx1 = sx2 - max(s_lw + s_rw + 1, sw_cap)
        s_y1 = 16 + max(0, (40 - s_h) // 2)
        mid_w = max(1, (sx2 - sx1) - s_lw - s_rw)
        c.coords(it["search_left_img"], sx1, s_y1)
        c.coords(it["search_mid_img"], sx1 + s_lw, s_y1)
        mid_ph = self._get_search_mid_photo(mid_w)
        if mid_ph is not None:
            c.itemconfigure(it["search_mid_img"], image=mid_ph)
        c.coords(it["search_right_img"], sx2 - s_rw, s_y1)

        c.coords(it["search_txt"], sx1 + 33, 36)
        if snap["has_query"]:
            disp_s = self._fit_text(snap["search_query"], max(20, (sx2 - sx1) - 64), FONT_BODY)
            c.itemconfigure(it["search_txt"], text=disp_s, fill=THEME["text_primary"])
            c.coords(it["search_clear"], sx2 - 16, 36)
            c.itemconfigure(it["search_clear"], state="normal")
        elif snap["search_focused"]:
            c.itemconfigure(it["search_txt"], text="", fill=THEME["text_primary"])
            c.itemconfigure(it["search_clear"], state="hidden")
        else:
            ph_full = snap["search_ph"]
            short_ph = tr("tb_search_placeholder_short") if sw_cap <= 140 else ph_full
            disp_s = self._clip_text_raw(short_ph, max(20, (sx2 - sx1) - 64), FONT_BODY)
            c.itemconfigure(it["search_txt"], text=disp_s, fill=THEME["text_secondary"])
            c.itemconfigure(it["search_clear"], state="hidden")

        # Contextual Toolbar (LEFT-aligned after selection label at exact packed spacing!)
        cm = compute_contextual_bar_metrics(rw)
        d_padx = cm["btn_padx"] - snap.get("ctx_padx", 11)
        cur_cx = rx
        c.coords(it["ctx_sel"], cur_cx + 3, ctx_mid_y)
        cur_cx += snap["sel_w"] + cm["gap_sel"]

        p_w, p_h = max(16, snap["p_w"] + 2 * d_padx), snap["p_h"]
        d_w, d_h = max(16, snap["d_w"] + 2 * d_padx), snap["d_h"]
        c_w, c_h = max(16, snap["c_w"] + 2 * d_padx), snap["c_h"]

        p_ph = self._get_live_btn_photo("p", p_w, p_h, RADIUS_BTN, "toolbar", snap["pause_txt"], snap["pause_icon"], snap["pause_state"])
        c.coords(it["ctx_p_img"], cur_cx, ctx_mid_y - p_h // 2)
        c.itemconfigure(it["ctx_p_img"], image=p_ph)
        cur_cx += p_w + cm["gap_p"]

        d_ph = self._get_live_btn_photo("d", d_w, d_h, RADIUS_BTN, "danger", snap["del_txt"], "delete", snap["del_state"])
        c.coords(it["ctx_d_img"], cur_cx, ctx_mid_y - d_h // 2)
        c.itemconfigure(it["ctx_d_img"], image=d_ph)
        cur_cx += d_w + cm["gap_d"]

        c.coords(it["ctx_sep"], cur_cx, ctx_mid_y - 9, cur_cx, ctx_mid_y + 9)
        cur_cx += 1 + cm["gap_sep"]

        c_ph = self._get_live_btn_photo("c", c_w, c_h, RADIUS_BTN, "toolbar", snap["clean_txt"], "clear", snap["clean_state"])
        c.coords(it["ctx_c_img"], cur_cx, ctx_mid_y - c_h // 2)
        c.itemconfigure(it["ctx_c_img"], image=c_ph)
        cur_cx += c_w + cm["gap_c"]

        sa_txt = "" if cm["compact_start_all"] else snap["sa_full_txt"]
        if sa_txt == snap["sa_cur_txt"]:
            sa_w = max(16, snap["sa_w"] + 2 * d_padx)
        else:
            sa_tw = 0 if not sa_txt else snap["sa_full_tw"]
            sa_w = max(16, sa_tw + 22 + 2 * cm["btn_padx"])
        sa_h = snap["sa_h"]
        sa_ph = self._get_live_btn_photo("sa", sa_w, sa_h, RADIUS_BTN, "toolbar", sa_txt, "resume", snap["sa_state"])
        c.coords(it["ctx_sa_img"], cur_cx, ctx_mid_y - sa_h // 2)
        c.itemconfigure(it["ctx_sa_img"], image=sa_ph)

        # Transfer Strip (shared TransferStripPanel._compute_layout + _build_sparkline_photo!)
        lay = self.app.stat_bar._compute_layout(rw, strip_h)
        self.app.stat_bar._spark_visible = lay["show_spark"]
        smid_y = strip_y + (strip_h // 2)
        st_dx, st_dy = lay["speed_title_pos"]
        sn_dx, sn_dy = lay["speed_num_pos"]
        su_dx, su_dy = lay["speed_unit_pos"]
        c.coords(it["sp_t"], rx + st_dx, smid_y + st_dy)
        c.itemconfigure(it["sp_t"], text=snap["speed_title"])
        c.coords(it["sp_n"], rx + sn_dx, smid_y + sn_dy)
        c.itemconfigure(it["sp_n"], text=snap["speed_num"], font=lay["font_num"])
        c.coords(it["sp_u"], rx + su_dx, smid_y + su_dy)
        c.itemconfigure(it["sp_u"], text=snap["speed_unit"], font=lay["font_unit"])

        if lay["show_spark"] and lay["spark_w"] >= 180:
            spark_h = max(36, strip_h - 32)
            sx = rx + lay["spark_x1"]
            sw_cur = lay["spark_w"]
            sy = strip_y + ((strip_h - spark_h) // 2) + 2
            hist = snap["history"] or [0.0] * 60
            hist_sig = tuple(round(float(v), 1) for v in hist[-60:])
            eng_s = AmbientMeshEngine.get_shared()
            bg_cap_st = self._bg_caps.get("strip")
            can_rgb_comp = (
                bg_cap_st is not None
                and bg_cap_st[0] <= eng_s.width
                and bg_cap_st[1] <= eng_s.height
            )
            if can_rgb_comp:
                bg_mx = bg_cap_st[2] + (sx - rx)
                bg_my = bg_cap_st[3] + (sy - strip_y)
                can_rgb_comp = (
                    bg_mx >= 0
                    and bg_my >= 0
                    and (bg_mx + sw_cur) <= eng_s.width
                    and (bg_my + spark_h) <= eng_s.height
                )
            else:
                bg_mx = bg_my = -1
            opaque_s = is_opaque_mode()
            s_key = (sw_cur, spark_h, hist_sig, bg_mx, bg_my, opaque_s) if can_rgb_comp else (sw_cur, spark_h, hist_sig)
            sp_ph = self._spark_cache.get(s_key)
            if sp_ph is None:
                base_pil_entry = self._spark_cache.get(("__base_pil__", spark_h, hist_sig))
                if base_pil_entry is None and self._right_only:
                    base_pil_entry = getattr(self.app.stat_bar, "_spark_pil", None)
                if base_pil_entry is not None and (self._right_only or (self._last_dims != (0, 0) and getattr(self.app.root, "_window_resizing", False))):
                    from PIL import Image, ImageTk

                    sp_im = base_pil_entry.resize((sw_cur, spark_h), Image.Resampling.BILINEAR)
                    if can_rgb_comp:
                        comp_s = eng_s._get_tinted_mesh(GLASS_FILL_RGBA).crop((bg_mx, bg_my, bg_mx + sw_cur, bg_my + spark_h))
                        comp_s.paste(sp_im, (0, 0), sp_im)
                        sp_im = comp_s
                    sp_ph = ImageTk.PhotoImage(sp_im, master=self.canvas)
                else:
                    sp_ph = self.app.stat_bar._build_sparkline_photo(sw_cur, spark_h, hist)
                    sp_raw = getattr(self.app.stat_bar, "_spark_pil", None)
                    if sp_ph is not None and sp_raw is not None:
                        self._spark_cache[("__base_pil__", spark_h, hist_sig)] = sp_raw
                        if can_rgb_comp:
                            from PIL import Image, ImageTk

                            sp_im = sp_raw if sp_raw.size == (sw_cur, spark_h) else sp_raw.resize((sw_cur, spark_h), Image.Resampling.BILINEAR)
                            comp_s = eng_s._get_tinted_mesh(GLASS_FILL_RGBA).crop((bg_mx, bg_my, bg_mx + sw_cur, bg_my + spark_h))
                            comp_s.paste(sp_im, (0, 0), sp_im)
                            sp_ph = ImageTk.PhotoImage(comp_s, master=self.canvas)
                if sp_ph is not None:
                    if len(self._spark_cache) >= 48:
                        self._spark_cache.clear()
                        if getattr(self.app.stat_bar, "_spark_pil", None) is not None:
                            self._spark_cache[("__base_pil__", spark_h, hist_sig)] = self.app.stat_bar._spark_pil
                    self._spark_cache[s_key] = sp_ph
            if sp_ph is not None:
                c.coords(it["sp_img"], sx, sy)
                c.itemconfigure(it["sp_img"], image=sp_ph, state="normal")
            else:
                c.itemconfigure(it["sp_img"], state="hidden")
        else:
            c.itemconfigure(it["sp_img"], state="hidden")

        for idx_m, (xt_m, dyt_m, ct_m, xv_m, dyv_m, cv_m) in enumerate(lay["metric_rows"]):
            c.coords(it[f"st_c{idx_m}_t"], rx + xt_m, smid_y + dyt_m)
            c.itemconfigure(it[f"st_c{idx_m}_t"], text=ct_m)
            c.coords(it[f"st_c{idx_m}_v"], rx + xv_m, smid_y + dyv_m)
            c.itemconfigure(it[f"st_c{idx_m}_v"], text=cv_m, font=lay["font_mval"])

        # Single-source Table via GlassTableView.paint_overlay_table (Requirement #3)
        if paint_table:
            self._paint_table(win_w, win_h)

        # Single-source Details Panel via paint_details_surface
        has_pre_det = self._pre_det_pil is not None or self._pre_det_photo is not None
        if not (has_pre_det and not self._det_ov_state):
            det_snap = snap.get("det_snap") if (dm["open"] and not has_pre_det) else {"mode": "hidden"}
            paint_details_surface(
                c,
                self._det_ov_state,
                det_snap,
                ox=dm["det_x"],
                oy=dm["det_y"],
                pw=dm["det_w"],
                ph=dm["det_h"],
                dpi=self._dpi,
                content_alpha=1.0,
                overlay_mode=dm["overlay"],
                copied_active=bool(snap.get("det_copied", False)),
                tags="ov_det_fg",
            )
        self._enforce_layer_order()

        # Statusbar
        if not self._right_only:
            sb_top = win_h - 29
            c.coords(it["sb_div"], 0, sb_top, win_w, sb_top)
            c.coords(it["sb_l"], 16, sb_top + 15)
            c.coords(it["sb_r"], win_w - 16, sb_top + 15)

    def finish(self, restore_ui: bool = True, resume_shimmer: bool = True):
        if not self.active or getattr(self, "_finishing", False):
            return
        self._finishing = True
        app = self.app
        try:
            tk.Misc.lift(self.canvas)
            app.statusbar_outer.pack(side=tk.BOTTOM, fill=tk.X)
            app.paned.pack(fill=tk.BOTH, expand=True, padx=16, pady=(16, 12))
            try:
                app.root._window_resizing = False  # type: ignore[attr-defined]
            except Exception:
                pass
            app.paned._manual_layout = False
            app._last_paned_dims = None
            if restore_ui:
                app._adapt_window_density(app.root.winfo_height())
                app._flush_paned_geometry()
                if hasattr(app, "tree") and hasattr(app.tree, "set_resizing"):
                    app.tree.set_resizing(False, resume_shimmer=resume_shimmer)
                app._refresh_sidebar_glass(force=False)
                app._refresh_right_glass(force=False)
                if hasattr(app, "stat_bar") and hasattr(app.stat_bar, "_redraw_fg"):
                    app.stat_bar._redraw_fg(force=False)
                app.root.update_idletasks()
            elif hasattr(app, "tree") and hasattr(app.tree, "set_resizing"):
                app.tree.set_resizing(False, resume_shimmer=resume_shimmer)
        finally:
            self._finishing = False
            self.active = False
            try:
                self.canvas.place_forget()
                self.canvas.delete("all")
            except Exception:
                pass
            if restore_ui:
                try:
                    app.root.update_idletasks()
                    app._force_win32_repaint()
                except Exception:
                    pass
            self._items.clear()
            self._tbl_ov_state.clear()
            self._det_ov_state.clear()
            self._nav_pool.clear()
            self._photos.clear()
            self._backdrop_photos.clear()
            self._crop_pils.clear()
            self._crop_sigs.clear()
            self._dyn_btn_photos.clear()
            self._spark_cache.clear()
            self._rim_cache.clear()
            self._bg_caps.clear()
            self._snap.clear()
            self._fit_cache.clear()
            self._raw_measure.clear()
            self._last_dims = (0, 0)

    @classmethod
    def render_scene_into(
        cls,
        app: "JPDApp",
        target_canvas: tk.Canvas,
        win_w: int,
        win_h: int,
        *,
        pre_im_win: Any = None,
        det_override: Optional[tuple[bool, int, dict[str, Any], bool]] = None,
        right_only: bool = True,
        pre_det_pil: Any = None,
        shared_caches: Optional[dict[str, Any]] = None,
    ) -> "_WindowResizeOverlay":
        sc = cls(app, canvas=target_canvas, right_only=right_only)
        sc._pre_det_pil = pre_det_pil
        if shared_caches is not None:
            sc._backdrop_photos = shared_caches.setdefault("backdrops", {})
            sc._rim_cache = shared_caches.setdefault("rims", {})
            sc._fonts = shared_caches.setdefault("fonts", {})
        orig_spark_vis = getattr(app.stat_bar, "_spark_visible", None) if hasattr(app, "stat_bar") else None
        try:
            sc._capture_snapshot(win_w, win_h, pre_im_win=pre_im_win, det_override=det_override)
            sc._ensure_backdrops(win_w, win_h)
            sc._build_items()
            sc.active = True
            sc.render(win_w, win_h)
            sc.active = False
            parent_ov = getattr(app, "_resize_overlay", None)
            if parent_ov is not None and parent_ov is not sc:
                if parent_ov._perm_cut is None and sc._perm_cut is not None:
                    parent_ov._perm_cut = sc._perm_cut
                    parent_ov._perm_cut_det_ov = sc._perm_cut_det_ov
                    parent_ov._perm_cut_opaque = sc._perm_cut_opaque
                if not parent_ov._rim_masters and sc._rim_masters:
                    parent_ov._rim_masters = sc._rim_masters
        finally:
            if orig_spark_vis is not None and hasattr(app, "stat_bar"):
                app.stat_bar._spark_visible = orig_spark_vis
        return sc


class _DetailsTransitionOverlay:
    """Unified high-FPS compositor for Details panel animations (Docked center-sync + Narrow drawer)."""

    def __init__(self, app: "JPDApp"):
        self.app = app
        self.canvas = tk.Canvas(app.root, bg=THEME["bg_dark"], highlightthickness=0, bd=0)
        self.active: bool = False
        self.phase: str = "idle"
        self.dims: tuple[int, int] = (0, 0)
        self.is_overlay: bool = False
        self.target_open: bool = False
        self._place_mode: str = "dock_sync"  # "dock_sync" | "narrow_slide" | "box"
        self._canvas_placed: bool = False
        self._start_was_open: bool = False
        self._ever_retargeted: bool = False
        self._orig_win_im: Any = None
        self._base_photo: Any = None
        self._slide_photo: Any = None
        self._slide_item: Any = None
        self._det_bg_pil: Any = None
        self._det_full_pil: Any = None
        self._det_bg_a: Any = None
        self._det_full_a: Any = None
        self._tr_a: Any = None
        self._br_a: Any = None
        self._corner_r: int = RADIUS_PANEL
        self._dm_to: dict[str, Any] = {}
        self._snap: dict[str, Any] = {"mode": "hidden"}
        self._copied_active: bool = False
        self._luts: dict[int, list[int]] = {}
        self._sc: Any = None
        self._sc_caches: dict[str, Any] = {"backdrops": {}, "rims": {}, "fonts": {}}
        self._dock_rect: tuple[int, int, int, int] = (0, 16, 400, 400)
        self._dock_base_rgba: tuple[int, int, int, int] = (10, 13, 20, 255)
        self._dock_bg_comp: Any = None
        self._dock_full_comp: Any = None
        self._dock_fade_photos: dict[int, Any] = {}

    def _get_lut(self, q_a: int) -> list[int]:
        lut = self._luts.get(q_a)
        if lut is None:
            lut = [(v * q_a) // 255 for v in range(256)]
            self._luts[q_a] = lut
        return lut

    def needs_xfade(self) -> bool:
        return False

    def _ensure_dock_full_comp(self):
        if self._dock_full_comp is not None or self._place_mode != "dock_sync":
            return
        from PIL import Image

        dm = self._dm_to
        if not dm:
            return
        det_x, det_y, det_w, det_h = int(dm["det_x"]), int(dm["det_y"]), int(dm["det_w"]), int(dm["det_h"])
        qrx = (max(0, det_x) // 16) * 16
        qry = (max(0, det_y) // 16) * 16
        dpi = get_window_dpi(self.app.root)
        bg_pil, full_pil = render_details_bitmaps(
            self._snap,
            det_w,
            det_h,
            root_x=qrx,
            root_y=qry,
            dpi=dpi,
            overlay_mode=False,
            copied_active=bool(self._copied_active),
            fast=True,
        )
        self._det_bg_pil = bg_pil
        self._det_full_pil = full_pil
        dark_base = Image.new("RGBA", full_pil.size, self._dock_base_rgba)
        self._dock_full_comp = Image.alpha_composite(dark_base, full_pil).convert("RGB")

    def _build_dock_fade_bucket(self, idx: int):
        from PIL import Image, ImageTk

        if idx in self._dock_fade_photos or self._dock_bg_comp is None:
            return
        if idx <= 0:
            im = self._dock_bg_comp
        else:
            if self._dock_full_comp is None:
                self._ensure_dock_full_comp()
            if self._dock_full_comp is None:
                return
            if idx >= 4:
                im = self._dock_full_comp
            else:
                im = Image.blend(self._dock_bg_comp, self._dock_full_comp, idx * 0.25)
        self._dock_fade_photos[idx] = ImageTk.PhotoImage(im, master=self.canvas)

    def _get_dock_fade_photo(self, ca: float) -> Any:
        idx = min(4, max(0, int(round(max(0.0, min(1.0, float(ca))) * 4.0))))
        if idx not in self._dock_fade_photos:
            self._build_dock_fade_bucket(idx)
        return self._dock_fade_photos.get(idx)

    def step_prebuild(self, _final_snap: Optional[dict[str, Any]] = None):
        """Pre-warm Details foreground and fade buckets in early 0..80ms headroom."""
        if not self.active or self._place_mode != "dock_sync":
            return
        if self._dock_full_comp is None:
            self._ensure_dock_full_comp()
            self._build_dock_fade_bucket(4)
            return
        for idx in (4, 1, 2, 3):
            if idx not in self._dock_fade_photos:
                self._build_dock_fade_bucket(idx)
                return

    def begin(
        self,
        target_open: bool,
        snap: dict[str, Any],
        is_overlay: bool,
        *,
        copied_active: bool = False,
    ) -> bool:
        from PIL import Image, ImageTk

        app = self.app
        try:
            win_w = int(app.root.winfo_width() or 0)
            win_h = int(app.root.winfo_height() or 0)
        except Exception:
            return False
        if win_w < 120 or win_h < 120:
            return False
        ov_res = getattr(app, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            return False
        ov_sb = getattr(app, "_transition_overlay", None)
        if ov_sb is not None and ov_sb.active:
            app._apply_sidebar_compact_immediate()

        if self.active and (self.dims != (win_w, win_h) or bool(self.is_overlay) != bool(is_overlay)):
            self.hide()

        was_active = self.active
        if not was_active:
            if is_overlay:
                try:
                    app.root.update_idletasks()
                except Exception:
                    pass
                win_im = _capture_root_client_pil(app.root)
                if win_im is None or win_im.width < 120 or win_im.height < 60:
                    return False
                if win_im.size != (win_w, win_h):
                    win_im = win_im.resize((win_w, win_h), Image.Resampling.BILINEAR)
                self._orig_win_im = win_im
            else:
                self._orig_win_im = None
            det_p = getattr(app, "details_panel", None)
            self._start_was_open = bool(det_p is not None and det_p.cur_width > 0)
            self._ever_retargeted = False
            self.dims = (win_w, win_h)
            need_rebuild = True
        else:
            self._ever_retargeted = True
            need_rebuild = (
                bool(self.target_open) != bool(target_open)
                or bool(self.is_overlay) != bool(is_overlay)
                or (bool(self.target_open) and bool(target_open) and snap.get("sel_sig") != self._snap.get("sel_sig"))
            )

        sb_vis = bool(getattr(app, "sidebar_visible", True))
        sb_cmp = bool(getattr(app, "sidebar_compact", False))
        sb_w = (SIDEBAR_WIDTH_COMPACT if sb_cmp else SIDEBAR_WIDTH_EXPANDED) if sb_vis else 0
        body_top = 16
        body_bot = max(body_top + 120, win_h - 29 - 12)
        body_h = body_bot - body_top
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(120, win_w - 32),
            ch=body_h,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=DETAILS_PANEL_WIDTH,
        )
        self._dm_to = dm
        self.is_overlay = bool(is_overlay)
        self.target_open = bool(target_open)
        self._snap = snap
        self._copied_active = bool(copied_active)

        det_x, det_y, det_w, det_h = int(dm["det_x"]), int(dm["det_y"]), int(dm["det_w"]), int(dm["det_h"])
        qrx = (max(0, det_x) // 16) * 16
        qry = (max(0, det_y) // 16) * 16
        dpi = get_window_dpi(app.root)
        defer_full = bool((not is_overlay) and target_open and (not self._start_was_open))
        if snap.get("mode", "hidden") != "hidden":
            bm_snap = {"mode": "hidden"} if defer_full else snap
            bg_pil, full_pil = render_details_bitmaps(
                bm_snap,
                det_w,
                det_h,
                root_x=qrx,
                root_y=qry,
                dpi=dpi,
                overlay_mode=is_overlay,
                copied_active=bool(copied_active),
                fast=True,
            )
            self._det_bg_pil = bg_pil
            self._det_full_pil = None if defer_full else full_pil
            if is_overlay:
                self._det_bg_a = bg_pil.getchannel("A")
                self._det_full_a = None if defer_full else full_pil.getchannel("A")
                r_use = min(RADIUS_PANEL, max(2, (min(det_w, det_h) - 2) // 2))
                self._corner_r = r_use
                self._tr_a = self._det_bg_a.crop((det_w - r_use, 0, det_w, r_use))
                self._br_a = self._det_bg_a.crop((det_w - r_use, det_h - r_use, det_w, det_h))

        if not is_overlay:
            # Docked mode: synchronized center shrink/expand + right drawer slide (mirrors left Library sidebar)
            self._place_mode = "dock_sync"
            if self._det_bg_pil is None or (not defer_full and self._det_full_pil is None):
                return False
            bg_hex = THEME["bg_dark"].lstrip("#")
            self._dock_base_rgba = (int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16), 255)
            dark_base = Image.new("RGBA", self._det_bg_pil.size, self._dock_base_rgba)
            self._dock_bg_comp = Image.alpha_composite(dark_base, self._det_bg_pil).convert("RGB")
            self._dock_full_comp = (
                None if defer_full else Image.alpha_composite(dark_base, self._det_full_pil).convert("RGB")
            )
            self._dock_fade_photos.clear()
            self._build_dock_fade_bucket(0)
            if not defer_full:
                self._build_dock_fade_bucket(4)

            if not was_active or self._sc is None:
                self._slide_item = None
                self._base_photo = None
                self._slide_photo = None
                self.canvas.delete("all")
                rx_full = 16 + ((sb_w + 16) if sb_vis else 0)
                rw_area = max(40, (win_w - 16) - rx_full)
                self._dock_rect = (rx_full, body_top, rw_area, body_h)
                self.canvas.configure(
                    width=rw_area,
                    height=body_h,
                    scrollregion=(0, 0, win_w, win_h),
                    xscrollincrement=1,
                    yscrollincrement=1,
                )
                self.canvas.xview_moveto(0.0)
                self.canvas.yview_moveto(0.0)
                self.canvas.xview_scroll(rx_full, "units")
                self.canvas.yview_scroll(body_top, "units")

                sc = _WindowResizeOverlay(app, canvas=self.canvas, right_only=True, skip_canvas_resize=True)
                sc._backdrop_photos = self._sc_caches.setdefault("backdrops", {})
                sc._rim_cache = self._sc_caches.setdefault("rims", {})
                sc._fonts = self._sc_caches.setdefault("fonts", {})
                sc._fallback_pil_cache = self._sc_caches.setdefault("fallback_pils", {})
                op_now = is_opaque_mode()
                if "perm_cut" in self._sc_caches and self._sc_caches.get("perm_cut_opaque") == op_now:
                    sc._perm_cut = self._sc_caches["perm_cut"]
                    sc._perm_cut_opaque = op_now
                if "rim_masters" in self._sc_caches:
                    sc._rim_masters = self._sc_caches["rim_masters"]
                sc._capture_snapshot(
                    win_w,
                    win_h,
                    pre_im_win=None,
                    det_override=(False, 0, {"mode": "hidden"}, False),
                    skip_win_capture=True,
                )
                sc._build_items()
                self._sc_caches["perm_cut"] = sc._perm_cut
                self._sc_caches["perm_cut_opaque"] = sc._perm_cut_opaque
                if sc._rim_masters:
                    self._sc_caches["rim_masters"] = sc._rim_masters
                sc.active = True
                self._sc = sc
                app.paned._manual_layout = True
                if hasattr(app, "tree"):
                    app.tree._sliding = True
                if self._start_was_open:
                    self.canvas.place(x=rx_full, y=body_top, width=rw_area, height=body_h)
                    tk.Misc.lift(self.canvas)
                    self._canvas_placed = True
                else:
                    if self._canvas_placed:
                        self.canvas.place_forget()
                        self._canvas_placed = False

            self.active = True
            self.phase = "slide"
            return True

        use_narrow = bool(target_open and not self._start_was_open and not self._ever_retargeted)
        self._place_mode = "narrow_slide" if use_narrow else "box"
        self._sc = None

        if need_rebuild:
            self._base_photo = None
            self._slide_photo = None
            self.canvas.configure(xscrollincrement=0, yscrollincrement=0, scrollregion=(0, 0, 0, 0))
            self.canvas.xview_moveto(0.0)
            self.canvas.yview_moveto(0.0)
            self.canvas.delete("all")
            if use_narrow:
                self.canvas.configure(width=1, height=det_h)
                self._slide_item = self.canvas.create_image(0, 0, anchor=tk.NW, state="hidden")
                if self._canvas_placed:
                    self.canvas.place_forget()
                    self._canvas_placed = False
            else:
                self.canvas.configure(width=det_w, height=det_h)
                base_crop = self._orig_win_im.crop((det_x, det_y, det_x + det_w, det_y + det_h))
                self._base_photo = ImageTk.PhotoImage(base_crop, master=self.canvas)
                self.canvas.create_image(0, 0, image=self._base_photo, anchor=tk.NW)
                self._slide_item = self.canvas.create_image(det_w, 0, anchor=tk.NW, state="hidden")
                self.canvas.place(x=det_x, y=det_y, width=det_w, height=det_h)
                tk.Misc.lift(self.canvas)
                self._canvas_placed = True
        elif self._slide_item is not None:
            self.canvas.tag_raise(self._slide_item)

        self.active = True
        self.phase = "slide"
        return True

    def render_slide(self, cur_w: int, pa: float, ca: float):
        if not self.active:
            return
        if self._place_mode == "dock_sync":
            if self._sc is None:
                return
            win_w, win_h = self.dims
            cw = max(0, min(DETAILS_PANEL_WIDTH, int(cur_w)))
            self._sc._snap["det_w"] = cw
            self._sc._snap["det_open"] = cw > 0
            self._sc._pre_det_photo = self._get_dock_fade_photo(ca) if cw > 0 else None
            self._sc._pre_det_pil = None
            self._sc.render(win_w, win_h, paint_table=True)
            if not self._canvas_placed:
                rx_f, by_f, rw_f, bh_f = self._dock_rect
                self.canvas.place(x=rx_f, y=by_f, width=rw_f, height=bh_f)
                self._canvas_placed = True
            tk.Misc.lift(self.canvas)
            return

        if self._slide_item is None or self._det_bg_pil is None:
            return
        from PIL import Image, ImageChops, ImageTk

        dm = self._dm_to
        det_x = int(dm["det_x"])
        det_y = int(dm["det_y"])
        det_w = int(dm["det_w"])
        det_h = int(dm["det_h"])
        cw = max(0, min(det_w, int(cur_w)))
        if cw <= 2 or pa <= 0.02:
            if self._place_mode == "narrow_slide":
                if self._canvas_placed:
                    self.canvas.place_forget()
                    self._canvas_placed = False
            else:
                self.canvas.itemconfigure(self._slide_item, state="hidden")
            return

        ca = max(0.0, min(1.0, float(ca)))
        if ca <= 0.01:
            src_rgb = self._det_bg_pil
            src_a = self._det_bg_a
        elif ca >= 0.99 or self._det_full_pil is None:
            src_rgb = self._det_full_pil if self._det_full_pil is not None else self._det_bg_pil
            src_a = self._det_full_a if self._det_full_a is not None else self._det_bg_a
        else:
            src_rgb = Image.blend(self._det_bg_pil, self._det_full_pil, ca)
            src_a = self._det_bg_a

        if cw == det_w:
            sub = src_rgb.copy()
            fa = src_a.copy()
        else:
            sub = src_rgb.crop((0, 0, cw, det_h))
            rim = src_rgb.crop((det_w - 1, 0, det_w, det_h))
            sub.paste(rim, (cw - 1, 0))
            fa = src_a.crop((0, 0, cw, det_h))
            r_use = self._corner_r
            if cw >= r_use:
                fa.paste(self._tr_a, (cw - r_use, 0))
                fa.paste(self._br_a, (cw - r_use, det_h - r_use))
            else:
                c_tr = self._tr_a.crop((r_use - cw, 0, r_use, r_use))
                c_br = self._br_a.crop((r_use - cw, 0, r_use, r_use))
                fa.paste(ImageChops.darker(fa.crop((0, 0, cw, r_use)), c_tr), (0, 0))
                fa.paste(ImageChops.darker(fa.crop((0, det_h - r_use, cw, det_h)), c_br), (0, det_h - r_use))

        q_a = max(0, min(255, int(round(max(0.0, min(1.0, float(pa))) * 255.0))))
        if q_a < 252:
            fa = fa.point(self._get_lut(q_a))
        sub.putalpha(fa)

        if self._place_mode == "narrow_slide":
            sx = det_x + det_w - cw
            bg_patch = self._orig_win_im.crop((sx, det_y, sx + cw, det_y + det_h))
            bg_patch.paste(sub, (0, 0), sub)
            ph = ImageTk.PhotoImage(bg_patch, master=self.canvas)
            self._slide_photo = ph
            self.canvas.configure(width=cw, height=det_h)
            self.canvas.coords(self._slide_item, 0, 0)
            self.canvas.itemconfigure(self._slide_item, image=ph, state="normal")
            self.canvas.place(x=sx, y=det_y, width=cw, height=det_h)
            tk.Misc.lift(self.canvas)
            self._canvas_placed = True
        else:
            ph = ImageTk.PhotoImage(sub, master=self.canvas)
            self._slide_photo = ph
            self.canvas.coords(self._slide_item, det_w - cw, 0)
            self.canvas.itemconfigure(self._slide_item, image=ph, state="normal")
            self.canvas.tag_raise(self._slide_item)
            if not self._canvas_placed:
                self.canvas.place(x=det_x, y=det_y, width=det_w, height=det_h)
                self._canvas_placed = True
            tk.Misc.lift(self.canvas)

    def hide(self):
        was_dock = self._place_mode == "dock_sync" or self._sc is not None
        self.active = False
        self.phase = "idle"
        self._canvas_placed = False
        if self._sc is not None:
            try:
                self._sc.active = False
                self._sc._pre_det_photo = None
                self._sc._pre_det_pil = None
            except Exception:
                pass
            self._sc = None
        if was_dock:
            try:
                ov_sb = getattr(self.app, "_transition_overlay", None)
                if ov_sb is None or not ov_sb.active:
                    self.app.paned._manual_layout = False
                    if hasattr(self.app, "tree"):
                        was_pending = bool(getattr(self.app.tree, "_pending_coalesced_after_slide", False))
                        if getattr(self.app.tree, "_sliding", False):
                            if was_pending:
                                self.app.tree.set_sliding(False)
                            else:
                                self.app.tree._sliding = False
                        elif was_pending:
                            self.app.tree._pending_coalesced_after_slide = False
                            self.app.tree._render_viewport()
            except Exception:
                pass
        try:
            self.canvas.place_forget()
            self.canvas.delete("all")
            self.canvas.configure(xscrollincrement=0, yscrollincrement=0, scrollregion=(0, 0, 0, 0))
            self.canvas.xview_moveto(0.0)
            self.canvas.yview_moveto(0.0)
        except Exception:
            pass
        self._orig_win_im = None
        self._base_photo = None
        self._slide_photo = None
        self._slide_item = None
        self._det_bg_pil = None
        self._det_full_pil = None
        self._det_bg_a = None
        self._det_full_a = None
        self._tr_a = None
        self._br_a = None
        self._dock_bg_comp = None
        self._dock_full_comp = None
        self._dock_fade_photos.clear()
        self._dm_to = {}



class JPDApp:
    def __init__(self, root: tk.Tk, *, ipc_port: Optional[int] = None):
        self.root = root
        self.root.title(tr("app_name"))
        self.root.configure(bg=THEME["bg_dark"])

        # Clamp initial main window size, minsize, and position to active monitor work area (DPI-aware)
        from jpd_gui.dialog_widgets import get_monitor_work_area, get_window_frame_chrome

        work_x, work_y, work_w, work_h = get_monitor_work_area(self.root)
        nc_w, nc_h = get_window_frame_chrome(self.root)
        avail_w = max(320, work_w - nc_w - 16)
        avail_h = max(240, work_h - nc_h - 16)
        init_w = min(1040, avail_w)
        init_h = min(620, avail_h)
        min_w = min(840, avail_w)
        min_h = min(500, avail_h)
        pos_x = max(work_x + 4, min(work_x + (work_w - (init_w + nc_w)) // 2, work_x + work_w - (init_w + nc_w) - 4))
        pos_y = max(work_y + 4, min(work_y + (work_h - (init_h + nc_h)) // 2, work_y + work_h - (init_h + nc_h) - 4))
        self.root.geometry(f"{init_w}x{init_h}+{pos_x}+{pos_y}")
        self.root.minsize(min_w, min_h)

        # Ensure scaling matches monitor DPI and DWM dark titlebar stays active across lifecycle
        if sys.platform == "win32":
            try:
                import ctypes
                hwnd = self.root.winfo_id()
                if isinstance(hwnd, int) and hwnd > 0:
                    dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
                    if dpi > 0:
                        self.root.tk.call("tk", "scaling", dpi / 72.0)
            except Exception:
                pass
            bind_dark_titlebar_lifecycle(self.root)
            apply_dark_titlebar(self.root)

        apply_window_icon(self.root)

        self.engine = DownloadEngine()
        self.queue = DownloadQueue()
        self.settings = settings
        self._active_lang: str = self.settings.get_language()
        self._task_ctrl_lock = threading.RLock()
        self._task_gen: dict[str, int] = {}
        self._task_phases: dict[str, str] = {}
        self._reserved_slots: dict[str, int] = {}
        self._next_slot_token: int = 0
        self._waiting_slot_queue: list[str] = []
        self._manual_batch_queue = self._waiting_slot_queue
        self._manual_batch_max_concurrent_override: Optional[int] = None
        self._batch_total_count: int = 0
        self._batch_started_count: int = 0
        self._last_queue_save_ts: float = 0.0
        try:
            self.queue.load_from_file(self.settings.get_tasks_filepath())
        except Exception:
            pass
        try:
            search_dirs = [
                os.path.dirname(t.output_path)
                for t in self.queue.list_tasks()
                if getattr(t, "output_path", None)
            ]
            for t in self.queue.list_tasks():
                if getattr(t, "parts_dir", None):
                    search_dirs.append(os.path.dirname(os.path.abspath(t.parts_dir)))
            for cname in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
                search_dirs.append(self.settings.get_category_path(cname))
            if hasattr(self.settings, "get_temp_dir"):
                cur_td = self.settings.get_temp_dir()
                if cur_td:
                    search_dirs.append(cur_td)
            self.queue.cleanup_orphan_part_dirs(search_dirs)
        except Exception:
            pass
        self.active_threads: dict[str, threading.Thread] = {}
        self.stop_events: dict[str, threading.Event] = {}
        self.task_referers: dict[str, str] = {}
        self.task_headers: dict[str, dict] = {}
        self.task_speeds: dict[str, float] = {}
        self.last_bytes: dict[str, int] = {}
        self.last_time: dict[str, float] = {}
        self.speed_history: deque[float] = deque([0.0] * 60, maxlen=60)
        self._last_spark_sample_ts: float = 0.0
        self.progress_dialogs: dict[str, DownloadProgressDialog] = {}
        self._progress_flush_lock = threading.Lock()
        self._dirty_progress_snapshots: dict[str, tuple[DownloadProgressDialog, int, int, float, Optional[list[dict]]]] = {}
        self._progress_flush_timer_id: Optional[str] = None
        self._progress_flush_interval_ms: int = 240  # Single shared ~4.2 Hz refresh timer across all progress dialogs
        self.toolbar_buttons: list[tuple[Any, str]] = []
        self.secondary_buttons: list[Any] = []
        self.empty_state_frame: Optional[Any] = None
        self.active_category_filter = "all"
        self.sidebar_items: dict[str, Any] = {}
        self.btn_add: Optional[Any] = None
        self.btn_opts: Optional[Any] = None
        self.btn_toggle_pause_resume: Optional[Any] = None
        self.btn_delete: Optional[Any] = None
        self.btn_clean: Optional[Any] = None
        self.btn_start_all_queued: Optional[Any] = None
        self._start_all_full_label: str = ""
        self.details_panel: Optional[LiquidGlassDetailsPanel] = None
        self.lbl_page_title: Optional[Any] = None
        self.lbl_selection_count: Optional[Any] = None
        self.settings = settings
        self.tray_icon = None
        self._details_hold_table_during_slide: bool = True
        self._details_dismissed: bool = False
        self._details_dismissed_overlay: bool = False
        self._details_reopened_by_select_ts: float = 0.0
        self._details_reopened_by_select_sel: tuple[Any, ...] = ()
        self._details_last_sel_sig: tuple[Any, ...] = ()
        self._details_slide_gen: int = 0
        self._details_slide_after_id: Optional[str] = None
        self._details_slide_snap: dict[str, Any] = {"mode": "hidden", "sel_sig": ()}
        self._details_xfade_gen: int = 0
        self._details_xfade_after_id: Optional[str] = None
        self._details_xfade_target_snap: dict[str, Any] = {"mode": "hidden", "sel_sig": ()}
        self._details_xfade_swapped: bool = False
        self._complete_dialog: Optional[DownloadCompleteDialog] = None
        self._complete_queue: list[dict[str, Any]] = []
        self._complete_wait_after_id: Optional[str] = None
        self._options_dialog: Optional[OptionsDialog] = None
        self._shutting_down: bool = False
        self._main_cb_lock = threading.Lock()
        self._main_cb_queue: deque = deque(maxlen=1024)
        self._minimized_to_tray: bool = False
        self._blocking_modal_depth: int = 0

        # Start loopback server for Browser Extension communication (no silent port fallback!)
        if ipc_port is not None:
            configured_ipc_port = int(ipc_port)
        else:
            try:
                configured_ipc_port = int(os.environ.get("JPD_IPC_PORT") or 19900)
            except ValueError:
                configured_ipc_port = 19900
        self._ipc_port: int = configured_ipc_port
        self._ipc_bind_failed: bool = False
        self.server = LocalDownloadServer(
            host="127.0.0.1",
            port=configured_ipc_port,
            queue=self.queue,
            on_task_added=self._on_server_task_added,
        )
        try:
            self.server.start()
            if self.server.port:
                self._ipc_port = int(self.server.port)
        except OSError as e:
            self._ipc_bind_failed = True
            logger.error("Port %d is in use by another program (%s)", configured_ipc_port, e)

        def _stop_srv_on_root_destroy(event=None):
            if event is None or getattr(event, "widget", None) is self.root:
                if hasattr(self, "server") and self.server:
                    try:
                        self.server.stop()
                    except Exception:
                        pass

        try:
            self.root.bind("<Destroy>", _stop_srv_on_root_destroy, add="+")
        except Exception:
            pass

        self._tick_ui_id: Optional[str] = None
        self._last_search_query: str = ""
        self._setup_styles()
        self._build_menu()
        self._bind_keyboard_shortcuts()
        self._build_statusbar()
        self._build_main_content()
        self._sync_contextual_toolbar()

        self.root._window_resizing = False  # type: ignore[attr-defined]
        self._resize_settle_id: Optional[str] = None
        self._resize_watchdog_id: Optional[str] = None
        self._resize_poll_id: Optional[str] = None
        self._last_root_dims: Optional[tuple[int, int]] = None
        self._resize_overlay_armed: bool = False
        self._in_native_sizemove: bool = False
        self._native_exit_pending: bool = False
        self._drag_had_lbutton: bool = False
        self._last_configure_ts: float = 0.0
        self._wndproc_hwnd: int = 0
        self._orig_wndproc: Optional[int] = None
        self._wndproc_cb: Any = None
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self.root.bind("<Unmap>", self._on_root_unmap, add="+")
        self.root.bind("<Map>", self._on_root_map, add="+")
        self.root.bind("<Destroy>", self._on_root_destroy, add="+")
        _root_wref = weakref.ref(self.root)
        _tk_interp = self.root.tk
        _orig_root_destroy = self.root.destroy

        def _clean_root_destroy():
            try:
                _orig_root_destroy()
            finally:
                try:
                    for _aid in list(_tk_interp.call("after", "info")):
                        try:
                            _tk_interp.call("after", "cancel", _aid)
                        except Exception:
                            pass
                except Exception:
                    pass
                try:
                    for _cmd in list(_tk_interp.call("info", "commands")):
                        _cs = str(_cmd)
                        if _cs and _cs[0].isdigit():
                            try:
                                _tk_interp.deletecommand(_cs)
                            except Exception:
                                pass
                except Exception:
                    pass
                _r = _root_wref()
                if _r is not None:
                    _r.__dict__.pop("destroy", None)
                drain_deferred_tk_gc()

        self.root.destroy = _clean_root_destroy  # type: ignore[method-assign]
        self.root.after_idle(self._arm_resize_overlay)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Initialize System Tray Icon
        self._init_tray()

        is_autostart = "--autostart" in sys.argv
        is_incoming = "--url" in sys.argv
        if is_autostart or is_incoming or self.settings.get_start_minimized():
            self.root.withdraw()
            self.root.after(300, self._trim_memory_if_idle)
        else:
            self.root.deiconify()
            try:
                from jpd_gui.dialog_widgets import set_programmatic_focus

                set_programmatic_focus(self.root, self.tree.viewport)
            except Exception:
                pass

        # If launched with a download URL (from browser auto-launch or CLI)
        if is_incoming and not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                idx = sys.argv.index("--url")
                if idx + 1 < len(sys.argv):
                    u_val = validate_download_url(sys.argv[idx + 1])
                    t_val = ""
                    r_val = ""
                    if "--title" in sys.argv:
                        t_idx = sys.argv.index("--title")
                        if t_idx + 1 < len(sys.argv):
                            t_val = sys.argv[t_idx + 1]
                    if "--referer" in sys.argv:
                        r_idx = sys.argv.index("--referer")
                        if r_idx + 1 < len(sys.argv):
                            try:
                                r_val = validate_download_url(sys.argv[r_idx + 1])
                            except InvalidDownloadUrlError:
                                r_val = ""
                    # Keep main dashboard window silently in tray, only display the download info dialog!
                    self.root.withdraw()

                    def _trigger_incoming():
                        category = self._detect_category(u_val, t_val)
                        save_dir = self.settings.get_category_path(category)
                        clean_fname = self._get_clean_title_with_ext(u_val, t_val, category)
                        safe_out = resolve_safe_output_path(save_dir, clean_fname)
                        t_id = self.queue.add_task(url=u_val, output_path=safe_out)
                        self._on_server_task_added(
                            t_id,
                            {
                                "url": u_val,
                                "title": clean_fname if t_val else "",
                                "referer": r_val,
                                "from_protocol": "--from-protocol" in sys.argv,
                            },
                        )

                    self.root.after(30, _trigger_incoming)
            except Exception:
                pass

        # Start periodic UI update timer and ensure initial 230px sash
        self.root.after(30, self._apply_initial_sash)
        self.root.after_idle(lambda: warm_details_fonts(get_window_dpi(self.root)))
        self._schedule_tick_ui(300)

        # Background clipboard URL watcher (default OFF; records current Win32 sequence on enable so stale clipboard never pops)
        self._clipboard_after_id: Optional[str] = None
        self._clipboard_poll_interval_ms: int = 700
        self._last_clipboard_seq: int = self._get_clipboard_seq_safe()
        self._last_clipboard_text: str = ""
        self._last_clipboard_handled_url: str = ""
        self._pending_clipboard_url: Optional[str] = None
        self._clipboard_info_dialog: Optional[Any] = None
        if hasattr(self.settings, "get_monitor_clipboard") and self.settings.get_monitor_clipboard():
            self._start_clipboard_monitor()

    def _is_tk_clipboard_patched(self) -> bool:
        try:
            return "clipboard_get" in self.root.__dict__
        except Exception:
            return False

    def _get_clipboard_seq_safe(self) -> int:
        from jpd_core.clipboard import get_clipboard_sequence_number

        return get_clipboard_sequence_number()

    def _read_clipboard_text_safe(self) -> str:
        from jpd_core.clipboard import MAX_CLIPBOARD_CHARS, read_clipboard_unicode_text

        if self._is_tk_clipboard_patched():
            try:
                raw = self.root.clipboard_get()
                if not isinstance(raw, str) or len(raw) > MAX_CLIPBOARD_CHARS:
                    return ""
                return raw
            except Exception:
                return ""
        raw_w = read_clipboard_unicode_text(max_chars=MAX_CLIPBOARD_CHARS)
        return raw_w if isinstance(raw_w, str) else ""

    def _is_other_app_fullscreen_safe(self) -> bool:
        from jpd_core.clipboard import is_other_app_fullscreen

        return is_other_app_fullscreen()

    def _has_open_modal_for_clipboard(self) -> bool:
        if getattr(self, "_blocking_modal_depth", 0) > 0:
            return True
        for attr in ("_options_dialog", "_add_url_dialog", "_clipboard_info_dialog", "_last_download_info_dialog"):
            dlg = getattr(self, attr, None)
            if dlg is None:
                continue
            top = getattr(dlg, "top", None)
            if top is None:
                continue
            try:
                if top.winfo_exists():
                    return True
            except Exception:
                pass
        return False

    def _schedule_drain_pending_clipboard_url(self) -> None:
        if not getattr(self, "_pending_clipboard_url", None):
            return
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        try:
            if self.root.winfo_exists():
                self.root.after(30, self._drain_pending_clipboard_url)
        except Exception:
            pass

    def _drain_pending_clipboard_url(self) -> bool:
        pending = getattr(self, "_pending_clipboard_url", None)
        if not pending:
            return False
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            self._pending_clipboard_url = None
            return False
        if not self.settings.get_monitor_clipboard():
            self._pending_clipboard_url = None
            return False
        if self._has_open_modal_for_clipboard() or self._is_other_app_fullscreen_safe():
            return False
        self._pending_clipboard_url = None
        from jpd_core.clipboard import extract_clipboard_download_url

        clean_url = extract_clipboard_download_url(
            pending,
            file_types=self.settings.get_file_types(),
            exceptions=self.settings.get_exceptions(),
        )
        if not clean_url or clean_url == getattr(self, "_last_clipboard_handled_url", ""):
            return False
        self._last_clipboard_handled_url = clean_url
        self._show_download_info_for_url(
            clean_url,
            from_clipboard=True,
            input_guard_sec=0.50,
            steal_focus=False,
        )
        return True

    def _start_clipboard_monitor(self) -> None:
        self._stop_clipboard_monitor()
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        # Record current sequence number (and snapshot text if tk fallback is patched) so pre-existing clipboard never triggers
        self._last_clipboard_seq = self._get_clipboard_seq_safe()
        if self._is_tk_clipboard_patched():
            self._last_clipboard_text = self._read_clipboard_text_safe()
        else:
            self._last_clipboard_text = ""
        self._pending_clipboard_url = None
        try:
            if self.root.winfo_exists():
                self._clipboard_after_id = self.root.after(
                    max(50, int(getattr(self, "_clipboard_poll_interval_ms", 700) or 700)),
                    self._poll_clipboard_tick,
                )
        except Exception:
            self._clipboard_after_id = None

    def _stop_clipboard_monitor(self) -> None:
        aid = getattr(self, "_clipboard_after_id", None)
        if aid is not None:
            try:
                self.root.after_cancel(aid)
            except Exception:
                pass
            self._clipboard_after_id = None
        self._pending_clipboard_url = None

    def _is_clipboard_url_downloadable(self, url: str) -> bool:
        from jpd_core.clipboard import extract_clipboard_download_url

        return (
            extract_clipboard_download_url(
                url,
                file_types=self.settings.get_file_types(),
                exceptions=self.settings.get_exceptions(),
            )
            is not None
        )

    def _poll_clipboard_once(self) -> bool:
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return False
        if not self.settings.get_monitor_clipboard():
            return False

        from jpd_core.clipboard import extract_clipboard_download_url, is_internal_clipboard_copy

        tk_patched = self._is_tk_clipboard_patched()
        cur_seq = self._get_clipboard_seq_safe()

        if not tk_patched:
            if cur_seq == getattr(self, "_last_clipboard_seq", 0):
                # Clipboard unchanged (~1 us check) -> just drain any queued URL if modal closed
                return self._drain_pending_clipboard_url()
            self._last_clipboard_seq = cur_seq
            raw_clip = self._read_clipboard_text_safe()
        else:
            raw_clip = self._read_clipboard_text_safe()
            if not raw_clip or raw_clip == getattr(self, "_last_clipboard_text", ""):
                return self._drain_pending_clipboard_url()
            self._last_clipboard_text = raw_clip

        if not raw_clip:
            return self._drain_pending_clipboard_url()

        if is_internal_clipboard_copy(raw_clip, seq=cur_seq):
            return False

        clean_url = extract_clipboard_download_url(
            raw_clip,
            file_types=self.settings.get_file_types(),
            exceptions=self.settings.get_exceptions(),
        )
        if not clean_url:
            return self._drain_pending_clipboard_url()

        # Debounce / dedup same URL so repeated copies or closing the dialog never re-triggers
        if clean_url == getattr(self, "_last_clipboard_handled_url", ""):
            return False

        if self._has_open_modal_for_clipboard():
            # Queue at most 1 latest URL; show automatically as soon as the open modal closes
            self._pending_clipboard_url = clean_url
            return False

        if self._is_other_app_fullscreen_safe():
            return False

        self._last_clipboard_handled_url = clean_url
        self._show_download_info_for_url(
            clean_url,
            from_clipboard=True,
            input_guard_sec=0.50,
            steal_focus=False,
        )
        return True

    def _poll_clipboard_tick(self) -> None:
        self._clipboard_after_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        if not self.settings.get_monitor_clipboard():
            return
        try:
            self._poll_clipboard_once()
        except Exception:
            pass
        try:
            if (
                not getattr(self, "_shutting_down", False)
                and not getattr(self, "_is_destroyed", False)
                and self.root.winfo_exists()
                and self.settings.get_monitor_clipboard()
            ):
                self._clipboard_after_id = self.root.after(
                    max(50, int(getattr(self, "_clipboard_poll_interval_ms", 700) or 700)),
                    self._poll_clipboard_tick,
                )
        except Exception:
            self._clipboard_after_id = None

    def _schedule_tick_ui(self, delay_ms: int = 1000):
        tid_ev = getattr(self, "_tick_ui_id", None)
        if tid_ev is not None:
            try:
                self.root.after_cancel(tid_ev)
            except Exception:
                pass
            self._tick_ui_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        try:
            if self.root.winfo_exists():
                self._tick_ui_id = self.root.after(delay_ms, self._tick_ui)
        except Exception:
            self._tick_ui_id = None

    def _apply_initial_sash(self):
        try:
            target = SIDEBAR_WIDTH_COMPACT if getattr(self, "sidebar_compact", False) else SIDEBAR_WIDTH_EXPANDED
            self.paned.paneconfig(self.sidebar_frame, minsize=target)
            self.paned.sash_place(0, target, 0)
            self.sidebar_frame.configure(width=target)
            self._adapt_window_density(self.root.winfo_height())
        except Exception:
            pass

    def _detect_category(self, url: str, title: str) -> str:
        return detect_download_category(url, title)

    def _get_clean_title_with_ext(self, url: str, title: str, category: str) -> str:
        return sanitize_client_filename(title, url=url, category=category)

    def _get_connection_preset(self) -> tuple[tuple[float, float], int, float]:
        from jpd_core.engine import get_connection_preset

        ct = self.settings.get_connection_type() if hasattr(self.settings, "get_connection_type") else "high"
        return get_connection_preset(ct)

    def _check_file_security(self, filename: str, *, raw_filename: Optional[str] = None) -> tuple[bool, str]:
        """Evaluates two-tier file security warnings using single-source `jpd_core.security`."""
        is_susp, reason_code, params = evaluate_filename_security(filename, raw_filename=raw_filename)
        tier = get_filename_warning_tier(filename, raw_filename=raw_filename)
        if not is_susp or tier == "none":
            return False, ""
        if tier == "info":
            return True, tr("sec_warn_info_program")
        if reason_code == "double_ext":
            return True, tr("sec_warn_double_ext", **params)
        if reason_code == "obfuscated_chars":
            return True, tr("sec_warn_obfuscated_chars")
        if reason_code == "trailing_dot_space":
            return True, tr("sec_warn_trailing_dot_space")
        return True, tr("sec_warn_risky_ext", **params)

    def _on_server_task_added(self, task_id: str, payload: dict):
        try:
            url = validate_download_url(payload.get("url", ""))
        except InvalidDownloadUrlError:
            self.queue.delete_task(task_id)
            return

        parts = int(payload.get("parts", settings.get_max_connections()))
        title = payload.get("title", "")
        referer = payload.get("referer", "")
        is_excluded_site = self.settings.is_url_excluded(url, referer)
        auto_start = (
            False
            if (payload.get("from_protocol") or is_excluded_site)
            else bool(payload.get("auto_start", False))
        )
        cookie = payload.get("cookie", "")
        user_agent = payload.get("user_agent", "")

        req_headers = {}
        if referer:
            req_headers["Referer"] = referer
            self.task_referers[task_id] = referer
        if cookie:
            req_headers["Cookie"] = cookie
        if user_agent:
            req_headers["User-Agent"] = user_agent
        if req_headers:
            self.task_headers[task_id] = req_headers

        def handle_incoming():
            task = self.queue.get_task(task_id)
            if not task:
                return

            incoming_title = title
            # Clean up browser notification count prefixes and generic tab slogans (e.g. "(8) Watch trending videos...")
            if any(d in url for d in ["tiktok.com", "youtube.com"]):
                import re
                clean_t = re.sub(r"^\(\d+\)\s*", "", incoming_title).strip()
                if not clean_t or any(x in clean_t.lower() for x in ["watch trending", "tiktok", "youtube"]):
                    m = re.search(r"/video/(\d+)", url)
                    if m:
                        incoming_title = f"TikTok_Video_{m.group(1)}"
                    elif "/shorts/" in url:
                        m_short = re.search(r"/shorts/([a-zA-Z0-9_-]+)", url)
                        if m_short:
                            incoming_title = f"YouTube_Shorts_{m_short.group(1)}"
                else:
                    incoming_title = clean_t

            raw_cat = payload.get("category")
            if raw_cat is not None and str(raw_cat).strip() != "":
                category = validate_client_category(raw_cat, default="Umum")
            else:
                category = self._detect_category(url, incoming_title)
            clean_title = self._get_clean_title_with_ext(url, incoming_title, category)
            remembered_dir = settings.get_category_path(category)
            try:
                task.output_path = resolve_safe_output_path(remembered_dir, clean_title)
            except UnsafePathError:
                self.queue.delete_task(task_id)
                return

            # Check two-tier file safety (preserving raw_title for RTLO/trailing-dot obfuscation detection)
            raw_title_hint = str(payload.get("raw_title") or incoming_title or "")
            is_suspicious, sec_warning = self._check_file_security(clean_title, raw_filename=raw_title_hint)
            sec_tier = get_filename_warning_tier(clean_title, raw_filename=raw_title_hint)
            payload_tier = str(payload.get("security_tier") or "").strip().lower()
            if payload_tier == "hard" and sec_tier != "hard":
                sec_tier = "hard"
                is_suspicious = True
                sec_warning = payload.get("security_warning") or sec_warning
            elif payload.get("is_suspicious") and sec_tier == "none":
                sec_tier = "info" if payload_tier == "info" else "hard"
                is_suspicious = True
                sec_warning = payload.get("security_warning") or sec_warning

            # If fileSize is already known from browser payload, use it directly (PREVENTS BURNING ONE-TIME TOKENS!)
            payload_size = int(payload.get("file_size", 0))
            is_stream_url = any(d in url for d in ["youtube.com", "youtu.be", "tiktok.com", "vimeo.com"])
            probed_size = payload_size if payload_size > 0 else 0

            if probed_size > 0:
                task.total_bytes = probed_size

            def on_dialog_action(action: DialogAction, final_url: str, final_path: str, chosen_parts: int):
                task.url = final_url
                task.output_path = final_path
                if action == DialogAction.START:
                    prog_dlg = self.show_progress_for_task(task_id, override_parts=chosen_parts)
                    tok_inc = self._reserve_single_slot(task_id)
                    self._run_task_thread(task_id, parts=chosen_parts, progress_dlg=prog_dlg, _pre_reserved_token=tok_inc)
                elif action == DialogAction.LATER:
                    task.status = TaskStatus.QUEUED
                    self._persist_queue(force=True)
                    self._notify_task_state_changed()
                elif action == DialogAction.CANCEL:
                    self.delete_task_by_id(task_id)

            dlg = DownloadInfoDialog(
                parent=self.root,
                url=url,
                title=clean_title,
                probed_size=probed_size,
                category=category,
                on_action=on_dialog_action,
                is_suspicious=is_suspicious,
                security_warning=sec_warning,
                security_severity=sec_tier,
                raw_filename=raw_title_hint,
                is_probing=probed_size <= 0,
            )
            self._last_download_info_dialog = dlg

            force_probe = os.environ.get("JPD_FORCE_DIALOG_PROBE") == "1"
            if probed_size <= 0 and (force_probe or not os.environ.get("PYTEST_CURRENT_TEST")):
                def probe_incoming_worker():
                    pinfo: dict = {}
                    if is_stream_url:
                        try:
                            import yt_dlp
                            headers = {
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
                                "Referer": "https://www.tiktok.com/" if ("tiktok.com" in url or "tiktok.com" in referer) else "https://www.google.com/",
                            }
                            ydl_opts = {
                                "quiet": True,
                                "skip_download": True,
                                "no_warnings": True,
                                "http_headers": headers,
                            }
                            with yt_dlp.YoutubeDL(ydl_opts) as ydl:  # type: ignore[arg-type]
                                info = ydl.extract_info(url, download=False)
                                sz = info.get("filesize") or info.get("filesize_approx") or 0
                                if not sz and "formats" in info and info["formats"]:
                                    for fmt in reversed(info["formats"]):
                                        if fmt.get("filesize"):
                                            sz = fmt["filesize"]
                                            break
                                if sz > 0:
                                    pinfo = {"ok": True, "content_length": int(sz), "accept_ranges": True, "probed_at": time.time()}
                        except Exception:
                            pass
                    else:
                        try:
                            _p_to, _p_ret, _p_bo = self._get_connection_preset()
                            pinfo = self.engine.probe_info(
                                url,
                                headers=req_headers,
                                timeout=_p_to,
                                max_retries=_p_ret,
                                backoff_factor=_p_bo,
                            )
                        except Exception:
                            pinfo = {}

                    if pinfo:
                        self._apply_probe_info_to_task(task_id, pinfo)
                        def apply_size(meta=dict(pinfo)):
                            try:
                                if dlg and hasattr(dlg, "top") and dlg.top.winfo_exists():
                                    dlg.update_probed_info(meta)
                            except Exception:
                                pass
                        self._post_to_main(apply_size)

                threading.Thread(target=probe_incoming_worker, daemon=True).start()

        self._post_to_main(lambda: self.root.after(50, handle_incoming))

    def _build_tray_menu(self):
        try:
            import pystray
            self.tray_menu_items = [
                pystray.MenuItem(tr("tray_open"), self.restore_from_tray, default=True),
                pystray.MenuItem(tr("tray_add_url"), lambda icon, item: self.root.after(0, self.open_add_url_dialog)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(tr("tray_resume_all"), lambda icon, item: self.root.after(0, self.resume_all)),
                pystray.MenuItem(tr("tray_pause_all"), lambda icon, item: self.root.after(0, self.pause_all)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(tr("tray_options"), lambda icon, item: self.root.after(0, self.open_options_dialog)),
                pystray.MenuItem(tr("tray_exit"), lambda icon, item: self.root.after(0, self.quit_app)),
            ]
            return pystray.Menu(*self.tray_menu_items)
        except Exception:
            return None

    def _init_tray(self):
        """Initializes system tray icon in a background daemon thread."""
        self._build_tray_menu()
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return
        try:
            import pystray
            from PIL import Image

            png_p = get_app_png_path() or os.path.abspath("icon.png")
            if os.path.exists(png_p):
                with Image.open(png_p) as _tray_im:
                    tray_img = _tray_im.resize((32, 32))
            else:
                tray_img = Image.new("RGBA", (32, 32), color=THEME["accent_primary"])

            tray_menu = self._build_tray_menu()

            self.tray_icon = pystray.Icon(
                "JustPressDownload",
                tray_img,
                "Just Press Download",
                tray_menu,
            )
            th = threading.Thread(target=self.tray_icon.run, daemon=True)
            th.start()
        except Exception:
            self.tray_icon = None

    def restore_from_tray(self, icon=None, item=None):
        """Restores and brings main window to front."""
        def _restore():
            drain_deferred_tk_gc()
            try:
                self._minimized_to_tray = False
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
                self.root.state("normal")
                self._finish_window_resize(force_redraw=True)
                apply_dark_titlebar(self.root)
                _apply_win32_native_icon(self.root)
                self.root.after(25, lambda: apply_dark_titlebar(self.root))
                self._sync_contextual_toolbar()
                self._schedule_tick_ui(10)
                dlg = self._complete_dialog
                if dlg is not None and hasattr(dlg, "top") and dlg.top.winfo_exists():
                    try:
                        if dlg.top.state() != "iconic":
                            dlg.top.lift()
                    except Exception:
                        pass
                self._pump_complete_queue()
            except Exception:
                pass
        self.root.after(0, _restore)

    def minimize_to_tray(self):
        """Minimizes main window to system tray and reclaims unused working set memory."""
        try:
            self._minimized_to_tray = True
            self._cancel_resize_settle()
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and ov_res.active:
                ov_res.finish(restore_ui=False, resume_shimmer=False)
            if hasattr(self, "_cancel_details_animations"):
                self._cancel_details_animations(commit=True)
            try:
                self.root._window_resizing = False  # type: ignore[attr-defined]
            except Exception:
                pass
            if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                self.tree.set_resizing(False, resume_shimmer=False)
            # Keep an already-open DownloadCompleteDialog visible independently instead of hiding with owner
            dlg = self._complete_dialog
            if dlg is not None and hasattr(dlg, "top") and dlg.top.winfo_exists():
                try:
                    dlg.top.transient("")
                    dlg.top.deiconify()
                    dlg.top.lift()
                    apply_dark_titlebar(dlg.top)
                except Exception:
                    pass
            self.root.withdraw()
            drain_deferred_tk_gc()
            if hasattr(self, "tray_icon") and self.tray_icon and hasattr(self.tray_icon, "notify"):
                try:
                    self.tray_icon.notify(tr("tray_notify_minimized"), "Just Press Download")
                except Exception:
                    pass
            self.root.after(150, self._trim_memory_if_idle)
        except Exception:
            pass

    def _trim_memory_if_idle(self):
        """Releases cyclic Python objects via GC when in tray or idle."""
        try:
            if hasattr(self, "queue"):
                active = any(
                    t.status in (TaskStatus.DOWNLOADING, TaskStatus.QUEUED)
                    for t in self.queue.list_tasks()
                )
                if active:
                    return

            import gc
            gc.collect()
            drain_deferred_tk_gc()
        except Exception:
            pass

    def _on_progress_dialog_closed(self, task_id: str) -> None:
        """Removes a closed progress dialog from tracking without disturbing the download task."""
        pd = self.progress_dialogs.get(task_id)
        if pd is not None:
            try:
                exists = bool(pd.top.winfo_exists())
            except Exception:
                exists = False
            if not exists or getattr(pd, "_closed", False):
                self.progress_dialogs.pop(task_id, None)

    def _cleanup_task_tracking(self, task_id: str, *, keep_progress_dialog: bool = False):
        """Frees tracking dictionary references and closed dialogs for completed/cancelled tasks."""
        self.active_threads.pop(task_id, None)
        self.stop_events.pop(task_id, None)
        self.task_speeds.pop(task_id, None)
        self.last_bytes.pop(task_id, None)
        self.last_time.pop(task_id, None)
        self.task_headers.pop(task_id, None)
        self.task_referers.pop(task_id, None)
        if not keep_progress_dialog and task_id in self.progress_dialogs:
            try:
                self.progress_dialogs[task_id].close()
            except Exception:
                pass
            self.progress_dialogs.pop(task_id, None)

    def quit_app(self):
        """Full exit: stops background services, tray icon, and destroys root window."""
        self._shutting_down = True
        self._flush_main_callbacks_on_shutdown()
        drain_deferred_tk_gc()
        if hasattr(self, "_cancel_details_animations"):
            self._cancel_details_animations(commit=False)
        tid_ev = getattr(self, "_tick_ui_id", None)
        if tid_ev is not None:
            try:
                self.root.after_cancel(tid_ev)
            except Exception:
                pass
            self._tick_ui_id = None
        p_flush = getattr(self, "_progress_flush_timer_id", None)
        if p_flush is not None:
            try:
                self.root.after_cancel(p_flush)
            except Exception:
                pass
            self._progress_flush_timer_id = None
        if hasattr(self, "_dirty_progress_snapshots"):
            with self._progress_flush_lock:
                self._dirty_progress_snapshots.clear()
        c_wait = getattr(self, "_complete_wait_after_id", None)
        if c_wait is not None:
            try:
                self.root.after_cancel(c_wait)
            except Exception:
                pass
            self._complete_wait_after_id = None
        self._complete_queue.clear()
        if getattr(self, "_complete_dialog", None) is not None:
            try:
                self._complete_dialog.close()
            except Exception:
                pass
            self._complete_dialog = None
        # Stop all running tasks cleanly and wait briefly for chunk flush+fsync before persisting queue
        for event in list(self.stop_events.values()):
            try:
                event.set()
            except Exception:
                pass
        for th in list(self.active_threads.values()):
            try:
                if th is not None and th.is_alive() and th is not threading.current_thread():
                    th.join(timeout=2.0)
            except Exception:
                pass

        # Save persistent task queue
        try:
            self.queue.save_to_file(self.settings.get_tasks_filepath())
        except Exception:
            pass

        if hasattr(self, "tray_icon") and self.tray_icon:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
        if hasattr(self, "server") and self.server:
            try:
                self.server.stop()
            except Exception:
                pass
        self._close_resume_notice_popup()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_close(self):
        try:
            cur_grab = self.root.grab_current()
            if cur_grab is not None and cur_grab.winfo_exists():
                grab_top = cur_grab.winfo_toplevel()
                if grab_top is not self.root and grab_top.winfo_exists():
                    prev_focus = self.root.focus_get()
                    grab_top.deiconify()
                    grab_top.lift()
                    if prev_focus is not None and prev_focus.winfo_exists() and prev_focus.winfo_toplevel() is grab_top:
                        prev_focus.focus_set()
                    else:
                        grab_top.focus_force()
                    return
        except Exception:
            pass
        if self.settings.get_close_to_tray():
            self.minimize_to_tray()
        else:
            self.quit_app()

    def _setup_styles(self):
        setup_global_ttk_theme()

    def _build_menu(self):
        existing_menu = getattr(self, "menubar", None)
        if existing_menu is not None and existing_menu.winfo_exists():
            for child in list(existing_menu.winfo_children()):
                try:
                    child.destroy()
                except Exception:
                    pass
            try:
                existing_menu.delete(0, "end")
            except Exception:
                pass
            self.menubar = existing_menu
        else:
            self.menubar = tk.Menu(self.root, bg=THEME["surface"], fg=THEME["text_primary"], activebackground=THEME["accent_primary"], activeforeground=THEME["accent_fg"], bd=0)

        # 1. Menu Tugas (Tasks)
        tasks_menu = tk.Menu(self.menubar, tearoff=0)
        tasks_menu.add_command(label=tr("menu_add_url"), accelerator="Ctrl+N", command=self.open_add_url_dialog)
        tasks_menu.add_separator()
        tasks_menu.add_command(label=tr("menu_export"), command=self.export_to_text_file)
        tasks_menu.add_command(label=tr("menu_import"), command=self.import_from_text_file)
        tasks_menu.add_separator()
        tasks_menu.add_command(label=tr("menu_exit"), accelerator="Alt+F4", command=self.quit_app)
        self.menubar.add_cascade(label=tr("menu_tasks"), menu=tasks_menu)

        # 2. Menu Berkas (File)
        file_menu = tk.Menu(self.menubar, tearoff=0)
        file_menu.add_command(label=tr("menu_pause"), command=self.pause_selected)
        file_menu.add_command(label=tr("menu_resume"), command=self.resume_selected)
        file_menu.add_command(label=tr("menu_delete"), accelerator="Del", command=self.delete_selected)
        file_menu.add_separator()
        file_menu.add_command(label=tr("menu_open_file"), command=self.open_selected_file)
        file_menu.add_command(label=tr("menu_open_folder"), command=self.open_selected_folder)
        self.menubar.add_cascade(label=tr("menu_file"), menu=file_menu)

        # 3. Menu Unduh (Downloads)
        downloads_menu = tk.Menu(self.menubar, tearoff=0)
        downloads_menu.add_command(label=tr("menu_start_all_queued"), command=self.start_all_queued)
        downloads_menu.add_command(label=tr("menu_pause_all"), command=self.pause_all)
        downloads_menu.add_command(label=tr("menu_resume_all"), command=self.resume_all)
        downloads_menu.add_command(label=tr("menu_stop_all"), command=self.stop_all)
        downloads_menu.add_command(label=tr("menu_delete_completed"), command=self.delete_completed)
        downloads_menu.add_separator()
        downloads_menu.add_command(label=tr("menu_options"), accelerator="Ctrl+,", command=self.open_options_dialog)
        self.menubar.add_cascade(label=tr("menu_downloads"), menu=downloads_menu)

        # 4. Menu Lihat (View)
        view_menu = tk.Menu(self.menubar, tearoff=0)
        view_menu.add_command(label=tr("menu_toggle_sidebar"), command=self.toggle_sidebar)
        
        arrange_menu = tk.Menu(view_menu, tearoff=0)
        arrange_menu.add_command(label=tr("sort_name"), command=lambda: self.sort_by_column("name"))
        arrange_menu.add_command(label=tr("sort_size"), command=lambda: self.sort_by_column("size"))
        arrange_menu.add_command(label=tr("sort_status"), command=lambda: self.sort_by_column("status"))
        arrange_menu.add_command(label=tr("sort_speed"), command=lambda: self.sort_by_column("speed"))
        view_menu.add_cascade(label=tr("menu_arrange"), menu=arrange_menu)

        view_menu.add_separator()
        lang_menu = tk.Menu(view_menu, tearoff=0)
        is_id = self.settings.get_language() == "id"
        lang_menu.add_command(
            label="✔ Bahasa Indonesia" if is_id else "  Bahasa Indonesia",
            command=lambda: self.set_language("id"),
        )
        lang_menu.add_command(
            label="✔ English" if not is_id else "  English",
            command=lambda: self.set_language("en"),
        )
        view_menu.add_cascade(label=tr("menu_language"), menu=lang_menu)

        self.menubar.add_cascade(label=tr("menu_view"), menu=view_menu)

        # 5. Menu Bantuan (Help)
        help_menu = tk.Menu(self.menubar, tearoff=0)
        help_menu.add_command(label=tr("menu_tip"), command=self.show_tip_of_the_day)
        help_menu.add_command(label=tr("menu_updates"), command=self.check_for_updates)
        help_menu.add_separator()
        help_menu.add_command(label=tr("menu_about"), command=self.show_about)
        self.menubar.add_cascade(label=tr("menu_help"), menu=help_menu)

        # In automated tests or if classic menubar explicitly enabled, attach to root.
        # In modern GUI mode, avoid the stark white Win32 classic menu strip so the interface
        # renders a seamless, immersive Apple Liquid Glass aesthetic.
        if os.environ.get("PYTEST_CURRENT_TEST") or self.settings.data.get("classic_menubar", False):
            if str(self.root.cget("menu")) != str(self.menubar):
                self.root.config(menu=self.menubar)
        else:
            try:
                if str(self.root.cget("menu")) != "":
                    self.root["menu"] = ""
            except Exception:
                pass

        # Legacy menu sync preserves clean state without re-binding global shortcuts repeatedly
        return

    def _is_text_input_focused(self, event=None) -> bool:
        try:
            if event is not None and event.widget is not None:
                if event.widget.winfo_toplevel() is not self.root:
                    return True
            focus_w = self.root.focus_get()
            if focus_w is not None and isinstance(focus_w, (tk.Entry, ttk.Entry, tk.Text)):
                return True
        except Exception:
            pass
        return False

    def _on_shortcut_delete(self, event=None):
        if self._is_text_input_focused(event):
            return None
        self.delete_selected(confirm=True)
        return "break"

    def _on_shortcut_escape(self, event=None):
        try:
            if event is not None and event.widget is not None:
                if event.widget.winfo_toplevel() is not self.root:
                    return None
        except Exception:
            pass
        try:
            focus_w = self.root.focus_get()
            if focus_w is self.search_entry:
                if self.search_entry_capsule.get().strip():
                    self.search_entry_capsule.clear()
                    return "break"
                self.tree.viewport.focus_set()
                return "break"
        except Exception:
            pass
        if self.tree.selection():
            self.tree.selection_clear()
            self._sync_contextual_toolbar()
        return "break"

    def _on_shortcut_select_all(self, event=None):
        if self._is_text_input_focused(event):
            return None
        self.tree.select_all()
        return "break"

    def _on_shortcut_space(self, event=None):
        if self._is_text_input_focused(event):
            return None
        try:
            focus_w = self.root.focus_get()
            if focus_w is not None and type(focus_w).__name__ in (
                "RoundedButton",
                "GlassButtonCanvas",
                "SidebarNavItem",
                "LiquidGlassDetailsPanel",
                "ModernSwitch",
                "SegmentedControl",
            ):
                return None
        except Exception:
            pass
        if self.tree.selection():
            self._on_details_primary_action()
            return "break"
        return None

    def _on_shortcut_return(self, event=None):
        if self._is_text_input_focused(event):
            return None
        try:
            focus_w = self.root.focus_get()
            if focus_w is not None and type(focus_w).__name__ in (
                "RoundedButton",
                "GlassButtonCanvas",
                "SidebarNavItem",
                "LiquidGlassDetailsPanel",
            ):
                return None
        except Exception:
            pass
        if self.tree.selection():
            self.on_double_click_item(event)
            return "break"
        return None

    def _bind_keyboard_shortcuts(self):
        try:
            setattr(self.root, "_focus_visible_keyboard", False)
        except Exception:
            pass

        def _on_root_key_nav(ev=None):
            try:
                if ev is not None and getattr(ev, "widget", None) is not None:
                    if ev.widget.winfo_toplevel() is not self.root:
                        return
            except Exception:
                pass
            mark_focus_visible(self.root, True)
            try:
                self.root.after_idle(lambda: mark_focus_visible(self.root, True))
            except Exception:
                pass

        def _on_root_pointer_nav(ev=None):
            try:
                if ev is not None and getattr(ev, "widget", None) is not None:
                    if ev.widget.winfo_toplevel() is not self.root:
                        return
            except Exception:
                pass
            mark_focus_visible(self.root, False)

        for seq in ("<KeyPress-Tab>", "<Shift-Tab>", "<ISO_Left_Tab>"):
            try:
                self.root.bind(seq, _on_root_key_nav, add="+")
            except Exception:
                pass
        self.root.bind("<ButtonPress>", _on_root_pointer_nav, add="+")
        self.root.bind("<Control-n>", lambda _e: self.open_add_url_dialog())
        self.root.bind("<Control-N>", lambda _e: self.open_add_url_dialog())
        self.root.bind("<Control-comma>", lambda _e: (self.open_options_dialog(), "break")[1])
        self.root.bind("<Delete>", self._on_shortcut_delete)
        self.root.bind("<Escape>", self._on_shortcut_escape)
        self.root.bind("<Control-a>", self._on_shortcut_select_all)
        self.root.bind("<Control-A>", self._on_shortcut_select_all)
        self.root.bind("<Return>", self._on_shortcut_return)
        self.root.bind("<space>", self._on_shortcut_space)

    def _build_context_menu(self):
        if hasattr(self, "context_menu") and self.context_menu:
            try:
                self.context_menu.destroy()
            except Exception:
                pass
        self.context_menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["text_primary"],
            activebackground=THEME["accent_primary"],
            activeforeground=THEME["accent_fg"],
            bd=1,
            relief=tk.SOLID,
        )
        self.context_menu.add_command(label=tr("ctx_resume"), command=self.resume_selected)
        self.context_menu.add_command(label=tr("ctx_pause"), command=self.pause_selected)
        self.context_menu.add_separator()
        self.context_menu.add_command(label=tr("ctx_open_file"), command=self.open_selected_file)
        self.context_menu.add_command(label=tr("ctx_open_folder"), command=self.open_selected_folder)
        self.context_menu.add_command(label=tr("ctx_copy_url"), command=self.copy_selected_url)
        self.context_menu.add_command(label=tr("ctx_show_progress"), command=self.show_progress_selected)
        self._ctx_show_progress_idx = 6
        self.context_menu.add_separator()
        self.context_menu.add_command(label=tr("ctx_delete_list"), command=self.delete_selected)
        self.context_menu.add_command(label=tr("ctx_delete_file"), command=self.delete_selected_file_from_disk)

    def _sync_context_menu_for_selection(self):
        if not hasattr(self, "context_menu") or not self.context_menu:
            return
        tids = self._get_selected_task_ids()
        tasks = [self.queue.get_task(tid) for tid in tids]
        valid = [t for t in tasks if t is not None]
        has_dl = any(t.status == TaskStatus.DOWNLOADING for t in valid)
        has_queued = any(t.status == TaskStatus.QUEUED for t in valid)
        has_resumable = any(t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED) for t in valid)
        try:
            if has_queued and not has_dl:
                self.context_menu.entryconfig(0, label=tr("ctx_start"), command=self.start_selected, state=tk.NORMAL)
            elif has_resumable and not has_dl:
                self.context_menu.entryconfig(0, label=tr("ctx_resume"), command=self.resume_selected, state=tk.NORMAL)
            else:
                self.context_menu.entryconfig(0, label=tr("ctx_resume"), command=self.resume_selected, state=tk.DISABLED)
            self.context_menu.entryconfig(1, label=tr("ctx_pause"), state=tk.NORMAL if has_dl else tk.DISABLED)
            sp_idx = getattr(self, "_ctx_show_progress_idx", None)
            if sp_idx is not None:
                self.context_menu.entryconfig(
                    sp_idx,
                    label=tr("ctx_show_progress"),
                    state=tk.NORMAL if len(valid) == 1 else tk.DISABLED,
                )
        except Exception:
            pass

    def _build_main_content(self):
        self.paned = ModernMainPaned(self.root, bg=THEME["bg_dark"])
        self.paned.pack(fill=tk.BOTH, expand=True, padx=16, pady=(16, 12))
        self._transition_overlay = _SidebarTransitionOverlay(self)
        self._resize_overlay = _WindowResizeOverlay(self)
        self._details_overlay = _DetailsTransitionOverlay(self)
        self.paned._on_container_resize = self._on_paned_container_resize

        # Left Sidebar: Floating Liquid Glass Navigation Rail (232 px)
        self.sidebar_frame = SidebarGlassContainer(
            self.paned.container,
            width=SIDEBAR_WIDTH_EXPANDED,
            r=RADIUS_PANEL,
        )
        self.sidebar_visible = True
        self.sidebar_compact = False
        self._sidebar_compact_rows = False
        sidebar_inner = self.sidebar_frame.inner_frame
        self.sidebar_frame.bind("<Configure>", lambda e: self._adapt_sidebar_density(e.height), add="+")

        # Bottom Container holding open storage block & compact folder button
        self.sidebar_bottom = tk.Canvas(sidebar_inner, bg=THEME["tree_bg"], highlightthickness=0, bd=0, height=82)
        self.sidebar_bottom.pack_propagate(False)
        self.sidebar_bottom.pack(side=tk.BOTTOM, fill=tk.X, pady=0)
        self.sidebar_bottom.bind(
            "<Configure>",
            lambda e: self._on_sidebar_bottom_configure(e.width, e.height),
            add="+",
        )

        # Compact Folder Button (for compact 56px mode; unmapped while expanded -> takefocus=False)
        self.btn_compact_folder = GlassButtonCanvas(
            self.sidebar_bottom,
            text="",
            command=self.open_selected_folder,
            width=34,
            height=34,
            radius=9,
            font=(FONT_DISPLAY, 11),
            tooltip=tr("tip_folder"),
            icon="folder",
            takefocus=False,
        )

        # Storage footer block (for expanded 232px mode)
        self.storage_card = TactileStorageCard(self.sidebar_bottom, on_open_folder=self.open_selected_folder, r=RADIUS_SM)
        self.storage_card.place(x=0, y=0, width=216, height=82)
        tk.Misc.lift(self.storage_card)

        # Slim top sidebar header displaying LIBRARY section title + discreet collapse button
        self.sidebar_header = tk.Canvas(sidebar_inner, bg=THEME["tree_bg"], highlightthickness=0, bd=0, height=26)
        self.sidebar_header.pack_propagate(False)
        self.sidebar_header.pack(side=tk.TOP, fill=tk.X, pady=0)
        self.sidebar_header.bind(
            "<Configure>",
            lambda e: self._on_sidebar_header_configure(e.width),
            add="+",
        )

        nav_title_id = self.sidebar_header.create_text(
            12,
            13,
            text=tr("sec_library"),
            fill=THEME["text_tertiary"],
            font=(FONT_DISPLAY, 7, "bold"),
            anchor=tk.W,
        )
        self.lbl_sec_pustaka = _CanvasTextWidgetAdapter(
            self.sidebar_header,
            nav_title_id,
            text=tr("sec_library"),
            fg=THEME["text_tertiary"],
        )
        self.lbl_sidebar_title = self.lbl_sec_pustaka

        self.btn_hamburger = GlassButtonCanvas(
            self.sidebar_header,
            text="☰",
            command=self.toggle_sidebar_compact,
            width=24,
            height=22,
            radius=6,
            font=(FONT_DISPLAY, 9),
            tooltip=tr("tip_toggle_sidebar"),
        )
        self.btn_hamburger.bind("<Button-3>", lambda e: self.menubar.tk_popup(e.x_root, e.y_root), add="+")
        self.btn_hamburger.place(x=184, y=2, width=24, height=22)

        # Scrollable nav container fills middle between top LIBRARY title and bottom Saving to block
        self.nav_scroller = SidebarNavScroller(sidebar_inner, bg=THEME["tree_bg"])
        self.nav_scroller.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=0)

        pustaka_specs = [
            ("all", "📥", tr("nav_all")),
            ("in_progress", "⚡", tr("nav_in_progress")),
            ("finished", "✓", tr("nav_finished")),
            ("failed", "✕", tr("nav_failed")),
        ]
        for key, icon, label in pustaka_specs:
            item = SidebarNavItem(
                self.nav_scroller.inner,
                icon=icon,
                text=label,
                key=key,
                on_click=self._on_sidebar_item_click,
                on_double_click=self._on_sidebar_item_double_click,
            )
            item.pack(fill=tk.X)
            self.sidebar_items[key] = item

        # Section 2: "CATEGORIES" / "KATEGORI"
        self.frame_sec_kategori = SidebarSectionCanvas(self.nav_scroller.inner, text=tr("sec_categories_short"), height=26, show_divider=True)
        self.frame_sec_kategori.pack(side=tk.TOP, fill=tk.X, pady=0)
        self.lbl_sec_kategori = self.frame_sec_kategori.label_adapter

        cat_specs = [
            ("video", "🎬", tr("cat_video")),
            ("music", "🎵", tr("cat_music")),
            ("pictures", "🖼", tr("cat_pictures")),
            ("programs", "📦", tr("cat_programs")),
            ("documents", "📄", tr("cat_documents")),
            ("compressed", "🗜", tr("cat_compressed")),
        ]
        for key, icon, label in cat_specs:
            item = SidebarNavItem(
                self.nav_scroller.inner,
                icon=icon,
                text=label,
                key=key,
                on_click=self._on_sidebar_item_click,
                on_double_click=self._on_sidebar_item_double_click,
            )
            item.pack(fill=tk.X)
            self.sidebar_items[key] = item

        self.sidebar_items["all"].set_active(True)

        # Dummy hidden category_tree for backward compatibility
        self.category_tree = ttk.Treeview(sidebar_inner, takefocus=False)
        # Keep sidebar Tab order top-to-bottom: header (hamburger) -> nav items -> storage card
        try:
            tk.Misc.lift(self.nav_scroller, self.sidebar_header)
            tk.Misc.lift(self.sidebar_bottom, self.nav_scroller)
        except Exception:
            pass
        self.paned.add(self.sidebar_frame, minsize=56)

        # Right Container: Top Header -> Transfer Strip -> Contextual Toolbar -> Table
        right_container = tk.Frame(self.paned.container, bg=THEME["bg_dark"])
        self.right_container = right_container

        # 1. Top Header Row (Left: Page Title | Right: Search 260px, Settings 38x38, Add URL solid primary)
        self.header_frame = tk.Frame(right_container, bg=THEME["bg_dark"], height=40)
        self.header_frame.pack_propagate(False)
        self.header_frame.pack(side=tk.TOP, fill=tk.X, pady=(0, 14))
        self.header_frame.bind("<Configure>", lambda e: self._update_header_layout(e.width), add="+")

        self.lbl_page_title = tk.Label(
            self.header_frame,
            text=tr("nav_all"),
            bg=THEME["bg_dark"],
            fg=THEME["text_primary"],
            font=(FONT_DISPLAY, 16, "bold"),
            anchor=tk.W,
        )
        self.lbl_page_title.pack(side=tk.LEFT, fill=tk.Y)

        self.btn_add = create_modern_button(
            self.header_frame,
            text=tr("tb_add_url"),
            command=self.open_add_url_dialog,
            kind="primary",
            icon="add",
            padx=14,
            pady=6,
            height=38,
            radius=RADIUS_BTN,
            tooltip=tr("tip_add"),
        )
        self.btn_add.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_opts = create_modern_button(
            self.header_frame,
            text="",
            command=self.open_options_dialog,
            kind="toolbar",
            icon="settings",
            width=38,
            height=38,
            padx=0,
            pady=0,
            radius=RADIUS_BTN,
            tooltip=tr("tip_settings"),
        )
        self.btn_opts.pack(side=tk.RIGHT, padx=(8, 0))

        self.search_entry_capsule = GlassSearchEntry(
            self.header_frame,
            placeholder=tr("tb_search_placeholder"),
            on_change=self._on_search_query_changed,
            width=260,
            height=38,
            radius=RADIUS_BTN,
            bg=THEME["bg_dark"],
        )
        self.search_entry_capsule.resize(260)
        self.search_entry_capsule.pack(side=tk.RIGHT, padx=0)

        self.search_canvas = self.search_entry_capsule
        self.search_entry = self.search_entry_capsule.entry
        self.search_var = self.search_entry_capsule.entry_var
        # Keep header Tab order left-to-right: Search -> Settings -> Add URL
        try:
            tk.Misc.lift(self.btn_opts, self.search_entry_capsule)
            tk.Misc.lift(self.btn_add, self.btn_opts)
        except Exception:
            pass

        # 2. Transfer Strip (Single 92px translucent glass panel with sparkline + metrics)
        self.stat_bar = TransferStripPanel(right_container, r=RADIUS_PANEL, height=92)
        self.stat_bar.pack(side=tk.TOP, fill=tk.X, pady=(0, 14))
        self.card_speed = self.stat_bar.card_speed
        self.card_active = self.stat_bar.card_active
        self.card_total = self.stat_bar.card_total
        self.lbl_stat_speed = self.stat_bar.lbl_stat_speed
        self.lbl_stat_active = self.stat_bar.lbl_stat_active
        self.lbl_stat_total = self.stat_bar.lbl_stat_total

        # 3. Contextual Action Toolbar (Pause/Resume toggle, Remove, separator, Clear finished)
        self.contextual_bar = tk.Frame(right_container, bg=THEME["bg_dark"], height=32)
        self.contextual_bar.pack_propagate(False)
        self.contextual_bar.pack(side=tk.TOP, fill=tk.X, pady=(0, 12))

        self.lbl_selection_count = tk.Label(
            self.contextual_bar,
            text=tr("sel_none"),
            bg=THEME["bg_dark"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 9),
            anchor=tk.W,
        )
        self.lbl_selection_count.pack(side=tk.LEFT, padx=(0, 10))

        self.btn_toggle_pause_resume = create_modern_button(
            self.contextual_bar,
            text=tr("tb_pause"),
            command=self.pause_selected,
            kind="toolbar",
            icon="pause",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
            tooltip=tr("tip_pause"),
        )
        self.btn_toggle_pause_resume.config(state="disabled")
        self.btn_toggle_pause_resume.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_delete = create_modern_button(
            self.contextual_bar,
            text=tr("tb_remove"),
            command=self.delete_selected,
            kind="danger",
            icon="delete",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
            tooltip=tr("tip_delete"),
        )
        self.btn_delete.config(state="disabled")
        self.btn_delete.pack(side=tk.LEFT, padx=(0, 8))

        self.ctx_separator = tk.Frame(self.contextual_bar, width=1, height=18, bg=THEME["glass_border"])
        self.ctx_separator.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_clean = create_modern_button(
            self.contextual_bar,
            text=tr("tb_clear_finished_count", count=0),
            command=self.delete_completed,
            kind="toolbar",
            icon="clear",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
            tooltip=tr("tip_clear"),
        )
        self.btn_clean.config(state="disabled")
        self.btn_clean.pack(side=tk.LEFT, padx=(0, 6))

        self._start_all_full_label = tr("tb_start_all_count", count=0)
        self.btn_start_all_queued = create_modern_button(
            self.contextual_bar,
            text=self._start_all_full_label,
            command=self.start_all_queued,
            kind="toolbar",
            icon="resume",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
            tooltip=tr("tip_start_all"),
        )
        self.btn_start_all_queued.config(state="disabled")
        self.btn_start_all_queued.pack(side=tk.LEFT)

        self.toolbar_buttons = [
            (self.btn_add, tr("tip_add")),
            (self.btn_opts, tr("tip_settings")),
            (self.btn_toggle_pause_resume, tr("tip_pause")),
            (self.btn_delete, tr("tip_delete")),
            (self.btn_clean, tr("tip_clear")),
            (self.btn_start_all_queued, tr("tip_start_all")),
        ]

        # 4. Downloads Table Frame
        self.table_container = TactileTableContainer(right_container, r=RADIUS_PANEL)
        self.table_container.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=0, pady=(0, 0))
        table_frame = self.table_container.inner_frame

        cols = ("name", "status", "size", "speed")
        self.tree = GlassTableView(
            table_frame,
            columns=cols,
            row_height=60,
            on_add_url_click=self.open_add_url_dialog,
            on_retry_click=self.resume_task_by_id,
            on_extension_docs_click=self.open_extension_install_docs,
        )
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select, add="+")

        self.tree.heading("name", text=tr("col_name"), command=lambda: self.sort_by_column("name"))
        self.tree.heading("status", text=tr("col_status"), command=lambda: self.sort_by_column("status"))
        self.tree.heading("size", text=tr("col_size"), command=lambda: self.sort_by_column("size"))
        self.tree.heading("speed", text=tr("col_speed"), command=lambda: self.sort_by_column("speed"))

        self.tree.column("name", width=260, minwidth=150, anchor=tk.W)
        self.tree.column("status", width=112, minwidth=104, anchor=tk.W)
        self.tree.column("size", width=84, anchor=tk.E, minwidth=76)
        self.tree.column("speed", width=104, anchor=tk.E, minwidth=96)

        self.tree.bind("<Double-1>", self.on_double_click_item)
        self.tree.bind("<space>", self._on_shortcut_space, add="+")
        self.tree.bind("<Delete>", lambda _e: self.delete_selected(confirm=True), add="+")

        # Context Menu for Right-Click on rows
        self._build_context_menu()

        def _on_tree_right_click(event):
            item = self.tree.identify_row(event.y)
            if item:
                if item not in self.tree.selection():
                    self.tree.selection_set(item)
                self._sync_context_menu_for_selection()
                try:
                    self.context_menu.tk_popup(event.x_root, event.y_root)
                finally:
                    self.context_menu.grab_release()

        self.tree.bind("<Button-3>", _on_tree_right_click)

        # Empty state is handled natively and seamlessly inside GlassTableView.
        # Keep empty_state_frame and its attributes for 100% test compatibility
        self.empty_state_frame = tk.Canvas(
            table_frame,
            width=380,
            height=210,
            bg=THEME["surface"],
            highlightthickness=0,
        )
        self.empty_state_title_id = self.empty_state_frame.create_text(
            190, 92,
            text=tr("empty_title"),
            fill=THEME["text_primary"],
            font=(FONT_DISPLAY, 11, "bold"),
        )
        self.empty_state_desc_id = self.empty_state_frame.create_text(
            190, 118,
            text=tr("empty_desc"),
            fill=THEME["text_secondary"],
            font=FONT_BODY,
            justify=tk.CENTER,
        )
        self.btn_empty_add = create_modern_button(
            self.empty_state_frame,
            text=tr("empty_btn"),
            command=self.open_add_url_dialog,
            kind="primary",
            padx=18,
            pady=6,
            radius=9,
            tooltip=tr("tip_add"),
        )
        self.btn_empty_add.configure(takefocus=False)

        self.paned.add(right_container, minsize=400)

        self.details_panel = LiquidGlassDetailsPanel(
            self.paned.container,
            on_primary_action=self._on_details_primary_action,
            on_folder_action=self._open_details_task_folder,
            on_remove_action=self.delete_selected,
            on_copy_action=self._copy_details_link,
            on_close_action=self._close_details_overlay,
            on_progress_action=self.show_progress_selected,
            render_bg_fn=_render_panel_glass_bg,
            r=RADIUS_PANEL,
        )
        self.paned.set_details(self.details_panel, 0, relayout=False)

    def _build_statusbar(self):
        self.statusbar_outer = tk.Frame(self.root, bg=THEME["bg_dark"], height=29)
        self.statusbar_outer.pack_propagate(False)
        self.statusbar_outer.pack(side=tk.BOTTOM, fill=tk.X)

        self.statusbar_divider = tk.Frame(self.statusbar_outer, bg=THEME["glass_border"], height=1)
        self.statusbar_divider.pack(side=tk.TOP, fill=tk.X)

        self.statusbar_container = tk.Frame(
            self.statusbar_outer,
            bg=THEME["bg_dark"],
            height=28,
        )
        self.statusbar_container.pack_propagate(False)
        self.statusbar_container.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=16)

        self.statusbar = tk.Label(
            self.statusbar_container,
            text=tr("statusbar_summary_v2", total=0, active=0, speed="0 B/s"),
            bd=0,
            relief=tk.FLAT,
            anchor=tk.W,
            bg=THEME["bg_dark"],
            fg=THEME["text_muted"],
            font=FONT_SMALL,
            padx=0,
            pady=2,
        )
        self.lbl_status_ipc = tk.Label(
            self.statusbar_container,
            text="",
            bd=0,
            relief=tk.FLAT,
            anchor=tk.E,
            bg=THEME["bg_dark"],
            fg=THEME["accent_glow"],
            font=FONT_SMALL,
            padx=0,
        )
        self.lbl_status_ipc.pack(side=tk.RIGHT)
        self._sync_ipc_statusbar_label()

        self._corrupt_notice_backup: Optional[str] = None
        self.lbl_settings_notice = tk.Label(
            self.statusbar_container,
            text="",
            bd=0,
            relief=tk.FLAT,
            anchor=tk.E,
            bg=THEME["bg_dark"],
            fg="#fbbf24",
            font=FONT_SMALL,
            padx=8,
            cursor="hand2",
        )
        self.lbl_settings_notice.bind("<Button-1>", lambda _e: self._dismiss_settings_notice())

        self._resume_notice_raw: Optional[str] = None
        self._resume_notice_full_text: str = ""
        self._resume_notice_shown_at: float = 0.0
        self._resume_notice_min_hold_s: float = 5.0
        self._resume_notice_popup: Optional[tk.Toplevel] = None
        self._resume_notice_popup_lbl: Optional[tk.Label] = None
        self._statusbar_summary_full: str = ""
        self.lbl_resume_notice = tk.Label(
            self.statusbar_container,
            text="",
            bd=0,
            relief=tk.FLAT,
            anchor=tk.E,
            bg=THEME["bg_dark"],
            fg="#fbbf24",
            font=FONT_SMALL,
            padx=8,
            cursor="hand2",
        )
        self._resume_notice_tip = Tooltip(self.lbl_resume_notice, "")
        self._statusbar_left_tip = Tooltip(self.statusbar, "")
        self.lbl_resume_notice.bind("<Button-1>", lambda _e: self._on_click_resume_notice())

        # Pack left summary AFTER right-side indicators so narrow 640px windows prioritize active notices
        self.statusbar.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.statusbar_container.bind("<Configure>", lambda _e: self._reflow_statusbar(), add="+")

        notice_bak = settings.consume_corrupt_notice() if hasattr(settings, "consume_corrupt_notice") else None
        if notice_bak:
            self._show_settings_notice(notice_bak)

    def _persist_queue(self, force: bool = False):
        if not hasattr(self, "queue") or not hasattr(self, "settings"):
            return
        now = time.monotonic()
        if not force and (now - getattr(self, "_last_queue_save_ts", 0.0)) < 0.45:
            return
        self._last_queue_save_ts = now
        try:
            self.queue.save_to_file(self.settings.get_tasks_filepath())
        except Exception:
            pass

    @staticmethod
    def _translate_resume_notice(raw_msg: Optional[str], lang: Optional[str] = None) -> str:
        msg = (raw_msg or "").strip()
        if not msg:
            return ""
        low = msg.lower()
        cur_lang = (lang or settings.get_language() or "id").lower()
        is_en = cur_lang.startswith("en")

        if low == "still stopping, try again":
            return tr("notice_still_stopping", lang=cur_lang)
        if low == "finishing merge, cannot pause now":
            return tr("notice_finishing_merge", lang=cur_lang)
        if low == "connection closed mid-transfer, resume available":
            return tr("notice_conn_closed_resumable", lang=cur_lang)
        if low == "connection closed by server":
            return tr("notice_conn_closed", lang=cur_lang)
        if low == "server timed out (no response), resume available":
            return tr("notice_server_timeout_resumable", lang=cur_lang)
        if low == "server timed out (no response)":
            return tr("notice_server_timeout", lang=cur_lang)

        m_batch = re.match(r"^started\s+(\d+)\s+of\s+(\d+),\s*(\d+)\s+waiting$", low)
        if m_batch:
            return tr(
                "batch_started_waiting",
                lang=cur_lang,
                started=m_batch.group(1),
                total=m_batch.group(2),
                waiting=m_batch.group(3),
            )

        if low.startswith("resumed from "):
            tail = msg[len("Resumed from "):].strip()
            if tail.lower() == "partial stream":
                return tr("resume_notice_resumed_partial", lang=cur_lang)
            return tr("resume_notice_resumed_from", lang=cur_lang, tail=tail)

        reason_map_id = {
            "server returned 200 instead of 206": "server mengembalikan 200 bukan 206",
            "server has no accept-ranges": "server tidak mengirim Accept-Ranges",
            "chunked transfer without range": "transfer chunked tanpa dukungan Range",
            "missing or invalid content-range": "Content-Range tidak ada atau tidak valid",
            "etag mismatch (weak etag)": "ETag tidak cocok (weak ETag)",
            "etag mismatch": "ETag berubah",
            "last-modified changed": "Last-Modified berubah",
            "content-length changed": "Content-Length berubah",
            "content-encoding changed": "Content-Encoding berubah",
            "content-encoding not resumable": "Content-Encoding tidak dapat dilanjutkan",
            "signed url expired (403/410)": "URL bertanda tangan kadaluarsa (403/410)",
            "part file missing or invalid": "berkas part hilang atau tidak valid",
            "precondition failed (412)": "prasyarat If-Range gagal (412)",
        }

        if "server ignores range, switching to single connection" in low:
            return tr("resume_notice_ignores_range", lang=cur_lang)

        def _tx_reason(part: str) -> str:
            if is_en:
                return part
            p_low = part.strip().lower()
            for k, v_id in reason_map_id.items():
                if k in p_low:
                    return v_id
            return part.strip()

        if ":" in msg:
            head, detail = msg.split(":", 1)
            h_low = head.strip().lower()
            detail_clean = detail.strip()
            if "single connection mode" in h_low:
                return tr("resume_notice_single_conn", lang=cur_lang, detail=_tx_reason(detail_clean))
            if "file changed on server" in h_low:
                return (
                    f"{head.strip()}: {detail_clean}"
                    if is_en
                    else tr("resume_notice_file_changed_detail", lang=cur_lang, detail=_tx_reason(detail_clean))
                )
            if "does not support resume" in h_low:
                return (
                    f"{head.strip()}: {detail_clean}"
                    if is_en
                    else tr("resume_notice_not_supported_detail", lang=cur_lang, detail=_tx_reason(detail_clean))
                )
            if "resume failed" in h_low:
                return (
                    f"{head.strip()}: {detail_clean}"
                    if is_en
                    else tr("resume_notice_failed_detail", lang=cur_lang, detail=_tx_reason(detail_clean))
                )
            if "stream hd source cannot resume" in h_low:
                return tr(
                    "resume_notice_stream_cannot_resume_detail",
                    lang=cur_lang,
                    detail=_tx_reason(detail_clean),
                )

        if "fragmented stream cannot resume reliably" in low:
            return tr("resume_notice_fragment_track_restart", lang=cur_lang)
        if "yt-dlp contract changed" in low or "yt-dlp version outside tested range" in low:
            return tr("resume_notice_ytdlp_fallback_seq", lang=cur_lang)
        if "stream hd source cannot resume" in low:
            return tr("resume_notice_stream_cannot_resume", lang=cur_lang)
        if "file changed on server" in low:
            return tr("resume_notice_file_changed", lang=cur_lang)
        if "does not support resume" in low:
            return tr("resume_notice_not_supported", lang=cur_lang)
        if "restarts this download" in low:
            return tr("resume_notice_stream_restarts", lang=cur_lang)
        if "disk full" in low or "insufficient disk space" in low or "not enough disk space" in low:
            return tr("err_user_disk_full", lang=cur_lang)
        if classify_user_error(msg) is not None:
            return format_user_error(msg, lang=cur_lang)
        return msg

    @staticmethod
    def _translate_user_error(raw_err: Optional[Any], lang: Optional[str] = None, *, context: Optional[str] = None) -> str:
        """Converts any task error or exception into a localized, actionable, leak-free user message."""
        if raw_err is None:
            return ""
        cur_lang = (lang or settings.get_language() or "id").lower()
        if isinstance(raw_err, BaseException):
            return format_user_error(raw_err, lang=cur_lang, context=context)
        txt = str(raw_err).strip()
        if not txt:
            return ""
        # Preserve dedicated non-generic resume/timeout/disconnect notices via _translate_resume_notice
        if classify_user_error(txt, context=context) is None and not contains_sensitive_or_raw_details(txt):
            return JPDApp._translate_resume_notice(txt, lang=cur_lang)
        return format_user_error(txt, lang=cur_lang, context=context)

    @staticmethod
    def _end_ellipsis_px(text: str, max_px: int, font_spec: Any, widget: tk.Misc) -> str:
        if not text:
            return ""
        try:
            f_obj = tkfont.Font(root=widget, font=font_spec)
        except Exception:
            return text
        max_px = max(24, int(max_px))
        if f_obj.measure(text) <= max_px:
            return text
        ell = "…"
        if f_obj.measure(ell) >= max_px:
            return ell
        lo, hi = 0, len(text)
        best = ell
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = text[:mid].rstrip() + ell
            if f_obj.measure(cand) <= max_px:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _sync_ipc_statusbar_label(self) -> None:
        if not hasattr(self, "lbl_status_ipc") or not self.lbl_status_ipc:
            return
        port = getattr(self, "_ipc_port", 19900)
        if getattr(self, "_ipc_bind_failed", False):
            self.lbl_status_ipc.config(
                text=tr("statusbar_ipc_in_use", port=port),
                fg=THEME["danger"],
            )
        else:
            txt = tr("statusbar_ipc") if port == 19900 else f"IPC 127.0.0.1:{port}"
            self.lbl_status_ipc.config(text=txt, fg=THEME["accent_glow"])

    def _reflow_statusbar(self):
        if not hasattr(self, "statusbar_container") or not self.statusbar_container.winfo_exists():
            return
        try:
            cont_w = self.statusbar_container.winfo_width()
            if cont_w <= 40:
                cont_w = max(320, self.root.winfo_width() - 32)
            ipc_w = self.lbl_status_ipc.winfo_reqwidth() if hasattr(self, "lbl_status_ipc") else 135
            set_w = (
                self.lbl_settings_notice.winfo_reqwidth() + 10
                if (hasattr(self, "lbl_settings_notice") and self.lbl_settings_notice.winfo_ismapped())
                else 0
            )
            notice_used_w = 0
            if getattr(self, "_resume_notice_raw", None) and hasattr(self, "lbl_resume_notice"):
                cur_lang = getattr(self, "_active_lang", None)
                full_n = self._translate_resume_notice(self._resume_notice_raw, lang=cur_lang)
                self._resume_notice_full_text = full_n
                # Prioritize notice at narrow 640px widths while keeping compact left summary visible
                min_left_reserve = 96 if cont_w < 760 else 170
                max_notice_px = max(120, cont_w - ipc_w - set_w - min_left_reserve - 26)
                disp_n = self._end_ellipsis_px(full_n, max_notice_px, FONT_SMALL, self.lbl_resume_notice)
                self.lbl_resume_notice.config(text=disp_n)
                if hasattr(self, "_resume_notice_tip") and self._resume_notice_tip:
                    self._resume_notice_tip.set_text(full_n)
                notice_used_w = self.lbl_resume_notice.winfo_reqwidth() + 10
                if self._resume_notice_popup is not None and self._resume_notice_popup.winfo_exists() and self._resume_notice_popup_lbl is not None:
                    self._resume_notice_popup_lbl.config(text=full_n)
            else:
                self._resume_notice_full_text = ""
                if hasattr(self, "_resume_notice_tip") and self._resume_notice_tip:
                    self._resume_notice_tip.set_text("")
                    self._resume_notice_tip._hide()

            full_left = getattr(self, "_statusbar_summary_full", "") or ""
            if full_left and hasattr(self, "statusbar"):
                avail_left = max(60, cont_w - ipc_w - set_w - notice_used_w - 14)
                disp_left = self._end_ellipsis_px(full_left, avail_left, FONT_SMALL, self.statusbar)
                self.statusbar.config(text=disp_left)
                if hasattr(self, "_statusbar_left_tip") and self._statusbar_left_tip:
                    self._statusbar_left_tip.set_text(full_left if disp_left != full_left else "")
        except Exception:
            pass

    def _close_resume_notice_popup(self):
        pop = getattr(self, "_resume_notice_popup", None)
        self._resume_notice_popup = None
        self._resume_notice_popup_lbl = None
        if pop is not None:
            try:
                if pop.winfo_exists():
                    pop.destroy()
            except Exception:
                pass

    def _on_click_resume_notice(self):
        """Clicking the statusbar notice reveals a full-text popover so truncated notices at 640px are always readable."""
        if not getattr(self, "_resume_notice_raw", None):
            return
        if self._resume_notice_popup is not None and self._resume_notice_popup.winfo_exists():
            self._close_resume_notice_popup()
            return
        cur_lang = getattr(self, "_active_lang", None)
        full_n = self._translate_resume_notice(self._resume_notice_raw, lang=cur_lang)
        if not full_n:
            return
        try:
            from jpd_gui.dialog_widgets import modal_surface_palette
            pal = modal_surface_palette()
            pop = tk.Toplevel(self.root)
            pop.wm_overrideredirect(True)
            pop.attributes("-topmost", True)
            pop.configure(bg=pal["popup_bg"], highlightbackground=pal["border"], highlightthickness=1, padx=12, pady=10)
            row = tk.Frame(pop, bg=pal["popup_bg"])
            row.pack(fill=tk.BOTH, expand=True)
            lbl = tk.Label(
                row,
                text=full_n,
                bg=pal["popup_bg"],
                fg=THEME["text_primary"],
                font=FONT_SMALL,
                wraplength=380,
                justify=tk.LEFT,
                anchor=tk.W,
            )
            lbl.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
            btn_dismiss = create_modern_button(
                row,
                text=tr("notice_dismiss", lang=cur_lang),
                command=lambda: self._dismiss_resume_notice(force=True),
                kind="secondary",
                height=24,
                padx=10,
                pady=0,
                radius=6,
                specular=False,
            )
            btn_dismiss.pack(side=tk.RIGHT, anchor=tk.N)
            pop.bind("<Escape>", lambda _e: self._close_resume_notice_popup())
            pop.update_idletasks()
            pw = max(220, pop.winfo_reqwidth())
            ph = max(38, pop.winfo_reqheight())
            bx = self.lbl_resume_notice.winfo_rootx() + self.lbl_resume_notice.winfo_width() - pw
            by = self.lbl_resume_notice.winfo_rooty() - ph - 6
            rx = self.root.winfo_rootx()
            rw = self.root.winfo_width()
            bx = max(rx + 8, min(bx, rx + rw - pw - 8))
            by = max(8, by)
            pop.geometry(f"{pw}x{ph}+{bx}+{by}")
            self._resume_notice_popup = pop
            self._resume_notice_popup_lbl = lbl
        except Exception:
            self._close_resume_notice_popup()

    def _show_resume_notice(self, raw_msg: Optional[str]):
        if not raw_msg:
            return
        self._resume_notice_raw = raw_msg
        self._resume_notice_shown_at = time.monotonic()
        if hasattr(self, "lbl_resume_notice") and self.lbl_resume_notice:
            try:
                if self.lbl_resume_notice.winfo_manager() != "pack":
                    if hasattr(self, "statusbar") and self.statusbar.winfo_manager() == "pack":
                        self.lbl_resume_notice.pack(side=tk.RIGHT, padx=(0, 10), before=self.statusbar)
                    else:
                        self.lbl_resume_notice.pack(side=tk.RIGHT, padx=(0, 10))
                self._reflow_statusbar()
            except Exception:
                pass

    def _dismiss_resume_notice(self, force: bool = True):
        if not force and getattr(self, "_resume_notice_raw", None):
            elapsed = time.monotonic() - float(getattr(self, "_resume_notice_shown_at", 0.0) or 0.0)
            if elapsed < float(getattr(self, "_resume_notice_min_hold_s", 5.0)):
                return
        self._close_resume_notice_popup()
        self._resume_notice_raw = None
        self._resume_notice_full_text = ""
        if hasattr(self, "lbl_resume_notice") and self.lbl_resume_notice:
            try:
                self.lbl_resume_notice.pack_forget()
                self.lbl_resume_notice.config(text="")
                self._reflow_statusbar()
            except Exception:
                pass

    def _show_settings_notice(self, backup_path: str):
        self._corrupt_notice_backup = backup_path
        if hasattr(self, "lbl_settings_notice") and self.lbl_settings_notice:
            bname = os.path.basename(backup_path)
            self.lbl_settings_notice.config(text=tr("settings_corrupt_notice", backup=bname))
            try:
                self.lbl_settings_notice.pack(side=tk.RIGHT, padx=(0, 10))
            except Exception:
                pass

    def _dismiss_settings_notice(self):
        self._corrupt_notice_backup = None
        if hasattr(self, "lbl_settings_notice") and self.lbl_settings_notice:
            try:
                self.lbl_settings_notice.pack_forget()
                self.lbl_settings_notice.config(text="")
            except Exception:
                pass

    def _on_sidebar_header_configure(self, width: int):
        _apply_canvas_glass_backdrop(self.sidebar_header, tint_rgba=GLASS_FILL_RGBA)
        if not self.sidebar_compact and width >= 100 and getattr(self, "_last_sb_hdr_w", None) != width:
            self._last_sb_hdr_w = width
            self.btn_hamburger.place(x=max(4, width - 28), y=2, width=24, height=22)

    def _adapt_sidebar_density(self, panel_h: int):
        if panel_h < 120:
            return
        compact_rows = panel_h < 490
        if compact_rows != getattr(self, "_sidebar_compact_rows", False):
            self._sidebar_compact_rows = compact_rows
            item_h = 26 if compact_rows else 32
            for item in self.sidebar_items.values():
                if hasattr(item, "set_row_height"):
                    item.set_row_height(item_h)
            if hasattr(self, "frame_sec_kategori"):
                try:
                    self.frame_sec_kategori.configure(height=22 if compact_rows else 26)
                except Exception:
                    pass
            bot_h = 56 if compact_rows else 82
            try:
                self.sidebar_bottom.configure(height=bot_h)
                if not self.sidebar_compact:
                    bw = self.sidebar_bottom.winfo_width() or 216
                    self.storage_card.place(x=0, y=0, width=bw, height=bot_h)
            except Exception:
                pass
            if hasattr(self, "nav_scroller"):
                self.nav_scroller._update_scrollregion()

    def _adapt_window_density(self, win_h: int):
        if win_h < 120 or not hasattr(self, "stat_bar"):
            return
        target_h = compute_transfer_strip_height(win_h)
        try:
            cur_h = int(self.stat_bar.cget("height"))
        except Exception:
            cur_h = 92
        if cur_h != target_h:
            self.stat_bar.configure(height=target_h)
            self.stat_bar._fg_sig = None
            self.stat_bar._cache_key = None
            if hasattr(self, "table_container"):
                self.table_container._cache_key = None
            if getattr(self, "details_panel", None) is not None and self.details_panel.overlay_mode and self.details_panel.cur_width > 0:
                self.paned.layout_now()

    def _update_header_layout(self, width: Optional[int] = None):
        w = width if width is not None else (self.header_frame.winfo_width() if hasattr(self, "header_frame") else 0)
        if w < 120 or not hasattr(self, "search_entry_capsule"):
            return
        try:
            title_font_sz = 14 if w < 620 else 16
            if hasattr(self, "lbl_page_title") and self.lbl_page_title:
                cur_title_txt = self.lbl_page_title.cget("text")
                title_sig = (title_font_sz, cur_title_txt)
                if getattr(self, "_last_header_title_sig", None) != title_sig:
                    self._last_header_title_sig = title_sig
                    self.lbl_page_title.configure(font=(FONT_DISPLAY, title_font_sz, "bold"))
                    self._cached_title_reqw = self.lbl_page_title.winfo_reqwidth()
                title_w = getattr(self, "_cached_title_reqw", None) or self.lbl_page_title.winfo_reqwidth()
            else:
                title_w = 130
            add_txt = self.btn_add.cget("text") if self.btn_add else ""
            if getattr(self, "_last_add_req_txt", None) != add_txt or getattr(self, "_cached_add_reqw", None) is None:
                self._last_add_req_txt = add_txt
                self._cached_add_reqw = self.btn_add.winfo_reqwidth() if self.btn_add else 100
            add_w = self._cached_add_reqw
            opts_w = 38
            _font_sz, target_w = compute_header_layout(w, title_w, add_w, opts_w)
            self.search_entry_capsule.resize(target_w)
        except Exception:
            pass

    def _on_search_query_changed(self, text: str):
        clean_q = (text or "").strip()
        if clean_q == getattr(self, "_last_search_query", ""):
            return
        self._last_search_query = clean_q
        if hasattr(self, "tree"):
            self._tick_ui()

    def _notify_task_state_changed(self):
        try:
            if threading.current_thread() is threading.main_thread():
                self._sync_contextual_toolbar()
            else:
                self._post_to_main(self._sync_contextual_toolbar)
        except Exception:
            pass

    def _on_tree_select(self, _event=None):
        sel = tuple(self.tree.selection())
        if sel:
            was_dismissed = bool(
                getattr(self, "_details_dismissed", False)
                or getattr(self, "_details_dismissed_overlay", False)
            )
            self._details_dismissed = False
            self._details_dismissed_overlay = False
            if was_dismissed:
                self._details_reopened_by_select_ts = time.monotonic()
                self._details_reopened_by_select_sel = sel
            else:
                self._details_reopened_by_select_ts = 0.0
        self._sync_contextual_toolbar(allow_animate=True)

    def _compute_details_env(self) -> tuple[bool, int]:
        cw = self.paned.container.winfo_width() if hasattr(self, "paned") else 0
        ch = self.paned.container.winfo_height() if hasattr(self, "paned") else 0
        if cw < 120:
            try:
                rw = int(self.root.winfo_width() or 1280)
            except Exception:
                rw = 1280
            cw = max(120, (rw if rw > 100 else 1280) - 32)
        if ch < 120:
            try:
                rh = int(self.root.winfo_height() or 800)
            except Exception:
                rh = 800
            ch = max(120, (rh if rh > 100 else 800) - 57)
        try:
            win_w = int(self.root.winfo_width())
        except Exception:
            win_w = 0
        try:
            win_h = int(self.root.winfo_height())
        except Exception:
            win_h = 0
        if win_w <= 100:
            win_w = cw + 32
        if win_h <= 100:
            win_h = ch + 57
        sb_vis = bool(getattr(self, "sidebar_visible", True))
        sb_w = SIDEBAR_WIDTH_COMPACT if getattr(self, "sidebar_compact", False) else SIDEBAR_WIDTH_EXPANDED
        det_req = self.details_panel.target_width if getattr(self, "details_panel", None) is not None else 0
        dm_open = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=DETAILS_PANEL_WIDTH,
        )
        dm_cur = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_req,
        )
        return bool(dm_open["overlay"]), int(dm_cur["center_w"])

    def _sync_contextual_toolbar_spacing(self):
        if not hasattr(self, "contextual_bar"):
            return
        _ov, center_w = self._compute_details_env()
        cm = compute_contextual_bar_metrics(center_w)
        try:
            if self.lbl_selection_count:
                self.lbl_selection_count.pack_configure(padx=(0, cm["gap_sel"]))
            if self.btn_toggle_pause_resume:
                self.btn_toggle_pause_resume.config(padx=cm["btn_padx"])
                self.btn_toggle_pause_resume.pack_configure(padx=(0, cm["gap_p"]))
            if self.btn_delete:
                self.btn_delete.config(padx=cm["btn_padx"])
                self.btn_delete.pack_configure(padx=(0, cm["gap_d"]))
            if hasattr(self, "ctx_separator") and self.ctx_separator:
                self.ctx_separator.pack_configure(padx=(0, cm["gap_sep"]))
            if self.btn_clean:
                self.btn_clean.config(padx=cm["btn_padx"])
                self.btn_clean.pack_configure(padx=(0, cm["gap_c"]))
            if hasattr(self, "btn_start_all_queued") and self.btn_start_all_queued:
                full_sa = getattr(self, "_start_all_full_label", None) or tr("tb_start_all_count", count=0)
                want_sa_txt = "" if cm["compact_start_all"] else full_sa
                if (
                    getattr(self.btn_start_all_queued, "_padx", None) != cm["btn_padx"]
                    or self.btn_start_all_queued.cget("text") != want_sa_txt
                ):
                    self.btn_start_all_queued.config(padx=cm["btn_padx"], text=want_sa_txt)
        except Exception:
            pass

    def _sync_contextual_toolbar(self, allow_animate: bool = True):
        if not hasattr(self, "contextual_bar"):
            return
        tids = self._get_selected_task_ids()
        valid_tasks = []
        for tid in tids:
            t = self.queue.get_task(tid) if hasattr(self, "queue") else None
            if t is not None:
                valid_tasks.append(t)
        n = len(valid_tasks)
        if self.lbl_selection_count:
            if n == 0:
                self.lbl_selection_count.config(text=tr("sel_none"), fg=THEME["text_muted"])
            else:
                self.lbl_selection_count.config(text=tr("sel_count", count=n), fg=THEME["text_secondary"])

        if self.btn_delete:
            self.btn_delete.config(
                text=tr("tb_remove"),
                tooltip=tr("tip_delete"),
                state="normal" if n > 0 else "disabled",
            )

        if self.btn_toggle_pause_resume:
            has_downloading = any(t.status == TaskStatus.DOWNLOADING for t in valid_tasks)
            has_queued = any(t.status == TaskStatus.QUEUED for t in valid_tasks)
            has_paused_or_cancelled = any(
                t.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED) for t in valid_tasks
            )
            has_failed = any(t.status == TaskStatus.FAILED for t in valid_tasks)
            if n == 0:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_pause"),
                    icon="pause",
                    command=self.pause_selected,
                    tooltip=tr("tip_pause"),
                    state="disabled",
                )
            elif has_downloading:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_pause"),
                    icon="pause",
                    command=self.pause_selected,
                    tooltip=tr("tip_pause"),
                    state="normal",
                )
            elif has_queued:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_start"),
                    icon="resume",
                    command=self.start_selected,
                    tooltip=tr("tip_start"),
                    state="normal",
                )
            elif has_failed and not has_paused_or_cancelled:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_retry"),
                    icon="resume",
                    command=self.resume_selected,
                    tooltip=tr("tip_retry"),
                    state="normal",
                )
            elif has_paused_or_cancelled or has_failed:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_resume"),
                    icon="resume",
                    command=self.resume_selected,
                    tooltip=tr("tip_resume"),
                    state="normal",
                )
            else:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_pause"),
                    icon="pause",
                    command=self.pause_selected,
                    tooltip=tr("tip_pause"),
                    state="disabled",
                )

        all_tasks = self.queue.list_tasks() if hasattr(self, "queue") else []
        if self.btn_clean:
            finished_count = sum(1 for t in all_tasks if t.status == TaskStatus.COMPLETED)
            self.btn_clean.config(
                text=tr("tb_clear_finished_count", count=finished_count),
                tooltip=tr("tip_clear"),
                state="normal" if finished_count > 0 else "disabled",
            )
        if hasattr(self, "btn_start_all_queued") and self.btn_start_all_queued:
            queued_count = sum(1 for t in all_tasks if t.status == TaskStatus.QUEUED)
            self._start_all_full_label = tr("tb_start_all_count", count=queued_count)
            self.btn_start_all_queued.config(
                tooltip=tr("tip_start_all"),
                state="normal" if queued_count > 0 else "disabled",
            )
        self._sync_details_panel(valid_tasks, allow_animate=allow_animate)
        self._sync_contextual_toolbar_spacing()
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            ov_res.sync_live()

    def _apply_details_settled_state(
        self,
        target_open: bool,
        snap: dict[str, Any],
        is_overlay: bool,
        *,
        relayout_tree: bool = True,
    ):
        panel = getattr(self, "details_panel", None)
        if panel is None:
            return
        ov_sb = getattr(self, "_transition_overlay", None)
        if ov_sb is None or not ov_sb.active:
            self.paned._manual_layout = False
        end_w = DETAILS_PANEL_WIDTH if target_open else 0
        final_snap = snap if (target_open and snap.get("mode", "hidden") != "hidden") else {"mode": "hidden", "sel_sig": ()}
        panel.target_width = end_w
        panel.cur_width = end_w
        panel.overlay_mode = is_overlay
        self.paned.set_details(panel, end_w, relayout=True)
        self.paned.layout_now()
        self.root.update_idletasks()
        try:
            panel._last_canvas_size = (panel.winfo_width(), panel.winfo_height())
        except Exception:
            pass
        panel.set_visual_state(
            snap=final_snap if target_open else snap,
            width=end_w,
            panel_alpha=1.0 if target_open else 0.0,
            content_alpha=1.0 if target_open else 0.0,
            overlay_mode=is_overlay,
            redraw_bg=True,
        )
        if not relayout_tree:
            if not is_overlay:
                self._sync_contextual_toolbar_spacing()
                if hasattr(self, "header_frame"):
                    try:
                        self._update_header_layout(self.header_frame.winfo_width())
                    except Exception:
                        pass
                self._refresh_right_glass(force=False)
                self.root.update_idletasks()
            return
        if hasattr(self, "table_container"):
            tw = self.table_container.winfo_width()
            th = self.table_container.winfo_height()
            if tw >= 50 and th >= 50:
                tpad = self.table_container._calc_pad()
                self.table_container.coords(self.table_container.win_id, tpad, tpad)
                self.table_container.itemconfigure(
                    self.table_container.win_id,
                    width=max(10, tw - (tpad * 2)),
                    height=max(10, th - (tpad * 2)),
                )
        if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
            dims_t = (self.tree.viewport.winfo_width(), self.tree.viewport.winfo_height())
            if dims_t[0] > 1 and dims_t != getattr(self.tree, "_last_resize_dims", None):
                self.tree._last_resize_dims = dims_t
                self.tree._on_resize()
            else:
                self.tree._responsive_fit_columns()
        self._sync_contextual_toolbar_spacing()
        if hasattr(self, "header_frame"):
            try:
                self._update_header_layout(self.header_frame.winfo_width())
            except Exception:
                pass
        self._refresh_right_glass(force=False)
        self.root.update_idletasks()

    def _cancel_details_animations(self, commit: bool = False):
        self._details_slide_gen += 1
        self._details_xfade_gen += 1
        for attr in ("_details_slide_after_id", "_details_xfade_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        if hasattr(self, "paned") and self.paned._hold_right_width_during_slide:
            self.paned._hold_right_width_during_slide = False
            if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                self.tree.set_resizing(False, resume_shimmer=True)
        det_ov = getattr(self, "_details_overlay", None)
        if det_ov is not None and det_ov.active:
            det_ov.hide()
        panel = getattr(self, "details_panel", None)
        if panel is not None:
            panel._animating = False
            if commit:
                is_overlay, _cw = self._compute_details_env()
                if panel.target_width > 0:
                    snap_use = self._details_slide_snap if self._details_slide_snap.get("mode") != "hidden" else panel.get_snapshot()
                    self._apply_details_settled_state(True, snap_use, is_overlay, relayout_tree=True)
                else:
                    self._apply_details_settled_state(False, {"mode": "hidden", "sel_sig": ()}, is_overlay, relayout_tree=True)
                self._refresh_right_glass(force=False)

    def _sync_details_panel(self, valid_tasks: list[Any], allow_animate: bool = True):
        panel = getattr(self, "details_panel", None)
        if panel is None:
            return
        lang = getattr(self, "_active_lang", None) or (self.settings.get_language() if hasattr(self, "settings") else "en")
        cur_snap = build_details_snapshot(self, valid_tasks, lang=lang)
        is_overlay, _center_w = self._compute_details_env()

        if cur_snap["mode"] == "hidden":
            self._details_dismissed = False
            self._details_dismissed_overlay = False
            want_open = False
        else:
            dismissed = bool(
                getattr(self, "_details_dismissed", False)
                or (is_overlay and getattr(self, "_details_dismissed_overlay", False))
            )
            want_open = not dismissed

        instant = (not allow_animate) or is_reduced_motion() or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            instant = True

        if not want_open:
            self._details_last_sel_sig = () if cur_snap["mode"] == "hidden" else cur_snap["sel_sig"]
            if panel.target_width == 0 and panel.cur_width == 0:
                panel._snap = cur_snap
                panel.overlay_mode = is_overlay
                return
            if (
                self._details_slide_after_id is not None
                and panel.target_width == 0
                and not (is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"))
                and not (ov_res is not None and ov_res.active)
            ):
                return
            fade_snap = panel.get_snapshot() if cur_snap["mode"] == "hidden" else cur_snap
            if fade_snap.get("mode", "hidden") == "hidden":
                fade_snap = self._details_slide_snap
            if instant or fade_snap.get("mode", "hidden") == "hidden":
                self._cancel_details_animations(commit=False)
                self._apply_details_settled_state(False, cur_snap, is_overlay, relayout_tree=False)
            else:
                self._animate_details_slide(False, fade_snap, is_overlay=is_overlay)
            return

        # Target wants Details open
        new_sig = cur_snap["sel_sig"]
        was_closed_or_closing = panel.target_width == 0
        self._details_last_sel_sig = new_sig
        if was_closed_or_closing:
            if instant:
                self._cancel_details_animations(commit=False)
                self._apply_details_settled_state(True, cur_snap, is_overlay, relayout_tree=False)
            else:
                self._animate_details_slide(True, cur_snap, is_overlay=is_overlay)
            return

        # Panel is already targeting open
        if self._details_slide_after_id is not None:
            if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
                self._cancel_details_animations(commit=False)
                self._apply_details_settled_state(True, cur_snap, is_overlay, relayout_tree=False)
                return
            if getattr(self, "_details_slide_snap", {}).get("sel_sig") != new_sig:
                self._animate_details_slide(True, cur_snap, is_overlay=is_overlay)
                return
            self._details_slide_snap = cur_snap
            panel._snap = cur_snap
            panel.overlay_mode = is_overlay
            return

        prev_snap = panel.get_snapshot()
        if prev_snap.get("sel_sig") != new_sig:
            if instant:
                self._cancel_details_animations(commit=False)
                panel.target_width = DETAILS_PANEL_WIDTH
                panel.set_visual_state(
                    snap=cur_snap,
                    width=DETAILS_PANEL_WIDTH,
                    panel_alpha=1.0,
                    content_alpha=1.0,
                    overlay_mode=is_overlay,
                    redraw_bg=True,
                )
            else:
                self._crossfade_details(cur_snap, is_overlay=is_overlay)
        else:
            if self._details_xfade_after_id is not None:
                self._details_xfade_target_snap = cur_snap
                if self._details_xfade_swapped:
                    panel.update_live(cur_snap)
            elif cur_snap != prev_snap or is_overlay != panel.overlay_mode:
                if is_overlay != panel.overlay_mode:
                    panel.overlay_mode = is_overlay
                    panel._redraw_bg(force=False)
                panel.update_live(cur_snap)

    def _animate_details_slide(self, target_open: bool, snap: dict[str, Any], is_overlay: bool):
        panel = self.details_panel
        if panel is None:
            return
        self._details_slide_gen += 1
        gen = self._details_slide_gen
        self._details_xfade_gen += 1
        for attr in ("_details_slide_after_id", "_details_xfade_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

        self._details_slide_snap = snap
        start_w = max(0, int(panel.cur_width))
        end_w = DETAILS_PANEL_WIDTH if target_open else 0
        start_pa = max(0.0, min(1.0, float(panel.panel_alpha)))
        start_ca = max(0.0, min(1.0, float(panel.content_alpha)))
        panel.target_width = end_w
        panel._animating = True
        frame_times: list[float] = []

        det_ov = getattr(self, "_details_overlay", None)
        copied_active = bool(panel.copied_feedback_active)
        used_overlay = bool(
            det_ov is not None and det_ov.begin(target_open, snap, is_overlay, copied_active=copied_active)
        )
        is_dock_sync = bool(used_overlay and det_ov._place_mode == "dock_sync")
        slide_ms = 240.0 if (is_dock_sync or not used_overlay) else 225.0
        # Anchor slide clock AFTER one-time overlay snapshot setup so frame 0 never skips the 80ms fade-in delay
        t0 = time.perf_counter()

        def _finish():
            self._details_slide_after_id = None
            panel._animating = False
            if self.paned._hold_right_width_during_slide:
                self.paned._hold_right_width_during_slide = False
                if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                    self.tree.set_resizing(False, resume_shimmer=True)
            if hasattr(self, "tree"):
                self.tree._sliding = False
            final_snap = self._details_slide_snap if target_open else {"mode": "hidden", "sel_sig": ()}
            self._apply_details_settled_state(target_open, final_snap, is_overlay, relayout_tree=(not is_overlay))
            if used_overlay and det_ov is not None and det_ov.active:
                tk.Misc.lift(det_ov.canvas)
                _drain_window_paint(self.root)
                det_ov.hide()
                _drain_window_paint(self.root)

            intervals_ms = [
                (frame_times[idx_f] - frame_times[idx_f - 1]) * 1000.0
                for idx_f in range(1, len(frame_times))
            ]
            if intervals_ms:
                s_iv = sorted(intervals_ms)
                n_iv = len(s_iv)
                mean_ms = sum(s_iv) / n_iv
                median_ms = s_iv[n_iv // 2] if (n_iv % 2 == 1) else 0.5 * (s_iv[n_iv // 2 - 1] + s_iv[n_iv // 2])
                p95_ms = s_iv[min(n_iv - 1, int(round(0.95 * (n_iv - 1))))]
                tot_s = max(0.001, frame_times[-1] - frame_times[0])
                fps = (len(frame_times) - 1) / tot_s
            else:
                mean_ms = median_ms = p95_ms = fps = 0.0
            self._last_details_anim_stats = {
                "target_open": target_open,
                "overlay_mode": bool(is_overlay),
                "bitmap_overlay": bool(used_overlay),
                "dock_sync": is_dock_sync,
                "frames": len(frame_times),
                "duration_ms": (time.perf_counter() - t0) * 1000.0,
                "fps": fps,
                "mean_frame_ms": mean_ms,
                "median_frame_ms": median_ms,
                "p95_frame_ms": p95_ms,
                "hold_table": False,
            }

        if used_overlay and start_w > 0:
            init_pa = 1.0 if is_dock_sync else start_pa
            det_ov.render_slide(start_w, init_pa, start_ca)
            tk.Misc.lift(det_ov.canvas)
            _drain_window_paint(self.root)

        if used_overlay:
            panel._snap = self._details_slide_snap
            panel.cur_width = start_w
            panel.panel_alpha = (1.0 if is_dock_sync else start_pa) if target_open else start_pa
            panel.content_alpha = 0.0 if (target_open and start_ca <= 0.0) else start_ca
            panel.overlay_mode = is_overlay

        def _step():
            if gen != self._details_slide_gen or not self.root.winfo_exists() or not panel.winfo_exists():
                if det_ov is not None and det_ov.active:
                    det_ov.hide()
                return
            now = time.perf_counter()
            frame_times.append(now)
            elapsed_ms = (now - t0) * 1000.0
            p = min(1.0, elapsed_ms / slide_ms)
            ease = 0.5 * (1.0 - math.cos(math.pi * p))
            cur_w = max(0, min(DETAILS_PANEL_WIDTH, int(round(start_w + (end_w - start_w) * ease))))

            if target_open:
                pa = 1.0 if is_dock_sync else min(1.0, start_pa + (1.0 - start_pa) * min(1.0, ease * 1.45))
                if elapsed_ms <= 80.0:
                    ca = max(0.0, start_ca * (1.0 - (elapsed_ms / 80.0))) if start_ca > 0 else 0.0
                else:
                    rc = min(1.0, (elapsed_ms - 80.0) / max(1.0, slide_ms - 80.0))
                    ca = 0.5 * (1.0 - math.cos(math.pi * rc))
            else:
                pa = 1.0 if is_dock_sync else max(0.0, start_pa * (1.0 - ease))
                ca = max(0.0, start_ca * max(0.0, 1.0 - (p * 0.85)))

            panel._snap = self._details_slide_snap
            panel.cur_width = cur_w
            panel.panel_alpha = pa
            panel.content_alpha = ca
            panel.overlay_mode = is_overlay

            if not used_overlay:
                self.paned.set_details(panel, cur_w, relayout=True)
                self._sync_contextual_toolbar_spacing()
                _drain_window_paint(self.root)
                if p >= 1.0:
                    _finish()
                else:
                    self._details_slide_after_id = self.root.after(1, _step)
                return

            if p >= 1.0:
                det_ov.render_slide(end_w, 1.0 if target_open else 0.0, 1.0 if target_open else 0.0)
                _drain_window_paint(self.root)
                _finish()
                return

            det_ov.render_slide(cur_w, pa, ca)
            _drain_window_paint(self.root)
            if len(frame_times) >= 2:
                det_ov.step_prebuild(self._details_slide_snap)
            if is_dock_sync:
                delay_ms = 1
            else:
                work_ms = (time.perf_counter() - now) * 1000.0
                rem_ms = max(1.0, slide_ms - (time.perf_counter() - t0) * 1000.0)
                delay_ms = max(1, min(8, int(round(min(11.5 - work_ms, rem_ms)))))
            self._details_slide_after_id = self.root.after(delay_ms, _step)

        self._details_slide_t0 = t0
        if used_overlay:
            self._details_slide_after_id = self.root.after(0, _step)
        else:
            _step()

    def _crossfade_details(self, target_snap: dict[str, Any], is_overlay: bool):
        panel = self.details_panel
        if panel is None:
            return
        self._details_slide_gen += 1
        self._details_xfade_gen += 1
        gen = self._details_xfade_gen
        for attr in ("_details_slide_after_id", "_details_xfade_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        det_ov = getattr(self, "_details_overlay", None)
        if det_ov is not None and det_ov.active:
            det_ov.hide()

        self._details_xfade_target_snap = target_snap
        self._details_xfade_swapped = False
        duration_ms = 120.0
        half_ms = duration_ms * 0.5
        t0 = time.perf_counter()

        if is_overlay != panel.overlay_mode:
            panel.overlay_mode = is_overlay
            panel._redraw_bg(force=False)

        def _step():
            if gen != self._details_xfade_gen or not self.root.winfo_exists() or not panel.winfo_exists():
                return
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if elapsed_ms < half_ms:
                p = min(1.0, elapsed_ms / half_ms)
                ca = max(0.12, 1.0 - 0.88 * p)
                panel.content_alpha = ca
                panel._redraw_fg()
            else:
                if not self._details_xfade_swapped:
                    self._details_xfade_swapped = True
                    panel._snap = self._details_xfade_target_snap
                p = min(1.0, (elapsed_ms - half_ms) / max(1.0, half_ms))
                ease = 1.0 - (1.0 - p) ** 2
                ca = 0.12 + 0.88 * ease
                panel.content_alpha = ca
                panel._redraw_fg()
            _drain_window_paint(self.root)
            if elapsed_ms >= duration_ms:
                self._details_xfade_after_id = None
                panel.content_alpha = 1.0
                panel._snap = self._details_xfade_target_snap
                panel._redraw_fg()
                _drain_window_paint(self.root)
            else:
                self._details_slide_after_id = None
                self._details_xfade_after_id = self.root.after(1, _step)

        _step()

    def _on_details_primary_action(self):
        tids = self._get_selected_task_ids()
        valid = [self.queue.get_task(tid) for tid in tids]
        valid = [t for t in valid if t is not None]
        if any(t.status == TaskStatus.DOWNLOADING for t in valid):
            self.pause_selected()
        elif any(t.status == TaskStatus.QUEUED for t in valid):
            self.start_selected()
        elif any(t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED) for t in valid):
            self.resume_selected()

    def _open_details_task_folder(self):
        tids = self._get_selected_task_ids()
        folder = ""
        if tids:
            task = self.queue.get_task(tids[0])
            if task:
                raw_dir = os.path.dirname(os.path.abspath(task.output_path)) if task.output_path else ""
                if raw_dir and os.path.exists(raw_dir):
                    folder = raw_dir
                elif hasattr(self, "settings") and hasattr(self, "_detect_category"):
                    cat = self._detect_category(task.url or "", os.path.basename(task.output_path or ""))
                    folder = self.settings.get_category_path(cat)
        if not folder or not os.path.exists(folder):
            folder = self.settings.get_download_dir() if hasattr(self, "settings") else os.getcwd()
        try:
            if sys.platform == "win32":
                os.startfile(folder)
            else:
                import subprocess

                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, folder])
        except Exception:
            pass

    def _copy_details_link(self):
        self.copy_selected_url()

    def _close_details_overlay(self):
        self._details_dismissed = True
        self._details_dismissed_overlay = True
        self._sync_contextual_toolbar(allow_animate=True)

    def toggle_details_for_selection(self, event=None):
        """Toggles the Details panel open/closed for the active selection (e.g. Enter / Double-Click on Downloading)."""
        if not self.tree.selection():
            return
        is_mouse_dbl = bool(
            event is not None
            and getattr(event, "keysym", "") not in ("Return", "KP_Enter")
            and getattr(event, "num", None) == 1
        )
        if (
            is_mouse_dbl
            and (time.monotonic() - float(getattr(self, "_details_reopened_by_select_ts", 0.0) or 0.0)) < 0.40
            and tuple(self.tree.selection()) == getattr(self, "_details_reopened_by_select_sel", ())
        ):
            self._details_reopened_by_select_ts = 0.0
            return
        self._details_reopened_by_select_ts = 0.0
        panel = getattr(self, "details_panel", None)
        currently_open = bool(panel is not None and (panel.target_width > 0 or panel.cur_width > 0))
        new_dismissed = currently_open
        self._details_dismissed = new_dismissed
        self._details_dismissed_overlay = new_dismissed
        self._sync_contextual_toolbar(allow_animate=True)

    def _on_options_saved(self, new_lang: str):
        self._manual_batch_max_concurrent_override = None
        target_lang = new_lang if new_lang in ("id", "en") else self.settings.get_language()
        prev_lang = getattr(self, "_active_lang", None)
        if target_lang != prev_lang:
            self.apply_language(target_lang)
        self.refresh_theme_surfaces()
        if hasattr(self.settings, "get_monitor_clipboard"):
            if self.settings.get_monitor_clipboard():
                if getattr(self, "_clipboard_after_id", None) is None:
                    self._start_clipboard_monitor()
            else:
                self._stop_clipboard_monitor()
        if hasattr(self.settings, "get_autoclose_progress"):
            ac_val = self.settings.get_autoclose_progress()
            for pd in list(self.progress_dialogs.values()):
                if hasattr(pd, "sync_autoclose_setting"):
                    pd.sync_autoclose_setting(ac_val)
        self._advance_slot_scheduler()

    def refresh_theme_surfaces(self):
        """Invalidates mesh/glass/motion/storage caches and refreshes panels after Settings Save."""
        try:
            AmbientMeshEngine.get_shared().invalidate_caches()
            self._refresh_sidebar_glass(force=True)
            if hasattr(self, "storage_card") and hasattr(self.storage_card, "refresh_path"):
                self.storage_card.refresh_path()
            self._refresh_right_glass(force=True)
            det = getattr(self, "details_panel", None)
            if det is not None and det.cur_width <= 0:
                det._panel_cache_key = None
                det._bg_alpha_key = None
                det._paint_state.pop("static_sig", None)
            if hasattr(self, "search_entry_capsule") and hasattr(self.search_entry_capsule, "_draw_bg"):
                self.search_entry_capsule._draw_bg()
            if hasattr(self, "tree"):
                self.tree._header_glass_key = None
                self.tree._viewport_glass_key = None
                self.tree._empty_card_key = None
                self.tree._redraw_header()
                self.tree._render_viewport()
                if is_reduced_motion():
                    self.tree._clear_all_shimmers()
                else:
                    self.tree._schedule_shimmer()
        except Exception:
            pass

    def open_options_dialog(self, initial_category: Optional[str] = None):
        drain_deferred_tk_gc()
        existing = getattr(self, "_options_dialog", None)
        if existing is not None:
            try:
                top = getattr(existing, "top", None)
                if top is not None and top.winfo_exists():
                    if initial_category:
                        existing.select_tab("save_to", move_focus=False)
                        disp_cat = get_category_display_name(get_canonical_category_key(initial_category))
                        if disp_cat in existing.categories:
                            existing.cat_var.set(disp_cat)
                            existing._on_cat_change()
                    top.deiconify()
                    top.lift()
                    top.focus_force()
                    return existing
            except Exception:
                self._options_dialog = None

        dlg = OptionsDialog(
            self.root,
            settings_manager=settings,
            on_save_callback=self._on_options_saved,
            ipc_server=getattr(self, "server", None),
        )
        self._options_dialog = dlg
        top = getattr(dlg, "top", None)
        if top is not None:
            def _clear_opt_ref(event=None, owner_top=top, owner_dlg=dlg):
                if event is None or getattr(event, "widget", None) is owner_top:
                    if getattr(self, "_options_dialog", None) is owner_dlg:
                        self._options_dialog = None
                    self._schedule_drain_pending_clipboard_url()

            try:
                top.bind("<Destroy>", _clear_opt_ref, add="+")
            except Exception:
                pass

        if initial_category:
            dlg.select_tab("save_to", move_focus=False)
            disp_cat = get_category_display_name(get_canonical_category_key(initial_category))
            if disp_cat in dlg.categories:
                dlg.cat_var.set(disp_cat)
                dlg._on_cat_change()
        return dlg

    def _on_category_double_click(self, event=None):
        selected = self.category_tree.selection()
        if not selected:
            return
        item_text = self.category_tree.item(selected[0], "text")
        cat_map = {
            "Video / Media": "Video",
            "Compressed": "Berkas Terkompresi",
            "Documents": "Dokumen",
            "Programs": "Program",
            "Music": "Musik",
        }
        cat = cat_map.get(item_text, "Video")
        self.open_options_dialog(initial_category=cat)

    def _get_page_title_for_key(self, key: str) -> str:
        key_map = {
            "all": "nav_all",
            "in_progress": "nav_in_progress",
            "finished": "nav_finished",
            "failed": "nav_failed",
            "video": "cat_video",
            "music": "cat_music",
            "pictures": "cat_pictures",
            "programs": "cat_programs",
            "documents": "cat_documents",
            "compressed": "cat_compressed",
        }
        return tr(key_map.get(key, "nav_all"))

    def _on_sidebar_item_click(self, key: str):
        self.active_category_filter = key
        for k, item in self.sidebar_items.items():
            item.set_active(k == key)
        if hasattr(self, "lbl_page_title") and self.lbl_page_title:
            self.lbl_page_title.config(text=self._get_page_title_for_key(key))
            self._update_header_layout()
        self._animate_sidebar_glide_to_active(key)
        self._tick_ui()

    def _animate_sidebar_glide_to_active(self, key: str):
        if not hasattr(self, "sidebar_glide_bar") or key not in self.sidebar_items:
            return
        target_item = self.sidebar_items[key]
        try:
            target_y = target_item.winfo_y() + 4
        except Exception:
            return

        if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                self.sidebar_glide_bar.place(x=2, y=target_y, width=3, height=24)
                self.sidebar_glide_bar.lift()
            except Exception:
                pass
            return

        try:
            start_y = self.sidebar_glide_bar.winfo_y()
        except Exception:
            start_y = target_y
        if start_y <= 0:
            start_y = target_y

        duration = 0.18
        start_time = time.perf_counter()

        def _step():
            elapsed = time.perf_counter() - start_time
            t = min(1.0, elapsed / duration)
            progress = 1.0 - (1.0 - t) ** 3  # Cubic ease-out
            cur_y = int(start_y + (target_y - start_y) * progress)
            try:
                self.sidebar_glide_bar.place(x=2, y=cur_y, width=3, height=24)
                self.sidebar_glide_bar.lift()
            except Exception:
                return
            if t < 1.0:
                self.root.after(16, _step)
            else:
                try:
                    self.sidebar_glide_bar.place(x=2, y=target_y, width=3, height=24)
                    self.sidebar_glide_bar.lift()
                except Exception:
                    pass

        _step()

    def _on_sidebar_item_double_click(self, key: str):
        cat_map = {
            "video": "Video",
            "music": "Musik",
            "pictures": "Gambar",
            "programs": "Program",
            "documents": "Dokumen",
            "compressed": "Berkas Terkompresi",
        }
        if key in cat_map:
            self.open_options_dialog(initial_category=cat_map[key])
        else:
            self.open_options_dialog()

    def open_add_url_dialog(self, prefill_url: Optional[str] = None):
        if prefill_url is not None:
            self._add_url_dialog = AddUrlDialog(
                self.root,
                on_submit=self._show_download_info_for_url,
                initial_url=str(prefill_url),
            )
            try:
                top_add = self._add_url_dialog.top
                top_add.bind(
                    "<Destroy>",
                    lambda e, t=top_add: self._schedule_drain_pending_clipboard_url() if getattr(e, "widget", None) is t else None,
                    add="+",
                )
            except Exception:
                pass
            return

        # Auto-detect clipboard URL when user opens Add URL manually
        clipboard_url = ""
        try:
            clip = self.root.clipboard_get().strip()
            if clip.startswith("http://") or clip.startswith("https://"):
                clipboard_url = clip
        except Exception:
            pass

        if not clipboard_url:
            self._add_url_dialog = AddUrlDialog(self.root, on_submit=self._show_download_info_for_url)
            try:
                top_add = self._add_url_dialog.top
                top_add.bind(
                    "<Destroy>",
                    lambda e, t=top_add: self._schedule_drain_pending_clipboard_url() if getattr(e, "widget", None) is t else None,
                    add="+",
                )
            except Exception:
                pass
        else:
            self._show_download_info_for_url(clipboard_url)

    def pause_task_by_id(self, task_id: str):
        removed_from_waiting = False
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                return
            # Defer/ignore pause once final atomic verification or ffmpeg merge is in flight
            if self._task_phases.get(task_id) == "merging":
                merge_raw = "Finishing merge, cannot pause now"
                task.resume_notice = merge_raw
                dlg_m = self.progress_dialogs.get(task_id)
                self._persist_queue(force=False)
                self._post_to_main(lambda m=merge_raw: self._show_resume_notice(m))
                if dlg_m is not None:
                    self._post_to_main(
                        lambda d=dlg_m, m=merge_raw: d.set_notice(self._translate_resume_notice(m), raw_message=m)
                    )
                self._notify_task_state_changed()
                return
            if task_id in self._waiting_slot_queue:
                self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
                removed_from_waiting = True
            if task.status in (TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.QUEUED):
                task.status = TaskStatus.PAUSED
            ev = self.stop_events.get(task_id)
            if ev is not None:
                ev.set()
            th = self.active_threads.get(task_id)
            self.task_speeds[task_id] = 0.0

        self._wait_worker_stop(th, timeout_s=0.4, task_id=task_id)
        slot_freed_now = False
        if not self._is_worker_io_active(th, task_id):
            with self._task_ctrl_lock:
                slot_freed_now = self._release_slot_locked(task_id)
            if th is not None and getattr(task, "is_stream", False):
                import gc
                gc.collect()

        if task_id in self.progress_dialogs:
            try:
                dlg = self.progress_dialogs[task_id]
                dlg.set_paused()
            except Exception:
                pass
        self._persist_queue(force=True)
        if slot_freed_now or removed_from_waiting:
            self._advance_slot_scheduler()
            self._sync_batch_waiting_notice()
        self._notify_task_state_changed()

    def _is_worker_io_active(self, th: Optional[threading.Thread], task_id: Optional[str] = None) -> bool:
        if th is None or th is threading.current_thread() or not th.is_alive():
            return False
        if task_id is not None:
            with self._task_ctrl_lock:
                return self.active_threads.get(task_id) is th
        return True

    def _wait_worker_stop(
        self,
        th: Optional[threading.Thread],
        timeout_s: float = 0.45,
        task_id: Optional[str] = None,
    ) -> None:
        if not self._is_worker_io_active(th, task_id):
            return
        if threading.current_thread() is not threading.main_thread():
            deadline_bg = time.monotonic() + max(0.02, float(timeout_s))
            while self._is_worker_io_active(th, task_id) and time.monotonic() < deadline_bg:
                rem_bg = max(0.005, min(0.02, deadline_bg - time.monotonic()))
                try:
                    th.join(timeout=rem_bg)
                except Exception:
                    break
            return
        deadline = time.monotonic() + max(0.02, float(timeout_s))
        while self._is_worker_io_active(th, task_id) and time.monotonic() < deadline:
            rem = max(0.005, min(0.015, deadline - time.monotonic()))
            try:
                th.join(timeout=rem)
            except Exception:
                break
            if not self._is_worker_io_active(th, task_id):
                break
            try:
                self._drain_main_callbacks()
                if self.root.winfo_exists():
                    self.root.update_idletasks()
            except Exception:
                break

    def _emit_still_stopping_notice(self, task: DownloadTask, dlg: Optional[DownloadProgressDialog] = None):
        busy_raw = "Still stopping, try again"
        task.resume_notice = busy_raw
        self._persist_queue(force=False)
        self._post_to_main(lambda m=busy_raw: self._show_resume_notice(m))
        if dlg is not None:
            self._post_to_main(
                lambda d=dlg, m=busy_raw: d.set_notice(self._translate_resume_notice(m), raw_message=m)
            )
        self._notify_task_state_changed()

    def resume_task_by_id(
        self,
        task_id: str,
        *,
        _pre_reserved_token: Optional[int] = None,
        _force_single: bool = True,
    ) -> bool:
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                self._notify_task_state_changed()
                return False
            # Idempotent guard against duplicate rapid Resume clicks while worker is running
            if task.status == TaskStatus.DOWNLOADING and _pre_reserved_token is None:
                cur_th = self.active_threads.get(task_id)
                cur_ev = self.stop_events.get(task_id)
                if cur_th is not None and cur_th.is_alive() and (cur_ev is None or not cur_ev.is_set()):
                    return False
            if _pre_reserved_token is None and task.status not in (
                TaskStatus.PAUSED,
                TaskStatus.FAILED,
                TaskStatus.QUEUED,
                TaskStatus.CANCELLED,
            ):
                self._notify_task_state_changed()
                return False
            prev_th = self.active_threads.get(task_id)
            prev_ev = self.stop_events.get(task_id)
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                if prev_ev is not None:
                    prev_ev.set()

        wait_stop_s = (
            min(8.5, float(getattr(self, "_stream_frag_drain_timeout_s", 8.0)) + 0.5)
            if self._task_phases.get(task_id) == "draining"
            else 1.15
        )
        self._wait_worker_stop(prev_th, timeout_s=wait_stop_s, task_id=task_id)

        queued_for_slot = False
        slot_tok = _pre_reserved_token
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task or (
                _pre_reserved_token is None
                and task.status not in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.QUEUED, TaskStatus.CANCELLED)
            ):
                if slot_tok is not None:
                    self._release_slot_locked(task_id, slot_tok)
                self._notify_task_state_changed()
                return False
            dlg = self.progress_dialogs.get(task_id)
            prev_th = self.active_threads.get(task_id)
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                if slot_tok is not None:
                    self._release_slot_locked(task_id, slot_tok)
                self._emit_still_stopping_notice(task, dlg)
                return False

            if slot_tok is None:
                cap = self.get_max_simultaneous_downloads()
                if not _force_single and len(self._reserved_slots) >= cap and task_id not in self._reserved_slots:
                    task.status = TaskStatus.QUEUED
                    task.error = None
                    if task_id not in self._waiting_slot_queue:
                        self._waiting_slot_queue.append(task_id)
                    if self._batch_total_count <= 0:
                        self._batch_started_count = len(self._reserved_slots)
                    self._batch_total_count = self._batch_started_count + len(self._waiting_slot_queue)
                    queued_for_slot = True
                else:
                    slot_tok = self._alloc_slot_locked(task_id)

            if not queued_for_slot:
                if task_id in self._waiting_slot_queue:
                    self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
                task.error = None
                # Preserve task.resume_notice (UI display Last event) & task.engine_resume_reason (engine state)
                # instead of wiping resume_notice before worker() reads prior state.
                if dlg:
                    try:
                        dlg.set_status_state("receiving")
                    except Exception:
                        pass
                saved_ranges = getattr(task, "part_ranges", None)
                if isinstance(saved_ranges, list) and len(saved_ranges) > 0:
                    conns = len(saved_ranges)
                elif getattr(task, "num_parts", 0) > 0 and (
                    getattr(task, "parts_dir", None) or getattr(task, "_needs_initial_probe_explicit", False)
                ):
                    conns = int(task.num_parts)
                else:
                    conns = settings.get_max_connections()

        if queued_for_slot:
            if dlg:
                try:
                    dlg.set_queued(tr("tip_waiting_for_slot"))
                except Exception:
                    pass
            self._persist_queue(force=True)
            self._sync_batch_waiting_notice()
            self._notify_task_state_changed()
            return True

        res_ok = self._run_task_thread(task_id, parts=conns, progress_dlg=dlg, _pre_reserved_token=slot_tok)
        return res_ok is not False

    def show_progress_selected(self) -> Optional[DownloadProgressDialog]:
        """Opens or brings to front the single DownloadProgressDialog for the selected task."""
        tid = self._get_selected_task_id()
        if not tid:
            return None
        return self.show_progress_for_task(tid)

    def show_progress_for_task(
        self,
        task_id: str,
        *,
        override_parts: Optional[int] = None,
    ) -> Optional[DownloadProgressDialog]:
        """Single-source factory enforcing at most ONE DownloadProgressDialog per task.

        If a dialog already exists for `task_id`, brings it to front and flushes deferred UI immediately.
        Otherwise creates a fresh dialog hydrated with the task's live state and attaches callbacks.
        """
        existing = self.progress_dialogs.get(task_id)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    existing.bring_to_front()
                    return existing
            except Exception:
                pass
            self.progress_dialogs.pop(task_id, None)

        task = self.queue.get_task(task_id)
        if task is None:
            return None

        part_snap = getattr(task, "latest_part_progress", None)
        if override_parts is not None and override_parts > 0:
            eff_parts = 1 if task.resume_supported is False else int(override_parts)
        elif part_snap:
            eff_parts = max(1, min(32, len(part_snap)))
        elif task.resume_supported is False:
            eff_parts = 1
        else:
            eff_parts = max(1, int(getattr(task, "num_parts", 0) or self.settings.get_max_connections() or 4))

        init_n = self._translate_resume_notice(task.resume_notice) if task.resume_notice else None
        dlg = DownloadProgressDialog(
            parent=self.root,
            task_id=task_id,
            url=task.url,
            output_path=task.output_path,
            total_bytes=int(task.total_bytes or 0),
            parts=eff_parts,
            resume_supported=task.resume_supported,
            initial_notice=init_n,
            initial_autoclose=self.settings.get_autoclose_progress(),
            initial_speed_limit_bps=int(getattr(task, "speed_limit_bps", 0) or 0),
            is_stream=bool(getattr(task, "is_stream", False)),
            on_pause=lambda tid: self.pause_task_by_id(tid),
            on_cancel=lambda tid: self.cancel_task_from_progress_dialog(tid),
            on_resume=lambda tid: self.resume_task_by_id(tid),
            on_speed_limit_change=lambda bps, t=task: setattr(t, "speed_limit_bps", int(bps or 0)),
            on_close=lambda tid: self._on_progress_dialog_closed(tid),
        )
        if init_n and task.resume_notice:
            dlg._raw_notice_text = task.resume_notice
        self.progress_dialogs[task_id] = dlg

        # Hydrate live metrics & state immediately so reopened dialogs never appear stale/blank
        curr_b = int(task.bytes_downloaded or 0)
        tot_b = int(task.total_bytes or 0)
        curr_spd = float(self.task_speeds.get(task_id, 0.0) or 0.0)
        phase = self._task_phases.get(task_id)
        if curr_b > 0 or part_snap:
            dlg.update_progress(curr_b, tot_b, curr_spd, part_progress=part_snap)
        if phase == "merging":
            dlg.set_merging()
        elif task.status == TaskStatus.PAUSED:
            dlg.set_paused()
        elif task.status == TaskStatus.QUEUED:
            cur_lang = getattr(self, "_active_lang", None)
            q_notice = tr("tip_waiting_for_slot", lang=cur_lang) if self.is_waiting_for_slot(task_id) else None
            dlg.set_queued(q_notice)
        elif task.status == TaskStatus.FAILED:
            dlg.set_failed(self._translate_user_error(task.error))
        elif task.status == TaskStatus.COMPLETED:
            dlg.set_complete(tot_b or curr_b, auto_close=False)
        elif task.status == TaskStatus.DOWNLOADING and tot_b <= 0 and curr_b <= 0:
            dlg.set_probing()
        return dlg

    def cancel_task_from_progress_dialog(self, task_id: str) -> bool:
        """Cancels an active/incomplete download from its progress dialog, respecting `confirm_on_delete`.

        Returns True if the dialog should close (cancelled or already completed), False if user declined confirmation.
        """
        task = self.queue.get_task(task_id)
        if task is None or task.status == TaskStatus.COMPLETED:
            return True
        if self.settings.get_confirm_on_delete():
            fname = os.path.basename(task.output_path) or task.url or task_id
            dlg = self.progress_dialogs.get(task_id)
            parent_win = self.root
            if dlg is not None:
                try:
                    if dlg.top.winfo_exists():
                        parent_win = dlg.top
                except Exception:
                    parent_win = self.root
            self._blocking_modal_depth += 1
            try:
                confirmed = messagebox.askyesno(
                    tr("confirm_cancel_download_title"),
                    tr("confirm_cancel_download_msg", name=fname),
                    parent=parent_win,
                )
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not confirmed:
                return False
        self.delete_task_by_id(task_id)
        self._sync_contextual_toolbar()
        return True

    def delete_task_by_id(self, task_id: str):
        removed_waiting = False
        with self._task_ctrl_lock:
            if task_id in self._waiting_slot_queue:
                self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
                removed_waiting = True
            task = self.queue.get_task(task_id)
            was_incomplete = task is not None and task.status != TaskStatus.COMPLETED
            self._task_gen[task_id] = self._task_gen.get(task_id, 0) + 1
            self._task_phases.pop(task_id, None)
            if task:
                task.status = TaskStatus.CANCELLED
            ev = self.stop_events.get(task_id)
            if ev is not None:
                ev.set()
            th = self.active_threads.get(task_id)

        self._wait_worker_stop(th, timeout_s=2.0, task_id=task_id)
        with self._task_ctrl_lock:
            freed_slot = self._release_slot_locked(task_id)

        self.queue.delete_task(task_id)
        self._cleanup_task_tracking(task_id)
        self._complete_queue = [it for it in self._complete_queue if it.get("task_id") != task_id]
        if getattr(self, "_complete_dialog", None) is not None:
            try:
                self._complete_dialog.remove_task(task_id)
            except Exception:
                pass
        if self.tree.exists(task_id):
            self.tree.delete(task_id)
        if task and task.output_path:
            abs_out = os.path.abspath(task.output_path)
            out_dir = os.path.dirname(abs_out)
            target_base = os.path.splitext(os.path.basename(abs_out))[0]
            try:
                from jpd_core.engine import _fs_path as _eng_fs_path

                # Remove task-specific part directory (.jpd_<task_id>) and merge/move temp files (long-path safe)
                candidate_dirs = set()
                if getattr(task, "parts_dir", None):
                    candidate_dirs.add(task.parts_dir)
                candidate_dirs.add(self.engine.part_dir_for_task(abs_out, task_id))
                if hasattr(self.settings, "get_temp_dir"):
                    cur_td = self.settings.get_temp_dir()
                    if cur_td:
                        candidate_dirs.add(
                            self.engine.part_dir_for_task(abs_out, task_id, temp_dir=cur_td)
                        )
                for pdir in candidate_dirs:
                    if pdir and os.path.exists(_eng_fs_path(pdir)):
                        shutil.rmtree(_eng_fs_path(pdir), ignore_errors=True)

                for tmp_suffix in (".merging.tmp", ".moving.tmp"):
                    tmp_f = os.path.join(out_dir, f".{os.path.basename(abs_out)}.{task_id}{tmp_suffix}")
                    if os.path.isfile(_eng_fs_path(tmp_f)):
                        os.remove(_eng_fs_path(tmp_f))

                # Clean partial output file on Cancel/Remove if task had not completed (never clobber another completed task's output)
                if was_incomplete and os.path.isfile(_eng_fs_path(abs_out)):
                    abs_norm = os.path.normcase(abs_out)
                    shared_completed = any(
                        other.status == TaskStatus.COMPLETED
                        and other.output_path
                        and os.path.normcase(os.path.abspath(other.output_path)) == abs_norm
                        for other in self.queue.list_tasks()
                    )
                    if not shared_completed:
                        os.remove(_eng_fs_path(abs_out))

                if os.path.isdir(out_dir):
                    for f in os.listdir(out_dir):
                        if f.startswith(f"{target_base}.") and (
                            ".part" in f
                            or f.endswith(".ytdl")
                            or "-Frag" in f
                            or (was_incomplete and f.startswith(f"{target_base}.f"))
                        ):
                            p = os.path.join(out_dir, f)
                            if os.path.exists(p):
                                os.remove(p)
            except Exception:
                pass
        self._persist_queue(force=True)
        if freed_slot or removed_waiting:
            self._advance_slot_scheduler()
            self._sync_batch_waiting_notice()
        try:
            if self.root.state() == "withdrawn":
                self.root.after(300, self._trim_memory_if_idle)
        except Exception:
            pass
        self._notify_task_state_changed()

    def _apply_probe_info_to_task(self, task_id: str, info: Optional[dict]) -> None:
        """Transfers complete non-lossy probe metadata onto DownloadTask (tri-state accept_ranges, validators, final_url)."""
        if not info or not isinstance(info, dict):
            return
        task = self.queue.get_task(task_id)
        if not task:
            return
        patch: dict[str, Any] = {}
        cl = int(info.get("content_length", 0) or 0)
        if cl > 0:
            patch["total_bytes"] = cl
        ar = info.get("accept_ranges")
        if ar is True or ar is False or ar is None:
            patch["resume_supported"] = ar
        if info.get("etag") is not None:
            patch["etag"] = info.get("etag")
        if info.get("last_modified") is not None:
            patch["last_modified"] = info.get("last_modified")
        if info.get("final_url"):
            patch["final_url"] = info.get("final_url")
        if info.get("content_encoding") is not None:
            patch["content_encoding"] = info.get("content_encoding") or ""
        if info.get("transfer_encoding") is not None:
            patch["transfer_encoding"] = info.get("transfer_encoding") or ""
        if info.get("probe_reason") is not None:
            patch["probe_reason"] = info.get("probe_reason")
        if isinstance(info.get("probed_at"), (int, float)):
            patch["probed_at"] = float(info["probed_at"])
        if patch:
            self.queue.update_task_metadata(task_id, **patch)
            if "resume_supported" in patch:
                pd = self.progress_dialogs.get(task_id)
                if pd is not None:
                    rs_val = patch["resume_supported"]
                    self._post_to_main(lambda d=pd, v=rs_val: d.set_resume_supported(v))

    def _show_download_info_for_url(
        self,
        url: str,
        *,
        from_clipboard: bool = False,
        input_guard_sec: float = 0.0,
        steal_focus: bool = True,
    ):
        raw_title = self.engine.get_filename(url)
        category = self._detect_category(url, raw_title)
        title = self._get_clean_title_with_ext(url, raw_title, category)
        is_yt = any(d in url for d in ["youtube.com", "youtu.be"])

        dlg_ref: dict[str, Any] = {}
        probe_state: dict[str, Any] = {"meta": None, "task_id": None}

        def on_action(action: DialogAction, final_url: str, final_path: str, chosen_parts: int):
            self._schedule_drain_pending_clipboard_url()
            if action == DialogAction.CANCEL:
                return

            dlg_inst = dlg_ref.get("dlg")
            current_size = dlg_inst.probed_size if dlg_inst is not None else 0
            meta = dict(dlg_inst.probe_meta) if (dlg_inst is not None and getattr(dlg_inst, "probe_meta", None)) else probe_state.get("meta")
            task_id = self.queue.add_task(url=final_url, output_path=final_path)
            probe_state["task_id"] = task_id
            task = self.queue.get_task(task_id)
            if task:
                if meta and final_url == url:
                    self._apply_probe_info_to_task(task_id, meta)
                elif current_size > 0:
                    task.total_bytes = current_size

            if action == DialogAction.START:
                prog_dlg = self.show_progress_for_task(task_id, override_parts=chosen_parts)
                tok_start = self._reserve_single_slot(task_id)
                self._run_task_thread(task_id, parts=chosen_parts, progress_dlg=prog_dlg, _pre_reserved_token=tok_start)
            elif action == DialogAction.LATER:
                if task:
                    task.status = TaskStatus.QUEUED
                    self._persist_queue(force=True)
                    self._notify_task_state_changed()

        is_susp_manual, warn_manual = self._check_file_security(title)
        tier_manual = get_filename_warning_tier(title)
        dlg = DownloadInfoDialog(
            parent=self.root,
            url=url,
            title=title,
            probed_size=0,
            category=category,
            on_action=on_action,
            is_suspicious=is_susp_manual,
            security_warning=warn_manual,
            security_severity=tier_manual,
            is_probing=not is_yt,
            input_guard_sec=input_guard_sec,
            steal_focus=steal_focus,
        )
        dlg_ref["dlg"] = dlg
        self._last_download_info_dialog = dlg
        if from_clipboard:
            self._clipboard_info_dialog = dlg
        try:
            top_info = dlg.top
            def _on_info_destroy(event=None, owner_top=top_info, owner_dlg=dlg):
                if event is None or getattr(event, "widget", None) is owner_top:
                    if getattr(self, "_clipboard_info_dialog", None) is owner_dlg:
                        self._clipboard_info_dialog = None
                    if getattr(self, "_last_download_info_dialog", None) is owner_dlg:
                        self._last_download_info_dialog = None
                    self._schedule_drain_pending_clipboard_url()
            top_info.bind("<Destroy>", _on_info_destroy, add="+")
        except Exception:
            pass

        def probe_worker():
            pinfo: dict[str, Any] = {}
            if is_yt:
                try:
                    import yt_dlp
                    ydl_opts = {"quiet": True, "skip_download": True, "no_warnings": True}
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:  # type: ignore[arg-type]
                        info = ydl.extract_info(url, download=False)
                        size = info.get("filesize") or info.get("filesize_approx") or 0
                        if not size and "formats" in info and info["formats"]:
                            for fmt in reversed(info["formats"]):
                                if fmt.get("filesize"):
                                    size = fmt["filesize"]
                                    break
                        if size > 0:
                            pinfo = {"ok": True, "content_length": int(size), "accept_ranges": True, "probed_at": time.time()}
                except Exception:
                    pass
            else:
                try:
                    _p_to, _p_ret, _p_bo = self._get_connection_preset()
                    pinfo = self.engine.probe_info(
                        url,
                        timeout=_p_to,
                        max_retries=_p_ret,
                        backoff_factor=_p_bo,
                    )
                except Exception:
                    pinfo = {}

            if pinfo:
                probe_state["meta"] = dict(pinfo)
                def apply_probe(meta=dict(pinfo)):
                    try:
                        if dlg and hasattr(dlg, "top") and dlg.top.winfo_exists():
                            dlg.update_probed_info(meta)
                        tid_created = probe_state.get("task_id")
                        if tid_created:
                            t_cur = self.queue.get_task(tid_created)
                            if t_cur and t_cur.status == TaskStatus.QUEUED and t_cur.url == url:
                                self._apply_probe_info_to_task(tid_created, meta)
                                self._persist_queue(force=False)
                    except Exception:
                        pass
                self._post_to_main(apply_probe)

        force_probe = os.environ.get("JPD_FORCE_DIALOG_PROBE") == "1"
        if force_probe or not os.environ.get("PYTEST_CURRENT_TEST"):
            threading.Thread(target=probe_worker, daemon=True).start()

    def start_download(self, url: str, folder: str, parts: Optional[int] = None):
        clean_url = validate_download_url(url)
        fname = sanitize_client_filename("", url=clean_url, default_stem="downloaded_file.bin")
        out_path = resolve_safe_output_path(folder, fname)

        active_parts = parts or settings.get_max_connections()
        task_id = self.queue.add_task(url=clean_url, output_path=out_path)
        task = self.queue.get_task(task_id)
        if task:
            task.status = TaskStatus.QUEUED
            task.num_parts = int(active_parts)
            task._needs_initial_probe_explicit = True  # type: ignore[attr-defined]
        self._persist_queue(force=True)
        self._dispatch_tasks_via_scheduler([task_id], force_single=False)
        return task_id

    def _run_task_thread(
        self,
        task_id: str,
        parts: Optional[int] = None,
        progress_dlg: Optional[DownloadProgressDialog] = None,
        *,
        _pre_reserved_token: Optional[int] = None,
    ) -> bool:
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                return False
            prev_th_chk = self.active_threads.get(task_id)
            prev_ev_chk = self.stop_events.get(task_id)
            if prev_th_chk is not None and prev_th_chk is not threading.current_thread() and prev_th_chk.is_alive():
                if prev_ev_chk is not None:
                    prev_ev_chk.set()

        wait_prev_s = (
            min(8.5, float(getattr(self, "_stream_frag_drain_timeout_s", 8.0)) + 0.5)
            if self._task_phases.get(task_id) == "draining"
            else 1.15
        )
        self._wait_worker_stop(prev_th_chk, timeout_s=wait_prev_s, task_id=task_id)

        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                return False
            prev_th = self.active_threads.get(task_id)
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                self._emit_still_stopping_notice(task, progress_dlg or self.progress_dialogs.get(task_id))
                return False

            my_slot_token = _pre_reserved_token if _pre_reserved_token is not None else self._alloc_slot_locked(task_id)
            active_parts = parts or settings.get_max_connections()
            my_gen = self._task_gen.get(task_id, 0) + 1
            self._task_gen[task_id] = my_gen
            prev_ev = self.stop_events.get(task_id)
            if prev_ev is not None:
                prev_ev.set()

            is_resuming_prior = bool(
                (task.bytes_downloaded or 0) > 0
                or getattr(task, "part_ranges", None)
                or getattr(task, "parts_dir", None)
            )
            task.status = TaskStatus.DOWNLOADING
            stop_event = threading.Event()
            self.stop_events[task_id] = stop_event
            self._task_phases[task_id] = "downloading"
            self.last_bytes[task_id] = int(task.bytes_downloaded or 0)
            self.last_time[task_id] = time.time()

        self._persist_queue(force=True)
        self._notify_task_state_changed()

        class DownloadAborted(Exception):
            pass

        progress_lock = threading.Lock()

        def _live_dlg() -> Optional[DownloadProgressDialog]:
            cur = self.progress_dialogs.get(task_id)
            if cur is not None:
                if getattr(cur, "_closed", False):
                    return None
                return cur
            if progress_dlg is not None and not getattr(progress_dlg, "_closed", False):
                return progress_dlg
            return None

        if progress_dlg:
            def _on_speed_limit(bps: int):
                task.speed_limit_bps = bps
            progress_dlg.on_speed_limit_change = _on_speed_limit

        def _is_stale() -> bool:
            return self._task_gen.get(task_id) != my_gen or getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False)

        def update_ui_progress():
            now = time.time()
            prev_b = self.last_bytes.get(task_id, int(task.bytes_downloaded or 0))
            prev_t = self.last_time.get(task_id, now)
            dt = now - prev_t
            if dt >= 0.18:
                speed = max(0.0, (task.bytes_downloaded - prev_b) / dt) if dt > 0 else 0.0
                self.task_speeds[task_id] = speed
                self.last_bytes[task_id] = task.bytes_downloaded
                self.last_time[task_id] = now
                cur_dlg = _live_dlg()
                if cur_dlg is not None:
                    part_snap = getattr(task, "latest_part_progress", None)
                    self._queue_progress_snapshot(task_id, cur_dlg, task.bytes_downloaded, task.total_bytes, speed, part_snap)

        def progress_cb(chunk_len: int):
            if _is_stale():
                return
            with progress_lock:
                if chunk_len < 0:
                    task.bytes_downloaded = 0
                    self.last_bytes[task_id] = 0
                else:
                    task.bytes_downloaded += chunk_len
                update_ui_progress()
            self._persist_queue(force=False)

        def part_cb(parts_data: list[dict]):
            if _is_stale():
                return
            with progress_lock:
                task.latest_part_progress = [dict(x) for x in parts_data]
            update_ui_progress()

        def metadata_cb(meta: dict):
            if _is_stale():
                return
            with progress_lock:
                self.queue.update_task_metadata(task_id, **meta)
                if "bytes_downloaded" in meta:
                    self.last_bytes[task_id] = int(meta["bytes_downloaded"] or 0)
            if "resume_supported" in meta:
                rs = meta.get("resume_supported")
                cur_dlg = _live_dlg()
                if cur_dlg is not None:
                    self._post_to_main(lambda v=rs: (d := _live_dlg()) and d.set_resume_supported(v))
            self._persist_queue(force=False)

        def _record_notice_state(raw_msg: str) -> None:
            task.resume_notice = raw_msg
            low_m = (raw_msg or "").lower()
            if low_m.startswith("resumed from "):
                task.engine_resume_reason = None
            elif any(k in low_m for k in ("does not support resume", "ignores range", "content-encoding", "single connection mode")):
                task.engine_resume_reason = raw_msg

        def _dispatch_notice_ui(raw_msg: str) -> None:
            def _apply_notice_ui(m=raw_msg):
                if _is_stale():
                    return
                self._show_resume_notice(m)
                d = _live_dlg()
                if d is not None:
                    try:
                        d.set_notice(self._translate_resume_notice(m), raw_message=m)
                    except Exception:
                        pass
                self._notify_task_state_changed()

            self._post_to_main(_apply_notice_ui)

        def notice_cb(raw_msg: str):
            if _is_stale():
                return
            _record_notice_state(raw_msg)
            self._persist_queue(force=False)
            _dispatch_notice_ui(raw_msg)

        slot_advance_enqueued = False

        def _free_my_slot(set_status: Optional[TaskStatus] = None, *, wake: bool = False) -> None:
            nonlocal slot_advance_enqueued
            freed_slot = False
            with self._task_ctrl_lock:
                if set_status is not None and not _is_stale():
                    task.status = set_status
                if my_slot_token is not None and self._reserved_slots.get(task_id) == my_slot_token:
                    self._reserved_slots.pop(task_id, None)
                    freed_slot = True
            if freed_slot and not slot_advance_enqueued and not (
                getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False)
            ):
                slot_advance_enqueued = True
                self._enqueue_main_callback(self._advance_slot_scheduler)
                if wake:
                    self._wake_main_callbacks()

        def _release_active_worker() -> None:
            with self._task_ctrl_lock:
                if self.active_threads.get(task_id) is threading.current_thread():
                    self.active_threads.pop(task_id, None)
            _free_my_slot(wake=True)
            if slot_advance_enqueued and not (
                getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False)
            ):
                self._wake_main_callbacks()

        def phase_cb(phase: str):
            if _is_stale():
                return
            with self._task_ctrl_lock:
                if self._task_gen.get(task_id) == my_gen:
                    self._task_phases[task_id] = phase

        def _connection_preset_params() -> tuple[tuple[float, float], int, float]:
            return self._get_connection_preset()

        def worker():
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                return
            if _is_stale() or stop_event.is_set() or task.status != TaskStatus.DOWNLOADING:
                return

            referer = self.task_referers.get(task_id, "")
            stream_url = task.url
            if "googlevideo.com" in task.url and "youtube.com" in referer:
                stream_url = referer
            elif ("tiktokcdn.com" in task.url or "byteoversea.com" in task.url or "ibytedtos.com" in task.url) and "tiktok.com" in referer:
                stream_url = referer
            elif "tiktok.com" in stream_url and "/video/" not in stream_url and "/video/" in referer:
                stream_url = referer

            url_low = stream_url.lower().split("?")[0]
            is_hls_playlist = url_low.endswith(".m3u8")
            is_stream_site = bool(
                getattr(task, "is_stream", False)
                or is_hls_playlist
                or any(d in stream_url for d in ["youtube.com", "youtu.be", "vimeo.com", "tiktok.com"])
                or any(d in referer for d in ["tiktok.com", "instagram.com"])
            )
            if is_stream_site:
                task.is_stream = True
                if not is_resuming_prior and task.resume_supported is None:
                    task.resume_supported = True
                prev_stream_bytes = int(task.bytes_downloaded or 0)
                resumed_notice_emitted = False
                drain_timeout_s = float(getattr(self, "_stream_frag_drain_timeout_s", 8.0))
                frag_session = None
                try:
                    import gc
                    import yt_dlp
                    from jpd_core.engine import _format_resume_pct
                    from jpd_core.stream_fragment import (
                        HONEST_FRAGMENT_RESTART_NOTICE,
                        UNRELIABLE_FRAGMENT_REASON,
                        YTDLP_FALLBACK_SEQUENTIAL_NOTICE,
                        StreamFragSession,
                        inspect_and_prepare_stream_resume,
                        resolve_fragment_concurrency,
                        stream_fragment_session,
                    )

                    raw_out_abs = os.path.abspath(task.output_path)
                    out_dir = os.path.dirname(raw_out_abs)
                    os.makedirs(out_dir, exist_ok=True)
                    trusted_stream_dir = verify_directory_not_reparse(out_dir)
                    raw_out_name = os.path.basename(raw_out_abs)
                    clean_stream_name = sanitize_client_filename(
                        raw_out_name,
                        url=stream_url,
                        category="Video",
                        default_stem="video",
                    )
                    out_abs = resolve_safe_output_path(out_dir, clean_stream_name)
                    task.output_path = out_abs
                    out_stem = os.path.splitext(os.path.basename(out_abs))[0] or "video"
                    safe_stem = out_stem.replace("%", "%%")

                    frag_concurrency, frag_fallback_reason = resolve_fragment_concurrency(desired=4)
                    if frag_fallback_reason and not is_resuming_prior:
                        notice_cb(YTDLP_FALLBACK_SEQUENTIAL_NOTICE)

                    def _cleanup_stream_parts(*, keep_completed_tracks: bool = False):
                        if os.path.isdir(out_dir):
                            for stale_f in os.listdir(out_dir):
                                if stale_f.startswith(f"{out_stem}.") and (
                                    ".part" in stale_f
                                    or stale_f.endswith(".ytdl")
                                    or "-Frag" in stale_f
                                    or (not keep_completed_tracks and stale_f.startswith(f"{out_stem}.f"))
                                ):
                                    try:
                                        os.remove(os.path.join(out_dir, stale_f))
                                    except Exception:
                                        pass

                    completed_tracks: dict[str, int] = {}
                    honest_track_restart = False
                    if is_resuming_prior:
                        prior_unreliable = getattr(task, "engine_resume_reason", None) == UNRELIABLE_FRAGMENT_REASON
                        completed_tracks, honest_track_restart, unreliable_reason = inspect_and_prepare_stream_resume(
                            out_dir,
                            out_stem,
                            force_unreliable=prior_unreliable,
                        )
                        task.engine_resume_reason = None
                        if honest_track_restart:
                            prev_stream_bytes = sum(completed_tracks.values())
                            task.bytes_downloaded = prev_stream_bytes
                            resumed_notice_emitted = True
                            logger.warning(
                                "Stream HD %s fragmented track unreliable (%s); keeping %d completed track(s) (%d B) and restarting incomplete track",
                                task_id,
                                unreliable_reason,
                                len(completed_tracks),
                                prev_stream_bytes,
                            )
                            notice_cb(HONEST_FRAGMENT_RESTART_NOTICE)
                            cur_dlg = _live_dlg()
                            if cur_dlg is not None:
                                pb_r = prev_stream_bytes
                                tb_r = int(task.total_bytes or 0)
                                self._post_to_main(lambda b=pb_r, t=tb_r: (dl := _live_dlg()) and dl.update_progress(b, t, 0.0))
                        else:
                            part_disk_bytes = 0
                            if os.path.isdir(out_dir):
                                for pf in os.listdir(out_dir):
                                    if pf.startswith(f"{out_stem}.") and pf.endswith(".part") and "-Frag" not in pf:
                                        pfull = os.path.join(out_dir, pf)
                                        if os.path.isfile(pfull):
                                            try:
                                                part_disk_bytes += os.path.getsize(pfull)
                                            except OSError:
                                                pass
                            on_disk_total_partial = sum(completed_tracks.values()) + part_disk_bytes
                            if on_disk_total_partial > 0:
                                prev_stream_bytes = on_disk_total_partial
                                task.bytes_downloaded = max(int(task.bytes_downloaded or 0), on_disk_total_partial)
                            elif completed_tracks:
                                prev_stream_bytes = max(prev_stream_bytes, sum(completed_tracks.values()))

                    def _on_drained_fragment_bytes(exact_track_bytes: int):
                        total_drained = sum(completed_tracks.values()) + int(exact_track_bytes)
                        task.bytes_downloaded = max(int(task.bytes_downloaded or 0), total_drained)
                        if task.total_bytes and task.bytes_downloaded > task.total_bytes:
                            task.total_bytes = task.bytes_downloaded

                    frag_session = StreamFragSession(
                        stop_event=stop_event,
                        is_cancelled_fn=lambda: _is_stale() or task.status == TaskStatus.CANCELLED,
                        drain_timeout_s=drain_timeout_s,
                        abort_exc_cls=DownloadAborted,
                        on_draining_start=lambda: phase_cb("draining"),
                        on_drained_bytes=_on_drained_fragment_bytes,
                    )

                    stream_track_labels: dict[str, str] = {}
                    last_stream_ui_t = 0.0

                    def _infer_stream_track_name(fn: str, d_info: Optional[dict], idx: int) -> str:
                        if fn and fn in stream_track_labels:
                            return stream_track_labels[fn]
                        info_d = d_info if isinstance(d_info, dict) else {}
                        vc = str(info_d.get("vcodec") or "").lower()
                        ac = str(info_d.get("acodec") or "").lower()
                        low_fn = os.path.basename(fn).lower() if fn else ""
                        if (vc and vc != "none" and (not ac or ac == "none")) or ".f13" in low_fn or "video" in low_fn:
                            lbl = tr("prog_track_video")
                        elif (ac and ac != "none" and (not vc or vc == "none")) or low_fn.endswith((".m4a", ".webm", ".aac", ".opus")) or "audio" in low_fn:
                            lbl = tr("prog_track_audio")
                        elif idx == 1:
                            lbl = tr("prog_track_video")
                        elif idx == 2:
                            lbl = tr("prog_track_audio")
                        else:
                            lbl = tr("prog_track_stream", idx=idx)
                        if fn:
                            stream_track_labels[fn] = lbl
                        return lbl

                    def _build_stream_track_rows(
                        cur_fn_arg: str,
                        cur_dl_arg: int,
                        cur_tot_arg: int,
                        cur_status: str,
                        info_d: Optional[dict],
                    ) -> list[dict]:
                        rows_out: list[dict] = []
                        seen: set[str] = set()
                        idx_c = 1
                        for fn_k, sz_k in completed_tracks.items():
                            seen.add(fn_k)
                            rows_out.append({
                                "id": idx_c,
                                "name": _infer_stream_track_name(fn_k, None, idx_c),
                                "downloaded": int(sz_k),
                                "total": int(sz_k),
                                "status": "done",
                            })
                            idx_c += 1
                        if cur_fn_arg and cur_fn_arg not in seen:
                            rows_out.append({
                                "id": idx_c,
                                "name": _infer_stream_track_name(cur_fn_arg, info_d, idx_c),
                                "downloaded": int(cur_dl_arg),
                                "total": int(cur_tot_arg),
                                "status": cur_status,
                            })
                        elif not rows_out:
                            rows_out.append({
                                "id": 1,
                                "name": _infer_stream_track_name(cur_fn_arg, info_d, 1),
                                "downloaded": int(cur_dl_arg),
                                "total": int(cur_tot_arg),
                                "status": cur_status,
                            })
                        return rows_out

                    def ydl_hook(d):
                        nonlocal resumed_notice_emitted, last_stream_ui_t
                        if frag_session.should_abort_in_hook(is_paused_status=(task.status == TaskStatus.PAUSED)):
                            raise DownloadAborted("Download stopped by user")
                        if stop_event.is_set() or task.status == TaskStatus.PAUSED:
                            return

                        cur_fn = os.path.abspath(d.get("filename") or "") if d.get("filename") else ""
                        done_other_bytes = sum(sz for fn, sz in completed_tracks.items() if fn != cur_fn)
                        info_d = d.get("info_dict") if isinstance(d.get("info_dict"), dict) else None

                        if d.get("status") == "downloading":
                            cur_total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
                            cur_dl = int(d.get("downloaded_bytes") or 0)
                            combined_dl = done_other_bytes + cur_dl
                            combined_tot = (done_other_bytes + cur_total) if cur_total > 0 else int(task.total_bytes or 0)

                            if is_resuming_prior and not resumed_notice_emitted:
                                resumed_notice_emitted = True
                                task.resume_supported = True
                                tot_hint = max(combined_tot, int(task.total_bytes or 0))
                                if prev_stream_bytes > 0 and tot_hint > prev_stream_bytes:
                                    pct_s = _format_resume_pct(prev_stream_bytes, tot_hint)
                                    logger.info("Resuming Stream HD %s from %s/%s (%s%%)", task_id, prev_stream_bytes, tot_hint, pct_s)
                                    notice_cb(f"Resumed from {pct_s}%")
                                elif prev_stream_bytes > 0:
                                    logger.info("Resuming Stream HD %s from %s bytes", task_id, prev_stream_bytes)
                                    notice_cb("Resumed from partial stream")

                            if (
                                is_resuming_prior
                                and not honest_track_restart
                                and d.get("fragment_index")
                                and not completed_tracks
                                and cur_dl < prev_stream_bytes
                            ):
                                candidate_dl = min(max(combined_tot, prev_stream_bytes + cur_dl), prev_stream_bytes + cur_dl)
                            else:
                                candidate_dl = combined_dl
                            floor_b = max(int(task.bytes_downloaded or 0), prev_stream_bytes if is_resuming_prior else 0)
                            task.bytes_downloaded = max(floor_b, int(candidate_dl))
                            if combined_tot > 0:
                                task.total_bytes = max(int(task.total_bytes or 0), int(combined_tot), int(task.bytes_downloaded))

                            speed = d.get("speed") or 0.0
                            self.task_speeds[task_id] = float(speed)
                            now_s = time.monotonic()
                            cur_dlg = _live_dlg()
                            if cur_dlg is not None and (now_s - last_stream_ui_t >= 0.18 or last_stream_ui_t == 0.0):
                                last_stream_ui_t = now_s
                                track_rows = _build_stream_track_rows(cur_fn, cur_dl, cur_total, "receiving", info_d)
                                self._queue_progress_snapshot(
                                    task_id, cur_dlg, task.bytes_downloaded, task.total_bytes, float(speed), track_rows
                                )
                        elif d.get("status") == "finished":
                            if cur_fn and os.path.isfile(cur_fn):
                                try:
                                    completed_tracks[cur_fn] = os.path.getsize(cur_fn)
                                except Exception:
                                    pass
                            done_sum = sum(completed_tracks.values())
                            if done_sum > 0:
                                task.bytes_downloaded = max(int(task.bytes_downloaded or 0), done_sum)
                                task.total_bytes = max(int(task.total_bytes or 0), done_sum)
                            cur_dlg = _live_dlg()
                            if cur_dlg is not None:
                                track_rows = _build_stream_track_rows(cur_fn, completed_tracks.get(cur_fn, 0), completed_tracks.get(cur_fn, 0), "done", info_d)
                                curr_b = task.bytes_downloaded
                                tot_b = task.total_bytes
                                self._post_to_main(
                                    lambda b=curr_b, t=tot_b, trs=track_rows: (dl := _live_dlg()) and dl.update_progress(
                                        b, t, 0.0, part_progress=trs
                                    )
                                )

                    def ydl_pp_hook(d):
                        if _is_stale() or task.status == TaskStatus.CANCELLED:
                            return
                        if d.get("status") == "started":
                            phase_cb("merging")
                            if _live_dlg() is not None:
                                def _set_merging_ui():
                                    if _is_stale():
                                        return
                                    dl = _live_dlg()
                                    if dl is not None:
                                        try:
                                            dl.set_merging()
                                        except Exception:
                                            pass
                                self._post_to_main(_set_merging_ui)

                    headers = {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
                        "Referer": "https://www.tiktok.com/" if ("tiktok.com" in stream_url or "tiktok.com" in referer) else "https://www.google.com/",
                    }

                    def _build_ydl_opts(*, continuedl_flag: bool, overwrites_flag: bool, strict_fragments: bool = False) -> dict:
                        _req_to, _req_retries, _req_bo = _connection_preset_params()
                        opts_out = {
                            "outtmpl": os.path.join(out_dir, f"{safe_stem}.%(ext)s"),
                            "http_headers": headers,
                            "continuedl": continuedl_flag,
                            "overwrites": overwrites_flag,
                            "skip_unavailable_fragments": not strict_fragments,
                            "retries": _req_retries,
                            "fragment_retries": 0 if strict_fragments else _req_retries,
                            # Prioritize H.264 (avc1) video + AAC (mp4a) audio so video displays perfectly on Windows
                            "format": (
                                "bestvideo[vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
                                "bestvideo[vcodec^=avc1]+bestaudio/"
                                "best[vcodec^=avc1]/"
                                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                                "best"
                            ),
                            "merge_output_format": "mp4",
                            # Version-guarded 4x fragment concurrency (falls back to 1 when yt-dlp is outside tested range)
                            "concurrent_fragment_downloads": frag_concurrency,
                            "socket_timeout": min(float(_req_to[1]), max(2.0, drain_timeout_s + 1.5)),
                            "buffersize": 1024 * 64,
                            "progress_hooks": [ydl_hook],
                            "postprocessor_hooks": [ydl_pp_hook],
                            "quiet": True,
                            "no_warnings": True,
                        }
                        cur_speed_limit = int(getattr(task, "speed_limit_bps", 0) or 0)
                        if cur_speed_limit > 0:
                            opts_out["ratelimit"] = cur_speed_limit
                        return opts_out

                    def _run_ydl(continuedl_flag: bool, overwrites_flag: bool, *, strict_fragments: bool = False):
                        opts = _build_ydl_opts(
                            continuedl_flag=continuedl_flag,
                            overwrites_flag=overwrites_flag,
                            strict_fragments=strict_fragments,
                        )
                        with stream_fragment_session(frag_session):
                            with yt_dlp.YoutubeDL(opts) as ydl:
                                info_res = ydl.extract_info(stream_url, download=True)
                                in_merge = self._task_phases.get(task_id) == "merging"
                                if (not in_merge and (stop_event.is_set() or task.status == TaskStatus.PAUSED)) or _is_stale() or task.status == TaskStatus.CANCELLED:
                                    raise DownloadAborted("Download stopped by user")
                                return info_res, ydl.prepare_filename(info_res) if info_res else None

                    gc.collect()
                    try:
                        info, prepared_name = _run_ydl(
                            continuedl_flag=True,
                            overwrites_flag=False,
                            strict_fragments=bool(is_resuming_prior),
                        )
                    except DownloadAborted:
                        raise
                    except Exception as resume_exc:
                        gc.collect()
                        if not is_resuming_prior or stop_event.is_set() or _is_stale() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
                            raise
                        logger.warning("Stream HD resume failed for %s (%s); restarting from 0%%", task_id, resume_exc)
                        _cleanup_stream_parts(keep_completed_tracks=False)
                        completed_tracks.clear()
                        self._task_phases[task_id] = "downloading"
                        task.resume_supported = False
                        task.bytes_downloaded = 0
                        prev_stream_bytes = 0
                        notice_cb("Stream HD source cannot resume, restarting")
                        info, prepared_name = _run_ydl(continuedl_flag=False, overwrites_flag=True, strict_fragments=False)

                    if info and prepared_name:
                        downloaded_file = prepared_name
                        if not os.path.exists(downloaded_file):
                            base_stem, _ = os.path.splitext(downloaded_file)
                            for ext in [".mp4", ".mkv", ".webm", ".ts"]:
                                if os.path.exists(f"{base_stem}{ext}"):
                                    downloaded_file = f"{base_stem}{ext}"
                                    break
                        task.output_path = downloaded_file
                        if os.path.exists(downloaded_file):
                            verify_existing_file_in_dir(
                                downloaded_file,
                                trusted_stream_dir,
                                expected_dir_path=out_dir,
                            )
                            apply_mark_of_the_web(
                                downloaded_file,
                                host_url=stream_url,
                                referrer_url=referer,
                            )
                            task.total_bytes = os.path.getsize(downloaded_file)
                            task.bytes_downloaded = task.total_bytes
                    if _is_stale():
                        return
                    _free_my_slot(TaskStatus.COMPLETED)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)
                    _release_active_worker()
                    self._on_download_complete(task, _live_dlg())
                except DownloadAborted:
                    if self._task_gen.get(task_id) == my_gen:
                        if (
                            frag_session is not None
                            and frag_session.draining_pause
                            and frag_session.drain_consistent is False
                            and task.status == TaskStatus.PAUSED
                        ):
                            task.engine_resume_reason = "fragmented_stream_unreliable"
                        if self._task_phases.get(task_id) == "draining":
                            self._task_phases[task_id] = "downloading"
                        _free_my_slot()
                        self.task_speeds[task_id] = 0.0
                        self._persist_queue(force=True)

                        def _finish_paused_stream():
                            if not _is_stale():
                                d = _live_dlg()
                                if task.status == TaskStatus.PAUSED and d is not None:
                                    try:
                                        d.set_paused()
                                    except Exception:
                                        pass
                            self._advance_slot_scheduler()
                            self._notify_task_state_changed()

                        self._enqueue_main_callback(_finish_paused_stream)
                        _release_active_worker()
                        self._wake_main_callbacks()
                    return
                except Exception as e:
                    if _is_stale():
                        return
                    if stop_event.is_set() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
                        _free_my_slot()
                        self.task_speeds[task_id] = 0.0
                        self._persist_queue(force=True)
                        _release_active_worker()
                        return
                    safe_stream_err = log_download_error(
                        logger,
                        "Stream download failed",
                        e,
                        url=task.url,
                        task_id=task_id,
                    )
                    task.error = safe_stream_err
                    _free_my_slot(TaskStatus.FAILED)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)

                    def _finish_failed_stream(err=safe_stream_err):
                        self._advance_slot_scheduler()
                        d = _live_dlg()
                        if not _is_stale() and d is not None:
                            try:
                                d.set_failed(self._translate_user_error(err))
                            except Exception:
                                pass
                        self._notify_task_state_changed()

                    self._enqueue_main_callback(_finish_failed_stream)
                    _release_active_worker()
                    self._wake_main_callbacks()
            else:
                if getattr(task, "_needs_initial_probe_explicit", False):
                    task._needs_initial_probe_explicit = False  # type: ignore[attr-defined]
                    if _live_dlg() is not None:
                        self._post_to_main(lambda: (d := _live_dlg()) and d.set_probing())
                    try:
                        _p_to, _p_ret, _p_bo = _connection_preset_params()
                        pinfo_init = self.engine.probe_info(
                            task.url,
                            timeout=_p_to,
                            max_retries=_p_ret,
                            backoff_factor=_p_bo,
                            stop_event=stop_event,
                        )
                        if not _is_stale() and not stop_event.is_set():
                            self._apply_probe_info_to_task(task_id, pinfo_init)
                    except Exception:
                        pass
                    if _is_stale() or stop_event.is_set() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
                        return

                req_headers = dict(self.task_headers.get(task_id) or {})
                if any(k in task.url for k in ["tiktokcdn.com", "byteoversea.com", "ibytedtos.com"]) or "tiktok.com" in referer:
                    if "Referer" not in req_headers:
                        req_headers["Referer"] = "https://www.tiktok.com/"
                    if "User-Agent" not in req_headers:
                        req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"

                engine_prior_reason = getattr(task, "engine_resume_reason", None)
                if not engine_prior_reason and task.resume_notice and "restarting" in task.resume_notice.lower():
                    engine_prior_reason = task.resume_notice
                resume_state = {
                    "final_url": task.final_url,
                    "etag": task.etag,
                    "last_modified": task.last_modified,
                    "content_encoding": getattr(task, "content_encoding", None),
                    "transfer_encoding": getattr(task, "transfer_encoding", None),
                    "total_bytes": task.total_bytes,
                    "bytes_downloaded": task.bytes_downloaded,
                    "resume_supported": task.resume_supported,
                    "num_parts": task.num_parts,
                    "parts_dir": task.parts_dir,
                    "part_ranges": task.part_ranges,
                    "resume_notice": engine_prior_reason,
                    "probe_reason": getattr(task, "probe_reason", None),
                    "probed_at": getattr(task, "probed_at", None),
                }
                req_timeout, req_retries, req_backoff = _connection_preset_params()
                active_temp_dir = (self.settings.get_temp_dir() or None) if hasattr(self.settings, "get_temp_dir") else None
                try:
                    res: DownloadResult = self.engine.download(
                        task.url,
                        task.output_path,
                        num_parts=active_parts,
                        progress_callback=progress_cb,
                        stop_event=stop_event,
                        headers=req_headers,
                        known_size=task.total_bytes if (task.total_bytes > 0 and not is_resuming_prior) else None,
                        part_progress_callback=part_cb,
                        speed_limit_bps=getattr(task, "speed_limit_bps", 0),
                        speed_limit_provider=lambda t=task: int(getattr(t, "speed_limit_bps", 0) or 0),
                        task_id=task_id,
                        resume_state=resume_state,
                        metadata_callback=metadata_cb,
                        notice_callback=notice_cb,
                        phase_callback=phase_cb,
                        timeout=req_timeout,
                        max_retries=req_retries,
                        backoff_factor=req_backoff,
                        temp_dir=active_temp_dir,
                    )
                except Exception as unexpected_exc:
                    safe_unexp = log_download_error(
                        logger,
                        "Unexpected download worker error",
                        unexpected_exc,
                        url=task.url,
                        task_id=task_id,
                    )
                    res = DownloadResult(
                        success=False,
                        output_path=task.output_path,
                        bytes_downloaded=int(task.bytes_downloaded or 0),
                        num_parts=int(active_parts),
                        error=safe_unexp,
                    )

                if self._task_gen.get(task_id) != my_gen:
                    return

                self._task_phases.pop(task_id, None)
                meta_patch = {
                    "final_url": res.final_url or task.final_url,
                    "etag": res.etag if res.etag is not None else task.etag,
                    "last_modified": res.last_modified if res.last_modified is not None else task.last_modified,
                    "content_encoding": getattr(res, "content_encoding", None) if getattr(res, "content_encoding", None) is not None else getattr(task, "content_encoding", None),
                    "transfer_encoding": getattr(res, "transfer_encoding", None) if getattr(res, "transfer_encoding", None) is not None else getattr(task, "transfer_encoding", None),
                    "num_parts": res.num_parts or task.num_parts,
                    "parts_dir": res.parts_dir if res.parts_dir is not None else task.parts_dir,
                    "part_ranges": res.part_ranges if res.part_ranges is not None else task.part_ranges,
                    "probe_reason": getattr(res, "probe_reason", None) if getattr(res, "probe_reason", None) is not None else getattr(task, "probe_reason", None),
                    "probed_at": getattr(res, "probed_at", None) if getattr(res, "probed_at", None) is not None else getattr(task, "probed_at", None),
                }
                if res.resume_supported is not None:
                    meta_patch["resume_supported"] = res.resume_supported
                self.queue.update_task_metadata(task_id, **meta_patch)
                pending_ui_notices: list[str] = []
                if res.notice and res.notice != task.resume_notice:
                    _record_notice_state(res.notice)
                    pending_ui_notices.append(res.notice)

                if stop_event.is_set() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED) or (not res.success and "stopped" in (res.error or "").lower()):
                    if res.bytes_downloaded >= 0 and (res.parts_dir or res.bytes_downloaded > 0):
                        task.bytes_downloaded = res.bytes_downloaded
                    _free_my_slot(TaskStatus.PAUSED if task.status == TaskStatus.DOWNLOADING else None)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)

                    def _finish_paused_http(notices=tuple(pending_ui_notices)):
                        if not _is_stale():
                            d = _live_dlg()
                            for nm in notices:
                                self._show_resume_notice(nm)
                                if d is not None:
                                    try:
                                        d.set_notice(self._translate_resume_notice(nm), raw_message=nm)
                                    except Exception:
                                        pass
                            if task.status == TaskStatus.PAUSED and d is not None:
                                try:
                                    d.set_paused()
                                except Exception:
                                    pass
                        self._notify_task_state_changed()

                    self._enqueue_main_callback(_finish_paused_http)
                    _release_active_worker()
                    self._wake_main_callbacks()
                    return

                if res.success:
                    task.bytes_downloaded = res.bytes_downloaded
                    task.total_bytes = res.bytes_downloaded
                    task.parts_dir = None
                    task.part_ranges = None
                    _free_my_slot(TaskStatus.COMPLETED)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)
                    for nm in pending_ui_notices:
                        _dispatch_notice_ui(nm)
                    _release_active_worker()
                    self._on_download_complete(task, _live_dlg())
                else:
                    safe_http_err = (
                        res.error
                        if (res.error and not contains_sensitive_or_raw_details(res.error))
                        else log_download_error(
                            logger,
                            "HTTP download failed",
                            res.error or "Download failed",
                            url=task.url,
                            task_id=task_id,
                        )
                    )
                    task.error = safe_http_err
                    if res.bytes_downloaded >= 0:
                        task.bytes_downloaded = res.bytes_downloaded
                    self.task_speeds[task_id] = 0.0
                    if safe_http_err and (
                        "disk full" in safe_http_err.lower()
                        or "insufficient disk space" in safe_http_err.lower()
                        or "not enough disk space" in safe_http_err.lower()
                    ):
                        _record_notice_state(safe_http_err)
                        pending_ui_notices.append(safe_http_err)
                    _free_my_slot(TaskStatus.FAILED)
                    self._persist_queue(force=True)

                    def _finish_failed_http(err=str(safe_http_err or ""), notices=tuple(pending_ui_notices)):
                        self._advance_slot_scheduler()
                        if not _is_stale():
                            d = _live_dlg()
                            for nm in notices:
                                self._show_resume_notice(nm)
                                if d is not None:
                                    try:
                                        d.set_notice(self._translate_resume_notice(nm), raw_message=nm)
                                    except Exception:
                                        pass
                            if d is not None:
                                try:
                                    d.set_failed(self._translate_user_error(err))
                                except Exception:
                                    pass
                        self._notify_task_state_changed()

                    self._enqueue_main_callback(_finish_failed_http)
                    _release_active_worker()
                    self._wake_main_callbacks()

        if not hasattr(self, "_live_worker_threads"):
            self._live_worker_threads: set[threading.Thread] = set()

        def _worker_entry():
            try:
                worker()
            finally:
                _release_active_worker()
                with self._task_ctrl_lock:
                    if hasattr(self, "_live_worker_threads"):
                        self._live_worker_threads.discard(threading.current_thread())

        th = threading.Thread(target=_worker_entry, daemon=True)
        with self._task_ctrl_lock:
            self.active_threads[task_id] = th
            self._live_worker_threads.add(th)
        th.start()
        return True

    def _is_blocking_modal_open(self) -> bool:
        if getattr(self, "_blocking_modal_depth", 0) > 0:
            return True
        complete_top = getattr(getattr(self, "_complete_dialog", None), "top", None)
        try:
            cur_grab = self.root.grab_current()
            if cur_grab is not None and cur_grab.winfo_exists():
                grab_top = cur_grab.winfo_toplevel()
                if grab_top is not self.root and grab_top is not complete_top and grab_top.winfo_exists():
                    return True
        except Exception:
            pass
        progress_tops = {
            getattr(pd, "top", None)
            for pd in getattr(self, "progress_dialogs", {}).values()
            if getattr(pd, "top", None) is not None
        }
        try:
            for w in self.root.winfo_children():
                if not isinstance(w, tk.Toplevel) or not w.winfo_exists():
                    continue
                if w is complete_top or w in progress_tops:
                    continue
                try:
                    if w.wm_overrideredirect():
                        continue
                    if w.state() != "withdrawn":
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        return False

    def _on_complete_dialog_closed(self):
        self._complete_dialog = None
        if self._complete_queue:
            self._schedule_complete_pump(40)

    def _schedule_complete_pump(self, delay_ms: int = 200):
        if self._complete_wait_after_id is not None:
            try:
                self.root.after_cancel(self._complete_wait_after_id)
            except Exception:
                pass
            self._complete_wait_after_id = None
        try:
            if self.root.winfo_exists():
                self._complete_wait_after_id = self.root.after(max(10, int(delay_ms)), self._pump_complete_queue)
        except Exception:
            pass

    def _pump_complete_queue(self):
        if self._complete_wait_after_id is not None:
            self._complete_wait_after_id = None
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return

        # Filter out any completed tasks that were removed before dialog presentation
        self._complete_queue = [
            it for it in self._complete_queue
            if it.get("task_id") is None or self.queue.get_task(it["task_id"]) is not None
        ]

        dlg = getattr(self, "_complete_dialog", None)
        if dlg is not None:
            dlg_top = getattr(dlg, "top", None)
            if dlg_top is not None and dlg_top.winfo_exists():
                for item in self._complete_queue:
                    dlg.enqueue_item(item)
                self._complete_queue.clear()
                return
            self._complete_dialog = None

        if not self._complete_queue:
            return
        if not self.settings.get_show_complete_dialog():
            self._complete_queue.clear()
            return
        if self._is_blocking_modal_open():
            self._schedule_complete_pump(200)
            return

        batch = list(self._complete_queue)
        self._complete_queue.clear()
        first = batch[0]
        created = DownloadCompleteDialog(
            parent=self.root,
            title=first["title"],
            output_path=first["output_path"],
            total_bytes=first["total_bytes"],
            task_id=first.get("task_id"),
            items=batch,
            on_close=self._on_complete_dialog_closed,
        )
        if created is not None and hasattr(created, "top"):
            self._complete_dialog = created

    def _enqueue_main_callback(self, fn: Any, *, drop_on_shutdown: bool = True) -> bool:
        """Non-blocking O(1) enqueue into _main_cb_queue; returns True if a wakeup should be attempted."""
        if getattr(self, "_is_destroyed", False) or getattr(self, "_shutting_down", False) or not getattr(self, "root", None):
            return False
        with self._main_cb_lock:
            was_empty = not bool(self._main_cb_queue)
            skip_wakeup = time.monotonic() < getattr(self, "_no_mainloop_until", 0.0)
            if len(self._main_cb_queue) == self._main_cb_queue.maxlen:
                import logging
                logging.getLogger(__name__).warning("Main-thread callback fallback queue full; dropping oldest callback")
            self._main_cb_queue.append((fn, drop_on_shutdown))
            return was_empty and not skip_wakeup

    def _wake_main_callbacks(self) -> None:
        if getattr(self, "_is_destroyed", False) or getattr(self, "_shutting_down", False) or not getattr(self, "root", None):
            return
        with self._main_cb_lock:
            if not self._main_cb_queue or time.monotonic() < getattr(self, "_no_mainloop_until", 0.0):
                return
        try:
            self.root.after(0, self._drain_main_callbacks)
        except Exception as exc:
            if isinstance(exc, RuntimeError) and "main loop" in str(exc).lower():
                with self._main_cb_lock:
                    self._no_mainloop_until = time.monotonic() + 2.5

    def _post_to_main(self, fn: Any, *, drop_on_shutdown: bool = True) -> None:
        """Schedules a callback on the main Tk thread with a lock-protected FIFO queue fallback.

        When Tk is pumped via root.update() instead of mainloop() (or during startup/teardown),
        worker-thread root.after(0, ...) raises RuntimeError ('main thread is not in main loop');
        enqueueing onto _main_cb_queue preserves execution until _tick_ui() runs, and safely
        flushes or discards pending items during shutdown.
        """
        if getattr(self, "_is_destroyed", False) or getattr(self, "_shutting_down", False) or not getattr(self, "root", None):
            return
        if threading.current_thread() is threading.main_thread():
            self._drain_main_callbacks()
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                return
            try:
                fn()
            except Exception:
                pass
            return
        if self._enqueue_main_callback(fn, drop_on_shutdown=drop_on_shutdown):
            self._wake_main_callbacks()

    def _queue_progress_snapshot(
        self,
        task_id: str,
        dlg: DownloadProgressDialog,
        bytes_downloaded: int,
        total_bytes: int,
        speed_bps: float,
        part_progress: Optional[list[dict]],
    ) -> None:
        """Coalesces progress snapshots from any number of worker threads into a single shared 5 Hz main-thread flush timer."""
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        with self._progress_flush_lock:
            self._dirty_progress_snapshots[task_id] = (dlg, bytes_downloaded, total_bytes, speed_bps, part_progress)
            need_start = self._progress_flush_timer_id is None
        if need_start:
            self._post_to_main(self._ensure_shared_progress_timer)

    def _ensure_shared_progress_timer(self) -> None:
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        with self._progress_flush_lock:
            if self._progress_flush_timer_id is not None:
                return
            if not self._dirty_progress_snapshots:
                return
            self._progress_flush_timer_id = self.root.after(
                self._progress_flush_interval_ms,
                self._flush_progress_dialogs_tick,
            )

    def _flush_progress_dialogs_tick(self, *, from_drain: bool = False) -> None:
        if not from_drain:
            with self._progress_flush_lock:
                self._progress_flush_timer_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            with self._progress_flush_lock:
                self._dirty_progress_snapshots.clear()
            return
        with self._progress_flush_lock:
            if not self._dirty_progress_snapshots:
                return
            batch = list(self._dirty_progress_snapshots.items())
            self._dirty_progress_snapshots.clear()
        for _tid, (dlg, b, t, spd, parts_snap) in batch:
            try:
                if dlg.top.winfo_exists():
                    dlg.update_progress(b, t, spd, part_progress=parts_snap)
            except Exception:
                pass
        # Keep the single shared timer alive ONLY while at least one open dialog is actively downloading
        has_active_dlg = False
        for tid_k, pd in list(self.progress_dialogs.items()):
            try:
                if pd.top.winfo_exists() and getattr(pd, "_state_key", "") in ("receiving", "probing", "merging"):
                    tk_obj = self.queue.get_task(tid_k)
                    if tk_obj is not None and tk_obj.status == TaskStatus.DOWNLOADING:
                        has_active_dlg = True
                        break
            except Exception:
                pass
        if has_active_dlg:
            try:
                if self.root.winfo_exists():
                    with self._progress_flush_lock:
                        if self._progress_flush_timer_id is None:
                            self._progress_flush_timer_id = self.root.after(
                                self._progress_flush_interval_ms,
                                self._flush_progress_dialogs_tick,
                            )
            except Exception:
                pass

    def _drain_main_callbacks(self) -> None:
        self._flush_progress_dialogs_tick(from_drain=True)
        while True:
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                self._flush_main_callbacks_on_shutdown()
                return
            with self._main_cb_lock:
                if not self._main_cb_queue:
                    break
                entry = self._main_cb_queue.popleft()
            fn, drop_on_shutdown = entry if isinstance(entry, tuple) and len(entry) == 2 else (entry, True)
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                if not drop_on_shutdown:
                    try:
                        fn()
                    except Exception:
                        pass
                continue
            try:
                fn()
            except Exception:
                pass

    def _flush_main_callbacks_on_shutdown(self) -> None:
        """Executes essential state callbacks marked drop_on_shutdown=False and clears UI callbacks."""
        with self._main_cb_lock:
            pending = list(self._main_cb_queue)
            self._main_cb_queue.clear()
        for entry in pending:
            fn, drop_on_shutdown = entry if isinstance(entry, tuple) and len(entry) == 2 else (entry, True)
            if not drop_on_shutdown:
                try:
                    fn()
                except Exception:
                    pass

    def _on_download_complete(self, task: DownloadTask, progress_dlg: Optional[DownloadProgressDialog] = None):
        def show_complete():
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                return
            drain_deferred_tk_gc()
            self._sync_contextual_toolbar()
            active_dlg = self.progress_dialogs.get(task.task_id)
            if active_dlg is None and progress_dlg is not None and not getattr(progress_dlg, "_closed", False):
                active_dlg = progress_dlg
            should_auto_close = bool(self.settings.get_autoclose_progress())
            if active_dlg:
                if hasattr(active_dlg, "should_autoclose"):
                    should_auto_close = active_dlg.should_autoclose(should_auto_close)
                try:
                    active_dlg.set_complete(task.total_bytes, auto_close=should_auto_close)
                except Exception:
                    if should_auto_close:
                        try:
                            active_dlg.close()
                        except Exception:
                            pass
            fname = os.path.basename(task.output_path)

            # Play sound alert if enabled in Options (even when complete dialog is disabled)
            if self.settings.get_play_sound_on_complete():
                try:
                    import winsound
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass

            # Notify system tray if running (even when complete dialog is disabled)
            if hasattr(self, "tray_icon") and self.tray_icon and hasattr(self.tray_icon, "notify"):
                try:
                    self.tray_icon.notify(tr("tray_notify_complete", fname=fname), "Just Press Download")
                except Exception:
                    pass

            if self.settings.get_show_complete_dialog():
                if not any(it.get("task_id") == task.task_id for it in self._complete_queue):
                    self._complete_queue.append(
                        {
                            "task_id": task.task_id,
                            "title": fname,
                            "output_path": task.output_path,
                            "total_bytes": task.total_bytes,
                        }
                    )
                self._pump_complete_queue()

            self._cleanup_task_tracking(task.task_id, keep_progress_dialog=(bool(active_dlg) and not should_auto_close))
            self._advance_slot_scheduler()
            try:
                if self.root.state() == "withdrawn":
                    self.root.after(800, self._trim_memory_if_idle)
            except Exception:
                pass
        self._post_to_main(show_complete)

    def _tick_ui(self):
        tid_ev = getattr(self, "_tick_ui_id", None)
        if tid_ev is not None:
            try:
                self.root.after_cancel(tid_ev)
            except Exception:
                pass
            self._tick_ui_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        drain_deferred_tk_gc()
        self._drain_main_callbacks()
        try:
            if not self.root.winfo_exists():
                return
            if self.root.state() == "withdrawn":
                all_tasks = self.queue.list_tasks() if hasattr(self, "queue") else []
                has_active = any(
                    t.status == TaskStatus.DOWNLOADING
                    for t in all_tasks
                )
                if not has_active:
                    now = time.time()
                    if now - getattr(self, "_last_tray_trim", 0) > 45:
                        self._last_tray_trim = now
                        self._trim_memory_if_idle()
                    self._schedule_tick_ui(3000)
                else:
                    self._schedule_tick_ui(1000)
                return
        except Exception:
            pass

        now = time.time()
        all_tasks = self.queue.list_tasks()

        # Update category counts across all tasks
        if hasattr(self, "sidebar_items") and self.sidebar_items:
            cat_counts = {k: 0 for k in self.sidebar_items}
            cat_counts["all"] = len(all_tasks)
            for t in all_tasks:
                if t.status in (TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.QUEUED) and "in_progress" in cat_counts:
                    cat_counts["in_progress"] += 1
                if t.status == TaskStatus.COMPLETED and "finished" in cat_counts:
                    cat_counts["finished"] += 1
                if t.status in (TaskStatus.FAILED, TaskStatus.CANCELLED) and "failed" in cat_counts:
                    cat_counts["failed"] += 1
                c = self._detect_category(t.url, t.output_path).lower()
                if "video" in c and "video" in cat_counts:
                    cat_counts["video"] += 1
                elif ("musik" in c or "audio" in c) and "music" in cat_counts:
                    cat_counts["music"] += 1
                elif ("gambar" in c or "image" in c) and "pictures" in cat_counts:
                    cat_counts["pictures"] += 1
                elif ("program" in c or "exe" in c or "msi" in c) and "programs" in cat_counts:
                    cat_counts["programs"] += 1
                elif ("dokumen" in c or "pdf" in c or "doc" in c) and "documents" in cat_counts:
                    cat_counts["documents"] += 1
                elif ("kompres" in c or "zip" in c) and "compressed" in cat_counts:
                    cat_counts["compressed"] += 1

            for k, count in cat_counts.items():
                if k in self.sidebar_items:
                    self.sidebar_items[k].set_count(count)

        # Filter by active category
        tasks = all_tasks
        if hasattr(self, "active_category_filter") and self.active_category_filter:
            kf = self.active_category_filter
            if kf in ("in_progress", "downloading"):
                tasks = [t for t in tasks if t.status in (TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.QUEUED)]
            elif kf == "finished":
                tasks = [t for t in tasks if t.status == TaskStatus.COMPLETED]
            elif kf == "failed":
                tasks = [t for t in tasks if t.status in (TaskStatus.FAILED, TaskStatus.CANCELLED)]
            elif kf in ("video", "music", "pictures", "programs", "documents", "compressed"):
                cat_map_check = {
                    "video": "video",
                    "music": "musik",
                    "pictures": "gambar",
                    "programs": "program",
                    "documents": "dokumen",
                    "compressed": "berkas terkompresi",
                }
                expected = cat_map_check.get(kf, "")
                tasks = [t for t in tasks if expected in self._detect_category(t.url, t.output_path).lower()]

        # Filter by search query if active
        query = ""
        if hasattr(self, "search_entry_capsule") and self.search_entry_capsule:
            query = self.search_entry_capsule.get().strip().lower()
        elif hasattr(self, "search_var") and self.search_var:
            raw_q = self.search_var.get().strip().lower()
            if raw_q not in ("cari unduhan", "cari unduhan...", "search downloads", "search downloads...", "cari...", "search..."):
                query = raw_q
        if query:
            tasks = [t for t in tasks if query in os.path.basename(t.output_path).lower() or query in (t.url or "").lower()]

        total_speed = 0.0
        running_count = 0
        queued_count = 0
        for t_all in all_tasks:
            tid_all = t_all.task_id
            if t_all.status == TaskStatus.DOWNLOADING:
                running_count += 1
                prev_b = self.last_bytes.get(tid_all, 0)
                prev_t = self.last_time.get(tid_all, now)
                dt = now - prev_t
                if dt >= 0.5:
                    speed = (t_all.bytes_downloaded - prev_b) / dt
                    self.task_speeds[tid_all] = speed
                    self.last_bytes[tid_all] = t_all.bytes_downloaded
                    self.last_time[tid_all] = now
                total_speed += self.task_speeds.get(tid_all, 0.0)
            elif t_all.status == TaskStatus.QUEUED:
                queued_count += 1

        # Sample sparkline ring buffer (1 sample/sec)
        if not hasattr(self, "speed_history"):
            self.speed_history = deque([0.0] * 60, maxlen=60)
        last_ts = getattr(self, "_last_spark_sample_ts", 0.0)
        if (now - last_ts) >= 0.9 or (total_speed > 0 and max(self.speed_history) == 0.0):
            self.speed_history.append(float(total_speed))
            self._last_spark_sample_ts = now

        # Update or insert table rows
        for task in tasks:
            tid = task.task_id
            fname = os.path.basename(task.output_path)
            size_str = format_bytes(task.total_bytes) if task.total_bytes > 0 else "—"

            # Compute transfer rate & ETA
            curr_speed = 0.0
            eta_text = ""
            if task.status == TaskStatus.DOWNLOADING:
                curr_speed = max(0.0, float(self.task_speeds.get(tid, 0.0)))
                speed_str = f"{format_bytes(int(curr_speed))}/s"
                if curr_speed > 0.0 and task.total_bytes > task.bytes_downloaded:
                    rem_bytes = task.total_bytes - task.bytes_downloaded
                    eta_sec_tot = max(1, int(rem_bytes / curr_speed))
                    if eta_sec_tot < 60:
                        eta_inner = tr("eta_sec", v=eta_sec_tot)
                    elif eta_sec_tot < 3600:
                        eta_inner = tr("eta_min", v=max(1, eta_sec_tot // 60))
                    else:
                        hrs = eta_sec_tot // 3600
                        mins = (eta_sec_tot % 3600) // 60
                        eta_inner = f"{tr('eta_hr', v=hrs)} {tr('eta_min', v=mins)}" if mins else tr("eta_hr", v=hrs)
                    eta_text = tr("eta_left", eta=eta_inner)
            else:
                speed_str = "\u2014"

            # Format status with localized clean label and semantic color tag
            status_tag = "normal"
            if task.status == TaskStatus.DOWNLOADING:
                status_label = tr("status_downloading")
                status_tag = "downloading"
            elif task.status == TaskStatus.COMPLETED:
                status_label = tr("status_completed")
                status_tag = "completed"
            elif task.status == TaskStatus.PAUSED:
                status_label = tr("status_paused")
                status_tag = "paused"
            elif task.status == TaskStatus.QUEUED:
                status_label = tr("status_queued")
                status_tag = "queued"
            elif task.status == TaskStatus.FAILED:
                status_label = tr("status_failed")
                status_tag = "failed"
            elif task.status == TaskStatus.CANCELLED:
                status_label = tr("status_failed")
                status_tag = "cancelled"
            else:
                status_label = task.status.value

            pct = 0.0
            if task.total_bytes > 0:
                pct = min(100.0, (task.bytes_downloaded / task.total_bytes) * 100)
            elif task.status == TaskStatus.COMPLETED:
                pct = 100.0

            values = (
                fname,
                status_label,
                size_str,
                speed_str,
            )
            cur_lang = getattr(self, "_active_lang", None)
            waiting_tip = (
                tr("tip_waiting_for_slot", lang=cur_lang)
                if (task.status == TaskStatus.QUEUED and self.is_waiting_for_slot(tid))
                else ""
            )
            meta = {
                "url": task.url,
                "pct": pct,
                "total_bytes": int(task.total_bytes or 0),
                "bytes_downloaded": int(task.bytes_downloaded or 0),
                "speed_bps": float(curr_speed),
                "eta_text": eta_text,
                "status_tag": status_tag,
                "status_tip": waiting_tip,
                "resume_notice": self._translate_resume_notice(getattr(task, "resume_notice", None), lang=cur_lang),
                "error": self._translate_user_error(getattr(task, "error", None), lang=cur_lang),
            }

            if self.tree.exists(tid):
                self.tree.item(tid, values=values, tags=(status_tag,), meta=meta)
            else:
                self.tree.insert("", "end", iid=tid, values=values, tags=(status_tag,), meta=meta)

        # Remove deleted tasks from treeview
        current_task_ids = {t.task_id for t in tasks}
        for item_id in self.tree.get_children(""):
            if item_id not in current_task_ids:
                self.tree.delete(item_id)

        # Empty state is rendered directly inside GlassTableView._render_empty_state;
        # never place legacy empty_state_frame over it so there is zero card overlap.
        if hasattr(self, "empty_state_frame") and self.empty_state_frame:
            if bool(self.empty_state_frame.place_info()):
                self.empty_state_frame.place_forget()

        # Update unified Transfer Strip telemetry & sparkline ring buffer
        speed_val_str = f"{format_bytes(int(total_speed))}/s"
        if hasattr(self, "stat_bar") and hasattr(self.stat_bar, "set_metrics"):
            self.stat_bar.set_metrics(
                total_speed_bps=total_speed,
                running=running_count,
                queued=queued_count,
                total_files=len(all_tasks),
                speed_history=list(self.speed_history),
            )
        if hasattr(self, "storage_card") and hasattr(self.storage_card, "refresh_path"):
            new_disp = self.storage_card._resolve_default_path()
            if new_disp != self.storage_card._display_path:
                self.storage_card.refresh_path()

        self._sync_contextual_toolbar(allow_animate=False)

        self._statusbar_summary_full = tr(
            "statusbar_summary_v2", total=len(all_tasks), active=running_count, speed=speed_val_str
        )
        if hasattr(self, "lbl_status_ipc") and self.lbl_status_ipc:
            self._sync_ipc_statusbar_label()
        self._reflow_statusbar()
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            ov_res.sync_live()
        self._schedule_tick_ui(1000)

    def _get_selected_task_id(self) -> Optional[str]:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _get_selected_task_ids(self) -> list[str]:
        return list(self.tree.selection())

    def resume_selected(self):
        raw_sel = self._get_selected_task_ids()
        tids = [
            tid
            for tid in raw_sel
            if (t := self.queue.get_task(tid)) is not None
            and t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.QUEUED)
        ]
        if tids:
            is_single_explicit = len(raw_sel) == 1 and len(tids) == 1
            self._dispatch_tasks_via_scheduler(tids, force_single=is_single_explicit)
        else:
            self._sync_contextual_toolbar()

    def start_selected(self):
        """Starts selected Queued items and resumes any Paused/Failed/Cancelled items in the selection.

        Explicit action on a single item (Start, Resume, or Retry) always runs immediately while still
        reserving an occupied slot in the central scheduler; multi-selection (>1) obeys Max simultaneous downloads.
        """
        raw_sel = self._get_selected_task_ids()
        tids = [
            tid
            for tid in raw_sel
            if (t := self.queue.get_task(tid)) is not None
            and t.status in (TaskStatus.QUEUED, TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED)
        ]
        if not tids:
            self._sync_contextual_toolbar()
            return
        is_single_explicit = len(raw_sel) == 1 and len(tids) == 1
        self._dispatch_tasks_via_scheduler(tids, force_single=is_single_explicit)

    def pause_selected(self):
        tids = self._get_selected_task_ids()
        for tid in tids:
            task = self.queue.get_task(tid)
            # Only Downloading items are paused; Queued items remain waiting for manual Start
            if task and task.status == TaskStatus.DOWNLOADING:
                self.pause_task_by_id(tid)
        self._sync_contextual_toolbar()

    def delete_selected(self, confirm: bool = True):
        tids = self._get_selected_task_ids()
        if not tids:
            return
        should_confirm = confirm and self.settings.get_confirm_on_delete()
        if should_confirm:
            count = len(tids)
            msg = tr("confirm_delete_msg", count=count) if count > 1 else tr("confirm_delete_single")
            self._blocking_modal_depth += 1
            try:
                confirmed = messagebox.askyesno(tr("confirm_delete_title"), msg, parent=self.root)
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not confirmed:
                return
        for tid in tids:
            self.delete_task_by_id(tid)
        self._sync_contextual_toolbar()

    @staticmethod
    def resolve_extension_install_docs_path() -> Optional[str]:
        """Resolves local `docs/EXTENSION_INSTALL.md` across source checkout and frozen builds."""
        candidates: list[str] = []
        try:
            repo_root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
            candidates.append(os.path.join(repo_root, "docs", "EXTENSION_INSTALL.md"))
        except Exception:
            pass
        candidates.append(os.path.abspath(os.path.join("docs", "EXTENSION_INSTALL.md")))
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            candidates.append(os.path.join(exe_dir, "docs", "EXTENSION_INSTALL.md"))
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidates.append(os.path.join(meipass, "docs", "EXTENSION_INSTALL.md"))
        for cand in candidates:
            if os.path.isfile(cand):
                return cand
        return None

    def open_extension_install_docs(self) -> bool:
        """Opens `docs/EXTENSION_INSTALL.md` safely without throwing modal errors."""
        doc_path = self.resolve_extension_install_docs_path()
        if not doc_path:
            return False
        try:
            os.startfile(doc_path)
            return True
        except Exception as exc:
            logger.warning("Could not open extension install docs %s: %s", doc_path, exc)
            return False

    def open_selected_folder(self):
        target_dir: Optional[str] = None
        tid = self._get_selected_task_id()
        if tid:
            task = self.queue.get_task(tid)
            if task and os.path.exists(os.path.dirname(task.output_path)):
                target_dir = os.path.dirname(task.output_path)
        if not target_dir:
            target_dir = self.settings.get_category_path("General")
            try:
                os.makedirs(target_dir, exist_ok=True)
            except Exception:
                pass
        if target_dir and os.path.exists(target_dir):
            os.startfile(target_dir)

    def on_double_click_item(self, event=None):
        tids = self._get_selected_task_ids()
        if not tids:
            return
        if len(tids) > 1:
            valid = [self.queue.get_task(t) for t in tids]
            valid = [t for t in valid if t is not None]
            if any(t.status == TaskStatus.DOWNLOADING for t in valid):
                self.toggle_details_for_selection(event)
                return
            if any(t.status == TaskStatus.QUEUED for t in valid):
                self.start_selected()
                return
            if any(t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED) for t in valid):
                self.resume_selected()
                return
        tid = tids[0]
        task = self.queue.get_task(tid)
        if not task:
            return
        if task.status == TaskStatus.COMPLETED:
            self.open_selected_file()
        elif task.status in (TaskStatus.QUEUED, TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            self._dispatch_tasks_via_scheduler([tid], force_single=True)
        elif task.status == TaskStatus.DOWNLOADING:
            self.toggle_details_for_selection(event)

    def show_about(self):
        messagebox.showinfo(
            tr("about_dialog_title"),
            tr("about_dialog_body"),
        )

    def get_max_simultaneous_downloads(self) -> int:
        override = getattr(self, "_manual_batch_max_concurrent_override", None)
        if override is not None:
            return max(1, int(override))
        if hasattr(self.settings, "get_max_simultaneous_downloads"):
            return self.settings.get_max_simultaneous_downloads()
        val, _ = settings.normalize_max_simultaneous_downloads(
            self.settings.data.get("max_simultaneous_downloads", 3), default=3
        )
        return val

    def get_reserved_slot_count(self) -> int:
        with self._task_ctrl_lock:
            return len(self._reserved_slots)

    def is_waiting_for_slot(self, task_id: str) -> bool:
        with self._task_ctrl_lock:
            return task_id in self._waiting_slot_queue

    def _alloc_slot_locked(self, task_id: str) -> int:
        existing = self._reserved_slots.get(task_id)
        if existing is not None:
            if task_id in self._waiting_slot_queue:
                self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
            return existing
        self._next_slot_token += 1
        tok = self._next_slot_token
        self._reserved_slots[task_id] = tok
        if task_id in self._waiting_slot_queue:
            self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
        return tok

    def _reserve_single_slot(self, task_id: str) -> int:
        with self._task_ctrl_lock:
            return self._alloc_slot_locked(task_id)

    def _release_slot_locked(self, task_id: str, token: Optional[int] = None) -> bool:
        if token is None:
            return self._reserved_slots.pop(task_id, None) is not None
        if self._reserved_slots.get(task_id) == token:
            self._reserved_slots.pop(task_id, None)
            return True
        return False

    def _sync_batch_waiting_notice(self) -> None:
        with self._task_ctrl_lock:
            self._waiting_slot_queue[:] = [
                tid
                for tid in self._waiting_slot_queue
                if (t := self.queue.get_task(tid)) is not None
                and t.status == TaskStatus.QUEUED
                and tid not in self._reserved_slots
            ]
            waiting_n = len(self._waiting_slot_queue)
            if waiting_n > 0:
                if self._batch_started_count <= 0:
                    self._batch_started_count = len(self._reserved_slots)
                total_n = max(self._batch_total_count, self._batch_started_count + waiting_n)
                self._batch_total_count = total_n
                msg = f"Started {self._batch_started_count} of {total_n}, {waiting_n} waiting"
            else:
                self._batch_total_count = 0
                self._batch_started_count = 0
                msg = ""
        if msg:
            self._show_resume_notice(msg)
        else:
            raw_cur = getattr(self, "_resume_notice_raw", None) or ""
            if raw_cur.startswith("Started ") and " waiting" in raw_cur:
                self._dismiss_resume_notice(force=True)

    def _advance_slot_scheduler(self):
        """Advances waiting items into reserved slots up to max_simultaneous_downloads."""
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        to_launch: list[tuple[str, int]] = []
        with self._task_ctrl_lock:
            self._waiting_slot_queue[:] = [
                tid
                for tid in self._waiting_slot_queue
                if (t := self.queue.get_task(tid)) is not None
                and t.status == TaskStatus.QUEUED
                and tid not in self._reserved_slots
            ]
            if not self._waiting_slot_queue:
                if self._batch_total_count > 0:
                    self._batch_total_count = 0
                    self._batch_started_count = 0
                raw_cur = getattr(self, "_resume_notice_raw", None) or ""
                clear_waiting = raw_cur.startswith("Started ") and " waiting" in raw_cur
            else:
                clear_waiting = False
                cap = self.get_max_simultaneous_downloads()
                while len(self._reserved_slots) < cap and self._waiting_slot_queue:
                    cand_tid = self._waiting_slot_queue.pop(0)
                    t_obj = self.queue.get_task(cand_tid)
                    if t_obj is None or t_obj.status != TaskStatus.QUEUED or cand_tid in self._reserved_slots:
                        continue
                    tok = self._alloc_slot_locked(cand_tid)
                    t_obj.status = TaskStatus.DOWNLOADING
                    t_obj.error = None
                    to_launch.append((cand_tid, tok))
                if to_launch:
                    self._batch_started_count += len(to_launch)
                    waiting_rem = len(self._waiting_slot_queue)
                    if waiting_rem > 0:
                        self._batch_total_count = max(
                            self._batch_total_count, self._batch_started_count + waiting_rem
                        )

        if clear_waiting and not to_launch:
            self._dismiss_resume_notice(force=True)
            return
        if not to_launch:
            return

        actual_launched = 0
        for cand_tid, tok in to_launch:
            if self.resume_task_by_id(cand_tid, _pre_reserved_token=tok, _force_single=False) is not False:
                actual_launched += 1
            else:
                with self._task_ctrl_lock:
                    self._batch_started_count = max(0, self._batch_started_count - 1)
        self._sync_batch_waiting_notice()
        self._sync_contextual_toolbar(allow_animate=False)

    def _advance_manual_batch_queue(self):
        self._advance_slot_scheduler()

    def _dispatch_tasks_via_scheduler(
        self,
        task_ids: list[str],
        *,
        force_single: bool = False,
        max_concurrent: Optional[int] = None,
    ) -> int:
        if max_concurrent is not None:
            self._manual_batch_max_concurrent_override = max(1, int(max_concurrent))

        to_launch: list[tuple[str, int]] = []
        had_waiting = False
        with self._task_ctrl_lock:
            seen: set[str] = set()
            eligible: list[DownloadTask] = []
            for tid in task_ids:
                if tid in seen:
                    continue
                seen.add(tid)
                t_obj = self.queue.get_task(tid)
                if t_obj is None:
                    continue
                if tid in self._reserved_slots:
                    continue
                if t_obj.status in (
                    TaskStatus.QUEUED,
                    TaskStatus.PAUSED,
                    TaskStatus.FAILED,
                    TaskStatus.CANCELLED,
                ):
                    eligible.append(t_obj)

            if not eligible:
                self._sync_contextual_toolbar(allow_animate=False)
                return 0

            if force_single and len(eligible) == 1:
                t_one = eligible[0]
                was_waiting = t_one.task_id in self._waiting_slot_queue
                tok = self._alloc_slot_locked(t_one.task_id)
                t_one.status = TaskStatus.DOWNLOADING
                t_one.error = None
                to_launch.append((t_one.task_id, tok))
                if was_waiting and self._batch_total_count > 0:
                    self._batch_started_count += 1
                had_waiting = was_waiting or bool(self._waiting_slot_queue)
            else:
                cap = self.get_max_simultaneous_downloads()
                was_active_batch = bool(self._waiting_slot_queue)
                for t_cand in eligible:
                    if len(self._reserved_slots) < cap:
                        tok = self._alloc_slot_locked(t_cand.task_id)
                        t_cand.status = TaskStatus.DOWNLOADING
                        t_cand.error = None
                        to_launch.append((t_cand.task_id, tok))
                    else:
                        t_cand.status = TaskStatus.QUEUED
                        t_cand.error = None
                        if t_cand.task_id not in self._waiting_slot_queue:
                            self._waiting_slot_queue.append(t_cand.task_id)
                waiting_now = len(self._waiting_slot_queue)
                if waiting_now > 0:
                    had_waiting = True
                    if was_active_batch:
                        self._batch_started_count += len(to_launch)
                    else:
                        self._batch_started_count = len(to_launch)
                    self._batch_total_count = self._batch_started_count + waiting_now
                else:
                    self._batch_total_count = 0
                    self._batch_started_count = 0

        started_count = 0
        for tid, tok in to_launch:
            if self.resume_task_by_id(tid, _pre_reserved_token=tok, _force_single=force_single) is not False:
                started_count += 1
            elif not force_single:
                with self._task_ctrl_lock:
                    self._batch_started_count = max(0, self._batch_started_count - 1)

        if had_waiting:
            self._sync_batch_waiting_notice()
        self._persist_queue(force=True)
        self._sync_contextual_toolbar(allow_animate=False)
        return started_count

    def _start_batch_tasks(
        self,
        candidate_statuses: tuple[TaskStatus, ...],
        max_concurrent: Optional[int] = None,
    ):
        all_tasks = self.queue.list_tasks()
        cand_ids = [t.task_id for t in all_tasks if t.status in candidate_statuses]
        self._dispatch_tasks_via_scheduler(cand_ids, force_single=False, max_concurrent=max_concurrent)

    def start_all_queued(self, max_concurrent: Optional[int] = None):
        """Starts queued tasks manually via central slot scheduler (capped at Max simultaneous downloads)."""
        self._start_batch_tasks((TaskStatus.QUEUED,), max_concurrent=max_concurrent)

    def pause_all(self):
        with self._task_ctrl_lock:
            self._waiting_slot_queue.clear()
            self._batch_total_count = 0
            self._batch_started_count = 0
        for task in self.queue.list_tasks(status=TaskStatus.DOWNLOADING):
            self.pause_task_by_id(task.task_id)
        self._sync_batch_waiting_notice()

    def resume_all(self, max_concurrent: Optional[int] = None):
        """Resumes/starts Paused, Queued, Failed, and Cancelled tasks via central slot scheduler."""
        self._start_batch_tasks(
            (TaskStatus.PAUSED, TaskStatus.QUEUED, TaskStatus.FAILED, TaskStatus.CANCELLED),
            max_concurrent=max_concurrent,
        )

    def stop_all(self):
        self.pause_all()

    def delete_completed(self, confirm: bool = True):
        """Removes all completed downloads from the list without deleting files on disk."""
        completed = self.queue.list_tasks(status=TaskStatus.COMPLETED)
        if not completed:
            self._sync_contextual_toolbar()
            return
        should_confirm = confirm and len(completed) > 1 and self.settings.get_confirm_on_delete()
        if should_confirm:
            msg = tr("confirm_clear_finished_msg", count=len(completed))
            self._blocking_modal_depth += 1
            try:
                confirmed = messagebox.askyesno(tr("confirm_clear_finished_title"), msg, parent=self.root)
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not confirmed:
                return
        for task in completed:
            self.delete_task_by_id(task.task_id)
        self._sync_contextual_toolbar()

    def open_selected_file(self):
        tid = self._get_selected_task_id()
        if tid:
            task = self.queue.get_task(tid)
            if task and os.path.exists(task.output_path):
                os.startfile(task.output_path)
            else:
                self.open_selected_folder()

    def copy_selected_url(self):
        tid = self._get_selected_task_id()
        if tid:
            task = self.queue.get_task(tid)
            if task and task.url:
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(task.url)
                    try:
                        self.root.update_idletasks()
                    except Exception:
                        pass
                    from jpd_core.clipboard import mark_internal_clipboard_copy
                    mark_internal_clipboard_copy(task.url)
                except Exception:
                    pass

    def delete_selected_file_from_disk(self):
        tid = self._get_selected_task_id()
        if not tid:
            return
        task = self.queue.get_task(tid)
        if not task:
            return
        if self.settings.get_confirm_on_delete():
            fname = os.path.basename(task.output_path)
            self._blocking_modal_depth += 1
            try:
                ans = messagebox.askyesno(
                    tr("confirm_delete_file_title"),
                    tr("confirm_delete_file_msg", fname=fname),
                    parent=self.root,
                )
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not ans:
                return
        p = task.output_path
        self.delete_task_by_id(tid)
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception as e:
                log_download_error(logger, "Delete file failed", e, task_id=tid, context="delete_file")
                user_err = self._translate_user_error(e, context="delete_file")
                messagebox.showerror(tr("delete_error_title"), tr("delete_error_msg", err=user_err), parent=self.root)

    def _on_sidebar_bottom_configure(self, width: int, height: Optional[int] = None):
        _apply_canvas_glass_backdrop(self.sidebar_bottom, tint_rgba=GLASS_FILL_RGBA)
        if not self.sidebar_compact and width >= 120:
            h = height if (height is not None and height >= 36) else (self.sidebar_bottom.winfo_height() or 82)
            dims = (width, max(48, h))
            if getattr(self, "_last_sb_bot_dims", None) != dims:
                self._last_sb_bot_dims = dims
                self.storage_card.place(x=0, y=0, width=dims[0], height=dims[1])
            self.storage_card._redraw(force=False)
            self.storage_card.btn_open._redraw()
        elif self.sidebar_compact:
            self.btn_compact_folder._redraw()

    def _flush_paned_geometry(self):
        """Synchronously flush permanent place() -> Canvas.create_window -> GlassTableView cascade."""
        try:
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and ov_res.active and not getattr(ov_res, "_finishing", False):
                self._finish_window_resize(force_redraw=True)
                return
            self._adapt_window_density(self.root.winfo_height())
            self.paned.layout_now()
            self.root.update_idletasks()
            if hasattr(self, "sidebar_frame") and self.sidebar_visible:
                sw = self.sidebar_frame.winfo_width()
                if sw >= 20:
                    pad_x, pad_y = self.sidebar_frame._calc_pads(sw)
                    inner_w = max(10, sw - (pad_x * 2))
                    inner_h = max(10, self.sidebar_frame.winfo_height() - (pad_y * 2))
                    self.sidebar_frame.coords(self.sidebar_frame.win_id, pad_x, pad_y)
                    self.sidebar_frame.itemconfigure(self.sidebar_frame.win_id, width=inner_w, height=inner_h)
                    self.root.update_idletasks()
                    nav_w = self.nav_scroller.canvas.winfo_width()
                    if nav_w >= 10:
                        self.nav_scroller.canvas.itemconfigure(self.nav_scroller._win, width=nav_w)
            if hasattr(self, "table_container"):
                tw = self.table_container.winfo_width()
                th = self.table_container.winfo_height()
                if tw >= 50 and th >= 50:
                    tpad = self.table_container._calc_pad()
                    self.table_container.coords(self.table_container.win_id, tpad, tpad)
                    self.table_container.itemconfigure(
                        self.table_container.win_id,
                        width=max(10, tw - (tpad * 2)),
                        height=max(10, th - (tpad * 2)),
                    )
            self.root.update_idletasks()
            if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
                self.tree._responsive_fit_columns()
            self._sync_contextual_toolbar_spacing()
            if getattr(self, "details_panel", None) is not None and not getattr(self.paned, "_details_overlay", False):
                if getattr(self, "_details_dismissed_overlay", False) and self.tree.selection():
                    self._details_dismissed_overlay = False
                    self._sync_contextual_toolbar(allow_animate=False)
            self.root.update_idletasks()
        except Exception:
            pass

    def _set_sidebar_content_fade(self, alpha: Optional[float], redraw: bool = True):
        """Interpolate all sidebar labels, dividers, pills, badges, and storage card smoothly."""
        a = None if (alpha is None or alpha >= 0.99) else max(0.0, min(1.0, float(alpha)))
        expanded_on_screen = getattr(self.lbl_sidebar_title, "_visible", True) if hasattr(self, "lbl_sidebar_title") else True
        try:
            if hasattr(self, "lbl_sidebar_title") and hasattr(self, "sidebar_header"):
                target_fg = self.lbl_sidebar_title.cget("fg")
                if expanded_on_screen:
                    if a is None:
                        self.sidebar_header.itemconfigure(self.lbl_sidebar_title.item_id, fill=target_fg, state="normal")
                    elif a <= 0.04:
                        self.sidebar_header.itemconfigure(self.lbl_sidebar_title.item_id, state="hidden")
                    else:
                        self.sidebar_header.itemconfigure(
                            self.lbl_sidebar_title.item_id,
                            state="normal",
                            fill=interpolate_color(THEME["surface_alt"], target_fg, a),
                        )
            if hasattr(self, "frame_sec_kategori"):
                self.frame_sec_kategori.set_fade(a)
            if hasattr(self, "storage_card") and expanded_on_screen:
                self.storage_card.set_fade(None if a is None else a)
            if hasattr(self, "btn_compact_folder") and not expanded_on_screen:
                self.btn_compact_folder.set_fade(None if a is None else a, redraw=redraw)
            fade_val = 1.0 if a is None else a
            for item in self.sidebar_items.values():
                item.set_text_fade(fade_val, redraw=redraw)
        except Exception:
            pass

    def _apply_sidebar_layout(self, initial_fade: Optional[float] = None):
        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED
        try:
            if hasattr(self.sidebar_frame, "set_animating"):
                self.sidebar_frame.set_animating(False)
            self.sidebar_frame.configure(width=target_w)
        except Exception:
            pass

        if self.sidebar_compact:
            try:
                self.lbl_sec_pustaka.place_forget()
                self.lbl_sec_kategori.place_forget()
                self.storage_card.place_forget()
                self.storage_card.btn_open.configure(takefocus=False)
                self.btn_compact_folder.configure(takefocus=True)
                self.btn_compact_folder.place(x=6, y=20, width=34, height=34)
                self.btn_hamburger.place(x=8, y=2, width=30, height=22)
            except Exception:
                pass
            for item in self.sidebar_items.values():
                item.set_compact(True, redraw=False)
        else:
            try:
                self.btn_compact_folder.place_forget()
                self.btn_compact_folder.configure(takefocus=False)
                self.storage_card.btn_open.configure(takefocus=True)
                inner_w = max(140, target_w - 16)
                self.btn_hamburger.place(x=max(4, inner_w - 28), y=2, width=24, height=22)
                self.lbl_sec_pustaka.place(x=12, y=13)
                self.lbl_sec_kategori.place(x=10, y=12)
                bot_h = 56 if getattr(self, "_sidebar_compact_rows", False) else 82
                self.storage_card.place(x=0, y=0, width=inner_w, height=bot_h)
                tk.Misc.lift(self.storage_card)
            except Exception:
                pass
            for item in self.sidebar_items.values():
                item.set_compact(False, redraw=False)

        # Apply fade state before redraws so initial frame renders directly at target alpha
        self._set_sidebar_content_fade(initial_fade)

        # Propagate final sizes through every nested Canvas container before painting glass
        self._flush_paned_geometry()
        self._refresh_sidebar_glass()
        self._refresh_right_glass()
        try:
            if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
                dims = (self.tree.viewport.winfo_width(), self.tree.viewport.winfo_height())
                if dims != getattr(self.tree, "_last_resize_dims", None):
                    self.tree._on_resize()
            self.root.update_idletasks()
        except Exception:
            pass

    def _set_right_sliding(self, sliding: bool, redraw: bool = True):
        for attr in ("stat_bar", "table_container", "tree"):
            widget = getattr(self, attr, None)
            if widget is None:
                continue
            try:
                if hasattr(widget, "set_sliding"):
                    if redraw or not hasattr(widget, "_sliding"):
                        widget.set_sliding(sliding)
                    else:
                        widget._sliding = sliding
            except Exception:
                pass

    def _refresh_right_glass(self, force: bool = False):
        for attr in ("stat_bar", "table_container"):
            widget = getattr(self, attr, None)
            if widget is not None and hasattr(widget, "_redraw"):
                try:
                    widget._redraw(force=force, fast=False)
                except Exception:
                    pass
        det = getattr(self, "details_panel", None)
        if det is not None and det.cur_width > 0:
            try:
                det.refresh_surfaces(force=force)
            except Exception:
                pass

    def _refresh_sidebar_glass(self, force: bool = False):
        try:
            if hasattr(self.sidebar_frame, "set_animating"):
                self.sidebar_frame.set_animating(False)
                self.sidebar_frame._redraw(force=force, fast=False)
            if force:
                for w in (self.sidebar_header, self.sidebar_bottom, self.btn_hamburger, self.btn_compact_folder):
                    try:
                        w._bg_mesh_key = None  # type: ignore[attr-defined]
                    except Exception:
                        pass
            _apply_canvas_glass_backdrop(self.sidebar_header, tint_rgba=GLASS_FILL_RGBA)
            _apply_canvas_glass_backdrop(self.sidebar_bottom, tint_rgba=GLASS_FILL_RGBA)
            self.nav_scroller._redraw_backdrop(force=force)
            self.btn_hamburger._redraw()
            self.btn_compact_folder._redraw()
            self.storage_card._redraw(force=force)
            self.frame_sec_kategori._redraw(force=force)
            for item in self.sidebar_items.values():
                item._redraw(force=force)
        except Exception:
            pass

    def _cancel_sidebar_anim(self) -> int:
        gen = getattr(self, "_sidebar_anim_gen", 0) + 1
        self._sidebar_anim_gen = gen
        anim_id = getattr(self, "_sidebar_anim_id", None)
        if anim_id is not None:
            try:
                self.root.after_cancel(anim_id)
            except Exception:
                pass
            self._sidebar_anim_id = None
        return gen

    def _end_slide_modes(self, redraw: bool = True):
        try:
            self.root._sidebar_animating = False  # type: ignore[attr-defined]
        except Exception:
            pass
        if hasattr(self, "sidebar_frame") and hasattr(self.sidebar_frame, "set_animating"):
            if redraw or not hasattr(self.sidebar_frame, "_animating"):
                self.sidebar_frame.set_animating(False)
            else:
                self.sidebar_frame._animating = False
        self._set_right_sliding(False, redraw=redraw)

    def _get_right_pane(self) -> Optional[tk.Widget]:
        try:
            panes = self.paned.panes()
            if len(panes) > 1:
                return panes[1]
            for child in self.paned.container.winfo_children():
                if child is not self.sidebar_frame:
                    return child
        except Exception:
            pass
        return None

    def _cancel_resize_settle(self):
        sid = getattr(self, "_resize_settle_id", None)
        if sid is not None:
            try:
                self.root.after_cancel(sid)
            except Exception:
                pass
            self._resize_settle_id = None

    def _cancel_resize_watchdog(self):
        wid = getattr(self, "_resize_watchdog_id", None)
        if wid is not None:
            try:
                self.root.after_cancel(wid)
            except Exception:
                pass
            self._resize_watchdog_id = None

    def _cancel_resize_poll(self):
        pid_ev = getattr(self, "_resize_poll_id", None)
        if pid_ev is not None:
            try:
                self.root.after_cancel(pid_ev)
            except Exception:
                pass
            self._resize_poll_id = None

    def _schedule_resize_exit_poll(self):
        if getattr(self, "_resize_poll_id", None) is not None:
            return
        try:
            self._resize_poll_id = self.root.after(4, self._poll_resize_exit)
        except Exception:
            self._resize_poll_id = None

    def _poll_resize_exit(self):
        self._resize_poll_id = None
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        ov_res = getattr(self, "_resize_overlay", None)
        active = bool(getattr(self.root, "_window_resizing", False) or (ov_res is not None and ov_res.active))
        if not active:
            self._native_exit_pending = False
            return
        if not self._in_native_sizemove and getattr(self, "_native_exit_pending", False):
            self._native_exit_pending = False
            self._on_native_exitsizemove()
            return
        if self._in_native_sizemove:
            if self._is_lbutton_down():
                self._drag_had_lbutton = True
            self._schedule_resize_exit_poll()

    def _schedule_resize_watchdog(self):
        self._cancel_resize_watchdog()
        try:
            self._resize_watchdog_id = self.root.after(320, self._check_resize_watchdog)
        except Exception:
            self._resize_watchdog_id = None

    def _is_lbutton_down(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            return False

    def _check_resize_watchdog(self):
        self._resize_watchdog_id = None
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        ov_res = getattr(self, "_resize_overlay", None)
        active = bool(getattr(self.root, "_window_resizing", False) or (ov_res is not None and ov_res.active))
        if not active:
            return

        if not self._in_native_sizemove and getattr(self, "_native_exit_pending", False):
            self._native_exit_pending = False
            self._on_native_exitsizemove()
            return

        elapsed = time.monotonic() - float(getattr(self, "_last_configure_ts", 0.0) or 0.0)
        if elapsed < 0.30:
            rem_ms = max(25, int((0.32 - elapsed) * 1000) + 10)
            try:
                self._resize_watchdog_id = self.root.after(rem_ms, self._check_resize_watchdog)
            except Exception:
                pass
            return

        lbtn_down = self._is_lbutton_down()
        if lbtn_down:
            self._drag_had_lbutton = True
            try:
                self._resize_watchdog_id = self.root.after(150, self._check_resize_watchdog)
            except Exception:
                pass
            return

        if (not self._in_native_sizemove) or self._drag_had_lbutton:
            self._in_native_sizemove = False
            self._native_exit_pending = False
            self._drag_had_lbutton = False
            self._finish_window_resize(force_redraw=True)
        else:
            try:
                self._resize_watchdog_id = self.root.after(150, self._check_resize_watchdog)
            except Exception:
                pass

    def _force_win32_repaint(self):
        if sys.platform != "win32" or _WIN_USER32 is None:
            return
        try:
            rdw_flags = 0x0001 | 0x0004 | 0x0080 | 0x0100  # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW
            hwnd_f = getattr(self, "_wndproc_hwnd", 0)
            if not hwnd_f:
                f_str = self.root.wm_frame()
                if f_str and f_str != "0x0":
                    hwnd_f = int(f_str, 16)
            if hwnd_f:
                _WIN_USER32.RedrawWindow(hwnd_f, None, None, rdw_flags)
            hwnd_c = self.root.winfo_id()
            if hwnd_c:
                _WIN_USER32.RedrawWindow(hwnd_c, None, None, rdw_flags)
        except Exception:
            pass

    def _install_resize_wndproc_hook(self):
        if sys.platform != "win32" or _WIN_USER32 is None or _WIN_EVENT_PROC is None or _WIN_KERNEL32 is None:
            return
        try:
            if not self.root.winfo_exists():
                return
            f_str = self.root.wm_frame()
            hwnd = int(f_str, 16) if (f_str and f_str != "0x0") else _WIN_USER32.GetParent(self.root.winfo_id())
            if not hwnd or not _WIN_USER32.IsWindow(hwnd):
                return
            if self._wndproc_hwnd == hwnd and self._orig_wndproc:
                return
            self._uninstall_resize_wndproc_hook()

            ev_start = 0x000A  # EVENT_SYSTEM_MOVESIZESTART (matches WM_ENTERSIZEMOVE)
            ev_end = 0x000B    # EVENT_SYSTEM_MOVESIZEEND (matches WM_EXITSIZEMOVE)
            app_ref = self

            # Pure Python flag writes ONLY: never call Tk/Tcl APIs directly from a WinEvent callback
            def _on_win_event(hook_handle, event_id, ev_hwnd, id_obj, id_child, ev_tid, ev_time):
                if ev_hwnd != hwnd:
                    return
                if event_id == ev_start:
                    app_ref._in_native_sizemove = True
                    app_ref._native_exit_pending = False
                    app_ref._last_configure_ts = time.monotonic()
                elif event_id == ev_end:
                    if app_ref._in_native_sizemove:
                        app_ref._native_exit_pending = True
                    app_ref._in_native_sizemove = False

            cb = _WIN_EVENT_PROC(_on_win_event)
            pid = _WIN_KERNEL32.GetCurrentProcessId()
            tid = _WIN_KERNEL32.GetCurrentThreadId()
            hook = _WIN_USER32.SetWinEventHook(ev_start, ev_end, None, cb, pid, tid, 0x0000)
            if hook:
                self._wndproc_cb = cb
                self._orig_wndproc = hook
                self._wndproc_hwnd = hwnd
        except Exception:
            pass

    def _uninstall_resize_wndproc_hook(self):
        if sys.platform != "win32" or _WIN_USER32 is None:
            return
        hook = getattr(self, "_orig_wndproc", None)
        if hook:
            try:
                _WIN_USER32.UnhookWinEvent(hook)
            except Exception:
                pass
        self._wndproc_hwnd = 0
        self._orig_wndproc = None
        self._wndproc_cb = None

    def _on_native_exitsizemove(self):
        if self._in_native_sizemove:
            return
        self._native_exit_pending = False
        self._native_exit_ts = time.monotonic()
        try:
            if not self.root.winfo_exists():
                return
            rw = self.root.winfo_width()
            rh = self.root.winfo_height()
            if rw > 1 and rh > 1:
                self._last_root_dims = (rw, rh)
        except Exception:
            pass
        self._finish_window_resize(force_redraw=True)

    def _on_root_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.root:
            return
        was_shutting_down = getattr(self, "_shutting_down", False)
        self._shutting_down = True
        self._is_destroyed = True
        if hasattr(self, "stop_events"):
            for ev in list(self.stop_events.values()):
                try:
                    ev.set()
                except Exception:
                    pass
        if not was_shutting_down:
            threads_to_join = set()
            if hasattr(self, "active_threads"):
                threads_to_join.update(t for t in self.active_threads.values() if t is not None)
            if hasattr(self, "_live_worker_threads"):
                with self._task_ctrl_lock:
                    threads_to_join.update(self._live_worker_threads)
            for th in list(threads_to_join):
                try:
                    if th is not None and th.is_alive() and th is not threading.current_thread():
                        th.join(timeout=1.5)
                except Exception:
                    pass
            self._persist_queue(force=True)
        self._cancel_resize_settle()
        self._cancel_resize_watchdog()
        self._cancel_resize_poll()
        self._cancel_sidebar_anim()
        if hasattr(self, "_cancel_details_animations"):
            try:
                self._cancel_details_animations(commit=False)
            except Exception:
                pass
        if hasattr(self, "engine") and hasattr(self.engine, "close"):
            try:
                self.engine.close()
            except Exception:
                pass
        for attr in ("_tick_ui_id", "_clipboard_after_id", "_complete_wait_after_id", "_resize_glass_sync_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            AmbientMeshEngine.get_shared().stop_animation(getattr(self, "_bg_canvas", None))
        except Exception:
            pass
        for child_attr in ("tree", "details_panel"):
            child = getattr(self, child_attr, None)
            if child is not None and hasattr(child, "cancel_timers"):
                try:
                    child.cancel_timers()
                except Exception:
                    pass
        srv = getattr(self, "server", None)
        if srv is not None:
            try:
                srv.stop()
            except Exception:
                pass
            self.server = None
        tray = getattr(self, "tray_icon", None)
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
            self.tray_icon = None
        if hasattr(self, "_complete_queue"):
            self._complete_queue.clear()
        if hasattr(self, "_main_cb_queue"):
            with self._main_cb_lock:
                self._main_cb_queue.clear()
        self._uninstall_resize_wndproc_hook()
        drain_deferred_tk_gc()

    def _arm_resize_overlay(self, attempt: int = 0):
        try:
            if not self.root.winfo_exists():
                return
            state = self.root.state()
            if state not in ("withdrawn", "iconic"):
                mapped = bool(self.root.winfo_ismapped())
                rw = self.root.winfo_width()
                sb_h = self.statusbar_container.winfo_height() if hasattr(self, "statusbar_container") else 28
                if (not mapped or rw <= 1 or sb_h < 20) and attempt < 25:
                    if attempt < 15:
                        self.root.after_idle(lambda a=attempt + 1: self._arm_resize_overlay(a))
                    else:
                        self.root.after(20, lambda a=attempt + 1: self._arm_resize_overlay(a))
                    return
            w = self.root.winfo_width()
            h = self.root.winfo_height()
            if w > 1 and h > 1:
                self._last_root_dims = (w, h)
            self._install_resize_wndproc_hook()
        except Exception:
            pass
        self._resize_overlay_armed = True

    def _on_root_configure(self, event=None):
        if event is None or getattr(event, "widget", None) is not self.root:
            return
        w = int(getattr(event, "width", 0) or 0)
        h = int(getattr(event, "height", 0) or 0)
        if w <= 1 or h <= 1:
            return
        try:
            cur_win_state = self.root.state()
            if cur_win_state == "iconic":
                return
        except Exception:
            cur_win_state = "normal"
        prev_win_state = getattr(self, "_last_win_state", cur_win_state)
        self._last_win_state = cur_win_state
        state_transitioned = cur_win_state != prev_win_state
        dims = (w, h)
        if not getattr(self, "_resize_overlay_armed", False):
            self._last_root_dims = dims
            self._adapt_window_density(h)
            return
        if self._last_root_dims is None:
            self._last_root_dims = dims
            return
        if dims == self._last_root_dims:
            return
        now_cfg = time.monotonic()
        just_exited_native = (not self._in_native_sizemove) and (
            (now_cfg - float(getattr(self, "_native_exit_ts", 0.0) or 0.0)) < 0.18
        )
        if just_exited_native:
            try:
                cur_actual = (self.root.winfo_width(), self.root.winfo_height())
                if dims != cur_actual and cur_actual == self._last_root_dims:
                    return
            except Exception:
                pass
        self._last_root_dims = dims
        self._last_configure_ts = now_cfg
        if state_transitioned:
            self._state_transition_ts = self._last_configure_ts
        in_zoom_restore = (self._last_configure_ts - float(getattr(self, "_state_transition_ts", 0.0) or 0.0)) < 0.32
        if self._in_native_sizemove and self._is_lbutton_down():
            self._drag_had_lbutton = True

        self.root._window_resizing = True  # type: ignore[attr-defined]
        if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
            self.tree.set_resizing(True, resume_shimmer=False)
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None:
            try:
                ov_res.begin_or_update(w, h)
            except Exception:
                pass
        self._cancel_resize_settle()
        if not self._in_native_sizemove and getattr(self, "_native_exit_pending", False):
            self._native_exit_pending = False
            try:
                self._resize_settle_id = self.root.after(0, self._on_native_exitsizemove)
            except Exception:
                pass
        elif not self._in_native_sizemove:
            settle_delay = 40 if in_zoom_restore else 125
            self._resize_settle_id = self.root.after(settle_delay, self._finish_window_resize)
        else:
            self._schedule_resize_exit_poll()
        self._schedule_resize_watchdog()

    def _finish_window_resize(self, force_redraw: bool = True):
        self._cancel_resize_settle()
        self._cancel_resize_watchdog()
        self._cancel_resize_poll()
        self._native_exit_pending = False
        viewable = False
        try:
            state = self.root.state()
            viewable = state not in ("iconic", "withdrawn") and bool(self.root.winfo_viewable())
        except Exception:
            viewable = False

        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            ov_res.finish(restore_ui=bool(force_redraw and viewable), resume_shimmer=viewable)
            return

        try:
            self.root._window_resizing = False  # type: ignore[attr-defined]
        except Exception:
            pass

        if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
            try:
                self.tree.set_resizing(False, resume_shimmer=viewable)
            except Exception:
                pass

        if force_redraw and viewable:
            try:
                self._adapt_window_density(self.root.winfo_height())
                self._refresh_sidebar_glass(force=False)
                self._refresh_right_glass(force=False)
                if hasattr(self, "stat_bar") and hasattr(self.stat_bar, "_redraw_fg"):
                    self.stat_bar._redraw_fg(force=False)
                self.root.update_idletasks()
                self._force_win32_repaint()
            except Exception:
                pass

    def _on_root_unmap(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.root:
            return
        try:
            state = self.root.state()
        except Exception:
            state = "normal"
        if state in ("iconic", "withdrawn"):
            self._in_native_sizemove = False
            self._native_exit_pending = False
            self._drag_had_lbutton = False
            self._cancel_resize_settle()
            self._cancel_resize_watchdog()
            self._cancel_resize_poll()
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and ov_res.active:
                ov_res.finish(restore_ui=False, resume_shimmer=False)
            if hasattr(self, "_cancel_details_animations"):
                self._cancel_details_animations(commit=True)
            try:
                self.root._window_resizing = False  # type: ignore[attr-defined]
            except Exception:
                pass
            if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                self.tree.set_resizing(False, resume_shimmer=False)

    def _on_root_map(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.root:
            return
        self._install_resize_wndproc_hook()
        self._finish_window_resize(force_redraw=True)
        if hasattr(self, "tree") and hasattr(self.tree, "resume_shimmer"):
            self.tree.resume_shimmer()

    def _on_paned_container_resize(self, cw: int, ch: int):
        ov = getattr(self, "_transition_overlay", None)
        if ov is not None and ov.active and (cw, ch) != ov.anim_dims:
            self._apply_sidebar_compact_immediate()
        ov_det = getattr(self, "_details_overlay", None)
        if ov_det is not None and ov_det.active:
            try:
                cur_win = (int(self.root.winfo_width() or 0), int(self.root.winfo_height() or 0))
            except Exception:
                cur_win = ov_det.dims
            if cur_win != ov_det.dims:
                self._cancel_details_animations(commit=True)
        if _is_window_resizing(self.root):
            self._last_paned_dims = (cw, ch)
            return
        if not getattr(self.root, "_sidebar_animating", False):
            prev = getattr(self, "_last_paned_dims", None)
            if prev != (cw, ch):
                self._last_paned_dims = (cw, ch)
                if getattr(self, "_resize_glass_sync_id", None) is not None:
                    try:
                        self.root.after_cancel(self._resize_glass_sync_id)
                    except Exception:
                        pass
                self._resize_glass_sync_id = self.root.after_idle(self._sync_glass_after_resize)

    def _sync_glass_after_resize(self):
        self._resize_glass_sync_id = None
        if getattr(self.root, "_sidebar_animating", False) or _is_window_resizing(self.root):
            return
        try:
            self._sync_contextual_toolbar_spacing()
            self._refresh_sidebar_glass(force=False)
            self._refresh_right_glass(force=False)
        except Exception:
            pass

    def _commit_sidebar_real_layout(self, show_sidebar: bool, target_w: int):
        """Update the underlying permanent place()-managed panes cleanly (behind any active overlay)."""
        self.paned.set_sidebar(visible=show_sidebar, width=target_w)
        if show_sidebar:
            self._apply_sidebar_layout(initial_fade=None)
        else:
            self._set_sidebar_content_fade(None, redraw=False)
            self._flush_paned_geometry()
            self._refresh_right_glass()
            try:
                if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
                    dims = (self.tree.viewport.winfo_width(), self.tree.viewport.winfo_height())
                    if dims != getattr(self.tree, "_last_resize_dims", None):
                        self.tree._on_resize()
                self.root.update_idletasks()
            except Exception:
                pass

    def toggle_sidebar_compact(self):
        """Toggle between expanded sidebar with labels and compact sidebar with icons and phone notification badges."""
        self.sidebar_compact = not self.sidebar_compact
        self._apply_sidebar_compact_state(animated=True)

    def _run_overlay_transition(
        self,
        mode: str,
        duration: float,
        start_sb_x: int,
        start_sb_w: int,
        start_fade: float,
        start_compact: bool,
        target_sb_x: int,
        target_sb_w: int,
        target_compact: bool,
        target_visible: bool,
        gen: int,
    ) -> bool:
        det_ov = getattr(self, "_details_overlay", None)
        if det_ov is not None and det_ov.active:
            self._cancel_details_animations(commit=True)
        ov = getattr(self, "_transition_overlay", None)
        if ov is None or not ov.begin(
            mode=mode,
            start_sb_x=start_sb_x,
            start_sb_w=start_sb_w,
            start_fade=start_fade,
            start_compact=start_compact,
            target_sb_w=target_sb_w,
            target_visible=target_visible,
        ):
            return False

        # Drain Frame 0 upload before starting the wall-clock easing timer so frame 1 doesn't jump
        _drain_window_paint(self.root)
        start_t = time.perf_counter()
        going_compact = target_compact and (not start_compact) and (mode == "compact")
        going_expanded = (not target_compact) and start_compact and (mode == "compact")

        def _step():
            if getattr(self, "_sidebar_anim_gen", 0) != gen or not self.root.winfo_exists():
                return
            self._sidebar_anim_id = None
            t = min(1.0, (time.perf_counter() - start_t) / duration)
            ease = 0.5 * (1.0 - math.cos(math.pi * t))
            cur_x = int(round(start_sb_x + (target_sb_x - start_sb_x) * ease))
            cur_w = int(round(start_sb_w + (target_sb_w - start_sb_w) * ease))

            if going_compact:
                if t < 0.36 and cur_w > 155:
                    inner_c = False
                    fade_v = max(0.0, 1.0 - (t / 0.36))
                else:
                    inner_c = True
                    fade_v = max(0.0, min(1.0, (t - 0.45) / 0.55))
            elif going_expanded:
                if t < 0.34 or cur_w < 130:
                    inner_c = True
                    fade_v = max(0.0, 1.0 - (t / 0.28))
                else:
                    inner_c = False
                    fade_v = max(0.0, min(1.0, (t - 0.36) / 0.64))
            else:
                inner_c = target_compact
                fade_v = 1.0 if mode == "visibility" else (start_fade + (1.0 - start_fade) * ease)

            try:
                if t >= 1.0:
                    ov.render(target_sb_x, target_sb_w, 1.0, target_compact)
                    _drain_window_paint(self.root)
                    self._commit_sidebar_real_layout(show_sidebar=target_visible, target_w=target_sb_w)
                    tk.Misc.lift(ov.canvas)
                    _drain_window_paint(self.root)
                    ov.hide()
                    self._end_slide_modes(redraw=False)
                    _drain_window_paint(self.root)
                    return

                ov.render(cur_x, cur_w, fade_v, inner_c)
                tk.Misc.lift(ov.canvas)
                _drain_window_paint(self.root)
                self._sidebar_anim_id = self.root.after(1, _step)
            except Exception:
                try:
                    ov.hide()
                    self._end_slide_modes(redraw=False)
                    self._commit_sidebar_real_layout(show_sidebar=target_visible, target_w=target_sb_w)
                except Exception:
                    pass

        self._sidebar_anim_id = self.root.after(1, _step)
        return True

    def _apply_sidebar_compact_state(self, animated: bool = True):
        ov = getattr(self, "_transition_overlay", None)
        was_ov = bool(ov is not None and ov.active)
        cur_x = ov.cur_sb_x if was_ov else 0
        cur_w = ov.cur_sb_w if was_ov else None
        cur_fade = ov.cur_fade if was_ov else 1.0
        cur_compact = ov.cur_compact if was_ov else (not self.sidebar_compact)

        gen = self._cancel_sidebar_anim()
        if not animated or os.environ.get("PYTEST_CURRENT_TEST") or is_reduced_motion() or not self.sidebar_visible:
            self._apply_sidebar_compact_immediate()
            return

        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED
        if cur_w is None:
            try:
                cur_w = self.sidebar_frame.winfo_width()
                if cur_w < SIDEBAR_WIDTH_COMPACT or cur_w > SIDEBAR_WIDTH_EXPANDED:
                    cur_w = SIDEBAR_WIDTH_EXPANDED if self.sidebar_compact else SIDEBAR_WIDTH_COMPACT
            except Exception:
                cur_w = SIDEBAR_WIDTH_EXPANDED if self.sidebar_compact else SIDEBAR_WIDTH_COMPACT

        if not self._run_overlay_transition(
            mode="compact",
            duration=0.25,
            start_sb_x=cur_x,
            start_sb_w=cur_w,
            start_fade=cur_fade,
            start_compact=cur_compact,
            target_sb_x=0,
            target_sb_w=target_w,
            target_compact=self.sidebar_compact,
            target_visible=True,
            gen=gen,
        ):
            self._apply_sidebar_compact_immediate()

    def _apply_sidebar_compact_immediate(self):
        self._cancel_sidebar_anim()
        ov = getattr(self, "_transition_overlay", None)
        if ov is not None and ov.active:
            ov.hide()
        self._end_slide_modes(redraw=False)
        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED
        self._commit_sidebar_real_layout(show_sidebar=self.sidebar_visible, target_w=target_w)

    def toggle_sidebar(self):
        ov = getattr(self, "_transition_overlay", None)
        was_ov = bool(ov is not None and ov.active)
        cur_x = ov.cur_sb_x if was_ov else None
        cur_w = ov.cur_sb_w if was_ov else None
        cur_fade = ov.cur_fade if was_ov else 1.0
        cur_compact = ov.cur_compact if was_ov else self.sidebar_compact

        gen = self._cancel_sidebar_anim()
        immediate = bool(os.environ.get("PYTEST_CURRENT_TEST") or is_reduced_motion())
        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED

        if self.sidebar_visible:
            self.sidebar_visible = False
            if immediate:
                if ov is not None and ov.active:
                    ov.hide()
                self._commit_sidebar_real_layout(show_sidebar=False, target_w=target_w)
                return

            start_x = cur_x if cur_x is not None else 0
            start_w = cur_w if cur_w is not None else target_w
            if not self._run_overlay_transition(
                mode="visibility",
                duration=0.24,
                start_sb_x=start_x,
                start_sb_w=start_w,
                start_fade=cur_fade,
                start_compact=cur_compact,
                target_sb_x=-(target_w + 16),
                target_sb_w=target_w,
                target_compact=self.sidebar_compact,
                target_visible=False,
                gen=gen,
            ):
                self._commit_sidebar_real_layout(show_sidebar=False, target_w=target_w)
        else:
            self.sidebar_visible = True
            if immediate:
                if ov is not None and ov.active:
                    ov.hide()
                self.sidebar_frame.configure(width=target_w)
                self._commit_sidebar_real_layout(show_sidebar=True, target_w=target_w)
                return

            start_x = cur_x if cur_x is not None else -(target_w + 16)
            start_w = cur_w if cur_w is not None else target_w
            if not self._run_overlay_transition(
                mode="visibility",
                duration=0.24,
                start_sb_x=start_x,
                start_sb_w=start_w,
                start_fade=cur_fade,
                start_compact=cur_compact,
                target_sb_x=0,
                target_sb_w=target_w,
                target_compact=self.sidebar_compact,
                target_visible=True,
                gen=gen,
            ):
                self._commit_sidebar_real_layout(show_sidebar=True, target_w=target_w)

    def apply_language(self, lang: str):
        """Applies language ('id' or 'en') across every live window, widget, canvas cache, overlay, and open dialog.

        Expects settings to hold the target language (though ensures runtime alignment without redundant disk writes
        if already saved). Each UI section is isolated in its own try/except so a single component failure cannot
        abort subsequent components. Transient dialogs (AddUrlDialog / DownloadInfoDialog) read active language via
        tr() / settings.get_language() whenever opened.
        """
        norm_lang = "en" if str(lang or "").lower() == "en" else "id"
        self._active_lang = norm_lang
        try:
            if self.settings.get_language() != norm_lang:
                self.settings.set_language(norm_lang)
        except Exception:
            logger.exception("apply_language(%s): failed ensuring settings language", norm_lang)

        def _step(name: str, fn):
            try:
                fn()
            except Exception:
                logger.exception("apply_language(%s): section '%s' failed", norm_lang, name)

        # 1. Window title
        _step("window_title", lambda: self.root.title(tr("app_name", lang=norm_lang)))

        # 2. Menubar & table context menu
        def _upd_menus():
            self._build_menu()
            self._build_context_menu()

        _step("menus", _upd_menus)

        # 3. System tray menu
        def _upd_tray():
            new_m = self._build_tray_menu()
            if hasattr(self, "tray_icon") and self.tray_icon and new_m:
                self.tray_icon.menu = new_m

        _step("tray_menu", _upd_tray)

        # 4. Header, search placeholder, compact toolbar & tooltips
        def _upd_header_and_toolbar():
            if hasattr(self, "lbl_page_title") and self.lbl_page_title:
                self.lbl_page_title.config(text=self._get_page_title_for_key(self.active_category_filter))
            if hasattr(self, "btn_add") and self.btn_add:
                self.btn_add.config(text=tr("tb_add_url", lang=norm_lang), tooltip=tr("tip_add", lang=norm_lang))
            if hasattr(self, "btn_opts") and self.btn_opts:
                self.btn_opts.config(text="", tooltip=tr("tip_settings", lang=norm_lang))
            if hasattr(self, "btn_compact_folder") and self.btn_compact_folder:
                self.btn_compact_folder.config(tooltip=tr("tip_folder", lang=norm_lang))
            if hasattr(self, "btn_hamburger") and self.btn_hamburger:
                self.btn_hamburger.config(tooltip=tr("tip_toggle_sidebar", lang=norm_lang))

            if hasattr(self, "search_entry") and self.search_entry:
                new_ph = tr("tb_search_placeholder", lang=norm_lang)
                KNOWN_PHS = {
                    "Cari unduhan",
                    "Cari unduhan...",
                    "Search downloads",
                    "Search downloads...",
                    "Cari...",
                    "Search...",
                    "",
                }
                if hasattr(self, "search_entry_capsule") and self.search_entry_capsule:
                    old_ph = self.search_entry_capsule.placeholder
                    cur_raw = self.search_entry.get().strip()
                    self.search_entry_capsule._full_placeholder = new_ph
                    self.search_entry_capsule.placeholder = new_ph
                    if cur_raw == old_ph or cur_raw in KNOWN_PHS:
                        self.search_entry.delete(0, tk.END)
                        self.search_entry.insert(0, new_ph)
                        self.search_entry.config(fg=THEME["text_secondary"])
                else:
                    cur_s = self.search_entry.get().strip()
                    if cur_s in KNOWN_PHS:
                        self.search_entry.delete(0, tk.END)
                        self.search_entry.insert(0, new_ph)
                        self.search_entry.config(fg=THEME["text_secondary"])
            self._update_header_layout()
            self._sync_contextual_toolbar(allow_animate=False)
            self.toolbar_buttons = [
                (self.btn_add, tr("tip_add", lang=norm_lang)),
                (self.btn_opts, tr("tip_settings", lang=norm_lang)),
                (
                    self.btn_toggle_pause_resume,
                    tr("tip_resume", lang=norm_lang)
                    if (self.btn_toggle_pause_resume and self.btn_toggle_pause_resume.cget("icon") == "resume")
                    else tr("tip_pause", lang=norm_lang),
                ),
                (self.btn_delete, tr("tip_delete", lang=norm_lang)),
                (self.btn_clean, tr("tip_clear", lang=norm_lang)),
                (self.btn_start_all_queued, tr("tip_start_all", lang=norm_lang)),
            ]

        _step("header_and_toolbar", _upd_header_and_toolbar)

        # 5. Transfer Strip labels
        def _upd_transfer_strip():
            if hasattr(self, "stat_bar") and hasattr(self.stat_bar, "refresh_labels"):
                self.stat_bar.refresh_labels()

        _step("transfer_strip", _upd_transfer_strip)

        # 6. Sidebar sections, navigation items, and Storage card
        def _upd_sidebar():
            if hasattr(self, "lbl_sec_pustaka") and self.lbl_sec_pustaka:
                self.lbl_sec_pustaka.config(text=tr("sec_library", lang=norm_lang))
            if hasattr(self, "lbl_sec_kategori") and self.lbl_sec_kategori:
                self.lbl_sec_kategori.config(text=tr("sec_categories_short", lang=norm_lang))
            if hasattr(self, "frame_sec_kategori") and self.frame_sec_kategori:
                self.frame_sec_kategori._redraw(force=True)
            if hasattr(self, "storage_card") and self.storage_card:
                self.storage_card.lbl_title.config(text=tr("sec_saving_to", lang=norm_lang))
                self.storage_card.btn_open.config(text=tr("sb_open_folder", lang=norm_lang), tooltip=tr("tip_folder", lang=norm_lang))
                tip = getattr(self.storage_card.btn_open, "tooltip_obj", None)
                if tip:
                    tip.set_text(tr("tip_folder", lang=norm_lang))
                self.storage_card._redraw(force=True)

            key_map = {
                "all": "nav_all",
                "in_progress": "nav_in_progress",
                "finished": "nav_finished",
                "failed": "nav_failed",
                "video": "cat_video",
                "music": "cat_music",
                "pictures": "cat_pictures",
                "programs": "cat_programs",
                "documents": "cat_documents",
                "compressed": "cat_compressed",
            }
            for k, tr_k in key_map.items():
                if k in self.sidebar_items:
                    self.sidebar_items[k].set_label(tr(tr_k, lang=norm_lang))

        _step("sidebar_and_storage", _upd_sidebar)

        # 7. Table headings, row status/Retry labels, empty state, and status bar
        def _upd_table_and_statusbar():
            if hasattr(self, "empty_state_frame") and self.empty_state_frame:
                self.empty_state_frame.itemconfigure(self.empty_state_title_id, text=tr("empty_title", lang=norm_lang))
                self.empty_state_frame.itemconfigure(self.empty_state_desc_id, text=tr("empty_desc", lang=norm_lang))
                if hasattr(self, "btn_empty_add") and self.btn_empty_add:
                    self.btn_empty_add.config(text=tr("empty_btn", lang=norm_lang), tooltip=tr("tip_add", lang=norm_lang))
            self._tick_ui()
            if hasattr(self, "lbl_settings_notice") and getattr(self, "_corrupt_notice_backup", None):
                self.lbl_settings_notice.config(
                    text=tr("settings_corrupt_notice", backup=os.path.basename(self._corrupt_notice_backup), lang=norm_lang)
                )
            if hasattr(self, "lbl_resume_notice") and getattr(self, "_resume_notice_raw", None):
                self._reflow_statusbar()
            if hasattr(self, "tree") and hasattr(self.tree, "refresh_language"):
                self.tree.refresh_language()

        _step("table_and_statusbar", _upd_table_and_statusbar)

        # 8. Details panel snapshot & redraw
        def _upd_details():
            panel = getattr(self, "details_panel", None)
            if panel is None:
                return
            tids = self._get_selected_task_ids()
            valid_tasks = [t for t in (self.queue.get_task(tid) for tid in tids) if t is not None]
            panel._paint_state.pop("static_sig", None)
            self._details_slide_snap = build_details_snapshot(self, valid_tasks, lang=norm_lang)
            self._sync_details_panel(valid_tasks, allow_animate=False)
            if panel.cur_width > 0 or panel.target_width > 0:
                panel._redraw_fg()

        _step("details_panel", _upd_details)

        # 9. ResizeOverlay & transition overlay cached text/button bitmaps
        def _upd_overlays():
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and hasattr(ov_res, "invalidate_text_caches"):
                ov_res.invalidate_text_caches()
            tr_ov = getattr(self, "_transition_overlay", None)
            if tr_ov is not None and hasattr(tr_ov, "_sc_caches") and isinstance(tr_ov._sc_caches, dict):
                fb_s = tr_ov._sc_caches.get("fallback_pils")
                if isinstance(fb_s, dict):
                    fb_s.clear()

        _step("overlays", _upd_overlays)

        # 10. Active completion & progress modals (queued completion items read tr() on creation)
        def _upd_dialogs():
            comp_dlg = getattr(self, "_complete_dialog", None)
            if comp_dlg is not None and hasattr(comp_dlg, "refresh_language"):
                comp_dlg.refresh_language()
            for pd in list(getattr(self, "progress_dialogs", {}).values()):
                if pd is not None and hasattr(pd, "refresh_language"):
                    pd.refresh_language()
                    raw_n = getattr(pd, "_raw_notice_text", None)
                    if raw_n:
                        pd.set_notice(self._translate_resume_notice(raw_n, lang=norm_lang), raw_message=raw_n)

        _step("open_dialogs", _upd_dialogs)

    def set_language(self, lang: str):
        """Saves and applies the application language ('id' or 'en') across the entire UI."""
        norm_lang = "en" if str(lang or "").lower() == "en" else "id"
        self.settings.set_language(norm_lang)
        self.apply_language(norm_lang)

    def sort_by_column(self, col: str):
        col_map = {"name": 0, "status": 1, "size": 2, "speed": 3}
        idx = col_map.get(col, 0)

        def _sort_key(item_id: str):
            rec = self.tree.item(item_id)
            vals = rec.get("values", ()) if isinstance(rec, dict) else ()
            meta = rec.get("meta", {}) if isinstance(rec, dict) else {}
            if col == "size" and isinstance(meta, dict) and "total_bytes" in meta:
                return (0, int(meta.get("total_bytes", 0)))
            if col == "speed" and isinstance(meta, dict) and "speed_bps" in meta:
                return (0, float(meta.get("speed_bps", 0.0)))
            raw = str(vals[idx]) if len(vals) > idx else ""
            return (1, raw.lower())

        items = sorted(self.tree.get_children(""), key=_sort_key)
        for index, item in enumerate(items):
            self.tree.move(item, "", index)

    def export_to_text_file(self, path: Optional[str] = None):
        target_path = path
        if not target_path:
            target_path = filedialog.asksaveasfilename(
                parent=self.root,
                defaultextension=".txt",
                filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
                title=tr("export_dialog_title"),
            )
        if target_path:
            tasks = self.queue.list_tasks()
            urls = [t.url for t in tasks if t.url]
            with open(target_path, "w", encoding="utf-8") as f:
                f.write("\n".join(urls) + "\n")

    def import_from_text_file(self, path: Optional[str] = None):
        target_path = path
        if not target_path:
            target_path = filedialog.askopenfilename(
                parent=self.root,
                filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
                title=tr("import_dialog_title"),
            )
        if target_path and os.path.exists(target_path):
            with open(target_path, "r", encoding="utf-8") as f:
                raw_lines = [l.strip() for l in f if l.strip()]
            added_tids: list[str] = []
            for raw_u in raw_lines:
                try:
                    u = validate_download_url(raw_u)
                except InvalidDownloadUrlError:
                    continue
                fname_seed = sanitize_client_filename("", url=u, default_stem="downloaded_file.bin")
                category = self._detect_category(u, fname_seed)
                fname = sanitize_client_filename("", url=u, category=category, default_stem="downloaded_file.bin")
                folder = settings.get_category_path(category)
                try:
                    out_path = resolve_safe_output_path(folder, fname)
                except UnsafePathError:
                    continue
                tid = self.queue.add_task(url=u, output_path=out_path)
                t_obj = self.queue.get_task(tid)
                if t_obj:
                    t_obj.status = TaskStatus.QUEUED
                    t_obj.num_parts = settings.get_max_connections()
                    t_obj._needs_initial_probe_explicit = True  # type: ignore[attr-defined]
                added_tids.append(tid)
            if added_tids:
                self._persist_queue(force=True)
                self._dispatch_tasks_via_scheduler(added_tids, force_single=False)

    def show_tip_of_the_day(self):
        messagebox.showinfo(
            tr("tip_dialog_title"),
            tr("tip_dialog_body"),
        )

    def check_for_updates(self):
        messagebox.showinfo(
            tr("update_dialog_title"),
            tr("update_dialog_body"),
        )


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    import ctypes
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass

    root = tk.Tk()
    app = JPDApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
