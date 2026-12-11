"""Automatic & manual GitHub Releases updater for Just Press Download (JPD).

Checks `https://api.github.com/repos/Daaffaaisa/JPD/releases/latest` (public GitHub Releases),
compares semantic versions safely, downloads `JustPressDownload-Setup-*.exe` with optional
SHA-256 verification against `SHA256SUMS.txt`, and triggers a silent in-place Inno Setup upgrade
(`/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /AUTOUPDATE`) that preserves user
settings and relaunches the updated app automatically.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

APP_VERSION = "1.0.2"
GITHUB_OWNER = "Daaffaaisa"
GITHUB_REPO = "JPD"
RELEASES_LATEST_API = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"

# Background auto-update cadence (uses HTTP ETag / If-None-Match so 304 checks cost 0 GitHub rate limit)
AUTO_UPDATE_INITIAL_DELAY_MS = 8_000
AUTO_UPDATE_INTERVAL_MS = 30 * 60 * 1000  # 30 minutes while running or parked in system tray
AUTO_UPDATE_TRAY_COOLDOWN_S = 15 * 60.0   # 15 minutes cooldown before re-checking on tray restore

_TRUSTED_DOWNLOAD_HOSTS: tuple[str, ...] = (
    "github.com",
    "api.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "github-releases.githubusercontent.com",
)

_SEMVER_RE = re.compile(r"^\s*v?(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+))?", re.IGNORECASE)
_SHA256_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")


@dataclass(frozen=True)
class UpdateCheckResult:
    ok: bool
    update_available: bool
    current_version: str
    latest_version: str
    installer_url: str = ""
    installer_name: str = ""
    installer_size: int = 0
    sha256_url: str = ""
    expected_sha256: str = ""
    release_url: str = RELEASES_PAGE_URL
    release_notes: str = ""
    error: str = ""
    etag: str = ""
    not_modified: bool = False


def parse_version(raw: str) -> tuple[tuple[int, ...], int]:
    """Parses a version string like `v1.2.3` or `1.2.3-rc1` into `((1, 2, 3), stability)`.

    `stability` is `1` for final releases and `0` for pre-releases so `1.2.3 > 1.2.3-rc1`.
    """
    m = _SEMVER_RE.match(str(raw or ""))
    if not m:
        return ((0, 0, 0), 0)
    nums = tuple(int(p) for p in m.group(1).split("."))
    while len(nums) < 3:
        nums = nums + (0,)
    is_final = 0 if m.group(2) else 1
    return (nums, is_final)


def normalize_version_str(raw: str) -> str:
    s = str(raw or "").strip()
    if s.lower().startswith("v"):
        s = s[1:].strip()
    return s or APP_VERSION


def is_newer_version(latest: str, current: str = APP_VERSION) -> bool:
    """Returns True strictly when `latest` is a newer semantic version than `current`."""
    l_nums, l_fin = parse_version(latest)
    c_nums, c_fin = parse_version(current)
    max_len = max(len(l_nums), len(c_nums))
    l_pad = l_nums + (0,) * (max_len - len(l_nums))
    c_pad = c_nums + (0,) * (max_len - len(c_nums))
    if l_pad != c_pad:
        return l_pad > c_pad
    return l_fin > c_fin


def is_trusted_release_url(url: str) -> bool:
    """Allows HTTPS URLs strictly on official GitHub release hosts (or loopback in tests)."""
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
    return any(host == dom or host.endswith("." + dom) for dom in _TRUSTED_DOWNLOAD_HOSTS)


def parse_sha256_sums(text: str, target_filename: str) -> str:
    """Extracts the lowercase 64-hex SHA-256 for `target_filename` from a SHA256SUMS.txt body."""
    wanted = os.path.basename(str(target_filename or "")).lower()
    if not wanted or not text:
        return ""
    for line in str(text).splitlines():
        m = _SHA256_LINE_RE.match(line)
        if not m:
            continue
        digest, fname = m.group(1).lower(), os.path.basename(m.group(2).strip()).lower()
        if fname == wanted:
            return digest
    return ""


def check_for_updates(
    current_version: str = APP_VERSION,
    *,
    api_url: str = RELEASES_LATEST_API,
    timeout: float = 10.0,
    etag: str = "",
) -> UpdateCheckResult:
    """Queries GitHub Releases API for the latest stable Just Press Download release."""
    import requests

    cur_clean = normalize_version_str(current_version)
    clean_etag = str(etag or "").strip()
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"JustPressDownload/{cur_clean}",
    }
    if clean_etag:
        headers["If-None-Match"] = clean_etag
    try:
        resp = requests.get(api_url, headers=headers, timeout=timeout)
    except Exception as exc:
        return UpdateCheckResult(
            ok=False,
            update_available=False,
            current_version=cur_clean,
            latest_version=cur_clean,
            error=str(exc),
            etag=clean_etag,
        )

    if resp.status_code == 304:
        # GitHub confirms latest release has not changed since our last ETag (0 rate-limit cost)
        return UpdateCheckResult(
            ok=True,
            update_available=False,
            current_version=cur_clean,
            latest_version=cur_clean,
            release_url=RELEASES_PAGE_URL,
            etag=clean_etag,
            not_modified=True,
        )

    if resp.status_code == 404:
        # Repository has no published GitHub Release yet — treat as up-to-date gracefully
        return UpdateCheckResult(
            ok=True,
            update_available=False,
            current_version=cur_clean,
            latest_version=cur_clean,
            release_url=RELEASES_PAGE_URL,
        )
    if resp.status_code != 200:
        return UpdateCheckResult(
            ok=False,
            update_available=False,
            current_version=cur_clean,
            latest_version=cur_clean,
            error=f"HTTP {resp.status_code}",
        )

    resp_etag = str(resp.headers.get("ETag") or "").strip()

    try:
        data: dict[str, Any] = resp.json()
    except Exception as exc:
        return UpdateCheckResult(
            ok=False,
            update_available=False,
            current_version=cur_clean,
            latest_version=cur_clean,
            error=f"Invalid JSON: {exc}",
        )

    if data.get("draft") or data.get("prerelease"):
        return UpdateCheckResult(
            ok=True,
            update_available=False,
            current_version=cur_clean,
            latest_version=cur_clean,
            release_url=str(data.get("html_url") or RELEASES_PAGE_URL),
            etag=resp_etag,
        )

    tag_raw = str(data.get("tag_name") or data.get("name") or "").strip()
    latest_clean = normalize_version_str(tag_raw)
    release_url = str(data.get("html_url") or RELEASES_PAGE_URL)
    release_notes = str(data.get("body") or "").strip()
    assets = data.get("assets") or []

    installer_url = ""
    installer_name = ""
    installer_size = 0
    sha256_url = ""
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        aname = str(asset.get("name") or "")
        aurl = str(asset.get("browser_download_url") or "")
        alow = aname.lower()
        if alow.endswith(".exe") and "setup" in alow and "justpressdownload" in alow:
            if is_trusted_release_url(aurl):
                installer_url = aurl
                installer_name = aname
                installer_size = int(asset.get("size") or 0)
        elif alow in ("sha256sums.txt", "checksums.txt", "sha256.txt"):
            if is_trusted_release_url(aurl):
                sha256_url = aurl

    newer = is_newer_version(latest_clean, cur_clean)
    expected_sha = ""
    if newer and installer_name and sha256_url:
        try:
            s_resp = requests.get(sha256_url, headers={"User-Agent": headers["User-Agent"]}, timeout=timeout)
            if s_resp.status_code == 200:
                expected_sha = parse_sha256_sums(s_resp.text, installer_name)
        except Exception:
            expected_sha = ""

    return UpdateCheckResult(
        ok=True,
        update_available=bool(newer and installer_url),
        current_version=cur_clean,
        latest_version=latest_clean,
        installer_url=installer_url,
        installer_name=installer_name,
        installer_size=installer_size,
        sha256_url=sha256_url,
        expected_sha256=expected_sha,
        release_url=release_url,
        release_notes=release_notes,
        etag=resp_etag,
    )


def download_update_installer(
    result: UpdateCheckResult,
    *,
    dest_dir: Optional[str] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    timeout: float = 60.0,
) -> str:
    """Downloads and validates the release installer `.exe` atomically; returns its local path."""
    import requests

    if not result.installer_url or not is_trusted_release_url(result.installer_url):
        raise ValueError("Untrusted or missing update installer URL")

    safe_name = os.path.basename(result.installer_name or f"JustPressDownload-Setup-{result.latest_version}.exe")
    if not safe_name.lower().endswith(".exe"):
        safe_name += ".exe"

    target_dir = os.path.abspath(dest_dir or os.path.join(tempfile.gettempdir(), "JPD_Update"))
    os.makedirs(target_dir, exist_ok=True)
    final_path = os.path.join(target_dir, safe_name)
    part_path = final_path + ".part"

    headers = {"User-Agent": f"JustPressDownload/{result.current_version}"}
    hasher = hashlib.sha256()
    downloaded = 0
    total = int(result.installer_size or 0)
    first_chunk_checked = False

    try:
        with requests.get(result.installer_url, headers=headers, stream=True, timeout=timeout) as resp:
            resp.raise_for_status()
            if total <= 0:
                try:
                    total = int(resp.headers.get("Content-Length") or 0)
                except ValueError:
                    total = 0
            with open(part_path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=128 * 1024):
                    if not chunk:
                        continue
                    if not first_chunk_checked:
                        first_chunk_checked = True
                        if not chunk.startswith(b"MZ"):
                            raise ValueError("Downloaded update file is not a valid Windows executable")
                    fh.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb:
                        try:
                            progress_cb(downloaded, total)
                        except Exception:
                            pass
        if downloaded <= 0:
            raise ValueError("Downloaded update file is empty")
        if result.expected_sha256:
            actual = hasher.hexdigest().lower()
            if actual != result.expected_sha256.lower():
                raise ValueError(
                    f"SHA-256 verification failed (expected {result.expected_sha256[:12]}..., got {actual[:12]}...)"
                )
        os.replace(part_path, final_path)
        return final_path
    except Exception:
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except OSError:
            pass
        raise


def can_self_update_install() -> bool:
    """Returns True only when running from a frozen installed Windows `.exe` (not source `.py`)."""
    return bool(sys.platform == "win32" and getattr(sys, "frozen", False))


def launch_silent_update_installer(installer_path: str) -> bool:
    """Launches the downloaded Inno Setup installer in silent auto-update mode (detached)."""
    abs_path = os.path.abspath(installer_path)
    if not os.path.isfile(abs_path) or not abs_path.lower().endswith(".exe"):
        return False
    cmd = [
        abs_path,
        "/VERYSILENT",
        "/SUPPRESSMSGBOXES",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        "/AUTOUPDATE",
    ]
    creationflags = 0
    if sys.platform == "win32":
        creationflags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    subprocess.Popen(
        cmd,
        close_fds=True,
        creationflags=creationflags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True
