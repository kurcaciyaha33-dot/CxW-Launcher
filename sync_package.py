"""Paket sinkronisasi CxW Launcher antar perangkat (format "cxw-sync" v1).

Satu file .zip berisi:
  manifest.json                 format, formatVersion, launcherVersion, platform, createdAt, items
  instances/<nama>/instance.json  versi MC, loader+versi, daftar konten (hash/sumber), RAM, JVM args
  instances/<nama>/{mods,resourcepacks,shaderpacks,datapacks}/  hanya file lokal tanpa sumber unduhan
  instances/<nama>/saves|config/  opsional, sesuai pilihan ekspor
  accounts.json                 HANYA nama + tipe akun (tidak pernah token/password)
  settings.json                 hanya setting aman yang di-whitelist

Mod dengan sumber Modrinth disimpan sebagai referensi + SHA-1 dan diunduh
ulang saat impor (hash diverifikasi). Mod lokal disertakan file .jar-nya.
Semua path di dalam zip divalidasi (anti zip-slip) dan ukuran total
ekstraksi dibatasi (anti zip-bomb).
"""
import hashlib
import json
import os
import platform
import re
import shutil
import sys
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import requests

import config

FORMAT = "cxw-sync"
FORMAT_VERSION = 1
MAX_EXTRACT_BYTES = 8 * 1024 * 1024 * 1024   # batas total hasil ekstraksi
MAX_ENTRIES = 20000
HEADERS = {"User-Agent": config.USER_AGENT}
MODRINTH_API = "https://api.modrinth.com/v2"

# Setting yang aman dibagikan antar-platform. Path Java, folder .minecraft,
# renderer Android, dan kredensial TIDAK PERNAH ikut.
SETTINGS_WHITELIST = (
    "default_ram_mb", "keep_launcher_open", "auto_download_java",
    "show_snapshot_versions", "show_beta_versions", "show_alpha_versions",
)
CONTENT_KINDS = ("mods", "resourcepacks", "shaderpacks", "datapacks")


class SyncError(Exception):
    pass


class SyncCancelled(SyncError):
    pass


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise SyncCancelled("Operasi dibatalkan oleh pengguna.")


def platform_label() -> str:
    return f"{sys.platform}/{platform.machine() or 'unknown'}"


def slugify(name: str, fallback="instance") -> str:
    slug = re.sub(r"[^A-Za-z0-9 _-]+", "_", str(name or "")).strip(" _") or fallback
    return slug[:60]


def sha1_of(path: Path) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------- Modrinth lookup
_modrinth_cache = {}


def _modrinth_by_hash(sha1: str):
    """Cari file Modrinth dari SHA-1 -> {projectId, versionId, filename, url, sha1, size} atau None."""
    if not sha1:
        return None
    if sha1 in _modrinth_cache:
        return _modrinth_cache[sha1]
    result = None
    try:
        r = requests.get(f"{MODRINTH_API}/version_file/{sha1}", headers=HEADERS, timeout=20)
        if r.status_code == 200:
            version = r.json()
            files = version.get("files") or []
            primary = next((f for f in files if f.get("primary")), files[0] if files else None)
            if primary:
                result = {
                    "type": "modrinth",
                    "projectId": version.get("project_id", ""),
                    "versionId": version.get("id", ""),
                    "filename": primary.get("filename", ""),
                    "url": primary.get("url", ""),
                    "sha1": (primary.get("hashes") or {}).get("sha1", sha1),
                    "size": primary.get("size", 0),
                }
    except requests.RequestException:
        result = None  # offline/gagal: file diperlakukan sebagai lokal (dibundel)
    _modrinth_cache[sha1] = result
    return result


def _scan_content(game_dir: Path, kind: str, progress=None, counter=None):
    """Daftar file konten satu folder; sumber Modrinth dicari dari SHA-1."""
    items = []
    folder = Path(game_dir) / kind
    if not folder.is_dir():
        return items
    for child in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if not child.is_file() or child.name.startswith("."):
            continue
        if counter is not None:
            counter()
        digest = sha1_of(child)
        source = _modrinth_by_hash(digest)
        item = {"filename": child.name, "sha1": digest, "size": child.stat().st_size,
                "source": source, "path": str(child)}
        items.append(item)
    return items


# ---------------------------------------------------------------- ekspor
def export_sync(dest_zip, instances, settings_data, accounts_public, game_dir_for,
                include_saves=False, include_config=False, progress=None, cancel=None):
    """Tulis paket sync. progress(done, total, text). Mengembalikan path zip."""
    dest = Path(dest_zip)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    total_files = [0]

    def tick(text=""):
        total_files[0] += 1
        if progress:
            progress(total_files[0], 0, text)

    manifest_items = []
    instance_payloads = {}   # folder -> instance.json dict
    used_folders = set()
    file_plan = []           # (arcname, source_path)

    for inst in instances:
        _check_cancel(cancel)
        folder = slugify(inst.get("name", "instance"))
        base, n = folder, 2
        while folder in used_folders:
            folder, n = f"{base} ({n})", n + 1
        used_folders.add(folder)
        game_dir = Path(game_dir_for(inst))
        payload = {
            "name": inst.get("name", folder),
            "mcVersion": inst.get("version", ""),
            "loader": inst.get("loader", "vanilla"),
            "loaderVersion": inst.get("loader_version", ""),
            "installedId": inst.get("installed_id", ""),
            "ramMb": int(inst.get("ram_mb", 4096) or 4096),
            "jvmArgs": inst.get("jvm_args", ""),
            "width": inst.get("width"), "height": inst.get("height"),
            "icon": inst.get("icon", ""),
        }
        for kind in CONTENT_KINDS:
            entries = _scan_content(game_dir, kind)
            packed = []
            for entry in entries:
                _check_cancel(cancel)
                record = {"filename": entry["filename"], "sha1": entry["sha1"],
                          "size": entry["size"], "source": entry["source"]}
                if entry["source"] is None:
                    record["bundled"] = f"instances/{folder}/{kind}/{entry['filename']}"
                    file_plan.append((record["bundled"], entry["path"]))
                packed.append(record)
                tick(f"Memindai {kind}/{entry['filename']}")
            payload[kind] = packed
        for kind, enabled in (("saves", include_saves), ("config", include_config)):
            if not enabled:
                continue
            root = game_dir / kind
            if root.is_dir():
                for path in sorted(root.rglob("*")):
                    if path.is_file() and "__pycache__" not in path.parts:
                        arc = f"instances/{folder}/{kind}/{path.relative_to(root).as_posix()}"
                        file_plan.append((arc, str(path)))
                        tick(f"Menambahkan {arc}")
        if payload.get("saves") is None and include_saves:
            payload["saves"] = True
        if payload.get("config") is None and include_config:
            payload["config"] = True
        instance_payloads[folder] = payload
        manifest_items.append({"name": payload["name"], "folder": folder,
                               "instance": f"instances/{folder}/instance.json"})

    # accounts.json: HANYA nama & tipe - token/password tidak pernah ditulis.
    accounts_safe = [{"username": a.get("username", ""), "type": a.get("type", "")}
                     for a in (accounts_public or []) if a.get("username")]
    settings_safe = {k: settings_data[k] for k in SETTINGS_WHITELIST if k in (settings_data or {})}
    if "default_ram_mb" in settings_safe:
        settings_safe["default_ram_mb"] = clamp_ram(settings_safe["default_ram_mb"])

    manifest = {
        "format": FORMAT,
        "formatVersion": FORMAT_VERSION,
        "launcherVersion": config.APP_VERSION,
        "platform": platform_label(),
        "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "items": manifest_items,
    }

    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
            zf.writestr("accounts.json", json.dumps(accounts_safe, indent=2, ensure_ascii=False))
            zf.writestr("settings.json", json.dumps(settings_safe, indent=2, ensure_ascii=False))
            for folder, payload in instance_payloads.items():
                zf.writestr(f"instances/{folder}/instance.json",
                            json.dumps(payload, indent=2, ensure_ascii=False))
            for arc, source in file_plan:
                _check_cancel(cancel)
                zf.write(source, arc)
                tick(f"Menulis {arc}")
            if progress:
                progress(total_files[0], total_files[0], "Paket sync selesai ditulis.")
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return dest


# ---------------------------------------------------------------- validasi zip
_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _validate_entry_name(name: str):
    if not name or name.startswith(("/", "\\")) or _DRIVE_RE.match(name):
        raise SyncError(f"Entry zip tidak aman: {name!r}")
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise SyncError(f"Entry zip mengandung path traversal: {name!r}")
    return parts


def _safe_join(base: Path, arcname: str) -> Path:
    parts = _validate_entry_name(arcname)
    target = (Path(base).joinpath(*parts)).resolve()
    root = Path(base).resolve()
    if target != root and root not in target.parents:
        raise SyncError(f"Entry zip keluar dari folder tujuan: {arcname!r}")
    return target


def inspect_package(zip_path) -> dict:
    """Baca & validasi paket sync (belum mengekstrak apa pun)."""
    path = Path(zip_path)
    if not path.is_file():
        raise SyncError(f"File sync tidak ditemukan: {path}")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise SyncError(f"File bukan zip yang valid: {exc}") from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise SyncError(f"Paket berisi terlalu banyak file ({len(infos)} > {MAX_ENTRIES}).")
        total = 0
        for info in infos:
            _validate_entry_name(info.filename)
            total += info.file_size
            if total > MAX_EXTRACT_BYTES:
                raise SyncError(
                    f"Ukuran total paket melebihi batas aman ({MAX_EXTRACT_BYTES // (1024 ** 3)} GB).")
        names = {i.filename: i for i in infos}

        def read_json(name, required=False):
            if name not in names:
                if required:
                    raise SyncError(f"Paket tidak berisi {name}.")
                return None
            try:
                return json.loads(zf.read(name).decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise SyncError(f"{name} tidak valid: {exc}") from exc

        manifest = read_json("manifest.json", required=True)
        if manifest.get("format") != FORMAT:
            raise SyncError("File ini bukan paket sinkronisasi CxW Launcher (format tidak dikenal).")
        if manifest.get("formatVersion") != FORMAT_VERSION:
            raise SyncError(
                f"Versi format paket {manifest.get('formatVersion')} tidak didukung "
                f"(launcher ini mendukung format {FORMAT_VERSION}).")
        accounts = read_json("accounts.json") or []
        settings = read_json("settings.json") or {}
        instances = []
        for item in manifest.get("items") or []:
            inst_path = item.get("instance", "")
            data = read_json(inst_path, required=True)
            instances.append({"name": data.get("name", item.get("name", "?")),
                              "folder": item.get("folder", ""),
                              "data": data})
        return {"manifest": manifest, "instances": instances, "accounts": accounts,
                "settings": settings, "totalBytes": total, "entryCount": len(infos)}


def detect_total_ram_mb():
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        if pages and page_size:
            return (pages * page_size) // (1024 * 1024)
    except (ValueError, OSError, AttributeError):
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            class _MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = _MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.ullTotalPhys // (1024 * 1024)
        except (OSError, AttributeError):
            pass
    return None


def clamp_ram(mb) -> int:
    """Sesuaikan RAM dengan perangkat tujuan: jangan melebihi separuh RAM fisik."""
    try:
        value = int(mb)
    except (TypeError, ValueError):
        value = 4096
    total = detect_total_ram_mb()
    ceiling = max(1024, total // 2) if total else 16384
    return max(512, min(value, ceiling))


# ---------------------------------------------------------------- impor
def _extract_named(zf, arcname, dest_base: Path, rel=None):
    """Ekstrak satu entry zip ke dest_base/<rel> (rel default = arcname), anti zip-slip."""
    target = _safe_join(dest_base, rel if rel is not None else arcname)
    target.parent.mkdir(parents=True, exist_ok=True)
    with zf.open(arcname) as src, open(target, "wb") as out:
        shutil.copyfileobj(src, out, 1 << 16)
    return target


def _download_verified(url, dest: Path, expected_sha1, progress=None, cancel=None, label=""):
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    digest = hashlib.sha1()
    try:
        with requests.get(url, stream=True, headers=HEADERS, timeout=60) as r:
            r.raise_for_status()
            done = 0
            with open(part, "wb") as out:
                for chunk in r.iter_content(1 << 16):
                    _check_cancel(cancel)
                    out.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, int(r.headers.get("Content-Length", 0) or 0), label)
        actual = digest.hexdigest()
        if expected_sha1 and actual.lower() != expected_sha1.lower():
            part.unlink(missing_ok=True)
            raise SyncError(f"Hash SHA-1 {dest.name} tidak cocok setelah diunduh ulang "
                            f"(diharapkan {expected_sha1}, diterima {actual}).")
        os.replace(part, dest)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def import_sync(zip_path, instances_dir: Path, existing_by_name=None, conflict=None,
                progress=None, cancel=None):
    """Pasang paket sync ke instances_dir.

    existing_by_name: {nama_lower: (instance_dict, game_dir_Path)} untuk deteksi bentrok.
    conflict(nama) -> "rename" | "overwrite" | "skip" (dipanggil bila bentrok).
    Mengembalikan ringkasan {actions, settings, accounts, errors} tanpa mengubah
    daftar instance/settings milik pemanggil (UI yang menerapkannya).
    """
    preview = inspect_package(zip_path)
    existing = {str(k).lower(): v for k, v in (existing_by_name or {}).items()}
    instances_dir = Path(instances_dir)
    instances_dir.mkdir(parents=True, exist_ok=True)
    actions, errors = [], []
    taken_names = set(existing)

    with zipfile.ZipFile(zip_path) as zf:
        for entry in preview["instances"]:
            _check_cancel(cancel)
            data = entry["data"]
            name = data.get("name") or entry["name"]
            action, final_name, replaced_id = "rename", name, None
            if name.lower() in taken_names:
                choice = conflict(name) if conflict else "rename"
                if choice == "skip":
                    actions.append({"action": "skip", "name": name})
                    continue
                if choice == "overwrite":
                    action = "overwrite"
                    old_inst, old_dir = existing[name.lower()]
                    replaced_id = old_inst.get("id")
                    if old_dir and Path(old_dir).exists():
                        shutil.rmtree(old_dir, ignore_errors=True)
                    taken_names.discard(name.lower())
                else:
                    suffix = 2
                    while f"{name} ({suffix})".lower() in taken_names:
                        suffix += 1
                    final_name = f"{name} ({suffix})"
            taken_names.add(final_name.lower())

            inst_id = uuid.uuid4().hex[:12]
            game_dir = instances_dir / inst_id
            game_dir.mkdir(parents=True, exist_ok=True)
            record = {
                "id": inst_id,
                "name": final_name,
                "icon": data.get("icon") or "grass_block",
                "version": data.get("mcVersion", ""),
                "loader": data.get("loader", "vanilla"),
                "game_dir": "",
                "created": datetime.now().isoformat(timespec="seconds"),
                "ram_mb": clamp_ram(data.get("ramMb", 4096)),
            }
            if data.get("loaderVersion"):
                record["loader_version"] = data["loaderVersion"]
            if data.get("jvmArgs"):
                record["jvm_args"] = data["jvmArgs"]
            if data.get("width") and data.get("height"):
                record["width"], record["height"] = int(data["width"]), int(data["height"])

            for kind in CONTENT_KINDS:
                for item in data.get(kind) or []:
                    _check_cancel(cancel)
                    filename = Path(str(item.get("filename", ""))).name
                    if not filename:
                        continue
                    dest_file = game_dir / kind / filename
                    label = f"{final_name}: {kind}/{filename}"
                    try:
                        source = item.get("source")
                        if source and source.get("url"):
                            (progress or (lambda *a: None))(0, 0, f"Mengunduh {label}")
                            _download_verified(source["url"], dest_file,
                                               source.get("sha1") or item.get("sha1"),
                                               progress, cancel, label)
                        elif item.get("bundled"):
                            _extract_named(zf, item["bundled"], game_dir,
                                           rel=f"{kind}/{filename}")
                        else:
                            errors.append(f"{label}: tidak ada sumber unduhan dan file tidak ikut dalam paket.")
                    except SyncCancelled:
                        raise
                    except Exception as exc:  # noqa: BLE001 - lanjut instance lain, laporkan di ringkasan
                        errors.append(f"{label}: {exc}")

            # saves/ & config/ bila ikut dalam paket
            prefix = f"instances/{entry['folder']}/"
            for info in zf.infolist():
                if info.filename.startswith(prefix + "saves/") or info.filename.startswith(prefix + "config/"):
                    _check_cancel(cancel)
                    rel = info.filename[len(prefix):]
                    _extract_named(zf, info.filename, game_dir, rel=rel)

            actions.append({"action": action, "name": name, "finalName": final_name,
                            "record": record, "replacedId": replaced_id})

    settings = {k: v for k, v in (preview["settings"] or {}).items() if k in SETTINGS_WHITELIST}
    if "default_ram_mb" in settings:
        settings["default_ram_mb"] = clamp_ram(settings["default_ram_mb"])
    accounts = [{"username": a.get("username", ""), "type": a.get("type", "")}
                for a in (preview["accounts"] or []) if a.get("username")]
    return {"actions": actions, "settings": settings, "accounts": accounts,
            "errors": errors, "manifest": preview["manifest"]}
