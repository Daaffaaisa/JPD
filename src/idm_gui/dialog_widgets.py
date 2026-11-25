"""Shared Liquid Glass modal components for Stage F-1 dialogs."""

from __future__ import annotations

import os
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Callable, Optional

from idm_gui.theme import (
    THEME,
    FONT_BODY,
    FONT_HEADING,
    FONT_SMALL,
    FONT_DISPLAY,
    RADIUS_BTN,
    RADIUS_ROW,
    MODAL_GLASS_RGBA,
    MODAL_BORDER_RGBA,
    Tooltip,
    draw_round_rectangle,
    get_dpi_scale,
    get_hd_icon_image,
    is_opaque_mode,
    scale_px,
)


def modal_surface_palette() -> dict[str, str]:
    """Returns consistent modal fill/border hex tokens matching Opaque vs Glass mode."""
    if is_opaque_mode():
        return {
            "modal": THEME["surface"],       # #121722 solid opaque fallback
            "card": "#171e2d",
            "card_border": "#283246",
            "input": "#0b0f17",
            "input_border": "#263042",
            "footer": "#0f141f",
            "divider": "#202838",
            "border": "#283246",
            "pill_bg": "#0f222e",
            "pill_border": "#235a71",
            "popup_bg": "#151c2a",
            "popup_hover": "#1d2a3d",
        }
    return {
        "modal": "#101521",                  # rgba(15,20,32,.88) composited over #0a0d14
        "card": "#151b28",                   # subtle frosted inset card
        "card_border": "#232c3d",            # rgba(255,255,255,.10) hairline
        "input": "#090c13",                  # sunken input surface
        "input_border": "#202938",
        "footer": "#0e131e",
        "divider": "#1d2433",
        "border": "#222a3a",
        "pill_bg": "#0d202c",
        "pill_border": "#22556b",
        "popup_bg": "#131926",
        "popup_hover": "#1a2839",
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


def center_modal_on_parent(top: tk.Toplevel, parent: Any, width: int, height: int):
    """Centers `top` relative to `parent` if visible, clamping to monitor work bounds."""
    try:
        top.update_idletasks()
        sw = max(640, top.winfo_screenwidth())
        sh = max(480, top.winfo_screenheight())
        use_parent = False
        if parent is not None:
            try:
                if parent.winfo_exists() and parent.winfo_viewable() and parent.winfo_width() > 60:
                    pw = parent.winfo_width()
                    ph = parent.winfo_height()
                    px = parent.winfo_rootx()
                    py = parent.winfo_rooty()
                    x = px + (pw - width) // 2
                    y = py + (ph - height) // 2
                    use_parent = True
            except Exception:
                use_parent = False
        if not use_parent:
            x = (sw - width) // 2
            y = (sh - height) // 2

        max_x = max(0, sw - width - 8)
        max_y = max(0, sh - height - 48)
        x = max(8, min(x, max_x))
        y = max(8, min(y, max_y))
        top.geometry(f"{int(width)}x{int(height)}+{int(x)}+{int(y)}")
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


def bind_modal_keyboard_focus_navigation(
    top: tk.Toplevel,
    on_default_enter: Optional[Callable[[], None]] = None,
    on_escape: Optional[Callable[[], None]] = None,
    explicit_enter_widgets: Optional[tuple[Any, ...]] = None,
):
    """Wires Enter/Esc at Toplevel level without overriding buttons/selectors handling Enter."""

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

    top.bind("<Return>", _handle_return, add="+")
    top.bind("<Escape>", _handle_escape, add="+")


class GlassCardBox(tk.Canvas):
    """Rounded frosted/opaque inset card container with specular top rim and inner `.body` Frame."""

    def __init__(
        self,
        parent: tk.Widget,
        padx: int = 14,
        pady: int = 12,
        radius: int = RADIUS_ROW,
        parent_bg: Optional[str] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._padx = scale_px(padx, scale=self._scale)
        self._pady = scale_px(pady, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._inset = 2

        super().__init__(
            parent,
            height=scale_px(74, scale=self._scale),
            bg=self._parent_bg,
            highlightthickness=0,
            bd=0,
        )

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
            req_h = max(scale_px(40, scale=self._scale), self.body.winfo_reqheight())
            total_h = req_h + (self._inset + self._pady) * 2
            if abs(int(float(self.cget("height"))) - total_h) >= 1:
                super().config(height=total_h)
            self._redraw()
        except Exception:
            pass

    def _redraw(self):
        try:
            w = max(120, self.winfo_width() if self.winfo_width() > 20 else scale_px(520, scale=self._scale))
            req_h = max(scale_px(40, scale=self._scale), self.body.winfo_reqheight())
            h = max(scale_px(72, scale=self._scale), req_h + (self._inset + self._pady) * 2)
            self.delete("card_bg")
            r = min(self._radius, (h - 6) // 2)
            draw_round_rectangle(
                self,
                1,
                1,
                w - 2,
                h - 2,
                r=r,
                fill=self._pal["card"],
                outline=self._pal["card_border"],
                width=1,
                tags="card_bg",
            )
            if not is_opaque_mode() and w > 2 * r:
                self.create_line(r + 2, 2, w - r - 2, 2, fill="#2e384b", width=1, tags="card_bg")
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
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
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
            bg=self._pal["input"],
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
        self.bind("<Button-1>", lambda e: self.entry.focus_set(), add="+")
        self.entry.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")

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
        r = min(self._radius, (h - 6) // 2)
        if self._has_error:
            border_col = THEME["danger"]
            bw = 2
        elif self._focused:
            border_col = THEME["focus_ring"]
            bw = 2
        else:
            border_col = self._pal["input_border"]
            bw = 1

        if self._focused and not self._has_error:
            draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=r + 1, fill="", outline=THEME["focus_ring_outer"], width=1, tags="chrome")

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

        entry_x = self._pad_x + self._icon_pad
        entry_w = max(24, w - entry_x - self._pad_x)
        self.coords(self._entry_win, entry_x, h // 2)
        self.itemconfigure(self._entry_win, width=entry_w)


class GlassReadonlyField(tk.Canvas):
    """Read-only selectable link box without cyan edit focus ring; reveals full URL on focus
    for Ctrl+C and shows pixel-accurate middle-ellipsis + tooltip when unfocused.
    """

    def __init__(
        self,
        parent: tk.Widget,
        full_text: str,
        icon_name: Optional[str] = "link",
        height: int = 38,
        radius: int = RADIUS_BTN,
        font: Any = FONT_BODY,
        parent_bg: Optional[str] = None,
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["modal"]
        self._scale = get_dpi_scale(parent)
        self._box_h = scale_px(height, scale=self._scale)
        self._radius = scale_px(radius, scale=self._scale)
        self._font = font
        self._full_text = full_text or ""
        self._focused = False
        self._icon_photo: Optional[Any] = None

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
            fg=THEME["text_secondary"],
            selectbackground=THEME["selected_border"],
            selectforeground=THEME["text_primary"],
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            font=font,
            state="readonly",
            cursor="xterm",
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
        self.tooltip_obj = Tooltip(self.entry, self._full_text) if self._full_text else None

        self.bind("<Configure>", lambda e: self._redraw(), add="+")
        self.bind("<Button-1>", lambda e: self.entry.focus_set(), add="+")
        self.entry.bind("<FocusIn>", lambda e: self._on_focus(True), add="+")
        self.entry.bind("<FocusOut>", lambda e: self._on_focus(False), add="+")
        self.entry.bind("<Control-a>", self._select_all, add="+")
        self.entry.bind("<Control-A>", self._select_all, add="+")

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

    def _on_focus(self, val: bool):
        self._focused = bool(val)
        if self._focused:
            self._set_display_text(self._full_text)
        else:
            self._redraw()

    def _redraw(self):
        cur_w = self.winfo_width()
        w = max(24, cur_w if cur_w > 4 else 80)
        h = max(28, self._box_h)
        self.delete("chrome")
        r = min(self._radius, (h - 6) // 2)
        # Read-only field uses subtle muted rim when focused (never cyan edit focus ring)
        border_col = "#323d52" if self._focused else self._pal["input_border"]
        draw_round_rectangle(
            self,
            2,
            2,
            w - 3,
            h - 3,
            r=r,
            fill=self._pal["input"],
            outline=border_col,
            width=1,
            tags="chrome",
        )
        if self._icon_photo is not None:
            ix = self._pad_x + scale_px(7, scale=self._scale)
            self.create_image(ix, h // 2, image=self._icon_photo, tags="chrome")

        entry_x = self._pad_x + self._icon_pad
        entry_w = max(40, w - entry_x - self._pad_x)
        self.coords(self._entry_win, entry_x, h // 2)
        self.itemconfigure(self._entry_win, width=entry_w)
        if not self._focused:
            self._set_display_text(middle_ellipsis(self._full_text, entry_w - 6, self._font, widget=self.entry))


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
        r = min(self._radius, (h - 6) // 2)
        if self._focused:
            border = THEME["focus_ring"]
            bw = 2
            draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=r + 1, fill="", outline=THEME["focus_ring_outer"], width=1)
        elif self._hovered:
            border = THEME["glass_border_hover"]
            bw = 1
        else:
            border = self._pal["card_border"]
            bw = 1

        fill_col = self._pal["popup_bg"] if self._hovered else self._pal["card"]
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
    """Custom rounded checkbox with 2px cyan focus ring and optional inline muted suffix."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        suffix_text: str = "",
        parent_bg: Optional[str] = None,
        command: Optional[Callable[[], None]] = None,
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

        box_s = scale_px(22, scale=self._scale)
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
        self._box.pack(side=tk.LEFT, anchor=tk.CENTER)

        try:
            from PIL import ImageTk
            im = get_hd_icon_image("check_dark", size=scale_px(11, scale=self._scale))
            if im is not None:
                self._check_photo = ImageTk.PhotoImage(im, master=self._box)
        except Exception:
            self._check_photo = None

        self._lbl = tk.Label(
            self,
            text=text,
            bg=self._bg,
            fg=THEME["text_secondary"],
            font=FONT_BODY,
            cursor="hand2",
            anchor=tk.W,
        )
        self._lbl.pack(side=tk.LEFT, padx=(scale_px(5, scale=self._scale), 0))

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
            w.bind("<Button-1>", lambda e: self.toggle(), add="+")
            w.bind("<Enter>", lambda e: self._set_hover(True), add="+")
            w.bind("<Leave>", lambda e: self._set_hover(False), add="+")

        self._box.bind("<FocusIn>", lambda e: self._set_focus(True), add="+")
        self._box.bind("<FocusOut>", lambda e: self._set_focus(False), add="+")
        self._box.bind("<space>", lambda e: self.toggle(), add="+")
        self._box.bind("<Return>", lambda e: self.toggle(), add="+")
        self.bind("<Configure>", lambda e: self._fit_suffix(), add="+")

        self._draw_box()
        self._fit_suffix()

    def _set_hover(self, val: bool):
        self._hovered = bool(val)
        self._draw_box()

    def _set_focus(self, val: bool):
        self._focused = bool(val)
        self._draw_box()

    def toggle(self):
        self.var.set(not bool(self.var.get()))
        self._box.focus_set()
        if self._command:
            self._command()
        return "break"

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
        if total_w <= 60:
            self._lbl_suffix.config(text=self._suffix_full)
            return
        avail = max(60, total_w - self._box.winfo_reqwidth() - self._lbl.winfo_reqwidth() - scale_px(18, scale=self._scale))
        self._lbl_suffix.config(text=middle_ellipsis(self._suffix_full, avail, FONT_SMALL, widget=self))

    def _draw_box(self):
        s = int(self._box.cget("width"))
        self._box.delete("all")
        checked = bool(self.var.get())
        m = 3
        r = max(3, scale_px(4, scale=self._scale))
        if self._focused:
            draw_round_rectangle(self._box, 1, 1, s - 2, s - 2, r=r + 2, fill="", outline=THEME["focus_ring"], width=2)
        if checked:
            fill_col = THEME["accent_hover"] if self._hovered else THEME["accent_primary"]
            draw_round_rectangle(self._box, m, m, s - m - 1, s - m - 1, r=r, fill=fill_col, outline=fill_col, width=1)
            if self._check_photo is not None:
                self._box.create_image(s // 2, s // 2, image=self._check_photo)
        else:
            border = THEME["text_secondary"] if self._hovered else THEME["text_muted"]
            draw_round_rectangle(self._box, m, m, s - m - 1, s - m - 1, r=r, fill=self._pal["input"], outline=border, width=1)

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
    ):
        self._pal = modal_surface_palette()
        self._parent_bg = parent_bg or self._pal["card"]
        self._scale = get_dpi_scale(parent)
        self._text = text
        self._icon_name = icon_name
        self._fill = fill_hex or self._pal["pill_bg"]
        self._border = border_hex or self._pal["pill_border"]
        self._fg = fg_hex or THEME["accent_primary"]
        self._icon_photo: Optional[Any] = None
        self._pill_photo: Optional[Any] = None
        self._h = scale_px(28, scale=self._scale)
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
            f = tkfont.Font(root=self, font=FONT_SMALL)
            tw = f.measure(self._text)
        except Exception:
            tw = len(self._text) * 7
        px = scale_px(12, scale=self._scale)
        icon_gap = scale_px(17, scale=self._scale) if self._icon_photo is not None else 0
        w = max(scale_px(70, scale=self._scale), tw + px * 2 + icon_gap)
        h = self._h
        super().config(width=w, height=h)
        try:
            from PIL import Image, ImageDraw, ImageTk
            ss = 2
            pw_s, ph_s = w * ss, h * ss
            bg_h = self._parent_bg.lstrip("#")
            fill_h = self._fill.lstrip("#")
            bord_h = self._border.lstrip("#")
            bg_rgb = (int(bg_h[0:2], 16), int(bg_h[2:4], 16), int(bg_h[4:6], 16))
            fill_rgba = (int(fill_h[0:2], 16), int(fill_h[2:4], 16), int(fill_h[4:6], 16), 255)
            bord_rgba = (int(bord_h[0:2], 16), int(bord_h[2:4], 16), int(bord_h[4:6], 16), 255)
            canvas_im = Image.new("RGB", (pw_s, ph_s), bg_rgb)
            ov = Image.new("RGBA", (pw_s, ph_s), (0, 0, 0, 0))
            d = ImageDraw.Draw(ov)
            rad = max(4, (ph_s - 4) // 2)
            d.rounded_rectangle([1, 1, pw_s - 2, ph_s - 2], radius=rad, fill=fill_rgba, outline=bord_rgba, width=ss)
            canvas_im.paste(ov, (0, 0), mask=ov.getchannel("A"))
            out = canvas_im.resize((w, h), Image.Resampling.LANCZOS)
            self._pill_photo = ImageTk.PhotoImage(out, master=self)
            self.create_image(0, 0, image=self._pill_photo, anchor=tk.NW)
        except Exception:
            draw_round_rectangle(self, 1, 1, w - 2, h - 2, r=max(4, (h - 2) // 2), fill=self._fill, outline=self._border, width=1)
        tx = px
        if self._icon_photo is not None:
            self.create_image(px + scale_px(5, scale=self._scale), h // 2, image=self._icon_photo)
            tx += icon_gap
        self.create_text(tx, h // 2, text=self._text, fill=self._fg, font=FONT_SMALL, anchor=tk.W)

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
