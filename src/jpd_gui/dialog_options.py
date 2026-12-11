"""OptionsDialog: Liquid Glass 4-tab settings modal."""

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
    GlassHelpBadge,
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

from jpd_gui.dialog_complete import DownloadCompleteDialog
from jpd_gui.dialog_info import DownloadInfoDialog
from jpd_gui.dialog_common import get_dpi_scale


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
        on_open_extension_guide: Optional[Callable[[Any], Any]] = None,
        on_open_feedback: Optional[Callable[[Any], Any]] = None,
        on_open_whats_new: Optional[Callable[[Any], Any]] = None,
        on_install_update: Optional[Callable[[Any], Any]] = None,
    ):
        self.parent = parent
        self.sm = settings_mgr or settings_manager or settings
        self.on_save_callback = on_save_callback
        self.on_open_extension_guide = on_open_extension_guide
        self.on_open_feedback = on_open_feedback
        self.on_open_whats_new = on_open_whats_new
        self.on_install_update = on_install_update
        self._help_badges: list[GlassHelpBadge] = []
        self._pending_update_result: Optional[Any] = None
        self._update_check_busy: bool = False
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
        help_text: str = "",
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
        badge_tip = help_text or tooltip_text
        if badge_tip:
            badge = GlassHelpBadge(hdr, badge_tip, parent_bg=bg, size_px=14, scale=scale)
            badge.pack(side=tk.LEFT, padx=(scale_px(6, scale=scale), 0), anchor=tk.CENTER)
            hdr._help_badge = badge  # type: ignore[attr-defined]
            self._help_badges.append(badge)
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
        help_text: str = "",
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

        # Pack the right-side switch FIRST so wide labels/hints can never clip the toggle switch
        sw = GlassSwitch(inner, variable=variable, command=command, parent_bg=card_bg, dimmed=dimmed)
        sw.pack(side=tk.RIGHT, padx=(scale_px(6, scale=scale), 0), anchor=tk.CENTER)
        row._switch = sw  # type: ignore[attr-defined]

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
        if help_text:
            title_line = tk.Frame(left, bg=card_bg)
            title_line.pack(anchor=tk.W, fill=tk.X)
            lbl = tk.Label(title_line, **lbl_kw)
            lbl.pack(side=tk.LEFT, anchor=tk.W)
            badge = GlassHelpBadge(title_line, help_text, parent_bg=card_bg, size_px=14, scale=scale)
            badge.pack(side=tk.LEFT, padx=(scale_px(5, scale=scale), 0), anchor=tk.CENTER)
            row._help_badge = badge  # type: ignore[attr-defined]
            self._help_badges.append(badge)
        else:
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
        tab_body_h = scale_px(554, scale=s)
        dlg_h = scale_px(708, scale=s)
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
        if getattr(self, "btn_ext_guide", None) is not None:
            explicit_widgets.append(self.btn_ext_guide)
        if getattr(self, "btn_check_update", None) is not None:
            explicit_widgets.append(self.btn_check_update)
        if getattr(self, "btn_feedback", None) is not None:
            explicit_widgets.append(self.btn_feedback)
        if getattr(self, "btn_whats_new", None) is not None:
            explicit_widgets.append(self.btn_whats_new)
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
        card_startup.pack(fill=tk.X, pady=(0, scale_px(10, scale=s)))

        self.cb_startup_var = tk.BooleanVar(value=self.sm.get_autorun_startup())
        self.cb_close_tray_var = tk.BooleanVar(value=self.sm.get_close_to_tray())
        self.cb_start_minimized_var = tk.BooleanVar(value=self.sm.get_start_minimized())

        self._make_switch_row(
            card_startup.body,
            tr("opt_row_autorun"),
            self.cb_startup_var,
            card_bg,
            s,
            help_text=tr("opt_help_autorun"),
            row_height_px=34,
        )
        self._add_card_divider(card_startup.body, divider)
        self._make_switch_row(
            card_startup.body,
            tr("opt_row_close_tray"),
            self.cb_close_tray_var,
            card_bg,
            s,
            hint_text=tr("opt_hint_close_tray"),
            help_text=tr("opt_help_close_tray"),
            row_height_px=42,
        )
        self._add_card_divider(card_startup.body, divider)
        self._make_switch_row(
            card_startup.body,
            tr("opt_row_start_min"),
            self.cb_start_minimized_var,
            card_bg,
            s,
            help_text=tr("opt_help_start_min"),
            row_height_px=34,
        )

        # --- Left Bottom: NOTIFICATIONS AND DIALOGS ---
        self._make_section_header(col_l, "opt_sec_notifications", bg=bg, scale=s)
        card_notif = GlassCardBox(col_l, padx=2, pady=4, radius=14, parent_bg=bg, min_height=140)
        card_notif.pack(fill=tk.X, pady=(0, scale_px(10, scale=s)))

        self.cb_sound_var = tk.BooleanVar(value=self.sm.get_play_sound_on_complete())
        self.cb_confirm_del_var = tk.BooleanVar(value=self.sm.get_confirm_on_delete())
        self.cb_autoclose_progress_var = tk.BooleanVar(value=self.sm.get_autoclose_progress())
        self.cb_show_complete_var = tk.BooleanVar(value=self.sm.get_show_complete_dialog())
        self.cb_notify_download_var = tk.BooleanVar(
            value=self.sm.get_notify_download_events() if hasattr(self.sm, "get_notify_download_events") else True
        )
        self.cb_notify_tray_var = tk.BooleanVar(
            value=self.sm.get_notify_system_tray() if hasattr(self.sm, "get_notify_system_tray") else True
        )

        self._make_switch_row(
            card_notif.body,
            tr("opt_row_sound"),
            self.cb_sound_var,
            card_bg,
            s,
            help_text=tr("opt_help_sound"),
            row_height_px=34,
        )
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(
            card_notif.body,
            tr("opt_row_confirm_del"),
            self.cb_confirm_del_var,
            card_bg,
            s,
            help_text=tr("opt_help_confirm_del"),
            row_height_px=36,
        )
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(
            card_notif.body,
            tr("opt_row_autoclose"),
            self.cb_autoclose_progress_var,
            card_bg,
            s,
            help_text=tr("opt_help_autoclose"),
            row_height_px=36,
        )
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(
            card_notif.body,
            tr("opt_row_show_complete"),
            self.cb_show_complete_var,
            card_bg,
            s,
            help_text=tr("opt_help_show_complete"),
            row_height_px=34,
        )
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(
            card_notif.body,
            tr("opt_row_notify_download"),
            self.cb_notify_download_var,
            card_bg,
            s,
            help_text=tr("opt_help_notify_download"),
            row_height_px=34,
        )
        self._add_card_divider(card_notif.body, divider)
        self._make_switch_row(
            card_notif.body,
            tr("opt_row_notify_tray"),
            self.cb_notify_tray_var,
            card_bg,
            s,
            hint_text=tr("opt_hint_notify_tray"),
            help_text=tr("opt_help_notify_tray"),
            row_height_px=42,
        )

        # --- Left Extra: APP UPDATES ---
        from jpd_core.updater import APP_VERSION

        self._make_section_header(col_l, "opt_sec_updates", bg=bg, scale=s)
        card_upd = GlassCardBox(col_l, padx=2, pady=4, radius=14, parent_bg=bg, min_height=76)
        card_upd.pack(fill=tk.X)

        self.cb_auto_update_var = tk.BooleanVar(
            value=self.sm.get_auto_update_enabled() if hasattr(self.sm, "get_auto_update_enabled") else True
        )
        self._make_switch_row(
            card_upd.body,
            tr("opt_row_auto_update"),
            self.cb_auto_update_var,
            card_bg,
            s,
            hint_text=tr("opt_hint_auto_update"),
            help_text=tr("opt_help_auto_update"),
            row_height_px=40,
        )
        self._add_card_divider(card_upd.body, divider)
        upd_row = tk.Frame(card_upd.body, bg=card_bg, height=scale_px(36, scale=s))
        upd_row.pack(fill=tk.X)
        upd_row.pack_propagate(False)
        upd_inner = tk.Frame(upd_row, bg=card_bg)
        upd_inner.pack(fill=tk.BOTH, expand=True, padx=scale_px(10, scale=s))

        self.lbl_update_status = tk.Label(
            upd_inner,
            text=tr("opt_update_ver", version=APP_VERSION),
            bg=card_bg,
            fg=THEME["text_secondary"],
            font=dialog_font(11, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
        )
        self.lbl_update_status.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.btn_check_update = RoundedButton(
            upd_inner,
            text=tr("opt_btn_check_update"),
            command=self._on_check_updates_clicked,
            kind="ghost",
            height=scale_px(26, scale=s),
            radius=scale_px(8, scale=s),
            padx=scale_px(10, scale=s),
            specular=False,
            hover_rgba=(86, 204, 242, 34),
            fg_color=THEME["accent_glow"],
            border_rgba=(86, 204, 242, 110),
            font=dialog_font(11, weight="bold", scale=s),
        )
        self.btn_check_update.pack(side=tk.RIGHT, padx=(scale_px(6, scale=s), 0))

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

        self._make_switch_row(
            card_app.body,
            tr("opt_row_reduce_motion"),
            self.cb_reduced_motion_var,
            card_bg,
            s,
            help_text=tr("opt_help_reduce_motion"),
            row_height_px=35,
        )
        self._add_card_divider(card_app.body, divider)
        self._make_switch_row(
            card_app.body,
            tr("opt_row_opaque"),
            self.cb_opaque_mode_var,
            card_bg,
            s,
            help_text=tr("opt_help_opaque"),
            row_height_px=35,
        )

        # --- Right Bottom: BROWSER AND CLIPBOARD ---
        self._make_section_header(col_r, "opt_sec_browser_clipboard", bg=bg, scale=s, help_text=tr("opt_help_browser"))
        card_browser = GlassCardBox(col_r, padx=2, pady=4, radius=14, parent_bg=bg, min_height=110)
        card_browser.pack(fill=tk.X, pady=(0, scale_px(10, scale=s)))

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
            help_text=tr("opt_help_clipboard"),
            wrap_px=scale_px(220, scale=s),
            row_height_px=38,
            command=self._on_clipboard_switch_toggle,
        )
        self.sw_clipboard = getattr(clip_row, "_switch", None)

        self._add_card_divider(card_browser.body, divider)
        ext_guide_row = tk.Frame(card_browser.body, bg=card_bg, height=scale_px(38, scale=s))
        ext_guide_row.pack(fill=tk.X)
        ext_guide_row.pack_propagate(False)
        eg_inner = tk.Frame(ext_guide_row, bg=card_bg)
        eg_inner.pack(fill=tk.BOTH, expand=True, padx=scale_px(10, scale=s))
        self.lbl_ext_guide_row = tk.Label(
            eg_inner,
            text=tr("opt_row_ext_guide"),
            bg=card_bg,
            fg=THEME["text_primary"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
        )
        self.lbl_ext_guide_row.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_ext_guide = RoundedButton(
            eg_inner,
            text=tr("opt_btn_ext_guide"),
            command=self._on_open_extension_guide,
            kind="ghost",
            height=scale_px(26, scale=s),
            radius=scale_px(8, scale=s),
            padx=scale_px(10, scale=s),
            specular=False,
            hover_rgba=(86, 204, 242, 34),
            fg_color=THEME["accent_glow"],
            border_rgba=(86, 204, 242, 110),
            font=dialog_font(11, weight="bold", scale=s),
        )
        self.btn_ext_guide.pack(side=tk.RIGHT, padx=(scale_px(6, scale=s), 0))

        # --- Right Extra: HELP & FEEDBACK (Hybrid Feedback + What's New) ---
        self._make_section_header(col_r, "opt_sec_help_feedback", bg=bg, scale=s)
        card_fb = GlassCardBox(col_r, padx=2, pady=4, radius=14, parent_bg=bg, fixed_height=44)
        card_fb.pack(fill=tk.X)

        fb_row = tk.Frame(card_fb.body, bg=card_bg, height=scale_px(34, scale=s))
        fb_row.pack(fill=tk.X)
        fb_row.pack_propagate(False)
        fb_inner = tk.Frame(fb_row, bg=card_bg)
        fb_inner.pack(fill=tk.BOTH, expand=True, padx=scale_px(10, scale=s))

        self.btn_feedback = RoundedButton(
            fb_inner,
            text=tr("opt_btn_feedback"),
            command=self._on_open_feedback,
            kind="ghost",
            height=scale_px(26, scale=s),
            radius=scale_px(8, scale=s),
            padx=scale_px(10, scale=s),
            specular=False,
            hover_rgba=(86, 204, 242, 34),
            fg_color=THEME["accent_glow"],
            border_rgba=(86, 204, 242, 110),
            font=dialog_font(11, weight="bold", scale=s),
        )
        self.btn_feedback.pack(side=tk.LEFT, anchor=tk.CENTER)

        self.btn_whats_new = RoundedButton(
            fb_inner,
            text=tr("opt_btn_whats_new"),
            command=self._on_open_whats_new,
            kind="ghost",
            height=scale_px(26, scale=s),
            radius=scale_px(8, scale=s),
            padx=scale_px(10, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 20),
            fg_color=THEME["text_primary"],
            border_rgba=(255, 255, 255, 42),
            font=dialog_font(11, semibold=True, scale=s),
        )
        self.btn_whats_new.pack(side=tk.RIGHT, anchor=tk.CENTER)

    def _on_check_updates_clicked(self):
        if self._update_check_busy:
            return
        if self._pending_update_result is not None and getattr(self._pending_update_result, "update_available", False):
            self._start_manual_update_install(self._pending_update_result)
            return

        self._update_check_busy = True
        try:
            self.lbl_update_status.configure(text=tr("opt_update_checking"), fg=THEME["text_secondary"])
            self.btn_check_update.configure(state="disabled")
        except Exception:
            pass

        import threading

        def _worker():
            from jpd_core.updater import APP_VERSION, check_for_updates

            res = check_for_updates(APP_VERSION)

            def _apply():
                self._update_check_busy = False
                try:
                    if not self.top.winfo_exists():
                        return
                except Exception:
                    return
                try:
                    self.btn_check_update.configure(state="normal")
                    if not res.ok:
                        self.lbl_update_status.configure(
                            text=tr("opt_update_error", err=res.error[:40]),
                            fg=THEME["danger"],
                        )
                        return
                    if res.update_available:
                        self._pending_update_result = res
                        self.lbl_update_status.configure(
                            text=tr("opt_update_available", version=res.latest_version),
                            fg=THEME["success"],
                        )
                        self.btn_check_update.configure(text=tr("opt_btn_install_update", version=res.latest_version))
                    else:
                        self._pending_update_result = None
                        self.lbl_update_status.configure(
                            text=tr("opt_update_latest", version=res.current_version),
                            fg=THEME["success"],
                        )
                        self.btn_check_update.configure(text=tr("opt_btn_check_update"))
                except Exception:
                    pass

            try:
                if self.top.winfo_exists():
                    self.top.after(0, _apply)
            except Exception:
                self._update_check_busy = False

        threading.Thread(target=_worker, daemon=True).start()

    def _start_manual_update_install(self, res: Any):
        from jpd_core.updater import can_self_update_install

        if not can_self_update_install():
            try:
                self.lbl_update_status.configure(text=tr("opt_update_dev_note"), fg=THEME["text_muted"])
            except Exception:
                pass
            return

        if callable(self.on_install_update):
            self._update_check_busy = True
            try:
                self.btn_check_update.configure(state="disabled")
                self.lbl_update_status.configure(
                    text=tr("opt_update_downloading", version=res.latest_version, pct=0),
                    fg=THEME["accent_glow"],
                )
            except Exception:
                pass

            def _on_prog(done: int, total: int):
                pct = int((done * 100) / total) if total > 0 else 0
                try:
                    if self.top.winfo_exists():
                        self.top.after(
                            0,
                            lambda p=pct: self.lbl_update_status.configure(
                                text=tr("opt_update_downloading", version=res.latest_version, pct=p),
                                fg=THEME["accent_glow"],
                            ),
                        )
                except Exception:
                    pass

            self.on_install_update(res, _on_prog)

    def _on_open_extension_guide(self):
        if callable(self.on_open_extension_guide):
            try:
                self.on_open_extension_guide(self.top)
                return
            except TypeError:
                self.on_open_extension_guide()
                return
        from jpd_gui.dialogs import ExtensionInstallGuideDialog

        ExtensionInstallGuideDialog(self.top)

    def _on_open_feedback(self):
        if callable(self.on_open_feedback):
            try:
                self.on_open_feedback(self.top)
                return
            except TypeError:
                self.on_open_feedback()
                return
        from jpd_gui.dialogs import FeedbackDialog

        FeedbackDialog(self.top)

    def _on_open_whats_new(self):
        if callable(self.on_open_whats_new):
            try:
                self.on_open_whats_new(self.top)
                return
            except TypeError:
                self.on_open_whats_new()
                return
        from jpd_gui.dialogs import WhatsNewDialog

        WhatsNewDialog(self.top)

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

        self._make_section_header(tab, "opt_sec_ext_autostart", bg=bg, scale=s, help_text=tr("opt_help_file_types"))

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

        self._make_section_header(tab, "opt_sec_site_exceptions", bg=bg, scale=s, help_text=tr("opt_help_exceptions"))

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

        self._make_section_header(tab, "opt_sec_save_category", bg=bg, scale=s, help_text=tr("opt_help_save_category"))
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
        self._make_section_header(tab, "opt_sec_temp_folder", bg=bg, scale=s, help_text=tr("opt_help_temp_folder"))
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

        self._make_section_header(tab, "opt_sec_conn_type", bg=bg, scale=s, help_text=tr("opt_help_conn_type"))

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

        self._make_section_header(tab, "opt_sec_max_conn", bg=bg, scale=s, help_text=tr("opt_help_max_conn"))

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
            tab, "opt_sec_max_simul", bg=bg, scale=s, tooltip_text=simul_tip_txt, help_text=tr("opt_help_max_simul")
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
                if hasattr(self.sm, "set_notify_download_events"):
                    self.sm.set_notify_download_events(bool(self.cb_notify_download_var.get()))
                else:
                    self.sm.data["notify_download_events"] = bool(self.cb_notify_download_var.get())
                if hasattr(self.sm, "set_notify_system_tray"):
                    self.sm.set_notify_system_tray(bool(self.cb_notify_tray_var.get()))
                else:
                    self.sm.data["notify_system_tray"] = bool(self.cb_notify_tray_var.get())
                if hasattr(self.sm, "set_auto_update_enabled"):
                    self.sm.set_auto_update_enabled(bool(self.cb_auto_update_var.get()))
                else:
                    self.sm.data["auto_update_enabled"] = bool(self.cb_auto_update_var.get())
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
