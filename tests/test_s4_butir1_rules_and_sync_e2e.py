"""End-to-end tests for S4 Butir 1 (`file_types` & `exceptions` single-source matcher,
inline Settings validation, authenticated `/api/rules`, Node VM live sync & offline fallback,
protocol handler enforcement, and real Chromium for Testing live Settings->Extension sync).
"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from jpd_core import extension_packager as ext_packager
from jpd_core.browser_ident import get_or_create_ipc_secret, issue_ipc_token
from jpd_core.rules import (
    DEFAULT_EXCEPTIONS,
    DEFAULT_FILE_TYPES,
    compute_rules_version,
    extract_normalized_hostname,
    is_host_excluded,
    is_url_excluded,
    matches_file_type,
    normalize_exception_pattern,
    normalize_file_type_pattern,
    normalize_hostname_to_punycode,
    parse_exception_patterns,
    parse_file_type_patterns,
    should_auto_intercept,
    validate_exceptions_input,
    validate_file_types_input,
)
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import OptionsDialog
from jpd_gui.settings import SettingsManager, settings
from jpd_scheduler.queue import DownloadQueue
from jpd_server.server import LocalDownloadServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _find_testing_chromium_binary() -> str | None:
    """Finds Playwright Chromium (Chromium for Testing) via real user profile (not pytest-overridden LOCALAPPDATA)."""
    pw_root = Path.home() / "AppData" / "Local" / "ms-playwright"
    if pw_root.is_dir():
        for cand in sorted(pw_root.glob("chromium-*/chrome-win64/chrome.exe"), reverse=True):
            if cand.is_file():
                return str(cand)
        for cand in sorted(pw_root.glob("chromium-*/chrome-win/chrome.exe"), reverse=True):
            if cand.is_file():
                return str(cand)
    edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    if edge.is_file():
        return str(edge)
    return None


def test_s4_b1_shared_matcher_validation_punycode_and_edge_cases():
    """Unit & contract verification of `jpd_core.rules` single-source matcher & validator."""
    # 1. Separators (space, newline, CRLF, tab), case-insensitive, fnmatch wildcards
    raw_ft = "R0*\n  MYBIN\r\n\t.Zip  *.Tar "
    ok_ft, errs_ft = validate_file_types_input(raw_ft)
    assert ok_ft is True and errs_ft == []
    pats = parse_file_type_patterns(raw_ft)
    assert pats == ["r0*", "mybin", "zip", "tar"]
    assert matches_file_type("https://cdn.example.org/pack.R01", raw_ft) is True
    assert matches_file_type("https://cdn.example.org/pack.r09?dl=1#frag", raw_ft) is True
    assert matches_file_type("https://cdn.example.org/pack.r10", raw_ft) is False
    assert matches_file_type("https://cdn.example.org/download?id=1", raw_ft, filename="Archive.ZIP") is True
    assert matches_file_type("https://cdn.example.org/item.png", raw_ft) is False

    # 2. Inline validation rejects bare wildcards, path chars, and full URLs
    for bad_ft in ("*", "**", "*.*", "*.", "?", "ZIP *", "foo/bar", r"foo\bar", "http://a.com/x.zip", "a:b"):
        ok, errs = validate_file_types_input(bad_ft)
        assert ok is False and len(errs) >= 1, f"Expected file_types invalid for {bad_ft!r}"

    for bad_ex in (
        "*",
        "**",
        "*.*",
        "*.",
        "?",
        "http://speedtest.net",
        "https://speedtest.net/test",
        "*.speedtest.net/path/*",
        r"speedtest.net\path",
        "speedtest.net:8080",
        "user@speedtest.net",
    ):
        ok, errs = validate_exceptions_input(bad_ex)
        assert ok is False and len(errs) >= 1, f"Expected exceptions invalid for {bad_ex!r}"

    # Empty inputs are valid (disables matching cleanly)
    assert validate_file_types_input("") == (True, [])
    assert validate_exceptions_input("   \n  ") == (True, [])

    # Defensive runtime parser skips corrupt tokens (e.g. hand-edited settings.json with "*")
    assert parse_file_type_patterns("* ZIP foo/bar") == ["zip"]
    assert parse_exception_patterns("* https://bad.example/x *.speedtest.net") == ["*.speedtest.net"]
    assert matches_file_type("https://cdn.example.org/a.png", "* ZIP") is False
    assert is_url_excluded("https://anything.example/a.zip", "*") is False

    # 3. Hostname-only matching: ignores scheme, userinfo, port, path, query, fragment
    raw_ex = "*.speedtest.net\nfast.com\r\n*.münchen.de"
    ok_ex, errs_ex = validate_exceptions_input(raw_ex)
    assert ok_ex is True and errs_ex == []
    assert normalize_hostname_to_punycode("MÜNCHEN.DE.") == "xn--mnchen-3ya.de"
    assert normalize_exception_pattern("*.MÜNCHEN.de") == "*.xn--mnchen-3ya.de"
    assert extract_normalized_hostname("https://user:pass@A.B.MÜNCHEN.DE:8443/speedtest.net/x.zip?h=fast.com#ref") == (
        "a.b.xn--mnchen-3ya.de"
    )

    # Multi-level subdomains + apex + IDN punycode equivalence
    assert is_url_excluded("https://speedtest.net/f.zip", raw_ex) is True
    assert is_url_excluded("https://sub.speedtest.net/f.zip", raw_ex) is True
    assert is_url_excluded("https://a.b.c.speedtest.net:8443/f.zip?x=1", raw_ex) is True
    assert is_url_excluded("https://user:pw@edge.fast.com:9000/f.zip", raw_ex) is True
    assert is_url_excluded("https://dl.xn--mnchen-3ya.de/f.zip", raw_ex) is True
    assert is_url_excluded("https://a.b.münchen.de/f.zip", "*.xn--mnchen-3ya.de") is True
    assert is_url_excluded("https://cdn.ok.example/f.zip", raw_ex, referer="https://a.b.münchen.de/page") is True

    # Hostname boundary protection & path/query spoofing resistance
    assert is_url_excluded("https://evilspeedtest.net/f.zip", raw_ex) is False
    assert is_url_excluded("https://speedtest.net.evil.example/f.zip", raw_ex) is False
    assert is_url_excluded("https://notfast.com/f.zip", raw_ex) is False
    assert is_url_excluded("https://ok.example/https://speedtest.net/f.zip?host=fast.com#speedtest.net", raw_ex) is False
    assert is_host_excluded("a.b.speedtest.net", ["*.speedtest.net"]) is True

    # Unified decision helper
    assert should_auto_intercept("https://a.b.speedtest.net/x.zip", file_types="ZIP", exceptions=raw_ex) == (
        False,
        "site_excluded",
    )
    assert should_auto_intercept("https://cdn.ok.example/x.png", file_types="ZIP", exceptions=raw_ex) == (
        False,
        "file_type_not_matched",
    )
    assert should_auto_intercept("https://cdn.ok.example/x.zip", file_types="ZIP", exceptions=raw_ex) == (True, "ok")


def test_s4_b1_options_dialog_inline_validation_holds_save_and_jumps_to_tab(tmp_path):
    """Settings inline validation rejects bare `*`, path chars, and full URLs,
    holds Save (does not persist or close), jumps to the `file_types` tab, and shows localized EN/ID error."""
    cfg_path = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg_path))
    sm.set_language("en")
    sm.set_file_types("ZIP MP4")
    sm.set_exceptions("*.speedtest.net")

    root = tk.Tk()
    root.withdraw()
    orig_lang = settings.data.get("language", "id")
    settings.data["language"] = "en"
    saved_calls: list[str] = []
    try:
        dlg = OptionsDialog(root, settings_manager=sm, on_save_callback=lambda lang: saved_calls.append(lang))
        root.update()

        # Case 1: Invalid bare "*" in file_types while user is on "general" tab -> holds Save & jumps to "file_types"
        dlg.exts_box.set_text("ZIP *")
        dlg.select_tab("general", move_focus=False)
        root.update()
        assert dlg._active_tab == "general"

        dlg._on_save()
        root.update()
        assert dlg.top.winfo_exists(), "Dialog must remain open when file_types validation fails"
        assert dlg._active_tab == "file_types", "Validation failure must jump to file_types tab"
        assert saved_calls == []
        assert sm.get_file_types() == "ZIP MP4", "Invalid file_types must NOT be saved"
        assert "*" in dlg.lbl_exts_error.cget("text")
        assert dlg.lbl_exts_error.winfo_manager()

        # Fix file_types, break exceptions with full URL -> holds Save & shows exceptions error
        dlg.exts_box.set_text("ZIP MP4")
        dlg.exceptions_var.set("https://speedtest.net/test *.fast.com")
        dlg.select_tab("connection", move_focus=False)
        root.update()

        dlg._on_save()
        root.update()
        assert dlg.top.winfo_exists(), "Dialog must remain open when exceptions validation fails"
        assert dlg._active_tab == "file_types", "Validation failure must jump back to file_types tab"
        assert saved_calls == []
        assert sm.get_exceptions() == "*.speedtest.net"
        assert dlg.lbl_exts_error.cget("text") == ""
        assert "https://speedtest.net/test" in dlg.lbl_exceptions_error.cget("text")
        assert dlg.lbl_exceptions_error.winfo_manager()

        # Also test path pattern rejection in exceptions
        dlg.exceptions_var.set("*.example.com/private/*")
        dlg._on_save()
        root.update()
        assert dlg.top.winfo_exists()
        assert "*.example.com/private/*" in dlg.lbl_exceptions_error.cget("text")

        # Fix exceptions to valid IDN hostname pattern -> Save succeeds cleanly!
        dlg.exts_box.set_text("ZIP\nR0* MYEXT")
        dlg.exceptions_var.set("*.speedtest.net *.münchen.de")
        dlg._on_save()
        root.update()
        assert not dlg.top.winfo_exists()
        assert saved_calls == ["en"]
        assert sm.get_file_types() == "ZIP\nR0* MYEXT"
        assert sm.get_exceptions() == "*.speedtest.net *.münchen.de"
    finally:
        settings.data["language"] = orig_lang
        try:
            root.destroy()
        except tk.TclError:
            pass


def test_s4_b1_api_rules_auth_isolation_and_protocol_enforcement(tmp_path, monkeypatch):
    """GET /api/rules requires valid IPC token & enabled browser, returns ONLY rules (no other data),
    updates live on Settings change; protocol handler enforces exceptions (`auto_start=False`)."""
    cfg_path = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg_path))
    sm.set_file_types("ZIP R0*")
    sm.set_exceptions("*.speedtest.net *.münchen.de")

    monkeypatch.setattr("jpd_gui.settings.settings.data", sm.data)
    monkeypatch.setattr("jpd_gui.settings.settings.config_path", sm.config_path)

    q = DownloadQueue()
    received_proto: list[dict[str, Any]] = []
    port = _free_port()
    srv = LocalDownloadServer(
        host="127.0.0.1",
        port=port,
        queue=q,
        on_task_added=lambda tid, p: received_proto.append(p),
    )
    srv.start()
    try:
        base = f"http://127.0.0.1:{port}"
        # 1. Unauthenticated / forged token rejected with 401
        assert requests.get(f"{base}/api/rules", timeout=5).status_code == 401
        assert requests.get(f"{base}/api/rules", headers={"X-JPD-Token": "forged-tok"}, timeout=5).status_code == 401

        # 2. Valid token returns ONLY rules fields (zero leakage of tasks, paths, secrets, or other settings)
        tok = issue_ipc_token("chrome")
        r = requests.get(f"{base}/api/rules", headers={"X-JPD-Token": tok}, timeout=5)
        assert r.status_code == 200
        body = r.json()
        assert set(body.keys()) == {
            "status",
            "rulesVersion",
            "fileTypes",
            "exceptions",
            "fileTypePatterns",
            "exceptionPatterns",
        }
        assert body["status"] == "ok"
        assert body["fileTypes"] == "ZIP R0*"
        assert body["exceptions"] == "*.speedtest.net *.münchen.de"
        assert body["fileTypePatterns"] == ["zip", "r0*"]
        assert body["exceptionPatterns"] == ["*.speedtest.net", "*.xn--mnchen-3ya.de"]
        assert body["rulesVersion"] == compute_rules_version("ZIP R0*", "*.speedtest.net *.münchen.de")

        # 3. Live update: changing settings immediately changes GET /api/rules + rulesVersion
        sm.set_file_types("MYCUSTOM")
        r2 = requests.get(f"{base}/api/rules", headers={"X-JPD-Token": tok}, timeout=5)
        assert r2.status_code == 200
        body2 = r2.json()
        assert body2["fileTypePatterns"] == ["mycustom"]
        assert body2["rulesVersion"] != body["rulesVersion"]

        # 4. Disabled browser rejected with 403 even on /api/rules
        sm.data["browser_integration"]["chrome"] = False
        sm._save()
        r3 = requests.get(f"{base}/api/rules", headers={"X-JPD-Token": tok}, timeout=5)
        assert r3.status_code == 403
        sm.data["browser_integration"]["chrome"] = True
        sm._save()

        # 5. Protocol handler / explicit dispatch on excluded site forces auto_start=False (never silent auto-start)
        r_proto = requests.post(
            f"{base}/api/download",
            headers={"Content-Type": "application/json", "X-JPD-Token": tok},
            json={
                "url": "https://a.b.münchen.de:8443/pkg.mycustom",
                "title": "pkg.mycustom",
                "auto_start": True,
                "from_protocol": True,
                "auto_intercept": False,
            },
            timeout=5,
        )
        assert r_proto.status_code == 200
        assert len(received_proto) == 1
        assert received_proto[0]["auto_start"] is False

        # 6. Backwards compatibility: /api/ping keeps minExtensionVersion == 1.3.0 while manifest bumped to 1.4.0
        ping = requests.get(f"{base}/api/ping", timeout=5).json()
        assert ping["minExtensionVersion"] == "1.3.0"
        manifest = json.loads((REPO_ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["version"] == "1.4.0"
    finally:
        srv.stop()


def test_s4_b1_extension_live_rules_sync_and_offline_fallback_node_vm(tmp_path, monkeypatch):
    """Node VM against real LocalDownloadServer:
    1. Offline fallback: unreachable desktop app falls back to default rules cleanly (zero hang).
    2. Online live sync via GET /api/rules: changing Settings updates extension interception live
       (custom ext, removed ext, empty list, punycode IDN exception, path-spoofing resistance)."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node binary not available")

    cfg_path = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg_path))
    sm.set_file_types("ZIP")
    sm.set_exceptions("*.speedtest.net")
    monkeypatch.setattr("jpd_gui.settings.settings.data", sm.data)
    monkeypatch.setattr("jpd_gui.settings.settings.config_path", sm.config_path)

    q = DownloadQueue()
    live_port = _free_port()
    dead_port = _free_port()
    srv = LocalDownloadServer(host="127.0.0.1", port=live_port, queue=q)
    srv.start()
    try:
        tok = issue_ipc_token("chrome")
        proof_key = get_or_create_ipc_secret().hex()
        # Use genuine server proof key via helper
        from jpd_core.browser_ident import get_server_proof_key_hex

        proof_key = get_server_proof_key_hex()

        # Part A: Offline fallback (app not running on dead_port)
        offline_js = f"""
const fs = require("fs");
const vm = require("vm");
const crypto = require("crypto");
const compatSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "compat.js"))}, "utf8");
const bgSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "background.js"))}, "utf8")
  .replace("http://127.0.0.1:19900", "http://127.0.0.1:{dead_port}");

let determineCb = null;
const canceled = [];
const ctx = vm.createContext({{
  URL, Set, Promise, Uint8Array, TextEncoder, AbortController, setTimeout, clearTimeout, console, fetch,
  crypto: crypto.webcrypto,
  navigator: {{ userAgent: "Chrome/130" }},
  chrome: {{
    runtime: {{
      lastError: null,
      onInstalled: {{ addListener: () => {{}} }},
      onMessage: {{ addListener: () => {{}} }},
      sendNativeMessage: (h, m, cb) => cb({{ status: "error", error: "offline" }})
    }},
    storage: {{ local: {{ get: (k, cb) => cb({{}}) }}, session: {{ get: (k, cb) => cb({{}}), set: () => {{}} }}, onChanged: {{ addListener: () => {{}} }} }},
    permissions: {{ contains: (p, cb) => cb(false) }},
    cookies: {{ getAll: (q, cb) => cb([]) }},
    contextMenus: {{ removeAll: (cb) => cb && cb(), create: () => {{}}, onClicked: {{ addListener: () => {{}} }} }},
    notifications: {{ create: () => {{}} }},
    tabs: {{ onRemoved: {{ addListener: () => {{}} }}, sendMessage: () => Promise.resolve() }},
    webRequest: {{ onResponseStarted: {{ addListener: () => {{}} }} }},
    downloads: {{
      onDeterminingFilename: {{ addListener: (fn) => {{ determineCb = fn; }} }},
      cancel: (id, cb) => {{ canceled.push(id); if (cb) cb(); }},
      erase: () => {{}}
    }}
  }}
}});
ctx.globalThis = ctx;
vm.runInContext(compatSrc, ctx);
vm.runInContext(bgSrc, ctx);

(async () => {{
  await new Promise((r) => determineCb({{ id: 1, url: "https://cdn.ok.example/a.zip", filename: "a.zip", referrer: "" }}, r));
  await new Promise((r) => determineCb({{ id: 2, url: "https://cdn.ok.example/a.mycustom", filename: "a.mycustom", referrer: "" }}, r));
  await new Promise((r) => determineCb({{ id: 3, url: "https://a.b.speedtest.net/a.zip", filename: "a.zip", referrer: "" }}, r));
  console.log(JSON.stringify({{ canceled }}));
}})();
"""
        proc_off = subprocess.run([node_bin, "-e", offline_js], capture_output=True, text=True, timeout=15)
        assert proc_off.returncode == 0, proc_off.stderr
        res_off = json.loads(proc_off.stdout.strip().splitlines()[-1])
        assert res_off["canceled"] == [1], f"Offline fallback should use default rules (zip only, excl speedtest): {res_off}"

        # Part B: Online live sync against REAL LocalDownloadServer as Settings mutates!
        # Use a small control pipe: Node runs phase 1, pauses? Simpler: run a helper HTTP trigger in Python?
        # Even cleaner: expose a test-only state mutation endpoint or run 2 steps inside one Node script via a local hook!
        hook_srv_port = _free_port()

        class _HookHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                ln = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(ln).decode("utf-8"))
                sm.set_file_types(body["file_types"])
                sm.set_exceptions(body["exceptions"])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"ok")

        hook_srv = socketserver.TCPServer(("127.0.0.1", hook_srv_port), _HookHandler)
        threading.Thread(target=hook_srv.serve_forever, daemon=True).start()
        try:
            online_js = f"""
const fs = require("fs");
const vm = require("vm");
const crypto = require("crypto");
const compatSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "compat.js"))}, "utf8");
const bgSrc = fs.readFileSync({json.dumps(str(REPO_ROOT / "extension" / "background.js"))}, "utf8")
  .replace("http://127.0.0.1:19900", "http://127.0.0.1:{live_port}");

let determineCb = null;
const canceled = [];
const ctx = vm.createContext({{
  URL, Set, Promise, Uint8Array, TextEncoder, AbortController, setTimeout, clearTimeout, console, fetch,
  crypto: crypto.webcrypto,
  navigator: {{ userAgent: "Chrome/130" }},
  chrome: {{
    runtime: {{
      lastError: null,
      onInstalled: {{ addListener: () => {{}} }},
      onMessage: {{ addListener: () => {{}} }},
      sendNativeMessage: (h, m, cb) => {{
        if (m && m.action === "get_token") {{
          cb({{ status: "ok", token: {json.dumps(tok)}, proofKey: {json.dumps(proof_key)} }});
        }} else {{
          cb({{ status: "ok" }});
        }}
      }}
    }},
    storage: {{ local: {{ get: (k, cb) => cb({{}}) }}, session: {{ get: (k, cb) => cb({{}}), set: () => {{}} }}, onChanged: {{ addListener: () => {{}} }} }},
    permissions: {{ contains: (p, cb) => cb(false) }},
    cookies: {{ getAll: (q, cb) => cb([]) }},
    contextMenus: {{ removeAll: (cb) => cb && cb(), create: () => {{}}, onClicked: {{ addListener: () => {{}} }} }},
    notifications: {{ create: () => {{}} }},
    tabs: {{ onRemoved: {{ addListener: () => {{}} }}, sendMessage: () => Promise.resolve() }},
    webRequest: {{ onResponseStarted: {{ addListener: () => {{}} }} }},
    downloads: {{
      onDeterminingFilename: {{ addListener: (fn) => {{ determineCb = fn; }} }},
      cancel: (id, cb) => {{ canceled.push(id); if (cb) cb(); }},
      erase: () => {{}}
    }}
  }}
}});
ctx.globalThis = ctx;
vm.runInContext(compatSrc, ctx);
vm.runInContext(bgSrc, ctx);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const fire = (item) => new Promise((r) => determineCb(item, r));

(async () => {{
  // Phase 1: Desktop has file_types="ZIP", exceptions="*.speedtest.net"
  await ctx.fetchAndCacheDesktopRules({{ force: true }});
  await fire({{ id: 10, url: "https://cdn.ok.example/p1.zip", filename: "p1.zip", referrer: "" }});
  await fire({{ id: 11, url: "https://cdn.ok.example/p1.mycustom", filename: "p1.mycustom", referrer: "" }});

  // Mutate live desktop Settings -> file_types="MYCUSTOM R0*", exceptions="*.münchen.de"
  await fetch("http://127.0.0.1:{hook_srv_port}/set", {{
    method: "POST",
    body: JSON.stringify({{ file_types: "MYCUSTOM R0*", exceptions: "*.münchen.de" }})
  }});
  await sleep(300); // > RULES_FRESH_TTL_MS (250 ms) so next download refreshes live!

  await fire({{ id: 20, url: "https://cdn.ok.example/p2.zip", filename: "p2.zip", referrer: "" }});
  await fire({{ id: 21, url: "https://cdn.ok.example/p2.mycustom", filename: "p2.mycustom", referrer: "" }});
  await fire({{ id: 22, url: "https://cdn.ok.example/p2.r03", filename: "p2.r03", referrer: "" }});
  await fire({{ id: 23, url: "https://dl.xn--mnchen-3ya.de/blocked.mycustom", filename: "blocked.mycustom", referrer: "" }});
  await fire({{ id: 24, url: "https://evil.example/münchen.de/allowed.mycustom", filename: "allowed.mycustom", referrer: "" }});

  // Phase 3: Empty file_types="" disables extension auto-interception completely
  await fetch("http://127.0.0.1:{hook_srv_port}/set", {{
    method: "POST",
    body: JSON.stringify({{ file_types: "", exceptions: "" }})
  }});
  await sleep(300);
  await fire({{ id: 30, url: "https://cdn.ok.example/p3.mycustom", filename: "p3.mycustom", referrer: "" }});

  console.log(JSON.stringify({{ canceled }}));
}})();
"""
            proc_on = subprocess.run([node_bin, "-e", online_js], capture_output=True, text=True, timeout=20)
            assert proc_on.returncode == 0, proc_on.stderr
            res_on = json.loads(proc_on.stdout.strip().splitlines()[-1])
            assert res_on["canceled"] == [10, 21, 22, 24], (
                f"Expected [10 (p1.zip), 21 (p2.mycustom), 22 (p2.r03), 24 (path-spoof allowed)], got {res_on}"
            )
        finally:
            hook_srv.shutdown()
            hook_srv.server_close()
    finally:
        srv.stop()


@pytest.mark.local_only
def test_s4_b1_real_browser_live_file_types_sync_chromium(tmp_path):
    """Real Chromium for Testing E2E:
    1. Starts JPDApp with `file_types="ZIP"` and launches real Chromium (--load-extension).
    2. Triggers `phase1.jpdtest` -> NOT intercepted (Chrome downloads directly).
    3. Opens real OptionsDialog, changes `file_types` to `"JPDTEST"`, clicks Save.
    4. In the SAME live Chromium session, triggers `phase2.jpdtest` -> extension fetches fresh `/api/rules`
       and INTERCEPTS `phase2.jpdtest` into JPDApp!
    5. Triggers `phase3.zip` -> since `ZIP` was removed in Settings, extension does NOT intercept it
       (Chrome downloads `phase3.zip` directly; JPD queue does not receive it)."""
    browser_exe = _find_testing_chromium_binary()
    if not browser_exe:
        pytest.skip("Chromium for Testing / Chrome not installed locally")

    get_or_create_ipc_secret()
    payload = b"JPD-S4-B1-REAL-BROWSER-LIVE-SYNC-PAYLOAD-" * 1024

    trigger_state = {"seq": 0, "file": ""}
    served_files: list[str] = []
    state_lock = threading.Lock()

    class _LiveHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()

        def do_GET(self):
            if self.path == "/harness.html":
                html = (
                    "<!doctype html><html><body><div id='st'>ready</div>"
                    "<script>"
                    "let lastSeq = 0;"
                    "async function poll(){"
                    "  try {"
                    "    const r = await fetch('/cmd', {cache:'no-store'});"
                    "    const d = await r.json();"
                    "    if (d.seq > lastSeq && d.file) {"
                    "      lastSeq = d.seq;"
                    "      const a = document.createElement('a');"
                    "      a.href = '/' + d.file;"
                    "      a.download = d.file;"
                    "      document.body.appendChild(a);"
                    "      a.click();"
                    "    }"
                    "  } catch(e) {}"
                    "  setTimeout(poll, 250);"
                    "}"
                    "poll();"
                    "</script></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if self.path == "/cmd":
                with state_lock:
                    body = json.dumps(trigger_state).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/phase"):
                fname = self.path.lstrip("/")
                with state_lock:
                    served_files.append(fname)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(404)
            self.end_headers()

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    dl_srv = _Srv(("127.0.0.1", 0), _LiveHandler)
    dl_port = int(dl_srv.server_address[1])
    threading.Thread(target=dl_srv.serve_forever, daemon=True).start()

    dl_dir = tmp_path / "jpd_downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    chrome_dl_dir = tmp_path / "chrome_downloads"
    chrome_dl_dir.mkdir(parents=True, exist_ok=True)

    orig_ft = settings.get_file_types()
    orig_ex = settings.get_exceptions()
    settings.set_file_types("ZIP")
    settings.set_exceptions("*.speedtest.net")
    settings.set_category_path("Umum", str(dl_dir))
    settings.set_category_path("Berkas Terkompresi", str(dl_dir))

    root = tk.Tk()
    root.withdraw()
    app = JPDApp(root)
    assert not app._ipc_bind_failed and app.server.is_running

    ext_dir = Path(
        ext_packager.build_extension_package(
            str(tmp_path / "ext_s4_b1_live"),
            target="chromium",
            edition="full",
        )
    )
    bg_path = ext_dir / "background.js"
    bg_path.write_text(
        bg_path.read_text(encoding="utf-8").replace(
            "http://127.0.0.1:19900",
            f"http://127.0.0.1:{app._ipc_port}",
        ),
        encoding="utf-8",
    )

    browser_env = os.environ.copy()
    browser_env["JPD_IPC_PORT"] = str(app._ipc_port)
    browser_env["JPD_SKIP_AUTO_LAUNCH"] = "1"
    browser_env.pop("PYTEST_CURRENT_TEST", None)

    def _pump(sec: float = 0.05) -> None:
        end = time.monotonic() + sec
        while time.monotonic() < end:
            try:
                app._drain_main_callbacks()
                root.update_idletasks()
                root.update()
            except tk.TclError:
                break
            time.sleep(0.02)

    def _wait_for(pred, timeout_s: float = 18.0) -> bool:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            _pump(0.04)
            if pred():
                return True
        return bool(pred())

    def _kill_proc(p: subprocess.Popen | None) -> None:
        if p is None:
            return
        if sys.platform == "win32":
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(p.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            except Exception:
                pass
        try:
            p.wait(timeout=4.0)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

    proc = None
    try:
        with tempfile.TemporaryDirectory(prefix="s4_b1_chrome_", ignore_cleanup_errors=True) as profile_dir:
            try:
                # Configure isolated Chrome download folder inside tmp_path so un-intercepted files never touch user Downloads
                default_prof = Path(profile_dir) / "Default"
                default_prof.mkdir(parents=True, exist_ok=True)
                (default_prof / "Preferences").write_text(
                    json.dumps(
                        {
                            "download": {
                                "default_directory": str(chrome_dl_dir),
                                "prompt_for_download": False,
                                "directory_upgrade": True,
                            },
                            "profile": {
                                "default_content_setting_values": {
                                    "automatic_downloads": 1,
                                }
                            },
                            "safebrowsing": {"enabled": False},
                        }
                    ),
                    encoding="utf-8",
                )

                cmd = [
                    browser_exe,
                    "--headless=new",
                    "--disable-gpu",
                    "--no-sandbox",
                    "--disable-background-networking",
                    "--disk-cache-size=1",
                    "--media-cache-size=1",
                    "--no-first-run",
                    "--no-default-browser-check",
                    f"--user-data-dir={profile_dir}",
                    f"--disable-extensions-except={ext_dir}",
                    f"--load-extension={ext_dir}",
                    f"http://127.0.0.1:{dl_port}/harness.html",
                ]
                proc = subprocess.Popen(cmd, env=browser_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

                # Give service worker a moment to initialize and handshake
                _pump(2.0)

                # Phase 1: file_types="ZIP" -> phase1.jpdtest must NOT be intercepted by extension (Chrome downloads it!)
                with state_lock:
                    trigger_state["seq"] = 1
                    trigger_state["file"] = "phase1.jpdtest"
                assert _wait_for(lambda: (chrome_dl_dir / "phase1.jpdtest").is_file(), timeout_s=15.0), (
                    f"Phase 1: Chrome should download phase1.jpdtest directly when file_types='ZIP'; "
                    f"served={served_files}, chrome_files={list(chrome_dl_dir.iterdir())}"
                )
                _pump(0.5)
                assert len(app.queue.list_tasks()) == 0, "Phase 1: JPD must NOT intercept .jpdtest before Settings change"

                # Phase 2: Open real OptionsDialog, change file_types -> "JPDTEST" (removing ZIP!), Save!
                opt_dlg = OptionsDialog(root, settings_manager=settings)
                _pump(0.1)
                opt_dlg.exts_box.set_text("JPDTEST")
                opt_dlg._on_save()
                _pump(0.4)  # > RULES_FRESH_TTL_MS (250 ms)
                assert settings.get_file_types() == "JPDTEST"

                with state_lock:
                    trigger_state["seq"] = 2
                    trigger_state["file"] = "phase2.jpdtest"

                assert _wait_for(
                    lambda: any("phase2.jpdtest" in t.url for t in app.queue.list_tasks()),
                    timeout_s=18.0,
                ), (
                    f"Phase 2: Live extension failed to intercept phase2.jpdtest after Settings Save; "
                    f"served={served_files}, queue={[t.url for t in app.queue.list_tasks()]}, "
                    f"chrome_files={list(chrome_dl_dir.iterdir())}"
                )
                # Close DownloadInfoDialog if opened so Phase 3 is clean
                info_dlg = getattr(app, "_last_download_info_dialog", None)
                if info_dlg is not None:
                    try:
                        if info_dlg.top.winfo_exists():
                            info_dlg._on_cancel()
                    except Exception:
                        pass
                _pump(0.4)

                # Phase 3: Since ZIP was removed from file_types, phase3.zip must NOT be intercepted!
                with state_lock:
                    trigger_state["seq"] = 3
                    trigger_state["file"] = "phase3.zip"

                assert _wait_for(lambda: (chrome_dl_dir / "phase3.zip").is_file(), timeout_s=15.0), (
                    f"Phase 3: Chrome should download phase3.zip directly after ZIP removed from file_types; "
                    f"served={served_files}, chrome_files={list(chrome_dl_dir.iterdir())}"
                )
                _pump(0.5)
                assert not any("phase3.zip" in t.url for t in app.queue.list_tasks()), (
                    "Phase 3: Removed ZIP extension must NOT be intercepted by JPD!"
                )
                assert not (chrome_dl_dir / "phase2.jpdtest").is_file(), (
                    "Phase 2: Intercepted phase2.jpdtest should have been canceled in Chrome!"
                )
            finally:
                _kill_proc(proc)
                proc = None
                time.sleep(0.35)
    finally:
        _kill_proc(proc)
        dl_srv.shutdown()
        dl_srv.server_close()
        try:
            app.quit_app()
        except Exception:
            try:
                root.destroy()
            except Exception:
                pass
        settings.set_file_types(orig_ft)
        settings.set_exceptions(orig_ex)
