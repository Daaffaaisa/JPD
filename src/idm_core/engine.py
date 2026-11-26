from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import errno
import hashlib
import os
import re
import shutil
import threading
import time
from typing import Callable, Optional
import urllib.parse

import requests
from requests.adapters import HTTPAdapter, Retry


def _fs_path(path: str) -> str:
    """Normalizes path and adds Windows extended-length prefix (\\\\?\\) when needed."""
    abs_p = os.path.abspath(path)
    if os.name == "nt" and len(abs_p) >= 240 and not abs_p.startswith("\\\\?\\"):
        if abs_p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_p[2:]
        return "\\\\?\\" + abs_p
    return abs_p


def _is_disk_full_oserror(exc: BaseException) -> bool:
    if isinstance(exc, InsufficientDiskSpaceError):
        return True
    err_no = getattr(exc, "errno", None)
    win_err = getattr(exc, "winerror", None)
    return err_no == errno.ENOSPC or win_err in (112, 39)


def _check_disk_space(dest_dir: str, needed_bytes: int) -> None:
    if needed_bytes <= 0:
        return
    probe_dir = os.path.abspath(dest_dir)
    while probe_dir and not os.path.exists(_fs_path(probe_dir)):
        parent = os.path.dirname(probe_dir)
        if parent == probe_dir:
            break
        probe_dir = parent
    if not probe_dir or not os.path.exists(_fs_path(probe_dir)):
        return
    usage = shutil.disk_usage(_fs_path(probe_dir))
    if usage.free < needed_bytes:
        raise InsufficientDiskSpaceError(
            f"Insufficient disk space in '{probe_dir}': need {needed_bytes} bytes, available {usage.free} bytes"
        )


def _safe_remove_dir(path: Optional[str]) -> None:
    if not path:
        return
    fs_p = _fs_path(path)
    if os.path.exists(fs_p):
        shutil.rmtree(fs_p, ignore_errors=True)


def _safe_remove_file(path: Optional[str]) -> None:
    if not path:
        return
    fs_p = _fs_path(path)
    try:
        if os.path.isfile(fs_p):
            os.remove(fs_p)
    except Exception:
        pass


@dataclass
class DownloadResult:
    success: bool
    bytes_downloaded: int
    num_parts: int
    output_path: str
    error: Optional[str] = None
    final_url: Optional[str] = None
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    resume_supported: Optional[bool] = None
    parts_dir: Optional[str] = None
    part_ranges: Optional[list[dict]] = None
    notice: Optional[str] = None


class Non206RangeResponseError(Exception):
    pass


class FileChangedOnServerError(Exception):
    pass


class ResumeNotSupportedError(Exception):
    pass


class InsufficientDiskSpaceError(OSError):
    pass


class _PartRateOrRangeRejectedError(Exception):
    pass


class DownloadEngine:
    """Core download engine supporting parallel chunked downloads via HTTP Range + safe Resume."""

    MERGE_BUFFER_SIZE = 16 * 1024 * 1024  # 16 MB streaming merge buffer

    def _create_session(self) -> requests.Session:
        s = requests.Session()
        adapter = HTTPAdapter(
            pool_connections=32,
            pool_maxsize=32,
            max_retries=Retry(
                total=0,
                connect=1,
                read=0,
                status=0,
            ),
        )
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
            "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        })
        return s

    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or self._create_session()

    def get_filename(self, url: str) -> str:
        """Determines proper filename from Content-Disposition, URL path, query params, or MIME type."""
        try:
            parsed = urllib.parse.urlparse(url)
            base = os.path.basename(parsed.path)

            qs = urllib.parse.parse_qs(parsed.query)
            query_ext = ""
            for k in ["format", "ext", "extension"]:
                if k in qs and qs[k][0]:
                    fmt = qs[k][0].lower().strip(".")
                    if fmt in ["jpg", "jpeg", "png", "webp", "gif", "svg", "avif", "mp4", "mp3", "pdf", "zip"]:
                        query_ext = f".{fmt}"
                        break

            resp = self.session.head(url, headers={"Accept-Encoding": "identity"}, allow_redirects=True, timeout=10)
            if resp.status_code >= 400:
                resp = self.session.get(url, headers={"Accept-Encoding": "identity"}, stream=True, allow_redirects=True, timeout=10)

            try:
                cd = resp.headers.get("Content-Disposition", "")
                if cd:
                    m = re.search(r'filename\*?=(?:UTF-8\'\')?["\']?([^"\';\r\n]+)["\']?', cd, re.IGNORECASE)
                    if m:
                        name = urllib.parse.unquote(m.group(1).strip())
                        if name:
                            return os.path.basename(name)

                final_parsed = urllib.parse.urlparse(resp.url or url)
                final_base = os.path.basename(final_parsed.path) or base

                if final_base and "." in final_base:
                    return urllib.parse.unquote(final_base)

                if query_ext:
                    fname = final_base if final_base else "image"
                    return f"{fname}{query_ext}"

                ct = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                mime_map = {
                    "image/jpeg": ".jpg",
                    "image/jpg": ".jpg",
                    "image/png": ".png",
                    "image/webp": ".webp",
                    "image/gif": ".gif",
                    "image/svg+xml": ".svg",
                    "image/avif": ".avif",
                    "image/bmp": ".bmp",
                    "image/x-icon": ".ico",
                    "video/mp4": ".mp4",
                    "video/webm": ".webm",
                    "video/x-matroska": ".mkv",
                    "audio/mpeg": ".mp3",
                    "audio/mp4": ".m4a",
                    "audio/ogg": ".ogg",
                    "audio/wav": ".wav",
                    "application/zip": ".zip",
                    "application/x-rar-compressed": ".rar",
                    "application/x-7z-compressed": ".7z",
                    "application/pdf": ".pdf",
                }
                ext = mime_map.get(ct, "")
                if final_base and ext:
                    return f"{final_base}{ext}"
                if ext:
                    prefix = "image" if "image" in ct else "download"
                    return f"{prefix}{ext}"
                return final_base if final_base else "download.bin"
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        except Exception:
            parsed = urllib.parse.urlparse(url)
            base = os.path.basename(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)
            for k in ["format", "ext", "extension"]:
                if k in qs and qs[k][0]:
                    fmt = qs[k][0].lower().strip(".")
                    if fmt in ["jpg", "jpeg", "png", "webp", "gif", "svg", "avif", "mp4", "mp3", "pdf", "zip"]:
                        fname = base if base else "image"
                        return f"{fname}.{fmt}"
            return base if base else "download.bin"

    def probe_info(
        self,
        url: str,
        headers: Optional[dict] = None,
        timeout: tuple[float, float] = (5.0, 10.0),
        session: Optional[requests.Session] = None,
        allow_get_fallback: bool = True,
    ) -> dict:
        """Probes URL via HEAD (with stream GET fallback) for size, Range support, validators, and redirects."""
        s = session or self.session
        req_headers = {"Accept-Encoding": "identity"}
        if headers:
            req_headers.update(headers)
        try:
            resp = s.head(url, headers=req_headers, allow_redirects=True, timeout=timeout)
            used_get = False
            try:
                if resp.status_code >= 400 and allow_get_fallback:
                    resp.close()
                    resp = s.get(url, headers=req_headers, stream=True, allow_redirects=True, timeout=timeout)
                    used_get = True

                if resp.status_code >= 400:
                    return {
                        "ok": False,
                        "status_code": int(resp.status_code),
                        "final_url": resp.url or url,
                        "content_length": 0,
                        "accept_ranges": False,
                        "etag": None,
                        "last_modified": None,
                        "used_get": used_get,
                    }

                raw_cl = resp.headers.get("Content-Length", "0")
                try:
                    content_length = max(0, int(raw_cl))
                except Exception:
                    content_length = 0
                accept_ranges = resp.headers.get("Accept-Ranges", "").strip().lower() == "bytes"
                etag = (resp.headers.get("ETag") or "").strip() or None
                last_modified = (resp.headers.get("Last-Modified") or "").strip() or None
                return {
                    "ok": True,
                    "status_code": int(resp.status_code),
                    "final_url": resp.url or url,
                    "content_length": content_length,
                    "accept_ranges": accept_ranges,
                    "etag": etag,
                    "last_modified": last_modified,
                    "used_get": used_get,
                }
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        except Exception as exc:
            return {
                "ok": False,
                "status_code": 0,
                "final_url": url,
                "content_length": 0,
                "accept_ranges": False,
                "etag": None,
                "last_modified": None,
                "used_get": False,
                "error": str(exc),
            }

    def probe(self, url: str, headers: Optional[dict] = None) -> tuple[int, bool]:
        """Probes the remote URL for Content-Length and Range support."""
        info = self.probe_info(url, headers=headers)
        return int(info.get("content_length", 0) or 0), bool(info.get("accept_ranges", False))

    @staticmethod
    def part_dir_for_task(output_path: str, task_id: Optional[str]) -> str:
        out_dir = os.path.dirname(os.path.abspath(output_path))
        if task_id:
            safe_tid = re.sub(r"[^A-Za-z0-9_-]", "_", str(task_id))
            return os.path.join(out_dir, f".jpd_{safe_tid}")
        digest = hashlib.sha1(os.path.abspath(output_path).encode("utf-8", errors="ignore")).hexdigest()[:10]
        return os.path.join(out_dir, f".jpd_direct_{digest}")

    @staticmethod
    def reconcile_part_file(part_file: str, recorded_bytes: int, max_len: int = 0) -> int:
        """Ensures part_file size matches recorded_bytes; truncates overshoot, updates undershoot."""
        rec = max(0, int(recorded_bytes or 0))
        if max_len > 0:
            rec = min(rec, max_len)
        fs_pf = _fs_path(part_file)
        if os.path.exists(fs_pf):
            actual = os.path.getsize(fs_pf)
            if actual > rec:
                with open(fs_pf, "r+b") as f:
                    f.truncate(rec)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                return rec
            return actual
        return 0

    @staticmethod
    def _parse_content_range_total(header_val: str) -> Optional[int]:
        if not header_val:
            return None
        m = re.search(r"/(\d+)\s*$", header_val.strip())
        if m:
            try:
                return int(m.group(1))
            except Exception:
                return None
        return None

    @staticmethod
    def _sleep_interruptible(stop_event: Optional[threading.Event], delay_s: float) -> bool:
        """Sleeps up to delay_s checking stop_event frequently; returns True if stopped."""
        if delay_s <= 0:
            return bool(stop_event and stop_event.is_set())
        if stop_event is not None:
            return stop_event.wait(delay_s)
        time.sleep(delay_s)
        return False

    def _download_part(
        self,
        url: str,
        start: int,
        end: int,
        part_file: str,
        progress_callback=None,
        stop_event: Optional[threading.Event] = None,
        headers: Optional[dict] = None,
        direct_write: bool = False,
        session: Optional[requests.Session] = None,
        speed_limit_bps: int = 0,
        *,
        existing_bytes: int = 0,
        if_range: Optional[str] = None,
        expected_etag: Optional[str] = None,
        expected_last_modified: Optional[str] = None,
        expected_total: int = 0,
        is_resuming: bool = False,
        validate_existing: bool = False,
        timeout: tuple[float, float] = (8.0, 15.0),
        max_retries: int = 3,
        backoff_factor: float = 0.3,
        meta_sink: Optional[dict] = None,
    ) -> int:
        part_len = max(0, end - start + 1)
        fs_pf = _fs_path(part_file)
        cur_written = self.reconcile_part_file(part_file, existing_bytes, max_len=part_len) if validate_existing else max(0, int(existing_bytes or 0))
        if cur_written >= part_len and part_len > 0:
            return part_len

        s = session or self.session
        last_err: Optional[Exception] = None

        for attempt in range(max(0, int(max_retries)) + 1):
            if stop_event and stop_event.is_set():
                return cur_written

            # Re-check disk size on retry so only missing tail bytes are requested
            if attempt > 0 and not direct_write:
                cur_written = os.path.getsize(fs_pf) if os.path.exists(fs_pf) else 0
                cur_written = min(cur_written, part_len)
                if cur_written >= part_len and part_len > 0:
                    return part_len

            req_start = start + cur_written
            req_headers = {
                "Range": f"bytes={req_start}-{end}",
                "Accept-Encoding": "identity",
            }
            had_saved_data = bool(is_resuming or cur_written > 0)
            if had_saved_data and if_range:
                req_headers["If-Range"] = if_range
            if headers:
                req_headers.update(headers)

            resp = None
            try:
                resp = s.get(url, headers=req_headers, stream=True, allow_redirects=True, timeout=timeout)
                if stop_event and stop_event.is_set():
                    return cur_written

                resp_etag = (resp.headers.get("ETag") or "").strip() or None
                resp_lm = (resp.headers.get("Last-Modified") or "").strip() or None
                resp_cl_str = resp.headers.get("Content-Length", "")
                resp_cl = int(resp_cl_str) if str(resp_cl_str).strip().isdigit() else None

                if resp.status_code == 200:
                    if had_saved_data:
                        etag_changed = bool(expected_etag and resp_etag and resp_etag != expected_etag)
                        lm_changed = bool((not expected_etag) and expected_last_modified and resp_lm and resp_lm != expected_last_modified)
                        size_changed = bool(expected_total > 0 and resp_cl is not None and resp_cl != expected_total)
                        if etag_changed or lm_changed or size_changed or (if_range and resp_etag is not None and resp_etag != if_range):
                            raise FileChangedOnServerError("File changed on server, restarting")
                        raise ResumeNotSupportedError("Server does not support resume, restarting")
                    if req_start > 0:
                        raise Non206RangeResponseError("Server returned 200 OK instead of 206 Partial Content")

                if resp.status_code in (412, 416) and had_saved_data:
                    raise FileChangedOnServerError("File changed on server, restarting")

                if resp.status_code in (429, 503):
                    resp.raise_for_status()

                resp.raise_for_status()

                if resp.status_code == 206 and had_saved_data:
                    cr_total = self._parse_content_range_total(resp.headers.get("Content-Range", ""))
                    if expected_etag and resp_etag and resp_etag != expected_etag:
                        raise FileChangedOnServerError("File changed on server, restarting")
                    if (not expected_etag) and expected_last_modified and resp_lm and resp_lm != expected_last_modified:
                        raise FileChangedOnServerError("File changed on server, restarting")
                    if expected_total > 0 and cr_total is not None and cr_total != expected_total:
                        raise FileChangedOnServerError("File changed on server, restarting")

                if meta_sink is not None:
                    if resp.url and not meta_sink.get("final_url"):
                        meta_sink["final_url"] = resp.url
                    if resp_etag and not meta_sink.get("etag"):
                        meta_sink["etag"] = resp_etag
                    if resp_lm and not meta_sink.get("last_modified"):
                        meta_sink["last_modified"] = resp_lm

                if direct_write:
                    open_mode = "r+b"
                elif cur_written > 0 and os.path.exists(fs_pf):
                    open_mode = "ab"
                else:
                    open_mode = "wb"

                os.makedirs(_fs_path(os.path.dirname(os.path.abspath(part_file))), exist_ok=True)
                with open(fs_pf, open_mode) as f:
                    try:
                        if direct_write:
                            f.seek(req_start)
                        for chunk in resp.iter_content(chunk_size=16384):
                            if not chunk:
                                if stop_event and stop_event.is_set():
                                    return cur_written
                                continue
                            remaining = part_len - cur_written
                            if remaining <= 0:
                                break
                            if len(chunk) > remaining:
                                chunk = chunk[:remaining]
                            if speed_limit_bps and speed_limit_bps > 0:
                                delay = min(0.2, len(chunk) / float(speed_limit_bps))
                                if self._sleep_interruptible(stop_event, delay):
                                    # Still flush already-received chunk to disk so bytes sent by server aren't wasted
                                    f.write(chunk)
                                    cur_written += len(chunk)
                                    if progress_callback:
                                        progress_callback(len(chunk))
                                    return cur_written
                            f.write(chunk)
                            cur_written += len(chunk)
                            if progress_callback:
                                progress_callback(len(chunk))
                            if cur_written >= part_len or (stop_event and stop_event.is_set()):
                                break
                    finally:
                        try:
                            f.flush()
                            os.fsync(f.fileno())
                        except Exception:
                            pass

                if stop_event and stop_event.is_set():
                    return cur_written
                if part_len > 0 and cur_written < part_len:
                    raise requests.exceptions.ChunkedEncodingError(
                        f"Incomplete part transfer ({cur_written}/{part_len} bytes)"
                    )
                return cur_written

            except (
                Non206RangeResponseError,
                FileChangedOnServerError,
                ResumeNotSupportedError,
                InsufficientDiskSpaceError,
            ):
                raise
            except requests.exceptions.HTTPError as exc:
                status_c = getattr(getattr(exc, "response", None), "status_code", 0) or 0
                if status_c in (429, 503, 403, 404, 401):
                    raise
                last_err = exc
            except OSError as exc:
                if _is_disk_full_oserror(exc):
                    raise InsufficientDiskSpaceError(str(exc)) from exc
                last_err = exc
            except Exception as exc:
                if _is_disk_full_oserror(exc):
                    raise InsufficientDiskSpaceError(str(exc)) from exc
                last_err = exc
            finally:
                if resp is not None:
                    try:
                        resp.close()
                    except Exception:
                        pass

            if stop_event and stop_event.is_set():
                return cur_written
            if attempt < max_retries:
                wait_s = min(5.0, float(backoff_factor) * (2 ** attempt))
                if self._sleep_interruptible(stop_event, wait_s):
                    return cur_written

        if last_err is not None:
            raise last_err
        return cur_written

    def download(
        self,
        url: str,
        output_path: str,
        num_parts: int = 4,
        progress_callback: Optional[Callable[[int], None]] = None,
        stop_event: Optional[threading.Event] = None,
        headers: Optional[dict] = None,
        known_size: Optional[int] = None,
        part_progress_callback: Optional[Callable[[list[dict]], None]] = None,
        speed_limit_bps: int = 0,
        *,
        task_id: Optional[str] = None,
        resume_state: Optional[dict] = None,
        metadata_callback: Optional[Callable[[dict], None]] = None,
        notice_callback: Optional[Callable[[str], None]] = None,
        phase_callback: Optional[Callable[[str], None]] = None,
        timeout: tuple[float, float] = (8.0, 15.0),
        max_retries: int = 3,
        backoff_factor: float = 0.3,
    ) -> DownloadResult:
        abs_out = os.path.abspath(output_path)
        dest_dir = os.path.dirname(abs_out)
        parts_dir = (resume_state or {}).get("parts_dir") or self.part_dir_for_task(abs_out, task_id)

        if stop_event and stop_event.is_set():
            prev_dl = int((resume_state or {}).get("bytes_downloaded", 0) or 0)
            return DownloadResult(
                success=False,
                bytes_downloaded=prev_dl,
                num_parts=num_parts,
                output_path=abs_out,
                error="Download stopped by user",
                parts_dir=parts_dir,
            )

        os.makedirs(_fs_path(dest_dir), exist_ok=True)
        active_session = self._create_session()
        active_url = url
        saved_resume = dict(resume_state or {})
        saved_ranges = saved_resume.get("part_ranges")
        has_saved_ranges = bool(isinstance(saved_ranges, list) and len(saved_ranges) > 0 and saved_resume.get("parts_dir"))
        was_non_resumable = saved_resume.get("resume_supported") is False

        etag_val: Optional[str] = saved_resume.get("etag")
        lm_val: Optional[str] = saved_resume.get("last_modified")
        final_url_val: str = saved_resume.get("final_url") or url
        notice_msg: Optional[str] = None
        is_resuming_parts = False
        probe_had_4xx = False

        def emit_notice(msg: str):
            nonlocal notice_msg
            notice_msg = msg
            if notice_callback:
                try:
                    notice_callback(msg)
                except Exception:
                    pass

        def emit_meta(payload: dict):
            if metadata_callback:
                try:
                    metadata_callback(payload)
                except Exception:
                    pass

        def emit_phase(phase: str):
            if phase_callback:
                try:
                    phase_callback(phase)
                except Exception:
                    pass

        try:
            emit_phase("downloading")

            if was_non_resumable:
                _safe_remove_dir(parts_dir)
                saved_ranges = None
                has_saved_ranges = False
                if int(saved_resume.get("bytes_downloaded", 0) or 0) > 0 or saved_resume.get("parts_dir"):
                    emit_notice("Server does not support resume, restarting")
                if progress_callback:
                    progress_callback(-1)

            if has_saved_ranges:
                total_size = int(saved_resume.get("total_bytes") or known_size or 0)
                head_chk = self.probe_info(
                    url,
                    headers=headers,
                    timeout=timeout,
                    session=active_session,
                    allow_get_fallback=False,
                )
                if stop_event and stop_event.is_set():
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=int(saved_resume.get("bytes_downloaded", 0) or 0),
                        num_parts=len(saved_ranges),
                        output_path=abs_out,
                        error="Download stopped by user",
                        final_url=final_url_val,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=True,
                        parts_dir=parts_dir,
                        part_ranges=saved_ranges,
                    )

                if head_chk.get("ok"):
                    new_etag = head_chk.get("etag")
                    new_lm = head_chk.get("last_modified")
                    new_cl = int(head_chk.get("content_length") or 0)
                    new_ar = bool(head_chk.get("accept_ranges"))
                    changed = (
                        bool(etag_val and new_etag and new_etag != etag_val)
                        or bool((not etag_val) and lm_val and new_lm and new_lm != lm_val)
                        or bool(total_size > 0 and new_cl > 0 and new_cl != total_size)
                    )
                    if changed:
                        _safe_remove_dir(parts_dir)
                        saved_ranges = None
                        has_saved_ranges = False
                        emit_notice("File changed on server, restarting")
                        if progress_callback:
                            progress_callback(-1)
                        total_size = new_cl
                        range_supported = new_ar
                        etag_val = new_etag
                        lm_val = new_lm
                        final_url_val = head_chk.get("final_url") or url
                    elif not new_ar:
                        _safe_remove_dir(parts_dir)
                        saved_ranges = None
                        has_saved_ranges = False
                        emit_notice("Server does not support resume, restarting")
                        if progress_callback:
                            progress_callback(-1)
                        total_size = new_cl
                        range_supported = False
                        etag_val = new_etag
                        lm_val = new_lm
                        final_url_val = head_chk.get("final_url") or url
                    else:
                        final_url_val = head_chk.get("final_url") or final_url_val
                        etag_val = new_etag or etag_val
                        lm_val = new_lm or lm_val
                        range_supported = True
                        is_resuming_parts = True
                else:
                    # HEAD not supported or failed: rely on Range + If-Range GET headers directly
                    range_supported = True
                    is_resuming_parts = True
            elif known_size and known_size > 0 and not was_non_resumable:
                total_size = int(known_size)
                range_supported = True
            else:
                probe_overridden = getattr(self.probe, "__func__", None) is not DownloadEngine.probe
                if probe_overridden:
                    total_size, range_supported = self.probe(url, headers=headers)
                    final_url_val = url
                else:
                    pinfo = self.probe_info(url, headers=headers, timeout=timeout, session=active_session)
                    total_size = int(pinfo.get("content_length", 0) or 0)
                    range_supported = bool(pinfo.get("accept_ranges", False))
                    etag_val = pinfo.get("etag")
                    lm_val = pinfo.get("last_modified")
                    final_url_val = pinfo.get("final_url") or url
                    probe_had_4xx = (not pinfo.get("ok", True)) and int(pinfo.get("status_code", 0) or 0) >= 400

            active_url = final_url_val or url

            if stop_event and stop_event.is_set():
                return DownloadResult(
                    success=False,
                    bytes_downloaded=int(saved_resume.get("bytes_downloaded", 0) or 0),
                    num_parts=num_parts,
                    output_path=abs_out,
                    error="Download stopped by user",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=range_supported if range_supported is False else None,
                    parts_dir=parts_dir,
                )

            if is_resuming_parts and saved_ranges:
                effective_parts = len(saved_ranges)
            elif total_size > 0:
                if total_size < 1000:
                    effective_parts = 1
                elif total_size < 5 * 1024 * 1024:
                    effective_parts = min(num_parts, 8)
                else:
                    effective_parts = num_parts
            else:
                effective_parts = num_parts

            # Disk space check before starting/resuming transfer
            if total_size > 0:
                saved_so_far = 0
                if is_resuming_parts and saved_ranges:
                    saved_so_far = sum(
                        self.reconcile_part_file(
                            pr.get("part_file") or os.path.join(parts_dir, f"part_{i}.tmp"),
                            int(pr.get("downloaded", 0) or 0),
                            max(0, int(pr.get("end_byte", pr.get("end", -1)) or -1) - int(pr.get("start_byte", pr.get("start", 0)) or 0) + 1),
                        )
                        for i, pr in enumerate(saved_ranges)
                    )
                needed_before_start = max(0, total_size - saved_so_far)
                try:
                    _check_disk_space(dest_dir, needed_before_start)
                except InsufficientDiskSpaceError as exc:
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=saved_so_far,
                        num_parts=effective_parts,
                        output_path=abs_out,
                        error=str(exc),
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=range_supported,
                        parts_dir=parts_dir,
                        part_ranges=saved_ranges,
                        notice=notice_msg,
                    )

            def _do_single_stream(resume_supported_flag: bool = False) -> DownloadResult:
                nonlocal active_url, etag_val, lm_val
                os.makedirs(_fs_path(parts_dir), exist_ok=True)
                stream_part = os.path.join(parts_dir, "stream.part")
                fs_stream_part = _fs_path(stream_part)
                downloaded = 0
                try:
                    stream_headers = {"Accept-Encoding": "identity"}
                    if headers:
                        stream_headers.update(headers)
                    resp = active_session.get(active_url, headers=stream_headers, stream=True, allow_redirects=True, timeout=timeout)
                    try:
                        resp.raise_for_status()
                        active_url = resp.url or active_url
                        etag_val = (resp.headers.get("ETag") or "").strip() or etag_val
                        lm_val = (resp.headers.get("Last-Modified") or "").strip() or lm_val
                        cl_hdr = resp.headers.get("Content-Length")
                        stream_total = int(cl_hdr) if (cl_hdr and str(cl_hdr).strip().isdigit()) else total_size
                        ar_hdr = resp.headers.get("Accept-Ranges", "").strip().lower() == "bytes"
                        res_flag = bool(resume_supported_flag or ar_hdr)
                        if stream_total > 0:
                            _check_disk_space(dest_dir, stream_total)

                        emit_meta({
                            "final_url": active_url,
                            "etag": etag_val,
                            "last_modified": lm_val,
                            "total_bytes": stream_total,
                            "resume_supported": res_flag,
                            "num_parts": 1,
                            "parts_dir": parts_dir,
                            "part_ranges": None,
                        })

                        with open(fs_stream_part, "wb") as f:
                            try:
                                for chunk in resp.iter_content(chunk_size=16384):
                                    if chunk:
                                        if speed_limit_bps and speed_limit_bps > 0:
                                            delay = min(0.2, len(chunk) / float(speed_limit_bps))
                                            if self._sleep_interruptible(stop_event, delay):
                                                f.write(chunk)
                                                downloaded += len(chunk)
                                                if progress_callback:
                                                    progress_callback(len(chunk))
                                                break
                                        f.write(chunk)
                                        downloaded += len(chunk)
                                        if progress_callback:
                                            progress_callback(len(chunk))
                                        if part_progress_callback:
                                            part_progress_callback([{
                                                "id": 1,
                                                "start_byte": 0,
                                                "end_byte": stream_total - 1 if stream_total > 0 else downloaded,
                                                "downloaded": downloaded,
                                                "status": "Menerima data...",
                                            }])
                                    if stop_event and stop_event.is_set():
                                        break
                            finally:
                                try:
                                    f.flush()
                                    os.fsync(f.fileno())
                                except Exception:
                                    pass

                        if stop_event and stop_event.is_set():
                            emit_meta({
                                "bytes_downloaded": downloaded,
                                "resume_supported": res_flag,
                                "parts_dir": parts_dir,
                            })
                            return DownloadResult(
                                success=False,
                                bytes_downloaded=downloaded,
                                num_parts=1,
                                output_path=abs_out,
                                error="Download stopped by user",
                                final_url=active_url,
                                etag=etag_val,
                                last_modified=lm_val,
                                resume_supported=res_flag,
                                parts_dir=parts_dir,
                                notice=notice_msg,
                            )

                        if stream_total > 0 and downloaded != stream_total:
                            raise requests.exceptions.ChunkedEncodingError(
                                f"Incomplete stream ({downloaded}/{stream_total} bytes)"
                            )

                        emit_phase("merging")
                        _check_disk_space(dest_dir, downloaded)
                        os.replace(fs_stream_part, _fs_path(abs_out))
                        _safe_remove_dir(parts_dir)
                        emit_phase("completed")
                        if part_progress_callback:
                            part_progress_callback([{
                                "id": 1,
                                "start_byte": 0,
                                "end_byte": stream_total - 1 if stream_total > 0 else downloaded,
                                "downloaded": downloaded,
                                "status": "Selesai",
                            }])
                        return DownloadResult(
                            success=True,
                            bytes_downloaded=downloaded,
                            num_parts=1,
                            output_path=abs_out,
                            final_url=active_url,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=res_flag,
                            notice=notice_msg,
                        )
                    finally:
                        try:
                            resp.close()
                        except Exception:
                            pass
                except InsufficientDiskSpaceError as ex:
                    emit_meta({"bytes_downloaded": downloaded, "resume_supported": False, "parts_dir": parts_dir})
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=downloaded,
                        num_parts=1,
                        output_path=abs_out,
                        error=str(ex),
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=False,
                        parts_dir=parts_dir,
                        notice=notice_msg,
                    )
                except OSError as ex:
                    if _is_disk_full_oserror(ex):
                        emit_meta({"bytes_downloaded": downloaded, "resume_supported": False, "parts_dir": parts_dir})
                        return DownloadResult(
                            success=False,
                            bytes_downloaded=downloaded,
                            num_parts=1,
                            output_path=abs_out,
                            error=f"Disk full: {ex}",
                            final_url=active_url,
                            etag=etag_val,
                            last_modified=lm_val,
                            resume_supported=False,
                            parts_dir=parts_dir,
                            notice=notice_msg,
                        )
                    emit_meta({"bytes_downloaded": downloaded, "resume_supported": False, "parts_dir": parts_dir})
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=downloaded,
                        num_parts=1,
                        output_path=abs_out,
                        error=str(ex),
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=False,
                        parts_dir=parts_dir,
                        notice=notice_msg,
                    )
                except Exception as ex:
                    emit_meta({"bytes_downloaded": downloaded, "resume_supported": False, "parts_dir": parts_dir})
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=downloaded,
                        num_parts=1,
                        output_path=abs_out,
                        error=str(ex),
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=False,
                        parts_dir=parts_dir,
                        notice=notice_msg,
                    )

            if not range_supported or total_size <= 0 or effective_parts <= 1:
                if probe_had_4xx:
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=0,
                        num_parts=1,
                        output_path=abs_out,
                        error=f"HTTP error probing URL",
                        final_url=active_url,
                    )
                return _do_single_stream(resume_supported_flag=bool(range_supported and total_size > 0))

            def _attempt_multi_part(
                parts_count: int,
                existing_ranges: Optional[list[dict]] = None,
                *,
                resuming_flag: bool = False,
            ) -> tuple[bool, Optional[str], str, int, list[dict]]:
                nonlocal active_url, etag_val, lm_val
                os.makedirs(_fs_path(parts_dir), exist_ok=True)

                part_progress_data: list[dict] = []
                if existing_ranges and len(existing_ranges) == parts_count:
                    for i, pr in enumerate(existing_ranges):
                        s = int(pr.get("start_byte", pr.get("start", 0)) or 0)
                        e = int(pr.get("end_byte", pr.get("end", 0)) or 0)
                        pf = pr.get("part_file") or os.path.join(parts_dir, f"part_{i}.tmp")
                        rec = int(pr.get("downloaded", 0) or 0)
                        p_len = max(0, e - s + 1)
                        verified = self.reconcile_part_file(pf, rec, max_len=p_len)
                        part_progress_data.append({
                            "id": i + 1,
                            "start_byte": s,
                            "end_byte": e,
                            "downloaded": verified,
                            "part_file": pf,
                            "status": "Selesai" if (p_len > 0 and verified >= p_len) else "Menerima data...",
                        })
                else:
                    part_size = total_size // parts_count
                    for i in range(parts_count):
                        s = i * part_size
                        e = total_size - 1 if i == parts_count - 1 else (i + 1) * part_size - 1
                        pf = os.path.join(parts_dir, f"part_{i}.tmp")
                        part_progress_data.append({
                            "id": i + 1,
                            "start_byte": s,
                            "end_byte": e,
                            "downloaded": 0,
                            "part_file": pf,
                            "status": "Menerima data...",
                        })

                reconciled_total = sum(int(item["downloaded"]) for item in part_progress_data)
                if resuming_flag and progress_callback:
                    # Sync caller counter cleanly to disk-verified offset before adding new chunks
                    progress_callback(-1)
                    if reconciled_total > 0:
                        progress_callback(reconciled_total)

                meta_sink = {
                    "final_url": active_url,
                    "etag": etag_val,
                    "last_modified": lm_val,
                }
                emit_meta({
                    "final_url": active_url,
                    "etag": etag_val,
                    "last_modified": lm_val,
                    "total_bytes": total_size,
                    "resume_supported": True,
                    "num_parts": parts_count,
                    "parts_dir": parts_dir,
                    "part_ranges": [dict(item) for item in part_progress_data],
                    "bytes_downloaded": reconciled_total,
                })

                part_lock = threading.Lock()
                thread_speed = (speed_limit_bps // max(1, parts_count)) if (speed_limit_bps and speed_limit_bps > 0) else 0

                def make_part_cb(p_idx: int):
                    def _part_cb(chunk_len: int):
                        with part_lock:
                            part_progress_data[p_idx]["downloaded"] += chunk_len
                            part_progress_data[p_idx]["status"] = "Menerima data..."
                            snap = [dict(item) for item in part_progress_data]
                        if part_progress_callback:
                            part_progress_callback(snap)
                        emit_meta({
                            "part_ranges": snap,
                            "final_url": meta_sink.get("final_url") or active_url,
                            "etag": meta_sink.get("etag") or etag_val,
                            "last_modified": meta_sink.get("last_modified") or lm_val,
                        })
                        if progress_callback:
                            progress_callback(chunk_len)
                    return _part_cb

                if_range_header = etag_val or lm_val
                executor = ThreadPoolExecutor(max_workers=parts_count)
                last_flush_err: Optional[Exception] = None
                failure_kind = "network"

                try:
                    futures = []
                    batch_size = 8
                    for batch_start in range(0, parts_count, batch_size):
                        if stop_event and stop_event.is_set():
                            break
                        batch_items = part_progress_data[batch_start : batch_start + batch_size]
                        for idx, item in enumerate(batch_items, start=batch_start):
                            f = executor.submit(
                                self._download_part,
                                active_url,
                                int(item["start_byte"]),
                                int(item["end_byte"]),
                                item["part_file"],
                                make_part_cb(idx),
                                stop_event,
                                headers,
                                False,
                                active_session,
                                thread_speed,
                                existing_bytes=int(item["downloaded"]),
                                if_range=if_range_header,
                                expected_etag=etag_val,
                                expected_last_modified=lm_val,
                                expected_total=total_size,
                                is_resuming=resuming_flag,
                                validate_existing=False,
                                timeout=timeout,
                                max_retries=max_retries,
                                backoff_factor=backoff_factor,
                                meta_sink=meta_sink,
                            )
                            futures.append((idx, f))
                        if batch_start + batch_size < parts_count:
                            if self._sleep_interruptible(stop_event, 0.25):
                                break

                    for idx, future in futures:
                        try:
                            actual_part_bytes = future.result()
                            with part_lock:
                                part_progress_data[idx]["downloaded"] = max(
                                    int(part_progress_data[idx]["downloaded"]),
                                    int(actual_part_bytes),
                                )
                                p_len = int(part_progress_data[idx]["end_byte"]) - int(part_progress_data[idx]["start_byte"]) + 1
                                if part_progress_data[idx]["downloaded"] >= p_len:
                                    part_progress_data[idx]["status"] = "Selesai"
                        except FileChangedOnServerError as ex:
                            last_flush_err = ex
                            failure_kind = "file_changed"
                        except ResumeNotSupportedError as ex:
                            last_flush_err = ex
                            failure_kind = "no_resume"
                        except Non206RangeResponseError as ex:
                            last_flush_err = ex
                            failure_kind = "non206"
                        except InsufficientDiskSpaceError as ex:
                            last_flush_err = ex
                            failure_kind = "disk_full"
                        except requests.exceptions.HTTPError as ex:
                            last_flush_err = ex
                            sc = getattr(getattr(ex, "response", None), "status_code", 0) or 0
                            failure_kind = "rate_limit" if sc in (429, 503, 403) else "http"
                        except Exception as ex:
                            last_flush_err = ex
                            failure_kind = "disk_full" if _is_disk_full_oserror(ex) else "network"

                    executor.shutdown(wait=True)

                    with part_lock:
                        for i, item in enumerate(part_progress_data):
                            pf = item["part_file"]
                            p_len = int(item["end_byte"]) - int(item["start_byte"]) + 1
                            sz = os.path.getsize(_fs_path(pf)) if os.path.exists(_fs_path(pf)) else 0
                            sz = min(sz, p_len)
                            item["downloaded"] = sz
                            item["status"] = "Selesai" if sz >= p_len else ("Dijeda" if (stop_event and stop_event.is_set()) else item["status"])
                        snap_final = [dict(item) for item in part_progress_data]
                    saved_sum = sum(int(item["downloaded"]) for item in snap_final)

                    active_url = meta_sink.get("final_url") or active_url
                    etag_val = meta_sink.get("etag") or etag_val
                    lm_val = meta_sink.get("last_modified") or lm_val
                    emit_meta({
                        "final_url": active_url,
                        "etag": etag_val,
                        "last_modified": lm_val,
                        "total_bytes": total_size,
                        "resume_supported": True,
                        "num_parts": parts_count,
                        "parts_dir": parts_dir,
                        "part_ranges": snap_final,
                        "bytes_downloaded": saved_sum,
                    })
                    if part_progress_callback:
                        part_progress_callback(snap_final)

                    if last_flush_err is not None and failure_kind in ("file_changed", "no_resume", "non206", "disk_full", "rate_limit"):
                        return False, str(last_flush_err), failure_kind, saved_sum, snap_final

                    if stop_event and stop_event.is_set():
                        # NEVER delete parts on pause; return verified saved progress cleanly
                        return False, "Download stopped by user", "paused", saved_sum, snap_final

                    if last_flush_err is not None:
                        return False, str(last_flush_err), failure_kind, saved_sum, snap_final

                    # Verify every single part before merging
                    for item in snap_final:
                        p_len = int(item["end_byte"]) - int(item["start_byte"]) + 1
                        if int(item["downloaded"]) != p_len or not os.path.exists(_fs_path(item["part_file"])):
                            return False, "Incomplete part detected before merge", "network", saved_sum, snap_final

                    # Check disk space before merging, ignore Pause once atomic merge starts
                    emit_phase("merging")
                    _check_disk_space(dest_dir, total_size)
                    tid_tag = re.sub(r"[^A-Za-z0-9_-]", "_", str(task_id or "direct"))
                    merge_tmp = os.path.join(dest_dir, f".{os.path.basename(abs_out)}.{tid_tag}.merging.tmp")
                    fs_merge = _fs_path(merge_tmp)
                    try:
                        with open(fs_merge, "wb") as outfile:
                            for item in snap_final:
                                with open(_fs_path(item["part_file"]), "rb") as infile:
                                    while True:
                                        buf = infile.read(self.MERGE_BUFFER_SIZE)
                                        if not buf:
                                            break
                                        outfile.write(buf)
                            outfile.flush()
                            try:
                                os.fsync(outfile.fileno())
                            except Exception:
                                pass

                        merged_sz = os.path.getsize(fs_merge)
                        if merged_sz != total_size:
                            _safe_remove_file(merge_tmp)
                            return False, f"Merged size mismatch ({merged_sz} != {total_size})", "network", saved_sum, snap_final

                        os.replace(fs_merge, _fs_path(abs_out))
                    except Exception as ex:
                        _safe_remove_file(merge_tmp)
                        if _is_disk_full_oserror(ex):
                            return False, f"Disk full during merge: {ex}", "disk_full", saved_sum, snap_final
                        return False, str(ex), "network", saved_sum, snap_final

                    if os.path.getsize(_fs_path(abs_out)) != total_size:
                        return False, "Final output size verification failed", "network", saved_sum, snap_final

                    # Cleanup parts ONLY AFTER output size verified
                    _safe_remove_dir(parts_dir)
                    emit_phase("completed")
                    return True, None, "ok", total_size, snap_final
                except Exception as ex:
                    executor.shutdown(wait=True)
                    if _is_disk_full_oserror(ex):
                        return False, f"Disk full: {ex}", "disk_full", sum(int(i["downloaded"]) for i in part_progress_data), part_progress_data
                    return False, str(ex), "network", sum(int(i["downloaded"]) for i in part_progress_data), part_progress_data

            # Attempt 1 (resuming saved ranges or starting fresh)
            ok, err, kind, saved_b, snap_r = _attempt_multi_part(
                effective_parts,
                existing_ranges=saved_ranges if is_resuming_parts else None,
                resuming_flag=is_resuming_parts,
            )
            if ok:
                return DownloadResult(
                    success=True,
                    bytes_downloaded=total_size,
                    num_parts=effective_parts,
                    output_path=abs_out,
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    notice=notice_msg,
                )

            if kind == "paused" or (stop_event and stop_event.is_set()):
                return DownloadResult(
                    success=False,
                    bytes_downloaded=saved_b,
                    num_parts=effective_parts,
                    output_path=abs_out,
                    error="Download stopped by user",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    parts_dir=parts_dir,
                    part_ranges=snap_r,
                    notice=notice_msg,
                )

            if kind == "file_changed":
                _safe_remove_dir(parts_dir)
                emit_notice("File changed on server, restarting")
                if progress_callback:
                    progress_callback(-1)
                pinfo = self.probe_info(url, headers=headers, timeout=timeout, session=active_session)
                total_size = int(pinfo.get("content_length", 0) or 0)
                range_supported = bool(pinfo.get("accept_ranges", False))
                etag_val = pinfo.get("etag")
                lm_val = pinfo.get("last_modified")
                active_url = pinfo.get("final_url") or url
                if not range_supported or total_size <= 0 or num_parts <= 1:
                    return _do_single_stream(resume_supported_flag=bool(range_supported and total_size > 0))
                new_parts = min(num_parts, 8) if total_size < 5 * 1024 * 1024 else num_parts
                if total_size < 1000:
                    return _do_single_stream(resume_supported_flag=True)
                ok_re, err_re, kind_re, saved_re, snap_re = _attempt_multi_part(new_parts, existing_ranges=None, resuming_flag=False)
                if ok_re:
                    return DownloadResult(
                        success=True,
                        bytes_downloaded=total_size,
                        num_parts=new_parts,
                        output_path=abs_out,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=True,
                        notice=notice_msg,
                    )
                return DownloadResult(
                    success=False,
                    bytes_downloaded=saved_re,
                    num_parts=new_parts,
                    output_path=abs_out,
                    error=err_re or "Restart failed",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    parts_dir=parts_dir,
                    part_ranges=snap_re,
                    notice=notice_msg,
                )

            if kind == "no_resume":
                _safe_remove_dir(parts_dir)
                emit_notice("Server does not support resume, restarting")
                if progress_callback:
                    progress_callback(-1)
                return _do_single_stream(resume_supported_flag=False)

            if kind in ("disk_full", "network", "http"):
                # Keep parts intact for Resume after resolving disk/network issue!
                return DownloadResult(
                    success=False,
                    bytes_downloaded=saved_b,
                    num_parts=effective_parts,
                    output_path=abs_out,
                    error=err or "Download failed",
                    final_url=active_url,
                    etag=etag_val,
                    last_modified=lm_val,
                    resume_supported=True,
                    parts_dir=parts_dir,
                    part_ranges=snap_r,
                    notice=notice_msg,
                )

            # Fresh download concurrency backoff when server rejected initial high-concurrency Range (non206 / rate_limit)
            if not is_resuming_parts and kind == "rate_limit" and effective_parts > 8:
                _safe_remove_dir(parts_dir)
                if progress_callback:
                    progress_callback(-1)
                ok8, err8, kind8, saved8, snap8 = _attempt_multi_part(8, existing_ranges=None, resuming_flag=False)
                if ok8:
                    return DownloadResult(
                        success=True,
                        bytes_downloaded=total_size,
                        num_parts=8,
                        output_path=abs_out,
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=True,
                        notice=notice_msg,
                    )
                if kind8 == "paused" or (stop_event and stop_event.is_set()):
                    return DownloadResult(
                        success=False,
                        bytes_downloaded=saved8,
                        num_parts=8,
                        output_path=abs_out,
                        error="Download stopped by user",
                        final_url=active_url,
                        etag=etag_val,
                        last_modified=lm_val,
                        resume_supported=True,
                        parts_dir=parts_dir,
                        part_ranges=snap8,
                        notice=notice_msg,
                    )

            if not is_resuming_parts and kind in ("non206", "rate_limit"):
                _safe_remove_dir(parts_dir)
                if progress_callback:
                    progress_callback(-1)
                return _do_single_stream(resume_supported_flag=(kind == "rate_limit"))

            return DownloadResult(
                success=False,
                bytes_downloaded=saved_b,
                num_parts=effective_parts,
                output_path=abs_out,
                error=err or "Download failed",
                final_url=active_url,
                etag=etag_val,
                last_modified=lm_val,
                resume_supported=True,
                parts_dir=parts_dir,
                part_ranges=snap_r,
                notice=notice_msg,
            )
        finally:
            try:
                active_session.close()
            except Exception:
                pass
