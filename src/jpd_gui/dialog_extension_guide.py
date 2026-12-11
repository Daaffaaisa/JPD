"""ExtensionInstallGuideDialog: Visual step-by-step Liquid Glass popup for browser extension setup."""

from __future__ import annotations

import os
import tkinter as tk
from typing import Callable, Optional

from PIL import ImageTk

from jpd_gui.dialog_common import get_dpi_scale
from jpd_gui.dialog_widgets import (
    GlassCardBox,
    GlassCheckBox,
    GlassSegmentedTabButton,
    ModalAfterTracker,
    ScrollableModalBody,
    bind_modal_keyboard_focus_navigation,
    center_modal_on_parent,
    max_client_size_for_work_area,
    modal_surface_palette,
    release_widget_tree_photos,
    set_programmatic_focus,
)
from jpd_gui.ext_guide_illustrations import render_extension_step_image
from jpd_gui.i18n import tr
from jpd_gui.settings import settings
from jpd_gui.theme import (
    THEME,
    Tooltip,
    apply_dark_titlebar,
    apply_window_icon,
    bind_dark_titlebar_lifecycle,
    create_modern_button,
    dialog_font,
    is_reduced_motion,
    scale_px,
    setup_global_ttk_theme,
)

_BROWSER_STEPS: dict[str, tuple[tuple[str, str], ...]] = {
    "chromium": (
        ("ext_guide_c_s1_title", "ext_guide_c_s1_desc"),
        ("ext_guide_c_s2_title", "ext_guide_c_s2_desc"),
        ("ext_guide_c_s3_title", "ext_guide_c_s3_desc"),
        ("ext_guide_c_s4_title", "ext_guide_c_s4_desc"),
    ),
    "firefox": (
        ("ext_guide_f_s1_title", "ext_guide_f_s1_desc"),
        ("ext_guide_f_s2_title", "ext_guide_f_s2_desc"),
        ("ext_guide_f_s3_title", "ext_guide_f_s3_desc"),
    ),
}

_CHROMIUM_FLAVORS: tuple[tuple[str, str, str], ...] = (
    ("chrome", "Chrome", "chrome://extensions"),
    ("edge", "Edge", "edge://extensions"),
    ("brave", "Brave", "brave://extensions"),
    ("opera", "Opera", "opera://extensions"),
)

_BROWSER_COPY_URLS: dict[str, str] = {
    "chrome": "chrome://extensions",
    "edge": "edge://extensions",
    "brave": "brave://extensions",
    "opera": "opera://extensions",
    "firefox": "about:debugging#/runtime/this-firefox",
}


class AnimatedStepIndicator(tk.Canvas):
    """4x-supersampled anti-aliased step indicator with smooth animated pill morph/slide between bullets."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        total: int,
        current: int = 0,
        accent_rgb: tuple[int, int, int] = (56, 189, 248),
        bg_hex: str = "#161d2e",
        scale: float = 1.0,
        on_select: Optional[Callable[[int], None]] = None,
    ):
        self._scale = max(0.75, float(scale or 1.0))
        self._bg_hex = bg_hex
        self._accent = accent_rgb
        self._muted = (112, 128, 158)
        self._on_select = on_select
        self._total = max(1, int(total))
        self._target_idx = max(0, min(self._total - 1, int(current)))
        self._anim_from = float(self._target_idx)
        self._anim_to = float(self._target_idx)
        self._anim_t = 1.0
        self._anim_after_id: Optional[str] = None
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._hit_boxes: list[tuple[int, int]] = []

        self._dot_d = max(7, scale_px(8, scale=self._scale))
        self._pill_w = max(18, scale_px(24, scale=self._scale))
        self._gap = max(5, scale_px(6, scale=self._scale))
        self._pad_x = max(2, scale_px(2, scale=self._scale))
        self._pad_y = max(2, scale_px(3, scale=self._scale))

        w, h = self._compute_canvas_size()
        super().__init__(
            parent,
            width=w,
            height=h,
            bg=bg_hex,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=False,
        )
        self.bind("<Button-1>", self._on_click, add="+")
        self._render_frame(self._anim_from, self._anim_to, 1.0)

    def _compute_canvas_size(self) -> tuple[int, int]:
        n = self._total
        w = self._pad_x * 2 + self._pill_w + max(0, n - 1) * (self._dot_d + self._gap)
        h = self._pad_y * 2 + self._dot_d
        return w, h

    def configure_steps(
        self,
        total: int,
        current: int,
        *,
        accent_rgb: tuple[int, int, int],
        animate: bool = True,
    ) -> None:
        new_total = max(1, int(total))
        new_idx = max(0, min(new_total - 1, int(current)))
        self._accent = accent_rgb

        if new_total != self._total:
            self._cancel_anim()
            self._total = new_total
            self._target_idx = new_idx
            self._anim_from = float(new_idx)
            self._anim_to = float(new_idx)
            self._anim_t = 1.0
            w, h = self._compute_canvas_size()
            self.configure(width=w, height=h)
            self._render_frame(self._anim_from, self._anim_to, 1.0)
            return

        if new_idx == self._target_idx and self._anim_t >= 1.0:
            self._render_frame(float(new_idx), float(new_idx), 1.0)
            return

        prev_idx = self._target_idx
        self._target_idx = new_idx
        self._cancel_anim()

        if not animate or is_reduced_motion():
            self._anim_from = float(new_idx)
            self._anim_to = float(new_idx)
            self._anim_t = 1.0
            self._render_frame(self._anim_from, self._anim_to, 1.0)
            return

        self._anim_from = float(prev_idx)
        self._anim_to = float(new_idx)
        self._anim_t = 0.0
        self._step_anim()

    def _cancel_anim(self) -> None:
        if self._anim_after_id is not None:
            try:
                self.after_cancel(self._anim_after_id)
            except Exception:
                pass
            self._anim_after_id = None

    def _step_anim(self) -> None:
        self._anim_after_id = None
        try:
            if not self.winfo_exists():
                return
        except Exception:
            return
        self._anim_t = min(1.0, self._anim_t + 0.085)  # ~12 frames * 16ms ~= 190-220ms
        # Smooth ease-out cubic curve
        eased = 1.0 - (1.0 - self._anim_t) ** 3
        self._render_frame(self._anim_from, self._anim_to, eased)
        if self._anim_t < 1.0:
            try:
                self._anim_after_id = self.after(16, self._step_anim)
            except Exception:
                self._anim_after_id = None

    def _render_frame(self, from_idx: float, to_idx: float, progress: float) -> None:
        from PIL import Image, ImageDraw

        w, h = self._compute_canvas_size()
        ss = 4
        try:
            rgb16 = self.winfo_rgb(self._bg_hex)
            bg_rgba = (rgb16[0] >> 8, rgb16[1] >> 8, rgb16[2] >> 8, 255)
        except Exception:
            bg_rgba = (22, 29, 46, 255)

        im = Image.new("RGBA", (w * ss, h * ss), bg_rgba)
        draw = ImageDraw.Draw(im, "RGBA")

        # Per-bullet weights: smoothly morph old active pill -> dot while growing new active pill
        from_i = int(round(from_idx))
        to_i = int(round(to_idx))
        weights: list[float] = []
        for i in range(self._total):
            if from_i == to_i:
                w_i = 1.0 if i == to_i else 0.0
            elif i == from_i:
                w_i = 1.0 - progress
            elif i == to_i:
                w_i = progress
            else:
                w_i = 0.0
            weights.append(w_i)

        # Normalize active extra width so total bar width stays rock-steady during slide
        extra_total = float(self._pill_w - self._dot_d)
        cur_x = float(self._pad_x)
        y1 = float(self._pad_y)
        y2 = float(self._pad_y + self._dot_d)
        hit_boxes: list[tuple[int, int]] = []

        for i in range(self._total):
            wi = weights[i]
            bw = float(self._dot_d) + extra_total * wi
            r = int(round((self._dot_d * ss) / 2.0))
            cr = int(round(self._muted[0] + (self._accent[0] - self._muted[0]) * wi))
            cg = int(round(self._muted[1] + (self._accent[1] - self._muted[1]) * wi))
            cb = int(round(self._muted[2] + (self._accent[2] - self._muted[2]) * wi))
            alpha = int(round(165 + 90 * wi))
            x1_hi = int(round(cur_x * ss))
            x2_hi = int(round((cur_x + bw) * ss))
            y1_hi = int(round(y1 * ss))
            y2_hi = int(round(y2 * ss))
            draw.rounded_rectangle((x1_hi, y1_hi, x2_hi, y2_hi), radius=r, fill=(cr, cg, cb, alpha))
            hit_boxes.append((int(cur_x - self._gap * 0.5), int(cur_x + bw + self._gap * 0.5)))
            cur_x += bw + self._gap

        self._hit_boxes = hit_boxes
        final_im = im.resize((w, h), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(final_im, master=self)
        self.delete("all")
        self.create_image(0, 0, image=self._photo, anchor=tk.NW)

    def _on_click(self, event) -> None:
        if not callable(self._on_select):
            return
        ex = int(getattr(event, "x", -1))
        for idx, (x1, x2) in enumerate(self._hit_boxes):
            if x1 <= ex <= x2:
                self._on_select(idx)
                return

    def cleanup(self) -> None:
        self._cancel_anim()
        self._photo = None


class ExtensionInstallGuideDialog:
    """In-app Liquid Glass visual step-by-step guide for installing the browser extension."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        extensions_dir: Optional[str] = None,
        docs_path: Optional[str] = None,
        on_open_folder: Optional[Callable[[], None]] = None,
        on_open_docs: Optional[Callable[[], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
        show_never_again: bool = False,
        settings_manager=None,
    ):
        self.parent = parent
        self.extensions_dir = extensions_dir
        self.docs_path = docs_path
        self.on_open_folder = on_open_folder
        self.on_open_docs = on_open_docs
        self.on_close = on_close
        self.show_never_again = bool(show_never_again)
        self._sm = settings_manager if settings_manager is not None else settings
        self._closed: bool = False
        self._restore_parent_grab: bool = isinstance(self.parent, tk.Toplevel)

        self._active_browser: str = "chromium"
        self._chromium_flavor: str = "chrome"
        self._step_index: int = 0
        self._step_photo: Optional[ImageTk.PhotoImage] = None
        self._copy_reset_after_id: Optional[str] = None
        self._copy_path_reset_after_id: Optional[str] = None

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

        self.top.configure(bg=bg)
        self.top.title(tr("ext_guide_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        self._timers = ModalAfterTracker(self.top)

        self._title_font = dialog_font(16, weight="bold", display=True, scale=s)
        self._sub_font = dialog_font(12, scale=s)
        self._step_kicker_font = dialog_font(11, weight="bold", scale=s)
        self._step_title_font = dialog_font(14, weight="bold", scale=s)
        self._body_font = dialog_font(12, scale=s)
        self._note_font = dialog_font(11, scale=s)
        self._btn_sec_font = dialog_font(12, semibold=True, scale=s)
        self._btn_prim_font = dialog_font(13, weight="bold", scale=s)

        win_w = scale_px(600, scale=s)
        pad_x = scale_px(22, scale=s)
        self._illus_w = scale_px(526, scale=s)
        self._illus_h = scale_px(214, scale=s)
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
        hdr_frame.pack(fill=tk.X, padx=pad_x, pady=(scale_px(16, scale=s), scale_px(10, scale=s)))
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

        # Browser tab switcher (Chromium vs Firefox)
        tab_bar = tk.Frame(body, bg=bg, height=scale_px(32, scale=s))
        tab_bar.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        tab_bar.pack_propagate(False)

        self._browser_tabs: dict[str, GlassSegmentedTabButton] = {}
        self.tab_chromium = GlassSegmentedTabButton(
            tab_bar,
            text=tr("ext_guide_tab_chromium"),
            command=lambda: self.select_browser("chromium"),
            active=True,
            parent_bg=bg,
        )
        self.tab_chromium.pack(side=tk.LEFT, padx=(0, scale_px(6, scale=s)))
        self._browser_tabs["chromium"] = self.tab_chromium

        self.tab_firefox = GlassSegmentedTabButton(
            tab_bar,
            text=tr("ext_guide_tab_firefox"),
            command=lambda: self.select_browser("firefox"),
            active=False,
            parent_bg=bg,
        )
        self.tab_firefox.pack(side=tk.LEFT)
        self._browser_tabs["firefox"] = self.tab_firefox

        # Compact URL & Chromium browser flavor bar (Chrome | Edge | Brave | Opera + Copy URL)
        url_bar = tk.Frame(body, bg=bg, height=scale_px(30, scale=s))
        url_bar.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        url_bar.pack_propagate(False)

        self._flavor_frame = tk.Frame(url_bar, bg=bg)
        self._flavor_frame.pack(side=tk.LEFT, fill=tk.Y)
        self._flavor_buttons: dict[str, GlassSegmentedTabButton] = {}
        flavor_font = dialog_font(11, semibold=True, scale=s)
        for idx_f, (fkey, flabel, _furl) in enumerate(_CHROMIUM_FLAVORS):
            fb = GlassSegmentedTabButton(
                self._flavor_frame,
                text=flabel,
                command=lambda k=fkey: self.select_chromium_flavor(k),
                active=(fkey == self._chromium_flavor),
                parent_bg=bg,
                font=flavor_font,
            )
            fb.pack(side=tk.LEFT, padx=(0, scale_px(4, scale=s) if idx_f < len(_CHROMIUM_FLAVORS) - 1 else 0))
            self._flavor_buttons[fkey] = fb

        self.lbl_active_url = tk.Label(
            url_bar,
            text=self.current_copy_url(),
            bg=bg,
            fg=THEME["accent_glow"],
            font=dialog_font(11, mono=True, scale=s),
            anchor="e",
        )
        self.btn_copy_url = create_modern_button(
            url_bar,
            tr("ext_guide_copy_url"),
            self._handle_copy_url,
            kind="secondary",
            height=scale_px(28, scale=s),
            padx=scale_px(10, scale=s),
            pady=0,
            radius=scale_px(8, scale=s),
            font=dialog_font(11, semibold=True, scale=s),
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_copy_url.pack(side=tk.RIGHT)
        self.lbl_active_url.pack(side=tk.RIGHT, padx=(scale_px(8, scale=s), scale_px(8, scale=s)))

        # Visual Step Card
        self._step_card = GlassCardBox(
            body,
            padx=14,
            pady=12,
            radius=14,
            parent_bg=bg,
            min_height=310,
        )
        self._step_card.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(10, scale=s)))

        # Illustration canvas/label
        self.lbl_illustration = tk.Label(
            self._step_card.body,
            bg=card_bg,
            bd=0,
            highlightthickness=0,
        )
        self.lbl_illustration.pack(pady=(0, scale_px(10, scale=s)))

        # Step header + counter row
        step_meta_row = tk.Frame(self._step_card.body, bg=card_bg)
        step_meta_row.pack(fill=tk.X)
        self.lbl_step_counter = tk.Label(
            step_meta_row,
            text="",
            bg=card_bg,
            fg=THEME["accent_primary"],
            font=self._step_kicker_font,
            anchor="w",
        )
        self.lbl_step_counter.pack(side=tk.LEFT)

        self.step_indicator = AnimatedStepIndicator(
            step_meta_row,
            total=len(_BROWSER_STEPS[self._active_browser]),
            current=0,
            accent_rgb=(56, 189, 248),
            bg_hex=card_bg,
            scale=s,
            on_select=self.set_step,
        )
        self.step_indicator.pack(side=tk.RIGHT, anchor=tk.CENTER)

        self.lbl_step_title = tk.Label(
            self._step_card.body,
            text="",
            bg=card_bg,
            fg=THEME["text_primary"],
            font=self._step_title_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=wrap_w,
        )
        self.lbl_step_title.pack(fill=tk.X, pady=(scale_px(4, scale=s), scale_px(4, scale=s)))

        self.lbl_step_desc = tk.Label(
            self._step_card.body,
            text="",
            bg=card_bg,
            fg=THEME["text_secondary"],
            font=self._body_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=wrap_w,
            height=3,
        )
        self.lbl_step_desc.pack(fill=tk.X)

        # Step navigation row (Prev / Next)
        nav_row = tk.Frame(self._step_card.body, bg=card_bg)
        nav_row.pack(fill=tk.X, pady=(scale_px(8, scale=s), 0))

        self.btn_prev = create_modern_button(
            nav_row,
            tr("ext_guide_btn_prev"),
            self.prev_step,
            kind="secondary",
            height=scale_px(30, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(8, scale=s),
            font=self._btn_sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_prev.pack(side=tk.LEFT)

        self.btn_next = create_modern_button(
            nav_row,
            tr("ext_guide_btn_next"),
            self.next_step,
            kind="secondary",
            height=scale_px(30, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(8, scale=s),
            font=self._btn_sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_next.pack(side=tk.RIGHT)

        # Optional "Never show this again on startup" checkbox
        init_never = not (
            self._sm.get_show_extension_guide_on_startup()
            if hasattr(self._sm, "get_show_extension_guide_on_startup")
            else True
        )
        self.never_show_var = tk.BooleanVar(master=self.top, value=bool(init_never))
        self.cb_never_show: Optional[GlassCheckBox] = None
        if self.show_never_again:
            self.cb_never_show = GlassCheckBox(
                body,
                text=tr("ext_guide_never_show"),
                variable=self.never_show_var,
                command=self._on_never_show_toggled,
                parent_bg=bg,
                font=self._body_font,
            )
            self.cb_never_show.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(6, scale=s)))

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
        self.lbl_note.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(12, scale=s)))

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

        self.btn_copy_path = create_modern_button(
            left_btns,
            tr("ext_guide_copy_path"),
            self._handle_copy_folder_path,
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
        self.btn_open_folder = self.btn_copy_path
        self.btn_copy_path.pack(side=tk.LEFT)
        if self.extensions_dir and os.path.isdir(self.extensions_dir):
            self._copy_path_tip = Tooltip(self.btn_copy_path, os.path.abspath(self.extensions_dir), delay=200)
        else:
            self.btn_copy_path.config(state="disabled")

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

        # Render initial step before measuring geometry (no animation on initial open)
        self._render_current_step(animate=False)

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

        explicit_list = [
            self.tab_chromium,
            self.tab_firefox,
            *self._flavor_buttons.values(),
            self.btn_copy_url,
            self.btn_prev,
            self.btn_next,
            self.btn_copy_path,
            self.btn_open_md,
            self.btn_close,
        ]
        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self.close,
            on_escape=self.close,
            explicit_enter_widgets=tuple(explicit_list),
        )
        self.top.bind("<Left>", lambda _e: self.prev_step(), add="+")
        self.top.bind("<Right>", lambda _e: self.next_step(), add="+")
        bind_dark_titlebar_lifecycle(self.top)
        self.top.deiconify()
        try:
            self.top.lift()
            if self._restore_parent_grab:
                self.top.grab_set()
        except Exception:
            pass
        set_programmatic_focus(self.top, self.btn_close)

    def _current_lang(self) -> str:
        try:
            return self._sm.get_language() if hasattr(self._sm, "get_language") else settings.get_language()
        except Exception:
            return "id"

    def current_copy_url(self) -> str:
        if self._active_browser == "firefox":
            return _BROWSER_COPY_URLS["firefox"]
        return _BROWSER_COPY_URLS.get(self._chromium_flavor, "chrome://extensions")

    def select_chromium_flavor(self, flavor: str) -> None:
        key = str(flavor or "chrome").lower()
        if key not in self._flavor_buttons:
            key = "chrome"
        self._chromium_flavor = key
        for fkey, btn in self._flavor_buttons.items():
            btn.set_active(fkey == key)
        if self._active_browser != "chromium":
            self.select_browser("chromium")
            return
        self._sync_url_bar()
        self._render_current_step(animate=False)

    def _sync_url_bar(self) -> None:
        is_ff = self._active_browser == "firefox"
        try:
            if is_ff:
                self._flavor_frame.pack_forget()
            else:
                if not self._flavor_frame.winfo_manager():
                    self._flavor_frame.pack(side=tk.LEFT, fill=tk.Y)
            self.lbl_active_url.config(
                text=self.current_copy_url(),
                fg="#fb923c" if is_ff else THEME["accent_glow"],
            )
        except Exception:
            pass

    def select_browser(self, browser: str) -> None:
        key = "firefox" if str(browser or "").lower() == "firefox" else "chromium"
        if key == self._active_browser and self._step_photo is not None:
            return
        self._active_browser = key
        self._step_index = 0
        for bkey, btn in self._browser_tabs.items():
            btn.set_active(bkey == key)
        self._sync_url_bar()
        self._render_current_step(animate=False)

    def set_step(self, idx: int) -> None:
        steps = _BROWSER_STEPS[self._active_browser]
        clamped = max(0, min(len(steps) - 1, int(idx)))
        if clamped == self._step_index and self._step_photo is not None:
            return
        self._step_index = clamped
        self._render_current_step(animate=True)

    def prev_step(self) -> None:
        if self._step_index > 0:
            self.set_step(self._step_index - 1)

    def next_step(self) -> None:
        steps = _BROWSER_STEPS[self._active_browser]
        if self._step_index < len(steps) - 1:
            self.set_step(self._step_index + 1)

    def _render_current_step(self, *, animate: bool = False) -> None:
        steps = _BROWSER_STEPS[self._active_browser]
        total = len(steps)
        idx = max(0, min(total - 1, self._step_index))
        self._step_index = idx
        title_key, desc_key = steps[idx]

        accent = "#fb923c" if self._active_browser == "firefox" else THEME["accent_primary"]
        accent_rgb = (251, 146, 60) if self._active_browser == "firefox" else (56, 189, 248)
        self.lbl_step_counter.config(
            text=tr("ext_guide_step_counter", cur=idx + 1, total=total),
            fg=accent,
        )
        self.lbl_step_title.config(text=tr(title_key))
        self.lbl_step_desc.config(text=tr(desc_key))
        self.step_indicator.configure_steps(total, idx, accent_rgb=accent_rgb, animate=animate)

        self.btn_prev.config(state="normal" if idx > 0 else "disabled")
        self.btn_next.config(state="normal" if idx < total - 1 else "disabled")

        try:
            pil_im = render_extension_step_image(
                self._active_browser,
                idx,
                width=self._illus_w,
                height=self._illus_h,
                lang=self._current_lang(),
                scale=self._scale,
                chromium_url=self.current_copy_url(),
            )
            self._step_photo = ImageTk.PhotoImage(pil_im, master=self.top)
            self.lbl_illustration.config(image=self._step_photo)
        except Exception:
            pass

    def _handle_copy_url(self) -> None:
        url = self.current_copy_url()
        try:
            self.top.clipboard_clear()
            self.top.clipboard_append(url)
            self.top.update()
        except Exception:
            pass
        try:
            self.btn_copy_url.config(text=tr("ext_guide_copied"))
            if self._copy_reset_after_id:
                try:
                    self.top.after_cancel(self._copy_reset_after_id)
                except Exception:
                    pass
            self._copy_reset_after_id = self.top.after(
                1800,
                lambda: self.btn_copy_url.config(text=tr("ext_guide_copy_url")) if not self._closed else None,
            )
        except Exception:
            pass

    def _handle_copy_folder_path(self) -> None:
        path_val = os.path.abspath(self.extensions_dir) if self.extensions_dir else ""
        if not path_val:
            return
        try:
            self.top.clipboard_clear()
            self.top.clipboard_append(path_val)
            self.top.update()
        except Exception:
            pass
        try:
            self.btn_copy_path.config(text=tr("ext_guide_path_copied"))
            if self._copy_path_reset_after_id:
                try:
                    self.top.after_cancel(self._copy_path_reset_after_id)
                except Exception:
                    pass
            self._copy_path_reset_after_id = self.top.after(
                1800,
                lambda: self.btn_copy_path.config(text=tr("ext_guide_copy_path")) if not self._closed else None,
            )
        except Exception:
            pass

    def _on_never_show_toggled(self) -> None:
        if hasattr(self._sm, "set_show_extension_guide_on_startup"):
            self._sm.set_show_extension_guide_on_startup(not bool(self.never_show_var.get()))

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
        """Re-translates all live strings and re-renders illustration when switching EN <-> ID."""
        try:
            if not self.top.winfo_exists():
                return
            self.top.title(tr("ext_guide_title"))
            self.lbl_title.config(text=tr("ext_guide_title"))
            self.lbl_subtitle.config(text=tr("ext_guide_subtitle"))
            self.tab_chromium.config(text=tr("ext_guide_tab_chromium"))
            self.tab_firefox.config(text=tr("ext_guide_tab_firefox"))
            self.btn_copy_url.config(text=tr("ext_guide_copy_url"))
            self.btn_prev.config(text=tr("ext_guide_btn_prev"))
            self.btn_next.config(text=tr("ext_guide_btn_next"))
            if self.cb_never_show is not None:
                self.cb_never_show.config(text=tr("ext_guide_never_show"))
            self.lbl_note.config(text=tr("ext_guide_note"))
            self.btn_copy_path.config(text=tr("ext_guide_copy_path"))
            self.btn_open_md.config(text=tr("ext_guide_open_md"))
            self.btn_close.config(text=tr("ext_guide_close"))
            self._sync_url_bar()
            self._render_current_step(animate=False)
        except Exception:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.show_never_again:
            try:
                self._on_never_show_toggled()
            except Exception:
                pass
        try:
            self.step_indicator.cleanup()
        except Exception:
            pass
        try:
            self._timers.cancel_all()
        except Exception:
            pass
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            self._step_photo = None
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
