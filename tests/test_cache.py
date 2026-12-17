"""Pruebas del módulo `expurgo.cache`."""

import os
import threading

import pytest

from expurgo.cache import (
    AnalysisCancelled,
    CacheFolderError,
    norm,
    relocate,
    scan_cache,
)
from tests.fabrica import make_file, make_mcdb


def test_inventario_sintetico_completo(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()

    cfa = make_file(str(root / "Media Cache Files" / "Tema de prueba.mp3 44100.cfa"), 100)
    mpg = make_file(str(root / "Media Cache Files" / "otro.mpgindex"), 200)
    pek1 = make_file(str(root / "Peak Files" / "2026-12-16" / "clip1.pek"), 300)
    pek2 = make_file(str(root / "Peak Files" / "2026-12-16" / "clip2.pek"), 400)

    make_mcdb(str(root), "ficha1", r"A:\RAW\uno.mp4", [cfa, pek1])
    make_mcdb(str(root), "ficha2", r"A:\RAW\dos.mp4", [mpg])
    make_mcdb(str(root), "ficha3", r"A:\RAW\tres.mp4", [pek2])

    prmdc2 = make_file(
        str(root / "Media Cache Files" / "DOCUMENTALe2cdaea2-3b1f-4837-9736-e0f60aee4e6b.prmdc2"),
        500,
    )
    wal = make_file(prmdc2 + "-wal", 50)

    inv = scan_cache(str(root))

    assert inv.root == str(root.resolve()) or norm(inv.root) == norm(os.path.abspath(str(root)))
    assert len(inv.entries) == 3
    all_items = {item for entry in inv.entries for item in entry.items}
    assert all_items == {norm(cfa), norm(mpg), norm(pek1), norm(pek2)}
    assert len(inv.files) == 4
    assert inv.files[norm(cfa)].size == 100
    assert inv.files[norm(pek2)].size == 400
    assert norm(prmdc2) not in inv.files
    assert norm(wal) not in inv.files

    assert len(inv.project_dbs) == 1
    db = inv.project_dbs[0]
    assert db.name == "DOCUMENTAL"
    assert db.paths == tuple(sorted((prmdc2, wal)))
    assert db.size == 550
    assert inv.unreadable_mcdb == []
    assert inv.elapsed_s >= 0


def test_ficha_con_xml_roto_va_a_no_legibles(tmp_path):
    root = tmp_path / "cache"
    db_dir = root / "Media Cache"
    db_dir.mkdir(parents=True)

    broken = db_dir / "rota.mcdb"
    broken.write_text("<PremiereData><roto", encoding="utf-8")
    good = make_mcdb(str(root), "buena", r"A:\RAW\uno.mp4", [r"C:\cache\Peak Files\x.pek"])

    inv = scan_cache(str(root))

    assert inv.unreadable_mcdb == [str(broken)]
    assert [entry.mcdb_path for entry in inv.entries] == [good]


def test_usa_path_y_originalpath_como_respaldo(tmp_path):
    root = tmp_path / "cache"
    db_dir = root / "Media Cache"
    db_dir.mkdir(parents=True)

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<PremiereData Version="3">'
        '<MediaAcceleratorDatabaseEntry ObjectID="1">'
        '<Item.WinPath1></Item.WinPath1>'
        r'<Item.Path1>C:\Vieja\Peak Files\2026-12-16\a.pek</Item.Path1>'
        '<OriginalWinPath></OriginalWinPath>'
        r'<OriginalPath>Z:\Medios\original.mp4</OriginalPath>'
        '</MediaAcceleratorDatabaseEntry>'
        '</PremiereData>'
    )
    mcdb = db_dir / "respaldo.mcdb"
    mcdb.write_text(xml, encoding="utf-8")

    inv = scan_cache(str(root))

    assert len(inv.entries) == 1
    entry = inv.entries[0]
    assert entry.original_path == r"Z:\Medios\original.mp4"
    expected = norm(os.path.join(str(root), "Peak Files", "2026-12-16", "a.pek"))
    assert entry.items == (expected,)


def test_relocate_reubica_bajo_raiz_y_respeta_desconocidas():
    moved = relocate(r"D:\Vieja\Peak Files\2026-12-16\a.pek", r"C:\Nueva")
    assert moved == os.path.join(r"C:\Nueva", "Peak Files", "2026-12-16\\a.pek")

    already = r"C:\Nueva\Peak Files\2026-12-16\a.pek"
    assert relocate(already, r"C:\Nueva") == already

    unknown = r"D:\Otra\x.cfa"
    assert relocate(unknown, r"C:\Nueva") == unknown

    nested = relocate(
        r"D:\Vieja\Peak Files\viejo\Media Cache Files\b.cfa",
        r"C:\Nueva",
    )
    assert nested == os.path.join(r"C:\Nueva", "Media Cache Files", "b.cfa")


def test_carpeta_sin_subcarpetas_de_cache_falla(tmp_path):
    root = tmp_path / "vacia"
    root.mkdir()

    with pytest.raises(CacheFolderError, match="No parece una carpeta de caché de medios de Premiere"):
        scan_cache(str(root))


def test_cancelacion_activa_antes_de_empezar(tmp_path):
    root = tmp_path / "cache"
    make_file(str(root / "Media Cache Files" / "a.cfa"), 10)
    make_mcdb(str(root), "ficha", r"A:\RAW\uno.mp4", [str(root / "Media Cache Files" / "a.cfa")])

    cancel = threading.Event()
    cancel.set()

    with pytest.raises(AnalysisCancelled, match="Análisis cancelado"):
        scan_cache(str(root), cancel=cancel)


def test_progress_termina_cada_fase_con_hechos_igual_a_total(tmp_path):
    root = tmp_path / "cache"
    f1 = make_file(str(root / "Media Cache Files" / "a.cfa"), 10)
    f2 = make_file(str(root / "Peak Files" / "2026-12-16" / "a.pek"), 20)
    make_mcdb(str(root), "ficha1", r"A:\RAW\uno.mp4", [f1])
    make_mcdb(str(root), "ficha2", r"A:\RAW\dos.mp4", [f2])

    calls = []

    def progress(phase, done, total):
        calls.append((phase, done, total))

    scan_cache(str(root), progress=progress)

    for phase, total in (("ficheros", 2), ("fichas", 2)):
        assert (phase, total, total) in calls


def test_nombres_con_tildes_y_espacios(tmp_path):
    root = tmp_path / "cache"
    nombre = "Buena Muerte - Oh Jerusalén.mp3 44100.cfa"
    cfa = make_file(str(root / "Media Cache Files" / nombre), 123)
    make_mcdb(str(root), "ficha", r"A:\RAW\uno.mp4", [cfa])

    inv = scan_cache(str(root))

    assert norm(cfa) in inv.files
    assert inv.files[norm(cfa)].size == 123
    assert inv.entries[0].items == (norm(cfa),)
