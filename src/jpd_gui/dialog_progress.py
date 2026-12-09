"""DownloadProgressDialog: Liquid Glass 3-tab download progress modal."""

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
from jpd_gui.dialog_consent import (
    BrowserConflictConfirmDialog,
    ClipboardConsentDialog,
    ProgressCloseConfirmDialog,
)

from jpd_gui.dialog_complete import DownloadCompleteDialog
from jpd_gui.dialog_info import DownloadInfoDialog
from jpd_gui.dialog_common import get_dpi_scale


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
        self.top.protocol("WM_DELETE_WINDOW", self._on_user_close_request)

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

    def _on_user_close_request(self):
        """Handles clicking the window close (X) button: prompts when a download is actively running."""
        if getattr(self, "_closed", False):
            return
        cur_state = getattr(self, "_state_key", "receiving")
        if self.preview_demo or cur_state in ("completed", "paused", "failed"):
            self.close()
            return
        existing = getattr(self, "_close_confirm_dlg", None)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    existing.top.lift()
                    return
            except Exception:
                self._close_confirm_dlg = None

        def _on_choice(choice: str):
            self._close_confirm_dlg = None
            if choice == "background":
                self.close()
            elif choice == "stop":
                cb_pause = self.on_pause
                if cb_pause:
                    try:
                        cb_pause(self.task_id)
                    except Exception:
                        pass
                self.close()

        self._close_confirm_dlg = ProgressCloseConfirmDialog(
            self.top,
            filename=self.filename,
            on_result=_on_choice,
        )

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
