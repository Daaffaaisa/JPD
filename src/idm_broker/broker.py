import json
import struct
import sys
from typing import Any, BinaryIO, Optional

from idm_core.security import (
    InvalidDownloadUrlError,
    UnsafePathError,
    detect_download_category,
    evaluate_filename_security,
    resolve_safe_output_path,
    sanitize_client_filename,
    validate_client_category,
    validate_download_url,
)


class NativeMessageBroker:
    """Handles Chrome/Firefox Native Messaging protocol (length-prefixed JSON stdio)."""

    def read_message(self, stream: Optional[BinaryIO] = None) -> Optional[dict[str, Any]]:
        source = stream or sys.stdin.buffer
        raw_length = source.read(4)
        if len(raw_length) < 4:
            return None
        message_length = struct.unpack("<I", raw_length)[0]
        if message_length == 0:
            return None
        
        raw_payload = source.read(message_length)
        if len(raw_payload) < message_length:
            return None
            
        return json.loads(raw_payload.decode("utf-8"))

    def write_message(self, stream: Optional[BinaryIO] = None, msg: Optional[dict[str, Any]] = None) -> None:
        target = stream or sys.stdout.buffer
        payload = json.dumps(msg or {}).encode("utf-8")
        target.write(struct.pack("<I", len(payload)))
        target.write(payload)
        target.flush()

    def handle_command(
        self,
        cmd: dict[str, Any],
        queue: Any = None,
        engine: Any = None,
    ) -> dict[str, Any]:
        action = cmd.get("action")
        if not action:
            return {"status": "error", "error": "Missing action in command"}

        if action == "ping":
            return {"status": "ok", "message": "pong"}

        if action == "download":
            try:
                url = validate_download_url(cmd.get("url"))
            except InvalidDownloadUrlError as exc:
                return {"status": "error", "error": str(exc)}

            # Never accept client directory paths; validate category strictly to canonical keys
            raw_name = cmd.get("title") or cmd.get("output") or ""
            raw_cat = cmd.get("category")
            if raw_cat is not None and str(raw_cat).strip() != "":
                category = validate_client_category(raw_cat, default="Umum")
            else:
                category = detect_download_category(url, str(raw_name))
            clean_name = sanitize_client_filename(
                raw_name,
                url=url,
                category=category,
                default_stem="downloaded_file.bin",
            )
            is_susp, _, _ = evaluate_filename_security(clean_name)
            try:
                from idm_gui.settings import settings

                cat_dir = settings.get_category_path(category)
                safe_out = resolve_safe_output_path(cat_dir, clean_name)
            except UnsafePathError as exc:
                return {"status": "error", "error": str(exc)}

            if queue is not None:
                task_id = queue.add_task(url=url, output_path=safe_out)
                return {"status": "ok", "taskId": task_id, "category": category, "isSuspicious": is_susp}
            return {"status": "ok", "message": f"Queued {url}", "category": category, "isSuspicious": is_susp}

        if action == "query":
            task_id = cmd.get("taskId")
            if queue is not None and task_id:
                status = queue.get_status(task_id)
                return {"status": "ok", "taskStatus": status}
            return {"status": "error", "error": "Task not found"}

        return {"status": "error", "error": f"Unknown action: {action}"}
