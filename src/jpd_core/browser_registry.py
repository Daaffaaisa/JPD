"""Single-source Windows HKCU Native Messaging host registration manager for Just Press Download.

Manages per-browser HKCU `NativeMessagingHosts\\com.justpressdownload.host` entries safely:
- HKCU only (never touches HKLM / requires admin).
- Canonical manifest path from one single source (`get_canonical_paths`).
- Idempotent register/unregister (no-op when already in desired state).
- Strict ownership check before deleting or overwriting: NEVER deletes or overwrites
  a registry key pointing to another installation/project unless the user explicitly
  confirmed "Use this app" (`overwrite_conflicts`).
- Exports a `.reg` backup before ANY modification or deletion of an existing HKCU key.
- Supports isolated temporary HKCU roots via `registry_root_prefix` or `JPD_REGISTRY_TEST_ROOT`
  for safe, hermetic testing.

Shared-key architecture on Windows:
- `Software\\Google\\Chrome\\NativeMessagingHosts\\com.justpressdownload.host`
    Shared by Google Chrome, Brave, Opera, Vivaldi, Arc, and Chromium for Testing
    (`chrome`, `brave`, `opera`, `other_chromium`). Kept registered while ANY of those
    four switches is enabled; unregistered ONLY when ALL four are disabled (and key
    points to this installation). Per-browser blocking while shared key stays active
    is enforced by `host_app.py` and `LocalDownloadServer` (S3c).
- `Software\\Chromium\\NativeMessagingHosts\\com.justpressdownload.host`
    Additional key for vanilla Chromium (`other_chromium`); also checked by Edge as fallback.
- `Software\\Microsoft\\Edge\\NativeMessagingHosts\\com.justpressdownload.host`
    Dedicated key for Microsoft Edge (`edge`). Note: Edge falls back to Chromium then
    Google\\Chrome if its own key is absent, so runtime blocking in `host_app.py` / server
    enforces `edge=False` even when `chrome=True`.
- `Software\\Mozilla\\NativeMessagingHosts\\com.justpressdownload.host`
    Dedicated key for Mozilla Firefox (`firefox`, using `.moz.json` manifest).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import logging
import os
import subprocess
import sys
from typing import Any, Callable, Iterable, Optional

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows
    winreg = None  # type: ignore

logger = logging.getLogger(__name__)

ACTIVE_HOST = "com.justpressdownload.host"

CHROME_SHARED_KEY = rf"Software\Google\Chrome\NativeMessagingHosts\{ACTIVE_HOST}"
CHROMIUM_KEY = rf"Software\Chromium\NativeMessagingHosts\{ACTIVE_HOST}"
EDGE_KEY = rf"Software\Microsoft\Edge\NativeMessagingHosts\{ACTIVE_HOST}"
FIREFOX_KEY = rf"Software\Mozilla\NativeMessagingHosts\{ACTIVE_HOST}"

# Legacy keys previously written by older scripts — cleaned only if pointing to THIS install
LEGACY_BRAVE_KEYS: tuple[str, ...] = (
    rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{ACTIVE_HOST}",
    rf"Software\BraveSoftware\Brave\NativeMessagingHosts\{ACTIVE_HOST}",
)
LEGACY_VIVALDI_KEY = rf"Software\Vivaldi\NativeMessagingHosts\{ACTIVE_HOST}"

CHROME_SHARED_BROWSERS: tuple[str, ...] = ("chrome", "brave", "opera", "other_chromium")
ALL_BROWSER_KEYS: tuple[str, ...] = ("chrome", "edge", "firefox", "opera", "brave", "other_chromium")

BROWSER_PRIMARY_KEY: dict[str, str] = {
    "chrome": CHROME_SHARED_KEY,
    "brave": CHROME_SHARED_KEY,
    "opera": CHROME_SHARED_KEY,
    "other_chromium": CHROME_SHARED_KEY,
    "edge": EDGE_KEY,
    "firefox": FIREFOX_KEY,
}

BROWSER_MANIFEST_KIND: dict[str, str] = {
    "chrome": "chromium",
    "brave": "chromium",
    "opera": "chromium",
    "other_chromium": "chromium",
    "edge": "chromium",
    "firefox": "firefox",
}

MANAGED_KEY_OWNERS: dict[str, tuple[str, ...]] = {
    CHROME_SHARED_KEY: CHROME_SHARED_BROWSERS,
    CHROMIUM_KEY: ("other_chromium",),
    EDGE_KEY: ("edge",),
    FIREFOX_KEY: ("firefox",),
}

MANAGED_KEY_MANIFEST_KIND: dict[str, str] = {
    CHROME_SHARED_KEY: "chromium",
    CHROMIUM_KEY: "chromium",
    EDGE_KEY: "chromium",
    FIREFOX_KEY: "firefox",
}


@dataclass(frozen=True)
class CanonicalHostPaths:
    install_root: str
    manifests_dir: str
    chromium_manifest: str
    firefox_manifest: str
    host_binary: str


@dataclass(frozen=True)
class BrowserRegStatus:
    browser: str
    status: str  # "registered" | "not_registered" | "conflict"
    enabled: bool
    registry_key: str
    current_value: Optional[str]
    expected_manifest: str
    shared_key: bool


@dataclass
class RegistrationSyncResult:
    registered: list[str] = field(default_factory=list)
    unregistered: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    conflicts: dict[str, str] = field(default_factory=dict)  # full_subkey -> foreign value
    preserved_foreign: dict[str, str] = field(default_factory=dict)  # full_subkey -> foreign value
    backups: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    statuses: dict[str, BrowserRegStatus] = field(default_factory=dict)


def get_canonical_install_root(install_root: Optional[str] = None) -> str:
    """Returns the canonical installation root directory from one single source."""
    if install_root:
        return os.path.abspath(install_root)
    env_override = (os.environ.get("JPD_INSTALL_ROOT") or "").strip()
    if env_override:
        return os.path.abspath(env_override)
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    # Source checkout: <repo>/src/jpd_core/browser_registry.py -> <repo>
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))


def get_canonical_paths(install_root: Optional[str] = None) -> CanonicalHostPaths:
    """Resolves canonical manifest & host binary paths for this installation."""
    root = get_canonical_install_root(install_root)
    manifests_dir = os.path.join(root, "manifests")
    chromium_manifest = os.path.join(manifests_dir, f"{ACTIVE_HOST}.json")
    firefox_manifest = os.path.join(manifests_dir, f"{ACTIVE_HOST}.moz.json")
    host_exe = os.path.join(root, "JustPressDownloadHost.exe")
    gui_exe = os.path.join(root, "JustPressDownload.exe")
    if os.path.isfile(host_exe):
        host_binary = host_exe
    elif os.path.isfile(gui_exe):
        host_binary = gui_exe
    else:
        host_binary = host_exe
    return CanonicalHostPaths(
        install_root=root,
        manifests_dir=manifests_dir,
        chromium_manifest=chromium_manifest,
        firefox_manifest=firefox_manifest,
        host_binary=host_binary,
    )


def normalize_manifest_path(path_value: Optional[str]) -> str:
    """Canonicalizes a manifest path for strict case-insensitive ownership comparison."""
    raw = str(path_value or "").strip().strip('"').strip()
    if not raw:
        return ""
    if raw.startswith("\\\\?\\UNC\\"):
        raw = "\\\\" + raw[8:]
    elif raw.startswith("\\\\?\\"):
        raw = raw[4:]
    try:
        resolved = os.path.realpath(os.path.abspath(raw))
    except OSError:
        resolved = os.path.abspath(raw)
    return os.path.normcase(os.path.normpath(resolved))


def is_canonical_manifest_value(raw_value: Optional[str], expected_manifest: str) -> bool:
    """Returns True ONLY if `raw_value` points to `expected_manifest` of THIS installation."""
    cur_norm = normalize_manifest_path(raw_value)
    exp_norm = normalize_manifest_path(expected_manifest)
    return bool(cur_norm and exp_norm and cur_norm == exp_norm)


def _resolve_root_prefix(registry_root_prefix: Optional[str] = None) -> str:
    raw = registry_root_prefix if registry_root_prefix is not None else os.environ.get("JPD_REGISTRY_TEST_ROOT", "")
    return str(raw or "").strip().strip("\\")


def _qualify_subkey(subkey: str, root_prefix: str) -> str:
    clean = str(subkey or "").strip().strip("\\")
    if not root_prefix:
        return clean
    return f"{root_prefix}\\{clean}"


def _read_hkcu_default(full_subkey: str) -> tuple[bool, Optional[str]]:
    """Reads `(exists, default_value)` for an HKCU subkey."""
    if winreg is None:
        return False, None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, full_subkey, 0, winreg.KEY_READ) as k:
            try:
                val, _ = winreg.QueryValueEx(k, "")
                return True, str(val or "")
            except FileNotFoundError:
                return True, ""
    except FileNotFoundError:
        return False, None
    except OSError:
        return False, None


def _write_hkcu_default(full_subkey: str, value: str) -> None:
    if winreg is None:
        raise RuntimeError("winreg is unavailable on this platform")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, full_subkey) as k:
        winreg.SetValue(k, "", winreg.REG_SZ, str(value))


def _delete_hkcu_key_if_exists(full_subkey: str) -> bool:
    if winreg is None:
        return False
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, full_subkey)
        return True
    except FileNotFoundError:
        return False


def delete_hkcu_tree(full_subkey: str) -> None:
    """Recursively deletes an HKCU subtree (used for test-root cleanup)."""
    if winreg is None:
        return
    clean = str(full_subkey or "").strip().strip("\\")
    if not clean:
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, clean, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            children: list[str] = []
            idx = 0
            while True:
                try:
                    children.append(winreg.EnumKey(k, idx))
                    idx += 1
                except OSError:
                    break
        for child in children:
            delete_hkcu_tree(f"{clean}\\{child}")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, clean)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def export_hkcu_key_backup(full_subkey: str, out_reg_path: str) -> bool:
    """Exports an existing HKCU subkey to a `.reg` file using Windows `reg export`."""
    abs_out = os.path.abspath(out_reg_path)
    os.makedirs(os.path.dirname(abs_out), exist_ok=True)
    if sys.platform != "win32":
        return False
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["reg", "export", f"HKCU\\{full_subkey}", abs_out, "/y"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=creationflags,
        )
        return proc.returncode == 0 and os.path.isfile(abs_out) and os.path.getsize(abs_out) > 0
    except Exception as exc:
        logger.warning("Failed to export HKCU\\%s backup: %s", full_subkey, exc)
        return False


def _default_backup_dir() -> str:
    from jpd_gui.settings import get_registry_backup_dir

    return get_registry_backup_dir()


def _make_backup_path(backup_dir: str, full_subkey: str) -> str:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    parts = [p for p in full_subkey.replace(" ", "_").split("\\") if p]
    short_label = "_".join(parts[-3:]) if len(parts) >= 3 else "_".join(parts)
    short_label = "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in short_label)[-48:]
    digest = hashlib.sha1(full_subkey.encode("utf-8", errors="ignore")).hexdigest()[:8]
    return os.path.join(os.path.abspath(backup_dir), f"nmh_{ts}_{short_label}_{digest}.reg")


def ensure_canonical_manifests(paths: Optional[CanonicalHostPaths] = None) -> CanonicalHostPaths:
    """Idempotently ensures both Chromium and Firefox manifests exist and match canonical paths + allowlist."""
    p = paths or get_canonical_paths()
    from jpd_core.extension_allowlist import (
        get_allowed_chromium_origins,
        get_allowed_firefox_extension_ids,
    )

    os.makedirs(p.manifests_dir, exist_ok=True)
    expected_chromium = {
        "name": ACTIVE_HOST,
        "description": "Just Press Download (JPD) Native Messaging Host",
        "path": os.path.abspath(p.host_binary),
        "type": "stdio",
        "allowed_origins": list(get_allowed_chromium_origins(trailing_slash=True)),
    }
    expected_firefox = {
        "name": ACTIVE_HOST,
        "description": "Just Press Download (JPD) Native Messaging Host for Firefox",
        "path": os.path.abspath(p.host_binary),
        "type": "stdio",
        "allowed_extensions": sorted(get_allowed_firefox_extension_ids()),
    }

    for mpath, expected in ((p.chromium_manifest, expected_chromium), (p.firefox_manifest, expected_firefox)):
        needs_write = True
        if os.path.isfile(mpath):
            try:
                with open(mpath, "r", encoding="utf-8") as fh:
                    cur = json.load(fh)
                if (
                    isinstance(cur, dict)
                    and cur.get("name") == expected["name"]
                    and cur.get("type") == expected["type"]
                    and normalize_manifest_path(cur.get("path")) == normalize_manifest_path(expected["path"])
                    and (
                        ("allowed_origins" in expected and cur.get("allowed_origins") == expected["allowed_origins"])
                        or ("allowed_extensions" in expected and cur.get("allowed_extensions") == expected["allowed_extensions"])
                    )
                ):
                    needs_write = False
            except Exception:
                needs_write = True
        if needs_write:
            tmp_path = f"{mpath}.tmp_{os.getpid()}"
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(expected, fh, indent=2)
                fh.write("\n")
            os.replace(tmp_path, mpath)
    return p


def inspect_browser_registrations(
    browser_integration: Optional[dict[str, bool]] = None,
    *,
    install_root: Optional[str] = None,
    registry_root_prefix: Optional[str] = None,
) -> dict[str, BrowserRegStatus]:
    """Read-only inspection of per-browser HKCU Native Messaging registration state."""
    paths = get_canonical_paths(install_root)
    prefix = _resolve_root_prefix(registry_root_prefix)
    bi = dict(browser_integration or {})

    out: dict[str, BrowserRegStatus] = {}
    for bkey in ALL_BROWSER_KEYS:
        enabled = bool(bi.get(bkey, True if bkey != "opera" else False))
        rel_key = BROWSER_PRIMARY_KEY[bkey]
        full_key = _qualify_subkey(rel_key, prefix)
        m_kind = BROWSER_MANIFEST_KIND[bkey]
        exp_manifest = paths.firefox_manifest if m_kind == "firefox" else paths.chromium_manifest
        is_shared = bkey in CHROME_SHARED_BROWSERS

        exists, cur_val = _read_hkcu_default(full_key)
        manifest_exists = os.path.isfile(exp_manifest)

        # Also check Chromium key conflict for other_chromium
        extra_conflict_val: Optional[str] = None
        if bkey == "other_chromium":
            c_exists, c_val = _read_hkcu_default(_qualify_subkey(CHROMIUM_KEY, prefix))
            if c_exists and not is_canonical_manifest_value(c_val, paths.chromium_manifest):
                extra_conflict_val = c_val

        if exists and not is_canonical_manifest_value(cur_val, exp_manifest):
            status = "conflict"
            shown_val = cur_val
        elif extra_conflict_val is not None:
            status = "conflict"
            shown_val = extra_conflict_val
        elif exists and is_canonical_manifest_value(cur_val, exp_manifest) and manifest_exists:
            if is_shared:
                # For shared Chromium key: show "registered" when this browser is enabled,
                # and "not_registered" when disabled (blocked at runtime by host/server).
                status = "registered" if enabled else "not_registered"
            else:
                status = "registered"
            shown_val = cur_val
        else:
            status = "not_registered"
            shown_val = cur_val

        out[bkey] = BrowserRegStatus(
            browser=bkey,
            status=status,
            enabled=enabled,
            registry_key=rel_key,
            current_value=shown_val,
            expected_manifest=exp_manifest,
            shared_key=is_shared,
        )
    return out


def get_conflicting_keys(
    browser_integration: Optional[dict[str, bool]] = None,
    *,
    install_root: Optional[str] = None,
    registry_root_prefix: Optional[str] = None,
) -> dict[str, dict[str, Any]]:
    """Returns details of every managed HKCU key currently pointing to a foreign manifest path."""
    paths = get_canonical_paths(install_root)
    prefix = _resolve_root_prefix(registry_root_prefix)
    _ = browser_integration
    conflicts: dict[str, dict[str, Any]] = {}
    for rel_key, owners in MANAGED_KEY_OWNERS.items():
        full_key = _qualify_subkey(rel_key, prefix)
        m_kind = MANAGED_KEY_MANIFEST_KIND[rel_key]
        exp_manifest = paths.firefox_manifest if m_kind == "firefox" else paths.chromium_manifest
        exists, cur_val = _read_hkcu_default(full_key)
        if exists and not is_canonical_manifest_value(cur_val, exp_manifest):
            conflicts[rel_key] = {
                "registry_key": rel_key,
                "current_value": cur_val or "",
                "expected_manifest": exp_manifest,
                "browsers": list(owners),
            }
    return conflicts


def sync_browser_registrations(
    browser_integration: dict[str, bool],
    *,
    overwrite_conflicts: Optional[Iterable[str]] = None,
    install_root: Optional[str] = None,
    backup_dir: Optional[str] = None,
    registry_root_prefix: Optional[str] = None,
    export_fn: Optional[Callable[[str, str], bool]] = None,
) -> RegistrationSyncResult:
    """Applies per-browser HKCU Native Messaging registration changes safely and idempotently.

    - Checked browser -> registers its HKCU key to THIS installation's canonical manifest.
    - Unchecked browser -> unregisters its HKCU key ONLY if it points to THIS canonical
      manifest (and for the shared Chrome key, ONLY when ALL 4 Chromium browsers sharing it
      are unchecked).
    - Foreign key (conflict) -> NEVER deleted on uncheck, and NEVER overwritten on check
      unless `overwrite_conflicts` explicitly authorizes it (after user confirmation).
    - Exports a `.reg` backup before modifying or deleting ANY existing HKCU key.
    """
    result = RegistrationSyncResult()
    if winreg is None:
        result.statuses = inspect_browser_registrations(
            browser_integration,
            install_root=install_root,
            registry_root_prefix=registry_root_prefix,
        )
        return result

    paths = get_canonical_paths(install_root)
    prefix = _resolve_root_prefix(registry_root_prefix)
    bdir = os.path.abspath(backup_dir) if backup_dir else _default_backup_dir()
    exporter = export_fn or export_hkcu_key_backup
    overwrite_set = {str(x).strip().lower() for x in (overwrite_conflicts or ())}

    bi = {k: bool(browser_integration.get(k, False)) for k in ALL_BROWSER_KEYS}

    # Ensure canonical manifests exist on disk if any browser is enabled
    if any(bi.values()):
        try:
            ensure_canonical_manifests(paths)
        except Exception as exc:
            result.errors.append(f"manifest_error: {exc}")

    def _is_overwrite_authorized(rel_key: str, owners: tuple[str, ...]) -> bool:
        if not overwrite_set:
            return False
        if "*" in overwrite_set or rel_key.lower() in overwrite_set:
            return True
        return any(owner in overwrite_set for owner in owners)

    for rel_key, owners in MANAGED_KEY_OWNERS.items():
        full_key = _qualify_subkey(rel_key, prefix)
        m_kind = MANAGED_KEY_MANIFEST_KIND[rel_key]
        exp_manifest = paths.firefox_manifest if m_kind == "firefox" else paths.chromium_manifest
        should_register = any(bi.get(owner, False) for owner in owners)

        exists, cur_val = _read_hkcu_default(full_key)
        matches_ours = bool(exists and is_canonical_manifest_value(cur_val, exp_manifest))

        if should_register:
            if matches_ours:
                result.unchanged.append(rel_key)
                continue
            if exists and not matches_ours:
                # Foreign key conflict!
                if not _is_overwrite_authorized(rel_key, owners):
                    result.conflicts[rel_key] = cur_val or ""
                    continue
                # User explicitly confirmed "Use this app" -> export .reg backup first!
                reg_file = _make_backup_path(bdir, full_key)
                if not exporter(full_key, reg_file):
                    result.errors.append(f"backup_failed:{rel_key}")
                    result.conflicts[rel_key] = cur_val or ""
                    continue
                result.backups.append(reg_file)
            try:
                _write_hkcu_default(full_key, exp_manifest)
                result.registered.append(rel_key)
            except Exception as exc:
                result.errors.append(f"write_failed:{rel_key}:{exc}")
        else:
            if not exists:
                result.unchanged.append(rel_key)
                continue
            if not matches_ours:
                # Foreign key belonging to another install/project -> NEVER touch!
                result.preserved_foreign[rel_key] = cur_val or ""
                continue
            # Key points to THIS canonical install -> export .reg backup first, then delete!
            reg_file = _make_backup_path(bdir, full_key)
            if not exporter(full_key, reg_file):
                result.errors.append(f"backup_failed:{rel_key}")
                continue
            result.backups.append(reg_file)
            try:
                if _delete_hkcu_key_if_exists(full_key):
                    result.unregistered.append(rel_key)
            except Exception as exc:
                result.errors.append(f"delete_failed:{rel_key}:{exc}")

    # Clean up legacy Brave/Vivaldi keys if their corresponding switch is OFF AND they point to THIS install
    legacy_checks: list[tuple[str, bool]] = []
    for bk in LEGACY_BRAVE_KEYS:
        legacy_checks.append((bk, bi.get("brave", False)))
    legacy_checks.append((LEGACY_VIVALDI_KEY, bi.get("other_chromium", False)))

    for rel_key, keep in legacy_checks:
        if keep:
            continue
        full_key = _qualify_subkey(rel_key, prefix)
        exists, cur_val = _read_hkcu_default(full_key)
        if exists and is_canonical_manifest_value(cur_val, paths.chromium_manifest):
            reg_file = _make_backup_path(bdir, full_key)
            if exporter(full_key, reg_file):
                result.backups.append(reg_file)
                try:
                    if _delete_hkcu_key_if_exists(full_key):
                        result.unregistered.append(rel_key)
                except Exception as exc:
                    result.errors.append(f"delete_failed:{rel_key}:{exc}")

    result.statuses = inspect_browser_registrations(
        bi,
        install_root=install_root,
        registry_root_prefix=registry_root_prefix,
    )
    return result
