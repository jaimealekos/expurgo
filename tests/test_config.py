"""Pruebas del módulo config: carpeta de datos y configuración persistente."""

from __future__ import annotations

import json
import os
import sys

import pytest

from expurgo import config as cfgmod
from expurgo.config import (
    DATA_ENV,
    DEFAULT_UNREFERENCED_MIN_AGE_DAYS,
    Config,
    ConfigError,
    app_dir,
    config_path,
    data_dir,
    load_config,
    save_config,
)


def test_data_dir_uses_env_and_creates_folder(tmp_path, monkeypatch):
    target = tmp_path / "datos-custom"
    monkeypatch.setenv(DATA_ENV, str(target))
    result = data_dir()
    assert result == os.path.abspath(str(target))
    assert os.path.isdir(result)


def test_data_dir_defaults_to_repo_datos(tmp_path, monkeypatch):
    monkeypatch.delenv(DATA_ENV, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    fake_app = tmp_path / "app"
    monkeypatch.setattr(cfgmod, "app_dir", lambda: str(fake_app))
    result = data_dir()
    assert result == os.path.abspath(os.path.join(str(fake_app), "datos"))
    assert os.path.isdir(result)


def test_data_dir_default_is_repo_root_datos(monkeypatch):
    monkeypatch.delenv(DATA_ENV, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(cfgmod.__file__)))
    monkeypatch.setattr(os, "makedirs", lambda *a, **k: None)
    assert data_dir() == os.path.abspath(os.path.join(repo_root, "datos"))


def test_app_dir_frozen_uses_executable_folder(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Programa\Expurgo\Expurgo.exe")
    assert app_dir() == r"C:\Programa\Expurgo"


def test_config_path_inside_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv(DATA_ENV, str(tmp_path))
    assert config_path() == os.path.join(os.path.abspath(str(tmp_path)), "config.json")


def test_load_missing_file_returns_defaults(tmp_path):
    missing = tmp_path / "no-existe" / "config.json"
    assert load_config(str(missing)) == Config()


def test_save_and_load_roundtrip_with_unicode_and_backslashes(tmp_path):
    path = str(tmp_path / "sub" / "config.json")
    cfg = Config(
        cache_dir=r"D:\Vídeos\Caché Premiere",
        keep_projects=[r"D:\Proyectos\Niño\año 2026.prproj"],
        keep_media_prefixes=[r"E:\Medios\Canción\2025"],
        extra_projects=[r"C:\Extras\proyécto.prproj"],
        project_folders=[r"F:\Carpetas\España"],
        unreferenced_min_age_days=45,
        use_recycle_bin=True,
    )
    save_config(cfg, path)
    assert load_config(path) == cfg
    assert os.path.isfile(path)
    assert not os.path.exists(path + ".tmp")


def test_residual_tmp_does_not_break_load_or_save(tmp_path):
    path = str(tmp_path / "config.json")
    cfg = Config(cache_dir=r"C:\caché")
    save_config(cfg, path)
    with open(path + ".tmp", "w", encoding="utf-8") as handle:
        handle.write("contenido a medias")
    assert load_config(path) == cfg
    cfg2 = Config(cache_dir=r"D:\otra")
    save_config(cfg2, path)
    assert load_config(path) == cfg2
    assert not os.path.exists(path + ".tmp")


def test_corrupt_json_raises_config_error_with_path(tmp_path):
    path = str(tmp_path / "config.json")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("{ esto no es json")
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    message = str(exc.value)
    assert path in message
    assert message.startswith(f"config.json no válido ({path}): ")
    assert message.endswith(". Corrígelo o bórralo para empezar de cero.")


def test_non_object_json_raises_config_error(tmp_path):
    path = str(tmp_path / "config.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump([1, 2, 3], handle)
    with pytest.raises(ConfigError):
        load_config(path)


@pytest.mark.parametrize(
    "payload",
    [
        {"keep_projects": "no-lista"},
        {"keep_projects": [1, 2]},
        {"keep_media_prefixes": [None]},
        {"extra_projects": "x"},
        {"project_folders": [{}]},
        {"cache_dir": 5},
        {"unreferenced_min_age_days": -1},
        {"unreferenced_min_age_days": "30"},
        {"unreferenced_min_age_days": True},
        {"use_recycle_bin": "si"},
        {"use_recycle_bin": 1},
    ],
)
def test_wrong_field_type_raises_config_error(tmp_path, payload):
    path = str(tmp_path / "config.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    with pytest.raises(ConfigError) as exc:
        load_config(path)
    assert path in str(exc.value)


def test_unknown_keys_ignored_and_missing_keys_default(tmp_path):
    path = str(tmp_path / "config.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "cache_dir": r"C:\cache",
                "clave_rara": {"anidada": [1, 2]},
                "unreferenced_min_age_days": 0,
            },
            handle,
            ensure_ascii=False,
        )
    loaded = load_config(path)
    assert loaded.cache_dir == r"C:\cache"
    assert loaded.keep_projects == []
    assert loaded.keep_media_prefixes == []
    assert loaded.extra_projects == []
    assert loaded.project_folders == []
    assert loaded.unreferenced_min_age_days == 0
    assert loaded.use_recycle_bin is False
    assert DEFAULT_UNREFERENCED_MIN_AGE_DAYS == 30


def test_load_non_utf8_raises_config_error(tmp_path):
    path = tmp_path / "config.json"
    path.write_bytes(b"\xff\xfe\x00{")
    with pytest.raises(ConfigError):
        load_config(str(path))


def test_save_writes_readable_unicode(tmp_path):
    path = tmp_path / "config.json"
    save_config(Config(cache_dir=r"D:\Vídeos"), str(path))
    assert "Vídeos" in path.read_text(encoding="utf-8")
