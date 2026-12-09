"""Modern Liquid Glass Virtualized Table Component for Just Press Download (Stage C).
Replaces ttk.Treeview with a single-source high-performance Canvas virtualized table:
- 4 columns: Name (flexible, min ~150px), Status (112px), Size (84px right), Speed (104px right)
- Header height: 34px, Row height: 60px, surface rgba(12,16,25,.66)
- Name cell: 38x38 cached neutral extension tile (MP4, PDF, ISO, GZ, EXE, ZIP, ...),
  bold white filename with ellipsis + full-name hover tooltip, and line 2 progress pill / Waiting / source host
- Downloading 1200ms linear shimmer on visible Downloading rows only (respects reduced_motion & resize pause)
- Failed rows show a clickable pill Retry button inside the Speed column
- Subtle bottom scroll fade, keyboard navigation, Ctrl/Shift multi-select, right-click, double-click
- 100% single source of truth via _paint_header_items / _paint_row_items / _paint_empty_items
  so _WindowResizeOverlay inherits all Stage C rendering automatically.
"""

import math
import os
import re
import time
import urllib.parse
from typing import Any, Callable, Optional, Sequence
import tkinter as tk
import tkinter.font as tkfont

from jpd_gui.layout_metrics import scale_dim
import jpd_gui.theme as _theme_mod
from jpd_gui.theme import (
    THEME,
    GLASS_FILL_RGBA,
    GLASS_BORDER_RGBA,
    TABLE_SURFACE_RGBA,
    FONT_DISPLAY,
    FONT_FAMILY,
    FONT_BODY,
    FONT_SMALL,
    RADIUS_LG,
    RADIUS_ROW,
    RADIUS_TILE,
    AmbientMeshEngine,
    draw_liquid_glass_panel,
    draw_round_rectangle,
    round_rectangle_points,
    is_reduced_motion,
    is_opaque_mode,
    get_widget_root_coords,
    GlassThinScrollbar,
)
from jpd_gui.i18n import tr

_ICON_PREFIX_RE = re.compile(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF]\s+")
_STATUS_PREFIX_RE = re.compile(r"^[⚡✓⏸✕❌⏳⚙]\s+")
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)%")


def extract_ext_label(filename: str, url: str = "") -> str:
    """Extracts uppercase file extension (up to 4 chars, e.g. MP4, ZIP, EXE, GZ)."""
    clean = _ICON_PREFIX_RE.sub("", filename or "").strip()
    base = os.path.basename(clean)
    if "." in base:
        ext = base.rsplit(".", 1)[-1].strip()
        if ext and ext.isalnum() and len(ext) <= 8:
            return ext.upper()[:4]
    if url:
        try:
            p_base = os.path.basename(urllib.parse.urlparse(url).path)
            if "." in p_base:
                ext = p_base.rsplit(".", 1)[-1].strip()
                if ext and ext.isalnum() and len(ext) <= 8:
                    return ext.upper()[:4]
        except Exception:
            pass
    return "FILE"


def extract_source_host(url: str) -> str:
    """Extracts source domain hostname for completed rows."""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlparse(raw)
        if parsed.netloc:
            return parsed.netloc
    except Exception:
        pass
    return raw


class GlassTableView(tk.Frame):
    """Virtualized Liquid Glass Table View matching ttk.Treeview API contract."""

    HEADER_HEIGHT = 34

    def __init__(
        self,
        parent: tk.Widget,
        columns: Sequence[str] = ("name", "status", "size", "speed"),
        row_height: int = 60,
        on_add_url_click: Optional[Callable] = None,
        on_retry_click: Optional[Callable[[str], Any]] = None,
        on_extension_docs_click: Optional[Callable[[], Any]] = None,
        **kwargs,
    ):
        bg = kwargs.pop("bg", THEME["tree_bg"])  # Match TactileTableContainer.inner_frame
        super().__init__(parent, bg=bg, **kwargs)

        self.columns_keys = list(columns)
        self._scale = max(1.0, float(_theme_mod.get_dpi_scale(parent)))
        sp = lambda v: scale_dim(v, self._scale)
        self.HEADER_HEIGHT = sp(34)
        self._tile_size = sp(38)
        self.row_height = row_height
        self.on_add_url_click = on_add_url_click
        self.on_retry_click = on_retry_click
        self.on_extension_docs_click = on_extension_docs_click

        # Column configuration: width, minwidth, anchor, title, command
        self._col_config: dict[str, dict[str, Any]] = {}
        defaults = {
            "name": {"width": sp(260), "minwidth": sp(150), "anchor": tk.W, "title": "Name"},
            "status": {"width": sp(112), "minwidth": sp(104), "anchor": tk.W, "title": "Status"},
            "size": {"width": sp(84), "minwidth": sp(76), "anchor": tk.E, "title": "Size"},
            "speed": {"width": sp(104), "minwidth": sp(96), "anchor": tk.E, "title": "Speed"},
            # Fallback definitions if instantiated manually with legacy columns
            "progress": {"width": sp(135), "minwidth": sp(110), "anchor": tk.W, "title": "Progress"},
            "url": {"width": sp(240), "minwidth": sp(120), "anchor": tk.W, "title": "Download URL"},
        }
        for k in self.columns_keys:
            cfg = dict(defaults.get(k, {"width": 120, "minwidth": 80, "anchor": tk.W, "title": k.title()}))
            cfg.setdefault("base_width", cfg["width"])
            self._col_config[k] = cfg

        # Table data store: list of row IDs in display order, and dict of row data
        self._items: list[str] = []
        self._data: dict[str, dict[str, Any]] = {}
        self._selected_ids: set[str] = set()
        self._anchor_id: Optional[str] = None
        self._hover_id: Optional[str] = None
        self._hover_tip_key: Optional[str] = None
        self._hover_retry_id: Optional[str] = None
        self._viewport_focused: bool = False

        # Scrolling & shimmer state
        self._scroll_offset_y: int = 0
        self._shimmer_phase: float = 0.0
        self._shimmer_timer_id: Optional[str] = None

        # Coalesced rendering & caching state
        self._render_scheduled: bool = False
        self._resizing: bool = False
        self._shimmer_paused: bool = False
        self._header_glass_photo: Optional[Any] = None
        self._header_glass_key: Optional[tuple[Any, ...]] = None
        self._header_items: dict[str, Any] = {}
        self._header_last_sig: Optional[tuple[Any, ...]] = None
        self._viewport_glass_photo: Optional[Any] = None
        self._viewport_glass_key: Optional[tuple[Any, ...]] = None
        self._bg_mesh_id: Optional[int] = None
        self._empty_card_photo: Optional[Any] = None
        self._empty_card_pil: Optional[Any] = None
        self._empty_card_key: Optional[tuple[Any, ...]] = None
        self._empty_btn_bounds: Optional[tuple[int, int, int, int]] = None
        self._empty_ext_link_bounds: Optional[tuple[int, int, int, int]] = None

        # Zero-per-frame-PIL caches: extension tiles + bottom scroll fade + text measurement
        self._ext_tile_pils: dict[str, Any] = {}
        self._ext_tile_photos: dict[str, Any] = {}
        self._ext_tile_clip_photos: dict[tuple[str, int], Any] = {}
        self._ext_pil_fonts: dict[int, Any] = {}
        self._fade_col_pil: Optional[Any] = None
        self._scroll_fade_photos: dict[int, Any] = {}
        self._scroll_fade_id: Optional[int] = None

        # Hit-test maps for live viewport interactions
        self._retry_bounds: dict[str, tuple[int, int, int, int]] = {}
        self._name_hover_bounds: dict[str, dict[str, Any]] = {}
        self._status_hover_bounds: dict[str, dict[str, Any]] = {}

        # Persistent canvas item pool & typography measurement caches
        self._row_widgets: dict[str, dict[str, Any]] = {}
        self._row_sigs: dict[str, dict[str, Any]] = {}
        self._font_obj_cache: dict[tuple[Any, ...], Any] = {}
        self._full_text_widths: dict[tuple[str, tuple[Any, ...]], int] = {}
        self._fit_text_cache: dict[tuple[str, int, tuple[Any, ...]], str] = {}

        # Event callbacks registered via bind()
        self._custom_bindings: dict[str, list[Callable]] = {}

        # 1. Header Bar Canvas (Height: 34px)
        self.header_canvas = tk.Canvas(
            self,
            height=self.HEADER_HEIGHT,
            bg=THEME["tree_bg"],
            highlightthickness=0,
            bd=0,
        )
        self.header_canvas.pack(side=tk.TOP, fill=tk.X)

        # 2. Body Viewport Frame (Holds Viewport Canvas + GlassThinScrollbar)
        self.body_frame = tk.Frame(self, bg=THEME["tree_bg"])
        self.body_frame.pack(side=tk.BOTTOM, fill=tk.BOTH, expand=True)

        self.viewport = tk.Canvas(
            self.body_frame,
            bg=THEME["tree_bg"],
            highlightthickness=0,
            bd=0,
            takefocus=True,
        )
        self.viewport.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.scrollbar = GlassThinScrollbar(
            self.body_frame,
            command=self._on_scrollbar_move,
            width=8,
            bg=THEME["tree_bg"],
            glass_backdrop=True,
            tint_rgba=TABLE_SURFACE_RGBA,
        )
        self.scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Tooltip for long filename / URL hover
        self._url_tooltip_win: Optional[tk.Toplevel] = None

        # Bindings for mouse & keyboard
        self._setup_events()

        # Start background shimmer wave loop
        self._schedule_shimmer()

    # =========================================================================
    # EVENT HANDLING & KEYBOARD NAVIGATION
    # =========================================================================

    def _setup_events(self):
        self.viewport.bind("<Configure>", self._on_resize, add="+")
        self.header_canvas.bind("<Configure>", self._redraw_header, add="+")

        # Viewport mouse navigation
        self.viewport.bind("<Button-1>", self._on_click, add="+")
        self.viewport.bind("<Control-Button-1>", self._on_ctrl_click, add="+")
        self.viewport.bind("<Shift-Button-1>", self._on_shift_click, add="+")
        self.viewport.bind("<Double-Button-1>", self._on_double_click, add="+")
        self.viewport.bind("<Button-3>", self._on_right_click, add="+")
        self.viewport.bind("<Motion>", self._on_mouse_move, add="+")
        self.viewport.bind("<Leave>", self._on_mouse_leave, add="+")

        # Mouse wheel scrolling
        self.viewport.bind("<MouseWheel>", self._on_mouse_wheel, add="+")
        self.viewport.bind("<Button-4>", lambda e: self._scroll_by_units(-3), add="+")
        self.viewport.bind("<Button-5>", lambda e: self._scroll_by_units(3), add="+")

        # Keyboard navigation
        self.viewport.bind("<FocusIn>", self._on_viewport_focus_in, add="+")
        self.viewport.bind("<FocusOut>", self._on_viewport_focus_out, add="+")
        self.viewport._focus_refresh = self._draw_focus_ring  # type: ignore[attr-defined]
        self.viewport.bind("<Up>", self._on_key_up, add="+")
        self.viewport.bind("<Down>", self._on_key_down, add="+")
        self.viewport.bind("<Home>", self._on_key_home, add="+")
        self.viewport.bind("<End>", self._on_key_end, add="+")
        self.viewport.bind("<Control-a>", self._on_key_select_all, add="+")
        self.viewport.bind("<Control-A>", self._on_key_select_all, add="+")
        self.viewport.bind("<Escape>", self._on_key_escape, add="+")
        self.viewport.bind("<Delete>", self._on_key_delete, add="+")
        self.viewport.bind("<Return>", self._on_key_return, add="+")
        self.viewport.bind("<space>", self._on_key_space, add="+")

        # Header sorting clicks
        self.header_canvas.bind("<Button-1>", self._on_header_click, add="+")
        self.bind("<Destroy>", self._on_destroy_cleanup, add="+")

    def cancel_timers(self):
        for attr in ("_shimmer_timer_id", "_hover_retry_id", "_coalesced_render_id"):
            aid = getattr(self, attr, None)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                try:
                    self.viewport.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._hide_url_tooltip()

    def _on_destroy_cleanup(self, event=None):
        if event is not None and getattr(event, "widget", None) is not self:
            return
        self.cancel_timers()

    def set_sliding(self, sliding: bool):
        self._sliding = sliding
        if not sliding:
            was_pending = getattr(self, "_pending_coalesced_after_slide", False)
            self._pending_coalesced_after_slide = False
            self._last_resize_dims = None
            self._on_resize()
            if was_pending and not self._last_resize_dims:
                self._render_viewport()

    def set_resizing(self, resizing: bool, resume_shimmer: bool = True):
        """Pauses heavy shimmer and full backdrop rebuilds during live window drag,
        then settles crisp columns, text ellipsis, glass backdrops, and shimmer on release."""
        resizing = bool(resizing)
        was_resizing = getattr(self, "_resizing", False)
        self._resizing = resizing
        if resizing:
            self._shimmer_paused = True
            return

        was_pending = getattr(self, "_pending_coalesced_after_slide", False)
        self._pending_coalesced_after_slide = False
        if was_resizing:
            self._last_resize_dims = None
            self._header_last_sig = None
            self._row_sigs.clear()
            self._responsive_fit_columns()
            self._update_scroll_bounds()
            self._redraw_header(force=True)
            self._render_viewport()
        elif was_pending and not getattr(self, "_sliding", False):
            self._render_viewport()
        if resume_shimmer:
            self.resume_shimmer()

    def resume_shimmer(self):
        """Resumes the downloading progress shimmer loop if active tasks exist."""
        self._shimmer_paused = False
        if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        if self._shimmer_timer_id is None:
            self._schedule_shimmer()

    def _on_resize(self, event=None):
        vw = self.viewport.winfo_width()
        vh = self.viewport.winfo_height()
        if vw <= 1 or vh <= 1:
            return
        if event is not None:
            dims = (vw, vh)
            if dims == getattr(self, "_last_resize_dims", None):
                return
            self._last_resize_dims = dims
        if getattr(self, "_sliding", False):
            self._redraw_header()
            self._ensure_viewport_glass_photo(vw, vh)
            if not self._items:
                self.viewport.delete("empty_state")
                self._render_empty_state(vw, vh)
            return
        self._responsive_fit_columns()
        self._update_scroll_bounds()
        self._redraw_header()
        self._render_viewport()

    def compute_column_widths(self, vw: int) -> dict[str, int]:
        """Pure responsive column width distribution shared by viewport and resize overlay.

        Fixed widths: Status=112, Size=84, Speed=104 (sum=300).
        Name receives all remaining width (min ~150px at 840x500 -> ~232px).
        """
        widths = {k: int(self._col_config[k]["width"]) for k in self.columns_keys}
        if vw < 200 or "name" not in widths:
            return widths

        fixed_keys = [k for k in self.columns_keys if k != "name"]
        fixed_bases = {k: int(self._col_config[k].get("base_width", widths[k])) for k in fixed_keys}
        fixed_mins = {k: int(self._col_config[k].get("minwidth", max(60, int(fixed_bases[k] * 0.8)))) for k in fixed_keys}
        fixed_total = sum(fixed_bases.values())
        name_min = int(self._col_config["name"].get("minwidth", 150))

        if vw >= fixed_total + name_min:
            for k in fixed_keys:
                widths[k] = fixed_bases[k]
            widths["name"] = vw - fixed_total
            return widths

        # Below 450px viewport width: squeeze fixed columns gently toward minwidth while guarding Name
        target_name = max(120, min(name_min, vw - sum(fixed_mins.values())))
        rem_for_fixed = max(0, vw - target_name)
        min_total = max(1, sum(fixed_mins.values()))
        if rem_for_fixed >= min_total:
            extra = rem_for_fixed - min_total
            span = max(1, fixed_total - min_total)
            for k in fixed_keys:
                widths[k] = fixed_mins[k] + int(extra * ((fixed_bases[k] - fixed_mins[k]) / span))
        else:
            scale = rem_for_fixed / float(min_total)
            for k in fixed_keys:
                widths[k] = max(48, int(fixed_mins[k] * scale))
        widths["name"] = max(80, vw - sum(widths[k] for k in fixed_keys))
        return widths

    def _responsive_fit_columns(self):
        """Fit all visible columns cleanly to available viewport width."""
        try:
            vw = self.viewport.winfo_width()
        except Exception:
            return
        if vw < 200:
            return
        widths = self.compute_column_widths(vw)
        for k, w in widths.items():
            if k in self._col_config:
                self._col_config[k]["width"] = w

    def _on_mouse_wheel(self, event):
        if not self._items:
            return
        delta = -1 if event.delta > 0 else 1
        self._scroll_by_units(delta * 2)

    def _scroll_by_units(self, units: int):
        total_h = len(self._items) * self.row_height
        vh = self.viewport.winfo_height()
        max_scroll = max(0, total_h - vh)
        new_off = max(0, min(max_scroll, self._scroll_offset_y + (units * self.row_height)))
        if new_off == self._scroll_offset_y:
            return
        self._scroll_offset_y = new_off
        self._update_scroll_bounds()
        self._render_viewport()

    def _on_scrollbar_move(self, action: str, frac_str: str):
        total_h = len(self._items) * self.row_height
        vh = self.viewport.winfo_height()
        max_scroll = max(0, total_h - vh)
        if max_scroll > 0:
            frac = max(0.0, min(1.0, float(frac_str)))
            new_off = int(frac * max_scroll)
            if new_off != self._scroll_offset_y:
                self._scroll_offset_y = new_off
                self._render_viewport()
                self._update_scroll_bounds()

    def _update_scroll_bounds(self):
        total_h = len(self._items) * self.row_height
        vh = self.viewport.winfo_height()
        if vh > 1:
            max_scroll = max(0, total_h - vh)
            if self._scroll_offset_y > max_scroll:
                self._scroll_offset_y = max_scroll
        if total_h <= 0 or vh <= 0:
            self.scrollbar.set(0.0, 1.0)
            return
        first = self._scroll_offset_y / total_h
        last = min(1.0, (self._scroll_offset_y + vh) / total_h)
        self.scrollbar.set(first, last)

    def _get_row_at_y(self, y: int) -> Optional[str]:
        effective_y = y + self._scroll_offset_y
        row_idx = effective_y // self.row_height
        if 0 <= row_idx < len(self._items):
            return self._items[row_idx]
        return None

    def _is_retry_hit(self, row_id: Optional[str], x: int, y: int) -> bool:
        if not row_id:
            return False
        b = self._retry_bounds.get(row_id)
        if not b:
            return False
        bx1, by1, bx2, by2 = b
        return (bx1 <= x <= bx2) and (by1 <= y <= by2)

    def _on_viewport_focus_in(self, _event=None):
        self._viewport_focused = True
        self._draw_focus_ring()

    def _on_viewport_focus_out(self, _event=None):
        self._viewport_focused = False
        self._draw_focus_ring()

    def _draw_focus_ring(self):
        try:
            self.viewport.delete("focus_ring")
            if not self._viewport_focused:
                return
            from jpd_gui.theme import is_keyboard_focus_visible

            if not is_keyboard_focus_visible(self.viewport):
                return
            vw = self.viewport.winfo_width()
            vh = self.viewport.winfo_height()
            if vw < 16 or vh < 16:
                return
            draw_round_rectangle(
                self.viewport,
                2,
                2,
                vw - 3,
                vh - 3,
                r=RADIUS_ROW,
                fill="",
                outline=THEME["focus_ring"],
                width=2,
                tags="focus_ring",
            )
            self.viewport.tag_raise("focus_ring")
        except Exception:
            pass

    def _on_click(self, event):
        try:
            from jpd_gui.theme import mark_focus_visible

            mark_focus_visible(self.viewport.winfo_toplevel(), False)
        except Exception:
            pass
        self.viewport.focus_set()
        if not self._items:
            if self._empty_ext_link_bounds:
                lx1, ly1, lx2, ly2 = self._empty_ext_link_bounds
                if lx1 <= event.x <= lx2 and ly1 <= event.y <= ly2:
                    if self.on_extension_docs_click:
                        self.on_extension_docs_click()
                    return
            if self._empty_btn_bounds:
                bx1, by1, bx2, by2 = self._empty_btn_bounds
            else:
                vw = self.viewport.winfo_width()
                vh = self.viewport.winfo_height()
                cx = vw // 2
                cy = vh // 2
                bx1, by1, bx2, by2 = cx - 90, cy + 42, cx + 90, cy + 72
            if bx1 <= event.x <= bx2 and by1 <= event.y <= by2:
                if self.on_add_url_click:
                    self.on_add_url_click()
            return

        row_id = self._get_row_at_y(event.y)
        if row_id and self._is_retry_hit(row_id, event.x, event.y):
            self._selected_ids = {row_id}
            self._anchor_id = row_id
            self._schedule_coalesced_render()
            self._trigger_custom_binding("<<TreeviewSelect>>", event)
            if self.on_retry_click:
                self.on_retry_click(row_id)
            return

        if row_id:
            if self._selected_ids == {row_id}:
                self._selected_ids.clear()
                self._anchor_id = None
                self._last_toggle_deselect_id = row_id
            else:
                self._selected_ids = {row_id}
                self._anchor_id = row_id
                self._last_toggle_deselect_id = None
        else:
            self._selected_ids.clear()
            self._anchor_id = None
            self._last_toggle_deselect_id = None
        self._schedule_coalesced_render()
        self._trigger_custom_binding("<<TreeviewSelect>>", event)

    def _on_ctrl_click(self, event):
        try:
            from jpd_gui.theme import mark_focus_visible

            mark_focus_visible(self.viewport.winfo_toplevel(), False)
        except Exception:
            pass
        self.viewport.focus_set()
        row_id = self._get_row_at_y(event.y)
        if row_id:
            if row_id in self._selected_ids:
                self._selected_ids.remove(row_id)
            else:
                self._selected_ids.add(row_id)
            self._anchor_id = row_id
        self._schedule_coalesced_render()
        self._trigger_custom_binding("<<TreeviewSelect>>", event)

    def _on_shift_click(self, event):
        try:
            from jpd_gui.theme import mark_focus_visible

            mark_focus_visible(self.viewport.winfo_toplevel(), False)
        except Exception:
            pass
        self.viewport.focus_set()
        row_id = self._get_row_at_y(event.y)
        if row_id and self._anchor_id and self._anchor_id in self._items:
            idx1 = self._items.index(self._anchor_id)
            idx2 = self._items.index(row_id)
            start_i = min(idx1, idx2)
            end_i = max(idx1, idx2)
            self._selected_ids = set(self._items[start_i : end_i + 1])
        elif row_id:
            self._selected_ids = {row_id}
            self._anchor_id = row_id
        self._schedule_coalesced_render()
        self._trigger_custom_binding("<<TreeviewSelect>>", event)

    def _on_double_click(self, event):
        row_id = self._get_row_at_y(event.y)
        if row_id and self._is_retry_hit(row_id, event.x, event.y):
            return
        if row_id:
            self._selected_ids = {row_id}
            self._anchor_id = row_id
            self._schedule_coalesced_render()
            self._trigger_custom_binding("<Double-1>", event)

    def _on_right_click(self, event):
        try:
            from jpd_gui.theme import mark_focus_visible

            mark_focus_visible(self.viewport.winfo_toplevel(), False)
        except Exception:
            pass
        self.viewport.focus_set()
        row_id = self._get_row_at_y(event.y)
        if row_id and row_id not in self._selected_ids:
            self._selected_ids = {row_id}
            self._anchor_id = row_id
            self._render_viewport()
        self._trigger_custom_binding("<Button-3>", event)

    def _on_key_up(self, event):
        if not self._items:
            return "break"
        if not self._selected_ids:
            new_id = self._items[0]
        else:
            cur_id = self._anchor_id or list(self._selected_ids)[0]
            cur_idx = self._items.index(cur_id) if cur_id in self._items else 0
            new_idx = max(0, cur_idx - 1)
            new_id = self._items[new_idx]
        self._selected_ids = {new_id}
        self._anchor_id = new_id
        self._scroll_into_view(new_id)
        self._render_viewport()
        self._trigger_custom_binding("<<TreeviewSelect>>", event)
        return "break"

    def _on_key_down(self, event):
        if not self._items:
            return "break"
        if not self._selected_ids:
            new_id = self._items[0]
        else:
            cur_id = self._anchor_id or list(self._selected_ids)[0]
            cur_idx = self._items.index(cur_id) if cur_id in self._items else 0
            new_idx = min(len(self._items) - 1, cur_idx + 1)
            new_id = self._items[new_idx]
        self._selected_ids = {new_id}
        self._anchor_id = new_id
        self._scroll_into_view(new_id)
        self._render_viewport()
        self._trigger_custom_binding("<<TreeviewSelect>>", event)
        return "break"

    def _on_key_home(self, event):
        if self._items:
            new_id = self._items[0]
            self._selected_ids = {new_id}
            self._anchor_id = new_id
            self._scroll_into_view(new_id)
            self._render_viewport()
            self._trigger_custom_binding("<<TreeviewSelect>>", event)
        return "break"

    def _on_key_end(self, event):
        if self._items:
            new_id = self._items[-1]
            self._selected_ids = {new_id}
            self._anchor_id = new_id
            self._scroll_into_view(new_id)
            self._render_viewport()
            self._trigger_custom_binding("<<TreeviewSelect>>", event)
        return "break"

    def select_all(self):
        self._selected_ids = set(self._items)
        self._render_viewport()
        self._trigger_custom_binding("<<TreeviewSelect>>", None)

    def _on_key_select_all(self, event):
        self._selected_ids = set(self._items)
        self._render_viewport()
        self._trigger_custom_binding("<<TreeviewSelect>>", event)
        return "break"

    def _on_key_escape(self, event):
        if self._selected_ids:
            self._selected_ids.clear()
            self._anchor_id = None
            self._render_viewport()
            self._trigger_custom_binding("<<TreeviewSelect>>", event)
        return "break"

    def _on_key_delete(self, event):
        self._trigger_custom_binding("<Delete>", event)
        return "break"

    def _on_key_return(self, event):
        if not self._items:
            if self.on_add_url_click:
                self.on_add_url_click()
            return "break"
        self._trigger_custom_binding("<Double-1>", event)
        return "break"

    def _on_key_space(self, event):
        if not self._items:
            if self.on_add_url_click:
                self.on_add_url_click()
            return "break"
        self._trigger_custom_binding("<space>", event)
        return "break"

    def _scroll_into_view(self, row_id: str):
        if row_id not in self._items:
            return
        idx = self._items.index(row_id)
        row_top = idx * self.row_height
        row_bot = row_top + self.row_height
        vh = self.viewport.winfo_height()

        if row_top < self._scroll_offset_y:
            self._scroll_offset_y = row_top
        elif row_bot > self._scroll_offset_y + vh:
            self._scroll_offset_y = row_bot - vh
        self._update_scroll_bounds()

    def _on_mouse_move(self, event):
        if not self._items:
            over_btn = False
            over_link = False
            if self._empty_btn_bounds:
                bx1, by1, bx2, by2 = self._empty_btn_bounds
                over_btn = bx1 <= event.x <= bx2 and by1 <= event.y <= by2
            if self._empty_ext_link_bounds:
                lx1, ly1, lx2, ly2 = self._empty_ext_link_bounds
                over_link = lx1 <= event.x <= lx2 and ly1 <= event.y <= ly2
            self.viewport.configure(cursor="hand2" if (over_btn or over_link) else "")
            if over_link:
                if self._hover_tip_key != "empty_ext_link":
                    self._hover_tip_key = "empty_ext_link"
                    self._show_url_tooltip(event.x_root, event.y_root, tr("empty_ext_link_tip"))
            elif self._hover_tip_key == "empty_ext_link":
                self._hover_tip_key = None
                self._hide_url_tooltip()
            return

        row_id = self._get_row_at_y(event.y)
        over_retry = row_id if (row_id and self._is_retry_hit(row_id, event.x, event.y)) else None
        need_render = False
        if row_id != self._hover_id:
            self._hover_id = row_id
            need_render = True
        if over_retry != self._hover_retry_id:
            self._hover_retry_id = over_retry
            need_render = True
        if need_render:
            self._schedule_coalesced_render()

        if over_retry:
            self.viewport.configure(cursor="hand2")
            self._hide_url_tooltip()
            return

        self.viewport.configure(cursor="")
        if row_id:
            st_info = self._status_hover_bounds.get(row_id)
            if st_info and st_info["x1"] <= event.x <= st_info["x2"] and st_info["y1"] <= event.y <= st_info["y2"]:
                if st_info.get("text"):
                    self._show_url_tooltip(event.x_root, event.y_root, st_info["text"])
                    return
            info = self._name_hover_bounds.get(row_id)
            if info and info["x1"] <= event.x <= info["x2"] and info["y1"] <= event.y <= info["y2"]:
                diag = info.get("diag", "")
                if info["url"]:
                    tip_txt = f"{info['full_name']}\n{info['url']}" if info["clipped"] else info["url"]
                    if diag:
                        tip_txt = f"{tip_txt}\n{diag}"
                    self._show_url_tooltip(event.x_root, event.y_root, tip_txt)
                    return
                elif info["clipped"] and info["full_name"]:
                    tip_txt = f"{info['full_name']}\n{diag}" if diag else info["full_name"]
                    self._show_url_tooltip(event.x_root, event.y_root, tip_txt)
                    return
                elif diag:
                    self._show_url_tooltip(event.x_root, event.y_root, diag)
                    return
        self._hide_url_tooltip()

    def _on_mouse_leave(self, event):
        self.viewport.configure(cursor="")
        if self._hover_id is not None or self._hover_retry_id is not None:
            self._hover_id = None
            self._hover_retry_id = None
            self._schedule_coalesced_render()
        self._hide_url_tooltip()

    def _show_url_tooltip(self, rx: int, ry: int, text: str):
        if not text:
            self._hide_url_tooltip()
            return
        if self._hover_tip_key == text and self._url_tooltip_win:
            return
        self._hide_url_tooltip()
        self._hover_tip_key = text

        tip = tk.Toplevel(self)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg=THEME["surface"], padx=8, pady=4, highlightbackground=THEME["glass_border"], highlightthickness=1)

        lbl = tk.Label(
            tip,
            text=text,
            bg=THEME["surface"],
            fg=THEME["text_primary"],
            font=FONT_SMALL,
            wraplength=420,
            justify=tk.LEFT,
        )
        lbl.pack()
        tip.geometry(f"+{rx + 12}+{ry + 16}")
        self._url_tooltip_win = tip

    def _hide_url_tooltip(self):
        if self._url_tooltip_win:
            try:
                self._url_tooltip_win.destroy()
            except Exception:
                pass
            self._url_tooltip_win = None
        self._hover_tip_key = None

    def _on_header_click(self, event):
        cur_x = 0
        for k in self.columns_keys:
            w = self._col_config[k]["width"]
            if cur_x <= event.x < cur_x + w:
                cmd = self._col_config[k].get("command")
                if cmd:
                    cmd()
                break
            cur_x += w

    # =========================================================================
    # CACHED TILE & SCROLL FADE ASSETS (ZERO PER-FRAME PIL ALLOCATION)
    # =========================================================================

    def _get_pil_font(self, px_size: int) -> Any:
        cached = self._ext_pil_fonts.get(px_size)
        if cached is not None:
            return cached
        from PIL import ImageFont

        font_obj = None
        for fname in (
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\consolab.ttf",
        ):
            if os.path.exists(fname):
                try:
                    font_obj = ImageFont.truetype(fname, px_size)
                    break
                except Exception:
                    pass
        if font_obj is None:
            try:
                font_obj = ImageFont.truetype("DejaVuSans-Bold.ttf", px_size)
            except Exception:
                font_obj = ImageFont.load_default()
        self._ext_pil_fonts[px_size] = font_obj
        return font_obj

    def _get_ext_tile_photo(self, ext_label: str) -> Optional[Any]:
        """Generates and caches a 2x-SSAA 38x38 translucent extension tile once per extension string."""
        label = (ext_label or "FILE").upper()[:4]
        cached = self._ext_tile_photos.get(label)
        if cached is not None:
            return cached
        try:
            from PIL import Image, ImageDraw, ImageTk

            size = getattr(self, "_tile_size", 38)
            dpi_s = getattr(self, "_scale", 1.0)
            scale = 2
            s = size * scale
            im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            # Neutral tile fill rgba(255,255,255,.07) + border rgba(255,255,255,.09)
            d.rounded_rectangle(
                [0, 0, s - 1, s - 1],
                radius=scale_dim(RADIUS_TILE, dpi_s) * scale,
                fill=(255, 255, 255, 18),
                outline=(255, 255, 255, 23),
                width=scale,
            )
            f_px = scale_dim(19 if len(label) <= 3 else 15, dpi_s)
            pil_font = self._get_pil_font(f_px)
            txt_col = (170, 181, 199, 255)  # THEME["text_secondary"] #aab5c7
            try:
                d.text((s // 2, s // 2), label, font=pil_font, fill=txt_col, anchor="mm")
            except Exception:
                d.text((s // 2 - len(label) * 4, s // 2 - 7), label, font=pil_font, fill=txt_col)
            out = im.resize((size, size), Image.Resampling.LANCZOS)
            self._ext_tile_pils[label] = out
            master = self.winfo_toplevel()
            ph = ImageTk.PhotoImage(out, master=master)
            if len(self._ext_tile_photos) > 128:
                self._ext_tile_photos.clear()
                self._ext_tile_pils.clear()
                self._ext_tile_clip_photos.clear()
            self._ext_tile_photos[label] = ph
            return ph
        except Exception:
            return None

    def _get_clipped_ext_tile_photo(self, ext_label: str, vis_h: int) -> Optional[Any]:
        """Returns cached cropped top vis_h slice of extension tile for partially-clipped bottom rows."""
        label = (ext_label or "FILE").upper()[:4]
        tile_sz = getattr(self, "_tile_size", 38)
        if vis_h >= tile_sz:
            return self._get_ext_tile_photo(label)
        if vis_h <= 0:
            return None
        ck = (label, vis_h)
        cached = self._ext_tile_clip_photos.get(ck)
        if cached is not None:
            return cached
        full_ph = self._get_ext_tile_photo(label)
        pil_full = self._ext_tile_pils.get(label)
        if pil_full is None:
            return full_ph
        try:
            from PIL import ImageTk

            cropped = pil_full.crop((0, 0, tile_sz, vis_h))
            ph = ImageTk.PhotoImage(cropped, master=self.winfo_toplevel())
            if len(self._ext_tile_clip_photos) > 256:
                self._ext_tile_clip_photos.clear()
            self._ext_tile_clip_photos[ck] = ph
            return ph
        except Exception:
            return full_ph

    def _get_scroll_fade_photo(self, vw: int, fade_h: int = 24) -> Optional[Any]:
        """Builds/caches a subtle bottom scroll fade image keyed solely on viewport width."""
        w = max(16, int(vw))
        cached = self._scroll_fade_photos.get(w)
        if cached is not None:
            return cached
        try:
            from PIL import Image, ImageTk

            if self._fade_col_pil is None:
                col = Image.new("RGBA", (1, fade_h), (0, 0, 0, 0))
                for r_y in range(fade_h):
                    t = r_y / max(1, fade_h - 1)
                    alpha = int(218 * (t ** 1.45))
                    col.putpixel((0, r_y), (11, 15, 23, alpha))
                self._fade_col_pil = col
            band = self._fade_col_pil.resize((w, fade_h), Image.Resampling.NEAREST)
            ph = ImageTk.PhotoImage(band, master=self.winfo_toplevel())
            if len(self._scroll_fade_photos) > 24:
                self._scroll_fade_photos.clear()
            self._scroll_fade_photos[w] = ph
            return ph
        except Exception:
            return None

    # =========================================================================
    # RENDERING ENGINE (VIRTUALIZED VIEWPORT & HEADER)
    # =========================================================================

    def _get_cached_font(self, font_spec: tuple[Any, ...]) -> Any:
        f = self._font_obj_cache.get(font_spec)
        if f is None:
            f = tkfont.Font(root=self, font=font_spec)
            self._font_obj_cache[font_spec] = f
        return f

    def _clear_row_widget(self, item_id: str):
        rw = self._row_widgets.pop(item_id, None)
        self._row_sigs.pop(item_id, None)
        self._retry_bounds.pop(item_id, None)
        self._name_hover_bounds.pop(item_id, None)
        self._status_hover_bounds.pop(item_id, None)
        if rw:
            try:
                self.viewport.delete(*rw["all"])
            except Exception:
                pass

    def _clear_all_row_widgets(self):
        self._retry_bounds.clear()
        self._name_hover_bounds.clear()
        self._status_hover_bounds.clear()
        if not self._row_widgets:
            self._row_sigs.clear()
            return
        all_ids = []
        for rw in self._row_widgets.values():
            all_ids.extend(rw["all"])
        self._row_widgets.clear()
        self._row_sigs.clear()
        if all_ids:
            try:
                self.viewport.delete(*all_ids)
            except Exception:
                pass

    def _redraw_header(self, event=None, force: bool = False):
        hw = self.header_canvas.winfo_width()
        hh = self.HEADER_HEIGHT
        if hw < 4:
            return

        resizing = getattr(self, "_resizing", False)
        sliding = getattr(self, "_sliding", False)
        opaque = is_opaque_mode()
        cols_sig = tuple(
            (k, self._col_config[k]["width"], self._col_config[k].get("title", k.title()), self._col_config[k].get("anchor", tk.W))
            for k in self.columns_keys
        )

        # Header background: coordinate-aligned glass backdrop matching TactileTableContainer
        drew_glass = False
        bg_x = 0
        if hw >= 10:
            try:
                top_w = self.header_canvas.winfo_toplevel()
                rx, ry, _, _ = get_widget_root_coords(self.header_canvas)
                qrx = (rx // 16) * 16
                qry = (ry // 16) * 16
                if sliding:
                    bg_x = -rx
                    req_rx = 0
                    req_w = max(hw + rx, top_w.winfo_width() + 240)
                    qw = ((req_w + 15) // 16) * 16
                    qh = ((hh + 15) // 16) * 16
                    key = (qw, qh, req_rx, qry, opaque)
                    reuse_ok = (
                        self._header_glass_key is not None
                        and self._header_glass_photo is not None
                        and self._header_glass_key[0] >= hw + rx
                        and self._header_glass_key[1] >= hh
                        and self._header_glass_key[2] == 0
                        and abs(self._header_glass_key[3] - qry) <= 16
                        and self._header_glass_key[4] == opaque
                    )
                elif resizing:
                    req_rx = qrx
                    step_w = ((hw + 127) // 128) * 128
                    qh = ((hh + 15) // 16) * 16
                    key = (step_w, qh, req_rx, qry, opaque)
                    reuse_ok = (
                        self._header_glass_key is not None
                        and self._header_glass_photo is not None
                        and self._header_glass_key[0] >= hw
                        and self._header_glass_key[1] >= hh
                        and self._header_glass_key[4] == opaque
                    )
                else:
                    req_rx = qrx
                    qw = ((hw + 15) // 16) * 16
                    qh = ((hh + 15) // 16) * 16
                    key = (qw, qh, req_rx, qry, opaque)
                    reuse_ok = False

                if (force and not reuse_ok) or (not reuse_ok and (key != self._header_glass_key or self._header_glass_photo is None)):
                    self._header_glass_photo = AmbientMeshEngine.get_shared().create_glass_backdrop(
                        w=key[0],
                        h=key[1],
                        root_x=req_rx,
                        root_y=qry,
                        tint_rgba=TABLE_SURFACE_RGBA,
                        master=self.header_canvas,
                    )
                    self._header_glass_key = key
                drew_glass = self._header_glass_photo is not None
            except Exception:
                drew_glass = False

        header_sig = (hw, bg_x, self._header_glass_key if drew_glass else ("solid", THEME["tree_bg"]), cols_sig)
        if not force and self._header_items and header_sig == self._header_last_sig:
            return
        self._header_last_sig = header_sig

        if drew_glass:
            fb_id = self._header_items.pop("bg_fallback", None)
            if fb_id is not None:
                self.header_canvas.delete(fb_id)
            bg_id = self._header_items.get("bg")
            if bg_id is None:
                bg_id = self.header_canvas.create_image(bg_x, 0, image=self._header_glass_photo, anchor=tk.NW, tags="hdr_bg")
                self._header_items["bg"] = bg_id
            else:
                self.header_canvas.coords(bg_id, bg_x, 0)
                self.header_canvas.itemconfigure(bg_id, image=self._header_glass_photo)
        else:
            bg_id = self._header_items.pop("bg", None)
            if bg_id is not None:
                self.header_canvas.delete(bg_id)
            fb_id = self._header_items.get("bg_fallback")
            if fb_id is None:
                fb_id = self.header_canvas.create_rectangle(0, 0, hw, hh, fill=THEME["tree_bg"], outline="", tags="hdr_bg")
                self._header_items["bg_fallback"] = fb_id
            else:
                self.header_canvas.coords(fb_id, 0, 0, hw, hh)
                self.header_canvas.itemconfigure(fb_id, fill=THEME["tree_bg"])

        col_widths = {k: int(self._col_config[k]["width"]) for k in self.columns_keys}
        self._paint_header_items(
            self.header_canvas,
            self._header_items,
            ox=0,
            oy=0,
            hw=hw,
            col_widths=col_widths,
            tags="hdr_fg",
            clip_right=None,
        )
        self.header_canvas.tag_lower("hdr_bg")

    def _paint_header_items(
        self,
        canvas: tk.Canvas,
        item_map: dict[str, Any],
        *,
        ox: int,
        oy: int,
        hw: int,
        col_widths: dict[str, int],
        tags: Any,
        clip_right: Optional[int] = None,
    ):
        """Single source of truth for 34px table header border and column titles."""
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        hh = self.HEADER_HEIGHT
        bot_id = item_map.get("bot")
        if bot_id is None:
            item_map["bot"] = canvas.create_line(
                ox + sp(6), oy + hh - 1, max(ox + sp(6), ox + hw - sp(6)), oy + hh - 1,
                fill=THEME["row_divider"], width=1, tags=tags,
            )
        else:
            canvas.coords(bot_id, ox + sp(6), oy + hh - 1, max(ox + sp(6), ox + hw - sp(6)), oy + hh - 1)
            canvas.itemconfigure(bot_id, fill=THEME["row_divider"], state="normal")

        cur_x = ox
        limit_r = clip_right if clip_right is not None else (ox + hw)
        for k in self.columns_keys:
            conf = self._col_config[k]
            cw = int(col_widths[k])
            title = conf.get("title", k.title()).upper()
            anchor = conf.get("anchor", tk.W)
            pad_l = sp(16) if k == "name" else sp(12)
            pad_r = sp(12) if k == "size" else sp(14)

            txt_key = f"txt_{k}"
            txt_id = item_map.get(txt_key)
            if txt_id is None:
                txt_id = canvas.create_text(
                    cur_x + pad_l, oy + (hh // 2), text=title, fill=THEME["text_tertiary"],
                    font=(FONT_DISPLAY, 8, "bold"), anchor=anchor, tags=tags,
                )
                item_map[txt_key] = txt_id

            if clip_right is not None:
                col_r = cur_x + cw
                vis_r = min(col_r, limit_r) - 4
                if cur_x >= limit_r - 16 or (vis_r - (cur_x + 8)) < 14:
                    canvas.itemconfigure(txt_id, state="hidden")
                else:
                    if anchor == tk.E and col_r <= limit_r:
                        tx, u_anchor = col_r - pad_r, tk.E
                        disp = self._fit_text_with_ellipsis(title, max(16, cw - 16), (FONT_DISPLAY, 8, "bold")) if cw < 40 else title
                    elif anchor == tk.CENTER and col_r <= limit_r:
                        tx, u_anchor = cur_x + (cw // 2), tk.CENTER
                        disp = title
                    else:
                        tx, u_anchor = cur_x + pad_l, tk.W
                        avail = max(12, vis_r - tx)
                        disp = title if self._measure_text_raw(title, (FONT_DISPLAY, 8, "bold")) <= avail else ""
                    if disp:
                        canvas.coords(txt_id, tx, oy + (hh // 2))
                        canvas.itemconfigure(txt_id, state="normal", text=disp, anchor=u_anchor, fill=THEME["text_tertiary"])
                    else:
                        canvas.itemconfigure(txt_id, state="hidden")
            else:
                tx = cur_x + pad_l if anchor == tk.W else (cur_x + cw - pad_r if anchor == tk.E else cur_x + (cw // 2))
                canvas.coords(txt_id, tx, oy + (hh // 2))
                canvas.itemconfigure(txt_id, state="normal", text=title, anchor=anchor, fill=THEME["text_tertiary"])

            cur_x += cw

    def _schedule_coalesced_render(self):
        """Coalesce bursts of insert()/item() calls into a single viewport render."""
        if self._render_scheduled:
            return
        self._render_scheduled = True
        self._coalesced_render_id = self.viewport.after_idle(self._coalesced_render)

    def _coalesced_render(self):
        self._coalesced_render_id = None
        self._render_scheduled = False
        try:
            if not self.winfo_exists() or not self.viewport.winfo_exists():
                return
        except Exception:
            return
        if getattr(self, "_sliding", False) or getattr(self, "_resizing", False):
            self._pending_coalesced_after_slide = True
            return
        self._pending_coalesced_after_slide = False
        self._render_viewport()

    def _render_viewport(self):
        self._pending_coalesced_after_slide = False
        vh = self.viewport.winfo_height()
        vw = self.viewport.winfo_width()

        # 0. Translucent Liquid Glass Mesh Background behind all rows
        self._ensure_viewport_glass_photo(vw, vh)

        # Check Empty State
        if not self._items:
            self._clear_all_row_widgets()
            if self._scroll_fade_id is not None:
                self.viewport.itemconfigure(self._scroll_fade_id, state="hidden")
            self.viewport.delete("empty_state")
            self._render_empty_state(vw, vh)
            self._draw_focus_ring()
            return

        if self._empty_btn_bounds is not None or self._empty_ext_link_bounds is not None or self.viewport.find_withtag("empty_state"):
            self.viewport.delete("empty_state")
        self._empty_btn_bounds = None
        self._empty_ext_link_bounds = None

        total_rows = len(self._items)
        start_idx = max(0, self._scroll_offset_y // self.row_height)
        end_idx = min(total_rows, (self._scroll_offset_y + vh) // self.row_height + 1)

        visible_iids = set(self._items[start_idx:end_idx])
        for old_iid in [k for k in self._row_widgets.keys() if k not in visible_iids]:
            self._clear_row_widget(old_iid)

        col_x: dict[str, int] = {}
        cur_x = 0
        for k in self.columns_keys:
            col_x[k] = cur_x
            cur_x += self._col_config[k]["width"]

        resizing = getattr(self, "_resizing", False)
        for idx in range(start_idx, end_idx):
            item_id = self._items[idx]
            y = (idx * self.row_height) - self._scroll_offset_y
            next_sel = (idx + 1 < total_rows) and (self._items[idx + 1] in self._selected_ids)
            is_last = idx == (total_rows - 1)
            self._render_row(
                item_id,
                idx,
                y,
                vw,
                col_x=col_x,
                resizing=resizing,
                hide_bottom_sep=(next_sel or is_last),
            )

        # Subtle bottom scroll fade only when rows overflow below viewport bottom
        has_more_below = (total_rows * self.row_height) > (self._scroll_offset_y + vh)
        fade_h = 24
        if has_more_below and vw >= 24 and vh >= fade_h + 12:
            f_ph = self._get_scroll_fade_photo(vw, fade_h)
            if f_ph is not None:
                fy = vh - fade_h
                if self._scroll_fade_id is None:
                    self._scroll_fade_id = self.viewport.create_image(
                        0, fy, image=f_ph, anchor=tk.NW, tags="scroll_fade"
                    )
                else:
                    self.viewport.coords(self._scroll_fade_id, 0, fy)
                    self.viewport.itemconfigure(self._scroll_fade_id, image=f_ph, state="normal")
                self.viewport.tag_raise("scroll_fade")
        elif self._scroll_fade_id is not None:
            self.viewport.itemconfigure(self._scroll_fade_id, state="hidden")

        if self._bg_mesh_id is not None:
            self.viewport.tag_lower("bg_mesh")
        self._draw_focus_ring()

    def _ensure_viewport_glass_photo(self, vw: int, vh: int):
        """Renders a coordinate-aligned Liquid Glass mesh backdrop behind table rows."""
        if vw < 10 or vh < 10:
            return
        try:
            top_w = self.viewport.winfo_toplevel()
            rx, ry, _, _ = get_widget_root_coords(self.viewport)
            qrx = (rx // 16) * 16
            qry = (ry // 16) * 16
            sliding = getattr(self, "_sliding", False)
            resizing = getattr(self, "_resizing", False)
            opaque = is_opaque_mode()
            prev_key = getattr(self, "_viewport_glass_key", None)
            if sliding and prev_key is not None and self.viewport.find_withtag("bg_mesh"):
                pw, ph, prx, pry, popq = prev_key
                if pw >= vw + rx and ph >= vh and prx == 0 and abs(pry - qry) <= 16 and popq == opaque:
                    self.viewport.coords("bg_mesh", -rx, 0)
                    self.viewport.tag_lower("bg_mesh")
                    return
            if resizing and prev_key is not None and self._bg_mesh_id is not None and self.viewport.find_withtag("bg_mesh"):
                pw, ph, _prx, _pry, popq = prev_key
                if pw >= vw and ph >= vh and popq == opaque:
                    self.viewport.coords(self._bg_mesh_id, 0, 0)
                    self.viewport.tag_lower("bg_mesh")
                    return
            if sliding:
                req_rx = 0
                req_w = max(vw + rx, top_w.winfo_width() + 240)
                qw = ((req_w + 15) // 16) * 16
                qh = ((vh + 15) // 16) * 16
            elif resizing:
                req_rx = qrx
                qw = ((vw + 127) // 128) * 128
                qh = ((vh + 127) // 128) * 128
            else:
                req_rx = qrx
                qw = ((vw + 15) // 16) * 16
                qh = ((vh + 15) // 16) * 16
            key = (qw, qh, req_rx, qry, opaque)
            if key != prev_key or self._viewport_glass_photo is None:
                self._viewport_glass_photo = AmbientMeshEngine.get_shared().create_glass_backdrop(
                    w=qw,
                    h=qh,
                    root_x=req_rx,
                    root_y=qry,
                    tint_rgba=TABLE_SURFACE_RGBA,
                    master=self.viewport,
                )
                self._viewport_glass_key = key
                if self._bg_mesh_id is not None and self.viewport.find_withtag("bg_mesh"):
                    self.viewport.coords(self._bg_mesh_id, -rx if sliding else 0, 0)
                    self.viewport.itemconfigure(self._bg_mesh_id, image=self._viewport_glass_photo)
                else:
                    self._bg_mesh_id = self.viewport.create_image(
                        -rx if sliding else 0, 0, image=self._viewport_glass_photo, anchor=tk.NW, tags="bg_mesh"
                    )
            else:
                if self._bg_mesh_id is not None:
                    self.viewport.coords(self._bg_mesh_id, -rx if sliding else 0, 0)
            self.viewport.tag_lower("bg_mesh")
        except Exception:
            pass

    def _render_row(
        self,
        item_id: str,
        row_idx: int,
        y: int,
        vw: int,
        col_x: Optional[dict[str, int]] = None,
        resizing: Optional[bool] = None,
        hide_bottom_sep: bool = False,
    ):
        if col_x is None:
            col_x = {}
            cur_x = 0
            for k in self.columns_keys:
                col_x[k] = cur_x
                cur_x += self._col_config[k]["width"]
        col_widths = {k: int(self._col_config[k]["width"]) for k in self.columns_keys}
        if resizing is None:
            resizing = getattr(self, "_resizing", False)
        rw = self._row_widgets.get(item_id)
        rsig = self._row_sigs.setdefault(item_id, {}) if rw is not None else {}
        rw, rsig = self._paint_row_items(
            self.viewport,
            rw,
            rsig,
            item_id=item_id,
            ox=0,
            y=y,
            vw=vw,
            col_widths=col_widths,
            col_x=col_x,
            resizing=bool(resizing),
            tags=("row_item", f"row_{item_id}"),
            clip_right=None,
            hide_bottom_sep=hide_bottom_sep,
        )
        self._row_widgets[item_id] = rw
        self._row_sigs[item_id] = rsig

    def _measure_text_raw(self, text: str, font_spec: tuple[Any, ...]) -> int:
        wkey = (text, font_spec)
        w = self._full_text_widths.get(wkey)
        if w is None:
            try:
                w = int(self._get_cached_font(font_spec).measure(text))
            except Exception:
                w = len(text) * 7
            self._full_text_widths[wkey] = w
        return w

    def _extract_row_info(self, item_id: str) -> dict[str, Any]:
        data = self._data.get(item_id, {})
        values = data.get("values", ())
        tags = tuple(str(t).lower() for t in data.get("tags", ()))
        meta = data.get("meta") or {}
        if ("url" in meta or "pct" in meta or len(self.columns_keys) <= 4) and len(values) <= 4:
            fn = str(values[0]) if len(values) > 0 else ""
            status_raw = str(values[1]) if len(values) > 1 else ""
            size_str = str(values[2]) if len(values) > 2 else ""
            speed_str = str(values[3]) if len(values) > 3 else ""
            url_str = str(meta.get("url", ""))
            eta_str = str(meta.get("eta_text", ""))
            if meta.get("pct") is not None:
                pct_val = max(0.0, min(100.0, float(meta["pct"])))
            elif "completed" in tags or "completed" in status_raw.lower() or "selesai" in status_raw.lower():
                pct_val = 100.0
            else:
                pct_val = 0.0
        else:
            # Backward compatibility for callers passing legacy 6-tuples directly
            fn = str(values[0]) if len(values) > 0 else ""
            size_str = str(values[1]) if len(values) > 1 else ""
            status_raw = str(values[2]) if len(values) > 2 else ""
            prog_raw = str(values[3]) if len(values) > 3 else ""
            speed_str = str(values[4]) if len(values) > 4 else ""
            url_str = str(values[5]) if len(values) > 5 else str(meta.get("url", ""))
            eta_str = str(meta.get("eta_text", ""))
            pct_f, _ = self._parse_progress(prog_raw)
            pct_val = pct_f * 100.0

        fn_clean = _ICON_PREFIX_RE.sub("", fn).strip()
        clean_status = _STATUS_PREFIX_RE.sub("", status_raw).strip()
        st_lower = clean_status.lower()
        kind = "queued"
        if "completed" in tags or "selesai" in st_lower or "completed" in st_lower:
            kind = "completed"
        elif "downloading" in tags or "mengunduh" in st_lower or "downloading" in st_lower:
            kind = "downloading"
        elif "paused" in tags or "dijeda" in st_lower or "paused" in st_lower:
            kind = "paused"
        elif "failed" in tags or "cancelled" in tags or "error" in tags or "gagal" in st_lower or "failed" in st_lower:
            kind = "failed"
        elif "queued" in tags or "antre" in st_lower or "mengantri" in st_lower or "queued" in st_lower:
            kind = "queued"

        status_tip = str(meta.get("status_tip") or "").strip()
        diag_txt = status_tip or str(meta.get("resume_notice") or "").strip()
        err_txt = str(meta.get("error") or "").strip()
        if err_txt and not diag_txt:
            diag_txt = err_txt

        return {
            "fn_clean": fn_clean,
            "ext_label": extract_ext_label(fn_clean, url_str),
            "size_str": size_str,
            "status_clean": clean_status,
            "speed_str": speed_str,
            "url": url_str,
            "host": extract_source_host(url_str),
            "eta_text": eta_str,
            "pct_val": pct_val,
            "pct_frac": max(0.0, min(1.0, pct_val / 100.0)),
            "kind": kind,
            "diag": diag_txt,
        }

    def _paint_row_items(
        self,
        canvas: tk.Canvas,
        rw: Optional[dict[str, Any]],
        rsig: dict[str, Any],
        *,
        item_id: str,
        ox: int,
        y: int,
        vw: int,
        col_widths: dict[str, int],
        col_x: dict[str, int],
        resizing: bool,
        tags: Any,
        clip_right: Optional[int] = None,
        clip_bottom: Optional[int] = None,
        hide_bottom_sep: bool = False,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Single source of truth for Stage C 60px row/cell creation, layout, and updates.

        Both GlassTableView.viewport (ox=0, clip_right=None) and _WindowResizeOverlay
        (ox=ix, clip_right=ix+vw) invoke this method directly.
        """
        info = self._extract_row_info(item_id)
        is_selected = item_id in self._selected_ids
        is_hovered = item_id == self._hover_id
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        tile_sz = getattr(self, "_tile_size", sp(38))
        rad_row = sp(RADIUS_ROW)
        rh = self.row_height
        mid_y = y + (rh // 2)
        is_live_vp = (ox == 0 and clip_right is None)
        limit_r = clip_right if clip_right is not None else (ox + vw)

        if rw is None:
            rx1, rx2 = ox + sp(8), max(ox + sp(20), min(limit_r - sp(8), ox + vw - sp(8)))
            bg_rect = canvas.create_polygon(
                round_rectangle_points(rx1, y + sp(3), rx2, y + rh - sp(3), rad_row),
                fill="", outline="", width=1, smooth=True, state="hidden", tags=tags,
            )
            sep_line = canvas.create_line(
                ox + sp(16), y + rh - 1, max(ox + sp(16), limit_r - sp(16)), y + rh - 1,
                fill=THEME["row_divider"], tags=tags,
            )
            ext_tile = canvas.create_image(ox + sp(16), y + (rh - tile_sz) // 2, anchor=tk.NW, tags=tags)
            name_txt = canvas.create_text(
                ox + sp(68), y + sp(20), text="", font=(FONT_DISPLAY, 9, "bold"),
                fill=THEME["text_primary"], anchor=tk.W, tags=tags,
            )
            sub_txt = canvas.create_text(
                ox + sp(68), y + sp(40), text="", font=(FONT_DISPLAY, 8),
                fill=THEME["text_muted"], anchor=tk.W, state="hidden", tags=tags,
            )
            prog_trough = draw_round_rectangle(
                canvas, ox + sp(68), y + sp(38), ox + sp(160), y + sp(43), r=sp(2),
                fill="#1e2534", outline="", width=0, state="hidden", tags=tags,
            )
            prog_fill = draw_round_rectangle(
                canvas, ox + sp(68), y + sp(38), ox + sp(76), y + sp(43), r=sp(2),
                fill=THEME["accent_glow"], outline="", width=0, state="hidden", tags=tags,
            )
            prog_shim = canvas.create_rectangle(
                ox + sp(68), y + sp(39), ox + sp(80), y + sp(42), fill="#a8ecff", outline="", state="hidden", tags=tags,
            )
            prog_pct = canvas.create_text(
                ox + sp(170), y + sp(40), text="", font=(FONT_DISPLAY, 8),
                fill=THEME["text_muted"], anchor=tk.W, state="hidden", tags=tags,
            )
            status_dot = canvas.create_text(
                ox + col_x.get("status", sp(260)) + sp(12), mid_y, text="●", font=(FONT_DISPLAY, 8),
                fill=THEME["text_secondary"], anchor=tk.W, tags=tags,
            )
            status_txt = canvas.create_text(
                ox + col_x.get("status", sp(260)) + sp(24), mid_y, text="", font=(FONT_DISPLAY, 9),
                fill=THEME["text_secondary"], anchor=tk.W, tags=tags,
            )
            size_txt = canvas.create_text(
                ox + col_x.get("size", sp(372)) + col_widths.get("size", sp(84)) - sp(12), mid_y,
                text="", font=(FONT_DISPLAY, 9), fill=THEME["text_secondary"], anchor=tk.E, tags=tags,
            )
            speed_txt = canvas.create_text(
                ox + col_x.get("speed", sp(456)) + col_widths.get("speed", sp(104)) - sp(14), mid_y,
                text="", font=(FONT_DISPLAY, 9, "bold"), fill=THEME["text_primary"], anchor=tk.E, tags=tags,
            )
            eta_txt = canvas.create_text(
                ox + col_x.get("speed", sp(456)) + col_widths.get("speed", sp(104)) - sp(14), y + sp(39),
                text="", font=(FONT_DISPLAY, 8), fill=THEME["text_muted"], anchor=tk.E, state="hidden", tags=tags,
            )
            retry_bg = draw_round_rectangle(
                canvas, ox + vw - sp(70), mid_y - sp(13), ox + vw - sp(14), mid_y + sp(13), r=sp(12),
                fill="#161d2b", outline="#364154", width=1, state="hidden", tags=tags,
            )
            retry_txt = canvas.create_text(
                ox + vw - sp(42), mid_y, text=tr("btn_retry"), font=(FONT_DISPLAY, 8, "bold"),
                fill=THEME["text_primary"], anchor=tk.CENTER, state="hidden", tags=tags,
            )
            rw = {
                "bg_rect": bg_rect,
                "sep_line": sep_line,
                "ext_tile": ext_tile,
                "name_txt": name_txt,
                "sub_txt": sub_txt,
                "prog_trough": prog_trough,
                "prog_fill": prog_fill,
                "prog_shim": prog_shim,
                "prog_pct": prog_pct,
                "status_dot": status_dot,
                "status_txt": status_txt,
                "size_txt": size_txt,
                "speed_txt": speed_txt,
                "eta_txt": eta_txt,
                "retry_bg": retry_bg,
                "retry_txt": retry_txt,
                "all": [
                    bg_rect, sep_line, ext_tile, name_txt, sub_txt,
                    prog_trough, prog_fill, prog_shim, prog_pct,
                    status_dot, status_txt, size_txt, speed_txt, eta_txt,
                    retry_bg, retry_txt,
                ],
            }
            rsig = {}

        # 1. Row Background: Soft cyan rounded pill on selection / subtle hover / hairline divider
        bot_lim = clip_bottom if clip_bottom is not None else (y + rh)
        sep_clipped = (clip_bottom is not None) and ((y + rh - 1) >= clip_bottom)
        bg_key = (is_selected, is_hovered, hide_bottom_sep, sep_clipped, ox, y, vw, rh, limit_r, bot_lim)
        if rsig.get("bg") != bg_key:
            rsig["bg"] = bg_key
            rx1 = ox + sp(8)
            rx2 = max(rx1 + sp(12), min(limit_r - sp(8), ox + vw - sp(8)))
            ry2 = min(y + rh - sp(3), bot_lim)
            if is_selected and ry2 > y + sp(8):
                canvas.coords(rw["bg_rect"], *round_rectangle_points(rx1, y + sp(3), rx2, ry2, min(rad_row, max(2, (ry2 - (y + sp(3))) // 2))))
                canvas.itemconfigure(
                    rw["bg_rect"], state="normal", fill=THEME["selected_fill"], outline=THEME["selected_border"], width=1,
                )
                canvas.itemconfigure(rw["sep_line"], state="hidden")
            elif is_hovered and not is_live_vp:
                canvas.itemconfigure(rw["bg_rect"], state="hidden")
                if hide_bottom_sep or sep_clipped:
                    canvas.itemconfigure(rw["sep_line"], state="hidden")
                else:
                    canvas.coords(rw["sep_line"], ox + sp(16), y + rh - 1, max(ox + sp(16), limit_r - sp(16)), y + rh - 1)
                    canvas.itemconfigure(rw["sep_line"], state="normal", fill=THEME["row_divider"])
            elif is_hovered and ry2 > y + sp(8):
                canvas.coords(rw["bg_rect"], *round_rectangle_points(rx1, y + sp(3), rx2, ry2, min(rad_row, max(2, (ry2 - (y + sp(3))) // 2))))
                canvas.itemconfigure(
                    rw["bg_rect"], state="normal", fill=THEME["row_hover_fill"], outline="", width=0,
                )
                canvas.itemconfigure(rw["sep_line"], state="hidden")
            else:
                canvas.itemconfigure(rw["bg_rect"], state="hidden")
                if hide_bottom_sep or sep_clipped:
                    canvas.itemconfigure(rw["sep_line"], state="hidden")
                else:
                    canvas.coords(rw["sep_line"], ox + sp(16), y + rh - 1, max(ox + sp(16), limit_r - sp(16)), y + rh - 1)
                    canvas.itemconfigure(rw["sep_line"], state="normal", fill=THEME["row_divider"])

        # Determine semantic status dot/progress color
        kind = info["kind"]
        if kind == "completed":
            st_color = THEME["success"]
        elif kind == "downloading":
            st_color = THEME["status_downloading"]
        elif kind == "paused":
            st_color = THEME["status_paused"]
        elif kind == "failed":
            st_color = THEME["status_failed"]
        else:
            st_color = THEME["status_queued"]

        # 2. Col 0: NAME (38*s Extension Tile + Bold Name + Progress Pill / Waiting / Source Host)
        name_col_x = ox + col_x.get("name", 0)
        name_col_w = int(col_widths.get("name", sp(260)))
        tile_x = name_col_x + sp(16)
        tile_y = y + (rh - tile_sz) // 2
        text_x = tile_x + tile_sz + sp(14)
        name_right = min(name_col_x + name_col_w - sp(10), limit_r - sp(6))
        avail_text_w = max(0, name_right - text_x)

        tile_vis_h = (bot_lim - tile_y) if (clip_bottom is not None and tile_y + tile_sz > bot_lim) else tile_sz
        hide_tile = (clip_right is not None and (tile_x + tile_sz > limit_r - 2)) or (tile_vis_h <= 0)
        tile_ph = None if hide_tile else self._get_clipped_ext_tile_photo(info["ext_label"], tile_vis_h)
        if rsig.get("tile_pos") != (tile_x, tile_y, hide_tile, tile_ph):
            rsig["tile_pos"] = (tile_x, tile_y, hide_tile, tile_ph)
            if hide_tile or tile_ph is None:
                canvas.itemconfigure(rw["ext_tile"], state="hidden")
            else:
                canvas.coords(rw["ext_tile"], tile_x, tile_y)
                canvas.itemconfigure(rw["ext_tile"], image=tile_ph, state="normal")

        eff_name_w = (avail_text_w // 16) * 16 if (resizing and avail_text_w > 64) else avail_text_w
        line1_y = y + sp(20)
        line2_y = y + sp(40)
        hide_line1 = (clip_bottom is not None) and (line1_y - sp(8) >= clip_bottom)
        hide_line2 = (clip_bottom is not None) and (line2_y - sp(8) >= clip_bottom)
        hide_mid = (clip_bottom is not None) and (mid_y - sp(13) >= clip_bottom)
        fn_clean = info["fn_clean"]
        disp_name = (
            self._fit_text_with_ellipsis(fn_clean, max(20, avail_text_w), (FONT_DISPLAY, 9, "bold"))
            if avail_text_w >= 20 else ""
        )
        if is_live_vp:
            self._name_hover_bounds[item_id] = {
                "x1": name_col_x + 8,
                "y1": y,
                "x2": name_right + 8,
                "y2": y + rh,
                "full_name": fn_clean,
                "clipped": bool(disp_name and disp_name != fn_clean),
                "url": info["url"],
                "is_completed": (kind == "completed"),
                "diag": info.get("diag", ""),
            }

        if rsig.get("name_xy") != (text_x, line1_y, avail_text_w < 20 or hide_line1):
            rsig["name_xy"] = (text_x, line1_y, avail_text_w < 20 or hide_line1)
            canvas.coords(rw["name_txt"], text_x, line1_y)
        if rsig.get("name_val") != (eff_name_w, fn_clean, avail_text_w < 20 or hide_line1):
            rsig["name_val"] = (eff_name_w, fn_clean, avail_text_w < 20 or hide_line1)
            if hide_line1 or avail_text_w < 20 or not disp_name:
                canvas.itemconfigure(rw["name_txt"], state="hidden")
            else:
                canvas.itemconfigure(rw["name_txt"], state="normal", text=disp_name, fill=THEME["text_primary"])

        # Line 2 inside NAME cell
        if hide_line2:
            rsig["fill_bounds"] = None
            rsig["sub_xy"] = None
            rsig["sub_val"] = None
            rsig["trough_xy"] = None
            rsig["fill_key"] = None
            rsig["shim_key"] = None
            rsig["pct_val"] = None
            canvas.itemconfigure(rw["sub_txt"], state="hidden")
            canvas.itemconfigure(rw["prog_trough"], state="hidden")
            canvas.itemconfigure(rw["prog_fill"], state="hidden")
            canvas.itemconfigure(rw["prog_shim"], state="hidden")
            canvas.itemconfigure(rw["prog_pct"], state="hidden")
        elif kind == "completed":
            rsig["fill_bounds"] = None
            rsig["trough_xy"] = None
            rsig["fill_key"] = None
            rsig["shim_key"] = None
            rsig["pct_val"] = None
            canvas.itemconfigure(rw["prog_trough"], state="hidden")
            canvas.itemconfigure(rw["prog_fill"], state="hidden")
            canvas.itemconfigure(rw["prog_shim"], state="hidden")
            canvas.itemconfigure(rw["prog_pct"], state="hidden")
            host_str = info["host"] or info["url"]
            eff_sub_w = (avail_text_w // 16) * 16 if (resizing and avail_text_w > 64) else avail_text_w
            if rsig.get("sub_xy") != (text_x, line2_y, avail_text_w < 20):
                rsig["sub_xy"] = (text_x, line2_y, avail_text_w < 20)
                canvas.coords(rw["sub_txt"], text_x, line2_y)
            if rsig.get("sub_val") != (eff_sub_w, host_str, avail_text_w < 20):
                rsig["sub_val"] = (eff_sub_w, host_str, avail_text_w < 20)
                if avail_text_w < 20 or not host_str:
                    canvas.itemconfigure(rw["sub_txt"], state="hidden")
                else:
                    disp_host = self._fit_text_with_ellipsis(host_str, avail_text_w, (FONT_DISPLAY, 8))
                    canvas.itemconfigure(rw["sub_txt"], state="normal", text=disp_host, fill=THEME["text_muted"])
        else:
            rsig["sub_xy"] = None
            rsig["sub_val"] = None
            canvas.itemconfigure(rw["sub_txt"], state="hidden")
            sub_label = tr("status_waiting") if kind == "queued" else f"{info['pct_val']:.1f}%"
            pct_w = self._measure_text_raw(sub_label, (FONT_DISPLAY, 8))
            bar_h = sp(5)
            bx = text_x
            by = line2_y - (bar_h // 2)
            show_pct = avail_text_w >= (pct_w + sp(48))
            bar_max = max(0, avail_text_w - (pct_w + sp(10) if show_pct else 2))
            bar_w = min(sp(200), bar_max) if avail_text_w >= sp(28) else 0
            hide_bar = bar_w < sp(20)

            if rsig.get("trough_xy") != (bx, by, bar_w, hide_bar, show_pct, line2_y):
                rsig["trough_xy"] = (bx, by, bar_w, hide_bar, show_pct, line2_y)
                if hide_bar:
                    canvas.itemconfigure(rw["prog_trough"], state="hidden")
                    canvas.itemconfigure(rw["prog_pct"], state="hidden")
                else:
                    canvas.coords(
                        rw["prog_trough"],
                        *round_rectangle_points(bx, by, bx + bar_w, by + bar_h, max(2, bar_h // 2)),
                    )
                    canvas.itemconfigure(rw["prog_trough"], state="normal", fill="#202634")
                    if show_pct:
                        canvas.coords(rw["prog_pct"], bx + bar_w + sp(10), line2_y)
                        canvas.itemconfigure(rw["prog_pct"], state="normal")
                    else:
                        canvas.itemconfigure(rw["prog_pct"], state="hidden")

            if rsig.get("pct_val") != sub_label:
                rsig["pct_val"] = sub_label
                canvas.itemconfigure(rw["prog_pct"], text=sub_label, fill=THEME["text_muted"])

            if kind == "queued" or hide_bar or info["pct_frac"] <= 0.0:
                fill_w = 0
                rsig["fill_bounds"] = None
            else:
                fill_w = max(5, min(bar_w, int(bar_w * info["pct_frac"])))
                rsig["fill_bounds"] = (bx, by, fill_w, bar_h)

            if rsig.get("fill_key") != (bx, by, fill_w, st_color, hide_bar):
                rsig["fill_key"] = (bx, by, fill_w, st_color, hide_bar)
                if fill_w > 0:
                    canvas.coords(
                        rw["prog_fill"],
                        *round_rectangle_points(bx, by, bx + fill_w, by + bar_h, 2),
                    )
                    canvas.itemconfigure(rw["prog_fill"], state="normal", fill=st_color)
                else:
                    canvas.itemconfigure(rw["prog_fill"], state="hidden")

            # Active 1200ms linear shimmer sweep (only on visible Downloading rows)
            shim_coords: Optional[tuple[int, int, int, int]] = None
            if (
                (not hide_bar)
                and fill_w > 8
                and kind == "downloading"
                and not is_reduced_motion()
                and not resizing
                and not getattr(self, "_sliding", False)
            ):
                shim_w = 18
                shim_x = bx + int(self._shimmer_phase * (fill_w + shim_w)) - shim_w
                cx1 = max(bx + 1, shim_x)
                cx2 = min(bx + fill_w - 1, shim_x + shim_w)
                if cx2 > cx1:
                    shim_coords = (cx1, by + 1, cx2, by + bar_h - 1)
            if rsig.get("shim_key") != shim_coords:
                rsig["shim_key"] = shim_coords
                if shim_coords is not None:
                    canvas.coords(rw["prog_shim"], *shim_coords)
                    canvas.itemconfigure(rw["prog_shim"], state="normal")
                else:
                    canvas.itemconfigure(rw["prog_shim"], state="hidden")

        # 3. Col 1: STATUS (Colored dot + Status label)
        if "status" in col_x and not hide_mid:
            st_col_x = ox + col_x["status"]
            st_col_w = int(col_widths["status"])
            if is_live_vp:
                if info.get("diag"):
                    self._status_hover_bounds[item_id] = {
                        "x1": st_col_x,
                        "y1": y,
                        "x2": min(st_col_x + st_col_w, limit_r),
                        "y2": y + rh,
                        "text": info["diag"],
                    }
                else:
                    self._status_hover_bounds.pop(item_id, None)
            st_x = st_col_x + sp(12)
            dot_gap = sp(12)
            avail_st_w = min(st_col_x + st_col_w - sp(4), limit_r - sp(4)) - (st_x + dot_gap)
            hide_dot = clip_right is not None and (st_x >= limit_r - sp(8))
            if rsig.get("status_xy") != (st_x, mid_y, hide_dot, avail_st_w):
                rsig["status_xy"] = (st_x, mid_y, hide_dot, avail_st_w)
                canvas.coords(rw["status_dot"], st_x, mid_y)
                canvas.coords(rw["status_txt"], st_x + dot_gap, mid_y)
                canvas.itemconfigure(rw["status_dot"], state="hidden" if hide_dot else "normal")
            if rsig.get("status_val") != (info["status_clean"], st_color, avail_st_w, hide_dot):
                rsig["status_val"] = (info["status_clean"], st_color, avail_st_w, hide_dot)
                canvas.itemconfigure(rw["status_dot"], fill=st_color)
                if hide_dot or avail_st_w < 16:
                    canvas.itemconfigure(rw["status_txt"], state="hidden")
                else:
                    disp_st = self._fit_text_with_ellipsis(info["status_clean"], avail_st_w, (FONT_DISPLAY, 9))
                    canvas.itemconfigure(rw["status_txt"], state="normal", text=disp_st, fill=st_color)
        else:
            canvas.itemconfigure(rw["status_dot"], state="hidden")
            canvas.itemconfigure(rw["status_txt"], state="hidden")

        # 4. Col 2: SIZE (Right-aligned)
        if "size" in col_x and not hide_mid:
            size_col_x = ox + col_x["size"]
            size_right_x = size_col_x + int(col_widths["size"]) - sp(12)
            size_hide = clip_right is not None and (size_right_x > limit_r - sp(4) or size_col_x >= limit_r - sp(20))
            if rsig.get("size_xy") != (size_right_x, mid_y, size_hide):
                rsig["size_xy"] = (size_right_x, mid_y, size_hide)
                canvas.coords(rw["size_txt"], size_right_x, mid_y)
                canvas.itemconfigure(rw["size_txt"], state="hidden" if size_hide else "normal")
            if rsig.get("size_val") != info["size_str"]:
                rsig["size_val"] = info["size_str"]
                canvas.itemconfigure(rw["size_txt"], text=info["size_str"], fill=THEME["text_secondary"])
        else:
            canvas.itemconfigure(rw["size_txt"], state="hidden")

        # 5. Col 3: SPEED (Speed + ETA when Downloading, Retry pill on Failed, "—" otherwise)
        if "speed" in col_x and not hide_mid:
            sp_col_x = ox + col_x["speed"]
            sp_col_w = int(col_widths["speed"])
            sp_right_x = sp_col_x + sp_col_w - sp(14)
            sp_hide = clip_right is not None and (sp_col_x >= limit_r - sp(20) or sp_right_x > limit_r - 2)
            if sp_hide:
                rsig["speed_cell_key"] = None
                canvas.itemconfigure(rw["speed_txt"], state="hidden")
                canvas.itemconfigure(rw["eta_txt"], state="hidden")
                canvas.itemconfigure(rw["retry_bg"], state="hidden")
                canvas.itemconfigure(rw["retry_txt"], state="hidden", text="")
                if is_live_vp:
                    self._retry_bounds.pop(item_id, None)
            elif kind == "failed":
                canvas.itemconfigure(rw["speed_txt"], state="hidden")
                canvas.itemconfigure(rw["eta_txt"], state="hidden")
                retry_lbl = tr("btn_retry")
                lbl_w = self._measure_text_raw(retry_lbl, (FONT_DISPLAY, 8, "bold"))
                btn_w = max(sp(54), min(sp_col_w - sp(18), lbl_w + sp(24)))
                btn_h = sp(26)
                bx2 = sp_right_x
                bx1 = bx2 - btn_w
                by1 = mid_y - (btn_h // 2)
                by2 = mid_y + (btn_h // 2)
                if is_live_vp:
                    self._retry_bounds[item_id] = (bx1, by1, bx2, by2)
                retry_hovered = is_live_vp and (self._hover_retry_id == item_id)
                sc_key = ("failed", bx1, by1, bx2, by2, retry_lbl, retry_hovered)
                if rsig.get("speed_cell_key") != sc_key:
                    rsig["speed_cell_key"] = sc_key
                    canvas.coords(rw["retry_bg"], *round_rectangle_points(bx1, by1, bx2, by2, sp(12)))
                    canvas.itemconfigure(
                        rw["retry_bg"],
                        state="normal",
                        fill="#1f2839" if retry_hovered else "#161d2b",
                        outline="#49576f" if retry_hovered else "#354054",
                    )
                    canvas.coords(rw["retry_txt"], (bx1 + bx2) // 2, mid_y)
                    canvas.itemconfigure(rw["retry_txt"], state="normal", text=retry_lbl, fill=THEME["text_primary"])
            elif kind == "downloading":
                if is_live_vp:
                    self._retry_bounds.pop(item_id, None)
                canvas.itemconfigure(rw["retry_bg"], state="hidden")
                canvas.itemconfigure(rw["retry_txt"], state="hidden", text="")
                eta_s = info["eta_text"]
                top_y = y + sp(21) if eta_s else mid_y
                eta_y = y + sp(39)
                sp_text = info["speed_str"] if info["speed_str"] and info["speed_str"] != "--" else "0 B/s"
                sc_key = ("downloading", sp_right_x, top_y, eta_y, sp_text, eta_s)
                if rsig.get("speed_cell_key") != sc_key:
                    rsig["speed_cell_key"] = sc_key
                    canvas.coords(rw["speed_txt"], sp_right_x, top_y)
                    canvas.itemconfigure(
                        rw["speed_txt"], state="normal", text=sp_text,
                        fill=THEME["text_primary"], font=(FONT_DISPLAY, 9, "bold"),
                    )
                    if eta_s:
                        canvas.coords(rw["eta_txt"], sp_right_x, eta_y)
                        canvas.itemconfigure(rw["eta_txt"], state="normal", text=eta_s, fill=THEME["text_muted"])
                    else:
                        canvas.itemconfigure(rw["eta_txt"], state="hidden")
            else:
                if is_live_vp:
                    self._retry_bounds.pop(item_id, None)
                canvas.itemconfigure(rw["retry_bg"], state="hidden")
                canvas.itemconfigure(rw["retry_txt"], state="hidden", text="")
                canvas.itemconfigure(rw["eta_txt"], state="hidden")
                sc_key = ("dash", sp_right_x, mid_y)
                if rsig.get("speed_cell_key") != sc_key:
                    rsig["speed_cell_key"] = sc_key
                    canvas.coords(rw["speed_txt"], sp_right_x, mid_y)
                    canvas.itemconfigure(
                        rw["speed_txt"], state="normal", text="\u2014",
                        fill=THEME["text_muted"], font=(FONT_DISPLAY, 9),
                    )
        else:
            rsig["speed_cell_key"] = None
            canvas.itemconfigure(rw["speed_txt"], state="hidden")
            canvas.itemconfigure(rw["eta_txt"], state="hidden")
            canvas.itemconfigure(rw["retry_bg"], state="hidden")
            canvas.itemconfigure(rw["retry_txt"], state="hidden")

        return rw, rsig

    def paint_overlay_table(
        self,
        canvas: tk.Canvas,
        ov_state: dict[str, Any],
        *,
        ox: int,
        oy: int,
        iw: int,
        ih: int,
        tags: str = "ov_tbl_fg",
    ):
        """Render table header + visible rows/empty-state + scroll fade into the resize overlay canvas
        using the exact same GlassTableView cell/header renderers and live data."""
        hdr_h = self.HEADER_HEIGHT
        sb_w = int(getattr(self.scrollbar, "bar_width", 8) or 8)
        vw = max(40, iw - sb_w)
        vp_y = oy + hdr_h
        vp_h = max(20, ih - hdr_h)
        vp_right = ox + vw

        col_widths = self.compute_column_widths(vw)
        hdr_items = ov_state.setdefault("hdr_items", {})
        self._paint_header_items(
            canvas,
            hdr_items,
            ox=ox,
            oy=oy,
            hw=iw,
            col_widths=col_widths,
            tags=tags,
            clip_right=vp_right,
        )

        empty_items = ov_state.setdefault("empty_items", [])
        row_pool: dict[str, dict[str, Any]] = ov_state.setdefault("row_pool", {})
        row_sigs: dict[str, dict[str, Any]] = ov_state.setdefault("row_sigs", {})

        if not self._items:
            for rw_old in list(row_pool.values()):
                for cid in rw_old["all"]:
                    canvas.itemconfigure(cid, state="hidden")
            sf_id = ov_state.get("scroll_fade")
            if sf_id is not None:
                canvas.itemconfigure(sf_id, state="hidden")
            for cid in empty_items:
                canvas.delete(cid)
            empty_items.clear()
            empty_items.extend(self._paint_empty_items(canvas, ox=ox, oy=vp_y, vw=vw, vh=vp_h, tags=tags, for_overlay=True))
        else:
            if empty_items:
                for cid in empty_items:
                    canvas.delete(cid)
                empty_items.clear()

            col_x: dict[str, int] = {}
            cur_x = 0
            for k in self.columns_keys:
                col_x[k] = cur_x
                cur_x += col_widths[k]

            rh = self.row_height
            total_rows = len(self._items)
            start_idx = max(0, self._scroll_offset_y // rh)
            end_idx = min(total_rows, (self._scroll_offset_y + vp_h) // rh + 1)
            visible_set = set(self._items[start_idx:end_idx])

            for old_iid, old_rw in list(row_pool.items()):
                if old_iid not in visible_set:
                    if old_iid not in self._data:
                        for cid in old_rw["all"]:
                            canvas.delete(cid)
                        row_pool.pop(old_iid, None)
                        row_sigs.pop(old_iid, None)
                    elif row_sigs.get(old_iid, {}).get("ov_vis") is not False:
                        row_sigs.setdefault(old_iid, {})["ov_vis"] = False
                        for cid in old_rw["all"]:
                            canvas.itemconfigure(cid, state="hidden")

            for idx in range(start_idx, end_idx):
                iid = self._items[idx]
                ry = vp_y + (idx * rh) - self._scroll_offset_y
                if ry >= vp_y + vp_h or ry + rh <= vp_y:
                    if iid in row_pool and row_sigs.get(iid, {}).get("ov_vis") is not False:
                        row_sigs.setdefault(iid, {})["ov_vis"] = False
                        for cid in row_pool[iid]["all"]:
                            canvas.itemconfigure(cid, state="hidden")
                    continue
                rw = row_pool.get(iid)
                rsig = row_sigs.get(iid, {})
                if rsig.get("ov_vis") is False:
                    rsig.clear()
                rsig["ov_vis"] = True
                next_sel = (idx + 1 < total_rows) and (self._items[idx + 1] in self._selected_ids)
                is_last = idx == (total_rows - 1)
                rw, rsig = self._paint_row_items(
                    canvas,
                    rw,
                    rsig,
                    item_id=iid,
                    ox=ox,
                    y=ry,
                    vw=vw,
                    col_widths=col_widths,
                    col_x=col_x,
                    resizing=True,
                    tags=tags,
                    clip_right=vp_right,
                    clip_bottom=vp_y + vp_h,
                    hide_bottom_sep=(next_sel or is_last),
                )
                row_pool[iid] = rw
                row_sigs[iid] = rsig

            # Bottom scroll fade mirror
            has_more_below = (total_rows * rh) > (self._scroll_offset_y + vp_h)
            fade_h = 24
            sf_id = ov_state.get("scroll_fade")
            if has_more_below and vw >= 24 and vp_h >= fade_h + 12:
                f_ph = self._get_scroll_fade_photo(vw, fade_h)
                if f_ph is not None:
                    fy = vp_y + vp_h - fade_h
                    if sf_id is None:
                        ov_state["scroll_fade"] = canvas.create_image(
                            ox, fy, image=f_ph, anchor=tk.NW, tags=tags,
                        )
                    else:
                        canvas.coords(sf_id, ox, fy)
                        canvas.itemconfigure(sf_id, image=f_ph, state="normal")
            elif sf_id is not None:
                canvas.itemconfigure(sf_id, state="hidden")

        # Mirror GlassThinScrollbar thumb when content overflows viewport
        total_h = len(self._items) * self.row_height
        sb_id = ov_state.get("sb_thumb")
        if total_h > vp_h and vp_h >= 20 and len(self._items) > 0:
            first = self._scroll_offset_y / float(total_h)
            last = min(1.0, (self._scroll_offset_y + vp_h) / float(total_h))
            sb_top = vp_y + int(first * vp_h)
            sb_bot = min(vp_y + vp_h, max(sb_top + 20, vp_y + int(last * vp_h)))
            pts = round_rectangle_points(ox + vw + 1, sb_top, ox + iw - 1, sb_bot, min(sb_w // 2, 4))
            if sb_id is None:
                ov_state["sb_thumb"] = canvas.create_polygon(
                    pts, fill=self.scrollbar.active_color, outline="", smooth=True, tags=tags
                )
            else:
                canvas.coords(sb_id, *pts)
                canvas.itemconfigure(sb_id, state="normal", fill=self.scrollbar.active_color)
        elif sb_id is not None:
            canvas.itemconfigure(sb_id, state="hidden")

    def _render_empty_state(self, vw: int, vh: int):
        self._paint_empty_items(self.viewport, ox=0, oy=0, vw=vw, vh=vh, tags="empty_state", for_overlay=False)

    def _paint_empty_items(
        self,
        canvas: tk.Canvas,
        *,
        ox: int,
        oy: int,
        vw: int,
        vh: int,
        tags: Any,
        for_overlay: bool = False,
    ) -> list[int]:
        """Single source of truth for table empty state card rendering."""
        s = getattr(self, "_scale", 1.0)
        sp = lambda v: scale_dim(v, s)
        rad_lg = sp(RADIUS_LG)
        cx = ox + (vw // 2)
        cy = oy + (vh // 2) - (sp(10) if vh >= sp(230) else 0)
        card_w = min(sp(420), max(sp(280), vw - sp(60)))
        card_h = sp(176)
        x1 = cx - (card_w // 2)
        y1 = cy - (card_h // 2)
        x2 = x1 + card_w
        y2 = y1 + card_h
        created: list[int] = []

        drew_glass_card = False
        if vw >= 60 and vh >= 60:
            try:
                engine = AmbientMeshEngine.get_shared()
                resizing = for_overlay or getattr(self, "_resizing", False)
                if resizing and self._empty_card_pil is not None:
                    self._empty_card_photo = engine.create_9slice_panel_photo(
                        self._empty_card_pil, card_w, card_h, rad_lg, master=canvas
                    )
                    self._empty_card_key = None
                else:
                    vx, vy, _, _ = get_widget_root_coords(canvas)
                    qrx = ((vx + x1 - ox) // 16) * 16
                    qry = ((vy + y1 - oy) // 16) * 16
                    key = (card_w, card_h, qrx, qry, is_opaque_mode())
                    if key != self._empty_card_key or self._empty_card_photo is None:
                        from PIL import ImageTk
                        pil_im = engine.create_glass_panel_pil(
                            w=card_w,
                            h=card_h,
                            r=rad_lg,
                            root_x=qrx,
                            root_y=qry,
                            tint_rgba=GLASS_FILL_RGBA,
                            border_rgba=GLASS_BORDER_RGBA,
                            specular=True,
                            caustic=False,
                        )
                        self._empty_card_pil = pil_im
                        self._empty_card_photo = ImageTk.PhotoImage(pil_im, master=canvas)
                        self._empty_card_key = key
                if self._empty_card_photo is not None:
                    created.append(canvas.create_image(x1, y1, image=self._empty_card_photo, anchor=tk.NW, tags=tags))
                    drew_glass_card = True
            except Exception:
                drew_glass_card = False

        if not drew_glass_card:
            created.append(
                draw_liquid_glass_panel(
                    canvas,
                    x1, y1, x2, y2,
                    r=rad_lg,
                    fill=THEME["tree_bg"],
                    border=THEME["glass_border"],
                    rim_highlight=THEME["glass_rim"],
                    refraction=THEME["glass_refraction"],
                    shadow=True,
                    tags=tags,
                )
            )

        created.append(canvas.create_text(cx, cy - sp(44), text="📥", font=(FONT_DISPLAY, 24), fill=THEME["accent_glow"], anchor=tk.CENTER, tags=tags))
        created.append(canvas.create_text(cx, cy - sp(10), text=tr("empty_title"), font=(FONT_DISPLAY, 11, "bold"), fill=THEME["text_primary"], anchor=tk.CENTER, tags=tags))
        created.append(canvas.create_text(cx, cy + sp(15), text=tr("empty_desc"), font=(FONT_DISPLAY, 8), fill=THEME["text_tertiary"], anchor=tk.CENTER, width=card_w - sp(48), justify=tk.CENTER, tags=tags))

        btn_w = sp(180)
        btn_h = sp(30)
        bx1 = cx - (btn_w // 2)
        by1 = cy + sp(42)
        bx2 = bx1 + btn_w
        by2 = by1 + btn_h
        if not for_overlay:
            self._empty_btn_bounds = (bx1, by1, bx2, by2)
        btn_tags = tags if for_overlay else ("empty_state", "empty_btn")
        created.append(draw_round_rectangle(canvas, bx1, by1, bx2, by2, r=sp(15), fill=THEME["accent_primary"], outline=THEME["accent_glow"], tags=btn_tags))
        created.append(canvas.create_text(cx, by1 + (btn_h // 2), text=tr("empty_btn"), font=(FONT_DISPLAY, 8, "bold"), fill=THEME["accent_fg"], anchor=tk.CENTER, tags=btn_tags))

        # Subtle, unobtrusive one-line browser extension note + clickable docs link below card
        note_y = y2 + sp(18)
        if note_y + sp(10) <= oy + vh:
            prefix_txt = tr("empty_ext_note")
            link_txt = tr("empty_ext_link")
            note_font = (FONT_FAMILY, 8)
            link_font = (FONT_FAMILY, 8, "underline")
            try:
                f_note = self._font_obj_cache.get(note_font)
                if f_note is None:
                    f_note = tkfont.Font(root=canvas, font=note_font)
                    self._font_obj_cache[note_font] = f_note
                f_link = self._font_obj_cache.get(link_font)
                if f_link is None:
                    f_link = tkfont.Font(root=canvas, font=link_font)
                    self._font_obj_cache[link_font] = f_link
                pw = f_note.measure(prefix_txt)
                lw = f_link.measure(link_txt)
            except Exception:
                pw = len(prefix_txt) * sp(5)
                lw = len(link_txt) * sp(5)
            total_w = pw + lw
            start_x = cx - (total_w // 2)
            link_x = start_x + pw
            note_tags = tags if for_overlay else ("empty_state", "empty_ext_note")
            link_tags = tags if for_overlay else ("empty_state", "empty_ext_link")
            created.append(
                canvas.create_text(
                    start_x,
                    note_y,
                    text=prefix_txt,
                    font=note_font,
                    fill=THEME["text_muted"],
                    anchor=tk.W,
                    tags=note_tags,
                )
            )
            created.append(
                canvas.create_text(
                    link_x,
                    note_y,
                    text=link_txt,
                    font=link_font,
                    fill=THEME["accent_primary"],
                    anchor=tk.W,
                    tags=link_tags,
                )
            )
            if not for_overlay:
                self._empty_ext_link_bounds = (link_x - sp(2), note_y - sp(9), link_x + lw + sp(2), note_y + sp(9))
        elif not for_overlay:
            self._empty_ext_link_bounds = None
        return created

    # =========================================================================
    # 1200ms LINEAR SHIMMER LOOP (VISIBLE DOWNLOADING ROWS ONLY)
    # =========================================================================

    def _update_shimmer_only(self) -> bool:
        """Ultra-lightweight shimmer update modifying ONLY visible Downloading prog_shim coords."""
        if not self._items:
            return False
        vh = self.viewport.winfo_height()
        vw = self.viewport.winfo_width()
        if vh < 10 or vw < 10:
            return False
        start_idx = max(0, self._scroll_offset_y // self.row_height)
        end_idx = min(len(self._items), (self._scroll_offset_y + vh) // self.row_height + 1)
        visible_dl = [
            iid for iid in self._items[start_idx:end_idx]
            if any(str(t).lower() == "downloading" for t in self._data.get(iid, {}).get("tags", ()))
        ]
        if not visible_dl:
            return False

        self._shimmer_phase = (time.monotonic() % 1.2) / 1.2
        shim_w = 18
        for iid in visible_dl:
            rw = self._row_widgets.get(iid)
            rsig = self._row_sigs.get(iid)
            if not rw or not rsig:
                continue
            fbounds = rsig.get("fill_bounds")
            if not fbounds:
                continue
            bx, by, fill_w, bar_h = fbounds
            if fill_w <= 8:
                continue
            shim_x = bx + int(self._shimmer_phase * (fill_w + shim_w)) - shim_w
            cx1 = max(bx + 1, shim_x)
            cx2 = min(bx + fill_w - 1, shim_x + shim_w)
            shim_coords = (cx1, by + 1, cx2, by + bar_h - 1) if cx2 > cx1 else None
            if rsig.get("shim_key") != shim_coords:
                rsig["shim_key"] = shim_coords
                if shim_coords is not None:
                    self.viewport.coords(rw["prog_shim"], *shim_coords)
                    if not rsig.get("shim_vis"):
                        self.viewport.itemconfigure(rw["prog_shim"], state="normal")
                        rsig["shim_vis"] = True
                else:
                    if rsig.get("shim_vis", True):
                        self.viewport.itemconfigure(rw["prog_shim"], state="hidden")
                        rsig["shim_vis"] = False
        return True

    def _schedule_shimmer(self):
        if is_reduced_motion() or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        if self._shimmer_timer_id is not None:
            return

        from jpd_gui.dialog_widgets import is_window_effectively_visible
        occ_state = [0, True]  # [tick_counter, last_visible]

        def _step():
            self._shimmer_timer_id = None
            if not self.winfo_exists():
                return
            if is_reduced_motion():
                self._clear_all_shimmers()
                # Stop polling completely while Reduced Motion is enabled; woken on toggle in Settings
                return
            if getattr(self, "_resizing", False) or getattr(self, "_sliding", False) or getattr(self, "_shimmer_paused", False):
                return
            try:
                top_w = self.winfo_toplevel()
                if not top_w.winfo_viewable():
                    self._shimmer_paused = True
                    return
                if (occ_state[0] % 5) == 0:
                    occ_state[1] = is_window_effectively_visible(top_w)
                occ_state[0] += 1
                if not occ_state[1]:
                    occ_state[0] = 0
                    self._shimmer_timer_id = self.after(500, _step)
                    return
            except Exception:
                pass

            if self._update_shimmer_only():
                # Active linear 1200ms sweep (~10 FPS) on visible Downloading rows
                self._shimmer_timer_id = self.after(100, _step)
            else:
                # Idle (0 visible Downloading rows): stop timer completely instead of 1 Hz background polling.
                # Woken immediately when a Downloading row is inserted or updated.
                self._shimmer_timer_id = None

        self._shimmer_timer_id = self.after(100, _step)

    def _clear_all_shimmers(self):
        for iid, rw in self._row_widgets.items():
            rsig = self._row_sigs.get(iid)
            if rsig and (rsig.get("shim_key") is not None or rsig.get("shim_vis")):
                rsig["shim_key"] = None
                rsig["shim_vis"] = False
                try:
                    self.viewport.itemconfigure(rw["prog_shim"], state="hidden")
                except Exception:
                    pass

    # =========================================================================
    # HELPERS: STATUS STYLES, PROGRESS PARSING, TEXT TRUNCATION
    # =========================================================================

    def _get_status_style(self, status: str, tags: tuple) -> tuple[str, str]:
        st = status.lower()
        t_low = tuple(str(t).lower() for t in tags)
        if "completed" in t_low or "selesai" in st or "completed" in st:
            return "●", THEME["success"]
        elif "downloading" in t_low or "mengunduh" in st or "downloading" in st:
            return "●", THEME["status_downloading"]
        elif "paused" in t_low or "dijeda" in st or "paused" in st:
            return "●", THEME["status_paused"]
        elif "failed" in t_low or "cancelled" in t_low or "error" in t_low or "gagal" in st or "failed" in st:
            return "●", THEME["status_failed"]
        return "●", THEME["status_queued"]

    def _parse_progress(self, prog_str: str) -> tuple[float, str]:
        if not prog_str:
            return 0.0, "0.0%"
        m = _PCT_RE.search(prog_str)
        if m:
            val = float(m.group(1))
            return min(1.0, max(0.0, val / 100.0)), f"{val:.1f}%"
        return 0.0, prog_str

    def _fit_text_with_ellipsis(self, text: str, max_w: int, font_spec: tuple) -> str:
        if not text or max_w <= 20:
            return text
        if len(self._fit_text_cache) > 2000:
            self._fit_text_cache.clear()
        if len(self._full_text_widths) > 2000:
            self._full_text_widths.clear()
        ckey = (text, max_w, font_spec)
        cached = self._fit_text_cache.get(ckey)
        if cached is not None:
            return cached
        try:
            f = self._get_cached_font(font_spec)
            wkey = (text, font_spec)
            full_w = self._full_text_widths.get(wkey)
            if full_w is None:
                full_w = f.measure(text)
                self._full_text_widths[wkey] = full_w
            if full_w <= max_w:
                res = text
            else:
                ellipsis = "..."
                ell_w = self._full_text_widths.get((ellipsis, font_spec))
                if ell_w is None:
                    ell_w = f.measure(ellipsis)
                    self._full_text_widths[(ellipsis, font_spec)] = ell_w
                sub_w = max_w - ell_w
                lo, hi = 0, len(text)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if f.measure(text[:mid]) <= sub_w:
                        lo = mid
                    else:
                        hi = mid - 1
                res = text[:lo] + ellipsis if lo > 0 else text[:3] + ellipsis
            self._fit_text_cache[ckey] = res
            return res
        except Exception:
            return text[:30] + "..." if len(text) > 30 else text

    # =========================================================================
    # TTK.TREEVIEW DROP-IN COMPATIBILITY API
    # =========================================================================

    def insert(self, parent: str, index: Any, iid: Optional[str] = None, **kwargs) -> str:
        row_id = str(iid) if iid is not None else f"row_{len(self._items)}_{time.time()}"
        values = list(kwargs.get("values", ()))
        tags = tuple(kwargs.get("tags", ()))
        meta = dict(kwargs.get("meta") or {})

        if row_id in self._data:
            self._data[row_id]["values"] = values
            self._data[row_id]["tags"] = tags
            if "meta" in kwargs:
                self._data[row_id]["meta"] = meta
        else:
            self._data[row_id] = {"values": values, "tags": tags, "meta": meta}
            if index == "end" or index >= len(self._items):
                self._items.append(row_id)
            else:
                self._items.insert(int(index), row_id)

        self._update_scroll_bounds()
        if any(str(t).lower() == "downloading" for t in tags):
            self._schedule_shimmer()
        self._schedule_coalesced_render()
        return row_id

    def delete(self, *items):
        for item in items:
            iid = str(item)
            if iid in self._items:
                self._items.remove(iid)
            if iid in self._data:
                del self._data[iid]
            if iid in self._selected_ids:
                self._selected_ids.remove(iid)
            self._clear_row_widget(iid)
        self._update_scroll_bounds()
        self._render_viewport()

    def exists(self, iid: str) -> bool:
        return str(iid) in self._data

    def get_children(self, parent: str = "") -> tuple[str, ...]:
        return tuple(self._items)

    def item(self, iid: str, option: Optional[str] = None, **kwargs) -> Any:
        row_id = str(iid)
        if row_id not in self._data:
            return {}
        if "values" in kwargs:
            self._data[row_id]["values"] = list(kwargs["values"])
        if "tags" in kwargs:
            self._data[row_id]["tags"] = tuple(kwargs["tags"])
        if "meta" in kwargs:
            self._data[row_id]["meta"] = dict(kwargs["meta"] or {})
        if kwargs:
            self._schedule_coalesced_render()
            if "tags" in kwargs and any(str(t).lower() == "downloading" for t in self._data[row_id]["tags"]):
                self._schedule_shimmer()

        rec = self._data[row_id]
        if option == "values":
            return rec.get("values", [])
        elif option == "tags":
            return rec.get("tags", ())
        elif option == "meta":
            return rec.get("meta", {})
        return rec

    def selection(self) -> tuple[str, ...]:
        return tuple(iid for iid in self._items if iid in self._selected_ids)

    def selection_set(self, *items):
        if len(items) == 1 and isinstance(items[0], (list, tuple, set)):
            flat_items = items[0]
        else:
            flat_items = items
        self._selected_ids = {str(item) for item in flat_items if str(item) in self._data}
        if self._selected_ids:
            self._anchor_id = list(self._selected_ids)[-1]
        self._schedule_coalesced_render()
        self._trigger_custom_binding("<<TreeviewSelect>>", None)

    def selection_add(self, *items):
        if len(items) == 1 and isinstance(items[0], (list, tuple, set)):
            flat_items = items[0]
        else:
            flat_items = items
        for item in flat_items:
            iid = str(item)
            if iid in self._data:
                self._selected_ids.add(iid)
        self._schedule_coalesced_render()
        self._trigger_custom_binding("<<TreeviewSelect>>", None)

    def selection_remove(self, *items):
        if len(items) == 1 and isinstance(items[0], (list, tuple, set)):
            flat_items = items[0]
        else:
            flat_items = items
        for item in flat_items:
            self._selected_ids.discard(str(item))
        self._schedule_coalesced_render()
        self._trigger_custom_binding("<<TreeviewSelect>>", None)

    def selection_clear(self, **kwargs):
        self._selected_ids.clear()
        self._anchor_id = None
        self._schedule_coalesced_render()
        self._trigger_custom_binding("<<TreeviewSelect>>", None)

    def identify_row(self, y: int) -> Optional[str]:
        return self._get_row_at_y(y)

    def heading(self, column: str, option: Optional[str] = None, **kwargs) -> Any:
        if column not in self._col_config:
            return ""
        if option == "text":
            return self._col_config[column].get("title", "")
        if "text" in kwargs:
            self._col_config[column]["title"] = kwargs["text"]
        if "command" in kwargs:
            self._col_config[column]["command"] = kwargs["command"]
        if option is None and not kwargs:
            return self._col_config[column]
        self._redraw_header()
        return self._col_config[column].get("title", "")

    def column(self, column: str, option: Optional[str] = None, **kwargs) -> Any:
        if column not in self._col_config:
            return ""
        if option == "width":
            return self._col_config[column].get("width", 100)
        if "width" in kwargs:
            self._col_config[column]["width"] = kwargs["width"]
            self._col_config[column]["base_width"] = kwargs["width"]
        if "minwidth" in kwargs:
            self._col_config[column]["minwidth"] = kwargs["minwidth"]
        if "anchor" in kwargs:
            self._col_config[column]["anchor"] = kwargs["anchor"]
        if option is None and not kwargs:
            return self._col_config[column]
        self._redraw_header()
        self._render_viewport()
        return self._col_config[column].get("width", 100)

    def tag_configure(self, tag: str, **kwargs):
        pass

    def move(self, item: str, parent: str, index: int):
        iid = str(item)
        if iid in self._items:
            self._items.remove(iid)
            self._items.insert(min(len(self._items), max(0, int(index))), iid)
            self._render_viewport()

    def yview(self, *args):
        pass

    def bind(self, sequence=None, func=None, add=None, *args, **kwargs):
        if sequence and str(sequence).startswith(("<Double-1>", "<Button-3>", "<<TreeviewSelect>>", "<Delete>", "<space>")):
            if sequence not in self._custom_bindings:
                self._custom_bindings[str(sequence)] = []
            if func:
                self._custom_bindings[str(sequence)].append(func)
        return super().bind(sequence, func, add=add)

    def _trigger_custom_binding(self, sequence: str, event):
        callbacks = self._custom_bindings.get(sequence, [])
        for cb in callbacks:
            try:
                cb(event)
            except Exception as e:
                print(f"Error in {sequence} callback:", e)

    def refresh_language(self):
        """Re-translates table column headings, cached empty state, and visible row controls."""
        col_keys = {
            "name": "col_name",
            "status": "col_status",
            "size": "col_size",
            "speed": "col_speed",
        }
        for col, tr_key in col_keys.items():
            if col in self._col_config:
                self._col_config[col]["title"] = tr(tr_key)
        self._empty_card_key = None
        for rsig in self._row_sigs.values():
            if isinstance(rsig, dict):
                rsig.pop("speed_cell_key", None)
                rsig.pop("pct_val", None)
        self._redraw_header()
        self._render_viewport()
