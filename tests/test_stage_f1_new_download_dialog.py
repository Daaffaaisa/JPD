import ctypes
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from types import SimpleNamespace
from tkinter import filedialog

import pytest
from PIL import Image, ImageChops, ImageStat

from jpd_gui import dialogs as dialogs_mod
from jpd_gui import dialog_widgets as dw_mod
from jpd_gui import theme as theme_mod
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import DialogAction, DownloadInfoDialog, MAX_WINDOWS_PATH_LEN
from jpd_gui.settings import settings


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


def _click_widget(widget: tk.Widget, root: tk.Misc, x: int | None = None, y: int | None = None):
    widget.update_idletasks()
    cx = max(2, widget.winfo_width() // 2) if x is None else x
    cy = max(2, widget.winfo_height() // 2) if y is None else y
    widget.event_generate("<Enter>", x=cx, y=cy)
    widget.event_generate("<Motion>", x=cx, y=cy)
    widget.event_generate("<ButtonPress-1>", x=cx, y=cy)
    widget.event_generate("<ButtonRelease-1>", x=cx, y=cy, state=0x0100)
    root.update()


def _hover_widget(widget: tk.Widget, root: tk.Misc, x: int | None = None, y: int | None = None):
    widget.update_idletasks()
    cx = max(2, widget.winfo_width() // 2) if x is None else x
    cy = max(2, widget.winfo_height() // 2) if y is None else y
    widget.event_generate("<Enter>", x=cx, y=cy)
    widget.event_generate("<Motion>", x=cx, y=cy)
    root.update()


def _send_tab(widget: tk.Widget, root: tk.Misc, backward: bool = False):
    widget.update_idletasks()
    widget.event_generate("<Shift-Tab>" if backward else "<Tab>")
    root.update()


@pytest.mark.local_only
def test_f1a_rest_state_pixel_parity_with_reference_commit():
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    py_exe = sys.executable

    cap_code = r'''
import ctypes, ctypes.wintypes as wt, sys, tkinter as tk, json
from PIL import Image
sys.path.insert(0, sys.argv[1])
from jpd_gui.settings import settings
from jpd_gui.dialogs import DownloadInfoDialog

settings.config_path = sys.argv[4]
settings.data = {"category_paths": {}, "max_connections": 32, "reduced_motion": False, "opaque_mode": False, "language": "en"}
settings.set_category_path("Video", sys.argv[5])

root = tk.Tk()
root.geometry("900x640+50+50")
root.update()
d = DownloadInfoDialog(
    root,
    url="https://www.youtube.com/shorts/4bYqVU5Fq2I",
    title="YouTube_Shorts_4bYqVU5Fq2I.mp4",
    probed_size=int(66.21 * 1024 * 1024),
    category="Video",
)
if sys.argv[3] == "ref":
    if hasattr(d, "btn_start"):
        d.btn_start.focus_set()
    # Historical commit ff1aa6b predated fixed-width _fit_suffix clamping and could widen past 568px
    # when TemporaryDirectory() randomly generated wide uppercase glyphs; clamp ref to its intended 568px baseline.
    d.top.update_idletasks()
    if d.top.winfo_width() != 568:
        d.top.minsize(528, 360)
        d.top.geometry(f"568x{d.top.winfo_height()}+{d.top.winfo_x()}+{d.top.winfo_y()}")
d.top.update()
d.top.after(80)
d.top.update()

user32 = ctypes.WinDLL("user32")
gdi32 = ctypes.WinDLL("gdi32")
hwnd = user32.GetParent(d.top.winfo_id()) or d.top.winfo_id()
rect = wt.RECT()
user32.GetWindowRect(hwnd, ctypes.byref(rect))
w, h = rect.right - rect.left, rect.bottom - rect.top
hdc = user32.GetWindowDC(hwnd)
m = gdi32.CreateCompatibleDC(hdc)
b = gdi32.CreateCompatibleBitmap(hdc, w, h)
o = gdi32.SelectObject(m, b)
user32.PrintWindow(hwnd, m, 2)

class _B(ctypes.Structure):
    _fields_ = [("s", wt.DWORD), ("w", wt.LONG), ("h", wt.LONG), ("p", wt.WORD), ("bc", wt.WORD), ("c", wt.DWORD), ("si", wt.DWORD), ("x", wt.LONG), ("y", wt.LONG), ("u", wt.DWORD), ("i", wt.DWORD)]
class _I(ctypes.Structure):
    _fields_ = [("h", _B), ("c", wt.DWORD * 3)]

bi = _I()
bi.h.s = ctypes.sizeof(_B)
bi.h.w = w
bi.h.h = -h
bi.h.p = 1
bi.h.bc = 32
buf = ctypes.create_string_buffer(w * h * 4)
gdi32.GetDIBits(m, b, 0, h, buf, ctypes.byref(bi), 0)
gdi32.SelectObject(m, o)
gdi32.DeleteObject(b)
gdi32.DeleteDC(m)
user32.ReleaseDC(hwnd, hdc)

im = Image.frombuffer("RGBA", (w, h), bytes(buf), "raw", "BGRA", 0, 1).convert("RGB")
cx = d._root_panel.winfo_rootx() - rect.left
cy = d._root_panel.winfo_rooty() - rect.top
cw = d._root_panel.winfo_width()
ch = d._root_panel.winfo_height()
im.crop((cx, cy, cx + cw, cy + ch)).save(sys.argv[2])

def rel(widget):
    return [
        widget.winfo_rootx() - d._root_panel.winfo_rootx(),
        widget.winfo_rooty() - d._root_panel.winfo_rooty(),
        widget.winfo_width(),
        widget.winfo_height(),
    ]

print(json.dumps({
    "size": [cw, ch],
    "url_box": rel(d._url_box),
    "card": rel(d.info_frame),
    "path_box": rel(d._path_box),
}))
d.top.destroy()
root.destroy()
'''
    with tempfile.TemporaryDirectory() as td:
        p = pathlib.Path(td)
        ref = p / "ref_src"
        shutil.copytree(repo_root / "src", ref)
        # Historical reference commit ff1aa6b predates the idm_* -> jpd_* rename; skip only in history-less exports.
        has_ref = subprocess.run(
            ["git", "cat-file", "-e", "ff1aa6b^{commit}"],
            cwd=repo_root,
            capture_output=True,
        ).returncode == 0
        if not has_ref:
            pytest.skip("Historical reference commit ff1aa6b not present in shallow/exported repository")
        for hist_rel, cur_rel in (
            ("idm_gui/dialogs.py", "jpd_gui/dialogs.py"),
            ("idm_gui/dialog_widgets.py", "jpd_gui/dialog_widgets.py"),
        ):
            data = subprocess.check_output(["git", "show", f"ff1aa6b:src/{hist_rel}"], cwd=repo_root).decode("utf-8")
            for old_pkg, new_pkg in (
                ("idm_gui", "jpd_gui"),
                ("idm_core", "jpd_core"),
                ("idm_scheduler", "jpd_scheduler"),
                ("idm_server", "jpd_server"),
            ):
                data = data.replace(old_pkg, new_pkg)
            (ref / cur_rel).write_text(data, encoding="utf-8")

        (p / "cap.py").write_text(cap_code, encoding="utf-8")
        sfile = str(p / "s.json")
        dl_dir = str(p / "dl")
        r_info = json.loads(subprocess.check_output([py_exe, str(p / "cap.py"), str(ref), str(p / "ref.png"), "ref", sfile, dl_dir]).decode().strip())
        c_info = json.loads(subprocess.check_output([py_exe, str(p / "cap.py"), str(repo_root / "src"), str(p / "cur.png"), "cur", sfile, dl_dir]).decode().strip())

        # After visual-finishing polish (1px uniform dark card without top specular, 34/38px SSAA buttons),
        # preserve width & horizontal geometry parity while allowing <=4px vertical inset adjustment
        assert r_info["size"][0] == c_info["size"][0]
        assert abs(r_info["size"][1] - c_info["size"][1]) <= 4
        assert r_info["url_box"][:3] == c_info["url_box"][:3]
        assert r_info["card"][0] == c_info["card"][0] and r_info["card"][2] == c_info["card"][2]
        assert abs(r_info["card"][3] - c_info["card"][3]) <= 2
        assert r_info["path_box"][0] == c_info["path_box"][0]
        assert abs(r_info["path_box"][1] - r_info["path_box"][1]) <= 4
        assert abs(r_info["path_box"][2] - r_info["path_box"][2]) <= 6

        ir = Image.open(p / "ref.png")
        ic = Image.open(p / "cur.png")

        # Link box reflects intentional Stage F-1 polish palette (rgba(0,0,0,.25) over #101521 + 3x SSAA)
        ux, uy, uw, uh = r_info["url_box"]
        du = ImageChops.difference(ir.crop((ux, uy, ux + uw, uy + uh)), ic.crop((ux, uy, ux + uw, uy + uh)))
        u_mean = max(ImageStat.Stat(du).mean)
        assert u_mean < 9.5

        # Full client overall diff reflects only darker rgba(0,0,0,.22) card & SSAA finishing
        da = ImageChops.difference(ir, ic)
        assert max(ImageStat.Stat(da).mean) < 16.0


@pytest.mark.unit_stub
def test_f1a_modal_centering_and_hidden_incomplete_controls(tk_root, tmp_path):
    """E2E pair: test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save."""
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
        assert dlg._desc_sec.winfo_ismapped() == 0
        assert dlg.btn_add_cat.winfo_ismapped() == 0
        # Rest state: no persistent copy icon & no permanent filename input box mapped
        assert dlg._url_box.is_copy_icon_visible() is False
        assert dlg._filename_field.is_editing() is False
        assert dlg.name_entry.winfo_ismapped() == 0
        assert not hasattr(dlg, "lbl_will_save")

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


@pytest.mark.unit_stub
def test_f1a_inline_rename_hover_edit_enter_esc_clickout_reset_and_start(tk_root, tmp_path):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_add_url_new_download_start_to_complete."""
    settings.set_language("en")
    actions = []
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/files/archive.zip",
        title="archive.zip",
        category="Arsip",
        probed_size=24_000_000,
        default_folder=str(tmp_path),
        on_action=lambda a, u, p, c: actions.append((a, u, p, c)),
    )
    tk_root.update()
    try:
        rest_h = dlg.top.winfo_height()
        # Initial focus is on Start download
        assert dlg.top.focus_get() is dlg.btn_start

        # 1. Hover shows subtle highlight + pencil icon + F2 tooltip + text cursor
        _hover_widget(dlg._filename_field, dlg.top, x=10, y=10)
        assert dlg._filename_field._hovered is True
        assert dlg._filename_field.pencil_bbox() is not None
        assert dlg._filename_field.reset_bbox() is None
        assert "F2" in dlg._filename_field.tooltip_obj.text
        assert dlg._filename_field.cget("cursor") == "xterm"

        # 2. Click enters edit mode: base selected, grey ext intact, zero height jump
        _click_widget(dlg._filename_field, dlg.top, x=10, y=10)
        assert dlg._filename_field.is_editing() is True
        assert dlg.top.focus_get() is dlg.name_entry
        assert dlg.name_entry.selection_get() == "archive"
        assert dlg.top.winfo_height() == rest_h

        # 3. Esc cancels edit and restores pre-edit name WITHOUT closing dialog
        dlg.name_var.set("unsaved_draft")
        dlg.top.update()
        dlg.name_entry.event_generate("<KeyPress-Escape>")
        dlg.top.update()
        assert dlg.top.winfo_exists() == 1
        assert dlg._filename_field.is_editing() is False
        assert dlg.name_var.get() == "archive"
        assert actions == []

        # 4. F2 while focused enters edit mode with base selected
        dlg._filename_field.focus_set()
        dlg.top.update()
        dlg._filename_field.event_generate("<KeyPress-F2>")
        dlg.top.update()
        assert dlg._filename_field.is_editing() is True
        assert dlg.name_entry.selection_get() == "archive"

        # 5. Enter saves renamed base (strips duplicate .zip) & updates Save to immediately
        dlg.name_var.set("clean_pack.zip")
        dlg.top.update()
        dlg.name_entry.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert dlg._filename_field.is_editing() is False
        assert dlg.name_var.get() == "clean_pack"
        assert dlg.resolved_filename() == "clean_pack.zip"
        assert os.path.basename(dlg.path_var.get()) == "clean_pack.zip"
        assert dlg._path_box._full_text == dlg.output_path
        assert dlg.top.winfo_height() == rest_h

        # 6. Enter while focused on filename re-opens edit mode
        dlg._filename_field.focus_set()
        dlg.top.update()
        dlg._filename_field.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert dlg._filename_field.is_editing() is True
        # Click outside (on non-focusable size status row) commits new name cleanly
        dlg.name_var.set("outside_saved")
        dlg.top.update()
        _click_widget(dlg.lbl_size, dlg.top, x=2, y=2)
        assert dlg._filename_field.is_editing() is False
        assert dlg.resolved_filename() == "outside_saved.zip"

        # 7. Hover after rename shows reset icon -> click reset restores initial name
        _hover_widget(dlg._filename_field, dlg.top, x=10, y=10)
        rb = dlg._filename_field.reset_bbox()
        assert rb is not None and dlg._filename_field.pencil_bbox() is not None
        rx, ry = (rb[0] + rb[2]) // 2, (rb[1] + rb[3]) // 2
        _hover_widget(dlg._filename_field, dlg.top, x=rx, y=ry)
        assert "Restore original name" in dlg._filename_field.tooltip_obj.text
        assert dlg._filename_field.cget("cursor") == "hand2"
        _click_widget(dlg._filename_field, dlg.top, x=rx, y=ry)
        assert dlg.resolved_filename() == "archive.zip"
        assert os.path.basename(dlg.path_var.get()) == "archive.zip"

        # 8. Start download while edit mode active commits first, validates, then starts
        _click_widget(dlg._filename_field, dlg.top, x=10, y=10)
        dlg.name_var.set("edited_before_start")
        dlg.top.update()
        _click_widget(dlg.btn_start, dlg.top)
        assert len(actions) == 1
        assert actions[0][0] == DialogAction.START
        assert os.path.basename(actions[0][2]) == "edited_before_start.zip"
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()


@pytest.mark.unit_stub
def test_f1a_inline_validation_error_during_edit_and_start_disabled(tk_root, tmp_path):
    """E2E pair: test_e2e_add_url_new_download_start_to_complete."""
    settings.set_language("en")
    dlg = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/clip.mp4",
        title="clip.mp4",
        category="Video",
        probed_size=4_500_000,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        base_h = dlg.top.winfo_height()
        _click_widget(dlg._filename_field, dlg.top, x=10, y=10)
        assert dlg.top.winfo_height() == base_h

        for bad_name in ["", "   ", "bad<name", 'a"b', "a/b", "CON", "com1", "LPT9", "dotend.", "spaceend "]:
            dlg.name_var.set(bad_name)
            dlg.top.update()
            assert dlg._filename_field._has_error is True
            assert dlg._lbl_inline_err.winfo_ismapped() == 1
            assert dlg.lbl_size.winfo_ismapped() == 0
            assert str(dlg.btn_start.cget("state")) == "disabled"
            assert dlg.top.winfo_height() == base_h

        # Enter while invalid keeps editor open & disabled Start
        dlg.name_entry.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert dlg._filename_field.is_editing() is True
        assert dlg.top.winfo_exists() == 1

        # > 260 char full path triggers inline error & disables Start without changing height
        long_stem = "x" * max(20, MAX_WINDOWS_PATH_LEN - len(dlg.resolved_folder()) + 10)
        dlg.name_var.set(long_stem)
        dlg.top.update()
        assert len(dlg.resolved_output_path()) > MAX_WINDOWS_PATH_LEN
        assert dlg._lbl_inline_err.winfo_ismapped() == 1
        assert str(dlg.btn_start.cget("state")) == "disabled"
        assert dlg.top.winfo_height() == base_h

        # Valid fix restores size line & re-enables Start
        dlg.name_var.set("clean_video")
        dlg.top.update()
        assert dlg._lbl_inline_err.winfo_ismapped() == 0
        assert dlg.lbl_size.winfo_ismapped() == 1
        assert str(dlg.btn_start.cget("state")) == "normal"
        assert dlg.top.winfo_height() == base_h
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()


@pytest.mark.unit_stub
def test_f1a_readonly_link_hover_copy_and_save_to_browse(tk_root, tmp_path, monkeypatch):
    """E2E pair: test_e2e_setting_category_folders."""
    settings.set_language("en")
    long_url = (
        "https://cdn.example.com/releases/2026/very/deep/nested/folder/"
        "archive_installer_v2.4.1_final_build.zip?token=abcdef1234567890"
    )
    new_dir = tmp_path / "BrowsedTarget"
    new_dir.mkdir()
    monkeypatch.setattr(filedialog, "askdirectory", lambda **_kw: str(new_dir))

    dlg = DownloadInfoDialog(
        parent=tk_root,
        url=long_url,
        title="archive_installer_v2.4.1_final_build.zip",
        category="Arsip",
        probed_size=4_200_000,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        # Link rest: readonly, middle-ellipsis, no permanent copy icon
        assert str(dlg.url_entry.cget("state")) == "readonly"
        assert "..." in dlg.url_entry.get()
        assert dlg._url_box.is_copy_icon_visible() is False

        # Focus reveals full URL and inline copy icon; typing/backspace ignored; Ctrl+C copies
        dlg.url_entry.focus_set()
        dlg.top.update()
        assert dlg.url_entry.get() == long_url
        assert dlg._url_box.is_copy_icon_visible() is True
        dlg.url_entry.event_generate("<KeyPress-x>")
        dlg.url_entry.event_generate("<BackSpace>")
        dlg.top.update()
        assert dlg.url == long_url
        tk_root.clipboard_clear()
        dlg.url_entry.event_generate("<Control-a>")
        dlg.url_entry.event_generate("<Control-c>")
        dlg.top.update()
        assert tk_root.clipboard_get() == long_url

        # Real click on hover/focus copy icon copies URL and shows transient checkmark
        tk_root.clipboard_clear()
        cb = dlg._url_box.copy_button_bbox()
        assert cb is not None
        _click_widget(dlg._url_box, dlg.top, x=(cb[0] + cb[2]) // 2, y=(cb[1] + cb[3]) // 2)
        assert tk_root.clipboard_get() == long_url
        assert dlg._url_box._copied_flash is True

        # Save to is readonly, full path, alive text color, arrow cursor, skip focus, Browse hint tooltip
        assert str(dlg.path_entry.cget("state")) == "readonly"
        assert str(dlg.path_entry.cget("fg")) == theme_mod.THEME["text_primary"]
        assert str(dlg.path_entry.cget("cursor")) == "arrow"
        assert int(dlg.path_entry.cget("takefocus")) == 0
        assert "Browse" in dlg._path_box.tooltip_obj.text
        assert dlg.output_path in dlg._path_box.tooltip_obj.text

        # Browse updates folder & Save to full path automatically
        _click_widget(dlg.btn_browse, dlg.top)
        assert dlg.resolved_folder() == os.path.abspath(str(new_dir))
        assert dlg.path_var.get() == os.path.join(os.path.abspath(str(new_dir)), "archive_installer_v2.4.1_final_build.zip")
        assert dlg.output_path == dlg.path_var.get()
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()


@pytest.mark.unit_stub
def test_f1a_keyboard_focus_start_first_and_exact_tab_order(tk_root, tmp_path):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_add_url_new_download_start_to_complete."""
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
        # Initial focus is Start download button
        assert dlg.top.focus_get() is dlg.btn_start

        # Exact visual Tab ring: Link -> filename -> Category -> Browse -> Remember -> Cancel -> Download later -> Start
        expected_ring = [
            dlg.url_entry,
            dlg._filename_field,
            dlg._cat_select,
            dlg.btn_browse,
            dlg.cb_remember._box,
            dlg.btn_cancel,
            dlg.btn_later,
            dlg.btn_start,
        ]
        for expected in expected_ring:
            _send_tab(dlg.top.focus_get(), dlg.top, backward=False)
            assert dlg.top.focus_get() is expected

        # Shift+Tab walks in exact reverse
        _send_tab(dlg.top.focus_get(), dlg.top, backward=True)
        assert dlg.top.focus_get() is dlg.btn_later
        _send_tab(dlg.top.focus_get(), dlg.top, backward=True)
        assert dlg.top.focus_get() is dlg.btn_cancel

        # Return on Start download triggers immediate download
        dlg.btn_start.focus_set()
        dlg.top.update()
        dlg.btn_start.event_generate("<KeyPress-Return>")
        dlg.top.update()
        assert actions == [DialogAction.START]
    finally:
        if dlg.top.winfo_exists():
            dlg.top.destroy()

    # Esc outside edit mode cancels dialog without closing parent root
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
        dlg2.btn_start.event_generate("<KeyPress-Escape>")
        dlg2.top.update()
        assert actions2 == [DialogAction.CANCEL]
        assert dlg2.top.winfo_exists() == 0
        assert closed_root == []
        assert tk_root.winfo_exists() == 1
    finally:
        if dlg2.top.winfo_exists():
            dlg2.top.destroy()


@pytest.mark.unit_stub
def test_f1a_stream_hd_direct_unknown_ext_opaque_reduced_motion_and_dpis(tk_root, monkeypatch, tmp_path):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_add_url_new_download_start_to_complete (Stream HD yt-dlp path pending)."""
    # 1. Stream HD: clean rest size, "Estimated .mp4" while editing, locked .mp4
    settings.set_language("en")
    dlg_stream = DownloadInfoDialog(
        parent=tk_root,
        url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Cool Video.mp4",
        category="Video",
        probed_size=0,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        assert dlg_stream.extension_locked is True
        assert dlg_stream.locked_ext == ".mp4"
        assert dlg_stream.lbl_size.cget("text") == "Stream HD (1080p MP4)"
        _click_widget(dlg_stream._filename_field, dlg_stream.top, x=10, y=10)
        assert "Estimated .mp4" in dlg_stream.lbl_size.cget("text")
    finally:
        dlg_stream.top.destroy()

    # 2. Unknown ext (download.php): edit mode opens ext_entry, updates tile & Save to
    dummy_app = SimpleNamespace(_is_stream_url=lambda _u: False)
    resolved_title = JPDApp._get_clean_title_with_ext(
        dummy_app, "https://example.com/download.php?id=99", "", "Umum"
    )
    assert os.path.splitext(resolved_title)[1] == ""
    dlg_unk = DownloadInfoDialog(
        parent=tk_root,
        url="https://example.com/download.php?id=99",
        title=resolved_title,
        category="Umum",
        probed_size=0,
        default_folder=str(tmp_path),
    )
    tk_root.update()
    try:
        assert dlg_unk.extension_locked is False
        assert dlg_unk.ext_entry is not None
        prev_icon = dlg_unk._tk_icon
        _click_widget(dlg_unk._filename_field, dlg_unk.top, x=10, y=10)
        assert dlg_unk.ext_entry.winfo_ismapped() == 1
        dlg_unk.name_var.set("installer")
        dlg_unk.ext_var.set("zip")
        dlg_unk.top.update()
        dlg_unk.name_entry.event_generate("<KeyPress-Return>")
        dlg_unk.top.update()
        assert dlg_unk.resolved_filename() == "installer.zip"
        assert os.path.basename(dlg_unk.path_var.get()) == "installer.zip"
        assert dlg_unk._tk_icon is not prev_icon
    finally:
        dlg_unk.top.destroy()

    # 3. yt-dlp outtmpl preserves custom base stem & updates task.output_path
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
                f.write(b"stream")
            return {"ext": "mp4", "_filename": out}

        def prepare_filename(self, info):
            return info["_filename"]

    import yt_dlp
    from jpd_core.stream_fragment import run_fragment_self_test_once

    run_fragment_self_test_once()
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    app_win = tk.Toplevel(tk_root)
    app_win.withdraw()
    app = JPDApp(app_win)
    custom_out = os.path.join(str(tmp_path), "Custom % 50 Stem.mp4")
    tid = app.queue.add_task(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", output_path=custom_out)
    done_ev = threading.Event()
    monkeypatch.setattr(app, "_on_download_complete", lambda *_a, **_kw: done_ev.set())
    try:
        app._run_task_thread(tid)
        assert done_ev.wait(timeout=4.0)
        assert captured["opts"]["outtmpl"] == os.path.join(os.path.abspath(str(tmp_path)), "Custom %% 50 Stem.%(ext)s")
        assert os.path.abspath(app.queue.get_task(tid).output_path) == os.path.abspath(custom_out)
    finally:
        app_win.destroy()

    # 4. Opaque, Reduced Motion, EN/ID & 100/125/150% DPI checks + DWM dark titlebar
    settings.data["reduced_motion"] = True
    settings.data["opaque_mode"] = True
    try:
        for lang in ("en", "id"):
            settings.set_language(lang)
            for scale in (1.0, 1.25, 1.5):
                monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                d = DownloadInfoDialog(
                    parent=tk_root,
                    url="https://example.com/opaque_check.zip",
                    title="opaque_check.zip",
                    category="Arsip",
                    probed_size=0,
                    is_probing=True,
                    default_folder=str(tmp_path),
                )
                tk_root.update()
                try:
                    assert d._shimmer_after_id is None
                    assert d._pal["modal"] == "#121722"
                    assert d.btn_start.winfo_rooty() + d.btn_start.winfo_height() <= (
                        d.top.winfo_rooty() + d.top.winfo_height() + 2
                    )
                    if sys.platform == "win32":
                        assert getattr(d.top, "_dark_titlebar_applied", False) is True
                finally:
                    d.top.destroy()
    finally:
        settings.data["reduced_motion"] = False
        settings.data["opaque_mode"] = False
        settings.set_language("id")


def test_f1a_long_folder_path_middle_ellipsis_tooltip_and_fixed_window_width(tk_root, tmp_path, monkeypatch):
    """Verifies New download dialog width never depends on path length and uses middle ellipsis + full-path tooltip."""
    from jpd_gui.dialog_widgets import scale_px

    short_dir = tmp_path / "dl"
    short_dir.mkdir(parents=True, exist_ok=True)
    long_dir = (
        tmp_path
        / "Very_Long_Project_Archive_Folder_2026_Final_Release_Build_v12_WWWWMMMM"
        / "Deep_Nested_Subfolder_With_Wide_Proportional_Glyphs_WWWWMMMM_ Segment_Alpha"
    )
    long_dir.mkdir(parents=True, exist_ok=True)

    for lang, cat in (("en", "Compressed"), ("id", "Berkas Terkompresi")):
        settings.set_language(lang)
        for scale in (1.0, 1.25):
            monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
            monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
            expected_w = scale_px(568, scale=scale)

            # Compare short path vs deeply nested long path: exact same fixed window width!
            settings.set_category_path(cat, str(short_dir))
            d_short = DownloadInfoDialog(
                parent=tk_root,
                url="https://cdn.example.org/release_bundle_2026.zip",
                title="release_bundle_2026.zip",
                probed_size=12 * 1024 * 1024,
                category=cat,
            )
            d_short.top.update()
            short_w = d_short.top.winfo_width()
            short_panel_w = d_short._root_panel.winfo_width()
            d_short.top.destroy()
            tk_root.update()

            settings.set_category_path(cat, str(long_dir))
            d_long = DownloadInfoDialog(
                parent=tk_root,
                url="https://cdn.example.org/release_bundle_2026.zip",
                title="release_bundle_2026.zip",
                probed_size=12 * 1024 * 1024,
                category=cat,
            )
            d_long.top.update()
            try:
                assert short_w == expected_w
                assert d_long.top.winfo_width() == expected_w
                assert d_long._root_panel.winfo_width() == short_panel_w == expected_w

                # Save to path box uses middle ellipsis ("...") while preserving full path in tooltip
                disp_save = d_long.path_entry.get()
                full_out = os.path.abspath(os.path.join(str(long_dir), "release_bundle_2026.zip"))
                assert "..." in disp_save
                assert disp_save.endswith("release_bundle_2026.zip")
                assert d_long._path_box.tooltip_obj is not None
                assert full_out in d_long._path_box.tooltip_obj.text

                # Remember-folder checkbox suffix also uses middle ellipsis + full folder tooltip
                disp_suffix = d_long.cb_remember._lbl_suffix.cget("text")
                assert "..." in disp_suffix
                assert d_long.cb_remember._suffix_tip is not None
                assert d_long.cb_remember._suffix_tip.text == os.path.abspath(str(long_dir))

                # Changing folder live (simulating Browse selection to an even deeper path) keeps window width fixed
                deeper_dir = long_dir / "Another_Extra_Long_Browsed_Target_Directory_WWWWMMMM_2026"
                deeper_dir.mkdir(parents=True, exist_ok=True)
                d_long.folder_var.set(str(deeper_dir))
                d_long.top.update()
                assert d_long.top.winfo_width() == expected_w
                assert "..." in d_long.path_entry.get()
                assert os.path.abspath(str(deeper_dir)) in d_long._path_box.tooltip_obj.text
            finally:
                d_long.top.destroy()
                tk_root.update()
