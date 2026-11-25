from enum import Enum
import os
import time
import urllib.parse
import tkinter as tk
from tkinter import ttk, filedialog
from typing import Any, Callable, Optional

from idm_gui.settings import settings
from idm_gui.i18n import (
    tr,
    get_current_lang,
    format_size_id,
    format_time_left,
    get_category_display_name,
    get_canonical_category_key,
    CATEGORY_KEYS,
)
from idm_gui.theme import (
    THEME,
    FONT_DISPLAY,
    FONT_TITLE,
    FONT_HEADING,
    FONT_BODY,
    FONT_SMALL,
    RADIUS_BTN,
    RADIUS_ROW,
    create_modern_button,
    draw_round_rectangle,
    draw_skeleton_shimmer,
    get_dpi_scale,
    is_opaque_mode,
    is_reduced_motion,
    scale_px,
    setup_global_ttk_theme,
    apply_window_icon,
)
from idm_gui.dialog_widgets import (
    GlassCardBox,
    GlassCheckBox,
    GlassInputBox,
    GlassPillBadge,
    GlassSelectBox,
    ModalAfterTracker,
    bind_modal_keyboard_focus_navigation,
    center_modal_on_parent,
    middle_ellipsis,
    modal_surface_palette,
)
from idm_gui.details_panel import get_large_ext_tile_pil
from idm_gui.glass_table import extract_ext_label


class DialogAction(str, Enum):
    START = "START"
    LATER = "LATER"
    CANCEL = "CANCEL"


def _is_valid_download_url(url: str) -> bool:
    u = (url or "").strip()
    if not u:
        return False
    parsed = urllib.parse.urlparse(u)
    return parsed.scheme.lower() in ("http", "https", "ftp") and bool(parsed.netloc)


def _is_writable_destination(path_str: str) -> bool:
    p = (path_str or "").strip()
    if not p:
        return False
    try:
        abs_p = os.path.abspath(p)
        target_dir = abs_p if os.path.isdir(abs_p) else os.path.dirname(abs_p)
        probe_dir = target_dir
        while probe_dir and not os.path.exists(probe_dir):
            parent = os.path.dirname(probe_dir)
            if parent == probe_dir:
                return False
            probe_dir = parent
        if not probe_dir or not os.path.isdir(probe_dir):
            return False
        return os.access(probe_dir, os.W_OK)
    except Exception:
        return False


def _derive_filename_from_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
        raw = urllib.parse.unquote(os.path.basename(parsed.path or ""))
        clean = raw.strip().strip("\\/")
        if not clean:
            return ""
        _, ext = os.path.splitext(clean)
        return clean if ext else ""
    except Exception:
        return ""


class DownloadInfoDialog:
    """Liquid Glass 'New download' modal dialog matching the Stage F-1 redesign."""

    def __init__(
        self,
        parent: tk.Tk,
        url: str,
        title: str = "",
        probed_size: int = 0,
        category: str = "Video",
        default_folder: Optional[str] = None,
        on_action: Optional[Callable[[DialogAction, str, str, int], None]] = None,
        is_suspicious: bool = False,
        security_warning: Optional[str] = None,
        is_probing: bool = False,
    ):
        self.parent = parent
        self.url = url
        self.title = title or "download.bin"
        self.probed_size = probed_size
        self.category = get_canonical_category_key(category)
        self.action = DialogAction.CANCEL
        self.on_action = on_action
        self.is_suspicious = is_suspicious
        self.security_warning = security_warning
        self.is_probing = is_probing

        downloads_dir = default_folder or os.path.join(os.path.expanduser("~"), "Downloads")
        self.cat_folder = settings.get_category_path(self.category, default_base=downloads_dir)
        self.output_path = os.path.join(self.cat_folder, self.title)

        self._timers: Optional[ModalAfterTracker] = None
        self._shimmer_after_id: Optional[str] = None
        self._shimmer_phase: float = 0.0
        self._desc_expanded: bool = False
        self._last_auto_title: str = self.title
        self._syncing_url_path: bool = False
        self._tk_icon: Optional[Any] = None
        self._chev_r_photo: Optional[Any] = None
        self._chev_d_photo: Optional[Any] = None

        self._build_ui()

    def _build_ui(self):
        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        card_bg = self._pal["card"]
        footer_bg = self._pal["footer"]
        fg = THEME["text_primary"]
        fg_sec = THEME["text_secondary"]
        fg_muted = THEME["text_muted"]

        self.top = tk.Toplevel(self.parent)
        apply_window_icon(self.top)
        self._timers = ModalAfterTracker(self.top)
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        win_w = scale_px(568, scale=s)
        win_h = scale_px(406, scale=s)
        min_w = scale_px(540, scale=s)
        min_h = scale_px(290, scale=s)

        self.top.title(tr("dlg_info_title"))
        self.top.geometry(f"{win_w}x{win_h}")
        self.top.minsize(min_w, min_h)
        self.top.resizable(True, True)
        self.top.configure(bg=bg)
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

        # Root panel directly filling native dark-titlebar window without extra frame seam
        self._root_panel = tk.Frame(
            self.top,
            bg=bg,
            bd=0,
            highlightthickness=0,
        )
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)

        pad_x = scale_px(22, scale=s)
        row_idx = 0

        # Optional Adware / Double-Extension Alert Banner
        if self.is_suspicious and self.security_warning:
            banner = tk.Frame(
                self._root_panel,
                bg=THEME["danger_surface"],
                highlightthickness=1,
                highlightbackground=THEME["danger_border"],
                padx=scale_px(12, scale=s),
                pady=scale_px(8, scale=s),
            )
            banner.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(scale_px(16, scale=s), 0))
            self.lbl_security_warning = tk.Label(
                banner,
                text=f"⚠ {self.security_warning}",
                bg=THEME["danger_surface"],
                fg=THEME["danger_text"],
                font=FONT_SMALL,
                wraplength=scale_px(490, scale=s),
                justify=tk.LEFT,
                anchor=tk.W,
            )
            self.lbl_security_warning.pack(fill=tk.X)
            row_idx += 1
        else:
            self.lbl_security_warning = None

        # 1. Link Input Section
        sec_link = tk.Frame(self._root_panel, bg=bg)
        sec_link.grid(
            row=row_idx,
            column=0,
            sticky=tk.EW,
            padx=pad_x,
            pady=(scale_px(18 if row_idx == 0 else 12, scale=s), scale_px(12, scale=s)),
        )
        row_idx += 1

        tk.Label(sec_link, text=tr("dlg_info_url"), bg=bg, fg=fg_sec, font=FONT_HEADING, anchor=tk.W).pack(
            fill=tk.X, pady=(0, scale_px(6, scale=s))
        )
        self.url_var = tk.StringVar(master=self.top, value=self.url)
        self._url_box = GlassInputBox(
            sec_link,
            textvariable=self.url_var,
            icon_name="link",
            height=38,
            parent_bg=bg,
        )
        self._url_box.pack(fill=tk.X)
        self.url_entry = self._url_box.entry

        self._lbl_url_err = tk.Label(sec_link, text="", bg=bg, fg=THEME["danger"], font=FONT_SMALL, anchor=tk.W)

        def _on_url_trace(*_args):
            cur = self.url_var.get().strip()
            if cur and _is_valid_download_url(cur):
                self._url_box.set_error(False)
                if self._lbl_url_err.winfo_ismapped():
                    self._lbl_url_err.pack_forget()
                    self._fit_window_height()
                derived = _derive_filename_from_url(cur)
                if derived and not self._syncing_url_path:
                    cur_p = self.path_var.get().strip()
                    cur_base = os.path.basename(cur_p) if cur_p else self.title
                    if cur_base == self._last_auto_title and derived != self._last_auto_title:
                        cur_dir = os.path.dirname(os.path.abspath(cur_p)) if cur_p else self.cat_folder
                        self.title = derived
                        self._last_auto_title = derived
                        self._syncing_url_path = True
                        try:
                            self.path_var.set(os.path.join(cur_dir, derived))
                        finally:
                            self._syncing_url_path = False
            self._sync_connection_badge()

        self.url_var.trace_add("write", _on_url_trace)

        # 2. File Summary Card (info_frame)
        self.info_frame = GlassCardBox(
            self._root_panel,
            padx=14,
            pady=12,
            radius=12,
            parent_bg=bg,
        )
        self.info_frame.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(14, scale=s)))
        row_idx += 1
        card_body = self.info_frame.body
        card_body.columnconfigure(1, weight=1)

        # Left: 44px File Extension Tile
        self.icon_label = tk.Label(card_body, bg=card_bg, bd=0)
        self.icon_label.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(12, scale=s)), sticky=tk.W)
        self._update_app_icon(self.title)

        # Middle: Bold Filename + Probing / Size + Shimmer Row
        self._cur_filename = os.path.basename(self.output_path) or self.title
        self._lbl_filename = tk.Label(
            card_body,
            text=self._cur_filename,
            bg=card_bg,
            fg=fg,
            font=FONT_HEADING,
            anchor=tk.W,
        )
        self._lbl_filename.grid(row=0, column=1, sticky=tk.EW, padx=(0, scale_px(10, scale=s)))
        self._filename_tip = self._bind_tooltip(self._lbl_filename, self._cur_filename)

        status_row = tk.Frame(card_body, bg=card_bg)
        status_row.grid(row=1, column=1, sticky=tk.EW, padx=(0, scale_px(10, scale=s)), pady=(scale_px(3, scale=s), 0))

        is_stream = self._is_stream_url(self.url)
        if self.probed_size > 0:
            size_text = format_size_id(self.probed_size)
        elif is_stream:
            size_text = "Stream HD (1080p MP4)"
        elif self.is_probing and self.probed_size <= 0:
            size_text = tr("dlg_info_probing")
        else:
            size_text = format_size_id(self.probed_size)

        self.lbl_size = tk.Label(status_row, text=size_text, bg=card_bg, fg=fg_muted, font=FONT_SMALL, anchor=tk.W)
        self.lbl_size.pack(side=tk.LEFT)

        self._shimmer_w = scale_px(116, scale=s)
        self._shimmer_h = scale_px(10, scale=s)
        self._shimmer_canvas = tk.Canvas(
            status_row,
            width=self._shimmer_w,
            height=self._shimmer_h,
            bg=card_bg,
            highlightthickness=0,
            bd=0,
        )
        if self.is_probing and self.probed_size <= 0 and not is_stream:
            self._shimmer_canvas.pack(side=tk.LEFT, padx=(scale_px(10, scale=s), 0), pady=(scale_px(2, scale=s), 0))
            self._start_shimmer()

        # Right: Cyan Parallel Connections Pill Chip
        self.conn_label = GlassPillBadge(
            card_body,
            text=self._connection_chip_text(self.url),
            icon_name="bolt",
            parent_bg=card_bg,
        )
        self.conn_label.grid(row=0, column=2, rowspan=2, sticky=tk.E)

        card_body.bind("<Configure>", lambda e: self._fit_card_filename(), add="+")

        # 3. Category Dropdown + "+" Button
        sec_cat = tk.Frame(self._root_panel, bg=bg)
        sec_cat.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(12, scale=s)))
        row_idx += 1

        tk.Label(sec_cat, text=tr("dlg_info_category"), bg=bg, fg=fg_sec, font=FONT_HEADING, anchor=tk.W).pack(
            fill=tk.X, pady=(0, scale_px(6, scale=s))
        )
        cat_row = tk.Frame(sec_cat, bg=bg)
        cat_row.pack(fill=tk.X)

        display_categories = [get_category_display_name(k) for k in CATEGORY_KEYS]
        current_display = get_category_display_name(self.category)
        self.cat_var = tk.StringVar(master=self.top, value=current_display)

        self._cat_select = GlassSelectBox(
            cat_row,
            top=self.top,
            textvariable=self.cat_var,
            values=display_categories,
            on_select=self._on_cat_change,
            width=252,
            height=38,
            parent_bg=bg,
        )
        self._cat_select.pack(side=tk.LEFT)
        self.cat_cb = self._cat_select.compat_proxy()

        # Hidden in UI until persistent custom categories are implemented (see docs/BACKLOG.md);
        # kept instantiated with takefocus=False to preserve internal hooks & avoid orphan Tab stop.
        self.btn_add_cat = create_modern_button(
            cat_row,
            text="+",
            command=self._on_add_category,
            kind="secondary",
            width=scale_px(38, scale=s),
            height=scale_px(38, scale=s),
            padx=0,
            pady=0,
            radius=scale_px(RADIUS_BTN, scale=s),
            tooltip=tr("dlg_info_tip_add_cat"),
        )
        self.btn_add_cat.configure(takefocus=False)

        # 4. Save to Input + Browse Button
        sec_save = tk.Frame(self._root_panel, bg=bg)
        sec_save.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        row_idx += 1

        tk.Label(sec_save, text=tr("dlg_info_save_as"), bg=bg, fg=fg_sec, font=FONT_HEADING, anchor=tk.W).pack(
            fill=tk.X, pady=(0, scale_px(6, scale=s))
        )
        save_row = tk.Frame(sec_save, bg=bg)
        save_row.pack(fill=tk.X)
        save_row.columnconfigure(0, weight=1)

        self.path_var = tk.StringVar(master=self.top, value=self.output_path)
        self._path_box = GlassInputBox(
            save_row,
            textvariable=self.path_var,
            height=38,
            tooltip=self.output_path,
            parent_bg=bg,
        )
        self._path_box.grid(row=0, column=0, sticky=tk.EW)
        self.path_entry = self._path_box.entry

        self.btn_browse = create_modern_button(
            save_row,
            text=tr("dlg_info_browse_btn"),
            command=self._on_browse,
            kind="secondary",
            icon="folder",
            height=scale_px(38, scale=s),
            padx=scale_px(14, scale=s),
            pady=0,
            radius=scale_px(RADIUS_BTN, scale=s),
            tooltip=tr("dlg_info_tip_browse"),
        )
        self.btn_browse.grid(row=0, column=1, padx=(scale_px(8, scale=s), 0))

        self._lbl_path_err = tk.Label(sec_save, text="", bg=bg, fg=THEME["danger"], font=FONT_SMALL, anchor=tk.W)
        self._lbl_path_warn = tk.Label(sec_save, text="", bg=bg, fg=THEME["warning"], font=FONT_SMALL, anchor=tk.W)

        # 5. Single Remember Folder Checkbox + Inline Folder Path
        self.remember_var = tk.BooleanVar(master=self.top, value=False)
        self.cb_remember = GlassCheckBox(
            self._root_panel,
            text=tr("dlg_info_remember", cat=current_display),
            variable=self.remember_var,
            suffix_text=self.cat_folder,
            parent_bg=bg,
        )
        self.cb_remember.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(18, scale=s)))
        row_idx += 1

        def _on_path_var_trace(*_args):
            self._sync_path_feedback()

        self.path_var.trace_add("write", _on_path_var_trace)
        self._sync_path_feedback()

        # 6. Description Disclosure kept in code but NOT gridded/displayed in UI until
        # DownloadTask/DetailsPanel store descriptions (see docs/BACKLOG.md).
        self._desc_sec = tk.Frame(self._root_panel, bg=bg)
        self._desc_toggle = tk.Canvas(
            self._desc_sec,
            height=scale_px(26, scale=s),
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=False,
        )
        self._desc_toggle.pack(fill=tk.X)
        self._load_disclosure_icons()
        self._desc_focused = False
        self._desc_toggle.bind("<Configure>", lambda e: self._draw_desc_toggle(), add="+")
        self._desc_toggle.bind("<Button-1>", lambda e: self._toggle_description(), add="+")
        self._desc_toggle.bind("<space>", lambda e: self._toggle_description(), add="+")
        self._desc_toggle.bind("<Return>", lambda e: self._toggle_description(), add="+")
        self._desc_toggle.bind("<FocusIn>", lambda e: self._set_desc_focus(True), add="+")
        self._desc_toggle.bind("<FocusOut>", lambda e: self._set_desc_focus(False), add="+")
        self._draw_desc_toggle()

        self._desc_var = tk.StringVar(master=self.top, value="")
        self._desc_wrap = tk.Frame(self._desc_sec, bg=bg)
        self._desc_box = GlassInputBox(
            self._desc_wrap,
            textvariable=self._desc_var,
            height=36,
            parent_bg=bg,
        )
        self._desc_box.pack(fill=tk.X, pady=(scale_px(6, scale=s), 0))
        self.desc_entry = self._desc_box.entry
        self.desc_entry.configure(takefocus=False)

        # 7. Hairline Divider + Footer Action Bar (btn_frame strictly after info_frame row)
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=row_idx, column=0, sticky=tk.EW)
        row_idx += 1

        self.btn_frame = tk.Frame(
            self._root_panel,
            bg=footer_bg,
            padx=pad_x,
            pady=scale_px(14, scale=s),
        )
        self.btn_frame.grid(row=row_idx, column=0, sticky=tk.EW)

        self.btn_cancel = create_modern_button(
            self.btn_frame,
            tr("dlg_info_cancel"),
            self._on_cancel,
            kind="ghost",
            height=scale_px(38, scale=s),
            padx=scale_px(14, scale=s),
            pady=0,
            radius=scale_px(RADIUS_BTN, scale=s),
        )
        self.btn_cancel.pack(side=tk.LEFT)

        right_btns = tk.Frame(self.btn_frame, bg=footer_bg)
        right_btns.pack(side=tk.RIGHT)

        # Created left-to-right (btn_later then btn_start) so Tab order matches visual order
        self.btn_later = create_modern_button(
            right_btns,
            tr("dlg_info_download_later"),
            self._on_later,
            kind="secondary",
            height=scale_px(38, scale=s),
            padx=scale_px(16, scale=s),
            pady=0,
            radius=scale_px(RADIUS_BTN, scale=s),
        )
        self.btn_later.pack(side=tk.LEFT)

        self.btn_start = create_modern_button(
            right_btns,
            tr("dlg_info_start_download"),
            self._on_start,
            kind="primary",
            height=scale_px(38, scale=s),
            padx=scale_px(18, scale=s),
            pady=0,
            radius=scale_px(RADIUS_BTN, scale=s),
        )
        self.btn_start.pack(side=tk.LEFT, padx=(scale_px(8, scale=s), 0))

        # Ensure full content height never clips at 125% / 150% DPI or long ID strings
        self.top.update_idletasks()
        req_h = max(win_h, self._root_panel.winfo_reqheight() + 2)
        req_w = max(win_w, self._root_panel.winfo_reqwidth() + 2)
        self.top.minsize(max(min_w, req_w - scale_px(40, scale=s)), max(min_h, req_h - scale_px(40, scale=s)))
        center_modal_on_parent(self.top, self.parent, req_w, req_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_start,
            on_escape=self._handle_escape,
            explicit_enter_widgets=(
                self.btn_cancel,
                self.btn_later,
                self.btn_browse,
                self.btn_add_cat,
                self._cat_select,
                self._desc_toggle,
                self.cb_remember,
            ),
        )

        try:
            self.top.deiconify()
            self.top.lift()
            self.top.attributes("-topmost", True)
            if self._timers:
                self._timers.schedule(500, self._release_topmost)
            self.top.focus_force()
        except Exception:
            pass
        # Focus starts on Link input field AFTER deiconify/focus_force so Toplevel never steals it
        try:
            self.url_entry.focus_set()
        except Exception:
            pass

    def _release_topmost(self):
        try:
            if self.top.winfo_exists():
                self.top.attributes("-topmost", False)
        except Exception:
            pass

    def _handle_escape(self):
        if self._cat_select.is_popup_open():
            self._cat_select.close_popup()
            return
        self._on_cancel()

    def _bind_tooltip(self, widget: tk.Widget, text: str):
        try:
            from idm_gui.theme import Tooltip
            return Tooltip(widget, text)
        except Exception:
            return None

    def _is_stream_url(self, url: str) -> bool:
        return any(d in (url or "") for d in ["youtube.com", "youtu.be", "tiktok.com", "vimeo.com"])

    def _connection_chip_text(self, url: str) -> str:
        if self._is_stream_url(url):
            return tr("dlg_info_accel_stream")
        return tr("dlg_info_accel_parallel", conns=settings.get_max_connections())

    def _sync_connection_badge(self):
        if hasattr(self, "conn_label") and self.conn_label:
            self.conn_label.config(text=self._connection_chip_text(self.url_var.get().strip() or self.url))

    def _load_disclosure_icons(self):
        try:
            from PIL import ImageTk
            from idm_gui.theme import get_hd_icon_image
            sz = scale_px(13, scale=self._scale)
            im_r = get_hd_icon_image("chevron_right", size=sz)
            im_d = get_hd_icon_image("chevron_down", size=sz)
            if im_r is not None:
                self._chev_r_photo = ImageTk.PhotoImage(im_r, master=self._desc_toggle)
            if im_d is not None:
                self._chev_d_photo = ImageTk.PhotoImage(im_d, master=self._desc_toggle)
        except Exception:
            pass

    def _set_desc_focus(self, focused: bool):
        self._desc_focused = bool(focused)
        self._draw_desc_toggle()

    def _draw_desc_toggle(self):
        c = self._desc_toggle
        c.delete("all")
        w = max(120, c.winfo_width())
        h = max(22, int(c.cget("height")))
        if self._desc_focused:
            draw_round_rectangle(c, 1, 1, w - 2, h - 2, r=scale_px(6, scale=self._scale), fill="", outline=THEME["focus_ring"], width=2)
        icon = self._chev_d_photo if self._desc_expanded else self._chev_r_photo
        x0 = scale_px(8, scale=self._scale)
        if icon is not None:
            c.create_image(x0 + scale_px(4, scale=self._scale), h // 2, image=icon)
            txt_x = x0 + scale_px(16, scale=self._scale)
        else:
            glyph = "v" if self._desc_expanded else ">"
            c.create_text(x0, h // 2, text=glyph, fill=THEME["text_muted"], font=FONT_BODY, anchor=tk.W)
            txt_x = x0 + scale_px(14, scale=self._scale)
        c.create_text(txt_x, h // 2, text=tr("dlg_info_add_desc"), fill=THEME["text_secondary"], font=FONT_BODY, anchor=tk.W)

    def _fit_window_height(self):
        try:
            if not self.top.winfo_exists():
                return
            self.top.update_idletasks()
            s = getattr(self, "_scale", 1.0)
            cur_w = max(self.top.winfo_width(), self._root_panel.winfo_reqwidth(), scale_px(568, scale=s))
            req_h = max(scale_px(406, scale=s), self._root_panel.winfo_reqheight() + 2)
            max_h = max(320, self.top.winfo_screenheight() - 60)
            self.top.geometry(f"{cur_w}x{min(req_h, max_h)}")
        except Exception:
            pass

    def _toggle_description(self):
        self._desc_expanded = not self._desc_expanded
        if self._desc_expanded:
            self._desc_wrap.pack(fill=tk.X)
            self._desc_box.entry.focus_set()
        else:
            self._desc_wrap.pack_forget()
        self._draw_desc_toggle()
        self._fit_window_height()
        return "break"

    def _start_shimmer(self):
        self._cancel_shimmer_timer()
        s = getattr(self, "_scale", 1.0)
        try:
            if not self._shimmer_canvas.winfo_ismapped():
                self._shimmer_canvas.pack(side=tk.LEFT, padx=(scale_px(10, scale=s), 0), pady=(scale_px(2, scale=s), 0))
        except Exception:
            pass
        self._draw_shimmer_frame()
        if is_reduced_motion():
            return
        if self._timers:
            self._shimmer_after_id = self._timers.schedule(35, self._tick_shimmer)

    def _draw_shimmer_frame(self):
        try:
            c = self._shimmer_canvas
            if not c.winfo_exists():
                return
            c.delete("all")
            w = max(40, self._shimmer_w)
            h = max(6, self._shimmer_h)
            phase = 0.48 if is_reduced_motion() else self._shimmer_phase
            try:
                from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageTk
                card_h = self._pal["card"].lstrip("#")
                bg_rgb = (int(card_h[0:2], 16), int(card_h[2:4], 16), int(card_h[4:6], 16))
                base = Image.new("RGBA", (w, h), (*bg_rgb, 255))
                ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                ImageDraw.Draw(ov).rounded_rectangle([0, 1, w - 1, h - 2], radius=max(2, h // 2), fill=(52, 66, 92, 170))
                sh_w = max(32, int(w * 0.45))
                cx = int(phase * (w + sh_w)) - sh_w // 2
                wave = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                ImageDraw.Draw(wave).ellipse([cx - sh_w // 2, -2, cx + sh_w // 2, h + 1], fill=(165, 194, 240, 210))
                wave = wave.filter(ImageFilter.GaussianBlur(radius=max(3, h // 2)))
                ov = Image.alpha_composite(ov, wave)
                mask = Image.new("L", (w, h), 0)
                ImageDraw.Draw(mask).rounded_rectangle([0, 1, w - 1, h - 2], radius=max(2, h // 2), fill=255)
                ov.putalpha(ImageChops.multiply(ov.getchannel("A"), mask))
                out = Image.alpha_composite(base, ov).convert("RGB")
                self._shimmer_photo = ImageTk.PhotoImage(out, master=c)
                c.create_image(0, 0, image=self._shimmer_photo, anchor=tk.NW)
            except Exception:
                draw_skeleton_shimmer(
                    c, 0, 1, w - 1, h - 2, r=max(2, h // 3),
                    phase=phase, base_color="#253044", shimmer_color="#495f85",
                )
        except Exception:
            pass

    def _tick_shimmer(self):
        self._shimmer_after_id = None
        if not self.is_probing or self.probed_size > 0:
            return
        self._shimmer_phase = (self._shimmer_phase + 0.055) % 1.0
        self._draw_shimmer_frame()
        if self._timers:
            self._shimmer_after_id = self._timers.schedule(35, self._tick_shimmer)

    def _cancel_shimmer_timer(self):
        if self._shimmer_after_id and self._timers:
            self._timers.cancel(self._shimmer_after_id)
            self._shimmer_after_id = None

    def _stop_shimmer(self):
        self._cancel_shimmer_timer()
        try:
            if hasattr(self, "_shimmer_canvas") and self._shimmer_canvas.winfo_exists():
                self._shimmer_canvas.pack_forget()
        except Exception:
            pass

    def _fit_card_filename(self):
        try:
            w = self._lbl_filename.winfo_width()
            if w > 30:
                self._lbl_filename.config(text=middle_ellipsis(self._cur_filename, w - 4, FONT_HEADING, widget=self._lbl_filename))
        except Exception:
            pass

    def _sync_path_feedback(self):
        try:
            p = self.path_var.get().strip()
            if p:
                abs_p = os.path.abspath(p)
                d = abs_p if os.path.isdir(abs_p) else os.path.dirname(abs_p)
                fname = (os.path.basename(abs_p) if not os.path.isdir(abs_p) else self.title) or self.title
            else:
                d = self.cat_folder
                fname = self.title

            self._cur_filename = fname
            if hasattr(self, "_lbl_filename") and self._lbl_filename.winfo_exists():
                self._fit_card_filename()
                if self._filename_tip:
                    self._filename_tip.set_text(fname)
            self._update_app_icon(fname)

            if hasattr(self, "cb_remember") and self.cb_remember:
                self.cb_remember.set_suffix(d)
            if hasattr(self, "_path_box") and self._path_box:
                self._path_box.set_tooltip(p)
                if p and _is_writable_destination(p):
                    self._path_box.set_error(False)
                    if self._lbl_path_err.winfo_ismapped():
                        self._lbl_path_err.pack_forget()
                        self._fit_window_height()

            if p and not os.path.isdir(p) and os.path.exists(p):
                self._lbl_path_warn.config(text=tr("dlg_info_err_exists"))
                if not self._lbl_path_warn.winfo_ismapped():
                    self._lbl_path_warn.pack(fill=tk.X, pady=(scale_px(4, scale=self._scale), 0))
                    self._fit_window_height()
            else:
                if self._lbl_path_warn.winfo_ismapped():
                    self._lbl_path_warn.pack_forget()
                    self._fit_window_height()
        except Exception:
            pass

    def _update_app_icon(self, filename: str):
        try:
            from PIL import Image, ImageTk
            ext = extract_ext_label(filename, self.url)
            tile_sz = scale_px(44, scale=getattr(self, "_scale", 1.0))
            tile_pil = get_large_ext_tile_pil(ext, size=tile_sz)
            bg_hex = self._pal["card"].lstrip("#")
            bg_rgb = (int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16))
            flat = Image.new("RGB", tile_pil.size, bg_rgb)
            flat.paste(tile_pil, mask=tile_pil.getchannel("A"))
            self._tk_icon = ImageTk.PhotoImage(flat, master=self.top)
            if hasattr(self, "icon_label") and self.icon_label:
                self.icon_label.config(image=self._tk_icon)
        except Exception:
            pass

    def update_probed_size(self, size: int):
        self.probed_size = size
        self.is_probing = False
        self._stop_shimmer()
        try:
            if hasattr(self, "lbl_size") and self.lbl_size and self.lbl_size.winfo_exists():
                is_stream = self._is_stream_url(self.url_var.get().strip() or self.url)
                if size > 0:
                    self.lbl_size.config(text=format_size_id(size))
                elif is_stream:
                    self.lbl_size.config(text="Stream HD (1080p MP4)")
                elif self.is_probing and self.probed_size <= 0:
                    self.lbl_size.config(text=tr("dlg_info_probing"))
                else:
                    self.lbl_size.config(text=format_size_id(size))
                try:
                    is_packed = bool(self.lbl_size.pack_info())
                except Exception:
                    is_packed = False
                if not is_packed:
                    self.lbl_size.pack(side=tk.LEFT)
        except Exception:
            pass

    def _on_add_category(self):
        try:
            from tkinter import simpledialog
            new_cat = simpledialog.askstring(tr("dlg_info_add_cat_title"), tr("dlg_info_add_cat_prompt"), parent=self.top)
            if new_cat and new_cat.strip():
                new_cat = new_cat.strip()
                cur_vals = list(self.cat_cb["values"])
                if new_cat not in cur_vals:
                    cur_vals.append(new_cat)
                    self.cat_cb["values"] = cur_vals
                self.cat_var.set(new_cat)
                self._on_cat_change()
        except Exception:
            pass

    def _on_cat_change(self, event=None):
        cat_disp = self.cat_var.get()
        self.category = get_canonical_category_key(cat_disp)
        cur_file = os.path.basename(self.path_var.get()) or self.title
        self.cat_folder = settings.get_category_path(self.category)
        new_path = os.path.join(self.cat_folder, cur_file)
        self.path_var.set(new_path)
        self._update_app_icon(cur_file)
        if hasattr(self, "cb_remember") and self.cb_remember:
            self.cb_remember.config(text=tr("dlg_info_remember", cat=cat_disp))
            self.cb_remember.set_suffix(self.cat_folder)
        self.remember_var.set(False)

    def _on_browse(self):
        cur_path = self.path_var.get().strip()
        initial_dir = os.path.dirname(os.path.abspath(cur_path)) if cur_path else os.path.expanduser("~/Downloads")
        if not os.path.exists(initial_dir):
            initial_dir = os.path.expanduser("~/Downloads")
        initial_file = (os.path.basename(cur_path) if cur_path else self.title) or "download.bin"

        try:
            self.top.grab_release()
        except Exception:
            pass

        chosen_dir = filedialog.askdirectory(
            parent=self.top,
            initialdir=initial_dir,
            title=tr("dlg_info_browse_title"),
        )

        try:
            self.top.grab_set()
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass

        if chosen_dir:
            chosen_dir = os.path.abspath(chosen_dir)
            new_path = os.path.join(chosen_dir, initial_file)
            self.path_var.set(new_path)
            self.cat_folder = chosen_dir
            self.remember_var.set(True)
            self._update_app_icon(initial_file)
            if hasattr(self, "cb_remember") and self.cb_remember:
                self.cb_remember.set_suffix(chosen_dir)

    def _validate_before_finish(self) -> bool:
        final_url = self.url_var.get().strip()
        if not _is_valid_download_url(final_url):
            self._url_box.set_error(True)
            self._lbl_url_err.config(text=tr("dlg_info_err_url"))
            self._lbl_url_err.pack(fill=tk.X, pady=(scale_px(4, scale=self._scale), 0))
            self._fit_window_height()
            self.url_entry.focus_set()
            return False

        final_path = self.path_var.get().strip()
        if not _is_writable_destination(final_path):
            self._path_box.set_error(True)
            self._lbl_path_err.config(text=tr("dlg_info_err_path"))
            self._lbl_path_err.pack(fill=tk.X, pady=(scale_px(4, scale=self._scale), 0))
            self._fit_window_height()
            self.path_entry.focus_set()
            return False

        return True

    def _on_start(self):
        if not self._validate_before_finish():
            return
        self.action = DialogAction.START
        self._finish()

    def _on_later(self):
        if not self._validate_before_finish():
            return
        self.action = DialogAction.LATER
        self._finish()

    def _on_cancel(self):
        self.action = DialogAction.CANCEL
        self._stop_shimmer()
        if self._timers:
            self._timers.cancel_all()
        try:
            self.top.destroy()
        except Exception:
            pass
        if self.on_action:
            parts = settings.get_max_connections()
            final_url = self.url_var.get().strip() or self.url
            self.on_action(self.action, final_url, self.path_var.get().strip(), parts)

    def close(self):
        self._on_cancel()

    def _finish(self):
        final_url = self.url_var.get().strip() or self.url
        self.url = final_url
        final_path = self.path_var.get().strip()
        final_cat = self.cat_var.get()
        if final_path:
            abs_p = os.path.abspath(final_path)
            if os.path.isdir(abs_p):
                target_dir = abs_p
                final_path = os.path.join(abs_p, self.title or "download.bin")
            else:
                target_dir = os.path.dirname(abs_p)

            if self.remember_var.get():
                settings.set_category_path(final_cat, target_dir)

        self._stop_shimmer()
        if self._timers:
            self._timers.cancel_all()
        try:
            self.top.destroy()
        except Exception:
            pass
        if self.on_action:
            parts = settings.get_max_connections()
            self.on_action(self.action, final_url, final_path, parts)


def _is_valid_http_url(url: str) -> bool:
    u = (url or "").strip()
    if not (u.startswith("http://") or u.startswith("https://")):
        return False
    try:
        parsed = urllib.parse.urlparse(u)
        return bool(parsed.netloc)
    except Exception:
        return False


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
        apply_window_icon(self.top)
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
        self.top.configure(bg=bg)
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
            height=scale_px(38, scale=s),
            padx=scale_px(14, scale=s),
            pady=0,
            radius=scale_px(RADIUS_BTN, scale=s),
        )
        self.btn_cancel.pack(side=tk.LEFT)

        self.btn_ok = create_modern_button(
            self.btn_frame,
            text=tr("dlg_add_btn_download"),
            command=self._on_ok,
            kind="primary",
            height=scale_px(38, scale=s),
            padx=scale_px(18, scale=s),
            pady=0,
            radius=scale_px(RADIUS_BTN, scale=s),
        )
        self.btn_ok.pack(side=tk.RIGHT)

        if initial_url and initial_url.strip():
            _on_url_change()
        self.top.update_idletasks()
        req_h = max(win_h, self._root_panel.winfo_reqheight() + 2)
        req_w = max(win_w, self._root_panel.winfo_reqwidth() + 2)
        self.top.minsize(min_w, req_h)
        center_modal_on_parent(self.top, self.parent, req_w, req_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_ok,
            on_escape=self._on_cancel,
            explicit_enter_widgets=(self.btn_cancel,),
        )

        try:
            self.top.deiconify()
            self.top.lift()
            self.top.attributes("-topmost", True)
            if self._timers:
                self._timers.schedule(500, self._release_topmost)
            self.top.focus_force()
        except Exception:
            pass
        try:
            self.url_entry.focus_set()
        except Exception:
            pass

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
            cur_w = max(self.top.winfo_width(), self._root_panel.winfo_reqwidth(), scale_px(520, scale=s))
            req_h = max(scale_px(184, scale=s), self._root_panel.winfo_reqheight() + 2)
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
            self.top.destroy()
        except Exception:
            pass
        if self.on_submit:
            self.on_submit(u)

    def _on_cancel(self):
        self.submitted_url = None
        if self._timers:
            self._timers.cancel_all()
        try:
            self.top.destroy()
        except Exception:
            pass

    def close(self):
        self._on_cancel()


class DownloadProgressDialog:
    """Replicates the active IDM download progress window (with tabs, ETA, speed, and thread segments)."""

    def __init__(
        self,
        parent: tk.Tk,
        task_id: str,
        url: str,
        output_path: str,
        total_bytes: int = 0,
        parts: int = 4,
        on_pause: Optional[Callable[[str], None]] = None,
        on_cancel: Optional[Callable[[str], None]] = None,
        on_resume: Optional[Callable[[str], None]] = None,
        on_speed_limit_change: Optional[Callable[[int], None]] = None,
    ):
        self.parent = parent
        self.task_id = task_id
        self.url = url
        self.output_path = output_path
        self.total_bytes = total_bytes
        self.parts = parts
        self.on_pause = on_pause
        self.on_cancel = on_cancel
        self.on_resume = on_resume
        self.on_speed_limit_change = on_speed_limit_change

        self.filename = os.path.basename(output_path) or "download.bin"
        self.show_details = True
        self.start_time = time.time()
        self.active_tab = 1

        self.speed_limit_enabled_var = tk.BooleanVar(master=self.parent, value=False)
        self.speed_limit_val_var = tk.StringVar(master=self.parent, value="512")
        self.cb_auto_close_var = tk.BooleanVar(master=self.parent, value=False)
        self.cb_shutdown_var = tk.BooleanVar(master=self.parent, value=False)
        self.cb_disconnect_var = tk.BooleanVar(master=self.parent, value=False)

        self._build_ui()

    def _build_ui(self):
        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self.top = tk.Toplevel(self.parent)
        apply_window_icon(self.top)
        self.top.title(f"0% {self.filename}")
        self.top.geometry("600x480")
        self.top.minsize(540, 420)
        self.top.configure(bg=THEME["surface"])
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel_click)

        # Center on screen and bring to front
        self.top.update_idletasks()
        try:
            screen_w = self.top.winfo_screenwidth()
            screen_h = self.top.winfo_screenheight()
            x = max(0, (screen_w - 600) // 2)
            y = max(0, (screen_h - 480) // 2)
            self.top.geometry(f"600x480+{x}+{y}")
            self.top.deiconify()
            self.top.lift()
            self.top.attributes("-topmost", True)
            self.top.after(500, lambda: self.top.attributes("-topmost", False))
            self.top.focus_force()
        except Exception:
            pass

        BG = THEME["surface"]
        FG = THEME["text_primary"]
        CARD_BG = THEME["surface_alt"]
        BORDER = THEME["border"]

        # Tab Header Row
        tab_frame = tk.Frame(self.top, bg=THEME["surface_alt"], padx=6, pady=4)
        tab_frame.pack(fill=tk.X)

        self.lbl_tab1 = tk.Label(
            tab_frame,
            text=tr("prog_tab_status"),
            bg=THEME["surface"],
            fg=FG,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
            relief=tk.SOLID,
            bd=1,
            cursor="hand2",
        )
        self.lbl_tab1.pack(side=tk.LEFT, padx=2)
        self.lbl_tab1.bind("<Button-1>", lambda e: self._switch_tab(1))

        self.lbl_tab2 = tk.Label(
            tab_frame,
            text=tr("prog_tab_limiter"),
            bg=THEME["surface_alt"],
            fg=THEME["text_secondary"],
            font=("Segoe UI", 9),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.lbl_tab2.pack(side=tk.LEFT, padx=2)
        self.lbl_tab2.bind("<Button-1>", lambda e: self._switch_tab(2))

        self.lbl_tab3 = tk.Label(
            tab_frame,
            text=tr("prog_tab_options"),
            bg=THEME["surface_alt"],
            fg=THEME["text_secondary"],
            font=("Segoe UI", 9),
            padx=10,
            pady=4,
            cursor="hand2",
        )
        self.lbl_tab3.pack(side=tk.LEFT, padx=2)
        self.lbl_tab3.bind("<Button-1>", lambda e: self._switch_tab(3))

        # Main Container for Tabs
        self.tab_container = tk.Frame(self.top, bg=BG)
        self.tab_container.pack(fill=tk.BOTH, expand=True)

        self.tab1_frame = tk.Frame(self.tab_container, bg=BG, padx=14, pady=10)
        self.tab1_frame.pack(fill=tk.BOTH, expand=True)

        # Tab 2: Pembatas Kecepatan Frame
        self.tab2_frame = tk.Frame(self.tab_container, bg=BG, padx=16, pady=16)
        t2_card = tk.Frame(self.tab2_frame, bg=CARD_BG, relief=tk.SOLID, bd=1, padx=14, pady=14)
        t2_card.pack(fill=tk.X, pady=(0, 14))

        cb_enable_limit = tk.Checkbutton(
            t2_card,
            text=tr("prog_limiter_enable"),
            variable=self.speed_limit_enabled_var,
            command=self._apply_speed_limit,
            bg=CARD_BG,
            fg=FG,
            selectcolor=THEME["input_bg"],
            activebackground=CARD_BG,
            activeforeground=FG,
            font=("Segoe UI", 10, "bold"),
        )
        cb_enable_limit.pack(anchor=tk.W, pady=(0, 10))

        rate_box = tk.Frame(t2_card, bg=CARD_BG)
        rate_box.pack(fill=tk.X, pady=(0, 10))

        tk.Label(rate_box, text=tr("prog_limiter_max"), bg=CARD_BG, fg=THEME["text_secondary"], font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 8))
        self.entry_speed_limit = tk.Entry(
            rate_box,
            textvariable=self.speed_limit_val_var,
            bg=THEME["input_bg"],
            fg=FG,
            insertbackground=FG,
            relief=tk.SOLID,
            bd=1,
            width=10,
            font=("Segoe UI", 9, "bold"),
        )
        self.entry_speed_limit.pack(side=tk.LEFT, padx=(0, 6))
        self.entry_speed_limit.bind("<KeyRelease>", lambda e: self._apply_speed_limit())
        tk.Label(rate_box, text=tr("prog_unit_kbs"), bg=CARD_BG, fg=FG, font=("Segoe UI", 9)).pack(side=tk.LEFT)

        # Presets
        tk.Label(t2_card, text=tr("prog_limiter_presets"), bg=CARD_BG, fg=THEME["text_secondary"], font=("Segoe UI", 8)).pack(anchor=tk.W, pady=(0, 4))
        presets_row = tk.Frame(t2_card, bg=CARD_BG)
        presets_row.pack(fill=tk.X, pady=(0, 10))
        for preset_kb, label_text in [(256, "256 KB/s"), (512, "512 KB/s"), (1024, "1 MB/s"), (2048, "2 MB/s"), (5120, "5 MB/s")]:
            btn = create_modern_button(presets_row, label_text, lambda kb=preset_kb: self._set_speed_preset(kb), kind="secondary", padx=8, pady=2, radius=6)
            btn.pack(side=tk.LEFT, padx=3)

        self.lbl_speed_limit_status = tk.Label(
            self.tab2_frame,
            text=tr("prog_limiter_status_off"),
            bg=BG,
            fg=THEME["text_secondary"],
            font=("Segoe UI", 8, "italic"),
        )
        self.lbl_speed_limit_status.pack(anchor=tk.W, pady=(4, 0))

        # Tab 3: Opsi saat selesai Frame
        self.tab3_frame = tk.Frame(self.tab_container, bg=BG, padx=16, pady=16)
        t3_card = tk.Frame(self.tab3_frame, bg=CARD_BG, relief=tk.SOLID, bd=1, padx=14, pady=14)
        t3_card.pack(fill=tk.X, pady=(0, 14))

        tk.Label(t3_card, text=tr("prog_auto_actions"), bg=CARD_BG, fg=FG, font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, pady=(0, 8))

        tk.Checkbutton(
            t3_card,
            text=tr("prog_auto_close"),
            variable=self.cb_auto_close_var,
            bg=CARD_BG,
            fg=FG,
            selectcolor=THEME["input_bg"],
            activebackground=CARD_BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W, pady=3)

        tk.Checkbutton(
            t3_card,
            text=tr("prog_disconnect"),
            variable=self.cb_disconnect_var,
            bg=CARD_BG,
            fg=FG,
            selectcolor=THEME["input_bg"],
            activebackground=CARD_BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W, pady=3)

        tk.Checkbutton(
            t3_card,
            text=tr("prog_shutdown"),
            variable=self.cb_shutdown_var,
            bg=CARD_BG,
            fg=FG,
            selectcolor=THEME["input_bg"],
            activebackground=CARD_BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W, pady=3)

        tk.Label(
            self.tab3_frame,
            text=tr("prog_note_safe_shutdown"),
            bg=BG,
            fg=THEME["text_tertiary"],
            font=("Segoe UI", 8, "italic"),
        ).pack(anchor=tk.W, pady=(4, 0))

        # Build Tab 1 Content (Status Unduhan)
        content_frame = self.tab1_frame

        # Info Box (bordered dark card)
        info_box = tk.Frame(content_frame, bg=CARD_BG, relief=tk.SOLID, bd=1, padx=12, pady=10)
        info_box.pack(fill=tk.X, pady=(0, 10))

        def add_info_row(row, label_text, default_val):
            tk.Label(info_box, text=label_text, bg=CARD_BG, fg=THEME["text_secondary"], font=("Segoe UI", 8), anchor=tk.W).grid(
                row=row, column=0, sticky=tk.W, pady=1
            )
            val_lbl = tk.Label(info_box, text=default_val, bg=CARD_BG, fg=FG, font=("Segoe UI", 8, "bold"), anchor=tk.W)
            val_lbl.grid(row=row, column=1, sticky=tk.W, padx=(10, 0), pady=1)
            return val_lbl

        disp_url = self.url if len(self.url) < 65 else self.url[:62] + "..."
        add_info_row(0, tr("prog_url"), disp_url)
        self.lbl_status = add_info_row(1, tr("prog_status"), tr("prog_receiving"))
        self.lbl_file_size = add_info_row(2, tr("prog_file_size"), format_size_id(self.total_bytes))
        self.lbl_downloaded = add_info_row(3, tr("prog_downloaded"), "0 B ( 0 % )")
        self.lbl_speed = add_info_row(4, tr("prog_transfer_rate"), f"0 B/{tr('prog_sec_unit')}")
        self.lbl_eta = add_info_row(5, tr("prog_time_left"), tr("prog_calculating"))
        add_info_row(6, tr("prog_resume_cap"), tr("prog_yes"))

        info_box.columnconfigure(1, weight=1)

        # Main Progress Bar
        bar_frame = tk.Frame(content_frame, bg=BG)
        bar_frame.pack(fill=tk.X, pady=(0, 8))

        self.progress_canvas = tk.Canvas(
            bar_frame,
            height=20,
            bg=THEME["input_bg"],
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.progress_canvas.pack(fill=tk.X)
        self.progress_rect = self.progress_canvas.create_rectangle(0, 0, 0, 20, fill=THEME["accent_primary"], outline="")
        self.progress_text = self.progress_canvas.create_text(260, 10, text="0%", fill="#ffffff", font=("Segoe UI", 9, "bold"))

        # Action Buttons
        btn_row = tk.Frame(content_frame, bg=BG)
        btn_row.pack(fill=tk.X, pady=(0, 10))

        self.btn_toggle = create_modern_button(btn_row, tr("prog_hide_details"), self._toggle_details, kind="secondary", padx=10, pady=3, radius=7)
        self.btn_toggle.pack(side=tk.LEFT)

        self.btn_cancel = create_modern_button(btn_row, tr("dlg_info_cancel"), self._on_cancel_click, kind="danger", padx=14, pady=3, radius=7)
        self.btn_cancel.pack(side=tk.RIGHT, padx=(6, 0))

        self.btn_pause = create_modern_button(btn_row, tr("tb_pause"), self._on_pause_click, kind="secondary", padx=14, pady=3, radius=7)
        self.btn_pause.pack(side=tk.RIGHT)

        # Detail Frame (Multi-segment visual bar + Connection table)
        self.detail_frame = tk.Frame(content_frame, bg=BG)
        self.detail_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            self.detail_frame,
            text=tr("prog_seg_progress"),
            bg=BG,
            fg=THEME["text_secondary"],
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W, pady=(0, 3))

        # Segment Multi-connection Visualizer Canvas
        self.seg_canvas = tk.Canvas(
            self.detail_frame,
            height=22,
            bg=THEME["input_bg"],
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.seg_canvas.pack(fill=tk.X, pady=(0, 8))

        # Pre-create persistent canvas objects for zero-allocation rendering (replaces delete("all"))
        self.seg_bg_rects = []
        self.seg_fill_rects = []
        self.seg_dividers = []
        for i in range(self.parts):
            bg_id = self.seg_canvas.create_rectangle(0, 2, 0, 20, fill=CARD_BG, outline="")
            fill_id = self.seg_canvas.create_rectangle(0, 2, 0, 20, fill=THEME["accent_primary"], outline="")
            self.seg_bg_rects.append(bg_id)
            self.seg_fill_rects.append(fill_id)
            if i > 0:
                div_id = self.seg_canvas.create_line(0, 0, 0, 22, fill=BORDER, width=1)
                self.seg_dividers.append(div_id)

        # Connections Treeview
        tree_frame = tk.Frame(self.detail_frame, bg=BG)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        self.conn_tree = ttk.Treeview(tree_frame, columns=("num", "dl", "info"), show="headings", height=4)
        self.conn_tree.heading("num", text=tr("prog_col_conn"))
        self.conn_tree.heading("dl", text=tr("prog_col_dl"))
        self.conn_tree.heading("info", text=tr("prog_col_status"))

        self.conn_tree.column("num", width=75, anchor=tk.CENTER)
        self.conn_tree.column("dl", width=120, anchor=tk.E)
        self.conn_tree.column("info", width=220, anchor=tk.W)

        tree_scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.conn_tree.yview)
        self.conn_tree.configure(yscrollcommand=tree_scroll.set)

        self.conn_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        for i in range(1, self.parts + 1):
            self.conn_tree.insert("", "end", iid=str(i), values=(f"{tr('prog_col_conn')} {i}", "0 B", tr("prog_receiving")))

    def _toggle_details(self):
        if self.show_details:
            self.detail_frame.pack_forget()
            self.btn_toggle.config(text=tr("prog_show_details"))
            self.top.geometry("600x280")
            self.show_details = False
        else:
            self.detail_frame.pack(fill=tk.BOTH, expand=True)
            self.btn_toggle.config(text=tr("prog_hide_details"))
            self.top.geometry("600x480")
            self.show_details = True
            self.top.geometry("600x480")
            self.show_details = True

    def _switch_tab(self, tab_num: int):
        self.active_tab = tab_num
        self.tab1_frame.pack_forget()
        self.tab2_frame.pack_forget()
        self.tab3_frame.pack_forget()

        for idx, lbl in enumerate([self.lbl_tab1, self.lbl_tab2, self.lbl_tab3], start=1):
            if idx == tab_num:
                lbl.config(bg=THEME["surface"], fg=THEME["text_primary"], relief=tk.SOLID, bd=1, font=("Segoe UI", 9, "bold"))
            else:
                lbl.config(bg=THEME["surface_alt"], fg=THEME["text_secondary"], relief=tk.FLAT, bd=0, font=("Segoe UI", 9))

        if tab_num == 1:
            self.tab1_frame.pack(fill=tk.BOTH, expand=True)
        elif tab_num == 2:
            self.tab2_frame.pack(fill=tk.BOTH, expand=True)
        elif tab_num == 3:
            self.tab3_frame.pack(fill=tk.BOTH, expand=True)

    def _set_speed_preset(self, kbps: int):
        self.speed_limit_enabled_var.set(True)
        self.speed_limit_val_var.set(str(kbps))
        self._apply_speed_limit()

    def _apply_speed_limit(self):
        if not self.speed_limit_enabled_var.get():
            limit_bps = 0
            if hasattr(self, "lbl_speed_limit_status"):
                self.lbl_speed_limit_status.config(text=tr("prog_limiter_status_off"), fg=THEME["text_secondary"])
        else:
            try:
                kbps = int(self.speed_limit_val_var.get().strip())
                limit_bps = max(1024, kbps * 1024)
            except Exception:
                limit_bps = 512 * 1024
                self.speed_limit_val_var.set("512")
            if hasattr(self, "lbl_speed_limit_status"):
                self.lbl_speed_limit_status.config(text=tr("prog_limiter_status_on", rate=limit_bps // 1024), fg=THEME["success"])
        if self.on_speed_limit_change:
            self.on_speed_limit_change(limit_bps)

    def _on_pause_click(self):
        pause_labels = ("Jeda", "Pause", tr("tb_pause"))
        resume_labels = ("Lanjutkan", "Resume", tr("tb_resume"))
        if self.btn_pause.cget("text") in resume_labels:
            if hasattr(self, "on_resume") and self.on_resume:
                self.on_resume(self.task_id)
            self.btn_pause.config(text=tr("tb_pause"))
            self.lbl_status.config(text=tr("prog_receiving"))
        else:
            if self.on_pause:
                self.on_pause(self.task_id)
            self.btn_pause.config(text=tr("tb_resume"))
            self.lbl_status.config(text=tr("status_paused"))
            self.lbl_speed.config(text=f"0 B/{tr('prog_sec_unit')}")
            self.lbl_eta.config(text=tr("status_paused"))

    def _on_cancel_click(self):
        if self.on_cancel:
            self.on_cancel(self.task_id)
        self.close()

    def update_progress(
        self,
        bytes_downloaded: int,
        total_bytes: int,
        speed_bps: float,
        part_progress: Optional[list[dict]] = None,
    ):
        try:
            resume_labels = ("Lanjutkan", "Resume", tr("tb_resume"))
            if self.btn_pause.cget("text") in resume_labels:
                # Currently paused, do not overwrite paused state
                return

            pct = 0.0
            if total_bytes > 0:
                pct = min(100.0, (bytes_downloaded / total_bytes) * 100)

            self.top.title(f"{int(pct)}% {self.filename}")

            self.lbl_file_size.config(text=format_size_id(total_bytes))
            self.lbl_downloaded.config(
                text=f"{format_size_id(bytes_downloaded)} ( {pct:.2f} % )"
            )
            self.lbl_speed.config(text=f"{format_size_id(int(speed_bps))}/{tr('prog_sec_unit')}")

            if speed_bps > 0 and total_bytes > bytes_downloaded:
                rem_sec = (total_bytes - bytes_downloaded) / speed_bps
                self.lbl_eta.config(text=format_time_left(rem_sec))
            elif pct >= 100.0:
                self.lbl_eta.config(text=tr("status_completed"))

            canvas_w = self.progress_canvas.winfo_width()
            if canvas_w <= 10:
                canvas_w = max(self.top.winfo_width() - 36, 520)
            fill_w = int(canvas_w * (pct / 100.0))
            self.progress_canvas.coords(self.progress_rect, 0, 0, fill_w, 20)
            self.progress_canvas.coords(self.progress_text, canvas_w // 2, 10)
            self.progress_canvas.itemconfig(self.progress_text, text=f"{pct:.1f}%")

            seg_w = self.seg_canvas.winfo_width()
            if seg_w <= 10:
                seg_w = max(self.top.winfo_width() - 36, 520)

            chunk_width = seg_w / max(1, self.parts)
            for i in range(self.parts):
                x0 = i * chunk_width
                x1 = (i + 1) * chunk_width
                if part_progress and i < len(part_progress):
                    p_data = part_progress[i]
                    p_dl = p_data.get("downloaded", 0)
                    p_tot = p_data.get("end_byte", 0) - p_data.get("start_byte", 0)
                    part_ratio = min(1.0, max(0.0, p_dl / p_tot)) if p_tot > 0 else min(1.0, max(0.0, pct / 100.0))
                else:
                    part_ratio = min(1.0, max(0.0, pct / 100.0))

                part_fill_w = chunk_width * part_ratio
                if i < len(self.seg_bg_rects):
                    self.seg_canvas.coords(self.seg_bg_rects[i], x0, 2, x1, 20)
                if i < len(self.seg_fill_rects):
                    self.seg_canvas.coords(self.seg_fill_rects[i], x0, 2, x0 + part_fill_w, 20)
                if i > 0 and (i - 1) < len(self.seg_dividers):
                    self.seg_canvas.coords(self.seg_dividers[i - 1], x0, 0, x0, 22)

            if part_progress:
                for p in part_progress:
                    iid = str(p.get("id"))
                    if self.conn_tree.exists(iid):
                        p_st = p.get("status") or tr("prog_receiving")
                        if p_st in ("Menerima data...", "Receiving data..."):
                            p_st = tr("prog_receiving")
                        self.conn_tree.item(iid, values=(f"{tr('prog_col_conn')} {iid}", format_size_id(p.get("downloaded", 0)), p_st))
            else:
                base_part = bytes_downloaded // max(1, self.parts)
                rem_part = bytes_downloaded % max(1, self.parts)
                for i in range(1, self.parts + 1):
                    iid = str(i)
                    if self.conn_tree.exists(iid):
                        per_part = base_part + (1 if i <= rem_part else 0)
                        self.conn_tree.item(iid, values=(f"{tr('prog_col_conn')} {i}", format_size_id(per_part), tr("prog_receiving")))
        except Exception:
            pass

    def close(self):
        try:
            self.top.destroy()
        except Exception:
            pass


class DownloadCompleteDialog:
    """Pop-up modal shown when download finishes, offering Buka, Buka Folder, and Selesai."""

    def __init__(
        self,
        parent: tk.Tk,
        title: str,
        output_path: str,
        total_bytes: int = 0,
    ):
        self.parent = parent
        self.title = title
        self.output_path = output_path
        self.total_bytes = total_bytes

        self._build_ui()

    def _build_ui(self):
        self.top = tk.Toplevel(self.parent)
        apply_window_icon(self.top)
        self.top.title(tr("complete_title"))
        self.top.geometry("560x260")
        self.top.minsize(500, 230)
        self.top.resizable(True, False)
        self.top.configure(bg=THEME["surface"])

        self.top.update_idletasks()
        try:
            screen_w = self.top.winfo_screenwidth()
            screen_h = self.top.winfo_screenheight()
            x = max(0, (screen_w - 560) // 2)
            y = max(0, (screen_h - 260) // 2)
            self.top.geometry(f"560x260+{x}+{y}")
            self.top.deiconify()
            self.top.lift()
            self.top.attributes("-topmost", True)
            self.top.after(500, lambda: self.top.attributes("-topmost", False))
            self.top.focus_force()
        except Exception:
            pass

        BG = THEME["surface"]
        FG = THEME["text_primary"]
        CARD_BG = THEME["surface_alt"]
        BORDER = THEME["border"]

        content = tk.Frame(self.top, bg=BG, padx=16, pady=16)
        content.pack(fill=tk.BOTH, expand=True)

        hdr_frame = tk.Frame(content, bg=BG)
        hdr_frame.pack(fill=tk.X, pady=(0, 12))

        chk_canvas = tk.Canvas(hdr_frame, width=34, height=34, bg=BG, highlightthickness=0)
        chk_canvas.pack(side=tk.LEFT, padx=(0, 10))
        # Outer soft glow ring
        chk_canvas.create_oval(1, 1, 33, 33, fill="", outline="#10b981", width=1)
        # Inner emerald check circle
        chk_canvas.create_oval(3, 3, 31, 31, fill=THEME["success"], outline="")
        chk_canvas.create_line([10, 17, 15, 22, 24, 12], fill="#ffffff", width=2)

        tk.Label(
            hdr_frame,
            text=tr("complete_header"),
            bg=BG,
            fg=THEME["text_primary"],
            font=("Segoe UI", 12, "bold"),
        ).pack(side=tk.LEFT, anchor=tk.CENTER)

        det_box = tk.Frame(content, bg=CARD_BG, relief=tk.SOLID, bd=1, padx=14, pady=10)
        det_box.pack(fill=tk.X, pady=(0, 14))

        tk.Label(det_box, text=f"{tr('col_name')}: {self.title}", bg=CARD_BG, fg=FG, font=("Segoe UI", 9, "bold"), anchor=tk.W).pack(fill=tk.X)
        tk.Label(det_box, text=f"{tr('col_size')}: {format_size_id(self.total_bytes)}", bg=CARD_BG, fg=THEME["text_secondary"], font=("Segoe UI", 8), anchor=tk.W).pack(fill=tk.X, pady=(2, 0))
        tk.Label(det_box, text=f"{tr('tab_save_to')}: {self.output_path}", bg=CARD_BG, fg=THEME["text_tertiary"], font=("Segoe UI", 8), anchor=tk.W).pack(fill=tk.X, pady=(2, 0))

        btn_box = tk.Frame(content, bg=BG)
        btn_box.pack(fill=tk.X)

        self.btn_open = create_modern_button(btn_box, tr("complete_open_file"), self._on_open, kind="primary", padx=14, pady=4, radius=7)
        self.btn_open.pack(side=tk.RIGHT, padx=4)
        self.btn_open.focus_set()

        self.btn_folder = create_modern_button(btn_box, tr("complete_open_folder"), self._on_open_folder, kind="secondary", padx=12, pady=4, radius=7)
        self.btn_folder.pack(side=tk.RIGHT, padx=4)

        self.btn_done = create_modern_button(btn_box, tr("complete_done"), self.close, kind="secondary", padx=12, pady=4, radius=7)
        self.btn_done.pack(side=tk.RIGHT, padx=4)

        self.top.bind("<Return>", lambda e: self._on_open())
        self.top.bind("<Escape>", lambda e: self.close())

    def _on_open(self):
        try:
            if os.path.exists(self.output_path):
                os.startfile(self.output_path)
        except Exception:
            pass
        self.close()

    def _on_open_folder(self):
        try:
            folder = os.path.dirname(os.path.abspath(self.output_path))
            if os.path.exists(folder):
                os.startfile(folder)
        except Exception:
            pass
        self.close()

    def close(self):
        try:
            self.top.destroy()
        except Exception:
            pass


class OptionsDialog:
    """Dialog Opsi / Pengaturan IDM Clone multi-tab (Umum, Jenis Berkas, Simpan ke, Koneksi) ala IDM asli."""

    def __init__(self, parent: tk.Tk, settings_manager=None, settings_mgr=None, on_save_callback=None):
        self.parent = parent
        self.sm = settings_mgr or settings_manager or settings
        self.on_save_callback = on_save_callback
        self.categories = [get_category_display_name(k) for k in CATEGORY_KEYS]
        self.conn_options = ["1", "2", "4", "8", "16", "24", "32"]
        self._build_ui()

    def _build_ui(self):
        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self.top = tk.Toplevel(self.parent)
        apply_window_icon(self.top)
        self.top.title(tr("dlg_opts_title"))
        self.top.geometry("620x630")
        self.top.minsize(580, 560)
        self.top.resizable(True, True)
        self.top.configure(bg=THEME["surface"])
        self.top.bind("<Escape>", lambda e: self.top.destroy())
        try:
            self.top.grab_set()
        except Exception:
            pass

        # Center on screen
        self.top.update_idletasks()
        try:
            screen_w = self.top.winfo_screenwidth()
            screen_h = self.top.winfo_screenheight()
            x = max(0, (screen_w - 620) // 2)
            y = max(0, (screen_h - 630) // 2)
            self.top.geometry(f"620x630+{x}+{y}")
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass

        BG = THEME["surface"]
        FG = THEME["text_primary"]
        CARD_BG = THEME["surface_alt"]
        ENTRY_BG = THEME["input_bg"]
        BORDER = THEME["border"]

        main_frame = tk.Frame(self.top, bg=BG, padx=14, pady=12)
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Bottom Action buttons (Packed FIRST with side=tk.BOTTOM so they are ALWAYS guaranteed visible!)
        btn_box = tk.Frame(main_frame, bg=BG)
        btn_box.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))

        self.btn_save = create_modern_button(btn_box, tr("btn_save"), self._on_save, kind="primary", padx=18, pady=5, radius=7)
        self.btn_save.pack(side=tk.RIGHT, padx=4)

        self.btn_cancel = create_modern_button(btn_box, tr("btn_cancel"), self.top.destroy, kind="secondary", padx=14, pady=5, radius=7)
        self.btn_cancel.pack(side=tk.RIGHT, padx=4)

        # Style the notebook
        style = ttk.Style()
        style.configure("Options.TNotebook", background=BG, borderwidth=0)
        style.configure("Options.TNotebook.Tab", background=CARD_BG, foreground=THEME["text_secondary"], padding=[12, 5], font=("Segoe UI", 9))
        style.map("Options.TNotebook.Tab", background=[("selected", BG)], foreground=[("selected", FG)])

        self.notebook = ttk.Notebook(main_frame, style="Options.TNotebook")
        self.notebook.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        # Make notebook focusable for keyboard navigation
        self.notebook.configure(takefocus=True)

        # ---------------- TAB 1: UMUM (General) ----------------
        tab_general = tk.Frame(self.notebook, bg=BG, padx=16, pady=16)
        self.notebook.add(tab_general, text=tr("tab_general"))

        tk.Label(
            tab_general,
            text=tr("lbl_browser_integration"),
            bg=BG,
            fg=FG,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor=tk.W, pady=(0, 6))

        browser_integration = self.sm.data.get("browser_integration", {})
        self.cb_chrome_var = tk.BooleanVar(value=browser_integration.get("chrome", True))
        self.cb_edge_var = tk.BooleanVar(value=browser_integration.get("edge", True))
        self.cb_firefox_var = tk.BooleanVar(value=browser_integration.get("firefox", True))
        self.cb_opera_var = tk.BooleanVar(value=browser_integration.get("opera", False))

        browsers_frame = tk.Frame(tab_general, bg=CARD_BG, relief=tk.SOLID, bd=1, padx=12, pady=8)
        browsers_frame.pack(fill=tk.X, pady=(0, 10))

        for idx, (name, var) in enumerate([
            ("Google Chrome", self.cb_chrome_var),
            ("Microsoft Edge", self.cb_edge_var),
            ("Mozilla Firefox", self.cb_firefox_var),
            ("Opera Browser", self.cb_opera_var),
        ]):
            r = idx // 2
            c = idx % 2
            cb = tk.Checkbutton(
                browsers_frame,
                text=name,
                variable=var,
                bg=CARD_BG,
                fg=FG,
                selectcolor=ENTRY_BG,
                activebackground=CARD_BG,
                activeforeground=FG,
                font=("Segoe UI", 9),
                takefocus=True,
            )
            cb.grid(row=r, column=c, sticky=tk.W, padx=10, pady=2)
        browsers_frame.columnconfigure(0, weight=1)
        browsers_frame.columnconfigure(1, weight=1)

        # Language selection row
        lang_frame = tk.Frame(tab_general, bg=BG)
        lang_frame.pack(fill=tk.X, pady=(2, 8))
        tk.Label(
            lang_frame,
            text=tr("lbl_language"),
            bg=BG,
            fg=FG,
            font=("Segoe UI", 9, "bold"),
            width=22,
            anchor=tk.W,
        ).pack(side=tk.LEFT)
        cur_lang = "English" if self.sm.get_language() == "en" else "Bahasa Indonesia"
        self.lang_var = tk.StringVar(value=cur_lang)
        self.lang_combo = ttk.Combobox(
            lang_frame,
            textvariable=self.lang_var,
            values=["Bahasa Indonesia", "English"],
            state="readonly",
            width=18,
        )
        self.lang_combo.pack(side=tk.LEFT, padx=4)

        self.cb_startup_var = tk.BooleanVar(value=self.sm.get_autorun_startup())
        tk.Checkbutton(
            tab_general,
            text=tr("chk_autorun"),
            variable=self.cb_startup_var,
            bg=BG,
            fg=FG,
            selectcolor=ENTRY_BG,
            activebackground=BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
            takefocus=True,
        ).pack(anchor=tk.W, pady=2)

        self.cb_close_tray_var = tk.BooleanVar(value=self.sm.get_close_to_tray())
        tk.Checkbutton(
            tab_general,
            text=tr("chk_close_tray"),
            variable=self.cb_close_tray_var,
            bg=BG,
            fg=FG,
            selectcolor=ENTRY_BG,
            activebackground=BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
            takefocus=True,
        ).pack(anchor=tk.W, pady=2)

        self.cb_start_minimized_var = tk.BooleanVar(value=self.sm.get_start_minimized())
        tk.Checkbutton(
            tab_general,
            text=tr("chk_start_minimized"),
            variable=self.cb_start_minimized_var,
            bg=BG,
            fg=FG,
            selectcolor=ENTRY_BG,
            activebackground=BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
            takefocus=True,
        ).pack(anchor=tk.W, pady=2)

        self.cb_sound_var = tk.BooleanVar(value=self.sm.get_play_sound_on_complete())
        tk.Checkbutton(
            tab_general,
            text=tr("chk_sound"),
            variable=self.cb_sound_var,
            bg=BG,
            fg=FG,
            selectcolor=ENTRY_BG,
            activebackground=BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
            takefocus=True,
        ).pack(anchor=tk.W, pady=2)

        self.cb_confirm_del_var = tk.BooleanVar(value=self.sm.get_confirm_on_delete())
        tk.Checkbutton(
            tab_general,
            text=tr("chk_confirm_delete"),
            variable=self.cb_confirm_del_var,
            bg=BG,
            fg=FG,
            selectcolor=ENTRY_BG,
            activebackground=BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
            takefocus=True,
        ).pack(anchor=tk.W, pady=2)

        self.cb_autoclose_progress_var = tk.BooleanVar(value=self.sm.get_autoclose_progress())
        tk.Checkbutton(
            tab_general,
            text=tr("chk_autoclose_progress"),
            variable=self.cb_autoclose_progress_var,
            bg=BG,
            fg=FG,
            selectcolor=ENTRY_BG,
            activebackground=BG,
            activeforeground=FG,
            font=("Segoe UI", 9),
            takefocus=True,
        ).pack(anchor=tk.W, pady=2)

        self.cb_clipboard_var = tk.BooleanVar(value=self.sm.data.get("monitor_clipboard", True))
        self.cb_reduced_motion_var = tk.BooleanVar(value=self.sm.get_reduced_motion())
        self.cb_opaque_mode_var = tk.BooleanVar(value=self.sm.get_opaque_mode())
        for text_key, var in (
            ("chk_clipboard", self.cb_clipboard_var),
            ("chk_reduced_motion", self.cb_reduced_motion_var),
            ("chk_opaque_mode", self.cb_opaque_mode_var),
        ):
            tk.Checkbutton(
                tab_general,
                text=tr(text_key),
                variable=var,
                bg=BG,
                fg=FG,
                selectcolor=ENTRY_BG,
                activebackground=BG,
                activeforeground=FG,
                font=("Segoe UI", 9),
                takefocus=True,
            ).pack(anchor=tk.W, pady=2)

        # Focus first focusable widget after UI is built
        self.top.after(50, self._focus_first_widget)

        tk.Label(
            tab_general,
            text=tr("opt_ipc_port"),
            bg=BG,
            fg=THEME["success"],
            font=("Segoe UI", 8, "italic"),
        ).pack(anchor=tk.W, pady=(8, 0))

        # ---------------- TAB 2: JENIS BERKAS (File Types) ----------------
        tab_types = tk.Frame(self.notebook, bg=BG, padx=16, pady=16)
        self.notebook.add(tab_types, text=tr("tab_file_types"))

        tk.Label(
            tab_types,
            text=tr("opt_exts_lbl"),
            bg=BG,
            fg=FG,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor=tk.W, pady=(0, 6))

        DEFAULT_EXTS = "3GP 7Z AAC ACE AIF ARJ ASF AVI BIN BZ2 EXE GZ GZIP IMG ISO LZH M4A M4V MKV MOV MP3 MP4 MPA MPE MPEG MPG MSI MSU OGG OGV PDF PLJ PPS PPT PPTX QT R0* R1* RA RAR RPM SEA SIT SITX TAR TIF TIFF TXT WAV WMA WMV Z ZIP"
        self.exts_var = tk.StringVar(value=self.sm.data.get("file_types", DEFAULT_EXTS))
        self.exts_entry = tk.Text(tab_types, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief=tk.SOLID, bd=1, font=("Segoe UI", 9), height=5, wrap=tk.WORD)
        self.exts_entry.insert("1.0", self.exts_var.get())
        self.exts_entry.pack(fill=tk.X, pady=(0, 10))

        tk.Label(
            tab_types,
            text=tr("opt_exceptions_lbl"),
            bg=BG,
            fg=FG,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor=tk.W, pady=(0, 4))

        self.exceptions_var = tk.StringVar(value=self.sm.data.get("exceptions", "*.speedtest.net *.fast.com"))
        self.exceptions_entry = tk.Entry(tab_types, textvariable=self.exceptions_var, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief=tk.SOLID, bd=1, font=("Segoe UI", 9))
        self.exceptions_entry.pack(fill=tk.X, pady=(0, 4))
        tk.Label(tab_types, text=tr("opt_exceptions_hint"), bg=BG, fg=THEME["text_tertiary"], font=("Segoe UI", 8)).pack(anchor=tk.W)

        # ---------------- TAB 3: SIMPAN KE (Save To) ----------------
        tab_save = tk.Frame(self.notebook, bg=BG, padx=16, pady=16)
        self.notebook.add(tab_save, text=tr("tab_save_to"))

        tk.Label(
            tab_save,
            text=tr("opt_cat_folders_lbl"),
            bg=BG,
            fg=FG,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor=tk.W, pady=(0, 8))

        cat_frame = tk.Frame(tab_save, bg=BG)
        cat_frame.pack(fill=tk.X, pady=4)
        tk.Label(cat_frame, text=tr("opt_select_cat"), bg=BG, fg=FG, font=("Segoe UI", 9), width=15, anchor=tk.W).pack(side=tk.LEFT)
        self.cat_var = tk.StringVar(value=self.categories[0])
        self.cat_combo = ttk.Combobox(cat_frame, textvariable=self.cat_var, values=self.categories, state="readonly", width=22)
        self.cat_combo.pack(side=tk.LEFT, padx=4)
        self.cat_combo.bind("<<ComboboxSelected>>", self._on_cat_change)

        path_frame = tk.Frame(tab_save, bg=BG)
        path_frame.pack(fill=tk.X, pady=(6, 14))
        tk.Label(path_frame, text=tr("opt_save_folder"), bg=BG, fg=FG, font=("Segoe UI", 9), width=15, anchor=tk.W).pack(side=tk.LEFT)
        initial_canon = get_canonical_category_key(self.categories[0])
        self.path_var = tk.StringVar(value=self.sm.get_category_path(initial_canon))
        self.path_entry = tk.Entry(path_frame, textvariable=self.path_var, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief=tk.SOLID, bd=1, font=("Segoe UI", 9))
        self.path_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 6))

        self.btn_browse = create_modern_button(path_frame, "...", self._on_browse, kind="secondary", padx=8, pady=2, radius=6)
        self.btn_browse.pack(side=tk.RIGHT)

        # Temporary folder
        sep = tk.Frame(tab_save, bg=BORDER, height=1)
        sep.pack(fill=tk.X, pady=(0, 10))

        tk.Label(tab_save, text=tr("opt_temp_dir_lbl"), bg=BG, fg=FG, font=("Segoe UI", 9, "bold")).pack(anchor=tk.W, pady=(0, 6))
        temp_frame = tk.Frame(tab_save, bg=BG)
        temp_frame.pack(fill=tk.X)
        self.temp_var = tk.StringVar(value=self.sm.data.get("temp_dir", os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")))
        self.temp_entry = tk.Entry(temp_frame, textvariable=self.temp_var, bg=ENTRY_BG, fg=FG, insertbackground=FG, relief=tk.SOLID, bd=1, font=("Segoe UI", 9))
        self.temp_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.btn_temp_browse = create_modern_button(temp_frame, "...", self._on_browse_temp, kind="secondary", padx=8, pady=2, radius=6)
        self.btn_temp_browse.pack(side=tk.RIGHT)

        # ---------------- TAB 4: KONEKSI (Connection) ----------------
        tab_conn = tk.Frame(self.notebook, bg=BG, padx=16, pady=16)
        self.notebook.add(tab_conn, text=tr("tab_connection"))

        tk.Label(
            tab_conn,
            text=tr("opt_conn_type_lbl"),
            bg=BG,
            fg=FG,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor=tk.W, pady=(0, 6))

        conn_types = tr("opt_conn_types")
        if not isinstance(conn_types, (list, tuple)):
            conn_types = [
                "Kecepatan Tinggi: Sambungan Langsung (Ethernet/Kabel) / Wi-Fi / 4G",
                "Kecepatan Sedang: 3G / ADSL",
                "Kecepatan Rendah: Dial Up / VPN",
            ]
        conn_type_combo = ttk.Combobox(
            tab_conn,
            values=conn_types,
            state="readonly",
        )
        conn_type_combo.current(0)
        conn_type_combo.pack(fill=tk.X, pady=(0, 12))

        tk.Label(
            tab_conn,
            text=tr("opt_conn_max_lbl"),
            bg=BG,
            fg=FG,
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor=tk.W, pady=(0, 6))

        conn_frame = tk.Frame(tab_conn, bg=BG)
        conn_frame.pack(fill=tk.X, pady=2)
        cur_conn = str(self.sm.get_max_connections())
        self.conn_var = tk.StringVar(value=cur_conn)
        self.conn_combo = ttk.Combobox(conn_frame, textvariable=self.conn_var, values=self.conn_options, state="readonly", width=8)
        self.conn_combo.pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(conn_frame, text=tr("opt_conn_channels"), bg=BG, fg=THEME["success"], font=("Segoe UI", 8, "italic")).pack(side=tk.LEFT)

        tk.Label(
            tab_conn,
            text=tr("opt_conn_note"),
            bg=BG,
            fg=THEME["text_tertiary"],
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W, pady=(8, 0))

    def _on_cat_change(self, event=None):
        cat_disp = self.cat_var.get()
        canon_cat = get_canonical_category_key(cat_disp)
        self.path_var.set(self.sm.get_category_path(canon_cat))

    def _on_browse(self):
        try:
            self.top.grab_release()
        except Exception:
            pass

        initial_dir = self.path_var.get().strip() or os.path.expanduser("~/Downloads")
        chosen = filedialog.askdirectory(parent=self.top, initialdir=initial_dir, title=tr("opt_browse_cat_title"))

        try:
            self.top.grab_set()
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass

        if chosen:
            chosen = os.path.abspath(chosen)
            self.path_var.set(chosen)

    def _on_browse_temp(self):
        initial = self.temp_var.get().strip() or os.path.expanduser("~/AppData/Local/Temp")
        chosen = filedialog.askdirectory(parent=self.top, initialdir=initial, title=tr("opt_browse_temp_title"))
        if chosen:
            self.temp_var.set(os.path.abspath(chosen))

    def _focus_first_widget(self):
        """Set focus to the first focusable widget in the dialog."""
        def find_first_focusable(w):
            if hasattr(w, 'winfo_children'):
                for c in w.winfo_children():
                    result = find_first_focusable(c)
                    if result:
                        return result
            try:
                if w.winfo_class() in ('Entry', 'Combobox', 'Checkbutton', 'Button', 'Notebook'):
                    if str(w.cget('takefocus')) in ('1', 'True', 'true') or w.winfo_class() == 'Notebook':
                        return w
            except Exception:
                pass
            return None
        
        first = find_first_focusable(self.top)
        if first:
            first.focus_set()

    def _on_save(self):
        cat_disp = self.cat_var.get()
        canon_cat = get_canonical_category_key(cat_disp)
        p = self.path_var.get().strip()
        if p:
            self.sm.set_category_path(canon_cat, os.path.abspath(p))

        # Save connection limit
        try:
            val = int(self.conn_var.get())
            self.sm.set_max_connections(val)
        except Exception:
            pass

        # Save browser integration, autorun, tray and system settings
        try:
            chosen_l = self.lang_var.get().strip().lower()
            new_lang = "en" if "english" in chosen_l else "id"
            self.sm.set_language(new_lang)
            self.sm.data["browser_integration"] = {
                "chrome": bool(self.cb_chrome_var.get()),
                "edge": bool(self.cb_edge_var.get()),
                "firefox": bool(self.cb_firefox_var.get()),
                "opera": bool(self.cb_opera_var.get()),
            }
            self.sm.set_autorun_startup(bool(self.cb_startup_var.get()))
            self.sm.set_close_to_tray(bool(self.cb_close_tray_var.get()))
            self.sm.set_start_minimized(bool(self.cb_start_minimized_var.get()))
            self.sm.set_play_sound_on_complete(bool(self.cb_sound_var.get()))
            self.sm.set_confirm_on_delete(bool(self.cb_confirm_del_var.get()))
            self.sm.set_autoclose_progress(bool(self.cb_autoclose_progress_var.get()))
            self.sm.data["monitor_clipboard"] = bool(self.cb_clipboard_var.get())
            self.sm.data["reduced_motion"] = bool(self.cb_reduced_motion_var.get())
            self.sm.data["opaque_mode"] = bool(self.cb_opaque_mode_var.get())
            self.sm.data["file_types"] = self.exts_entry.get("1.0", tk.END).strip()
            self.sm.data["exceptions"] = self.exceptions_var.get().strip()
            self.sm.data["temp_dir"] = self.temp_var.get().strip()
            self.sm._save()

            if self.on_save_callback:
                self.on_save_callback(new_lang)
        except Exception:
            pass

        self.top.destroy()
