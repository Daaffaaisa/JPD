import os
import subprocess


def test_popup_html_contains_segmented_language_toggle():
    """Verify popup.html contains a clear dual-language toggle switch (ID / EN)."""
    popup_html_path = os.path.abspath("extension/popup.html")
    with open(popup_html_path, "r", encoding="utf-8") as f:
        html = f.read()

    assert "langSwitchContainer" in html
    assert "langBtnId" in html
    assert "langBtnEn" in html
    assert "lang-segment" in html


def test_popup_js_language_toggle_persists_to_storage():
    """Verify popup.js handles ID/EN toggle switch and persists jpd_language."""
    popup_js_path = os.path.abspath("extension/popup.js")
    with open(popup_js_path, "r", encoding="utf-8") as f:
        code = f.read()

    res = subprocess.run(["node", "-c", popup_js_path], capture_output=True, text=True)
    assert res.returncode == 0, f"JS Syntax Error: {res.stderr}"

    assert "langBtnId" in code
    assert "langBtnEn" in code
    assert "setLanguage" in code
    assert "jpd_language" in code
