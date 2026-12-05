"""JustPressDownload (JPD) - Browser Integration & Native Messaging Registrant."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Callable, Optional
import winreg

BROWSER_HOST_PARENTS: tuple[str, ...] = (
    r"Software\Google\Chrome\NativeMessagingHosts",
    r"Software\Microsoft\Edge\NativeMessagingHosts",
    r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
    r"Software\BraveSoftware\Brave\NativeMessagingHosts",
    r"Software\Vivaldi\NativeMessagingHosts",
    r"Software\Mozilla\NativeMessagingHosts",
)

OWNED_LEGACY_HOST = "com.idmclone.host"
ACTIVE_HOST = "com.justpressdownload.host"


def _is_owned_legacy_or_stale_entry(subkey_name: str, default_value: str) -> bool:
    """Returns True ONLY for keys belonging to this app (`com.idmclone.host` or stale missing `com.justpressdownload.host` paths).

    NEVER matches third-party keys (`com.tonec.idm`, `org.keepassxc.*`, `com.google.*`, etc.).
    """
    low_name = (subkey_name or "").strip().lower()
    raw_val = (default_value or "").strip().strip('"')
    low_val = raw_val.lower()
    if low_name == OWNED_LEGACY_HOST:
        return (
            "idm_clone" in low_val
            or "idmclone" in low_val
            or "justpressdownload" in low_val
        )
    if low_name == ACTIVE_HOST:
        return bool(raw_val) and not os.path.exists(raw_val)
    return False


def _default_export_reg_key(full_hkcu_subkey: str, out_reg_path: str) -> bool:
    os.makedirs(os.path.dirname(os.path.abspath(out_reg_path)), exist_ok=True)
    proc = subprocess.run(
        ["reg", "export", f"HKCU\\{full_hkcu_subkey}", os.path.abspath(out_reg_path), "/y"],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0 and os.path.isfile(out_reg_path)


def cleanup_legacy_registry(
    backup_dir: str,
    *,
    export_fn: Optional[Callable[[str, str], bool]] = None,
) -> dict[str, Any]:
    """Exports `.reg` backups first, then removes ONLY `com.idmclone.host` and stale missing `com.justpressdownload.host` keys."""
    exporter = export_fn or _default_export_reg_key
    os.makedirs(backup_dir, exist_ok=True)
    backed_up: list[str] = []
    removed: list[str] = []
    skipped_foreign: list[str] = []

    for parent_rel in BROWSER_HOST_PARENTS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, parent_rel, 0, winreg.KEY_READ) as pk:
                subkeys: list[tuple[str, str]] = []
                idx = 0
                while True:
                    try:
                        sub = winreg.EnumKey(pk, idx)
                        idx += 1
                        with winreg.OpenKey(pk, sub, 0, winreg.KEY_READ) as sk:
                            val, _ = winreg.QueryValueEx(sk, "")
                            subkeys.append((sub, str(val or "")))
                    except OSError:
                        break
        except OSError:
            continue

        for sub, val in subkeys:
            full_sub = f"{parent_rel}\\{sub}"
            if not _is_owned_legacy_or_stale_entry(sub, val):
                skipped_foreign.append(full_sub)
                continue

            safe_slug = full_sub.replace("\\", "__")
            reg_file = os.path.join(backup_dir, f"{safe_slug}.reg")
            if not exporter(full_sub, reg_file):
                raise RuntimeError(f"Refusing to delete HKCU\\{full_sub}: backup export failed")
            backed_up.append(reg_file)

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, parent_rel, 0, winreg.KEY_WRITE
            ) as pk_write:
                winreg.DeleteKey(pk_write, sub)
            removed.append(f"HKCU\\{full_sub}")

    return {
        "backed_up": backed_up,
        "removed": removed,
        "skipped_foreign": skipped_foreign,
    }


def update_manifest_target_path(manifest_path: str, target_binary: str, ext_dir: str = "") -> None:
    """Updates the binary `path` and syncs allowlist strictly from `extension_allowlist.json`."""
    _ = ext_dir
    abs_manifest = os.path.abspath(manifest_path)
    if not os.path.exists(abs_manifest):
        return
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src_dir = os.path.join(base_dir, "src")
    if os.path.isdir(src_dir) and src_dir not in __import__("sys").path:
        __import__("sys").path.insert(0, src_dir)
    from jpd_core.extension_allowlist import (
        get_allowed_chromium_origins,
        get_allowed_firefox_extension_ids,
    )

    with open(abs_manifest, "r", encoding="utf-8") as f:
        data = json.load(f)
    data["path"] = os.path.abspath(target_binary)
    if "allowed_origins" in data:
        data["allowed_origins"] = get_allowed_chromium_origins(trailing_slash=True)
    if "allowed_extensions" in data:
        data["allowed_extensions"] = sorted(get_allowed_firefox_extension_ids())
    with open(abs_manifest, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def register_host(browser: str, host_name: str, manifest_path: str) -> bool:
    """Registers the native messaging host manifest in Windows HKCU Registry."""
    abs_manifest = os.path.abspath(manifest_path)
    if not os.path.exists(abs_manifest):
        print(f"[-] Error: Berkas manifest tidak ditemukan di {abs_manifest}")
        return False

    key_templates = {
        "chrome": rf"Software\Google\Chrome\NativeMessagingHosts\{host_name}",
        "edge": rf"Software\Microsoft\Edge\NativeMessagingHosts\{host_name}",
        "brave": rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{host_name}",
        "brave_alt": rf"Software\BraveSoftware\Brave\NativeMessagingHosts\{host_name}",
        "vivaldi": rf"Software\Vivaldi\NativeMessagingHosts\{host_name}",
        "firefox": rf"Software\Mozilla\NativeMessagingHosts\{host_name}",
    }

    sub_key = key_templates.get(browser.lower())
    if not sub_key:
        print(f"[-] Browser tidak dikenali: {browser}")
        return False

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, sub_key) as key:
            winreg.SetValue(key, "", winreg.REG_SZ, abs_manifest)
        print(f"[✔] Berhasil mendaftarkan host untuk {browser.capitalize()}:")
        print(f"    HKCU\\{sub_key} -> {abs_manifest}")
        return True
    except Exception as e:
        print(f"[-] Gagal mendaftarkan registry untuk {browser}: {e}")
        return False


def _delete_hkcu_tree(subkey: str) -> None:
    """Recursively deletes an HKCU registry subkey tree via `winreg`."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
            children: list[str] = []
            i = 0
            while True:
                try:
                    children.append(winreg.EnumKey(k, i))
                    i += 1
                except OSError:
                    break
        for child in children:
            _delete_hkcu_tree(f"{subkey}\\{child}")
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
    except FileNotFoundError:
        pass


def cleanup_invalid_protocol_registration(
    key_root: str = r"Software\Classes\justpressdownload",
    *,
    backup_dir: Optional[str] = None,
    export_fn: Optional[Callable[[str, str], bool]] = None,
) -> bool:
    """Detects and removes any `.bat`/`.cmd`/script or missing-binary protocol handler in HKCU (backing up `.reg` first)."""
    cmd_sub = f"{key_root}\\shell\\open\\command"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, cmd_sub, 0, winreg.KEY_READ) as ck:
            raw_cmd, _ = winreg.QueryValueEx(ck, "")
            cmd_str = str(raw_cmd or "").strip()
    except OSError:
        return False

    low_cmd = cmd_str.lower()
    # Extract first quoted or unquoted token to check target binary path
    if cmd_str.startswith('"') and '"' in cmd_str[1:]:
        target_bin = cmd_str[1 : cmd_str.index('"', 1)]
    else:
        target_bin = cmd_str.split(" ", 1)[0]

    is_bad_script = any(
        ext in low_cmd for ext in (".bat", ".cmd", ".ps1", ".vbs", ".js", ".hta")
    )
    is_missing_or_non_exe = (not target_bin.lower().endswith(".exe")) or (not os.path.isfile(target_bin))

    if not (is_bad_script or is_missing_or_non_exe):
        return False

    if backup_dir is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src_dir = os.path.join(base_dir, "src")
        if os.path.isdir(src_dir) and src_dir not in __import__("sys").path:
            __import__("sys").path.insert(0, src_dir)
        from jpd_gui.settings import get_registry_backup_dir

        bdir = get_registry_backup_dir()
    else:
        bdir = backup_dir
    exporter = export_fn or _default_export_reg_key
    safe_slug = key_root.replace("\\", "__")
    reg_file = os.path.join(bdir, f"{safe_slug}.reg")
    if not exporter(key_root, reg_file):
        raise RuntimeError(f"Refusing to delete HKCU\\{key_root}: backup export failed")

    _delete_hkcu_tree(key_root)
    return True


def register_protocol(
    exe_path: str,
    *,
    key_root: str = r"Software\Classes\justpressdownload",
    backup_dir: Optional[str] = None,
) -> bool:
    """Registers `justpressdownload://` in HKCU strictly to an existing `.exe` (purging any legacy `.bat` entry)."""
    purged = cleanup_invalid_protocol_registration(key_root=key_root, backup_dir=backup_dir)
    if purged:
        print(f"[✔] Menghapus pendaftaran protokol lama (.bat / tidak valid) di HKCU\\{key_root}")

    abs_exe = os.path.abspath(exe_path)
    if not abs_exe.lower().endswith(".exe") or not os.path.isfile(abs_exe):
        print(
            f"[!] Pendaftaran protokol dilewati (hanya menerima berkas .exe yang ada, dilarang fallback ke .bat): {abs_exe}"
        )
        return False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_root) as k:
            winreg.SetValue(k, "", winreg.REG_SZ, "URL:JustPressDownload Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_root + r"\shell\open\command") as k:
            winreg.SetValue(k, "", winreg.REG_SZ, f'"{abs_exe}" "%1"')
        print(f"[✔] Berhasil mendaftarkan protokol justpressdownload:// -> {abs_exe}")
        return True
    except Exception as e:
        print(f"[-] Gagal mendaftarkan protokol: {e}")
        return False


def generate_native_host_manifests(
    manifests_dir: str,
    host_exe_path: str,
) -> tuple[str, str]:
    """Generates both Chromium and Firefox Native Messaging manifests from scratch using single-source allowlist IDs.

    Returns `(chromium_manifest_path, firefox_manifest_path)`.
    """
    import sys as _sys

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src_dir = os.path.join(base_dir, "src")
    if os.path.isdir(src_dir) and src_dir not in _sys.path:
        _sys.path.insert(0, src_dir)
    from jpd_core.extension_allowlist import (
        get_allowed_chromium_origins,
        get_allowed_firefox_extension_ids,
    )

    abs_dir = os.path.abspath(manifests_dir)
    os.makedirs(abs_dir, exist_ok=True)
    abs_host = os.path.abspath(host_exe_path)

    chromium_path = os.path.join(abs_dir, f"{ACTIVE_HOST}.json")
    firefox_path = os.path.join(abs_dir, f"{ACTIVE_HOST}.moz.json")

    chromium_data = {
        "name": ACTIVE_HOST,
        "description": "Just Press Download (JPD) Native Messaging Host",
        "path": abs_host,
        "type": "stdio",
        "allowed_origins": list(get_allowed_chromium_origins(trailing_slash=True)),
    }
    firefox_data = {
        "name": ACTIVE_HOST,
        "description": "Just Press Download (JPD) Native Messaging Host for Firefox",
        "path": abs_host,
        "type": "stdio",
        "allowed_extensions": sorted(get_allowed_firefox_extension_ids()),
    }

    with open(chromium_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(chromium_data, fh, indent=2)
        fh.write("\n")
    with open(firefox_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(firefox_data, fh, indent=2)
        fh.write("\n")

    return chromium_path, firefox_path


def verify_registration_status() -> int:
    """Read-only diagnostic helper for manual Chrome/Edge/Brave/Opera/Vivaldi/Firefox checks."""
    print("=== Native Messaging Host Registry Diagnostic (HKCU) ===")
    for parent_rel in BROWSER_HOST_PARENTS:
        full_sub = f"{parent_rel}\\{ACTIVE_HOST}"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, full_sub, 0, winreg.KEY_READ) as sk:
                val, _ = winreg.QueryValueEx(sk, "")
                exists = os.path.isfile(str(val or ""))
                print(f"[{'OK' if exists else 'MISSING_FILE'}] HKCU\\{full_sub} -> {val}")
        except OSError:
            print(f"[NOT_SET]      HKCU\\{full_sub}")
    return 0


def main() -> None:
    import sys

    if "--verify" in sys.argv:
        raise SystemExit(verify_registration_status())

    if "--build-store-package" in sys.argv:
        idx = sys.argv.index("--build-store-package")
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src_dir = os.path.join(base_dir, "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        from jpd_core.extension_packager import build_store_safe_extension_package

        target_out = (
            sys.argv[idx + 1]
            if idx + 1 < len(sys.argv)
            else os.path.join(base_dir, "dist", "extension-store")
        )
        built = build_store_safe_extension_package(target_out)
        print(f"[✔] Store-Safe extension package built at: {built}")
        raise SystemExit(0)

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src_dir = os.path.join(base_dir, "src")
    if os.path.isdir(src_dir) and src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from jpd_gui.settings import (
        APP_EXECUTABLE_NAME,
        HOST_EXECUTABLE_NAME,
        get_registry_backup_dir,
        set_windows_startup,
        get_windows_startup_status,
    )

    gui_exe = os.path.join(base_dir, APP_EXECUTABLE_NAME)
    host_exe = os.path.join(base_dir, HOST_EXECUTABLE_NAME)
    if not os.path.exists(host_exe):
        host_exe = gui_exe

    backup_dir = get_registry_backup_dir()
    mig = cleanup_legacy_registry(backup_dir)
    if mig["removed"]:
        print(f"[✔] Membersihkan {len(mig['removed'])} kunci registri lama (cadangan di {backup_dir})")

    manifests_dir = os.path.join(base_dir, "manifests")
    chromium_manifest, firefox_manifest = generate_native_host_manifests(manifests_dir, host_exe)

    for browser in ("chrome", "edge", "brave", "vivaldi"):
        register_host(browser, ACTIVE_HOST, chromium_manifest)

    register_host("firefox", ACTIVE_HOST, firefox_manifest)
    register_protocol(gui_exe)
    # Keep HKCU Run key aligned with canonical JustPressDownload.exe if startup was already enabled
    if get_windows_startup_status() and os.path.isfile(gui_exe):
        set_windows_startup(True)


if __name__ == "__main__":
    main()
