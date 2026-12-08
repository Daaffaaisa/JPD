"""ExtensionInstallGuideDialog: Liquid Glass in-app popup explaining browser extension setup."""

from __future__ import annotations

import os
import tkinter as tk
from typing import Callable, Optional

from jpd_gui.dialog_common import get_dpi_scale
from jpd_gui.dialog_widgets import (
    GlassCardBox,
    ModalAfterTracker,
    ScrollableModalBody,
    bind_modal_keyboard_focus_navigation,
    center_modal_on_parent,
    max_client_size_for_work_area,
    modal_surface_palette,
    release_widget_tree_photos,
    set_programmatic_focus,
)
from jpd_gui.i18n import tr
from jpd_gui.theme import (
    THEME,
    apply_dark_titlebar,
    apply_window_icon,
    bind_dark_titlebar_lifecycle,
    create_modern_button,
    dialog_font,
    scale_px,
    setup_global_ttk_theme,
)


class ExtensionInstallGuideDialog:
    """In-app Liquid Glass popup guide for installing the browser extension."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        extensions_dir: Optional[str] = None,
        docs_path: Optional[str] = None,
        on_open_folder: Optional[Callable[[], None]] = None,
        on_open_docs: Optional[Callable[[], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
    ):
        self.parent = parent
        self.extensions_dir = extensions_dir
        self.docs_path = docs_path
        self.on_open_folder = on_open_folder
        self.on_open_docs = on_open_docs
        self.on_close = on_close
        self._closed: bool = False
        self._restore_parent_grab: bool = isinstance(self.parent, tk.Toplevel)

        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        card_bg = self._pal["card"]
        footer_bg = self._pal["footer"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        self.top.title(tr("ext_guide_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        self._timers = ModalAfterTracker(self.top)

        self._title_font = dialog_font(16, weight="bold", display=True, scale=s)
        self._sub_font = dialog_font(12, scale=s)
        self._hdr_font = dialog_font(13, semibold=True, scale=s)
        self._body_font = dialog_font(12, scale=s)
        self._note_font = dialog_font(11, scale=s)
        self._btn_sec_font = dialog_font(12, semibold=True, scale=s)
        self._btn_prim_font = dialog_font(13, weight="bold", scale=s)

        win_w = scale_px(560, scale=s)
        pad_x = scale_px(22, scale=s)
        wrap_w = win_w - pad_x * 2 - scale_px(32, scale=s)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)
        self._root_panel.rowconfigure(0, weight=1)

        self._body_scroller = ScrollableModalBody(self._root_panel, bg=bg, scale=s)
        self._body_scroller.grid(row=0, column=0, sticky=tk.NSEW)
        body = self._body_scroller.body
        body.columnconfigure(0, weight=1)

        # Header
        hdr_frame = tk.Frame(body, bg=bg)
        hdr_frame.pack(fill=tk.X, padx=pad_x, pady=(scale_px(18, scale=s), scale_px(12, scale=s)))
        self.lbl_title = tk.Label(
            hdr_frame,
            text=tr("ext_guide_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=self._title_font,
            anchor="w",
            justify=tk.LEFT,
        )
        self.lbl_title.pack(fill=tk.X)
        self.lbl_subtitle = tk.Label(
            hdr_frame,
            text=tr("ext_guide_subtitle"),
            bg=bg,
            fg=THEME["text_secondary"],
            font=self._sub_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_subtitle.pack(fill=tk.X, pady=(scale_px(4, scale=s), 0))

        # Card 1: Chromium browsers
        self._card_chromium = GlassCardBox(
            body,
            padx=14,
            pady=12,
            radius=12,
            parent_bg=bg,
            min_height=80,
        )
        self._card_chromium.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        self.lbl_chromium_hdr = tk.Label(
            self._card_chromium.body,
            text=tr("ext_guide_chromium_hdr"),
            bg=card_bg,
            fg=THEME["accent_primary"],
            font=self._hdr_font,
            anchor="w",
            justify=tk.LEFT,
        )
        self.lbl_chromium_hdr.pack(fill=tk.X)
        self.lbl_chromium_steps = tk.Label(
            self._card_chromium.body,
            text=tr("ext_guide_chromium_steps"),
            bg=card_bg,
            fg=THEME["text_primary"],
            font=self._body_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=wrap_w,
        )
        self.lbl_chromium_steps.pack(fill=tk.X, pady=(scale_px(6, scale=s), 0))

        # Card 2: Firefox
        self._card_firefox = GlassCardBox(
            body,
            padx=14,
            pady=12,
            radius=12,
            parent_bg=bg,
            min_height=70,
        )
        self._card_firefox.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        self.lbl_firefox_hdr = tk.Label(
            self._card_firefox.body,
            text=tr("ext_guide_firefox_hdr"),
            bg=card_bg,
            fg=THEME["accent_primary"],
            font=self._hdr_font,
            anchor="w",
            justify=tk.LEFT,
        )
        self.lbl_firefox_hdr.pack(fill=tk.X)
        self.lbl_firefox_steps = tk.Label(
            self._card_firefox.body,
            text=tr("ext_guide_firefox_steps"),
            bg=card_bg,
            fg=THEME["text_primary"],
            font=self._body_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=wrap_w,
        )
        self.lbl_firefox_steps.pack(fill=tk.X, pady=(scale_px(6, scale=s), 0))

        # Subtle note
        self.lbl_note = tk.Label(
            body,
            text=tr("ext_guide_note"),
            bg=bg,
            fg=THEME["text_muted"],
            font=self._note_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_note.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(14, scale=s)))

        # Footer divider + action bar
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)
        self.footer = tk.Frame(
            self._root_panel,
            bg=footer_bg,
            padx=pad_x,
            pady=scale_px(12, scale=s),
        )
        self.footer.grid(row=2, column=0, sticky=tk.EW)

        left_btns = tk.Frame(self.footer, bg=footer_bg)
        left_btns.pack(side=tk.LEFT)
        btn_gap = scale_px(8, scale=s)

        self.btn_open_folder = create_modern_button(
            left_btns,
            tr("ext_guide_open_folder"),
            self._handle_open_folder,
            kind="secondary",
            icon="folder",
            height=scale_px(34, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=self._btn_sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
            icon_size=scale_px(14, scale=s),
        )
        self.btn_open_folder.pack(side=tk.LEFT)
        if not (self.on_open_folder or (self.extensions_dir and os.path.isdir(self.extensions_dir))):
            self.btn_open_folder.config(state="disabled")

        self.btn_open_md = create_modern_button(
            left_btns,
            tr("ext_guide_open_md"),
            self._handle_open_docs,
            kind="secondary",
            height=scale_px(34, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=self._btn_sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_open_md.pack(side=tk.LEFT, padx=(btn_gap, 0))
        if not (self.on_open_docs or (self.docs_path and os.path.isfile(self.docs_path))):
            self.btn_open_md.config(state="disabled")

        self.btn_close = create_modern_button(
            self.footer,
            tr("ext_guide_close"),
            self.close,
            kind="primary",
            height=scale_px(36, scale=s),
            padx=scale_px(18, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=self._btn_prim_font,
            specular=False,
        )
        self.btn_close.pack(side=tk.RIGHT)

        self.top.protocol("WM_DELETE_WINDOW", self.close)
        try:
            self.top.transient(self.parent)
        except Exception:
            pass

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent or self.top, margin_x=16, margin_y=16)
        footer_h = self.footer.winfo_reqheight() + 2
        req_w = min(max(win_w, self.footer.winfo_reqwidth()), max_w)
        req_h = min(self._body_scroller.content_reqheight() + footer_h + scale_px(6, scale=s), max_h)
        center_modal_on_parent(self.top, self.parent, req_w, req_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self.close,
            on_escape=self.close,
            explicit_enter_widgets=(self.btn_open_folder, self.btn_open_md, self.btn_close),
        )
        bind_dark_titlebar_lifecycle(self.top)
        self.top.deiconify()
        try:
            self.top.lift()
            if self._restore_parent_grab:
                self.top.grab_set()
        except Exception:
            pass
        set_programmatic_focus(self.top, self.btn_close)

    def _handle_open_folder(self):
        if callable(self.on_open_folder):
            self.on_open_folder()
            return
        if self.extensions_dir and os.path.isdir(self.extensions_dir):
            try:
                os.startfile(self.extensions_dir)
            except Exception:
                pass

    def _handle_open_docs(self):
        if callable(self.on_open_docs):
            self.on_open_docs()
            return
        if self.docs_path and os.path.isfile(self.docs_path):
            try:
                os.startfile(self.docs_path)
            except Exception:
                pass

    def refresh_language(self):
        """Re-translates all live strings when the user switches EN <-> ID."""
        try:
            if not self.top.winfo_exists():
                return
        except Exception:
            return
        self.top.title(tr("ext_guide_title"))
        self.lbl_title.config(text=tr("ext_guide_title"))
        self.lbl_subtitle.config(text=tr("ext_guide_subtitle"))
        self.lbl_chromium_hdr.config(text=tr("ext_guide_chromium_hdr"))
        self.lbl_chromium_steps.config(text=tr("ext_guide_chromium_steps"))
        self.lbl_firefox_hdr.config(text=tr("ext_guide_firefox_hdr"))
        self.lbl_firefox_steps.config(text=tr("ext_guide_firefox_steps"))
        self.lbl_note.config(text=tr("ext_guide_note"))
        self.btn_open_folder.config(text=tr("ext_guide_open_folder"))
        self.btn_open_md.config(text=tr("ext_guide_open_md"))
        self.btn_close.config(text=tr("ext_guide_close"))

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._timers.cancel_all()
        except Exception:
            pass
        try:
            if self._restore_parent_grab:
                self.top.grab_release()
        except Exception:
            pass
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        if self._restore_parent_grab and self.parent is not None:
            try:
                if self.parent.winfo_exists():
                    self.parent.grab_set()
                    self.parent.lift()
                    self.parent.focus_set()
            except Exception:
                pass
        cb = self.on_close
        self.on_close = None
        if callable(cb):
            try:
                cb()
            except Exception:
                pass
