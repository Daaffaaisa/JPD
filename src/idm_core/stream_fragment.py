"""Deterministic concurrent fragment coordinator for yt-dlp Stream HD downloads.

Provides:
- 4-worker sliding-window concurrent fragment downloads (without eager full-playlist queueing)
- Draining Pause: stops submitting new fragments on Pause, waits up to `drain_timeout_s` (8s default)
  for in-flight fragments to complete, appends contiguous fragments strictly in order, and verifies
  on-disk `.part` byte length against `.ytdl` metadata (`jpd_verified_frag_index`, `jpd_verified_bytes`,
  `jpd_clean_drain`).
- Honest Track Restart preparation: when drain times out or `.ytdl`/`.part` cannot be proven consistent,
  preserves any 100%-completed separate format tracks (`<stem>.fXXX.*`) while cleaning only the
  incomplete track artifacts.
"""

from __future__ import annotations

import concurrent.futures
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
import json
import logging
import math
import os
import threading
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

HONEST_FRAGMENT_RESTART_NOTICE = "Fragmented stream cannot resume reliably, restarting this track"
UNRELIABLE_FRAGMENT_REASON = "fragmented_stream_unreliable"

_TLS = threading.local()
_INSTALL_LOCK = threading.Lock()
_INSTALLED = False
_ORIG_DOWNLOAD_AND_APPEND: Optional[Callable[..., Any]] = None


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
        """Decides whether `ydl_hook` should raise `DownloadAborted` immediately.

        - Cancel / stale worker / post-drain-timeout abort -> always abort immediately.
        - Pause during `FragmentFD.download_and_append_fragments` -> return False so in-flight
          worker threads can finish their current fragment within `drain_timeout_s`.
        - Pause during progressive single-file HTTP (`in_fragment_fd == False`) -> abort immediately.
        """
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
    """Inspects `out_dir` before resuming a Stream HD task.

    Returns `(completed_tracks, needs_honest_track_restart, reason)`:
    - Always discovers and preserves 100%-completed separate tracks (`<out_stem>.fXXX.<ext>`
      that have no `.part`, `.ytdl`, or `-Frag` suffix and size > 0).
    - If incomplete fragmented artifacts (`.ytdl` / `-Frag` / `force_unreliable`) exist and fail
      consistency verification, deletes ONLY the incomplete track artifacts while preserving
      all 100%-completed tracks, and signals `needs_honest_track_restart = True`.
    - Progressive single-file HTTP streams (`<out_stem>.<ext>.part` without `.ytdl` or `-Frag`)
      are untouched and return `needs_honest_track_restart = False`.
    """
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
            base_final = ypath[:-5]  # strip '.ytdl'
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
    session: Optional[StreamFragSession] = getattr(_TLS, "session", None)
    if session is None:
        assert _ORIG_DOWNLOAD_AND_APPEND is not None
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

    import yt_dlp.downloader.fragment as ytdl_frag

    if not fd_self.params.get("skip_unavailable_fragments", True):
        is_fatal = lambda _: True  # noqa: E731

    decrypt_fragment = fd_self.decrypter(info_dict)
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

    def _download_one_worker(fragment: dict[str, Any]) -> tuple[dict[str, Any], int, Optional[str]]:
        f_idx = int(fragment["frag_index"])
        if not interrupt_trigger[0] or session.is_cancelled_fn() or session.abort_workers_now:
            return fragment, f_idx, None

        w_ctx = ctx.copy()
        w_ctx["fragment_index"] = f_idx
        w_ctx["last_error"] = None
        headers = ytdl_frag.HTTPHeaderDict(info_dict.get("http_headers"))
        byte_range = fragment.get("byte_range")
        if byte_range:
            headers["Range"] = "bytes=%d-%d" % (byte_range["start"], byte_range["end"] - 1)

        fatal = is_fatal(fragment.get("index") or (f_idx - 1))

        def error_callback(err: Exception, count: int, retries: int) -> None:
            if fatal and count > retries:
                _close_dest_safely()
            fd_self.report_retry(err, count, retries, f_idx, fatal)
            w_ctx["last_error"] = err

        for retry in ytdl_frag.RetryManager(fd_self.params.get("fragment_retries"), error_callback):
            if session.is_cancelled_fn() or session.abort_workers_now:
                return fragment, f_idx, None
            try:
                w_ctx["fragment_count"] = fragment.get("fragment_count")
                if not fd_self._download_fragment(
                    w_ctx,
                    fragment["url"],
                    info_dict,
                    headers,
                    info_dict.get("request_data"),
                ):
                    return fragment, f_idx, None
            except (ytdl_frag.HTTPError, ytdl_frag.IncompleteRead) as err:
                retry.error = err
                continue
            except ytdl_frag.DownloadError:
                if fatal:
                    raise
                return fragment, f_idx, None

        if w_ctx.get("fragment_filetime"):
            ctx["fragment_filetime"] = w_ctx["fragment_filetime"]
        return fragment, f_idx, w_ctx.get("fragment_filename_sanitized")

    def _append_sequential(fragment: dict[str, Any], f_idx: int, frag_filename: Optional[str]) -> bool:
        nonlocal exact_bytes, exact_frag_index
        raw_bytes: Optional[bytes] = None
        sanitized_fn = frag_filename
        if frag_filename:
            r_ctx = {
                "fragment_filename_sanitized": frag_filename,
                "live": ctx.get("live", False),
            }
            raw_bytes = fd_self._read_fragment(r_ctx)
            sanitized_fn = r_ctx.get("fragment_filename_sanitized") or frag_filename

        decrypted = decrypt_fragment(fragment, raw_bytes) if raw_bytes is not None else None
        try:
            if decrypted:
                packed = pack_func(decrypted, f_idx)
                ctx["dest_stream"].write(packed)
                ctx["dest_stream"].flush()
                exact_bytes += len(packed)
                exact_frag_index = f_idx
                _write_verified_ytdl(clean_drain=False)
                return True
            if not is_fatal(f_idx - 1):
                exact_frag_index = f_idx
                _write_verified_ytdl(clean_drain=False)
                fd_self.report_skip_fragment(f_idx, "fragment not found")
                return True
            _close_dest_safely()
            fd_self.report_error(f"fragment {f_idx} not found, unable to continue")
            return False
        finally:
            if sanitized_fn and not fd_self.params.get("keep_fragments", False):
                fd_self.try_remove(sanitized_fn)

    window_size = max(
        1,
        math.ceil(fd_self.params.get("concurrent_fragment_downloads", 1) / ctx.get("max_progress", 1)),
    )
    own_pool = tpe is None
    pool = tpe or concurrent.futures.ThreadPoolExecutor(max_workers=window_size)
    in_flight: deque[tuple[dict[str, Any], int, concurrent.futures.Future]] = deque()
    frag_iter = iter(fragments)
    exhausted = False

    session.in_fragment_fd = True
    try:
        # Mark active transfer as not-yet-drained until either finished or cleanly drained on Pause
        _write_verified_ytdl(clean_drain=False)

        while True:
            if session.is_cancelled_fn() or not interrupt_trigger[0]:
                session.abort_workers_now = True
                session.drain_consistent = False
                for _, _, fut_c in in_flight:
                    fut_c.cancel()
                if own_pool:
                    pool.shutdown(wait=False, cancel_futures=True)
                _close_dest_safely()
                raise session.abort_exc_cls("Download stopped by user")

            if session.stop_event.is_set():
                break

            while (
                len(in_flight) < window_size
                and not exhausted
                and not session.stop_event.is_set()
                and not session.is_cancelled_fn()
            ):
                nxt = next(frag_iter, None)
                if nxt is None:
                    exhausted = True
                    break
                f_idx_sub = int(nxt["frag_index"])
                fut_sub = pool.submit(_download_one_worker, nxt)
                in_flight.append((nxt, f_idx_sub, fut_sub))

            if not in_flight and exhausted:
                break

            if not in_flight:
                continue

            head_fut = in_flight[0][2]
            while not head_fut.done():
                if session.is_cancelled_fn() or session.stop_event.is_set() or not interrupt_trigger[0]:
                    break
                concurrent.futures.wait([head_fut], timeout=0.04)

            if session.is_cancelled_fn() or session.stop_event.is_set() or not interrupt_trigger[0]:
                continue

            _, _, done_fut = in_flight.popleft()
            f_dict, ret_idx, f_san = done_fut.result()
            if not _append_sequential(f_dict, ret_idx, f_san):
                if own_pool:
                    pool.shutdown(wait=False, cancel_futures=True)
                return False

        # Handle Draining Pause if stop_event triggered exit from main loop
        if session.stop_event.is_set():
            if session.is_cancelled_fn():
                session.abort_workers_now = True
                session.drain_consistent = False
                for _, _, fut_c in in_flight:
                    fut_c.cancel()
                if own_pool:
                    pool.shutdown(wait=False, cancel_futures=True)
                _close_dest_safely()
                raise session.abort_exc_cls("Download stopped by user")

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
                _, _, head_fut = in_flight[0]
                rem = drain_deadline - time.monotonic()
                if rem <= 0:
                    drain_ok = False
                    break
                try:
                    f_dict, ret_idx, f_san = head_fut.result(timeout=rem)
                except Exception as drain_exc:
                    logger.warning("Draining pause timed out or failed on fragment: %s", drain_exc)
                    drain_ok = False
                    break
                in_flight.popleft()
                if not f_san:
                    drain_ok = False
                    break
                try:
                    if not _append_sequential(f_dict, ret_idx, f_san):
                        drain_ok = False
                        break
                except Exception as app_exc:
                    logger.warning("Draining pause failed appending fragment %s: %s", ret_idx, app_exc)
                    drain_ok = False
                    break

            if drain_ok and not session.is_cancelled_fn():
                if own_pool:
                    pool.shutdown(wait=True)
                _close_dest_safely()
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
                session.abort_workers_now = True
                session.drain_consistent = False
                for _, _, fut_rem in in_flight:
                    fut_rem.cancel()
                if own_pool:
                    pool.shutdown(wait=False, cancel_futures=True)
                _close_dest_safely()
                try:
                    _write_verified_ytdl(clean_drain=False)
                except Exception:
                    pass

            raise session.abort_exc_cls("Download stopped by user")

        # Normal uninterrupted completion of all fragments in this track
        if own_pool:
            pool.shutdown(wait=True)
        if finish_func is not None:
            ctx["dest_stream"].write(finish_func())
            ctx["dest_stream"].flush()
        ctx["fragment_index"] = exact_frag_index
        ctx["complete_frags_downloaded_bytes"] = exact_bytes
        return fd_self._finish_frag_download(ctx, info_dict)
    finally:
        session.in_fragment_fd = False


def ensure_fragment_hook_installed() -> None:
    global _INSTALLED, _ORIG_DOWNLOAD_AND_APPEND
    if _INSTALLED:
        return
    with _INSTALL_LOCK:
        if _INSTALLED:
            return
        from yt_dlp.downloader.fragment import FragmentFD

        _ORIG_DOWNLOAD_AND_APPEND = FragmentFD.download_and_append_fragments
        FragmentFD.download_and_append_fragments = _managed_download_and_append_fragments  # type: ignore[assignment]
        _INSTALLED = True


@contextmanager
def stream_fragment_session(session: StreamFragSession):
    ensure_fragment_hook_installed()
    prev = getattr(_TLS, "session", None)
    _TLS.session = session
    try:
        yield session
    finally:
        _TLS.session = prev
