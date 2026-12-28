"""Detección de cachés, proyectos recientes y apps de Adobe abiertas."""

from dataclasses import dataclass
import csv
import glob
import html
import os
import re
import subprocess
import winreg

ADOBE_PROCESSES = (
    "Adobe Premiere Pro.exe",
    "Adobe Premiere Pro (Beta).exe",
    "Adobe Media Encoder.exe",
    "Adobe Media Encoder (Beta).exe",
    "AfterFX.exe",
    "AfterFX (Beta).exe",
    "Adobe After Effects (Beta).exe",
)
ADOBE_PROCESS_NAMES = {
    "Adobe Premiere Pro.exe": "Adobe Premiere Pro",
    "Adobe Premiere Pro (Beta).exe": "Adobe Premiere Pro (Beta)",
    "Adobe Media Encoder.exe": "Adobe Media Encoder",
    "Adobe Media Encoder (Beta).exe": "Adobe Media Encoder (Beta)",
    "AfterFX.exe": "Adobe After Effects",
    "AfterFX (Beta).exe": "Adobe After Effects (Beta)",
    "Adobe After Effects (Beta).exe": "Adobe After Effects (Beta)",
}
CACHE_SUBFOLDERS = ("Media Cache", "Media Cache Files", "Peak Files")
AUTOSAVE_FOLDER = "Adobe Premiere Pro Auto-Save"

_MRU_PATTERN = re.compile(
    r"MRU\.Document\.(\d+)>(?:\\\\\?\\)?([^<]+?\.prproj)<", re.IGNORECASE
)
_LONG_PATH_PREFIX = "\\\\?\\"
_UNC_BODY_PREFIX = "UNC\\"


@dataclass(frozen=True)
class CacheLocation:
    path: str
    source: str


def _version_key(version: str) -> tuple[int, ...]:
    """Convierte una versión como '24.0' en clave numérica comparable."""
    parts = []
    for part in version.split("."):
        parts.append(int(part) if part.isdigit() else 0)
    return tuple(parts)


def is_cache_folder(path: str) -> bool:
    if not os.path.isdir(path):
        return False
    return any(
        os.path.isdir(os.path.join(path, name)) for name in CACHE_SUBFOLDERS
    )


def parse_registry_versions(entries: list[tuple[str, str]]) -> list[CacheLocation]:
    cleaned = [
        (version, folder.rstrip("\\/"))
        for version, folder in entries
        if folder and folder.strip()
    ]
    cleaned.sort(key=lambda item: _version_key(item[0]), reverse=True)

    locations: list[CacheLocation] = []
    seen: set[str] = set()
    for version, folder in cleaned:
        key = os.path.normcase(os.path.normpath(folder))
        if key in seen:
            continue
        seen.add(key)
        locations.append(CacheLocation(folder, f"registro · Common {version}"))
    return locations


ERROR_NO_MORE_ITEMS = 259  # fin de la enumeración de subclaves


def _registry_entries() -> list[tuple[str, str, str]]:
    """Lee (versión, FolderPath, DatabasePath) de las claves Common <ver>."""
    entries: list[tuple[str, str, str]] = []
    path = r"Software\Adobe"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as adobe_key:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(adobe_key, index)
                except OSError as exc:
                    if getattr(exc, "winerror", None) == ERROR_NO_MORE_ITEMS:
                        break
                    raise
                index += 1
                match = re.fullmatch(r"Common (.+)", name)
                if not match:
                    continue
                version = match.group(1)
                try:
                    cache_key = winreg.OpenKey(adobe_key, name + r"\Media Cache")
                except FileNotFoundError:
                    continue
                with cache_key:
                    try:
                        folder, _ = winreg.QueryValueEx(cache_key, "FolderPath")
                    except FileNotFoundError:
                        continue
                    try:
                        database, _ = winreg.QueryValueEx(cache_key, "DatabasePath")
                    except FileNotFoundError:
                        database = ""
                entries.append((version, folder, database))
    except FileNotFoundError:
        return []
    return entries


def premiere_versions() -> list[str]:
    """Versiones de Premiere Pro con carpeta en Documentos, de mayor a menor."""
    adobe_dir = os.path.join(os.path.expanduser("~\\Documents"), "Adobe", "Premiere Pro")
    if not os.path.isdir(adobe_dir):
        return []
    versions = [
        name for name in os.listdir(adobe_dir)
        if os.path.isdir(os.path.join(adobe_dir, name))
    ]
    return sorted(versions, key=_version_key, reverse=True)


def prefer_premiere(locations: list[CacheLocation], versions: list[str]) -> list[CacheLocation]:
    """Pone primero las cachés de versiones de Premiere instaladas (otras apps de Adobe, después)."""
    def version_of(loc: CacheLocation) -> str:
        return loc.source.removeprefix("registro · Common ")

    own = [loc for loc in locations if version_of(loc) in versions]
    own.sort(key=lambda loc: versions.index(version_of(loc)))
    others = [
        CacheLocation(loc.path, loc.source + " (otra app de Adobe)")
        for loc in locations if loc not in own
    ]
    renamed = [
        CacheLocation(loc.path, "registro · Premiere Pro " + version_of(loc)) for loc in own
    ]
    return renamed + others


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(path.strip()))


def split_database(cache_dir: str) -> str:
    """Devuelve la otra carpeta si el registro separa fichas y ficheros.

    `cache_dir` puede ser cualquiera de las dos.
    """
    if not cache_dir or not cache_dir.strip():
        return ""
    target = _path_key(cache_dir)
    entries = sorted(
        _registry_entries(),
        key=lambda item: _version_key(item[0]),
        reverse=True,
    )
    for _, folder, database in entries:
        if not folder.strip() or not database.strip():
            continue
        pair = [os.path.normpath(folder.strip()), os.path.normpath(database.strip())]
        others = [path for path in pair if _path_key(path) != target]
        if len(others) == 1:
            return others[0]
    return ""


def find_cache_locations() -> list[CacheLocation]:
    folder_entries = [
        (version, folder) for version, folder, _ in _registry_entries()
    ]
    locations = prefer_premiere(
        [
            loc for loc in parse_registry_versions(folder_entries)
            if is_cache_folder(loc.path)
        ],
        premiere_versions(),
    )
    seen = {
        os.path.normcase(os.path.normpath(loc.path)) for loc in locations
    }

    appdata = os.environ.get("APPDATA", "")
    if appdata:
        default_path = os.path.join(appdata, "Adobe", "Common")
        key = os.path.normcase(os.path.normpath(default_path))
        if key not in seen and is_cache_folder(default_path):
            locations.append(CacheLocation(default_path, "ubicación por defecto"))
    return locations


def parse_prefs_mru(text: str) -> list[str]:
    matches = [
        (int(match.group(1)), match.group(2).strip())
        for match in _MRU_PATTERN.finditer(text)
    ]
    matches.sort(key=lambda item: item[0])

    paths: list[str] = []
    seen: set[str] = set()
    for _, path in matches:
        path = html.unescape(path)
        if path.startswith(_LONG_PATH_PREFIX):
            path = path[len(_LONG_PATH_PREFIX):]
        if path.upper().startswith(_UNC_BODY_PREFIX):
            path = "\\\\" + path[len(_UNC_BODY_PREFIX):]
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        paths.append(path)
    return paths


def recent_projects() -> list[str]:
    documents = os.path.expanduser("~\\Documents")
    adobe_dir = os.path.join(documents, "Adobe", "Premiere Pro")
    if not os.path.isdir(adobe_dir):
        return []

    versions = [
        name for name in os.listdir(adobe_dir)
        if os.path.isdir(os.path.join(adobe_dir, name))
    ]
    versions.sort(key=_version_key, reverse=True)

    found: list[str] = []
    seen: set[str] = set()
    for version in versions:
        pattern = os.path.join(
            adobe_dir, version, "Profile-*", "Adobe Premiere Pro Prefs"
        )
        for prefs_path in sorted(glob.glob(pattern)):
            try:
                with open(prefs_path, "r", encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                continue
            for path in parse_prefs_mru(text):
                key = os.path.normcase(path)
                if key in seen:
                    continue
                seen.add(key)
                found.append(path)

    return [path for path in found if os.path.isfile(path)]


def list_projects_in(folder: str) -> list[str]:
    if not os.path.isdir(folder):
        raise FileNotFoundError(f"No existe la carpeta de proyectos: {folder}")

    autosave_key = os.path.normcase(AUTOSAVE_FOLDER)
    projects: list[str] = []
    for root, dirs, files in os.walk(folder):
        rel_root = os.path.relpath(root, folder)
        parts = [] if rel_root == "." else rel_root.split(os.sep)
        if any(os.path.normcase(part) == autosave_key for part in parts):
            dirs[:] = []
            continue
        for name in files:
            if name.lower().endswith(".prproj"):
                projects.append(os.path.join(root, name))
    projects.sort()
    return projects


def parse_tasklist_csv(text: str) -> list[str]:
    present: set[str] = set()
    for row in csv.reader(text.splitlines()):
        if row:
            present.add(row[0].strip().lower())
    return [
        ADOBE_PROCESS_NAMES[name]
        for name in ADOBE_PROCESSES
        if name.lower() in present
    ]


def running_adobe_apps() -> list[str]:
    try:
        result = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError as exc:
        raise RuntimeError(
            "No se pudo comprobar si Premiere está abierto (tasklist): "
            f"{exc}"
        ) from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or f"código de salida {result.returncode}"
        raise RuntimeError(
            "No se pudo comprobar si Premiere está abierto (tasklist): "
            f"{detail}"
        )
    return parse_tasklist_csv(result.stdout)
