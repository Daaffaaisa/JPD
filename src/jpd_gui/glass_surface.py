"""Glass surface compositing primitives, Win32 client capture, and canvas text adapters."""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Optional

from jpd_gui.theme import (
    AmbientMeshEngine,
    FONT_BODY,
    FONT_DISPLAY,
    GLASS_BORDER_RGBA,
    GLASS_FILL_RGBA,
    RADIUS_PANEL,
    THEME,
    draw_liquid_glass_panel,
    draw_round_rectangle,
    get_widget_root_coords,
    is_opaque_mode,
    is_reduced_motion,
    render_button_rgba,
    round_rectangle_points,
)

logger = logging.getLogger(__name__)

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


def _drain_window_paint(root: tk.Misc):
    """Flush pending Tk geometry and paint events immediately without sleeping."""
    try:
        root.update_idletasks()
        for _ in range(128):
            if not root.tk.dooneevent(38):
                break
    except Exception:
        pass
