import io
import json
import struct
import pytest

from jpd_broker.broker import NativeMessageBroker


def test_native_messaging_read_and_write():
    payload = {"action": "download", "url": "https://example.com/file.zip", "output": "file.zip"}
    encoded_json = json.dumps(payload).encode("utf-8")
    header = struct.pack("<I", len(encoded_json))
    
    stream_in = io.BytesIO(header + encoded_json)
    
    broker = NativeMessageBroker()
    received_msg = broker.read_message(stream_in)
    assert received_msg == payload

    # Test writing message
    stream_out = io.BytesIO()
    response_payload = {"status": "ok", "taskId": 123}
    broker.write_message(stream_out, response_payload)
    
    stream_out.seek(0)
    raw_length = stream_out.read(4)
    length = struct.unpack("<I", raw_length)[0]
    body = stream_out.read(length)
    assert json.loads(body.decode("utf-8")) == response_payload


def test_broker_command_dispatch():
    broker = NativeMessageBroker()
    
    # Ping action
    ping_cmd = {"action": "ping"}
    res = broker.handle_command(ping_cmd)
    assert res == {"status": "ok", "message": "pong"}

    # Unknown action handling
    unknown_cmd = {"action": "invalid_command"}
    res2 = broker.handle_command(unknown_cmd)
    assert res2.get("status") == "error"
    assert "unknown action" in res2.get("error", "").lower()


def test_main_app_native_messaging_handling(monkeypatch):
    import sys
    import os
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    import main_app

    payload = {"action": "download", "url": "https://example.com/movie.mp4", "title": "movie.mp4"}
    encoded = json.dumps(payload).encode("utf-8")
    header = struct.pack("<I", len(encoded))

    fake_stdin = io.BytesIO(header + encoded)
    fake_stdout = io.BytesIO()

    class FakeBuffer:
        def __init__(self, stream):
            self._stream = stream
        def read(self, n):
            return self._stream.read(n)
        def write(self, data):
            return self._stream.write(data)
        def flush(self):
            pass

    class FakeStream:
        def __init__(self, stream):
            self.buffer = FakeBuffer(stream)

    from jpd_core.extension_allowlist import get_allowed_chromium_origins

    monkeypatch.setattr(sys, "argv", ["main_app.py", get_allowed_chromium_origins(trailing_slash=True)[0]])
    monkeypatch.setattr(sys, "stdin", FakeStream(fake_stdin))
    monkeypatch.setattr(sys, "stdout", FakeStream(fake_stdout))

    # Mock urllib to prevent actual HTTP call
    def mock_urlopen(*args, **kwargs):
        class MockResp:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
        return MockResp()

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    with pytest.raises(SystemExit):
        main_app.handle_native_messaging()

    fake_stdout.seek(0)
    raw_len = fake_stdout.read(4)
    assert len(raw_len) == 4
    resp_len = struct.unpack("<I", raw_len)[0]
    resp_data = json.loads(fake_stdout.read(resp_len).decode("utf-8"))
    assert resp_data.get("status") == "ok"


def test_host_app_native_messaging_handling(monkeypatch):
    import sys
    import os
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    import host_app

    payload = {"action": "download", "url": "https://example.com/host_test.mp4", "title": "host_test.mp4"}
    encoded = json.dumps(payload).encode("utf-8")
    header = struct.pack("<I", len(encoded))

    fake_stdin = io.BytesIO(header + encoded)
    fake_stdout = io.BytesIO()

    class FakeBuffer:
        def __init__(self, stream):
            self._stream = stream
        def read(self, n):
            return self._stream.read(n)
        def write(self, data):
            return self._stream.write(data)
        def flush(self):
            pass

    class FakeStream:
        def __init__(self, stream):
            self.buffer = FakeBuffer(stream)

    from jpd_core.extension_allowlist import get_allowed_chromium_origins

    monkeypatch.setattr(sys, "argv", ["host_app.py", get_allowed_chromium_origins(trailing_slash=True)[0]])
    monkeypatch.setattr(sys, "stdin", FakeStream(fake_stdin))
    monkeypatch.setattr(sys, "stdout", FakeStream(fake_stdout))

    def mock_urlopen(*args, **kwargs):
        class MockResp:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
        return MockResp()

    monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

    with pytest.raises(SystemExit):
        host_app.main()

    fake_stdout.seek(0)
    raw_len = fake_stdout.read(4)
    assert len(raw_len) == 4
    resp_len = struct.unpack("<I", raw_len)[0]
    resp_data = json.loads(fake_stdout.read(resp_len).decode("utf-8"))
    assert resp_data.get("status") == "ok"


def test_register_extension_generates_native_host_manifests_from_scratch(tmp_path):
    """Generates both Chromium and Firefox Native Messaging manifests from scratch in an empty temp dir
    using the active binary path and single-source extension_allowlist.json IDs (without touching HKCU)."""
    import os
    from jpd_core.extension_allowlist import (
        get_allowed_chromium_origins,
        get_allowed_firefox_extension_ids,
    )
    from scripts.register_extension import ACTIVE_HOST, generate_native_host_manifests

    fake_host_exe = tmp_path / "JustPressDownloadHost.exe"
    fake_host_exe.write_bytes(b"MZ-stub")
    out_manifests = tmp_path / "manifests_fresh"
    assert not out_manifests.exists()

    cr_path, ff_path = generate_native_host_manifests(str(out_manifests), str(fake_host_exe))
    assert os.path.isfile(cr_path)
    assert os.path.isfile(ff_path)

    cr_data = json.loads(open(cr_path, "r", encoding="utf-8").read())
    ff_data = json.loads(open(ff_path, "r", encoding="utf-8").read())

    assert cr_data["name"] == ACTIVE_HOST
    assert cr_data["type"] == "stdio"
    assert os.path.normcase(cr_data["path"]) == os.path.normcase(str(fake_host_exe))
    assert cr_data["allowed_origins"] == list(get_allowed_chromium_origins(trailing_slash=True))

    assert ff_data["name"] == ACTIVE_HOST
    assert ff_data["type"] == "stdio"
    assert os.path.normcase(ff_data["path"]) == os.path.normcase(str(fake_host_exe))
    assert ff_data["allowed_extensions"] == sorted(get_allowed_firefox_extension_ids())


@pytest.mark.local_only
def test_brave_browser_native_messaging_registration(tmp_path):
    import os
    import winreg
    from scripts.register_extension import (
        generate_native_host_manifests,
        register_host,
        update_manifest_target_path,
    )

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    host_exe = os.path.join(base_dir, "JustPressDownloadHost.exe")
    ext_dir = os.path.join(base_dir, "extension")
    tmp_manifest, _ = generate_native_host_manifests(str(tmp_path), host_exe)

    key_paths = (
        r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\com.justpressdownload.host",
        r"Software\BraveSoftware\Brave\NativeMessagingHosts\com.justpressdownload.host",
    )
    prev_vals = {}
    for kp in key_paths:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, kp) as k:
                prev_vals[kp] = winreg.QueryValueEx(k, "")[0]
        except OSError:
            prev_vals[kp] = None

    try:
        update_manifest_target_path(tmp_manifest, host_exe, ext_dir)
        with open(tmp_manifest, "r", encoding="utf-8") as f:
            data = json.load(f)
        assert "allowed_origins" in data
        assert data["allowed_origins"] == ["chrome-extension://kajaphghkilckiohejdgmogjkhamomnb/"]

        ok_brave = register_host("brave", "com.justpressdownload.host", tmp_manifest)
        assert ok_brave is True
        ok_brave_alt = register_host("brave_alt", "com.justpressdownload.host", tmp_manifest)
        assert ok_brave_alt is True

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_paths[0]) as k:
            val, _ = winreg.QueryValueEx(k, "")
            assert os.path.normpath(val) == os.path.normpath(tmp_manifest)
    finally:
        for kp, old_v in prev_vals.items():
            try:
                if old_v is not None:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, kp) as k:
                        winreg.SetValue(k, "", winreg.REG_SZ, old_v)
                else:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, kp)
            except OSError:
                pass
