import os
import socketserver
import subprocess
import sys
import threading
import time
import tkinter as tk
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests
import pytest

from idm_broker.broker import NativeMessageBroker
from idm_clone.cli import default_filename_from_url, handle_download
from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import DownloadInfoDialog
from idm_gui.settings import settings
from idm_scheduler.queue import DownloadQueue, TaskStatus


class _QuietHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


def _start_payload_server(payload: bytes = b"MZ_TEST_PAYLOAD_" + b"X" * 4096):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def do_HEAD(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")
            self.end_headers()

        def do_GET(self):
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                spec = rng.split("=", 1)[1].split(",", 1)[0].strip()
                s_str, e_str = spec.split("-", 1)
                start = int(s_str) if s_str else 0
                end = int(e_str) if e_str else len(payload) - 1
                end = min(end, len(payload) - 1)
                chunk = payload[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(chunk)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

    srv = _QuietHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, payload


def _find_info_dialogs(root: tk.Tk) -> list[DownloadInfoDialog]:
    import gc
    found = []
    for obj in gc.get_objects():
        if isinstance(obj, DownloadInfoDialog):
            top = getattr(obj, "top", None)
            if top is not None:
                try:
                    if top.winfo_exists() and top.master is root:
                        found.append(obj)
                except Exception:
                    pass
    return found


def _pump_until(app: IDMGUIApp, pred, timeout_s: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            app._drain_main_callbacks()
            app._tick_ui()
            app.root.update()
        except Exception:
            pass
        if pred():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.timeout(90)
def test_s3c1_api_download_startup_traversal_client_folder_and_bad_schemes_blocked(tmp_path):
    """Real IDMGUIApp + LocalDownloadServer attack test:
    Proves '../SimulatedStartup/autorun_evil.exe', client-supplied 'folder', and non-http(s) URLs
    cannot escape the user's configured category directory or write into Startup.
    """
    cat_base = tmp_path / "CategoryFolders"
    prog_dir = cat_base / "Programs"
    gen_dir = cat_base / "General"
    prog_dir.mkdir(parents=True)
    gen_dir.mkdir(parents=True)
    simulated_startup = cat_base / "SimulatedStartup"
    simulated_startup.mkdir(parents=True)

    settings.config_path = str(tmp_path / "settings.json")
    settings.data["language"] = "en"
    settings.data["show_complete_dialog"] = False
    settings.data["play_sound_on_complete"] = False
    for cat in ("Umum", "Video", "Musik", "Gambar", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat, str(gen_dir))
    settings.set_category_path("Program", str(prog_dir))
    settings._save()

    srv, payload = _start_payload_server()
    p_port = srv.server_address[1]

    from idm_server.server import LocalDownloadServer

    root = tk.Tk()
    root.geometry("1100x700+30+30")
    app = IDMGUIApp(root)
    # Rebind test app's server to an isolated ephemeral port (port=0) so tests never collide with a live desktop instance on 19900
    app.server.stop()
    app.server = LocalDownloadServer(
        host="127.0.0.1",
        port=0,
        queue=app.queue,
        on_task_added=app._on_server_task_added,
    )
    app.server.start()
    root.update()
    ipc_url = f"http://127.0.0.1:{app.server.port}"

    try:
        # 1. Attack via title traversal ('..\SimulatedStartup\autorun_evil.exe') + client 'folder' override
        # Run with real root.mainloop() active just like the live desktop application!
        from idm_core.browser_ident import issue_ipc_token

        ipc_tok = issue_ipc_token("chrome")
        post_res: dict = {}

        def _send_attack():
            try:
                post_res["resp"] = requests.post(
                    f"{ipc_url}/api/download",
                    headers={"X-JPD-Token": ipc_tok},
                    json={
                        "url": f"http://127.0.0.1:{p_port}/payload.exe",
                        "title": "..\\SimulatedStartup\\autorun_evil.exe",
                        "folder": str(simulated_startup),
                    },
                    timeout=3,
                )
            except Exception as exc:
                post_res["err"] = exc

        threading.Thread(target=_send_attack, daemon=True).start()
        deadline_ml = time.monotonic() + 6.0

        def _poll_dlg():
            dlgs = _find_info_dialogs(root)
            if "resp" in post_res and dlgs:
                post_res["dlg"] = dlgs[0]
                root.quit()
                return
            if time.monotonic() >= deadline_ml or "err" in post_res:
                root.quit()
                return
            root.after(25, _poll_dlg)

        root.after(25, _poll_dlg)
        root.mainloop()

        assert "err" not in post_res, f"Attack POST failed: {post_res.get('err')}"
        resp = post_res["resp"]
        assert resp.status_code == 200
        tid = resp.json()["taskId"]
        t_initial = app.queue.get_task(tid)
        assert t_initial is not None
        initial_server_out = t_initial.output_path

        from idm_gui.dialogs import DialogAction

        dlg = post_res.get("dlg")
        assert dlg is not None, "Expected DownloadInfoDialog to open"
        dlg.btn_start.command()
        if getattr(dlg, "action", None) != DialogAction.START:
            # On vulnerable pre-fix builds, poisoned task remains QUEUED with raw '..\SimulatedStartup\autorun_evil.exe'
            # and executes immediately when queue advances or Start All runs:
            app.start_all_queued()
        assert _pump_until(app, lambda: app.queue.get_task(tid).status == TaskStatus.COMPLETED, timeout_s=15.0)

        # SimulatedStartup MUST remain 100% empty; file must be strictly inside prog_dir/autorun_evil.exe!
        written_in_startup = list(simulated_startup.iterdir())
        assert written_in_startup == [], (
            f"EXPLOIT SUCCEEDED on disk! Files written into SimulatedStartup: {written_in_startup} "
            f"(sizes={[p.stat().st_size for p in written_in_startup]}, initial_server_out={initial_server_out!r})"
        )
        init_real = os.path.realpath(initial_server_out)
        assert os.path.commonpath([os.path.realpath(str(prog_dir)), init_real]) == os.path.realpath(str(prog_dir)), (
            f"Initial server output_path escaped category dir: {initial_server_out}"
        )
        expected_safe = prog_dir / "autorun_evil.exe"
        assert expected_safe.is_file()
        assert expected_safe.read_bytes() == payload

        # 2. Non-http/https schemes MUST be rejected with 400 and never queued
        before_ids = {t.task_id for t in app.queue.list_tasks()}
        for bad_url in (
            "file:///C:/Windows/win.ini",
            "javascript:alert(document.cookie)",
            "data:text/plain;base64,SGVsbG8=",
            "ftp://ftp.example.org/pub.zip",
        ):
            r_bad = requests.post(
                f"{ipc_url}/api/download",
                headers={"X-JPD-Token": ipc_tok},
                json={"url": bad_url, "title": "stolen.txt"},
                timeout=3,
            )
            assert r_bad.status_code == 400, f"Expected 400 for non-http(s) URL {bad_url!r}, got {r_bad.status_code}"
        after_ids = {t.task_id for t in app.queue.list_tasks()}
        assert after_ids == before_ids
    finally:
        try:
            app.quit_app()
        except Exception:
            pass
        srv.shutdown()
        srv.server_close()


@pytest.mark.timeout(90)
def test_s3c1_hostile_filename_matrix_and_security_warnings(tmp_path):
    """Tests all hostile title payloads from Keputusan Tambahan #2 against the shared sanitizer and security checker."""
    from idm_core.security import resolve_safe_output_path, sanitize_client_filename

    cat_dir = tmp_path / "Downloads" / "Programs"
    cat_dir.mkdir(parents=True)
    cat_real = os.path.realpath(str(cat_dir))

    cases = [
        # (raw_title, url, expected_exact_or_check)
        ("..\\..\\Startup\\x.exe", "https://example.org/a", "x.exe"),
        ("C:\\Windows\\System32\\x.exe", "https://example.org/a", "x.exe"),
        ("C:\\Windows\\x", "https://example.org/a", "x"),
        ("C:autorun.exe", "https://example.org/a", "autorun.exe"),
        ("\\\\server\\share\\x.exe", "https://example.org/a", "x.exe"),
        ("x.exe:zone", "https://example.org/a", "x.exe"),
        ("invoice.pdf.exe:$DATA", "https://example.org/a", "invoice.pdf.exe"),
        ("CON", "https://example.org/file.txt", "_CON.txt"),
        ("NUL.exe", "https://example.org/a", "_NUL.exe"),
        ("LPT1.txt", "https://example.org/a", "_LPT1.txt"),
        ("report_\u202epdf.exe", "https://example.org/a", "report_pdf.exe"),
        ("stealth.exe...", "https://example.org/a", "stealth.exe"),
        ("bad\x00\r\n\x1fname.scr . ", "https://example.org/a", "badname.scr"),
    ]
    for raw_title, url, expected in cases:
        clean = sanitize_client_filename(raw_title, url=url)
        assert clean == expected, f"For {raw_title!r}: expected {expected!r}, got {clean!r}"
        resolved = resolve_safe_output_path(str(cat_dir), clean)
        assert os.path.commonpath([cat_real, os.path.realpath(resolved)]) == cat_real
        assert os.path.dirname(os.path.realpath(resolved)) == cat_real

    # Very long name (> 200 chars) truncated <= 200 while preserving double executable extension (.pdf.exe)
    long_title = "W" * 280 + ".pdf.exe"
    clean_long = sanitize_client_filename(long_title, url="https://example.org/doc")
    assert len(clean_long) <= 200
    assert clean_long.endswith(".pdf.exe")

    # Verify dangerous auto-exec extensions are NEVER hidden and ALWAYS trigger _check_file_security
    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)
    try:
        for risky_name in ("invoice.pdf.exe", "photo.jpg.scr", "evil.bat", "dropper.ps1", "macro.vbs", "link.lnk"):
            clean_r = app._get_clean_title_with_ext("https://example.org/download", risky_name, "Dokumen")
            assert clean_r.endswith(os.path.splitext(risky_name)[1]), f"Dangerous extension hidden: {risky_name} -> {clean_r}"
            is_susp, warn_msg = app._check_file_security(clean_r)
            assert is_susp is True and warn_msg, f"Expected security warning for {clean_r}"
    finally:
        app.quit_app()


@pytest.mark.timeout(60)
def test_s3c1_ntfs_junction_and_symlink_escape_rejected(tmp_path):
    """Proves NTFS junction (mklink /J) and symlink escapes out of category folder are rejected."""
    from idm_core.security import UnsafePathError, resolve_safe_output_path

    cat_dir = tmp_path / "SafeCategory"
    outside_dir = tmp_path / "OutsideSensitive"
    cat_dir.mkdir()
    outside_dir.mkdir()

    if sys.platform == "win32":
        # Create a real NTFS directory junction inside SafeCategory pointing to OutsideSensitive
        junc_inside = cat_dir / "escaped_junction"
        subprocess.check_call(
            ["cmd", "/c", "mklink", "/J", str(junc_inside), str(outside_dir)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            # 1. Trying to use a junction folder itself or sub-path escaping SafeCategory must raise UnsafePathError
            with pytest.raises(UnsafePathError):
                resolve_safe_output_path(str(cat_dir), "escaped_junction\\payload.exe")
            with pytest.raises(UnsafePathError):
                resolve_safe_output_path(str(junc_inside), "payload.exe", trusted_root=str(cat_dir))
            # Even colliding filename with an existing junction/reparse point inside cat_dir must be rejected!
            with pytest.raises(UnsafePathError):
                resolve_safe_output_path(str(cat_dir), "escaped_junction")
        finally:
            subprocess.call(["cmd", "/c", "rmdir", str(junc_inside)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Also test file symlink if OS allows creating symlinks without elevation
    sym_target = outside_dir / "secret_target.txt"
    sym_target.write_bytes(b"ORIGINAL")
    sym_link = cat_dir / "link_out.txt"
    created_sym = False
    try:
        os.symlink(str(sym_target), str(sym_link))
        created_sym = True
    except OSError:
        created_sym = False
    if created_sym:
        with pytest.raises(UnsafePathError):
            resolve_safe_output_path(str(cat_dir), "link_out.txt")
        assert sym_target.read_bytes() == b"ORIGINAL"


@pytest.mark.timeout(60)
def test_s3c1_broker_protocol_cli_and_import_all_enforce_shared_sanitization(tmp_path):
    """Verifies NativeMessageBroker, justpressdownload:// parser, CLI, and import_from_text_file all block traversal & bad schemes."""
    cat_dir = tmp_path / "CatGeneral"
    startup_dir = tmp_path / "SimulatedStartup"
    cat_dir.mkdir()
    startup_dir.mkdir()
    for cat in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat, str(cat_dir))

    # 1. NativeMessageBroker ignores client directory path in 'output' and rejects non-http(s) URLs
    q = DownloadQueue()
    broker = NativeMessageBroker()
    r_bad = broker.handle_command({"action": "download", "url": "file:///C:/Windows/win.ini", "output": "win.ini"}, queue=q)
    assert r_bad["status"] == "error"
    assert q.list_tasks() == []

    r_trav = broker.handle_command(
        {
            "action": "download",
            "url": "https://cdn.example.org/installer.exe",
            "output": str(startup_dir / "installer.exe"),
            "title": "..\\SimulatedStartup\\installer.exe",
        },
        queue=q,
    )
    assert r_trav["status"] == "ok"
    t_b = q.get_task(r_trav["taskId"])
    assert os.path.dirname(os.path.realpath(t_b.output_path)) == os.path.realpath(str(cat_dir))
    assert os.path.basename(t_b.output_path) == "installer.exe"

    # 2. justpressdownload:// protocol parser rejects non-http(s) URLs & sanitizes traversal titles
    from idm_core.security import InvalidDownloadUrlError, parse_protocol_invocation

    with pytest.raises(InvalidDownloadUrlError):
        parse_protocol_invocation("justpressdownload://download?url=file:///C:/Windows/win.ini&title=win.ini")

    p_url, p_title, _ = parse_protocol_invocation(
        "justpressdownload://download?url=https%3A%2F%2Fexample.org%2Fp.exe&title=..%5C..%5CStartup%5Cp.exe"
    )
    assert p_url == "https://example.org/p.exe"
    assert p_title == "p.exe"

    # 3. CLI default_filename_from_url & handle_download reject bad schemes and traversal
    assert default_filename_from_url("https://example.org/..%5C..%5CStartup%5Cevil.exe") == "evil.exe"
    assert handle_download("file:///C:/Windows/win.ini", str(cat_dir / "out.txt"), 1) == 1

    # 3. import_from_text_file sanitizes encoded traversal in URL path and skips non-http(s) lines like 'http_evil'
    srv, payload = _start_payload_server()
    p_port = srv.server_address[1]
    txt_list = tmp_path / "links.txt"
    txt_list.write_text(
        f"http_not_a_valid_scheme://evil\n"
        f"javascript:alert(1)\n"
        f"http://127.0.0.1:{p_port}/..%5C..%5CSimulatedStartup%5Cimported.exe\n",
        encoding="utf-8",
    )
    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)
    try:
        app.import_from_text_file(str(txt_list))
        tasks = app.queue.list_tasks()
        assert len(tasks) == 1
        assert os.path.dirname(os.path.realpath(tasks[0].output_path)) == os.path.realpath(str(cat_dir))
        assert os.path.basename(tasks[0].output_path) == "imported.exe"
        assert _pump_until(app, lambda: tasks[0].status == TaskStatus.COMPLETED, timeout_s=15.0)
        assert list(startup_dir.iterdir()) == []
    finally:
        app.quit_app()
        srv.shutdown()
        srv.server_close()
