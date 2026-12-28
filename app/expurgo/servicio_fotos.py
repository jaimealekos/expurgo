"""Orquesta las fotos de la caché: archivo, referencia, medidor y recuperación."""

from __future__ import annotations

import dataclasses
import json
import os
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Callable, TYPE_CHECKING

from expurgo import bloqueo, cache, config, fotos, grupos, recuperacion
from expurgo.errores import (
    Busy,
    NotAnalyzed,
    PurgeBlocked,
    ServiceError,
    SimulationRequired,
)

if TYPE_CHECKING:
    from expurgo import servicio

Progress = Callable[[str, int, int], None]
APP_ACTIONS = {
    "create": "crear la foto",
    "update": "actualizar",
    "restore": "recuperar",
    "undo": "deshacer",
}
ANALYSIS_CHANGED_MESSAGE = "La caché ha cambiado desde el análisis. Analiza otra vez."


@contextmanager
def _service_errors():
    try:
        yield
    except (fotos.PhotoError, recuperacion.RestoreError) as exc:
        raise ServiceError(str(exc)) from exc


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise cache.AnalysisCancelled("Operación cancelada")


def _report(
    progress: Progress | None, phase: str, done: int, total: int
) -> None:
    if progress is not None:
        progress(phase, done, total)


def _pending_apps_warning(apps: list[str]) -> str:
    return (
        "Hay una recuperación a medias. "
        f"Cierra {', '.join(apps)} para terminarla."
    )


def _media_folders(
    originals: dict[str, tuple[str, ...]]
) -> list[tuple[str, list[str]]]:
    buckets: dict[str, tuple[str, list[str]]] = {}
    for original in originals:
        folder = os.path.dirname(original)
        key = cache.norm(folder) if folder else folder
        if key not in buckets:
            buckets[key] = (folder, [])
        buckets[key][1].append(original)
    return sorted(buckets.values(), key=lambda pair: pair[0].lower())


def _scan_media_folder(
    folder: str, sample: str
) -> tuple[set[str] | None, str, str]:
    """Devuelve (nombres, estado, raíz) con estado ready, offline o unknown."""
    drive = os.path.splitdrive(sample)[0]
    if not drive:
        return None, "unknown", ""
    root = drive + "\\"
    if not os.path.isdir(root):
        return None, "offline", root
    try:
        with os.scandir(fotos.long_path(folder)) as entries:
            names = {cache.norm(entry.name) for entry in entries}
        return names, "ready", root
    except FileNotFoundError:
        return set(), "ready", root
    except OSError:
        return None, "unknown", root


def _keys_bytes(
    contents: fotos.Contents, keys: set[str]
) -> int:
    return sum(
        contents.files[key].size
        for key in keys
        if key in contents.files
    )


def _scan_missing_folder(
    folder: str,
    paths: list[str],
    originals: dict[str, tuple[str, ...]],
    tracker: fotos.ProgressTracker,
    cancel: threading.Event | None,
) -> tuple[str, str, int, set[str]]:
    names, status, root = _scan_media_folder(folder, paths[0])
    if status != "ready":
        for _ in paths:
            _check_cancel(cancel)
            tracker.add(1)
        return status, root, len(paths), set()
    count = 0
    keys: set[str] = set()
    for original in paths:
        _check_cancel(cancel)
        if cache.norm(os.path.basename(original)) not in names:
            count += 1
            keys.update(originals.get(original, ()))
        tracker.add(1)
    return status, root, count, keys


class PhotoService:
    """Servicio de fotos asociado a un Expurgo con el lock ya tomado o propio."""

    def __init__(self, owner: "servicio.Expurgo") -> None:
        self._owner = owner
        self._comparison: tuple[fotos.PhotoSummary, fotos.Contents, recuperacion.Diff] | None = None

    def _clear_comparison(self) -> None:
        self._comparison = None

    def _archive_path_locked(self) -> str:
        configured = self._owner._cfg.archive_dir
        return configured if configured else config.default_archive_dir()

    def _is_inside_cache_locked(self, path: str) -> bool:
        cache_dir = self._owner._cfg.cache_dir
        if not cache_dir:
            return False
        archive_real = cache.norm(os.path.realpath(os.path.abspath(path)))
        cache_real = cache.norm(os.path.realpath(os.path.abspath(cache_dir)))
        if archive_real == cache_real:
            return True
        try:
            common = os.path.commonpath([archive_real, cache_real])
        except ValueError:
            return False
        return cache.norm(common) == cache_real

    def _photo_dict_locked(self, summary: fotos.PhotoSummary) -> dict:
        data = dataclasses.asdict(summary)
        reference = self._owner._cfg.reference_photo
        data["is_reference"] = bool(reference) and (
            summary.title.lower() == reference.lower()
        )
        current = self._owner._cfg.cache_dir
        current_norm = cache.norm(current) if current else cache.norm("")
        data["other_root"] = cache.norm(summary.cache_root) != current_norm
        return data

    @contextmanager
    def _photo_lock_locked(self):
        """Reserva la caché y el archivo de fotos con el lock del dueño tomado."""
        with bloqueo.exclusive(
            self._owner._cfg.cache_dir, self._archive_path_locked()
        ):
            yield

    def _has_pending_locked(self) -> bool:
        cache_dir = self._owner._cfg.cache_dir
        with _service_errors():
            return bool(cache_dir) and recuperacion.has_pending(cache_dir)

    def _pending_blocked_message_locked(self) -> str:
        apps = self._owner._adobe_apps()
        if apps:
            return _pending_apps_warning(apps)
        return (
            "Hay una recuperación pendiente en la caché. "
            "Revisa la carpeta antes de continuar."
        )

    def _require_settled_locked(self) -> str:
        message = self.settle_pending()
        if self._has_pending_locked():
            raise PurgeBlocked(self._pending_blocked_message_locked())
        return message

    def _block_for_apps_locked(self, action_key: str) -> None:
        apps = self._owner._adobe_apps()
        if apps:
            action = APP_ACTIONS[action_key]
            raise PurgeBlocked(
                f"Cierra {', '.join(apps)} antes de {action}: usan la caché."
            )

    def settle_pending(self) -> str:
        """Resuelve una recuperación pendiente; se llama con el lock tomado."""
        with self._photo_lock_locked():
            cache_dir = self._owner._cfg.cache_dir
            if not cache_dir:
                return ""
            with _service_errors():
                if not recuperacion.has_pending(cache_dir):
                    return ""
                apps = self._owner._adobe_apps()
                if apps:
                    return _pending_apps_warning(apps)
                message = recuperacion.recover_pending(cache_dir)
            if message:
                self._owner._clear_analysis()
                self._clear_comparison()
            return message

    def dirt(self, live: dict[str, fotos.LiveFile]) -> dict | None:
        """Mide la suciedad de la caché frente a la foto de referencia."""
        reference = self._owner._cfg.reference_photo
        if not reference:
            return None
        archive = self._archive_path_locked()
        try:
            photo = fotos.get_photo(archive, reference)
            contents = fotos.load_contents(photo)
        except fotos.PhotoError as exc:
            return {"reference": reference, "error": str(exc)}
        extra_files = 0
        extra_bytes = 0
        for key, live_file in live.items():
            stored = contents.files.get(key)
            if stored is None or not fotos.same_content(live_file, stored):
                extra_files += 1
                extra_bytes += live_file.size
        missing_files = 0
        missing_bytes = 0
        for key, stored in contents.files.items():
            if key not in live:
                missing_files += 1
                missing_bytes += stored.size
        limit = self._owner._cfg.dirt_limit_gb
        return {
            "reference": reference,
            "extra_files": extra_files,
            "extra_bytes": extra_bytes,
            "missing_files": missing_files,
            "missing_bytes": missing_bytes,
            "over_limit": limit > 0 and extra_bytes > limit * 1024 ** 3,
        }

    def _overview_locked(self) -> dict:
        cfg = self._owner._cfg
        archive = self._archive_path_locked()
        reference = cfg.reference_photo
        reference_missing = False
        if reference:
            try:
                reference_photo = fotos.get_photo(archive, reference)
                fotos.load_contents(reference_photo)
            except fotos.PhotoError:
                reference_missing = True
        cache_dir = cfg.cache_dir
        undo = None
        undo_error = ""
        pending = False
        if cache_dir:
            try:
                info = recuperacion.undo_info(cache_dir)
            except recuperacion.RestoreError as exc:
                undo_error = str(exc)
                info = None
            if info is not None:
                undo = dataclasses.asdict(info)
            try:
                pending = recuperacion.has_pending(cache_dir)
            except recuperacion.RestoreError as exc:
                undo_error = str(exc)
                pending = True
        photos = [
            self._photo_dict_locked(summary)
            for summary in fotos.list_photos(archive)
        ]
        return {
            "archive_dir": archive,
            "archive_is_default": not cfg.archive_dir,
            "reference": reference,
            "reference_missing": reference_missing,
            "dirt_limit_gb": cfg.dirt_limit_gb,
            "undo": undo,
            "undo_error": undo_error,
            "pending": pending,
            "photos": photos,
        }

    def overview(self) -> dict:
        with self._owner._lock:
            with _service_errors():
                try:
                    with self._photo_lock_locked():
                        fotos.settle_updates(self._archive_path_locked())
                except Busy:
                    # Otra instancia trabaja con las fotos: aquí solo se leen.
                    pass
                return self._overview_locked()

    def set_archive_dir(self, path: str) -> dict:
        if not isinstance(path, str):
            raise ServiceError("La carpeta de archivo debe ser texto.")
        with self._owner._lock:
            candidate = path if path else config.default_archive_dir()
            if self._is_inside_cache_locked(candidate):
                raise ServiceError(
                    "El archivo de fotos no puede estar dentro de la carpeta "
                    f"de caché: {candidate}. Elige una carpeta fuera de la caché."
                )
            try:
                os.makedirs(candidate, exist_ok=True)
            except OSError as exc:
                raise ServiceError(
                    f"No se pudo crear la carpeta de archivo {candidate}: {exc}."
                ) from exc

            def change(cfg: config.Config) -> None:
                cfg.archive_dir = os.path.abspath(path) if path else ""

            self._owner._update_photo_config(change)
            with _service_errors():
                return self._overview_locked()

    def set_dirt_limit(self, gigabytes: int) -> dict:
        if (
            isinstance(gigabytes, bool)
            or not isinstance(gigabytes, int)
            or gigabytes < 0
        ):
            raise ServiceError(
                "El límite debe ser un número entero de GB, 0 o más."
            )
        with self._owner._lock:

            def change(cfg: config.Config) -> None:
                cfg.dirt_limit_gb = gigabytes

            self._owner._update_photo_config(change)
            with _service_errors():
                return self._overview_locked()

    def _set_reference_locked(self, title: str) -> None:
        archive_dir = self._owner._cfg.archive_dir

        def change(cfg: config.Config) -> None:
            if cfg.archive_dir != archive_dir:
                raise ServiceError(
                    "Otra ventana de Expurgo ha cambiado la carpeta de archivo. "
                    "Cierra y vuelve a abrir esta antes de elegir la referencia."
                )
            cfg.reference_photo = title

        self._owner._update_photo_config(change)

    def set_reference(self, title: str) -> dict:
        if not isinstance(title, str):
            raise ServiceError("El título de la referencia debe ser texto.")
        with self._owner._lock:
            reference = ""
            if title:
                with _service_errors():
                    reference = fotos.get_photo(
                        self._archive_path_locked(), title
                    ).title
            self._set_reference_locked(reference)
            with _service_errors():
                return self._overview_locked()

    def _matches_snapshot_locked(
        self, live: dict[str, fotos.LiveFile]
    ) -> bool:
        snapshot = self._owner._snapshot
        if snapshot is None or live.keys() != snapshot.keys():
            return False
        return all(
            fotos.same_content(snapshot[key], live_file)
            for key, live_file in live.items()
        )

    def _require_analysis_current_locked(self) -> dict[str, fotos.LiveFile]:
        owner = self._owner
        if owner._inventory is None or owner._snapshot is None:
            raise NotAnalyzed("Analiza la caché primero.")
        live = fotos.walk_cache(owner._cfg.cache_dir)
        if not self._matches_snapshot_locked(live):
            raise ServiceError(ANALYSIS_CHANGED_MESSAGE)
        return owner._snapshot

    def _contents_locked(
        self, snapshot: dict[str, fotos.LiveFile], clean: bool
    ) -> fotos.Contents:
        owner = self._owner
        contents = grupos.describe(snapshot, owner._inventory, owner._projects)
        if not clean:
            return contents
        keys = grupos.kept_keys(
            owner._inventory, owner._projects, owner._selection()
        )
        contents = grupos.subset(contents, keys)
        if not contents.files:
            raise ServiceError(
                "Marca antes qué proyectos o carpetas se conservan."
            )
        return contents

    def _write_history_locked(self, action: str, title: str, **fields) -> str:
        record = {
            "fecha": datetime.now().astimezone().isoformat(timespec="seconds"),
            "accion": action,
            "foto": title,
        }
        for key, value in fields.items():
            if value is not None:
                record[key] = value
        path = os.path.join(self._owner._data_dir, "fotos.log")
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            return f"No se pudo escribir el historial de fotos {path}: {exc}."
        return ""

    def _with_warning(self, data: dict, warning: str) -> dict:
        if warning:
            data["warning"] = warning
        return data

    def _photo_response_locked(self, summary: fotos.PhotoSummary) -> dict:
        return {
            "photo": self._photo_dict_locked(summary),
            "overview": self._overview_locked(),
        }

    def create(
        self,
        name: str,
        clean: bool,
        note: str,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._owner._lock, self._photo_lock_locked():
            with _service_errors():
                self._require_settled_locked()
                self._block_for_apps_locked("create")
                snapshot = self._require_analysis_current_locked()
                contents = self._contents_locked(snapshot, clean)
                def report(done: int, total: int) -> None:
                    _report(progress, "foto", done, total)
                summary = fotos.create_photo(
                    self._archive_path_locked(),
                    name,
                    fotos.KIND_CLEAN if clean else fotos.KIND_FULL,
                    note,
                    self._owner._cfg.cache_dir,
                    contents,
                    progress=report if progress is not None else None,
                    cancel=cancel,
                )
                reference_warning = ""
                if clean and not self._owner._cfg.reference_photo:
                    try:
                        self._set_reference_locked(summary.title)
                    except ServiceError as exc:
                        reference_warning = f"La foto está hecha, sin referencia: {exc}"
                self._clear_comparison()
                warning = self._write_history_locked(
                    "crear", summary.title, bytes=summary.bytes
                )
                warning = " ".join(filter(None, (reference_warning, warning)))
                return self._with_warning(
                    self._photo_response_locked(summary), warning
                )

    def update(
        self,
        title: str,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._owner._lock, self._photo_lock_locked():
            with _service_errors():
                self._require_settled_locked()
                self._block_for_apps_locked("update")
                snapshot = self._require_analysis_current_locked()
                contents = self._contents_locked(snapshot, True)
                def report(done: int, total: int) -> None:
                    _report(progress, "foto", done, total)
                summary = fotos.update_photo(
                    self._archive_path_locked(),
                    title,
                    self._owner._cfg.cache_dir,
                    contents,
                    progress=report if progress is not None else None,
                    cancel=cancel,
                )
                self._clear_comparison()
                warning = self._write_history_locked(
                    "actualizar", summary.title, bytes=summary.bytes
                )
                return self._with_warning(
                    self._photo_response_locked(summary), warning
                )

    def delete(self, title: str) -> dict:
        with self._owner._lock, self._photo_lock_locked():
            with _service_errors():
                cfg = self._owner._cfg
                archive = self._archive_path_locked()
                canonical = title
                bytes_value = None
                previous_reference = cfg.reference_photo
                cleared_reference = False
                if isinstance(title, str):
                    for summary in fotos.list_photos(archive):
                        if summary.title.lower() == title.lower():
                            canonical = summary.title
                            bytes_value = summary.bytes
                            break
                    if (
                        previous_reference
                        and previous_reference.lower() == title.lower()
                    ):
                        self._set_reference_locked("")
                        cleared_reference = True
                try:
                    leftover = fotos.delete_photo(archive, title)
                except BaseException:
                    if cleared_reference:
                        self._set_reference_locked(previous_reference)
                    raise
                self._clear_comparison()
                warning = self._write_history_locked(
                    "borrar", canonical, bytes=bytes_value
                )
                return self._with_warning(
                    self._overview_locked(),
                    " ".join(filter(None, (leftover, warning))),
                )

    def detail(self, title: str) -> dict:
        with self._owner._lock:
            with _service_errors():
                photo = fotos.get_photo(self._archive_path_locked(), title)
                contents = fotos.load_contents(photo)
                return {
                    "photo": self._photo_dict_locked(photo),
                    "groups": self._group_details(contents),
                }

    def _group_details(self, contents: fotos.Contents) -> list[dict]:
        count = len(contents.groups)
        files = [0] * count
        bytes_total = [0] * count
        media = [0] * count
        for key, live in contents.files.items():
            for index in set(contents.membership.get(key, ())):
                if 0 <= index < count:
                    files[index] += 1
                    bytes_total[index] += live.size
        for keys in contents.originals.values():
            touched = {
                index
                for key in keys
                for index in contents.membership.get(key, ())
            }
            for index in touched:
                if 0 <= index < count:
                    media[index] += 1
        order = {"project": 0, "media_folder": 1, "special": 2}
        rows = []
        for index, group in enumerate(contents.groups):
            rows.append(
                {
                    "kind": group.kind,
                    "key": group.key,
                    "label": group.label,
                    "files": files[index],
                    "bytes": bytes_total[index],
                    "media": media[index],
                }
            )
        rows.sort(
            key=lambda row: (
                order.get(row["kind"], 3),
                -row["bytes"],
                row["label"].lower(),
                row["key"],
            )
        )
        return rows

    def _diff_groups(
        self,
        keys: tuple[str, ...],
        files: dict[str, fotos.LiveFile],
        groups: list[fotos.Group],
        membership: dict[str, tuple[int, ...]],
    ) -> list[dict]:
        buckets: dict[str, list[int]] = {}
        for key in keys:
            indices = sorted(set(membership.get(key, ())))
            if len(indices) == 1 and 0 <= indices[0] < len(groups):
                label = groups[indices[0]].label
            else:
                label = "Varios proyectos"
            bucket = buckets.setdefault(label, [0, 0])
            bucket[0] += 1
            bucket[1] += files[key].size
        rows = [
            {"label": label, "files": count, "bytes": size}
            for label, (count, size) in buckets.items()
        ]
        rows.sort(key=lambda row: (-row["bytes"], row["label"].lower()))
        return rows

    def _remove_groups_by_subfolder(
        self, keys: tuple[str, ...], live: dict[str, fotos.LiveFile]
    ) -> list[dict]:
        buckets: dict[str, list[int]] = {}
        for key in keys:
            rel = live[key].rel.replace("/", "\\")
            label = rel.split("\\")[0]
            bucket = buckets.setdefault(label, [0, 0])
            bucket[0] += 1
            bucket[1] += live[key].size
        rows = [
            {"label": label, "files": count, "bytes": size}
            for label, (count, size) in buckets.items()
        ]
        rows.sort(key=lambda row: (-row["bytes"], row["label"].lower()))
        return rows

    def _finished_photo_locked(
        self, title: str
    ) -> tuple[fotos.PhotoSummary, fotos.Contents]:
        """Lee la foto y exige que no tenga una actualización a medias."""
        archive = self._archive_path_locked()
        with self._photo_lock_locked():
            fotos.settle_updates(archive)
            photo = fotos.get_photo(archive, title)
            if fotos.is_updating(photo.folder):
                raise ServiceError(
                    f"La foto «{photo.title}» tiene una actualización sin terminar "
                    "y mezcla dos estados. Cierra los programas que usen sus "
                    "ficheros y repite."
                )
            return photo, fotos.load_contents(photo)

    def _compare_inputs_locked(
        self,
        title: str,
        mode: str,
        groups: list[dict] | None,
    ) -> tuple:
        owner = self._owner
        cache_dir = owner._cfg.cache_dir
        if not cache_dir:
            raise ServiceError("Elige la carpeta de caché.")
        photo, contents = self._finished_photo_locked(title)
        if mode == recuperacion.MODE_KEEP and (
            owner._inventory is None or owner._snapshot is None
        ):
            raise NotAnalyzed("Analiza la caché primero.")
        live = fotos.walk_cache(cache_dir)
        analysis_current = (
            owner._inventory is not None
            and owner._snapshot is not None
            and self._matches_snapshot_locked(live)
        )
        if mode == recuperacion.MODE_KEEP and not analysis_current:
            raise ServiceError(ANALYSIS_CHANGED_MESSAGE)
        keep_keys = frozenset()
        if mode == recuperacion.MODE_KEEP:
            keep_keys = grupos.kept_keys(
                owner._inventory, owner._projects, owner._selection()
            )
        group_ids = frozenset()
        if mode == recuperacion.MODE_PARTIAL:
            group_ids = self._partial_group_ids(contents, groups)
        return photo, contents, live, analysis_current, keep_keys, group_ids

    def _compare_groups_locked(
        self,
        diff: recuperacion.Diff,
        live: dict[str, fotos.LiveFile],
        contents: fotos.Contents,
        analysis_current: bool,
    ) -> tuple[list[dict], list[dict]]:
        owner = self._owner
        if not diff.remove:
            remove_groups: list[dict] = []
        elif analysis_current:
            described = grupos.describe(
                live, owner._inventory, owner._projects
            )
            remove_groups = self._diff_groups(
                diff.remove, live, described.groups, described.membership
            )
        else:
            remove_groups = self._remove_groups_by_subfolder(
                diff.remove, live
            )
        copy_groups = self._diff_groups(
            diff.add + diff.replace,
            contents.files,
            contents.groups,
            contents.membership,
        )
        return remove_groups, copy_groups

    def _compare_response(
        self,
        photo: fotos.PhotoSummary,
        diff: recuperacion.Diff,
        remove_groups: list[dict],
        copy_groups: list[dict],
    ) -> dict:
        cache_dir = self._owner._cfg.cache_dir
        return {
            "title": diff.title,
            "mode": diff.mode,
            "fingerprint": diff.fingerprint,
            "remove": len(diff.remove),
            "add": len(diff.add),
            "replace": len(diff.replace),
            "remove_bytes": diff.remove_bytes,
            "copy_bytes": diff.copy_bytes,
            "unchanged": diff.unchanged,
            "same": not (diff.remove or diff.add or diff.replace),
            "other_root": cache.norm(photo.cache_root)
            != cache.norm(cache_dir),
            "remove_groups": remove_groups,
            "copy_groups": copy_groups,
        }

    def compare(
        self,
        title: str,
        mode: str,
        groups: list[dict] | None = None,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._owner._lock:
            with _service_errors():
                self._require_settled_locked()
                (
                    photo,
                    contents,
                    live,
                    analysis_current,
                    keep_keys,
                    group_ids,
                ) = self._compare_inputs_locked(title, mode, groups)
                total = len(live)
                _report(progress, "comparar", 0, total)
                _check_cancel(cancel)
                diff = recuperacion.compare(
                    live,
                    photo.title,
                    contents,
                    mode,
                    keep_keys=keep_keys,
                    group_ids=group_ids,
                )
                _check_cancel(cancel)
                remove_groups, copy_groups = self._compare_groups_locked(
                    diff, live, contents, analysis_current
                )
                self._comparison = (photo, contents, diff)
                _report(progress, "comparar", total, total)
                return self._compare_response(
                    photo, diff, remove_groups, copy_groups
                )

    def _partial_group_ids(
        self,
        contents: fotos.Contents,
        groups: list[dict] | None,
    ) -> frozenset[int]:
        by_identity: dict[tuple[str, str], int] = {}
        for index, group in enumerate(contents.groups):
            by_identity[(group.kind, cache.norm(group.key))] = index
        if groups is None:
            requested: list[dict] = []
        elif not isinstance(groups, list):
            raise ServiceError("Los grupos deben ser una lista de objetos.")
        else:
            requested = groups
        ids: list[int] = []
        for item in requested:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("kind"), str)
                or not isinstance(item.get("key"), str)
                or not item["key"].strip()
            ):
                raise ServiceError(
                    "Cada grupo necesita 'kind' y 'key' como texto."
                )
            identity = (item["kind"], cache.norm(item["key"]))
            if identity not in by_identity:
                raise ServiceError(
                    f"Grupo desconocido en la foto: {item['kind']} "
                    f"{item['key']}."
                )
            ids.append(by_identity[identity])
        return frozenset(ids)

    def restore(
        self,
        fingerprint: str,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._owner._lock, self._photo_lock_locked():
            with _service_errors():
                self._require_settled_locked()
                self._block_for_apps_locked("restore")
                comparison = self._comparison
                if (
                    comparison is None
                    or comparison[2].fingerprint != fingerprint
                ):
                    raise SimulationRequired(
                        "Compara la foto con la caché antes de recuperarla."
                    )
                photo, contents, diff = comparison
                if self._finished_photo_locked(photo.title) != (photo, contents):
                    self._clear_comparison()
                    raise SimulationRequired(
                        "La foto ha cambiado desde la comparación. Compara otra vez."
                    )
                cache_dir = self._owner._cfg.cache_dir
                if not cache_dir:
                    raise ServiceError("Elige la carpeta de caché.")
                def report(done: int, total: int) -> None:
                    _report(progress, "recuperar", done, total)
                result = recuperacion.restore(
                    cache_dir,
                    photo,
                    contents,
                    diff,
                    progress=report if progress is not None else None,
                    cancel=cancel,
                    check=lambda: self._block_for_apps_locked("restore"),
                )
                self._clear_comparison()
                self._owner._clear_analysis()
                warning = self._write_history_locked(
                    "recuperar",
                    diff.title,
                    modo=diff.mode,
                    quitados=result.removed,
                    copiados=result.added + result.replaced,
                    bytes=result.copied_bytes,
                )
                return self._with_warning(
                    {
                        "result": dataclasses.asdict(result),
                        "overview": self._overview_locked(),
                    },
                    warning,
                )

    def _require_shown_undo_locked(
        self, cache_dir: str, title: str, created: str
    ) -> recuperacion.UndoInfo | None:
        """Exige que el deshacer guardado sea el que ha visto el usuario.

        Un deshacer ilegible se identifica con título y fecha vacíos.
        """
        try:
            info = recuperacion.undo_info(cache_dir)
        except recuperacion.RestoreError:
            info = None
        current = (info.title, info.created) if info is not None else ("", "")
        if (title, created) != current:
            raise ServiceError(
                "La última recuperación ya no es la que se mostraba: otra ventana "
                "u orden de Expurgo la ha cambiado. Revísala y repite."
            )
        return info

    def undo(self, title: str, created: str) -> dict:
        with self._owner._lock, self._photo_lock_locked():
            with _service_errors():
                self._require_settled_locked()
                self._block_for_apps_locked("undo")
                cache_dir = self._owner._cfg.cache_dir
                if not cache_dir:
                    raise ServiceError("Elige la carpeta de caché.")
                info = self._require_shown_undo_locked(cache_dir, title, created)
                recuperacion.undo(cache_dir)
                self._clear_comparison()
                self._owner._clear_analysis()
                warning = self._write_history_locked(
                    "deshacer",
                    info.title if info is not None else "",
                    modo=info.mode if info is not None else None,
                    bytes=info.bytes if info is not None else None,
                )
                return self._with_warning(self._overview_locked(), warning)

    def discard_undo(self, title: str, created: str) -> dict:
        with self._owner._lock, self._photo_lock_locked():
            with _service_errors():
                cache_dir = self._owner._cfg.cache_dir
                if cache_dir:
                    self._require_shown_undo_locked(cache_dir, title, created)
                    recuperacion.discard_undo(cache_dir)
                return self._overview_locked()

    def missing_media(
        self,
        title: str,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._owner._lock:
            with _service_errors():
                photo = fotos.get_photo(self._archive_path_locked(), title)
                contents = fotos.load_contents(photo)
                originals = contents.originals
                total = len(originals)
                def report(done: int, count: int) -> None:
                    _report(progress, "medios", done, count)
                tracker = fotos.ProgressTracker(
                    report if progress is not None else None, total
                )
                missing = 0
                offline = 0
                unknown = 0
                offline_roots: list[str] = []
                seen_offline: set[str] = set()
                missing_cache_keys: set[str] = set()
                folder_rows: list[dict] = []
                for folder, paths in _media_folders(originals):
                    status, root, count, folder_keys = _scan_missing_folder(
                        folder, paths, originals, tracker, cancel
                    )
                    if status == "offline":
                        offline += count
                        if root not in seen_offline:
                            seen_offline.add(root)
                            offline_roots.append(root)
                    elif status == "unknown":
                        unknown += count
                    elif count:
                        missing += count
                        missing_cache_keys.update(folder_keys)
                        folder_rows.append(
                            {
                                "folder": folder,
                                "count": count,
                                "bytes": _keys_bytes(contents, folder_keys),
                            }
                        )
                tracker.finish()
                _check_cancel(cancel)
                missing_bytes = _keys_bytes(contents, missing_cache_keys)
                folder_rows.sort(
                    key=lambda row: (-row["bytes"], row["folder"].lower())
                )
                offline_roots.sort(key=str.lower)
                return {
                    "missing": missing,
                    "missing_bytes": missing_bytes,
                    "offline": offline,
                    "offline_roots": offline_roots,
                    "unknown": unknown,
                    "folders": folder_rows,
                }
