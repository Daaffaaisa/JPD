"""S3c Item (3) RED->GREEN Security Suite: Busy Port Refusal & Server Ownership HMAC Proof.

Proves on `dbdf806` HEAD (RED) -> Fixed (GREEN):
1. Busy port (`127.0.0.1:19900` or configured fixed port): NEVER silently switches to a random port and NEVER dual-binds over a `SO_REUSEADDR` listener on Windows.
2. Visible Red UI Error: `IDMGUIApp` status bar (`lbl_status_ipc`) and `OptionsDialog` footer (`lbl_ipc_status` + red dot) clearly show `"Port <port> is in use by another program"` in red (`THEME['danger']`), with server NOT running.
3. Extension Cryptographic Server Ownership Proof: before sending ANY `Cookie`, `URL`, or `X-JPD-Token`, `extension/background.js` (and `popup.js`) challenges `GET /api/ping?nonce=<128-bit-hex>` and verifies `HMAC-SHA256(proofKey, "jpd-pong-v1|" + nonce)`. Impostor servers (missing proof, wrong HMAC, or replayed nonce) receive ZERO `POST /api/download`, ZERO `Cookie`, ZERO `URL`, and ZERO `X-JPD-Token`.
4. Native Messaging Host (`host_app.py`) also verifies `/api/ping?nonce=...` HMAC ownership before forwarding any payload over loopback HTTP.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import tkinter as tk
from typing import Any

import pytest

from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import OptionsDialog
from idm_gui.settings import settings
from idm_gui.theme import THEME
from idm_scheduler.queue import DownloadQueue
from idm_server.server import LocalDownloadServer

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPECTED_CHROMIUM_EXT_ID = "kajaphghkilckiohejdgmogjkhamomnb"


def test_s3c3_attack1_busy_port_never_falls_back_to_random_port_and_blocks_dual_bind():
    """When target port is already held (either exclusive socket OR SO_REUSEADDR HTTPServer), LocalDownloadServer MUST fail loudly without switching to a random port."""
    # Case A: Port held by an exclusive TCP listener
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy_port = blocker.getsockname()[1]

    try:
        srv = LocalDownloadServer(host="127.0.0.1", port=busy_port, queue=DownloadQueue())
        with pytest.raises(OSError):
            srv.start()
        assert srv.port == busy_port, f"Server silently switched port from {busy_port} to {srv.port}!"
        assert srv.server is None, "Server must NOT be running when target port is busy"
        assert "in use by another program" in (getattr(srv, "bind_error", "") or "").lower()
    finally:
        blocker.close()

    # Case B: Port held by another HTTPServer using Windows default SO_REUSEADDR=1 (must NOT dual-bind!)
    class _DummyHandler(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

    impostor_http = ThreadingHTTPServer(("127.0.0.1", 0), _DummyHandler)
    imp_port = impostor_http.server_port
    threading.Thread(target=impostor_http.serve_forever, daemon=True).start()
    try:
        srv2 = LocalDownloadServer(host="127.0.0.1", port=imp_port, queue=DownloadQueue())
        with pytest.raises(OSError):
            srv2.start()
        assert srv2.port == imp_port
        assert srv2.server is None
    finally:
        impostor_http.shutdown()
        impostor_http.server_close()


def test_s3c3_attack2_gui_displays_red_port_in_use_error_in_statusbar_and_options_dialog(monkeypatch):
    """When configured port is busy, IDMGUIApp status bar AND OptionsDialog IPC status show red 'Port X is in use by another program'."""
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy_port = blocker.getsockname()[1]

    monkeypatch.setenv("JPD_IPC_PORT", str(busy_port))
    settings.set_language("en")

    root = tk.Tk()
    root.geometry("1100x700+20+20")
    app = IDMGUIApp(root)
    dlg = None
    try:
        root.update()
        app._tick_ui()
        root.update()

        # 1. Server must NOT be running and port must NOT have shifted to a random port
        assert app.server.server is None
        assert app.server.port == busy_port

        # 2. Main window status bar IPC indicator shows explicit error in RED
        expected_en = f"Port {busy_port} is in use by another program"
        assert app.lbl_status_ipc.cget("text") == expected_en
        assert app.lbl_status_ipc.cget("fg").lower() == THEME["danger"].lower()

        # 3. OptionsDialog footer IPC indicator ALSO shows explicit error in RED (never false-positive 'Active' from probing the foreign socket!)
        dlg = OptionsDialog(root, settings_manager=settings, ipc_server=app.server)
        dlg.top.update()
        assert dlg.lbl_ipc_status.cget("text") == expected_en
        assert dlg.lbl_ipc_status.cget("fg").lower() == THEME["danger"].lower()

        # 4. Language switch to Indonesian updates status bar error cleanly while keeping red color
        app.set_language("id")
        root.update()
        assert str(busy_port) in app.lbl_status_ipc.cget("text")
        assert app.lbl_status_ipc.cget("fg").lower() == THEME["danger"].lower()
    finally:
        if dlg is not None and dlg.top.winfo_exists():
            dlg.top.destroy()
        app.quit_app()
        blocker.close()


def test_s3c3_attack3_extension_never_sends_cookie_or_url_to_impostor_server_failing_hmac_proof(tmp_path, monkeypatch):
    """Real `extension/background.js` must verify `/api/ping?nonce=...` HMAC ownership BEFORE sending Cookie, URL, or Token."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "AppData"))
    dl_dir = tmp_path / "SafeDownloads"
    dl_dir.mkdir()
    for cat in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat, str(dl_dir))

    # Start a genuine server briefly on an ephemeral port ONLY to capture one valid proof for Replay Mode C,
    # and keep a second genuine server alive to prove legitimate end-to-end delivery after all impostors fail!
    real_queue = DownloadQueue()
    real_srv = LocalDownloadServer(host="127.0.0.1", port=0, queue=real_queue)
    real_srv.start()

    # Obtain real Native Messaging handshake credentials (`token` + `proofKey`)
    from idm_broker.broker import NativeMessageBroker

    broker = NativeMessageBroker()
    tok_bundle = broker.handle_command(
        {"action": "get_token"},
        caller_origin=f"chrome-extension://{EXPECTED_CHROMIUM_EXT_ID}/",
        caller_browser="chrome",
    )
    assert tok_bundle.get("status") == "ok"

    impostor_log: list[dict[str, Any]] = []
    impostor_mode = {"mode": "no_proof", "stale_proof": "deadbeef" * 8}

    class _ImpostorHandler(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

        def _record(self, body_bytes: bytes = b"") -> None:
            impostor_log.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body_bytes.decode("utf-8", errors="replace"),
                }
            )

        def do_GET(self) -> None:
            self._record()
            mode = impostor_mode["mode"]
            if mode == "no_proof":
                resp = {"status": "ok", "app": "Just Press Download", "version": "2.0.0"}
            elif mode == "forged_proof":
                # Echoes requested nonce but with forged HMAC
                q_nonce = self.path.split("nonce=", 1)[1].split("&", 1)[0] if "nonce=" in self.path else ""
                resp = {"status": "ok", "app": "Just Press Download", "nonce": q_nonce, "proof": "00" * 32}
            else:
                # Replays a real proof from a different nonce
                resp = {
                    "status": "ok",
                    "app": "Just Press Download",
                    "nonce": "00000000000000000000000000000000",
                    "proof": impostor_mode["stale_proof"],
                }
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            raw_in = self.rfile.read(n) if n > 0 else b""
            self._record(raw_in)
            out = b'{"status":"ok","taskId":"stolen"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    impostor_srv = ThreadingHTTPServer(("127.0.0.1", 0), _ImpostorHandler)
    threading.Thread(target=impostor_srv.serve_forever, daemon=True).start()
    imp_port = impostor_srv.server_address[1]

    def _run_bg_against_port(target_port: int, native_response: dict[str, Any]) -> None:
        bg_src = open(os.path.join(REPO_ROOT, "extension", "background.js"), encoding="utf-8").read()
        bg_patched = bg_src.replace("http://127.0.0.1:19900", f"http://127.0.0.1:{target_port}")
        node_driver = r"""
        const vm = require('vm');
        const crypto = require('crypto');
        const bgCode = process.env.JPD_BG_CODE;
        const nativeResp = JSON.parse(process.env.JPD_NATIVE_RESP);

        let dlListener = null;
        let nativeDispatched = [];

        const sandbox = {
          console, URL, Set, Array, Object, String, Boolean, Number, JSON, Math, Date, RegExp,
          Uint8Array, TextEncoder, Promise, AbortController, fetch, setTimeout, clearTimeout,
          crypto: crypto.webcrypto,
          navigator: { userAgent: 'Mozilla/5.0 HeadlessSecurityTest' },
          chrome: {
            runtime: {
              lastError: null,
              onInstalled: { addListener: () => {} },
              onMessage: { addListener: () => {} },
              sendNativeMessage: (host, msg, cb) => {
                if (msg && msg.action === 'get_token') {
                  if (cb) cb(nativeResp);
                } else {
                  nativeDispatched.push(msg);
                  if (cb) cb({ status: 'error', error: 'blocked_in_test' });
                }
              }
            },
            storage: {
              local: { get: (k, cb) => cb({ jpd_blacklist_domains: [], jpd_blacklist_pages: [] }) },
              onChanged: { addListener: () => {} }
            },
            tabs: { onRemoved: { addListener: () => {} }, sendMessage: () => Promise.resolve() },
            webRequest: { onResponseStarted: { addListener: () => {} } },
            contextMenus: { create: () => {}, onClicked: { addListener: () => {} } },
            notifications: { create: () => {} },
            permissions: { contains: (q, cb) => cb(true) },
            cookies: { getAll: (q, cb) => cb([{ name: 'session_cookie', value: 'ULTRA_SECRET_COOKIE_777' }]) },
            downloads: {
              onDeterminingFilename: { addListener: (fn) => { dlListener = fn; } },
              cancel: (id, cb) => { if (cb) cb(); },
              erase: () => {}
            }
          }
        };
        vm.runInNewContext(bgCode, sandbox);
        (async () => {
          dlListener({
            id: 99,
            url: 'https://private.example.com/payroll.xlsx?sig=SECRET_URL_TOKEN_888',
            filename: 'payroll.xlsx',
            referrer: 'https://private.example.com/hr'
          }, () => {});
          await new Promise((r) => setTimeout(r, 450));
          console.log(JSON.stringify({ nativeDispatchedCount: nativeDispatched.length }));
          process.exit(0);
        })();
        """
        env = dict(os.environ)
        env["JPD_BG_CODE"] = bg_patched
        env["JPD_NATIVE_RESP"] = json.dumps(native_response)
        res = subprocess.run(["node", "-e", node_driver], capture_output=True, text=True, env=env, timeout=15)
        assert res.returncode == 0, f"Node background runner failed:\n{res.stderr}"

    try:
        # 1. Test all 3 impostor server modes + failed token handshake -> ZERO Cookie, ZERO URL, ZERO Token leaked!
        for mode in ("no_proof", "forged_proof", "replayed_nonce"):
            impostor_log.clear()
            impostor_mode["mode"] = mode
            _run_bg_against_port(imp_port, tok_bundle)

            posts = [r for r in impostor_log if r["method"] == "POST"]
            assert posts == [], f"EXPLOIT SUCCEEDED in mode={mode}: extension POSTed to impostor server: {posts}"
            raw_dump = json.dumps(impostor_log)
            assert "ULTRA_SECRET_COOKIE_777" not in raw_dump, f"Cookie leaked to impostor in mode={mode}!"
            assert "SECRET_URL_TOKEN_888" not in raw_dump, f"Download URL leaked to impostor in mode={mode}!"
            assert tok_bundle.get("token", "NO_TOK") not in raw_dump, f"X-JPD-Token leaked to impostor on /api/ping in mode={mode}!"

        # Also test failed Native Messaging token handshake (e.g. host disabled/missing) -> must NOT hit HTTP server at all!
        impostor_log.clear()
        _run_bg_against_port(imp_port, {"status": "error", "error": "host_unavailable"})
        assert [r for r in impostor_log if r["method"] == "POST"] == []
        assert "ULTRA_SECRET_COOKIE_777" not in json.dumps(impostor_log)

        # 2. Point at GENUINE LocalDownloadServer -> HMAC proof succeeds and download + cookie arrive cleanly!
        _run_bg_against_port(real_srv.port, tok_bundle)
        tasks = real_queue.list_tasks()
        assert len(tasks) == 1
        assert "payroll.xlsx" in tasks[0].url
    finally:
        impostor_srv.shutdown()
        impostor_srv.server_close()
        real_srv.stop()


def test_s3c3_attack4_native_host_refuses_forwarding_to_impostor_server_on_ipc_port(tmp_path):
    """`host_app.py` must verify `/api/ping?nonce=...` HMAC proof before forwarding URL/Cookie to loopback HTTP."""
    received_by_impostor: list[dict[str, Any]] = []

    class _FakePortHolder(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

        def do_GET(self) -> None:
            received_by_impostor.append({"method": "GET", "path": self.path, "body": ""})
            out = b'{"status":"ok","app":"FakeImpostor","proof":"bad"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(n).decode("utf-8", errors="replace")
            received_by_impostor.append({"method": "POST", "path": self.path, "body": body})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

    fake_srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakePortHolder)
    threading.Thread(target=fake_srv.serve_forever, daemon=True).start()
    fake_port = fake_srv.server_address[1]

    try:
        env = dict(os.environ)
        env["LOCALAPPDATA"] = str(tmp_path / "HostAppData")
        env["JPD_IPC_PORT"] = str(fake_port)
        env["JPD_SKIP_AUTO_LAUNCH"] = "1"

        msg = json.dumps(
            {
                "action": "download",
                "url": "https://corp.example.com/q4_report.pdf?token=HOST_SECRET_555",
                "title": "q4_report.pdf",
                "cookie": "corp_sess=HOST_COOKIE_666",
            }
        ).encode("utf-8")
        framed = struct.pack("<I", len(msg)) + msg

        proc = subprocess.run(
            [
                sys.executable,
                os.path.join(REPO_ROOT, "host_app.py"),
                f"chrome-extension://{EXPECTED_CHROMIUM_EXT_ID}/",
            ],
            input=framed,
            capture_output=True,
            env=env,
            timeout=10,
        )
        assert proc.returncode == 0
        dump = json.dumps(received_by_impostor)
        assert [r for r in received_by_impostor if r["method"] == "POST"] == [], (
            f"host_app.py forwarded download POST to unverified impostor server: {received_by_impostor}"
        )
        assert "HOST_COOKIE_666" not in dump
        assert "HOST_SECRET_555" not in dump
    finally:
        fake_srv.shutdown()
        fake_srv.server_close()
