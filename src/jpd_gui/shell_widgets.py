"""Main-window Liquid Glass shell widgets, sidebar controls, transfer strip, and paned layout."""

from __future__ import annotations

import math
import os
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Optional

from jpd_gui.details_panel import DETAILS_PANEL_WIDTH
from jpd_gui.glass_surface import (
    _CanvasTextAdapter,
    _CanvasTextWidgetAdapter,
    _apply_canvas_glass_backdrop,
    _bind_redraw_cleanup,
    _ensure_drag_frame_items,
    _is_window_resizing,
    _render_button_rgba_fallback,
    _render_panel_glass_bg,
)
from jpd_gui.i18n import tr
from jpd_gui.layout_metrics import (
    SIDEBAR_WIDTH_COMPACT,
    SIDEBAR_WIDTH_EXPANDED,
    compute_details_layout_metrics,
    compute_transfer_strip_height,
    format_bytes,
    get_sidebar_width_expanded,
    scale_dim,
)
from jpd_gui.settings import settings
import jpd_gui.theme as _theme_mod
from jpd_gui.theme import (
    AmbientMeshEngine,
    FONT_BODY,
    FONT_DISPLAY,
    FONT_FAMILY,
    FONT_HEADING,
    FONT_SMALL,
    FONT_TITLE,
    GLASS_BORDER_RGBA,
    GLASS_FILL_RGBA,
    GlassThinScrollbar,
    RADIUS_BTN,
    RADIUS_LG,
    RADIUS_MD,
    RADIUS_PANEL,
    RADIUS_SM,
    RADIUS_XL,
    SUNKEN_SURFACE_RGBA,
    TABLE_SURFACE_RGBA,
    THEME,
    Tooltip,
    create_modern_button,
    draw_liquid_glass_panel,
    draw_round_rectangle,
    get_hd_icon_image,
    get_widget_root_coords,
    interpolate_color,
    is_keyboard_focus_visible,
    is_opaque_mode,
    is_reduced_motion,
    mark_focus_visible,
    render_button_rgba,
    scale_px,
)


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
        s = max(1.0, float(_theme_mod.get_dpi_scale(self)))
        sp = lambda v: scale_dim(v, s)
        icon_px = sp(14)
        if self.icon:
            icon_photo = self._icon_photos.get((self.icon, icon_px))
            if icon_photo is None:
                try:
                    from PIL import ImageTk
                    pil_im = get_hd_icon_image(self.icon, size=icon_px)
                    if pil_im:
                        icon_photo = ImageTk.PhotoImage(pil_im, master=self)
                        self._icon_photos[(self.icon, icon_px)] = icon_photo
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
                    tw = len(self._text) * sp(7)
                self._meas_cache[mkey] = tw
            gap_px = sp(6)
            total_w = icon_px + gap_px + tw
            sx = max(sp(8), (w - total_w) // 2)
            self.create_image(sx + (icon_px // 2), h // 2, image=icon_photo, tags="btn_fg")
            self.create_text(sx + icon_px + gap_px, h // 2, text=self._text, fill=text_col, font=self.font, anchor=tk.W, tags="btn_fg")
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
        s = max(1.0, float(_theme_mod.get_dpi_scale(self)))
        sp = lambda v: scale_dim(v, s)
        compact = h <= sp(64)
        stitle_w = self._measure_cached("title", self._speed_title, self._f_title, sp(7))
        if compact:
            pad_x = sp(18)
            col_gap = sp(16)
            cnum_w = self._measure_cached("num_cmp", self._speed_num, self._f_num_cmp, sp(11))
            cunit_w = self._measure_cached("unit_cmp", self._speed_unit, self._f_unit_cmp, sp(7))
            left_w = stitle_w + sp(8) + cnum_w + sp(4) + cunit_w

            c_specs = [
                (self._lbl_run_title, str(self._running_count)),
                (self._lbl_q_title, str(self._queued_count)),
                (self._lbl_files_title, str(self._files_count)),
            ]
            c_pairs: list[tuple[str, str, int, int, int]] = []
            for t_str, v_str in c_specs:
                tw = self._measure_cached("title", t_str, self._f_title, sp(7))
                vw = self._measure_cached("mval_cmp", v_str, self._f_m_val_cmp, sp(8))
                c_pairs.append((t_str, v_str, tw, vw, tw + sp(6) + vw))

            right_w = sum(p[4] for p in c_pairs) + col_gap * 2
            if (w - (2 * pad_x)) - left_w - right_w < sp(24):
                pad_x = sp(12)
                col_gap = sp(10)
                right_w = sum(p[4] for p in c_pairs) + col_gap * 2

            rx1 = max(pad_x + left_w + sp(10), w - pad_x - right_w)
            metric_rows = []
            cols_compat = []
            cur_x = rx1
            for t_str, v_str, tw, _vw, cw_i in c_pairs:
                metric_rows.append((cur_x, 0, t_str, cur_x + tw + sp(6), 0, v_str))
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
                "speed_num_pos": (pad_x + stitle_w + sp(8), 0),
                "speed_unit_pos": (pad_x + stitle_w + sp(8) + cnum_w + sp(4), sp(2)),
                "font_num": (FONT_DISPLAY, 14, "bold"),
                "font_unit": (FONT_DISPLAY, 9, "bold"),
                "font_mval": (FONT_DISPLAY, 11, "bold"),
                "metric_rows": metric_rows,
                "cols": cols_compat,
            }

        pad_x = sp(22)
        col_gap = sp(24)
        num_w = self._measure_cached("num", self._speed_num, self._f_num, sp(14))
        unit_w = self._measure_cached("unit", self._speed_unit, self._f_unit, sp(8))
        left_w = max(stitle_w, num_w + sp(6) + unit_w)
        c1_w = max(self._measure_cached("title", self._lbl_run_title, self._f_title, sp(7)),
                   self._measure_cached("mval", str(self._running_count), self._f_m_val, sp(10)))
        c2_w = max(self._measure_cached("title", self._lbl_q_title, self._f_title, sp(7)),
                   self._measure_cached("mval", str(self._queued_count), self._f_m_val, sp(10)))
        c3_w = max(self._measure_cached("title", self._lbl_files_title, self._f_title, sp(7)),
                   self._measure_cached("mval", str(self._files_count), self._f_m_val, sp(10)))

        right_w = c1_w + col_gap + c2_w + col_gap + c3_w
        center_gap = (w - (2 * pad_x)) - left_w - right_w - sp(48)
        show_spark = center_gap >= sp(210) and w >= sp(640)
        if not show_spark and ((w - (2 * pad_x)) - left_w - right_w) < sp(36):
            pad_x = sp(14)
            col_gap = sp(14)
            right_w = c1_w + col_gap + c2_w + col_gap + c3_w

        rx1 = max(pad_x + left_w + sp(14), w - pad_x - right_w)
        c1_x = rx1
        c2_x = c1_x + c1_w + col_gap
        c3_x = c2_x + c2_w + col_gap
        spark_x1 = pad_x + left_w + sp(26)
        spark_x2 = rx1 - sp(28)
        cols_compat = [
            (c1_x, self._lbl_run_title, str(self._running_count)),
            (c2_x, self._lbl_q_title, str(self._queued_count)),
            (c3_x, self._lbl_files_title, str(self._files_count)),
        ]
        metric_rows = [(cx, sp(-13), ct, cx, sp(10), cv) for (cx, ct, cv) in cols_compat]
        return {
            "compact": False,
            "pad_x": pad_x,
            "num_w": num_w,
            "left_w": left_w,
            "right_w": right_w,
            "show_spark": show_spark and (spark_x2 - spark_x1 >= sp(180)),
            "spark_x1": spark_x1,
            "spark_w": max(0, spark_x2 - spark_x1),
            "speed_title_pos": (pad_x, sp(-17)),
            "speed_num_pos": (pad_x, sp(10)),
            "speed_unit_pos": (pad_x + num_w + sp(5), sp(15)),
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
        s = max(1.0, float(_theme_mod.get_dpi_scale(self)))
        sp = lambda v: scale_dim(v, s)
        if lay["show_spark"] and lay["spark_w"] >= sp(180):
            spark_h = max(sp(36), h - sp(32))
            sx = lay["spark_x1"]
            sw_cur = lay["spark_w"]
            sy = (h - spark_h) // 2 + sp(2)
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
        self._scale = max(1.0, float(_theme_mod.get_dpi_scale(parent)))
        sp = lambda v: scale_dim(v, self._scale)
        super().__init__(parent, height=sp(82), bg=bg_col, highlightthickness=0, bd=0)
        self.r = r
        self.on_open_folder = on_open_folder
        self._card_photo: Optional[Any] = None
        self._card_cache_key: Optional[tuple[int, int, int, int]] = None
        self._display_path = self._resolve_default_path()

        self.item_title = self.create_text(
            sp(12),
            sp(15),
            text=tr("sec_saving_to"),
            fill=THEME["text_muted"],
            font=(FONT_FAMILY, 8),
            anchor=tk.W,
            tags="card_fg",
        )
        self.item_path = self.create_text(
            sp(12),
            sp(32),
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
            width=sp(184),
            height=sp(28),
            radius=sp(RADIUS_BTN),
            font=(FONT_FAMILY, 8, "bold"),
            tooltip=tr("tip_folder"),
            tint_rgba=GLASS_FILL_RGBA,
            fill_normal=THEME["secondary_bg"],
            fill_hover=THEME["secondary_hover"],
            border_normal=THEME["glass_border"],
            icon="folder",
        )
        self.tooltip_open = self.btn_open.tooltip_obj
        self.btn_win_id = self.create_window(sp(10), sp(48), window=self.btn_open, anchor=tk.NW, width=sp(184), height=sp(28))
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
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        resizing = _is_window_resizing(self)
        opaque = is_opaque_mode()
        compact_bar = h < sp(70)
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
        lx2 = max(sp(14), w - sp(12))
        if len(old_bg) == 1 and self.type(old_bg[0]) == "line":
            self.coords(old_bg[0], sp(12), 1, lx2, 1)
            self.itemconfigure(old_bg[0], fill=THEME["glass_border"])
        else:
            if old_bg:
                self.delete(*old_bg)
            self.create_line(sp(12), 1, lx2, 1, fill=THEME["glass_border"], width=1, tags="card_bg")
        self.tag_lower("bg_mesh")
        self.tag_raise("card_bg", "bg_mesh")
        self.tag_raise("card_fg")

        btn_h = sp(26) if compact_bar else sp(28)
        btn_y = max(sp(22), h - btn_h - sp(4)) if compact_bar else sp(48)
        btn_w = max(sp(40), w - sp(20))
        if compact_bar:
            title_txt = f"{title_raw}:"
            self.coords(self.item_title, sp(12), sp(12))
            try:
                f_ct = getattr(self, "_compact_title_font", None)
                if f_ct is None:
                    f_ct = tkfont.Font(root=self, font=(FONT_FAMILY, 8))
                    self._compact_title_font = f_ct
                title_w = f_ct.measure(title_txt + " ")
            except Exception:
                title_w = len(title_txt) * sp(6) + sp(6)
            self.itemconfigure(self.item_title, text=title_txt)
            self.coords(self.item_path, sp(12) + title_w, sp(12))
        else:
            self.coords(self.item_title, sp(12), sp(15))
            self.itemconfigure(self.item_title, text=title_raw)
            self.coords(self.item_path, sp(12), sp(32))
        self.itemconfigure(self.item_path, text=self._display_path)

        self.coords(self.btn_win_id, sp(10), btn_y)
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
        s = max(1.0, float(_theme_mod.get_dpi_scale(self)))
        if w < scale_dim(100, s):
            return scale_dim(5, s), scale_dim(11, s)
        return scale_dim(8, s), scale_dim(10, s)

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
                s = max(1.0, float(_theme_mod.get_dpi_scale(self)))
                self._panel_photo = AmbientMeshEngine.get_shared().create_sliced_panel_photo(
                    base_w=max(w, get_sidebar_width_expanded(s)),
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
        self._scale = max(1.0, float(_theme_mod.get_dpi_scale(parent)))
        sp = lambda v: scale_dim(v, self._scale)
        super().__init__(parent, height=height, bg=THEME["tree_bg"], highlightthickness=0, bd=0)
        self.show_divider = show_divider
        self._fade_alpha: Optional[float] = None
        text_y = sp(12) if show_divider else sp(3)
        self.item_text = self.create_text(
            sp(10),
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
        sp = lambda v: scale_dim(v, getattr(self, "_scale", 1.0))
        old_div = self.find_withtag("sec_div")
        if self.show_divider and w > sp(24):
            if len(old_div) == 1:
                self.coords(old_div[0], sp(10), sp(5), w - sp(10), sp(5))
            else:
                if old_div:
                    self.delete(*old_div)
                self.create_line(sp(10), sp(5), w - sp(10), sp(5), fill=THEME["glass_border"], width=1, tags="sec_div")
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
        self._scale = max(1.0, float(_theme_mod.get_dpi_scale(parent)))
        super().__init__(parent, bg=THEME["tree_bg"], highlightthickness=0, bd=0, cursor="hand2", height=scale_dim(32, self._scale), takefocus=True)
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

        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        mid_y = h // 2
        compact_layout = self.is_compact or w < sp(100)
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
            cx = (w // 2) if w <= sp(54) else sp(23)
            px1, py1, px2, py2 = max(sp(4), cx - sp(17)), sp(2), min(w - sp(4), cx + sp(17)), h - sp(2)
        else:
            px1, py1, px2, py2 = sp(4), sp(2), w - sp(4), h - sp(2)
        rad_btn = sp(RADIUS_BTN)
        if self.is_active and (a is None or a > 0.03):
            pill_fill = interpolate_color(fade_base, THEME["nav_active_fill"], a) if a is not None else THEME["nav_active_fill"]
            pill_outline = THEME["focus_ring"] if show_focus else (
                interpolate_color(fade_base, THEME["nav_active_border"], a) if a is not None else THEME["nav_active_border"]
            )
            draw_round_rectangle(self, px1, py1, px2, py2, r=rad_btn, fill=pill_fill, outline=pill_outline, width=2 if show_focus else 1, tags="nav_fg")
        elif self.is_hovered and (a is None or a > 0.05):
            hov_fill = interpolate_color(fade_base, "#171e2b", a) if a is not None else "#171e2b"
            hov_outline = THEME["focus_ring"] if show_focus else (
                interpolate_color(fade_base, THEME["border"], a) if a is not None else THEME["border"]
            )
            draw_round_rectangle(self, px1, py1, px2, py2, r=rad_btn, fill=hov_fill, outline=hov_outline, width=2 if show_focus else 1, tags="nav_fg")
        elif show_focus and (a is None or a > 0.05):
            draw_round_rectangle(self, px1, py1, px2, py2, r=rad_btn, fill="", outline=THEME["focus_ring"], width=2, tags="nav_fg")

        # 2. Compact icon-only mode (for collapsed 56*s px sidebar rail)
        if compact_layout:
            icon_x = (w // 2) if w <= sp(54) else sp(23)
            icon_fg = THEME["accent_glow"] if self.is_active else THEME["text_secondary"]
            if a is not None and self.is_active:
                icon_fg = interpolate_color(THEME["text_secondary"], THEME["accent_glow"], a)
            self.create_text(icon_x, mid_y, text=self.icon_glyph, fill=icon_fg, font=(FONT_DISPLAY, 10), anchor=tk.CENTER, tags="nav_fg")
            if self.count > 0 and (a is None or a > 0.04):
                pip_fill = interpolate_color(fade_base, THEME["danger"], a) if a is not None else THEME["danger"]
                dx = icon_x + sp(7)
                self.create_oval(dx, sp(5), dx + sp(7), sp(12), fill=pip_fill, outline=THEME["tree_bg"], width=1, tags="nav_fg")
            return

        # 3. Expanded clean label + right-aligned tabular count numeral (per approved mockup)
        if a is not None and a <= 0.03:
            return
        badge_str = str(self.count)
        badge_x = w - sp(14)
        badge_w = max(sp(18), len(badge_str) * sp(7) + sp(8))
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

        text_x = sp(14)
        avail_w = max(sp(20), (badge_x - badge_w) - text_x - sp(6))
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



class ModernMainPaned:
    """Permanent place()-managed paned layout for sidebar and right pane.

    Keeps both panes in one geometry manager permanently (never unmapping right_pane
    or switching pack <-> place), eliminating Win32 DWM black expose flashes during transitions.
    """

    def __init__(self, parent: tk.Misc, bg: str):
        self.container = tk.Frame(parent, bg=bg)
        self._scale = max(1.0, float(_theme_mod.get_dpi_scale(parent)))
        self._panes: list[tk.Widget] = []
        self._sidebar_width: int = get_sidebar_width_expanded(self._scale)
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

        s = getattr(self, "_scale", 1.0)
        top_win = self.container.winfo_toplevel()
        win_w = top_win.winfo_width() if top_win.winfo_width() > 100 else (cw + scale_dim(32, s))
        win_h = top_win.winfo_height() if top_win.winfo_height() > 100 else (ch + scale_dim(57, s))
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=self._sidebar_visible,
            sb_w=self._sidebar_width,
            details_w=self._details_width if self._details_widget is not None else 0,
            scale=s,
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
