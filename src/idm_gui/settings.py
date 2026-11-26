import json
import os
import sys
from typing import Optional

try:
    import winreg
except ImportError:
    winreg = None  # type: ignore

REG_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_RUN_NAME = "Just Press Download"


def set_windows_startup(enabled: bool) -> bool:
    """Registers or unregisters Just Press Download in Windows HKCU Run key."""
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, REG_RUN_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    target_exe = sys.executable
                else:
                    candidates = [
                        os.path.abspath("Just Press Download.exe"),
                        os.path.abspath("JustPressDownload.exe"),
                        os.path.abspath("dist/Just Press Download.exe"),
                        os.path.abspath("dist/JustPressDownload.exe"),
                    ]
                    target_exe = None
                    for c in candidates:
                        if os.path.exists(c):
                            target_exe = c
                            break
                    if not target_exe:
                        target_exe = os.path.abspath("run_gui.bat")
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
    """Manages persistent application settings, such as remembered category download paths."""

    DEFAULT_BROWSER_INTEGRATION = {
        "chrome": True,
        "edge": True,
        "firefox": True,
        "opera": False,
        "brave": True,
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

    def __init__(self, config_path: Optional[str] = None):
        if config_path:
            self.config_path = os.path.abspath(config_path)
        else:
            base_dir = os.path.join(os.path.expanduser("~"), ".idm_clone")
            os.makedirs(base_dir, exist_ok=True)
            self.config_path = os.path.join(base_dir, "settings.json")

        self.data: dict = self._load()

    def get_tasks_filepath(self) -> str:
        base_dir = os.path.dirname(os.path.abspath(self.config_path))
        return os.path.join(base_dir, "tasks.json")

    def _migrate_data(self, raw: Any) -> dict:
        data = dict(raw) if isinstance(raw, dict) else {}
        bi_raw = data.get("browser_integration")
        if isinstance(bi_raw, dict):
            bi = dict(bi_raw)
        else:
            bi = {}
        for key, default_val in self.DEFAULT_BROWSER_INTEGRATION.items():
            if key not in bi or not isinstance(bi[key], bool):
                bi[key] = default_val
        data["browser_integration"] = bi
        return data

    def _load(self) -> dict:
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    return self._migrate_data(json.load(f))
            except Exception:
                return self._migrate_data({})
        return self._migrate_data({})

    def get_browser_integration(self) -> dict[str, bool]:
        """Returns browser integration flags with safe defaults while preserving legacy keys."""
        raw = self.data.get("browser_integration")
        out = dict(self.DEFAULT_BROWSER_INTEGRATION)
        if isinstance(raw, dict):
            for k, v in raw.items():
                if k in out:
                    out[k] = bool(v)
        return out

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.config_path)), exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
        except Exception:
            pass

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

    def get_category_path(self, category: str, default_base: Optional[str] = None) -> str:
        cat_paths = self.data.get("category_paths", {})
        if category in cat_paths:
            return cat_paths[category]
        aliases = self._CATEGORY_CANONICAL_ALIASES.get(str(category or "").strip().lower(), ())
        for alias in aliases:
            if alias in cat_paths:
                return cat_paths[alias]

        base = default_base or os.path.join(os.path.expanduser("~"), "Downloads")
        sub = self.DEFAULT_CATEGORIES.get(category, category)
        default_folder = os.path.join(base, sub)
        return default_folder

    def set_category_path(self, category: str, folder: str) -> None:
        if "category_paths" not in self.data:
            self.data["category_paths"] = {}
        abs_folder = os.path.abspath(folder)
        try:
            os.makedirs(abs_folder, exist_ok=True)
        except Exception:
            pass
        self.data["category_paths"][category] = abs_folder
        self._save()

    def get_max_connections(self) -> int:
        return int(self.data.get("max_connections", 8))

    def set_max_connections(self, count: int) -> None:
        self.data["max_connections"] = int(count)
        self._save()

    def get_close_to_tray(self) -> bool:
        return bool(self.data.get("close_to_tray", True))

    def set_close_to_tray(self, val: bool) -> None:
        self.data["close_to_tray"] = bool(val)
        self._save()

    def get_autorun_startup(self) -> bool:
        return bool(self.data.get("autorun_startup", True))

    def set_autorun_startup(self, val: bool) -> None:
        self.data["autorun_startup"] = bool(val)
        self._save()
        set_windows_startup(bool(val))

    def get_start_minimized(self) -> bool:
        return bool(self.data.get("start_minimized", False))

    def set_start_minimized(self, val: bool) -> None:
        self.data["start_minimized"] = bool(val)
        self._save()

    def get_play_sound_on_complete(self) -> bool:
        return bool(self.data.get("play_sound_on_complete", True))

    def set_play_sound_on_complete(self, val: bool) -> None:
        self.data["play_sound_on_complete"] = bool(val)
        self._save()

    def get_confirm_on_delete(self) -> bool:
        return bool(self.data.get("confirm_on_delete", True))

    def set_confirm_on_delete(self, val: bool) -> None:
        self.data["confirm_on_delete"] = bool(val)
        self._save()

    def get_autoclose_progress(self) -> bool:
        return bool(self.data.get("autoclose_progress", False))

    def set_autoclose_progress(self, val: bool) -> None:
        self.data["autoclose_progress"] = bool(val)
        self._save()

    def get_show_complete_dialog(self) -> bool:
        return bool(self.data.get("show_complete_dialog", True))

    def set_show_complete_dialog(self, val: bool) -> None:
        self.data["show_complete_dialog"] = bool(val)
        self._save()

    def get_reduced_motion(self) -> bool:
        return bool(self.data.get("reduced_motion", False))

    def set_reduced_motion(self, val: bool) -> None:
        self.data["reduced_motion"] = bool(val)
        self._save()

    def get_opaque_mode(self) -> bool:
        return bool(self.data.get("opaque_mode", False))

    def set_opaque_mode(self, val: bool) -> None:
        self.data["opaque_mode"] = bool(val)
        self._save()

    def get_language(self) -> str:
        return str(self.data.get("language", "id"))

    def set_language(self, lang: str) -> None:
        val = "en" if str(lang).lower().startswith("en") else "id"
        self.data["language"] = val
        self._save()


# Global default instance
settings = SettingsManager()
