import faulthandler
import functools
import gc
import os
import random
import sys
import threading
import time
import tkinter as tk
import weakref
import _thread
import pytest
from jpd_gui.settings import settings

_RANDOM_ORDER_SEED: int | None = None

_LIVE_TK_WINDOWS: "weakref.WeakSet[tk.Misc]" = weakref.WeakSet()
_ORIG_TOPLEVEL_INIT = tk.Toplevel.__init__
_ORIG_TK_INIT = tk.Tk.__init__


@functools.wraps(_ORIG_TOPLEVEL_INIT)
def _tracked_toplevel_init(self, *args, **kwargs):
    _ORIG_TOPLEVEL_INIT(self, *args, **kwargs)
    _LIVE_TK_WINDOWS.add(self)


@functools.wraps(_ORIG_TK_INIT)
def _tracked_tk_init(self, *args, **kwargs):
    _ORIG_TK_INIT(self, *args, **kwargs)
    _LIVE_TK_WINDOWS.add(self)


tk.Toplevel.__init__ = _tracked_toplevel_init  # type: ignore[method-assign]
tk.Tk.__init__ = _tracked_tk_init  # type: ignore[method-assign]


def pytest_addoption(parser):
    parser.addoption(
        "--random-order",
        action="store_true",
        default=False,
        help="Randomize collected test execution order to verify test isolation.",
    )
    parser.addoption(
        "--random-order-seed",
        action="store",
        type=int,
        default=None,
        help="Explicit integer seed for --random-order.",
    )


def pytest_configure(config):
    global _RANDOM_ORDER_SEED
    config.addinivalue_line(
        "markers",
        "timeout(seconds): abort/fail test if execution exceeds timeout seconds",
    )
    if config.getoption("--random-order"):
        seed = config.getoption("--random-order-seed")
        if seed is None:
            seed = int(time.time() * 1000) & 0x7FFFFFFF
        _RANDOM_ORDER_SEED = seed
    else:
        _RANDOM_ORDER_SEED = None


def pytest_report_header(config):
    if _RANDOM_ORDER_SEED is not None:
        return [f"random-order: enabled (seed={_RANDOM_ORDER_SEED})"]
    return []


def pytest_collection_modifyitems(config, items):
    if _RANDOM_ORDER_SEED is not None:
        rng = random.Random(_RANDOM_ORDER_SEED)
        rng.shuffle(items)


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


def _cleanup_orphan_tk_toplevels(pre_existing: set[int]) -> None:
    """Releases any active Tk grab and closes orphan Toplevel/Tk windows created during a test."""
    candidates: list[tk.Misc] = list(_LIVE_TK_WINDOWS)
    try:
        def_root = getattr(tk, "_default_root", None)
        if def_root is not None and def_root not in candidates:
            candidates.append(def_root)
    except Exception:
        pass

    # Release any active grab on any live window first
    for w in list(candidates):
        try:
            if w.winfo_exists():
                cur = w.grab_current()
                if cur is not None:
                    cur.grab_release()
        except Exception:
            pass

    # Destroy newly spawned orphan Toplevels first, then orphan Tk roots
    for cls in (tk.Toplevel, tk.Tk):
        for w in list(candidates):
            if not isinstance(w, cls) or id(w) in pre_existing:
                continue
            try:
                if w.winfo_exists():
                    w.destroy()
            except Exception:
                pass

    for w in list(candidates):
        if id(w) in pre_existing:
            try:
                if w.winfo_exists():
                    w.update_idletasks()
            except Exception:
                pass


def _alloc_free_loopback_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def isolate_test_settings(monkeypatch, tmp_path):
    """
    Guarantees that no test execution ever reads from or writes to the user's
    actual production settings in ~/.idm_clone/settings.json or tasks.json,
    binds an isolated OS-chosen ephemeral IPC port (never colliding with real port 19900),
    and ensures any orphan modal Toplevel/grab is always torn down even on failure.
    """
    pre_existing: set[int] = {id(w) for w in list(_LIVE_TK_WINDOWS)}

    from jpd_gui.theme import AmbientMeshEngine, drain_deferred_tk_gc
    from jpd_core.browser_registry import delete_hkcu_tree

    monkeypatch.setenv("JPD_IPC_PORT", str(_alloc_free_loopback_port()))
    test_appdata = tmp_path / "_isolated_localappdata"
    test_appdata.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCALAPPDATA", str(test_appdata))
    test_reg_root = rf"Software\JustPressDownloadTestIsolated\run_{os.getpid()}_{id(tmp_path)}"
    monkeypatch.setenv("JPD_REGISTRY_TEST_ROOT", test_reg_root)

    test_cfg_path = str(tmp_path / "test_settings.json")
    monkeypatch.setattr(settings, "config_path", test_cfg_path)
    monkeypatch.setattr(settings, "last_corrupt_backup", None)
    monkeypatch.setattr(settings, "last_migration_backup", None)
    monkeypatch.setattr(settings, "_pending_corrupt_notice", None)
    monkeypatch.setattr(settings, "data", {
        "settings_version": 1,
        "language": "id",
        "category_paths": {},
        "max_connections": 8,
        "max_simultaneous_downloads": 3,
        "connection_type": "high",
        "browser_integration": {
            "chrome": True,
            "edge": True,
            "firefox": True,
            "opera": False,
            "brave": True,
            "other_chromium": True,
        },
        "autorun_startup": False,
        "close_to_tray": True,
        "start_minimized": False,
        "play_sound_on_complete": False,
        "confirm_on_delete": True,
        "autoclose_progress": False,
        "show_complete_dialog": True,
        "monitor_clipboard": False,
        "reduced_motion": False,
        "opaque_mode": False,
        "file_types": settings.DEFAULT_FILE_TYPES,
        "exceptions": "*.speedtest.net *.fast.com",
        "temp_dir": os.path.join(str(tmp_path), "Temp"),
    })
    try:
        yield
    finally:
        try:
            delete_hkcu_tree(test_reg_root)
        except Exception:
            pass
        _cleanup_orphan_tk_toplevels(pre_existing)
        try:
            AmbientMeshEngine.get_shared().stop_animation()
            AmbientMeshEngine.get_shared().invalidate_caches()
        except Exception:
            pass
        # Flush orphan Tk variables/images on main thread before background workers run GC.
        gc.collect()
        drain_deferred_tk_gc()
