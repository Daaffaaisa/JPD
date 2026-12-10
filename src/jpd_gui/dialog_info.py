"""DownloadInfoDialog: Liquid Glass 'New download' modal dialog."""

from __future__ import annotations

from enum import Enum
import os
import sys
import time
import urllib.parse
import tkinter as tk
from tkinter import ttk, filedialog
from typing import Any, Callable, Optional

from jpd_core.security import (
    evaluate_filename_security,
    get_filename_warning_tier,
)
from jpd_gui.settings import settings
from jpd_gui.i18n import (
    tr,
    get_current_lang,
    format_size_id,
    format_time_left,
    get_category_display_name,
    get_canonical_category_key,
    CATEGORY_KEYS,
)
from jpd_gui.theme import (
    THEME,
    Tooltip,
    FONT_DISPLAY,
    FONT_TITLE,
    FONT_HEADING,
    FONT_BODY,
    FONT_SMALL,
    RADIUS_BTN,
    RADIUS_ROW,
    RoundedButton,
    apply_dark_titlebar,
    bind_dark_titlebar_lifecycle,
    composite_rgba_hex,
    create_modern_button,
    dialog_font,
    draw_round_rectangle,
    draw_skeleton_shimmer,
    is_opaque_mode,
    is_reduced_motion,
    mark_focus_visible,
    render_check_badge_pil,
    scale_px,
    setup_global_ttk_theme,
    apply_window_icon,
)
from jpd_gui.dialog_widgets import (
    ConnectionTableViewport,
    DialogNoticeRow,
    FileWarningBanner,
    GlassBrowserChip,
    GlassCardBox,
    release_widget_tree_photos,
    GlassCheckBox,
    GlassGradientProgressBar,
    GlassInputBox,
    GlassPathField,
    GlassPillBadge,
    GlassReadonlyField,
    GlassSegmentedSelector,
    GlassSegmentedTabButton,
    GlassSelectBox,
    GlassSwitch,
    GlassTextAreaBox,
    InlineFilenameField,
    ModalAfterTracker,
    ScrollableModalBody,
    bind_modal_keyboard_focus_navigation,
    center_modal_on_parent,
    configure_minimizable_dialog_chrome,
    get_monitor_work_area,
    get_window_frame_chrome,
    is_window_effectively_visible,
    max_client_size_for_work_area,
    middle_ellipsis,
    modal_surface_palette,
    set_programmatic_focus,
)
from jpd_gui.details_panel import get_large_ext_tile_pil
from jpd_gui.glass_table import extract_ext_label


from jpd_gui.dialog_common import (
    DYNAMIC_ENDPOINT_EXTS,
    MAX_WINDOWS_PATH_LEN,
    WINDOWS_FORBIDDEN_NAME_CHARS,
    WINDOWS_RESERVED_STEMS,
    DialogAction,
    _folder_display_path,
    _format_source_display,
    _is_own_process_foreground,
    _is_valid_http_url,
    _is_writable_folder,
    _nearest_existing_folder,
    _split_initial_name_and_ext,
    _strip_duplicate_ext,
    _validate_base_name,
    _validate_custom_ext,
    format_file_security_warning,
)
from jpd_gui.dialog_add_url import AddUrlDialog
from jpd_gui.dialog_consent import BrowserConflictConfirmDialog, ClipboardConsentDialog

from jpd_gui.dialog_common import get_dpi_scale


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
        security_severity: str = "none",
        raw_filename: Optional[str] = None,
        is_probing: bool = False,
        probe_meta: Optional[dict[str, Any]] = None,
        input_guard_sec: float = 0.0,
        steal_focus: bool = True,
    ):
        self.parent = parent
        self.url = url
        self._input_guard_sec = max(0.0, float(input_guard_sec or 0.0))
        self._steal_focus = bool(steal_focus)
        self._shown_monotonic: float = time.monotonic()
        self.title = title or "download"
        self.raw_filename = raw_filename
        self.probed_size = probed_size
        self.probe_meta: dict[str, Any] = dict(probe_meta or {})
        self.category = get_canonical_category_key(category)
        self.action = DialogAction.CANCEL
        self.on_action = on_action
        self.is_suspicious = is_suspicious
        self.security_warning = security_warning
        norm_sev = (security_severity or "").strip().lower()
        if norm_sev in ("danger", "hard"):
            self.security_severity = "hard"
        elif norm_sev in ("caution", "info"):
            self.security_severity = "info"
        else:
            self.security_severity = "none"
        self.warning_tier: str = "none"
        self._hard_confirm_armed: bool = False
        self._last_evaluated_filename: str = ""
        self._explicit_security_override: bool = bool(is_suspicious and security_warning)
        self._banner_anim_after_id: Optional[str] = None
        self._banner_cur_h: int = 0
        self._banner_slot_h: int = 0
        self._ui_initialized: bool = False
        self.is_probing = is_probing

        self._init_base, self._init_ext, self.extension_locked = _split_initial_name_and_ext(self.title, self.url)
        self.locked_ext = self._init_ext if self.extension_locked else ""

        downloads_dir = default_folder or os.path.join(os.path.expanduser("~"), "Downloads")
        self._default_base = downloads_dir
        self.cat_folder = settings.get_category_path(self.category, default_base=self._default_base)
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
        # Standalone minimizable download confirmation window (do NOT set transient/grab_set,
        # which strip WS_MINIMIZEBOX and block SC_MINIMIZE on Windows).
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)
        self._root_panel.rowconfigure(0, weight=1)

        self._body_scroller = ScrollableModalBody(self._root_panel, bg=bg, scale=s)
        self._body_scroller.grid(row=0, column=0, sticky=tk.NSEW)
        body_host = self._body_scroller.body
        body_host.columnconfigure(0, weight=1)

        pad_x = scale_px(22, scale=s)
        row_idx = 0

        # 1. Read-Only Link Field (hover/focus reveals subtle right-edge copy icon)
        sec_link = tk.Frame(body_host, bg=bg)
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
            body_host,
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
        sec_cat = tk.Frame(body_host, bg=bg)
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
        sec_save = tk.Frame(body_host, bg=bg)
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
        self.remember_var = tk.BooleanVar(
            master=self.top,
            value=self._is_saved_default_folder(self.cat_folder, self.category),
        )
        self.cb_remember = GlassCheckBox(
            body_host,
            text=tr("dlg_info_remember", cat=current_display),
            variable=self.remember_var,
            suffix_text=self.cat_folder,
            parent_bg=bg,
        )
        self.cb_remember.grid(row=row_idx, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(18, scale=s)))
        row_idx += 1

        # 6. Two-Tier Security Warning Banner Slot (above footer; fixed height for info<->hard,
        # smooth short height animation for none<->shown obeying reduced motion)
        self._banner_slot_h = FileWarningBanner.compute_fixed_slot_height(self.top, scale=s)
        self._banner_cur_h = 0
        self._security_banner_slot = tk.Frame(
            body_host,
            bg=bg,
            height=0,
            bd=0,
            highlightthickness=0,
        )
        self._security_banner_slot.pack_propagate(False)
        self._security_banner_slot.grid_propagate(False)
        self._security_banner_slot.grid(
            row=row_idx,
            column=0,
            sticky=tk.EW,
            padx=pad_x,
            pady=(0, scale_px(12, scale=s)),
        )
        self._security_banner_slot.grid_remove()
        self._security_banner = FileWarningBanner(
            self._security_banner_slot,
            parent_bg=bg,
            scale=s,
        )
        self._security_banner.pack(fill=tk.BOTH, expand=True)
        self.lbl_security_warning = self._security_banner
        row_idx += 1

        # 7. Hidden Description widgets kept in code per docs/BACKLOG.md
        self._desc_sec = tk.Frame(body_host, bg=bg)
        self._desc_toggle = tk.Canvas(self._desc_sec, height=1, bg=bg, highlightthickness=0, bd=0, takefocus=False)
        self._desc_wrap = tk.Frame(self._desc_sec, bg=bg)
        self._desc_var = tk.StringVar(master=self.top, value="")
        self._desc_box = GlassInputBox(self._desc_wrap, textvariable=self._desc_var, height=34, parent_bg=bg)
        self.desc_entry = self._desc_box.entry
        self.desc_entry.configure(takefocus=False)

        # 8. Hairline Divider + Fixed Footer Action Bar (always visible outside scroll viewport)
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)

        self.btn_frame = tk.Frame(
            self._root_panel,
            bg=footer_bg,
            padx=pad_x,
            pady=scale_px(14, scale=s),
        )
        self.btn_frame.grid(row=2, column=0, sticky=tk.EW)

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
        self.btn_start.bind("<FocusOut>", lambda _e: self._on_start_btn_focus_out(), add="+")

        # Bind traces AFTER all controls exist
        self.name_var.trace_add("write", lambda *_: self._on_fields_changed())
        self.ext_var.trace_add("write", lambda *_: self._on_fields_changed())
        self.folder_var.trace_add("write", lambda *_: self._on_fields_changed())
        self._update_app_icon(self.resolved_filename())
        self._on_fields_changed()

        self.top.update_idletasks()
        footer_h = self.btn_frame.winfo_reqheight() + 1
        req_h = max(win_h, self._body_scroller.content_reqheight() + footer_h + 2)
        req_w = win_w
        max_w, max_h = max_client_size_for_work_area(self.parent or self.top, margin_x=12, margin_y=12)
        clamped_w = min(req_w, max_w)
        clamped_h = min(req_h, max_h)
        self.top.minsize(min(win_w, clamped_w), min(max(min_h, req_h - scale_px(40, scale=s)), clamped_h))
        center_modal_on_parent(self.top, self.parent, clamped_w, clamped_h)
        self._ui_initialized = True

        if self._input_guard_sec > 0.0:
            for _b in (self.btn_cancel, self.btn_later, self.btn_start):
                _b._keyboard_guard = self._is_input_guarded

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
        if self._input_guard_sec > 0.0:
            self.top.bind("<space>", self._on_top_space_guard, add="+")
        self.top.bind("<Button-1>", self._on_modal_outside_click, add="+")

        self._shown_monotonic = time.monotonic()
        try:
            from jpd_core.clipboard import is_own_process_foreground
            own_fg = is_own_process_foreground()
        except Exception:
            own_fg = True

        try:
            self.top.update_idletasks()
            configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
            self.top.deiconify()
            self.top.update_idletasks()
            configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
            self._url_box._redraw()
            self._path_box._redraw()
            self._filename_field._redraw()
            self._security_banner._redraw()
            self.cb_remember._fit_suffix()
            self.top.lift()
            if self._steal_focus or own_fg:
                self.top.attributes("-topmost", True)
                if self._timers:
                    self._timers.schedule(500, self._release_topmost)
                self.top.focus_force()
                # Initial focus rests on Start download so Enter begins download once guard clears
                set_programmatic_focus(self.top, self.btn_start)
        except Exception:
            pass

    def _is_input_guarded(self) -> bool:
        if self._input_guard_sec <= 0.0:
            return False
        return (time.monotonic() - self._shown_monotonic) < self._input_guard_sec

    def _on_top_space_guard(self, _event=None):
        if self._is_input_guarded():
            return "break"
        return None

    def _release_topmost(self):
        try:
            if self.top.winfo_exists():
                self.top.attributes("-topmost", False)
        except Exception:
            pass

    def _on_default_enter(self):
        if self._is_input_guarded():
            return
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
            if self.title != self._last_evaluated_filename:
                self._reset_hard_confirm()
                self._last_evaluated_filename = self.title
            self._update_security_banner()
            self._run_validation()
        except Exception:
            pass

    def _update_security_banner(self):
        if not hasattr(self, "_security_banner"):
            return
        cur_name = self.resolved_filename()
        raw_hint = self.raw_filename if not self._is_name_modified() else None
        tier, msg = format_file_security_warning(cur_name, raw_filename=raw_hint)
        if tier == "none" and self._explicit_security_override and not self._is_name_modified():
            tier = self.security_severity if self.security_severity in ("hard", "info") else "hard"
            msg = str(self.security_warning or "")
        elif (
            tier == "hard"
            and self._explicit_security_override
            and not self._is_name_modified()
            and self.security_warning
        ):
            msg = str(self.security_warning)
        self.warning_tier = tier
        self.is_suspicious = tier != "none"
        self.security_severity = tier
        self.security_warning = msg
        self._security_banner.set_banner(tier, msg)
        target_h = self._banner_slot_h if tier in ("hard", "info") else 0
        self._animate_banner_slot_height(target_h, immediate=(not self._ui_initialized))
        if tier != "hard" and self._hard_confirm_armed:
            self._reset_hard_confirm()

    def _cancel_banner_anim(self):
        if self._banner_anim_after_id and self._timers:
            self._timers.cancel(self._banner_anim_after_id)
            self._banner_anim_after_id = None

    def _apply_banner_slot_height(self, height_px: int):
        h = max(0, int(height_px))
        self._banner_cur_h = h
        s = getattr(self, "_scale", 1.0)
        try:
            if h > 0:
                self.cb_remember.grid_configure(pady=(0, scale_px(10, scale=s)))
                self._security_banner_slot.configure(height=h)
                self._security_banner_slot.grid()
                self._security_banner._redraw()
            else:
                self._security_banner_slot.configure(height=0)
                self._security_banner_slot.grid_remove()
                self.cb_remember.grid_configure(pady=(0, scale_px(18, scale=s)))
            if self._ui_initialized:
                self._fit_window_height()
        except Exception:
            pass

    def _animate_banner_slot_height(self, target_h: int, *, immediate: bool = False):
        self._cancel_banner_anim()
        target_h = max(0, int(target_h))
        if target_h == self._banner_cur_h:
            return
        if immediate or is_reduced_motion() or not self._timers:
            self._apply_banner_slot_height(target_h)
            return
        start_h = self._banner_cur_h
        steps = 5
        step_ms = 22  # ~110ms total smooth ease-out transition

        def _tick(step_idx: int):
            self._banner_anim_after_id = None
            if getattr(self, "_closing", False) or not self.top.winfo_exists():
                return
            t = (step_idx + 1) / steps
            eased = 1.0 - (1.0 - t) ** 2
            cur = int(round(start_h + (target_h - start_h) * eased))
            self._apply_banner_slot_height(cur)
            if step_idx + 1 < steps:
                self._banner_anim_after_id = self._timers.schedule(step_ms, lambda: _tick(step_idx + 1))

        _tick(0)

    def _arm_hard_confirm(self):
        self._hard_confirm_armed = True
        if hasattr(self, "btn_start"):
            self.btn_start.config(text=tr("dlg_info_download_anyway"))
            self.btn_start.set_confirm_warning(True)
            try:
                self.btn_start.focus_set()
            except Exception:
                pass

    def _reset_hard_confirm(self):
        if not self._hard_confirm_armed:
            return
        self._hard_confirm_armed = False
        if hasattr(self, "btn_start"):
            try:
                self.btn_start.config(text=tr("dlg_info_start_download"))
                self.btn_start.set_confirm_warning(False)
            except Exception:
                pass

    def _on_start_btn_focus_out(self):
        self._reset_hard_confirm()

    def _bind_tooltip(self, widget: tk.Widget, text: str):
        try:
            from jpd_gui.theme import Tooltip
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
            max_w, max_h = max_client_size_for_work_area(self.top, margin_x=12, margin_y=12)
            cur_w = min(scale_px(568, scale=s), max_w)
            footer_h = self.btn_frame.winfo_reqheight() + 1
            body_h = self._body_scroller.content_reqheight() if hasattr(self, "_body_scroller") else self._root_panel.winfo_reqheight()
            req_h = max(scale_px(406, scale=s), body_h + footer_h + 2)
            target_h = min(req_h, max_h)
            self.top.minsize(min(cur_w, max_w), min(scale_px(290, scale=s), target_h))
            self.top.geometry(f"{cur_w}x{target_h}")
            if hasattr(self, "_body_scroller"):
                self._body_scroller._sync_scroll_state()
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

    def update_probed_info(self, info: dict[str, Any]):
        """Applies full non-lossy probe metadata (size, tri-state accept_ranges, validators, final_url)."""
        if isinstance(info, dict):
            self.probe_meta.update(info)
            cl = int(info.get("content_length", 0) or 0)
            if cl > 0:
                self.probed_size = cl
            if info.get("accept_ranges") is False and not self._is_stream_url(self.url):
                if hasattr(self, "conn_label") and self.conn_label is not None:
                    try:
                        self.conn_label.config(text=tr("dlg_info_accel_parallel", conns=1))
                    except Exception:
                        pass
        self.is_probing = False
        self._stop_shimmer()
        try:
            self._run_validation()
        except Exception:
            pass

    def update_probed_size(self, size: int):
        self.probed_size = size
        self.probe_meta["content_length"] = int(size or 0)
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

    def _get_saved_default_folder(self, category: Optional[str] = None) -> str:
        cat = category if category is not None else self.category
        return settings.get_category_path(cat, default_base=getattr(self, "_default_base", None))

    def _is_saved_default_folder(self, folder: str, category: Optional[str] = None) -> bool:
        if not folder:
            return False
        saved = self._get_saved_default_folder(category)
        if not saved:
            return False
        return os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.abspath(saved))

    def _on_cat_change(self, event=None):
        cat_disp = self.cat_var.get()
        self.category = get_canonical_category_key(cat_disp)
        self.cat_folder = self._get_saved_default_folder(self.category)
        self.remember_var.set(self._is_saved_default_folder(self.cat_folder, self.category))
        if hasattr(self, "cb_remember") and self.cb_remember:
            self.cb_remember.config(text=tr("dlg_info_remember", cat=cat_disp))
            self.cb_remember.set_suffix(self.cat_folder)
        if hasattr(self, "folder_var"):
            self.folder_var.set(self.cat_folder)

    def _on_browse(self):
        cur_dir = self.resolved_folder() or os.path.expanduser("~/Downloads")
        if not os.path.exists(cur_dir):
            cur_dir = os.path.expanduser("~/Downloads")

        chosen_dir = filedialog.askdirectory(
            parent=self.top,
            initialdir=cur_dir,
            title=tr("dlg_info_browse_title"),
        )

        try:
            self.top.lift()
            self.top.focus_force()
            configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
        except Exception:
            pass

        if chosen_dir:
            chosen_dir = os.path.abspath(chosen_dir)
            self.cat_folder = chosen_dir
            self.remember_var.set(self._is_saved_default_folder(chosen_dir, self.category))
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
        if self.warning_tier == "hard" and not self._hard_confirm_armed:
            self._arm_hard_confirm()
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
            self._tk_icon = None
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        cb = self.on_action
        self.on_action = None
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        if cb:
            parts = settings.get_max_connections()
            cb(self.action, self.url, self.resolved_output_path(), parts)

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
        if target_dir:
            try:
                os.makedirs(target_dir, exist_ok=True)
            except Exception:
                pass
        if target_dir and self.remember_var.get() and not self._is_saved_default_folder(target_dir, final_cat):
            settings.set_category_path(final_cat, target_dir)

        self._stop_shimmer()
        if self._timers:
            self._timers.cancel_all()
        try:
            self._tk_icon = None
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        cb = self.on_action
        self.on_action = None
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        if cb:
            parts = settings.get_max_connections()
            cb(self.action, self.url, final_path, parts)
