"""Recuperación de la caché a partir de una foto y deshacer de la operación."""

import hashlib
import json
import os
import shutil
import stat
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from expurgo import cache, fotos

MODE_EXACT = "exacta"
MODE_KEEP = "conservar"
MODE_PARTIAL = "parcial"
WORK_DIR = "_expurgo_recuperacion"
UNDO_DIR = "_expurgo_deshacer"

_JOURNAL = "operacion.json"
_DB_SUFFIXES = ("", "-wal", "-shm")


class RestoreError(Exception):
    """Operación de recuperación no válida o fallida."""


@dataclass(frozen=True)
class Diff:
    title: str
    mode: str
    remove: tuple[str, ...]
    add: tuple[str, ...]
    replace: tuple[str, ...]
    remove_bytes: int
    copy_bytes: int
    unchanged: int
    fingerprint: str


@dataclass(frozen=True)
class RestoreResult:
    removed: int
    added: int
    replaced: int
    copied_bytes: int
    elapsed_s: float


@dataclass(frozen=True)
class UndoInfo:
    title: str
    mode: str
    created: str
    files: int
    bytes: int


def _fingerprint(title: str, mode: str, remove: tuple[str, ...], add: tuple[str, ...],
                 replace: tuple[str, ...], live: dict[str, fotos.LiveFile],
                 photo_files: dict[str, fotos.LiveFile]) -> str:
    """Calcula la huella de una comparación a partir de sus listas y ficheros."""
    payload: list[str] = [title, mode]
    for action, keys in (("remove", remove), ("add", add), ("replace", replace)):
        payload.append(action)
        for key in sorted(keys):
            live_file = live.get(key)
            photo_file = photo_files.get(key)
            payload.extend([
                key,
                str(live_file.size) if live_file is not None else "-",
                str(live_file.mtime_ns) if live_file is not None else "-",
                str(photo_file.size) if photo_file is not None else "-",
                str(photo_file.mtime_ns) if photo_file is not None else "-",
            ])
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def compare(live: dict[str, fotos.LiveFile], title: str, photo: fotos.Contents, mode: str,
            keep_keys: frozenset[str] = frozenset(),
            group_ids: frozenset[int] = frozenset()) -> Diff:
    """Compara la caché viva con una foto sin tocar disco."""
    if mode not in (MODE_EXACT, MODE_KEEP, MODE_PARTIAL):
        raise RestoreError(f"Modo de recuperación desconocido: {mode!r}.")
    photo_files = photo.files
    keep = {cache.norm(key) for key in keep_keys}
    if mode == MODE_PARTIAL and not group_ids:
        raise RestoreError("La recuperación parcial necesita al menos un grupo elegido.")

    # Una base SQLite y sus compañeros son una unidad; el resto, de uno en uno.
    units: dict[str, set[str]] = {}
    for key in live.keys() | photo_files.keys():
        units.setdefault(fotos.db_base(key) or key, set()).add(key)

    remove: list[str] = []
    add: list[str] = []
    replace: list[str] = []
    unchanged = 0
    for members in units.values():
        live_keys = members & live.keys()
        photo_keys = members & photo_files.keys()
        same = {
            key for key in live_keys & photo_keys
            if fotos.same_content(live[key], photo_files[key])
        }
        if mode == MODE_PARTIAL and not any(
            index in group_ids
            for key in photo_keys
            for index in photo.membership.get(key, ())
        ):
            continue
        kept = mode == MODE_KEEP and not keep.isdisjoint(live_keys)
        if kept or same == members:
            unchanged += len(same)
            continue
        # Si algo de la unidad cambia, se sustituye entera, también lo igual:
        # deshacer la devuelve completa aunque Premiere la toque después.
        remove.extend(live_keys - photo_keys)
        add.extend(photo_keys - live_keys)
        replace.extend(live_keys & photo_keys)
    remove.sort()
    add.sort()
    replace.sort()
    remove_bytes = sum(live[key].size for key in remove)
    copy_bytes = sum(photo_files[key].size for key in add) + sum(
        photo_files[key].size for key in replace
    )
    fingerprint = _fingerprint(title, mode, tuple(remove), tuple(add), tuple(replace),
                              live, photo_files)
    return Diff(
        title=title,
        mode=mode,
        remove=tuple(remove),
        add=tuple(add),
        replace=tuple(replace),
        remove_bytes=remove_bytes,
        copy_bytes=copy_bytes,
        unchanged=unchanged,
        fingerprint=fingerprint,
    )


_MANAGED_LOWER = {name.lower() for name in fotos.MANAGED}


def _is_link(path: str) -> bool:
    long = fotos.long_path(path)
    return os.path.islink(long) or os.path.isjunction(long)


def _db_base_rel(rel: str) -> str:
    """Quita el sufijo -wal o -shm de una ruta relativa .prmdc2."""
    lowered = rel.lower()
    for suffix in ("-wal", "-shm"):
        if lowered.endswith(suffix):
            return rel[: -len(suffix)]
    return rel


def _companion_rank(rel: str) -> int:
    """Orden dentro de una unidad SQLite: base 0, -shm 1, -wal 2."""
    lowered = rel.lower()
    return 2 if lowered.endswith(".prmdc2-wal") else int(lowered.endswith(".prmdc2-shm"))


def _check_no_link_components(root: str, rels: list[str]) -> None:
    """Rechaza enlaces o uniones en cualquier componente entre la raíz y cada fichero."""
    components: set[str] = set()
    for rel in rels:
        parts = rel.split("\\")
        components.update("\\".join(parts[:end]) for end in range(1, len(parts) + 1))
    for rel in sorted(components):
        path = _rel_path(root, rel)
        if _is_link(path):
            raise RestoreError(
                f"Hay un enlace o unión en la caché: {path}. "
                "Sustitúyelo por una carpeta real antes de continuar."
            )


def _check_databases_unchanged(root: str, rels: list[str],
                               fresh: dict[str, fotos.LiveFile]) -> None:
    """Comprueba que nadie ha tocado durante la copia las bases que se van a mover.

    Un `-wal` aparecido entretanto quedaría junto a una base que no es la suya.
    """
    bases = {
        base: _db_base_rel(rel)
        for rel in rels if (base := fotos.db_base(cache.norm(rel))) is not None
    }
    for base, base_rel in bases.items():
        for suffix in _DB_SUFFIXES:
            expected = fresh.get(base + suffix)
            path = _rel_path(root, base_rel + suffix)
            try:
                info = os.stat(fotos.long_path(path))
                current = (info.st_size, info.st_mtime_ns)
            except FileNotFoundError:
                current = None
            except OSError as exc:
                raise RestoreError(f"No se pudo consultar {path}: {exc}.") from exc
            if current != (expected and (expected.size, expected.mtime_ns)):
                raise RestoreError(
                    f"La caché ha cambiado durante la copia: {path}. Compara otra vez."
                )


def _rel_path(root: str, rel: str) -> str:
    return os.path.join(root, *rel.split("\\"))


def _exists(path: str) -> bool:
    """Indica si la ruta existe; un fallo al mirarla no cuenta como ausencia."""
    try:
        os.lstat(fotos.long_path(path))
    except (FileNotFoundError, NotADirectoryError):
        return False
    return True


def _present(path: str) -> bool:
    """Como `_exists`, para quien debe recibir el fallo como RestoreError."""
    try:
        return _exists(path)
    except OSError as exc:
        raise RestoreError(
            f"No se pudo consultar {path}: {exc}. Revisa permisos en la carpeta de caché."
        ) from exc


def _ensure_parent(path: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(fotos.long_path(parent), exist_ok=True)


def _clear_readonly_and_retry(func, path: str, exc) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass
    func(path)


def _remove_tree(path: str) -> None:
    long = fotos.long_path(path)
    if not _exists(path):
        return
    if os.path.islink(long) or os.path.isjunction(long):
        if os.path.isdir(long):
            os.rmdir(long)
        else:
            os.unlink(long)
        return
    if os.path.isdir(long):
        shutil.rmtree(long, onexc=_clear_readonly_and_retry)
        return
    try:
        os.remove(long)
    except PermissionError:
        os.chmod(long, stat.S_IWRITE | stat.S_IREAD)
        os.remove(long)


def _trash_target(trash: str) -> str:
    candidate = trash
    number = 2
    while os.path.lexists(fotos.long_path(candidate)):
        try:
            _remove_tree(candidate)
        except OSError:
            pass
        if not os.path.lexists(fotos.long_path(candidate)):
            return candidate
        candidate = f"{trash}-{number}"
        number += 1
    return candidate


def _discard_folder(path: str, trash: str) -> None:
    """Aparta la carpeta a un nombre .borrar y la borra sin fallar si no puede."""
    if not _present(path):
        return
    target = _trash_target(trash)
    try:
        os.rename(fotos.long_path(path), fotos.long_path(target))
    except OSError as exc:
        raise RestoreError(
            f"No se pudo apartar la carpeta {path} para borrarla: {exc}. "
            "Revisa permisos en la carpeta de caché."
        ) from exc
    try:
        _remove_tree(target)
    except OSError:
        pass


def _clean_remnants(root: str) -> None:
    if not os.path.isdir(fotos.long_path(root)):
        return
    prefixes = (WORK_DIR + ".borrar", UNDO_DIR + ".borrar")
    try:
        with os.scandir(fotos.long_path(root)) as entries:
            names = [
                entry.name for entry in entries
                if any(entry.name.startswith(prefix) for prefix in prefixes)
            ]
    except OSError as exc:
        raise RestoreError(
            f"No se pudo leer la carpeta {root} para limpiar restos: {exc}."
        ) from exc
    for name in names:
        try:
            _remove_tree(os.path.join(root, name))
        except OSError:
            continue


def _check_folders_not_links(root: str) -> None:
    for name in (WORK_DIR, UNDO_DIR):
        path = os.path.join(root, name)
        if _present(path) and _is_link(path):
            raise RestoreError(
                f"La carpeta de trabajo es un enlace o unión: {path}. "
                "Sustitúyela por una carpeta real antes de continuar."
            )


def _load_journal(folder: str) -> dict:
    path = os.path.join(folder, _JOURNAL)
    try:
        with open(fotos.long_path(path), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RestoreError(
            f"No se pudo leer el diario de recuperación {path}: {exc}. "
            "Revisa la carpeta a mano; no se ha borrado nada."
        ) from exc
    if not isinstance(data, dict) or data.get("version") != 1:
        raise RestoreError(
            f"El diario de recuperación {path} no es válido. "
            "Revisa la carpeta a mano; no se ha borrado nada."
        )
    if data.get("state") not in ("moviendo", "completa"):
        raise RestoreError(
            f"El diario de recuperación {path} tiene un estado desconocido. "
            "Revisa la carpeta a mano; no se ha borrado nada."
        )
    for name in ("title", "mode", "created"):
        if not isinstance(data.get(name), str):
            raise RestoreError(
                f"El campo «{name}» del diario {path} no es texto. "
                "Revisa la carpeta a mano; no se ha borrado nada."
            )
    for name in ("displaced", "placed"):
        rels = data.get(name)
        if not isinstance(rels, list) or not all(isinstance(rel, str) for rel in rels):
            raise RestoreError(
                f"El campo «{name}» del diario {path} no es una lista de rutas. "
                "Revisa la carpeta a mano; no se ha borrado nada."
            )
        for rel in rels:
            try:
                fotos.check_rel(rel)
            except fotos.PhotoError as exc:
                raise RestoreError(
                    f"Ruta no válida en el diario {path}: {rel!r}. "
                    "Revisa la carpeta a mano; no se ha borrado nada."
                ) from exc
    _check_optional_fields(path, data)
    return data


def _check_optional_fields(path: str, data: dict) -> None:
    """Valida `absent` y `bases`, que un diario puede no llevar."""
    absent = data.get("absent", [])
    bases = data.get("bases", {})
    valid = isinstance(absent, list) and isinstance(bases, dict) and all(
        isinstance(value, list) and len(value) == 2
        and all(type(number) is int for number in value)
        for value in bases.values()
    )
    try:
        for rel in [*absent, *bases] if valid else []:
            fotos.check_rel(rel)
    except (fotos.PhotoError, TypeError, AttributeError):
        valid = False
    if not valid:
        raise RestoreError(
            f"Los campos «absent» o «bases» del diario {path} no son válidos. "
            "Revisa la carpeta a mano; no se ha borrado nada."
        )


def _write_journal(folder: str, data: dict) -> None:
    path = os.path.join(folder, _JOURNAL)
    temp = path + ".tmp"
    try:
        with open(fotos.long_path(temp), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, ensure_ascii=False, indent=2))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(fotos.long_path(temp), fotos.long_path(path))
    except OSError as exc:
        try:
            if os.path.lexists(fotos.long_path(temp)):
                os.remove(fotos.long_path(temp))
        except OSError:
            pass
        raise RestoreError(
            f"No se pudo escribir el diario {path}: {exc}. Revisa permisos y espacio."
        ) from exc
    except BaseException:
        try:
            if os.path.lexists(fotos.long_path(temp)):
                os.remove(fotos.long_path(temp))
        except OSError:
            pass
        raise


def _require_reachable(root: str, folder: str) -> None:
    """Exige que el disco siga ahí: sin él, todo parece no existir."""
    try:
        os.stat(fotos.long_path(root))
        os.stat(fotos.long_path(os.path.join(folder, _JOURNAL)))
    except OSError as exc:
        raise RestoreError(
            f"No se puede acceder a {folder}: {exc}. La caché puede estar a medias: "
            "vuelve a conectar el disco y analiza antes de abrir Premiere."
        ) from exc


def _move_over(source: str, target: str) -> None:
    """Mueve un fichero; sustituye lo que haya, aunque sea de solo lectura."""
    _ensure_parent(target)
    if _exists(target):
        long_target = fotos.long_path(target)
        if os.path.isdir(long_target) and not _is_link(target):
            os.rmdir(long_target)
        else:
            # Windows no deja reemplazar un fichero de solo lectura.
            os.chmod(long_target, stat.S_IWRITE | stat.S_IREAD)
    os.replace(fotos.long_path(source), fotos.long_path(target))


def _prepare_journal(root: str, folder: str, data: dict) -> set[str]:
    """Completa el diario antes de mover nada y devuelve las claves de `absent`.

    `absent`: lo traído de la foto que ya no está en ningún sitio; si reaparece
    más tarde es trabajo nuevo de Premiere. `bases`: tamaño y fecha de las bases
    guardadas en `previos`, para los diarios que no los llevan.
    """
    nuevos = os.path.join(folder, "nuevos")
    previos = os.path.join(folder, "previos")
    signed = {cache.norm(rel) for rel in data.get("bases", {})}
    unsigned = {}
    for rel in data["displaced"]:
        key = cache.norm(rel)
        path = _rel_path(previos, rel)
        if fotos.db_base(key) == key and key not in signed and _exists(path):
            info = os.stat(fotos.long_path(path))
            unsigned[rel] = [info.st_size, info.st_mtime_ns]
    known = {cache.norm(rel) for rel in data.get("absent", [])}
    found = [
        rel for rel in data["placed"]
        if cache.norm(rel) not in known
        and not _exists(_rel_path(nuevos, rel))
        and not _exists(_rel_path(root, rel))
    ]
    if found or unsigned:
        data["absent"] = data.get("absent", []) + found
        data["bases"] = {**data.get("bases", {}), **unsigned}
        _write_journal(folder, data)
    return known.union(cache.norm(rel) for rel in found)


def _check_base_unchanged(root: str, folder: str, rel: str, data: dict) -> None:
    """Exige que la base siga como cuando se apartó su `-wal`."""
    expected = {
        cache.norm(name): tuple(value) for name, value in data.get("bases", {}).items()
    }.get(cache.norm(rel))
    path = _rel_path(root, rel)
    try:
        info = os.stat(fotos.long_path(path))
        current = (info.st_size, info.st_mtime_ns)
    except FileNotFoundError:
        current = None
    if current is None or current != expected:
        raise RestoreError(
            f"La base {path} ha cambiado con la recuperación a medias y ya no encaja "
            f"con su fichero -wal, guardado en {os.path.join(folder, 'previos')}. "
            "No se han juntado para no estropearla. Revisa la carpeta a mano."
        )


def _return_unit(root: str, folder: str, base_rel: str, data: dict,
                 absent: set[str]) -> None:
    """Devuelve una base SQLite con sus compañeros, sin mezclar estados.

    SQLite borra un `-wal` que encuentra sin base y aplica el que encuentra a su
    lado. Por eso se retiran antes los compañeros que la base y se devuelve antes
    la base que los compañeros, y nada ajeno queda junto a la base devuelta.
    """
    nuevos = os.path.join(folder, "nuevos")
    previos = os.path.join(folder, "previos")
    displaced = {cache.norm(rel): rel for rel in data["displaced"]}
    placed = {cache.norm(rel) for rel in data["placed"]}
    rels = {
        suffix: displaced.get(cache.norm(base_rel + suffix), base_rel + suffix)
        for suffix in _DB_SUFFIXES
    }
    saved = {suffix: _exists(_rel_path(previos, rel)) for suffix, rel in rels.items()}

    def is_photo_file(suffix: str) -> bool:
        key = cache.norm(rels[suffix])
        original = key in displaced and not saved[suffix]
        return (
            key in placed and key not in absent and not original
            and not _exists(_rel_path(nuevos, rels[suffix]))
            and _exists(_rel_path(root, rels[suffix]))
        )

    if not any(saved.values()) and not any(map(is_photo_file, _DB_SUFFIXES)):
        # No llegó a moverse o ya se devolvió: lo que hay es lo vigente.
        return
    base_in_place = cache.norm(base_rel) in displaced and not saved[""]
    if base_in_place and not saved["-wal"]:
        # Solo falta el -shm, que SQLite rehace: si ya hay otro, manda ese.
        shm = _rel_path(previos, rels["-shm"])
        current = _rel_path(root, rels["-shm"])
        _move_over(shm, _rel_path(nuevos, rels["-shm"]) if _exists(current) else current)
        return
    if base_in_place:
        _check_base_unchanged(root, folder, rels[""], data)
    for suffix in ("-wal", "-shm") if base_in_place else ("-wal", "-shm", ""):
        path = _rel_path(root, rels[suffix])
        if _exists(path):
            _move_over(path, _rel_path(nuevos, rels[suffix]))
    for suffix in _DB_SUFFIXES:
        if saved[suffix]:
            _move_over(_rel_path(previos, rels[suffix]), _rel_path(root, rels[suffix]))


def _rollback_moves(root: str, folder: str, data: dict) -> None:
    """Devuelve los ficheros de la caché a su sitio; es idempotente."""
    nuevos = os.path.join(folder, "nuevos")
    previos = os.path.join(folder, "previos")
    placed = list(data["placed"])
    displaced = list(data["displaced"])
    _require_reachable(root, folder)
    _check_no_link_components(root, placed + displaced)
    absent = _prepare_journal(root, folder, data)
    units: dict[str, str] = {}
    for rel in displaced + placed:
        base = fotos.db_base(cache.norm(rel))
        if base is not None:
            units.setdefault(base, _db_base_rel(rel))
    for base_rel in units.values():
        _return_unit(root, folder, base_rel, data, absent)
    displaced_by_key = {cache.norm(rel): rel for rel in displaced}
    for rel in placed:
        key = cache.norm(rel)
        new_path = _rel_path(nuevos, rel)
        if fotos.db_base(key) is not None or key in absent or _exists(new_path):
            continue
        old_rel = displaced_by_key.get(key)
        if old_rel is not None and not _exists(_rel_path(previos, old_rel)):
            continue
        cache_path = _rel_path(root, rel)
        if _exists(cache_path):
            _move_over(cache_path, new_path)
    for rel in displaced:
        old_path = _rel_path(previos, rel)
        if fotos.db_base(cache.norm(rel)) is None and _exists(old_path):
            _move_over(old_path, _rel_path(root, rel))
    _require_reachable(root, folder)


def _remove_empty_peak_dirs(root: str) -> None:
    """Borra las carpetas vacías de Peak Files; lo que no se pueda leer se deja."""
    peak_folder = None
    try:
        with os.scandir(fotos.long_path(root)) as entries:
            for entry in entries:
                if entry.name.lower() == "peak files":
                    peak_folder = os.path.join(root, entry.name)
                    if entry.is_symlink() or entry.is_junction():
                        return
                    if entry.is_dir(follow_symlinks=False):
                        break
                    peak_folder = None
    except OSError:
        # La recuperación ya está hecha: no poder limpiar no es un fallo.
        return
    if peak_folder is None:
        return
    folders: list[str] = []
    pending = [peak_folder]
    while pending:
        current = pending.pop()
        try:
            children = list(os.scandir(fotos.long_path(current)))
        except OSError:
            continue
        for child in children:
            if child.is_symlink() or child.is_junction():
                continue
            try:
                info = child.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode):
                path = os.path.join(current, child.name)
                folders.append(path)
                pending.append(path)
    for folder in reversed(folders):
        try:
            os.rmdir(fotos.long_path(folder))
        except OSError:
            continue


def _finalize(root: str, folder: str) -> None:
    undo_folder = os.path.join(root, UNDO_DIR)
    if _present(undo_folder):
        if _is_link(undo_folder):
            raise RestoreError(
                f"La carpeta de deshacer es un enlace o unión: {undo_folder}."
            )
        try:
            _discard_folder(undo_folder, undo_folder + ".borrar")
        except RestoreError as exc:
            raise RestoreError(
                f"La recuperación ya está hecha, pero falta limpiar el deshacer anterior "
                f"{undo_folder}: {exc} Cierra los programas que lo usen y reintenta con recover_pending."
            ) from exc
    try:
        os.rename(fotos.long_path(folder), fotos.long_path(undo_folder))
    except OSError as exc:
        raise RestoreError(
            f"La recuperación ya está hecha, pero no se pudo renombrar {folder} a {undo_folder}: {exc}. "
            "Reintenta con recover_pending."
        ) from exc
    _remove_empty_peak_dirs(root)


def has_pending(cache_root: str) -> bool:
    """Indica si existe una recuperación pendiente en la caché."""
    root = os.path.abspath(cache_root)
    return _present(os.path.join(root, WORK_DIR))


def _check_managed_links(root: str) -> None:
    try:
        with os.scandir(fotos.long_path(root)) as entries:
            found = list(entries)
    except OSError as exc:
        raise RestoreError(f"No se pudo leer la carpeta de caché {root}: {exc}.") from exc
    for entry in found:
        if entry.name.lower() not in _MANAGED_LOWER:
            continue
        path = os.path.join(root, entry.name)
        if entry.is_symlink() or entry.is_junction() or _is_link(path):
            raise RestoreError(
                f"La carpeta gestionada es un enlace o unión: {path}. "
                "Los movimientos deben ser renombrados en el mismo volumen."
            )


class _MoveFailure(Exception):
    def __init__(self, path: str, cause: OSError) -> None:
        super().__init__(str(cause))
        self.path = path
        self.error = cause


def _finish_rollback(work: str) -> None:
    """Retira la carpeta de trabajo tras una vuelta atrás, si ya no guarda nada."""
    previos = os.path.join(work, "previos")
    files, _ = _count_tree(previos)
    if files:
        raise RestoreError(
            f"Quedan ficheros guardados en {previos} tras la vuelta atrás. "
            f"Se conserva {work}; revísala a mano."
        )
    try:
        _discard_folder(work, work + ".borrar")
    except RestoreError as exc:
        raise RestoreError(
            f"La caché ha vuelto a su estado anterior, pero la carpeta {work} está "
            "bloqueada y sigue pendiente. Cierra los programas que la usen y reintenta "
            f"con recover_pending. {exc}"
        ) from exc


def _check_restore_start(root: str, cache_root: str) -> None:
    if not os.path.isdir(fotos.long_path(root)):
        raise RestoreError(f"La carpeta de caché no existe: {cache_root}. Revisa la ruta.")
    _check_folders_not_links(root)
    if has_pending(root):
        raise RestoreError(
            f"Hay una recuperación pendiente en {root}. Ejecuta recover_pending antes."
        )
    _check_managed_links(root)
    _clean_remnants(root)


def _verify_snapshot(root: str, contents: fotos.Contents, diff: Diff) -> dict[str, fotos.LiveFile]:
    message = "La caché ha cambiado desde la comparación. Compara otra vez."
    fresh = fotos.walk_cache(root)
    for key in diff.add:
        if key in fresh:
            raise RestoreError(message)
    moved = set(diff.remove + diff.replace)
    units = {fotos.db_base(key) for key in moved.union(diff.add)} - {None}
    if any(fotos.db_base(key) in units and key not in moved for key in fresh):
        # Un `-wal` nacido después se mezclaría con la base de la foto.
        raise RestoreError(message)
    expected = _fingerprint(diff.title, diff.mode, diff.remove, diff.add, diff.replace,
                            fresh, contents.files)
    if expected != diff.fingerprint:
        raise RestoreError(message)
    return fresh


def _check_space(root: str, diff: Diff) -> None:
    try:
        free = shutil.disk_usage(root).free
    except OSError as exc:
        raise RestoreError(f"No se pudo comprobar el espacio en {root}: {exc}.") from exc
    needed = diff.copy_bytes + fotos.SPACE_MARGIN
    if needed > free:
        missing = f"{(needed - free) / (1024 ** 3):.2f}".replace(".", ",")
        raise RestoreError(
            f"No hay espacio suficiente en {root}: faltan {missing} GB. "
            "Libera espacio antes de recuperar."
        )


def _clean_work(work: str) -> None:
    try:
        _remove_tree(work)
    except OSError:
        pass


def _prepare_work(work: str, photo: fotos.PhotoSummary, contents: fotos.Contents,
                  copy_keys: tuple[str, ...], diff: Diff,
                  progress: fotos.Progress | None, cancel: threading.Event | None) -> int:
    nuevos = os.path.join(work, "nuevos")
    total_progress = sum(contents.files[key].size + fotos.FILE_WEIGHT for key in copy_keys)
    tracker = fotos.ProgressTracker(progress, total_progress)
    copied = 0
    current = work
    try:
        os.makedirs(fotos.long_path(nuevos), exist_ok=True)
        for key in copy_keys:
            photo_file = contents.files[key]
            source = _rel_path(os.path.join(photo.folder, "cache"), photo_file.rel)
            target = _rel_path(nuevos, photo_file.rel)
            current = target
            _ensure_parent(target)
            written = fotos.copy_file(source, target, photo_file.mtime_ns, cancel)
            if written != photo_file.size:
                raise RestoreError(
                    f"Se copiaron {written} bytes de «{photo_file.rel}» pero el inventario "
                    f"indica {photo_file.size}. Vuelve a comparar y actualizar la foto."
                )
            copied += written
            tracker.add(photo_file.size + fotos.FILE_WEIGHT)
        tracker.finish()
        if copied != diff.copy_bytes:
            raise RestoreError(
                f"Se copiaron {copied} bytes pero la comparación esperaba {diff.copy_bytes}. "
                "Vuelve a comparar."
            )
    except (cache.AnalysisCancelled, fotos.PhotoError, RestoreError):
        _clean_work(work)
        raise
    except OSError as exc:
        _clean_work(work)
        raise RestoreError(
            f"No se pudo preparar la recuperación en «{current}»: {exc}. "
            "Revisa permisos y espacio."
        ) from exc
    except Exception:
        _clean_work(work)
        raise
    return copied


def _write_initial_journal(work: str, diff: Diff, displaced: list[str],
                           placed: list[str], fresh: dict[str, fotos.LiveFile]) -> dict:
    created = datetime.now().astimezone().isoformat(timespec="seconds")
    data = {
        "version": 1, "state": "moviendo", "title": diff.title, "mode": diff.mode,
        "created": created, "displaced": displaced, "placed": placed,
        "bases": {
            rel: [fresh[key].size, fresh[key].mtime_ns]
            for rel in displaced if fotos.db_base(key := cache.norm(rel)) == key
        },
    }
    try:
        _write_journal(work, data)
    except Exception:
        _clean_work(work)
        raise
    return data


def _apply_moves(root: str, work: str, displaced: list[str], placed: list[str]) -> None:
    previos = os.path.join(work, "previos")
    nuevos = os.path.join(work, "nuevos")
    current = ""
    try:
        for rel in displaced:
            current = rel
            source = _rel_path(root, rel)
            target = _rel_path(previos, rel)
            _ensure_parent(target)
            os.replace(fotos.long_path(source), fotos.long_path(target))
        for rel in placed:
            current = rel
            source = _rel_path(nuevos, rel)
            target = _rel_path(root, rel)
            if _exists(target):
                raise FileExistsError(
                    f"El destino ya existe: {target}. Premiere ha creado el fichero "
                    "durante la copia; no se sobrescribe."
                )
            _ensure_parent(target)
            os.replace(fotos.long_path(source), fotos.long_path(target))
    except OSError as exc:
        raise _MoveFailure(current, exc) from exc


def _rollback_or_error(root: str, work: str, data: dict, reason: str) -> None:
    try:
        _rollback_moves(root, work, data)
    except OSError as exc:
        path = exc.filename or work
        raise RestoreError(
            f"{reason}. Además falló la vuelta atrás en «{path}»: {exc}. "
            f"Se conserva {work} para reintentar."
        ) from exc
    except RestoreError as exc:
        raise RestoreError(
            f"{reason}. Además falló la vuelta atrás: {exc} "
            f"Se conserva {work} para reintentar."
        ) from exc
    try:
        _finish_rollback(work)
    except RestoreError as exc:
        raise RestoreError(f"{reason} {exc}") from exc
    raise RestoreError(reason + " La caché ha vuelto a su estado anterior.")


def _move_and_complete(root: str, work: str, data: dict) -> None:
    try:
        _apply_moves(root, work, data["displaced"], data["placed"])
    except _MoveFailure as failure:
        _rollback_or_error(
            root, work, data,
            f"No se pudo mover «{failure.path}»: {failure.error}.",
        )
    try:
        # `data` sigue en «moviendo»: si esto falla, la vuelta atrás lo reescribe.
        _write_journal(work, {**data, "state": "completa"})
    except Exception as exc:
        _rollback_or_error(
            root, work, data,
            f"No se pudo escribir el diario de recuperación en «{work}»: {exc}.",
        )


def restore(cache_root: str, photo: fotos.PhotoSummary, contents: fotos.Contents, diff: Diff,
            progress: fotos.Progress | None = None,
            cancel: threading.Event | None = None,
            check: Callable[[], None] | None = None) -> RestoreResult:
    """Lleva la caché al estado de la foto según el diff, con vuelta atrás segura."""
    started = time.monotonic()
    root = os.path.abspath(cache_root)
    _check_restore_start(root, cache_root)
    if not diff.remove and not diff.add and not diff.replace:
        return RestoreResult(0, 0, 0, 0, 0.0)
    fresh = _verify_snapshot(root, contents, diff)
    copy_keys = diff.add + diff.replace
    fotos.check_files(photo, contents, copy_keys)
    _check_space(root, diff)
    displaced_rels = [fresh[key].rel for key in diff.remove + diff.replace]
    placed_rels = [contents.files[key].rel for key in copy_keys]
    # Un corte nunca debe dejar un -wal sin su base: SQLite lo borraría.
    displaced_rels.sort(key=_companion_rank, reverse=True)
    placed_rels.sort(key=_companion_rank)
    _check_no_link_components(root, displaced_rels + placed_rels)
    work = os.path.join(root, WORK_DIR)
    copied = _prepare_work(work, photo, contents, copy_keys, diff, progress, cancel)
    if cancel is not None and cancel.is_set():
        _clean_work(work)
        raise cache.AnalysisCancelled("Copia cancelada")
    try:
        _check_no_link_components(root, displaced_rels + placed_rels)
        if check is not None:
            check()
        _check_databases_unchanged(root, displaced_rels + placed_rels, fresh)
    except BaseException:
        _clean_work(work)
        raise
    data = _write_initial_journal(work, diff, displaced_rels, placed_rels, fresh)
    _move_and_complete(root, work, data)
    _finalize(root, work)
    return RestoreResult(
        removed=len(diff.remove), added=len(diff.add), replaced=len(diff.replace),
        copied_bytes=copied, elapsed_s=time.monotonic() - started,
    )


def _recover_without_journal(work: str) -> str:
    previos = os.path.join(work, "previos")
    files, _ = _count_tree(previos)
    if files:
        raise RestoreError(
            f"La recuperación pendiente {work} no tiene diario pero {previos} contiene "
            "ficheros. Revísala a mano; no se ha borrado nada."
        )
    _discard_folder(work, work + ".borrar")
    return "Recuperación interrumpida antes de tocar la caché: descartada."


def recover_pending(cache_root: str) -> str:
    """Termina o deshace una recuperación interrumpida; devuelve el mensaje."""
    root = os.path.abspath(cache_root)
    _check_folders_not_links(root)
    _clean_remnants(root)
    work = os.path.join(root, WORK_DIR)
    if not _present(work):
        return ""
    if _is_link(work) or not os.path.isdir(fotos.long_path(work)):
        raise RestoreError(f"La carpeta de trabajo {work} no es válida. Revísala a mano.")
    journal_path = os.path.join(work, _JOURNAL)
    try:
        os.stat(fotos.long_path(journal_path), follow_symlinks=False)
    except FileNotFoundError:
        return _recover_without_journal(work)
    except OSError as exc:
        raise RestoreError(
            f"No se pudo comprobar el diario {journal_path}: {exc}. "
            "Revisa la carpeta a mano; no se ha borrado nada."
        ) from exc
    data = _load_journal(work)
    if data["state"] == "moviendo":
        try:
            _rollback_moves(root, work, data)
        except OSError as exc:
            path = exc.filename or work
            raise RestoreError(
                f"No se pudo completar la vuelta atrás en «{path}»: {exc}. "
                "Reintenta recover_pending."
            ) from exc
        except RestoreError as exc:
            raise RestoreError(
                f"No se pudo completar la vuelta atrás: {exc} Reintenta recover_pending."
            ) from exc
        _finish_rollback(work)
        return "Recuperación interrumpida: la caché ha vuelto a su estado anterior."
    _finalize(root, work)
    return "Recuperación terminada tras una interrupción."


def _count_tree(path: str) -> tuple[int, int]:
    files = 0
    total = 0
    try:
        info = os.stat(fotos.long_path(path), follow_symlinks=False)
    except FileNotFoundError:
        return 0, 0
    except OSError as exc:
        raise RestoreError(f"No se pudo consultar {path}: {exc}.") from exc
    if stat.S_ISLNK(info.st_mode) or _is_link(path) or not stat.S_ISDIR(info.st_mode):
        return 0, 0
    pending = [path]
    while pending:
        current = pending.pop()
        try:
            entries = list(os.scandir(fotos.long_path(current)))
        except OSError as exc:
            raise RestoreError(f"No se pudo leer {current}: {exc}.") from exc
        for entry in entries:
            if entry.is_symlink() or entry.is_junction():
                continue
            child = os.path.join(current, entry.name)
            try:
                child_info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise RestoreError(f"No se pudo consultar {child}: {exc}.") from exc
            if stat.S_ISDIR(child_info.st_mode):
                pending.append(child)
            elif stat.S_ISREG(child_info.st_mode):
                files += 1
                total += child_info.st_size
    return files, total


def undo_info(cache_root: str) -> UndoInfo | None:
    """Devuelve información del deshacer disponible, o None si no hay."""
    root = os.path.abspath(cache_root)
    _check_folders_not_links(root)
    undo_folder = os.path.join(root, UNDO_DIR)
    if not _present(undo_folder):
        return None
    if _is_link(undo_folder):
        raise RestoreError(f"La carpeta de deshacer es un enlace o unión: {undo_folder}.")
    if not os.path.isdir(fotos.long_path(undo_folder)):
        raise RestoreError(f"La carpeta de deshacer no es válida: {undo_folder}.")
    data = _load_journal(undo_folder)
    files, total = _count_tree(os.path.join(undo_folder, "previos"))
    return UndoInfo(
        title=data["title"],
        mode=data["mode"],
        created=data["created"],
        files=files,
        bytes=total,
    )


def undo(cache_root: str) -> None:
    """Deshace la última recuperación conservando lo creado después."""
    root = os.path.abspath(cache_root)
    _check_folders_not_links(root)
    if has_pending(root):
        raise RestoreError(
            f"Hay una recuperación pendiente en {root}. Termínala antes de deshacer."
        )
    _clean_remnants(root)
    undo_folder = os.path.join(root, UNDO_DIR)
    if not _present(undo_folder):
        raise RestoreError(f"No hay ninguna recuperación que deshacer en {root}.")
    if _is_link(undo_folder):
        raise RestoreError(f"La carpeta de deshacer es un enlace o unión: {undo_folder}.")
    if not os.path.isdir(fotos.long_path(undo_folder)):
        raise RestoreError(f"La carpeta de deshacer no es válida: {undo_folder}.")
    data = _load_journal(undo_folder)
    data["state"] = "moviendo"
    _write_journal(undo_folder, data)
    work = os.path.join(root, WORK_DIR)
    try:
        os.rename(fotos.long_path(undo_folder), fotos.long_path(work))
    except OSError as exc:
        raise RestoreError(
            f"No se pudo renombrar {undo_folder} a {work}: {exc}. "
            "Reintenta deshacer."
        ) from exc
    try:
        _rollback_moves(root, work, data)
    except OSError as exc:
        path = exc.filename or work
        raise RestoreError(
            f"No se pudo deshacer la recuperación en «{path}»: {exc}. "
            "Reintenta con recover_pending."
        ) from exc
    _finish_rollback(work)


def discard_undo(cache_root: str) -> None:
    """Descarta el deshacer disponible sin tocar la caché."""
    root = os.path.abspath(cache_root)
    _check_folders_not_links(root)
    undo_folder = os.path.join(root, UNDO_DIR)
    if not _present(undo_folder):
        return
    if _is_link(undo_folder):
        raise RestoreError(f"La carpeta de deshacer es un enlace o unión: {undo_folder}.")
    _discard_folder(undo_folder, undo_folder + ".borrar")
