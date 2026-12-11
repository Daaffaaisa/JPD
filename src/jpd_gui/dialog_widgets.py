"""Shared Liquid Glass modal components for Stage F-1 dialogs."""

from __future__ import annotations

import ctypes
import os
import sys
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Callable, Optional

from jpd_gui.theme import (
    THEME,
    FONT_BODY,
    FONT_HEADING,
    FONT_SMALL,
    FONT_DISPLAY,
    RADIUS_BTN,
    RADIUS_ROW,
    MODAL_GLASS_RGBA,
    MODAL_BORDER_RGBA,
    WARN_HARD_FILL_RGBA,
    WARN_HARD_BORDER_RGBA,
    WARN_INFO_FILL_RGBA,
    WARN_INFO_BORDER_RGBA,
    Tooltip,
    composite_rgba_hex,
    dialog_font,
    draw_round_rectangle,
    get_dpi_scale,
    get_hd_icon_image,
    interpolate_color,
    is_keyboard_focus_visible,
    is_opaque_mode,
    is_reduced_motion,
    mark_focus_visible,
    render_rounded_rect_photo,
    scale_px,
)


def modal_surface_palette() -> dict[str, Any]:
    """Returns consistent modal fill/border tokens matching mockup flat areas."""
    if is_opaque_mode():
        modal = THEME["surface"]           # #121722 solid opaque fallback
        return {
            "modal": modal,
            "card": "#0e121b",
            "card_border": "#283246",
            "input": "#0b0f17",
            "input_border": "#283246",
            "footer": "#0f141e",
            "divider": "#283246",
            "border": "#283246",
            "pill_bg": "#0f222e",
            "pill_border": "#235a71",
            "popup_bg": "#151c2a",
            "popup_hover": "#1d2a3d",
            "card_rgba": (0, 0, 0, 56),
            "border_rgba": (255, 255, 255, 26),
            "btn_sec_rgba": (255, 255, 255, 18),
            "btn_sec_hover_rgba": (255, 255, 255, 28),
            "btn_sec_border_rgba": (255, 255, 255, 26),
        }
    # Mockup renders rgba(15,20,32,.88) over dark mesh backdrop (~#0e141f representative flat value)
    modal = "#0e141f"
    border_hex = composite_rgba_hex((255, 255, 255, 26), modal)
    return {
        "modal": modal,
        "card": composite_rgba_hex((0, 0, 0, 56), modal),      # rgba(0,0,0,.22) -> #0b1018 (~11,16,24)
        "card_border": border_hex,                             # rgba(255,255,255,.10) uniform 1px
        "input": composite_rgba_hex((0, 0, 0, 64), modal),     # rgba(0,0,0,.25) -> #0b0f17 (~11,15,23)
        "input_border": border_hex,
        "footer": composite_rgba_hex((0, 0, 0, 51), modal),    # rgba(0,0,0,.20) -> #0b1019 (11,16,25)
        "divider": border_hex,                                 # 1px rgba(255,255,255,.10)
        "border": border_hex,
        "pill_bg": "#0d202c",
        "pill_border": "#22556b",
        "popup_bg": "#111825",
        "popup_hover": "#192638",
        "card_rgba": (0, 0, 0, 56),
        "border_rgba": (255, 255, 255, 26),
        "btn_sec_rgba": (255, 255, 255, 18),                   # rgba(255,255,255,.07) -> (28,33,41)
        "btn_sec_hover_rgba": (255, 255, 255, 28),             # rgba(255,255,255,.11)
        "btn_sec_border_rgba": (255, 255, 255, 26),            # rgba(255,255,255,.10)
    }


class ModalAfterTracker:
    """Tracks Tk `after` timer IDs on a modal Toplevel and cancels all on close."""

    def __init__(self, top: tk.Toplevel):
        self.top = top
        self._ids: set[str] = set()
        self._bound = False
        self._ensure_destroy_binding()

    def _ensure_destroy_binding(self):
        if self._bound:
            return
        self._bound = True
        try:
            self.top.bind("<Destroy>", self._on_destroy, add="+")
        except Exception:
            pass

    def _on_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.top:
            return
        self.cancel_all()

    def schedule(self, delay_ms: int, callback: Callable[[], None]) -> Optional[str]:
        """Schedules an `after` callback safely, unregistering when it runs or cancels."""
        try:
            if not self.top.winfo_exists():
                return None
        except Exception:
            return None

        holder: list[Optional[str]] = [None]

        def _wrapped():
            aid = holder[0]
            if aid is not None:
                self._ids.discard(aid)
            try:
                if self.top.winfo_exists():
                    callback()
            except Exception:
                pass

        try:
            aid = self.top.after(max(1, int(delay_ms)), _wrapped)
            holder[0] = aid
            self._ids.add(aid)
            return aid
        except Exception:
            return None

    def cancel(self, aid: Optional[str]):
        if not aid:
            return
        self._ids.discard(aid)
        try:
            self.top.after_cancel(aid)
        except Exception:
            pass

    def cancel_all(self):
        for aid in list(self._ids):
            self._ids.discard(aid)
            try:
                self.top.after_cancel(aid)
            except Exception:
                pass


def configure_minimizable_dialog_chrome(top: tk.Toplevel, *, allow_maximize: bool = False) -> None:
    """Configures a standalone download dialog Toplevel on Windows so its native Minimize button
    (`WS_MINIMIZEBOX` + `SC_MINIMIZE` + `WS_EX_APPWINDOW`) works reliably and independently
    whether the main window is visible or minimized to the system tray."""
    if sys.platform != "win32" or top is None:
        return
    try:
        if not top.winfo_exists():
            return
        user32 = ctypes.windll.user32
        raw_id = int(top.winfo_id())
        hwnd = int(user32.GetAncestor(raw_id, 2) or user32.GetParent(raw_id) or raw_id)
        if not hwnd:
            return
        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        WS_MINIMIZEBOX = 0x00020000
        WS_MAXIMIZEBOX = 0x00010000
        WS_EX_APPWINDOW = 0x00040000
        WS_EX_TOOLWINDOW = 0x00000080
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED

        style = int(user32.GetWindowLongW(hwnd, GWL_STYLE) or 0)
        new_style = style | WS_MINIMIZEBOX
        if not allow_maximize:
            new_style &= ~WS_MAXIMIZEBOX
        if new_style != style:
            user32.SetWindowLongW(hwnd, GWL_STYLE, new_style)

        ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE) or 0)
        new_ex = (ex_style | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        if new_ex != ex_style:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_ex)

        # Ensure SC_MINIMIZE is enabled in the native system menu
        SC_MINIMIZE = 0xF020
        SC_MAXIMIZE = 0xF030
        MF_BYCOMMAND = 0x0000
        MF_ENABLED = 0x0000
        MF_GRAYED = 0x0001
        hmenu = user32.GetSystemMenu(hwnd, False)
        if hmenu:
            user32.EnableMenuItem(hmenu, SC_MINIMIZE, MF_BYCOMMAND | MF_ENABLED)
            if not allow_maximize:
                user32.EnableMenuItem(hmenu, SC_MAXIMIZE, MF_BYCOMMAND | MF_GRAYED)

        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)
    except Exception:
        pass


def release_widget_tree_photos(root_widget: Any) -> None:
    """Deterministically releases all per-widget PhotoImage references across a Tk subtree on dialog close,
    freeing Win32 HBITMAP GDI handles immediately even when widget<->callback cycles delay cyclic GC."""
    if root_widget is None:
        return
    try:
        from PIL import ImageTk
        photo_types: tuple[type, ...] = (tk.PhotoImage, ImageTk.PhotoImage)
    except Exception:
        photo_types = (tk.PhotoImage,)

    stack: list[Any] = [root_widget]
    seen: set[int] = set()
    while stack:
        w = stack.pop()
        wid = id(w)
        if wid in seen:
            continue
        seen.add(wid)
        try:
            for ch in w.winfo_children():
                stack.append(ch)
        except Exception:
            pass
        try:
            wdict = getattr(w, "__dict__", None)
            if not isinstance(wdict, dict):
                continue
            for attr, val in list(wdict.items()):
                if attr in ("master", "tk", "_w", "children", "widgetName"):
                    continue
                if isinstance(val, photo_types):
                    wdict[attr] = None
                elif isinstance(val, dict) and any(isinstance(v, photo_types) for v in val.values()):
                    val.clear()
                elif isinstance(val, list) and any(isinstance(v, photo_types) for v in val):
                    val.clear()
                elif isinstance(val, tuple) and any(isinstance(v, photo_types) for v in val):
                    wdict[attr] = ()
        except Exception:
            pass


_WORK_AREA_OVERRIDE: Optional[tuple[int, int, int, int]] = None


def set_work_area_override(rect: Optional[tuple[int, int, int, int]]) -> None:
    """Overrides the active monitor work area `(left, top, width, height)` for deterministic multi-display tests."""
    global _WORK_AREA_OVERRIDE
    if rect is None:
        _WORK_AREA_OVERRIDE = None
    else:
        lx, ty, ww, wh = rect
        _WORK_AREA_OVERRIDE = (int(lx), int(ty), max(320, int(ww)), max(240, int(wh)))


def get_work_area_override() -> Optional[tuple[int, int, int, int]]:
    return _WORK_AREA_OVERRIDE


def get_window_frame_chrome(widget: Any = None) -> tuple[int, int]:
    """Returns estimated non-client outer window chrome `(nc_w, nc_h)` (borders + title bar) in Tk pixels."""
    s = get_dpi_scale(widget)
    if sys.platform == "win32":
        try:
            user32 = ctypes.windll.user32
            # Use standard Win32 metrics scaled if process is DPI-virtualized or using simulated DPI scale
            cy_cap = int(user32.GetSystemMetrics(4) or 23)     # SM_CYCAPTION
            cx_frm = int(user32.GetSystemMetrics(32) or 4)     # SM_CXSIZEFRAME
            cy_frm = int(user32.GetSystemMetrics(33) or 4)     # SM_CYSIZEFRAME
            pad = int(user32.GetSystemMetrics(92) or 4)        # SM_CXPADDEDBORDER
            base_w = max(12, 2 * (cx_frm + pad))
            base_h = max(32, cy_cap + 2 * (cy_frm + pad))
            # Ensure chrome grows appropriately when simulated/monitor DPI > 1.0
            return (max(base_w, scale_px(16, scale=s)), max(base_h, scale_px(40, scale=s)))
        except Exception:
            pass
    return (scale_px(16, scale=s), scale_px(40, scale=s))


def get_monitor_work_area(widget: Any = None) -> tuple[int, int, int, int]:
    """Returns the active monitor work area `(left, top, width, height)` excluding the taskbar.

    Queries Win32 `MonitorFromWindow` + `GetMonitorInfoW` (`rcWork`) with `SPI_GETWORKAREA` fallback,
    mapped into Tk screen coordinates. Respects `set_work_area_override(...)` for testing.
    """
    if _WORK_AREA_OVERRIDE is not None:
        return _WORK_AREA_OVERRIDE

    tk_sw = 1920
    tk_sh = 1080
    if widget is not None:
        try:
            tk_sw = max(320, int(widget.winfo_screenwidth() or 1920))
            tk_sh = max(240, int(widget.winfo_screenheight() or 1080))
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            import ctypes.wintypes as wt

            user32 = ctypes.windll.user32

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wt.DWORD),
                    ("rcMonitor", wt.RECT),
                    ("rcWork", wt.RECT),
                    ("dwFlags", wt.DWORD),
                ]

            hwnd = 0
            if widget is not None:
                try:
                    raw_id = int(widget.winfo_id())
                    hwnd = int(user32.GetAncestor(raw_id, 2) or user32.GetParent(raw_id) or raw_id)
                except Exception:
                    hwnd = 0

            hmon = user32.MonitorFromWindow(hwnd, 2) if hwnd else 0  # MONITOR_DEFAULTTONEAREST = 2
            if hmon:
                mi = _MONITORINFO()
                mi.cbSize = ctypes.sizeof(_MONITORINFO)
                if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                    mw = max(1, mi.rcMonitor.right - mi.rcMonitor.left)
                    mh = max(1, mi.rcMonitor.bottom - mi.rcMonitor.top)
                    wl = int(mi.rcWork.left)
                    wt_y = int(mi.rcWork.top)
                    ww = max(320, int(mi.rcWork.right - mi.rcWork.left))
                    wh = max(240, int(mi.rcWork.bottom - mi.rcWork.top))
                    # Align into Tk screen coordinate space if Tk is DPI-virtualized relative to physical monitor
                    if abs(mh - tk_sh) > 24 and mh > 0:
                        rx = tk_sw / float(mw)
                        ry = tk_sh / float(mh)
                        wl = int(round(wl * rx))
                        wt_y = int(round(wt_y * ry))
                        ww = max(320, int(round(ww * rx)))
                        wh = max(240, int(round(wh * ry)))
                    return (wl, wt_y, ww, wh)

            # Fallback: SystemParametersInfoW(SPI_GETWORKAREA = 0x0030)
            rc = wt.RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):
                ww = max(320, int(rc.right - rc.left))
                wh = max(240, int(rc.bottom - rc.top))
                if wh > tk_sh + 24 and tk_sh > 0:
                    ratio = tk_sh / float(max(wh + 48, tk_sh))
                    ww = max(320, int(round(ww * ratio)))
                    wh = max(240, int(round(wh * ratio)))
                return (int(rc.left), int(rc.top), ww, wh)
        except Exception:
            pass

    return (0, 0, tk_sw, max(240, tk_sh - 48))


def max_client_size_for_work_area(
    widget: Any = None,
    *,
    margin_x: int = 12,
    margin_y: int = 12,
) -> tuple[int, int]:
    """Returns the maximum safe client `(width, height)` that fits inside the active monitor work area
    including title bar and window borders."""
    _wx, _wy, work_w, work_h = get_monitor_work_area(widget)
    nc_w, nc_h = get_window_frame_chrome(widget)
    max_w = max(320, work_w - nc_w - max(0, int(margin_x)))
    max_h = max(220, work_h - nc_h - max(0, int(margin_y)))
    return (max_w, max_h)


def _is_rect_fully_covered(
    target_rect: tuple[int, int, int, int],
    occluder_rects: list[tuple[int, int, int, int]],
    *,
    max_fragments: int = 32,
) -> bool:
    """Returns True iff `target_rect` `(l, t, r, b)` is 100% covered by the union of `occluder_rects`.

    Uses exact virtual-screen rectangle subtraction (safe with negative multi-monitor coordinates).
    If even a 1px strip remains uncovered (partial overlap), returns False so partially visible
    dialogs continue updating normally.
    """
    tl, tt, tr_x, tb = target_rect
    if tr_x <= tl or tb <= tt:
        return True
    uncovered: list[tuple[int, int, int, int]] = [(tl, tt, tr_x, tb)]
    for ol, ot, or_x, ob in occluder_rects:
        if or_x <= ol or ob <= ot:
            continue
        # Fast reject: occluder does not intersect target at all (e.g., on another monitor)
        if or_x <= tl or ol >= tr_x or ob <= tt or ot >= tb:
            continue
        next_uncovered: list[tuple[int, int, int, int]] = []
        for ul, ut, ur, ub in uncovered:
            if or_x <= ul or ol >= ur or ob <= ut or ot >= ub:
                next_uncovered.append((ul, ut, ur, ub))
                continue
            # Split remaining uncovered region around intersection into up to 4 disjoint rects
            if ot > ut:
                next_uncovered.append((ul, ut, ur, ot))
            if ob < ub:
                next_uncovered.append((ul, ob, ur, ub))
            mid_t = max(ut, ot)
            mid_b = min(ub, ob)
            if mid_b > mid_t:
                if ol > ul:
                    next_uncovered.append((ul, mid_t, ol, mid_b))
                if or_x < ur:
                    next_uncovered.append((or_x, mid_t, ur, mid_b))
        uncovered = next_uncovered
        if not uncovered:
            return True
        if len(uncovered) > max_fragments:
            # Conservative fallback: treat complex fragmented stacks as visible
            return False
    return False


def _get_win32_visible_rect(user32: Any, dwmapi: Any, hwnd: int) -> Optional[tuple[int, int, int, int]]:
    """Returns actual visible frame bounds `(l, t, r, b)` excluding Windows 10/11 invisible drop-shadow borders."""
    import ctypes.wintypes as wt

    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    rc = wt.RECT()
    if dwmapi is not None:
        try:
            hr = int(dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rc), ctypes.sizeof(rc)))
            if hr == 0 and rc.right > rc.left and rc.bottom > rc.top:
                return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
        except Exception:
            pass
    if user32.GetWindowRect(hwnd, ctypes.byref(rc)) and rc.right > rc.left and rc.bottom > rc.top:
        return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    return None


def is_window_effectively_visible(top: Any) -> bool:
    """Returns False ONLY if `top` is destroyed, minimized (`iconic`), withdrawn, unmapped,
    or 100% geometrically covered by opaque higher Win32 top-level windows (walking `GW_HWNDPREV`,
    which covers both normal and `WS_EX_TOPMOST` bands across all monitors).
    Partially visible dialogs always return True."""
    if top is None:
        return False
    try:
        if not top.winfo_exists():
            return False
        if top.state() in ("iconic", "withdrawn"):
            return False
        if not top.winfo_viewable():
            return False
    except Exception:
        return False

    if sys.platform == "win32":
        try:
            import ctypes.wintypes as wt

            user32 = ctypes.windll.user32
            dwmapi = getattr(ctypes.windll, "dwmapi", None)
            raw_id = int(top.winfo_id())
            hwnd = int(user32.GetAncestor(raw_id, 2) or user32.GetParent(raw_id) or raw_id)
            if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return False
            target_rect = _get_win32_visible_rect(user32, dwmapi, hwnd)
            if target_rect is None:
                return True
            tl, tt, tr_x, tb = target_rect

            GW_HWNDPREV = 3
            DWMWA_CLOAKED = 14
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            occluders: list[tuple[int, int, int, int]] = []
            cur = user32.GetWindow(hwnd, GW_HWNDPREV)
            steps = 0
            while cur and steps < 64:
                steps += 1
                if user32.IsWindowVisible(cur) and not user32.IsIconic(cur):
                    # Skip cloaked UWP/system windows
                    cloaked = wt.DWORD(0)
                    if dwmapi is not None:
                        try:
                            dwmapi.DwmGetWindowAttribute(cur, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
                        except Exception:
                            cloaked.value = 0
                    if cloaked.value == 0:
                        hrect = _get_win32_visible_rect(user32, dwmapi, cur)
                        if hrect is not None:
                            hl, ht, hr_x, hb = hrect
                            # Only consider higher windows that actually overlap target_rect
                            if hr_x > tl and hl < tr_x and hb > tt and ht < tb:
                                ex_style = int(user32.GetWindowLongW(cur, -20) or 0)  # GWL_EXSTYLE
                                if not (ex_style & WS_EX_TRANSPARENT):
                                    is_opaque = True
                                    if ex_style & WS_EX_LAYERED:
                                        alpha = wt.BYTE(255)
                                        flags = wt.DWORD(0)
                                        if user32.GetLayeredWindowAttributes(cur, None, ctypes.byref(alpha), ctypes.byref(flags)):
                                            if (flags.value & 0x2) and alpha.value < 245:
                                                is_opaque = False
                                    if is_opaque:
                                        occluders.append(hrect)
                                        if _is_rect_fully_covered(target_rect, occluders):
                                            return False
                cur = user32.GetWindow(cur, GW_HWNDPREV)
        except Exception:
            pass
    return True


def center_modal_on_parent(
    top: tk.Toplevel,
    parent: Any,
    width: int,
    height: int,
    *,
    margin_x: int = 12,
    margin_y: int = 12,
) -> tuple[int, int, int, int]:
    """Clamps `(width, height)` to the active monitor work area and centers `top` on `parent`,
    guaranteeing the entire outer frame (title bar + footer) stays visible inside the work area."""
    clamped_w = int(width)
    clamped_h = int(height)
    x = 8
    y = 8
    try:
        top.update_idletasks()
        ref_widget = parent if (parent is not None and getattr(parent, "winfo_exists", lambda: False)()) else top
        work_x, work_y, work_w, work_h = get_monitor_work_area(ref_widget)
        nc_w, nc_h = get_window_frame_chrome(top)
        max_cw = max(320, work_w - nc_w - max(0, int(margin_x)))
        max_ch = max(220, work_h - nc_h - max(0, int(margin_y)))
        clamped_w = min(int(width), max_cw)
        clamped_h = min(int(height), max_ch)

        use_parent = False
        if parent is not None:
            try:
                if parent.winfo_exists() and parent.winfo_viewable() and parent.winfo_width() > 60:
                    pw = parent.winfo_width()
                    ph = parent.winfo_height()
                    px = parent.winfo_rootx()
                    py = parent.winfo_rooty()
                    x = px + (pw - clamped_w) // 2
                    y = py + (ph - clamped_h) // 2
                    use_parent = True
            except Exception:
                use_parent = False
        if not use_parent:
            x = work_x + (work_w - (clamped_w + nc_w)) // 2
            y = work_y + (work_h - (clamped_h + nc_h)) // 2

        min_x = work_x + 4
        min_y = work_y + 4
        max_x = max(min_x, work_x + work_w - (clamped_w + nc_w) - 4)
        max_y = max(min_y, work_y + work_h - (clamped_h + nc_h) - 4)
        x = max(min_x, min(x, max_x))
        y = max(min_y, min(y, max_y))
        top.geometry(f"{int(clamped_w)}x{int(clamped_h)}+{int(x)}+{int(y)}")
    except Exception:
        pass
    return (clamped_w, clamped_h, x, y)


class ScrollableModalBody(tk.Frame):
    """Modal body container that acts identically to a plain Frame when content fits,
    and automatically activates a thin vertical GlassThinScrollbar when work-area height
    clamps the modal — keeping fixed footers anchored and visible."""

    def __init__(self, parent: tk.Widget, *, bg: str, scale: float = 1.0):
        super().__init__(parent, bg=bg, bd=0, highlightthickness=0)
        self._bg = bg
        self._scale = float(scale or 1.0)
        self._overflow = False
        self._sb_width = max(6, scale_px(6, scale=self._scale))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky=tk.NSEW)

        from jpd_gui.theme import GlassThinScrollbar

        self.scrollbar = GlassThinScrollbar(
            self,
            command=self.canvas.yview,
            width=self._sb_width,
            bg=bg,
        )
        self.scrollbar.grid(row=0, column=1, sticky=tk.NS, padx=(2, 2))
        self.scrollbar.grid_remove()
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.body = tk.Frame(self.canvas, bg=bg, bd=0, highlightthickness=0)
        self._win_id = self.canvas.create_window(0, 0, window=self.body, anchor=tk.NW)

        self.body.bind("<Configure>", self._sync_scroll_state, add="+")
        self.canvas.bind("<Configure>", self._sync_scroll_state, add="+")
        self._wheel_bound_top: Optional[tk.Misc] = None
        try:
            top = self.winfo_toplevel()
            top.bind("<MouseWheel>", self._on_mousewheel, add="+")
            self._wheel_bound_top = top
        except Exception:
            pass

    @property
    def is_scrolling(self) -> bool:
        return self._overflow

    def content_reqheight(self) -> int:
        try:
            self.body.update_idletasks()
            return max(1, int(self.body.winfo_reqheight()))
        except Exception:
            return 1

    def content_reqwidth(self) -> int:
        try:
            self.body.update_idletasks()
            return max(1, int(self.body.winfo_reqwidth()))
        except Exception:
            return 1

    def _sync_scroll_state(self, _event=None):
        try:
            if not self.winfo_exists() or not self.canvas.winfo_exists():
                return
            cw = max(1, int(self.canvas.winfo_width()))
            ch = max(1, int(self.canvas.winfo_height()))
            bh = max(1, int(self.body.winfo_reqheight()))
            if cw > 4:
                self.canvas.itemconfigure(self._win_id, width=cw)
            self.canvas.configure(scrollregion=(0, 0, max(cw, int(self.body.winfo_reqwidth())), bh))
            needs_scroll = ch > 20 and bh > ch + 2
            if needs_scroll != self._overflow:
                self._overflow = needs_scroll
                if needs_scroll:
                    self.scrollbar.grid()
                    self.scrollbar.set(*self.canvas.yview())
                else:
                    self.scrollbar.grid_remove()
                    self.canvas.yview_moveto(0.0)
            elif needs_scroll:
                self.scrollbar.set(*self.canvas.yview())
        except Exception:
            pass

    def _on_mousewheel(self, event):
        if not self._overflow:
            return
        try:
            if not self.winfo_exists() or not self.canvas.winfo_exists():
                return
            # Yield scroll events if pointer is directly inside a nested ConnectionTableViewport
            w_under = getattr(event, "widget", None)
            cur = w_under
            while cur is not None:
                if cur.__class__.__name__ == "ConnectionTableViewport":
                    return
                if cur is self:
                    break
                cur = getattr(cur, "master", None)
            delta = int(getattr(event, "delta", 0) or 0)
            if delta != 0:
                step = -1 if delta > 0 else 1
                self.canvas.yview_scroll(step * 2, "units")
        except Exception:
            pass


def middle_ellipsis(text: str, max_px: int, font_spec: Any, widget: Optional[tk.Misc] = None) -> str:
    """Truncates `text` cleanly in the middle using exact pixel width measurement."""
    if not text or max_px <= 24:
        return text
    try:
        f = tkfont.Font(root=widget, font=font_spec) if not isinstance(font_spec, tkfont.Font) else font_spec
        if f.measure(text) <= max_px:
            return text
        ell = "..."
        ell_w = f.measure(ell)
        if ell_w >= max_px:
            return ell
        target = max_px - ell_w
        # Preserve file extension tail nicely when possible
        left = 1
        right = len(text) - 1
        best_l = 1
        best_r = 1
        # Binary search balanced head+tail budget (~58% head, ~42% tail)
        lo, hi = 2, len(text) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            head_len = max(1, (mid * 58) // 100)
            tail_len = max(1, mid - head_len)
            cand = text[:head_len] + ell + text[-tail_len:]
            if f.measure(cand) <= max_px:
                best_l, best_r = head_len, tail_len
                lo = mid + 1
            else:
                hi = mid - 1
        return text[:best_l] + ell + text[-best_r:]
    except Exception:
        if len(text) > 48:
            return text[:26] + "..." + text[-18:]
        return text


def set_programmatic_focus(top: tk.Toplevel, widget: Optional[tk.Widget]):
    """Places Tk focus on `widget` without showing keyboard focus ring chrome."""
    try:
        setattr(top, "_focus_visible_keyboard", False)
    except Exception:
        pass
    if widget is not None:
        try:
            widget.focus_set()
            mark_focus_visible(top, False, refresh_widget=widget)
        except Exception:
            pass


def bind_modal_keyboard_focus_navigation(
    top: tk.Toplevel,
    on_default_enter: Optional[Callable[[], None]] = None,
    on_escape: Optional[Callable[[], None]] = None,
    explicit_enter_widgets: Optional[tuple[Any, ...]] = None,
):
    """Wires Enter/Esc and keyboard-only focus ring tracking at Toplevel level."""
    try:
        setattr(top, "_focus_visible_keyboard", False)
    except Exception:
        pass

    def _is_inside(widget: Any, container: Any) -> bool:
        cur = widget
        while cur is not None:
            if cur is container:
                return True
            cur = getattr(cur, "master", None)
        return False

    def _handle_return(event=None):
        focused = None
        try:
            focused = top.focus_get()
        except Exception:
            pass
        if focused is not None and explicit_enter_widgets:
            for w in explicit_enter_widgets:
                if w is not None and _is_inside(focused, w):
                    return None
        if on_default_enter:
            on_default_enter()
            return "break"
        return None

    def _handle_escape(event=None):
        if on_escape:
            on_escape()
            return "break"
        return None

    def _on_key_nav(_event=None):
        mark_focus_visible(top, True)
        try:
            top.after_idle(lambda: mark_focus_visible(top, True))
        except Exception:
            pass

    def _on_pointer_nav(_event=None):
        mark_focus_visible(top, False)

    top.bind("<Return>", _handle_return, add="+")
    top.bind("<Escape>", _handle_escape, add="+")
    for seq in ("<KeyPress-Tab>", "<Shift-Tab>", "<ISO_Left_Tab>"):
        try:
            top.bind(seq, _on_key_nav, add="+")
        except Exception:
            pass
    top.bind("<ButtonPress>", _on_pointer_nav, add="+")


class GlassCardBox(tk.Canvas):
    """Rounded frosted/opaque inset card container with uniform 1px border and `.body` Frame."""

    def __init__(
        self,
        parent: tk.Widget,
        padx: int = 14,
        pady: int = 12,
        radius: int = 14,
        parent_bg: Optional[str] = None,
        width: Optional[int] = None,
        fixed_height: Optional[int] = None,
        min_height: int = 70,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._padx = scale_px(padx, scale=self._scale)
        self._pady = scale_px(pady, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._fixed_height = scale_px(fixed_height, scale=self._scale) if fixed_height is not None else None
        self._min_height = scale_px(min_height, scale=self._scale)
        self._init_width = scale_px(width, scale=self._scale) if width is not None else None
        self._inset = 1
        self._card_photo: Optional[Any] = None

        canvas_kw: dict[str, Any] = {
            "height": self._fixed_height if self._fixed_height is not None else scale_px(74, scale=self._scale),
            "bg": self._parent_bg,
            "highlightthickness": 0,
            "bd": 0,
        }
        if self._init_width is not None:
            canvas_kw["width"] = self._init_width
        super().__init__(parent, **canvas_kw)

        self.body = tk.Frame(self, bg=self._pal["card"], bd=0, highlightthickness=0)
        self._body_win = self.create_window(
            self._inset + self._padx,
            self._inset + self._pady,
            window=self.body,
            anchor=tk.NW,
        )
        self.bind("<Configure>", lambda e: self._redraw(), add="+")
        self.body.bind("<Configure>", lambda e: self._sync_height(), add="+")

    def _sync_height(self):
        try:
            if self._fixed_height is not None:
                if abs(int(float(self.cget("height"))) - self._fixed_height) >= 1:
                    super().config(height=self._fixed_height)
                self._redraw()
                return
            req_h = max(scale_px(40, scale=self._scale), self.body.winfo_reqheight())
            total_h = req_h + (self._inset + self._pady) * 2
            if abs(int(float(self.cget("height"))) - total_h) >= 1:
                super().config(height=total_h)
            self._redraw()
        except Exception:
            pass

    def _redraw(self):
        try:
            fallback_w = self._init_width if self._init_width is not None else scale_px(456, scale=self._scale)
            w = max(scale_px(80, scale=self._scale), self.winfo_width() if self.winfo_width() > 20 else fallback_w)
            if self._fixed_height is not None:
                h = self._fixed_height
            else:
                req_h = max(scale_px(40, scale=self._scale), self.body.winfo_reqheight())
                h = max(self._min_height, req_h + (self._inset + self._pady) * 2)
            self.delete("card_bg")
            r = min(self._radius, (h - 4) // 2)
            photo = render_rounded_rect_photo(
                self,
                width=w,
                height=h,
                radius=r,
                fill=self._pal["card"],
                outline=self._pal["card_border"],
                outline_width=1,
                parent_bg=self._parent_bg,
                supersample=3,
            )
            if photo is not None:
                self._card_photo = photo
                self.create_image(0, 0, image=photo, anchor=tk.NW, tags="card_bg")
            else:
                draw_round_rectangle(
                    self,
                    0,
                    0,
                    w - 1,
                    h - 1,
                    r=r,
                    fill=self._pal["card"],
                    outline=self._pal["card_border"],
                    width=1,
                    tags="card_bg",
                )
            body_w = max(80, w - (self._inset + self._padx) * 2)
            self.itemconfigure(self._body_win, width=body_w)
            self.tag_lower("card_bg")
        except Exception:
            pass


class GlassInputBox(tk.Canvas):
    """Sunken glass input field with rounded outline, optional leading HD icon,
    2px cyan focus ring, and inline error outline support.
    """

    def __init__(
        self,
        parent: tk.Widget,
        textvariable: tk.StringVar,
        icon_name: Optional[str] = None,
        width: Optional[int] = None,
        height: int = 38,
        radius: int = RADIUS_BTN,
        font: Any = FONT_BODY,
        tooltip: Optional[str] = None,
        parent_bg: Optional[str] = None,
        fill_hex: Optional[str] = None,
        border_hex: Optional[str] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._fill_hex = fill_hex or self._pal["input"]
        self._border_hex = border_hex or self._pal["input_border"]
        self._scale = get_dpi_scale(parent)
        self._box_w = scale_px(width, scale=self._scale) if width is not None else None
        self._box_h = scale_px(height, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._icon_name = icon_name
        self._icon_photo: Optional[Any] = None
        self._focused = False
        self._has_error = False

        canvas_kw: dict[str, Any] = {
            "height": self._box_h,
            "bg": self._parent_bg,
            "highlightthickness": 0,
            "bd": 0,
            "takefocus": False,
        }
        if self._box_w is not None:
            canvas_kw["width"] = self._box_w
        super().__init__(parent, **canvas_kw)

        self.var = textvariable
        self.entry = tk.Entry(
            self,
            textvariable=self.var,
            bg=self._fill_hex,
            fg=THEME["text_primary"],
            insertbackground=THEME["accent_primary"],
            selectbackground=THEME["selected_border"],
            selectforeground=THEME["text_primary"],
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            font=font,
            takefocus=True,
        )

        self._pad_x = scale_px(12, scale=self._scale)
        self._icon_pad = scale_px(24, scale=self._scale) if icon_name else 0
        if icon_name:
            try:
                from PIL import ImageTk
                im = get_hd_icon_image(icon_name, size=scale_px(15, scale=self._scale))
                if im is not None:
                    self._icon_photo = ImageTk.PhotoImage(im, master=self)
            except Exception:
                self._icon_photo = None

        self._entry_win = self.create_window(
            self._pad_x + self._icon_pad,
            self._box_h // 2,
            window=self.entry,
            anchor=tk.W,
            width=200,
        )

        self.tooltip_obj: Optional[Tooltip] = Tooltip(self.entry, tooltip) if tooltip else None

        self.bind("<Configure>", lambda e: self._redraw(), add="+")
        self.bind("<Button-1>", self._on_box_click, add="+")
        self.entry.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self.entry._focus_refresh = self._redraw  # type: ignore[attr-defined]

    def _on_box_click(self, _e=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        self.entry.focus_set()

    def _set_focus(self, val: bool):
        self._focused = bool(val)
        self._redraw()

    def set_error(self, has_error: bool):
        self._has_error = bool(has_error)
        self._redraw()

    def set_tooltip(self, text: str):
        if self.tooltip_obj:
            self.tooltip_obj.set_text(text)
        elif text:
            self.tooltip_obj = Tooltip(self.entry, text)

    def _redraw(self):
        fallback_w = self._box_w if self._box_w is not None else 80
        cur_w = self.winfo_width()
        w = max(24, cur_w if cur_w > 4 else fallback_w)
        h = max(28, self._box_h)
        self.delete("chrome")
        r = min(self._radius, (h - 4) // 2)
        if self._has_error:
            border_col = THEME["danger"]
            bw = 2
            ring = None
        elif self._focused and is_keyboard_focus_visible(self.entry):
            border_col = THEME["focus_ring"]
            bw = 2
            ring = THEME["focus_ring_outer"]
        elif self._focused:
            border_col = THEME["accent_glow"]
            bw = 1
            ring = None
        else:
            border_col = self._border_hex
            bw = 1
            ring = None

        photo = render_rounded_rect_photo(
            self,
            width=w,
            height=h,
            radius=r,
            fill=self._fill_hex,
            outline=border_col,
            outline_width=bw,
            inset=1 if ring else 0,
            outer_ring=ring,
            outer_ring_width=1,
            parent_bg=self._parent_bg,
            supersample=3,
        )
        if photo is not None:
            self._bg_photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW, tags="chrome")
        else:
            if ring:
                draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=r + 1, fill="", outline=ring, width=1, tags="chrome")
            draw_round_rectangle(
                self,
                2,
                2,
                w - 3,
                h - 3,
                r=r,
                fill=self._fill_hex,
                outline=border_col,
                width=bw,
                tags="chrome",
            )
        if self._icon_photo is not None:
            ix = self._pad_x + scale_px(7, scale=self._scale)
            self.create_image(ix, h // 2, image=self._icon_photo, tags="chrome")

        entry_x = self._pad_x + self._icon_pad
        entry_w = max(24, w - entry_x - self._pad_x)
        self.coords(self._entry_win, entry_x, h // 2)
        self.itemconfigure(self._entry_win, width=entry_w)


class GlassReadonlyField(tk.Canvas):
    """Read-only selectable box (Link or Save to) visually matching GlassInputBox in rest state.

    - Reveals full text on focus for `Ctrl+C` (when `reveal_full_on_focus=True`) and uses
      pixel-accurate `middle_ellipsis` otherwise.
    - When `show_copy_on_hover=True` (Link), displays a subtle inline Copy icon on the right
      ONLY during hover or focus, flashing a transient checkmark briefly upon click.
    - When `takefocus=False` and `cursor="arrow"` (Save to), avoids dead/dimmed styling and
      stays cleanly readable without a typing cursor.
    """

    def __init__(
        self,
        parent: tk.Widget,
        full_text: str,
        icon_name: Optional[str] = "link",
        height: int = 38,
        radius: int = RADIUS_BTN,
        font: Any = FONT_BODY,
        fg: Optional[str] = None,
        cursor: str = "xterm",
        takefocus: bool = True,
        show_copy_on_hover: bool = True,
        reveal_full_on_focus: bool = True,
        tooltip: Optional[str] = None,
        on_copy: Optional[Callable[[], None]] = None,
        parent_bg: Optional[str] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._box_h = scale_px(height, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._font = font
        self._fg = fg or THEME["text_primary"]
        self._full_text = full_text or ""
        self._focused = False
        self._hovered = False
        self._copy_hovered = False
        self._has_error = False
        self._copied_flash = False
        self._takefocus = bool(takefocus)
        self._show_copy_on_hover = bool(show_copy_on_hover)
        self._reveal_full_on_focus = bool(reveal_full_on_focus)
        self._on_copy_cb = on_copy
        self._copy_bbox: Optional[tuple[int, int, int, int]] = None
        self._flash_after_id: Optional[str] = None
        self._icon_photo: Optional[Any] = None
        self._copy_photo: Optional[Any] = None
        self._check_photo: Optional[Any] = None

        super().__init__(
            parent,
            height=self._box_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            takefocus=False,
        )

        self._disp_var = tk.StringVar(master=self, value=self._full_text)
        self.entry = tk.Entry(
            self,
            textvariable=self._disp_var,
            bg=self._pal["input"],
            readonlybackground=self._pal["input"],
            fg=self._fg,
            disabledforeground=self._fg,
            selectbackground=THEME["selected_border"],
            selectforeground=THEME["text_primary"],
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            font=font,
            state="readonly",
            cursor=cursor,
            takefocus=self._takefocus,
        )

        self._pad_x = scale_px(12, scale=self._scale)
        self._icon_pad = scale_px(24, scale=self._scale) if icon_name else 0
        try:
            from PIL import ImageTk
            if icon_name:
                im = get_hd_icon_image(icon_name, size=scale_px(15, scale=self._scale))
                if im is not None:
                    self._icon_photo = ImageTk.PhotoImage(im, master=self)
            if self._show_copy_on_hover:
                im_cp = get_hd_icon_image("copy", size=scale_px(14, scale=self._scale))
                if im_cp is not None:
                    self._copy_photo = ImageTk.PhotoImage(im_cp, master=self)
                im_ck = get_hd_icon_image("check", size=scale_px(14, scale=self._scale))
                if im_ck is not None:
                    self._check_photo = ImageTk.PhotoImage(im_ck, master=self)
        except Exception:
            pass

        self._entry_win = self.create_window(
            self._pad_x + self._icon_pad,
            self._box_h // 2,
            window=self.entry,
            anchor=tk.W,
            width=200,
        )

        base_tip = tooltip if tooltip is not None else self._full_text
        self._base_tip = base_tip
        self.tooltip_obj: Optional[Tooltip] = Tooltip(self.entry, base_tip) if base_tip else None
        self._canvas_tip: Optional[Tooltip] = Tooltip(self, base_tip) if (base_tip or self._show_copy_on_hover) else None

        self.bind("<Configure>", lambda _e: self._redraw(), add="+")
        self.bind("<Button-1>", self._on_canvas_click, add="+")
        self.bind("<Motion>", self._on_motion, add="+")
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._check_leave(), add="+")
        self.entry.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.entry.bind("<Leave>", lambda _e: self._check_leave(), add="+")
        self.entry.bind("<FocusIn>", lambda _e: self._on_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda _e: self._on_focus(False), add="+")
        if self._takefocus:
            self.entry.bind("<Control-a>", self._select_all, add="+")
            self.entry.bind("<Control-A>", self._select_all, add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, _e=None):
        if self._flash_after_id:
            try:
                self.after_cancel(self._flash_after_id)
            except Exception:
                pass
            self._flash_after_id = None

    def set_text(self, text: str):
        self._full_text = text or ""
        if not self._base_tip_overridden():
            self.set_tooltip(self._full_text)
        self._redraw()

    def _base_tip_overridden(self) -> bool:
        return getattr(self, "_custom_tip_active", False)

    def set_tooltip(self, text: str, custom: bool = False):
        self._base_tip = text or ""
        self._custom_tip_active = bool(custom)
        if self.tooltip_obj:
            self.tooltip_obj.set_text(self._base_tip)
        elif self._base_tip:
            self.tooltip_obj = Tooltip(self.entry, self._base_tip)
        if self._canvas_tip and not self._copy_hovered:
            self._canvas_tip.set_text(self._base_tip)

    def set_error(self, has_error: bool):
        self._has_error = bool(has_error)
        self._redraw()

    def is_copy_icon_visible(self) -> bool:
        return self._copy_bbox is not None

    def copy_button_bbox(self) -> Optional[tuple[int, int, int, int]]:
        return self._copy_bbox

    def trigger_copy(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self._full_text)
            try:
                self.update_idletasks()
            except Exception:
                pass
            try:
                from jpd_core.clipboard import mark_internal_clipboard_copy
                mark_internal_clipboard_copy(self._full_text)
            except Exception:
                pass
        except Exception:
            pass
        if self._on_copy_cb:
            try:
                self._on_copy_cb()
            except Exception:
                pass
        if self._show_copy_on_hover:
            self._copied_flash = True
            if self._flash_after_id:
                try:
                    self.after_cancel(self._flash_after_id)
                except Exception:
                    pass
            try:
                self._flash_after_id = self.after(1100, self._clear_copied_flash)
            except Exception:
                self._flash_after_id = None
            self._sync_copy_tooltip()
            self._redraw()

    def _clear_copied_flash(self):
        self._flash_after_id = None
        self._copied_flash = False
        self._sync_copy_tooltip()
        try:
            if self.winfo_exists():
                self._redraw()
        except Exception:
            pass

    def _select_all(self, _event=None):
        try:
            self.entry.select_range(0, tk.END)
            self.entry.icursor(tk.END)
        except Exception:
            pass
        return "break"

    def _set_display_text(self, text: str):
        try:
            self.entry.configure(state="normal")
            self._disp_var.set(text)
            self.entry.configure(state="readonly")
        except Exception:
            pass

    def _set_hover(self, val: bool):
        val = bool(val)
        if self._hovered != val:
            self._hovered = val
            if not val:
                self._copy_hovered = False
            self._redraw()

    def _check_leave(self):
        try:
            px, py = self.winfo_pointerxy()
            rx, ry = self.winfo_rootx(), self.winfo_rooty()
            rw, rh = self.winfo_width(), self.winfo_height()
            if rx <= px < rx + rw and ry <= py < ry + rh:
                return
        except Exception:
            pass
        self._set_hover(False)

    def _sync_copy_tooltip(self):
        if not self._canvas_tip:
            return
        if self._copy_hovered and self._show_copy_on_hover:
            try:
                from jpd_gui.i18n import tr
                txt = tr("dlg_info_copied") if self._copied_flash else tr("dlg_info_copy_link")
            except Exception:
                txt = "Copied!" if self._copied_flash else "Copy link"
            self._canvas_tip.set_text(txt)
        else:
            self._canvas_tip.set_text(self._base_tip)

    def _on_motion(self, event):
        if not self._hovered:
            self._hovered = True
            self._redraw()
        if not self._show_copy_on_hover or self._copy_bbox is None:
            if self._copy_hovered:
                self._copy_hovered = False
                self.configure(cursor="arrow")
                self._sync_copy_tooltip()
                self._redraw()
            return
        x1, y1, x2, y2 = self._copy_bbox
        over = (x1 <= event.x <= x2) and (y1 <= event.y <= y2)
        if over != self._copy_hovered:
            self._copy_hovered = over
            self.configure(cursor="hand2" if over else "arrow")
            self._sync_copy_tooltip()
            self._redraw()

    def _on_canvas_click(self, event):
        if self._show_copy_on_hover and self._copy_bbox is not None:
            x1, y1, x2, y2 = self._copy_bbox
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                self.trigger_copy()
                return "break"
        if self._takefocus:
            self.entry.focus_set()

    def _on_focus(self, val: bool):
        self._focused = bool(val)
        self._redraw()

    def _redraw(self):
        cur_w = self.winfo_width()
        w = max(24, cur_w if cur_w > 4 else 80)
        h = max(28, self._box_h)
        self.delete("chrome")
        r = min(self._radius, (h - 4) // 2)
        if self._has_error:
            border_col = THEME["danger"]
            bw = 2
        elif self._focused:
            border_col = "#344157"
            bw = 1
        else:
            border_col = self._pal["input_border"]
            bw = 1

        photo = render_rounded_rect_photo(
            self,
            width=w,
            height=h,
            radius=r,
            fill=self._pal["input"],
            outline=border_col,
            outline_width=bw,
            parent_bg=self._parent_bg,
            supersample=3,
        )
        if photo is not None:
            self._bg_photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW, tags="chrome")
        else:
            draw_round_rectangle(
                self,
                2,
                2,
                w - 3,
                h - 3,
                r=r,
                fill=self._pal["input"],
                outline=border_col,
                width=bw,
                tags="chrome",
            )
        if self._icon_photo is not None:
            ix = self._pad_x + scale_px(7, scale=self._scale)
            self.create_image(ix, h // 2, image=self._icon_photo, tags="chrome")

        copy_visible = self._show_copy_on_hover and (self._hovered or self._focused or self._copied_flash)
        copy_reserve = 0
        if copy_visible:
            btn_s = scale_px(22, scale=self._scale)
            pad_r = scale_px(8, scale=self._scale)
            bx2 = w - pad_r
            bx1 = bx2 - btn_s
            by1 = (h - btn_s) // 2
            by2 = by1 + btn_s
            self._copy_bbox = (bx1, by1, bx2, by2)
            if self._copy_hovered or self._copied_flash:
                c_photo = render_rounded_rect_photo(
                    self,
                    width=btn_s,
                    height=btn_s,
                    radius=scale_px(6, scale=self._scale),
                    fill="#1a2434" if not self._copied_flash else "#132922",
                    outline="#293952" if not self._copied_flash else "#245741",
                    outline_width=1,
                    parent_bg=self._pal["input"],
                    supersample=4,
                )
                if c_photo is not None:
                    self._copy_pill_photo = c_photo
                    self.create_image(bx1, by1, image=c_photo, anchor=tk.NW, tags="chrome")
                else:
                    draw_round_rectangle(
                        self,
                        bx1,
                        by1,
                        bx2,
                        by2,
                        r=scale_px(6, scale=self._scale),
                        fill="#1a2434" if not self._copied_flash else "#132922",
                        outline="#293952" if not self._copied_flash else "#245741",
                        width=1,
                        tags="chrome",
                    )
            photo = self._check_photo if self._copied_flash else self._copy_photo
            cx, cy = (bx1 + bx2) // 2, (by1 + by2) // 2
            if photo is not None:
                self.create_image(cx, cy, image=photo, tags="chrome")
            else:
                self.create_text(
                    cx, cy,
                    text="✓" if self._copied_flash else "⎘",
                    fill=THEME["success"] if self._copied_flash else THEME["text_secondary"],
                    font=FONT_SMALL,
                    tags="chrome",
                )
            copy_reserve = btn_s + scale_px(6, scale=self._scale)
        else:
            self._copy_bbox = None

        entry_x = self._pad_x + self._icon_pad
        entry_w = max(40, w - entry_x - self._pad_x - copy_reserve)
        self.coords(self._entry_win, entry_x, h // 2)
        self.itemconfigure(self._entry_win, width=entry_w)
        if self._focused and self._reveal_full_on_focus:
            self._set_display_text(self._full_text)
        else:
            self._set_display_text(middle_ellipsis(self._full_text, entry_w - 4, self._font, widget=self.entry))


class InlineFilenameField(tk.Canvas):
    """Rest-plain bold filename label that elevates cleanly into an underline-only inline rename
    editor (hover highlight + pencil/reset icons, F2/Enter/Click to edit, Esc to revert) without
    ever changing card row or dialog height.
    """

    def __init__(
        self,
        parent: tk.Widget,
        name_var: tk.StringVar,
        ext_var: tk.StringVar,
        extension_locked: bool,
        locked_ext: str,
        display_filename_fn: Callable[[], str],
        is_modified_fn: Callable[[], bool],
        on_try_commit: Callable[[], bool],
        on_commit: Callable[[], None],
        on_cancel: Callable[[], None],
        on_reset: Callable[[], None],
        on_enter_edit: Optional[Callable[[], None]] = None,
        parent_bg: str = "#151b28",
    ):
        self._scale = get_dpi_scale(parent)
        self._bg = parent_bg
        self._hover_bg = interpolate_color(self._bg, "#ffffff", 0.05)
        self._row_h = scale_px(25, scale=self._scale)
        self.name_var = name_var
        self.ext_var = ext_var
        self._extension_locked = bool(extension_locked)
        self._locked_ext = locked_ext
        self._display_fn = display_filename_fn
        self._is_modified_fn = is_modified_fn
        self._on_try_commit = on_try_commit
        self._on_commit = on_commit
        self._on_cancel = on_cancel
        self._on_reset = on_reset
        self._on_enter_edit = on_enter_edit

        self._editing = False
        self._hovered = False
        self._focused = False
        self._has_error = False
        self._hover_target: Optional[str] = None
        self._pencil_bbox: Optional[tuple[int, int, int, int]] = None
        self._reset_bbox: Optional[tuple[int, int, int, int]] = None
        self._pre_edit_base = name_var.get()
        self._pre_edit_ext = ext_var.get()

        super().__init__(
            parent,
            height=self._row_h,
            bg=self._bg,
            highlightthickness=0,
            bd=0,
            cursor="xterm",
            takefocus=True,
        )

        self._pencil_photo: Optional[Any] = None
        self._reset_photo: Optional[Any] = None
        try:
            from PIL import ImageTk
            sz = scale_px(13, scale=self._scale)
            im_p = get_hd_icon_image("pencil", size=sz)
            if im_p is not None:
                self._pencil_photo = ImageTk.PhotoImage(im_p, master=self)
            im_r = get_hd_icon_image("reset", size=sz)
            if im_r is not None:
                self._reset_photo = ImageTk.PhotoImage(im_r, master=self)
        except Exception:
            pass

        self.name_entry = tk.Entry(
            self,
            textvariable=self.name_var,
            bg=self._bg,
            fg=THEME["text_primary"],
            insertbackground=THEME["accent_primary"],
            selectbackground=THEME["selected_border"],
            selectforeground=THEME["text_primary"],
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            font=FONT_HEADING,
            takefocus=False,
        )
        self._name_win = self.create_window(0, self._row_h // 2 - 1, window=self.name_entry, anchor=tk.W, state="hidden")

        self._suffix_lbl = tk.Label(
            self,
            text=self._locked_ext if self._extension_locked else ".",
            bg=self._bg,
            fg=THEME["text_muted"],
            font=FONT_HEADING,
            bd=0,
            padx=0,
            pady=0,
        )
        self._suffix_win = self.create_window(0, self._row_h // 2 - 1, window=self._suffix_lbl, anchor=tk.W, state="hidden")

        self.ext_entry: Optional[tk.Entry] = None
        self._ext_win: Optional[int] = None
        if not self._extension_locked:
            self.ext_entry = tk.Entry(
                self,
                textvariable=self.ext_var,
                bg=self._bg,
                fg=THEME["text_primary"],
                insertbackground=THEME["accent_primary"],
                selectbackground=THEME["selected_border"],
                selectforeground=THEME["text_primary"],
                relief=tk.FLAT,
                bd=0,
                highlightthickness=0,
                font=FONT_HEADING,
                takefocus=False,
            )
            self._ext_win = self.create_window(0, self._row_h // 2 - 1, window=self.ext_entry, anchor=tk.W, state="hidden")

        self.tooltip_obj = Tooltip(self, self._display_fn())

        # Rest / hover / keyboard bindings on Canvas
        self.bind("<Configure>", lambda _e: self._redraw(), add="+")
        self.bind("<Enter>", lambda _e: self._on_hover(True), add="+")
        self.bind("<Motion>", self._on_motion, add="+")
        self.bind("<Leave>", lambda _e: self._on_hover(False), add="+")
        self.bind("<Button-1>", self._on_click, add="+")
        self.bind("<Double-Button-1>", self._on_click, add="+")
        self.bind("<FocusIn>", lambda _e: self._on_canvas_focus(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._on_canvas_focus(False), add="+")
        self.bind("<F2>", lambda _e: self._key_enter_edit(), add="+")
        self.bind("<Return>", lambda _e: self._key_enter_edit(), add="+")
        self.bind("<KP_Enter>", lambda _e: self._key_enter_edit(), add="+")

        # Edit-mode bindings inside embedded Entry widgets
        for ent in [e for e in (self.name_entry, self.ext_entry) if e is not None]:
            ent.bind("<Return>", self._on_entry_return, add="+")
            ent.bind("<KP_Enter>", self._on_entry_return, add="+")
            ent.bind("<Escape>", self._on_entry_escape, add="+")
            ent.bind("<FocusOut>", self._on_entry_focus_out, add="+")

        self.name_entry.bind("<Tab>", self._on_name_tab, add="+")
        self.name_entry.bind("<Shift-Tab>", self._on_name_shift_tab, add="+")
        self.name_entry.bind("<ISO_Left_Tab>", self._on_name_shift_tab, add="+")
        if self.ext_entry is not None:
            self.ext_entry.bind("<Tab>", self._on_ext_tab, add="+")
            self.ext_entry.bind("<Shift-Tab>", self._on_ext_shift_tab, add="+")
            self.ext_entry.bind("<ISO_Left_Tab>", self._on_ext_shift_tab, add="+")

        self.name_var.trace_add("write", lambda *_: self._on_text_mutated())
        self.ext_var.trace_add("write", lambda *_: self._on_text_mutated())
        self._redraw()

    def is_editing(self) -> bool:
        return self._editing

    def pencil_bbox(self) -> Optional[tuple[int, int, int, int]]:
        return self._pencil_bbox

    def reset_bbox(self) -> Optional[tuple[int, int, int, int]]:
        return self._reset_bbox

    def set_error(self, has_error: bool):
        self._has_error = bool(has_error)
        self._redraw()

    def refresh(self):
        self._sync_tooltip()
        self._redraw()

    def _on_text_mutated(self):
        if self._editing:
            self._redraw()
        else:
            self._sync_tooltip()
            self._redraw()

    def _sync_tooltip(self):
        if self._hover_target == "reset":
            try:
                from jpd_gui.i18n import tr
                self.tooltip_obj.set_text(tr("dlg_info_tip_restore_name"))
            except Exception:
                self.tooltip_obj.set_text("Restore original name")
        elif self._hovered or self._focused:
            try:
                from jpd_gui.i18n import tr
                self.tooltip_obj.set_text(tr("dlg_info_tip_rename"))
            except Exception:
                self.tooltip_obj.set_text("Click to rename (F2)")
        else:
            self.tooltip_obj.set_text(self._display_fn())

    def _key_enter_edit(self):
        self.enter_edit_mode()
        return "break"

    def _on_hover(self, val: bool):
        if self._editing:
            return
        self._hovered = bool(val)
        if not val:
            self._hover_target = None
            self.configure(cursor="xterm")
        self._sync_tooltip()
        self._redraw()

    def _on_canvas_focus(self, val: bool):
        self._focused = bool(val)
        self._sync_tooltip()
        self._redraw()

    def _on_motion(self, event):
        if self._editing:
            return
        need_redraw = False
        if not self._hovered:
            self._hovered = True
            need_redraw = True
        target = "body"
        if self._reset_bbox is not None:
            x1, y1, x2, y2 = self._reset_bbox
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                target = "reset"
        if target == "body" and self._pencil_bbox is not None:
            x1, y1, x2, y2 = self._pencil_bbox
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                target = "pencil"
        if target != self._hover_target:
            self._hover_target = target
            self.configure(cursor="hand2" if target == "reset" else "xterm")
            need_redraw = True
        if need_redraw:
            self._sync_tooltip()
            self._redraw()

    def _on_click(self, event):
        if self._editing:
            return
        if self._reset_bbox is not None and self._is_modified_fn():
            x1, y1, x2, y2 = self._reset_bbox
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                self._on_reset()
                self._hovered = True
                self._sync_tooltip()
                self._redraw()
                return "break"
        self.enter_edit_mode()
        return "break"

    def _select_base_range(self):
        try:
            if self._editing and self.name_entry.winfo_exists():
                self.name_entry.select_range(0, tk.END)
                self.name_entry.icursor(tk.END)
        except Exception:
            pass

    def enter_edit_mode(self):
        if self._editing:
            self.name_entry.focus_set()
            self._select_base_range()
            return
        self._editing = True
        self._hovered = False
        self._hover_target = None
        self._pencil_bbox = None
        self._reset_bbox = None
        self._pre_edit_base = self.name_var.get()
        self._pre_edit_ext = self.ext_var.get()

        self.configure(takefocus=False)
        self.name_entry.configure(takefocus=True)
        if self.ext_entry is not None:
            self.ext_entry.configure(takefocus=True)

        self.itemconfigure(self._name_win, state="normal")
        self.itemconfigure(self._suffix_win, state="normal")
        if self._ext_win is not None:
            self.itemconfigure(self._ext_win, state="normal")

        self._redraw()
        if self._on_enter_edit:
            try:
                self._on_enter_edit()
            except Exception:
                pass
        try:
            self.name_entry.focus_set()
            self._select_base_range()
            self.after_idle(self._select_base_range)
        except Exception:
            pass

    def commit_edit(self, restore_focus: bool = False):
        if not self._editing:
            return
        self._editing = False
        self.name_entry.configure(takefocus=False)
        if self.ext_entry is not None:
            self.ext_entry.configure(takefocus=False)
        self.configure(takefocus=True)

        self.itemconfigure(self._name_win, state="hidden")
        self.itemconfigure(self._suffix_win, state="hidden")
        if self._ext_win is not None:
            self.itemconfigure(self._ext_win, state="hidden")

        self._on_commit()
        if restore_focus:
            try:
                self.focus_set()
            except Exception:
                pass
        else:
            try:
                f = self.winfo_toplevel().focus_get()
                if f is self.name_entry or (self.ext_entry is not None and f is self.ext_entry):
                    self.winfo_toplevel().focus_set()
            except Exception:
                pass
        self._sync_tooltip()
        self._redraw()

    def cancel_edit(self, restore_focus: bool = True):
        if not self._editing:
            return
        self._editing = False
        self.name_entry.configure(takefocus=False)
        if self.ext_entry is not None:
            self.ext_entry.configure(takefocus=False)
        self.configure(takefocus=True)

        self.itemconfigure(self._name_win, state="hidden")
        self.itemconfigure(self._suffix_win, state="hidden")
        if self._ext_win is not None:
            self.itemconfigure(self._ext_win, state="hidden")

        self.name_var.set(self._pre_edit_base)
        self.ext_var.set(self._pre_edit_ext)
        self._on_cancel()
        if restore_focus:
            try:
                self.focus_set()
            except Exception:
                pass
        self._sync_tooltip()
        self._redraw()

    def _on_entry_return(self, _event=None):
        if self._on_try_commit():
            self.commit_edit(restore_focus=True)
        return "break"

    def _on_entry_escape(self, _event=None):
        self.cancel_edit(restore_focus=True)
        return "break"

    def _on_entry_focus_out(self, _event=None):
        # Defer one idle tick so Tab between name_entry <-> ext_entry does not close edit prematurely
        try:
            self.after_idle(self._check_focus_left_editor)
        except Exception:
            pass

    def _check_focus_left_editor(self):
        if not self._editing:
            return
        try:
            f = self.winfo_toplevel().focus_get()
        except Exception:
            f = None
        if f is self.name_entry or (self.ext_entry is not None and f is self.ext_entry):
            return
        self.commit_edit(restore_focus=False)

    def _on_name_tab(self, _event=None):
        if not self._extension_locked and self.ext_entry is not None:
            self.ext_entry.focus_set()
            self.ext_entry.select_range(0, tk.END)
            return "break"
        self.commit_edit(restore_focus=True)
        try:
            nxt = self.tk_focusNext()
            if nxt is not None:
                nxt.focus_set()
        except Exception:
            pass
        return "break"

    def _on_name_shift_tab(self, _event=None):
        self.commit_edit(restore_focus=True)
        try:
            prev = self.tk_focusPrev()
            if prev is not None:
                prev.focus_set()
        except Exception:
            pass
        return "break"

    def _on_ext_tab(self, _event=None):
        self.commit_edit(restore_focus=True)
        try:
            nxt = self.tk_focusNext()
            if nxt is not None:
                nxt.focus_set()
        except Exception:
            pass
        return "break"

    def _on_ext_shift_tab(self, _event=None):
        self.name_entry.focus_set()
        self._select_base_range()
        return "break"

    def _redraw(self):
        try:
            s = self._scale
            cur_w = self.winfo_width()
            w = max(120, cur_w if cur_w > 12 else scale_px(320, scale=s))
            h = self._row_h
            self.delete("inline_chrome")

            f_head = tkfont.Font(root=self, font=FONT_HEADING)
            y_mid = h // 2 - 1

            if self._editing:
                self._pencil_bbox = None
                self._reset_bbox = None
                ul_col = THEME["danger"] if self._has_error else THEME["focus_ring"]
                cur_base = self.name_var.get()
                text_px = f_head.measure(cur_base or "a") + scale_px(10, scale=s)
                if self._extension_locked:
                    suf_w = f_head.measure(self._locked_ext) + scale_px(4, scale=s)
                    max_base_w = max(scale_px(56, scale=s), w - suf_w - scale_px(6, scale=s))
                    entry_w = min(max_base_w, max(scale_px(56, scale=s), text_px))
                    self.coords(self._name_win, 0, y_mid)
                    self.itemconfigure(self._name_win, width=entry_w)
                    self.coords(self._suffix_win, entry_w + scale_px(2, scale=s), y_mid)
                    self.create_line(0, h - 2, entry_w + 2, h - 2, fill=ul_col, width=2, tags="inline_chrome")
                else:
                    dot_w = scale_px(8, scale=s)
                    ext_w = scale_px(54, scale=s)
                    gap = scale_px(4, scale=s)
                    max_base_w = max(scale_px(56, scale=s), w - dot_w - ext_w - gap - scale_px(6, scale=s))
                    entry_w = min(max_base_w, max(scale_px(56, scale=s), text_px))
                    dot_x = entry_w + scale_px(2, scale=s)
                    ext_x = dot_x + dot_w
                    self.coords(self._name_win, 0, y_mid)
                    self.itemconfigure(self._name_win, width=entry_w)
                    self.coords(self._suffix_win, dot_x, y_mid)
                    if self._ext_win is not None:
                        self.coords(self._ext_win, ext_x, y_mid)
                        self.itemconfigure(self._ext_win, width=ext_w)
                    self.create_line(0, h - 2, entry_w + 2, h - 2, fill=ul_col, width=2, tags="inline_chrome")
                    self.create_line(ext_x, h - 2, ext_x + ext_w, h - 2, fill=ul_col, width=2, tags="inline_chrome")
                return

            # Rest / Hover / Keyboard-focus rendering (no permanent box!)
            full_name = self._display_fn()
            show_icons = self._hovered
            modified = self._is_modified_fn()
            icon_s = scale_px(18, scale=s)
            icon_gap = scale_px(4, scale=s)
            icons_total = 0
            if show_icons:
                icons_total = scale_px(8, scale=s) + icon_s + (icon_s + icon_gap if modified else 0)

            pad_x = scale_px(6, scale=s) if (show_icons or self._focused) else 1
            avail_text_w = max(40, w - pad_x * 2 - icons_total - 4)
            disp = middle_ellipsis(full_name, avail_text_w, f_head, widget=self)
            txt_w = f_head.measure(disp)

            show_ring = self._focused and is_keyboard_focus_visible(self)
            if show_ring or show_icons:
                pill_w = min(w - 2, max(scale_px(80, scale=s), pad_x * 2 + txt_w + icons_total + 4))
                p_photo = render_rounded_rect_photo(
                    self,
                    width=max(8, pill_w - 1),
                    height=max(8, h - 2),
                    radius=scale_px(6, scale=s),
                    fill=self._hover_bg if show_icons else None,
                    outline=THEME["focus_ring"] if show_ring else None,
                    outline_width=2 if show_ring else 0,
                    parent_bg=self._bg,
                    supersample=3,
                )
                if p_photo is not None:
                    self._pill_photo = p_photo
                    self.create_image(0, 1, image=p_photo, anchor=tk.NW, tags="inline_chrome")
                else:
                    draw_round_rectangle(
                        self, 1, 1, pill_w, h - 2,
                        r=scale_px(6, scale=s),
                        fill=self._hover_bg if show_icons else "",
                        outline=THEME["focus_ring"] if show_ring else "",
                        width=2 if show_ring else 0,
                        tags="inline_chrome",
                    )

            if self._has_error and not self._focused:
                line_w = min(w - 2, txt_w + pad_x)
                self.create_line(pad_x, h - 2, max(pad_x + 20, line_w), h - 2, fill=THEME["danger"], width=2, tags="inline_chrome")

            self.create_text(
                pad_x,
                h // 2,
                text=disp,
                fill=THEME["danger"] if self._has_error else THEME["text_primary"],
                font=FONT_HEADING,
                anchor=tk.W,
                tags="inline_chrome",
            )

            if show_icons:
                cur_x = pad_x + txt_w + scale_px(8, scale=s)
                if cur_x + (icon_s * (2 if modified else 1)) > w - 2:
                    cur_x = max(pad_x + txt_w + 4, w - icons_total)
                if modified:
                    rx1, ry1, rx2, ry2 = cur_x, (h - icon_s) // 2, cur_x + icon_s, (h + icon_s) // 2
                    self._reset_bbox = (rx1, ry1, rx2, ry2)
                    if self._hover_target == "reset":
                        r_photo = render_rounded_rect_photo(
                            self,
                            width=max(8, rx2 - rx1),
                            height=max(8, ry2 - ry1),
                            radius=scale_px(5, scale=s),
                            fill="#2b3446",
                            parent_bg=self._hover_bg,
                            supersample=4,
                        )
                        if r_photo is not None:
                            self._reset_bg_photo = r_photo
                            self.create_image(rx1, ry1, image=r_photo, anchor=tk.NW, tags="inline_chrome")
                        else:
                            draw_round_rectangle(
                                self, rx1, ry1, rx2, ry2, r=scale_px(5, scale=s),
                                fill="#2b3446", outline="", width=0, tags="inline_chrome",
                            )
                    if self._reset_photo is not None:
                        self.create_image((rx1 + rx2) // 2, h // 2, image=self._reset_photo, tags="inline_chrome")
                    else:
                        self.create_text((rx1 + rx2) // 2, h // 2, text="↺", fill=THEME["text_secondary"], font=FONT_SMALL, tags="inline_chrome")
                    cur_x = rx2 + icon_gap
                else:
                    self._reset_bbox = None

                px1, py1, px2, py2 = cur_x, (h - icon_s) // 2, cur_x + icon_s, (h + icon_s) // 2
                self._pencil_bbox = (px1, py1, px2, py2)
                if self._hover_target == "pencil":
                    c_photo = render_rounded_rect_photo(
                        self,
                        width=max(8, px2 - px1),
                        height=max(8, py2 - py1),
                        radius=scale_px(5, scale=s),
                        fill="#2b3446",
                        parent_bg=self._hover_bg,
                        supersample=4,
                    )
                    if c_photo is not None:
                        self._pencil_bg_photo = c_photo
                        self.create_image(px1, py1, image=c_photo, anchor=tk.NW, tags="inline_chrome")
                    else:
                        draw_round_rectangle(
                            self, px1, py1, px2, py2, r=scale_px(5, scale=s),
                            fill="#2b3446", outline="", width=0, tags="inline_chrome",
                        )
                if self._pencil_photo is not None:
                    self.create_image((px1 + px2) // 2, h // 2, image=self._pencil_photo, tags="inline_chrome")
                else:
                    self.create_text((px1 + px2) // 2, h // 2, text="✎", fill=THEME["text_secondary"], font=FONT_SMALL, tags="inline_chrome")
            else:
                self._pencil_bbox = None
                self._reset_bbox = None
        except Exception:
            pass


class _ComboboxCompatProxy:
    """Thin adapter exposing ttk.Combobox-like `['values']` access for tests & callers."""

    def __init__(self, select_box: "GlassSelectBox"):
        self._sb = select_box

    def __getitem__(self, key: str):
        if key == "values":
            return tuple(self._sb.values)
        raise KeyError(key)

    def __setitem__(self, key: str, value: Any):
        if key == "values":
            self._sb.set_values(list(value))
            return
        raise KeyError(key)

    def bind(self, sequence: str, func: Callable, add: str = "+"):
        if sequence == "<<ComboboxSelected>>":
            self._sb.on_select = func


class GlassSelectBox(tk.Canvas):
    """Custom rounded Liquid Glass dropdown selector backed by an in-window overlay menu."""

    def __init__(
        self,
        parent: tk.Widget,
        top: tk.Toplevel,
        textvariable: tk.StringVar,
        values: list[str],
        on_select: Optional[Callable[[Any], None]] = None,
        width: int = 240,
        height: int = 38,
        radius: int = RADIUS_BTN,
        parent_bg: Optional[str] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._top = top
        self._scale = get_dpi_scale(parent)
        self._box_w = scale_px(width, scale=self._scale)
        self._box_h = scale_px(height, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self.var = textvariable
        self.values = list(values)
        self.on_select = on_select
        self._focused = False
        self._hovered = False
        self._popup: Optional[tk.Frame] = None
        self._popup_hover_idx: int = -1
        self._popup_rows: list[tk.Label] = []
        self._popup_canvas: Optional[tk.Canvas] = None
        self._popup_row_h: int = scale_px(32, scale=self._scale)
        self._outside_bind_id: Optional[str] = None
        self._chevron_photo: Optional[Any] = None

        super().__init__(
            parent,
            width=self._box_w,
            height=self._box_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=True,
        )

        try:
            from PIL import ImageTk
            im = get_hd_icon_image("chevron_down", size=scale_px(14, scale=self._scale))
            if im is not None:
                self._chevron_photo = ImageTk.PhotoImage(im, master=self)
        except Exception:
            self._chevron_photo = None

        self.var.trace_add("write", lambda *_: self._redraw())
        self.bind("<Configure>", lambda e: self._redraw(), add="+")
        self.bind("<Enter>", lambda e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda e: self._set_hover(False), add="+")
        self.bind("<Button-1>", lambda e: self._toggle_popup(), add="+")
        self.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self.bind("<space>", self._on_key_activate, add="+")
        self.bind("<Return>", self._on_key_activate, add="+")
        self.bind("<Down>", lambda e: self._on_arrow(1), add="+")
        self.bind("<Up>", lambda e: self._on_arrow(-1), add="+")
        self.bind("<Escape>", self._on_key_escape, add="+")
        self.bind("<Destroy>", lambda e: self.close_popup(), add="+")
        self._redraw()

    def compat_proxy(self) -> _ComboboxCompatProxy:
        return _ComboboxCompatProxy(self)

    def set_values(self, vals: list[str]):
        self.values = list(vals)
        if self._popup is not None:
            self.close_popup()
        self._redraw()

    def is_popup_open(self) -> bool:
        return self._popup is not None

    def _set_hover(self, val: bool):
        self._hovered = bool(val)
        self._redraw()

    def _set_focus(self, val: bool):
        self._focused = bool(val)
        self._redraw()

    def _highlight_popup_row(self, idx: int):
        if not self._popup_rows or not self.values:
            return
        idx = max(0, min(len(self.values) - 1, idx))
        self._popup_hover_idx = idx
        cur_val = self.var.get()
        for i, row in enumerate(self._popup_rows):
            val = self.values[i]
            is_cur = val == cur_val
            if i == idx:
                row.configure(bg=self._pal["pill_bg"], fg=THEME["accent_primary"], font=FONT_HEADING)
            elif is_cur:
                row.configure(bg=self._pal["popup_hover"], fg=THEME["accent_primary"], font=FONT_HEADING)
            else:
                row.configure(bg=self._pal["popup_bg"], fg=THEME["text_primary"], font=FONT_BODY)
        if self._popup_canvas is not None and len(self.values) > 6:
            try:
                frac = idx / max(1, len(self.values) - 1)
                self._popup_canvas.yview_moveto(max(0.0, min(1.0, frac * 0.65)))
            except Exception:
                pass

    def _on_key_activate(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        self.focus_set()
        if self._popup is not None and 0 <= self._popup_hover_idx < len(self.values):
            self._choose_value(self.values[self._popup_hover_idx])
        else:
            self._open_popup()
        return "break"

    def _on_key_escape(self, _event=None):
        if self._popup is not None:
            self.close_popup()
            self.focus_set()
            return "break"
        return None

    def _on_arrow(self, delta: int):
        if not self.values:
            return "break"
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        if self._popup is None:
            self._open_popup()
            cur_idx = self._popup_hover_idx if self._popup_hover_idx >= 0 else 0
            self._highlight_popup_row(max(0, min(len(self.values) - 1, cur_idx + delta)))
        else:
            cur_idx = self._popup_hover_idx if self._popup_hover_idx >= 0 else 0
            self._highlight_popup_row(max(0, min(len(self.values) - 1, cur_idx + delta)))
        return "break"

    def _step_selection(self, delta: int):
        if not self.values:
            return "break"
        cur = self.var.get()
        try:
            idx = self.values.index(cur)
        except ValueError:
            idx = 0
        nxt = max(0, min(len(self.values) - 1, idx + delta))
        if nxt != idx or cur not in self.values:
            self._choose_value(self.values[nxt])
        return "break"

    def _choose_value(self, value: str):
        self.var.set(value)
        self.close_popup()
        if self.on_select:
            try:
                self.on_select(None)
            except TypeError:
                self.on_select()

    def _toggle_popup(self):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        self.focus_set()
        if self._popup is not None:
            self.close_popup()
        else:
            self._open_popup()
        return "break"

    def _open_popup(self):
        if not self.values:
            return
        self.close_popup()
        try:
            self._top.update_idletasks()
            rx = self.winfo_rootx() - self._top.winfo_rootx()
            ry = self.winfo_rooty() - self._top.winfo_rooty() + self.winfo_height() + scale_px(4, scale=self._scale)
            pw = max(self.winfo_width(), self._box_w)
            top_h = max(200, self._top.winfo_height())
        except Exception:
            return

        row_h = scale_px(32, scale=self._scale)
        self._popup_row_h = row_h
        max_h = 6 * row_h + scale_px(10, scale=self._scale)

        popup = tk.Frame(
            self._top,
            bg=self._pal["popup_bg"],
            highlightthickness=1,
            highlightbackground=self._pal["card_border"],
            bd=0,
        )
        inner = tk.Canvas(popup, bg=self._pal["popup_bg"], highlightthickness=0, bd=0)
        inner.pack(fill=tk.BOTH, expand=True)
        self._popup_canvas = inner

        list_frame = tk.Frame(inner, bg=self._pal["popup_bg"], pady=scale_px(4, scale=self._scale))
        inner.create_window(0, 0, window=list_frame, anchor=tk.NW, width=pw - 2)

        cur_val = self.var.get()
        try:
            self._popup_hover_idx = self.values.index(cur_val)
        except ValueError:
            self._popup_hover_idx = 0
        self._popup_rows = []

        for idx, val in enumerate(self.values):
            selected = val == cur_val
            row = tk.Label(
                list_frame,
                text=val,
                anchor=tk.W,
                padx=scale_px(12, scale=self._scale),
                pady=scale_px(5, scale=self._scale),
                bg=self._pal["pill_bg"] if selected else self._pal["popup_bg"],
                fg=THEME["accent_primary"] if selected else THEME["text_primary"],
                font=FONT_HEADING if selected else FONT_BODY,
                cursor="hand2",
            )
            row.pack(fill=tk.X, padx=scale_px(4, scale=self._scale), pady=1)
            row.bind("<Enter>", lambda e, i=idx: self._highlight_popup_row(i), add="+")
            row.bind("<Button-1>", lambda e, v=val: self._choose_value(v), add="+")
            self._popup_rows.append(row)

        list_frame.update_idletasks()
        actual_h = list_frame.winfo_reqheight() + 4
        ph = min(actual_h, max_h)
        if ry + ph > top_h - 8:
            ry = max(8, (self.winfo_rooty() - self._top.winfo_rooty()) - ph - scale_px(4, scale=self._scale))

        popup.place(x=rx, y=ry, width=pw, height=ph)
        popup.tkraise()
        self._popup = popup
        self._highlight_popup_row(self._popup_hover_idx)

        inner.configure(scrollregion=(0, 0, pw, max(ph, list_frame.winfo_reqheight())))
        for w in (popup, inner, list_frame):
            w.bind("<Down>", lambda e: self._on_arrow(1), add="+")
            w.bind("<Up>", lambda e: self._on_arrow(-1), add="+")
            w.bind("<Return>", self._on_key_activate, add="+")
            w.bind("<space>", self._on_key_activate, add="+")
            w.bind("<Escape>", self._on_key_escape, add="+")
        if actual_h > max_h:
            def _on_wheel(ev):
                delta = -1 if ev.delta > 0 else 1
                inner.yview_scroll(delta, "units")
                return "break"
            inner.bind("<MouseWheel>", _on_wheel, add="+")
            list_frame.bind("<MouseWheel>", _on_wheel, add="+")

        def _on_global_click(ev):
            if self._popup is None:
                return
            w = getattr(ev, "widget", None)
            cur = w
            while cur is not None:
                if cur is self._popup or cur is self:
                    return
                cur = getattr(cur, "master", None)
            self.close_popup()

        self._outside_bind_id = self._top.bind("<Button-1>", _on_global_click, add="+")

    def close_popup(self):
        if self._outside_bind_id is not None:
            try:
                self._top.unbind("<Button-1>", self._outside_bind_id)
            except Exception:
                pass
            self._outside_bind_id = None
        if self._popup is not None:
            try:
                self._popup.destroy()
            except Exception:
                pass
            self._popup = None
        self._popup_rows = []
        self._popup_canvas = None
        self._popup_hover_idx = -1

    def _redraw(self):
        w = max(80, self.winfo_width() if self.winfo_width() > 10 else self._box_w)
        h = max(28, self._box_h)
        self.delete("all")
        r = min(self._radius, (h - 4) // 2)
        show_ring = self._focused and is_keyboard_focus_visible(self)
        if show_ring:
            border = THEME["focus_ring"]
            bw = 2
            ring = THEME["focus_ring_outer"]
        elif self._hovered:
            border = THEME["glass_border_hover"]
            bw = 1
            ring = None
        else:
            border = self._pal["card_border"]
            bw = 1
            ring = None

        fill_col = self._pal["popup_bg"] if self._hovered else self._pal["card"]
        photo = render_rounded_rect_photo(
            self,
            width=w,
            height=h,
            radius=r,
            fill=fill_col,
            outline=border,
            outline_width=bw,
            inset=1 if ring else 0,
            outer_ring=ring,
            outer_ring_width=1,
            parent_bg=self._parent_bg,
            supersample=3,
        )
        if photo is not None:
            self._bg_photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW)
        else:
            if ring:
                draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=r + 1, fill="", outline=ring, width=1)
            draw_round_rectangle(self, 2, 2, w - 3, h - 3, r=r, fill=fill_col, outline=border, width=bw)

        pad_x = scale_px(13, scale=self._scale)
        chev_x = w - scale_px(18, scale=self._scale)
        txt = middle_ellipsis(self.var.get(), max(30, chev_x - pad_x - 10), FONT_BODY, widget=self)
        self.create_text(pad_x, h // 2, text=txt, fill=THEME["text_primary"], font=FONT_BODY, anchor=tk.W)
        if self._chevron_photo is not None:
            self.create_image(chev_x, h // 2, image=self._chevron_photo)
        else:
            self.create_text(chev_x, h // 2, text="v", fill=THEME["text_secondary"], font=FONT_SMALL)


class GlassCheckBox(tk.Frame):
    """Custom rounded checkbox with supersampled corners and keyboard-only 2px cyan focus ring."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        suffix_text: str = "",
        parent_bg: Optional[str] = None,
        command: Optional[Callable[[], None]] = None,
        wraplength: int = 0,
        font: Optional[Any] = None,
    ):
        self._pal = modal_surface_palette()
        self._bg = parent_bg or self._pal["modal"]
        super().__init__(parent, bg=self._bg, bd=0, highlightthickness=0)
        self.var = variable
        self._text = text
        self._suffix_full = suffix_text
        self._command = command
        self._scale = get_dpi_scale(parent)
        self._focused = False
        self._hovered = False
        self._check_photo: Optional[Any] = None
        self._box_photo: Optional[Any] = None

        box_s = scale_px(24, scale=self._scale)
        self._box = tk.Canvas(
            self,
            width=box_s,
            height=box_s,
            bg=self._bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=True,
        )
        self._box._redraw = self._draw_box
        self._box._focus_refresh = self._draw_box  # type: ignore[attr-defined]
        self._box.pack(side=tk.LEFT, anchor=tk.CENTER)

        try:
            from PIL import ImageTk
            im = get_hd_icon_image("check_dark", size=scale_px(12, scale=self._scale))
            if im is not None:
                self._check_photo = ImageTk.PhotoImage(im, master=self._box)
        except Exception:
            self._check_photo = None

        lbl_kw: dict[str, Any] = {
            "text": text,
            "bg": self._bg,
            "fg": THEME["text_secondary"],
            "font": font or FONT_BODY,
            "cursor": "hand2",
            "anchor": tk.W,
            "justify": tk.LEFT,
            "padx": 0,
            "pady": 0,
            "bd": 0,
        }
        if wraplength and wraplength > 0:
            lbl_kw["wraplength"] = wraplength
        self._lbl = tk.Label(self, **lbl_kw)
        self._lbl.pack(side=tk.LEFT, padx=(scale_px(4, scale=self._scale), 0))

        self._lbl_suffix = tk.Label(
            self,
            text="",
            bg=self._bg,
            fg=THEME["text_muted"],
            font=FONT_SMALL,
            anchor=tk.W,
        )
        self._suffix_tip = Tooltip(self._lbl_suffix, suffix_text) if suffix_text else None
        if suffix_text:
            self._lbl_suffix.pack(side=tk.LEFT, padx=(scale_px(8, scale=self._scale), 0), fill=tk.X, expand=True)

        self.var.trace_add("write", lambda *_: self._draw_box())
        for w in (self._box, self._lbl):
            w.bind("<Button-1>", lambda e: self.toggle(from_pointer=True), add="+")
            w.bind("<Enter>", lambda e: self._set_hover(True), add="+")
            w.bind("<Leave>", lambda e: self._set_hover(False), add="+")

        self._box.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self._box.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self._box.bind("<space>", lambda e: self.toggle(from_pointer=False), add="+")
        self._box.bind("<Return>", lambda e: self.toggle(from_pointer=False), add="+")
        self.bind("<Configure>", lambda e: self._fit_suffix(), add="+")

        self._draw_box()
        self._fit_suffix()

    def _set_hover(self, val: bool):
        self._hovered = bool(val)
        self._draw_box()

    def _set_focus(self, val: bool):
        self._focused = bool(val)
        self._draw_box()

    def toggle(self, from_pointer: bool = False):
        if from_pointer:
            try:
                mark_focus_visible(self._box.winfo_toplevel(), False)
            except Exception:
                pass
        else:
            try:
                mark_focus_visible(self._box.winfo_toplevel(), True)
            except Exception:
                pass
        self.var.set(not bool(self.var.get()))
        self._box.focus_set()
        self._draw_box()
        if self._command:
            self._command()
        return "break"

    def invoke(self):
        """Compatibility helper mirroring tk.Checkbutton.invoke()."""
        return self.toggle(from_pointer=False)

    def set_wraplength(self, wraplength: int):
        try:
            self._lbl.config(wraplength=max(0, int(wraplength)))
        except Exception:
            pass

    def set_suffix(self, text: str):
        self._suffix_full = text or ""
        if self._suffix_tip:
            self._suffix_tip.set_text(self._suffix_full)
        elif self._suffix_full:
            self._suffix_tip = Tooltip(self._lbl_suffix, self._suffix_full)
        self._fit_suffix()

    def _fit_suffix(self):
        if not self._suffix_full:
            self._lbl_suffix.config(text="")
            return
        total_w = self.winfo_width()
        eff_total = total_w if total_w > 60 else scale_px(520, scale=self._scale)
        avail = max(
            60,
            eff_total - self._box.winfo_reqwidth() - self._lbl.winfo_reqwidth() - scale_px(18, scale=self._scale),
        )
        self._lbl_suffix.config(text=middle_ellipsis(self._suffix_full, avail, FONT_SMALL, widget=self))

    def _draw_box(self):
        s = int(self._box.cget("width"))
        self._box.delete("all")
        checked = bool(self.var.get())
        r = max(4, scale_px(5, scale=self._scale))
        show_ring = self._focused and is_keyboard_focus_visible(self._box)
        if checked:
            fill_col = THEME["accent_hover"] if self._hovered else THEME["accent_primary"]
            border = fill_col
            gap_col = self._bg if show_ring else None
        else:
            fill_col = None  # Transparent unchecked box over underlying modal/footer surface
            border = (255, 255, 255, 76) if self._hovered else (255, 255, 255, 46)  # rgba(255,255,255,.18)
            gap_col = None
        photo = render_rounded_rect_photo(
            self._box,
            width=s,
            height=s,
            radius=r,
            fill=fill_col,
            outline=border,
            outline_width=1,
            inset=3,
            outer_ring=THEME["focus_ring"] if show_ring else None,
            outer_ring_width=2,
            outer_gap_color=gap_col,
            parent_bg=self._bg,
            supersample=4,
        )
        if photo is not None:
            self._box_photo = photo
            self._box.create_image(0, 0, image=photo, anchor=tk.NW)
        else:
            m = 3
            if show_ring:
                draw_round_rectangle(self._box, 1, 1, s - 2, s - 2, r=r + 1, fill="", outline=THEME["focus_ring"], width=2)
            fallback_border = "#5a6375" if not checked else border
            draw_round_rectangle(self._box, m, m, s - m - 1, s - m - 1, r=r, fill=fill_col or "", outline=fallback_border, width=1)
        if checked and self._check_photo is not None:
            self._box.create_image(s // 2, s // 2, image=self._check_photo)

    def config(self, **kwargs):
        if "text" in kwargs:
            self._text = kwargs.pop("text")
            self._lbl.config(text=self._text)
            self.after_idle(self._fit_suffix)
        if kwargs:
            super().config(**kwargs)

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        self.config(**kwargs)

    def cget(self, key: str):
        if key == "text":
            return self._text
        return super().cget(key)


class GlassPillBadge(tk.Canvas):
    """Cyan-outlined or semantic rounded status/acceleration badge pill."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        icon_name: Optional[str] = None,
        fill_hex: Optional[str] = None,
        border_hex: Optional[str] = None,
        fg_hex: Optional[str] = None,
        parent_bg: Optional[str] = None,
        height_px: int = 28,
        font: Optional[Any] = None,
        padx_px: int = 12,
        min_w_px: Optional[int] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["card"]
        self._scale = get_dpi_scale(parent)
        self._text = text
        self._icon_name = icon_name
        self._fill = fill_hex or self._pal["pill_bg"]
        self._border = border_hex or self._pal["pill_border"]
        self._fg = fg_hex or THEME["accent_primary"]
        self._font = font or FONT_SMALL
        self._padx_px = padx_px
        self._min_w_px = min_w_px
        self._icon_photo: Optional[Any] = None
        self._pill_photo: Optional[Any] = None
        self._h = scale_px(height_px, scale=self._scale)
        super().__init__(parent, width=120, height=self._h, bg=self._parent_bg, highlightthickness=0, bd=0)
        if icon_name:
            try:
                from PIL import ImageTk
                im = get_hd_icon_image(icon_name, size=scale_px(13, scale=self._scale))
                if im is not None:
                    self._icon_photo = ImageTk.PhotoImage(im, master=self)
            except Exception:
                self._icon_photo = None
        self._redraw()

    def _redraw(self):
        self.delete("all")
        try:
            f = tkfont.Font(root=self, font=self._font)
            tw = f.measure(self._text)
        except Exception:
            tw = len(self._text) * 7
        px = scale_px(self._padx_px, scale=self._scale)
        icon_gap = scale_px(17, scale=self._scale) if self._icon_photo is not None else 0
        content_w = tw + icon_gap
        base_min = self._min_w_px if self._min_w_px is not None else (70 if self._icon_photo is not None else 54)
        min_w = scale_px(base_min, scale=self._scale)
        w = max(min_w, content_w + px * 2)
        h = self._h
        super().config(width=w, height=h)
        photo = render_rounded_rect_photo(
            self,
            width=w,
            height=h,
            radius=max(4, (h - 2) // 2),
            fill=self._fill,
            outline=self._border,
            outline_width=1,
            parent_bg=self._parent_bg,
            supersample=4,
        )
        if photo is not None:
            self._pill_photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW)
        else:
            draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=max(4, (h - 2) // 2), fill=self._fill, outline=self._border, width=1)
        tx = max(px, (w - content_w) // 2)
        if self._icon_photo is not None:
            self.create_image(tx + scale_px(5, scale=self._scale), h // 2, image=self._icon_photo)
            tx += icon_gap
        self.create_text(tx, h // 2, text=self._text, fill=self._fg, font=self._font, anchor=tk.W)

    def config(self, **kwargs):
        changed = False
        if "text" in kwargs:
            self._text = kwargs.pop("text")
            changed = True
        if "fill" in kwargs:
            self._fill = kwargs.pop("fill")
            changed = True
        if "border" in kwargs:
            self._border = kwargs.pop("border")
            changed = True
        if "fg" in kwargs:
            self._fg = kwargs.pop("fg")
            changed = True
        if kwargs:
            super().config(**kwargs)
        if changed:
            self._redraw()

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        self.config(**kwargs)

    def cget(self, key: str):
        if key == "text":
            return self._text
        return super().cget(key)


_PROGRESS_TRACK_PIL_CACHE: dict[tuple[Any, ...], Any] = {}
_PROGRESS_GRAD_PIL_CACHE: dict[tuple[Any, ...], Any] = {}


def _get_cached_progress_track(sw: int, sh: int, sr: int, track_hex: str, parent_bg: str):
    """Returns cached (track_base_rgba, track_mask_l) pure PIL images (zero GDI handles)."""
    from PIL import Image, ImageDraw
    from jpd_gui.theme import parse_rgba

    key = (sw, sh, sr, track_hex, parent_bg)
    hit = _PROGRESS_TRACK_PIL_CACHE.get(key)
    if hit is not None:
        return hit
    bg_rgba = parse_rgba(parent_bg)
    trk_rgba = parse_rgba(track_hex)
    base = Image.new("RGBA", (sw, sh), (bg_rgba[0], bg_rgba[1], bg_rgba[2], 255))
    track_layer = Image.new("RGBA", (sw, sh), (trk_rgba[0], trk_rgba[1], trk_rgba[2], 255))
    track_mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(track_mask).rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, fill=255)
    composited = Image.composite(track_layer, base, track_mask)
    if len(_PROGRESS_TRACK_PIL_CACHE) >= 24:
        _PROGRESS_TRACK_PIL_CACHE.pop(next(iter(_PROGRESS_TRACK_PIL_CACHE)), None)
    _PROGRESS_TRACK_PIL_CACHE[key] = (composited, track_mask)
    return composited, track_mask


def _make_fast_hgrad_rgba(sw: int, sh: int, x0: int, span: int, c1: tuple[int, ...], c2: tuple[int, ...]):
    """Builds a horizontal RGBA linear gradient in C via cached PIL linear_gradient + ImageOps.colorize."""
    from PIL import Image, ImageOps

    if c1[:3] == c2[:3]:
        gkey = ("solid", sw, sh, c1[:3])
        hit = _PROGRESS_GRAD_PIL_CACHE.get(gkey)
        if hit is not None:
            return hit
        img = Image.new("RGBA", (sw, sh), (c1[0], c1[1], c1[2], 255))
        if len(_PROGRESS_GRAD_PIL_CACHE) >= 24:
            _PROGRESS_GRAD_PIL_CACHE.pop(next(iter(_PROGRESS_GRAD_PIL_CACHE)), None)
        _PROGRESS_GRAD_PIL_CACHE[gkey] = img
        return img

    span_w = max(2, int(span))
    # Cache canonical 256x1 RGB ramp per color pair (pure PIL, 0 GDI handles)
    rkey = ("ramp", c1[:3], c2[:3])
    grad_rgb_256 = _PROGRESS_GRAD_PIL_CACHE.get(rkey)
    if grad_rgb_256 is None:
        ramp = Image.linear_gradient("L").crop((0, 0, 1, 256)).transpose(Image.Transpose.ROTATE_90)
        grad_rgb_256 = ImageOps.colorize(ramp, black=c1[:3], white=c2[:3]).convert("RGBA")
        if len(_PROGRESS_GRAD_PIL_CACHE) >= 24:
            _PROGRESS_GRAD_PIL_CACHE.pop(next(iter(_PROGRESS_GRAD_PIL_CACHE)), None)
        _PROGRESS_GRAD_PIL_CACHE[rkey] = grad_rgb_256

    grad_span = grad_rgb_256.resize((span_w, 1), Image.Resampling.BILINEAR)
    if x0 == 0 and span_w >= sw:
        strip = grad_span.crop((0, 0, sw, 1))
    else:
        strip = Image.new("RGBA", (sw, 1), (c2[0], c2[1], c2[2], 255))
        if x0 > 0:
            left_pad = Image.new("RGBA", (min(sw, x0), 1), (c1[0], c1[1], c1[2], 255))
            strip.paste(left_pad, (0, 0))
        strip.paste(grad_span, (x0, 0))
    return strip.resize((sw, sh), Image.Resampling.NEAREST)


def quantize_progress_fill_width(width: int, height: int, fraction: float, step: int = 4) -> int:
    """Computes quantized pill fill width in pixels with exact boundary guarantees:
    - `fraction <= 0.001` -> `0` (empty track)
    - `fraction >= 1.0 - 1e-6` -> exact `width` (fills edge-to-edge with zero gap, never truncated by step)
    - `0 < fraction < 1.0` -> quantized to `step` px, strictly `< width` so 99% never appears prematurely full
      and transitions directly to `width` at 100% with zero waiting step."""
    w = max(0, int(width))
    h = max(1, int(height))
    f = max(0.0, min(1.0, float(fraction)))
    if w <= 0 or f <= 0.001:
        return 0
    if f >= 1.0 - 1e-6:
        return w
    raw = round(w * f)
    max_incomplete = max(0, w - 1)
    if max_incomplete == 0:
        return 0
    raw = max(min(h, max_incomplete), min(max_incomplete, raw))
    if step > 1 and raw > h:
        mask = ~(step - 1)
        q = raw & mask
        if q < min(h, max_incomplete):
            q = min(h, max_incomplete)
        return min(max_incomplete, q)
    return raw


def render_progress_composite_pil(
    width: int,
    height: int,
    fill_w: int,
    track_hex: str,
    fill_left: Any,
    fill_right: Any,
    parent_bg: str,
    supersample: int = 2,
) -> Optional[Any]:
    """Renders a supersampled track + gradient/solid rounded pill fill and returns an RGB PIL Image."""
    try:
        from PIL import Image, ImageDraw
        from jpd_gui.theme import parse_rgba
    except Exception:
        return None
    w = max(2, int(width))
    h = max(2, int(height))
    fw = max(0, min(w, int(fill_w)))
    ss = max(2, min(4, int(supersample)))
    sw, sh = w * ss, h * ss
    sr = max(2, sh // 2)

    base, _track_mask = _get_cached_progress_track(sw, sh, sr, track_hex, parent_bg)
    if fw > 0:
        sfw = min(sw, max(sh, fw * ss))
        c1 = parse_rgba(fill_left)
        c2 = parse_rgba(fill_right)
        fill_mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(fill_mask).rounded_rectangle([0, 0, sfw - 1, sh - 1], radius=sr, fill=255)
        fill_layer = _make_fast_hgrad_rgba(sw, sh, 0, sfw, c1, c2)
        base = Image.composite(fill_layer, base, fill_mask)

    return base.resize((w, h), Image.Resampling.BILINEAR).convert("RGB")


def render_progress_composite_photo(
    master: tk.Misc,
    width: int,
    height: int,
    fill_w: int,
    track_hex: str,
    fill_left: Any,
    fill_right: Any,
    parent_bg: str,
    supersample: int = 2,
) -> Optional[Any]:
    """Renders a supersampled track + gradient/solid rounded pill fill in a single fast C-accelerated pass."""
    try:
        from PIL import ImageTk
    except Exception:
        return None
    out_im = render_progress_composite_pil(
        width=width,
        height=height,
        fill_w=fill_w,
        track_hex=track_hex,
        fill_left=fill_left,
        fill_right=fill_right,
        parent_bg=parent_bg,
        supersample=supersample,
    )
    if out_im is None:
        return None
    return ImageTk.PhotoImage(out_im, master=master)


def render_indeterminate_progress_photo(
    master: tk.Misc,
    width: int,
    height: int,
    seg_x0: int,
    seg_x1: int,
    track_hex: str,
    fill_left: Any,
    fill_right: Any,
    parent_bg: str,
    supersample: int = 2,
) -> Optional[Any]:
    """Renders a supersampled indeterminate sliding pill segment clipped cleanly inside the rounded track."""
    try:
        from PIL import Image, ImageChops, ImageDraw, ImageTk
        from jpd_gui.theme import parse_rgba
    except Exception:
        return None
    w = max(2, int(width))
    h = max(2, int(height))
    ss = max(2, min(4, int(supersample)))
    sw, sh = w * ss, h * ss
    sr = max(2, sh // 2)

    base, track_mask = _get_cached_progress_track(sw, sh, sr, track_hex, parent_bg)
    sx0 = int(seg_x0) * ss
    sx1 = int(seg_x1) * ss
    if sx1 > sx0 and sx1 > 0 and sx0 < sw:
        c1 = parse_rgba(fill_left)
        c2 = parse_rgba(fill_right)
        seg_mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(seg_mask).rounded_rectangle([sx0, 0, sx1 - 1, sh - 1], radius=sr, fill=255)
        clipped_mask = ImageChops.darker(seg_mask, track_mask)
        fill_layer = _make_fast_hgrad_rgba(sw, sh, sx0, sx1 - sx0, c1, c2)
        base = Image.composite(fill_layer, base, clipped_mask)

    out_im = base.resize((w, h), Image.Resampling.BILINEAR).convert("RGB")
    return ImageTk.PhotoImage(out_im, master=master)


class GlassGradientProgressBar(tk.Canvas):
    """Supersampled pill progress bar with #3b8bff -> #56ccf2 gradient fill, indeterminate pulse, and zero-allocation updates."""

    def __init__(
        self,
        parent: tk.Widget,
        height_px: int = 8,
        parent_bg: Optional[str] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._h = max(4, scale_px(height_px, scale=self._scale))
        self._fraction = 0.0
        self._fill_start = "#3b8bff"
        self._fill_end = "#56ccf2"
        self._indeterminate = False
        self._ind_phase = 0.0
        self._ind_after_id: Optional[str] = None
        self._ind_timers: Optional[ModalAfterTracker] = None
        self._track_hex = composite_rgba_hex((255, 255, 255, 26), self._parent_bg)
        self._bar_photo: Optional[Any] = None
        self._bar_item: Optional[int] = None
        self._last_key: Optional[tuple[Any, ...]] = None
        super().__init__(parent, height=self._h, bg=self._parent_bg, highlightthickness=0, bd=0)
        self.bind("<Configure>", lambda _e: self._render(), add="+")

    @property
    def fraction(self) -> float:
        return self._fraction

    @property
    def fill_start(self) -> str:
        return self._fill_start

    @property
    def fill_end(self) -> str:
        return self._fill_end

    @property
    def is_indeterminate(self) -> bool:
        return self._indeterminate

    def stop_animation(self):
        """Cancels any scheduled indeterminate animation tick cleanly."""
        aid = self._ind_after_id
        self._ind_after_id = None
        if aid is not None:
            if self._ind_timers is not None:
                try:
                    self._ind_timers.cancel(aid)
                except Exception:
                    pass
            else:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass

    def set_indeterminate(
        self,
        active: bool,
        *,
        timers: Optional[ModalAfterTracker] = None,
        fill_start: str = "#3b8bff",
        fill_end: str = "#56ccf2",
    ):
        """Enables or disables smooth indeterminate sliding pulse, obeying Reduced Motion."""
        self._fill_start = fill_start
        self._fill_end = fill_end
        if timers is not None:
            self._ind_timers = timers
        if not active:
            self._indeterminate = False
            self.stop_animation()
            self._render()
            return
        self._indeterminate = True
        if is_reduced_motion():
            self.stop_animation()
            self._render()
            return
        self._render()
        self._schedule_indeterminate_tick()

    def _schedule_indeterminate_tick(self):
        if not self._indeterminate or is_reduced_motion() or self._ind_after_id is not None:
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        if self._ind_timers is not None:
            self._ind_after_id = self._ind_timers.schedule(55, self._on_indeterminate_tick)
        else:
            try:
                self._ind_after_id = self.after(55, self._on_indeterminate_tick)
            except Exception:
                self._ind_after_id = None

    def _on_indeterminate_tick(self):
        self._ind_after_id = None
        if not self._indeterminate or is_reduced_motion():
            return
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self._ind_phase = (self._ind_phase + 0.045) % 1.0
        self._render()
        self._schedule_indeterminate_tick()

    def set_progress(self, fraction: float, fill_start: str = "#3b8bff", fill_end: str = "#56ccf2"):
        if self._indeterminate or self._ind_after_id is not None:
            self._indeterminate = False
            self.stop_animation()
        self._fraction = max(0.0, min(1.0, float(fraction)))
        self._fill_start = fill_start
        self._fill_end = fill_end
        self._render()

    def _render(self):
        w = self.winfo_width()
        if w <= 8:
            w = scale_px(574, scale=self._scale)
        h = self._h
        if self._indeterminate:
            seg_w = max(h * 3, int(round(w * 0.28)))
            if is_reduced_motion():
                seg_x0 = (w - seg_w) // 2
            else:
                # Smooth linear sweep across [-seg_w, w]
                seg_x0 = int(round(-seg_w + (w + seg_w) * self._ind_phase))
            seg_x1 = seg_x0 + seg_w
            key = ("ind", w, h, seg_x0, seg_x1, self._fill_start, self._fill_end, self._track_hex)
            if key == self._last_key:
                return
            self._last_key = key
            photo = render_indeterminate_progress_photo(
                self,
                width=w,
                height=h,
                seg_x0=seg_x0,
                seg_x1=seg_x1,
                track_hex=self._track_hex,
                fill_left=self._fill_start,
                fill_right=self._fill_end,
                parent_bg=self._parent_bg,
                supersample=2,
            )
        else:
            fill_w = quantize_progress_fill_width(w, h, self._fraction, step=4)
            key = ("det", w, h, fill_w, self._fill_start, self._fill_end, self._track_hex)
            if key == self._last_key:
                return
            self._last_key = key
            photo = render_progress_composite_photo(
                self,
                width=w,
                height=h,
                fill_w=fill_w,
                track_hex=self._track_hex,
                fill_left=self._fill_start,
                fill_right=self._fill_end,
                parent_bg=self._parent_bg,
                supersample=2,
            )
        if photo is not None:
            self._bar_photo = photo
            if self._bar_item is None:
                self._bar_item = self.create_image(0, 0, image=photo, anchor=tk.NW, tags="bar")
            else:
                self.itemconfigure(self._bar_item, image=photo)


class GlassSegmentedTabButton(tk.Canvas):
    """Supersampled pill-style tab item with calibrated cyan active fill and keyboard focus ring."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        active: bool = False,
        parent_bg: Optional[str] = None,
        font: Optional[Any] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._text = text
        self._command = command
        self._active = bool(active)
        self._hovered = False
        self._focused = False
        self._font = font or dialog_font(13, semibold=True, scale=self._scale)
        self._h = scale_px(30, scale=self._scale)
        self._padx = scale_px(16, scale=self._scale)
        self._radius = scale_px(10, scale=self._scale)
        self._bg_photo: Optional[Any] = None
        super().__init__(parent, width=80, height=self._h, bg=self._parent_bg, highlightthickness=0, bd=0, cursor="hand2", takefocus=True)
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.bind("<ButtonRelease-1>", self._on_pointer_activate, add="+")
        self.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.bind("<Return>", self._on_key_activate, add="+")
        self.bind("<space>", self._on_key_activate, add="+")
        self._redraw()

    def _on_pointer_activate(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        self._activate()
        return "break"

    def _on_key_activate(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        self._activate()
        return "break"

    def _set_hover(self, val: bool):
        if self._hovered != val:
            self._hovered = val
            self._redraw()

    def _set_focus(self, val: bool):
        if self._focused != val:
            self._focused = val
            self._redraw()

    def _activate(self):
        if self._command:
            self._command()

    def set_active(self, active: bool):
        if self._active != bool(active):
            self._active = bool(active)
            self._redraw()

    def _redraw(self):
        self.delete("all")
        try:
            f = tkfont.Font(root=self, font=self._font)
            tw = f.measure(self._text)
        except Exception:
            tw = len(self._text) * 8
        w = max(scale_px(56, scale=self._scale), tw + self._padx * 2)
        h = self._h
        super().config(width=w, height=h)

        opaque = is_opaque_mode()
        show_ring = self._focused and is_keyboard_focus_visible(self)
        if self._active:
            fill_col = "#122736" if opaque else "#193040"
            outline_col = "#285d74" if opaque else "#2d657d"
            fg_col = THEME["text_primary"]
        elif self._hovered:
            fill_col = "#172030" if opaque else "#151d2b"
            outline_col = ""
            fg_col = THEME["text_primary"]
        else:
            fill_col = None
            outline_col = None
            fg_col = THEME["text_secondary"]

        if fill_col or outline_col or show_ring:
            photo = render_rounded_rect_photo(
                self,
                width=w,
                height=h,
                radius=self._radius,
                fill=fill_col,
                outline=outline_col,
                outline_width=1 if outline_col else 0,
                inset=1 if show_ring else 0,
                outer_ring=THEME["focus_ring"] if show_ring else None,
                outer_ring_width=2,
                parent_bg=self._parent_bg,
                supersample=3,
            )
            if photo is not None:
                self._bg_photo = photo
                self.create_image(0, 0, image=photo, anchor=tk.NW)
        self.create_text(w // 2, h // 2, text=self._text, fill=fg_col, font=self._font, anchor=tk.CENTER)

    def config(self, **kwargs):
        changed = False
        if "text" in kwargs:
            self._text = kwargs.pop("text")
            changed = True
        if "active" in kwargs:
            self._active = bool(kwargs.pop("active"))
            changed = True
        if kwargs:
            super().config(**kwargs)
        if changed:
            self._redraw()

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        self.config(**kwargs)

    def cget(self, key: str):
        if key == "text":
            return self._text
        return super().cget(key)


class ConnectionTableViewport(tk.Frame):
    """Virtualized 5-row connections table with GlassThinScrollbar and zero-allocation Canvas updates."""

    VISIBLE_ROWS = 5
    ROW_HEIGHT_PX = 34
    HDR_HEIGHT_PX = 24

    def __init__(
        self,
        parent: tk.Widget,
        headers: tuple[str, str, str, str] = ("NAME", "PROGRESS", "SIZE", "STATUS"),
        parent_bg: Optional[str] = None,
        on_scroll_change: Optional[Callable[[int, int], None]] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._headers = headers
        self._on_scroll_change = on_scroll_change
        self._rows: list[dict[str, Any]] = []
        self._scroll_offset: int = 0
        self._hdr_h = scale_px(self.HDR_HEIGHT_PX, scale=self._scale)
        self._row_h = scale_px(self.ROW_HEIGHT_PX, scale=self._scale)
        self._view_h = self._row_h * self.VISIBLE_ROWS
        self._bar_h = max(4, scale_px(5, scale=self._scale))
        self._track_hex = composite_rgba_hex((255, 255, 255, 26), self._parent_bg)
        self._hdr_font = dialog_font(11, semibold=True, scale=self._scale)
        self._row_font = dialog_font(12, scale=self._scale)
        self._bar_cache: dict[tuple[int, int, int, str], Any] = {}
        self._slot_photos: list[Optional[Any]] = [None] * self.VISIBLE_ROWS
        self._slot_render_sigs: list[Optional[tuple[Any, ...]]] = [None] * self.VISIBLE_ROWS
        self._last_more_below: int = -1
        self._fade_photo: Optional[Any] = None
        self._fade_w: int = -1
        self._slots: list[dict[str, int]] = []

        super().__init__(parent, bg=self._parent_bg, bd=0, highlightthickness=0)
        self.columnconfigure(0, weight=1)

        self.header_canvas = tk.Canvas(self, height=self._hdr_h, bg=self._parent_bg, highlightthickness=0, bd=0)
        self.header_canvas.grid(row=0, column=0, sticky=tk.EW)
        self._hdr_items: Optional[tuple[int, int, int, int, int]] = None

        self._body_wrap = tk.Frame(self, bg=self._parent_bg, height=self._view_h, bd=0, highlightthickness=0)
        self._body_wrap.grid(row=1, column=0, sticky=tk.EW)
        self._body_wrap.pack_propagate(False)

        self.viewport = tk.Canvas(self._body_wrap, height=self._view_h, bg=self._parent_bg, highlightthickness=0, bd=0)
        self.viewport.pack(fill=tk.BOTH, expand=True)

        from jpd_gui.theme import GlassThinScrollbar
        self.scrollbar = GlassThinScrollbar(
            self._body_wrap,
            command=self._on_scrollbar_move,
            width=max(4, scale_px(6, scale=self._scale)),
            bg=self._parent_bg,
        )
        self.scrollbar.place(relx=1.0, x=-1, y=2, relheight=1.0, height=-4, anchor=tk.NE)

        self._init_pool()
        self.header_canvas.bind("<Configure>", lambda _e: self._layout_columns(), add="+")
        self.viewport.bind("<Configure>", lambda _e: self._layout_columns(), add="+")
        self.viewport.bind("<MouseWheel>", self._on_mouse_wheel, add="+")
        self.header_canvas.bind("<MouseWheel>", self._on_mouse_wheel, add="+")

    def _compute_cols(self, width: int) -> tuple[int, int, int, int, int]:
        s = self._scale
        pad_lr = scale_px(4, scale=s)
        w_name = scale_px(120, scale=s)
        gap = scale_px(14, scale=s)
        w_size = scale_px(80, scale=s)
        w_status = scale_px(84, scale=s)
        flex = max(scale_px(60, scale=s), width - (pad_lr * 2 + w_name + w_size + w_status + gap * 3))
        x_name = pad_lr
        x_prog = x_name + w_name + gap
        x_size_r = x_prog + flex + gap + w_size
        x_status = x_size_r + gap
        return x_name, x_prog, flex, x_size_r, x_status

    def _init_pool(self):
        hdr_y = max(4, (self._hdr_h - 2) // 2 - scale_px(1, scale=self._scale))
        self._hdr_items = (
            self.header_canvas.create_text(0, hdr_y, text=self._headers[0], fill=THEME["text_muted"], font=self._hdr_font, anchor=tk.W),
            self.header_canvas.create_text(0, hdr_y, text=self._headers[1], fill=THEME["text_muted"], font=self._hdr_font, anchor=tk.W),
            self.header_canvas.create_text(0, hdr_y, text=self._headers[2], fill=THEME["text_muted"], font=self._hdr_font, anchor=tk.E),
            self.header_canvas.create_text(0, hdr_y, text=self._headers[3], fill=THEME["text_muted"], font=self._hdr_font, anchor=tk.W),
            self.header_canvas.create_line(0, self._hdr_h - 1, 100, self._hdr_h - 1, fill=self._pal["divider"], width=1),
        )
        for i in range(self.VISIBLE_ROWS):
            cy = i * self._row_h + self._row_h // 2
            self._slots.append({
                "name": self.viewport.create_text(0, cy, text="", fill=THEME["text_primary"], font=self._row_font, anchor=tk.W),
                "bar": self.viewport.create_image(0, cy, anchor=tk.W),
                "size": self.viewport.create_text(0, cy, text="", fill=THEME["text_secondary"], font=self._row_font, anchor=tk.E),
                "status": self.viewport.create_text(0, cy, text="", fill=THEME["accent_primary"], font=self._row_font, anchor=tk.W),
            })
        self._fade_item = self.viewport.create_image(0, self._view_h, anchor=tk.SW, state="hidden")
        self._layout_columns()

    def _get_row_bar_photo(self, bar_w: int, ratio: float, bar_color: str) -> tuple[tuple[int, int, int, str], Optional[Any]]:
        q_w = quantize_progress_fill_width(bar_w, self._bar_h, ratio, step=4)
        key = (bar_w, self._bar_h, q_w, bar_color)
        cached = self._bar_cache.get(key)
        if cached is not None:
            return key, cached
        photo = render_progress_composite_photo(
            self.viewport,
            width=bar_w,
            height=self._bar_h,
            fill_w=q_w,
            track_hex=self._track_hex,
            fill_left=bar_color,
            fill_right=bar_color,
            parent_bg=self._parent_bg,
            supersample=2,
        )
        if photo is not None:
            while len(self._bar_cache) >= 24:
                oldest_key = next(iter(self._bar_cache))
                self._bar_cache.pop(oldest_key, None)
            self._bar_cache[key] = photo
        return key, photo

    def clear_caches(self):
        """Releases all cached Tk PhotoImages (Win32 HBITMAP GDI handles) on dialog close."""
        self._bar_cache.clear()
        self._slot_photos = [None] * self.VISIBLE_ROWS
        self._slot_render_sigs = [None] * self.VISIBLE_ROWS
        self._fade_photo = None
        self._fade_w = -1

    def _ensure_fade_overlay(self, w: int):
        if w <= 8 or w == self._fade_w:
            return
        try:
            from PIL import Image, ImageTk
            from jpd_gui.theme import parse_rgba
        except Exception:
            return
        fh = max(6, scale_px(10, scale=self._scale))
        r, g, b, _ = parse_rgba(self._parent_bg)
        strip = Image.new("RGBA", (1, fh))
        px = strip.load()
        for y in range(fh):
            alpha = int(round(190 * (y / max(1, fh - 1)) ** 1.4))
            px[0, y] = (r, g, b, alpha)
        im = strip.resize((w, fh), Image.Resampling.NEAREST)
        self._fade_photo = ImageTk.PhotoImage(im, master=self.viewport)
        self._fade_w = w
        self.viewport.itemconfigure(self._fade_item, image=self._fade_photo)
        self.viewport.coords(self._fade_item, 0, self._view_h)

    def _layout_columns(self):
        w = max(self.viewport.winfo_width(), self.header_canvas.winfo_width())
        if w <= 20:
            w = scale_px(576, scale=self._scale)
        x_name, x_prog, flex, x_size_r, x_status = self._compute_cols(w)
        hdr_y = max(4, (self._hdr_h - 2) // 2 - scale_px(1, scale=self._scale))
        if self._hdr_items is not None:
            n_id, p_id, s_id, st_id, ln_id = self._hdr_items
            self.header_canvas.coords(n_id, x_name, hdr_y)
            self.header_canvas.coords(p_id, x_prog, hdr_y)
            self.header_canvas.coords(s_id, x_size_r, hdr_y)
            self.header_canvas.coords(st_id, x_status, hdr_y)
            self.header_canvas.coords(ln_id, 0, self._hdr_h - 1, w, self._hdr_h - 1)
        for i, slot in enumerate(self._slots):
            cy = i * self._row_h + self._row_h // 2
            self.viewport.coords(slot["name"], x_name, cy)
            self.viewport.coords(slot["bar"], x_prog, cy)
            self.viewport.coords(slot["size"], x_size_r, cy)
            self.viewport.coords(slot["status"], x_status, cy)
        self._ensure_fade_overlay(w)
        self._render_visible(flex_override=flex)

    def set_headers(self, headers: tuple[str, str, str, str]):
        self._headers = headers
        if self._hdr_items is not None:
            for item_id, text in zip(self._hdr_items[:4], headers):
                self.header_canvas.itemconfigure(item_id, text=text)

    def set_rows(self, rows: list[dict[str, Any]], reset_scroll: bool = False, *, render: bool = True):
        self._rows = list(rows)
        max_off = max(0, len(self._rows) - self.VISIBLE_ROWS)
        if reset_scroll:
            self._scroll_offset = 0
        else:
            self._scroll_offset = max(0, min(max_off, self._scroll_offset))
        if render:
            self._render_visible()
            self._sync_scrollbar(show_thumb=False)

    def _sync_scrollbar(self, show_thumb: bool = True):
        total = len(self._rows)
        if total <= self.VISIBLE_ROWS:
            self.scrollbar.place_forget()
            return
        self.scrollbar.place(relx=1.0, x=-1, y=2, relheight=1.0, height=-4, anchor=tk.NE)
        first = self._scroll_offset / float(total)
        last = min(1.0, (self._scroll_offset + self.VISIBLE_ROWS) / float(total))
        if show_thumb:
            self.scrollbar.set(first, last)
        else:
            self.scrollbar.first = first
            self.scrollbar.last = last
            self.scrollbar._hide_thumb()

    def _on_mouse_wheel(self, event):
        total = len(self._rows)
        if total <= self.VISIBLE_ROWS:
            return
        step = -1 if getattr(event, "delta", 0) > 0 else 1
        max_off = max(0, total - self.VISIBLE_ROWS)
        new_off = max(0, min(max_off, self._scroll_offset + step))
        if new_off != self._scroll_offset:
            self._scroll_offset = new_off
            self._render_visible()
        self._sync_scrollbar(show_thumb=True)

    def _on_scrollbar_move(self, _action: str, frac_str: str):
        total = len(self._rows)
        max_off = max(0, total - self.VISIBLE_ROWS)
        if max_off <= 0:
            return
        frac = max(0.0, min(1.0, float(frac_str)))
        new_off = max(0, min(max_off, round(frac * max_off)))
        if new_off != self._scroll_offset:
            self._scroll_offset = new_off
            self._render_visible()
        self._sync_scrollbar(show_thumb=True)

    def _render_visible(self, flex_override: Optional[int] = None):
        if flex_override is None:
            w = self.viewport.winfo_width()
            if w <= 20:
                w = scale_px(576, scale=self._scale)
            _, _, flex, _, _ = self._compute_cols(w)
        else:
            flex = flex_override

        total = len(self._rows)
        for i, slot in enumerate(self._slots):
            idx = self._scroll_offset + i
            prev_sig = self._slot_render_sigs[i]
            if idx < total:
                row = self._rows[idx]
                r_name = row.get("name", "")
                r_size = row.get("size_text", "")
                r_stat = row.get("status_text", "")
                r_col = row.get("status_color", THEME["text_muted"])
                r_bcol = str(row.get("bar_color", THEME["accent_primary"]))
                r_ratio = float(row.get("ratio", 0.0))
                raw_w = max(0, min(flex, round(flex * max(0.0, min(1.0, r_ratio)))))
                if raw_w > 0:
                    raw_w = max(self._bar_h, raw_w)
                q_w = raw_w if raw_w in (0, flex) or raw_w <= self._bar_h else (raw_w & ~3)
                bar_key = (flex, self._bar_h, q_w, r_bcol)
                new_sig = (True, r_name, bar_key, r_size, r_stat, r_col)
                if prev_sig == new_sig:
                    continue
                self._slot_render_sigs[i] = new_sig

                if prev_sig is None or not prev_sig[0] or prev_sig[1] != r_name:
                    self.viewport.itemconfigure(slot["name"], text=r_name, state="normal")
                if prev_sig is None or not prev_sig[0] or prev_sig[2] != bar_key:
                    _, bar_photo = self._get_row_bar_photo(flex, r_ratio, r_bcol)
                    self._slot_photos[i] = bar_photo
                    if bar_photo is not None:
                        self.viewport.itemconfigure(slot["bar"], image=bar_photo, state="normal")
                    else:
                        self.viewport.itemconfigure(slot["bar"], state="hidden")
                if prev_sig is None or not prev_sig[0] or prev_sig[3] != r_size:
                    self.viewport.itemconfigure(slot["size"], text=r_size, state="normal")
                if prev_sig is None or not prev_sig[0] or prev_sig[4] != r_stat or prev_sig[5] != r_col:
                    self.viewport.itemconfigure(slot["status"], text=r_stat, fill=r_col, state="normal")
            else:
                if prev_sig == (False,):
                    continue
                self._slot_render_sigs[i] = (False,)
                self._slot_photos[i] = None
                for key in ("name", "bar", "size", "status"):
                    self.viewport.itemconfigure(slot[key], state="hidden")

        more_below = max(0, total - (self._scroll_offset + self.VISIBLE_ROWS))
        if more_below != self._last_more_below:
            self._last_more_below = more_below
            self.viewport.itemconfigure(self._fade_item, state="normal" if more_below > 0 else "hidden")
            if more_below > 0:
                self.viewport.tag_raise(self._fade_item)
            if self._on_scroll_change is not None:
                self._on_scroll_change(self._scroll_offset, more_below)

    def hidden_below_count(self) -> int:
        return max(0, len(self._rows) - (self._scroll_offset + self.VISIBLE_ROWS))


class GlassSwitch(tk.Canvas):
    """4x-SSAA 34x20 pill toggle switch with keyboard-only cyan focus ring."""

    def __init__(
        self,
        parent: tk.Widget,
        variable: tk.BooleanVar,
        command: Optional[Callable[[], None]] = None,
        parent_bg: Optional[str] = None,
        dimmed: bool = False,
        on_track_hex: Optional[str] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["card"]
        self._var = variable
        self._command = command
        self._dimmed = bool(dimmed)
        self._on_track_hex = on_track_hex
        self._scale = get_dpi_scale(parent)
        self._pill_w = scale_px(34, scale=self._scale)
        self._pill_h = scale_px(20, scale=self._scale)
        self._ring_pad = scale_px(2, scale=self._scale)
        self._canvas_w = self._pill_w + self._ring_pad * 2
        self._canvas_h = self._pill_h + self._ring_pad * 2
        self._focused = False
        self._hovered = False
        self._photo: Optional[Any] = None

        super().__init__(
            parent,
            width=self._canvas_w,
            height=self._canvas_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=True,
        )

        self._trace_id = self._var.trace_add("write", lambda *_: self._schedule_redraw())
        self.bind("<Button-1>", self._on_click, add="+")
        self.bind("<space>", self._on_key_toggle, add="+")
        self.bind("<Return>", self._on_key_toggle, add="+")
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._redraw()

    def _on_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        try:
            if self._trace_id:
                self._var.trace_remove("write", self._trace_id)
                self._trace_id = ""
        except Exception:
            pass

    def _schedule_redraw(self):
        try:
            if self.winfo_exists():
                self._redraw()
        except Exception:
            pass

    def _set_hover(self, state: bool):
        if self._hovered != state:
            self._hovered = state
            self._redraw()

    def _set_focus(self, state: bool):
        self._focused = state
        self._redraw()

    def _on_click(self, _event=None):
        try:
            top = self.winfo_toplevel()
            mark_focus_visible(top, False)
            self.focus_set()
        except Exception:
            pass
        self.toggle()
        return "break"

    def _on_key_toggle(self, _event=None):
        try:
            top = self.winfo_toplevel()
            mark_focus_visible(top, True)
        except Exception:
            pass
        self.toggle()
        return "break"

    def get(self) -> bool:
        try:
            return bool(self._var.get())
        except Exception:
            return False

    def set(self, value: bool):
        self._var.set(bool(value))
        self._redraw()

    def toggle(self):
        self._var.set(not self.get())
        if self._command:
            try:
                self._command()
            except Exception:
                pass
        self._redraw()

    def set_dimmed(self, dimmed: bool):
        if self._dimmed != bool(dimmed):
            self._dimmed = bool(dimmed)
            self._redraw()

    def _redraw(self):
        self.delete("all")
        checked = self.get()
        show_ring = self._focused and is_keyboard_focus_visible(self)
        s = self._scale

        if checked:
            if self._on_track_hex:
                track_hex = self._on_track_hex
            elif self._dimmed:
                track_hex = composite_rgba_hex((86, 204, 242, 118), self._parent_bg)
            else:
                track_hex = THEME["accent_hover"] if self._hovered else THEME["accent_primary"]
            knob_hex = "#06151e" if self._dimmed else "#04141c"
        else:
            alpha_track = 32 if self._dimmed else (56 if self._hovered else 41)
            track_hex = composite_rgba_hex((255, 255, 255, alpha_track), self._parent_bg)
            knob_hex = "#7a8598" if self._dimmed else "#aab5c7"

        try:
            from PIL import Image, ImageDraw, ImageTk

            ss = 4
            cw, ch = self._canvas_w * ss, self._canvas_h * ss
            im = Image.new("RGBA", (cw, ch), self._parent_bg)
            d = ImageDraw.Draw(im)

            p = self._ring_pad * ss
            pw = self._pill_w * ss
            ph = self._pill_h * ss
            r = ph // 2

            if show_ring:
                ring_w = max(2, int(round(scale_px(2, scale=s) * ss)))
                d.rounded_rectangle(
                    [1, 1, cw - 2, ch - 2],
                    radius=(ch - 2) // 2,
                    outline=THEME["accent_primary"],
                    width=ring_w,
                )

            d.rounded_rectangle([p, p, p + pw - 1, p + ph - 1], radius=r, fill=track_hex)

            knob_d = scale_px(14, scale=s) * ss
            knob_left = scale_px(17 if checked else 3, scale=s) * ss
            knob_top = (ph - knob_d) // 2
            d.ellipse(
                [p + knob_left, p + knob_top, p + knob_left + knob_d - 1, p + knob_top + knob_d - 1],
                fill=knob_hex,
            )

            out = im.resize((self._canvas_w, self._canvas_h), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(out, master=self)
            self._photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW)
        except Exception:
            p = self._ring_pad
            if show_ring:
                draw_round_rectangle(self, 1, 1, self._canvas_w - 2, self._canvas_h - 2, r=self._canvas_h // 2, fill="", outline=THEME["accent_primary"], width=2)
            draw_round_rectangle(
                self, p, p, p + self._pill_w - 1, p + self._pill_h - 1, r=self._pill_h // 2, fill=track_hex, outline=track_hex
            )
            kd = scale_px(14, scale=s)
            kx = p + scale_px(17 if checked else 3, scale=s)
            ky = p + (self._pill_h - kd) // 2
            self.create_oval(kx, ky, kx + kd, ky + kd, fill=knob_hex, outline=knob_hex)


class GlassSegmentedSelector(tk.Canvas):
    """4x-SSAA horizontal segmented selector (`8 | 16 | 24 | 32`) with keyboard navigation."""

    def __init__(
        self,
        parent: tk.Widget,
        values: list[str] | tuple[str, ...],
        textvariable: tk.StringVar,
        on_select: Optional[Callable[[str], None]] = None,
        parent_bg: Optional[str] = None,
        pad_px: int = 3,
        btn_height_px: int = 30,
        btn_min_w_px: int = 60,
        container_radius: int = 12,
        item_radius: int = 9,
        font: Optional[Any] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._values = [str(v) for v in values]
        self._var = textvariable
        self._on_select = on_select
        self._scale = get_dpi_scale(parent)
        self._pad = scale_px(pad_px, scale=self._scale)
        self._btn_h = scale_px(btn_height_px, scale=self._scale)
        self._btn_min_w = scale_px(btn_min_w_px, scale=self._scale)
        self._cont_r = scale_px(container_radius, scale=self._scale)
        self._item_r = scale_px(item_radius, scale=self._scale)
        self._ring_pad = scale_px(2, scale=self._scale)
        self._font_norm = font or dialog_font(13, scale=self._scale)
        self._font_bold = dialog_font(13, weight="bold", scale=self._scale)
        self._focused = False
        self._hover_idx: Optional[int] = None
        self._photo: Optional[Any] = None

        # Equal width buttons sized to >= min_w_px and longest value text
        try:
            f_b = tkfont.Font(root=parent, font=self._font_bold)
            max_tw = max((f_b.measure(v) for v in self._values), default=24)
        except Exception:
            max_tw = 24
        self._btn_w = max(self._btn_min_w, max_tw + scale_px(24, scale=self._scale))
        self._border_px = 1
        self._inner_w = self._border_px * 2 + self._pad * 2 + self._btn_w * len(self._values)
        self._inner_h = self._border_px * 2 + self._pad * 2 + self._btn_h
        self._canvas_w = self._inner_w + self._ring_pad * 2
        self._canvas_h = self._inner_h + self._ring_pad * 2

        super().__init__(
            parent,
            width=self._canvas_w,
            height=self._canvas_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=True,
        )

        self._trace_id = self._var.trace_add("write", lambda *_: self._schedule_redraw())
        self.bind("<Button-1>", self._on_click, add="+")
        self.bind("<Motion>", self._on_motion, add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(None), add="+")
        self.bind("<Left>", lambda _e: self._move_selection(-1), add="+")
        self.bind("<Right>", lambda _e: self._move_selection(1), add="+")
        self.bind("<Up>", lambda _e: self._move_selection(-1), add="+")
        self.bind("<Down>", lambda _e: self._move_selection(1), add="+")
        self.bind("<space>", self._on_key_confirm, add="+")
        self.bind("<Return>", self._on_key_confirm, add="+")
        self.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._redraw()

    @property
    def values(self) -> list[str]:
        return list(self._values)

    def _on_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        try:
            if self._trace_id:
                self._var.trace_remove("write", self._trace_id)
                self._trace_id = ""
        except Exception:
            pass

    def _schedule_redraw(self):
        try:
            if self.winfo_exists():
                self._redraw()
        except Exception:
            pass

    def _active_idx(self) -> int:
        cur = str(self._var.get()).strip()
        if cur in self._values:
            return self._values.index(cur)
        return len(self._values) - 1 if self._values else 0

    def get(self) -> str:
        cur = str(self._var.get()).strip()
        return cur if cur in self._values else (self._values[-1] if self._values else "")

    def select(self, val: str):
        v = str(val).strip()
        if v not in self._values:
            return
        self._var.set(v)
        if self._on_select:
            try:
                self._on_select(v)
            except Exception:
                pass
        self._redraw()

    def _idx_from_x(self, x: int) -> Optional[int]:
        lx = x - self._ring_pad - self._border_px - self._pad
        if lx < 0:
            return None
        idx = lx // self._btn_w
        if 0 <= idx < len(self._values):
            return int(idx)
        return None

    def _on_motion(self, event):
        idx = self._idx_from_x(event.x)
        self._set_hover(idx)

    def _set_hover(self, idx: Optional[int]):
        if self._hover_idx != idx:
            self._hover_idx = idx
            self._redraw()

    def _set_focus(self, state: bool):
        self._focused = state
        self._redraw()

    def _on_click(self, event):
        try:
            top = self.winfo_toplevel()
            mark_focus_visible(top, False)
            self.focus_set()
        except Exception:
            pass
        idx = self._idx_from_x(event.x)
        if idx is not None:
            self.select(self._values[idx])
        return "break"

    def _move_selection(self, delta: int):
        if not self._values:
            return "break"
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        idx = (self._active_idx() + delta) % len(self._values)
        self.select(self._values[idx])
        return "break"

    def _on_key_confirm(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        if self._hover_idx is not None:
            self.select(self._values[self._hover_idx])
        return "break"

    def _redraw(self):
        self.delete("all")
        active_idx = self._active_idx()
        show_ring = self._focused and is_keyboard_focus_visible(self)
        s = self._scale

        cont_fill = composite_rgba_hex((0, 0, 0, 72), self._parent_bg)  # rgba(0,0,0,.28) -> #0a0e16
        cont_border = self._pal["card_border"]
        active_fill = composite_rgba_hex((86, 204, 242, 36), cont_fill)  # rgba(86,204,242,.14) -> (21,41,53)
        active_border = composite_rgba_hex((86, 204, 242, 110), cont_fill)  # ~rgba(86,204,242,.43) -> (42,96,117)
        hover_fill = composite_rgba_hex((255, 255, 255, 14), cont_fill)

        try:
            from PIL import Image, ImageDraw, ImageTk

            ss = 4
            cw, ch = self._canvas_w * ss, self._canvas_h * ss
            im = Image.new("RGBA", (cw, ch), self._parent_bg)
            d = ImageDraw.Draw(im)

            rp = self._ring_pad * ss
            iw = self._inner_w * ss
            ih = self._inner_h * ss
            if show_ring:
                d.rounded_rectangle(
                    [1, 1, cw - 2, ch - 2],
                    radius=self._cont_r * ss,
                    outline=THEME["accent_primary"],
                    width=max(2, int(round(scale_px(2, scale=s) * ss))),
                )

            d.rounded_rectangle(
                [rp, rp, rp + iw - 1, rp + ih - 1],
                radius=self._cont_r * ss,
                fill=cont_fill,
                outline=cont_border,
                width=ss,
            )

            base_x = rp + (self._border_px + self._pad) * ss
            by0 = rp + (self._border_px + self._pad) * ss
            by1 = by0 + self._btn_h * ss - 1
            for i in range(len(self._values)):
                bx0 = base_x + i * self._btn_w * ss
                bx1 = bx0 + self._btn_w * ss - 1
                if i == active_idx:
                    d.rounded_rectangle(
                        [bx0, by0, bx1, by1],
                        radius=self._item_r * ss,
                        fill=active_fill,
                        outline=active_border,
                        width=ss,
                    )
                elif self._hover_idx == i:
                    d.rounded_rectangle(
                        [bx0, by0, bx1, by1],
                        radius=self._item_r * ss,
                        fill=hover_fill,
                    )

            out = im.resize((self._canvas_w, self._canvas_h), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(out, master=self)
            self._photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW)
        except Exception:
            rp = self._ring_pad
            draw_round_rectangle(
                self, rp, rp, rp + self._inner_w - 1, rp + self._inner_h - 1, r=self._cont_r, fill=cont_fill, outline=cont_border
            )

        cy = self._ring_pad + self._border_px + self._pad + self._btn_h // 2
        for i, val in enumerate(self._values):
            cx = self._ring_pad + self._border_px + self._pad + i * self._btn_w + self._btn_w // 2
            is_act = (i == active_idx)
            fg = THEME["text_primary"] if is_act else (THEME["text_primary"] if self._hover_idx == i else THEME["text_secondary"])
            self.create_text(
                cx,
                cy,
                text=val,
                fill=fg,
                font=self._font_bold if is_act else self._font_norm,
                anchor=tk.CENTER,
            )


class GlassBrowserChip(tk.Canvas):
    """Browser integration toggle chip with 16x16 4x-SSAA checkbox and label."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        command: Optional[Callable[[], None]] = None,
        parent_bg: Optional[str] = None,
        height_px: int = 32,
        radius: int = 10,
        dimmed: bool = False,
        font: Optional[Any] = None,
        status_kind: str = "",
        status_text: str = "",
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["card"]
        self._text = text
        self._var = variable
        self._command = command
        self._dimmed = bool(dimmed)
        self._status_kind = str(status_kind or "")
        self._status_text = str(status_text or "")
        self._scale = get_dpi_scale(parent)
        self._chip_h = scale_px(height_px, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._font = font or dialog_font(12, scale=self._scale)
        self._status_font = dialog_font(9, scale=self._scale)
        self._focused = False
        self._hovered = False
        self._photo: Optional[Any] = None

        super().__init__(
            parent,
            width=scale_px(140, scale=self._scale),
            height=self._chip_h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=True,
        )

        self._trace_id = self._var.trace_add("write", lambda *_: self._schedule_redraw())
        self.bind("<Configure>", lambda _e: self._redraw(), add="+")
        self.bind("<Button-1>", self._on_click, add="+")
        self.bind("<space>", self._on_key_toggle, add="+")
        self.bind("<Return>", self._on_key_toggle, add="+")
        self.bind("<Enter>", lambda _e: self._set_hover(True), add="+")
        self.bind("<Leave>", lambda _e: self._set_hover(False), add="+")
        self.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._redraw()

    def _on_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        try:
            if self._trace_id:
                self._var.trace_remove("write", self._trace_id)
                self._trace_id = ""
        except Exception:
            pass

    def _schedule_redraw(self):
        try:
            if self.winfo_exists():
                self._redraw()
        except Exception:
            pass

    def _set_hover(self, state: bool):
        if self._hovered != state:
            self._hovered = state
            self._redraw()

    def _set_focus(self, state: bool):
        self._focused = state
        self._redraw()

    def _on_click(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
            self.focus_set()
        except Exception:
            pass
        self._var.set(not bool(self._var.get()))
        if self._command:
            try:
                self._command()
            except Exception:
                pass
        self._redraw()
        return "break"

    def _on_key_toggle(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
        except Exception:
            pass
        self._var.set(not bool(self._var.get()))
        if self._command:
            try:
                self._command()
            except Exception:
                pass
        self._redraw()
        return "break"

    def set_dimmed(self, dimmed: bool):
        if self._dimmed != bool(dimmed):
            self._dimmed = bool(dimmed)
            self._redraw()

    def set_status(self, status_kind: str, status_text: str):
        nk = str(status_kind or "")
        nt = str(status_text or "")
        if self._status_kind != nk or self._status_text != nt:
            self._status_kind = nk
            self._status_text = nt
            self._redraw()

    def _redraw(self):
        self.delete("all")
        w = max(scale_px(100, scale=self._scale), self.winfo_width() or scale_px(140, scale=self._scale))
        h = self._chip_h
        s = self._scale
        checked = bool(self._var.get())
        show_ring = self._focused and is_keyboard_focus_visible(self)
        has_status = bool(self._status_text)

        fill_alpha = 14 if self._hovered else 7
        chip_fill = composite_rgba_hex((255, 255, 255, fill_alpha), self._parent_bg)
        if show_ring:
            chip_border = THEME["accent_primary"]
            border_w = scale_px(2, scale=s)
        elif self._status_kind == "conflict":
            chip_border = composite_rgba_hex((245, 158, 11, 145), self._parent_bg)
            border_w = 1
        else:
            chip_border = composite_rgba_hex((255, 255, 255, 22), self._parent_bg)
            border_w = 1

        try:
            from PIL import Image, ImageDraw, ImageTk

            ss = 4
            cw, ch = w * ss, h * ss
            im = Image.new("RGBA", (cw, ch), self._parent_bg)
            d = ImageDraw.Draw(im)
            d.rounded_rectangle(
                [0, 0, cw - 1, ch - 1],
                radius=self._radius * ss,
                fill=chip_fill,
                outline=chip_border,
                width=border_w * ss,
            )

            box_sz = scale_px(15, scale=s) * ss
            bx0 = scale_px(10, scale=s) * ss
            by0 = (ch - box_sz) // 2
            bx1 = bx0 + box_sz - 1
            by1 = by0 + box_sz - 1
            box_r = scale_px(4, scale=s) * ss

            if checked:
                box_fill = "#70757d" if self._dimmed else THEME["accent_primary"]
                chk_col = "#141923" if self._dimmed else "#04141c"
                d.rounded_rectangle([bx0, by0, bx1, by1], radius=box_r, fill=box_fill, outline=box_fill, width=ss)
                d.line(
                    [
                        (bx0 + box_sz * 0.25, by0 + box_sz * 0.52),
                        (bx0 + box_sz * 0.44, by0 + box_sz * 0.72),
                        (bx0 + box_sz * 0.76, by0 + box_sz * 0.30),
                    ],
                    fill=chk_col,
                    width=max(2, int(round(1.8 * ss))),
                    joint="curve",
                )
            else:
                box_outline = "#505660" if self._dimmed else "#5b6474"
                d.rounded_rectangle([bx0, by0, bx1, by1], radius=box_r, fill=chip_fill, outline=box_outline, width=max(ss, int(round(1.2 * ss))))

            if has_status:
                dot_col = (
                    "#34d399"
                    if self._status_kind == "registered"
                    else ("#f59e0b" if self._status_kind == "conflict" else "#64748b")
                )
                dot_d = scale_px(5, scale=s) * ss
                dx0 = scale_px(10 + 15 + 8, scale=s) * ss
                dy_center = int(round(ch * 0.72))
                dy0 = dy_center - dot_d // 2
                d.ellipse([dx0, dy0, dx0 + dot_d, dy0 + dot_d], fill=dot_col)

            out = im.resize((w, h), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(out, master=self)
            self._photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW)
        except Exception:
            draw_round_rectangle(self, 0, 0, w - 1, h - 1, r=self._radius, fill=chip_fill, outline=chip_border)

        txt_col = THEME["text_muted"] if self._dimmed else THEME["text_primary"]
        tx = scale_px(10 + 15 + 8, scale=s)
        if has_status:
            self.create_text(tx, int(round(h * 0.33)), text=self._text, fill=txt_col, font=self._font, anchor=tk.W)
            st_col = (
                "#5eead4"
                if self._status_kind == "registered"
                else ("#fbbf24" if self._status_kind == "conflict" else THEME["text_muted"])
            )
            st_x = tx + scale_px(9, scale=s)
            self.create_text(st_x, int(round(h * 0.72)), text=self._status_text, fill=st_col, font=self._status_font, anchor=tk.W)
        else:
            self.create_text(tx, h // 2, text=self._text, fill=txt_col, font=self._font, anchor=tk.W)


class GlassTextAreaBox(tk.Frame):
    """4x-SSAA rounded monospace multiline Text container with optional thin scrollbar."""

    def __init__(
        self,
        parent: tk.Widget,
        min_height_px: int = 210,
        radius: int = 12,
        font: Optional[Any] = None,
        fill_hex: Optional[str] = None,
        border_hex: Optional[str] = None,
        fg: Optional[str] = None,
        parent_bg: Optional[str] = None,
        padx_px: int = 14,
        pady_px: int = 12,
        line_spacing_px: int = 6,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._min_h = scale_px(min_height_px, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._font = font or dialog_font(12, mono=True, scale=self._scale)
        self._fill = fill_hex or composite_rgba_hex((0, 0, 0, 52), self._parent_bg)  # ~rgba(0,0,0,.20-.22) -> #0c111b
        self._border = border_hex or composite_rgba_hex((255, 255, 255, 16), self._parent_bg)  # ~rgba(255,255,255,.06-.08)
        self._fg = fg or THEME["text_secondary"]
        self._padx = scale_px(padx_px, scale=self._scale)
        self._pady = scale_px(pady_px, scale=self._scale)
        self._has_error = False
        self._focused = False
        self._bg_photo: Optional[Any] = None

        super().__init__(parent, bg=self._parent_bg, height=self._min_h)
        self.pack_propagate(False)

        self.canvas = tk.Canvas(self, bg=self._parent_bg, highlightthickness=0, bd=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)

        self.text = tk.Text(
            self.canvas,
            bg=self._fill,
            fg=self._fg,
            font=self._font,
            insertbackground=THEME["accent_primary"],
            selectbackground=THEME["accent_active"],
            selectforeground=THEME["text_primary"],
            bd=0,
            highlightthickness=0,
            relief="flat",
            wrap="word",
            spacing1=max(1, line_spacing_px // 2),
            spacing2=max(2, line_spacing_px),
            spacing3=max(1, line_spacing_px // 2),
        )
        from jpd_gui.theme import GlassThinScrollbar
        self.scrollbar = GlassThinScrollbar(
            self.canvas,
            command=self.text.yview,
            width=max(5, scale_px(6, scale=self._scale)),
            bg=self._fill,
        )
        self.text.configure(yscrollcommand=self._on_yscroll)

        self.canvas.bind("<Configure>", lambda _e: self._relayout(), add="+")
        self.canvas.bind("<Button-1>", lambda _e: self.text.focus_set(), add="+")
        self.text.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.text.bind("<FocusOut>", lambda _e: self._set_focus(False), add="+")
        self.text.bind("<MouseWheel>", self._on_mousewheel, add="+")
        self.text.bind("<Tab>", self._on_tab_next, add="+")
        self.text.bind("<Shift-Tab>", self._on_tab_prev, add="+")
        self.text.bind("<ISO_Left_Tab>", self._on_tab_prev, add="+")
        self.text._focus_refresh = self._redraw_bg  # type: ignore[attr-defined]

    def _on_tab_next(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
            nxt = self.text.tk_focusNext()
            if nxt is not None:
                nxt.focus_set()
        except Exception:
            pass
        return "break"

    def _on_tab_prev(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
            prv = self.text.tk_focusPrev()
            if prv is not None:
                prv.focus_set()
        except Exception:
            pass
        return "break"

    def _on_yscroll(self, first: str, last: str):
        try:
            f, l = float(first), float(last)
            if f <= 0.0 and l >= 1.0:
                self.scrollbar.place_forget()
            else:
                sb_w = scale_px(6, scale=self._scale)
                self.scrollbar.place(
                    relx=1.0,
                    x=-scale_px(6, scale=self._scale) - sb_w,
                    y=self._pady,
                    relheight=1.0,
                    height=-self._pady * 2,
                )
                self.scrollbar.set(f, l)
        except Exception:
            pass

    def _on_mousewheel(self, event):
        step = -1 if getattr(event, "delta", 0) > 0 else 1
        self.text.yview_scroll(step, "units")
        return "break"

    def _set_focus(self, state: bool):
        self._focused = state
        self._redraw_bg()

    def set_error(self, has_error: bool):
        self._has_error = bool(has_error)
        self._redraw_bg()

    def set_fg(self, fg_hex: str):
        self._fg = fg_hex
        self.text.configure(fg=fg_hex)

    def get_text(self) -> str:
        return self.text.get("1.0", "end-1c").strip()

    def set_text(self, value: str):
        self.text.delete("1.0", tk.END)
        if value:
            self.text.insert("1.0", value)

    def _relayout(self):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        if w <= 2 or h <= 2:
            return
        self.text.place(
            x=self._padx,
            y=self._pady,
            width=max(20, w - self._padx * 2 - scale_px(6, scale=self._scale)),
            height=max(20, h - self._pady * 2),
        )
        self._redraw_bg(w, h)

    def _redraw_bg(self, w: Optional[int] = None, h: Optional[int] = None):
        w = w or self.canvas.winfo_width()
        h = h or self.canvas.winfo_height()
        if w <= 2 or h <= 2:
            return
        self.canvas.delete("bg")
        show_ring = self._focused and is_keyboard_focus_visible(self.text)
        border = THEME["danger"] if self._has_error else (THEME["accent_primary"] if show_ring else self._border)
        ow = 2 if (self._has_error or show_ring) else 1
        photo = render_rounded_rect_photo(
            self.canvas,
            width=w,
            height=h,
            radius=self._radius,
            fill=self._fill,
            outline=border,
            outline_width=ow,
            parent_bg=self._parent_bg,
            supersample=4,
        )
        if photo is not None:
            self._bg_photo = photo
            self.canvas.create_image(0, 0, image=photo, anchor=tk.NW, tags=("bg",))
        else:
            draw_round_rectangle(self.canvas, 1, 1, w - 2, h - 2, r=self._radius, fill=self._fill, outline=border, width=ow, tags=("bg",))
        self.canvas.tag_lower("bg")


class GlassPathField(tk.Canvas):
    """4x-SSAA editable monospace path box (height 28, r=8) with middle-ellipsis when blurred."""

    def __init__(
        self,
        parent: tk.Widget,
        textvariable: tk.StringVar,
        height_px: int = 28,
        radius: int = 8,
        font: Optional[Any] = None,
        parent_bg: Optional[str] = None,
        fill_hex: Optional[str] = None,
        border_hex: Optional[str] = None,
        fg: Optional[str] = None,
        padx_px: int = 10,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["card"]
        self._var = textvariable
        self._scale = get_dpi_scale(parent)
        self._h = scale_px(height_px, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._font = font or dialog_font(12, mono=True, scale=self._scale)
        self._fill = fill_hex or composite_rgba_hex((0, 0, 0, 72), self._parent_bg)  # #080c11 (8,12,17)
        self._border = border_hex or self._pal["card_border"]
        self._fg = fg or THEME["text_secondary"]
        self._padx = scale_px(padx_px, scale=self._scale)
        self._focused = False
        self._has_error = False
        self._bg_photo: Optional[Any] = None

        super().__init__(
            parent,
            width=scale_px(240, scale=self._scale),
            height=self._h,
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="xterm",
            takefocus=True,
        )
        self._tooltip_obj: Optional[Tooltip] = Tooltip(self, str(self._var.get() or ""))

        self.entry = tk.Entry(
            self,
            textvariable=self._var,
            bg=self._fill,
            fg=THEME["text_primary"],
            font=self._font,
            insertbackground=THEME["accent_primary"],
            selectbackground=THEME["accent_active"],
            selectforeground=THEME["text_primary"],
            bd=0,
            highlightthickness=0,
            relief="flat",
            takefocus=False,
        )
        self._trace_id = self._var.trace_add("write", lambda *_: self._on_var_changed())
        self.bind("<Configure>", lambda _e: self._redraw(), add="+")
        self.bind("<Button-1>", self._begin_edit_click, add="+")
        self.bind("<FocusIn>", self._on_canvas_focus_in, add="+")
        self.entry.bind("<FocusIn>", lambda _e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", self._end_edit, add="+")
        self.entry.bind("<Return>", self._end_edit, add="+")
        self.entry.bind("<Tab>", self._on_entry_tab_next, add="+")
        self.entry.bind("<Shift-Tab>", self._on_entry_tab_prev, add="+")
        self.entry.bind("<ISO_Left_Tab>", self._on_entry_tab_prev, add="+")
        self.entry._focus_refresh = self._redraw  # type: ignore[attr-defined]
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._redraw()

    def _on_entry_tab_next(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
            nxt = self.tk_focusNext()
            self._end_edit()
            if nxt is not None:
                nxt.focus_set()
        except Exception:
            pass
        return "break"

    def _on_entry_tab_prev(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), True)
            prv = self.tk_focusPrev()
            self._end_edit()
            if prv is not None:
                prv.focus_set()
        except Exception:
            pass
        return "break"

    def _on_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        try:
            if self._trace_id:
                self._var.trace_remove("write", self._trace_id)
                self._trace_id = ""
        except Exception:
            pass

    def _on_var_changed(self):
        try:
            if self._tooltip_obj is not None:
                self._tooltip_obj.set_text(str(self._var.get() or ""))
        except Exception:
            pass
        if not self._focused:
            try:
                if self.winfo_exists():
                    self._redraw()
            except Exception:
                pass

    def _on_canvas_focus_in(self, _event=None):
        self._begin_edit()

    def _begin_edit_click(self, _event=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        self._begin_edit()

    def _begin_edit(self):
        self._focused = True
        w = max(80, self.winfo_width() or 240)
        self.entry.place(x=self._padx, y=2, width=max(20, w - self._padx * 2), height=max(16, self._h - 4))
        self.entry.focus_set()
        try:
            self.entry.icursor(tk.END)
        except Exception:
            pass
        self._redraw()

    def _end_edit(self, _event=None):
        self._focused = False
        try:
            self.entry.place_forget()
        except Exception:
            pass
        self._redraw()

    def _set_focus(self, state: bool):
        self._focused = state
        self._redraw()

    def set_error(self, has_error: bool):
        self._has_error = bool(has_error)
        self._redraw()

    def full_text(self) -> str:
        return str(self._var.get() or "").strip()

    def _redraw(self):
        self.delete("all")
        w = self.winfo_width()
        if w <= 2:
            w = scale_px(240, scale=self._scale)
        h = self._h
        show_ring = self._focused and is_keyboard_focus_visible(self.entry)
        border = THEME["danger"] if self._has_error else (THEME["accent_primary"] if (show_ring or self._focused) else self._border)
        ow = 2 if (self._has_error or show_ring) else 1

        photo = render_rounded_rect_photo(
            self,
            width=w,
            height=h,
            radius=self._radius,
            fill=self._fill,
            outline=border,
            outline_width=ow,
            parent_bg=self._parent_bg,
            supersample=4,
        )
        if photo is not None:
            self._bg_photo = photo
            self.create_image(0, 0, image=photo, anchor=tk.NW)
        else:
            draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=self._radius, fill=self._fill, outline=border, width=ow)

        if self._focused:
            self.entry.place(x=self._padx, y=2, width=max(20, w - self._padx * 2), height=max(16, h - 4))
        else:
            raw = str(self._var.get() or "")
            disp = middle_ellipsis(raw, max_px=max(24, w - self._padx * 2), font_spec=self._font, widget=self)
            self.create_text(self._padx, h // 2, text=disp, fill=self._fg, font=self._font, anchor=tk.W)


class DialogNoticeRow(tk.Frame):
    """Fixed-height muted 12px notice row for modal metadata headers (DownloadProgressDialog c1 & DownloadCompleteDialog c2).

    Wraps up to `max_lines` (default 2) with clean end-ellipsis when exceeding available width,
    attaches a full-text Tooltip, and keeps fixed vertical slot height so parent dialog height never jumps.
    """

    def __init__(
        self,
        parent: tk.Widget,
        *,
        parent_bg: str = "#0e141f",
        max_lines: int = 2,
        font_px: int = 12,
        fg: Optional[str] = None,
    ):
        self._scale = get_dpi_scale(parent)
        self._bg = parent_bg
        self._fg = fg or THEME["text_muted"]
        self._max_lines = max(1, int(max_lines))
        self._font = dialog_font(font_px, scale=self._scale)
        line_h = scale_px(16, scale=self._scale)
        self._slot_h = max(line_h, line_h * self._max_lines)
        self._full_text: str = ""
        self._display_text: str = ""

        super().__init__(
            parent,
            bg=self._bg,
            height=self._slot_h,
            bd=0,
            highlightthickness=0,
        )
        self.pack_propagate(False)
        self.grid_propagate(False)

        self.label = tk.Label(
            self,
            text="",
            bg=self._bg,
            fg=self._fg,
            font=self._font,
            anchor=tk.NW,
            justify=tk.LEFT,
            padx=0,
            pady=0,
            bd=0,
        )
        self.label.pack(fill=tk.BOTH, expand=True)

        self.tooltip_obj = Tooltip(self.label, "")
        self._frame_tip = Tooltip(self, "")
        self.bind("<Configure>", lambda _e: self._reflow(), add="+")

    def set_bg(self, bg_hex: str):
        self._bg = bg_hex
        self.configure(bg=bg_hex)
        self.label.configure(bg=bg_hex)

    def get_full_text(self) -> str:
        return self._full_text

    def get_display_text(self) -> str:
        return self._display_text

    def set_text(self, message: Optional[str]):
        clean = " ".join(str(message or "").split())
        self._full_text = clean
        self.tooltip_obj.set_text(clean)
        self._frame_tip.set_text(clean)
        if not clean:
            self.tooltip_obj._hide()
            self._frame_tip._hide()
        self._reflow()

    @staticmethod
    def _truncate_line_end(text: str, max_px: int, font_obj: tkfont.Font) -> str:
        if not text:
            return ""
        if font_obj.measure(text) <= max_px:
            return text
        ell = "…"
        if font_obj.measure(ell) >= max_px:
            return ell
        lo, hi = 0, len(text)
        best = ell
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = text[:mid].rstrip() + ell
            if font_obj.measure(cand) <= max_px:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _wrap_ellipsis(self, text: str, max_px: int) -> str:
        if not text:
            return ""
        try:
            f_obj = tkfont.Font(root=self, font=self._font)
        except Exception:
            return text
        max_px = max(60, int(max_px))
        if self._max_lines <= 1 or f_obj.measure(text) <= max_px:
            return self._truncate_line_end(text, max_px, f_obj)

        words = text.split(" ")
        lines: list[str] = []
        idx = 0
        n = len(words)
        while idx < n and len(lines) < self._max_lines - 1:
            cur = words[idx]
            if f_obj.measure(cur) > max_px:
                # Split extra-long single token cleanly on current line
                lo, hi = 1, len(cur)
                fit_len = 1
                while lo <= hi:
                    mid = (lo + hi) // 2
                    if f_obj.measure(cur[:mid]) <= max_px:
                        fit_len = mid
                        lo = mid + 1
                    else:
                        hi = mid - 1
                lines.append(cur[:fit_len])
                words[idx] = cur[fit_len:]
                continue
            idx += 1
            while idx < n:
                cand = f"{cur} {words[idx]}"
                if f_obj.measure(cand) <= max_px:
                    cur = cand
                    idx += 1
                else:
                    break
            lines.append(cur)

        if idx < n:
            rem = " ".join(words[idx:])
            lines.append(self._truncate_line_end(rem, max_px, f_obj))
        return "\n".join(lines)

    def _reflow(self):
        if not self._full_text:
            self._display_text = ""
            try:
                self.label.config(text="")
            except Exception:
                pass
            return
        w = self.winfo_width()
        if w <= 24:
            try:
                p_w = self.master.winfo_width() if self.master is not None else 0
            except Exception:
                p_w = 0
            w = p_w if p_w > 40 else scale_px(460, scale=self._scale)
        disp = self._wrap_ellipsis(self._full_text, max(80, w - 4))
        self._display_text = disp
        try:
            self.label.config(text=disp)
        except Exception:
            pass


def _render_banner_icon_pil(kind: str, size: int, color_hex: str) -> Optional[Any]:
    """Renders a crisp 3x supersampled 16px warning triangle or info circle icon."""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None
    sz = max(12, int(size))
    ss = 3
    w = sz * ss
    img = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    col = color_hex.lstrip("#")
    rgb = (int(col[0:2], 16), int(col[2:4], 16), int(col[4:6], 16), 255)
    sw = max(2, int(round(1.6 * ss)))

    if kind == "hard":
        # Rounded equilateral warning triangle + exclamation mark
        top_pt = (w * 0.50, w * 0.11)
        bot_l = (w * 0.10, w * 0.87)
        bot_r = (w * 0.90, w * 0.87)
        d.line([top_pt, bot_r, bot_l, top_pt], fill=rgb, width=sw, joint="curve")
        # Smooth vertex caps
        cap_r = sw * 0.5
        for px, py in (top_pt, bot_l, bot_r):
            d.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=rgb)
        # Exclamation stem
        d.line([(w * 0.50, w * 0.37), (w * 0.50, w * 0.61)], fill=rgb, width=sw)
        for py in (w * 0.37, w * 0.61):
            d.ellipse([w * 0.50 - cap_r, py - cap_r, w * 0.50 + cap_r, py + cap_r], fill=rgb)
        # Exclamation dot
        dot_r = max(2, int(round(1.1 * ss)))
        d.ellipse([w * 0.50 - dot_r, w * 0.74 - dot_r, w * 0.50 + dot_r, w * 0.74 + dot_r], fill=rgb)
    else:
        # Smooth circle "i" icon
        pad = sw
        d.ellipse([pad, pad, w - pad - 1, w - pad - 1], outline=rgb, width=sw)
        # Top dot of "i"
        dot_r = max(2, int(round(1.05 * ss)))
        d.ellipse([w * 0.50 - dot_r, w * 0.31 - dot_r, w * 0.50 + dot_r, w * 0.31 + dot_r], fill=rgb)
        # Vertical stem of "i"
        cap_r = sw * 0.48
        d.line([(w * 0.50, w * 0.47), (w * 0.50, w * 0.72)], fill=rgb, width=sw)
        for py in (w * 0.47, w * 0.72):
            d.ellipse([w * 0.50 - cap_r, py - cap_r, w * 0.50 + cap_r, py + cap_r], fill=rgb)

    return img.resize((sz, sz), Image.Resampling.LANCZOS)


class FileWarningBanner(tk.Canvas):
    """Two-tier rounded file security banner (`hard` amber warning vs `info` subtle neutral notice).

    Visual spec (100% DPI scaled with `scale_px`, THEME tokens):
    - Full dialog content width, padding 9 x 12, radius 12, left 16 px icon, 12 px text.
    - `hard`: fill rgba(246,189,90,.10), border rgba(246,189,90,.30), triangle #f6bd5a, text #eef2f8, max 2 lines.
    - `info`: fill rgba(255,255,255,.04), border rgba(255,255,255,.10), circle "i" #8794aa, text #aab5c7, 1 line.
    - Clean end-ellipsis when exceeding available width + full-text Tooltip.
    """

    def __init__(
        self,
        parent: tk.Widget,
        *,
        parent_bg: str = "#0e141f",
        scale: Optional[float] = None,
    ):
        self._scale = float(scale) if scale is not None else get_dpi_scale(parent)
        self._parent_bg = parent_bg
        self._font = dialog_font(12, scale=self._scale)
        self._pad_x = scale_px(12, scale=self._scale)
        self._pad_y = scale_px(9, scale=self._scale)
        self._radius = scale_px(12, scale=self._scale)
        self._icon_size = scale_px(16, scale=self._scale)
        self._icon_gap = scale_px(10, scale=self._scale)

        try:
            f_obj = tkfont.Font(root=parent, font=self._font)
            self._line_h = max(scale_px(16, scale=self._scale), int(f_obj.metrics("linespace")))
        except Exception:
            self._line_h = scale_px(17, scale=self._scale)

        self._max_slot_h = self.compute_fixed_slot_height(parent, scale=self._scale)

        self.tier: str = "none"
        self.fill_rgba: tuple[int, int, int, int] = WARN_INFO_FILL_RGBA
        self.border_rgba: tuple[int, int, int, int] = WARN_INFO_BORDER_RGBA
        self.icon_color: str = THEME["text_muted"]
        self.text_color: str = THEME["text_secondary"]
        self._bg_hex: str = parent_bg
        self._border_hex: str = parent_bg
        self.full_text: str = ""
        self.display_text: str = ""
        self._bg_photo: Optional[Any] = None
        self._icon_photos: dict[tuple[str, int, str], Any] = {}
        self._cur_h: int = self._max_slot_h

        super().__init__(
            parent,
            height=self._max_slot_h,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            takefocus=False,
        )
        self.tooltip_obj = Tooltip(self, "")
        self.bind("<Configure>", lambda _e: self._redraw(), add="+")

    @classmethod
    def compute_fixed_slot_height(cls, parent: tk.Widget, *, scale: Optional[float] = None) -> int:
        s = float(scale) if scale is not None else get_dpi_scale(parent)
        pad_y = scale_px(9, scale=s)
        font_spec = dialog_font(12, scale=s)
        try:
            f_obj = tkfont.Font(root=parent, font=font_spec)
            line_h = max(scale_px(16, scale=s), int(f_obj.metrics("linespace")))
        except Exception:
            line_h = scale_px(17, scale=s)
        return max(scale_px(54, scale=s), (2 * line_h) + (2 * pad_y) + scale_px(4, scale=s))

    def set_banner(self, tier: str, text: str) -> None:
        norm = tier if tier in ("hard", "info") else "none"
        clean_text = " ".join(str(text or "").split()) if norm != "none" else ""
        self.tier = norm
        self.full_text = clean_text
        if norm == "hard":
            self.fill_rgba = WARN_HARD_FILL_RGBA
            self.border_rgba = WARN_HARD_BORDER_RGBA
            self.icon_color = THEME["warning"]       # #f6bd5a
            self.text_color = THEME["text_primary"]  # #eef2f8
            self._bg_hex = composite_rgba_hex(self.fill_rgba, self._parent_bg)
            self._border_hex = composite_rgba_hex(self.border_rgba, self._parent_bg)
        elif norm == "info":
            self.fill_rgba = WARN_INFO_FILL_RGBA
            self.border_rgba = WARN_INFO_BORDER_RGBA
            self.icon_color = THEME["text_muted"]      # #8794aa
            self.text_color = THEME["text_secondary"]  # #aab5c7
            self._bg_hex = composite_rgba_hex(self.fill_rgba, self._parent_bg)
            self._border_hex = composite_rgba_hex(self.border_rgba, self._parent_bg)
        else:
            self._bg_hex = self._parent_bg
            self._border_hex = self._parent_bg

        self.tooltip_obj.set_text(clean_text)
        if not clean_text:
            self.tooltip_obj._hide()
        self._redraw()

    def _get_icon_photo(self, tier: str) -> Optional[Any]:
        key = (tier, self._icon_size, self.icon_color)
        if key in self._icon_photos:
            return self._icon_photos[key]
        try:
            from PIL import ImageTk

            pil_img = _render_banner_icon_pil(tier, self._icon_size, self.icon_color)
            if pil_img is not None:
                photo = ImageTk.PhotoImage(pil_img, master=self)
                self._icon_photos[key] = photo
                return photo
        except Exception:
            pass
        return None

    def _wrap_text(self, text: str, max_px: int, max_lines: int) -> str:
        if not text:
            return ""
        try:
            f_obj = tkfont.Font(root=self, font=self._font)
        except Exception:
            return text
        max_px = max(60, int(max_px))
        if max_lines <= 1 or f_obj.measure(text) <= max_px:
            return DialogNoticeRow._truncate_line_end(text, max_px, f_obj)

        words = text.split(" ")
        lines: list[str] = []
        idx = 0
        n = len(words)
        while idx < n and len(lines) < max_lines - 1:
            cur = words[idx]
            if f_obj.measure(cur) > max_px:
                lo, hi, fit_len = 1, len(cur), 1
                while lo <= hi:
                    mid = (lo + hi) // 2
                    if f_obj.measure(cur[:mid]) <= max_px:
                        fit_len = mid
                        lo = mid + 1
                    else:
                        hi = mid - 1
                lines.append(cur[:fit_len])
                words[idx] = cur[fit_len:]
                continue
            idx += 1
            while idx < n:
                cand = f"{cur} {words[idx]}"
                if f_obj.measure(cand) <= max_px:
                    cur = cand
                    idx += 1
                else:
                    break
            lines.append(cur)
        if idx < n:
            rem = " ".join(words[idx:])
            lines.append(DialogNoticeRow._truncate_line_end(rem, max_px, f_obj))
        return "\n".join(lines)

    def _redraw(self) -> None:
        self.delete("all")
        if self.tier == "none" or not self.full_text:
            self.display_text = ""
            self._bg_photo = None
            return

        w = self.winfo_width()
        if w <= 24:
            try:
                pw = self.master.winfo_width() if self.master is not None else 0
            except Exception:
                pw = 0
            w = pw if pw > 40 else scale_px(524, scale=self._scale)

        max_lines = 1 if self.tier == "info" else 2
        avail_text_w = max(80, w - (2 * self._pad_x) - self._icon_size - self._icon_gap - 2)
        disp = self._wrap_text(self.full_text, avail_text_w, max_lines)
        self.display_text = disp

        n_lines = max(1, len(disp.splitlines()))
        pill_h = min(
            self._max_slot_h,
            max(self._icon_size + (2 * self._pad_y), (n_lines * self._line_h) + (2 * self._pad_y)),
        )
        canvas_h = max(self._max_slot_h, self.winfo_height() if self.winfo_height() > 10 else self._max_slot_h)
        y0 = max(0, (canvas_h - pill_h) // 2)

        photo = render_rounded_rect_photo(
            self,
            width=w,
            height=pill_h,
            radius=self._radius,
            fill=self._bg_hex,
            outline=self._border_hex,
            outline_width=1,
            parent_bg=self._parent_bg,
            supersample=3,
        )
        if photo is not None:
            self._bg_photo = photo
            self.create_image(0, y0, image=photo, anchor=tk.NW)
        else:
            self._bg_photo = None
            draw_round_rectangle(
                self,
                0,
                y0,
                max(2, w - 1),
                y0 + pill_h - 1,
                r=self._radius,
                fill=self._bg_hex,
                outline=self._border_hex,
                width=1,
            )

        # Left 16px icon (vertically centered with pill for 1 line, aligned near top line for 2 lines)
        icon_x = self._pad_x
        if n_lines == 1:
            icon_y = y0 + (pill_h - self._icon_size) // 2
        else:
            icon_y = y0 + self._pad_y + max(0, (self._line_h - self._icon_size) // 2)

        icon_photo = self._get_icon_photo(self.tier)
        if icon_photo is not None:
            self.create_image(icon_x, icon_y, image=icon_photo, anchor=tk.NW)
        else:
            cx = icon_x + self._icon_size // 2
            cy = icon_y + self._icon_size // 2
            glyph = "!" if self.tier == "hard" else "i"
            self.create_text(cx, cy, text=glyph, fill=self.icon_color, font=self._font, anchor=tk.CENTER)

        # Text (12px scaled, max 2 lines)
        text_x = self._pad_x + self._icon_size + self._icon_gap
        text_cy = y0 + pill_h // 2
        self.create_text(
            text_x,
            text_cy,
            text=disp,
            fill=self.text_color,
            font=self._font,
            anchor=tk.W,
            justify=tk.LEFT,
        )

    def cget(self, key: str) -> Any:
        if key == "text":
            return self.full_text
        if key == "fg":
            return self.text_color
        if key == "bg":
            return self._bg_hex
        return super().cget(key)


class GlassHelpBadge(tk.Canvas):
    """Crisp circular '?' inline help badge that explains technical settings in plain language on hover."""

    def __init__(
        self,
        parent: tk.Widget,
        help_text: str,
        *,
        parent_bg: str,
        size_px: int = 15,
        scale: Optional[float] = None,
    ):
        self._scale = float(scale) if scale is not None else get_dpi_scale(parent)
        self._sz = max(13, scale_px(size_px, scale=self._scale))
        self._parent_bg = parent_bg
        self.help_text = str(help_text or "")
        self._hovered = False
        self._photo_rest = None
        self._photo_hover = None

        super().__init__(
            parent,
            width=self._sz,
            height=self._sz,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="question_arrow",
            takefocus=False,
        )
        self._glyph_font = dialog_font(10, weight="bold", scale=self._scale)
        self._render_circle_photos()
        self._redraw()

        self.tooltip_obj = Tooltip(self, self.help_text, delay=120, wraplength=310)
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")

    def _render_circle_photos(self):
        try:
            from PIL import Image, ImageDraw, ImageTk

            ss = 4
            n = self._sz * ss
            bg_rgb = self.winfo_rgb(self._parent_bg)
            bg_rgba = (bg_rgb[0] >> 8, bg_rgb[1] >> 8, bg_rgb[2] >> 8, 255)
            for hover in (False, True):
                im = Image.new("RGBA", (n, n), bg_rgba)
                dr = ImageDraw.Draw(im, "RGBA")
                pad = ss // 2
                fill = (56, 189, 248, 42) if hover else (255, 255, 255, 16)
                outline = (56, 189, 248, 225) if hover else (165, 188, 218, 125)
                dr.ellipse((pad, pad, n - pad - 1, n - pad - 1), fill=fill, outline=outline, width=max(2, ss))
                ph = ImageTk.PhotoImage(im.resize((self._sz, self._sz), Image.Resampling.LANCZOS), master=self)
                if hover:
                    self._photo_hover = ph
                else:
                    self._photo_rest = ph
        except Exception:
            self._photo_rest = None
            self._photo_hover = None

    def _redraw(self):
        self.delete("all")
        ph = self._photo_hover if self._hovered else self._photo_rest
        if ph is not None:
            self.create_image(0, 0, image=ph, anchor=tk.NW)
        else:
            outline = THEME["accent_primary"] if self._hovered else THEME["text_muted"]
            self.create_oval(1, 1, self._sz - 2, self._sz - 2, outline=outline, width=1)
        fg = THEME["accent_glow"] if self._hovered else THEME["text_secondary"]
        self.create_text(
            self._sz // 2,
            self._sz // 2,
            text="?",
            fill=fg,
            font=self._glyph_font,
            anchor=tk.CENTER,
        )

    def _on_enter(self, _event=None):
        if not self._hovered:
            self._hovered = True
            self._redraw()

    def _on_leave(self, _event=None):
        if self._hovered:
            self._hovered = False
            self._redraw()

    def set_help_text(self, text: str):
        self.help_text = str(text or "")
        if hasattr(self, "tooltip_obj") and self.tooltip_obj is not None:
            self.tooltip_obj.set_text(self.help_text)



