"""Inti launcher: instalasi versi/loader, runtime Java, perintah peluncuran, konten Mojang."""
import hashlib
import json
import plistlib
from datetime import datetime, timezone
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import requests

import config

HEADERS = {"User-Agent": config.USER_AGENT}
CREATE_NO_WINDOW = 0x08000000


# ------------------------------------------------------------ subprocess patch (Windows)
def patch_subprocess():
    """Sembunyikan jendela CMD pada semua subprocess (instalasi & peluncuran) di Windows.
    Lewatkan coko_show=True ke subprocess.run/Popen untuk program GUI (mis. installer OptiFine)."""
    if os.name != "nt" or getattr(subprocess.Popen, "_coco_patched", False):
        return
    original = subprocess.Popen.__init__

    def patched(self, *args, **kwargs):
        if not kwargs.pop("coco_show", False):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | CREATE_NO_WINDOW
            si = kwargs.get("startupinfo") or subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
            kwargs["startupinfo"] = si
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = patched
    subprocess.Popen._coco_patched = True


def ensure_launcher_profiles(mc_dir: str):
    """Installer Forge/OptiFine gagal dengan 'File not found: launcher_profiles.json' bila file ini tidak ada."""
    d = Path(mc_dir)
    d.mkdir(parents=True, exist_ok=True)
    f = d / "launcher_profiles.json"
    if not f.exists():
        config.save_json(f, {"profiles": {}, "settings": {}, "version": 3})


# ------------------------------------------------------------ konten Mojang
def fetch_json(url: str, timeout: int = 20):
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    return r.json()


def mojang_url(path: str) -> str:
    return urljoin("https://launchercontent.mojang.com/", path) if path.startswith("/") \
        else urljoin(config.MOJANG_CONTENT, path)


def fetch_mojang_content(name: str):
    return fetch_json(config.MOJANG_CONTENT + name)


def fetch_bytes(url: str, timeout: int = 20) -> bytes:
    cache = config.CACHE_DIR / (re.sub(r"[^A-Za-z0-9]", "_", url)[-120:])
    if cache.exists():
        return cache.read_bytes()
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    try:
        config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(r.content)
    except OSError:
        pass
    return r.content


def fetch_version_list() -> list:
    import minecraft_launcher_lib as mll
    return mll.utils.get_version_list()


# ------------------------------------------------------------ Java runtime
def _exe_names():
    return ("java.exe",) if os.name == "nt" else ("java",)


def find_java_executable(root: Path):
    for sub in ("bin", "Contents/Home/bin"):
        for name in _exe_names():
            p = Path(root) / sub / name
            if p.exists():
                return str(p)
    for p in Path(root).rglob(_exe_names()[0]):
        if p.parent.name == "bin":
            return str(p)
    return None


def installed_runtimes() -> dict:
    out = {}
    versions = set(config.JAVA_VERSIONS)
    for d in config.RUNTIME_DIR.glob("java-*"):
        match = re.fullmatch(r"java-(\d+)", d.name)
        if match:
            versions.add(int(match.group(1)))
    for version in versions:
        d = config.RUNTIME_DIR / f"java-{version}"
        if d.exists():
            exe = find_java_executable(d)
            if exe:
                out[version] = exe
    return out


def java_executable_major(executable: str) -> int:
    """Read the major version from a JVM executable instead of trusting its folder or PATH."""
    if not executable or not Path(executable).is_file():
        raise RuntimeError(f"Executable Java tidak ditemukan: {executable or '(kosong)'}")
    try:
        result = subprocess.run([executable, "-version"], capture_output=True, text=True,
                                timeout=15, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Tidak dapat memeriksa Java di {executable}: {exc}") from exc
    output = (result.stderr or "") + "\n" + (result.stdout or "")
    match = re.search(r'(?i)version\s+"(1\.)?(\d+)(?:[._+\-\"]|$)', output)
    if result.returncode != 0 or not match:
        raise RuntimeError(f"Tidak dapat membaca versi Java dari {executable}: {output.strip() or 'tanpa keluaran'}")
    return int(match.group(2))


def adoptium_url(major: int, arch: str = "", kind: str = "jre") -> str:
    os_name = {"Windows": "windows", "Darwin": "mac", "Linux": "linux"}.get(platform.system(), "linux")
    if not arch:
        machine = platform.machine().lower().replace(" ", "")
        arch = "aarch64" if machine in ("arm64", "aarch64") else "x64"
    return (f"https://api.adoptium.net/v3/binary/latest/{major}/ga/{os_name}/{arch}"
            f"/{kind}/hotspot/normal/eclipse")


class JavaDownloadCancelled(RuntimeError):
    """Pengguna membatalkan unduhan Java; file .part dipertahankan untuk resume."""


def _adoptium_asset(major: int, arch: str, kind: str):
    """(url, sha256) dari Adoptium assets API untuk satu kandidat, fallback (binary/latest, None)."""
    os_name = {"Windows": "windows", "Darwin": "mac", "Linux": "linux"}.get(platform.system(), "linux")
    api = (f"https://api.adoptium.net/v3/assets/feature_releases/{major}/ga"
           f"?os={os_name}&arch={arch}&image_type={kind}&heap_size=normal&project=jdk")
    try:
        releases = requests.get(api, headers=HEADERS, timeout=30).json()
    except (requests.RequestException, ValueError):
        return adoptium_url(major, arch, kind), None
    for release in releases if isinstance(releases, list) else []:
        binary = release.get("binary") or {}
        if (binary.get("os"), binary.get("architecture"), binary.get("image_type")) == (os_name, arch, kind):
            link, checksum = binary.get("link"), binary.get("checksum")
            if link:
                return link, (checksum.lower() if checksum else None)
    return adoptium_url(major, arch, kind), None


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fetch_runtime_archive(major: int, arch: str, kind: str, progress=None, cancel=None) -> Path:
    """Unduh arsip Temurin dengan resume (HTTP Range) + verifikasi SHA-256 bila tersedia.

    Hasilnya file .part persisten di runtimes/.download/ yang dipertahankan
    bila gagal/dibatalkan supaya percobaan berikut melanjutkan unduhan.
    """
    url, checksum = _adoptium_asset(major, arch, kind)
    part_dir = config.RUNTIME_DIR / ".download"
    part_dir.mkdir(parents=True, exist_ok=True)
    part = part_dir / f"java-{major}-{arch}-{kind}.bin.part"
    label = f"Mengunduh Java {major}" + (" (JDK)" if kind == "jdk" else "")
    last_error = None
    for _attempt in range(3):
        if cancel is not None and cancel.is_set():
            raise JavaDownloadCancelled("Unduhan Java dibatalkan.")
        resume_from = part.stat().st_size if part.exists() else 0
        headers = dict(HEADERS)
        if resume_from:
            headers["Range"] = f"bytes={resume_from}-"
        try:
            with requests.get(url, stream=True, headers=headers, timeout=60) as r:
                if resume_from and r.status_code == 206:
                    mode, done = "ab", resume_from
                    length = int(r.headers.get("Content-Length", 0) or 0)
                    total = resume_from + length if length else 0
                elif r.status_code == 200:
                    mode, done = "wb", 0
                    total = int(r.headers.get("Content-Length", 0) or 0)
                elif resume_from and r.status_code == 416:
                    total = resume_from
                    mode, done = None, resume_from   # server: sudah lengkap
                else:
                    r.raise_for_status()
                    mode, done, total = "wb", 0, 0
                if mode:
                    with open(part, mode) as f:
                        for chunk in r.iter_content(1 << 16):
                            if cancel is not None and cancel.is_set():
                                raise JavaDownloadCancelled("Unduhan Java dibatalkan.")
                            f.write(chunk)
                            done += len(chunk)
                            if progress:
                                progress(done, total, label)
        except JavaDownloadCancelled:
            raise
        except requests.RequestException as exc:
            last_error = exc       # putus di tengah: .part tetap ada, coba resume
            continue
        if checksum:
            actual = _sha256_of(part) if part.exists() else ""
            if actual.lower() != checksum.lower():
                part.unlink(missing_ok=True)
                last_error = RuntimeError(
                    f"Checksum Java {major} tidak cocok (diharapkan {checksum[:12]}…, diterima {actual[:12]}…); diunduh ulang.")
                continue
        return part
    raise last_error or RuntimeError(f"Gagal mengunduh Java {major}.")


def download_java(major: int, progress=None, cancel=None) -> str:
    """Unduh + ekstrak Eclipse Temurin ke runtimes/java-{major}. progress(done, total, text).

    Candidate chain per major: native-arch JRE, native-arch JDK, x64 JRE,
    x64 JDK. The JDK leg matters: Temurin publishes no JRE build for some
    majors (Java 16 is JDK-only, so its JRE URL returns 404 and Minecraft
    1.17 could never auto-install). A JDK archive works for launching the
    game exactly like a JRE. The x64 leg covers ARM64 hosts with no native
    build for a major (the x64 build runs under emulation/Rosetta).
    Downloads resume via HTTP Range and are SHA-256-verified when Adoptium
    publishes a checksum; cancel (threading.Event) aborts between chunks."""
    machine = platform.machine().lower().replace(" ", "")
    arches = ["aarch64", "x64"] if machine in ("arm64", "aarch64") else ["x64"]
    candidates = [(arch, kind) for arch in arches for kind in ("jre", "jdk")]
    last_error = None
    for arch, kind in candidates:
        try:
            return _download_java_arch(major, arch, kind, progress, cancel)
        except JavaDownloadCancelled:
            raise
        except requests.HTTPError as exc:
            last_error = exc
            status = exc.response.status_code if exc.response is not None else None
            if status == 404 and (arch, kind) != candidates[-1]:
                continue
            raise
        except RuntimeError as exc:    # mis. checksum mismatch pada kandidat ini
            last_error = exc
            if (arch, kind) != candidates[-1]:
                continue
            raise
    raise last_error  # pragma: no cover - candidates is never empty


def _download_java_arch(major: int, arch: str, kind: str = "jre", progress=None, cancel=None) -> str:
    dest = config.RUNTIME_DIR / f"java-{major}"
    tmp = config.RUNTIME_DIR / f".tmp-{major}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    archive = _fetch_runtime_archive(major, arch, kind, progress, cancel)
    success = False
    try:
        if progress:
            progress(1, 1, f"Mengekstrak Java {major}")
        out = tmp / "extract"
        out.mkdir()
        with open(archive, "rb") as f:
            magic = f.read(2)
        if magic == b"PK":
            with zipfile.ZipFile(archive) as z:
                z.extractall(out)
        else:
            with tarfile.open(archive) as t:
                try:
                    t.extractall(out, filter="data")
                except TypeError:   # Python < 3.12
                    t.extractall(out)
        children = list(out.iterdir())
        root = children[0] if len(children) == 1 and children[0].is_dir() else out
        shutil.rmtree(dest, ignore_errors=True)
        shutil.move(str(root), str(dest))
        success = True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if success:
            try:
                archive.unlink(missing_ok=True)
            except OSError:
                pass
    exe = find_java_executable(dest)
    if not exe:
        raise RuntimeError(f"Java {major} terunduh tetapi java executable tidak ditemukan.")
    if os.name != "nt":
        os.chmod(exe, 0o755)
    return exe


def heuristic_java_major(mc_version: str) -> int:
    """Fallback when Mojang metadata has no javaMajorVersion.

    1.16 and older -> 8, 1.17 -> 16, 1.18-1.20.4 -> 17, 1.20.5+ -> 21,
    26.x numbering -> 25. Java 11 and 26 are also supported download
    targets (via version metadata or the Settings prefetch button) even
    though no vanilla version currently maps to them here."""
    m = re.match(r"^1\.(\d+)(?:\.(\d+))?", mc_version)
    if m:
        minor, patch = int(m.group(1)), int(m.group(2) or 0)
        if minor <= 16:
            return 8
        if minor == 17:
            return 16
        if minor < 20 or (minor == 20 and patch < 5):
            return 17
        return 21
    m = re.match(r"^(\d{2})w(\d{2})", mc_version)       # snapshot lama: 24w14a
    if m:
        yy, ww = int(m.group(1)), int(m.group(2))
        if yy < 21 or (yy == 21 and ww < 19):
            return 8
        if yy == 21 and ww < 37:
            return 16
        if yy < 24 or (yy == 24 and ww < 14):
            return 17
        return 25 if yy >= 26 else 21
    m = re.match(r"^(\d+)\.", mc_version)               # penomoran baru: 26.1
    if m and int(m.group(1)) >= 26:
        return 25
    return 21


def required_java_major(version_id: str, mc_dir: str, mc_version: str) -> int:
    import minecraft_launcher_lib as mll
    # Ask Mojang's version metadata for the selected base game first. Mod-loader
    # profile IDs are not always present in the launcher manifest's runtime table.
    for version in (mc_version, version_id):
        try:
            info = mll.runtime.get_version_runtime_information(version, mc_dir)
            if info and info.get("javaMajorVersion"):
                return int(info["javaMajorVersion"])
        except (mll.exceptions.VersionNotFound, requests.RequestException, OSError, ValueError, KeyError):
            continue
    return heuristic_java_major(mc_version)


def _system_java_candidates() -> list:
    """Existing system JVM launchers, best first (mll's pick, PATH, JAVA_HOME)."""
    candidates = []
    try:
        import minecraft_launcher_lib as mll
        candidates.append(mll.utils.get_java_executable().replace("javaw.exe", "java.exe"))
    except Exception:  # noqa: BLE001 - fall back to PATH/JAVA_HOME below
        pass
    which = shutil.which("java")
    if which:
        candidates.append(which)
    java_home = os.environ.get("JAVA_HOME", "").strip()
    if java_home:
        candidates.append(str(Path(java_home) / "bin" / ("java.exe" if os.name == "nt" else "java")))
    seen, unique = set(), []
    for cand in candidates:
        if cand and cand not in seen:
            seen.add(cand)
            unique.append(cand)
    return unique


def resolve_java(required: int, auto_download: bool = True, progress=None, cancel=None) -> str:
    """Return a java executable whose major exactly matches `required`.

    Order: an already-installed runtime in runtimes/java-{major} (verified
    by actually running it), then — when auto-download is enabled — a fresh
    Adoptium download into that folder (wrong-major or broken folders are
    replaced automatically), then a system JVM with the exact major.
    """
    target = int(required)
    if target < 8 or target > 99:
        raise RuntimeError(f"Metadata Minecraft meminta versi Java yang tidak valid: {target}.")
    download_error = None

    have = installed_runtimes()
    if target in have:
        try:
            actual = java_executable_major(have[target])
        except RuntimeError:
            actual = None  # broken/unreadable executable inside the folder
        if actual == target:
            return have[target]
        if auto_download:
            if progress:
                detail = f"berisi Java {actual}" if actual is not None else "tidak dapat dijalankan"
                progress(0, 0, f"Runtime Java {target} {detail}; mengunduh ulang yang sesuai…")
            shutil.rmtree(config.RUNTIME_DIR / f"java-{target}", ignore_errors=True)
        # With auto-download off, fall through to the exact system-JVM check
        # instead of failing outright on the stale folder.

    if auto_download:
        try:
            executable = download_java(target, progress, cancel)
            actual = java_executable_major(executable)
            if actual != target:
                shutil.rmtree(config.RUNTIME_DIR / f"java-{target}", ignore_errors=True)
                raise RuntimeError(f"Java yang diunduh adalah versi {actual}, padahal Minecraft memerlukan Java {target}.")
            return executable
        except JavaDownloadCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - reported below if system Java also misses
            download_error = exc
            if progress:
                progress(0, 0, f"Unduh Java {target} gagal: {exc}")

    # Last resort: a system JVM with the exact major Mojang's metadata asks for.
    system_actual = None
    for candidate in _system_java_candidates():
        if not Path(candidate).is_file():
            continue
        try:
            actual = java_executable_major(candidate)
        except RuntimeError:
            continue
        if actual == target:
            return candidate
        system_actual = actual

    reasons = [f"Minecraft memerlukan Java {target}."]
    if download_error is not None:
        reasons.append(f"Unduh otomatis gagal: {download_error}")
    elif not auto_download:
        reasons.append("Unduh Java Otomatis nonaktif.")
    if system_actual is not None:
        reasons.append(f"Java sistem yang ditemukan adalah Java {system_actual}.")
    reasons.append("Aktifkan Unduh Java Otomatis di Settings, unduh semua runtime di sana, atau pasang Java yang sesuai.")
    raise RuntimeError(" ".join(reasons))


# ------------------------------------------------------------ Minecraft: Rust Edition (Horizon)
# Windows AppUserModelID of the launcher itself (set at startup in main.py);
# the Rust game window gets the same ID so Windows groups it under the
# CxW Launcher taskbar button instead of a separate "horizon-client" button.
WINDOWS_LAUNCHER_AUMID = "CoCoXWho.CxWLauncher"
HORIZON_REPO = "horizon-rust/horizon"
HORIZON_DIR = config.BASE_DIR / "minecraft-rust-edition"
HORIZON_GAME_VERSION = "26.3"
HORIZON_JAVA_MAJOR = 25


def horizon_asset_name() -> str:
    """Official Horizon game archive name for this OS/arch (direct release asset, not the launcher)."""
    machine = platform.machine().lower().replace(" ", "")
    system = platform.system().lower()
    if system == "windows":
        # No ARM64 asset is published; the x64 build runs under Windows ARM64 emulation.
        return "horizon-windows-x64.zip"
    if system == "darwin" and machine in ("arm64", "aarch64"):
        return "horizon-macos-arm64.zip"
    if system == "linux" and machine in ("x86_64", "amd64"):
        return "horizon-linux-x86_64.tar.gz"
    return ""


def _horizon_client_name() -> str:
    return "horizon-client.exe" if os.name == "nt" else "horizon-client"


def horizon_root() -> Path:
    return HORIZON_DIR


def _find_horizon_binary(name: str) -> Path:
    """Find a binary in the extracted archive (flat folder or macOS .app bundle)."""
    if not HORIZON_DIR.is_dir():
        return None
    for pattern in (f"*/{name}", f"*/Contents/MacOS/{name}"):
        for candidate in sorted(HORIZON_DIR.glob(pattern)):
            if candidate.is_file():
                return candidate
    for candidate in sorted(HORIZON_DIR.rglob(name), key=lambda p: len(p.parts)):
        if candidate.is_file():
            return candidate
    return None


def horizon_executable() -> Path:
    """Installed Rust Edition client binary, preferring our CxW-branded copy."""
    branded_name = "CxW-Rust-System.exe" if os.name == "nt" else "CxW-Rust-System"
    branded = _find_horizon_binary(branded_name)
    if branded is not None:
        # A branded copy may predate the per-OS branding (Linux .desktop
        # entry / macOS .app bundle) and the watermark patch; make sure
        # both are applied too.
        try:
            _patch_rust_watermark_once(branded)
            _install_platform_rust_branding(branded)
        except OSError:
            pass
        return branded
    candidate = _find_horizon_binary(_horizon_client_name())
    if candidate is not None:
        try:
            return _make_rust_system_copy(candidate)
        except OSError:
            return candidate
    return None


def _install_platform_rust_branding(branded_client: Path) -> None:
    """Install the OS-native 'CxW Rust System' identity for the running game.

    Windows uses the branded .exe copy + window title/icon (brand_rust_window);
    Linux gets a .desktop entry so the dock/taskbar shows our name and icon;
    macOS gets a CxW Rust System.app bundle so the Dock shows our name/icon.
    All branded icons sit on the launcher background color (#121212)."""
    if sys.platform.startswith("linux"):
        install_linux_desktop_entry(branded_client)
    elif sys.platform == "darwin":
        install_macos_rust_app(branded_client)


def _make_rust_system_copy(client: Path) -> Path:
    """Copy the client to CxW-Rust-System[.exe] so Task Manager/taskbar show our name."""
    branded_name = "CxW-Rust-System.exe" if os.name == "nt" else "CxW-Rust-System"
    branded = client.parent / branded_name
    if client.name == branded_name:
        return client
    if not branded.is_file() or branded.stat().st_mtime < client.stat().st_mtime:
        shutil.copy2(client, branded)
    if os.name != "nt":
        try:
            os.chmod(branded, 0o755)
        except OSError:
            pass
    try:
        _patch_rust_watermark_once(branded)
        _install_platform_rust_branding(branded)
    except OSError:
        pass
    return branded


RUST_WATERMARK_ANCHOR = b"Horizon \xc0\x07 (Rust)"


def patch_rust_watermark(client: Path) -> None:
    """Rebrand the in-game watermark of our branded copy to CxW.

    The title-screen overlay text ("Horizon 26.3 (Rust)", bottom-left) is
    built from two static string chunks stored in .rdata: b'Horizon ' and
    b' (Rust)' (separated by two table bytes), with the game version
    inserted between them. We apply a same-length replacement in our own
    CxW-Rust-System copy only: b'Horizon ' -> b'CxW Rust' and
    b' (Rust)' -> spaces, so the overlay reads "CxW Rust26.3". The anchor
    must occur exactly once; otherwise (other builds/layouts) this is a
    no-op and the watermark is left untouched. Verified live."""
    try:
        data = client.read_bytes()
    except OSError:
        return
    idx = data.find(RUST_WATERMARK_ANCHOR)
    if idx < 0 or data.find(RUST_WATERMARK_ANCHOR, idx + 1) >= 0:
        return
    patched = bytearray(data)
    patched[idx:idx + 8] = b"CxW Rust"
    patched[idx + 10:idx + 17] = b"       "
    try:
        client.write_bytes(bytes(patched))
    except OSError:
        pass


def _patch_rust_watermark_once(branded: Path) -> None:
    """Apply patch_rust_watermark once per branded-copy version (marker file
    keyed by size+mtime, so status refreshes don't rescan the ~70MB binary)."""
    try:
        stat = branded.stat()
    except OSError:
        return
    marker = HORIZON_DIR / "cxw-watermark-patch.json"
    try:
        info = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    if info.get("size") == stat.st_size and info.get("mtime") == stat.st_mtime:
        return
    patch_rust_watermark(branded)
    try:
        stat = branded.stat()
        config.save_json(marker, {"size": stat.st_size, "mtime": stat.st_mtime})
    except OSError:
        pass


def _write_linux_desktop_entry(applications_dir: Path, executable: Path, icon_path: Path) -> Path:
    """Write the CxW-Rust-System .desktop entry (dock/taskbar name + icon on Linux)."""
    applications_dir.mkdir(parents=True, exist_ok=True)
    entry = applications_dir / "CxW-Rust-System.desktop"
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=CxW Rust System\n"
        "Comment=Minecraft: Rust Edition — Minecraft 26.3 rewritten in Rust, no JVM\n"
        f"Exec=\"{executable}\" %U\n"
        f"Icon={icon_path}\n"
        "Terminal=false\n"
        "Categories=Game;\n"
        "StartupWMClass=CxW-Rust-System\n",
        encoding="utf-8")
    return entry


def install_linux_desktop_entry(branded_client: Path) -> None:
    """Install ~/.local/share/applications/CxW-Rust-System.desktop (Linux only)."""
    if not sys.platform.startswith("linux"):
        return
    icon_dest = HORIZON_DIR / "cxw-rust-system.png"
    if not icon_dest.is_file():
        source_icon = Path(config.resource_path(os.path.join("assets", "cxw_rust_system.png")))
        if source_icon.is_file():
            HORIZON_DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_icon, icon_dest)
    _write_linux_desktop_entry(Path.home() / ".local" / "share" / "applications",
                                branded_client, icon_dest)


MACOS_RUST_APP_NAME = "CxW Rust System.app"


def _macos_rust_app_path(branded_client: Path) -> Path:
    """Where the branded macOS bundle lives (sibling of the source .app if any)."""
    for parent in branded_client.parents:
        if parent.suffix == ".app":
            return parent.parent / MACOS_RUST_APP_NAME
    return HORIZON_DIR / MACOS_RUST_APP_NAME


def install_macos_rust_app(branded_client: Path) -> Path:
    """Create/refresh 'CxW Rust System.app' so the macOS Dock shows CxW branding.

    The bundle contains a copy of the branded client as its executable, our
    icon (on the launcher background #121212) in Resources, and an Info.plist
    naming the app 'CxW Rust System'. Returns the .app path."""
    app = _macos_rust_app_path(branded_client)
    macos_dir = app / "Contents" / "MacOS"
    bundle_exe = macos_dir / "CxW-Rust-System"
    if bundle_exe.is_file() and bundle_exe.stat().st_mtime >= branded_client.stat().st_mtime:
        return app
    macos_dir.mkdir(parents=True, exist_ok=True)
    resources_dir = app / "Contents" / "Resources"
    resources_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(branded_client, bundle_exe)
    try:
        os.chmod(bundle_exe, 0o755)
    except OSError:
        pass
    icon_source = Path(config.resource_path(os.path.join("assets", "cxw_rust_system.icns")))
    if icon_source.is_file():
        shutil.copy2(icon_source, resources_dir / "cxw_rust_system.icns")
    info = {
        "CFBundleName": "CxW Rust System",
        "CFBundleDisplayName": "CxW Rust System",
        "CFBundleExecutable": "CxW-Rust-System",
        "CFBundleIdentifier": "com.cocoxwho.cxw-rust-system",
        "CFBundleIconFile": "cxw_rust_system",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
    }
    with (app / "Contents" / "Info.plist").open("wb") as f:
        plistlib.dump(info, f)
    # arm64 requires a signature; ad-hoc sign our copy best-effort.
    codesign = shutil.which("codesign")
    if codesign:
        try:
            subprocess.run([codesign, "--force", "--sign", "-", str(bundle_exe)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        os.utime(app, None)  # nudge LaunchServices to re-read the bundle
    except OSError:
        pass
    return app


def macos_rust_app() -> Path:
    """Existing branded macOS bundle, if installed."""
    if not HORIZON_DIR.is_dir():
        return None
    for candidate in sorted(HORIZON_DIR.glob(f"*/{MACOS_RUST_APP_NAME}")):
        if candidate.is_dir():
            return candidate
    for candidate in sorted(HORIZON_DIR.rglob(MACOS_RUST_APP_NAME)):
        if candidate.is_dir():
            return candidate
    return None


def rust_launch_command(executable: Path, args: list):
    """(command, cwd) to launch the Rust Edition client with client args.

    On macOS the branded .app bundle is launched through LaunchServices
    (`open -W`) so the Dock shows 'CxW Rust System' with the CxW icon;
    -W keeps this process attached so the launcher can monitor it.
    Everywhere else the branded binary is launched directly."""
    cwd = executable.parent
    if sys.platform == "darwin":
        app = macos_rust_app()
        if app is not None:
            return ["open", "-W", "-a", str(app), "--args", *args], cwd
    return [str(executable), *args], cwd


def _current_process_aumid():
    """This (launcher) process's explicit Windows AppUserModelID, or None."""
    try:
        import ctypes
        from ctypes import wintypes
        shell32 = ctypes.windll.shell32
        shell32.GetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.POINTER(wintypes.LPWSTR)]
        shell32.GetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
        ptr = wintypes.LPWSTR()
        if shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(ptr)) != 0 or not ptr:
            return None
        value = ptr.value
        try:
            ctypes.windll.ole32.CoTaskMemFree(ptr)
        except Exception:
            pass
        return value
    except Exception:
        return None


def _set_window_app_user_model_id(hwnd, aumid: str) -> None:
    """Set PKEY_AppUserModel_ID on another process's window via its property
    store, so the Windows taskbar groups it with windows sharing that ID
    (here: the CxW Launcher button, not a separate horizon-client button)."""
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class _PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", ctypes.c_ubyte * 16), ("pid", wintypes.DWORD)]

        class _PROPVARIANT(ctypes.Structure):
            _fields_ = [("vt", wintypes.USHORT), ("wReserved1", wintypes.USHORT),
                        ("wReserved2", wintypes.USHORT), ("wReserved3", wintypes.USHORT),
                        ("pszVal", wintypes.LPWSTR)]

        iid = ctypes.create_string_buffer(
            uuid.UUID("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99").bytes_le, 16)  # IID_IPropertyStore
        store_ptr = ctypes.c_void_p()
        if ctypes.windll.shell32.SHGetPropertyStoreForWindow(
                hwnd, iid, ctypes.byref(store_ptr)) != 0 or not store_ptr:
            return
        vtable = ctypes.cast(store_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        set_value = ctypes.cast(vtable[6], ctypes.CFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT)))
        commit = ctypes.cast(vtable[7], ctypes.CFUNCTYPE(ctypes.c_long, ctypes.c_void_p))
        release = ctypes.cast(vtable[2], ctypes.CFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p))
        key = _PROPERTYKEY()
        ctypes.memmove(ctypes.addressof(key),
                       uuid.UUID("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3").bytes_le, 16)  # PKEY_AppUserModel_ID fmtid
        key.pid = 5
        text = ctypes.create_unicode_buffer(aumid)
        variant = _PROPVARIANT()
        variant.vt = 31  # VT_LPWSTR
        variant.pszVal = ctypes.cast(text, wintypes.LPWSTR)
        set_value(store_ptr, ctypes.byref(key), ctypes.byref(variant))
        commit(store_ptr)
        release(store_ptr)
    except Exception:
        pass


def brand_rust_window(pid: int) -> bool:
    """Brand the running Rust Edition window per OS. Returns True once branded.

    Windows: retitle the window to 'CxW Rust System', send WM_SETICON with
    the branded CxW icon (launcher background #121212), and set the window's
    AppUserModelID to the launcher's own ID so the taskbar groups the game
    under the CxW Launcher button.
    Linux: best-effort title via xdotool (the dock name/icon come from the
    .desktop entry + StartupWMClass). macOS: branding comes from the
    CxW Rust System.app bundle the game was launched through."""
    if not pid:
        return False
    if sys.platform == "darwin":
        return macos_rust_app() is not None
    if sys.platform.startswith("linux"):
        return _brand_rust_window_linux(pid)
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def enum_proc(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        window_pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value == pid:
            found.append(hwnd)
        return True

    user32.EnumWindows(enum_proc, 0)
    if not found:
        return False
    hwnd = found[0]
    user32.SetWindowTextW(hwnd, "CxW Rust System")
    icon_path = config.resource_path(os.path.join("assets", "cxw_rust_system.ico"))
    if not os.path.isfile(icon_path):
        icon_path = config.resource_path(os.path.join("assets", "app_icon.ico"))
    if os.path.isfile(icon_path):
        for icon_small, size in ((0, 16), (1, 32)):  # ICON_SMALL, ICON_BIG
            icon = user32.LoadImageW(None, icon_path, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if icon:
                user32.SendMessageW(hwnd, 0x0080, icon_small, icon)  # WM_SETICON
    _set_window_app_user_model_id(hwnd, _current_process_aumid() or WINDOWS_LAUNCHER_AUMID)
    return True


def _brand_rust_window_linux(pid: int) -> bool:
    """Linux (X11): set the game window title to 'CxW Rust System' via xdotool.

    The dock/taskbar grouping and icon come from the CxW-Rust-System.desktop
    entry (StartupWMClass), installed by install_linux_desktop_entry. Best
    effort: without xdotool this is a no-op."""
    xdotool = shutil.which("xdotool")
    if not xdotool:
        return False
    try:
        search = subprocess.run([xdotool, "search", "--pid", str(pid)],
                                capture_output=True, text=True, timeout=10)
        window_ids = [line.strip() for line in search.stdout.splitlines() if line.strip()]
        if not window_ids:
            return False
        subprocess.run([xdotool, "windowset", "--name", "CxW Rust System", window_ids[0]],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def horizon_prepare_executable() -> Path:
    name = "horizon-prepare.exe" if os.name == "nt" else "horizon-prepare"
    return _find_horizon_binary(name)


ELYHORIZON_REPO = "kkerneldev/Elyhorizon"


def elyhorizon_asset_suffix() -> str:
    """Archive suffix in Elyhorizon releases (the Ely.by-enabled Horizon distribution)."""
    machine = platform.machine().lower().replace(" ", "")
    system = platform.system().lower()
    if system == "windows":
        return "-windows-x64.zip"
    if system == "darwin":
        return "-macos-arm64.zip" if machine in ("arm64", "aarch64") else "-macos-x64.zip"
    if system == "linux" and machine in ("x86_64", "amd64"):
        return "-linux-x86_64.tar.gz"
    return ""


def horizon_launcher_executable() -> Path:
    """Elyhorizon launcher binary from the extracted archive (prepare/account CLI tooling)."""
    name = "horizon-launcher.exe" if os.name == "nt" else "horizon-launcher"
    return _find_horizon_binary(name)


def _horizon_resource_bases() -> list:
    """Folders that may contain prepared resources (ours + the launcher's data dir)."""
    bases = []
    if HORIZON_DIR.is_dir():
        bases.extend(sorted(HORIZON_DIR.glob("*/.local/horizon-client")))
    appdata = os.environ.get("APPDATA", "")
    candidates = []
    if sys.platform == "win32" and appdata:
        candidates.append(Path(appdata) / "horizon-launcher" / "versions")
        candidates.append(Path(appdata) / "elyhorizon" / "versions")
    elif sys.platform == "darwin":
        candidates.append(Path.home() / "Library" / "Application Support" / "horizon-launcher" / "versions")
        candidates.append(Path.home() / "Library" / "Application Support" / "elyhorizon" / "versions")
    elif sys.platform.startswith("linux"):
        candidates.append(Path.home() / ".local" / "share" / "horizon-launcher" / "versions")
        candidates.append(Path.home() / ".local" / "share" / "elyhorizon" / "versions")
    for versions_dir in candidates:
        if versions_dir.is_dir():
            bases.extend(sorted(versions_dir.glob("*/.local/horizon-client")))
    return bases


def horizon_resources() -> Path:
    """Prepared resources dir (<root>/.local/horizon-client/<version>) or None."""
    for base in _horizon_resource_bases():
        if base.is_dir():
            children = [p for p in sorted(base.iterdir()) if p.is_dir()]
            if children:
                return children[0]
    return None


def horizon_info() -> dict:
    path = HORIZON_DIR / "horizon-info.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def horizon_status() -> dict:
    exe = horizon_executable()
    info = horizon_info()
    return {"installed": exe is not None, "prepared": horizon_resources() is not None,
            "executable": exe, "version": info.get("tag", ""),
            "source": info.get("source", ""), "asset": info.get("asset", horizon_asset_name())}


def _horizon_latest_release(repo: str = HORIZON_REPO) -> dict:
    r = requests.get(f"https://api.github.com/repos/{repo}/releases/latest",
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def _horizon_sha256_for(asset_name: str, release: dict) -> str:
    sums = next((a for a in release.get("assets", []) if a.get("name") == "SHA256SUMS"), None)
    if not sums:
        return ""
    try:
        r = requests.get(sums["browser_download_url"], headers=HEADERS, timeout=30)
        r.raise_for_status()
        for line in r.text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].strip("*") == asset_name:
                return parts[0].lower()
    except requests.RequestException:
        pass
    return ""


def download_horizon(progress=None, cancel=None) -> dict:
    """Download + extract the Horizon game archive (Elyhorizon build preferred).

    Elyhorizon (kkerneldev/Elyhorizon) is the Ely.by-enabled Horizon
    distribution; its patched horizon-client accepts Ely.by sessions handed
    over via --session-file. Falls back to the upstream Horizon archive when
    no Elyhorizon asset matches this platform. Verifies SHA-256 against the
    release SHA256SUMS. Returns the horizon-info dict (tag/asset/sha256/source)."""
    suffix = elyhorizon_asset_suffix()
    release = None
    asset = None
    source = ""
    if suffix:
        try:
            candidate = _horizon_latest_release(ELYHORIZON_REPO)
            found = next((a for a in candidate.get("assets", [])
                          if a.get("name", "").endswith(suffix) and "setup" not in a.get("name", "")), None)
            if found:
                release, asset, source = candidate, found, "elyhorizon"
        except Exception:  # noqa: BLE001 - fall back to the upstream Horizon archive below
            release = None
    if release is None:
        asset_name = horizon_asset_name()
        if not asset_name:
            raise RuntimeError(
                "Build Minecraft: Rust Edition belum tersedia untuk platform ini. "
                "Lihat halaman rilis di GitHub.")
        release = _horizon_latest_release(HORIZON_REPO)
        source = "horizon"
        asset = next((a for a in release.get("assets", []) if a.get("name") == asset_name), None)
        if not asset:
            raise RuntimeError("Aset unduhan tidak ditemukan di rilis terbaru.")
    asset_name = asset["name"]
    HORIZON_DIR.mkdir(parents=True, exist_ok=True)
    archive = HORIZON_DIR / ".download" / asset_name
    archive.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total_expected = int(asset.get("size") or 0)
    with requests.get(asset["browser_download_url"], stream=True, headers=HEADERS, timeout=60) as r:
        r.raise_for_status()
        done = 0
        with open(archive, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                if cancel is not None and cancel.is_set():
                    raise JavaDownloadCancelled("Unduhan Minecraft: Rust Edition dibatalkan.")
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total_expected, "Mengunduh Minecraft: Rust Edition…")
    actual = digest.hexdigest()
    expected = _horizon_sha256_for(asset_name, release)
    if expected and actual.lower() != expected.lower():
        archive.unlink(missing_ok=True)
        raise RuntimeError("Checksum SHA-256 arsip unduhan tidak cocok dengan SHA256SUMS resmi.")
    if progress:
        progress(1, 1, "Mengekstrak Minecraft: Rust Edition…")
    dest_root = HORIZON_DIR.resolve()
    if asset_name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for member in z.infolist():
                target = (dest_root / member.filename).resolve()
                if dest_root not in target.parents and target != dest_root:
                    raise RuntimeError("Entry arsip tidak aman.")
            z.extractall(dest_root)
    else:
        with tarfile.open(archive) as t:
            try:
                t.extractall(dest_root, filter="data")
            except TypeError:
                t.extractall(dest_root)
    if os.name != "nt":
        for name in ("horizon-client", "horizon-prepare", "horizon-ctl", "horizon-launcher"):
            for candidate in HORIZON_DIR.rglob(name):
                try:
                    os.chmod(candidate, 0o755)
                except OSError:
                    pass
    client = horizon_executable()
    if client is not None:
        _make_rust_system_copy(client)
    info = {"tag": release.get("tag_name", ""), "asset": asset_name, "source": source,
            "sha256": actual, "downloadedAt": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        config.save_json(HORIZON_DIR / "horizon-info.json", info)
    except OSError:
        pass
    return info


def _horizon_server_jar(mc_dir: Path, progress=None, cancel=None) -> Path:
    """Ensure Minecraft 26.3 (own copy) + its server.jar exist under mc_dir."""
    import minecraft_launcher_lib as mll
    version_dir = Path(mc_dir) / "versions" / HORIZON_GAME_VERSION
    version_json = version_dir / f"{HORIZON_GAME_VERSION}.json"
    if not version_json.is_file():
        if progress:
            progress(0, 0, f"Menyiapkan Minecraft {HORIZON_GAME_VERSION} milikmu (sekali saja)…")
        cb = {"setStatus": lambda t: progress and progress(0, 0, t),
              "setMax": lambda m: None,
              "setProgress": lambda v: None}
        mll.install.install_minecraft_version(HORIZON_GAME_VERSION, str(mc_dir), callback=cb)
    data = json.loads(version_json.read_text(encoding="utf-8"))
    server_url = (((data.get("downloads") or {}).get("server") or {}).get("url") or "")
    if not server_url:
        raise RuntimeError("Version JSON Minecraft 26.3 tidak berisi URL server jar.")
    server_jar = version_dir / "server.jar"
    if not server_jar.is_file() or server_jar.stat().st_size == 0:
        if progress:
            progress(0, 0, "Mengunduh server jar Minecraft 26.3…")
        with requests.get(server_url, stream=True, headers=HEADERS, timeout=60) as r:
            r.raise_for_status()
            with open(server_jar, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if cancel is not None and cancel.is_set():
                        raise JavaDownloadCancelled("Penyiapan Minecraft: Rust Edition dibatalkan.")
                    f.write(chunk)
    return server_jar


def _sha1_of_file(path: Path) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_horizon_command(cmd, cwd, env, cancel, log, tag) -> tuple:
    """Run a Horizon helper process, streaming lines to log; honours cancel."""
    if log:
        log(f"[rust-edition] {' '.join(cmd)}")
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    output_lines = []
    try:
        for line in proc.stdout:
            if cancel is not None and cancel.is_set():
                proc.terminate()
                raise JavaDownloadCancelled("Penyiapan Minecraft: Rust Edition dibatalkan.")
            output_lines.append(line.rstrip())
            if log:
                log(f"[{tag}] {line.rstrip()}")
    finally:
        proc.wait()
    return proc.returncode, output_lines


def _horizon_research_lock(root: Path) -> dict:
    try:
        return json.loads((Path(root) / "research-lock.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _horizon_apply_pinned_manifest(root: Path, progress=None) -> bool:
    """Download Mojang's pinned 26.3 version JSON to <root>/.local/minecraft/26.3/manifest.json.

    Needed when the version JSON our launcher downloaded is a Mojang-republished
    variant Horizon does not know yet (upstream horizon-prepare rejects it by
    SHA-1; its own error message suggests exactly this fallback file)."""
    lock = _horizon_research_lock(root)
    pinned = str((lock.get("minecraft") or {}).get("manifest_sha1") or "")
    version = str((lock.get("minecraft") or {}).get("version") or HORIZON_GAME_VERSION)
    if not pinned:
        return False
    url = f"https://piston-meta.mojang.com/v1/packages/{pinned}/{version}.json"
    if progress:
        progress(0, 0, "Mengunduh manifest resmi Minecraft 26.3 untuk Minecraft: Rust Edition…")
    r = requests.get(url, headers=HEADERS, timeout=60)
    r.raise_for_status()
    if hashlib.sha1(r.content).hexdigest().lower() != pinned.lower():
        raise RuntimeError("Manifest 26.3 terpaku tidak cocok dengan pin SHA-1-nya.")
    dest = Path(root) / ".local" / "minecraft" / version / "manifest.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(r.content)
    return True


def _horizon_apply_pinned_manifest_if_needed(root: Path, mc_dir: str, progress=None) -> bool:
    lock = _horizon_research_lock(root)
    minecraft_lock = lock.get("minecraft") or {}
    pinned = str(minecraft_lock.get("manifest_sha1") or "")
    if not pinned:
        return False
    version = str(minecraft_lock.get("version") or HORIZON_GAME_VERSION)
    accepted = {pinned.lower()} | {str(s).lower() for s in minecraft_lock.get("accepted_manifest_sha1", [])}
    version_json = Path(mc_dir) / "versions" / version / f"{version}.json"
    if version_json.is_file() and _sha1_of_file(version_json) in accepted:
        return False
    return _horizon_apply_pinned_manifest(root, progress)


def horizon_session_for_account(account: dict, session_path: Path) -> Path:
    """Write a Horizon --session-file JSON for an already-validated CxW account.

    Format per Horizon Launch API: {name, uuid, access_token[, user_type, xuid]}.
    Ely.by accounts omit user_type (their token is verified by Ely.by-auth
    servers); Microsoft accounts use user_type "msa". The client reads the
    file once and deletes it, so write it immediately before launching."""
    session = {"name": account["username"],
               "uuid": str(account["uuid"]).replace("-", ""),
               "access_token": account["access_token"]}
    if account.get("type") == "microsoft":
        session["user_type"] = "msa"
    session_path = Path(session_path)
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_path.write_text(json.dumps(session), encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(session_path, 0o600)
        except OSError:
            pass
    return session_path


def ensure_horizon_prepared(mc_dir: str, progress=None, cancel=None, log=None) -> Path:
    """Prepare Horizon resources from the user's own Minecraft 26.3 (Java 25 via resolve_java).

    Preferred path: the Elyhorizon launcher CLI (`prepare --minecraft <dir>`),
    which handles Mojang's republished version files itself. Fallback: the
    upstream horizon-prepare binary, with the pinned-manifest fallback when
    our downloaded 26.3.json is a variant Horizon does not know yet."""
    resources = horizon_resources()
    if resources is not None:
        return resources
    if progress:
        progress(0, 0, f"Menyiapkan Java {HORIZON_JAVA_MAJOR}…")
    java_exe = resolve_java(HORIZON_JAVA_MAJOR, True, progress, cancel)
    java_home = str(Path(java_exe).parent.parent)
    server_jar = _horizon_server_jar(Path(mc_dir), progress, cancel)
    env = dict(os.environ)
    env["JAVA_HOME"] = java_home
    env["HORIZON_SERVER_JAR"] = str(server_jar)
    env["HORIZON_MINECRAFT_DIR"] = str(mc_dir)
    if progress:
        progress(0, 0, "Menyiapkan resource Minecraft: Rust Edition dari Minecraft 26.3 milikmu…")

    launcher_exe = horizon_launcher_executable()
    if launcher_exe is not None:
        code, lines = _run_horizon_command(
            [str(launcher_exe), "prepare", "--minecraft", str(mc_dir)],
            launcher_exe.parent, env, cancel, log, "rust-prepare")
        if code == 0:
            resources = horizon_resources()
            if resources is not None:
                return resources
        raise RuntimeError(
            f"Penyiapan Minecraft: Rust Edition gagal (kode {code}). Pastikan Minecraft {HORIZON_GAME_VERSION} "
            f"milikmu sudah pernah dijalankan sekali dari launcher resmi.\n" + "\n".join(lines[-15:]))

    prepare_exe = horizon_prepare_executable()
    if prepare_exe is None:
        raise RuntimeError("Komponen penyiapan tidak ditemukan — unduh Minecraft: Rust Edition dulu.")
    root = prepare_exe.parent
    applied = _horizon_apply_pinned_manifest_if_needed(root, mc_dir, progress)
    cmd = [str(prepare_exe), "--prepare", "--server-jar", str(server_jar),
           "--minecraft-dir", str(mc_dir), "--root", str(root)]
    code, lines = _run_horizon_command(cmd, root, env, cancel, log, "rust-prepare")
    if code != 0 and not applied and "is not a 26.3 version file" in "\n".join(lines):
        _horizon_apply_pinned_manifest(root, progress)
        code, lines = _run_horizon_command(cmd, root, env, cancel, log, "rust-prepare")
    if code != 0:
        tail = "\n".join(lines[-15:])
        raise RuntimeError(
            f"Penyiapan resource gagal (kode {code}). Pastikan Minecraft {HORIZON_GAME_VERSION} "
            f"milikmu sudah pernah dijalankan sekali dari launcher resmi.\n{tail}")
    resources = horizon_resources()
    if resources is None:
        raise RuntimeError("Penyiapan selesai tetapi folder resource tidak ditemukan.")
    return resources


# ------------------------------------------------------------ instalasi
def installed_ids(mc_dir: str) -> set:
    vdir = Path(mc_dir) / "versions"
    return {p.name for p in vdir.iterdir() if (p / f"{p.name}.json").exists()} if vdir.exists() else set()


def installed_version_matches(version_id: str, mc_dir: str, mc_version: str,
                              loader: str, loader_version: str = "") -> bool:
    """Reject stale instance IDs so Play cannot silently start a different game/profile."""
    path = Path(mc_dir) / "versions" / version_id / f"{version_id}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if loader == "vanilla":
        return version_id == mc_version and data.get("id", version_id) == mc_version
    base_version = data.get("inheritsFrom") or data.get("clientVersion")
    if base_version != mc_version:
        return False
    normalized_id = version_id.casefold().replace("_", "-")
    aliases = {"neoforge": ("neoforge", "neo-forge"), "optifine": ("optifine",)}
    if not any(alias in normalized_id for alias in aliases.get(loader, (loader,))):
        return False
    return not loader_version or loader_version.casefold() in normalized_id


def optifine_candidates(mc_version: str) -> list:
    data = fetch_json(f"https://bmclapi2.bangbang93.com/optifine/{mc_version}")
    if not data:
        raise RuntimeError(f"OptiFine belum tersedia untuk Minecraft {mc_version}.")

    def key(e):
        patch = e.get("patch", "")
        m = re.match(r"([A-Za-z]+)(\d+)", patch)
        return ("pre" not in patch, m.group(1) if m else "", int(m.group(2)) if m else 0, patch)
    return sorted(data, key=key, reverse=True)


def install_optifine(mc_version: str, mc_dir: str, java: str, log) -> str:
    entry = optifine_candidates(mc_version)[0]
    url = f"https://bmclapi2.bangbang93.com/optifine/{mc_version}/{entry['type']}/{entry['patch']}"
    jar = config.CACHE_DIR / entry["filename"]
    log(f"Mengunduh {entry['filename']} ...")
    with requests.get(url, stream=True, headers=HEADERS, timeout=60) as r:
        r.raise_for_status()
        with open(jar, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    ensure_launcher_profiles(mc_dir)
    before = installed_ids(mc_dir)
    java_gui = Path(java)
    if os.name == "nt" and java_gui.name.lower() == "java.exe":
        javaw = java_gui.with_name("javaw.exe")
        if javaw.is_file():
            java_gui = javaw
        else:
            raise RuntimeError("Runtime Java GUI (javaw.exe) tidak ditemukan untuk membuka installer OptiFine.")
    log("Membuka installer grafis OptiFine. Klik 'Install' pada jendela installer.")
    options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        options["coco_show"] = True  # launcher menyembunyikan proses konsol, javaw menampilkan GUI installer
    subprocess.run([str(java_gui), "-cp", str(jar), "optifine.Installer"], cwd=str(config.CACHE_DIR),
                   timeout=900, **options)
    new = [v for v in installed_ids(mc_dir) - before if "optifine" in v.lower()]
    if not new:
        new = [v for v in installed_ids(mc_dir) if v.startswith(mc_version) and "optifine" in v.lower()]
    if not new:
        raise RuntimeError("Instalasi OptiFine tidak menghasilkan versi baru. Pastikan klik 'Install' "
                           "di jendela installer OptiFine.")
    new.sort(key=lambda v: (Path(mc_dir) / "versions" / v / f"{v}.json").stat().st_mtime, reverse=True)
    return new[0]


def prepare_instance(inst: dict, mc_dir: str, java_for, callback: dict, log, cancel=None) -> str:
    """Pastikan versi + loader terpasang; kembalikan id versi yang akan dijalankan.

    cancel (threading.Event) diperiksa di antara tahap: unduhan versi/library/
    assets di dalam satu panggilan minecraft-launcher-lib tidak bisa disela,
    tetapi tahap berikutnya (loader/Java) tidak dimulai setelah dibatalkan."""
    import minecraft_launcher_lib as mll

    def _check_cancel():
        if cancel is not None and cancel.is_set():
            raise JavaDownloadCancelled("Instalasi dibatalkan oleh pengguna.")

    ensure_launcher_profiles(mc_dir)
    mc, loader = inst["version"], inst["loader"].lower()
    vid = inst.get("installed_id")
    requested_loader_version = inst.get("loader_version") or ""
    if vid and vid in installed_ids(mc_dir) and installed_version_matches(
            vid, mc_dir, mc, loader, requested_loader_version):
        # Reuse the selected profile only after checking that its base version and
        # loader still match the instance settings.
        log(f"Versi {vid} sudah terpasang; memakai assets dan data yang ada.")
        return vid
    if vid:
        log(f"Profil {vid} tidak cocok dengan {mc} / {loader}; memasang profil yang dipilih.")
        inst.pop("installed_id", None)
    # Loader installers also run on a JVM. Prefer Mojang's version metadata so
    # the installer receives the same Java major that the selected game needs.
    _check_cancel()
    java = None if loader == "vanilla" else java_for(required_java_major(mc, mc_dir, mc))
    _check_cancel()
    if loader == "vanilla":
        mll.install.install_minecraft_version(mc, mc_dir, callback=callback)
        vid = mc
    elif loader == "optifine":
        mll.install.install_minecraft_version(mc, mc_dir, callback=callback)
        _check_cancel()
        vid = install_optifine(mc, mc_dir, java, log)
    else:
        ml = mll.mod_loader.get_mod_loader(loader)
        if not ml.is_minecraft_version_supported(mc):
            raise RuntimeError(f"{ml.get_name()} belum mendukung Minecraft {mc}.")
        vid = ml.install(mc, mc_dir, loader_version=inst.get("loader_version") or None,
                         callback=callback, java=java)
    inst["installed_id"] = vid
    if not installed_version_matches(vid, mc_dir, mc, loader, requested_loader_version):
        raise RuntimeError(f"Instalasi menghasilkan profil {vid} yang tidak cocok dengan {mc} / {loader}.")
    return vid


def build_command(inst: dict, account: dict, mc_dir: str, version_id: str, java: str,
                  extra_jvm: list) -> list:
    import minecraft_launcher_lib as mll
    game_dir = inst.get("game_dir") or str(config.INSTANCES_DIR / inst["id"])
    Path(game_dir).mkdir(parents=True, exist_ok=True)
    ram = int(inst.get("ram_mb", 4096))
    custom_jvm = []
    if inst.get("jvm_args"):
        try:
            custom_jvm = shlex.split(str(inst["jvm_args"]), posix=os.name != "nt")
        except ValueError:
            custom_jvm = str(inst["jvm_args"]).split()
    options = {
        "username": account["username"], "uuid": account["uuid"], "token": account["access_token"],
        "executablePath": java, "gameDirectory": game_dir,
        "jvmArguments": [f"-Xmx{ram}M", f"-Xms{min(512, ram)}M"] + custom_jvm + list(extra_jvm),
        "launcherName": config.LAUNCHER_ID, "launcherVersion": config.APP_VERSION,
    }
    cmd = mll.command.get_minecraft_command(version_id, mc_dir, options)
    width, height = inst.get("width"), inst.get("height")
    if width and height:
        cmd = [*cmd, "--width", str(int(width)), "--height", str(int(height))]
    return cmd


def ensure_windowed_game(game_dir: str):
    """Avoid launching into an off-screen/fullscreen display mode saved by Minecraft."""
    options = Path(game_dir) / "options.txt"
    try:
        lines = options.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    updated, found = [], False
    for line in lines:
        if line.startswith("fullscreen:"):
            updated.append("fullscreen:false"); found = True
        else:
            updated.append(line)
    if not found:
        updated.append("fullscreen:false")
    options.parent.mkdir(parents=True, exist_ok=True)
    options.write_text("\n".join(updated) + "\n", encoding="utf-8")


def scrub_session_tokens(game_dir: str):
    """Remove legacy session IDs written by older Minecraft clients from their logs."""
    logs = Path(game_dir) / "logs"
    if not logs.is_dir():
        return
    for path in logs.glob("*.log"):
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            cleaned = re.sub(r"(?i)(Session ID is token:)[^\s]+", r"\1[REDACTED]", content)
            if cleaned != content:
                path.write_text(cleaned, encoding="utf-8")
        except OSError:
            continue


def start_process(cmd: list, cwd: str) -> subprocess.Popen:
    return subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", bufsize=1)


# ------------------------------------------------------------ Bedrock (Windows)
BEDROCK_STORE = "ms-windows-store://pdp/?productid=9NBLGGH2JHXJ"


def bedrock_data_dir():
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    return Path(local) / "Packages" / "Microsoft.MinecraftUWP_8wekyb3d8bbwe" / "LocalState" / "games" / "com.mojang"


def bedrock_status() -> dict:
    """Read the installed Microsoft Store package version without launching the game."""
    if os.name != "nt":
        return {"installed": False, "version": "", "message": "Minecraft for Windows hanya tersedia di Windows."}
    command = ("$app = Get-AppxPackage -Name Microsoft.MinecraftUWP | Select-Object -First 1; "
               "if ($app) { $app.Version.ToString() }")
    options = {"capture_output": True, "text": True, "timeout": 10, "check": False}
    if os.name == "nt":
        options["creationflags"] = CREATE_NO_WINDOW
    result = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
                             "-Command", command], **options)
    version = (result.stdout or "").strip().splitlines()
    if result.returncode == 0 and version:
        return {"installed": True, "version": version[0],
                "message": f"Terpasang dari Microsoft Store · versi {version[0]}"}
    return {"installed": False, "version": "", "message": "Minecraft for Windows belum terpasang dari Microsoft Store."}


def launch_bedrock():
    if os.name != "nt":
        raise RuntimeError("Minecraft for Windows hanya bisa diluncurkan di Windows.")
    os.startfile("minecraft://")   # noqa: protocol handler terdaftar oleh Minecraft for Windows
