"""Klien Modrinth API v2: kategori, pencarian, dependency required, dan unduhan mod."""
import hashlib
import json
from pathlib import Path

import requests

import config

API = config.MODRINTH_API
HEADERS = {"User-Agent": config.USER_AGENT}
SORT_OPTIONS = {"Relevance": "relevance", "Downloads": "downloads", "Follows": "follows",
                "Newest": "newest", "Recently updated": "updated"}
PROJECT_TYPES = {
    "Mods": "mod",
    "Modpacks": "modpack",
    "Resource Packs": "resourcepack",
    "Data Packs": "datapack",
    "Shaders": "shader",
}
MOD_CATEGORIES = [
    ("Adventure", "adventure"), ("Cursed", "cursed"), ("Decoration", "decoration"),
    ("Economy", "economy"), ("Equipment", "equipment"), ("Food", "food"),
    ("Game Mechanics", "game-mechanics"), ("Library", "library"), ("Magic", "magic"),
    ("Management", "management"), ("Minigame", "minigame"), ("Mobs", "mobs"),
    ("Optimization", "optimization"), ("Social", "social"), ("Storage", "storage"),
    ("Technology", "technology"), ("Transportation", "transportation"),
    ("Utility", "utility"), ("Worldgen", "worldgen"),
]


def _get(path: str, params: dict = None):
    r = requests.get(API + path, params=params, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return r.json()


def loader_group(loader: str) -> list:
    """Loader yang diterima untuk sebuah instance (mod Fabric umumnya jalan di Quilt)."""
    loader = loader.lower()
    return ["quilt", "fabric"] if loader == "quilt" else [loader]


def get_mod_categories() -> list:
    """Kategori mod dinamis: [{'name': 'adventure', 'header': 'categories'}, ...]."""
    return [c for c in _get("/tag/category") if c.get("project_type") == "mod"]


def get_categories(project_type: str) -> list:
    """Return Modrinth's category slugs for the selected project type."""
    return [c for c in _get("/tag/category") if c.get("project_type") == project_type]


def search_projects(query: str, mc_version: str, loader: str, project_type: str, categories=None,
                    sort: str = "relevance", offset: int = 0, limit: int = 20) -> dict:
    facets = [[f"project_type:{project_type}"], [f"versions:{mc_version}"]]
    if project_type == "mod":
        facets.append([f"categories:{value}" for value in loader_group(loader)])
    for category in categories or []:
        facets.append([f"categories:{category}"])
    return _get("/search", {"query": query, "facets": json.dumps(facets), "index": sort,
                            "offset": offset, "limit": limit})


def search_mods(query: str, mc_version: str, loader: str, categories=None,
                sort: str = "relevance", offset: int = 0, limit: int = 20) -> dict:
    facets = [["project_type:mod"], [f"versions:{mc_version}"],
              [f"categories:{l}" for l in loader_group(loader)]]
    for cat in categories or []:
        facets.append([f"categories:{cat}"])
    return _get("/search", {"query": query, "facets": json.dumps(facets), "index": sort,
                            "offset": offset, "limit": limit})


def get_compatible_version(project_id: str, mc_version: str, loader: str, project_type: str = "mod"):
    """Return the newest compatible project version, preferring stable releases."""
    params = {"game_versions": json.dumps([mc_version])}
    if project_type == "mod":
        params["loaders"] = json.dumps(loader_group(loader))
    versions = _get(f"/project/{project_id}/version", params)
    if not versions:
        return None
    ranked = sorted(versions, key=lambda v: ({"release": 0, "beta": 1, "alpha": 2}.get(v["version_type"], 3)))
    best_type = ranked[0]["version_type"]
    return next(v for v in versions if v["version_type"] == best_type)   # versions sudah terurut terbaru dulu


def get_version(version_id: str) -> dict:
    return _get(f"/version/{version_id}")


def get_project(project_id: str) -> dict:
    return _get(f"/project/{project_id}")


def primary_file(version: dict) -> dict:
    return next((f for f in version["files"] if f.get("primary")), version["files"][0])


def resolve_required_dependencies(version: dict, mc_version: str, loader: str) -> list:
    """Semua dependency required (rekursif). Mengembalikan list dict {project, version, file}."""
    seen = {version["project_id"]}
    result = []

    def walk(ver):
        for dep in ver.get("dependencies", []):
            if dep.get("dependency_type") != "required":
                continue
            pid = dep.get("project_id")
            if pid and pid in seen:
                continue
            dver = None
            if dep.get("version_id"):
                dver = get_version(dep["version_id"])
                pid = dver["project_id"]
            elif pid:
                dver = get_compatible_version(pid, mc_version, loader)
            if not dver or pid in seen:
                if not dver:
                    result.append({"project": get_project(pid) if pid else {"title": "?"},
                                   "version": None, "file": None})
                continue
            seen.add(pid)
            result.append({"project": get_project(pid), "version": dver, "file": primary_file(dver)})
            walk(dver)

    walk(version)
    return result


def download_file(file_info: dict, dest_dir: Path, progress=None) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / file_info["filename"]
    sha1 = hashlib.sha1()
    with requests.get(file_info["url"], stream=True, headers=HEADERS, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("Content-Length", 0))
        done = 0
        tmp = dest.with_suffix(dest.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
                sha1.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    expected = file_info.get("hashes", {}).get("sha1")
    if expected and sha1.hexdigest() != expected:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Checksum {file_info['filename']} tidak cocok, unduhan dibatalkan.")
    tmp.replace(dest)
    return dest
