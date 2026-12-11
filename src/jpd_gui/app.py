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
from tkinter import ttk, messagebox, filedialog
import tkinter.font as tkfont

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
    get_dpi_scale,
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


from jpd_gui.app_clipboard_tray import _ClipboardTrayMixin


from jpd_gui.app_ui_actions import _UiActionsMixin


from jpd_gui.app_scheduler_worker import _SchedulerWorkerMixin


from jpd_gui.app_resize_anim import _ResizeAnimationMixin


class JPDApp(_ClipboardTrayMixin, _UiActionsMixin, _SchedulerWorkerMixin, _ResizeAnimationMixin):
    def __init__(self, root: tk.Tk, *, ipc_port: Optional[int] = None):
        self.root = root
        self.root.title(tr("app_name"))
        self.root.configure(bg=THEME["bg_dark"])

        # Ensure scaling matches monitor DPI and DWM dark titlebar stays active across lifecycle
        import jpd_gui.theme as _theme_mod

        if sys.platform == "win32":
            try:
                import ctypes
                hwnd = self.root.winfo_id()
                if isinstance(hwnd, int) and hwnd > 0:
                    dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
                    if dpi > 0:
                        self.root.tk.call("tk", "scaling", dpi / 72.0)
            except Exception:
                pass
            bind_dark_titlebar_lifecycle(self.root)
            apply_dark_titlebar(self.root)

        self._dpi_scale: float = max(1.0, float(_theme_mod.get_dpi_scale(self.root)))
        s = self._dpi_scale

        # Clamp initial main window size, minsize, and position to active monitor work area (DPI-aware)
        from jpd_gui.dialog_widgets import get_monitor_work_area, get_window_frame_chrome

        work_x, work_y, work_w, work_h = get_monitor_work_area(self.root)
        nc_w, nc_h = get_window_frame_chrome(self.root)
        avail_w = max(scale_dim(320, s), work_w - nc_w - scale_dim(16, s))
        avail_h = max(scale_dim(240, s), work_h - nc_h - scale_dim(16, s))
        init_w = min(scale_dim(1040, s), avail_w)
        init_h = min(scale_dim(620, s), avail_h)
        min_w = min(scale_dim(840, s), avail_w)
        min_h = min(scale_dim(500, s), avail_h)
        pos_x = max(work_x + 4, min(work_x + (work_w - (init_w + nc_w)) // 2, work_x + work_w - (init_w + nc_w) - 4))
        pos_y = max(work_y + 4, min(work_y + (work_h - (init_h + nc_h)) // 2, work_y + work_h - (init_h + nc_h) - 4))
        self.root.geometry(f"{init_w}x{init_h}+{pos_x}+{pos_y}")
        self.root.minsize(min_w, min_h)

        apply_window_icon(self.root)

        self.engine = DownloadEngine()
        self.queue = DownloadQueue()
        self.settings = settings
        self._active_lang: str = self.settings.get_language()
        self._task_ctrl_lock = threading.RLock()
        self._task_gen: dict[str, int] = {}
        self._task_phases: dict[str, str] = {}
        self._reserved_slots: dict[str, int] = {}
        self._next_slot_token: int = 0
        self._waiting_slot_queue: list[str] = []
        self._manual_batch_queue = self._waiting_slot_queue
        self._manual_batch_max_concurrent_override: Optional[int] = None
        self._batch_total_count: int = 0
        self._batch_started_count: int = 0
        self._last_queue_save_ts: float = 0.0
        try:
            self.queue.load_from_file(self.settings.get_tasks_filepath())
        except Exception:
            pass
        try:
            search_dirs = [
                os.path.dirname(t.output_path)
                for t in self.queue.list_tasks()
                if getattr(t, "output_path", None)
            ]
            for t in self.queue.list_tasks():
                if getattr(t, "parts_dir", None):
                    search_dirs.append(os.path.dirname(os.path.abspath(t.parts_dir)))
            for cname in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
                search_dirs.append(self.settings.get_category_path(cname))
            if hasattr(self.settings, "get_temp_dir"):
                cur_td = self.settings.get_temp_dir()
                if cur_td:
                    search_dirs.append(cur_td)
            self.queue.cleanup_orphan_part_dirs(search_dirs)
        except Exception:
            pass
        self.active_threads: dict[str, threading.Thread] = {}
        self.stop_events: dict[str, threading.Event] = {}
        self.task_referers: dict[str, str] = {}
        self.task_headers: dict[str, dict] = {}
        self.task_speeds: dict[str, float] = {}
        self.last_bytes: dict[str, int] = {}
        self.last_time: dict[str, float] = {}
        self.speed_history: deque[float] = deque([0.0] * 60, maxlen=60)
        self._last_spark_sample_ts: float = 0.0
        self.progress_dialogs: dict[str, Any] = {}
        self._progress_flush_lock = threading.Lock()
        self._dirty_progress_snapshots: dict[str, tuple[Any, int, int, float, Optional[list[dict]]]] = {}
        self._progress_flush_timer_id: Optional[str] = None
        self._progress_flush_interval_ms: int = 240  # Single shared ~4.2 Hz refresh timer across all progress dialogs
        self.toolbar_buttons: list[tuple[Any, str]] = []
        self.secondary_buttons: list[Any] = []
        self.empty_state_frame: Optional[Any] = None
        self.active_category_filter = "all"
        self.sidebar_items: dict[str, Any] = {}
        self.btn_add: Optional[Any] = None
        self.btn_opts: Optional[Any] = None
        self.btn_toggle_pause_resume: Optional[Any] = None
        self.btn_delete: Optional[Any] = None
        self.btn_clean: Optional[Any] = None
        self.btn_start_all_queued: Optional[Any] = None
        self._start_all_full_label: str = ""
        self.details_panel: Optional[LiquidGlassDetailsPanel] = None
        self.lbl_page_title: Optional[Any] = None
        self.lbl_selection_count: Optional[Any] = None
        self.settings = settings
        self.tray_icon = None
        self._details_hold_table_during_slide: bool = True
        self._details_dismissed: bool = False
        self._details_dismissed_overlay: bool = False
        self._details_reopened_by_select_ts: float = 0.0
        self._details_reopened_by_select_sel: tuple[Any, ...] = ()
        self._details_last_sel_sig: tuple[Any, ...] = ()
        self._details_slide_gen: int = 0
        self._details_slide_after_id: Optional[str] = None
        self._details_slide_snap: dict[str, Any] = {"mode": "hidden", "sel_sig": ()}
        self._details_xfade_gen: int = 0
        self._details_xfade_after_id: Optional[str] = None
        self._details_xfade_target_snap: dict[str, Any] = {"mode": "hidden", "sel_sig": ()}
        self._details_xfade_swapped: bool = False
        self._complete_dialog: Optional[Any] = None
        self._complete_queue: list[dict[str, Any]] = []
        self._complete_wait_after_id: Optional[str] = None
        self._options_dialog: Optional[Any] = None
        self._shutting_down: bool = False
        self._main_cb_lock = threading.Lock()
        self._main_cb_queue: deque = deque(maxlen=1024)
        self._minimized_to_tray: bool = False
        self._blocking_modal_depth: int = 0

        # Start loopback server for Browser Extension communication (no silent port fallback!)
        if ipc_port is not None:
            configured_ipc_port = int(ipc_port)
        else:
            try:
                configured_ipc_port = int(os.environ.get("JPD_IPC_PORT") or 19900)
            except ValueError:
                configured_ipc_port = 19900
        self._ipc_port: int = configured_ipc_port
        self._ipc_bind_failed: bool = False
        self.server = LocalDownloadServer(
            host="127.0.0.1",
            port=configured_ipc_port,
            queue=self.queue,
            on_task_added=self._on_server_task_added,
            on_shutdown_requested=lambda: self._post_to_main(self.quit_app),
        )
        try:
            self.server.start()
            if self.server.port:
                self._ipc_port = int(self.server.port)
        except OSError as e:
            self._ipc_bind_failed = True
            logger.error("Port %d is in use by another program (%s)", configured_ipc_port, e)

        def _stop_srv_on_root_destroy(event=None):
            if event is None or getattr(event, "widget", None) is self.root:
                if hasattr(self, "server") and self.server:
                    try:
                        self.server.stop()
                    except Exception:
                        pass

        try:
            self.root.bind("<Destroy>", _stop_srv_on_root_destroy, add="+")
        except Exception:
            pass

        self._tick_ui_id: Optional[str] = None
        self._last_search_query: str = ""
        self._setup_styles()
        self._build_menu()
        self._bind_keyboard_shortcuts()
        self._build_statusbar()
        self._build_main_content()
        self._sync_contextual_toolbar()

        self.root._window_resizing = False  # type: ignore[attr-defined]
        self._resize_settle_id: Optional[str] = None
        self._resize_watchdog_id: Optional[str] = None
        self._resize_poll_id: Optional[str] = None
        self._last_root_dims: Optional[tuple[int, int]] = None
        self._resize_overlay_armed: bool = False
        self._in_native_sizemove: bool = False
        self._native_exit_pending: bool = False
        self._drag_had_lbutton: bool = False
        self._last_configure_ts: float = 0.0
        self._wndproc_hwnd: int = 0
        self._orig_wndproc: Optional[int] = None
        self._wndproc_cb: Any = None
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self.root.bind("<Unmap>", self._on_root_unmap, add="+")
        self.root.bind("<Map>", self._on_root_map, add="+")
        self.root.bind("<Destroy>", self._on_root_destroy, add="+")
        _root_wref = weakref.ref(self.root)
        _tk_interp = self.root.tk
        _orig_root_destroy = self.root.destroy

        def _clean_root_destroy():
            try:
                _orig_root_destroy()
            finally:
                try:
                    for _aid in list(_tk_interp.call("after", "info")):
                        try:
                            _tk_interp.call("after", "cancel", _aid)
                        except Exception:
                            pass
                except Exception:
                    pass
                try:
                    for _cmd in list(_tk_interp.call("info", "commands")):
                        _cs = str(_cmd)
                        if _cs and _cs[0].isdigit():
                            try:
                                _tk_interp.deletecommand(_cs)
                            except Exception:
                                pass
                except Exception:
                    pass
                _r = _root_wref()
                if _r is not None:
                    _r.__dict__.pop("destroy", None)
                drain_deferred_tk_gc()

        self.root.destroy = _clean_root_destroy  # type: ignore[method-assign]
        self.root.after_idle(self._arm_resize_overlay)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Initialize System Tray Icon
        self._init_tray()

        is_autostart = "--autostart" in sys.argv
        is_incoming = "--url" in sys.argv
        if is_autostart or is_incoming or self.settings.get_start_minimized():
            self._minimized_to_tray = True
            self.root.withdraw()
            self.root.after(300, self._trim_memory_if_idle)
        else:
            self.root.deiconify()
            try:
                from jpd_gui.dialog_widgets import set_programmatic_focus

                set_programmatic_focus(self.root, self.tree.viewport)
            except Exception:
                pass
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                self.root.after(4000, self._trim_memory_if_idle)

        # If launched with a download URL (from browser auto-launch or CLI)
        if is_incoming and not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                idx = sys.argv.index("--url")
                if idx + 1 < len(sys.argv):
                    u_val = validate_download_url(sys.argv[idx + 1])
                    t_val = ""
                    r_val = ""
                    if "--title" in sys.argv:
                        t_idx = sys.argv.index("--title")
                        if t_idx + 1 < len(sys.argv):
                            t_val = sys.argv[t_idx + 1]
                    if "--referer" in sys.argv:
                        r_idx = sys.argv.index("--referer")
                        if r_idx + 1 < len(sys.argv):
                            try:
                                r_val = validate_download_url(sys.argv[r_idx + 1])
                            except InvalidDownloadUrlError:
                                r_val = ""
                    # Keep main dashboard window silently in tray, only display the download info dialog!
                    self.root.withdraw()

                    def _trigger_incoming():
                        category = self._detect_category(u_val, t_val)
                        save_dir = self.settings.get_category_path(category)
                        clean_fname = self._get_clean_title_with_ext(u_val, t_val, category)
                        safe_out = resolve_safe_output_path(save_dir, clean_fname)
                        t_id = self.queue.add_task(url=u_val, output_path=safe_out)
                        self._on_server_task_added(
                            t_id,
                            {
                                "url": u_val,
                                "title": clean_fname if t_val else "",
                                "referer": r_val,
                                "from_protocol": "--from-protocol" in sys.argv,
                            },
                        )

                    self.root.after(30, _trigger_incoming)
            except Exception:
                pass

        # Start periodic UI update timer and ensure initial 230px sash
        self.root.after(30, self._apply_initial_sash)
        self.root.after_idle(lambda: warm_details_fonts(get_window_dpi(self.root)))
        self._schedule_tick_ui(300)

        # Background clipboard URL watcher (default OFF; records current Win32 sequence on enable so stale clipboard never pops)
        self._clipboard_after_id: Optional[str] = None
        self._clipboard_poll_interval_ms: int = 700
        self._last_clipboard_seq: int = self._get_clipboard_seq_safe()
        self._last_clipboard_text: str = ""
        self._last_clipboard_handled_url: str = ""
        self._pending_clipboard_url: Optional[str] = None
        self._clipboard_info_dialog: Optional[Any] = None
        if hasattr(self.settings, "get_monitor_clipboard") and self.settings.get_monitor_clipboard():
            self._start_clipboard_monitor()

        # Silent automatic GitHub Releases update check (8s after startup + periodic every 30m in background/tray)
        from jpd_core.updater import (
            AUTO_UPDATE_INITIAL_DELAY_MS,
            AUTO_UPDATE_INTERVAL_MS,
            AUTO_UPDATE_TRAY_COOLDOWN_S,
        )

        self._pending_update_installer_path: Optional[str] = None
        self._pending_update_version: str = ""
        self._update_in_progress: bool = False
        self._update_check_in_flight: bool = False
        self._update_check_timer_id: Optional[str] = None
        self._last_update_check_at: float = 0.0
        self._last_update_check_etag: str = ""
        self._auto_update_interval_ms: int = AUTO_UPDATE_INTERVAL_MS
        self._auto_update_tray_cooldown_s: float = AUTO_UPDATE_TRAY_COOLDOWN_S
        self._startup_onboarding_pending: bool = True
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                if not hasattr(self.settings, "get_auto_update_enabled") or self.settings.get_auto_update_enabled():
                    self._schedule_next_update_check(AUTO_UPDATE_INITIAL_DELAY_MS)
            except Exception:
                pass
            if not (is_autostart or is_incoming or self.settings.get_start_minimized()):
                try:
                    self.root.after(450, self._maybe_show_startup_onboarding)
                except Exception:
                    pass


    def _schedule_tick_ui(self, delay_ms: int = 1000):
        tid_ev = getattr(self, "_tick_ui_id", None)
        if tid_ev is not None:
            try:
                self.root.after_cancel(tid_ev)
            except Exception:
                pass
            self._tick_ui_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        try:
            if self.root.winfo_exists():
                self._tick_ui_id = self.root.after(delay_ms, self._tick_ui)
        except Exception:
            self._tick_ui_id = None


    def _on_server_task_added(self, task_id: str, payload: dict):
        try:
            url = validate_download_url(payload.get("url", ""))
        except InvalidDownloadUrlError:
            self.queue.delete_task(task_id)
            return

        parts = int(payload.get("parts", settings.get_max_connections()))
        title = payload.get("title", "")
        referer = payload.get("referer", "")
        is_excluded_site = self.settings.is_url_excluded(url, referer)
        auto_start = (
            False
            if (payload.get("from_protocol") or is_excluded_site)
            else bool(payload.get("auto_start", False))
        )
        cookie = payload.get("cookie", "")
        user_agent = payload.get("user_agent", "")

        req_headers = {}
        if referer:
            req_headers["Referer"] = referer
            self.task_referers[task_id] = referer
        if cookie:
            req_headers["Cookie"] = cookie
        if user_agent:
            req_headers["User-Agent"] = user_agent
        if req_headers:
            self.task_headers[task_id] = req_headers

        def handle_incoming():
            task = self.queue.get_task(task_id)
            if not task:
                return

            incoming_title = title
            # Clean up browser notification count prefixes and generic tab slogans (e.g. "(8) Watch trending videos...")
            if any(d in url for d in ["tiktok.com", "youtube.com"]):
                import re
                clean_t = re.sub(r"^\(\d+\)\s*", "", incoming_title).strip()
                if not clean_t or any(x in clean_t.lower() for x in ["watch trending", "tiktok", "youtube"]):
                    m = re.search(r"/video/(\d+)", url)
                    if m:
                        incoming_title = f"TikTok_Video_{m.group(1)}"
                    elif "/shorts/" in url:
                        m_short = re.search(r"/shorts/([a-zA-Z0-9_-]+)", url)
                        if m_short:
                            incoming_title = f"YouTube_Shorts_{m_short.group(1)}"
                else:
                    incoming_title = clean_t

            raw_cat = payload.get("category")
            if raw_cat is not None and str(raw_cat).strip() != "":
                category = validate_client_category(raw_cat, default="Umum")
            else:
                category = self._detect_category(url, incoming_title)
            clean_title = self._get_clean_title_with_ext(url, incoming_title, category)
            remembered_dir = settings.get_category_path(category)
            try:
                task.output_path = resolve_safe_output_path(remembered_dir, clean_title)
            except UnsafePathError:
                self.queue.delete_task(task_id)
                return

            # Check two-tier file safety (preserving raw_title for RTLO/trailing-dot obfuscation detection)
            raw_title_hint = str(payload.get("raw_title") or incoming_title or "")
            is_suspicious, sec_warning = self._check_file_security(clean_title, raw_filename=raw_title_hint)
            sec_tier = get_filename_warning_tier(clean_title, raw_filename=raw_title_hint)
            payload_tier = str(payload.get("security_tier") or "").strip().lower()
            if payload_tier == "hard" and sec_tier != "hard":
                sec_tier = "hard"
                is_suspicious = True
                sec_warning = payload.get("security_warning") or sec_warning
            elif payload.get("is_suspicious") and sec_tier == "none":
                sec_tier = "info" if payload_tier == "info" else "hard"
                is_suspicious = True
                sec_warning = payload.get("security_warning") or sec_warning

            # If fileSize is already known from browser payload, use it directly (PREVENTS BURNING ONE-TIME TOKENS!)
            from jpd_core.stream_fragment import is_stream_video_url

            payload_size = int(payload.get("file_size", 0))
            is_media_page = bool(payload.get("is_media_page", False))
            is_stream_url = is_stream_video_url(url, referer, is_media_page=is_media_page)
            if is_stream_url:
                task.is_stream = True
            probed_size = payload_size if payload_size > 0 else 0

            if probed_size > 0:
                task.total_bytes = probed_size

            def on_dialog_action(action: DialogAction, final_url: str, final_path: str, chosen_parts: int):
                task.url = final_url
                task.output_path = final_path
                if action == DialogAction.START:
                    prog_dlg = self.show_progress_for_task(task_id, override_parts=chosen_parts)
                    tok_inc = self._reserve_single_slot(task_id)
                    self._run_task_thread(task_id, parts=chosen_parts, progress_dlg=prog_dlg, _pre_reserved_token=tok_inc)
                elif action == DialogAction.LATER:
                    task.status = TaskStatus.QUEUED
                    self._persist_queue(force=True)
                    self._notify_task_state_changed()
                elif action == DialogAction.CANCEL:
                    self.delete_task_by_id(task_id)

            dlg = getattr(sys.modules[__name__], "DownloadInfoDialog")(
                parent=self.root,
                url=url,
                title=clean_title,
                probed_size=probed_size,
                category=category,
                on_action=on_dialog_action,
                is_suspicious=is_suspicious,
                security_warning=sec_warning,
                security_severity=sec_tier,
                raw_filename=raw_title_hint,
                is_probing=probed_size <= 0,
            )
            self._last_download_info_dialog = dlg

            force_probe = os.environ.get("JPD_FORCE_DIALOG_PROBE") == "1"
            if probed_size <= 0 and (force_probe or not os.environ.get("PYTEST_CURRENT_TEST")):
                def probe_incoming_worker():
                    pinfo: dict = {}
                    if is_stream_url:
                        try:
                            import yt_dlp
                            from jpd_core.stream_fragment import build_ytdlp_format_opts, resolve_ffmpeg_executable

                            headers = {
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
                                "Referer": referer if referer else ("https://www.tiktok.com/" if "tiktok.com" in url else "https://www.google.com/"),
                            }
                            if cookie:
                                headers["Cookie"] = cookie
                            ydl_opts = {
                                "quiet": True,
                                "skip_download": True,
                                "no_warnings": True,
                                "http_headers": headers,
                            }
                            ydl_opts.update(build_ytdlp_format_opts(resolve_ffmpeg_executable()))
                            with yt_dlp.YoutubeDL(ydl_opts) as ydl:  # type: ignore[arg-type]
                                info = ydl.extract_info(url, download=False)
                                sz = info.get("filesize") or info.get("filesize_approx") or 0
                                if not sz and "formats" in info and info["formats"]:
                                    for fmt in reversed(info["formats"]):
                                        if fmt.get("filesize"):
                                            sz = fmt["filesize"]
                                            break
                                if sz > 0:
                                    pinfo = {"ok": True, "content_length": int(sz), "accept_ranges": True, "probed_at": time.time()}
                        except Exception:
                            pass
                    else:
                        try:
                            _p_to, _p_ret, _p_bo = self._get_connection_preset()
                            pinfo = self.engine.probe_info(
                                url,
                                headers=req_headers,
                                timeout=_p_to,
                                max_retries=_p_ret,
                                backoff_factor=_p_bo,
                            )
                        except Exception:
                            pinfo = {}

                    if pinfo:
                        self._apply_probe_info_to_task(task_id, pinfo)
                        def apply_size(meta=dict(pinfo)):
                            try:
                                if dlg and hasattr(dlg, "top") and dlg.top.winfo_exists():
                                    dlg.update_probed_info(meta)
                            except Exception:
                                pass
                        self._post_to_main(apply_size)

                threading.Thread(target=probe_incoming_worker, daemon=True).start()

        self._post_to_main(lambda: self.root.after(50, handle_incoming))


    def _build_main_content(self):
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)

        self.paned = ModernMainPaned(self.root, bg=THEME["bg_dark"])
        self.paned.pack(fill=tk.BOTH, expand=True, padx=sp(16), pady=(sp(16), sp(12)))
        self._transition_overlay = _SidebarTransitionOverlay(self)
        self._resize_overlay = _WindowResizeOverlay(self)
        self._details_overlay = _DetailsTransitionOverlay(self)
        self.paned._on_container_resize = self._on_paned_container_resize

        # Left Sidebar: Floating Liquid Glass Navigation Rail (232 * s px)
        self.sidebar_frame = SidebarGlassContainer(
            self.paned.container,
            width=get_sidebar_width_expanded(s),
            r=sp(RADIUS_PANEL),
        )
        self.sidebar_visible = True
        self.sidebar_compact = False
        self._sidebar_compact_rows = False
        sidebar_inner = self.sidebar_frame.inner_frame
        self.sidebar_frame.bind("<Configure>", lambda e: self._adapt_sidebar_density(e.height), add="+")

        # Bottom Container holding open storage block & compact folder button
        self.sidebar_bottom = tk.Canvas(sidebar_inner, bg=THEME["tree_bg"], highlightthickness=0, bd=0, height=sp(82))
        self.sidebar_bottom.pack_propagate(False)
        self.sidebar_bottom.pack(side=tk.BOTTOM, fill=tk.X, pady=0)
        self.sidebar_bottom.bind(
            "<Configure>",
            lambda e: self._on_sidebar_bottom_configure(e.width, e.height),
            add="+",
        )

        # Compact Folder Button (for compact 56*s px mode; unmapped while expanded -> takefocus=False)
        self.btn_compact_folder = GlassButtonCanvas(
            self.sidebar_bottom,
            text="",
            command=self.open_selected_folder,
            width=sp(34),
            height=sp(34),
            radius=sp(9),
            font=(FONT_DISPLAY, 11),
            tooltip=tr("tip_folder"),
            icon="folder",
            takefocus=False,
        )

        # Storage footer block (for expanded 232*s px mode)
        self.storage_card = TactileStorageCard(self.sidebar_bottom, on_open_folder=self.open_selected_folder, r=sp(RADIUS_SM))
        self.storage_card.place(x=0, y=0, width=sp(216), height=sp(82))
        tk.Misc.lift(self.storage_card)

        # Slim top sidebar header displaying LIBRARY section title + discreet collapse button
        self.sidebar_header = tk.Canvas(sidebar_inner, bg=THEME["tree_bg"], highlightthickness=0, bd=0, height=sp(26))
        self.sidebar_header.pack_propagate(False)
        self.sidebar_header.pack(side=tk.TOP, fill=tk.X, pady=0)
        self.sidebar_header.bind(
            "<Configure>",
            lambda e: self._on_sidebar_header_configure(e.width),
            add="+",
        )

        nav_title_id = self.sidebar_header.create_text(
            sp(12),
            sp(13),
            text=tr("sec_library"),
            fill=THEME["text_tertiary"],
            font=(FONT_DISPLAY, 7, "bold"),
            anchor=tk.W,
        )
        self.lbl_sec_pustaka = _CanvasTextWidgetAdapter(
            self.sidebar_header,
            nav_title_id,
            text=tr("sec_library"),
            fg=THEME["text_tertiary"],
        )
        self.lbl_sidebar_title = self.lbl_sec_pustaka

        self.btn_hamburger = GlassButtonCanvas(
            self.sidebar_header,
            text="☰",
            command=self.toggle_sidebar_compact,
            width=sp(24),
            height=sp(22),
            radius=sp(6),
            font=(FONT_DISPLAY, 9),
            tooltip=tr("tip_toggle_sidebar"),
        )
        self.btn_hamburger.bind("<Button-3>", lambda e: self.menubar.tk_popup(e.x_root, e.y_root), add="+")
        self.btn_hamburger.place(x=sp(184), y=sp(2), width=sp(24), height=sp(22))

        # Scrollable nav container fills middle between top LIBRARY title and bottom Saving to block
        self.nav_scroller = SidebarNavScroller(sidebar_inner, bg=THEME["tree_bg"])
        self.nav_scroller.pack(side=tk.TOP, fill=tk.BOTH, expand=True, pady=0)

        pustaka_specs = [
            ("all", "📥", tr("nav_all")),
            ("in_progress", "⚡", tr("nav_in_progress")),
            ("finished", "✓", tr("nav_finished")),
            ("failed", "✕", tr("nav_failed")),
        ]
        for key, icon, label in pustaka_specs:
            item = SidebarNavItem(
                self.nav_scroller.inner,
                icon=icon,
                text=label,
                key=key,
                on_click=self._on_sidebar_item_click,
                on_double_click=self._on_sidebar_item_double_click,
            )
            item.pack(fill=tk.X)
            self.sidebar_items[key] = item

        # Section 2: "CATEGORIES" / "KATEGORI"
        self.frame_sec_kategori = SidebarSectionCanvas(self.nav_scroller.inner, text=tr("sec_categories_short"), height=sp(26), show_divider=True)
        self.frame_sec_kategori.pack(side=tk.TOP, fill=tk.X, pady=0)
        self.lbl_sec_kategori = self.frame_sec_kategori.label_adapter

        cat_specs = [
            ("video", "🎬", tr("cat_video")),
            ("music", "🎵", tr("cat_music")),
            ("pictures", "🖼", tr("cat_pictures")),
            ("programs", "📦", tr("cat_programs")),
            ("documents", "📄", tr("cat_documents")),
            ("compressed", "🗜", tr("cat_compressed")),
        ]
        for key, icon, label in cat_specs:
            item = SidebarNavItem(
                self.nav_scroller.inner,
                icon=icon,
                text=label,
                key=key,
                on_click=self._on_sidebar_item_click,
                on_double_click=self._on_sidebar_item_double_click,
            )
            item.pack(fill=tk.X)
            self.sidebar_items[key] = item

        self.sidebar_items["all"].set_active(True)

        # Dummy hidden category_tree for backward compatibility
        self.category_tree = ttk.Treeview(sidebar_inner, takefocus=False)
        # Keep sidebar Tab order top-to-bottom: header (hamburger) -> nav items -> storage card
        try:
            tk.Misc.lift(self.nav_scroller, self.sidebar_header)
            tk.Misc.lift(self.sidebar_bottom, self.nav_scroller)
        except Exception:
            pass
        self.paned.add(self.sidebar_frame, minsize=get_sidebar_width_compact(s))

        # Right Container: Top Header -> Transfer Strip -> Contextual Toolbar -> Table
        right_container = tk.Frame(self.paned.container, bg=THEME["bg_dark"])
        self.right_container = right_container

        # 1. Top Header Row (Left: Page Title | Right: Search 260*s px, Settings 38*s, Add URL solid primary)
        self.header_frame = tk.Frame(right_container, bg=THEME["bg_dark"], height=sp(40))
        self.header_frame.pack_propagate(False)
        self.header_frame.pack(side=tk.TOP, fill=tk.X, pady=(0, sp(14)))
        self.header_frame.bind("<Configure>", lambda e: self._update_header_layout(e.width), add="+")

        self.lbl_page_title = tk.Label(
            self.header_frame,
            text=tr("nav_all"),
            bg=THEME["bg_dark"],
            fg=THEME["text_primary"],
            font=(FONT_DISPLAY, 16, "bold"),
            anchor=tk.W,
        )
        self.lbl_page_title.pack(side=tk.LEFT, fill=tk.Y)

        self.btn_add = create_modern_button(
            self.header_frame,
            text=tr("tb_add_url"),
            command=self.open_add_url_dialog,
            kind="primary",
            icon="add",
            padx=sp(14),
            pady=sp(6),
            height=sp(38),
            radius=sp(RADIUS_BTN),
            icon_size=sp(15),
            tooltip=tr("tip_add"),
        )
        self.btn_add.pack(side=tk.RIGHT, padx=(sp(8), 0))

        self.btn_opts = create_modern_button(
            self.header_frame,
            text="",
            command=self.open_options_dialog,
            kind="toolbar",
            icon="settings",
            width=sp(38),
            height=sp(38),
            padx=0,
            pady=0,
            radius=sp(RADIUS_BTN),
            icon_size=sp(15),
            tooltip=tr("tip_settings"),
        )
        self.btn_opts.pack(side=tk.RIGHT, padx=(sp(8), 0))

        self.search_entry_capsule = GlassSearchEntry(
            self.header_frame,
            placeholder=tr("tb_search_placeholder"),
            on_change=self._on_search_query_changed,
            width=sp(260),
            height=sp(38),
            radius=sp(RADIUS_BTN),
            bg=THEME["bg_dark"],
        )
        self.search_entry_capsule.resize(sp(260))
        self.search_entry_capsule.pack(side=tk.RIGHT, padx=0)

        self.search_canvas = self.search_entry_capsule
        self.search_entry = self.search_entry_capsule.entry
        self.search_var = self.search_entry_capsule.entry_var
        # Keep header Tab order left-to-right: Search -> Settings -> Add URL
        try:
            tk.Misc.lift(self.btn_opts, self.search_entry_capsule)
            tk.Misc.lift(self.btn_add, self.btn_opts)
        except Exception:
            pass

        # 2. Transfer Strip (Single 92*s px translucent glass panel with sparkline + metrics)
        self.stat_bar = TransferStripPanel(right_container, r=sp(RADIUS_PANEL), height=sp(92))
        self.stat_bar.pack(side=tk.TOP, fill=tk.X, pady=(0, sp(14)))
        self.card_speed = self.stat_bar.card_speed
        self.card_active = self.stat_bar.card_active
        self.card_total = self.stat_bar.card_total
        self.lbl_stat_speed = self.stat_bar.lbl_stat_speed
        self.lbl_stat_active = self.stat_bar.lbl_stat_active
        self.lbl_stat_total = self.stat_bar.lbl_stat_total

        # 3. Contextual Action Toolbar (Pause/Resume toggle, Remove, separator, Clear finished)
        self.contextual_bar = tk.Frame(right_container, bg=THEME["bg_dark"], height=sp(32))
        self.contextual_bar.pack_propagate(False)
        self.contextual_bar.pack(side=tk.TOP, fill=tk.X, pady=(0, sp(12)))

        self.lbl_selection_count = tk.Label(
            self.contextual_bar,
            text=tr("sel_none"),
            bg=THEME["bg_dark"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 9),
            anchor=tk.W,
        )
        self.lbl_selection_count.pack(side=tk.LEFT, padx=(0, sp(10)))

        self.btn_toggle_pause_resume = create_modern_button(
            self.contextual_bar,
            text=tr("tb_pause"),
            command=self.pause_selected,
            kind="toolbar",
            icon="pause",
            padx=sp(11),
            pady=sp(4),
            height=sp(30),
            radius=sp(RADIUS_BTN),
            icon_size=sp(15),
            tooltip=tr("tip_pause"),
        )
        self.btn_toggle_pause_resume.config(state="disabled")
        self.btn_toggle_pause_resume.pack(side=tk.LEFT, padx=(0, sp(6)))

        self.btn_delete = create_modern_button(
            self.contextual_bar,
            text=tr("tb_remove"),
            command=self.delete_selected,
            kind="danger",
            icon="delete",
            padx=sp(11),
            pady=sp(4),
            height=sp(30),
            radius=sp(RADIUS_BTN),
            icon_size=sp(15),
            tooltip=tr("tip_delete"),
        )
        self.btn_delete.config(state="disabled")
        self.btn_delete.pack(side=tk.LEFT, padx=(0, sp(8)))

        self.ctx_separator = tk.Frame(self.contextual_bar, width=1, height=sp(18), bg=THEME["glass_border"])
        self.ctx_separator.pack(side=tk.LEFT, padx=(0, sp(8)))

        self.btn_clean = create_modern_button(
            self.contextual_bar,
            text=tr("tb_clear_finished_count", count=0),
            command=self.delete_completed,
            kind="toolbar",
            icon="clear",
            padx=sp(11),
            pady=sp(4),
            height=sp(30),
            radius=sp(RADIUS_BTN),
            icon_size=sp(15),
            tooltip=tr("tip_clear"),
        )
        self.btn_clean.config(state="disabled")
        self.btn_clean.pack(side=tk.LEFT, padx=(0, sp(6)))

        self._start_all_full_label = tr("tb_start_all_count", count=0)
        self.btn_start_all_queued = create_modern_button(
            self.contextual_bar,
            text=self._start_all_full_label,
            command=self.start_all_queued,
            kind="toolbar",
            icon="resume",
            padx=sp(11),
            pady=sp(4),
            height=sp(30),
            radius=sp(RADIUS_BTN),
            icon_size=sp(15),
            tooltip=tr("tip_start_all"),
        )
        self.btn_start_all_queued.config(state="disabled")
        self.btn_start_all_queued.pack(side=tk.LEFT)

        self.toolbar_buttons = [
            (self.btn_add, tr("tip_add")),
            (self.btn_opts, tr("tip_settings")),
            (self.btn_toggle_pause_resume, tr("tip_pause")),
            (self.btn_delete, tr("tip_delete")),
            (self.btn_clean, tr("tip_clear")),
            (self.btn_start_all_queued, tr("tip_start_all")),
        ]

        # 4. Downloads Table Frame
        self.table_container = TactileTableContainer(right_container, r=sp(RADIUS_PANEL))
        self.table_container.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=0, pady=(0, 0))
        table_frame = self.table_container.inner_frame

        cols = ("name", "status", "size", "speed")
        self.tree = GlassTableView(
            table_frame,
            columns=cols,
            row_height=sp(60),
            on_add_url_click=self.open_add_url_dialog,
            on_retry_click=self.resume_task_by_id,
            on_extension_docs_click=self.open_extension_install_docs,
        )
        self.tree.pack(fill=tk.BOTH, expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select, add="+")

        self.tree.heading("name", text=tr("col_name"), command=lambda: self.sort_by_column("name"))
        self.tree.heading("status", text=tr("col_status"), command=lambda: self.sort_by_column("status"))
        self.tree.heading("size", text=tr("col_size"), command=lambda: self.sort_by_column("size"))
        self.tree.heading("speed", text=tr("col_speed"), command=lambda: self.sort_by_column("speed"))

        self.tree.column("name", width=sp(260), minwidth=sp(150), anchor=tk.W)
        self.tree.column("status", width=sp(112), minwidth=sp(104), anchor=tk.W)
        self.tree.column("size", width=sp(84), anchor=tk.E, minwidth=sp(76))
        self.tree.column("speed", width=sp(104), anchor=tk.E, minwidth=sp(96))

        self.tree.bind("<Double-1>", self.on_double_click_item)
        self.tree.bind("<space>", self._on_shortcut_space, add="+")
        self.tree.bind("<Delete>", lambda _e: self.delete_selected(confirm=True), add="+")

        # Context Menu for Right-Click on rows
        self._build_context_menu()

        def _on_tree_right_click(event):
            item = self.tree.identify_row(event.y)
            if item:
                if item not in self.tree.selection():
                    self.tree.selection_set(item)
                self._sync_context_menu_for_selection()
                try:
                    self.context_menu.tk_popup(event.x_root, event.y_root)
                finally:
                    self.context_menu.grab_release()

        self.tree.bind("<Button-3>", _on_tree_right_click)

        # Empty state is handled natively and seamlessly inside GlassTableView.
        # Keep empty_state_frame and its attributes for 100% test compatibility
        self.empty_state_frame = tk.Canvas(
            table_frame,
            width=380,
            height=210,
            bg=THEME["surface"],
            highlightthickness=0,
        )
        self.empty_state_title_id = self.empty_state_frame.create_text(
            190, 92,
            text=tr("empty_title"),
            fill=THEME["text_primary"],
            font=(FONT_DISPLAY, 11, "bold"),
        )
        self.empty_state_desc_id = self.empty_state_frame.create_text(
            190, 118,
            text=tr("empty_desc"),
            fill=THEME["text_secondary"],
            font=FONT_BODY,
            justify=tk.CENTER,
        )
        self.btn_empty_add = create_modern_button(
            self.empty_state_frame,
            text=tr("empty_btn"),
            command=self.open_add_url_dialog,
            kind="primary",
            padx=18,
            pady=6,
            radius=9,
            tooltip=tr("tip_add"),
        )
        self.btn_empty_add.configure(takefocus=False)

        self.paned.add(right_container, minsize=400)

        self.details_panel = LiquidGlassDetailsPanel(
            self.paned.container,
            on_primary_action=self._on_details_primary_action,
            on_folder_action=self._open_details_task_folder,
            on_remove_action=self.delete_selected,
            on_copy_action=self._copy_details_link,
            on_close_action=self._close_details_overlay,
            on_progress_action=self.show_progress_selected,
            render_bg_fn=_render_panel_glass_bg,
            r=sp(RADIUS_PANEL),
        )
        self.paned.set_details(self.details_panel, 0, relayout=False)


    def _tick_ui(self):
        tid_ev = getattr(self, "_tick_ui_id", None)
        if tid_ev is not None:
            try:
                self.root.after_cancel(tid_ev)
            except Exception:
                pass
            self._tick_ui_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        drain_deferred_tk_gc()
        self._drain_main_callbacks()
        try:
            if not self.root.winfo_exists():
                return
            if self.root.state() == "withdrawn":
                all_tasks = self.queue.list_tasks() if hasattr(self, "queue") else []
                has_active = any(
                    t.status == TaskStatus.DOWNLOADING
                    for t in all_tasks
                )
                if not has_active:
                    now = time.time()
                    if now - getattr(self, "_last_tray_trim", 0) > 45:
                        self._last_tray_trim = now
                        self._trim_memory_if_idle()
                    self._schedule_tick_ui(3000)
                else:
                    self._schedule_tick_ui(1000)
                return
        except Exception:
            pass

        now = time.time()
        all_tasks = self.queue.list_tasks()

        # Update category counts across all tasks
        if hasattr(self, "sidebar_items") and self.sidebar_items:
            cat_counts = {k: 0 for k in self.sidebar_items}
            cat_counts["all"] = len(all_tasks)
            for t in all_tasks:
                if t.status in (TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.QUEUED) and "in_progress" in cat_counts:
                    cat_counts["in_progress"] += 1
                if t.status == TaskStatus.COMPLETED and "finished" in cat_counts:
                    cat_counts["finished"] += 1
                if t.status in (TaskStatus.FAILED, TaskStatus.CANCELLED) and "failed" in cat_counts:
                    cat_counts["failed"] += 1
                c = self._detect_category(t.url, t.output_path).lower()
                if "video" in c and "video" in cat_counts:
                    cat_counts["video"] += 1
                elif ("musik" in c or "audio" in c) and "music" in cat_counts:
                    cat_counts["music"] += 1
                elif ("gambar" in c or "image" in c) and "pictures" in cat_counts:
                    cat_counts["pictures"] += 1
                elif ("program" in c or "exe" in c or "msi" in c) and "programs" in cat_counts:
                    cat_counts["programs"] += 1
                elif ("dokumen" in c or "pdf" in c or "doc" in c) and "documents" in cat_counts:
                    cat_counts["documents"] += 1
                elif ("kompres" in c or "zip" in c) and "compressed" in cat_counts:
                    cat_counts["compressed"] += 1

            for k, count in cat_counts.items():
                if k in self.sidebar_items:
                    self.sidebar_items[k].set_count(count)

        # Filter by active category
        tasks = all_tasks
        if hasattr(self, "active_category_filter") and self.active_category_filter:
            kf = self.active_category_filter
            if kf in ("in_progress", "downloading"):
                tasks = [t for t in tasks if t.status in (TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.QUEUED)]
            elif kf == "finished":
                tasks = [t for t in tasks if t.status == TaskStatus.COMPLETED]
            elif kf == "failed":
                tasks = [t for t in tasks if t.status in (TaskStatus.FAILED, TaskStatus.CANCELLED)]
            elif kf in ("video", "music", "pictures", "programs", "documents", "compressed"):
                cat_map_check = {
                    "video": "video",
                    "music": "musik",
                    "pictures": "gambar",
                    "programs": "program",
                    "documents": "dokumen",
                    "compressed": "berkas terkompresi",
                }
                expected = cat_map_check.get(kf, "")
                tasks = [t for t in tasks if expected in self._detect_category(t.url, t.output_path).lower()]

        # Filter by search query if active
        query = ""
        if hasattr(self, "search_entry_capsule") and self.search_entry_capsule:
            query = self.search_entry_capsule.get().strip().lower()
        elif hasattr(self, "search_var") and self.search_var:
            raw_q = self.search_var.get().strip().lower()
            if raw_q not in ("cari unduhan", "cari unduhan...", "search downloads", "search downloads...", "cari...", "search..."):
                query = raw_q
        if query:
            tasks = [t for t in tasks if query in os.path.basename(t.output_path).lower() or query in (t.url or "").lower()]

        total_speed = 0.0
        running_count = 0
        queued_count = 0
        for t_all in all_tasks:
            tid_all = t_all.task_id
            if t_all.status == TaskStatus.DOWNLOADING:
                running_count += 1
                prev_b = self.last_bytes.get(tid_all, 0)
                prev_t = self.last_time.get(tid_all, now)
                dt = now - prev_t
                if dt >= 0.5:
                    speed = (t_all.bytes_downloaded - prev_b) / dt
                    self.task_speeds[tid_all] = speed
                    self.last_bytes[tid_all] = t_all.bytes_downloaded
                    self.last_time[tid_all] = now
                total_speed += self.task_speeds.get(tid_all, 0.0)
            elif t_all.status == TaskStatus.QUEUED:
                queued_count += 1

        # Sample sparkline ring buffer (1 sample/sec)
        if not hasattr(self, "speed_history"):
            self.speed_history = deque([0.0] * 60, maxlen=60)
        last_ts = getattr(self, "_last_spark_sample_ts", 0.0)
        if (now - last_ts) >= 0.9 or (total_speed > 0 and max(self.speed_history) == 0.0):
            self.speed_history.append(float(total_speed))
            self._last_spark_sample_ts = now

        # Update or insert table rows
        for task in tasks:
            tid = task.task_id
            fname = os.path.basename(task.output_path)
            size_str = format_bytes(task.total_bytes) if task.total_bytes > 0 else "—"

            # Compute transfer rate & ETA
            curr_speed = 0.0
            eta_text = ""
            if task.status == TaskStatus.DOWNLOADING:
                curr_speed = max(0.0, float(self.task_speeds.get(tid, 0.0)))
                speed_str = f"{format_bytes(int(curr_speed))}/s"
                if curr_speed > 0.0 and task.total_bytes > task.bytes_downloaded:
                    rem_bytes = task.total_bytes - task.bytes_downloaded
                    eta_sec_tot = max(1, int(rem_bytes / curr_speed))
                    if eta_sec_tot < 60:
                        eta_inner = tr("eta_sec", v=eta_sec_tot)
                    elif eta_sec_tot < 3600:
                        eta_inner = tr("eta_min", v=max(1, eta_sec_tot // 60))
                    else:
                        hrs = eta_sec_tot // 3600
                        mins = (eta_sec_tot % 3600) // 60
                        eta_inner = f"{tr('eta_hr', v=hrs)} {tr('eta_min', v=mins)}" if mins else tr("eta_hr", v=hrs)
                    eta_text = tr("eta_left", eta=eta_inner)
            else:
                speed_str = "\u2014"

            # Format status with localized clean label and semantic color tag
            status_tag = "normal"
            if task.status == TaskStatus.DOWNLOADING:
                status_label = tr("status_downloading")
                status_tag = "downloading"
            elif task.status == TaskStatus.COMPLETED:
                status_label = tr("status_completed")
                status_tag = "completed"
            elif task.status == TaskStatus.PAUSED:
                status_label = tr("status_paused")
                status_tag = "paused"
            elif task.status == TaskStatus.QUEUED:
                status_label = tr("status_queued")
                status_tag = "queued"
            elif task.status == TaskStatus.FAILED:
                status_label = tr("status_failed")
                status_tag = "failed"
            elif task.status == TaskStatus.CANCELLED:
                status_label = tr("status_failed")
                status_tag = "cancelled"
            else:
                status_label = task.status.value

            pct = 0.0
            if task.total_bytes > 0:
                pct = min(100.0, (task.bytes_downloaded / task.total_bytes) * 100)
            elif task.status == TaskStatus.COMPLETED:
                pct = 100.0

            values = (
                fname,
                status_label,
                size_str,
                speed_str,
            )
            cur_lang = getattr(self, "_active_lang", None)
            waiting_tip = (
                tr("tip_waiting_for_slot", lang=cur_lang)
                if (task.status == TaskStatus.QUEUED and self.is_waiting_for_slot(tid))
                else ""
            )
            meta = {
                "url": task.url,
                "pct": pct,
                "total_bytes": int(task.total_bytes or 0),
                "bytes_downloaded": int(task.bytes_downloaded or 0),
                "speed_bps": float(curr_speed),
                "eta_text": eta_text,
                "status_tag": status_tag,
                "status_tip": waiting_tip,
                "resume_notice": self._translate_resume_notice(getattr(task, "resume_notice", None), lang=cur_lang),
                "error": self._translate_user_error(getattr(task, "error", None), lang=cur_lang),
            }

            if self.tree.exists(tid):
                self.tree.item(tid, values=values, tags=(status_tag,), meta=meta)
            else:
                self.tree.insert("", "end", iid=tid, values=values, tags=(status_tag,), meta=meta)

        # Remove deleted tasks from treeview
        current_task_ids = {t.task_id for t in tasks}
        for item_id in self.tree.get_children(""):
            if item_id not in current_task_ids:
                self.tree.delete(item_id)

        # Empty state is rendered directly inside GlassTableView._render_empty_state;
        # never place legacy empty_state_frame over it so there is zero card overlap.
        if hasattr(self, "empty_state_frame") and self.empty_state_frame:
            if bool(self.empty_state_frame.place_info()):
                self.empty_state_frame.place_forget()

        # Update unified Transfer Strip telemetry & sparkline ring buffer
        speed_val_str = f"{format_bytes(int(total_speed))}/s"
        if hasattr(self, "stat_bar") and hasattr(self.stat_bar, "set_metrics"):
            self.stat_bar.set_metrics(
                total_speed_bps=total_speed,
                running=running_count,
                queued=queued_count,
                total_files=len(all_tasks),
                speed_history=list(self.speed_history),
            )
        if hasattr(self, "storage_card") and hasattr(self.storage_card, "refresh_path"):
            new_disp = self.storage_card._resolve_default_path()
            if new_disp != self.storage_card._display_path:
                self.storage_card.refresh_path()

        self._sync_contextual_toolbar(allow_animate=False)

        self._statusbar_summary_full = tr(
            "statusbar_summary_v2", total=len(all_tasks), active=running_count, speed=speed_val_str
        )
        if hasattr(self, "lbl_status_ipc") and self.lbl_status_ipc:
            self._sync_ipc_statusbar_label()
        self._reflow_statusbar()
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            ov_res.sync_live()
        elif (
            running_count == 0
            and queued_count == 0
            and not os.environ.get("PYTEST_CURRENT_TEST")
            and not getattr(self.root, "_window_resizing", False)
        ):
            now_t = time.time()
            last_t = getattr(self, "_last_idle_trim", 0.0)
            if last_t == 0.0:
                self._last_idle_trim = now_t
            elif now_t - last_t > 30.0:
                self._last_idle_trim = now_t
                self._trim_memory_if_idle()
        self._schedule_tick_ui(1000)


_LAZY_DIALOG_NAMES = frozenset({
    "AddUrlDialog",
    "BrowserConflictConfirmDialog",
    "ClipboardConsentDialog",
    "DeleteConfirmDialog",
    "DownloadCompleteDialog",
    "ExtensionInstallGuideDialog",
    "DownloadInfoDialog",
    "DownloadProgressDialog",
    "OptionsDialog",
})


def __getattr__(name: str) -> Any:
    if name in _LAZY_DIALOG_NAMES:
        cls = getattr(_dialogs, name)
        globals()[name] = cls
        return cls
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except Exception:
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    import ctypes
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass

    root = tk.Tk()
    app = JPDApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
