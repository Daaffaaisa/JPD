"""FeedbackDialog: Liquid Glass hybrid feedback & bug report dialog (GitHub Issues, Discord PM, Email)."""

from __future__ import annotations

import platform
import tkinter as tk
import urllib.parse
import webbrowser
from typing import Callable, Optional

from jpd_core.release_notes import (
    SUPPORT_DISCORD_PM_URL,
    SUPPORT_EMAIL,
    SUPPORT_GITHUB_ISSUES_URL,
)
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


def build_system_info_summary() -> str:
    """Builds a concise, PII-free diagnostic summary suitable for bug reports."""
    os_str = f"{platform.system()} {platform.release()} ({platform.machine() or 'x64'})"
    ff_state = "Not detected"
    try:
        from jpd_core.ffmpeg_manager import find_existing_ffmpeg

        ff_path, ff_src = find_existing_ffmpeg()
        if ff_path:
            ff_state = f"Available ({ff_src})"
    except Exception:
        pass
    return (
        f"App: Just Press Download v{APP_VERSION}\n"
        f"OS: {os_str}\n"
        f"FFmpeg: {ff_state}"
    )


def build_support_mailto_url(sys_info: Optional[str] = None) -> str:
    """Builds a pre-filled `mailto:` URL for bug reports & feedback."""
    info = sys_info or build_system_info_summary()
    subject = f"Just Press Download v{APP_VERSION} - Feedback / Bug Report"
    body = (
        "Describe your feedback or bug here:\n\n\n"
        "--- System Info ---\n"
        f"{info}\n"
    )
    qs = urllib.parse.urlencode({"subject": subject, "body": body}, quote_via=urllib.parse.quote)
    return f"mailto:{SUPPORT_EMAIL}?{qs}"


class FeedbackDialog:
    """In-app Liquid Glass popup offering GitHub Issues, Discord PM, and Email feedback channels."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_open_url: Optional[Callable[[str], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
    ):
        self.parent = parent
        self._on_open_url = on_open_url
        self.on_close = on_close
        self._closed: bool = False
        self._restore_parent_grab: bool = isinstance(self.parent, tk.Toplevel)
        self.system_info_text: str = build_system_info_summary()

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
        self.top.title(tr("fb_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        self._timers = ModalAfterTracker(self.top)

        self._title_font = dialog_font(16, weight="bold", display=True, scale=s)
        self._sub_font = dialog_font(12, scale=s)
        self._hdr_font = dialog_font(13, semibold=True, scale=s)
        self._body_font = dialog_font(12, scale=s)
        self._mono_font = dialog_font(11, mono=True, scale=s)
        self._btn_sec_font = dialog_font(12, semibold=True, scale=s)
        self._btn_prim_font = dialog_font(13, weight="bold", scale=s)

        win_w = scale_px(540, scale=s)
        pad_x = scale_px(22, scale=s)
        card_desc_wrap = scale_px(330, scale=s)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)
        self._root_panel.rowconfigure(0, weight=1)

        self._body_scroller = ScrollableModalBody(self._root_panel, bg=bg, scale=s)
        self._body_scroller.grid(row=0, column=0, sticky=tk.NSEW)
        body = self._body_scroller.body
        body.columnconfigure(0, weight=1)

        # Header
        hdr = tk.Frame(body, bg=bg)
        hdr.pack(fill=tk.X, padx=pad_x, pady=(scale_px(18, scale=s), scale_px(12, scale=s)))
        self.lbl_title = tk.Label(
            hdr,
            text=tr("fb_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=self._title_font,
            anchor="w",
        )
        self.lbl_title.pack(fill=tk.X)
        self.lbl_subtitle = tk.Label(
            hdr,
            text=tr("fb_subtitle"),
            bg=bg,
            fg=THEME["text_secondary"],
            font=self._sub_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_subtitle.pack(fill=tk.X, pady=(scale_px(4, scale=s), 0))

        # Channel 1: GitHub Issues
        self.btn_github = self._build_channel_card(
            body,
            title=tr("fb_github_title"),
            desc=tr("fb_github_desc"),
            btn_text=tr("fb_github_btn"),
            command=self._open_github,
            accent=THEME["accent_primary"],
            bg=bg,
            card_bg=card_bg,
            pad_x=pad_x,
            wrap_w=card_desc_wrap,
            s=s,
        )

        # Channel 2: Discord PM
        self.btn_discord = self._build_channel_card(
            body,
            title=tr("fb_discord_title"),
            desc=tr("fb_discord_desc"),
            btn_text=tr("fb_discord_btn"),
            command=self._open_discord,
            accent="#818cf8",
            bg=bg,
            card_bg=card_bg,
            pad_x=pad_x,
            wrap_w=card_desc_wrap,
            s=s,
        )

        # Channel 3: Email + Copy Email
        card_email = GlassCardBox(body, padx=14, pady=12, radius=12, parent_bg=bg, min_height=74)
        card_email.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        em_row = tk.Frame(card_email.body, bg=card_bg)
        em_row.pack(fill=tk.X)
        em_left = tk.Frame(em_row, bg=card_bg)
        em_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            em_left,
            text=tr("fb_email_title", email=SUPPORT_EMAIL),
            bg=card_bg,
            fg="#34d399",
            font=self._hdr_font,
            anchor="w",
        ).pack(fill=tk.X)
        tk.Label(
            em_left,
            text=tr("fb_email_desc"),
            bg=card_bg,
            fg=THEME["text_secondary"],
            font=self._body_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=scale_px(285, scale=s),
        ).pack(fill=tk.X, pady=(scale_px(3, scale=s), 0))

        em_btns = tk.Frame(em_row, bg=card_bg)
        em_btns.pack(side=tk.RIGHT, padx=(scale_px(8, scale=s), 0), anchor=tk.CENTER)
        self.btn_email = create_modern_button(
            em_btns,
            tr("fb_email_btn"),
            self._open_email,
            kind="secondary",
            height=scale_px(30, scale=s),
            padx=scale_px(10, scale=s),
            pady=0,
            radius=scale_px(8, scale=s),
            font=self._btn_sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_email.pack(side=tk.TOP, fill=tk.X)
        self.btn_copy_email = create_modern_button(
            em_btns,
            tr("fb_copy_email"),
            self._copy_email,
            kind="ghost",
            height=scale_px(24, scale=s),
            padx=scale_px(8, scale=s),
            pady=0,
            radius=scale_px(7, scale=s),
            font=dialog_font(11, scale=s),
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            specular=False,
        )
        self.btn_copy_email.pack(side=tk.TOP, fill=tk.X, pady=(scale_px(4, scale=s), 0))

        # System Info helper card
        card_sys = GlassCardBox(body, padx=14, pady=10, radius=12, parent_bg=bg, min_height=66)
        card_sys.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(14, scale=s)))
        sys_row = tk.Frame(card_sys.body, bg=card_bg)
        sys_row.pack(fill=tk.X)
        sys_left = tk.Frame(sys_row, bg=card_bg)
        sys_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            sys_left,
            text=tr("fb_sysinfo_title"),
            bg=card_bg,
            fg=THEME["text_muted"],
            font=dialog_font(11, semibold=True, scale=s),
            anchor="w",
        ).pack(fill=tk.X)
        tk.Label(
            sys_left,
            text=self.system_info_text,
            bg=card_bg,
            fg=THEME["text_secondary"],
            font=self._mono_font,
            anchor="w",
            justify=tk.LEFT,
        ).pack(fill=tk.X, pady=(scale_px(3, scale=s), 0))

        self.btn_copy_sysinfo = create_modern_button(
            sys_row,
            tr("fb_copy_sysinfo"),
            self._copy_sysinfo,
            kind="secondary",
            height=scale_px(30, scale=s),
            padx=scale_px(10, scale=s),
            pady=0,
            radius=scale_px(8, scale=s),
            font=self._btn_sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_copy_sysinfo.pack(side=tk.RIGHT, padx=(scale_px(8, scale=s), 0), anchor=tk.CENTER)

        # Footer
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)
        self.footer = tk.Frame(self._root_panel, bg=footer_bg, padx=pad_x, pady=scale_px(12, scale=s))
        self.footer.grid(row=2, column=0, sticky=tk.EW)

        self.btn_close = create_modern_button(
            self.footer,
            tr("fb_close"),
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
            explicit_enter_widgets=(
                self.btn_github,
                self.btn_discord,
                self.btn_email,
                self.btn_copy_email,
                self.btn_copy_sysinfo,
                self.btn_close,
            ),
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

    def _build_channel_card(
        self,
        parent: tk.Widget,
        *,
        title: str,
        desc: str,
        btn_text: str,
        command: Callable[[], None],
        accent: str,
        bg: str,
        card_bg: str,
        pad_x: int,
        wrap_w: int,
        s: float,
    ):
        card = GlassCardBox(parent, padx=14, pady=12, radius=12, parent_bg=bg, min_height=66)
        card.pack(fill=tk.X, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        row = tk.Frame(card.body, bg=card_bg)
        row.pack(fill=tk.X)
        left = tk.Frame(row, bg=card_bg)
        left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(left, text=title, bg=card_bg, fg=accent, font=self._hdr_font, anchor="w").pack(fill=tk.X)
        tk.Label(
            left,
            text=desc,
            bg=card_bg,
            fg=THEME["text_secondary"],
            font=self._body_font,
            anchor="w",
            justify=tk.LEFT,
            wraplength=wrap_w,
        ).pack(fill=tk.X, pady=(scale_px(3, scale=s), 0))
        btn = create_modern_button(
            row,
            btn_text,
            command,
            kind="secondary",
            height=scale_px(32, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(8, scale=s),
            font=self._btn_sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        btn.pack(side=tk.RIGHT, padx=(scale_px(10, scale=s), 0), anchor=tk.CENTER)
        return btn

    def _launch_url(self, url: str) -> None:
        if callable(self._on_open_url):
            self._on_open_url(url)
            return
        try:
            webbrowser.open(url, new=2)
        except Exception:
            pass

    def _open_github(self) -> None:
        self._launch_url(SUPPORT_GITHUB_ISSUES_URL)

    def _open_discord(self) -> None:
        self._launch_url(SUPPORT_DISCORD_PM_URL)

    def _open_email(self) -> None:
        self._launch_url(build_support_mailto_url(self.system_info_text))

    def _copy_text_with_feedback(self, text: str, btn, default_label: str) -> None:
        try:
            self.top.clipboard_clear()
            self.top.clipboard_append(text)
            self.top.update()
        except Exception:
            pass
        try:
            btn.config(text=tr("fb_copied"))
            self._timers.schedule(1800, lambda: btn.config(text=default_label) if not self._closed else None)
        except Exception:
            pass

    def _copy_email(self) -> None:
        self._copy_text_with_feedback(SUPPORT_EMAIL, self.btn_copy_email, tr("fb_copy_email"))

    def _copy_sysinfo(self) -> None:
        self._copy_text_with_feedback(self.system_info_text, self.btn_copy_sysinfo, tr("fb_copy_sysinfo"))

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
