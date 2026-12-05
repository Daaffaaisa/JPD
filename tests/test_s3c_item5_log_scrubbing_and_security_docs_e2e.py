from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import threading

import pytest

from jpd_cli import cli as jpd_cli_mod
from jpd_core.browser_ident import get_server_proof_key_hex, issue_ipc_token
from jpd_core.engine import DownloadEngine


REPO_ROOT = Path(__file__).resolve().parents[1]


class _SecretLeakServer(ThreadingHTTPServer):
    allow_reuse_address = True


def _start_secret_test_server(payload: bytes):
    state = {"first_range_get": True}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # Silence BaseHTTPRequestHandler stderr noise; client loggers are under test
            pass

        def do_HEAD(self):
            if self.path.startswith("/redirect"):
                port = self.server.server_address[1]
                loc = (
                    f"http://127.0.0.1:{port}/signed/payload.bin"
                    f"?sig=SIGNED_REDIRECT_SECRET_999&exp=9999999#frag_secret_888"
                )
                self.send_response(302)
                self.send_header("Location", loc)
                self.end_headers()
                return
            if self.path.startswith("/signed/payload.bin"):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", '"s3c5-etag-1"')
                self.end_headers()
                return
            self.send_response(403)
            self.end_headers()

        def do_GET(self):
            if self.path.startswith("/redirect"):
                port = self.server.server_address[1]
                loc = (
                    f"http://127.0.0.1:{port}/signed/payload.bin"
                    f"?sig=SIGNED_REDIRECT_SECRET_999&exp=9999999#frag_secret_888"
                )
                self.send_response(302)
                self.send_header("Location", loc)
                self.end_headers()
                return

            if self.path.startswith("/fail403"):
                body = b"Forbidden signed URL"
                self.send_response(403)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path.startswith("/signed/payload.bin"):
                rng = self.headers.get("Range")
                if rng and state["first_range_get"] and not rng.endswith("0-0"):
                    state["first_range_get"] = False
                    self.send_response(429)
                    self.send_header("Retry-After", "0.05")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if rng and rng.startswith("bytes="):
                    spec = rng.split("=", 1)[1].strip()
                    s_str, e_str = spec.split("-", 1)
                    start = int(s_str)
                    end = int(e_str) if e_str else len(payload) - 1
                    end = min(end, len(payload) - 1)
                    chunk = payload[start : end + 1]
                    self.send_response(206)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.send_header("ETag", '"s3c5-etag-1"')
                    self.end_headers()
                    self.wfile.write(chunk)
                    return

                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("ETag", '"s3c5-etag-1"')
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(404)
            self.end_headers()

    srv = _SecretLeakServer(("127.0.0.1", 0), Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv


def test_s3c5_engine_probe_multipart_redirect_retry_and_urllib3_never_log_secrets(tmp_path, caplog):
    payload = b"S3C5-LOG-SCRUB-" * 600  # 9,000 bytes (>1000B triggers multipart Range)
    srv = _start_secret_test_server(payload)
    port = srv.server_address[1]

    secrets = [
        "SIGNED_REDIRECT_SECRET_999",
        "frag_secret_888",
        "LOG_PASS_SECRET_777",
        "loguser",
        "INIT_QUERY_SECRET_666",
        "init_frag_555",
        "COOKIE_SECRET_444",
        "BEARER_SECRET_333",
        "FAIL_KEY_SECRET_222",
    ]

    try:
        caplog.set_level(logging.DEBUG, logger="urllib3")
        with caplog.at_level(logging.DEBUG):
            engine = DownloadEngine()
            out_ok = tmp_path / "ok_download.bin"
            url_ok = (
                f"http://loguser:LOG_PASS_SECRET_777@127.0.0.1:{port}/redirect"
                f"?initial_token=INIT_QUERY_SECRET_666#init_frag_555"
            )
            res_ok = engine.download(
                url_ok,
                str(out_ok),
                num_parts=2,
                headers={
                    "Cookie": "session_id=COOKIE_SECRET_444",
                    "Authorization": "Bearer BEARER_SECRET_333",
                },
            )
            assert res_ok.success is True, f"Expected download success, got: {res_ok.error}"
            assert out_ok.read_bytes() == payload

            out_fail = tmp_path / "fail_download.bin"
            url_fail = f"http://127.0.0.1:{port}/fail403?api_key=FAIL_KEY_SECRET_222"
            res_fail = engine.download(url_fail, str(out_fail), num_parts=1)
            assert res_fail.success is False
    finally:
        srv.shutdown()
        srv.server_close()

    messages = [rec.getMessage() for rec in caplog.records]
    combined_logs = "\n".join(messages) + "\n" + caplog.text

    # Sanity check: engine & urllib3 logs actually ran (not muted)
    assert any("Probe " in m for m in messages), "Expected Probe log record from jpd_core.engine"
    assert any("HTTP GET " in m for m in messages), "Expected HTTP GET log record from jpd_core.engine"
    assert any(rec.name.startswith("urllib3") for rec in caplog.records), "Expected urllib3 debug log record"

    for secret in secrets:
        assert secret not in combined_logs, f"Secret '{secret}' leaked into logs:\n{combined_logs}"
        if res_fail.error:
            assert secret not in res_fail.error, f"Secret '{secret}' leaked into DownloadResult.error: {res_fail.error}"


def test_s3c5_ipc_token_headers_protocol_and_cli_never_leak_secrets_to_logs_or_stdout(tmp_path, caplog, capsys, monkeypatch):
    payload = b"CLI-SAFE-PAYLOAD-" * 64
    srv = _start_secret_test_server(payload)
    port = srv.server_address[1]

    monkeypatch.chdir(tmp_path)
    chrome_token = issue_ipc_token("chrome")
    proof_key = get_server_proof_key_hex()
    token_mac_tail = chrome_token.split(".")[-1]

    test_logger = logging.getLogger("jpd_gui.test_s3c5_probe")

    try:
        caplog.set_level(logging.DEBUG, logger="urllib3")
        with caplog.at_level(logging.DEBUG):
            test_logger.warning(
                "IPC debug dump: X-JPD-Token: %s | Cookie: sid=RAW_COOKIE_SECRET_101 | proofKey=%s | uri=%s",
                chrome_token,
                proof_key,
                "justpressdownload://download?url=https%3A%2F%2Fcdn.example.com%2Fpriv.mp4%3Fsig%3DPROTO_SIG_SECRET_202",
            )
            cli_url = f"http://127.0.0.1:{port}/signed/payload.bin?cli_secret=CLI_QUERY_SECRET_303"
            rc = jpd_cli_mod.handle_download(cli_url, str(tmp_path / "cli_out.bin"), parts=1)
            assert rc == 0
    finally:
        srv.shutdown()
        srv.server_close()

    captured = capsys.readouterr()
    all_output = "\n".join(
        [
            caplog.text,
            *(r.getMessage() for r in caplog.records),
            captured.out,
            captured.err,
        ]
    )

    for forbidden in (
        chrome_token,
        token_mac_tail,
        proof_key,
        "RAW_COOKIE_SECRET_101",
        "PROTO_SIG_SECRET_202",
        "CLI_QUERY_SECRET_303",
    ):
        assert forbidden not in all_output, f"Forbidden secret '{forbidden}' leaked in output:\n{all_output}"


def test_s3c5_security_md_and_coverage_matrix_complete_and_accurate():
    sec_doc = REPO_ROOT / "docs" / "SECURITY.md"
    assert sec_doc.is_file(), "docs/SECURITY.md must exist"
    sec_text = sec_doc.read_text(encoding="utf-8")

    manifest = json.loads((REPO_ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    ext_ver = manifest["version"]
    allowlist = json.loads((REPO_ROOT / "manifests" / "extension_allowlist.json").read_text(encoding="utf-8"))
    expected_chrome_id = allowlist["chromium_ids"]["sideload_fixed_key"]
    expected_gecko_id = allowlist["firefox_gecko_ids"][0]

    required_markers = [
        "/api/ping",
        "/api/download",
        "/api/status",
        "X-JPD-Token",
        "nonce",
        expected_chrome_id,
        expected_gecko_id,
        "justpressdownload://",
        "Zone.Identifier",
        ext_ver,
        "chrome://extensions",
        "edge://extensions",
        "brave://extensions",
    ]
    for marker in required_markers:
        assert marker in sec_text, f"docs/SECURITY.md is missing required security/reload documentation marker: {marker}"

    matrix_text = (REPO_ROOT / "docs" / "TEST_COVERAGE_MATRIX.md").read_text(encoding="utf-8")
    assert "BELUM` (dijadwalkan S3c)" not in matrix_text, "TEST_COVERAGE_MATRIX.md still marks S3c IPC security as BELUM"
    assert "test_s3c_item2_server_token_allowlist_e2e.py" in matrix_text
    assert "test_s3c_item3_busy_port_and_hmac_proof_e2e.py" in matrix_text
    assert "test_s3c_item4_protocol_and_registry_e2e.py" in matrix_text
    assert "test_s3c_item5_log_scrubbing_and_security_docs_e2e.py" in matrix_text

    backlog_text = (REPO_ROOT / "docs" / "BACKLOG.md").read_text(encoding="utf-8")
    assert "Dijadwalkan di Tahap S3c" not in backlog_text, "docs/BACKLOG.md still lists S3c IPC security as unimplemented"
