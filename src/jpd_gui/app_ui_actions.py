"""Menus, keyboard shortcuts, statusbar/notices, toolbar/selection actions, and i18n refresh mixin for JPDApp."""

import ctypes
import logging
import os
import re
import shutil
import sys
import math
import threading
import time
import urllib.parse
import weakref
from collections import deque
from typing import Optional, Any

import tkinter as tk
from tkinter import ttk, messagebox as _tk_messagebox, filedialog
import tkinter.font as tkfont

_ORIG_TK_ASKYESNO = _tk_messagebox.askyesno

from jpd_core.engine import DownloadEngine, DownloadResult
from jpd_core.error_messages import (
    classify_user_error,
    contains_sensitive_or_raw_details,
    format_user_error,
    log_download_error,
)
from jpd_core.security import (
    DANGEROUS_EXEC_EXTS,
    DOCUMENT_OR_MEDIA_DECOY_EXTS,
    RISKY_SCRIPT_OR_SHORTCUT_EXTS,
    InvalidDownloadUrlError,
    UnsafePathError,
    apply_mark_of_the_web,
    detect_download_category,
    evaluate_filename_security,
    get_filename_warning_severity,
    get_filename_warning_tier,
    resolve_safe_output_path,
    sanitize_client_filename,
    validate_client_category,
    validate_download_url,
    verify_directory_not_reparse,
    verify_existing_file_in_dir,
)
from jpd_scheduler.queue import DownloadQueue, DownloadTask, TaskStatus
from jpd_server.server import LocalDownloadServer
import jpd_gui.dialogs as _dialogs
from jpd_gui.dialogs import DialogAction
from jpd_gui.settings import settings
from jpd_gui.i18n import (
    tr,
    get_current_lang,
    format_size_id,
    format_time_left,
    get_category_display_name,
    get_canonical_category_key,
)
from jpd_gui.glass_table import GlassTableView
from jpd_gui.theme import (
    THEME,
    drain_deferred_tk_gc,
    GLASS_FILL_RGBA,
    GLASS_BORDER_RGBA,
    TABLE_SURFACE_RGBA,
    SUNKEN_SURFACE_RGBA,
    setup_global_ttk_theme,
    create_modern_button,
    draw_round_rectangle,
    round_rectangle_points,
    draw_liquid_glass_panel,
    RADIUS_SM,
    RADIUS_MD,
    RADIUS_LG,
    RADIUS_XL,
    RADIUS_PANEL,
    RADIUS_BTN,
    get_hd_icon_image,
    apply_window_icon,
    apply_dark_titlebar,
    bind_dark_titlebar_lifecycle,
    _apply_win32_native_icon,
    get_app_png_path,
    interpolate_color,
    is_reduced_motion,
    is_opaque_mode,
    is_keyboard_focus_visible,
    mark_focus_visible,
    AmbientMeshEngine,
    GlassSearchEntry,
    GlassThinScrollbar,
    scale_px,
    get_widget_root_coords,
    get_window_dpi,
    Tooltip,
    render_button_rgba,
    FONT_DISPLAY,
    FONT_FAMILY,
    FONT_TITLE,
    FONT_HEADING,
    FONT_BODY,
    FONT_SMALL,
    FONT_CODE,
)
from jpd_gui.details_panel import (
    DETAILS_CENTER_MIN_W,
    DETAILS_DOCK_MIN_WIN_W,
    DETAILS_PANEL_WIDTH,
    LiquidGlassDetailsPanel,
    build_details_snapshot,
    paint_details_surface,
    render_details_bitmaps,
    warm_details_fonts,
)


from jpd_gui.layout_metrics import (
    SIDEBAR_WIDTH_COMPACT,
    SIDEBAR_WIDTH_EXPANDED,
    compute_contextual_bar_metrics,
    compute_details_layout_metrics,
    compute_header_layout,
    compute_right_vertical_layout,
    compute_transfer_strip_height,
    format_bytes,
    get_details_panel_width,
    get_file_type_glyph,
    get_sidebar_width_compact,
    get_sidebar_width_expanded,
    scale_dim,
)


from jpd_gui.glass_surface import (
    _OV_ALPHA_MASK_CACHE,
    _WIN_EVENT_PROC,
    _WIN_GDI32,
    _WIN_KERNEL32,
    _WIN_USER32,
    _CanvasTextAdapter,
    _CanvasTextWidgetAdapter,
    _apply_canvas_glass_backdrop,
    _bind_redraw_cleanup,
    _capture_root_client_pil,
    _drain_window_paint,
    _ensure_drag_frame_items,
    _get_rounded_alpha_mask,
    _is_window_resizing,
    _render_button_rgba_fallback,
    _render_panel_glass_bg,
)

logger = logging.getLogger(__name__)

from jpd_gui.shell_widgets import (
    GlassButtonCanvas,
    ModernMainPaned,
    SidebarGlassContainer,
    SidebarNavItem,
    SidebarNavScroller,
    SidebarSectionCanvas,
    TactileCard,
    TactileStatBar,
    TactileStorageCard,
    TactileTableContainer,
    TransferStripPanel,
    _MetricAdapter,
    _SidebarBadgeAdapter,
    _SidebarLabelAdapter,
    _SidebarPipAdapter,
    _StripCardProxy,
)


from jpd_gui.resize_overlay import _WindowResizeOverlay
from jpd_gui.transition_overlays import _DetailsTransitionOverlay, _SidebarTransitionOverlay





class _AppMessageboxProxy:
    """Delegates `messagebox.*` calls to `jpd_gui.app.messagebox` so test patches on `jpd_gui.app` always apply."""

    def __getattr__(self, name: str):
        mod = sys.modules.get("jpd_gui.app")
        mb = getattr(mod, "messagebox", None) if mod is not None else None
        return getattr(mb if mb is not None else _tk_messagebox, name)


class _LazyAppDialogProxy:
    """Lazy-loads dialog classes via `jpd_gui.app` (preserving test patches) / `jpd_gui.dialogs` on first use."""

    def __init__(self, dialog_name: str):
        self._dialog_name = dialog_name

    def _resolve(self) -> Any:
        mod = sys.modules.get("jpd_gui.app")
        cls = getattr(mod, self._dialog_name, None) if mod is not None else None
        return cls if cls is not None else getattr(_dialogs, self._dialog_name)

    def __call__(self, *args: Any, **kwargs: Any):
        return self._resolve()(*args, **kwargs)

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._resolve(), attr)


messagebox = _AppMessageboxProxy()
AddUrlDialog = _LazyAppDialogProxy("AddUrlDialog")
DownloadInfoDialog = _LazyAppDialogProxy("DownloadInfoDialog")
DownloadProgressDialog = _LazyAppDialogProxy("DownloadProgressDialog")
DownloadCompleteDialog = _LazyAppDialogProxy("DownloadCompleteDialog")
OptionsDialog = _LazyAppDialogProxy("OptionsDialog")


class _UiActionsMixin:
    def _setup_styles(self):
        setup_global_ttk_theme()

    def _build_menu(self):
        existing_menu = getattr(self, "menubar", None)
        if existing_menu is not None and existing_menu.winfo_exists():
            for child in list(existing_menu.winfo_children()):
                try:
                    child.destroy()
                except Exception:
                    pass
            try:
                existing_menu.delete(0, "end")
            except Exception:
                pass
            self.menubar = existing_menu
        else:
            self.menubar = tk.Menu(self.root, bg=THEME["surface"], fg=THEME["text_primary"], activebackground=THEME["accent_primary"], activeforeground=THEME["accent_fg"], bd=0)

        # 1. Menu Tugas (Tasks)
        tasks_menu = tk.Menu(self.menubar, tearoff=0)
        tasks_menu.add_command(label=tr("menu_add_url"), accelerator="Ctrl+N", command=self.open_add_url_dialog)
        tasks_menu.add_separator()
        tasks_menu.add_command(label=tr("menu_export"), command=self.export_to_text_file)
        tasks_menu.add_command(label=tr("menu_import"), command=self.import_from_text_file)
        tasks_menu.add_separator()
        tasks_menu.add_command(label=tr("menu_exit"), accelerator="Alt+F4", command=self.quit_app)
        self.menubar.add_cascade(label=tr("menu_tasks"), menu=tasks_menu)

        # 2. Menu Berkas (File)
        file_menu = tk.Menu(self.menubar, tearoff=0)
        file_menu.add_command(label=tr("menu_pause"), command=self.pause_selected)
        file_menu.add_command(label=tr("menu_resume"), command=self.resume_selected)
        file_menu.add_command(label=tr("menu_delete"), accelerator="Del", command=self.delete_selected)
        file_menu.add_separator()
        file_menu.add_command(label=tr("menu_open_file"), command=self.open_selected_file)
        file_menu.add_command(label=tr("menu_open_folder"), command=self.open_selected_folder)
        self.menubar.add_cascade(label=tr("menu_file"), menu=file_menu)

        # 3. Menu Unduh (Downloads)
        downloads_menu = tk.Menu(self.menubar, tearoff=0)
        downloads_menu.add_command(label=tr("menu_start_all_queued"), command=self.start_all_queued)
        downloads_menu.add_command(label=tr("menu_pause_all"), command=self.pause_all)
        downloads_menu.add_command(label=tr("menu_resume_all"), command=self.resume_all)
        downloads_menu.add_command(label=tr("menu_stop_all"), command=self.stop_all)
        downloads_menu.add_command(label=tr("menu_delete_completed"), command=self.delete_completed)
        downloads_menu.add_separator()
        downloads_menu.add_command(label=tr("menu_options"), accelerator="Ctrl+,", command=self.open_options_dialog)
        self.menubar.add_cascade(label=tr("menu_downloads"), menu=downloads_menu)

        # 4. Menu Lihat (View)
        view_menu = tk.Menu(self.menubar, tearoff=0)
        view_menu.add_command(label=tr("menu_toggle_sidebar"), command=self.toggle_sidebar)
        
        arrange_menu = tk.Menu(view_menu, tearoff=0)
        arrange_menu.add_command(label=tr("sort_name"), command=lambda: self.sort_by_column("name"))
        arrange_menu.add_command(label=tr("sort_size"), command=lambda: self.sort_by_column("size"))
        arrange_menu.add_command(label=tr("sort_status"), command=lambda: self.sort_by_column("status"))
        arrange_menu.add_command(label=tr("sort_speed"), command=lambda: self.sort_by_column("speed"))
        view_menu.add_cascade(label=tr("menu_arrange"), menu=arrange_menu)

        view_menu.add_separator()
        lang_menu = tk.Menu(view_menu, tearoff=0)
        is_id = self.settings.get_language() == "id"
        lang_menu.add_command(
            label="✔ Bahasa Indonesia" if is_id else "  Bahasa Indonesia",
            command=lambda: self.set_language("id"),
        )
        lang_menu.add_command(
            label="✔ English" if not is_id else "  English",
            command=lambda: self.set_language("en"),
        )
        view_menu.add_cascade(label=tr("menu_language"), menu=lang_menu)

        self.menubar.add_cascade(label=tr("menu_view"), menu=view_menu)

        # 5. Menu Bantuan (Help)
        help_menu = tk.Menu(self.menubar, tearoff=0)
        help_menu.add_command(label=tr("menu_ext_guide"), command=self.open_extension_install_docs)
        help_menu.add_command(label=tr("menu_tip"), command=self.show_tip_of_the_day)
        help_menu.add_command(label=tr("menu_updates"), command=self.check_for_updates)
        help_menu.add_separator()
        help_menu.add_command(label=tr("menu_about"), command=self.show_about)
        self.menubar.add_cascade(label=tr("menu_help"), menu=help_menu)

        # In automated tests or if classic menubar explicitly enabled, attach to root.
        # In modern GUI mode, avoid the stark white Win32 classic menu strip so the interface
        # renders a seamless, immersive Apple Liquid Glass aesthetic.
        if os.environ.get("PYTEST_CURRENT_TEST") or self.settings.data.get("classic_menubar", False):
            if str(self.root.cget("menu")) != str(self.menubar):
                self.root.config(menu=self.menubar)
        else:
            try:
                if str(self.root.cget("menu")) != "":
                    self.root["menu"] = ""
            except Exception:
                pass

        # Legacy menu sync preserves clean state without re-binding global shortcuts repeatedly
        return

    def _is_text_input_focused(self, event=None) -> bool:
        try:
            if event is not None and event.widget is not None:
                if event.widget.winfo_toplevel() is not self.root:
                    return True
            focus_w = self.root.focus_get()
            if focus_w is not None and isinstance(focus_w, (tk.Entry, ttk.Entry, tk.Text)):
                return True
        except Exception:
            pass
        return False

    def _on_shortcut_delete(self, event=None):
        if self._is_text_input_focused(event):
            return None
        self.delete_selected(confirm=True)
        return "break"

    def _on_shortcut_escape(self, event=None):
        try:
            if event is not None and event.widget is not None:
                if event.widget.winfo_toplevel() is not self.root:
                    return None
        except Exception:
            pass
        try:
            focus_w = self.root.focus_get()
            if focus_w is self.search_entry:
                if self.search_entry_capsule.get().strip():
                    self.search_entry_capsule.clear()
                    return "break"
                self.tree.viewport.focus_set()
                return "break"
        except Exception:
            pass
        if self.tree.selection():
            self.tree.selection_clear()
            self._sync_contextual_toolbar()
        return "break"

    def _on_shortcut_select_all(self, event=None):
        if self._is_text_input_focused(event):
            return None
        self.tree.select_all()
        return "break"

    def _on_shortcut_space(self, event=None):
        if self._is_text_input_focused(event):
            return None
        try:
            focus_w = self.root.focus_get()
            if focus_w is not None and type(focus_w).__name__ in (
                "RoundedButton",
                "GlassButtonCanvas",
                "SidebarNavItem",
                "LiquidGlassDetailsPanel",
                "ModernSwitch",
                "SegmentedControl",
            ):
                return None
        except Exception:
            pass
        if self.tree.selection():
            self._on_details_primary_action()
            return "break"
        return None

    def _on_shortcut_return(self, event=None):
        if self._is_text_input_focused(event):
            return None
        try:
            focus_w = self.root.focus_get()
            if focus_w is not None and type(focus_w).__name__ in (
                "RoundedButton",
                "GlassButtonCanvas",
                "SidebarNavItem",
                "LiquidGlassDetailsPanel",
            ):
                return None
        except Exception:
            pass
        if self.tree.selection():
            self.on_double_click_item(event)
            return "break"
        return None

    def _bind_keyboard_shortcuts(self):
        try:
            setattr(self.root, "_focus_visible_keyboard", False)
        except Exception:
            pass

        def _on_root_key_nav(ev=None):
            try:
                if ev is not None and getattr(ev, "widget", None) is not None:
                    if ev.widget.winfo_toplevel() is not self.root:
                        return
            except Exception:
                pass
            mark_focus_visible(self.root, True)
            try:
                self.root.after_idle(lambda: mark_focus_visible(self.root, True))
            except Exception:
                pass

        def _on_root_pointer_nav(ev=None):
            try:
                if ev is not None and getattr(ev, "widget", None) is not None:
                    if ev.widget.winfo_toplevel() is not self.root:
                        return
            except Exception:
                pass
            mark_focus_visible(self.root, False)

        for seq in ("<KeyPress-Tab>", "<Shift-Tab>", "<ISO_Left_Tab>"):
            try:
                self.root.bind(seq, _on_root_key_nav, add="+")
            except Exception:
                pass
        self.root.bind("<ButtonPress>", _on_root_pointer_nav, add="+")
        self.root.bind("<Control-n>", lambda _e: self.open_add_url_dialog())
        self.root.bind("<Control-N>", lambda _e: self.open_add_url_dialog())
        self.root.bind("<Control-comma>", lambda _e: (self.open_options_dialog(), "break")[1])
        self.root.bind("<Delete>", self._on_shortcut_delete)
        self.root.bind("<Escape>", self._on_shortcut_escape)
        self.root.bind("<Control-a>", self._on_shortcut_select_all)
        self.root.bind("<Control-A>", self._on_shortcut_select_all)
        self.root.bind("<Return>", self._on_shortcut_return)
        self.root.bind("<space>", self._on_shortcut_space)

    def _build_context_menu(self):
        if hasattr(self, "context_menu") and self.context_menu:
            try:
                self.context_menu.destroy()
            except Exception:
                pass
        self.context_menu = tk.Menu(
            self.root,
            tearoff=0,
            bg=THEME["surface"],
            fg=THEME["text_primary"],
            activebackground=THEME["accent_primary"],
            activeforeground=THEME["accent_fg"],
            bd=1,
            relief=tk.SOLID,
        )
        self.context_menu.add_command(label=tr("ctx_resume"), command=self.resume_selected)
        self.context_menu.add_command(label=tr("ctx_pause"), command=self.pause_selected)
        self.context_menu.add_separator()
        self.context_menu.add_command(label=tr("ctx_open_file"), command=self.open_selected_file)
        self.context_menu.add_command(label=tr("ctx_open_folder"), command=self.open_selected_folder)
        self.context_menu.add_command(label=tr("ctx_copy_url"), command=self.copy_selected_url)
        self.context_menu.add_command(label=tr("ctx_show_progress"), command=self.show_progress_selected)
        self._ctx_show_progress_idx = 6
        self.context_menu.add_separator()
        self.context_menu.add_command(label=tr("ctx_delete_list"), command=self.delete_selected)
        self.context_menu.add_command(label=tr("ctx_delete_file"), command=self.delete_selected_file_from_disk)

    def _sync_context_menu_for_selection(self):
        if not hasattr(self, "context_menu") or not self.context_menu:
            return
        tids = self._get_selected_task_ids()
        tasks = [self.queue.get_task(tid) for tid in tids]
        valid = [t for t in tasks if t is not None]
        has_dl = any(t.status == TaskStatus.DOWNLOADING for t in valid)
        has_queued = any(t.status == TaskStatus.QUEUED for t in valid)
        has_resumable = any(t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED) for t in valid)
        try:
            if has_queued and not has_dl:
                self.context_menu.entryconfig(0, label=tr("ctx_start"), command=self.start_selected, state=tk.NORMAL)
            elif has_resumable and not has_dl:
                self.context_menu.entryconfig(0, label=tr("ctx_resume"), command=self.resume_selected, state=tk.NORMAL)
            else:
                self.context_menu.entryconfig(0, label=tr("ctx_resume"), command=self.resume_selected, state=tk.DISABLED)
            self.context_menu.entryconfig(1, label=tr("ctx_pause"), state=tk.NORMAL if has_dl else tk.DISABLED)
            sp_idx = getattr(self, "_ctx_show_progress_idx", None)
            if sp_idx is not None:
                self.context_menu.entryconfig(
                    sp_idx,
                    label=tr("ctx_show_progress"),
                    state=tk.NORMAL if len(valid) == 1 else tk.DISABLED,
                )
        except Exception:
            pass

    def _build_statusbar(self):
        from jpd_gui.layout_metrics import scale_dim
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)

        self.statusbar_outer = tk.Frame(self.root, bg=THEME["bg_dark"], height=sp(29))
        self.statusbar_outer.pack_propagate(False)
        self.statusbar_outer.pack(side=tk.BOTTOM, fill=tk.X)

        self.statusbar_divider = tk.Frame(self.statusbar_outer, bg=THEME["glass_border"], height=1)
        self.statusbar_divider.pack(side=tk.TOP, fill=tk.X)

        self.statusbar_container = tk.Frame(
            self.statusbar_outer,
            bg=THEME["bg_dark"],
            height=sp(28),
        )
        self.statusbar_container.pack_propagate(False)
        self.statusbar_container.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=sp(16))

        self.statusbar = tk.Label(
            self.statusbar_container,
            text=tr("statusbar_summary_v2", total=0, active=0, speed="0 B/s"),
            bd=0,
            relief=tk.FLAT,
            anchor=tk.W,
            bg=THEME["bg_dark"],
            fg=THEME["text_muted"],
            font=FONT_SMALL,
            padx=0,
            pady=2,
        )
        self.lbl_status_ipc = tk.Label(
            self.statusbar_container,
            text="",
            bd=0,
            relief=tk.FLAT,
            anchor=tk.E,
            bg=THEME["bg_dark"],
            fg=THEME["accent_glow"],
            font=FONT_SMALL,
            padx=0,
        )
        self.lbl_status_ipc.pack(side=tk.RIGHT)
        self._sync_ipc_statusbar_label()

        self._corrupt_notice_backup: Optional[str] = None
        self.lbl_settings_notice = tk.Label(
            self.statusbar_container,
            text="",
            bd=0,
            relief=tk.FLAT,
            anchor=tk.E,
            bg=THEME["bg_dark"],
            fg="#fbbf24",
            font=FONT_SMALL,
            padx=8,
            cursor="hand2",
        )
        self.lbl_settings_notice.bind("<Button-1>", lambda _e: self._dismiss_settings_notice())

        self._resume_notice_raw: Optional[str] = None
        self._resume_notice_full_text: str = ""
        self._resume_notice_shown_at: float = 0.0
        self._resume_notice_min_hold_s: float = 5.0
        self._resume_notice_popup: Optional[tk.Toplevel] = None
        self._resume_notice_popup_lbl: Optional[tk.Label] = None
        self._statusbar_summary_full: str = ""
        self.lbl_resume_notice = tk.Label(
            self.statusbar_container,
            text="",
            bd=0,
            relief=tk.FLAT,
            anchor=tk.E,
            bg=THEME["bg_dark"],
            fg="#fbbf24",
            font=FONT_SMALL,
            padx=8,
            cursor="hand2",
        )
        self._resume_notice_tip = Tooltip(self.lbl_resume_notice, "")
        self._statusbar_left_tip = Tooltip(self.statusbar, "")
        self.lbl_resume_notice.bind("<Button-1>", lambda _e: self._on_click_resume_notice())

        self._update_notice_state: Optional[tuple[str, dict[str, Any]]] = None
        self._update_notice_full_text: str = ""
        self.lbl_update_notice = tk.Label(
            self.statusbar_container,
            text="",
            bd=0,
            relief=tk.FLAT,
            anchor=tk.E,
            bg=THEME["bg_dark"],
            fg=THEME["accent_glow"],
            font=FONT_SMALL,
            padx=8,
        )
        self._update_notice_tip = Tooltip(self.lbl_update_notice, "")

        # Pack left summary AFTER right-side indicators so narrow 640px windows prioritize active notices
        self.statusbar.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.statusbar_container.bind("<Configure>", lambda _e: self._reflow_statusbar(), add="+")

        notice_bak = settings.consume_corrupt_notice() if hasattr(settings, "consume_corrupt_notice") else None
        if notice_bak:
            self._show_settings_notice(notice_bak)

    @staticmethod
    def _translate_resume_notice(raw_msg: Optional[str], lang: Optional[str] = None) -> str:
        msg = (raw_msg or "").strip()
        if not msg:
            return ""
        low = msg.lower()
        cur_lang = (lang or settings.get_language() or "id").lower()
        is_en = cur_lang.startswith("en")

        if low == "still stopping, try again":
            return tr("notice_still_stopping", lang=cur_lang)
        if low == "finishing merge, cannot pause now":
            return tr("notice_finishing_merge", lang=cur_lang)
        if low == "connection closed mid-transfer, resume available":
            return tr("notice_conn_closed_resumable", lang=cur_lang)
        if low == "connection closed by server":
            return tr("notice_conn_closed", lang=cur_lang)
        if low == "server timed out (no response), resume available":
            return tr("notice_server_timeout_resumable", lang=cur_lang)
        if low == "server timed out (no response)":
            return tr("notice_server_timeout", lang=cur_lang)

        m_batch = re.match(r"^started\s+(\d+)\s+of\s+(\d+),\s*(\d+)\s+waiting$", low)
        if m_batch:
            return tr(
                "batch_started_waiting",
                lang=cur_lang,
                started=m_batch.group(1),
                total=m_batch.group(2),
                waiting=m_batch.group(3),
            )

        if low.startswith("resumed from "):
            tail = msg[len("Resumed from "):].strip()
            if tail.lower() == "partial stream":
                return tr("resume_notice_resumed_partial", lang=cur_lang)
            return tr("resume_notice_resumed_from", lang=cur_lang, tail=tail)

        reason_map_id = {
            "server returned 200 instead of 206": "server mengembalikan 200 bukan 206",
            "server has no accept-ranges": "server tidak mengirim Accept-Ranges",
            "chunked transfer without range": "transfer chunked tanpa dukungan Range",
            "missing or invalid content-range": "Content-Range tidak ada atau tidak valid",
            "etag mismatch (weak etag)": "ETag tidak cocok (weak ETag)",
            "etag mismatch": "ETag berubah",
            "last-modified changed": "Last-Modified berubah",
            "content-length changed": "Content-Length berubah",
            "content-encoding changed": "Content-Encoding berubah",
            "content-encoding not resumable": "Content-Encoding tidak dapat dilanjutkan",
            "signed url expired (403/410)": "URL bertanda tangan kadaluarsa (403/410)",
            "part file missing or invalid": "berkas part hilang atau tidak valid",
            "precondition failed (412)": "prasyarat If-Range gagal (412)",
        }

        if "server ignores range, switching to single connection" in low:
            return tr("resume_notice_ignores_range", lang=cur_lang)

        def _tx_reason(part: str) -> str:
            if is_en:
                return part
            p_low = part.strip().lower()
            for k, v_id in reason_map_id.items():
                if k in p_low:
                    return v_id
            return part.strip()

        if ":" in msg:
            head, detail = msg.split(":", 1)
            h_low = head.strip().lower()
            detail_clean = detail.strip()
            if "single connection mode" in h_low:
                return tr("resume_notice_single_conn", lang=cur_lang, detail=_tx_reason(detail_clean))
            if "file changed on server" in h_low:
                return (
                    f"{head.strip()}: {detail_clean}"
                    if is_en
                    else tr("resume_notice_file_changed_detail", lang=cur_lang, detail=_tx_reason(detail_clean))
                )
            if "does not support resume" in h_low:
                return (
                    f"{head.strip()}: {detail_clean}"
                    if is_en
                    else tr("resume_notice_not_supported_detail", lang=cur_lang, detail=_tx_reason(detail_clean))
                )
            if "resume failed" in h_low:
                return (
                    f"{head.strip()}: {detail_clean}"
                    if is_en
                    else tr("resume_notice_failed_detail", lang=cur_lang, detail=_tx_reason(detail_clean))
                )
            if "stream hd source cannot resume" in h_low:
                return tr(
                    "resume_notice_stream_cannot_resume_detail",
                    lang=cur_lang,
                    detail=_tx_reason(detail_clean),
                )

        if "fragmented stream cannot resume reliably" in low:
            return tr("resume_notice_fragment_track_restart", lang=cur_lang)
        if "yt-dlp contract changed" in low or "yt-dlp version outside tested range" in low:
            return tr("resume_notice_ytdlp_fallback_seq", lang=cur_lang)
        if "stream hd source cannot resume" in low:
            return tr("resume_notice_stream_cannot_resume", lang=cur_lang)
        if "file changed on server" in low:
            return tr("resume_notice_file_changed", lang=cur_lang)
        if "does not support resume" in low:
            return tr("resume_notice_not_supported", lang=cur_lang)
        if "restarts this download" in low:
            return tr("resume_notice_stream_restarts", lang=cur_lang)
        if "disk full" in low or "insufficient disk space" in low or "not enough disk space" in low:
            return tr("err_user_disk_full", lang=cur_lang)
        if classify_user_error(msg) is not None:
            return format_user_error(msg, lang=cur_lang)
        return msg

    @staticmethod
    def _translate_user_error(raw_err: Optional[Any], lang: Optional[str] = None, *, context: Optional[str] = None) -> str:
        """Converts any task error or exception into a localized, actionable, leak-free user message."""
        if raw_err is None:
            return ""
        cur_lang = (lang or settings.get_language() or "id").lower()
        if isinstance(raw_err, BaseException):
            return format_user_error(raw_err, lang=cur_lang, context=context)
        txt = str(raw_err).strip()
        if not txt:
            return ""
        # Preserve dedicated non-generic resume/timeout/disconnect notices via _translate_resume_notice
        if classify_user_error(txt, context=context) is None and not contains_sensitive_or_raw_details(txt):
            return _UiActionsMixin._translate_resume_notice(txt, lang=cur_lang)
        return format_user_error(txt, lang=cur_lang, context=context)

    @staticmethod
    def _end_ellipsis_px(text: str, max_px: int, font_spec: Any, widget: tk.Misc) -> str:
        if not text:
            return ""
        try:
            f_obj = tkfont.Font(root=widget, font=font_spec)
        except Exception:
            return text
        max_px = max(24, int(max_px))
        if f_obj.measure(text) <= max_px:
            return text
        ell = "…"
        if f_obj.measure(ell) >= max_px:
            return ell
        lo, hi = 0, len(text)
        best = ell
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = text[:mid].rstrip() + ell
            if f_obj.measure(cand) <= max_px:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _sync_ipc_statusbar_label(self) -> None:
        if not hasattr(self, "lbl_status_ipc") or not self.lbl_status_ipc:
            return
        port = getattr(self, "_ipc_port", 19900)
        if getattr(self, "_ipc_bind_failed", False):
            self.lbl_status_ipc.config(
                text=tr("statusbar_ipc_in_use", port=port),
                fg=THEME["danger"],
            )
        else:
            txt = tr("statusbar_ipc") if port == 19900 else f"IPC 127.0.0.1:{port}"
            self.lbl_status_ipc.config(text=txt, fg=THEME["accent_glow"])

    def _reflow_statusbar(self):
        if not hasattr(self, "statusbar_container") or not self.statusbar_container.winfo_exists():
            return
        try:
            cont_w = self.statusbar_container.winfo_width()
            if cont_w <= 40:
                cont_w = max(320, self.root.winfo_width() - 32)
            ipc_w = self.lbl_status_ipc.winfo_reqwidth() if hasattr(self, "lbl_status_ipc") else 135
            set_w = (
                self.lbl_settings_notice.winfo_reqwidth() + 10
                if (hasattr(self, "lbl_settings_notice") and self.lbl_settings_notice.winfo_ismapped())
                else 0
            )
            upd_used_w = 0
            upd_state = getattr(self, "_update_notice_state", None)
            if upd_state and hasattr(self, "lbl_update_notice"):
                cur_lang = getattr(self, "_active_lang", None)
                u_key, u_kwargs = upd_state
                full_u = tr(u_key, lang=cur_lang, **u_kwargs)
                self._update_notice_full_text = full_u
                min_left_reserve = 96 if cont_w < 760 else 170
                max_upd_px = max(120, cont_w - ipc_w - set_w - min_left_reserve - 26)
                disp_u = self._end_ellipsis_px(full_u, max_upd_px, FONT_SMALL, self.lbl_update_notice)
                self.lbl_update_notice.config(text=disp_u)
                if hasattr(self, "_update_notice_tip") and self._update_notice_tip:
                    self._update_notice_tip.set_text(full_u if disp_u != full_u else "")
                upd_used_w = self.lbl_update_notice.winfo_reqwidth() + 10
            else:
                self._update_notice_full_text = ""
                if hasattr(self, "_update_notice_tip") and self._update_notice_tip:
                    self._update_notice_tip.set_text("")
                    self._update_notice_tip._hide()

            notice_used_w = 0
            if getattr(self, "_resume_notice_raw", None) and hasattr(self, "lbl_resume_notice"):
                cur_lang = getattr(self, "_active_lang", None)
                full_n = self._translate_resume_notice(self._resume_notice_raw, lang=cur_lang)
                self._resume_notice_full_text = full_n
                # Prioritize notice at narrow 640px widths while keeping compact left summary visible
                min_left_reserve = 96 if cont_w < 760 else 170
                max_notice_px = max(120, cont_w - ipc_w - set_w - upd_used_w - min_left_reserve - 26)
                disp_n = self._end_ellipsis_px(full_n, max_notice_px, FONT_SMALL, self.lbl_resume_notice)
                self.lbl_resume_notice.config(text=disp_n)
                if hasattr(self, "_resume_notice_tip") and self._resume_notice_tip:
                    self._resume_notice_tip.set_text(full_n)
                notice_used_w = self.lbl_resume_notice.winfo_reqwidth() + 10
                if self._resume_notice_popup is not None and self._resume_notice_popup.winfo_exists() and self._resume_notice_popup_lbl is not None:
                    self._resume_notice_popup_lbl.config(text=full_n)
            else:
                self._resume_notice_full_text = ""
                if hasattr(self, "_resume_notice_tip") and self._resume_notice_tip:
                    self._resume_notice_tip.set_text("")
                    self._resume_notice_tip._hide()

            full_left = getattr(self, "_statusbar_summary_full", "") or ""
            if full_left and hasattr(self, "statusbar"):
                avail_left = max(60, cont_w - ipc_w - set_w - upd_used_w - notice_used_w - 14)
                disp_left = self._end_ellipsis_px(full_left, avail_left, FONT_SMALL, self.statusbar)
                self.statusbar.config(text=disp_left)
                if hasattr(self, "_statusbar_left_tip") and self._statusbar_left_tip:
                    self._statusbar_left_tip.set_text(full_left if disp_left != full_left else "")
        except Exception:
            pass

    def _close_resume_notice_popup(self):
        pop = getattr(self, "_resume_notice_popup", None)
        self._resume_notice_popup = None
        self._resume_notice_popup_lbl = None
        if pop is not None:
            try:
                if pop.winfo_exists():
                    pop.destroy()
            except Exception:
                pass

    def _on_click_resume_notice(self):
        """Clicking the statusbar notice reveals a full-text popover so truncated notices at 640px are always readable."""
        if not getattr(self, "_resume_notice_raw", None):
            return
        if self._resume_notice_popup is not None and self._resume_notice_popup.winfo_exists():
            self._close_resume_notice_popup()
            return
        cur_lang = getattr(self, "_active_lang", None)
        full_n = self._translate_resume_notice(self._resume_notice_raw, lang=cur_lang)
        if not full_n:
            return
        try:
            from jpd_gui.dialog_widgets import modal_surface_palette
            pal = modal_surface_palette()
            pop = tk.Toplevel(self.root)
            pop.wm_overrideredirect(True)
            pop.attributes("-topmost", True)
            pop.configure(bg=pal["popup_bg"], highlightbackground=pal["border"], highlightthickness=1, padx=12, pady=10)
            row = tk.Frame(pop, bg=pal["popup_bg"])
            row.pack(fill=tk.BOTH, expand=True)
            lbl = tk.Label(
                row,
                text=full_n,
                bg=pal["popup_bg"],
                fg=THEME["text_primary"],
                font=FONT_SMALL,
                wraplength=380,
                justify=tk.LEFT,
                anchor=tk.W,
            )
            lbl.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
            btn_dismiss = create_modern_button(
                row,
                text=tr("notice_dismiss", lang=cur_lang),
                command=lambda: self._dismiss_resume_notice(force=True),
                kind="secondary",
                height=24,
                padx=10,
                pady=0,
                radius=6,
                specular=False,
            )
            btn_dismiss.pack(side=tk.RIGHT, anchor=tk.N)
            pop.bind("<Escape>", lambda _e: self._close_resume_notice_popup())
            pop.update_idletasks()
            pw = max(220, pop.winfo_reqwidth())
            ph = max(38, pop.winfo_reqheight())
            bx = self.lbl_resume_notice.winfo_rootx() + self.lbl_resume_notice.winfo_width() - pw
            by = self.lbl_resume_notice.winfo_rooty() - ph - 6
            rx = self.root.winfo_rootx()
            rw = self.root.winfo_width()
            bx = max(rx + 8, min(bx, rx + rw - pw - 8))
            by = max(8, by)
            pop.geometry(f"{pw}x{ph}+{bx}+{by}")
            self._resume_notice_popup = pop
            self._resume_notice_popup_lbl = lbl
        except Exception:
            self._close_resume_notice_popup()

    def _show_resume_notice(self, raw_msg: Optional[str]):
        if not raw_msg:
            return
        self._resume_notice_raw = raw_msg
        self._resume_notice_shown_at = time.monotonic()
        if hasattr(self, "lbl_resume_notice") and self.lbl_resume_notice:
            try:
                if self.lbl_resume_notice.winfo_manager() != "pack":
                    if hasattr(self, "statusbar") and self.statusbar.winfo_manager() == "pack":
                        self.lbl_resume_notice.pack(side=tk.RIGHT, padx=(0, 10), before=self.statusbar)
                    else:
                        self.lbl_resume_notice.pack(side=tk.RIGHT, padx=(0, 10))
                self._reflow_statusbar()
            except Exception:
                pass

    def _dismiss_resume_notice(self, force: bool = True):
        if not force and getattr(self, "_resume_notice_raw", None):
            elapsed = time.monotonic() - float(getattr(self, "_resume_notice_shown_at", 0.0) or 0.0)
            if elapsed < float(getattr(self, "_resume_notice_min_hold_s", 5.0)):
                return
        self._close_resume_notice_popup()
        self._resume_notice_raw = None
        self._resume_notice_full_text = ""
        if hasattr(self, "lbl_resume_notice") and self.lbl_resume_notice:
            try:
                self.lbl_resume_notice.pack_forget()
                self.lbl_resume_notice.config(text="")
                self._reflow_statusbar()
            except Exception:
                pass

    def _set_update_statusbar_notice(self, tr_key: str, **kwargs: Any) -> None:
        """Shows or updates the subtle background auto-update status indicator in the status bar."""
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        self._update_notice_state = (tr_key, dict(kwargs))
        if hasattr(self, "lbl_update_notice") and self.lbl_update_notice:
            try:
                if self.lbl_update_notice.winfo_manager() != "pack":
                    if hasattr(self, "statusbar") and self.statusbar.winfo_manager() == "pack":
                        self.lbl_update_notice.pack(side=tk.RIGHT, padx=(0, 10), before=self.statusbar)
                    else:
                        self.lbl_update_notice.pack(side=tk.RIGHT, padx=(0, 10))
                self._reflow_statusbar()
            except Exception:
                pass

    def _clear_update_statusbar_notice(self) -> None:
        """Hides the background auto-update status indicator from the status bar."""
        self._update_notice_state = None
        self._update_notice_full_text = ""
        if hasattr(self, "lbl_update_notice") and self.lbl_update_notice:
            try:
                self.lbl_update_notice.pack_forget()
                self.lbl_update_notice.config(text="")
                self._reflow_statusbar()
            except Exception:
                pass

    def _show_settings_notice(self, backup_path: str):
        self._corrupt_notice_backup = backup_path
        if hasattr(self, "lbl_settings_notice") and self.lbl_settings_notice:
            bname = os.path.basename(backup_path)
            self.lbl_settings_notice.config(text=tr("settings_corrupt_notice", backup=bname))
            try:
                self.lbl_settings_notice.pack(side=tk.RIGHT, padx=(0, 10))
            except Exception:
                pass

    def _dismiss_settings_notice(self):
        self._corrupt_notice_backup = None
        if hasattr(self, "lbl_settings_notice") and self.lbl_settings_notice:
            try:
                self.lbl_settings_notice.pack_forget()
                self.lbl_settings_notice.config(text="")
            except Exception:
                pass

    def _on_sidebar_header_configure(self, width: int):
        _apply_canvas_glass_backdrop(self.sidebar_header, tint_rgba=GLASS_FILL_RGBA)
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        if not self.sidebar_compact and width >= sp(100) and getattr(self, "_last_sb_hdr_w", None) != width:
            self._last_sb_hdr_w = width
            self.btn_hamburger.place(x=max(sp(4), width - sp(28)), y=sp(2), width=sp(24), height=sp(22))

    def _adapt_sidebar_density(self, panel_h: int):
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        if panel_h < sp(120):
            return
        compact_rows = panel_h < sp(490)
        if compact_rows != getattr(self, "_sidebar_compact_rows", False):
            self._sidebar_compact_rows = compact_rows
            item_h = sp(26) if compact_rows else sp(32)
            for item in self.sidebar_items.values():
                if hasattr(item, "set_row_height"):
                    item.set_row_height(item_h)
            if hasattr(self, "frame_sec_kategori"):
                try:
                    self.frame_sec_kategori.configure(height=sp(22) if compact_rows else sp(26))
                except Exception:
                    pass
            bot_h = sp(56) if compact_rows else sp(82)
            try:
                self.sidebar_bottom.configure(height=bot_h)
                if not self.sidebar_compact:
                    bw = self.sidebar_bottom.winfo_width() or sp(216)
                    self.storage_card.place(x=0, y=0, width=bw, height=bot_h)
            except Exception:
                pass
            if hasattr(self, "nav_scroller"):
                self.nav_scroller._update_scrollregion()

    def _adapt_window_density(self, win_h: int):
        s = getattr(self, "_dpi_scale", 1.0)
        if win_h < scale_dim(120, s) or not hasattr(self, "stat_bar"):
            return
        target_h = compute_transfer_strip_height(win_h, scale=s)
        try:
            cur_h = int(self.stat_bar.cget("height"))
        except Exception:
            cur_h = scale_dim(92, s)
        if cur_h != target_h:
            self.stat_bar.configure(height=target_h)
            self.stat_bar._fg_sig = None
            self.stat_bar._cache_key = None
            if hasattr(self, "table_container"):
                self.table_container._cache_key = None
            if getattr(self, "details_panel", None) is not None and self.details_panel.overlay_mode and self.details_panel.cur_width > 0:
                self.paned.layout_now()

    def _update_header_layout(self, width: Optional[int] = None):
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        w = width if width is not None else (self.header_frame.winfo_width() if hasattr(self, "header_frame") else 0)
        if w < sp(120) or not hasattr(self, "search_entry_capsule"):
            return
        try:
            title_font_sz = 14 if w < sp(620) else 16
            if hasattr(self, "lbl_page_title") and self.lbl_page_title:
                cur_title_txt = self.lbl_page_title.cget("text")
                title_sig = (title_font_sz, cur_title_txt)
                if getattr(self, "_last_header_title_sig", None) != title_sig:
                    self._last_header_title_sig = title_sig
                    self.lbl_page_title.configure(font=(FONT_DISPLAY, title_font_sz, "bold"))
                    self._cached_title_reqw = self.lbl_page_title.winfo_reqwidth()
                title_w = getattr(self, "_cached_title_reqw", None) or self.lbl_page_title.winfo_reqwidth()
            else:
                title_w = sp(130)
            add_txt = self.btn_add.cget("text") if self.btn_add else ""
            if getattr(self, "_last_add_req_txt", None) != add_txt or getattr(self, "_cached_add_reqw", None) is None:
                self._last_add_req_txt = add_txt
                self._cached_add_reqw = self.btn_add.winfo_reqwidth() if self.btn_add else sp(100)
            add_w = self._cached_add_reqw
            opts_w = sp(38)
            _font_sz, target_w = compute_header_layout(w, title_w, add_w, opts_w, scale=s)
            self.search_entry_capsule.resize(target_w)
        except Exception:
            pass

    def _on_search_query_changed(self, text: str):
        clean_q = (text or "").strip()
        if clean_q == getattr(self, "_last_search_query", ""):
            return
        self._last_search_query = clean_q
        if hasattr(self, "tree"):
            self._tick_ui()

    def _notify_task_state_changed(self):
        try:
            if threading.current_thread() is threading.main_thread():
                self._sync_contextual_toolbar()
            else:
                self._post_to_main(self._sync_contextual_toolbar)
        except Exception:
            pass

    def _on_tree_select(self, _event=None):
        sel = tuple(self.tree.selection())
        if sel:
            self._details_closed_by_deselect = ((), 0.0)
            was_dismissed = bool(
                getattr(self, "_details_dismissed", False)
                or getattr(self, "_details_dismissed_overlay", False)
            )
            self._details_dismissed = False
            self._details_dismissed_overlay = False
            if was_dismissed:
                self._details_reopened_by_select_ts = time.monotonic()
                self._details_reopened_by_select_sel = sel
            else:
                self._details_reopened_by_select_ts = 0.0
        else:
            panel = getattr(self, "details_panel", None)
            was_open = bool(panel is not None and (panel.target_width > 0 or panel.cur_width > 0))
            desel_id = getattr(self.tree, "_last_toggle_deselect_id", None)
            if was_open and desel_id:
                self._details_closed_by_deselect = ((desel_id,), time.monotonic())
            else:
                self._details_closed_by_deselect = ((), 0.0)
        self._sync_contextual_toolbar(allow_animate=True)

    def _sync_contextual_toolbar_spacing(self):
        if not hasattr(self, "contextual_bar"):
            return
        s = getattr(self, "_dpi_scale", 1.0)
        _ov, center_w = self._compute_details_env()
        cm = compute_contextual_bar_metrics(center_w, scale=s)
        try:
            if self.lbl_selection_count:
                self.lbl_selection_count.pack_configure(padx=(0, cm["gap_sel"]))
            if self.btn_toggle_pause_resume:
                self.btn_toggle_pause_resume.config(padx=cm["btn_padx"])
                self.btn_toggle_pause_resume.pack_configure(padx=(0, cm["gap_p"]))
            if self.btn_delete:
                self.btn_delete.config(padx=cm["btn_padx"])
                self.btn_delete.pack_configure(padx=(0, cm["gap_d"]))
            if hasattr(self, "ctx_separator") and self.ctx_separator:
                self.ctx_separator.pack_configure(padx=(0, cm["gap_sep"]))
            if self.btn_clean:
                self.btn_clean.config(padx=cm["btn_padx"])
                self.btn_clean.pack_configure(padx=(0, cm["gap_c"]))
            if hasattr(self, "btn_start_all_queued") and self.btn_start_all_queued:
                full_sa = getattr(self, "_start_all_full_label", None) or tr("tb_start_all_count", count=0)
                want_sa_txt = "" if cm["compact_start_all"] else full_sa
                if (
                    getattr(self.btn_start_all_queued, "_padx", None) != cm["btn_padx"]
                    or self.btn_start_all_queued.cget("text") != want_sa_txt
                ):
                    self.btn_start_all_queued.config(padx=cm["btn_padx"], text=want_sa_txt)
        except Exception:
            pass

    def _sync_contextual_toolbar(self, allow_animate: bool = True):
        if not hasattr(self, "contextual_bar"):
            return
        tids = self._get_selected_task_ids()
        valid_tasks = []
        for tid in tids:
            t = self.queue.get_task(tid) if hasattr(self, "queue") else None
            if t is not None:
                valid_tasks.append(t)
        n = len(valid_tasks)
        if self.lbl_selection_count:
            if n == 0:
                self.lbl_selection_count.config(text=tr("sel_none"), fg=THEME["text_muted"])
            else:
                self.lbl_selection_count.config(text=tr("sel_count", count=n), fg=THEME["text_secondary"])

        if self.btn_delete:
            self.btn_delete.config(
                text=tr("tb_remove"),
                tooltip=tr("tip_delete"),
                state="normal" if n > 0 else "disabled",
            )

        if self.btn_toggle_pause_resume:
            has_downloading = any(t.status == TaskStatus.DOWNLOADING for t in valid_tasks)
            has_queued = any(t.status == TaskStatus.QUEUED for t in valid_tasks)
            has_paused_or_cancelled = any(
                t.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED) for t in valid_tasks
            )
            has_failed = any(t.status == TaskStatus.FAILED for t in valid_tasks)
            if n == 0:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_pause"),
                    icon="pause",
                    command=self.pause_selected,
                    tooltip=tr("tip_pause"),
                    state="disabled",
                )
            elif has_downloading:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_pause"),
                    icon="pause",
                    command=self.pause_selected,
                    tooltip=tr("tip_pause"),
                    state="normal",
                )
            elif has_queued:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_start"),
                    icon="resume",
                    command=self.start_selected,
                    tooltip=tr("tip_start"),
                    state="normal",
                )
            elif has_failed and not has_paused_or_cancelled:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_retry"),
                    icon="resume",
                    command=self.resume_selected,
                    tooltip=tr("tip_retry"),
                    state="normal",
                )
            elif has_paused_or_cancelled or has_failed:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_resume"),
                    icon="resume",
                    command=self.resume_selected,
                    tooltip=tr("tip_resume"),
                    state="normal",
                )
            else:
                self.btn_toggle_pause_resume.config(
                    text=tr("tb_pause"),
                    icon="pause",
                    command=self.pause_selected,
                    tooltip=tr("tip_pause"),
                    state="disabled",
                )

        all_tasks = self.queue.list_tasks() if hasattr(self, "queue") else []
        if self.btn_clean:
            finished_count = sum(1 for t in all_tasks if t.status == TaskStatus.COMPLETED)
            self.btn_clean.config(
                text=tr("tb_clear_finished_count", count=finished_count),
                tooltip=tr("tip_clear"),
                state="normal" if finished_count > 0 else "disabled",
            )
        if hasattr(self, "btn_start_all_queued") and self.btn_start_all_queued:
            queued_count = sum(1 for t in all_tasks if t.status == TaskStatus.QUEUED)
            self._start_all_full_label = tr("tb_start_all_count", count=queued_count)
            self.btn_start_all_queued.config(
                tooltip=tr("tip_start_all"),
                state="normal" if queued_count > 0 else "disabled",
            )
        self._sync_details_panel(valid_tasks, allow_animate=allow_animate)
        self._sync_contextual_toolbar_spacing()
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            ov_res.sync_live()

    def _on_details_primary_action(self):
        tids = self._get_selected_task_ids()
        valid = [self.queue.get_task(tid) for tid in tids]
        valid = [t for t in valid if t is not None]
        if any(t.status == TaskStatus.DOWNLOADING for t in valid):
            self.pause_selected()
        elif any(t.status == TaskStatus.QUEUED for t in valid):
            self.start_selected()
        elif any(t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED) for t in valid):
            self.resume_selected()

    def _open_details_task_folder(self):
        tids = self._get_selected_task_ids()
        folder = ""
        if tids:
            task = self.queue.get_task(tids[0])
            if task:
                raw_dir = os.path.dirname(os.path.abspath(task.output_path)) if task.output_path else ""
                if raw_dir and os.path.exists(raw_dir):
                    folder = raw_dir
                elif hasattr(self, "settings") and hasattr(self, "_detect_category"):
                    cat = self._detect_category(task.url or "", os.path.basename(task.output_path or ""))
                    folder = self.settings.get_category_path(cat)
        if not folder or not os.path.exists(folder):
            folder = self.settings.get_download_dir() if hasattr(self, "settings") else os.getcwd()
        try:
            if sys.platform == "win32":
                os.startfile(folder)
            else:
                import subprocess

                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, folder])
        except Exception:
            pass

    def _copy_details_link(self):
        self.copy_selected_url()

    def _close_details_overlay(self):
        self._details_dismissed = True
        self._details_dismissed_overlay = True
        self._sync_contextual_toolbar(allow_animate=True)

    def toggle_details_for_selection(self, event=None):
        """Toggles the Details panel open/closed for the active selection (e.g. Enter / Double-Click on Downloading)."""
        if not self.tree.selection():
            return
        is_mouse_dbl = bool(
            event is not None
            and getattr(event, "keysym", "") not in ("Return", "KP_Enter")
            and getattr(event, "num", None) == 1
        )
        if (
            is_mouse_dbl
            and (time.monotonic() - float(getattr(self, "_details_reopened_by_select_ts", 0.0) or 0.0)) < 0.40
            and tuple(self.tree.selection()) == getattr(self, "_details_reopened_by_select_sel", ())
        ):
            self._details_reopened_by_select_ts = 0.0
            return
        self._details_reopened_by_select_ts = 0.0
        panel = getattr(self, "details_panel", None)
        currently_open = bool(panel is not None and (panel.target_width > 0 or panel.cur_width > 0))
        if is_mouse_dbl and not currently_open:
            prev_closed_sel, prev_closed_ts = getattr(self, "_details_closed_by_deselect", ((), 0.0))
            if (
                prev_closed_sel
                and tuple(self.tree.selection()) == prev_closed_sel
                and (time.monotonic() - float(prev_closed_ts or 0.0)) < 0.50
            ):
                currently_open = True
        self._details_closed_by_deselect = ((), 0.0)
        new_dismissed = currently_open
        self._details_dismissed = new_dismissed
        self._details_dismissed_overlay = new_dismissed
        self._sync_contextual_toolbar(allow_animate=True)

    def _on_options_saved(self, new_lang: str):
        self._manual_batch_max_concurrent_override = None
        target_lang = new_lang if new_lang in ("id", "en") else self.settings.get_language()
        prev_lang = getattr(self, "_active_lang", None)
        if target_lang != prev_lang:
            self.apply_language(target_lang)
        self.refresh_theme_surfaces()
        if hasattr(self.settings, "get_monitor_clipboard"):
            if self.settings.get_monitor_clipboard():
                if getattr(self, "_clipboard_after_id", None) is None:
                    self._start_clipboard_monitor()
            else:
                self._stop_clipboard_monitor()
        if hasattr(self.settings, "get_autoclose_progress"):
            ac_val = self.settings.get_autoclose_progress()
            for pd in list(self.progress_dialogs.values()):
                if hasattr(pd, "sync_autoclose_setting"):
                    pd.sync_autoclose_setting(ac_val)
        if hasattr(self.settings, "get_auto_update_enabled"):
            if self.settings.get_auto_update_enabled():
                if (
                    not os.environ.get("PYTEST_CURRENT_TEST")
                    and getattr(self, "_update_check_timer_id", None) is None
                    and not getattr(self, "_update_check_in_flight", False)
                    and not getattr(self, "_update_in_progress", False)
                ):
                    from jpd_core.updater import AUTO_UPDATE_INITIAL_DELAY_MS

                    self._schedule_next_update_check(AUTO_UPDATE_INITIAL_DELAY_MS)
            else:
                self._cancel_scheduled_update_check()
        self._advance_slot_scheduler()

    def refresh_theme_surfaces(self):
        """Invalidates mesh/glass/motion/storage caches and refreshes panels after Settings Save."""
        try:
            AmbientMeshEngine.get_shared().invalidate_caches()
            self._refresh_sidebar_glass(force=True)
            if hasattr(self, "storage_card") and hasattr(self.storage_card, "refresh_path"):
                self.storage_card.refresh_path()
            self._refresh_right_glass(force=True)
            det = getattr(self, "details_panel", None)
            if det is not None and det.cur_width <= 0:
                det._panel_cache_key = None
                det._bg_alpha_key = None
                det._paint_state.pop("static_sig", None)
            if hasattr(self, "search_entry_capsule") and hasattr(self.search_entry_capsule, "_draw_bg"):
                self.search_entry_capsule._draw_bg()
            if hasattr(self, "tree"):
                self.tree._header_glass_key = None
                self.tree._viewport_glass_key = None
                self.tree._empty_card_key = None
                self.tree._redraw_header()
                self.tree._render_viewport()
                if is_reduced_motion():
                    self.tree._clear_all_shimmers()
                else:
                    self.tree._schedule_shimmer()
        except Exception:
            pass

    def open_options_dialog(self, initial_category: Optional[str] = None):
        drain_deferred_tk_gc()
        existing = getattr(self, "_options_dialog", None)
        if existing is not None:
            try:
                top = getattr(existing, "top", None)
                if top is not None and top.winfo_exists():
                    if initial_category:
                        existing.select_tab("save_to", move_focus=False)
                        disp_cat = get_category_display_name(get_canonical_category_key(initial_category))
                        if disp_cat in existing.categories:
                            existing.cat_var.set(disp_cat)
                            existing._on_cat_change()
                    top.deiconify()
                    top.lift()
                    top.focus_force()
                    return existing
            except Exception:
                self._options_dialog = None

        dlg = OptionsDialog(
            self.root,
            settings_manager=settings,
            on_save_callback=self._on_options_saved,
            ipc_server=getattr(self, "server", None),
            on_open_extension_guide=lambda parent_win=None: self.open_extension_install_docs(parent=parent_win),
            on_open_feedback=lambda parent_win=None: self.open_feedback_dialog(parent=parent_win),
            on_open_whats_new=lambda parent_win=None: self.open_whats_new_dialog(parent=parent_win),
            on_install_update=self._install_update_from_result,
        )
        self._options_dialog = dlg
        top = getattr(dlg, "top", None)
        if top is not None:
            def _clear_opt_ref(event=None, owner_top=top, owner_dlg=dlg):
                if event is None or getattr(event, "widget", None) is owner_top:
                    if getattr(self, "_options_dialog", None) is owner_dlg:
                        self._options_dialog = None
                    self._schedule_drain_pending_clipboard_url()

            try:
                top.bind("<Destroy>", _clear_opt_ref, add="+")
            except Exception:
                pass

        if initial_category:
            dlg.select_tab("save_to", move_focus=False)
            disp_cat = get_category_display_name(get_canonical_category_key(initial_category))
            if disp_cat in dlg.categories:
                dlg.cat_var.set(disp_cat)
                dlg._on_cat_change()
        return dlg

    def _on_category_double_click(self, event=None):
        selected = self.category_tree.selection()
        if not selected:
            return
        item_text = self.category_tree.item(selected[0], "text")
        cat_map = {
            "Video / Media": "Video",
            "Compressed": "Berkas Terkompresi",
            "Documents": "Dokumen",
            "Programs": "Program",
            "Music": "Musik",
        }
        cat = cat_map.get(item_text, "Video")
        self.open_options_dialog(initial_category=cat)

    def _get_page_title_for_key(self, key: str) -> str:
        key_map = {
            "all": "nav_all",
            "in_progress": "nav_in_progress",
            "finished": "nav_finished",
            "failed": "nav_failed",
            "video": "cat_video",
            "music": "cat_music",
            "pictures": "cat_pictures",
            "programs": "cat_programs",
            "documents": "cat_documents",
            "compressed": "cat_compressed",
        }
        return tr(key_map.get(key, "nav_all"))

    def _on_sidebar_item_click(self, key: str):
        self.active_category_filter = key
        for k, item in self.sidebar_items.items():
            item.set_active(k == key)
        if hasattr(self, "lbl_page_title") and self.lbl_page_title:
            self.lbl_page_title.config(text=self._get_page_title_for_key(key))
            self._update_header_layout()
        self._animate_sidebar_glide_to_active(key)
        self._tick_ui()

    def _animate_sidebar_glide_to_active(self, key: str):
        if not hasattr(self, "sidebar_glide_bar") or key not in self.sidebar_items:
            return
        target_item = self.sidebar_items[key]
        try:
            target_y = target_item.winfo_y() + 4
        except Exception:
            return

        if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                self.sidebar_glide_bar.place(x=2, y=target_y, width=3, height=24)
                self.sidebar_glide_bar.lift()
            except Exception:
                pass
            return

        try:
            start_y = self.sidebar_glide_bar.winfo_y()
        except Exception:
            start_y = target_y
        if start_y <= 0:
            start_y = target_y

        duration = 0.18
        start_time = time.perf_counter()

        def _step():
            elapsed = time.perf_counter() - start_time
            t = min(1.0, elapsed / duration)
            progress = 1.0 - (1.0 - t) ** 3  # Cubic ease-out
            cur_y = int(start_y + (target_y - start_y) * progress)
            try:
                self.sidebar_glide_bar.place(x=2, y=cur_y, width=3, height=24)
                self.sidebar_glide_bar.lift()
            except Exception:
                return
            if t < 1.0:
                self.root.after(16, _step)
            else:
                try:
                    self.sidebar_glide_bar.place(x=2, y=target_y, width=3, height=24)
                    self.sidebar_glide_bar.lift()
                except Exception:
                    pass

        _step()

    def _on_sidebar_item_double_click(self, key: str):
        cat_map = {
            "video": "Video",
            "music": "Musik",
            "pictures": "Gambar",
            "programs": "Program",
            "documents": "Dokumen",
            "compressed": "Berkas Terkompresi",
        }
        if key in cat_map:
            self.open_options_dialog(initial_category=cat_map[key])
        else:
            self.open_options_dialog()

    def open_add_url_dialog(self, prefill_url: Optional[str] = None):
        if prefill_url is not None:
            self._add_url_dialog = AddUrlDialog(
                self.root,
                on_submit=self._show_download_info_for_url,
                initial_url=str(prefill_url),
            )
            try:
                top_add = self._add_url_dialog.top
                top_add.bind(
                    "<Destroy>",
                    lambda e, t=top_add: self._schedule_drain_pending_clipboard_url() if getattr(e, "widget", None) is t else None,
                    add="+",
                )
            except Exception:
                pass
            return

        # Auto-detect clipboard URL when user opens Add URL manually
        clipboard_url = ""
        try:
            clip = self.root.clipboard_get().strip()
            if clip.startswith("http://") or clip.startswith("https://"):
                clipboard_url = clip
        except Exception:
            pass

        if not clipboard_url:
            self._add_url_dialog = AddUrlDialog(self.root, on_submit=self._show_download_info_for_url)
            try:
                top_add = self._add_url_dialog.top
                top_add.bind(
                    "<Destroy>",
                    lambda e, t=top_add: self._schedule_drain_pending_clipboard_url() if getattr(e, "widget", None) is t else None,
                    add="+",
                )
            except Exception:
                pass
        else:
            self._show_download_info_for_url(clipboard_url)

    def show_progress_selected(self) -> Optional[DownloadProgressDialog]:
        """Opens or brings to front the single DownloadProgressDialog for the selected task."""
        tid = self._get_selected_task_id()
        if not tid:
            return None
        return self.show_progress_for_task(tid)

    def show_progress_for_task(
        self,
        task_id: str,
        *,
        override_parts: Optional[int] = None,
    ) -> Optional[DownloadProgressDialog]:
        """Single-source factory enforcing at most ONE DownloadProgressDialog per task.

        If a dialog already exists for `task_id`, brings it to front and flushes deferred UI immediately.
        Otherwise creates a fresh dialog hydrated with the task's live state and attaches callbacks.
        """
        existing = self.progress_dialogs.get(task_id)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    existing.bring_to_front()
                    return existing
            except Exception:
                pass
            self.progress_dialogs.pop(task_id, None)

        task = self.queue.get_task(task_id)
        if task is None:
            return None

        part_snap = getattr(task, "latest_part_progress", None)
        if override_parts is not None and override_parts > 0:
            eff_parts = 1 if task.resume_supported is False else int(override_parts)
        elif part_snap:
            eff_parts = max(1, min(32, len(part_snap)))
        elif task.resume_supported is False:
            eff_parts = 1
        else:
            eff_parts = max(1, int(getattr(task, "num_parts", 0) or self.settings.get_max_connections() or 4))

        init_n = self._translate_resume_notice(task.resume_notice) if task.resume_notice else None
        dlg = DownloadProgressDialog(
            parent=self.root,
            task_id=task_id,
            url=task.url,
            output_path=task.output_path,
            total_bytes=int(task.total_bytes or 0),
            parts=eff_parts,
            resume_supported=task.resume_supported,
            initial_notice=init_n,
            initial_autoclose=self.settings.get_autoclose_progress(),
            initial_speed_limit_bps=int(getattr(task, "speed_limit_bps", 0) or 0),
            is_stream=bool(getattr(task, "is_stream", False)),
            on_pause=lambda tid: self.pause_task_by_id(tid),
            on_cancel=lambda tid: self.cancel_task_from_progress_dialog(tid),
            on_resume=lambda tid: self.resume_task_by_id(tid),
            on_speed_limit_change=lambda bps, t=task: setattr(t, "speed_limit_bps", int(bps or 0)),
            on_close=lambda tid: self._on_progress_dialog_closed(tid),
        )
        if init_n and task.resume_notice:
            dlg._raw_notice_text = task.resume_notice
        self.progress_dialogs[task_id] = dlg

        # Hydrate live metrics & state immediately so reopened dialogs never appear stale/blank
        curr_b = int(task.bytes_downloaded or 0)
        tot_b = int(task.total_bytes or 0)
        curr_spd = float(self.task_speeds.get(task_id, 0.0) or 0.0)
        phase = self._task_phases.get(task_id)
        if curr_b > 0 or part_snap:
            dlg.update_progress(curr_b, tot_b, curr_spd, part_progress=part_snap)
        if phase == "merging":
            dlg.set_merging()
        elif task.status == TaskStatus.PAUSED:
            dlg.set_paused()
        elif task.status == TaskStatus.QUEUED:
            cur_lang = getattr(self, "_active_lang", None)
            q_notice = tr("tip_waiting_for_slot", lang=cur_lang) if self.is_waiting_for_slot(task_id) else None
            dlg.set_queued(q_notice)
        elif task.status == TaskStatus.FAILED:
            dlg.set_failed(self._translate_user_error(task.error))
        elif task.status == TaskStatus.COMPLETED:
            dlg.set_complete(tot_b or curr_b, auto_close=False)
        elif task.status == TaskStatus.DOWNLOADING and tot_b <= 0 and curr_b <= 0:
            dlg.set_probing()
        return dlg

    def _show_download_info_for_url(
        self,
        url: str,
        *,
        from_clipboard: bool = False,
        input_guard_sec: float = 0.0,
        steal_focus: bool = True,
    ):
        raw_title = self.engine.get_filename(url)
        category = self._detect_category(url, raw_title)
        title = self._get_clean_title_with_ext(url, raw_title, category)
        from jpd_core.stream_fragment import build_ytdlp_format_opts, is_stream_video_url, resolve_ffmpeg_executable

        is_yt = is_stream_video_url(url)

        dlg_ref: dict[str, Any] = {}
        probe_state: dict[str, Any] = {"meta": None, "task_id": None}

        def on_action(action: DialogAction, final_url: str, final_path: str, chosen_parts: int):
            self._schedule_drain_pending_clipboard_url()
            if action == DialogAction.CANCEL:
                return

            dlg_inst = dlg_ref.get("dlg")
            current_size = dlg_inst.probed_size if dlg_inst is not None else 0
            meta = dict(dlg_inst.probe_meta) if (dlg_inst is not None and getattr(dlg_inst, "probe_meta", None)) else probe_state.get("meta")
            task_id = self.queue.add_task(url=final_url, output_path=final_path)
            probe_state["task_id"] = task_id
            task = self.queue.get_task(task_id)
            if task:
                if meta and final_url == url:
                    self._apply_probe_info_to_task(task_id, meta)
                elif current_size > 0:
                    task.total_bytes = current_size

            if action == DialogAction.START:
                prog_dlg = self.show_progress_for_task(task_id, override_parts=chosen_parts)
                tok_start = self._reserve_single_slot(task_id)
                self._run_task_thread(task_id, parts=chosen_parts, progress_dlg=prog_dlg, _pre_reserved_token=tok_start)
            elif action == DialogAction.LATER:
                if task:
                    task.status = TaskStatus.QUEUED
                    self._persist_queue(force=True)
                    self._notify_task_state_changed()

        is_susp_manual, warn_manual = self._check_file_security(title)
        tier_manual = get_filename_warning_tier(title)
        dlg = DownloadInfoDialog(
            parent=self.root,
            url=url,
            title=title,
            probed_size=0,
            category=category,
            on_action=on_action,
            is_suspicious=is_susp_manual,
            security_warning=warn_manual,
            security_severity=tier_manual,
            is_probing=not is_yt,
            input_guard_sec=input_guard_sec,
            steal_focus=steal_focus,
        )
        dlg_ref["dlg"] = dlg
        self._last_download_info_dialog = dlg
        if from_clipboard:
            self._clipboard_info_dialog = dlg
        try:
            top_info = dlg.top
            def _on_info_destroy(event=None, owner_top=top_info, owner_dlg=dlg):
                if event is None or getattr(event, "widget", None) is owner_top:
                    if getattr(self, "_clipboard_info_dialog", None) is owner_dlg:
                        self._clipboard_info_dialog = None
                    if getattr(self, "_last_download_info_dialog", None) is owner_dlg:
                        self._last_download_info_dialog = None
                    self._schedule_drain_pending_clipboard_url()
            top_info.bind("<Destroy>", _on_info_destroy, add="+")
        except Exception:
            pass

        def probe_worker():
            pinfo: dict[str, Any] = {}
            if is_yt:
                try:
                    import yt_dlp
                    ydl_opts = {"quiet": True, "skip_download": True, "no_warnings": True}
                    ydl_opts.update(build_ytdlp_format_opts(resolve_ffmpeg_executable()))
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:  # type: ignore[arg-type]
                        info = ydl.extract_info(url, download=False)
                        size = info.get("filesize") or info.get("filesize_approx") or 0
                        if not size and "formats" in info and info["formats"]:
                            for fmt in reversed(info["formats"]):
                                if fmt.get("filesize"):
                                    size = fmt["filesize"]
                                    break
                        if size > 0:
                            pinfo = {"ok": True, "content_length": int(size), "accept_ranges": True, "probed_at": time.time()}
                except Exception:
                    pass
            else:
                try:
                    _p_to, _p_ret, _p_bo = self._get_connection_preset()
                    pinfo = self.engine.probe_info(
                        url,
                        timeout=_p_to,
                        max_retries=_p_ret,
                        backoff_factor=_p_bo,
                    )
                except Exception:
                    pinfo = {}

            if pinfo:
                probe_state["meta"] = dict(pinfo)
                def apply_probe(meta=dict(pinfo)):
                    try:
                        if dlg and hasattr(dlg, "top") and dlg.top.winfo_exists():
                            dlg.update_probed_info(meta)
                        tid_created = probe_state.get("task_id")
                        if tid_created:
                            t_cur = self.queue.get_task(tid_created)
                            if t_cur and t_cur.status == TaskStatus.QUEUED and t_cur.url == url:
                                self._apply_probe_info_to_task(tid_created, meta)
                                self._persist_queue(force=False)
                    except Exception:
                        pass
                self._post_to_main(apply_probe)

        force_probe = os.environ.get("JPD_FORCE_DIALOG_PROBE") == "1"
        if force_probe or not os.environ.get("PYTEST_CURRENT_TEST"):
            threading.Thread(target=probe_worker, daemon=True).start()

    def _get_selected_task_id(self) -> Optional[str]:
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _get_selected_task_ids(self) -> list[str]:
        return list(self.tree.selection())

    def resume_selected(self):
        raw_sel = self._get_selected_task_ids()
        tids = [
            tid
            for tid in raw_sel
            if (t := self.queue.get_task(tid)) is not None
            and t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.QUEUED)
        ]
        if tids:
            is_single_explicit = len(raw_sel) == 1 and len(tids) == 1
            self._dispatch_tasks_via_scheduler(tids, force_single=is_single_explicit)
        else:
            self._sync_contextual_toolbar()

    def start_selected(self):
        """Starts selected Queued items and resumes any Paused/Failed/Cancelled items in the selection.

        Explicit action on a single item (Start, Resume, or Retry) always runs immediately while still
        reserving an occupied slot in the central scheduler; multi-selection (>1) obeys Max simultaneous downloads.
        """
        raw_sel = self._get_selected_task_ids()
        tids = [
            tid
            for tid in raw_sel
            if (t := self.queue.get_task(tid)) is not None
            and t.status in (TaskStatus.QUEUED, TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED)
        ]
        if not tids:
            self._sync_contextual_toolbar()
            return
        is_single_explicit = len(raw_sel) == 1 and len(tids) == 1
        self._dispatch_tasks_via_scheduler(tids, force_single=is_single_explicit)

    def pause_selected(self):
        tids = self._get_selected_task_ids()
        for tid in tids:
            task = self.queue.get_task(tid)
            # Only Downloading items are paused; Queued items remain waiting for manual Start
            if task and task.status == TaskStatus.DOWNLOADING:
                self.pause_task_by_id(tid)
        self._sync_contextual_toolbar()

    def _is_askyesno_monkeypatched(self) -> bool:
        try:
            if _tk_messagebox.askyesno is not _ORIG_TK_ASKYESNO:
                return True
            mod = sys.modules.get("jpd_gui.app")
            mb = getattr(mod, "messagebox", None) if mod is not None else None
            if mb is not None and getattr(mb, "askyesno", _ORIG_TK_ASKYESNO) is not _ORIG_TK_ASKYESNO:
                return True
        except Exception:
            pass
        return False

    def delete_selected(self, confirm: bool = True, delete_files: Optional[bool] = None):
        tids = self._get_selected_task_ids()
        if not tids:
            return
        tasks_map = {tid: self.queue.get_task(tid) for tid in tids}
        disk_paths: dict[str, str] = {}
        for tid, task in tasks_map.items():
            p = getattr(task, "output_path", None) if task is not None else None
            if p and os.path.isfile(p) and not os.path.islink(p):
                disk_paths[tid] = p

        effective_delete_files = bool(delete_files) if delete_files is not None else False
        should_confirm = confirm and self.settings.get_confirm_on_delete()
        if should_confirm:
            count = len(tids)
            self._blocking_modal_depth += 1
            try:
                if self._is_askyesno_monkeypatched():
                    msg = tr("confirm_delete_msg", count=count) if count > 1 else tr("confirm_delete_single")
                    confirmed = bool(messagebox.askyesno(tr("confirm_delete_title"), msg, parent=self.root))
                else:
                    from jpd_gui.dialogs import DeleteConfirmDialog

                    single_name = ""
                    if count == 1:
                        t0 = tasks_map.get(tids[0])
                        if t0 is not None and getattr(t0, "output_path", None):
                            single_name = os.path.basename(t0.output_path)
                    dlg = DeleteConfirmDialog(
                        self.root,
                        count=count,
                        single_filename=single_name,
                        existing_file_count=len(disk_paths),
                    )
                    self._last_delete_confirm_dialog = dlg
                    confirmed, chosen_del_files = dlg.wait()
                    if delete_files is None:
                        effective_delete_files = chosen_del_files
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not confirmed:
                return

        delete_errors: list[str] = []
        for tid in tids:
            p = disk_paths.get(tid)
            self.delete_task_by_id(tid)
            if effective_delete_files and p and os.path.isfile(p) and not os.path.islink(p):
                try:
                    os.remove(p)
                except Exception as e:
                    log_download_error(logger, "Delete file failed", e, task_id=tid, context="delete_file")
                    delete_errors.append(self._translate_user_error(e, context="delete_file"))

        self._sync_contextual_toolbar()
        if delete_errors:
            messagebox.showerror(
                tr("delete_error_title"),
                tr("delete_error_msg", err=delete_errors[0]),
                parent=self.root,
            )

    @staticmethod
    def resolve_extension_install_docs_path() -> Optional[str]:
        """Resolves local `docs/EXTENSION_INSTALL.md` across source checkout and frozen builds."""
        candidates: list[str] = []
        try:
            repo_root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
            candidates.append(os.path.join(repo_root, "docs", "EXTENSION_INSTALL.md"))
        except Exception:
            pass
        candidates.append(os.path.abspath(os.path.join("docs", "EXTENSION_INSTALL.md")))
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            candidates.append(os.path.join(exe_dir, "docs", "EXTENSION_INSTALL.md"))
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidates.append(os.path.join(meipass, "docs", "EXTENSION_INSTALL.md"))
        for cand in candidates:
            if os.path.isfile(cand):
                return cand
        return None

    @staticmethod
    def resolve_extensions_dir_path() -> Optional[str]:
        """Resolves the packaged extensions parent directory (containing extension-chromium / extension-firefox)."""
        candidates: list[str] = []
        if getattr(sys, "frozen", False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            candidates.append(os.path.join(exe_dir, "extensions"))
            candidates.append(os.path.join(exe_dir, "dist"))
            candidates.append(os.path.join(exe_dir, "extension-chromium"))
        try:
            repo_root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
            if os.path.isdir(os.path.join(repo_root, "dist", "extension-chromium")):
                candidates.append(os.path.join(repo_root, "dist"))
            candidates.append(os.path.join(repo_root, "extensions"))
            candidates.append(os.path.join(repo_root, "extension"))
        except Exception:
            pass
        for cand in candidates:
            if os.path.isdir(cand):
                return os.path.abspath(cand)
        return None

    def open_extension_install_docs(
        self,
        parent: Optional[tk.Misc] = None,
        *,
        show_never_again: bool = True,
    ) -> bool:
        """Opens the in-app Liquid Glass visual step-by-step browser extension installation guide popup."""
        target_parent = parent if (parent is not None and parent.winfo_exists()) else self.root
        existing = getattr(self, "_ext_guide_dialog", None)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    if getattr(existing, "parent", None) is target_parent:
                        existing.top.deiconify()
                        existing.top.lift()
                        existing.btn_close.focus_set()
                        return True
                    existing.close()
            except Exception:
                self._ext_guide_dialog = None

        from jpd_gui.dialogs import ExtensionInstallGuideDialog

        doc_path = self.resolve_extension_install_docs_path()
        ext_dir = self.resolve_extensions_dir_path()

        def _open_md():
            if not doc_path:
                return
            try:
                os.startfile(doc_path)
            except Exception as exc:
                logger.warning("Could not open extension install docs %s: %s", doc_path, exc)

        def _open_dir():
            if not ext_dir:
                return
            try:
                os.startfile(ext_dir)
            except Exception as exc:
                logger.warning("Could not open extensions folder %s: %s", ext_dir, exc)

        def _on_closed():
            if getattr(self, "_ext_guide_dialog", None) is dlg:
                self._ext_guide_dialog = None

        dlg = ExtensionInstallGuideDialog(
            target_parent,
            extensions_dir=ext_dir,
            docs_path=doc_path,
            on_open_folder=_open_dir if ext_dir else None,
            on_open_docs=_open_md if doc_path else None,
            on_close=_on_closed,
            show_never_again=show_never_again,
            settings_manager=self.settings,
        )
        self._ext_guide_dialog = dlg
        return True

    def open_feedback_dialog(self, parent: Optional[tk.Misc] = None) -> bool:
        """Opens the hybrid Feedback & Bug Report dialog (GitHub Issues, Discord PM, Email)."""
        target_parent = parent if (parent is not None and parent.winfo_exists()) else self.root
        existing = getattr(self, "_feedback_dialog", None)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    if getattr(existing, "parent", None) is target_parent:
                        existing.top.deiconify()
                        existing.top.lift()
                        return True
                    existing.close()
            except Exception:
                self._feedback_dialog = None

        from jpd_gui.dialogs import FeedbackDialog

        def _on_closed():
            if getattr(self, "_feedback_dialog", None) is dlg:
                self._feedback_dialog = None

        dlg = FeedbackDialog(target_parent, on_close=_on_closed)
        self._feedback_dialog = dlg
        return True

    def open_whats_new_dialog(
        self,
        parent: Optional[tk.Misc] = None,
        version: Optional[str] = None,
        on_after_close: Optional[Callable[[], None]] = None,
    ) -> bool:
        """Opens the 'What's New in vX.Y.Z' changelog popup."""
        from jpd_core.updater import APP_VERSION

        target_parent = parent if (parent is not None and parent.winfo_exists()) else self.root
        existing = getattr(self, "_whats_new_dialog", None)
        if existing is not None:
            try:
                if existing.top.winfo_exists():
                    if getattr(existing, "parent", None) is target_parent:
                        existing.top.deiconify()
                        existing.top.lift()
                        return True
                    existing.close()
            except Exception:
                self._whats_new_dialog = None

        from jpd_gui.dialogs import WhatsNewDialog

        def _on_closed():
            if getattr(self, "_whats_new_dialog", None) is dlg:
                self._whats_new_dialog = None
            if callable(on_after_close):
                try:
                    on_after_close()
                except Exception:
                    pass

        dlg = WhatsNewDialog(
            target_parent,
            version=version or APP_VERSION,
            lang=self.settings.get_language(),
            on_close=_on_closed,
        )
        self._whats_new_dialog = dlg
        return True

    def _maybe_show_startup_onboarding(self) -> Optional[str]:
        """Shows post-update 'What's New' (once) and Extension Guide on startup until 'Never show again' is checked."""
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return None
        try:
            if not self.root.winfo_exists():
                return None
        except Exception:
            return None

        self._startup_onboarding_pending = False

        from jpd_core.updater import APP_VERSION, is_newer_version

        last_seen = (
            self.settings.get_last_seen_version()
            if hasattr(self.settings, "get_last_seen_version")
            else str(self.settings.data.get("last_seen_version", "") or "").strip()
        )
        had_existing = bool(getattr(self.settings, "had_existing_config_on_load", False))
        fresh_installer = bool(self.settings.data.get("fresh_installer_setup", False))
        show_guide = (
            self.settings.get_show_extension_guide_on_startup()
            if hasattr(self.settings, "get_show_extension_guide_on_startup")
            else True
        )

        # 1. Post-update case: show What's New once, and if user hasn't dismissed Extension Guide yet,
        # chain Extension Guide cleanly right after What's New closes.
        upgraded = (bool(last_seen) and is_newer_version(APP_VERSION, last_seen)) or (
            not last_seen and had_existing and not fresh_installer
        )
        if upgraded:
            self.settings.update_fields(last_seen_version=APP_VERSION, fresh_installer_setup=False)

            def _after_whats_new():
                still_show = (
                    self.settings.get_show_extension_guide_on_startup()
                    if hasattr(self.settings, "get_show_extension_guide_on_startup")
                    else True
                )
                if still_show and not getattr(self, "_shutting_down", False) and not getattr(self, "_is_destroyed", False):
                    self.open_extension_install_docs(parent=self.root, show_never_again=True)

            self.open_whats_new_dialog(
                parent=self.root,
                version=APP_VERSION,
                on_after_close=_after_whats_new if show_guide else None,
            )
            return "whats_new"

        # Record current version so future updates detect the version jump cleanly
        if last_seen != APP_VERSION or fresh_installer:
            self.settings.update_fields(last_seen_version=APP_VERSION, fresh_installer_setup=False)

        # 2. Always show Extension Setup Guide on startup until the user checks "Never show this again"
        if show_guide:
            self.open_extension_install_docs(parent=self.root, show_never_again=True)
            return "extension_guide"
        return None

    def open_selected_folder(self):
        target_dir: Optional[str] = None
        tid = self._get_selected_task_id()
        if tid:
            task = self.queue.get_task(tid)
            if task and os.path.exists(os.path.dirname(task.output_path)):
                target_dir = os.path.dirname(task.output_path)
        if not target_dir:
            target_dir = self.settings.get_category_path("General")
            try:
                os.makedirs(target_dir, exist_ok=True)
            except Exception:
                pass
        if target_dir and os.path.exists(target_dir):
            os.startfile(target_dir)

    def on_double_click_item(self, event=None):
        tids = self._get_selected_task_ids()
        if not tids:
            return
        if len(tids) > 1:
            valid = [self.queue.get_task(t) for t in tids]
            valid = [t for t in valid if t is not None]
            if any(t.status == TaskStatus.DOWNLOADING for t in valid):
                self.toggle_details_for_selection(event)
                return
            if any(t.status == TaskStatus.QUEUED for t in valid):
                self.start_selected()
                return
            if any(t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED) for t in valid):
                self.resume_selected()
                return
        tid = tids[0]
        task = self.queue.get_task(tid)
        if not task:
            return
        if task.status == TaskStatus.COMPLETED:
            self.open_selected_file()
        elif task.status in (TaskStatus.QUEUED, TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED):
            self._dispatch_tasks_via_scheduler([tid], force_single=True)
        elif task.status == TaskStatus.DOWNLOADING:
            self.toggle_details_for_selection(event)

    def show_about(self):
        messagebox.showinfo(
            tr("about_dialog_title"),
            tr("about_dialog_body"),
        )

    def delete_completed(self, confirm: bool = True):
        """Removes all completed downloads from the list without deleting files on disk."""
        completed = self.queue.list_tasks(status=TaskStatus.COMPLETED)
        if not completed:
            self._sync_contextual_toolbar()
            return
        should_confirm = confirm and len(completed) > 1 and self.settings.get_confirm_on_delete()
        if should_confirm:
            msg = tr("confirm_clear_finished_msg", count=len(completed))
            self._blocking_modal_depth += 1
            try:
                confirmed = messagebox.askyesno(tr("confirm_clear_finished_title"), msg, parent=self.root)
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not confirmed:
                return
        for task in completed:
            self.delete_task_by_id(task.task_id)
        self._sync_contextual_toolbar()

    def open_selected_file(self):
        tid = self._get_selected_task_id()
        if tid:
            task = self.queue.get_task(tid)
            if task and os.path.exists(task.output_path):
                os.startfile(task.output_path)
            else:
                self.open_selected_folder()

    def copy_selected_url(self):
        tid = self._get_selected_task_id()
        if tid:
            task = self.queue.get_task(tid)
            if task and task.url:
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(task.url)
                    try:
                        self.root.update_idletasks()
                    except Exception:
                        pass
                    from jpd_core.clipboard import mark_internal_clipboard_copy
                    mark_internal_clipboard_copy(task.url)
                except Exception:
                    pass

    def delete_selected_file_from_disk(self):
        tid = self._get_selected_task_id()
        if not tid:
            return
        task = self.queue.get_task(tid)
        if not task:
            return
        if self.settings.get_confirm_on_delete():
            fname = os.path.basename(task.output_path)
            self._blocking_modal_depth += 1
            try:
                ans = messagebox.askyesno(
                    tr("confirm_delete_file_title"),
                    tr("confirm_delete_file_msg", fname=fname),
                    parent=self.root,
                )
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not ans:
                return
        p = task.output_path
        self.delete_task_by_id(tid)
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception as e:
                log_download_error(logger, "Delete file failed", e, task_id=tid, context="delete_file")
                user_err = self._translate_user_error(e, context="delete_file")
                messagebox.showerror(tr("delete_error_title"), tr("delete_error_msg", err=user_err), parent=self.root)

    def apply_language(self, lang: str):
        """Applies language ('id' or 'en') across every live window, widget, canvas cache, overlay, and open dialog.

        Expects settings to hold the target language (though ensures runtime alignment without redundant disk writes
        if already saved). Each UI section is isolated in its own try/except so a single component failure cannot
        abort subsequent components. Transient dialogs (AddUrlDialog / DownloadInfoDialog) read active language via
        tr() / settings.get_language() whenever opened.
        """
        norm_lang = "en" if str(lang or "").lower() == "en" else "id"
        self._active_lang = norm_lang
        try:
            if self.settings.get_language() != norm_lang:
                self.settings.set_language(norm_lang)
        except Exception:
            logger.exception("apply_language(%s): failed ensuring settings language", norm_lang)

        def _step(name: str, fn):
            try:
                fn()
            except Exception:
                logger.exception("apply_language(%s): section '%s' failed", norm_lang, name)

        # 1. Window title
        _step("window_title", lambda: self.root.title(tr("app_name", lang=norm_lang)))

        # 2. Menubar & table context menu
        def _upd_menus():
            self._build_menu()
            self._build_context_menu()

        _step("menus", _upd_menus)

        # 3. System tray menu
        def _upd_tray():
            new_m = self._build_tray_menu()
            if hasattr(self, "tray_icon") and self.tray_icon and new_m:
                self.tray_icon.menu = new_m

        _step("tray_menu", _upd_tray)

        # 4. Header, search placeholder, compact toolbar & tooltips
        def _upd_header_and_toolbar():
            if hasattr(self, "lbl_page_title") and self.lbl_page_title:
                self.lbl_page_title.config(text=self._get_page_title_for_key(self.active_category_filter))
            if hasattr(self, "btn_add") and self.btn_add:
                self.btn_add.config(text=tr("tb_add_url", lang=norm_lang), tooltip=tr("tip_add", lang=norm_lang))
            if hasattr(self, "btn_opts") and self.btn_opts:
                self.btn_opts.config(text="", tooltip=tr("tip_settings", lang=norm_lang))
            if hasattr(self, "btn_compact_folder") and self.btn_compact_folder:
                self.btn_compact_folder.config(tooltip=tr("tip_folder", lang=norm_lang))
            if hasattr(self, "btn_hamburger") and self.btn_hamburger:
                self.btn_hamburger.config(tooltip=tr("tip_toggle_sidebar", lang=norm_lang))

            if hasattr(self, "search_entry") and self.search_entry:
                new_ph = tr("tb_search_placeholder", lang=norm_lang)
                KNOWN_PHS = {
                    "Cari unduhan",
                    "Cari unduhan...",
                    "Search downloads",
                    "Search downloads...",
                    "Cari...",
                    "Search...",
                    "",
                }
                if hasattr(self, "search_entry_capsule") and self.search_entry_capsule:
                    old_ph = self.search_entry_capsule.placeholder
                    cur_raw = self.search_entry.get().strip()
                    self.search_entry_capsule._full_placeholder = new_ph
                    self.search_entry_capsule.placeholder = new_ph
                    if cur_raw == old_ph or cur_raw in KNOWN_PHS:
                        self.search_entry.delete(0, tk.END)
                        self.search_entry.insert(0, new_ph)
                        self.search_entry.config(fg=THEME["text_secondary"])
                else:
                    cur_s = self.search_entry.get().strip()
                    if cur_s in KNOWN_PHS:
                        self.search_entry.delete(0, tk.END)
                        self.search_entry.insert(0, new_ph)
                        self.search_entry.config(fg=THEME["text_secondary"])
            self._update_header_layout()
            self._sync_contextual_toolbar(allow_animate=False)
            self.toolbar_buttons = [
                (self.btn_add, tr("tip_add", lang=norm_lang)),
                (self.btn_opts, tr("tip_settings", lang=norm_lang)),
                (
                    self.btn_toggle_pause_resume,
                    tr("tip_resume", lang=norm_lang)
                    if (self.btn_toggle_pause_resume and self.btn_toggle_pause_resume.cget("icon") == "resume")
                    else tr("tip_pause", lang=norm_lang),
                ),
                (self.btn_delete, tr("tip_delete", lang=norm_lang)),
                (self.btn_clean, tr("tip_clear", lang=norm_lang)),
                (self.btn_start_all_queued, tr("tip_start_all", lang=norm_lang)),
            ]

        _step("header_and_toolbar", _upd_header_and_toolbar)

        # 5. Transfer Strip labels
        def _upd_transfer_strip():
            if hasattr(self, "stat_bar") and hasattr(self.stat_bar, "refresh_labels"):
                self.stat_bar.refresh_labels()

        _step("transfer_strip", _upd_transfer_strip)

        # 6. Sidebar sections, navigation items, and Storage card
        def _upd_sidebar():
            if hasattr(self, "lbl_sec_pustaka") and self.lbl_sec_pustaka:
                self.lbl_sec_pustaka.config(text=tr("sec_library", lang=norm_lang))
            if hasattr(self, "lbl_sec_kategori") and self.lbl_sec_kategori:
                self.lbl_sec_kategori.config(text=tr("sec_categories_short", lang=norm_lang))
            if hasattr(self, "frame_sec_kategori") and self.frame_sec_kategori:
                self.frame_sec_kategori._redraw(force=True)
            if hasattr(self, "storage_card") and self.storage_card:
                self.storage_card.lbl_title.config(text=tr("sec_saving_to", lang=norm_lang))
                self.storage_card.btn_open.config(text=tr("sb_open_folder", lang=norm_lang), tooltip=tr("tip_folder", lang=norm_lang))
                tip = getattr(self.storage_card.btn_open, "tooltip_obj", None)
                if tip:
                    tip.set_text(tr("tip_folder", lang=norm_lang))
                self.storage_card._redraw(force=True)

            key_map = {
                "all": "nav_all",
                "in_progress": "nav_in_progress",
                "finished": "nav_finished",
                "failed": "nav_failed",
                "video": "cat_video",
                "music": "cat_music",
                "pictures": "cat_pictures",
                "programs": "cat_programs",
                "documents": "cat_documents",
                "compressed": "cat_compressed",
            }
            for k, tr_k in key_map.items():
                if k in self.sidebar_items:
                    self.sidebar_items[k].set_label(tr(tr_k, lang=norm_lang))

        _step("sidebar_and_storage", _upd_sidebar)

        # 7. Table headings, row status/Retry labels, empty state, and status bar
        def _upd_table_and_statusbar():
            if hasattr(self, "empty_state_frame") and self.empty_state_frame:
                self.empty_state_frame.itemconfigure(self.empty_state_title_id, text=tr("empty_title", lang=norm_lang))
                self.empty_state_frame.itemconfigure(self.empty_state_desc_id, text=tr("empty_desc", lang=norm_lang))
                if hasattr(self, "btn_empty_add") and self.btn_empty_add:
                    self.btn_empty_add.config(text=tr("empty_btn", lang=norm_lang), tooltip=tr("tip_add", lang=norm_lang))
            self._tick_ui()
            if hasattr(self, "lbl_settings_notice") and getattr(self, "_corrupt_notice_backup", None):
                self.lbl_settings_notice.config(
                    text=tr("settings_corrupt_notice", backup=os.path.basename(self._corrupt_notice_backup), lang=norm_lang)
                )
            if (
                (hasattr(self, "lbl_resume_notice") and getattr(self, "_resume_notice_raw", None))
                or (hasattr(self, "lbl_update_notice") and getattr(self, "_update_notice_state", None))
            ):
                self._reflow_statusbar()
            if hasattr(self, "tree") and hasattr(self.tree, "refresh_language"):
                self.tree.refresh_language()

        _step("table_and_statusbar", _upd_table_and_statusbar)

        # 8. Details panel snapshot & redraw
        def _upd_details():
            panel = getattr(self, "details_panel", None)
            if panel is None:
                return
            tids = self._get_selected_task_ids()
            valid_tasks = [t for t in (self.queue.get_task(tid) for tid in tids) if t is not None]
            panel._paint_state.pop("static_sig", None)
            self._details_slide_snap = build_details_snapshot(self, valid_tasks, lang=norm_lang)
            self._sync_details_panel(valid_tasks, allow_animate=False)
            if panel.cur_width > 0 or panel.target_width > 0:
                panel._redraw_fg()

        _step("details_panel", _upd_details)

        # 9. ResizeOverlay & transition overlay cached text/button bitmaps
        def _upd_overlays():
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and hasattr(ov_res, "invalidate_text_caches"):
                ov_res.invalidate_text_caches()
            tr_ov = getattr(self, "_transition_overlay", None)
            if tr_ov is not None and hasattr(tr_ov, "_sc_caches") and isinstance(tr_ov._sc_caches, dict):
                fb_s = tr_ov._sc_caches.get("fallback_pils")
                if isinstance(fb_s, dict):
                    fb_s.clear()

        _step("overlays", _upd_overlays)

        # 10. Active completion & progress modals (queued completion items read tr() on creation)
        def _upd_dialogs():
            comp_dlg = getattr(self, "_complete_dialog", None)
            if comp_dlg is not None and hasattr(comp_dlg, "refresh_language"):
                comp_dlg.refresh_language()
            ext_dlg = getattr(self, "_ext_guide_dialog", None)
            if ext_dlg is not None and hasattr(ext_dlg, "refresh_language"):
                ext_dlg.refresh_language()
            for pd in list(getattr(self, "progress_dialogs", {}).values()):
                if pd is not None and hasattr(pd, "refresh_language"):
                    pd.refresh_language()
                    raw_n = getattr(pd, "_raw_notice_text", None)
                    if raw_n:
                        pd.set_notice(self._translate_resume_notice(raw_n, lang=norm_lang), raw_message=raw_n)

        _step("open_dialogs", _upd_dialogs)

    def set_language(self, lang: str):
        """Saves and applies the application language ('id' or 'en') across the entire UI."""
        norm_lang = "en" if str(lang or "").lower() == "en" else "id"
        self.settings.set_language(norm_lang)
        self.apply_language(norm_lang)

    def sort_by_column(self, col: str):
        col_map = {"name": 0, "status": 1, "size": 2, "speed": 3}
        idx = col_map.get(col, 0)

        def _sort_key(item_id: str):
            rec = self.tree.item(item_id)
            vals = rec.get("values", ()) if isinstance(rec, dict) else ()
            meta = rec.get("meta", {}) if isinstance(rec, dict) else {}
            if col == "size" and isinstance(meta, dict) and "total_bytes" in meta:
                return (0, int(meta.get("total_bytes", 0)))
            if col == "speed" and isinstance(meta, dict) and "speed_bps" in meta:
                return (0, float(meta.get("speed_bps", 0.0)))
            raw = str(vals[idx]) if len(vals) > idx else ""
            return (1, raw.lower())

        items = sorted(self.tree.get_children(""), key=_sort_key)
        for index, item in enumerate(items):
            self.tree.move(item, "", index)

    def export_to_text_file(self, path: Optional[str] = None):
        target_path = path
        if not target_path:
            target_path = filedialog.asksaveasfilename(
                parent=self.root,
                defaultextension=".txt",
                filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
                title=tr("export_dialog_title"),
            )
        if target_path:
            tasks = self.queue.list_tasks()
            urls = [t.url for t in tasks if t.url]
            with open(target_path, "w", encoding="utf-8") as f:
                f.write("\n".join(urls) + "\n")

    def import_from_text_file(self, path: Optional[str] = None):
        target_path = path
        if not target_path:
            target_path = filedialog.askopenfilename(
                parent=self.root,
                filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
                title=tr("import_dialog_title"),
            )
        if target_path and os.path.exists(target_path):
            with open(target_path, "r", encoding="utf-8") as f:
                raw_lines = [l.strip() for l in f if l.strip()]
            added_tids: list[str] = []
            for raw_u in raw_lines:
                try:
                    u = validate_download_url(raw_u)
                except InvalidDownloadUrlError:
                    continue
                fname_seed = sanitize_client_filename("", url=u, default_stem="downloaded_file.bin")
                category = self._detect_category(u, fname_seed)
                fname = sanitize_client_filename("", url=u, category=category, default_stem="downloaded_file.bin")
                folder = settings.get_category_path(category)
                try:
                    out_path = resolve_safe_output_path(folder, fname)
                except UnsafePathError:
                    continue
                tid = self.queue.add_task(url=u, output_path=out_path)
                t_obj = self.queue.get_task(tid)
                if t_obj:
                    t_obj.status = TaskStatus.QUEUED
                    t_obj.num_parts = settings.get_max_connections()
                    t_obj._needs_initial_probe_explicit = True  # type: ignore[attr-defined]
                added_tids.append(tid)
            if added_tids:
                self._persist_queue(force=True)
                self._dispatch_tasks_via_scheduler(added_tids, force_single=False)

    def show_tip_of_the_day(self):
        messagebox.showinfo(
            tr("tip_dialog_title"),
            tr("tip_dialog_body"),
        )

    def _has_active_downloads_for_update(self) -> bool:
        try:
            if hasattr(self, "queue"):
                return any(
                    t.status in (TaskStatus.DOWNLOADING, TaskStatus.QUEUED)
                    for t in self.queue.list_tasks()
                )
        except Exception:
            pass
        return False

    def _cancel_scheduled_update_check(self) -> None:
        """Cancels any pending periodic background update timer cleanly."""
        tid = getattr(self, "_update_check_timer_id", None)
        self._update_check_timer_id = None
        if tid is not None and getattr(self, "root", None) is not None:
            try:
                self.root.after_cancel(tid)
            except Exception:
                pass

    def _schedule_next_update_check(self, delay_ms: Optional[int] = None) -> None:
        """Arms the next background GitHub Releases check (canceling any prior timer)."""
        self._cancel_scheduled_update_check()
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        if hasattr(self.settings, "get_auto_update_enabled") and not self.settings.get_auto_update_enabled():
            return
        if getattr(self, "_update_in_progress", False) or getattr(self, "_pending_update_installer_path", None):
            return
        if not getattr(self, "root", None):
            return
        wait_ms = max(
            100,
            int(delay_ms if delay_ms is not None else getattr(self, "_auto_update_interval_ms", 30 * 60 * 1000)),
        )
        try:
            if self.root.winfo_exists():
                self._update_check_timer_id = self.root.after(wait_ms, self._schedule_background_update_check)
        except Exception:
            self._update_check_timer_id = None

    def _maybe_trigger_tray_restore_update_check(self) -> bool:
        """Triggers a gentle background update check after tray restore if cooldown has elapsed."""
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return False
        if hasattr(self.settings, "get_auto_update_enabled") and not self.settings.get_auto_update_enabled():
            return False
        if (
            getattr(self, "_update_in_progress", False)
            or getattr(self, "_update_check_in_flight", False)
            or getattr(self, "_pending_update_installer_path", None)
        ):
            return False
        last_at = float(getattr(self, "_last_update_check_at", 0.0) or 0.0)
        cooldown_s = float(getattr(self, "_auto_update_tray_cooldown_s", 15 * 60.0) or 0.0)
        if last_at > 0.0 and (time.monotonic() - last_at) < cooldown_s:
            return False
        self._schedule_next_update_check(3000)
        return True

    def _schedule_background_update_check(self):
        """Silently checks GitHub Releases (with ETag) in a background thread, re-arms periodically, and auto-installs when idle."""
        self._update_check_timer_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        if getattr(self, "_update_in_progress", False) or getattr(self, "_update_check_in_flight", False):
            return
        if hasattr(self.settings, "get_auto_update_enabled") and not self.settings.get_auto_update_enabled():
            return
        self._update_check_in_flight = True

        def _bg_worker():
            from jpd_core.updater import (
                APP_VERSION,
                can_self_update_install,
                check_for_updates,
                download_update_installer,
            )

            rearm = True
            try:
                cached_etag = str(getattr(self, "_last_update_check_etag", "") or "")
                res = check_for_updates(APP_VERSION, etag=cached_etag)
                self._last_update_check_at = time.monotonic()
                if res.ok and not res.update_available:
                    if getattr(res, "etag", ""):
                        self._last_update_check_etag = res.etag
                    return
                if not res.ok or not res.update_available:
                    return
                if not can_self_update_install():
                    return

                self._last_update_check_etag = ""
                self._update_in_progress = True
                ver = res.latest_version
                self._post_to_main(
                    lambda v=ver: self._set_update_statusbar_notice("statusbar_update_downloading", version=v, pct=0)
                )

                last_emit = {"pct": 0, "t": time.monotonic()}

                def _on_bg_prog(done: int, total: int):
                    pct = int((done * 100) / total) if total > 0 else 0
                    now = time.monotonic()
                    if pct >= 100 or (pct - last_emit["pct"]) >= 2 or (now - last_emit["t"]) >= 0.25:
                        last_emit["pct"] = pct
                        last_emit["t"] = now
                        self._post_to_main(
                            lambda v=ver, p=pct: self._set_update_statusbar_notice(
                                "statusbar_update_downloading", version=v, pct=p
                            )
                        )

                installer_path = download_update_installer(res, progress_cb=_on_bg_prog)
                self._pending_update_installer_path = installer_path
                self._pending_update_version = ver
                rearm = False
                self._post_to_main(self._maybe_apply_pending_update)
            except Exception as exc:
                self._update_in_progress = False
                self._post_to_main(self._clear_update_statusbar_notice)
                logger.debug("Background auto-update check skipped/failed: %s", exc)
            finally:
                self._update_check_in_flight = False
                if rearm:
                    self._post_to_main(lambda: self._schedule_next_update_check())

        threading.Thread(target=_bg_worker, daemon=True).start()

    def _maybe_apply_pending_update(self) -> bool:
        """Launches a downloaded silent update ONLY when zero downloads are active."""
        inst_path = getattr(self, "_pending_update_installer_path", None)
        if not inst_path or not os.path.isfile(inst_path):
            self._clear_update_statusbar_notice()
            return False
        ver = getattr(self, "_pending_update_version", "") or ""
        if self._has_active_downloads_for_update():
            self._set_update_statusbar_notice("statusbar_update_waiting", version=ver)
            # Retry later once active downloads complete
            try:
                if self.root.winfo_exists():
                    self.root.after(15000, self._maybe_apply_pending_update)
            except Exception:
                pass
            return False
        from jpd_core.updater import launch_silent_update_installer

        self._pending_update_installer_path = None
        self._set_update_statusbar_notice("statusbar_update_installing", version=ver)
        if (
            hasattr(self, "tray_icon")
            and self.tray_icon
            and hasattr(self.tray_icon, "notify")
            and (not hasattr(self.settings, "get_notify_system_tray") or self.settings.get_notify_system_tray())
        ):
            try:
                self.tray_icon.notify(tr("tray_notify_updating", version=ver), "Just Press Download")
            except Exception:
                pass
        try:
            if launch_silent_update_installer(inst_path):
                self.root.after(150, self.quit_app)
                return True
        except Exception as exc:
            logger.warning("Failed to launch silent updater: %s", exc)
        self._update_in_progress = False
        self._clear_update_statusbar_notice()
        self._schedule_next_update_check()
        return False

    def _install_update_from_result(self, res: Any, progress_cb: Optional[Callable[[int, int], None]] = None):
        """Downloads and launches a user-triggered update from OptionsDialog or menu."""
        if getattr(self, "_update_in_progress", False):
            return
        self._update_in_progress = True
        ver = getattr(res, "latest_version", "") or ""
        self._post_to_main(
            lambda v=ver: self._set_update_statusbar_notice("statusbar_update_downloading", version=v, pct=0)
        )

        def _dl_worker():
            from jpd_core.updater import download_update_installer, launch_silent_update_installer

            last_emit = {"pct": 0, "t": time.monotonic()}

            def _combined_prog(done: int, total: int):
                if progress_cb:
                    try:
                        progress_cb(done, total)
                    except Exception:
                        pass
                pct = int((done * 100) / total) if total > 0 else 0
                now = time.monotonic()
                if pct >= 100 or (pct - last_emit["pct"]) >= 2 or (now - last_emit["t"]) >= 0.25:
                    last_emit["pct"] = pct
                    last_emit["t"] = now
                    self._post_to_main(
                        lambda v=ver, p=pct: self._set_update_statusbar_notice(
                            "statusbar_update_downloading", version=v, pct=p
                        )
                    )

            try:
                inst_path = download_update_installer(res, progress_cb=_combined_prog)
                self._post_to_main(
                    lambda v=ver: self._set_update_statusbar_notice("statusbar_update_installing", version=v)
                )
                if launch_silent_update_installer(inst_path):
                    self._post_to_main(lambda: self.root.after(150, self.quit_app))
                    return
            except Exception as exc:
                logger.warning("Manual update install failed: %s", exc)
                self._post_to_main(self._clear_update_statusbar_notice)
                self._post_to_main(
                    lambda e=str(exc): messagebox.showerror(
                        tr("update_dialog_title"),
                        tr("opt_update_error", err=e),
                    )
                )
            self._update_in_progress = False
            self._post_to_main(self._clear_update_statusbar_notice)

        threading.Thread(target=_dl_worker, daemon=True).start()

    def check_for_updates(self):
        """Manual Check for Updates (from menu or system tray) querying GitHub Releases."""
        from jpd_core.updater import APP_VERSION, can_self_update_install, check_for_updates

        def _worker():
            res = check_for_updates(APP_VERSION)

            def _show():
                if not res.ok:
                    messagebox.showwarning(
                        tr("update_dialog_title"),
                        tr("opt_update_error", err=res.error),
                    )
                    return
                if not res.update_available:
                    messagebox.showinfo(
                        tr("update_dialog_title"),
                        tr("update_dialog_body", version=res.current_version),
                    )
                    return
                if not can_self_update_install():
                    messagebox.showinfo(
                        tr("update_dialog_title"),
                        f"{tr('opt_update_available', version=res.latest_version)}\n\n{tr('opt_update_dev_note')}",
                    )
                    return
                if messagebox.askyesno(
                    tr("update_dialog_title"),
                    f"{tr('opt_update_available', version=res.latest_version)}\n\n{tr('opt_btn_install_update', version=res.latest_version)}?",
                ):
                    self._install_update_from_result(res)

            self._post_to_main(_show)

        threading.Thread(target=_worker, daemon=True).start()

