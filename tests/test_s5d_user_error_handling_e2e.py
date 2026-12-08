"""S5 Bagian D: Actionable user error messages, zero traceback/private-path leaks, and scrubbed logs."""

from __future__ import annotations

import errno
import http.server
import logging
import os
import shutil
import socket
import ssl
import threading
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from jpd_core.engine import DownloadEngine
from jpd_core.error_messages import (
    ERR_DISK_FULL,
    ERR_DNS_FAILED,
    ERR_FILE_LOCKED,
    ERR_FILE_REMOVED,
    ERR_FOLDER_UNWRITABLE,
    ERR_HTTP_403,
    ERR_HTTP_404,
    ERR_HTTP_410,
    ERR_INVALID_URL,
    ERR_TLS_FAILED,
    ERR_UNEXPECTED,
    classify_user_error,
    contains_sensitive_or_raw_details,
    format_user_error,
)
from jpd_gui.app import JPDApp
from jpd_gui.details_panel import build_details_snapshot
from jpd_gui.dialogs import AddUrlDialog, DownloadInfoDialog, DownloadProgressDialog
from jpd_gui.i18n import tr
from jpd_gui.settings import settings
from jpd_scheduler.queue import TaskStatus


class _S5DStatusHandler(http.server.BaseHTTPRequestHandler):
    payload: bytes = b"S5D-TEST-DATA-" * 4096  # ~57 KB

    def log_message(self, format: str, *args) -> None:
        return

    def _route_status(self) -> int:
        path_only = self.path.split("?", 1)[0]
        if path_only == "/status403":
            return 403
        if path_only == "/status404":
            return 404
        if path_only == "/status410":
            return 410
        return 200

    def do_HEAD(self) -> None:
        sc = self._route_status()
        if sc != 200:
            self.send_response(sc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()

    def do_GET(self) -> None:
        sc = self._route_status()
        if sc != 200:
            self.send_response(sc)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            s_part, e_part = rng[6:].split("-", 1)
            start = int(s_part)
            end = int(e_part) if e_part else len(self.payload) - 1
            chunk = self.payload[start : end + 1]
            self.send_response(206)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(self.payload)}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self.wfile.write(chunk)
            return
        self.send_response(200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)


def _start_s5d_server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _S5DStatusHandler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th


def _assert_clean_user_message(msg: str, *, forbidden_secrets: tuple[str, ...], local_dir: Path) -> None:
    assert msg and msg.strip(), "User message must not be empty"
    assert not contains_sensitive_or_raw_details(msg), f"Sensitive/raw detail leaked to user: {msg!r}"
    assert "traceback" not in msg.lower(), f"Traceback leaked to user: {msg!r}"
    assert str(local_dir).lower() not in msg.lower(), f"Private local path leaked to user: {msg!r}"
    assert "c:\\users\\" not in msg.lower(), f"Private user path leaked to user: {msg!r}"
    for sec in forbidden_secrets:
        assert sec not in msg, f"Secret {sec!r} leaked to user: {msg!r}"


def _pump_until(app: JPDApp, pred, timeout_s: float = 12.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app._drain_main_callbacks()
        app.root.update()
        app._tick_ui()
        if pred():
            app._drain_main_callbacks()
            app.root.update()
            app._tick_ui()
            return True
        time.sleep(0.02)
    return False


def test_s5d_all_8_common_failures_engine_and_logs_scrubbed(tmp_path: Path, monkeypatch, caplog):
    """Covers all 8 common failure classes end-to-end in DownloadEngine with tokenized URLs."""
    srv, th = _start_s5d_server()
    port = srv.server_address[1]
    engine = DownloadEngine()

    secrets = (
        "S5D_TOK_DISK_111",
        "S5D_TOK_PERM_222",
        "S5D_TOK_URL_333",
        "S5D_TOK_DNS_444",
        "S5D_TOK_TLS_555",
        "S5D_TOK_403_666",
        "S5D_TOK_404_777",
        "S5D_TOK_410_888",
        "S5D_TOK_DEL_999",
        "S5D_TOK_AV_000",
        "S5D_PASS_XYZ",
    )

    try:
        with caplog.at_level(logging.WARNING):
            # 1. Disk full (ENOSPC / InsufficientDiskSpaceError)
            orig_disk_usage = shutil.disk_usage
            monkeypatch.setattr(
                shutil,
                "disk_usage",
                lambda _p: SimpleNamespace(total=10_000_000, used=9_999_990, free=10),
            )
            res_disk = engine.download(
                f"http://127.0.0.1:{port}/ok.bin?token=S5D_TOK_DISK_111",
                str(tmp_path / "disk_full.bin"),
                num_parts=2,
                max_retries=0,
            )
            monkeypatch.setattr(shutil, "disk_usage", orig_disk_usage)
            assert res_disk.success is False
            assert classify_user_error(res_disk.error) == ERR_DISK_FULL
            _assert_clean_user_message(res_disk.error, forbidden_secrets=secrets, local_dir=tmp_path)
            assert format_user_error(res_disk.error, lang="en") == tr("err_user_disk_full", lang="en")
            assert format_user_error(res_disk.error, lang="id") == tr("err_user_disk_full", lang="id")

            # 2. Unwritable destination folder (PermissionError on os.makedirs)
            unwritable_dir = tmp_path / "locked_dest_dir"
            orig_makedirs = os.makedirs

            def _deny_dir(path, *a, **kw):
                if "locked_dest_dir" in str(path):
                    raise PermissionError(errno.EACCES, "Permission denied", str(path))
                return orig_makedirs(path, *a, **kw)

            monkeypatch.setattr(os, "makedirs", _deny_dir)
            res_perm = engine.download(
                f"http://127.0.0.1:{port}/ok.bin?token=S5D_TOK_PERM_222",
                str(unwritable_dir / "file.bin"),
                num_parts=2,
                max_retries=0,
            )
            monkeypatch.setattr(os, "makedirs", orig_makedirs)
            assert res_perm.success is False
            assert classify_user_error(res_perm.error) == ERR_FOLDER_UNWRITABLE
            _assert_clean_user_message(res_perm.error, forbidden_secrets=secrets, local_dir=tmp_path)
            assert format_user_error(res_perm.error, lang="en") == tr("err_user_folder_unwritable", lang="en")
            assert format_user_error(res_perm.error, lang="id") == tr("err_user_folder_unwritable", lang="id")

            # 3. Invalid URL (bad scheme + tokenized URL)
            res_url = engine.download(
                "ftp://user:S5D_PASS_XYZ@files.example.org/app.zip?token=S5D_TOK_URL_333",
                str(tmp_path / "invalid_url.zip"),
                num_parts=1,
                max_retries=0,
            )
            assert res_url.success is False
            assert classify_user_error(res_url.error) == ERR_INVALID_URL
            _assert_clean_user_message(res_url.error, forbidden_secrets=secrets, local_dir=tmp_path)
            assert format_user_error(res_url.error, lang="en") == tr("err_user_invalid_url", lang="en")
            assert format_user_error(res_url.error, lang="id") == tr("err_user_invalid_url", lang="id")

            # 4. DNS failure (gaierror / NameResolutionError)
            dns_exc = requests.exceptions.ConnectionError(
                socket.gaierror(11001, "getaddrinfo failed for nonexistent.invalid?token=S5D_TOK_DNS_444")
            )
            with patch.object(requests.Session, "head", side_effect=dns_exc), patch.object(
                requests.Session, "get", side_effect=dns_exc
            ):
                res_dns = engine.download(
                    "https://nonexistent.invalid/archive.zip?token=S5D_TOK_DNS_444",
                    str(tmp_path / "dns_fail.zip"),
                    num_parts=1,
                    max_retries=0,
                )
            assert res_dns.success is False
            assert classify_user_error(res_dns.error) == ERR_DNS_FAILED
            _assert_clean_user_message(res_dns.error, forbidden_secrets=secrets, local_dir=tmp_path)
            assert format_user_error(res_dns.error, lang="en") == tr("err_user_dns_failed", lang="en")
            assert format_user_error(res_dns.error, lang="id") == tr("err_user_dns_failed", lang="id")

            # 5. TLS/SSL failure (certificate verify failed)
            tls_exc = requests.exceptions.SSLError(
                ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
            )
            with patch.object(requests.Session, "head", side_effect=tls_exc), patch.object(
                requests.Session, "get", side_effect=tls_exc
            ):
                res_tls = engine.download(
                    "https://expired.badssl.invalid/pkg.exe?token=S5D_TOK_TLS_555",
                    str(tmp_path / "tls_fail.exe"),
                    num_parts=1,
                    max_retries=0,
                )
            assert res_tls.success is False
            assert classify_user_error(res_tls.error) == ERR_TLS_FAILED
            _assert_clean_user_message(res_tls.error, forbidden_secrets=secrets, local_dir=tmp_path)
            assert format_user_error(res_tls.error, lang="en") == tr("err_user_tls_failed", lang="en")
            assert format_user_error(res_tls.error, lang="id") == tr("err_user_tls_failed", lang="id")

            # 6. Server 403 / 404 / 410 (real local HTTP server + tokenized URLs)
            for sc, tok, expected_code, i18n_key in (
                (403, "S5D_TOK_403_666", ERR_HTTP_403, "err_user_http_403"),
                (404, "S5D_TOK_404_777", ERR_HTTP_404, "err_user_http_404"),
                (410, "S5D_TOK_410_888", ERR_HTTP_410, "err_user_http_410"),
            ):
                res_http = engine.download(
                    f"http://127.0.0.1:{port}/status{sc}?token={tok}",
                    str(tmp_path / f"http_{sc}.bin"),
                    num_parts=2,
                    max_retries=0,
                )
                assert res_http.success is False
                assert classify_user_error(res_http.error) == expected_code
                _assert_clean_user_message(res_http.error, forbidden_secrets=secrets, local_dir=tmp_path)
                assert format_user_error(res_http.error, lang="en") == tr(i18n_key, lang="en")
                assert format_user_error(res_http.error, lang="id") == tr(i18n_key, lang="id")

            # 7. Temporary file deleted mid-download (before merge reads parts)
            out_removed = tmp_path / "removed_mid_dl.bin"

            def _delete_parts_before_merge(merge_tmp_path: str):
                pdir = engine.part_dir_for_task(str(out_removed), "tid_removed")
                if os.path.isdir(pdir):
                    shutil.rmtree(pdir, ignore_errors=True)

            engine._pre_open_hook = _delete_parts_before_merge
            try:
                res_del = engine.download(
                    f"http://127.0.0.1:{port}/ok.bin?token=S5D_TOK_DEL_999",
                    str(out_removed),
                    num_parts=2,
                    task_id="tid_removed",
                    max_retries=0,
                )
            finally:
                engine._pre_open_hook = None
            assert res_del.success is False
            assert classify_user_error(res_del.error) == ERR_FILE_REMOVED
            _assert_clean_user_message(res_del.error, forbidden_secrets=secrets, local_dir=tmp_path)
            assert format_user_error(res_del.error, lang="en") == tr("err_user_file_removed", lang="en")
            assert format_user_error(res_del.error, lang="id") == tr("err_user_file_removed", lang="id")

            # 8. Antivirus locks file during final merge replace (WinError 32 ERROR_SHARING_VIOLATION)
            out_locked = tmp_path / "av_locked.bin"
            orig_replace = os.replace

            def _av_lock_replace(src, dst):
                if "av_locked.bin" in str(dst):
                    err = PermissionError(
                        errno.EACCES,
                        "The process cannot access the file because it is being used by another process",
                        str(dst),
                    )
                    err.winerror = 32  # ERROR_SHARING_VIOLATION
                    raise err
                return orig_replace(src, dst)

            monkeypatch.setattr(os, "replace", _av_lock_replace)
            res_av = engine.download(
                f"http://127.0.0.1:{port}/ok.bin?token=S5D_TOK_AV_000",
                str(out_locked),
                num_parts=2,
                task_id="tid_avlock",
                max_retries=0,
            )
            monkeypatch.setattr(os, "replace", orig_replace)
            assert res_av.success is False
            assert classify_user_error(res_av.error) == ERR_FILE_LOCKED
            _assert_clean_user_message(res_av.error, forbidden_secrets=secrets, local_dir=tmp_path)
            assert format_user_error(res_av.error, lang="en") == tr("err_user_file_locked", lang="en")
            assert format_user_error(res_av.error, lang="id") == tr("err_user_file_locked", lang="id")
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)

    # Logs MUST keep technical diagnostic details AND NEVER contain any URL token/password
    combined_logs = "\n".join(r.getMessage() for r in caplog.records) + "\n" + caplog.text
    for expected_code in (
        ERR_DISK_FULL,
        ERR_FOLDER_UNWRITABLE,
        ERR_INVALID_URL,
        ERR_DNS_FAILED,
        ERR_TLS_FAILED,
        ERR_HTTP_403,
        ERR_HTTP_404,
        ERR_HTTP_410,
        ERR_FILE_REMOVED,
        ERR_FILE_LOCKED,
    ):
        assert f"code={expected_code}" in combined_logs or expected_code in combined_logs, (
            f"Expected technical log entry for {expected_code}"
        )
    for sec in secrets:
        assert sec not in combined_logs, f"Secret {sec!r} leaked into logs:\n{combined_logs}"


def test_s5d_logger_exception_scrubs_tokenized_url_and_fallback_hides_traceback(caplog):
    """logger.exception() never leaks URL query tokens in tracebacks; raw tracebacks/paths never reach UI."""
    log = logging.getLogger("jpd_core.test_s5d_exc")
    secret_url = "https://user:SECRET_PASS_77@cdn.example.com/private/file.iso?sig=SECRET_SIG_88&token=SECRET_TOK_99"
    with caplog.at_level(logging.ERROR):
        try:
            raise RuntimeError(f"Upstream error fetching {secret_url} into C:\\Users\\Alice\\Desktop\\secret.iso")
        except RuntimeError:
            log.exception("Unhandled failure on %s", secret_url)

    formatter = logging.Formatter("%(levelname)s %(message)s")
    formatted = "\n".join(formatter.format(r) for r in caplog.records)
    assert "RuntimeError" in formatted
    assert "https://cdn.example.com/private/file.iso" in formatted
    for sec in ("SECRET_PASS_77", "SECRET_SIG_88", "SECRET_TOK_99"):
        assert sec not in formatted, f"Secret {sec!r} leaked in formatted exception log:\n{formatted}"

    # Unexpected raw traceback + private path passed directly to format_user_error -> safe actionable fallback
    raw_tb = (
        "Traceback (most recent call last):\n"
        '  File "C:\\Users\\Alice\\proj\\worker.py", line 42, in run\n'
        "    raise ValueError('boom at C:\\Users\\Alice\\Downloads\\priv.zip')\n"
    )
    en_msg = format_user_error(raw_tb, lang="en")
    id_msg = format_user_error(raw_tb, lang="id")
    assert en_msg == tr("err_user_unexpected", lang="en")
    assert id_msg == tr("err_user_unexpected", lang="id")
    assert classify_user_error(raw_tb) == ERR_UNEXPECTED
    assert not contains_sensitive_or_raw_details(en_msg)
    assert not contains_sensitive_or_raw_details(id_msg)


def test_s5d_gui_error_presentation_details_progress_dialogs_and_delete_lock(tmp_path: Path, monkeypatch):
    """Verifies live GUI error rendering across Main Window Details, Table tooltip, ProgressDialog, AddUrl, InfoDialog, and delete lock."""
    srv, th = _start_s5d_server()
    port = srv.server_address[1]

    orig_data = dict(settings.data)
    orig_cfg = settings.config_path
    cfg_dir = tmp_path / "cfg"
    dl_dir = tmp_path / "dl"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    dl_dir.mkdir(parents=True, exist_ok=True)
    settings.config_path = str(cfg_dir / "settings.json")
    monkeypatch.setattr(settings, "get_tasks_filepath", lambda: str(cfg_dir / "tasks.json"))
    settings.data["language"] = "en"
    settings.data["start_minimized"] = False
    settings.data["close_to_tray"] = False
    settings.data["reduced_motion"] = True
    settings.data["confirm_on_delete"] = False

    root = tk.Tk()
    app = JPDApp(root, ipc_port=0)
    try:
        for _ in range(4):
            root.update_idletasks()
            root.update()

        # 1. Real failed HTTP 403 download via JPDApp -> Details Panel + Table meta + ProgressDialog in EN & ID
        tid = app.queue.add_task(
            url=f"http://127.0.0.1:{port}/status403?token=GUI_SECRET_403",
            output_path=str(dl_dir / "forbidden.zip"),
        )
        task = app.queue.get_task(tid)
        dlg = app.show_progress_for_task(tid)
        app._run_task_thread(tid, parts=2)

        assert _pump_until(app, lambda: task.status == TaskStatus.FAILED and tid not in app.active_threads, timeout_s=12.0)
        expected_en_403 = tr("err_user_http_403", lang="en")
        expected_id_403 = tr("err_user_http_403", lang="id")

        # Progress dialog notice shows actionable EN message, no secret/path
        assert dlg._raw_notice_text
        notice_en_flat = " ".join(str(dlg.notice_row.label.cget("text") or "").split())
        assert expected_en_403 in notice_en_flat
        assert "GUI_SECRET_403" not in notice_en_flat

        # Details panel shows actionable EN error in Last event
        app.tree.selection_set(tid)
        app._tick_ui()
        root.update()
        vm_en = build_details_snapshot(app, [task], lang="en")
        assert vm_en["has_last_event"] is True
        assert vm_en["last_event_text"] == expected_en_403
        meta_en = app.tree.item(tid).get("meta", {})
        assert meta_en.get("error") == expected_en_403

        # Switch live to Indonesian -> Details panel, Table meta, and open ProgressDialog all translate cleanly!
        app.set_language("id")
        app._tick_ui()
        root.update()
        vm_id = build_details_snapshot(app, [task], lang="id")
        assert vm_id["last_event_text"] == expected_id_403
        meta_id = app.tree.item(tid).get("meta", {})
        assert meta_id.get("error") == expected_id_403
        notice_id_flat = " ".join(str(dlg.notice_row.label.cget("text") or "").split())
        assert expected_id_403 in notice_id_flat
        dlg.close()

        # 2. Direct ProgressDialog.set_failed with raw traceback + private path NEVER leaks to UI
        d_raw = DownloadProgressDialog(
            root,
            task_id="raw-tb-test",
            url="https://example.com/pkg.bin",
            output_path=str(dl_dir / "pkg.bin"),
            total_bytes=1024,
            parts=2,
        )
        d_raw.set_failed("Traceback (most recent call last):\n  File \"C:\\Users\\SecretUser\\app.py\", line 9\nPermissionError: [WinError 32] used by another process: 'C:\\Users\\SecretUser\\pkg.bin'")
        root.update()
        shown_notice = " ".join(str(d_raw.notice_row.label.cget("text") or "").split())
        assert "SecretUser" not in shown_notice
        assert "Traceback" not in shown_notice
        assert tr("err_user_file_locked", lang="id") in shown_notice
        d_raw.close()

        # 3. AddUrlDialog rejects invalid URLs cleanly
        d_add = AddUrlDialog(root)
        d_add.url_var.set("ftp://bad.example.com/file.zip")
        d_add._on_ok()
        root.update()
        assert d_add.top.winfo_exists()
        assert d_add.lbl_error.cget("text") == tr("dlg_add_err_format", lang="id")
        d_add._on_cancel()

        # 4. DownloadInfoDialog blocks unwritable destination folder with actionable error
        d_info = DownloadInfoDialog(
            root,
            url="https://example.com/demo.zip",
            title="demo.zip",
            category="Umum",
            default_folder=str(dl_dir),
            probed_size=2048,
            is_probing=False,
        )
        d_info.folder_var.set("Z:\\nonexistent_drive_xyz_99\\cant_write")
        ok_valid, _fk = d_info._run_validation()
        assert ok_valid is False
        assert tr("dlg_info_err_path", lang="id") in (d_info._inline_err_tip.text or "")
        d_info._on_cancel()

        # 5. Delete file locked by antivirus (WinError 32) -> messagebox shows actionable error, NO private path
        locked_fp = dl_dir / "av_delete_locked.exe"
        locked_fp.write_bytes(b"MZ-test")
        tid_del = app.queue.add_task(url="https://example.com/av_delete_locked.exe", output_path=str(locked_fp))
        app._tick_ui()
        app.tree.selection_set(tid_del)
        root.update()

        shown_boxes: list[tuple[str, str]] = []

        def _lock_remove(path):
            err = PermissionError(
                errno.EACCES,
                "The process cannot access the file because it is being used by another process",
                str(path),
            )
            err.winerror = 32
            raise err

        with patch("os.remove", side_effect=_lock_remove), patch(
            "jpd_gui.app.messagebox.showerror",
            side_effect=lambda title, msg, **kw: shown_boxes.append((title, msg)),
        ):
            app.delete_selected_file_from_disk()

        assert len(shown_boxes) == 1
        title_box, msg_box = shown_boxes[0]
        assert title_box == tr("delete_error_title", lang="id")
        assert tr("err_user_file_locked", lang="id") in msg_box
        assert str(dl_dir) not in msg_box
        assert "WinError 32" not in msg_box
    finally:
        settings.data.clear()
        settings.data.update(orig_data)
        settings.config_path = orig_cfg
        try:
            app.server.stop()
        except Exception:
            pass
        try:
            if app.tray_icon:
                app.tray_icon.stop()
        except Exception:
            pass
        try:
            root.destroy()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2.0)
