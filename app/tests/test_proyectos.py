"""Pruebas del módulo `proyectos`: lectura de .prproj e índice persistente."""

import gzip
import hashlib
import json
import os
from pathlib import Path

import pytest

from expurgo import proyectos
from expurgo.cache import norm
from expurgo.proyectos import ProjectIndex, ProjectReadError, read_project_media

MEDIA_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    "<PremiereData>\n"
    "<ActualMediaFilePath>C:\\Medios\\a.mp4</ActualMediaFilePath>"
    "<ActualMediaFilePath>C:\\Medios\\b&amp;c.mov</ActualMediaFilePath>\n"
    "<ActualMediaFilePath>1112293707</ActualMediaFilePath>\n"
    "<ActualMediaFilePath>C:\\Medios\\d.mxf</ActualMediaFilePath>\n"
    "</PremiereData>\n"
)

OTHER_XML = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    "<PremiereData>\n"
    "<ActualMediaFilePath>C:\\Otros\\nuevo.mp4</ActualMediaFilePath>\n"
    "</PremiereData>\n"
)


def expected_media() -> frozenset[str]:
    return frozenset(
        {
            norm(r"C:\Medios\a.mp4"),
            norm(r"C:\Medios\b&c.mov"),
            norm(r"C:\Medios\d.mxf"),
        }
    )


def make_gzip_project(path, content: str = MEDIA_XML) -> str:
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(content)
    return str(path)


def make_plain_project(path, content: str = MEDIA_XML) -> str:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    return str(path)


def entry_path(index_dir, prproj_path: str) -> str:
    digest = hashlib.sha1(norm(prproj_path).encode("utf-8")).hexdigest()
    return os.path.join(str(index_dir), f"{digest}.json")


def counting_reader(monkeypatch) -> list[str]:
    calls: list[str] = []
    real = proyectos.read_project_media

    def wrapper(path: str) -> frozenset[str]:
        calls.append(path)
        return real(path)

    monkeypatch.setattr(proyectos, "read_project_media", wrapper)
    return calls


def test_read_gzip_project_extracts_and_decodes_media(tmp_path):
    path = make_gzip_project(tmp_path / "proyecto.prproj")

    media = read_project_media(path)

    assert media == expected_media()
    assert len(media) == 3


def test_read_plain_project_returns_same_media(tmp_path):
    path = make_plain_project(tmp_path / "plano.prproj")

    media = read_project_media(path)

    assert media == expected_media()


def test_index_creates_directory_and_reuses_entry(tmp_path, monkeypatch):
    project_path = make_gzip_project(tmp_path / "proyecto.prproj")
    index_dir = tmp_path / "indice"
    calls = counting_reader(monkeypatch)

    index = ProjectIndex(str(index_dir))
    first = index.media(project_path)
    second = index.media(project_path)

    assert index_dir.is_dir()
    assert first == expected_media()
    assert second == expected_media()
    assert len(calls) == 1
    saved = json.loads(Path(entry_path(index_dir, project_path)).read_text(encoding="utf-8"))
    assert saved["path"] == project_path
    assert saved["media"] == sorted(expected_media())


def test_media_rereads_when_project_changes(tmp_path, monkeypatch):
    project_path = make_gzip_project(tmp_path / "proyecto.prproj")
    index = ProjectIndex(str(tmp_path / "indice"))
    calls = counting_reader(monkeypatch)

    first = index.media(project_path)
    assert first == expected_media()
    assert len(calls) == 1

    with gzip.open(project_path, "wt", encoding="utf-8") as handle:
        handle.write(OTHER_XML)
    stat = os.stat(project_path)
    os.utime(project_path, (stat.st_atime, stat.st_mtime + 10))

    second = index.media(project_path)

    assert second == frozenset({norm(r"C:\Otros\nuevo.mp4")})
    assert len(calls) == 2


def test_media_rereads_when_same_size_content_and_mtime_change(tmp_path, monkeypatch):
    first_xml = (
        '<PremiereData><ActualMediaFilePath>C:\\Medios\\a.mp4'
        "</ActualMediaFilePath></PremiereData>\n"
    )
    second_xml = first_xml.replace("a.mp4", "z.mp4")
    assert len(first_xml.encode("utf-8")) == len(second_xml.encode("utf-8"))
    project_path = make_plain_project(tmp_path / "proyecto.prproj", first_xml)
    index = ProjectIndex(str(tmp_path / "indice"))
    calls = counting_reader(monkeypatch)

    first = index.media(project_path)
    assert first == frozenset({norm(r"C:\Medios\a.mp4")})
    assert len(calls) == 1

    first_stat = os.stat(project_path)
    Path(project_path).write_text(second_xml, encoding="utf-8")
    os.utime(project_path, (first_stat.st_atime, first_stat.st_mtime + 10))
    assert os.stat(project_path).st_size == first_stat.st_size

    second = index.media(project_path)

    assert second == frozenset({norm(r"C:\Medios\z.mp4")})
    assert len(calls) == 2


def test_missing_project_raises_read_error(tmp_path):
    missing = str(tmp_path / "no_existe.prproj")

    with pytest.raises(ProjectReadError, match="No se puede leer el proyecto"):
        read_project_media(missing)


def test_truncated_gzip_raises_read_error(tmp_path):
    path = tmp_path / "truncado.prproj"
    data = gzip.compress(MEDIA_XML.encode("utf-8"))
    path.write_bytes(data[: len(data) // 2])

    with pytest.raises(ProjectReadError, match="No se puede leer el proyecto"):
        read_project_media(str(path))


def test_corrupted_gzip_data_raises_read_error(tmp_path):
    path = tmp_path / "corrupto.prproj"
    data = bytearray(gzip.compress(MEDIA_XML.encode("utf-8") * 4))
    data[10] = 0x00
    path.write_bytes(bytes(data))

    with pytest.raises(ProjectReadError, match="No se puede leer el proyecto"):
        read_project_media(str(path))


def test_corrupt_index_entry_is_reread_and_rewritten(tmp_path, monkeypatch):
    project_path = make_gzip_project(tmp_path / "proyecto.prproj")
    index_dir = tmp_path / "indice"
    index = ProjectIndex(str(index_dir))
    index_path = entry_path(index_dir, project_path)
    with open(index_path, "w", encoding="utf-8") as handle:
        handle.write("{esto no es json")
    calls = counting_reader(monkeypatch)

    media = index.media(project_path)

    assert media == expected_media()
    assert len(calls) == 1
    saved = json.loads(Path(index_path).read_text(encoding="utf-8"))
    assert saved["media"] == sorted(expected_media())


def test_residual_tmp_file_is_ignored_and_replaced(tmp_path, monkeypatch):
    project_path = make_gzip_project(tmp_path / "proyecto.prproj")
    index_dir = tmp_path / "indice"
    index = ProjectIndex(str(index_dir))
    tmp_entry = entry_path(index_dir, project_path) + ".tmp"
    with open(tmp_entry, "w", encoding="utf-8") as handle:
        handle.write("resto de una escritura interrumpida")
    calls = counting_reader(monkeypatch)

    media = index.media(project_path)

    assert media == expected_media()
    assert len(calls) == 1
    assert not os.path.exists(tmp_entry)
    assert os.path.exists(entry_path(index_dir, project_path))


def test_forget_forces_reread(tmp_path, monkeypatch):
    project_path = make_gzip_project(tmp_path / "proyecto.prproj")
    index_dir = tmp_path / "indice"
    index = ProjectIndex(str(index_dir))
    calls = counting_reader(monkeypatch)

    assert index.media(project_path) == expected_media()
    index.forget(project_path)
    assert not os.path.exists(entry_path(index_dir, project_path))
    assert index.media(project_path) == expected_media()

    assert len(calls) == 2
    index.forget(project_path)
    index.forget(project_path)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\0" * 4096,
        gzip.compress(b""),
        MEDIA_XML.replace("</PremiereData>", "").encode("utf-8"),
        b"<OtraCosa></OtraCosa>",
    ],
    ids=["vacio", "ceros", "gzip-vacio", "sin-cierre", "otra-raiz"],
)
def test_project_without_root_or_close_raises_read_error(tmp_path, data):
    path = tmp_path / "roto.prproj"
    path.write_bytes(data)

    with pytest.raises(ProjectReadError, match="PremiereData"):
        read_project_media(str(path))


def test_index_from_older_format_is_reread(tmp_path):
    path = tmp_path / "a.prproj"
    path.write_text(MEDIA_XML, encoding="utf-8")
    index_dir = tmp_path / "indice"
    index = ProjectIndex(str(index_dir))
    expected = index.media(str(path))
    entry = next(index_dir.glob("*.json"))
    old = json.loads(entry.read_text(encoding="utf-8"))
    del old["version"]
    old["media"] = []
    entry.write_text(json.dumps(old), encoding="utf-8")

    assert index.media(str(path)) == expected
    assert expected
