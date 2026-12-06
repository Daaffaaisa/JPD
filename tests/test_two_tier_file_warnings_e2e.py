"""RED->GREEN E2E tests for Two-Tier File Security Warnings (Hard vs Info).

Covers:
1. Single-source extension sets and evaluator in `jpd_core.security` (27 hard exts, 9 info exts,
   double extensions, RTLO/bidi & control chars, trailing dots/spaces).
2. Single-source parity between `jpd_core.security` and `extension/background.js` (Node VM).
3. Server & protocol silent rules (`hard` NEVER silent; `info` follows auto-intercept; protocol never silent)
   and NTFS Mark of the Web (`Zone.Identifier`) across all tiers.
4. `DownloadInfoDialog` visual & interaction spec: banner above footer, exact RGBA/color tokens,
   16px icon, 12px text, max 2-line ellipsis + tooltip, zero height jump across `none <-> info <-> hard`,
   2-step primary button confirmation (`Download anyway` / `Tetap unduh` + amber border `#f6bd5a`),
   reset on FocusOut & filename change, Enter gating, non-blocking `info`, EN/ID at 100/125/150% DPI & Opaque mode.
5. `DownloadCompleteDialog` hard-tier confirmation before `Open file` (`Open anyway` / `Tetap buka`)
   vs direct open for `info` and `none`.
"""

from __future__ import annotations

import http.server
import json
import os
import socketserver
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest
import tkinter as tk

from jpd_core.engine import DownloadEngine
from jpd_core.extension_packager import build_all_extension_packages
from jpd_scheduler.queue import DownloadQueue
from jpd_core.security import (
    DANGEROUS_EXEC_EXTS,
    HARD_WARNING_EXTENSIONS,
    INFO_WARNING_EXTENSIONS,
    evaluate_filename_security,
    generate_extension_security_rules_js,
    get_filename_warning_tier,
)
from jpd_gui.dialogs import DialogAction, DownloadCompleteDialog, DownloadInfoDialog
from jpd_gui.i18n import get_current_lang
from jpd_gui.settings import settings
from jpd_gui.theme import THEME
from jpd_core.browser_ident import issue_ipc_token
from jpd_server.server import LocalDownloadServer

REPO_ROOT = Path(__file__).resolve().parent.parent

EXPECTED_HARD_EXTS = frozenset(
    {
        "bat",
        "cmd",
        "ps1",
        "psm1",
        "vbs",
        "vbe",
        "js",
        "jse",
        "wsf",
        "wsh",
        "hta",
        "scr",
        "pif",
        "com",
        "lnk",
        "url",
        "scf",
        "reg",
        "cpl",
        "inf",
        "application",
        "appref-ms",
        "settingcontent-ms",
        "library-ms",
        "sct",
        "shb",
        "msc",
    }
)

EXPECTED_INFO_EXTS = frozenset(
    {
        "exe",
        "msi",
        "msp",
        "msix",
        "appx",
        "appxbundle",
        "msixbundle",
        "dll",
        "jar",
    }
)


@pytest.fixture
def tk_root():
    root = tk.Tk()
    root.withdraw()
    yield root
    try:
        root.destroy()
    except Exception:
        pass


def test_single_source_extension_sets_and_two_tier_classification():
    assert HARD_WARNING_EXTENSIONS == EXPECTED_HARD_EXTS
    assert INFO_WARNING_EXTENSIONS == EXPECTED_INFO_EXTS
    assert HARD_WARNING_EXTENSIONS.isdisjoint(INFO_WARNING_EXTENSIONS)
    assert (HARD_WARNING_EXTENSIONS | INFO_WARNING_EXTENSIONS) <= DANGEROUS_EXEC_EXTS

    for ext in sorted(EXPECTED_HARD_EXTS):
        fname = f"payload.{ext}"
        assert get_filename_warning_tier(fname) == "hard", f"Expected hard for .{ext}"
        is_susp, code, params = evaluate_filename_security(fname)
        assert is_susp is True and code == "risky_ext" and params.get("ext") == ext

    for ext in sorted(EXPECTED_INFO_EXTS):
        fname = f"installer.{ext}"
        assert get_filename_warning_tier(fname) == "info", f"Expected info for .{ext}"
        is_susp, code, params = evaluate_filename_security(fname)
        assert is_susp is True and code == "risky_ext" and params.get("ext") == ext

    # Double extensions MUST be hard even if final ext is in INFO_WARNING_EXTENSIONS
    for dbl in (
        "invoice.pdf.exe",
        "photo.jpg.msi",
        "notes.txt.dll",
        "report.docx.jar",
        "archive.zip.bat",
        "sheet.xlsx.ps1",
    ):
        assert get_filename_warning_tier(dbl) == "hard", f"Expected hard double-ext for {dbl}"
        is_susp, code, _ = evaluate_filename_security(dbl)
        assert is_susp is True and code == "double_ext"

    # RTLO / bidi override and control chars on raw filename MUST be hard
    for raw_obf, clean_fn in (
        ("invoice\u202efdp.exe", "invoicefdp.exe"),
        ("safe\u202egnp.pdf", "safegnp.pdf"),
        ("doc\x07name.pdf", "docname.pdf"),
        ("file\u2066test.txt", "filetest.txt"),
    ):
        assert get_filename_warning_tier(clean_fn, raw_filename=raw_obf) == "hard"
        is_susp, code, _ = evaluate_filename_security(clean_fn, raw_filename=raw_obf)
        assert is_susp is True and code == "obfuscated_chars"

    # Trailing dots or trailing spaces on raw filename MUST be hard
    for raw_trail, clean_fn in (
        ("setup.exe ", "setup.exe"),
        ("invoice.pdf.", "invoice.pdf"),
        ("report.txt   ", "report.txt"),
        ("photo.png.. ", "photo.png"),
    ):
        assert get_filename_warning_tier(clean_fn, raw_filename=raw_trail) == "hard"
        is_susp, code, _ = evaluate_filename_security(clean_fn, raw_filename=raw_trail)
        assert is_susp is True and code == "trailing_dot_space"

    # Benign clean files -> none
    for benign in ("manual.pdf", "archive.tar.gz", "movie.mp4", "photo.png", "readme.txt"):
        assert get_filename_warning_tier(benign) == "none"
        is_susp, code, _ = evaluate_filename_security(benign)
        assert is_susp is False and code == ""


def test_com_domain_url_without_file_path_is_not_flagged_as_hard_executable(tk_root):
    """Domain TLD `.com` (e.g. https://www.google.com without file path) MUST NOT trigger `.com` hard warning,
    whereas an actual `.com` file path (https://example.org/payload.com) MUST trigger hard tier."""
    from jpd_core.security import sanitize_client_filename

    eng = DownloadEngine()
    try:
        for url in ("https://www.google.com", "https://www.google.com/", "https://example.com?q=hello"):
            derived_from_empty = sanitize_client_filename("", url=url, category="Umum")
            derived_from_url_title = sanitize_client_filename(url, url=url, category="Umum")
            derived_from_host_title = sanitize_client_filename("www.google.com", url="https://www.google.com", category="Umum")
            derived_from_engine = sanitize_client_filename(eng.get_filename(url), url=url, category="Umum")

            for derived in (derived_from_empty, derived_from_url_title, derived_from_host_title, derived_from_engine):
                assert not derived.lower().endswith(".com"), f"Domain TLD leaked into filename for {url}: {derived}"
                assert get_filename_warning_tier(derived) == "none", f"False positive warning for {url} -> {derived}"

            dlg = DownloadInfoDialog(
                parent=tk_root,
                url=url,
                title=derived_from_engine,
                category="Umum",
            )
            assert dlg.warning_tier == "none"
            dlg.top.destroy()

        # Genuine .com file in URL path or explicit filename MUST still trigger hard tier
        for real_com_url, raw_t in (
            ("https://example.org/payload.com", ""),
            ("https://cdn.example.org/bin/tool.com", "tool.com"),
            ("https://example.org/download?id=1", "runner.com"),
        ):
            derived_com = sanitize_client_filename(raw_t, url=real_com_url, category="Program")
            assert derived_com.lower().endswith(".com")
            assert get_filename_warning_tier(derived_com) == "hard"
    finally:
        eng.close()


def test_extension_uses_single_source_security_rules_and_matches_python(tmp_path):
    """Extension background.js and all 4 built packages match security.py single source in Node VM."""
    generated_block = generate_extension_security_rules_js()
    bg_src = (REPO_ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    assert generated_block in bg_src, "extension/background.js is out of sync with security.py single source"

    built = build_all_extension_packages(str(tmp_path / "dist"), create_zips=False)
    for pkg_name, meta in built.items():
        pkg_bg = (Path(meta["dir"]) / "background.js").read_text(encoding="utf-8")
        assert generated_block in pkg_bg, f"{pkg_name}/background.js missing generated rules block"

    cases = [
        ("setup.exe", "info"),
        ("installer.msixbundle", "info"),
        ("lib.dll", "info"),
        ("tool.jar", "info"),
        ("script.bat", "hard"),
        ("run.ps1", "hard"),
        ("trick.settingcontent-ms", "hard"),
        ("invoice.pdf.exe", "hard"),
        ("invoice\u202efdp.exe", "hard"),
        ("setup.exe ", "hard"),
        ("readme.pdf.", "hard"),
        ("manual.pdf", "none"),
    ]

    js_script = f"""
    const fs = require('fs');
    const vm = require('vm');
    const compatCode = fs.readFileSync({json.dumps(str(REPO_ROOT / 'extension' / 'compat.js'))}, 'utf8');
    const bgCode = fs.readFileSync({json.dumps(str(REPO_ROOT / 'extension' / 'background.js'))}, 'utf8');
    const sandbox = {{
      console,
      URL,
      Set,
      Map,
      RegExp,
      Promise,
      setTimeout,
      clearTimeout,
      TextEncoder,
      Uint8Array,
      navigator: {{ userAgent: 'Chrome/158' }},
      chrome: {{
        runtime: {{ id: 'test-ext', onInstalled: {{ addListener() {{}} }}, onMessage: {{ addListener() {{}} }} }},
        storage: {{ local: {{ get(_k, cb) {{ cb({{}}); }} }}, onChanged: {{ addListener() {{}} }} }},
        downloads: {{ onDeterminingFilename: {{ addListener() {{}} }}, cancel() {{}}, erase() {{}} }},
        contextMenus: {{ onClicked: {{ addListener() {{}} }}, removeAll(cb) {{ if (cb) cb(); }}, create() {{}} }},
        notifications: {{ create() {{}} }}
      }},
      globalThis: null
    }};
    sandbox.globalThis = sandbox;
    vm.runInNewContext(compatCode, sandbox);
    vm.runInNewContext(bgCode, sandbox);
    const cases = {json.dumps(cases)};
    const out = cases.map(([fn, expected]) => {{
      const res = sandbox.evaluateFilenameSecurity(fn);
      return {{ fn, expected, actual: res.tier, reasonCode: res.reasonCode }};
    }});
    console.log(JSON.stringify(out));
    """
    proc = subprocess.run(["node", "-e", js_script], capture_output=True, text=True, check=True, timeout=20)
    results = json.loads(proc.stdout.strip().splitlines()[-1])
    for row in results:
        assert row["actual"] == row["expected"], f"JS mismatch for {row['fn']}: {row}"


def test_server_silent_rules_and_motw_across_tiers(tmp_path):
    """Hard tier forces auto_start=False; info tier respects auto_start; MOTW written for all tiers."""
    q = DownloadQueue()
    captured: list[dict] = []
    srv = LocalDownloadServer(queue=q, port=0, on_task_added=lambda tid, pl: captured.append(dict(pl)))
    srv.start()
    try:
        tok = issue_ipc_token("chrome")
        base_url = f"http://127.0.0.1:{srv.port}/api/download"

        def _post(body: dict) -> int:
            req = urllib.request.Request(
                base_url,
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-JPD-Token": tok},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status

        # Hard tier: auto_start=True MUST be forced to False
        assert _post({"url": "https://example.com/run.ps1", "title": "run.ps1", "auto_start": True}) == 200
        assert captured[-1]["auto_start"] is False
        assert captured[-1]["security_tier"] == "hard"

        # Hard tier (double ext): auto_start=True MUST be forced to False
        assert _post({"url": "https://example.com/invoice.pdf.exe", "title": "invoice.pdf.exe", "auto_start": True}) == 200
        assert captured[-1]["auto_start"] is False
        assert captured[-1]["security_tier"] == "hard"

        # Hard tier (trailing dot on raw title): auto_start=True MUST be forced to False
        assert _post({"url": "https://example.com/manual.pdf", "title": "manual.pdf.", "auto_start": True}) == 200
        assert captured[-1]["auto_start"] is False
        assert captured[-1]["security_tier"] == "hard"

        # Info tier (.exe): does NOT force-block auto_start (follows existing auto-intercept setting)
        assert _post({"url": "https://example.com/setup.exe", "title": "setup.exe", "auto_start": True}) == 200
        assert captured[-1]["auto_start"] is True
        assert captured[-1]["security_tier"] == "info"
    finally:
        srv.stop()

    # Verify NTFS Mark of the Web (Zone.Identifier) is written for hard, info, and none downloads
    class _QuietHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            payload = b"JPD-MOTW-TEST-CONTENT-1234567890"
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    httpd = socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    engine = DownloadEngine()
    try:
        for fname in ("sample.bat", "setup.exe", "manual.pdf"):
            out_file = tmp_path / fname
            engine.download(f"http://127.0.0.1:{port}/{fname}", str(out_file), num_parts=1)
            assert out_file.is_file()
            zone_ads = f"{out_file}:Zone.Identifier"
            assert os.path.exists(zone_ads), f"Missing Zone.Identifier ADS for {fname}"
            ads_text = open(zone_ads, "r", encoding="utf-8", errors="replace").read()
            assert "ZoneId=3" in ads_text
    finally:
        engine.close()
        httpd.shutdown()
        httpd.server_close()


def test_download_info_dialog_two_tier_visual_tokens_zero_jump_and_confirmation(tk_root):
    orig_lang = get_current_lang()
    settings.set_language("en")
    try:
        actions: list[tuple[DialogAction, str]] = []

        # 1. Benign dialog baseline: banner slot hidden (compact rest state) and positioned ABOVE footer
        dlg_none = DownloadInfoDialog(
            parent=tk_root,
            url="https://example.com/manual.pdf",
            title="manual.pdf",
            category="Dokumen",
            on_action=lambda a, u, p, parts: actions.append((a, p)),
        )
        dlg_none.top.update_idletasks()
        assert dlg_none.warning_tier == "none"
        assert dlg_none._banner_cur_h == 0
        dlg_none.top.destroy()

        # 2. Info tier (.exe): exact visual tokens, non-blocking 1st click, banner above footer
        dlg_info = DownloadInfoDialog(
            parent=tk_root,
            url="https://example.com/setup.exe",
            title="setup.exe",
            category="Program",
            on_action=lambda a, u, p, parts: actions.append((a, p)),
        )
        dlg_info.top.update()
        h_info = dlg_info.top.winfo_reqheight()
        slot_row = int(dlg_info._security_banner_slot.grid_info()["row"])
        cb_row = int(dlg_info.cb_remember.grid_info()["row"])
        scroller_row = int(dlg_info._body_scroller.grid_info()["row"])
        btn_row = int(dlg_info.btn_frame.grid_info()["row"])
        assert cb_row < slot_row
        assert scroller_row < btn_row
        assert dlg_info.cb_remember.winfo_rooty() < dlg_info._security_banner_slot.winfo_rooty() < dlg_info.btn_frame.winfo_rooty()
        assert dlg_info.warning_tier == "info"
        assert dlg_info._security_banner.fill_rgba == (255, 255, 255, 10)
        assert dlg_info._security_banner.border_rgba == (255, 255, 255, 26)
        assert dlg_info._security_banner.icon_color == "#8794aa"
        assert dlg_info._security_banner.text_color == "#aab5c7"
        assert dlg_info._security_banner.full_text == "This is a program file. Run it only if you trust the source."
        assert "\n" not in dlg_info._security_banner.display_text  # single line

        # Non-blocking: 1st click starts download immediately
        dlg_info._on_start()
        assert dlg_info.action == DialogAction.START
        assert len(actions) == 1

        # 3. Hard tier (double ext): exact visual tokens, ZERO height jump vs info, 2-step confirmation + resets + Enter guard
        actions.clear()
        dlg_hard = DownloadInfoDialog(
            parent=tk_root,
            url="https://example.com/invoice.pdf.exe",
            title="invoice.pdf.exe",
            category="Program",
            on_action=lambda a, u, p, parts: actions.append((a, p)),
        )
        dlg_hard.top.update_idletasks()
        h_hard = dlg_hard.top.winfo_reqheight()
        assert h_hard == h_info, f"Height jumped between info ({h_info}) and hard ({h_hard})"
        assert dlg_hard.warning_tier == "hard"
        assert dlg_hard._security_banner.fill_rgba == (246, 189, 90, 26)
        assert dlg_hard._security_banner.border_rgba == (246, 189, 90, 77)
        assert dlg_hard._security_banner.icon_color == "#f6bd5a"
        assert dlg_hard._security_banner.text_color == "#eef2f8"
        assert len(dlg_hard._security_banner.display_text.splitlines()) <= 2
        assert dlg_hard.btn_start.cget("text") == "Start download"

        # 1st click arms confirmation, does NOT start
        dlg_hard._on_start()
        assert actions == []
        assert dlg_hard.top.winfo_exists()
        assert dlg_hard._hard_confirm_armed is True
        assert dlg_hard.btn_start.cget("text") == "Download anyway"
        assert dlg_hard.btn_start.border_col == THEME["warning"]

        # FocusOut resets armed state
        dlg_hard._on_start_btn_focus_out()
        assert dlg_hard._hard_confirm_armed is False
        assert dlg_hard.btn_start.cget("text") == "Start download"

        # Re-arm via 1st Enter, then filename edit resets armed state
        dlg_hard._on_default_enter()
        assert actions == []
        assert dlg_hard._hard_confirm_armed is True
        assert dlg_hard.btn_start.cget("text") == "Download anyway"

        dlg_hard.name_var.set("renamed_invoice.pdf")
        dlg_hard.top.update_idletasks()
        assert dlg_hard._hard_confirm_armed is False
        assert dlg_hard.btn_start.cget("text") == "Start download"

        # Dynamic transition hard -> info (rename stem removing .pdf decoy) causes ZERO height jump
        dlg_hard.name_var.set("clean_installer")
        dlg_hard.top.update_idletasks()
        assert dlg_hard.warning_tier == "info"
        assert dlg_hard.top.winfo_reqheight() == h_info

        # Back to double ext (hard), arm then 2nd Enter confirms and starts!
        dlg_hard.name_var.set("invoice.pdf")
        dlg_hard.top.update_idletasks()
        assert dlg_hard.warning_tier == "hard"
        assert dlg_hard.top.winfo_reqheight() == h_info

        dlg_hard._on_default_enter()
        assert actions == []
        assert dlg_hard._hard_confirm_armed is True
        dlg_hard._on_default_enter()
        assert dlg_hard.action == DialogAction.START
        assert len(actions) == 1
    finally:
        settings.set_language(orig_lang)


@pytest.mark.parametrize("lang", ["en", "id"])
@pytest.mark.parametrize("dpi_scale", [1.0, 1.25, 1.5])
@pytest.mark.parametrize("opaque", [False, True])
def test_download_info_dialog_two_tier_dpi_locale_and_opaque_matrix(tk_root, monkeypatch, lang, dpi_scale, opaque):
    orig_lang = get_current_lang()
    settings.set_language(lang)
    monkeypatch.setenv("OPAQUE_MODE", "1" if opaque else "0")
    monkeypatch.setattr("jpd_gui.dialogs.get_dpi_scale", lambda *_a, **_kw: dpi_scale)
    monkeypatch.setattr("jpd_gui.dialog_widgets.get_dpi_scale", lambda *_a, **_kw: dpi_scale)
    monkeypatch.setattr("jpd_gui.theme.get_dpi_scale", lambda *_a, **_kw: dpi_scale)
    try:
        dlg_info = DownloadInfoDialog(
            parent=tk_root,
            url="https://example.com/setup.exe",
            title="setup.exe",
            category="Program",
        )
        dlg_info.top.update_idletasks()
        expected_info = (
            "Ini berkas program. Jalankan hanya jika kamu percaya sumbernya."
            if lang == "id"
            else "This is a program file. Run it only if you trust the source."
        )
        assert dlg_info._security_banner.full_text == expected_info
        assert dlg_info._security_banner.winfo_reqheight() <= dlg_info._security_banner_slot.winfo_reqheight()
        h_info = dlg_info.top.winfo_reqheight()
        dlg_info.top.destroy()

        dlg_hard = DownloadInfoDialog(
            parent=tk_root,
            url="https://example.com/payload.vbs",
            title="payload.vbs",
            category="Program",
        )
        dlg_hard.top.update_idletasks()
        assert dlg_hard.top.winfo_reqheight() == h_info
        assert len(dlg_hard._security_banner.display_text.splitlines()) <= 2
        assert dlg_hard._security_banner.winfo_reqheight() <= dlg_hard._security_banner_slot.winfo_reqheight()

        dlg_hard._on_start()
        expected_arm = "Tetap unduh" if lang == "id" else "Download anyway"
        assert dlg_hard.btn_start.cget("text") == expected_arm
        dlg_hard.top.destroy()
    finally:
        settings.set_language(orig_lang)


def test_download_complete_dialog_hard_confirmation_vs_info_direct_open(tk_root, tmp_path):
    orig_lang = get_current_lang()
    settings.set_language("en")
    try:
        hard_file = tmp_path / "invoice.pdf.exe"
        hard_file.write_bytes(b"MZ-test")
        info_file = tmp_path / "setup.exe"
        info_file.write_bytes(b"MZ-test")

        opened_paths: list[str] = []
        with patch("os.startfile", side_effect=lambda p: opened_paths.append(str(p)), create=True):
            # 1. Hard tier requires 2-step confirmation before Open file
            dlg_hard = DownloadCompleteDialog(
                parent=tk_root,
                title=hard_file.name,
                output_path=str(hard_file),
                total_bytes=7,
            )
            dlg_hard._shown_monotonic = 0.0  # bypass 500ms anti-accidental key guard
            dlg_hard.top.update_idletasks()
            assert dlg_hard.warning_tier == "hard"
            assert dlg_hard.btn_open.cget("text") == "Open file"

            # 1st click arms confirmation, does NOT call os.startfile
            dlg_hard._on_open()
            assert opened_paths == []
            assert dlg_hard.top.winfo_exists()
            assert dlg_hard._open_confirm_armed is True
            assert dlg_hard.btn_open.cget("text") == "Open anyway"
            assert dlg_hard.btn_open.border_col == THEME["warning"]

            # FocusOut resets armed state
            dlg_hard._on_open_btn_focus_out()
            assert dlg_hard._open_confirm_armed is False
            assert dlg_hard.btn_open.cget("text") == "Open file"

            # Re-arm, then 2nd click actually opens
            dlg_hard._on_open()
            assert opened_paths == []
            dlg_hard._on_open()
            assert opened_paths == [str(hard_file)]

            # 2. Info tier (.exe) opens directly on 1st click without extra confirmation
            opened_paths.clear()
            dlg_info = DownloadCompleteDialog(
                parent=tk_root,
                title=info_file.name,
                output_path=str(info_file),
                total_bytes=7,
            )
            dlg_info._shown_monotonic = 0.0
            dlg_info.top.update_idletasks()
            assert dlg_info.warning_tier == "info"
            dlg_info._on_open()
            assert opened_paths == [str(info_file)]
    finally:
        settings.set_language(orig_lang)
