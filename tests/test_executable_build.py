import os
from pathlib import Path
import sys

import pytest

from jpd_gui.settings import (
    APP_EXECUTABLE_NAME,
    APP_RUN_NAME,
    HOST_EXECUTABLE_NAME,
    REG_RUN_KEY,
    get_registry_backup_dir,
    resolve_app_executable,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.local_only
def test_standalone_executable_exists():
    assert APP_EXECUTABLE_NAME == "JustPressDownload.exe"
    assert HOST_EXECUTABLE_NAME == "JustPressDownloadHost.exe"

    target_exe = resolve_app_executable(str(REPO_ROOT))
    assert target_exe is not None and os.path.isfile(target_exe), (
        f"Canonical executable {APP_EXECUTABLE_NAME} must exist"
    )
    assert os.path.basename(target_exe) == APP_EXECUTABLE_NAME

    # Check that file size is reasonable for a bundled app (> 5 MB)
    size_mb = os.path.getsize(target_exe) / (1024 * 1024)
    assert size_mb > 5, f"Executable too small: {size_mb} MB"
    assert os.path.exists("_internal") or os.path.exists("dist/JustPressDownload/_internal")


def test_main_app_entrypoint_exists():
    entry_path = os.path.abspath("main_app.py")
    assert os.path.exists(entry_path)
    with open(entry_path, "r", encoding="utf-8") as f:
        content = f.read()
    assert "from jpd_gui.app import main" in content


@pytest.mark.local_only
@pytest.mark.skipif(sys.platform != "win32", reason="Windows HKCU registry check")
def test_hkcu_registry_entries_point_to_existing_canonical_binaries():
    """Reads actual HKCU protocol, startup Run, and Native Messaging keys and verifies every target file exists."""
    import winreg

    def _extract_exe_from_cmd(cmd: str) -> str:
        s = (cmd or "").strip()
        if s.startswith('"') and '"' in s[1:]:
            return s[1 : s.index('"', 1)]
        return s.split(" ", 1)[0]

    # 1. Protocol handler justpressdownload:// -> canonical JustPressDownload.exe
    proto_sub = r"Software\Classes\justpressdownload\shell\open\command"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, proto_sub, 0, winreg.KEY_READ) as k:
            proto_cmd, _ = winreg.QueryValueEx(k, "")
        proto_exe = _extract_exe_from_cmd(str(proto_cmd))
        assert os.path.isfile(proto_exe), f"Protocol handler target missing on disk: {proto_exe}"
        assert os.path.basename(proto_exe) == APP_EXECUTABLE_NAME, (
            f"Protocol handler must use canonical {APP_EXECUTABLE_NAME}, got {proto_exe}"
        )
    except FileNotFoundError:
        pass

    # 2. Startup Run key (if registered) -> canonical JustPressDownload.exe (never spaced duplicate)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_READ) as k:
            run_cmd, _ = winreg.QueryValueEx(k, APP_RUN_NAME)
        run_exe = _extract_exe_from_cmd(str(run_cmd))
        assert os.path.isfile(run_exe), f"Startup Run target missing on disk: {run_exe}"
        assert os.path.basename(run_exe) == APP_EXECUTABLE_NAME, (
            f"Startup Run key must use canonical {APP_EXECUTABLE_NAME}, got {run_exe}"
        )
    except FileNotFoundError:
        pass

    # 3. Native Messaging Hosts -> existing manifest JSON pointing to existing JustPressDownloadHost.exe
    import json

    for parent_rel in (
        r"Software\Google\Chrome\NativeMessagingHosts",
        r"Software\Microsoft\Edge\NativeMessagingHosts",
        r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
        r"Software\Mozilla\NativeMessagingHosts",
    ):
        sub = rf"{parent_rel}\com.justpressdownload.host"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub, 0, winreg.KEY_READ) as k:
                mpath, _ = winreg.QueryValueEx(k, "")
            assert os.path.isfile(str(mpath)), f"Native host manifest missing: {mpath}"
            with open(str(mpath), "r", encoding="utf-8") as fh:
                mdata = json.load(fh)
            host_bin = str(mdata.get("path") or "")
            assert os.path.isfile(host_bin), f"Native host binary missing: {host_bin}"
            assert os.path.basename(host_bin) in (HOST_EXECUTABLE_NAME, APP_EXECUTABLE_NAME)
        except FileNotFoundError:
            pass

    assert get_registry_backup_dir().endswith(os.path.join("JustPressDownload", "registry_backups"))


def test_no_sandbox_flag_absent_from_production_code_scripts_and_docs():
    """Ensures `--no-sandbox` exists ONLY in test code (never in src/, scripts/, extension/, or docs/)."""
    checked_dirs = ("src", "scripts", "extension", "docs")
    offenders: list[str] = []
    for dname in checked_dirs:
        root = REPO_ROOT / dname
        if not root.is_dir():
            continue
        for fpath in root.rglob("*"):
            if not fpath.is_file():
                continue
            if fpath.suffix.lower() not in (".py", ".js", ".json", ".md", ".html", ".bat", ".ps1"):
                continue
            txt = fpath.read_text(encoding="utf-8", errors="ignore")
            if "--no-sandbox" in txt:
                offenders.append(str(fpath.relative_to(REPO_ROOT)))
    assert offenders == [], f"--no-sandbox must never appear outside tests/: {offenders}"
