"""Headless Windows Installer configuration & clean uninstall backend for Just Press Download.

Invoked by the Inno Setup wizard via `JustPressDownloadHost.exe --installer-apply ...` and
`--installer-uninstall` so initial settings, Native Messaging Host registration, `justpressdownload://`
protocol registration, and Windows startup entries all reuse the exact single-source Python logic
(`SettingsManager` + `browser_registry` + `extension_allowlist`).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from typing import Any, Optional

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None  # type: ignore

from jpd_core.browser_registry import (
    ALL_BROWSER_KEYS,
    sync_browser_registrations,
)
from jpd_gui.settings import (
    APP_EXECUTABLE_NAME,
    APP_RUN_NAME,
    REG_RUN_KEY,
    SettingsManager,
    get_default_app_data_dir,
)

PROTOCOL_SUBKEY = r"Software\Classes\justpressdownload"


def _parse_bool_flag(raw: Optional[str], default: bool = False) -> bool:
    if raw is None:
        return default
    low = str(raw).strip().lower()
    if low in ("1", "true", "yes", "on"):
        return True
    if low in ("0", "false", "no", "off"):
        return False
    return default


def _qualify_hkcu(subkey: str, prefix: Optional[str] = None) -> str:
    pfx = (prefix or os.environ.get("JPD_REGISTRY_TEST_ROOT") or "").strip("\\")
    return f"{pfx}\\{subkey}" if pfx else subkey


def _extract_exe_from_cmd(cmd: str) -> str:
    s = (cmd or "").strip()
    if s.startswith('"') and '"' in s[1:]:
        return s[1 : s.index('"', 1)]
    return s.split(" ", 1)[0]


def _delete_hkcu_tree(subkey: str) -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_ALL_ACCESS) as k:
            children: list[str] = []
            idx = 0
            while True:
                try:
                    children.append(winreg.EnumKey(k, idx))
                    idx += 1
                except OSError:
                    break
        for child in children:
            _delete_hkcu_tree(f"{subkey}\\{child}")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def register_protocol_handler(
    gui_exe_path: str,
    *,
    registry_root_prefix: Optional[str] = None,
) -> bool:
    """Registers HKCU `justpressdownload://` protocol handler pointing to an existing `.exe`."""
    if winreg is None:
        return False
    abs_exe = os.path.abspath(gui_exe_path)
    if not abs_exe.lower().endswith(".exe") or not os.path.isfile(abs_exe):
        return False
    key_root = _qualify_hkcu(PROTOCOL_SUBKEY, registry_root_prefix)
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_root) as k:
            winreg.SetValue(k, "", winreg.REG_SZ, "URL:JustPressDownload Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_root + r"\shell\open\command") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, f'"{abs_exe}" "%1"')
        return True
    except OSError:
        return False


def unregister_protocol_handler_if_owned(
    install_dir: str,
    *,
    registry_root_prefix: Optional[str] = None,
) -> bool:
    """Removes HKCU `justpressdownload://` ONLY if it points to `install_dir\\JustPressDownload.exe`."""
    if winreg is None:
        return False
    expected_exe = os.path.normcase(os.path.abspath(os.path.join(install_dir, APP_EXECUTABLE_NAME)))
    key_root = _qualify_hkcu(PROTOCOL_SUBKEY, registry_root_prefix)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_root + r"\shell\open\command", 0, winreg.KEY_READ) as k:
            val, _ = winreg.QueryValueEx(k, "")
        cur_exe = os.path.normcase(os.path.abspath(_extract_exe_from_cmd(str(val))))
        if cur_exe != expected_exe:
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return _delete_hkcu_tree(key_root)


def sync_startup_run_entry(
    enabled: bool,
    install_dir: str,
    *,
    registry_root_prefix: Optional[str] = None,
) -> bool:
    """Sets or removes HKCU `Run\\Just Press Download` pointing to `install_dir\\JustPressDownload.exe`."""
    if winreg is None:
        return False
    expected_exe = os.path.abspath(os.path.join(install_dir, APP_EXECUTABLE_NAME))
    run_key = _qualify_hkcu(REG_RUN_KEY, registry_root_prefix)
    if enabled:
        if not os.path.isfile(expected_exe):
            return False
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, run_key) as k:
                winreg.SetValueEx(k, APP_RUN_NAME, 0, winreg.REG_SZ, f'"{expected_exe}" --autostart')
            return True
        except OSError:
            return False
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
                cur_val, _ = winreg.QueryValueEx(k, APP_RUN_NAME)
                cur_exe = os.path.normcase(os.path.abspath(_extract_exe_from_cmd(str(cur_val))))
                if cur_exe == os.path.normcase(expected_exe):
                    winreg.DeleteValue(k, APP_RUN_NAME)
                    return True
        except FileNotFoundError:
            return False
        except OSError:
            return False
        return False


def apply_installer_settings(
    install_dir: str,
    *,
    lang: Optional[str] = None,
    download_dir: Optional[str] = None,
    browsers: Optional[list[str]] = None,
    autostart: Optional[bool] = None,
    start_minimized: Optional[bool] = None,
    close_to_tray: Optional[bool] = None,
    confirm_delete: Optional[bool] = None,
    register_protocol: bool = True,
    registry_root_prefix: Optional[str] = None,
) -> dict[str, Any]:
    """Applies initial wizard preferences to `SettingsManager` and syncs HKCU registrations."""
    abs_install = os.path.abspath(install_dir)
    cfg_dir_env = (os.environ.get("JPD_CONFIG_DIR") or "").strip()
    if cfg_dir_env:
        os.makedirs(cfg_dir_env, exist_ok=True)
        sm = SettingsManager(config_path=os.path.join(cfg_dir_env, "settings.json"))
    else:
        sm = SettingsManager()

    # Fresh installation via installer -> mark so first launch opens the visual Extension Guide popup
    if not getattr(sm, "had_existing_config_on_load", False):
        sm.update_fields(
            fresh_installer_setup=True,
            show_extension_guide_on_startup=True,
            last_seen_version="",
        )

    if lang in ("id", "en"):
        sm.set_language(lang)

    if download_dir:
        clean_dl = os.path.abspath(os.path.expanduser(download_dir.strip().strip('"')))
        if clean_dl:
            sm.set_category_path("Umum", clean_dl)

    if close_to_tray is not None:
        sm.set_close_to_tray(bool(close_to_tray))

    if confirm_delete is not None:
        sm.set_confirm_on_delete(bool(confirm_delete))

    if start_minimized is not None:
        sm.set_start_minimized(bool(start_minimized))

    startup_synced = False
    if autostart is not None:
        sm.update_fields(autorun_startup=bool(autostart))
        startup_synced = sync_startup_run_entry(
            bool(autostart),
            abs_install,
            registry_root_prefix=registry_root_prefix,
        )

    bi_dict: dict[str, bool]
    if browsers is not None:
        chosen = {b.strip().lower() for b in browsers if b.strip()}
        bi_dict = {k: (k in chosen) for k in ALL_BROWSER_KEYS}
        sm.update_fields(browser_integration=dict(bi_dict))
    else:
        bi_dict = dict(sm.get_browser_integration())

    sync_res = sync_browser_registrations(
        bi_dict,
        overwrite_conflicts=ALL_BROWSER_KEYS,
        install_root=abs_install,
        registry_root_prefix=registry_root_prefix,
    )

    proto_ok = False
    if register_protocol:
        gui_exe = os.path.join(abs_install, APP_EXECUTABLE_NAME)
        proto_ok = register_protocol_handler(gui_exe, registry_root_prefix=registry_root_prefix)

    return {
        "ok": True,
        "install_dir": abs_install,
        "config_path": sm.config_path,
        "language": sm.get_language(),
        "download_dir": sm.get_category_path("Umum"),
        "browser_integration": bi_dict,
        "protocol_registered": proto_ok,
        "startup_synced": startup_synced,
        "registry_registered": list(sync_res.registered),
        "registry_errors": list(sync_res.errors),
    }


def request_running_app_shutdown(
    *,
    port: int = 19900,
    wait_s: float = 3.0,
) -> bool:
    """Politely asks any running JustPressDownload GUI to quit via authenticated `/api/shutdown`.

    Cleanly stops `pystray.Icon` (eliminating ghost tray icons!) and releases all file locks
    in `{app}` and `%LOCALAPPDATA%\\JustPressDownload` BEFORE uninstall or silent update proceeds.
    """
    sent = False
    try:
        from jpd_core.browser_ident import issue_ipc_token

        tok = issue_ipc_token("chrome")
        req = urllib.request.Request(
            f"http://127.0.0.1:{int(port)}/api/shutdown",
            data=b"{}",
            headers={
                "Content-Type": "application/json",
                "X-JPD-Token": tok,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            sent = 200 <= getattr(resp, "status", 0) < 300
    except Exception:
        sent = False

    if sent and wait_s > 0:
        deadline = time.monotonic() + float(wait_s)
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/api/ping", timeout=0.3):
                    time.sleep(0.15)
            except Exception:
                # Server stopped listening -> give Tk/pystray a brief moment to finish process teardown
                time.sleep(0.25)
                break

    return sent


def uninstall_installer_registrations(
    install_dir: str,
    *,
    remove_user_data: bool = False,
    registry_root_prefix: Optional[str] = None,
) -> dict[str, Any]:
    """Cleans up running app, HKCU Native Messaging Host, protocol handler, and startup Run entries."""
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        request_running_app_shutdown(wait_s=2.5)
    abs_install = os.path.abspath(install_dir)
    all_off = {k: False for k in ALL_BROWSER_KEYS}
    sync_res = sync_browser_registrations(
        all_off,
        install_root=abs_install,
        registry_root_prefix=registry_root_prefix,
    )
    proto_removed = unregister_protocol_handler_if_owned(
        abs_install,
        registry_root_prefix=registry_root_prefix,
    )
    run_removed = sync_startup_run_entry(
        False,
        abs_install,
        registry_root_prefix=registry_root_prefix,
    )

    data_removed = False
    if remove_user_data:
        data_dir = os.environ.get("JPD_CONFIG_DIR") or get_default_app_data_dir()
        if data_dir and os.path.isdir(data_dir):
            for _attempt in range(3):
                try:
                    shutil.rmtree(data_dir, ignore_errors=True)
                except Exception:
                    pass
                if not os.path.exists(data_dir):
                    break
                time.sleep(0.25)
            data_removed = not os.path.exists(data_dir)

    return {
        "ok": True,
        "unregistered": list(sync_res.unregistered),
        "protocol_removed": proto_removed,
        "startup_removed": run_removed,
        "user_data_removed": data_removed,
    }


def run_installer_cli(argv: list[str], default_install_dir: str) -> int:
    """Dispatches `--installer-*` CLI invocations from Inno Setup."""
    parser = argparse.ArgumentParser(prog="JustPressDownloadHost", add_help=False)
    parser.add_argument("--installer-apply", action="store_true")
    parser.add_argument("--installer-uninstall", action="store_true")
    parser.add_argument("--installer-quit-running", action="store_true")
    parser.add_argument("--installer-download-ffmpeg", action="store_true")
    parser.add_argument("--install-dir", default=default_install_dir)
    parser.add_argument("--target-dir", default=None)
    parser.add_argument("--force", default="0")
    parser.add_argument("--lang", default=None)
    parser.add_argument("--download-dir", default=None)
    parser.add_argument("--browsers", default=None)
    parser.add_argument("--autostart", default=None)
    parser.add_argument("--start-minimized", default=None)
    parser.add_argument("--close-to-tray", default=None)
    parser.add_argument("--confirm-delete", default=None)
    parser.add_argument("--register-protocol", default="1")
    parser.add_argument("--remove-user-data", default="0")

    args, _unknown = parser.parse_known_args(argv)
    if args.installer_quit_running:
        request_running_app_shutdown(wait_s=3.0)
        return 0

    if args.installer_download_ffmpeg:
        from jpd_core.ffmpeg_manager import download_lgpl_ffmpeg, find_existing_ffmpeg

        force_dl = _parse_bool_flag(args.force, default=False)
        existing_ff, _src = find_existing_ffmpeg(install_dir=args.install_dir)
        if existing_ff and not force_dl:
            return 0
        try:
            download_lgpl_ffmpeg(dest_dir=args.target_dir or None)
            return 0
        except Exception:
            # Never fail installation if offline; JPD will auto-download FFmpeg on first HD video
            return 0

    if args.installer_apply:
        browsers_list: Optional[list[str]] = None
        if args.browsers is not None:
            raw_b = args.browsers.strip()
            browsers_list = [] if raw_b.lower() in ("", "none") else [x.strip() for x in raw_b.split(",") if x.strip()]
        apply_installer_settings(
            args.install_dir,
            lang=args.lang,
            download_dir=args.download_dir,
            browsers=browsers_list,
            autostart=_parse_bool_flag(args.autostart) if args.autostart is not None else None,
            start_minimized=_parse_bool_flag(args.start_minimized) if args.start_minimized is not None else None,
            close_to_tray=_parse_bool_flag(args.close_to_tray) if args.close_to_tray is not None else None,
            confirm_delete=_parse_bool_flag(args.confirm_delete) if args.confirm_delete is not None else None,
            register_protocol=_parse_bool_flag(args.register_protocol, default=True),
        )
        return 0

    if args.installer_uninstall:
        uninstall_installer_registrations(
            args.install_dir,
            remove_user_data=_parse_bool_flag(args.remove_user_data, default=False),
        )
        return 0

    return 1
