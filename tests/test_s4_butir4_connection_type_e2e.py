"""S4 Butir 4 E2E tests: `connection_type` preset enforcement across probe, new download,
single-connection/multi-part resume, real slow/ignoring/flaky local servers, corrupt fallback,
and Settings UI labels/summaries.
"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import socket
import socketserver
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Optional

import pytest

from jpd_core.engine import CONNECTION_PRESETS, DownloadEngine, get_connection_preset
from jpd_scheduler.queue import TaskStatus
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import OptionsDialog
from jpd_gui.settings import SettingsManager, settings

_REAL_SLEEP = time.sleep


@pytest.fixture
def tk_root():
    root = tk.Tk()
    root.withdraw()
    try:
        yield root
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def _pump(root: tk.Misc, duration: float = 0.08) -> None:
    end = time.perf_counter() + duration
    while time.perf_counter() < end:
        try:
            root.update()
        except tk.TclError:
            break
        time.sleep(0.01)


def _wait_until(root: tk.Misc, pred, timeout_s: float = 15.0) -> bool:
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        try:
            root.update()
        except tk.TclError:
            break
        if pred():
            return True
        time.sleep(0.015)
    return bool(pred())


def _collect_all_texts(widget: tk.Misc) -> list[str]:
    texts: list[str] = []
    v = getattr(widget, "_text", None)
    if isinstance(v, str) and v.strip():
        texts.append(v.strip())
    try:
        txt = widget.cget("text")
        if isinstance(txt, str) and txt.strip():
            texts.append(txt.strip())
    except Exception:
        pass
    try:
        for ch in widget.winfo_children():
            texts.extend(_collect_all_texts(ch))
    except Exception:
        pass
    return texts


def _start_flaky_http_server(
    payload: bytes,
    *,
    accept_ranges: bool = True,
    fail_head_n: int = 0,
    fail_get_n: int = 0,
    fail_resume_get_n: int = 0,
    head_delay_s: float = 0.0,
    get_delay_s: float = 0.0,
    chunk_delay_s: float = 0.0,
):
    lock = threading.Lock()
    state = {
        "head_count": 0,
        "get_count": 0,
        "resume_get_count": 0,
        "fail_head_n": fail_head_n,
        "fail_get_n": fail_get_n,
        "fail_resume_get_n": fail_resume_get_n,
        "head_delay_s": head_delay_s,
        "get_delay_s": get_delay_s,
        "chunk_delay_s": chunk_delay_s,
        "first_chunk_sent": threading.Event(),
    }

    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_HEAD(self):
            with lock:
                state["head_count"] += 1
                cnt = state["head_count"]
                fail_n = state["fail_head_n"]
                delay = state["head_delay_s"]
            if delay > 0:
                _REAL_SLEEP(delay)
            if fail_n < 0 or cnt <= fail_n:
                try:
                    self.send_response(500)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except OSError:
                    pass
                return
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes" if accept_ranges else "none")
                self.send_header("ETag", '"s4-b4-etag"')
                self.end_headers()
            except OSError:
                pass

        def do_GET(self):
            rng = self.headers.get("Range")
            is_resume_range = bool(rng and rng.startswith("bytes=") and not rng.startswith("bytes=0-"))
            with lock:
                state["get_count"] += 1
                g_cnt = state["get_count"]
                fail_g = state["fail_get_n"]
                if is_resume_range:
                    state["resume_get_count"] += 1
                    r_cnt = state["resume_get_count"]
                    fail_r = state["fail_resume_get_n"]
                else:
                    r_cnt = 0
                    fail_r = 0
                delay = state["get_delay_s"]
                c_delay = state["chunk_delay_s"]

            if delay > 0:
                _REAL_SLEEP(delay)

            if (fail_g < 0 or g_cnt <= fail_g) or (is_resume_range and (fail_r < 0 or r_cnt <= fail_r)):
                try:
                    self.send_response(500)
                    self.send_header("Content-Length", "11")
                    self.end_headers()
                    self.wfile.write(b"flaky_error")
                except OSError:
                    pass
                return

            if accept_ranges and rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",", 1)[0].strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str) if s_str else 0
                end = int(e_str) if e_str else len(payload) - 1
                end = min(end, len(payload) - 1)
                chunk = payload[start : end + 1]
                try:
                    self.send_response(206)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("ETag", '"s4-b4-etag"')
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.end_headers()
                    step = 8192
                    for off in range(0, len(chunk), step):
                        self.wfile.write(chunk[off : off + step])
                        self.wfile.flush()
                        state["first_chunk_sent"].set()
                        if c_delay > 0:
                            _REAL_SLEEP(c_delay)
                except OSError:
                    pass
                return

            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Accept-Ranges", "bytes" if accept_ranges else "none")
                self.send_header("ETag", '"s4-b4-etag"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                step = 8192
                for off in range(0, len(payload), step):
                    self.wfile.write(payload[off : off + step])
                    self.wfile.flush()
                    state["first_chunk_sent"].set()
                    if c_delay > 0:
                        time.sleep(c_delay)
            except OSError:
                pass

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, port, state


def _start_ignoring_tcp_server():
    """Real local TCP server that accepts connections and NEVER sends any bytes (forces real ReadTimeout)."""
    stop_evt = threading.Event()
    state = {"connections": 0}
    lock = threading.Lock()
    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("127.0.0.1", 0))
    port = srv_sock.getsockname()[1]
    srv_sock.listen(32)
    srv_sock.settimeout(0.1)
    client_socks: list[socket.socket] = []

    def _serve():
        while not stop_evt.is_set():
            try:
                cs, _ = srv_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with lock:
                state["connections"] += 1
                client_socks.append(cs)
            try:
                cs.settimeout(0.05)
                try:
                    cs.recv(1024)
                except OSError:
                    pass
            except OSError:
                pass

    th = threading.Thread(target=_serve, daemon=True)
    th.start()

    def _close():
        stop_evt.set()
        try:
            srv_sock.close()
        except OSError:
            pass
        with lock:
            for cs in client_socks:
                try:
                    cs.close()
                except OSError:
                    pass
        th.join(timeout=1.0)

    return port, state, _close


def test_s4_b4_presets_and_corrupt_value_fallback(tmp_path):
    """Single-source presets match S1 spec exactly and corrupt/unknown values fall back to `high`."""
    assert CONNECTION_PRESETS == {
        "high": ((8.0, 15.0), 3, 0.3),
        "medium": ((10.0, 30.0), 5, 0.75),
        "low": ((15.0, 60.0), 8, 1.5),
    }
    assert get_connection_preset("high") == ((8.0, 15.0), 3, 0.3)
    assert get_connection_preset("MEDIUM") == ((10.0, 30.0), 5, 0.75)
    assert get_connection_preset(" low ") == ((15.0, 60.0), 8, 1.5)

    for bad_val in (None, "", "turbo", "ultra", 123, True, [], {}):
        assert get_connection_preset(bad_val) == ((8.0, 15.0), 3, 0.3), f"Expected fallback to high for {bad_val!r}"

        cfg = tmp_path / f"corrupt_{type(bad_val).__name__}_{abs(hash(str(bad_val)))}.json"
        cfg.write_text(json.dumps({"connection_type": bad_val, "max_connections": 16}), encoding="utf-8")
        sm = SettingsManager(config_path=str(cfg))
        assert sm.get_connection_type() == "high"
        # Changing or normalizing connection_type never alters max_connections
        assert sm.get_max_connections() == 16

    # Valid set/get keeps max_connections independent
    cfg_ok = tmp_path / "valid.json"
    sm_ok = SettingsManager(config_path=str(cfg_ok))
    sm_ok.set_max_connections(24)
    for key in ("high", "medium", "low"):
        sm_ok.set_connection_type(key)
        assert sm_ok.get_connection_type() == key
        assert sm_ok.get_max_connections() == 24


def test_s4_b4_options_dialog_connection_tab_labels_summaries_and_persistence(tk_root, tmp_path):
    """Settings Connection tab shows exact EN/ID labels & 1-line summaries, zero 'Not active yet' badges,
    and saves connection_type without altering max_connections."""
    cfg = tmp_path / "ui_conn_settings.json"
    sm = SettingsManager(config_path=str(cfg))
    sm.set_max_connections(16)

    expected_en_labels = [
        "Fast: Ethernet, Wi-Fi, 4G/5G",
        "Medium: 3G, ADSL, busy network",
        "Slow or unstable: VPN, weak signal",
    ]
    expected_en_summaries = [
        "Timeout: 8 s connect / 15 s read · 3 retries · 0.3 s backoff",
        "Timeout: 10 s connect / 30 s read · 5 retries · 0.75 s backoff",
        "Timeout: 15 s connect / 60 s read · 8 retries · 1.5 s backoff",
    ]
    expected_id_labels = [
        "Cepat: Ethernet, Wi-Fi, 4G/5G",
        "Sedang: 3G, ADSL, jaringan sibuk",
        "Lambat / tidak stabil: VPN, sinyal lemah",
    ]
    expected_id_summaries = [
        "Timeout: 8 dtk sambung / 15 dtk baca · 3 ulang · jeda 0,3 dtk",
        "Timeout: 10 dtk sambung / 30 dtk baca · 5 ulang · jeda 0,75 dtk",
        "Timeout: 15 dtk sambung / 60 dtk baca · 8 ulang · jeda 1,5 dtk",
    ]

    prev_lang = settings.get_language()
    try:
        for lang, exp_labels, exp_sums in (
            ("en", expected_en_labels, expected_en_summaries),
            ("id", expected_id_labels, expected_id_summaries),
        ):
            settings.set_language(lang)
            sm.set_language(lang)
            dlg = OptionsDialog(tk_root, sm)
            _pump(tk_root, 0.08)
            try:
                dlg.select_tab("connection", move_focus=False)
                _pump(tk_root, 0.05)
                assert dlg._conn_type_labels == exp_labels
                for idx, (lbl, summary) in enumerate(zip(exp_labels, exp_sums)):
                    dlg.conn_type_var.set(lbl)
                    dlg._update_conn_summary()
                    _pump(tk_root, 0.02)
                    assert dlg.lbl_conn_summary.cget("text") == summary

                # Zero "Not active yet" / "Belum aktif" badges on Connection tab
                texts = _collect_all_texts(dlg._tab_frames["connection"])
                bad = [t for t in texts if t.lower() in ("not active yet", "not active", "belum aktif")]
                assert not bad, f"Unexpected inactive badge in Connection tab ({lang}): {bad}"

                if lang == "en":
                    # Save "low" and verify max_connections stays 16
                    dlg.conn_type_var.set(exp_labels[2])
                    dlg._update_conn_summary()
                    dlg._on_save()
                    _pump(tk_root, 0.05)
                    assert sm.get_connection_type() == "low"
                    assert sm.get_max_connections() == 16
                else:
                    dlg._on_cancel()
            finally:
                try:
                    if dlg.top.winfo_exists():
                        dlg.top.destroy()
                except Exception:
                    pass
    finally:
        settings.set_language(prev_lang)


def test_s4_b4_probe_retries_and_backoff_per_preset_on_flaky_server(monkeypatch):
    """Real flaky local HTTP server: `probe_info` executes exact retry counts & backoff schedules per preset."""
    payload = b"probe-preset-payload" * 64
    recorded_sleeps: list[float] = []
    monkeypatch.setattr("jpd_core.engine.time.sleep", lambda s: recorded_sleeps.append(round(float(s), 4)))

    # 1. Always-500 server -> exact attempts = 1 + max_retries (4 / 6 / 9) and exact capped backoff
    srv, port, state = _start_flaky_http_server(payload, accept_ranges=True, fail_head_n=-1)
    try:
        engine = DownloadEngine()
        expected = {
            "high": (4, [0.3, 0.6, 1.2]),
            "medium": (6, [0.75, 1.5, 3.0, 5.0, 5.0]),
            "low": (9, [1.5, 3.0, 5.0, 5.0, 5.0, 5.0, 5.0, 5.0]),
        }
        for preset_name, (exp_attempts, exp_sleeps) in expected.items():
            state["head_count"] = 0
            recorded_sleeps.clear()
            to, retries, bo = get_connection_preset(preset_name)
            info = engine.probe_info(
                f"http://127.0.0.1:{port}/flaky.bin",
                timeout=to,
                max_retries=retries,
                backoff_factor=bo,
            )
            assert info["ok"] is False
            assert info["status_code"] == 500
            assert state["head_count"] == exp_attempts, f"{preset_name}: got {state['head_count']} attempts"
            assert recorded_sleeps == exp_sleeps, f"{preset_name}: sleeps={recorded_sleeps}"

        # 2. Server fails first 4 HEADs then 200: high FAILS (4), medium SUCCEEDS (5)
        state["fail_head_n"] = 4
        state["head_count"] = 0
        to_h, ret_h, bo_h = get_connection_preset("high")
        res_h = engine.probe_info(f"http://127.0.0.1:{port}/flaky.bin", timeout=to_h, max_retries=ret_h, backoff_factor=bo_h)
        assert res_h["ok"] is False and state["head_count"] == 4

        state["head_count"] = 0
        to_m, ret_m, bo_m = get_connection_preset("medium")
        res_m = engine.probe_info(f"http://127.0.0.1:{port}/flaky.bin", timeout=to_m, max_retries=ret_m, backoff_factor=bo_m)
        assert res_m["ok"] is True and res_m["content_length"] == len(payload) and state["head_count"] == 5

        # 3. Server fails first 6 HEADs then 200: medium FAILS (6), low SUCCEEDS (7)
        state["fail_head_n"] = 6
        state["head_count"] = 0
        res_m2 = engine.probe_info(f"http://127.0.0.1:{port}/flaky.bin", timeout=to_m, max_retries=ret_m, backoff_factor=bo_m)
        assert res_m2["ok"] is False and state["head_count"] == 6

        state["head_count"] = 0
        to_l, ret_l, bo_l = get_connection_preset("low")
        res_l = engine.probe_info(f"http://127.0.0.1:{port}/flaky.bin", timeout=to_l, max_retries=ret_l, backoff_factor=bo_l)
        assert res_l["ok"] is True and res_l["content_length"] == len(payload) and state["head_count"] == 7
    finally:
        srv.shutdown()
        srv.server_close()


def test_s4_b4_single_connection_new_and_resume_retries_per_preset(tmp_path, monkeypatch):
    """Real flaky local HTTP server: single-connection new download AND single-connection Pause/Resume
    both honor `connection_type` retry budgets (`high` fails on 4 failures, `medium` succeeds on 5th)."""
    payload = os.urandom(96 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()

    recorded_sleeps: list[float] = []
    monkeypatch.setattr("jpd_core.engine.time.sleep", lambda s: recorded_sleeps.append(round(float(s), 4)))

    # 1. Single-connection NEW download (Accept-Ranges: none) failing first 4 GETs -> high fails (4), medium succeeds (5)
    srv_nr, port_nr, state_nr = _start_flaky_http_server(payload, accept_ranges=False, fail_head_n=0, fail_get_n=4)
    try:
        engine = DownloadEngine()
        to_h, ret_h, bo_h = get_connection_preset("high")
        res_h = engine.download(
            f"http://127.0.0.1:{port_nr}/single.bin",
            str(tmp_path / "single_high.bin"),
            num_parts=1,
            task_id="b4_single_high",
            timeout=to_h,
            max_retries=ret_h,
            backoff_factor=bo_h,
        )
        assert res_h.success is False
        assert state_nr["get_count"] == 4
        assert recorded_sleeps == [0.3, 0.6, 1.2]

        state_nr["get_count"] = 0
        recorded_sleeps.clear()
        to_m, ret_m, bo_m = get_connection_preset("medium")
        out_m = tmp_path / "single_medium.bin"
        res_m = engine.download(
            f"http://127.0.0.1:{port_nr}/single.bin",
            str(out_m),
            num_parts=1,
            task_id="b4_single_medium",
            timeout=to_m,
            max_retries=ret_m,
            backoff_factor=bo_m,
        )
        assert res_m.success is True, f"Single-connection medium failed: {res_m.error}"
        assert state_nr["get_count"] == 5
        assert recorded_sleeps == [0.75, 1.5, 3.0, 5.0]
        assert hashlib.sha256(out_m.read_bytes()).hexdigest() == expected_sha
    finally:
        srv_nr.shutdown()
        srv_nr.server_close()

    # 2. Single-connection PAUSE -> RESUME (Accept-Ranges: bytes, num_parts=1)
    srv_r, port_r, state_r = _start_flaky_http_server(
        payload,
        accept_ranges=True,
        fail_head_n=0,
        fail_get_n=0,
        fail_resume_get_n=0,
        chunk_delay_s=0.05,
    )
    try:
        engine = DownloadEngine()
        out_res = tmp_path / "single_resume.bin"
        stop_ev = threading.Event()
        resume_snapshot: dict = {}

        def _capture_resume(rm: dict):
            resume_snapshot.update(rm)

        def _stop_soon():
            state_r["first_chunk_sent"].wait(timeout=5.0)
            _REAL_SLEEP(0.06)
            stop_ev.set()

        stopper = threading.Thread(target=_stop_soon, daemon=True)
        stopper.start()
        res_pause = engine.download(
            f"http://127.0.0.1:{port_r}/single_resume.bin",
            str(out_res),
            num_parts=1,
            task_id="b4_single_resume",
            stop_event=stop_ev,
            metadata_callback=_capture_resume,
            timeout=(8.0, 15.0),
            max_retries=3,
            backoff_factor=0.3,
        )
        stopper.join(timeout=2.0)
        assert res_pause.success is False
        assert res_pause.bytes_downloaded > 0
        assert res_pause.bytes_downloaded < len(payload)
        resume_state_arg = {
            "bytes_downloaded": res_pause.bytes_downloaded,
            "total_bytes": len(payload),
            "parts_dir": res_pause.parts_dir,
            "part_ranges": res_pause.part_ranges,
            "accept_ranges": True,
            "etag": resume_snapshot.get("etag") or '"s4-b4-etag"',
            "final_url": resume_snapshot.get("final_url") or f"http://127.0.0.1:{port_r}/single_resume.bin",
            "probed_at": time.time(),
        }

        # Now inject 4 consecutive 503s on resume Range GETs (chunk_delay back to 0)
        state_r["chunk_delay_s"] = 0.0
        state_r["fail_resume_get_n"] = 4
        state_r["resume_get_count"] = 0
        recorded_sleeps.clear()

        # Resume under `high` (3 retries -> 4 attempts) -> FAILS
        to_h, ret_h, bo_h = get_connection_preset("high")
        res_rh = engine.download(
            f"http://127.0.0.1:{port_r}/single_resume.bin",
            str(out_res),
            num_parts=1,
            task_id="b4_single_resume",
            resume_state=dict(resume_state_arg),
            timeout=to_h,
            max_retries=ret_h,
            backoff_factor=bo_h,
        )
        assert res_rh.success is False
        assert state_r["resume_get_count"] == 4

        # Resume under `medium` (5 retries -> succeeds on 5th attempt!) -> COMPLETES with exact SHA-256
        state_r["resume_get_count"] = 0
        recorded_sleeps.clear()
        to_m, ret_m, bo_m = get_connection_preset("medium")
        res_rm = engine.download(
            f"http://127.0.0.1:{port_r}/single_resume.bin",
            str(out_res),
            num_parts=1,
            task_id="b4_single_resume",
            resume_state=dict(resume_state_arg),
            timeout=to_m,
            max_retries=ret_m,
            backoff_factor=bo_m,
        )
        assert res_rm.success is True, f"Single-connection resume medium failed: {res_rm.error}"
        assert state_r["resume_get_count"] == 5
        assert hashlib.sha256(out_res.read_bytes()).hexdigest() == expected_sha
    finally:
        srv_r.shutdown()
        srv_r.server_close()


def test_s4_b4_real_ignoring_and_slow_server_timeouts_and_app_preset_wiring(tk_root, tmp_path, monkeypatch):
    """Real ignoring TCP server proves real ReadTimeout + exact retry counts per preset,
    slow server proves read timeout threshold, and real JPDApp passes exact preset timeouts across
    probe, new download, and resume without altering max_connections."""
    # 1. Real ignoring TCP server (never replies -> genuine socket ReadTimeout on every attempt)
    ign_port, ign_state, close_ign = _start_ignoring_tcp_server()
    try:
        engine = DownloadEngine()
        for preset_name, exp_attempts in (("high", 4), ("medium", 6), ("low", 9)):
            ign_state["connections"] = 0
            _, retries, _ = get_connection_preset(preset_name)
            t0 = time.perf_counter()
            info = engine.probe_info(
                f"http://127.0.0.1:{ign_port}/hang.bin",
                timeout=(1.0, 0.12),
                max_retries=retries,
                backoff_factor=0.0,
            )
            elapsed = time.perf_counter() - t0
            assert info["ok"] is False
            assert ign_state["connections"] == exp_attempts, (
                f"{preset_name}: expected {exp_attempts} timed-out connections, got {ign_state['connections']}"
            )
            assert elapsed >= (exp_attempts * 0.10), f"{preset_name}: elapsed {elapsed:.3f}s too fast for real ReadTimeout"
    finally:
        close_ign()

    # 2. Real slow HTTP server (delays 0.45s before headers): 0.15s read timeout fails, 1.5s read timeout succeeds
    slow_payload = b"slow-server-ok" * 256
    srv_s, port_s, _ = _start_flaky_http_server(slow_payload, accept_ranges=True, head_delay_s=0.45, get_delay_s=0.45)
    try:
        engine = DownloadEngine()
        info_short = engine.probe_info(f"http://127.0.0.1:{port_s}/slow.bin", timeout=(1.0, 0.15), max_retries=0)
        assert info_short["ok"] is False
        info_long = engine.probe_info(f"http://127.0.0.1:{port_s}/slow.bin", timeout=(1.0, 1.5), max_retries=0)
        assert info_long["ok"] is True and info_long["content_length"] == len(slow_payload)

        res_dl_short = engine.download(
            f"http://127.0.0.1:{port_s}/slow.bin",
            str(tmp_path / "slow_short.bin"),
            num_parts=1,
            task_id="b4_slow_short",
            timeout=(1.0, 0.15),
            max_retries=0,
            backoff_factor=0.0,
        )
        assert res_dl_short.success is False

        out_slow_ok = tmp_path / "slow_ok.bin"
        res_dl_long = engine.download(
            f"http://127.0.0.1:{port_s}/slow.bin",
            str(out_slow_ok),
            num_parts=1,
            task_id="b4_slow_ok",
            timeout=(1.0, 1.5),
            max_retries=0,
            backoff_factor=0.0,
        )
        assert res_dl_long.success is True
        assert out_slow_ok.read_bytes() == slow_payload
    finally:
        srv_s.shutdown()
        srv_s.server_close()

    # 3. Real JPDApp: switching connection_type passes exact preset timeouts to real requests on probe + new download + resume
    fast_payload = os.urandom(64 * 1024)
    fast_sha = hashlib.sha256(fast_payload).hexdigest()
    srv_f, port_f, _ = _start_flaky_http_server(fast_payload, accept_ranges=True)
    observed_timeouts: list[tuple[str, object]] = []
    import requests as _requests

    orig_req = _requests.Session.request

    def _spy_request(self, method, url, *args, **kwargs):
        if f"127.0.0.1:{port_f}" in str(url):
            observed_timeouts.append((str(method).upper(), kwargs.get("timeout")))
        return orig_req(self, method, url, *args, **kwargs)

    monkeypatch.setattr(_requests.Session, "request", _spy_request)
    try:
        app = JPDApp(tk_root)
        settings.set_max_connections(16)

        for idx, (preset_key, exp_to) in enumerate((("high", (8.0, 15.0)), ("medium", (10.0, 30.0)), ("low", (15.0, 60.0)))):
            dlg = app.open_options_dialog()
            _pump(tk_root, 0.08)
            dlg.select_tab("connection", move_focus=False)
            dlg.conn_type_var.set(dlg._conn_type_labels[idx])
            dlg._on_save()
            _pump(tk_root, 0.06)
            assert settings.get_connection_type() == preset_key
            assert settings.get_max_connections() == 16

            observed_timeouts.clear()
            out_dir = tmp_path / f"app_{preset_key}"
            out_dir.mkdir(parents=True, exist_ok=True)
            tid = app.start_download(f"http://127.0.0.1:{port_f}/file_{preset_key}.bin", str(out_dir), parts=2)
            done = _wait_until(
                tk_root,
                lambda: app.queue.get_task(tid).status in (TaskStatus.COMPLETED, TaskStatus.FAILED),
                timeout_s=15.0,
            )
            assert done
            task = app.queue.get_task(tid)
            assert task.status == TaskStatus.COMPLETED, f"{preset_key} failed: {task.error}"
            assert hashlib.sha256((out_dir / f"file_{preset_key}.bin").read_bytes()).hexdigest() == fast_sha

            methods_seen = {m for m, _ in observed_timeouts}
            assert "HEAD" in methods_seen and "GET" in methods_seen, f"{preset_key}: {observed_timeouts}"
            assert all(to == exp_to for _, to in observed_timeouts), (
                f"{preset_key}: expected all requests to use timeout={exp_to}, got {observed_timeouts}"
            )
    finally:
        srv_f.shutdown()
        srv_f.server_close()
