"""Real-application E2E tests for Stage S2b language switching via OptionsDialog Save.

Every test instantiates a real JPDApp and drives language changes through the live
OptionsDialog UI controls and Save/Cancel/Escape actions (no stub _on_options_saved callbacks
or direct setter shortcuts for the primary Save flow).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import gc
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
import re
import sys
import threading
import time
import tkinter as tk
from unittest.mock import patch

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows guard
    winreg = None

import pytest

from jpd_gui import i18n
import jpd_gui.settings as settings_mod
from jpd_gui.app import JPDApp
from jpd_gui.details_panel import DETAILS_PANEL_WIDTH
from jpd_gui.dialog_widgets import GlassSelectBox, GlassSwitch, modal_surface_palette
from jpd_gui.dialogs import AddUrlDialog, DownloadCompleteDialog, DownloadInfoDialog, DownloadProgressDialog, OptionsDialog
from jpd_gui.settings import get_windows_startup_status, settings
from jpd_gui.theme import AmbientMeshEngine, RoundedButton, is_opaque_mode, is_reduced_motion
from jpd_scheduler.queue import TaskStatus


# ---------------------------------------------------------------------------
# Strict opposite-language dictionary & explicit exclusions for tree scanning
# ---------------------------------------------------------------------------
_EN_STRS = i18n.STRINGS["en"]
_ID_STRS = i18n.STRINGS["id"]
_SHARED_EXACT = {v for k, v in _EN_STRS.items() if isinstance(v, str) and _ID_STRS.get(k) == v}

# Tokens that are legitimately identical, bilingual autonyms, or task/path literals
SCAN_EXPLICIT_EXCLUSIONS = {
    "Just Press Download",
    "Bahasa (Language)",
    "Language (Bahasa)",
    "Language / Bahasa",
    "Bahasa Indonesia",
    "English",
    "Video",
    "Status",
    "Format",
    "URL",
    "IPC :19900",
    "movie.mp4",
    "broken.bin",
    "done.zip",
    "archive.zip",
    "https://example.com/movie.mp4",
    "https://example.com/broken.bin",
    "https://example.com/done.zip",
    "https://example.com/archive.zip",
    "Downloads/General",
    "256 KB/s",
    "512 KB/s",
}

# Build exact phrase maps excluding short/ambiguous 1-char strings and shared keys
_RAW_ONLY_ID = {
    v.strip(): k
    for k, v in _ID_STRS.items()
    if isinstance(v, str)
    and len(v.strip()) > 1
    and v.strip() not in _SHARED_EXACT
    and v.strip() not in SCAN_EXPLICIT_EXCLUSIONS
    and k not in ("opt_lang_row", "lbl_language")
}
_RAW_ONLY_EN = {
    v.strip(): k
    for k, v in _EN_STRS.items()
    if isinstance(v, str)
    and len(v.strip()) > 1
    and v.strip() not in _SHARED_EXACT
    and v.strip() not in SCAN_EXPLICIT_EXCLUSIONS
    and k not in ("opt_lang_row", "lbl_language")
}


def _compile_phrase_matchers(phrase_map: dict[str, str]) -> list[tuple[str, str, re.Pattern[str]]]:
    matchers: list[tuple[str, str, re.Pattern[str]]] = []
    for phrase, key in phrase_map.items():
        # Strip hotkey/icon prefixes for clean exact comparison, and require word boundaries for substring hits
        clean_p = phrase.lstrip("✔▶⏸📂📁📋🗑❌⚙+ ").strip()
        if len(clean_p) < 3:
            continue
        pat = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(clean_p) + r"(?![A-Za-z0-9_])")
        matchers.append((phrase, key, pat))
    return matchers


_ID_MATCHERS = _compile_phrase_matchers(_RAW_ONLY_ID)
_EN_MATCHERS = _compile_phrase_matchers(_RAW_ONLY_EN)


def _find_stale_strings_in_app(app: JPDApp, target_lang: str) -> list[tuple[str, str, str]]:
    """Scans every live Tk widget, Canvas item, Tooltip, Menubar, Context Menu, Tray, Table, Details, and ResizeOverlay."""
    opposite_map = _RAW_ONLY_ID if target_lang == "en" else _RAW_ONLY_EN
    matchers = _ID_MATCHERS if target_lang == "en" else _EN_MATCHERS
    hits: list[tuple[str, str, str]] = []

    def check_val(location: str, txt: str):
        s = (txt or "").strip()
        if not s or s in SCAN_EXPLICIT_EXCLUSIONS or s in _SHARED_EXACT:
            return
        # Remove leading icon glyphs and check if remaining string is excluded
        stripped = s.lstrip("✔▶⏸📂📁📋🗑❌⚙+•● ").strip()
        if not stripped or stripped in SCAN_EXPLICIT_EXCLUSIONS or stripped in _SHARED_EXACT:
            return
        # "Keluar (Exit)" is only valid in Indonesian mode; in English mode tray_exit must be "Exit"
        if target_lang == "id" and (s == _ID_STRS.get("tray_exit") or stripped == _ID_STRS.get("tray_exit")):
            return
        if s in opposite_map:
            hits.append((location, opposite_map[s], s))
            return
        if stripped in opposite_map:
            hits.append((location, opposite_map[stripped], s))
            return
        # Mask the invariant product name so its substring "Download" does not false-positive in ID mode
        sub_target = stripped.replace("Just Press Download", "").strip()
        if not sub_target or sub_target in SCAN_EXPLICIT_EXCLUSIONS or sub_target in _SHARED_EXACT:
            return
        for phrase, key, pat in matchers:
            if len(phrase) >= 4 and pat.search(sub_target):
                hits.append((location, key, s))
                return

    def check_tooltip_obj(loc_prefix: str, tip: object):
        if tip is None:
            return
        txt = getattr(tip, "text", None)
        if isinstance(txt, str):
            check_val(loc_prefix, txt)
        tw = getattr(tip, "tip_window", None)
        if tw is not None:
            try:
                if tw.winfo_exists():
                    walk_widget(tw, f"{loc_prefix}.tip_window")
            except Exception:
                pass

    def walk_widget(w: tk.Misc, path: str):
        cname = w.__class__.__name__
        wpath = f"{path}/{cname}"
        if isinstance(w, (tk.Tk, tk.Toplevel)):
            try:
                wtitle = w.title()
                if isinstance(wtitle, str):
                    check_val(f"window_title[{wpath}]", wtitle)
            except Exception:
                pass
        # Skip hidden legacy compat container that holds duplicate legacy widgets if replaced
        for opt in ("text", "label"):
            try:
                val = w.cget(opt)
                if isinstance(val, str):
                    check_val(wpath, val)
            except Exception:
                pass
        for attr in ("_text", "text", "placeholder", "_full_placeholder", "_speed_title", "_lbl_run_title", "_lbl_q_title", "_lbl_files_title", "_tooltip_text"):
            if hasattr(w, attr):
                v = getattr(w, attr)
                if isinstance(v, str):
                    check_val(f"{wpath}.{attr}", v)
        check_tooltip_obj(f"{wpath}.tooltip", getattr(w, "tooltip_obj", None))
        if isinstance(w, tk.Canvas):
            try:
                for iid in w.find_all():
                    if w.type(iid) == "text":
                        txt = w.itemcget(iid, "text")
                        tags = ",".join(w.gettags(iid) or ())
                        check_val(f"{wpath}[canvas:{tags or iid}]", txt)
            except Exception:
                pass
        if hasattr(w, "heading") and hasattr(w, "_cols"):
            try:
                for col in w._cols:
                    hd = w.heading(col)
                    if isinstance(hd, dict) and hd.get("text"):
                        check_val(f"{wpath}.heading[{col}]", hd["text"])
            except Exception:
                pass
        if hasattr(w, "_data") and isinstance(w._data, dict):
            try:
                for rid, rec in w._data.items():
                    for idx, v in enumerate(rec.get("values", ())):
                        check_val(f"{wpath}.row[{rid}][{idx}]", str(v))
            except Exception:
                pass
        if isinstance(w, tk.Menu):
            try:
                end = w.index("end")
                if end is not None:
                    for idx in range(end + 1):
                        try:
                            lbl = w.entrycget(idx, "label")
                            check_val(f"{wpath}.menu[{idx}]", lbl)
                        except Exception:
                            pass
            except Exception:
                pass
        try:
            for ch in w.winfo_children():
                walk_widget(ch, wpath)
        except Exception:
            pass

    walk_widget(app.root, "root")

    for m_attr in ("menubar", "context_menu"):
        m = getattr(app, m_attr, None)
        if m is not None and isinstance(m, tk.Menu):
            walk_widget(m, m_attr)

    tray_menu = app._build_tray_menu()
    if tray_menu is not None:
        for idx, mi in enumerate(getattr(tray_menu, "items", []) or []):
            t = getattr(mi, "text", None)
            if callable(t):
                t = t(mi)
            if isinstance(t, str):
                check_val(f"tray_menu[{idx}]", t)

    tray_icon = getattr(app, "tray_icon", None)
    if tray_icon is not None and isinstance(getattr(tray_icon, "title", None), str):
        check_val("tray_icon.title", tray_icon.title)

    dp = getattr(app, "details_panel", None)
    if dp is not None:
        walk_widget(dp, "details_panel")
        if getattr(dp, "cur_width", 0) > 0 or getattr(dp, "is_visible_target", False):
            prev_hover = getattr(dp, "_hover_btn", None)
            for hit_name in ("copy", "close", "primary", "secondary"):
                try:
                    dp._update_hover_tooltip(hit_name)
                    check_tooltip_obj(f"details_panel.hover_tip[{hit_name}]", getattr(dp, "tooltip_obj", None))
                except Exception:
                    pass
            try:
                dp._update_hover_tooltip(prev_hover)
                if prev_hover is None and getattr(dp, "tooltip_obj", None) is not None:
                    dp.tooltip_obj._hide()
            except Exception:
                pass

    ov = getattr(app, "_resize_overlay", None)
    if ov is not None and getattr(ov, "canvas", None) is not None:
        walk_widget(ov.canvas, "resize_overlay")

    seen = set()
    uniq = []
    for loc, key, val in hits:
        if (loc, key, val) not in seen:
            seen.add((loc, key, val))
            uniq.append((loc, key, val))
    return uniq


def _find_open_options_dialog(app: JPDApp) -> tuple[OptionsDialog, tk.Toplevel]:
    tops = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
    assert tops, "Expected OptionsDialog Toplevel to be open"
    top = tops[-1]
    top.update()
    for obj in gc.get_objects():
        if isinstance(obj, OptionsDialog) and getattr(obj, "top", None) is top:
            return obj, top
    raise AssertionError("Could not locate live OptionsDialog instance")


def _select_language_via_real_ui(od: OptionsDialog, label_text: str):
    select_boxes: list[GlassSelectBox] = []
    buttons: list[RoundedButton] = []

    def walk(w: tk.Misc):
        if isinstance(w, GlassSelectBox):
            select_boxes.append(w)
        if isinstance(w, RoundedButton):
            buttons.append(w)
        for ch in w.winfo_children():
            walk(ch)

    walk(od.top)
    lang_box = next(sb for sb in select_boxes if "English" in getattr(sb, "values", ()))
    # Open real dropdown popup and pick the matching row
    lang_box._open_popup()
    od.top.update()
    assert lang_box.is_popup_open(), "Language dropdown popup did not open"
    target_row = next(r for r in lang_box._popup_rows if r.cget("text") == label_text)
    lang_box._choose_value(target_row.cget("text"))
    od.top.update()
    return buttons


def _switch_language_via_settings_save(app: JPDApp, target_lang_label: str):
    app.open_options_dialog()
    od, _top = _find_open_options_dialog(app)
    buttons = _select_language_via_real_ui(od, target_lang_label)
    save_btn = next(b for b in buttons if b.text in ("Simpan", "Save"))
    save_btn.command()
    app.root.update()


def _create_app(tmp_dir: str, initial_lang: str) -> tuple[tk.Tk, JPDApp]:
    settings.set_language(initial_lang)
    settings.data["category_paths"] = {
        "Umum": tmp_dir,
        "Video": tmp_dir,
        "Musik": tmp_dir,
        "Gambar": tmp_dir,
        "Program": tmp_dir,
        "Dokumen": tmp_dir,
        "Berkas Terkompresi": tmp_dir,
    }
    settings._save()
    root = tk.Tk()
    root.geometry("1120x680+50+50")
    app = JPDApp(root)
    app.root.deiconify()
    app.root.update()
    return root, app


def _destroy_app(root: tk.Tk, app: JPDApp):
    try:
        app.quit_app()
    except Exception:
        pass
    try:
        if root.winfo_exists():
            root.destroy()
    except Exception:
        pass
    try:
        AmbientMeshEngine.get_shared().stop_animation()
        AmbientMeshEngine.get_shared().invalidate_caches()
    except Exception:
        pass


def _capture_client_printwindow(win: tk.Misc):
    """Captures client-area RGB pixels of a live Tk/Toplevel window via Win32 PrintWindow."""
    from PIL import Image

    class _BMIH(ctypes.Structure):
        _fields_ = [
            ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
            ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
            ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
            ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
        ]

    class _BMI(ctypes.Structure):
        _fields_ = [("bmiHeader", _BMIH), ("bmiColors", wt.DWORD * 3)]

    user32 = ctypes.WinDLL("user32", use_last_error=False)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=False)
    fid = win.wm_frame()
    hwnd = int(fid, 16) if fid and fid != "0x0" else (user32.GetParent(win.winfo_id()) or win.winfo_id())
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w = max(1, rect.right - rect.left)
    h = max(1, rect.bottom - rect.top)
    hdc_win = user32.GetWindowDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
    old = gdi32.SelectObject(hdc_mem, hbmp)
    ok = user32.PrintWindow(hwnd, hdc_mem, 2)
    if not ok:
        user32.PrintWindow(hwnd, hdc_mem, 0)
    bmi = _BMI()
    bmi.bmiHeader.biSize = ctypes.sizeof(_BMIH)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
    gdi32.SelectObject(hdc_mem, old)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(hdc_mem)
    user32.ReleaseDC(hwnd, hdc_win)
    full_img = Image.frombuffer("RGBA", (w, h), bytes(buf), "raw", "BGRA", 0, 1).convert("RGB")
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(win.winfo_id(), ctypes.byref(pt))
    crect = wt.RECT()
    user32.GetClientRect(win.winfo_id(), ctypes.byref(crect))
    cx = max(0, pt.x - rect.left)
    cy = max(0, pt.y - rect.top)
    cw = max(1, crect.right - crect.left)
    ch = max(1, crect.bottom - crect.top)
    return full_img.crop((cx, cy, min(w, cx + cw), min(h, cy + ch)))


def _start_local_range_server(payload: bytes, hold_range_s: float = 0.0):
    """Starts a real ThreadingHTTPServer supporting HEAD + GET Range with live concurrency telemetry."""
    stats_lock = threading.Lock()
    stats: dict[str, object] = {
        "active_conns": 0,
        "peak_concurrent": 0,
        "range_requests": [],
        "total_gets": 0,
    }

    class RangeHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()

        def do_GET(self):
            rng_hdr = self.headers.get("Range")
            with stats_lock:
                stats["total_gets"] = int(stats["total_gets"]) + 1
            if rng_hdr and rng_hdr.startswith("bytes="):
                spec = rng_hdr.split("=", 1)[1].split(",", 1)[0].strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str) if s_str else 0
                end = int(e_str) if e_str else len(payload) - 1
                end = min(end, len(payload) - 1)
                chunk = payload[start : end + 1]
                with stats_lock:
                    cur = int(stats["active_conns"]) + 1
                    stats["active_conns"] = cur
                    if cur > int(stats["peak_concurrent"]):
                        stats["peak_concurrent"] = cur
                    stats["range_requests"].append((start, end))  # type: ignore[union-attr]
                try:
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.send_header("Content-Type", "application/octet-stream")
                    self.end_headers()
                    if hold_range_s > 0.0:
                        half = max(1, len(chunk) // 2)
                        self.wfile.write(chunk[:half])
                        self.wfile.flush()
                        time.sleep(hold_range_s)
                        self.wfile.write(chunk[half:])
                        self.wfile.flush()
                    else:
                        self.wfile.write(chunk)
                finally:
                    with stats_lock:
                        stats["active_conns"] = max(0, int(stats["active_conns"]) - 1)
            else:
                self.send_response(200)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RangeHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th, stats, stats_lock


# ---------------------------------------------------------------------------
# Stage S2b E2E Tests
# ---------------------------------------------------------------------------


def test_e2e_language_switch_id_to_en_and_en_to_id_via_real_settings_save(tmp_path):
    """(a, b) Real JPDApp -> open_options_dialog -> real dropdown + Save works in BOTH directions with zero stale UI strings."""
    root1, app1 = _create_app(str(tmp_path), "id")
    try:
        # Add both a paused task and a failed task (so Retry pill + DetailsPanel render live!)
        tid_p = app1.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        tp = app1.queue.get_task(tid_p)
        tp.total_bytes = 10 * 1024 * 1024
        tp.bytes_downloaded = 5 * 1024 * 1024
        tp.status = TaskStatus.PAUSED

        tid_f = app1.queue.add_task("https://example.com/broken.bin", str(tmp_path / "broken.bin"))
        tf = app1.queue.get_task(tid_f)
        tf.total_bytes = 2 * 1024 * 1024
        tf.status = TaskStatus.FAILED

        app1._tick_ui()
        app1.tree.selection_set(tid_p)
        app1._sync_contextual_toolbar(allow_animate=False)
        app1.root.update()

        assert app1._active_lang == "id"
        # Switch ID -> EN via REAL OptionsDialog Save
        _switch_language_via_settings_save(app1, "English")

        assert app1._active_lang == "en"
        assert settings.get_language() == "en"
        stale_id = _find_stale_strings_in_app(app1, "en")
        assert stale_id == [], f"Stale Indonesian UI items after ID->EN Save: {stale_id}"
        assert app1.lbl_page_title.cget("text") == "All downloads"
        assert app1.tree.heading("name", "text") == "Name"
        assert app1.menubar.entrycget(0, "label") == "Tasks"
        tray_texts = [
            mi.text(mi) if callable(getattr(mi, "text", None)) else getattr(mi, "text", "")
            for mi in (app1._build_tray_menu().items or [])
        ]
        assert "Exit" in tray_texts
        assert "Keluar (Exit)" not in tray_texts
    finally:
        _destroy_app(root1, app1)

    # Fresh app launch in EN -> switch EN -> ID via REAL OptionsDialog Save
    root2, app2 = _create_app(str(tmp_path), "en")
    try:
        tid_f2 = app2.queue.add_task("https://example.com/broken.bin", str(tmp_path / "broken.bin"))
        tf2 = app2.queue.get_task(tid_f2)
        tf2.total_bytes = 2 * 1024 * 1024
        tf2.status = TaskStatus.FAILED
        app2._tick_ui()
        app2.tree.selection_set(tid_f2)
        app2._sync_contextual_toolbar(allow_animate=False)
        app2.root.update()

        assert app2._active_lang == "en"
        _switch_language_via_settings_save(app2, "Bahasa Indonesia")

        assert app2._active_lang == "id"
        assert settings.get_language() == "id"
        stale_en = _find_stale_strings_in_app(app2, "id")
        assert stale_en == [], f"Stale English UI items after EN->ID Save: {stale_en}"
        assert app2.lbl_page_title.cget("text") == "Semua unduhan"
        assert app2.tree.heading("name", "text") == i18n.tr("col_name", lang="id")
        assert app2.menubar.entrycget(0, "label") == "Tugas"
    finally:
        _destroy_app(root2, app2)


def test_e2e_empty_table_scan_after_language_switch(tmp_path):
    """(b) Empty-state card inside GlassTableView also translates synchronously on Settings Save."""
    root, app = _create_app(str(tmp_path), "id")
    try:
        _switch_language_via_settings_save(app, "English")
        stale = _find_stale_strings_in_app(app, "en")
        assert stale == [], f"Stale Indonesian items with empty table: {stale}"
        canvas_texts = [
            app.tree.viewport.itemcget(i, "text")
            for i in app.tree.viewport.find_withtag("empty_state")
            if app.tree.viewport.type(i) == "text"
        ]
        assert i18n.tr("empty_title", lang="en") in canvas_texts
        assert i18n.tr("empty_btn", lang="en") in canvas_texts
    finally:
        _destroy_app(root, app)


def test_e2e_cancel_and_escape_discard_language_change(tmp_path):
    """(c) Selecting opposite language then clicking Cancel or pressing Escape changes nothing."""
    root, app = _create_app(str(tmp_path), "id")
    try:
        # Attempt 1: Cancel button
        app.open_options_dialog()
        od, _ = _find_open_options_dialog(app)
        btns = _select_language_via_real_ui(od, "English")
        cancel_btn = next(b for b in btns if b.text in ("Batal", "Cancel"))
        cancel_btn.command()
        app.root.update()
        assert settings.get_language() == "id"
        assert app._active_lang == "id"
        assert app.lbl_page_title.cget("text") == "Semua unduhan"

        # Attempt 2: Escape key
        app.open_options_dialog()
        od2, top2 = _find_open_options_dialog(app)
        _select_language_via_real_ui(od2, "English")
        top2.event_generate("<Escape>")
        app.root.update()
        if top2.winfo_exists():
            od2._on_cancel()
            app.root.update()
        assert settings.get_language() == "id"
        assert app._active_lang == "id"
        assert app.menubar.entrycget(0, "label") == "Tugas"
    finally:
        _destroy_app(root, app)


def test_e2e_saved_language_persists_across_app_restart(tmp_path):
    """(d) Language saved via OptionsDialog persists on disk and loads cleanly in a new JPDApp instance."""
    root1, app1 = _create_app(str(tmp_path), "id")
    try:
        _switch_language_via_settings_save(app1, "English")
        assert settings.get_language() == "en"
    finally:
        _destroy_app(root1, app1)

    # Simulate cold app restart reading the persisted settings JSON
    settings._load()
    root2 = tk.Tk()
    root2.geometry("1120x680+50+50")
    app2 = JPDApp(root2)
    try:
        app2.root.deiconify()
        app2.root.update()
        assert app2._active_lang == "en"
        assert app2.menubar.entrycget(0, "label") == "Tasks"
        stale = _find_stale_strings_in_app(app2, "en")
        assert stale == [], f"Stale Indonesian items on cold restart in EN: {stale}"
    finally:
        _destroy_app(root2, app2)


def test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save(tmp_path):
    """(e) Open DownloadProgressDialog, queued/open DownloadCompleteDialog, and newly opened DownloadInfoDialog use new language."""
    root, app = _create_app(str(tmp_path), "id")
    try:
        tid = app.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        task = app.queue.get_task(tid)
        task.total_bytes = 4 * 1024 * 1024
        task.status = TaskStatus.DOWNLOADING

        prog = DownloadProgressDialog(
            app.root,
            task_id=tid,
            url=task.url,
            output_path=task.output_path,
            total_bytes=task.total_bytes,
            parts=4,
            resume_supported=True,
        )
        app.progress_dialogs[tid] = prog
        prog.update_progress(1024 * 1024, task.total_bytes, 256 * 1024)
        app.root.update()

        # Enqueue completion item (for a real queued task) while modal is active so pump waits until Save closes OptionsDialog
        done_path = tmp_path / "done.zip"
        done_path.write_bytes(b"ok")
        tid_done = app.queue.add_task("https://example.com/done.zip", str(done_path))
        done_task = app.queue.get_task(tid_done)
        done_task.total_bytes = 2
        done_task.bytes_downloaded = 2
        done_task.status = TaskStatus.COMPLETED
        app._blocking_modal_depth += 1
        app._complete_queue.append(
            {
                "task_id": tid_done,
                "title": "done.zip",
                "output_path": str(done_path),
                "total_bytes": 2,
            }
        )

        # Open OptionsDialog & switch ID -> EN
        _switch_language_via_settings_save(app, "English")

        # Release blocking modal & pump queued completion dialog
        app._blocking_modal_depth = 0
        app._pump_complete_queue()
        app.root.update()

        # 1. Active DownloadProgressDialog refreshed in EN
        assert prog.status_badge.cget("text") == i18n.tr("prog_status_receiving", lang="en")
        assert prog.lbl_tab1.cget("text") == "Status"
        assert prog.lbl_tab2.cget("text") == "Speed limit"
        assert prog.lbl_tab3.cget("text") == "When done"
        assert prog.btn_cancel.cget("text") == "Cancel"
        assert prog.conn_table._headers == ("NAME", "PROGRESS", "SIZE", "STATUS")
        assert prog.lbl_resume_label.cget("text") == i18n.tr("prog_resume_label", lang="en")
        assert prog.resume_badge.cget("text") == "Yes"

        # 2. Queued DownloadCompleteDialog opened in EN
        assert app._complete_dialog is not None
        cdlg = app._complete_dialog
        assert cdlg.top.title() == i18n.tr("complete_title", lang="en")
        assert cdlg.lbl_header.cget("text") == i18n.tr("complete_header", lang="en")
        assert cdlg.btn_open.cget("text") == "Open file"
        assert cdlg.btn_folder.cget("text") == "Open folder"

        # 3. Switching back EN -> ID via Settings Save also translates open DownloadCompleteDialog & ProgressDialog
        _switch_language_via_settings_save(app, "Bahasa Indonesia")
        assert cdlg.top.title() == i18n.tr("complete_title", lang="id")
        assert cdlg.btn_open.cget("text") == "Buka berkas"
        assert prog.lbl_tab2.cget("text") == "Batas kecepatan"
        assert prog.btn_cancel.cget("text") == "Batal"

        # 4. Open OptionsDialog in ID and verify ALL its widgets, title bar, and tooltips scan cleanly
        app.open_options_dialog()
        od_open, _ = _find_open_options_dialog(app)
        app.root.update()
        stale_with_opt = _find_stale_strings_in_app(app, "id")
        assert stale_with_opt == [], f"Stale English UI/tooltip/title items with OptionsDialog open: {stale_with_opt}"
        od_open._on_cancel()
        app.root.update()

        cdlg.close()
        prog.close()

        # 5. Newly opened AddUrlDialog / DownloadInfoDialog after switching to EN uses EN
        _switch_language_via_settings_save(app, "English")
        add_dlg = AddUrlDialog(app.root)
        info_dlg = DownloadInfoDialog(
            app.root,
            url="https://example.com/archive.zip",
            title="archive.zip",
            probed_size=4096,
            category="Berkas Terkompresi",
        )
        app.root.update()
        assert add_dlg.top.title() == i18n.tr("dlg_add_title", lang="en")
        assert info_dlg.top.title() == "New download"
        assert info_dlg.cat_var.get() == "Compressed"
        stale_new = _find_stale_strings_in_app(app, "en")
        assert stale_new == [], f"Stale Indonesian items on AddUrlDialog/DownloadInfoDialog: {stale_new}"
        add_dlg.top.destroy()
        info_dlg.top.destroy()
    finally:
        _destroy_app(root, app)


def test_e2e_details_panel_and_resize_overlay_active_during_language_switch(tmp_path):
    """(f) Switching language with DetailsPanel open (single + multi) and ResizeOverlay active updates all canvas/panel items."""
    root, app = _create_app(str(tmp_path), "id")
    try:
        tid1 = app.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        t1 = app.queue.get_task(tid1)
        t1.total_bytes = 8 * 1024 * 1024
        t1.bytes_downloaded = 2 * 1024 * 1024
        t1.status = TaskStatus.PAUSED

        tid2 = app.queue.add_task("https://example.com/broken.bin", str(tmp_path / "broken.bin"))
        t2 = app.queue.get_task(tid2)
        t2.total_bytes = 4 * 1024 * 1024
        t2.status = TaskStatus.FAILED

        app._tick_ui()
        app.tree.selection_set(tid1)
        app._sync_contextual_toolbar(allow_animate=False)
        app.root.update()

        ov = app._resize_overlay
        ov.begin_or_update(1120, 680)
        assert ov.active

        # Switch ID -> EN while DetailsPanel (single) and ResizeOverlay are both live!
        _switch_language_via_settings_save(app, "English")
        app.root.update()

        assert ov.active
        assert app.details_panel.get_snapshot()["hdr_title"] == "DETAILS"
        stale = _find_stale_strings_in_app(app, "en")
        assert stale == [], f"Stale Indonesian items with active ResizeOverlay & single DetailsPanel: {stale}"

        # Select both tasks (DetailsPanel multi mode) while ResizeOverlay is active, then switch EN -> ID
        app.tree.selection_set(tid1, tid2)
        app._sync_contextual_toolbar(allow_animate=False)
        app.root.update()
        _switch_language_via_settings_save(app, "Bahasa Indonesia")
        app.root.update()

        assert app.details_panel.get_snapshot()["mode"] == "multi"
        assert app.details_panel.get_snapshot()["hdr_title"] == "DETAIL"
        stale_back = _find_stale_strings_in_app(app, "id")
        assert stale_back == [], f"Stale English items with active ResizeOverlay & multi DetailsPanel: {stale_back}"

        ov.finish(restore_ui=True)
    finally:
        _destroy_app(root, app)


def test_e2e_apply_language_component_error_isolation(tmp_path, caplog):
    """If refreshing one UI component raises inside apply_language, it is logged and other components still update."""
    root, app = _create_app(str(tmp_path), "id")
    try:
        with patch.object(app.stat_bar, "refresh_labels", side_effect=RuntimeError("simulated strip failure")):
            with caplog.at_level(logging.ERROR):
                _switch_language_via_settings_save(app, "English")

        assert app._active_lang == "en"
        assert "transfer_strip" in caplog.text
        assert app.menubar.entrycget(0, "label") == "Tasks"
        assert app.sidebar_items["all"].raw_text == "All downloads"
        assert app.tree.heading("name", "text") == "Name"
    finally:
        _destroy_app(root, app)


# ---------------------------------------------------------------------------
# Stage S2b Step 5: Real-app E2E tests for all visible application Settings
# ---------------------------------------------------------------------------


def _apply_options_via_real_ui(app: JPDApp, mutator):
    app.open_options_dialog()
    od, _ = _find_open_options_dialog(app)
    buttons: list[RoundedButton] = []

    def walk(w: tk.Misc):
        if isinstance(w, RoundedButton):
            buttons.append(w)
        for ch in w.winfo_children():
            walk(ch)

    walk(od.top)
    mutator(od)
    save_btn = next(b for b in buttons if b.text in ("Simpan", "Save"))
    save_btn.command()
    app.root.update()


def _set_switch_via_real_ui(od: OptionsDialog, var: tk.BooleanVar, target: bool):
    switches: list[GlassSwitch] = []

    def walk(w: tk.Misc):
        if isinstance(w, GlassSwitch):
            switches.append(w)
        for ch in w.winfo_children():
            walk(ch)

    walk(od.top)
    sw = next(s for s in switches if getattr(s, "_var", None) is var)
    if sw.get() != bool(target):
        sw._on_click(None)
    od.top.update()


def test_e2e_setting_reduced_motion(tmp_path, monkeypatch):
    """Reduce motion toggled via real OptionsDialog Save controls real animation timers in main window and dialogs."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    root, app = _create_app(str(tmp_path), "en")
    try:
        tid = app.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        t = app.queue.get_task(tid)
        t.total_bytes = 1000
        t.bytes_downloaded = 500
        t.status = TaskStatus.DOWNLOADING
        app._tick_ui()
        app.root.update()

        # 1. With reduced_motion=False: sidebar slide, details slide, table shimmer, and dialog shimmer animate
        assert app.tree._shimmer_timer_id is not None
        phase_before = app.tree._shimmer_phase
        deadline = time.perf_counter() + 1.5
        while time.perf_counter() < deadline:
            app.root.update()
            if app.tree._shimmer_phase != phase_before:
                break
            time.sleep(0.015)
        assert app.tree._shimmer_phase != phase_before

        app.tree.selection_set(tid)
        app.root.update()
        assert app._details_slide_after_id is not None
        settle_dl = time.perf_counter() + 1.0
        while time.perf_counter() < settle_dl and app._details_slide_after_id is not None:
            app.root.update()
            time.sleep(0.01)

        app.toggle_sidebar()
        assert app._sidebar_anim_id is not None
        settle_sb = time.perf_counter() + 1.0
        while time.perf_counter() < settle_sb and app._sidebar_anim_id is not None:
            app.root.update()
            time.sleep(0.01)
        assert app.sidebar_visible is False
        app.toggle_sidebar()
        settle_sb2 = time.perf_counter() + 1.0
        while time.perf_counter() < settle_sb2 and app._sidebar_anim_id is not None:
            app.root.update()
            time.sleep(0.01)
        assert app.sidebar_visible is True
        app.root.update()

        dlg_anim = DownloadInfoDialog(
            app.root,
            url="https://example.com/movie.mp4",
            title="movie.mp4",
            probed_size=0,
            is_probing=True,
        )
        dlg_phase0 = dlg_anim._shimmer_phase
        assert dlg_anim._shimmer_after_id is not None
        sh_dl = time.perf_counter() + 0.4
        while time.perf_counter() < sh_dl:
            app.root.update()
            if dlg_anim._shimmer_phase != dlg_phase0:
                break
            time.sleep(0.012)
        assert dlg_anim._shimmer_phase != dlg_phase0
        dlg_anim.top.destroy()

        # 2. Switch reduced_motion=True via real OptionsDialog Save -> zero timers, instant sync, static shimmer phase 0.48
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_reduced_motion_var, True))
        assert is_reduced_motion() is True

        app.toggle_sidebar()
        app.root.update()
        assert getattr(app, "_sidebar_anim_id", None) is None
        assert app.sidebar_visible is False

        app.tree.selection_clear()
        app.root.update()
        assert app._details_slide_after_id is None
        assert app.details_panel.cur_width == 0

        dlg_static = DownloadInfoDialog(
            app.root,
            url="https://example.com/movie.mp4",
            title="movie.mp4",
            probed_size=0,
            is_probing=True,
        )
        assert dlg_static._shimmer_after_id is None
        dlg_static.top.destroy()

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_reduced_motion_var, False))
        assert is_reduced_motion() is False
    finally:
        _destroy_app(root, app)


def test_e2e_setting_opaque_mode(tmp_path):
    """Opaque mode toggled via real OptionsDialog Save produces measurable pixel changes in main window and dialogs."""
    from PIL import ImageChops

    root, app = _create_app(str(tmp_path), "en")
    try:
        tid = app.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        app.queue.get_task(tid).status = TaskStatus.PAUSED
        app._tick_ui()
        app.tree.selection_set(tid)
        app._sync_contextual_toolbar(allow_animate=False)
        app.root.update()

        img_main_glass = _capture_client_printwindow(app.root)
        mesh_glass = AmbientMeshEngine.get_shared().get_mesh_image()
        dlg_glass = AddUrlDialog(app.root)
        app.root.update()
        img_dlg_glass = _capture_client_printwindow(dlg_glass.top)
        pal_glass = modal_surface_palette()
        dlg_glass.top.destroy()

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_opaque_mode_var, True))
        assert is_opaque_mode() is True
        assert app.stat_bar._cache_key[-1] is True
        assert app.storage_card._card_cache_key[-2] is True
        assert app.details_panel._panel_cache_key[-1] is True
        assert app.tree._viewport_glass_key is not None and app.tree._viewport_glass_key[-1] is True

        app.root.update()
        img_main_opaque = _capture_client_printwindow(app.root)
        mesh_opaque = AmbientMeshEngine.get_shared().get_mesh_image()
        dlg_opaque = AddUrlDialog(app.root)
        app.root.update()
        img_dlg_opaque = _capture_client_printwindow(dlg_opaque.top)
        pal_opaque = modal_surface_palette()
        dlg_opaque.top.destroy()

        # Verify measurable RGB pixel differences across rendered PrintWindow frames & uniform opaque mesh
        main_diff = ImageChops.difference(img_main_glass, img_main_opaque)
        main_changed = sum(1 for b in main_diff.convert("L").tobytes() if b > 0)
        dlg_diff = ImageChops.difference(img_dlg_glass, img_dlg_opaque)
        dlg_changed = sum(1 for b in dlg_diff.convert("L").tobytes() if b > 0)
        assert main_changed > 5000, f"Expected real rendered pixel change in main window, got {main_changed}"
        assert dlg_changed > 500, f"Expected real rendered pixel change in dialog, got {dlg_changed}"
        assert pal_glass != pal_opaque
        assert mesh_glass.getextrema()[:3] != mesh_opaque.getextrema()[:3]
        assert all(lo == hi for lo, hi in mesh_opaque.getextrema()[:3])

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_opaque_mode_var, False))
        assert is_opaque_mode() is False
        assert app.stat_bar._cache_key[-1] is False
        assert app.details_panel._panel_cache_key[-1] is False
    finally:
        _destroy_app(root, app)


def test_e2e_setting_minimize_to_tray(tmp_path):
    """Minimize to tray toggled via real OptionsDialog Save governs real _on_close window withdraw vs real quit_app."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_close_tray_var, True))
        app._on_close()
        app.root.update()
        assert app.root.state() == "withdrawn"
        assert app.server is not None

        app.restore_from_tray()
        app.root.update()
        assert app.root.state() != "withdrawn"
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_close_tray_var, False))
        app._on_close()
        try:
            exists = bool(app.root.winfo_exists())
        except tk.TclError:
            exists = False
        assert not exists
        assert app.server is None
    finally:
        _destroy_app(root, app)


def test_e2e_setting_start_minimized(tmp_path):
    """Start minimized saved via real OptionsDialog controls initial mapped/withdrawn state of newly launched JPDApp."""
    root1, app1 = _create_app(str(tmp_path), "en")
    try:
        _apply_options_via_real_ui(app1, lambda od: _set_switch_via_real_ui(od, od.cb_start_minimized_var, True))
    finally:
        _destroy_app(root1, app1)

    settings._load()
    root2 = tk.Tk()
    app2 = JPDApp(root2)
    try:
        root2.update()
        assert root2.state() == "withdrawn"
        assert root2.winfo_viewable() == 0
        _apply_options_via_real_ui(app2, lambda od: _set_switch_via_real_ui(od, od.cb_start_minimized_var, False))
    finally:
        _destroy_app(root2, app2)

    settings._load()
    root3 = tk.Tk()
    app3 = JPDApp(root3)
    try:
        root3.update()
        assert root3.state() != "withdrawn"
        assert root3.winfo_viewable() == 1
    finally:
        _destroy_app(root3, app3)


def test_e2e_setting_play_sound_on_complete(tmp_path):
    """Play sound toggled via real OptionsDialog Save controls MessageBeep (OS audio boundary stubbed)."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        f = tmp_path / "a.bin"
        f.write_bytes(b"ok")
        tid = app.queue.add_task("https://example.com/a.bin", str(f))
        t = app.queue.get_task(tid)
        t.status = TaskStatus.COMPLETED
        t.total_bytes = 2

        _apply_options_via_real_ui(
            app,
            lambda od: (
                _set_switch_via_real_ui(od, od.cb_sound_var, True),
                _set_switch_via_real_ui(od, od.cb_show_complete_var, False),
            ),
        )
        with patch("winsound.MessageBeep") as mock_beep:
            app._on_download_complete(t)
            app.root.update()
            assert mock_beep.called

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_sound_var, False))
        with patch("winsound.MessageBeep") as mock_beep:
            app._on_download_complete(t)
            app.root.update()
            assert not mock_beep.called
    finally:
        _destroy_app(root, app)


def test_e2e_setting_confirm_on_delete(tmp_path):
    """Confirm on delete toggled via real OptionsDialog Save controls confirmation prompt and queue deletion."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        fpath = tmp_path / "movie.mp4"
        fpath.write_bytes(b"media")
        tid = app.queue.add_task("https://example.com/movie.mp4", str(fpath))
        app._tick_ui()
        app.tree.selection_set(tid)

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_confirm_del_var, True))
        with patch("jpd_gui.app.messagebox.askyesno", return_value=False) as mock_ask:
            app.delete_selected()
            assert mock_ask.called
            assert "Remove the selected download" in str(mock_ask.call_args.args[1])
            assert app.queue.get_task(tid) is not None
            assert fpath.exists()

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_confirm_del_var, False))
        with patch("jpd_gui.app.messagebox.askyesno") as mock_ask2:
            app.delete_selected()
            assert not mock_ask2.called
            assert app.queue.get_task(tid) is None
    finally:
        _destroy_app(root, app)


def test_e2e_setting_show_complete_dialog(tmp_path):
    """Show complete dialog toggled via real OptionsDialog Save controls live DownloadCompleteDialog Toplevel creation."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        f = tmp_path / "done2.bin"
        f.write_bytes(b"ok")
        tid = app.queue.add_task("https://example.com/done2.bin", str(f))
        t = app.queue.get_task(tid)
        t.status = TaskStatus.COMPLETED
        t.total_bytes = 2

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_show_complete_var, False))
        app._on_download_complete(t)
        app.root.update()
        assert app._complete_dialog is None
        assert app._complete_queue == []
        assert not [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_show_complete_var, True))
        app._on_download_complete(t)
        app.root.update()
        assert app._complete_dialog is not None
        assert app._complete_dialog.top.winfo_exists()
        assert app._complete_dialog.lbl_name.cget("text") == "done2.bin"
    finally:
        _destroy_app(root, app)


def test_e2e_setting_category_folders(tmp_path):
    """Category folders saved via real OptionsDialog write actual downloaded files into the configured disk folder."""
    payload = b"VIDEO-BYTES-" * 1024
    srv, th, _stats, _lock = _start_local_range_server(payload)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), "en")
    try:
        custom_gen = str(tmp_path / "CustomGen")
        custom_vid = str(tmp_path / "CustomVid")
        os.makedirs(custom_gen, exist_ok=True)
        os.makedirs(custom_vid, exist_ok=True)

        def edit_folders(od: OptionsDialog):
            od.select_tab("save_to", move_focus=False)
            od.cat_path_vars["Umum"].set(custom_gen)
            od.cat_path_vars["Video"].set(custom_vid)
            _set_switch_via_real_ui(od, od.cb_show_complete_var, False)

        _apply_options_via_real_ui(app, edit_folders)

        assert settings.get_category_path("General") == os.path.abspath(custom_gen)
        assert settings.get_category_path("Umum") == os.path.abspath(custom_gen)
        assert settings.get_category_path("Video") == os.path.abspath(custom_vid)
        assert app.storage_card._display_path.endswith("/CustomGen")

        url = f"http://127.0.0.1:{port}/clip.mp4"
        app._show_download_info_for_url(url)
        tops = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert tops
        info_top = tops[-1]
        dlg = next(
            obj for obj in gc.get_objects()
            if isinstance(obj, DownloadInfoDialog) and getattr(obj, "top", None) is info_top
        )
        assert dlg.cat_folder == os.path.abspath(custom_vid)
        resolved_out = dlg.resolved_output_path()
        dlg.btn_start.command()
        app.root.update()

        expected_file = tmp_path / "CustomVid" / "clip.mp4"
        deadline = time.perf_counter() + 10.0
        while time.perf_counter() < deadline:
            app.root.update()
            tasks = [t for t in app.queue.list_tasks() if t.url == url]
            if tasks and tasks[0].status == TaskStatus.COMPLETED and expected_file.exists():
                pd = app.progress_dialogs.get(tasks[0].task_id)
                if pd is None or not pd.top.winfo_exists():
                    break
            time.sleep(0.02)

        assert expected_file.exists(), (
            f"Download did not write to saved Video category folder (resolved={resolved_out}, "
            f"stats={_stats}, btn_state={getattr(dlg.btn_start, 'state', None)}, "
            f"tasks={[(t.status, t.bytes_downloaded, t.output_path, getattr(t, 'error', '')) for t in app.queue.list_tasks()]})"
        )
        assert expected_file.read_bytes() == payload
        for pd in list(app.progress_dialogs.values()):
            pd.close()
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=1.5)


def test_e2e_setting_max_parallel_connections(tmp_path):
    """Max parallel connections (8/16/24) saved via real OptionsDialog executes concurrent Range requests on a >=5.1MB HTTP payload."""
    payload = (b"JPD-RANGE-5MB-" * 400_000)[: 5 * 1024 * 1024 + 128 * 1024]
    expected_sha = hashlib.sha256(payload).hexdigest()
    srv, th, stats, lock = _start_local_range_server(payload, hold_range_s=0.95)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), "en")
    try:
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_show_complete_var, False))

        for target_conns in (8, 16, 24):
            def select_conns(od: OptionsDialog, val_str=str(target_conns)):
                od.select_tab("connection", move_focus=False)
                od.conn_selector.select(val_str)

            _apply_options_via_real_ui(app, select_conns)
            assert settings.get_max_connections() == target_conns

            with lock:
                stats["active_conns"] = 0
                stats["peak_concurrent"] = 0
                stats["range_requests"] = []

            url = f"http://127.0.0.1:{port}/bundle_{target_conns}.bin"
            app.start_download(url, str(tmp_path))

            out_file = tmp_path / f"bundle_{target_conns}.bin"
            deadline = time.perf_counter() + 25.0
            while time.perf_counter() < deadline:
                app.root.update()
                tasks = [t for t in app.queue.list_tasks() if t.url == url]
                if tasks and tasks[0].status == TaskStatus.COMPLETED and out_file.exists():
                    pd = app.progress_dialogs.get(tasks[0].task_id)
                    if pd is None or not pd.top.winfo_exists():
                        break
                time.sleep(0.02)
            # Let worker thread exit cleanly after posting completion callback (monotonic deadline)
            exit_deadline = time.monotonic() + 2.0
            while time.monotonic() < exit_deadline:
                app._drain_main_callbacks()
                app.root.update()
                tasks_chk = [t for t in app.queue.list_tasks() if t.url == url]
                if tasks_chk and tasks_chk[0].task_id not in app.active_threads:
                    app._drain_main_callbacks()
                    app.root.update()
                    break
                time.sleep(0.02)

            tasks = [t for t in app.queue.list_tasks() if t.url == url]
            assert tasks and tasks[0].status == TaskStatus.COMPLETED, f"Download for {target_conns} parts did not finish"
            assert out_file.exists()
            assert hashlib.sha256(out_file.read_bytes()).hexdigest() == expected_sha
            assert len(stats["range_requests"]) == target_conns  # type: ignore[arg-type]
            assert int(stats["peak_concurrent"]) == target_conns
            for pd in list(app.progress_dialogs.values()):
                pd.close()
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=1.5)


@pytest.mark.skipif(sys.platform != "win32" or winreg is None, reason="Windows HKCU registry integration test")
def test_e2e_setting_launch_on_windows_startup(tmp_path, monkeypatch):
    """Launch on Windows startup toggled via real OptionsDialog writes/deletes real HKCU Run value with --autostart."""
    test_subkey = rf"Software\JustPressDownload_E2E_Test_{os.getpid()}"
    key_handle = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_ALL_ACCESS)
    winreg.CloseKey(key_handle)
    monkeypatch.setattr(settings_mod, "REG_RUN_KEY", test_subkey)

    root, app = _create_app(str(tmp_path), "en")
    try:
        # 1. Enable via real OptionsDialog Save -> writes valid EXE command + --autostart in real HKCU subkey
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_startup_var, True))
        assert settings.get_autorun_startup() is True
        assert get_windows_startup_status() is True

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_READ) as k:
            val, reg_type = winreg.QueryValueEx(k, settings_mod.APP_RUN_NAME)
        import shlex

        assert reg_type == winreg.REG_SZ
        assert val.endswith(" --autostart")
        parts = [p.strip('"') for p in shlex.split(val, posix=False)]
        assert parts[-1] == "--autostart"
        exe_part = parts[0]
        assert os.path.isabs(exe_part)
        assert exe_part.lower().endswith(".exe")
        assert os.path.exists(exe_part)
        if len(parts) == 3:
            # Clean source checkout / CI runner without prebuilt dist/JustPressDownload.exe
            script_part = parts[1]
            assert os.path.isabs(script_part)
            assert script_part.lower().endswith("main_app.py")
            assert os.path.exists(script_part)
        else:
            assert len(parts) == 2
            assert os.path.basename(exe_part).lower() == "justpressdownload.exe"

        # 2. Disable via real OptionsDialog Save -> removes registry value cleanly
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_startup_var, False))
        assert settings.get_autorun_startup() is False
        assert get_windows_startup_status() is False

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_READ) as k:
            with pytest.raises(FileNotFoundError):
                winreg.QueryValueEx(k, settings_mod.APP_RUN_NAME)
    finally:
        _destroy_app(root, app)
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_subkey)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Stage S3 & Tk GC Verification E2E Tests
# ---------------------------------------------------------------------------


def test_threadsafe_tk_gc_contract(tmp_path):
    """Proves bounded deferred Tk GC queue, off-thread no-op drain, failure isolation, tray/stop/destroy drains."""
    from PIL import Image, ImageTk
    from jpd_gui import theme as theme_mod

    theme_mod.drain_deferred_tk_gc()

    # 1. Queue capacity is bounded (maxlen=4096) and never grows unboundedly
    executed = []
    with theme_mod._DEFERRED_TK_GC_LOCK:
        theme_mod._DEFERRED_TK_GC_ACTIONS.clear()
        for i in range(5000):
            theme_mod._DEFERRED_TK_GC_ACTIONS.append(lambda idx=i: executed.append(idx))
        assert len(theme_mod._DEFERRED_TK_GC_ACTIONS) == 4096
    drained_count = theme_mod.drain_deferred_tk_gc()
    assert drained_count == 4096
    assert len(executed) == 4096

    # 2. Failure of one cleanup callback does not abort draining remaining items
    seq = []
    with theme_mod._DEFERRED_TK_GC_LOCK:
        theme_mod._DEFERRED_TK_GC_ACTIONS.append(lambda: seq.append("first"))
        theme_mod._DEFERRED_TK_GC_ACTIONS.append(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        theme_mod._DEFERRED_TK_GC_ACTIONS.append(lambda: seq.append("third"))
    assert theme_mod.drain_deferred_tk_gc() == 3
    assert seq == ["first", "third"]

    # 3. Calling drain_deferred_tk_gc() from non-main thread is a safe no-op; main-thread __del__ is immediate
    off_thread_res = []
    with theme_mod._DEFERRED_TK_GC_LOCK:
        theme_mod._DEFERRED_TK_GC_ACTIONS.append(lambda: seq.append("kept_for_main"))

    th_off = threading.Thread(target=lambda: off_thread_res.append(theme_mod.drain_deferred_tk_gc()))
    th_off.start()
    th_off.join(timeout=2.0)
    assert off_thread_res == [0]
    assert len(theme_mod._DEFERRED_TK_GC_ACTIONS) == 1

    root, app = _create_app(str(tmp_path), "en")
    try:
        # Drains pending item cleanly when minimized to tray (even with _tick_ui stopped)
        if app._tick_ui_id is not None:
            app.root.after_cancel(app._tick_ui_id)
            app._tick_ui_id = None
        tray_seq = []
        with theme_mod._DEFERRED_TK_GC_LOCK:
            theme_mod._DEFERRED_TK_GC_ACTIONS.append(lambda: tray_seq.append("tray_drained"))
        app.minimize_to_tray()
        app.root.update()
        assert app.root.state() == "withdrawn"
        assert tray_seq == ["tray_drained"]

        # Main-thread deletion runs immediately without queueing into _DEFERRED_TK_GC_ACTIONS
        before_q = len(theme_mod._DEFERRED_TK_GC_ACTIONS)
        img = ImageTk.PhotoImage(Image.new("RGBA", (8, 8), (10, 20, 30, 255)), master=root)
        var = tk.BooleanVar(master=root, value=True)
        del img
        del var
        gc.collect()
        assert len(theme_mod._DEFERRED_TK_GC_ACTIONS) == before_q

        # Off-thread PhotoImage/Variable deletion queues safely instead of deadlocking Tcl, and drains on destroy even with _tick_ui stopped
        img_bg = ImageTk.PhotoImage(Image.new("RGBA", (8, 8), (40, 50, 60, 255)), master=root)
        var_bg = tk.BooleanVar(master=root, value=False)
        holder = [img_bg, var_bg]
        del img_bg, var_bg

        def _drop_off_thread():
            holder.clear()
            gc.collect()

        t_drop = threading.Thread(target=_drop_off_thread)
        t_drop.start()
        t_drop.join(timeout=3.0)
        assert not t_drop.is_alive(), "Worker thread deadlocked during PhotoImage/Variable __del__"
        assert len(theme_mod._DEFERRED_TK_GC_ACTIONS) >= 1
    finally:
        _destroy_app(root, app)
    assert len(theme_mod._DEFERRED_TK_GC_ACTIONS) == 0


def test_e2e_shutdown_flushes_or_discards_pending_main_callbacks(tmp_path):
    """Pending main-thread UI callbacks are safely discarded on quit_app while essential cleanup runs cleanly."""
    root, app = _create_app(str(tmp_path), "en")
    seen = []
    try:
        with app._main_cb_lock:
            app._main_cb_queue.append((lambda: seen.append("ui_modal"), True))
            app._main_cb_queue.append((lambda: seen.append("state_cleanup"), False))
        app.quit_app()
        assert app._shutting_down is True
        assert seen == ["state_cleanup"]
        with app._main_cb_lock:
            assert len(app._main_cb_queue) == 0
    finally:
        _destroy_app(root, app)


def test_e2e_single_instance_options_dialog_and_close_paths(tmp_path):
    """Opening OptionsDialog via button, menubar, Ctrl+, shortcut, or sidebar reuses single instance and clears on every close path."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        # 1. Open via Settings gear button -> single instance created
        app.btn_opts.command()
        app.root.update()
        od1, top1 = _find_open_options_dialog(app)
        assert app._options_dialog is od1

        # 2. Trigger via Menubar Options command -> reuses same dialog without spawning a second Toplevel
        downloads_menu_idx = app.menubar.index("Downloads")
        sub_path = app.menubar.entrycget(downloads_menu_idx, "menu")
        downloads_menu = app.root.nametowidget(sub_path)
        downloads_menu.invoke(downloads_menu.index("end"))
        app.root.update()
        tops = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]
        assert len(tops) == 1
        assert tops[0] is top1
        assert app._options_dialog is od1

        # 3. Trigger via Ctrl+, keyboard shortcut -> still single instance
        app.root.event_generate("<Control-comma>")
        app.root.update()
        assert len([w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]) == 1
        assert app._options_dialog is od1

        # 4. Trigger with category via sidebar double-click -> reuses single dialog and switches to save_to tab
        app._on_sidebar_item_double_click("video")
        app.root.update()
        assert len([w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)]) == 1
        assert app._options_dialog is od1
        assert od1._active_tab == "save_to"

        # Ensure 40ms modal _focus_first_widget fires before closing, then verify Cancel clears ref & restores shortcut focus
        time.sleep(0.06)
        app.root.update()
        od1._on_cancel()
        app.root.update()
        assert app._options_dialog is None

        # Reopen via Ctrl+, shortcut -> close via Escape
        app.root.event_generate("<Control-comma>")
        app.root.update()
        od2, top2 = _find_open_options_dialog(app)
        assert app._options_dialog is od2
        od2._handle_escape()
        app.root.update()
        assert app._options_dialog is None

        # Reopen via menubar -> close via WM_DELETE_WINDOW ("X")
        downloads_menu.invoke(downloads_menu.index("end"))
        app.root.update()
        od3, _top3 = _find_open_options_dialog(app)
        od3._on_cancel()
        app.root.update()
        assert app._options_dialog is None

        # Reopen via gear button -> close via Save button click
        app.btn_opts.command()
        app.root.update()
        od4, _top4 = _find_open_options_dialog(app)
        buttons = []
        def walk_btns(w: tk.Misc):
            if isinstance(w, RoundedButton):
                buttons.append(w)
            for ch in w.winfo_children():
                walk_btns(ch)
        walk_btns(od4.top)
        next(b for b in buttons if b.text in ("Save", "Simpan")).command()
        app.root.update()
        assert app._options_dialog is None

        # Reopen and destroy directly -> <Destroy> clears reference cleanly
        od5 = app.open_options_dialog()
        app.root.update()
        od5.top.destroy()
        app.root.update()
        assert app._options_dialog is None
    finally:
        _destroy_app(root, app)


def test_e2e_add_url_new_download_start_to_complete(tmp_path):
    """Real full flow: Add URL button -> AddUrlDialog -> New download dialog -> Start -> HTTP write -> Complete dialog -> Clear finished."""
    payload = b"DEMO-MP4-REAL-FLOW-" * 1024
    srv, th, _stats, _lock = _start_local_range_server(payload)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), "en")
    try:
        app.root.clipboard_clear()
        app.root.update()

        # 1. Click Add URL toolbar button -> opens AddUrlDialog cleanly
        app.btn_add.command()
        app.root.update()
        add_top = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        add_dlg = next(
            o for o in gc.get_objects()
            if isinstance(o, AddUrlDialog) and getattr(o, "top", None) is add_top
        )
        url = f"http://127.0.0.1:{port}/demo.mp4"
        add_dlg.url_var.set(url)
        add_dlg.top.update()
        add_dlg.btn_ok.command()
        app.root.update()

        # 2. Real DownloadInfoDialog ("New download") opened -> click Start download
        info_top = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        info_dlg = next(
            o for o in gc.get_objects()
            if isinstance(o, DownloadInfoDialog) and getattr(o, "top", None) is info_top
        )
        out_path = info_dlg.resolved_output_path()
        assert out_path.endswith(os.path.join("demo.mp4"))
        info_dlg.btn_start.command()
        app.root.update()

        # 3. Wait until real HTTP download finishes & real DownloadCompleteDialog appears
        deadline = time.perf_counter() + 12.0
        while time.perf_counter() < deadline:
            app.root.update()
            if app._complete_dialog is not None and os.path.exists(out_path):
                break
            time.sleep(0.02)

        assert os.path.exists(out_path), "Downloaded file was not written to disk"
        assert open(out_path, "rb").read() == payload
        assert app._complete_dialog is not None
        assert app._complete_dialog.lbl_name.cget("text") == "demo.mp4"
        app._complete_dialog.close()
        app.root.update()

        # 4. Clear finished button removes task from queue/table while preserving file on disk
        assert len([t for t in app.queue.list_tasks() if t.url == url]) == 1
        app.btn_clean.command()
        app.root.update()
        assert not [t for t in app.queue.list_tasks() if t.url == url]
        assert os.path.exists(out_path)
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=1.5)


def test_e2e_cancel_from_new_download_leaves_clean_queue_and_disk(tmp_path):
    """Add URL -> New download -> Cancel leaves empty queue, zero HTTP GETs, and no disk artifacts."""
    payload = b"SHOULD-NOT-DOWNLOAD-" * 256
    srv, th, stats, _lock = _start_local_range_server(payload)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), "en")
    try:
        before_files = set(os.listdir(tmp_path))
        app.root.clipboard_clear()
        app.root.update()

        app.btn_add.command()
        app.root.update()
        add_top = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        add_dlg = next(
            o for o in gc.get_objects()
            if isinstance(o, AddUrlDialog) and getattr(o, "top", None) is add_top
        )
        url = f"http://127.0.0.1:{port}/cancelled_item.mp4"
        add_dlg.url_var.set(url)
        add_dlg.btn_ok.command()
        app.root.update()

        info_top = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        info_dlg = next(
            o for o in gc.get_objects()
            if isinstance(o, DownloadInfoDialog) and getattr(o, "top", None) is info_top
        )
        info_dlg.btn_cancel.command()
        app.root.update()

        assert [t for t in app.queue.list_tasks() if t.url == url] == []
        assert int(stats["total_gets"]) == 0
        assert set(os.listdir(tmp_path)) == before_files
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=1.5)


def test_e2e_synthetic_migration_via_real_app(tmp_path):
    """Real JPDApp reads synthetic legacy settings.json, migrates aliases with single backup, and downloads into migrated folder."""
    import glob
    import json

    mig_prog = tmp_path / "MigratedPrograms"
    old_dup = tmp_path / "OldProgramsDup"
    mig_prog.mkdir()
    old_dup.mkdir()
    now = time.time()
    os.utime(old_dup, (now - 100, now - 100))
    os.utime(mig_prog, (now, now))

    synthetic = {
        "language": "en",
        "legacy_custom_flag": "keep_me",
        "show_complete_dialog": False,
        "category_paths": {
            "Programs": str(old_dup),
            "Program": str(mig_prog),
            "General": str(tmp_path),
        },
    }
    cfg_dir = os.path.dirname(settings.config_path)
    os.makedirs(cfg_dir, exist_ok=True)
    with open(settings.config_path, "w", encoding="utf-8") as f:
        json.dump(synthetic, f, indent=2)

    settings.data = settings._load()
    payload = b"MZ-SETUP-BINARY-" * 512
    srv, th, _stats, _lock = _start_local_range_server(payload)
    port = srv.server_address[1]
    root = tk.Tk()
    root.geometry("1120x680+50+50")
    app = JPDApp(root)
    try:
        app.root.deiconify()
        app.root.update()

        backups = glob.glob(settings.config_path + ".bak-*")
        assert len(backups) == 1
        assert settings.data["settings_version"] == 1
        assert settings.data["legacy_custom_flag"] == "keep_me"
        assert settings.get_category_path("Program") == str(mig_prog)
        assert settings.get_category_path("Programs") == str(mig_prog)
        assert not getattr(app, "_corrupt_notice_backup", None)

        url = f"http://127.0.0.1:{port}/setup.exe"
        app.root.clipboard_clear()
        app.root.update()
        app._show_download_info_for_url(url)
        info_top = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        dlg = next(
            o for o in gc.get_objects()
            if isinstance(o, DownloadInfoDialog) and getattr(o, "top", None) is info_top
        )
        assert dlg.cat_folder == str(mig_prog)
        dlg.btn_start.command()
        app.root.update()

        expected = mig_prog / "setup.exe"
        deadline = time.perf_counter() + 10.0
        while time.perf_counter() < deadline:
            app.root.update()
            if expected.exists():
                tasks = [t for t in app.queue.list_tasks() if t.url == url]
                if tasks and tasks[0].status == TaskStatus.COMPLETED:
                    break
            time.sleep(0.02)
        assert expected.exists()
        assert expected.read_bytes() == payload
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=1.5)


def test_e2e_corrupt_settings_recovery_and_nonblocking_notice(tmp_path):
    """Corrupt settings.json backs up to .corrupt-<ts>, starts from defaults cleanly, shows non-blocking notice that localizes & dismisses."""
    import glob

    cfg_dir = os.path.dirname(settings.config_path)
    os.makedirs(cfg_dir, exist_ok=True)
    with open(settings.config_path, "w", encoding="utf-8") as f:
        f.write("{corrupt-json-content!!!")

    settings.data = settings._load()
    root = tk.Tk()
    root.geometry("1120x680+50+50")
    app = JPDApp(root)
    try:
        app.root.deiconify()
        app.root.update()

        corrupts = glob.glob(settings.config_path + ".corrupt-*")
        assert len(corrupts) == 1
        assert open(corrupts[0], encoding="utf-8").read() == "{corrupt-json-content!!!"
        assert app.lbl_settings_notice.winfo_ismapped()
        bak_name = os.path.basename(corrupts[0])
        assert bak_name in app.lbl_settings_notice.cget("text")
        assert settings.get_max_connections() == 8
        assert settings.get_language() == "id"

        # Switching language ID -> EN via Settings Save updates the visible notice too
        _switch_language_via_settings_save(app, "English")
        assert "Corrupt settings backed up" in app.lbl_settings_notice.cget("text")
        assert bak_name in app.lbl_settings_notice.cget("text")

        # Clicking the non-blocking notice dismisses it cleanly
        app._dismiss_settings_notice()
        app.root.update()
        assert not app.lbl_settings_notice.winfo_ismapped()
    finally:
        _destroy_app(root, app)


def test_e2e_setting_autoclose_progress_pending_c3(tmp_path):
    """Contract for autoclose_progress: False keeps DownloadProgressDialog open at 100%, True auto-closes (wired in c3)."""
    payload = b"AUTOCLOSE-DATA-" * 1024
    srv, th, _stats, _lock = _start_local_range_server(payload)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), "en")
    try:
        _apply_options_via_real_ui(
            app,
            lambda od: (
                _set_switch_via_real_ui(od, od.cb_autoclose_progress_var, False),
                _set_switch_via_real_ui(od, od.cb_show_complete_var, False),
            ),
        )
        url_keep = f"http://127.0.0.1:{port}/keep_open.bin"
        app._show_download_info_for_url(url_keep)
        info_top = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        dlg = next(
            o for o in gc.get_objects()
            if isinstance(o, DownloadInfoDialog) and getattr(o, "top", None) is info_top
        )
        dlg.btn_start.command()
        app.root.update()

        deadline = time.perf_counter() + 10.0
        tid = None
        while time.perf_counter() < deadline:
            app.root.update()
            tasks = [t for t in app.queue.list_tasks() if t.url == url_keep]
            if tasks:
                tid = tasks[0].task_id
                if tasks[0].status == TaskStatus.COMPLETED:
                    break
            time.sleep(0.02)

        assert tid is not None
        settle_deadline = time.monotonic() + 2.0
        while time.monotonic() < settle_deadline:
            app._drain_main_callbacks()
            app.root.update()
            if tid not in app.active_threads:
                app._drain_main_callbacks()
                app.root.update()
                break
            time.sleep(0.02)

        # Expect False => progress dialog stays open at 100% Completed (currently unconditionally closed in show_complete)
        prog = app.progress_dialogs.get(tid)
        assert prog is not None and prog.top.winfo_exists()

        # Expect True => progress dialog auto-closes upon 100% completion
        _apply_options_via_real_ui(
            app,
            lambda od: _set_switch_via_real_ui(od, od.cb_autoclose_progress_var, True),
        )
        url_close = f"http://127.0.0.1:{port}/auto_close.bin"
        app._show_download_info_for_url(url_close)
        info_top2 = [w for w in app.root.winfo_children() if isinstance(w, tk.Toplevel)][-1]
        dlg2 = next(
            o for o in gc.get_objects()
            if isinstance(o, DownloadInfoDialog) and getattr(o, "top", None) is info_top2
        )
        dlg2.btn_start.command()
        app.root.update()

        deadline2 = time.perf_counter() + 10.0
        tid2 = None
        while time.perf_counter() < deadline2:
            app.root.update()
            tasks2 = [t for t in app.queue.list_tasks() if t.url == url_close]
            if tasks2:
                tid2 = tasks2[0].task_id
                if tasks2[0].status == TaskStatus.COMPLETED:
                    break
            time.sleep(0.02)
        settle_deadline2 = time.monotonic() + 2.0
        while time.monotonic() < settle_deadline2:
            app._drain_main_callbacks()
            app.root.update()
            p_chk = app.progress_dialogs.get(tid2) if tid2 else None
            if (tid2 is None or tid2 not in app.active_threads) and (p_chk is None or not p_chk.top.winfo_exists()):
                app._drain_main_callbacks()
                app.root.update()
                break
            time.sleep(0.02)
        prog2 = app.progress_dialogs.get(tid2) if tid2 else None
        assert prog2 is None or not prog2.top.winfo_exists()
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=1.5)

