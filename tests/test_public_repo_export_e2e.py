"""E2E verification of clean public repository export and post-export scanners."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_exporter():
    script_path = REPO_ROOT / "scripts" / "export_public_repo.py"
    spec = importlib.util.spec_from_file_location("export_public_repo", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["export_public_repo"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_public_repo_export_is_clean_and_passes_all_scanners(tmp_path):
    mod = _load_exporter()
    out_dir = tmp_path / "public_export"
    export_info = mod.export_clean_tree(REPO_ROOT, out_dir)
    scan_info = mod.scan_exported_repo(out_dir)

    assert export_info["exported_count"] > 50
    # Git history, private screenshots, databases, local host manifests, and build dirs MUST be absent
    assert not (out_dir / ".git").exists()
    assert not (out_dir / "screenshots").exists()
    assert not (out_dir / "one-api.db").exists()
    assert not (out_dir / "manifests" / "com.justpressdownload.host.json").exists()
    assert not (out_dir / "manifests" / "com.justpressdownload.host.moz.json").exists()
    assert not (out_dir / "AUDIT.md").exists()
    assert not (out_dir / ".ui-craft").exists()

    # Essential public files MUST exist
    for required in (
        "LICENSE",
        "README.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "THIRD_PARTY_NOTICES.txt",
        ".gitignore",
        ".gitattributes",
        ".github/workflows/ci.yml",
        ".github/workflows/release.yml",
        "manifests/extension_allowlist.json",
        "docs/python_license.txt",
        "scripts/repro_s3b_real_clicks.py",
        "scripts/register_browser.bat",
        "scripts/run_gui.bat",
        "docs/images/main_window.png",
        "docs/images/new_download_info.png",
        "docs/images/new_download_hard.png",
    ):
        assert (out_dir / required).is_file(), f"Missing required public file: {required}"

    # All 4 automated scanners MUST pass with ZERO issues
    assert scan_info["secrets"] == [], f"Secret findings: {scan_info['secrets']}"
    assert scan_info["pii"] == [], f"PII findings: {scan_info['pii']}"
    assert scan_info["third_party_assets"] == [], f"Asset findings: {scan_info['third_party_assets']}"
    assert scan_info["licenses"] == [], f"License findings: {scan_info['licenses']}"
    assert scan_info["passed"] is True


def test_public_repo_scanner_detects_injected_secret_pii_and_tonec_asset(tmp_path):
    """Negative test proving the scanners actually catch real leaks instead of silently passing."""
    mod = _load_exporter()
    out_dir = tmp_path / "dirty_export"
    mod.export_clean_tree(REPO_ROOT, out_dir)

    (out_dir / "leaked.pem").write_text("-----BEGIN " + "RSA PRIVATE KEY-----\nabc\n", encoding="utf-8")
    (out_dir / "docs" / "oops.txt").write_text(
        "contact me at person@" + "gmail.com or F:\\" + "Antigravity Project\\x",
        encoding="utf-8",
    )
    (out_dir / "extension" / "images" / ("logo" + "Tonec.gif")).write_bytes(b"GIF89a")

    scan_info = mod.scan_exported_repo(out_dir)
    assert scan_info["passed"] is False
    assert any(x["kind"] in ("secret_file", "private_key_header") for x in scan_info["secrets"])
    assert any(x["kind"] == "personal_email" for x in scan_info["pii"])
    assert any(x["kind"] == "dev_path_antigravity" for x in scan_info["pii"])
    assert any(x["kind"] == "tonec_asset" for x in scan_info["third_party_assets"])
