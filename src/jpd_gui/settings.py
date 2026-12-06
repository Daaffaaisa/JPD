from contextlib import contextmanager
import fnmatch
import glob
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.parse
from typing import Any, Optional

logger = logging.getLogger(__name__)

_CONFIG_LOCKS_GUARD = threading.Lock()
_CONFIG_LOCKS: dict[str, threading.RLock] = {}


def _get_config_lock(config_path: str) -> threading.RLock:
    key = os.path.normcase(os.path.abspath(config_path))
    with _CONFIG_LOCKS_GUARD:
        lock = _CONFIG_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _CONFIG_LOCKS[key] = lock
        return lock

try:
    import winreg
except ImportError:
    winreg = None  # type: ignore

REG_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_RUN_NAME = "Just Press Download"
APP_DATA_FOLDER_NAME = "JustPressDownload"
APP_EXECUTABLE_NAME = "JustPressDownload.exe"
HOST_EXECUTABLE_NAME = "JustPressDownloadHost.exe"
LEGACY_MIGRATION_MARKER = ".migrated_from_legacy.json"


def get_registry_backup_dir() -> str:
    """Single canonical directory for `.reg` backups before deleting/modifying HKCU keys."""
    return os.path.join(get_default_app_data_dir(), "registry_backups")


def resolve_app_executable(base_dir: Optional[str] = None) -> Optional[str]:
    """Resolves the canonical GUI executable (`JustPressDownload.exe`) if built on disk."""
    if getattr(sys, "frozen", False):
        return os.path.abspath(sys.executable)
    root = os.path.abspath(base_dir) if base_dir else os.path.abspath(".")
    for cand in (
        os.path.join(root, APP_EXECUTABLE_NAME),
        os.path.join(root, "dist", "JustPressDownload", APP_EXECUTABLE_NAME),
        os.path.join(root, "dist", APP_EXECUTABLE_NAME),
    ):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return None


def get_legacy_config_dir() -> str:
    """Returns the legacy pre-S3c config directory (`~/.idm_clone`)."""
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".idm_clone"))


def get_default_app_data_dir() -> str:
    """Returns `%LOCALAPPDATA%\\JustPressDownload` on Windows (or XDG equivalent elsewhere)."""
    if sys.platform == "win32":
        local_appdata = os.environ.get("LOCALAPPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Local"
        )
        return os.path.abspath(os.path.join(local_appdata, APP_DATA_FOLDER_NAME))
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.abspath(os.path.join(xdg, APP_DATA_FOLDER_NAME))


def _atomic_write_bytes(dst_path: str, payload: bytes) -> None:
    parent = os.path.dirname(os.path.abspath(dst_path))
    os.makedirs(parent, exist_ok=True)
    tmp_path = f"{dst_path}.mig_{os.getpid()}_{threading.get_ident()}.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(payload)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp_path, dst_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def migrate_legacy_config_dir(legacy_dir: str, new_dir: str) -> dict[str, Any]:
    """One-time atomic migration of `settings.json` and `tasks.json` from `~/.idm_clone` to `%LOCALAPPDATA%\\JustPressDownload`.

    Guarantees:
    - Never overwrites an already-initialized `new_dir` (`settings.json` or `.migrated_from_legacy.json` exists).
    - Copies each file via `.tmp` + `fsync` + `os.replace` so partial/corrupt writes cannot occur.
    - Leaves `legacy_dir` intact on disk so zero data is ever lost even on power interruption.
    """
    abs_legacy = os.path.abspath(legacy_dir)
    abs_new = os.path.abspath(new_dir)
    if os.path.normcase(abs_legacy) == os.path.normcase(abs_new):
        return {"migrated": False, "reason": "same_dir", "files": []}

    marker_path = os.path.join(abs_new, LEGACY_MIGRATION_MARKER)
    new_settings = os.path.join(abs_new, "settings.json")
    new_tasks = os.path.join(abs_new, "tasks.json")
    if os.path.exists(marker_path) or os.path.exists(new_settings) or os.path.exists(new_tasks):
        return {"migrated": False, "reason": "already_initialized", "files": []}

    if not os.path.isdir(abs_legacy):
        return {"migrated": False, "reason": "no_legacy_dir", "files": []}

    migrated_files: list[str] = []
    for fname in ("settings.json", "tasks.json"):
        src_file = os.path.join(abs_legacy, fname)
        if not os.path.isfile(src_file):
            continue
        dst_file = os.path.join(abs_new, fname)
        with open(src_file, "rb") as sfh:
            raw_bytes = sfh.read()
        _atomic_write_bytes(dst_file, raw_bytes)
        migrated_files.append(fname)

    if not migrated_files:
        return {"migrated": False, "reason": "legacy_empty", "files": []}

    marker_payload = json.dumps(
        {
            "migrated_from": abs_legacy,
            "migrated_at_epoch": time.time(),
            "files": migrated_files,
        },
        indent=2,
    ).encode("utf-8")
    _atomic_write_bytes(marker_path, marker_payload)
    logger.info("Migrated legacy config %s -> %s (%s)", abs_legacy, abs_new, migrated_files)
    return {"migrated": True, "reason": "ok", "files": migrated_files}


def set_windows_startup(enabled: bool) -> bool:
    """Registers or unregisters Just Press Download in Windows HKCU Run key."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                target_exe = resolve_app_executable()
                if not target_exe:
                    cmd = f'"{sys.executable}" "{os.path.abspath("main_app.py")}" --autostart'
                else:
                    cmd = f'"{target_exe}" --autostart'
                winreg.SetValueEx(key, APP_RUN_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, APP_RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def get_windows_startup_status() -> bool:
    """Checks if JustPressDownload is registered in Windows startup registry."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_READ
        ) as key:
            try:
                winreg.QueryValueEx(key, APP_RUN_NAME)
                return True
            except FileNotFoundError:
                return False
    except Exception:
        return False


class SettingsManager:
    """Manages persistent application settings, migration, atomic writes, and corruption recovery."""

    SETTINGS_VERSION = 1
    MAX_BACKUPS_PER_TYPE = 5
    VALID_MAX_CONNECTIONS = (8, 16, 24, 32)
    VALID_MAX_SIMULTANEOUS = (1, 2, 3, 4, 5)
    VALID_CONNECTION_TYPES = ("high", "medium", "low")

    DEFAULT_BROWSER_INTEGRATION = {
        "chrome": True,
        "edge": True,
        "firefox": True,
        "opera": False,
        "brave": True,
        "other_chromium": True,
    }

    DEFAULT_CATEGORIES = {
        "Video": "Video",
        "Musik": "Music",
        "Gambar": "Pictures",
        "Program": "Programs",
        "Dokumen": "Documents",
        "Berkas Terkompresi": "Compressed",
        "Umum": "General",
    }

    DEFAULT_FILE_TYPES = (
        "3GP 7Z AAC ACE AIF APK ARJ ASF AVI BIN BMP BZ2 CSV DEB DMG DOC DOCX "
        "EPUB EXE FLAC FLV GIF GZ GZIP ICO IMG ISO JPEG JPG LZH M4A M4V MKV "
        "MOV MP3 MP4 MPA MPE MPEG MPG MSI MSU OGG OGV PDF PKG PLJ PNG PPS PPT "
        "PPTX PSD QT R0* R1* RA RAR RPM SEA SIT SITX SVG TAR TIF TIFF TXT WAV "
        "WEBM WEBP WMA WMV XLS XLSX XZ Z ZIP"
    )
    DEFAULT_EXCEPTIONS = "*.speedtest.net *.fast.com"

    DEFAULT_BOOLS = {
        "autorun_startup": False,
        "close_to_tray": True,
        "start_minimized": False,
        "play_sound_on_complete": True,
        "confirm_on_delete": True,
        "autoclose_progress": False,
        "show_complete_dialog": True,
        "monitor_clipboard": False,
        "reduced_motion": False,
        "opaque_mode": False,
        "write_motw_zone_identifier": True,
    }

    _ALIAS_TO_CANONICAL = {
        "video": "Video",
        "musik": "Musik",
        "music": "Musik",
        "audio": "Musik",
        "gambar": "Gambar",
        "pictures": "Gambar",
        "picture": "Gambar",
        "images": "Gambar",
        "image": "Gambar",
        "foto": "Gambar",
        "photo": "Gambar",
        "program": "Program",
        "programs": "Program",
        "dokumen": "Dokumen",
        "documents": "Dokumen",
        "document": "Dokumen",
        "berkas terkompresi": "Berkas Terkompresi",
        "terkompresi": "Berkas Terkompresi",
        "compressed": "Berkas Terkompresi",
        "archive": "Berkas Terkompresi",
        "zip": "Berkas Terkompresi",
        "umum": "Umum",
        "general": "Umum",
    }

    _CATEGORY_CANONICAL_ALIASES = {
        "video": ("Video",),
        "musik": ("Musik", "Music"),
        "music": ("Musik", "Music"),
        "audio": ("Musik", "Music"),
        "gambar": ("Gambar", "Pictures"),
        "pictures": ("Gambar", "Pictures"),
        "picture": ("Gambar", "Pictures"),
        "images": ("Gambar", "Pictures"),
        "image": ("Gambar", "Pictures"),
        "foto": ("Gambar", "Pictures"),
        "photo": ("Gambar", "Pictures"),
        "program": ("Program", "Programs"),
        "programs": ("Program", "Programs"),
        "dokumen": ("Dokumen", "Documents"),
        "documents": ("Dokumen", "Documents"),
        "document": ("Dokumen", "Documents"),
        "berkas terkompresi": ("Berkas Terkompresi", "Compressed", "Terkompresi"),
        "terkompresi": ("Berkas Terkompresi", "Compressed", "Terkompresi"),
        "compressed": ("Berkas Terkompresi", "Compressed", "Terkompresi"),
        "archive": ("Berkas Terkompresi", "Compressed", "Terkompresi"),
        "zip": ("Berkas Terkompresi", "Compressed", "Terkompresi"),
        "umum": ("Umum", "General"),
        "general": ("Umum", "General"),
    }

    def __init__(self, config_path: Optional[str] = None, *, legacy_dir: Optional[str] = None):
        self.legacy_dir_migration_info: Optional[dict[str, Any]] = None
        if config_path:
            self.config_path = os.path.abspath(config_path)
            if legacy_dir is not None:
                base_dir = os.path.dirname(self.config_path)
                self.legacy_dir_migration_info = migrate_legacy_config_dir(legacy_dir, base_dir)
        else:
            in_isolated_test = (
                legacy_dir is None
                and (
                    "pytest" in sys.modules
                    or bool(os.environ.get("PYTEST_CURRENT_TEST"))
                    or os.environ.get("JPD_ISOLATED_BOOT") == "1"
                )
            )
            if in_isolated_test:
                base_dir = os.path.join(
                    tempfile.gettempdir(), f"jpd_isolated_boot_{os.getpid()}"
                )
                os.makedirs(base_dir, exist_ok=True)
            else:
                base_dir = get_default_app_data_dir()
                self.legacy_dir_migration_info = migrate_legacy_config_dir(
                    legacy_dir or get_legacy_config_dir(), base_dir
                )
                os.makedirs(base_dir, exist_ok=True)
            self.config_path = os.path.join(base_dir, "settings.json")

        self._lock = threading.RLock()
        self.last_corrupt_backup: Optional[str] = None
        self.last_migration_backup: Optional[str] = None
        self._pending_corrupt_notice: Optional[str] = None
        self.data: dict = self._load()

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    @contextmanager
    def locked(self):
        """Serializes read-modify-write sequences across UI and IPC threads."""
        with self._lock:
            yield self.data

    def update_fields(self, **kwargs: Any) -> None:
        """Atomically updates one or more top-level settings fields and persists."""
        with self._lock:
            self.data.update(kwargs)
            self._save()

    def get_tasks_filepath(self) -> str:
        base_dir = os.path.dirname(os.path.abspath(self.config_path))
        return os.path.join(base_dir, "tasks.json")

    def consume_corrupt_notice(self) -> Optional[str]:
        """Returns and clears any pending corrupt-settings backup path for UI notice."""
        with self._lock:
            val = self._pending_corrupt_notice
            self._pending_corrupt_notice = None
            return val

    @classmethod
    def default_temp_dir(cls) -> str:
        return os.path.join(os.path.expanduser("~"), "AppData", "Local", "Temp")

    @classmethod
    def _default_data(cls) -> dict:
        d: dict[str, Any] = {
            "settings_version": cls.SETTINGS_VERSION,
            "language": "id",
            "category_paths": {},
            "max_connections": 8,
            "max_simultaneous_downloads": 3,
            "connection_type": "high",
            "browser_integration": dict(cls.DEFAULT_BROWSER_INTEGRATION),
            "file_types": cls.DEFAULT_FILE_TYPES,
            "exceptions": cls.DEFAULT_EXCEPTIONS,
            "temp_dir": cls.default_temp_dir(),
        }
        d.update(cls.DEFAULT_BOOLS)
        return d

    @classmethod
    def normalize_category_key(cls, category: str) -> str:
        raw = str(category or "").strip()
        return cls._ALIAS_TO_CANONICAL.get(raw.lower(), raw)

    @classmethod
    def normalize_max_simultaneous_downloads(cls, raw_val: Any, default: int = 3) -> tuple[int, bool]:
        """Normalizes max_simultaneous_downloads into (1..5, had_corrupt)."""
        if isinstance(raw_val, bool):
            return default, True
        try:
            n = int(raw_val)
        except Exception:
            return default, True
        if n < 1:
            return 1, True
        if n > 5:
            return 5, True
        return n, False

    @classmethod
    def normalize_max_connections(cls, raw_val: Any, default: int = 8) -> tuple[int, bool]:
        """Normalizes max_connections into (8/16/24/32, had_corrupt)."""
        if isinstance(raw_val, bool):
            return default, True
        try:
            n = int(raw_val)
        except Exception:
            return default, True
        if n < 1 or n > 32:
            return default, True
        for opt in cls.VALID_MAX_CONNECTIONS:
            if n <= opt:
                return opt, False
        return 32, False

    @classmethod
    def normalize_connection_type(cls, raw_val: Any, default: str = "high") -> tuple[str, bool]:
        if isinstance(raw_val, str):
            norm = raw_val.strip().lower()
            if norm in cls.VALID_CONNECTION_TYPES:
                return norm, False
        return default, True

    @staticmethod
    def _backup_sort_key(path: str) -> tuple[int, str, int]:
        try:
            mtime_ns = os.stat(path).st_mtime_ns
        except Exception:
            mtime_ns = 0
        bname = os.path.basename(path)
        m = re.search(r"-(\d{8}-\d{6})(?:-(\d+))?$", bname)
        if m:
            return (mtime_ns, m.group(1), int(m.group(2) or 0))
        return (mtime_ns, bname, 0)

    def _prune_old_backups(self, abs_cfg: str, suffix: str, keep: Optional[int] = None) -> None:
        limit = self.MAX_BACKUPS_PER_TYPE if keep is None else max(1, int(keep))
        pattern = f"{glob.escape(abs_cfg)}.{suffix}-*"
        matches = [p for p in glob.glob(pattern) if os.path.isfile(p)]
        if len(matches) <= limit:
            return
        matches.sort(key=self._backup_sort_key, reverse=True)
        for stale in matches[limit:]:
            try:
                os.remove(stale)
            except Exception as exc:
                logger.warning("Failed to prune stale %s backup %s: %s", suffix, stale, exc)

    def _backup_config_file(self, suffix: str) -> Optional[str]:
        """Creates a non-destructive timestamped copy of config_path and keeps the 5 newest per type."""
        abs_cfg = os.path.abspath(self.config_path)
        if not os.path.exists(abs_cfg):
            return None
        with _get_config_lock(abs_cfg):
            ts = time.strftime("%Y%m%d-%H%M%S")
            candidate = f"{abs_cfg}.{suffix}-{ts}"
            idx = 1
            while os.path.exists(candidate):
                candidate = f"{abs_cfg}.{suffix}-{ts}-{idx}"
                idx += 1
            try:
                shutil.copy2(abs_cfg, candidate)
                try:
                    os.utime(candidate, None)
                except Exception:
                    pass
                self._prune_old_backups(abs_cfg, suffix)
                return candidate
            except Exception as exc:
                logger.warning("Failed to create %s backup of %s: %s", suffix, abs_cfg, exc)
                return None

    @classmethod
    def _default_category_norms(cls, canon_key: str) -> set[str]:
        base = os.path.join(os.path.expanduser("~"), "Downloads")
        sub_en = cls.DEFAULT_CATEGORIES.get(canon_key, canon_key)
        candidates = {sub_en, canon_key}
        return {os.path.normcase(os.path.abspath(os.path.join(base, sub))) for sub in candidates}

    @classmethod
    def _pick_preferred_alias_entry(
        cls, canon_key: str, entries: list[tuple[str, str]], active_lang: str
    ) -> tuple[str, str]:
        defaults = cls._default_category_norms(canon_key)
        non_default = [
            (k, p)
            for k, p in entries
            if os.path.normcase(os.path.abspath(p)) not in defaults
        ]
        pool = non_default if non_default else entries

        def _score(item: tuple[str, str]) -> tuple[int, float, int]:
            orig_k, p = item
            exists_rank = 1 if os.path.isdir(p) else 0
            try:
                mtime = os.path.getmtime(p) if os.path.exists(p) else 0.0
            except Exception:
                mtime = 0.0
            lang_rank = 1 if (
                (active_lang == "id" and orig_k == canon_key)
                or (active_lang == "en" and orig_k != canon_key)
                or (orig_k == canon_key)
            ) else 0
            return (exists_rank, mtime, lang_rank)

        best = max(pool, key=_score)
        return best

    def _normalize_and_validate(self, raw: dict) -> tuple[dict, bool, bool]:
        """Normalizes raw settings dict, preserving unknown keys.

        Returns (clean_data, had_corrupt, needs_migration).
        """
        defaults = self._default_data()
        data = dict(raw)
        had_corrupt = False
        needs_migration = False

        raw_ver = data.get("settings_version")
        if not isinstance(raw_ver, int) or isinstance(raw_ver, bool) or raw_ver < self.SETTINGS_VERSION:
            needs_migration = True
        data["settings_version"] = self.SETTINGS_VERSION

        # Language
        if "language" not in data:
            data["language"] = defaults["language"]
        elif not isinstance(data["language"], str) or not data["language"].strip():
            had_corrupt = True
            data["language"] = defaults["language"]
        else:
            l_low = data["language"].strip().lower()
            if l_low.startswith("en"):
                data["language"] = "en"
            elif l_low.startswith("id"):
                data["language"] = "id"
            else:
                had_corrupt = True
                data["language"] = defaults["language"]

        active_lang = data["language"]

        # Browser integration (preserve any unknown nested keys)
        bi_raw = data.get("browser_integration")
        if "browser_integration" in data and not isinstance(bi_raw, dict):
            had_corrupt = True
            bi: dict[str, Any] = {}
        elif isinstance(bi_raw, dict):
            bi = dict(bi_raw)
        else:
            bi = {}
        for key, default_val in self.DEFAULT_BROWSER_INTEGRATION.items():
            if key in bi and not isinstance(bi[key], bool):
                had_corrupt = True
                bi[key] = default_val
            elif key not in bi:
                bi[key] = default_val
        data["browser_integration"] = bi

        # Booleans
        for bkey, default_b in self.DEFAULT_BOOLS.items():
            if bkey not in data:
                data[bkey] = default_b
            elif not isinstance(data[bkey], bool):
                had_corrupt = True
                data[bkey] = default_b

        # Max connections
        if "max_connections" not in data:
            data["max_connections"] = 8
        else:
            orig_mc = data["max_connections"]
            mc, mc_corrupt = self.normalize_max_connections(orig_mc, default=8)
            if mc_corrupt:
                had_corrupt = True
            elif mc != orig_mc:
                needs_migration = True
            data["max_connections"] = mc

        # Max simultaneous downloads (1..5, default 3)
        if "max_simultaneous_downloads" not in data:
            data["max_simultaneous_downloads"] = 3
        else:
            orig_ms = data["max_simultaneous_downloads"]
            ms, ms_corrupt = self.normalize_max_simultaneous_downloads(orig_ms, default=3)
            if ms_corrupt:
                had_corrupt = True
            elif ms != orig_ms or not isinstance(orig_ms, int):
                needs_migration = True
            data["max_simultaneous_downloads"] = ms

        # Connection type
        if "connection_type" not in data:
            data["connection_type"] = "high"
        else:
            ct, ct_corrupt = self.normalize_connection_type(data["connection_type"], default="high")
            if ct_corrupt:
                had_corrupt = True
            elif ct != data["connection_type"]:
                needs_migration = True
            data["connection_type"] = ct

        # Strings
        for skey in ("file_types", "exceptions", "temp_dir"):
            if skey not in data:
                data[skey] = defaults[skey]
            elif not isinstance(data[skey], str):
                had_corrupt = True
                data[skey] = defaults[skey]

        # Category paths: normalize aliases to canonical keys, preserve unknown custom keys
        raw_cats = data.get("category_paths")
        if "category_paths" not in data:
            data["category_paths"] = {}
        elif not isinstance(raw_cats, dict):
            had_corrupt = True
            data["category_paths"] = {}
        else:
            grouped: dict[str, list[tuple[str, str]]] = {}
            preserved_unknown: dict[str, str] = {}
            for raw_k, raw_v in raw_cats.items():
                if not isinstance(raw_k, str) or not isinstance(raw_v, str) or not raw_v.strip():
                    had_corrupt = True
                    continue
                canon = self.normalize_category_key(raw_k)
                if canon in self.DEFAULT_CATEGORIES:
                    if raw_k != canon:
                        needs_migration = True
                    grouped.setdefault(canon, []).append((raw_k, raw_v.strip()))
                else:
                    preserved_unknown[raw_k] = raw_v.strip()

            merged_cats: dict[str, str] = dict(preserved_unknown)
            for canon, entries in grouped.items():
                if len(entries) == 1:
                    merged_cats[canon] = entries[0][1]
                else:
                    needs_migration = True
                    unique_vals = {
                        os.path.normcase(os.path.abspath(p)) for _k, p in entries
                    }
                    chosen_k, chosen_p = self._pick_preferred_alias_entry(canon, entries, active_lang)
                    if len(unique_vals) > 1:
                        logger.warning(
                            "Migrated duplicate category_paths for %r: entries=%r -> kept (%r=%r)",
                            canon,
                            entries,
                            chosen_k,
                            chosen_p,
                        )
                    merged_cats[canon] = chosen_p
            data["category_paths"] = merged_cats

        return data, had_corrupt, needs_migration

    def _migrate_data(self, raw: Any) -> dict:
        if not isinstance(raw, dict):
            return self._default_data()
        clean, _, _ = self._normalize_and_validate(raw)
        return clean

    def _load(self) -> dict:
        with self._lock, _get_config_lock(self.config_path):
            if os.path.exists(self.config_path):
                try:
                    with open(self.config_path, "r", encoding="utf-8") as f:
                        raw_obj = json.load(f)
                except Exception as exc:
                    logger.warning("Corrupt settings JSON at %s: %s", self.config_path, exc)
                    bak = self._backup_config_file("corrupt")
                    self.last_corrupt_backup = bak
                    self._pending_corrupt_notice = bak
                    clean = self._default_data()
                    self._save_dict(clean)
                    return clean

                if not isinstance(raw_obj, dict):
                    logger.warning("Settings JSON root is not an object at %s (%s)", self.config_path, type(raw_obj).__name__)
                    bak = self._backup_config_file("corrupt")
                    self.last_corrupt_backup = bak
                    self._pending_corrupt_notice = bak
                    clean = self._default_data()
                    self._save_dict(clean)
                    return clean

                clean, had_corrupt, needs_migration = self._normalize_and_validate(raw_obj)
                if had_corrupt:
                    bak = self._backup_config_file("corrupt")
                    self.last_corrupt_backup = bak
                    self._pending_corrupt_notice = bak
                    self._save_dict(clean)
                elif needs_migration:
                    if raw_obj.get("settings_version") != self.SETTINGS_VERSION:
                        mig_bak = self._backup_config_file("bak")
                        self.last_migration_backup = mig_bak
                    self._save_dict(clean)
                return clean
            return self._default_data()

    def get_browser_integration(self) -> dict[str, bool]:
        """Returns browser integration flags with safe defaults while preserving legacy keys."""
        with self._lock:
            raw = self.data.get("browser_integration")
            out = dict(self.DEFAULT_BROWSER_INTEGRATION)
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k in out and isinstance(v, bool):
                        out[k] = v
            return out

    def _save_dict(self, payload: dict) -> None:
        abs_cfg = os.path.abspath(self.config_path)
        parent_dir = os.path.dirname(abs_cfg)
        with _get_config_lock(abs_cfg):
            snapshot = json.loads(json.dumps(payload))
            tmp_path = f"{abs_cfg}.tmp.{os.getpid()}.{threading.get_ident()}"
            try:
                os.makedirs(parent_dir, exist_ok=True)
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(snapshot, f, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                os.replace(tmp_path, abs_cfg)
            except Exception:
                try:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                except Exception:
                    pass

    def _save(self) -> None:
        with self._lock:
            self._save_dict(self.data)

    def get_category_path(self, category: str, default_base: Optional[str] = None) -> str:
        with self._lock:
            cat_paths = self.data.get("category_paths", {})
            if not isinstance(cat_paths, dict):
                cat_paths = {}
            canon = self.normalize_category_key(category)
            if canon in cat_paths and isinstance(cat_paths[canon], str):
                return cat_paths[canon]
            if category in cat_paths and isinstance(cat_paths[category], str):
                return cat_paths[category]
            aliases = self._CATEGORY_CANONICAL_ALIASES.get(str(category or "").strip().lower(), ())
            for alias in aliases:
                if alias in cat_paths and isinstance(cat_paths[alias], str):
                    return cat_paths[alias]

            base = default_base or os.path.join(os.path.expanduser("~"), "Downloads")
            sub = self.DEFAULT_CATEGORIES.get(canon, self.DEFAULT_CATEGORIES["Umum"])
            return os.path.join(base, sub)

    def set_category_path(self, category: str, folder: str) -> None:
        with self._lock:
            if "category_paths" not in self.data or not isinstance(self.data["category_paths"], dict):
                self.data["category_paths"] = {}
            canon = self.normalize_category_key(category)
            abs_folder = os.path.abspath(folder)
            try:
                os.makedirs(abs_folder, exist_ok=True)
            except Exception:
                pass
            # Remove any stale EN/ID alias keys for this category when saving canonical key
            for k in list(self.data["category_paths"].keys()):
                if k != canon and self.normalize_category_key(k) == canon and canon in self.DEFAULT_CATEGORIES:
                    del self.data["category_paths"][k]
            self.data["category_paths"][canon] = abs_folder
            self._save()

    def _get_bool(self, key: str, default: bool) -> bool:
        with self._lock:
            val = self.data.get(key, default)
            return val if isinstance(val, bool) else default

    def get_write_motw(self) -> bool:
        """Returns whether Mark of the Web (`Zone.Identifier` ADS) is enabled (default True)."""
        return self._get_bool("write_motw_zone_identifier", True)

    def set_write_motw(self, enabled: bool) -> None:
        with self._lock:
            self.data["write_motw_zone_identifier"] = bool(enabled)
            self._save()

    def get_max_connections(self) -> int:
        with self._lock:
            val, _ = self.normalize_max_connections(self.data.get("max_connections", 8), default=8)
            return val

    def set_max_connections(self, count: int) -> None:
        with self._lock:
            norm, _ = self.normalize_max_connections(count, default=8)
            self.data["max_connections"] = norm
            self._save()

    def get_max_simultaneous_downloads(self) -> int:
        with self._lock:
            val, _ = self.normalize_max_simultaneous_downloads(
                self.data.get("max_simultaneous_downloads", 3), default=3
            )
            return val

    def set_max_simultaneous_downloads(self, count: int) -> None:
        with self._lock:
            norm, _ = self.normalize_max_simultaneous_downloads(count, default=3)
            self.data["max_simultaneous_downloads"] = norm
            self._save()

    def get_connection_type(self) -> str:
        with self._lock:
            ct, _ = self.normalize_connection_type(self.data.get("connection_type", "high"), default="high")
            return ct

    def set_connection_type(self, conn_type: str) -> None:
        with self._lock:
            ct, _ = self.normalize_connection_type(conn_type, default="high")
            self.data["connection_type"] = ct
            self._save()

    def get_close_to_tray(self) -> bool:
        return self._get_bool("close_to_tray", True)

    def set_close_to_tray(self, val: bool) -> None:
        with self._lock:
            self.data["close_to_tray"] = bool(val)
            self._save()

    def get_autorun_startup(self) -> bool:
        return self._get_bool("autorun_startup", False)

    def set_autorun_startup(self, val: bool) -> None:
        with self._lock:
            self.data["autorun_startup"] = bool(val)
            self._save()
        set_windows_startup(bool(val))

    def get_start_minimized(self) -> bool:
        return self._get_bool("start_minimized", False)

    def set_start_minimized(self, val: bool) -> None:
        with self._lock:
            self.data["start_minimized"] = bool(val)
            self._save()

    def get_play_sound_on_complete(self) -> bool:
        return self._get_bool("play_sound_on_complete", True)

    def set_play_sound_on_complete(self, val: bool) -> None:
        with self._lock:
            self.data["play_sound_on_complete"] = bool(val)
            self._save()

    def get_confirm_on_delete(self) -> bool:
        return self._get_bool("confirm_on_delete", True)

    def set_confirm_on_delete(self, val: bool) -> None:
        with self._lock:
            self.data["confirm_on_delete"] = bool(val)
            self._save()

    def get_autoclose_progress(self) -> bool:
        return self._get_bool("autoclose_progress", False)

    def set_autoclose_progress(self, val: bool) -> None:
        with self._lock:
            self.data["autoclose_progress"] = bool(val)
            self._save()

    def get_show_complete_dialog(self) -> bool:
        return self._get_bool("show_complete_dialog", True)

    def set_show_complete_dialog(self, val: bool) -> None:
        with self._lock:
            self.data["show_complete_dialog"] = bool(val)
            self._save()

    def get_reduced_motion(self) -> bool:
        return self._get_bool("reduced_motion", False)

    def set_reduced_motion(self, val: bool) -> None:
        with self._lock:
            self.data["reduced_motion"] = bool(val)
            self._save()

    def get_opaque_mode(self) -> bool:
        return self._get_bool("opaque_mode", False)

    def set_opaque_mode(self, val: bool) -> None:
        with self._lock:
            self.data["opaque_mode"] = bool(val)
            self._save()

    def get_monitor_clipboard(self) -> bool:
        return self._get_bool("monitor_clipboard", False)

    def set_monitor_clipboard(self, val: bool) -> None:
        with self._lock:
            self.data["monitor_clipboard"] = bool(val)
            self._save()

    def get_file_types(self) -> str:
        with self._lock:
            raw = self.data.get("file_types", self.DEFAULT_FILE_TYPES)
            return str(raw) if isinstance(raw, str) else self.DEFAULT_FILE_TYPES

    def set_file_types(self, val: str) -> None:
        with self._lock:
            self.data["file_types"] = str(val or "").strip()
            self._save()

    def get_file_types_patterns(self) -> list[str]:
        raw = self.get_file_types()
        patterns: list[str] = []
        for tok in re.split(r"[\s,;]+", raw):
            t = tok.strip().lower()
            if not t:
                continue
            if t.startswith("*."):
                t = t[2:]
            elif t.startswith("."):
                t = t[1:]
            if t:
                patterns.append(t)
        return patterns

    def matches_file_type(self, url_or_filename: str, filename: str = "") -> bool:
        """Returns True if `filename` or the URL path's extension matches any `file_types` fnmatch pattern."""
        patterns = self.get_file_types_patterns()
        if not patterns:
            return False

        candidates: list[str] = []
        if filename and str(filename).strip():
            candidates.append(os.path.basename(str(filename).strip()))
        raw_url = str(url_or_filename or "").strip()
        if raw_url:
            try:
                parsed = urllib.parse.urlparse(raw_url)
                if parsed.scheme in ("http", "https", "ftp"):
                    seg = urllib.parse.unquote(parsed.path or "").rstrip("/").split("/")[-1]
                    if seg:
                        candidates.append(seg)
                else:
                    candidates.append(os.path.basename(raw_url))
            except Exception:
                candidates.append(os.path.basename(raw_url))

        for name in candidates:
            if "." not in name:
                continue
            ext = name.rsplit(".", 1)[-1].strip().lower()
            if not ext:
                continue
            for pat in patterns:
                if fnmatch.fnmatchcase(ext, pat):
                    return True
        return False

    def get_exceptions(self) -> str:
        with self._lock:
            raw = self.data.get("exceptions", self.DEFAULT_EXCEPTIONS)
            return str(raw) if isinstance(raw, str) else self.DEFAULT_EXCEPTIONS

    def set_exceptions(self, val: str) -> None:
        with self._lock:
            self.data["exceptions"] = str(val or "").strip()
            self._save()

    def get_exceptions_patterns(self) -> list[str]:
        raw = self.get_exceptions()
        return [tok.strip().lower() for tok in re.split(r"[\s,;]+", raw) if tok.strip()]

    def is_url_excluded(self, url: str, referer: str = "") -> bool:
        """Returns True if `url` or `referer` matches any `exceptions` wildcard pattern."""
        patterns = self.get_exceptions_patterns()
        if not patterns:
            return False

        for raw in (url, referer):
            cand = str(raw or "").strip()
            if not cand:
                continue
            try:
                parsed = urllib.parse.urlparse(cand)
            except Exception:
                continue
            host = (parsed.hostname or "").strip().lower()
            if not host:
                continue
            path = (parsed.path or "").lower()
            host_path = f"{host}{path}"
            full_raw = cand.lower()
            full_no_query = f"{(parsed.scheme or 'http').lower()}://{host_path}"

            for pat in patterns:
                if "://" in pat:
                    if fnmatch.fnmatchcase(full_raw, pat) or fnmatch.fnmatchcase(full_no_query, pat):
                        return True
                elif "/" in pat:
                    if fnmatch.fnmatchcase(host_path, pat):
                        return True
                    if pat.startswith("*.") and fnmatch.fnmatchcase(host_path, pat[2:]):
                        return True
                else:
                    if fnmatch.fnmatchcase(host, pat):
                        return True
                    if pat.startswith("*."):
                        apex = pat[2:]
                        if apex and fnmatch.fnmatchcase(host, apex):
                            return True
                    elif not any(ch in pat for ch in ("*", "?", "[")):
                        if host == pat or host.endswith("." + pat):
                            return True
        return False

    def get_temp_dir(self) -> str:
        with self._lock:
            raw = self.data.get("temp_dir")
            if isinstance(raw, str) and raw.strip():
                return os.path.abspath(raw.strip())
            return os.path.abspath(self.default_temp_dir())

    def set_temp_dir(self, folder: str) -> None:
        with self._lock:
            cleaned = str(folder or "").strip()
            self.data["temp_dir"] = os.path.abspath(cleaned) if cleaned else os.path.abspath(self.default_temp_dir())
            self._save()

    def get_language(self) -> str:
        with self._lock:
            val = self.data.get("language", "id")
            if isinstance(val, str) and val.strip().lower().startswith("en"):
                return "en"
            return "id"

    def set_language(self, lang: str) -> None:
        with self._lock:
            val = "en" if str(lang).lower().startswith("en") else "id"
            self.data["language"] = val
            self._save()


# Global default instance
settings = SettingsManager()
