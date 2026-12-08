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
    get_dpi_scale,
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


class DialogAction(str, Enum):
    START = "START"
    LATER = "LATER"
    CANCEL = "CANCEL"


def format_file_security_warning(
    filename: str,
    *,
    raw_filename: Optional[str] = None,
) -> tuple[str, str]:
    """Single-source localized two-tier warning formatter returning `(tier, message)`.

    `tier` is `"none"`, `"info"`, or `"hard"`.
    """
    is_susp, reason_code, params = evaluate_filename_security(filename, raw_filename=raw_filename)
    tier = get_filename_warning_tier(filename, raw_filename=raw_filename)
    if not is_susp or tier == "none":
        return "none", ""
    if tier == "info":
        return "info", tr("sec_warn_info_program")
    if reason_code == "double_ext":
        return "hard", tr("sec_warn_double_ext", **params)
    if reason_code == "obfuscated_chars":
        return "hard", tr("sec_warn_obfuscated_chars")
    if reason_code == "trailing_dot_space":
        return "hard", tr("sec_warn_trailing_dot_space")
    return "hard", tr("sec_warn_risky_ext", **params)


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
        self.remember_var = tk.BooleanVar(master=self.top, value=False)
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
        if target_dir and self.remember_var.get():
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


def _is_valid_http_url(url: str) -> bool:
    u = (url or "").strip()
    if not u or any(c.isspace() for c in u):
        return False
    if not (u.startswith("http://") or u.startswith("https://")):
        return False
    try:
        from jpd_core.security import validate_download_url

        validate_download_url(u)
        return True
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

def _format_source_display(url: str) -> str:
    """Formats download source without scheme prefix for compact header subtitle."""
    raw = str(url or "").strip()
    if "://" in raw:
        raw = raw.split("://", 1)[1]
    return raw


class DownloadProgressDialog:
    """Liquid Glass active download progress window (Stage F-1c)."""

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
        on_autoclose_change: Optional[Callable[[bool], None]] = None,
        on_close: Optional[Callable[[str], None]] = None,
        resume_supported: Optional[bool] = None,
        preview_demo: bool = False,
        initial_notice: Optional[str] = None,
        initial_autoclose: Optional[bool] = None,
        initial_speed_limit_bps: int = 0,
        is_stream: Optional[bool] = None,
    ):
        self.parent = parent
        self.task_id = task_id
        self.url = url
        self.output_path = output_path
        self.total_bytes = total_bytes
        self.parts = max(1, int(parts or 1))
        self.on_pause = on_pause
        self.on_cancel = on_cancel
        self.on_resume = on_resume
        self.on_speed_limit_change = on_speed_limit_change
        self.on_autoclose_change = on_autoclose_change
        self.on_close = on_close
        self.resume_supported = resume_supported
        self.preview_demo = bool(preview_demo)
        self.notice_text: Optional[str] = initial_notice
        self._raw_notice_text: Optional[str] = initial_notice

        self.filename = os.path.basename(output_path) or "download.bin"
        folder_raw = os.path.dirname(output_path) or output_path
        self.folder_display = folder_raw.rstrip("\\/") if len(folder_raw) > 3 else folder_raw
        self.show_details = True
        self.start_time = time.time()
        self.active_tab = 1
        self._expanded_h: int = 670
        self._collapsed_h: int = 406

        init_bps = max(0, int(initial_speed_limit_bps or 0))
        self.speed_limit_enabled_var = tk.BooleanVar(master=self.parent, value=(init_bps > 0))
        self.speed_limit_val_var = tk.StringVar(master=self.parent, value=str(max(1, init_bps // 1024)) if init_bps > 0 else "512")
        if initial_autoclose is None:
            try:
                from jpd_gui.settings import settings as _global_settings
                init_ac = bool(_global_settings.get_autoclose_progress())
            except Exception:
                init_ac = False
        else:
            init_ac = bool(initial_autoclose)
        self.cb_auto_close_var = tk.BooleanVar(master=self.parent, value=init_ac)
        self._autoclose_user_overridden: bool = False
        self._closed: bool = False
        low_u = str(self.url or "").lower()
        low_path = low_u.split("?", 1)[0]
        url_is_stream = (
            low_u.startswith("ytdlp:")
            or low_path.endswith(".m3u8")
            or any(d in low_u for d in ("youtube.com", "youtu.be", "tiktok.com", "vimeo.com"))
        )
        self.is_stream_hd: bool = bool(is_stream) or url_is_stream

        self._ext_tile_photo: Optional[Any] = None
        self._state_key: str = "receiving"
        self._last_pct: Optional[int] = 38 if self.preview_demo else (0 if self.total_bytes > 0 else None)
        self._last_error_text: Optional[str] = None
        self._last_more_conns: int = 0
        self._last_progress_args: Optional[tuple[int, int, float, Optional[list[dict]]]] = None
        self._ui_cache: dict[str, Any] = {}
        self._canvas_dirty: bool = False
        self._canvas_redraw_count: int = 0
        self._pending_bar_spec: Optional[tuple[Any, ...]] = None
        self._metric_caption_lbls: list[tuple[tk.Label, str]] = []
        self._build_ui()

    def _status_pill_tokens(self, state_key: str) -> tuple[str, str, str]:
        """Returns (fill_hex, border_hex, fg_hex) calibrated to Liquid Glass modal surfaces."""
        if is_opaque_mode():
            mapping = {
                "receiving": ("#122736", "#285d74", THEME["accent_primary"]),
                "probing": ("#122736", "#285d74", THEME["accent_primary"]),
                "merging": ("#122736", "#285d74", THEME["accent_primary"]),
                "queued": ("#292014", "#6b4f21", THEME["warning"]),
                "paused": ("#292014", "#6b4f21", THEME["warning"]),
                "failed": ("#2a161c", "#6f2e3a", THEME["danger"]),
                "completed": ("#132a24", "#27624d", THEME["success"]),
                "checking": ("#292014", "#6b4f21", THEME["warning"]),
                "yes": ("#132a24", "#27624d", THEME["success"]),
                "no": ("#2a161c", "#6f2e3a", THEME["danger"]),
            }
        else:
            mapping = {
                "receiving": ("#162b37", "#2b5f74", THEME["accent_primary"]),
                "probing": ("#162b37", "#2b5f74", THEME["accent_primary"]),
                "merging": ("#162b37", "#2b5f74", THEME["accent_primary"]),
                "queued": ("#261f16", "#6a4d22", THEME["warning"]),
                "paused": ("#261f16", "#6a4d22", THEME["warning"]),
                "failed": ("#28171e", "#6c313b", THEME["danger"]),
                "completed": ("#162d2e", "#28614e", THEME["success"]),
                "checking": ("#261f16", "#6a4d22", THEME["warning"]),
                "yes": ("#162d2e", "#28614e", THEME["success"]),
                "no": ("#28171e", "#6c313b", THEME["danger"]),
            }
        return mapping.get(state_key, mapping["receiving"])

    def _build_ui(self):
        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        footer_bg = self._pal["footer"]
        fg = THEME["text_primary"]
        fg_sec = THEME["text_secondary"]
        fg_muted = THEME["text_muted"]

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self.top.configure(bg=bg)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=fg)
        bind_dark_titlebar_lifecycle(self.top)
        self._timers = ModalAfterTracker(self.top)
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        win_w = scale_px(620, scale=s)
        self._expanded_h = scale_px(672, scale=s)
        self._collapsed_h = scale_px(456, scale=s)

        if self.preview_demo:
            self.top.title(f"38% - {self.filename}")
        elif self.total_bytes > 0:
            self.top.title(f"0% - {self.filename}")
        else:
            self.top.title(f"{tr('prog_status_receiving')} - {self.filename}")
        self.top.geometry(f"{win_w}x{self._expanded_h}")
        self.top.minsize(scale_px(560, scale=s), scale_px(360, scale=s))
        self.top.resizable(True, False)
        # Standalone minimizable progress window (non-transient so native Minimize works cleanly)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)
        self._root_panel.rowconfigure(0, weight=1)

        self._body_scroller = ScrollableModalBody(self._root_panel, bg=bg, scale=s)
        self._body_scroller.grid(row=0, column=0, sticky=tk.NSEW)
        self._body_scroller.body.columnconfigure(0, weight=1)

        pad_x = scale_px(22, scale=s)
        self._body_wrap = tk.Frame(self._body_scroller.body, bg=bg, bd=0, highlightthickness=0, padx=pad_x)
        self._body_wrap.grid(row=0, column=0, sticky=tk.NSEW)
        self._body_wrap.columnconfigure(0, weight=1)
        self._body_wrap.rowconfigure(4, weight=1)

        # Fonts calibrated to mockup
        self._title_font = dialog_font(15, weight="bold", display=True, scale=s)
        self._source_font = dialog_font(12, scale=s)
        self._pct_font = dialog_font(34, weight="bold", display=True, scale=s)
        self._sub_font = dialog_font(13, scale=s)
        self._metric_lbl_font = dialog_font(11, semibold=True, scale=s)
        self._metric_val_font = dialog_font(17, weight="bold", display=True, scale=s)
        self._tab_font = dialog_font(13, semibold=True, scale=s)
        self._row_font = dialog_font(12, scale=s)
        self._hint_font = dialog_font(12, scale=s)
        self._btn_font = dialog_font(13, semibold=True, scale=s)
        self._pill_font = dialog_font(12, semibold=True, scale=s)

        # 1. File Header Row (44px ext tile + filename/source + Receiving data pill + fixed 12px notice row)
        hdr = tk.Frame(self._body_wrap, bg=bg, bd=0, highlightthickness=0)
        hdr.grid(row=0, column=0, sticky=tk.EW, pady=(scale_px(16, scale=s), scale_px(8, scale=s)))
        hdr.columnconfigure(1, weight=1)

        tile_sz = scale_px(44, scale=s)
        self._tile_label = tk.Label(hdr, bg=bg, bd=0, padx=0, pady=0)
        self._tile_label.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(14, scale=s)), sticky=tk.NW)
        try:
            from PIL import ImageTk
            tile_im = get_large_ext_tile_pil(extract_ext_label(self.filename), size=tile_sz)
            if tile_im is not None:
                self._ext_tile_photo = ImageTk.PhotoImage(tile_im, master=self.top)
                self._tile_label.config(image=self._ext_tile_photo)
        except Exception:
            pass

        self._hdr_meta = tk.Frame(hdr, bg=bg, bd=0, highlightthickness=0)
        self._hdr_meta.grid(row=0, column=1, rowspan=2, sticky=tk.EW, padx=(0, scale_px(12, scale=s)))
        self._hdr_meta.columnconfigure(0, weight=1)

        self.lbl_filename = tk.Label(
            self._hdr_meta,
            text=self.filename,
            bg=bg,
            fg=fg,
            font=self._title_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_filename.pack(fill=tk.X, pady=(scale_px(2, scale=s), 0))
        self._name_tip = Tooltip(self.lbl_filename, self.filename)

        source_str = _format_source_display(self.url)
        self.lbl_source = tk.Label(
            self._hdr_meta,
            text=source_str,
            bg=bg,
            fg=fg_muted,
            font=self._source_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_source.pack(fill=tk.X, pady=(scale_px(3, scale=s), 0))
        self._source_tip = Tooltip(self.lbl_source, self.url)
        self._hdr_meta.bind("<Configure>", lambda _e: self._fit_header_texts(), add="+")

        st_fill, st_bd, st_fg = self._status_pill_tokens("receiving")
        self.status_badge = GlassPillBadge(
            hdr,
            text=tr("prog_status_receiving"),
            fill_hex=st_fill,
            border_hex=st_bd,
            fg_hex=st_fg,
            parent_bg=bg,
            height_px=26,
            font=self._pill_font,
            padx_px=14,
            min_w_px=84,
        )
        self.status_badge.grid(row=0, column=2, rowspan=2, sticky=tk.E)
        self.lbl_status = self.status_badge

        self.notice_row = DialogNoticeRow(
            hdr,
            parent_bg=bg,
            max_lines=2,
            font_px=12,
            fg=fg_muted,
        )
        self.notice_row.grid(row=2, column=1, columnspan=2, sticky=tk.EW, pady=(scale_px(4, scale=s), 0))
        self.lbl_notice = self.notice_row.label
        if self.notice_text:
            self.notice_row.set_text(self.notice_text)

        # 2. Percentage Hero + "X of Y" + 8px Gradient Pill Progress Bar
        hero = tk.Frame(self._body_wrap, bg=bg, bd=0, highlightthickness=0)
        hero.grid(row=1, column=0, sticky=tk.EW, pady=(0, scale_px(11, scale=s)))
        hero.columnconfigure(0, weight=1)

        top_hero = tk.Frame(hero, bg=bg, bd=0, highlightthickness=0)
        top_hero.grid(row=0, column=0, sticky=tk.EW, pady=(0, scale_px(10, scale=s)))
        top_hero.columnconfigure(0, weight=1)

        pct_str = "38%" if self.preview_demo else ("0%" if self.total_bytes > 0 else "-")
        self.lbl_pct = tk.Label(
            top_hero,
            text=pct_str,
            bg=bg,
            fg=fg,
            font=self._pct_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_pct.grid(row=0, column=0, sticky=tk.SW)

        if self.preview_demo:
            dl_text = tr("prog_of_total", dl="361.3 KB", tot="950.67 KB")
        elif self.total_bytes > 0:
            dl_text = tr("prog_of_total", dl="0 B", tot=format_size_id(self.total_bytes))
        else:
            dl_text = "0 B"
        self.lbl_downloaded = tk.Label(
            top_hero,
            text=dl_text,
            bg=bg,
            fg=fg_muted,
            font=self._sub_font,
            anchor=tk.E,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_downloaded.grid(row=0, column=1, sticky=tk.SE, pady=(0, scale_px(6, scale=s)))
        self.lbl_file_size = self.lbl_downloaded

        self.progress_bar = GlassGradientProgressBar(hero, height_px=8, parent_bg=bg)
        self.progress_bar.grid(row=1, column=0, sticky=tk.EW)
        self.progress_canvas = self.progress_bar
        if self.preview_demo:
            self.progress_bar.set_progress(0.38)
        elif self.total_bytes <= 0:
            self.progress_bar.set_indeterminate(True, timers=self._timers)
        else:
            self.progress_bar.set_progress(0.0)

        # 3. Three Equal Metric Cards (SPEED | TIME LEFT | CONNECTIONS)
        metrics_row = tk.Frame(self._body_wrap, bg=bg, bd=0, highlightthickness=0)
        metrics_row.grid(row=2, column=0, sticky=tk.EW, pady=(0, scale_px(11, scale=s)))
        metrics_row.columnconfigure(0, weight=1, uniform="mcard")
        metrics_row.columnconfigure(1, minsize=scale_px(10, scale=s))
        metrics_row.columnconfigure(2, weight=1, uniform="mcard")
        metrics_row.columnconfigure(3, minsize=scale_px(10, scale=s))
        metrics_row.columnconfigure(4, weight=1, uniform="mcard")

        def _make_metric_card(col: int, caption_key: str, val_text: str) -> tk.Label:
            card = GlassCardBox(
                metrics_row,
                padx=14,
                pady=11,
                radius=12,
                parent_bg=bg,
                width=184,
                fixed_height=68,
            )
            card.grid(row=0, column=col, sticky=tk.EW)
            cbg = self._pal["card"]
            cap_lbl = tk.Label(
                card.body,
                text=tr(caption_key),
                bg=cbg,
                fg=fg_muted,
                font=self._metric_lbl_font,
                anchor=tk.W,
                padx=0,
                pady=0,
                bd=0,
            )
            cap_lbl.pack(fill=tk.X)
            self._metric_caption_lbls.append((cap_lbl, caption_key))
            val_lbl = tk.Label(
                card.body,
                text=val_text,
                bg=cbg,
                fg=fg,
                font=self._metric_val_font,
                anchor=tk.W,
                padx=0,
                pady=0,
                bd=0,
            )
            val_lbl.pack(fill=tk.X, pady=(scale_px(4, scale=s), 0))
            return val_lbl

        self.lbl_speed = _make_metric_card(0, "prog_metric_speed", "412 KB/s" if self.preview_demo else f"0 B/{tr('prog_sec_unit')}")
        self.lbl_eta = _make_metric_card(2, "prog_metric_eta", f"~{tr('eta_sec', v=2)}" if self.preview_demo else tr("prog_calculating"))
        self.lbl_connections = _make_metric_card(4, "prog_metric_conns", "32" if self.preview_demo else str(self.parts))

        # 4. Segmented Tab Bar (Status | Speed limit | When done)
        tab_bar = tk.Frame(self._body_wrap, bg=bg, bd=0, highlightthickness=0)
        tab_bar.grid(row=3, column=0, sticky=tk.EW, pady=(0, scale_px(10, scale=s)))

        self.lbl_tab1 = GlassSegmentedTabButton(tab_bar, tr("prog_pill_tab_status"), lambda: self._switch_tab(1), active=True, parent_bg=bg, font=self._tab_font)
        self.lbl_tab1.pack(side=tk.LEFT, padx=(0, scale_px(4, scale=s)))
        self.lbl_tab2 = GlassSegmentedTabButton(tab_bar, tr("prog_pill_tab_limiter"), lambda: self._switch_tab(2), active=False, parent_bg=bg, font=self._tab_font)
        self.lbl_tab2.pack(side=tk.LEFT, padx=(0, scale_px(4, scale=s)))
        self.lbl_tab3 = GlassSegmentedTabButton(tab_bar, tr("prog_pill_tab_options"), lambda: self._switch_tab(3), active=False, parent_bg=bg, font=self._tab_font)
        self.lbl_tab3.pack(side=tk.LEFT)
        self._tab_buttons = {1: self.lbl_tab1, 2: self.lbl_tab2, 3: self.lbl_tab3}
        for _tnum, _tbtn in self._tab_buttons.items():
            _tbtn.bind("<Left>", lambda _e, n=_tnum: self._step_tab(n, -1), add="+")
            _tbtn.bind("<Right>", lambda _e, n=_tnum: self._step_tab(n, 1), add="+")

        # 5. Tab Stack Container (Tab 1 Status, Tab 2 Speed limit, Tab 3 When done)
        self.tab_container = tk.Frame(self._body_wrap, bg=bg, bd=0, highlightthickness=0)
        self.tab_container.grid(row=4, column=0, sticky=tk.NSEW)
        self.tab_container.columnconfigure(0, weight=1)
        self.tab_container.rowconfigure(0, weight=1)

        # --- Tab 1: Resume Supported + Connections Header + Virtualized Table ---
        self.tab1_frame = tk.Frame(self.tab_container, bg=bg, bd=0, highlightthickness=0)
        self.tab1_frame.columnconfigure(0, weight=1)
        self.tab1_frame.pack(fill=tk.BOTH, expand=True)

        # Row 5a: Resume supported + Pill Badge (Yes / No / Checking)
        resume_row = tk.Frame(self.tab1_frame, bg=bg, bd=0, highlightthickness=0)
        resume_row.grid(row=0, column=0, sticky=tk.EW, pady=(0, scale_px(11, scale=s)))
        resume_row.columnconfigure(0, weight=1)

        self.lbl_resume_label = tk.Label(
            resume_row,
            text=tr("prog_resume_label"),
            bg=bg,
            fg=fg_sec,
            font=self._sub_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_resume_label.grid(row=0, column=0, sticky=tk.W)

        if self.preview_demo or self.resume_supported is True:
            res_state, res_txt = "yes", tr("prog_yes")
        elif self.resume_supported is False:
            res_state, res_txt = "no", tr("prog_no")
        else:
            res_state, res_txt = "checking", tr("prog_resume_checking")
        r_fill, r_bd, r_fg = self._status_pill_tokens(res_state)
        self.resume_badge = GlassPillBadge(
            resume_row,
            text=res_txt,
            fill_hex=r_fill,
            border_hex=r_bd,
            fg_hex=r_fg,
            parent_bg=bg,
            height_px=26,
            font=self._pill_font,
            padx_px=12,
            min_w_px=43,
        )
        self.resume_badge.grid(row=0, column=1, sticky=tk.E)

        # Row 5b: Connections header + Hide details chevron
        conn_hdr = tk.Frame(self.tab1_frame, bg=bg, bd=0, highlightthickness=0)
        conn_hdr.grid(row=1, column=0, sticky=tk.EW, pady=(0, scale_px(8, scale=s)))
        conn_hdr.columnconfigure(0, weight=1)

        self.lbl_connections_heading = tk.Label(
            conn_hdr,
            text=tr("prog_connections_heading"),
            bg=bg,
            fg=fg,
            font=self._tab_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_connections_heading.grid(row=0, column=0, sticky=tk.W)

        self.btn_toggle = create_modern_button(
            conn_hdr,
            tr("prog_toggle_hide"),
            self._toggle_details,
            kind="ghost",
            height=scale_px(24, scale=s),
            padx=scale_px(6, scale=s),
            pady=0,
            radius=scale_px(7, scale=s),
            icon="chevron_up",
            icon_side="right",
            icon_size=scale_px(10, scale=s),
            font=self._pill_font,
            fg_color=fg_sec,
            specular=False,
        )
        self.btn_toggle.grid(row=0, column=1, sticky=tk.E)

        # Row 5c: Virtualized Table + Scroll Hint
        self.detail_frame = tk.Frame(self.tab1_frame, bg=bg, bd=0, highlightthickness=0)
        self.detail_frame.grid(row=2, column=0, sticky=tk.NSEW, pady=(0, scale_px(10, scale=s)))
        self.detail_frame.columnconfigure(0, weight=1)

        self.conn_table = ConnectionTableViewport(
            self.detail_frame,
            headers=(tr("prog_tbl_name"), tr("prog_tbl_progress"), tr("prog_tbl_size"), tr("prog_tbl_status")),
            parent_bg=bg,
            on_scroll_change=self._on_table_scroll_hint,
        )
        self.conn_table.grid(row=0, column=0, sticky=tk.EW)

        self.lbl_more_conns = tk.Label(
            self.detail_frame,
            text="",
            bg=bg,
            fg=fg_muted,
            font=self._hint_font,
            anchor=tk.W,
            padx=scale_px(4, scale=s),
            pady=0,
            bd=0,
        )
        self.lbl_more_conns.grid(row=1, column=0, sticky=tk.W, pady=(scale_px(6, scale=s), 0))

        # Populate initial rows (mockup sample when preview_demo=True; live count otherwise)
        self._seed_initial_rows()

        # Lightweight compatibility seg_canvas (unmapped; persistent items updated via .coords only)
        self.seg_canvas = tk.Canvas(self._body_wrap, width=1, height=1, bg=bg, highlightthickness=0, bd=0)
        self.seg_bg_rects = []
        self.seg_fill_rects = []
        self.seg_dividers = []
        for i in range(self.parts):
            self.seg_bg_rects.append(self.seg_canvas.create_rectangle(0, 0, 1, 1, fill=self._pal["card"], outline=""))
            self.seg_fill_rects.append(self.seg_canvas.create_rectangle(0, 0, 1, 1, fill=THEME["accent_primary"], outline=""))
            if i > 0:
                self.seg_dividers.append(self.seg_canvas.create_line(0, 0, 0, 1, fill=self._pal["border"], width=1))

        # --- Transition Tab 2 & Tab 3 (c3 will redesign these with Glass components) ---
        cbg = self._pal["card"]
        self.tab2_frame = tk.Frame(self.tab_container, bg=bg, bd=0, highlightthickness=0)
        t2_card = GlassCardBox(self.tab2_frame, padx=16, pady=14, radius=12, parent_bg=bg)
        t2_card.pack(fill=tk.X, pady=(0, scale_px(12, scale=s)))
        self.chk_speed_limit = GlassCheckBox(
            t2_card.body,
            text=tr("prog_limiter_enable"),
            variable=self.speed_limit_enabled_var,
            command=self._apply_speed_limit,
            parent_bg=cbg,
            font=self._btn_font,
        )
        self.chk_speed_limit.pack(anchor=tk.W, pady=(0, scale_px(10, scale=s)))
        rate_box = tk.Frame(t2_card.body, bg=cbg)
        rate_box.pack(fill=tk.X, pady=(0, scale_px(8, scale=s)))
        self.lbl_speed_limit_max = tk.Label(rate_box, text=tr("prog_limiter_max"), bg=cbg, fg=fg_sec, font=self._row_font)
        self.lbl_speed_limit_max.pack(side=tk.LEFT, padx=(0, 8))
        self._speed_limit_box = GlassInputBox(
            rate_box,
            textvariable=self.speed_limit_val_var,
            width=108,
            height=32,
            radius=8,
            font=self._btn_font,
            parent_bg=cbg,
        )
        self._speed_limit_box.pack(side=tk.LEFT, padx=(0, 6))
        self.entry_speed_limit = self._speed_limit_box.entry
        self.entry_speed_limit.bind("<KeyRelease>", lambda _e: self._apply_speed_limit(commit=False), add="+")
        self.entry_speed_limit.bind("<FocusOut>", lambda _e: self._apply_speed_limit(commit=True), add="+")
        self.entry_speed_limit.bind("<Return>", lambda _e: self._apply_speed_limit(commit=True), add="+")
        self.lbl_speed_limit_unit = tk.Label(rate_box, text=tr("prog_unit_kbs"), bg=cbg, fg=fg, font=self._row_font)
        self.lbl_speed_limit_unit.pack(side=tk.LEFT)
        presets_row = tk.Frame(t2_card.body, bg=cbg)
        presets_row.pack(fill=tk.X, pady=(scale_px(4, scale=s), 0))
        for preset_kb, label_text in [(256, "256 KB/s"), (512, "512 KB/s"), (1024, "1 MB/s"), (2048, "2 MB/s")]:
            create_modern_button(presets_row, label_text, lambda kb=preset_kb: self._set_speed_preset(kb), kind="secondary", padx=8, pady=2, radius=6, specular=False).pack(side=tk.LEFT, padx=(0, 6))
        init_status_txt = (
            tr("prog_limiter_status_on", rate=max(1, int(self.speed_limit_val_var.get() or 512)))
            if self.speed_limit_enabled_var.get()
            else tr("prog_limiter_status_off")
        )
        init_status_fg = THEME["success"] if self.speed_limit_enabled_var.get() else fg_muted
        self.lbl_speed_limit_status = tk.Label(self.tab2_frame, text=init_status_txt, bg=bg, fg=init_status_fg, font=self._hint_font)
        self.lbl_speed_limit_status.pack(anchor=tk.W, pady=(4, 0))
        self.lbl_speed_limit_note = tk.Label(
            self.tab2_frame,
            text=tr("prog_limiter_resume_note") if self.is_stream_hd else "",
            bg=bg,
            fg=fg_muted,
            font=self._hint_font,
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(550, scale=s),
        )
        if self.is_stream_hd:
            self.lbl_speed_limit_note.pack(anchor=tk.W, pady=(scale_px(4, scale=s), 0))

        self.tab3_frame = tk.Frame(self.tab_container, bg=bg, bd=0, highlightthickness=0)
        t3_card = GlassCardBox(self.tab3_frame, padx=16, pady=14, radius=12, parent_bg=bg)
        t3_card.pack(fill=tk.X)
        self.lbl_auto_actions = tk.Label(t3_card.body, text=tr("prog_auto_actions"), bg=cbg, fg=fg, font=self._btn_font)
        self.lbl_auto_actions.pack(anchor=tk.W, pady=(0, scale_px(8, scale=s)))
        self.chk_auto_close = GlassCheckBox(
            t3_card.body,
            text=tr("prog_auto_close"),
            variable=self.cb_auto_close_var,
            command=self._on_autoclose_toggle,
            parent_bg=cbg,
            font=self._row_font,
        )
        self.chk_auto_close.pack(anchor=tk.W, pady=3)

        # 6. Hairline Divider + Footer Bar (Saving to <folder> + Pause | Cancel)
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)

        self.btn_frame = tk.Frame(self._root_panel, bg=footer_bg, padx=pad_x, pady=scale_px(14, scale=s), bd=0, highlightthickness=0)
        self.btn_frame.grid(row=2, column=0, sticky=tk.EW)
        self.btn_frame.columnconfigure(0, weight=1)

        self.lbl_saving_to = tk.Label(
            self.btn_frame,
            text=tr("prog_saving_to", folder=self.folder_display),
            bg=footer_bg,
            fg=fg_muted,
            font=self._hint_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_saving_to.grid(row=0, column=0, sticky=tk.W, padx=(0, scale_px(12, scale=s)))
        self._saving_tip = Tooltip(self.lbl_saving_to, self.folder_display)

        right_btns = tk.Frame(self.btn_frame, bg=footer_bg, bd=0, highlightthickness=0)
        right_btns.grid(row=0, column=1, sticky=tk.E)

        btn_h = scale_px(34, scale=s)
        btn_r = scale_px(10, scale=s)
        btn_padx = scale_px(18, scale=s)
        self.btn_pause = create_modern_button(
            right_btns,
            tr("prog_pause"),
            self._on_pause_click,
            kind="secondary",
            height=btn_h,
            padx=btn_padx,
            pady=0,
            radius=btn_r,
            icon="pause",
            icon_size=scale_px(12, scale=s),
            font=self._btn_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_pause.pack(side=tk.LEFT, padx=(0, scale_px(10, scale=s)))

        self.btn_cancel = create_modern_button(
            right_btns,
            tr("prog_cancel"),
            self._on_cancel_click,
            kind="secondary",
            height=btn_h,
            padx=scale_px(17, scale=s),
            pady=0,
            radius=btn_r,
            font=self._btn_font,
            fg_color=THEME["danger"],
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=(255, 122, 134, 34),
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_cancel.pack(side=tk.LEFT)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=None,
            on_escape=self.close,
        )

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent or self.top, margin_x=12, margin_y=12)
        target_w = min(win_w, max_w)
        self._compact_by_workarea = False
        if self._expanded_h <= max_h:
            target_h = self._expanded_h
        else:
            # Auto-compact on shorter work areas (e.g. 1366x768 @ 125/150% DPI):
            # hide connections table by default so footer (Pause/Cancel) stays 100% visible.
            self._compact_by_workarea = True
            self.detail_frame.grid_remove()
            self.btn_toggle.config(text=tr("prog_toggle_show"), icon="chevron_down")
            self.show_details = False
            self.top.update_idletasks()
            footer_h = self.btn_frame.winfo_reqheight() + 1
            compact_req_h = max(self._collapsed_h, self._body_scroller.content_reqheight() + footer_h + scale_px(8, scale=s))
            target_h = min(compact_req_h, max_h)
        self.top.minsize(min(scale_px(560, scale=s), target_w), min(scale_px(360, scale=s), target_h))
        center_modal_on_parent(self.top, self.parent, width=target_w, height=target_h)
        configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
        self.top.deiconify()
        self.top.update_idletasks()
        configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
        self._body_scroller._sync_scroll_state()
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=fg)
        self._fit_header_texts()
        self.top.lift()
        set_programmatic_focus(self.top, self.btn_pause)
        for ev_name in ("<Map>", "<Activate>", "<FocusIn>", "<Expose>", "<Visibility>", "<Enter>", "<Button-1>"):
            self.top.bind(ev_name, self._on_visibility_restore, add="+")

    def bring_to_front(self) -> None:
        """Restores (if minimized/withdrawn), lifts, focuses, and immediately flushes any deferred canvas updates."""
        try:
            if not self.top.winfo_exists():
                return
            if self.top.state() in ("iconic", "withdrawn"):
                self.top.deiconify()
            self.top.lift()
            try:
                self.top.focus_force()
            except Exception:
                self.top.focus_set()
            if self._canvas_dirty:
                self._flush_deferred_canvas()
        except Exception:
            pass

    def _set_cached_label(self, key: str, widget: tk.Widget, text: str) -> None:
        if self._ui_cache.get(key) != text:
            self._ui_cache[key] = text
            widget.config(text=text)

    def _on_visibility_restore(self, event=None):
        if not self._canvas_dirty:
            return
        if not is_window_effectively_visible(self.top):
            # When restoring from minimized (`<Map>` / `<Activate>` / `<FocusIn>`), Win32 DWM
            # visibility state can finalize one idle frame later — retry immediately on idle
            # so updated values appear without waiting for the next periodic timer tick.
            ev_type = str(getattr(event, "type", "") or "")
            if ev_type in ("Map", "Activate", "FocusIn", "19", "9", "36"):
                if not getattr(self, "_vis_restore_retry_pending", False):
                    self._vis_restore_retry_pending = True
                    def _retry_restore():
                        self._vis_restore_retry_pending = False
                        if self._canvas_dirty and is_window_effectively_visible(self.top):
                            self._flush_deferred_canvas()
                    try:
                        self.top.after_idle(_retry_restore)
                    except Exception:
                        self._vis_restore_retry_pending = False
            return
        self._flush_deferred_canvas()

    def _flush_deferred_canvas(self):
        if not self._canvas_dirty:
            return
        try:
            if not self.top.winfo_exists():
                return
            self._canvas_dirty = False
            spec = self._pending_bar_spec
            self._pending_bar_spec = None
            if spec is not None:
                kind = spec[0]
                if kind == "det":
                    if len(spec) >= 4:
                        self.progress_bar.set_progress(spec[1], fill_start=spec[2], fill_end=spec[3])
                    else:
                        self.progress_bar.set_progress(spec[1])
                elif kind == "ind":
                    self.progress_bar.set_indeterminate(True, timers=self._timers)
            if self.show_details and self.active_tab == 1:
                self.conn_table._render_visible()
                self.conn_table._sync_scrollbar(show_thumb=False)
            self._canvas_redraw_count += 1
        except Exception:
            pass

    def _fit_header_texts(self):
        try:
            avail = self._hdr_meta.winfo_width()
            if avail <= 40:
                avail = scale_px(360, scale=self._scale)
            self.lbl_filename.config(text=middle_ellipsis(self.filename, avail, self._title_font, widget=self.top))
            self.lbl_source.config(text=middle_ellipsis(_format_source_display(self.url), avail, self._source_font, widget=self.top))
            f_avail = self.btn_frame.winfo_width() - scale_px(240, scale=self._scale)
            if f_avail >= 90:
                prefix = tr("prog_saving_to", folder="")
                self.lbl_saving_to.config(text=prefix + middle_ellipsis(self.folder_display, max(60, f_avail - 75), self._hint_font, widget=self.top))
            if hasattr(self, "notice_row") and self.notice_row is not None:
                self.notice_row._reflow()
        except Exception:
            pass

    def _seed_initial_rows(self):
        if self.preview_demo:
            rows = [
                {"name": tr("prog_row_name", idx=1), "ratio": 1.0, "size_text": "29.7 KB", "status_text": tr("prog_row_done"), "bar_color": THEME["success"], "status_color": THEME["success"]},
                {"name": tr("prog_row_name", idx=2), "ratio": 1.0, "size_text": "29.7 KB", "status_text": tr("prog_row_done"), "bar_color": THEME["success"], "status_color": THEME["success"]},
                {"name": tr("prog_row_name", idx=3), "ratio": 0.64, "size_text": "19.0 KB", "status_text": tr("prog_row_receiving"), "bar_color": THEME["accent_primary"], "status_color": THEME["accent_primary"]},
                {"name": tr("prog_row_name", idx=4), "ratio": 0.38, "size_text": "11.3 KB", "status_text": tr("prog_row_receiving"), "bar_color": THEME["accent_primary"], "status_color": THEME["accent_primary"]},
                {"name": tr("prog_row_name", idx=5), "ratio": 0.12, "size_text": "3.6 KB", "status_text": tr("prog_row_receiving"), "bar_color": THEME["accent_primary"], "status_color": THEME["accent_primary"]},
            ]
            for i in range(6, 33):
                rows.append({"name": tr("prog_row_name", idx=i), "ratio": 0.0, "size_text": "0 B", "status_text": tr("prog_row_waiting"), "bar_color": THEME["accent_primary"], "status_color": THEME["text_muted"]})
            self.conn_table.set_rows(rows, reset_scroll=True)
            return

        rows = []
        for i in range(1, self.parts + 1):
            rows.append({
                "name": tr("prog_row_name", idx=i),
                "ratio": 0.0,
                "size_text": "0 B",
                "status_text": tr("prog_row_waiting"),
                "bar_color": THEME["accent_primary"],
                "status_color": THEME["text_muted"],
            })
        self.conn_table.set_rows(rows, reset_scroll=True)

    def _on_table_scroll_hint(self, _offset: int, more_below: int):
        self._last_more_conns = int(more_below or 0)
        if not hasattr(self, "lbl_more_conns"):
            return
        if more_below > 0:
            self.lbl_more_conns.config(text=tr("prog_more_conns", count=more_below))
            self.lbl_more_conns.grid()
        else:
            self.lbl_more_conns.config(text="")
            self.lbl_more_conns.grid_remove()

    def _toggle_details(self):
        s = self._scale
        max_w, max_h = max_client_size_for_work_area(self.top, margin_x=12, margin_y=12)
        win_w = min(max(scale_px(620, scale=s), self.top.winfo_width()), max_w)
        if self.show_details:
            self.detail_frame.grid_remove()
            self.btn_toggle.config(text=tr("prog_toggle_show"), icon="chevron_down")
            self.show_details = False
            self.top.update_idletasks()
            footer_h = self.btn_frame.winfo_reqheight() + 1
            body_h = self._body_scroller.content_reqheight() if hasattr(self, "_body_scroller") else self._root_panel.winfo_reqheight()
            req_h = max(self._collapsed_h, body_h + footer_h + scale_px(8, scale=s))
            target_h = min(req_h, max_h)
        else:
            self.detail_frame.grid()
            self.btn_toggle.config(text=tr("prog_toggle_hide"), icon="chevron_up")
            self.show_details = True
            target_h = min(self._expanded_h, max_h)
        work_x, work_y, work_w, work_h = get_monitor_work_area(self.top)
        nc_w, nc_h = get_window_frame_chrome(self.top)
        cur_x = self.top.winfo_x()
        cur_y = self.top.winfo_y()
        clamped_x = max(work_x + 4, min(cur_x, max(work_x + 4, work_x + work_w - (win_w + nc_w) - 4)))
        clamped_y = max(work_y + 4, min(cur_y, max(work_y + 4, work_y + work_h - (target_h + nc_h) - 4)))
        self.top.geometry(f"{win_w}x{target_h}+{clamped_x}+{clamped_y}")
        if hasattr(self, "_body_scroller"):
            self.top.update_idletasks()
            self._body_scroller._sync_scroll_state()
        if self.show_details and self._canvas_dirty:
            self._flush_deferred_canvas()

    def _step_tab(self, cur_num: int, delta: int):
        order = (1, 2, 3)
        if cur_num not in order:
            return "break"
        try:
            mark_focus_visible(self.top, True)
        except Exception:
            pass
        nxt = order[(order.index(cur_num) + delta) % len(order)]
        self._switch_tab(nxt)
        tbtn = getattr(self, "_tab_buttons", {}).get(nxt)
        if tbtn is not None:
            try:
                tbtn.focus_set()
                mark_focus_visible(self.top, True, refresh_widget=tbtn)
            except Exception:
                pass
        return "break"

    def _switch_tab(self, tab_num: int):
        # Preserve exact window dimensions across tab switches (zero vertical jump)
        cur_w = self.top.winfo_width()
        cur_h = self.top.winfo_height()
        cur_x = self.top.winfo_x()
        cur_y = self.top.winfo_y()

        self.active_tab = tab_num
        self.tab1_frame.pack_forget()
        self.tab2_frame.pack_forget()
        self.tab3_frame.pack_forget()

        self.lbl_tab1.set_active(tab_num == 1)
        self.lbl_tab2.set_active(tab_num == 2)
        self.lbl_tab3.set_active(tab_num == 3)

        if tab_num == 1:
            self.tab1_frame.pack(fill=tk.BOTH, expand=True)
            if self._canvas_dirty:
                self._flush_deferred_canvas()
        elif tab_num == 2:
            self.tab2_frame.pack(fill=tk.BOTH, expand=True)
        elif tab_num == 3:
            self.tab3_frame.pack(fill=tk.BOTH, expand=True)

        try:
            if cur_w > 100 and cur_h > 100:
                self.top.geometry(f"{cur_w}x{cur_h}+{cur_x}+{cur_y}")
            if hasattr(self, "_body_scroller"):
                self._body_scroller.canvas.yview_moveto(0.0)
                self.top.update_idletasks()
                self._body_scroller._sync_scroll_state()
        except Exception:
            pass

    def _on_autoclose_toggle(self):
        self._autoclose_user_overridden = True
        if self.on_autoclose_change:
            try:
                self.on_autoclose_change(bool(self.cb_auto_close_var.get()))
            except Exception:
                pass

    def should_autoclose(self, default_setting: bool) -> bool:
        """Returns whether this progress dialog should auto-close on 100% completion.
        Respects per-dialog Tab 3 checkbox when user explicitly toggled it, otherwise follows Settings."""
        if self._autoclose_user_overridden:
            return bool(self.cb_auto_close_var.get())
        return bool(default_setting)

    def sync_autoclose_setting(self, val: bool) -> None:
        """Syncs Tab 3 checkbox with global Settings unless user explicitly overrode it in this dialog."""
        if not self._autoclose_user_overridden:
            try:
                self.cb_auto_close_var.set(bool(val))
            except Exception:
                pass

    def _set_speed_preset(self, kbps: int):
        self.speed_limit_enabled_var.set(True)
        self.speed_limit_val_var.set(str(kbps))
        self._apply_speed_limit(commit=True)

    def _apply_speed_limit(self, commit: bool = True):
        if not self.speed_limit_enabled_var.get():
            limit_bps = 0
            if hasattr(self, "lbl_speed_limit_status"):
                self.lbl_speed_limit_status.config(text=tr("prog_limiter_status_off"), fg=THEME["text_muted"])
        else:
            raw_txt = self.speed_limit_val_var.get().strip()
            if not raw_txt and not commit:
                return
            try:
                kbps = int(raw_txt)
                if kbps < 1:
                    if not commit:
                        return
                    kbps = 1
                    self.speed_limit_val_var.set("1")
                limit_bps = max(1024, kbps * 1024)
            except Exception:
                if not commit:
                    return
                limit_bps = 512 * 1024
                self.speed_limit_val_var.set("512")
            if hasattr(self, "lbl_speed_limit_status"):
                self.lbl_speed_limit_status.config(text=tr("prog_limiter_status_on", rate=limit_bps // 1024), fg=THEME["success"])
        if self.on_speed_limit_change:
            self.on_speed_limit_change(limit_bps)

    def _update_window_title(self):
        """Updates the native window title to reflect live percentage or active semantic state."""
        try:
            if not self.top.winfo_exists():
                return
            if self.preview_demo:
                new_title = f"38% - {self.filename}"
            else:
                st = getattr(self, "_state_key", "receiving")
                if st == "paused":
                    new_title = f"{tr('prog_status_paused')} - {self.filename}"
                elif st == "failed":
                    new_title = f"{tr('prog_status_failed')} - {self.filename}"
                elif st == "queued":
                    new_title = f"{tr('prog_status_queued')} - {self.filename}"
                elif st == "probing":
                    new_title = f"{tr('prog_status_probing')} - {self.filename}"
                elif st == "merging":
                    new_title = f"{tr('prog_status_merging')} - {self.filename}"
                elif st == "completed":
                    new_title = f"100% - {self.filename}"
                elif self._last_pct is not None:
                    new_title = f"{self._last_pct}% - {self.filename}"
                else:
                    new_title = f"{tr('prog_status_receiving')} - {self.filename}"
            if self._ui_cache.get("title") != new_title:
                self._ui_cache["title"] = new_title
                self.top.title(new_title)
        except Exception:
            pass

    def _recolor_table_rows_for_state(self, state_key: str):
        """Updates status badges of non-completed connection rows in place without rebuilding widgets."""
        if not hasattr(self, "conn_table") or not self.conn_table._rows:
            return
        done_labels = {tr("prog_row_done"), "Done", "Selesai"}
        updated = []
        for row in self.conn_table._rows:
            r = dict(row)
            if r.get("status_text") not in done_labels:
                if state_key == "paused":
                    r["status_text"] = tr("prog_row_paused")
                    r["status_color"] = THEME["warning"]
                    r["bar_color"] = THEME["warning"]
                elif state_key == "failed":
                    r["status_text"] = tr("prog_row_failed")
                    r["status_color"] = THEME["danger"]
                    r["bar_color"] = THEME["danger"]
                elif state_key == "merging":
                    r["status_text"] = tr("prog_row_merging")
                    r["status_color"] = THEME["accent_primary"]
                    r["bar_color"] = THEME["accent_primary"]
            updated.append(r)
        self.conn_table.set_rows(updated)

    def set_status_state(self, state_key: str, error_text: Optional[str] = None):
        """Updates status pill, progress bar state/color, metric readouts, Pause/Resume/Retry button, and window title."""
        valid_states = ("receiving", "probing", "queued", "paused", "failed", "merging", "completed")
        prev_state = getattr(self, "_state_key", "receiving")
        self._state_key = state_key if state_key in valid_states else "receiving"
        p_fill, p_bd, p_fg = self._status_pill_tokens(self._state_key)
        status_key_map = {
            "receiving": "prog_status_receiving",
            "probing": "prog_status_probing",
            "queued": "prog_status_queued",
            "paused": "prog_status_paused",
            "failed": "prog_status_failed",
            "merging": "prog_status_merging",
            "completed": "prog_status_completed",
        }
        txt = tr(status_key_map[self._state_key])
        if hasattr(self, "status_badge"):
            self.status_badge.config(text=txt, fill=p_fill, border=p_bd, fg=p_fg)

        # Keep notice row color neutral except on failed error notices
        if hasattr(self, "notice_row") and getattr(self.notice_row, "label", None) is not None:
            try:
                self.notice_row.label.config(fg=THEME["danger"] if self._state_key == "failed" else THEME["text_muted"])
            except Exception:
                pass

        if self._state_key == "paused":
            self.progress_bar.set_progress(
                self.progress_bar.fraction,
                fill_start=THEME["warning"],
                fill_end=THEME["warning"],
            )
            self._set_cached_label("speed", self.lbl_speed, "-")
            self._set_cached_label("eta", self.lbl_eta, tr("prog_status_paused"))
            self.btn_pause.config(text=tr("prog_resume"), icon="resume")
            self._recolor_table_rows_for_state("paused")
        elif self._state_key == "failed":
            if error_text is not None:
                from jpd_core.error_messages import contains_sensitive_or_raw_details, format_user_error

                self._last_error_text = (
                    format_user_error(error_text, lang="en")
                    if contains_sensitive_or_raw_details(error_text)
                    else str(error_text)
                )
            self.progress_bar.set_progress(
                self.progress_bar.fraction,
                fill_start=THEME["danger"],
                fill_end=THEME["danger"],
            )
            self._set_cached_label("speed", self.lbl_speed, "-")
            self._set_cached_label("eta", self.lbl_eta, "-")
            self.btn_pause.config(text=tr("prog_retry"), icon="resume")
            if self._last_error_text:
                from jpd_core.error_messages import classify_user_error, format_user_error

                cur_lang = settings.get_language() or "id"
                raw_e = str(self._last_error_text)
                disp_err = (
                    format_user_error(raw_e, lang=cur_lang)
                    if classify_user_error(raw_e) is not None
                    else raw_e
                )
                short_err = " ".join(disp_err.split())
                if len(short_err) > 160:
                    short_err = short_err[:157].rstrip() + "..."
                self.set_notice(short_err, raw_message=raw_e)
            self._recolor_table_rows_for_state("failed")
        elif self._state_key == "queued":
            self.progress_bar.set_progress(self.progress_bar.fraction)
            self._set_cached_label("speed", self.lbl_speed, "-")
            self._set_cached_label("eta", self.lbl_eta, tr("prog_status_queued"))
            self.btn_pause.config(text=tr("prog_pause"), icon="pause")
        elif self._state_key == "probing":
            if self.total_bytes <= 0 and not self.preview_demo:
                self._last_pct = None
                self._set_cached_label("pct", self.lbl_pct, "-")
            self._set_cached_label("speed", self.lbl_speed, "-")
            self._set_cached_label("eta", self.lbl_eta, tr("prog_calculating"))
            self.progress_bar.set_indeterminate(True, timers=self._timers)
            self.btn_pause.config(text=tr("prog_pause"), icon="pause")
        elif self._state_key == "merging":
            self._set_cached_label("speed", self.lbl_speed, "-")
            self._set_cached_label("eta", self.lbl_eta, tr("prog_status_merging"))
            self.progress_bar.set_indeterminate(True, timers=self._timers)
            self.btn_pause.config(text=tr("prog_pause"), icon="pause")
            self._recolor_table_rows_for_state("merging")
        elif self._state_key == "completed":
            self._last_pct = 100
            self._set_cached_label("pct", self.lbl_pct, "100%")
            if is_window_effectively_visible(self.top):
                self.progress_bar.set_progress(1.0, fill_start=THEME["success"], fill_end=THEME["success"])
                self._pending_bar_spec = None
            else:
                self._pending_bar_spec = ("det", 1.0, THEME["success"], THEME["success"])
                self._canvas_dirty = True
            self._set_cached_label("speed", self.lbl_speed, "-")
            self._set_cached_label("eta", self.lbl_eta, tr("prog_status_completed"))
            self.btn_pause.config(text=tr("prog_pause"), icon="pause")
        else:
            # receiving
            self.btn_pause.config(text=tr("prog_pause"), icon="pause")
            if prev_state == "failed" and self._last_error_text and self._raw_notice_text == self._last_error_text:
                self._last_error_text = None
                self.set_notice(None)
            if self.progress_bar.fill_start in (THEME["warning"], THEME["danger"]):
                self.progress_bar.set_progress(self.progress_bar.fraction)

        self._update_window_title()

    def set_paused(self, notice: Optional[str] = None):
        """Transitions the dialog cleanly into Paused state."""
        self.set_status_state("paused")
        if notice is not None:
            self.set_notice(notice)

    def set_failed(self, error_text: Optional[str] = None):
        """Transitions the dialog cleanly into Failed state with red bar, Retry action, and notice error."""
        self.set_status_state("failed", error_text=error_text)

    def set_queued(self, notice: Optional[str] = None):
        """Transitions the dialog cleanly into Queued / waiting-for-slot state."""
        self.set_status_state("queued")
        if notice is not None:
            self.set_notice(notice, raw_message="Waiting for a free slot" if "slot" in notice.lower() else notice)

    def set_probing(self):
        """Transitions the dialog cleanly into initial metadata probing state ('Calculating...' + indeterminate bar)."""
        self.set_status_state("probing")

    def set_merging(self, notice: Optional[str] = None):
        """Transitions the dialog cleanly into Stream HD merging state (pause guarded)."""
        self.set_status_state("merging")
        if notice is not None:
            self.set_notice(notice)

    def set_complete(self, total_bytes: Optional[int] = None, *, auto_close: bool = False):
        """Transitions the dialog into Completed state and optionally closes it."""
        if total_bytes is not None and int(total_bytes) > 0:
            tb = int(total_bytes)
            self.total_bytes = tb
            try:
                sz = format_size_id(tb)
                self.lbl_downloaded.config(text=tr("prog_of_total", dl=sz, tot=sz))
            except Exception:
                pass
        self.set_status_state("completed")
        if auto_close:
            self.close()

    def set_resume_supported(self, supported: Optional[bool]):
        """Updates internal resume-support capability state and existing badge (no layout changes)."""
        self.resume_supported = supported if isinstance(supported, bool) else None
        if self.resume_supported is True:
            res_state, res_txt = "yes", tr("prog_yes")
        elif self.resume_supported is False:
            res_state, res_txt = "no", tr("prog_no")
        else:
            res_state, res_txt = "checking", tr("prog_resume_checking")
        if hasattr(self, "resume_badge") and self.resume_badge is not None:
            r_fill, r_bd, r_fg = self._status_pill_tokens(res_state)
            try:
                self.resume_badge.config(text=res_txt, fill=r_fill, border=r_bd, fg=r_fg)
            except Exception:
                pass

    def set_notice(self, message: Optional[str], raw_message: Optional[str] = None):
        """Updates the visible metadata notice row without changing dialog height, and notifies listeners."""
        self.notice_text = message
        if raw_message is not None or message is None:
            self._raw_notice_text = raw_message if raw_message is not None else None
        elif self._raw_notice_text is None:
            self._raw_notice_text = message
        if hasattr(self, "notice_row") and self.notice_row is not None:
            try:
                self.notice_row.set_text(message)
            except Exception:
                pass
        cb = getattr(self, "on_notice_changed", None)
        if cb is not None:
            try:
                cb(message)
            except Exception:
                pass

    def _on_pause_click(self):
        if self._state_key == "merging":
            # Never flip UI to paused while final merge is in flight; trigger honest notice callback
            if self.on_pause:
                self.on_pause(self.task_id)
            return
        if self._state_key in ("paused", "failed"):
            if self._state_key == "failed":
                self._last_error_text = None
                self.set_notice(None)
            if hasattr(self, "on_resume") and self.on_resume:
                self.on_resume(self.task_id)
            if self._state_key in ("paused", "failed"):
                self.set_status_state("receiving")
        else:
            if self.on_pause:
                self.on_pause(self.task_id)
            if self._state_key != "merging":
                self.set_paused()

    def _on_cancel_click(self):
        if self.on_cancel:
            res = self.on_cancel(self.task_id)
            if res is False:
                return
        self.close()

    def update_progress(
        self,
        bytes_downloaded: int,
        total_bytes: int,
        speed_bps: float,
        part_progress: Optional[list[dict]] = None,
    ):
        try:
            if not self.top.winfo_exists():
                return
            self._last_progress_args = (bytes_downloaded, total_bytes, speed_bps, part_progress)
            if self._state_key in ("paused", "failed", "completed"):
                return
            if self._state_key in ("probing", "queued"):
                self.set_status_state("receiving")

            dl_b = max(0, int(bytes_downloaded or 0))
            tot_b = max(0, int(total_bytes or 0))
            spd = max(0.0, float(speed_bps or 0.0))
            if tot_b > 0:
                self.total_bytes = tot_b

            visible = is_window_effectively_visible(self.top)
            bar_changed = False

            if tot_b > 0:
                pct = min(100.0, (dl_b / tot_b) * 100.0)
                pct_int = int(round(pct))
                self._last_pct = pct_int
                self._set_cached_label("pct", self.lbl_pct, f"{pct_int}%")
                self._set_cached_label(
                    "dl",
                    self.lbl_downloaded,
                    tr("prog_of_total", dl=format_size_id(dl_b), tot=format_size_id(tot_b)),
                )
                self._set_cached_label("speed", self.lbl_speed, f"{format_size_id(int(spd))}/{tr('prog_sec_unit')}")
                if spd > 0 and tot_b > dl_b:
                    rem_sec = (tot_b - dl_b) / spd
                    self._set_cached_label("eta", self.lbl_eta, f"~{format_time_left(rem_sec)}")
                elif pct >= 100.0:
                    self._set_cached_label("eta", self.lbl_eta, tr("prog_status_completed"))
                    if self._state_key != "merging":
                        self.set_status_state("completed")
                else:
                    self._set_cached_label("eta", self.lbl_eta, tr("prog_calculating"))
                if self._state_key not in ("merging", "completed"):
                    if visible:
                        prev_key = self.progress_bar._last_key
                        self.progress_bar.set_progress(pct / 100.0)
                        bar_changed = self.progress_bar._last_key != prev_key
                        self._pending_bar_spec = None
                    else:
                        self._pending_bar_spec = ("det", pct / 100.0)
                        self._canvas_dirty = True
            else:
                pct = 0.0
                self._last_pct = None
                self._set_cached_label("pct", self.lbl_pct, "-")
                self._set_cached_label("dl", self.lbl_downloaded, format_size_id(dl_b))
                self._set_cached_label("speed", self.lbl_speed, f"{format_size_id(int(spd))}/{tr('prog_sec_unit')}" if spd > 0 else "-")
                self._set_cached_label("eta", self.lbl_eta, tr("prog_calculating") if dl_b <= 0 else "-")
                if visible:
                    self.progress_bar.set_indeterminate(True, timers=self._timers)
                    self._pending_bar_spec = None
                else:
                    self.progress_bar.stop_animation()
                    self._pending_bar_spec = ("ind",)
                    self._canvas_dirty = True

            self._update_window_title()

            # Build connection rows strictly from real engine part_progress when provided (max 32 rows)
            if part_progress:
                capped_parts = part_progress[:32]
                row_count = len(capped_parts)
                self.parts = row_count
            else:
                capped_parts = None
                row_count = min(32, max(1, self.parts))

            # Only update compat seg_canvas coordinates when mapped & visible (zero wasted Tcl calls)
            seg_mapped = bool(visible and self.seg_canvas.winfo_ismapped())
            seg_w = max(520, self.top.winfo_width() - 36) if seg_mapped else 520
            chunk_width = seg_w / max(1, row_count)
            rows = []
            for i in range(row_count):
                if capped_parts is not None:
                    p_data = capped_parts[i]
                    p_dl = max(0, int(p_data.get("downloaded", 0) or 0))
                    raw_st = str(p_data.get("status") or "").lower()
                    explicit_tot = int(p_data.get("total", 0) or 0)
                    if explicit_tot > 0:
                        p_tot = explicit_tot
                    elif tot_b > 0 and "end_byte" in p_data and "start_byte" in p_data:
                        sb = int(p_data.get("start_byte", 0) or 0)
                        eb = int(p_data.get("end_byte", 0) or 0)
                        p_tot = (eb - sb + 1) if eb >= sb else 0
                    else:
                        p_tot = 0
                    if p_tot > 0:
                        part_ratio = min(1.0, max(0.0, p_dl / p_tot))
                    elif "done" in raw_st or "selesai" in raw_st:
                        part_ratio = 1.0
                    else:
                        part_ratio = min(1.0, max(0.0, pct / 100.0)) if tot_b > 0 else 0.0
                    row_name = str(p_data.get("name") or tr("prog_row_name", idx=int(p_data.get("id") or (i + 1))))
                else:
                    p_dl = (dl_b // max(1, row_count)) + (1 if (i + 1) <= (dl_b % max(1, row_count)) else 0)
                    part_ratio = min(1.0, max(0.0, pct / 100.0)) if tot_b > 0 else 0.0
                    raw_st = ""
                    row_name = tr("prog_row_name", idx=i + 1)

                if seg_mapped:
                    x0 = i * chunk_width
                    x1 = (i + 1) * chunk_width
                    part_fill_w = chunk_width * part_ratio
                    if i < len(self.seg_bg_rects):
                        self.seg_canvas.coords(self.seg_bg_rects[i], x0, 2, x1, 20)
                    if i < len(self.seg_fill_rects):
                        self.seg_canvas.coords(self.seg_fill_rects[i], x0, 2, x0 + part_fill_w, 20)
                    if i > 0 and (i - 1) < len(self.seg_dividers):
                        self.seg_canvas.coords(self.seg_dividers[i - 1], x0, 0, x0, 22)

                if "done" in raw_st or "selesai" in raw_st or (tot_b > 0 and part_ratio >= 0.999):
                    st_txt, col = tr("prog_row_done"), THEME["success"]
                elif "fail" in raw_st or "gagal" in raw_st:
                    st_txt, col = tr("prog_row_failed"), THEME["danger"]
                elif "merg" in raw_st or "gabung" in raw_st:
                    st_txt, col = tr("prog_row_merging"), THEME["accent_primary"]
                elif p_dl > 0 or "receiv" in raw_st or "menerima" in raw_st:
                    st_txt, col = tr("prog_row_receiving"), THEME["accent_primary"]
                else:
                    st_txt, col = tr("prog_row_waiting"), THEME["text_muted"]
                rows.append({
                    "name": row_name,
                    "ratio": part_ratio,
                    "size_text": format_size_id(p_dl),
                    "status_text": st_txt,
                    "bar_color": THEME["success"] if st_txt == tr("prog_row_done") else THEME["accent_primary"],
                    "status_color": col,
                })
            render_table = bool(visible and self.show_details and self.active_tab == 1)
            prev_sigs = tuple(self.conn_table._slot_render_sigs)
            self.conn_table.set_rows(rows, render=render_table)
            if render_table:
                if bar_changed or tuple(self.conn_table._slot_render_sigs) != prev_sigs:
                    self._canvas_redraw_count += 1
            else:
                self._canvas_dirty = True
            self._set_cached_label("conns", self.lbl_connections, str(len(rows)))
        except Exception:
            pass

    def refresh_language(self):
        """Re-translates all live labels, tabs, table headers, badges, and buttons."""
        try:
            if not self.top.winfo_exists():
                return
        except Exception:
            return
        cur_state = getattr(self, "_state_key", "receiving")
        self.set_status_state(cur_state, error_text=self._last_error_text if cur_state == "failed" else None)
        for lbl, cap_key in getattr(self, "_metric_caption_lbls", []):
            lbl.config(text=tr(cap_key))
        self.lbl_tab1.config(text=tr("prog_pill_tab_status"))
        self.lbl_tab2.config(text=tr("prog_pill_tab_limiter"))
        self.lbl_tab3.config(text=tr("prog_pill_tab_options"))
        if hasattr(self, "lbl_resume_label"):
            self.lbl_resume_label.config(text=tr("prog_resume_label"))
        if hasattr(self, "resume_badge"):
            if self.preview_demo or self.resume_supported is True:
                res_state, res_txt = "yes", tr("prog_yes")
            elif self.resume_supported is False:
                res_state, res_txt = "no", tr("prog_no")
            else:
                res_state, res_txt = "checking", tr("prog_resume_checking")
            r_fill, r_bd, r_fg = self._status_pill_tokens(res_state)
            self.resume_badge.config(text=res_txt, fill=r_fill, border=r_bd, fg=r_fg)
        if hasattr(self, "lbl_connections_heading"):
            self.lbl_connections_heading.config(text=tr("prog_connections_heading"))
        self.btn_toggle.config(text=tr("prog_toggle_hide") if self.show_details else tr("prog_toggle_show"))
        self.conn_table.set_headers((tr("prog_tbl_name"), tr("prog_tbl_progress"), tr("prog_tbl_size"), tr("prog_tbl_status")))
        if hasattr(self, "chk_speed_limit"):
            self.chk_speed_limit.config(text=tr("prog_limiter_enable"))
        if hasattr(self, "lbl_speed_limit_max"):
            self.lbl_speed_limit_max.config(text=tr("prog_limiter_max"))
        if hasattr(self, "lbl_speed_limit_unit"):
            self.lbl_speed_limit_unit.config(text=tr("prog_unit_kbs"))
        if hasattr(self, "lbl_speed_limit_status"):
            if not self.speed_limit_enabled_var.get():
                self.lbl_speed_limit_status.config(text=tr("prog_limiter_status_off"))
            else:
                try:
                    rate_kb = max(1, int(self.speed_limit_val_var.get().strip()))
                except Exception:
                    rate_kb = 512
                self.lbl_speed_limit_status.config(text=tr("prog_limiter_status_on", rate=rate_kb))
        if hasattr(self, "lbl_speed_limit_note") and self.is_stream_hd:
            self.lbl_speed_limit_note.config(text=tr("prog_limiter_resume_note"))
        if hasattr(self, "lbl_auto_actions"):
            self.lbl_auto_actions.config(text=tr("prog_auto_actions"))
        if hasattr(self, "chk_auto_close"):
            self.chk_auto_close.config(text=tr("prog_auto_close"))

        self.btn_cancel.config(text=tr("prog_cancel"))
        if self._last_progress_args is not None and cur_state == "receiving":
            self.update_progress(*self._last_progress_args)
        elif cur_state in ("paused", "failed", "queued", "probing", "merging", "completed"):
            self._recolor_table_rows_for_state(cur_state)
        else:
            if self.preview_demo:
                self.lbl_downloaded.config(text=tr("prog_of_total", dl="361.3 KB", tot="950.67 KB"))
            elif self.total_bytes > 0:
                self.lbl_downloaded.config(text=tr("prog_of_total", dl="0 B", tot=format_size_id(self.total_bytes)))
            else:
                self.lbl_downloaded.config(text="0 B")
            self.lbl_speed.config(text="412 KB/s" if self.preview_demo else f"0 B/{tr('prog_sec_unit')}")
            self.lbl_eta.config(text="~2 s" if self.preview_demo else tr("prog_calculating"))
            self._seed_initial_rows()
        if getattr(self, "_last_more_conns", 0) > 0:
            self._on_table_scroll_hint(0, self._last_more_conns)
        self._update_window_title()
        self._fit_header_texts()

    def close(self):
        was_closed = getattr(self, "_closed", False)
        self._closed = True
        try:
            if hasattr(self, "progress_bar") and self.progress_bar is not None:
                self.progress_bar.stop_animation()
                self.progress_bar._bar_photo = None
        except Exception:
            pass
        try:
            if hasattr(self, "conn_table") and self.conn_table is not None:
                self.conn_table.clear_caches()
        except Exception:
            pass
        try:
            self._ext_tile_photo = None
            self._ui_cache.clear()
        except Exception:
            pass
        try:
            if hasattr(self, "_timers"):
                self._timers.cancel_all()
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
        cb_close = self.on_close
        self.on_pause = None
        self.on_cancel = None
        self.on_resume = None
        self.on_speed_limit_change = None
        self.on_autoclose_change = None
        self.on_close = None
        self._last_progress_args = None
        self._metric_caption_lbls.clear()
        if not was_closed and cb_close:
            try:
                cb_close(self.task_id)
            except Exception:
                pass
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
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
                if parent.state() in ("withdrawn", "iconic"):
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
        # Standalone minimizable completion window (non-transient so native Minimize works cleanly)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)
        self._root_panel.rowconfigure(0, weight=1)

        self._body_scroller = ScrollableModalBody(self._root_panel, bg=bg, scale=s)
        self._body_scroller.grid(row=0, column=0, sticky=tk.NSEW)
        c_body = self._body_scroller.body
        c_body.columnconfigure(0, weight=1)

        pad_x = scale_px(22, scale=s)

        # 1. Hero Header: 44px Emerald Check Badge + Title/Subtitle + Optional Queue Pill
        hdr = tk.Frame(c_body, bg=bg)
        hdr.grid(row=0, column=0, sticky=tk.EW, padx=pad_x, pady=(scale_px(18, scale=s), scale_px(16, scale=s)))
        hdr.columnconfigure(1, weight=1)

        badge_sz = scale_px(44, scale=s)
        self._chk_canvas = tk.Canvas(hdr, width=badge_sz, height=badge_sz, bg=bg, highlightthickness=0, bd=0)
        self._chk_canvas.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(14, scale=s)), sticky=tk.W)
        self._draw_check_badge(badge_sz)

        self.lbl_header = tk.Label(
            hdr,
            text=tr("complete_header"),
            bg=bg,
            fg=fg,
            font=self._title_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_header.grid(row=0, column=1, sticky=tk.SW)

        self.lbl_subtitle = tk.Label(
            hdr,
            text=tr("complete_subtitle"),
            bg=bg,
            fg=fg_muted,
            font=self._subtitle_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_subtitle.grid(row=1, column=1, sticky=tk.NW, pady=(scale_px(1, scale=s), 0))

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
            c_body,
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

        # 2b. Optional Hard-Tier Security Warning Banner (shown only for hard-tier files)
        self.warning_tier: str = "none"
        self._open_confirm_armed: bool = False
        self._complete_banner_slot_h = FileWarningBanner.compute_fixed_slot_height(self.top, scale=s)
        self._security_banner_wrap = tk.Frame(
            c_body,
            bg=bg,
            height=self._complete_banner_slot_h,
            bd=0,
            highlightthickness=0,
        )
        self._security_banner_wrap.pack_propagate(False)
        self._security_banner_wrap.grid_propagate(False)
        self._security_banner = FileWarningBanner(
            self._security_banner_wrap,
            parent_bg=bg,
            scale=s,
        )
        self._security_banner.pack(fill=tk.BOTH, expand=True)

        # 3. Hairline Divider (1px rgba(255,255,255,.10)) + Footer Action Bar (rgba(0,0,0,.20))
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)

        self.btn_frame = tk.Frame(self._root_panel, bg=footer_bg, padx=pad_x, pady=scale_px(14, scale=s))
        self.btn_frame.grid(row=2, column=0, sticky=tk.EW)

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
        self.btn_open.bind("<FocusOut>", lambda _e: self._on_open_btn_focus_out(), add="+")

        # Apply 500ms keyboard guard to all footer buttons to prevent accidental key activation on pop-up
        for b in (self.btn_done, self.btn_folder, self.btn_open):
            b._keyboard_guard = self._is_input_guarded

        self._render_current_item(reset_guard=True)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent or self.top, margin_x=12, margin_y=12)
        footer_h = self.btn_frame.winfo_reqheight() + 1
        req_w = min(max(win_w, self._body_scroller.content_reqwidth(), self.btn_frame.winfo_reqwidth()), max_w)
        req_h = min(max(win_h, self._body_scroller.content_reqheight() + footer_h + 2), max_h)
        self.top.minsize(min(req_w, max_w), min(max(min_h, req_h - scale_px(12, scale=s)), req_h))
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
            self.top.update_idletasks()
            configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
            self.top.deiconify()
            self.top.update_idletasks()
            configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
            self._fit_card_labels()
            self._fit_footer_checkbox()
            self.top.lift()
            if own_fg:
                self.top.focus_force()
            elif sys.platform == "win32":
                try:
                    import ctypes
                    u32 = ctypes.windll.user32
                    hwnd_c = self.top.winfo_id()
                    hwnd = u32.GetParent(hwnd_c) or hwnd_c
                    # Surface notification popup cleanly above background apps WITHOUT stealing focus
                    SWP_NOACT = 0x0002 | 0x0001 | 0x0010
                    u32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, SWP_NOACT)
                    u32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, SWP_NOACT)
                except Exception:
                    pass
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
            max_w, max_h = max_client_size_for_work_area(self.top, margin_x=12, margin_y=12)
            footer_h = self.btn_frame.winfo_reqheight() + 1
            body_w = self._body_scroller.content_reqwidth() if hasattr(self, "_body_scroller") else self._root_panel.winfo_reqwidth()
            body_h = self._body_scroller.content_reqheight() if hasattr(self, "_body_scroller") else self._root_panel.winfo_reqheight()
            cur_w = min(max(scale_px(500, scale=s), body_w, self.btn_frame.winfo_reqwidth()), max_w)
            req_h = min(max(scale_px(236, scale=s), body_h + footer_h + 2), max_h)
            self.top.geometry(f"{cur_w}x{req_h}")
            if hasattr(self, "_body_scroller"):
                self._body_scroller._sync_scroll_state()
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

    def _arm_open_confirm(self):
        self._open_confirm_armed = True
        if hasattr(self, "btn_open"):
            self.btn_open.config(text=tr("complete_open_anyway"))
            self.btn_open.set_confirm_warning(True)
            try:
                self.btn_open.focus_set()
            except Exception:
                pass
            self._fit_footer_checkbox()

    def _reset_open_confirm(self):
        if not self._open_confirm_armed:
            return
        self._open_confirm_armed = False
        if hasattr(self, "btn_open"):
            try:
                self.btn_open.config(text=tr("complete_open_file"))
                self.btn_open.set_confirm_warning(False)
                self._fit_footer_checkbox()
            except Exception:
                pass

    def _on_open_btn_focus_out(self):
        self._reset_open_confirm()

    def _sync_complete_security_banner(self):
        self._reset_open_confirm()
        tier, msg = format_file_security_warning(self.title)
        self.warning_tier = tier
        if not hasattr(self, "_security_banner_wrap"):
            return
        s = getattr(self, "_scale", 1.0)
        pad_x = scale_px(22, scale=s)
        if tier == "hard":
            self._security_banner.set_banner("hard", msg or tr("complete_hard_warn"))
            self._security_banner_wrap.grid(
                row=2,
                column=0,
                sticky=tk.EW,
                padx=pad_x,
                pady=(0, scale_px(12, scale=s)),
            )
            self._security_banner._redraw()
        else:
            self._security_banner.set_banner("none", "")
            self._security_banner_wrap.grid_remove()

    def _render_current_item(self, reset_guard: bool = True):
        self._sync_current_attrs()
        self._update_app_icon(self.title)
        self.lbl_size.config(text=format_size_id(self.total_bytes))
        self._name_tip.set_text(self.title)
        self._path_tip.set_text(self.folder_display)
        self._fit_card_labels()
        self._sync_queue_controls()
        self._sync_complete_security_banner()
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
        if self.warning_tier == "hard" and not self._open_confirm_armed:
            self._arm_open_confirm()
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

    def refresh_language(self):
        """Re-translates completion modal texts, queue badge, buttons, and layout cleanly."""
        try:
            if not self.top.winfo_exists():
                return
        except Exception:
            return
        self.top.title(tr("complete_title"))
        if hasattr(self, "lbl_header"):
            self.lbl_header.config(text=tr("complete_header"))
        if hasattr(self, "lbl_subtitle"):
            self.lbl_subtitle.config(text=tr("complete_subtitle"))
        self.lbl_size.config(text=format_size_id(self.total_bytes))
        self.cb_dont_show.config(text=tr("complete_dont_show"))
        self.btn_folder.config(text=tr("complete_open_folder"))
        self.btn_open.config(
            text=tr("complete_open_anyway") if self._open_confirm_armed else tr("complete_open_file")
        )
        if self.warning_tier == "hard" and hasattr(self, "_security_banner"):
            _, msg = format_file_security_warning(self.title)
            self._security_banner.set_banner("hard", msg or tr("complete_hard_warn"))
        self._sync_queue_controls()
        self._sync_file_existence_state()
        self._fit_card_labels()
        self._fit_window_height()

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
            self._check_photo = None
            self._tk_icon = None
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        cb = self.on_close
        self.on_close = None
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        if cb:
            try:
                cb()
            except Exception:
                pass


class ClipboardConsentDialog:
    """Explicit privacy consent modal shown when enabling `monitor_clipboard` in Settings."""

    def __init__(
        self,
        parent: tk.Misc,
        on_result: Optional[Callable[[bool], None]] = None,
    ):
        self.parent = parent
        self.on_result = on_result
        self.accepted: bool = False
        self._closed: bool = False

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        footer_bg = self._pal["footer"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        self.top.title(tr("clip_consent_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        try:
            self.top.transient(self.parent)
            self.top.grab_set()
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        pad_x = scale_px(22, scale=s)
        win_w = scale_px(456, scale=s)

        # Fixed footer
        footer_wrap = tk.Frame(self.top, bg=footer_bg)
        footer_wrap.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(footer_wrap, bg=self._pal["divider"], height=1).pack(fill=tk.X)
        f_inner = tk.Frame(footer_wrap, bg=footer_bg)
        f_inner.pack(fill=tk.X, padx=pad_x, pady=scale_px(14, scale=s))

        en_txt = tr("clip_consent_enable")
        en_font = dialog_font(13, weight="bold", scale=s)
        self.btn_enable = RoundedButton(
            f_inner,
            text=en_txt,
            command=self._on_enable,
            kind="primary",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(18, scale=s),
            specular=False,
            font=en_font,
        )
        self.btn_enable.pack(side=tk.RIGHT)

        self.btn_cancel = RoundedButton(
            f_inner,
            text=tr("clip_consent_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(16, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(0, scale_px(10, scale=s)))
        # Keep Tab order left-to-right (Cancel -> Enable) matching visual order
        tk.Misc.lift(self.btn_enable, self.btn_cancel)

        body = tk.Frame(self.top, bg=bg)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=scale_px(20, scale=s))

        self.lbl_title = tk.Label(
            body,
            text=tr("clip_consent_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=dialog_font(15, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_title.pack(fill=tk.X, pady=(0, scale_px(10, scale=s)))

        self.lbl_body = tk.Label(
            body,
            text=tr("clip_consent_body"),
            bg=bg,
            fg=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_body.pack(fill=tk.X)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent, margin_x=12, margin_y=12)
        eff_w = min(win_w, max_w)
        req_h = self.top.winfo_reqheight() + scale_px(8, scale=s)
        eff_h = min(max(scale_px(190, scale=s), req_h), max_h)
        center_modal_on_parent(self.top, self.parent, eff_w, eff_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_enable,
            on_escape=self._on_cancel,
            explicit_enter_widgets=(self.btn_cancel, self.btn_enable),
        )
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
            set_programmatic_focus(self.top, self.btn_cancel)
        except Exception:
            pass

    def _finish(self, accepted: bool):
        if self._closed:
            return
        self._closed = True
        self.accepted = bool(accepted)
        try:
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
        try:
            if self.parent is not None and self.parent.winfo_exists():
                try:
                    self.parent.grab_set()
                except Exception:
                    pass
                self.parent.lift()
                self.parent.focus_set()
        except Exception:
            pass
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        cb = self.on_result
        self.on_result = None
        if cb:
            cb(self.accepted)

    def _on_enable(self):
        self._finish(True)

    def _on_cancel(self):
        self._finish(False)


class BrowserConflictConfirmDialog:
    """Explicit confirmation modal before taking over a conflicting HKCU Native Messaging key."""

    def __init__(
        self,
        parent: tk.Misc,
        conflicts: dict[str, dict[str, Any]],
        on_result: Optional[Callable[[bool], None]] = None,
    ):
        self.parent = parent
        self.conflicts = dict(conflicts or {})
        self.on_result = on_result
        self.accepted: bool = False
        self._closed: bool = False

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        footer_bg = self._pal["footer"]
        card_bg = self._pal["card"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        self.top.title(tr("opt_breg_confirm_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        try:
            self.top.transient(self.parent)
            self.top.grab_set()
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        pad_x = scale_px(22, scale=s)
        win_w = scale_px(500, scale=s)

        footer_wrap = tk.Frame(self.top, bg=footer_bg)
        footer_wrap.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(footer_wrap, bg=self._pal["divider"], height=1).pack(fill=tk.X)
        f_inner = tk.Frame(footer_wrap, bg=footer_bg)
        f_inner.pack(fill=tk.X, padx=pad_x, pady=scale_px(14, scale=s))

        self.btn_confirm = RoundedButton(
            f_inner,
            text=tr("opt_breg_use_this_app"),
            command=self._on_confirm,
            kind="primary",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(18, scale=s),
            specular=False,
            font=dialog_font(13, weight="bold", scale=s),
        )
        self.btn_confirm.pack(side=tk.RIGHT)

        self.btn_cancel = RoundedButton(
            f_inner,
            text=tr("opt_breg_confirm_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(16, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(0, scale_px(10, scale=s)))
        # Keep Tab order left-to-right (Cancel -> Use this app) matching visual order
        tk.Misc.lift(self.btn_confirm, self.btn_cancel)

        body = tk.Frame(self.top, bg=bg)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=scale_px(18, scale=s))

        self.lbl_title = tk.Label(
            body,
            text=tr("opt_breg_confirm_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=dialog_font(15, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_title.pack(fill=tk.X, pady=(0, scale_px(8, scale=s)))

        self.lbl_body = tk.Label(
            body,
            text=tr("opt_breg_confirm_body"),
            bg=bg,
            fg=THEME["text_secondary"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_body.pack(fill=tk.X, pady=(0, scale_px(10, scale=s)))

        lines: list[str] = []
        for rel_key, info in self.conflicts.items():
            cur_val = str((info or {}).get("current_value") or tr("opt_breg_empty_val"))
            lines.append(f"HKCU\\{rel_key}\n  -> {cur_val}")
        details_txt = "\n\n".join(lines) if lines else ""
        if details_txt:
            box = GlassCardBox(body, padx=10, pady=8, radius=10, parent_bg=bg, min_height=42)
            box.pack(fill=tk.X)
            self.lbl_details = tk.Label(
                box.body,
                text=details_txt,
                bg=card_bg,
                fg="#fbbf24",
                font=dialog_font(10, mono=True, scale=s),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=win_w - pad_x * 2 - scale_px(28, scale=s),
            )
            self.lbl_details.pack(fill=tk.X)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent, margin_x=12, margin_y=12)
        eff_w = min(win_w, max_w)
        req_h = self.top.winfo_reqheight() + scale_px(10, scale=s)
        eff_h = min(max(scale_px(210, scale=s), req_h), max_h)
        center_modal_on_parent(self.top, self.parent, eff_w, eff_h)

        # Safe default: Enter cancels unless user explicitly focused "Use this app"
        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_cancel,
            on_escape=self._on_cancel,
            explicit_enter_widgets=(self.btn_cancel, self.btn_confirm),
        )
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
            set_programmatic_focus(self.top, self.btn_cancel)
        except Exception:
            pass

    def _finish(self, accepted: bool):
        if self._closed:
            return
        self._closed = True
        self.accepted = bool(accepted)
        try:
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
        try:
            if self.parent is not None and self.parent.winfo_exists():
                try:
                    self.parent.grab_set()
                except Exception:
                    pass
                self.parent.lift()
                self.parent.focus_set()
        except Exception:
            pass
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        cb = self.on_result
        self.on_result = None
        if cb:
            cb(self.accepted)

    def _on_confirm(self):
        self._finish(True)

    def _on_cancel(self):
        self._finish(False)


class OptionsDialog:
    """Redesigned Liquid Glass Options / Settings dialog (General, File types, Save to, Connection)."""

    _CONN_KEYS = ("high", "medium", "low")
    _VALID_MAX_CONNS = ("8", "16", "24", "32")
    _VALID_MAX_SIMUL = ("1", "2", "3", "4", "5")

    def __init__(
        self,
        parent: tk.Tk,
        settings_manager=None,
        settings_mgr=None,
        on_save_callback=None,
        ipc_server: Optional[Any] = None,
        ipc_active: Optional[bool] = None,
        ipc_port: Optional[int] = None,
    ):
        self.parent = parent
        self.sm = settings_mgr or settings_manager or settings
        self.on_save_callback = on_save_callback
        self._ipc_server = ipc_server or getattr(parent, "_ipc_server", None)
        self._ipc_active_override = ipc_active
        self._ipc_port_override = ipc_port
        self.categories = [get_category_display_name(k) for k in CATEGORY_KEYS]
        self.conn_options = list(self._VALID_MAX_CONNS)
        self.simul_options = list(self._VALID_MAX_SIMUL)
        self._tab_order = ["general", "file_types", "save_to", "connection"]
        self._active_tab = "general"
        self._tab_buttons: dict[str, GlassSegmentedTabButton] = {}
        self._tab_frames: dict[str, tk.Frame] = {}
        self._tab_first_focus: dict[str, tk.Widget] = {}
        self._select_boxes: list[GlassSelectBox] = []
        self._browse_btns: list[RoundedButton] = []
        self._syncing_cat_path = False
        self._active_consent_dialog: Optional[ClipboardConsentDialog] = None
        self._active_conflict_dialog: Optional[BrowserConflictConfirmDialog] = None
        self._browser_chips: dict[str, GlassBrowserChip] = {}
        self._browser_chip_tips: dict[str, Tooltip] = {}
        self._browser_vars: dict[str, tk.BooleanVar] = {}
        self._browser_reg_statuses: dict[str, Any] = {}
        self.last_registry_sync_result: Optional[Any] = None
        self._build_ui()

    @classmethod
    def _normalize_max_connections(cls, raw_val: Any) -> str:
        try:
            n = int(raw_val)
        except Exception:
            return "32"
        for opt in (8, 16, 24, 32):
            if n <= opt:
                return str(opt)
        return "32"

    @classmethod
    def _normalize_max_simultaneous(cls, raw_val: Any) -> str:
        val, _ = settings.normalize_max_simultaneous_downloads(raw_val, default=3)
        return str(val)

    def _resolve_ipc_status(self) -> tuple[bool, int]:
        port = 19900
        if self._ipc_port_override is not None:
            try:
                port = int(self._ipc_port_override)
            except Exception:
                port = 19900
        elif self._ipc_server is not None:
            try:
                port = int(getattr(self._ipc_server, "port", 19900) or 19900)
            except Exception:
                port = 19900

        if self._ipc_active_override is not None:
            return bool(self._ipc_active_override), port

        srv = self._ipc_server
        if srv is not None:
            sock_srv = getattr(srv, "server", None)
            thr = getattr(srv, "thread", None)
            active = bool(sock_srv is not None and (thr is None or thr.is_alive()))
            return active, port

        # Lightweight cryptographic ownership probe when opened standalone without app server reference
        try:
            from jpd_core.browser_ident import check_local_server_ownership

            verified_own, _ = check_local_server_ownership(port=port, timeout_s=0.1)
            if verified_own:
                return True, port
        except Exception:
            pass
        return False, port

    def _make_section_header(
        self,
        parent: tk.Widget,
        title_key: str,
        bg: str,
        scale: float,
        tooltip_text: str = "",
    ) -> tk.Frame:
        hdr = tk.Frame(parent, bg=bg)
        lbl = tk.Label(
            hdr,
            text=tr(title_key).upper(),
            bg=bg,
            fg=THEME["text_muted"],
            font=dialog_font(11, semibold=True, scale=scale),
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        lbl.pack(side=tk.LEFT, anchor=tk.W)
        if tooltip_text:
            hdr._section_tip = Tooltip(lbl, tooltip_text)  # type: ignore[attr-defined]
        min_h = max(
            scale_px(19, scale=scale),
            lbl.winfo_reqheight(),
        )
        hdr.configure(height=min_h)
        hdr.pack(fill=tk.X, pady=(0, scale_px(7, scale=scale)))
        hdr.pack_propagate(False)
        return hdr

    def _make_switch_row(
        self,
        parent: tk.Widget,
        label_text: str,
        variable: tk.BooleanVar,
        card_bg: str,
        scale: float,
        hint_text: str = "",
        dimmed: bool = False,
        wrap_px: int = 0,
        row_height_px: Optional[int] = None,
        command: Optional[Callable[[], None]] = None,
    ) -> tk.Frame:
        if row_height_px is not None:
            min_h = scale_px(row_height_px, scale=scale)
        else:
            min_h = scale_px(40 if (hint_text or wrap_px > 0) else 39, scale=scale)
        row = tk.Frame(parent, bg=card_bg, height=min_h)
        row.pack(fill=tk.X)
        row.pack_propagate(False)

        pad_x = scale_px(10, scale=scale)
        inner = tk.Frame(row, bg=card_bg)
        inner.pack(fill=tk.BOTH, expand=True, padx=(pad_x, max(2, pad_x - scale_px(2, scale=scale))))

        left = tk.Frame(inner, bg=card_bg)
        left.pack(side=tk.LEFT, fill=tk.X, expand=True, anchor=tk.CENTER)

        lbl_fg = THEME["text_muted"] if dimmed else THEME["text_primary"]
        lbl_kw: dict[str, Any] = {
            "text": label_text,
            "bg": card_bg,
            "fg": lbl_fg,
            "font": dialog_font(13, scale=scale),
            "anchor": tk.W,
            "justify": tk.LEFT,
            "padx": 0,
            "pady": 0,
            "bd": 0,
        }
        if wrap_px > 0:
            lbl_kw["wraplength"] = wrap_px
        lbl = tk.Label(left, **lbl_kw)
        lbl.pack(anchor=tk.W)

        if hint_text:
            tk.Label(
                left,
                text=hint_text,
                bg=card_bg,
                fg=THEME["text_muted"],
                font=dialog_font(12, scale=scale),
                anchor=tk.W,
                padx=0,
                pady=0,
                bd=0,
            ).pack(anchor=tk.W)

        sw = GlassSwitch(inner, variable=variable, command=command, parent_bg=card_bg, dimmed=dimmed)
        sw.pack(side=tk.RIGHT, padx=(scale_px(6, scale=scale), 0), anchor=tk.CENTER)
        row._switch = sw  # type: ignore[attr-defined]

        return row

    def _add_card_divider(self, parent: tk.Widget, divider_color: str):
        div = tk.Frame(parent, bg=divider_color, height=1)
        div.pack(fill=tk.X)

    def _build_ui(self):
        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        card_bg = self._pal["card"]
        divider = self._pal["divider"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=self._pal["border"], text_color=THEME["text_primary"])
        bind_dark_titlebar_lifecycle(self.top)
        self.top.title(tr("dlg_opts_title"))
        self.top.resizable(False, False)

        dlg_w = scale_px(720, scale=s)
        tab_body_h = scale_px(476, scale=s)
        dlg_h = scale_px(629, scale=s)
        max_w, max_h = max_client_size_for_work_area(self.parent or self.top, margin_x=12, margin_y=12)
        eff_w = min(dlg_w, max_w)
        eff_h = min(dlg_h, max_h)
        self.top.minsize(eff_w, eff_h)
        try:
            if self.parent is not None and self.parent.winfo_exists() and self.parent.winfo_viewable():
                self.top.transient(self.parent)
        except Exception:
            pass
        self._after = ModalAfterTracker(self.top)
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.top.bind("<Destroy>", self._on_options_destroy, add="+")

        try:
            self.top.grab_set()
        except Exception:
            pass

        # Footer anchored at bottom FIRST, with 1px hairline divider directly ABOVE it
        self.footer = tk.Frame(self.top, bg=self._pal["footer"])
        self.footer.pack(side=tk.BOTTOM, fill=tk.X)
        self.footer_divider = tk.Frame(self.top, bg=divider, height=1)
        self.footer_divider.pack(side=tk.BOTTOM, fill=tk.X)

        f_inner = tk.Frame(self.footer, bg=self._pal["footer"])
        f_inner.pack(fill=tk.X, padx=scale_px(22, scale=s), pady=scale_px(14, scale=s))

        # IPC status (left)
        ipc_active, ipc_port = self._resolve_ipc_status()
        ipc_frame = tk.Frame(f_inner, bg=self._pal["footer"])
        ipc_frame.pack(side=tk.LEFT, anchor=tk.W, pady=scale_px(8, scale=s))

        dot_sz = scale_px(7, scale=s)
        dot_cv = tk.Canvas(
            ipc_frame,
            width=dot_sz,
            height=dot_sz,
            bg=self._pal["footer"],
            highlightthickness=0,
            bd=0,
        )
        dot_cv.pack(side=tk.LEFT, padx=(0, scale_px(8, scale=s)))
        dot_col = THEME["success"] if ipc_active else THEME["danger"]
        try:
            from PIL import Image, ImageDraw, ImageTk
            ss = 4
            di = Image.new("RGBA", (dot_sz * ss, dot_sz * ss), self._pal["footer"])
            ImageDraw.Draw(di).ellipse([0, 0, dot_sz * ss - 1, dot_sz * ss - 1], fill=dot_col)
            self._ipc_dot_photo = ImageTk.PhotoImage(di.resize((dot_sz, dot_sz), Image.Resampling.LANCZOS), master=dot_cv)
            dot_cv.create_image(0, 0, image=self._ipc_dot_photo, anchor=tk.NW)
        except Exception:
            dot_cv.create_oval(0, 0, dot_sz - 1, dot_sz - 1, fill=dot_col, outline=dot_col)

        ipc_bind_error = bool(
            self._ipc_server is not None and getattr(self._ipc_server, "bind_error", None)
        )
        if ipc_bind_error:
            ipc_txt = tr("opt_ipc_port_in_use", port=ipc_port)
            ipc_fg = THEME["danger"]
        else:
            ipc_txt = tr("opt_ipc_active" if ipc_active else "opt_ipc_inactive", port=ipc_port)
            ipc_fg = THEME["text_muted"]
        self.lbl_ipc_status = tk.Label(
            ipc_frame,
            text=ipc_txt,
            bg=self._pal["footer"],
            fg=ipc_fg,
            font=dialog_font(12, scale=s),
            anchor=tk.W,
        )
        self.lbl_ipc_status.pack(side=tk.LEFT)

        # Action buttons (right)
        save_txt = tr("btn_save")
        save_font = dialog_font(13, weight="bold", scale=s)
        try:
            save_tw = tk.font.Font(root=self.top, font=save_font).measure(save_txt)
        except Exception:
            try:
                import tkinter.font as _tkf
                save_tw = _tkf.Font(root=self.top, font=save_font).measure(save_txt)
            except Exception:
                save_tw = len(save_txt) * 8
        save_w = max(scale_px(69, scale=s), save_tw + scale_px(36, scale=s))
        self.btn_save = RoundedButton(
            f_inner,
            text=save_txt,
            command=self._on_save,
            kind="primary",
            width=save_w,
            height=scale_px(38, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(18, scale=s),
            specular=False,
            font=save_font,
        )
        self.btn_save.pack(side=tk.RIGHT)

        self.btn_cancel = RoundedButton(
            f_inner,
            text=tr("btn_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(38, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(16, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(0, scale_px(10, scale=s)))

        # Main modal body wrapped in ScrollableModalBody so fixed footer (Save/Cancel) stays visible on small screens
        self._body_scroller = ScrollableModalBody(self.top, bg=bg, scale=s)
        self._body_scroller.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.body = tk.Frame(self._body_scroller.body, bg=bg)
        self.body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=scale_px(22, scale=s), pady=scale_px(20, scale=s))

        # Segmented top tab bar (height 30, gap 4, bottom gap 16)
        self.tab_bar = tk.Frame(self.body, bg=bg, height=scale_px(30, scale=s))
        self.tab_bar.pack(fill=tk.X, pady=(0, scale_px(16, scale=s)))
        self.tab_bar.pack_propagate(False)

        tab_specs = [
            ("general", tr("tab_general")),
            ("file_types", tr("tab_file_types")),
            ("save_to", tr("tab_save_to")),
            ("connection", tr("tab_connection")),
        ]
        for idx, (tkey, tlabel) in enumerate(tab_specs):
            btn = GlassSegmentedTabButton(
                self.tab_bar,
                text=tlabel,
                command=lambda k=tkey: self.select_tab(k),
                active=(tkey == self._active_tab),
                parent_bg=bg,
            )
            btn.pack(side=tk.LEFT, padx=(0, scale_px(4, scale=s) if idx < len(tab_specs) - 1 else 0))
            btn.bind("<Left>", lambda _e, k=tkey: self._step_tab(k, -1), add="+")
            btn.bind("<Right>", lambda _e, k=tkey: self._step_tab(k, 1), add="+")
            self._tab_buttons[tkey] = btn

        # Fixed-height container so all 4 tabs stay exact height with zero layout jump
        self.tab_content = tk.Frame(self.body, bg=bg, height=tab_body_h)
        self.tab_content.pack(fill=tk.X, expand=False)
        self.tab_content.pack_propagate(False)

        self._build_tab_general(bg, card_bg, divider, s)
        self._build_tab_file_types(bg, s)
        self._build_tab_save_to(bg, card_bg, divider, s)
        self._build_tab_connection(bg, s)

        self.select_tab("general", move_focus=False)

        center_modal_on_parent(self.top, self.parent, eff_w, eff_h)
        try:
            self.top.deiconify()
            self.top.update_idletasks()
            self._body_scroller._sync_scroll_state()
            self.top.lift()
        except Exception:
            pass

        # Keep logical top-to-bottom and left-to-right Tab order:
        # tabs -> active tab controls -> footer (Cancel -> Save)
        try:
            tk.Misc.lift(self.footer)
            tk.Misc.lift(self.btn_save, self.btn_cancel)
        except Exception:
            pass

        explicit_widgets: list[Any] = [self.btn_cancel, self.btn_save, self.exts_entry]
        explicit_widgets.extend(self._tab_buttons.values())
        if getattr(self, "btn_use_this_app", None) is not None:
            explicit_widgets.append(self.btn_use_this_app)
        explicit_widgets.extend(self._browse_btns)
        explicit_widgets.extend(self._select_boxes)
        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._handle_enter,
            on_escape=self._handle_escape,
            explicit_enter_widgets=tuple(explicit_widgets),
        )
        self._after.schedule(40, self._focus_first_widget)

    def _build_tab_general(self, bg: str, card_bg: str, divider: str, s: float):
        tab = tk.Frame(self.tab_content, bg=bg)
        self._tab_frames["general"] = tab

        cols = tk.Frame(tab, bg=bg)
        cols.pack(fill=tk.BOTH, expand=True)
        cols.columnconfigure(0, weight=1, uniform="settings_gcol")
        cols.columnconfigure(1, weight=1, uniform="settings_gcol")

        col_l = tk.Frame(cols, bg=bg)
        col_l.grid(row=0, column=0, sticky=tk.NSEW, padx=(0, scale_px(8, scale=s)))
        col_r = tk.Frame(cols, bg=bg)
        col_r.grid(row=0, column=1, sticky=tk.NSEW, padx=(scale_px(8, scale=s), 0))

        # --- Left Top: STARTUP AND TRAY ---
        self._make_section_header(col_l, "opt_sec_startup", bg=bg, scale=s)
        card_startup = GlassCardBox(col_l, padx=2, pady=4, radius=14, parent_bg=bg, min_height=110)
        card_startup.pack(fill=tk.X, pady=(0, scale_px(16, scale=s)))

        self.cb_startup_var = tk.BooleanVar(value=self.sm.get_autorun_startup())
        self.cb_close_tray_var = tk.BooleanVar(value=self.sm.get_close_to_tray())
        self.cb_start_minimized_var = tk.BooleanVar(value=self.sm.get_start_minimized())

        self._make_switch_row(card_startup.body, tr("opt_row_autorun"), self.cb_startup_var, card_bg, s, row_height_px=34)
        self._add_card_divider(card_startup.body, divider)
        self._make_switch_row(
            card_startup.body,
            tr("opt_row_close_tray"),
            self.cb_close_tray_var,
            card_bg,
            s,
            hint_text=tr("opt_hint_close_tray"),
            row_height_px=42,
        )
        self._add_card_divider(card_startup.body, divider)
        self._make_switch_row(card_startup.body, tr("opt_row_start_min"), self.cb_start_minimized_var, card_bg, s, row_height_px=34)

        # --- Left Bottom: NOTIFICATIONS AND DIALOGS ---
        self._make_section_header(col_l, "opt_sec_notifications", bg=bg, scale=s)
        card_notif = GlassCardBox(col_l, padx=2, pady=4, radius=14, parent_bg=bg, min_height=140)
        card_notif.pack(fill=tk.X)

        self.cb_sound_var = tk.BooleanVar(value=self.sm.get_play_sound_on_complete())
        self.cb_confirm_del_var = tk.BooleanVar(value=self.sm.get_confirm_on_delete())
        self.cb_autoclose_progress_var = tk.BooleanVar(value=self.sm.get_autoclose_progress())
        self.cb_show_complete_var = tk.BooleanVar(value=self.sm.get_show_complete_dialog())

        self._make_switch_row(card_notif.body, tr("opt_row_sound"), self.cb_sound_var, card_bg, s, row_height_px=35)
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(card_notif.body, tr("opt_row_confirm_del"), self.cb_confirm_del_var, card_bg, s, row_height_px=39)
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(card_notif.body, tr("opt_row_autoclose"), self.cb_autoclose_progress_var, card_bg, s, row_height_px=39)
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(card_notif.body, tr("opt_row_show_complete"), self.cb_show_complete_var, card_bg, s, row_height_px=35)

        # --- Right Top: LANGUAGE ---
        self._make_section_header(col_r, "opt_sec_language", bg=bg, scale=s)
        card_lang = GlassCardBox(col_r, padx=2, pady=4, radius=14, parent_bg=bg, fixed_height=42)
        card_lang.pack(fill=tk.X, pady=(0, scale_px(12, scale=s)))

        lang_row = tk.Frame(card_lang.body, bg=card_bg, height=scale_px(32, scale=s))
        lang_row.pack(fill=tk.X)
        lang_row.pack_propagate(False)
        lang_inner = tk.Frame(lang_row, bg=card_bg)
        lang_inner.pack(fill=tk.BOTH, expand=True, padx=scale_px(10, scale=s))
        tk.Label(
            lang_inner,
            text=tr("opt_lang_row"),
            bg=card_bg,
            fg=THEME["text_primary"],
            font=dialog_font(13, scale=s),
            anchor=tk.W,
        ).pack(side=tk.LEFT)

        cur_lang = "English" if self.sm.get_language() == "en" else "Bahasa Indonesia"
        self.lang_var = tk.StringVar(value=cur_lang)
        self.lang_select = GlassSelectBox(
            lang_inner,
            self.top,
            textvariable=self.lang_var,
            values=["Bahasa Indonesia", "English"],
            width=150,
            height=30,
            radius=9,
            parent_bg=card_bg,
        )
        self.lang_select.pack(side=tk.RIGHT)
        self.lang_combo = self.lang_select.compat_proxy()
        self._select_boxes.append(self.lang_select)

        # --- Right Middle: APPEARANCE ---
        self._make_section_header(col_r, "opt_sec_appearance", bg=bg, scale=s)
        card_app = GlassCardBox(col_r, padx=2, pady=4, radius=14, parent_bg=bg, min_height=70)
        card_app.pack(fill=tk.X, pady=(0, scale_px(12, scale=s)))

        self.cb_reduced_motion_var = tk.BooleanVar(value=self.sm.get_reduced_motion())
        self.cb_opaque_mode_var = tk.BooleanVar(value=self.sm.get_opaque_mode())

        self._make_switch_row(card_app.body, tr("opt_row_reduce_motion"), self.cb_reduced_motion_var, card_bg, s, row_height_px=35)
        self._add_card_divider(card_app.body, divider)
        self._make_switch_row(card_app.body, tr("opt_row_opaque"), self.cb_opaque_mode_var, card_bg, s, row_height_px=35)

        # --- Right Bottom: BROWSER AND CLIPBOARD ---
        self._make_section_header(col_r, "opt_sec_browser_clipboard", bg=bg, scale=s)
        card_browser = GlassCardBox(col_r, padx=2, pady=4, radius=14, parent_bg=bg, min_height=110)
        card_browser.pack(fill=tk.X)

        bi = self.sm.get_browser_integration() if hasattr(self.sm, "get_browser_integration") else self.sm.data.get("browser_integration", {})
        if not isinstance(bi, dict):
            bi = {}
        self.cb_chrome_var = tk.BooleanVar(value=bool(bi.get("chrome", True)))
        self.cb_edge_var = tk.BooleanVar(value=bool(bi.get("edge", True)))
        self.cb_firefox_var = tk.BooleanVar(value=bool(bi.get("firefox", True)))
        self.cb_opera_var = tk.BooleanVar(value=bool(bi.get("opera", False)))
        self.cb_brave_var = tk.BooleanVar(value=bool(bi.get("brave", True)))
        self.cb_other_chromium_var = tk.BooleanVar(value=bool(bi.get("other_chromium", True)))

        chips_grid = tk.Frame(card_browser.body, bg=card_bg)
        chips_grid.pack(fill=tk.X, padx=scale_px(10, scale=s), pady=(scale_px(6, scale=s), scale_px(7, scale=s)))
        chips_grid.columnconfigure(0, weight=1, uniform="bchip")
        chips_grid.columnconfigure(1, weight=1, uniform="bchip")

        chip_gap_half = scale_px(4, scale=s)
        chip_row_gap = scale_px(5, scale=s)
        self._browser_vars = {
            "chrome": self.cb_chrome_var,
            "edge": self.cb_edge_var,
            "firefox": self.cb_firefox_var,
            "opera": self.cb_opera_var,
            "brave": self.cb_brave_var,
            "other_chromium": self.cb_other_chromium_var,
        }
        browser_items = [
            ("chrome", "Google Chrome", self.cb_chrome_var, None),
            ("edge", "Microsoft Edge", self.cb_edge_var, None),
            ("firefox", "Mozilla Firefox", self.cb_firefox_var, None),
            ("opera", "Opera Browser", self.cb_opera_var, None),
            ("brave", "Brave", self.cb_brave_var, None),
            ("other_chromium", tr("opt_chip_other_chromium"), self.cb_other_chromium_var, tr("opt_tip_other_chromium")),
        ]
        self._browser_base_tips: dict[str, str] = {}
        for idx, (bkey, bname, bvar, btip) in enumerate(browser_items):
            r_idx, c_idx = idx // 2, idx % 2
            chip = GlassBrowserChip(
                chips_grid,
                text=bname,
                variable=bvar,
                parent_bg=card_bg,
                height_px=38,
                radius=10,
                dimmed=False,
            )
            chip.grid(
                row=r_idx,
                column=c_idx,
                sticky=tk.EW,
                padx=(0, chip_gap_half) if c_idx == 0 else (chip_gap_half, 0),
                pady=(0, chip_row_gap) if r_idx < 2 else (0, 0),
            )
            self._browser_chips[bkey] = chip
            self._browser_base_tips[bkey] = btip or ""
            self._browser_chip_tips[bkey] = Tooltip(chip, btip or bname)

        # Compact conflict resolution bar (shown ONLY when an HKCU host key points to another app)
        self._breg_conflict_bar = tk.Frame(card_browser.body, bg=card_bg)
        self._breg_conflict_lbl = tk.Label(
            self._breg_conflict_bar,
            text=tr("opt_breg_conflict_banner"),
            bg=card_bg,
            fg="#fbbf24",
            font=dialog_font(11, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(178, scale=s),
        )
        self._breg_conflict_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_use_this_app = RoundedButton(
            self._breg_conflict_bar,
            text=tr("opt_breg_use_this_app"),
            command=self._on_resolve_browser_conflicts,
            kind="ghost",
            height=scale_px(26, scale=s),
            radius=scale_px(8, scale=s),
            padx=scale_px(10, scale=s),
            specular=False,
            hover_rgba=(245, 158, 11, 36),
            fg_color="#fbbf24",
            border_rgba=(245, 158, 11, 140),
            font=dialog_font(11, weight="bold", scale=s),
        )
        self.btn_use_this_app.pack(side=tk.RIGHT, padx=(scale_px(6, scale=s), 0))
        self._breg_conflict_bar_visible = False

        self._card_browser_divider = tk.Frame(card_browser.body, bg=divider, height=1)
        self._card_browser_divider.pack(fill=tk.X, padx=scale_px(10, scale=s))

        self._refresh_browser_reg_statuses(bi)
        init_clip = (
            self.sm.get_monitor_clipboard()
            if hasattr(self.sm, "get_monitor_clipboard")
            else bool(self.sm.data.get("monitor_clipboard", False))
        )
        self.cb_clipboard_var = tk.BooleanVar(value=bool(init_clip))
        clip_row = self._make_switch_row(
            card_browser.body,
            tr("opt_row_clipboard"),
            self.cb_clipboard_var,
            card_bg,
            s,
            wrap_px=scale_px(178, scale=s),
            row_height_px=40,
            command=self._on_clipboard_switch_toggle,
        )
        self.sw_clipboard = getattr(clip_row, "_switch", None)

    def _current_browser_integration_dict(self) -> dict[str, bool]:
        return {k: bool(v.get()) for k, v in self._browser_vars.items()}

    def _refresh_browser_reg_statuses(self, bi: Optional[dict[str, bool]] = None):
        from jpd_core.browser_registry import inspect_browser_registrations

        bi_map = dict(bi) if bi is not None else self._current_browser_integration_dict()
        try:
            statuses = inspect_browser_registrations(bi_map)
        except Exception:
            statuses = {}
        self._browser_reg_statuses = statuses

        has_conflict = False
        for bkey, chip in self._browser_chips.items():
            st = statuses.get(bkey)
            if st is None:
                continue
            if st.status == "registered":
                st_label = tr("opt_breg_registered")
                tip_txt = tr("opt_breg_tip_registered").format(key=st.registry_key, path=st.current_value or st.expected_manifest)
            elif st.status == "conflict":
                has_conflict = True
                st_label = tr("opt_breg_conflict")
                tip_txt = tr("opt_breg_tip_conflict").format(key=st.registry_key, path=st.current_value or "")
            else:
                st_label = tr("opt_breg_not_registered")
                if st.shared_key and not st.enabled and st.current_value:
                    tip_txt = tr("opt_breg_tip_shared_off").format(key=st.registry_key)
                else:
                    tip_txt = tr("opt_breg_tip_not_registered").format(key=st.registry_key)
            base_tip = self._browser_base_tips.get(bkey) or ""
            full_tip = f"{base_tip}\n{tip_txt}" if base_tip else tip_txt
            chip.set_status(st.status, st_label)
            tip_obj = self._browser_chip_tips.get(bkey)
            if tip_obj is not None:
                tip_obj.text = full_tip

        s = self._scale
        if has_conflict and not self._breg_conflict_bar_visible:
            self._breg_conflict_bar.pack(
                before=self._card_browser_divider,
                fill=tk.X,
                padx=scale_px(10, scale=s),
                pady=(0, scale_px(6, scale=s)),
            )
            self._breg_conflict_bar_visible = True
            try:
                self._body_scroller._sync_scroll_state()
            except Exception:
                pass
        elif not has_conflict and self._breg_conflict_bar_visible:
            self._breg_conflict_bar.pack_forget()
            self._breg_conflict_bar_visible = False
            try:
                self._body_scroller._sync_scroll_state()
            except Exception:
                pass

    def _on_resolve_browser_conflicts(self):
        from jpd_core.browser_registry import get_conflicting_keys, sync_browser_registrations

        existing = getattr(self, "_active_conflict_dialog", None)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    existing.top.lift()
                    return
            except Exception:
                pass
        bi_now = self._current_browser_integration_dict()
        conflicts = get_conflicting_keys(bi_now)
        if not conflicts:
            self._refresh_browser_reg_statuses(bi_now)
            return

        def _on_confirmed(accepted: bool):
            self._active_conflict_dialog = None
            if not accepted:
                return
            # Register all currently conflicting keys to THIS app (with .reg backup first).
            # Ensure at least the browsers owning the conflicting keys are registered.
            bi_takeover = dict(self._current_browser_integration_dict())
            for info in conflicts.values():
                owners = list((info or {}).get("browsers") or [])
                if owners and not any(bi_takeover.get(b, False) for b in owners):
                    bi_takeover[owners[0]] = True
                    if owners[0] in self._browser_vars:
                        self._browser_vars[owners[0]].set(True)
            self.last_registry_sync_result = sync_browser_registrations(
                bi_takeover,
                overwrite_conflicts={"*"},
            )
            self._refresh_browser_reg_statuses(bi_takeover)

        self._active_conflict_dialog = BrowserConflictConfirmDialog(
            self.top,
            conflicts=conflicts,
            on_result=_on_confirmed,
        )

    def _on_clipboard_switch_toggle(self):
        if not self.cb_clipboard_var.get():
            return
        # Show explicit privacy consent dialog before allowing clipboard monitoring ON
        existing = getattr(self, "_active_consent_dialog", None)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    existing.top.lift()
                    return
            except Exception:
                pass
        def _on_consent(accepted: bool):
            self._active_consent_dialog = None
            if not accepted:
                try:
                    self.cb_clipboard_var.set(False)
                except Exception:
                    pass
        self._active_consent_dialog = ClipboardConsentDialog(self.top, on_result=_on_consent)

    def _build_tab_file_types(self, bg: str, s: float):
        tab = tk.Frame(self.tab_content, bg=bg)
        self._tab_frames["file_types"] = tab

        self._make_section_header(tab, "opt_sec_ext_autostart", bg=bg, scale=s)

        default_exts = getattr(self.sm, "DEFAULT_FILE_TYPES", "")
        exts_val = str(self.sm.data.get("file_types", default_exts) or "")
        self.exts_var = tk.StringVar(value=exts_val)
        self.exts_box = GlassTextAreaBox(
            tab,
            min_height_px=210,
            radius=12,
            font=dialog_font(12, mono=True, scale=s),
            fill_hex=composite_rgba_hex((0, 0, 0, 52), bg),
            border_hex=self._pal["card_border"],
            fg=THEME["text_primary"],
            parent_bg=bg,
            padx_px=14,
            pady_px=12,
            line_spacing_px=scale_px(6, scale=s),
        )
        self.exts_box.set_text(exts_val)
        self.exts_box.pack(fill=tk.X)
        self.exts_entry = self.exts_box.text
        self._tab_first_focus["file_types"] = self.exts_entry

        tk.Label(
            tab,
            text=tr("opt_exts_hint"),
            bg=bg,
            fg=THEME["text_muted"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(640, scale=s),
        ).pack(anchor=tk.W, pady=(scale_px(6, scale=s), scale_px(4, scale=s)))

        self.lbl_exts_error = tk.Label(
            tab,
            text="",
            bg=bg,
            fg=THEME["danger"],
            font=dialog_font(11, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(640, scale=s),
        )
        # Packed dynamically only when validation fails so valid layout height stays unchanged

        self._sec_exceptions_spacer = tk.Frame(tab, bg=bg, height=scale_px(8, scale=s))
        self._sec_exceptions_spacer.pack(fill=tk.X)

        self._make_section_header(tab, "opt_sec_site_exceptions", bg=bg, scale=s)

        exc_val = str(self.sm.data.get("exceptions", "*.speedtest.net *.fast.com") or "")
        self.exceptions_var = tk.StringVar(value=exc_val)
        self.exceptions_box = GlassInputBox(
            tab,
            textvariable=self.exceptions_var,
            height=38,
            radius=12,
            font=dialog_font(12, mono=True, scale=s),
            parent_bg=bg,
            fill_hex=composite_rgba_hex((0, 0, 0, 52), bg),
            border_hex=self._pal["card_border"],
        )
        self.exceptions_box.pack(fill=tk.X)
        self.exceptions_entry = self.exceptions_box.entry
        try:
            self.exceptions_entry.configure(fg=THEME["text_primary"])
        except Exception:
            pass

        tk.Label(
            tab,
            text=tr("opt_exceptions_hint"),
            bg=bg,
            fg=THEME["text_muted"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(640, scale=s),
        ).pack(anchor=tk.W, pady=(scale_px(6, scale=s), 0))

        self.lbl_exceptions_error = tk.Label(
            tab,
            text="",
            bg=bg,
            fg=THEME["danger"],
            font=dialog_font(11, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(640, scale=s),
        )

        self.exts_entry.bind("<KeyRelease>", lambda _e: self._clear_inline_rule_error_if_valid("file_types"), add="+")
        self.exceptions_entry.bind("<KeyRelease>", lambda _e: self._clear_inline_rule_error_if_valid("exceptions"), add="+")

    def _build_tab_save_to(self, bg: str, card_bg: str, divider: str, s: float):
        tab = tk.Frame(self.tab_content, bg=bg)
        self._tab_frames["save_to"] = tab

        self._make_section_header(tab, "opt_sec_save_category", bg=bg, scale=s)
        card_cats = GlassCardBox(tab, padx=2, pady=5, radius=14, parent_bg=bg, min_height=260)
        card_cats.pack(fill=tk.X, pady=(0, scale_px(16, scale=s)))

        self.cat_path_vars: dict[str, tk.StringVar] = {}
        self.cat_path_fields: dict[str, GlassPathField] = {}
        first_field: Optional[GlassPathField] = None

        n_cats = len(CATEGORY_KEYS)
        for idx, canon_key in enumerate(CATEGORY_KEYS):
            if idx > 0:
                self._add_card_divider(card_cats.body, divider)
            disp_name = get_category_display_name(canon_key)
            pvar = tk.StringVar(value=self.sm.get_category_path(canon_key))
            self.cat_path_vars[canon_key] = pvar

            row_h = scale_px(34 if idx in (0, n_cats - 1) else 39, scale=s)
            row = tk.Frame(card_cats.body, bg=card_bg, height=row_h)
            row.pack(fill=tk.X)
            row.pack_propagate(False)
            inner = tk.Frame(row, bg=card_bg)
            pad_top = scale_px(1 if idx == 0 else (5 if idx == n_cats - 1 else 5), scale=s)
            pad_bot = scale_px(5 if idx == 0 else (1 if idx == n_cats - 1 else 5), scale=s)
            inner.pack(fill=tk.BOTH, expand=True, padx=scale_px(10, scale=s), pady=(pad_top, pad_bot))

            lbl_box = tk.Frame(inner, bg=card_bg, width=scale_px(96, scale=s), height=scale_px(28, scale=s))
            lbl_box.pack(side=tk.LEFT)
            lbl_box.pack_propagate(False)
            tk.Label(
                lbl_box,
                text=disp_name,
                bg=card_bg,
                fg=THEME["text_primary"],
                font=dialog_font(13, scale=s),
                anchor=tk.W,
            ).pack(fill=tk.BOTH, expand=True)

            field = GlassPathField(
                inner,
                textvariable=pvar,
                height_px=28,
                radius=8,
                font=dialog_font(12, mono=True, scale=s),
                parent_bg=card_bg,
            )
            field.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(scale_px(13, scale=s), scale_px(19, scale=s)))
            self.cat_path_fields[canon_key] = field
            if first_field is None:
                first_field = field

            browse_btn = RoundedButton(
                inner,
                text="",
                command=lambda k=canon_key: self._on_browse_category(k),
                kind="secondary",
                icon="folder",
                icon_size=scale_px(14, scale=s),
                width=scale_px(28, scale=s),
                height=scale_px(28, scale=s),
                radius=scale_px(8, scale=s),
                surface_rgba=(255, 255, 255, 18),
                hover_rgba=(255, 255, 255, 28),
                border_rgba=(255, 255, 255, 36),
                specular=False,
                tooltip=tr("opt_browse_tip"),
            )
            browse_btn.pack(side=tk.RIGHT)
            self._browse_btns.append(browse_btn)

        # Backwards-compatible single-category vars synced cleanly with the 7 category vars
        self.cat_var = tk.StringVar(value=self.categories[0])
        initial_canon = get_canonical_category_key(self.categories[0])
        self.path_var = tk.StringVar(value=self.cat_path_vars[initial_canon].get())
        self.path_var.trace_add("write", lambda *_: self._sync_legacy_path_to_map())
        if first_field is not None:
            self._tab_first_focus["save_to"] = first_field

        # Temporary folder
        self._make_section_header(tab, "opt_sec_temp_folder", bg=bg, scale=s)
        card_temp = GlassCardBox(tab, padx=2, pady=4, radius=14, parent_bg=bg, fixed_height=42)
        card_temp.pack(fill=tk.X)

        raw_temp_val = self.sm.data.get("temp_dir", "")
        self.temp_var = tk.StringVar(value=str(raw_temp_val or "").strip())

        trow = tk.Frame(card_temp.body, bg=card_bg, height=scale_px(32, scale=s))
        trow.pack(fill=tk.X)
        trow.pack_propagate(False)
        tinner = tk.Frame(trow, bg=card_bg)
        tinner.pack(fill=tk.BOTH, expand=True, padx=scale_px(10, scale=s), pady=scale_px(2, scale=s))

        self.temp_field = GlassPathField(
            tinner,
            textvariable=self.temp_var,
            height_px=28,
            radius=8,
            font=dialog_font(12, mono=True, scale=s),
            parent_bg=card_bg,
        )
        self.temp_field.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, scale_px(19, scale=s)))
        self.temp_entry = self.temp_field.entry

        self.btn_temp_browse = RoundedButton(
            tinner,
            text="",
            command=self._on_browse_temp,
            kind="secondary",
            icon="folder",
            icon_size=scale_px(14, scale=s),
            width=scale_px(28, scale=s),
            height=scale_px(28, scale=s),
            radius=scale_px(8, scale=s),
            surface_rgba=(255, 255, 255, 18),
            hover_rgba=(255, 255, 255, 28),
            border_rgba=(255, 255, 255, 36),
            specular=False,
            tooltip=tr("opt_browse_tip"),
        )
        self.btn_temp_browse.pack(side=tk.RIGHT)
        self._browse_btns.append(self.btn_temp_browse)

        self.lbl_temp_hint = tk.Label(
            tab,
            text=tr("opt_temp_dir_hint"),
            bg=bg,
            fg=THEME["text_muted"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(640, scale=s),
        )
        self.lbl_temp_hint.pack(anchor=tk.W, pady=(scale_px(6, scale=s), 0))

        self.lbl_temp_error = tk.Label(
            tab,
            text="",
            bg=bg,
            fg=THEME["danger"],
            font=dialog_font(11, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=scale_px(640, scale=s),
        )
        self.temp_entry.bind("<KeyRelease>", lambda _e: self._clear_temp_dir_error_if_valid(), add="+")

    def _build_tab_connection(self, bg: str, s: float):
        tab = tk.Frame(self.tab_content, bg=bg)
        self._tab_frames["connection"] = tab

        self._make_section_header(tab, "opt_sec_conn_type", bg=bg, scale=s)

        conn_types = tr("opt_conn_types")
        if not isinstance(conn_types, (list, tuple)) or len(conn_types) < 3:
            conn_types = [
                "Fast: Ethernet, Wi-Fi, 4G/5G",
                "Medium: 3G, ADSL, busy network",
                "Slow or unstable: VPN, weak signal",
            ]
        self._conn_type_labels = list(conn_types)
        saved_ctype = str(self.sm.data.get("connection_type", "high") or "high").lower()
        ctype_idx = self._CONN_KEYS.index(saved_ctype) if saved_ctype in self._CONN_KEYS else 0
        self.conn_type_var = tk.StringVar(value=self._conn_type_labels[ctype_idx])

        self.conn_type_select = GlassSelectBox(
            tab,
            self.top,
            textvariable=self.conn_type_var,
            values=self._conn_type_labels,
            on_select=lambda _v: self._update_conn_summary(),
            width=676,
            height=40,
            radius=12,
            parent_bg=bg,
        )
        self.conn_type_select.pack(fill=tk.X)
        self.conn_type_combo = self.conn_type_select.compat_proxy()
        self._select_boxes.append(self.conn_type_select)
        self._tab_first_focus["connection"] = self.conn_type_select

        self.lbl_conn_summary = tk.Label(
            tab,
            text="",
            bg=bg,
            fg=THEME["text_muted"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
        )
        self.lbl_conn_summary.pack(anchor=tk.W, pady=(scale_px(6, scale=s), scale_px(14, scale=s)))
        self._update_conn_summary()

        self._make_section_header(tab, "opt_sec_max_conn", bg=bg, scale=s)

        norm_conn = self._normalize_max_connections(self.sm.get_max_connections())
        self.conn_var = tk.StringVar(value=norm_conn)
        self.conn_selector = GlassSegmentedSelector(
            tab,
            values=self.conn_options,
            textvariable=self.conn_var,
            parent_bg=bg,
            pad_px=3,
            btn_height_px=30,
            btn_min_w_px=60,
            container_radius=12,
            item_radius=9,
        )
        self.conn_selector.pack(anchor=tk.W)

        self.lbl_conn_note = tk.Label(
            tab,
            text=tr("opt_conn_note"),
            bg=bg,
            fg=THEME["text_muted"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
        )
        self.lbl_conn_note.pack(anchor=tk.W, pady=(scale_px(6, scale=s), scale_px(14, scale=s)))

        simul_tip_txt = tr("opt_simul_tip")
        self.hdr_max_simul = self._make_section_header(
            tab, "opt_sec_max_simul", bg=bg, scale=s, tooltip_text=simul_tip_txt
        )

        raw_simul = (
            self.sm.get_max_simultaneous_downloads()
            if hasattr(self.sm, "get_max_simultaneous_downloads")
            else self.sm.data.get("max_simultaneous_downloads", 3)
        )
        norm_simul = self._normalize_max_simultaneous(raw_simul)
        self.simul_var = tk.StringVar(value=norm_simul)
        self.simul_selector = GlassSegmentedSelector(
            tab,
            values=self.simul_options,
            textvariable=self.simul_var,
            parent_bg=bg,
            pad_px=3,
            btn_height_px=30,
            btn_min_w_px=52,
            container_radius=12,
            item_radius=9,
        )
        self.simul_selector.pack(anchor=tk.W)
        self._simul_selector_tip = Tooltip(self.simul_selector, simul_tip_txt)

        self.lbl_simul_note = tk.Label(
            tab,
            text=tr("opt_simul_note"),
            bg=bg,
            fg=THEME["text_muted"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
        )
        self.lbl_simul_note.pack(anchor=tk.W, pady=(scale_px(6, scale=s), 0))
        self._simul_note_tip = Tooltip(self.lbl_simul_note, simul_tip_txt)

    def _update_conn_summary(self):
        summaries = tr("opt_conn_summaries")
        if not isinstance(summaries, (list, tuple)) or len(summaries) < 3:
            summaries = [
                "Timeout: 8 s connect / 15 s read · 3 retries · 0.3 s backoff",
                "Timeout: 10 s connect / 30 s read · 5 retries · 0.75 s backoff",
                "Timeout: 15 s connect / 60 s read · 8 retries · 1.5 s backoff",
            ]
        cur = self.conn_type_var.get()
        idx = self._conn_type_labels.index(cur) if cur in self._conn_type_labels else 0
        self.lbl_conn_summary.configure(text=summaries[idx])

    def _step_tab(self, cur_key: str, delta: int):
        if cur_key not in self._tab_order:
            return "break"
        try:
            mark_focus_visible(self.top, True)
        except Exception:
            pass
        nxt = self._tab_order[(self._tab_order.index(cur_key) + delta) % len(self._tab_order)]
        self.select_tab(nxt, move_focus=True)
        return "break"

    def select_tab(self, tab_key: str, move_focus: bool = False):
        if tab_key not in self._tab_frames:
            return
        for box in self._select_boxes:
            try:
                if box.is_popup_open():
                    box.close_popup()
            except Exception:
                pass
        self._active_tab = tab_key
        for k, fr in self._tab_frames.items():
            if k == tab_key:
                fr.pack(fill=tk.BOTH, expand=True)
            else:
                fr.pack_forget()
        for k, btn in self._tab_buttons.items():
            btn.set_active(k == tab_key)
        if move_focus and tab_key in self._tab_buttons:
            try:
                self._tab_buttons[tab_key].focus_set()
            except Exception:
                pass

    def _sync_legacy_path_to_map(self):
        if self._syncing_cat_path:
            return
        self._syncing_cat_path = True
        try:
            canon = get_canonical_category_key(self.cat_var.get())
            if canon in self.cat_path_vars:
                self.cat_path_vars[canon].set(self.path_var.get())
        finally:
            self._syncing_cat_path = False

    def _on_cat_change(self, event=None):
        self._syncing_cat_path = True
        try:
            canon = get_canonical_category_key(self.cat_var.get())
            if canon in self.cat_path_vars:
                self.path_var.set(self.cat_path_vars[canon].get())
        finally:
            self._syncing_cat_path = False

    def _on_browse_category(self, canon_key: str):
        try:
            self.top.grab_release()
        except Exception:
            pass
        cur = self.cat_path_vars[canon_key].get().strip() or os.path.expanduser("~/Downloads")
        chosen = filedialog.askdirectory(parent=self.top, initialdir=cur, title=tr("opt_browse_cat_title"))
        try:
            self.top.grab_set()
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass
        if chosen:
            chosen = os.path.abspath(chosen)
            self.cat_path_vars[canon_key].set(chosen)
            if get_canonical_category_key(self.cat_var.get()) == canon_key:
                self._syncing_cat_path = True
                try:
                    self.path_var.set(chosen)
                finally:
                    self._syncing_cat_path = False

    def _on_browse(self):
        canon = get_canonical_category_key(self.cat_var.get())
        self._on_browse_category(canon)

    def _on_browse_temp(self):
        try:
            self.top.grab_release()
        except Exception:
            pass
        initial = self.temp_var.get().strip() or os.path.expanduser("~/AppData/Local/Temp")
        chosen = filedialog.askdirectory(parent=self.top, initialdir=initial, title=tr("opt_browse_temp_title"))
        try:
            self.top.grab_set()
            self.top.lift()
            self.top.focus_force()
        except Exception:
            pass
        if chosen:
            self.temp_var.set(os.path.abspath(chosen))
            self._clear_temp_dir_error_if_valid()

    def _focus_first_widget(self):
        active_btn = self._tab_buttons.get(self._active_tab)
        if active_btn is not None:
            set_programmatic_focus(self.top, active_btn)

    def _handle_escape(self):
        for box in self._select_boxes:
            try:
                if box.is_popup_open():
                    box.close_popup()
                    return
            except Exception:
                pass
        self._on_cancel()

    def _handle_enter(self):
        self._on_save()

    def _on_options_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.top:
            return
        vars_to_clean: list[Any] = []
        for attr in (
            "cb_startup_var",
            "cb_close_tray_var",
            "cb_start_minimized_var",
            "cb_sound_var",
            "cb_confirm_del_var",
            "cb_autoclose_progress_var",
            "cb_show_complete_var",
            "lang_var",
            "cb_reduced_motion_var",
            "cb_opaque_mode_var",
            "cb_chrome_var",
            "cb_edge_var",
            "cb_firefox_var",
            "cb_opera_var",
            "cb_brave_var",
            "cb_clipboard_var",
            "exts_var",
            "exceptions_var",
            "cat_var",
            "path_var",
            "temp_var",
            "conn_type_var",
            "conn_var",
            "simul_var",
        ):
            v = getattr(self, attr, None)
            if v is not None:
                vars_to_clean.append(v)
        for v in getattr(self, "cat_path_vars", {}).values():
            vars_to_clean.append(v)
        for v in vars_to_clean:
            try:
                for mode, cb_name in list(v.trace_info()):
                    try:
                        v.trace_remove(mode, cb_name)
                    except Exception:
                        pass
            except Exception:
                pass

    def _close_modal(self):
        """Releases modal grab, restores parent keyboard focus, frees widget PhotoImages, and destroys the dialog."""
        consent = getattr(self, "_active_consent_dialog", None)
        if consent is not None:
            self._active_consent_dialog = None
            try:
                consent._on_cancel()
            except Exception:
                pass
        conflict_dlg = getattr(self, "_active_conflict_dialog", None)
        if conflict_dlg is not None:
            self._active_conflict_dialog = None
            try:
                conflict_dlg._on_cancel()
            except Exception:
                pass
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            if hasattr(self, "_timers") and self._timers:
                self._timers.cancel_all()
        except Exception:
            pass
        try:
            for sb in getattr(self, "_select_boxes", ()):
                if hasattr(sb, "close_popup"):
                    sb.close_popup()
        except Exception:
            pass
        try:
            self._ipc_dot_photo = None
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.parent is not None and self.parent.winfo_exists() and self.parent.winfo_viewable():
                self.parent.focus_set()
        except Exception:
            pass
        try:
            self.top.destroy()
        except Exception:
            pass
        self.on_save_callback = None
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass

    def _on_cancel(self):
        self._close_modal()

    def _format_rule_validation_error(self, kind: str, errors: list[tuple[str, str]]) -> str:
        if not errors:
            return ""
        shown_tokens = ", ".join(tok for tok, _code in errors[:3])
        if len(errors) > 3:
            shown_tokens += ", ..."
        first_code = errors[0][1]
        if kind == "file_types":
            if first_code == "bare_wildcard":
                return tr("opt_err_file_types_bare", tokens=shown_tokens)
            if first_code in ("path_not_allowed", "full_url_not_allowed"):
                return tr("opt_err_file_types_path", tokens=shown_tokens)
            return tr("opt_err_file_types_invalid", tokens=shown_tokens)
        if first_code == "bare_wildcard":
            return tr("opt_err_exceptions_bare", tokens=shown_tokens)
        if first_code in ("full_url_not_allowed", "path_not_allowed"):
            return tr("opt_err_exceptions_url", tokens=shown_tokens)
        return tr("opt_err_exceptions_invalid", tokens=shown_tokens)

    def _set_inline_rule_error(self, kind: str, message: str) -> None:
        s = getattr(self, "_scale", 1.0)
        if kind == "file_types":
            lbl = getattr(self, "lbl_exts_error", None)
            anchor_before = getattr(self, "_sec_exceptions_spacer", None)
        else:
            lbl = getattr(self, "lbl_exceptions_error", None)
            anchor_before = None
        if lbl is None:
            return
        lbl.config(text=message)
        if message:
            if not lbl.winfo_manager():
                pack_kw: dict[str, Any] = {"anchor": tk.W, "pady": (scale_px(4, scale=s), 0)}
                if anchor_before is not None:
                    pack_kw["before"] = anchor_before
                lbl.pack(**pack_kw)
        else:
            if lbl.winfo_manager():
                lbl.pack_forget()
        try:
            if hasattr(self, "_body_scroller") and self._body_scroller:
                self._body_scroller._sync_scroll_state()
        except Exception:
            pass

    def _clear_inline_rule_error_if_valid(self, kind: str) -> None:
        from jpd_core.rules import validate_exceptions_input, validate_file_types_input

        if kind == "file_types":
            if not getattr(self, "lbl_exts_error", None) or not self.lbl_exts_error.cget("text"):
                return
            ok, errs = validate_file_types_input(self.exts_box.get_text())
            self._set_inline_rule_error("file_types", "" if ok else self._format_rule_validation_error("file_types", errs))
        else:
            if not getattr(self, "lbl_exceptions_error", None) or not self.lbl_exceptions_error.cget("text"):
                return
            ok, errs = validate_exceptions_input(self.exceptions_var.get())
            self._set_inline_rule_error("exceptions", "" if ok else self._format_rule_validation_error("exceptions", errs))

    def _validate_file_types_tab(self) -> tuple[bool, Any]:
        from jpd_core.rules import validate_exceptions_input, validate_file_types_input

        ok_ft, errs_ft = validate_file_types_input(self.exts_box.get_text())
        ok_ex, errs_ex = validate_exceptions_input(self.exceptions_var.get())
        self._set_inline_rule_error("file_types", "" if ok_ft else self._format_rule_validation_error("file_types", errs_ft))
        self._set_inline_rule_error("exceptions", "" if ok_ex else self._format_rule_validation_error("exceptions", errs_ex))
        if not ok_ft:
            return False, self.exts_entry
        if not ok_ex:
            return False, self.exceptions_entry
        return True, None

    def _format_temp_dir_error(self, code: str) -> str:
        mapping = {
            "invalid_path": "opt_err_temp_invalid",
            "not_a_directory": "opt_err_temp_not_dir",
            "reparse_point": "opt_err_temp_reparse",
            "not_creatable": "opt_err_temp_not_creatable",
            "not_writable": "opt_err_temp_not_writable",
            "insufficient_space": "opt_err_temp_no_space",
        }
        return tr(mapping.get(code, "opt_err_temp_invalid"))

    def _set_inline_temp_error(self, message: str) -> None:
        s = getattr(self, "_scale", 1.0)
        lbl = getattr(self, "lbl_temp_error", None)
        hint = getattr(self, "lbl_temp_hint", None)
        if lbl is None:
            return
        lbl.config(text=message)
        if message:
            if hint is not None and hint.winfo_manager():
                hint.pack_forget()
            if not lbl.winfo_manager():
                lbl.pack(anchor=tk.W, pady=(scale_px(6, scale=s), 0))
        else:
            if lbl.winfo_manager():
                lbl.pack_forget()
            if hint is not None and not hint.winfo_manager():
                hint.pack(anchor=tk.W, pady=(scale_px(6, scale=s), 0))
        try:
            if hasattr(self, "_body_scroller") and self._body_scroller:
                self._body_scroller._sync_scroll_state()
        except Exception:
            pass

    def _clear_temp_dir_error_if_valid(self) -> None:
        lbl = getattr(self, "lbl_temp_error", None)
        if lbl is None or not lbl.cget("text"):
            return
        from jpd_core.security import validate_temp_dir

        ok, code, _detail = validate_temp_dir(self.temp_var.get().strip())
        self._set_inline_temp_error("" if ok else self._format_temp_dir_error(code))

    def _validate_save_to_tab(self) -> tuple[bool, Any]:
        from jpd_core.security import validate_temp_dir

        ok, code, _detail = validate_temp_dir(self.temp_var.get().strip())
        self._set_inline_temp_error("" if ok else self._format_temp_dir_error(code))
        if not ok:
            return False, self.temp_entry
        return True, None

    def _on_save(self):
        consent = getattr(self, "_active_consent_dialog", None)
        if consent is not None:
            try:
                if consent.top.winfo_exists():
                    consent.top.lift()
                    return
            except Exception:
                self._active_consent_dialog = None
        conflict_dlg = getattr(self, "_active_conflict_dialog", None)
        if conflict_dlg is not None:
            try:
                if conflict_dlg.top.winfo_exists():
                    conflict_dlg.top.lift()
                    return
            except Exception:
                self._active_conflict_dialog = None
        ok_rules, bad_widget = self._validate_file_types_tab()
        if not ok_rules:
            self.select_tab("file_types", move_focus=False)
            try:
                self.top.update_idletasks()
                if hasattr(self, "_body_scroller") and self._body_scroller:
                    self._body_scroller._sync_scroll_state()
                if bad_widget is not None:
                    bad_widget.focus_set()
            except Exception:
                pass
            return

        ok_temp, bad_temp_w = self._validate_save_to_tab()
        if not ok_temp:
            self.select_tab("save_to", move_focus=False)
            try:
                self.top.update_idletasks()
                if hasattr(self, "_body_scroller") and self._body_scroller:
                    self._body_scroller._sync_scroll_state()
                if bad_temp_w is not None:
                    bad_temp_w.focus_set()
            except Exception:
                pass
            return

        from contextlib import nullcontext
        lock_ctx = self.sm.locked() if hasattr(self.sm, "locked") else nullcontext()
        chosen_l = self.lang_var.get().strip().lower()
        new_lang = "en" if "english" in chosen_l else "id"
        with lock_ctx:
            # Save all 7 category folders cleanly
            for canon_cat, pvar in self.cat_path_vars.items():
                p = pvar.get().strip()
                if p:
                    self.sm.set_category_path(canon_cat, os.path.abspath(p))

            # Save normalized max parallel connections
            try:
                val = int(self._normalize_max_connections(self.conn_var.get()))
                self.sm.set_max_connections(val)
            except Exception:
                pass

            # Save normalized max simultaneous downloads (1..5)
            try:
                val_sim = int(self._normalize_max_simultaneous(self.simul_var.get()))
                if hasattr(self.sm, "set_max_simultaneous_downloads"):
                    self.sm.set_max_simultaneous_downloads(val_sim)
                else:
                    self.sm.data["max_simultaneous_downloads"] = val_sim
            except Exception:
                pass

            # Save connection type preset key ("high" / "medium" / "low")
            try:
                chosen_ct = self.conn_type_var.get()
                ct_idx = self._conn_type_labels.index(chosen_ct) if chosen_ct in self._conn_type_labels else 0
                self.sm.data["connection_type"] = self._CONN_KEYS[ct_idx]
            except Exception:
                self.sm.data["connection_type"] = "high"

            # Save browser integration, autorun, tray, appearance, and system settings
            try:
                self.sm.set_language(new_lang)
                prev_bi = self.sm.data.get("browser_integration")
                bi_out = dict(prev_bi) if isinstance(prev_bi, dict) else {}
                bi_out.update({
                    "chrome": bool(self.cb_chrome_var.get()),
                    "edge": bool(self.cb_edge_var.get()),
                    "firefox": bool(self.cb_firefox_var.get()),
                    "opera": bool(self.cb_opera_var.get()),
                    "brave": bool(self.cb_brave_var.get()),
                    "other_chromium": bool(self.cb_other_chromium_var.get()),
                })
                self.sm.data["browser_integration"] = bi_out
                prev_startup = self.sm.get_autorun_startup()
                new_startup = bool(self.cb_startup_var.get())
                if new_startup != prev_startup or new_startup:
                    self.sm.set_autorun_startup(new_startup)
                else:
                    self.sm.data["autorun_startup"] = False
                self.sm.set_close_to_tray(bool(self.cb_close_tray_var.get()))
                self.sm.set_start_minimized(bool(self.cb_start_minimized_var.get()))
                self.sm.set_play_sound_on_complete(bool(self.cb_sound_var.get()))
                self.sm.set_confirm_on_delete(bool(self.cb_confirm_del_var.get()))
                self.sm.set_autoclose_progress(bool(self.cb_autoclose_progress_var.get()))
                self.sm.set_show_complete_dialog(bool(self.cb_show_complete_var.get()))
                self.sm.data["monitor_clipboard"] = bool(self.cb_clipboard_var.get())
                self.sm.data["reduced_motion"] = bool(self.cb_reduced_motion_var.get())
                self.sm.data["opaque_mode"] = bool(self.cb_opaque_mode_var.get())
                self.sm.data["file_types"] = self.exts_box.get_text()
                self.sm.data["exceptions"] = self.exceptions_var.get().strip()
                raw_td = self.temp_var.get().strip()
                self.sm.data["temp_dir"] = os.path.abspath(raw_td) if raw_td else ""
                self.sm._save()
                try:
                    from jpd_core.browser_registry import sync_browser_registrations

                    self.last_registry_sync_result = sync_browser_registrations(bi_out)
                except Exception:
                    pass
            except Exception:
                pass

        try:
            if self.on_save_callback:
                self.on_save_callback(new_lang)
        except Exception:
            pass

        self._close_modal()
