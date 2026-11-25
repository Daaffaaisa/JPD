import faulthandler
import gc
import os
import sys
import threading
import _thread
import pytest
from idm_gui.settings import settings


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "timeout(seconds): abort/fail test if execution exceeds timeout seconds",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    """Lightweight watchdog timeout hook without requiring pytest-timeout plugin."""
    marker = pyfuncitem.get_closest_marker("timeout")
    if marker is None or not marker.args:
        return None
    timeout_s = float(marker.args[0])
    timed_out = threading.Event()

    def _on_timeout():
        timed_out.set()
        try:
            sys.__stderr__.write(f"\n[pytest watchdog] {pyfuncitem.nodeid} exceeded {timeout_s}s\n")
            faulthandler.dump_traceback(file=sys.__stderr__, all_threads=True)
            sys.__stderr__.flush()
        except Exception:
            pass
        _thread.interrupt_main()

    timer = threading.Timer(timeout_s, _on_timeout)
    timer.daemon = True
    timer.start()
    try:
        testfunction = pyfuncitem.obj
        funcargs = pyfuncitem.funcargs
        testargs = {arg: funcargs[arg] for arg in pyfuncitem._fixtureinfo.argnames}
        testfunction(**testargs)
    except KeyboardInterrupt as exc:
        if timed_out.is_set():
            pytest.fail(f"Test timed out after {timeout_s}s (see stderr traceback)", pytrace=False)
        raise exc
    finally:
        timer.cancel()
    return True


@pytest.fixture(autouse=True)
def isolate_test_settings(monkeypatch, tmp_path):
    """
    Guarantees that no test execution ever reads from or writes to the user's
    actual production settings in ~/.idm_clone/settings.json or tasks.json.
    """
    test_cfg_path = str(tmp_path / "test_settings.json")
    monkeypatch.setattr(settings, "config_path", test_cfg_path)
    monkeypatch.setattr(settings, "data", {
        "category_paths": {},
        "max_connections": 8,
        "browser_integration": {
            "chrome": True,
            "edge": True,
            "firefox": True,
            "opera": False,
        },
        "autorun_startup": False,
        "close_to_tray": True,
        "start_minimized": False,
        "play_sound_on_complete": False,
        "confirm_on_delete": True,
        "autoclose_progress": False,
        "show_complete_dialog": True,
        "monitor_clipboard": True,
        "reduced_motion": False,
        "opaque_mode": False,
        "file_types": "3GP 7Z AAC ACE AIF ARJ ASF AVI BIN BZ2 EXE GZ GZIP IMG ISO LZH M4A M4V MKV MOV MP3 MP4 MPA MPE MPEG MPG MSI MSU OGG OGV PDF PLJ PPS PPT PPTX QT R0* R1* RA RAR RPM SEA SIT SITX TAR TIF TIFF TXT WAV WMA WMV Z ZIP",
        "exceptions": "*.speedtest.net *.fast.com",
        "temp_dir": os.path.join(str(tmp_path), "Temp"),
    })
    yield
    # Flush orphan Tk variables/images on main thread before background workers run GC.
    gc.collect()
