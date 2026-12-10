"""Full-window high-FPS resize compositor overlay sharing single-source painting with table & details."""

from __future__ import annotations

import math
import os
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Any, Optional

from jpd_gui.details_panel import (
    DETAILS_CENTER_MIN_W,
    DETAILS_DOCK_MIN_WIN_W,
    DETAILS_PANEL_WIDTH,
    build_details_snapshot,
    paint_details_surface,
    render_details_bitmaps,
)
from jpd_gui.glass_surface import (
    _capture_root_client_pil,
    _drain_window_paint,
    _get_rounded_alpha_mask,
    _render_button_rgba_fallback,
    _render_panel_glass_bg,
)
from jpd_gui.i18n import tr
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
    get_sidebar_width_compact,
    get_sidebar_width_expanded,
    scale_dim,
)
from jpd_gui.settings import settings
from jpd_gui.theme import (
    AmbientMeshEngine,
    FONT_BODY,
    FONT_CODE,
    FONT_DISPLAY,
    FONT_FAMILY,
    FONT_HEADING,
    FONT_SMALL,
    FONT_TITLE,
    GLASS_BORDER_RGBA,
    GLASS_FILL_RGBA,
    RADIUS_BTN,
    RADIUS_LG,
    RADIUS_MD,
    RADIUS_PANEL,
    RADIUS_SM,
    RADIUS_XL,
    SUNKEN_SURFACE_RGBA,
    TABLE_SURFACE_RGBA,
    THEME,
    draw_liquid_glass_panel,
    draw_round_rectangle,
    get_hd_icon_image,
    get_widget_root_coords,
    get_window_dpi,
    interpolate_color,
    is_opaque_mode,
    is_reduced_motion,
    render_button_rgba,
    round_rectangle_points,
    scale_px,
)


class _WindowResizeOverlay:
    """High-FPS single-Canvas live resize compositor (Option B) used during active window drag.

    Captures settled controls once via Win32 PrintWindow with 4x SSAA rounded alpha masks
    (and 3-slice stretch for Search), invokes GlassTableView.paint_overlay_table and
    TransferStripPanel helpers as single sources of truth, uses actual panel heights so mesh
    crops match settled backdrops, and stays live during long drags via sync_live().
    """

    def __init__(
        self,
        app: "JPDApp",
        canvas: Optional[tk.Canvas] = None,
        right_only: bool = False,
        skip_canvas_resize: bool = False,
    ):
        self.app = app
        self.canvas = canvas if canvas is not None else tk.Canvas(app.root, bg=THEME["bg_dark"], highlightthickness=0, bd=0)
        self._right_only: bool = bool(right_only)
        self._skip_canvas_resize: bool = bool(skip_canvas_resize)
        self._pre_det_pil: Any = None
        self._pre_det_photo: Any = None
        self.active: bool = False
        self._snap: dict[str, Any] = {}
        self._items: dict[str, Any] = {}
        self._tbl_ov_state: dict[str, Any] = {}
        self._det_ov_state: dict[str, Any] = {}
        self._det_cur_overlay: bool = False
        self._nav_pool: list[dict[str, Any]] = []
        self._photos: dict[str, Any] = {}
        self._backdrop_photos: dict[tuple[Any, ...], Any] = {}
        self._crop_pils: dict[str, Any] = {}
        self._crop_sigs: dict[str, Any] = {}
        self._dyn_btn_photos: dict[tuple[Any, ...], Any] = {}
        self._spark_cache: dict[tuple[Any, ...], Any] = {}
        self._rim_masters: dict[str, Any] = {}
        self._rim_cache: dict[tuple[str, int], Any] = {}
        self._perm_cut: Any = None
        self._perm_cut_det_ov: Any = None
        self._perm_cut_opaque: Any = None
        self._bg_caps: dict[str, Any] = {}
        self._fonts: dict[Any, tkfont.Font] = {}
        self._raw_measure: dict[tuple[str, Any], int] = {}
        self._fit_cache: dict[tuple[Any, ...], str] = {}
        self._last_dims: tuple[int, int] = (0, 0)
        self._dpi: int = 96

    def _font(self, spec: Any) -> tkfont.Font:
        f = self._fonts.get(spec)
        if f is None:
            f = tkfont.Font(root=self.canvas, font=spec)
            self._fonts[spec] = f
        return f

    def _measure_raw(self, text: str, spec: Any) -> int:
        rk = (text, spec)
        v = self._raw_measure.get(rk)
        if v is None:
            v = self._font(spec).measure(text)
            self._raw_measure[rk] = v
        return v

    def _fit_text(self, text: str, max_w: int, spec: Any) -> str:
        if max_w <= 8 or not text:
            return ""
        ck = (text, (max_w // 8) * 8, spec)
        hit = self._fit_cache.get(ck)
        if hit is not None:
            return hit
        f = self._font(spec)
        rk = (text, spec)
        raw_w = self._raw_measure.get(rk)
        if raw_w is None:
            raw_w = f.measure(text)
            self._raw_measure[rk] = raw_w
        if raw_w <= max_w:
            res = text
        else:
            ell = "…"
            ell_w = self._measure_raw(ell, spec)
            if max_w < ell_w:
                res = ""
            else:
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if f.measure(text[:mid] + ell) <= max_w:
                        lo = mid
                    else:
                        hi = mid - 1
                res = (text[:lo] + ell) if lo > 0 else ell
        if len(self._fit_cache) > 1024:
            self._fit_cache.clear()
        self._fit_cache[ck] = res
        return res

    def _clip_text_raw(self, text: str, max_w: int, spec: Any) -> str:
        """Clips text without ellipsis to match tk.Entry horizontal clipping."""
        if max_w <= 4 or not text:
            return ""
        ck = ("raw_clip", text, (max_w // 4) * 4, spec)
        hit = self._fit_cache.get(ck)
        if hit is not None:
            return hit
        f = self._font(spec)
        if f.measure(text) <= max_w:
            res = text
        else:
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if f.measure(text[:mid]) <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            res = text[:lo]
        if len(self._fit_cache) > 1024:
            self._fit_cache.clear()
        self._fit_cache[ck] = res
        return res

    def _collect_nav_entries(self) -> list[dict[str, Any]]:
        app = self.app
        nav_entries: list[dict[str, Any]] = []
        lib_keys = ("all", "in_progress", "finished", "failed")
        cat_keys = ("video", "music", "pictures", "programs", "documents", "compressed")
        ordered: list[tuple[str, Any]] = []
        for k in lib_keys:
            if k in app.sidebar_items:
                ordered.append(("item", app.sidebar_items[k]))
        if hasattr(app, "frame_sec_kategori"):
            ordered.append(("sec", app.frame_sec_kategori))
        for k in cat_keys:
            if k in app.sidebar_items:
                ordered.append(("item", app.sidebar_items[k]))
        for kind, widget in ordered:
            if kind == "sec":
                nav_entries.append({
                    "kind": "sec",
                    "text": widget.label_adapter.cget("text") if hasattr(widget, "label_adapter") else tr("sec_categories"),
                    "show_divider": bool(getattr(widget, "show_divider", True)),
                })
            else:
                nav_entries.append({
                    "kind": "item",
                    "key": widget.key,
                    "icon": widget.icon_glyph,
                    "text": widget.raw_text,
                    "count": str(widget.count),
                    "count_num": int(widget.count),
                    "is_active": bool(widget.is_active),
                    "is_hovered": bool(widget.is_hovered),
                })
        return nav_entries

    def _crop_widget_rgba(
        self,
        im_win: Any,
        widget: Optional[tk.Widget],
        radius: int,
        inset: int = 1,
    ) -> tuple[Optional[Any], int, int]:
        if im_win is None or widget is None:
            return None, 0, 0
        try:
            if not widget.winfo_exists() or not widget.winfo_ismapped():
                return None, 0, 0
            tx1, ty1, _, _ = get_widget_root_coords(widget)
            tw = int(widget.winfo_width() or 0)
            th = int(widget.winfo_height() or 0)
            tx2, ty2 = tx1 + tw, ty1 + th
            if 0 <= tx1 and 0 <= ty1 and tw >= 8 and th >= 8 and tx2 <= im_win.width and ty2 <= im_win.height:
                cropped = im_win.crop((tx1, ty1, tx2, ty2)).convert("RGBA")
                cropped.putalpha(_get_rounded_alpha_mask(tw, th, radius, inset=inset))
                return cropped, tw, th
        except Exception:
            pass
        return None, 0, 0

    def _photo_from_pil(self, key: str, pil_im: Any) -> Any:
        from PIL import ImageTk

        ph = ImageTk.PhotoImage(pil_im, master=self.canvas)
        self._photos[key] = ph
        return ph

    def _get_live_btn_photo(
        self,
        key: str,
        w: int,
        h: int,
        radius: int,
        kind: str,
        text: str,
        icon_name: Optional[str],
        state: str,
    ) -> Any:
        sig = (w, h, kind, text, icon_name, state)
        if sig == self._crop_sigs.get(key) and f"btn_{key}" in self._photos:
            return self._photos[f"btn_{key}"]
        dyn_k = (key, *sig, self._dpi)
        cached = self._dyn_btn_photos.get(dyn_k)
        if cached is None:
            from PIL import ImageTk

            pil_im = _render_button_rgba_fallback(w, h, radius, kind, text, icon_name, state=state, dpi=self._dpi)
            pil_im.putalpha(_get_rounded_alpha_mask(w, h, radius, inset=1))
            cached = ImageTk.PhotoImage(pil_im, master=self.canvas)
            if len(self._dyn_btn_photos) > 48:
                self._dyn_btn_photos.pop(next(iter(self._dyn_btn_photos)))
            self._dyn_btn_photos[dyn_k] = cached
        self._photos[f"btn_{key}_dyn"] = cached
        return cached

    def _get_search_mid_photo(self, mid_w: int) -> Optional[Any]:
        mid_col = self._crop_pils.get("search_mid")
        if mid_col is None:
            return None
        mid_w = max(1, int(mid_w))
        k = f"search_mid_{mid_w}"
        ph = self._photos.get(k)
        if ph is not None:
            return ph
        from PIL import Image, ImageTk

        tw = max(1, mid_col.width)
        if tw == 1:
            stretched = mid_col.resize((mid_w, mid_col.height), Image.Resampling.NEAREST)
        else:
            stretched = Image.new("RGBA", (mid_w, mid_col.height))
            for px in range(0, mid_w, tw):
                stretched.paste(mid_col, (px, 0))
            if mid_w > 0 and (mid_w % tw) != 0:
                pass  # Image.paste safely clips past right boundary
        ph = ImageTk.PhotoImage(stretched, master=self.canvas)
        # Keep search mid cache compact
        if len(self._photos) > 96:
            for mk in list(self._photos.keys()):
                if mk.startswith("search_mid_"):
                    self._photos.pop(mk, None)
        self._photos[k] = ph
        return ph

    def _capture_snapshot(
        self,
        win_w: int,
        win_h: int,
        *,
        pre_im_win: Any = None,
        det_override: Optional[tuple[bool, int, dict[str, Any], bool]] = None,
        skip_win_capture: bool = False,
    ):
        app = self.app
        self._dpi = get_window_dpi(app.root)
        s = getattr(app, "_dpi_scale", max(1.0, self._dpi / 96.0))
        self._scale = s
        sp = lambda v: scale_dim(v, s)
        sb_vis = bool(getattr(app, "sidebar_visible", True))
        sb_cmp = bool(getattr(app, "sidebar_compact", False))
        sb_w = (get_sidebar_width_compact(s) if sb_cmp else get_sidebar_width_expanded(s)) if sb_vis else 0
        sb_pad_x, sb_pad_y = app.sidebar_frame._calc_pads(sb_w if sb_vis else get_sidebar_width_expanded(s)) if hasattr(app, "sidebar_frame") else (scale_dim(8, s), scale_dim(10, s))
        tpad = app.table_container._calc_pad() if hasattr(app, "table_container") else 10

        search_query = ""
        search_ph = tr("tb_search_placeholder")
        search_focused = False
        if hasattr(app, "search_entry_capsule"):
            cap = app.search_entry_capsule
            search_query = cap.get().strip()
            search_ph = getattr(cap, "_full_placeholder", search_ph)
            search_focused = bool(getattr(cap, "is_focused", False))

        sb = app.stat_bar
        add_btn = app.btn_add
        opts_btn = app.btn_opts
        p_btn = app.btn_toggle_pause_resume
        d_btn = app.btn_delete
        c_btn = app.btn_clean
        sa_btn = getattr(app, "btn_start_all_queued", None)

        def _btn_dims(btn: Optional[tk.Widget], fw: int, fh: int) -> tuple[int, int]:
            if btn is None:
                return fw, fh
            try:
                bw = int(btn.winfo_width() or btn.winfo_reqwidth() or fw)
                bh = int(btn.winfo_height() or btn.winfo_reqheight() or fh)
                return max(16, bw), max(16, bh)
            except Exception:
                return fw, fh

        add_w, add_h = _btn_dims(add_btn, 100, 38)
        opts_w, opts_h = _btn_dims(opts_btn, 38, 38)
        p_w, p_h = _btn_dims(p_btn, 72, 30)
        d_w, d_h = _btn_dims(d_btn, 78, 30)
        c_w, c_h = _btn_dims(c_btn, 106, 30)
        sa_w, sa_h = _btn_dims(sa_btn, 102, 30)
        sa_cur_txt = sa_btn.cget("text") if sa_btn else tr("tb_start_all_count", count=0)
        sa_full_txt = getattr(app, "_start_all_full_label", None) or sa_cur_txt or tr("tb_start_all_count", count=0)
        sa_full_tw = self._measure_raw(sa_full_txt, FONT_BODY)
        open_btn = app.storage_card.btn_open if hasattr(app, "storage_card") and hasattr(app.storage_card, "btn_open") else None
        open_w, open_h = _btn_dims(open_btn, 196, 28)
        ham_btn = getattr(app, "btn_hamburger", None)
        ham_w, ham_h = _btn_dims(ham_btn, 30 if sb_cmp else 24, 22)
        cfolder_btn = getattr(app, "btn_compact_folder", None)
        cf_w, cf_h = _btn_dims(cfolder_btn, 34, 34)

        sel_txt = app.lbl_selection_count.cget("text") if app.lbl_selection_count else ""
        sel_req_w = int(app.lbl_selection_count.winfo_reqwidth()) if app.lbl_selection_count else self._measure_raw(sel_txt, (FONT_FAMILY, 9))
        sel_pad_delta = max(0, sel_req_w - self._measure_raw(sel_txt, (FONT_FAMILY, 9)))

        search_cap_w = int(app.search_entry_capsule.winfo_width() or 260) if hasattr(app, "search_entry_capsule") else 260
        search_cap_h = int(app.search_entry_capsule.winfo_height() or 38) if hasattr(app, "search_entry_capsule") else 38
        page_title_txt = app.lbl_page_title.cget("text") if app.lbl_page_title else ""
        hdr_w_cur = int(app.header_frame.winfo_width() or win_w) if hasattr(app, "header_frame") and app.header_frame else win_w
        title_reqw_cur = int(app.lbl_page_title.winfo_reqwidth()) if app.lbl_page_title else 0
        try:
            _title_sz_cur = 14 if hdr_w_cur < sp(620) else 16
            _raw_tw = self._measure_raw(page_title_txt, (FONT_DISPLAY, _title_sz_cur, "bold"))
            title_pad = max(0, title_reqw_cur - _raw_tw) if app.lbl_page_title else 5
        except Exception:
            title_pad = 5

        if det_override is not None:
            det_open, det_w, det_snap, det_copied = det_override
        else:
            det_panel = getattr(app, "details_panel", None)
            det_w = int(det_panel.target_width) if det_panel is not None else 0
            det_snap = det_panel.get_snapshot() if det_panel is not None else {"mode": "hidden"}
            det_copied = bool(det_panel.copied_feedback_active) if det_panel is not None else False
            det_open = det_w > 0 and det_snap.get("mode", "hidden") != "hidden"

        self._snap = {
            "det_open": det_open,
            "det_w": det_w if det_open else 0,
            "det_snap": det_snap,
            "det_copied": det_copied,
            "sb_vis": sb_vis,
            "sb_cmp": sb_cmp,
            "sb_w": sb_w,
            "sb_pad_x": sb_pad_x,
            "sb_pad_y": sb_pad_y,
            "tpad": tpad,
            "nav_entries": [] if self._right_only else self._collect_nav_entries(),
            "storage_title": app.storage_card.lbl_title.cget("text") if hasattr(app, "storage_card") else "",
            "storage_path": getattr(app.storage_card, "_display_path", "") if hasattr(app, "storage_card") else "",
            "open_folder_txt": open_btn.cget("text") if open_btn else "",
            "page_title": page_title_txt,
            "title_pad": title_pad,
            "hdr_w_cur": hdr_w_cur,
            "title_reqw_cur": title_reqw_cur,
            "search_cap_w": search_cap_w,
            "search_active_ph": getattr(app.search_entry_capsule, "placeholder", tr("tb_search_placeholder")) if hasattr(app, "search_entry_capsule") else tr("tb_search_placeholder"),
            "search_query": search_query,
            "search_ph": search_ph,
            "search_focused": search_focused,
            "search_h": search_cap_h,
            "has_query": bool(search_query),
            "add_txt": add_btn.cget("text") if add_btn else tr("tb_add_url"),
            "add_w": add_w,
            "add_h": add_h,
            "opts_w": opts_w,
            "opts_h": opts_h,
            "speed_title": sb._speed_title,
            "speed_num": sb._speed_num,
            "speed_unit": sb._speed_unit,
            "run_title": sb._lbl_run_title,
            "q_title": sb._lbl_q_title,
            "files_title": sb._lbl_files_title,
            "run_val": str(sb._running_count),
            "q_val": str(sb._queued_count),
            "files_val": str(sb._files_count),
            "history": list(sb._history[-60:]),
            "sel_txt": sel_txt,
            "sel_fg": app.lbl_selection_count.cget("fg") if app.lbl_selection_count else THEME["text_muted"],
            "sel_w": sel_req_w,
            "sel_pad_delta": sel_pad_delta,
            "pause_txt": p_btn.cget("text") if p_btn else tr("tb_pause"),
            "pause_icon": p_btn.cget("icon") if p_btn else "pause",
            "pause_state": p_btn.cget("state") if p_btn else "disabled",
            "p_w": p_w,
            "p_h": p_h,
            "del_txt": d_btn.cget("text") if d_btn else tr("tb_remove"),
            "del_state": d_btn.cget("state") if d_btn else "disabled",
            "d_w": d_w,
            "d_h": d_h,
            "clean_txt": c_btn.cget("text") if c_btn else tr("tb_clear_finished_count", count=0),
            "clean_state": c_btn.cget("state") if c_btn else "normal",
            "c_w": c_w,
            "c_h": c_h,
            "sa_cur_txt": sa_cur_txt,
            "sa_full_txt": sa_full_txt,
            "sa_full_tw": sa_full_tw,
            "sa_state": sa_btn.cget("state") if sa_btn else "disabled",
            "sa_w": sa_w,
            "sa_h": sa_h,
            "ctx_padx": int(getattr(p_btn, "padx", 11)) if p_btn else 11,
            "open_w": open_w,
            "open_h": open_h,
            "ham_w": ham_w,
            "ham_h": ham_h,
            "cf_w": cf_w,
            "cf_h": cf_h,
            "status_left": app.statusbar.cget("text") if hasattr(app, "statusbar") else "",
            "status_right": app.lbl_status_ipc.cget("text") if hasattr(app, "lbl_status_ipc") else "",
            "status_right_fg": app.lbl_status_ipc.cget("fg") if hasattr(app, "lbl_status_ipc") else THEME["accent_glow"],
        }

        eng = AmbientMeshEngine.get_shared()
        op_mode = is_opaque_mode()
        rad_panel = sp(RADIUS_PANEL)
        rad_btn = sp(RADIUS_BTN)
        parent_ov = getattr(app, "_resize_overlay", None)
        if parent_ov is not None and parent_ov is not self and self._perm_cut is None:
            if (
                parent_ov._perm_cut is not None
                and parent_ov._perm_cut_opaque == op_mode
                and getattr(parent_ov, "_perm_cut_r", None) == rad_panel
            ):
                self._perm_cut = parent_ov._perm_cut
                self._perm_cut_det_ov = parent_ov._perm_cut_det_ov
                self._perm_cut_opaque = parent_ov._perm_cut_opaque
                self._perm_cut_r = rad_panel
            if not self._rim_masters and parent_ov._rim_masters and getattr(parent_ov, "_rim_masters_r", None) == rad_panel:
                self._rim_masters = parent_ov._rim_masters
                self._rim_masters_r = rad_panel
        need_det_ov_cut = not (self._right_only and self._skip_canvas_resize)
        if self._perm_cut is None or self._perm_cut_opaque != op_mode or getattr(self, "_perm_cut_r", None) != rad_panel:
            self._perm_cut = eng.get_corner_cutout_overlays(
                rad_panel, THEME["bg_dark"], GLASS_BORDER_RGBA, True, False, self.canvas
            )
            if need_det_ov_cut:
                det_ov_b = (GLASS_BORDER_RGBA[0], GLASS_BORDER_RGBA[1], GLASS_BORDER_RGBA[2], 34)
                self._perm_cut_det_ov = eng.get_corner_cutout_overlays(
                    rad_panel, THEME["bg_dark"], det_ov_b, True, False, self.canvas
                )
            else:
                self._perm_cut_det_ov = None
            self._perm_cut_opaque = op_mode
            self._perm_cut_r = rad_panel
            if parent_ov is not None and parent_ov is not self:
                if parent_ov._perm_cut is None and self._perm_cut_det_ov is not None:
                    parent_ov._perm_cut = self._perm_cut
                    parent_ov._perm_cut_det_ov = self._perm_cut_det_ov
                    parent_ov._perm_cut_opaque = op_mode
                    parent_ov._perm_cut_r = rad_panel
        elif need_det_ov_cut and self._perm_cut_det_ov is None:
            det_ov_b = (GLASS_BORDER_RGBA[0], GLASS_BORDER_RGBA[1], GLASS_BORDER_RGBA[2], 34)
            self._perm_cut_det_ov = eng.get_corner_cutout_overlays(
                rad_panel, THEME["bg_dark"], det_ov_b, True, False, self.canvas
            )

        self._photos = {"cut": self._perm_cut, "cut_det_ov": self._perm_cut_det_ov}
        if not self._right_only:
            self._backdrop_photos.clear()
        self._crop_pils.clear()
        self._crop_sigs.clear()
        self._dyn_btn_photos.clear()
        self._spark_cache.clear()
        self._bg_caps.clear()

        im_win = None if skip_win_capture else (pre_im_win if pre_im_win is not None else _capture_root_client_pil(app.root))

        def _is_btn_glow(wgt: Optional[tk.Widget]) -> bool:
            if wgt is None:
                return False
            return bool(
                getattr(wgt, "_glow_alpha", 0.0) > 0.05
                or getattr(wgt, "is_focused", False)
                or getattr(wgt, "_hovered", False)
            )

        rgb_on_dark = bool(skip_win_capture and self._skip_canvas_resize)
        fb_cache = getattr(self, "_fallback_pil_cache", None)
        if rgb_on_dark:
            from PIL import Image
            _bg_hx = THEME["bg_dark"].lstrip("#")
            _bg_rgb = (int(_bg_hx[0:2], 16), int(_bg_hx[2:4], 16), int(_bg_hx[4:6], 16))
        else:
            _bg_rgb = (10, 13, 20)

        btn_specs_all = [
            ("add", add_btn, rad_btn, "primary", self._snap["add_txt"], "add", "normal", add_w, add_h),
            ("opts", opts_btn, rad_btn, "toolbar", "", "settings", "normal", opts_w, opts_h),
            ("p", p_btn, rad_btn, "toolbar", self._snap["pause_txt"], self._snap["pause_icon"], self._snap["pause_state"], p_w, p_h),
            ("d", d_btn, rad_btn, "danger", self._snap["del_txt"], "delete", self._snap["del_state"], d_w, d_h),
            ("c", c_btn, rad_btn, "toolbar", self._snap["clean_txt"], "clear", self._snap["clean_state"], c_w, c_h),
            ("sa", sa_btn, rad_btn, "toolbar", self._snap["sa_cur_txt"], "resume", self._snap["sa_state"], sa_w, sa_h),
        ]
        if not self._right_only:
            btn_specs_all.extend([
                ("open", open_btn, rad_btn, "secondary_card", self._snap["open_folder_txt"], "folder", "normal", open_w, open_h),
                ("cfolder", cfolder_btn, sp(9), "secondary_card", "", "folder", "normal", cf_w, cf_h),
            ])
        for bk, bwgt, br, bkind, btxt, bicon, bstate, fw, fh in btn_specs_all:
            inset_val = 0 if _is_btn_glow(bwgt) else 1
            pil_b, cw, ch = self._crop_widget_rgba(im_win, bwgt, br, inset=inset_val)
            if pil_b is None:
                fb_k = ("btn", fw, fh, br, bkind, btxt, bicon, bstate, self._dpi, op_mode, rgb_on_dark, THEME["bg_dark"])
                pil_b = fb_cache.get(fb_k) if fb_cache is not None else None
                if pil_b is None:
                    pil_b = _render_button_rgba_fallback(fw, fh, br, bkind, btxt, bicon, state=bstate, dpi=self._dpi)
                    mask_b = _get_rounded_alpha_mask(fw, fh, br, inset=1)
                    if rgb_on_dark:
                        base_b = Image.new("RGB", (fw, fh), _bg_rgb)
                        base_b.paste(pil_b, (0, 0), mask_b)
                        pil_b = base_b
                    else:
                        pil_b.putalpha(mask_b)
                    if fb_cache is not None:
                        if len(fb_cache) >= 64:
                            fb_cache.clear()
                        fb_cache[fb_k] = pil_b
                cw, ch = fw, fh
            self._crop_pils[bk] = pil_b
            self._photo_from_pil(f"btn_{bk}", pil_b)
            self._crop_sigs[bk] = (cw, ch, bkind, btxt, bicon, bstate)

        # Hamburger GlassButtonCanvas (radius=6)
        if not self._right_only:
            pil_ham, hw_c, hh_c = self._crop_widget_rgba(im_win, ham_btn, 6, inset=1)
            if pil_ham is not None:
                self._crop_pils["ham"] = pil_ham
                self._photo_from_pil("btn_ham", pil_ham)
                self._snap["ham_w"] = hw_c
                self._snap["ham_h"] = hh_c
            else:
                pil_ham = _render_button_rgba_fallback(ham_w, ham_h, 6, "secondary_card", "☰", None, state="normal", dpi=self._dpi)
                pil_ham.putalpha(_get_rounded_alpha_mask(ham_w, ham_h, 6, inset=1))
                self._crop_pils["ham"] = pil_ham
                self._photo_from_pil("btn_ham", pil_ham)

        # 3-slice RGBA Search capsule (left icon cap + mod-4 aligned 4px interior stretch + right rounded cap)
        pil_s, sw_c, sh_c = self._crop_widget_rgba(im_win, getattr(app, "search_entry_capsule", None), rad_btn, inset=1)
        if pil_s is not None and sw_c >= sp(44):
            left_w = min(sp(30), sw_c - sp(12))
            right_w = sp(11)
            left_cap = pil_s.crop((0, 0, left_w, sh_c))
            # Strictly 4px wide ending at left_w so tiling is ALWAYS mod-4 phase-aligned with stipple/rim
            mid_x2 = left_w
            mid_x1 = max(0, mid_x2 - 4)
            mid_col = pil_s.crop((mid_x1, 0, mid_x2, sh_c)) if sw_c >= sp(42) and (mid_x2 - mid_x1) == 4 else pil_s.crop((max(0, left_w - 1), 0, left_w, sh_c))
            right_cap = pil_s.crop((sw_c - right_w, 0, sw_c, sh_c))
            self._crop_pils["search_left"] = left_cap
            self._crop_pils["search_mid"] = mid_col
            self._crop_pils["search_right"] = right_cap
            self._photo_from_pil("search_left", left_cap)
            self._photo_from_pil("search_right", right_cap)
            self._snap["search_lw"] = left_w
            self._snap["search_rw"] = right_w
            self._snap["search_h"] = sh_c
        else:
            from PIL import Image, ImageDraw

            sh_f = max(sp(28), search_cap_h)
            tw_f = max(sp(80), search_cap_w)
            s_fb_k = ("search", tw_f, sh_f, search_focused, self._dpi, op_mode, rgb_on_dark, THEME["bg_dark"])
            caps_s = fb_cache.get(s_fb_k) if fb_cache is not None else None
            if caps_s is None:
                im_sf = Image.new("RGBA", (tw_f, sh_f), (0, 0, 0, 0))
                d_sf = ImageDraw.Draw(im_sf)
                bd_hex = THEME["focus_ring"] if search_focused else THEME["glass_border"]
                bg_hx = THEME["input_bg"].lstrip("#")
                bd_hx = bd_hex.lstrip("#")
                bg_rgba = (int(bg_hx[0:2], 16), int(bg_hx[2:4], 16), int(bg_hx[4:6], 16), 255)
                bd_rgba = (int(bd_hx[0:2], 16), int(bd_hx[2:4], 16), int(bd_hx[4:6], 16), 255)
                d_sf.rounded_rectangle([1, 1, tw_f - 2, sh_f - 2], radius=RADIUS_BTN, fill=bg_rgba, outline=bd_rgba, width=1)
                ic_sz = sp(14)
                ic_s = get_hd_icon_image("search", size=ic_sz)
                if ic_s is not None:
                    im_sf.alpha_composite(ic_s, (sp(10), (sh_f - ic_sz) // 2))
                mask_s = _get_rounded_alpha_mask(tw_f, sh_f, RADIUS_BTN, inset=1)
                if rgb_on_dark:
                    base_s = Image.new("RGB", (tw_f, sh_f), _bg_rgb)
                    base_s.paste(im_sf, (0, 0), mask_s)
                    im_sf = base_s
                else:
                    im_sf.putalpha(mask_s)
                lw_f = sp(30)
                rw_f = sp(11)
                caps_s = (
                    im_sf.crop((0, 0, lw_f, sh_f)),
                    im_sf.crop((max(0, lw_f - 1), 0, lw_f, sh_f)),
                    im_sf.crop((tw_f - rw_f, 0, tw_f, sh_f)),
                )
                if fb_cache is not None:
                    if len(fb_cache) >= 64:
                        fb_cache.clear()
                    fb_cache[s_fb_k] = caps_s
            left_cap, mid_col, right_cap = caps_s
            self._crop_pils["search_left"] = left_cap
            self._crop_pils["search_mid"] = mid_col
            self._crop_pils["search_right"] = right_cap
            self._photo_from_pil("search_left", left_cap)
            self._photo_from_pil("search_right", right_cap)
            self._snap["search_lw"] = left_cap.width
            self._snap["search_rw"] = right_cap.width
            self._snap["search_h"] = sh_f

        self._ensure_backdrops(win_w, win_h)

    def _get_backdrop_photo(self, kind: str, w_q: int, h_q: int, rx: int, ry: int, tint_rgba: tuple[int, int, int, int]) -> Any:
        opaque = is_opaque_mode()
        qrx = (max(0, int(rx)) // 16) * 16
        qry = (max(0, int(ry)) // 16) * 16
        bkey = (kind, w_q, h_q, qrx, qry, opaque, tint_rgba)
        ph = self._backdrop_photos.get(bkey)
        if ph is not None:
            # Refresh LRU order so active panel backdrops are never evicted
            self._backdrop_photos[bkey] = self._backdrop_photos.pop(bkey)
            return ph
        eng = AmbientMeshEngine.get_shared()
        ph = eng.create_glass_backdrop(w_q, h_q, qrx, qry, tint_rgba, master=self.canvas)
        if len(self._backdrop_photos) >= 256:
            self._backdrop_photos.pop(next(iter(self._backdrop_photos)))
        self._backdrop_photos[bkey] = ph
        return ph

    def _ensure_backdrops(self, win_w: int, win_h: int):
        snap = self._snap
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        sb_vis = snap["sb_vis"]
        sb_w = snap["sb_w"]
        body_top = sp(16)
        body_bot = max(body_top + sp(120), win_h - sp(29) - sp(12))
        body_h = body_bot - body_top
        det_w_req = snap["det_w"] if snap.get("det_open") else 0
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(sp(120), win_w - sp(32)),
            ch=body_h,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_w_req,
            scale=s,
        )
        rx = dm["rx"]
        rw = dm["center_w"]
        vlay = compute_right_vertical_layout(win_h, scale=s)
        strip_y = vlay["strip_y"]
        strip_h = vlay["strip_h"]
        tc_y = vlay["tc_y"]
        tbl_h = max(40, body_bot - tc_y)

        eng = AmbientMeshEngine.get_shared()
        mw, mh = eng.width, eng.height
        opaque = is_opaque_mode()
        active_drag = bool(self._items)

        def _update_panel_bg(panel_k: str, item_k: str, actual_w: int, actual_h: int, px: int, py: int, tint: Any):
            qrx = (max(0, int(px)) // 16) * 16
            qry = (max(0, int(py)) // 16) * 16
            req_w = max(48, ((actual_w + 15) // 16) * 16)
            req_h = max(48, ((actual_h + 15) // 16) * 16)
            cur_cx1 = max(0, min(mw - min(req_w, mw), qrx))
            cur_cy1 = max(0, min(mh - min(req_h, mh), qry))

            prev = self._bg_caps.get(panel_k)
            if prev is not None and prev[5] == opaque and prev[6] == tint:
                pbw, pbh, pcx1, pcy1, _, _, _ = prev
                if pbw >= actual_w and pbh >= actual_h:
                    if not active_drag:
                        if pcx1 == cur_cx1 and pcy1 == cur_cy1:
                            return
                    else:
                        if abs(pcx1 - cur_cx1) < 64 and abs(pcy1 - cur_cy1) < 64:
                            return

            # Grow inside non-clamped mesh region [mw-qrx, mh-qry] without shifting (cx1, cy1)
            safe_w = max(req_w, min(mw - qrx, 1024)) if qrx + req_w <= mw else max(req_w, ((actual_w + 127) // 128) * 128)
            safe_h = max(req_h, min(mh - qry, 784)) if qry + req_h <= mh else max(req_h, ((actual_h + 127) // 128) * 128)
            if not active_drag:
                alloc_w, alloc_h = req_w, req_h
            else:
                alloc_w, alloc_h = safe_w, safe_h
            ph = self._get_backdrop_photo(panel_k, alloc_w, alloc_h, px, py, tint)
            self._photos[item_k] = ph
            act_cx1 = max(0, min(mw - min(alloc_w, mw), qrx))
            act_cy1 = max(0, min(mh - min(alloc_h, mh), qry))
            self._bg_caps[panel_k] = (alloc_w, alloc_h, act_cx1, act_cy1, qrx, opaque, tint)
            if item_k in self._items:
                self.canvas.itemconfigure(self._items[item_k], image=ph)

        if sb_vis and not self._right_only:
            _update_panel_bg("sb", "sb_bg", sb_w, body_h, 16, body_top, GLASS_FILL_RGBA)
        _update_panel_bg("strip", "strip_bg", rw, strip_h, rx, strip_y, GLASS_FILL_RGBA)
        _update_panel_bg("tbl", "tbl_bg", rw, tbl_h, rx, tc_y, TABLE_SURFACE_RGBA)
        if dm["open"]:
            if self._pre_det_photo is not None:
                self._photos["det_bg"] = self._pre_det_photo
            elif self._pre_det_pil is not None:
                from PIL import ImageTk

                self._photos["det_bg"] = ImageTk.PhotoImage(self._pre_det_pil, master=self.canvas)
            else:
                det_tint = (12, 16, 25, 228) if dm["overlay"] else GLASS_FILL_RGBA
                _update_panel_bg("det", "det_bg", dm["det_w"], dm["det_h"], dm["det_x"], dm["det_y"], det_tint)

        # Bottom table padding rim (tpad high strip matching exact tbl_bg gradient at body_bot - tpad)
        tpad = int(snap.get("tpad", 10))
        rim_w_req = max(16, rw - 2 * tpad)
        rim_qrx = (max(0, int(rx)) // 16) * 16
        rim_qry = (max(0, int(tc_y)) // 16) * 16
        rim_cx1 = max(0, min(mw - min(rim_w_req, mw), rim_qrx))
        rim_cy1 = max(0, min(mh - min(tbl_h, mh), rim_qry))
        rim_y_src = min(mh - tpad, rim_cy1 + max(0, (body_bot - tpad) - tc_y))
        rim_x_src = min(mw - 16, rim_cx1 + tpad)
        rim_alloc_w = (
            max(rim_w_req, min(mw - rim_x_src, 1024))
            if (active_drag and rim_x_src + rim_w_req <= mw)
            else rim_w_req
        )
        prev_rim = self._bg_caps.get("tbl_rim")
        reuse_rim = (
            prev_rim is not None
            and prev_rim[5] == opaque
            and prev_rim[0] >= rim_w_req
            and prev_rim[3] == rim_y_src
            and (prev_rim[2] == rim_x_src if not active_drag else abs(prev_rim[2] - rim_x_src) < 64)
        )
        if not reuse_rim:
            from PIL import ImageTk

            crop = eng.crop_tinted_mesh(TABLE_SURFACE_RGBA, rim_x_src, rim_y_src, rim_alloc_w, tpad)
            rim_ph = ImageTk.PhotoImage(crop, master=self.canvas)
            self._photos["m_tbl_rim"] = rim_ph
            self._bg_caps["tbl_rim"] = (rim_alloc_w, tpad, rim_x_src, rim_y_src, rim_qrx, opaque, TABLE_SURFACE_RGBA)
            if "m_tbl_rim" in self._items:
                self.canvas.itemconfigure(self._items["m_tbl_rim"], image=rim_ph)

    def _ensure_rim_masters(self):
        rad_panel = scale_dim(RADIUS_PANEL, getattr(self, "_scale", 1.0))
        if self._rim_masters and getattr(self, "_rim_masters_r", None) == rad_panel:
            return
        from PIL import Image

        eng = AmbientMeshEngine.get_shared()
        tmpl = eng._get_ssaa_panel_template(rad_panel, GLASS_BORDER_RGBA, True, False)
        det_ov_b = (GLASS_BORDER_RGBA[0], GLASS_BORDER_RGBA[1], GLASS_BORDER_RGBA[2], 34)
        tmpl_ov = eng._get_ssaa_panel_template(rad_panel, det_ov_b, True, False)
        self._rim_masters_r = rad_panel
        self._rim_masters = {
            "top": Image.new("RGBA", (2200, 1), tmpl[8]),
            "bot": Image.new("RGBA", (2200, 1), tmpl[9]),
            "vert": Image.new("RGBA", (1, 1400), GLASS_BORDER_RGBA),
            "det_ov_top": Image.new("RGBA", (2200, 1), tmpl_ov[8]),
            "det_ov_bot": Image.new("RGBA", (2200, 1), tmpl_ov[9]),
            "det_ov_vert": Image.new("RGBA", (1, 1400), det_ov_b),
        }

    def _get_rim_photo(self, kind: str, length: int) -> Any:
        from PIL import ImageTk

        is_vert = kind.endswith("vert")
        length = max(1, min(length, 1400 if is_vert else 2200))
        ck = (kind, length)
        ph = self._rim_cache.get(ck)
        if ph is not None:
            # Refresh LRU order so fixed-size panels (sidebar/details) are never evicted by resizing panels
            self._rim_cache[ck] = self._rim_cache.pop(ck)
            return ph
        self._ensure_rim_masters()
        master = self._rim_masters[kind]
        crop = master.crop((0, 0, 1, length)) if is_vert else master.crop((0, 0, length, 1))
        ph = ImageTk.PhotoImage(crop, master=self.canvas)
        if len(self._rim_cache) > 2048:
            self._rim_cache.pop(next(iter(self._rim_cache)))
        self._rim_cache[ck] = ph
        return ph

    def _make_cutout_panel(self, key: str, x1: int, y1: int, x2: int, y2: int):
        p_tl, p_tr, p_bl, p_br, _top_h, _bot_h, _bdr_h, pad = self._photos["cut"]
        c = self.canvas
        sw = max(1, (x2 - x1) - 2 * pad)
        sh = max(1, (y2 - y1) - 2 * pad)
        it = {
            "tl": c.create_image(x1, y1, image=p_tl, anchor=tk.NW, tags="ov_border"),
            "tr": c.create_image(x2 - pad, y1, image=p_tr, anchor=tk.NW, tags="ov_border"),
            "bl": c.create_image(x1, y2 - pad, image=p_bl, anchor=tk.NW, tags="ov_border"),
            "br": c.create_image(x2 - pad, y2 - pad, image=p_br, anchor=tk.NW, tags="ov_border"),
            "top": c.create_image(x1 + pad, y1, image=self._get_rim_photo("top", sw), anchor=tk.NW, tags="ov_border"),
            "bot": c.create_image(x1 + pad, y2 - 1, image=self._get_rim_photo("bot", sw), anchor=tk.NW, tags="ov_border"),
            "left": c.create_image(x1, y1 + pad, image=self._get_rim_photo("vert", sh), anchor=tk.NW, tags="ov_border"),
            "right": c.create_image(x2 - 1, y1 + pad, image=self._get_rim_photo("vert", sh), anchor=tk.NW, tags="ov_border"),
            "pad": pad,
            "variant": "cut",
        }
        self._items[key] = it

    def _move_cutout_panel(self, key: str, x1: int, y1: int, x2: int, y2: int, variant: str = "cut"):
        c = self.canvas
        it = self._items[key]
        pad = it["pad"]
        sw = max(1, (x2 - x1) - 2 * pad)
        sh = max(1, (y2 - y1) - 2 * pad)
        variant_changed = it.get("variant") != variant
        if variant_changed:
            it["variant"] = variant
            p_tl, p_tr, p_bl, p_br, _th, _bh, _dh, pad = self._photos[variant]
            it["pad"] = pad
            c.itemconfigure(it["tl"], image=p_tl)
            c.itemconfigure(it["tr"], image=p_tr)
            c.itemconfigure(it["bl"], image=p_bl)
            c.itemconfigure(it["br"], image=p_br)
        pref = "det_ov_" if variant == "cut_det_ov" else ""
        c.coords(it["tl"], x1, y1)
        c.coords(it["tr"], max(x1, x2 - pad), y1)
        c.coords(it["bl"], x1, max(y1, y2 - pad))
        c.coords(it["br"], max(x1, x2 - pad), max(y1, y2 - pad))
        c.coords(it["top"], x1 + pad, y1)
        c.coords(it["bot"], x1 + pad, y2 - 1)
        c.coords(it["left"], x1, y1 + pad)
        c.coords(it["right"], x2 - 1, y1 + pad)
        if variant_changed or it.get("last_sw") != sw:
            it["last_sw"] = sw
            c.itemconfigure(it["top"], image=self._get_rim_photo(f"{pref}top", sw))
            c.itemconfigure(it["bot"], image=self._get_rim_photo(f"{pref}bot", sw))
        if variant_changed or it.get("last_sh") != sh:
            it["last_sh"] = sh
            c.itemconfigure(it["left"], image=self._get_rim_photo(f"{pref}vert", sh))
            c.itemconfigure(it["right"], image=self._get_rim_photo(f"{pref}vert", sh))

    def _build_items(self):
        c = self.canvas
        snap = self._snap
        c.delete("all")
        self._items.clear()
        self._tbl_ov_state = {}
        self._det_ov_state = {}
        self._nav_pool.clear()
        bg = THEME["bg_dark"]

        # Layer 1: Panel glass backdrops sized to actual panels
        if snap["sb_vis"] and not self._right_only:
            self._items["sb_bg"] = c.create_image(16, 16, image=self._photos["sb_bg"], anchor=tk.NW, tags="ov_bg")
        self._items["strip_bg"] = c.create_image(264, 70, image=self._photos["strip_bg"], anchor=tk.NW, tags="ov_bg")
        self._items["tbl_bg"] = c.create_image(264, 220, image=self._photos["tbl_bg"], anchor=tk.NW, tags="ov_bg")
        self._items["det_bg"] = c.create_image(0, 16, anchor=tk.NW, state="hidden", tags="ov_det_bg")

        # Layer 2: Bottom table rim clip + Opaque inner panel-gap masks + outer window margin masks
        self._items["m_tbl_rim"] = c.create_image(0, 0, anchor=tk.NW, state="hidden", tags="ov_tbl_clip")
        inner_masks = ("m_hdr", "m_ctx", "m_det_gutter") if self._right_only else ("m_gutter", "m_hdr", "m_ctx", "m_det_gutter")
        for mk in inner_masks:
            self._items[mk] = c.create_rectangle(0, 0, 1, 1, fill=bg, outline="", tags="ov_mask")
        if not self._right_only:
            for mk in ("m_top", "m_left", "m_right", "m_bot"):
                self._items[mk] = c.create_rectangle(0, 0, 1, 1, fill=bg, outline="", tags="ov_outer_mask")

        # Layer 3: SSAA corner cutouts + 1px borders
        if snap["sb_vis"] and not self._right_only:
            self._make_cutout_panel("sb_frame", 16, 16, 248, 700)
        self._make_cutout_panel("strip_frame", 264, 70, 1264, 162)
        self._make_cutout_panel("tbl_frame", 264, 220, 1264, 750)
        self._make_cutout_panel("det_frame", 0, 16, 296, 750)
        for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
            c.itemconfigure(self._items["det_frame"][fk], state="hidden", tags="ov_det_border")

        # Layer 4a: Sidebar foreground items
        if snap["sb_vis"] and not self._right_only:
            self._items["sb_lib_lbl"] = c.create_text(
                36, 39, text=tr("sec_library"), fill=THEME["text_tertiary"],
                font=(FONT_DISPLAY, 7, "bold"), anchor=tk.W, tags="ov_fg",
            )
            self._items["sb_ham_img"] = c.create_image(
                224, 28, image=self._photos["btn_ham"], anchor=tk.NW, tags="ov_fg"
            )
            for ent in snap["nav_entries"]:
                if ent["kind"] == "sec":
                    it = {
                        "kind": "sec",
                        "div": c.create_line(34, 0, 230, 0, fill=THEME["glass_border"], width=1, tags="ov_fg"),
                        "lbl": c.create_text(34, 0, text=ent["text"], fill=THEME["text_tertiary"], font=(FONT_DISPLAY, 7, "bold"), anchor=tk.NW, tags="ov_fg"),
                    }
                else:
                    act = ent["is_active"]
                    hov = ent.get("is_hovered", False)
                    pill_fill = THEME["nav_active_fill"] if act else ("#171e2b" if hov else THEME["nav_active_fill"])
                    pill_bd = THEME["nav_active_border"] if act else (THEME["border"] if hov else THEME["nav_active_border"])
                    pill = draw_round_rectangle(
                        c, 28, 0, 236, 30, r=RADIUS_BTN,
                        fill=pill_fill, outline=pill_bd, width=1,
                        tags="ov_fg",
                    )
                    if not (act or hov):
                        c.itemconfigure(pill, state="hidden")
                    it = {
                        "kind": "item",
                        "key": ent["key"],
                        "is_active": act,
                        "is_hovered": hov,
                        "count_num": int(ent.get("count_num", 0)),
                        "pill": pill,
                        "icon": c.create_text(0, 0, text=ent["icon"], fill=THEME["accent_glow"] if act else THEME["text_secondary"], font=(FONT_DISPLAY, 10), anchor=tk.CENTER, tags="ov_fg"),
                        "pip": c.create_oval(0, 0, 7, 7, fill=THEME["danger"], outline=THEME["tree_bg"], width=1, state="hidden", tags="ov_fg"),
                        "lbl": c.create_text(38, 0, text=ent["text"], fill=THEME["text_primary"] if act else THEME["text_secondary"], font=(FONT_DISPLAY if act else FONT_FAMILY, 9, "bold" if act else "normal"), anchor=tk.W, tags="ov_fg"),
                        "cnt": c.create_text(226, 0, text=ent["count"], fill=THEME["accent_glow"] if act else THEME["text_muted"], font=(FONT_DISPLAY, 9, "bold" if act else "normal"), anchor=tk.E, tags="ov_fg"),
                    }
                self._nav_pool.append(it)
            self._items["st_div"] = c.create_line(34, 0, 230, 0, fill=THEME["glass_border"], width=1, tags="ov_fg")
            self._items["st_title"] = c.create_text(34, 0, text=snap["storage_title"], fill=THEME["text_muted"], font=(FONT_FAMILY, 8), anchor=tk.W, tags="ov_fg")
            self._items["st_path"] = c.create_text(34, 0, text=snap["storage_path"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 9, "bold"), anchor=tk.W, tags="ov_fg")
            self._items["st_btn_img"] = c.create_image(34, 0, image=self._photos["btn_open"], anchor=tk.NW, tags="ov_fg")
            self._items["sb_cfolder_img"] = c.create_image(30, 0, image=self._photos["btn_cfolder"], anchor=tk.NW, state="hidden", tags="ov_fg")

        # Layer 4b: Header (captured alpha-masked buttons + 3-slice Search) & Contextual Toolbar
        self._items["hdr_title"] = c.create_text(264, 36, text=snap["page_title"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 16, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["search_left_img"] = c.create_image(0, 17, image=self._photos["search_left"], anchor=tk.NW, tags="ov_fg")
        mid_init = self._get_search_mid_photo(180)
        self._items["search_mid_img"] = c.create_image(0, 17, image=mid_init, anchor=tk.NW, tags="ov_fg")
        self._items["search_right_img"] = c.create_image(0, 17, image=self._photos["search_right"], anchor=tk.NW, tags="ov_fg")
        self._items["search_txt"] = c.create_text(0, 36, text="", fill=THEME["text_primary"] if snap["has_query"] else THEME["text_secondary"], font=FONT_BODY, anchor=tk.W, tags="ov_fg")
        self._items["search_clear"] = c.create_text(0, 36, text="✕", fill=THEME["text_tertiary"], font=(FONT_DISPLAY, 8), anchor=tk.CENTER, state="normal" if snap["has_query"] else "hidden", tags="ov_fg")
        self._items["opts_img"] = c.create_image(0, 17, image=self._photos["btn_opts"], anchor=tk.NW, tags="ov_fg")
        self._items["add_img"] = c.create_image(0, 17, image=self._photos["btn_add"], anchor=tk.NW, tags="ov_fg")

        self._items["ctx_sel"] = c.create_text(264, 192, text=snap["sel_txt"], fill=snap["sel_fg"], font=(FONT_FAMILY, 9), anchor=tk.W, tags="ov_fg")
        self._items["ctx_p_img"] = c.create_image(0, 177, image=self._photos["btn_p"], anchor=tk.NW, tags="ov_fg")
        self._items["ctx_d_img"] = c.create_image(0, 177, image=self._photos["btn_d"], anchor=tk.NW, tags="ov_fg")
        self._items["ctx_sep"] = c.create_line(0, 183, 0, 201, fill=THEME["glass_border"], width=1, tags="ov_fg")
        self._items["ctx_c_img"] = c.create_image(0, 177, image=self._photos["btn_c"], anchor=tk.NW, tags="ov_fg")
        self._items["ctx_sa_img"] = c.create_image(0, 177, image=self._photos["btn_sa"], anchor=tk.NW, tags="ov_fg")

        # Layer 4c: Transfer Strip foreground metrics & shared gradient sparkline
        self._items["sp_t"] = c.create_text(0, 0, text=snap["speed_title"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["sp_n"] = c.create_text(0, 0, text=snap["speed_num"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 20, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["sp_u"] = c.create_text(0, 0, text=snap["speed_unit"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 10, "bold"), anchor=tk.W, tags="ov_fg")
        self._items["sp_img"] = c.create_image(0, 0, anchor=tk.NW, state="hidden", tags="ov_fg")
        for idx, (ct_k, cv_k) in enumerate((("run_title", "run_val"), ("q_title", "q_val"), ("files_title", "files_val"))):
            self._items[f"st_c{idx}_t"] = c.create_text(0, 0, text=snap[ct_k], fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.W, tags="ov_fg")
            self._items[f"st_c{idx}_v"] = c.create_text(0, 0, text=snap[cv_k], fill=THEME["text_primary"], font=(FONT_DISPLAY, 13, "bold"), anchor=tk.W, tags="ov_fg")

        # Layer 4d: Single-source Table items will be populated in render() via GlassTableView.paint_overlay_table

        # Layer 4e: Status bar
        if not self._right_only:
            self._items["sb_div"] = c.create_line(0, 0, 1, 0, fill=THEME["glass_border"], width=1, tags="ov_sb_fg")
            self._items["sb_l"] = c.create_text(16, 0, text=snap["status_left"], fill=THEME["text_muted"], font=FONT_SMALL, anchor=tk.W, tags="ov_sb_fg")
            self._items["sb_r"] = c.create_text(
                0,
                0,
                text=snap["status_right"],
                fill=snap.get("status_right_fg", THEME["accent_glow"]),
                font=FONT_SMALL,
                anchor=tk.E,
                tags="ov_sb_fg",
            )

        self._enforce_layer_order()

    def _enforce_layer_order(self):
        c = self.canvas
        c.tag_lower("ov_bg")
        if self._det_cur_overlay:
            c.tag_raise("ov_tbl_fg", "ov_bg")
            c.tag_raise("ov_tbl_clip", "ov_tbl_fg")
            c.tag_raise("ov_mask", "ov_tbl_clip")
            c.tag_raise("ov_border", "ov_mask")
            c.tag_raise("ov_fg", "ov_border")
            c.tag_raise("ov_det_bg", "ov_fg")
            c.tag_raise("ov_det_border", "ov_det_bg")
            c.tag_raise("ov_det_fg", "ov_det_border")
            if not self._right_only:
                c.tag_raise("ov_outer_mask", "ov_det_fg")
        else:
            c.tag_raise("ov_tbl_fg", "ov_bg")
            c.tag_raise("ov_tbl_clip", "ov_tbl_fg")
            c.tag_raise("ov_det_bg", "ov_tbl_clip")
            c.tag_raise("ov_mask", "ov_det_bg")
            c.tag_raise("ov_border", "ov_mask")
            c.tag_raise("ov_det_border", "ov_border")
            c.tag_raise("ov_fg", "ov_det_border")
            c.tag_raise("ov_det_fg", "ov_fg")
            if not self._right_only:
                c.tag_raise("ov_outer_mask", "ov_det_fg")
        if not self._right_only:
            c.tag_raise("ov_sb_fg", "ov_outer_mask")

    def _paint_table(self, win_w: int, win_h: int):
        app = self.app
        snap = self._snap
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        sb_vis = snap["sb_vis"]
        sb_w = snap["sb_w"]
        body_top = sp(16)
        body_bot = max(body_top + sp(120), win_h - sp(29) - sp(12))
        det_w_req = snap["det_w"] if snap.get("det_open") else 0
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(sp(120), win_w - sp(32)),
            ch=body_bot - body_top,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_w_req,
            scale=s,
        )
        rx = dm["rx"]
        rw = dm["center_w"]
        vlay = compute_right_vertical_layout(win_h, scale=s)
        tc_y = vlay["tc_y"]
        tpad = snap["tpad"]
        ix = rx + tpad
        iy = tc_y + tpad
        iw = max(40, rw - 2 * tpad)
        ih = max(40, (body_bot - tc_y) - 2 * tpad)
        app.tree.paint_overlay_table(
            self.canvas,
            self._tbl_ov_state,
            ox=ix,
            oy=iy,
            iw=iw,
            ih=ih,
            tags="ov_tbl_fg",
        )
        self._enforce_layer_order()

    def sync_live(self):
        """Synchronize dynamic elements from app widgets during an active drag so snapshots never go stale."""
        if not self.active or getattr(self, "_finishing", False) or not self._items:
            return
        app = self.app
        snap = self._snap
        c = self.canvas
        it = self._items

        # 1. Transfer Strip telemetry + sparkline
        sb = app.stat_bar
        snap["speed_title"] = sb._speed_title
        snap["speed_num"] = sb._speed_num
        snap["speed_unit"] = sb._speed_unit
        snap["run_title"] = sb._lbl_run_title
        snap["q_title"] = sb._lbl_q_title
        snap["files_title"] = sb._lbl_files_title
        snap["run_val"] = str(sb._running_count)
        snap["q_val"] = str(sb._queued_count)
        snap["files_val"] = str(sb._files_count)
        snap["history"] = list(sb._history[-60:])

        # 2. Contextual bar (selection label & button text/state)
        p_btn = app.btn_toggle_pause_resume
        d_btn = app.btn_delete
        c_btn = app.btn_clean
        if p_btn:
            snap["ctx_padx"] = int(getattr(p_btn, "padx", 11))
        if app.lbl_selection_count:
            new_sel = app.lbl_selection_count.cget("text")
            snap["sel_txt"] = new_sel
            snap["sel_fg"] = app.lbl_selection_count.cget("fg")
            snap["sel_w"] = self._measure_raw(new_sel, (FONT_FAMILY, 9)) + snap.get("sel_pad_delta", 0)
            c.itemconfigure(it["ctx_sel"], text=new_sel, fill=snap["sel_fg"])
        if p_btn:
            snap["pause_txt"] = p_btn.cget("text")
            snap["pause_icon"] = p_btn.cget("icon")
            snap["pause_state"] = p_btn.cget("state")
            snap["p_w"] = max(16, int(p_btn.winfo_reqwidth() or snap["p_w"]))
        if d_btn:
            snap["del_txt"] = d_btn.cget("text")
            snap["del_state"] = d_btn.cget("state")
            snap["d_w"] = max(16, int(d_btn.winfo_reqwidth() or snap["d_w"]))
        if c_btn:
            snap["clean_txt"] = c_btn.cget("text")
            snap["clean_state"] = c_btn.cget("state")
            snap["c_w"] = max(16, int(c_btn.winfo_reqwidth() or snap["c_w"]))
        sa_btn = getattr(app, "btn_start_all_queued", None)
        if sa_btn:
            sa_cur = sa_btn.cget("text")
            sa_full = getattr(app, "_start_all_full_label", None) or sa_cur or tr("tb_start_all_count", count=0)
            snap["sa_cur_txt"] = sa_cur
            snap["sa_full_txt"] = sa_full
            snap["sa_full_tw"] = self._measure_raw(sa_full, FONT_BODY)
            snap["sa_state"] = sa_btn.cget("state")
            snap["sa_w"] = max(16, int(sa_btn.winfo_reqwidth() or snap["sa_w"]))

        # 3. Header title, Search, + Add URL
        if app.lbl_page_title:
            snap["page_title"] = app.lbl_page_title.cget("text")
            c.itemconfigure(it["hdr_title"], text=snap["page_title"])
        if app.btn_add:
            snap["add_txt"] = app.btn_add.cget("text")
            snap["add_w"] = max(16, int(app.btn_add.winfo_reqwidth() or snap["add_w"]))
        if hasattr(app, "search_entry_capsule"):
            cap = app.search_entry_capsule
            snap["search_query"] = cap.get().strip()
            snap["search_ph"] = getattr(cap, "_full_placeholder", snap["search_ph"])
            snap["search_focused"] = bool(getattr(cap, "is_focused", False))
            snap["has_query"] = bool(snap["search_query"])

        # 4. Sidebar counts, active item, storage card
        if snap["sb_vis"]:
            s_ref = getattr(self, "_scale", getattr(app, "_dpi_scale", 1.0))
            snap["sb_cmp"] = bool(getattr(app, "sidebar_compact", False))
            snap["sb_w"] = get_sidebar_width_compact(s_ref) if snap["sb_cmp"] else get_sidebar_width_expanded(s_ref)
            if "sb_lib_lbl" in it:
                c.itemconfigure(it["sb_lib_lbl"], text=tr("sec_library"))
            fresh_entries = self._collect_nav_entries()
            snap["nav_entries"] = fresh_entries
            for nav, ent in zip(self._nav_pool, fresh_entries):
                if ent["kind"] == "sec":
                    c.itemconfigure(nav["lbl"], text=ent["text"])
                else:
                    act = ent["is_active"]
                    c.itemconfigure(nav["lbl"], text=ent["text"], fill=THEME["text_primary"] if act else THEME["text_secondary"], font=(FONT_DISPLAY if act else FONT_FAMILY, 9, "bold" if act else "normal"))
                    c.itemconfigure(nav["cnt"], text=ent["count"], fill=THEME["accent_glow"] if act else THEME["text_muted"], font=(FONT_DISPLAY, 9, "bold" if act else "normal"))
                    c.itemconfigure(nav["icon"], fill=THEME["accent_glow"] if act else THEME["text_secondary"])
                    nav["is_active"] = act
                    nav["is_hovered"] = ent.get("is_hovered", False)
                    nav["count_num"] = ent["count_num"]
            if hasattr(app, "storage_card"):
                snap["storage_title"] = app.storage_card.lbl_title.cget("text")
                snap["storage_path"] = getattr(app.storage_card, "_display_path", "")
                if hasattr(app.storage_card, "btn_open"):
                    snap["open_folder_txt"] = app.storage_card.btn_open.cget("text")

        # 5. Details Panel snapshot
        det_panel = getattr(app, "details_panel", None)
        if det_panel is not None:
            det_w = int(det_panel.target_width)
            det_snap = det_panel.get_snapshot()
            snap["det_snap"] = det_snap
            snap["det_copied"] = bool(det_panel.copied_feedback_active)
            snap["det_open"] = det_w > 0 and det_snap.get("mode", "hidden") != "hidden"
            snap["det_w"] = det_w if snap["det_open"] else 0

        # 6. Status bar
        if hasattr(app, "statusbar"):
            snap["status_left"] = app.statusbar.cget("text")
            c.itemconfigure(it["sb_l"], text=snap["status_left"])
        if hasattr(app, "lbl_status_ipc"):
            snap["status_right"] = app.lbl_status_ipc.cget("text")
            snap["status_right_fg"] = app.lbl_status_ipc.cget("fg")
            c.itemconfigure(it["sb_r"], text=snap["status_right"], fill=snap["status_right_fg"])

        win_w, win_h = self._last_dims
        if win_w >= 100 and win_h >= 100:
            self.render(win_w, win_h)

    def invalidate_text_caches(self):
        """Drops cached text/button bitmaps & table/details state after language change."""
        fb = getattr(self, "_fallback_pil_cache", None)
        if isinstance(fb, dict):
            fb.clear()
        self._dyn_btn_photos.clear()
        self._crop_sigs.clear()
        self._fit_cache.clear()
        self._raw_measure.clear()
        self._pre_det_pil = None
        self._pre_det_photo = None
        self._det_ov_state.pop("static_sig", None)
        if self.active and self._tbl_ov_state:
            try:
                self.canvas.delete("ov_tbl_fg")
            except Exception:
                pass
            self._tbl_ov_state.clear()
        if self.active and self._items:
            self.sync_live()

    def begin_or_update(self, win_w: int, win_h: int):
        if win_w < 100 or win_h < 100:
            return
        app = self.app
        if not self.active:
            ov_sb = getattr(app, "_transition_overlay", None)
            if ov_sb is not None and ov_sb.active:
                app._apply_sidebar_compact_immediate()
            if hasattr(app, "_cancel_details_animations"):
                app._cancel_details_animations(commit=True)
            self._capture_snapshot(win_w, win_h)
            self.canvas.configure(width=win_w, height=win_h)
            self._build_items()
            self.active = True
            self._last_dims = (0, 0)
            self.render(win_w, win_h)
            self.canvas.place(x=0, y=0, relwidth=1.0, relheight=1.0)
            tk.Misc.lift(self.canvas)
            try:
                app.paned.container.pack_forget()
                app.statusbar_outer.pack_forget()
            except Exception:
                pass
            return
        if (win_w, win_h) != self._last_dims:
            self.render(win_w, win_h)

    def render(self, win_w: int, win_h: int, *, paint_table: bool = True):
        if not self.active:
            return
        self._last_dims = (win_w, win_h)
        self._ensure_backdrops(win_w, win_h)
        c = self.canvas
        if not self._skip_canvas_resize:
            c.configure(width=win_w, height=win_h)
        snap = self._snap
        it = self._items

        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        sb_vis = snap["sb_vis"]
        sb_cmp = snap["sb_cmp"]
        sb_w = snap["sb_w"]
        body_top = sp(16)
        body_bot = max(body_top + sp(120), win_h - sp(29) - sp(12))
        body_h = body_bot - body_top
        det_w_req = snap["det_w"] if snap.get("det_open") else 0
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(sp(120), win_w - sp(32)),
            ch=body_h,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_w_req,
            scale=s,
        )
        self._det_cur_overlay = bool(dm["overlay"])
        rx = dm["rx"]
        rw = dm["center_w"]
        vlay = compute_right_vertical_layout(win_h, scale=s)
        strip_y = vlay["strip_y"]
        strip_h = vlay["strip_h"]
        strip_bot = vlay["strip_bot"]
        ctx_mid_y = vlay["ctx_mid_y"]
        tc_y = vlay["tc_y"]

        # Panel backgrounds + opaque margin clips + SSAA borders
        if not self._right_only:
            if sb_vis:
                c.coords(it["sb_bg"], body_top, body_top)
                c.coords(it["m_gutter"], body_top + sb_w, 0, rx, body_bot)
            else:
                c.coords(it["m_gutter"], 0, 0, 0, 0)
        c.coords(it["strip_bg"], rx, strip_y)
        c.coords(it["tbl_bg"], rx, tc_y)
        tpad = int(snap.get("tpad", 10))
        if "m_tbl_rim" in it and "m_tbl_rim" in self._photos:
            c.coords(it["m_tbl_rim"], rx + tpad, body_bot - tpad)
            c.itemconfigure(it["m_tbl_rim"], image=self._photos["m_tbl_rim"], state="normal")

        if not self._right_only:
            c.coords(it["m_top"], 0, 0, win_w, body_top)
            c.coords(it["m_left"], 0, 0, body_top, win_h)
            c.coords(it["m_right"], win_w - body_top, 0, win_w, win_h)
            c.coords(it["m_bot"], 0, body_bot, win_w, win_h)
        c.coords(it["m_hdr"], rx, body_top, rx + rw, strip_y)
        c.coords(it["m_ctx"], rx, strip_bot, rx + rw, tc_y)
        if dm["open"] and not dm["overlay"]:
            c.coords(it["m_det_gutter"], rx + rw, 0, dm["det_x"], body_bot)
        else:
            c.coords(it["m_det_gutter"], 0, 0, 0, 0)

        if sb_vis and not self._right_only:
            self._move_cutout_panel("sb_frame", body_top, body_top, body_top + sb_w, body_bot)
        self._move_cutout_panel("strip_frame", rx, strip_y, rx + rw, strip_bot)
        self._move_cutout_panel("tbl_frame", rx, tc_y, rx + rw, body_bot)

        det_df = it["det_frame"]
        if dm["open"]:
            det_ph = self._photos.get("det_bg")
            if det_ph is not None:
                c.itemconfigure(it["det_bg"], image=det_ph, state="normal")
            c.coords(it["det_bg"], dm["det_x"], dm["det_y"])
            if self._pre_det_pil is not None or self._pre_det_photo is not None:
                for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
                    c.itemconfigure(det_df[fk], state="hidden")
            else:
                self._move_cutout_panel(
                    "det_frame",
                    dm["det_x"],
                    dm["det_y"],
                    dm["det_x"] + dm["det_w"],
                    dm["det_y"] + dm["det_h"],
                    variant="cut_det_ov" if dm["overlay"] else "cut",
                )
                for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
                    c.itemconfigure(det_df[fk], state="normal")
        else:
            c.itemconfigure(it["det_bg"], state="hidden")
            for fk in ("tl", "tr", "bl", "br", "top", "bot", "left", "right"):
                c.itemconfigure(det_df[fk], state="hidden")

        # Sidebar nav & bottom storage card (matches expanded 232*s & compact 56*s identically)
        rad_btn = sp(RADIUS_BTN)
        if sb_vis and not self._right_only:
            compact_rows = body_h < sp(490)
            bot_h = sp(56) if compact_rows else sp(82)
            pad_x, pad_y = (sp(5), sp(11)) if sb_w < sp(100) else (sp(8), sp(10))
            in_x = body_top + pad_x
            in_w = max(sp(40), sb_w - (pad_x * 2))
            bot_top = (body_bot - pad_y) - bot_h
            nav_top = body_top + pad_y + sp(26)

            c.itemconfigure(it["sb_lib_lbl"], state="hidden" if sb_cmp else "normal")
            if not sb_cmp:
                c.coords(it["sb_lib_lbl"], in_x + sp(12), body_top + pad_y + sp(13))
            ham_x = in_x + (sp(8) if sb_cmp else max(sp(4), in_w - sp(28)))
            c.coords(it["sb_ham_img"], ham_x, body_top + pad_y + sp(2))

            item_h = sp(26) if compact_rows else sp(32)
            sec_h = sp(22) if compact_rows else sp(26)
            cur_y = nav_top
            for nav in self._nav_pool:
                h_step = sec_h if nav["kind"] == "sec" else item_h
                visible = (cur_y + h_step <= bot_top)
                if nav["kind"] == "sec":
                    c.itemconfigure(nav["div"], state="normal" if visible else "hidden")
                    c.itemconfigure(nav["lbl"], state="normal" if (visible and not sb_cmp) else "hidden")
                    if visible:
                        c.coords(nav["div"], in_x + sp(10), cur_y + sp(5), in_x + in_w - sp(10), cur_y + sp(5))
                        if not sb_cmp:
                            c.coords(nav["lbl"], in_x + sp(10), cur_y + sp(12))
                else:
                    act = nav.get("is_active", False)
                    hov = nav.get("is_hovered", False)
                    if sb_cmp:
                        cx_i = (in_w // 2) if in_w <= sp(54) else sp(23)
                        px1, py1, px2, py2 = in_x + max(sp(4), cx_i - sp(17)), cur_y + sp(2), in_x + min(in_w - sp(4), cx_i + sp(17)), cur_y + h_step - sp(2)
                    else:
                        cx_i = in_w // 2
                        px1, py1, px2, py2 = in_x + sp(4), cur_y + sp(2), in_x + in_w - sp(4), cur_y + h_step - sp(2)
                    if visible and (act or hov):
                        pill_pts = round_rectangle_points(px1, py1, px2, py2, rad_btn)
                        c.coords(nav["pill"], *pill_pts)
                        c.itemconfigure(
                            nav["pill"],
                            state="normal",
                            fill=THEME["nav_active_fill"] if act else "#171e2b",
                            outline=THEME["nav_active_border"] if act else THEME["border"],
                        )
                    else:
                        c.itemconfigure(nav["pill"], state="hidden")
                    c.itemconfigure(nav["icon"], state="normal" if (visible and sb_cmp) else "hidden")
                    if visible and sb_cmp:
                        c.coords(nav["icon"], in_x + cx_i, cur_y + h_step // 2)
                        cnt_v = int(nav.get("count_num", 0))
                        if cnt_v > 0:
                            dx = in_x + cx_i + sp(7)
                            c.coords(nav["pip"], dx, cur_y + sp(5), dx + sp(7), cur_y + sp(12))
                            c.itemconfigure(nav["pip"], state="normal")
                        else:
                            c.itemconfigure(nav["pip"], state="hidden")
                    else:
                        c.itemconfigure(nav["pip"], state="hidden")
                    lbl_st = "normal" if (visible and not sb_cmp) else "hidden"
                    c.itemconfigure(nav["lbl"], state=lbl_st)
                    c.itemconfigure(nav["cnt"], state=lbl_st)
                    if lbl_st == "normal":
                        c.coords(nav["lbl"], in_x + sp(14), cur_y + h_step // 2)
                        c.coords(nav["cnt"], in_x + in_w - sp(14), cur_y + h_step // 2)
                cur_y += h_step

            st_vis = "normal" if not sb_cmp else "hidden"
            for sk in ("st_div", "st_title", "st_path", "st_btn_img"):
                c.itemconfigure(it[sk], state=st_vis)
            c.itemconfigure(it["sb_cfolder_img"], state="normal" if sb_cmp else "hidden")
            if sb_cmp:
                c.coords(it["sb_cfolder_img"], in_x + sp(6), bot_top + sp(20))
            else:
                c.coords(it["st_div"], in_x + sp(12), bot_top + 1, in_x + in_w - sp(12), bot_top + 1)
                btn_h = sp(26) if compact_rows else sp(28)
                btn_w = max(sp(40), in_w - sp(20))
                btn_y = bot_top + (max(sp(22), bot_h - btn_h - sp(4)) if compact_rows else sp(48))
                open_ph = self._get_live_btn_photo("open", btn_w, btn_h, rad_btn, "secondary_card", snap["open_folder_txt"], "folder", "normal")
                c.coords(it["st_btn_img"], in_x + sp(10), btn_y)
                c.itemconfigure(it["st_btn_img"], image=open_ph)
                if compact_rows:
                    t_str = f"{snap['storage_title']}:"
                    c.coords(it["st_title"], in_x + sp(12), bot_top + sp(12))
                    c.itemconfigure(it["st_title"], text=t_str)
                    tw_st = self._measure_raw(t_str + " ", (FONT_FAMILY, 8))
                    c.coords(it["st_path"], in_x + sp(12) + tw_st, bot_top + sp(12))
                else:
                    c.coords(it["st_title"], in_x + sp(12), bot_top + sp(15))
                    c.itemconfigure(it["st_title"], text=snap["storage_title"])
                    c.coords(it["st_path"], in_x + sp(12), bot_top + sp(32))
                c.itemconfigure(it["st_path"], text=snap["storage_path"])

        # Header Row (using shared compute_header_layout + 3-slice Search + alpha-masked buttons)
        hdr_h = sp(40)
        hdr_mid_y = body_top + (hdr_h // 2)
        title_sz_init = 14 if rw < sp(620) else 16
        if snap.get("title_reqw_cur", 0) > 0 and abs(rw - snap.get("hdr_w_cur", -9999)) <= 2:
            title_w = int(snap["title_reqw_cur"])
        else:
            title_w = self._measure_raw(snap["page_title"], (FONT_DISPLAY, title_sz_init, "bold")) + snap.get("title_pad", 5)
        add_w, add_h = snap["add_w"], snap["add_h"]
        opts_w, opts_h = snap["opts_w"], snap["opts_h"]
        title_sz, sw_cap = compute_header_layout(rw, title_w, add_w, opts_w, scale=s)

        c.coords(it["hdr_title"], rx + 3, hdr_mid_y)
        c.itemconfigure(it["hdr_title"], font=(FONT_DISPLAY, title_sz, "bold"), text=snap["page_title"])

        add_x1 = (rx + rw) - add_w
        add_y1 = body_top + max(0, (hdr_h - add_h) // 2)
        add_ph = self._get_live_btn_photo("add", add_w, add_h, rad_btn, "primary", snap["add_txt"], "add", "normal")
        c.coords(it["add_img"], add_x1, add_y1)
        c.itemconfigure(it["add_img"], image=add_ph)

        opts_x1 = add_x1 - sp(8) - opts_w
        opts_y1 = body_top + max(0, (hdr_h - opts_h) // 2)
        c.coords(it["opts_img"], opts_x1, opts_y1)

        s_h = snap["search_h"]
        s_lw = snap["search_lw"]
        s_rw = snap["search_rw"]
        sx2 = opts_x1 - sp(8)
        sx1 = sx2 - max(s_lw + s_rw + 1, sw_cap)
        s_y1 = body_top + max(0, (hdr_h - s_h) // 2)
        mid_w = max(1, (sx2 - sx1) - s_lw - s_rw)
        c.coords(it["search_left_img"], sx1, s_y1)
        c.coords(it["search_mid_img"], sx1 + s_lw, s_y1)
        mid_ph = self._get_search_mid_photo(mid_w)
        if mid_ph is not None:
            c.itemconfigure(it["search_mid_img"], image=mid_ph)
        c.coords(it["search_right_img"], sx2 - s_rw, s_y1)

        s_mid_y = s_y1 + (s_h // 2)
        c.coords(it["search_txt"], sx1 + sp(32) + 1, s_mid_y)
        if snap["has_query"]:
            disp_s = self._fit_text(snap["search_query"], max(sp(20), (sx2 - sx1) - sp(64)), FONT_BODY)
            c.itemconfigure(it["search_txt"], text=disp_s, fill=THEME["text_primary"])
            c.coords(it["search_clear"], sx2 - sp(16), s_mid_y)
            c.itemconfigure(it["search_clear"], state="normal")
        elif snap["search_focused"]:
            c.itemconfigure(it["search_txt"], text="", fill=THEME["text_primary"])
            c.itemconfigure(it["search_clear"], state="hidden")
        else:
            ph_full = snap["search_ph"]
            if abs(sw_cap - snap.get("search_cap_w", -9999)) <= 2 and snap.get("search_active_ph"):
                short_ph = snap["search_active_ph"]
            else:
                short_ph = tr("tb_search_placeholder_short") if sw_cap <= sp(140) else ph_full
            disp_s = self._clip_text_raw(short_ph, max(sp(20), (sx2 - sx1) - sp(64)), FONT_BODY)
            c.itemconfigure(it["search_txt"], text=disp_s, fill=THEME["text_secondary"])
            c.itemconfigure(it["search_clear"], state="hidden")

        # Contextual Toolbar (LEFT-aligned after selection label at exact packed spacing!)
        ctx_y = vlay["ctx_y"]
        ctx_h = sp(32)
        cm = compute_contextual_bar_metrics(rw, scale=s)
        d_padx = cm["btn_padx"] - snap.get("ctx_padx", sp(11))
        cur_cx = rx
        c.coords(it["ctx_sel"], cur_cx + 3, ctx_mid_y)
        cur_cx += snap["sel_w"] + cm["gap_sel"]

        p_w, p_h = max(sp(16), snap["p_w"] + 2 * d_padx), snap["p_h"]
        d_w, d_h = max(sp(16), snap["d_w"] + 2 * d_padx), snap["d_h"]
        c_w, c_h = max(sp(16), snap["c_w"] + 2 * d_padx), snap["c_h"]

        p_ph = self._get_live_btn_photo("p", p_w, p_h, rad_btn, "toolbar", snap["pause_txt"], snap["pause_icon"], snap["pause_state"])
        c.coords(it["ctx_p_img"], cur_cx, ctx_y + (ctx_h - p_h) // 2)
        c.itemconfigure(it["ctx_p_img"], image=p_ph)
        cur_cx += p_w + cm["gap_p"]

        d_ph = self._get_live_btn_photo("d", d_w, d_h, rad_btn, "danger", snap["del_txt"], "delete", snap["del_state"])
        c.coords(it["ctx_d_img"], cur_cx, ctx_y + (ctx_h - d_h) // 2)
        c.itemconfigure(it["ctx_d_img"], image=d_ph)
        cur_cx += d_w + cm["gap_d"]

        c.coords(it["ctx_sep"], cur_cx, ctx_mid_y - sp(9), cur_cx, ctx_mid_y + sp(9))
        cur_cx += 1 + cm["gap_sep"]

        c_ph = self._get_live_btn_photo("c", c_w, c_h, rad_btn, "toolbar", snap["clean_txt"], "clear", snap["clean_state"])
        c.coords(it["ctx_c_img"], cur_cx, ctx_y + (ctx_h - c_h) // 2)
        c.itemconfigure(it["ctx_c_img"], image=c_ph)
        cur_cx += c_w + cm["gap_c"]

        sa_txt = "" if cm["compact_start_all"] else snap["sa_full_txt"]
        if sa_txt == snap["sa_cur_txt"]:
            sa_w = max(sp(16), snap["sa_w"] + 2 * d_padx)
        else:
            sa_tw = 0 if not sa_txt else snap["sa_full_tw"]
            sa_w = max(sp(16), sa_tw + sp(22) + 2 * cm["btn_padx"])
        sa_h = snap["sa_h"]
        sa_ph = self._get_live_btn_photo("sa", sa_w, sa_h, rad_btn, "toolbar", sa_txt, "resume", snap["sa_state"])
        c.coords(it["ctx_sa_img"], cur_cx, ctx_y + (ctx_h - sa_h) // 2)
        c.itemconfigure(it["ctx_sa_img"], image=sa_ph)

        # Transfer Strip (shared TransferStripPanel._compute_layout + _build_sparkline_photo!)
        lay = self.app.stat_bar._compute_layout(rw, strip_h)
        self.app.stat_bar._spark_visible = lay["show_spark"]
        smid_y = strip_y + (strip_h // 2)
        st_dx, st_dy = lay["speed_title_pos"]
        sn_dx, sn_dy = lay["speed_num_pos"]
        su_dx, su_dy = lay["speed_unit_pos"]
        c.coords(it["sp_t"], rx + st_dx, smid_y + st_dy)
        c.itemconfigure(it["sp_t"], text=snap["speed_title"])
        c.coords(it["sp_n"], rx + sn_dx, smid_y + sn_dy)
        c.itemconfigure(it["sp_n"], text=snap["speed_num"], font=lay["font_num"])
        c.coords(it["sp_u"], rx + su_dx, smid_y + su_dy)
        c.itemconfigure(it["sp_u"], text=snap["speed_unit"], font=lay["font_unit"])

        if lay["show_spark"] and lay["spark_w"] >= sp(180):
            spark_h = max(sp(36), strip_h - sp(32))
            sx = rx + lay["spark_x1"]
            sw_cur = lay["spark_w"]
            sy = strip_y + ((strip_h - spark_h) // 2) + sp(2)
            hist = snap["history"] or [0.0] * 60
            hist_sig = tuple(round(float(v), 1) for v in hist[-60:])
            eng_s = AmbientMeshEngine.get_shared()
            bg_cap_st = self._bg_caps.get("strip")
            can_rgb_comp = (
                bg_cap_st is not None
                and bg_cap_st[0] <= eng_s.width
                and bg_cap_st[1] <= eng_s.height
            )
            if can_rgb_comp:
                bg_mx = bg_cap_st[2] + (sx - rx)
                bg_my = bg_cap_st[3] + (sy - strip_y)
                can_rgb_comp = (
                    bg_mx >= 0
                    and bg_my >= 0
                    and (bg_mx + sw_cur) <= eng_s.width
                    and (bg_my + spark_h) <= eng_s.height
                )
            else:
                bg_mx = bg_my = -1
            opaque_s = is_opaque_mode()
            s_key = (sw_cur, spark_h, hist_sig, bg_mx, bg_my, opaque_s) if can_rgb_comp else (sw_cur, spark_h, hist_sig)
            sp_ph = self._spark_cache.get(s_key)
            if sp_ph is None:
                base_pil_entry = self._spark_cache.get(("__base_pil__", spark_h, hist_sig))
                if base_pil_entry is None and self._right_only:
                    base_pil_entry = getattr(self.app.stat_bar, "_spark_pil", None)
                if base_pil_entry is not None and (self._right_only or (self._last_dims != (0, 0) and getattr(self.app.root, "_window_resizing", False))):
                    from PIL import Image, ImageTk

                    sp_im = base_pil_entry.resize((sw_cur, spark_h), Image.Resampling.BILINEAR)
                    if can_rgb_comp:
                        comp_s = eng_s.crop_tinted_mesh(GLASS_FILL_RGBA, bg_mx, bg_my, sw_cur, spark_h)
                        comp_s.paste(sp_im, (0, 0), sp_im)
                        sp_im = comp_s
                    sp_ph = ImageTk.PhotoImage(sp_im, master=self.canvas)
                else:
                    sp_ph = self.app.stat_bar._build_sparkline_photo(sw_cur, spark_h, hist)
                    sp_raw = getattr(self.app.stat_bar, "_spark_pil", None)
                    if sp_ph is not None and sp_raw is not None:
                        self._spark_cache[("__base_pil__", spark_h, hist_sig)] = sp_raw
                        if can_rgb_comp:
                            from PIL import Image, ImageTk

                            sp_im = sp_raw if sp_raw.size == (sw_cur, spark_h) else sp_raw.resize((sw_cur, spark_h), Image.Resampling.BILINEAR)
                            comp_s = eng_s.crop_tinted_mesh(GLASS_FILL_RGBA, bg_mx, bg_my, sw_cur, spark_h)
                            comp_s.paste(sp_im, (0, 0), sp_im)
                            sp_ph = ImageTk.PhotoImage(comp_s, master=self.canvas)
                if sp_ph is not None:
                    if len(self._spark_cache) >= 48:
                        self._spark_cache.clear()
                        if getattr(self.app.stat_bar, "_spark_pil", None) is not None:
                            self._spark_cache[("__base_pil__", spark_h, hist_sig)] = self.app.stat_bar._spark_pil
                    self._spark_cache[s_key] = sp_ph
            if sp_ph is not None:
                c.coords(it["sp_img"], sx, sy)
                c.itemconfigure(it["sp_img"], image=sp_ph, state="normal")
            else:
                c.itemconfigure(it["sp_img"], state="hidden")
        else:
            c.itemconfigure(it["sp_img"], state="hidden")

        for idx_m, (xt_m, dyt_m, ct_m, xv_m, dyv_m, cv_m) in enumerate(lay["metric_rows"]):
            c.coords(it[f"st_c{idx_m}_t"], rx + xt_m, smid_y + dyt_m)
            c.itemconfigure(it[f"st_c{idx_m}_t"], text=ct_m)
            c.coords(it[f"st_c{idx_m}_v"], rx + xv_m, smid_y + dyv_m)
            c.itemconfigure(it[f"st_c{idx_m}_v"], text=cv_m, font=lay["font_mval"])

        # Single-source Table via GlassTableView.paint_overlay_table (Requirement #3)
        if paint_table:
            self._paint_table(win_w, win_h)

        # Single-source Details Panel via paint_details_surface
        has_pre_det = self._pre_det_pil is not None or self._pre_det_photo is not None
        if not (has_pre_det and not self._det_ov_state):
            det_snap = snap.get("det_snap") if (dm["open"] and not has_pre_det) else {"mode": "hidden"}
            paint_details_surface(
                c,
                self._det_ov_state,
                det_snap,
                ox=dm["det_x"],
                oy=dm["det_y"],
                pw=dm["det_w"],
                ph=dm["det_h"],
                dpi=self._dpi,
                content_alpha=1.0,
                overlay_mode=dm["overlay"],
                copied_active=bool(snap.get("det_copied", False)),
                tags="ov_det_fg",
            )
        self._enforce_layer_order()

        # Statusbar
        if not self._right_only:
            sb_top = win_h - sp(29)
            sb_mid_y = sb_top + 1 + (sp(28) // 2)
            c.coords(it["sb_div"], 0, sb_top, win_w, sb_top)
            c.coords(it["sb_l"], body_top, sb_mid_y)
            c.coords(it["sb_r"], win_w - body_top, sb_mid_y)

    def finish(self, restore_ui: bool = True, resume_shimmer: bool = True):
        if not self.active or getattr(self, "_finishing", False):
            return
        self._finishing = True
        app = self.app
        s = getattr(self, "_scale", getattr(app, "_dpi_scale", 1.0))
        sp = lambda v: scale_dim(v, s)
        try:
            tk.Misc.lift(self.canvas)
            app.statusbar_outer.pack(side=tk.BOTTOM, fill=tk.X)
            app.paned.pack(fill=tk.BOTH, expand=True, padx=sp(16), pady=(sp(16), sp(12)))
            try:
                app.root._window_resizing = False  # type: ignore[attr-defined]
            except Exception:
                pass
            app.paned._manual_layout = False
            app._last_paned_dims = None
            if restore_ui:
                app._adapt_window_density(app.root.winfo_height())
                app._flush_paned_geometry()
                if hasattr(app, "tree") and hasattr(app.tree, "set_resizing"):
                    app.tree.set_resizing(False, resume_shimmer=resume_shimmer)
                app._refresh_sidebar_glass(force=False)
                app._refresh_right_glass(force=False)
                if hasattr(app, "stat_bar") and hasattr(app.stat_bar, "_redraw_fg"):
                    app.stat_bar._redraw_fg(force=False)
                app.root.update_idletasks()
            elif hasattr(app, "tree") and hasattr(app.tree, "set_resizing"):
                app.tree.set_resizing(False, resume_shimmer=resume_shimmer)
        finally:
            self._finishing = False
            self.active = False
            try:
                self.canvas.place_forget()
                self.canvas.delete("all")
            except Exception:
                pass
            if restore_ui:
                try:
                    app.root.update_idletasks()
                    app._force_win32_repaint()
                except Exception:
                    pass
            self._items.clear()
            self._tbl_ov_state.clear()
            self._det_ov_state.clear()
            self._nav_pool.clear()
            self._photos.clear()
            self._backdrop_photos.clear()
            self._crop_pils.clear()
            self._crop_sigs.clear()
            self._dyn_btn_photos.clear()
            self._spark_cache.clear()
            self._rim_cache.clear()
            self._bg_caps.clear()
            self._snap.clear()
            self._fit_cache.clear()
            self._raw_measure.clear()
            self._last_dims = (0, 0)

    @classmethod
    def render_scene_into(
        cls,
        app: "JPDApp",
        target_canvas: tk.Canvas,
        win_w: int,
        win_h: int,
        *,
        pre_im_win: Any = None,
        det_override: Optional[tuple[bool, int, dict[str, Any], bool]] = None,
        right_only: bool = True,
        pre_det_pil: Any = None,
        shared_caches: Optional[dict[str, Any]] = None,
    ) -> "_WindowResizeOverlay":
        sc = cls(app, canvas=target_canvas, right_only=right_only)
        sc._pre_det_pil = pre_det_pil
        if shared_caches is not None:
            sc._backdrop_photos = shared_caches.setdefault("backdrops", {})
            sc._rim_cache = shared_caches.setdefault("rims", {})
            sc._fonts = shared_caches.setdefault("fonts", {})
        orig_spark_vis = getattr(app.stat_bar, "_spark_visible", None) if hasattr(app, "stat_bar") else None
        try:
            sc._capture_snapshot(win_w, win_h, pre_im_win=pre_im_win, det_override=det_override)
            sc._ensure_backdrops(win_w, win_h)
            sc._build_items()
            sc.active = True
            sc.render(win_w, win_h)
            sc.active = False
            parent_ov = getattr(app, "_resize_overlay", None)
            if parent_ov is not None and parent_ov is not sc:
                if parent_ov._perm_cut is None and sc._perm_cut is not None:
                    parent_ov._perm_cut = sc._perm_cut
                    parent_ov._perm_cut_det_ov = sc._perm_cut_det_ov
                    parent_ov._perm_cut_opaque = sc._perm_cut_opaque
                if not parent_ov._rim_masters and sc._rim_masters:
                    parent_ov._rim_masters = sc._rim_masters
        finally:
            if orig_spark_vis is not None and hasattr(app, "stat_bar"):
                app.stat_bar._spark_visible = orig_spark_vis
        return sc
