"""Export a clean public open-source snapshot of Just Press Download (no git history)
and run automated post-export scanners for secrets, PII, third-party assets, and dependency licenses.

Usage:
    python scripts/export_public_repo.py --out-dir ../just-press-download-public --strict
"""

from __future__ import annotations

import argparse
import fnmatch
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

EXCLUDED_DIR_PREFIXES: tuple[str, ...] = (
    "screenshots/",
    "dist/",
    "build/",
    ".venv/",
    "venv/",
    "_internal/",
    "_app_cache/",
    ".git/",
    ".pytest_cache/",
    ".ui-craft/",
    "registry_backups/",
)

EXCLUDED_EXACT_PATHS: frozenset[str] = frozenset(
    {
        "AUDIT.md",
        "one-api.db",
        "ipc_secret.key",
        "settings.json",
        "tasks.json",
        "manifests/com.justpressdownload.host.json",
        "manifests/com.justpressdownload.host.moz.json",
    }
)

EXCLUDED_GLOBS: tuple[str, ...] = (
    "*.pem",
    "*.key",
    "*.reg",
    "*.db",
    "*.exe",
    "*.spec",
    "*.log",
    "*.pyc",
    "*.pyo",
    "*__pycache__*",
)

FORBIDDEN_TONEC_ASSETS: frozenset[str] = frozenset(
    {
        "logotonec.gif",
        "headtitle.gif",
        "headbkgd.gif",
        "logo16.png",
        "logo16x.png",
        "logo32.png",
        "logo32x.png",
        "logo48.png",
        "logo128.png",
    }
)

APPROVED_IMAGE_ASSET_GLOBS: tuple[str, ...] = (
    "icon.ico",
    "icon.png",
    "extension/images/icon16.png",
    "extension/images/icon32.png",
    "extension/images/icon48.png",
    "extension/images/icon128.png",
    "docs/images/*.png",
)

BINARY_ASSET_EXTS: frozenset[str] = frozenset(
    {".png", ".ico", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ttf", ".otf", ".woff", ".woff2"}
)

TEXT_SKIP_EXTS: frozenset[str] = frozenset(
    {".png", ".ico", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".exe", ".dll", ".pyd", ".db", ".woff", ".woff2", ".ttf"}
)

# Secret regexes (constructed without embedding raw literal prefixes to avoid self-matching)
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_header", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("github_pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{24,}\b")),
    ("github_fine_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("openai_secret_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{24,}\b")),
)

PERSONAL_EMAIL_RE = re.compile(
    r"[A-Za-z0-9._%+-]+@(?:gmail\.com|yahoo\.[A-Za-z.]+|outlook\.com|hotmail\.com|icloud\.com)\b",
    re.IGNORECASE,
)

# Intentional public support contact explicitly approved by the repository maintainer.
APPROVED_PUBLIC_SUPPORT_EMAILS: frozenset[str] = frozenset({"daffakurama1@gmail.com"})


def is_excluded_relpath(rel_posix: str) -> bool:
    norm = rel_posix.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if norm in EXCLUDED_EXACT_PATHS:
        return True
    for pfx in EXCLUDED_DIR_PREFIXES:
        if norm.startswith(pfx):
            return True
    base = norm.rsplit("/", 1)[-1]
    for pat in EXCLUDED_GLOBS:
        if fnmatch.fnmatch(norm.lower(), pat) or fnmatch.fnmatch(base.lower(), pat):
            return True
    return False


def list_tracked_files(src_root: Path) -> list[str]:
    if (src_root / ".git").exists():
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=src_root,
            capture_output=True,
            text=True,
            check=True,
        )
        return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]
    return sorted(
        p.relative_to(src_root).as_posix()
        for p in src_root.rglob("*")
        if p.is_file()
    )


def export_clean_tree(src_root: Path, out_dir: Path) -> dict[str, Any]:
    src_root = src_root.resolve()
    out_dir = out_dir.resolve()
    if out_dir == src_root or src_root in out_dir.parents:
        raise ValueError("out_dir must not be inside or equal to the source repository")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tracked = list_tracked_files(src_root)
    exported: list[str] = []
    excluded: list[str] = []

    for rel in tracked:
        if is_excluded_relpath(rel):
            excluded.append(rel)
            continue
        src_file = src_root / rel
        if not src_file.is_file():
            continue
        dst_file = out_dir / rel
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)
        exported.append(rel)

    return {
        "source_root": str(src_root),
        "out_dir": str(out_dir),
        "exported_count": len(exported),
        "excluded_count": len(excluded),
        "exported_files": sorted(exported),
        "excluded_files": sorted(excluded),
    }


def scan_exported_repo(export_dir: Path) -> dict[str, Any]:
    """Runs automated Secret, PII, Third-Party Asset, and Dependency License scanners."""
    export_dir = export_dir.resolve()
    secret_findings: list[dict[str, str]] = []
    pii_findings: list[dict[str, str]] = []
    asset_findings: list[dict[str, str]] = []
    license_findings: list[dict[str, str]] = []
    asset_inventory: list[str] = []

    # Build dynamic PII detectors from current host environment
    pii_terms: list[tuple[str, re.Pattern[str]]] = [
        ("dev_path_antigravity", re.compile(r"[A-Za-z]:[\\/]+Antigravity\s+Project", re.IGNORECASE)),
        ("dev_path_hermes", re.compile(r"[A-Za-z]:[\\/]+Hermes\s+Project", re.IGNORECASE)),
        ("personal_email", PERSONAL_EMAIL_RE),
    ]
    cur_user = ""
    try:
        cur_user = (os.environ.get("USERNAME") or getpass.getuser() or "").strip()
    except Exception:
        cur_user = ""
    if cur_user and len(cur_user) >= 3 and cur_user.lower() not in ("runner", "runneradmin", "user", "admin", "root", "alice", "bob"):
        pii_terms.append(("os_username_path", re.compile(rf"[\\/]Users[\\/]{re.escape(cur_user)}\b", re.IGNORECASE)))
        pii_terms.append(("os_username_token", re.compile(rf"\b{re.escape(cur_user)}\b", re.IGNORECASE)))

    comp_name = (os.environ.get("COMPUTERNAME") or "").strip()
    if comp_name and len(comp_name) >= 5 and not comp_name.lower().startswith(("fv-az", "win-", "github")):
        pii_terms.append(("computer_name", re.compile(rf"\b{re.escape(comp_name)}\b", re.IGNORECASE)))

    for full_path in sorted(export_dir.rglob("*")):
        if not full_path.is_file():
            continue
        rel = full_path.relative_to(export_dir).as_posix()
        base_low = full_path.name.lower()
        ext_low = full_path.suffix.lower()

        # Check forbidden filenames (secrets / Tonec assets / git dir)
        if rel.startswith(".git/") or rel == ".git":
            secret_findings.append({"file": rel, "kind": "git_history_present", "detail": ".git directory exported"})
        if base_low in ("ipc_secret.key",) or ext_low in (".pem", ".key"):
            secret_findings.append({"file": rel, "kind": "secret_file", "detail": f"Forbidden key file: {rel}"})
        if base_low in FORBIDDEN_TONEC_ASSETS:
            asset_findings.append({"file": rel, "kind": "tonec_asset", "detail": f"Forbidden Tonec asset: {rel}"})

        if ext_low in BINARY_ASSET_EXTS:
            asset_inventory.append(rel)
            if not any(fnmatch.fnmatch(rel, pat) for pat in APPROVED_IMAGE_ASSET_GLOBS):
                asset_findings.append(
                    {"file": rel, "kind": "unapproved_binary_asset", "detail": f"Unlisted binary asset: {rel}"}
                )
            continue

        if ext_low in TEXT_SKIP_EXTS:
            continue

        try:
            text = full_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        # Scan text for secrets (skip scanner's own regex definitions)
        if rel != "scripts/export_public_repo.py":
            for label, pat in SECRET_PATTERNS:
                m = pat.search(text)
                if m:
                    secret_findings.append({"file": rel, "kind": label, "detail": f"Matched {label}"})

        # Scan text for PII (skip uv.lock and scanner self-definitions)
        if rel not in ("uv.lock", "scripts/export_public_repo.py"):
            for label, pat in pii_terms:
                if label == "personal_email":
                    unapproved = [
                        m.group(0)
                        for m in pat.finditer(text)
                        if m.group(0).lower() not in APPROVED_PUBLIC_SUPPORT_EMAILS
                    ]
                    if unapproved:
                        pii_findings.append({"file": rel, "kind": label, "detail": f"Matched {label}"})
                else:
                    m = pat.search(text)
                    if m:
                        pii_findings.append({"file": rel, "kind": label, "detail": f"Matched {label}"})

    # License & notice audit
    lic_path = export_dir / "LICENSE"
    if not lic_path.is_file():
        license_findings.append({"file": "LICENSE", "kind": "missing_license", "detail": "MIT LICENSE file missing"})
    else:
        lic_txt = lic_path.read_text(encoding="utf-8", errors="replace")
        if "MIT License" not in lic_txt:
            license_findings.append({"file": "LICENSE", "kind": "license_mismatch", "detail": "Expected MIT License"})

    notices_path = export_dir / "THIRD_PARTY_NOTICES.txt"
    notices_low = notices_path.read_text(encoding="utf-8", errors="replace").lower() if notices_path.is_file() else ""
    if not notices_path.is_file():
        license_findings.append(
            {"file": "THIRD_PARTY_NOTICES.txt", "kind": "missing_notices", "detail": "THIRD_PARTY_NOTICES.txt missing"}
        )

    pyproject_path = export_dir / "pyproject.toml"
    direct_deps: list[str] = []
    if pyproject_path.is_file():
        py_data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        for raw_dep in py_data.get("project", {}).get("dependencies", []):
            dep_name = re.split(r"[<>=!~;\s\[]+", str(raw_dep).strip(), maxsplit=1)[0].strip()
            if dep_name:
                direct_deps.append(dep_name)
                if dep_name.lower() not in notices_low:
                    license_findings.append(
                        {
                            "file": "THIRD_PARTY_NOTICES.txt",
                            "kind": "undocumented_dependency",
                            "detail": f"Runtime dependency '{dep_name}' not mentioned in THIRD_PARTY_NOTICES.txt",
                        }
                    )
    else:
        license_findings.append({"file": "pyproject.toml", "kind": "missing_pyproject", "detail": "pyproject.toml missing"})

    if "pystray" in notices_low and "lgpl" not in notices_low:
        license_findings.append(
            {"file": "THIRD_PARTY_NOTICES.txt", "kind": "missing_lgpl_notice", "detail": "pystray LGPLv3 obligations missing"}
        )
    if "ffmpeg" not in notices_low:
        license_findings.append(
            {"file": "THIRD_PARTY_NOTICES.txt", "kind": "missing_ffmpeg_notice", "detail": "FFmpeg notice missing"}
        )

    total_issues = len(secret_findings) + len(pii_findings) + len(asset_findings) + len(license_findings)
    return {
        "passed": total_issues == 0,
        "total_issues": total_issues,
        "secrets": secret_findings,
        "pii": pii_findings,
        "third_party_assets": asset_findings,
        "licenses": license_findings,
        "asset_inventory": asset_inventory,
        "direct_dependencies": direct_deps,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export clean public repo tree and run security/PII/license scans.")
    parser.add_argument(
        "--out-dir",
        default=str(REPO_ROOT.parent / "just-press-download-public"),
        help="Target directory for clean exported repository",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any scanner reports an issue",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print full JSON report",
    )
    args = parser.parse_args(argv)

    export_info = export_clean_tree(REPO_ROOT, Path(args.out_dir))
    scan_info = scan_exported_repo(Path(args.out_dir))

    if args.as_json:
        print(json.dumps({"export": export_info, "scan": scan_info}, indent=2))
    else:
        print(
            f"[EXPORT] {export_info['exported_count']} files exported, "
            f"{export_info['excluded_count']} excluded -> {export_info['out_dir']}"
        )
        print(
            f"[SCAN] passed={scan_info['passed']} | "
            f"secrets={len(scan_info['secrets'])} | "
            f"pii={len(scan_info['pii'])} | "
            f"assets={len(scan_info['third_party_assets'])} | "
            f"licenses={len(scan_info['licenses'])}"
        )
        for category in ("secrets", "pii", "third_party_assets", "licenses"):
            for item in scan_info[category]:
                print(f"  [!] {category}: {item['file']} ({item['kind']}) - {item['detail']}")

    if args.strict and not scan_info["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
