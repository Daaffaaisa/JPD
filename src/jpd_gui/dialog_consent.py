"""ClipboardConsentDialog and BrowserConflictConfirmDialog."""

from __future__ import annotations

import tkinter as tk
from typing import Any, Callable, Optional

from jpd_gui.dialog_common import get_dpi_scale
from jpd_gui.dialog_widgets import (
    GlassCardBox,
    GlassSwitch,
    ModalAfterTracker,
    bind_modal_keyboard_focus_navigation,
    center_modal_on_parent,
    max_client_size_for_work_area,
    modal_surface_palette,
    release_widget_tree_photos,
    set_programmatic_focus,
)
from jpd_gui.i18n import tr
from jpd_gui.theme import (
    FONT_BODY,
    FONT_SMALL,
    FONT_TITLE,
    THEME,
    RoundedButton,
    apply_dark_titlebar,
    apply_window_icon,
    bind_dark_titlebar_lifecycle,
    create_modern_button,
    dialog_font,
    is_opaque_mode,
    scale_px,
    setup_global_ttk_theme,
)


class ClipboardConsentDialog:
    """Explicit privacy consent modal shown when enabling `monitor_clipboard` in Settings."""

    def __init__(
        self,
        parent: tk.Misc,
        on_result: Optional[Callable[[bool], None]] = None,
    ):
        self.parent = parent
        self.on_result = on_result
        self.accepted: bool = False
        self._closed: bool = False

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        footer_bg = self._pal["footer"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        self.top.title(tr("clip_consent_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        try:
            self.top.transient(self.parent)
            self.top.grab_set()
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        pad_x = scale_px(22, scale=s)
        win_w = scale_px(456, scale=s)

        # Fixed footer
        footer_wrap = tk.Frame(self.top, bg=footer_bg)
        footer_wrap.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(footer_wrap, bg=self._pal["divider"], height=1).pack(fill=tk.X)
        f_inner = tk.Frame(footer_wrap, bg=footer_bg)
        f_inner.pack(fill=tk.X, padx=pad_x, pady=scale_px(14, scale=s))

        en_txt = tr("clip_consent_enable")
        en_font = dialog_font(13, weight="bold", scale=s)
        self.btn_enable = RoundedButton(
            f_inner,
            text=en_txt,
            command=self._on_enable,
            kind="primary",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(18, scale=s),
            specular=False,
            font=en_font,
        )
        self.btn_enable.pack(side=tk.RIGHT)

        self.btn_cancel = RoundedButton(
            f_inner,
            text=tr("clip_consent_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(16, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(0, scale_px(10, scale=s)))
        # Keep Tab order left-to-right (Cancel -> Enable) matching visual order
        tk.Misc.lift(self.btn_enable, self.btn_cancel)

        body = tk.Frame(self.top, bg=bg)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=scale_px(20, scale=s))

        self.lbl_title = tk.Label(
            body,
            text=tr("clip_consent_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=dialog_font(15, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_title.pack(fill=tk.X, pady=(0, scale_px(10, scale=s)))

        self.lbl_body = tk.Label(
            body,
            text=tr("clip_consent_body"),
            bg=bg,
            fg=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_body.pack(fill=tk.X)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent, margin_x=12, margin_y=12)
        eff_w = min(win_w, max_w)
        req_h = self.top.winfo_reqheight() + scale_px(8, scale=s)
        eff_h = min(max(scale_px(190, scale=s), req_h), max_h)
        center_modal_on_parent(self.top, self.parent, eff_w, eff_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_enable,
            on_escape=self._on_cancel,
            explicit_enter_widgets=(self.btn_cancel, self.btn_enable),
        )
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
            set_programmatic_focus(self.top, self.btn_cancel)
        except Exception:
            pass

    def _finish(self, accepted: bool):
        if self._closed:
            return
        self._closed = True
        self.accepted = bool(accepted)
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        try:
            if self.parent is not None and self.parent.winfo_exists():
                try:
                    self.parent.grab_set()
                except Exception:
                    pass
                self.parent.lift()
                self.parent.focus_set()
        except Exception:
            pass
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        cb = self.on_result
        self.on_result = None
        if cb:
            cb(self.accepted)

    def _on_enable(self):
        self._finish(True)

    def _on_cancel(self):
        self._finish(False)


class BrowserConflictConfirmDialog:
    """Explicit confirmation modal before taking over a conflicting HKCU Native Messaging key."""

    def __init__(
        self,
        parent: tk.Misc,
        conflicts: dict[str, dict[str, Any]],
        on_result: Optional[Callable[[bool], None]] = None,
    ):
        self.parent = parent
        self.conflicts = dict(conflicts or {})
        self.on_result = on_result
        self.accepted: bool = False
        self._closed: bool = False

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        footer_bg = self._pal["footer"]
        card_bg = self._pal["card"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        self.top.title(tr("opt_breg_confirm_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        try:
            self.top.transient(self.parent)
            self.top.grab_set()
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        pad_x = scale_px(22, scale=s)
        win_w = scale_px(500, scale=s)

        footer_wrap = tk.Frame(self.top, bg=footer_bg)
        footer_wrap.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(footer_wrap, bg=self._pal["divider"], height=1).pack(fill=tk.X)
        f_inner = tk.Frame(footer_wrap, bg=footer_bg)
        f_inner.pack(fill=tk.X, padx=pad_x, pady=scale_px(14, scale=s))

        self.btn_confirm = RoundedButton(
            f_inner,
            text=tr("opt_breg_use_this_app"),
            command=self._on_confirm,
            kind="primary",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(18, scale=s),
            specular=False,
            font=dialog_font(13, weight="bold", scale=s),
        )
        self.btn_confirm.pack(side=tk.RIGHT)

        self.btn_cancel = RoundedButton(
            f_inner,
            text=tr("opt_breg_confirm_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(16, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(0, scale_px(10, scale=s)))
        # Keep Tab order left-to-right (Cancel -> Use this app) matching visual order
        tk.Misc.lift(self.btn_confirm, self.btn_cancel)

        body = tk.Frame(self.top, bg=bg)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=scale_px(18, scale=s))

        self.lbl_title = tk.Label(
            body,
            text=tr("opt_breg_confirm_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=dialog_font(15, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_title.pack(fill=tk.X, pady=(0, scale_px(8, scale=s)))

        self.lbl_body = tk.Label(
            body,
            text=tr("opt_breg_confirm_body"),
            bg=bg,
            fg=THEME["text_secondary"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_body.pack(fill=tk.X, pady=(0, scale_px(10, scale=s)))

        lines: list[str] = []
        for rel_key, info in self.conflicts.items():
            cur_val = str((info or {}).get("current_value") or tr("opt_breg_empty_val"))
            lines.append(f"HKCU\\{rel_key}\n  -> {cur_val}")
        details_txt = "\n\n".join(lines) if lines else ""
        if details_txt:
            box = GlassCardBox(body, padx=10, pady=8, radius=10, parent_bg=bg, min_height=42)
            box.pack(fill=tk.X)
            self.lbl_details = tk.Label(
                box.body,
                text=details_txt,
                bg=card_bg,
                fg="#fbbf24",
                font=dialog_font(10, mono=True, scale=s),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=win_w - pad_x * 2 - scale_px(28, scale=s),
            )
            self.lbl_details.pack(fill=tk.X)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent, margin_x=12, margin_y=12)
        eff_w = min(win_w, max_w)
        req_h = self.top.winfo_reqheight() + scale_px(10, scale=s)
        eff_h = min(max(scale_px(210, scale=s), req_h), max_h)
        center_modal_on_parent(self.top, self.parent, eff_w, eff_h)

        # Safe default: Enter cancels unless user explicitly focused "Use this app"
        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_cancel,
            on_escape=self._on_cancel,
            explicit_enter_widgets=(self.btn_cancel, self.btn_confirm),
        )
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
            set_programmatic_focus(self.top, self.btn_cancel)
        except Exception:
            pass

    def _finish(self, accepted: bool):
        if self._closed:
            return
        self._closed = True
        self.accepted = bool(accepted)
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        try:
            if self.parent is not None and self.parent.winfo_exists():
                try:
                    self.parent.grab_set()
                except Exception:
                    pass
                self.parent.lift()
                self.parent.focus_set()
        except Exception:
            pass
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        cb = self.on_result
        self.on_result = None
        if cb:
            cb(self.accepted)

    def _on_confirm(self):
        self._finish(True)

    def _on_cancel(self):
        self._finish(False)


class DeleteConfirmDialog:
    """Liquid Glass confirmation modal when removing download(s), with optional permanent disk-file deletion."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        count: int = 1,
        single_filename: str = "",
        existing_file_count: int = 0,
        on_result: Optional[Callable[[bool, bool], None]] = None,
    ):
        self.parent = parent
        self.count = max(1, int(count))
        self.single_filename = str(single_filename or "")
        self.existing_file_count = max(0, int(existing_file_count))
        self.on_result = on_result
        self.confirmed: bool = False
        self.delete_files: bool = False
        self._closed: bool = False

        try:
            setup_global_ttk_theme()
        except Exception:
            pass

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        card_bg = self._pal["card"]
        footer_bg = self._pal["footer"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        self.top.title(tr("confirm_delete_dlg_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        bind_dark_titlebar_lifecycle(self.top)
        try:
            self.top.transient(self.parent)
            self.top.grab_set()
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        pad_x = scale_px(22, scale=s)
        win_w = scale_px(472, scale=s)
        wrap_w = win_w - pad_x * 2

        # Fixed footer
        footer_wrap = tk.Frame(self.top, bg=footer_bg)
        footer_wrap.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(footer_wrap, bg=self._pal["divider"], height=1).pack(fill=tk.X)
        f_inner = tk.Frame(footer_wrap, bg=footer_bg)
        f_inner.pack(fill=tk.X, padx=pad_x, pady=scale_px(14, scale=s))

        self.btn_confirm = RoundedButton(
            f_inner,
            text=tr("confirm_delete_btn_list"),
            command=self._on_confirm,
            kind="danger",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(18, scale=s),
            specular=False,
            font=dialog_font(13, weight="bold", scale=s),
        )
        self.btn_confirm.pack(side=tk.RIGHT)

        self.btn_cancel = RoundedButton(
            f_inner,
            text=tr("btn_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(16, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
        )
        self.btn_cancel.pack(side=tk.RIGHT, padx=(0, scale_px(10, scale=s)))
        tk.Misc.lift(self.btn_confirm, self.btn_cancel)

        body = tk.Frame(self.top, bg=bg)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=scale_px(20, scale=s))

        self.lbl_title = tk.Label(
            body,
            text=tr("confirm_delete_dlg_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=dialog_font(15, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
        )
        self.lbl_title.pack(fill=tk.X, pady=(0, scale_px(8, scale=s)))

        if self.count == 1 and self.single_filename:
            disp_name = self.single_filename
            if len(disp_name) > 56:
                disp_name = disp_name[:26] + "..." + disp_name[-24:]
            prompt_txt = tr("confirm_delete_dlg_single", fname=disp_name)
        elif self.count == 1:
            prompt_txt = tr("confirm_delete_single")
        else:
            prompt_txt = tr("confirm_delete_dlg_multi", count=self.count)

        self.lbl_prompt = tk.Label(
            body,
            text=prompt_txt,
            bg=bg,
            fg=THEME["text_secondary"],
            font=dialog_font(12, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=wrap_w,
        )
        self.lbl_prompt.pack(fill=tk.X, pady=(0, scale_px(12, scale=s)))

        # Option card: default remove from list only; optional toggle to also delete file(s) from disk
        self.delete_files_var = tk.BooleanVar(value=False)
        self.sw_delete_files: Optional[GlassSwitch] = None

        opt_card = GlassCardBox(body, padx=12, pady=10, radius=12, parent_bg=bg, min_height=54)
        opt_card.pack(fill=tk.X)
        inner_wrap = wrap_w - scale_px(28, scale=s)

        if self.existing_file_count > 0:
            toggle_row = tk.Frame(opt_card.body, bg=card_bg)
            toggle_row.pack(fill=tk.X)

            opt_txt = (
                tr("confirm_delete_disk_opt_single")
                if self.existing_file_count == 1
                else tr("confirm_delete_disk_opt_multi", count=self.existing_file_count)
            )
            self.lbl_disk_opt = tk.Label(
                toggle_row,
                text=opt_txt,
                bg=card_bg,
                fg=THEME["text_primary"],
                font=dialog_font(12, weight="bold", scale=s),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=max(scale_px(220, scale=s), inner_wrap - scale_px(56, scale=s)),
            )
            self.lbl_disk_opt.pack(side=tk.LEFT, fill=tk.X, expand=True)

            self.sw_delete_files = GlassSwitch(
                toggle_row,
                variable=self.delete_files_var,
                command=self._sync_delete_mode_ui,
                parent_bg=card_bg,
            )
            self.sw_delete_files.pack(side=tk.RIGHT, padx=(scale_px(10, scale=s), 0))
            self.lbl_disk_opt.bind("<Button-1>", lambda _e: self._toggle_disk_switch())

            self.lbl_hint = tk.Label(
                opt_card.body,
                text=tr("confirm_delete_disk_hint_safe"),
                bg=card_bg,
                fg=THEME["text_muted"],
                font=dialog_font(11, scale=s),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=inner_wrap,
            )
            self.lbl_hint.pack(fill=tk.X, pady=(scale_px(6, scale=s), 0))
        else:
            self.lbl_hint = tk.Label(
                opt_card.body,
                text=tr("confirm_delete_disk_none"),
                bg=card_bg,
                fg=THEME["text_muted"],
                font=dialog_font(11, scale=s),
                anchor=tk.W,
                justify=tk.LEFT,
                wraplength=inner_wrap,
            )
            self.lbl_hint.pack(fill=tk.X)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent, margin_x=12, margin_y=12)
        eff_w = min(win_w, max_w)
        req_h = self.top.winfo_reqheight() + scale_px(12, scale=s)
        eff_h = min(max(scale_px(210, scale=s), req_h), max_h)
        center_modal_on_parent(self.top, self.parent, eff_w, eff_h)

        explicit: list[Any] = [self.btn_cancel, self.btn_confirm]
        if self.sw_delete_files is not None:
            explicit.append(self.sw_delete_files)
        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_confirm,
            on_escape=self._on_cancel,
            explicit_enter_widgets=tuple(explicit),
        )
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
            set_programmatic_focus(self.top, self.btn_confirm)
        except Exception:
            pass

    def _toggle_disk_switch(self):
        if self.sw_delete_files is not None:
            self.delete_files_var.set(not bool(self.delete_files_var.get()))
            self._sync_delete_mode_ui()

    def _sync_delete_mode_ui(self):
        del_disk = bool(self.delete_files_var.get()) and self.existing_file_count > 0
        if del_disk:
            btn_txt = (
                tr("confirm_delete_btn_disk")
                if self.existing_file_count == 1
                else tr("confirm_delete_btn_disk_multi", count=self.existing_file_count)
            )
            self.btn_confirm.configure(text=btn_txt)
            self.lbl_hint.configure(text=tr("confirm_delete_disk_hint_warn"), fg="#f87171")
        else:
            self.btn_confirm.configure(text=tr("confirm_delete_btn_list"))
            self.lbl_hint.configure(text=tr("confirm_delete_disk_hint_safe"), fg=THEME["text_muted"])

    def _finish(self, confirmed: bool):
        if self._closed:
            return
        self._closed = True
        self.confirmed = bool(confirmed)
        self.delete_files = bool(confirmed and self.delete_files_var.get() and self.existing_file_count > 0)
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        try:
            if self.parent is not None and self.parent.winfo_exists():
                self.parent.lift()
                self.parent.focus_set()
        except Exception:
            pass
        try:
            from jpd_gui.theme import drain_deferred_tk_gc
            drain_deferred_tk_gc()
        except Exception:
            pass
        cb = self.on_result
        self.on_result = None
        if cb:
            cb(self.confirmed, self.delete_files)

    def _on_confirm(self):
        self._finish(True)

    def _on_cancel(self):
        self._finish(False)

    def wait(self) -> tuple[bool, bool]:
        try:
            self.top.wait_window()
        except Exception:
            pass
        return self.confirmed, self.delete_files


class ProgressCloseConfirmDialog:
    """Modal asking whether closing an active progress window should keep downloading or stop it."""

    def __init__(
        self,
        parent: tk.Misc,
        filename: str,
        on_result: Optional[Callable[[str], None]] = None,
    ):
        self.parent = parent
        self.filename = str(filename or "")
        self.on_result = on_result
        self.choice: str = "cancel"  # "background" | "stop" | "cancel"
        self._closed: bool = False

        self.top = tk.Toplevel(self.parent)
        self.top.withdraw()
        self._pal = modal_surface_palette()
        bg = self._pal["modal"]
        footer_bg = self._pal["footer"]
        self._scale = get_dpi_scale(self.top)
        s = self._scale

        self.top.configure(bg=bg)
        self.top.title(tr("prog_close_confirm_title"))
        self.top.resizable(False, False)
        apply_window_icon(self.top)
        apply_dark_titlebar(self.top, caption_color=bg, border_color=bg, text_color=THEME["text_primary"])
        try:
            self.top.transient(self.parent)
            self.top.grab_set()
        except Exception:
            pass
        self.top.protocol("WM_DELETE_WINDOW", self._on_cancel)

        pad_x = scale_px(22, scale=s)
        win_w = scale_px(500, scale=s)

        footer_wrap = tk.Frame(self.top, bg=footer_bg)
        footer_wrap.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Frame(footer_wrap, bg=self._pal["divider"], height=1).pack(fill=tk.X)
        f_inner = tk.Frame(footer_wrap, bg=footer_bg)
        f_inner.pack(fill=tk.X, padx=pad_x, pady=scale_px(14, scale=s))

        self.btn_background = RoundedButton(
            f_inner,
            text=tr("prog_close_btn_bg"),
            command=self._on_background,
            kind="primary",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(16, scale=s),
            specular=False,
            font=dialog_font(12, weight="bold", scale=s),
        )
        self.btn_background.pack(side=tk.RIGHT)

        self.btn_stop = RoundedButton(
            f_inner,
            text=tr("prog_close_btn_stop"),
            command=self._on_stop,
            kind="danger",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(14, scale=s),
            specular=False,
            font=dialog_font(12, weight="bold", scale=s),
        )
        self.btn_stop.pack(side=tk.RIGHT, padx=(0, scale_px(8, scale=s)))

        self.btn_cancel = RoundedButton(
            f_inner,
            text=tr("btn_cancel"),
            command=self._on_cancel,
            kind="ghost",
            height=scale_px(36, scale=s),
            radius=scale_px(12, scale=s),
            padx=scale_px(14, scale=s),
            specular=False,
            hover_rgba=(255, 255, 255, 16),
            fg_color=THEME["text_secondary"],
            font=dialog_font(12, scale=s),
        )
        self.btn_cancel.pack(side=tk.LEFT)

        body = tk.Frame(self.top, bg=bg)
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=pad_x, pady=scale_px(20, scale=s))

        self.lbl_title = tk.Label(
            body,
            text=tr("prog_close_confirm_title"),
            bg=bg,
            fg=THEME["text_primary"],
            font=dialog_font(15, weight="bold", scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_title.pack(fill=tk.X, pady=(0, scale_px(8, scale=s)))

        self.lbl_body = tk.Label(
            body,
            text=tr("prog_close_confirm_body", fname=self.filename),
            bg=bg,
            fg=THEME["text_secondary"],
            font=dialog_font(13, scale=s),
            anchor=tk.W,
            justify=tk.LEFT,
            wraplength=win_w - pad_x * 2,
        )
        self.lbl_body.pack(fill=tk.X)

        self.top.update_idletasks()
        max_w, max_h = max_client_size_for_work_area(self.parent, margin_x=12, margin_y=12)
        eff_w = min(win_w, max_w)
        req_h = self.top.winfo_reqheight() + scale_px(10, scale=s)
        eff_h = min(max(scale_px(185, scale=s), req_h), max_h)
        center_modal_on_parent(self.top, self.parent, eff_w, eff_h)

        bind_modal_keyboard_focus_navigation(
            self.top,
            on_default_enter=self._on_background,
            on_escape=self._on_cancel,
            explicit_enter_widgets=(self.btn_cancel, self.btn_stop, self.btn_background),
        )
        try:
            self.top.deiconify()
            self.top.lift()
            self.top.focus_force()
            set_programmatic_focus(self.top, self.btn_background)
        except Exception:
            pass

    def _finish(self, choice: str):
        if self._closed:
            return
        self._closed = True
        self.choice = choice
        try:
            self.top.grab_release()
        except Exception:
            pass
        try:
            release_widget_tree_photos(self.top)
        except Exception:
            pass
        try:
            if self.top.winfo_exists():
                self.top.destroy()
        except Exception:
            pass
        cb = self.on_result
        self.on_result = None
        if cb:
            cb(self.choice)

    def _on_background(self):
        self._finish("background")

    def _on_stop(self):
        self._finish("stop")

    def _on_cancel(self):
        self._finish("cancel")
