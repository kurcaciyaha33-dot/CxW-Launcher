"""GitHub-release updater for platform-tagged CxW Launcher builds."""
import hashlib
import os
import platform
import re
from pathlib import Path

import requests

import config

RELEASES_API = "https://api.github.com/repos/kurcaciyaha33-dot/CxW-Launcher/releases"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": config.USER_AGENT}
VERSION_RE = re.compile(r"^[vV]?(\d+(?:\.\d+){1,3})(?:[-+.]([0-9A-Za-z.-]+))?$")
ANDROID_ABIS = ("arm64-v8a", "armeabi-v7a", "x86_64", "x86")


def version_key(value: str):
    """Return a sortable numeric release key; stable releases outrank prereleases."""
    match = VERSION_RE.fullmatch(str(value or "").strip())
    if not match:
        return None
    numbers = tuple(int(part) for part in match.group(1).split("."))
    numbers += (0,) * (4 - len(numbers))
    prerelease = (match.group(2) or "").lower()
    return numbers, 0 if prerelease else 1, prerelease


def target_platform(machine=None, system=None):
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower().replace(" ", "")
    if system == "windows":
        machine = os.environ.get("PROCESSOR_ARCHITEW6432", machine).lower().replace(" ", "")
    if system == "linux" and (os.environ.get("ANDROID_ARGUMENT") or os.environ.get("ANDROID_ROOT")):
        system, machine = "android", os.environ.get("ANDROID_ABI", machine).lower()
    if system.startswith("win"):
        if machine in {"arm64", "aarch64"}:
            return "windows", "arm64"
        return "windows", "x64" if machine in {"amd64", "x86_64", "x64"} else "unsupported"
    if system == "darwin" or system == "macos":
        return "macos", "arm64" if machine in {"arm64", "aarch64"} else "x86_64"
    if system == "android":
        abi = next((abi for abi in ANDROID_ABIS if abi in machine), "")
        if not abi:
            abi = {"aarch64": "arm64-v8a", "armv7l": "armeabi-v7a", "amd64": "x86_64", "i686": "x86"}.get(machine, "")
        return "android", abi
    if system == "linux":
        if machine in {"arm64", "aarch64"}:
            return "linux", "arm64"
        return "linux", "amd64" if machine in {"amd64", "x86_64", "x64"} else "unsupported"
    return system, machine


def release_is_tagged(body: str, target: str, abi: str = "") -> bool:
    body = str(body or "")
    markers = {"windows": "vw", "linux": "vl", "macos": "vm"}
    if target in markers:
        return re.search(rf"(?i)#\s*{markers[target]}-update\s*\(\s*{target}\s*\)", body) is not None
    if target == "android":
        for match in re.finditer(r"(?i)#\s*va-update\s*\(\s*android\s*(?:,\s*([^)]*))?\)", body):
            declared = (match.group(1) or "").strip().lower()
            if not declared or declared in {"all", "any", "universal", "*"}:
                return True
            values = {part.strip() for part in re.split(r"[,;|\s]+", declared) if part.strip()}
            if values & {"all", "any", "universal", "*"}:
                return True
            declared_abis = values & set(ANDROID_ABIS)
            if not declared_abis or (abi and abi.lower() in declared_abis):
                # Free-text notes such as "dibaca ABI nya" mean the release is
                # for Android; the package match below still selects this ABI.
                return True
    return False


def _asset_rank(name: str, target: str, arch: str, version: str):
    lower = name.lower()
    v = re.escape(version.lower())
    if target == "windows":
        if re.fullmatch(rf"cxwlaunchersetup-{re.escape(arch)}-{v}\.exe", lower):
            return 0
        if re.fullmatch(rf"cxwlaunchersetup_{v}\.exe", lower):
            return 1
        if re.fullmatch(rf"cxwlauncherportable-windows-{re.escape(arch)}-{v}\.zip", lower):
            return 2
        if "windows" in lower and arch in lower and lower.endswith((".exe", ".zip")):
            return 3
    elif target == "linux":
        if re.fullmatch(rf"cxwlaunchersetup-{re.escape(arch)}-{v}\.deb", lower):
            return 0
        if re.fullmatch(rf"cxwlauncherportable-linux-{re.escape(arch)}-{v}\.zip", lower):
            return 1
        if "linux" in lower and arch in lower and lower.endswith((".deb", ".zip", ".tar.gz")):
            return 2
    elif target == "macos":
        if re.fullmatch(rf"cxwlaunchersetup-{re.escape(arch)}-{v}\.(?:pkg|dmg)", lower):
            return 0
        if re.fullmatch(rf"cxwlauncherportable-macos-{re.escape(arch)}-{v}\.zip", lower):
            return 1
        if "macos" in lower and arch in lower and lower.endswith((".pkg", ".dmg", ".zip")):
            return 2
    elif target == "android":
        # Canonical release names are unversioned (packageCxwApks renames to
        # CxWLauncher-{abi}.apk); also accept manually uploaded versioned
        # and debug-suffixed APKs so older/local uploads still update.
        if re.fullmatch(rf"cxwlauncher-{re.escape(arch)}-{v}\.apk", lower):
            return 0
        if re.fullmatch(rf"cxwlauncher-{re.escape(arch)}\.apk", lower):
            return 1
        if re.fullmatch(rf"cxwlauncher-universal-{v}\.apk", lower):
            return 2
        if lower == "cxwlauncher-universal.apk":
            return 3
        if re.fullmatch(rf"cxwlauncher-{re.escape(arch)}-{v}-debug\.apk", lower):
            return 4
        if re.fullmatch(rf"cxwlauncher-universal-{v}-debug\.apk", lower):
            return 5
        if lower == f"cxw_launcher-{arch}.apk" or lower == "cxw_launcher-universal.apk":
            return 6
    return None


def matching_assets(release: dict, target: str, arch: str):
    version = str(release.get("tag_name", "")).lstrip("vV")
    assets = []
    for asset in release.get("assets", []):
        rank = _asset_rank(str(asset.get("name", "")), target, arch, version)
        if rank is not None and asset.get("browser_download_url"):
            assets.append({**asset, "_rank": rank})
    return sorted(assets, key=lambda item: (item["_rank"], item.get("name", "").lower()))


def find_update(current_version: str, target: str = "", arch: str = "") -> dict:
    """Find the highest newer stable GitHub release tagged for this platform."""
    detected_target, detected_arch = target_platform()
    target, arch = (target or detected_target).lower(), (arch or detected_arch).lower()
    current_key = version_key(current_version)
    if current_key is None:
        raise ValueError(f"Versi launcher tidak valid: {current_version}")
    releases = []
    page = 1
    while True:
        response = requests.get(RELEASES_API, params={"per_page": 100, "page": page}, headers=HEADERS, timeout=25)
        response.raise_for_status()
        batch = response.json()
        if not isinstance(batch, list):
            raise RuntimeError("GitHub tidak mengembalikan daftar release yang valid.")
        releases.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    candidates = []
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        version = str(release.get("tag_name", "")).lstrip("vV")
        key = version_key(version)
        if not key or key <= current_key or not release_is_tagged(release.get("body"), target, arch):
            continue
        assets = matching_assets(release, target, arch)
        if assets:
            candidates.append((key, release, assets))
    if not candidates:
        return {"available": False, "current_version": current_version, "target": target, "arch": arch}
    _, release, assets = max(candidates, key=lambda item: item[0])
    return {"available": True, "current_version": current_version, "version": str(release["tag_name"]).lstrip("vV"),
            "target": target, "arch": arch, "release": release, "assets": assets}


def download_asset(asset: dict, progress=None) -> str:
    """Download one selected release asset and verify its published SHA-256 when present."""
    update_dir = config.CACHE_DIR / "updates"
    update_dir.mkdir(parents=True, exist_ok=True)
    path = update_dir / Path(str(asset.get("name", "update.bin"))).name
    digest = hashlib.sha256()
    total = int(asset.get("size") or 0)
    done = 0
    response = requests.get(asset["browser_download_url"], headers=HEADERS, stream=True, timeout=60)
    response.raise_for_status()
    try:
        with path.open("wb") as output:
            for chunk in response.iter_content(1024 * 256):
                if not chunk:
                    continue
                output.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total, asset.get("name", "Update"))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        response.close()
    published = str(asset.get("digest") or "")
    if published.lower().startswith("sha256:") and digest.hexdigest().lower() != published.split(":", 1)[1].lower():
        path.unlink(missing_ok=True)
        raise RuntimeError("SHA-256 update tidak cocok dengan nilai release GitHub.")
    if progress:
        progress(done, total or done, asset.get("name", "Update"))
    return str(path)
