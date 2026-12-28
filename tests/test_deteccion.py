"""Pruebas del módulo de detección."""

import os
import re
import subprocess

import pytest

from expurgo import deteccion
from expurgo.deteccion import (
    ADOBE_PROCESSES,
    AUTOSAVE_FOLDER,
    CacheLocation,
    find_cache_locations,
    is_cache_folder,
    list_projects_in,
    parse_prefs_mru,
    parse_registry_versions,
    parse_tasklist_csv,
    recent_projects,
    running_adobe_apps,
)


def _prefs_text(entries):
    """Construye texto de prefs con líneas MRU.Document.N para (n, ruta)."""
    return "".join(
        f"MRU.Document.{n}>\\\\?\\{path}<\n" for n, path in entries
    )


def test_parse_registry_versions_basico():
    result = parse_registry_versions(
        [("23.0", "C:\\A\\"), ("24.0", "C:\\B"), ("27.0", "")]
    )
    assert result == [
        CacheLocation("C:\\B", "registro · Common 24.0"),
        CacheLocation("C:\\A", "registro · Common 23.0"),
    ]


def test_parse_registry_versions_dedupe_y_orden_numerico():
    result = parse_registry_versions(
        [
            ("9.0", "C:\\Cache9"),
            ("10.0", "c:\\cache10"),
            ("24.0", "C:\\Otra\\"),
            ("25.0", "C:\\OTRA"),
        ]
    )
    assert result == [
        CacheLocation("C:\\OTRA", "registro · Common 25.0"),
        CacheLocation("c:\\cache10", "registro · Common 10.0"),
        CacheLocation("C:\\Cache9", "registro · Common 9.0"),
    ]
    # La ruta repetida (misma con distinta capitalización) queda solo una vez,
    # con la versión mayor: 25.0 gana a 24.0.
    assert len(result) == 3


def test_parse_prefs_mru_orden_y_filtrado():
    text = (
        "algo sin proyecto\n"
        "MRU.Document.2>\\\\?\\C:\\X\\b.prproj<\n"
        "MRU.Document.1>\\\\?\\C:\\X\\a.prproj<\n"
        "MRU.Document.3>C:\\X\\otro.txt<\n"
        "MRU.Document.4>\\\\?\\C:\\X\\A.PRPROJ<\n"
    )
    assert parse_prefs_mru(text) == ["C:\\X\\a.prproj", "C:\\X\\b.prproj"]


def test_parse_prefs_mru_sin_prefijo():
    text = "MRU.Document.1>C:\\Y\\proy.prproj<\n"
    assert parse_prefs_mru(text) == ["C:\\Y\\proy.prproj"]


def test_is_cache_folder(tmp_path):
    with_peak = tmp_path / "con_peak"
    (with_peak / "Peak Files").mkdir(parents=True)
    assert is_cache_folder(str(with_peak)) is True

    empty = tmp_path / "vacia"
    empty.mkdir()
    assert is_cache_folder(str(empty)) is False

    assert is_cache_folder(str(tmp_path / "no_existe")) is False


def test_list_projects_in_arbol(tmp_path):
    (tmp_path / "oficina.prproj").write_text("x", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "B.PRPROJ").write_text("x", encoding="utf-8")
    autosave = tmp_path / AUTOSAVE_FOLDER
    autosave.mkdir()
    (autosave / "c.prproj").write_text("x", encoding="utf-8")
    (tmp_path / "x.txt").write_text("x", encoding="utf-8")

    result = list_projects_in(str(tmp_path))
    assert result == sorted(
        [str(tmp_path / "oficina.prproj"), str(sub / "B.PRPROJ")]
    )


def test_list_projects_in_carpeta_inexistente(tmp_path):
    missing = str(tmp_path / "no_existe")
    with pytest.raises(
        FileNotFoundError,
        match=re.escape(f"No existe la carpeta de proyectos: {missing}"),
    ):
        list_projects_in(missing)


def test_parse_tasklist_csv():
    text = (
        '"explorer.exe","100","Console","1","10.000 K"\n'
        f'"{ADOBE_PROCESSES[0]}","1234","Console","1","200.000 K"\n'
        '"Adobe Media Encoder.exe","2000","Console","1","150.000 K"\n'
    )
    assert parse_tasklist_csv(text) == ["Adobe Premiere Pro", "Adobe Media Encoder"]
    assert parse_tasklist_csv('"explorer.exe","100","Console","1","10.000 K"\n') == []


def test_parse_tasklist_csv_sin_repetir():
    text = (
        '"Adobe Premiere Pro.exe","1","Console","1","1 K"\n'
        '"Adobe Premiere Pro.exe","2","Console","1","1 K"\n'
    )
    assert parse_tasklist_csv(text) == ["Adobe Premiere Pro"]


def test_recent_projects_orden_y_filtrado(tmp_path, monkeypatch):
    home = tmp_path / "home"
    docs = home
    (docs / "Adobe" / "Premiere Pro" / "24.0" / "Profile-A").mkdir(parents=True)
    (docs / "Adobe" / "Premiere Pro" / "27.0" / "Profile-B").mkdir(parents=True)

    p27 = tmp_path / "p27.prproj"
    p24 = tmp_path / "p24.prproj"
    p_shared = tmp_path / "shared.prproj"
    for p in (p27, p24, p_shared):
        p.write_text("x", encoding="utf-8")
    p_missing = tmp_path / "missing.prproj"

    prefs27 = docs / "Adobe" / "Premiere Pro" / "27.0" / "Profile-B" / "Adobe Premiere Pro Prefs"
    prefs27.write_text(
        _prefs_text([(1, str(p_shared)), (2, str(p27))]), encoding="utf-8"
    )
    prefs24 = docs / "Adobe" / "Premiere Pro" / "24.0" / "Profile-A" / "Adobe Premiere Pro Prefs"
    prefs24.write_text(
        _prefs_text([(1, str(p24)), (2, str(p_missing)), (3, str(p_shared))]),
        encoding="utf-8",
    )

    original_expanduser = os.path.expanduser
    monkeypatch.setattr(
        deteccion.os.path,
        "expanduser",
        lambda p: str(docs) if p == "~\\Documents" else original_expanduser(p),
    )

    assert recent_projects() == [str(p_shared), str(p27), str(p24)]


def test_find_cache_locations(tmp_path, monkeypatch):
    reg_cache = tmp_path / "reg_cache"
    default_root = tmp_path / "appdata"
    default_cache = default_root / "Adobe" / "Common"
    (reg_cache / "Media Cache").mkdir(parents=True)
    (default_cache / "Peak Files").mkdir(parents=True)
    missing = tmp_path / "no_existe"

    entries = [
        ("24.0", str(reg_cache), str(reg_cache)),
        ("25.0", str(missing), ""),
    ]
    monkeypatch.setattr(deteccion, "_registry_entries", lambda: entries)
    monkeypatch.setenv("APPDATA", str(default_root))
    monkeypatch.setattr(deteccion, "premiere_versions", lambda: ["24.0"])

    result = find_cache_locations()
    assert result == [
        CacheLocation(str(reg_cache), "registro · Premiere Pro 24.0"),
        CacheLocation(str(default_cache), "ubicación por defecto"),
    ]


def test_find_cache_locations_sin_resultados(tmp_path, monkeypatch):
    monkeypatch.setattr(deteccion, "_registry_entries", lambda: [])
    monkeypatch.setenv("APPDATA", str(tmp_path / "vacia"))
    assert find_cache_locations() == []


def test_running_adobe_apps_ok(monkeypatch):
    def fake_run(*args, **kwargs):
        assert args[0][:3] == ["tasklist", "/FO", "CSV"]
        return subprocess.CompletedProcess(
            args[0],
            0,
            stdout='"Adobe Premiere Pro.exe","1","Console","1","1 K"\n',
            stderr="",
        )

    monkeypatch.setattr(deteccion.subprocess, "run", fake_run)
    assert running_adobe_apps() == ["Adobe Premiere Pro"]


def test_running_adobe_apps_error(monkeypatch):
    def fake_run(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 1, stdout="", stderr="fallo")

    monkeypatch.setattr(deteccion.subprocess, "run", fake_run)
    with pytest.raises(
        RuntimeError,
        match=r"No se pudo comprobar si Premiere está abierto \(tasklist\): fallo",
    ):
        running_adobe_apps()


def test_prefer_premiere_puts_installed_versions_first():
    from expurgo.deteccion import CacheLocation, prefer_premiere
    locs = [
        CacheLocation("C:\\A", "registro · Common 27.0"),
        CacheLocation("C:\\B", "registro · Common 24.0"),
    ]
    result = prefer_premiere(locs, ["24.0", "23.0"])
    assert result == [
        CacheLocation("C:\\B", "registro · Premiere Pro 24.0"),
        CacheLocation("C:\\A", "registro · Common 27.0 (otra app de Adobe)"),
    ]


@pytest.mark.parametrize(
    "process, name",
    [
        ("AfterFX.exe", "Adobe After Effects"),
        ("Adobe Premiere Pro (Beta).exe", "Adobe Premiere Pro (Beta)"),
        ("Adobe Media Encoder (Beta).exe", "Adobe Media Encoder (Beta)"),
        ("AfterFX (Beta).exe", "Adobe After Effects (Beta)"),
    ],
)
def test_after_effects_y_betas_se_reconocen(process, name):
    assert parse_tasklist_csv(f'"{process}","1","Console","1","1 K"\n') == [name]


def test_parse_prefs_mru_unc_y_entidades():
    text = (
        r"<MRU.Document.1>\\?\UNC\srv\share\a.prproj</MRU.Document.1>"
        r"<MRU.Document.2>\\?\C:\X\b &amp; c.prproj</MRU.Document.2>"
    )
    assert parse_prefs_mru(text) == [r"\\srv\share\a.prproj", r"C:\X\b & c.prproj"]


def test_split_database(monkeypatch):
    entries = [
        ("23.0", "C:\\Junta\\", "c:\\junta"),
        ("24.0", "C:\\Partida", "D:\\Fichas\\"),
        ("25.0", "C:\\Sola", ""),
    ]
    monkeypatch.setattr(deteccion, "_registry_entries", lambda: entries)
    assert deteccion.split_database("C:\\Junta") == ""
    assert deteccion.split_database("c:\\partida\\") == "D:\\Fichas"
    assert deteccion.split_database("D:\\Fichas") == "C:\\Partida"
    assert deteccion.split_database("C:\\Sola") == ""
    assert deteccion.split_database("C:\\Otra") == ""
    assert deteccion.split_database("") == ""
