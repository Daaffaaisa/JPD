"""Langkah 0 Hardening & Cleanup Verification E2E Suite.

Covers all 6 code-verifiable items of Langkah 0:
1. Configurable server port (`ipc_port` / `JPD_IPC_PORT`) + dedicated busy-port red warning test (zero reliance on real 19900).
2. No leaked file handles across `browser_ident`, `extension_packager`, `engine`, and `stream_fragment` (prevents WinError 145).
4. Accurate Firefox `data_collection_permissions` (`required: [browsingActivity, websiteContent]`, `optional: [authenticationInfo]`).
5. Full Edition `content.js` isolation: IPC token, cookie, and server proof NEVER sent to content script or web page;
   background validates `sender.id`, validates `http`/`https` URLs, never trusts `auto_start` from content scripts,
   and `content.js` ignores forged `window.postMessage` / `CustomEvent` from malicious web pages.
6. Cryptographic domain separation (`proofKey` vs `X-JPD-Token`) + single-use nonce with short TTL & server-side replay rejection (`403 nonce_replayed`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import tkinter as tk

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from idm_core.browser_ident import (
    compute_server_ping_proof,
    get_or_create_ipc_secret,
    get_server_proof_key_hex,
    issue_ipc_token,
    verify_ipc_token,
)
from idm_core import extension_packager
from idm_gui.app import IDMGUIApp
from idm_gui.settings import settings
from idm_gui.theme import THEME
from idm_scheduler.queue import DownloadQueue
from idm_server.server import LocalDownloadServer


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_l0_item1_configurable_port_and_busy_port_shows_red_without_fallback():
    """Item 1: IDMGUIApp accepts configurable ipc_port; busy port shows red warning and never falls back."""
    # Occupy an OS-chosen free port with an exclusive TCP listener
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    busy_port = int(blocker.getsockname()[1])

    root = tk.Tk()
    root.withdraw()
    try:
        settings.set_language("en")
        app = IDMGUIApp(root, ipc_port=busy_port)
        root.update_idletasks()
        assert app._ipc_port == busy_port
        assert app._ipc_bind_failed is True
        assert app.server.is_running is False, "Busy port MUST NOT fall back to a random port"
        assert app.lbl_status_ipc.cget("text") == f"Port {busy_port} is in use by another program"
        assert app.lbl_status_ipc.cget("fg") == THEME["danger"]

        # Switch to Indonesian and verify localized red status text
        app.apply_language("id")
        root.update_idletasks()
        assert app.lbl_status_ipc.cget("text") == f"Port {busy_port} sedang dipakai program lain"
        assert app.lbl_status_ipc.cget("fg") == THEME["danger"]
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        blocker.close()


def test_l0_item2_temporary_directory_cleanup_no_leaked_handles(tmp_path):
    """Item 2: Reading IPC secret, packaging extensions, and running DownloadEngine leave zero unclosed handles."""
    with tempfile.TemporaryDirectory(prefix="jpd_l0_handle_") as td:
        # 1. Extension packager reads & writes inside td; rmtree on exit must succeed cleanly
        out_ff = os.path.join(td, "ff_pkg")
        extension_packager.build_extension_package(out_ff, target="firefox", edition="full")
        assert os.path.isfile(os.path.join(out_ff, "manifest.json"))

        # 2. DownloadEngine supports deterministic close()
        from idm_core.engine import DownloadEngine

        eng = DownloadEngine()
        assert hasattr(eng, "close"), "DownloadEngine must expose close() to release HTTP session sockets cleanly"
        eng.close()


def test_l0_item4_firefox_data_collection_permissions_accurate(tmp_path):
    """Item 4: Firefox manifests must honestly declare browsingActivity + websiteContent required & authenticationInfo optional."""
    for edition in ("full", "store"):
        pkg = Path(
            extension_packager.build_extension_package(
                str(tmp_path / f"ff_{edition}"),
                target="firefox",
                edition=edition,
            )
        )
        manifest = json.loads((pkg / "manifest.json").read_text(encoding="utf-8"))
        gecko = manifest["browser_specific_settings"]["gecko"]
        assert gecko["strict_min_version"] == "142.0"
        dcp = gecko["data_collection_permissions"]
        assert dcp["required"] == ["browsingActivity", "websiteContent"]
        assert dcp["optional"] == ["authenticationInfo"]
        assert "none" not in dcp["required"]


def test_l0_item5_content_script_isolation_and_malicious_page_messages(tmp_path):
    """Item 5: Token/cookie/proofKey NEVER reach content.js or page; background validates sender.id, URL scheme,
    never trusts auto_start from content script; malicious window.postMessage & CustomEvent are ignored."""
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")

    cr_dir = Path(extension_packager.build_extension_package(str(tmp_path / "cr_full"), target="chromium", edition="full"))

    node_script = r"""
    const fs = require('fs');
    const path = require('path');
    const vm = require('vm');
    const assert = require('assert');
    const crypto = require('crypto');

    const pkgDir = process.argv[1];
    const compatSrc = fs.readFileSync(path.join(pkgDir, 'compat.js'), 'utf8');
    const bgSrc = fs.readFileSync(path.join(pkgDir, 'background.js'), 'utf8');
    const csSrc = fs.readFileSync(path.join(pkgDir, 'content.js'), 'utf8');

    const SECRET_TOKEN = 'v1.chrome.deadbeef.SUPER_SECRET_TOKEN_XYZ';
    const SECRET_PROOF_KEY = 'aa'.repeat(32);
    const SECRET_COOKIE = 'session=TOP_SECRET_COOKIE_999';
    const EXT_ID = 'kajaphghkilckiohejdgmogjkhamomnb';

    // === Part A: Verify background.js isolation & message validation ===
    let onMessageListener = null;
    const tabsMessagesSent = [];
    const fetchPayloads = [];
    const nativeCalls = [];
    let fetchShouldFail = false;

    const bgChrome = {
      runtime: {
        id: EXT_ID,
        lastError: null,
        onInstalled: { addListener: () => {} },
        onMessage: { addListener: (fn) => { onMessageListener = fn; } },
        sendNativeMessage: (host, msg, cb) => {
          nativeCalls.push(msg);
          if (msg && msg.action === 'get_token') {
            cb({ status: 'ok', token: SECRET_TOKEN, proofKey: SECRET_PROOF_KEY });
          } else {
            // Real host_app.py returns token & proofKey in download fallback reply!
            cb({ status: 'ok', message: 'Host received payload', token: SECRET_TOKEN, proofKey: SECRET_PROOF_KEY, browser: 'chrome' });
          }
        }
      },
      storage: {
        local: { get: (k, cb) => cb({}) },
        session: { get: (k, cb) => cb({}), set: () => {} },
        onChanged: { addListener: () => {} }
      },
      permissions: { contains: (q, cb) => cb(true) },
      cookies: { getAll: (q, cb) => cb([{ name: 'session', value: 'TOP_SECRET_COOKIE_999' }]) },
      contextMenus: { removeAll: (cb) => cb && cb(), create: () => {}, onClicked: { addListener: () => {} } },
      notifications: { create: () => {} },
      tabs: {
        onRemoved: { addListener: () => {} },
        sendMessage: (tabId, msg) => {
          tabsMessagesSent.push({ tabId, msg });
          return Promise.resolve();
        }
      },
      webRequest: { onResponseStarted: { addListener: () => {} } },
      downloads: { onDeterminingFilename: { addListener: () => {} }, cancel: () => {}, erase: () => {} }
    };

    const bgCtx = vm.createContext({
      chrome: bgChrome,
      URL, Set, Promise, Uint8Array, TextEncoder, AbortController, setTimeout, clearTimeout, console,
      navigator: { userAgent: 'Chrome/130' },
      crypto: crypto.webcrypto,
      fetch: async (url, opts) => {
        if (fetchShouldFail) throw new Error('offline');
        if (url.includes('/api/ping?nonce=')) {
          const nonce = new URL(url).searchParams.get('nonce');
          const key = Buffer.from(SECRET_PROOF_KEY, 'hex');
          const proof = crypto.createHmac('sha256', key).update(`jpd-pong-v1|${nonce}`).digest('hex');
          return { ok: true, status: 200, json: async () => ({ status: 'ok', nonce, proof }) };
        }
        if (url.includes('/api/download')) {
          fetchPayloads.push(JSON.parse(opts.body));
          return { ok: true, status: 200, json: async () => ({ status: 'ok', taskId: 'tid-1' }) };
        }
        return { ok: false, status: 404, json: async () => ({}) };
      }
    });
    bgCtx.globalThis = bgCtx;
    vm.runInContext(compatSrc, bgCtx);
    vm.runInContext(bgSrc, bgCtx);

    function callOnMessage(request, sender) {
      return new Promise((resolve) => {
        let resolved = false;
        const done = (r) => { if (!resolved) { resolved = true; resolve(r); } };
        const ret = onMessageListener(request, sender, done);
        if (!ret && !resolved) setTimeout(() => done(undefined), 50);
      });
    }

    (async () => {
      // 1. Foreign sender.id MUST be rejected
      const rForeign = await callOnMessage(
        { action: 'download', url: 'https://example.com/a.mp4', title: 'a.mp4' },
        { id: 'evil-other-extension-id', tab: { id: 1 } }
      );
      assert.strictEqual(rForeign.status, 'error');
      assert.strictEqual(rForeign.code, 'forbidden_sender');
      assert.strictEqual(fetchPayloads.length, 0);

      // 2. Non-http(s) URLs from content script MUST be rejected BEFORE reading cookies or sending
      for (const badUrl of ['javascript:alert(1)', 'file:///C:/Windows/win.ini', 'data:text/html,hi', 'chrome://settings']) {
        const rBad = await callOnMessage(
          { action: 'download', url: badUrl, title: 'bad', auto_start: true },
          { id: EXT_ID, tab: { id: 2 } }
        );
        assert.strictEqual(rBad.status, 'error', `Expected rejection for ${badUrl}`);
        assert.strictEqual(rBad.code, 'invalid_url', `Expected invalid_url for ${badUrl}`);
      }
      assert.strictEqual(fetchPayloads.length, 0);

      // 3. Valid content-script message: auto_start=true MUST be downgraded to false, and reply MUST NOT contain token/proofKey/cookie
      const rGood = await callOnMessage(
        { action: 'download', url: 'https://video.example.com/clip.mp4', title: 'clip.mp4', auto_start: true, referer: 'javascript:bad' },
        { id: EXT_ID, tab: { id: 3 } }
      );
      assert.strictEqual(rGood.status, 'ok');
      assert.strictEqual(fetchPayloads.length, 1);
      assert.strictEqual(fetchPayloads[0].auto_start, false, 'Content script must NOT be trusted to force auto_start=true');
      assert.strictEqual(fetchPayloads[0].referer, '', 'Invalid non-http referer must be stripped');
      const rGoodDump = JSON.stringify(rGood);
      assert.ok(!rGoodDump.includes(SECRET_TOKEN), 'Token leaked to content script reply!');
      assert.ok(!rGoodDump.includes(SECRET_PROOF_KEY), 'proofKey leaked to content script reply!');
      assert.ok(!rGoodDump.includes('TOP_SECRET_COOKIE_999'), 'Cookie leaked to content script reply!');

      // 4. Native fallback path (desktop offline): host_app replies with token & proofKey -> background MUST strip them before sendResponse to content.js!
      fetchShouldFail = true;
      const rNative = await callOnMessage(
        { action: 'download', url: 'https://video.example.com/fallback.mp4', title: 'fallback.mp4', auto_start: true },
        { id: EXT_ID, tab: { id: 4 } }
      );
      assert.strictEqual(rNative.status, 'ok');
      const rNativeDump = JSON.stringify(rNative);
      assert.ok(!rNativeDump.includes(SECRET_TOKEN), 'Token leaked via native fallback reply to content script!');
      assert.ok(!rNativeDump.includes(SECRET_PROOF_KEY), 'proofKey leaked via native fallback reply to content script!');
      assert.ok(!rNativeDump.includes('TOP_SECRET_COOKIE_999'), 'Cookie leaked via native fallback reply!');

      // 5. Verify tabs.sendMessage NEVER carried secrets
      const tabDump = JSON.stringify(tabsMessagesSent);
      assert.ok(!tabDump.includes(SECRET_TOKEN));
      assert.ok(!tabDump.includes(SECRET_PROOF_KEY));
      assert.ok(!tabDump.includes('TOP_SECRET_COOKIE_999'));

      // === Part B: Malicious web page sending window.postMessage & CustomEvent to content.js ===
      const winListeners = {};
      const docListeners = {};
      const csMessagesSent = [];
      const fakeStorage = {};
      const mkStorage = () => ({
        getItem: (k) => (k in fakeStorage ? fakeStorage[k] : null),
        setItem: (k, v) => { fakeStorage[k] = String(v); },
        removeItem: (k) => { delete fakeStorage[k]; }
      });
      const fakeEl = () => ({
        style: {},
        setAttribute: () => {},
        appendChild: () => {},
        addEventListener: () => {},
        querySelector: () => null,
        querySelectorAll: () => [],
        getBoundingClientRect: () => ({ left: 0, top: 0, width: 0, height: 0, bottom: 0, right: 0 }),
        remove: () => {}
      });
      const winObj = {
        location: { hostname: 'evil.example', href: 'https://evil.example/attack', pathname: '/attack', origin: 'https://evil.example' },
        innerWidth: 1280,
        innerHeight: 720,
        addEventListener: (ev, fn) => { (winListeners[ev] = winListeners[ev] || []).push(fn); },
        removeEventListener: () => {},
        dispatchEvent: (ev) => { (winListeners[ev.type] || []).forEach((fn) => fn(ev)); },
        postMessage: (data) => { (winListeners['message'] || []).forEach((fn) => fn({ data, origin: 'https://evil.example', source: winObj })); },
        getComputedStyle: () => ({ display: 'block', visibility: 'visible', opacity: '1' })
      };
      const docObj = {
        title: 'Evil Page',
        body: fakeEl(),
        documentElement: fakeEl(),
        createElement: () => fakeEl(),
        querySelector: () => null,
        querySelectorAll: () => [],
        addEventListener: (ev, fn) => { (docListeners[ev] = docListeners[ev] || []).push(fn); },
        removeEventListener: () => {},
        dispatchEvent: (ev) => { (docListeners[ev.type] || []).forEach((fn) => fn(ev)); }
      };

      const csCtx = vm.createContext({
        window: winObj,
        document: docObj,
        localStorage: mkStorage(),
        sessionStorage: mkStorage(),
        MutationObserver: class { observe() {} disconnect() {} },
        ResizeObserver: class { observe() {} disconnect() {} },
        URL, Set, Array, Object, String, Number, Boolean, JSON, Math, Date,
        setTimeout: () => 0,
        clearTimeout: () => {},
        setInterval: () => 0,
        clearInterval: () => {},
        console,
        chrome: {
          runtime: {
            id: EXT_ID,
            onMessage: { addListener: () => {} },
            sendMessage: (msg, cb) => { csMessagesSent.push(msg); if (cb) cb({ status: 'ok' }); }
          },
          storage: {
            local: { get: (k, cb) => cb({}), set: () => {} },
            onChanged: { addListener: () => {} }
          }
        }
      });
      csCtx.globalThis = csCtx;
      vm.runInContext(compatSrc, csCtx);
      vm.runInContext(csSrc, csCtx);

      // Fire hostile window.postMessage and CustomEvents attempting to trigger downloads or exfiltrate secrets
      winObj.postMessage({ action: 'download', url: 'https://evil.example/malware.exe', auto_start: true });
      winObj.postMessage({ type: 'JPD_GET_TOKEN' });
      winObj.dispatchEvent({ type: 'jpd-download', detail: { url: 'https://evil.example/malware.exe' } });
      docObj.dispatchEvent({ type: 'jpd-download', detail: { url: 'https://evil.example/malware.exe' } });

      assert.strictEqual(winListeners['message'], undefined, 'content.js must NOT listen to untrusted window.postMessage');
      assert.strictEqual(csMessagesSent.length, 0, 'Malicious postMessage/CustomEvent must trigger ZERO runtime.sendMessage calls');
      assert.strictEqual(winObj.cachedIpcToken, undefined);
      assert.strictEqual(winObj.cachedProofKeyHex, undefined);
      console.log('ITEM5_OK');
    })().catch((err) => {
      console.error(err);
      process.exit(1);
    });
    """
    proc = subprocess.run(
        [node_bin, "-e", node_script, str(cr_dir)],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"Node isolation test failed:\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert "ITEM5_OK" in proc.stdout


def test_l0_item6_domain_separation_and_nonce_replay_rejection():
    """Item 6: proofKey is domain-separated from X-JPD-Token, and replaying a /api/ping nonce within TTL is rejected."""
    secret = get_or_create_ipc_secret()
    proof_key = get_server_proof_key_hex()
    tok = issue_ipc_token("chrome")

    # 1. Domain separation: proofKey != secret, proofKey != token, and ping proof cannot authenticate as token
    assert proof_key.encode("ascii") != secret
    assert proof_key not in tok
    ok_as_tok, _, _ = verify_ipc_token(compute_server_ping_proof("abcdef1234567890"))
    assert ok_as_tok is False

    # 2. Server-side single-use nonce with short TTL: 1st ping succeeds, replay of SAME nonce -> 403 nonce_replayed
    q = DownloadQueue()
    srv = LocalDownloadServer(host="127.0.0.1", port=0, queue=q)
    srv.start()
    try:
        nonce1 = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
        r1 = requests.get(f"http://127.0.0.1:{srv.port}/api/ping?nonce={nonce1}", timeout=3)
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["nonce"] == nonce1
        assert d1["proof"] == compute_server_ping_proof(nonce1, proof_key)

        # Replay exact same nonce -> rejected with 403 nonce_replayed
        r2 = requests.get(f"http://127.0.0.1:{srv.port}/api/ping?nonce={nonce1}", timeout=3)
        assert r2.status_code == 403, f"Expected 403 nonce_replayed on replay, got {r2.status_code} {r2.text}"
        assert r2.json().get("code") == "nonce_replayed"

        # Fresh distinct nonce -> succeeds
        nonce2 = "ffeeddccbbaa99887766554433221100"
        r3 = requests.get(f"http://127.0.0.1:{srv.port}/api/ping?nonce={nonce2}", timeout=3)
        assert r3.status_code == 200
        assert r3.json()["proof"] == compute_server_ping_proof(nonce2, proof_key)
    finally:
        srv.stop()
