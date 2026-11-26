"""Real-application E2E tests for Stage S2b language switching via OptionsDialog Save.

Every test instantiates a real IDMGUIApp and drives language changes through the live
OptionsDialog UI controls and Save/Cancel/Escape actions (no stub _on_options_saved callbacks
or direct setter shortcuts for the primary Save flow).
"""
from __future__ import annotations

import gc
import logging
import os
import re
import tkinter as tk
from unittest.mock import MagicMock, patch

import pytest

from idm_gui import i18n
from idm_gui.app import IDMGUIApp
from idm_gui.dialog_widgets import GlassSelectBox, GlassSwitch
from idm_gui.dialogs import AddUrlDialog, DownloadCompleteDialog, DownloadInfoDialog, DownloadProgressDialog, OptionsDialog
from idm_gui.settings import settings
from idm_gui.theme import RoundedButton, is_opaque_mode, is_reduced_motion
from idm_scheduler.queue import TaskStatus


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
    "Bahasa Indonesia",
    "English",
    "Keluar (Exit)",
    "Video",
    "Status",
    "Format",
    "URL",
    "IPC :19900",
    "movie.mp4",
    "broken.bin",
    "https://example.com/movie.mp4",
    "https://example.com/broken.bin",
    "Downloads/General",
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


def _find_stale_strings_in_app(app: IDMGUIApp, target_lang: str) -> list[tuple[str, str, str]]:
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

    def walk_widget(w: tk.Misc, path: str):
        cname = w.__class__.__name__
        wpath = f"{path}/{cname}"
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
        tip = getattr(w, "tooltip_obj", None)
        if tip is not None and hasattr(tip, "text") and isinstance(tip.text, str):
            check_val(f"{wpath}.tooltip", tip.text)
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

    if getattr(app, "details_panel", None) is not None:
        walk_widget(app.details_panel, "details_panel")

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


def _find_open_options_dialog(app: IDMGUIApp) -> tuple[OptionsDialog, tk.Toplevel]:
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


def _switch_language_via_settings_save(app: IDMGUIApp, target_lang_label: str):
    app.open_options_dialog()
    od, _top = _find_open_options_dialog(app)
    buttons = _select_language_via_real_ui(od, target_lang_label)
    save_btn = next(b for b in buttons if b.text in ("Simpan", "Save"))
    save_btn.command()
    app.root.update()


def _create_app(tmp_dir: str, initial_lang: str) -> tuple[tk.Tk, IDMGUIApp]:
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
    app = IDMGUIApp(root)
    app.root.deiconify()
    app.root.update()
    return root, app


def _destroy_app(root: tk.Tk, app: IDMGUIApp):
    for tid in list(getattr(app, "progress_dialogs", {}).keys()):
        try:
            app.progress_dialogs[tid].close()
        except Exception:
            pass
    if getattr(app, "_complete_dialog", None) is not None:
        try:
            app._complete_dialog.close()
        except Exception:
            pass
    try:
        if getattr(app, "server", None):
            app.server.stop()
    except Exception:
        pass
    try:
        if getattr(app, "tray_icon", None):
            app.tray_icon.stop()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Stage S2b E2E Tests
# ---------------------------------------------------------------------------


def test_e2e_language_switch_id_to_en_and_en_to_id_via_real_settings_save(tmp_path):
    """(a, b) Real IDMGUIApp -> open_options_dialog -> real dropdown + Save works in BOTH directions with zero stale UI strings."""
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
    """(d) Language saved via OptionsDialog persists on disk and loads cleanly in a new IDMGUIApp instance."""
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
    app2 = IDMGUIApp(root2)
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

        cdlg.close()
        prog.close()

        # 4. Newly opened AddUrlDialog / DownloadInfoDialog after switching to EN uses EN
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


def _apply_options_via_real_ui(app: IDMGUIApp, mutator):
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


def test_e2e_setting_reduced_motion(tmp_path):
    """Reduce motion toggled via real OptionsDialog Save controls live sidebar motion & shimmer."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        tid = app.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        t = app.queue.get_task(tid)
        t.total_bytes = 1000
        t.bytes_downloaded = 500
        t.status = TaskStatus.DOWNLOADING
        app._tick_ui()
        app.root.update()

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_reduced_motion_var, True))
        assert is_reduced_motion() is True
        app.toggle_sidebar()
        app.root.update()
        assert getattr(app, "_sidebar_anim_id", None) is None
        assert app.sidebar_visible is False
        app.toggle_sidebar()
        app.root.update()

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_reduced_motion_var, False))
        assert is_reduced_motion() is False
    finally:
        _destroy_app(root, app)


def test_e2e_setting_opaque_mode(tmp_path):
    """Opaque mode toggled via real OptionsDialog Save invalidates & re-renders UI glass caches."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        tid = app.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        app.queue.get_task(tid).status = TaskStatus.PAUSED
        app._tick_ui()
        app.tree.selection_set(tid)
        app._sync_contextual_toolbar(allow_animate=False)
        app.root.update()

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_opaque_mode_var, True))
        assert is_opaque_mode() is True
        assert app.stat_bar._cache_key[-1] is True
        assert app.storage_card._card_cache_key[-2] is True
        assert app.details_panel._panel_cache_key[-1] is True
        assert app.tree._viewport_glass_key is not None and app.tree._viewport_glass_key[-1] is True

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_opaque_mode_var, False))
        assert is_opaque_mode() is False
        assert app.stat_bar._cache_key[-1] is False
        assert app.details_panel._panel_cache_key[-1] is False
    finally:
        _destroy_app(root, app)


def test_e2e_setting_minimize_to_tray(tmp_path):
    """Minimize to tray toggled via real OptionsDialog Save governs real _on_close behavior."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_close_tray_var, True))
        with patch.object(app, "quit_app") as mock_quit:
            app._on_close()
            assert app.root.state() == "withdrawn"
            assert not mock_quit.called

        app.restore_from_tray()
        app.root.update()
        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_close_tray_var, False))
        with patch.object(app, "quit_app") as mock_quit:
            app._on_close()
            assert mock_quit.called
    finally:
        _destroy_app(root, app)


def test_e2e_setting_start_minimized(tmp_path):
    """Start minimized saved via real OptionsDialog controls initial state of a newly launched IDMGUIApp."""
    root1, app1 = _create_app(str(tmp_path), "en")
    try:
        _apply_options_via_real_ui(app1, lambda od: _set_switch_via_real_ui(od, od.cb_start_minimized_var, True))
    finally:
        _destroy_app(root1, app1)

    settings._load()
    root2 = tk.Tk()
    app2 = IDMGUIApp(root2)
    try:
        root2.update()
        assert root2.state() == "withdrawn"
        _apply_options_via_real_ui(app2, lambda od: _set_switch_via_real_ui(od, od.cb_start_minimized_var, False))
    finally:
        _destroy_app(root2, app2)

    settings._load()
    root3 = tk.Tk()
    app3 = IDMGUIApp(root3)
    try:
        root3.update()
        assert root3.state() != "withdrawn"
    finally:
        _destroy_app(root3, app3)


def test_e2e_setting_play_sound_on_complete(tmp_path):
    """Play sound toggled via real OptionsDialog Save controls MessageBeep on completion."""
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
    """Confirm on delete toggled via real OptionsDialog Save controls confirmation prompt on deletion."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        tid = app.queue.add_task("https://example.com/movie.mp4", str(tmp_path / "movie.mp4"))
        app._tick_ui()
        app.tree.selection_set(tid)

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_confirm_del_var, True))
        with patch("idm_gui.app.messagebox.askyesno", return_value=False) as mock_ask:
            app.delete_selected()
            assert mock_ask.called
            assert app.queue.get_task(tid) is not None

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_confirm_del_var, False))
        with patch("idm_gui.app.messagebox.askyesno") as mock_ask2:
            app.delete_selected()
            assert not mock_ask2.called
            assert app.queue.get_task(tid) is None
    finally:
        _destroy_app(root, app)


def test_e2e_setting_show_complete_dialog(tmp_path):
    """Show complete dialog toggled via real OptionsDialog Save controls DownloadCompleteDialog popup."""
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

        _apply_options_via_real_ui(app, lambda od: _set_switch_via_real_ui(od, od.cb_show_complete_var, True))
        app._on_download_complete(t)
        app.root.update()
        assert app._complete_dialog is not None
    finally:
        _destroy_app(root, app)


def test_e2e_setting_category_folders(tmp_path):
    """Category folders saved via real OptionsDialog update storage card, canonical lookup, and DownloadInfoDialog."""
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

        _apply_options_via_real_ui(app, edit_folders)

        assert settings.get_category_path("General") == os.path.abspath(custom_gen)
        assert settings.get_category_path("Umum") == os.path.abspath(custom_gen)
        assert settings.get_category_path("Video") == os.path.abspath(custom_vid)
        assert app.storage_card._display_path.endswith("/CustomGen")

        dlg = DownloadInfoDialog(
            app.root,
            url="https://example.com/clip.mp4",
            title="clip.mp4",
            category=app._detect_category("https://example.com/clip.mp4", "clip.mp4"),
        )
        assert dlg.cat_folder == os.path.abspath(custom_vid)
        dlg.top.destroy()
    finally:
        _destroy_app(root, app)


def test_e2e_setting_max_parallel_connections(tmp_path):
    """Max parallel connections changed via real OptionsDialog segmented selector propagates to download engine."""
    root, app = _create_app(str(tmp_path), "en")
    try:
        def select_16(od: OptionsDialog):
            od.select_tab("connection", move_focus=False)
            od.conn_selector.select("16")

        _apply_options_via_real_ui(app, select_16)
        assert settings.get_max_connections() == 16

        tid = app.queue.add_task("https://example.com/iso.bin", str(tmp_path / "iso.bin"))
        app.queue.get_task(tid).status = TaskStatus.PAUSED

        spawned = []

        def fake_thread(*args, **kwargs):
            tgt = kwargs.get("target")
            if tgt:
                spawned.append(tgt)
            return MagicMock()

        with patch("idm_gui.app.threading.Thread", side_effect=fake_thread):
            app.resume_task_by_id(tid)
        assert spawned
        with patch.object(app.engine, "download", return_value=MagicMock(success=False, error="stop")) as mock_dl:
            spawned[0]()
            mock_dl.assert_called()
            assert mock_dl.call_args.kwargs.get("num_parts") == 16
    finally:
        _destroy_app(root, app)

