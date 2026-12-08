"""Konfigurasi global, path, dan penyimpanan JSON untuk CxW Launcher."""
import json
import os
import sys
import tempfile
from pathlib import Path

APP_NAME = "CxW Launcher"
APP_SUBTITLE = "CXW LAUNCHER"
APP_VERSION = "2.23.4.1"
LAUNCHER_ID = "CxWLauncher"
USER_AGENT = f"{LAUNCHER_ID}/{APP_VERSION} (python-minecraft-launcher)"

try:
    from cxw_build_config import AZURE_CLIENT_ID as _EMBEDDED_AZURE_CLIENT_ID
except ImportError:
    _EMBEDDED_AZURE_CLIENT_ID = ""

# Client IDs are public identifiers. A developer may embed one during build;
# the environment fallback also supports source runs without a Settings field.
AZURE_CLIENT_ID = (_EMBEDDED_AZURE_CLIENT_ID or os.environ.get("CXW_AZURE_CLIENT_ID", "")).strip()

BASE_DIR = Path.home() / ".mc_py_launcher"
RUNTIME_DIR = BASE_DIR / "runtimes"          # java-{ver}/ (dipakai juga oleh installer Electron)
INSTANCES_DIR = BASE_DIR / "instances"
CACHE_DIR = BASE_DIR / "cache"
CUSTOM_ICONS_DIR = BASE_DIR / "custom_icons"
SETTINGS_FILE = BASE_DIR / "settings.json"
ACCOUNTS_FILE = BASE_DIR / "accounts.json"
INSTANCES_FILE = BASE_DIR / "instances.json"
AUTHLIB_JAR = BASE_DIR / "authlib-injector.jar"

JAVA_VERSIONS = [25, 21, 17, 11, 8]
MOJANG_CONTENT = "https://launchercontent.mojang.com/v2/"
MODRINTH_API = "https://api.modrinth.com/v2"

MOJANG_RED = "#EF323D"
SIDEBAR_BG = "#121212"

LOADERS = ["Vanilla", "Fabric", "Quilt", "Forge", "NeoForge", "OptiFine"]
MOD_LOADERS = {"fabric", "quilt", "forge", "neoforge"}   # loader yang mendukung tab Mods

DEFAULT_SETTINGS = {
    "minecraft_dir": "",           # kosong = default .minecraft milik OS
    "default_ram_mb": 4096,
    "keep_launcher_open": True,
    "auto_download_java": True,
    "last_instance": "",
    "rust_edition_executable": "",
}


def ensure_dirs():
    for d in (BASE_DIR, RUNTIME_DIR, INSTANCES_DIR, CACHE_DIR, CUSTOM_ICONS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def resource_path(rel: str) -> str:
    """Path resource yang aman untuk mode source maupun PyInstaller (--add-data)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def load_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path: Path, data, private: bool = False):
    """Tulis atomik agar file tidak korup jika proses mati di tengah jalan."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    if private and os.name != "nt":
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


class Settings:
    def __init__(self):
        self.data = dict(DEFAULT_SETTINGS)
        saved = load_json(SETTINGS_FILE, {})
        # Drop the former per-user value; Microsoft auth now reads the build ID.
        if saved.pop("azure_client_id", None) is not None:
            try:
                save_json(SETTINGS_FILE, saved)
            except OSError:
                pass
        self.data.update(saved)

    def get(self, key, default=None):
        return self.data.get(key, DEFAULT_SETTINGS.get(key, default))

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        save_json(SETTINGS_FILE, self.data)

    @property
    def minecraft_dir(self) -> str:
        if self.data.get("minecraft_dir"):
            return self.data["minecraft_dir"]
        import minecraft_launcher_lib
        return minecraft_launcher_lib.utils.get_minecraft_directory()


def load_instances() -> list:
    return load_json(INSTANCES_FILE, [])


def save_instances(items: list):
    save_json(INSTANCES_FILE, items)
