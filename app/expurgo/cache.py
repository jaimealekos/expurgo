"""Inventario de una carpeta de caché de medios de Premiere."""

import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Callable

SUBFOLDER_DB = "Media Cache"
FILE_SUBFOLDERS = ("Media Cache Files", "Peak Files", "Analyzer Cache Files")
PROJECT_DB_RE = re.compile(
    r"^(?P<name>.*?)(?P<guid>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"\.prmdc2(?:-shm|-wal)?$",
    re.I,
)

_PROGRESS_EVERY = 500

# Una escritura cuenta como «en curso» durante este tiempo desde el último cambio.
WRITING_WINDOW_S = 15
# Windows no actualiza la fecha del listado mientras el fichero sigue abierto: los
# tocados hace menos de una hora se consultan uno a uno, del más nuevo al más viejo.
_OPEN_FILE_MAX_AGE_S = 3600
_OPEN_FILE_MAX_CHECKS = 500
_WIN_PATH_TAG_RE = re.compile(r"^Item\.WinPath(\d+)$")


class CacheFolderError(Exception):
    """La carpeta indicada no parece una carpeta de caché de Premiere."""


class AnalysisCancelled(Exception):
    """El análisis se ha cancelado a petición del usuario."""


def norm(path: str) -> str:
    """Normaliza una ruta para compararla: minúsculas y separadores canónicos."""
    path = os.fspath(path)
    if path.startswith("\\\\?\\"):
        rest = path[4:]
        if rest[:4].upper() == "UNC\\":
            path = "\\\\" + rest[4:]
        else:
            path = rest
    return os.path.normcase(os.path.normpath(path))


@dataclass(frozen=True)
class CacheFile:
    path: str
    size: int
    mtime: float


@dataclass(frozen=True)
class McdbEntry:
    mcdb_path: str
    mcdb_size: int
    original_path: str
    items: tuple[str, ...]
    mcdb_mtime: float = 0.0
    missing_folder: bool = False
    external_file: bool = False


@dataclass(frozen=True)
class ProjectDb:
    name: str
    paths: tuple[str, ...]
    size: int
    mtime: float = 0.0


@dataclass
class CacheInventory:
    root: str
    entries: list[McdbEntry]
    files: dict[str, CacheFile]
    project_dbs: list[ProjectDb]
    unreadable_mcdb: list[str]
    elapsed_s: float


def relocate(item_path: str, root: str) -> str:
    """Reubica una ruta de caché bajo `root` si procede de otra ubicación."""
    root_prefix = norm(root)
    if not root_prefix.endswith(os.sep):
        root_prefix += os.sep
    if norm(item_path).startswith(root_prefix):
        return item_path

    lowered = item_path.lower()
    best_index = -1
    best_folder = ""
    for folder in FILE_SUBFOLDERS:
        marker = "\\" + folder.lower() + "\\"
        index = lowered.rfind(marker)
        if index > best_index:
            best_index = index
            best_folder = folder
    if best_index == -1:
        return item_path

    rest = item_path[best_index + len(best_folder) + 2:]
    return os.path.join(root, best_folder, rest)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise AnalysisCancelled("Análisis cancelado")


def _report(progress: Callable[[str, int, int], None] | None, phase: str, done: int, total: int) -> None:
    if progress is not None:
        progress(phase, done, total)


def _collect_files(folder: str) -> list[str]:
    """Recorre una subcarpeta de caché y devuelve las rutas de sus ficheros."""
    paths: list[str] = []
    pending = [folder]
    while pending:
        current = pending.pop()
        with os.scandir(current) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
                elif entry.is_file(follow_symlinks=False):
                    paths.append(entry.path)
    paths.sort()
    return paths


def _child_text(node: ET.Element, tag: str) -> str:
    child = node.find(tag)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def _folder_is_unavailable(
    item_path: str,
    root: str,
    available_folders: dict[str, bool],
) -> bool:
    """Indica si el ítem cae bajo una subcarpeta gestionada ausente o enlazada."""
    root_prefix = norm(root).rstrip(os.sep) + os.sep
    item_norm = norm(item_path)
    if not item_norm.startswith(root_prefix):
        return False
    relative = item_norm[len(root_prefix):]
    first = relative.split(os.sep, 1)[0]
    return not available_folders.get(first, True)


def _file_outside_root_exists(item_path: str, root: str) -> bool:
    """Indica si el ítem apunta fuera de la raíz a un fichero que existe."""
    if not os.path.isabs(item_path):
        return False
    root_norm = norm(root)
    root_prefix = root_norm.rstrip(os.sep) + os.sep
    item_norm = norm(item_path)
    if item_norm == root_norm or item_norm.startswith(root_prefix):
        return False
    return os.path.isfile(item_path)


def _entry_from_tree(
    tree: ET.ElementTree,
    mcdb_path: str,
    mcdb_size: int,
    mcdb_mtime: float,
    root: str,
    available_folders: dict[str, bool],
) -> McdbEntry | None:
    database_entry = None
    for candidate in tree.getroot().iter("MediaAcceleratorDatabaseEntry"):
        if "ObjectID" in candidate.attrib:
            database_entry = candidate
            break
    if database_entry is None:
        return None

    original = _child_text(database_entry, "OriginalWinPath")
    if not original:
        original = _child_text(database_entry, "OriginalPath")

    indexed_items: list[tuple[int, str]] = []
    for child in database_entry:
        match = _WIN_PATH_TAG_RE.match(child.tag)
        if match:
            indexed_items.append((int(match.group(1)), (child.text or "").strip()))
    indexed_items.sort(key=lambda pair: pair[0])

    items: list[str] = []
    missing_folder = False
    external_file = False
    for index, text in indexed_items:
        if not text:
            text = _child_text(database_entry, f"Item.Path{index}")
        if text:
            relocated = relocate(text, root)
            items.append(norm(relocated))
            if _folder_is_unavailable(relocated, root, available_folders):
                missing_folder = True
            if _file_outside_root_exists(text, root):
                external_file = True
    if not items:
        # No dice qué ficheros describe: no se puede decidir sobre ella.
        return None

    return McdbEntry(
        mcdb_path=mcdb_path,
        mcdb_size=mcdb_size,
        original_path=original,
        items=tuple(items),
        mcdb_mtime=mcdb_mtime,
        missing_folder=missing_folder,
        external_file=external_file,
    )


def _scan_files(
    root: str,
    progress: Callable[[str, int, int], None] | None,
    cancel: threading.Event | None,
) -> tuple[dict[str, CacheFile], list[ProjectDb]]:
    file_paths: list[str] = []
    for folder in FILE_SUBFOLDERS:
        folder_path = os.path.join(root, folder)
        if os.path.isdir(folder_path):
            file_paths.extend(_collect_files(folder_path))
    file_paths.sort()

    files: dict[str, CacheFile] = {}
    groups: dict[tuple[str, str], dict] = {}
    total = len(file_paths)
    for done, path in enumerate(file_paths, 1):
        try:
            stat = os.stat(path)
        except FileNotFoundError:
            pass
        else:
            name = os.path.basename(path)
            match = PROJECT_DB_RE.match(name)
            if match:
                key = (match.group("name").lower(), match.group("guid").lower())
                group = groups.setdefault(
                    key,
                    {"name": match.group("name"), "paths": [], "size": 0, "mtime": 0.0},
                )
                group["paths"].append(path)
                group["size"] += stat.st_size
                group["mtime"] = max(group["mtime"], stat.st_mtime)
            elif not name.lower().endswith(".mcdb"):
                files[norm(path)] = CacheFile(path=path, size=stat.st_size, mtime=stat.st_mtime)
        if done % _PROGRESS_EVERY == 0:
            _check_cancel(cancel)
            _report(progress, "ficheros", done, total)
    if total == 0 or total % _PROGRESS_EVERY != 0:
        _report(progress, "ficheros", total, total)
    _check_cancel(cancel)

    project_dbs = [
        ProjectDb(
            name=group["name"],
            paths=tuple(sorted(group["paths"])),
            size=group["size"],
            mtime=group["mtime"],
        )
        for _, group in sorted(groups.items())
    ]
    return files, project_dbs


def _scan_mcdb(
    root: str,
    progress: Callable[[str, int, int], None] | None,
    cancel: threading.Event | None,
) -> tuple[list[McdbEntry], list[str]]:
    db_dir = os.path.join(root, SUBFOLDER_DB)
    mcdb_paths: list[str] = []
    if os.path.isdir(db_dir):
        with os.scandir(db_dir) as entries:
            for entry in entries:
                if entry.name.lower().endswith(".mcdb") and entry.is_file(follow_symlinks=False):
                    mcdb_paths.append(entry.path)
    mcdb_paths.sort()

    available_folders: dict[str, bool] = {}
    for folder in FILE_SUBFOLDERS:
        folder_path = os.path.join(root, folder)
        available_folders[folder.lower()] = (
            os.path.isdir(folder_path)
            and not os.path.islink(folder_path)
            and not os.path.isjunction(folder_path)
        )

    mcdb_entries: list[McdbEntry] = []
    unreadable: list[str] = []
    total = len(mcdb_paths)
    for done, path in enumerate(mcdb_paths, 1):
        try:
            stat = os.stat(path)
        except FileNotFoundError:
            pass
        else:
            try:
                tree = ET.parse(path)
            except FileNotFoundError:
                pass
            except ET.ParseError:
                unreadable.append(path)
            else:
                entry = _entry_from_tree(
                    tree, path, stat.st_size, stat.st_mtime, root,
                    available_folders,
                )
                if entry is None:
                    unreadable.append(path)
                else:
                    mcdb_entries.append(entry)
        if done % _PROGRESS_EVERY == 0:
            _check_cancel(cancel)
            _report(progress, "fichas", done, total)
    if total == 0 or total % _PROGRESS_EVERY != 0:
        _report(progress, "fichas", total, total)
    _check_cancel(cancel)
    return mcdb_entries, unreadable


def _recent_files(folder: str, since: float) -> list[tuple[float, str]]:
    """Ficheros de medios de `folder` y sus subcarpetas con fecha posterior a `since`."""
    recent: list[tuple[float, str]] = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        recent.extend(_recent_files(entry.path, since))
                    elif not PROJECT_DB_RE.match(entry.name):
                        mtime = entry.stat(follow_symlinks=False).st_mtime
                        if mtime >= since:
                            recent.append((mtime, entry.path))
                except FileNotFoundError:
                    continue
    except FileNotFoundError:
        return []
    return recent


def is_being_written(root: str, now: float) -> bool:
    """Indica si algún fichero de medios de la caché ha cambiado hace un momento.

    Las bases de proyecto (`.prmdc2`) no cuentan: no son caché de medios.
    """
    def just_changed(mtime: float) -> bool:
        return abs(now - mtime) <= WRITING_WINDOW_S

    recent: list[tuple[float, str]] = []
    for name in (SUBFOLDER_DB,) + FILE_SUBFOLDERS:
        recent.extend(_recent_files(os.path.join(root, name), now - _OPEN_FILE_MAX_AGE_S))
    if any(just_changed(mtime) for mtime, _ in recent):
        return True
    recent.sort(reverse=True)
    for _, path in recent[:_OPEN_FILE_MAX_CHECKS]:
        try:
            if just_changed(os.stat(path).st_mtime):
                return True
        except FileNotFoundError:
            continue
    return False


def scan_cache(
    root: str,
    progress: Callable[[str, int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> CacheInventory:
    """Inventaría la caché de medios de `root` sin modificar nada."""
    if not os.path.isdir(root) or not any(
        os.path.isdir(os.path.join(root, name)) for name in (SUBFOLDER_DB,) + FILE_SUBFOLDERS
    ):
        raise CacheFolderError(
            f"No parece una carpeta de caché de medios de Premiere: {root}. "
            "Debe contener 'Media Cache' o 'Media Cache Files'."
        )

    _check_cancel(cancel)
    started = time.monotonic()
    root_abs = os.path.abspath(root)
    files, project_dbs = _scan_files(root_abs, progress, cancel)
    entries, unreadable = _scan_mcdb(root_abs, progress, cancel)
    return CacheInventory(
        root=root_abs,
        entries=entries,
        files=files,
        project_dbs=project_dbs,
        unreadable_mcdb=unreadable,
        elapsed_s=time.monotonic() - started,
    )
