"""Konfigurasi global, path, dan penyimpanan JSON untuk CxW Launcher."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

APP_NAME = "CxW Launcher"
APP_SUBTITLE = "by CoCo X Who"
APP_VERSION = "2.23.12.8"

# CxW Rust System is CoCo X Who?'s native Rust voxel game system: one
# native program, no JVM, no Java runtime, and no external game download.
# It lives in its own repository (github.com/cocoxwho-thedev/CxW-Rust-System),
# is referenced here as the rust-edition/ submodule, and is bundled natively
# beside the CxW Launcher executable in every desktop package.
# (The legacy rust_edition_executable setting and the .minecraft-rust-edition
# save folder are still honoured so existing settings and worlds keep working.)
JAVA_RUST_REWRITE_NAME = "CxW Rust System"
JAVA_RUST_REWRITE_SHORT = "Rust System"
LAUNCHER_ID = "CxWLauncher"
USER_AGENT = f"{LAUNCHER_ID}/{APP_VERSION} (python-minecraft-launcher)"

try:
    from cxw_build_config import AZURE_CLIENT_ID as _EMBEDDED_AZURE_CLIENT_ID
except ImportError:
    _EMBEDDED_AZURE_CLIENT_ID = ""

# Client IDs are public identifiers. A developer may embed one during build;
# the environment fallback also supports source runs without a Settings field.
AZURE_CLIENT_ID = (_EMBEDDED_AZURE_CLIENT_ID or os.environ.get("CXW_AZURE_CLIENT_ID", "")).strip()

DATA_DIRECTORY_NAME = "com.cocoxwho.cxwlauncher"


def _app_data_dir() -> Path:
    """Return the per-user data directory used by this OS."""
    if sys.platform == "win32":
        roaming = os.environ.get("APPDATA")
        if roaming:
            return Path(roaming) / DATA_DIRECTORY_NAME
        return Path.home() / "AppData" / "Roaming" / DATA_DIRECTORY_NAME
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / DATA_DIRECTORY_NAME
    if sys.platform.startswith("linux"):
        return Path.home() / DATA_DIRECTORY_NAME
    return Path.home() / DATA_DIRECTORY_NAME


BASE_DIR = _app_data_dir()
LEGACY_BASE_DIR = Path.home() / ".mc_py_launcher"
RUNTIME_DIR = BASE_DIR / "runtimes"          # java-{ver}/ (dipakai juga oleh installer Electron)
INSTANCES_DIR = BASE_DIR / "instances"
CACHE_DIR = BASE_DIR / "cache"
CUSTOM_ICONS_DIR = BASE_DIR / "custom_icons"
SETTINGS_FILE = BASE_DIR / "settings.json"
ACCOUNTS_FILE = BASE_DIR / "accounts.json"
INSTANCES_FILE = BASE_DIR / "instances.json"
AUTHLIB_JAR = BASE_DIR / "authlib-injector.jar"

# Java majors CxW can auto-download (Eclipse Temurin JRE from Adoptium) and
# match to a Minecraft version's requirement: 8/11 for old releases and
# loaders, 16 for 1.17, 17 for 1.18-1.20.4, 21 for 1.20.5+, 25 for the
# 26.x numbering, 26 reserved for metadata that asks for it.
JAVA_VERSIONS = [26, 25, 21, 17, 16, 11, 8]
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
    "java_setup_done": False,
    "show_snapshot_versions": False,
    "show_beta_versions": False,
    "show_alpha_versions": False,
    "last_instance": "",
    "cxw_rust_system_executable": "",
    "rust_edition_executable": "",   # legacy alias of cxw_rust_system_executable
}


def ensure_dirs():
    migration_messages = _migrate_legacy_data()
    for d in (BASE_DIR, RUNTIME_DIR, INSTANCES_DIR, CACHE_DIR, CUSTOM_ICONS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    if migration_messages:
        try:
            log_dir = BASE_DIR / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / "data-migration.log").open("a", encoding="utf-8") as stream:
                stream.write("\n".join(migration_messages) + "\n")
        except OSError:
            pass


def _copy_missing_files(source: Path, destination: Path, messages: list):
    """Copy only absent legacy files; never replace data already in the new folder."""
    destination.mkdir(parents=True, exist_ok=True)
    for child in source.iterdir():
        target = destination / child.name
        try:
            if child.is_symlink():
                messages.append(f"Skipped symbolic link: {child}")
            elif child.is_dir():
                if target.exists() and not target.is_dir():
                    messages.append(f"Kept destination file; skipped legacy directory: {target}")
                else:
                    _copy_missing_files(child, target, messages)
            elif child.is_file() and not target.exists():
                shutil.copy2(child, target)
            elif child.exists() and target.exists() and not target.is_file():
                messages.append(f"Kept destination entry; skipped legacy file: {target}")
        except OSError as exc:
            messages.append(f"Could not migrate {child}: {exc}")


def _migrate_legacy_data() -> list:
    """Move old launcher data when possible, otherwise safely merge missing files."""
    if LEGACY_BASE_DIR == BASE_DIR or not LEGACY_BASE_DIR.is_dir() or LEGACY_BASE_DIR.is_symlink():
        return []
    if not BASE_DIR.exists():
        try:
            BASE_DIR.parent.mkdir(parents=True, exist_ok=True)
            LEGACY_BASE_DIR.rename(BASE_DIR)
            return [f"Moved launcher data from {LEGACY_BASE_DIR} to {BASE_DIR}."]
        except OSError:
            # Cross-volume moves and locked files fall back to a non-overwriting merge.
            pass
    messages = [f"Merged missing files from {LEGACY_BASE_DIR} into {BASE_DIR}; the old folder was kept."]
    try:
        _copy_missing_files(LEGACY_BASE_DIR, BASE_DIR, messages)
    except OSError as exc:
        messages.append(f"Could not finish data migration: {exc}")
    return messages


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
