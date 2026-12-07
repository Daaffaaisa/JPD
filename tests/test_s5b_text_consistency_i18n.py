"""S5 Bagian B: EN/ID text consistency, terminology uniformity, and live widget-tree i18n scan."""

from __future__ import annotations

import os
import re
import tkinter as tk
from pathlib import Path

import pytest

from jpd_gui.app import JPDApp
from jpd_gui.dialogs import (
    AddUrlDialog,
    BrowserConflictConfirmDialog,
    ClipboardConsentDialog,
    DownloadCompleteDialog,
    DownloadInfoDialog,
    DownloadProgressDialog,
    OptionsDialog,
)
from jpd_gui.i18n import STRINGS, tr
from jpd_gui.settings import settings


def _walk_visible_texts(widget: tk.Widget) -> list[str]:
    out: list[str] = []
    try:
        t = widget.cget("text")
        if t and str(t).strip():
            out.append(str(t).strip())
    except Exception:
        pass
    if isinstance(widget, tk.Canvas):
        try:
            for cid in widget.find_all():
                if widget.type(cid) == "text":
                    txt = widget.itemcget(cid, "text")
                    if txt and str(txt).strip():
                        out.append(str(txt).strip())
        except Exception:
            pass
    for ch in widget.winfo_children():
        out.extend(_walk_visible_texts(ch))
    return out


def test_s5b_i18n_key_and_placeholder_parity():
    id_keys = set(STRINGS["id"].keys())
    en_keys = set(STRINGS["en"].keys())
    assert id_keys == en_keys, f"Key mismatch: id-en={id_keys - en_keys}, en-id={en_keys - id_keys}"

    for key in sorted(id_keys):
        vi, ve = STRINGS["id"][key], STRINGS["en"][key]
        assert type(vi) is type(ve), f"Type mismatch for key {key}"
        if isinstance(vi, str):
            pi = sorted(re.findall(r"\{(\w+)\}", vi))
            pe = sorted(re.findall(r"\{(\w+)\}", ve))
            assert pi == pe, f"Placeholder mismatch for {key}: ID={pi} EN={pe}"
        elif isinstance(vi, list):
            assert len(vi) == len(ve), f"List length mismatch for {key}"


def test_s5b_id_terminology_uniformity():
    """Indonesian UI strings must consistently use unduhan/jeda/antrean/berkas (never file/download/pause/queue/antrian/mengantri)."""
    forbidden_id = ("file", "download", "pause", "queue", "antrian", "mengantri")
    violations: list[str] = []
    for key, val in STRINGS["id"].items():
        if not isinstance(val, str):
            continue
        cleaned = val.lower().replace("just press download", "").replace("language", "")
        for bad in forbidden_id:
            if re.search(rf"\b{bad}\b", cleaned):
                violations.append(f"{key} ({bad}): {val!r}")
    assert not violations, f"Indonesian terminology violations found:\n" + "\n".join(violations)


def test_s5b_sentence_case_consistency_on_audited_keys():
    # Empty state
    assert tr("empty_title", lang="en") == "No downloads yet"
    assert tr("empty_title", lang="id") == "Belum ada unduhan"
    assert tr("empty_btn", lang="en") == "+ Add new download"
    assert tr("empty_btn", lang="id") == "+ Tambah unduhan baru"
    # Progress dialog Tab 2 & 3
    assert tr("prog_limiter_enable", lang="en") == "Enable speed limiter for this download"
    assert tr("prog_limiter_enable", lang="id") == "Aktifkan pembatas kecepatan untuk unduhan ini"
    assert tr("prog_limiter_max", lang="en") == "Maximum speed limit:"
    assert tr("prog_limiter_max", lang="id") == "Batas kecepatan maksimum:"
    assert tr("prog_auto_actions", lang="en") == "Automatic actions when finished:"
    assert tr("prog_auto_actions", lang="id") == "Tindakan otomatis setelah selesai:"
    assert tr("prog_unit_kbs", lang="id") == "KB/s"
    assert tr("prog_unit_kbs", lang="en") == "KB/s"
    # Add URL & Conflict & Confirmations
    assert tr("dlg_add_title", lang="en") == "Enter URL to download"
    assert tr("dlg_add_title", lang="id") == "Masukkan URL untuk mengunduh"
    assert tr("opt_breg_confirm_title", lang="en") == "Replace browser host registration?"
    assert tr("opt_breg_confirm_title", lang="id") == "Ganti pendaftaran host peramban?"
    assert tr("opt_breg_empty_val", lang="en") == "(empty)"
    assert tr("opt_breg_empty_val", lang="id") == "(kosong)"
    # Resume notices routed through i18n
    assert "Berkas di server berubah" in tr("resume_notice_file_changed", lang="id")
    assert "Dilanjutkan dari" in tr("resume_notice_resumed_from", lang="id", tail="50%")
    assert "Resumed from" in tr("resume_notice_resumed_from", lang="en", tail="50%")


def test_s5b_live_widget_tree_scan_no_untranslated_leaks(tmp_path: Path, monkeypatch):
    """Instantiates Main Window + all 7 dialogs in both ID and EN and scans every widget/canvas text."""
    orig_data = dict(settings.data)
    orig_cfg = settings.config_path
    try:
        for lang in ("id", "en"):
            cfg_dir = tmp_path / f"cfg_{lang}"
            dl_dir = tmp_path / f"dl_{lang}"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            dl_dir.mkdir(parents=True, exist_ok=True)
            settings.config_path = str(cfg_dir / "settings.json")
            monkeypatch.setattr(settings, "get_tasks_filepath", lambda p=cfg_dir: str(p / "tasks.json"))
            settings.data["language"] = lang
            settings.data["start_minimized"] = False
            settings.data["close_to_tray"] = False
            settings.data["reduced_motion"] = True

            root = tk.Tk()
            app = JPDApp(root, ipc_port=0)
            for _ in range(4):
                root.update_idletasks()
                root.update()

            all_texts: list[str] = []
            all_texts.extend(_walk_visible_texts(root))

            d_add = AddUrlDialog(root)
            root.update()
            all_texts.extend(_walk_visible_texts(d_add.top))
            d_add._on_cancel()

            d_info = DownloadInfoDialog(
                root,
                url="https://example.com/demo.zip",
                title="demo.zip",
                category="Umum",
                default_folder=str(dl_dir),
                probed_size=2048,
                is_probing=False,
            )
            root.update()
            all_texts.extend(_walk_visible_texts(d_info.top))
            d_info._on_cancel()

            d_prog = DownloadProgressDialog(
                root,
                task_id="scan-prog",
                url="https://example.com/demo.zip",
                output_path=str(dl_dir / "demo.zip"),
                total_bytes=2048,
                parts=4,
                preview_demo=True,
            )
            for tab_n in (1, 2, 3):
                d_prog._switch_tab(tab_n)
                root.update()
                all_texts.extend(_walk_visible_texts(d_prog.top))
            d_prog.close()

            done_fp = dl_dir / "done.pdf"
            done_fp.write_bytes(b"%PDF-1.4\n")
            d_comp = DownloadCompleteDialog(root, title="done.pdf", output_path=str(done_fp), total_bytes=1024)
            root.update()
            all_texts.extend(_walk_visible_texts(d_comp.top))
            d_comp.close()

            d_opt = OptionsDialog(root, settings_mgr=settings, ipc_active=True, ipc_port=19900)
            for tab_k in ("general", "file_types", "save_to", "connection"):
                d_opt.select_tab(tab_k)
                root.update()
                all_texts.extend(_walk_visible_texts(d_opt.top))
            d_opt._on_cancel()

            d_clip = ClipboardConsentDialog(root)
            root.update()
            all_texts.extend(_walk_visible_texts(d_clip.top))
            d_clip._on_cancel()

            d_conf = BrowserConflictConfirmDialog(
                root,
                conflicts={r"Software\Test": {"current_value": "", "browsers": ["chrome"]}},
            )
            root.update()
            all_texts.extend(_walk_visible_texts(d_conf.top))
            d_conf._on_cancel()

            joined = "\n".join(all_texts)
            if lang == "id":
                assert "Belum ada unduhan" in joined
                assert "(kosong)" in joined
                assert "~2 dtk" in joined
                assert "Aktifkan pembatas kecepatan untuk unduhan ini" in joined
                for leak in ("(empty)", "~2 s", "No Downloads Yet", "No downloads yet", "Enable Speed Limiter", "Replace Browser Host"):
                    assert leak not in joined, f"Untranslated English leak in ID widget tree: {leak!r}"
            else:
                assert "No downloads yet" in joined
                assert "(empty)" in joined
                assert "~2 s" in joined
                assert "Enable speed limiter for this download" in joined
                for leak in ("(kosong)", "~2 dtk", "Belum ada unduhan", "Aktifkan pembatas", "Ganti pendaftaran"):
                    assert leak not in joined, f"Untranslated Indonesian leak in EN widget tree: {leak!r}"

            app._shutting_down = True
            if getattr(app, "server", None):
                app.server.stop()
            root.destroy()
    finally:
        settings.config_path = orig_cfg
        settings.data.clear()
        settings.data.update(orig_data)
