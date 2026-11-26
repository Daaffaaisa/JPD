import os
import tempfile
import pytest

from idm_gui.settings import SettingsManager


def test_settings_manager_defaults():
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_file = os.path.join(tmpdir, "test_settings.json")
        sm = SettingsManager(config_path=cfg_file)

        # Default path when not remembered
        default_dir = os.path.join(tmpdir, "Downloads")
        video_path = sm.get_category_path("Video", default_base=default_dir)
        assert video_path == os.path.join(default_dir, "Video")


def test_settings_manager_remember_and_persist_category_path():
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_file = os.path.join(tmpdir, "test_settings.json")
        sm = SettingsManager(config_path=cfg_file)

        custom_video_dir = os.path.join(tmpdir, "MyCustomVideos")
        sm.set_category_path("Video", custom_video_dir)

        # Retrieve immediately
        assert sm.get_category_path("Video") == custom_video_dir

        # Reload from fresh instance to verify persistence on disk
        sm2 = SettingsManager(config_path=cfg_file)
        assert sm2.get_category_path("Video") == custom_video_dir


def test_settings_manager_max_connections():
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_file = os.path.join(tmpdir, "test_settings.json")
        sm = SettingsManager(config_path=cfg_file)

        # Default max connections (8, matching IDM standard)
        assert sm.get_max_connections() == 8

        # Set to 32
        sm.set_max_connections(32)
        assert sm.get_max_connections() == 32

        # Verify persistence on reload
        sm2 = SettingsManager(config_path=cfg_file)
        assert sm2.get_max_connections() == 32


def test_settings_manager_language_persistence():
    with tempfile.TemporaryDirectory() as tmpdir:
        cfg_file = os.path.join(tmpdir, "test_settings.json")
        sm = SettingsManager(config_path=cfg_file)

        # Default is Indonesian 'id'
        assert sm.get_language() == "id"

        # Set to English
        sm.set_language("en")
        assert sm.get_language() == "en"

        # Persisted across instances
        sm2 = SettingsManager(config_path=cfg_file)
        assert sm2.get_language() == "en"

        # Set back to Indonesian
        sm2.set_language("id")
        assert sm2.get_language() == "id"


def test_settings_migration_deduplicates_category_aliases_with_single_backup_and_atomic_save(tmp_path, caplog):
    import glob
    import json
    import logging
    import time

    cfg_file = tmp_path / "settings.json"
    user_prog = tmp_path / "MyPrograms"
    old_prog_dup = tmp_path / "OlderPrograms"
    user_umum = tmp_path / "MyGeneral"
    old_prog_dup.mkdir()
    time.sleep(0.02)
    user_prog.mkdir()
    user_umum.mkdir()

    # Touch mtime on user_prog to guarantee it is strictly newer than old_prog_dup
    now = time.time()
    os.utime(old_prog_dup, (now - 100, now - 100))
    os.utime(user_prog, (now, now))

    default_gen = os.path.join(os.path.expanduser("~"), "Downloads", "General")
    synthetic = {
        "language": "en",
        "unknown_top_key": {"preserved": True},
        "category_paths": {
            "Umum": str(user_umum),
            "General": default_gen,  # default should lose to non-default Umum
            "Programs": str(old_prog_dup),
            "Program": str(user_prog),  # newer directory should win & log conflict
            "Documents": str(tmp_path / "Docs"),
            "CustomCategory": str(tmp_path / "CustomCat"),
        },
    }
    cfg_file.write_text(json.dumps(synthetic, indent=2), encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        sm = SettingsManager(config_path=str(cfg_file))

    backups = glob.glob(str(tmp_path / "settings.json.bak-*"))
    assert len(backups) == 1
    assert json.loads(open(backups[0], encoding="utf-8").read()) == synthetic

    # Atomic save left no stray .tmp files and wrote settings_version
    assert not glob.glob(str(tmp_path / "*.tmp.*"))
    assert sm.data["settings_version"] == SettingsManager.SETTINGS_VERSION
    assert sm.data["unknown_top_key"] == {"preserved": True}

    cats = sm.data["category_paths"]
    assert set(cats.keys()) == {"Umum", "Program", "Dokumen", "CustomCategory"}
    assert cats["Umum"] == str(user_umum)
    assert cats["Program"] == str(user_prog)
    assert cats["Dokumen"] == str(tmp_path / "Docs")
    assert cats["CustomCategory"] == str(tmp_path / "CustomCat")
    assert "Program" in caplog.text

    # Canonical getter & setter never recreate dual keys
    assert sm.get_category_path("General") == str(user_umum)
    assert sm.get_category_path("Documents") == str(tmp_path / "Docs")
    new_vid = str(tmp_path / "NewVideos")
    sm.set_category_path("Video", new_vid)
    sm.set_category_path("Programs", str(tmp_path / "AltPrograms"))
    assert "Programs" not in sm.data["category_paths"]
    assert sm.get_category_path("Program") == os.path.abspath(str(tmp_path / "AltPrograms"))

    # Reloading after migration does NOT create another .bak file
    sm_reloaded = SettingsManager(config_path=str(cfg_file))
    assert len(glob.glob(str(tmp_path / "settings.json.bak-*"))) == 1
    assert sm_reloaded.data["settings_version"] == SettingsManager.SETTINGS_VERSION


def test_settings_corruption_recovery_normalization_and_backups(tmp_path):
    import glob
    import json

    # 1. Invalid JSON syntax
    cfg_bad_json = tmp_path / "s1" / "settings.json"
    cfg_bad_json.parent.mkdir()
    cfg_bad_json.write_text("{invalid json,,,", encoding="utf-8")
    sm1 = SettingsManager(config_path=str(cfg_bad_json))
    corrupts1 = glob.glob(str(cfg_bad_json.parent / "settings.json.corrupt-*"))
    assert len(corrupts1) == 1
    assert open(corrupts1[0], encoding="utf-8").read() == "{invalid json,,,"
    assert sm1.consume_corrupt_notice() == corrupts1[0]
    assert sm1.get_max_connections() == 8
    assert sm1.get_connection_type() == "high"

    # 2. Valid JSON but non-dict root (list)
    cfg_list = tmp_path / "s2" / "settings.json"
    cfg_list.parent.mkdir()
    cfg_list.write_text("[1, 2, 3]", encoding="utf-8")
    sm2 = SettingsManager(config_path=str(cfg_list))
    corrupts2 = glob.glob(str(cfg_list.parent / "settings.json.corrupt-*"))
    assert len(corrupts2) == 1
    assert open(corrupts2[0], encoding="utf-8").read() == "[1, 2, 3]"
    assert sm2.consume_corrupt_notice() == corrupts2[0]
    assert isinstance(sm2.data, dict)

    # 3. Wrong field types & out-of-range values
    cfg_types = tmp_path / "s3" / "settings.json"
    cfg_types.parent.mkdir()
    cfg_types.write_text(
        json.dumps(
            {
                "max_connections": 999,
                "connection_type": "warp_speed",
                "close_to_tray": "yes",
                "confirm_on_delete": 123,
                "opaque_mode": ["bad"],
                "language": 42,
                "category_paths": "not_a_dict",
                "custom_keep": "still_here",
            }
        ),
        encoding="utf-8",
    )
    sm3 = SettingsManager(config_path=str(cfg_types))
    corrupts3 = glob.glob(str(cfg_types.parent / "settings.json.corrupt-*"))
    assert len(corrupts3) == 1
    assert sm3.consume_corrupt_notice() == corrupts3[0]
    assert sm3.get_max_connections() == 8
    assert sm3.get_connection_type() == "high"
    assert sm3.get_close_to_tray() is True
    assert sm3.get_confirm_on_delete() is True
    assert sm3.get_opaque_mode() is False
    assert sm3.get_language() == "id"
    assert sm3.data["category_paths"] == {}
    assert sm3.data["custom_keep"] == "still_here"

    # 4. Out-of-range negative & boolean max_connections
    cfg_neg = tmp_path / "s4" / "settings.json"
    cfg_neg.parent.mkdir()
    cfg_neg.write_text(json.dumps({"max_connections": -5, "connection_type": "MEDIUM"}), encoding="utf-8")
    sm4 = SettingsManager(config_path=str(cfg_neg))
    assert sm4.consume_corrupt_notice() is not None
    assert sm4.get_max_connections() == 8
    assert sm4.get_connection_type() == "medium"

    # 5. In-range non-step max_connections normalizes to 8/16/24/32 and missing keys get defaults without corrupt notice
    cfg_step = tmp_path / "s5" / "settings.json"
    cfg_step.parent.mkdir()
    cfg_step.write_text(json.dumps({"max_connections": 12}), encoding="utf-8")
    sm5 = SettingsManager(config_path=str(cfg_step))
    assert sm5.consume_corrupt_notice() is None
    assert sm5.get_max_connections() == 16
    assert sm5.get_close_to_tray() is True
    assert sm5.get_show_complete_dialog() is True


def test_settings_backup_retention_keeps_five_newest_per_type(tmp_path):
    import glob
    import json
    import time

    cfg_file = tmp_path / "settings.json"
    bak_kept = []
    for i in range(8):
        legacy = {"language": "id", "category_paths": {"General": str(tmp_path / f"g{i}")}}
        cfg_file.write_text(json.dumps(legacy), encoding="utf-8")
        SettingsManager(config_path=str(cfg_file))
        time.sleep(0.005)
        bak_kept = sorted(glob.glob(str(tmp_path / "settings.json.bak-*")), key=lambda p: os.stat(p).st_mtime_ns)

    assert len(bak_kept) == SettingsManager.MAX_BACKUPS_PER_TYPE
    latest_payload = json.loads(open(bak_kept[-1], encoding="utf-8").read())
    assert latest_payload["category_paths"]["General"] == str(tmp_path / "g7")

    corrupt_kept = []
    for i in range(7):
        cfg_file.write_text(f"{{bad-{i}", encoding="utf-8")
        SettingsManager(config_path=str(cfg_file))
        time.sleep(0.005)
        corrupt_kept = sorted(glob.glob(str(tmp_path / "settings.json.corrupt-*")), key=lambda p: os.stat(p).st_mtime_ns)

    assert len(corrupt_kept) == SettingsManager.MAX_BACKUPS_PER_TYPE
    assert open(corrupt_kept[-1], encoding="utf-8").read() == "{bad-6"
    # Migration backups remain untouched at 5 (independent per-type limit)
    assert len(glob.glob(str(tmp_path / "settings.json.bak-*"))) == SettingsManager.MAX_BACKUPS_PER_TYPE


def test_settings_concurrent_writes_preserve_both_keys(tmp_path):
    import json
    import threading

    cfg_file = tmp_path / "settings.json"
    sm = SettingsManager(config_path=str(cfg_file))
    barrier = threading.Barrier(2)
    errors = []

    def writer_lang():
        try:
            barrier.wait(timeout=3.0)
            for idx in range(25):
                sm.set_language("en" if idx % 2 == 0 else "id")
            sm.set_language("en")
        except Exception as exc:
            errors.append(exc)

    def writer_conns():
        try:
            barrier.wait(timeout=3.0)
            for idx in range(25):
                sm.set_max_connections(16 if idx % 2 == 0 else 24)
            sm.set_max_connections(32)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=writer_lang)
    t2 = threading.Thread(target=writer_conns)
    t1.start()
    t2.start()
    t1.join(timeout=10.0)
    t2.join(timeout=10.0)

    assert not errors
    reloaded = SettingsManager(config_path=str(cfg_file))
    raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert raw["language"] == "en"
    assert raw["max_connections"] == 32
    assert reloaded.get_language() == "en"
    assert reloaded.get_max_connections() == 32

