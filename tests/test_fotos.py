"""Pruebas del módulo de fotos."""

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
from datetime import date
from pathlib import Path

import pytest

import expurgo.fotos as fotos
from tests.fabrica import make_file


def make_cache_files(root: str, layout: dict[str, int]) -> dict[str, str]:
    paths: dict[str, str] = {}
    for rel, size in layout.items():
        paths[rel] = make_file(os.path.join(root, *rel.split("\\")), size)
    return paths


def contents_for(cache_root: str, groups=None, membership=None, originals=None) -> fotos.Contents:
    return fotos.Contents(
        files=fotos.walk_cache(cache_root),
        groups=list(groups or []),
        membership=dict(membership or {}),
        originals=dict(originals or {}),
    )


def make_junction(link, target) -> None:
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or not os.path.isjunction(str(link)):
        pytest.skip("No se pudo crear la junction")


def test_walk_cache_only_managed_folders(tmp_path):
    cache = tmp_path / "cache"
    paths = make_cache_files(
        str(cache),
        {
            "Media Cache\\a.dat": 10,
            "Media Cache Files\\b.cfa": 20,
            "Peak Files\\c.pek": 30,
            "Analyzer Cache Files\\d.pek": 40,
        },
    )
    make_file(str(cache / "suelto.txt"), 5)
    make_file(str(cache / "Otra Carpeta" / "fuera.dat"), 5)

    found = fotos.walk_cache(str(cache))

    assert len(found) == 4
    rels = {live.rel for live in found.values()}
    assert rels == {
        "Media Cache\\a.dat",
        "Media Cache Files\\b.cfa",
        "Peak Files\\c.pek",
        "Analyzer Cache Files\\d.pek",
    }
    for rel, path in paths.items():
        live = found[rel.lower()]
        assert live.size == os.path.getsize(path)
        assert live.mtime_ns == os.stat(path).st_mtime_ns


def test_walk_cache_missing_root_raises(tmp_path):
    with pytest.raises(fotos.PhotoError):
        fotos.walk_cache(str(tmp_path / "no-existe"))


def test_photo_title_invalid_names(tmp_path):
    day = date(2026, 12, 23)
    assert fotos.photo_title("  trabajo  ", day) == "2026.12.23 - trabajo"
    for bad in ("", "   ", "a" * 81, "con/punto", "a\\b", "x:y", "a*b", "a?b",
                "a<b", "a>b", "a|b", 'a"b', "control\x01", "acaba."):
        with pytest.raises(fotos.PhotoError):
            fotos.photo_title(bad, day)


def test_create_full_photo_matches_source(tmp_path):
    cache = tmp_path / "cache"
    source_paths = make_cache_files(str(cache), {
        "Media Cache\\a.dat": 11,
        "Media Cache Files\\b.cfa": 22,
        "Peak Files\\c.pek": 33,
        "Analyzer Cache Files\\d.pek": 44,
    })
    old_ns = 1_400_000_000_000_000_000
    for path in source_paths.values():
        os.utime(path, ns=(old_ns, old_ns))
    groups = [fotos.Group("project", "C:\\proy\\p.prproj", "Proyecto P")]
    files = fotos.walk_cache(str(cache))
    keys = list(files)
    contents = fotos.Contents(
        files=files,
        groups=groups,
        membership={keys[0]: (0,)},
        originals={"C:\\proy\\video.mp4": tuple(keys)},
    )
    archive = tmp_path / "archivo"
    seen: list[tuple[int, int]] = []

    summary = fotos.create_photo(
        str(archive), "trabajo", fotos.KIND_FULL, "nota de prueba", str(cache), contents,
        progress=lambda done, total: seen.append((done, total)),
    )

    assert summary.error == ""
    assert summary.title.endswith(" - trabajo")
    assert summary.kind == fotos.KIND_FULL
    assert summary.note == "nota de prueba"
    assert summary.updated == ""
    assert summary.files == 4
    assert summary.bytes == 110
    assert summary.linked_bytes == 0
    assert seen and seen[-1][0] == seen[-1][1]
    folder = summary.folder
    for name in ("foto.json", "inventario.json", "descripcion.md"):
        assert os.path.isfile(os.path.join(folder, name))
    for key, live in contents.files.items():
        copied = os.path.join(folder, "cache", *live.rel.split("\\"))
        assert os.path.isfile(copied)
        assert os.path.getsize(copied) == live.size
        assert abs(os.stat(copied).st_mtime_ns - live.mtime_ns) <= fotos.MTIME_TOLERANCE_NS
    loaded = fotos.load_contents(fotos.get_photo(str(archive), summary.title))
    assert loaded == contents
    description = open(os.path.join(folder, "descripcion.md"), encoding="utf-8").read()
    assert "trabajo" in description
    assert "nota de prueba" in description
    assert "Proyecto P" in description
    assert "no se suman" in description


def test_invalid_and_duplicate_titles_create_nothing(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 10})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"
    first = fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)
    before = sorted(os.listdir(archive))

    with pytest.raises(fotos.PhotoError):
        fotos.create_photo(str(archive), "FOTO", fotos.KIND_FULL, "", str(cache), contents)
    with pytest.raises(fotos.PhotoError):
        fotos.create_photo(str(archive), "malo/punto", fotos.KIND_FULL, "", str(cache), contents)
    with pytest.raises(fotos.PhotoError):
        fotos.create_photo(str(archive), "acaba.", fotos.KIND_FULL, "", str(cache), contents)

    assert sorted(os.listdir(archive)) == before
    assert len(fotos.list_photos(str(archive))) == 1
    assert fotos.get_photo(str(archive), first.title).title == first.title


def test_second_photo_links_identical_and_delete_first_keeps_second(tmp_path):
    fixed_ns = 1_700_000_000_000_000_000
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {
        "Media Cache Files\\same.cfa": 15,
        "Media Cache Files\\changed.cfa": 25,
    })
    make_cache_files(str(cache2), {
        "Media Cache Files\\same.cfa": 15,
        "Media Cache Files\\changed.cfa": 35,
    })
    for root in (cache1, cache2):
        os.utime(root / "Media Cache Files" / "same.cfa", ns=(fixed_ns, fixed_ns))
    archive = tmp_path / "archivo"
    c1 = contents_for(str(cache1))
    c2 = contents_for(str(cache2))

    first = fotos.create_photo(str(archive), "primera", fotos.KIND_FULL, "", str(cache1), c1)
    second = fotos.create_photo(str(archive), "segunda", fotos.KIND_FULL, "", str(cache2), c2)

    first_same = os.path.join(first.folder, "cache", "Media Cache Files", "same.cfa")
    second_same = os.path.join(second.folder, "cache", "Media Cache Files", "same.cfa")
    second_changed = os.path.join(second.folder, "cache", "Media Cache Files", "changed.cfa")
    source_same = str(cache2 / "Media Cache Files" / "same.cfa")
    source_changed = str(cache2 / "Media Cache Files" / "changed.cfa")

    assert os.path.samefile(first_same, second_same)
    assert not os.path.samefile(second_same, source_same)
    assert not os.path.samefile(second_changed, source_changed)
    assert second.linked_bytes == 15

    fotos.delete_photo(str(archive), first.title)
    remaining = fotos.get_photo(str(archive), second.title)
    loaded = fotos.load_contents(remaining)
    fotos.check_files(remaining, loaded, loaded.files.keys())


def test_cancel_and_copy_failure_leave_no_photo_or_creating(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 100, "Media Cache\\b.dat": 100})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"
    archive.mkdir()
    leftover = archive / ".creando-viejo"
    leftover.mkdir()
    leftover_file = leftover / "resto"
    leftover_file.write_text("x", encoding="utf-8")
    cancel = threading.Event()

    def on_progress(done, total):
        cancel.set()

    with pytest.raises(fotos.cache.AnalysisCancelled):
        fotos.create_photo(
            str(archive), "cancelada", fotos.KIND_FULL, "", str(cache), contents,
            progress=on_progress, cancel=cancel,
        )
    assert not leftover.exists()
    assert fotos.list_photos(str(archive)) == []
    assert not any(name.startswith(".creando-") for name in os.listdir(archive))

    def broken_copy(*args, **kwargs):
        raise fotos.PhotoError("fallo de copia simulado")

    original = fotos.copy_file
    fotos.copy_file = broken_copy
    try:
        with pytest.raises(fotos.PhotoError):
            fotos.create_photo(str(archive), "fallida", fotos.KIND_FULL, "", str(cache), contents)
    finally:
        fotos.copy_file = original
    assert fotos.list_photos(str(archive)) == []
    assert not any(name.startswith(".creando-") for name in os.listdir(archive))


def test_source_size_mismatch_raises(tmp_path):
    cache = tmp_path / "cache"
    paths = make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 10})
    contents = contents_for(str(cache))
    make_file(paths["Media Cache Files\\a.cfa"], 99)
    with pytest.raises(fotos.PhotoError, match="ha cambiado"):
        fotos.create_photo(
            str(tmp_path / "archivo"), "cambiada", fotos.KIND_FULL, "", str(cache), contents
        )


def test_insufficient_space_raises(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 10})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"

    class Usage:
        free = 0

    monkeypatch.setattr(fotos.shutil, "disk_usage", lambda path: Usage())
    monkeypatch.setattr(fotos, "copy_file", lambda *args, **kwargs: pytest.fail("no debe copiar"))
    with pytest.raises(fotos.PhotoError, match="No hay espacio suficiente"):
        fotos.create_photo(str(archive), "sin_espacio", fotos.KIND_FULL, "", str(cache), contents)
    assert fotos.list_photos(str(archive)) == []
    assert not any(name.startswith(".creando-") for name in os.listdir(archive))


BAD_RELS = (
    "..\\..\\x", "C:\\x", "Otra\\x", "Media Cache\\..\\x", "Media Cache",
    "Media Cache\\a:s", "Media Cache\\carpeta.\\f", "Media Cache\\carpeta \\f",
    "Media Cache\\a\x00b", "Media Cache\\a\nb", "Media Cache\\a\x7f",
)


@pytest.mark.parametrize("bad", BAD_RELS)
def test_check_rel_rejects_bad_paths(bad):
    with pytest.raises(fotos.PhotoError):
        fotos.check_rel(bad)


def test_check_rel_accepts_managed_path():
    fotos.check_rel("media cache files\\sub\\a.cfa")


def test_load_contents_rejects_bad_relative_paths(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 10})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)
    inventario_path = os.path.join(summary.folder, "inventario.json")
    original = json.loads(open(inventario_path, encoding="utf-8").read())
    key = next(iter(original["files"]))
    for bad in BAD_RELS:
        data = json.loads(json.dumps(original))
        data["files"] = {fotos.cache.norm(bad): {**original["files"][key], "rel": bad}}
        with open(inventario_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        with pytest.raises(fotos.PhotoError):
            fotos.load_contents(summary)
    data = json.loads(json.dumps(original))
    data["files"]["clave falsa"] = data["files"].pop(key)
    with open(inventario_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    with pytest.raises(fotos.PhotoError):
        fotos.load_contents(summary)


def test_corrupt_foto_json_listed_with_error_and_get_raises(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 10})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)
    with open(os.path.join(summary.folder, "foto.json"), "w", encoding="utf-8") as handle:
        handle.write("{corrupto")

    listed = fotos.list_photos(str(archive))
    assert len(listed) == 1
    assert listed[0].error != ""
    assert listed[0].created == ""
    with pytest.raises(fotos.PhotoError):
        fotos.get_photo(str(archive), summary.title)


def test_archive_inside_cache_raises(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 10})
    contents = contents_for(str(cache))
    with pytest.raises(fotos.PhotoError):
        fotos.create_photo(
            str(cache / "fotos"), "foto", fotos.KIND_FULL, "", str(cache), contents
        )
    with pytest.raises(fotos.PhotoError):
        fotos.create_photo(str(cache), "foto", fotos.KIND_FULL, "", str(cache), contents)


def test_long_destination_roundtrip_and_delete(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 12})
    contents = contents_for(str(cache))
    archive = tmp_path / ("a" * 70) / ("b" * 70) / ("c" * 70) / ("d" * 70)
    assert len(str(archive)) > 260
    summary = fotos.create_photo(str(archive), "larga", fotos.KIND_FULL, "", str(cache), contents)
    assert len(summary.folder) > 260
    assert not summary.folder.startswith("\\\\?\\")
    assert fotos.long_path(summary.folder).startswith("\\\\?\\")
    assert os.path.isfile(fotos.long_path(os.path.join(summary.folder, "foto.json")))
    loaded = fotos.load_contents(fotos.get_photo(str(archive), summary.title))
    fotos.check_files(summary, loaded, loaded.files.keys())
    fotos.delete_photo(str(archive), summary.title)
    assert not os.path.exists(fotos.long_path(summary.folder))
    assert fotos.list_photos(str(archive)) == []


def test_link_failure_falls_back_to_copy(tmp_path, monkeypatch):
    fixed_ns = 1_700_000_000_000_000_000
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {"Media Cache Files\\same.cfa": 15})
    make_cache_files(str(cache2), {"Media Cache Files\\same.cfa": 15})
    for root in (cache1, cache2):
        os.utime(root / "Media Cache Files" / "same.cfa", ns=(fixed_ns, fixed_ns))
    archive = tmp_path / "archivo"
    first = fotos.create_photo(
        str(archive), "primera", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )

    def fail_link(*args, **kwargs):
        raise OSError("enlaces no disponibles")

    monkeypatch.setattr(fotos.os, "link", fail_link)
    second = fotos.create_photo(
        str(archive), "segunda", fotos.KIND_FULL, "", str(cache2), contents_for(str(cache2))
    )
    assert second.linked_bytes == 0
    second_file = os.path.join(second.folder, "cache", "Media Cache Files", "same.cfa")
    first_file = os.path.join(first.folder, "cache", "Media Cache Files", "same.cfa")
    assert not os.path.samefile(first_file, second_file)
    loaded = fotos.load_contents(second)
    fotos.check_files(second, loaded, loaded.files.keys())


def test_update_adds_and_replaces_keeping_other_photo_version(tmp_path):
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {
        "Media Cache Files\\keep.cfa": 10,
        "Media Cache Files\\changed.cfa": 20,
    })
    make_cache_files(str(cache2), {
        "Media Cache Files\\changed.cfa": 25,
        "Media Cache Files\\new.cfa": 30,
    })
    archive = tmp_path / "archivo"
    c1 = contents_for(
        str(cache1),
        groups=[fotos.Group("project", "C:\\p1.prproj", "P1")],
    )
    keep_key = next(key for key in c1.files if key.endswith("keep.cfa"))
    c1.membership = {keep_key: (0,)}
    first = fotos.create_photo(str(archive), "primera", fotos.KIND_FULL, "n", str(cache1), c1)
    second = fotos.create_photo(str(archive), "segunda", fotos.KIND_FULL, "n", str(cache1), c1)

    c2 = contents_for(
        str(cache2),
        groups=[fotos.Group("project", "C:\\p2.prproj", "P2")],
    )
    changed_key = next(key for key in c2.files if key.endswith("changed.cfa"))
    new_key = next(key for key in c2.files if key.endswith("new.cfa"))
    c2.membership = {changed_key: (0,)}
    c2.originals = {"C:\\otro\\medio.mp4": (new_key,)}

    updated = fotos.update_photo(str(archive), first.title, str(cache2), c2)

    assert updated.files == 3
    assert updated.bytes == 65
    assert updated.updated != ""
    loaded = fotos.load_contents(updated)
    keys = {live.rel for live in loaded.files.values()}
    assert keys == {
        "Media Cache Files\\keep.cfa",
        "Media Cache Files\\changed.cfa",
        "Media Cache Files\\new.cfa",
    }
    fotos.check_files(updated, loaded, loaded.files.keys())
    changed_path = os.path.join(updated.folder, "cache", "Media Cache Files", "changed.cfa")
    assert os.path.getsize(changed_path) == 25
    sizes = {live.rel: live.size for live in loaded.files.values()}
    assert sizes["Media Cache Files\\keep.cfa"] == 10
    assert sizes["Media Cache Files\\new.cfa"] == 30
    assert [group.label for group in loaded.groups] == ["P1", "P2"]
    assert loaded.membership[changed_key] == (1,)
    assert loaded.membership[keep_key] == (0,)
    assert loaded.originals["C:\\otro\\medio.mp4"] == (new_key,)
    description = open(os.path.join(updated.folder, "descripcion.md"), encoding="utf-8").read()
    assert "3 ficheros" in description
    assert len(fotos.list_photos(str(archive))) == 2

    second_after = fotos.get_photo(str(archive), second.title)
    second_loaded = fotos.load_contents(second_after)
    fotos.check_files(second_after, second_loaded, second_loaded.files.keys())
    second_changed = os.path.join(second_after.folder, "cache", "Media Cache Files", "changed.cfa")
    assert os.path.getsize(second_changed) == 20


def test_update_cut_before_and_after_mark(tmp_path, monkeypatch):
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {
        "Media Cache Files\\a.cfa": 10,
        "Media Cache Files\\changed.cfa": 20,
    })
    make_cache_files(str(cache2), {
        "Media Cache Files\\changed.cfa": 25,
        "Media Cache Files\\b.cfa": 30,
    })
    c1 = contents_for(str(cache1))
    c2 = contents_for(str(cache2))
    real_replace = fotos.os.replace
    # 2 copias (replace del .parcial), 1 marca y 5 movimientos = 8 llamadas.
    for fail_at in range(1, 9):
        archive = tmp_path / f"archivo_{fail_at}"
        created = fotos.create_photo(
            str(archive), "foto", fotos.KIND_FULL, "", str(cache1), c1
        )
        calls = {"count": 0}

        def fake_replace(src, dst, _fail_at=fail_at, _calls=calls):
            _calls["count"] += 1
            if _calls["count"] == _fail_at:
                raise OSError("corte simulado")
            return real_replace(src, dst)

        monkeypatch.setattr(fotos.os, "replace", fake_replace)
        with pytest.raises(fotos.PhotoError):
            fotos.update_photo(str(archive), created.title, str(cache2), c2)
        monkeypatch.setattr(fotos.os, "replace", real_replace)

        fotos._finish_update(created.folder)
        photo = fotos.get_photo(str(archive), created.title)
        loaded = fotos.load_contents(photo)
        fotos.check_files(photo, loaded, loaded.files.keys())
        if fail_at <= 3:
            assert photo.updated == ""
            assert photo.files == 2
            assert photo.bytes == 30
            assert {live.rel for live in loaded.files.values()} == {
                "Media Cache Files\\a.cfa",
                "Media Cache Files\\changed.cfa",
            }
            assert os.path.getsize(os.path.join(
                photo.folder, "cache", "Media Cache Files", "changed.cfa"
            )) == 20
        else:
            assert photo.updated != ""
            assert photo.files == 3
            assert photo.bytes == 65
            assert os.path.getsize(os.path.join(
                photo.folder, "cache", "Media Cache Files", "changed.cfa"
            )) == 25
        assert not os.path.exists(os.path.join(photo.folder, ".actualizando"))


def test_get_photo_discards_update_without_mark(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 10})
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(
        str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents_for(str(cache))
    )
    staging = os.path.join(summary.folder, ".actualizando")
    os.makedirs(os.path.join(staging, "cache"), exist_ok=True)
    make_file(os.path.join(staging, "cache", "Media Cache Files", "nuevo.cfa"), 5)

    photo = fotos.get_photo(str(archive), summary.title)
    assert os.path.exists(staging)

    updated = fotos.update_photo(
        str(archive), summary.title, str(cache), contents_for(str(cache))
    )

    assert not os.path.exists(staging)
    assert updated.files == 1


def test_delete_rejects_bad_titles_and_deletes_normal_and_broken(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 10})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"
    first = fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)
    second = fotos.create_photo(str(archive), "otra", fotos.KIND_FULL, "", str(cache), contents)
    with open(os.path.join(second.folder, "foto.json"), "w", encoding="utf-8") as handle:
        handle.write("{roto")

    for bad in ("..", ".", "", "a/b", "a\\b", "C:\\x"):
        with pytest.raises(fotos.PhotoError):
            fotos.delete_photo(str(archive), bad)
    assert len(os.listdir(archive)) == 2

    fotos.delete_photo(str(archive), first.title)
    assert not os.path.exists(first.folder)
    fotos.delete_photo(str(archive), second.title)
    assert not os.path.exists(second.folder)
    assert os.listdir(archive) == []


def test_list_photos_os_error_becomes_photoerror(tmp_path, monkeypatch):
    archive = tmp_path / "archivo"
    archive.mkdir()
    real_scandir = os.scandir

    def fail_scandir(path):
        if str(archive).lower() in str(path).lower():
            raise PermissionError("sin acceso")
        return real_scandir(path)

    monkeypatch.setattr(fotos.os, "scandir", fail_scandir)
    with pytest.raises(fotos.PhotoError) as exc:
        fotos.list_photos(str(archive))
    message = str(exc.value)
    assert str(archive) in message
    assert "sin acceso" in message


def test_link_sources_checks_real_file_and_skips_pending_update(tmp_path):
    fixed_ns = 1_700_000_000_000_000_000
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {"Media Cache Files\\same.cfa": 20})
    make_cache_files(str(cache2), {"Media Cache Files\\same.cfa": 20})
    for root in (cache1, cache2):
        os.utime(root / "Media Cache Files" / "same.cfa", ns=(fixed_ns, fixed_ns))
    archive = tmp_path / "archivo"
    first = fotos.create_photo(
        str(archive), "primera", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    first_file = os.path.join(first.folder, "cache", "Media Cache Files", "same.cfa")
    with open(first_file, "r+b") as handle:
        handle.truncate(5)
    second = fotos.create_photo(
        str(archive), "segunda", fotos.KIND_FULL, "", str(cache2), contents_for(str(cache2))
    )
    second_file = os.path.join(second.folder, "cache", "Media Cache Files", "same.cfa")
    assert not os.path.samefile(first_file, second_file)
    assert second.linked_bytes == 0
    loaded = fotos.load_contents(second)
    fotos.check_files(second, loaded, loaded.files.keys())

    archive2 = tmp_path / "archivo2"
    p1 = fotos.create_photo(
        str(archive2), "con_corte", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    # Actualización marcada que no se puede terminar: de esa foto no se enlaza.
    staging = Path(p1.folder) / ".actualizando"
    staging.mkdir()
    (staging / "foto.json").write_text("{}", encoding="utf-8")
    (staging / "inventario.json").write_text("esto no es JSON", encoding="utf-8")
    p2 = fotos.create_photo(
        str(archive2), "nueva", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    p1_file = os.path.join(p1.folder, "cache", "Media Cache Files", "same.cfa")
    p2_file = os.path.join(p2.folder, "cache", "Media Cache Files", "same.cfa")
    assert not os.path.samefile(p1_file, p2_file)
    assert p2.linked_bytes == 0
    loaded2 = fotos.load_contents(p2)
    fotos.check_files(p2, loaded2, loaded2.files.keys())


def test_copy_file_does_not_delete_foreign_partial(tmp_path):
    source = tmp_path / "origen.bin"
    source.write_bytes(b"datos")
    target = tmp_path / "destino.bin"
    partial = tmp_path / "destino.bin.parcial"
    partial.write_bytes(b"ajeno")
    written = fotos.copy_file(str(source), str(target), 1_700_000_000_000_000_000)
    assert written == len(b"datos")
    assert partial.read_bytes() == b"ajeno"
    assert target.read_bytes() == b"datos"
    assert not [name for name in os.listdir(tmp_path) if name.startswith(".expurgo-")]


def test_update_recopies_missing_or_wrong_size_photo_file(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 20})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)
    photo_file = os.path.join(summary.folder, "cache", "Media Cache Files", "a.cfa")

    os.remove(photo_file)
    updated = fotos.update_photo(str(archive), summary.title, str(cache), contents)
    loaded = fotos.load_contents(updated)
    fotos.check_files(updated, loaded, loaded.files.keys())
    assert os.path.getsize(photo_file) == 20

    with open(photo_file, "wb") as handle:
        handle.write(b"corto")
    updated_again = fotos.update_photo(str(archive), summary.title, str(cache), contents)
    loaded_again = fotos.load_contents(updated_again)
    fotos.check_files(updated_again, loaded_again, loaded_again.files.keys())
    assert os.path.getsize(photo_file) == 20


def test_create_os_errors_become_photoerror(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 20})
    contents = contents_for(str(cache))
    archive = tmp_path / "archivo"

    def fail_usage(path):
        raise PermissionError("sin acceso")

    with monkeypatch.context() as patch:
        patch.setattr(fotos.shutil, "disk_usage", fail_usage)
        with pytest.raises(fotos.PhotoError, match="No se pudo consultar el espacio libre"):
            fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)

    def fail_makedirs(path, exist_ok=False):
        raise PermissionError("sin permisos")

    with monkeypatch.context() as patch:
        patch.setattr(fotos.os, "makedirs", fail_makedirs)
        with pytest.raises(fotos.PhotoError, match="archivo"):
            fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)

    def fail_inventory(path, data):
        raise PermissionError("disco lleno")

    with monkeypatch.context() as patch:
        patch.setattr(fotos, "_write_json", fail_inventory)
        with pytest.raises(fotos.PhotoError, match="No se pudo crear"):
            fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)
    assert fotos.list_photos(str(archive)) == []
    assert not any(name.startswith(".creando-") for name in os.listdir(archive))


def test_description_counts_original_media_and_files(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {
        "Media Cache Files\\a.cfa": 10,
        "Media Cache Files\\b.cfa": 20,
    })
    files = fotos.walk_cache(str(cache))
    keys = sorted(files)
    contents = fotos.Contents(
        files=files,
        groups=[fotos.Group("project", "C:\\p.prproj", "Proyecto")],
        membership={keys[0]: (0,), keys[1]: (0,)},
        originals={"C:\\v1.mov": (keys[0], keys[1])},
    )
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents)
    description = open(os.path.join(summary.folder, "descripcion.md"), encoding="utf-8").read()
    assert "1 medios, 2 ficheros, 30 B" in description


def test_update_calls_finish_update_after_mark(tmp_path, monkeypatch):
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {"Media Cache Files\\a.cfa": 10})
    make_cache_files(str(cache2), {"Media Cache Files\\b.cfa": 20})
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(
        str(archive), "foto", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    calls: list[bool] = []
    real_finish = fotos._finish_update

    def spy(folder):
        marked = os.path.isfile(os.path.join(folder, ".actualizando", "foto.json"))
        calls.append(marked)
        return real_finish(folder)

    monkeypatch.setattr(fotos, "_finish_update", spy)
    fotos.update_photo(str(archive), summary.title, str(cache2), contents_for(str(cache2)))
    assert True in calls


def test_delete_requires_foto_json(tmp_path):
    archive = tmp_path / "archivo"
    folder = archive / "2026.01.01 - sin_foto"
    folder.mkdir(parents=True)
    other = folder / "otro.txt"
    other.write_text("no borrar", encoding="utf-8")
    with pytest.raises(fotos.PhotoError):
        fotos.delete_photo(str(archive), folder.name)
    assert other.exists()
    assert (archive / folder.name).exists()


def test_link_failure_after_successful_probe_copies(tmp_path, monkeypatch):
    fixed_ns = 1_700_000_000_000_000_000
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    layout = {
        "Media Cache Files\\a.cfa": 10,
        "Media Cache Files\\b.cfa": 20,
    }
    make_cache_files(str(cache1), layout)
    make_cache_files(str(cache2), layout)
    for root in (cache1, cache2):
        for name in ("a.cfa", "b.cfa"):
            os.utime(root / "Media Cache Files" / name, ns=(fixed_ns, fixed_ns))
    archive = tmp_path / "archivo"
    first = fotos.create_photo(
        str(archive), "primera", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    real_link = os.link
    calls = {"count": 0}

    def flaky_link(source, target):
        calls["count"] += 1
        if calls["count"] == 1:
            return real_link(source, target)
        raise OSError("fallo posterior de enlace")

    monkeypatch.setattr(fotos.os, "link", flaky_link)
    second = fotos.create_photo(
        str(archive), "segunda", fotos.KIND_FULL, "", str(cache2), contents_for(str(cache2))
    )
    assert calls["count"] >= 2
    assert second.linked_bytes == 10
    loaded = fotos.load_contents(second)
    fotos.check_files(second, loaded, loaded.files.keys())
    first_a = os.path.join(first.folder, "cache", "Media Cache Files", "a.cfa")
    second_a = os.path.join(second.folder, "cache", "Media Cache Files", "a.cfa")
    first_b = os.path.join(first.folder, "cache", "Media Cache Files", "b.cfa")
    second_b = os.path.join(second.folder, "cache", "Media Cache Files", "b.cfa")
    assert os.path.samefile(first_a, second_a)
    assert not os.path.samefile(first_b, second_b)


def test_walk_cache_rejects_junction_managed_folder(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    target = tmp_path / "real"
    make_file(str(target / "a.dat"), 5)
    junction = cache / "Media Cache"
    make_junction(junction, target)
    try:
        with pytest.raises(fotos.PhotoError):
            fotos.walk_cache(str(cache))
    finally:
        os.rmdir(junction)


def snapshot(folder: str) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for current, dirs, names in os.walk(folder):
        for name in dirs:
            found[os.path.relpath(os.path.join(current, name), folder)] = None
        for name in names:
            path = os.path.join(current, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder)] = handle.read()
    return found


def photo_and_new_contents(tmp_path):
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {"Media Cache Files\\changed.cfa": 10})
    make_cache_files(str(cache2), {
        "Media Cache Files\\changed.cfa": 20,
        "Media Cache Files\\new.cfa": 30,
    })
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(
        str(archive), "foto", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    return str(archive), summary, str(cache2), contents_for(str(cache2))


def test_cancel_update_leaves_photo_unchanged(tmp_path):
    archive, summary, cache2, contents = photo_and_new_contents(tmp_path)
    before = snapshot(summary.folder)
    cancel = threading.Event()

    with pytest.raises(fotos.cache.AnalysisCancelled):
        fotos.update_photo(
            archive, summary.title, cache2, contents,
            progress=lambda done, total: cancel.set(), cancel=cancel,
        )

    assert snapshot(summary.folder) == before


def test_update_without_space_leaves_photo_unchanged(tmp_path, monkeypatch):
    archive, summary, cache2, contents = photo_and_new_contents(tmp_path)
    before = snapshot(summary.folder)

    class Usage:
        free = 0

    monkeypatch.setattr(fotos.shutil, "disk_usage", lambda path: Usage())
    monkeypatch.setattr(fotos, "copy_file", lambda *args, **kwargs: pytest.fail("no debe copiar"))
    with pytest.raises(fotos.PhotoError, match="No hay espacio suficiente"):
        fotos.update_photo(archive, summary.title, cache2, contents)

    assert snapshot(summary.folder) == before


def test_discard_update_os_error_becomes_photoerror(tmp_path, monkeypatch):
    archive, summary, cache2, contents = photo_and_new_contents(tmp_path)
    staging = os.path.join(summary.folder, ".actualizando")
    os.mkdir(staging)

    def fail_rmtree(path, *args, **kwargs):
        raise PermissionError("en uso")

    monkeypatch.setattr(fotos.shutil, "rmtree", fail_rmtree)
    with pytest.raises(fotos.PhotoError, match="actualizando"):
        fotos.update_photo(archive, summary.title, cache2, contents)


@pytest.mark.parametrize("denied", ["cache", "Media Cache"])
def test_walk_cache_os_error_becomes_photoerror(tmp_path, monkeypatch, denied):
    make_cache_files(str(tmp_path / "cache"), {"Media Cache\\a.dat": 10})
    real_scandir = os.scandir

    def fail_scandir(path):
        if os.path.basename(path) == denied:
            raise PermissionError("sin acceso")
        return real_scandir(path)

    monkeypatch.setattr(fotos.os, "scandir", fail_scandir)
    with pytest.raises(fotos.PhotoError, match=denied):
        fotos.walk_cache(str(tmp_path / "cache"))


def test_unremovable_junction_leftover_is_skipped(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache\\a.dat": 10})
    archive = tmp_path / "archivo"
    archive.mkdir()
    target = tmp_path / "real"
    target.mkdir()
    junction = archive / ".creando-union"
    make_junction(junction, target)

    def fail_rmdir(path, *args, **kwargs):
        raise PermissionError("en uso")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(fotos.os, "rmdir", fail_rmdir)
            summary = fotos.create_photo(
                str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents_for(str(cache))
            )
        assert os.path.isjunction(str(junction))
        assert len(fotos.list_photos(str(archive))) == 1
        assert summary.error == ""
    finally:
        os.rmdir(junction)


def test_create_checks_all_files_before_publish(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 20})
    archive = tmp_path / "archivo"
    contents = contents_for(str(cache))
    real_copy = fotos.copy_file

    def copy_then_remove(source, target, mtime_ns, cancel=None):
        result = real_copy(source, target, mtime_ns, cancel)
        os.remove(target)
        return result

    monkeypatch.setattr(fotos, "copy_file", copy_then_remove)
    with pytest.raises(fotos.PhotoError):
        fotos.create_photo(
            str(archive), "incompleta", fotos.KIND_FULL, "", str(cache), contents
        )
    assert fotos.list_photos(str(archive)) == []
    assert not any(name.startswith(".creando-") for name in os.listdir(archive))


def test_update_checks_all_files_before_mark(tmp_path, monkeypatch):
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {"Media Cache Files\\a.cfa": 10})
    make_cache_files(str(cache2), {"Media Cache Files\\b.cfa": 20})
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(
        str(archive), "foto", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    contents = contents_for(str(cache2))
    real_copy = fotos.copy_file

    def copy_then_remove(source, target, mtime_ns, cancel=None):
        result = real_copy(source, target, mtime_ns, cancel)
        os.remove(target)
        return result

    monkeypatch.setattr(fotos, "copy_file", copy_then_remove)
    with pytest.raises(fotos.PhotoError):
        fotos.update_photo(str(archive), summary.title, str(cache2), contents)
    photo = fotos.get_photo(str(archive), summary.title)
    assert photo.updated == ""
    assert photo.files == 1
    assert not os.path.exists(os.path.join(photo.folder, ".actualizando"))


def test_get_photo_leaves_marked_update_until_write_op(tmp_path, monkeypatch):
    cache1 = tmp_path / "cache1"
    cache2 = tmp_path / "cache2"
    make_cache_files(str(cache1), {"Media Cache Files\\a.cfa": 10})
    make_cache_files(str(cache2), {"Media Cache Files\\b.cfa": 20})
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(
        str(archive), "foto", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    contents2 = contents_for(str(cache2))
    real_finish = fotos._finish_update

    def stop_after_mark(folder):
        if os.path.isfile(os.path.join(folder, ".actualizando", "foto.json")):
            raise fotos.PhotoError("corte tras la marca")
        return real_finish(folder)

    monkeypatch.setattr(fotos, "_finish_update", stop_after_mark)
    with pytest.raises(fotos.PhotoError):
        fotos.update_photo(str(archive), summary.title, str(cache2), contents2)
    staging = os.path.join(summary.folder, ".actualizando")
    assert os.path.isfile(os.path.join(staging, "foto.json"))

    read = fotos.get_photo(str(archive), summary.title)
    assert read.updated == ""
    assert fotos.list_photos(str(archive))[0].updated == ""
    assert os.path.isdir(staging)

    monkeypatch.setattr(fotos, "_finish_update", real_finish)
    fotos.create_photo(
        str(archive), "otra", fotos.KIND_FULL, "", str(cache1), contents_for(str(cache1))
    )
    finished = fotos.get_photo(str(archive), summary.title)
    loaded = fotos.load_contents(finished)
    assert finished.updated != ""
    assert set(loaded.files) == set(contents_for(str(cache1)).files) | set(contents2.files)
    assert not os.path.exists(staging)


def test_source_mtime_change_during_copy_raises(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    paths = make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 20})
    contents = contents_for(str(cache))
    real_copy = fotos.copy_file

    def copy_then_touch(source, target, mtime_ns, cancel=None):
        result = real_copy(source, target, mtime_ns, cancel)
        stat_info = os.stat(source)
        os.utime(source, ns=(stat_info.st_atime_ns, stat_info.st_mtime_ns + 1_000_000_000))
        return result

    monkeypatch.setattr(fotos, "copy_file", copy_then_touch)
    with pytest.raises(fotos.PhotoError, match="ha cambiado durante la copia"):
        fotos.create_photo(
            str(tmp_path / "archivo"), "cambiada", fotos.KIND_FULL, "", str(cache), contents
        )
    assert paths


def test_delete_and_clean_creating_clear_readonly(tmp_path):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {"Media Cache Files\\a.cfa": 10})
    archive = tmp_path / "archivo"
    contents = contents_for(str(cache))
    summary = fotos.create_photo(
        str(archive), "foto", fotos.KIND_FULL, "", str(cache), contents
    )
    readonly = os.path.join(summary.folder, "cache", "Media Cache Files", "a.cfa")
    os.chmod(readonly, 0o444)
    fotos.delete_photo(str(archive), summary.title)
    assert not os.path.exists(summary.folder)

    leftover = archive / ".creando-viejo"
    leftover.mkdir()
    old_file = leftover / "resto.cfa"
    old_file.write_bytes(b"x")
    os.chmod(old_file, 0o444)
    second = fotos.create_photo(
        str(archive), "nueva", fotos.KIND_FULL, "", str(cache), contents
    )
    assert second.error == ""
    assert not leftover.exists()


def test_copy_file_long_name_uses_short_temp(tmp_path):
    cache = tmp_path / "cache"
    long_name = "a" * 248 + ".dat"
    source = os.path.join(str(cache), "Media Cache Files", long_name)
    os.makedirs(fotos.long_path(os.path.dirname(source)), exist_ok=True)
    with open(fotos.long_path(source), "wb") as handle:
        handle.write(b"x" * 5)
    contents = contents_for(str(cache))
    summary = fotos.create_photo(
        str(tmp_path / "archivo"), "larga", fotos.KIND_FULL, "", str(cache), contents
    )
    copied = os.path.join(summary.folder, "cache", "Media Cache Files", long_name)
    assert os.path.getsize(fotos.long_path(copied)) == 5


def test_copy_fsyncs_files_and_json(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    make_cache_files(str(cache), {
        "Media Cache Files\\a.cfa": 10,
        "Media Cache Files\\b.cfa": 20,
    })
    contents = contents_for(str(cache))
    original_fsync = os.fsync
    calls = {"n": 0}

    def counting_fsync(fd):
        calls["n"] += 1
        return original_fsync(fd)

    monkeypatch.setattr(os, "fsync", counting_fsync)
    fotos.create_photo(
        str(tmp_path / "archivo"), "foto", fotos.KIND_FULL, "", str(cache), contents
    )
    assert calls["n"] >= len(contents.files) + 2


DB_REL = "Media Cache Files\\proyecto.prmdc2"
T0 = 1_700_000_000_000_000_000


def _wal_state(tmp_path, name, rows):
    folder = tmp_path / f"estado_{name}"
    folder.mkdir()
    db_path = folder / "proyecto.prmdc2"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("CREATE TABLE datos (v TEXT)")
        conn.executemany("INSERT INTO datos VALUES (?)", [(row,) for row in rows])
        conn.commit()
        conn.execute("SELECT count(*) FROM datos").fetchone()
        state = {}
        for suffix in ("", "-wal", "-shm"):
            path = os.path.join(str(folder), "proyecto.prmdc2" + suffix)
            if os.path.exists(path):
                with open(path, "rb") as handle:
                    state[suffix] = handle.read()
        return state
    finally:
        conn.close()


def _checkpoint_state(tmp_path, name, rows):
    folder = tmp_path / f"checkpoint_{name}"
    folder.mkdir()
    db_path = folder / "proyecto.prmdc2"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE datos (v TEXT)")
        conn.executemany("INSERT INTO datos VALUES (?)", [(row,) for row in rows])
        conn.commit()
    finally:
        conn.close()
    with open(db_path, "rb") as handle:
        return {"": handle.read()}


def _write_state(root, state, mtime_ns=T0):
    for suffix, data in state.items():
        path = os.path.join(str(root), "Media Cache Files", "proyecto.prmdc2" + suffix)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        os.utime(path, ns=(mtime_ns, mtime_ns))


def _assert_photo_sqlite_ok(tmp_path, photo_folder, expected):
    cache_dir = os.path.join(photo_folder, "cache", "Media Cache Files")
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as folder:
        for suffix in ("", "-wal", "-shm"):
            source = os.path.join(cache_dir, "proyecto.prmdc2" + suffix)
            if os.path.exists(source):
                shutil.copyfile(source, os.path.join(folder, "proyecto.prmdc2" + suffix))
        conn = sqlite3.connect(os.path.join(folder, "proyecto.prmdc2"))
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            found = {row[0] for row in conn.execute("SELECT v FROM datos")}
            assert found == expected
        finally:
            conn.close()


def test_update_photo_retira_companeros_sqlite_de_otro_estado(tmp_path):
    cache1 = tmp_path / "cache1"
    state_a = _wal_state(tmp_path, "viejo", ["viejo"])
    _write_state(cache1, state_a, T0)
    contents_a = contents_for(str(cache1))
    archive = tmp_path / "archivo"
    summary = fotos.create_photo(
        str(archive), "foto", fotos.KIND_FULL, "", str(cache1), contents_a
    )
    cache2 = tmp_path / "cache2"
    state_b = _checkpoint_state(tmp_path, "nuevo", ["nuevo"])
    _write_state(cache2, state_b, T0 + 10_000_000_000)
    contents_b = contents_for(str(cache2))

    updated = fotos.update_photo(
        str(archive), summary.title, str(cache2), contents_b
    )

    cache_dir = os.path.join(updated.folder, "cache", "Media Cache Files")
    assert os.path.isfile(os.path.join(cache_dir, "proyecto.prmdc2"))
    assert not os.path.exists(os.path.join(cache_dir, "proyecto.prmdc2-wal"))
    assert not os.path.exists(os.path.join(cache_dir, "proyecto.prmdc2-shm"))
    _assert_photo_sqlite_ok(tmp_path, updated.folder, {"nuevo"})


def test_foto_que_no_se_puede_arreglar_no_estorba_a_las_demas(tmp_path):
    cache_root = tmp_path / "cache"
    make_cache_files(str(cache_root), {"Media Cache Files\\a.cfa": 10})
    archive = str(tmp_path / "archivo")
    contents = contents_for(str(cache_root))
    broken = fotos.create_photo(
        archive, "rota", fotos.KIND_FULL, "", str(cache_root), contents
    )
    staging = Path(broken.folder) / ".actualizando"
    staging.mkdir()
    (staging / "foto.json").write_text("{}", encoding="utf-8")
    (staging / "inventario.json").write_text("esto no es JSON", encoding="utf-8")

    assert fotos.settle_updates(archive) is False
    other = fotos.create_photo(
        archive, "otra", fotos.KIND_FULL, "", str(cache_root), contents
    )
    with pytest.raises(fotos.PhotoError):
        fotos.update_photo(archive, broken.title, str(cache_root), contents)
    fotos.delete_photo(archive, other.title)
    fotos.delete_photo(archive, broken.title)
    assert fotos.list_photos(archive) == []


def test_actualizar_sustituye_un_fichero_de_solo_lectura_de_la_foto(tmp_path):
    cache_root = tmp_path / "cache"
    make_cache_files(str(cache_root), {"Media Cache Files\\a.cfa": 10})
    archive = str(tmp_path / "archivo")
    photo = fotos.create_photo(
        archive, "foto", fotos.KIND_FULL, "", str(cache_root), contents_for(str(cache_root))
    )
    stored = Path(photo.folder) / "cache" / "Media Cache Files" / "a.cfa"
    stored.chmod(0o444)
    make_cache_files(str(cache_root), {"Media Cache Files\\a.cfa": 25})

    fotos.update_photo(archive, photo.title, str(cache_root), contents_for(str(cache_root)))

    assert stored.stat().st_size == 25
    assert not fotos.is_updating(photo.folder)
