from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

import jpd_core.stream_fragment as sf_mod
from jpd_core.stream_fragment import (
    TESTED_YTDLP_VERSIONS,
    YTDLP_FALLBACK_SEQUENTIAL_NOTICE,
    check_ytdlp_patch_compatibility,
    resolve_fragment_concurrency,
    run_fragment_self_test_once,
)
from jpd_gui.settings import (
    LEGACY_MIGRATION_MARKER,
    SettingsManager,
    get_default_app_data_dir,
    migrate_legacy_config_dir,
)
from jpd_scheduler.queue import DownloadQueue, TaskStatus
from scripts.register_extension import _is_owned_legacy_or_stale_entry


def test_l0b_ytdlp_contract_and_loopback_self_test(monkeypatch):
    """Langkah 0b #2 & #3: Non-expiring contract check + synthetic HLS self-test + graceful fallback."""
    assert isinstance(TESTED_YTDLP_VERSIONS, tuple) and "2026.10.21" in TESTED_YTDLP_VERSIONS

    # 1. Real installed yt-dlp passes both static signature check and runtime loopback self-test
    ok_static, msg_static = check_ytdlp_patch_compatibility()
    assert ok_static is True, msg_static

    ok_self, msg_self = run_fragment_self_test_once(force=True)
    assert ok_self is True, msg_self

    # 2. Fake broken FragmentFD class missing `tpe` parameter fails contract cleanly without crash
    class _BrokenFragmentFD:
        def download_and_append_fragments(self, ctx, fragments, info_dict):
            return True

    ok_bad, msg_bad = check_ytdlp_patch_compatibility(fragment_fd_cls=_BrokenFragmentFD)
    assert ok_bad is False and "is_fatal" in msg_bad or "tpe" in msg_bad

    # 3. Runtime self-test failure falls back cleanly to concurrent=1
    try:
        monkeypatch.setattr(sf_mod, "_execute_loopback_fragment_self_test", lambda mod: (False, "simulated .ytdl mismatch"))
        sf_mod.reset_fragment_self_test_cache()
        conc, reason = resolve_fragment_concurrency(desired=4)
        assert conc == 1
        assert reason == "simulated .ytdl mismatch"
        assert YTDLP_FALLBACK_SEQUENTIAL_NOTICE == "yt-dlp contract changed, using safe single-fragment mode"
    finally:
        monkeypatch.undo()
        sf_mod.reset_fragment_self_test_cache()


def test_l0b_atomic_migration_from_legacy_idm_clone_to_localappdata(tmp_path, monkeypatch):
    """Audit D: One-time atomic migration from `~/.idm_clone` to `%LOCALAPPDATA%\\JustPressDownload` without data loss."""
    fake_localappdata = tmp_path / "LocalAppData"
    fake_localappdata.mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(fake_localappdata))

    resolved_default = get_default_app_data_dir()
    assert resolved_default == str(fake_localappdata / "JustPressDownload")

    legacy_dir = tmp_path / ".idm_clone"
    legacy_dir.mkdir()
    legacy_settings = {
        "settings_version": 1,
        "language": "en",
        "max_connections": 24,
        "max_simultaneous_downloads": 2,
        "browser_integration": {
            "chrome": False,
            "edge": True,
            "firefox": True,
            "opera": True,
            "brave": True,
        },
    }
    legacy_tasks = [
        {
            "task_id": "mig-task-001",
            "url": "https://mirror.example.org/ubuntu.iso",
            "output_path": str(tmp_path / "ubuntu.iso"),
            "status": TaskStatus.PAUSED.value,
            "total_bytes": 10485760,
            "bytes_downloaded": 5242880,
        }
    ]
    raw_settings_bytes = json.dumps(legacy_settings, indent=2).encode("utf-8")
    raw_tasks_bytes = json.dumps(legacy_tasks, indent=2).encode("utf-8")
    (legacy_dir / "settings.json").write_bytes(raw_settings_bytes)
    (legacy_dir / "tasks.json").write_bytes(raw_tasks_bytes)

    # First launch: migrates atomically into %LOCALAPPDATA%\JustPressDownload
    sm = SettingsManager(legacy_dir=str(legacy_dir))
    new_dir = fake_localappdata / "JustPressDownload"
    assert sm.config_path == str(new_dir / "settings.json")
    assert sm.legacy_dir_migration_info is not None
    assert sm.legacy_dir_migration_info["migrated"] is True
    assert set(sm.legacy_dir_migration_info["files"]) == {"settings.json", "tasks.json"}
    assert (new_dir / LEGACY_MIGRATION_MARKER).is_file()

    # Exact settings & tasks preserved + new `other_chromium` default backfilled
    assert sm.get_language() == "en"
    assert sm.get_max_connections() == 24
    assert sm.get_max_simultaneous_downloads() == 2
    bi = sm.get_browser_integration()
    assert bi["chrome"] is False and bi["opera"] is True and bi["other_chromium"] is True
    assert (new_dir / "tasks.json").read_bytes() == raw_tasks_bytes

    q = DownloadQueue()
    assert q.load_from_file(sm.get_tasks_filepath()) is True
    restored = q.get_task("mig-task-001")
    assert restored is not None
    assert restored.bytes_downloaded == 5242880

    # Legacy files remain intact on disk (zero destructive deletion)
    assert (legacy_dir / "settings.json").read_bytes() == raw_settings_bytes
    assert (legacy_dir / "tasks.json").read_bytes() == raw_tasks_bytes

    # Second launch after user changes settings in %LOCALAPPDATA%: never overwritten by legacy!
    sm.set_max_connections(32)
    res_second = migrate_legacy_config_dir(str(legacy_dir), str(new_dir))
    assert res_second["migrated"] is False
    sm2 = SettingsManager(legacy_dir=str(legacy_dir))
    assert sm2.get_max_connections() == 32


def test_l0b_tonec_assets_removed_and_dual_edition_extension_contract(tmp_path):
    """Langkah 0b #4, #5 & Dual-Edition Contract:
    - Full Edition (`extension/`): keeps `content.js` floating video button, zero Tonec assets, optional cookies.
    - Store-Safe Edition (`build_store_safe_extension_package`): strips `content.js`, `webRequest`, `<all_urls>`, and streaming sniffer.
    """
    from jpd_core.extension_packager import build_store_safe_extension_package

    ext_dir = os.path.abspath("extension")
    img_dir = os.path.join(ext_dir, "images")
    deleted_tonec = {
        "logoTonec.gif",
        "headTitle.gif",
        "headBkgd.gif",
        "logo16.png",
        "logo16x.png",
        "logo32.png",
        "logo32x.png",
        "logo48.png",
        "logo128.png",
    }
    present_imgs = set(os.listdir(img_dir))
    assert deleted_tonec.isdisjoint(present_imgs), f"Tonec assets still present: {deleted_tonec & present_imgs}"
    assert {"icon16.png", "icon32.png", "icon48.png", "icon128.png"}.issubset(present_imgs)

    assert not os.path.exists(os.path.join(ext_dir, "overlay.css"))
    assert os.path.isfile(os.path.join(ext_dir, "content.js"))
    assert not os.path.exists(os.path.abspath("manifests/com.idmclone.host.json"))
    assert not os.path.exists(os.path.abspath("manifests/com.idmclone.host.moz.json"))

    full_manifest = json.load(open(os.path.join(ext_dir, "manifest.json"), encoding="utf-8"))
    assert full_manifest["optional_permissions"] == ["cookies"]
    assert "content_scripts" in full_manifest

    bg_full = open(os.path.join(ext_dir, "background.js"), encoding="utf-8").read()
    popup_code = open(os.path.join(ext_dir, "popup.js"), encoding="utf-8").read()
    for forbidden in ("logo48.png", "idm_download_page", "com.idmclone.host"):
        assert forbidden not in bg_full, f"Forbidden token {forbidden!r} in background.js"
        assert forbidden not in popup_code, f"Forbidden token {forbidden!r} in popup.js"
    assert "images/icon48.png" in bg_full
    assert ".innerHTML" not in popup_code

    # Verify Store-Safe Edition generated cleanly
    store_dir = build_store_safe_extension_package(str(tmp_path / "extension_store"))
    assert not os.path.exists(os.path.join(store_dir, "content.js"))
    store_manifest = json.load(open(os.path.join(store_dir, "manifest.json"), encoding="utf-8"))
    assert set(store_manifest["permissions"]) == {
        "downloads",
        "contextMenus",
        "nativeMessaging",
        "storage",
        "activeTab",
        "notifications",
    }
    assert store_manifest["host_permissions"] == ["http://127.0.0.1:19900/*"]
    assert store_manifest["optional_permissions"] == ["cookies"]
    assert set(store_manifest["optional_host_permissions"]) == {"http://*/*", "https://*/*"}
    assert "content_scripts" not in store_manifest

    bg_store = open(os.path.join(store_dir, "background.js"), encoding="utf-8").read()
    res_syntax = subprocess.run(["node", "-c", os.path.join(store_dir, "background.js")], capture_output=True, text=True)
    assert res_syntax.returncode == 0, res_syntax.stderr
    for forbidden_store in ("webRequest", "tiktokcdn", "byteoversea", "ibytedtos", ".m3u8", ".mpd", "youtube.com"):
        assert forbidden_store not in bg_store, f"Forbidden store token {forbidden_store!r} in Store-Safe background.js"


def test_l0b_optional_cookie_user_gesture_and_cookieless_download_node_vm():
    """Audit B: Behavioral test of user-gesture `permissions.request()` and cookie-less download continuity."""
    node_script = r"""
    const fs = require('fs');
    const vm = require('vm');
    const assert = require('assert');

    // --- Part 1: Test background.js cookie-less vs granted-cookie + domain exclusion ---
    let dlListener = null;
    let permGranted = false;
    const fetchedPayloads = [];
    const cancelledIds = [];
    let storageState = { jpd_blacklist_domains: ['excluded.example.com'], jpd_blacklist_pages: [] };

    const bgProofKeyHex = '11'.repeat(32);
    const bgSandbox = {
      console, URL, Set, Array, Object, String, Boolean, Number, JSON, parseInt,
      Uint8Array, TextEncoder, Promise,
      crypto: require('crypto').webcrypto,
      navigator: { userAgent: 'Mozilla/5.0 TestBrowser' },
      AbortController: class { abort() {} get signal() { return {}; } },
      setTimeout: (fn) => 1,
      clearTimeout: () => {},
      fetch: async (url, opts) => {
        if (String(url).includes('/api/ping')) {
          const n = new URL(url).searchParams.get('nonce') || '';
          const p = require('crypto').createHmac('sha256', Buffer.from(bgProofKeyHex, 'hex')).update('jpd-pong-v1|' + n).digest('hex');
          return { ok: true, json: async () => ({ status: 'ok', nonce: n, proof: p }) };
        }
        fetchedPayloads.push(JSON.parse(opts.body));
        return { ok: true, json: async () => ({ taskId: 't-1' }) };
      },
      chrome: {
        runtime: {
          lastError: null,
          onInstalled: { addListener: () => {} },
          onMessage: { addListener: () => {} },
          sendNativeMessage: (host, msg, cb) => { if (cb) cb({ status: 'ok', token: 'v1.chrome.1.testmac', proofKey: bgProofKeyHex }); }
        },
        storage: {
          local: { get: (keys, cb) => cb(storageState) },
          onChanged: { addListener: () => {} }
        },
        contextMenus: { create: () => {}, onClicked: { addListener: () => {} } },
        notifications: { create: () => {} },
        permissions: {
          contains: (query, cb) => cb(permGranted)
        },
        cookies: {
          getAll: (q, cb) => cb([{ name: 'session_id', value: 'sec999' }])
        },
        downloads: {
          onDeterminingFilename: { addListener: (fn) => { dlListener = fn; } },
          cancel: (id, cb) => { cancelledIds.push(id); if (cb) cb(); },
          erase: () => {}
        }
      }
    };
    vm.runInNewContext(fs.readFileSync('extension/background.js', 'utf8'), bgSandbox);
    assert(typeof dlListener === 'function', 'onDeterminingFilename listener missing');

    (async () => {
      // Case A: Cookie permission NOT granted -> download MUST still proceed with empty cookie!
      permGranted = false;
      dlListener({ id: 10, url: 'https://portal.example.com/report.pdf', filename: 'report.pdf', referrer: 'https://portal.example.com/' }, () => {});
      await new Promise((r) => setTimeout(r, 40));
      assert.strictEqual(fetchedPayloads.length, 1);
      assert.strictEqual(fetchedPayloads[0].cookie, '');
      assert.strictEqual(cancelledIds.includes(10), true);

      // Case B: Cookie permission GRANTED -> cookies for that origin are attached!
      permGranted = true;
      dlListener({ id: 11, url: 'https://portal.example.com/private.zip', filename: 'private.zip', referrer: 'https://portal.example.com/files' }, () => {});
      await new Promise((r) => setTimeout(r, 40));
      assert.strictEqual(fetchedPayloads.length, 2);
      assert.strictEqual(fetchedPayloads[1].cookie, 'session_id=sec999');

      // Case C: Excluded domain -> NOT intercepted!
      dlListener({ id: 12, url: 'https://excluded.example.com/archive.zip', filename: 'archive.zip', referrer: 'https://excluded.example.com/' }, () => {});
      await new Promise((r) => setTimeout(r, 40));
      assert.strictEqual(fetchedPayloads.length, 2);
      assert.strictEqual(cancelledIds.includes(12), false);

      // --- Part 2: Test popup.js synchronous user-gesture permissions.request + XSS-safe DOM ---
      const elements = {};
      function mkEl(id) {
        const el = {
          id,
          value: '',
          disabled: false,
          checked: true,
          textContent: '',
          style: { display: 'none', transform: '' },
          children: [],
          attrs: {},
          listeners: {},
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
      let popupGranted = false;
      const popupSandbox = {
        console, URL, JSON, String, Boolean, Array, Object,
        localStorage: { getItem: () => null, setItem: () => {} },
        alert: () => {},
        fetch: () => Promise.resolve({ json: () => Promise.resolve({ status: 'ok', language: 'en' }) }),
        document: {
          addEventListener: (ev, fn) => { if (ev === 'DOMContentLoaded') domReadyFn = fn; },
          getElementById: (id) => elements[id] || null,
          createElement: (tag) => mkEl('dyn_' + tag + '_' + Math.random())
        },
        chrome: {
          runtime: { lastError: null, sendMessage: () => {}, sendNativeMessage: () => {} },
          storage: { local: { get: (k, cb) => cb({ jpd_blacklist_domains: ['<img src=x onerror=alert(1)>'], jpd_language: 'en' }), set: (o, cb) => cb && cb() } },
          tabs: { query: (q, cb) => cb([{ id: 1, url: 'https://login.example.org/dashboard?secret=1' }]) },
          permissions: {
            contains: (q, cb) => cb(popupGranted),
            request: (q, cb) => { requestedPerms = q; popupGranted = true; cb(true); },
            remove: (q, cb) => { popupGranted = false; cb(true); }
          }
        }
      };
      vm.runInNewContext(fs.readFileSync('extension/popup.js', 'utf8'), popupSandbox);
      domReadyFn();

      // Verify XSS payload in domain exclusion is stored safely in textContent (never parsed as HTML)
      assert.strictEqual(elements['exclusionItems'].children.length, 1);

      // Click "Include login for this site" -> synchronously requests per-origin cookie permission
      elements['includeLoginBtn'].listeners['click']();
      assert.deepStrictEqual(JSON.parse(JSON.stringify(requestedPerms)), {
        permissions: ['cookies'],
        origins: ['https://login.example.org/*']
      });
      assert.strictEqual(elements['includeLoginBtn'].classList.contains('granted'), true);
    })().catch((err) => { console.error(err); process.exit(1); });
    """
    res = subprocess.run(["node", "-e", node_script], capture_output=True, text=True)
    assert res.returncode == 0, f"Node VM verification failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"


def test_l0b_registry_cleanup_predicate_protects_foreign_keys(tmp_path):
    """Audit D: Registry cleanup helper ONLY targets owned legacy/stale keys, never Tonec IDM or KeepassXC."""
    existing_manifest = tmp_path / "com.justpressdownload.host.json"
    existing_manifest.write_text("{}", encoding="utf-8")

    assert _is_owned_legacy_or_stale_entry(
        "com.idmclone.host",
        r"C:\LegacyWorkspace\idm_clone\manifests\com.idmclone.host.json",
    ) is True
    assert _is_owned_legacy_or_stale_entry(
        "com.justpressdownload.host",
        r"C:\NonExistentMovedInstall\manifests\com.justpressdownload.host.json",
    ) is True

    # Current valid workspace key and all third-party keys MUST return False
    assert _is_owned_legacy_or_stale_entry(
        "com.justpressdownload.host",
        str(existing_manifest),
    ) is False
    assert _is_owned_legacy_or_stale_entry(
        "com.tonec.idm",
        r"C:\Program Files (x86)\Internet Download Manager\IDMMsgHost.json",
    ) is False
    assert _is_owned_legacy_or_stale_entry(
        "org.keepassxc.keepassxc_browser",
        r"C:\Users\Alice\AppData\Local\KeePassXC\org.keepassxc.keepassxc_browser_brave.json",
    ) is False
