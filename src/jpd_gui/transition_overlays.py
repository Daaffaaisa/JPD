"""High-FPS transition compositor overlays for sidebar collapse/expand and Details panel."""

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
from jpd_gui.resize_overlay import _WindowResizeOverlay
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
    get_window_dpi,
    interpolate_color,
    is_opaque_mode,
    is_reduced_motion,
    render_button_rgba,
    round_rectangle_points,
    scale_px,
)


class _SidebarTransitionOverlay:
    """High-FPS stationary Canvas compositor used exclusively while animating sidebar transitions.

    Avoids resizing 15+ nested Win32 HWNDs per frame (~120-210ms) so collapse/expand/hide/show
    runs at 60+ FPS in lockstep with zero HWND unmaps, zero black blinks, and zero right-edge lag.
    """

    def __init__(self, app: "JPDApp"):
        self.app = app
        self.canvas = tk.Canvas(app.paned.container, bg=THEME["bg_dark"], highlightthickness=0, bd=0)
        self.active: bool = False
        self.mode: str = "compact"
        self.anim_dims: tuple[int, int] = (0, 0)
        self.cur_sb_x: int = 0
        self.cur_sb_w: int = SIDEBAR_WIDTH_EXPANDED
        self.cur_fade: float = 1.0
        self.cur_compact: bool = False
        self._snap: dict[str, Any] = {}
        self._photos: dict[str, Any] = {}
        self._fonts: dict[Any, tkfont.Font] = {}
        self._fit_cache: dict[tuple[Any, ...], str] = {}
        self._raw_measure: dict[tuple[str, Any], int] = {}
        self._prefix_tables: dict[Any, Any] = {}
        self._base_ids: set[int] = set()
        self._rp_handles: dict[str, Any] = {}
        self._sb_built_sig: Optional[tuple[Any, ...]] = None
        self._sb_last_x: int = 0
        self._sb_top_id: Optional[int] = None
        self._gap_sb_id: Optional[int] = None
        self._gap_left_id: Optional[int] = None

    def _font(self, spec: Any) -> tkfont.Font:
        f = self._fonts.get(spec)
        if f is None:
            f = tkfont.Font(root=self.canvas, font=spec)
            self._fonts[spec] = f
        return f

    def _fit_text(self, text: str, max_w: int, spec: Any) -> str:
        if max_w <= 6 or not text:
            return ""
        ck = (text, max_w, spec)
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
        elif (text, spec) in getattr(self, "_prefix_tables", {}):
            pts = self._prefix_tables[(text, spec)]
            cut = 0
            for idx_p in range(1, len(pts)):
                c1, w1 = pts[idx_p]
                if w1 > max_w:
                    c0, w0 = pts[idx_p - 1]
                    frac = max(0.0, min(1.0, (max_w - w0) / max(1, w1 - w0)))
                    cut = c0 + int((c1 - c0) * frac)
                    break
                cut = c1
            res = (text[:cut] + "…") if cut > 0 else "…"
        else:
            lo = max(0, min(len(text), int(len(text) * max(0.05, (max_w - 10) / max(1, raw_w)))))
            hi = len(text)
            if f.measure(text[:lo] + "…") > max_w:
                hi = lo
                lo = 0
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if f.measure(text[:mid] + "…") <= max_w:
                    lo = mid
                else:
                    hi = mid - 1
            res = (text[:lo] + "…") if lo > 0 else "…"
        if len(self._fit_cache) > 512:
            self._fit_cache.clear()
        self._fit_cache[ck] = res
        return res

    def begin(
        self,
        mode: str,
        start_sb_x: int,
        start_sb_w: int,
        start_fade: float,
        start_compact: bool,
        target_sb_w: int,
        target_visible: bool,
    ) -> bool:
        app = self.app
        cont = app.paned.container
        cw_full = cont.winfo_width()
        ch = cont.winfo_height()
        if cw_full < 120 or ch < 80:
            return False

        # When Details is docked on the right, constrain sidebar/center transition overlay to left of Details
        s = max(1.0, float(getattr(app, "_dpi_scale", 1.0)))
        self._scale = s
        sp = lambda v: scale_dim(v, s)
        det_w = int(getattr(app.paned, "_details_width", 0) or 0)
        det_docked = det_w > 0 and not bool(getattr(app.paned, "_details_overlay", False))
        cw = max(sp(120), cw_full - (det_w + min(sp(16), int(round(sp(16) * det_w / max(1, get_details_panel_width(s))))))) if det_docked else cw_full

        retarget_ok = self.active and self.anim_dims == (cw, ch) and bool(self._snap)
        self.mode = mode
        if not retarget_ok:
            self._capture_snapshot(cw, ch, target_sb_w, target_visible)
        else:
            self._retarget_cols(target_sb_w, target_visible)

        self.cur_sb_x = int(start_sb_x)
        self.cur_sb_w = int(start_sb_w)
        self.cur_fade = float(start_fade)
        self.cur_compact = bool(start_compact)
        self.active = True

        # Render frame 0 BEFORE placing/mapping canvas so no empty black frame can ever show
        self.canvas.configure(width=cw, height=ch)
        if not retarget_ok:
            self.canvas.delete("all")
            self._base_ids.clear()
            self._rp_handles.clear()
            self._sb_built_sig = None
            self._sb_top_id = None
            self._gap_sb_id = None
            self._gap_left_id = None
        self.render(self.cur_sb_x, self.cur_sb_w, self.cur_fade, self.cur_compact)
        app.paned._manual_layout = True
        self.canvas.place(x=0, y=0, width=cw, height=ch)
        tk.Misc.lift(self.canvas)
        return True

    def _retarget_cols(self, target_sb_w: int, target_visible: bool):
        snap = self._snap
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        cw = snap["cw"]
        tpad = snap["tpad"]
        sb_col_w = snap["sb_col_w"]
        target_rw = max(sp(100), cw - ((target_sb_w + sp(16)) if target_visible else 0))
        target_vw = max(sp(100), target_rw - (2 * tpad) - sb_col_w)
        snap["end_cols"] = self.app.tree.compute_column_widths(target_vw)

    def _capture_snapshot(self, cw: int, ch: int, target_sb_w: int, target_visible: bool):
        app = self.app
        cont = app.paned.container
        top = app.root
        pan_rx = max(0, cont.winfo_rootx() - top.winfo_rootx())
        pan_ry = max(0, cont.winfo_rooty() - top.winfo_rooty())
        cont_top_y = cont.winfo_rooty()

        s = max(1.0, float(getattr(app, "_dpi_scale", 1.0)))
        self._scale = s
        sp = lambda v: scale_dim(v, s)
        hdr_h = app.stat_bar.winfo_y() if app.stat_bar.winfo_y() >= sp(30) else sp(54)
        stat_h = app.stat_bar.winfo_height()
        if stat_h < sp(40):
            stat_h = sp(92)
        tc_y = app.table_container.winfo_y() if app.table_container.winfo_y() >= (hdr_h + stat_h) else (hdr_h + stat_h + sp(60))
        stat_gap = max(sp(8), tc_y - (hdr_h + stat_h))
        tpad = app.table_container._calc_pad()

        eng = AmbientMeshEngine.get_shared()
        folder_photo = None
        try:
            from PIL import ImageTk

            pil_f = get_hd_icon_image("folder", size=sp(14))
            if pil_f is not None:
                folder_photo = ImageTk.PhotoImage(pil_f, master=self.canvas)
        except Exception:
            folder_photo = None
        self._photos = {
            "mesh_hdr": eng.create_glass_backdrop(cw, hdr_h, pan_rx, pan_ry, GLASS_FILL_RGBA, master=self.canvas),
            "mesh_kpi": eng.create_glass_backdrop(cw, stat_h, pan_rx, pan_ry + hdr_h, GLASS_FILL_RGBA, master=self.canvas),
            "mesh_ctx": eng.create_glass_backdrop(cw, stat_gap, pan_rx, pan_ry + hdr_h + stat_h, GLASS_FILL_RGBA, master=self.canvas),
            "mesh_body": eng.create_glass_backdrop(cw, max(2, ch - tc_y), pan_rx, pan_ry + tc_y, TABLE_SURFACE_RGBA, master=self.canvas),
            "kpi_c": eng.get_corner_cutout_overlays(RADIUS_LG, THEME["bg_dark"], GLASS_BORDER_RGBA, True, False, self.canvas),
            "tbl_c": eng.get_corner_cutout_overlays(RADIUS_LG, THEME["bg_dark"], GLASS_BORDER_RGBA, True, False, self.canvas),
            "folder_ico": folder_photo,
            "sb_tops": {},
            "empty_cards": {},
        }

        # Sidebar capture (handle case where sidebar was hidden/unmapped safely)
        sb_mapped = bool(app.sidebar_frame.winfo_ismapped())
        pad_x_ref, pad_y_ref = app.sidebar_frame._calc_pads(app.sidebar_frame.winfo_width() if sb_mapped else (get_sidebar_width_compact(s) if app.sidebar_compact else get_sidebar_width_expanded(s)))
        nav_top_y = (app.nav_scroller.canvas.winfo_rooty() - cont_top_y) if sb_mapped else (pad_y_ref + sp(26))
        sb_bot_y = (app.sidebar_bottom.winfo_rooty() - cont_top_y) if sb_mapped else max(nav_top_y + sp(40), ch - pad_y_ref - sp(82))
        nav_bot_y = (nav_top_y + app.nav_scroller.canvas.winfo_height()) if sb_mapped else sb_bot_y

        scroll_y = 0
        try:
            scroll_y = int(app.nav_scroller.canvas.canvasy(0))
        except Exception:
            scroll_y = 0

        nav_entries: list[dict[str, Any]] = []
        # Deterministic vertical offsets cleanly matching packed scroller order when unmapped
        cur_y = nav_top_y - scroll_y
        ordered_entries = [
            *[("item", app.sidebar_items[k], sp(32)) for k in ("all", "in_progress", "finished", "failed") if k in app.sidebar_items],
            ("sec", app.frame_sec_kategori, sp(26)),
            *[("item", app.sidebar_items[k], sp(32)) for k in ("video", "music", "pictures", "programs", "documents", "compressed") if k in app.sidebar_items],
        ]
        for kind, widget, fallback_h in ordered_entries:
            h = widget.winfo_height() if (sb_mapped and widget.winfo_height() >= 10) else fallback_h
            wy = (widget.winfo_rooty() - cont_top_y) if sb_mapped else cur_y
            cur_y += h
            if kind == "sec":
                nav_entries.append({
                    "kind": "sec",
                    "y": wy,
                    "h": h,
                    "text": widget.label_adapter.cget("text"),
                    "fg": widget.label_adapter.cget("fg"),
                    "show_divider": bool(widget.show_divider),
                })
            else:
                nav_entries.append({
                    "kind": "item",
                    "y": wy,
                    "h": h,
                    "key": widget.key,
                    "icon": widget.icon_glyph,
                    "text": widget.raw_text,
                    "count": int(widget.count),
                    "is_active": bool(widget.is_active),
                    "is_hovered": bool(widget.is_hovered),
                })

        # Transfer strip snapshot
        strip_info = {
            "speed_title": app.stat_bar._speed_title,
            "speed_num": app.stat_bar._speed_num,
            "speed_unit": app.stat_bar._speed_unit,
            "run_title": app.stat_bar._lbl_run_title,
            "q_title": app.stat_bar._lbl_q_title,
            "files_title": app.stat_bar._lbl_files_title,
            "run_val": str(app.stat_bar._running_count),
            "q_val": str(app.stat_bar._queued_count),
            "files_val": str(app.stat_bar._files_count),
        }

        # Table metadata (rendering uses GlassTableView.paint_overlay_table single source of truth)
        tree = app.tree
        sb_col_w = tree.scrollbar.winfo_width() if tree.scrollbar.winfo_ismapped() else 8

        self.anim_dims = (cw, ch)
        self._fit_cache.clear()
        self._raw_measure.clear()
        page_title = app.lbl_page_title.cget("text") if hasattr(app, "lbl_page_title") else tr("nav_all")
        title_x_off = 3
        title_cy = 20
        try:
            if hasattr(app, "lbl_page_title") and app.lbl_page_title.winfo_ismapped():
                th_lbl = int(app.lbl_page_title.winfo_height() or 40)
                ty_rel = int(app.lbl_page_title.winfo_rooty() - cont_top_y)
                if 0 <= ty_rel <= hdr_h and th_lbl >= 12:
                    title_cy = ty_rel + (th_lbl // 2)
        except Exception:
            pass
        self._snap = {
            "cw": cw,
            "ch": ch,
            "pan_rx": pan_rx,
            "pan_ry": pan_ry,
            "hdr_h": hdr_h,
            "stat_h": stat_h,
            "stat_gap": stat_gap,
            "tc_y": tc_y,
            "tpad": tpad,
            "nav_top_y": nav_top_y,
            "nav_bot_y": nav_bot_y,
            "sb_bot_y": sb_bot_y,
            "page_title": page_title,
            "title_x_off": title_x_off,
            "title_cy": title_cy,
            "nav_title": tr("sec_library"),
            "nav_title_fg": app.lbl_sec_pustaka.cget("fg") if hasattr(app, "lbl_sec_pustaka") else THEME["text_tertiary"],
            "sec_storage": tr("sec_saving_to"),
            "storage_path": app.storage_card.lbl_path.cget("text"),
            "storage_btn": app.storage_card.btn_open.cget("text"),
            "nav_entries": nav_entries,
            "strip_info": strip_info,
            "speed_history": list(getattr(app.stat_bar, "_history", [])[-60:]),
            "sb_col_w": sb_col_w,
            "start_sb_w": max(1, int(app.sidebar_frame.winfo_width() or SIDEBAR_WIDTH_EXPANDED)),
        }

    def _create_rounded_outline(self, x1: int, y1: int, x2: int, y2: int, ckey: str, tags: str) -> dict[str, Any]:
        tl, tr_i, bl, br, top_hex, bot_hex, border_hex, pad = self._photos[ckey]
        c = self.canvas
        h = {
            "top": c.create_line(x1 + pad, y1, x2 - pad, y1, fill=top_hex, width=1, tags=tags),
            "bot": c.create_line(x1 + pad, y2 - 1, x2 - pad, y2 - 1, fill=bot_hex, width=1, tags=tags),
            "left": c.create_line(x1, y1 + pad, x1, y2 - pad, fill=border_hex, width=1, tags=tags),
            "right": c.create_line(x2 - 1, y1 + pad, x2 - 1, y2 - pad, fill=border_hex, width=1, tags=tags),
            "tl": c.create_image(x1, y1, image=tl, anchor=tk.NW, tags=tags),
            "bl": c.create_image(x1, y2 - pad, image=bl, anchor=tk.NW, tags=tags),
            "tr": c.create_image(x2 - pad, y1, image=tr_i, anchor=tk.NW, tags=tags),
            "br": c.create_image(x2 - pad, y2 - pad, image=br, anchor=tk.NW, tags=tags),
            "pad": pad,
            "vis": True,
            "lvis": True,
            "cvis": True,
        }
        return h

    def _move_rounded_outline(self, h: dict[str, Any], x1: int, y1: int, x2: int, y2: int):
        c = self.canvas
        pad = h["pad"]
        if x2 - x1 < 2 * pad + 2 or y2 - y1 < 2 * pad + 2:
            if h["vis"]:
                for k in ("top", "bot", "left", "right", "tl", "bl", "tr", "br"):
                    c.itemconfigure(h[k], state="hidden")
                h["vis"] = False
                h["lvis"] = False
                h["cvis"] = False
            return
        if not h["vis"]:
            for k in ("top", "bot", "tr", "br", "right"):
                c.itemconfigure(h[k], state="normal")
            h["vis"] = True
        c.coords(h["top"], max(0, x1 + pad), y1, x2 - pad, y1)
        c.coords(h["bot"], max(0, x1 + pad), y2 - 1, x2 - pad, y2 - 1)
        need_l = x1 >= 0
        if need_l != h["lvis"]:
            c.itemconfigure(h["left"], state="normal" if need_l else "hidden")
            h["lvis"] = need_l
        if need_l:
            c.coords(h["left"], x1, y1 + pad, x1, y2 - pad)
        c.coords(h["right"], x2 - 1, y1 + pad, x2 - 1, y2 - pad)
        need_c = x1 >= -pad
        if need_c != h["cvis"]:
            st_c = "normal" if need_c else "hidden"
            c.itemconfigure(h["tl"], state=st_c)
            c.itemconfigure(h["bl"], state=st_c)
            h["cvis"] = need_c
        if need_c:
            c.coords(h["tl"], x1, y1)
            c.coords(h["bl"], x1, y2 - pad)
        c.coords(h["tr"], x2 - pad, y1)
        c.coords(h["br"], x2 - pad, y2 - pad)

    def _draw_rounded_outline(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        ckey: str,
        tags: str = "ov_sb",
        right_edge: bool = True,
    ):
        tl, tr_i, bl, br, top_hex, bot_hex, border_hex, pad = self._photos[ckey]
        c = self.canvas
        if x2 - x1 < 2 * pad + 2 or y2 - y1 < 2 * pad + 2:
            return
        c.create_line(x1 + pad, y1, x2 - pad, y1, fill=top_hex, width=1, tags=tags)
        c.create_line(x1 + pad, y2 - 1, x2 - pad, y2 - 1, fill=bot_hex, width=1, tags=tags)
        if x1 >= 0:
            c.create_line(x1, y1 + pad, x1, y2 - pad, fill=border_hex, width=1, tags=tags)
        if right_edge:
            c.create_line(x2 - 1, y1 + pad, x2 - 1, y2 - pad, fill=border_hex, width=1, tags=tags)
        if x1 >= -pad:
            c.create_image(x1, y1, image=tl, anchor=tk.NW, tags=tags)
            c.create_image(x1, y2 - pad, image=bl, anchor=tk.NW, tags=tags)
        c.create_image(x2 - pad, y1, image=tr_i, anchor=tk.NW, tags=tags)
        c.create_image(x2 - pad, y2 - pad, image=br, anchor=tk.NW, tags=tags)

    def _draw_pill_outline(self, x1: int, y1: int, x2: int, y2: int, r: int, fill: str, outline: str, tags: str = "ov_sb"):
        draw_round_rectangle(self.canvas, x1, y1, x2, y2, r=r, fill=fill, outline=outline, width=1, tags=tags)

    def _draw_sidebar(self, sb_x: int, sb_w: int, fade_a: float, compact_inner: bool):
        c = self.canvas
        snap = self._snap
        ch = snap["ch"]
        sb_right = sb_x + sb_w

        # Fast-path horizontal drawer translation in visibility mode: 1 C move call!
        fade_bucket = 1.0 if fade_a >= 0.99 else round(fade_a, 3)
        sig = (sb_w, fade_bucket, compact_inner)
        if self.mode == "visibility" and self._sb_built_sig == sig and self._sb_built_sig is not None:
            dx = sb_x - self._sb_last_x
            if dx != 0:
                c.move("ov_sb", dx, 0)
                self._sb_last_x = sb_x
            return

        c.delete("ov_sb")
        self._sb_built_sig = sig
        self._sb_last_x = sb_x
        if sb_right <= 4:
            return

        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        pad_x, pad_y = (sp(5), sp(11)) if sb_w < sp(100) else (sp(8), sp(10))
        inner_x = sb_x + pad_x
        inner_w = max(sp(10), sb_w - (pad_x * 2))
        a = None if fade_a >= 0.99 else max(0.0, min(1.0, float(fade_a)))
        fade_base = THEME["surface_alt"]

        # 1. Header: LIBRARY section title + compact toggle icon
        if compact_inner:
            hb_sz = sp(26)
            hx = inner_x + max(sp(4), (inner_w - hb_sz) // 2)
            hy = pad_y + 1
            if hx + hb_sz > -sp(32):
                self._draw_pill_outline(hx, hy, hx + hb_sz, hy + hb_sz, 7, THEME["secondary_bg"], THEME["border"], tags="ov_sb")
                c.create_text(hx + (hb_sz // 2), hy + (hb_sz // 2), text="☰", fill=THEME["text_primary"], font=(FONT_DISPLAY, 9), anchor=tk.CENTER, tags="ov_sb")
        elif (a is None or a > 0.04) and inner_x + sp(12) < sb_right:
            tfg = snap["nav_title_fg"] if a is None else interpolate_color(fade_base, snap["nav_title_fg"], a)
            c.create_text(inner_x + sp(10), pad_y + sp(13), text=snap["nav_title"], fill=tfg, font=(FONT_DISPLAY, 7, "bold"), anchor=tk.W, tags="ov_sb")

        # 2. Nav items + Section headers clipped vertically inside scroller band
        ntop = snap["nav_top_y"]
        nbot = snap["nav_bot_y"]
        for entry in snap["nav_entries"]:
            ey = entry["y"]
            eh = entry["h"]
            if ey + eh <= ntop + 2 or ey >= nbot - 2:
                continue
            mid_y = ey + (eh // 2)
            if entry["kind"] == "sec":
                if not compact_inner and (a is None or a > 0.04):
                    sec_base = fade_base
                    if entry["show_divider"]:
                        div_col = THEME["glass_border"] if a is None else interpolate_color(sec_base, THEME["glass_border"], a)
                        if inner_x + sp(10) < inner_x + inner_w - sp(10):
                            c.create_line(inner_x + sp(10), ey + sp(5), inner_x + inner_w - sp(10), ey + sp(5), fill=div_col, width=1, tags="ov_sb")
                    s_fg = entry["fg"] if a is None else interpolate_color(sec_base, entry["fg"], a)
                    ty = ey + (sp(12) if entry["show_divider"] else sp(3))
                    c.create_text(inner_x + sp(10), ty, text=entry["text"], fill=s_fg, font=(FONT_DISPLAY, 7, "bold"), anchor=tk.NW, tags="ov_sb")
                continue

            is_active = entry["is_active"]
            is_hovered = entry["is_hovered"]
            count = entry["count"]

            if compact_inner:
                cx = inner_w // 2
                px1 = inner_x + max(sp(4), cx - sp(17))
                px2 = inner_x + min(inner_w - sp(4), cx + sp(17))
            else:
                px1 = inner_x + sp(4)
                px2 = inner_x + inner_w - sp(4)

            if px2 > -sp(40) and px2 - px1 >= sp(10):
                if is_active and (a is None or a > 0.03):
                    pfill = THEME["nav_active_fill"] if a is None else interpolate_color(fade_base, THEME["nav_active_fill"], a)
                    pout = THEME["nav_active_border"] if a is None else interpolate_color(fade_base, THEME["nav_active_border"], a)
                    self._draw_pill_outline(px1, ey + 2, px2, ey + eh - 2, RADIUS_BTN, pfill, pout, tags="ov_sb")
                elif is_hovered and (a is None or a > 0.05):
                    hfill = "#171e2b" if a is None else interpolate_color(fade_base, "#171e2b", a)
                    hout = THEME["border"] if a is None else interpolate_color(fade_base, THEME["border"], a)
                    self._draw_pill_outline(px1, ey + 2, px2, ey + eh - 2, RADIUS_BTN, hfill, hout, tags="ov_sb")

            if compact_inner:
                icon_x = inner_x + (inner_w // 2)
                if icon_x < sb_right - sp(4):
                    icon_fg = THEME["accent_glow"] if is_active else THEME["text_secondary"]
                    if a is not None and is_active:
                        icon_fg = interpolate_color(THEME["text_secondary"], THEME["accent_glow"], a)
                    c.create_text(icon_x, mid_y, text=entry["icon"], fill=icon_fg, font=(FONT_DISPLAY, 10), anchor=tk.CENTER, tags="ov_sb")
                    if count > 0 and (a is None or a > 0.04):
                        pip_fill = THEME["danger"] if a is None else interpolate_color(fade_base, THEME["danger"], a)
                        dx = icon_x + sp(7)
                        c.create_oval(dx, ey + sp(5), dx + sp(7), ey + sp(12), fill=pip_fill, outline=THEME["tree_bg"], width=1, tags="ov_sb")
            elif (a is None or a > 0.03) and inner_w >= sp(80):
                badge_str = str(count)
                bx2 = inner_x + inner_w - sp(14)
                bg_base = THEME["nav_active_fill"] if is_active else fade_base
                bfg = THEME["accent_glow"] if is_active else THEME["text_muted"]
                if a is not None:
                    bfg = interpolate_color(bg_base, bfg, a)
                if bx2 > inner_x + sp(42):
                    c.create_text(bx2, mid_y, text=badge_str, fill=bfg, font=(FONT_DISPLAY, 9, "bold" if is_active else "normal"), anchor=tk.E, tags="ov_sb")
                text_x = inner_x + sp(14)
                avail_w = max(sp(10), (bx2 - max(sp(18), len(badge_str) * sp(7) + sp(8))) - text_x - sp(6))
                if avail_w > sp(12):
                    t_spec = (FONT_DISPLAY if is_active else FONT_FAMILY, 9, "bold" if is_active else "normal")
                    disp = self._fit_text(entry["text"], avail_w, t_spec)
                    tfg = THEME["text_primary"] if is_active else THEME["text_secondary"]
                    if a is not None:
                        tfg = interpolate_color(bg_base, tfg, a)
                    c.create_text(text_x, mid_y, text=disp, fill=tfg, font=t_spec, anchor=tk.W, tags="ov_sb")

        # 3. Bottom Storage Block OR Compact Folder button
        sby = snap["sb_bot_y"]
        folder_ico = self._photos.get("folder_ico")
        ico_sz = sp(14)
        if compact_inner:
            if a is None or a > 0.03:
                cf_sz = sp(34)
                cx1, cy1 = inner_x + max(sp(4), (inner_w - cf_sz) // 2), sby + sp(20)
                fill = THEME["secondary_bg"] if a is None else interpolate_color(fade_base, THEME["secondary_bg"], a)
                brd = THEME["border"] if a is None else interpolate_color(fade_base, THEME["border"], a)
                tfg = THEME["text_primary"] if a is None else interpolate_color(fade_base, THEME["text_primary"], a)
                self._draw_pill_outline(cx1, cy1, cx1 + cf_sz, cy1 + cf_sz, 9, fill, brd, tags="ov_sb")
                if folder_ico is not None:
                    c.create_image(cx1 + (cf_sz // 2), cy1 + (cf_sz // 2), image=folder_ico, anchor=tk.CENTER, tags="ov_sb")
                else:
                    c.create_text(cx1 + (cf_sz // 2), cy1 + (cf_sz // 2), text="📁", fill=tfg, font=(FONT_DISPLAY, 9), anchor=tk.CENTER, tags="ov_sb")
        else:
            if (a is None or a > 0.03) and inner_w >= sp(70):
                cx1, cy1, cx2 = inner_x, sby, inner_x + inner_w
                if cx2 > -sp(20):
                    div_col = THEME["glass_border"] if a is None else interpolate_color(fade_base, THEME["glass_border"], a)
                    c.create_line(cx1 + sp(12), cy1 + 1, cx2 - sp(12), cy1 + 1, fill=div_col, width=1, tags="ov_sb")
                    st_col = THEME["text_muted"] if a is None else interpolate_color(fade_base, THEME["text_muted"], a)
                    sp_col = THEME["text_primary"] if a is None else interpolate_color(fade_base, THEME["text_primary"], a)
                    c.create_text(cx1 + sp(12), cy1 + sp(15), text=snap["sec_storage"], fill=st_col, font=(FONT_FAMILY, 8), anchor=tk.W, tags="ov_sb")
                    path_txt = self._fit_text(snap["storage_path"], max(sp(20), inner_w - sp(24)), (FONT_DISPLAY, 9, "bold"))
                    c.create_text(cx1 + sp(12), cy1 + sp(32), text=path_txt, fill=sp_col, font=(FONT_DISPLAY, 9, "bold"), anchor=tk.W, tags="ov_sb")
                    bx1, by1, bx2, by2 = cx1 + sp(10), cy1 + sp(48), cx2 - sp(10), cy1 + sp(76)
                    if bx2 - bx1 > sp(20):
                        bfill = THEME["secondary_bg"] if a is None else interpolate_color(fade_base, THEME["secondary_bg"], a)
                        bbrd = THEME["glass_border"] if a is None else interpolate_color(fade_base, THEME["glass_border"], a)
                        btfg = THEME["text_primary"] if a is None else interpolate_color(fade_base, THEME["text_primary"], a)
                        self._draw_pill_outline(bx1, by1, bx2, by2, RADIUS_BTN, bfill, bbrd, tags="ov_sb")
                        b_font = (FONT_FAMILY, 8, "bold")
                        avail_btn_w = max(sp(16), (bx2 - bx1) - (sp(32) if folder_ico is not None else sp(12)))
                        bdisp = self._fit_text(snap["storage_btn"], avail_btn_w, b_font)
                        if folder_ico is not None and (bx2 - bx1) >= sp(48):
                            tw = self._font(b_font).measure(bdisp)
                            total_bw = ico_sz + sp(6) + tw
                            sx_btn = max(bx1 + sp(8), bx1 + ((bx2 - bx1) - total_bw) // 2)
                            mid_by = (by1 + by2) // 2
                            c.create_image(sx_btn + (ico_sz // 2), mid_by, image=folder_ico, anchor=tk.CENTER, tags="ov_sb")
                            c.create_text(sx_btn + ico_sz + sp(6), mid_by, text=bdisp, fill=btfg, font=b_font, anchor=tk.W, tags="ov_sb")
                        else:
                            c.create_text((bx1 + bx2) // 2, (by1 + by2) // 2, text=bdisp, fill=btfg, font=b_font, anchor=tk.CENTER, tags="ov_sb")

        if sb_right >= 24:
            self._draw_rounded_outline(sb_x, 0, sb_right, ch, "tbl_c", tags="ov_sb")

    def _build_right_pane_items(self):
        c = self.canvas
        snap = self._snap
        cw = snap["cw"]
        ch = snap["ch"]
        hdr_h = snap["hdr_h"]
        stat_h = snap["stat_h"]
        stat_gap = snap["stat_gap"]
        tpad = snap["tpad"]
        gap_bg = THEME["bg_dark"]
        tc_y = snap["tc_y"]
        st_info = snap["strip_info"]

        h: dict[str, Any] = {
            "hdr_bg": c.create_rectangle(0, 0, cw, hdr_h, fill=gap_bg, outline="", tags="ov_rp"),
            "page_title": c.create_text(
                snap["title_x_off"],
                snap["title_cy"],
                text=snap["page_title"],
                fill=THEME["text_primary"],
                font=(FONT_DISPLAY, 16, "bold"),
                anchor=tk.W,
                tags="ov_rp",
            ),
            "strip_outline": self._create_rounded_outline(0, hdr_h, 100, hdr_h + stat_h, "kpi_c", "ov_rp"),
            "strip_speed_lbl": c.create_text(0, 0, text=st_info["speed_title"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.W, tags="ov_rp"),
            "strip_speed_num": c.create_text(0, 0, text=st_info["speed_num"], fill=THEME["text_primary"], font=(FONT_DISPLAY, 20, "bold"), anchor=tk.W, tags="ov_rp"),
            "strip_speed_unit": c.create_text(0, 0, text=st_info["speed_unit"], fill=THEME["text_muted"], font=(FONT_DISPLAY, 10, "bold"), anchor=tk.W, tags="ov_rp"),
            "strip_spark_line": c.create_line(0, 0, 1, 0, fill="#2a5d73", width=2, smooth=True, state="hidden", tags="ov_rp"),
            "strip_col_t": [
                c.create_text(0, 0, text="", fill=THEME["text_muted"], font=(FONT_DISPLAY, 8, "bold"), anchor=tk.W, tags="ov_rp")
                for _ in range(3)
            ],
            "strip_col_v": [
                c.create_text(0, 0, text="", fill=THEME["text_primary"], font=(FONT_DISPLAY, 13, "bold"), anchor=tk.W, tags="ov_rp")
                for _ in range(3)
            ],
            "ctx_bg": c.create_rectangle(0, hdr_h + stat_h, cw, tc_y, fill=gap_bg, outline="", tags="ov_rp"),
            "tbl_ov_state": {},
            "tbl_outline": None,
        }

        h["tbl_outline"] = self._create_rounded_outline(0, tc_y, cw, ch, "tbl_c", "ov_rp")
        self._rp_handles = h

    def _draw_right_pane(self, rx: int, rw: int):
        if not self._rp_handles:
            self._build_right_pane_items()
        c = self.canvas
        snap = self._snap
        h = self._rp_handles
        cw = snap["cw"]
        ch = snap["ch"]
        hdr_h = snap["hdr_h"]
        stat_h = snap["stat_h"]
        tpad = snap["tpad"]
        tc_y = snap["tc_y"]
        st_info = snap["strip_info"]

        # 1. Header + Single Transfer Strip (exact TransferStripPanel._compute_layout parity) + Contextual Gap
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        title_sz = 14 if rw < sp(620) else 16
        c.coords(h["hdr_bg"], rx, 0, cw, hdr_h)
        c.coords(h["page_title"], rx + snap["title_x_off"], snap["title_cy"])
        c.itemconfigure(h["page_title"], font=(FONT_DISPLAY, title_sz, "bold"))
        self._move_rounded_outline(h["strip_outline"], rx, hdr_h, rx + rw, hdr_h + stat_h)

        lay = self.app.stat_bar._compute_layout(rw, stat_h)
        smid_y = hdr_h + (stat_h // 2)
        st_dx, st_dy = lay["speed_title_pos"]
        sn_dx, sn_dy = lay["speed_num_pos"]
        su_dx, su_dy = lay["speed_unit_pos"]
        c.coords(h["strip_speed_lbl"], rx + st_dx, smid_y + st_dy)
        c.coords(h["strip_speed_num"], rx + sn_dx, smid_y + sn_dy)
        c.itemconfigure(h["strip_speed_num"], text=st_info["speed_num"], font=lay["font_num"])
        c.coords(h["strip_speed_unit"], rx + su_dx, smid_y + su_dy)
        c.itemconfigure(h["strip_speed_unit"], text=st_info["speed_unit"], font=lay["font_unit"])

        if lay["show_spark"] and lay["spark_w"] >= sp(180):
            spark_h = max(sp(36), stat_h - sp(32))
            sx = rx + lay["spark_x1"]
            sw_cur = lay["spark_w"]
            sy = hdr_h + ((stat_h - spark_h) // 2) + 2
            vals = snap.get("speed_history") or [0.0] * 60
            if len(vals) < 2:
                vals = [0.0, 0.0]
            max_v = max(vals)
            base_max = max(max_v * 1.15, 1024.0)
            usable_h = max(4, spark_h - 9)
            n_pts = len(vals)
            pts_flat: list[float] = []
            for i_s, v in enumerate(vals):
                px = sx + 2 + (i_s / max(1, n_pts - 1)) * max(4, sw_cur - 4)
                ratio = 0.0 if max_v <= 0.0 else min(1.0, max(0.0, float(v) / base_max))
                py = sy + 6 + usable_h * (1.0 - ratio)
                pts_flat.append(px)
                pts_flat.append(py)
            line_hex = THEME["accent_glow"] if max_v > 0 else "#2a5d73"
            c.coords(h["strip_spark_line"], *pts_flat)
            c.itemconfigure(h["strip_spark_line"], fill=line_hex, state="normal")
        else:
            c.itemconfigure(h["strip_spark_line"], state="hidden")

        m_rows = lay["metric_rows"]
        for idx in range(3):
            if idx < len(m_rows):
                xt, dyt, c_title, xv, dyv, c_val = m_rows[idx]
                c.coords(h["strip_col_t"][idx], rx + xt, smid_y + dyt)
                c.itemconfigure(h["strip_col_t"][idx], text=c_title, state="normal")
                c.coords(h["strip_col_v"][idx], rx + xv, smid_y + dyv)
                c.itemconfigure(h["strip_col_v"][idx], text=c_val, font=lay["font_mval"], state="normal")
            else:
                c.itemconfigure(h["strip_col_t"][idx], state="hidden")
                c.itemconfigure(h["strip_col_v"][idx], state="hidden")

        c.coords(h["ctx_bg"], rx, hdr_h + stat_h, cw, tc_y)

        # 2. Single-source Table via GlassTableView.paint_overlay_table
        ix = rx + tpad
        iy = tc_y + tpad
        iw = max(40, rw - (2 * tpad))
        ih = max(40, (ch - tc_y) - (2 * tpad))
        self.app.tree.paint_overlay_table(
            c,
            h["tbl_ov_state"],
            ox=ix,
            oy=iy,
            iw=iw,
            ih=ih,
            tags="ov_rp",
        )

        self._move_rounded_outline(h["tbl_outline"], rx, tc_y, cw, ch)

    def render(self, sb_x: int, sb_w: int, fade_alpha: float, compact_inner: bool):
        c = self.canvas
        snap = self._snap
        if not snap:
            return

        cw = snap["cw"]
        ch = snap["ch"]
        hdr_h = snap["hdr_h"]
        stat_h = snap["stat_h"]
        tc_y = snap["tc_y"]
        pan_rx = snap["pan_rx"]
        pan_ry = snap["pan_ry"]
        gap_bg = THEME["bg_dark"]

        self.cur_sb_x = int(sb_x)
        self.cur_sb_w = int(sb_w)
        self.cur_fade = float(fade_alpha)
        self.cur_compact = bool(compact_inner)

        # Layer order created once cleanly: ov_base -> sb_top -> ov_gaps -> ov_sb -> ov_rp
        if not self._base_ids:
            b1 = c.create_image(0, hdr_h, image=self._photos["mesh_kpi"], anchor=tk.NW, tags="ov_base")
            b2 = c.create_image(0, tc_y, image=self._photos["mesh_body"], anchor=tk.NW, tags="ov_base")
            self._sb_top_id = c.create_image(0, 0, anchor=tk.NW, state="hidden", tags="ov_base")
            self._gap_sb_id = c.create_rectangle(0, 0, 1, ch, fill=gap_bg, outline="", state="hidden", tags="ov_gaps")
            self._gap_left_id = c.create_rectangle(0, 0, 1, ch, fill=gap_bg, outline="", state="hidden", tags="ov_gaps")
            self._base_ids = {b1, b2, self._sb_top_id, self._gap_sb_id, self._gap_left_id}

        sb_right = sb_x + sb_w
        if sb_right > 0:
            vis_x = max(0, sb_x)
            vis_w = sb_right - vis_x
            if vis_w > 0:
                tkey = (vis_w, vis_x)
                sb_top = self._photos["sb_tops"].get(tkey)
                if sb_top is None:
                    sb_top = AmbientMeshEngine.get_shared().create_glass_backdrop(
                        vis_w, ch, pan_rx + vis_x, pan_ry, GLASS_FILL_RGBA, master=c
                    )
                    self._photos["sb_tops"][tkey] = sb_top
                c.itemconfigure(self._sb_top_id, image=sb_top, state="normal")
                c.coords(self._sb_top_id, vis_x, 0)
            else:
                c.itemconfigure(self._sb_top_id, state="hidden")
        else:
            c.itemconfigure(self._sb_top_id, state="hidden")

        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        rx = max(0, sb_right + sp(16))
        rw = max(sp(100), cw - rx)
        gap_l = max(0, sb_right)
        if rx > gap_l:
            c.itemconfigure(self._gap_sb_id, state="normal")
            c.coords(self._gap_sb_id, gap_l, 0, rx, ch)
        else:
            c.itemconfigure(self._gap_sb_id, state="hidden")
        if sb_x > 0:
            c.itemconfigure(self._gap_left_id, state="normal")
            c.coords(self._gap_left_id, 0, 0, sb_x, ch)
        else:
            c.itemconfigure(self._gap_left_id, state="hidden")

        self._draw_right_pane(rx, rw)
        self._draw_sidebar(sb_x, sb_w, fade_alpha, compact_inner)

    def hide(self):
        self.active = False
        try:
            self.canvas.place_forget()
            self.canvas.delete("all")
        except Exception:
            pass
        self._base_ids.clear()
        self._rp_handles.clear()
        self._sb_built_sig = None
        self._sb_top_id = None
        self._gap_sb_id = None
        self._gap_left_id = None
        self._photos.clear()
        self._snap.clear()
        self._fit_cache.clear()
        self._raw_measure.clear()
        self._prefix_tables.clear()
        self.app.paned._manual_layout = False


class _DetailsTransitionOverlay:
    """Unified high-FPS compositor for Details panel animations (Docked center-sync + Narrow drawer)."""

    def __init__(self, app: "JPDApp"):
        self.app = app
        self.canvas = tk.Canvas(app.root, bg=THEME["bg_dark"], highlightthickness=0, bd=0)
        self.active: bool = False
        self.phase: str = "idle"
        self.dims: tuple[int, int] = (0, 0)
        self.is_overlay: bool = False
        self.target_open: bool = False
        self._place_mode: str = "dock_sync"  # "dock_sync" | "narrow_slide" | "box"
        self._canvas_placed: bool = False
        self._start_was_open: bool = False
        self._ever_retargeted: bool = False
        self._orig_win_im: Any = None
        self._base_photo: Any = None
        self._slide_photo: Any = None
        self._slide_item: Any = None
        self._det_bg_pil: Any = None
        self._det_full_pil: Any = None
        self._det_bg_a: Any = None
        self._det_full_a: Any = None
        self._tr_a: Any = None
        self._br_a: Any = None
        self._corner_r: int = RADIUS_PANEL
        self._dm_to: dict[str, Any] = {}
        self._snap: dict[str, Any] = {"mode": "hidden"}
        self._copied_active: bool = False
        self._luts: dict[int, list[int]] = {}
        self._sc: Any = None
        self._sc_caches: dict[str, Any] = {"backdrops": {}, "rims": {}, "fonts": {}}
        self._dock_rect: tuple[int, int, int, int] = (0, 16, 400, 400)
        self._dock_base_rgba: tuple[int, int, int, int] = (10, 13, 20, 255)
        self._dock_bg_comp: Any = None
        self._dock_full_comp: Any = None
        self._dock_fade_photos: dict[int, Any] = {}

    def _get_lut(self, q_a: int) -> list[int]:
        lut = self._luts.get(q_a)
        if lut is None:
            lut = [(v * q_a) // 255 for v in range(256)]
            self._luts[q_a] = lut
        return lut

    def needs_xfade(self) -> bool:
        return False

    def _ensure_dock_full_comp(self):
        if self._dock_full_comp is not None or self._place_mode != "dock_sync":
            return
        from PIL import Image

        dm = self._dm_to
        if not dm:
            return
        det_x, det_y, det_w, det_h = int(dm["det_x"]), int(dm["det_y"]), int(dm["det_w"]), int(dm["det_h"])
        qrx = (max(0, det_x) // 16) * 16
        qry = (max(0, det_y) // 16) * 16
        dpi = get_window_dpi(self.app.root)
        bg_pil, full_pil = render_details_bitmaps(
            self._snap,
            det_w,
            det_h,
            root_x=qrx,
            root_y=qry,
            dpi=dpi,
            overlay_mode=False,
            copied_active=bool(self._copied_active),
            fast=True,
        )
        self._det_bg_pil = bg_pil
        self._det_full_pil = full_pil
        dark_base = Image.new("RGBA", full_pil.size, self._dock_base_rgba)
        self._dock_full_comp = Image.alpha_composite(dark_base, full_pil).convert("RGB")

    def _build_dock_fade_bucket(self, idx: int):
        from PIL import Image, ImageTk

        if idx in self._dock_fade_photos or self._dock_bg_comp is None:
            return
        if idx <= 0:
            im = self._dock_bg_comp
        else:
            if self._dock_full_comp is None:
                self._ensure_dock_full_comp()
            if self._dock_full_comp is None:
                return
            if idx >= 4:
                im = self._dock_full_comp
            else:
                im = Image.blend(self._dock_bg_comp, self._dock_full_comp, idx * 0.25)
        self._dock_fade_photos[idx] = ImageTk.PhotoImage(im, master=self.canvas)

    def _get_dock_fade_photo(self, ca: float) -> Any:
        idx = min(4, max(0, int(round(max(0.0, min(1.0, float(ca))) * 4.0))))
        if idx not in self._dock_fade_photos:
            self._build_dock_fade_bucket(idx)
        return self._dock_fade_photos.get(idx)

    def step_prebuild(self, _final_snap: Optional[dict[str, Any]] = None):
        """Pre-warm Details foreground and fade buckets in early 0..80ms headroom."""
        if not self.active or self._place_mode != "dock_sync":
            return
        if self._dock_full_comp is None:
            self._ensure_dock_full_comp()
            self._build_dock_fade_bucket(4)
            return
        for idx in (4, 1, 2, 3):
            if idx not in self._dock_fade_photos:
                self._build_dock_fade_bucket(idx)
                return

    def begin(
        self,
        target_open: bool,
        snap: dict[str, Any],
        is_overlay: bool,
        *,
        copied_active: bool = False,
    ) -> bool:
        from PIL import Image, ImageTk

        app = self.app
        try:
            win_w = int(app.root.winfo_width() or 0)
            win_h = int(app.root.winfo_height() or 0)
        except Exception:
            return False
        if win_w < 120 or win_h < 120:
            return False
        ov_res = getattr(app, "_resize_overlay", None)
        if ov_res is not None and ov_res.active:
            return False
        ov_sb = getattr(app, "_transition_overlay", None)
        if ov_sb is not None and ov_sb.active:
            app._apply_sidebar_compact_immediate()

        if self.active and (self.dims != (win_w, win_h) or bool(self.is_overlay) != bool(is_overlay)):
            self.hide()

        was_active = self.active
        if not was_active:
            if is_overlay:
                try:
                    app.root.update_idletasks()
                except Exception:
                    pass
                win_im = _capture_root_client_pil(app.root)
                if win_im is None or win_im.width < 120 or win_im.height < 60:
                    return False
                if win_im.size != (win_w, win_h):
                    win_im = win_im.resize((win_w, win_h), Image.Resampling.BILINEAR)
                self._orig_win_im = win_im
            else:
                self._orig_win_im = None
            det_p = getattr(app, "details_panel", None)
            self._start_was_open = bool(det_p is not None and det_p.cur_width > 0)
            self._ever_retargeted = False
            self.dims = (win_w, win_h)
            need_rebuild = True
        else:
            self._ever_retargeted = True
            need_rebuild = (
                bool(self.target_open) != bool(target_open)
                or bool(self.is_overlay) != bool(is_overlay)
                or (bool(self.target_open) and bool(target_open) and snap.get("sel_sig") != self._snap.get("sel_sig"))
            )

        s = getattr(app, "_dpi_scale", max(1.0, get_window_dpi(app.root) / 96.0))
        sp = lambda v: scale_dim(v, s)
        self._scale = s
        sb_vis = bool(getattr(app, "sidebar_visible", True))
        sb_cmp = bool(getattr(app, "sidebar_compact", False))
        sb_w = (get_sidebar_width_compact(s) if sb_cmp else get_sidebar_width_expanded(s)) if sb_vis else 0
        body_top = sp(16)
        body_bot = max(body_top + sp(120), win_h - sp(29) - sp(12))
        body_h = body_bot - body_top
        det_w_full = get_details_panel_width(s)
        dm = compute_details_layout_metrics(
            win_w=win_w,
            win_h=win_h,
            cw=max(sp(120), win_w - sp(32)),
            ch=body_h,
            sb_vis=sb_vis,
            sb_w=sb_w,
            details_w=det_w_full,
            scale=s,
        )
        self._dm_to = dm
        self.is_overlay = bool(is_overlay)
        self.target_open = bool(target_open)
        self._snap = snap
        self._copied_active = bool(copied_active)

        det_x, det_y, det_w, det_h = int(dm["det_x"]), int(dm["det_y"]), int(dm["det_w"]), int(dm["det_h"])
        qrx = (max(0, det_x) // 16) * 16
        qry = (max(0, det_y) // 16) * 16
        dpi = get_window_dpi(app.root)
        defer_full = bool((not is_overlay) and target_open and (not self._start_was_open))
        if snap.get("mode", "hidden") != "hidden":
            bm_snap = {"mode": "hidden"} if defer_full else snap
            bg_pil, full_pil = render_details_bitmaps(
                bm_snap,
                det_w,
                det_h,
                root_x=qrx,
                root_y=qry,
                dpi=dpi,
                overlay_mode=is_overlay,
                copied_active=bool(copied_active),
                fast=True,
            )
            self._det_bg_pil = bg_pil
            self._det_full_pil = None if defer_full else full_pil
            if is_overlay:
                self._det_bg_a = bg_pil.getchannel("A")
                self._det_full_a = None if defer_full else full_pil.getchannel("A")
                r_use = min(RADIUS_PANEL, max(2, (min(det_w, det_h) - 2) // 2))
                self._corner_r = r_use
                self._tr_a = self._det_bg_a.crop((det_w - r_use, 0, det_w, r_use))
                self._br_a = self._det_bg_a.crop((det_w - r_use, det_h - r_use, det_w, det_h))

        if not is_overlay:
            # Docked mode: synchronized center shrink/expand + right drawer slide (mirrors left Library sidebar)
            self._place_mode = "dock_sync"
            if self._det_bg_pil is None or (not defer_full and self._det_full_pil is None):
                return False
            bg_hex = THEME["bg_dark"].lstrip("#")
            self._dock_base_rgba = (int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16), 255)
            dark_base = Image.new("RGBA", self._det_bg_pil.size, self._dock_base_rgba)
            self._dock_bg_comp = Image.alpha_composite(dark_base, self._det_bg_pil).convert("RGB")
            self._dock_full_comp = (
                None if defer_full else Image.alpha_composite(dark_base, self._det_full_pil).convert("RGB")
            )
            self._dock_fade_photos.clear()
            self._build_dock_fade_bucket(0)
            if not defer_full:
                self._build_dock_fade_bucket(4)

            if not was_active or self._sc is None:
                self._slide_item = None
                self._base_photo = None
                self._slide_photo = None
                self.canvas.delete("all")
                rx_full = 16 + ((sb_w + 16) if sb_vis else 0)
                rw_area = max(40, (win_w - 16) - rx_full)
                self._dock_rect = (rx_full, body_top, rw_area, body_h)
                self.canvas.configure(
                    width=rw_area,
                    height=body_h,
                    scrollregion=(0, 0, win_w, win_h),
                    xscrollincrement=1,
                    yscrollincrement=1,
                )
                self.canvas.xview_moveto(0.0)
                self.canvas.yview_moveto(0.0)
                self.canvas.xview_scroll(rx_full, "units")
                self.canvas.yview_scroll(body_top, "units")

                sc = _WindowResizeOverlay(app, canvas=self.canvas, right_only=True, skip_canvas_resize=True)
                sc._backdrop_photos = self._sc_caches.setdefault("backdrops", {})
                sc._rim_cache = self._sc_caches.setdefault("rims", {})
                sc._fonts = self._sc_caches.setdefault("fonts", {})
                sc._fallback_pil_cache = self._sc_caches.setdefault("fallback_pils", {})
                op_now = is_opaque_mode()
                if "perm_cut" in self._sc_caches and self._sc_caches.get("perm_cut_opaque") == op_now:
                    sc._perm_cut = self._sc_caches["perm_cut"]
                    sc._perm_cut_opaque = op_now
                if "rim_masters" in self._sc_caches:
                    sc._rim_masters = self._sc_caches["rim_masters"]
                sc._capture_snapshot(
                    win_w,
                    win_h,
                    pre_im_win=None,
                    det_override=(False, 0, {"mode": "hidden"}, False),
                    skip_win_capture=True,
                )
                sc._build_items()
                self._sc_caches["perm_cut"] = sc._perm_cut
                self._sc_caches["perm_cut_opaque"] = sc._perm_cut_opaque
                if sc._rim_masters:
                    self._sc_caches["rim_masters"] = sc._rim_masters
                sc.active = True
                self._sc = sc
                app.paned._manual_layout = True
                if hasattr(app, "tree"):
                    app.tree._sliding = True
                if self._start_was_open:
                    self.canvas.place(x=rx_full, y=body_top, width=rw_area, height=body_h)
                    tk.Misc.lift(self.canvas)
                    self._canvas_placed = True
                else:
                    if self._canvas_placed:
                        self.canvas.place_forget()
                        self._canvas_placed = False

            self.active = True
            self.phase = "slide"
            return True

        use_narrow = bool(target_open and not self._start_was_open and not self._ever_retargeted)
        self._place_mode = "narrow_slide" if use_narrow else "box"
        self._sc = None

        if need_rebuild:
            self._base_photo = None
            self._slide_photo = None
            self.canvas.configure(xscrollincrement=0, yscrollincrement=0, scrollregion=(0, 0, 0, 0))
            self.canvas.xview_moveto(0.0)
            self.canvas.yview_moveto(0.0)
            self.canvas.delete("all")
            if use_narrow:
                self.canvas.configure(width=1, height=det_h)
                self._slide_item = self.canvas.create_image(0, 0, anchor=tk.NW, state="hidden")
                if self._canvas_placed:
                    self.canvas.place_forget()
                    self._canvas_placed = False
            else:
                self.canvas.configure(width=det_w, height=det_h)
                base_crop = self._orig_win_im.crop((det_x, det_y, det_x + det_w, det_y + det_h))
                self._base_photo = ImageTk.PhotoImage(base_crop, master=self.canvas)
                self.canvas.create_image(0, 0, image=self._base_photo, anchor=tk.NW)
                self._slide_item = self.canvas.create_image(det_w, 0, anchor=tk.NW, state="hidden")
                self.canvas.place(x=det_x, y=det_y, width=det_w, height=det_h)
                tk.Misc.lift(self.canvas)
                self._canvas_placed = True
        elif self._slide_item is not None:
            self.canvas.tag_raise(self._slide_item)

        self.active = True
        self.phase = "slide"
        return True

    def render_slide(self, cur_w: int, pa: float, ca: float):
        if not self.active:
            return
        if self._place_mode == "dock_sync":
            if self._sc is None:
                return
            win_w, win_h = self.dims
            det_w_full = get_details_panel_width(getattr(self, "_scale", 1.0))
            cw = max(0, min(det_w_full, int(cur_w)))
            self._sc._snap["det_w"] = cw
            self._sc._snap["det_open"] = cw > 0
            self._sc._pre_det_photo = self._get_dock_fade_photo(ca) if cw > 0 else None
            self._sc._pre_det_pil = None
            self._sc.render(win_w, win_h, paint_table=True)
            if not self._canvas_placed:
                rx_f, by_f, rw_f, bh_f = self._dock_rect
                self.canvas.place(x=rx_f, y=by_f, width=rw_f, height=bh_f)
                self._canvas_placed = True
            tk.Misc.lift(self.canvas)
            return

        if self._slide_item is None or self._det_bg_pil is None:
            return
        from PIL import Image, ImageChops, ImageTk

        dm = self._dm_to
        det_x = int(dm["det_x"])
        det_y = int(dm["det_y"])
        det_w = int(dm["det_w"])
        det_h = int(dm["det_h"])
        cw = max(0, min(det_w, int(cur_w)))
        if cw <= 2 or pa <= 0.02:
            if self._place_mode == "narrow_slide":
                if self._canvas_placed:
                    self.canvas.place_forget()
                    self._canvas_placed = False
            else:
                self.canvas.itemconfigure(self._slide_item, state="hidden")
            return

        ca = max(0.0, min(1.0, float(ca)))
        if ca <= 0.01:
            src_rgb = self._det_bg_pil
            src_a = self._det_bg_a
        elif ca >= 0.99 or self._det_full_pil is None:
            src_rgb = self._det_full_pil if self._det_full_pil is not None else self._det_bg_pil
            src_a = self._det_full_a if self._det_full_a is not None else self._det_bg_a
        else:
            src_rgb = Image.blend(self._det_bg_pil, self._det_full_pil, ca)
            src_a = self._det_bg_a

        if cw == det_w:
            sub = src_rgb.copy()
            fa = src_a.copy()
        else:
            sub = src_rgb.crop((0, 0, cw, det_h))
            rim = src_rgb.crop((det_w - 1, 0, det_w, det_h))
            sub.paste(rim, (cw - 1, 0))
            fa = src_a.crop((0, 0, cw, det_h))
            r_use = self._corner_r
            if cw >= r_use:
                fa.paste(self._tr_a, (cw - r_use, 0))
                fa.paste(self._br_a, (cw - r_use, det_h - r_use))
            else:
                c_tr = self._tr_a.crop((r_use - cw, 0, r_use, r_use))
                c_br = self._br_a.crop((r_use - cw, 0, r_use, r_use))
                fa.paste(ImageChops.darker(fa.crop((0, 0, cw, r_use)), c_tr), (0, 0))
                fa.paste(ImageChops.darker(fa.crop((0, det_h - r_use, cw, det_h)), c_br), (0, det_h - r_use))

        q_a = max(0, min(255, int(round(max(0.0, min(1.0, float(pa))) * 255.0))))
        if q_a < 252:
            fa = fa.point(self._get_lut(q_a))
        sub.putalpha(fa)

        if self._place_mode == "narrow_slide":
            sx = det_x + det_w - cw
            bg_patch = self._orig_win_im.crop((sx, det_y, sx + cw, det_y + det_h))
            bg_patch.paste(sub, (0, 0), sub)
            ph = ImageTk.PhotoImage(bg_patch, master=self.canvas)
            self._slide_photo = ph
            self.canvas.configure(width=cw, height=det_h)
            self.canvas.coords(self._slide_item, 0, 0)
            self.canvas.itemconfigure(self._slide_item, image=ph, state="normal")
            self.canvas.place(x=sx, y=det_y, width=cw, height=det_h)
            tk.Misc.lift(self.canvas)
            self._canvas_placed = True
        else:
            ph = ImageTk.PhotoImage(sub, master=self.canvas)
            self._slide_photo = ph
            self.canvas.coords(self._slide_item, det_w - cw, 0)
            self.canvas.itemconfigure(self._slide_item, image=ph, state="normal")
            self.canvas.tag_raise(self._slide_item)
            if not self._canvas_placed:
                self.canvas.place(x=det_x, y=det_y, width=det_w, height=det_h)
                self._canvas_placed = True
            tk.Misc.lift(self.canvas)

    def hide(self):
        was_dock = self._place_mode == "dock_sync" or self._sc is not None
        self.active = False
        self.phase = "idle"
        self._canvas_placed = False
        if self._sc is not None:
            try:
                self._sc.active = False
                self._sc._pre_det_photo = None
                self._sc._pre_det_pil = None
            except Exception:
                pass
            self._sc = None
        if was_dock:
            try:
                ov_sb = getattr(self.app, "_transition_overlay", None)
                if ov_sb is None or not ov_sb.active:
                    self.app.paned._manual_layout = False
                    if hasattr(self.app, "tree"):
                        was_pending = bool(getattr(self.app.tree, "_pending_coalesced_after_slide", False))
                        if getattr(self.app.tree, "_sliding", False):
                            if was_pending:
                                self.app.tree.set_sliding(False)
                            else:
                                self.app.tree._sliding = False
                        elif was_pending:
                            self.app.tree._pending_coalesced_after_slide = False
                            self.app.tree._render_viewport()
            except Exception:
                pass
        try:
            self.canvas.place_forget()
            self.canvas.delete("all")
            self.canvas.configure(xscrollincrement=0, yscrollincrement=0, scrollregion=(0, 0, 0, 0))
            self.canvas.xview_moveto(0.0)
            self.canvas.yview_moveto(0.0)
        except Exception:
            pass
        self._orig_win_im = None
        self._base_photo = None
        self._slide_photo = None
        self._slide_item = None
        self._det_bg_pil = None
        self._det_full_pil = None
        self._det_bg_a = None
        self._det_full_a = None
        self._tr_a = None
        self._br_a = None
        self._dock_bg_comp = None
        self._dock_full_comp = None
        self._dock_fade_photos.clear()
        self._dm_to = {}
