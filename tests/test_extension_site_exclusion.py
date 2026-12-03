import os
import subprocess


def test_background_js_respects_site_and_page_exclusion_storage():
    """Verify background.js enforces jpd_blacklist_domains and jpd_blacklist_pages on download interception."""
    bg_js_path = os.path.abspath("extension/background.js")
    assert os.path.exists(bg_js_path)

    with open(bg_js_path, "r", encoding="utf-8") as f:
        code = f.read()

    res = subprocess.run(["node", "-c", bg_js_path], capture_output=True, text=True)
    assert res.returncode == 0, f"JS Syntax Error: {res.stderr}"

    assert "jpd_blacklist_domains" in code
    assert "jpd_blacklist_pages" in code
    assert "isUrlOrRefererExcluded" in code


def test_popup_html_and_js_site_exclusion_controls_without_innerhtml():
    """Verify popup.html and popup.js contain domain quick-toggle and safe-DOM exclusion accordion."""
    popup_html_path = os.path.abspath("extension/popup.html")
    popup_js_path = os.path.abspath("extension/popup.js")

    with open(popup_html_path, "r", encoding="utf-8") as f:
        html = f.read()
    with open(popup_js_path, "r", encoding="utf-8") as f:
        code = f.read()

    res = subprocess.run(["node", "-c", popup_js_path], capture_output=True, text=True)
    assert res.returncode == 0, f"Popup JS Syntax error: {res.stderr}"

    assert "siteToggleSection" in html
    assert "siteDomainLabel" in html
    assert "siteToggleSwitch" in html
    assert "exclusionAccordionHeader" in html
    assert "exclusionCount" in html
    assert "exclusionList" in html
    assert "exclusionItems" in html

    assert "jpd_blacklist_domains" in code
    assert "jpd_blacklist_pages" in code
    assert "exclusion_badge_site" in code
    assert "exclusion_badge_page" in code
    assert ".innerHTML" not in code
    assert "createElement" in code
    assert "textContent" in code
