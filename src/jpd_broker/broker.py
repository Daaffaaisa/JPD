from __future__ import annotations

import json
import struct
import sys
from typing import Any, BinaryIO, Optional

from jpd_core.browser_ident import (
    detect_caller_browser,
    get_server_proof_key_hex,
    is_browser_enabled_in_settings,
    issue_ipc_token,
)
from jpd_core.extension_allowlist import verify_native_caller_args
from jpd_core.security import (
    InvalidDownloadUrlError,
    UnsafePathError,
    detect_download_category,
    evaluate_filename_security,
    resolve_safe_output_path,
    sanitize_client_filename,
    validate_client_category,
    validate_download_url,
)

MAX_NATIVE_MESSAGE_BYTES = 1_048_576  # 1 MB hard cap


class NativeMessageBroker:
    """Handles Chrome/Firefox Native Messaging protocol (length-prefixed JSON stdio) with 1 MB limit & allowlist."""

    def read_message(self, stream: Optional[BinaryIO] = None) -> Optional[dict[str, Any]]:
        source = stream or sys.stdin.buffer
        raw_length = source.read(4)
        if len(raw_length) < 4:
            return None
        message_length = struct.unpack("<I", raw_length)[0]
        if message_length == 0:
            return None
        if message_length > MAX_NATIVE_MESSAGE_BYTES:
            raise ValueError(
                f"Native message length {message_length} exceeds {MAX_NATIVE_MESSAGE_BYTES} bytes (1 MB) limit"
            )

        raw_payload = source.read(message_length)
        if len(raw_payload) < message_length:
            return None

        parsed = json.loads(raw_payload.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("Native message root must be a JSON object")
        return parsed

    def write_message(self, stream: Optional[BinaryIO] = None, msg: Optional[dict[str, Any]] = None) -> None:
        target = stream or sys.stdout.buffer
        payload = json.dumps(msg or {}).encode("utf-8")
        if len(payload) > MAX_NATIVE_MESSAGE_BYTES:
            raise ValueError("Outgoing native message exceeds 1 MB limit")
        target.write(struct.pack("<I", len(payload)))
        target.write(payload)
        target.flush()

    def handle_command(
        self,
        cmd: dict[str, Any],
        queue: Any = None,
        engine: Any = None,
        *,
        caller_origin: Optional[str] = None,
        caller_browser: Optional[str] = None,
    ) -> dict[str, Any]:
        _ = engine
        if not isinstance(cmd, dict):
            return {"status": "error", "error": "Invalid command object"}

        # If caller_origin is supplied, validate against single-source allowlist
        caller_family = ""
        if caller_origin is not None:
            ok_caller, caller_family, reason = verify_native_caller_args(["broker", caller_origin])
            if not ok_caller:
                return {"status": "error", "code": "forbidden_caller", "error": reason}

        resolved_browser = caller_browser or detect_caller_browser(caller_family)
        if not is_browser_enabled_in_settings(resolved_browser):
            return {
                "status": "error",
                "code": "browser_disabled",
                "browser": resolved_browser,
                "error": f"Browser integration for '{resolved_browser}' is disabled in Just Press Download Settings",
            }

        action = cmd.get("action")
        if not action or not isinstance(action, str):
            return {"status": "error", "error": "Missing action in command"}

        if action == "ping":
            return {"status": "ok", "message": "pong"}

        if action == "get_token":
            tok = issue_ipc_token(resolved_browser)
            ft_raw = ""
            ex_raw = ""
            ft_pats: list[str] = []
            ex_pats: list[str] = []
            try:
                from jpd_core.rules import parse_exception_patterns, parse_file_type_patterns
                from jpd_gui.settings import SettingsManager

                _sm = SettingsManager()
                ft_raw = _sm.get_file_types()
                ex_raw = _sm.get_exceptions()
                ft_pats = parse_file_type_patterns(ft_raw)
                ex_pats = parse_exception_patterns(ex_raw)
            except Exception:
                pass
            return {
                "status": "ok",
                "token": tok,
                "proofKey": get_server_proof_key_hex(),
                "browser": resolved_browser,
                "port": 19900,
                "fileTypes": ft_raw,
                "exceptions": ex_raw,
                "fileTypePatterns": ft_pats,
                "exceptionPatterns": ex_pats,
            }

        if action == "download":
            try:
                url = validate_download_url(cmd.get("url"))
            except InvalidDownloadUrlError as exc:
                return {"status": "error", "error": str(exc)}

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
                from jpd_gui.settings import settings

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
