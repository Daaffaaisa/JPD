import ctypes
import sys
import tkinter as tk

import pytest

from jpd_gui import dialog_widgets as dw_mod
from jpd_gui import dialogs as dialogs_mod
from jpd_gui.dialogs import DownloadProgressDialog
from jpd_gui.settings import settings


@pytest.fixture
def tk_root():
    settings.set_language("en")
    root = tk.Tk()
    root.geometry("960x760+80+40")
    root.update()
    yield root
    try:
        root.destroy()
    except Exception:
        pass
    settings.set_language("id")


@pytest.mark.unit_stub
def test_c1_progress_dialog_visual_skeleton_dpi_i18n_opaque_and_dwm(tk_root, monkeypatch):
    """E2E pair: test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save."""
    dwm_calls = []
    if hasattr(ctypes, "windll") and hasattr(ctypes.windll, "dwmapi"):
        orig_dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute

        def spy_dwm(hwnd, attr, ref, sz):
            dwm_calls.append(attr)
            return orig_dwm(hwnd, attr, ref, sz)

        monkeypatch.setattr(ctypes.windll.dwmapi, "DwmSetWindowAttribute", spy_dwm)

    settings.data["reduced_motion"] = True
    try:
        for opaque in (False, True):
            settings.data["opaque_mode"] = opaque
            for lang in ("en", "id"):
                settings.set_language(lang)
                for scale in (1.0, 1.25, 1.5):
                    monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                    monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
                    dlg = DownloadProgressDialog(
                        parent=tk_root,
                        task_id="c1_demo",
                        url="https://www.youtube.com/shorts/vnY6tRr40NU",
                        output_path=r"G:\Downloads\Video\YouTube_Shorts_vnY6tRr40NU.mp4",
                        total_bytes=973486,
                        parts=32,
                        resume_supported=True,
                        preview_demo=True,
                    )
                    dlg.top.update()
                    try:
                        expected_bg = "#121722" if opaque else "#0e141f"
                        assert dlg.top.cget("bg") == expected_bg
                        assert dlg.top.cget("bg") == dlg._pal["modal"]

                        exp_w = max(1, int(round(620 * scale)))
                        exp_h = max(1, int(round(672 * scale)))
                        max_w, max_h = dw_mod.max_client_size_for_work_area(tk_root, margin_x=12, margin_y=12)
                        assert dlg._expanded_h == exp_h
                        assert dlg.top.winfo_width() == min(exp_w, max_w)
                        if exp_h <= max_h:
                            assert dlg._compact_by_workarea is False
                            assert dlg.show_details is True
                            assert dlg.top.winfo_height() == exp_h
                        else:
                            assert dlg._compact_by_workarea is True
                            assert dlg.show_details is False
                            assert dlg.top.winfo_height() <= max_h
                            assert dlg.top.winfo_height() >= min(dlg._collapsed_h, max_h)

                        # Mockup sample state checks
                        assert dlg.lbl_pct.cget("text") == "38%"
                        assert dlg.lbl_connections.cget("text") == "32"
                        assert len(dlg.conn_table._rows) == 32
                        assert len(dlg.conn_table._slots) == 5
                        assert dlg.conn_table.hidden_below_count() == 27
                        assert "+ 27" in dlg.lbl_more_conns.cget("text")
                        assert "G:\\Downloads\\Video" in dlg.lbl_saving_to.cget("text")

                        # Tabs match redesigned pill copy
                        if lang == "en":
                            assert dlg.lbl_tab1.cget("text") == "Status"
                            assert dlg.lbl_tab2.cget("text") == "Speed limit"
                            assert dlg.lbl_tab3.cget("text") == "When done"
                            assert dlg.status_badge.cget("text") == "Receiving data"
                            assert dlg.resume_badge.cget("text") == "Yes"
                            assert dlg.btn_toggle.cget("text") == ("Hide details" if dlg.show_details else "Show details")
                        else:
                            assert dlg.lbl_tab1.cget("text") == "Status"
                            assert dlg.lbl_tab2.cget("text") == "Batas kecepatan"
                            assert dlg.lbl_tab3.cget("text") == "Saat selesai"
                            assert dlg.status_badge.cget("text") == "Menerima data"
                            assert dlg.resume_badge.cget("text") == "Ya"
                            assert dlg.btn_toggle.cget("text") == ("Sembunyikan detail" if dlg.show_details else "Tampilkan detail")

                        # No right-edge clipping in header or footer
                        assert dlg.btn_cancel.winfo_rootx() + dlg.btn_cancel.winfo_width() <= (
                            dlg.top.winfo_rootx() + dlg.top.winfo_width() - 4
                        )
                        assert dlg.btn_pause.winfo_rootx() + dlg.btn_pause.winfo_width() < dlg.btn_cancel.winfo_rootx()
                        assert dlg.status_badge.winfo_rootx() + dlg.status_badge.winfo_width() <= (
                            dlg.top.winfo_rootx() + dlg.top.winfo_width() - 4
                        )

                        # Keyboard-only focus ring suppression on initial show
                        assert dlg.btn_pause._should_show_focus_ring() is False

                        # DWM dark chrome applied
                        if sys.platform == "win32":
                            assert 20 in dwm_calls or 19 in dwm_calls
                            assert getattr(dlg.top, "_dark_titlebar_applied", False) is True
                            if getattr(sys.getwindowsversion(), "build", 0) >= 22000:
                                assert 35 in dwm_calls and 34 in dwm_calls and 36 in dwm_calls
                    finally:
                        dlg.close()
                    assert len(dlg._timers._ids) == 0
    finally:
        settings.data["reduced_motion"] = False
        settings.data["opaque_mode"] = False
        settings.set_language("id")


@pytest.mark.unit_stub
def test_c1_progress_dialog_scroll_and_details_toggle(tk_root, monkeypatch):
    """E2E pair: test_e2e_setting_autoclose_progress_pending_c3."""
    monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, **_kw: 1.0)
    monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, **_kw: 1.0)
    dw_mod.set_work_area_override((0, 0, 1920, 1040))
    settings.set_language("en")

    dlg = DownloadProgressDialog(
        parent=tk_root,
        task_id="c1_scroll",
        url="https://example.com/archive.zip",
        output_path=r"C:\Temp\archive.zip",
        total_bytes=1024 * 1024,
        parts=12,
        preview_demo=False,
    )
    dlg.top.update()
    try:
        assert len(dlg.conn_table._rows) == 12
        assert dlg.conn_table.hidden_below_count() == 7

        # Ensure set_rows does NOT invoke viewport.delete("all")
        del_calls = []
        monkeypatch.setattr(dlg.conn_table.viewport, "delete", lambda *a, **kw: del_calls.append(a))
        dlg.update_progress(256 * 1024, 1024 * 1024, 128 * 1024)
        assert del_calls == []

        # Scroll down 3 rows via wheel event
        class _Evt:
            delta = -120

        for _ in range(3):
            dlg.conn_table._on_mouse_wheel(_Evt())
        assert dlg.conn_table._scroll_offset == 3
        assert dlg.conn_table.hidden_below_count() == 4
        assert "+ 4 more" in dlg.lbl_more_conns.cget("text")

        # Toggle Hide details -> collapsed height < expanded height & Show details button remains fully above footer -> Show details restores height
        expanded_h = dlg.top.winfo_height()
        footer_div = dlg._root_panel.grid_slaves(row=1, column=0)[0]
        dlg.btn_toggle.event_generate("<ButtonPress-1>", x=8, y=8)
        dlg.btn_toggle.event_generate("<ButtonRelease-1>", x=8, y=8, state=0x0100)
        dlg.top.update()
        assert dlg.show_details is False
        assert dlg.btn_toggle.cget("text") == "Show details"
        assert dlg.btn_toggle.winfo_ismapped() == 1
        assert dlg.top.winfo_height() < expanded_h
        assert dlg.btn_toggle.winfo_rooty() + dlg.btn_toggle.winfo_height() <= footer_div.winfo_rooty()

        dlg.btn_toggle.event_generate("<ButtonPress-1>", x=8, y=8)
        dlg.btn_toggle.event_generate("<ButtonRelease-1>", x=8, y=8, state=0x0100)
        dlg.top.update()
        assert dlg.show_details is True
        assert dlg.btn_toggle.cget("text") == "Hide details"
        assert dlg.top.winfo_height() == expanded_h
    finally:
        dw_mod.set_work_area_override(None)
        dlg.close()


@pytest.mark.unit_stub
@pytest.mark.parametrize("lang", ["id", "en"])
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5])
def test_c1_collapsed_toggle_button_never_clipped_across_dpi_and_lang(tk_root, monkeypatch, lang, scale):
    """E2E pair: test_e2e_open_progress_queued_complete_and_new_dialogs_follow_language_save."""
    settings.set_language(lang)
    monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
    monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
    dlg = DownloadProgressDialog(
        parent=tk_root,
        task_id="c1_clip",
        url="https://example.com/clip.mp4",
        output_path=r"C:\Temp\clip.mp4",
        total_bytes=1024 * 1024,
        parts=8,
        preview_demo=True,
    )
    dlg.top.update()
    try:
        footer_div = dlg._root_panel.grid_slaves(row=1, column=0)[0]
        if dlg.show_details:
            dlg._toggle_details()
            dlg.top.update()
        assert dlg.show_details is False
        assert dlg.btn_toggle.winfo_ismapped() == 1
        assert dlg.btn_toggle.winfo_height() >= 18
        assert dlg.btn_toggle.winfo_rooty() + dlg.btn_toggle.winfo_height() <= footer_div.winfo_rooty()
        expected_txt = "Tampilkan detail" if lang == "id" else "Show details"
        assert dlg.btn_toggle.cget("text") == expected_txt
    finally:
        dw_mod.set_work_area_override(None)
        dlg.close()
