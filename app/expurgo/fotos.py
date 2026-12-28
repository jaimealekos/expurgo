"""Fotos de la caché de medios: guardar, leer, actualizar y borrar copias."""

import json
import os
import secrets
import shutil
import stat
import threading
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable, Iterable

from expurgo import cache

MANAGED: tuple[str, ...] = (cache.SUBFOLDER_DB,) + cache.FILE_SUBFOLDERS
MTIME_TOLERANCE_NS = 2_000_000_000
SPACE_MARGIN = 256 * 1024 * 1024
FILE_WEIGHT = 65536
KIND_FULL = "completa"
KIND_CLEAN = "limpia"

_COPY_BLOCK = 8 * 1024 * 1024
_BAD_NAME_CHARS = set('<>:"/\\|?*')
_MANAGED_LOWER = {name.lower() for name in MANAGED}


class PhotoError(Exception):
    """Operación de foto no válida o fallida."""


Progress = Callable[[int, int], None]


@dataclass(frozen=True)
class LiveFile:
    rel: str
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class Group:
    kind: str
    key: str
    label: str


@dataclass
class Contents:
    """Qué se fotografía, o qué contiene una foto."""
    files: dict[str, LiveFile]
    groups: list[Group]
    membership: dict[str, tuple[int, ...]]
    originals: dict[str, tuple[str, ...]]


@dataclass(frozen=True)
class PhotoSummary:
    title: str
    folder: str
    created: str
    updated: str
    kind: str
    note: str
    cache_root: str
    files: int
    bytes: int
    linked_bytes: int
    error: str


def long_path(path: str) -> str:
    """Devuelve la ruta absoluta con prefijo `\\\\?\\` para rutas largas."""
    if path.startswith("\\\\?\\"):
        return path
    absolute = os.path.abspath(path)
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def _has_control(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def check_rel(rel: str) -> None:
    """Valida una ruta relativa de caché; si no es válida lanza PhotoError."""
    if not isinstance(rel, str) or not rel:
        raise PhotoError(f"Ruta de caché no válida: {rel!r}. Debe indicar un fichero dentro de {', '.join(MANAGED)}.")
    if _has_control(rel):
        raise PhotoError(f"Ruta de caché no válida: {rel!r}. No puede contener caracteres de control.")
    if "/" in rel or ":" in rel or rel.startswith("\\") or os.path.splitdrive(rel)[0]:
        raise PhotoError(f"Ruta de caché no válida: {rel!r}. Debe ser relativa, con '\\', sin unidad, sin ':' y sin separadores iniciales.")
    parts = rel.split("\\")
    if len(parts) < 2 or any(
        part in ("", ".", "..") or part.endswith(".") or part.endswith(" ") for part in parts
    ):
        raise PhotoError(f"Ruta de caché no válida: {rel!r}. Debe tener al menos dos componentes y ninguno puede ser '.', '..' ni acabar en punto o espacio.")
    if parts[0].lower() not in _MANAGED_LOWER:
        raise PhotoError(f"Ruta de caché no válida: {rel!r}. El primer componente debe ser una de: {', '.join(MANAGED)}.")


def same_content(a: LiveFile, b: LiveFile) -> bool:
    """Indica si dos ficheros tienen el mismo tamaño y fecha (con tolerancia)."""
    return a.size == b.size and abs(a.mtime_ns - b.mtime_ns) <= MTIME_TOLERANCE_NS


def _is_link(path: str) -> bool:
    long = long_path(path)
    return os.path.islink(long) or os.path.isjunction(long)


def db_base(key: str) -> str | None:
    """Devuelve la clave base de la unidad SQLite a la que pertenece `key`."""
    for suffix in ("-wal", "-shm"):
        if key.endswith(".prmdc2" + suffix):
            return key[: -len(suffix)]
    if key.endswith(".prmdc2"):
        return key
    return None


def _walk_error(path: str, exc: OSError) -> PhotoError:
    return PhotoError(f"No se pudo recorrer la caché en {path}: {exc}. Revisa permisos y conexión.")


def _scan_folder(path: str) -> list[os.DirEntry]:
    """Entradas de una carpeta de la caché; vacía si ha desaparecido."""
    try:
        with os.scandir(long_path(path)) as entries:
            return list(entries)
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise _walk_error(path, exc) from exc


def _walk_managed(folder: str, name: str, files: dict[str, LiveFile]) -> None:
    stack: list[tuple[str, list[str]]] = [(folder, [name])]
    while stack:
        current, parts = stack.pop()
        for child in _scan_folder(current):
            if child.is_symlink() or child.is_junction():
                continue
            path = os.path.join(current, child.name)
            try:
                info = child.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError as exc:
                raise _walk_error(path, exc) from exc
            name_parts = parts + [child.name]
            if stat.S_ISDIR(info.st_mode):
                stack.append((path, name_parts))
            elif stat.S_ISREG(info.st_mode):
                rel = "\\".join(name_parts)
                files[cache.norm(rel)] = LiveFile(rel=rel, size=info.st_size, mtime_ns=info.st_mtime_ns)


def walk_cache(root: str) -> dict[str, LiveFile]:
    """Recorre solo las carpetas gestionadas de la caché y devuelve sus ficheros."""
    root_abs = os.path.abspath(root)
    if not os.path.isdir(long_path(root_abs)):
        raise PhotoError(f"La carpeta de caché no existe: {root}. Revisa la ruta indicada.")

    by_lower: dict[str, os.DirEntry] = {}
    for entry in _scan_folder(root_abs):
        by_lower.setdefault(entry.name.lower(), entry)

    files: dict[str, LiveFile] = {}
    for managed in MANAGED:
        entry = by_lower.get(managed.lower())
        if entry is None:
            continue
        folder = os.path.join(root_abs, entry.name)
        if entry.is_symlink() or entry.is_junction() or _is_link(folder):
            raise PhotoError(f"La carpeta gestionada es un enlace o unión: {folder}. Sustitúyela por una carpeta real.")
        if entry.is_dir(follow_symlinks=False):
            _walk_managed(folder, entry.name, files)
    return files


def copy_file(source: str, target: str, mtime_ns: int, cancel: threading.Event | None = None) -> int:
    """Copia un fichero de forma atómica a `target`, sin sobrescribir si existe."""
    long_source = long_path(source)
    long_target = long_path(target)
    parent = os.path.dirname(os.path.abspath(target))
    if not parent:
        raise PhotoError(f"No se puede copiar a «{target}»: falta la carpeta de destino.")
    temp = os.path.join(parent, f".expurgo-{secrets.token_hex(8)}.tmp")
    long_temp = long_path(temp)
    created = False
    try:
        if os.path.lexists(long_target):
            raise PhotoError(f"El destino ya existe y no se sobrescribe: {target}.")
        os.makedirs(long_path(parent), exist_ok=True)
        written = 0
        with open(long_source, "rb") as origin:
            destination = open(long_temp, "xb")
            created = True
            with destination:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise cache.AnalysisCancelled("Copia cancelada")
                    block = origin.read(_COPY_BLOCK)
                    if not block:
                        break
                    destination.write(block)
                    written += len(block)
                destination.flush()
                os.fsync(destination.fileno())
        os.utime(long_temp, ns=(mtime_ns, mtime_ns))
        if os.path.lexists(long_target):
            raise PhotoError(f"El destino ya existe y no se sobrescribe: {target}.")
        os.replace(long_temp, long_target)
        return written
    except BaseException as exc:
        if created:
            try:
                if os.path.lexists(long_temp):
                    os.remove(long_temp)
            except OSError:
                pass
        if isinstance(exc, OSError):
            raise PhotoError(f"No se pudo copiar «{source}» a «{target}»: {exc}. Revisa permisos y espacio.") from exc
        raise


def photo_title(name: str, day: date) -> str:
    """Construye el título de una foto con la fecha y valida el nombre."""
    stripped = name.strip() if isinstance(name, str) else ""
    if not stripped:
        raise PhotoError("El nombre de la foto no puede estar vacío.")
    if len(stripped) > 80:
        raise PhotoError(f"El nombre de la foto no puede pasar de 80 caracteres: {stripped!r}.")
    if _has_control(stripped) or any(ch in _BAD_NAME_CHARS for ch in stripped):
        raise PhotoError(f"El nombre de la foto contiene caracteres no permitidos: {stripped!r}.")
    if stripped.endswith("."):
        raise PhotoError(f"El nombre de la foto no puede acabar en punto: {stripped!r}.")
    return f"{day:%Y.%m.%d} - {stripped}"


def _rel_path(root: str, rel: str) -> str:
    return os.path.join(root, *rel.split("\\"))


def _check_title(title: str) -> None:
    if (not isinstance(title, str) or not title or title in (".", "..")
            or "/" in title or "\\" in title or os.path.splitdrive(title)[0]):
        raise PhotoError(f"Título de foto no válido: {title!r}. Usa solo el nombre de la carpeta de la foto.")


def _inventory_data(contents: Contents) -> dict:
    return {
        "version": 1,
        "files": {
            key: {"rel": live.rel, "size": live.size, "mtime_ns": live.mtime_ns}
            for key, live in contents.files.items()
        },
        "groups": [
            {"kind": group.kind, "key": group.key, "label": group.label}
            for group in contents.groups
        ],
        "membership": {key: list(indices) for key, indices in contents.membership.items()},
        "originals": {original: list(keys) for original, keys in contents.originals.items()},
    }


def _write_json(path: str, data: dict) -> None:
    with open(long_path(path), "w", encoding="utf-8") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, indent=2))
        handle.flush()
        os.fsync(handle.fileno())


def _write_json_atomic(path: str, data: dict) -> None:
    temp = path + ".tmp"
    try:
        _write_json(temp, data)
        os.replace(long_path(temp), long_path(path))
    except BaseException:
        try:
            if os.path.lexists(long_path(temp)):
                os.remove(long_path(temp))
        except OSError:
            pass
        raise


def _bad_summary(folder: str, title: str, message: str) -> PhotoSummary:
    return PhotoSummary(
        title=title, folder=folder, created="", updated="", kind="", note="",
        cache_root="", files=0, bytes=0, linked_bytes=0, error=message,
    )


def _summary_from_folder(folder: str, title: str) -> PhotoSummary:
    path = os.path.join(folder, "foto.json")
    try:
        with open(long_path(path), encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        return _bad_summary(folder, title, f"No se pudo leer foto.json: {exc}.")
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        return _bad_summary(folder, title, f"foto.json ilegible: {exc}.")
    if not isinstance(data, dict):
        return _bad_summary(folder, title, "foto.json no contiene un objeto JSON.")
    if data.get("version") != 1:
        return _bad_summary(folder, title, f"Versión de foto desconocida: {data.get('version')!r}.")
    string_fields = ("created", "updated", "kind", "note", "cache_root")
    for name in string_fields:
        if not isinstance(data.get(name), str):
            return _bad_summary(folder, title, f"El campo «{name}» de foto.json no es texto.")
    for name in ("files", "bytes", "linked_bytes"):
        if type(data.get(name)) is not int or data[name] < 0:
            return _bad_summary(folder, title, f"El campo «{name}» de foto.json no es un entero válido.")
    if not os.path.isfile(long_path(os.path.join(folder, "inventario.json"))):
        return _bad_summary(folder, title, "Falta inventario.json.")
    if not os.path.isdir(long_path(os.path.join(folder, "cache"))):
        return _bad_summary(folder, title, "Falta la carpeta cache.")
    return PhotoSummary(
        title=title,
        folder=folder,
        created=data["created"],
        updated=data["updated"],
        kind=data["kind"],
        note=data["note"],
        cache_root=data["cache_root"],
        files=data["files"],
        bytes=data["bytes"],
        linked_bytes=data["linked_bytes"],
        error="",
    )


def list_photos(archive: str) -> list[PhotoSummary]:
    """Lista las fotos válidas del archivo (más recientes primero) y luego las dañadas."""
    archive_abs = os.path.abspath(archive)
    try:
        if not os.path.isdir(long_path(archive_abs)):
            return []
        with os.scandir(long_path(archive_abs)) as entries:
            names = sorted(
                entry.name for entry in entries
                if entry.name and not entry.name.startswith(".creando-")
            )
        valid: list[PhotoSummary] = []
        broken: list[PhotoSummary] = []
        for name in names:
            folder = os.path.join(archive_abs, name)
            if not os.path.isfile(long_path(os.path.join(folder, "foto.json"))):
                continue
            summary = _summary_from_folder(folder, name)
            if summary.error:
                broken.append(summary)
            else:
                valid.append(summary)
    except OSError as exc:
        raise PhotoError(
            f"No se pudo leer el archivo de fotos {archive_abs}: {exc}. "
            "Revisa permisos y conexión."
        ) from exc
    valid.sort(key=lambda item: item.created, reverse=True)
    return valid + broken


def get_photo(archive: str, title: str) -> PhotoSummary:
    """Devuelve la foto indicada por título; falla si no existe o está dañada."""
    _check_title(title)
    target = title.lower()
    found = next((item for item in list_photos(archive) if item.title.lower() == target), None)
    if found is None:
        raise PhotoError(f"La foto «{title}» no existe en {archive}. Revisa el título.")
    if found.error:
        raise PhotoError(f"La foto «{found.title}» no se puede usar: {found.error}")
    return found


def _read_inventory(photo: PhotoSummary) -> dict:
    path = os.path.join(photo.folder, "inventario.json")
    try:
        with open(long_path(path), encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise PhotoError(f"No se pudo leer inventario.json de «{photo.title}»: {exc}.") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise PhotoError(f"inventario.json de «{photo.title}» ilegible: {exc}.") from exc
    if not isinstance(data, dict) or data.get("version") != 1:
        raise PhotoError(f"inventario.json de «{photo.title}» tiene una versión desconocida.")
    return data


def _parse_files(raw_files: object, title: str) -> dict[str, LiveFile]:
    if not isinstance(raw_files, dict):
        raise PhotoError(f"inventario.json de «{title}» no tiene un mapa de ficheros válido.")
    files: dict[str, LiveFile] = {}
    for key, raw in raw_files.items():
        if not isinstance(key, str) or not isinstance(raw, dict):
            raise PhotoError(f"Entrada de fichero no válida en «{title}»: {key!r}.")
        rel, size, mtime_ns = raw.get("rel"), raw.get("size"), raw.get("mtime_ns")
        if not isinstance(rel, str):
            raise PhotoError(f"Ruta no válida en el inventario de «{title}»: {rel!r}.")
        check_rel(rel)
        if key != cache.norm(rel):
            raise PhotoError(f"La clave {key!r} no corresponde a la ruta {rel!r} en «{title}».")
        if type(size) is not int or size < 0 or type(mtime_ns) is not int:
            raise PhotoError(f"Tamaño o fecha no válidos para {rel!r} en «{title}».")
        files[key] = LiveFile(rel=rel, size=size, mtime_ns=mtime_ns)
    return files


def _parse_groups(raw_groups: object, title: str) -> list[Group]:
    if not isinstance(raw_groups, list):
        raise PhotoError(f"inventario.json de «{title}» no tiene grupos válidos.")
    groups: list[Group] = []
    for raw in raw_groups:
        if not isinstance(raw, dict):
            raise PhotoError(f"Grupo no válido en el inventario de «{title}».")
        kind, key, label = raw.get("kind"), raw.get("key"), raw.get("label")
        if not all(isinstance(value, str) for value in (kind, key, label)):
            raise PhotoError(f"Grupo con campos no válidos en «{title}».")
        groups.append(Group(kind=kind, key=key, label=label))
    return groups


def _parse_membership(raw_membership: object, files: dict[str, LiveFile], group_count: int,
                      title: str) -> dict[str, tuple[int, ...]]:
    if not isinstance(raw_membership, dict):
        raise PhotoError(f"inventario.json de «{title}» no tiene pertenencia válida.")
    membership: dict[str, tuple[int, ...]] = {}
    for key, indices in raw_membership.items():
        if not isinstance(key, str) or key not in files or not isinstance(indices, list):
            raise PhotoError(f"Pertenencia no válida para {key!r} en «{title}».")
        for index in indices:
            if type(index) is not int or not 0 <= index < group_count:
                raise PhotoError(f"Índice de grupo fuera de rango en «{title}»: {index!r}.")
        membership[key] = tuple(indices)
    return membership


def _parse_originals(raw_originals: object, files: dict[str, LiveFile],
                     title: str) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw_originals, dict):
        raise PhotoError(f"inventario.json de «{title}» no tiene medios originales válidos.")
    originals: dict[str, tuple[str, ...]] = {}
    for original, keys in raw_originals.items():
        if not isinstance(original, str) or not isinstance(keys, list):
            raise PhotoError(f"Medio original no válido en «{title}»: {original!r}.")
        for key in keys:
            if not isinstance(key, str) or key not in files:
                raise PhotoError(f"Clave de medio original no válida en «{title}»: {key!r}.")
        originals[original] = tuple(keys)
    return originals


def load_contents(photo: PhotoSummary) -> Contents:
    """Lee y valida inventario.json de una foto."""
    data = _read_inventory(photo)
    files = _parse_files(data.get("files"), photo.title)
    groups = _parse_groups(data.get("groups"), photo.title)
    membership = _parse_membership(data.get("membership"), files, len(groups), photo.title)
    originals = _parse_originals(data.get("originals"), files, photo.title)
    return Contents(files=files, groups=groups, membership=membership, originals=originals)


def _check_stored_files(folder: str, title: str, contents: Contents, keys: Iterable[str]) -> None:
    """Comprueba que las claves indicadas están en `folder` con su tamaño."""
    failures: list[str] = []
    for key in keys:
        live = contents.files.get(key)
        if live is None:
            failures.append(str(key))
            continue
        path = _rel_path(os.path.join(folder, "cache"), live.rel)
        try:
            if not os.path.isfile(long_path(path)) or os.path.getsize(long_path(path)) != live.size:
                failures.append(live.rel)
        except OSError:
            failures.append(live.rel)
    if failures:
        shown = ", ".join(failures[:5])
        raise PhotoError(
            f"{len(failures)} ficheros de «{title}» faltan o tienen otro tamaño: {shown}. "
            "Vuelve a analizar la caché y actualiza la foto; si se repite, crea una nueva."
        )


def check_files(photo: PhotoSummary, contents: Contents, keys: Iterable[str]) -> None:
    """Comprueba que los ficheros indicados existen en la foto con su tamaño."""
    _check_stored_files(photo.folder, photo.title, contents, keys)


def _format_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{value:.1f}".replace(".", ",") + f" {unit}"
        value /= 1024


def _subfolder_table(files: dict[str, LiveFile]) -> list[str]:
    subfolders: dict[str, list[int]] = {}
    for live in files.values():
        bucket = subfolders.setdefault(live.rel.split("\\")[0], [0, 0])
        bucket[0] += 1
        bucket[1] += live.size
    lines = ["## Por subcarpeta", "", "| Subcarpeta | Ficheros | Tamaño |", "| --- | ---: | ---: |"]
    for name in sorted(subfolders, key=str.lower):
        count, size = subfolders[name]
        lines.append(f"| {name} | {count} | {_format_size(size)} |")
    return lines


def _group_totals(contents: Contents) -> list[tuple[int, int, int]]:
    """Por cada grupo: medios originales, ficheros y bytes."""
    group_count = len(contents.groups)
    group_files = [0] * group_count
    group_bytes = [0] * group_count
    group_media = [0] * group_count
    for key, live in contents.files.items():
        for index in set(contents.membership.get(key, ())):
            if 0 <= index < group_count:
                group_files[index] += 1
                group_bytes[index] += live.size
    for keys in contents.originals.values():
        touched = {index for key in keys for index in contents.membership.get(key, ())}
        for index in touched:
            if 0 <= index < group_count:
                group_media[index] += 1
    return list(zip(group_media, group_files, group_bytes))


def _group_section(heading: str, kind: str, empty: str, groups: list[Group],
                   totals: list[tuple[int, int, int]]) -> list[str]:
    lines = [f"## {heading}", ""]
    for group, (media, files, size) in zip(groups, totals):
        if group.kind == kind:
            lines.append(
                f"- **{group.label}** — `{group.key}` — {media} medios, "
                f"{files} ficheros, {_format_size(size)}"
            )
    if len(lines) == 2:
        lines.append(empty)
    return lines


def _render_description(title: str, created: str, updated: str, kind: str, note: str,
                        cache_root: str, contents: Contents) -> str:
    total_bytes = sum(live.size for live in contents.files.values())
    totals = _group_totals(contents)
    lines = [
        f"# {title}",
        "",
        f"- **Fecha:** {created}" + (f" (actualizada {updated})" if updated else ""),
        f"- **Tipo:** {kind}",
        f"- **Nota:** {note or '(sin nota)'}",
        f"- **Caché de origen:** {cache_root}",
        f"- **Total:** {len(contents.files)} ficheros, {_format_size(total_bytes)}",
        "",
        *_subfolder_table(contents.files),
        "",
        *_group_section("Proyectos", "project", "(ninguno)", contents.groups, totals),
        "",
        *_group_section("Carpetas de medios", "media_folder", "(ninguna)", contents.groups, totals),
        "",
        "Nota: los proyectos pueden compartir medios; los tamaños por proyecto no se suman.",
        "",
    ]
    return "\n".join(lines)


def _clear_readonly_and_retry(func, path: str, exc) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    except OSError:
        pass
    func(path)


def _remove_tree(path: str) -> None:
    long = long_path(path)
    if not os.path.lexists(long):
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


def _clean_creating(archive_abs: str) -> None:
    with os.scandir(long_path(archive_abs)) as entries:
        leftovers = [entry.name for entry in entries if entry.name.startswith(".creando-")]
    for name in leftovers:
        try:
            _remove_tree(os.path.join(archive_abs, name))
        except OSError:
            continue


def settle_updates(archive: str) -> bool:
    """Termina o descarta las actualizaciones a medias; dice si había alguna.

    Se llama con el archivo reservado. La foto que no se pueda arreglar se deja
    como está: solo estorba a quien la use, no a las demás.
    """
    archive_abs = os.path.abspath(archive)
    if not os.path.isdir(long_path(archive_abs)):
        return False
    settled = False
    for photo in list_photos(archive_abs):
        if not is_updating(photo.folder):
            continue
        try:
            _finish_update(photo.folder)
        except PhotoError:
            continue
        settled = True
    return settled


def is_updating(folder: str) -> bool:
    """Dice si la foto tiene una actualización sin terminar."""
    return os.path.lexists(long_path(os.path.join(folder, ".actualizando")))


def _check_archive(archive: str, cache_root: str) -> None:
    archive_real = cache.norm(os.path.realpath(os.path.abspath(archive)))
    cache_real = cache.norm(os.path.realpath(os.path.abspath(cache_root)))
    inside = False
    if archive_real == cache_real:
        inside = True
    else:
        try:
            inside = cache.norm(os.path.commonpath([archive_real, cache_real])) == cache_real
        except ValueError:
            inside = False
    if inside:
        raise PhotoError(
            f"El archivo de fotos no puede estar dentro de la carpeta de caché: {archive}. "
            "Elige una carpeta de archivo fuera de la caché."
        )


def _check_space(archive_abs: str, bytes_to_copy: int) -> None:
    needed = bytes_to_copy + SPACE_MARGIN
    try:
        free = shutil.disk_usage(archive_abs).free
    except OSError as exc:
        raise PhotoError(
            f"No se pudo consultar el espacio libre de {archive_abs}: {exc}. Revisa la ruta y los permisos."
        ) from exc
    if needed > free:
        missing = f"{(needed - free) / (1024 ** 3):.2f}".replace(".", ",")
        raise PhotoError(
            f"No hay espacio suficiente en {archive_abs}: faltan {missing} GB. "
            "Libera espacio o elige otro archivo de fotos."
        )


def _copy_one(cache_root: str, live: LiveFile, target: str, cancel: threading.Event | None) -> None:
    source = _rel_path(cache_root, live.rel)
    message = f"La caché ha cambiado durante la copia: {live.rel}. Vuelve a analizar."
    try:
        before = os.stat(long_path(source))
    except OSError as exc:
        raise PhotoError(message) from exc
    if before.st_size != live.size or before.st_mtime_ns != live.mtime_ns:
        raise PhotoError(message)
    written = copy_file(source, target, live.mtime_ns, cancel)
    if written != live.size:
        raise PhotoError(message)
    try:
        after = os.stat(long_path(source))
    except OSError as exc:
        raise PhotoError(message) from exc
    if after.st_size != live.size or after.st_mtime_ns != live.mtime_ns:
        raise PhotoError(message)


class ProgressTracker:
    """Acumula lo hecho y avisa a `progress` como mucho cada 1 % del total y al final."""

    def __init__(self, progress: Progress | None, total: int) -> None:
        self._progress = progress
        self._total = total
        self._done = 0
        self._last = -1

    def add(self, amount: int) -> None:
        self._done += amount
        if self._progress is None:
            return
        if self._last < 0 or self._done - self._last >= self._total / 100 or self._done >= self._total:
            self._last = self._done
            self._progress(self._done, self._total)

    def finish(self) -> None:
        if self._progress is not None and self._last != self._done:
            self._last = self._done
            self._progress(self._done, self._total)


def _ensure_parent(path: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(long_path(parent), exist_ok=True)


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise cache.AnalysisCancelled("Copia cancelada")


def _link_sources(archive_abs: str, contents: Contents) -> dict[str, str]:
    sources: dict[str, str] = {}
    for photo in list_photos(archive_abs):
        if photo.error or len(sources) == len(contents.files):
            continue
        if is_updating(photo.folder):
            continue
        try:
            prior = load_contents(photo)
        except PhotoError:
            continue
        for key, live in contents.files.items():
            if key in sources:
                continue
            old = prior.files.get(key)
            if old is None:
                continue
            path = _rel_path(os.path.join(photo.folder, "cache"), old.rel)
            try:
                info = os.stat(long_path(path))
            except OSError:
                continue
            actual = LiveFile(rel=old.rel, size=info.st_size, mtime_ns=info.st_mtime_ns)
            if same_content(actual, live):
                sources[key] = path
    return sources


def _prepare_creation(archive: str, name: str, cache_root: str,
                      contents: Contents) -> tuple[str, str, str, str, dict[str, str]]:
    if not contents.files:
        raise PhotoError("No se puede crear una foto sin ficheros. Analiza la caché primero.")
    _check_archive(archive, cache_root)
    for live in contents.files.values():
        check_rel(live.rel)
    title = photo_title(name, date.today())
    archive_abs = os.path.abspath(archive)
    try:
        if os.path.isdir(long_path(archive_abs)):
            with os.scandir(long_path(archive_abs)) as entries:
                if any(entry.name.lower() == title.lower() for entry in entries):
                    raise PhotoError(f"Ya existe una foto con el título «{title}». Elige otro nombre.")
        os.makedirs(long_path(archive_abs), exist_ok=True)
        _clean_creating(archive_abs)
        creating = os.path.join(archive_abs, ".creando-" + title)
        if os.path.lexists(long_path(creating)):
            raise PhotoError(
                f"No se pudo preparar el archivo {archive_abs}: queda una carpeta "
                f"de creación anterior que no se puede borrar ({creating}). Ciérrala y reintenta."
            )
        settle_updates(archive_abs)
        link_sources = _link_sources(archive_abs, contents)
    except OSError as exc:
        raise PhotoError(f"No se pudo preparar el archivo {archive_abs}: {exc}. Revisa permisos y ruta.") from exc
    return (archive_abs, title, creating,
            os.path.join(archive_abs, title), link_sources)


def _populate_creation(archive_abs: str, creating: str, cache_root: str, contents: Contents,
                       link_sources: dict[str, str], progress: Progress | None,
                       cancel: threading.Event | None) -> int:
    linked: set[str] = set()
    linked_bytes = 0
    links_ok = False
    if link_sources:
        probe_key = min(link_sources, key=lambda key: contents.files[key].size)
        probe_dest = _rel_path(os.path.join(creating, "cache"), contents.files[probe_key].rel)
        _ensure_parent(probe_dest)
        try:
            os.link(long_path(link_sources[probe_key]), long_path(probe_dest))
        except OSError:
            links_ok = False
        else:
            links_ok = True
            linked.add(probe_key)
            linked_bytes += contents.files[probe_key].size
    if links_ok:
        bytes_to_copy = sum(
            live.size for key, live in contents.files.items() if key not in link_sources
        )
    else:
        bytes_to_copy = sum(live.size for live in contents.files.values())
    _check_space(archive_abs, bytes_to_copy)
    total = sum(live.size + FILE_WEIGHT for live in contents.files.values())
    tracker = ProgressTracker(progress, total)
    for key, live in contents.files.items():
        _check_cancel(cancel)
        target = _rel_path(os.path.join(creating, "cache"), live.rel)
        _ensure_parent(target)
        if key in linked:
            pass
        elif links_ok and key in link_sources:
            try:
                os.link(long_path(link_sources[key]), long_path(target))
            except OSError:
                _copy_one(cache_root, live, target, cancel)
            else:
                linked.add(key)
                linked_bytes += live.size
        else:
            _copy_one(cache_root, live, target, cancel)
        tracker.add(live.size + FILE_WEIGHT)
    tracker.finish()
    return linked_bytes


def _write_creation(creating: str, title: str, kind: str, note: str, cache_root: str,
                    contents: Contents, linked_bytes: int) -> tuple[str, int]:
    created = datetime.now().astimezone().isoformat(timespec="seconds")
    total_bytes = sum(live.size for live in contents.files.values())
    _write_json(os.path.join(creating, "inventario.json"), _inventory_data(contents))
    with open(long_path(os.path.join(creating, "descripcion.md")), "w", encoding="utf-8") as handle:
        handle.write(_render_description(title, created, "", kind, note, cache_root, contents))
    summary_data = {
        "version": 1, "created": created, "updated": "", "kind": kind, "note": note,
        "cache_root": cache_root, "files": len(contents.files), "bytes": total_bytes,
        "linked_bytes": linked_bytes,
    }
    _write_json_atomic(os.path.join(creating, "foto.json"), summary_data)
    return created, total_bytes


def create_photo(archive: str, name: str, kind: str, note: str, cache_root: str,
                 contents: Contents, progress: Progress | None = None,
                 cancel: threading.Event | None = None) -> PhotoSummary:
    """Crea una foto nueva copiando o enlazando los ficheros de la caché."""
    archive_abs, title, creating, final, link_sources = _prepare_creation(
        archive, name, cache_root, contents
    )
    try:
        os.makedirs(long_path(creating), exist_ok=True)
        linked_bytes = _populate_creation(
            archive_abs, creating, cache_root, contents, link_sources, progress, cancel
        )
        created, total_bytes = _write_creation(
            creating, title, kind, note, cache_root, contents, linked_bytes
        )
        _check_stored_files(creating, title, contents, contents.files)
        try:
            os.rename(long_path(creating), long_path(final))
        except OSError as exc:
            raise PhotoError(f"No se pudo renombrar la foto a {final}: {exc}.") from exc
    except OSError as exc:
        try:
            _remove_tree(creating)
        except OSError:
            pass
        raise PhotoError(
            f"No se pudo crear la foto «{title}» en {creating}: {exc}. Revisa permisos y espacio."
        ) from exc
    except BaseException:
        try:
            _remove_tree(creating)
        except OSError:
            pass
        raise
    return PhotoSummary(
        title=title, folder=final, created=created, updated="", kind=kind, note=note,
        cache_root=cache_root, files=len(contents.files), bytes=total_bytes,
        linked_bytes=linked_bytes, error="",
    )


def _walk_names(root: str) -> list[str]:
    """Devuelve rutas relativas con `\\` de todos los ficheros bajo `root`."""
    names: list[str] = []
    stack: list[tuple[str, list[str]]] = [(root, [])]
    while stack:
        current, parts = stack.pop()
        try:
            entries = list(os.scandir(long_path(current)))
        except FileNotFoundError:
            continue
        for entry in entries:
            if entry.is_symlink() or entry.is_junction():
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            next_parts = parts + [entry.name]
            if stat.S_ISDIR(info.st_mode):
                stack.append((os.path.join(current, entry.name), next_parts))
            elif stat.S_ISREG(info.st_mode):
                names.append("\\".join(next_parts))
    names.sort()
    return names


def _finish_update(folder: str) -> None:
    """Termina o descarta una actualización a medias de la foto."""
    updating = os.path.join(folder, ".actualizando")
    if not os.path.lexists(long_path(updating)):
        return
    if _is_link(updating):
        raise PhotoError(f"La carpeta de actualización es un enlace o unión: {updating}.")
    marked = os.path.isfile(long_path(os.path.join(updating, "foto.json")))
    if not marked:
        try:
            _remove_tree(updating)
        except OSError as exc:
            raise PhotoError(
                f"No se pudo descartar la actualización a medias {updating}: {exc}. Revisa permisos."
            ) from exc
        return
    try:
        _apply_update(folder, updating)
    except OSError as exc:
        raise PhotoError(f"No se pudo terminar la actualización de la foto {folder}: {exc}.") from exc


def _inventory_files(folder: str, title: str) -> dict[str, LiveFile]:
    """Lee los ficheros de inventario.json de una carpeta, si existe."""
    path = os.path.join(folder, "inventario.json")
    if not os.path.isfile(long_path(path)):
        return {}
    summary = PhotoSummary(
        title=title, folder=folder, created="", updated="", kind="", note="",
        cache_root="", files=0, bytes=0, linked_bytes=0, error="",
    )
    return load_contents(summary).files


def _replace_file(source: str, target: str) -> None:
    """Sustituye el destino; Windows no deja si es de solo lectura."""
    if os.path.isfile(long_path(target)):
        os.chmod(long_path(target), stat.S_IWRITE | stat.S_IREAD)
    os.replace(long_path(source), long_path(target))


def _apply_update(folder: str, updating: str) -> None:
    """Mueve a su sitio lo que quede de una actualización completa."""
    title = os.path.basename(folder)
    new_files = _inventory_files(updating, title)
    old_files = _inventory_files(folder, title)
    new_groups = {
        group for key in new_files if (group := db_base(key)) is not None
    }
    obsoletos = os.path.join(updating, "obsoletos")
    for key, live in old_files.items():
        if key in new_files:
            continue
        group = db_base(key)
        if group is None or group not in new_groups:
            continue
        source = _rel_path(os.path.join(folder, "cache"), live.rel)
        if not os.path.exists(long_path(source)):
            continue
        target = _rel_path(obsoletos, live.rel)
        _ensure_parent(target)
        os.replace(long_path(source), long_path(target))
    staged_cache = os.path.join(updating, "cache")
    if os.path.isdir(long_path(staged_cache)):
        for rel in _walk_names(staged_cache):
            source = _rel_path(staged_cache, rel)
            target = _rel_path(os.path.join(folder, "cache"), rel)
            _ensure_parent(target)
            _replace_file(source, target)
    for name in ("inventario.json", "descripcion.md", "foto.json"):
        source = os.path.join(updating, name)
        if os.path.isfile(long_path(source)):
            _replace_file(source, os.path.join(folder, name))
    _remove_tree(updating)


def _merge_groups(old_groups: list[Group], new_groups: list[Group]) -> tuple[list[Group], list[int], list[int]]:
    merged: list[Group] = []
    by_key: dict[tuple[str, str], int] = {}
    old_map: list[int] = []
    new_map: list[int] = []
    for group in old_groups:
        identity = (group.kind, cache.norm(group.key))
        if identity not in by_key:
            by_key[identity] = len(merged)
            merged.append(group)
        old_map.append(by_key[identity])
    for group in new_groups:
        identity = (group.kind, cache.norm(group.key))
        if identity not in by_key:
            by_key[identity] = len(merged)
            merged.append(group)
        new_map.append(by_key[identity])
    return merged, old_map, new_map


def _merge_update(photo: PhotoSummary, old: Contents,
                  contents: Contents) -> tuple[Contents, list[tuple[str, LiveFile]]]:
    result_files: dict[str, LiveFile] = {}
    to_copy: list[tuple[str, LiveFile]] = []
    for key, live in contents.files.items():
        old_live = old.files.get(key)
        unchanged = (
            old_live is not None
            and same_content(old_live, live)
            and cache.norm(old_live.rel) == cache.norm(live.rel)
        )
        if unchanged:
            existing = _rel_path(os.path.join(photo.folder, "cache"), old_live.rel)
            try:
                info = os.stat(long_path(existing))
            except OSError:
                unchanged = False
            else:
                if info.st_size != live.size:
                    unchanged = False
        if unchanged:
            result_files[key] = old_live
        else:
            result_files[key] = live
            to_copy.append((key, live))
    new_db_groups = {
        group for key in contents.files if (group := db_base(key)) is not None
    }
    for key, live in old.files.items():
        if key in contents.files:
            continue
        group = db_base(key)
        if group is not None and group in new_db_groups:
            continue
        result_files[key] = live

    merged_groups, old_map, new_map = _merge_groups(old.groups, contents.groups)
    membership: dict[str, tuple[int, ...]] = {}
    for key, indices in old.membership.items():
        if key in result_files:
            membership[key] = tuple(old_map[index] for index in indices)
    for key in contents.files:
        membership[key] = tuple(new_map[index] for index in contents.membership.get(key, ()))
    merged_originals: dict[str, list[str]] = {}
    for original, keys in old.originals.items():
        kept = [key for key in keys if key in result_files]
        if kept:
            merged_originals[original] = kept
    for original, keys in contents.originals.items():
        bucket = merged_originals.setdefault(original, [])
        for key in keys:
            if key not in bucket:
                bucket.append(key)
    originals = {original: tuple(keys) for original, keys in merged_originals.items()}
    merged = Contents(files=result_files, groups=merged_groups, membership=membership, originals=originals)
    return merged, to_copy


def _predict_linked(photo: PhotoSummary, result_files: dict[str, LiveFile],
                    to_copy_keys: set[str]) -> int:
    predicted = 0
    for key, live in result_files.items():
        if key in to_copy_keys:
            continue
        path = _rel_path(os.path.join(photo.folder, "cache"), live.rel)
        try:
            if os.stat(long_path(path)).st_nlink > 1:
                predicted += live.size
        except OSError:
            continue
    return predicted


def _stage_update(photo: PhotoSummary, cache_root: str, to_copy: list[tuple[str, LiveFile]],
                  merged: Contents, updated: str, predicted_linked: int,
                  progress: Progress | None, cancel: threading.Event | None) -> None:
    staging = os.path.join(photo.folder, ".actualizando")
    total_bytes = sum(live.size for live in merged.files.values())
    total_progress = sum(live.size + FILE_WEIGHT for _, live in to_copy)
    tracker = ProgressTracker(progress, total_progress)
    marked = False
    try:
        os.makedirs(long_path(staging), exist_ok=True)
        for key, live in to_copy:
            _check_cancel(cancel)
            target = _rel_path(os.path.join(staging, "cache"), live.rel)
            _ensure_parent(target)
            _copy_one(cache_root, live, target, cancel)
            tracker.add(live.size + FILE_WEIGHT)
        tracker.finish()
        staged = {key for key, _ in to_copy}
        _check_stored_files(staging, photo.title, merged, staged)
        _check_stored_files(photo.folder, photo.title, merged, merged.files.keys() - staged)
        _write_json(os.path.join(staging, "inventario.json"), _inventory_data(merged))
        with open(long_path(os.path.join(staging, "descripcion.md")), "w", encoding="utf-8") as handle:
            handle.write(_render_description(
                photo.title, photo.created, updated, photo.kind, photo.note, photo.cache_root, merged
            ))
        summary_data = {
            "version": 1, "created": photo.created, "updated": updated,
            "kind": photo.kind, "note": photo.note, "cache_root": photo.cache_root,
            "files": len(merged.files), "bytes": total_bytes, "linked_bytes": predicted_linked,
        }
        _write_json_atomic(os.path.join(staging, "foto.json"), summary_data)
        marked = True
        _finish_update(photo.folder)
    except OSError as exc:
        if not marked:
            try:
                _remove_tree(staging)
            except OSError:
                pass
        raise PhotoError(f"No se pudo actualizar la foto «{photo.title}»: {exc}.") from exc
    except BaseException:
        if not marked:
            try:
                _remove_tree(staging)
            except OSError:
                pass
        raise


def update_photo(archive: str, title: str, cache_root: str, contents: Contents,
                 progress: Progress | None = None,
                 cancel: threading.Event | None = None) -> PhotoSummary:
    """Añade o sustituye ficheros de la foto, retirando los compañeros SQLite obsoletos."""
    _check_archive(archive, cache_root)
    photo = get_photo(archive, title)
    _finish_update(photo.folder)
    photo = get_photo(archive, title)
    old = load_contents(photo)
    for live in contents.files.values():
        check_rel(live.rel)
    merged, to_copy = _merge_update(photo, old, contents)
    bytes_to_copy = sum(live.size for _, live in to_copy)
    _check_space(os.path.abspath(archive), bytes_to_copy)
    to_copy_keys = {key for key, _ in to_copy}
    predicted_linked = _predict_linked(photo, merged.files, to_copy_keys)
    updated = datetime.now().astimezone().isoformat(timespec="seconds")
    _stage_update(photo, cache_root, to_copy, merged, updated, predicted_linked, progress, cancel)
    return PhotoSummary(
        title=photo.title, folder=photo.folder, created=photo.created, updated=updated,
        kind=photo.kind, note=photo.note, cache_root=photo.cache_root,
        files=len(merged.files), bytes=sum(live.size for live in merged.files.values()),
        linked_bytes=predicted_linked, error="",
    )


def delete_photo(archive: str, title: str) -> str:
    """Borra una foto renombrándola primero a una carpeta temporal.

    Devuelve un aviso si quedan restos: la foto ya no está y se limpiarán al
    crear la siguiente.
    """
    _check_title(title)
    archive_abs = os.path.abspath(archive)
    if not os.path.isdir(long_path(archive_abs)):
        raise PhotoError(f"No existe la carpeta de archivo: {archive}. Revisa la ruta.")
    found_name = None
    with os.scandir(long_path(archive_abs)) as entries:
        for entry in entries:
            if entry.name.lower() == title.lower():
                found_name = entry.name
                break
    if found_name is None:
        raise PhotoError(f"La foto «{title}» no existe en {archive}. Revisa el título.")
    folder = os.path.join(archive_abs, found_name)
    if _is_link(folder):
        raise PhotoError(f"La carpeta de la foto es un enlace o unión: {folder}. No se borra.")
    if not os.path.isdir(long_path(folder)):
        raise PhotoError(f"La foto «{title}» no es una carpeta válida: {folder}.")
    if not os.path.isfile(long_path(os.path.join(folder, "foto.json"))):
        raise PhotoError(f"La carpeta «{found_name}» no tiene foto.json; no parece una foto. No se borra.")
    target = os.path.join(archive_abs, ".creando-borrar-" + found_name)
    try:
        _remove_tree(target)
        os.rename(long_path(folder), long_path(target))
    except OSError as exc:
        raise PhotoError(f"No se pudo preparar el borrado de «{title}»: {exc}.") from exc
    try:
        _remove_tree(target)
    except OSError as exc:
        return (
            f"La foto «{title}» se ha borrado, pero quedan restos en {target}: {exc}. "
            "Se limpiarán al crear otra foto."
        )
    return ""
