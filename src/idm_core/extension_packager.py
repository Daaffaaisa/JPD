"""Dual-Edition Browser Extension Packager (`Full Edition` in `extension/` vs `Store-Safe Edition`).

- `extension/` (Full Edition): used directly via *Load unpacked* / direct GitHub distribution;
  retains `content.js` floating video download button on YouTube, Shorts, TikTok, and general `<video>` players.
- `build_store_safe_extension_package(out_dir)` (Store-Safe Edition): generates a clean Chrome Web Store /
  Edge Add-ons compliant bundle without `content.js`, `content_scripts`, `webRequest`, `<all_urls>`, or
  any streaming/YouTube sniffer code.
"""

from __future__ import annotations

import json
import os
import re
import shutil

_SNIFFER_BLOCK_RE = re.compile(
    r"// === BEGIN_FULL_EDITION_SNIFFER ===[\s\S]*?// === END_FULL_EDITION_SNIFFER ===\r?\n?",
    re.MULTILINE,
)
_MEDIA_MSG_BLOCK_RE = re.compile(
    r"[ \t]*// === BEGIN_FULL_EDITION_MEDIA_MSG ===[\s\S]*?// === END_FULL_EDITION_MEDIA_MSG ===\r?\n?",
    re.MULTILINE,
)


def build_store_safe_extension_package(
    out_dir: str,
    *,
    src_ext_dir: str | None = None,
) -> str:
    """Builds a minimal Store-Safe extension directory ready for Chrome Web Store / Edge Add-ons."""
    if src_ext_dir is None:
        here = os.path.dirname(os.path.abspath(__file__))
        repo_root = os.path.dirname(os.path.dirname(here))
        src_ext_dir = os.path.join(repo_root, "extension")

    abs_src = os.path.abspath(src_ext_dir)
    abs_out = os.path.abspath(out_dir)
    if os.path.normcase(abs_src) == os.path.normcase(abs_out):
        raise ValueError("out_dir must not overwrite source extension/ directory")

    if os.path.exists(abs_out):
        shutil.rmtree(abs_out)
    os.makedirs(os.path.join(abs_out, "images"), exist_ok=True)

    # 1. Copy only owned JPD icons (`icon16/32/48/128.png`) + `popup.html` + `popup.js`
    for icon_name in ("icon16.png", "icon32.png", "icon48.png", "icon128.png"):
        shutil.copy2(
            os.path.join(abs_src, "images", icon_name),
            os.path.join(abs_out, "images", icon_name),
        )
    for fname in ("popup.html", "popup.js"):
        shutil.copy2(os.path.join(abs_src, fname), os.path.join(abs_out, fname))

    # 2. Strip Full-Edition streaming sniffer blocks from `background.js`
    bg_raw = open(os.path.join(abs_src, "background.js"), "r", encoding="utf-8").read()
    bg_store = _SNIFFER_BLOCK_RE.sub("", bg_raw)
    bg_store = _MEDIA_MSG_BLOCK_RE.sub("", bg_store)
    with open(os.path.join(abs_out, "background.js"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(bg_store)

    # 3. Emit minimal Store-Safe `manifest.json` (no `content_scripts`, no `webRequest`, no `<all_urls>`)
    manifest = json.load(open(os.path.join(abs_src, "manifest.json"), "r", encoding="utf-8"))
    manifest.pop("content_scripts", None)
    manifest.pop("key", None)  # Store assigns its own permanent ID; remove dev sideload key for CWS zip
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

    with open(os.path.join(abs_out, "manifest.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, indent=2)
        fh.write("\n")

    return abs_out
