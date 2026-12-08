from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import zipfile

import pytest

import jpd_core.extension_packager as ext_packager
from jpd_core.extension_allowlist import (
    get_allowed_chromium_extension_ids,
    get_allowed_firefox_extension_ids,
)


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_s3d_build_all_2x2_extension_packages_and_strict_target_manifests(tmp_path):
    """Verifies single-codebase 2x2 build produces clean Chromium & Firefox Full + Store-Safe packages."""
    built = ext_packager.build_all_extension_packages(str(tmp_path), create_zips=True)
    expected_keys = {
        "extension-chromium",
        "extension-firefox",
        "extension-store-chromium",
        "extension-store-firefox",
    }
    assert set(built.keys()) == expected_keys

    expected_chrome_id = sorted(get_allowed_chromium_extension_ids())[0]
    expected_gecko_id = sorted(get_allowed_firefox_extension_ids())[0]

    for pkg_name, info in built.items():
        pkg_dir = Path(info["dir"])
        zip_path = Path(info["zip"])
        assert pkg_dir.is_dir(), f"Missing output directory for {pkg_name}"
        assert zip_path.is_file(), f"Missing zip archive for {pkg_name}"

        with zipfile.ZipFile(zip_path, "r") as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            assert "compat.js" in names
            assert "background.js" in names
            assert "popup.html" in names
            assert "popup.js" in names
            assert "images/icon48.png" in names

        manifest = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["manifest_version"] == 3
        assert (pkg_dir / "compat.js").is_file()

        # Verify valid JS syntax across every bundled JS file
        for js_file in pkg_dir.glob("*.js"):
            res = subprocess.run(["node", "-c", str(js_file)], capture_output=True, text=True)
            assert res.returncode == 0, f"JS syntax error in {pkg_name}/{js_file.name}: {res.stderr}"

        is_firefox = "firefox" in pkg_name
        is_store = "store" in pkg_name

        if is_firefox:
            assert "key" not in manifest, f"Firefox package {pkg_name} must not carry Chromium 'key'"
            assert "service_worker" not in manifest.get("background", {}), f"Firefox MV3 uses scripts, not service_worker"
            assert manifest["background"]["scripts"] == ["compat.js", "background.js"]
            gecko = manifest["browser_specific_settings"]["gecko"]
            assert gecko["id"] == expected_gecko_id
            assert gecko["strict_min_version"] == "142.0"
            assert gecko["data_collection_permissions"] == {
                "required": ["browsingActivity", "websiteContent"],
                "optional": ["authenticationInfo"],
            }
        else:
            assert manifest["background"] == {"service_worker": "background.js"}
            assert "browser_specific_settings" not in manifest
            if is_store:
                assert "key" not in manifest, "Store-Safe Chromium package must omit dev sideload key"
            else:
                assert "key" in manifest and len(manifest["key"]) > 100
                assert info["derived_chromium_id"] == expected_chrome_id

        if is_store:
            assert not (pkg_dir / "content.js").exists()
            assert "content_scripts" not in manifest
            assert "webRequest" not in manifest["permissions"]
            assert manifest["host_permissions"] == ["http://127.0.0.1:19900/*"]
            assert manifest["optional_permissions"] == ["cookies"]
            assert set(manifest["optional_host_permissions"]) == {"http://*/*", "https://*/*"}
        else:
            assert (pkg_dir / "content.js").is_file()
            assert "content_scripts" in manifest
            assert manifest["content_scripts"][0]["js"] == ["compat.js", "content.js"]
            assert "webRequest" in manifest["permissions"]
            assert manifest["host_permissions"] == ["<all_urls>"]
            assert manifest["optional_permissions"] == ["cookies"]
            assert "optional_host_permissions" not in manifest, "Full edition must not emit redundant optional_host_permissions"


def test_s3d_firefox_promise_api_oncreated_interception_and_strict_notification_schema(tmp_path):
    """Simulates Firefox MV3 runtime (browser.* Promises, NO onDeterminingFilename, strict NotificationOptions)."""
    ff_dir = Path(ext_packager.build_extension_package(str(tmp_path / "ff_full"), target="firefox", edition="full"))

    node_script = r"""
    const fs = require('fs');
    const path = require('path');
    const vm = require('vm');
    const assert = require('assert');
    const crypto = require('crypto');

    const pkgDir = process.argv[1];
    const proofKeyHex = '22'.repeat(32);

    let onCreatedListener = null;
    let onInstalledListener = null;
    const cancelled = [];
    const erased = [];
    const notifications = [];
    const contextMenusCreated = [];
    let removeAllCalled = 0;
    const fetchedDownloads = [];
    let cookiePermGranted = false;

    const browserApi = {
      runtime: {
        lastError: null,
        getBrowserInfo: async () => ({ name: 'Firefox', version: '140.0' }),
        getManifest: () => JSON.parse(fs.readFileSync(path.join(pkgDir, 'manifest.json'), 'utf8')),
        onInstalled: { addListener: (fn) => { onInstalledListener = fn; } },
        onMessage: { addListener: () => {} },
        sendNativeMessage: async (host, msg) => {
          if (msg && msg.action === 'get_token') {
            return { status: 'ok', token: 'v1.firefox.1.ffmac', proofKey: proofKeyHex };
          }
          return { status: 'ok' };
        }
      },
      storage: {
        local: {
          get: async () => ({ jpd_blacklist_domains: ['blocked.ff.test'], jpd_blacklist_pages: [] }),
          set: async () => {}
        },
        onChanged: { addListener: () => {} }
      },
      contextMenus: {
        removeAll: async () => { removeAllCalled++; },
        create: (spec) => { contextMenusCreated.push(spec); },
        onClicked: { addListener: () => {} }
      },
      notifications: {
        create: async (opts) => {
          // Firefox WebExtensions schema validator strictly REJECTS Chrome-only `priority`!
          if ('priority' in opts) {
            throw new TypeError('Type error for parameter options (Unexpected property "priority") for notifications.create.');
          }
          notifications.push(opts);
          return 'notif-1';
        }
      },
      permissions: {
        contains: async () => cookiePermGranted
      },
      cookies: {
        getAll: async () => [{ name: 'ff_sid', value: 'ff_secret_123' }]
      },
      tabs: {
        onRemoved: { addListener: () => {} },
        sendMessage: async () => { throw new Error('Receiving end does not exist'); }
      },
      webRequest: {
        onResponseStarted: { addListener: () => {} }
      },
      downloads: {
        // NOTE: Firefox does NOT implement onDeterminingFilename!
        onCreated: { addListener: (fn) => { onCreatedListener = fn; } },
        cancel: async (id) => { cancelled.push(id); },
        erase: async (q) => { erased.push(q.id); }
      }
    };

    const sandbox = {
      console, URL, Set, Array, Object, String, Boolean, Number, JSON, parseInt, decodeURIComponent,
      Uint8Array, TextEncoder, Promise,
      crypto: crypto.webcrypto,
      navigator: { userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) Gecko/20100101 Firefox/140.0' },
      AbortController: class { abort() {} get signal() { return {}; } },
      setTimeout,
      clearTimeout,
      fetch: async (url, opts) => {
        if (String(url).includes('/api/ping')) {
          const n = new URL(url).searchParams.get('nonce') || '';
          const p = crypto.createHmac('sha256', Buffer.from(proofKeyHex, 'hex')).update('jpd-pong-v1|' + n).digest('hex');
          return { ok: true, json: async () => ({ status: 'ok', nonce: n, proof: p }) };
        }
        fetchedDownloads.push({ headers: opts.headers, body: JSON.parse(opts.body) });
        return { ok: true, json: async () => ({ taskId: 'ff-task-1' }) };
      },
      browser: browserApi
    };
    sandbox.globalThis = sandbox;

    vm.runInNewContext(fs.readFileSync(path.join(pkgDir, 'compat.js'), 'utf8'), sandbox);
    vm.runInNewContext(fs.readFileSync(path.join(pkgDir, 'background.js'), 'utf8'), sandbox);

    (async () => {
      assert.strictEqual(typeof onCreatedListener, 'function', 'Firefox downloads.onCreated listener must be registered');
      assert.strictEqual(typeof onInstalledListener, 'function', 'runtime.onInstalled must be registered');
      onInstalledListener();
      await new Promise((r) => setTimeout(r, 30));
      assert.strictEqual(removeAllCalled, 1, 'contextMenus.removeAll must run before create to avoid duplicate-ID errors');
      assert.strictEqual(contextMenusCreated.length, 1);

      // 1. Standard Firefox download (with filename) + NO cookie permission -> intercepted cookieless
      cookiePermGranted = false;
      onCreatedListener({
        id: 101,
        url: 'https://releases.example.org/ubuntu-24.04.iso',
        filename: 'C:\\Users\\test\\Downloads\\ubuntu-24.04.iso',
        referrer: 'https://releases.example.org/',
        totalBytes: 4096
      });
      await new Promise((r) => setTimeout(r, 80));
      assert.strictEqual(cancelled.includes(101), true, 'Firefox download 101 must be cancelled');
      assert.strictEqual(erased.includes(101), true, 'Firefox download 101 must be erased');
      assert.strictEqual(fetchedDownloads.length, 1);
      assert.strictEqual(fetchedDownloads[0].headers['X-JPD-Token'], 'v1.firefox.1.ffmac');
      assert.strictEqual(fetchedDownloads[0].body.title, 'ubuntu-24.04.iso');
      assert.strictEqual(fetchedDownloads[0].body.cookie, '');
      assert.strictEqual(notifications.length, 1, 'Firefox notification must succeed without schema error');

      // 2. Duplicate onCreated for same id 101 -> ignored (deduplicated)
      onCreatedListener({
        id: 101,
        url: 'https://releases.example.org/ubuntu-24.04.iso',
        filename: 'C:\\Users\\test\\Downloads\\ubuntu-24.04.iso'
      });
      await new Promise((r) => setTimeout(r, 40));
      assert.strictEqual(fetchedDownloads.length, 1, 'Duplicate download id must not dispatch twice');

      // 3. Firefox download with EMPTY item.filename (Always-Ask mode) -> falls back to URL pathname & attaches granted cookie
      cookiePermGranted = true;
      onCreatedListener({
        id: 102,
        url: 'https://files.example.org/get/Quarterly%20Report.pdf?sig=abc',
        filename: '',
        mime: 'application/pdf',
        referrer: 'https://files.example.org/docs',
        totalBytes: 2048
      });
      await new Promise((r) => setTimeout(r, 80));
      assert.strictEqual(cancelled.includes(102), true);
      assert.strictEqual(fetchedDownloads.length, 2);
      assert.strictEqual(fetchedDownloads[1].body.title, 'Quarterly Report.pdf');
      assert.strictEqual(fetchedDownloads[1].body.cookie, 'ff_sid=ff_secret_123');

      // 4. Excluded domain & moz-extension:// URL -> MUST NOT be intercepted
      onCreatedListener({ id: 103, url: 'https://blocked.ff.test/file.zip', filename: 'file.zip' });
      onCreatedListener({ id: 104, url: 'moz-extension://1234/export.zip', filename: 'export.zip' });
      await new Promise((r) => setTimeout(r, 50));
      assert.strictEqual(fetchedDownloads.length, 2);
      assert.strictEqual(cancelled.includes(103), false);
      assert.strictEqual(cancelled.includes(104), false);
    })().catch((e) => { console.error(e); process.exit(1); });
    """

    res = subprocess.run(["node", "-e", node_script, str(ff_dir)], capture_output=True, text=True)
    assert res.returncode == 0, f"Firefox Node VM failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"


def test_s3d_popup_compat_clear_status_states_and_zero_unhandled_tab_rejections(tmp_path):
    """Verifies popup.js + compat.js works on Promise browser.* APIs without unhandled tabs.sendMessage rejections."""
    store_ff_dir = Path(ext_packager.build_extension_package(str(tmp_path / "ff_store"), target="firefox", edition="store"))
    full_cr_dir = Path(ext_packager.build_extension_package(str(tmp_path / "cr_full"), target="chromium", edition="full"))

    node_script = r"""
    const fs = require('fs');
    const path = require('path');
    const vm = require('vm');
    const assert = require('assert');

    process.on('unhandledRejection', (err) => {
      console.error('UNHANDLED REJECTION:', err);
      process.exit(1);
    });

    async function runPopupCase(pkgDir, { nativeResp, pingReject, pingBody, pingFailHmac, loopbackRevoked, isFirefox, extVersion }) {
      const cryptoMod = require('crypto');
      const elements = {};
      function mkEl(id) {
        const el = {
          id, value: '', disabled: false, checked: true, textContent: '',
          style: { display: 'none', transform: '' }, children: [], attrs: {}, listeners: {},
          classList: {
            _s: new Set(),
            add(c) { this._s.add(c); },
            remove(c) { this._s.delete(c); },
            toggle(c, f) { if (f === undefined ? !this._s.has(c) : f) this._s.add(c); else this._s.delete(c); },
            contains(c) { return this._s.has(c); }
          },
          setAttribute(k, v) { this.attrs[k] = v; },
          appendChild(c) { this.children.push(c); return c; },
          replaceChildren() { this.children = []; },
          addEventListener(ev, fn) { this.listeners[ev] = fn; },
          focus() {}
        };
        elements[id] = el;
        return el;
      }
      [
        'status', 'status-text', 'urlInput', 'downloadBtn', 'downloadBtnText',
        'lblUrl', 'hintText', 'lblLanguage', 'langBtnId', 'langBtnEn',
        'siteToggleSection', 'siteDomainLabel', 'siteToggleSwitch',
        'exclusionAccordionHeader', 'exclusionAccordionTitle', 'exclusionCount',
        'accordionArrow', 'exclusionList', 'exclusionEmptyText', 'exclusionItems',
        'includeLoginBtn', 'includeLoginBtnText', 'cookieAuthHint'
      ].forEach(mkEl);

      let domReadyFn = null;
      let requestedPerms = null;
      const notifPayloads = [];
      const manifestObj = JSON.parse(fs.readFileSync(path.join(pkgDir, 'manifest.json'), 'utf8'));
      if (extVersion) manifestObj.version = extVersion;

      const api = {
        runtime: {
          lastError: null,
          getManifest: () => manifestObj,
          sendMessage: async () => ({ status: 'ok' }),
          sendNativeMessage: async () => {
            if (nativeResp instanceof Error) throw nativeResp;
            return nativeResp;
          }
        },
        storage: {
          local: {
            get: async () => ({ jpd_blacklist_domains: ['site.example'], jpd_blacklist_pages: [], jpd_language: 'en' }),
            set: async () => {}
          }
        },
        tabs: {
          query: async () => [{ id: 7, url: 'https://site.example/page' }],
          sendMessage: async () => { throw new Error('Could not establish connection. Receiving end does not exist.'); }
        },
        notifications: {
          create: async (opts) => { notifPayloads.push(opts); }
        },
        permissions: {
          contains: async (q) => {
            if (q && Array.isArray(q.origins) && q.origins.some((o) => o.includes('127.0.0.1'))) {
              return !loopbackRevoked;
            }
            return false;
          },
          request: async (q) => { requestedPerms = q; return true; },
          remove: async () => true
        }
      };

      const sandbox = {
        console, URL, JSON, String, Boolean, Array, Object, Uint8Array, TextEncoder, Promise, parseInt,
        crypto: cryptoMod.webcrypto,
        localStorage: { getItem: () => null, setItem: () => {} },
        alert: () => {},
        fetch: async (url) => {
          if (pingReject) throw new Error('connection refused');
          const u = new URL(url);
          const nonce = u.searchParams.get('nonce') || '';
          const base = Object.assign({ status: 'ok', language: 'en', minExtensionVersion: '1.3.0' }, pingBody || {});
          if (nonce && nativeResp && nativeResp.proofKey && !pingFailHmac) {
            const key = Buffer.from(nativeResp.proofKey, 'hex');
            base.nonce = nonce;
            base.proof = cryptoMod.createHmac('sha256', key).update(`jpd-pong-v1|${nonce}`).digest('hex');
          } else if (pingFailHmac) {
            base.nonce = nonce;
            base.proof = '00'.repeat(32);
          }
          return { ok: true, json: async () => base };
        },
        document: {
          addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domReadyFn = fn; },
          getElementById: (id) => elements[id] || null,
          createElement: (tag) => mkEl('dyn_' + tag + '_' + Math.random())
        }
      };
      if (isFirefox) sandbox.browser = api; else sandbox.chrome = api;
      sandbox.globalThis = sandbox;

      vm.runInNewContext(fs.readFileSync(path.join(pkgDir, 'compat.js'), 'utf8'), sandbox);
      // Verify createNotification NEVER passes Chrome-only `priority` on Chromium OR Firefox
      sandbox.jpdExt.createNotification('Title', 'Body');
      vm.runInNewContext(fs.readFileSync(path.join(pkgDir, 'popup.js'), 'utf8'), sandbox);
      domReadyFn();
      await new Promise((r) => setTimeout(r, 80));

      // Trigger toggle ON -> invokes tabs.sendMessage which rejects; must NOT cause unhandledRejection
      elements['siteToggleSwitch'].checked = true;
      elements['siteToggleSwitch'].listeners['change']();
      await new Promise((r) => setTimeout(r, 30));

      // Trigger Include login click
      elements['includeLoginBtn'].listeners['click']();
      await new Promise((r) => setTimeout(r, 30));

      return {
        statusText: elements['status-text'].textContent,
        online: elements['status'].classList.contains('online'),
        requestedPerms: JSON.parse(JSON.stringify(requestedPerms)),
        notifPayloads
      };
    }

    (async () => {
      const pk = '33'.repeat(32);

      // 1. Connected (verified HMAC + valid token + current version) + verify no `priority` in notifications on Chromium
      const rConn = await runPopupCase(process.argv[2], {
        nativeResp: { status: 'ok', token: 'v1.chrome.1.mac', proofKey: pk },
        pingReject: false,
        isFirefox: false
      });
      assert.strictEqual(rConn.online, true);
      assert(rConn.statusText.includes('Connected'), rConn.statusText);
      assert.strictEqual('priority' in rConn.notifPayloads[0], false, 'notifications.create must omit priority across ALL browsers');
      assert.deepStrictEqual(rConn.requestedPerms, { permissions: ['cookies'] });

      // 2. Token missing ("Reload the extension")
      const rTokMissing = await runPopupCase(process.argv[1], {
        nativeResp: { status: 'ok', token: '', proofKey: '' },
        pingReject: false,
        isFirefox: true
      });
      assert.strictEqual(rTokMissing.online, false);
      assert(rTokMissing.statusText.includes('Reload the extension'), rTokMissing.statusText);
      assert.strictEqual('priority' in rTokMissing.notifPayloads[0], false);
      assert.deepStrictEqual(rTokMissing.requestedPerms, { permissions: ['cookies'], origins: ['https://site.example/*'] });

      // 3a. App not running (host missing / disconnected)
      const rOffline = await runPopupCase(process.argv[1], {
        nativeResp: new Error('Specified native messaging host not found.'),
        pingReject: true,
        isFirefox: true
      });
      assert.strictEqual(rOffline.online, false);
      assert(rOffline.statusText.toLowerCase().includes('host') || rOffline.statusText.toLowerCase().includes('offline'), rOffline.statusText);

      // 3b. App not running while native host ready
      const rHostReady = await runPopupCase(process.argv[2], {
        nativeResp: { status: 'ok', token: 'v1.chrome.1.mac', proofKey: pk },
        pingReject: true,
        isFirefox: false
      });
      assert.strictEqual(rHostReady.online, true);
      assert(rHostReady.statusText.includes('App not running'), rHostReady.statusText);

      // 4. Server unverified (port occupied by another program -> HMAC proof fails)
      const rImpostor = await runPopupCase(process.argv[2], {
        nativeResp: { status: 'ok', token: 'v1.chrome.1.mac', proofKey: pk },
        pingReject: false,
        pingFailHmac: true,
        isFirefox: false
      });
      assert.strictEqual(rImpostor.online, false);
      assert(rImpostor.statusText.includes('Unverified server') || rImpostor.statusText.includes('another program'), rImpostor.statusText);

      // 5. Browser disabled in Settings
      const rDisabled = await runPopupCase(process.argv[1], {
        nativeResp: { status: 'error', code: 'browser_disabled', error: 'Disabled' },
        pingReject: false,
        isFirefox: true
      });
      assert.strictEqual(rDisabled.online, false);
      assert(rDisabled.statusText.toLowerCase().includes('disabled'), rDisabled.statusText);

      // 6. Loopback permission revoked
      const rRevoked = await runPopupCase(process.argv[1], {
        nativeResp: { status: 'ok', token: 'v1.firefox.1.mac', proofKey: pk },
        pingReject: false,
        loopbackRevoked: true,
        isFirefox: true
      });
      assert.strictEqual(rRevoked.online, false);
      assert(rRevoked.statusText.toLowerCase().includes('loopback') || rRevoked.statusText.toLowerCase().includes('127.0.0.1'), rRevoked.statusText);

      // 7. Extension outdated
      const rOutdated = await runPopupCase(process.argv[2], {
        nativeResp: { status: 'ok', token: 'v1.chrome.1.mac', proofKey: pk },
        pingReject: false,
        pingBody: { minExtensionVersion: '1.4.0' },
        extVersion: '1.3.0',
        isFirefox: false
      });
      assert.strictEqual(rOutdated.online, false);
      assert(rOutdated.statusText.toLowerCase().includes('outdated'), rOutdated.statusText);
    })().catch((e) => { console.error(e); process.exit(1); });
    """

    res = subprocess.run(
        ["node", "-e", node_script, str(store_ff_dir), str(full_cr_dir)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"Popup compat test failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"


def test_s3d_extension_install_md_exists_and_keeps_honest_support_matrix():
    """Verifies docs/EXTENSION_INSTALL.md exists and never claims unverified Firefox/Opera as verified."""
    doc_path = REPO_ROOT / "docs" / "EXTENSION_INSTALL.md"
    assert doc_path.is_file(), "docs/EXTENSION_INSTALL.md must exist"
    text = doc_path.read_text(encoding="utf-8")

    for marker in (
        "kajaphghkilckiohejdgmogjkhamomnb",
        "{da5f5b5d-c2c8-4bdb-b553-eaaf87f1608b}",
        "dist/extension-chromium",
        "dist/extension-firefox",
        "dist/extension-store-chromium",
        "dist/extension-store-firefox",
        "Terverifikasi",
        "Belum Terverifikasi",
        "Di Luar Lingkup",
        "about:debugging",
        "Brave",
        "Chrome",
        "Edge",
        "Firefox",
        "Opera",
    ):
        assert marker in text, f"docs/EXTENSION_INSTALL.md missing required marker: {marker}"

    # Ensure unverified browsers (Vivaldi/Arc) are honestly marked unverified while Safari/mobile are out of scope
    for line in text.splitlines():
        low = line.lower()
        if line.strip().startswith("|") and ("vivaldi" in low or "arc" in low):
            assert "belum terverifikasi" in low or "tidak terverifikasi" in low, (
                f"Unverified browser row must stay honestly marked unverified: {line}"
            )
        if line.strip().startswith("|") and ("safari" in low):
            assert "di luar lingkup" in low, f"Safari must be marked out of scope: {line}"


@pytest.mark.local_only
def test_s3d_dist_chromium_loads_in_real_installed_edge_with_fixed_id(tmp_path):
    """Automated load smoke test of built Chromium MV3 package against real installed Microsoft Edge."""
    edge_exe = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    if not os.path.isfile(edge_exe):
        pytest.skip("Microsoft Edge not installed")

    cr_dir = ext_packager.build_extension_package(str(tmp_path / "extension-chromium"), target="chromium", edition="full")
    expected_id = sorted(get_allowed_chromium_extension_ids())[0]

    with tempfile.TemporaryDirectory(prefix="s3d_edge_load_") as profile_dir:
        proc = subprocess.Popen(
            [
                edge_exe,
                "--headless=new",
                "--disable-gpu",
                "--disable-background-networking",
                "--disk-cache-size=1",
                "--media-cache-size=1",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={profile_dir}",
                f"--load-extension={cr_dir}",
                "--enable-logging=stderr",
                "about:blank",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            time.sleep(3.5)
        finally:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            else:
                proc.terminate()
            try:
                _, stderr_text = proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                _, stderr_text = proc.communicate()
            if sys.platform == "win32":
                time.sleep(0.35)

    low_err = (stderr_text or "").lower()
    assert "redundant with the required permissions" not in low_err, f"Manifest warning in Edge:\n{stderr_text}"
    assert "manifest file is missing or unreadable" not in low_err, f"Manifest load error in Edge:\n{stderr_text}"
    assert "failed to load extension" not in low_err, f"Extension load failed in Edge:\n{stderr_text}"
    assert expected_id == "kajaphghkilckiohejdgmogjkhamomnb"


def test_s3d_cold_native_host_650ms_first_click_succeeds_without_false_timeout(tmp_path):
    """Regression: cold PyInstaller host (~355-610ms) must succeed on the VERY FIRST click (no 220ms premature timeout)."""
    cr_dir = Path(ext_packager.build_extension_package(str(tmp_path / "cr_cold"), target="chromium", edition="full"))

    node_script = r"""
    const fs = require('fs');
    const path = require('path');
    const vm = require('vm');
    const assert = require('assert');
    const crypto = require('crypto');

    const pkgDir = process.argv[1];
    const proofKeyHex = '44'.repeat(32);

    let onMsgListener = null;
    const notifications = [];
    const downloaded = [];
    let nativeCalls = 0;

    const sandbox = {
      console, URL, Set, Array, Object, String, Boolean, Number, JSON, parseInt, decodeURIComponent,
      Uint8Array, TextEncoder, Promise,
      crypto: crypto.webcrypto,
      navigator: { userAgent: 'Mozilla/5.0 Chrome/158.0' },
      AbortController: class {
        constructor() { this.signal = { aborted: false }; }
        abort() { this.signal.aborted = true; }
      },
      setTimeout,
      clearTimeout,
      fetch: async (url, opts) => {
        // Simulate realistic 320ms ping / download latency
        await new Promise((r) => setTimeout(r, 320));
        if (opts && opts.signal && opts.signal.aborted) {
          throw new Error('AbortError: fetch timed out prematurely');
        }
        if (String(url).includes('/api/ping')) {
          const n = new URL(url).searchParams.get('nonce') || '';
          const p = crypto.createHmac('sha256', Buffer.from(proofKeyHex, 'hex')).update('jpd-pong-v1|' + n).digest('hex');
          return { ok: true, json: async () => ({ status: 'ok', nonce: n, proof: p }) };
        }
        downloaded.push(JSON.parse(opts.body));
        return { ok: true, json: async () => ({ taskId: 'cold-first-click-1' }) };
      },
      chrome: {
        runtime: {
          lastError: null,
          onInstalled: { addListener: () => {} },
          onMessage: { addListener: (fn) => { onMsgListener = fn; } },
          sendNativeMessage: (host, msg, cb) => {
            nativeCalls++;
            // Simulate measured 650ms cold-start PyInstaller host latency
            setTimeout(() => {
              cb({ status: 'ok', token: 'v1.chrome.1.coldmac', proofKey: proofKeyHex });
            }, 650);
          }
        },
        storage: {
          local: { get: (k, cb) => cb({}), set: (o, cb) => cb && cb() },
          session: { get: (k, cb) => cb({}), set: (o, cb) => cb && cb() },
          onChanged: { addListener: () => {} }
        },
        contextMenus: { removeAll: (cb) => cb && cb(), create: () => {}, onClicked: { addListener: () => {} } },
        notifications: { create: (opts, cb) => { notifications.push(opts); if (cb) cb('n1'); } },
        permissions: { contains: (q, cb) => cb(false) },
        cookies: { getAll: (q, cb) => cb([]) },
        downloads: { onDeterminingFilename: { addListener: () => {} }, cancel: () => {}, erase: () => {} }
      }
    };
    sandbox.globalThis = sandbox;

    vm.runInNewContext(fs.readFileSync(path.join(pkgDir, 'compat.js'), 'utf8'), sandbox);
    vm.runInNewContext(fs.readFileSync(path.join(pkgDir, 'background.js'), 'utf8'), sandbox);

    (async () => {
      assert.strictEqual(typeof onMsgListener, 'function');
      const reply = await new Promise((resolve) => {
        onMsgListener(
          { action: 'download', url: 'https://example.com/archive.zip', title: 'archive.zip', referer: 'https://example.com/' },
          {},
          resolve
        );
      });
      assert.strictEqual(reply.status, 'ok', 'First click must succeed on cold 650ms host, got: ' + JSON.stringify(reply));
      assert.strictEqual(reply.taskId, 'cold-first-click-1');
      assert.strictEqual(downloaded.length, 1);
      assert.strictEqual(
        notifications.some((n) => String(n.message || '').includes('Handshake token Native Messaging gagal')),
        false,
        'Must never flash false handshake failure notification on cold first click'
      );
      assert(nativeCalls <= 1, 'Pre-warm + first click should deduplicate into at most 1 in-flight native host call, got ' + nativeCalls);
    })().catch((e) => { console.error(e); process.exit(1); });
    """

    res = subprocess.run(["node", "-e", node_script, str(cr_dir)], capture_output=True, text=True)
    assert res.returncode == 0, f"Cold first-click test failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"


def _find_testing_chromium_binary() -> str | None:
    # Use Path.home() / AppData / Local directly because conftest isolates os.environ["LOCALAPPDATA"] per test
    pw_root = Path.home() / "AppData" / "Local" / "ms-playwright"
    if not pw_root.is_dir():
        return None
    for cand in sorted(pw_root.glob("chromium-*/chrome-win64/chrome.exe"), reverse=True):
        if cand.is_file():
            return str(cand)
    for cand in sorted(pw_root.glob("chromium-*/chrome-win/chrome.exe"), reverse=True):
        if cand.is_file():
            return str(cand)
    return None


@pytest.mark.local_only
@pytest.mark.parametrize("browser_kind", ["chromium_for_testing", "edge"])
def test_s3d_real_browser_positive_download_flow_chromium_and_edge(tmp_path, browser_kind):
    """S3d-5(c): Real browser (--load-extension) clicks a download link -> extension intercepts via
    downloads.onDeterminingFilename -> real Native Messaging handshake -> HMAC /api/ping -> POST /api/download ->
    real JPDApp opens DownloadInfoDialog -> Start download -> completes with exact SHA-256."""
    import hashlib
    import http.server
    import socketserver
    import threading
    import tkinter as tk

    from jpd_core.browser_ident import get_or_create_ipc_secret
    from jpd_gui.app import JPDApp
    from jpd_gui.settings import settings
    from jpd_scheduler.queue import TaskStatus

    if browser_kind == "chromium_for_testing":
        browser_exe = _find_testing_chromium_binary()
        if not browser_exe:
            pytest.skip("Playwright Chromium (Chromium for Testing) not installed locally")
    else:
        browser_exe = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        if not os.path.isfile(browser_exe):
            pytest.skip("Microsoft Edge not installed locally")

    # Ensure isolated ipc_secret.key exists before spawning browser / Native Messaging host
    get_or_create_ipc_secret()

    payload = (b"JPD-S3D-REAL-BROWSER-E2E-PAYLOAD-" * 2048)[:65536]
    expected_sha = hashlib.sha256(payload).hexdigest()
    fname = f"s3d_{browser_kind}_pkg.zip"

    class _DlHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_HEAD(self):
            if self.path.endswith(".zip"):
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()

        def do_GET(self):
            if self.path.startswith("/trigger.html"):
                html = (
                    f'<!doctype html><html><body>'
                    f'<a id="dl" href="/{fname}" download="{fname}">Download</a>'
                    f'<script>'
                    f'setTimeout(function(){{document.getElementById("dl").click();}}, 1500);'
                    f'setTimeout(function(){{document.getElementById("dl").click();}}, 5000);'
                    f'</script>'
                    f'</body></html>'
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if self.path.endswith(".zip"):
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    spec = rng.split("=", 1)[1].split(",", 1)[0].strip()
                    s_s, e_s = spec.split("-", 1)
                    s_i = int(s_s) if s_s else 0
                    e_i = min(int(e_s) if e_s else len(payload) - 1, len(payload) - 1)
                    part = payload[s_i : e_i + 1]
                    self.send_response(206)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {s_i}-{e_i}/{len(payload)}")
                    self.send_header("Content-Length", str(len(part)))
                    self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                    self.end_headers()
                    self.wfile.write(part)
                    return

                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(404)
            self.end_headers()

    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    dl_srv = _Srv(("127.0.0.1", 0), _DlHandler)
    dl_port = int(dl_srv.server_address[1])
    threading.Thread(target=dl_srv.serve_forever, daemon=True).start()

    dl_dir = tmp_path / f"downloads_{browser_kind}"
    dl_dir.mkdir(parents=True, exist_ok=True)
    settings.set_category_path("Berkas Terkompresi", str(dl_dir))

    root = tk.Tk()
    root.withdraw()
    app = JPDApp(root)
    assert not app._ipc_bind_failed and app.server.is_running

    # Build real Chromium extension package into tmp_path and point loopback URL to isolated app._ipc_port
    ext_dir = Path(
        ext_packager.build_extension_package(
            str(tmp_path / f"ext_{browser_kind}"),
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
    # Ensure host_app.py reads isolated %LOCALAPPDATA%\JustPressDownload instead of pytest temp fallback
    browser_env.pop("PYTEST_CURRENT_TEST", None)

    def _kill_browser_proc(p: subprocess.Popen | None) -> None:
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
        else:
            try:
                p.terminate()
            except Exception:
                pass
        try:
            p.wait(timeout=5.0)
        except Exception:
            try:
                p.kill()
                p.wait(timeout=2.0)
            except Exception:
                pass
        if sys.platform == "win32":
            time.sleep(0.35)

    try:
        with tempfile.TemporaryDirectory(prefix=f"s3d_e2e_{browser_kind}_") as profile_dir:
            cmd = [
                browser_exe,
                "--headless=new",
                "--disable-gpu",
                "--disable-background-networking",
                "--disk-cache-size=1",
                "--media-cache-size=1",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={profile_dir}",
                f"--disable-extensions-except={ext_dir}",
                f"--load-extension={ext_dir}",
            ]
            if browser_kind == "chromium_for_testing":
                # Playwright Chromium lives under %LOCALAPPDATA% where Win32 AppContainer sandbox logs Access Denied (0x5)
                cmd.append("--no-sandbox")
            cmd.append(f"http://127.0.0.1:{dl_port}/trigger.html")
            proc = subprocess.Popen(
                cmd,
                env=browser_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                # Wait for real extension -> real Native Messaging host -> real IPC server -> real DownloadInfoDialog
                deadline = time.monotonic() + 25.0
                info_dlg = None
                while time.monotonic() < deadline:
                    try:
                        root.update_idletasks()
                        root.update()
                    except tk.TclError:
                        break
                    cand = getattr(app, "_last_download_info_dialog", None)
                    if cand is not None:
                        try:
                            if cand.top.winfo_exists():
                                info_dlg = cand
                                break
                        except Exception:
                            pass
                    time.sleep(0.05)

                assert info_dlg is not None, (
                    f"Real {browser_kind} did not trigger DownloadInfoDialog via extension + Native Messaging; "
                    f"tasks={[(t.url, t.status) for t in app.queue.list_tasks()]}"
                )
                assert fname in info_dlg.url_var.get() or fname in info_dlg.save_path_var.get()

                # Stop browser immediately after handoff so a second scheduled trigger never fires
                _kill_browser_proc(proc)
                proc = None

                # Trigger Start download on the real DownloadInfoDialog
                info_dlg._on_start()

                # Wait for real DownloadEngine to complete and verify SHA-256
                done_deadline = time.monotonic() + 20.0
                completed_task = None
                while time.monotonic() < done_deadline:
                    try:
                        root.update_idletasks()
                        root.update()
                    except tk.TclError:
                        break
                    for t in app.queue.list_tasks():
                        if t.status == TaskStatus.COMPLETED:
                            completed_task = t
                            break
                    if completed_task is not None:
                        break
                    time.sleep(0.05)

                assert completed_task is not None, (
                    f"Download started from {browser_kind} DownloadInfoDialog did not complete; "
                    f"tasks={[(t.url, t.status, t.error) for t in app.queue.list_tasks()]}"
                )
                assert os.path.isfile(completed_task.output_path)
                assert hashlib.sha256(Path(completed_task.output_path).read_bytes()).hexdigest() == expected_sha
            finally:
                # ALWAYS terminate full browser process tree BEFORE TemporaryDirectory exits (prevents WinError 32/145)
                _kill_browser_proc(proc)
    finally:
        try:
            root.destroy()
        except Exception:
            pass
        dl_srv.shutdown()
        dl_srv.server_close()


