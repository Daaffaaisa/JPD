import pytest
import requests

from idm_core.browser_ident import issue_ipc_token
from idm_core.extension_allowlist import get_allowed_chromium_origins
from idm_scheduler.queue import DownloadQueue
from idm_server.server import LocalDownloadServer


@pytest.fixture
def local_server():
    queue = DownloadQueue()
    server = LocalDownloadServer(host="127.0.0.1", port=0, queue=queue)
    server.start()
    port = server.port
    yield f"http://127.0.0.1:{port}", queue
    server.stop()


def test_server_ping_endpoint_without_cors(local_server):
    base_url, _ = local_server
    resp = requests.get(f"{base_url}/api/ping", timeout=3)

    assert resp.status_code == 200
    assert "Access-Control-Allow-Origin" not in resp.headers
    assert "Access-Control-Allow-Private-Network" not in resp.headers
    data = resp.json()
    assert data.get("status") == "ok"
    assert "just press download" in data.get("app", "").lower()


def test_server_download_endpoint_requires_token_and_adds_task(local_server):
    base_url, queue = local_server
    payload = {
        "url": "https://example.com/test_video.mp4",
        "title": "Cool Video",
        "parts": 4,
    }
    token = issue_ipc_token("chrome")
    origin = get_allowed_chromium_origins(trailing_slash=False)[0]

    resp = requests.post(
        f"{base_url}/api/download",
        json=payload,
        headers={
            "Content-Type": "application/json",
            "Origin": origin,
            "X-JPD-Token": token,
        },
        timeout=3,
    )

    assert resp.status_code == 200
    assert "Access-Control-Allow-Origin" not in resp.headers
    data = resp.json()
    assert data.get("status") == "ok"
    task_id = data.get("taskId")
    assert task_id is not None

    task = queue.get_task(task_id)
    assert task is not None
    assert task.url == payload["url"]


def test_server_options_preflight_is_forbidden(local_server):
    base_url, _ = local_server
    resp = requests.options(f"{base_url}/api/download", timeout=3)

    assert resp.status_code == 403
    assert "Access-Control-Allow-Origin" not in resp.headers
    assert "Access-Control-Allow-Private-Network" not in resp.headers
