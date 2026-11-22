import os
import tkinter as tk
from unittest.mock import MagicMock
import pytest

from idm_gui.app import format_bytes, IDMGUIApp


def test_format_bytes():
    assert format_bytes(500) == "500 B"
    assert format_bytes(1024) == "1.0 KB"
    assert format_bytes(1024 * 1024 * 5) == "5.0 MB"
    assert format_bytes(1024 * 1024 * 1024 * 2) == "2.00 GB"


@pytest.mark.timeout(8)
def test_gui_app_initialization():
    root = tk.Tk()
    root.withdraw()
    after_spy = MagicMock(wraps=root.after)
    root.after = after_spy  # type: ignore[method-assign]
    app = IDMGUIApp(root)
    try:
        assert app.root is root
        assert app.queue is not None
        assert app.engine is not None
        assert root.title() == "Just Press Download"
        after_spy.assert_called()
    finally:
        try:
            if getattr(app, "server", None):
                app.server.stop()
        except Exception:
            pass
        try:
            if getattr(app, "tray_icon", None):
                app.tray_icon.stop()
        except Exception:
            pass
        root.destroy()
