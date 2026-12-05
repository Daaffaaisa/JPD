from dataclasses import dataclass
from enum import Enum
import json
import os
import re
import shutil
import threading
from typing import Any, Optional
import uuid

TASKS_SCHEMA_VERSION = 1


def _fs_path(path: str) -> str:
    """Normalizes path and adds Windows extended-length prefix (\\\\?\\) when needed."""
    abs_p = os.path.abspath(path)
    if os.name == "nt" and len(abs_p) >= 240 and not abs_p.startswith("\\\\?\\"):
        if abs_p.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_p[2:]
        return "\\\\?\\" + abs_p
    return abs_p


class TaskStatus(str, Enum):
    QUEUED = "QUEUED"
    DOWNLOADING = "DOWNLOADING"
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


@dataclass
class DownloadTask:
    task_id: str
    url: str
    output_path: str
    status: TaskStatus = TaskStatus.QUEUED
    priority: int = 0
    bytes_downloaded: int = 0
    total_bytes: int = 0
    error: Optional[str] = None
    speed_limit_bps: int = 0
    latest_part_progress: Optional[list[dict]] = None
    final_url: Optional[str] = None
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    resume_supported: Optional[bool] = None
    num_parts: int = 0
    parts_dir: Optional[str] = None
    part_ranges: Optional[list[dict]] = None
    is_stream: bool = False
    resume_notice: Optional[str] = None
    engine_resume_reason: Optional[str] = None
    content_encoding: Optional[str] = None
    transfer_encoding: Optional[str] = None
    probe_reason: Optional[str] = None
    probed_at: Optional[float] = None


class DownloadQueue:
    """Thread-safe task scheduler, versioned atomic persistence, and part reconciler."""

    def __init__(self):
        self._tasks: dict[str, DownloadTask] = {}
        self._lock = threading.RLock()
        self.last_load_error: Optional[str] = None

    def add_task(self, url: str, output_path: str, priority: int = 0) -> str:
        with self._lock:
            task_id = str(uuid.uuid4())[:8]
            task = DownloadTask(
                task_id=task_id,
                url=url,
                output_path=output_path,
                priority=priority,
                status=TaskStatus.QUEUED,
            )
            self._tasks[task_id] = task
            return task_id

    def get_task(self, task_id: str) -> Optional[DownloadTask]:
        with self._lock:
            return self._tasks.get(task_id)

    def get_status(self, task_id: str) -> Optional[str]:
        task = self.get_task(task_id)
        return task.status.value if task else None

    def update_task_metadata(self, task_id: str, **fields: Any) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            for k, v in fields.items():
                if not hasattr(task, k):
                    continue
                if k == "part_ranges" and isinstance(v, list):
                    setattr(task, k, [dict(item) for item in v])
                else:
                    setattr(task, k, v)
            return True

    def list_tasks(self, status: Optional[TaskStatus] = None) -> list[DownloadTask]:
        with self._lock:
            tasks = list(self._tasks.values())
            if status is not None:
                tasks = [t for t in tasks if t.status == status]
            return sorted(tasks, key=lambda t: t.priority, reverse=True)

    def pause_task(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if task and task.status in (TaskStatus.QUEUED, TaskStatus.DOWNLOADING):
                task.status = TaskStatus.PAUSED
                return True
            return False

    def delete_task(self, task_id: str) -> bool:
        with self._lock:
            if task_id in self._tasks:
                del self._tasks[task_id]
                return True
            return False

    def process_next(self, engine: Any, num_parts: int = 4) -> Optional[DownloadTask]:
        """Picks the highest-priority queued task and executes it with engine."""
        target_task: Optional[DownloadTask] = None
        with self._lock:
            queued = [t for t in self._tasks.values() if t.status == TaskStatus.QUEUED]
            if not queued:
                return None
            queued.sort(key=lambda t: t.priority, reverse=True)
            target_task = queued[0]
            target_task.status = TaskStatus.DOWNLOADING

        def on_progress(chunk_len: int):
            with self._lock:
                if chunk_len < 0:
                    target_task.bytes_downloaded = 0
                else:
                    target_task.bytes_downloaded += chunk_len

        res = engine.download(
            target_task.url,
            target_task.output_path,
            num_parts=num_parts,
            progress_callback=on_progress,
        )

        with self._lock:
            if res.success:
                target_task.status = TaskStatus.COMPLETED
                target_task.bytes_downloaded = res.bytes_downloaded
                target_task.total_bytes = res.bytes_downloaded
                target_task.error = None
            else:
                target_task.status = TaskStatus.FAILED
                target_task.error = res.error
        return target_task

    @staticmethod
    def reconcile_task_parts_on_disk(task: DownloadTask) -> None:
        """Verifies saved part files on disk against recorded byte offsets.

        If a part file grew past its recorded count (crash mid-write), truncates it back
        to the recorded byte count. If smaller or missing, updates the recorded count to
        the actual size on disk so Resume restarts cleanly from that verified offset.
        """
        if not task.parts_dir or not task.part_ranges:
            return
        total_dl = 0
        updated_ranges: list[dict] = []
        for idx, raw_part in enumerate(task.part_ranges):
            pr = dict(raw_part)
            s = int(pr.get("start_byte", pr.get("start", 0)) or 0)
            e = int(pr.get("end_byte", pr.get("end", -1)) or -1)
            part_len = max(0, e - s + 1) if e >= s else 0
            rec_dl = max(0, int(pr.get("downloaded", 0) or 0))
            if part_len > 0:
                rec_dl = min(rec_dl, part_len)
            pf = pr.get("part_file") or os.path.join(task.parts_dir, f"part_{idx}.tmp")
            fs_pf = _fs_path(pf)

            if os.path.exists(fs_pf):
                actual = os.path.getsize(fs_pf)
                if actual > rec_dl:
                    try:
                        with open(fs_pf, "r+b") as f:
                            f.truncate(rec_dl)
                            f.flush()
                            try:
                                os.fsync(f.fileno())
                            except Exception:
                                pass
                        verified = rec_dl
                    except Exception:
                        verified = min(actual, rec_dl)
                else:
                    verified = actual
            else:
                verified = 0

            pr["part_file"] = pf
            pr["start_byte"] = s
            pr["end_byte"] = e
            pr["downloaded"] = verified
            if part_len > 0 and verified >= part_len:
                pr["status"] = "Selesai"
            elif verified > 0:
                pr["status"] = "Dijeda"
            else:
                pr["status"] = "Menunggu"
            updated_ranges.append(pr)
            total_dl += verified

        task.part_ranges = updated_ranges
        if task.status in (TaskStatus.PAUSED, TaskStatus.FAILED):
            task.bytes_downloaded = total_dl
            task.latest_part_progress = [dict(p) for p in updated_ranges]

    def save_to_file(self, filepath: str) -> bool:
        abs_path = os.path.abspath(filepath)
        with self._lock:
            items = []
            for t in self._tasks.values():
                items.append({
                    "task_id": t.task_id,
                    "url": t.url,
                    "final_url": t.final_url,
                    "output_path": t.output_path,
                    "status": "PAUSED" if t.status == TaskStatus.DOWNLOADING else t.status.value,
                    "priority": t.priority,
                    "bytes_downloaded": int(t.bytes_downloaded or 0),
                    "total_bytes": int(t.total_bytes or 0),
                    "error": t.error,
                    "speed_limit_bps": int(t.speed_limit_bps or 0),
                    "etag": t.etag,
                    "last_modified": t.last_modified,
                    "resume_supported": t.resume_supported,
                    "num_parts": int(t.num_parts or 0),
                    "parts_dir": t.parts_dir,
                    "part_ranges": [dict(p) for p in t.part_ranges] if isinstance(t.part_ranges, list) else None,
                    "is_stream": bool(t.is_stream),
                    "resume_notice": t.resume_notice,
                    "engine_resume_reason": t.engine_resume_reason,
                    "content_encoding": t.content_encoding,
                    "transfer_encoding": t.transfer_encoding,
                    "probe_reason": t.probe_reason,
                    "probed_at": float(t.probed_at) if t.probed_at is not None else None,
                })
        payload = {
            "version": TASKS_SCHEMA_VERSION,
            "tasks": items,
        }
        tmp_path = f"{abs_path}.tmp.{os.getpid()}.{threading.get_ident()}"
        try:
            os.makedirs(_fs_path(os.path.dirname(abs_path)), exist_ok=True)
            with open(_fs_path(tmp_path), "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            os.replace(_fs_path(tmp_path), _fs_path(abs_path))
            return True
        except Exception:
            try:
                if os.path.exists(_fs_path(tmp_path)):
                    os.remove(_fs_path(tmp_path))
            except Exception:
                pass
            return False

    def load_from_file(self, filepath: str) -> bool:
        self.last_load_error = None
        if not os.path.exists(_fs_path(filepath)):
            return False
        try:
            with open(_fs_path(filepath), "r", encoding="utf-8") as f:
                raw_data = json.load(f)
            if isinstance(raw_data, dict):
                raw_tasks = raw_data.get("tasks", [])
            elif isinstance(raw_data, list):
                raw_tasks = raw_data
            else:
                self.last_load_error = "Invalid tasks JSON structure"
                return False
            if not isinstance(raw_tasks, list):
                self.last_load_error = "Invalid tasks list"
                return False

            with self._lock:
                for item in raw_tasks:
                    if not isinstance(item, dict):
                        continue
                    st_val = item.get("status", "QUEUED")
                    if st_val == "DOWNLOADING":
                        st_val = "PAUSED"
                    try:
                        st = TaskStatus(st_val)
                    except Exception:
                        st = TaskStatus.PAUSED
                    tid = str(item.get("task_id") or str(uuid.uuid4())[:8])
                    raw_ranges = item.get("part_ranges")
                    part_ranges = [dict(p) for p in raw_ranges if isinstance(p, dict)] if isinstance(raw_ranges, list) else None
                    task = DownloadTask(
                        task_id=tid,
                        url=str(item.get("url", "")),
                        output_path=str(item.get("output_path", "")),
                        status=st,
                        priority=int(item.get("priority", 0) or 0),
                        bytes_downloaded=int(item.get("bytes_downloaded", 0) or 0),
                        total_bytes=int(item.get("total_bytes", 0) or 0),
                        error=item.get("error"),
                        speed_limit_bps=int(item.get("speed_limit_bps", 0) or 0),
                        final_url=item.get("final_url"),
                        etag=item.get("etag"),
                        last_modified=item.get("last_modified"),
                        resume_supported=item.get("resume_supported") if isinstance(item.get("resume_supported"), bool) else None,
                        num_parts=int(item.get("num_parts", 0) or 0),
                        parts_dir=item.get("parts_dir"),
                        part_ranges=part_ranges,
                        is_stream=bool(item.get("is_stream", False)),
                        resume_notice=item.get("resume_notice"),
                        engine_resume_reason=item.get("engine_resume_reason"),
                        content_encoding=item.get("content_encoding"),
                        transfer_encoding=item.get("transfer_encoding"),
                        probe_reason=item.get("probe_reason"),
                        probed_at=float(item["probed_at"]) if isinstance(item.get("probed_at"), (int, float)) else None,
                    )
                    if task.parts_dir and task.part_ranges:
                        self.reconcile_task_parts_on_disk(task)
                    elif task.part_ranges:
                        task.latest_part_progress = [dict(p) for p in task.part_ranges]
                    self._tasks[tid] = task
            return True
        except Exception as exc:
            self.last_load_error = str(exc)
            return False

    def cleanup_orphan_part_dirs(self, search_dirs: list[str]) -> int:
        """Removes orphaned .jpd_<task_id> folders on startup when no live task owns them.

        Preserves valid Paused/Failed/Active task part directories and never deletes
        unrecognized legacy part directories automatically.
        """
        if self.last_load_error:
            return 0
        with self._lock:
            known_ids = set(self._tasks.keys())
            known_dirs = {
                os.path.normcase(os.path.realpath(t.parts_dir))
                for t in self._tasks.values()
                if t.parts_dir
            }

        removed = 0
        seen_search: set[str] = set()
        for d in search_dirs:
            if not d:
                continue
            try:
                norm_d = os.path.normcase(os.path.realpath(d))
            except Exception:
                norm_d = d
            if norm_d in seen_search:
                continue
            seen_search.add(norm_d)
            fs_d = _fs_path(d)
            if not os.path.isdir(fs_d):
                continue
            try:
                entries = list(os.scandir(fs_d))
            except Exception:
                continue
            for entry in entries:
                try:
                    name = entry.name
                    if entry.is_dir(follow_symlinks=False) and name.startswith(".jpd_"):
                        tid = name[5:]
                        if name.startswith(".jpd_direct_"):
                            continue
                        real_ep = os.path.normcase(os.path.realpath(entry.path))
                        if tid not in known_ids and real_ep not in known_dirs:
                            shutil.rmtree(_fs_path(entry.path), ignore_errors=True)
                            removed += 1
                    elif entry.is_file(follow_symlinks=False):
                        m = re.search(r"\.([A-Za-z0-9_-]+)\.merging\.tmp$", name)
                        if m and m.group(1) not in known_ids:
                            os.remove(_fs_path(entry.path))
                except Exception:
                    pass
        return removed
