"""End-to-end verification of the Windows Per-User Installer backend and Inno Setup script."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import pytest

from jpd_core.installer_setup import (
    PROTOCOL_SUBKEY,
    _delete_hkcu_tree,
    apply_installer_settings,
    uninstall_installer_registrations,
)
from jpd_gui.settings import APP_EXECUTABLE_NAME, APP_RUN_NAME, HOST_EXECUTABLE_NAME, REG_RUN_KEY, SettingsManager

REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows HKCU registry installer test")
def test_installer_apply_and_clean_uninstall_hermetic(tmp_path, monkeypatch):
    """Applies initial wizard preferences & HKCU keys hermetically, then verifies clean uninstall."""
    import winreg

    cfg_dir = tmp_path / "appdata_jpd"
    install_dir = tmp_path / "install_jpd"
    dl_dir = tmp_path / "MyDownloads"
    install_dir.mkdir(parents=True)
    dl_dir.mkdir(parents=True)
    (install_dir / APP_EXECUTABLE_NAME).write_bytes(b"MZ-fake-gui")
    (install_dir / HOST_EXECUTABLE_NAME).write_bytes(b"MZ-fake-host")

    reg_prefix = f"Software\\JPD_InstallerTest_{uuid.uuid4().hex[:10]}"
    monkeypatch.setenv("JPD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("JPD_DATA_DIR", str(cfg_dir))
    monkeypatch.setenv("JPD_REGISTRY_TEST_ROOT", reg_prefix)

    try:
        res = apply_installer_settings(
            str(install_dir),
            lang="en",
            download_dir=str(dl_dir),
            browsers=["chrome", "edge", "firefox"],
            autostart=True,
            start_minimized=True,
            close_to_tray=False,
            confirm_delete=True,
            register_protocol=True,
            registry_root_prefix=reg_prefix,
        )
        assert res["ok"] is True
        assert res["protocol_registered"] is True
        assert res["startup_synced"] is True
        assert res["registry_errors"] == []

        # Verify persisted settings.json values
        sm = SettingsManager(config_path=str(cfg_dir / "settings.json"))
        assert sm.get_language() == "en"
        assert os.path.normcase(sm.get_category_path("Umum")) == os.path.normcase(str(dl_dir))
        assert sm.get_autorun_startup() is True
        assert sm.get_start_minimized() is True
        assert sm.get_close_to_tray() is False
        assert sm.get_confirm_on_delete() is True
        bi = sm.get_browser_integration()
        assert bi["chrome"] is True
        assert bi["edge"] is True
        assert bi["firefox"] is True
        assert bi["opera"] is False
        assert bi["brave"] is False

        # Verify generated Native Messaging manifests carry canonical allowlist IDs
        moz_manifest = install_dir / "manifests" / "com.justpressdownload.host.moz.json"
        chrom_manifest = install_dir / "manifests" / "com.justpressdownload.host.json"
        assert moz_manifest.is_file()
        assert chrom_manifest.is_file()
        moz_data = json.loads(moz_manifest.read_text(encoding="utf-8"))
        chrom_data = json.loads(chrom_manifest.read_text(encoding="utf-8"))
        assert "{da5f5b5d-c2c8-4bdb-b553-eaaf87f1608b}" in moz_data["allowed_extensions"]
        assert "chrome-extension://kajaphghkilckiohejdgmogjkhamomnb/" in chrom_data["allowed_origins"]

        # Verify HKCU protocol & Run keys exist under isolated prefix
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{reg_prefix}\\{PROTOCOL_SUBKEY}\\shell\\open\\command") as k:
            cmd_val, _ = winreg.QueryValueEx(k, "")
        assert str(install_dir / APP_EXECUTABLE_NAME).lower() in cmd_val.lower()

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{reg_prefix}\\{REG_RUN_KEY}") as k:
            run_val, _ = winreg.QueryValueEx(k, APP_RUN_NAME)
        assert "--autostart" in run_val
        assert str(install_dir / APP_EXECUTABLE_NAME).lower() in run_val.lower()

        # Uninstall cleans up all owned HKCU keys without deleting user settings by default
        unres = uninstall_installer_registrations(
            str(install_dir),
            remove_user_data=False,
            registry_root_prefix=reg_prefix,
        )
        assert unres["ok"] is True
        assert unres["protocol_removed"] is True
        assert unres["startup_removed"] is True
        assert (cfg_dir / "settings.json").is_file()

        with pytest.raises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{reg_prefix}\\{PROTOCOL_SUBKEY}")
    finally:
        _delete_hkcu_tree(reg_prefix)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows host_app CLI installer dispatch test")
def test_host_app_cli_installer_apply_and_uninstall_subprocess(tmp_path):
    """Subprocess invocation of `host_app.py --installer-apply` and `--installer-uninstall` exits 0 cleanly."""
    cfg_dir = tmp_path / "cfg"
    install_dir = tmp_path / "app"
    dl_dir = tmp_path / "dl"
    install_dir.mkdir(parents=True)
    dl_dir.mkdir(parents=True)
    (install_dir / APP_EXECUTABLE_NAME).write_bytes(b"MZ-fake")
    (install_dir / HOST_EXECUTABLE_NAME).write_bytes(b"MZ-fake")

    reg_prefix = f"Software\\JPD_InstallerSubproc_{uuid.uuid4().hex[:10]}"
    env = os.environ.copy()
    env["JPD_CONFIG_DIR"] = str(cfg_dir)
    env["JPD_DATA_DIR"] = str(cfg_dir)
    env["JPD_REGISTRY_TEST_ROOT"] = reg_prefix

    try:
        p1 = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "host_app.py"),
                "--installer-apply",
                f"--install-dir={install_dir}",
                "--lang=id",
                f"--download-dir={dl_dir}",
                "--browsers=chrome,firefox",
                "--autostart=0",
                "--start-minimized=0",
                "--close-to-tray=1",
                "--confirm-delete=1",
                "--register-protocol=1",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert p1.returncode == 0, f"stderr={p1.stderr}"
        settings_data = json.loads((cfg_dir / "settings.json").read_text(encoding="utf-8"))
        assert settings_data["language"] == "id"
        assert settings_data["browser_integration"]["firefox"] is True
        assert settings_data["browser_integration"]["opera"] is False

        p2 = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "host_app.py"),
                "--installer-uninstall",
                f"--install-dir={install_dir}",
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert p2.returncode == 0, f"stderr={p2.stderr}"
    finally:
        _delete_hkcu_tree(reg_prefix)


def test_inno_setup_script_and_release_workflow_contracts():
    """Verifies packaging/windows/installer.iss matches pyproject version, per-user mode, and release.yml."""
    import tomllib

    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    ver = pyproject["project"]["version"]

    iss_path = REPO_ROOT / "packaging" / "windows" / "installer.iss"
    assert iss_path.is_file()
    iss = iss_path.read_text(encoding="utf-8")
    assert f'#define AppVersion "{ver}"' in iss
    assert "PrivilegesRequired=lowest" in iss
    assert "--installer-apply" in iss
    assert "--installer-uninstall" in iss
    assert "--remove-user-data=" in iss
    assert "ShowCustomUninstallDialog" in iss
    assert "JustPressDownload-Setup-{#AppVersion}" in iss
    assert "LangPage" in iss and "DlDirPage" in iss and "BrowserPage" in iss and "BehaviorPage" in iss

    rel_yml = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "packaging\\windows\\installer.iss" in rel_yml
    assert "release_artifacts/*.exe" in rel_yml

    # High-DPI manifest must enable true PerMonitorV2 native scaling for razor-sharp 2K/4K HD rendering
    manifest = (REPO_ROOT / "packaging" / "windows" / "app.manifest").read_text(encoding="utf-8")
    assert "<dpiAware xmlns=\"http://schemas.microsoft.com/SMI/2005/WindowsSettings\">true/pm</dpiAware>" in manifest
    assert "<dpiAwareness xmlns=\"http://schemas.microsoft.com/SMI/2016/WindowsSettings\">PerMonitorV2, PerMonitor</dpiAwareness>" in manifest
    assert "gdiScaling" not in manifest

    from jpd_gui.layout_metrics import (
        DETAILS_PANEL_WIDTH,
        SIDEBAR_WIDTH_COMPACT,
        SIDEBAR_WIDTH_EXPANDED,
        get_details_panel_width,
        get_sidebar_width_compact,
        get_sidebar_width_expanded,
        scale_dim,
    )

    assert scale_dim(100, 1.0) == 100
    assert scale_dim(100, 1.5) == 150
    assert get_sidebar_width_expanded(1.0) == SIDEBAR_WIDTH_EXPANDED
    assert get_sidebar_width_expanded(1.5) == int(round(SIDEBAR_WIDTH_EXPANDED * 1.5))
    assert get_sidebar_width_compact(1.5) == int(round(SIDEBAR_WIDTH_COMPACT * 1.5))
    assert get_details_panel_width(1.5) == int(round(DETAILS_PANEL_WIDTH * 1.5))
