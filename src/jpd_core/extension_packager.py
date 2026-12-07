"""Multi-Browser Dual-Edition Extension Packager (Chromium MV3 & Firefox MV3 x Full & Store-Safe).

Single source of truth: `extension/` + `manifests/extension_allowlist.json`.
Generates 4 clean target packages under `dist/`:
- `extension-chromium`       : Full Edition for Chrome, Edge, Brave, Opera, Vivaldi, Arc (fixed key ID)
- `extension-firefox`        : Full Edition for Firefox MV3 (`background.scripts` + `gecko.id`)
- `extension-store-chromium` : Store-Safe Edition for Chrome Web Store / Edge Add-ons / Opera Add-ons
- `extension-store-firefox`  : Store-Safe Edition for Firefox AMO listed submission
"""

from __future__ import annotations

import json
import os
import re
import shutil
from typing import Any
import zipfile

from jpd_core.extension_allowlist import (
    derive_chromium_extension_id_from_key,
    get_allowed_firefox_extension_ids,
    load_extension_allowlist,
)
from jpd_core.rules import sync_extension_default_rules
from jpd_core.security import sync_extension_security_rules

_SNIFFER_BLOCK_RE = re.compile(
    r"// === BEGIN_FULL_EDITION_SNIFFER ===[\s\S]*?// === END_FULL_EDITION_SNIFFER ===\r?\n?",
    re.MULTILINE,
)
_MEDIA_MSG_BLOCK_RE = re.compile(
    r"[ \t]*// === BEGIN_FULL_EDITION_MEDIA_MSG ===[\s\S]*?// === END_FULL_EDITION_MEDIA_MSG ===\r?\n?",
    re.MULTILINE,
)

_OWNED_ICONS = ("icon16.png", "icon32.png", "icon48.png", "icon128.png")
_COMMON_FILES = ("compat.js", "popup.html", "popup.js")


def _default_src_ext_dir() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(os.path.dirname(here))
    return os.path.join(repo_root, "extension")


def _zip_directory(src_dir: str, zip_path: str) -> str:
    abs_src = os.path.abspath(src_dir)
    abs_zip = os.path.abspath(zip_path)
    os.makedirs(os.path.dirname(abs_zip), exist_ok=True)
    files: list[tuple[str, str]] = []
    for root, _dirs, filenames in os.walk(abs_src):
        for fn in filenames:
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, abs_src).replace("\\", "/")
            files.append((rel, full))
    files.sort(key=lambda pair: pair[0])

    with zipfile.ZipFile(abs_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel, full in files:
            zf.write(full, arcname=rel)
    return abs_zip


def build_extension_package(
    out_dir: str,
    *,
    target: str = "chromium",
    edition: str = "full",
    src_ext_dir: str | None = None,
) -> str:
    """Builds a clean target-specific extension package (`target` in chromium|firefox, `edition` in full|store)."""
    norm_target = (target or "").strip().lower()
    norm_edition = (edition or "").strip().lower()
    if norm_target not in ("chromium", "firefox"):
        raise ValueError(f"Unsupported extension target: {target!r} (expected 'chromium' or 'firefox')")
    if norm_edition not in ("full", "store"):
        raise ValueError(f"Unsupported extension edition: {edition!r} (expected 'full' or 'store')")

    abs_src = os.path.abspath(src_ext_dir or _default_src_ext_dir())
    abs_out = os.path.abspath(out_dir)
    if os.path.normcase(abs_src) == os.path.normcase(abs_out):
        raise ValueError("out_dir must not overwrite source extension/ directory")

    if os.path.exists(abs_out):
        shutil.rmtree(abs_out)
    os.makedirs(os.path.join(abs_out, "images"), exist_ok=True)

    # 1. Copy owned icons + shared popup/compat assets
    for icon_name in _OWNED_ICONS:
        shutil.copy2(
            os.path.join(abs_src, "images", icon_name),
            os.path.join(abs_out, "images", icon_name),
        )
    for fname in _COMMON_FILES:
        shutil.copy2(os.path.join(abs_src, fname), os.path.join(abs_out, fname))

    # 2. Prepare background.js (sync single-source security & default rules; copy content.js for Full Edition)
    with open(os.path.join(abs_src, "background.js"), "r", encoding="utf-8") as _bg_fh:
        bg_raw = sync_extension_default_rules(sync_extension_security_rules(_bg_fh.read()))
    if norm_edition == "store":
        bg_out = _SNIFFER_BLOCK_RE.sub("", bg_raw)
        bg_out = _MEDIA_MSG_BLOCK_RE.sub("", bg_out)
    else:
        bg_out = bg_raw
        shutil.copy2(os.path.join(abs_src, "content.js"), os.path.join(abs_out, "content.js"))

    with open(os.path.join(abs_out, "background.js"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(bg_out)

    # 3. Emit target- and edition-specific manifest.json
    with open(os.path.join(abs_src, "manifest.json"), "r", encoding="utf-8") as _mf_fh:
        manifest: dict[str, Any] = json.load(_mf_fh)
    allowlist = load_extension_allowlist()

    if norm_edition == "store":
        manifest.pop("content_scripts", None)
        manifest["description"] = (
            "Companion browser extension for the Just Press Download (JPD) desktop app — "
            "sends file download links to your local app."
        )
        manifest["permissions"] = [
            p for p in manifest.get("permissions", []) if p not in ("webRequest", "cookies")
        ]
        manifest["host_permissions"] = ["http://127.0.0.1:19900/*"]
        manifest["optional_permissions"] = ["cookies"]
        manifest["optional_host_permissions"] = ["http://*/*", "https://*/*"]
    else:
        manifest["host_permissions"] = ["<all_urls>"]
        manifest["optional_permissions"] = ["cookies"]
        manifest.pop("optional_host_permissions", None)
        manifest["content_scripts"] = [
            {
                "matches": ["<all_urls>"],
                "js": ["compat.js", "content.js"],
                "run_at": "document_idle",
            }
        ]

    if norm_target == "firefox":
        manifest.pop("key", None)
        manifest["background"] = {"scripts": ["compat.js", "background.js"]}
        # TODO(firefox-id): ID Firefox ditahan sementara; ubah hanya di manifests/extension_allowlist.json
        gecko_ids = sorted(get_allowed_firefox_extension_ids())
        gecko_id = gecko_ids[0]
        manifest["browser_specific_settings"] = {
            "gecko": {
                "id": gecko_id,
                "strict_min_version": "142.0",
                "data_collection_permissions": {
                    "required": ["browsingActivity", "websiteContent"],
                    "optional": ["authenticationInfo"],
                },
            }
        }
    else:
        manifest.pop("browser_specific_settings", None)
        manifest["background"] = {"service_worker": "background.js"}
        if norm_edition == "store":
            manifest.pop("key", None)
        else:
            pub_key = str(allowlist.get("chromium_sideload_public_key") or "").strip()
            if pub_key:
                manifest["key"] = pub_key

    with open(os.path.join(abs_out, "manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    return abs_out


def build_all_extension_packages(
    dist_root: str,
    *,
    src_ext_dir: str | None = None,
    create_zips: bool = True,
) -> dict[str, dict[str, Any]]:
    """Builds all 4 target packages (Chromium & Firefox x Full & Store-Safe) and optional .zip archives."""
    abs_root = os.path.abspath(dist_root)
    os.makedirs(abs_root, exist_ok=True)
    specs = (
        ("extension-chromium", "chromium", "full"),
        ("extension-firefox", "firefox", "full"),
        ("extension-store-chromium", "chromium", "store"),
        ("extension-store-firefox", "firefox", "store"),
    )
    results: dict[str, dict[str, Any]] = {}
    for pkg_name, target, edition in specs:
        out_dir = os.path.join(abs_root, pkg_name)
        built_dir = build_extension_package(
            out_dir,
            target=target,
            edition=edition,
            src_ext_dir=src_ext_dir,
        )
        zip_path = _zip_directory(built_dir, os.path.join(abs_root, f"{pkg_name}.zip")) if create_zips else None
        with open(os.path.join(built_dir, "manifest.json"), "r", encoding="utf-8") as _bm_fh:
            manifest = json.load(_bm_fh)
        derived_id = (
            derive_chromium_extension_id_from_key(manifest["key"])
            if (target == "chromium" and manifest.get("key"))
            else None
        )
        gecko_id = (
            manifest.get("browser_specific_settings", {}).get("gecko", {}).get("id")
            if target == "firefox"
            else None
        )
        results[pkg_name] = {
            "dir": built_dir,
            "zip": zip_path,
            "target": target,
            "edition": edition,
            "version": manifest.get("version"),
            "derived_chromium_id": derived_id,
            "gecko_id": gecko_id,
        }
    return results


def build_store_safe_extension_package(
    out_dir: str,
    *,
    src_ext_dir: str | None = None,
) -> str:
    """Backward-compatible wrapper: builds the minimal Chromium Store-Safe extension package."""
    return build_extension_package(
        out_dir,
        target="chromium",
        edition="store",
        src_ext_dir=src_ext_dir,
    )
