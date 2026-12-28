"""Ejecución de un plan de purga sobre la caché de medios y su historial."""

import ctypes
import json
import os
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable

from expurgo.cache import norm
from expurgo.errores import PurgeBlocked
from expurgo.plan import Plan

RECYCLE_BATCH = 200

_STEP = 200
_FO_DELETE = 3
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOERRORUI = 0x0400
_FOF_WANTNUKEWARNING = 0x4000
_RECYCLE_FLAGS = (
    _FOF_ALLOWUNDO
    | _FOF_NOCONFIRMATION
    | _FOF_SILENT
    | _FOF_NOERRORUI
    | _FOF_WANTNUKEWARNING
)
_PEAK_FOLDER = "Peak Files"


@dataclass
class PurgeResult:
    deleted_files: int
    deleted_mcdb: int
    deleted_bytes: int
    removed_dirs: int
    skipped: list[tuple[str, str]]
    recycled: bool
    cancelled: bool
    elapsed_s: float
    warning: str = ""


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


class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_uint),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


def recycle_bin_available(root: str) -> bool:
    """Indica si la unidad de `root` admite la papelera de reciclaje."""
    drive = os.path.splitdrive(os.path.abspath(root))[0]
    if not drive:
        return False
    query_root = drive if drive.endswith(("\\", "/")) else drive + "\\"
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    result = ctypes.windll.shell32.SHQueryRecycleBinW(
        query_root, ctypes.byref(info)
    )
    return result >= 0


def no_recycle_bin_message(root: str) -> str:
    return (
        f"La unidad de {root} no tiene papelera de reciclaje. "
        "Desactiva la opción de papelera para borrar definitivamente."
    )


def _shell_delete(source: str) -> tuple[int, bool]:
    operation = _SHFILEOPSTRUCTW()
    operation.wFunc = _FO_DELETE
    operation.pFrom = source
    operation.fFlags = _RECYCLE_FLAGS
    shell32 = ctypes.windll.shell32
    shell32.SHFileOperationW.restype = ctypes.c_int
    code = shell32.SHFileOperationW(ctypes.byref(operation))
    return int(code), bool(operation.fAnyOperationsAborted)


def _recycle(paths: list[str]) -> None:
    """Mueve `paths` a la papelera de Windows en una sola llamada."""
    if not paths:
        return
    source = "\0".join(paths) + "\0\0"
    code, aborted = _shell_delete(source)
    if code != 0 or aborted:
        detail = f"código {code}"
        if aborted:
            detail += ", operación cancelada"
        raise OSError(
            f"SHFileOperationW no pudo mover a la papelera ({detail})"
        )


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
        "cancelada": result.cancelled,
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


class _Purge:
    """Una purga en marcha: borra paso a paso y lleva la cuenta de lo hecho."""

    def __init__(self, plan: Plan, cache_root: str, use_recycle_bin: bool) -> None:
        self.plan = plan
        self.cache_root = cache_root
        self.use_recycle_bin = use_recycle_bin
        self.started = time.monotonic()
        self.deleted_files = 0
        self.deleted_mcdb = 0
        self.deleted_bytes = 0
        self.removed_dirs = 0
        self.skipped: list[tuple[str, str]] = []
        self.cancelled = False
        self.batch: list[tuple[str, str]] = []

    def run(
        self,
        progress: Callable[[int, int], None] | None,
        cancel: threading.Event | None,
    ) -> None:
        """Borra los ficheros y después las fichas; se detiene si se cancela."""
        files = self.plan.delete_files
        total = len(files) + len(self.plan.delete_mcdb)
        done = 0
        for kind, paths in (("file", files), ("mcdb", self.plan.delete_mcdb)):
            retained = self._retained_mcdb() if kind == "mcdb" else set()
            for path in paths:
                if cancel is not None and cancel.is_set():
                    self.cancelled = True
                    return
                done += 1
                if path in retained:
                    self.skipped.append((path, "alguno de sus ficheros no se pudo borrar"))
                else:
                    self._process(path, kind)
                if progress is not None and done % _STEP == 0:
                    progress(done, total)
            # Las fichas esperan a saber qué ficheros se han borrado de verdad.
            self._flush_recycle()
        if progress is not None and (done == 0 or done % _STEP != 0):
            progress(done, total)

    def result(self) -> PurgeResult:
        return PurgeResult(
            deleted_files=self.deleted_files,
            deleted_mcdb=self.deleted_mcdb,
            deleted_bytes=self.deleted_bytes,
            removed_dirs=self.removed_dirs,
            skipped=self.skipped,
            recycled=self.use_recycle_bin,
            cancelled=self.cancelled,
            elapsed_s=time.monotonic() - self.started,
        )

    def _retained_mcdb(self) -> set[str]:
        """Fichas que deben quedarse porque alguno de sus ficheros se omitió."""
        skipped = {norm(path) for path, _ in self.skipped}
        return {
            mcdb
            for mcdb, files in self.plan.mcdb_files.items()
            if any(norm(path) in skipped for path in files)
        }

    def _process(self, path: str, kind: str) -> None:
        if not self._check_path(path):
            return
        if not self.use_recycle_bin:
            self._delete(path, kind)
            return
        self.batch.append((path, kind))
        if len(self.batch) >= RECYCLE_BATCH:
            self._flush_recycle()

    def _check_path(self, path: str) -> bool:
        if _has_link_component(path, self.cache_root):
            self.skipped.append((path, "enlace o unión de directorio"))
            return False
        if not is_inside(path, self.cache_root):
            self.skipped.append((path, "fuera de la carpeta de caché"))
            return False
        if not os.path.exists(path):
            return False
        if not os.path.isfile(path) or _is_link(path):
            self.skipped.append((path, "no es un fichero"))
            return False
        return True

    def _count_deleted(self, kind: str, size: int) -> None:
        if kind == "file":
            self.deleted_files += 1
        else:
            self.deleted_mcdb += 1
        self.deleted_bytes += size

    def _delete(self, path: str, kind: str) -> None:
        try:
            size = os.path.getsize(path)
            os.remove(path)
        except FileNotFoundError:
            return
        except OSError as exc:
            self.skipped.append((path, f"en uso o sin permiso: {exc}"))
            return
        self._count_deleted(kind, size)

    def _flush_recycle(self) -> None:
        batch, self.batch = self.batch, []
        measured: list[tuple[str, str, int]] = []
        for path, kind in batch:
            try:
                measured.append((path, kind, os.path.getsize(path)))
            except FileNotFoundError:
                continue
            except OSError as exc:
                self.skipped.append((path, f"en uso o sin permiso: {exc}"))
        if not measured:
            return
        reason = "no se pudo mover a la papelera"
        try:
            _recycle([os.path.abspath(path) for path, _, _ in measured])
        except OSError as exc:
            # El lote pudo moverse a medias: se comprueba fichero a fichero.
            reason = f"{reason}: {exc}"
        for path, kind, size in measured:
            if os.path.exists(path):
                self.skipped.append((path, reason))
            else:
                self._count_deleted(kind, size)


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
    if use_recycle_bin and not recycle_bin_available(cache_root):
        raise PurgeBlocked(no_recycle_bin_message(cache_root))

    purge = _Purge(plan, cache_root, use_recycle_bin)

    def record(result: PurgeResult) -> None:
        _append_history(
            log_path,
            _history_line(cache_root, result, use_recycle_bin, plan.fingerprint),
        )

    try:
        purge.run(progress, cancel)
        purge.removed_dirs = _remove_empty_dirs(os.path.join(cache_root, _PEAK_FOLDER))
    except BaseException as exc:
        # Lo ya borrado queda anotado aunque la purga no termine.
        purge.cancelled = True
        try:
            record(purge.result())
        except OSError as log_error:
            exc.add_note(f"Tampoco se pudo escribir el historial {log_path}: {log_error}")
        raise

    result = purge.result()
    try:
        record(result)
    except OSError as exc:
        result = replace(
            result,
            warning=f"Purga hecha, pero no se pudo escribir el historial {log_path}: {exc}",
        )
    return result
