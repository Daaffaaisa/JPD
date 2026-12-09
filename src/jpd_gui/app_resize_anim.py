"""Win32 SC_SIZE modal resize hook, watchdog, sidebar collapse/expand, and Details panel animation mixin for JPDApp."""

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


class _ResizeAnimationMixin:
    def _apply_initial_sash(self):
        try:
            s = getattr(self, "_dpi_scale", 1.0)
            target = get_sidebar_width_compact(s) if getattr(self, "sidebar_compact", False) else get_sidebar_width_expanded(s)
            self.paned.paneconfig(self.sidebar_frame, minsize=target)
            self.paned.sash_place(0, target, 0)
            self.sidebar_frame.configure(width=target)
            self._adapt_window_density(self.root.winfo_height())
        except Exception:
            pass

    def _compute_details_env(self) -> tuple[bool, int]:
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        cw = self.paned.container.winfo_width() if hasattr(self, "paned") else 0
        ch = self.paned.container.winfo_height() if hasattr(self, "paned") else 0
        if cw < 120:
            try:
                rw = int(self.root.winfo_width() or sp(1280))
            except Exception:
                rw = sp(1280)
            cw = max(120, (rw if rw > 100 else sp(1280)) - sp(32))
        if ch < 120:
            try:
                rh = int(self.root.winfo_height() or sp(800))
            except Exception:
                rh = sp(800)
            ch = max(120, (rh if rh > 100 else sp(800)) - sp(57))
        try:
            win_w = int(self.root.winfo_width())
        except Exception:
            win_w = 0
        try:
            win_h = int(self.root.winfo_height())
        except Exception:
            win_h = 0
        if win_w <= 100:
            win_w = cw + sp(32)
        if win_h <= 100:
            win_h = ch + sp(57)
        sb_vis = bool(getattr(self, "sidebar_visible", True))
        sb_w = get_sidebar_width_compact(s) if getattr(self, "sidebar_compact", False) else get_sidebar_width_expanded(s)
        det_req = self.details_panel.target_width if getattr(self, "details_panel", None) is not None else 0
        dm_open = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=get_details_panel_width(s),
            scale=s,
        )
        dm_cur = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=cw,
            ch=ch,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_req,
            scale=s,
        )
        return bool(dm_open["overlay"]), int(dm_cur["center_w"])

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
        s = getattr(self, "_dpi_scale", 1.0)
        ov_sb = getattr(self, "_transition_overlay", None)
        if ov_sb is None or not ov_sb.active:
            self.paned._manual_layout = False
        end_w = get_details_panel_width(s) if target_open else 0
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
                det_w_full = get_details_panel_width(getattr(self, "_dpi_scale", 1.0))
                panel.target_width = det_w_full
                panel.set_visual_state(
                    snap=cur_snap,
                    width=det_w_full,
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
        det_w_full = get_details_panel_width(getattr(self, "_dpi_scale", 1.0))
        start_w = max(0, int(panel.cur_width))
        end_w = det_w_full if target_open else 0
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
            cur_w = max(0, min(det_w_full, int(round(start_w + (end_w - start_w) * ease))))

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

    def _on_sidebar_bottom_configure(self, width: int, height: Optional[int] = None):
        _apply_canvas_glass_backdrop(self.sidebar_bottom, tint_rgba=GLASS_FILL_RGBA)
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        if not self.sidebar_compact and width >= sp(120):
            h = height if (height is not None and height >= sp(36)) else (self.sidebar_bottom.winfo_height() or sp(82))
            dims = (width, max(sp(48), h))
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
        s = getattr(self, "_dpi_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        target_w = get_sidebar_width_compact(s) if self.sidebar_compact else get_sidebar_width_expanded(s)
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
                self.btn_compact_folder.place(x=sp(6), y=sp(20), width=sp(34), height=sp(34))
                self.btn_hamburger.place(x=sp(8), y=sp(2), width=sp(30), height=sp(22))
            except Exception:
                pass
            for item in self.sidebar_items.values():
                item.set_compact(True, redraw=False)
        else:
            try:
                self.btn_compact_folder.place_forget()
                self.btn_compact_folder.configure(takefocus=False)
                self.storage_card.btn_open.configure(takefocus=True)
                inner_w = max(sp(140), target_w - sp(16))
                self.btn_hamburger.place(x=max(sp(4), inner_w - sp(28)), y=sp(2), width=sp(24), height=sp(22))
                self.lbl_sec_pustaka.place(x=sp(12), y=sp(13))
                self.lbl_sec_kategori.place(x=sp(10), y=sp(12))
                bot_h = sp(56) if getattr(self, "_sidebar_compact_rows", False) else sp(82)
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

        s = getattr(self, "_dpi_scale", 1.0)
        sb_cmp_w = get_sidebar_width_compact(s)
        sb_exp_w = get_sidebar_width_expanded(s)
        target_w = sb_cmp_w if self.sidebar_compact else sb_exp_w
        if cur_w is None:
            try:
                cur_w = self.sidebar_frame.winfo_width()
                if cur_w < sb_cmp_w or cur_w > sb_exp_w:
                    cur_w = sb_exp_w if self.sidebar_compact else sb_cmp_w
            except Exception:
                cur_w = sb_exp_w if self.sidebar_compact else sb_cmp_w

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
        s = getattr(self, "_dpi_scale", 1.0)
        target_w = get_sidebar_width_compact(s) if self.sidebar_compact else get_sidebar_width_expanded(s)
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
        s = getattr(self, "_dpi_scale", 1.0)
        target_w = get_sidebar_width_compact(s) if self.sidebar_compact else get_sidebar_width_expanded(s)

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

