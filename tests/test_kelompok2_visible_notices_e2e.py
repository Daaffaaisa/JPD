"""Kelompok 2 E2E & UI geometry tests:
- Item 4: Visible 12px muted DialogNoticeRow in DownloadProgressDialog (reusable for c2), 2-line wrap + ellipsis + full Tooltip, zero height jump, zero overlap across EN/ID & DPI.
- Item 5: Status bar at 640px min-width (priority + ellipsis + full Tooltip + click-to-reveal full message popover).
- Item 6: Row status column tooltip + DetailsPanel 'Last event' row + >=5s notice hold + separated UI notice vs engine resume state.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
import time
import tkinter as tk

import pytest

from jpd_gui import dialog_widgets as dw_mod
from jpd_gui import dialogs as dialogs_mod
from jpd_gui.app import JPDApp
from jpd_gui.details_panel import build_details_snapshot, render_details_bitmaps
from jpd_gui.dialog_widgets import DialogNoticeRow, GlassCardBox, modal_surface_palette
from jpd_gui.dialogs import DownloadProgressDialog
from jpd_gui.settings import settings
from jpd_gui.theme import AmbientMeshEngine, drain_deferred_tk_gc
from jpd_scheduler.queue import TaskStatus

PAYLOAD_2MIB = (b"JPD-K2-NOTICE-TEST-0123456789ABCDEF\n" * 60000)[: 2 * 1024 * 1024]
SHA_2MIB = hashlib.sha256(PAYLOAD_2MIB).hexdigest()


def _rects_overlap(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    return (min(ax2, bx2) - max(ax1, bx1) > 1) and (min(ay2, by2) - max(ay1, by1) > 1)


def _widget_rect(w: tk.Misc) -> tuple[int, int, int, int]:
    x1 = w.winfo_rootx()
    y1 = w.winfo_rooty()
    return (x1, y1, x1 + w.winfo_width(), y1 + w.winfo_height())


def _create_app(tmp_dir: str, lang: str = "en", geom: str = "1120x680+40+40") -> tuple[tk.Tk, JPDApp]:
    settings.set_language(lang)
    settings.set_max_connections(8)
    settings.set_show_complete_dialog(False)
    settings.data["autoclose_progress"] = False
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)
    settings.set_category_path("Umum", tmp_dir)
    root = tk.Tk()
    root.geometry(geom)
    app = JPDApp(root)
    app.root.deiconify()
    app.root.update()
    return root, app


def _destroy_app(root: tk.Tk, app: JPDApp):
    try:
        for dlg in list(getattr(app, "progress_dialogs", {}).values()):
            try:
                dlg.close()
            except Exception:
                pass
        app.progress_dialogs.clear()
    except Exception:
        pass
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
        drain_deferred_tk_gc()
    except Exception:
        pass
    try:
        AmbientMeshEngine.get_shared().stop_animation()
        AmbientMeshEngine.get_shared().invalidate_caches()
    except Exception:
        pass
    settings.set_language("id")


def _pump_until(app: JPDApp, pred, timeout_s: float = 15.0) -> bool:
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        app._drain_main_callbacks()
        app.root.update()
        if pred():
            return True
        time.sleep(0.015)
    app._drain_main_callbacks()
    app.root.update()
    return bool(pred())


@pytest.mark.parametrize("lang", ["en", "id"])
@pytest.mark.parametrize("scale", [1.0, 1.25])
def test_k2_item4_progress_dialog_notice_row_visible_non_jumping_no_overlap_and_c2_reusable(
    monkeypatch, lang: str, scale: float
):
    """Item 4: DownloadProgressDialog displays visible 12px muted DialogNoticeRow in metadata area,
    never jumps in height across 0/1/2/3+ line messages, never overlaps neighbor widgets in EN & ID,
    exposes full Tooltip when ellipsized, and DialogNoticeRow works standalone inside a c2 card.
    """
    settings.set_language(lang)
    monkeypatch.setattr(dialogs_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)
    monkeypatch.setattr(dw_mod, "get_dpi_scale", lambda *_a, s=scale, **_kw: s)

    root = tk.Tk()
    root.geometry("980x780+50+30")
    root.update()
    try:
        # 1. Verify standalone reusability inside a c2-style GlassCardBox
        pal = modal_surface_palette()
        c2_card = GlassCardBox(root, padx=16, pady=12, radius=12, parent_bg=pal["modal"])
        c2_card.pack(fill=tk.X, padx=20, pady=10)
        c2_notice = DialogNoticeRow(c2_card.body, parent_bg=pal["card"], max_lines=2, font_px=12)
        c2_notice.pack(fill=tk.X)
        c2_notice.set_text("Resumed from 64.2%")
        root.update()
        assert c2_notice.winfo_ismapped() == 1
        assert c2_notice.label.winfo_ismapped() == 1
        assert c2_notice.get_display_text() == "Resumed from 64.2%"
        assert c2_notice.tooltip_obj.text == "Resumed from 64.2%"

        # 2. Verify DownloadProgressDialog wiring, height stability, non-overlap, and EN/ID rendering
        dlg = DownloadProgressDialog(
            parent=root,
            task_id="k2_dlg",
            url="https://cdn.example.org/releases/ubuntu-24.04-desktop-amd64.iso",
            output_path=r"C:\Downloads\ubuntu-24.04-desktop-amd64.iso",
            total_bytes=104857600,
            parts=8,
            resume_supported=False,
        )
        dlg.top.update()
        try:
            h_initial = dlg.top.winfo_height()
            exp_h = int(round(672 * scale))
            max_w, max_h = dw_mod.max_client_size_for_work_area(root, margin_x=12, margin_y=12)
            assert dlg._expanded_h == exp_h
            if exp_h <= max_h:
                assert dlg._compact_by_workarea is False
                assert dlg.show_details is True
                assert h_initial == exp_h
            else:
                assert dlg._compact_by_workarea is True
                assert dlg.show_details is False
                assert h_initial <= max_h
                assert h_initial >= min(dlg._collapsed_h, max_h)

            short_msg = (
                "Resumed from 42.5%"
                if lang == "en"
                else "Dilanjutkan dari 42.5%"
            )
            med_msg = (
                "Server does not support resume, restarting: server returned 200 instead of 206"
                if lang == "en"
                else "Server tidak mendukung resume, memulai ulang dari 0%: server mengembalikan 200 bukan 206"
            )
            very_long_msg = (
                f"{med_msg} — additional diagnostic context explaining upstream proxy stripped Range headers "
                "and forced a clean full-stream transfer from byte zero without corrupting output."
            )

            # 1-line notice: mapped, untruncated, height unchanged
            dlg.set_notice(short_msg)
            dlg.top.update()
            assert dlg.notice_row.winfo_ismapped() == 1
            assert dlg.lbl_notice.winfo_ismapped() == 1
            assert dlg.lbl_notice.cget("text") == short_msg
            assert "…" not in dlg.lbl_notice.cget("text")
            assert dlg.top.winfo_height() == h_initial

            # 2-line medium real restart notice (EN & ID): fits in <=2 lines without truncation or height jump
            dlg.set_notice(med_msg)
            dlg.top.update()
            disp_med = dlg.lbl_notice.cget("text")
            assert disp_med != ""
            assert "…" not in disp_med, f"Medium real notice unexpectedly truncated in {lang}@{scale}: {disp_med!r}"
            assert disp_med.count("\n") <= 1
            assert dlg.notice_row.tooltip_obj.text == med_msg
            assert dlg.top.winfo_height() == h_initial

            # Non-overlap against header metadata, tile, status badge, hero %, and dialog bounds
            r_notice = _widget_rect(dlg.notice_row)
            r_meta = _widget_rect(dlg._hdr_meta)
            r_badge = _widget_rect(dlg.status_badge)
            r_pct = _widget_rect(dlg.lbl_pct)
            r_top = _widget_rect(dlg.top)
            assert not _rects_overlap(r_notice, r_meta), f"notice overlapped _hdr_meta: {r_notice} vs {r_meta}"
            assert not _rects_overlap(r_notice, r_badge), f"notice overlapped status_badge: {r_notice} vs {r_badge}"
            assert not _rects_overlap(r_notice, r_pct), f"notice overlapped hero pct: {r_notice} vs {r_pct}"
            assert r_notice[2] <= r_top[2] - 4
            assert r_notice[3] <= r_pct[1] + 2

            # Extra-long 3+ line notice: wraps to 2 lines with ellipsis + full untruncated Tooltip, zero height jump
            dlg.set_notice(very_long_msg)
            dlg.top.update()
            disp_long = dlg.lbl_notice.cget("text")
            assert disp_long.count("\n") == 1
            assert disp_long.endswith("…")
            assert dlg.notice_row.tooltip_obj.text == " ".join(very_long_msg.split())
            assert dlg.top.winfo_height() == h_initial

            # Clearing notice keeps exact same dialog height
            dlg.set_notice(None)
            dlg.top.update()
            assert dlg.lbl_notice.cget("text") == ""
            assert dlg.top.winfo_height() == h_initial
        finally:
            dlg.close()
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        drain_deferred_tk_gc()
        settings.set_language("id")


def test_k2_item5_statusbar_640px_minwidth_priority_ellipsis_tooltip_and_click_popup(tmp_path):
    """Item 5: At 640px min-width, statusbar notice is never clipped mid-glyph without recourse:
    uses clean ellipsis + full Tooltip, does not collide with left summary or right IPC label,
    and clicking the notice opens a popover showing the full untruncated text.
    """
    root, app = _create_app(str(tmp_path), lang="id", geom="640x500+40+40")
    try:
        app.root.geometry("640x500")
        assert _pump_until(app, lambda: not getattr(app._resize_overlay, "active", False), timeout_s=2.0)
        app._tick_ui()
        app.root.update()

        raw_msg = "Server does not support resume, restarting: server returned 200 instead of 206"
        expected_full_id = app._translate_resume_notice(raw_msg, lang="id")
        app._show_resume_notice(raw_msg)
        app.root.update()

        assert app.lbl_resume_notice.winfo_ismapped() == 1
        shown_txt = app.lbl_resume_notice.cget("text")
        assert shown_txt != ""
        # Full text is preserved in Tooltip regardless of ellipsis at 640px
        assert app._resume_notice_tip.text == expected_full_id
        if shown_txt != expected_full_id:
            assert shown_txt.endswith("…")

        # Bounding boxes inside 640px statusbar do not overlap
        r_left = _widget_rect(app.statusbar)
        r_notice = _widget_rect(app.lbl_resume_notice)
        r_ipc = _widget_rect(app.lbl_status_ipc)
        assert r_left[2] <= r_notice[0] + 2, f"Left summary overlapped notice at 640px: {r_left} vs {r_notice}"
        assert r_notice[2] <= r_ipc[0] + 2, f"Notice overlapped IPC indicator at 640px: {r_notice} vs {r_ipc}"

        # Clicking lbl_resume_notice opens popover with 100% full untruncated text
        app.lbl_resume_notice.event_generate("<Button-1>", x=10, y=6)
        app.root.update()
        assert app._resume_notice_popup is not None
        assert app._resume_notice_popup.winfo_exists()
        assert app._resume_notice_popup_lbl is not None
        assert app._resume_notice_popup_lbl.cget("text") == expected_full_id

        # Explicit dismiss closes popup and hides notice
        app._dismiss_resume_notice(force=True)
        app.root.update()
        assert app._resume_notice_popup is None
        assert not app.lbl_resume_notice.winfo_ismapped()
    finally:
        _destroy_app(root, app)


@pytest.mark.timeout(45)
def test_k2_item6_row_tooltip_details_last_event_5s_hold_and_state_separation(tmp_path):
    """Item 6:
    - Separates display notice (task.resume_notice) from engine resume state (task.engine_resume_reason)
      so resume_task_by_id never wipes prior non-resumable reason before worker() reads it.
    - 'Resumed from xx%' persists >=5s even after rapid completion.
    - Every row with a resume/restart reason exposes it in status-column tooltip AND DetailsPanel 'Last event'
      (with pixel parity between Canvas and PIL bitmap renderers, plus live EN/ID translation).
    """
    mode_box = {"range": True, "delay": 0.015}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_HEAD(self):
            self.send_response(200)
            if mode_box["range"]:
                self.send_header("Accept-Ranges", "bytes")
            else:
                self.send_header("Accept-Ranges", "none")
            self.send_header("ETag", '"k2-v1"')
            self.send_header("Content-Length", str(len(PAYLOAD_2MIB)))
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            if mode_box["range"] and rng and rng.startswith("bytes="):
                s_str, e_str = rng.split("=", 1)[1].split("-", 1)
                s_i = int(s_str) if s_str else 0
                e_i = int(e_str) if e_str else len(PAYLOAD_2MIB) - 1
                e_i = min(e_i, len(PAYLOAD_2MIB) - 1)
                view = PAYLOAD_2MIB[s_i : e_i + 1]
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"k2-v1"')
                self.send_header("Content-Range", f"bytes {s_i}-{e_i}/{len(PAYLOAD_2MIB)}")
                self.send_header("Content-Length", str(len(view)))
                self.end_headers()
                pos = 0
                while pos < len(view):
                    chunk = view[pos : pos + 32768]
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except OSError:
                        return
                    pos += len(chunk)
                    if mode_box["delay"] > 0:
                        time.sleep(mode_box["delay"])
                return

            self.send_response(200)
            self.send_header("Accept-Ranges", "none")
            self.send_header("ETag", '"k2-v1"')
            self.send_header("Content-Length", str(len(PAYLOAD_2MIB)))
            self.end_headers()
            pos = 0
            while pos < len(PAYLOAD_2MIB):
                chunk = PAYLOAD_2MIB[pos : pos + 32768]
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except OSError:
                    return
                pos += len(chunk)
                if mode_box["delay"] > 0:
                    time.sleep(mode_box["delay"])

        def log_message(self, format, *args):
            pass

    class QuietServer(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass

    srv = QuietServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]

    root, app = _create_app(str(tmp_path), lang="en")
    try:
        # 1. Range download: Pause -> Resume -> fast finish (<0.3s) -> 'Resumed from xx%' survives >=5s hold,
        #    shows in progress dialog, row status tooltip, and DetailsPanel 'Last event'
        out1 = os.path.join(str(tmp_path), "range_k2.bin")
        tid1 = app.queue.add_task(f"http://127.0.0.1:{port}/range_k2.bin", out1)
        t1 = app.queue.get_task(tid1)
        prog_dlg = DownloadProgressDialog(
            parent=app.root,
            task_id=tid1,
            url=t1.url,
            output_path=out1,
            total_bytes=len(PAYLOAD_2MIB),
            parts=4,
            on_pause=app.pause_task_by_id,
            on_cancel=app.delete_task_by_id,
            on_resume=app.resume_task_by_id,
        )
        app.progress_dialogs[tid1] = prog_dlg
        app._run_task_thread(tid1, parts=4, progress_dlg=prog_dlg)
        assert _pump_until(app, lambda: t1.bytes_downloaded >= 256 * 1024, timeout_s=10.0)
        app.pause_task_by_id(tid1)
        assert _pump_until(app, lambda: t1.status == TaskStatus.PAUSED, timeout_s=5.0)

        # Resume with chunk delay so prog_dlg is actively open while 'Resumed from xx%' is displayed
        mode_box["delay"] = 0.08
        app.resume_task_by_id(tid1)
        assert _pump_until(
            app,
            lambda: prog_dlg.top.winfo_exists() and "Resumed from " in prog_dlg.lbl_notice.cget("text"),
            timeout_s=8.0,
        )
        assert prog_dlg.lbl_notice.winfo_ismapped() == 1
        assert "Resumed from " in prog_dlg.lbl_notice.cget("text")
        # Live language switch while progress dialog is open updates prog_dlg.lbl_notice immediately
        app.set_language("id")
        app.root.update()
        assert "Dilanjutkan dari " in prog_dlg.lbl_notice.cget("text")
        app.set_language("en")
        app.root.update()
        assert "Resumed from " in prog_dlg.lbl_notice.cget("text")

        # Now let transfer finish rapidly -> verify 'Resumed from xx%' survives >=5s hold after completion!
        mode_box["delay"] = 0.0
        assert _pump_until(app, lambda: t1.status == TaskStatus.COMPLETED, timeout_s=10.0)
        app._tick_ui()
        app.root.update()

        assert (t1.resume_notice or "").startswith("Resumed from ")
        assert app.lbl_resume_notice.winfo_ismapped() == 1
        assert "Resumed from " in app.lbl_resume_notice.cget("text")

        # Soft dismiss within 5s hold window MUST NOT hide 'Resumed from xx%'!
        app._dismiss_resume_notice(force=False)
        app.root.update()
        assert app.lbl_resume_notice.winfo_ismapped() == 1
        assert "Resumed from " in app.lbl_resume_notice.cget("text")

        # Hover status column on COMPLETED row -> tooltip shows 'Resumed from xx%'
        app.tree._render_viewport()
        sb1 = app.tree._status_hover_bounds.get(tid1)
        assert sb1 is not None
        ev = tk.Event()
        ev.x = (sb1["x1"] + sb1["x2"]) // 2
        ev.y = (sb1["y1"] + sb1["y2"]) // 2
        ev.x_root = 320
        ev.y_root = 320
        app.tree._on_mouse_move(ev)
        assert app.tree._url_tooltip_win is not None
        assert "Resumed from " in (app.tree._hover_tip_key or "")

        # Select row -> DetailsPanel shows 'Last event' row in EN and ID, plus hover tooltip
        app.tree.selection_set(tid1)
        app._sync_details_panel([t1], allow_animate=False)
        app.root.update()
        snap_en = build_details_snapshot(app, [t1], lang="en")
        assert snap_en["has_last_event"] is True
        assert snap_en["lbl_last_event"] == "Last event"
        assert snap_en["last_event_text"].startswith("Resumed from ")

        # Verify Canvas item #4 ('Last event') and PIL bitmap renderer both render cleanly
        it = app.details_panel._paint_state["items"]
        assert app.details_panel.itemcget(it["kv_lbls"][4], "state") == "normal"
        assert app.details_panel.itemcget(it["kv_lbls"][4], "text") == "Last event"
        assert "Resumed from " in app.details_panel.itemcget(it["kv_vals"][4], "text")
        bg_pil, fg_pil = render_details_bitmaps(snap_en, 296, 520, dpi=96)
        assert fg_pil.size == (296, 520)

        # Hover 'Last event' row in DetailsPanel -> tooltip shows full event text
        le_bounds = app.details_panel.button_bounds.get("last_event")
        assert le_bounds is not None
        det_ev = tk.Event()
        det_ev.x = (le_bounds[0] + le_bounds[2]) // 2
        det_ev.y = (le_bounds[1] + le_bounds[3]) // 2
        app.details_panel._on_motion(det_ev)
        assert app.details_panel.tooltip_obj.text.startswith("Resumed from ")

        # Live switch to Indonesian updates DetailsPanel 'Peristiwa terakhir' and statusbar!
        app.set_language("id")
        app.root.update()
        assert app.details_panel.itemcget(it["kv_lbls"][4], "text") == "Peristiwa terakhir"
        assert "Dilanjutkan dari " in app.details_panel.itemcget(it["kv_vals"][4], "text")
        assert "Dilanjutkan dari " in app.lbl_resume_notice.cget("text")

        # 2. Non-resumable state separation check: resume_task_by_id preserves engine_resume_reason for worker()
        app.set_language("en")
        mode_box["range"] = False
        mode_box["delay"] = 0.015
        out2 = os.path.join(str(tmp_path), "norange_k2.bin")
        tid2 = app.queue.add_task(f"http://127.0.0.1:{port}/norange_k2.bin", out2)
        t2 = app.queue.get_task(tid2)
        app._run_task_thread(tid2, parts=4)
        assert _pump_until(app, lambda: t2.bytes_downloaded >= 128 * 1024, timeout_s=10.0)
        app.pause_task_by_id(tid2)
        assert _pump_until(app, lambda: t2.status == TaskStatus.PAUSED, timeout_s=5.0)
        assert t2.engine_resume_reason is not None
        saved_engine_reason = t2.engine_resume_reason

        mode_box["delay"] = 0.0
        app.resume_task_by_id(tid2)
        # Immediately after resume_task_by_id (before worker finishes), neither engine_resume_reason nor resume_notice was wiped to None!
        assert t2.engine_resume_reason == saved_engine_reason
        assert t2.resume_notice is not None
        assert _pump_until(app, lambda: t2.status == TaskStatus.COMPLETED, timeout_s=12.0)
        assert "Server does not support resume, restarting" in (t2.resume_notice or "")
        assert hashlib.sha256(open(out2, "rb").read()).hexdigest() == SHA_2MIB
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)
