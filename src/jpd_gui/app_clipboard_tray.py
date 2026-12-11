"""Clipboard monitor and system tray / window shutdown lifecycle mixin for JPDApp."""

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


class _ClipboardTrayMixin:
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
                pystray.MenuItem(tr("tray_check_updates"), lambda icon, item: self.root.after(0, self.check_for_updates)),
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
            from PIL import Image, IcoImagePlugin  # noqa: F401 - register ICO codec without full Image.init() (avoids loading 8MB _avif/_webp)

            Image.preinit()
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
                if getattr(self, "_startup_onboarding_pending", False) and not os.environ.get("PYTEST_CURRENT_TEST"):
                    try:
                        self.root.after(250, self._maybe_show_startup_onboarding)
                    except Exception:
                        pass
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
                if not os.environ.get("PYTEST_CURRENT_TEST") and hasattr(self, "_maybe_trigger_tray_restore_update_check"):
                    try:
                        self._maybe_trigger_tray_restore_update_check()
                    except Exception:
                        pass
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
            if (
                hasattr(self, "tray_icon")
                and self.tray_icon
                and hasattr(self.tray_icon, "notify")
                and (not hasattr(self.settings, "get_notify_system_tray") or self.settings.get_notify_system_tray())
            ):
                try:
                    self.tray_icon.notify(tr("tray_notify_minimized"), "Just Press Download")
                except Exception:
                    pass
            self.root.after(150, self._trim_memory_if_idle)
        except Exception:
            pass

    def _trim_memory_if_idle(self):
        """Releases redundant PIL bitmap caches and cyclic Python objects via GC when in tray or idle."""
        try:
            if hasattr(self, "queue"):
                active = any(
                    t.status in (TaskStatus.DOWNLOADING, TaskStatus.QUEUED)
                    for t in self.queue.list_tasks()
                )
                if active:
                    return

            aggressive = bool(getattr(self, "_minimized_to_tray", False))
            try:
                AmbientMeshEngine.get_shared().trim_caches(aggressive=aggressive)
            except Exception:
                pass
            if aggressive:
                ov_r = getattr(self, "_resize_overlay", None)
                if ov_r is not None and not getattr(ov_r, "active", False):
                    try:
                        ov_r._rim_masters.clear()
                    except Exception:
                        pass

            import gc
            gc.collect()
            drain_deferred_tk_gc()

            # Reclaim idle physical working-set pages back to Windows on demand
            # (standard Win32 SetProcessWorkingSetSize(-1, -1); zero impact on downloads or responsiveness).
            if sys.platform == "win32" and not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    import ctypes
                    from ctypes import wintypes

                    kernel32 = ctypes.WinDLL("kernel32", use_last_error=False)
                    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
                    kernel32.SetProcessWorkingSetSize.argtypes = [
                        wintypes.HANDLE,
                        ctypes.c_size_t,
                        ctypes.c_size_t,
                    ]
                    kernel32.SetProcessWorkingSetSize.restype = wintypes.BOOL
                    h_proc = kernel32.GetCurrentProcess()
                    kernel32.SetProcessWorkingSetSize(h_proc, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
                except Exception:
                    pass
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
        if hasattr(self, "_cancel_scheduled_update_check"):
            try:
                self._cancel_scheduled_update_check()
            except Exception:
                pass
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

