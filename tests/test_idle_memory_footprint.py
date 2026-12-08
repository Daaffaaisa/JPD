import io
import os
import subprocess
import sys
import tempfile

import pytest


def _run_py_snippet(code: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def test_engine_lazy_imports_requests_only_on_first_session_use():
    """Importing jpd_core.engine and creating/closing an idle DownloadEngine must not load requests/urllib3."""
    code = """
import sys
from jpd_core.engine import DownloadEngine

assert "requests" not in sys.modules, "requests eagerly imported with jpd_core.engine"
assert "urllib3" not in sys.modules, "urllib3 eagerly imported with jpd_core.engine"
assert "charset_normalizer" not in sys.modules, "charset_normalizer eagerly imported"

eng = DownloadEngine()
assert "requests" not in sys.modules, "DownloadEngine() eagerly imported requests"
eng.close()
assert "requests" not in sys.modules, "DownloadEngine.close() eagerly imported requests"

# First real session access lazily creates a configured requests.Session
sess = eng.session
assert "requests" in sys.modules
assert sess.headers.get("User-Agent")
eng.close()
assert eng._session is None
print("OK")
"""
    res = _run_py_snippet(code)
    assert res.returncode == 0, f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}"
    assert "OK" in res.stdout


def test_gui_app_lazy_loads_dialog_modules_and_preserves_monkeypatch():
    """Importing jpd_gui.app must not eagerly import heavy dialog modules, while patch.object still works."""
    code = """
import sys
from unittest.mock import patch
import jpd_gui.app as app_mod

lazy_mods = [
    "jpd_gui.dialog_options",
    "jpd_gui.dialog_add_url",
    "jpd_gui.dialog_progress",
    "jpd_gui.dialog_complete",
    "jpd_gui.dialog_info",
    "jpd_gui.dialog_consent",
    "jpd_gui.dialog_extension_guide",
]
for m in lazy_mods:
    assert m not in sys.modules, f"{m} eagerly imported by jpd_gui.app"

with patch.object(app_mod, "DownloadCompleteDialog", return_value="patched") as mock_dlg:
    import jpd_gui.app_scheduler_worker as sw
    assert sw.DownloadCompleteDialog() == "patched"
    mock_dlg.assert_called_once()

print("OK")
"""
    res = _run_py_snippet(code)
    assert res.returncode == 0, f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}"
    assert "OK" in res.stdout


def test_ico_plugin_preregistration_skips_heavy_avif_webp_codecs():
    """Pre-registering PIL.IcoImagePlugin prevents pystray ICO serialization from triggering full Image.init()."""
    code = """
import io, sys
from PIL import Image, IcoImagePlugin
Image.preinit()
buf = io.BytesIO()
Image.new("RGBA", (32, 32), (10, 20, 30, 255)).save(buf, format="ICO")
assert len(buf.getvalue()) > 0
assert "PIL._avif" not in sys.modules, "PIL._avif unexpectedly loaded"
assert "PIL._webp" not in sys.modules, "PIL._webp unexpectedly loaded"
assert len(Image.ID) <= 10, f"Too many Pillow plugins loaded: {len(Image.ID)}"
print("OK")
"""
    res = _run_py_snippet(code)
    assert res.returncode == 0, f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}"
    assert "OK" in res.stdout


def test_ambient_mesh_engine_half_res_crop_and_trim_caches():
    """AmbientMeshEngine.crop_tinted_mesh uses half-res cache and trim_caches releases redundant PIL buffers."""
    from jpd_gui.theme import AmbientMeshEngine, GLASS_FILL_RGBA, TABLE_SURFACE_RGBA

    eng = AmbientMeshEngine(width=1280, height=800)
    crop = eng.crop_tinted_mesh(GLASS_FILL_RGBA, 40, 60, 240, 120)
    assert crop.size == (240, 120)
    assert crop.mode == "RGB"
    assert eng._mesh_img is None  # Did not allocate full 1280x800 master
    assert len(eng._tinted_mesh_cache) == 0
    assert len(eng._tinted_mesh_half_cache) == 1
    assert eng._mesh_half_img is not None
    assert eng._mesh_half_img.size == (640, 400)

    pil_panel = eng.create_glass_panel_pil(220, 90, 12, 16, 16, tint_rgba=TABLE_SURFACE_RGBA)
    assert pil_panel.size == (220, 90)
    assert len(eng._panel_img_cache) >= 1

    # Gentle trim drops redundant panel/backdrop caches while keeping tiny half-res mesh
    eng.trim_caches(aggressive=False)
    assert len(eng._panel_img_cache) == 0
    assert len(eng._backdrop_img_cache) == 0
    assert eng._mesh_img is None
    assert eng._mesh_half_img is not None

    # Aggressive trim (tray) releases half-res mesh & tinted caches too
    eng.trim_caches(aggressive=True)
    assert eng._mesh_half_img is None
    assert len(eng._tinted_mesh_half_cache) == 0

    # Regenerates cleanly on next render
    crop2 = eng.crop_tinted_mesh(GLASS_FILL_RGBA, 0, 0, 100, 50)
    assert crop2.size == (100, 50)
