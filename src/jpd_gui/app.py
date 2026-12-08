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
from jpd_gui.dialogs import (
    AddUrlDialog,
    DownloadInfoDialog,
    DialogAction,
    DownloadProgressDialog,
    DownloadCompleteDialog,
    OptionsDialog,
)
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
    get_file_type_glyph,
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


class JPDApp:
    def __init__(self, root: tk.Tk, *, ipc_port: Optional[int] = None):
        self.root = root
        self.root.title(tr("app_name"))
        self.root.configure(bg=THEME["bg_dark"])

        # Clamp initial main window size, minsize, and position to active monitor work area (DPI-aware)
        from jpd_gui.dialog_widgets import get_monitor_work_area, get_window_frame_chrome

        work_x, work_y, work_w, work_h = get_monitor_work_area(self.root)
        nc_w, nc_h = get_window_frame_chrome(self.root)
        avail_w = max(320, work_w - nc_w - 16)
        avail_h = max(240, work_h - nc_h - 16)
        init_w = min(1040, avail_w)
        init_h = min(620, avail_h)
        min_w = min(840, avail_w)
        min_h = min(500, avail_h)
        pos_x = max(work_x + 4, min(work_x + (work_w - (init_w + nc_w)) // 2, work_x + work_w - (init_w + nc_w) - 4))
        pos_y = max(work_y + 4, min(work_y + (work_h - (init_h + nc_h)) // 2, work_y + work_h - (init_h + nc_h) - 4))
        self.root.geometry(f"{init_w}x{init_h}+{pos_x}+{pos_y}")
        self.root.minsize(min_w, min_h)

        # Ensure scaling matches monitor DPI and DWM dark titlebar stays active across lifecycle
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
        self.progress_dialogs: dict[str, DownloadProgressDialog] = {}
        self._progress_flush_lock = threading.Lock()
        self._dirty_progress_snapshots: dict[str, tuple[DownloadProgressDialog, int, int, float, Optional[list[dict]]]] = {}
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
        self._complete_dialog: Optional[DownloadCompleteDialog] = None
        self._complete_queue: list[dict[str, Any]] = []
        self._complete_wait_after_id: Optional[str] = None
        self._options_dialog: Optional[OptionsDialog] = None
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
            self.root.withdraw()
            self.root.after(300, self._trim_memory_if_idle)
        else:
            self.root.deiconify()
            try:
                from jpd_gui.dialog_widgets import set_programmatic_focus

                set_programmatic_focus(self.root, self.tree.viewport)
            except Exception:
                pass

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

    def _is_tk_clipboard_patched(self) -> bool:
        try:
            return "clipboard_get" in self.root.__dict__
        except Exception:
            return False

    def _get_clipboard_seq_safe(self) -> int:
        from jpd_core.clipboard import get_clipboard_sequence_number

        return get_clipboard_sequence_number()

    def _read_clipboard_text_safe(self) -> str:
        from jpd_core.clipboard import MAX_CLIPBOARD_CHARS, read_clipboard_unicode_text

        if self._is_tk_clipboard_patched():
            try:
                raw = self.root.clipboard_get()
                if not isinstance(raw, str) or len(raw) > MAX_CLIPBOARD_CHARS:
                    return ""
                return raw
            except Exception:
                return ""
        raw_w = read_clipboard_unicode_text(max_chars=MAX_CLIPBOARD_CHARS)
        return raw_w if isinstance(raw_w, str) else ""

    def _is_other_app_fullscreen_safe(self) -> bool:
        from jpd_core.clipboard import is_other_app_fullscreen

        return is_other_app_fullscreen()

    def _has_open_modal_for_clipboard(self) -> bool:
        if getattr(self, "_blocking_modal_depth", 0) > 0:
            return True
        for attr in ("_options_dialog", "_add_url_dialog", "_clipboard_info_dialog", "_last_download_info_dialog"):
            dlg = getattr(self, attr, None)
            if dlg is None:
                continue
            top = getattr(dlg, "top", None)
            if top is None:
                continue
            try:
                if top.winfo_exists():
                    return True
            except Exception:
                pass
        return False

    def _schedule_drain_pending_clipboard_url(self) -> None:
        if not getattr(self, "_pending_clipboard_url", None):
            return
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        try:
            if self.root.winfo_exists():
                self.root.after(30, self._drain_pending_clipboard_url)
        except Exception:
            pass

    def _drain_pending_clipboard_url(self) -> bool:
        pending = getattr(self, "_pending_clipboard_url", None)
        if not pending:
            return False
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            self._pending_clipboard_url = None
            return False
        if not self.settings.get_monitor_clipboard():
            self._pending_clipboard_url = None
            return False
        if self._has_open_modal_for_clipboard() or self._is_other_app_fullscreen_safe():
            return False
        self._pending_clipboard_url = None
        from jpd_core.clipboard import extract_clipboard_download_url

        clean_url = extract_clipboard_download_url(
            pending,
            file_types=self.settings.get_file_types(),
            exceptions=self.settings.get_exceptions(),
        )
        if not clean_url or clean_url == getattr(self, "_last_clipboard_handled_url", ""):
            return False
        self._last_clipboard_handled_url = clean_url
        self._show_download_info_for_url(
            clean_url,
            from_clipboard=True,
            input_guard_sec=0.50,
            steal_focus=False,
        )
        return True

    def _start_clipboard_monitor(self) -> None:
        self._stop_clipboard_monitor()
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        # Record current sequence number (and snapshot text if tk fallback is patched) so pre-existing clipboard never triggers
        self._last_clipboard_seq = self._get_clipboard_seq_safe()
        if self._is_tk_clipboard_patched():
            self._last_clipboard_text = self._read_clipboard_text_safe()
        else:
            self._last_clipboard_text = ""
        self._pending_clipboard_url = None
        try:
            if self.root.winfo_exists():
                self._clipboard_after_id = self.root.after(
                    max(50, int(getattr(self, "_clipboard_poll_interval_ms", 700) or 700)),
                    self._poll_clipboard_tick,
                )
        except Exception:
            self._clipboard_after_id = None

    def _stop_clipboard_monitor(self) -> None:
        aid = getattr(self, "_clipboard_after_id", None)
        if aid is not None:
            try:
                self.root.after_cancel(aid)
            except Exception:
                pass
            self._clipboard_after_id = None
        self._pending_clipboard_url = None

    def _is_clipboard_url_downloadable(self, url: str) -> bool:
        from jpd_core.clipboard import extract_clipboard_download_url

        return (
            extract_clipboard_download_url(
                url,
                file_types=self.settings.get_file_types(),
                exceptions=self.settings.get_exceptions(),
            )
            is not None
        )

    def _poll_clipboard_once(self) -> bool:
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return False
        if not self.settings.get_monitor_clipboard():
            return False

        from jpd_core.clipboard import extract_clipboard_download_url, is_internal_clipboard_copy

        tk_patched = self._is_tk_clipboard_patched()
        cur_seq = self._get_clipboard_seq_safe()

        if not tk_patched:
            if cur_seq == getattr(self, "_last_clipboard_seq", 0):
                # Clipboard unchanged (~1 us check) -> just drain any queued URL if modal closed
                return self._drain_pending_clipboard_url()
            self._last_clipboard_seq = cur_seq
            raw_clip = self._read_clipboard_text_safe()
        else:
            raw_clip = self._read_clipboard_text_safe()
            if not raw_clip or raw_clip == getattr(self, "_last_clipboard_text", ""):
                return self._drain_pending_clipboard_url()
            self._last_clipboard_text = raw_clip

        if not raw_clip:
            return self._drain_pending_clipboard_url()

        if is_internal_clipboard_copy(raw_clip, seq=cur_seq):
            return False

        clean_url = extract_clipboard_download_url(
            raw_clip,
            file_types=self.settings.get_file_types(),
            exceptions=self.settings.get_exceptions(),
        )
        if not clean_url:
            return self._drain_pending_clipboard_url()

        # Debounce / dedup same URL so repeated copies or closing the dialog never re-triggers
        if clean_url == getattr(self, "_last_clipboard_handled_url", ""):
            return False

        if self._has_open_modal_for_clipboard():
            # Queue at most 1 latest URL; show automatically as soon as the open modal closes
            self._pending_clipboard_url = clean_url
            return False

        if self._is_other_app_fullscreen_safe():
            return False

        self._last_clipboard_handled_url = clean_url
        self._show_download_info_for_url(
            clean_url,
            from_clipboard=True,
            input_guard_sec=0.50,
            steal_focus=False,
        )
        return True

    def _poll_clipboard_tick(self) -> None:
        self._clipboard_after_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        if not self.settings.get_monitor_clipboard():
            return
        try:
            self._poll_clipboard_once()
        except Exception:
            pass
        try:
            if (
                not getattr(self, "_shutting_down", False)
                and not getattr(self, "_is_destroyed", False)
                and self.root.winfo_exists()
                and self.settings.get_monitor_clipboard()
            ):
                self._clipboard_after_id = self.root.after(
                    max(50, int(getattr(self, "_clipboard_poll_interval_ms", 700) or 700)),
                    self._poll_clipboard_tick,
                )
        except Exception:
            self._clipboard_after_id = None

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

    def _apply_initial_sash(self):
        try:
            target = SIDEBAR_WIDTH_COMPACT if getattr(self, "sidebar_compact", False) else SIDEBAR_WIDTH_EXPANDED
            self.paned.paneconfig(self.sidebar_frame, minsize=target)
            self.paned.sash_place(0, target, 0)
            self.sidebar_frame.configure(width=target)
            self._adapt_window_density(self.root.winfo_height())
        except Exception:
            pass

    def _detect_category(self, url: str, title: str) -> str:
        return detect_download_category(url, title)

    def _get_clean_title_with_ext(self, url: str, title: str, category: str) -> str:
        return sanitize_client_filename(title, url=url, category=category)

    def _get_connection_preset(self) -> tuple[tuple[float, float], int, float]:
        from jpd_core.engine import get_connection_preset

        ct = self.settings.get_connection_type() if hasattr(self.settings, "get_connection_type") else "high"
        return get_connection_preset(ct)

    def _check_file_security(self, filename: str, *, raw_filename: Optional[str] = None) -> tuple[bool, str]:
        """Evaluates two-tier file security warnings using single-source `jpd_core.security`."""
        is_susp, reason_code, params = evaluate_filename_security(filename, raw_filename=raw_filename)
        tier = get_filename_warning_tier(filename, raw_filename=raw_filename)
        if not is_susp or tier == "none":
            return False, ""
        if tier == "info":
            return True, tr("sec_warn_info_program")
        if reason_code == "double_ext":
            return True, tr("sec_warn_double_ext", **params)
        if reason_code == "obfuscated_chars":
            return True, tr("sec_warn_obfuscated_chars")
        if reason_code == "trailing_dot_space":
            return True, tr("sec_warn_trailing_dot_space")
        return True, tr("sec_warn_risky_ext", **params)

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
            payload_size = int(payload.get("file_size", 0))
            is_stream_url = any(d in url for d in ["youtube.com", "youtu.be", "tiktok.com", "vimeo.com"])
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

            dlg = DownloadInfoDialog(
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
                            headers = {
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
                                "Referer": "https://www.tiktok.com/" if ("tiktok.com" in url or "tiktok.com" in referer) else "https://www.google.com/",
                            }
                            ydl_opts = {
                                "quiet": True,
                                "skip_download": True,
                                "no_warnings": True,
                                "http_headers": headers,
                            }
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

    def _build_tray_menu(self):
        try:
            import pystray
            self.tray_menu_items = [
                pystray.MenuItem(tr("tray_open"), self.restore_from_tray, default=True),
                pystray.MenuItem(tr("tray_add_url"), lambda icon, item: self.root.after(0, self.open_add_url_dialog)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(tr("tray_resume_all"), lambda icon, item: self.root.after(0, self.resume_all)),
                pystray.MenuItem(tr("tray_pause_all"), lambda icon, item: self.root.after(0, self.pause_all)),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(tr("tray_options"), lambda icon, item: self.root.after(0, self.open_options_dialog)),
                pystray.MenuItem(tr("tray_exit"), lambda icon, item: self.root.after(0, self.quit_app)),
            ]
            return pystray.Menu(*self.tray_menu_items)
        except Exception:
            return None

    def _init_tray(self):
        """Initializes system tray icon in a background daemon thread."""
        self._build_tray_menu()
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return
        try:
            import pystray
            from PIL import Image

            png_p = get_app_png_path() or os.path.abspath("icon.png")
            if os.path.exists(png_p):
                with Image.open(png_p) as _tray_im:
                    tray_img = _tray_im.resize((32, 32))
            else:
                tray_img = Image.new("RGBA", (32, 32), color=THEME["accent_primary"])

            tray_menu = self._build_tray_menu()

            self.tray_icon = pystray.Icon(
                "JustPressDownload",
                tray_img,
                "Just Press Download",
                tray_menu,
            )
            th = threading.Thread(target=self.tray_icon.run, daemon=True)
            th.start()
        except Exception:
            self.tray_icon = None

    def restore_from_tray(self, icon=None, item=None):
        """Restores and brings main window to front."""
        def _restore():
            drain_deferred_tk_gc()
            try:
                self._minimized_to_tray = False
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
                self.root.state("normal")
                self._finish_window_resize(force_redraw=True)
                apply_dark_titlebar(self.root)
                _apply_win32_native_icon(self.root)
                self.root.after(25, lambda: apply_dark_titlebar(self.root))
                self._sync_contextual_toolbar()
                self._schedule_tick_ui(10)
                dlg = self._complete_dialog
                if dlg is not None and hasattr(dlg, "top") and dlg.top.winfo_exists():
                    try:
                        if dlg.top.state() != "iconic":
                            dlg.top.lift()
                    except Exception:
                        pass
                self._pump_complete_queue()
            except Exception:
                pass
        self.root.after(0, _restore)

    def minimize_to_tray(self):
        """Minimizes main window to system tray and reclaims unused working set memory."""
        try:
            self._minimized_to_tray = True
            self._cancel_resize_settle()
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and ov_res.active:
                ov_res.finish(restore_ui=False, resume_shimmer=False)
            if hasattr(self, "_cancel_details_animations"):
                self._cancel_details_animations(commit=True)
            try:
                self.root._window_resizing = False  # type: ignore[attr-defined]
            except Exception:
                pass
            if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                self.tree.set_resizing(False, resume_shimmer=False)
            # Keep an already-open DownloadCompleteDialog visible independently instead of hiding with owner
            dlg = self._complete_dialog
            if dlg is not None and hasattr(dlg, "top") and dlg.top.winfo_exists():
                try:
                    dlg.top.transient("")
                    dlg.top.deiconify()
                    dlg.top.lift()
                    apply_dark_titlebar(dlg.top)
                except Exception:
                    pass
            self.root.withdraw()
            drain_deferred_tk_gc()
            if hasattr(self, "tray_icon") and self.tray_icon and hasattr(self.tray_icon, "notify"):
                try:
                    self.tray_icon.notify(tr("tray_notify_minimized"), "Just Press Download")
                except Exception:
                    pass
            self.root.after(150, self._trim_memory_if_idle)
        except Exception:
            pass

    def _trim_memory_if_idle(self):
        """Releases cyclic Python objects via GC when in tray or idle."""
        try:
            if hasattr(self, "queue"):
                active = any(
                    t.status in (TaskStatus.DOWNLOADING, TaskStatus.QUEUED)
                    for t in self.queue.list_tasks()
                )
                if active:
                    return

            import gc
            gc.collect()
            drain_deferred_tk_gc()
        except Exception:
            pass

    def _on_progress_dialog_closed(self, task_id: str) -> None:
        """Removes a closed progress dialog from tracking without disturbing the download task."""
        pd = self.progress_dialogs.get(task_id)
        if pd is not None:
            try:
                exists = bool(pd.top.winfo_exists())
            except Exception:
                exists = False
            if not exists or getattr(pd, "_closed", False):
                self.progress_dialogs.pop(task_id, None)

    def _cleanup_task_tracking(self, task_id: str, *, keep_progress_dialog: bool = False):
        """Frees tracking dictionary references and closed dialogs for completed/cancelled tasks."""
        self.active_threads.pop(task_id, None)
        self.stop_events.pop(task_id, None)
        self.task_speeds.pop(task_id, None)
        self.last_bytes.pop(task_id, None)
        self.last_time.pop(task_id, None)
        self.task_headers.pop(task_id, None)
        self.task_referers.pop(task_id, None)
        if not keep_progress_dialog and task_id in self.progress_dialogs:
            try:
                self.progress_dialogs[task_id].close()
            except Exception:
                pass
            self.progress_dialogs.pop(task_id, None)

    def quit_app(self):
        """Full exit: stops background services, tray icon, and destroys root window."""
        self._shutting_down = True
        self._flush_main_callbacks_on_shutdown()
        drain_deferred_tk_gc()
        if hasattr(self, "_cancel_details_animations"):
            self._cancel_details_animations(commit=False)
        tid_ev = getattr(self, "_tick_ui_id", None)
        if tid_ev is not None:
            try:
                self.root.after_cancel(tid_ev)
            except Exception:
                pass
            self._tick_ui_id = None
        p_flush = getattr(self, "_progress_flush_timer_id", None)
        if p_flush is not None:
            try:
                self.root.after_cancel(p_flush)
            except Exception:
                pass
            self._progress_flush_timer_id = None
        if hasattr(self, "_dirty_progress_snapshots"):
            with self._progress_flush_lock:
                self._dirty_progress_snapshots.clear()
        c_wait = getattr(self, "_complete_wait_after_id", None)
        if c_wait is not None:
            try:
                self.root.after_cancel(c_wait)
            except Exception:
                pass
            self._complete_wait_after_id = None
        self._complete_queue.clear()
        if getattr(self, "_complete_dialog", None) is not None:
            try:
                self._complete_dialog.close()
            except Exception:
                pass
            self._complete_dialog = None
        # Stop all running tasks cleanly and wait briefly for chunk flush+fsync before persisting queue
        for event in list(self.stop_events.values()):
            try:
                event.set()
            except Exception:
                pass
        for th in list(self.active_threads.values()):
            try:
                if th is not None and th.is_alive() and th is not threading.current_thread():
                    th.join(timeout=2.0)
            except Exception:
                pass

        # Save persistent task queue
        try:
            self.queue.save_to_file(self.settings.get_tasks_filepath())
        except Exception:
            pass

        if hasattr(self, "tray_icon") and self.tray_icon:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
            self.tray_icon = None
        if hasattr(self, "server") and self.server:
            try:
                self.server.stop()
            except Exception:
                pass
        self._close_resume_notice_popup()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_close(self):
        try:
            cur_grab = self.root.grab_current()
            if cur_grab is not None and cur_grab.winfo_exists():
                grab_top = cur_grab.winfo_toplevel()
                if grab_top is not self.root and grab_top.winfo_exists():
                    prev_focus = self.root.focus_get()
                    grab_top.deiconify()
                    grab_top.lift()
                    if prev_focus is not None and prev_focus.winfo_exists() and prev_focus.winfo_toplevel() is grab_top:
                        prev_focus.focus_set()
                    else:
                        grab_top.focus_force()
                    return
        except Exception:
            pass
        if self.settings.get_close_to_tray():
            self.minimize_to_tray()
        else:
            self.quit_app()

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

    def _build_main_content(self):
        self.paned = ModernMainPaned(self.root, bg=THEME["bg_dark"])
        self.paned.pack(fill=tk.BOTH, expand=True, padx=16, pady=(16, 12))
        self._transition_overlay = _SidebarTransitionOverlay(self)
        self._resize_overlay = _WindowResizeOverlay(self)
        self._details_overlay = _DetailsTransitionOverlay(self)
        self.paned._on_container_resize = self._on_paned_container_resize

        # Left Sidebar: Floating Liquid Glass Navigation Rail (232 px)
        self.sidebar_frame = SidebarGlassContainer(
            self.paned.container,
            width=SIDEBAR_WIDTH_EXPANDED,
            r=RADIUS_PANEL,
        )
        self.sidebar_visible = True
        self.sidebar_compact = False
        self._sidebar_compact_rows = False
        sidebar_inner = self.sidebar_frame.inner_frame
        self.sidebar_frame.bind("<Configure>", lambda e: self._adapt_sidebar_density(e.height), add="+")

        # Bottom Container holding open storage block & compact folder button
        self.sidebar_bottom = tk.Canvas(sidebar_inner, bg=THEME["tree_bg"], highlightthickness=0, bd=0, height=82)
        self.sidebar_bottom.pack_propagate(False)
        self.sidebar_bottom.pack(side=tk.BOTTOM, fill=tk.X, pady=0)
        self.sidebar_bottom.bind(
            "<Configure>",
            lambda e: self._on_sidebar_bottom_configure(e.width, e.height),
            add="+",
        )

        # Compact Folder Button (for compact 56px mode; unmapped while expanded -> takefocus=False)
        self.btn_compact_folder = GlassButtonCanvas(
            self.sidebar_bottom,
            text="",
            command=self.open_selected_folder,
            width=34,
            height=34,
            radius=9,
            font=(FONT_DISPLAY, 11),
            tooltip=tr("tip_folder"),
            icon="folder",
            takefocus=False,
        )

        # Storage footer block (for expanded 232px mode)
        self.storage_card = TactileStorageCard(self.sidebar_bottom, on_open_folder=self.open_selected_folder, r=RADIUS_SM)
        self.storage_card.place(x=0, y=0, width=216, height=82)
        tk.Misc.lift(self.storage_card)

        # Slim top sidebar header displaying LIBRARY section title + discreet collapse button
        self.sidebar_header = tk.Canvas(sidebar_inner, bg=THEME["tree_bg"], highlightthickness=0, bd=0, height=26)
        self.sidebar_header.pack_propagate(False)
        self.sidebar_header.pack(side=tk.TOP, fill=tk.X, pady=0)
        self.sidebar_header.bind(
            "<Configure>",
            lambda e: self._on_sidebar_header_configure(e.width),
            add="+",
        )

        nav_title_id = self.sidebar_header.create_text(
            12,
            13,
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
            width=24,
            height=22,
            radius=6,
            font=(FONT_DISPLAY, 9),
            tooltip=tr("tip_toggle_sidebar"),
        )
        self.btn_hamburger.bind("<Button-3>", lambda e: self.menubar.tk_popup(e.x_root, e.y_root), add="+")
        self.btn_hamburger.place(x=184, y=2, width=24, height=22)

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
        self.frame_sec_kategori = SidebarSectionCanvas(self.nav_scroller.inner, text=tr("sec_categories_short"), height=26, show_divider=True)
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
        self.paned.add(self.sidebar_frame, minsize=56)

        # Right Container: Top Header -> Transfer Strip -> Contextual Toolbar -> Table
        right_container = tk.Frame(self.paned.container, bg=THEME["bg_dark"])
        self.right_container = right_container

        # 1. Top Header Row (Left: Page Title | Right: Search 260px, Settings 38x38, Add URL solid primary)
        self.header_frame = tk.Frame(right_container, bg=THEME["bg_dark"], height=40)
        self.header_frame.pack_propagate(False)
        self.header_frame.pack(side=tk.TOP, fill=tk.X, pady=(0, 14))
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
            padx=14,
            pady=6,
            height=38,
            radius=RADIUS_BTN,
            tooltip=tr("tip_add"),
        )
        self.btn_add.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_opts = create_modern_button(
            self.header_frame,
            text="",
            command=self.open_options_dialog,
            kind="toolbar",
            icon="settings",
            width=38,
            height=38,
            padx=0,
            pady=0,
            radius=RADIUS_BTN,
            tooltip=tr("tip_settings"),
        )
        self.btn_opts.pack(side=tk.RIGHT, padx=(8, 0))

        self.search_entry_capsule = GlassSearchEntry(
            self.header_frame,
            placeholder=tr("tb_search_placeholder"),
            on_change=self._on_search_query_changed,
            width=260,
            height=38,
            radius=RADIUS_BTN,
            bg=THEME["bg_dark"],
        )
        self.search_entry_capsule.resize(260)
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

        # 2. Transfer Strip (Single 92px translucent glass panel with sparkline + metrics)
        self.stat_bar = TransferStripPanel(right_container, r=RADIUS_PANEL, height=92)
        self.stat_bar.pack(side=tk.TOP, fill=tk.X, pady=(0, 14))
        self.card_speed = self.stat_bar.card_speed
        self.card_active = self.stat_bar.card_active
        self.card_total = self.stat_bar.card_total
        self.lbl_stat_speed = self.stat_bar.lbl_stat_speed
        self.lbl_stat_active = self.stat_bar.lbl_stat_active
        self.lbl_stat_total = self.stat_bar.lbl_stat_total

        # 3. Contextual Action Toolbar (Pause/Resume toggle, Remove, separator, Clear finished)
        self.contextual_bar = tk.Frame(right_container, bg=THEME["bg_dark"], height=32)
        self.contextual_bar.pack_propagate(False)
        self.contextual_bar.pack(side=tk.TOP, fill=tk.X, pady=(0, 12))

        self.lbl_selection_count = tk.Label(
            self.contextual_bar,
            text=tr("sel_none"),
            bg=THEME["bg_dark"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 9),
            anchor=tk.W,
        )
        self.lbl_selection_count.pack(side=tk.LEFT, padx=(0, 10))

        self.btn_toggle_pause_resume = create_modern_button(
            self.contextual_bar,
            text=tr("tb_pause"),
            command=self.pause_selected,
            kind="toolbar",
            icon="pause",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
            tooltip=tr("tip_pause"),
        )
        self.btn_toggle_pause_resume.config(state="disabled")
        self.btn_toggle_pause_resume.pack(side=tk.LEFT, padx=(0, 6))

        self.btn_delete = create_modern_button(
            self.contextual_bar,
            text=tr("tb_remove"),
            command=self.delete_selected,
            kind="danger",
            icon="delete",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
            tooltip=tr("tip_delete"),
        )
        self.btn_delete.config(state="disabled")
        self.btn_delete.pack(side=tk.LEFT, padx=(0, 8))

        self.ctx_separator = tk.Frame(self.contextual_bar, width=1, height=18, bg=THEME["glass_border"])
        self.ctx_separator.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_clean = create_modern_button(
            self.contextual_bar,
            text=tr("tb_clear_finished_count", count=0),
            command=self.delete_completed,
            kind="toolbar",
            icon="clear",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
            tooltip=tr("tip_clear"),
        )
        self.btn_clean.config(state="disabled")
        self.btn_clean.pack(side=tk.LEFT, padx=(0, 6))

        self._start_all_full_label = tr("tb_start_all_count", count=0)
        self.btn_start_all_queued = create_modern_button(
            self.contextual_bar,
            text=self._start_all_full_label,
            command=self.start_all_queued,
            kind="toolbar",
            icon="resume",
            padx=11,
            pady=4,
            height=30,
            radius=RADIUS_BTN,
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
        self.table_container = TactileTableContainer(right_container, r=RADIUS_PANEL)
        self.table_container.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=0, pady=(0, 0))
        table_frame = self.table_container.inner_frame

        cols = ("name", "status", "size", "speed")
        self.tree = GlassTableView(
            table_frame,
            columns=cols,
            row_height=60,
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

        self.tree.column("name", width=260, minwidth=150, anchor=tk.W)
        self.tree.column("status", width=112, minwidth=104, anchor=tk.W)
        self.tree.column("size", width=84, anchor=tk.E, minwidth=76)
        self.tree.column("speed", width=104, anchor=tk.E, minwidth=96)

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
            r=RADIUS_PANEL,
        )
        self.paned.set_details(self.details_panel, 0, relayout=False)

    def _build_statusbar(self):
        self.statusbar_outer = tk.Frame(self.root, bg=THEME["bg_dark"], height=29)
        self.statusbar_outer.pack_propagate(False)
        self.statusbar_outer.pack(side=tk.BOTTOM, fill=tk.X)

        self.statusbar_divider = tk.Frame(self.statusbar_outer, bg=THEME["glass_border"], height=1)
        self.statusbar_divider.pack(side=tk.TOP, fill=tk.X)

        self.statusbar_container = tk.Frame(
            self.statusbar_outer,
            bg=THEME["bg_dark"],
            height=28,
        )
        self.statusbar_container.pack_propagate(False)
        self.statusbar_container.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=16)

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

        # Pack left summary AFTER right-side indicators so narrow 640px windows prioritize active notices
        self.statusbar.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.statusbar_container.bind("<Configure>", lambda _e: self._reflow_statusbar(), add="+")

        notice_bak = settings.consume_corrupt_notice() if hasattr(settings, "consume_corrupt_notice") else None
        if notice_bak:
            self._show_settings_notice(notice_bak)

    def _persist_queue(self, force: bool = False):
        if not hasattr(self, "queue") or not hasattr(self, "settings"):
            return
        now = time.monotonic()
        if not force and (now - getattr(self, "_last_queue_save_ts", 0.0)) < 0.45:
            return
        self._last_queue_save_ts = now
        try:
            self.queue.save_to_file(self.settings.get_tasks_filepath())
        except Exception:
            pass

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
            return JPDApp._translate_resume_notice(txt, lang=cur_lang)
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
            notice_used_w = 0
            if getattr(self, "_resume_notice_raw", None) and hasattr(self, "lbl_resume_notice"):
                cur_lang = getattr(self, "_active_lang", None)
                full_n = self._translate_resume_notice(self._resume_notice_raw, lang=cur_lang)
                self._resume_notice_full_text = full_n
                # Prioritize notice at narrow 640px widths while keeping compact left summary visible
                min_left_reserve = 96 if cont_w < 760 else 170
                max_notice_px = max(120, cont_w - ipc_w - set_w - min_left_reserve - 26)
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
                avail_left = max(60, cont_w - ipc_w - set_w - notice_used_w - 14)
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
        if not self.sidebar_compact and width >= 100 and getattr(self, "_last_sb_hdr_w", None) != width:
            self._last_sb_hdr_w = width
            self.btn_hamburger.place(x=max(4, width - 28), y=2, width=24, height=22)

    def _adapt_sidebar_density(self, panel_h: int):
        if panel_h < 120:
            return
        compact_rows = panel_h < 490
        if compact_rows != getattr(self, "_sidebar_compact_rows", False):
            self._sidebar_compact_rows = compact_rows
            item_h = 26 if compact_rows else 32
            for item in self.sidebar_items.values():
                if hasattr(item, "set_row_height"):
                    item.set_row_height(item_h)
            if hasattr(self, "frame_sec_kategori"):
                try:
                    self.frame_sec_kategori.configure(height=22 if compact_rows else 26)
                except Exception:
                    pass
            bot_h = 56 if compact_rows else 82
            try:
                self.sidebar_bottom.configure(height=bot_h)
                if not self.sidebar_compact:
                    bw = self.sidebar_bottom.winfo_width() or 216
                    self.storage_card.place(x=0, y=0, width=bw, height=bot_h)
            except Exception:
                pass
            if hasattr(self, "nav_scroller"):
                self.nav_scroller._update_scrollregion()

    def _adapt_window_density(self, win_h: int):
        if win_h < 120 or not hasattr(self, "stat_bar"):
            return
        target_h = compute_transfer_strip_height(win_h)
        try:
            cur_h = int(self.stat_bar.cget("height"))
        except Exception:
            cur_h = 92
        if cur_h != target_h:
            self.stat_bar.configure(height=target_h)
            self.stat_bar._fg_sig = None
            self.stat_bar._cache_key = None
            if hasattr(self, "table_container"):
                self.table_container._cache_key = None
            if getattr(self, "details_panel", None) is not None and self.details_panel.overlay_mode and self.details_panel.cur_width > 0:
                self.paned.layout_now()

    def _update_header_layout(self, width: Optional[int] = None):
        w = width if width is not None else (self.header_frame.winfo_width() if hasattr(self, "header_frame") else 0)
        if w < 120 or not hasattr(self, "search_entry_capsule"):
            return
        try:
            title_font_sz = 14 if w < 620 else 16
            if hasattr(self, "lbl_page_title") and self.lbl_page_title:
                cur_title_txt = self.lbl_page_title.cget("text")
                title_sig = (title_font_sz, cur_title_txt)
                if getattr(self, "_last_header_title_sig", None) != title_sig:
                    self._last_header_title_sig = title_sig
                    self.lbl_page_title.configure(font=(FONT_DISPLAY, title_font_sz, "bold"))
                    self._cached_title_reqw = self.lbl_page_title.winfo_reqwidth()
                title_w = getattr(self, "_cached_title_reqw", None) or self.lbl_page_title.winfo_reqwidth()
            else:
                title_w = 130
            add_txt = self.btn_add.cget("text") if self.btn_add else ""
            if getattr(self, "_last_add_req_txt", None) != add_txt or getattr(self, "_cached_add_reqw", None) is None:
                self._last_add_req_txt = add_txt
                self._cached_add_reqw = self.btn_add.winfo_reqwidth() if self.btn_add else 100
            add_w = self._cached_add_reqw
            opts_w = 38
            _font_sz, target_w = compute_header_layout(w, title_w, add_w, opts_w)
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
        self._sync_contextual_toolbar(allow_animate=True)

    def _compute_details_env(self) -> tuple[bool, int]:
        cw = self.paned.container.winfo_width() if hasattr(self, "paned") else 0
        ch = self.paned.container.winfo_height() if hasattr(self, "paned") else 0
        if cw < 120:
            try:
                rw = int(self.root.winfo_width() or 1280)
            except Exception:
                rw = 1280
            cw = max(120, (rw if rw > 100 else 1280) - 32)
        if ch < 120:
            try:
                rh = int(self.root.winfo_height() or 800)
            except Exception:
                rh = 800
            ch = max(120, (rh if rh > 100 else 800) - 57)
        try:
            win_w = int(self.root.winfo_width())
        except Exception:
            win_w = 0
        try:
            win_h = int(self.root.winfo_height())
        except Exception:
            win_h = 0
        if win_w <= 100:
            win_w = cw + 32
        if win_h <= 100:
            win_h = ch + 57
        sb_vis = bool(getattr(self, "sidebar_visible", True))
        sb_w = SIDEBAR_WIDTH_COMPACT if getattr(self, "sidebar_compact", False) else SIDEBAR_WIDTH_EXPANDED
        det_req = self.details_panel.target_width if getattr(self, "details_panel", None) is not None else 0
        dm_open = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=DETAILS_PANEL_WIDTH,
        )
        dm_cur = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_req,
        )
        return bool(dm_open["overlay"]), int(dm_cur["center_w"])

    def _sync_contextual_toolbar_spacing(self):
        if not hasattr(self, "contextual_bar"):
            return
        _ov, center_w = self._compute_details_env()
        cm = compute_contextual_bar_metrics(center_w)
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

    def _apply_details_settled_state(
        self,
        target_open: bool,
        snap: dict[str, Any],
        is_overlay: bool,
        *,
        relayout_tree: bool = True,
    ):
        panel = getattr(self, "details_panel", None)
        if panel is None:
            return
        ov_sb = getattr(self, "_transition_overlay", None)
        if ov_sb is None or not ov_sb.active:
            self.paned._manual_layout = False
        end_w = DETAILS_PANEL_WIDTH if target_open else 0
        final_snap = snap if (target_open and snap.get("mode", "hidden") != "hidden") else {"mode": "hidden", "sel_sig": ()}
        panel.target_width = end_w
        panel.cur_width = end_w
        panel.overlay_mode = is_overlay
        self.paned.set_details(panel, end_w, relayout=True)
        self.paned.layout_now()
        self.root.update_idletasks()
        try:
            panel._last_canvas_size = (panel.winfo_width(), panel.winfo_height())
        except Exception:
            pass
        panel.set_visual_state(
            snap=final_snap if target_open else snap,
            width=end_w,
            panel_alpha=1.0 if target_open else 0.0,
            content_alpha=1.0 if target_open else 0.0,
            overlay_mode=is_overlay,
            redraw_bg=True,
        )
        if not relayout_tree:
            if not is_overlay:
                self._sync_contextual_toolbar_spacing()
                if hasattr(self, "header_frame"):
                    try:
                        self._update_header_layout(self.header_frame.winfo_width())
                    except Exception:
                        pass
                self._refresh_right_glass(force=False)
                self.root.update_idletasks()
            return
        if hasattr(self, "table_container"):
            tw = self.table_container.winfo_width()
            th = self.table_container.winfo_height()
            if tw >= 50 and th >= 50:
                tpad = self.table_container._calc_pad()
                self.table_container.coords(self.table_container.win_id, tpad, tpad)
                self.table_container.itemconfigure(
                    self.table_container.win_id,
                    width=max(10, tw - (tpad * 2)),
                    height=max(10, th - (tpad * 2)),
                )
        if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
            dims_t = (self.tree.viewport.winfo_width(), self.tree.viewport.winfo_height())
            if dims_t[0] > 1 and dims_t != getattr(self.tree, "_last_resize_dims", None):
                self.tree._last_resize_dims = dims_t
                self.tree._on_resize()
            else:
                self.tree._responsive_fit_columns()
        self._sync_contextual_toolbar_spacing()
        if hasattr(self, "header_frame"):
            try:
                self._update_header_layout(self.header_frame.winfo_width())
            except Exception:
                pass
        self._refresh_right_glass(force=False)
        self.root.update_idletasks()

    def _cancel_details_animations(self, commit: bool = False):
        self._details_slide_gen += 1
        self._details_xfade_gen += 1
        for attr in ("_details_slide_after_id", "_details_xfade_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        if hasattr(self, "paned") and self.paned._hold_right_width_during_slide:
            self.paned._hold_right_width_during_slide = False
            if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                self.tree.set_resizing(False, resume_shimmer=True)
        det_ov = getattr(self, "_details_overlay", None)
        if det_ov is not None and det_ov.active:
            det_ov.hide()
        panel = getattr(self, "details_panel", None)
        if panel is not None:
            panel._animating = False
            if commit:
                is_overlay, _cw = self._compute_details_env()
                if panel.target_width > 0:
                    snap_use = self._details_slide_snap if self._details_slide_snap.get("mode") != "hidden" else panel.get_snapshot()
                    self._apply_details_settled_state(True, snap_use, is_overlay, relayout_tree=True)
                else:
                    self._apply_details_settled_state(False, {"mode": "hidden", "sel_sig": ()}, is_overlay, relayout_tree=True)
                self._refresh_right_glass(force=False)

    def _sync_details_panel(self, valid_tasks: list[Any], allow_animate: bool = True):
        panel = getattr(self, "details_panel", None)
        if panel is None:
            return
        lang = getattr(self, "_active_lang", None) or (self.settings.get_language() if hasattr(self, "settings") else "en")
        cur_snap = build_details_snapshot(self, valid_tasks, lang=lang)
        is_overlay, _center_w = self._compute_details_env()

        if cur_snap["mode"] == "hidden":
            self._details_dismissed = False
            self._details_dismissed_overlay = False
            want_open = False
        else:
            dismissed = bool(
                getattr(self, "_details_dismissed", False)
                or (is_overlay and getattr(self, "_details_dismissed_overlay", False))
            )
            want_open = not dismissed

        instant = (not allow_animate) or is_reduced_motion() or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            instant = True

        if not want_open:
            self._details_last_sel_sig = () if cur_snap["mode"] == "hidden" else cur_snap["sel_sig"]
            if panel.target_width == 0 and panel.cur_width == 0:
                panel._snap = cur_snap
                panel.overlay_mode = is_overlay
                return
            if (
                self._details_slide_after_id is not None
                and panel.target_width == 0
                and not (is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"))
                and not (ov_res is not None and ov_res.active)
            ):
                return
            fade_snap = panel.get_snapshot() if cur_snap["mode"] == "hidden" else cur_snap
            if fade_snap.get("mode", "hidden") == "hidden":
                fade_snap = self._details_slide_snap
            if instant or fade_snap.get("mode", "hidden") == "hidden":
                self._cancel_details_animations(commit=False)
                self._apply_details_settled_state(False, cur_snap, is_overlay, relayout_tree=False)
            else:
                self._animate_details_slide(False, fade_snap, is_overlay=is_overlay)
            return

        # Target wants Details open
        new_sig = cur_snap["sel_sig"]
        was_closed_or_closing = panel.target_width == 0
        self._details_last_sel_sig = new_sig
        if was_closed_or_closing:
            if instant:
                self._cancel_details_animations(commit=False)
                self._apply_details_settled_state(True, cur_snap, is_overlay, relayout_tree=False)
            else:
                self._animate_details_slide(True, cur_snap, is_overlay=is_overlay)
            return

        # Panel is already targeting open
        if self._details_slide_after_id is not None:
            if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
                self._cancel_details_animations(commit=False)
                self._apply_details_settled_state(True, cur_snap, is_overlay, relayout_tree=False)
                return
            if getattr(self, "_details_slide_snap", {}).get("sel_sig") != new_sig:
                self._animate_details_slide(True, cur_snap, is_overlay=is_overlay)
                return
            self._details_slide_snap = cur_snap
            panel._snap = cur_snap
            panel.overlay_mode = is_overlay
            return

        prev_snap = panel.get_snapshot()
        if prev_snap.get("sel_sig") != new_sig:
            if instant:
                self._cancel_details_animations(commit=False)
                panel.target_width = DETAILS_PANEL_WIDTH
                panel.set_visual_state(
                    snap=cur_snap,
                    width=DETAILS_PANEL_WIDTH,
                    panel_alpha=1.0,
                    content_alpha=1.0,
                    overlay_mode=is_overlay,
                    redraw_bg=True,
                )
            else:
                self._crossfade_details(cur_snap, is_overlay=is_overlay)
        else:
            if self._details_xfade_after_id is not None:
                self._details_xfade_target_snap = cur_snap
                if self._details_xfade_swapped:
                    panel.update_live(cur_snap)
            elif cur_snap != prev_snap or is_overlay != panel.overlay_mode:
                if is_overlay != panel.overlay_mode:
                    panel.overlay_mode = is_overlay
                    panel._redraw_bg(force=False)
                panel.update_live(cur_snap)

    def _animate_details_slide(self, target_open: bool, snap: dict[str, Any], is_overlay: bool):
        panel = self.details_panel
        if panel is None:
            return
        self._details_slide_gen += 1
        gen = self._details_slide_gen
        self._details_xfade_gen += 1
        for attr in ("_details_slide_after_id", "_details_xfade_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

        self._details_slide_snap = snap
        start_w = max(0, int(panel.cur_width))
        end_w = DETAILS_PANEL_WIDTH if target_open else 0
        start_pa = max(0.0, min(1.0, float(panel.panel_alpha)))
        start_ca = max(0.0, min(1.0, float(panel.content_alpha)))
        panel.target_width = end_w
        panel._animating = True
        frame_times: list[float] = []

        det_ov = getattr(self, "_details_overlay", None)
        copied_active = bool(panel.copied_feedback_active)
        used_overlay = bool(
            det_ov is not None and det_ov.begin(target_open, snap, is_overlay, copied_active=copied_active)
        )
        is_dock_sync = bool(used_overlay and det_ov._place_mode == "dock_sync")
        slide_ms = 240.0 if (is_dock_sync or not used_overlay) else 225.0
        # Anchor slide clock AFTER one-time overlay snapshot setup so frame 0 never skips the 80ms fade-in delay
        t0 = time.perf_counter()

        def _finish():
            self._details_slide_after_id = None
            panel._animating = False
            if self.paned._hold_right_width_during_slide:
                self.paned._hold_right_width_during_slide = False
                if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                    self.tree.set_resizing(False, resume_shimmer=True)
            if hasattr(self, "tree"):
                self.tree._sliding = False
            final_snap = self._details_slide_snap if target_open else {"mode": "hidden", "sel_sig": ()}
            self._apply_details_settled_state(target_open, final_snap, is_overlay, relayout_tree=(not is_overlay))
            if used_overlay and det_ov is not None and det_ov.active:
                tk.Misc.lift(det_ov.canvas)
                _drain_window_paint(self.root)
                det_ov.hide()
                _drain_window_paint(self.root)

            intervals_ms = [
                (frame_times[idx_f] - frame_times[idx_f - 1]) * 1000.0
                for idx_f in range(1, len(frame_times))
            ]
            if intervals_ms:
                s_iv = sorted(intervals_ms)
                n_iv = len(s_iv)
                mean_ms = sum(s_iv) / n_iv
                median_ms = s_iv[n_iv // 2] if (n_iv % 2 == 1) else 0.5 * (s_iv[n_iv // 2 - 1] + s_iv[n_iv // 2])
                p95_ms = s_iv[min(n_iv - 1, int(round(0.95 * (n_iv - 1))))]
                tot_s = max(0.001, frame_times[-1] - frame_times[0])
                fps = (len(frame_times) - 1) / tot_s
            else:
                mean_ms = median_ms = p95_ms = fps = 0.0
            self._last_details_anim_stats = {
                "target_open": target_open,
                "overlay_mode": bool(is_overlay),
                "bitmap_overlay": bool(used_overlay),
                "dock_sync": is_dock_sync,
                "frames": len(frame_times),
                "duration_ms": (time.perf_counter() - t0) * 1000.0,
                "fps": fps,
                "mean_frame_ms": mean_ms,
                "median_frame_ms": median_ms,
                "p95_frame_ms": p95_ms,
                "hold_table": False,
            }

        if used_overlay and start_w > 0:
            init_pa = 1.0 if is_dock_sync else start_pa
            det_ov.render_slide(start_w, init_pa, start_ca)
            tk.Misc.lift(det_ov.canvas)
            _drain_window_paint(self.root)

        if used_overlay:
            panel._snap = self._details_slide_snap
            panel.cur_width = start_w
            panel.panel_alpha = (1.0 if is_dock_sync else start_pa) if target_open else start_pa
            panel.content_alpha = 0.0 if (target_open and start_ca <= 0.0) else start_ca
            panel.overlay_mode = is_overlay

        def _step():
            if gen != self._details_slide_gen or not self.root.winfo_exists() or not panel.winfo_exists():
                if det_ov is not None and det_ov.active:
                    det_ov.hide()
                return
            now = time.perf_counter()
            frame_times.append(now)
            elapsed_ms = (now - t0) * 1000.0
            p = min(1.0, elapsed_ms / slide_ms)
            ease = 0.5 * (1.0 - math.cos(math.pi * p))
            cur_w = max(0, min(DETAILS_PANEL_WIDTH, int(round(start_w + (end_w - start_w) * ease))))

            if target_open:
                pa = 1.0 if is_dock_sync else min(1.0, start_pa + (1.0 - start_pa) * min(1.0, ease * 1.45))
                if elapsed_ms <= 80.0:
                    ca = max(0.0, start_ca * (1.0 - (elapsed_ms / 80.0))) if start_ca > 0 else 0.0
                else:
                    rc = min(1.0, (elapsed_ms - 80.0) / max(1.0, slide_ms - 80.0))
                    ca = 0.5 * (1.0 - math.cos(math.pi * rc))
            else:
                pa = 1.0 if is_dock_sync else max(0.0, start_pa * (1.0 - ease))
                ca = max(0.0, start_ca * max(0.0, 1.0 - (p * 0.85)))

            panel._snap = self._details_slide_snap
            panel.cur_width = cur_w
            panel.panel_alpha = pa
            panel.content_alpha = ca
            panel.overlay_mode = is_overlay

            if not used_overlay:
                self.paned.set_details(panel, cur_w, relayout=True)
                self._sync_contextual_toolbar_spacing()
                _drain_window_paint(self.root)
                if p >= 1.0:
                    _finish()
                else:
                    self._details_slide_after_id = self.root.after(1, _step)
                return

            if p >= 1.0:
                det_ov.render_slide(end_w, 1.0 if target_open else 0.0, 1.0 if target_open else 0.0)
                _drain_window_paint(self.root)
                _finish()
                return

            det_ov.render_slide(cur_w, pa, ca)
            _drain_window_paint(self.root)
            if len(frame_times) >= 2:
                det_ov.step_prebuild(self._details_slide_snap)
            if is_dock_sync:
                delay_ms = 1
            else:
                work_ms = (time.perf_counter() - now) * 1000.0
                rem_ms = max(1.0, slide_ms - (time.perf_counter() - t0) * 1000.0)
                delay_ms = max(1, min(8, int(round(min(11.5 - work_ms, rem_ms)))))
            self._details_slide_after_id = self.root.after(delay_ms, _step)

        self._details_slide_t0 = t0
        if used_overlay:
            self._details_slide_after_id = self.root.after(0, _step)
        else:
            _step()

    def _crossfade_details(self, target_snap: dict[str, Any], is_overlay: bool):
        panel = self.details_panel
        if panel is None:
            return
        self._details_slide_gen += 1
        self._details_xfade_gen += 1
        gen = self._details_xfade_gen
        for attr in ("_details_slide_after_id", "_details_xfade_after_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        det_ov = getattr(self, "_details_overlay", None)
        if det_ov is not None and det_ov.active:
            det_ov.hide()

        self._details_xfade_target_snap = target_snap
        self._details_xfade_swapped = False
        duration_ms = 120.0
        half_ms = duration_ms * 0.5
        t0 = time.perf_counter()

        if is_overlay != panel.overlay_mode:
            panel.overlay_mode = is_overlay
            panel._redraw_bg(force=False)

        def _step():
            if gen != self._details_xfade_gen or not self.root.winfo_exists() or not panel.winfo_exists():
                return
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            if elapsed_ms < half_ms:
                p = min(1.0, elapsed_ms / half_ms)
                ca = max(0.12, 1.0 - 0.88 * p)
                panel.content_alpha = ca
                panel._redraw_fg()
            else:
                if not self._details_xfade_swapped:
                    self._details_xfade_swapped = True
                    panel._snap = self._details_xfade_target_snap
                p = min(1.0, (elapsed_ms - half_ms) / max(1.0, half_ms))
                ease = 1.0 - (1.0 - p) ** 2
                ca = 0.12 + 0.88 * ease
                panel.content_alpha = ca
                panel._redraw_fg()
            _drain_window_paint(self.root)
            if elapsed_ms >= duration_ms:
                self._details_xfade_after_id = None
                panel.content_alpha = 1.0
                panel._snap = self._details_xfade_target_snap
                panel._redraw_fg()
                _drain_window_paint(self.root)
            else:
                self._details_slide_after_id = None
                self._details_xfade_after_id = self.root.after(1, _step)

        _step()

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

    def pause_task_by_id(self, task_id: str):
        removed_from_waiting = False
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                return
            # Defer/ignore pause once final atomic verification or ffmpeg merge is in flight
            if self._task_phases.get(task_id) == "merging":
                merge_raw = "Finishing merge, cannot pause now"
                task.resume_notice = merge_raw
                dlg_m = self.progress_dialogs.get(task_id)
                self._persist_queue(force=False)
                self._post_to_main(lambda m=merge_raw: self._show_resume_notice(m))
                if dlg_m is not None:
                    self._post_to_main(
                        lambda d=dlg_m, m=merge_raw: d.set_notice(self._translate_resume_notice(m), raw_message=m)
                    )
                self._notify_task_state_changed()
                return
            if task_id in self._waiting_slot_queue:
                self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
                removed_from_waiting = True
            if task.status in (TaskStatus.DOWNLOADING, TaskStatus.PAUSED, TaskStatus.QUEUED):
                task.status = TaskStatus.PAUSED
            ev = self.stop_events.get(task_id)
            if ev is not None:
                ev.set()
            th = self.active_threads.get(task_id)
            self.task_speeds[task_id] = 0.0

        self._wait_worker_stop(th, timeout_s=0.4, task_id=task_id)
        slot_freed_now = False
        if not self._is_worker_io_active(th, task_id):
            with self._task_ctrl_lock:
                slot_freed_now = self._release_slot_locked(task_id)
            if th is not None and getattr(task, "is_stream", False):
                import gc
                gc.collect()

        if task_id in self.progress_dialogs:
            try:
                dlg = self.progress_dialogs[task_id]
                dlg.set_paused()
            except Exception:
                pass
        self._persist_queue(force=True)
        if slot_freed_now or removed_from_waiting:
            self._advance_slot_scheduler()
            self._sync_batch_waiting_notice()
        self._notify_task_state_changed()

    def _is_worker_io_active(self, th: Optional[threading.Thread], task_id: Optional[str] = None) -> bool:
        if th is None or th is threading.current_thread() or not th.is_alive():
            return False
        if task_id is not None:
            with self._task_ctrl_lock:
                return self.active_threads.get(task_id) is th
        return True

    def _wait_worker_stop(
        self,
        th: Optional[threading.Thread],
        timeout_s: float = 0.45,
        task_id: Optional[str] = None,
    ) -> None:
        if not self._is_worker_io_active(th, task_id):
            return
        if threading.current_thread() is not threading.main_thread():
            deadline_bg = time.monotonic() + max(0.02, float(timeout_s))
            while self._is_worker_io_active(th, task_id) and time.monotonic() < deadline_bg:
                rem_bg = max(0.005, min(0.02, deadline_bg - time.monotonic()))
                try:
                    th.join(timeout=rem_bg)
                except Exception:
                    break
            return
        deadline = time.monotonic() + max(0.02, float(timeout_s))
        while self._is_worker_io_active(th, task_id) and time.monotonic() < deadline:
            rem = max(0.005, min(0.015, deadline - time.monotonic()))
            try:
                th.join(timeout=rem)
            except Exception:
                break
            if not self._is_worker_io_active(th, task_id):
                break
            try:
                self._drain_main_callbacks()
                if self.root.winfo_exists():
                    self.root.update_idletasks()
            except Exception:
                break

    def _emit_still_stopping_notice(self, task: DownloadTask, dlg: Optional[DownloadProgressDialog] = None):
        busy_raw = "Still stopping, try again"
        task.resume_notice = busy_raw
        self._persist_queue(force=False)
        self._post_to_main(lambda m=busy_raw: self._show_resume_notice(m))
        if dlg is not None:
            self._post_to_main(
                lambda d=dlg, m=busy_raw: d.set_notice(self._translate_resume_notice(m), raw_message=m)
            )
        self._notify_task_state_changed()

    def resume_task_by_id(
        self,
        task_id: str,
        *,
        _pre_reserved_token: Optional[int] = None,
        _force_single: bool = True,
    ) -> bool:
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                self._notify_task_state_changed()
                return False
            # Idempotent guard against duplicate rapid Resume clicks while worker is running
            if task.status == TaskStatus.DOWNLOADING and _pre_reserved_token is None:
                cur_th = self.active_threads.get(task_id)
                cur_ev = self.stop_events.get(task_id)
                if cur_th is not None and cur_th.is_alive() and (cur_ev is None or not cur_ev.is_set()):
                    return False
            if _pre_reserved_token is None and task.status not in (
                TaskStatus.PAUSED,
                TaskStatus.FAILED,
                TaskStatus.QUEUED,
                TaskStatus.CANCELLED,
            ):
                self._notify_task_state_changed()
                return False
            prev_th = self.active_threads.get(task_id)
            prev_ev = self.stop_events.get(task_id)
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                if prev_ev is not None:
                    prev_ev.set()

        wait_stop_s = (
            min(8.5, float(getattr(self, "_stream_frag_drain_timeout_s", 8.0)) + 0.5)
            if self._task_phases.get(task_id) == "draining"
            else 1.15
        )
        self._wait_worker_stop(prev_th, timeout_s=wait_stop_s, task_id=task_id)

        queued_for_slot = False
        slot_tok = _pre_reserved_token
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task or (
                _pre_reserved_token is None
                and task.status not in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.QUEUED, TaskStatus.CANCELLED)
            ):
                if slot_tok is not None:
                    self._release_slot_locked(task_id, slot_tok)
                self._notify_task_state_changed()
                return False
            dlg = self.progress_dialogs.get(task_id)
            prev_th = self.active_threads.get(task_id)
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                if slot_tok is not None:
                    self._release_slot_locked(task_id, slot_tok)
                self._emit_still_stopping_notice(task, dlg)
                return False

            if slot_tok is None:
                cap = self.get_max_simultaneous_downloads()
                if not _force_single and len(self._reserved_slots) >= cap and task_id not in self._reserved_slots:
                    task.status = TaskStatus.QUEUED
                    task.error = None
                    if task_id not in self._waiting_slot_queue:
                        self._waiting_slot_queue.append(task_id)
                    if self._batch_total_count <= 0:
                        self._batch_started_count = len(self._reserved_slots)
                    self._batch_total_count = self._batch_started_count + len(self._waiting_slot_queue)
                    queued_for_slot = True
                else:
                    slot_tok = self._alloc_slot_locked(task_id)

            if not queued_for_slot:
                if task_id in self._waiting_slot_queue:
                    self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
                task.error = None
                # Preserve task.resume_notice (UI display Last event) & task.engine_resume_reason (engine state)
                # instead of wiping resume_notice before worker() reads prior state.
                if dlg:
                    try:
                        dlg.set_status_state("receiving")
                    except Exception:
                        pass
                saved_ranges = getattr(task, "part_ranges", None)
                if isinstance(saved_ranges, list) and len(saved_ranges) > 0:
                    conns = len(saved_ranges)
                elif getattr(task, "num_parts", 0) > 0 and (
                    getattr(task, "parts_dir", None) or getattr(task, "_needs_initial_probe_explicit", False)
                ):
                    conns = int(task.num_parts)
                else:
                    conns = settings.get_max_connections()

        if queued_for_slot:
            if dlg:
                try:
                    dlg.set_queued(tr("tip_waiting_for_slot"))
                except Exception:
                    pass
            self._persist_queue(force=True)
            self._sync_batch_waiting_notice()
            self._notify_task_state_changed()
            return True

        res_ok = self._run_task_thread(task_id, parts=conns, progress_dlg=dlg, _pre_reserved_token=slot_tok)
        return res_ok is not False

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

    def cancel_task_from_progress_dialog(self, task_id: str) -> bool:
        """Cancels an active/incomplete download from its progress dialog, respecting `confirm_on_delete`.

        Returns True if the dialog should close (cancelled or already completed), False if user declined confirmation.
        """
        task = self.queue.get_task(task_id)
        if task is None or task.status == TaskStatus.COMPLETED:
            return True
        if self.settings.get_confirm_on_delete():
            fname = os.path.basename(task.output_path) or task.url or task_id
            dlg = self.progress_dialogs.get(task_id)
            parent_win = self.root
            if dlg is not None:
                try:
                    if dlg.top.winfo_exists():
                        parent_win = dlg.top
                except Exception:
                    parent_win = self.root
            self._blocking_modal_depth += 1
            try:
                confirmed = messagebox.askyesno(
                    tr("confirm_cancel_download_title"),
                    tr("confirm_cancel_download_msg", name=fname),
                    parent=parent_win,
                )
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not confirmed:
                return False
        self.delete_task_by_id(task_id)
        self._sync_contextual_toolbar()
        return True

    def delete_task_by_id(self, task_id: str):
        removed_waiting = False
        with self._task_ctrl_lock:
            if task_id in self._waiting_slot_queue:
                self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
                removed_waiting = True
            task = self.queue.get_task(task_id)
            was_incomplete = task is not None and task.status != TaskStatus.COMPLETED
            self._task_gen[task_id] = self._task_gen.get(task_id, 0) + 1
            self._task_phases.pop(task_id, None)
            if task:
                task.status = TaskStatus.CANCELLED
            ev = self.stop_events.get(task_id)
            if ev is not None:
                ev.set()
            th = self.active_threads.get(task_id)

        self._wait_worker_stop(th, timeout_s=2.0, task_id=task_id)
        with self._task_ctrl_lock:
            freed_slot = self._release_slot_locked(task_id)

        self.queue.delete_task(task_id)
        self._cleanup_task_tracking(task_id)
        self._complete_queue = [it for it in self._complete_queue if it.get("task_id") != task_id]
        if getattr(self, "_complete_dialog", None) is not None:
            try:
                self._complete_dialog.remove_task(task_id)
            except Exception:
                pass
        if self.tree.exists(task_id):
            self.tree.delete(task_id)
        if task and task.output_path:
            abs_out = os.path.abspath(task.output_path)
            out_dir = os.path.dirname(abs_out)
            target_base = os.path.splitext(os.path.basename(abs_out))[0]
            try:
                from jpd_core.engine import _fs_path as _eng_fs_path

                # Remove task-specific part directory (.jpd_<task_id>) and merge/move temp files (long-path safe)
                candidate_dirs = set()
                if getattr(task, "parts_dir", None):
                    candidate_dirs.add(task.parts_dir)
                candidate_dirs.add(self.engine.part_dir_for_task(abs_out, task_id))
                if hasattr(self.settings, "get_temp_dir"):
                    cur_td = self.settings.get_temp_dir()
                    if cur_td:
                        candidate_dirs.add(
                            self.engine.part_dir_for_task(abs_out, task_id, temp_dir=cur_td)
                        )
                for pdir in candidate_dirs:
                    if pdir and os.path.exists(_eng_fs_path(pdir)):
                        shutil.rmtree(_eng_fs_path(pdir), ignore_errors=True)

                for tmp_suffix in (".merging.tmp", ".moving.tmp"):
                    tmp_f = os.path.join(out_dir, f".{os.path.basename(abs_out)}.{task_id}{tmp_suffix}")
                    if os.path.isfile(_eng_fs_path(tmp_f)):
                        os.remove(_eng_fs_path(tmp_f))

                # Clean partial output file on Cancel/Remove if task had not completed (never clobber another completed task's output)
                if was_incomplete and os.path.isfile(_eng_fs_path(abs_out)):
                    abs_norm = os.path.normcase(abs_out)
                    shared_completed = any(
                        other.status == TaskStatus.COMPLETED
                        and other.output_path
                        and os.path.normcase(os.path.abspath(other.output_path)) == abs_norm
                        for other in self.queue.list_tasks()
                    )
                    if not shared_completed:
                        os.remove(_eng_fs_path(abs_out))

                if os.path.isdir(out_dir):
                    for f in os.listdir(out_dir):
                        if f.startswith(f"{target_base}.") and (
                            ".part" in f
                            or f.endswith(".ytdl")
                            or "-Frag" in f
                            or (was_incomplete and f.startswith(f"{target_base}.f"))
                        ):
                            p = os.path.join(out_dir, f)
                            if os.path.exists(p):
                                os.remove(p)
            except Exception:
                pass
        self._persist_queue(force=True)
        if freed_slot or removed_waiting:
            self._advance_slot_scheduler()
            self._sync_batch_waiting_notice()
        try:
            if self.root.state() == "withdrawn":
                self.root.after(300, self._trim_memory_if_idle)
        except Exception:
            pass
        self._notify_task_state_changed()

    def _apply_probe_info_to_task(self, task_id: str, info: Optional[dict]) -> None:
        """Transfers complete non-lossy probe metadata onto DownloadTask (tri-state accept_ranges, validators, final_url)."""
        if not info or not isinstance(info, dict):
            return
        task = self.queue.get_task(task_id)
        if not task:
            return
        patch: dict[str, Any] = {}
        cl = int(info.get("content_length", 0) or 0)
        if cl > 0:
            patch["total_bytes"] = cl
        ar = info.get("accept_ranges")
        if ar is True or ar is False or ar is None:
            patch["resume_supported"] = ar
        if info.get("etag") is not None:
            patch["etag"] = info.get("etag")
        if info.get("last_modified") is not None:
            patch["last_modified"] = info.get("last_modified")
        if info.get("final_url"):
            patch["final_url"] = info.get("final_url")
        if info.get("content_encoding") is not None:
            patch["content_encoding"] = info.get("content_encoding") or ""
        if info.get("transfer_encoding") is not None:
            patch["transfer_encoding"] = info.get("transfer_encoding") or ""
        if info.get("probe_reason") is not None:
            patch["probe_reason"] = info.get("probe_reason")
        if isinstance(info.get("probed_at"), (int, float)):
            patch["probed_at"] = float(info["probed_at"])
        if patch:
            self.queue.update_task_metadata(task_id, **patch)
            if "resume_supported" in patch:
                pd = self.progress_dialogs.get(task_id)
                if pd is not None:
                    rs_val = patch["resume_supported"]
                    self._post_to_main(lambda d=pd, v=rs_val: d.set_resume_supported(v))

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
        is_yt = any(d in url for d in ["youtube.com", "youtu.be"])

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

    def start_download(self, url: str, folder: str, parts: Optional[int] = None):
        clean_url = validate_download_url(url)
        fname = sanitize_client_filename("", url=clean_url, default_stem="downloaded_file.bin")
        out_path = resolve_safe_output_path(folder, fname)

        active_parts = parts or settings.get_max_connections()
        task_id = self.queue.add_task(url=clean_url, output_path=out_path)
        task = self.queue.get_task(task_id)
        if task:
            task.status = TaskStatus.QUEUED
            task.num_parts = int(active_parts)
            task._needs_initial_probe_explicit = True  # type: ignore[attr-defined]
        self._persist_queue(force=True)
        self._dispatch_tasks_via_scheduler([task_id], force_single=False)
        return task_id

    def _run_task_thread(
        self,
        task_id: str,
        parts: Optional[int] = None,
        progress_dlg: Optional[DownloadProgressDialog] = None,
        *,
        _pre_reserved_token: Optional[int] = None,
    ) -> bool:
        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                return False
            prev_th_chk = self.active_threads.get(task_id)
            prev_ev_chk = self.stop_events.get(task_id)
            if prev_th_chk is not None and prev_th_chk is not threading.current_thread() and prev_th_chk.is_alive():
                if prev_ev_chk is not None:
                    prev_ev_chk.set()

        wait_prev_s = (
            min(8.5, float(getattr(self, "_stream_frag_drain_timeout_s", 8.0)) + 0.5)
            if self._task_phases.get(task_id) == "draining"
            else 1.15
        )
        self._wait_worker_stop(prev_th_chk, timeout_s=wait_prev_s, task_id=task_id)

        with self._task_ctrl_lock:
            task = self.queue.get_task(task_id)
            if not task:
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                return False
            prev_th = self.active_threads.get(task_id)
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                if _pre_reserved_token is not None:
                    self._release_slot_locked(task_id, _pre_reserved_token)
                self._emit_still_stopping_notice(task, progress_dlg or self.progress_dialogs.get(task_id))
                return False

            my_slot_token = _pre_reserved_token if _pre_reserved_token is not None else self._alloc_slot_locked(task_id)
            active_parts = parts or settings.get_max_connections()
            my_gen = self._task_gen.get(task_id, 0) + 1
            self._task_gen[task_id] = my_gen
            prev_ev = self.stop_events.get(task_id)
            if prev_ev is not None:
                prev_ev.set()

            is_resuming_prior = bool(
                (task.bytes_downloaded or 0) > 0
                or getattr(task, "part_ranges", None)
                or getattr(task, "parts_dir", None)
            )
            task.status = TaskStatus.DOWNLOADING
            stop_event = threading.Event()
            self.stop_events[task_id] = stop_event
            self._task_phases[task_id] = "downloading"
            self.last_bytes[task_id] = int(task.bytes_downloaded or 0)
            self.last_time[task_id] = time.time()

        self._persist_queue(force=True)
        self._notify_task_state_changed()

        class DownloadAborted(Exception):
            pass

        progress_lock = threading.Lock()

        def _live_dlg() -> Optional[DownloadProgressDialog]:
            cur = self.progress_dialogs.get(task_id)
            if cur is not None:
                if getattr(cur, "_closed", False):
                    return None
                return cur
            if progress_dlg is not None and not getattr(progress_dlg, "_closed", False):
                return progress_dlg
            return None

        if progress_dlg:
            def _on_speed_limit(bps: int):
                task.speed_limit_bps = bps
            progress_dlg.on_speed_limit_change = _on_speed_limit

        def _is_stale() -> bool:
            return self._task_gen.get(task_id) != my_gen or getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False)

        def update_ui_progress():
            now = time.time()
            prev_b = self.last_bytes.get(task_id, int(task.bytes_downloaded or 0))
            prev_t = self.last_time.get(task_id, now)
            dt = now - prev_t
            if dt >= 0.18:
                speed = max(0.0, (task.bytes_downloaded - prev_b) / dt) if dt > 0 else 0.0
                self.task_speeds[task_id] = speed
                self.last_bytes[task_id] = task.bytes_downloaded
                self.last_time[task_id] = now
                cur_dlg = _live_dlg()
                if cur_dlg is not None:
                    part_snap = getattr(task, "latest_part_progress", None)
                    self._queue_progress_snapshot(task_id, cur_dlg, task.bytes_downloaded, task.total_bytes, speed, part_snap)

        def progress_cb(chunk_len: int):
            if _is_stale():
                return
            with progress_lock:
                if chunk_len < 0:
                    task.bytes_downloaded = 0
                    self.last_bytes[task_id] = 0
                else:
                    task.bytes_downloaded += chunk_len
                update_ui_progress()
            self._persist_queue(force=False)

        def part_cb(parts_data: list[dict]):
            if _is_stale():
                return
            with progress_lock:
                task.latest_part_progress = [dict(x) for x in parts_data]
            update_ui_progress()

        def metadata_cb(meta: dict):
            if _is_stale():
                return
            with progress_lock:
                self.queue.update_task_metadata(task_id, **meta)
                if "bytes_downloaded" in meta:
                    self.last_bytes[task_id] = int(meta["bytes_downloaded"] or 0)
            if "resume_supported" in meta:
                rs = meta.get("resume_supported")
                cur_dlg = _live_dlg()
                if cur_dlg is not None:
                    self._post_to_main(lambda v=rs: (d := _live_dlg()) and d.set_resume_supported(v))
            self._persist_queue(force=False)

        def _record_notice_state(raw_msg: str) -> None:
            task.resume_notice = raw_msg
            low_m = (raw_msg or "").lower()
            if low_m.startswith("resumed from "):
                task.engine_resume_reason = None
            elif any(k in low_m for k in ("does not support resume", "ignores range", "content-encoding", "single connection mode")):
                task.engine_resume_reason = raw_msg

        def _dispatch_notice_ui(raw_msg: str) -> None:
            def _apply_notice_ui(m=raw_msg):
                if _is_stale():
                    return
                self._show_resume_notice(m)
                d = _live_dlg()
                if d is not None:
                    try:
                        d.set_notice(self._translate_resume_notice(m), raw_message=m)
                    except Exception:
                        pass
                self._notify_task_state_changed()

            self._post_to_main(_apply_notice_ui)

        def notice_cb(raw_msg: str):
            if _is_stale():
                return
            _record_notice_state(raw_msg)
            self._persist_queue(force=False)
            _dispatch_notice_ui(raw_msg)

        slot_advance_enqueued = False

        def _free_my_slot(set_status: Optional[TaskStatus] = None, *, wake: bool = False) -> None:
            nonlocal slot_advance_enqueued
            freed_slot = False
            with self._task_ctrl_lock:
                if set_status is not None and not _is_stale():
                    task.status = set_status
                if my_slot_token is not None and self._reserved_slots.get(task_id) == my_slot_token:
                    self._reserved_slots.pop(task_id, None)
                    freed_slot = True
            if freed_slot and not slot_advance_enqueued and not (
                getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False)
            ):
                slot_advance_enqueued = True
                self._enqueue_main_callback(self._advance_slot_scheduler)
                if wake:
                    self._wake_main_callbacks()

        def _release_active_worker() -> None:
            with self._task_ctrl_lock:
                if self.active_threads.get(task_id) is threading.current_thread():
                    self.active_threads.pop(task_id, None)
            _free_my_slot(wake=True)
            if slot_advance_enqueued and not (
                getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False)
            ):
                self._wake_main_callbacks()

        def phase_cb(phase: str):
            if _is_stale():
                return
            with self._task_ctrl_lock:
                if self._task_gen.get(task_id) == my_gen:
                    self._task_phases[task_id] = phase

        def _connection_preset_params() -> tuple[tuple[float, float], int, float]:
            return self._get_connection_preset()

        def worker():
            if prev_th is not None and prev_th is not threading.current_thread() and prev_th.is_alive():
                return
            if _is_stale() or stop_event.is_set() or task.status != TaskStatus.DOWNLOADING:
                return

            referer = self.task_referers.get(task_id, "")
            stream_url = task.url
            if "googlevideo.com" in task.url and "youtube.com" in referer:
                stream_url = referer
            elif ("tiktokcdn.com" in task.url or "byteoversea.com" in task.url or "ibytedtos.com" in task.url) and "tiktok.com" in referer:
                stream_url = referer
            elif "tiktok.com" in stream_url and "/video/" not in stream_url and "/video/" in referer:
                stream_url = referer

            url_low = stream_url.lower().split("?")[0]
            is_hls_playlist = url_low.endswith(".m3u8")
            is_stream_site = bool(
                getattr(task, "is_stream", False)
                or is_hls_playlist
                or any(d in stream_url for d in ["youtube.com", "youtu.be", "vimeo.com", "tiktok.com"])
                or any(d in referer for d in ["tiktok.com", "instagram.com"])
            )
            if is_stream_site:
                task.is_stream = True
                if not is_resuming_prior and task.resume_supported is None:
                    task.resume_supported = True
                prev_stream_bytes = int(task.bytes_downloaded or 0)
                resumed_notice_emitted = False
                drain_timeout_s = float(getattr(self, "_stream_frag_drain_timeout_s", 8.0))
                frag_session = None
                try:
                    import gc
                    import yt_dlp
                    from jpd_core.engine import _format_resume_pct
                    from jpd_core.stream_fragment import (
                        HONEST_FRAGMENT_RESTART_NOTICE,
                        UNRELIABLE_FRAGMENT_REASON,
                        YTDLP_FALLBACK_SEQUENTIAL_NOTICE,
                        StreamFragSession,
                        inspect_and_prepare_stream_resume,
                        resolve_fragment_concurrency,
                        stream_fragment_session,
                    )

                    raw_out_abs = os.path.abspath(task.output_path)
                    out_dir = os.path.dirname(raw_out_abs)
                    os.makedirs(out_dir, exist_ok=True)
                    trusted_stream_dir = verify_directory_not_reparse(out_dir)
                    raw_out_name = os.path.basename(raw_out_abs)
                    clean_stream_name = sanitize_client_filename(
                        raw_out_name,
                        url=stream_url,
                        category="Video",
                        default_stem="video",
                    )
                    out_abs = resolve_safe_output_path(out_dir, clean_stream_name)
                    task.output_path = out_abs
                    out_stem = os.path.splitext(os.path.basename(out_abs))[0] or "video"
                    safe_stem = out_stem.replace("%", "%%")

                    frag_concurrency, frag_fallback_reason = resolve_fragment_concurrency(desired=4)
                    if frag_fallback_reason and not is_resuming_prior:
                        notice_cb(YTDLP_FALLBACK_SEQUENTIAL_NOTICE)

                    def _cleanup_stream_parts(*, keep_completed_tracks: bool = False):
                        if os.path.isdir(out_dir):
                            for stale_f in os.listdir(out_dir):
                                if stale_f.startswith(f"{out_stem}.") and (
                                    ".part" in stale_f
                                    or stale_f.endswith(".ytdl")
                                    or "-Frag" in stale_f
                                    or (not keep_completed_tracks and stale_f.startswith(f"{out_stem}.f"))
                                ):
                                    try:
                                        os.remove(os.path.join(out_dir, stale_f))
                                    except Exception:
                                        pass

                    completed_tracks: dict[str, int] = {}
                    honest_track_restart = False
                    if is_resuming_prior:
                        prior_unreliable = getattr(task, "engine_resume_reason", None) == UNRELIABLE_FRAGMENT_REASON
                        completed_tracks, honest_track_restart, unreliable_reason = inspect_and_prepare_stream_resume(
                            out_dir,
                            out_stem,
                            force_unreliable=prior_unreliable,
                        )
                        task.engine_resume_reason = None
                        if honest_track_restart:
                            prev_stream_bytes = sum(completed_tracks.values())
                            task.bytes_downloaded = prev_stream_bytes
                            resumed_notice_emitted = True
                            logger.warning(
                                "Stream HD %s fragmented track unreliable (%s); keeping %d completed track(s) (%d B) and restarting incomplete track",
                                task_id,
                                unreliable_reason,
                                len(completed_tracks),
                                prev_stream_bytes,
                            )
                            notice_cb(HONEST_FRAGMENT_RESTART_NOTICE)
                            cur_dlg = _live_dlg()
                            if cur_dlg is not None:
                                pb_r = prev_stream_bytes
                                tb_r = int(task.total_bytes or 0)
                                self._post_to_main(lambda b=pb_r, t=tb_r: (dl := _live_dlg()) and dl.update_progress(b, t, 0.0))
                        else:
                            part_disk_bytes = 0
                            if os.path.isdir(out_dir):
                                for pf in os.listdir(out_dir):
                                    if pf.startswith(f"{out_stem}.") and pf.endswith(".part") and "-Frag" not in pf:
                                        pfull = os.path.join(out_dir, pf)
                                        if os.path.isfile(pfull):
                                            try:
                                                part_disk_bytes += os.path.getsize(pfull)
                                            except OSError:
                                                pass
                            on_disk_total_partial = sum(completed_tracks.values()) + part_disk_bytes
                            if on_disk_total_partial > 0:
                                prev_stream_bytes = on_disk_total_partial
                                task.bytes_downloaded = max(int(task.bytes_downloaded or 0), on_disk_total_partial)
                            elif completed_tracks:
                                prev_stream_bytes = max(prev_stream_bytes, sum(completed_tracks.values()))

                    def _on_drained_fragment_bytes(exact_track_bytes: int):
                        total_drained = sum(completed_tracks.values()) + int(exact_track_bytes)
                        task.bytes_downloaded = max(int(task.bytes_downloaded or 0), total_drained)
                        if task.total_bytes and task.bytes_downloaded > task.total_bytes:
                            task.total_bytes = task.bytes_downloaded

                    frag_session = StreamFragSession(
                        stop_event=stop_event,
                        is_cancelled_fn=lambda: _is_stale() or task.status == TaskStatus.CANCELLED,
                        drain_timeout_s=drain_timeout_s,
                        abort_exc_cls=DownloadAborted,
                        on_draining_start=lambda: phase_cb("draining"),
                        on_drained_bytes=_on_drained_fragment_bytes,
                    )

                    stream_track_labels: dict[str, str] = {}
                    last_stream_ui_t = 0.0

                    def _infer_stream_track_name(fn: str, d_info: Optional[dict], idx: int) -> str:
                        if fn and fn in stream_track_labels:
                            return stream_track_labels[fn]
                        info_d = d_info if isinstance(d_info, dict) else {}
                        vc = str(info_d.get("vcodec") or "").lower()
                        ac = str(info_d.get("acodec") or "").lower()
                        low_fn = os.path.basename(fn).lower() if fn else ""
                        if (vc and vc != "none" and (not ac or ac == "none")) or ".f13" in low_fn or "video" in low_fn:
                            lbl = tr("prog_track_video")
                        elif (ac and ac != "none" and (not vc or vc == "none")) or low_fn.endswith((".m4a", ".webm", ".aac", ".opus")) or "audio" in low_fn:
                            lbl = tr("prog_track_audio")
                        elif idx == 1:
                            lbl = tr("prog_track_video")
                        elif idx == 2:
                            lbl = tr("prog_track_audio")
                        else:
                            lbl = tr("prog_track_stream", idx=idx)
                        if fn:
                            stream_track_labels[fn] = lbl
                        return lbl

                    def _build_stream_track_rows(
                        cur_fn_arg: str,
                        cur_dl_arg: int,
                        cur_tot_arg: int,
                        cur_status: str,
                        info_d: Optional[dict],
                    ) -> list[dict]:
                        rows_out: list[dict] = []
                        seen: set[str] = set()
                        idx_c = 1
                        for fn_k, sz_k in completed_tracks.items():
                            seen.add(fn_k)
                            rows_out.append({
                                "id": idx_c,
                                "name": _infer_stream_track_name(fn_k, None, idx_c),
                                "downloaded": int(sz_k),
                                "total": int(sz_k),
                                "status": "done",
                            })
                            idx_c += 1
                        if cur_fn_arg and cur_fn_arg not in seen:
                            rows_out.append({
                                "id": idx_c,
                                "name": _infer_stream_track_name(cur_fn_arg, info_d, idx_c),
                                "downloaded": int(cur_dl_arg),
                                "total": int(cur_tot_arg),
                                "status": cur_status,
                            })
                        elif not rows_out:
                            rows_out.append({
                                "id": 1,
                                "name": _infer_stream_track_name(cur_fn_arg, info_d, 1),
                                "downloaded": int(cur_dl_arg),
                                "total": int(cur_tot_arg),
                                "status": cur_status,
                            })
                        return rows_out

                    def ydl_hook(d):
                        nonlocal resumed_notice_emitted, last_stream_ui_t
                        if frag_session.should_abort_in_hook(is_paused_status=(task.status == TaskStatus.PAUSED)):
                            raise DownloadAborted("Download stopped by user")
                        if stop_event.is_set() or task.status == TaskStatus.PAUSED:
                            return

                        cur_fn = os.path.abspath(d.get("filename") or "") if d.get("filename") else ""
                        done_other_bytes = sum(sz for fn, sz in completed_tracks.items() if fn != cur_fn)
                        info_d = d.get("info_dict") if isinstance(d.get("info_dict"), dict) else None

                        if d.get("status") == "downloading":
                            cur_total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
                            cur_dl = int(d.get("downloaded_bytes") or 0)
                            combined_dl = done_other_bytes + cur_dl
                            combined_tot = (done_other_bytes + cur_total) if cur_total > 0 else int(task.total_bytes or 0)

                            if is_resuming_prior and not resumed_notice_emitted:
                                resumed_notice_emitted = True
                                task.resume_supported = True
                                tot_hint = max(combined_tot, int(task.total_bytes or 0))
                                if prev_stream_bytes > 0 and tot_hint > prev_stream_bytes:
                                    pct_s = _format_resume_pct(prev_stream_bytes, tot_hint)
                                    logger.info("Resuming Stream HD %s from %s/%s (%s%%)", task_id, prev_stream_bytes, tot_hint, pct_s)
                                    notice_cb(f"Resumed from {pct_s}%")
                                elif prev_stream_bytes > 0:
                                    logger.info("Resuming Stream HD %s from %s bytes", task_id, prev_stream_bytes)
                                    notice_cb("Resumed from partial stream")

                            if (
                                is_resuming_prior
                                and not honest_track_restart
                                and d.get("fragment_index")
                                and not completed_tracks
                                and cur_dl < prev_stream_bytes
                            ):
                                candidate_dl = min(max(combined_tot, prev_stream_bytes + cur_dl), prev_stream_bytes + cur_dl)
                            else:
                                candidate_dl = combined_dl
                            floor_b = max(int(task.bytes_downloaded or 0), prev_stream_bytes if is_resuming_prior else 0)
                            task.bytes_downloaded = max(floor_b, int(candidate_dl))
                            if combined_tot > 0:
                                task.total_bytes = max(int(task.total_bytes or 0), int(combined_tot), int(task.bytes_downloaded))

                            speed = d.get("speed") or 0.0
                            self.task_speeds[task_id] = float(speed)
                            now_s = time.monotonic()
                            cur_dlg = _live_dlg()
                            if cur_dlg is not None and (now_s - last_stream_ui_t >= 0.18 or last_stream_ui_t == 0.0):
                                last_stream_ui_t = now_s
                                track_rows = _build_stream_track_rows(cur_fn, cur_dl, cur_total, "receiving", info_d)
                                self._queue_progress_snapshot(
                                    task_id, cur_dlg, task.bytes_downloaded, task.total_bytes, float(speed), track_rows
                                )
                        elif d.get("status") == "finished":
                            if cur_fn and os.path.isfile(cur_fn):
                                try:
                                    completed_tracks[cur_fn] = os.path.getsize(cur_fn)
                                except Exception:
                                    pass
                            done_sum = sum(completed_tracks.values())
                            if done_sum > 0:
                                task.bytes_downloaded = max(int(task.bytes_downloaded or 0), done_sum)
                                task.total_bytes = max(int(task.total_bytes or 0), done_sum)
                            cur_dlg = _live_dlg()
                            if cur_dlg is not None:
                                track_rows = _build_stream_track_rows(cur_fn, completed_tracks.get(cur_fn, 0), completed_tracks.get(cur_fn, 0), "done", info_d)
                                curr_b = task.bytes_downloaded
                                tot_b = task.total_bytes
                                self._post_to_main(
                                    lambda b=curr_b, t=tot_b, trs=track_rows: (dl := _live_dlg()) and dl.update_progress(
                                        b, t, 0.0, part_progress=trs
                                    )
                                )

                    def ydl_pp_hook(d):
                        if _is_stale() or task.status == TaskStatus.CANCELLED:
                            return
                        if d.get("status") == "started":
                            phase_cb("merging")
                            if _live_dlg() is not None:
                                def _set_merging_ui():
                                    if _is_stale():
                                        return
                                    dl = _live_dlg()
                                    if dl is not None:
                                        try:
                                            dl.set_merging()
                                        except Exception:
                                            pass
                                self._post_to_main(_set_merging_ui)

                    headers = {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
                        "Referer": "https://www.tiktok.com/" if ("tiktok.com" in stream_url or "tiktok.com" in referer) else "https://www.google.com/",
                    }

                    def _build_ydl_opts(*, continuedl_flag: bool, overwrites_flag: bool, strict_fragments: bool = False) -> dict:
                        _req_to, _req_retries, _req_bo = _connection_preset_params()
                        opts_out = {
                            "outtmpl": os.path.join(out_dir, f"{safe_stem}.%(ext)s"),
                            "http_headers": headers,
                            "continuedl": continuedl_flag,
                            "overwrites": overwrites_flag,
                            "skip_unavailable_fragments": not strict_fragments,
                            "retries": _req_retries,
                            "fragment_retries": 0 if strict_fragments else _req_retries,
                            # Prioritize H.264 (avc1) video + AAC (mp4a) audio so video displays perfectly on Windows
                            "format": (
                                "bestvideo[vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
                                "bestvideo[vcodec^=avc1]+bestaudio/"
                                "best[vcodec^=avc1]/"
                                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                                "best"
                            ),
                            "merge_output_format": "mp4",
                            # Version-guarded 4x fragment concurrency (falls back to 1 when yt-dlp is outside tested range)
                            "concurrent_fragment_downloads": frag_concurrency,
                            "socket_timeout": min(float(_req_to[1]), max(2.0, drain_timeout_s + 1.5)),
                            "buffersize": 1024 * 64,
                            "progress_hooks": [ydl_hook],
                            "postprocessor_hooks": [ydl_pp_hook],
                            "quiet": True,
                            "no_warnings": True,
                        }
                        cur_speed_limit = int(getattr(task, "speed_limit_bps", 0) or 0)
                        if cur_speed_limit > 0:
                            opts_out["ratelimit"] = cur_speed_limit
                        return opts_out

                    def _run_ydl(continuedl_flag: bool, overwrites_flag: bool, *, strict_fragments: bool = False):
                        opts = _build_ydl_opts(
                            continuedl_flag=continuedl_flag,
                            overwrites_flag=overwrites_flag,
                            strict_fragments=strict_fragments,
                        )
                        with stream_fragment_session(frag_session):
                            with yt_dlp.YoutubeDL(opts) as ydl:
                                info_res = ydl.extract_info(stream_url, download=True)
                                in_merge = self._task_phases.get(task_id) == "merging"
                                if (not in_merge and (stop_event.is_set() or task.status == TaskStatus.PAUSED)) or _is_stale() or task.status == TaskStatus.CANCELLED:
                                    raise DownloadAborted("Download stopped by user")
                                return info_res, ydl.prepare_filename(info_res) if info_res else None

                    gc.collect()
                    try:
                        info, prepared_name = _run_ydl(
                            continuedl_flag=True,
                            overwrites_flag=False,
                            strict_fragments=bool(is_resuming_prior),
                        )
                    except DownloadAborted:
                        raise
                    except Exception as resume_exc:
                        gc.collect()
                        if not is_resuming_prior or stop_event.is_set() or _is_stale() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
                            raise
                        logger.warning("Stream HD resume failed for %s (%s); restarting from 0%%", task_id, resume_exc)
                        _cleanup_stream_parts(keep_completed_tracks=False)
                        completed_tracks.clear()
                        self._task_phases[task_id] = "downloading"
                        task.resume_supported = False
                        task.bytes_downloaded = 0
                        prev_stream_bytes = 0
                        notice_cb("Stream HD source cannot resume, restarting")
                        info, prepared_name = _run_ydl(continuedl_flag=False, overwrites_flag=True, strict_fragments=False)

                    if info and prepared_name:
                        downloaded_file = prepared_name
                        if not os.path.exists(downloaded_file):
                            base_stem, _ = os.path.splitext(downloaded_file)
                            for ext in [".mp4", ".mkv", ".webm", ".ts"]:
                                if os.path.exists(f"{base_stem}{ext}"):
                                    downloaded_file = f"{base_stem}{ext}"
                                    break
                        task.output_path = downloaded_file
                        if os.path.exists(downloaded_file):
                            verify_existing_file_in_dir(
                                downloaded_file,
                                trusted_stream_dir,
                                expected_dir_path=out_dir,
                            )
                            apply_mark_of_the_web(
                                downloaded_file,
                                host_url=stream_url,
                                referrer_url=referer,
                            )
                            task.total_bytes = os.path.getsize(downloaded_file)
                            task.bytes_downloaded = task.total_bytes
                    if _is_stale():
                        return
                    _free_my_slot(TaskStatus.COMPLETED)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)
                    _release_active_worker()
                    self._on_download_complete(task, _live_dlg())
                except DownloadAborted:
                    if self._task_gen.get(task_id) == my_gen:
                        if (
                            frag_session is not None
                            and frag_session.draining_pause
                            and frag_session.drain_consistent is False
                            and task.status == TaskStatus.PAUSED
                        ):
                            task.engine_resume_reason = "fragmented_stream_unreliable"
                        if self._task_phases.get(task_id) == "draining":
                            self._task_phases[task_id] = "downloading"
                        _free_my_slot()
                        self.task_speeds[task_id] = 0.0
                        self._persist_queue(force=True)

                        def _finish_paused_stream():
                            if not _is_stale():
                                d = _live_dlg()
                                if task.status == TaskStatus.PAUSED and d is not None:
                                    try:
                                        d.set_paused()
                                    except Exception:
                                        pass
                            self._advance_slot_scheduler()
                            self._notify_task_state_changed()

                        self._enqueue_main_callback(_finish_paused_stream)
                        _release_active_worker()
                        self._wake_main_callbacks()
                    return
                except Exception as e:
                    if _is_stale():
                        return
                    if stop_event.is_set() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
                        _free_my_slot()
                        self.task_speeds[task_id] = 0.0
                        self._persist_queue(force=True)
                        _release_active_worker()
                        return
                    safe_stream_err = log_download_error(
                        logger,
                        "Stream download failed",
                        e,
                        url=task.url,
                        task_id=task_id,
                    )
                    task.error = safe_stream_err
                    _free_my_slot(TaskStatus.FAILED)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)

                    def _finish_failed_stream(err=safe_stream_err):
                        self._advance_slot_scheduler()
                        d = _live_dlg()
                        if not _is_stale() and d is not None:
                            try:
                                d.set_failed(self._translate_user_error(err))
                            except Exception:
                                pass
                        self._notify_task_state_changed()

                    self._enqueue_main_callback(_finish_failed_stream)
                    _release_active_worker()
                    self._wake_main_callbacks()
            else:
                if getattr(task, "_needs_initial_probe_explicit", False):
                    task._needs_initial_probe_explicit = False  # type: ignore[attr-defined]
                    if _live_dlg() is not None:
                        self._post_to_main(lambda: (d := _live_dlg()) and d.set_probing())
                    try:
                        _p_to, _p_ret, _p_bo = _connection_preset_params()
                        pinfo_init = self.engine.probe_info(
                            task.url,
                            timeout=_p_to,
                            max_retries=_p_ret,
                            backoff_factor=_p_bo,
                            stop_event=stop_event,
                        )
                        if not _is_stale() and not stop_event.is_set():
                            self._apply_probe_info_to_task(task_id, pinfo_init)
                    except Exception:
                        pass
                    if _is_stale() or stop_event.is_set() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED):
                        return

                req_headers = dict(self.task_headers.get(task_id) or {})
                if any(k in task.url for k in ["tiktokcdn.com", "byteoversea.com", "ibytedtos.com"]) or "tiktok.com" in referer:
                    if "Referer" not in req_headers:
                        req_headers["Referer"] = "https://www.tiktok.com/"
                    if "User-Agent" not in req_headers:
                        req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"

                engine_prior_reason = getattr(task, "engine_resume_reason", None)
                if not engine_prior_reason and task.resume_notice and "restarting" in task.resume_notice.lower():
                    engine_prior_reason = task.resume_notice
                resume_state = {
                    "final_url": task.final_url,
                    "etag": task.etag,
                    "last_modified": task.last_modified,
                    "content_encoding": getattr(task, "content_encoding", None),
                    "transfer_encoding": getattr(task, "transfer_encoding", None),
                    "total_bytes": task.total_bytes,
                    "bytes_downloaded": task.bytes_downloaded,
                    "resume_supported": task.resume_supported,
                    "num_parts": task.num_parts,
                    "parts_dir": task.parts_dir,
                    "part_ranges": task.part_ranges,
                    "resume_notice": engine_prior_reason,
                    "probe_reason": getattr(task, "probe_reason", None),
                    "probed_at": getattr(task, "probed_at", None),
                }
                req_timeout, req_retries, req_backoff = _connection_preset_params()
                active_temp_dir = (self.settings.get_temp_dir() or None) if hasattr(self.settings, "get_temp_dir") else None
                try:
                    res: DownloadResult = self.engine.download(
                        task.url,
                        task.output_path,
                        num_parts=active_parts,
                        progress_callback=progress_cb,
                        stop_event=stop_event,
                        headers=req_headers,
                        known_size=task.total_bytes if (task.total_bytes > 0 and not is_resuming_prior) else None,
                        part_progress_callback=part_cb,
                        speed_limit_bps=getattr(task, "speed_limit_bps", 0),
                        speed_limit_provider=lambda t=task: int(getattr(t, "speed_limit_bps", 0) or 0),
                        task_id=task_id,
                        resume_state=resume_state,
                        metadata_callback=metadata_cb,
                        notice_callback=notice_cb,
                        phase_callback=phase_cb,
                        timeout=req_timeout,
                        max_retries=req_retries,
                        backoff_factor=req_backoff,
                        temp_dir=active_temp_dir,
                    )
                except Exception as unexpected_exc:
                    safe_unexp = log_download_error(
                        logger,
                        "Unexpected download worker error",
                        unexpected_exc,
                        url=task.url,
                        task_id=task_id,
                    )
                    res = DownloadResult(
                        success=False,
                        output_path=task.output_path,
                        bytes_downloaded=int(task.bytes_downloaded or 0),
                        num_parts=int(active_parts),
                        error=safe_unexp,
                    )

                if self._task_gen.get(task_id) != my_gen:
                    return

                self._task_phases.pop(task_id, None)
                meta_patch = {
                    "final_url": res.final_url or task.final_url,
                    "etag": res.etag if res.etag is not None else task.etag,
                    "last_modified": res.last_modified if res.last_modified is not None else task.last_modified,
                    "content_encoding": getattr(res, "content_encoding", None) if getattr(res, "content_encoding", None) is not None else getattr(task, "content_encoding", None),
                    "transfer_encoding": getattr(res, "transfer_encoding", None) if getattr(res, "transfer_encoding", None) is not None else getattr(task, "transfer_encoding", None),
                    "num_parts": res.num_parts or task.num_parts,
                    "parts_dir": res.parts_dir if res.parts_dir is not None else task.parts_dir,
                    "part_ranges": res.part_ranges if res.part_ranges is not None else task.part_ranges,
                    "probe_reason": getattr(res, "probe_reason", None) if getattr(res, "probe_reason", None) is not None else getattr(task, "probe_reason", None),
                    "probed_at": getattr(res, "probed_at", None) if getattr(res, "probed_at", None) is not None else getattr(task, "probed_at", None),
                }
                if res.resume_supported is not None:
                    meta_patch["resume_supported"] = res.resume_supported
                self.queue.update_task_metadata(task_id, **meta_patch)
                pending_ui_notices: list[str] = []
                if res.notice and res.notice != task.resume_notice:
                    _record_notice_state(res.notice)
                    pending_ui_notices.append(res.notice)

                if stop_event.is_set() or task.status in (TaskStatus.PAUSED, TaskStatus.CANCELLED) or (not res.success and "stopped" in (res.error or "").lower()):
                    if res.bytes_downloaded >= 0 and (res.parts_dir or res.bytes_downloaded > 0):
                        task.bytes_downloaded = res.bytes_downloaded
                    _free_my_slot(TaskStatus.PAUSED if task.status == TaskStatus.DOWNLOADING else None)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)

                    def _finish_paused_http(notices=tuple(pending_ui_notices)):
                        if not _is_stale():
                            d = _live_dlg()
                            for nm in notices:
                                self._show_resume_notice(nm)
                                if d is not None:
                                    try:
                                        d.set_notice(self._translate_resume_notice(nm), raw_message=nm)
                                    except Exception:
                                        pass
                            if task.status == TaskStatus.PAUSED and d is not None:
                                try:
                                    d.set_paused()
                                except Exception:
                                    pass
                        self._notify_task_state_changed()

                    self._enqueue_main_callback(_finish_paused_http)
                    _release_active_worker()
                    self._wake_main_callbacks()
                    return

                if res.success:
                    task.bytes_downloaded = res.bytes_downloaded
                    task.total_bytes = res.bytes_downloaded
                    task.parts_dir = None
                    task.part_ranges = None
                    _free_my_slot(TaskStatus.COMPLETED)
                    self.task_speeds[task_id] = 0.0
                    self._persist_queue(force=True)
                    for nm in pending_ui_notices:
                        _dispatch_notice_ui(nm)
                    _release_active_worker()
                    self._on_download_complete(task, _live_dlg())
                else:
                    safe_http_err = (
                        res.error
                        if (res.error and not contains_sensitive_or_raw_details(res.error))
                        else log_download_error(
                            logger,
                            "HTTP download failed",
                            res.error or "Download failed",
                            url=task.url,
                            task_id=task_id,
                        )
                    )
                    task.error = safe_http_err
                    if res.bytes_downloaded >= 0:
                        task.bytes_downloaded = res.bytes_downloaded
                    self.task_speeds[task_id] = 0.0
                    if safe_http_err and (
                        "disk full" in safe_http_err.lower()
                        or "insufficient disk space" in safe_http_err.lower()
                        or "not enough disk space" in safe_http_err.lower()
                    ):
                        _record_notice_state(safe_http_err)
                        pending_ui_notices.append(safe_http_err)
                    _free_my_slot(TaskStatus.FAILED)
                    self._persist_queue(force=True)

                    def _finish_failed_http(err=str(safe_http_err or ""), notices=tuple(pending_ui_notices)):
                        self._advance_slot_scheduler()
                        if not _is_stale():
                            d = _live_dlg()
                            for nm in notices:
                                self._show_resume_notice(nm)
                                if d is not None:
                                    try:
                                        d.set_notice(self._translate_resume_notice(nm), raw_message=nm)
                                    except Exception:
                                        pass
                            if d is not None:
                                try:
                                    d.set_failed(self._translate_user_error(err))
                                except Exception:
                                    pass
                        self._notify_task_state_changed()

                    self._enqueue_main_callback(_finish_failed_http)
                    _release_active_worker()
                    self._wake_main_callbacks()

        if not hasattr(self, "_live_worker_threads"):
            self._live_worker_threads: set[threading.Thread] = set()

        def _worker_entry():
            try:
                worker()
            finally:
                _release_active_worker()
                with self._task_ctrl_lock:
                    if hasattr(self, "_live_worker_threads"):
                        self._live_worker_threads.discard(threading.current_thread())

        th = threading.Thread(target=_worker_entry, daemon=True)
        with self._task_ctrl_lock:
            self.active_threads[task_id] = th
            self._live_worker_threads.add(th)
        th.start()
        return True

    def _is_blocking_modal_open(self) -> bool:
        if getattr(self, "_blocking_modal_depth", 0) > 0:
            return True
        complete_top = getattr(getattr(self, "_complete_dialog", None), "top", None)
        try:
            cur_grab = self.root.grab_current()
            if cur_grab is not None and cur_grab.winfo_exists():
                grab_top = cur_grab.winfo_toplevel()
                if grab_top is not self.root and grab_top is not complete_top and grab_top.winfo_exists():
                    return True
        except Exception:
            pass
        progress_tops = {
            getattr(pd, "top", None)
            for pd in getattr(self, "progress_dialogs", {}).values()
            if getattr(pd, "top", None) is not None
        }
        try:
            for w in self.root.winfo_children():
                if not isinstance(w, tk.Toplevel) or not w.winfo_exists():
                    continue
                if w is complete_top or w in progress_tops:
                    continue
                try:
                    if w.wm_overrideredirect():
                        continue
                    if w.state() != "withdrawn":
                        return True
                except Exception:
                    continue
        except Exception:
            pass
        return False

    def _on_complete_dialog_closed(self):
        self._complete_dialog = None
        if self._complete_queue:
            self._schedule_complete_pump(40)

    def _schedule_complete_pump(self, delay_ms: int = 200):
        if self._complete_wait_after_id is not None:
            try:
                self.root.after_cancel(self._complete_wait_after_id)
            except Exception:
                pass
            self._complete_wait_after_id = None
        try:
            if self.root.winfo_exists():
                self._complete_wait_after_id = self.root.after(max(10, int(delay_ms)), self._pump_complete_queue)
        except Exception:
            pass

    def _pump_complete_queue(self):
        if self._complete_wait_after_id is not None:
            self._complete_wait_after_id = None
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return

        # Filter out any completed tasks that were removed before dialog presentation
        self._complete_queue = [
            it for it in self._complete_queue
            if it.get("task_id") is None or self.queue.get_task(it["task_id"]) is not None
        ]

        dlg = getattr(self, "_complete_dialog", None)
        if dlg is not None:
            dlg_top = getattr(dlg, "top", None)
            if dlg_top is not None and dlg_top.winfo_exists():
                for item in self._complete_queue:
                    dlg.enqueue_item(item)
                self._complete_queue.clear()
                return
            self._complete_dialog = None

        if not self._complete_queue:
            return
        if not self.settings.get_show_complete_dialog():
            self._complete_queue.clear()
            return
        if self._is_blocking_modal_open():
            self._schedule_complete_pump(200)
            return

        batch = list(self._complete_queue)
        self._complete_queue.clear()
        first = batch[0]
        created = DownloadCompleteDialog(
            parent=self.root,
            title=first["title"],
            output_path=first["output_path"],
            total_bytes=first["total_bytes"],
            task_id=first.get("task_id"),
            items=batch,
            on_close=self._on_complete_dialog_closed,
        )
        if created is not None and hasattr(created, "top"):
            self._complete_dialog = created

    def _enqueue_main_callback(self, fn: Any, *, drop_on_shutdown: bool = True) -> bool:
        """Non-blocking O(1) enqueue into _main_cb_queue; returns True if a wakeup should be attempted."""
        if getattr(self, "_is_destroyed", False) or getattr(self, "_shutting_down", False) or not getattr(self, "root", None):
            return False
        with self._main_cb_lock:
            was_empty = not bool(self._main_cb_queue)
            skip_wakeup = time.monotonic() < getattr(self, "_no_mainloop_until", 0.0)
            if len(self._main_cb_queue) == self._main_cb_queue.maxlen:
                import logging
                logging.getLogger(__name__).warning("Main-thread callback fallback queue full; dropping oldest callback")
            self._main_cb_queue.append((fn, drop_on_shutdown))
            return was_empty and not skip_wakeup

    def _wake_main_callbacks(self) -> None:
        if getattr(self, "_is_destroyed", False) or getattr(self, "_shutting_down", False) or not getattr(self, "root", None):
            return
        with self._main_cb_lock:
            if not self._main_cb_queue or time.monotonic() < getattr(self, "_no_mainloop_until", 0.0):
                return
        try:
            self.root.after(0, self._drain_main_callbacks)
        except Exception as exc:
            if isinstance(exc, RuntimeError) and "main loop" in str(exc).lower():
                with self._main_cb_lock:
                    self._no_mainloop_until = time.monotonic() + 2.5

    def _post_to_main(self, fn: Any, *, drop_on_shutdown: bool = True) -> None:
        """Schedules a callback on the main Tk thread with a lock-protected FIFO queue fallback.

        When Tk is pumped via root.update() instead of mainloop() (or during startup/teardown),
        worker-thread root.after(0, ...) raises RuntimeError ('main thread is not in main loop');
        enqueueing onto _main_cb_queue preserves execution until _tick_ui() runs, and safely
        flushes or discards pending items during shutdown.
        """
        if getattr(self, "_is_destroyed", False) or getattr(self, "_shutting_down", False) or not getattr(self, "root", None):
            return
        if threading.current_thread() is threading.main_thread():
            self._drain_main_callbacks()
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                return
            try:
                fn()
            except Exception:
                pass
            return
        if self._enqueue_main_callback(fn, drop_on_shutdown=drop_on_shutdown):
            self._wake_main_callbacks()

    def _queue_progress_snapshot(
        self,
        task_id: str,
        dlg: DownloadProgressDialog,
        bytes_downloaded: int,
        total_bytes: int,
        speed_bps: float,
        part_progress: Optional[list[dict]],
    ) -> None:
        """Coalesces progress snapshots from any number of worker threads into a single shared 5 Hz main-thread flush timer."""
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        with self._progress_flush_lock:
            self._dirty_progress_snapshots[task_id] = (dlg, bytes_downloaded, total_bytes, speed_bps, part_progress)
            need_start = self._progress_flush_timer_id is None
        if need_start:
            self._post_to_main(self._ensure_shared_progress_timer)

    def _ensure_shared_progress_timer(self) -> None:
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        with self._progress_flush_lock:
            if self._progress_flush_timer_id is not None:
                return
            if not self._dirty_progress_snapshots:
                return
            self._progress_flush_timer_id = self.root.after(
                self._progress_flush_interval_ms,
                self._flush_progress_dialogs_tick,
            )

    def _flush_progress_dialogs_tick(self, *, from_drain: bool = False) -> None:
        if not from_drain:
            with self._progress_flush_lock:
                self._progress_flush_timer_id = None
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            with self._progress_flush_lock:
                self._dirty_progress_snapshots.clear()
            return
        with self._progress_flush_lock:
            if not self._dirty_progress_snapshots:
                return
            batch = list(self._dirty_progress_snapshots.items())
            self._dirty_progress_snapshots.clear()
        for _tid, (dlg, b, t, spd, parts_snap) in batch:
            try:
                if dlg.top.winfo_exists():
                    dlg.update_progress(b, t, spd, part_progress=parts_snap)
            except Exception:
                pass
        # Keep the single shared timer alive ONLY while at least one open dialog is actively downloading
        has_active_dlg = False
        for tid_k, pd in list(self.progress_dialogs.items()):
            try:
                if pd.top.winfo_exists() and getattr(pd, "_state_key", "") in ("receiving", "probing", "merging"):
                    tk_obj = self.queue.get_task(tid_k)
                    if tk_obj is not None and tk_obj.status == TaskStatus.DOWNLOADING:
                        has_active_dlg = True
                        break
            except Exception:
                pass
        if has_active_dlg:
            try:
                if self.root.winfo_exists():
                    with self._progress_flush_lock:
                        if self._progress_flush_timer_id is None:
                            self._progress_flush_timer_id = self.root.after(
                                self._progress_flush_interval_ms,
                                self._flush_progress_dialogs_tick,
                            )
            except Exception:
                pass

    def _drain_main_callbacks(self) -> None:
        self._flush_progress_dialogs_tick(from_drain=True)
        while True:
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                self._flush_main_callbacks_on_shutdown()
                return
            with self._main_cb_lock:
                if not self._main_cb_queue:
                    break
                entry = self._main_cb_queue.popleft()
            fn, drop_on_shutdown = entry if isinstance(entry, tuple) and len(entry) == 2 else (entry, True)
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                if not drop_on_shutdown:
                    try:
                        fn()
                    except Exception:
                        pass
                continue
            try:
                fn()
            except Exception:
                pass

    def _flush_main_callbacks_on_shutdown(self) -> None:
        """Executes essential state callbacks marked drop_on_shutdown=False and clears UI callbacks."""
        with self._main_cb_lock:
            pending = list(self._main_cb_queue)
            self._main_cb_queue.clear()
        for entry in pending:
            fn, drop_on_shutdown = entry if isinstance(entry, tuple) and len(entry) == 2 else (entry, True)
            if not drop_on_shutdown:
                try:
                    fn()
                except Exception:
                    pass

    def _on_download_complete(self, task: DownloadTask, progress_dlg: Optional[DownloadProgressDialog] = None):
        def show_complete():
            if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
                return
            drain_deferred_tk_gc()
            self._sync_contextual_toolbar()
            active_dlg = self.progress_dialogs.get(task.task_id)
            if active_dlg is None and progress_dlg is not None and not getattr(progress_dlg, "_closed", False):
                active_dlg = progress_dlg
            should_auto_close = bool(self.settings.get_autoclose_progress())
            if active_dlg:
                if hasattr(active_dlg, "should_autoclose"):
                    should_auto_close = active_dlg.should_autoclose(should_auto_close)
                try:
                    active_dlg.set_complete(task.total_bytes, auto_close=should_auto_close)
                except Exception:
                    if should_auto_close:
                        try:
                            active_dlg.close()
                        except Exception:
                            pass
            fname = os.path.basename(task.output_path)

            # Play sound alert if enabled in Options (even when complete dialog is disabled)
            if self.settings.get_play_sound_on_complete():
                try:
                    import winsound
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass

            # Notify system tray if running (even when complete dialog is disabled)
            if hasattr(self, "tray_icon") and self.tray_icon and hasattr(self.tray_icon, "notify"):
                try:
                    self.tray_icon.notify(tr("tray_notify_complete", fname=fname), "Just Press Download")
                except Exception:
                    pass

            if self.settings.get_show_complete_dialog():
                if not any(it.get("task_id") == task.task_id for it in self._complete_queue):
                    self._complete_queue.append(
                        {
                            "task_id": task.task_id,
                            "title": fname,
                            "output_path": task.output_path,
                            "total_bytes": task.total_bytes,
                        }
                    )
                self._pump_complete_queue()

            self._cleanup_task_tracking(task.task_id, keep_progress_dialog=(bool(active_dlg) and not should_auto_close))
            self._advance_slot_scheduler()
            try:
                if self.root.state() == "withdrawn":
                    self.root.after(800, self._trim_memory_if_idle)
            except Exception:
                pass
        self._post_to_main(show_complete)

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
        self._schedule_tick_ui(1000)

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

    def delete_selected(self, confirm: bool = True):
        tids = self._get_selected_task_ids()
        if not tids:
            return
        should_confirm = confirm and self.settings.get_confirm_on_delete()
        if should_confirm:
            count = len(tids)
            msg = tr("confirm_delete_msg", count=count) if count > 1 else tr("confirm_delete_single")
            self._blocking_modal_depth += 1
            try:
                confirmed = messagebox.askyesno(tr("confirm_delete_title"), msg, parent=self.root)
            finally:
                self._blocking_modal_depth = max(0, self._blocking_modal_depth - 1)
            if not confirmed:
                return
        for tid in tids:
            self.delete_task_by_id(tid)
        self._sync_contextual_toolbar()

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

    def open_extension_install_docs(self) -> bool:
        """Opens `docs/EXTENSION_INSTALL.md` safely without throwing modal errors."""
        doc_path = self.resolve_extension_install_docs_path()
        if not doc_path:
            return False
        try:
            os.startfile(doc_path)
            return True
        except Exception as exc:
            logger.warning("Could not open extension install docs %s: %s", doc_path, exc)
            return False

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

    def get_max_simultaneous_downloads(self) -> int:
        override = getattr(self, "_manual_batch_max_concurrent_override", None)
        if override is not None:
            return max(1, int(override))
        if hasattr(self.settings, "get_max_simultaneous_downloads"):
            return self.settings.get_max_simultaneous_downloads()
        val, _ = settings.normalize_max_simultaneous_downloads(
            self.settings.data.get("max_simultaneous_downloads", 3), default=3
        )
        return val

    def get_reserved_slot_count(self) -> int:
        with self._task_ctrl_lock:
            return len(self._reserved_slots)

    def is_waiting_for_slot(self, task_id: str) -> bool:
        with self._task_ctrl_lock:
            return task_id in self._waiting_slot_queue

    def _alloc_slot_locked(self, task_id: str) -> int:
        existing = self._reserved_slots.get(task_id)
        if existing is not None:
            if task_id in self._waiting_slot_queue:
                self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
            return existing
        self._next_slot_token += 1
        tok = self._next_slot_token
        self._reserved_slots[task_id] = tok
        if task_id in self._waiting_slot_queue:
            self._waiting_slot_queue[:] = [x for x in self._waiting_slot_queue if x != task_id]
        return tok

    def _reserve_single_slot(self, task_id: str) -> int:
        with self._task_ctrl_lock:
            return self._alloc_slot_locked(task_id)

    def _release_slot_locked(self, task_id: str, token: Optional[int] = None) -> bool:
        if token is None:
            return self._reserved_slots.pop(task_id, None) is not None
        if self._reserved_slots.get(task_id) == token:
            self._reserved_slots.pop(task_id, None)
            return True
        return False

    def _sync_batch_waiting_notice(self) -> None:
        with self._task_ctrl_lock:
            self._waiting_slot_queue[:] = [
                tid
                for tid in self._waiting_slot_queue
                if (t := self.queue.get_task(tid)) is not None
                and t.status == TaskStatus.QUEUED
                and tid not in self._reserved_slots
            ]
            waiting_n = len(self._waiting_slot_queue)
            if waiting_n > 0:
                if self._batch_started_count <= 0:
                    self._batch_started_count = len(self._reserved_slots)
                total_n = max(self._batch_total_count, self._batch_started_count + waiting_n)
                self._batch_total_count = total_n
                msg = f"Started {self._batch_started_count} of {total_n}, {waiting_n} waiting"
            else:
                self._batch_total_count = 0
                self._batch_started_count = 0
                msg = ""
        if msg:
            self._show_resume_notice(msg)
        else:
            raw_cur = getattr(self, "_resume_notice_raw", None) or ""
            if raw_cur.startswith("Started ") and " waiting" in raw_cur:
                self._dismiss_resume_notice(force=True)

    def _advance_slot_scheduler(self):
        """Advances waiting items into reserved slots up to max_simultaneous_downloads."""
        if getattr(self, "_shutting_down", False) or getattr(self, "_is_destroyed", False):
            return
        to_launch: list[tuple[str, int]] = []
        with self._task_ctrl_lock:
            self._waiting_slot_queue[:] = [
                tid
                for tid in self._waiting_slot_queue
                if (t := self.queue.get_task(tid)) is not None
                and t.status == TaskStatus.QUEUED
                and tid not in self._reserved_slots
            ]
            if not self._waiting_slot_queue:
                if self._batch_total_count > 0:
                    self._batch_total_count = 0
                    self._batch_started_count = 0
                raw_cur = getattr(self, "_resume_notice_raw", None) or ""
                clear_waiting = raw_cur.startswith("Started ") and " waiting" in raw_cur
            else:
                clear_waiting = False
                cap = self.get_max_simultaneous_downloads()
                while len(self._reserved_slots) < cap and self._waiting_slot_queue:
                    cand_tid = self._waiting_slot_queue.pop(0)
                    t_obj = self.queue.get_task(cand_tid)
                    if t_obj is None or t_obj.status != TaskStatus.QUEUED or cand_tid in self._reserved_slots:
                        continue
                    tok = self._alloc_slot_locked(cand_tid)
                    t_obj.status = TaskStatus.DOWNLOADING
                    t_obj.error = None
                    to_launch.append((cand_tid, tok))
                if to_launch:
                    self._batch_started_count += len(to_launch)
                    waiting_rem = len(self._waiting_slot_queue)
                    if waiting_rem > 0:
                        self._batch_total_count = max(
                            self._batch_total_count, self._batch_started_count + waiting_rem
                        )

        if clear_waiting and not to_launch:
            self._dismiss_resume_notice(force=True)
            return
        if not to_launch:
            return

        actual_launched = 0
        for cand_tid, tok in to_launch:
            if self.resume_task_by_id(cand_tid, _pre_reserved_token=tok, _force_single=False) is not False:
                actual_launched += 1
            else:
                with self._task_ctrl_lock:
                    self._batch_started_count = max(0, self._batch_started_count - 1)
        self._sync_batch_waiting_notice()
        self._sync_contextual_toolbar(allow_animate=False)

    def _advance_manual_batch_queue(self):
        self._advance_slot_scheduler()

    def _dispatch_tasks_via_scheduler(
        self,
        task_ids: list[str],
        *,
        force_single: bool = False,
        max_concurrent: Optional[int] = None,
    ) -> int:
        if max_concurrent is not None:
            self._manual_batch_max_concurrent_override = max(1, int(max_concurrent))

        to_launch: list[tuple[str, int]] = []
        had_waiting = False
        with self._task_ctrl_lock:
            seen: set[str] = set()
            eligible: list[DownloadTask] = []
            for tid in task_ids:
                if tid in seen:
                    continue
                seen.add(tid)
                t_obj = self.queue.get_task(tid)
                if t_obj is None:
                    continue
                if tid in self._reserved_slots:
                    continue
                if t_obj.status in (
                    TaskStatus.QUEUED,
                    TaskStatus.PAUSED,
                    TaskStatus.FAILED,
                    TaskStatus.CANCELLED,
                ):
                    eligible.append(t_obj)

            if not eligible:
                self._sync_contextual_toolbar(allow_animate=False)
                return 0

            if force_single and len(eligible) == 1:
                t_one = eligible[0]
                was_waiting = t_one.task_id in self._waiting_slot_queue
                tok = self._alloc_slot_locked(t_one.task_id)
                t_one.status = TaskStatus.DOWNLOADING
                t_one.error = None
                to_launch.append((t_one.task_id, tok))
                if was_waiting and self._batch_total_count > 0:
                    self._batch_started_count += 1
                had_waiting = was_waiting or bool(self._waiting_slot_queue)
            else:
                cap = self.get_max_simultaneous_downloads()
                was_active_batch = bool(self._waiting_slot_queue)
                for t_cand in eligible:
                    if len(self._reserved_slots) < cap:
                        tok = self._alloc_slot_locked(t_cand.task_id)
                        t_cand.status = TaskStatus.DOWNLOADING
                        t_cand.error = None
                        to_launch.append((t_cand.task_id, tok))
                    else:
                        t_cand.status = TaskStatus.QUEUED
                        t_cand.error = None
                        if t_cand.task_id not in self._waiting_slot_queue:
                            self._waiting_slot_queue.append(t_cand.task_id)
                waiting_now = len(self._waiting_slot_queue)
                if waiting_now > 0:
                    had_waiting = True
                    if was_active_batch:
                        self._batch_started_count += len(to_launch)
                    else:
                        self._batch_started_count = len(to_launch)
                    self._batch_total_count = self._batch_started_count + waiting_now
                else:
                    self._batch_total_count = 0
                    self._batch_started_count = 0

        started_count = 0
        for tid, tok in to_launch:
            if self.resume_task_by_id(tid, _pre_reserved_token=tok, _force_single=force_single) is not False:
                started_count += 1
            elif not force_single:
                with self._task_ctrl_lock:
                    self._batch_started_count = max(0, self._batch_started_count - 1)

        if had_waiting:
            self._sync_batch_waiting_notice()
        self._persist_queue(force=True)
        self._sync_contextual_toolbar(allow_animate=False)
        return started_count

    def _start_batch_tasks(
        self,
        candidate_statuses: tuple[TaskStatus, ...],
        max_concurrent: Optional[int] = None,
    ):
        all_tasks = self.queue.list_tasks()
        cand_ids = [t.task_id for t in all_tasks if t.status in candidate_statuses]
        self._dispatch_tasks_via_scheduler(cand_ids, force_single=False, max_concurrent=max_concurrent)

    def start_all_queued(self, max_concurrent: Optional[int] = None):
        """Starts queued tasks manually via central slot scheduler (capped at Max simultaneous downloads)."""
        self._start_batch_tasks((TaskStatus.QUEUED,), max_concurrent=max_concurrent)

    def pause_all(self):
        with self._task_ctrl_lock:
            self._waiting_slot_queue.clear()
            self._batch_total_count = 0
            self._batch_started_count = 0
        for task in self.queue.list_tasks(status=TaskStatus.DOWNLOADING):
            self.pause_task_by_id(task.task_id)
        self._sync_batch_waiting_notice()

    def resume_all(self, max_concurrent: Optional[int] = None):
        """Resumes/starts Paused, Queued, Failed, and Cancelled tasks via central slot scheduler."""
        self._start_batch_tasks(
            (TaskStatus.PAUSED, TaskStatus.QUEUED, TaskStatus.FAILED, TaskStatus.CANCELLED),
            max_concurrent=max_concurrent,
        )

    def stop_all(self):
        self.pause_all()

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

    def _on_sidebar_bottom_configure(self, width: int, height: Optional[int] = None):
        _apply_canvas_glass_backdrop(self.sidebar_bottom, tint_rgba=GLASS_FILL_RGBA)
        if not self.sidebar_compact and width >= 120:
            h = height if (height is not None and height >= 36) else (self.sidebar_bottom.winfo_height() or 82)
            dims = (width, max(48, h))
            if getattr(self, "_last_sb_bot_dims", None) != dims:
                self._last_sb_bot_dims = dims
                self.storage_card.place(x=0, y=0, width=dims[0], height=dims[1])
            self.storage_card._redraw(force=False)
            self.storage_card.btn_open._redraw()
        elif self.sidebar_compact:
            self.btn_compact_folder._redraw()

    def _flush_paned_geometry(self):
        """Synchronously flush permanent place() -> Canvas.create_window -> GlassTableView cascade."""
        try:
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and ov_res.active and not getattr(ov_res, "_finishing", False):
                self._finish_window_resize(force_redraw=True)
                return
            self._adapt_window_density(self.root.winfo_height())
            self.paned.layout_now()
            self.root.update_idletasks()
            if hasattr(self, "sidebar_frame") and self.sidebar_visible:
                sw = self.sidebar_frame.winfo_width()
                if sw >= 20:
                    pad_x, pad_y = self.sidebar_frame._calc_pads(sw)
                    inner_w = max(10, sw - (pad_x * 2))
                    inner_h = max(10, self.sidebar_frame.winfo_height() - (pad_y * 2))
                    self.sidebar_frame.coords(self.sidebar_frame.win_id, pad_x, pad_y)
                    self.sidebar_frame.itemconfigure(self.sidebar_frame.win_id, width=inner_w, height=inner_h)
                    self.root.update_idletasks()
                    nav_w = self.nav_scroller.canvas.winfo_width()
                    if nav_w >= 10:
                        self.nav_scroller.canvas.itemconfigure(self.nav_scroller._win, width=nav_w)
            if hasattr(self, "table_container"):
                tw = self.table_container.winfo_width()
                th = self.table_container.winfo_height()
                if tw >= 50 and th >= 50:
                    tpad = self.table_container._calc_pad()
                    self.table_container.coords(self.table_container.win_id, tpad, tpad)
                    self.table_container.itemconfigure(
                        self.table_container.win_id,
                        width=max(10, tw - (tpad * 2)),
                        height=max(10, th - (tpad * 2)),
                    )
            self.root.update_idletasks()
            if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
                self.tree._responsive_fit_columns()
            self._sync_contextual_toolbar_spacing()
            if getattr(self, "details_panel", None) is not None and not getattr(self.paned, "_details_overlay", False):
                if getattr(self, "_details_dismissed_overlay", False) and self.tree.selection():
                    self._details_dismissed_overlay = False
                    self._sync_contextual_toolbar(allow_animate=False)
            self.root.update_idletasks()
        except Exception:
            pass

    def _set_sidebar_content_fade(self, alpha: Optional[float], redraw: bool = True):
        """Interpolate all sidebar labels, dividers, pills, badges, and storage card smoothly."""
        a = None if (alpha is None or alpha >= 0.99) else max(0.0, min(1.0, float(alpha)))
        expanded_on_screen = getattr(self.lbl_sidebar_title, "_visible", True) if hasattr(self, "lbl_sidebar_title") else True
        try:
            if hasattr(self, "lbl_sidebar_title") and hasattr(self, "sidebar_header"):
                target_fg = self.lbl_sidebar_title.cget("fg")
                if expanded_on_screen:
                    if a is None:
                        self.sidebar_header.itemconfigure(self.lbl_sidebar_title.item_id, fill=target_fg, state="normal")
                    elif a <= 0.04:
                        self.sidebar_header.itemconfigure(self.lbl_sidebar_title.item_id, state="hidden")
                    else:
                        self.sidebar_header.itemconfigure(
                            self.lbl_sidebar_title.item_id,
                            state="normal",
                            fill=interpolate_color(THEME["surface_alt"], target_fg, a),
                        )
            if hasattr(self, "frame_sec_kategori"):
                self.frame_sec_kategori.set_fade(a)
            if hasattr(self, "storage_card") and expanded_on_screen:
                self.storage_card.set_fade(None if a is None else a)
            if hasattr(self, "btn_compact_folder") and not expanded_on_screen:
                self.btn_compact_folder.set_fade(None if a is None else a, redraw=redraw)
            fade_val = 1.0 if a is None else a
            for item in self.sidebar_items.values():
                item.set_text_fade(fade_val, redraw=redraw)
        except Exception:
            pass

    def _apply_sidebar_layout(self, initial_fade: Optional[float] = None):
        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED
        try:
            if hasattr(self.sidebar_frame, "set_animating"):
                self.sidebar_frame.set_animating(False)
            self.sidebar_frame.configure(width=target_w)
        except Exception:
            pass

        if self.sidebar_compact:
            try:
                self.lbl_sec_pustaka.place_forget()
                self.lbl_sec_kategori.place_forget()
                self.storage_card.place_forget()
                self.storage_card.btn_open.configure(takefocus=False)
                self.btn_compact_folder.configure(takefocus=True)
                self.btn_compact_folder.place(x=6, y=20, width=34, height=34)
                self.btn_hamburger.place(x=8, y=2, width=30, height=22)
            except Exception:
                pass
            for item in self.sidebar_items.values():
                item.set_compact(True, redraw=False)
        else:
            try:
                self.btn_compact_folder.place_forget()
                self.btn_compact_folder.configure(takefocus=False)
                self.storage_card.btn_open.configure(takefocus=True)
                inner_w = max(140, target_w - 16)
                self.btn_hamburger.place(x=max(4, inner_w - 28), y=2, width=24, height=22)
                self.lbl_sec_pustaka.place(x=12, y=13)
                self.lbl_sec_kategori.place(x=10, y=12)
                bot_h = 56 if getattr(self, "_sidebar_compact_rows", False) else 82
                self.storage_card.place(x=0, y=0, width=inner_w, height=bot_h)
                tk.Misc.lift(self.storage_card)
            except Exception:
                pass
            for item in self.sidebar_items.values():
                item.set_compact(False, redraw=False)

        # Apply fade state before redraws so initial frame renders directly at target alpha
        self._set_sidebar_content_fade(initial_fade)

        # Propagate final sizes through every nested Canvas container before painting glass
        self._flush_paned_geometry()
        self._refresh_sidebar_glass()
        self._refresh_right_glass()
        try:
            if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
                dims = (self.tree.viewport.winfo_width(), self.tree.viewport.winfo_height())
                if dims != getattr(self.tree, "_last_resize_dims", None):
                    self.tree._on_resize()
            self.root.update_idletasks()
        except Exception:
            pass

    def _set_right_sliding(self, sliding: bool, redraw: bool = True):
        for attr in ("stat_bar", "table_container", "tree"):
            widget = getattr(self, attr, None)
            if widget is None:
                continue
            try:
                if hasattr(widget, "set_sliding"):
                    if redraw or not hasattr(widget, "_sliding"):
                        widget.set_sliding(sliding)
                    else:
                        widget._sliding = sliding
            except Exception:
                pass

    def _refresh_right_glass(self, force: bool = False):
        for attr in ("stat_bar", "table_container"):
            widget = getattr(self, attr, None)
            if widget is not None and hasattr(widget, "_redraw"):
                try:
                    widget._redraw(force=force, fast=False)
                except Exception:
                    pass
        det = getattr(self, "details_panel", None)
        if det is not None and det.cur_width > 0:
            try:
                det.refresh_surfaces(force=force)
            except Exception:
                pass

    def _refresh_sidebar_glass(self, force: bool = False):
        try:
            if hasattr(self.sidebar_frame, "set_animating"):
                self.sidebar_frame.set_animating(False)
                self.sidebar_frame._redraw(force=force, fast=False)
            if force:
                for w in (self.sidebar_header, self.sidebar_bottom, self.btn_hamburger, self.btn_compact_folder):
                    try:
                        w._bg_mesh_key = None  # type: ignore[attr-defined]
                    except Exception:
                        pass
            _apply_canvas_glass_backdrop(self.sidebar_header, tint_rgba=GLASS_FILL_RGBA)
            _apply_canvas_glass_backdrop(self.sidebar_bottom, tint_rgba=GLASS_FILL_RGBA)
            self.nav_scroller._redraw_backdrop(force=force)
            self.btn_hamburger._redraw()
            self.btn_compact_folder._redraw()
            self.storage_card._redraw(force=force)
            self.frame_sec_kategori._redraw(force=force)
            for item in self.sidebar_items.values():
                item._redraw(force=force)
        except Exception:
            pass

    def _cancel_sidebar_anim(self) -> int:
        gen = getattr(self, "_sidebar_anim_gen", 0) + 1
        self._sidebar_anim_gen = gen
        anim_id = getattr(self, "_sidebar_anim_id", None)
        if anim_id is not None:
            try:
                self.root.after_cancel(anim_id)
            except Exception:
                pass
            self._sidebar_anim_id = None
        return gen

    def _end_slide_modes(self, redraw: bool = True):
        try:
            self.root._sidebar_animating = False  # type: ignore[attr-defined]
        except Exception:
            pass
        if hasattr(self, "sidebar_frame") and hasattr(self.sidebar_frame, "set_animating"):
            if redraw or not hasattr(self.sidebar_frame, "_animating"):
                self.sidebar_frame.set_animating(False)
            else:
                self.sidebar_frame._animating = False
        self._set_right_sliding(False, redraw=redraw)

    def _get_right_pane(self) -> Optional[tk.Widget]:
        try:
            panes = self.paned.panes()
            if len(panes) > 1:
                return panes[1]
            for child in self.paned.container.winfo_children():
                if child is not self.sidebar_frame:
                    return child
        except Exception:
            pass
        return None

    def _cancel_resize_settle(self):
        sid = getattr(self, "_resize_settle_id", None)
        if sid is not None:
            try:
                self.root.after_cancel(sid)
            except Exception:
                pass
            self._resize_settle_id = None

    def _cancel_resize_watchdog(self):
        wid = getattr(self, "_resize_watchdog_id", None)
        if wid is not None:
            try:
                self.root.after_cancel(wid)
            except Exception:
                pass
            self._resize_watchdog_id = None

    def _cancel_resize_poll(self):
        pid_ev = getattr(self, "_resize_poll_id", None)
        if pid_ev is not None:
            try:
                self.root.after_cancel(pid_ev)
            except Exception:
                pass
            self._resize_poll_id = None

    def _schedule_resize_exit_poll(self):
        if getattr(self, "_resize_poll_id", None) is not None:
            return
        try:
            self._resize_poll_id = self.root.after(4, self._poll_resize_exit)
        except Exception:
            self._resize_poll_id = None

    def _poll_resize_exit(self):
        self._resize_poll_id = None
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        ov_res = getattr(self, "_resize_overlay", None)
        active = bool(getattr(self.root, "_window_resizing", False) or (ov_res is not None and ov_res.active))
        if not active:
            self._native_exit_pending = False
            return
        if not self._in_native_sizemove and getattr(self, "_native_exit_pending", False):
            self._native_exit_pending = False
            self._on_native_exitsizemove()
            return
        if self._in_native_sizemove:
            if self._is_lbutton_down():
                self._drag_had_lbutton = True
            self._schedule_resize_exit_poll()

    def _schedule_resize_watchdog(self):
        self._cancel_resize_watchdog()
        try:
            self._resize_watchdog_id = self.root.after(320, self._check_resize_watchdog)
        except Exception:
            self._resize_watchdog_id = None

    def _is_lbutton_down(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            return False

    def _check_resize_watchdog(self):
        self._resize_watchdog_id = None
        try:
            if not self.root.winfo_exists():
                return
        except Exception:
            return
        ov_res = getattr(self, "_resize_overlay", None)
        active = bool(getattr(self.root, "_window_resizing", False) or (ov_res is not None and ov_res.active))
        if not active:
            return

        if not self._in_native_sizemove and getattr(self, "_native_exit_pending", False):
            self._native_exit_pending = False
            self._on_native_exitsizemove()
            return

        elapsed = time.monotonic() - float(getattr(self, "_last_configure_ts", 0.0) or 0.0)
        if elapsed < 0.30:
            rem_ms = max(25, int((0.32 - elapsed) * 1000) + 10)
            try:
                self._resize_watchdog_id = self.root.after(rem_ms, self._check_resize_watchdog)
            except Exception:
                pass
            return

        lbtn_down = self._is_lbutton_down()
        if lbtn_down:
            self._drag_had_lbutton = True
            try:
                self._resize_watchdog_id = self.root.after(150, self._check_resize_watchdog)
            except Exception:
                pass
            return

        if (not self._in_native_sizemove) or self._drag_had_lbutton:
            self._in_native_sizemove = False
            self._native_exit_pending = False
            self._drag_had_lbutton = False
            self._finish_window_resize(force_redraw=True)
        else:
            try:
                self._resize_watchdog_id = self.root.after(150, self._check_resize_watchdog)
            except Exception:
                pass

    def _force_win32_repaint(self):
        if sys.platform != "win32" or _WIN_USER32 is None:
            return
        try:
            rdw_flags = 0x0001 | 0x0004 | 0x0080 | 0x0100  # RDW_INVALIDATE | RDW_ERASE | RDW_ALLCHILDREN | RDW_UPDATENOW
            hwnd_f = getattr(self, "_wndproc_hwnd", 0)
            if not hwnd_f:
                f_str = self.root.wm_frame()
                if f_str and f_str != "0x0":
                    hwnd_f = int(f_str, 16)
            if hwnd_f:
                _WIN_USER32.RedrawWindow(hwnd_f, None, None, rdw_flags)
            hwnd_c = self.root.winfo_id()
            if hwnd_c:
                _WIN_USER32.RedrawWindow(hwnd_c, None, None, rdw_flags)
        except Exception:
            pass

    def _install_resize_wndproc_hook(self):
        if sys.platform != "win32" or _WIN_USER32 is None or _WIN_EVENT_PROC is None or _WIN_KERNEL32 is None:
            return
        try:
            if not self.root.winfo_exists():
                return
            f_str = self.root.wm_frame()
            hwnd = int(f_str, 16) if (f_str and f_str != "0x0") else _WIN_USER32.GetParent(self.root.winfo_id())
            if not hwnd or not _WIN_USER32.IsWindow(hwnd):
                return
            if self._wndproc_hwnd == hwnd and self._orig_wndproc:
                return
            self._uninstall_resize_wndproc_hook()

            ev_start = 0x000A  # EVENT_SYSTEM_MOVESIZESTART (matches WM_ENTERSIZEMOVE)
            ev_end = 0x000B    # EVENT_SYSTEM_MOVESIZEEND (matches WM_EXITSIZEMOVE)
            app_ref = self

            # Pure Python flag writes ONLY: never call Tk/Tcl APIs directly from a WinEvent callback
            def _on_win_event(hook_handle, event_id, ev_hwnd, id_obj, id_child, ev_tid, ev_time):
                if ev_hwnd != hwnd:
                    return
                if event_id == ev_start:
                    app_ref._in_native_sizemove = True
                    app_ref._native_exit_pending = False
                    app_ref._last_configure_ts = time.monotonic()
                elif event_id == ev_end:
                    if app_ref._in_native_sizemove:
                        app_ref._native_exit_pending = True
                    app_ref._in_native_sizemove = False

            cb = _WIN_EVENT_PROC(_on_win_event)
            pid = _WIN_KERNEL32.GetCurrentProcessId()
            tid = _WIN_KERNEL32.GetCurrentThreadId()
            hook = _WIN_USER32.SetWinEventHook(ev_start, ev_end, None, cb, pid, tid, 0x0000)
            if hook:
                self._wndproc_cb = cb
                self._orig_wndproc = hook
                self._wndproc_hwnd = hwnd
        except Exception:
            pass

    def _uninstall_resize_wndproc_hook(self):
        if sys.platform != "win32" or _WIN_USER32 is None:
            return
        hook = getattr(self, "_orig_wndproc", None)
        if hook:
            try:
                _WIN_USER32.UnhookWinEvent(hook)
            except Exception:
                pass
        self._wndproc_hwnd = 0
        self._orig_wndproc = None
        self._wndproc_cb = None

    def _on_native_exitsizemove(self):
        if self._in_native_sizemove:
            return
        self._native_exit_pending = False
        self._native_exit_ts = time.monotonic()
        try:
            if not self.root.winfo_exists():
                return
            rw = self.root.winfo_width()
            rh = self.root.winfo_height()
            if rw > 1 and rh > 1:
                self._last_root_dims = (rw, rh)
        except Exception:
            pass
        self._finish_window_resize(force_redraw=True)

    def _on_root_destroy(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.root:
            return
        was_shutting_down = getattr(self, "_shutting_down", False)
        self._shutting_down = True
        self._is_destroyed = True
        if hasattr(self, "stop_events"):
            for ev in list(self.stop_events.values()):
                try:
                    ev.set()
                except Exception:
                    pass
        if not was_shutting_down:
            threads_to_join = set()
            if hasattr(self, "active_threads"):
                threads_to_join.update(t for t in self.active_threads.values() if t is not None)
            if hasattr(self, "_live_worker_threads"):
                with self._task_ctrl_lock:
                    threads_to_join.update(self._live_worker_threads)
            for th in list(threads_to_join):
                try:
                    if th is not None and th.is_alive() and th is not threading.current_thread():
                        th.join(timeout=1.5)
                except Exception:
                    pass
            self._persist_queue(force=True)
        self._cancel_resize_settle()
        self._cancel_resize_watchdog()
        self._cancel_resize_poll()
        self._cancel_sidebar_anim()
        if hasattr(self, "_cancel_details_animations"):
            try:
                self._cancel_details_animations(commit=False)
            except Exception:
                pass
        if hasattr(self, "engine") and hasattr(self.engine, "close"):
            try:
                self.engine.close()
            except Exception:
                pass
        for attr in ("_tick_ui_id", "_clipboard_after_id", "_complete_wait_after_id", "_resize_glass_sync_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            AmbientMeshEngine.get_shared().stop_animation(getattr(self, "_bg_canvas", None))
        except Exception:
            pass
        for child_attr in ("tree", "details_panel"):
            child = getattr(self, child_attr, None)
            if child is not None and hasattr(child, "cancel_timers"):
                try:
                    child.cancel_timers()
                except Exception:
                    pass
        srv = getattr(self, "server", None)
        if srv is not None:
            try:
                srv.stop()
            except Exception:
                pass
            self.server = None
        tray = getattr(self, "tray_icon", None)
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
            self.tray_icon = None
        if hasattr(self, "_complete_queue"):
            self._complete_queue.clear()
        if hasattr(self, "_main_cb_queue"):
            with self._main_cb_lock:
                self._main_cb_queue.clear()
        self._uninstall_resize_wndproc_hook()
        drain_deferred_tk_gc()

    def _arm_resize_overlay(self, attempt: int = 0):
        try:
            if not self.root.winfo_exists():
                return
            state = self.root.state()
            if state not in ("withdrawn", "iconic"):
                mapped = bool(self.root.winfo_ismapped())
                rw = self.root.winfo_width()
                sb_h = self.statusbar_container.winfo_height() if hasattr(self, "statusbar_container") else 28
                if (not mapped or rw <= 1 or sb_h < 20) and attempt < 25:
                    if attempt < 15:
                        self.root.after_idle(lambda a=attempt + 1: self._arm_resize_overlay(a))
                    else:
                        self.root.after(20, lambda a=attempt + 1: self._arm_resize_overlay(a))
                    return
            w = self.root.winfo_width()
            h = self.root.winfo_height()
            if w > 1 and h > 1:
                self._last_root_dims = (w, h)
            self._install_resize_wndproc_hook()
        except Exception:
            pass
        self._resize_overlay_armed = True

    def _on_root_configure(self, event=None):
        if event is None or getattr(event, "widget", None) is not self.root:
            return
        w = int(getattr(event, "width", 0) or 0)
        h = int(getattr(event, "height", 0) or 0)
        if w <= 1 or h <= 1:
            return
        try:
            cur_win_state = self.root.state()
            if cur_win_state == "iconic":
                return
        except Exception:
            cur_win_state = "normal"
        prev_win_state = getattr(self, "_last_win_state", cur_win_state)
        self._last_win_state = cur_win_state
        state_transitioned = cur_win_state != prev_win_state
        dims = (w, h)
        if not getattr(self, "_resize_overlay_armed", False):
            self._last_root_dims = dims
            self._adapt_window_density(h)
            return
        if self._last_root_dims is None:
            self._last_root_dims = dims
            return
        if dims == self._last_root_dims:
            return
        now_cfg = time.monotonic()
        just_exited_native = (not self._in_native_sizemove) and (
            (now_cfg - float(getattr(self, "_native_exit_ts", 0.0) or 0.0)) < 0.18
        )
        if just_exited_native:
            try:
                cur_actual = (self.root.winfo_width(), self.root.winfo_height())
                if dims != cur_actual and cur_actual == self._last_root_dims:
                    return
            except Exception:
                pass
        self._last_root_dims = dims
        self._last_configure_ts = now_cfg
        if state_transitioned:
            self._state_transition_ts = self._last_configure_ts
        in_zoom_restore = (self._last_configure_ts - float(getattr(self, "_state_transition_ts", 0.0) or 0.0)) < 0.32
        if self._in_native_sizemove and self._is_lbutton_down():
            self._drag_had_lbutton = True

        self.root._window_resizing = True  # type: ignore[attr-defined]
        if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
            self.tree.set_resizing(True, resume_shimmer=False)
        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None:
            try:
                ov_res.begin_or_update(w, h)
            except Exception:
                pass
        self._cancel_resize_settle()
        if not self._in_native_sizemove and getattr(self, "_native_exit_pending", False):
            self._native_exit_pending = False
            try:
                self._resize_settle_id = self.root.after(0, self._on_native_exitsizemove)
            except Exception:
                pass
        elif not self._in_native_sizemove:
            settle_delay = 40 if in_zoom_restore else 125
            self._resize_settle_id = self.root.after(settle_delay, self._finish_window_resize)
        else:
            self._schedule_resize_exit_poll()
        self._schedule_resize_watchdog()

    def _finish_window_resize(self, force_redraw: bool = True):
        self._cancel_resize_settle()
        self._cancel_resize_watchdog()
        self._cancel_resize_poll()
        self._native_exit_pending = False
        viewable = False
        try:
            state = self.root.state()
            viewable = state not in ("iconic", "withdrawn") and bool(self.root.winfo_viewable())
        except Exception:
            viewable = False

        ov_res = getattr(self, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            ov_res.finish(restore_ui=bool(force_redraw and viewable), resume_shimmer=viewable)
            return

        try:
            self.root._window_resizing = False  # type: ignore[attr-defined]
        except Exception:
            pass

        if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
            try:
                self.tree.set_resizing(False, resume_shimmer=viewable)
            except Exception:
                pass

        if force_redraw and viewable:
            try:
                self._adapt_window_density(self.root.winfo_height())
                self._refresh_sidebar_glass(force=False)
                self._refresh_right_glass(force=False)
                if hasattr(self, "stat_bar") and hasattr(self.stat_bar, "_redraw_fg"):
                    self.stat_bar._redraw_fg(force=False)
                self.root.update_idletasks()
                self._force_win32_repaint()
            except Exception:
                pass

    def _on_root_unmap(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.root:
            return
        try:
            state = self.root.state()
        except Exception:
            state = "normal"
        if state in ("iconic", "withdrawn"):
            self._in_native_sizemove = False
            self._native_exit_pending = False
            self._drag_had_lbutton = False
            self._cancel_resize_settle()
            self._cancel_resize_watchdog()
            self._cancel_resize_poll()
            ov_res = getattr(self, "_resize_overlay", None)
            if ov_res is not None and ov_res.active:
                ov_res.finish(restore_ui=False, resume_shimmer=False)
            if hasattr(self, "_cancel_details_animations"):
                self._cancel_details_animations(commit=True)
            try:
                self.root._window_resizing = False  # type: ignore[attr-defined]
            except Exception:
                pass
            if hasattr(self, "tree") and hasattr(self.tree, "set_resizing"):
                self.tree.set_resizing(False, resume_shimmer=False)

    def _on_root_map(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self.root:
            return
        self._install_resize_wndproc_hook()
        self._finish_window_resize(force_redraw=True)
        if hasattr(self, "tree") and hasattr(self.tree, "resume_shimmer"):
            self.tree.resume_shimmer()

    def _on_paned_container_resize(self, cw: int, ch: int):
        ov = getattr(self, "_transition_overlay", None)
        if ov is not None and ov.active and (cw, ch) != ov.anim_dims:
            self._apply_sidebar_compact_immediate()
        ov_det = getattr(self, "_details_overlay", None)
        if ov_det is not None and ov_det.active:
            try:
                cur_win = (int(self.root.winfo_width() or 0), int(self.root.winfo_height() or 0))
            except Exception:
                cur_win = ov_det.dims
            if cur_win != ov_det.dims:
                self._cancel_details_animations(commit=True)
        if _is_window_resizing(self.root):
            self._last_paned_dims = (cw, ch)
            return
        if not getattr(self.root, "_sidebar_animating", False):
            prev = getattr(self, "_last_paned_dims", None)
            if prev != (cw, ch):
                self._last_paned_dims = (cw, ch)
                if getattr(self, "_resize_glass_sync_id", None) is not None:
                    try:
                        self.root.after_cancel(self._resize_glass_sync_id)
                    except Exception:
                        pass
                self._resize_glass_sync_id = self.root.after_idle(self._sync_glass_after_resize)

    def _sync_glass_after_resize(self):
        self._resize_glass_sync_id = None
        if getattr(self.root, "_sidebar_animating", False) or _is_window_resizing(self.root):
            return
        try:
            self._sync_contextual_toolbar_spacing()
            self._refresh_sidebar_glass(force=False)
            self._refresh_right_glass(force=False)
        except Exception:
            pass

    def _commit_sidebar_real_layout(self, show_sidebar: bool, target_w: int):
        """Update the underlying permanent place()-managed panes cleanly (behind any active overlay)."""
        self.paned.set_sidebar(visible=show_sidebar, width=target_w)
        if show_sidebar:
            self._apply_sidebar_layout(initial_fade=None)
        else:
            self._set_sidebar_content_fade(None, redraw=False)
            self._flush_paned_geometry()
            self._refresh_right_glass()
            try:
                if hasattr(self, "tree") and hasattr(self.tree, "viewport"):
                    dims = (self.tree.viewport.winfo_width(), self.tree.viewport.winfo_height())
                    if dims != getattr(self.tree, "_last_resize_dims", None):
                        self.tree._on_resize()
                self.root.update_idletasks()
            except Exception:
                pass

    def toggle_sidebar_compact(self):
        """Toggle between expanded sidebar with labels and compact sidebar with icons and phone notification badges."""
        self.sidebar_compact = not self.sidebar_compact
        self._apply_sidebar_compact_state(animated=True)

    def _run_overlay_transition(
        self,
        mode: str,
        duration: float,
        start_sb_x: int,
        start_sb_w: int,
        start_fade: float,
        start_compact: bool,
        target_sb_x: int,
        target_sb_w: int,
        target_compact: bool,
        target_visible: bool,
        gen: int,
    ) -> bool:
        det_ov = getattr(self, "_details_overlay", None)
        if det_ov is not None and det_ov.active:
            self._cancel_details_animations(commit=True)
        ov = getattr(self, "_transition_overlay", None)
        if ov is None or not ov.begin(
            mode=mode,
            start_sb_x=start_sb_x,
            start_sb_w=start_sb_w,
            start_fade=start_fade,
            start_compact=start_compact,
            target_sb_w=target_sb_w,
            target_visible=target_visible,
        ):
            return False

        # Drain Frame 0 upload before starting the wall-clock easing timer so frame 1 doesn't jump
        _drain_window_paint(self.root)
        start_t = time.perf_counter()
        going_compact = target_compact and (not start_compact) and (mode == "compact")
        going_expanded = (not target_compact) and start_compact and (mode == "compact")

        def _step():
            if getattr(self, "_sidebar_anim_gen", 0) != gen or not self.root.winfo_exists():
                return
            self._sidebar_anim_id = None
            t = min(1.0, (time.perf_counter() - start_t) / duration)
            ease = 0.5 * (1.0 - math.cos(math.pi * t))
            cur_x = int(round(start_sb_x + (target_sb_x - start_sb_x) * ease))
            cur_w = int(round(start_sb_w + (target_sb_w - start_sb_w) * ease))

            if going_compact:
                if t < 0.36 and cur_w > 155:
                    inner_c = False
                    fade_v = max(0.0, 1.0 - (t / 0.36))
                else:
                    inner_c = True
                    fade_v = max(0.0, min(1.0, (t - 0.45) / 0.55))
            elif going_expanded:
                if t < 0.34 or cur_w < 130:
                    inner_c = True
                    fade_v = max(0.0, 1.0 - (t / 0.28))
                else:
                    inner_c = False
                    fade_v = max(0.0, min(1.0, (t - 0.36) / 0.64))
            else:
                inner_c = target_compact
                fade_v = 1.0 if mode == "visibility" else (start_fade + (1.0 - start_fade) * ease)

            try:
                if t >= 1.0:
                    ov.render(target_sb_x, target_sb_w, 1.0, target_compact)
                    _drain_window_paint(self.root)
                    self._commit_sidebar_real_layout(show_sidebar=target_visible, target_w=target_sb_w)
                    tk.Misc.lift(ov.canvas)
                    _drain_window_paint(self.root)
                    ov.hide()
                    self._end_slide_modes(redraw=False)
                    _drain_window_paint(self.root)
                    return

                ov.render(cur_x, cur_w, fade_v, inner_c)
                tk.Misc.lift(ov.canvas)
                _drain_window_paint(self.root)
                self._sidebar_anim_id = self.root.after(1, _step)
            except Exception:
                try:
                    ov.hide()
                    self._end_slide_modes(redraw=False)
                    self._commit_sidebar_real_layout(show_sidebar=target_visible, target_w=target_sb_w)
                except Exception:
                    pass

        self._sidebar_anim_id = self.root.after(1, _step)
        return True

    def _apply_sidebar_compact_state(self, animated: bool = True):
        ov = getattr(self, "_transition_overlay", None)
        was_ov = bool(ov is not None and ov.active)
        cur_x = ov.cur_sb_x if was_ov else 0
        cur_w = ov.cur_sb_w if was_ov else None
        cur_fade = ov.cur_fade if was_ov else 1.0
        cur_compact = ov.cur_compact if was_ov else (not self.sidebar_compact)

        gen = self._cancel_sidebar_anim()
        if not animated or os.environ.get("PYTEST_CURRENT_TEST") or is_reduced_motion() or not self.sidebar_visible:
            self._apply_sidebar_compact_immediate()
            return

        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED
        if cur_w is None:
            try:
                cur_w = self.sidebar_frame.winfo_width()
                if cur_w < SIDEBAR_WIDTH_COMPACT or cur_w > SIDEBAR_WIDTH_EXPANDED:
                    cur_w = SIDEBAR_WIDTH_EXPANDED if self.sidebar_compact else SIDEBAR_WIDTH_COMPACT
            except Exception:
                cur_w = SIDEBAR_WIDTH_EXPANDED if self.sidebar_compact else SIDEBAR_WIDTH_COMPACT

        if not self._run_overlay_transition(
            mode="compact",
            duration=0.25,
            start_sb_x=cur_x,
            start_sb_w=cur_w,
            start_fade=cur_fade,
            start_compact=cur_compact,
            target_sb_x=0,
            target_sb_w=target_w,
            target_compact=self.sidebar_compact,
            target_visible=True,
            gen=gen,
        ):
            self._apply_sidebar_compact_immediate()

    def _apply_sidebar_compact_immediate(self):
        self._cancel_sidebar_anim()
        ov = getattr(self, "_transition_overlay", None)
        if ov is not None and ov.active:
            ov.hide()
        self._end_slide_modes(redraw=False)
        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED
        self._commit_sidebar_real_layout(show_sidebar=self.sidebar_visible, target_w=target_w)

    def toggle_sidebar(self):
        ov = getattr(self, "_transition_overlay", None)
        was_ov = bool(ov is not None and ov.active)
        cur_x = ov.cur_sb_x if was_ov else None
        cur_w = ov.cur_sb_w if was_ov else None
        cur_fade = ov.cur_fade if was_ov else 1.0
        cur_compact = ov.cur_compact if was_ov else self.sidebar_compact

        gen = self._cancel_sidebar_anim()
        immediate = bool(os.environ.get("PYTEST_CURRENT_TEST") or is_reduced_motion())
        target_w = SIDEBAR_WIDTH_COMPACT if self.sidebar_compact else SIDEBAR_WIDTH_EXPANDED

        if self.sidebar_visible:
            self.sidebar_visible = False
            if immediate:
                if ov is not None and ov.active:
                    ov.hide()
                self._commit_sidebar_real_layout(show_sidebar=False, target_w=target_w)
                return

            start_x = cur_x if cur_x is not None else 0
            start_w = cur_w if cur_w is not None else target_w
            if not self._run_overlay_transition(
                mode="visibility",
                duration=0.24,
                start_sb_x=start_x,
                start_sb_w=start_w,
                start_fade=cur_fade,
                start_compact=cur_compact,
                target_sb_x=-(target_w + 16),
                target_sb_w=target_w,
                target_compact=self.sidebar_compact,
                target_visible=False,
                gen=gen,
            ):
                self._commit_sidebar_real_layout(show_sidebar=False, target_w=target_w)
        else:
            self.sidebar_visible = True
            if immediate:
                if ov is not None and ov.active:
                    ov.hide()
                self.sidebar_frame.configure(width=target_w)
                self._commit_sidebar_real_layout(show_sidebar=True, target_w=target_w)
                return

            start_x = cur_x if cur_x is not None else -(target_w + 16)
            start_w = cur_w if cur_w is not None else target_w
            if not self._run_overlay_transition(
                mode="visibility",
                duration=0.24,
                start_sb_x=start_x,
                start_sb_w=start_w,
                start_fade=cur_fade,
                start_compact=cur_compact,
                target_sb_x=0,
                target_sb_w=target_w,
                target_compact=self.sidebar_compact,
                target_visible=True,
                gen=gen,
            ):
                self._commit_sidebar_real_layout(show_sidebar=True, target_w=target_w)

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
            if hasattr(self, "lbl_resume_notice") and getattr(self, "_resume_notice_raw", None):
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

    def check_for_updates(self):
        messagebox.showinfo(
            tr("update_dialog_title"),
            tr("update_dialog_body"),
        )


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
