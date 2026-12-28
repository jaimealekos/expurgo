"""Orquesta detección, análisis, selección, simulación y purga de la caché."""

from __future__ import annotations

import copy
import dataclasses
import os
import threading
import time
from typing import Callable

from expurgo import (
    bloqueo,
    cache,
    config,
    deteccion,
    fotos,
    plan,
    proyectos,
    purga,
)
from expurgo.errores import (
    NotAnalyzed,
    PurgeBlocked,
    ServiceError,
    SimulationRequired,
)
from expurgo.servicio_fotos import PhotoService

NOT_ANALYZED_MESSAGE = "Analiza la caché primero."
SIMULATION_REQUIRED_MESSAGE = "Simula la purga con la selección actual antes de purgar."
PROJECTS_CHANGED_MESSAGE = (
    "Algún proyecto ha cambiado desde la simulación. Simula otra vez."
)
SELECTION_CHANGED_MESSAGE = (
    "Otra ventana u orden de Expurgo ha cambiado lo que se conserva. "
    "Simula otra vez."
)
CACHE_CHANGED_MESSAGE = (
    "La caché ha cambiado desde el análisis. Analiza otra vez."
)
CACHE_UNCHECKED_MESSAGE = (
    "No se pudo comprobar el estado de la caché al analizar, así que no se "
    "puede purgar con seguridad"
)
SAMPLE_LIMIT = 50
MANUAL_SOURCE = "elegida a mano"

Progress = Callable[[str, int, int], None]


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise cache.AnalysisCancelled("Análisis cancelado")


def _report(progress: Progress | None, phase: str, done: int, total: int) -> None:
    if progress is not None:
        progress(phase, done, total)


def _add_member(items: list[str], path: str) -> None:
    key = cache.norm(path)
    if not any(cache.norm(item) == key for item in items):
        items.append(path)


def _remove_member(items: list[str], path: str) -> None:
    key = cache.norm(path)
    items[:] = [item for item in items if cache.norm(item) != key]


def _set_member(items: list[str], path: str, keep: bool) -> None:
    if keep:
        _add_member(items, path)
    else:
        _remove_member(items, path)


class Expurgo:
    """Servicio con el estado de la sesión y la configuración persistente."""

    def __init__(self, data_dir: str | None = None) -> None:
        self._lock = threading.Lock()
        self._data_dir = data_dir if data_dir is not None else config.data_dir()
        self._config_path = os.path.join(self._data_dir, "config.json")
        self._index_dir = os.path.join(self._data_dir, "indice")
        self._log_path = os.path.join(self._data_dir, "purgas.log")
        self._cfg = config.load_config(self._config_path)
        if not self._cfg.cache_dir:
            detected = deteccion.find_cache_locations()
            if detected:
                self._cfg.cache_dir = detected[0].path
                config.save_config(self._cfg, self._config_path)
        self._inventory: cache.CacheInventory | None = None
        self._projects: list[plan.ProjectInfo] = []
        self._warnings: list[str] = []
        self._plan: plan.Plan | None = None
        self._simulated: plan.Plan | None = None
        self._snapshot: dict[str, fotos.LiveFile] | None = None
        self._snapshot_error = ""
        self.photos = PhotoService(self)

    def _selection(self) -> plan.Selection:
        return plan.Selection(
            keep_projects=frozenset(
                cache.norm(path) for path in self._cfg.keep_projects
            ),
            keep_prefixes=tuple(self._cfg.keep_media_prefixes),
            unreferenced_min_age_days=self._cfg.unreferenced_min_age_days,
            now=time.time(),
        )

    def _stored_config(self) -> config.Config:
        """Lee lo guardado, que otra instancia puede haber cambiado.

        La carpeta de caché es la de esta sesión: a ella se refiere el análisis.
        """
        stored = config.load_config(self._config_path)
        stored.cache_dir = self._cfg.cache_dir
        return stored

    def _config_folder(self) -> str:
        """Carpeta que se reserva para leer o cambiar la configuración.

        No se reserva el fichero: resolver su nombre lo abriría y estorbaría a
        otra instancia que lo esté reemplazando.
        """
        return os.path.dirname(os.path.abspath(self._config_path))

    def _update_config(self, change: Callable[[config.Config], None]) -> None:
        """Aplica el cambio sobre lo guardado y solo después lo da por bueno."""
        with bloqueo.exclusive(self._config_folder()):
            updated = self._stored_config()
            change(updated)
            config.save_config(updated, self._config_path)
        self._cfg = updated

    def _update_photo_config(self, change: Callable[[config.Config], None]) -> None:
        """Guarda un ajuste de fotos, que no afecta al plan.

        En la sesión solo entra ese ajuste: si otra instancia ha cambiado la
        selección, la purga debe seguir viendo la diferencia y pararse.
        """
        session = copy.deepcopy(self._cfg)
        change(session)
        self._update_config(change)
        self._cfg = session

    def _change_config(self, change: Callable[[config.Config], None]) -> None:
        """Cambia algo que afecta al plan.

        La simulación se anula antes: si el guardado falla, no queda ninguna
        huella con la que purgar.
        """
        self._simulated = None
        self._update_config(change)

    def _adobe_apps(self) -> list[str]:
        try:
            return deteccion.running_adobe_apps()
        except RuntimeError as exc:
            raise ServiceError(str(exc)) from exc

    def _state(self) -> dict:
        source = MANUAL_SOURCE
        if self._cfg.cache_dir:
            target = cache.norm(self._cfg.cache_dir)
            for location in deteccion.find_cache_locations():
                if cache.norm(location.path) == target:
                    source = location.source
                    break
        history = purga.read_history(self._log_path)
        return {
            "cache_dir": self._cfg.cache_dir,
            "cache_source": source,
            "analyzed": self._inventory is not None,
            "simulated": self._simulated is not None,
            "options": {
                "use_recycle_bin": self._cfg.use_recycle_bin,
                "unreferenced_min_age_days": self._cfg.unreferenced_min_age_days,
            },
            "last_purge": history[0] if history else None,
            "data_dir": self._data_dir,
            "extra_projects": list(self._cfg.extra_projects),
        }

    def _view(self, apps: list[str]) -> dict:
        inv = self._inventory
        assert inv is not None
        assert self._plan is not None
        warnings = list(self._warnings)
        dirt = None
        if self._snapshot is not None:
            try:
                dirt = self.photos.dirt(self._snapshot)
            except fotos.PhotoError as exc:
                warnings.append(str(exc))
        return {
            "inventory": {
                "mcdb": len(inv.entries),
                "unreadable": len(inv.unreadable_mcdb),
                "files": len(inv.files),
                "project_dbs": len(inv.project_dbs),
                "elapsed_s": inv.elapsed_s,
            },
            "plan": plan.plan_to_dict(self._plan),
            "warnings": warnings,
            "dirt": dirt,
            "apps": apps,
            "state": self._state(),
        }

    def _require_analyzed(self) -> None:
        if self._inventory is None:
            raise NotAnalyzed(NOT_ANALYZED_MESSAGE)

    def _clear_analysis(self) -> None:
        self._inventory = None
        self._projects = []
        self._warnings = []
        self._plan = None
        self._simulated = None
        self._snapshot = None

    def _list_projects(
        self,
        progress: Progress | None,
        cancel: threading.Event | None,
    ) -> tuple[list[plan.ProjectInfo], list[str]]:
        warnings: list[str] = []
        paths: list[str] = []
        seen: set[str] = set()

        def add(path: str) -> None:
            key = cache.norm(path)
            if key not in seen:
                seen.add(key)
                paths.append(path)

        for path in deteccion.recent_projects():
            add(path)
        for path in self._cfg.extra_projects:
            add(path)
        for folder in self._cfg.project_folders:
            try:
                found = deteccion.list_projects_in(folder)
            except FileNotFoundError as exc:
                warnings.append(str(exc))
                continue
            for path in found:
                add(path)
        for path in self._cfg.keep_projects:
            add(path)

        index = proyectos.ProjectIndex(self._index_dir)
        total = len(paths)
        _report(progress, "proyectos", 0, total)
        _check_cancel(cancel)
        result: list[plan.ProjectInfo] = []
        for done, path in enumerate(paths, 1):
            exists = os.path.isfile(path)
            error = ""
            media: frozenset[str] = frozenset()
            if exists:
                try:
                    media = index.media(path)
                except proyectos.ProjectReadError as exc:
                    media = frozenset()
                    error = str(exc)
            result.append(
                plan.ProjectInfo(path=path, media=media, exists=exists, error=error)
            )
            _report(progress, "proyectos", done, total)
            _check_cancel(cancel)
        return result, warnings

    def _rebuild_plan(self) -> None:
        assert self._inventory is not None
        rebuilt = plan.build_plan(
            self._inventory, self._projects, self._selection()
        )
        database = deteccion.split_database(self._cfg.cache_dir)
        if database:
            rebuilt.blockers.append(
                "Premiere guarda las fichas de esta caché en otra carpeta "
                f"({database}): no se puede saber qué conservar. En Premiere, "
                "Preferencias > Caché de medios, pon las dos en la misma carpeta."
            )
        if self._cfg.use_recycle_bin and not purga.recycle_bin_available(
            self._cfg.cache_dir
        ):
            rebuilt.blockers.append(purga.no_recycle_bin_message(self._cfg.cache_dir))
        self._plan = rebuilt

    def _require_same_cache(self) -> None:
        """Exige que la caché siga como cuando se analizó."""
        if self._snapshot is None:
            raise ServiceError(f"{CACHE_UNCHECKED_MESSAGE}: {self._snapshot_error}")
        try:
            live = fotos.walk_cache(self._cfg.cache_dir)
        except fotos.PhotoError as exc:
            raise ServiceError(str(exc)) from exc
        if not self.photos._matches_snapshot_locked(live):
            raise NotAnalyzed(CACHE_CHANGED_MESSAGE)

    def _require_no_apps(self) -> None:
        apps = self._adobe_apps()
        if apps:
            raise PurgeBlocked(
                f"Cierra {', '.join(apps)} antes de purgar: usan la caché."
            )

    def _require_purge_allowed(self, fingerprint: str) -> None:
        """Comprueba, justo antes de borrar, que la simulación sigue siendo cierta."""
        self._require_analyzed()
        stored = self._stored_config()
        if stored != self._cfg:
            self._cfg = stored
            self._simulated = None
            raise SimulationRequired(SELECTION_CHANGED_MESSAGE)
        if self._simulated is None or fingerprint != self._simulated.fingerprint:
            raise SimulationRequired(SIMULATION_REQUIRED_MESSAGE)
        if self._simulated.blockers:
            raise PurgeBlocked(" ".join(self._simulated.blockers))
        self._require_no_apps()
        listed, _warnings = self._list_projects(None, None)
        if listed != self._projects:
            self._simulated = None
            raise SimulationRequired(PROJECTS_CHANGED_MESSAGE)
        self._require_same_cache()
        # Las comprobaciones pueden tardar: se mira otra vez antes de borrar.
        self._require_no_apps()

    def state(self) -> dict:
        with self._lock:
            return self._state()

    def locations(self) -> list[dict]:
        with self._lock:
            result = [
                {"path": location.path, "source": location.source}
                for location in deteccion.find_cache_locations()
            ]
            current = self._cfg.cache_dir
            if current:
                target = cache.norm(current)
                if not any(cache.norm(item["path"]) == target for item in result):
                    result.append({"path": current, "source": MANUAL_SOURCE})
            return result

    def set_cache_dir(self, path: str) -> dict:
        with self._lock:
            if not deteccion.is_cache_folder(path):
                raise ServiceError(
                    "No parece una carpeta de caché de medios de Premiere: "
                    f"{path}"
                )

            def change(cfg: config.Config) -> None:
                cfg.cache_dir = os.path.abspath(path)

            self._change_config(change)
            self._clear_analysis()
            self.photos._clear_comparison()
            return self._state()

    def analyze(
        self,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._lock:
            pending_message = self.photos.settle_pending()
            if not self._cfg.cache_dir:
                raise ServiceError("Elige la carpeta de caché.")
            self.photos._clear_comparison()
            extra_warnings: list[str] = []
            if pending_message:
                extra_warnings.append(pending_message)
            snapshot = None
            snapshot_error = ""
            try:
                snapshot = fotos.walk_cache(self._cfg.cache_dir)
            except fotos.PhotoError as exc:
                snapshot_error = str(exc)
                extra_warnings.append(snapshot_error)
            inventory = cache.scan_cache(self._cfg.cache_dir, progress, cancel)
            listed, warnings = self._list_projects(progress, cancel)
            apps = self._adobe_apps()
            self._inventory = inventory
            self._projects = listed
            self._warnings = extra_warnings + warnings
            self._snapshot = snapshot
            self._snapshot_error = snapshot_error
            self._simulated = None
            self._rebuild_plan()
            return self._view(apps)

    def refresh_projects(
        self,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._lock:
            self._require_analyzed()
            listed, warnings = self._list_projects(progress, cancel)
            apps = self._adobe_apps()
            self._projects = listed
            self._warnings = warnings
            self._simulated = None
            self._rebuild_plan()
            return self._view(apps)

    def set_keep(self, changes: list[dict]) -> dict:
        with self._lock:
            for change in changes:
                if not isinstance(change, dict):
                    raise ServiceError(
                        "Cada cambio de selección debe ser un objeto JSON."
                    )
                kind = change.get("kind")
                if kind not in ("project", "media_folder"):
                    raise ServiceError(
                        f"Tipo de cambio de selección no válido: {kind!r}"
                    )
                key = change.get("key")
                if not isinstance(key, str) or not key.strip():
                    raise ServiceError(
                        "Cada cambio de selección necesita 'key' como texto no vacío."
                    )
                if not isinstance(change.get("keep"), bool):
                    raise ServiceError(
                        "Cada cambio de selección necesita 'keep' booleano."
                    )
            self._require_analyzed()
            listed = {cache.norm(project.path) for project in self._projects}
            for change in changes:
                if (
                    change["kind"] == "project"
                    and change["keep"]
                    and cache.norm(change["key"]) not in listed
                ):
                    raise ServiceError(
                        f"El proyecto no está en la lista: {change['key']}. "
                        "Añádelo y actualiza la lista antes de marcarlo."
                    )
            apps = self._adobe_apps()

            def apply(cfg: config.Config) -> None:
                for change in changes:
                    target = (
                        cfg.keep_projects
                        if change["kind"] == "project"
                        else cfg.keep_media_prefixes
                    )
                    _set_member(target, change["key"], change["keep"])

            self._change_config(apply)
            self.photos._clear_comparison()
            self._rebuild_plan()
            return self._view(apps)

    def add_project(self, path: str) -> None:
        with self._lock:
            if not os.path.isfile(path) or not path.lower().endswith(".prproj"):
                raise ServiceError(f"No es un proyecto .prproj existente: {path}")
            self._change_config(lambda cfg: _add_member(cfg.extra_projects, path))

    def add_project_folder(self, folder: str) -> None:
        with self._lock:
            if not os.path.isdir(folder):
                raise ServiceError(f"No existe la carpeta de proyectos: {folder}")
            self._change_config(
                lambda cfg: _add_member(cfg.project_folders, folder)
            )

    def remove_project(self, path: str) -> None:
        with self._lock:

            def change(cfg: config.Config) -> None:
                _remove_member(cfg.extra_projects, path)
                _remove_member(cfg.keep_projects, path)

            self._change_config(change)

    def set_options(
        self,
        use_recycle_bin: bool | None = None,
        unreferenced_min_age_days: int | None = None,
    ) -> dict:
        with self._lock:
            if unreferenced_min_age_days is not None:
                if (
                    isinstance(unreferenced_min_age_days, bool)
                    or not isinstance(unreferenced_min_age_days, int)
                    or unreferenced_min_age_days < 0
                ):
                    raise ServiceError(
                        "unreferenced_min_age_days debe ser un entero ≥ 0"
                    )

            def change(cfg: config.Config) -> None:
                if unreferenced_min_age_days is not None:
                    cfg.unreferenced_min_age_days = unreferenced_min_age_days
                if use_recycle_bin is not None:
                    cfg.use_recycle_bin = use_recycle_bin

            self._change_config(change)
            if self._inventory is not None:
                self._rebuild_plan()
            return self._state()

    def simulate(self) -> dict:
        with self._lock:
            self._require_analyzed()
            self._simulated = None
            self._require_same_cache()
            self._cfg = self._stored_config()
            # Un proyecto guardado después del análisis puede usar más medios.
            self._projects, _warnings = self._list_projects(None, None)
            self._rebuild_plan()
            simulated = self._plan
            self._simulated = simulated
            result = plan.plan_to_dict(simulated)
            result["simulated"] = True
            result["sample"] = list(simulated.delete_files[:SAMPLE_LIMIT])
            return result

    def purge(
        self,
        fingerprint: str,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        # Con la configuración reservada, nadie marca nada mientras se borra.
        with self._lock, bloqueo.exclusive(
            self._cfg.cache_dir,
            self.photos._archive_path_locked(),
            self._config_folder(),
        ):
            pending_message = self.photos.settle_pending()
            if self.photos._has_pending_locked():
                raise PurgeBlocked(
                    self.photos._pending_blocked_message_locked()
                )
            if pending_message:
                raise NotAnalyzed(f"{pending_message} Analiza otra vez.")
            self._require_purge_allowed(fingerprint)
            report: Callable[[int, int], None] | None = None
            if progress is not None:

                def report(done: int, total: int) -> None:
                    progress("purga", done, total)

            self.photos._clear_comparison()
            try:
                result = purga.execute_plan(
                    self._simulated,
                    self._cfg.cache_dir,
                    self._cfg.use_recycle_bin,
                    self._log_path,
                    progress=report,
                    cancel=cancel,
                )
            finally:
                # Aunque falle a medias, lo analizado ya no describe la caché.
                self._clear_analysis()
            data = dataclasses.asdict(result)
            data["skipped"] = [list(item) for item in data["skipped"]]
            return data

    def history(self) -> list[dict]:
        with self._lock:
            return purga.read_history(self._log_path)

    # Estas dos consultas van sin cerrojo: no tocan el estado y la interfaz las
    # repite también mientras hay una tarea en curso.
    def adobe_apps(self) -> list[str]:
        return self._adobe_apps()

    def cache_writing(self) -> bool:
        """Indica si se están escribiendo ficheros en la caché en este momento."""
        cache_dir = self._cfg.cache_dir
        if not cache_dir:
            return False
        try:
            return cache.is_being_written(cache_dir, time.time())
        except OSError as exc:
            raise ServiceError(
                f"No se pudo comprobar si se está escribiendo en la caché: {exc}. "
                "Comprueba que la carpeta de caché es accesible."
            ) from exc
