"""S4 Butir 5 E2E tests: per-browser HKCU Native Messaging registration, safe unregister,
.reg backup, idempotency, conflict confirmation UI ("Use this app"), GDI leak check,
and real browser (Microsoft Edge + Chromium for Testing) register -> works / disable -> rejected E2E.
"""

from __future__ import annotations

import ctypes
import http.server
import json
import os
from pathlib import Path
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from typing import Any

import pytest

from jpd_core import extension_packager as ext_packager
from jpd_core.browser_registry import (
    CHROME_SHARED_KEY,
    CHROMIUM_KEY,
    EDGE_KEY,
    FIREFOX_KEY,
    LEGACY_BRAVE_KEYS,
    LEGACY_VIVALDI_KEY,
    _delete_hkcu_key_if_exists,
    _qualify_subkey,
    _read_hkcu_default,
    _write_hkcu_default,
    delete_hkcu_tree,
    ensure_canonical_manifests,
    get_canonical_paths,
    inspect_browser_registrations,
    is_canonical_manifest_value,
    sync_browser_registrations,
)
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import BrowserConflictConfirmDialog, OptionsDialog
from jpd_gui.settings import SettingsManager, settings

REPO_ROOT = Path(__file__).resolve().parents[1]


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


def _pump(root: tk.Misc, duration: float = 0.06) -> None:
    end = time.perf_counter() + duration
    while time.perf_counter() < end:
        try:
            root.update()
        except tk.TclError:
            break
        time.sleep(0.01)


def _gui_object_counts() -> tuple[int, int]:
    if sys.platform != "win32":
        return 0, 0
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    hproc = kernel32.GetCurrentProcess()
    return int(user32.GetGuiResources(hproc, 0)), int(user32.GetGuiResources(hproc, 1))


def _find_edge_binary() -> str | None:
    for cand in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if os.path.isfile(cand):
            return cand
    return None


def _find_cft_binary() -> str | None:
    ms_pw = Path.home() / "AppData" / "Local" / "ms-playwright"
    if ms_pw.is_dir():
        for exe in sorted(ms_pw.glob("chromium-*/chrome-win*/chrome.exe"), reverse=True):
            if exe.is_file():
                return str(exe)
    return None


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


@pytest.mark.skipif(sys.platform != "win32", reason="Windows HKCU registry test")
def test_s4_b5_hkcu_register_unregister_idempotent_backup_and_foreign_guard(tmp_path):
    """Hermetic HKCU temp-root test proving register, idempotency, shared-key lifecycle,
    .reg backup before every modify/delete, and strict foreign-key protection."""
    install_root = tmp_path / "fake_install"
    install_root.mkdir(parents=True, exist_ok=True)
    backup_dir = tmp_path / "reg_backups"
    reg_prefix = rf"Software\JustPressDownloadTestIsolated\b5_unit_{os.getpid()}_{int(time.time() * 1000)}"

    paths = get_canonical_paths(str(install_root))
    try:
        # 1. Initially nothing is registered
        st0 = inspect_browser_registrations(
            {"chrome": True, "edge": True, "firefox": True, "opera": False, "brave": True, "other_chromium": True},
            install_root=str(install_root),
            registry_root_prefix=reg_prefix,
        )
        assert all(s.status == "not_registered" for s in st0.values())

        # 2. Sync with chrome, edge, firefox, brave, other_chromium ON (opera OFF)
        bi_all = {
            "chrome": True,
            "edge": True,
            "firefox": True,
            "opera": False,
            "brave": True,
            "other_chromium": True,
        }
        res1 = sync_browser_registrations(
            bi_all,
            install_root=str(install_root),
            backup_dir=str(backup_dir),
            registry_root_prefix=reg_prefix,
        )
        assert not res1.errors
        assert set(res1.registered) == {CHROME_SHARED_KEY, CHROMIUM_KEY, EDGE_KEY, FIREFOX_KEY}
        assert res1.backups == []  # Fresh creations had no pre-existing key to back up
        assert os.path.isfile(paths.chromium_manifest)
        assert os.path.isfile(paths.firefox_manifest)

        # Verify actual HKCU values point to canonical manifests
        ex_c, val_c = _read_hkcu_default(_qualify_subkey(CHROME_SHARED_KEY, reg_prefix))
        ex_e, val_e = _read_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix))
        ex_f, val_f = _read_hkcu_default(_qualify_subkey(FIREFOX_KEY, reg_prefix))
        ex_ch, val_ch = _read_hkcu_default(_qualify_subkey(CHROMIUM_KEY, reg_prefix))
        assert ex_c and is_canonical_manifest_value(val_c, paths.chromium_manifest)
        assert ex_e and is_canonical_manifest_value(val_e, paths.chromium_manifest)
        assert ex_ch and is_canonical_manifest_value(val_ch, paths.chromium_manifest)
        assert ex_f and is_canonical_manifest_value(val_f, paths.firefox_manifest)
        assert res1.statuses["chrome"].status == "registered"
        assert res1.statuses["brave"].status == "registered"
        assert res1.statuses["edge"].status == "registered"
        assert res1.statuses["firefox"].status == "registered"
        assert res1.statuses["opera"].status == "not_registered"  # Disabled while sharing Chrome key

        # 3. Idempotency: re-running with identical switches writes ZERO keys and creates ZERO backups
        res2 = sync_browser_registrations(
            bi_all,
            install_root=str(install_root),
            backup_dir=str(backup_dir),
            registry_root_prefix=reg_prefix,
        )
        assert res2.registered == []
        assert res2.unregistered == []
        assert res2.backups == []
        assert set(res2.unchanged) == {CHROME_SHARED_KEY, CHROMIUM_KEY, EDGE_KEY, FIREFOX_KEY}

        # 4. Shared-key lifecycle: uncheck chrome + other_chromium while brave stays ON ->
        #    Chrome shared key MUST stay alive for Brave, while Chromium key is unregistered with .reg backup!
        bi_brave_only = {
            "chrome": False,
            "edge": True,
            "firefox": True,
            "opera": False,
            "brave": True,
            "other_chromium": False,
        }
        res3 = sync_browser_registrations(
            bi_brave_only,
            install_root=str(install_root),
            backup_dir=str(backup_dir),
            registry_root_prefix=reg_prefix,
        )
        assert res3.unregistered == [CHROMIUM_KEY]
        assert len(res3.backups) == 1 and os.path.isfile(res3.backups[0])
        assert _read_hkcu_default(_qualify_subkey(CHROME_SHARED_KEY, reg_prefix))[0] is True
        assert _read_hkcu_default(_qualify_subkey(CHROMIUM_KEY, reg_prefix))[0] is False
        assert res3.statuses["brave"].status == "registered"
        assert res3.statuses["chrome"].status == "not_registered"

        # 5. Uncheck ALL remaining browsers -> unregisters Chrome shared key, Edge, and Firefox with .reg backups!
        bi_none = {k: False for k in bi_all}
        res4 = sync_browser_registrations(
            bi_none,
            install_root=str(install_root),
            backup_dir=str(backup_dir),
            registry_root_prefix=reg_prefix,
        )
        assert set(res4.unregistered) == {CHROME_SHARED_KEY, EDGE_KEY, FIREFOX_KEY}
        assert len(res4.backups) == 3
        for bpath in res4.backups:
            assert bpath.endswith(".reg") and os.path.isfile(bpath) and os.path.getsize(bpath) > 0
        assert _read_hkcu_default(_qualify_subkey(CHROME_SHARED_KEY, reg_prefix))[0] is False
        assert _read_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix))[0] is False
        assert _read_hkcu_default(_qualify_subkey(FIREFOX_KEY, reg_prefix))[0] is False

        # 6. Foreign-key protection: point Edge & Firefox to another project's manifest
        foreign_edge = str(tmp_path / "other_project" / "edge_host.json")
        foreign_ff = str(tmp_path / "other_project" / "ff_host.json")
        _write_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix), foreign_edge)
        _write_hkcu_default(_qualify_subkey(FIREFOX_KEY, reg_prefix), foreign_ff)

        # 6a. Unchecking MUST NEVER delete foreign keys!
        res_uncheck_foreign = sync_browser_registrations(
            bi_none,
            install_root=str(install_root),
            backup_dir=str(backup_dir),
            registry_root_prefix=reg_prefix,
        )
        assert res_uncheck_foreign.unregistered == []
        assert set(res_uncheck_foreign.preserved_foreign.keys()) == {EDGE_KEY, FIREFOX_KEY}
        assert _read_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix))[1] == foreign_edge
        assert _read_hkcu_default(_qualify_subkey(FIREFOX_KEY, reg_prefix))[1] == foreign_ff

        # 6b. Checking WITHOUT explicit confirmation MUST NOT overwrite foreign keys!
        res_check_conflict = sync_browser_registrations(
            {**bi_none, "edge": True, "firefox": True},
            install_root=str(install_root),
            backup_dir=str(backup_dir),
            registry_root_prefix=reg_prefix,
        )
        assert res_check_conflict.registered == []
        assert set(res_check_conflict.conflicts.keys()) == {EDGE_KEY, FIREFOX_KEY}
        assert res_check_conflict.statuses["edge"].status == "conflict"
        assert res_check_conflict.statuses["firefox"].status == "conflict"
        assert _read_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix))[1] == foreign_edge
        assert _read_hkcu_default(_qualify_subkey(FIREFOX_KEY, reg_prefix))[1] == foreign_ff

        # 6c. Explicit "Use this app" confirmation for Edge ONLY -> backs up .reg first, overwrites Edge, keeps Firefox!
        res_takeover = sync_browser_registrations(
            {**bi_none, "edge": True, "firefox": True},
            overwrite_conflicts={"edge"},
            install_root=str(install_root),
            backup_dir=str(backup_dir),
            registry_root_prefix=reg_prefix,
        )
        assert res_takeover.registered == [EDGE_KEY]
        assert len(res_takeover.backups) == 1 and os.path.isfile(res_takeover.backups[0])
        assert is_canonical_manifest_value(_read_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix))[1], paths.chromium_manifest)
        assert _read_hkcu_default(_qualify_subkey(FIREFOX_KEY, reg_prefix))[1] == foreign_ff
        assert res_takeover.statuses["edge"].status == "registered"
        assert res_takeover.statuses["firefox"].status == "conflict"
    finally:
        delete_hkcu_tree(reg_prefix)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows HKCU registry + UI test")
def test_s4_b5_options_dialog_chip_statuses_conflict_confirm_and_gdi_leak(tk_root, tmp_path):
    """Real OptionsDialog UI (EN/ID): chip statuses reflect HKCU, Save syncs HKCU,
    conflict banner + 'Use this app' confirmation dialog works safely, and 20x GDI delta is bounded."""
    reg_prefix = os.environ["JPD_REGISTRY_TEST_ROOT"]
    cfg_path = tmp_path / "b5_ui_settings.json"
    sm = SettingsManager(config_path=str(cfg_path))
    prev_lang = settings.get_language()
    paths = get_canonical_paths()

    try:
        settings.set_language("en")
        sm.set_language("en")

        # 1. Fresh isolated HKCU -> all chips show "Not registered", conflict banner hidden
        dlg = OptionsDialog(tk_root, sm)
        _pump(tk_root, 0.08)
        assert dlg._browser_chips["chrome"]._status_kind == "not_registered"
        assert dlg._browser_chips["chrome"]._status_text == "Not registered"
        assert dlg._breg_conflict_bar_visible is False

        # Save with chrome=True, edge=True, brave=True, firefox=False, opera=False, other_chromium=False
        dlg.cb_chrome_var.set(True)
        dlg.cb_edge_var.set(True)
        dlg.cb_brave_var.set(True)
        dlg.cb_firefox_var.set(False)
        dlg.cb_opera_var.set(False)
        dlg.cb_other_chromium_var.set(False)
        dlg._on_save()
        _pump(tk_root, 0.08)
        assert dlg.last_registry_sync_result is not None
        assert EDGE_KEY in dlg.last_registry_sync_result.registered
        assert CHROME_SHARED_KEY in dlg.last_registry_sync_result.registered

        # 2. Reopen in ID -> chrome/edge/brave show "Terdaftar", firefox/opera/other_chromium show "Belum terdaftar"
        settings.set_language("id")
        sm.set_language("id")
        dlg2 = OptionsDialog(tk_root, sm)
        _pump(tk_root, 0.08)
        assert dlg2._browser_chips["chrome"]._status_kind == "registered"
        assert dlg2._browser_chips["chrome"]._status_text == "Terdaftar"
        assert dlg2._browser_chips["edge"]._status_kind == "registered"
        assert dlg2._browser_chips["brave"]._status_kind == "registered"
        assert dlg2._browser_chips["firefox"]._status_kind == "not_registered"
        assert dlg2._browser_chips["firefox"]._status_text == "Belum terdaftar"
        assert dlg2._browser_chips["opera"]._status_kind == "not_registered"
        dlg2._on_cancel()
        _pump(tk_root, 0.06)

        # 3. Inject foreign conflict into Microsoft\Edge -> reopen EN -> Conflict badge + banner + "Use this app"
        foreign_path = str(tmp_path / "foreign_app" / "host.json")
        _write_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix), foreign_path)

        settings.set_language("en")
        sm.set_language("en")
        dlg3 = OptionsDialog(tk_root, sm)
        _pump(tk_root, 0.08)
        try:
            assert dlg3._browser_chips["edge"]._status_kind == "conflict"
            assert dlg3._browser_chips["edge"]._status_text == "Conflict"
            assert dlg3._breg_conflict_bar_visible is True

            # Click "Use this app" -> Cancel keeps foreign key untouched
            dlg3._on_resolve_browser_conflicts()
            _pump(tk_root, 0.06)
            cdlg = dlg3._active_conflict_dialog
            assert cdlg is not None and cdlg.top.winfo_exists()
            cdlg._on_cancel()
            _pump(tk_root, 0.06)
            assert _read_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix))[1] == foreign_path
            assert dlg3._browser_chips["edge"]._status_kind == "conflict"
            assert dlg3._breg_conflict_bar_visible is True

            # Click "Use this app" -> Confirm backs up .reg, takes over key, refreshes chips, hides banner
            dlg3._on_resolve_browser_conflicts()
            _pump(tk_root, 0.06)
            cdlg2 = dlg3._active_conflict_dialog
            assert cdlg2 is not None and cdlg2.top.winfo_exists()
            cdlg2._on_confirm()
            _pump(tk_root, 0.08)
            assert is_canonical_manifest_value(_read_hkcu_default(_qualify_subkey(EDGE_KEY, reg_prefix))[1], paths.chromium_manifest)
            assert dlg3._browser_chips["edge"]._status_kind == "registered"
            assert dlg3._browser_chips["edge"]._status_text == "Registered"
            assert dlg3._breg_conflict_bar_visible is False
            assert dlg3.last_registry_sync_result is not None
            assert len(dlg3.last_registry_sync_result.backups) >= 1
            assert os.path.isfile(dlg3.last_registry_sync_result.backups[0])
        finally:
            dlg3._on_cancel()
            _pump(tk_root, 0.05)

        # 4. 20-cycle GDI/USER leak check on BrowserConflictConfirmDialog
        sample_conflicts = {
            EDGE_KEY: {
                "registry_key": EDGE_KEY,
                "current_value": foreign_path,
                "expected_manifest": paths.chromium_manifest,
                "browsers": ["edge"],
            }
        }
        # Warmup 2 cycles
        for _ in range(2):
            c = BrowserConflictConfirmDialog(tk_root, conflicts=sample_conflicts)
            _pump(tk_root, 0.03)
            c._on_cancel()
            _pump(tk_root, 0.03)
        gdi0, usr0 = _gui_object_counts()
        for _ in range(20):
            c = BrowserConflictConfirmDialog(tk_root, conflicts=sample_conflicts)
            _pump(tk_root, 0.02)
            c._on_cancel()
            _pump(tk_root, 0.02)
        gdi1, usr1 = _gui_object_counts()
        assert (gdi1 - gdi0) <= 25, f"BrowserConflictConfirmDialog leaked GDI objects: {gdi0} -> {gdi1}"
        assert (usr1 - usr0) <= 25, f"BrowserConflictConfirmDialog leaked USER objects: {usr0} -> {usr1}"
    finally:
        settings.set_language(prev_lang)


@pytest.mark.local_only
@pytest.mark.skipif(sys.platform != "win32", reason="Windows real-browser HKCU Native Messaging E2E")
def test_s4_b5_real_edge_and_cft_register_works_and_disable_rejects_e2e(tmp_path, monkeypatch):
    """Real Microsoft Edge + Chromium for Testing E2E (with strict HKCU backup & restore):
    1) Register via OptionsDialog Save -> extension intercepts real .zip download.
    2) Disable Edge switch (while Chrome stays enabled!) -> Edge HKCU key unregistered (with .reg backup)
       AND Edge rejected at runtime even though Edge falls back to Google\\Chrome.
    3) Disable all Chromium switches -> Google\\Chrome HKCU key unregistered (with .reg backup)
       AND Chromium for Testing can no longer intercept."""
    edge_exe = _find_edge_binary()
    cft_exe = _find_cft_binary()
    if not edge_exe and not cft_exe:
        pytest.skip("Neither Microsoft Edge nor Chromium for Testing is installed on this host")

    # Save exact pre-existing state of ALL real HKCU NativeMessagingHosts keys for strict restore
    all_real_keys = [
        CHROME_SHARED_KEY,
        CHROMIUM_KEY,
        EDGE_KEY,
        FIREFOX_KEY,
        *LEGACY_BRAVE_KEYS,
        LEGACY_VIVALDI_KEY,
    ]
    saved_real_hkcu = {k: _read_hkcu_default(k) for k in all_real_keys}

    # Point settings.config_path to isolated LOCALAPPDATA\JustPressDownload\settings.json so BOTH
    # LocalDownloadServer AND external JustPressDownloadHost.exe read the exact same live settings!
    iso_cfg = Path(os.environ["LOCALAPPDATA"]) / "JustPressDownload" / "settings.json"
    iso_cfg.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "config_path", str(iso_cfg))
    # Clear JPD_REGISTRY_TEST_ROOT ONLY for this real-browser test (strictly restored in finally)
    monkeypatch.delenv("JPD_REGISTRY_TEST_ROOT", raising=False)

    dl_dir = tmp_path / "jpd_downloads"
    dl_dir.mkdir(parents=True, exist_ok=True)
    settings.set_file_types("ZIP")
    settings.set_exceptions("")
    settings.set_category_path("Umum", str(dl_dir))
    settings.set_category_path("Berkas Terkompresi", str(dl_dir))

    # Local download test server serving /go.html -> clicks /test_<tag>.zip
    payload = b"real-browser-b5-zip-" * 512
    cur_file = {"name": "step1.zip"}

    class _DlHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/go.html":
                fn = cur_file["name"]
                html = (
                    "<!doctype html><script>"
                    f"setTimeout(()=>{{const a=document.createElement('a');a.href='/{fn}';a.download='{fn}';"
                    "document.body.appendChild(a);a.click();},1400);"
                    "</script>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if self.path.endswith(".zip"):
                fn = self.path.lstrip("/")
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{fn}"')
                self.send_header("Content-Length", str(len(payload)))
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

    root = tk.Tk()
    root.withdraw()
    app = JPDApp(root)
    assert not app._ipc_bind_failed and app.server.is_running

    ext_dir = Path(
        ext_packager.build_extension_package(
            str(tmp_path / "ext_s4_b5"),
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

    def _pump_app(sec: float = 0.05) -> None:
        end = time.monotonic() + sec
        while time.monotonic() < end:
            try:
                app._drain_main_callbacks()
                root.update_idletasks()
                root.update()
            except tk.TclError:
                break
            time.sleep(0.02)

    def _run_browser_download(exe: str, tag: str, expect_intercepted: bool) -> None:
        cur_file["name"] = f"{tag}.zip"
        b_dl_dir = tmp_path / f"bdl_{tag}"
        b_dl_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["JPD_IPC_PORT"] = str(app._ipc_port)
        env["JPD_SKIP_AUTO_LAUNCH"] = "1"
        env.pop("PYTEST_CURRENT_TEST", None)
        proc = None
        with tempfile.TemporaryDirectory(prefix=f"s4_b5_{tag}_", ignore_cleanup_errors=True) as prof_dir:
            default_prof = Path(prof_dir) / "Default"
            default_prof.mkdir(parents=True, exist_ok=True)
            (default_prof / "Preferences").write_text(
                json.dumps(
                    {
                        "download": {
                            "default_directory": str(b_dl_dir),
                            "prompt_for_download": False,
                            "directory_upgrade": True,
                        },
                        "profile": {"default_content_setting_values": {"automatic_downloads": 1}},
                        "safebrowsing": {"enabled": False},
                    }
                ),
                encoding="utf-8",
            )
            cmd = [
                exe,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--no-first-run",
                "--no-default-browser-check",
                f"--user-data-dir={prof_dir}",
                f"--disable-extensions-except={ext_dir}",
                f"--load-extension={ext_dir}",
                f"http://127.0.0.1:{dl_port}/go.html",
            ]
            try:
                proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                deadline = time.monotonic() + 16.0
                if expect_intercepted:
                    while time.monotonic() < deadline:
                        _pump_app(0.06)
                        if any(f"{tag}.zip" in t.url for t in app.queue.list_tasks()):
                            break
                    assert any(f"{tag}.zip" in t.url for t in app.queue.list_tasks()), (
                        f"[{tag}] Expected JPD to intercept {tag}.zip; queue={[t.url for t in app.queue.list_tasks()]}, "
                        f"browser_files={list(b_dl_dir.iterdir())}"
                    )
                else:
                    while time.monotonic() < deadline:
                        _pump_app(0.06)
                        if (b_dl_dir / f"{tag}.zip").is_file():
                            break
                    _pump_app(0.4)
                    assert not any(f"{tag}.zip" in t.url for t in app.queue.list_tasks()), (
                        f"[{tag}] Disabled browser must NOT intercept {tag}.zip!"
                    )
                    assert (b_dl_dir / f"{tag}.zip").is_file(), (
                        f"[{tag}] Expected browser to download {tag}.zip directly when disabled"
                    )
            finally:
                _kill_proc(proc)
                # Close any DownloadInfoDialog opened during interception
                info_dlg = getattr(app, "_last_download_info_dialog", None)
                if info_dlg is not None:
                    try:
                        if info_dlg.top.winfo_exists():
                            info_dlg._on_cancel()
                    except Exception:
                        pass
                _pump_app(0.25)

    try:
        # Start from clean slate on real HKCU
        for k in all_real_keys:
            _delete_hkcu_key_if_exists(k)

        # Phase 1: Enable Chrome + Edge in real OptionsDialog & Save -> registers HKCU keys
        opt1 = OptionsDialog(root, settings_manager=settings)
        _pump_app(0.08)
        opt1.cb_chrome_var.set(True)
        opt1.cb_edge_var.set(True)
        opt1.cb_firefox_var.set(False)
        opt1.cb_opera_var.set(False)
        opt1.cb_brave_var.set(False)
        opt1.cb_other_chromium_var.set(False)
        opt1._on_save()
        _pump_app(0.1)

        paths = get_canonical_paths()
        assert is_canonical_manifest_value(_read_hkcu_default(EDGE_KEY)[1], paths.chromium_manifest)
        assert is_canonical_manifest_value(_read_hkcu_default(CHROME_SHARED_KEY)[1], paths.chromium_manifest)

        if edge_exe:
            _run_browser_download(edge_exe, "edge_enabled", expect_intercepted=True)

        if cft_exe:
            _run_browser_download(cft_exe, "cft_enabled", expect_intercepted=True)

        # Phase 2: Disable Edge ONLY (Chrome stays enabled!) -> Edge HKCU key removed (with .reg backup)
        # AND real Edge is REJECTED by host/server even though Google\Chrome key stays present!
        if edge_exe:
            opt2 = OptionsDialog(root, settings_manager=settings)
            _pump_app(0.08)
            opt2.cb_edge_var.set(False)
            opt2.cb_chrome_var.set(True)
            opt2._on_save()
            _pump_app(0.1)
            assert _read_hkcu_default(EDGE_KEY)[0] is False
            assert _read_hkcu_default(CHROME_SHARED_KEY)[0] is True
            assert opt2.last_registry_sync_result is not None
            assert len(opt2.last_registry_sync_result.backups) >= 1
            _run_browser_download(edge_exe, "edge_disabled", expect_intercepted=False)

        # Phase 3: Disable Chrome too -> Google\Chrome HKCU key removed (with .reg backup)
        # AND Chromium for Testing can no longer intercept!
        if cft_exe:
            opt3 = OptionsDialog(root, settings_manager=settings)
            _pump_app(0.08)
            opt3.cb_chrome_var.set(False)
            opt3.cb_edge_var.set(False)
            opt3.cb_brave_var.set(False)
            opt3.cb_opera_var.set(False)
            opt3.cb_other_chromium_var.set(False)
            opt3._on_save()
            _pump_app(0.1)
            assert _read_hkcu_default(CHROME_SHARED_KEY)[0] is False
            assert opt3.last_registry_sync_result is not None
            assert len(opt3.last_registry_sync_result.backups) >= 1
            _run_browser_download(cft_exe, "cft_disabled", expect_intercepted=False)
    finally:
        # Strict restore of EVERY real HKCU key to exact pre-test state
        for k, (existed, val) in saved_real_hkcu.items():
            if existed:
                _write_hkcu_default(k, val or "")
            else:
                _delete_hkcu_key_if_exists(k)
        dl_srv.shutdown()
        dl_srv.server_close()
        try:
            app.quit_app()
        except Exception:
            try:
                root.destroy()
            except Exception:
                pass
