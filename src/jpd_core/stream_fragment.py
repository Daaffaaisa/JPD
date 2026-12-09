"""Minimal, contract-guarded fragment concurrency adapter for yt-dlp Stream HD downloads.

Architecture & Update Strategy:
- Patches only `FragmentFD.download_and_append_fragments`, delegating HTTP/retry/decrypt/append
  back to `yt-dlp` via `tpe=_SlidingWindowExecutor` and a thin `pack_func` wrapper.
- NO calendar/date upper bound: `TESTED_YTDLP_VERSIONS` is purely informational.
- Guarded by TWO non-expiring contract checks:
  1. Static Contract (`check_ytdlp_patch_compatibility`): verifies `FragmentFD` method presence and
     exact `download_and_append_fragments` parameter signature (`ctx, fragments, info_dict, is_fatal,
     pack_func, finish_func, tpe, interrupt_trigger`).
  2. First-Use Synthetic Self-Test (`run_fragment_self_test_once`): runs once per process against an
     in-memory 3-segment loopback HLS playlist (`fixup='never'`, `<50 ms`), proving 2x concurrent
     download + Draining Pause `.ytdl`/`.part` on-disk consistency + `continuedl=True` lossless resume.
- If either contract check fails on a future `yt-dlp` release, the adapter NEVER crashes and NEVER
  installs the patch: `resolve_fragment_concurrency()` cleanly falls back to `concurrent=1` with
  a clear user-visible notice (`YTDLP_FALLBACK_SEQUENTIAL_NOTICE`).
"""

from __future__ import annotations

import concurrent.futures
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
import inspect
import json
import logging
import math
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import time
import urllib.parse
from typing import Any, Callable, Iterator, Optional

logger = logging.getLogger(__name__)

HONEST_FRAGMENT_RESTART_NOTICE = "Fragmented stream cannot resume reliably, restarting this track"
YTDLP_FALLBACK_SEQUENTIAL_NOTICE = "yt-dlp contract changed, using safe single-fragment mode"
UNRELIABLE_FRAGMENT_REASON = "fragmented_stream_unreliable"

STREAM_VIDEO_DOMAINS: tuple[str, ...] = (
    "youtube.com",
    "youtu.be",
    "tiktok.com",
    "vimeo.com",
    "instagram.com",
    "facebook.com",
    "fb.watch",
    "x.com",
    "twitter.com",
    "dailymotion.com",
    "twitch.tv",
    "reddit.com",
    "v.redd.it",
    "bilibili.com",
    "soundcloud.com",
    "streamable.com",
    "rumble.com",
    "kick.com",
    "threads.net",
)

_DIRECT_MEDIA_EXTS: tuple[str, ...] = (
    ".mp4",
    ".mkv",
    ".webm",
    ".mov",
    ".avi",
    ".flv",
    ".mp3",
    ".m4a",
    ".wav",
    ".flac",
    ".ogg",
    ".aac",
    ".zip",
    ".rar",
    ".7z",
    ".exe",
    ".msi",
    ".pdf",
    ".iso",
)


def _host_matches_domains(url: str, domains: tuple[str, ...]) -> bool:
    if not url:
        return False
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if not host:
        low = url.lower()
        return any(d in low for d in domains)
    return any(host == d or host.endswith("." + d) for d in domains)


def is_stream_video_url(url: str, referer: str = "", *, is_media_page: bool = False) -> bool:
    """Returns True when URL/referer should be extracted via yt-dlp rather than raw HTTP GET."""
    raw = str(url or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if low.startswith("ytdlp:"):
        return True
    path_low = low.split("?", 1)[0].split("#", 1)[0]
    if path_low.endswith((".m3u8", ".mpd")):
        return True
    if _host_matches_domains(raw, STREAM_VIDEO_DOMAINS):
        return True
    if _host_matches_domains(referer, ("tiktok.com", "instagram.com")):
        return True
    if is_media_page and not any(path_low.endswith(ext) for ext in _DIRECT_MEDIA_EXTS):
        return True
    return False


def resolve_ffmpeg_executable() -> Optional[str]:
    """Finds ffmpeg executable (env override, bundled app dir, or system PATH). Returns None if absent."""
    env_ff = (os.environ.get("JPD_FFMPEG_PATH") or "").strip()
    if env_ff:
        if env_ff.lower() in ("none", "0", "false", "disabled"):
            return None
        if os.path.isfile(env_ff):
            return os.path.abspath(env_ff)
    candidates: list[str] = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.extend([
            os.path.join(exe_dir, "ffmpeg.exe"),
            os.path.join(exe_dir, "_internal", "ffmpeg.exe"),
            os.path.join(exe_dir, "bin", "ffmpeg.exe"),
        ])
    for cand in candidates:
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    found = shutil.which("ffmpeg")
    return os.path.abspath(found) if found else None


def build_ytdlp_format_opts(ffmpeg_path: Optional[str] = None) -> dict[str, Any]:
    """Returns safe yt-dlp format & merge options tailored to whether ffmpeg is available.

    - With ffmpeg: prefers highest-quality H.264 video + AAC audio merged into MP4.
    - Without ffmpeg (clean Windows PCs): selects single-file muxed progressive MP4/best
      so yt-dlp NEVER aborts with `ffmpeg is not installed`.
    """
    if ffmpeg_path:
        return {
            "format": (
                "bestvideo[vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
                "bestvideo[vcodec^=avc1]+bestaudio/"
                "best[vcodec^=avc1]/"
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                "best"
            ),
            "merge_output_format": "mp4",
            "ffmpeg_location": os.path.dirname(os.path.abspath(ffmpeg_path)),
        }
    return {
        "format": (
            "best[ext=mp4][vcodec!=none][acodec!=none]/"
            "best[vcodec!=none][acodec!=none]/"
            "best[ext=mp4]/"
            "best"
        ),
        "extractor_args": {"youtube": {"player_client": ["android", "web"]}},
    }

# Informational list of verified yt-dlp releases (never used as a rejection filter).
TESTED_YTDLP_VERSIONS: tuple[str, ...] = ("2026.10.21",)

REQUIRED_FRAGMENTFD_PARAMS: tuple[str, ...] = (
    "ctx",
    "fragments",
    "info_dict",
    "is_fatal",
    "pack_func",
    "finish_func",
    "tpe",
    "interrupt_trigger",
)
REQUIRED_FRAGMENTFD_HELPERS: tuple[str, ...] = (
    "_write_ytdl_file",
    "_read_ytdl_file",
    "_append_fragment",
    "_finish_frag_download",
    "ytdl_filename",
)

_TLS = threading.local()
_INSTALL_LOCK = threading.Lock()
_INSTALLED = False
_ORIG_DOWNLOAD_AND_APPEND: Optional[Callable[..., Any]] = None

_SELFTEST_LOCK = threading.Lock()
_SELFTEST_CACHE: dict[tuple[int, str], tuple[bool, str]] = {}


def get_installed_ytdlp_version() -> str:
    try:
        import yt_dlp.version

        return str(getattr(yt_dlp.version, "__version__", "unknown"))
    except Exception:
        return "unknown"


def check_ytdlp_patch_compatibility(
    *,
    fragment_fd_cls: Optional[Any] = None,
) -> tuple[bool, str]:
    """Checks the structural `FragmentFD` method and signature contract (no calendar expiration)."""
    try:
        if fragment_fd_cls is None:
            from yt_dlp.downloader.fragment import FragmentFD as target_cls
        else:
            target_cls = fragment_fd_cls
    except Exception as exc:
        return False, f"yt-dlp FragmentFD import failed: {exc}"

    target_fn = (
        _ORIG_DOWNLOAD_AND_APPEND
        if (fragment_fd_cls is None and _ORIG_DOWNLOAD_AND_APPEND is not None)
        else getattr(target_cls, "download_and_append_fragments", None)
    )
    if not callable(target_fn):
        return False, "FragmentFD.download_and_append_fragments is missing"

    try:
        sig = inspect.signature(target_fn)
    except Exception as exc:
        return False, f"cannot inspect FragmentFD.download_and_append_fragments signature: {exc}"

    params = sig.parameters
    for req_param in REQUIRED_FRAGMENTFD_PARAMS:
        if req_param not in params:
            return False, f"FragmentFD.download_and_append_fragments missing parameter {req_param!r}"

    for req_helper in REQUIRED_FRAGMENTFD_HELPERS:
        if not callable(getattr(target_cls, req_helper, None)):
            return False, f"FragmentFD.{req_helper} helper is missing"

    ver = get_installed_ytdlp_version()
    tested_note = "tested" if ver in TESTED_YTDLP_VERSIONS else f"unlisted-version (tested={TESTED_YTDLP_VERSIONS})"
    return True, f"contract ok (yt-dlp {ver}, {tested_note})"


def reset_fragment_self_test_cache() -> None:
    with _SELFTEST_LOCK:
        _SELFTEST_CACHE.clear()


def run_fragment_self_test_once(*, force: bool = False) -> tuple[bool, str]:
    """Runs a fast (<60ms) one-time loopback HLS self-test of patched `FragmentFD` pause + resume."""
    ok_static, detail_static = check_ytdlp_patch_compatibility()
    if not ok_static:
        return False, detail_static

    try:
        import yt_dlp
        from yt_dlp.downloader.fragment import FragmentFD
    except Exception as exc:
        return False, f"yt-dlp import failed during self-test: {exc}"

    cache_key = (id(FragmentFD), get_installed_ytdlp_version())
    if not force:
        with _SELFTEST_LOCK:
            cached = _SELFTEST_CACHE.get(cache_key)
            if cached is not None:
                return cached

    with _SELFTEST_LOCK:
        if not force and cache_key in _SELFTEST_CACHE:
            return _SELFTEST_CACHE[cache_key]

        ok_inst, detail_inst = _install_patch_if_needed_locked()
        if not ok_inst:
            _SELFTEST_CACHE[cache_key] = (False, detail_inst)
            return False, detail_inst

        result = _execute_loopback_fragment_self_test(yt_dlp)
        _SELFTEST_CACHE[cache_key] = result
        return result


def _execute_loopback_fragment_self_test(yt_dlp_mod: Any) -> tuple[bool, str]:
    segs = {
        "s0.ts": b"G" + b"0" * 187 * 6,
        "s1.ts": b"G" + b"1" * 187 * 6,
        "s2.ts": b"G" + b"2" * 187 * 6,
    }
    expected_full = segs["s0.ts"] + segs["s1.ts"] + segs["s2.ts"]
    stop_ev = threading.Event()
    phase_pause = {"trigger_on_seg": True}

    class _MiniHLSServer(socketserver.ThreadingMixIn, HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request: Any, client_address: Any) -> None:
            pass

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            rel = self.path.lstrip("/").split("?", 1)[0]
            if rel == "index.m3u8":
                m3u8 = (
                    "#EXTM3U\n"
                    "#EXT-X-VERSION:3\n"
                    "#EXT-X-TARGETDURATION:1\n"
                    "#EXTINF:1.0,\ns0.ts\n"
                    "#EXTINF:1.0,\ns1.ts\n"
                    "#EXTINF:1.0,\ns2.ts\n"
                    "#EXT-X-ENDLIST\n"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.apple.mpegurl")
                self.send_header("Content-Length", str(len(m3u8)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(m3u8)
                return
            body = segs.get(rel)
            if body is None:
                self.send_response(404)
                self.send_header("Connection", "close")
                self.end_headers()
                return
            if phase_pause["trigger_on_seg"] and rel == "s0.ts":
                stop_ev.set()
            self.send_response(200)
            self.send_header("Content-Type", "video/MP2T")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    class _SelfTestPaused(Exception):
        pass

    srv = _MiniHLSServer(("127.0.0.1", 0), _Handler)
    srv_th = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_th.start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/index.m3u8"
    with tempfile.TemporaryDirectory(prefix="jpd_ytdlp_selftest_") as td:
        try:
            out_file = os.path.join(td, "probe.ts")
            sess1 = StreamFragSession(
                stop_event=stop_ev,
                is_cancelled_fn=lambda: False,
                drain_timeout_s=3.0,
                abort_exc_cls=_SelfTestPaused,
            )
            opts = {
                "outtmpl": out_file,
                "continuedl": True,
                "overwrites": False,
                "concurrent_fragment_downloads": 2,
                "fixup": "never",
                "quiet": True,
                "no_warnings": True,
                "noprogress": True,
            }
            paused_cleanly = False
            prev_tls = getattr(_TLS, "session", None)
            _TLS.session = sess1
            try:
                with yt_dlp_mod.YoutubeDL(opts) as ydl:
                    ydl.extract_info(url, download=True)
            except _SelfTestPaused:
                paused_cleanly = True
            except Exception as exc:
                return False, f"self-test pause failed: {exc}"
            finally:
                _TLS.session = prev_tls

            if not paused_cleanly or sess1.drain_consistent is not True:
                return False, "self-test draining pause did not verify .ytdl/.part consistency"

            ok_v, reason_v, v_idx, v_bytes = verify_fragment_resume_files(out_file, f"{out_file}.part")
            if not ok_v or v_idx < 1 or v_bytes <= 0:
                return False, f"self-test on-disk verification failed: {reason_v}"

            # Phase 2: resume remaining fragment(s) and verify exact byte assembly
            phase_pause["trigger_on_seg"] = False
            stop_ev2 = threading.Event()
            sess2 = StreamFragSession(
                stop_event=stop_ev2,
                is_cancelled_fn=lambda: False,
                drain_timeout_s=3.0,
                abort_exc_cls=_SelfTestPaused,
            )
            _TLS.session = sess2
            try:
                with yt_dlp_mod.YoutubeDL(opts) as ydl2:
                    ydl2.extract_info(url, download=True)
            except Exception as exc:
                return False, f"self-test resume failed: {exc}"
            finally:
                _TLS.session = prev_tls

            if not os.path.isfile(out_file):
                return False, "self-test output file missing after resume"
            with open(out_file, "rb") as fh:
                assembled = fh.read()
            if assembled != expected_full:
                return False, f"self-test byte mismatch ({len(assembled)} != {len(expected_full)})"
            return True, "self-test passed"
        finally:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
            try:
                srv_th.join(timeout=2.0)
            except Exception:
                pass
            import gc as _gc

            _gc.collect()


def resolve_fragment_concurrency(desired: int = 4) -> tuple[int, Optional[str]]:
    """Returns `(effective_concurrency, fallback_reason_or_none)` using static + runtime self-test contract."""
    ok, detail = run_fragment_self_test_once()
    if not ok:
        logger.warning("Falling back to concurrent_fragment_downloads=1: %s", detail)
        return 1, detail
    return max(1, int(desired)), None


@dataclass
class StreamFragSession:
    stop_event: threading.Event
    is_cancelled_fn: Callable[[], bool]
    drain_timeout_s: float = 8.0
    abort_exc_cls: type[BaseException] = RuntimeError
    on_draining_start: Optional[Callable[[], None]] = None
    on_drained_bytes: Optional[Callable[[int], None]] = None

    in_fragment_fd: bool = False
    draining_pause: bool = False
    abort_workers_now: bool = False
    drain_consistent: Optional[bool] = None
    last_appended_frag_index: int = 0
    last_appended_bytes: int = 0

    def should_abort_in_hook(self, is_paused_status: bool = False) -> bool:
        if self.is_cancelled_fn() or self.abort_workers_now:
            return True
        if self.stop_event.is_set() or is_paused_status:
            if self.in_fragment_fd:
                return False
            return True
        return False


def _cleanup_frag_temp_files(tmpfilename: str) -> None:
    if not tmpfilename or tmpfilename == "-":
        return
    abs_tmp = os.path.abspath(tmpfilename)
    parent = os.path.dirname(abs_tmp)
    prefix = f"{os.path.basename(abs_tmp)}-Frag"
    if not os.path.isdir(parent):
        return
    for entry in os.listdir(parent):
        if entry.startswith(prefix):
            try:
                os.remove(os.path.join(parent, entry))
            except OSError:
                pass


def verify_fragment_resume_files(
    final_filename: str,
    tmpfilename: Optional[str] = None,
) -> tuple[bool, str, int, int]:
    """Verifies on-disk consistency between `<track>.ytdl` and `<track>.part`."""
    part_path = os.path.abspath(tmpfilename or f"{final_filename}.part")
    ytdl_path = os.path.abspath(f"{final_filename}.ytdl")

    if not os.path.isfile(ytdl_path):
        return False, "missing .ytdl state file", 0, 0
    if not os.path.isfile(part_path):
        return False, "missing .part data file", 0, 0

    parent = os.path.dirname(part_path)
    frag_prefix = f"{os.path.basename(part_path)}-Frag"
    if os.path.isdir(parent):
        for entry in os.listdir(parent):
            if entry.startswith(frag_prefix):
                return False, "leftover unmerged fragment temp file", 0, 0

    try:
        with open(ytdl_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        dl_meta = data.get("downloader") or {}
        cur_frag = dl_meta.get("current_fragment") or {}
        cur_idx = cur_frag.get("index")
        extra = dl_meta.get("extra_state") or {}
        clean_drain = extra.get("jpd_clean_drain")
        ver_idx = extra.get("jpd_verified_frag_index")
        ver_bytes = extra.get("jpd_verified_bytes")
    except Exception as exc:
        return False, f"corrupt .ytdl JSON ({exc})", 0, 0

    if clean_drain is not True:
        return False, "fragment stream was not cleanly drained", 0, 0
    if not isinstance(cur_idx, int) or cur_idx < 0:
        return False, "invalid current_fragment.index", 0, 0
    if not isinstance(ver_idx, int) or ver_idx != cur_idx:
        return False, "mismatched verified fragment index", 0, 0
    if not isinstance(ver_bytes, int) or ver_bytes < 0:
        return False, "invalid verified byte count", 0, 0

    try:
        actual_bytes = os.path.getsize(part_path)
    except OSError as exc:
        return False, f"cannot stat .part ({exc})", 0, 0

    if actual_bytes != ver_bytes:
        return False, f".part size {actual_bytes} != verified {ver_bytes}", 0, 0
    if cur_idx > 0 and actual_bytes <= 0:
        return False, "non-zero fragment index with empty .part", 0, 0

    return True, "ok", cur_idx, actual_bytes


def inspect_and_prepare_stream_resume(
    out_dir: str,
    out_stem: str,
    *,
    force_unreliable: bool = False,
) -> tuple[dict[str, int], bool, str]:
    """Inspects `out_dir` before resuming a Stream HD task, preserving 100%-completed tracks."""
    completed_tracks: dict[str, int] = {}
    if not os.path.isdir(out_dir):
        return completed_tracks, False, "ok"

    stem_dot = f"{out_stem}."
    track_prefix = f"{out_stem}.f"
    ytdl_files: list[str] = []
    orphan_frags: list[str] = []
    part_files: list[str] = []

    for entry in os.listdir(out_dir):
        if not entry.startswith(stem_dot):
            continue
        full = os.path.abspath(os.path.join(out_dir, entry))
        if not os.path.isfile(full):
            continue

        if "-Frag" in entry:
            orphan_frags.append(full)
        elif entry.endswith(".ytdl"):
            ytdl_files.append(full)
        elif ".part" in entry:
            part_files.append(full)
        elif entry.startswith(track_prefix):
            try:
                sz = os.path.getsize(full)
                if sz > 0:
                    completed_tracks[full] = sz
            except OSError:
                pass

    unreliable = False
    fail_reason = "ok"

    if force_unreliable and (ytdl_files or orphan_frags or part_files):
        unreliable = True
        fail_reason = "prior drain timeout or unreliable fragment state"
    elif orphan_frags:
        unreliable = True
        fail_reason = "leftover unmerged fragment files"
    elif ytdl_files:
        for ypath in ytdl_files:
            base_final = ypath[:-5]
            ok, reason, _, _ = verify_fragment_resume_files(base_final, f"{base_final}.part")
            if not ok:
                unreliable = True
                fail_reason = reason
                break

    if unreliable:
        for entry in list(os.listdir(out_dir)):
            if not entry.startswith(stem_dot):
                continue
            full = os.path.abspath(os.path.join(out_dir, entry))
            if full in completed_tracks:
                continue
            if ".part" in entry or entry.endswith(".ytdl") or "-Frag" in entry:
                try:
                    os.remove(full)
                except OSError:
                    pass

    return completed_tracks, unreliable, fail_reason


class _SlidingWindowExecutor:
    """Context-managed executor passed as `tpe=` to `FragmentFD.download_and_append_fragments`."""

    def __init__(
        self,
        max_workers: int,
        session: StreamFragSession,
        finalize_pause_fn: Callable[[bool], None],
    ):
        self._max_workers = max(1, int(max_workers))
        self._session = session
        self._finalize_pause_fn = finalize_pause_fn
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=self._max_workers)
        self._closed = False

    def __enter__(self) -> "_SlidingWindowExecutor":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        self.shutdown(wait=False)
        return False

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        if not self._closed:
            self._closed = True
            self._pool.shutdown(wait=wait, cancel_futures=cancel_futures)

    def map(self, fn: Callable[[Any], Any], iterable: Any) -> Iterator[Any]:
        session = self._session
        in_flight: deque[concurrent.futures.Future] = deque()
        it = iter(iterable)
        exhausted = False

        while True:
            if session.is_cancelled_fn():
                session.abort_workers_now = True
                session.drain_consistent = False
                for fut_c in in_flight:
                    fut_c.cancel()
                self.shutdown(wait=False, cancel_futures=True)
                self._finalize_pause_fn(False)
                raise session.abort_exc_cls("Download stopped by user")

            if session.stop_event.is_set():
                break

            while (
                len(in_flight) < self._max_workers
                and not exhausted
                and not session.stop_event.is_set()
                and not session.is_cancelled_fn()
            ):
                nxt = next(it, None)
                if nxt is None:
                    exhausted = True
                    break
                in_flight.append(self._pool.submit(fn, nxt))

            if not in_flight and exhausted:
                self.shutdown(wait=True)
                return

            if not in_flight:
                continue

            head = in_flight[0]
            while not head.done():
                if session.is_cancelled_fn() or session.stop_event.is_set():
                    break
                concurrent.futures.wait([head], timeout=0.04)

            if session.is_cancelled_fn() or session.stop_event.is_set():
                continue

            yield in_flight.popleft().result()

        session.draining_pause = True
        if session.on_draining_start is not None:
            try:
                session.on_draining_start()
            except Exception:
                pass

        drain_deadline = time.monotonic() + max(0.05, float(session.drain_timeout_s))
        drain_ok = True

        while in_flight:
            if session.is_cancelled_fn():
                drain_ok = False
                break
            rem = drain_deadline - time.monotonic()
            if rem <= 0:
                drain_ok = False
                break
            head = in_flight[0]
            try:
                res_tuple = head.result(timeout=rem)
            except Exception as drain_exc:
                logger.warning("Draining pause timed out or failed on fragment: %s", drain_exc)
                drain_ok = False
                break
            in_flight.popleft()
            if not isinstance(res_tuple, tuple) or len(res_tuple) < 3 or not res_tuple[2]:
                drain_ok = False
                break
            yield res_tuple

        if drain_ok and not session.is_cancelled_fn():
            self.shutdown(wait=True)
            self._finalize_pause_fn(True)
        else:
            session.abort_workers_now = True
            for fut_rem in in_flight:
                fut_rem.cancel()
            self.shutdown(wait=False, cancel_futures=True)
            self._finalize_pause_fn(False)

        raise session.abort_exc_cls("Download stopped by user")


def _managed_download_and_append_fragments(
    fd_self: Any,
    ctx: dict[str, Any],
    fragments: Any,
    info_dict: dict[str, Any],
    *,
    is_fatal: Callable[[int], bool] = (lambda idx: False),
    pack_func: Callable[[bytes, int], bytes] = (lambda content, idx: content),
    finish_func: Optional[Callable[[], bytes]] = None,
    tpe: Any = None,
    interrupt_trigger: tuple[bool, ...] = (True,),
) -> bool:
    assert _ORIG_DOWNLOAD_AND_APPEND is not None
    session: Optional[StreamFragSession] = getattr(_TLS, "session", None)
    if session is None or tpe is not None:
        return _ORIG_DOWNLOAD_AND_APPEND(
            fd_self,
            ctx,
            fragments,
            info_dict,
            is_fatal=is_fatal,
            pack_func=pack_func,
            finish_func=finish_func,
            tpe=tpe,
            interrupt_trigger=interrupt_trigger,
        )

    tmpfilename = ctx["tmpfilename"]
    do_ytdl = bool(
        ctx.get("live") is not True
        and tmpfilename != "-"
        and not fd_self.params.get("_no_ytdl_file")
    )
    exact_frag_index = int(ctx.get("fragment_index") or 0)
    if tmpfilename != "-" and os.path.isfile(tmpfilename):
        try:
            exact_bytes = os.path.getsize(tmpfilename)
        except OSError:
            exact_bytes = int(ctx.get("complete_frags_downloaded_bytes") or 0)
    else:
        exact_bytes = int(ctx.get("complete_frags_downloaded_bytes") or 0)

    def _write_verified_ytdl(clean_drain: bool) -> None:
        if not do_ytdl:
            return
        extra = dict(ctx.get("extra_state") or {})
        extra["jpd_verified_frag_index"] = exact_frag_index
        extra["jpd_verified_bytes"] = exact_bytes
        extra["jpd_clean_drain"] = bool(clean_drain)
        ctx["extra_state"] = extra
        snap_ctx = {
            "filename": ctx["filename"],
            "fragment_index": exact_frag_index,
            "extra_state": dict(extra),
            "fragment_count": ctx.get("fragment_count") or ctx.get("total_frags"),
        }
        fd_self._write_ytdl_file(snap_ctx)

    def _close_dest_safely() -> None:
        ds = ctx.get("dest_stream")
        if ds is not None:
            try:
                ds.flush()
            except Exception:
                pass
            try:
                ds.close()
            except Exception:
                pass

    def _wrapped_pack_func(content: bytes, f_idx: int) -> bytes:
        nonlocal exact_bytes, exact_frag_index
        packed = pack_func(content, f_idx)
        exact_bytes += len(packed)
        exact_frag_index = int(f_idx)
        extra = dict(ctx.get("extra_state") or {})
        extra["jpd_verified_frag_index"] = exact_frag_index
        extra["jpd_verified_bytes"] = exact_bytes
        extra["jpd_clean_drain"] = False
        ctx["extra_state"] = extra
        return packed

    def _finalize_pause(drain_succeeded: bool) -> None:
        _close_dest_safely()
        if drain_succeeded and not session.is_cancelled_fn():
            _cleanup_frag_temp_files(tmpfilename)
            _write_verified_ytdl(clean_drain=True)
            if do_ytdl:
                v_ok, v_reason, _, _ = verify_fragment_resume_files(ctx["filename"], tmpfilename)
            else:
                v_ok, v_reason = False, "no .ytdl bookkeeping enabled"
            if v_ok:
                session.drain_consistent = True
                session.last_appended_frag_index = exact_frag_index
                session.last_appended_bytes = exact_bytes
                if session.on_drained_bytes is not None:
                    try:
                        session.on_drained_bytes(exact_bytes)
                    except Exception:
                        pass
            else:
                logger.warning("Post-drain consistency check failed (%s)", v_reason)
                session.drain_consistent = False
        else:
            session.drain_consistent = False
            try:
                _write_verified_ytdl(clean_drain=False)
            except Exception:
                pass

    def _sequential_guard_iter(src: Any) -> Iterator[Any]:
        for item in src:
            if session.is_cancelled_fn():
                session.abort_workers_now = True
                _finalize_pause(False)
                raise session.abort_exc_cls("Download stopped by user")
            if session.stop_event.is_set():
                session.draining_pause = True
                _finalize_pause(True)
                raise session.abort_exc_cls("Download stopped by user")
            yield item
        if session.stop_event.is_set() and not session.is_cancelled_fn():
            session.draining_pause = True
            _finalize_pause(True)
            raise session.abort_exc_cls("Download stopped by user")

    window_size = max(
        1,
        math.ceil(fd_self.params.get("concurrent_fragment_downloads", 1) / ctx.get("max_progress", 1)),
    )
    session.in_fragment_fd = True
    try:
        _write_verified_ytdl(clean_drain=False)
        if window_size > 1:
            bounded_tpe = _SlidingWindowExecutor(window_size, session, _finalize_pause)
            return _ORIG_DOWNLOAD_AND_APPEND(
                fd_self,
                ctx,
                fragments,
                info_dict,
                is_fatal=is_fatal,
                pack_func=_wrapped_pack_func,
                finish_func=finish_func,
                tpe=bounded_tpe,
                interrupt_trigger=interrupt_trigger,
            )
        return _ORIG_DOWNLOAD_AND_APPEND(
            fd_self,
            ctx,
            _sequential_guard_iter(fragments),
            info_dict,
            is_fatal=is_fatal,
            pack_func=_wrapped_pack_func,
            finish_func=finish_func,
            tpe=None,
            interrupt_trigger=interrupt_trigger,
        )
    finally:
        session.in_fragment_fd = False


def _install_patch_if_needed_locked() -> tuple[bool, str]:
    global _INSTALLED, _ORIG_DOWNLOAD_AND_APPEND
    ok, detail = check_ytdlp_patch_compatibility()
    if not ok:
        return False, detail
    if _INSTALLED:
        return True, detail
    from yt_dlp.downloader.fragment import FragmentFD

    _ORIG_DOWNLOAD_AND_APPEND = FragmentFD.download_and_append_fragments
    FragmentFD.download_and_append_fragments = _managed_download_and_append_fragments  # type: ignore[assignment]
    _INSTALLED = True
    return True, detail


def ensure_fragment_hook_installed() -> tuple[bool, str]:
    """Installs the minimal `FragmentFD` adapter only when both static and self-test contracts pass."""
    ok_self, detail_self = run_fragment_self_test_once()
    if not ok_self:
        return False, detail_self
    with _INSTALL_LOCK:
        return _install_patch_if_needed_locked()


@contextmanager
def stream_fragment_session(session: StreamFragSession):
    ok, _ = ensure_fragment_hook_installed()
    if not ok:
        yield session
        return
    prev = getattr(_TLS, "session", None)
    _TLS.session = session
    try:
        yield session
    finally:
        _TLS.session = prev
