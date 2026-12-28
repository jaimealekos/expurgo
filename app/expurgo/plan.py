"""Plan de conservación y purga de una caché de medios de Premiere."""

import hashlib
import os
from collections import deque
from dataclasses import asdict, dataclass, field

from expurgo.cache import CacheFile, CacheInventory, McdbEntry, ProjectDb, norm

GROUP_DEPTH = 2
SECONDS_PER_DAY = 86400
NO_ORIGINAL_PREFIX = "(sin ruta original)"
GROUP_MEDIA = "Medios sin proyecto"
GROUP_SPECIAL = "Especiales"
STATUS_KEEP = "keep"
STATUS_PURGE = "purge"
STATUS_SHARED = "shared"
STATUS_ALWAYS = "always"
STATUS_MISSING = "missing"
STATUS_ERROR = "error"
MAX_NOTE_NAMES = 3
NOTE_RETAINED = "La retiene otra caché conservada (carpeta de medios o ficha enlazada)"


@dataclass(frozen=True)
class ProjectInfo:
    path: str
    media: frozenset[str]
    exists: bool
    error: str = ""


@dataclass(frozen=True)
class Selection:
    keep_projects: frozenset[str]
    keep_prefixes: tuple[str, ...]
    unreferenced_min_age_days: int
    now: float


@dataclass
class Row:
    kind: str
    key: str
    label: str
    group: str
    keep: bool
    bytes: int
    media_count: int
    status: str
    note: str = ""
    updated: float = 0.0
    freed_bytes: int = 0
    map_keep_bytes: int = 0
    map_purge_bytes: int = 0


@dataclass
class Plan:
    delete_files: list[str]
    delete_mcdb: list[str]
    keep_bytes: int
    purge_bytes: int
    orphan_mcdb: int
    total_bytes: int
    rows: list[Row]
    peak_days: list[tuple[str, int]]
    fingerprint: str
    blockers: list[str] = field(default_factory=list)
    mcdb_files: dict[str, tuple[str, ...]] = field(default_factory=dict)


def media_prefix(original_path: str) -> str:
    """Devuelve la unidad y hasta GROUP_DEPTH carpetas de una ruta original."""
    if not original_path:
        return NO_ORIGINAL_PREFIX
    drive, rest = os.path.splitdrive(original_path)
    parts = [part for part in rest.replace("/", os.sep).split(os.sep) if part]
    folders = parts[:-1][:GROUP_DEPTH]
    return os.path.join(drive + os.sep, *folders)


def _with_trailing_sep(path: str) -> str:
    normalized = norm(path)
    if not normalized.endswith(os.sep):
        normalized += os.sep
    return normalized


def _kept_prefixes(sel: Selection) -> list[str]:
    return [_with_trailing_sep(prefix) for prefix in sel.keep_prefixes]


def _live_items(entry: McdbEntry, files: dict[str, CacheFile]) -> list[str]:
    return [item for item in entry.items if item in files]


def _project_stem(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0].lower()


def _original_norms(entries: list[McdbEntry]) -> list[str]:
    return [
        norm(entry.original_path) if entry.original_path else ""
        for entry in entries
    ]


def _original_index(
    entries: list[McdbEntry],
    original_norms: list[str],
) -> dict[str, list[int]]:
    index: dict[str, list[int]] = {}
    for entry_index, entry in enumerate(entries):
        if entry.original_path:
            index.setdefault(original_norms[entry_index], []).append(entry_index)
    return index


def _dbs_by_name(project_dbs: list[ProjectDb]) -> dict[str, list[ProjectDb]]:
    by_name: dict[str, list[ProjectDb]] = {}
    for db in project_dbs:
        by_name.setdefault(db.name.lower(), []).append(db)
    return by_name


def _active_projects(projects: list[ProjectInfo], sel: Selection) -> list[ProjectInfo]:
    return [
        project
        for project in projects
        if norm(project.path) in sel.keep_projects
        and project.exists
        and not project.error
    ]


def _project_blockers(projects: list[ProjectInfo], sel: Selection) -> list[str]:
    blockers: list[str] = []
    listed = {norm(project.path) for project in projects}
    for project in projects:
        if norm(project.path) not in sel.keep_projects:
            continue
        if not project.exists:
            blockers.append(
                f"El proyecto marcado {project.path} no existe en disco. "
                "Vuelve a conectar el disco o quita la marca para poder purgar."
            )
        elif project.error:
            blockers.append(
                f"No se pudo leer el proyecto marcado {project.path}: "
                f"{project.error}. Vuelve a conectar el disco o quita la marca "
                "para poder purgar."
            )
    for key in sorted(sel.keep_projects):
        if key not in listed:
            blockers.append(
                f"El proyecto marcado {key} no está en la lista de proyectos. "
                "Vuelve a conectar el disco o quita la marca para poder purgar."
            )
    return blockers


def _unreadable_blockers(inv: CacheInventory, sel: Selection) -> list[str]:
    """Una ficha ilegible puede ser la de un medio marcado."""
    if not inv.unreadable_mcdb or not (sel.keep_projects or sel.keep_prefixes):
        return []
    return [
        f"No se puede leer la ficha {path}: puede ser de algo que quieres "
        "conservar. Bórrala a mano (Premiere la rehace) y analiza otra vez."
        for path in inv.unreadable_mcdb
    ]


def _unreferenced_guard_reason(inv: CacheInventory) -> str:
    if inv.unreadable_mcdb:
        return (
            "No se purga la caché sin ficha: hay "
            f"{len(inv.unreadable_mcdb)} ficha(s) ilegible(s)"
        )
    if inv.files and not inv.entries:
        return (
            "No se purga la caché sin ficha: "
            "no hay ninguna ficha legible en la caché"
        )
    return ""


def _conserved_media(active_projects: list[ProjectInfo]) -> set[str]:
    media: set[str] = set()
    for project in active_projects:
        media.update(project.media)
    return media


def _entry_is_conserved(
    original_path: str,
    media: set[str],
    prefixes: list[str],
) -> bool:
    normalized = norm(original_path) if original_path else ""
    if normalized in media:
        return True
    # La clave de la fila cubre lo que no tiene ruta o unidad; la ruta completa,
    # las carpetas marcadas más hondas que la fila.
    row_key = _with_trailing_sep(media_prefix(original_path))
    return any(
        normalized.startswith(prefix) or row_key.startswith(prefix)
        for prefix in prefixes
    )


def _conserved_indices(
    entries: list[McdbEntry],
    live_items: list[list[str]],
    orphan_indices: set[int],
    media: set[str],
    prefixes: list[str],
) -> set[int]:
    conserved = {
        index
        for index in range(len(entries))
        if index not in orphan_indices
        and _entry_is_conserved(entries[index].original_path, media, prefixes)
    }
    file_to_entries: dict[str, list[int]] = {}
    for index, items in enumerate(live_items):
        for item in items:
            file_to_entries.setdefault(item, []).append(index)

    pending = deque(conserved)
    seen_files: set[str] = set()
    while pending:
        index = pending.popleft()
        for item in live_items[index]:
            if item in seen_files:
                continue
            seen_files.add(item)
            for other in file_to_entries.get(item, ()):
                if other in conserved:
                    continue
                conserved.add(other)
                pending.append(other)
    return conserved


def _peak_days(inv: CacheInventory) -> list[tuple[str, int]]:
    peak_root = os.path.join(inv.root, "Peak Files")
    prefix = _with_trailing_sep(peak_root)
    totals: dict[str, int] = {}
    for cache_file in inv.files.values():
        if not norm(cache_file.path).startswith(prefix):
            continue
        relative = os.path.relpath(cache_file.path, peak_root)
        parts = relative.split(os.sep)
        if len(parts) < 2:
            continue
        day = parts[0]
        totals[day] = totals.get(day, 0) + cache_file.size
    return sorted(totals.items())


def _project_rows(
    inv: CacheInventory,
    projects: list[ProjectInfo],
    sel: Selection,
    live_items: list[list[str]],
    size_by_path: dict[str, int],
    by_original: dict[str, list[int]],
    dbs_by_name: dict[str, list[ProjectDb]],
) -> list[tuple[Row, set[str]]]:
    entries: list[tuple[Row, set[str]]] = []
    for project in projects:
        is_kept = norm(project.path) in sel.keep_projects
        file_paths: set[str] = set()
        originals: set[str] = set()
        updated = 0.0
        for media_path in project.media:
            for index in by_original.get(media_path, ()):
                entry = inv.entries[index]
                originals.add(entry.original_path)
                for item in live_items[index]:
                    cache_file = inv.files[item]
                    file_paths.add(cache_file.path)
                    updated = max(updated, cache_file.mtime)
        total = sum(size_by_path[path] for path in file_paths)
        name = os.path.splitext(os.path.basename(project.path))[0]
        for db in dbs_by_name.get(name.lower(), ()):
            total += db.size
            updated = max(updated, db.mtime)
            # La base cuenta como una unidad: su primera ruta la representa.
            file_paths.add(db.paths[0])
        if not project.exists:
            status, note = STATUS_MISSING, "Proyecto no encontrado en disco"
        elif project.error:
            status, note = STATUS_ERROR, project.error
        else:
            status, note = (STATUS_KEEP if is_kept else STATUS_PURGE), ""
        entries.append(
            (
                Row(
                    kind="project",
                    key=project.path,
                    label=name,
                    group=os.path.basename(os.path.dirname(project.path)),
                    keep=is_kept,
                    bytes=total,
                    media_count=len(originals),
                    status=status,
                    note=note,
                    updated=updated,
                ),
                file_paths,
            )
        )
    entries.sort(
        key=lambda pair: (pair[0].group.lower(), pair[0].label.lower())
    )
    return entries


def _media_folder_rows(
    inv: CacheInventory,
    projects: list[ProjectInfo],
    orphan_indices: set[int],
    live_items: list[list[str]],
    kept_prefixes: list[str],
    size_by_path: dict[str, int],
    original_norms: list[str],
) -> list[tuple[Row, set[str]]]:
    all_media: set[str] = set()
    for project in projects:
        all_media.update(project.media)
    candidates = [
        (index, entry)
        for index, entry in enumerate(inv.entries)
        if index not in orphan_indices and original_norms[index] not in all_media
    ]
    candidates.sort(key=lambda pair: pair[1].mcdb_path)

    groups: dict[str, dict] = {}
    for index, entry in candidates:
        prefix = media_prefix(entry.original_path)
        group = groups.setdefault(prefix.lower(), {"prefix": prefix, "indices": []})
        group["indices"].append(index)

    entries: list[tuple[Row, set[str]]] = []
    for group in groups.values():
        prefix = group["prefix"]
        file_paths: set[str] = set()
        originals: set[str] = set()
        updated = 0.0
        for index in group["indices"]:
            entry = inv.entries[index]
            originals.add(entry.original_path)
            for item in live_items[index]:
                cache_file = inv.files[item]
                file_paths.add(cache_file.path)
                updated = max(updated, cache_file.mtime)
        total = sum(size_by_path[path] for path in file_paths)
        normalized = _with_trailing_sep(prefix)
        is_kept = any(normalized.startswith(item) for item in kept_prefixes)
        entries.append(
            (
                Row(
                    kind="media_folder",
                    key=prefix,
                    label=prefix,
                    group=GROUP_MEDIA,
                    keep=is_kept,
                    bytes=total,
                    media_count=len(originals),
                    status=STATUS_KEEP if is_kept else STATUS_PURGE,
                    updated=updated,
                ),
                file_paths,
            )
        )
    entries.sort(
        key=lambda pair: (-pair[0].bytes, pair[0].label.lower())
    )
    return entries


def _entry_delete_sets(
    inv: CacheInventory,
    live_items: list[list[str]],
    orphan_indices: set[int],
    conserved: set[int],
) -> tuple[set[str], set[str]]:
    delete_files: set[str] = set()
    delete_mcdb: set[str] = set()
    for index in orphan_indices:
        delete_mcdb.add(inv.entries[index].mcdb_path)
    for index, entry in enumerate(inv.entries):
        if index in orphan_indices or index in conserved:
            continue
        for item in live_items[index]:
            delete_files.add(inv.files[item].path)
        # Puede describir ficheros que ahora no se ven: la ficha se queda.
        if not entry.missing_folder and not entry.external_file:
            delete_mcdb.add(entry.mcdb_path)
    return delete_files, delete_mcdb


def _apply_unreferenced(
    inv: CacheInventory,
    live_items: list[list[str]],
    sel: Selection,
    delete_files: set[str],
) -> tuple[list[CacheFile], int]:
    referenced: set[str] = set()
    for items in live_items:
        referenced.update(items)
    purged: list[CacheFile] = []
    kept = 0
    threshold = sel.unreferenced_min_age_days * SECONDS_PER_DAY
    for key, cache_file in inv.files.items():
        if key in referenced:
            continue
        if sel.now - cache_file.mtime > threshold:
            delete_files.add(cache_file.path)
            purged.append(cache_file)
        else:
            kept += 1
    return purged, kept


def _apply_project_dbs(
    inv: CacheInventory,
    active_projects: list[ProjectInfo],
    delete_files: set[str],
) -> list[ProjectDb]:
    active_names = {_project_stem(project.path) for project in active_projects}
    purged: list[ProjectDb] = []
    for db in inv.project_dbs:
        if db.name.lower() in active_names:
            continue
        purged.append(db)
        for path in db.paths:
            delete_files.add(path)
    return purged


def _totals(
    inv: CacheInventory,
    delete_files: set[str],
    delete_mcdb: set[str],
    purged_dbs: list[ProjectDb],
    size_by_path: dict[str, int],
) -> tuple[int, int, int]:
    total_bytes = (
        sum(cache_file.size for cache_file in inv.files.values())
        + sum(db.size for db in inv.project_dbs)
        + sum(entry.mcdb_size for entry in inv.entries)
    )
    db_paths = {path for db in inv.project_dbs for path in db.paths}
    deleted_cache_paths = delete_files - db_paths
    purge_bytes = sum(size_by_path[path] for path in deleted_cache_paths)
    purge_bytes += sum(db.size for db in purged_dbs)
    mcdb_sizes = {entry.mcdb_path: entry.mcdb_size for entry in inv.entries}
    purge_bytes += sum(mcdb_sizes[path] for path in delete_mcdb)
    return total_bytes, purge_bytes, total_bytes - purge_bytes


def _fingerprint(delete_files: list[str], delete_mcdb: list[str]) -> str:
    source = "\n".join(delete_files + ["--"] + delete_mcdb)
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def _special_rows(
    inv: CacheInventory,
    projects: list[ProjectInfo],
    orphan_indices: set[int],
    sel: Selection,
    unreferenced_purged: list[CacheFile],
    unreferenced_kept: int,
    unreferenced_guard: str,
) -> list[Row]:
    listed_names = {_project_stem(project.path) for project in projects}
    unlisted_dbs = [
        db for db in inv.project_dbs if db.name.lower() not in listed_names
    ]
    return [
        Row(
            kind="orphans",
            key="orphans",
            label="Fichas huérfanas (su caché ya no existe)",
            group=GROUP_SPECIAL,
            keep=False,
            bytes=sum(inv.entries[index].mcdb_size for index in orphan_indices),
            media_count=len(orphan_indices),
            status=STATUS_ALWAYS,
            updated=max(
                (inv.entries[index].mcdb_mtime for index in orphan_indices),
                default=0.0,
            ),
        ),
        Row(
            kind="unreferenced",
            key="unreferenced",
            label="Caché sin ficha",
            group=GROUP_SPECIAL,
            keep=False,
            bytes=sum(cache_file.size for cache_file in unreferenced_purged),
            media_count=len(unreferenced_purged),
            status=STATUS_PURGE,
            note=(
                unreferenced_guard
                if unreferenced_guard
                else (
                    f"{unreferenced_kept} de menos de "
                    f"{sel.unreferenced_min_age_days} días se conservan"
                )
            ),
            updated=max(
                (cache_file.mtime for cache_file in unreferenced_purged),
                default=0.0,
            ),
        ),
        Row(
            kind="project_dbs",
            key="project_dbs",
            label="Bases de proyectos no listados",
            group=GROUP_SPECIAL,
            keep=False,
            bytes=sum(db.size for db in unlisted_dbs),
            media_count=len(unlisted_dbs),
            status=STATUS_PURGE,
            updated=max((db.mtime for db in unlisted_dbs), default=0.0),
        ),
    ]


def _shared_row_name(row: Row) -> str:
    if row.kind == "project":
        return f"{row.label} ({row.group})"
    return row.label


def _shared_note(common_keep_rows: list[Row]) -> str:
    if not common_keep_rows:
        return NOTE_RETAINED
    names = [_shared_row_name(row) for row in common_keep_rows]
    note = f"La usan también: {', '.join(names[:MAX_NOTE_NAMES])}"
    hidden = len(names) - MAX_NOTE_NAMES
    return f"{note} y {hidden} más" if hidden > 0 else note


def _set_freed_bytes(
    pairs: list[tuple[Row, set[str]]], delete_files: set[str], sizes: dict[str, int]
) -> None:
    for row, files in pairs:
        row.freed_bytes = sum(sizes[path] for path in files if path in delete_files)
        if row.status == STATUS_PURGE and row.bytes > 0 and row.freed_bytes == 0:
            row.status = STATUS_SHARED


def _set_map_bytes(
    pairs: list[tuple[Row, set[str]]], delete_files: set[str], sizes: dict[str, int]
) -> None:
    """Asigna cada fichero a una sola fila; las conservadas eligen primero."""
    assigned: set[str] = set()
    for row, files in sorted(pairs, key=lambda pair: pair[0].status != STATUS_KEEP):
        for path in files - assigned:
            if path in delete_files:
                row.map_purge_bytes += sizes[path]
            else:
                row.map_keep_bytes += sizes[path]
        assigned |= files


def _set_shared_notes(pairs: list[tuple[Row, set[str]]]) -> None:
    kept = [(row, files) for row, files in pairs if row.status == STATUS_KEEP]
    for row, files in pairs:
        if row.status == STATUS_SHARED or (
            row.status == STATUS_PURGE and row.freed_bytes < row.bytes
        ):
            row.note = _shared_note(
                [other for other, theirs in kept if not files.isdisjoint(theirs)]
            )


def _apply_shared_cache(
    pairs: list[tuple[Row, set[str]]],
    special_rows: list[Row],
    delete_files: set[str],
    sizes: dict[str, int],
) -> None:
    """Completa en las filas lo que se libera de verdad y con quién se comparte."""
    for row in special_rows:
        row.freed_bytes = row.map_purge_bytes = row.bytes
    _set_freed_bytes(pairs, delete_files, sizes)
    _set_map_bytes(pairs, delete_files, sizes)
    _set_shared_notes(pairs)


def build_plan(inv: CacheInventory, projects: list[ProjectInfo], sel: Selection) -> Plan:
    """Decide qué se conserva y qué se purga sin tocar el disco."""
    live_items = [_live_items(entry, inv.files) for entry in inv.entries]
    orphan_indices = {
        index
        for index, items in enumerate(live_items)
        if not items
        and not inv.entries[index].missing_folder
        and not inv.entries[index].external_file
    }
    original_norms = _original_norms(inv.entries)
    prefixes = _kept_prefixes(sel)
    active_projects = _active_projects(projects, sel)
    conserved = _conserved_indices(
        inv.entries,
        live_items,
        orphan_indices,
        _conserved_media(active_projects),
        prefixes,
    )
    delete_files, delete_mcdb = _entry_delete_sets(
        inv, live_items, orphan_indices, conserved
    )
    unreferenced_guard = _unreferenced_guard_reason(inv)
    if unreferenced_guard:
        unreferenced_purged, unreferenced_kept = [], 0
    else:
        unreferenced_purged, unreferenced_kept = _apply_unreferenced(
            inv, live_items, sel, delete_files
        )
    purged_dbs = _apply_project_dbs(inv, active_projects, delete_files)
    delete_file_list = sorted(delete_files)
    delete_mcdb_list = sorted(delete_mcdb)
    mcdb_files = {
        entry.mcdb_path: tuple(
            inv.files[item].path for item in live_items[index]
        )
        for index, entry in enumerate(inv.entries)
    }
    size_by_path = {
        cache_file.path: cache_file.size for cache_file in inv.files.values()
    }
    total_bytes, purge_bytes, keep_bytes = _totals(
        inv, delete_files, delete_mcdb, purged_dbs, size_by_path
    )
    by_original = _original_index(inv.entries, original_norms)
    dbs_by_name = _dbs_by_name(inv.project_dbs)
    project_rows = _project_rows(
        inv,
        projects,
        sel,
        live_items,
        size_by_path,
        by_original,
        dbs_by_name,
    )
    media_rows = _media_folder_rows(
        inv,
        projects,
        orphan_indices,
        live_items,
        prefixes,
        size_by_path,
        original_norms,
    )
    special_rows = _special_rows(
        inv,
        projects,
        orphan_indices,
        sel,
        unreferenced_purged,
        unreferenced_kept,
        unreferenced_guard,
    )
    pairs = project_rows + media_rows
    sizes_by_token = dict(size_by_path)
    sizes_by_token.update((db.paths[0], db.size) for db in inv.project_dbs)
    _apply_shared_cache(pairs, special_rows, delete_files, sizes_by_token)
    return Plan(
        delete_files=delete_file_list,
        delete_mcdb=delete_mcdb_list,
        keep_bytes=keep_bytes,
        purge_bytes=purge_bytes,
        orphan_mcdb=len(orphan_indices),
        total_bytes=total_bytes,
        rows=[row for row, _ in pairs] + special_rows,
        peak_days=_peak_days(inv),
        fingerprint=_fingerprint(delete_file_list, delete_mcdb_list),
        blockers=_project_blockers(projects, sel) + _unreadable_blockers(inv, sel),
        mcdb_files=mcdb_files,
    )


def plan_to_dict(plan: Plan) -> dict:
    """Convierte un plan en un dict apto para JSON, sin listas de rutas."""
    return {
        "keep_bytes": plan.keep_bytes,
        "purge_bytes": plan.purge_bytes,
        "total_bytes": plan.total_bytes,
        "orphan_mcdb": plan.orphan_mcdb,
        "delete_files_count": len(plan.delete_files),
        "delete_mcdb_count": len(plan.delete_mcdb),
        "fingerprint": plan.fingerprint,
        "peak_days": [[day, total] for day, total in plan.peak_days],
        "rows": [asdict(row) for row in plan.rows],
        "blockers": plan.blockers,
    }
