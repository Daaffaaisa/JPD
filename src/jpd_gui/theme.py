"""
Design Tokens and Unified Theme for Just Press Download
High-precision dark utility theme crafted for Windows modern desktop.
"""

import os
import sys
import threading
import time
import math
from collections import OrderedDict, deque
from typing import Callable, Optional, Any
import tkinter as tk
from tkinter import ttk
import tkinter.font as tkfont

# Design Tokens — Just Press Download Final Redesign
THEME = {
    # Surfaces
    "bg_dark": "#0a0d14",              # Base canvas / window backdrop
    "surface": "#121722",              # Neutral opaque fallback for glass panels & modals
    "surface_alt": "#0e131d",          # Secondary inset panel surface
    "surface_canvas": "#0c1019",       # Table surface rgba(12,16,25,.66) composited on #0a0d14
    "input_bg": "#080b11",             # Sunken rgba(0,0,0,.25) input / source container
    # Ambient Mesh Orbs
    "mesh_sapphire": "#3678ff",        # Top-left blue orb rgba(54,120,255,.34)
    "mesh_violet": "#8c5aff",          # Bottom-right violet orb rgba(140,90,255,.28)
    "mesh_teal": "#14b8a6",            # Subtle center teal rgba(20,184,166,.11)
    # Glass Rims & Borders (rgba(255,255,255,.09) / subtle inner highlight)
    "glass_rim": "#eef2f8",
    "glass_refraction": "#56ccf2",
    "glass_border": "#222936",
    "glass_border_hover": "#56ccf2",
    "glass_shadow_ambient": "#030508",
    "glass_shadow_contact": "#05070c",
    "glass_shadow": "#04060a",
    # Focus Ring Tokens
    "focus_ring": "#56ccf2",
    "focus_ring_outer": "#173c4d",
    # Disabled State Tokens
    "disabled_text": "#596579",
    "disabled_bg": "#0b0f17",
    "disabled_border": "#19202c",
    # Borders & Dividers
    "border": "#202734",
    "border_light": "#2d3544",
    # Typography (WCAG AA+ over #0c1019 / #0a0d14)
    "text_primary": "#eef2f8",
    "text_secondary": "#aab5c7",
    "text_muted": "#8794aa",
    "text_tertiary": "#8794aa",
    "text_subtle": "#8794aa",
    "text_disabled": "#596579",
    # Single Accent (Cyan) & Semantics
    "accent_primary": "#56ccf2",
    "accent_hover": "#74d8f7",
    "accent_active": "#39b5dd",
    "accent_glow": "#56ccf2",
    "accent_fg": "#04141c",
    "secondary_bg": "#151b26",
    "secondary_hover": "#1d2534",
    "success": "#4fdc9a",
    "success_glow": "#4fdc9a",
    "warning": "#f6bd5a",
    "warning_surface": "#2c2212",
    "warning_border": "#f6bd5a",
    "warning_text": "#fbe5b8",
    # Destructive / Failed Action Tokens
    "danger": "#ff7a86",
    "danger_glow": "#ff7a86",
    "danger_surface": "#2f151e",
    "danger_hover": "#481c29",
    "danger_active": "#240f17",
    "danger_border": "#ff7a86",
    "danger_rim": "#ffb3ba",
    "danger_text": "#eef2f8",
    # Download Statuses
    "status_downloading": "#56ccf2",
    "status_completed": "#4fdc9a",
    "status_paused": "#f6bd5a",
    "status_failed": "#ff7a86",
    "status_queued": "#aab5c7",
    # Selected Row & Active Nav (rgba(86,204,242,.10-.12) + border rgba(.32-.34))
    "selected_fill": "#13232f",
    "selected_border": "#255063",
    "row_hover_fill": "#131924",
    "row_divider": "#181f2d",
    "nav_active_fill": "#152836",
    "nav_active_border": "#2b677d",
    # Component specifics
    "tree_bg": "#0c1019",
    "tree_fg": "#eef2f8",
    "tree_select": "#132533",
    "tree_heading_bg": "#0c1019",
    "tree_heading_fg": "#8794aa",
    "progress_bg": "#151b26",
    "progress_fill": "#56ccf2",
    "progress_stripe": "#8be0fa",
    "part_divider": "#ff7a86",
}

# RGBA Compositor Tokens
GLASS_FILL_RGBA = (255, 255, 255, 11)    # rgba(255,255,255,.045)
GLASS_BORDER_RGBA = (255, 255, 255, 23)  # rgba(255,255,255,.09)
TABLE_SURFACE_RGBA = (12, 16, 25, 168)   # rgba(12,16,25,.66)
SUNKEN_SURFACE_RGBA = (0, 0, 0, 64)      # rgba(0,0,0,.25)
MODAL_GLASS_RGBA = (15, 20, 32, 224)     # rgba(15,20,32,.88)
MODAL_BORDER_RGBA = (255, 255, 255, 26)  # rgba(255,255,255,.10)
# Two-Tier File Security Warning Banner Tokens
WARN_HARD_FILL_RGBA = (246, 189, 90, 26)    # rgba(246,189,90,.10)
WARN_HARD_BORDER_RGBA = (246, 189, 90, 77)  # rgba(246,189,90,.30)
WARN_INFO_FILL_RGBA = (255, 255, 255, 10)   # rgba(255,255,255,.04)
WARN_INFO_BORDER_RGBA = (255, 255, 255, 26) # rgba(255,255,255,.10)

# Radius Tokens
RADIUS_XS = 8
RADIUS_SM = 11
RADIUS_MD = 12
RADIUS_LG = 20
RADIUS_XL = 24
RADIUS_2XL = 28
RADIUS_PILL = 9999
RADIUS_PANEL = 20
RADIUS_BTN = 10
RADIUS_ROW = 12
RADIUS_TILE = 11

# Motion Tokens
MOTION_HOVER_MS = 160
MOTION_SPRING_TRAY = 0.22


def is_reduced_motion() -> bool:
    """Checks if the user prefers reduced motion (via env or settings)."""
    if os.environ.get("REDUCED_MOTION", "").lower() in ("1", "true", "yes"):
        return True
    try:
        from jpd_gui.settings import settings
        return bool(settings.get_reduced_motion())
    except Exception:
        return False


def is_opaque_mode() -> bool:
    """Checks if opaque mode (no glass transparency) is enabled."""
    if os.environ.get("OPAQUE_MODE", "").lower() in ("1", "true", "yes"):
        return True
    try:
        from jpd_gui.settings import settings
        return bool(settings.get_opaque_mode())
    except Exception:
        return False


def get_window_dpi(window: Any = None) -> int:
    """Returns the effective DPI for the window on Windows (e.g. 96=100%, 120=125%, 144=150%, 192=200%)."""
    if sys.platform == "win32":
        try:
            import ctypes
            user32 = ctypes.windll.user32
            target = window
            if target is not None and hasattr(target, "winfo_toplevel"):
                try:
                    top = target.winfo_toplevel()
                    # Unmapped/withdrawn Toplevels haven't been placed on their target monitor yet;
                    # inherit DPI from their mapped parent monitor so 2K/4K popups render razor-sharp.
                    if top is not None and not top.winfo_ismapped():
                        master = getattr(top, "master", None)
                        if master is not None and hasattr(master, "winfo_toplevel"):
                            parent_top = master.winfo_toplevel()
                            if parent_top is not None and parent_top is not top and parent_top.winfo_ismapped():
                                target = parent_top
                except Exception:
                    pass
            hwnd = 0
            if target and hasattr(target, "winfo_id"):
                raw_hwnd = target.winfo_id()
                if isinstance(raw_hwnd, int) and raw_hwnd > 0:
                    hwnd = raw_hwnd
            if hwnd > 0 and hasattr(user32, "GetDpiForWindow"):
                dpi = user32.GetDpiForWindow(hwnd)
                if dpi > 0:
                    return int(dpi)
            if hasattr(user32, "GetDpiForSystem"):
                dpi = user32.GetDpiForSystem()
                if dpi > 0:
                    return int(dpi)
        except Exception:
            pass
    return 96


def get_dpi_scale(window: Any = None) -> float:
    """Returns DPI scaling multiplier (1.0 = 100%, 1.25 = 125%, 1.5 = 150%)."""
    return get_window_dpi(window) / 96.0


def scale_px(val: int, window: Any = None, scale: Optional[float] = None) -> int:
    """Scales a pixel dimension safely according to monitor DPI scaling (125%/150%)."""
    s = scale if scale is not None else get_dpi_scale(window)
    return max(1, int(round(val * s)))


def get_widget_root_coords(widget: Any) -> tuple[int, int, int, int]:
    """Returns (root_x, root_y, win_w, win_h) relative to toplevel for aligned mesh slicing."""
    try:
        top = widget.winfo_toplevel()
        rx = max(0, widget.winfo_rootx() - top.winfo_rootx())
        ry = max(0, widget.winfo_rooty() - top.winfo_rooty())
        tw = int(top.winfo_width())
        th = int(top.winfo_height())
        if tw < 200 or th < 150:
            tw, th = 0, 0
        return rx, ry, tw, th
    except Exception:
        return 0, 0, 0, 0

# Typography selection: Inter / Segoe UI Variable Text with Windows ClearType hinting
FONT_DISPLAY = "Segoe UI Variable Display" if sys.platform == "win32" else "Inter"
FONT_FAMILY = "Segoe UI Variable Text" if sys.platform == "win32" else "Inter"
FONT_TITLE = (FONT_DISPLAY, 12, "bold")
FONT_HEADING = (FONT_DISPLAY, 10, "bold")
FONT_BODY = (FONT_FAMILY, 10)
FONT_SMALL = (FONT_FAMILY, 9)
FONT_CODE = ("Consolas", 10)
FONT_TABULAR = (FONT_FAMILY, 9)


def get_app_icon_path() -> Optional[str]:
    """Finds icon.ico path in project directories or bundled executable."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "icon.ico"))
        candidates.append(os.path.join(meipass, "..", "icon.ico"))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        candidates.append(os.path.join(exe_dir, "icon.ico"))
        candidates.append(os.path.join(exe_dir, "_internal", "icon.ico"))
    candidates.extend([
        os.path.abspath("icon.ico"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "icon.ico"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"),
    ])
    for p in candidates:
        if os.path.exists(p):
            return os.path.abspath(p)
    return None


def get_app_png_path() -> Optional[str]:
    """Finds icon.png path in project directories or bundled executable."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "icon.png"))
        candidates.append(os.path.join(meipass, "..", "icon.png"))
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        candidates.append(os.path.join(exe_dir, "icon.png"))
        candidates.append(os.path.join(exe_dir, "_internal", "icon.png"))
    candidates.extend([
        os.path.abspath("icon.png"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "icon.png"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png"),
    ])
    for p in candidates:
        if os.path.exists(p):
            return os.path.abspath(p)
    return None


_WIN32_HICON_CACHE: dict[tuple[str, int, int], int] = {}


def _apply_win32_native_icon(window: Any):
    """Binds the high-DPI multi-res .ico directly to the top-level Win32 window frame and class."""
    if sys.platform != "win32":
        return
    ico = get_app_icon_path()
    if not ico or not os.path.exists(ico):
        return

    try:
        import ctypes
        user32 = ctypes.windll.user32
        GA_ROOT = 2
        WM_SETICON = 0x0080
        GCLP_HICONSM = -34
        GCLP_HICON = -14
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010

        hwnd = window.winfo_id() if hasattr(window, "winfo_id") else 0
        if not isinstance(hwnd, int) or hwnd <= 0:
            return
        top_hwnd = user32.GetAncestor(hwnd, GA_ROOT)
        frame_hwnd = None
        if hasattr(window, "wm_frame"):
            try:
                raw_frame = window.wm_frame()
                if isinstance(raw_frame, str) and raw_frame:
                    frame_hwnd = int(raw_frame, 16)
            except Exception:
                frame_hwnd = None

        targets = set()
        for h in (frame_hwnd, top_hwnd, hwnd):
            if isinstance(h, int) and h > 0:
                targets.add(h)

        sm_w = user32.GetSystemMetrics(49) if hasattr(user32, "GetSystemMetrics") else 16
        sm_h = user32.GetSystemMetrics(50) if hasattr(user32, "GetSystemMetrics") else 16
        lg_w = user32.GetSystemMetrics(11) if hasattr(user32, "GetSystemMetrics") else 32
        lg_h = user32.GetSystemMetrics(12) if hasattr(user32, "GetSystemMetrics") else 32

        sm_key = (ico, int(sm_w), int(sm_h))
        lg_key = (ico, int(lg_w), int(lg_h))
        h_small = _WIN32_HICON_CACHE.get(sm_key, 0)
        if not h_small:
            h_small = int(user32.LoadImageW(None, ico, IMAGE_ICON, sm_w, sm_h, LR_LOADFROMFILE) or 0)
            if h_small:
                _WIN32_HICON_CACHE[sm_key] = h_small
        h_big = _WIN32_HICON_CACHE.get(lg_key, 0)
        if not h_big:
            h_big = int(user32.LoadImageW(None, ico, IMAGE_ICON, lg_w, lg_h, LR_LOADFROMFILE) or 0)
            if h_big:
                _WIN32_HICON_CACHE[lg_key] = h_big

        for target in targets:
            if h_small:
                user32.SendMessageW(target, WM_SETICON, 0, h_small)
                user32.SetClassLongPtrW(target, GCLP_HICONSM, h_small)
            if h_big:
                user32.SendMessageW(target, WM_SETICON, 1, h_big)
                user32.SetClassLongPtrW(target, GCLP_HICON, h_big)
    except Exception:
        pass


def _collect_win32_frame_handles(window: Any) -> list[int]:
    """Collects valid integer Win32 HWND candidates for a Tk/Toplevel window."""
    if sys.platform != "win32" or window is None or not hasattr(window, "winfo_id"):
        return []
    try:
        hwnd = window.winfo_id()
    except Exception:
        return []
    if not isinstance(hwnd, int) or hwnd <= 0:
        return []
    import ctypes
    user32 = ctypes.windll.user32
    candidates: list[int] = []
    if hasattr(window, "wm_frame"):
        try:
            raw_frame = window.wm_frame()
            if isinstance(raw_frame, str) and raw_frame and raw_frame != "0x0":
                fh = int(raw_frame, 16)
                if fh > 0:
                    candidates.append(fh)
        except Exception:
            pass
    try:
        top_hwnd = int(user32.GetAncestor(hwnd, 2) or 0)
        if top_hwnd > 0:
            candidates.append(top_hwnd)
    except Exception:
        pass
    try:
        parent_hwnd = int(user32.GetParent(hwnd) or 0)
        if parent_hwnd > 0:
            candidates.append(parent_hwnd)
    except Exception:
        pass
    candidates.append(hwnd)
    # Deduplicate preserving order (outer frame first)
    seen: set[int] = set()
    ordered: list[int] = []
    for h in candidates:
        if h > 0 and h not in seen:
            seen.add(h)
            ordered.append(h)
    return ordered


def _hex_to_win32_colorref(hex_col: str) -> Optional[int]:
    """Converts '#rrggbb' to Win32 COLORREF (0x00BBGGRR)."""
    if not isinstance(hex_col, str):
        return None
    h = hex_col.strip().lstrip("#")
    if len(h) != 6:
        return None
    try:
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
        return (b << 16) | (g << 8) | r
    except Exception:
        return None


def apply_dark_titlebar(
    window: Any,
    caption_color: Optional[str] = None,
    border_color: Optional[str] = None,
    text_color: Optional[str] = None,
) -> bool:
    """Enables Win32 DWM dark titlebar and, on Windows 11 (build >= 22000), blends caption,
    border, and text colors cleanly with the window surface (falling back safely on Win10)."""
    if sys.platform != "win32":
        return False
    handles = _collect_win32_frame_handles(window)
    if not handles:
        return False
    try:
        import ctypes
        dwmapi = getattr(ctypes.windll, "dwmapi", None)
        user32 = ctypes.windll.user32
        if not dwmapi:
            return False

        dark_val = ctypes.c_int(1)
        applied_ok = False
        applied_attrs: list[int] = []

        # Resolve colors for Windows 11 DWMWA_BORDER_COLOR (34), CAPTION_COLOR (35), TEXT_COLOR (36)
        win_bg = None
        if window is not None and hasattr(window, "cget"):
            try:
                raw_bg = window.cget("bg")
                if isinstance(raw_bg, str) and raw_bg.startswith("#") and len(raw_bg.strip()) == 7:
                    win_bg = raw_bg.strip()
            except Exception:
                win_bg = None
        cap_hex = caption_color or getattr(window, "_dwm_caption_color", None) or win_bg or THEME["bg_dark"]
        bord_hex = border_color or getattr(window, "_dwm_border_color", None) or cap_hex
        txt_hex = text_color or getattr(window, "_dwm_text_color", None) or THEME["text_primary"]
        try:
            setattr(window, "_dwm_caption_color", cap_hex)
            setattr(window, "_dwm_border_color", bord_hex)
            setattr(window, "_dwm_text_color", txt_hex)
        except Exception:
            pass

        is_win11 = False
        try:
            is_win11 = sys.getwindowsversion().build >= 22000
        except Exception:
            is_win11 = False

        color_attrs: list[tuple[int, int]] = []
        if is_win11:
            c_cap = _hex_to_win32_colorref(cap_hex)
            c_bord = _hex_to_win32_colorref(bord_hex)
            c_txt = _hex_to_win32_colorref(txt_hex)
            if c_bord is not None:
                color_attrs.append((34, c_bord))
            if c_cap is not None:
                color_attrs.append((35, c_cap))
            if c_txt is not None:
                color_attrs.append((36, c_txt))

        desired_colors = (cap_hex, bord_hex, txt_hex) if color_attrs else None
        prev_colors = getattr(window, "_dwm_colors_applied", None)

        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOZORDER = 0x0004
        SWP_NOACTIVATE = 0x0010
        SWP_FRAMECHANGED = 0x0020
        RDW_INVALIDATE = 0x0001
        RDW_FRAME = 0x0400

        for h in handles:
            already_dark = False
            for check_attr in (20, 19):
                try:
                    cur_val = ctypes.c_int(0)
                    if dwmapi.DwmGetWindowAttribute(h, check_attr, ctypes.byref(cur_val), ctypes.sizeof(cur_val)) == 0 and cur_val.value == 1:
                        already_dark = True
                        applied_ok = True
                        applied_attrs.append(check_attr)
                        break
                except Exception:
                    continue

            attr_used = None
            for attr in (20, 19):
                try:
                    hr = dwmapi.DwmSetWindowAttribute(h, attr, ctypes.byref(dark_val), ctypes.sizeof(dark_val))
                    if hr == 0:
                        attr_used = attr
                        applied_ok = True
                        break
                except Exception:
                    continue

            win11_applied = False
            for c_attr, c_ref in color_attrs:
                try:
                    cref_val = ctypes.c_uint32(c_ref)
                    if dwmapi.DwmSetWindowAttribute(h, c_attr, ctypes.byref(cref_val), ctypes.sizeof(cref_val)) == 0:
                        win11_applied = True
                except Exception:
                    continue

            if attr_used is not None:
                if attr_used not in applied_attrs:
                    applied_attrs.append(attr_used)
                needs_redraw = (not already_dark) or (win11_applied and desired_colors != prev_colors)
                if needs_redraw:
                    try:
                        if hasattr(user32, "IsWindowVisible") and user32.IsWindowVisible(h):
                            user32.SetWindowPos(
                                h,
                                0,
                                0,
                                0,
                                0,
                                0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED,
                            )
                            if hasattr(user32, "RedrawWindow"):
                                user32.RedrawWindow(h, None, None, RDW_FRAME | RDW_INVALIDATE)
                    except Exception:
                        pass

        try:
            setattr(window, "_dark_titlebar_attr_applied", applied_attrs[0] if applied_attrs else None)
            setattr(window, "_dark_titlebar_applied", bool(applied_ok))
            if desired_colors is not None:
                setattr(window, "_dwm_colors_applied", desired_colors)
        except Exception:
            pass
        return applied_ok
    except Exception:
        return False


def bind_dark_titlebar_lifecycle(window: Any):
    """Keeps DWM dark titlebar active on initial map, restore from minimize, and tray restore."""
    if sys.platform != "win32" or window is None:
        return
    if getattr(window, "_dark_titlebar_bound", False):
        return
    try:
        setattr(window, "_dark_titlebar_bound", True)
        setattr(window, "_dark_titlebar_after_id", None)
        setattr(window, "_dark_titlebar_init_id", None)
        setattr(window, "_dark_titlebar_idle_id", None)

        def _cancel_dark_titlebar(event=None):
            if event is not None and getattr(event, "widget", None) is not window:
                return
            for attr in ("_dark_titlebar_after_id", "_dark_titlebar_init_id", "_dark_titlebar_idle_id"):
                aid = getattr(window, attr, None)
                if aid is not None and hasattr(window, "after_cancel"):
                    try:
                        window.after_cancel(aid)
                    except Exception:
                        pass
                setattr(window, attr, None)

        def _deferred_apply():
            try:
                setattr(window, "_dark_titlebar_after_id", None)
                setattr(window, "_dark_titlebar_init_id", None)
                setattr(window, "_dark_titlebar_idle_id", None)
                if hasattr(window, "winfo_exists") and window.winfo_exists():
                    apply_dark_titlebar(window)
            except Exception:
                pass

        def _reapply(event=None):
            # Bindings on a Tk/Toplevel propagate to child widgets; filter strictly to window itself.
            if event is not None and getattr(event, "widget", None) is not window:
                return
            apply_dark_titlebar(window)
            try:
                if hasattr(window, "after"):
                    prev_id = getattr(window, "_dark_titlebar_after_id", None)
                    if prev_id is not None and hasattr(window, "after_cancel"):
                        try:
                            window.after_cancel(prev_id)
                        except Exception:
                            pass
                    setattr(window, "_dark_titlebar_after_id", window.after(30, _deferred_apply))
            except Exception:
                pass

        if hasattr(window, "bind"):
            window.bind("<Map>", _reapply, add="+")
            window.bind("<Destroy>", _cancel_dark_titlebar, add="+")
        if hasattr(window, "after_idle"):
            setattr(window, "_dark_titlebar_idle_id", window.after_idle(_deferred_apply))
        if hasattr(window, "after"):
            setattr(window, "_dark_titlebar_init_id", window.after(40, _deferred_apply))
    except Exception:
        pass


def apply_window_icon(window: Any):
    """Sets the custom 3D icon.ico and icon.png for the given window (Tk or Toplevel)."""
    bind_dark_titlebar_lifecycle(window)
    ico = get_app_icon_path()
    png = get_app_png_path()

    # 1. Tkinter standard iconphoto with multiple resolutions (16x16, 24x24, 32x32, 48x48)
    if png and os.path.exists(png) and not getattr(window, "_icon_photo_applied", False):
        try:
            from PIL import Image, ImageTk
            with Image.open(png) as img:
                master_w = window if isinstance(window, (tk.Tk, tk.Toplevel)) else None
                p16 = ImageTk.PhotoImage(img.resize((16, 16), Image.Resampling.LANCZOS), master=master_w)
                p24 = ImageTk.PhotoImage(img.resize((24, 24), Image.Resampling.LANCZOS), master=master_w)
                p32 = ImageTk.PhotoImage(img.resize((32, 32), Image.Resampling.LANCZOS), master=master_w)
                p48 = ImageTk.PhotoImage(img.resize((48, 48), Image.Resampling.LANCZOS), master=master_w)
            window.iconphoto(True, p16, p24, p32, p48)  # type: ignore[arg-type]
            setattr(window, "_app_icon_photo", p32)
            setattr(window, "_app_icon_photos", (p16, p24, p32, p48))
            setattr(window, "_icon_photo_applied", True)
        except Exception:
            pass

    # 2. Windows native title bar icon via iconbitmap and direct WM_SETICON
    if ico and os.path.exists(ico):
        try:
            if isinstance(window, tk.Tk):
                try:
                    window.iconbitmap(default=ico)
                except Exception:
                    window.iconbitmap(ico)
            else:
                window.iconbitmap(ico)
        except Exception:
            pass

        # Immediate and staged deferred applications so newly created DWM frames receive the icon
        _apply_win32_native_icon(window)
        try:
            for aid in getattr(window, "_win_icon_after_ids", ()):
                try:
                    window.after_cancel(aid)
                except Exception:
                    pass

            def _apply_icon_deferred():
                try:
                    if hasattr(window, "winfo_exists") and window.winfo_exists():
                        _apply_win32_native_icon(window)
                except Exception:
                    pass

            ids = (
                window.after(50, _apply_icon_deferred),
                window.after(250, _apply_icon_deferred),
            )
            setattr(window, "_win_icon_after_ids", ids)
            if not getattr(window, "_win_icon_destroy_bound", False) and hasattr(window, "bind"):
                setattr(window, "_win_icon_destroy_bound", True)

                def _cancel_win_icon(event=None):
                    if event is not None and getattr(event, "widget", None) is not window:
                        return
                    for aid in getattr(window, "_win_icon_after_ids", ()):
                        try:
                            window.after_cancel(aid)
                        except Exception:
                            pass
                    setattr(window, "_win_icon_after_ids", ())

                window.bind("<Destroy>", _cancel_win_icon, add="+")
        except Exception:
            pass


def apply_theme_to_toplevel(top: tk.Toplevel, width: int, height: int, title: str):
    """Sets standard background, icon, and centered geometry for a modal or dialog."""
    top.title(title)
    top.geometry(f"{width}x{height}")
    top.resizable(False, False)
    top.configure(bg=THEME["surface"])
    apply_window_icon(top)

    top.update_idletasks()
    try:
        screen_w = top.winfo_screenwidth()
        screen_h = top.winfo_screenheight()
        x = max(0, (screen_w - width) // 2)
        y = max(0, (screen_h - height) // 2)
        top.geometry(f"{width}x{height}+{x}+{y}")
        top.deiconify()
        top.lift()
        top.focus_force()
    except Exception:
        pass


class Tooltip:
    """Lightweight tooltip appearing on hover after a delay, with optional wrapping and screen clamping."""

    def __init__(self, widget: tk.Widget, text: str, delay: int = 400, wraplength: int = 320):
        self.widget = widget
        self.text = text
        self.delay = delay
        self.wraplength = wraplength
        self.tip_window: Optional[tk.Toplevel] = None
        self.id_after: Optional[str] = None
        setattr(widget, "tooltip_obj", self)

        self.widget.bind("<Enter>", self._on_enter, add="+")
        self.widget.bind("<Leave>", self._on_leave, add="+")
        self.widget.bind("<ButtonPress>", self._on_leave, add="+")
        self.widget.bind("<ButtonPress-1>", self._on_leave, add="+")
        self.widget.bind("<ButtonPress-3>", self._on_leave, add="+")
        self.widget.bind("<Destroy>", lambda e=None: self._on_leave() if (e is None or getattr(e, "widget", None) is self.widget) else None, add="+")

    def _on_enter(self, event=None):
        self._cancel()
        self.id_after = self.widget.after(self.delay, self._show)

    def _on_leave(self, event=None):
        self._cancel()
        self._hide()

    def set_text(self, text: str):
        self.text = text
        if self.tip_window:
            for child in self.tip_window.winfo_children():
                if isinstance(child, tk.Label):
                    child.config(text=text)

    def _cancel(self):
        if self.id_after:
            try:
                self.widget.after_cancel(self.id_after)
            except Exception:
                pass
            self.id_after = None

    def _show(self):
        if self.tip_window or not self.text:
            return
        try:
            wx = self.widget.winfo_rootx()
            wy = self.widget.winfo_rooty()
            ww = self.widget.winfo_width()
            wh = self.widget.winfo_height()
            x = wx + (ww // 2)
            y = wy + wh + 6
        except Exception:
            return

        self.tip_window = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        try:
            tw.attributes("-topmost", True)
        except Exception:
            pass
        tw.configure(bg=THEME["border"])

        try:
            s = get_window_dpi(self.widget) / 96.0
        except Exception:
            s = 1.0
        lbl_kw: dict[str, Any] = {
            "text": self.text,
            "background": THEME["surface"],
            "foreground": THEME["text_primary"],
            "font": dialog_font(12, scale=s),
            "padx": scale_px(10, scale=s),
            "pady": scale_px(6, scale=s),
            "relief": tk.FLAT,
            "justify": tk.LEFT,
            "anchor": tk.W,
        }
        if self.wraplength and self.wraplength > 0:
            lbl_kw["wraplength"] = max(180, int(round(self.wraplength * s)))

        lbl = tk.Label(tw, **lbl_kw)
        lbl.pack(padx=1, pady=1)

        try:
            tw.update_idletasks()
            tip_w = tw.winfo_reqwidth()
            tip_h = tw.winfo_reqheight()
            scr_w = tw.winfo_screenwidth()
            scr_h = tw.winfo_screenheight()
            if x + tip_w > scr_w - 10:
                x = max(10, scr_w - tip_w - 10)
            if y + tip_h > scr_h - 10:
                y = max(10, wy - tip_h - 6)
        except Exception:
            pass
        tw.wm_geometry(f"+{int(x)}+{int(y)}")

    def _hide(self):
        if self.tip_window:
            try:
                self.tip_window.destroy()
            except Exception:
                pass
            self.tip_window = None


def round_rectangle_points(x1: int, y1: int, x2: int, y2: int, r: int = 8) -> list[int]:
    """Computes polygon control points for a smooth rounded rectangle."""
    r = max(0, min(r, abs(x2 - x1) // 2, abs(y2 - y1) // 2))
    return [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]


def draw_round_rectangle(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, r: int = 8, fill: str = "", outline: str = "", width: int = 1, **kwargs):
    """Draws a smooth anti-aliased rounded rectangle on a Tkinter Canvas."""
    points = round_rectangle_points(x1, y1, x2, y2, r)
    return canvas.create_polygon(points, fill=fill, outline=outline, width=width, smooth=True, **kwargs)


def dialog_font(
    size_px: int,
    weight: str = "normal",
    semibold: bool = False,
    display: bool = False,
    mono: bool = False,
    scale: float = 1.0,
) -> tuple[Any, ...]:
    """Returns a pixel-exact scaled font spec matching mockup pixel typography."""
    px = -scale_px(size_px, scale=scale)
    if mono:
        fam = "Consolas" if sys.platform == "win32" else "monospace"
        return (fam, px) if weight == "normal" else (fam, px, weight)
    if semibold and sys.platform == "win32":
        return ("Segoe UI Variable Text Semibold", px)
    if display:
        fam = FONT_DISPLAY
    else:
        fam = FONT_FAMILY
    return (fam, px) if weight == "normal" else (fam, px, weight)


_ROUNDED_RECT_PIL_CACHE: "OrderedDict[tuple[Any, ...], Any]" = OrderedDict()
_CHECK_BADGE_PIL_CACHE: "OrderedDict[tuple[Any, ...], Any]" = OrderedDict()


def parse_rgba(color: Any, default_alpha: int = 255) -> tuple[int, int, int, int]:
    """Parses '#rrggbb', '#rrggbbaa', or (r, g, b[, a]) into an (r, g, b, a) tuple (0..255)."""
    if isinstance(color, (tuple, list)):
        if len(color) >= 4:
            a = color[3]
            a_int = int(round(a * 255)) if isinstance(a, float) and a <= 1.0 else int(a)
            return (int(color[0]), int(color[1]), int(color[2]), max(0, min(255, a_int)))
        if len(color) == 3:
            return (int(color[0]), int(color[1]), int(color[2]), max(0, min(255, int(default_alpha))))
    if isinstance(color, str) and color.strip():
        h = color.strip().lstrip("#")
        if len(h) == 6:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), max(0, min(255, int(default_alpha))))
        if len(h) == 8:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16))
    return (0, 0, 0, 0)


def composite_rgba_hex(fg_color: Any, bg_hex: str) -> str:
    """Alpha-composites `fg_color` onto opaque `bg_hex` and returns '#rrggbb'."""
    r, g, b, a = parse_rgba(fg_color)
    br, bg_c, bb, _ = parse_rgba(bg_hex)
    alpha = max(0.0, min(1.0, a / 255.0))
    return (
        f"#{max(0, min(255, round(r * alpha + br * (1.0 - alpha)))):02x}"
        f"{max(0, min(255, round(g * alpha + bg_c * (1.0 - alpha)))):02x}"
        f"{max(0, min(255, round(b * alpha + bb * (1.0 - alpha)))):02x}"
    )


def render_rounded_rect_pil(
    width: int,
    height: int,
    radius: int,
    fill: Any = None,
    outline: Any = None,
    outline_width: int = 1,
    inset: int = 0,
    outer_ring: Any = None,
    outer_ring_width: int = 2,
    outer_gap_color: Any = None,
    parent_bg: Optional[str] = None,
    supersample: Optional[int] = None,
) -> Any:
    """Renders an anti-aliased rounded rectangle via 2x-4x LANCZOS supersampling."""
    from PIL import Image, ImageDraw

    w = max(4, int(width))
    h = max(4, int(height))
    ss = int(supersample) if supersample is not None else (4 if min(w, h) <= 48 else 3)
    ss = max(2, min(4, ss))

    fill_t = parse_rgba(fill) if fill is not None and fill != "" else (0, 0, 0, 0)
    out_t = parse_rgba(outline) if outline is not None and outline != "" else (0, 0, 0, 0)
    ring_t = parse_rgba(outer_ring) if outer_ring is not None and outer_ring != "" else (0, 0, 0, 0)
    gap_t = parse_rgba(outer_gap_color) if outer_gap_color is not None and outer_gap_color != "" else (0, 0, 0, 0)
    bg_t = parse_rgba(parent_bg)[:3] if parent_bg else None

    key = (w, h, int(radius), fill_t, out_t, int(outline_width), int(inset), ring_t, int(outer_ring_width), gap_t, bg_t, ss)
    cached = _ROUNDED_RECT_PIL_CACHE.get(key)
    if cached is not None:
        _ROUNDED_RECT_PIL_CACHE.move_to_end(key)
        return cached

    if bg_t is not None:
        bg_hex = f"#{bg_t[0]:02x}{bg_t[1]:02x}{bg_t[2]:02x}"
        fill_draw = parse_rgba(composite_rgba_hex(fill_t, bg_hex), 255) if 0 < fill_t[3] < 255 else fill_t
        out_draw = parse_rgba(composite_rgba_hex(out_t, bg_hex), 255) if 0 < out_t[3] < 255 else out_t
    else:
        fill_draw = fill_t
        out_draw = out_t

    sw, sh = w * ss, h * ss
    ov = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    if ring_t[3] > 0:
        rw = max(1, int(outer_ring_width)) * ss
        r_ring = min((min(w, h) - 2) // 2, max(2, int(radius) + 1)) * ss
        d.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=r_ring, outline=ring_t, width=rw)

    ins = max(0, int(inset)) * ss
    x1, y1 = ins, ins
    x2, y2 = max(ins + 2, sw - ins - 1), max(ins + 2, sh - ins - 1)
    if gap_t[3] > 0 and ring_t[3] > 0 and ins >= 2 * ss:
        g = max(1, ins - ss)
        r_gap = min((min(w, h) - 4) // 2, max(2, int(radius))) * ss
        d.rounded_rectangle([g, g, sw - g - 1, sh - g - 1], radius=r_gap, fill=gap_t)

    inner_min = max(4, min(w - 2 * max(0, int(inset)), h - 2 * max(0, int(inset))))
    r_main = max(1, min(int(radius), (inner_min - 2) // 2)) * ss
    ow_s = max(1, int(outline_width)) * ss if out_draw[3] > 0 else 0
    d.rounded_rectangle(
        [x1, y1, x2, y2],
        radius=r_main,
        fill=fill_draw if fill_draw[3] > 0 else None,
        outline=out_draw if ow_s > 0 else None,
        width=ow_s,
    )

    if bg_t is not None:
        base = Image.new("RGB", (sw, sh), bg_t)
        base.paste(ov, (0, 0), mask=ov.getchannel("A"))
        out_im = base.resize((w, h), Image.Resampling.LANCZOS)
    else:
        out_im = ov.resize((w, h), Image.Resampling.LANCZOS)

    _ROUNDED_RECT_PIL_CACHE[key] = out_im
    if len(_ROUNDED_RECT_PIL_CACHE) > 192:
        _ROUNDED_RECT_PIL_CACHE.popitem(last=False)
    return out_im


def render_rounded_rect_photo(canvas: tk.Widget, **kwargs) -> Optional[Any]:
    """Creates a Tk PhotoImage bound to `canvas` from `render_rounded_rect_pil`."""
    try:
        from PIL import ImageTk
        im = render_rounded_rect_pil(**kwargs)
        return ImageTk.PhotoImage(im, master=canvas)
    except Exception:
        return None


def is_keyboard_focus_visible(widget: Any) -> bool:
    """Returns True when focus ring should render (keyboard nav active, or no tracker on top)."""
    try:
        top = widget.winfo_toplevel()
        if hasattr(top, "_focus_visible_keyboard"):
            return bool(getattr(top, "_focus_visible_keyboard", False))
    except Exception:
        pass
    return True


def mark_focus_visible(top: Any, visible: bool, refresh_widget: Any = None):
    """Updates `_focus_visible_keyboard` on `top` and redraws the focused widget."""
    try:
        setattr(top, "_focus_visible_keyboard", bool(visible))
        w = refresh_widget if refresh_widget is not None else top.focus_get()
        if w is not None and w.winfo_exists():
            ref_cb = getattr(w, "_focus_refresh", None)
            if callable(ref_cb):
                ref_cb()
            elif hasattr(w, "_on_focus"):
                w._on_focus(True)
            elif hasattr(w, "_draw_box"):
                w._draw_box()
            elif hasattr(w, "_redraw"):
                w._redraw()
    except Exception:
        pass


def render_check_badge_pil(
    size: int = 44,
    fill_rgba: Any = (79, 220, 154, 36),
    border_rgba: Any = (79, 220, 154, 87),
    check_color: Any = None,
    check_size: int = 22,
    parent_bg: Optional[str] = None,
) -> Any:
    """Renders a 4x supersampled emerald circle check badge with centered checkmark."""
    from PIL import Image, ImageDraw

    sz = max(20, int(size))
    ss = 4
    fill_t = parse_rgba(fill_rgba)
    bord_t = parse_rgba(border_rgba)
    chk_t = parse_rgba(check_color or THEME["success"], 255)
    bg_t = parse_rgba(parent_bg)[:3] if parent_bg else None

    key = (sz, fill_t, bord_t, chk_t, int(check_size), bg_t)
    cached = _CHECK_BADGE_PIL_CACHE.get(key)
    if cached is not None:
        _CHECK_BADGE_PIL_CACHE.move_to_end(key)
        return cached

    s = sz * ss
    ov = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)

    if bg_t is not None:
        bg_hex = f"#{bg_t[0]:02x}{bg_t[1]:02x}{bg_t[2]:02x}"
        fill_draw = parse_rgba(composite_rgba_hex(fill_t, bg_hex), 255)
        bord_draw = parse_rgba(composite_rgba_hex(bord_t, bg_hex), 255)
    else:
        fill_draw = fill_t
        bord_draw = bord_t

    d.ellipse([0, 0, s - 1, s - 1], fill=fill_draw, outline=bord_draw, width=ss)

    cs = max(8, int(check_size)) * ss
    ox = (s - cs) / 2.0
    oy = (s - cs) / 2.0
    pts = [
        (ox + cs * 0.22, oy + cs * 0.53),
        (ox + cs * 0.42, oy + cs * 0.73),
        (ox + cs * 0.79, oy + cs * 0.30),
    ]
    sw_chk = max(2 * ss, round(cs * 0.11))
    d.line(pts, fill=chk_t, width=sw_chk, joint="curve")
    cap_r = sw_chk / 2.0
    for px, py in pts:
        d.ellipse([px - cap_r, py - cap_r, px + cap_r, py + cap_r], fill=chk_t)

    if bg_t is not None:
        base = Image.new("RGB", (s, s), bg_t)
        base.paste(ov, (0, 0), mask=ov.getchannel("A"))
        out_im = base.resize((sz, sz), Image.Resampling.LANCZOS)
    else:
        out_im = ov.resize((sz, sz), Image.Resampling.LANCZOS)

    _CHECK_BADGE_PIL_CACHE[key] = out_im
    if len(_CHECK_BADGE_PIL_CACHE) > 48:
        _CHECK_BADGE_PIL_CACHE.popitem(last=False)
    return out_im


def draw_liquid_glass_panel(
    canvas: tk.Canvas,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    r: int = RADIUS_LG,
    fill: str = THEME["surface"],
    border: str = THEME["glass_border"],
    rim_highlight: str = THEME["glass_rim"],
    refraction: str = THEME["glass_refraction"],
    shadow: bool = True,
    width: int = 1,
    tags: str = "",
) -> list[int]:
    """Draws a modern Apple Liquid Glass panel with multi-layer shadow, frosted body,
    curved top specular highlight rim following the corner radius (fading at ends),
    and bottom refraction glow matching curvature."""
    item_ids = []
    t_arg = (tags,) if tags else ()
    # 1. Soft layered ambient drop shadow
    if shadow:
        s1 = draw_round_rectangle(canvas, x1, y1 + 4, x2, y2 + 4, r=r, fill=THEME["glass_shadow_ambient"], outline="", tags=t_arg)
        s2 = draw_round_rectangle(canvas, x1, y1 + 2, x2, y2 + 2, r=r, fill=THEME["glass_shadow_contact"], outline="", tags=t_arg)
        item_ids.extend([s1, s2])
    # 2. Main frosted glass body with structural border
    main_body = draw_round_rectangle(canvas, x1, y1, x2, y2, r=r, fill=fill, outline=border, width=width, tags=t_arg)
    item_ids.append(main_body)
    # 3. Curved top specular rim following corner radius with fade at ends
    if (x2 - x1) > (2 * r) and (y2 - y1) > 10:
        # Draw top rim as an arc hugging the top-left and top-right rounded corners
        # Left corner arc (90° to 180°)
        canvas.create_arc(
            x1, y1, x1 + 2 * r, y1 + 2 * r,
            start=90, extent=90, style=tk.ARC,
            outline=rim_highlight, width=1, tags=t_arg
        )
        # Right corner arc (0° to 90°)
        canvas.create_arc(
            x2 - 2 * r, y1, x2, y1 + 2 * r,
            start=0, extent=90, style=tk.ARC,
            outline=rim_highlight, width=1, tags=t_arg
        )
        # Straight segment across the flat top (fading towards ends via stipple)
        top_rim = canvas.create_line(
            x1 + r, y1 + 1, x2 - r, y1 + 1,
            fill=rim_highlight, width=1, tags=t_arg,
            stipple="gray25"  # subtle fade effect on the straight portion
        )
        item_ids.append(top_rim)
        # 4. Curved bottom refraction sheen matching corner radius with fade
        if refraction:
            # Left corner arc (180° to 270°)
            canvas.create_arc(
                x1, y2 - 2 * r, x1 + 2 * r, y2,
                start=180, extent=90, style=tk.ARC,
                outline=refraction, width=1, tags=t_arg
            )
            # Right corner arc (270° to 360°)
            canvas.create_arc(
                x2 - 2 * r, y2 - 2 * r, x2, y2,
                start=270, extent=90, style=tk.ARC,
                outline=refraction, width=1, tags=t_arg
            )
            bot_rim = canvas.create_line(
                x1 + r, y2 - 1, x2 - r, y2 - 1,
                fill=refraction, width=1, tags=t_arg,
                stipple="gray25"
            )
            item_ids.append(bot_rim)
    return item_ids


def draw_skeleton_shimmer(
    canvas: tk.Canvas,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    r: int = RADIUS_SM,
    phase: float = 0.5,
    base_color: str = "#111723",
    shimmer_color: str = "#1c2638",
    tags: str = "",
):
    """Draws a shimmering skeleton loader bar with animated specular wave."""
    t_arg = (tags,) if tags else ()
    draw_round_rectangle(canvas, x1, y1, x2, y2, r=r, fill=base_color, outline="", tags=t_arg)
    w = max(10, x2 - x1)
    shimmer_w = max(20, int(w * 0.35))
    offset = int(phase * (w + shimmer_w)) - shimmer_w
    sx1 = max(x1, x1 + offset)
    sx2 = min(x2, x1 + offset + shimmer_w)
    if sx2 > sx1:
        canvas.create_rectangle(sx1, y1, sx2, y2, fill=shimmer_color, outline="", tags=t_arg)


_HD_PIL_CACHE: dict[tuple[str, int], Any] = {}


def get_hd_icon_image(name: str, size: int = 15, dimmed: bool = False) -> Optional[Any]:
    """Generates and caches an anti-aliased, 4x supersampled vector HD PIL image."""
    if not name:
        return None
    key = (name, size, bool(dimmed))
    if key in _HD_PIL_CACHE:
        return _HD_PIL_CACHE[key]

    try:
        from PIL import Image, ImageDraw
        scale = 4
        s = size * scale
        im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)

        if name == "resume":  # Filled play triangle in status completed green
            d.polygon([(s * 0.24, s * 0.16), (s * 0.84, s * 0.50), (s * 0.24, s * 0.84)], fill=THEME["success"])
            d.line([(s * 0.24, s * 0.16), (s * 0.84, s * 0.50)], fill="#9ef0c8", width=max(1, int(s * 0.05)))
        elif name == "pause":  # Two crisp vertical bars
            w_bar = s * 0.20
            gap = s * 0.18
            r = s * 0.05
            x1 = (s - (w_bar * 2 + gap)) / 2
            d.rounded_rectangle([x1, s * 0.18, x1 + w_bar, s * 0.82], radius=r, fill=THEME["text_primary"])
            x2 = x1 + w_bar + gap
            d.rounded_rectangle([x2, s * 0.18, x2 + w_bar, s * 0.82], radius=r, fill=THEME["text_primary"])
        elif name == "add":  # Plus glyph in accent foreground
            lw = max(2, int(s * 0.13))
            d.line([(s * 0.5, s * 0.18), (s * 0.5, s * 0.82)], fill=THEME["accent_fg"], width=lw)
            d.line([(s * 0.18, s * 0.5), (s * 0.82, s * 0.5)], fill=THEME["accent_fg"], width=lw)
        elif name == "stop":  # Rounded square
            d.rounded_rectangle([s * 0.20, s * 0.20, s * 0.80, s * 0.80], radius=s * 0.10, outline=THEME["text_secondary"], width=max(2, int(s * 0.11)))
        elif name == "delete":  # Minimal outline trash bin in danger coral
            col = THEME["danger"]
            lw = max(2, int(s * 0.10))
            d.line([(s * 0.18, s * 0.26), (s * 0.82, s * 0.26)], fill=col, width=lw)
            d.rounded_rectangle([s * 0.38, s * 0.14, s * 0.62, s * 0.26], radius=s * 0.04, outline=col, width=lw)
            d.rounded_rectangle([s * 0.24, s * 0.26, s * 0.76, s * 0.86], radius=s * 0.08, outline=col, width=lw)
            d.line([(s * 0.42, s * 0.42), (s * 0.42, s * 0.72)], fill=col, width=max(1, int(s * 0.08)))
            d.line([(s * 0.58, s * 0.42), (s * 0.58, s * 0.72)], fill=col, width=max(1, int(s * 0.08)))
        elif name == "clear":  # Crisp checkmark
            lw = max(2, int(s * 0.12))
            d.line([(s * 0.18, s * 0.52), (s * 0.41, s * 0.75)], fill=THEME["text_secondary"], width=lw)
            d.line([(s * 0.41, s * 0.75), (s * 0.82, s * 0.26)], fill=THEME["text_secondary"], width=lw)
        elif name == "folder":  # Crisp outline folder
            lw = max(2, int(s * 0.10))
            col = THEME["text_secondary"]
            d.rounded_rectangle([s * 0.14, s * 0.26, s * 0.86, s * 0.80], radius=s * 0.09, outline=col, width=lw)
            d.polygon(
                [(s * 0.14, s * 0.34), (s * 0.14, s * 0.22), (s * 0.42, s * 0.22), (s * 0.50, s * 0.34)],
                outline=col,
                fill=col,
            )
        elif name == "settings":  # Crisp 8-tooth connected cogwheel gear silhouette
            col = THEME["text_secondary"]
            cx, cy = s * 0.5, s * 0.5
            r_ring = s * 0.27
            r_base = s * 0.23
            r_out = s * 0.44
            half_base = s * 0.085
            half_tip = s * 0.062
            for i in range(8):
                ang = i * math.pi / 4.0
                ca, sa = math.cos(ang), math.sin(ang)
                px_perp, py_perp = -sa, ca
                pts = [
                    (cx + r_base * ca - half_base * px_perp, cy + r_base * sa - half_base * py_perp),
                    (cx + r_base * ca + half_base * px_perp, cy + r_base * sa + half_base * py_perp),
                    (cx + r_out * ca + half_tip * px_perp, cy + r_out * sa + half_tip * py_perp),
                    (cx + r_out * ca - half_tip * px_perp, cy + r_out * sa - half_tip * py_perp),
                ]
                d.polygon(pts, fill=col)
            d.ellipse([cx - r_ring, cy - r_ring, cx + r_ring, cy + r_ring], fill=col)
            r_hole = s * 0.135
            d.ellipse([cx - r_hole, cy - r_hole, cx + r_hole, cy + r_hole], fill=(0, 0, 0, 0))
        elif name == "more":  # Double chevron
            lw = max(2, int(s * 0.12))
            d.line([(s * 0.28, s * 0.25), (s * 0.52, s * 0.50), (s * 0.28, s * 0.75)], fill=THEME["text_secondary"], width=lw)
            d.line([(s * 0.48, s * 0.25), (s * 0.72, s * 0.50), (s * 0.48, s * 0.75)], fill=THEME["text_secondary"], width=lw)
        elif name == "search":  # Crisp magnifying glass outline
            col = THEME["text_muted"]
            lw = max(2, int(s * 0.11))
            d.ellipse([s * 0.16, s * 0.16, s * 0.66, s * 0.66], outline=col, width=lw)
            d.line([(s * 0.60, s * 0.60), (s * 0.85, s * 0.85)], fill=col, width=max(2, int(s * 0.12)))
        elif name == "copy":  # Crisp two overlapping rounded sheets
            col = THEME["text_secondary"]
            lw = max(2, int(s * 0.10))
            d.rounded_rectangle([s * 0.34, s * 0.14, s * 0.84, s * 0.68], radius=s * 0.09, outline=col, width=lw)
            d.rounded_rectangle([s * 0.16, s * 0.32, s * 0.66, s * 0.86], radius=s * 0.09, fill=(18, 23, 34, 255), outline=col, width=lw)
        elif name == "close":  # Crisp close X
            col = THEME["text_secondary"]
            lw = max(2, int(s * 0.11))
            d.line([(s * 0.24, s * 0.24), (s * 0.76, s * 0.76)], fill=col, width=lw)
            d.line([(s * 0.76, s * 0.24), (s * 0.24, s * 0.76)], fill=col, width=lw)
        elif name == "link":  # Crisp diagonal interlocking chain link
            col = THEME["text_muted"]
            lw = max(2, int(s * 0.10))
            d.arc([s * 0.14, s * 0.42, s * 0.56, s * 0.84], 45, 225, fill=col, width=lw)
            d.line([(s * 0.20, s * 0.56), (s * 0.42, s * 0.34)], fill=col, width=lw)
            d.line([(s * 0.42, s * 0.78), (s * 0.64, s * 0.56)], fill=col, width=lw)
            d.arc([s * 0.44, s * 0.16, s * 0.86, s * 0.58], 225, 45, fill=col, width=lw)
            d.line([(s * 0.36, s * 0.44), (s * 0.58, s * 0.22)], fill=col, width=lw)
            d.line([(s * 0.58, s * 0.66), (s * 0.80, s * 0.44)], fill=col, width=lw)
            d.line([(s * 0.38, s * 0.62), (s * 0.62, s * 0.38)], fill=col, width=lw)
        elif name == "bolt":  # Crisp cyan lightning glyph
            col = THEME["accent_primary"]
            d.polygon(
                [
                    (s * 0.56, s * 0.12),
                    (s * 0.24, s * 0.54),
                    (s * 0.48, s * 0.54),
                    (s * 0.42, s * 0.88),
                    (s * 0.76, s * 0.44),
                    (s * 0.52, s * 0.44),
                ],
                fill=col,
            )
        elif name == "chevron_down":  # Crisp down disclosure chevron
            col = THEME["text_secondary"]
            lw = max(2, int(s * 0.12))
            d.line([(s * 0.24, s * 0.36), (s * 0.50, s * 0.64), (s * 0.76, s * 0.36)], fill=col, width=lw)
        elif name == "chevron_up":  # Crisp up disclosure chevron
            col = THEME["text_secondary"]
            lw = max(2, int(s * 0.12))
            d.line([(s * 0.24, s * 0.64), (s * 0.50, s * 0.36), (s * 0.76, s * 0.64)], fill=col, width=lw)
        elif name == "chevron_right":  # Crisp right disclosure chevron
            col = THEME["text_muted"]
            lw = max(2, int(s * 0.12))
            d.line([(s * 0.36, s * 0.24), (s * 0.64, s * 0.50), (s * 0.36, s * 0.76)], fill=col, width=lw)
        elif name == "check_dark":  # Crisp high-contrast dark checkmark inside cyan fills
            col = THEME["accent_fg"]
            lw = max(2, int(s * 0.15))
            d.line([(s * 0.22, s * 0.52), (s * 0.42, s * 0.74)], fill=col, width=lw)
            d.line([(s * 0.42, s * 0.74), (s * 0.78, s * 0.28)], fill=col, width=lw)
        elif name == "check":  # Emerald checkmark (copy success / positive feedback)
            col = THEME["success"]
            lw = max(2, int(s * 0.14))
            d.line([(s * 0.20, s * 0.52), (s * 0.42, s * 0.74)], fill=col, width=lw)
            d.line([(s * 0.42, s * 0.74), (s * 0.80, s * 0.26)], fill=col, width=lw)
        elif name == "pencil":  # Sleek diagonal pencil for inline rename hover affordance
            col = THEME["text_secondary"]
            lw = max(2, int(s * 0.10))
            d.polygon(
                [
                    (s * 0.68, s * 0.16),
                    (s * 0.84, s * 0.32),
                    (s * 0.34, s * 0.82),
                    (s * 0.18, s * 0.66),
                ],
                outline=col,
                width=lw,
            )
            d.polygon([(s * 0.18, s * 0.66), (s * 0.34, s * 0.82), (s * 0.14, s * 0.86)], fill=col)
            d.line([(s * 0.58, s * 0.26), (s * 0.74, s * 0.42)], fill=col, width=lw)
        elif name == "reset":  # Counter-clockwise rotating arrow for restoring initial filename
            col = THEME["text_secondary"]
            lw = max(2, int(s * 0.11))
            d.arc([s * 0.18, s * 0.18, s * 0.82, s * 0.82], 320, 220, fill=col, width=lw)
            d.polygon(
                [(s * 0.16, s * 0.20), (s * 0.16, s * 0.44), (s * 0.40, s * 0.40)],
                fill=col,
            )

        res = im.resize((size, size), Image.Resampling.LANCZOS)
        if dimmed:
            r_ch, g_ch, b_ch, a_ch = res.split()
            a_ch = a_ch.point(lambda p: int(p * 0.40))
            res.putalpha(a_ch)
        _HD_PIL_CACHE[key] = res
        return res
    except Exception:
        return None


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    clean = h.lstrip("#")
    if len(clean) == 3:
        clean = "".join([c * 2 for c in clean])
    return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r = max(0, min(255, int(rgb[0])))
    g = max(0, min(255, int(rgb[1])))
    b = max(0, min(255, int(rgb[2])))
    return f"#{r:02x}{g:02x}{b:02x}"


def interpolate_color(c1_hex: str, c2_hex: str, t: float) -> str:
    """Linearly interpolate between two hex color codes with factor t (0.0 to 1.0)."""
    factor = max(0.0, min(1.0, float(t)))
    r1, g1, b1 = hex_to_rgb(c1_hex)
    r2, g2, b2 = hex_to_rgb(c2_hex)
    r = int(r1 + (r2 - r1) * factor)
    g = int(g1 + (g2 - g1) * factor)
    b = int(b1 + (b2 - b1) * factor)
    return rgb_to_hex((r, g, b))


def render_button_rgba(
    w: int,
    h: int,
    r: int,
    kind: str,
    text: str,
    icon_name: Optional[str],
    state: str = "normal",
    dpi: int = 96,
    hovered: bool = False,
    fade_alpha: float = 1.0,
) -> Any:
    """Crisp RGBA button pill renderer matching RoundedButton tokens (shared across overlays and canvas panels)."""
    from PIL import Image, ImageDraw, ImageFont

    def _rgb(hx: str, a: int = 255) -> tuple[int, int, int, int]:
        c = hx.lstrip("#")
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), a)

    w = max(8, int(w))
    h = max(8, int(h))
    r = max(1, min(int(r), (min(w, h) - 2) // 2))
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    if state == "disabled":
        if kind == "danger":
            fill_c, border_c, fg_c, glint_c = _rgb("#13141d"), _rgb("#271b24"), _rgb("#77414b"), None
        else:
            fill_c, border_c, fg_c, glint_c = _rgb(THEME["disabled_bg"]), _rgb(THEME["disabled_border"]), _rgb(THEME["disabled_text"]), None
    elif kind == "primary":
        bg_hex = THEME["accent_hover"] if hovered else THEME["accent_primary"]
        bd_hex = THEME["accent_glow"] if hovered else THEME["accent_primary"]
        fill_c, border_c, fg_c, glint_c = _rgb(bg_hex), _rgb(bd_hex), _rgb(THEME["accent_fg"]), _rgb("#a7e8fb")
    elif kind == "danger":
        bg_hex = THEME["danger_hover"] if hovered else THEME["danger_surface"]
        bd_hex = THEME["danger_glow"] if hovered else THEME["danger_border"]
        fill_c, border_c, fg_c, glint_c = _rgb(bg_hex), _rgb(bd_hex), _rgb(THEME["danger_text"]), _rgb(THEME["danger_rim"])
    elif kind == "secondary_card":
        bg_hex = THEME["secondary_hover"] if hovered else THEME["secondary_bg"]
        bd_hex = THEME["accent_glow"] if hovered else THEME["glass_border"]
        fill_c, border_c, fg_c, glint_c = _rgb(bg_hex), _rgb(bd_hex), _rgb(THEME["text_primary"]), _rgb(THEME["border_light"])
    else:
        bg_hex = THEME["secondary_hover"] if hovered else THEME["surface"]
        bd_hex = THEME["accent_glow"] if hovered else THEME["glass_border"]
        fill_c, border_c, fg_c, glint_c = _rgb(bg_hex), _rgb(bd_hex), _rgb(THEME["text_primary"]), _rgb(THEME["border_light"])

    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=r, fill=fill_c, outline=border_c, width=1)
    if glint_c is not None and w > 2 * r + 4 and h > 10:
        d.line([r + 2, 2, w - r - 2, 2], fill=glint_c, width=1)

    icon_sz = 14 if kind == "secondary_card" else 15
    ic_im = get_hd_icon_image(icon_name, size=icon_sz, dimmed=(state == "disabled")) if icon_name else None
    pt_sz = 10 if kind == "primary" else (8 if kind == "secondary_card" else 9)
    px_sz = max(10, int(round(pt_sz * dpi / 72.0)))
    font_name = "segoeuib.ttf" if kind in ("primary", "secondary_card") else "segoeui.ttf"
    try:
        pil_font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", font_name), px_sz)
    except Exception:
        pil_font = ImageFont.load_default()

    tw = 0
    if text:
        bb = d.textbbox((0, 0), text, font=pil_font)
        tw = max(0, bb[2] - bb[0])

    if ic_im is not None and text:
        content_w = icon_sz + 6 + tw
        sx = max(8, (w - content_w) // 2)
        im.alpha_composite(ic_im, (sx, (h - icon_sz) // 2))
        d.text((sx + icon_sz + 6, h // 2), text, fill=fg_c, font=pil_font, anchor="lm")
    elif ic_im is not None:
        im.alpha_composite(ic_im, ((w - icon_sz) // 2, (h - icon_sz) // 2))
    elif text:
        d.text((w // 2, h // 2), text, fill=fg_c, font=pil_font, anchor="mm")

    if fade_alpha < 0.999:
        alpha_f = max(0.0, min(1.0, float(fade_alpha)))
        r_ch, g_ch, b_ch, a_ch = im.split()
        a_ch = a_ch.point(lambda p: int(p * alpha_f))
        im.putalpha(a_ch)
    return im


class RoundedButton(tk.Canvas):
    """Modern Apple Liquid Glass button with specular rim, refraction highlight,
    subtle drop shadow, and smooth animated hover glow."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Optional[Callable] = None,
        kind: str = "secondary",  # 'primary', 'secondary', 'danger', 'toolbar', 'ghost', 'ghost'
        width: Optional[int] = None,
        height: Optional[int] = None,
        padx: int = 12,
        pady: int = 5,
        radius: int = RADIUS_MD,
        tooltip: Optional[str] = None,
        icon: Optional[str] = None,
        font: Optional[Any] = None,
        surface_rgba: Optional[Any] = None,
        hover_rgba: Optional[Any] = None,
        border_rgba: Optional[Any] = None,
        specular: Optional[bool] = None,
        icon_size: Optional[int] = None,
        fg_color: Optional[str] = None,
        icon_side: str = "left",
    ):
        self.parent = parent
        self.text = text
        self.command = command
        self.kind = kind
        self.radius = radius
        self.padx = padx
        self.pady = pady
        self.state = "normal"
        self.custom_width = width
        self.custom_height = height
        self.icon = icon
        self.icon_size = max(10, int(icon_size)) if icon_size else scale_px(15, parent)
        self.icon_side = "right" if icon_side == "right" else "left"
        self._icon_ref: Optional[Any] = None
        self._bg_photo: Optional[Any] = None
        self._modal_ssaa = bool(
            (specular is False)
            or (surface_rgba is not None)
            or (hover_rgba is not None)
            or (border_rgba is not None)
            or (font is not None)
        )
        self._anim_id: Optional[str] = None
        self._glow_alpha: float = 0.0

        # Resolve parent background so canvas blends seamlessly
        if hasattr(parent, "cget"):
            try:
                self.bg_parent = parent.cget("bg")
            except Exception:
                self.bg_parent = THEME["surface"]
        else:
            self.bg_parent = THEME["surface"]

        if kind == "primary":
            self.bg_normal = THEME["accent_primary"]
            self.bg_hover = THEME["accent_hover"]
            self.bg_active = THEME["accent_active"]
            self.top_highlight = "" if self._modal_ssaa else "#a7e8fb"
            self.bot_shadow = THEME["glass_shadow_ambient"]
            self.border_col = THEME["accent_primary"]
            self.border_hover = THEME["accent_glow"]
            self.refraction_col = ""
            self.fg = THEME["accent_fg"]
            self.font = font or FONT_HEADING
        elif kind == "danger":
            self.bg_normal = THEME["danger_surface"]
            self.bg_hover = THEME["danger_hover"]
            self.bg_active = THEME["danger_active"]
            self.top_highlight = "" if specular is False else THEME["danger_rim"]
            self.bot_shadow = THEME["glass_shadow_ambient"]
            self.border_col = THEME["danger_border"]
            self.border_hover = THEME["danger_glow"]
            self.refraction_col = ""
            self.fg = THEME["danger_text"]
            self.font = font or FONT_BODY
        elif kind == "toolbar":
            self.bg_normal = THEME["surface"]
            self.bg_hover = THEME["secondary_hover"]
            self.bg_active = THEME["accent_active"]
            self.top_highlight = "" if specular is False else THEME["border_light"]
            self.bot_shadow = THEME["glass_shadow_ambient"]
            self.border_col = THEME["glass_border"]
            self.border_hover = THEME["accent_glow"]
            self.refraction_col = ""
            self.fg = THEME["text_primary"]
            self.font = font or FONT_BODY
        elif kind == "ghost":
            self.bg_normal = self.bg_parent
            self.bg_hover = composite_rgba_hex(hover_rgba, self.bg_parent) if hover_rgba else THEME["secondary_bg"]
            self.bg_active = THEME["surface_alt"]
            self.top_highlight = ""
            self.bot_shadow = ""
            self.border_col = self.bg_parent
            self.border_hover = THEME["glass_border"]
            self.refraction_col = ""
            self.fg = THEME["text_secondary"]
            self.font = font or FONT_BODY
        else:  # secondary
            if surface_rgba is not None:
                self.bg_normal = composite_rgba_hex(surface_rgba, self.bg_parent)
                self.bg_hover = composite_rgba_hex(hover_rgba or (255, 255, 255, 28), self.bg_parent)
                self.bg_active = composite_rgba_hex((255, 255, 255, 12), self.bg_parent)
                self.border_col = composite_rgba_hex(border_rgba or (255, 255, 255, 26), self.bg_parent)
                self.top_highlight = ""
            else:
                self.bg_normal = THEME["secondary_bg"]
                self.bg_hover = THEME["secondary_hover"]
                self.bg_active = "#0f141e"
                self.top_highlight = "" if specular is False else THEME["border_light"]
                self.border_col = THEME["border"]
            self.bot_shadow = THEME["glass_shadow_ambient"]
            self.border_hover = composite_rgba_hex((255, 255, 255, 46), self.bg_parent) if border_rgba is not None else THEME["accent_glow"]
            self.refraction_col = ""
            self.fg = THEME["text_primary"]
            self.font = font or FONT_BODY

        if fg_color:
            self.fg = fg_color

        try:
            font_obj = tkfont.Font(root=parent, font=self.font)
            self.text_w = font_obj.measure(self.text) if self.text else 0
            self.text_h = font_obj.metrics("linespace")
        except Exception:
            self.text_w = max(40, len(self.text) * 8) if self.text else 0
            self.text_h = 18

        icon_gap = scale_px(7, scale=get_dpi_scale(parent))
        icon_space = (self.icon_size + icon_gap) if self.icon else 0
        self.total_w = self.custom_width if self.custom_width else (self.text_w + icon_space + (self.padx * 2))
        self.total_h = self.custom_height if self.custom_height else max(28, self.text_h + (self.pady * 2))

        super().__init__(
            parent,
            width=self.total_w,
            height=self.total_h,
            bg=self.bg_parent,
            highlightthickness=0,
            cursor="hand2",
            takefocus=True,
        )

        self.is_focused = False
        self._explicit_takefocus = True
        self._draw(self.bg_normal)

        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<Button-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<FocusIn>", lambda e=None: self._on_focus(True), add="+")
        self.bind("<FocusOut>", lambda e=None: self._on_focus(False), add="+")
        # Keyboard activation
        self.bind("<space>", lambda e=None: self._on_space(), add="+")
        self.bind("<Return>", lambda e=None: self._on_space(), add="+")
        self.bind("<Destroy>", self._on_destroy_cleanup, add="+")

        self.tooltip_obj: Optional[Tooltip] = None
        if tooltip:
            self.tooltip_obj = Tooltip(self, tooltip)

    def set_tooltip(self, text: Optional[str]):
        if text:
            if self.tooltip_obj:
                self.tooltip_obj.set_text(text)
            else:
                self.tooltip_obj = Tooltip(self, text)
        else:
            if self.tooltip_obj:
                self.tooltip_obj.set_text("")

    def _get_icon_photo(self, icon_name: Optional[str], size: int = 15, dimmed: bool = False) -> Optional[Any]:
        if not icon_name:
            return None
        if not hasattr(self, "_icon_photos"):
            self._icon_photos = {}
        key = (icon_name, size, bool(dimmed))
        if key in self._icon_photos:
            return self._icon_photos[key]
        try:
            from PIL import ImageTk
            pil_img = get_hd_icon_image(icon_name, size, dimmed=dimmed)
            if pil_img:
                photo = ImageTk.PhotoImage(pil_img, master=self)
                self._icon_photos[key] = photo
                return photo
        except Exception:
            pass
        return None

    def _should_show_focus_ring(self) -> bool:
        if not getattr(self, "is_focused", False):
            return False
        return is_keyboard_focus_visible(self)

    def _draw(self, fill_color: str, is_pressed: bool = False, glow_alpha: float = 0.0):
        self.delete("all")
        w, h = self.total_w, self.total_h
        r = self.radius
        y_offset = 1 if is_pressed else 0

        border_active = interpolate_color(self.border_col, self.border_hover, glow_alpha) if glow_alpha > 0 else self.border_col
        show_focus = self._should_show_focus_ring()

        if not getattr(self, "_modal_ssaa", False):
            # Main-window buttons preserve 1:1 ResizeOverlay geometry & specular tokens
            if self.state == "disabled":
                if self.kind == "danger":
                    fill_color = "#13141d"
                    border_active = "#271b24"
                    text_fg = "#77414b"
                else:
                    fill_color = THEME["disabled_bg"]
                    border_active = THEME["disabled_border"]
                    text_fg = THEME["disabled_text"]
                draw_round_rectangle(self, 2, 2, w - 3, h - 3, r=r, fill=fill_color, outline=border_active, width=1)
            elif is_pressed:
                text_fg = self.fg
                draw_round_rectangle(self, 2, 3, w - 3, h - 2, r=r, fill=fill_color, outline=self.bot_shadow or border_active, width=1)
            else:
                text_fg = THEME["text_primary"] if (self.kind == "ghost" and glow_alpha > 0.35) else self.fg
                if self.bot_shadow:
                    draw_round_rectangle(self, 2, 3, w - 3, h - 1, r=r, fill=self.bot_shadow, outline="")
                    draw_round_rectangle(self, 2, 2, w - 3, h - 2, r=r, fill=THEME["glass_shadow_contact"], outline="")
                if show_focus:
                    draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=r + 1, fill="", outline=THEME["focus_ring"], width=2)
                elif glow_alpha > 0.05 and self.kind != "ghost":
                    draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=r + 1, fill="", outline=border_active, width=1)
                if self.kind != "ghost" or glow_alpha > 0.05:
                    draw_round_rectangle(self, 2, 2, w - 3, h - 3, r=r, fill=fill_color, outline=border_active, width=1)
                if self.top_highlight and w > 2 * r and h > 10:
                    self.create_line(r + 2, 3, w - r - 3, 3, fill=self.top_highlight, width=1)
                if self.refraction_col and w > 2 * r:
                    self.create_line(r + 3, h - 4, w - r - 4, h - 4, fill=self.refraction_col, width=1)
        else:
            if self.state == "disabled":
                if self.kind == "danger":
                    fill_draw = "#13141d"
                    border_draw = "#271b24"
                    text_fg = "#77414b"
                else:
                    fill_draw = THEME["disabled_bg"]
                    border_draw = THEME["disabled_border"]
                    text_fg = THEME["disabled_text"]
                ring_draw = None
                gap_draw = None
                inset = 0
            elif is_pressed:
                text_fg = self.fg
                fill_draw = fill_color
                border_draw = border_active if self.kind != "primary" else fill_color
                ring_draw = THEME["focus_ring"] if show_focus else None
                gap_draw = self.bg_parent if (show_focus and self.kind == "primary") else None
                inset = 3 if (show_focus and self.kind == "primary") else (2 if show_focus else 1)
            else:
                text_fg = THEME["text_primary"] if (self.kind == "ghost" and glow_alpha > 0.35) else self.fg
                if self.kind == "ghost" and glow_alpha <= 0.05:
                    fill_draw = None
                    border_draw = None
                else:
                    fill_draw = fill_color
                    border_draw = border_active if (getattr(self, "_force_border_draw", False) or self.kind != "primary") else ""
                ring_draw = THEME["focus_ring"] if show_focus else None
                gap_draw = self.bg_parent if (show_focus and self.kind == "primary") else None
                inset = 3 if (show_focus and self.kind == "primary") else (2 if show_focus else 0)

            photo = None
            if fill_draw or border_draw or ring_draw:
                outline_w = 2 if getattr(self, "_force_border_draw", False) else 1
                photo = render_rounded_rect_photo(
                    self,
                    width=w,
                    height=h,
                    radius=r,
                    fill=fill_draw,
                    outline=border_draw,
                    outline_width=outline_w,
                    inset=inset,
                    outer_ring=ring_draw,
                    outer_ring_width=2,
                    outer_gap_color=gap_draw,
                    parent_bg=self.bg_parent,
                    supersample=3,
                )
            if photo is not None:
                self._bg_photo = photo
                self.create_image(0, 0, image=photo, anchor=tk.NW)
            else:
                self._bg_photo = None
                if ring_draw:
                    draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=r + 1, fill="", outline=ring_draw, width=2)
                if fill_draw or border_draw:
                    draw_round_rectangle(
                        self,
                        inset,
                        inset,
                        max(inset + 2, w - inset - 1),
                        max(inset + 2, h - inset - 1),
                        r=r,
                        fill=fill_draw or "",
                        outline=border_draw or "",
                        width=1,
                    )

        # Icon and Text rendering
        icon_sz = getattr(self, "icon_size", 15)
        icon_photo = self._get_icon_photo(self.icon, size=icon_sz, dimmed=(self.state == "disabled")) if self.icon else None

        if icon_photo and self.text:
            gap = scale_px(6, scale=get_dpi_scale(self)) if getattr(self, "_modal_ssaa", False) else 6
            content_w = icon_sz + gap + self.text_w
            x_start = max(self.padx, (w - content_w) // 2)
            if getattr(self, "icon_side", "left") == "right":
                self.create_text(x_start, (h // 2) + y_offset, text=self.text, fill=text_fg, font=self.font, anchor=tk.W)
                self.create_image(x_start + self.text_w + gap + (icon_sz // 2), (h // 2) + y_offset, image=icon_photo)
            else:
                self.create_image(x_start + (icon_sz // 2), (h // 2) + y_offset, image=icon_photo)
                self.create_text(x_start + icon_sz + gap, (h // 2) + y_offset, text=self.text, fill=text_fg, font=self.font, anchor=tk.W)
            self._icon_ref = icon_photo
        elif icon_photo and not self.text:
            self.create_image(w // 2, (h // 2) + y_offset, image=icon_photo)
            self._icon_ref = icon_photo
        else:
            self.create_text(w // 2, (h // 2) + y_offset, text=self.text, fill=text_fg, font=self.font, anchor=tk.CENTER)

    def _on_focus(self, focused: bool):
        self.is_focused = focused
        self._draw(self.bg_hover if self._glow_alpha > 0.5 else self.bg_normal, glow_alpha=self._glow_alpha)

    def _animate_hover(self, target_hover: bool):
        if self._anim_id is not None:
            try:
                self.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None

        if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
            self._glow_alpha = 1.0 if target_hover else 0.0
            self._draw(self.bg_hover if target_hover else self.bg_normal, is_pressed=False, glow_alpha=self._glow_alpha)
            return

        total_steps = 4
        start_alpha = self._glow_alpha
        target_alpha = 1.0 if target_hover else 0.0

        def _step(step_idx: int):
            self._anim_id = None
            if not self.winfo_exists():
                return
            t = (step_idx + 1) / total_steps
            # Ease out deceleration
            p = 1.0 - (1.0 - t) ** 2
            self._glow_alpha = start_alpha + (target_alpha - start_alpha) * p
            cur_fill = interpolate_color(self.bg_normal, self.bg_hover, self._glow_alpha)
            self._draw(cur_fill, is_pressed=False, glow_alpha=self._glow_alpha)
            if step_idx + 1 < total_steps:
                self._anim_id = self.after(35, lambda: _step(step_idx + 1))

        _step(0)

    def _on_enter(self, e):
        if self.state != "disabled":
            self._animate_hover(True)

    def _on_leave(self, e):
        if self.state != "disabled":
            self._animate_hover(False)

    def _on_press(self, e):
        try:
            mark_focus_visible(self.winfo_toplevel(), False)
        except Exception:
            pass
        if self.state != "disabled":
            self._draw(self.bg_active, is_pressed=True, glow_alpha=1.0)

    def _on_release(self, e):
        if self.state != "disabled":
            self._draw(self.bg_hover, is_pressed=False, glow_alpha=self._glow_alpha)
            if self.command:
                self.command()

    def _on_space(self):
        if self.state != "disabled":
            guard = getattr(self, "_keyboard_guard", None)
            if guard is not None and guard():
                return "break"
            if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
                self._on_release(None)
                return "break"
            self._draw(self.bg_active, is_pressed=True, glow_alpha=1.0)
            # Simulate release after short delay
            prev = getattr(self, "_space_anim_id", None)
            if prev is not None:
                try:
                    self.after_cancel(prev)
                except Exception:
                    pass

            def _finish_space():
                self._space_anim_id = None
                try:
                    if self.winfo_exists():
                        self._on_release(None)
                except Exception:
                    pass

            self._space_anim_id = self.after(100, _finish_space)
            return "break"
        return "break"

    def _on_destroy_cleanup(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        for attr in ("_anim_id", "_space_anim_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def configure(self, cnf=None, **kwargs):
        if cnf:
            kwargs.update(cnf)
        self.config(**kwargs)

    def config(self, **kwargs):
        redraw_needed = False
        if "takefocus" in kwargs:
            self._explicit_takefocus = bool(kwargs["takefocus"])
        if "state" in kwargs:
            new_state = kwargs.pop("state")
            if new_state != self.state:
                self.state = new_state
                if new_state == "disabled":
                    if self._anim_id is not None:
                        try:
                            self.after_cancel(self._anim_id)
                        except Exception:
                            pass
                        self._anim_id = None
                    self._glow_alpha = 0.0
                eff_tf = False if self.state == "disabled" else bool(getattr(self, "_explicit_takefocus", True))
                super().config(cursor="hand2" if self.state != "disabled" else "arrow", takefocus=eff_tf)
                redraw_needed = True

        padx_changed = False
        if "padx" in kwargs:
            new_padx = int(kwargs.pop("padx"))
            if new_padx != self.padx:
                self.padx = new_padx
                padx_changed = True

        text_in = "text" in kwargs
        icon_in = "icon" in kwargs
        new_text = kwargs.pop("text") if text_in else self.text
        new_icon = kwargs.pop("icon") if icon_in else self.icon
        if (text_in and new_text != self.text) or (icon_in and new_icon != self.icon) or padx_changed:
            self.text = new_text
            self.icon = new_icon
            try:
                font_obj = tkfont.Font(root=self, font=self.font)
                self.text_w = font_obj.measure(self.text) if self.text else 0
            except Exception:
                self.text_w = max(40, len(self.text) * 8) if self.text else 0
            icon_space = (self.icon_size + 7) if self.icon else 0
            self.total_w = self.custom_width if self.custom_width else (self.text_w + icon_space + (self.padx * 2))
            super().config(width=self.total_w)
            redraw_needed = True

        if "command" in kwargs:
            self.command = kwargs.pop("command")
        if "tooltip" in kwargs:
            self.set_tooltip(kwargs.pop("tooltip"))
        if kwargs:
            super().config(**kwargs)
        if redraw_needed:
            if self.state != "disabled" and self._glow_alpha > 0.05:
                cur_fill = interpolate_color(self.bg_normal, self.bg_hover, self._glow_alpha)
                self._draw(cur_fill, glow_alpha=self._glow_alpha)
            else:
                self._draw(self.bg_normal, glow_alpha=0.0)

    def set_confirm_warning(self, armed: bool):
        """Switches button into/out of amber-bordered confirmation state for hard-tier warnings."""
        if not hasattr(self, "_saved_normal_style"):
            self._saved_normal_style = (
                self.bg_normal,
                self.bg_hover,
                self.bg_active,
                self.border_col,
                self.border_hover,
                self.fg,
            )
        self._confirm_warning_armed = bool(armed)
        if armed:
            self._force_border_draw = True
            self.bg_normal = composite_rgba_hex((246, 189, 90, 44), self.bg_parent)
            self.bg_hover = composite_rgba_hex((246, 189, 90, 64), self.bg_parent)
            self.bg_active = composite_rgba_hex((246, 189, 90, 30), self.bg_parent)
            self.border_col = THEME["warning"]
            self.border_hover = THEME["warning"]
            self.fg = THEME["text_primary"]
        else:
            self._force_border_draw = False
            (
                self.bg_normal,
                self.bg_hover,
                self.bg_active,
                self.border_col,
                self.border_hover,
                self.fg,
            ) = self._saved_normal_style
        if self.state != "disabled":
            self._draw(self.bg_hover if self._glow_alpha > 0.5 else self.bg_normal, glow_alpha=self._glow_alpha)
        else:
            self._draw(self.bg_normal, glow_alpha=0.0)

    def cget(self, key):
        if key == "text":
            return self.text
        if key == "state":
            return self.state
        if key == "command":
            return self.command
        if key == "icon":
            return self.icon
        if key == "tooltip":
            return self.tooltip_obj.text if self.tooltip_obj else ""
        return super().cget(key)


def create_modern_button(
    parent: tk.Widget,
    text: str,
    command: Optional[Callable] = None,
    kind: str = "secondary",  # 'primary', 'secondary', 'danger', 'toolbar', 'ghost'
    width: Optional[int] = None,
    height: Optional[int] = None,
    padx: int = 12,
    pady: int = 4,
    tooltip: Optional[str] = None,
    radius: int = RADIUS_MD,
    icon: Optional[str] = None,
    font: Optional[Any] = None,
    surface_rgba: Optional[Any] = None,
    hover_rgba: Optional[Any] = None,
    border_rgba: Optional[Any] = None,
    specular: Optional[bool] = None,
    icon_size: Optional[int] = None,
    fg_color: Optional[str] = None,
    icon_side: str = "left",
) -> RoundedButton:
    """Creates a tactile, beautifully styled rounded button with active hover animations."""
    return RoundedButton(
        parent=parent,
        text=text,
        command=command,
        kind=kind,
        width=width,
        height=height,
        padx=padx,
        pady=pady,
        radius=radius,
        tooltip=tooltip,
        icon=icon,
        font=font,
        surface_rgba=surface_rgba,
        hover_rgba=hover_rgba,
        border_rgba=border_rgba,
        specular=specular,
        icon_size=icon_size,
        fg_color=fg_color,
        icon_side=icon_side,
    )


def setup_global_ttk_theme():
    """Configures ttk styles for treeviews, notebooks, and progressbars to match dark mode."""
    style = ttk.Style()
    style.theme_use("clam")

    # Dark Treeview
    style.configure(
        "Treeview",
        background=THEME["tree_bg"],
        foreground=THEME["tree_fg"],
        fieldbackground=THEME["tree_bg"],
        rowheight=28,
        font=FONT_BODY,
        borderwidth=0,
        lightcolor=THEME["tree_bg"],
        darkcolor=THEME["tree_bg"],
        bordercolor=THEME["tree_bg"],
    )
    style.map(
        "Treeview",
        background=[("selected", THEME["tree_select"])],
        foreground=[("selected", "#ffffff")],
        lightcolor=[("!disabled", THEME["tree_bg"])],
        darkcolor=[("!disabled", THEME["tree_bg"])],
        bordercolor=[("!disabled", THEME["tree_bg"])],
    )

    # Treeview Headings (eliminating raw white/light gray bordercolor in clam)
    style.configure(
        "Treeview.Heading",
        background=THEME["tree_heading_bg"],
        foreground=THEME["tree_heading_fg"],
        font=FONT_HEADING,
        relief="flat",
        borderwidth=0,
        padding=[6, 4],
        lightcolor=THEME["tree_heading_bg"],
        darkcolor=THEME["tree_heading_bg"],
        bordercolor=THEME["tree_heading_bg"],
    )
    style.map(
        "Treeview.Heading",
        background=[("active", THEME["secondary_hover"])],
        lightcolor=[("!disabled", THEME["tree_heading_bg"])],
        darkcolor=[("!disabled", THEME["tree_heading_bg"])],
        bordercolor=[("!disabled", THEME["tree_heading_bg"])],
    )

    # Dark Scrollbar styling
    style.configure(
        "Vertical.TScrollbar",
        background=THEME["surface"],
        troughcolor=THEME["tree_bg"],
        bordercolor=THEME["tree_bg"],
        arrowcolor=THEME["text_secondary"],
        relief="flat",
        borderwidth=0,
    )
    style.map(
        "Vertical.TScrollbar",
        background=[("active", THEME["secondary_hover"]), ("!disabled", THEME["surface"])],
        troughcolor=[("!disabled", THEME["tree_bg"])],
        bordercolor=[("!disabled", THEME["tree_bg"])],
    )

    # Dark Notebook Tabs
    style.configure(
        "Options.TNotebook",
        background=THEME["surface"],
        borderwidth=0,
    )
    style.configure(
        "Options.TNotebook.Tab",
        background=THEME["surface_alt"],
        foreground=THEME["text_secondary"],
        padding=[14, 6],
        font=FONT_HEADING,
        borderwidth=0,
    )
    style.map(
        "Options.TNotebook.Tab",
        background=[("selected", THEME["surface"]), ("active", THEME["secondary_hover"])],
        foreground=[("selected", THEME["text_primary"]), ("active", "#ffffff")],
    )

    # Combobox Dark Theme
    style.configure(
        "TCombobox",
        fieldbackground=THEME["input_bg"],
        background=THEME["surface_alt"],
        foreground=THEME["text_primary"],
        selectbackground=THEME["tree_select"],
        selectforeground="#ffffff",
        arrowcolor=THEME["text_primary"],
        borderwidth=0,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", THEME["input_bg"]), ("!disabled", THEME["input_bg"])],
        background=[("readonly", THEME["surface_alt"]), ("!disabled", THEME["surface_alt"])],
        foreground=[("readonly", THEME["text_primary"]), ("!disabled", THEME["text_primary"])],
        selectbackground=[("readonly", THEME["tree_select"])],
        selectforeground=[("readonly", "#ffffff")],
        arrowcolor=[("readonly", THEME["text_primary"]), ("!disabled", THEME["text_primary"])],
    )


class GlassThinScrollbar(tk.Canvas):
    """Ultra-sleek auto-hiding floating scrollbar for Liquid Glass surfaces."""

    def __init__(
        self,
        parent: tk.Widget,
        command: Optional[Callable] = None,
        width: int = 6,
        glass_backdrop: bool = False,
        tint_rgba: tuple[int, int, int, int] = TABLE_SURFACE_RGBA,
        **kwargs,
    ):
        bg = kwargs.pop("bg", THEME["tree_bg"])  # Match table container background
        super().__init__(parent, width=width, bg=bg, highlightthickness=0, **kwargs)
        self.command = command
        self.bar_width = width
        self.glass_backdrop = glass_backdrop
        self.tint_rgba = tint_rgba
        self._bg_photo: Optional[Any] = None
        self._bg_cache_key: Optional[tuple[Any, ...]] = None
        self.first = 0.0
        self.last = 1.0
        self.thumb_color = "#283244"
        self.hover_color = THEME["accent_glow"]
        self.active_color = self.thumb_color
        self._fade_id: Optional[str] = None
        self._dragging: bool = False
        self._drag_start_y: int = 0
        self._hidden_idle: bool = False

        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<Button-1>", self._on_press, add="+")
        self.bind("<B1-Motion>", self._on_drag, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<Configure>", lambda e: self._redraw(), add="+")
        self.bind("<Destroy>", self._on_destroy_cleanup, add="+")

    def _on_destroy_cleanup(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        if getattr(self, "_fade_id", None) is not None:
            try:
                self.after_cancel(self._fade_id)
            except Exception:
                pass
            self._fade_id = None

    def set(self, first: float | str, last: float | str):
        self.first = float(first)
        self.last = float(last)
        self._show_and_schedule_fade()
        self._redraw()

    def _show_and_schedule_fade(self):
        self._hidden_idle = False
        if self._fade_id is not None:
            try:
                self.after_cancel(self._fade_id)
            except Exception:
                pass
            self._fade_id = None
        self.active_color = self.thumb_color
        self._fade_id = self.after(1500, self._hide_thumb)

    def _hide_thumb(self):
        self._fade_id = None
        if not self._dragging:
            self._hidden_idle = True
            self.delete("thumb")

    def _on_enter(self, e):
        self._hidden_idle = False
        self.active_color = self.hover_color
        self._redraw()

    def _on_leave(self, e):
        self.active_color = self.thumb_color
        self._redraw()

    def _on_press(self, e):
        self._hidden_idle = False
        self._dragging = True
        self._drag_start_y = e.y
        self.active_color = self.hover_color
        self._redraw()

    def _on_drag(self, e):
        h = self.winfo_height()
        if h > 0 and self.command:
            frac = max(0.0, min(1.0, e.y / h))
            self.command("moveto", frac)

    def _on_release(self, e):
        self._dragging = False
        self._show_and_schedule_fade()
        self._redraw()

    def _redraw(self):
        if self.glass_backdrop:
            try:
                w_cur = self.winfo_width()
                h_cur = self.winfo_height()
                if w_cur >= 2 and h_cur >= 10:
                    top_w = self.winfo_toplevel()
                    resizing = bool(getattr(top_w, "_window_resizing", False))
                    rx = max(0, self.winfo_rootx() - top_w.winfo_rootx())
                    ry = max(0, self.winfo_rooty() - top_w.winfo_rooty())
                    qrx = (rx // 16) * 16
                    qry = (ry // 16) * 16
                    qw = ((w_cur + 15) // 16) * 16
                    qh = ((h_cur + 15) // 16) * 16
                    opaque = is_opaque_mode()
                    reuse_ok = False
                    if resizing and self._bg_cache_key is not None and self.find_withtag("bg_mesh"):
                        pw, ph, _prx, _pry, popq = self._bg_cache_key
                        reuse_ok = pw >= w_cur and ph >= h_cur and popq == opaque
                    key = (qw, qh, qrx, qry, opaque)
                    if not reuse_ok and key != self._bg_cache_key:
                        self._bg_photo = AmbientMeshEngine.get_shared().create_glass_backdrop(
                            w=qw,
                            h=qh,
                            root_x=qrx,
                            root_y=qry,
                            tint_rgba=self.tint_rgba,
                            master=self,
                        )
                        self._bg_cache_key = key
                        old_bg = self.find_withtag("bg_mesh")
                        if old_bg:
                            self.itemconfigure(old_bg[0], image=self._bg_photo)
                            if len(old_bg) > 1:
                                self.delete(*old_bg[1:])
                        else:
                            self.create_image(0, 0, image=self._bg_photo, anchor=tk.NW, tags="bg_mesh")
                        self.tag_lower("bg_mesh")
            except Exception:
                pass
        self.delete("thumb")
        if self._hidden_idle:
            return
        h = self.winfo_height()
        w = self.bar_width
        if h < 20 or (self.last - self.first) >= 0.999:
            return
        top = int(self.first * h)
        bot = max(top + 20, int(self.last * h))
        draw_round_rectangle(self, 1, top, w - 1, bot, r=min(w // 2, 4), fill=self.active_color, outline="", tags="thumb")


class GlassSearchEntry(tk.Canvas):
    """Refined Liquid Glass Search Capsule with inset dark glass and focus ring glow."""

    def __init__(
        self,
        parent: tk.Widget,
        placeholder: str = "Search downloads",
        on_change: Optional[Callable[[str], None]] = None,
        width: int = 260,
        height: int = 38,
        radius: int = RADIUS_BTN,
        **kwargs,
    ):
        bg = kwargs.pop("bg", THEME["surface"])
        kwargs.setdefault("takefocus", False)
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, **kwargs)
        self.entry_width = width
        self.entry_height = height
        self.radius = radius
        self._full_placeholder = placeholder
        self.placeholder = placeholder
        self.on_change = on_change
        self.is_focused = False

        self._draw_bg()

        self._scale = max(1.0, float(get_dpi_scale(parent)))
        sp = lambda v: max(1, int(round(v * self._scale))) if abs(self._scale - 1.0) >= 0.01 else int(v)

        # Inset vector search magnifying-glass icon (avoids Windows tofu glyph)
        self._search_icon_photo = None
        try:
            from PIL import ImageTk
            s_im = get_hd_icon_image("search", size=sp(14))
            if s_im is not None:
                self._search_icon_photo = ImageTk.PhotoImage(s_im, master=self)
        except Exception:
            self._search_icon_photo = None
        if self._search_icon_photo is not None:
            self.lbl_icon = tk.Label(self, image=self._search_icon_photo, bg=THEME["input_bg"], bd=0)
        else:
            self.lbl_icon = tk.Label(self, text="Q", font=(FONT_DISPLAY, 9, "bold"), bg=THEME["input_bg"], fg=THEME["text_muted"])
        self.create_window(sp(17), height // 2, window=self.lbl_icon)

        # Embedded text entry
        self.entry_var = tk.StringVar(self)
        self.entry = tk.Entry(
            self,
            textvariable=self.entry_var,
            bg=THEME["input_bg"],
            fg=THEME["text_secondary"],
            insertbackground=THEME["text_primary"],
            relief=tk.FLAT,
            font=FONT_BODY,
            bd=0,
        )
        self.entry.insert(0, placeholder)
        self.entry_win = self.create_window(sp(110), height // 2, window=self.entry, width=max(sp(24), width - sp(60)))

        # Clear button '✕'
        self.btn_clear = tk.Label(self, text="✕", font=(FONT_DISPLAY, 8), bg=THEME["input_bg"], fg=THEME["text_tertiary"], cursor="hand2")
        self.clear_win = self.create_window(width - sp(16), height // 2, window=self.btn_clear, state="hidden")

        self.btn_clear.bind("<Button-1>", lambda e: self.clear(), add="+")
        self.entry.bind("<FocusIn>", self._on_focus_in, add="+")
        self.entry.bind("<FocusOut>", self._on_focus_out, add="+")
        self.entry.bind("<Escape>", self._on_entry_escape, add="+")
        self.entry.bind("<ButtonPress-1>", self._on_pointer_click, add="+")
        self.bind("<ButtonPress-1>", self._on_pointer_click, add="+")
        self.entry._focus_refresh = self._draw_bg  # type: ignore[attr-defined]
        self.entry_var.trace_add("write", self._on_text_change)

    def _on_pointer_click(self, _e=None):
        try:
            mark_focus_visible(self.winfo_toplevel(), False, refresh_widget=self.entry)
        except Exception:
            pass

    def _on_entry_escape(self, _e=None):
        if self.get().strip():
            self.clear()
            return "break"
        return None

    def _draw_bg(self):
        self.delete("glass_bg")
        show_ring = self.is_focused and is_keyboard_focus_visible(self.entry)
        border_col = THEME["focus_ring"] if show_ring else (THEME["accent_glow"] if self.is_focused else THEME["glass_border"])
        border_w = 2 if show_ring else 1
        draw_liquid_glass_panel(
            self,
            1,
            1,
            self.entry_width - 1,
            self.entry_height - 1,
            r=getattr(self, "radius", RADIUS_MD),
            fill=THEME["input_bg"],
            border=border_col,
            rim_highlight=THEME["border_light"] if not show_ring else THEME["focus_ring"],
            refraction="",
            shadow=False,
            width=border_w,
            tags="glass_bg",
        )
        self.tag_lower("glass_bg")

    def _on_focus_in(self, e):
        self.is_focused = True
        self._draw_bg()
        if self.entry.get() == self.placeholder:
            self.entry.delete(0, tk.END)
            self.entry.config(fg=THEME["text_primary"])

    def _on_focus_out(self, e):
        self.is_focused = False
        self._draw_bg()
        if not self.entry.get().strip():
            self.entry.insert(0, self.placeholder)
            self.entry.config(fg=THEME["text_secondary"])

    def _on_text_change(self, *args):
        txt = self.get().strip()
        if txt and txt != self.placeholder:
            self.itemconfigure(self.clear_win, state="normal")
        else:
            self.itemconfigure(self.clear_win, state="hidden")
        if self.on_change:
            self.on_change(txt)

    def clear(self):
        self.entry.delete(0, tk.END)
        self.itemconfigure(self.clear_win, state="hidden")
        if self.on_change:
            self.on_change("")

    def get(self) -> str:
        val = self.entry_var.get()
        return "" if val == self.placeholder else val

    def resize(self, new_width: int):
        """Resize capsule and re-anchor the embedded entry window."""
        if new_width == self.entry_width and getattr(self, "_last_resize_ph", None) == self._full_placeholder:
            return
        self._last_resize_ph = self._full_placeholder
        self.entry_width = new_width
        self.config(width=new_width)
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: max(1, int(round(v * s))) if abs(s - 1.0) >= 0.01 else int(v)
        # Hardcoded char-width mapping to prevent overflow at small sizes (scaled by DPI)
        from jpd_gui.i18n import tr as _tr
        short_ph = _tr("tb_search_placeholder_short")
        if new_width <= sp(120):
            char_width = 8
            short_placeholder = short_ph
        elif new_width <= sp(140):
            char_width = 10
            short_placeholder = short_ph
        elif new_width <= sp(175):
            char_width = 14
            short_placeholder = self._full_placeholder
        else:
            char_width = 24
            short_placeholder = self._full_placeholder
        self.entry.config(width=char_width)
        # Update placeholder cleanly without triggering spurious search filters
        cur_txt = self.entry.get()
        is_showing_ph = cur_txt in (
            self.placeholder,
            self._full_placeholder,
            "Search...",
            "Search downloads",
            "Search downloads...",
            "Cari...",
            "Cari unduhan",
            "Cari unduhan...",
            "",
        )
        self.placeholder = short_placeholder
        if not self.is_focused and is_showing_ph and cur_txt != short_placeholder:
            self.entry.delete(0, tk.END)
            self.entry.insert(0, short_placeholder)
        # Re-anchor the entry window: reserve icon zone (left 32*s px) and clear zone (right 32*s px)
        entry_left = sp(32)
        entry_right = new_width - sp(32)
        entry_w = max(sp(24), entry_right - entry_left)
        entry_center = (entry_left + entry_right) // 2
        self.itemconfigure(self.entry_win, width=entry_w)
        self.coords(self.entry_win, entry_center, self.entry_height // 2)
        self.coords(self.clear_win, new_width - sp(16), self.entry_height // 2)
        self._draw_bg()


class AmbientMeshEngine:
    """Pre-rendered blurred ambient mesh engine for Liquid Glass interfaces.
    Uses coordinate translation at ~15 FPS with automatic 0 FPS sleep during idle / tray.
    """

    _instance: Optional["AmbientMeshEngine"] = None

    def __init__(self, width: int = 1280, height: int = 800):
        self.width = width
        self.height = height
        self._mesh_img: Optional[Any] = None
        self._mesh_img_opaque: Optional[bool] = None
        self._mesh_half_img: Optional[Any] = None
        self._mesh_half_opaque: Optional[bool] = None
        self._mesh_photo: Optional[Any] = None
        self._mesh_photo_opaque: Optional[bool] = None
        self._anim_id: Optional[str] = None
        self._t: float = 0.0
        self._is_running: bool = False
        self._last_interaction_time: float = time.time()
        self._idle_threshold_s: float = 5.0
        self._fps_delay_ms: int = 66  # ~15 FPS cap
        self.enabled: bool = True
        self._corner_mask_cache: dict[tuple[int, int], Any] = {}
        self._panel_template_cache: dict[tuple[Any, ...], Any] = {}
        self._corner_cutout_cache: dict[tuple[Any, ...], Any] = {}
        self._tinted_mesh_cache: dict[tuple[Any, ...], Any] = {}
        self._tinted_mesh_half_cache: dict[tuple[Any, ...], Any] = {}
        self._panel_img_cache: "OrderedDict[tuple[Any, ...], Any]" = OrderedDict()
        self._backdrop_img_cache: "OrderedDict[tuple[Any, ...], Any]" = OrderedDict()

    @classmethod
    def get_shared(cls) -> "AmbientMeshEngine":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def invalidate_caches(self):
        """Clears cached mesh/panel bitmaps (e.g. when opaque_mode changes)."""
        self._mesh_img = None
        self._mesh_img_opaque = None
        self._mesh_half_img = None
        self._mesh_half_opaque = None
        self._mesh_photo = None
        self._mesh_photo_opaque = None
        self._tinted_mesh_cache.clear()
        self._tinted_mesh_half_cache.clear()
        self._panel_img_cache.clear()
        self._backdrop_img_cache.clear()
        self._corner_cutout_cache.clear()

    def trim_caches(self, aggressive: bool = False) -> None:
        """Releases redundant PIL caches when idle or minimized to tray.
        Visible Tk widgets retain their own PhotoImage objects, so trimming causes zero visual glitch.
        """
        self._panel_img_cache.clear()
        self._backdrop_img_cache.clear()
        self._corner_cutout_cache.clear()
        self._tinted_mesh_cache.clear()
        self._mesh_img = None
        self._mesh_img_opaque = None
        if aggressive:
            self._mesh_half_img = None
            self._mesh_half_opaque = None
            self._mesh_photo = None
            self._mesh_photo_opaque = None
            self._tinted_mesh_half_cache.clear()
            self._panel_template_cache.clear()
            self._corner_mask_cache.clear()

    def _get_mesh_half_image(self) -> Any:
        opaque = is_opaque_mode()
        if self._mesh_half_img is None or self._mesh_half_opaque != opaque:
            from PIL import Image, ImageDraw, ImageFilter
            w, h = self.width, self.height
            sw, sh = max(320, w // 2), max(240, h // 2)
            if opaque:
                self._mesh_half_img = Image.new("RGB", (sw, sh), THEME["bg_dark"])
                self._mesh_half_opaque = True
                return self._mesh_half_img

            # Render orbs with explicit alpha compositing at half resolution (640x400 = 0.73 MB vs 2.93 MB).
            base = Image.new("RGBA", (sw, sh), (10, 13, 20, 255))

            def _add_orb(box: list[int], rgba: tuple[int, int, int, int], blur_r: int):
                nonlocal base
                layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
                ImageDraw.Draw(layer).ellipse(box, fill=rgba)
                layer = layer.filter(ImageFilter.GaussianBlur(radius=blur_r))
                base = Image.alpha_composite(base, layer)

            # Top-left blue orb rgba(54,120,255,.34)
            _add_orb(
                [-int(sw * 0.08), -int(sh * 0.22), int(sw * 0.48), int(sh * 0.56)],
                (54, 120, 255, 87),
                blur_r=68,
            )
            # Bottom-right violet orb rgba(140,90,255,.28)
            _add_orb(
                [int(sw * 0.50), int(sh * 0.40), int(sw * 1.12), int(sh * 1.14)],
                (140, 90, 255, 71),
                blur_r=72,
            )
            # Subtle center teal rgba(20,184,166,.11) — zero bottom-table glow
            _add_orb(
                [int(sw * 0.24), int(sh * 0.22), int(sw * 0.72), int(sh * 0.70)],
                (20, 184, 166, 28),
                blur_r=62,
            )

            self._mesh_half_img = base.convert("RGB")
            self._mesh_half_opaque = False
        return self._mesh_half_img

    def get_mesh_image(self) -> Any:
        opaque = is_opaque_mode()
        if self._mesh_img is None or self._mesh_img_opaque != opaque:
            from PIL import Image
            w, h = self.width, self.height
            if opaque:
                self._mesh_img = Image.new("RGB", (w, h), THEME["bg_dark"])
                self._mesh_img_opaque = True
                return self._mesh_img
            half = self._get_mesh_half_image()
            self._mesh_img = half.resize((w, h), Image.Resampling.BILINEAR)
            self._mesh_img_opaque = False
        return self._mesh_img

    def _get_corner_curve_mask(self, sr: int, peak: int):
        """Cached top-left (sr x sr) normal-weighted alpha falloff mask."""
        key = (sr, peak)
        cached = self._corner_mask_cache.get(key)
        if cached is not None:
            return cached
        from PIL import Image

        buf = bytearray(sr * sr)
        for sy in range(sr):
            dy = sr - sy
            row_off = sy * sr
            for sx in range(sr):
                dx = sr - sx
                ny = dy / max(1.0, math.hypot(dx, dy))
                buf[row_off + sx] = int(peak * max(0.0, ny) ** 1.8)
        patch = Image.frombytes("L", (sr, sr), bytes(buf))
        self._corner_mask_cache[key] = patch
        return patch

    def _get_ssaa_panel_template(
        self,
        r: int,
        border_rgba: tuple[int, int, int, int],
        specular: bool,
        caustic: bool,
    ):
        """Caches 3x SSAA corner alpha masks, corner overlays, and 1px edge colors for fast crisp panels."""
        tkey = (r, border_rgba, specular, caustic)
        cached = self._panel_template_cache.get(tkey)
        if cached is not None:
            return cached
        from PIL import Image, ImageDraw, ImageChops

        scale = 3
        pad = r + 2
        p = 2 * pad
        sp = p * scale
        sr = r * scale

        mask_hi = Image.new("L", (sp, sp), 0)
        ImageDraw.Draw(mask_hi).rounded_rectangle([0, 0, sp - 1, sp - 1], radius=sr, fill=255)
        mask_1x = mask_hi.resize((p, p), Image.Resampling.LANCZOS)

        ov_hi = Image.new("RGBA", (sp, sp), (0, 0, 0, 0))
        ImageDraw.Draw(ov_hi).rounded_rectangle([0, 0, sp - 1, sp - 1], radius=sr, outline=border_rgba, width=scale)

        if specular:
            spec_hi = Image.new("RGBA", (sp, sr), (0, 0, 0, 0))
            ImageDraw.Draw(spec_hi).rounded_rectangle([0, 0, sp - 1, sp - 1], radius=sr, outline=(255, 255, 255, 255), width=scale)
            sm = Image.new("L", (sp, sr), 0)
            tl_c = self._get_corner_curve_mask(sr, 55)
            sm.paste(tl_c, (0, 0))
            ImageDraw.Draw(sm).rectangle([sr, 0, sp - sr, sr - 1], fill=55)
            if sr > 1:
                sm.paste(tl_c.transpose(Image.Transpose.FLIP_LEFT_RIGHT).crop((0, 0, sr - 1, sr)), (sp - sr + 1, 0))
            spec_hi.putalpha(ImageChops.multiply(spec_hi.getchannel("A"), sm))
            ov_hi.alpha_composite(spec_hi, (0, 0))

        if caustic:
            caust_hi = Image.new("RGBA", (sp, sr), (0, 0, 0, 0))
            ImageDraw.Draw(caust_hi).rounded_rectangle([0, sr - sp, sp - 1, sr - 1], radius=sr, outline=(86, 204, 242, 255), width=scale)
            cm = Image.new("L", (sp, sr), 0)
            bl_c = self._get_corner_curve_mask(sr, 45).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            cm.paste(bl_c, (0, 0))
            ImageDraw.Draw(cm).rectangle([sr, 0, sp - sr, sr - 1], fill=210)
            if sr > 1:
                cm.paste(bl_c.transpose(Image.Transpose.FLIP_LEFT_RIGHT).crop((0, 0, sr - 1, sr)), (sp - sr + 1, 0))
            caust_hi.putalpha(ImageChops.multiply(caust_hi.getchannel("A"), cm))
            ov_hi.alpha_composite(caust_hi, (0, sp - sr))

        ov_1x = ov_hi.resize((p, p), Image.Resampling.BILINEAR)
        tl_m = mask_1x.crop((0, 0, pad, pad))
        tr_m = mask_1x.crop((p - pad, 0, p, pad))
        bl_m = mask_1x.crop((0, p - pad, pad, p))
        br_m = mask_1x.crop((p - pad, p - pad, p, p))

        tl_o = ov_1x.crop((0, 0, pad, pad))
        tr_o = ov_1x.crop((p - pad, 0, p, pad))
        bl_o = ov_1x.crop((0, p - pad, pad, p))
        br_o = ov_1x.crop((p - pad, p - pad, p, p))

        top_px = ov_1x.getpixel((pad, 0))
        bot_px = ov_1x.getpixel((pad, p - 1))

        res = (tl_m, tr_m, bl_m, br_m, tl_o, tr_o, bl_o, br_o, top_px, bot_px)
        self._panel_template_cache[tkey] = res
        return res

    def get_corner_cutout_overlays(
        self,
        r: int,
        outer_hex: str = THEME["bg_dark"],
        border_rgba: tuple[int, int, int, int] = GLASS_BORDER_RGBA,
        specular: bool = True,
        caustic: bool = False,
        master: Optional[tk.Misc] = None,
    ) -> tuple[Any, Any, Any, Any, str, str, str, int]:
        """Returns 4 tiny 3x-SSAA corner cutout PhotoImages (opaque outer_hex outside the
        rounded curve, transparent inside) plus blended straight-edge hex colors so any
        stationary Canvas can composite crisp rounded glass cards at 60+ FPS.
        """
        from PIL import Image, ImageChops, ImageTk

        r = max(2, int(r))
        ckey = (r, outer_hex, border_rgba, specular, caustic, is_opaque_mode())
        cached = self._corner_cutout_cache.get(ckey)
        if cached is None:
            h_clean = outer_hex.lstrip("#")
            orgb = (int(h_clean[0:2], 16), int(h_clean[2:4], 16), int(h_clean[4:6], 16))
            tmpl = self._get_ssaa_panel_template(r, border_rgba, specular, caustic)
            tl_m, tr_m, bl_m, br_m, tl_o, tr_o, bl_o, br_o, top_px, bot_px = tmpl
            cutouts = []
            for m_corner, o_corner in ((tl_m, tl_o), (tr_m, tr_o), (bl_m, bl_o), (br_m, br_o)):
                cut = Image.new("RGBA", m_corner.size, (*orgb, 255))
                cut.putalpha(ImageChops.invert(m_corner))
                cut = Image.alpha_composite(cut, o_corner)
                cutouts.append(cut)

            def _rgba_over_glass(px: tuple[int, ...], base=(16, 20, 30)) -> str:
                a = (px[3] if len(px) > 3 else 255) / 255.0
                rr = int(round(base[0] * (1.0 - a) + px[0] * a))
                gg = int(round(base[1] * (1.0 - a) + px[1] * a))
                bb = int(round(base[2] * (1.0 - a) + px[2] * a))
                return f"#{rr:02x}{gg:02x}{bb:02x}"

            cached = (
                tuple(cutouts),
                _rgba_over_glass(top_px),
                _rgba_over_glass(bot_px),
                _rgba_over_glass(border_rgba),
                r + 2,
            )
            self._corner_cutout_cache[ckey] = cached

        pil_corners, top_hex, bot_hex, border_hex, pad = cached
        photos = [ImageTk.PhotoImage(im, master=master) for im in pil_corners]
        return photos[0], photos[1], photos[2], photos[3], top_hex, bot_hex, border_hex, pad

    def create_glass_panel(
        self,
        w: int,
        h: int,
        r: int,
        root_x: int = 0,
        root_y: int = 0,
        tint_rgba: tuple[int, int, int, int] = GLASS_FILL_RGBA,
        border_rgba: tuple[int, int, int, int] = GLASS_BORDER_RGBA,
        specular: bool = True,
        caustic: bool = False,
        fast: bool = False,
        win_w: int = 0,
        win_h: int = 0,
        opaque_bg: Optional[tuple[int, int, int]] = None,
        master: Optional[tk.Misc] = None,
    ) -> Any:
        """Generates an authentic translucent Liquid Glass PhotoImage cropped from the mesh."""
        from PIL import ImageTk

        glass = self.create_glass_panel_pil(
            w=w,
            h=h,
            r=r,
            root_x=root_x,
            root_y=root_y,
            tint_rgba=tint_rgba,
            border_rgba=border_rgba,
            specular=specular,
            caustic=caustic,
            fast=fast,
            win_w=win_w,
            win_h=win_h,
            opaque_bg=opaque_bg,
        )
        return ImageTk.PhotoImage(glass, master=master)

    def _finalize_panel_pil(self, glass: Any, cache_key: tuple[Any, ...], opaque_bg: Optional[tuple[int, int, int]]) -> Any:
        if opaque_bg is not None and glass.mode == "RGBA":
            from PIL import Image
            out = Image.new("RGB", glass.size, opaque_bg)
            out.paste(glass, mask=glass.getchannel("A"))
            glass = out
        self._panel_img_cache[cache_key] = glass
        while len(self._panel_img_cache) > 16:
            self._panel_img_cache.popitem(last=False)
        return glass

    def create_glass_panel_pil(
        self,
        w: int,
        h: int,
        r: int,
        root_x: int = 0,
        root_y: int = 0,
        tint_rgba: tuple[int, int, int, int] = GLASS_FILL_RGBA,
        border_rgba: tuple[int, int, int, int] = GLASS_BORDER_RGBA,
        specular: bool = True,
        caustic: bool = False,
        fast: bool = False,
        win_w: int = 0,
        win_h: int = 0,
        opaque_bg: Optional[tuple[int, int, int]] = None,
    ) -> Any:
        """Generates an authentic translucent Liquid Glass PIL Image cropped from the mesh
        (or solid surface when opaque_mode is active).
        """
        from PIL import Image, ImageDraw, ImageChops

        w = max(10, int(w))
        h = max(10, int(h))
        r = max(2, min(int(r), min(w, h) // 2))
        qrx = (max(0, int(root_x)) // 16) * 16
        qry = (max(0, int(root_y)) // 16) * 16
        opaque = is_opaque_mode()

        cache_key = (w, h, r, qrx, qry, tint_rgba, border_rgba, specular, caustic, fast, opaque, opaque_bg)
        cached_img = self._panel_img_cache.get(cache_key)
        if cached_img is not None:
            self._panel_img_cache.move_to_end(cache_key)
            return cached_img

        glass = self.crop_tinted_mesh(tint_rgba, qrx, qry, w, h)

        if fast:
            # Lightweight 1x rounded silhouette + hairline border (~1-3ms)
            mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
            glass.putalpha(mask)
            d_f = ImageDraw.Draw(glass)
            d_f.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, outline=border_rgba, width=1)
            if specular and w > 2 * r and h > 10:
                d_f.line([r, 1, w - r, 1], fill=(255, 255, 255, 42), width=1)
            if caustic and w > 2 * r and h > 10:
                d_f.line([r, h - 2, w - r, h - 2], fill=(86, 204, 242, 48), width=1)
            return self._finalize_panel_pil(glass, cache_key, opaque_bg)

        # Fast 3x SSAA corner-template composition (10-15x faster than full-canvas 2x/3x LANCZOS at 1080p!)
        pad = r + 2
        if w >= 2 * pad + 4 and h >= 2 * pad + 4:
            tmpl = self._get_ssaa_panel_template(r, border_rgba, specular, caustic)
            tl_m, tr_m, bl_m, br_m, tl_o, tr_o, bl_o, br_o, top_px, bot_px = tmpl
            mask = Image.new("L", (w, h), 255)
            mask.paste(tl_m, (0, 0))
            mask.paste(tr_m, (w - pad, 0))
            mask.paste(bl_m, (0, h - pad))
            mask.paste(br_m, (w - pad, h - pad))
            glass.putalpha(mask)

            glass.alpha_composite(tl_o, (0, 0))
            glass.alpha_composite(tr_o, (w - pad, 0))
            glass.alpha_composite(bl_o, (0, h - pad))
            glass.alpha_composite(br_o, (w - pad, h - pad))

            span_w = w - 2 * pad
            span_h = h - 2 * pad
            if span_w > 0:
                glass.alpha_composite(Image.new("RGBA", (span_w, 1), top_px), (pad, 0))
                glass.alpha_composite(Image.new("RGBA", (span_w, 1), bot_px), (pad, h - 1))
            if span_h > 0:
                v_strip = Image.new("RGBA", (1, span_h), border_rgba)
                glass.alpha_composite(v_strip, (0, pad))
                glass.alpha_composite(v_strip, (w - 1, pad))

            return self._finalize_panel_pil(glass, cache_key, opaque_bg)

        # Fallback full supersampled path for tiny panels (< 2*pad+4)
        scale = 2 if (w * h > 120_000) else 3
        sw, sh, sr = w * scale, h * scale, r * scale

        # Anti-aliased rounded rectangle mask
        mask = Image.new("L", (sw, sh), 0)
        d_m = ImageDraw.Draw(mask)
        d_m.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, fill=255)
        mask = mask.resize((w, h), Image.Resampling.LANCZOS)
        glass.putalpha(mask)

        # Base hairline border
        border_img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        d_b = ImageDraw.Draw(border_img)
        d_b.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, outline=border_rgba, width=scale)
        border_img = border_img.resize((w, h), Image.Resampling.BILINEAR)
        glass = Image.alpha_composite(glass, border_img)

        strip_1x = min(h, r + 2)
        sh_strip = strip_1x * scale

        # Physical Normal-Based Curved Specular Rim (Top Edge & Top Corners only)
        if specular and w > 2 * r and h > 10:
            spec_img = Image.new("RGBA", (sw, sh_strip), (0, 0, 0, 0))
            d_s = ImageDraw.Draw(spec_img)
            d_s.rounded_rectangle([0, 0, sw - 1, sh - 1], radius=sr, outline=(255, 255, 255, 255), width=scale)

            spec_mask = Image.new("L", (sw, sh_strip), 0)
            tl_mask = self._get_corner_curve_mask(sr, 55)
            spec_mask.paste(tl_mask, (0, 0))
            if sw - sr >= sr:
                ImageDraw.Draw(spec_mask).rectangle([sr, 0, sw - sr, sr - 1], fill=55)
            if sr > 1:
                tr_mask = tl_mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT).crop((0, 0, sr - 1, sr))
                spec_mask.paste(tr_mask, (sw - sr + 1, 0))

            spec_img.putalpha(ImageChops.multiply(spec_img.getchannel("A"), spec_mask))
            spec_curved = spec_img.resize((w, strip_1x), Image.Resampling.BILINEAR)
            glass.alpha_composite(spec_curved, dest=(0, 0))

        # Subtle bottom cyan tint only when explicitly requested
        if caustic and w > 2 * r and h > 10:
            caust_img = Image.new("RGBA", (sw, sh_strip), (0, 0, 0, 0))
            d_c = ImageDraw.Draw(caust_img)
            d_c.rounded_rectangle([0, sh_strip - sh, sw - 1, sh_strip - 1], radius=sr, outline=(86, 204, 242, 255), width=scale)

            caust_mask = Image.new("L", (sw, sh_strip), 0)
            bl_mask = self._get_corner_curve_mask(sr, 45).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            y_off = sh_strip - sr
            caust_mask.paste(bl_mask, (0, y_off))
            if sw - sr >= sr:
                ImageDraw.Draw(caust_mask).rectangle([sr, y_off, sw - sr, sh_strip - 1], fill=45)
            if sr > 1:
                br_mask = bl_mask.transpose(Image.Transpose.FLIP_LEFT_RIGHT).crop((0, 0, sr - 1, sr))
                caust_mask.paste(br_mask, (sw - sr + 1, y_off))

            caust_img.putalpha(ImageChops.multiply(caust_img.getchannel("A"), caust_mask))
            caust_curved = caust_img.resize((w, strip_1x), Image.Resampling.BILINEAR)
            glass.alpha_composite(caust_curved, dest=(0, h - strip_1x))

        return self._finalize_panel_pil(glass, cache_key, opaque_bg)

    def create_9slice_panel_photo(
        self,
        base_pil: Any,
        w: int,
        h: int,
        r: int,
        master: Optional[tk.Misc] = None,
    ) -> Any:
        """Ultra-fast 9-slice resize of an existing full-quality PIL glass panel for
        responsive drag previews (~0.25 ms, preserving frosted mesh and SSAA borders)."""
        from PIL import Image, ImageTk

        w = max(10, int(w))
        h = max(10, int(h))
        bw, bh = base_pil.size
        if w == bw and h == bh:
            return ImageTk.PhotoImage(base_pil, master=master)

        pad = max(2, min(int(r) + 2, bw // 2 - 1, bh // 2 - 1, w // 2 - 1, h // 2 - 1))
        if pad < 2:
            return ImageTk.PhotoImage(base_pil.resize((w, h), Image.Resampling.BILINEAR), master=master)

        out = Image.new("RGBA", (w, h))
        mid_sw = bw - 2 * pad
        mid_sh = bh - 2 * pad
        mid_dw = w - 2 * pad
        mid_dh = h - 2 * pad

        # Corners (unchanged 3x SSAA pixels)
        out.paste(base_pil.crop((0, 0, pad, pad)), (0, 0))
        out.paste(base_pil.crop((bw - pad, 0, bw, pad)), (w - pad, 0))
        out.paste(base_pil.crop((0, bh - pad, pad, bh)), (0, h - pad))
        out.paste(base_pil.crop((bw - pad, bh - pad, bw, bh)), (w - pad, h - pad))

        # Horizontal top/bottom border strips
        if mid_dw > 0 and mid_sw > 0:
            top_strip = base_pil.crop((pad, 0, bw - pad, pad))
            bot_strip = base_pil.crop((pad, bh - pad, bw - pad, bh))
            if mid_dw != mid_sw:
                top_strip = top_strip.resize((mid_dw, pad), Image.Resampling.BILINEAR)
                bot_strip = bot_strip.resize((mid_dw, pad), Image.Resampling.BILINEAR)
            out.paste(top_strip, (pad, 0))
            out.paste(bot_strip, (pad, h - pad))

        # Vertical left/right border strips
        if mid_dh > 0 and mid_sh > 0:
            left_strip = base_pil.crop((0, pad, pad, bh - pad))
            right_strip = base_pil.crop((bw - pad, pad, bw, bh - pad))
            if mid_dh != mid_sh:
                left_strip = left_strip.resize((pad, mid_dh), Image.Resampling.BILINEAR)
                right_strip = right_strip.resize((pad, mid_dh), Image.Resampling.BILINEAR)
            out.paste(left_strip, (0, pad))
            out.paste(right_strip, (w - pad, pad))

        # Frosted mesh center interior
        if mid_dw > 0 and mid_dh > 0 and mid_sw > 0 and mid_sh > 0:
            center = base_pil.crop((pad, pad, bw - pad, bh - pad))
            if mid_dw != mid_sw or mid_dh != mid_sh:
                center = center.resize((mid_dw, mid_dh), Image.Resampling.BILINEAR)
            out.paste(center, (pad, pad))

        return ImageTk.PhotoImage(out, master=master)

    def create_sliced_panel_photo(
        self,
        base_w: int,
        w: int,
        h: int,
        r: int,
        root_x: int = 0,
        root_y: int = 0,
        tint_rgba: tuple[int, int, int, int] = GLASS_FILL_RGBA,
        border_rgba: tuple[int, int, int, int] = GLASS_BORDER_RGBA,
        caustic: bool = False,
        win_w: int = 0,
        win_h: int = 0,
        master: Optional[tk.Misc] = None,
    ) -> Any:
        """Fast horizontal 3-slice of a cached glass panel for silky 45-60fps glide animations."""
        from PIL import Image, ImageTk

        w = max(10, int(w))
        h = max(10, int(h))
        base_w = max(w, int(base_w))
        base_r = max(2, min(int(r), min(base_w, h) // 2))
        qrx = (max(0, int(root_x)) // 16) * 16
        qry = (max(0, int(root_y)) // 16) * 16
        opaque = is_opaque_mode()

        base_key = (base_w, h, base_r, qrx, qry, tint_rgba, border_rgba, True, caustic, False, opaque, None)
        base_pil = self._panel_img_cache.get(base_key)
        if base_pil is None:
            # Populate the base panel in cache cleanly
            self.create_glass_panel(
                w=base_w,
                h=h,
                r=base_r,
                root_x=qrx,
                root_y=qry,
                tint_rgba=tint_rgba,
                border_rgba=border_rgba,
                specular=True,
                caustic=caustic,
                fast=False,
            )
            base_pil = self._panel_img_cache.get(base_key)
        if base_pil is None:
            return self.create_glass_panel(w, h, r, qrx, qry, tint_rgba, border_rgba, True, caustic, fast=True, master=master)
        self._panel_img_cache.move_to_end(base_key)
        if w == base_w:
            return ImageTk.PhotoImage(base_pil, master=master)

        edge = max(4, min(r + 2, w // 2))
        left_w = max(0, w - edge)
        out = Image.new("RGBA", (w, h))
        if left_w > 0:
            out.paste(base_pil.crop((0, 0, left_w, h)), (0, 0))
        out.paste(base_pil.crop((base_w - edge, 0, base_w, h)), (left_w, 0))
        return ImageTk.PhotoImage(out, master=master)

    def _get_tinted_mesh_half(self, tint_rgba: tuple[int, int, int, int]) -> Any:
        """Half-resolution tinted ambient mesh (640x400 = 0.73 MB vs 2.93 MB full-res).
        Because the base mesh is already rendered at half-res with Gaussian blur (r=62..72),
        cropping & bilinear-upscaling from half-res is visually identical at 1/4 RAM.
        """
        opaque = is_opaque_mode()
        sw, sh = max(320, self.width // 2), max(240, self.height // 2)
        cache_key = (tint_rgba, sw, sh, opaque)
        cached = self._tinted_mesh_half_cache.get(cache_key)
        if cached is None:
            from PIL import Image
            if opaque:
                if tint_rgba == TABLE_SURFACE_RGBA:
                    fill_col = (12, 16, 25)
                elif tint_rgba == GLASS_FILL_RGBA:
                    fill_col = (18, 23, 34)
                elif tint_rgba == SUNKEN_SURFACE_RGBA:
                    fill_col = (8, 11, 17)
                else:
                    base = Image.new("RGBA", (sw, sh), (10, 13, 20, 255))
                    tint = Image.new("RGBA", base.size, tint_rgba)
                    cached = Image.alpha_composite(base, tint).convert("RGB")
                    while len(self._tinted_mesh_half_cache) >= 6:
                        self._tinted_mesh_half_cache.pop(next(iter(self._tinted_mesh_half_cache)))
                    self._tinted_mesh_half_cache[cache_key] = cached
                    return cached
                cached = Image.new("RGB", (sw, sh), fill_col)
            else:
                mesh = self._get_mesh_half_image().convert("RGBA")
                if mesh.size != (sw, sh):
                    mesh = mesh.resize((sw, sh), Image.Resampling.BILINEAR)
                tint = Image.new("RGBA", mesh.size, tint_rgba)
                cached = Image.alpha_composite(mesh, tint).convert("RGB")
            while len(self._tinted_mesh_half_cache) >= 6:
                self._tinted_mesh_half_cache.pop(next(iter(self._tinted_mesh_half_cache)))
            self._tinted_mesh_half_cache[cache_key] = cached
        return cached

    def crop_tinted_mesh(
        self,
        tint_rgba: tuple[int, int, int, int],
        x: int,
        y: int,
        w: int,
        h: int,
    ) -> Any:
        """Crops a logical (x, y, w, h) region in (self.width, self.height) coordinates from
        the half-res tinted mesh and scales smoothly to (w, h) RGB."""
        from PIL import Image

        w = max(2, int(w))
        h = max(2, int(h))
        tinted_half = self._get_tinted_mesh_half(tint_rgba)
        mw, mh = self.width, self.height
        sw, sh = tinted_half.size
        cx1 = max(0, min(mw - min(w, mw), int(x)))
        cy1 = max(0, min(mh - min(h, mh), int(y)))
        cx2 = min(mw, cx1 + w)
        cy2 = min(mh, cy1 + h)
        sx = sw / float(max(1, mw))
        sy = sh / float(max(1, mh))
        bx1 = cx1 * sx
        by1 = cy1 * sy
        bx2 = max(bx1 + 1.0, cx2 * sx)
        by2 = max(by1 + 1.0, cy2 * sy)
        return tinted_half.resize((w, h), Image.Resampling.BILINEAR, box=(bx1, by1, min(float(sw), bx2), min(float(sh), by2)))

    def _get_tinted_mesh(
        self,
        tint_rgba: tuple[int, int, int, int],
        win_w: int = 0,
        win_h: int = 0,
    ) -> Any:
        # Keep the tinted master at a fixed mesh size so window resizes never invalidate
        # unrelated panels or regenerate large full-window PIL buffers on every configure step.
        opaque = is_opaque_mode()
        tw, th = self.width, self.height
        cache_key = (tint_rgba, tw, th, opaque)
        cached = self._tinted_mesh_cache.get(cache_key)
        if cached is None:
            from PIL import Image
            cached = self._get_tinted_mesh_half(tint_rgba).resize((tw, th), Image.Resampling.BILINEAR)
            while len(self._tinted_mesh_cache) >= 4:
                self._tinted_mesh_cache.pop(next(iter(self._tinted_mesh_cache)))
            self._tinted_mesh_cache[cache_key] = cached
        return cached

    def create_glass_backdrop(
        self,
        w: int,
        h: int,
        root_x: int = 0,
        root_y: int = 0,
        tint_rgba: tuple[int, int, int, int] = GLASS_FILL_RGBA,
        win_w: int = 0,
        win_h: int = 0,
        master: Optional[tk.Misc] = None,
    ) -> Any:
        """Generates a coordinate-aligned rectangular frosted mesh backdrop (no border/mask)
        so inner table widgets seamlessly blend with an enclosing Liquid Glass container.
        """
        from PIL import ImageTk

        w = max(2, int(w))
        h = max(2, int(h))
        qw = ((w + 15) // 16) * 16
        qh = ((h + 15) // 16) * 16
        qrx = (max(0, int(root_x)) // 16) * 16
        qry = (max(0, int(root_y)) // 16) * 16
        opaque = is_opaque_mode()
        bkey = (qw, qh, qrx, qry, tint_rgba, opaque)
        cached_img = self._backdrop_img_cache.get(bkey)
        if cached_img is not None:
            self._backdrop_img_cache.move_to_end(bkey)
            return ImageTk.PhotoImage(cached_img, master=master)

        glass = self.crop_tinted_mesh(tint_rgba, qrx, qry, qw, qh)
        self._backdrop_img_cache[bkey] = glass
        while len(self._backdrop_img_cache) > 24:
            self._backdrop_img_cache.popitem(last=False)
        return ImageTk.PhotoImage(glass, master=master)

    def get_mesh_photo(self, master: Optional[tk.Misc] = None) -> Any:
        opaque = is_opaque_mode()
        tk_id = id(getattr(master, "tk", None)) if master is not None else None
        cached_tk_id = getattr(self, "_mesh_photo_tk_id", None)
        if (
            self._mesh_photo is None
            or self._mesh_photo_opaque != opaque
            or (tk_id is not None and cached_tk_id != tk_id)
        ):
            from PIL import ImageTk
            self._mesh_photo = ImageTk.PhotoImage(self.get_mesh_image(), master=master)
            self._mesh_photo_opaque = opaque
            self._mesh_photo_tk_id = tk_id
        return self._mesh_photo

    def notify_interaction(self):
        self._last_interaction_time = time.time()

    def start_animation(self, canvas: tk.Canvas, img_id: int):
        self.stop_animation()
        self._is_running = True
        self._anim_canvas = canvas
        self.notify_interaction()
        if not getattr(canvas, "_ambient_destroy_bound", False):
            setattr(canvas, "_ambient_destroy_bound", True)
            canvas.bind(
                "<Destroy>",
                lambda e=None: self.stop_animation(canvas)
                if (e is None or getattr(e, "widget", None) is canvas)
                else None,
                add="+",
            )

        def _step():
            self._anim_id = None
            if not self._is_running or not canvas.winfo_exists():
                return

            if not self.enabled or is_reduced_motion():
                return

            try:
                top = canvas.winfo_toplevel()
                state = top.state()
                if state in ("withdrawn", "iconic"):
                    self._anim_id = canvas.after(2000, _step)
                    return
            except Exception:
                pass

            # Smart sleep when idle (>5s without interaction)
            if time.time() - self._last_interaction_time > self._idle_threshold_s:
                self._anim_id = canvas.after(1000, _step)
                return

            # 15 FPS organic drifting
            self._t += 0.035
            import math
            dx = -100 + int(35 * math.sin(self._t))
            dy = -100 + int(25 * math.cos(self._t * 0.7))
            try:
                canvas.coords(img_id, dx, dy)
            except Exception:
                pass

            self._anim_id = canvas.after(self._fps_delay_ms, _step)

        _step()

    def stop_animation(self, canvas: Optional[tk.Canvas] = None):
        self._is_running = False
        target = canvas or getattr(self, "_anim_canvas", None)
        if self._anim_id is not None and target is not None:
            try:
                target.after_cancel(self._anim_id)
            except Exception:
                pass
        self._anim_id = None
        if canvas is None or canvas is getattr(self, "_anim_canvas", None):
            self._anim_canvas = None


_DEFERRED_TK_GC_LOCK = threading.Lock()
_DEFERRED_TK_GC_ACTIONS: "deque[Callable[[], None]]" = deque(maxlen=4096)
_TK_GC_INSTALLED = False


def drain_deferred_tk_gc() -> int:
    """Executes deferred Tcl resource cleanups safely on the main Tk thread."""
    if threading.current_thread() is not threading.main_thread():
        return 0
    drained = 0
    while True:
        with _DEFERRED_TK_GC_LOCK:
            if not _DEFERRED_TK_GC_ACTIONS:
                break
            fn = _DEFERRED_TK_GC_ACTIONS.popleft()
        try:
            fn()
        except Exception:
            pass
        drained += 1
    return drained


def install_threadsafe_tk_gc() -> None:
    """Defers off-thread Tk/Font/PIL resource __del__ calls to the main thread.

    Prevents Tcl interpreter panics/deadlocks when CPython cyclic GC runs inside background
    worker threads (e.g. HTTP download workers, local server, or tray threads) after widgets
    or modal dialogs are closed.
    """
    global _TK_GC_INSTALLED
    if _TK_GC_INSTALLED:
        return
    _TK_GC_INSTALLED = True

    orig_tk_image_del = tk.Image.__del__
    orig_tk_var_del = tk.Variable.__del__
    orig_tk_font_del = tkfont.Font.__del__

    def _safe_tk_image_del(self):
        if threading.current_thread() is threading.main_thread():
            try:
                orig_tk_image_del(self)
            except Exception:
                pass
            return
        nm = getattr(self, "name", None)
        tk_i = getattr(self, "tk", None)
        try:
            self.name = None
        except Exception:
            pass
        if nm and tk_i is not None:
            with _DEFERRED_TK_GC_LOCK:
                _DEFERRED_TK_GC_ACTIONS.append(lambda t=tk_i, n=nm: t.call("image", "delete", n))

    def _safe_tk_var_del(self):
        if threading.current_thread() is threading.main_thread():
            try:
                orig_tk_var_del(self)
            except Exception:
                pass
            return
        tk_i = getattr(self, "_tk", None)
        vname = getattr(self, "_name", None)
        cmds = getattr(self, "_tclCommands", None)
        try:
            self._tk = None
            self._tclCommands = None
        except Exception:
            pass
        if tk_i is not None:
            def _cleanup(t=tk_i, n=vname, c=cmds):
                if n is not None and t.getboolean(t.call("info", "exists", n)):
                    t.globalunsetvar(n)
                if c is not None:
                    for cmd in c:
                        t.deletecommand(cmd)
            with _DEFERRED_TK_GC_LOCK:
                _DEFERRED_TK_GC_ACTIONS.append(_cleanup)

    def _safe_tk_font_del(self):
        if threading.current_thread() is threading.main_thread():
            try:
                orig_tk_font_del(self)
            except Exception:
                pass
            return
        del_font = getattr(self, "delete_font", False)
        nm = getattr(self, "name", None)
        tk_i = getattr(self, "_tk", None)
        try:
            self.delete_font = False
            self._tk = None
        except Exception:
            pass
        if del_font and nm and tk_i is not None:
            with _DEFERRED_TK_GC_LOCK:
                _DEFERRED_TK_GC_ACTIONS.append(lambda t=tk_i, n=nm: t.call("font", "delete", n))

    tk.Image.__del__ = _safe_tk_image_del  # type: ignore[method-assign]
    tk.Variable.__del__ = _safe_tk_var_del  # type: ignore[method-assign]
    tkfont.Font.__del__ = _safe_tk_font_del  # type: ignore[method-assign]

    try:
        from PIL import ImageTk
        orig_pil_photo_del = ImageTk.PhotoImage.__del__
        orig_pil_bitmap_del = ImageTk.BitmapImage.__del__

        def _safe_pil_photo_del(self):
            if threading.current_thread() is threading.main_thread():
                try:
                    orig_pil_photo_del(self)
                except Exception:
                    pass
                return
            ph = getattr(self, "_PhotoImage__photo", None)
            if ph is None:
                return
            nm = getattr(ph, "name", None)
            tk_i = getattr(ph, "tk", None)
            try:
                ph.name = None
            except Exception:
                pass
            if nm and tk_i is not None:
                with _DEFERRED_TK_GC_LOCK:
                    _DEFERRED_TK_GC_ACTIONS.append(lambda t=tk_i, n=nm: t.call("image", "delete", n))

        def _safe_pil_bitmap_del(self):
            if threading.current_thread() is threading.main_thread():
                try:
                    orig_pil_bitmap_del(self)
                except Exception:
                    pass
                return
            ph = getattr(self, "_BitmapImage__photo", None)
            if ph is None:
                return
            nm = getattr(ph, "name", None)
            tk_i = getattr(ph, "tk", None)
            try:
                ph.name = None
            except Exception:
                pass
            if nm and tk_i is not None:
                with _DEFERRED_TK_GC_LOCK:
                    _DEFERRED_TK_GC_ACTIONS.append(lambda t=tk_i, n=nm: t.call("image", "delete", n))

        ImageTk.PhotoImage.__del__ = _safe_pil_photo_del  # type: ignore[method-assign]
        ImageTk.BitmapImage.__del__ = _safe_pil_bitmap_del  # type: ignore[method-assign]
    except Exception:
        pass


install_threadsafe_tk_gc()

