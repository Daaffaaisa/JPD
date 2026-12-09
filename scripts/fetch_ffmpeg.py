"""Fetches and caches the official BtbN Windows x64 LGPL `ffmpeg.exe` binary for packaging.

Why this script exists:
- Keeps the Git repository 100% free of large binary blobs (`build_cache/` is gitignored).
- Uses the official pure-LGPL build from `BtbN/FFmpeg-Builds` (no `--enable-gpl`),
  invoked strictly as a separate child process (`bin\\ffmpeg.exe`) for yt-dlp HD video+audio muxing.
- Extracts ONLY `ffmpeg.exe` + `LICENSE.txt` (skipping `ffplay.exe` / `ffprobe.exe` / docs)
  to minimize installer size while preserving full 1080p/2K/4K YouTube & HLS muxing.
- Works identically on local developer machines and GitHub Actions `windows-latest` runners.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

FFMPEG_LGPL_ZIP_URL = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-n8.1-latest-win64-lgpl-8.1.zip"
)


def _download_file(url: str, dest: Path) -> None:
    """Downloads `url` to `dest`, preferring PowerShell native Windows TLS store on win32."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        ps_cmd = (
            "$ProgressPreference='SilentlyContinue'; "
            f"Invoke-WebRequest -UseBasicParsing -Uri '{url}' -OutFile '{dest}'"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
        )
        if res.returncode == 0 and dest.is_file() and dest.stat().st_size > 1_000_000:
            return
        print(f"[fetch_ffmpeg] PowerShell download failed ({res.stderr.strip()}); trying requests...", file=sys.stderr)

    import requests

    with requests.get(url, stream=True, timeout=180) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=256 * 1024):
                if chunk:
                    fh.write(chunk)


def ensure_ffmpeg_lgpl(out_dir: Path, *, url: str = FFMPEG_LGPL_ZIP_URL, force: bool = False) -> Path:
    """Ensures `out_dir/ffmpeg.exe` (and `FFMPEG_LICENSE.txt`) exist; downloads once if missing."""
    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    exe_dst = out_dir / "ffmpeg.exe"
    lic_dst = out_dir / "FFMPEG_LICENSE.txt"

    if not force and exe_dst.is_file() and exe_dst.stat().st_size > 5_000_000:
        print(f"[fetch_ffmpeg] Using cached LGPL ffmpeg: {exe_dst} ({exe_dst.stat().st_size / 1048576:.2f} MB)")
        return exe_dst

    print(f"[fetch_ffmpeg] Downloading official LGPL FFmpeg from:\n  {url}")
    with tempfile.TemporaryDirectory(prefix="jpd_ffmpeg_dl_") as td:
        zip_path = Path(td) / "ffmpeg-lgpl.zip"
        _download_file(url, zip_path)
        with zipfile.ZipFile(zip_path, "r") as zf:
            ffmpeg_entry = next(
                (n for n in zf.namelist() if n.lower().endswith("/bin/ffmpeg.exe")),
                None,
            )
            if not ffmpeg_entry:
                raise RuntimeError("bin/ffmpeg.exe not found in FFmpeg archive")
            lic_entry = next(
                (n for n in zf.namelist() if n.lower().endswith("/license.txt")),
                None,
            )
            tmp_exe = out_dir / "ffmpeg.exe.part"
            with zf.open(ffmpeg_entry) as src, open(tmp_exe, "wb") as dst:
                shutil.copyfileobj(src, dst, length=256 * 1024)
            os.replace(tmp_exe, exe_dst)
            if lic_entry:
                with zf.open(lic_entry) as src, open(lic_dst, "wb") as dst:
                    shutil.copyfileobj(src, dst)

    # Sanity-check extracted binary is runnable and pure LGPL (no --enable-gpl)
    ver_out = subprocess.check_output([str(exe_dst), "-version"], text=True, stderr=subprocess.STDOUT)
    first_lines = "\n".join(ver_out.splitlines()[:4])
    if "--enable-gpl" in ver_out:
        raise RuntimeError(f"Expected LGPL FFmpeg build, got GPL build:\n{first_lines}")
    print(f"[fetch_ffmpeg] Extracted LGPL ffmpeg: {exe_dst} ({exe_dst.stat().st_size / 1048576:.2f} MB)")
    print(first_lines)
    return exe_dst


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch & cache LGPL ffmpeg.exe for JPD installer packaging.")
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parents[1] / "build_cache" / "ffmpeg"),
        help="Destination directory for cached ffmpeg.exe",
    )
    parser.add_argument("--force", action="store_true", help="Re-download even if cached")
    args = parser.parse_args()
    ensure_ffmpeg_lgpl(Path(args.out_dir), force=args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
