"""FFmpeg auto-detection and on-demand official LGPL downloader for Just Press Download (JPD).

Design principles:
- Zero third-party Python dependencies (uses stdlib `urllib.request` + `zipfile` + optional Windows
  PowerShell TLS fallback), so it works seamlessly inside BOTH `JustPressDownload.exe` and the
  minimal `JustPressDownloadHost.exe` installer helper.
- Detects existing system FFmpeg FIRST (`PATH`, WinGet, Scoop, Chocolatey, `C:\\ffmpeg\\bin`, etc.)
  so users who already have FFmpeg NEVER download a duplicate copy.
- When absent and requested (either during Windows Setup or on-demand on first HD video download),
  downloads the official BtbN pure-LGPL Win64 release, extracts ONLY `bin/ffmpeg.exe` + `LICENSE.txt`
  atomically into `%LOCALAPPDATA%\\JustPressDownload\\bin\\ffmpeg.exe`, and verifies it is non-GPL.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import zipfile
from typing import Callable, Optional

from jpd_gui.settings import get_default_app_data_dir

logger = logging.getLogger(__name__)

FFMPEG_LGPL_ZIP_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-n8.1-latest-win64-lgpl-8.1.zip"
)

_TRUSTED_FFMPEG_HOSTS: tuple[str, ...] = (
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)

_FFMPEG_DOWNLOAD_LOCK = threading.Lock()


def get_managed_ffmpeg_dir() -> str:
    """Returns `%LOCALAPPDATA%\\JustPressDownload\\bin` (or `JPD_CONFIG_DIR\\bin` in tests)."""
    cfg_env = (os.environ.get("JPD_CONFIG_DIR") or "").strip()
    base = os.path.abspath(cfg_env) if cfg_env else get_default_app_data_dir()
    return os.path.join(base, "bin")


def get_managed_ffmpeg_path() -> str:
    return os.path.join(get_managed_ffmpeg_dir(), "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")


def _common_windows_ffmpeg_candidates() -> list[str]:
    if sys.platform != "win32":
        return []
    out: list[str] = []
    local_app = os.environ.get("LOCALAPPDATA") or ""
    user_prof = os.environ.get("USERPROFILE") or ""
    prog_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
    prog_data = os.environ.get("ProgramData") or r"C:\ProgramData"
    for p in (
        r"C:\ffmpeg\bin\ffmpeg.exe",
        os.path.join(prog_files, "ffmpeg", "bin", "ffmpeg.exe"),
        os.path.join(local_app, "Microsoft", "WinGet", "Links", "ffmpeg.exe") if local_app else "",
        os.path.join(user_prof, "scoop", "shims", "ffmpeg.exe") if user_prof else "",
        os.path.join(prog_data, "chocolatey", "bin", "ffmpeg.exe"),
    ):
        if p:
            out.append(p)
    return out


def find_existing_ffmpeg(install_dir: Optional[str] = None) -> tuple[Optional[str], str]:
    """Detects an existing `ffmpeg` binary and returns `(abs_path, source)`.

    `source` is one of: `"env"`, `"disabled"`, `"bundled"`, `"managed"`, `"system"`, `"missing"`.
    """
    env_ff = (os.environ.get("JPD_FFMPEG_PATH") or "").strip()
    if env_ff:
        if env_ff.lower() in ("none", "0", "false", "disabled"):
            return None, "disabled"
        if os.path.isfile(env_ff):
            return os.path.abspath(env_ff), "env"

    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"

    # 1. Bundled inside app install directory
    bundled_roots: list[str] = []
    if install_dir:
        bundled_roots.append(os.path.abspath(install_dir))
    if getattr(sys, "frozen", False):
        bundled_roots.append(os.path.dirname(os.path.abspath(sys.executable)))
    for root in bundled_roots:
        for cand in (
            os.path.join(root, "bin", exe_name),
            os.path.join(root, exe_name),
            os.path.join(root, "_internal", exe_name),
        ):
            if os.path.isfile(cand):
                return os.path.abspath(cand), "bundled"

    # 2. Managed per-user JPD cache (`%LOCALAPPDATA%\JustPressDownload\bin\ffmpeg.exe`)
    managed = get_managed_ffmpeg_path()
    if os.path.isfile(managed):
        return os.path.abspath(managed), "managed"

    # 3. System PATH (user already installed FFmpeg!)
    found_path = shutil.which("ffmpeg")
    if found_path and os.path.isfile(found_path):
        return os.path.abspath(found_path), "system"

    # 4. Well-known Windows package-manager locations (WinGet/Scoop/Choco/C:\ffmpeg)
    for cand in _common_windows_ffmpeg_candidates():
        if os.path.isfile(cand):
            return os.path.abspath(cand), "system"

    return None, "missing"


def is_trusted_ffmpeg_url(url: str) -> bool:
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    if os.environ.get("PYTEST_CURRENT_TEST") and parsed.scheme in ("http", "https") and host in ("127.0.0.1", "localhost"):
        return True
    if parsed.scheme != "https":
        return False
    return any(host == dom or host.endswith("." + dom) for dom in _TRUSTED_FFMPEG_HOSTS)


def _download_archive(
    url: str,
    dest_zip: str,
    *,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 180.0,
) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "JustPressDownload/1.0.2"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            downloaded = 0
            with open(dest_zip, "wb") as fh:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise InterruptedError("FFmpeg download cancelled by user")
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        try:
                            progress_cb(downloaded, total)
                        except Exception:
                            pass
        if os.path.isfile(dest_zip) and os.path.getsize(dest_zip) > 0:
            return
    except InterruptedError:
        raise
    except Exception as urllib_exc:
        if sys.platform != "win32" or (cancel_event is not None and cancel_event.is_set()):
            raise
        logger.warning("urllib FFmpeg download failed (%s); retrying with Windows TLS store", urllib_exc)
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        ps_cmd = (
            "$ProgressPreference='SilentlyContinue'; "
            f"Invoke-WebRequest -UseBasicParsing -Uri '{url}' -OutFile '{dest_zip}'"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            creationflags=creationflags,
            timeout=max(60, int(timeout)),
        )
        if res.returncode != 0 or not os.path.isfile(dest_zip) or os.path.getsize(dest_zip) == 0:
            raise RuntimeError(f"FFmpeg download failed: {res.stderr.strip() or urllib_exc}") from urllib_exc


def download_lgpl_ffmpeg(
    dest_dir: Optional[str] = None,
    *,
    url: str = FFMPEG_LGPL_ZIP_URL,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 180.0,
    verify_runnable: bool = True,
) -> str:
    """Downloads and extracts standalone LGPL `ffmpeg.exe` into `dest_dir` (thread-safe & atomic)."""
    if not is_trusted_ffmpeg_url(url):
        raise ValueError(f"Untrusted FFmpeg download URL: {url}")

    target_dir = os.path.abspath(dest_dir or get_managed_ffmpeg_dir())
    exe_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    final_exe = os.path.join(target_dir, exe_name)
    final_lic = os.path.join(target_dir, "FFMPEG_LICENSE.txt")

    with _FFMPEG_DOWNLOAD_LOCK:
        if os.path.isfile(final_exe) and os.path.getsize(final_exe) > 1024:
            return final_exe

        os.makedirs(target_dir, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="jpd_ffmpeg_dl_") as td:
            zip_path = os.path.join(td, "ffmpeg-lgpl.zip")
            _download_archive(
                url,
                zip_path,
                progress_cb=progress_cb,
                cancel_event=cancel_event,
                timeout=timeout,
            )
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("FFmpeg download cancelled by user")

            with zipfile.ZipFile(zip_path, "r") as zf:
                ffmpeg_entry = next(
                    (n for n in zf.namelist() if n.lower().endswith("/bin/ffmpeg.exe") or n.lower() == "ffmpeg.exe"),
                    None,
                )
                if not ffmpeg_entry:
                    raise RuntimeError("bin/ffmpeg.exe not found inside FFmpeg archive")
                lic_entry = next(
                    (n for n in zf.namelist() if n.lower().endswith("/license.txt") or n.lower() == "license.txt"),
                    None,
                )
                tmp_exe = final_exe + f".{os.getpid()}.part"
                try:
                    with zf.open(ffmpeg_entry) as src, open(tmp_exe, "wb") as dst:
                        first = src.read(64 * 1024)
                        if sys.platform == "win32" and not first.startswith(b"MZ"):
                            raise ValueError("Extracted ffmpeg.exe is not a valid Windows PE executable")
                        dst.write(first)
                        shutil.copyfileobj(src, dst, length=256 * 1024)

                    if verify_runnable:
                        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
                        ver = subprocess.check_output(
                            [tmp_exe, "-version"],
                            text=True,
                            stderr=subprocess.STDOUT,
                            creationflags=creationflags,
                            timeout=15,
                        )
                        if "--enable-gpl" in ver:
                            raise RuntimeError("Refusing non-LGPL FFmpeg build")

                    os.replace(tmp_exe, final_exe)
                finally:
                    if os.path.exists(tmp_exe):
                        try:
                            os.remove(tmp_exe)
                        except OSError:
                            pass

                if lic_entry:
                    try:
                        with zf.open(lic_entry) as src, open(final_lic, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                    except OSError:
                        pass

        return final_exe
