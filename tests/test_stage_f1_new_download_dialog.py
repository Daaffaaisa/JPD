import ctypes
import os
import sys
import threading
import tkinter as tk
from types import SimpleNamespace

import pytest

from idm_gui import dialogs as dialogs_mod
from idm_gui import dialog_widgets as dw_mod
from idm_gui.dialogs import DialogAction, DownloadInfoDialog, MAX_WINDOWS_PATH_LEN
from idm_gui.settings import settings


@pytest.fixture
def tk_root():
    settings.set_language("en")
    root = tk.Tk()
    root.geometry("960x680+120+80")
    root.update()
    yield root
    try:
        root.destroy()
    except Exception:
        pass
    settings.set_language("id")


def _click_widget(widget: tk.Widget, root: tk.Misc):
    widget.update_idletasks()
    cx = max(2, widget.winfo_width() // 2)
    cy = max(2, widget.winfo_height() // 2)
    widget.event_generate("<Enter>", x=cx, y=cy)
    widget.event_generate("<ButtonPress-1>", x=cx, y=cy)
    widget.event_generate("<ButtonRelease-1>", x=cx, y=cy)
    root.update()


def _send_tab(widget: tk.Widget, root: tk.Misc, backward: bool = False):
    widget.update_idletasks()
    widget.event_generate("<Shift-Tab>" if backward else "<Tab>")
    root.update()


def test_f1a_modal_centering_and_hidden_incomplete_controls(tk_root, tmp_path):
    settings.set_language("en")
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/files/archive.zip",
        title="archive.zip",
        category="Arsip",
        probed_size=12_345_678,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        # Incomplete backlog controls remain hidden
        assert dlg._desc_sec.winfo_ismapped() == 0
        assert dlg.btn_add_cat.winfo_ismapped() == 0
        # Copy link button and live "Will be saved as" are mapped
        assert dlg.btn_copy_link.winfo_ismapped() == 1
        assert dlg.lbl_will_save.winfo_ismapped() == 1

        # Modal centers inside parent geometry
        px, py = tk_root.winfo_rootx(), tk_root.winfo_rooty()
        pw, ph = tk_root.winfo_width(), tk_root.winfo_height()
        dx, dy = dlg.top.winfo_rootx(), dlg.top.winfo_rooty()
        dw, dh = dlg.top.winfo_width(), dlg.top.winfo_height()
        assert abs((px + pw // 2) - (dx + dw // 2)) < 40
        assert abs((py + ph // 2) - (dy + dh // 2)) < 50
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()


def test_f1a_readonly_link_ellipsis_copy_and_immutable_task_url(tk_root, tmp_path):
    settings.set_language("en")
    long_url = (
        "https://cdn.example.com/releases/2026/very/deep/nested/folder/"
        "archive_installer_v2.4.1_final_build.zip?token=abcdef1234567890"
    )
    actions = []
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url=long_url,
        title="archive_installer_v2.4.1_final_build.zip",
        category="Arsip",
        probed_size=4_200_000,
        default_folder=str(tmp_path),
        on_action=lambda a, u, p, c: actions.append((a, u, p, c)),
    )
    tk_root.update()
    try:
        # Link field is readonly & displays middle-ellipsis when unfocused
        assert str(dlg.url_entry.cget("state")) == "readonly"
        assert dlg.url == long_url
        assert "..." in dlg.url_entry.get()
        assert dlg.url_entry.get() != long_url

        # Focus link reveals full URL for selection/copy, without cyan edit focus ring
        dlg.url_entry.focus_set()
        dlg.top.update()
        assert dlg.url_entry.get() == long_url
        # Typing into readonly url_entry must NOT alter URL or displayed text
        dlg.url_entry.event_generate("<KeyPress-x>")
        dlg.url_entry.event_generate("<BackSpace>")
        dlg.top.update()
        assert dlg.url == long_url
        assert dlg.url_entry.get() == long_url

        # Ctrl+A + Ctrl+C copies the full URL
        tk_root.clipboard_clear()
        dlg.url_entry.event_generate("<Control-a>")
        dlg.url_entry.event_generate("<Control-c>")
        dlg.top.update()
        assert tk_root.clipboard_get() == long_url

        # Real click on btn_copy_link copies full URL and switches icon to checkmark
        tk_root.clipboard_clear()
        _click_widget(dlg.btn_copy_link, dlg.top)
        assert tk_root.clipboard_get() == long_url
        assert dlg.btn_copy_link.icon == "check"

        # Blur restores middle-ellipsis
        dlg.name_entry.focus_set()
        dlg.top.update()
        assert dlg.url_entry.get() != long_url

        # Rename base & start download: task.url stays 100% identical to initial URL
        dlg.name_var.set("renamed_archive")
        _click_widget(dlg.btn_start, dlg.top)
        assert len(actions) == 1
        act, out_url, out_path, _ = actions[0]
        assert act == DialogAction.START
        assert out_url == long_url
        assert out_path == os.path.join(dlg.resolved_folder(), "renamed_archive.zip")
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()


def test_f1a_rename_extension_locking_duplicate_different_stream_and_unknown_ext(tk_root, tmp_path):
    settings.set_language("en")

    # 1. Direct download: locked .mp4 suffix, Explorer base select-all, dup strip, custom extra dot
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/files/video.mp4",
        title="video.mp4",
        category="Video",
        probed_size=80_000_000,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        assert dlg.extension_locked is True
        assert dlg.locked_ext == ".mp4"
        assert dlg.ext_entry is None
        assert dlg.lbl_ext_suffix.cget("text") == ".mp4"
        assert dlg.name_var.get() == "video"
        assert dlg.top.focus_get() is dlg.name_entry
        assert dlg.name_entry.selection_get() == "video"

        # Typing duplicate .mp4 does not double-extend
        dlg.name_var.set("movie.mp4")
        dlg.top.update()
        assert dlg.resolved_filename() == "movie.mp4"
        dlg.path_entry.focus_set()
        dlg.top.update()
        assert dlg.name_var.get() == "movie"

        # Typing a different suffix treats it as part of base name without blocking error
        dlg.name_var.set("movie.final")
        dlg.top.update()
        assert dlg.resolved_filename() == "movie.final.mp4"
        assert str(dlg.btn_start.cget("state")) == "normal"
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()

    # 2. Stream HD (yt-dlp): locked .mp4 + "Estimated .mp4" hint
    dlg_stream = DownloadInfoDialog(
        parent=tk_root,
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Cool Video.mp4",
        category="Video",
        probed_size=0,
        is_probing=False,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        assert dlg_stream.extension_locked is True
        assert dlg_stream.locked_ext == ".mp4"
        assert dlg_stream._lbl_card_hint.winfo_ismapped() == 1
        assert "Estimated .mp4" in dlg_stream._lbl_card_hint.cget("text")
        dlg_stream.name_var.set("Clean Cut % 100")
        dlg_stream.top.update()
        assert dlg_stream.resolved_filename() == "Clean Cut % 100.mp4"
    finally:
        if dlg_stream.top.winfo_exists():
            dlg_stream.top.destroy()

    # 3. Unknown extension (script endpoint download.php): opens ext_entry + hint + tile sync
    from idm_gui.app import IDMGUIApp
    dummy_app = SimpleNamespace(_is_stream_url=lambda _u: False)
    resolved_title = IDMGUIApp._get_clean_title_with_ext(
        dummy_app,
        "https://example.com/download.php?id=42",
        "",
        "Umum",
    )
    assert not resolved_title.endswith(".php")
    assert os.path.splitext(resolved_title)[1] == ""

    dlg_unk = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/download.php?id=42",
        title=resolved_title,
        category="Umum",
        probed_size=0,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        assert dlg_unk.extension_locked is False
        assert dlg_unk.ext_entry is not None
        assert dlg_unk.ext_entry.winfo_ismapped() == 1
        assert dlg_unk._lbl_card_hint.winfo_ismapped() == 1

        prev_icon = dlg_unk._tk_icon
        dlg_unk.name_var.set("installer")
        dlg_unk.ext_var.set("zip")
        dlg_unk.top.update()
        assert dlg_unk.resolved_filename() == "installer.zip"
        assert dlg_unk._tk_icon is not prev_icon
    finally:
        if dlg_unk.top.winfo_exists():
            dlg_unk.top.destroy()


def test_f1a_save_to_folder_only_live_preview_and_remember_folder(tk_root, tmp_path):
    settings.set_language("en")
    dir_a = tmp_path / "FolderA"
    dir_b = tmp_path / "FolderB"
    dir_a.mkdir()
    dir_b.mkdir()
    settings.set_category_path("Dokumen", str(dir_a))

    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/report.pdf",
        title="report.pdf",
        category="Dokumen",
        probed_size=1_000_000,
    )
    tk_root.update()
    try:
        # Save to contains ONLY the folder, NOT filename
        assert os.path.abspath(dlg.path_var.get()) == os.path.abspath(str(dir_a))
        assert "report.pdf" not in dlg.path_var.get()
        assert "Will be saved as:" in dlg.lbl_will_save.cget("text")
        assert dlg._will_save_tip.text == os.path.join(os.path.abspath(str(dir_a)), "report.pdf")

        # Updating base name and folder updates live preview & tooltip immediately
        dlg.name_var.set("q4_report")
        dlg.path_var.set(str(dir_b))
        dlg.top.update()
        expected_out = os.path.join(os.path.abspath(str(dir_b)), "q4_report.pdf")
        assert dlg.resolved_output_path() == expected_out
        assert dlg._will_save_tip.text == expected_out

        # Checking remember & starting saves FOLDER ONLY into settings
        _click_widget(dlg.cb_remember._box, dlg.top)
        assert dlg.remember_var.get() is True
        _click_widget(dlg.btn_start, dlg.top)
        assert settings.get_category_path("Dokumen") == os.path.abspath(str(dir_b))
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()


def test_f1a_inline_validation_all_rules_and_start_disabled(tk_root, tmp_path):
    settings.set_language("en")
    video_dir = tmp_path / "VideoDest"
    video_dir.mkdir()
    settings.set_category_path("Video", str(video_dir))
    existing = video_dir / "clip.mp4"
    existing.write_bytes(b"123")

    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/clip.mp4",
        title="clip.mp4",
        category="Video",
        probed_size=3,
    )
    tk_root.update()
    try:
        # Starts with non-blocking existing file amber warning, Start still enabled
        assert dlg._lbl_path_warn.winfo_ismapped() == 1
        assert str(dlg.btn_start.cget("state")) == "normal"

        # Invalid base names disable Start and map _lbl_name_err without clipping footer
        for bad_name in ["", "   ", "bad<name", 'a"b', "a/b", "a?b", "a*b", "CON", "com1", "LPT9", "dotend.", "spaceend "]:
            dlg.name_var.set(bad_name)
            dlg.top.update()
            assert dlg._lbl_name_err.winfo_ismapped() == 1, f"Expected name error for {bad_name!r}"
            assert str(dlg.btn_start.cget("state")) == "disabled", f"Expected disabled Start for {bad_name!r}"
            dlg.top.update_idletasks()
            assert dlg.btn_start.winfo_rooty() + dlg.btn_start.winfo_height() <= (
                dlg.top.winfo_rooty() + dlg.top.winfo_height() + 2
            )

        # Valid base name clears name error
        dlg.name_var.set("clean_clip")
        dlg.top.update()
        assert dlg._lbl_name_err.winfo_ismapped() == 0
        assert str(dlg.btn_start.cget("state")) == "normal"

        # Creatable new subfolder under writable parent is permitted
        new_sub = video_dir / "SubNew" / "Deep"
        dlg.path_var.set(str(new_sub))
        dlg.top.update()
        assert dlg._lbl_path_err.winfo_ismapped() == 0
        assert str(dlg.btn_start.cget("state")) == "normal"

        # Invalid/non-writable folder disables Start
        dlg.path_var.set("Z:\\nonexistent_drive_xyz_999\\sub")
        dlg.top.update()
        assert dlg._lbl_path_err.winfo_ismapped() == 1
        assert str(dlg.btn_start.cget("state")) == "disabled"

        # > 260 char full output path blocks download and disables Start
        dlg.path_var.set(str(video_dir))
        long_stem = "a" * max(20, MAX_WINDOWS_PATH_LEN - len(str(video_dir)) + 10)
        dlg.name_var.set(long_stem)
        dlg.top.update()
        assert len(dlg.resolved_output_path()) > MAX_WINDOWS_PATH_LEN
        assert dlg._lbl_path_err.winfo_ismapped() == 1
        assert str(dlg.btn_start.cget("state")) == "disabled"

        # Recover cleanly
        dlg.name_var.set("ok_clip")
        dlg.top.update()
        assert dlg._lbl_path_err.winfo_ismapped() == 0
        assert str(dlg.btn_start.cget("state")) == "normal"
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()


def test_f1a_real_keyboard_focus_tab_shift_tab_enter_esc_and_modal_guard(tk_root, tmp_path):
    settings.set_language("en")
    closed_root = []
    tk_root.protocol("WM_DELETE_WINDOW", lambda: closed_root.append(True))

    actions = []
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/archive.zip",
        title="archive.zip",
        category="Arsip",
        probed_size=10_000,
        default_folder=str(tmp_path),
        on_action=lambda a, u, p, c: actions.append(a),
    )
    tk_root.update()
    try:
        # Initial focus starts on base name entry with base name selected
        assert dlg.top.focus_get() is dlg.name_entry
        assert dlg.name_entry.selection_get() == "archive"

        # Forward Tab walk across every interactive control in exact logical order
        expected_ring = [
            dlg._cat_select,
            dlg.path_entry,
            dlg.btn_browse,
            dlg.cb_remember._box,
            dlg.btn_cancel,
            dlg.btn_later,
            dlg.btn_start,
            dlg.url_entry,
            dlg.btn_copy_link,
            dlg.name_entry,
        ]
        for expected in expected_ring:
            _send_tab(dlg.top.focus_get(), dlg.top, backward=False)
            assert dlg.top.focus_get() is expected

        # Backward Shift+Tab steps cleanly in reverse
        _send_tab(dlg.top.focus_get(), dlg.top, backward=True)
        assert dlg.top.focus_get() is dlg.btn_copy_link
        _send_tab(dlg.top.focus_get(), dlg.top, backward=True)
        assert dlg.top.focus_get() is dlg.url_entry

        # Esc inside open Category dropdown closes ONLY the dropdown, keeping dialog open
        _click_widget(dlg._cat_select, dlg.top)
        assert dlg._cat_select.is_popup_open() is True
        dlg._cat_select.event_generate("<KeyPress-Escape>")
        dlg.top.update()
        assert dlg._cat_select.is_popup_open() is False
        assert dlg.top.winfo_exists() == 1

        # Arrow navigation & Enter inside Category dropdown selects item
        _click_widget(dlg._cat_select, dlg.top)
        assert dlg._cat_select.is_popup_open() is True
        dlg._cat_select.event_generate("<KeyPress-Down>")
        dlg._cat_select.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert dlg._cat_select.is_popup_open() is False

        # Enter while disabled by error does NOT close/start
        dlg.name_entry.focus_set()
        dlg.name_var.set("CON")
        dlg.top.update()
        assert str(dlg.btn_start.cget("state")) == "disabled"
        dlg.name_entry.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert dlg.top.winfo_exists() == 1
        assert actions == []

        # Fix name and Enter starts download cleanly
        dlg.name_var.set("clean_name")
        dlg.top.update()
        dlg.name_entry.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert actions == [DialogAction.START]
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()

    # Esc on a fresh dialog cancels modal WITHOUT closing parent root
    actions2 = []
    dlg2 = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/file2.zip",
        title="file2.zip",
        category="Arsip",
        probed_size=1024,
        default_folder=str(tmp_path),
        on_action=lambda a, u, p, c: actions2.append(a),
    )
    tk_root.update()
    try:
        dlg2.name_entry.event_generate("<KeyPress-Escape>")
        dlg2.top.update()
        assert actions2 == [DialogAction.CANCEL]
        assert dlg2.top.winfo_exists() == 0
        assert closed_root == []
        assert tk_root.winfo_exists() == 1
    finally:
        if dlg2.top.winfo_exists():
            dlg2.top.destroy()


def test_f1a_ytdlp_outtmpl_uses_custom_stem_and_updates_task_path(tk_root, tmp_path, monkeypatch):
    from idm_gui.app import IDMGUIApp
    from idm_scheduler.queue import TaskStatus

    captured = {}

    class FakeYDL:
        def __init__(self, opts):
            captured["opts"] = dict(opts)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def extract_info(self, url, download=True):
            tmpl = captured["opts"]["outtmpl"]
            out = tmpl.replace("%%", "%").replace("%(ext)s", "mp4")
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as f:
                f.write(b"fake-video-bytes")
            return {"ext": "mp4", "_filename": out}

        def prepare_filename(self, info):
            return info["_filename"]

    fake_yt_dlp = SimpleNamespace(YoutubeDL=FakeYDL)
    monkeypatch.setitem(sys.modules, "yt_dlp", fake_yt_dlp)

    app_win = tk.Toplevel(tk_root)
    app_win.withdraw()
    app = IDMGUIApp(app_win)
    custom_out = os.path.join(str(tmp_path), "My % 100 Custom Title.mp4")
    task_id = app.queue.add_task(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", output_path=custom_out)
    task = app.queue.get_task(task_id)

    done_ev = threading.Event()
    monkeypatch.setattr(app, "_on_download_complete", lambda *_a, **_kw: done_ev.set())
    try:
        app._run_task_thread(task_id)
        assert done_ev.wait(timeout=4.0)
        tk_root.update()

        expected_tmpl = os.path.join(os.path.abspath(str(tmp_path)), "My %% 100 Custom Title.%(ext)s")
        assert captured["opts"]["outtmpl"] == expected_tmpl
        assert captured["opts"]["merge_output_format"] == "mp4"
        assert task.status == TaskStatus.COMPLETED
        assert os.path.abspath(task.output_path) == os.path.abspath(custom_out)
        assert os.path.exists(custom_out)
    finally:
        try:
            app_win.destroy()
        except Exception:
            pass


def test_f1a_shimmer_timers_opaque_reduced_motion_and_dpis(tk_root, monkeypatch, tmp_path):
    # 1. Probing shimmer creates tracked timers and cleans up cleanly on destroy
    dlg_probe = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/slow_file.iso",
        title="slow_file.iso",
        category="Program",
        probed_size=0,
        is_probing=True,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    assert dlg_probe._shimmer_canvas.winfo_ismapped() == 1
    assert dlg_probe._shimmer_after_id is not None
    assert len(dlg_probe._timers._ids) >= 1
    dlg_probe.update_probed_size(52_428_800)
    assert dlg_probe._shimmer_after_id is None
    assert dlg_probe._shimmer_canvas.winfo_ismapped() == 0
    dlg_probe.top.destroy()
    assert len(dlg_probe._timers._ids) == 0

    # 2. Reduced motion disables shimmer animation loop
    settings.data["reduced_motion"] = True
    dlg_rm = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/slow_rm.iso",
        title="slow_rm.iso",
        category="Program",
        probed_size=0,
        is_probing=True,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    assert dlg_rm._shimmer_after_id is None
    dlg_rm.top.destroy()
    settings.data["reduced_motion"] = False

    # 3. Opaque mode uses opaque palette
    settings.data["opaque_mode"] = True
    dlg_op = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/opaque.zip",
        title="opaque.zip",
        category="Arsip",
        probed_size=1024,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    assert dlg_op._pal["modal"] == "#121722"
    dlg_op.top.destroy()
    settings.data["opaque_mode"] = False

    # 4. EN & ID localization and 1.0, 1.25, 1.5 DPI scaling without clipping
    for lang in ("en", "id"):
        settings.set_language(lang)
        for scale in (1.0, 1.25, 1.5):
            monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
            monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
            dlg_s = DownloadInfoDialog(
                parent=tk_root,
                url="https://example.com/download.php?id=9",
                title="download",
                category="Umum",
                probed_size=0,
                default_folder=str(tmp_path),
            )
            tk_root.update()
            try:
                assert dlg_s.lbl_will_save.winfo_ismapped() == 1
                assert dlg_s.btn_copy_link.winfo_height() >= 30
                assert dlg_s.btn_start.winfo_rooty() + dlg_s.btn_start.winfo_height() <= (
                    dlg_s.top.winfo_rooty() + dlg_s.top.winfo_height() + 2
                )
            finally:
                dlg_s.top.destroy()
    settings.set_language("id")


def test_f1a_dialog_dwm_dark_titlebar_applied(tk_root, monkeypatch, tmp_path):
    from idm_gui import theme as theme_mod

    dwm_calls = []
    if hasattr(ctypes, "windll") and hasattr(ctypes.windll, "dwmapi"):
        orig_set_attr = ctypes.windll.dwmapi.DwmSetWindowAttribute

        def spy_dwm(hwnd, attr, ref, size):
            dwm_calls.append((hwnd, attr))
            return orig_set_attr(hwnd, attr, ref, size)

        monkeypatch.setattr(ctypes.windll.dwmapi, "DwmSetWindowAttribute", spy_dwm)

    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/dwm_check.zip",
        title="dwm_check.zip",
        category="Arsip",
        probed_size=5000,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        if hasattr(ctypes, "windll") and hasattr(ctypes.windll, "dwmapi"):
            attrs = [a for _, a in dwm_calls]
            assert 20 in attrs or 19 in attrs
            assert getattr(dlg.top, "_dark_titlebar_applied", False) is True
        assert dlg.top.cget("bg") == dlg._pal["modal"]
        assert theme_mod.THEME["surface"] == "#121722"
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()
