"""Central slot scheduler, task lifecycle, download worker thread, and main-thread callback queue mixin for JPDApp."""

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


class _SchedulerWorkerMixin:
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

            from jpd_core.stream_fragment import (
                build_ytdlp_format_opts,
                is_stream_video_url,
                resolve_ffmpeg_executable,
            )

            is_stream_site = bool(
                getattr(task, "is_stream", False)
                or is_stream_video_url(stream_url, referer)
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

                    extra_hdrs = self.task_headers.get(task_id, {}) if hasattr(self, "task_headers") else {}
                    headers = {
                        "User-Agent": extra_hdrs.get(
                            "User-Agent",
                            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
                        ),
                        "Referer": (
                            referer
                            if referer
                            else ("https://www.tiktok.com/" if "tiktok.com" in stream_url else "https://www.google.com/")
                        ),
                    }
                    if extra_hdrs.get("Cookie"):
                        headers["Cookie"] = extra_hdrs["Cookie"]

                    ffmpeg_exe = resolve_ffmpeg_executable()
                    needs_hd_mux = any(
                        d in stream_url.lower()
                        for d in ("youtube.com", "youtu.be", ".m3u8", ".mpd")
                    )
                    ff_env_disabled = (os.environ.get("JPD_FFMPEG_PATH") or "").strip().lower() in (
                        "none",
                        "0",
                        "false",
                        "disabled",
                    )
                    if (
                        ffmpeg_exe is None
                        and needs_hd_mux
                        and not ff_env_disabled
                        and not os.environ.get("PYTEST_CURRENT_TEST")
                    ):
                        try:
                            from jpd_core.ffmpeg_manager import download_lgpl_ffmpeg

                            notice_cb(tr("notice_downloading_ffmpeg"))
                            ffmpeg_exe = download_lgpl_ffmpeg(cancel_event=stop_event)
                            notice_cb(tr("notice_ffmpeg_ready"))
                        except InterruptedError:
                            raise DownloadAborted("Download stopped by user")
                        except Exception as ff_exc:
                            logger.warning("On-demand FFmpeg download failed (%s); falling back to single-file MP4", ff_exc)
                            ffmpeg_exe = None
                    fmt_opts = build_ytdlp_format_opts(ffmpeg_exe)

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
                            # Version-guarded 4x fragment concurrency (falls back to 1 when yt-dlp is outside tested range)
                            "concurrent_fragment_downloads": frag_concurrency,
                            "socket_timeout": min(float(_req_to[1]), max(2.0, drain_timeout_s + 1.5)),
                            "buffersize": 1024 * 64,
                            "progress_hooks": [ydl_hook],
                            "postprocessor_hooks": [ydl_pp_hook],
                            "quiet": True,
                            "no_warnings": True,
                        }
                        opts_out.update(fmt_opts)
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

            # Notify system tray if download notifications are enabled (even when complete dialog is disabled)
            if (
                hasattr(self, "tray_icon")
                and self.tray_icon
                and hasattr(self.tray_icon, "notify")
                and (not hasattr(self.settings, "get_notify_download_events") or self.settings.get_notify_download_events())
            ):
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
            if getattr(self, "_pending_update_installer_path", None):
                try:
                    self.root.after(1200, self._maybe_apply_pending_update)
                except Exception:
                    pass
        self._post_to_main(show_complete)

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

