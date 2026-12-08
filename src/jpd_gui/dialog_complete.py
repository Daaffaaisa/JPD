"""DownloadCompleteDialog: Liquid Glass completion summary modal dialog."""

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
    get_dpi_scale,
    resolve_own_process_foreground as _is_own_process_foreground,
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
from jpd_gui.dialog_consent import BrowserConflictConfirmDialog, ClipboardConsentDialog



class DownloadCompleteDialog:
    """Liquid Glass completion modal with smart foreground activation, 500ms input guard,
    sequential '1 of N' queue, missing-file handling, and persistent 'Don't show again'.
    """

    def __init__(
        self,
        parent: tk.Tk,
        title: str,
        output_path: str,
        total_bytes: int = 0,
        task_id: Optional[str] = None,
        items: Optional[list[dict[str, Any]]] = None,
        on_close: Optional[Callable[[], None]] = None,
        input_guard_sec: float = 0.50,
    ):
        self.parent = parent
        self._items: list[dict[str, Any]] = (
            [dict(x) for x in items]
            if items
            else [{"task_id": task_id, "title": title, "output_path": output_path, "total_bytes": total_bytes}]
        )
        self._cur_idx: int = 0
        self.on_close = on_close
        self._input_guard_sec = max(0.0, float(input_guard_sec))
        self._shown_monotonic: float = time.monotonic()
        self._closing: bool = False
        self._timers: Optional[ModalAfterTracker] = None
        self._tk_icon: Optional[Any] = None
        self._check_photo: Optional[Any] = None

        self._sync_current_attrs()
        self._build_ui()

    def _sync_current_attrs(self):
        cur = self._items[self._cur_idx]
        self.task_id = cur.get("task_id")
        self.title = str(cur.get("title") or os.path.basename(str(cur.get("output_path") or "")) or "download")
        self.output_path = str(cur.get("output_path") or "")
        self.folder_display = _folder_display_path(self.output_path) or (
            _folder_display_path(_nearest_existing_folder(self.output_path) or "")
        ) or self.output_path
        self.total_bytes = int(cur.get("total_bytes") or 0)

    def _is_input_guarded(self) -> bool:
        return (time.monotonic() - self._shown_monotonic) < self._input_guard_sec

    def _build_ui(self):
        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        card_bg = self._pal["card"]
        footer_bg = self._pal["footer"]
        fg = THEME["text_primary"]
        fg_sec = THEME["text_secondary"]
        fg_muted = THEME["text_muted"]

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self.top.configure(bg=bg)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=fg)
        self._timers = ModalAfterTracker(self.top)
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self._title_font = dialog_font(18, weight="bold", display=True, scale=s)
        self._subtitle_font = dialog_font(13, scale=s)
        self._name_font = dialog_font(14, weight="bold", display=True, scale=s)
        self._size_font = dialog_font(12, scale=s)
        self._folder_font = dialog_font(12, mono=True, scale=s)

        win_w = scale_px(500, scale=s)
        win_h = scale_px(250, scale=s)
        min_h = scale_px(236, scale=s)

        self.top.title(tr("complete_title"))
        self.top.geometry(f"{win_w}x{win_h}")
        self.top.minsize(win_w, min_h)
        self.top.resizable(True, False)
        # Standalone minimizable completion window (non-transient so native Minimize works cleanly)
        self.top.protocol("WM_DELETE_WINDOW", self.close)

        self._root_panel = tk.Frame(self.top, bg=bg, bd=0, highlightthickness=0)
        self._root_panel.pack(fill=tk.BOTH, expand=True)
        self._root_panel.columnconfigure(0, weight=1)
        self._root_panel.rowconfigure(0, weight=1)

        self._body_scroller = ScrollableModalBody(self._root_panel, bg=bg, scale=s)
        self._body_scroller.grid(row=0, column=0, sticky=tk.NSEW)
        c_body = self._body_scroller.body
        c_body.columnconfigure(0, weight=1)

        pad_x = scale_px(22, scale=s)

        # 1. Hero Header: 44px Emerald Check Badge + Title/Subtitle + Optional Queue Pill
        hdr = tk.Frame(c_body, bg=bg)
        hdr.grid(row=0, column=0, sticky=tk.EW, padx=pad_x, pady=(scale_px(18, scale=s), scale_px(16, scale=s)))
        hdr.columnconfigure(1, weight=1)

        badge_sz = scale_px(44, scale=s)
        self._chk_canvas = tk.Canvas(hdr, width=badge_sz, height=badge_sz, bg=bg, highlightthickness=0, bd=0)
        self._chk_canvas.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(14, scale=s)), sticky=tk.W)
        self._draw_check_badge(badge_sz)

        self.lbl_header = tk.Label(
            hdr,
            text=tr("complete_header"),
            bg=bg,
            fg=fg,
            font=self._title_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_header.grid(row=0, column=1, sticky=tk.SW)

        self.lbl_subtitle = tk.Label(
            hdr,
            text=tr("complete_subtitle"),
            bg=bg,
            fg=fg_muted,
            font=self._subtitle_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self.lbl_subtitle.grid(row=1, column=1, sticky=tk.NW, pady=(scale_px(1, scale=s), 0))

        self._queue_badge = GlassPillBadge(
            hdr,
            text=tr("complete_queue_badge", current=1, total=max(1, len(self._items))),
            icon_name=None,
            parent_bg=bg,
        )
        if len(self._items) > 1:
            self._queue_badge.grid(row=0, column=2, rowspan=2, sticky=tk.NE, padx=(scale_px(10, scale=s), 0))

        # 2. Frosted File Summary Card (uniform 14px dark inset + folder-only monospace path)
        self.info_frame = GlassCardBox(
            c_body,
            padx=14,
            pady=12,
            radius=14,
            parent_bg=bg,
        )
        self.info_frame.grid(row=1, column=0, sticky=tk.EW, padx=pad_x, pady=(0, scale_px(18, scale=s)))
        card_body = self.info_frame.body
        card_body.columnconfigure(1, weight=1)

        self.icon_label = tk.Label(card_body, bg=card_bg, bd=0, padx=0, pady=0)
        self.icon_label.grid(row=0, column=0, rowspan=2, padx=(0, scale_px(12, scale=s)), sticky=tk.NW, pady=(scale_px(1, scale=s), 0))

        self._meta_wrap = tk.Frame(card_body, bg=card_bg)
        self._meta_wrap.grid(row=0, column=1, rowspan=2, sticky=tk.EW)
        self._meta_wrap.columnconfigure(0, weight=1)

        self.lbl_name = tk.Label(self._meta_wrap, text=self.title, bg=card_bg, fg=fg, font=self._name_font, anchor=tk.W, padx=0, pady=0, bd=0)
        self.lbl_name.pack(fill=tk.X)
        self._name_tip = Tooltip(self.lbl_name, self.title)

        self.lbl_size = tk.Label(self._meta_wrap, text=format_size_id(self.total_bytes), bg=card_bg, fg=fg_sec, font=self._size_font, anchor=tk.W, padx=0, pady=0, bd=0)
        self.lbl_size.pack(fill=tk.X, pady=(scale_px(2, scale=s), 0))

        self.lbl_path = tk.Label(self._meta_wrap, text=self.folder_display, bg=card_bg, fg=fg_muted, font=self._folder_font, anchor=tk.W, padx=0, pady=0, bd=0)
        self.lbl_path.pack(fill=tk.X, pady=(scale_px(2, scale=s), 0))
        self._path_tip = Tooltip(self.lbl_path, self.folder_display)

        self.lbl_file_status = tk.Label(
            self._meta_wrap,
            text="",
            bg=card_bg,
            fg=THEME["danger"],
            font=self._size_font,
            anchor=tk.W,
            padx=0,
            pady=0,
            bd=0,
        )
        self._meta_wrap.bind("<Configure>", lambda _e: self._fit_card_labels(), add="+")

        # 2b. Optional Hard-Tier Security Warning Banner (shown only for hard-tier files)
        self.warning_tier: str = "none"
        self._open_confirm_armed: bool = False
        self._complete_banner_slot_h = FileWarningBanner.compute_fixed_slot_height(self.top, scale=s)
        self._security_banner_wrap = tk.Frame(
            c_body,
            bg=bg,
            height=self._complete_banner_slot_h,
            bd=0,
            highlightthickness=0,
        )
        self._security_banner_wrap.pack_propagate(False)
        self._security_banner_wrap.grid_propagate(False)
        self._security_banner = FileWarningBanner(
            self._security_banner_wrap,
            parent_bg=bg,
            scale=s,
        )
        self._security_banner.pack(fill=tk.BOTH, expand=True)

        # 3. Hairline Divider (1px rgba(255,255,255,.10)) + Footer Action Bar (rgba(0,0,0,.20))
        tk.Frame(self._root_panel, bg=self._pal["divider"], height=1).grid(row=1, column=0, sticky=tk.EW)

        self.btn_frame = tk.Frame(self._root_panel, bg=footer_bg, padx=pad_x, pady=scale_px(14, scale=s))
        self.btn_frame.grid(row=2, column=0, sticky=tk.EW)

        self.dont_show_var = tk.BooleanVar(master=self.top, value=False)
        self.cb_dont_show = GlassCheckBox(
            self.btn_frame,
            text=tr("complete_dont_show"),
            variable=self.dont_show_var,
            parent_bg=footer_bg,
            wraplength=0,
            font=self._size_font,
        )
        self.cb_dont_show.pack(side=tk.LEFT, anchor=tk.CENTER)

        self._right_btns = tk.Frame(self.btn_frame, bg=footer_bg)
        right_btns = self._right_btns
        right_btns.pack(side=tk.RIGHT)

        # Packed left-to-right so Tab order matches visual order: Don't show -> Done/Next -> Open folder -> Open file
        done_label = tr("complete_next") if len(self._items) > 1 else tr("complete_done")
        sec_font = dialog_font(13, semibold=True, scale=s)
        prim_font = dialog_font(13, weight="bold", scale=s)
        btn_gap = scale_px(10, scale=s)

        self.btn_done = create_modern_button(
            right_btns,
            done_label,
            self._on_done_or_next,
            kind="secondary",
            height=scale_px(34, scale=s),
            padx=scale_px(10, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
        )
        self.btn_done.pack(side=tk.LEFT)

        self.btn_folder = create_modern_button(
            right_btns,
            tr("complete_open_folder"),
            self._on_open_folder,
            kind="secondary",
            icon="folder",
            height=scale_px(34, scale=s),
            padx=scale_px(10, scale=s),
            pady=0,
            radius=scale_px(10, scale=s),
            font=sec_font,
            surface_rgba=self._pal["btn_sec_rgba"],
            hover_rgba=self._pal["btn_sec_hover_rgba"],
            border_rgba=self._pal["btn_sec_border_rgba"],
            specular=False,
            icon_size=scale_px(15, scale=s),
        )
        self.btn_folder.pack(side=tk.LEFT, padx=(btn_gap, 0))

        self.btn_open = create_modern_button(
            right_btns,
            tr("complete_open_file"),
            self._on_open,
            kind="primary",
            height=scale_px(38, scale=s),
            padx=scale_px(14, scale=s),
            pady=0,
            radius=scale_px(12, scale=s),
            font=prim_font,
            specular=False,
        )
        self.btn_open.pack(side=tk.LEFT, padx=(btn_gap, 0))
        self.btn_open.bind("<FocusOut>", lambda _e: self._on_open_btn_focus_out(), add="+")

        # Apply 500ms keyboard guard to all footer buttons to prevent accidental key activation on pop-up
        for b in (self.btn_done, self.btn_folder, self.btn_open):
            b._keyboard_guard = self._is_input_guarded

        self._render_current_item(reset_guard=True)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent or self.top, margin_x=12, margin_y=12)
        footer_h = self.btn_frame.winfo_reqheight() + 1
        req_w = min(max(win_w, self._body_scroller.content_reqwidth(), self.btn_frame.winfo_reqwidth()), max_w)
        req_h = min(max(win_h, self._body_scroller.content_reqheight() + footer_h + 2), max_h)
        self.top.minsize(min(req_w, max_w), min(max(min_h, req_h - scale_px(12, scale=s)), req_h))
        center_modal_on_parent(self.top, self.parent, req_w, req_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_default_enter,
            on_escape=self.close,
            explicit_enter_widgets=(self.cb_dont_show, self.btn_done, self.btn_folder, self.btn_open),
        )
        self.top.bind("<space>", self._on_top_space_guard, add="+")

        # Activate normally only when our own app is OS-foreground (500ms guard still prevents Enter/Space trigger).
        # When user is in another application, never call focus_force() or steal OS focus.
        own_fg = _is_own_process_foreground(self.parent)
        try:
            self.top.update_idletasks()
            configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
            self.top.deiconify()
            self.top.update_idletasks()
            configure_minimizable_dialog_chrome(self.top, allow_maximize=False)
            self._fit_card_labels()
            self._fit_footer_checkbox()
            self.top.lift()
            if own_fg:
                self.top.focus_force()
            elif sys.platform == "win32":
                try:
                    import ctypes
                    u32 = ctypes.windll.user32
                    hwnd_c = self.top.winfo_id()
                    hwnd = u32.GetParent(hwnd_c) or hwnd_c
                    # Surface notification popup cleanly above background apps WITHOUT stealing focus
                    SWP_NOACT = 0x0002 | 0x0001 | 0x0010
                    u32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, SWP_NOACT)
                    u32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, SWP_NOACT)
                except Exception:
                    pass
            apply_dark_titlebar(self.top)
            self._shown_monotonic = time.monotonic()
        except Exception:
            pass
        target_btn = self.btn_open if str(self.btn_open.cget("state")) != "disabled" else self.btn_folder
        set_programmatic_focus(self.top, target_btn)

    def _draw_check_badge(self, size: int):
        c = self._chk_canvas
        c.delete("all")
        bg = self._pal["modal"]
        s = getattr(self, "_scale", 1.0)
        fill_rgba = (79, 220, 154, 42) if is_opaque_mode() else (79, 220, 154, 36)
        border_rgba = (79, 220, 154, 96) if is_opaque_mode() else (79, 220, 154, 87)
        try:
            from PIL import ImageTk
            im = render_check_badge_pil(
                size=size,
                fill_rgba=fill_rgba,
                border_rgba=border_rgba,
                check_color=THEME["success"],
                check_size=scale_px(22, scale=s),
                parent_bg=bg,
            )
            if im is not None:
                self._check_photo = ImageTk.PhotoImage(im, master=c)
                c.create_image(0, 0, image=self._check_photo, anchor=tk.NW)
                return
        except Exception:
            pass
        fill_col = "#132924" if not is_opaque_mode() else "#152d27"
        ring_col = "#245c4b"
        c.create_oval(2, 2, size - 2, size - 2, fill=fill_col, outline=ring_col, width=1.5)
        p = size
        c.create_line([p * 0.30, p * 0.52, p * 0.44, p * 0.66, p * 0.72, p * 0.34], fill=THEME["success"], width=2)

    def _update_app_icon(self, filename: str):
        try:
            from PIL import Image, ImageTk
            ext = extract_ext_label(filename, "")
            tile_sz = scale_px(44, scale=getattr(self, "_scale", 1.0))
            tile_pil = get_large_ext_tile_pil(ext, size=tile_sz)
            bg_hex = self._pal["card"].lstrip("#")
            bg_rgb = (int(bg_hex[0:2], 16), int(bg_hex[2:4], 16), int(bg_hex[4:6], 16))
            flat = Image.new("RGB", tile_pil.size, bg_rgb)
            flat.paste(tile_pil, mask=tile_pil.getchannel("A"))
            self._tk_icon = ImageTk.PhotoImage(flat, master=self.top)
            if hasattr(self, "icon_label") and self.icon_label:
                self.icon_label.config(image=self._tk_icon)
        except Exception:
            pass

    def _fit_card_labels(self):
        try:
            if not self._meta_wrap.winfo_exists():
                return
            w = max(180, self._meta_wrap.winfo_width() - 6)
            self.lbl_name.config(text=middle_ellipsis(self.title, w, self._name_font, widget=self.lbl_name))
            self.lbl_path.config(text=middle_ellipsis(self.folder_display, w, self._folder_font, widget=self.lbl_path))
        except Exception:
            pass

    def _fit_footer_checkbox(self):
        try:
            if not hasattr(self, "cb_dont_show") or not hasattr(self, "_right_btns"):
                return
            s = getattr(self, "_scale", 1.0)
            self._right_btns.update_idletasks()
            pad_x = scale_px(22, scale=s)
            win_w = max(scale_px(500, scale=s), self._root_panel.winfo_width())
            avail = max(120, win_w - pad_x * 2)
            right_w = self._right_btns.winfo_reqwidth()
            min_gap = scale_px(10, scale=s)
            max_cb_w = avail - right_w - min_gap

            import tkinter.font as tkfont
            f = tkfont.Font(root=self.top, font=self._size_font)
            txt_w = f.measure(tr("complete_dont_show"))
            box_w = self.cb_dont_show._box.winfo_reqwidth() + scale_px(4, scale=s)
            if (box_w + txt_w) <= max_cb_w:
                self.cb_dont_show.set_wraplength(0)
            else:
                self.cb_dont_show.set_wraplength(max(scale_px(96, scale=s), max_cb_w - box_w - scale_px(4, scale=s)))
        except Exception:
            pass

    def _fit_window_height(self):
        try:
            if not self.top.winfo_exists():
                return
            self._fit_footer_checkbox()
            self.top.update_idletasks()
            s = getattr(self, "_scale", 1.0)
            max_w, max_h = max_client_size_for_work_area(self.top, margin_x=12, margin_y=12)
            footer_h = self.btn_frame.winfo_reqheight() + 1
            body_w = self._body_scroller.content_reqwidth() if hasattr(self, "_body_scroller") else self._root_panel.winfo_reqwidth()
            body_h = self._body_scroller.content_reqheight() if hasattr(self, "_body_scroller") else self._root_panel.winfo_reqheight()
            cur_w = min(max(scale_px(500, scale=s), body_w, self.btn_frame.winfo_reqwidth()), max_w)
            req_h = min(max(scale_px(236, scale=s), body_h + footer_h + 2), max_h)
            self.top.geometry(f"{cur_w}x{req_h}")
            if hasattr(self, "_body_scroller"):
                self._body_scroller._sync_scroll_state()
        except Exception:
            pass

    def _sync_queue_controls(self):
        total = len(self._items)
        has_next = (self._cur_idx + 1) < total
        if hasattr(self, "_queue_badge"):
            if total > 1:
                self._queue_badge.config(text=tr("complete_queue_badge", current=self._cur_idx + 1, total=total))
                if not self._queue_badge.winfo_ismapped():
                    self._queue_badge.grid(row=0, column=2, rowspan=2, sticky=tk.NE, padx=(scale_px(10, scale=self._scale), 0))
            else:
                if self._queue_badge.winfo_ismapped():
                    self._queue_badge.grid_forget()
        if hasattr(self, "btn_done"):
            self.btn_done.config(text=tr("complete_next") if has_next else tr("complete_done"))
        self._fit_footer_checkbox()

    def _sync_file_existence_state(self) -> bool:
        exists = bool(self.output_path and os.path.exists(self.output_path))
        if exists:
            if self.lbl_file_status.winfo_ismapped():
                self.lbl_file_status.pack_forget()
            self.btn_open.config(state="normal")
        else:
            self.lbl_file_status.config(text=tr("complete_file_missing"))
            if not self.lbl_file_status.winfo_ismapped():
                self.lbl_file_status.pack(fill=tk.X, pady=(scale_px(3, scale=self._scale), 0))
            self.btn_open.config(state="disabled")
        self._fit_window_height()
        return exists

    def _arm_open_confirm(self):
        self._open_confirm_armed = True
        if hasattr(self, "btn_open"):
            self.btn_open.config(text=tr("complete_open_anyway"))
            self.btn_open.set_confirm_warning(True)
            try:
                self.btn_open.focus_set()
            except Exception:
                pass
            self._fit_footer_checkbox()

    def _reset_open_confirm(self):
        if not self._open_confirm_armed:
            return
        self._open_confirm_armed = False
        if hasattr(self, "btn_open"):
            try:
                self.btn_open.config(text=tr("complete_open_file"))
                self.btn_open.set_confirm_warning(False)
                self._fit_footer_checkbox()
            except Exception:
                pass

    def _on_open_btn_focus_out(self):
        self._reset_open_confirm()

    def _sync_complete_security_banner(self):
        self._reset_open_confirm()
        tier, msg = format_file_security_warning(self.title)
        self.warning_tier = tier
        if not hasattr(self, "_security_banner_wrap"):
            return
        s = getattr(self, "_scale", 1.0)
        pad_x = scale_px(22, scale=s)
        if tier == "hard":
            self._security_banner.set_banner("hard", msg or tr("complete_hard_warn"))
            self._security_banner_wrap.grid(
                row=2,
                column=0,
                sticky=tk.EW,
                padx=pad_x,
                pady=(0, scale_px(12, scale=s)),
            )
            self._security_banner._redraw()
        else:
            self._security_banner.set_banner("none", "")
            self._security_banner_wrap.grid_remove()

    def _render_current_item(self, reset_guard: bool = True):
        self._sync_current_attrs()
        self._update_app_icon(self.title)
        self.lbl_size.config(text=format_size_id(self.total_bytes))
        self._name_tip.set_text(self.title)
        self._path_tip.set_text(self.folder_display)
        self._fit_card_labels()
        self._sync_queue_controls()
        self._sync_complete_security_banner()
        exists = self._sync_file_existence_state()
        if reset_guard:
            self._shown_monotonic = time.monotonic()
        if not exists:
            try:
                if self.top.focus_get() is self.btn_open:
                    self.btn_folder.focus_set()
            except Exception:
                pass

    def enqueue_item(self, item: dict[str, Any]):
        tid = item.get("task_id")
        if tid is not None and any(it.get("task_id") == tid for it in self._items):
            return
        self._items.append(dict(item))
        self._sync_queue_controls()

    def remove_task(self, task_id: str):
        if not task_id:
            return
        remaining_after = [it for it in self._items[self._cur_idx + 1 :] if it.get("task_id") != task_id]
        cur_matches = self._items[self._cur_idx].get("task_id") == task_id
        if not cur_matches and len(remaining_after) == len(self._items) - self._cur_idx - 1:
            return
        prefix = self._items[: self._cur_idx]
        if cur_matches:
            if remaining_after:
                self._items = prefix + remaining_after
                self._render_current_item(reset_guard=True)
            else:
                self.close()
        else:
            self._items = prefix + [self._items[self._cur_idx]] + remaining_after
            self._sync_queue_controls()

    def _on_top_space_guard(self, _event=None):
        if self._is_input_guarded():
            return "break"
        return None

    def _on_default_enter(self):
        if self._is_input_guarded():
            return
        if str(self.btn_open.cget("state")) != "disabled":
            self._on_open()

    def _on_done_or_next(self):
        if self._cur_idx + 1 < len(self._items):
            self._cur_idx += 1
            self._render_current_item(reset_guard=True)
            return
        self.close()

    def _on_open(self):
        if not self._sync_file_existence_state():
            try:
                self.btn_folder.focus_set()
            except Exception:
                pass
            return
        if self.warning_tier == "hard" and not self._open_confirm_armed:
            self._arm_open_confirm()
            return
        try:
            os.startfile(self.output_path)
        except Exception:
            pass
        self.close()

    def _on_open_folder(self):
        folder = _nearest_existing_folder(self.output_path)
        if folder:
            try:
                os.startfile(folder)
            except Exception:
                pass
        self.close()

    def refresh_language(self):
        """Re-translates completion modal texts, queue badge, buttons, and layout cleanly."""
        try:
            if not self.top.winfo_exists():
                return
        except Exception:
            return
        self.top.title(tr("complete_title"))
        if hasattr(self, "lbl_header"):
            self.lbl_header.config(text=tr("complete_header"))
        if hasattr(self, "lbl_subtitle"):
            self.lbl_subtitle.config(text=tr("complete_subtitle"))
        self.lbl_size.config(text=format_size_id(self.total_bytes))
        self.cb_dont_show.config(text=tr("complete_dont_show"))
        self.btn_folder.config(text=tr("complete_open_folder"))
        self.btn_open.config(
            text=tr("complete_open_anyway") if self._open_confirm_armed else tr("complete_open_file")
        )
        if self.warning_tier == "hard" and hasattr(self, "_security_banner"):
            _, msg = format_file_security_warning(self.title)
            self._security_banner.set_banner("hard", msg or tr("complete_hard_warn"))
        self._sync_queue_controls()
        self._sync_file_existence_state()
        self._fit_card_labels()
        self._fit_window_height()

    def close(self):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        try:
            if hasattr(self, "dont_show_var") and self.dont_show_var.get():
                settings.set_show_complete_dialog(False)
        except Exception:
            pass
        if self._timers:
            self._timers.cancel_all()
        try:
            self._check_photo = None
            self._tk_icon = None
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        cb = self.on_close
        self.on_close = None
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        if cb:
            try:
                cb()
            except Exception:
                pass
