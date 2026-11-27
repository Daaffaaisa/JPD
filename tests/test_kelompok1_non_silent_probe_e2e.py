"""Kelompok 1 E2E & engine tests: non-lossy tri-state probe, lightweight Range verification,
and zero silent 0% resets across non-Range, HEAD-without-CL, chunked, and gzip servers.
"""
from __future__ import annotations

import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
import socket
import threading
import time
import tkinter as tk
from typing import Optional

import pytest

from idm_core.engine import DownloadEngine
from idm_gui.app import IDMGUIApp
from idm_gui.i18n import tr
from idm_gui.settings import settings
from idm_gui.theme import AmbientMeshEngine, RoundedButton
from idm_scheduler.queue import TaskStatus

PAYLOAD_3MIB = (b"JPD-K1-3MIB-DATA-BLOCK-0123456789ABCDEF\n" * 80000)[: 3 * 1024 * 1024]
assert len(PAYLOAD_3MIB) == 3 * 1024 * 1024
SHA_3MIB = hashlib.sha256(PAYLOAD_3MIB).hexdigest()
GZIP_3MIB = gzip.compress(PAYLOAD_3MIB, compresslevel=1)

PAYLOAD_24MIB = PAYLOAD_3MIB * 8
assert len(PAYLOAD_24MIB) == 24 * 1024 * 1024
SHA_24MIB = hashlib.sha256(PAYLOAD_24MIB).hexdigest()
GZIP_24MIB = gzip.compress(PAYLOAD_24MIB, compresslevel=1)


class _VariantServerState:
    def __init__(self, payload: bytes, mode: str, gzip_payload: Optional[bytes] = None):
        self.lock = threading.Lock()
        self.payload = payload
        self.gzip_payload = gzip_payload
        self.mode = mode
        # Modes:
        # - "ignore_range"          : HEAD 200 w/ CL (omits Accept-Ranges), GET ignores Range -> 200 w/ CL
        # - "head_lies_ar_ignore"   : HEAD 200 lies Accept-Ranges: bytes + CL, GET ignores Range -> 200 w/ CL
        # - "head_no_cl"            : HEAD 200 without CL, GET ignores Range -> 200 w/ CL
        # - "chunked"               : HEAD 200 chunked without CL, GET 200 Transfer-Encoding: chunked
        # - "gzip"                  : HEAD 200 Content-Encoding: gzip, GET 200 gzipped body
        # - "probe_206_then_200"    : bytes=0-0 returns 206 w/ Content-Range, multi-part Range returns 200
        # - "range_ok"              : standard RFC 7233 206 server
        # - "range_206_no_cr"       : broken server returning 206 WITHOUT Content-Range header
        self.etag = '"k1-etag-v1"'
        self.last_modified = "Fri, 27 Nov 2026 12:00:00 GMT"
        self.chunk_size = 32768
        self.chunk_delay_s = 0.0
        self.head_requests = 0
        self.get_requests = 0
        self.range_headers_seen: list[Optional[str]] = []
        self.wire_bytes_sent = 0
        self.hold_probe_event: Optional[threading.Event] = None


def _start_variant_server(state: _VariantServerState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _write_body(self, data: bytes, chunked: bool = False):
            pos = 0
            n = len(data)
            while pos < n:
                with state.lock:
                    csize = state.chunk_size
                    delay_s = state.chunk_delay_s
                piece = data[pos : pos + csize]
                try:
                    if chunked:
                        header = f"{len(piece):X}\r\n".encode("ascii")
                        self.wfile.write(header)
                        self.wfile.write(piece)
                        self.wfile.write(b"\r\n")
                    else:
                        self.wfile.write(piece)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                with state.lock:
                    state.wire_bytes_sent += len(piece)
                pos += len(piece)
                if delay_s > 0:
                    time.sleep(delay_s)
            if chunked:
                try:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except OSError:
                    return

        def do_HEAD(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/target.bin")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            hold_ev = state.hold_probe_event
            if hold_ev is not None:
                hold_ev.wait(timeout=5.0)
            with state.lock:
                state.head_requests += 1
                mode = state.mode
                raw = state.payload
                gz = state.gzip_payload
                etag = state.etag
                lm = state.last_modified

            self.send_response(200)
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", lm)
            if mode in ("range_ok", "head_lies_ar_ignore", "probe_206_then_200", "range_206_no_cr"):
                self.send_header("Accept-Ranges", "bytes")
            if mode == "gzip":
                body = gz if gz is not None else gzip.compress(raw, compresslevel=1)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
            elif mode in ("head_no_cl", "chunked"):
                self.close_connection = True
            else:
                self.send_header("Content-Length", str(len(raw)))
            self.end_headers()

        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/target.bin")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            rng = self.headers.get("Range")
            if rng == "bytes=0-0" and state.hold_probe_event is not None:
                state.hold_probe_event.wait(timeout=5.0)
            with state.lock:
                state.get_requests += 1
                state.range_headers_seen.append(rng)
                mode = state.mode
                raw = state.payload
                gz = state.gzip_payload
                etag = state.etag
                lm = state.last_modified

            if mode == "gzip":
                body = gz if gz is not None else gzip.compress(raw, compresslevel=1)
                self.send_response(200)
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", lm)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self._write_body(body, chunked=False)
                return

            if mode == "chunked":
                self.send_response(200)
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", lm)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self._write_body(raw, chunked=True)
                return

            if mode == "range_206_no_cr" and rng:
                # Broken server sends 206 without Content-Range header
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", "1" if rng == "bytes=0-0" else str(len(raw)))
                self.end_headers()
                self._write_body(raw[:1] if rng == "bytes=0-0" else raw)
                return

            can_honor_range = (
                (mode == "range_ok" and bool(rng))
                or (mode == "probe_206_then_200" and rng == "bytes=0-0")
            )
            if can_honor_range and rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str) if s_str else 0
                end = int(e_str) if e_str else len(raw) - 1
                end = min(end, len(raw) - 1)
                piece = raw[start : end + 1]
                self.send_response(206)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", lm)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(raw)}")
                self.send_header("Content-Length", str(len(piece)))
                self.end_headers()
                self._write_body(piece)
                return

            # Non-Range 200 OK full body
            self.send_response(200)
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", lm)
            if mode == "head_lies_ar_ignore":
                self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self._write_body(raw)

        def log_message(self, format, *args):
            pass

    class QuietServer(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, request, client_address):
            pass

    srv = QuietServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(524288)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _create_app(tmp_dir: str, max_conns: int = 8, lang: str = "en") -> tuple[tk.Tk, IDMGUIApp]:
    settings.set_language(lang)
    settings.set_max_connections(max_conns)
    settings.set_show_complete_dialog(False)
    settings.set_play_sound_on_complete(False)
    settings.set_confirm_on_delete(False)
    for cat in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat, tmp_dir)
    root = tk.Tk()
    root.geometry("1120x680+40+40")
    app = IDMGUIApp(root)
    app.root.deiconify()
    app.root.update()
    try:
        app.root.clipboard_clear()
    except Exception:
        pass
    return root, app


def _destroy_app(root: tk.Tk, app: IDMGUIApp):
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
        from idm_gui.theme import drain_deferred_tk_gc
        drain_deferred_tk_gc()
    except Exception:
        pass
    try:
        AmbientMeshEngine.get_shared().stop_animation()
        AmbientMeshEngine.get_shared().invalidate_caches()
    except Exception:
        pass
    settings.set_language("id")


def _click_rounded_button(btn: RoundedButton):
    btn.update_idletasks()
    w = max(4, btn.winfo_width() // 2)
    h = max(4, btn.winfo_height() // 2)
    btn.event_generate("<Enter>", x=w, y=h)
    btn.event_generate("<ButtonPress-1>", x=w, y=h)
    btn.event_generate("<ButtonRelease-1>", x=w, y=h)


def _find_button_by_text(parent: tk.Misc, target_text: str) -> Optional[RoundedButton]:
    for child in parent.winfo_children():
        if isinstance(child, RoundedButton) and getattr(child, "text", "") == target_text:
            return child
        found = _find_button_by_text(child, target_text)
        if found is not None:
            return found
    return None


def _run_new_download_flow_in_mainloop(
    app: IDMGUIApp,
    url: str,
    state: _VariantServerState,
    *,
    wait_for_probe: bool = True,
    timeout_s: float = 25.0,
) -> str:
    """Drives real New download -> AddUrlDialog -> DownloadInfoDialog -> Start inside real root.mainloop()."""
    result: dict[str, Optional[str]] = {"task_id": None, "error": None}
    existing_ids = {t.task_id for t in app.queue.list_tasks()}
    stage = {"step": "click_new", "probe_wait_started": 0.0}
    deadline = time.perf_counter() + timeout_s

    def _driver():
        if time.perf_counter() > deadline:
            result["error"] = f"Timed out in stage={stage['step']}"
            app.root.quit()
            return

        try:
            st = stage["step"]
            if st == "click_new":
                try:
                    app.root.clipboard_clear()
                except Exception:
                    pass
                _click_rounded_button(app.btn_add)
                stage["step"] = "fill_add_url"
            elif st == "fill_add_url":
                add_dlg = getattr(app, "_add_url_dialog", None)
                if add_dlg is not None and add_dlg.top.winfo_exists():
                    add_dlg.url_var.set(url)
                    add_dlg.top.update_idletasks()
                    _click_rounded_button(add_dlg.btn_ok)
                    stage["step"] = "wait_info_dlg"
            elif st == "wait_info_dlg":
                info_title = tr("dlg_info_title")
                start_txt = tr("dlg_info_start_download")
                for w in app.root.winfo_children():
                    if isinstance(w, tk.Toplevel) and w.winfo_exists() and w.title() == info_title:
                        if stage["probe_wait_started"] == 0.0:
                            stage["probe_wait_started"] = time.perf_counter()
                        probe_done = (state.head_requests + state.get_requests) >= 1 and (
                            time.perf_counter() - stage["probe_wait_started"] >= 0.08
                        )
                        if (not wait_for_probe) or probe_done or (time.perf_counter() - stage["probe_wait_started"] > 2.5):
                            btn_start = _find_button_by_text(w, start_txt)
                            if btn_start is not None:
                                _click_rounded_button(btn_start)
                                stage["step"] = "wait_complete"
                                break
            elif st == "wait_complete":
                cur_tasks = [t for t in app.queue.list_tasks() if t.task_id not in existing_ids]
                if cur_tasks:
                    t = cur_tasks[0]
                    result["task_id"] = t.task_id
                    if t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                        app._tick_ui()
                        app.root.update_idletasks()
                        app.root.quit()
                        return
        except Exception as exc:
            result["error"] = repr(exc)
            app.root.quit()
            return

        app.root.after(20, _driver)

    app.root.after(20, _driver)
    app.root.mainloop()
    assert result["error"] is None, f"Mainloop flow failed: {result['error']}"
    assert result["task_id"] is not None, "No task created from New download -> Start"
    return result["task_id"]


@pytest.mark.timeout(90)
@pytest.mark.parametrize(
    ("mode", "size_label"),
    [
        ("ignore_range", "3mb"),
        ("ignore_range", "24mb"),
        ("head_no_cl", "3mb"),
        ("head_no_cl", "24mb"),
        ("chunked", "3mb"),
        ("chunked", "24mb"),
        ("gzip", "3mb"),
        ("gzip", "24mb"),
    ],
)
def test_k1_e2e_new_download_start_non_range_variants_no_waste_and_visible_notice(
    tmp_path, monkeypatch, mode: str, size_label: str
):
    """Kelompok 1 #3: Real mainloop New download -> Start across non-Range, HEAD-no-CL, chunked, and gzip
    for 3 MiB and 24 MiB must (a) waste zero parallel bytes, (b) populate & show notice, and (c) match SHA-256.
    """
    payload = PAYLOAD_3MIB if size_label == "3mb" else PAYLOAD_24MIB
    expected_sha = SHA_3MIB if size_label == "3mb" else SHA_24MIB
    gz_payload = GZIP_3MIB if size_label == "3mb" else GZIP_24MIB
    expected_wire = len(gz_payload) if mode == "gzip" else len(payload)

    state = _VariantServerState(payload, mode=mode, gzip_payload=gz_payload)
    srv, th = _start_variant_server(state)
    port = srv.server_address[1]
    root, app = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        # Ensure real production DownloadInfoDialog probe_worker runs just like desktop runtime
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        url = f"http://127.0.0.1:{port}/{mode}_{size_label}.bin"
        tid = _run_new_download_flow_in_mainloop(app, url, state, wait_for_probe=True, timeout_s=30.0)

        task = app.queue.get_task(tid)
        assert task is not None
        assert task.status == TaskStatus.COMPLETED, f"Expected COMPLETED, got {task.status} (err={task.error})"

        # (a) No wasted multi-part download: wire bytes <= file_size + small probe buffer tolerance (256 KiB),
        #     and never 8 parallel connections.
        tolerance = 256 * 1024
        assert state.wire_bytes_sent <= expected_wire + tolerance, (
            f"[{mode}/{size_label}] Wasted download bytes: sent={state.wire_bytes_sent}, "
            f"expected<={expected_wire + tolerance} (get_requests={state.get_requests})"
        )
        assert state.get_requests <= 2, (
            f"[{mode}/{size_label}] Expected single-connection download (<=2 GETs incl. probe), got {state.get_requests}"
        )

        # (b) Notice is populated on task AND visibly mapped in UI
        assert (task.resume_notice or "").strip() != "", f"[{mode}/{size_label}] task.resume_notice was empty!"
        assert app.lbl_resume_notice.winfo_ismapped(), f"[{mode}/{size_label}] lbl_resume_notice not mapped!"
        assert app.lbl_resume_notice.cget("text").strip() != ""

        # (c) Output file SHA-256 matches exact payload
        assert _sha256_file(task.output_path) == expected_sha
    finally:
        _destroy_app(root, app)
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)


@pytest.mark.timeout(45)
def test_k1_probe_preserves_tri_state_metadata_and_rejects_blind_known_size(tmp_path, monkeypatch):
    """Kelompok 1 #1: DownloadInfoDialog preserves (size, tri-state accept_ranges True/False/None,
    ETag, Last-Modified, final_url), and Engine never assumes range_supported=True solely from known_size > 0
    or broken 206 without Content-Range.
    """
    # 1. Redirect + Range OK server -> task receives True, ETag, Last-Modified, final_url
    state_ok = _VariantServerState(PAYLOAD_3MIB, mode="range_ok")
    srv_ok, th_ok = _start_variant_server(state_ok)
    port_ok = srv_ok.server_address[1]

    # 2. Hold probe so user clicks Start BEFORE probe finishes -> accept_ranges starts as None (unknown),
    #    and engine verifies Range: bytes=0-0 lightly before choosing multi-part vs single connection.
    hold_ev = threading.Event()
    state_unprobed = _VariantServerState(PAYLOAD_3MIB, mode="ignore_range")
    state_unprobed.hold_probe_event = hold_ev
    srv_un, th_un = _start_variant_server(state_unprobed)
    port_un = srv_un.server_address[1]

    # 3. Broken 206 without Content-Range -> must NOT be treated as range_supported=True
    state_bad206 = _VariantServerState(PAYLOAD_3MIB, mode="range_206_no_cr")
    srv_b, th_b = _start_variant_server(state_bad206)
    port_b = srv_b.server_address[1]

    root, app = _create_app(str(tmp_path), max_conns=8, lang="en")
    try:
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

        tid_ok = _run_new_download_flow_in_mainloop(
            app, f"http://127.0.0.1:{port_ok}/redirect", state_ok, wait_for_probe=True
        )
        t_ok = app.queue.get_task(tid_ok)
        assert t_ok is not None and t_ok.status == TaskStatus.COMPLETED
        assert t_ok.resume_supported is True
        assert t_ok.etag == '"k1-etag-v1"'
        assert t_ok.last_modified == "Fri, 27 Nov 2026 12:00:00 GMT"
        assert (t_ok.final_url or "").endswith("/target.bin")
        assert _sha256_file(t_ok.output_path) == SHA_3MIB

        # Release hold right after Start is clicked so initial task metadata had accept_ranges=None
        threading.Timer(0.25, hold_ev.set).start()
        tid_un = _run_new_download_flow_in_mainloop(
            app, f"http://127.0.0.1:{port_un}/unprobed.bin", state_unprobed, wait_for_probe=False
        )
        t_un = app.queue.get_task(tid_un)
        assert t_un is not None and t_un.status == TaskStatus.COMPLETED
        assert t_un.resume_supported is False
        assert _sha256_file(t_un.output_path) == SHA_3MIB

        # Direct engine call with known_size > 0 against non-Range server & broken-206 server:
        # Engine MUST NOT open 8 failing connections just because known_size > 0!
        eng = DownloadEngine()
        state_unprobed.hold_probe_event = None
        with state_unprobed.lock:
            state_unprobed.get_requests = 0
            state_unprobed.wire_bytes_sent = 0
        out_direct = os.path.join(str(tmp_path), "direct_known_size.bin")
        res_direct = eng.download(
            f"http://127.0.0.1:{port_un}/direct.bin",
            out_direct,
            num_parts=8,
            known_size=len(PAYLOAD_3MIB),
        )
        assert res_direct.success is True
        assert res_direct.resume_supported is False
        assert state_unprobed.get_requests <= 2, f"Expected <=2 GETs, got {state_unprobed.get_requests}"
        assert _sha256_file(out_direct) == SHA_3MIB

        out_bad206 = os.path.join(str(tmp_path), "bad206.bin")
        res_bad206 = eng.download(
            f"http://127.0.0.1:{port_b}/bad206.bin",
            out_bad206,
            num_parts=8,
            known_size=len(PAYLOAD_3MIB),
        )
        assert res_bad206.success is True
        assert res_bad206.resume_supported is False
        assert _sha256_file(out_bad206) == SHA_3MIB
    finally:
        hold_ev.set()
        _destroy_app(root, app)
        for s_obj, t_obj in ((srv_ok, th_ok), (srv_un, th_un), (srv_b, th_b)):
            s_obj.shutdown()
            s_obj.server_close()
            t_obj.join(timeout=2.0)


@pytest.mark.timeout(45)
def test_k1_midflight_non206_and_resume_200_never_reset_silently(tmp_path, caplog):
    """Kelompok 1 #2:
    - Mid-flight non206 (probe 206 -> transfer 200) emits 'Server ignores Range, switching to single connection'
      and logs before resetting, without letting Part 0 wastefully pull 12.5%.
    - Resume receiving 200 when some parts have data and later parts have 0 bytes emits
      'server returned 200 instead of 206' (never silent, never overwritten by later futures).
    """
    caplog.set_level(logging.WARNING, logger="idm_core.engine")

    # Part A: probe_206_then_200 -> hits L2211 fallback
    state_mid = _VariantServerState(PAYLOAD_24MIB, mode="probe_206_then_200")
    srv_mid, th_mid = _start_variant_server(state_mid)
    port_mid = srv_mid.server_address[1]

    # Part B: Range OK on initial run (only first few parts get data before pause), then flips to ignore_range on Resume
    state_flip = _VariantServerState(PAYLOAD_24MIB, mode="range_ok")
    state_flip.chunk_delay_s = 0.015
    srv_flip, th_flip = _start_variant_server(state_flip)
    port_flip = srv_flip.server_address[1]

    try:
        eng = DownloadEngine()
        notices_mid: list[str] = []
        out_mid = os.path.join(str(tmp_path), "midflight_non206.bin")
        res_mid = eng.download(
            f"http://127.0.0.1:{port_mid}/mid.bin",
            out_mid,
            num_parts=8,
            notice_callback=notices_mid.append,
        )
        assert res_mid.success is True
        assert any("Server ignores Range, switching to single connection" in n for n in notices_mid), (
            f"Expected explicit fallback notice, got {notices_mid}"
        )
        assert any("switching to single connection" in r.message for r in caplog.records)
        assert state_mid.wire_bytes_sent <= len(PAYLOAD_24MIB) + 1024 * 1024, (
            f"Part 0 wasted too many bytes before aborting: sent={state_mid.wire_bytes_sent}"
        )
        assert _sha256_file(out_mid) == SHA_24MIB

        # Part B: Pause with mixed written/unwritten parts (parts 0..3 written, parts 4..7 forced 0 bytes),
        # then server flips to 200 on Resume (with HEAD failing 405 so resume enters _attempt_multi_part directly)
        out_flip = os.path.join(str(tmp_path), "flip_resume_200.bin")
        parts_dir = eng.part_dir_for_task(out_flip, "flip200")
        os.makedirs(parts_dir, exist_ok=True)
        part_sz = len(PAYLOAD_24MIB) // 8
        saved_ranges = []
        for i in range(8):
            s_b = i * part_sz
            e_b = len(PAYLOAD_24MIB) - 1 if i == 7 else (i + 1) * part_sz - 1
            pf = os.path.join(parts_dir, f"part_{i}.tmp")
            dl = 65536 if i < 4 else 0
            if dl > 0:
                with open(pf, "wb") as f:
                    f.write(PAYLOAD_24MIB[s_b : s_b + dl])
            saved_ranges.append({"id": i + 1, "start_byte": s_b, "end_byte": e_b, "downloaded": dl, "part_file": pf})

        with state_flip.lock:
            state_flip.mode = "ignore_range"
            state_flip.chunk_delay_s = 0.0

        # Simulate server returning 405 on HEAD so engine enters _attempt_multi_part with mixed parts
        orig_head = state_flip
        notices_flip: list[str] = []
        orig_probe_info = eng.probe_info
        def _probe_405_once(*args, **kwargs):
            return {"ok": False, "status_code": 405, "final_url": args[0], "accept_ranges": None}
        eng.probe_info = _probe_405_once  # type: ignore[method-assign]
        try:
            res_flip = eng.download(
                f"http://127.0.0.1:{port_flip}/flip.bin",
                out_flip,
                num_parts=8,
                task_id="flip200",
                resume_state={
                    "total_bytes": len(PAYLOAD_24MIB),
                    "bytes_downloaded": 4 * 65536,
                    "resume_supported": True,
                    "num_parts": 8,
                    "parts_dir": parts_dir,
                    "part_ranges": saved_ranges,
                },
                notice_callback=notices_flip.append,
            )
        finally:
            eng.probe_info = orig_probe_info  # type: ignore[method-assign]

        assert res_flip.success is True
        assert any("server returned 200 instead of 206" in n.lower() for n in notices_flip), (
            f"Expected 'server returned 200 instead of 206' restart reason, got {notices_flip}"
        )
        assert _sha256_file(out_flip) == SHA_24MIB
    finally:
        for s_obj, t_obj in ((srv_mid, th_mid), (srv_flip, th_flip)):
            s_obj.shutdown()
            s_obj.server_close()
            t_obj.join(timeout=2.0)
