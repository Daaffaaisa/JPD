"""JustPressDownload (JPD) - Standalone Desktop Application Entry Point."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import urllib.request

# Guarantee working directory is always the application folder (vital when started at boot or by browser)
if getattr(sys, "frozen", False):
    app_dir = os.path.dirname(os.path.abspath(sys.executable))
else:
    app_dir = os.path.dirname(os.path.abspath(__file__))
if os.path.exists(app_dir):
    try:
        os.chdir(app_dir)
    except Exception:
        pass

# Ensure src is on python path when running from source or frozen
src_dir = os.path.join(app_dir, "src")
if os.path.exists(src_dir) and src_dir not in sys.path:
    sys.path.insert(0, src_dir)

# Enable Per-Monitor V2 High-DPI Awareness on Windows (native HD rendering on 2K/4K)
if sys.platform == "win32":
    import ctypes

    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

from jpd_core.browser_ident import (
    check_local_server_ownership,
    detect_caller_browser,
    get_server_proof_key_hex,
    is_browser_enabled_in_settings,
    issue_ipc_token,
)
from jpd_core.extension_allowlist import verify_native_caller_args
from jpd_core.security import (
    InvalidDownloadUrlError,
    UnsafePathError,
    parse_protocol_argv,
    parse_protocol_invocation,
    sanitize_client_filename,
    validate_download_url,
)
from jpd_gui.app import main

MAX_NATIVE_MESSAGE_BYTES = 1_048_576


def _write_native_reply(msg: dict) -> None:
    try:
        resp = json.dumps(msg).encode("utf-8")
        sys.stdout.buffer.write(struct.pack("<I", len(resp)))
        sys.stdout.buffer.write(resp)
        sys.stdout.buffer.flush()
    except Exception:
        pass


def handle_native_messaging() -> None:
    """Handles Chromium/Firefox Native Messaging invocations with 1 MB cap, allowlist, and browser chip checks."""
    ok_caller, caller_family, caller_reason = verify_native_caller_args(sys.argv)
    if not ok_caller:
        _write_native_reply({"status": "error", "code": "forbidden_caller", "error": caller_reason})
        sys.exit(0)

    try:
        raw_len = sys.stdin.buffer.read(4)
        if len(raw_len) < 4:
            return
        msg_len = struct.unpack("<I", raw_len)[0]
        if msg_len == 0 or msg_len > MAX_NATIVE_MESSAGE_BYTES:
            _write_native_reply(
                {
                    "status": "error",
                    "code": "message_too_large",
                    "error": f"Native message exceeds {MAX_NATIVE_MESSAGE_BYTES} bytes",
                }
            )
            sys.exit(0)
        raw_body = sys.stdin.buffer.read(msg_len)
        if len(raw_body) < msg_len:
            return
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        _write_native_reply({"status": "error", "code": "invalid_json", "error": "Malformed native message"})
        sys.exit(0)

    if not isinstance(payload, dict):
        _write_native_reply({"status": "error", "code": "invalid_json", "error": "Payload must be an object"})
        sys.exit(0)

    browser_key = detect_caller_browser(caller_family)
    if not is_browser_enabled_in_settings(browser_key):
        _write_native_reply(
            {
                "status": "error",
                "code": "browser_disabled",
                "browser": browser_key,
                "error": f"Browser integration for '{browser_key}' is disabled in Just Press Download Settings",
            }
        )
        sys.exit(0)

    ipc_token = issue_ipc_token(browser_key)
    proof_key = get_server_proof_key_hex()
    try:
        ipc_port = int(os.environ.get("JPD_IPC_PORT") or 19900)
    except ValueError:
        ipc_port = 19900
    action = str(payload.get("action") or "download").strip().lower()

    if action in ("ping", "get_token"):
        _write_native_reply(
            {
                "status": "ok",
                "message": "pong",
                "token": ipc_token,
                "proofKey": proof_key,
                "browser": browser_key,
                "port": ipc_port,
            }
        )
        sys.exit(0)

    if action != "download":
        _write_native_reply({"status": "error", "code": "unknown_action", "error": f"Unknown action: {action}"})
        sys.exit(0)

    try:
        clean_url = validate_download_url(payload.get("url"))
    except InvalidDownloadUrlError as exc:
        _write_native_reply({"status": "error", "error": str(exc)})
        sys.exit(0)

    raw_title = payload.get("title")
    clean_title = sanitize_client_filename(raw_title, url=clean_url) if raw_title else ""
    raw_ref = payload.get("referer") or ""
    clean_ref = ""
    if raw_ref:
        try:
            clean_ref = validate_download_url(raw_ref)
        except InvalidDownloadUrlError:
            clean_ref = ""

    clean_payload = dict(payload)
    clean_payload.pop("folder", None)
    clean_payload["url"] = clean_url
    clean_payload["title"] = clean_title

    verified_srv, occupied_by_impostor = check_local_server_ownership(port=ipc_port, timeout_s=0.5)
    if occupied_by_impostor:
        _write_native_reply(
            {
                "status": "error",
                "code": "port_in_use_untrusted",
                "error": f"Port {ipc_port} is in use by another program; refusing to forward credentials.",
            }
        )
        sys.exit(0)

    _write_native_reply(
        {
            "status": "ok",
            "message": "Dispatched to JPD",
            "token": ipc_token,
            "proofKey": proof_key,
            "browser": browser_key,
        }
    )

    dispatched = False
    if verified_srv:
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{ipc_port}/api/download",
                data=json.dumps(clean_payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-JPD-Token": ipc_token,
                },
            )
            with urllib.request.urlopen(req, timeout=1.0) as r:
                if r.status == 200:
                    dispatched = True
        except Exception:
            dispatched = False

    if not dispatched and os.environ.get("JPD_SKIP_AUTO_LAUNCH") != "1" and not os.environ.get("PYTEST_CURRENT_TEST"):
        exe_path = sys.executable if getattr(sys, "frozen", False) else os.path.join(app_dir, "JustPressDownload.exe")
        if not os.path.exists(exe_path):
            cmd = [sys.executable, os.path.abspath(__file__)]
        else:
            cmd = [exe_path]

        cmd.extend(["--url", clean_url])
        if clean_title:
            cmd.extend(["--title", clean_title])
        if clean_ref:
            cmd.extend(["--referer", clean_ref])

        detached = 0x00000008 if sys.platform == "win32" else 0
        try:
            subprocess.Popen(cmd, cwd=app_dir, creationflags=detached)
        except Exception:
            pass

    sys.exit(0)


if __name__ == "__main__":
    if any(str(a or "").lstrip().lower().startswith("justpressdownload:") for a in sys.argv[1:]):
        try:
            target_url, target_title, target_referer = parse_protocol_argv(sys.argv)
            sys.argv = [
                sys.argv[0],
                "--from-protocol",
                "--url",
                target_url,
                "--title",
                target_title,
                "--referer",
                target_referer,
            ]
        except (InvalidDownloadUrlError, UnsafePathError):
            sys.exit(1)

    if len(sys.argv) > 1 and ("chrome-extension://" in sys.argv[1] or sys.argv[1].endswith(".json")):
        handle_native_messaging()

    if sys.platform == "win32" and not os.environ.get("PYTEST_CURRENT_TEST"):
        import ctypes

        kernel32 = ctypes.windll.kernel32
        mutex_name = "Local\\JustPressDownload_SingleInstance_Mutex_98712"
        mutex = kernel32.CreateMutexW(None, False, mutex_name)
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            if "--url" in sys.argv:
                try:
                    u_idx = sys.argv.index("--url")
                    u_val = validate_download_url(sys.argv[u_idx + 1] if u_idx + 1 < len(sys.argv) else "")
                    t_val = ""
                    r_val = ""
                    if "--title" in sys.argv:
                        t_idx = sys.argv.index("--title")
                        raw_tv = sys.argv[t_idx + 1] if t_idx + 1 < len(sys.argv) else ""
                        t_val = sanitize_client_filename(raw_tv, url=u_val) if raw_tv else ""
                    if "--referer" in sys.argv:
                        r_idx = sys.argv.index("--referer")
                        raw_rv = sys.argv[r_idx + 1] if r_idx + 1 < len(sys.argv) else ""
                        if raw_rv:
                            try:
                                r_val = validate_download_url(raw_rv)
                            except InvalidDownloadUrlError:
                                r_val = ""
                    ok_own, _ = check_local_server_ownership(port=19900, timeout_s=0.5)
                    if ok_own:
                        cli_token = issue_ipc_token("local_cli")
                        is_proto = "--from-protocol" in sys.argv
                        req = urllib.request.Request(
                            "http://127.0.0.1:19900/api/download",
                            data=json.dumps(
                                {
                                    "url": u_val,
                                    "title": t_val,
                                    "referer": r_val,
                                    "auto_start": False,
                                    "from_protocol": is_proto,
                                }
                            ).encode("utf-8"),
                            headers={
                                "Content-Type": "application/json",
                                "X-JPD-Token": cli_token,
                            },
                        )
                        urllib.request.urlopen(req, timeout=1.0)
                except Exception:
                    pass
                sys.exit(0)

            user32 = ctypes.windll.user32
            hwnd = user32.FindWindowW(None, "Just Press Download")
            if not hwnd:
                hwnd = user32.FindWindowW(None, "JustPressDownload (JPD)")
            if hwnd:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
            sys.exit(0)
    main()
