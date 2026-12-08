"""Single-source browser extension ID allowlist for Native Messaging manifests, Loopback IPC Server, and Tests."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
from typing import Any

_CHROMIUM_ID_RE = re.compile(r"^[a-p]{32}$")
_FIREFOX_UUID_ID_RE = re.compile(
    r"^\{[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}$",
    re.IGNORECASE,
)
_MOZ_UUID_ORIGIN_RE = re.compile(
    r"^moz-extension://[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/?$",
    re.IGNORECASE,
)


def _locate_allowlist_file() -> str:
    candidates: list[str] = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.append(os.path.join(exe_dir, "manifests", "extension_allowlist.json"))
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, "manifests", "extension_allowlist.json"))
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(os.path.dirname(here))
    candidates.append(os.path.join(repo_root, "manifests", "extension_allowlist.json"))
    candidates.append(os.path.abspath(os.path.join("manifests", "extension_allowlist.json")))

    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError(f"extension_allowlist.json not found in {candidates}")


def derive_chromium_extension_id_from_key(public_key_b64: str) -> str:
    """Computes Chromium's deterministic 32-char `a-p` extension ID from a Base64 SPKI DER public key."""
    der_bytes = base64.b64decode(public_key_b64.strip())
    digest_hex = hashlib.sha256(der_bytes).hexdigest()[:32]
    return "".join(chr(ord("a") + int(ch, 16)) for ch in digest_hex)


def load_extension_allowlist() -> dict[str, Any]:
    path = _locate_allowlist_file()
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    pub_key = str(data.get("chromium_sideload_public_key") or "").strip()
    chrom_map = data.get("chromium_ids") or {}
    sideload_id = str(chrom_map.get("sideload_fixed_key") or "").strip().lower()
    if pub_key and sideload_id:
        derived = derive_chromium_extension_id_from_key(pub_key)
        if derived != sideload_id:
            raise ValueError(
                f"extension_allowlist.json mismatch: sideload_fixed_key={sideload_id!r} != derived={derived!r}"
            )
    return data


def get_allowed_chromium_extension_ids() -> frozenset[str]:
    data = load_extension_allowlist()
    raw_ids = data.get("chromium_ids") or {}
    valid: set[str] = set()
    if isinstance(raw_ids, dict):
        values = raw_ids.values()
    elif isinstance(raw_ids, list):
        values = raw_ids
    else:
        values = ()
    for val in values:
        cid = str(val or "").strip().lower()
        if cid and _CHROMIUM_ID_RE.match(cid):
            valid.add(cid)
    return frozenset(valid)


def get_allowed_chromium_origins(*, trailing_slash: bool = True) -> list[str]:
    suffix = "/" if trailing_slash else ""
    return [f"chrome-extension://{cid}{suffix}" for cid in sorted(get_allowed_chromium_extension_ids())]


def get_allowed_firefox_extension_ids() -> frozenset[str]:
    # Single-source Firefox Gecko IDs managed in `manifests/extension_allowlist.json`.
    data = load_extension_allowlist()
    raw = data.get("firefox_gecko_ids") or []
    return frozenset(str(x).strip().lower() for x in raw if str(x).strip())


def is_valid_moz_extension_origin(origin: str) -> bool:
    return bool(_MOZ_UUID_ORIGIN_RE.match((origin or "").strip()))


def verify_native_caller_args(argv: list[str]) -> tuple[bool, str, str]:
    """Validates Native Messaging command-line arguments passed by Chromium or Firefox.

    Returns `(allowed, caller_family, caller_id_or_reason)`:
    - Chromium passes `chrome-extension://<32-char-id>/` in `argv[1:]`.
    - Firefox on Windows passes `<manifest.moz.json>` and `<gecko-id>` in `argv[1:]`.
    """
    args = [str(a or "").strip() for a in (argv[1:] if len(argv) > 1 else []) if str(a or "").strip()]
    if not args:
        return False, "none", "missing native messaging caller origin argument"

    allowed_chrom = get_allowed_chromium_extension_ids()
    allowed_moz = get_allowed_firefox_extension_ids()

    for arg in args:
        low = arg.lower()
        if low.startswith("chrome-extension://"):
            ext_id = low.split("chrome-extension://", 1)[1].split("/", 1)[0].strip()
            if ext_id in allowed_chrom:
                return True, "chromium", ext_id
            return False, "chromium", f"unallowlisted chromium extension id: {ext_id}"

    for arg in args:
        low = arg.lower()
        is_moz_id = (
            ("@" in low and os.path.sep not in low and not low.endswith(".json"))
            or bool(_FIREFOX_UUID_ID_RE.match(low))
        )
        if is_moz_id:
            if low in allowed_moz:
                return True, "firefox", low
            return False, "firefox", f"unallowlisted firefox extension id: {low}"

    # Firefox fallback when only manifest path is supplied in argv[1]
    for arg in args:
        if arg.lower().endswith(".moz.json") and os.path.isfile(arg):
            try:
                with open(arg, "r", encoding="utf-8") as fh:
                    mdata = json.load(fh)
                m_exts = {str(x).strip().lower() for x in (mdata.get("allowed_extensions") or [])}
                if m_exts and m_exts.issubset(allowed_moz):
                    return True, "firefox", next(iter(m_exts))
            except Exception:
                pass
            return False, "firefox", "unverified firefox manifest argument"

    return False, "unknown", "unrecognized native messaging caller arguments"
