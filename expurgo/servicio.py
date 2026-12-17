"""Orquesta detección, análisis, selección, simulación y purga de la caché."""

from __future__ import annotations

import dataclasses
import os
import threading
import time
from typing import Callable

from expurgo import cache, config, deteccion, plan, proyectos, purga

NOT_ANALYZED_MESSAGE = "Analiza la caché primero."
SIMULATION_REQUIRED_MESSAGE = "Simula la purga con la selección actual antes de purgar."
SAMPLE_LIMIT = 50
MANUAL_SOURCE = "elegida a mano"


class ServiceError(Exception):
    """Error de uso del servicio de Expurgo."""


class NotAnalyzed(ServiceError):
    """Se intenta una operación que requiere un análisis previo."""


class SimulationRequired(ServiceError):
    """La purga no coincide con la última simulación."""


class PurgeBlocked(ServiceError):
    """Una aplicación de Adobe abierta impide purgar."""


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

    def _selection(self) -> plan.Selection:
        return plan.Selection(
            keep_projects=frozenset(
                cache.norm(path) for path in self._cfg.keep_projects
            ),
            keep_prefixes=tuple(self._cfg.keep_media_prefixes),
            unreferenced_min_age_days=self._cfg.unreferenced_min_age_days,
            now=time.time(),
        )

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
        return {
            "inventory": {
                "mcdb": len(inv.entries),
                "unreadable": len(inv.unreadable_mcdb),
                "files": len(inv.files),
                "project_dbs": len(inv.project_dbs),
                "elapsed_s": inv.elapsed_s,
            },
            "plan": plan.plan_to_dict(self._plan),
            "warnings": list(self._warnings),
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
        self._plan = plan.build_plan(
            self._inventory, self._projects, self._selection()
        )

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
            self._cfg.cache_dir = path
            config.save_config(self._cfg, self._config_path)
            self._clear_analysis()
            return self._state()

    def analyze(
        self,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> dict:
        with self._lock:
            if not self._cfg.cache_dir:
                raise ServiceError("Elige la carpeta de caché.")
            inventory = cache.scan_cache(self._cfg.cache_dir, progress, cancel)
            listed, warnings = self._list_projects(progress, cancel)
            apps = self._adobe_apps()
            self._inventory = inventory
            self._projects = listed
            self._warnings = warnings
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
            apps = self._adobe_apps()
            for change in changes:
                target = (
                    self._cfg.keep_projects
                    if change["kind"] == "project"
                    else self._cfg.keep_media_prefixes
                )
                _set_member(target, change["key"], change["keep"])
            config.save_config(self._cfg, self._config_path)
            self._simulated = None
            self._rebuild_plan()
            return self._view(apps)

    def add_project(self, path: str) -> None:
        with self._lock:
            if not os.path.isfile(path) or not path.lower().endswith(".prproj"):
                raise ServiceError(f"No es un proyecto .prproj existente: {path}")
            _add_member(self._cfg.extra_projects, path)
            config.save_config(self._cfg, self._config_path)

    def add_project_folder(self, folder: str) -> None:
        with self._lock:
            if not os.path.isdir(folder):
                raise ServiceError(f"No existe la carpeta de proyectos: {folder}")
            _add_member(self._cfg.project_folders, folder)
            config.save_config(self._cfg, self._config_path)

    def remove_project(self, path: str) -> None:
        with self._lock:
            previous_keep = list(self._cfg.keep_projects)
            _remove_member(self._cfg.extra_projects, path)
            _remove_member(self._cfg.keep_projects, path)
            config.save_config(self._cfg, self._config_path)
            if self._cfg.keep_projects != previous_keep:
                self._simulated = None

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
                self._cfg.unreferenced_min_age_days = unreferenced_min_age_days
            if use_recycle_bin is not None:
                self._cfg.use_recycle_bin = use_recycle_bin
            config.save_config(self._cfg, self._config_path)
            if self._inventory is not None:
                self._simulated = None
                self._rebuild_plan()
            return self._state()

    def simulate(self) -> dict:
        with self._lock:
            self._require_analyzed()
            simulated = plan.build_plan(
                self._inventory, self._projects, self._selection()
            )
            self._plan = simulated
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
        with self._lock:
            self._require_analyzed()
            if self._simulated is None or fingerprint != self._simulated.fingerprint:
                raise SimulationRequired(SIMULATION_REQUIRED_MESSAGE)
            apps = self._adobe_apps()
            if apps:
                raise PurgeBlocked(
                    f"Cierra {', '.join(apps)} antes de purgar: usan la caché."
                )
            report: Callable[[int, int], None] | None = None
            if progress is not None:

                def report(done: int, total: int) -> None:
                    progress("purga", done, total)

            result = purga.execute_plan(
                self._simulated,
                self._cfg.cache_dir,
                self._cfg.use_recycle_bin,
                self._log_path,
                progress=report,
                cancel=cancel,
            )
            self._clear_analysis()
            data = dataclasses.asdict(result)
            data["skipped"] = [list(item) for item in data["skipped"]]
            return data

    def history(self) -> list[dict]:
        with self._lock:
            return purga.read_history(self._log_path)

    def adobe_apps(self) -> list[str]:
        with self._lock:
            return self._adobe_apps()
