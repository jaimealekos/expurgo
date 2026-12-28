"""Pruebas del módulo `expurgo.cache`."""

import os
import threading
import time

import pytest

from expurgo.cache import (
    WRITING_WINDOW_S,
    is_being_written,
    AnalysisCancelled,
    CacheFolderError,
    norm,
    relocate,
    scan_cache,
)
from tests.fabrica import make_file, make_junction, make_mcdb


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
        str(root / "Media Cache Files" / "DOCUMENTAL00000000-1111-2222-3333-444444444444.prmdc2"),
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
    nombre = "Canción de prueba - Año Nuevo.mp3 44100.cfa"
    cfa = make_file(str(root / "Media Cache Files" / nombre), 123)
    make_mcdb(str(root), "ficha", r"A:\RAW\uno.mp4", [cfa])

    inv = scan_cache(str(root))

    assert norm(cfa) in inv.files
    assert inv.files[norm(cfa)].size == 123
    assert inv.entries[0].items == (norm(cfa),)


def _cache_file(root, relative, age_s, now):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    os.utime(path, (now - age_s, now - age_s))
    return path


@pytest.mark.parametrize(
    "relative",
    ["Media Cache/a.mcdb", "Media Cache Files/a.cfa", "Peak Files/2026-12-23/a.pek"],
)
def test_is_being_written_detects_recent_media_file(tmp_path, relative):
    now = time.time()
    _cache_file(tmp_path, relative, 1, now)
    assert is_being_written(str(tmp_path), now)


def test_is_being_written_ignores_old_future_and_project_dbs(tmp_path):
    now = time.time()
    _cache_file(tmp_path, "Media Cache Files/viejo.cfa", WRITING_WINDOW_S + 5, now)
    _cache_file(tmp_path, "Media Cache Files/futuro.cfa", -3600, now)
    guid = "00000000-1111-2222-3333-444444444444"
    _cache_file(tmp_path, f"Media Cache Files/Demo{guid}.prmdc2-wal", 1, now)
    assert not is_being_written(str(tmp_path), now)


def test_is_being_written_without_folders(tmp_path):
    assert not is_being_written(str(tmp_path / "no-existe"), time.time())


def test_is_being_written_sees_file_still_open(tmp_path):
    now = time.time()
    path = _cache_file(tmp_path, "Media Cache Files/largo.cfa", 60, now)
    assert not is_being_written(str(tmp_path), now)
    with open(path, "ab", buffering=0) as handle:
        handle.write(b"mas")
        assert is_being_written(str(tmp_path), time.time())


def test_mcdb_y_base_de_proyecto_guardan_su_fecha(tmp_path):
    root = tmp_path / "cache"
    item = make_file(str(root / "Media Cache Files" / "a.cfa"), 10)
    mcdb1 = make_mcdb(str(root), "ficha1", "A:/RAW/uno.mp4", [item])
    mcdb2 = make_mcdb(str(root), "ficha2", "A:/RAW/dos.mp4", [item])
    os.utime(mcdb1, (1_700_000_100.0, 1_700_000_100.0))
    os.utime(mcdb2, (1_700_000_500.0, 1_700_000_500.0))

    prmdc2 = make_file(
        str(
            root
            / "Media Cache Files"
            / "DOCUMENTAL00000000-1111-2222-3333-444444444444.prmdc2"
        ),
        500,
    )
    wal = make_file(prmdc2 + "-wal", 50)
    shm = make_file(prmdc2 + "-shm", 5)
    os.utime(prmdc2, (1_710_000_000.0, 1_710_000_000.0))
    os.utime(wal, (1_720_000_000.0, 1_720_000_000.0))
    os.utime(shm, (1_715_000_000.0, 1_715_000_000.0))

    inv = scan_cache(str(root))

    by_path = {entry.mcdb_path: entry for entry in inv.entries}
    assert by_path[mcdb1].mcdb_mtime == pytest.approx(1_700_000_100.0)
    assert by_path[mcdb2].mcdb_mtime == pytest.approx(1_700_000_500.0)
    assert len(inv.project_dbs) == 1
    assert inv.project_dbs[0].mtime == pytest.approx(1_720_000_000.0)


def test_norm_quita_el_prefijo_de_ruta_larga():
    assert norm("\\\\?\\A:\\R\\a.mp4") == norm("A:\\R\\a.mp4")
    assert norm("\\\\?\\UNC\\srv\\share\\a.mp4") == norm("\\\\srv\\share\\a.mp4")


def test_ficha_avisa_si_falta_la_carpeta_de_sus_ficheros(tmp_path):
    root = str(tmp_path / "cache")
    make_file(os.path.join(root, "Peak Files", "d", "b.pek"), 5)
    make_mcdb(root, "falta", "A:\\a.mp4", [os.path.join(root, "Media Cache Files", "a.cfa")])
    make_mcdb(root, "normal", "A:\\b.mp4", [os.path.join(root, "Peak Files", "d", "x.pek")])

    entries = {os.path.basename(e.mcdb_path): e for e in scan_cache(root).entries}

    assert entries["falta.mcdb"].missing_folder is True
    assert entries["normal.mcdb"].missing_folder is False


def test_ficha_avisa_si_su_fichero_existe_fuera_de_la_raiz(tmp_path):
    root = str(tmp_path / "cache")
    os.makedirs(os.path.join(root, "Media Cache Files"))
    outside = make_file(str(tmp_path / "otra" / "Media Cache Files" / "a.cfa"), 5)
    make_mcdb(root, "fuera", "A:\\a.mp4", [outside])
    make_mcdb(root, "nada", "A:\\b.mp4", [outside + "x"])

    entries = {os.path.basename(e.mcdb_path): e for e in scan_cache(root).entries}

    assert entries["fuera.mcdb"].external_file is True
    assert entries["nada.mcdb"].external_file is False


def test_ficha_avisa_si_su_carpeta_es_una_junction(tmp_path):
    root = tmp_path / "cache"
    target = tmp_path / "otra"
    target.mkdir()
    make_mcdb(str(root), "enlazada", "A:\\a.mp4", [str(root / "Peak Files" / "a.pek")])
    make_junction(root / "Peak Files", target)
    try:
        assert scan_cache(str(root)).entries[0].missing_folder is True
    finally:
        os.rmdir(root / "Peak Files")


def test_ficha_sin_ficheros_va_a_no_legibles(tmp_path):
    root = str(tmp_path / "cache")
    path = make_mcdb(root, "vacia", "A:\\a.mp4", [])

    inventory = scan_cache(root)

    assert inventory.entries == []
    assert inventory.unreadable_mcdb == [path]
