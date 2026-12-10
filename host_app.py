"""JustPressDownload (JPD) - Dedicated Browser Native Messaging Host.

Console subsystem executable connected to Chromium/Firefox stdio pipe:
- Enforces 1 MB max frame length before reading payload.
- Verifies caller extension ID strictly against single-source `extension_allowlist.json`.
- Identifies invoking browser from OS parent-process image chain (never User-Agent).
- Enforces per-browser Settings chips (`OptionsDialog`) and issues per-browser HMAC tokens.
"""

from __future__ import annotations

import io
import json
import os
import struct
import subprocess
import sys
import urllib.request

MAX_NATIVE_MESSAGE_BYTES = 1_048_576


def _ensure_native_stdio() -> None:
    """Attaches inherited Win32 stdin/stdout pipes when built with --noconsole (SUBSYSTEM:WINDOWS)."""
    if sys.platform != "win32":
        return
    if sys.stdin is not None and getattr(sys.stdin, "buffer", None) is not None and sys.stdout is not None and getattr(sys.stdout, "buffer", None) is not None:
        return
    try:
        import ctypes
        import msvcrt

        k32 = ctypes.WinDLL("kernel32", use_last_error=False)
        k32.GetStdHandle.argtypes = [ctypes.c_int]
        k32.GetStdHandle.restype = ctypes.c_void_p
        invalid_handle = ctypes.c_void_p(-1).value

        if sys.stdin is None or getattr(sys.stdin, "buffer", None) is None:
            h_in = k32.GetStdHandle(-10)  # STD_INPUT_HANDLE
            if h_in and h_in != invalid_handle:
                fd_in = msvcrt.open_osfhandle(h_in, os.O_RDONLY | os.O_BINARY)
                sys.stdin = io.TextIOWrapper(os.fdopen(fd_in, "rb"), encoding="utf-8", errors="replace")

        if sys.stdout is None or getattr(sys.stdout, "buffer", None) is None:
            h_out = k32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            if h_out and h_out != invalid_handle:
                fd_out = msvcrt.open_osfhandle(h_out, os.O_WRONLY | os.O_BINARY)
                sys.stdout = io.TextIOWrapper(os.fdopen(fd_out, "wb"), encoding="utf-8", errors="replace")
    except Exception:
        pass


def _write_native_reply(msg: dict) -> None:
    try:
        resp = json.dumps(msg).encode("utf-8")
        sys.stdout.buffer.write(struct.pack("<I", len(resp)))
        sys.stdout.buffer.write(resp)
        sys.stdout.buffer.flush()
    except Exception:
        pass


def main() -> None:
    _ensure_native_stdio()
    if getattr(sys, "frozen", False):
        base_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))

    src_dir = os.path.join(base_dir, "src")
    if os.path.exists(src_dir) and src_dir not in sys.path:
        sys.path.insert(0, src_dir)

    if any(
        a in ("--installer-apply", "--installer-uninstall", "--installer-quit-running", "--installer-download-ffmpeg")
        for a in sys.argv[1:]
    ):
        from jpd_core.installer_setup import run_installer_cli

        sys.exit(run_installer_cli(sys.argv[1:], default_install_dir=base_dir))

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
        sanitize_client_filename,
        validate_download_url,
    )

    # 1. Verify caller extension ID against single-source allowlist
    ok_caller, caller_family, caller_reason = verify_native_caller_args(sys.argv)
    if not ok_caller:
        _write_native_reply({"status": "error", "code": "forbidden_caller", "error": caller_reason})
        sys.exit(0)

    # 2. Enforce 1 MB message cap BEFORE reading body
    try:
        raw_len = sys.stdin.buffer.read(4)
        if len(raw_len) < 4:
            sys.exit(0)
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
            sys.exit(0)
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        _write_native_reply({"status": "error", "code": "invalid_json", "error": "Malformed native message"})
        sys.exit(0)

    if not isinstance(payload, dict):
        _write_native_reply({"status": "error", "code": "invalid_json", "error": "Payload must be an object"})
        sys.exit(0)

    # 3. Identify invoking browser via parent process image & enforce Settings chip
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
    try:
        from jpd_core.rules import parse_exception_patterns, parse_file_type_patterns
        from jpd_gui.settings import SettingsManager

        _sm = SettingsManager()
        synced_file_types = _sm.get_file_types()
        synced_exceptions = _sm.get_exceptions()
        synced_ft_patterns = parse_file_type_patterns(synced_file_types)
        synced_ex_patterns = parse_exception_patterns(synced_exceptions)
    except Exception:
        synced_file_types = ""
        synced_exceptions = ""
        synced_ft_patterns = []
        synced_ex_patterns = []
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
                "fileTypes": synced_file_types,
                "exceptions": synced_exceptions,
                "fileTypePatterns": synced_ft_patterns,
                "exceptionPatterns": synced_ex_patterns,
            }
        )
        sys.exit(0)

    if action != "download":
        _write_native_reply({"status": "error", "code": "unknown_action", "error": f"Unknown action: {action}"})
        sys.exit(0)

    try:
        clean_url = validate_download_url(payload.get("url"))
    except InvalidDownloadUrlError as exc:
        _write_native_reply({"status": "error", "code": "invalid_url", "error": str(exc)})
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

    # Verify cryptographic server ownership (`/api/ping?nonce=...` HMAC) BEFORE sending any Cookie or URL!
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
            "message": "Host received payload",
            "token": ipc_token,
            "proofKey": proof_key,
            "browser": browser_key,
        }
    )

    from jpd_gui.settings import APP_EXECUTABLE_NAME

    gui_exe = os.path.join(base_dir, APP_EXECUTABLE_NAME)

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
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    dispatched = True
        except Exception:
            dispatched = False

    if not dispatched and os.environ.get("JPD_SKIP_AUTO_LAUNCH") != "1" and not os.environ.get("PYTEST_CURRENT_TEST"):
        if os.path.isfile(gui_exe):
            cmd = [gui_exe, "--url", clean_url]
        else:
            cmd = [sys.executable, os.path.join(base_dir, "main_app.py"), "--url", clean_url]
        if clean_title:
            cmd.extend(["--title", clean_title])
        if clean_ref:
            cmd.extend(["--referer", clean_ref])

        detached = 0x00000008 if sys.platform == "win32" else 0
        try:
            subprocess.Popen(cmd, cwd=base_dir, creationflags=detached)
        except Exception:
            pass

    sys.exit(0)


if __name__ == "__main__":
    main()
