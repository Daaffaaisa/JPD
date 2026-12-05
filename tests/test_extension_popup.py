import json
import os
import subprocess


def test_popup_html_contains_dark_tokens_and_accessibility():
    popup_path = os.path.abspath("extension/popup.html")
    assert os.path.exists(popup_path)

    with open(popup_path, "r", encoding="utf-8") as f:
        html = f.read()

    # Checks for Midnight Slate & Sapphire tokens
    assert "#0f131d" in html
    assert "#2563eb" in html
    assert "#1b2230" in html

    # Checks for pulse animation and accessibility media query
    assert "prefers-reduced-motion" in html
    assert "pulseGreen" in html
    assert "status-dot" in html

    # Checks required functional IDs (including per-site optional login button)
    assert 'id="status"' in html
    assert 'id="urlInput"' in html
    assert 'id="downloadBtn"' in html
    assert 'id="includeLoginBtn"' in html


def test_popup_and_background_js_syntax():
    for rel in ("extension/popup.js", "extension/background.js"):
        js_path = os.path.abspath(rel)
        assert os.path.exists(js_path)
        res = subprocess.run(["node", "-c", js_path], capture_output=True, text=True)
        assert res.returncode == 0, f"JS Syntax error in {rel}: {res.stderr}"

    with open(os.path.abspath("extension/popup.js"), "r", encoding="utf-8") as f:
        code = f.read()

    assert "STRINGS" in code
    assert "jpd_language" in code
    assert "langToggleBtn" in code
    assert ".innerHTML" not in code


def test_manifest_extension_name_and_editions(tmp_path):
    from jpd_core.extension_packager import build_store_safe_extension_package

    manifest_path = os.path.abspath("extension/manifest.json")
    with open(manifest_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["name"] == "JPD Integration Module"
    assert "content_scripts" in data
    assert data.get("optional_permissions") == ["cookies"]

    # Store-Safe Edition strips content_scripts, webRequest, and <all_urls>
    store_dir = build_store_safe_extension_package(str(tmp_path / "ext_store"))
    store_manifest = json.load(open(os.path.join(store_dir, "manifest.json"), encoding="utf-8"))
    assert "content_scripts" not in store_manifest
    assert "webRequest" not in store_manifest.get("permissions", [])
    assert store_manifest["host_permissions"] == ["http://127.0.0.1:19900/*"]
    assert store_manifest["optional_permissions"] == ["cookies"]


def test_extension_dual_language_prominent_toggle_and_live_content_sync():
    """Verify popup has dedicated language selector card, cookie auth label, and live content.js sync."""
    popup_html_path = os.path.abspath("extension/popup.html")
    popup_js_path = os.path.abspath("extension/popup.js")
    content_js_path = os.path.abspath("extension/content.js")

    with open(popup_html_path, "r", encoding="utf-8") as f:
        html = f.read()
    with open(popup_js_path, "r", encoding="utf-8") as f:
        p_code = f.read()
    with open(content_js_path, "r", encoding="utf-8") as f:
        c_code = f.read()

    assert "lang-selector-card" in html
    assert "lblLanguage" in html
    assert "langBtnId" in html
    assert "langBtnEn" in html

    assert "langBtnId.addEventListener" in p_code
    assert "langBtnEn.addEventListener" in p_code
    assert "jpd_set_language" in p_code
    assert "label_language" in p_code
    assert "Include login for this site" in p_code

    assert "jpd_set_language" in c_code
    assert "updatePanelTexts" in c_code
    assert "changes.jpd_language" in c_code
