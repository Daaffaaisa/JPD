"""Comprehensive E2E & unit tests for v1.0.1 UX features:
1. Visual Step-by-Step Extension Guide + fresh-install auto-popup + 'Never show again'
2. Plain-language '?' help badges across all 4 Settings tabs (ID & EN)
3. Hybrid Feedback & Bug Report dialog (GitHub Issues, Discord PM, Email, System Info)
4. Post-update 'What's New in v1.0.1' popup + Settings re-open trigger
"""

from __future__ import annotations

import tkinter as tk
import pytest

from jpd_core.release_notes import (
    SUPPORT_DISCORD_PM_URL,
    SUPPORT_EMAIL,
    SUPPORT_GITHUB_ISSUES_URL,
    get_whats_new_content,
)
from jpd_core.updater import APP_VERSION
from jpd_gui.app import JPDApp
from jpd_gui.dialogs import (
    ExtensionInstallGuideDialog,
    FeedbackDialog,
    OptionsDialog,
    WhatsNewDialog,
)
from jpd_gui.ext_guide_illustrations import render_extension_step_image
from jpd_gui.settings import SettingsManager


@pytest.fixture
def isolated_v101_app(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("JPD_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("JPD_DATA_DIR", str(cfg_dir))
    root = tk.Tk()
    root.geometry("1040x640+20+20")
    app = JPDApp(root, ipc_port=0)
    root.update()
    yield root, app, tmp_path
    for attr in ("_ext_guide_dialog", "_feedback_dialog", "_whats_new_dialog"):
        dlg = getattr(app, attr, None)
        if dlg is not None:
            try:
                dlg.close()
            except Exception:
                pass
    if getattr(app, "_options_dialog", None) is not None:
        try:
            app._options_dialog.top.destroy()
        except Exception:
            pass
    try:
        app.server.stop()
    except Exception:
        pass
    try:
        root.destroy()
    except Exception:
        pass


def test_extension_guide_illustrations_render_crisp_for_all_steps_and_langs():
    for scale in (1.0, 1.5, 2.0):
        w, h = int(round(526 * scale)), int(round(214 * scale))
        for lang in ("id", "en"):
            for step_idx in range(4):
                im = render_extension_step_image("chromium", step_idx, width=w, height=h, lang=lang, scale=scale)
                assert im.size == (w, h)
                assert len(im.getcolors(maxcolors=4096) or [1] * 25) > 20
            for step_idx in range(3):
                im = render_extension_step_image("firefox", step_idx, width=w, height=h, lang=lang, scale=scale)
                assert im.size == (w, h)
                assert len(im.getcolors(maxcolors=4096) or [1] * 25) > 20


def test_visual_extension_guide_stepper_and_never_show_again_onboarding(isolated_v101_app):
    root, app, _ = isolated_v101_app
    app.set_language("id")
    app.settings.update_fields(
        last_seen_version="",
        fresh_installer_setup=True,
        show_extension_guide_on_startup=True,
    )

    # Fresh install -> opens Visual Extension Guide with 'Never show again' checkbox
    shown = app._maybe_show_startup_onboarding()
    root.update()
    assert shown == "extension_guide"
    guide = app._ext_guide_dialog
    assert isinstance(guide, ExtensionInstallGuideDialog)
    assert guide.cb_never_show is not None
    assert guide.never_show_var.get() is False
    assert "Langkah 1 dari 4" in guide.lbl_step_counter.cget("text")
    assert guide._step_photo is not None

    # Navigate Chromium steps 1 -> 4 (verifying animated pill indicator tracks step transitions cleanly)
    guide.next_step()
    assert "Langkah 2 dari 4" in guide.lbl_step_counter.cget("text")
    assert guide.step_indicator._target_idx == 1
    assert guide.step_indicator._photo is not None
    guide.next_step()
    guide.next_step()
    assert "Langkah 4 dari 4" in guide.lbl_step_counter.cget("text")
    assert guide.step_indicator._target_idx == 3
    assert guide.btn_next.cget("state") == "disabled"
    guide.prev_step()
    assert "Langkah 3 dari 4" in guide.lbl_step_counter.cget("text")
    assert guide.step_indicator._target_idx == 2

    # Default Chromium flavor is Chrome; switching Edge/Brave/Opera updates active URL & Copy URL clipboard
    assert guide.current_copy_url() == "chrome://extensions"
    guide.select_chromium_flavor("brave")
    assert guide.current_copy_url() == "brave://extensions"
    guide._handle_copy_url()
    assert root.clipboard_get() == "brave://extensions"
    guide.select_chromium_flavor("edge")
    assert guide.current_copy_url() == "edge://extensions"
    guide.select_chromium_flavor("opera")
    assert guide.current_copy_url() == "opera://extensions"
    guide.select_chromium_flavor("chrome")

    # Copy folder path copies extensions_dir directly for quick Ctrl+V in Load unpacked
    if guide.extensions_dir:
        guide._handle_copy_folder_path()
        assert root.clipboard_get() == guide.extensions_dir

    # Switch to Firefox tab -> 3 steps
    guide.select_browser("firefox")
    assert "Langkah 1 dari 3" in guide.lbl_step_counter.cget("text")
    guide._handle_copy_url()
    assert root.clipboard_get() == "about:debugging#/runtime/this-firefox"

    # Closing WITHOUT checking "Never show again" keeps show_extension_guide_on_startup=True
    # so the popup ALWAYS re-appears on subsequent startups until explicitly checked!
    guide.close()
    root.update()
    assert app.settings.get_show_extension_guide_on_startup() is True
    assert app._maybe_show_startup_onboarding() == "extension_guide"
    root.update()
    guide2 = app._ext_guide_dialog
    assert isinstance(guide2, ExtensionInstallGuideDialog)

    # Check "Never show again" and close -> persists False, stops auto-showing
    guide2.never_show_var.set(True)
    guide2.close()
    root.update()
    assert app.settings.get_show_extension_guide_on_startup() is False
    assert app.settings.get_last_seen_version() == APP_VERSION

    # Next startup on same version does NOT auto-pop again
    assert app._maybe_show_startup_onboarding() is None


def test_settings_plain_language_help_badges_across_all_4_tabs(tmp_path):
    root = tk.Tk()
    root.withdraw()
    try:
        for lang in ("id", "en"):
            sm = SettingsManager(config_path=str(tmp_path / f"help_{lang}.json"))
            sm.set_language(lang)
            from jpd_gui.settings import settings as global_settings

            global_settings.set_language(lang)
            dlg = OptionsDialog(root, settings_manager=sm)
            dlg.top.update()
            try:
                assert len(dlg._help_badges) >= 20, f"Expected >=20 '?' help badges in {lang}, got {len(dlg._help_badges)}"
                for badge in dlg._help_badges:
                    assert badge.help_text and len(badge.help_text.strip()) >= 25
                    assert badge.tooltip_obj.text == badge.help_text
            finally:
                dlg.top.destroy()
    finally:
        root.destroy()


def test_hybrid_feedback_dialog_channels_and_sysinfo(isolated_v101_app):
    root, app, _ = isolated_v101_app
    app.set_language("id")
    opened_urls: list[str] = []

    dlg = FeedbackDialog(root, on_open_url=opened_urls.append)
    root.update()
    try:
        dlg._open_github()
        dlg._open_discord()
        dlg._open_email()
        assert opened_urls[0] == SUPPORT_GITHUB_ISSUES_URL
        assert opened_urls[1] == SUPPORT_DISCORD_PM_URL
        assert opened_urls[2].startswith(f"mailto:{SUPPORT_EMAIL}?")
        assert APP_VERSION in opened_urls[2]

        dlg._copy_email()
        assert root.clipboard_get() == SUPPORT_EMAIL
        dlg._copy_sysinfo()
        clip_sys = root.clipboard_get()
        assert f"Just Press Download v{APP_VERSION}" in clip_sys
    finally:
        dlg.close()

    # Also verify Feedback & What's New buttons inside Settings open their modals
    opt = app.open_options_dialog()
    root.update()
    try:
        assert hasattr(opt, "btn_feedback")
        assert hasattr(opt, "btn_whats_new")
        opt.btn_feedback.command()
        root.update()
        assert isinstance(app._feedback_dialog, FeedbackDialog)
        app._feedback_dialog.close()
        root.update()

        opt.btn_whats_new.command()
        root.update()
        assert isinstance(app._whats_new_dialog, WhatsNewDialog)
        app._whats_new_dialog.close()
        root.update()
    finally:
        opt.top.destroy()


def test_whats_new_post_update_popup_triggers_once(isolated_v101_app):
    root, app, _ = isolated_v101_app
    app.set_language("id")
    app.settings.update_fields(
        last_seen_version="1.0.0",
        fresh_installer_setup=False,
        show_extension_guide_on_startup=False,
    )

    shown = app._maybe_show_startup_onboarding()
    root.update()
    assert shown == "whats_new"
    wn = app._whats_new_dialog
    assert isinstance(wn, WhatsNewDialog)
    assert wn.version == APP_VERSION
    assert APP_VERSION in wn.lbl_title.cget("text")
    assert len(wn._highlight_labels) >= 3
    wn.close()
    root.update()

    # Saved last_seen_version prevents repeat popup on next launch
    assert app.settings.get_last_seen_version() == APP_VERSION
    assert app._maybe_show_startup_onboarding() is None

    # If user upgraded while show_extension_guide_on_startup is STILL True, closing What's New chains Extension Guide
    app.settings.update_fields(
        last_seen_version="1.0.0",
        fresh_installer_setup=False,
        show_extension_guide_on_startup=True,
    )
    assert app._maybe_show_startup_onboarding() == "whats_new"
    root.update()
    app._whats_new_dialog.close()
    root.update()
    assert isinstance(app._ext_guide_dialog, ExtensionInstallGuideDialog)
    app._ext_guide_dialog.never_show_var.set(True)
    app._ext_guide_dialog.close()
    root.update()
    assert app.settings.get_show_extension_guide_on_startup() is False

    # Content helper works cleanly in both languages
    en_c = get_whats_new_content("1.0.1", "en")
    id_c = get_whats_new_content("1.0.1", "id")
    assert "1.0.1" in en_c["title"] and "1.0.1" in id_c["title"]
    assert len(en_c["highlights"]) >= 4 and len(id_c["highlights"]) >= 4
