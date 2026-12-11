"""WhatsNewDialog: Liquid Glass post-update changelog popup ("What's New in vX.Y.Z")."""

from __future__ import annotations

import tkinter as tk
import webbrowser
from typing import Any, Callable, Optional

from jpd_core.release_notes import get_whats_new_content
from jpd_core.updater import APP_VERSION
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
from jpd_gui.settings import settings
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


class WhatsNewDialog:
    """Shows release highlights once after an app update (or on demand from Settings)."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        version: str = APP_VERSION,
        lang: Optional[str] = None,
        on_open_url: Optional[Callable[[str], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
    ):
        self.parent = parent
        self._on_open_url = on_open_url
        self.on_close = on_close
        self._closed: bool = False
        self._restore_parent_grab: bool = isinstance(self.parent, tk.Toplevel)

        resolved_lang = lang or settings.get_language()
        self.content = get_whats_new_content(version, resolved_lang)
        self.version = self.content["version"]
        self.release_url = self.content["release_url"]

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
        self._scale = get_dpi_scale(self.parent or self.top)
        s = self._scale
        self._dot_photos: list[Any] = []

        self.top.configure(bg=bg)
        self.top.title(self.content["title"])
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        self._timers = ModalAfterTracker(self.top)

        self._badge_font = dialog_font(10, weight="bold", scale=s)
        self._title_font = dialog_font(17, weight="bold", display=True, scale=s)
        self._sub_font = dialog_font(12, scale=s)
        self._item_title_font = dialog_font(13, semibold=True, scale=s)
        self._item_desc_font = dialog_font(12, scale=s)
        self._btn_sec_font = dialog_font(12, semibold=True, scale=s)
        self._btn_prim_font = dialog_font(13, weight="bold", scale=s)

        win_w = scale_px(550, scale=s)
        pad_x = scale_px(22, scale=s)
        wrap_w = win_w - pad_x * 2 - scale_px(44, scale=s)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)
        self._root_panel.rowconfigure(0, weight=1)

        self._body_scroller = ScrollableModalBody(self._root_panel, bg=bg, scale=s)
        self._body_scroller.grid(row=0, column=0, sticky=tk.NSEW)
        body = self._body_scroller.body
        body.columnconfigure(0, weight=1)

        # Header with version badge
        hdr = tk.Frame(body, bg=bg)
        hdr.pack(fill=tk.X, padx=pad_x, pady=(scale_px(18, scale=s), scale_px(12, scale=s)))

        badge_lbl = tk.Label(
            hdr,
            text=tr("wn_badge", version=self.version),
            bg="#15324a",
            fg=THEME["accent_glow"],
            font=self._badge_font,
            padx=scale_px(8, scale=s),
            pady=scale_px(2, scale=s),
        )
        badge_lbl.pack(anchor="w", pady=(0, scale_px(6, scale=s)))

        self.lbl_title = tk.Label(
            hdr,
            text=self.content["title"],
            bg=bg,
            fg=THEME["text_primary"],
            font=self._title_font,
            anchor="w",
        )
        self.lbl_title.pack(fill=tk.X)

        self.lbl_subtitle = tk.Label(
            hdr,
            text=self.content["subtitle"],
            bg=bg,
            fg=THEME["text_secondary"],
            font=self._sub_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_subtitle.pack(fill=tk.X, pady=(scale_px(4, scale=s), 0))

        # Highlight cards
        self._highlight_labels: list[tk.Label] = []
        for idx, (h_title, h_desc) in enumerate(self.content["highlights"]):
            card = GlassCardBox(body, padx=14, pady=10, radius=12, parent_bg=bg, min_height=56)
            card.pack(
                fill=tk.X,
                padx=pad_x,
                pady=(0, scale_px(14 if idx == len(self.content["highlights"]) - 1 else 8, scale=s)),
            )
            row = tk.Frame(card.body, bg=card_bg)
            row.pack(fill=tk.X)

            dot_sz = scale_px(8, scale=s)
            dot = tk.Canvas(row, width=dot_sz, height=dot_sz, bg=card_bg, highlightthickness=0, bd=0)
            dot.pack(side=tk.LEFT, anchor=tk.N, pady=(scale_px(5, scale=s), 0), padx=(0, scale_px(10, scale=s)))
            try:
                from PIL import Image, ImageDraw, ImageTk

                ss = 4
                rgb16 = dot.winfo_rgb(card_bg)
                bg_rgba = (rgb16[0] >> 8, rgb16[1] >> 8, rgb16[2] >> 8, 255)
                di = Image.new("RGBA", (dot_sz * ss, dot_sz * ss), bg_rgba)
                ImageDraw.Draw(di, "RGBA").ellipse(
                    (ss // 2, ss // 2, dot_sz * ss - ss // 2 - 1, dot_sz * ss - ss // 2 - 1),
                    fill=(56, 189, 248, 255),
                )
                dph = ImageTk.PhotoImage(di.resize((dot_sz, dot_sz), Image.Resampling.LANCZOS), master=dot)
                self._dot_photos.append(dph)
                dot.create_image(0, 0, image=dph, anchor=tk.NW)
            except Exception:
                dot.create_oval(0, 0, dot_sz - 1, dot_sz - 1, fill=THEME["accent_primary"], outline=THEME["accent_primary"])

            col = tk.Frame(row, bg=card_bg)
            col.pack(side=tk.LEFT, fill=tk.X, expand=True)
            lt = tk.Label(
                col,
                text=h_title,
                bg=card_bg,
                fg=THEME["text_primary"],
                font=self._item_title_font,
                anchor="w",
                justify=tk.LEFT,
                wraplength=wrap_w,
            )
            lt.pack(fill=tk.X)
            ld = tk.Label(
                col,
                text=h_desc,
                bg=card_bg,
                fg=THEME["text_secondary"],
                font=self._item_desc_font,
                anchor="w",
                justify=tk.LEFT,
                wraplength=wrap_w,
            )
            ld.pack(fill=tk.X, pady=(scale_px(2, scale=s), 0))
            self._highlight_labels.append(lt)

        # Footer
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)
        self.footer = tk.Frame(self._root_panel, bg=footer_bg, padx=pad_x, pady=scale_px(12, scale=s))
        self.footer.grid(row=2, column=0, sticky=tk.EW)

        self.btn_github = create_modern_button(
            self.footer,
            tr("wn_btn_github"),
            self._open_release,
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
        self.btn_github.pack(side=tk.LEFT)

        self.btn_close = create_modern_button(
            self.footer,
            tr("wn_btn_close"),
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
        req_w = min(win_w, max_w)
        req_h = min(self._body_scroller.content_reqheight() + footer_h + scale_px(6, scale=s), max_h)
        center_modal_on_parent(self.top, self.parent, req_w, req_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self.close,
            on_escape=self.close,
            explicit_enter_widgets=(self.btn_github, self.btn_close),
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

    def _open_release(self) -> None:
        if callable(self._on_open_url):
            self._on_open_url(self.release_url)
            return
        try:
            webbrowser.open(self.release_url, new=2)
        except Exception:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._timers.cancel_all()
        except Exception:
            pass
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        if self._restore_parent_grab:
            try:
                if self.parent is not None and self.parent.winfo_exists():
                    self.parent.grab_set()
                    self.parent.lift()
            except Exception:
                pass
        if callable(self.on_close):
            try:
                self.on_close()
            except Exception:
                pass
