"""CLI to build all 4 multi-browser Just Press Download extension packages from `extension/`."""

from __future__ import annotations

import argparse
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from jpd_core.extension_packager import build_all_extension_packages
from jpd_core.rules import sync_extension_default_rules
from jpd_core.security import sync_extension_security_rules


def _sync_source_background_rules() -> None:
    bg_path = os.path.join(REPO_ROOT, "extension", "background.js")
    if not os.path.isfile(bg_path):
        return
    with open(bg_path, "r", encoding="utf-8") as fh:
        raw = fh.read()
    synced = sync_extension_default_rules(sync_extension_security_rules(raw))
    if synced != raw:
        with open(bg_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(synced)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Chromium MV3 & Firefox MV3 extension packages.")
    parser.add_argument(
        "--out-dir",
        default=os.path.join(REPO_ROOT, "dist"),
        help="Destination root directory (default: dist/)",
    )
    parser.add_argument(
        "--no-zip",
        action="store_true",
        help="Skip generating .zip archives alongside unpacked directories",
    )
    args = parser.parse_args(argv)

    _sync_source_background_rules()
    built = build_all_extension_packages(args.out_dir, create_zips=not args.no_zip)
    for name, info in built.items():
        id_label = info["derived_chromium_id"] or info["gecko_id"] or "(store-assigned)"
        zip_note = f" | zip: {info['zip']}" if info["zip"] else ""
        print(f"[OK] {name} v{info['version']} [{info['target']}/{info['edition']}] id={id_label} -> {info['dir']}{zip_note}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
