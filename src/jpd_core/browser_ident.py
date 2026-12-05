"""Parent-process browser identification, per-install IPC secret ACLs, and HMAC per-browser tokens."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

IPC_SECRET_FILENAME = "ipc_secret.key"
TOKEN_VERSION = "v1"

VALID_TOKEN_BROWSERS: frozenset[str] = frozenset(
    {
        "chrome",
        "edge",
        "firefox",
        "opera",
        "brave",
        "other_chromium",
        "unknown",
        "local_cli",
    }
)

# Transparent OS/shell launcher processes skipped while walking up the parent-process tree.
INTERMEDIATE_LAUNCHER_EXES: frozenset[str] = frozenset(
    {
        "cmd.exe",
        "conhost.exe",
        "powershell.exe",
        "pwsh.exe",
        "openconsole.exe",
        "wt.exe",
        "python.exe",
        "pythonw.exe",
        "py.exe",
        "justpressdownloadhost.exe",
        "justpressdownload.exe",
    }
)

BROWSER_EXE_TO_KEY: dict[str, str] = {
    "chrome.exe": "chrome",
    "msedge.exe": "edge",
    "msedgewebview2.exe": "edge",
    "brave.exe": "brave",
    "opera.exe": "opera",
    "opera_gx.exe": "opera",
    "firefox.exe": "firefox",
    "waterfox.exe": "firefox",
    "librewolf.exe": "firefox",
    "zen.exe": "firefox",
    "vivaldi.exe": "other_chromium",
    "arc.exe": "other_chromium",
    "chromium.exe": "other_chromium",
    "thorium.exe": "other_chromium",
    "iridium.exe": "other_chromium",
}

_SECRET_LOCK = threading.Lock()
_CACHED_SECRET: Optional[tuple[str, bytes]] = None


def classify_process_chain(image_paths: Iterable[str]) -> str:
    """Maps an ordered `[parent, grandparent, ...]` process image list to a canonical browser key.

    Skips transparent intermediate console/script wrappers (`cmd.exe`, `conhost.exe`, etc.).
    Falls back to `'unknown'` if no known browser image is found in the chain.
    """
    for raw_path in image_paths:
        if not raw_path:
            continue
        exe_name = os.path.basename(str(raw_path).strip().strip('"')).lower()
        if not exe_name:
            continue
        if exe_name in INTERMEDIATE_LAUNCHER_EXES:
            continue
        mapped = BROWSER_EXE_TO_KEY.get(exe_name)
        if mapped:
            return mapped
        # First non-wrapper ancestor is an unrecognized binary -> stop walking and classify as unknown
        return "unknown"
    return "unknown"


def get_parent_process_image_chain(start_pid: Optional[int] = None, max_hops: int = 5) -> list[str]:
    """Walks the Windows parent-process tree via Toolhelp32 + `QueryFullProcessImageNameW`."""
    if sys.platform != "win32":
        return []

    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    proc_table: dict[int, tuple[int, str]] = {}
    h_snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not h_snap or h_snap == INVALID_HANDLE_VALUE:
        return []

    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = bool(kernel32.Process32FirstW(h_snap, ctypes.byref(pe)))
        while ok:
            proc_table[int(pe.th32ProcessID)] = (int(pe.th32ParentProcessID), str(pe.szExeFile))
            ok = bool(kernel32.Process32NextW(h_snap, ctypes.byref(pe)))
    finally:
        kernel32.CloseHandle(h_snap)

    def _query_full_image(target_pid: int, fallback_exe: str) -> str:
        h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, target_pid)
        if h_proc:
            try:
                buf_len = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_len)):
                    return str(buf.value)
            finally:
                kernel32.CloseHandle(h_proc)
        return fallback_exe

    cur_pid = int(os.getpid() if start_pid is None else start_pid)
    visited: set[int] = {cur_pid}
    chain: list[str] = []

    for _ in range(max_hops):
        entry = proc_table.get(cur_pid)
        if not entry:
            break
        ppid, _ = entry
        if ppid <= 0 or ppid in visited:
            break
        visited.add(ppid)
        parent_entry = proc_table.get(ppid)
        if not parent_entry:
            break
        _, parent_exe = parent_entry
        chain.append(_query_full_image(ppid, parent_exe))
        cur_pid = ppid

    return chain


def detect_caller_browser(caller_family: str = "") -> str:
    """Identifies the invoking browser from its OS parent-process image chain (never User-Agent)."""
    chain = get_parent_process_image_chain()
    detected = classify_process_chain(chain)
    if detected == "unknown" and caller_family == "firefox":
        return "firefox"
    return detected


def _restrict_file_acl_current_user(file_path: str) -> None:
    if sys.platform != "win32":
        try:
            os.chmod(file_path, 0o600)
        except OSError:
            pass
        return
    username = os.environ.get("USERNAME") or ""
    userdomain = os.environ.get("USERDOMAIN") or ""
    trustee = f"{userdomain}\\{username}" if (userdomain and username) else username
    if not trustee:
        return
    try:
        subprocess.run(
            [
                "icacls",
                os.path.abspath(file_path),
                "/inheritance:r",
                "/grant:r",
                f"{trustee}:(R,W)",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except Exception:
        pass


def get_ipc_secret_path() -> str:
    from jpd_gui.settings import get_default_app_data_dir

    return os.path.join(get_default_app_data_dir(), IPC_SECRET_FILENAME)


def get_or_create_ipc_secret() -> bytes:
    """Loads or atomically generates the 256-bit per-installation IPC HMAC secret."""
    global _CACHED_SECRET
    secret_path = os.path.abspath(get_ipc_secret_path())
    norm_path = os.path.normcase(secret_path)

    with _SECRET_LOCK:
        if _CACHED_SECRET is not None and _CACHED_SECRET[0] == norm_path and os.path.isfile(secret_path):
            return _CACHED_SECRET[1]

        if os.path.isfile(secret_path):
            try:
                with open(secret_path, "rb") as _fh:
                    raw = _fh.read().strip()
                if len(raw) >= 32:
                    _CACHED_SECRET = (norm_path, raw)
                    return raw
            except OSError:
                pass

        os.makedirs(os.path.dirname(secret_path), exist_ok=True)
        fresh = secrets.token_urlsafe(32).encode("ascii")
        tmp_path = f"{secret_path}.tmp_{os.getpid()}_{threading.get_ident()}"
        try:
            with open(tmp_path, "wb") as fh:
                fh.write(fresh)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            _restrict_file_acl_current_user(tmp_path)
            os.replace(tmp_path, secret_path)
            _restrict_file_acl_current_user(secret_path)
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

        _CACHED_SECRET = (norm_path, fresh)
        return fresh


def issue_ipc_token(browser: str) -> str:
    """Issues an HMAC-SHA256 authenticated IPC token bound to `browser`."""
    bkey = (browser or "unknown").strip().lower()
    if bkey not in VALID_TOKEN_BROWSERS:
        bkey = "unknown"
    ts_hex = format(int(time.time()), "x")
    secret = get_or_create_ipc_secret()
    msg = f"jpd-ipc-{TOKEN_VERSION}|{bkey}|{ts_hex}".encode("ascii")
    mac = base64.urlsafe_b64encode(hmac.new(secret, msg, hashlib.sha256).digest()).decode("ascii").rstrip("=")
    return f"{TOKEN_VERSION}.{bkey}.{ts_hex}.{mac}"


def verify_ipc_token(token: str) -> tuple[bool, str, str]:
    """Verifies an `X-JPD-Token` header in constant time via `hmac.compare_digest`."""
    raw = (token or "").strip()
    if not raw or len(raw) > 256:
        return False, "", "missing_or_oversized_token"
    parts = raw.split(".")
    if len(parts) != 4:
        return False, "", "malformed_token"
    ver, bkey, ts_hex, mac_given = parts
    if ver != TOKEN_VERSION or bkey not in VALID_TOKEN_BROWSERS:
        return False, "", "invalid_token_claims"
    try:
        int(ts_hex, 16)
    except ValueError:
        return False, "", "invalid_token_timestamp"

    secret = get_or_create_ipc_secret()
    msg = f"jpd-ipc-{TOKEN_VERSION}|{bkey}|{ts_hex}".encode("ascii")
    expected_mac = (
        base64.urlsafe_b64encode(hmac.new(secret, msg, hashlib.sha256).digest()).decode("ascii").rstrip("=")
    )
    if not hmac.compare_digest(mac_given.encode("ascii", errors="ignore"), expected_mac.encode("ascii")):
        return False, "", "bad_token_mac"
    return True, bkey, "ok"


def get_server_proof_key_hex() -> str:
    """Derives the 256-bit hex key used exclusively for `/api/ping?nonce=...` server-ownership proofs."""
    secret = get_or_create_ipc_secret()
    return hmac.new(secret, b"jpd-server-proof-v1", hashlib.sha256).hexdigest()


def compute_server_ping_proof(nonce: str, proof_key_hex: Optional[str] = None) -> str:
    """Computes `hex(HMAC-SHA256(proof_key, 'jpd-pong-v1|' + nonce))`."""
    clean_nonce = (nonce or "").strip()
    if not (8 <= len(clean_nonce) <= 128) or not clean_nonce.isalnum():
        raise ValueError("Invalid ping nonce")
    key_bytes = bytes.fromhex(proof_key_hex or get_server_proof_key_hex())
    msg = f"jpd-pong-v1|{clean_nonce}".encode("ascii")
    return hmac.new(key_bytes, msg, hashlib.sha256).hexdigest()


def check_local_server_ownership(port: int = 19900, timeout_s: float = 0.5) -> tuple[bool, bool]:
    """Probes `127.0.0.1:<port>/api/ping?nonce=<random>` without sending any secrets.

    Returns `(verified_our_server, port_occupied_by_other)`:
    - `(True, False)`  -> genuine Just Press Download server holding matching `ipc_secret.key`.
    - `(False, True)`  -> ANOTHER program/impostor is listening on `<port>` and failed HMAC proof!
    - `(False, False)` -> nothing is listening on `<port>` (app is closed).
    """
    import json as _json
    import socket as _socket
    import urllib.request as _ureq

    nonce = secrets.token_hex(16)
    url = f"http://127.0.0.1:{int(port)}/api/ping?nonce={nonce}"
    try:
        req = _ureq.Request(url, method="GET")
        with _ureq.urlopen(req, timeout=timeout_s) as resp:
            if not hasattr(resp, "read"):
                return False, False
            if getattr(resp, "status", 200) != 200:
                return False, True
            raw = resp.read(8192)
    except ConnectionRefusedError:
        return False, False
    except OSError as exc:
        # Check if TCP port is actually open (e.g. non-HTTP service or HTTP 4xx/5xx HTTPError)
        if hasattr(exc, "code"):
            return False, True
        try:
            with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as s:
                s.settimeout(0.15)
                if s.connect_ex(("127.0.0.1", int(port))) == 0:
                    return False, True
        except Exception:
            pass
        return False, False

    try:
        data = _json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or data.get("status") != "ok":
            return False, True
        if str(data.get("nonce") or "") != nonce:
            return False, True
        given_proof = str(data.get("proof") or "").strip().lower()
        expected_proof = compute_server_ping_proof(nonce).lower()
        if len(given_proof) == 64 and hmac.compare_digest(given_proof.encode("ascii"), expected_proof.encode("ascii")):
            return True, False
    except Exception:
        pass
    return False, True


def is_browser_enabled_in_settings(browser: str, settings_mgr: Any = None) -> bool:
    """Checks whether `browser` is currently enabled in Settings (`OptionsDialog` chips)."""
    bkey = (browser or "unknown").strip().lower()
    if bkey in ("unknown", "local_cli"):
        return True
    if settings_mgr is None:
        from jpd_gui.settings import settings as settings_mgr
    mgr = settings_mgr
    try:
        bi = mgr.get_browser_integration()
        if isinstance(bi, dict) and bkey in bi:
            return bool(bi[bkey])
    except Exception:
        pass
    return True
