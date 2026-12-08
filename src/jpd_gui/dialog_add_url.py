"""AddUrlDialog: Liquid Glass URL input dialog."""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from jpd_gui.dialog_common import _is_valid_http_url, get_dpi_scale
from jpd_gui.dialog_widgets import (
    GlassInputBox,
    ModalAfterTracker,
    bind_modal_keyboard_focus_navigation,
    center_modal_on_parent,
    max_client_size_for_work_area,
    modal_surface_palette,
    release_widget_tree_photos,
    set_programmatic_focus,
)
from jpd_gui.i18n import tr
from jpd_gui.theme import (
    FONT_BODY,
    FONT_HEADING,
    FONT_SMALL,
    FONT_TITLE,
    THEME,
    apply_dark_titlebar,
    apply_window_icon,
    bind_dark_titlebar_lifecycle,
    create_modern_button,
    dialog_font,
    is_opaque_mode,
    scale_px,
    setup_global_ttk_theme,
)


class AddUrlDialog:
    """Liquid Glass manual URL entry dialog matching Stage F-1 modal tokens."""

    def __init__(
        self,
        parent: tk.Tk,
        on_submit: Optional[Callable[[str], None]] = None,
        initial_url: str = "",
    ):
        self.parent = parent
        self.on_submit = on_submit
        self.submitted_url: Optional[str] = None
        self._timers: Optional[ModalAfterTracker] = None
        self._build_ui(initial_url)

    def _build_ui(self, initial_url: str = ""):
        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        footer_bg = self._pal["footer"]
        fg_sec = THEME["text_secondary"]

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self.top.configure(bg=bg)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        self._timers = ModalAfterTracker(self.top)
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        win_w = scale_px(520, scale=s)
        win_h = scale_px(184, scale=s)
        min_w = scale_px(460, scale=s)
        min_h = scale_px(164, scale=s)

        self.top.title(tr("dlg_add_title"))
        self.top.geometry(f"{win_w}x{win_h}")
        self.top.minsize(min_w, min_h)
        self.top.resizable(True, False)
        try:
            if self.parent is not None and self.parent.winfo_exists() and self.parent.winfo_viewable():
                self.top.transient(self.parent)
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        try:
            self.top.grab_set()
        except Exception:
            pass

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)

        pad_x = scale_px(22, scale=s)
        body = tk.Frame(self._root_panel, bg=bg)
        body.grid(row=0, column=0, sticky=tk.EW, padx=pad_x, pady=(scale_px(18, scale=s), scale_px(16, scale=s)))

        tk.Label(body, text=tr("dlg_add_url_lbl"), bg=bg, fg=fg_sec, font=FONT_HEADING, anchor=tk.W).pack(
            fill=tk.X, pady=(0, scale_px(6, scale=s))
        )

        self.url_var = tk.StringVar(master=self.top, value=initial_url)
        self._url_box = GlassInputBox(
            body,
            textvariable=self.url_var,
            icon_name="link",
            height=38,
            parent_bg=bg,
        )
        self._url_box.pack(fill=tk.X)
        self.url_entry = self._url_box.entry

        self.lbl_error = tk.Label(body, text="", bg=bg, fg=THEME["danger"], font=FONT_SMALL, anchor=tk.W)

        def _on_url_change(*_args):
            val = self.url_var.get().strip()
            if not val or _is_valid_http_url(val):
                self._url_box.set_error(False)
                if self.lbl_error.winfo_ismapped():
                    self.lbl_error.pack_forget()
                    self._fit_window_height()
            else:
                self._url_box.set_error(True)
                self.lbl_error.config(text=tr("dlg_add_err_format"))
                if not self.lbl_error.winfo_ismapped():
                    self.lbl_error.pack(fill=tk.X, pady=(scale_px(6, scale=s), 0))
                    self._fit_window_height()

        self.url_var.trace_add("write", _on_url_change)

        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)

        self.btn_frame = tk.Frame(self._root_panel, bg=footer_bg, padx=pad_x, pady=scale_px(14, scale=s))
        self.btn_frame.grid(row=2, column=0, sticky=tk.EW)

        self.btn_cancel = create_modern_button(
            self.btn_frame,
            text=tr("dlg_add_btn_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(34, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=dialog_font(13, semibold=True, scale=s),
            specular=False,
        )
        self.btn_cancel.pack(side=tk.LEFT)

        self.btn_ok = create_modern_button(
            self.btn_frame,
            text=tr("dlg_add_btn_download"),
            command=self._on_ok,
            kind="primary",
            height=scale_px(38, scale=s),
            padx=scale_px(16, scale=s),
            pady=0,
            radius=scale_px(12, scale=s),
            font=dialog_font(13, weight="bold", scale=s),
            specular=False,
        )
        self.btn_ok.pack(side=tk.RIGHT)

        if initial_url and initial_url.strip():
            _on_url_change()
        self.top.update_idletasks()
        req_h = max(win_h, self._root_panel.winfo_reqheight() + 2)
        req_w = max(win_w, self._root_panel.winfo_reqwidth() + 2)
        max_w, max_h = max_client_size_for_work_area(self.parent or self.top, margin_x=12, margin_y=12)
        clamped_w = min(req_w, max_w)
        clamped_h = min(req_h, max_h)
        self.top.minsize(min(min_w, clamped_w), min(req_h, clamped_h))
        center_modal_on_parent(self.top, self.parent, clamped_w, clamped_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_ok,
            on_escape=self._on_cancel,
            explicit_enter_widgets=(self.btn_cancel, self.btn_ok),
        )

        try:
            self.top.deiconify()
            self.top.update_idletasks()
            self._url_box._redraw()
            self.top.lift()
            self.top.attributes("-topmost", True)
            if self._timers:
                self._timers.schedule(500, self._release_topmost)
            self.top.focus_force()
        except Exception:
            pass
        set_programmatic_focus(self.top, self.url_entry)

    def _release_topmost(self):
        try:
            if self.top.winfo_exists():
                self.top.attributes("-topmost", False)
        except Exception:
            pass

    def _fit_window_height(self):
        try:
            if not self.top.winfo_exists():
                return
            self.top.update_idletasks()
            s = getattr(self, "_scale", 1.0)
            max_w, max_h = max_client_size_for_work_area(self.top, margin_x=12, margin_y=12)
            cur_w = min(max(self.top.winfo_width(), self._root_panel.winfo_reqwidth(), scale_px(520, scale=s)), max_w)
            req_h = min(max(scale_px(184, scale=s), self._root_panel.winfo_reqheight() + 2), max_h)
            self.top.geometry(f"{cur_w}x{req_h}")
        except Exception:
            pass

    def _on_ok(self):
        u = self.url_var.get().strip()
        if not u:
            self._url_box.set_error(True)
            self.lbl_error.config(text=tr("dlg_add_err_empty"))
            if not self.lbl_error.winfo_ismapped():
                self.lbl_error.pack(fill=tk.X, pady=(scale_px(6, scale=self._scale), 0))
                self._fit_window_height()
            self.url_entry.focus_set()
            return
        if not _is_valid_http_url(u):
            self._url_box.set_error(True)
            self.lbl_error.config(text=tr("dlg_add_err_format"))
            if not self.lbl_error.winfo_ismapped():
                self.lbl_error.pack(fill=tk.X, pady=(scale_px(6, scale=self._scale), 0))
                self._fit_window_height()
            self.url_entry.focus_set()
            return

        self.submitted_url = u
        if self._timers:
            self._timers.cancel_all()
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        cb = self.on_submit
        self.on_submit = None
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        if cb:
            cb(u)

    def _on_cancel(self):
        self.submitted_url = None
        if self._timers:
            self._timers.cancel_all()
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        self.on_submit = None
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass

    def close(self):
        self._on_cancel()
