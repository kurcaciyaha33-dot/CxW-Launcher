"""Inti launcher: instalasi versi/loader, runtime Java, perintah peluncuran, konten Mojang."""
import os
import platform
import re
import shutil
import subprocess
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
    for v in config.JAVA_VERSIONS:
        d = config.RUNTIME_DIR / f"java-{v}"
        if d.exists():
            exe = find_java_executable(d)
            if exe:
                out[v] = exe
    return out


def adoptium_url(major: int) -> str:
    os_name = {"Windows": "windows", "Darwin": "mac", "Linux": "linux"}.get(platform.system(), "linux")
    machine = platform.machine().lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") and os_name != "windows" else "x64"
    return (f"https://api.adoptium.net/v3/binary/latest/{major}/ga/{os_name}/{arch}"
            f"/jre/hotspot/normal/eclipse")


def download_java(major: int, progress=None) -> str:
    """Unduh + ekstrak Eclipse Temurin JRE ke runtimes/java-{major}. progress(done, total, text)."""
    dest = config.RUNTIME_DIR / f"java-{major}"
    tmp = config.RUNTIME_DIR / f".tmp-{major}"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    archive = tmp / "runtime.bin"
    try:
        with requests.get(adoptium_url(major), stream=True, headers=HEADERS, timeout=60) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length", 0))
            done = 0
            with open(archive, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total, f"Mengunduh Java {major}")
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
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    exe = find_java_executable(dest)
    if not exe:
        raise RuntimeError(f"Java {major} terunduh tetapi java executable tidak ditemukan.")
    if os.name != "nt":
        os.chmod(exe, 0o755)
    return exe


def heuristic_java_major(mc_version: str) -> int:
    m = re.match(r"^1\.(\d+)(?:\.(\d+))?", mc_version)
    if m:
        minor, patch = int(m.group(1)), int(m.group(2) or 0)
        if minor <= 16:
            return 8
        if minor < 20 or (minor == 20 and patch < 5):
            return 17
        return 21
    m = re.match(r"^(\d{2})w(\d{2})", mc_version)       # snapshot lama: 24w14a
    if m:
        yy, ww = int(m.group(1)), int(m.group(2))
        if yy < 21 or (yy == 21 and ww < 19):
            return 8
        if yy < 24 or (yy == 24 and ww < 14):
            return 17
        return 21
    m = re.match(r"^(\d+)\.", mc_version)               # penomoran baru: 26.1
    if m and int(m.group(1)) >= 26:
        return 25
    return 21


def required_java_major(version_id: str, mc_dir: str, mc_version: str) -> int:
    try:
        import minecraft_launcher_lib as mll
        info = mll.runtime.get_version_runtime_information(version_id, mc_dir)
        if info:
            return int(info["javaMajorVersion"])
    except Exception:
        pass
    return heuristic_java_major(mc_version)


def resolve_java(required: int, auto_download: bool = True, progress=None) -> str:
    target = required if required in config.JAVA_VERSIONS else \
        min((v for v in config.JAVA_VERSIONS if v >= required), default=max(config.JAVA_VERSIONS))
    have = installed_runtimes()
    if target in have:
        return have[target]
    if auto_download:
        try:
            return download_java(target, progress)
        except Exception as e:
            if progress:
                progress(0, 0, f"Unduh Java {target} gagal: {e}")
    higher = [v for v in sorted(have) if v >= required]
    if higher:
        return have[higher[0]]
    import minecraft_launcher_lib as mll
    return mll.utils.get_java_executable().replace("javaw.exe", "java.exe")


# ------------------------------------------------------------ instalasi
def installed_ids(mc_dir: str) -> set:
    vdir = Path(mc_dir) / "versions"
    return {p.name for p in vdir.iterdir() if (p / f"{p.name}.json").exists()} if vdir.exists() else set()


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


def prepare_instance(inst: dict, mc_dir: str, java_for, callback: dict, log) -> str:
    """Pastikan versi + loader terpasang; kembalikan id versi yang akan dijalankan."""
    import minecraft_launcher_lib as mll
    ensure_launcher_profiles(mc_dir)
    vid = inst.get("installed_id")
    mc, loader = inst["version"], inst["loader"].lower()
    if vid and vid in installed_ids(mc_dir):
        # An installation is durable: reuse its existing libraries, assets and client data
        # on later launches. The installation flow runs only when this instance is absent.
        log(f"Versi {vid} sudah terpasang; memakai assets dan data yang ada.")
        return vid
    java = java_for(heuristic_java_major(mc))
    if loader == "vanilla":
        mll.install.install_minecraft_version(mc, mc_dir, callback=callback)
        vid = mc
    elif loader == "optifine":
        mll.install.install_minecraft_version(mc, mc_dir, callback=callback)
        vid = install_optifine(mc, mc_dir, java, log)
    else:
        ml = mll.mod_loader.get_mod_loader(loader)
        if not ml.is_minecraft_version_supported(mc):
            raise RuntimeError(f"{ml.get_name()} belum mendukung Minecraft {mc}.")
        vid = ml.install(mc, mc_dir, loader_version=inst.get("loader_version") or None,
                         callback=callback, java=java)
    inst["installed_id"] = vid
    return vid


def build_command(inst: dict, account: dict, mc_dir: str, version_id: str, java: str,
                  extra_jvm: list) -> list:
    import minecraft_launcher_lib as mll
    game_dir = inst.get("game_dir") or str(config.INSTANCES_DIR / inst["id"])
    Path(game_dir).mkdir(parents=True, exist_ok=True)
    ram = int(inst.get("ram_mb", 4096))
    options = {
        "username": account["username"], "uuid": account["uuid"], "token": account["access_token"],
        "executablePath": java, "gameDirectory": game_dir,
        "jvmArguments": [f"-Xmx{ram}M", f"-Xms{min(512, ram)}M"] + list(extra_jvm),
        "launcherName": config.LAUNCHER_ID, "launcherVersion": config.APP_VERSION,
    }
    return mll.command.get_minecraft_command(version_id, mc_dir, options)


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
