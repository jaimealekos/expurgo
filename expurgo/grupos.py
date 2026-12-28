"""Grupos de ficheros de la caché: a qué proyecto o carpeta pertenece cada uno."""

import os

from expurgo.cache import CacheInventory, norm
from expurgo.fotos import Contents, Group, LiveFile
from expurgo.plan import ProjectInfo, Selection, build_plan, media_prefix

GROUP_ORPHANS = Group("special", "orphans", "Fichas huérfanas")
GROUP_UNREFERENCED = Group("special", "unreferenced", "Caché sin ficha")
GROUP_PROJECT_DBS = Group("special", "project_dbs", "Bases de proyectos no listados")


def _key(root: str, path: str) -> str:
    return norm(os.path.relpath(path, root))


def _stem(path: str) -> str:
    return os.path.splitext(os.path.basename(path))[0]


def _project_group(project: ProjectInfo) -> Group:
    return Group("project", project.path, _stem(project.path))


def _live_items(entry, inv: CacheInventory) -> list[str]:
    return [item for item in entry.items if item in inv.files]


def _project_indexes(
    projects: list[ProjectInfo],
) -> tuple[dict[str, list[ProjectInfo]], dict[str, list[ProjectInfo]]]:
    by_media: dict[str, list[ProjectInfo]] = {}
    by_stem: dict[str, list[ProjectInfo]] = {}
    for project in projects:
        for media_path in project.media:
            by_media.setdefault(media_path, []).append(project)
        by_stem.setdefault(_stem(project.path).lower(), []).append(project)
    return by_media, by_stem


def _folder_prefixes(
    inv: CacheInventory,
    by_media: dict[str, list[ProjectInfo]],
) -> dict[str, str]:
    prefixes: dict[str, str] = {}
    for entry in sorted(inv.entries, key=lambda item: item.mcdb_path):
        if not _live_items(entry, inv) or norm(entry.original_path) in by_media:
            continue
        prefix = media_prefix(entry.original_path)
        prefixes.setdefault(prefix.lower(), prefix)
    return prefixes


def _add_groups(
    groups_for: dict[str, set[Group]],
    live: dict[str, LiveFile],
    key: str,
    groups: list[Group],
) -> None:
    if key not in live:
        return
    groups_for.setdefault(key, set()).update(groups)


def _group_entries(
    inv: CacheInventory,
    live: dict[str, LiveFile],
    by_media: dict[str, list[ProjectInfo]],
    folder_prefixes: dict[str, str],
) -> tuple[dict[str, set[Group]], dict[str, set[str]]]:
    groups_for: dict[str, set[Group]] = {}
    originals_for: dict[str, set[str]] = {}
    for entry in inv.entries:
        live_items = _live_items(entry, inv)
        mcdb_key = _key(inv.root, entry.mcdb_path)
        if not live_items:
            _add_groups(groups_for, live, mcdb_key, [GROUP_ORPHANS])
            continue
        matching = by_media.get(norm(entry.original_path), ())
        if matching:
            entry_groups = [_project_group(project) for project in matching]
        else:
            prefix = folder_prefixes[media_prefix(entry.original_path).lower()]
            entry_groups = [Group("media_folder", prefix, prefix)]
        entry_keys = [mcdb_key] + [_key(inv.root, item) for item in live_items]
        if entry.original_path:
            live_keys = [key for key in entry_keys if key in live]
            if live_keys:
                originals_for.setdefault(entry.original_path, set()).update(live_keys)
        for key in entry_keys:
            _add_groups(groups_for, live, key, entry_groups)
    return groups_for, originals_for


def _group_project_dbs(
    inv: CacheInventory,
    live: dict[str, LiveFile],
    by_stem: dict[str, list[ProjectInfo]],
    groups_for: dict[str, set[Group]],
) -> None:
    for db in inv.project_dbs:
        matching = by_stem.get(db.name.lower(), ())
        if matching:
            db_groups = [_project_group(project) for project in matching]
        else:
            db_groups = [GROUP_PROJECT_DBS]
        for path in db.paths:
            _add_groups(groups_for, live, _key(inv.root, path), db_groups)


def _order_groups(groups_for: dict[str, set[Group]]) -> list[Group]:
    project_groups: set[Group] = set()
    folder_groups: set[Group] = set()
    special_groups: set[Group] = set()
    for bucket in groups_for.values():
        for group in bucket:
            if group.kind == "project":
                project_groups.add(group)
            elif group.kind == "media_folder":
                folder_groups.add(group)
            else:
                special_groups.add(group)
    ordered = sorted(
        project_groups, key=lambda group: (group.label.lower(), group.key)
    )
    ordered += sorted(
        folder_groups, key=lambda group: (group.label.lower(), group.key)
    )
    for special in (GROUP_ORPHANS, GROUP_UNREFERENCED, GROUP_PROJECT_DBS):
        if special in special_groups:
            ordered.append(special)
    return ordered


def describe(
    live: dict[str, LiveFile],
    inv: CacheInventory,
    projects: list[ProjectInfo],
) -> Contents:
    """Agrupa los ficheros vivos de la caché por proyecto, carpeta o especial."""
    by_media, by_stem = _project_indexes(projects)
    groups_for, originals_for = _group_entries(
        inv, live, by_media, _folder_prefixes(inv, by_media)
    )
    _group_project_dbs(inv, live, by_stem, groups_for)
    for key in live:
        if key not in groups_for:
            groups_for[key] = {GROUP_UNREFERENCED}
    ordered_groups = _order_groups(groups_for)
    index_by_group = {group: index for index, group in enumerate(ordered_groups)}
    membership = {
        key: tuple(sorted(index_by_group[group] for group in groups_for[key]))
        for key in live
    }
    originals = {
        original: tuple(sorted(keys))
        for original, keys in originals_for.items()
        if keys
    }
    return Contents(
        files=live,
        groups=ordered_groups,
        membership=membership,
        originals=originals,
    )


def kept_keys(
    inv: CacheInventory,
    projects: list[ProjectInfo],
    sel: Selection,
) -> frozenset[str]:
    """Claves que se conservan por proyectos o carpetas marcados."""
    plan = build_plan(inv, projects, sel)
    deleted_files = {norm(path) for path in plan.delete_files}
    deleted_mcdb = {norm(path) for path in plan.delete_mcdb}
    keys: set[str] = set()
    for entry in inv.entries:
        if norm(entry.mcdb_path) in deleted_mcdb:
            continue
        keys.add(_key(inv.root, entry.mcdb_path))
        for item in entry.items:
            if item in inv.files and norm(item) not in deleted_files:
                keys.add(_key(inv.root, item))
    for db in inv.project_dbs:
        for path in db.paths:
            if norm(path) not in deleted_files:
                keys.add(_key(inv.root, path))
    return frozenset(keys)


def subset(contents: Contents, keys: frozenset[str]) -> Contents:
    """Devuelve el contenido limitado a las claves indicadas."""
    files = {key: value for key, value in contents.files.items() if key in keys}
    used: set[int] = set()
    for key in files:
        used.update(contents.membership.get(key, ()))
    remap: dict[int, int] = {}
    groups: list[Group] = []
    for old_index, group in enumerate(contents.groups):
        if old_index in used:
            remap[old_index] = len(groups)
            groups.append(group)
    membership = {
        key: tuple(remap[index] for index in contents.membership.get(key, ()) if index in remap)
        for key in files
    }
    originals: dict[str, tuple[str, ...]] = {}
    for original, original_keys in contents.originals.items():
        remaining = tuple(key for key in original_keys if key in files)
        if remaining:
            originals[original] = remaining
    return Contents(
        files=files,
        groups=groups,
        membership=membership,
        originals=originals,
    )
