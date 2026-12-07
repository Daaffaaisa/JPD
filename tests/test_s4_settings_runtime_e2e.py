"""Tahap S4 Real-App E2E Tests: Wiring the 5 remaining Settings controls to live runtime.

Controls verified end-to-end with real JPDApp, OptionsDialog, LocalDownloadServer,
host_app.py Native Messaging, Node VM extension/background.js, and local HTTP servers:
1. `file_types` (Tab File Types): fnmatch wildcard matching (R0*, custom ext, removed ext)
   in SettingsManager, LocalDownloadServer (`auto_intercept`), host_app `get_token`, and extension/background.js.
2. `exceptions` (Tab File Types): fnmatch domain/URL exclusion (`*.speedtest.net` matching apex + subdomain,
   URL or Referer) blocking auto-interception while explicit user actions still open confirmation (`auto_start=False`).
3. `monitor_clipboard` (Tab General): live background clipboard watcher ignoring pre-existing startup clipboard,
   detecting new matching URLs into AddUrlDialog (never silent start), deduplicating, respecting exceptions/file_types,
   and toggling OFF/ON live via OptionsDialog Save.
4. `temp_dir` (Tab Save To): placing `.jpd_<task_id>` inside `temp_dir` (not `dest_dir`), pause/resume + SHA-256 merge,
   single-stream cross-dir move (including EXDEV fallback), startup orphan cleanup in `temp_dir`, and junction/symlink guard.
5. `connection_type` (Tab Connection): high (max_retries=3) vs medium (max_retries=5) E2E against a real flaky
   local HTTP server failing 4 consecutive times per range before succeeding.
6. OptionsDialog UI activation: none of the 5 controls remain marked with `not_active` badges or dimmed switches.
"""

from __future__ import annotations

import errno
import hashlib
import http.server
import json
import os
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any, Optional

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from jpd_core.browser_ident import get_or_create_ipc_secret, issue_ipc_token
from jpd_core.engine import DownloadEngine
from jpd_core.security import UnsafePathError
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import OptionsDialog
from jpd_gui.settings import SettingsManager, settings
from jpd_scheduler.queue import DownloadQueue, TaskStatus
from jpd_server.server import LocalDownloadServer


def _pump(root: tk.Tk, seconds: float = 0.08) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            root.update_idletasks()
            root.update()
        except tk.TclError:
            break
        time.sleep(0.01)


def _wait_until(root: tk.Tk, predicate, timeout_s: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            root.update_idletasks()
            root.update()
        except tk.TclError:
            pass
        if predicate():
            return True
        time.sleep(0.025)
    return bool(predicate())


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def tk_root(monkeypatch):
    monkeypatch.setenv("JPD_IPC_PORT", str(_free_port()))
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


def _run_host_app(payload: dict[str, Any], *, env_extra: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """Invokes host_app.py using the exact Native Messaging 4-byte LE framing."""
    raw_in = json.dumps(payload).encode("utf-8")
    framed = struct.pack("<I", len(raw_in)) + raw_in
    env = os.environ.copy()
    env["JPD_SKIP_AUTO_LAUNCH"] = "1"
    if env_extra:
        env.update(env_extra)
    allow_origin = "chrome-extension://kajaphghkilckiohejdgmogjkhamomnb/"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "host_app.py"), allow_origin],
        input=framed,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(REPO_ROOT),
        timeout=10,
    )
    assert len(proc.stdout) >= 4, f"host_app produced no native frame; stderr={proc.stderr.decode('utf-8', 'replace')}"
    resp_len = struct.unpack("<I", proc.stdout[:4])[0]
    body = proc.stdout[4 : 4 + resp_len].decode("utf-8")
    return json.loads(body)


def _start_range_or_flaky_server(
    payload: bytes,
    *,
    accept_ranges: bool = True,
    chunk_delay_s: float = 0.0,
    fail_first_n_part0_gets: int = 0,
) -> tuple[socketserver.ThreadingTCPServer, int, dict[str, Any]]:
    state: dict[str, Any] = {
        "part0_get_count": 0,
        "fail_first_n": fail_first_n_part0_gets,
        "requests": [],
    }
    lock = threading.Lock()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"s4-etag-v1"')
            if accept_ranges:
                self.send_header("Accept-Ranges", "bytes")
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            with lock:
                state["requests"].append((self.path, rng))

            # Probe Range: bytes=0-0 always succeeds so engine enters multipart download
            if accept_ranges and rng == "bytes=0-0":
                self.send_response(206)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"s4-etag-v1"')
                self.send_header("Content-Range", f"bytes 0-0/{len(payload)}")
                self.send_header("Content-Length", "1")
                self.end_headers()
                self.wfile.write(payload[:1])
                return

            # Flaky behavior: fail first N non-probe GETs starting at byte 0
            if rng and rng.startswith("bytes=0-") and rng != "bytes=0-0":
                with lock:
                    state["part0_get_count"] += 1
                    cur_cnt = state["part0_get_count"]
                    fail_n = state["fail_first_n"]
                if cur_cnt <= fail_n:
                    self.send_response(500)
                    self.send_header("Content-Length", "12")
                    self.end_headers()
                    self.wfile.write(b"flaky server")
                    return

            if accept_ranges and rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",", 1)[0].strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str) if s_str else 0
                end = int(e_str) if e_str else len(payload) - 1
                end = min(end, len(payload) - 1)
                chunk_data = payload[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"s4-etag-v1"')
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk_data)))
                self.end_headers()
                step = 16384
                for off in range(0, len(chunk_data), step):
                    try:
                        self.wfile.write(chunk_data[off : off + step])
                        self.wfile.flush()
                    except OSError:
                        return
                    if chunk_delay_s > 0:
                        time.sleep(chunk_delay_s)
                return

            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("ETag", '"s4-etag-v1"')
            self.end_headers()
            step = 16384
            for off in range(0, len(payload), step):
                try:
                    self.wfile.write(payload[off : off + step])
                    self.wfile.flush()
                except OSError:
                    return
                if chunk_delay_s > 0:
                    time.sleep(chunk_delay_s)

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, port, state


def _collect_all_text_and_badges(widget: tk.Misc) -> list[str]:
    texts: list[str] = []
    for attr in ("_text",):
        v = getattr(widget, attr, None)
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
            texts.extend(_collect_all_text_and_badges(ch))
    except Exception:
        pass
    return texts


def test_s4_1_file_types_and_exceptions_server_host_and_extension_e2e(tmp_path, monkeypatch):
    """E2E: file_types & exceptions fnmatch enforced across SettingsManager, LocalDownloadServer,
    host_app.py (`get_token`), and extension/background.js (Node VM)."""
    cfg_path = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg_path))

    # 1. SettingsManager wildcard matching API
    assert hasattr(sm, "matches_file_type"), "SettingsManager must expose matches_file_type()"
    assert hasattr(sm, "is_url_excluded"), "SettingsManager must expose is_url_excluded()"

    sm.set_file_types("R0* MYBIN EXE")
    sm.set_exceptions("*.speedtest.net fast.com *.münchen.de")

    assert sm.matches_file_type("https://cdn.example.org/archive.r01") is True
    assert sm.matches_file_type("https://cdn.example.org/custom.mybin") is True
    assert sm.matches_file_type("https://cdn.example.org/removed.zip") is False
    assert sm.matches_file_type("https://cdn.example.org/download?id=9", filename="installer.exe") is True

    # Exceptions: hostname-only, multi-level subdomains, ignores port/path/userinfo, IDN punycode normalized
    assert sm.is_url_excluded("https://speedtest.net/test.bin") is True
    assert sm.is_url_excluded("https://a.b.speedtest.net:8443/test.bin?x=1") is True
    assert sm.is_url_excluded("https://cdn.other.org/file.exe", referer="https://sub.speedtest.net/run") is True
    assert sm.is_url_excluded("https://www.fast.com/chunk.bin") is True
    assert sm.is_url_excluded("https://dl.xn--mnchen-3ya.de/pkg.exe") is True
    assert sm.is_url_excluded("https://cdn.ok.example/https://speedtest.net/file.exe") is False
    assert sm.is_url_excluded("https://speedtest.net.evil.example/file.exe") is False
    assert sm.is_url_excluded("https://cdn.ok.example/file.exe") is False

    # 2. LocalDownloadServer enforces file_types & exceptions on `auto_intercept=True`,
    #    while explicit user actions (`auto_intercept=False`) on excluded sites still open confirmation (`auto_start=False`).
    monkeypatch.setattr("jpd_gui.settings.settings.data", sm.data)
    monkeypatch.setattr("jpd_gui.settings.settings.config_path", sm.config_path)

    received: list[tuple[str, dict]] = []
    q = DownloadQueue()
    port = _free_port()
    srv = LocalDownloadServer(host="127.0.0.1", port=port, queue=q, on_task_added=lambda tid, p: received.append((tid, p)))
    srv.start()
    try:
        tok = issue_ipc_token("chrome")
        headers = {"Content-Type": "application/json", "X-JPD-Token": tok}

        # Auto-intercept matching custom .mybin -> accepted (200)
        r_ok = requests.post(
            f"http://127.0.0.1:{port}/api/download",
            headers=headers,
            json={"url": "https://cdn.ok.example/pkg.mybin", "title": "pkg.mybin", "auto_intercept": True},
            timeout=5,
        )
        assert r_ok.status_code == 200
        assert len(received) == 1

        # Auto-intercept matching wildcard R0* (.r07) -> accepted (200)
        r_r0 = requests.post(
            f"http://127.0.0.1:{port}/api/download",
            headers=headers,
            json={"url": "https://cdn.ok.example/parts.r07", "title": "parts.r07", "auto_intercept": True},
            timeout=5,
        )
        assert r_r0.status_code == 200
        assert len(received) == 2

        # Auto-intercept removed extension .zip -> rejected (403, file_type_not_matched)
        r_zip = requests.post(
            f"http://127.0.0.1:{port}/api/download",
            headers=headers,
            json={"url": "https://cdn.ok.example/nope.zip", "title": "nope.zip", "auto_intercept": True},
            timeout=5,
        )
        assert r_zip.status_code == 403
        assert r_zip.json().get("code") == "file_type_not_matched"
        assert len(received) == 2

        # Auto-intercept excluded domain (apex + subdomain + referer) -> rejected (403, site_excluded)
        for bad_payload in (
            {"url": "https://speedtest.net/big.exe", "title": "big.exe", "auto_intercept": True},
            {"url": "https://node1.speedtest.net/big.exe", "title": "big.exe", "auto_intercept": True},
            {
                "url": "https://cdn.ok.example/big.exe",
                "title": "big.exe",
                "referer": "https://edge.speedtest.net/test",
                "auto_intercept": True,
            },
        ):
            r_exc = requests.post(
                f"http://127.0.0.1:{port}/api/download",
                headers=headers,
                json=bad_payload,
                timeout=5,
            )
            assert r_exc.status_code == 403, f"Expected 403 site_excluded for {bad_payload}, got {r_exc.status_code} {r_exc.text}"
            assert r_exc.json().get("code") == "site_excluded"
        assert len(received) == 2

        # Explicit user action (`auto_intercept=False`) on excluded site -> allowed, forced auto_start=False
        r_manual = requests.post(
            f"http://127.0.0.1:{port}/api/download",
            headers=headers,
            json={
                "url": "https://node1.speedtest.net/manual.exe",
                "title": "manual.exe",
                "auto_start": True,
                "auto_intercept": False,
            },
            timeout=5,
        )
        assert r_manual.status_code == 200
        assert len(received) == 3
        assert received[-1][1].get("auto_start") is False
    finally:
        srv.stop()

    # 3. host_app.py `get_token` syncs `fileTypes` and `exceptions` from settings.json
    # Point LOCALAPPDATA to tmp_path so host_app reads our test settings.json
    app_data_dir = tmp_path / "JustPressDownload"
    app_data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(cfg_path, app_data_dir / "settings.json")
    host_reply = _run_host_app(
        {"action": "get_token"},
        env_extra={"LOCALAPPDATA": str(tmp_path), "PYTEST_CURRENT_TEST": ""},
    )
    assert host_reply.get("status") == "ok"
    assert host_reply.get("fileTypes") == "R0* MYBIN EXE"
    assert host_reply.get("exceptions") == "*.speedtest.net fast.com *.münchen.de"

    # 4. extension/background.js honors synced fileTypes (fnmatch wildcards) & exceptions in Node VM
    node_bin = shutil.which("node")
    if node_bin:
        js_harness = f"""
const fs = require("fs");
const vm = require("vm");
const path = require("path");

const compatSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "compat.js"))}, "utf8");
const bgSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "background.js"))}, "utf8");

let determineCb = null;
const canceledIds = [];
const sentPayloads = [];

const chromeMock = {{
  runtime: {{
    lastError: null,
    onInstalled: {{ addListener: () => {{}} }},
    onMessage: {{ addListener: () => {{}} }},
    sendNativeMessage: (host, msg, cb) => {{
      if (msg && msg.action === "get_token") {{
        cb({{
          status: "ok",
          token: "tok-s4",
          proofKey: "00".repeat(32),
          fileTypes: "R0* MYBIN EXE",
          exceptions: "*.speedtest.net fast.com"
        }});
      }} else {{
        cb({{ status: "ok" }});
      }}
    }}
  }},
  storage: {{
    local: {{ get: (k, cb) => cb({{}}) }},
    session: {{ get: (k, cb) => cb({{}}), set: () => {{}} }},
    onChanged: {{ addListener: () => {{}} }}
  }},
  permissions: {{ contains: (p, cb) => cb(false) }},
  cookies: {{ getAll: (q, cb) => cb([]) }},
  contextMenus: {{ removeAll: (cb) => cb && cb(), create: () => {{}}, onClicked: {{ addListener: () => {{}} }} }},
  notifications: {{ create: () => {{}} }},
  tabs: {{ onRemoved: {{ addListener: () => {{}} }}, sendMessage: () => Promise.resolve() }},
  webRequest: {{ onResponseStarted: {{ addListener: () => {{}} }} }},
  downloads: {{
    onDeterminingFilename: {{ addListener: (fn) => {{ determineCb = fn; }} }},
    cancel: (id, cb) => {{ canceledIds.push(id); if (cb) cb(); }},
    erase: () => {{}}
  }}
}};

const ctx = vm.createContext({{
  chrome: chromeMock,
  URL,
  Set,
  Promise,
  Uint8Array,
  TextEncoder,
  AbortController,
  setTimeout,
  clearTimeout,
  console,
  navigator: {{ userAgent: "Chrome/130" }},
  fetch: async (url, opts) => {{
    if (opts && opts.body) sentPayloads.push(JSON.parse(opts.body));
    return {{ ok: false, status: 500, json: async () => ({{}}) }};
  }},
  crypto: {{
    getRandomValues: (arr) => arr.fill(7),
    subtle: {{ importKey: async () => ({{}}), sign: async () => new Uint8Array(32) }}
  }}
}});
ctx.globalThis = ctx;

vm.runInContext(compatSrc, ctx);
vm.runInContext(bgSrc, ctx);

(async () => {{
  await ctx.requestNativeToken(1000);
  const r1 = ctx.handleInterceptedDownloadItem({{ id: 1, url: "https://cdn.ok.example/part.r01", filename: "part.r01", referrer: "" }});
  const r2 = ctx.handleInterceptedDownloadItem({{ id: 2, url: "https://cdn.ok.example/app.mybin", filename: "app.mybin", referrer: "" }});
  const r3 = ctx.handleInterceptedDownloadItem({{ id: 3, url: "https://cdn.ok.example/removed.zip", filename: "removed.zip", referrer: "" }});
  const r4 = ctx.handleInterceptedDownloadItem({{ id: 4, url: "https://speedtest.net/a.exe", filename: "a.exe", referrer: "" }});
  const r5 = ctx.handleInterceptedDownloadItem({{ id: 5, url: "https://cdn.ok.example/b.exe", filename: "b.exe", referrer: "https://sub.speedtest.net/" }});
  const r6 = ctx.handleInterceptedDownloadItem({{ id: 6, url: "https://www.fast.com/c.exe", filename: "c.exe", referrer: "" }});
  console.log(JSON.stringify({{ r1, r2, r3, r4, r5, r6, canceledIds }}));
}})();
"""
        proc = subprocess.run(
            [node_bin, "-e", js_harness],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=10,
        )
        assert proc.returncode == 0, f"Node harness failed: {proc.stderr.decode('utf-8', 'replace')}"
        res = json.loads(proc.stdout.decode("utf-8").strip().splitlines()[-1])
        assert res["r1"] is True, f"R0* wildcard should intercept .r01: {res}"
        assert res["r2"] is True, f"Custom MYBIN should intercept .mybin: {res}"
        assert res["r3"] is False, f"Removed ZIP must NOT be intercepted: {res}"
        assert res["r4"] is False, f"Apex speedtest.net must be excluded by *.speedtest.net: {res}"
        assert res["r5"] is False, f"Referer sub.speedtest.net must be excluded: {res}"
        assert res["r6"] is False, f"fast.com must exclude www.fast.com: {res}"
        assert res["canceledIds"] == [1, 2]


def test_s4_2_monitor_clipboard_background_watcher_e2e(tk_root, tmp_path, monkeypatch):
    """E2E: monitor_clipboard watches for NEW clipboard URLs, ignores pre-existing startup clipboard,
    deduplicates, enforces exceptions & file_types, opens DownloadInfoDialog (never auto-starts),
    and toggles OFF/ON live via OptionsDialog Save."""
    clip_state = {"text": "https://cdn.preexisting.example/already_there.zip"}

    monkeypatch.setattr(tk_root, "clipboard_get", lambda: clip_state["text"])
    monkeypatch.setattr("jpd_core.clipboard.is_other_app_fullscreen", lambda **kw: False)
    settings.set_monitor_clipboard(True)
    settings.set_file_types("ZIP EXE R0*")
    settings.set_exceptions("*.speedtest.net")

    app = JPDApp(tk_root)
    app._clipboard_poll_interval_ms = 60
    app._start_clipboard_monitor()
    _pump(tk_root, 0.22)

    # 1. Pre-existing URL in clipboard on startup MUST NEVER auto-pop DownloadInfoDialog
    assert getattr(app, "_clipboard_info_dialog", None) is None
    assert len(app.queue.list_tasks()) == 0

    # 2. Copying a URL in `exceptions` -> ignored
    clip_state["text"] = "https://edge.speedtest.net/ignored.zip"
    _pump(tk_root, 0.18)
    assert getattr(app, "_clipboard_info_dialog", None) is None

    # 3. Copying a URL whose extension is NOT in `file_types` -> ignored
    clip_state["text"] = "https://cdn.example.org/photo.png"
    _pump(tk_root, 0.18)
    assert getattr(app, "_clipboard_info_dialog", None) is None

    # 4. Copying a NEW matching URL -> opens DownloadInfoDialog (New download), does NOT auto-start download
    clip_state["text"] = "https://cdn.example.org/release_v2.zip"
    opened = _wait_until(
        tk_root,
        lambda: getattr(app, "_clipboard_info_dialog", None) is not None and app._clipboard_info_dialog.top.winfo_exists(),
        timeout_s=2.5,
    )
    assert opened, "Expected monitor_clipboard watcher to open DownloadInfoDialog for new matching URL"
    assert app._clipboard_info_dialog.url == "https://cdn.example.org/release_v2.zip"
    assert len(app.queue.list_tasks()) == 0, "Clipboard watcher must NEVER start downloads silently"

    # Close DownloadInfoDialog and verify SAME URL does NOT re-trigger (dedup)
    app._clipboard_info_dialog.close()
    app._clipboard_info_dialog = None
    _pump(tk_root, 0.22)
    assert getattr(app, "_clipboard_info_dialog", None) is None, "Same clipboard URL must not re-trigger DownloadInfoDialog"

    # 5. Disable monitor_clipboard via real OptionsDialog Save -> live stop
    dlg = app.open_options_dialog()
    _pump(tk_root, 0.12)
    dlg.cb_clipboard_var.set(False)
    dlg._on_save()
    _pump(tk_root, 0.12)
    assert settings.get_monitor_clipboard() is False
    assert app._clipboard_after_id is None

    clip_state["text"] = "https://cdn.example.org/should_not_pop.zip"
    _pump(tk_root, 0.22)
    assert getattr(app, "_clipboard_info_dialog", None) is None, "Disabled monitor_clipboard must stop watching live"

    # 6. Re-enable monitor_clipboard via OptionsDialog Save -> does NOT pop stale URL, DOES pop next new URL
    dlg2 = app.open_options_dialog()
    _pump(tk_root, 0.12)
    dlg2.cb_clipboard_var.set(True)
    dlg2._on_save()
    app._clipboard_poll_interval_ms = 60
    app._start_clipboard_monitor()
    _pump(tk_root, 0.18)
    assert getattr(app, "_clipboard_info_dialog", None) is None

    clip_state["text"] = "https://cdn.example.org/archive.r03"
    opened2 = _wait_until(
        tk_root,
        lambda: getattr(app, "_clipboard_info_dialog", None) is not None and app._clipboard_info_dialog.top.winfo_exists(),
        timeout_s=2.5,
    )
    assert opened2, "Re-enabled monitor_clipboard should detect new R0* URL"
    assert app._clipboard_info_dialog.url == "https://cdn.example.org/archive.r03"
    app._clipboard_info_dialog.close()


def test_s4_3_temp_dir_multipart_single_orphan_and_junction_guard_e2e(tk_root, tmp_path, monkeypatch):
    """E2E: temp_dir set via OptionsDialog holds `.jpd_<tid>` during multipart & single-stream downloads,
    merges/moves cleanly with exact SHA-256 (including EXDEV fallback), cleans orphans on startup,
    and rejects symlink/junction temp_dir with UnsafePathError."""
    payload = os.urandom(512 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()

    dest_dir = tmp_path / "DestDownloads"
    custom_temp = tmp_path / "CustomTempRoot"
    dest_dir.mkdir(parents=True, exist_ok=True)
    custom_temp.mkdir(parents=True, exist_ok=True)

    srv, port, _ = _start_range_or_flaky_server(payload, accept_ranges=True, chunk_delay_s=0.04)
    try:
        app = JPDApp(tk_root)
        # Set temp_dir via real OptionsDialog Save
        dlg = app.open_options_dialog()
        _pump(tk_root, 0.12)
        dlg.temp_var.set(str(custom_temp))
        dlg._on_save()
        _pump(tk_root, 0.10)
        assert os.path.normcase(settings.get_temp_dir()) == os.path.normcase(str(custom_temp))

        # 1. Multipart download + Pause -> verify .jpd_<tid> is inside custom_temp, NOT dest_dir
        out_file = dest_dir / "multi_pkg.bin"
        tid = app.start_download(f"http://127.0.0.1:{port}/multi_pkg.bin", str(dest_dir), parts=4)

        expected_pdir = custom_temp / f".jpd_{tid}"
        dest_pdir = dest_dir / f".jpd_{tid}"
        saw_temp_parts = _wait_until(
            tk_root,
            lambda: expected_pdir.is_dir() and any(expected_pdir.glob("part_*.tmp")),
            timeout_s=10.0,
        )
        assert saw_temp_parts, f"Expected .jpd_{tid} inside temp_dir {custom_temp}"
        assert not dest_pdir.exists(), f".jpd_{tid} must NOT be placed in dest_dir when temp_dir is configured"

        app.pause_task_by_id(tid)
        _wait_until(tk_root, lambda: app.queue.get_task(tid).status == TaskStatus.PAUSED, timeout_s=8.0)
        assert expected_pdir.is_dir(), "Paused parts directory must remain preserved in temp_dir"

        # Resume -> completes in dest_dir with exact SHA-256 and cleans .jpd_<tid> from temp_dir
        app.resume_task_by_id(tid)
        done = _wait_until(tk_root, lambda: app.queue.get_task(tid).status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert done, f"Expected COMPLETED, got {app.queue.get_task(tid).status} err={app.queue.get_task(tid).error}"
        assert out_file.is_file()
        assert hashlib.sha256(out_file.read_bytes()).hexdigest() == expected_sha
        assert not expected_pdir.exists(), ".jpd_<tid> in temp_dir must be cleaned after merge"
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Single-stream download across temp_dir -> dest_dir with simulated cross-drive EXDEV/WinError 17
    small_payload = os.urandom(96 * 1024)
    small_sha = hashlib.sha256(small_payload).hexdigest()
    srv_single, port_single, _ = _start_range_or_flaky_server(small_payload, accept_ranges=False)
    try:
        engine = DownloadEngine()
        orig_replace = os.replace
        exdev_triggered = {"count": 0}

        def _fake_cross_drive_replace(src, dst):
            # Simulate WinError 17 / EXDEV only when moving stream.part directly to final output
            if str(src).endswith("stream.part"):
                exdev_triggered["count"] += 1
                err = OSError(errno.EXDEV, "Invalid cross-device link")
                err.winerror = 17
                raise err
            return orig_replace(src, dst)

        monkeypatch.setattr(os, "replace", _fake_cross_drive_replace)
        single_out = dest_dir / "single_cross_drive.bin"
        res = engine.download(
            f"http://127.0.0.1:{port_single}/single_cross_drive.bin",
            str(single_out),
            num_parts=4,
            task_id="single_exdev_t1",
            temp_dir=str(custom_temp),
        )
        monkeypatch.setattr(os, "replace", orig_replace)
        assert res.success is True, f"Single-stream EXDEV fallback failed: {res.error}"
        assert exdev_triggered["count"] == 1
        assert hashlib.sha256(single_out.read_bytes()).hexdigest() == small_sha
        assert not (custom_temp / ".jpd_single_exdev_t1").exists()
    finally:
        srv_single.shutdown()
        srv_single.server_close()

    # 3. Startup orphan cleanup removes stale `.jpd_<orphan>` inside temp_dir
    orphan_temp = custom_temp / ".jpd_orphan_dead_task"
    orphan_temp.mkdir(parents=True, exist_ok=True)
    (orphan_temp / "part_0.tmp").write_bytes(b"stale")
    root2 = tk.Toplevel(tk_root)
    root2.withdraw()
    try:
        JPDApp(root2)
        assert not orphan_temp.exists(), "Startup orphan cleanup must also scan settings.get_temp_dir()"
    finally:
        try:
            root2.destroy()
        except Exception:
            pass

    # 4. Symlink / Junction temp_dir is rejected (UnsafePathError)
    real_outside = tmp_path / "OutsideTarget"
    real_outside.mkdir(parents=True, exist_ok=True)
    junction_temp = tmp_path / "JunctionTemp"
    created_junction = False
    if sys.platform == "win32":
        cp = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction_temp), str(real_outside)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        created_junction = cp.returncode == 0
    else:
        os.symlink(str(real_outside), str(junction_temp))
        created_junction = True

    assert created_junction, "Failed to create test directory junction/symlink"
    srv_j, port_j, _ = _start_range_or_flaky_server(small_payload, accept_ranges=True)
    try:
        engine = DownloadEngine()
        res_j = engine.download(
            f"http://127.0.0.1:{port_j}/junc.bin",
            str(dest_dir / "junc.bin"),
            num_parts=2,
            task_id="junc_test",
            temp_dir=str(junction_temp),
        )
        assert res_j.success is False
        assert res_j.error and ("reparse" in res_j.error.lower() or "junction" in res_j.error.lower() or "symlink" in res_j.error.lower())
        assert not (real_outside / ".jpd_junc_test").exists()
    finally:
        srv_j.shutdown()
        srv_j.server_close()
        if sys.platform == "win32" and junction_temp.exists():
            subprocess.run(["cmd", "/c", "rmdir", str(junction_temp)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_s4_4_connection_type_retry_preset_e2e(tk_root, tmp_path):
    """E2E: connection_type preset changed via real OptionsDialog Save controls actual retry budget:
    flaky server fails 4 consecutive times on part 0 -> FAILS on 'high' (max_retries=3),
    SUCCEEDS on 'medium' (max_retries=5) with exact SHA-256."""
    payload = os.urandom(128 * 1024)
    expected_sha = hashlib.sha256(payload).hexdigest()

    # Fail first 4 GET requests for part 0 (Range: bytes=0-...), succeed on 5th+
    srv, port, srv_state = _start_range_or_flaky_server(payload, accept_ranges=True, fail_first_n_part0_gets=4)
    try:
        app = JPDApp(tk_root)
        # Speed up backoff slightly ONLY via engine._sleep_interruptible? No! Test real preset params
        # without mutating retry counts; keep backoff fast enough for CI by capping sleep inside test only
        # if needed — actually on medium 0.75+1.5+3.0+5.0 = 10.25s which is fast and 100% real!

        # 1. Select 'high' (index 0 -> max_retries=3 -> 4 total attempts -> all 4 hit HTTP 500 -> FAIL)
        dlg = app.open_options_dialog()
        _pump(tk_root, 0.12)
        dlg.conn_type_var.set(dlg._conn_type_labels[0])
        dlg._on_save()
        _pump(tk_root, 0.10)
        assert settings.get_connection_type() == "high"

        out_high = tmp_path / "flaky_high.bin"
        tid_high = app.start_download(f"http://127.0.0.1:{port}/flaky_high.bin", str(tmp_path), parts=2)
        finished_high = _wait_until(
            tk_root,
            lambda: app.queue.get_task(tid_high).status in (TaskStatus.FAILED, TaskStatus.COMPLETED),
            timeout_s=15.0,
        )
        assert finished_high
        assert app.queue.get_task(tid_high).status == TaskStatus.FAILED, "Expected 'high' (max_retries=3) to FAIL after 4 HTTP 500s"
        assert srv_state["part0_get_count"] == 4, f"Expected exactly 4 attempts on 'high', got {srv_state['part0_get_count']}"

        # 2. Switch to 'medium' (index 1 -> max_retries=5 -> 6 total attempts -> succeeds on 5th!) via OptionsDialog Save
        srv_state["part0_get_count"] = 0
        dlg2 = app.open_options_dialog()
        _pump(tk_root, 0.12)
        dlg2.conn_type_var.set(dlg2._conn_type_labels[1])
        dlg2._on_save()
        _pump(tk_root, 0.10)
        assert settings.get_connection_type() == "medium"

        out_med = tmp_path / "flaky_medium.bin"
        tid_med = app.start_download(f"http://127.0.0.1:{port}/flaky_medium.bin", str(tmp_path), parts=2)
        finished_med = _wait_until(
            tk_root,
            lambda: app.queue.get_task(tid_med).status in (TaskStatus.FAILED, TaskStatus.COMPLETED),
            timeout_s=25.0,
        )
        assert finished_med
        assert app.queue.get_task(tid_med).status == TaskStatus.COMPLETED, (
            f"Expected 'medium' (max_retries=5) to SUCCEED on 5th attempt, got {app.queue.get_task(tid_med).status} "
            f"err={app.queue.get_task(tid_med).error}"
        )
        assert srv_state["part0_get_count"] == 5
        assert hashlib.sha256(out_med.read_bytes()).hexdigest() == expected_sha
    finally:
        srv.shutdown()
        srv.server_close()


def test_s4_5_options_dialog_removes_not_active_badges(tk_root):
    """E2E UI + i18n: all S4 Settings controls are active — zero 'Belum aktif' / 'Not active yet'
    badges or dead i18n/helper symbols remain anywhere in OptionsDialog or i18n."""
    from jpd_gui.i18n import STRINGS

    for lang_key, table in STRINGS.items():
        assert "opt_badge_not_active" not in table, f"Dead key opt_badge_not_active still in i18n[{lang_key}]"
        for k, v in table.items():
            if isinstance(v, str):
                assert v.strip().lower() not in ("not active yet", "belum aktif"), (
                    f"Stale inactive label found in i18n[{lang_key}][{k}]={v!r}"
                )
    assert not hasattr(OptionsDialog, "_make_not_active_badge"), "Dead helper _make_not_active_badge must be removed"

    app = JPDApp(tk_root)
    dlg = app.open_options_dialog()
    _pump(tk_root, 0.15)
    try:
        for tab_key in ("general", "file_types", "save_to", "connection"):
            dlg.select_tab(tab_key, move_focus=False)
            _pump(tk_root, 0.05)
            tab_frame = dlg._tab_frames[tab_key]
            texts = _collect_all_text_and_badges(tab_frame)
            bad = [t for t in texts if t.lower() in ("belum aktif", "not active", "not active yet")]
            assert not bad, f"Tab '{tab_key}' still has inactive badges: {bad}"
    finally:
        dlg._on_cancel()
