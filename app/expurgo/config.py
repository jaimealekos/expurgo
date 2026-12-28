"""Carpeta portátil de datos y configuración persistente de Expurgo."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field

DATA_ENV = "EXPURGO_DATOS"
DEFAULT_UNREFERENCED_MIN_AGE_DAYS = 30
ARCHIVE_FOLDER = "Cache_Archivo"


class ConfigError(Exception):
    """Configuración persistente ausente, ilegible o con valores no válidos."""


def app_dir() -> str:
    """Carpeta del programa: la del ejecutable empaquetado o la raíz del repositorio."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def data_dir() -> str:
    """Carpeta de datos (variable de entorno o `datos` junto al programa); la crea si falta."""
    env_value = os.environ.get(DATA_ENV)
    path = env_value if env_value else os.path.join(app_dir(), "datos")
    path = os.path.abspath(path)
    os.makedirs(path, exist_ok=True)
    return path


def default_archive_dir() -> str:
    """Carpeta de archivo de fotos por defecto, junto al programa."""
    return os.path.join(app_dir(), ARCHIVE_FOLDER)


def config_path() -> str:
    """Ruta del fichero de configuración dentro de la carpeta de datos."""
    return os.path.join(data_dir(), "config.json")


@dataclass
class Config:
    """Configuración persistente de la aplicación."""

    cache_dir: str = ""
    keep_projects: list[str] = field(default_factory=list)
    keep_media_prefixes: list[str] = field(default_factory=list)
    extra_projects: list[str] = field(default_factory=list)
    project_folders: list[str] = field(default_factory=list)
    unreferenced_min_age_days: int = DEFAULT_UNREFERENCED_MIN_AGE_DAYS
    use_recycle_bin: bool = False
    archive_dir: str = ""
    reference_photo: str = ""
    dirt_limit_gb: int = 5


def _error(path: str, reason: str) -> ConfigError:
    return ConfigError(
        f"config.json no válido ({path}): {reason}. "
        "Corrígelo o bórralo para empezar de cero."
    )


def _string_list(data: dict, key: str, path: str) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _error(path, f"'{key}' debe ser una lista de textos")
    return list(value)


def _parse_config(data: dict, path: str) -> Config:
    defaults = Config()
    cache_dir = data.get("cache_dir", defaults.cache_dir)
    if not isinstance(cache_dir, str):
        raise _error(path, "'cache_dir' debe ser texto")
    min_age = data.get(
        "unreferenced_min_age_days", defaults.unreferenced_min_age_days
    )
    if type(min_age) is not int or min_age < 0:
        raise _error(path, "'unreferenced_min_age_days' debe ser un entero ≥ 0")
    recycle = data.get("use_recycle_bin", defaults.use_recycle_bin)
    if not isinstance(recycle, bool):
        raise _error(path, "'use_recycle_bin' debe ser booleano (true/false)")
    archive_dir = data.get("archive_dir", defaults.archive_dir)
    if not isinstance(archive_dir, str):
        raise _error(path, "'archive_dir' debe ser texto")
    reference_photo = data.get("reference_photo", defaults.reference_photo)
    if not isinstance(reference_photo, str):
        raise _error(path, "'reference_photo' debe ser texto")
    dirt_limit_gb = data.get("dirt_limit_gb", defaults.dirt_limit_gb)
    if type(dirt_limit_gb) is not int or dirt_limit_gb < 0:
        raise _error(path, "'dirt_limit_gb' debe ser un entero ≥ 0")
    return Config(
        cache_dir=cache_dir,
        keep_projects=_string_list(data, "keep_projects", path),
        keep_media_prefixes=_string_list(data, "keep_media_prefixes", path),
        extra_projects=_string_list(data, "extra_projects", path),
        project_folders=_string_list(data, "project_folders", path),
        unreferenced_min_age_days=min_age,
        use_recycle_bin=recycle,
        archive_dir=archive_dir,
        reference_photo=reference_photo,
        dirt_limit_gb=dirt_limit_gb,
    )


def load_config(path: str | None = None) -> Config:
    """Lee la configuración; si el fichero no existe devuelve los valores por defecto."""
    target = path if path is not None else config_path()
    try:
        with open(target, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError) as exc:
        raise _error(target, str(exc)) from exc
    if not isinstance(data, dict):
        raise _error(target, "la raíz debe ser un objeto JSON")
    return _parse_config(data, target)


def save_config(cfg: Config, path: str | None = None) -> None:
    """Guarda la configuración de forma atómica mediante `path + '.tmp'` y `os.replace`."""
    target = path if path is not None else config_path()
    parent = os.path.dirname(os.path.abspath(target))
    try:
        os.makedirs(parent, exist_ok=True)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(asdict(cfg), handle, ensure_ascii=False, indent=2)
        os.replace(tmp, target)
    except OSError as exc:
        raise ConfigError(
            f"No se pudo guardar config.json ({target}): {exc}. "
            "Revisa permisos y espacio."
        ) from exc
