import os
import tkinter as tk
from unittest.mock import patch

import pytest

from idm_gui import app as app_mod
from idm_gui.app import IDMGUIApp
from idm_scheduler.queue import DownloadQueue, TaskStatus


@pytest.fixture
def d_lite_app(monkeypatch, tmp_path):
    monkeypatch.setattr(DownloadQueue, "load_from_file", lambda self, *a, **kw: None)
    monkeypatch.setattr(DownloadQueue, "save_to_file", lambda self, *a, **kw: None)

    root = tk.Tk()
    root.geometry("1040x620+20+20")
    app = IDMGUIApp(root)
    app.set_language("en")
    root.update()
    yield root, app, tmp_path
    try:
        app.server.stop()
    except Exception:
        pass
    try:
        if app.tray_icon:
            app.tray_icon.stop()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


@pytest.mark.unit_stub
def test_mixed_selection_pause_resume_remove_and_clear_rules(d_lite_app):
    """E2E pair: test_pause_resume_s3b_e2e.py::test_s3b_e2e_pause_resume_saves_bytes_toolbar_table_and_details & test_e2e_add_url_new_download_start_to_complete."""
    root, app, tmp_path = d_lite_app

    t_dl = app.queue.add_task("https://cdn.example.org/a.mp4", str(tmp_path / "a.mp4"))
    t_q = app.queue.add_task("https://cdn.example.org/b.zip", str(tmp_path / "b.zip"))
    t_p = app.queue.add_task("https://cdn.example.org/c.iso", str(tmp_path / "c.iso"))
    t_f = app.queue.add_task("https://cdn.example.org/d.tar.gz", str(tmp_path / "d.tar.gz"))
    t_c1 = app.queue.add_task("https://cdn.example.org/e.exe", str(tmp_path / "e.exe"))
    t_c2 = app.queue.add_task("https://cdn.example.org/f.pdf", str(tmp_path / "f.pdf"))

    app.queue.get_task(t_dl).status = TaskStatus.DOWNLOADING
    app.queue.get_task(t_q).status = TaskStatus.QUEUED
    app.queue.get_task(t_p).status = TaskStatus.PAUSED
    app.queue.get_task(t_f).status = TaskStatus.FAILED
    app.queue.get_task(t_c1).status = TaskStatus.COMPLETED
    app.queue.get_task(t_c2).status = TaskStatus.COMPLETED
    app._tick_ui()
    root.update()

    # 1. No selection: Pause disabled, Remove disabled, Clear finished enabled
    app.tree.selection_clear()
    assert app.btn_toggle_pause_resume.cget("state") == "disabled"
    assert app.btn_delete.cget("state") == "disabled"
    assert app.btn_clean.cget("state") == "normal"

    # 1b. Single statuses follow Queued->Start, Failed->Retry, Downloading->Pause
    app.tree.selection_set(t_dl)
    assert app.btn_toggle_pause_resume.cget("state") == "normal"
    assert app.btn_toggle_pause_resume.cget("text") == "Pause"

    app.tree.selection_set(t_q)
    assert app.btn_toggle_pause_resume.cget("state") == "normal"
    assert app.btn_toggle_pause_resume.cget("text") == "Start"

    app.tree.selection_set(t_f)
    assert app.btn_toggle_pause_resume.cget("state") == "normal"
    assert app.btn_toggle_pause_resume.cget("text") == "Retry"

    # 2. Only Completed (single or multiple): Pause/Resume disabled, Remove enabled
    app.tree.selection_set(t_c1)
    assert app.btn_toggle_pause_resume.cget("state") == "disabled"
    assert app.btn_delete.cget("state") == "normal"
    app.tree.selection_set([t_c1, t_c2])
    assert app.btn_toggle_pause_resume.cget("state") == "disabled"
    assert app.btn_delete.cget("state") == "normal"

    # 3. Mixed Downloading + Queued + Paused + Failed + Completed -> Pause shown, pauses ONLY Downloading (Queued stays Queued!)
    app.tree.selection_set([t_dl, t_q, t_p, t_f, t_c1])
    assert app.btn_toggle_pause_resume.cget("state") == "normal"
    assert app.btn_toggle_pause_resume.cget("text") == "Pause"
    assert app.btn_delete.cget("state") == "normal"

    app.btn_toggle_pause_resume.command()
    assert app.queue.get_task(t_dl).status == TaskStatus.PAUSED
    assert app.queue.get_task(t_q).status == TaskStatus.QUEUED
    assert app.queue.get_task(t_p).status == TaskStatus.PAUSED
    assert app.queue.get_task(t_f).status == TaskStatus.FAILED
    assert app.queue.get_task(t_c1).status == TaskStatus.COMPLETED

    # 4. No Downloading in selection, Queued present with Paused/Failed/Completed -> Start shown; starts Queued + resumes Paused/Failed
    assert app.btn_toggle_pause_resume.cget("text") == "Start"
    assert app.btn_toggle_pause_resume.cget("state") == "normal"

    resumed_ids = []
    with patch.object(app, "_run_task_thread", side_effect=lambda tid, **_kw: resumed_ids.append(tid)):
        app.btn_toggle_pause_resume.command()
        assert len(resumed_ids) == 3  # respects default max_simultaneous_downloads == 3
        waiting_ids = {t_dl, t_q, t_p, t_f} - set(resumed_ids)
        assert len(waiting_ids) == 1
        waiting_id = next(iter(waiting_ids))
        assert app.is_waiting_for_slot(waiting_id) is True
        # Releasing one slot advances the 4th selected item while keeping Completed untouched
        with app._task_ctrl_lock:
            app._release_slot_locked(resumed_ids[0])
        app._advance_slot_scheduler()
    assert set(resumed_ids) == {t_dl, t_q, t_p, t_f}
    assert app.queue.get_task(t_c1).status == TaskStatus.COMPLETED
    with app._task_ctrl_lock:
        app._reserved_slots.clear()
        app._waiting_slot_queue.clear()

    # 5. Indonesian labels for Queued ("Mulai") vs Failed ("Coba lagi") vs Downloading ("Jeda")
    app.set_language("id")
    app.queue.get_task(t_q).status = TaskStatus.QUEUED
    app.tree.selection_set([t_q, t_c1])
    app._sync_contextual_toolbar()
    assert app.btn_toggle_pause_resume.cget("text") == "Mulai"
    assert app.btn_delete.cget("text") == "Hapus"

    app.queue.get_task(t_f).status = TaskStatus.FAILED
    app.tree.selection_set([t_f, t_c1])
    app._sync_contextual_toolbar()
    assert app.btn_toggle_pause_resume.cget("text") == "Coba lagi"

    app.queue.get_task(t_dl).status = TaskStatus.DOWNLOADING
    app.tree.selection_set([t_dl, t_q])
    assert app.btn_toggle_pause_resume.cget("text") == "Jeda"


def test_keyboard_shortcuts_delete_esc_ctrl_a_enter(d_lite_app):
    root, app, tmp_path = d_lite_app

    done_file = tmp_path / "readme.txt"
    done_file.write_text("ok", encoding="utf-8")
    part_dir = tmp_path / "dest"
    part_dir.mkdir()

    t_done = app.queue.add_task("https://cdn.example.org/readme.txt", str(done_file))
    t_dl = app.queue.add_task("https://cdn.example.org/part.bin", str(part_dir / "part.bin"))
    app.queue.get_task(t_done).status = TaskStatus.COMPLETED
    app.queue.get_task(t_dl).status = TaskStatus.DOWNLOADING
    app._tick_ui()
    root.update()

    # Focus sidebar / root (not tree viewport), press Ctrl+A -> selects all rows
    app.btn_add.focus_force()
    root.update()
    root.event_generate("<Control-a>")
    root.update()
    assert set(app.tree.selection()) == {t_done, t_dl}

    # Press Escape -> clears selection
    root.event_generate("<Escape>")
    root.update()
    assert app.tree.selection() == ()
    assert app.btn_delete.cget("state") == "disabled"

    # Focus tree viewport, Ctrl+A then Esc inside tree viewport
    app.tree.viewport.focus_force()
    root.update()
    app.tree.viewport.event_generate("<Control-a>")
    root.update()
    assert set(app.tree.selection()) == {t_done, t_dl}
    app.tree.viewport.event_generate("<Escape>")
    root.update()
    assert app.tree.selection() == ()

    # Enter on Completed row opens file; Enter on Downloading row toggles Details panel (never opens folder)
    opened = []
    with patch("os.startfile", side_effect=lambda p: opened.append(p)):
        app.tree.selection_set(t_done)
        app.tree.viewport.focus_force()
        root.update()
        app.tree.viewport.event_generate("<Return>")
        root.update()
        assert opened == [str(done_file)]

        app.tree.selection_set(t_dl)
        app._sync_contextual_toolbar(allow_animate=False)
        root.update()
        assert app.details_panel.cur_width > 0
        app.tree.viewport.event_generate("<Return>")
        root.update()
        assert app.details_panel.cur_width == 0
        assert opened == [str(done_file)]

        app.tree.viewport.event_generate("<Return>")
        root.update()
        assert app.details_panel.cur_width > 0
        assert opened == [str(done_file)]

    # Delete key while typing inside search_entry must NOT delete selected row
    app.tree.selection_set(t_done)
    app.search_entry.focus_force()
    root.update()
    with patch.object(app_mod.messagebox, "askyesno") as mock_ask:
        app.search_entry.event_generate("<Delete>")
        root.update()
        mock_ask.assert_not_called()
    assert app.queue.get_task(t_done) is not None

    # Delete key on tree/root triggers delete with confirmation (Cancel keeps, OK removes)
    app.tree.viewport.focus_force()
    root.update()
    with patch.object(app_mod.messagebox, "askyesno", return_value=False) as mock_ask:
        app.tree.viewport.event_generate("<Delete>")
        root.update()
        assert mock_ask.call_count == 1
    assert app.queue.get_task(t_done) is not None

    with patch.object(app_mod.messagebox, "askyesno", return_value=True) as mock_ask:
        app.tree.viewport.event_generate("<Delete>")
        root.update()
        assert mock_ask.call_count == 1
    assert app.queue.get_task(t_done) is None
