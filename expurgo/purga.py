"""Ejecución de un plan de purga sobre la caché de medios y su historial."""

import ctypes
import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from expurgo.cache import norm
from expurgo.plan import Plan

RECYCLE_BATCH = 200

_STEP = 200
_FO_DELETE = 3
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOERRORUI = 0x0400
_RECYCLE_FLAGS = _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT | _FOF_NOERRORUI
_PEAK_FOLDER = "Peak Files"


@dataclass
class PurgeResult:
    deleted_files: int
    deleted_mcdb: int
    deleted_bytes: int
    removed_dirs: int
    skipped: list[tuple[str, str]]
    recycled: bool
    elapsed_s: float


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


def _recycle(paths: list[str]) -> None:
    """Mueve `paths` a la papelera de Windows en una sola llamada."""
    if not paths:
        return
    source = "\0".join(paths) + "\0\0"
    operation = _SHFILEOPSTRUCTW()
    operation.wFunc = _FO_DELETE
    operation.pFrom = source
    operation.fFlags = _RECYCLE_FLAGS
    shell32 = ctypes.windll.shell32
    shell32.SHFileOperationW(ctypes.byref(operation))


def _is_link(path: str) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def is_inside(path: str, root: str) -> bool:
    """Indica si `path` está dentro de `root` y no es `root`."""
    path_real = norm(os.path.realpath(os.path.abspath(path)))
    root_real = norm(os.path.realpath(os.path.abspath(root)))
    if path_real == root_real:
        return False
    try:
        common = os.path.commonpath([path_real, root_real])
    except ValueError:
        return False
    return norm(common) == root_real


def _has_link_component(path: str, root: str) -> bool:
    """Indica si algún componente entre `root` y `path` es enlace o junction."""
    root_abs = os.path.abspath(root)
    path_abs = os.path.abspath(path)
    try:
        relative = os.path.relpath(path_abs, root_abs)
    except ValueError:
        return False
    parts = relative.split(os.sep)
    if not parts or parts[0] == os.pardir or relative == os.curdir:
        return False
    current = root_abs
    for part in parts:
        current = os.path.join(current, part)
        if _is_link(current):
            return True
    return False


def _remove_empty_dirs(peak_root: str) -> int:
    if not os.path.isdir(peak_root) or _is_link(peak_root):
        return 0
    folders: list[str] = []
    pending = [peak_root]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if _is_link(entry.path):
                        continue
                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                    except OSError:
                        continue
                    if is_dir:
                        folders.append(entry.path)
                        pending.append(entry.path)
        except OSError:
            continue
    removed = 0
    for folder in reversed(folders):
        try:
            os.rmdir(folder)
        except OSError:
            continue
        removed += 1
    return removed


def _history_line(
    cache_root: str,
    result: PurgeResult,
    use_recycle_bin: bool,
    cancelled: bool,
    fingerprint: str,
) -> dict:
    return {
        "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
        "carpeta": cache_root,
        "ficheros": result.deleted_files,
        "fichas": result.deleted_mcdb,
        "bytes": result.deleted_bytes,
        "carpetas": result.removed_dirs,
        "omitidos": len(result.skipped),
        "papelera": use_recycle_bin,
        "cancelada": cancelled,
        "huella": fingerprint,
    }


def _append_history(log_path: str, record: dict) -> None:
    folder = os.path.dirname(os.path.abspath(log_path))
    os.makedirs(folder, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_history(log_path: str) -> list[dict]:
    """Devuelve el historial de purgas, más reciente primero."""
    if not os.path.isfile(log_path):
        return []
    records: list[dict] = []
    with open(log_path, encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                records.append(record)
    records.reverse()
    return records


def execute_plan(
    plan: Plan,
    cache_root: str,
    use_recycle_bin: bool,
    log_path: str,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> PurgeResult:
    """Ejecuta `plan` sobre `cache_root` con salvaguardas y anota el historial."""
    if not os.path.isdir(cache_root):
        raise FileNotFoundError(f"La carpeta de caché no existe: {cache_root}")

    started = time.monotonic()
    work: list[tuple[str, str]] = [(path, "file") for path in plan.delete_files]
    work.extend((path, "mcdb") for path in plan.delete_mcdb)
    total = len(work)

    deleted_files = 0
    deleted_mcdb = 0
    deleted_bytes = 0
    skipped: list[tuple[str, str]] = []
    cancelled = False
    done = 0

    def count_deleted(kind: str, size: int) -> None:
        nonlocal deleted_files, deleted_mcdb, deleted_bytes
        if kind == "file":
            deleted_files += 1
        else:
            deleted_mcdb += 1
        deleted_bytes += size

    def checkpoint() -> bool:
        if done % _STEP != 0:
            return False
        if progress is not None:
            progress(done, total)
        return cancel is not None and cancel.is_set()

    def check_path(path: str) -> bool:
        if _has_link_component(path, cache_root):
            skipped.append((path, "enlace o unión de directorio"))
            return False
        if not is_inside(path, cache_root):
            skipped.append((path, "fuera de la carpeta de caché"))
            return False
        if not os.path.exists(path):
            return False
        if not os.path.isfile(path) or _is_link(path):
            skipped.append((path, "no es un fichero"))
            return False
        return True

    def delete_one(path: str, kind: str) -> None:
        if not check_path(path):
            return
        try:
            size = os.path.getsize(path)
            os.remove(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            skipped.append((path, f"en uso o sin permiso: {exc}"))
            return
        count_deleted(kind, size)

    def flush_recycle(batch: list[tuple[str, str]]) -> None:
        measured: list[tuple[str, str, int]] = []
        for path, kind in batch:
            try:
                size = os.path.getsize(path)
            except FileNotFoundError:
                continue
            except OSError as exc:
                skipped.append((path, f"en uso o sin permiso: {exc}"))
                continue
            measured.append((path, kind, size))
        if not measured:
            return
        _recycle([os.path.abspath(path) for path, _, _ in measured])
        for path, kind, size in measured:
            if os.path.exists(path):
                skipped.append((path, "no se pudo mover a la papelera"))
            else:
                count_deleted(kind, size)

    if not use_recycle_bin:
        for path, kind in work:
            done += 1
            delete_one(path, kind)
            if checkpoint():
                cancelled = done < total
                break
    else:
        batch: list[tuple[str, str]] = []
        for path, kind in work:
            done += 1
            if check_path(path):
                batch.append((path, kind))
                if len(batch) >= RECYCLE_BATCH:
                    flush_recycle(batch)
                    batch = []
            if checkpoint():
                cancelled = done < total
                break
        if not cancelled:
            flush_recycle(batch)

    if done == 0 or done % _STEP != 0:
        if progress is not None:
            progress(done, total)

    removed_dirs = _remove_empty_dirs(os.path.join(cache_root, _PEAK_FOLDER))
    result = PurgeResult(
        deleted_files=deleted_files,
        deleted_mcdb=deleted_mcdb,
        deleted_bytes=deleted_bytes,
        removed_dirs=removed_dirs,
        skipped=skipped,
        recycled=use_recycle_bin,
        elapsed_s=time.monotonic() - started,
    )
    _append_history(
        log_path,
        _history_line(cache_root, result, use_recycle_bin, cancelled, plan.fingerprint),
    )
    return result
