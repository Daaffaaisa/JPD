"""S3c Item (4) RED->GREEN Security Suite: `justpressdownload://` Protocol & `.bat` Registry Hardening.

Proves on `09748d3` HEAD (RED) -> Fixed (GREEN):
1. Protocol registration ONLY accepts an existing `.exe` binary; if `.exe` is missing or a `.bat`/`.cmd` path is passed, registration refuses with a clear message (never falling back to `.bat`) AND actively removes any pre-existing `.bat`/`.cmd` protocol registration in HKCU (backing up `.reg` first).
2. Strict `argv` & URI parsing:
   - Exactly ONE CLI argument (`len(argv) == 2`); extra arguments or `--xyz` / `--autostart` flags are rejected (`exit code 1` in `main_app.py`).
   - Length `<= 2048`, scheme strictly `justpressdownload`, authority strictly `download`, empty/`/` path, empty fragment.
   - Rejects raw shell metacharacters & broken quotes (`"`, `'`, ` `, `|`, `>`, `<`, `^`, `` ` ``), control/bidi chars, malformed `%` percent-encoding (`%ZZ`, trailing `%`), unknown query parameters (`auto_start`, `--xyz`, `cmd`, `folder`), and duplicate query keys (`?url=...&url=...`).
   - Target `url` strictly `http`/`https`.
3. Never starts silently: incoming protocol invocation in `IDMGUIApp` ALWAYS opens `DownloadInfoDialog` confirmation and leaves task out of `DOWNLOADING` until user explicitly confirms.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
import winreg

import pytest

from idm_core.security import InvalidDownloadUrlError, parse_protocol_invocation
from idm_gui.app import IDMGUIApp
from idm_gui.dialogs import DownloadInfoDialog
from idm_gui.settings import settings
from idm_scheduler.queue import TaskStatus
from scripts.register_extension import register_protocol

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.skipif(sys.platform != "win32", reason="HKCU protocol registry test requires Windows")
def test_s3c4_attack1_protocol_registers_only_existing_exe_and_purges_legacy_bat(tmp_path, capsys):
    """Protocol registration must reject `.bat` / missing `.exe` AND purge any existing `.bat` registration in HKCU."""
    test_proto_key = f"Software\\Classes\\jpd_test_proto_{os.getpid()}"
    backup_dir = tmp_path / "reg_backups"

    # Seed a dangerous legacy `.bat` protocol handler (`cmd.exe` command-injection vector!)
    fake_bat = tmp_path / "run_gui.bat"
    fake_bat.write_text("@echo off\r\n", encoding="utf-8")

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, test_proto_key) as k:
            winreg.SetValue(k, "", winreg.REG_SZ, "URL:Legacy Bat Protocol")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, test_proto_key + r"\shell\open\command") as ck:
            winreg.SetValue(ck, "", winreg.REG_SZ, f'"{fake_bat}" "%1"')

        # 1. Passing `.bat` or non-existent `.exe` MUST return False, print a clear message, AND delete the legacy `.bat` key!
        ok_bat = register_protocol(str(fake_bat), key_root=test_proto_key, backup_dir=str(backup_dir))
        assert ok_bat is False
        out_msg = capsys.readouterr().out
        assert ".exe" in out_msg.lower()

        # Verify the dangerous `.bat` key was backed up and completely deleted from HKCU!
        with pytest.raises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_proto_key)
        assert any(p.suffix.lower() == ".reg" for p in backup_dir.iterdir())

        # 2. Missing `.exe` also refuses without creating the key
        missing_exe = tmp_path / "MissingApp.exe"
        assert register_protocol(str(missing_exe), key_root=test_proto_key, backup_dir=str(backup_dir)) is False
        with pytest.raises(FileNotFoundError):
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_proto_key)

        # 3. Existing `.exe` registers cleanly with quoted `"%1"`
        valid_exe = tmp_path / "JustPressDownload.exe"
        valid_exe.write_bytes(b"MZ" + b"\x00" * 64)
        assert register_protocol(str(valid_exe), key_root=test_proto_key, backup_dir=str(backup_dir)) is True
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_proto_key + r"\shell\open\command") as ck2:
            cmd_val, _ = winreg.QueryValueEx(ck2, "")
        assert cmd_val == f'"{valid_exe}" "%1"'
        assert ".bat" not in cmd_val.lower()
    finally:
        subprocess.run(["reg", "delete", f"HKCU\\{test_proto_key}", "/f"], capture_output=True)


def test_s3c4_attack2_hostile_protocol_uri_and_shell_injection_payloads_rejected():
    """Tests shell metacharacters, broken quotes, wrong action, unknown/duplicate params, bad % encoding, and >2048 len."""
    # Valid baseline works cleanly
    u, t, r = parse_protocol_invocation(
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Farchive.zip%3Fid%3D1%26b%3D2&title=archive.zip&referer=https%3A%2F%2Fexample.com%2F"
    )
    assert u == "https://example.com/archive.zip?id=1&b=2"
    assert t == "archive.zip"
    assert r == "https://example.com/"

    hostile_uris = [
        # Wrong scheme
        "http://download?url=https%3A%2F%2Fexample.com%2Fa.zip",
        # Wrong authority / unexpected path or fragment
        "justpressdownload://execute?url=https%3A%2F%2Fexample.com%2Fa.zip",
        "justpressdownload://download/../../cmd.exe?url=https%3A%2F%2Fexample.com%2Fa.zip",
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip#smuggled",
        # Raw shell metacharacters & broken quotes (& outside allowed query sep, |, >, <, ^, `, ", ', space)
        'justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip" --autostart',
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip'&calc.exe",
        "justpressdownload://download?url=https://example.com/a.zip|calc.exe",
        "justpressdownload://download?url=https://example.com/a.zip>C:\\pwn.txt",
        "justpressdownload://download?url=https://example.com/a.zip^&calc",
        "justpressdownload://download?url=https://example.com/a.zip`id`",
        "justpressdownload://download?url=https://example.com/a.zip --xyz",
        # Malformed percent-encoding (`%` injection / `%PATHEXT%`)
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2F%PATHEXT%",
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip&title=bad%2",
        # Unknown query keys / flag smuggling / parameter pollution
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip&--xyz=1",
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip&auto_start=true",
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip&folder=C%3A%5CStartup",
        "justpressdownload://download?url=https%3A%2F%2Fgood.example%2Fa.zip&url=https%3A%2F%2Fevil.example%2Fb.exe",
        # Non-http/https target
        "justpressdownload://download?url=javascript%3Aalert(1)",
        "justpressdownload://download?url=file%3A%2F%2F%2FC%3A%2FWindows%2FSystem32%2Fcalc.exe",
        # Control chars & > 2048 length
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fa.zip\x00",
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2F" + ("a" * 2100),
    ]
    for bad in hostile_uris:
        with pytest.raises(InvalidDownloadUrlError, match=".*"):
            parse_protocol_invocation(bad)


def test_s3c4_attack3_main_app_rejects_extra_cli_args_and_flags_on_protocol_launch(tmp_path):
    """`main_app.py` launched with `justpressdownload://...` PLUS extra args (`--xyz`, `--autostart`, split quote) MUST exit(1)."""
    env = dict(os.environ)
    env["LOCALAPPDATA"] = str(tmp_path / "ProtoAppData")
    valid_uri = "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Fok.zip&title=ok.zip"

    for extra_args in (
        [valid_uri, "--xyz"],
        [valid_uri, "--autostart"],
        [valid_uri, "second_arg"],
    ):
        proc = subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, "main_app.py"), *extra_args],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert proc.returncode == 1, f"Expected exit code 1 when extra args {extra_args[1:]} supplied, got {proc.returncode}"


def test_s3c4_attack4_protocol_invocation_never_starts_silently_always_opens_confirmation_dialog(tmp_path):
    """Protocol invocation must NEVER start downloading silently; it must open `DownloadInfoDialog` for explicit user confirmation."""
    dl_dir = tmp_path / "ProtoDownloads"
    dl_dir.mkdir()
    for cat in ("Umum", "Video", "Musik", "Gambar", "Program", "Dokumen", "Berkas Terkompresi"):
        settings.set_category_path(cat, str(dl_dir))

    u, t, r = parse_protocol_invocation(
        "justpressdownload://download?url=https%3A%2F%2Fexample.com%2Finstaller.exe&title=installer.exe"
    )
    root = tk.Tk()
    root.withdraw()
    app = IDMGUIApp(root)
    app.server.stop()
    try:
        tid = app.queue.add_task(url=u, output_path=str(dl_dir / t))
        # Even if a caller dictionary tried passing `auto_start=True` alongside `from_protocol=True`,
        # `IDMGUIApp` MUST show `DownloadInfoDialog` and MUST NOT start downloading silently!
        app._on_server_task_added(
            tid,
            {
                "url": u,
                "title": t,
                "referer": r,
                "auto_start": True,
                "from_protocol": True,
            },
        )
        root.update()
        app._drain_main_callbacks()
        root.update()

        task = app.queue.get_task(tid)
        assert task.status != TaskStatus.DOWNLOADING, "Protocol invocation started downloading silently without confirmation!"
        assert tid not in app.active_threads

        info_toplevels = [
            w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.winfo_exists()
        ]
        assert len(info_toplevels) >= 1, "Expected DownloadInfoDialog confirmation window to open!"
        for w in info_toplevels:
            w.destroy()
    finally:
        app.quit_app()
