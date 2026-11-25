from enum import Enum
import os
import sys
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
    Tooltip,
    FONT_DISPLAY,
    FONT_TITLE,
    FONT_HEADING,
    FONT_BODY,
    FONT_SMALL,
    RADIUS_BTN,
    RADIUS_ROW,
    apply_dark_titlebar,
    create_modern_button,
    dialog_font,
    draw_round_rectangle,
    draw_skeleton_shimmer,
    get_dpi_scale,
    is_opaque_mode,
    is_reduced_motion,
    render_check_badge_pil,
    scale_px,
    setup_global_ttk_theme,
    apply_window_icon,
)
from idm_gui.dialog_widgets import (
    GlassCardBox,
    GlassCheckBox,
    GlassInputBox,
    GlassPillBadge,
    GlassReadonlyField,
    GlassSelectBox,
    InlineFilenameField,
    ModalAfterTracker,
    bind_modal_keyboard_focus_navigation,
    center_modal_on_parent,
    middle_ellipsis,
    modal_surface_palette,
    set_programmatic_focus,
)
from idm_gui.details_panel import get_large_ext_tile_pil
from idm_gui.glass_table import extract_ext_label


class DialogAction(str, Enum):
    START = "START"
    LATER = "LATER"
    CANCEL = "CANCEL"


WINDOWS_FORBIDDEN_NAME_CHARS = set('<>:"/\\|?*')
WINDOWS_RESERVED_STEMS = (
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
DYNAMIC_ENDPOINT_EXTS = {".php", ".asp", ".aspx", ".jsp", ".jspx", ".cgi", ".do", ".action", ".cfm"}
MAX_WINDOWS_PATH_LEN = 260


def _is_writable_folder(folder_str: str) -> bool:
    p = (folder_str or "").strip()
    if not p:
        return False
    try:
        if any(ord(c) < 32 or c in '*?"<>|' for c in p):
            return False
        abs_p = os.path.abspath(p)
        drive, tail = os.path.splitdrive(abs_p)
        if ":" in tail:
            return False
        if not drive and abs_p.startswith("\\\\"):
            return False
        probe_dir = abs_p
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


def _split_initial_name_and_ext(title: str, url: str) -> tuple[str, str, bool]:
    clean = (title or "").strip()
    is_stream = any(d in (url or "") for d in ["youtube.com", "youtu.be", "tiktok.com", "vimeo.com"])
    stem, raw_ext = os.path.splitext(clean)
    if is_stream:
        if not raw_ext or raw_ext.lower() in DYNAMIC_ENDPOINT_EXTS:
            return (stem or "video"), ".mp4", True
        return (stem or "video"), raw_ext, True
    if not raw_ext or raw_ext.lower() in DYNAMIC_ENDPOINT_EXTS:
        return (stem or "download"), "", False
    return (stem or "download"), raw_ext, True


def _strip_duplicate_ext(base_name: str, ext_with_dot: str) -> str:
    if ext_with_dot and base_name.lower().endswith(ext_with_dot.lower()):
        return base_name[: -len(ext_with_dot)]
    return base_name


def _validate_base_name(raw_base: str, short: bool = False) -> Optional[str]:
    if not raw_base or not raw_base.strip():
        return tr("dlg_info_err_name_empty")
    if raw_base.endswith(".") or raw_base.endswith(" "):
        return tr("dlg_info_err_name_trailing")
    if any(ord(c) < 32 or c in WINDOWS_FORBIDDEN_NAME_CHARS for c in raw_base):
        return tr("dlg_info_err_name_chars")
    first_seg = raw_base.strip().split(".", 1)[0].strip().upper()
    if first_seg in WINDOWS_RESERVED_STEMS:
        return tr("dlg_info_err_name_reserved_short") if short else tr("dlg_info_err_name_reserved")
    return None


def _validate_custom_ext(raw_ext: str) -> tuple[Optional[str], str]:
    s = (raw_ext or "").strip()
    if not s or s == ".":
        return None, ""
    if any(ord(c) < 32 or c in WINDOWS_FORBIDDEN_NAME_CHARS or c.isspace() for c in s):
        return tr("dlg_info_err_ext_invalid"), ""
    clean = s.lstrip(".")
    if not clean or "." in clean or clean.endswith((".", " ")):
        return tr("dlg_info_err_ext_invalid"), ""
    return None, f".{clean}"


class DownloadInfoDialog:
    """Liquid Glass 'New download' modal with clean rest visuals matching Stage F-1
    reference layout, quiet inline-underline filename editing, and read-only Link/Save to.
    """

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
        self.title = title or "download"
        self.probed_size = probed_size
        self.category = get_canonical_category_key(category)
        self.action = DialogAction.CANCEL
        self.on_action = on_action
        self.is_suspicious = is_suspicious
        self.security_warning = security_warning
        self.is_probing = is_probing

        self._init_base, self._init_ext, self.extension_locked = _split_initial_name_and_ext(self.title, self.url)
        self.locked_ext = self._init_ext if self.extension_locked else ""

        downloads_dir = default_folder or os.path.join(os.path.expanduser("~"), "Downloads")
        self.cat_folder = settings.get_category_path(self.category, default_base=downloads_dir)
        self.output_path = os.path.join(self.cat_folder, f"{self._init_base}{self._init_ext}")

        self._timers: Optional[ModalAfterTracker] = None
        self._shimmer_after_id: Optional[str] = None
        self._shimmer_phase: float = 0.0
        self._desc_expanded: bool = False
        self._closing: bool = False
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
        fg_sec = THEME["text_secondary"]
        fg_muted = THEME["text_muted"]

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self.top.configure(bg=bg)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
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

        # 1. Read-Only Link Field (hover/focus reveals subtle right-edge copy icon)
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
        self._url_box = GlassReadonlyField(
            sec_link,
            full_text=self.url,
            icon_name="link",
            height=38,
            fg=THEME["text_primary"],
            cursor="xterm",
            takefocus=True,
            show_copy_on_hover=True,
            reveal_full_on_focus=True,
            parent_bg=bg,
        )
        self._url_box.pack(fill=tk.X)
        self.url_entry = self._url_box.entry

        # 2. File Summary Card (info_frame) with uniform 14px dark inset border & clean inline rename
        self.info_frame = GlassCardBox(
            self._root_panel,
            padx=14,
            pady=12,
            radius=14,
            parent_bg=bg,
        )
        self.info_frame.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(14, scale=s)))
        row_idx += 1
        card_body = self.info_frame.body
        card_body.columnconfigure(1, weight=1)

        # Left: 44px File Extension Tile
        self.icon_label = tk.Label(card_body, bg=card_bg, bd=0)
        self.icon_label.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(12, scale=s)), sticky=tk.W)

        self.name_var = tk.StringVar(master=self.top, value=self._init_base)
        self.ext_var = tk.StringVar(master=self.top, value=self._init_ext.lstrip("."))
        self.folder_var = tk.StringVar(master=self.top, value=self.cat_folder)
        self.path_var = tk.StringVar(master=self.top, value=self.output_path)

        # Middle Top: Plain bold filename in rest state; hover pencil/reset; underline edit
        self._filename_field = InlineFilenameField(
            card_body,
            name_var=self.name_var,
            ext_var=self.ext_var,
            extension_locked=self.extension_locked,
            locked_ext=self.locked_ext,
            display_filename_fn=self.resolved_filename,
            is_modified_fn=self._is_name_modified,
            on_try_commit=self._can_commit_filename_edit,
            on_commit=self._on_inline_edit_committed,
            on_cancel=self._on_inline_edit_cancelled,
            on_reset=self._reset_to_initial_name,
            on_enter_edit=self._on_fields_changed,
            parent_bg=card_bg,
        )
        self._filename_field.grid(row=0, column=1, sticky=tk.EW, padx=(0, scale_px(10, scale=s)))
        self.name_entry = self._filename_field.name_entry
        self.ext_entry = self._filename_field.ext_entry

        # Middle Bottom: Fixed-height single status row (size/shimmer/hint OR temporary red error)
        status_h = scale_px(20, scale=s)
        self._status_row = tk.Frame(card_body, bg=card_bg, height=status_h)
        self._status_row.pack_propagate(False)
        self._status_row.grid(row=1, column=1, sticky=tk.EW, padx=(0, scale_px(10, scale=s)), pady=(scale_px(3, scale=s), 0))

        self.lbl_size = tk.Label(
            self._status_row,
            text=self._compute_status_text(),
            bg=card_bg,
            fg=THEME["accent_primary"] if (not self.extension_locked and self.probed_size <= 0 and not self.is_probing and not self._is_stream_url(self.url)) else fg_muted,
            font=FONT_SMALL,
            anchor=tk.W,
        )
        self.lbl_size.pack(side=tk.LEFT)

        self._shimmer_w = scale_px(116, scale=s)
        self._shimmer_h = scale_px(10, scale=s)
        self._shimmer_canvas = tk.Canvas(
            self._status_row,
            width=self._shimmer_w,
            height=self._shimmer_h,
            bg=card_bg,
            highlightthickness=0,
            bd=0,
        )
        is_stream = self._is_stream_url(self.url)
        if self.is_probing and self.probed_size <= 0 and not is_stream:
            self._shimmer_canvas.pack(side=tk.LEFT, padx=(scale_px(10, scale=s), 0), pady=(scale_px(2, scale=s), 0))
            self._start_shimmer()

        self._lbl_inline_err = tk.Label(
            self._status_row,
            text="",
            bg=card_bg,
            fg=THEME["danger"],
            font=FONT_SMALL,
            anchor=tk.W,
        )
        self._inline_err_tip = self._bind_tooltip(self._lbl_inline_err, "")

        # Right: Cyan Parallel Connections / Stream HD Pill Chip
        self.conn_label = GlassPillBadge(
            card_body,
            text=self._connection_chip_text(self.url),
            icon_name="bolt",
            parent_bg=card_bg,
        )
        self.conn_label.grid(row=0, column=2, rowspan=2, sticky=tk.E)

        # 3. Category Dropdown ("+" hidden until backend persistent categories exist)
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

        # 4. Save to (Read-Only Full Path + Browse button; no direct typing cursor)
        sec_save = tk.Frame(self._root_panel, bg=bg)
        sec_save.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(10, scale=s)))
        row_idx += 1

        tk.Label(sec_save, text=tr("dlg_info_save_as"), bg=bg, fg=fg_sec, font=FONT_HEADING, anchor=tk.W).pack(
            fill=tk.X, pady=(0, scale_px(6, scale=s))
        )
        save_row = tk.Frame(sec_save, bg=bg)
        save_row.pack(fill=tk.X)
        save_row.columnconfigure(0, weight=1)

        self._path_box = GlassReadonlyField(
            save_row,
            full_text=self.output_path,
            icon_name=None,
            height=38,
            fg=THEME["text_primary"],
            cursor="arrow",
            takefocus=False,
            show_copy_on_hover=False,
            reveal_full_on_focus=False,
            tooltip=self._save_to_tooltip_text(self.output_path),
            parent_bg=bg,
        )
        self._path_box._custom_tip_active = True
        self._path_box.grid(row=0, column=0, sticky=tk.EW)
        self.path_entry = self._path_box.entry

        self.btn_browse = create_modern_button(
            save_row,
            text=tr("dlg_info_browse_btn"),
            command=self._on_browse,
            kind="secondary",
            icon="folder",
            height=scale_px(38, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            tooltip=tr("dlg_info_tip_browse"),
            font=dialog_font(13, semibold=True, scale=s),
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
            icon_size=scale_px(15, scale=s),
        )
        self.btn_browse.grid(row=0, column=1, padx=(scale_px(8, scale=s), 0))

        self._lbl_path_warn = tk.Label(
            sec_save,
            text="",
            bg=bg,
            fg=THEME["warning"],
            font=FONT_SMALL,
            anchor=tk.W,
            wraplength=scale_px(510, scale=s),
            justify=tk.LEFT,
        )

        # 5. Single Remember Folder Checkbox + Inline Folder Preview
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

        # 6. Hidden Description widgets kept in code per docs/BACKLOG.md
        self._desc_sec = tk.Frame(self._root_panel, bg=bg)
        self._desc_toggle = tk.Canvas(self._desc_sec, height=1, bg=bg, highlightthickness=0, bd=0, takefocus=False)
        self._desc_wrap = tk.Frame(self._desc_sec, bg=bg)
        self._desc_var = tk.StringVar(master=self.top, value="")
        self._desc_box = GlassInputBox(self._desc_wrap, textvariable=self._desc_var, height=34, parent_bg=bg)
        self.desc_entry = self._desc_box.entry
        self.desc_entry.configure(takefocus=False)

        # 7. Hairline Divider + Footer Action Bar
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
            height=scale_px(34, scale=s),
            padx=scale_px(12, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=dialog_font(13, semibold=True, scale=s),
            specular=False,
        )
        self.btn_cancel.pack(side=tk.LEFT)

        right_btns = tk.Frame(self.btn_frame, bg=footer_bg)
        right_btns.pack(side=tk.RIGHT)

        self.btn_later = create_modern_button(
            right_btns,
            tr("dlg_info_download_later"),
            self._on_later,
            kind="secondary",
            height=scale_px(34, scale=s),
            padx=scale_px(14, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=dialog_font(13, semibold=True, scale=s),
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_later.pack(side=tk.LEFT)

        self.btn_start = create_modern_button(
            right_btns,
            tr("dlg_info_start_download"),
            self._on_start,
            kind="primary",
            height=scale_px(38, scale=s),
            padx=scale_px(16, scale=s),
            pady=0,
            radius=scale_px(12, scale=s),
            font=dialog_font(13, weight="bold", scale=s),
            specular=False,
        )
        self.btn_start.pack(side=tk.LEFT, padx=(scale_px(10, scale=s), 0))

        # Bind traces AFTER all controls exist
        self.name_var.trace_add("write", lambda *_: self._on_fields_changed())
        self.ext_var.trace_add("write", lambda *_: self._on_fields_changed())
        self.folder_var.trace_add("write", lambda *_: self._on_fields_changed())
        self._update_app_icon(self.resolved_filename())
        self._on_fields_changed()

        self.top.update_idletasks()
        req_h = max(win_h, self._root_panel.winfo_reqheight() + 2)
        req_w = max(win_w, self._root_panel.winfo_reqwidth() + 2)
        self.top.minsize(max(min_w, req_w - scale_px(40, scale=s)), max(min_h, req_h - scale_px(40, scale=s)))
        center_modal_on_parent(self.top, self.parent, req_w, req_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_default_enter,
            on_escape=self._handle_escape,
            explicit_enter_widgets=(
                self._filename_field,
                self.name_entry,
                self.ext_entry,
                self._cat_select,
                self.btn_browse,
                self.btn_add_cat,
                self.cb_remember,
                self.btn_cancel,
                self.btn_later,
                self.btn_start,
            ),
        )
        self.top.bind("<Button-1>", self._on_modal_outside_click, add="+")

        try:
            self.top.deiconify()
            self.top.update_idletasks()
            self._url_box._redraw()
            self._path_box._redraw()
            self._filename_field._redraw()
            self.cb_remember._fit_suffix()
            self.top.lift()
            self.top.attributes("-topmost", True)
            if self._timers:
                self._timers.schedule(500, self._release_topmost)
            self.top.focus_force()
        except Exception:
            pass
        # Initial focus rests on Start download so Enter immediately begins download without initial focus ring
        set_programmatic_focus(self.top, self.btn_start)

    def _release_topmost(self):
        try:
            if self.top.winfo_exists():
                self.top.attributes("-topmost", False)
        except Exception:
            pass

    def _on_default_enter(self):
        if self._filename_field.is_editing():
            if self._can_commit_filename_edit():
                self._filename_field.commit_edit(restore_focus=True)
            return
        if getattr(self.btn_start, "state", "normal") == "disabled":
            return
        self._on_start()

    def _handle_escape(self):
        if self._cat_select.is_popup_open():
            self._cat_select.close_popup()
            return
        if self._filename_field.is_editing():
            self._filename_field.cancel_edit(restore_focus=True)
            return
        self._on_cancel()

    def _on_modal_outside_click(self, event):
        if not self._filename_field.is_editing():
            return
        w = getattr(event, "widget", None)
        cur = w
        while cur is not None:
            if cur is self._filename_field or cur is self.btn_cancel:
                return
            cur = getattr(cur, "master", None)
        self._filename_field.commit_edit(restore_focus=False)

    def _save_to_tooltip_text(self, full_path: str) -> str:
        return f"{full_path}\n{tr('dlg_info_saveto_browse_hint')}" if full_path else tr("dlg_info_saveto_browse_hint")

    def _is_name_modified(self) -> bool:
        cur_base = self.name_var.get() if hasattr(self, "name_var") else self._init_base
        if self.extension_locked:
            cur_base = _strip_duplicate_ext(cur_base, self.locked_ext)
            return cur_base != self._init_base
        cur_ext = self.ext_var.get().strip().lstrip(".") if hasattr(self, "ext_var") else self._init_ext.lstrip(".")
        return (cur_base != self._init_base) or (cur_ext != self._init_ext.lstrip("."))

    def _reset_to_initial_name(self):
        self.name_var.set(self._init_base)
        if not self.extension_locked:
            self.ext_var.set(self._init_ext.lstrip("."))
        self._on_fields_changed()

    def _can_commit_filename_edit(self) -> bool:
        raw_base = self.name_var.get()
        effective = _strip_duplicate_ext(raw_base, self.locked_ext) if self.extension_locked else raw_base
        if _validate_base_name(effective) is not None:
            return False
        if not self.extension_locked:
            ext_err, _ = _validate_custom_ext(self.ext_var.get())
            if ext_err is not None:
                return False
        return True

    def _on_inline_edit_committed(self):
        if self.extension_locked and self.locked_ext:
            raw = self.name_var.get()
            cleaned = _strip_duplicate_ext(raw, self.locked_ext)
            if cleaned != raw:
                self.name_var.set(cleaned)
        elif not self.extension_locked:
            raw_ext = self.ext_var.get().strip().lstrip(".")
            if raw_ext != self.ext_var.get():
                self.ext_var.set(raw_ext)
        self._on_fields_changed()

    def _on_inline_edit_cancelled(self):
        self._on_fields_changed()

    def _compute_status_text(self) -> str:
        is_stream = self._is_stream_url(self.url)
        editing = hasattr(self, "_filename_field") and self._filename_field.is_editing()
        if editing and is_stream:
            return tr("dlg_info_stream_ext_hint")
        if editing and not self.extension_locked:
            return tr("dlg_info_ext_hint_inline")
        if self.probed_size > 0:
            return format_size_id(self.probed_size)
        if is_stream:
            return "Stream HD (1080p MP4)"
        if self.is_probing:
            return tr("dlg_info_probing")
        if not self.extension_locked:
            ext_val = self.ext_var.get().strip().lstrip(".") if hasattr(self, "ext_var") else ""
            if not ext_val:
                return tr("dlg_info_ext_hint_inline")
        return format_size_id(self.probed_size)

    def resolved_filename(self) -> str:
        raw_base = self.name_var.get() if hasattr(self, "name_var") else self._init_base
        if self.extension_locked:
            base = _strip_duplicate_ext(raw_base, self.locked_ext)
            return f"{base}{self.locked_ext}"
        _, norm_ext = _validate_custom_ext(self.ext_var.get() if hasattr(self, "ext_var") else "")
        return f"{raw_base}{norm_ext}"

    def resolved_folder(self) -> str:
        raw_dir = self.folder_var.get().strip() if hasattr(self, "folder_var") else self.cat_folder
        if not raw_dir:
            return ""
        try:
            return os.path.abspath(raw_dir)
        except Exception:
            return raw_dir

    def resolved_output_path(self) -> str:
        folder = self.resolved_folder()
        fname = self.resolved_filename()
        return os.path.join(folder, fname) if folder else fname

    def _run_validation(self) -> tuple[bool, Optional[str]]:
        raw_base = self.name_var.get()
        effective_base = _strip_duplicate_ext(raw_base, self.locked_ext) if self.extension_locked else raw_base

        name_err_short = _validate_base_name(effective_base, short=True)
        name_err_full = _validate_base_name(effective_base, short=False)
        ext_err = None
        if not self.extension_locked:
            ext_err, _ = _validate_custom_ext(self.ext_var.get())

        folder_str = self.folder_var.get().strip() if hasattr(self, "folder_var") else self.cat_folder
        folder_ok = _is_writable_folder(folder_str)
        folder_err = None if folder_ok else tr("dlg_info_err_path")

        full_out = self.resolved_output_path()
        len_err = None
        if folder_ok and not name_err_full and not ext_err and len(full_out) > MAX_WINDOWS_PATH_LEN:
            len_err = tr("dlg_info_err_path_too_long", length=len(full_out))

        card_err = bool(name_err_full or ext_err)
        path_err = bool(folder_err or len_err)

        if hasattr(self, "_filename_field"):
            self._filename_field.set_error(card_err or (bool(len_err) and not bool(folder_err)))
        if hasattr(self, "_path_box"):
            self._path_box.set_error(path_err)

        inline_short = name_err_short or ext_err or folder_err or len_err
        inline_full = name_err_full or ext_err or folder_err or len_err
        is_stream = self._is_stream_url(self.url)

        if hasattr(self, "_lbl_inline_err") and hasattr(self, "lbl_size"):
            if inline_short:
                if self.lbl_size.winfo_ismapped():
                    self.lbl_size.pack_forget()
                if hasattr(self, "_shimmer_canvas") and self._shimmer_canvas.winfo_ismapped():
                    self._shimmer_canvas.pack_forget()
                row_w = max(200, self._status_row.winfo_width()) if self._status_row.winfo_width() > 20 else scale_px(320, scale=self._scale)
                disp_err = middle_ellipsis(inline_short, row_w - 6, FONT_SMALL, widget=self._lbl_inline_err)
                self._lbl_inline_err.config(text=disp_err)
                if self._inline_err_tip:
                    self._inline_err_tip.set_text(inline_full or inline_short)
                if not self._lbl_inline_err.winfo_ismapped():
                    self._lbl_inline_err.pack(side=tk.LEFT, fill=tk.X)
            else:
                if self._lbl_inline_err.winfo_ismapped():
                    self._lbl_inline_err.pack_forget()
                self.lbl_size.config(
                    text=self._compute_status_text(),
                    fg=THEME["accent_primary"] if (not self.extension_locked and self.probed_size <= 0 and not self.is_probing and not is_stream) else THEME["text_muted"],
                )
                if not self.lbl_size.winfo_ismapped():
                    self.lbl_size.pack(side=tk.LEFT)
                if self.is_probing and self.probed_size <= 0 and not is_stream and hasattr(self, "_shimmer_canvas"):
                    if not self._shimmer_canvas.winfo_ismapped():
                        self._shimmer_canvas.pack(side=tk.LEFT, padx=(scale_px(10, scale=self._scale), 0), pady=(scale_px(2, scale=self._scale), 0))

        has_blocking_err = bool(card_err or path_err)
        if not has_blocking_err and full_out and os.path.exists(full_out) and not os.path.isdir(full_out):
            self._lbl_path_warn.config(text=tr("dlg_info_err_exists"))
            if not self._lbl_path_warn.winfo_ismapped():
                self._lbl_path_warn.pack(fill=tk.X, pady=(scale_px(4, scale=self._scale), 0))
                self._fit_window_height()
        else:
            if hasattr(self, "_lbl_path_warn") and self._lbl_path_warn.winfo_ismapped():
                self._lbl_path_warn.pack_forget()
                self._fit_window_height()

        if hasattr(self, "btn_start"):
            self.btn_start.config(state="disabled" if has_blocking_err else "normal")

        first_focus_kind = "name" if name_err_full else ("ext" if ext_err else ("path" if path_err else None))
        return (not has_blocking_err), first_focus_kind

    def _on_fields_changed(self):
        if getattr(self, "_closing", False):
            return
        try:
            self.title = self.resolved_filename()
            self.output_path = self.resolved_output_path()
            if hasattr(self, "path_var"):
                self.path_var.set(self.output_path)
            if not self.extension_locked:
                self._update_app_icon(self.title)
            if hasattr(self, "_filename_field") and not self._filename_field.is_editing():
                self._filename_field.refresh()
            if hasattr(self, "_path_box"):
                self._path_box.set_tooltip(self._save_to_tooltip_text(self.output_path), custom=True)
                self._path_box.set_text(self.output_path)
            if hasattr(self, "cb_remember") and self.cb_remember:
                self.cb_remember.set_suffix(self.resolved_folder() or self.cat_folder)
            self._run_validation()
        except Exception:
            pass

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

    def _update_app_icon(self, filename: str):
        try:
            from PIL import Image, ImageTk
            tile_target = filename
            if not self.extension_locked:
                _, norm_ext = _validate_custom_ext(self.ext_var.get() if hasattr(self, "ext_var") else "")
                ext = extract_ext_label(f"file{norm_ext}" if norm_ext else "", "")
            else:
                ext = extract_ext_label(f"file{self.locked_ext}", self.url)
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
            self._run_validation()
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
        self.cat_folder = settings.get_category_path(self.category)
        self.remember_var.set(False)
        if hasattr(self, "cb_remember") and self.cb_remember:
            self.cb_remember.config(text=tr("dlg_info_remember", cat=cat_disp))
            self.cb_remember.set_suffix(self.cat_folder)
        if hasattr(self, "folder_var"):
            self.folder_var.set(self.cat_folder)

    def _on_browse(self):
        cur_dir = self.resolved_folder() or os.path.expanduser("~/Downloads")
        if not os.path.exists(cur_dir):
            cur_dir = os.path.expanduser("~/Downloads")

        try:
            self.top.grab_release()
        except Exception:
            pass

        chosen_dir = filedialog.askdirectory(
            parent=self.top,
            initialdir=cur_dir,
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
            self.cat_folder = chosen_dir
            self.remember_var.set(True)
            if hasattr(self, "cb_remember") and self.cb_remember:
                self.cb_remember.set_suffix(chosen_dir)
            if hasattr(self, "folder_var"):
                self.folder_var.set(chosen_dir)
        try:
            self.btn_browse.focus_set()
        except Exception:
            pass

    def _validate_before_finish(self) -> bool:
        ok, focus_kind = self._run_validation()
        if not ok:
            if focus_kind == "name":
                self._filename_field.enter_edit_mode()
            elif focus_kind == "ext":
                self._filename_field.enter_edit_mode()
                if self.ext_entry is not None:
                    self.ext_entry.focus_set()
            else:
                self.btn_browse.focus_set()
            return False
        return True

    def _on_start(self):
        if self._filename_field.is_editing():
            self._filename_field.commit_edit(restore_focus=False)
        if not self._validate_before_finish():
            return
        self.action = DialogAction.START
        self._finish()

    def _on_later(self):
        if self._filename_field.is_editing():
            self._filename_field.commit_edit(restore_focus=False)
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
            self.on_action(self.action, self.url, self.resolved_output_path(), parts)

    def close(self):
        self._on_cancel()

    def _finish(self):
        self._closing = True
        if self.extension_locked and self.locked_ext:
            self.name_var.set(_strip_duplicate_ext(self.name_var.get(), self.locked_ext))
        elif not self.extension_locked:
            self.ext_var.set(self.ext_var.get().strip().lstrip("."))

        target_dir = self.resolved_folder()
        final_path = self.resolved_output_path()
        self.output_path = final_path
        final_cat = get_canonical_category_key(self.cat_var.get())
        if target_dir and self.remember_var.get():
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
            self.on_action(self.action, self.url, final_path, parts)


def _is_valid_http_url(url: str) -> bool:
    u = (url or "").strip()
    if not u or any(c.isspace() for c in u):
        return False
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
            self.top.update_idletasks()
            self._url_box._redraw()
            self._path_box._redraw()
            self._filename_field._redraw()
            self.cb_remember._fit_suffix()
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
        self.top.withdraw()
        self.top.configure(bg=THEME["surface"])
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=THEME["surface"], border_color=THEME["surface"], text_color=THEME["text_primary"])
        self.top.title(f"0% {self.filename}")
        self.top.geometry("600x480")
        self.top.minsize(540, 420)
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


def _folder_display_path(path: str) -> str:
    """Returns the normalized folder path (with trailing separator) for DownloadCompleteDialog."""
    if not path:
        return ""
    try:
        if os.path.isdir(path):
            d = path
        else:
            d = os.path.dirname(path)
        if not d:
            return ""
        if not d.endswith(("\\", "/")):
            d = d + os.sep
        return d
    except Exception:
        return os.path.dirname(path)


def _is_own_process_foreground(parent: Any = None) -> bool:
    """Returns True on Windows when the OS foreground window belongs to our own process
    and parent is not withdrawn (so activating DownloadCompleteDialog won't steal external focus).
    """
    if sys.platform != "win32":
        return False
    try:
        if parent is not None and hasattr(parent, "winfo_exists") and parent.winfo_exists():
            try:
                if parent.state() == "withdrawn":
                    return False
            except Exception:
                pass
        import ctypes
        user32 = ctypes.windll.user32
        fg_hwnd = user32.GetForegroundWindow()
        if not fg_hwnd:
            return False
        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()
    except Exception:
        return False


def _nearest_existing_folder(path: str) -> Optional[str]:
    if not path:
        return None
    try:
        cur = os.path.dirname(os.path.abspath(path))
        while cur and not os.path.isdir(cur):
            parent = os.path.dirname(cur)
            if parent == cur:
                return None
            cur = parent
        return cur if cur and os.path.isdir(cur) else None
    except Exception:
        return None


class DownloadCompleteDialog:
    """Liquid Glass completion modal with smart foreground activation, 500ms input guard,
    sequential '1 of N' queue, missing-file handling, and persistent 'Don't show again'.
    """

    def __init__(
        self,
        parent: tk.Tk,
        title: str,
        output_path: str,
        total_bytes: int = 0,
        task_id: Optional[str] = None,
        items: Optional[list[dict[str, Any]]] = None,
        on_close: Optional[Callable[[], None]] = None,
        input_guard_sec: float = 0.50,
    ):
        self.parent = parent
        self._items: list[dict[str, Any]] = (
            [dict(x) for x in items]
            if items
            else [{"task_id": task_id, "title": title, "output_path": output_path, "total_bytes": total_bytes}]
        )
        self._cur_idx: int = 0
        self.on_close = on_close
        self._input_guard_sec = max(0.0, float(input_guard_sec))
        self._shown_monotonic: float = time.monotonic()
        self._closing: bool = False
        self._timers: Optional[ModalAfterTracker] = None
        self._tk_icon: Optional[Any] = None
        self._check_photo: Optional[Any] = None

        self._sync_current_attrs()
        self._build_ui()

    def _sync_current_attrs(self):
        cur = self._items[self._cur_idx]
        self.task_id = cur.get("task_id")
        self.title = str(cur.get("title") or os.path.basename(str(cur.get("output_path") or "")) or "download")
        self.output_path = str(cur.get("output_path") or "")
        self.folder_display = _folder_display_path(self.output_path) or (
            _folder_display_path(_nearest_existing_folder(self.output_path) or "")
        ) or self.output_path
        self.total_bytes = int(cur.get("total_bytes") or 0)

    def _is_input_guarded(self) -> bool:
        return (time.monotonic() - self._shown_monotonic) < self._input_guard_sec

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
        self.top.withdraw()
        self.top.configure(bg=bg)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=fg)
        self._timers = ModalAfterTracker(self.top)
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self._title_font = dialog_font(18, weight="bold", display=True, scale=s)
        self._subtitle_font = dialog_font(13, scale=s)
        self._name_font = dialog_font(14, weight="bold", display=True, scale=s)
        self._size_font = dialog_font(12, scale=s)
        self._folder_font = dialog_font(12, mono=True, scale=s)

        win_w = scale_px(500, scale=s)
        win_h = scale_px(250, scale=s)
        min_h = scale_px(236, scale=s)

        self.top.title(tr("complete_title"))
        self.top.geometry(f"{win_w}x{win_h}")
        self.top.minsize(win_w, min_h)
        self.top.resizable(True, False)
        try:
            if self.parent is not None and self.parent.winfo_exists() and self.parent.winfo_viewable():
                self.top.transient(self.parent)
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)

        pad_x = scale_px(22, scale=s)

        # 1. Hero Header: 44px Emerald Check Badge + Title/Subtitle + Optional Queue Pill
        hdr = tk.Frame(self._root_panel, bg=bg)
        hdr.grid(row=0, column=0, sticky=tk.EW, padx=pad_x, pady=(scale_px(18, scale=s), scale_px(16, scale=s)))
        hdr.columnconfigure(1, weight=1)

        badge_sz = scale_px(44, scale=s)
        self._chk_canvas = tk.Canvas(hdr, width=badge_sz, height=badge_sz, bg=bg, highlightthickness=0, bd=0)
        self._chk_canvas.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(14, scale=s)), sticky=tk.W)
        self._draw_check_badge(badge_sz)

        tk.Label(
            hdr,
            text=tr("complete_header"),
            bg=bg,
            fg=fg,
            font=self._title_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        ).grid(row=0, column=1, sticky=tk.SW)

        tk.Label(
            hdr,
            text=tr("complete_subtitle"),
            bg=bg,
            fg=fg_muted,
            font=self._subtitle_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        ).grid(row=1, column=1, sticky=tk.NW, pady=(scale_px(1, scale=s), 0))

        self._queue_badge = GlassPillBadge(
            hdr,
            text=tr("complete_queue_badge", current=1, total=max(1, len(self._items))),
            icon_name=None,
            parent_bg=bg,
        )
        if len(self._items) > 1:
            self._queue_badge.grid(row=0, column=2, rowspan=2, sticky=tk.NE, padx=(scale_px(10, scale=s), 0))

        # 2. Frosted File Summary Card (uniform 14px dark inset + folder-only monospace path)
        self.info_frame = GlassCardBox(
            self._root_panel,
            padx=14,
            pady=12,
            radius=14,
            parent_bg=bg,
        )
        self.info_frame.grid(row=1, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(18, scale=s)))
        card_body = self.info_frame.body
        card_body.columnconfigure(1, weight=1)

        self.icon_label = tk.Label(card_body, bg=card_bg, bd=0, padx=0, pady=0)
        self.icon_label.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(12, scale=s)), sticky=tk.NW, pady=(scale_px(1, scale=s), 0))

        self._meta_wrap = tk.Frame(card_body, bg=card_bg)
        self._meta_wrap.grid(row=0, column=1, rowspan=2, sticky=tk.EW)
        self._meta_wrap.columnconfigure(0, weight=1)

        self.lbl_name = tk.Label(self._meta_wrap, text=self.title, bg=card_bg, fg=fg, font=self._name_font, anchor=tk.W, padx=0, pady=0, bd=0)
        self.lbl_name.pack(fill=tk.X)
        self._name_tip = Tooltip(self.lbl_name, self.title)

        self.lbl_size = tk.Label(self._meta_wrap, text=format_size_id(self.total_bytes), bg=card_bg, fg=fg_sec, font=self._size_font, anchor=tk.W, padx=0, pady=0, bd=0)
        self.lbl_size.pack(fill=tk.X, pady=(scale_px(2, scale=s), 0))

        self.lbl_path = tk.Label(self._meta_wrap, text=self.folder_display, bg=card_bg, fg=fg_muted, font=self._folder_font, anchor=tk.W, padx=0, pady=0, bd=0)
        self.lbl_path.pack(fill=tk.X, pady=(scale_px(2, scale=s), 0))
        self._path_tip = Tooltip(self.lbl_path, self.folder_display)

        self.lbl_file_status = tk.Label(
            self._meta_wrap,
            text="",
            bg=card_bg,
            fg=THEME["danger"],
            font=self._size_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self._meta_wrap.bind("<Configure>", lambda _e: self._fit_card_labels(), add="+")

        # 3. Hairline Divider (1px rgba(255,255,255,.10)) + Footer Action Bar (rgba(0,0,0,.20))
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=2, column=0, sticky=tk.EW)

        self.btn_frame = tk.Frame(self._root_panel, bg=footer_bg, padx=pad_x, pady=scale_px(14, scale=s))
        self.btn_frame.grid(row=3, column=0, sticky=tk.EW)

        self.dont_show_var = tk.BooleanVar(master=self.top, value=False)
        self.cb_dont_show = GlassCheckBox(
            self.btn_frame,
            text=tr("complete_dont_show"),
            variable=self.dont_show_var,
            parent_bg=footer_bg,
            wraplength=0,
            font=self._size_font,
        )
        self.cb_dont_show.pack(side=tk.LEFT, anchor=tk.CENTER)

        self._right_btns = tk.Frame(self.btn_frame, bg=footer_bg)
        right_btns = self._right_btns
        right_btns.pack(side=tk.RIGHT)

        # Packed left-to-right so Tab order matches visual order: Don't show -> Done/Next -> Open folder -> Open file
        done_label = tr("complete_next") if len(self._items) > 1 else tr("complete_done")
        sec_font = dialog_font(13, semibold=True, scale=s)
        prim_font = dialog_font(13, weight="bold", scale=s)
        btn_gap = scale_px(10, scale=s)

        self.btn_done = create_modern_button(
            right_btns,
            done_label,
            self._on_done_or_next,
            kind="secondary",
            height=scale_px(34, scale=s),
            padx=scale_px(10, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_done.pack(side=tk.LEFT)

        self.btn_folder = create_modern_button(
            right_btns,
            tr("complete_open_folder"),
            self._on_open_folder,
            kind="secondary",
            icon="folder",
            height=scale_px(34, scale=s),
            padx=scale_px(10, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
            icon_size=scale_px(15, scale=s),
        )
        self.btn_folder.pack(side=tk.LEFT, padx=(btn_gap, 0))

        self.btn_open = create_modern_button(
            right_btns,
            tr("complete_open_file"),
            self._on_open,
            kind="primary",
            height=scale_px(38, scale=s),
            padx=scale_px(14, scale=s),
            pady=0,
            radius=scale_px(12, scale=s),
            font=prim_font,
            specular=False,
        )
        self.btn_open.pack(side=tk.LEFT, padx=(btn_gap, 0))

        # Apply 500ms keyboard guard to all footer buttons to prevent accidental key activation on pop-up
        for b in (self.btn_done, self.btn_folder, self.btn_open):
            b._keyboard_guard = self._is_input_guarded

        self._render_current_item(reset_guard=True)

        self.top.update_idletasks()
        req_w = max(win_w, self._root_panel.winfo_reqwidth())
        req_h = max(win_h, self._root_panel.winfo_reqheight())
        self.top.minsize(req_w, max(min_h, req_h - scale_px(12, scale=s)))
        center_modal_on_parent(self.top, self.parent, req_w, req_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_default_enter,
            on_escape=self.close,
            explicit_enter_widgets=(self.cb_dont_show, self.btn_done, self.btn_folder, self.btn_open),
        )
        self.top.bind("<space>", self._on_top_space_guard, add="+")

        # Activate normally only when our own app is OS-foreground (500ms guard still prevents Enter/Space trigger).
        # When user is in another application, never call focus_force() or steal OS focus.
        own_fg = _is_own_process_foreground(self.parent)
        try:
            self.top.deiconify()
            self.top.update_idletasks()
            self._fit_card_labels()
            self._fit_footer_checkbox()
            self.top.lift()
            if own_fg:
                self.top.focus_force()
                apply_dark_titlebar(self.top)
            self._shown_monotonic = time.monotonic()
        except Exception:
            pass
        target_btn = self.btn_open if str(self.btn_open.cget("state")) != "disabled" else self.btn_folder
        set_programmatic_focus(self.top, target_btn)

    def _draw_check_badge(self, size: int):
        c = self._chk_canvas
        c.delete("all")
        bg = self._pal["modal"]
        s = getattr(self, "_scale", 1.0)
        fill_rgba = (79, 220, 154, 42) if is_opaque_mode() else (79, 220, 154, 36)
        border_rgba = (79, 220, 154, 96) if is_opaque_mode() else (79, 220, 154, 87)
        try:
            from PIL import ImageTk
            im = render_check_badge_pil(
                size=size,
                fill_rgba=fill_rgba,
                border_rgba=border_rgba,
                check_color=THEME["success"],
                check_size=scale_px(22, scale=s),
                parent_bg=bg,
            )
            if im is not None:
                self._check_photo = ImageTk.PhotoImage(im, master=c)
                c.create_image(0, 0, image=self._check_photo, anchor=tk.NW)
                return
        except Exception:
            pass
        fill_col = "#132924" if not is_opaque_mode() else "#152d27"
        ring_col = "#245c4b"
        c.create_oval(2, 2, size - 2, size - 2, fill=fill_col, outline=ring_col, width=1.5)
        p = size
        c.create_line([p * 0.30, p * 0.52, p * 0.44, p * 0.66, p * 0.72, p * 0.34], fill=THEME["success"], width=2)

    def _update_app_icon(self, filename: str):
        try:
            from PIL import Image, ImageTk
            ext = extract_ext_label(filename, "")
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

    def _fit_card_labels(self):
        try:
            if not self._meta_wrap.winfo_exists():
                return
            w = max(180, self._meta_wrap.winfo_width() - 6)
            self.lbl_name.config(text=middle_ellipsis(self.title, w, self._name_font, widget=self.lbl_name))
            self.lbl_path.config(text=middle_ellipsis(self.folder_display, w, self._folder_font, widget=self.lbl_path))
        except Exception:
            pass

    def _fit_footer_checkbox(self):
        try:
            if not hasattr(self, "cb_dont_show") or not hasattr(self, "_right_btns"):
                return
            s = getattr(self, "_scale", 1.0)
            self._right_btns.update_idletasks()
            pad_x = scale_px(22, scale=s)
            win_w = max(scale_px(500, scale=s), self._root_panel.winfo_width())
            avail = max(120, win_w - pad_x * 2)
            right_w = self._right_btns.winfo_reqwidth()
            min_gap = scale_px(10, scale=s)
            max_cb_w = avail - right_w - min_gap

            import tkinter.font as tkfont
            f = tkfont.Font(root=self.top, font=self._size_font)
            txt_w = f.measure(tr("complete_dont_show"))
            box_w = self.cb_dont_show._box.winfo_reqwidth() + scale_px(4, scale=s)
            if (box_w + txt_w) <= max_cb_w:
                self.cb_dont_show.set_wraplength(0)
            else:
                self.cb_dont_show.set_wraplength(max(scale_px(96, scale=s), max_cb_w - box_w - scale_px(4, scale=s)))
        except Exception:
            pass

    def _fit_window_height(self):
        try:
            if not self.top.winfo_exists():
                return
            self._fit_footer_checkbox()
            self.top.update_idletasks()
            s = getattr(self, "_scale", 1.0)
            cur_w = max(scale_px(500, scale=s), self._root_panel.winfo_reqwidth())
            req_h = max(scale_px(236, scale=s), self._root_panel.winfo_reqheight())
            max_h = max(220, self.top.winfo_screenheight() - 60)
            self.top.geometry(f"{cur_w}x{min(req_h, max_h)}")
        except Exception:
            pass

    def _sync_queue_controls(self):
        total = len(self._items)
        has_next = (self._cur_idx + 1) < total
        if hasattr(self, "_queue_badge"):
            if total > 1:
                self._queue_badge.config(text=tr("complete_queue_badge", current=self._cur_idx + 1, total=total))
                if not self._queue_badge.winfo_ismapped():
                    self._queue_badge.grid(row=0, column=2, rowspan=2, sticky=tk.NE, padx=(scale_px(10, scale=self._scale), 0))
            else:
                if self._queue_badge.winfo_ismapped():
                    self._queue_badge.grid_forget()
        if hasattr(self, "btn_done"):
            self.btn_done.config(text=tr("complete_next") if has_next else tr("complete_done"))
        self._fit_footer_checkbox()

    def _sync_file_existence_state(self) -> bool:
        exists = bool(self.output_path and os.path.exists(self.output_path))
        if exists:
            if self.lbl_file_status.winfo_ismapped():
                self.lbl_file_status.pack_forget()
            self.btn_open.config(state="normal")
        else:
            self.lbl_file_status.config(text=tr("complete_file_missing"))
            if not self.lbl_file_status.winfo_ismapped():
                self.lbl_file_status.pack(fill=tk.X, pady=(scale_px(3, scale=self._scale), 0))
            self.btn_open.config(state="disabled")
        self._fit_window_height()
        return exists

    def _render_current_item(self, reset_guard: bool = True):
        self._sync_current_attrs()
        self._update_app_icon(self.title)
        self.lbl_size.config(text=format_size_id(self.total_bytes))
        self._name_tip.set_text(self.title)
        self._path_tip.set_text(self.folder_display)
        self._fit_card_labels()
        self._sync_queue_controls()
        exists = self._sync_file_existence_state()
        if reset_guard:
            self._shown_monotonic = time.monotonic()
        if not exists:
            try:
                if self.top.focus_get() is self.btn_open:
                    self.btn_folder.focus_set()
            except Exception:
                pass

    def enqueue_item(self, item: dict[str, Any]):
        tid = item.get("task_id")
        if tid is not None and any(it.get("task_id") == tid for it in self._items):
            return
        self._items.append(dict(item))
        self._sync_queue_controls()

    def remove_task(self, task_id: str):
        if not task_id:
            return
        remaining_after = [it for it in self._items[self._cur_idx + 1 :] if it.get("task_id") != task_id]
        cur_matches = self._items[self._cur_idx].get("task_id") == task_id
        if not cur_matches and len(remaining_after) == len(self._items) - self._cur_idx - 1:
            return
        prefix = self._items[: self._cur_idx]
        if cur_matches:
            if remaining_after:
                self._items = prefix + remaining_after
                self._render_current_item(reset_guard=True)
            else:
                self.close()
        else:
            self._items = prefix + [self._items[self._cur_idx]] + remaining_after
            self._sync_queue_controls()

    def _on_top_space_guard(self, _event=None):
        if self._is_input_guarded():
            return "break"
        return None

    def _on_default_enter(self):
        if self._is_input_guarded():
            return
        if str(self.btn_open.cget("state")) != "disabled":
            self._on_open()

    def _on_done_or_next(self):
        if self._cur_idx + 1 < len(self._items):
            self._cur_idx += 1
            self._render_current_item(reset_guard=True)
            return
        self.close()

    def _on_open(self):
        if not self._sync_file_existence_state():
            try:
                self.btn_folder.focus_set()
            except Exception:
                pass
            return
        try:
            os.startfile(self.output_path)
        except Exception:
            pass
        self.close()

    def _on_open_folder(self):
        folder = _nearest_existing_folder(self.output_path)
        if folder:
            try:
                os.startfile(folder)
            except Exception:
                pass
        self.close()

    def close(self):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        try:
            if hasattr(self, "dont_show_var") and self.dont_show_var.get():
                settings.set_show_complete_dialog(False)
        except Exception:
            pass
        if self._timers:
            self._timers.cancel_all()
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        if self.on_close:
            try:
                self.on_close()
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
        self.top.withdraw()
        self.top.configure(bg=THEME["surface"])
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=THEME["surface"], border_color=THEME["surface"], text_color=THEME["text_primary"])
        self.top.title(tr("dlg_opts_title"))
        self.top.geometry("620x630")
        self.top.minsize(580, 560)
        self.top.resizable(True, True)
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

        self.cb_show_complete_var = tk.BooleanVar(value=self.sm.get_show_complete_dialog())
        tk.Checkbutton(
            tab_general,
            text=tr("chk_show_complete_dialog"),
            variable=self.cb_show_complete_var,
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
            self.sm.set_show_complete_dialog(bool(self.cb_show_complete_var.get()))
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
