"""Stage A verification tests: design tokens, ambient mesh vs opaque mode,
reduced_motion / opaque_mode settings persistence, and Win32 DWM dark titlebar lifecycle.
"""

import ctypes
import sys
import tempfile
import tkinter as tk
from pathlib import Path
import pytest

from idm_gui.theme import (
    THEME,
    GLASS_FILL_RGBA,
    GLASS_BORDER_RGBA,
    TABLE_SURFACE_RGBA,
    SUNKEN_SURFACE_RGBA,
    RADIUS_PANEL,
    RADIUS_BTN,
    RADIUS_ROW,
    RADIUS_TILE,
    AmbientMeshEngine,
    apply_dark_titlebar,
    is_opaque_mode,
    is_reduced_motion,
)
from idm_gui.settings import SettingsManager
from idm_gui.dialogs import OptionsDialog
from idm_gui.app import IDMGUIApp
from idm_scheduler.queue import TaskStatus


@pytest.fixture
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


def test_stage_a_design_tokens_contract():
    assert THEME["bg_dark"] == "#0a0d14"
    assert THEME["accent_primary"] == "#56ccf2"
    assert THEME["accent_fg"] == "#04141c"
    assert THEME["text_primary"] == "#eef2f8"
    assert THEME["text_secondary"] == "#aab5c7"
    assert THEME["text_muted"] == "#8794aa"
    assert THEME["status_downloading"] == "#56ccf2"
    assert THEME["status_completed"] == "#4fdc9a"
    assert THEME["status_paused"] == "#f6bd5a"
    assert THEME["status_failed"] == "#ff7a86"
    assert THEME["status_queued"] == "#aab5c7"

    # Legacy sapphire #007aff must not remain anywhere in THEME
    for key, val in THEME.items():
        if isinstance(val, str):
            assert val.lower() != "#007aff", f"Legacy accent #007aff remained in THEME[{key}]"

    assert GLASS_FILL_RGBA == (255, 255, 255, 11)
    assert GLASS_BORDER_RGBA == (255, 255, 255, 23)
    assert TABLE_SURFACE_RGBA == (12, 16, 25, 168)
    assert SUNKEN_SURFACE_RGBA == (0, 0, 0, 64)
    assert RADIUS_PANEL == 20
    assert 10 <= RADIUS_BTN <= 12
    assert RADIUS_ROW == 12
    assert RADIUS_TILE == 11


@pytest.mark.unit_stub
def test_stage_a_mesh_gradients_and_opaque_toggle(monkeypatch):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_setting_opaque_mode."""
    eng = AmbientMeshEngine.get_shared()
    monkeypatch.setenv("OPAQUE_MODE", "0")
    eng.invalidate_caches()
    translucent = eng.get_mesh_image()
    tl_px = translucent.getpixel((60, 60))
    br_px = translucent.getpixel((translucent.width - 80, translucent.height - 80))
    # Top-left sapphire orb & bottom-right violet orb visibly brighten above #0a0d14 base
    assert tl_px[2] > 20 and tl_px[2] > tl_px[0]
    assert br_px[2] > 20 and br_px[0] > 14

    # No intense cyan/teal blob under the bottom-center table region
    bot_center_px = translucent.getpixel((translucent.width // 2, translucent.height - 90))
    assert bot_center_px[1] < 45

    # Opaque mode renders solid flat colors without orb transparency
    monkeypatch.setenv("OPAQUE_MODE", "1")
    assert is_opaque_mode() is True
    eng.invalidate_caches()
    opaque_img = eng.get_mesh_image()
    assert opaque_img.getpixel((60, 60)) == (10, 13, 20)
    assert opaque_img.getpixel((opaque_img.width - 80, opaque_img.height - 80)) == (10, 13, 20)
    monkeypatch.setenv("OPAQUE_MODE", "0")
    eng.invalidate_caches()


@pytest.mark.unit_stub
def test_stage_a_settings_and_options_dialog_persist_motion_and_opaque(tk_root, monkeypatch):
    """E2E pair: tests/test_app_options_e2e.py::test_e2e_setting_opaque_mode & test_e2e_setting_reduced_motion."""
    with tempfile.TemporaryDirectory() as tmpdir:
        sm = SettingsManager(config_path=str(Path(tmpdir) / "settings.json"))
        assert sm.get_reduced_motion() is False
        assert sm.get_opaque_mode() is False

        dlg = OptionsDialog(parent=tk_root, settings_manager=sm)
        assert hasattr(dlg, "cb_reduced_motion_var")
        assert hasattr(dlg, "cb_opaque_mode_var")
        dlg.cb_reduced_motion_var.set(True)
        dlg.cb_opaque_mode_var.set(True)
        dlg._on_save()

        assert sm.get_reduced_motion() is True
        assert sm.get_opaque_mode() is True

        # Reload from disk
        sm2 = SettingsManager(config_path=str(Path(tmpdir) / "settings.json"))
        assert sm2.get_reduced_motion() is True
        assert sm2.get_opaque_mode() is True

        # Global helpers observe active settings singleton too
        monkeypatch.setattr("idm_gui.settings.settings.data", dict(sm2.data))
        assert is_reduced_motion() is True
        assert is_opaque_mode() is True


def test_stage_a_search_resize_keeps_placeholder_clean(tk_root):
    from idm_gui.theme import GlassSearchEntry

    seen = []
    entry = GlassSearchEntry(tk_root, placeholder="Search downloads...", on_change=lambda v: seen.append(v), width=220)
    entry.pack()
    tk_root.update_idletasks()
    assert entry.get() == ""

    entry.resize(130)
    assert entry.get() == ""
    assert all(v == "" for v in seen)

    entry.resize(260)
    assert entry.get() == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 DWM dark titlebar applies only on Windows")
def test_stage_a_dwm_dark_titlebar_lifecycle():
    root = tk.Tk()
    app = IDMGUIApp(root)
    try:
        root.geometry("900x560+40+40")
        root.deiconify()
        root.update()
        root.update_idletasks()
        apply_dark_titlebar(root)
        root.update()

        def _query_dwm_dark(win) -> int:
            hwnd = win.winfo_id()
            top_hwnd = ctypes.windll.user32.GetAncestor(hwnd, 2) or hwnd
            val = ctypes.c_int(0)
            for attr in (20, 19):
                hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                    top_hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
                )
                if hr == 0 and val.value != 0:
                    return int(val.value)
            return int(val.value)

        # 1. Window opened
        assert getattr(root, "_dark_titlebar_applied", False) is True
        assert getattr(root, "_dark_titlebar_attr_applied", None) in (20, 19)
        assert _query_dwm_dark(root) == 1

        # 2. Taskbar minimize -> restore
        root.iconify()
        root.update()
        root.deiconify()
        root.state("normal")
        root.update()
        assert getattr(root, "_dark_titlebar_applied", False) is True
        assert _query_dwm_dark(root) == 1

        # 3. Tray minimize -> restore
        app.minimize_to_tray()
        root.update()
        app.restore_from_tray()
        root.update()
        assert getattr(root, "_dark_titlebar_applied", False) is True
        assert _query_dwm_dark(root) == 1
    finally:
        try:
            app.server.stop()
        except Exception:
            pass
        try:
            if app.tray_icon:
                app.tray_icon.stop()
        except Exception:
            pass
        root.destroy()
