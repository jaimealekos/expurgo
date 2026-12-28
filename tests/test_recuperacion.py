"""Pruebas de expurgo.recuperacion."""

import json
import os
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest

from expurgo import cache, fotos
from expurgo import recuperacion as rec

T0 = 1_700_000_000_000_000_000
TOL = fotos.MTIME_TOLERANCE_NS


def _is_copy_temp(path: str) -> bool:
    name = os.path.basename(path)
    return name.startswith(".expurgo-") and name.endswith(".tmp")


def _key(rel: str) -> str:
    return cache.norm(rel)


def _live_map(entries: dict[str, tuple[int, int]]) -> dict[str, fotos.LiveFile]:
    result: dict[str, fotos.LiveFile] = {}
    for rel, (size, mtime_ns) in entries.items():
        result[_key(rel)] = fotos.LiveFile(rel=rel, size=size, mtime_ns=mtime_ns)
    return result


def _contents(entries: dict[str, tuple[int, int]],
              membership: dict[str, tuple[int, ...]] | None = None,
              groups: list[fotos.Group] | None = None) -> fotos.Contents:
    files = _live_map(entries)
    return fotos.Contents(
        files=files,
        groups=groups or [fotos.Group("project", "C:\\p.prproj", "p")],
        membership=membership or {},
        originals={},
    )


def test_compare_exacta_listas_bytes_y_sin_cambios():
    live = _live_map({
        "Media Cache\\igual.mcdb": (100, T0),
        "Media Cache\\cambiado.mcdb": (200, T0),
        "Media Cache\\sobra.mcdb": (300, T0),
    })
    photo = _contents({
        "Media Cache\\igual.mcdb": (100, T0 + TOL),
        "Media Cache\\cambiado.mcdb": (250, T0),
        "Media Cache\\falta.mcdb": (400, T0),
    })
    diff = rec.compare(live, "2026.12.23 - foto", photo, rec.MODE_EXACT)
    assert diff.title == "2026.12.23 - foto"
    assert diff.mode == rec.MODE_EXACT
    assert diff.remove == (_key("Media Cache\\sobra.mcdb"),)
    assert diff.add == (_key("Media Cache\\falta.mcdb"),)
    assert diff.replace == (_key("Media Cache\\cambiado.mcdb"),)
    assert diff.remove_bytes == 300
    assert diff.copy_bytes == 250 + 400
    assert diff.unchanged == 1


def test_compare_conservar_respeta_keep_keys():
    live = _live_map({
        "Media Cache\\igual.mcdb": (100, T0),
        "Media Cache\\cambiado.mcdb": (200, T0),
        "Media Cache\\sobra.mcdb": (300, T0),
        "Media Cache\\otro_sobra.mcdb": (50, T0),
    })
    photo = _contents({
        "Media Cache\\igual.mcdb": (100, T0),
        "Media Cache\\cambiado.mcdb": (250, T0),
        "Media Cache\\falta.mcdb": (400, T0),
    })
    keep = frozenset({_key("Media Cache\\cambiado.mcdb"),
                      _key("Media Cache\\sobra.mcdb")})
    diff = rec.compare(live, "foto", photo, rec.MODE_KEEP, keep_keys=keep)
    assert diff.remove == (_key("Media Cache\\otro_sobra.mcdb"),)
    assert diff.add == (_key("Media Cache\\falta.mcdb"),)
    assert diff.replace == ()
    assert diff.remove_bytes == 50
    assert diff.copy_bytes == 400
    assert diff.unchanged == 1
    assert _key("Media Cache\\cambiado.mcdb") not in diff.remove + diff.replace
    assert _key("Media Cache\\sobra.mcdb") not in diff.remove + diff.replace


def test_compare_parcial_solo_grupo_elegido_y_sin_quitar():
    live = _live_map({
        "Media Cache\\g1_igual.mcdb": (10, T0),
        "Media Cache\\g2_cambiado.mcdb": (20, T0),
        "Media Cache\\g2_sobra.mcdb": (30, T0),
        "Media Cache\\ajeno.mcdb": (40, T0),
    })
    photo = _contents(
        {
            "Media Cache\\g1_igual.mcdb": (10, T0),
            "Media Cache\\g1_falta.mcdb": (11, T0),
            "Media Cache\\g2_cambiado.mcdb": (22, T0),
            "Media Cache\\g2_falta.mcdb": (33, T0),
        },
        membership={
            _key("Media Cache\\g1_igual.mcdb"): (0,),
            _key("Media Cache\\g1_falta.mcdb"): (0,),
            _key("Media Cache\\g2_cambiado.mcdb"): (1,),
            _key("Media Cache\\g2_falta.mcdb"): (1,),
        },
        groups=[
            fotos.Group("project", "uno", "uno"),
            fotos.Group("project", "dos", "dos"),
        ],
    )
    diff = rec.compare(live, "foto", photo, rec.MODE_PARTIAL, group_ids=frozenset({1}))
    assert diff.remove == ()
    assert diff.add == (_key("Media Cache\\g2_falta.mcdb"),)
    assert diff.replace == (_key("Media Cache\\g2_cambiado.mcdb"),)
    assert diff.remove_bytes == 0
    assert diff.copy_bytes == 33 + 22
    assert diff.unchanged == 0


def test_compare_modo_desconocido_y_parcial_sin_grupos():
    live = _live_map({})
    photo = _contents({})
    with pytest.raises(rec.RestoreError):
        rec.compare(live, "foto", photo, "otro")
    with pytest.raises(rec.RestoreError):
        rec.compare(live, "foto", photo, rec.MODE_PARTIAL)


def test_compare_huella_depende_de_datos_y_no_toca_disco():
    live = _live_map({"Media Cache\\a.mcdb": (10, T0)})
    photo = _contents({"Media Cache\\a.mcdb": (10, T0)})
    first = rec.compare(live, "foto", photo, rec.MODE_EXACT)
    again = rec.compare(live, "foto", photo, rec.MODE_EXACT)
    assert first.fingerprint == again.fingerprint

    other_live = _live_map({"Media Cache\\a.mcdb": (10, T0 + TOL + 1)})
    changed = rec.compare(other_live, "foto", photo, rec.MODE_EXACT)
    assert changed.fingerprint != first.fingerprint

    other_title = rec.compare(live, "otra", photo, rec.MODE_EXACT)
    assert other_title.fingerprint != first.fingerprint


def _write_file(path: Path, data: bytes, mtime_ns: int = T0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, ns=(mtime_ns, mtime_ns))


def _write_rel(root: Path, rel: str, data: bytes, mtime_ns: int = T0) -> None:
    _write_file(root.joinpath(*rel.split("\\")), data, mtime_ns)


def _photo_fixture(tmp_path: Path, entries: dict[str, tuple[bytes, int]],
                   title: str = "2026.12.23 - foto",
                   membership: dict[str, tuple[int, ...]] | None = None,
                   groups: list[fotos.Group] | None = None):
    archive = tmp_path / "archive"
    folder = archive / title
    for rel, (data, mtime_ns) in entries.items():
        _write_rel(folder / "cache", rel, data, mtime_ns)
    photo_files = {
        _key(rel): fotos.LiveFile(rel=rel, size=len(data), mtime_ns=mtime_ns)
        for rel, (data, mtime_ns) in entries.items()
    }
    contents = fotos.Contents(
        files=photo_files,
        groups=groups or [fotos.Group("project", "p", "p")],
        membership=membership or {},
        originals={},
    )
    summary = fotos.PhotoSummary(
        title=title, folder=str(folder), created="2026.12.23T10:00:00+01:00",
        updated="", kind=fotos.KIND_FULL, note="", cache_root="",
        files=len(photo_files), bytes=sum(f.size for f in photo_files.values()),
        linked_bytes=0, error="",
    )
    return summary, contents


def _snapshot(root: Path) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        first = rel.split("/", 1)[0]
        if first.startswith(rec.WORK_DIR) or first.startswith(rec.UNDO_DIR):
            continue
        result[rel] = path.read_bytes()
    return result


def _disk_live(root: Path) -> dict[str, fotos.LiveFile]:
    return fotos.walk_cache(str(root))


def test_restore_exacta_deja_la_foto_y_no_reescribe_iguales(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\igual.mcdb", b"igual", T0)
    _write_rel(root, "Media Cache\\cambiado.mcdb", b"viejo", T0)
    _write_rel(root, "Media Cache\\sobra.mcdb", b"sobra", T0)
    same_inode = os.stat(root / "Media Cache" / "igual.mcdb").st_ino

    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\igual.mcdb": (b"igual", T0 + TOL),
        "Media Cache\\cambiado.mcdb": (b"nuevo!!", T0 + 10),
        "Media Cache\\falta.mcdb": (b"falta", T0 + 20),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    result = rec.restore(str(root), photo, contents, diff)

    assert result.removed == 1
    assert result.added == 1
    assert result.replaced == 1
    assert result.copied_bytes == len(b"nuevo!!") + len(b"falta")
    live = _disk_live(root)
    assert set(live) == set(contents.files)
    for key, expected in contents.files.items():
        assert live[key].size == expected.size
        assert abs(live[key].mtime_ns - expected.mtime_ns) <= TOL
    assert (root / "Media Cache" / "cambiado.mcdb").read_bytes() == b"nuevo!!"
    assert (root / "Media Cache" / "falta.mcdb").read_bytes() == b"falta"
    assert os.stat(root / "Media Cache" / "igual.mcdb").st_ino == same_inode
    assert rec.undo_info(str(root)) is not None


def test_restore_respeta_ficheros_sueltos_y_carpetas_ajenas(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"viejo", T0)
    _write_file(root / "suelto.txt", b"no tocar")
    _write_rel(root, "Carpeta Ajena\\x.bin", b"tampoco")
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"nuevo!!", T0 + 10),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    assert diff.replace
    rec.restore(str(root), photo, contents, diff)
    assert (root / "Media Cache" / "a.mcdb").read_bytes() == b"nuevo!!"
    assert (root / "suelto.txt").read_bytes() == b"no tocar"
    assert (root / "Carpeta Ajena" / "x.bin").read_bytes() == b"tampoco"


def test_ficheros_recuperados_no_son_enlace_duro_a_la_foto(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"contenido", T0),
    })
    diff = rec.compare({}, photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    recovered = root / "Media Cache" / "a.mcdb"
    original = Path(photo.folder) / "cache" / "Media Cache" / "a.mcdb"
    assert not os.path.samefile(recovered, original)
    recovered.write_bytes(b"modificado")
    assert original.read_bytes() == b"contenido"


def test_cache_cambiada_entre_comparar_y_recuperar(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"a", T0),
        "Media Cache\\b.mcdb": (b"b", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    _write_rel(root, "Media Cache\\b.mcdb", b"b", T0)
    before = _snapshot(root)
    with pytest.raises(rec.RestoreError, match="ha cambiado desde la comparación"):
        rec.restore(str(root), photo, contents, diff)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


@pytest.mark.parametrize("damage", ["falta", "tamano"])
def test_foto_ausente_o_de_otro_tamano(tmp_path, damage):
    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"contenido", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    photo_file = Path(photo.folder) / "cache" / "Media Cache" / "a.mcdb"
    if damage == "falta":
        photo_file.unlink()
    else:
        photo_file.write_bytes(b"otro")
    before = _snapshot(root)
    with pytest.raises(fotos.PhotoError):
        rec.restore(str(root), photo, contents, diff)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


def test_espacio_insuficiente(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"contenido", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)

    class Usage:
        free = 0
        total = 0
        used = 0

    monkeypatch.setattr(rec.shutil, "disk_usage", lambda path: Usage())
    before = _snapshot(root)
    with pytest.raises(rec.RestoreError, match="faltan"):
        rec.restore(str(root), photo, contents, diff)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


@pytest.mark.parametrize("where", ["previos", "nuevos"])
def test_permission_error_en_movimiento_vuelve_atras(tmp_path, monkeypatch, where):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\cambiado.mcdb", b"viejo", T0)
    _write_rel(root, "Media Cache\\sobra.mcdb", b"sobra", T0)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\cambiado.mcdb": (b"nuevo!!", T0),
        "Media Cache\\falta.mcdb": (b"falta", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    original_replace = os.replace

    def failing_replace(source, target):
        source_text, target_text = str(source), str(target)
        if where == "previos" and "previos" in target_text:
            raise PermissionError("en uso")
        if (where == "nuevos" and "nuevos" in source_text
                and not _is_copy_temp(source_text)):
            raise PermissionError("en uso")
        return original_replace(source, target)

    monkeypatch.setattr(os, "replace", failing_replace)
    before = _snapshot(root)
    with pytest.raises(rec.RestoreError):
        rec.restore(str(root), photo, contents, diff)
    monkeypatch.setattr(os, "replace", original_replace)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()
    assert not (root / rec.UNDO_DIR).exists()


def test_cancelar_durante_la_copia(tmp_path):
    import threading

    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"a" * 100, T0),
        "Media Cache\\b.mcdb": (b"b" * 100, T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    cancel = threading.Event()
    before = _snapshot(root)

    def on_progress(done, total):
        if done > 0:
            cancel.set()

    with pytest.raises(cache.AnalysisCancelled):
        rec.restore(str(root), photo, contents, diff, progress=on_progress, cancel=cancel)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


def test_parcial_de_un_grupo_trae_solo_sus_ficheros(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\g0.mcdb", b"vivo-g0", T0)
    _write_rel(root, "Media Cache\\g1b.mcdb", b"g1b-viejo", T0)
    _write_rel(root, "Media Cache\\extra.mcdb", b"extra", T0)
    membership = {
        _key("Media Cache\\g0.mcdb"): (0,),
        _key("Media Cache\\g1a.mcdb"): (1,),
        _key("Media Cache\\g1b.mcdb"): (1,),
    }
    groups = [
        fotos.Group("project", "g0", "g0"),
        fotos.Group("project", "g1", "g1"),
    ]
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\g0.mcdb": (b"foto-g0-largo", T0),
        "Media Cache\\g1a.mcdb": (b"g1a", T0),
        "Media Cache\\g1b.mcdb": (b"g1b-nuevo-largo", T0),
    }, membership=membership, groups=groups)
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_PARTIAL,
                       group_ids=frozenset({1}))
    assert diff.remove == ()
    assert diff.add == (_key("Media Cache\\g1a.mcdb"),)
    assert diff.replace == (_key("Media Cache\\g1b.mcdb"),)
    result = rec.restore(str(root), photo, contents, diff)
    assert result.removed == 0
    assert (root / "Media Cache" / "g0.mcdb").read_bytes() == b"vivo-g0"
    assert (root / "Media Cache" / "extra.mcdb").read_bytes() == b"extra"
    assert (root / "Media Cache" / "g1a.mcdb").read_bytes() == b"g1a"
    assert (root / "Media Cache" / "g1b.mcdb").read_bytes() == b"g1b-nuevo-largo"


def test_undo_tras_restore_deja_todo_byte_a_byte_igual(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\igual.mcdb", b"igual", T0)
    _write_rel(root, "Media Cache\\cambiado.mcdb", b"viejo", T0)
    _write_rel(root, "Media Cache\\sobra.mcdb", b"sobra", T0)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\igual.mcdb": (b"igual", T0),
        "Media Cache\\cambiado.mcdb": (b"nuevo!!", T0),
        "Media Cache\\falta.mcdb": (b"falta", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    assert _snapshot(root) != before
    info = rec.undo_info(str(root))
    assert info is not None
    assert info.files == 2
    assert info.bytes == len(b"viejo") + len(b"sobra")
    assert info.title == photo.title
    rec.undo(str(root))
    assert _snapshot(root) == before
    assert rec.undo_info(str(root)) is None
    assert not (root / rec.UNDO_DIR).exists()


def test_segunda_recuperacion_sustituye_el_deshacer(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"v0", T0)
    photo1, contents1 = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"v1-uno", T0),
    }, title="2026.12.23 - primera")
    diff1 = rec.compare(_disk_live(root), photo1.title, contents1, rec.MODE_EXACT)
    rec.restore(str(root), photo1, contents1, diff1)

    photo2, contents2 = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"v2-dos-largo", T0),
    }, title="2026.12.24 - segunda")
    diff2 = rec.compare(_disk_live(root), photo2.title, contents2, rec.MODE_EXACT)
    rec.restore(str(root), photo2, contents2, diff2)
    info = rec.undo_info(str(root))
    assert info is not None and info.title == photo2.title
    rec.undo(str(root))
    assert (root / "Media Cache" / "a.mcdb").read_bytes() == b"v1-uno"


def test_diario_manipulado_con_dos_puntos_rechazado_sin_mover(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"vivo", T0)
    before = _snapshot(root)
    work = root / rec.WORK_DIR
    work.mkdir(parents=True)
    journal = {
        "version": 1, "state": "moviendo", "title": "foto", "mode": rec.MODE_EXACT,
        "created": "2026.12.23T10:00:00+01:00",
        "displaced": ["..\\x"], "placed": [],
    }
    (work / "operacion.json").write_text(
        __import__("json").dumps(journal), encoding="utf-8"
    )
    with pytest.raises(rec.RestoreError):
        rec.recover_pending(str(root))
    assert _snapshot(root) == before
    assert (work / "operacion.json").exists()

    (work / "operacion.json").unlink()
    work.rmdir()
    undo = root / rec.UNDO_DIR
    previos = undo / "previos" / "Media Cache"
    previos.mkdir(parents=True)
    (previos / "a.mcdb").write_bytes(b"viejo")
    journal["state"] = "completa"
    journal["displaced"] = ["Media Cache\\a.mcdb"]
    journal["placed"] = ["..\\x"]
    (undo / "operacion.json").write_text(
        __import__("json").dumps(journal), encoding="utf-8"
    )
    with pytest.raises(rec.RestoreError):
        rec.undo_info(str(root))
    with pytest.raises(rec.RestoreError):
        rec.undo(str(root))
    assert _snapshot(root) == before
    assert (root / "Media Cache" / "a.mcdb").read_bytes() == b"vivo"


class Crash(BaseException):
    pass


ENTRIES_BEFORE = {
    "Media Cache\\igual.mcdb": (b"igual", T0),
    "Media Cache\\r1.mcdb": (b"viejo-1", T0),
    "Media Cache\\r2.mcdb": (b"viejo-2-largo", T0),
    "Media Cache\\q1.mcdb": (b"sobra-1", T0),
    "Media Cache\\q2.mcdb": (b"sobra-2-largo", T0),
}

ENTRIES_PHOTO = {
    "Media Cache\\igual.mcdb": (b"igual", T0),
    "Media Cache\\r1.mcdb": (b"nuevo-r1-largo", T0 + 5),
    "Media Cache\\r2.mcdb": (b"nuevo-r2", T0 + 10),
    "Media Cache\\a1.mcdb": (b"alta-1", T0 + 20),
    "Media Cache\\a2.mcdb": (b"alta-2-largo", T0 + 30),
}


def _reset_root(root: Path, entries: dict[str, tuple[bytes, int]]) -> None:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    for rel, (data, mtime_ns) in entries.items():
        _write_rel(root, rel, data, mtime_ns)


def _photo_snapshot() -> dict[str, bytes]:
    return {
        rel.replace("\\", "/"): data
        for rel, (data, _) in ENTRIES_PHOTO.items()
    }


def _run_patched(crash_at: int, func):
    original_replace = os.replace
    original_rename = os.rename
    counter = {"n": 0}

    def wrap_replace(source, target):
        if not _is_copy_temp(str(source)):
            counter["n"] += 1
            if counter["n"] == crash_at:
                raise Crash("corte")
        return original_replace(source, target)

    def wrap_rename(source, target):
        counter["n"] += 1
        if counter["n"] == crash_at:
            raise Crash("corte")
        return original_rename(source, target)

    os.replace = wrap_replace
    os.rename = wrap_rename
    crashed = False
    try:
        try:
            func()
        except Crash:
            crashed = True
    finally:
        os.replace = original_replace
        os.rename = original_rename
    return crashed, counter["n"]


def _assert_restored_state(root: Path, before: dict[str, bytes]) -> None:
    snapshot = _snapshot(root)
    assert snapshot == before or snapshot == _photo_snapshot()
    assert not rec.has_pending(str(root))


def test_corte_en_cada_movimiento_de_restore(tmp_path):
    root = tmp_path / "cache"
    _reset_root(root, ENTRIES_BEFORE)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, ENTRIES_PHOTO)
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    assert len(diff.add) == 2 and len(diff.replace) == 2 and len(diff.remove) == 2
    previas = dict(ENTRIES_BEFORE)
    previas["Media Cache\\antiguo.mcdb"] = (b"antiguo", T0)
    prev_photo, prev_contents = _photo_fixture(
        tmp_path, ENTRIES_BEFORE, title="2026.12.20 - previa"
    )
    _reset_root(root, previas)
    prev_diff = rec.compare(_disk_live(root), prev_photo.title, prev_contents, rec.MODE_EXACT)
    assert prev_diff.remove
    crashed_calls = 0
    n = 1
    while n < 50:
        _reset_root(root, previas)
        rec.restore(str(root), prev_photo, prev_contents, prev_diff)
        assert rec.undo_info(str(root)) is not None
        crashed, total = _run_patched(
            n, lambda: rec.restore(str(root), photo, contents, diff)
        )
        if not crashed:
            assert total == n - 1
            assert _snapshot(root) == _photo_snapshot()
            break
        crashed_calls += 1
        rec.recover_pending(str(root))
        _assert_restored_state(root, before)
        n += 1
    assert crashed_calls == total
    assert crashed_calls >= 10


def test_corte_durante_la_copia_se_descarta(tmp_path):
    for copy_call in (1, 2):
        root = tmp_path / f"cache{copy_call}"
        _reset_root(root, ENTRIES_BEFORE)
        before = _snapshot(root)
        photo, contents = _photo_fixture(tmp_path, ENTRIES_PHOTO)
        diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
        original_replace = os.replace
        seen = {"n": 0}

        def wrap_replace(source, target):
            if _is_copy_temp(str(source)):
                seen["n"] += 1
                if seen["n"] == copy_call:
                    raise Crash("corte en copia")
            return original_replace(source, target)

        os.replace = wrap_replace
        try:
            with pytest.raises(Crash):
                rec.restore(str(root), photo, contents, diff)
        finally:
            os.replace = original_replace
        assert rec.has_pending(str(root))
        assert _snapshot(root) == before
        message = rec.recover_pending(str(root))
        assert "descartada" in message
        assert _snapshot(root) == before
        assert not rec.has_pending(str(root))


def test_corte_en_cada_movimiento_de_undo_con_segunda_interrupcion(tmp_path):
    root = tmp_path / "cache"
    _reset_root(root, ENTRIES_BEFORE)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, ENTRIES_PHOTO)
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    crashed_calls = 0
    second_interruptions = 0
    total = 0
    n = 1
    while n < 50:
        _reset_root(root, ENTRIES_BEFORE)
        rec.restore(str(root), photo, contents, diff)
        photo_state = _snapshot(root)
        crashed, total = _run_patched(n, lambda: rec.undo(str(root)))
        if not crashed:
            assert total == n - 1
            assert _snapshot(root) == before
            break
        crashed_calls += 1
        m = 1
        while m < 50:
            _reset_root(root, ENTRIES_BEFORE)
            rec.restore(str(root), photo, contents, diff)
            crashed_undo, _ = _run_patched(n, lambda: rec.undo(str(root)))
            assert crashed_undo
            crashed_again, _ = _run_patched(
                m, lambda: rec.recover_pending(str(root))
            )
            if crashed_again:
                second_interruptions += 1
                rec.recover_pending(str(root))
            snapshot = _snapshot(root)
            assert snapshot == before or snapshot == photo_state
            assert not rec.has_pending(str(root))
            if not crashed_again:
                break
            m += 1
        n += 1
    assert crashed_calls == total
    assert crashed_calls >= 10
    assert second_interruptions > 0


def test_readonly_en_previos_no_bloquea_restore_ni_undo(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\ro.mcdb", b"viejo", T0)
    _write_rel(root, "Media Cache\\sobra.mcdb", b"sobra", T0)
    ro = root / "Media Cache" / "ro.mcdb"
    os.chmod(ro, 0o444)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\ro.mcdb": (b"nuevo-largo", T0),
    })
    diff1 = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)

    def borrar_leftovers():
        return [
            entry.name for entry in root.iterdir()
            if entry.name.startswith((rec.WORK_DIR + ".borrar", rec.UNDO_DIR + ".borrar"))
        ]

    rec.restore(str(root), photo, contents, diff1)
    assert rec.undo_info(str(root)) is not None
    rec.discard_undo(str(root))
    assert rec.undo_info(str(root)) is None
    assert borrar_leftovers() == []
    assert (root / "Media Cache" / "ro.mcdb").read_bytes() == b"nuevo-largo"
    os.chmod(root / "Media Cache" / "ro.mcdb", 0o444)
    mid = _snapshot(root)
    photo2, contents2 = _photo_fixture(tmp_path, {
        "Media Cache\\ro.mcdb": (b"otro-mas-largo", T0),
    }, title="2026.12.24 - segunda")
    diff2 = rec.compare(_disk_live(root), photo2.title, contents2, rec.MODE_EXACT)
    rec.restore(str(root), photo2, contents2, diff2)
    assert (root / "Media Cache" / "ro.mcdb").read_bytes() == b"otro-mas-largo"
    assert rec.undo_info(str(root)) is not None
    rec.undo(str(root))
    assert _snapshot(root) == mid
    assert rec.undo_info(str(root)) is None
    assert borrar_leftovers() == []
    os.chmod(root / "Media Cache" / "ro.mcdb", 0o666)


def test_resto_borrar_imborrable_no_impide_operar(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"base", T0)
    photo1, contents1 = _photo_fixture(
        tmp_path, {"Media Cache\\a.mcdb": (b"uno-largo", T0)},
        title="2026.12.23 - uno",
    )
    photo2, contents2 = _photo_fixture(
        tmp_path, {"Media Cache\\a.mcdb": (b"dos-mas-largo", T0)},
        title="2026.12.23 - dos",
    )
    photo3, contents3 = _photo_fixture(
        tmp_path, {"Media Cache\\a.mcdb": (b"tres-mas-largo-aun", T0)},
        title="2026.12.23 - tres",
    )
    diff1 = rec.compare(_disk_live(root), photo1.title, contents1, rec.MODE_EXACT)
    rec.restore(str(root), photo1, contents1, diff1)
    remnant = root / (rec.WORK_DIR + ".borrar")
    remnant.mkdir()
    _write_file(remnant / "x.txt", b"x")
    original_remove = rec._remove_tree

    def blocked(path):
        if ".borrar" in os.path.basename(str(path)):
            raise PermissionError("bloqueado")
        return original_remove(path)

    monkeypatch.setattr(rec, "_remove_tree", blocked)
    diff2 = rec.compare(_disk_live(root), photo2.title, contents2, rec.MODE_EXACT)
    rec.restore(str(root), photo2, contents2, diff2)
    assert (root / "Media Cache" / "a.mcdb").read_bytes() == b"dos-mas-largo"
    assert remnant.exists()
    rec.undo(str(root))
    assert (root / "Media Cache" / "a.mcdb").read_bytes() == b"uno-largo"
    assert rec.undo_info(str(root)) is None
    diff3 = rec.compare(_disk_live(root), photo3.title, contents3, rec.MODE_EXACT)
    rec.restore(str(root), photo3, contents3, diff3)
    assert rec.undo_info(str(root)) is not None
    rec.discard_undo(str(root))
    assert rec.undo_info(str(root)) is None
    assert (root / "Media Cache" / "a.mcdb").read_bytes() == b"tres-mas-largo-aun"


def test_add_creado_durante_la_copia_no_se_pisa(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\cambiado.mcdb", b"viejo", T0)
    _write_rel(root, "Media Cache\\sobra.mcdb", b"sobra", T0)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\cambiado.mcdb": (b"nuevo!!", T0),
        "Media Cache\\nuevo.mcdb": (b"de la foto", T0 + 10),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)

    def on_progress(done, total):
        if done > 0:
            _write_rel(root, "Media Cache\\nuevo.mcdb", b"de premiere")

    with pytest.raises(rec.RestoreError):
        rec.restore(str(root), photo, contents, diff, progress=on_progress)
    expected = dict(before)
    expected["Media Cache/nuevo.mcdb"] = b"de premiere"
    assert _snapshot(root) == expected
    assert not (root / rec.WORK_DIR).exists()
    assert rec.undo_info(str(root)) is None


def test_replace_borrado_y_undo_cortado_en_cada_movimiento(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\r.mcdb", b"original", T0)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\r.mcdb": (b"nuevo-largo", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    crashed_calls = 0
    total = 0
    n = 1
    while n < 50:
        _reset_root(root, {"Media Cache\\r.mcdb": (b"original", T0)})
        rec.restore(str(root), photo, contents, diff)
        (root / "Media Cache" / "r.mcdb").unlink()
        crashed, total = _run_patched(n, lambda: rec.undo(str(root)))
        if not crashed:
            assert total == n - 1
        else:
            crashed_calls += 1
            rec.recover_pending(str(root))
            if rec.undo_info(str(root)) is not None:
                rec.undo(str(root))
        assert (root / "Media Cache" / "r.mcdb").read_bytes() == b"original"
        assert not rec.has_pending(str(root))
        if not crashed:
            break
        n += 1
    assert crashed_calls == total
    assert crashed_calls >= 4


def _make_junction(target: Path, link: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(str(target), str(link), target_is_directory=True)


def _remove_junction(link: Path) -> None:
    if os.name == "nt":
        os.rmdir(str(link))
    else:
        os.unlink(str(link))


def test_discard_undo_borra_sin_tocar_la_cache(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"viejo", T0)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"nuevo-largo", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    after = _snapshot(root)
    rec.discard_undo(str(root))
    assert rec.undo_info(str(root)) is None
    assert _snapshot(root) == after
    rec.discard_undo(str(root))
    with pytest.raises(rec.RestoreError):
        rec.undo(str(root))


def test_diario_ilegible_pide_revision_y_no_borra(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"vivo", T0)
    before = _snapshot(root)
    work = root / rec.WORK_DIR
    work.mkdir()
    (work / "operacion.json").write_text("{no es json", encoding="utf-8")
    with pytest.raises(rec.RestoreError, match="mano"):
        rec.recover_pending(str(root))
    assert _snapshot(root) == before
    assert (work / "operacion.json").exists()
    shutil.rmtree(work)
    undo = root / rec.UNDO_DIR
    undo.mkdir()
    (undo / "operacion.json").write_text("{tampoco", encoding="utf-8")
    with pytest.raises(rec.RestoreError, match="mano"):
        rec.undo_info(str(root))
    with pytest.raises(rec.RestoreError, match="mano"):
        rec.undo(str(root))
    assert _snapshot(root) == before
    assert (undo / "operacion.json").exists()


def test_work_dir_y_undo_dir_como_union(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    _write_rel(root, "Media Cache\\a.mcdb", b"vivo", T0)
    real = tmp_path / "real"
    real.mkdir()
    _write_file(real / "x.bin", b"real")
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"nuevo-largo", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    work = root / rec.WORK_DIR
    _make_junction(real, work)
    try:
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.restore(str(root), photo, contents, diff)
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.recover_pending(str(root))
    finally:
        _remove_junction(work)
    undo = root / rec.UNDO_DIR
    _make_junction(real, undo)
    try:
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.undo_info(str(root))
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.undo(str(root))
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.discard_undo(str(root))
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.restore(str(root), photo, contents, diff)
    finally:
        _remove_junction(undo)
    assert (real / "x.bin").read_bytes() == b"real"


def test_vuelta_atras_fallida_conserva_work_y_reintenta(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\cambiado.mcdb", b"viejo", T0)
    _write_rel(root, "Media Cache\\sobra.mcdb", b"sobra", T0)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\cambiado.mcdb": (b"nuevo!!", T0),
        "Media Cache\\falta.mcdb": (b"falta", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    original_replace = os.replace

    def failing_replace(source, target):
        source_text = str(source)
        if _is_copy_temp(source_text):
            return original_replace(source, target)
        if "nuevos" in source_text or "previos" in source_text:
            raise PermissionError("bloqueado")
        return original_replace(source, target)

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(rec.RestoreError, match="vuelta atrás"):
        rec.restore(str(root), photo, contents, diff)
    monkeypatch.setattr(os, "replace", original_replace)
    assert rec.has_pending(str(root))
    message = rec.recover_pending(str(root))
    assert "estado anterior" in message
    assert _snapshot(root) == before
    assert not rec.has_pending(str(root))


def test_recover_pending_estado_completa_finaliza(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"viejo", T0)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"nuevo-largo", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    original_rename = os.rename

    def failing_rename(source, target):
        if str(target).rstrip("\\").endswith(rec.UNDO_DIR):
            raise Crash("corte al finalizar")
        return original_rename(source, target)

    os.rename = failing_rename
    try:
        with pytest.raises(Crash):
            rec.restore(str(root), photo, contents, diff)
    finally:
        os.rename = original_rename
    assert rec.has_pending(str(root))
    message = rec.recover_pending(str(root))
    assert "terminada tras una interrupción" in message
    assert _snapshot(root) == {"Media Cache/a.mcdb": b"nuevo-largo"}
    assert not rec.has_pending(str(root))
    assert rec.undo_info(str(root)) is not None


def test_fallo_del_diario_paso6_limpia_work_y_paso9_vuelve_atras(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"viejo", T0)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"nuevo-largo", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    original_replace = os.replace
    for fail_on in (1, 2):
        seen = {"n": 0}

        def failing_replace(source, target):
            if os.path.basename(str(target)) == "operacion.json":
                seen["n"] += 1
                if seen["n"] == fail_on:
                    raise PermissionError("diario bloqueado")
            return original_replace(source, target)

        os.replace = failing_replace
        try:
            with pytest.raises(rec.RestoreError):
                rec.restore(str(root), photo, contents, diff)
        finally:
            os.replace = original_replace
        assert _snapshot(root) == before
        assert not (root / rec.WORK_DIR).exists()
        assert rec.undo_info(str(root)) is None


def test_fallo_solo_al_borrar_tras_vuelta_atras_no_se_reporta_como_fallo(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\cambiado.mcdb", b"viejo", T0)
    _write_rel(root, "Media Cache\\sobra.mcdb", b"sobra", T0)
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\cambiado.mcdb": (b"nuevo!!", T0),
        "Media Cache\\falta.mcdb": (b"falta", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    original_replace = os.replace

    def move_failure(source, target):
        if "nuevos" in str(source) and not _is_copy_temp(str(source)):
            raise PermissionError("en uso")
        return original_replace(source, target)

    original_remove = rec._remove_tree

    def delete_failure(path):
        if os.path.basename(str(path)).endswith(".borrar") or ".borrar-" in os.path.basename(str(path)):
            raise PermissionError("no se puede borrar")
        return original_remove(path)

    monkeypatch.setattr(os, "replace", move_failure)
    monkeypatch.setattr(rec, "_remove_tree", delete_failure)
    with pytest.raises(rec.RestoreError) as caught:
        rec.restore(str(root), photo, contents, diff)
    message = str(caught.value)
    assert "Además" not in message
    assert "estado anterior" in message
    assert _snapshot(root) == before
    assert not rec.has_pending(str(root))


def test_count_tree_errores_no_se_silencian(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"viejo", T0)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"nuevo-largo", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    original_scandir = os.scandir

    def failing_scandir(path):
        if "previos" in str(path):
            raise PermissionError("sin permiso")
        return original_scandir(path)

    monkeypatch.setattr(os, "scandir", failing_scandir)
    with pytest.raises(rec.RestoreError, match="previos"):
        rec.undo_info(str(root))


def test_recover_sin_diario_con_previos_no_borra(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"vivo", T0)
    before = _snapshot(root)
    work = root / rec.WORK_DIR
    previos = work / "previos" / "Media Cache"
    previos.mkdir(parents=True)
    (previos / "viejo.mcdb").write_bytes(b"guardado")
    with pytest.raises(rec.RestoreError, match="mano"):
        rec.recover_pending(str(root))
    assert _snapshot(root) == before
    assert (previos / "viejo.mcdb").read_bytes() == b"guardado"


def test_recover_sin_diario_error_al_mirar_no_descarta(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"vivo", T0)
    work = root / rec.WORK_DIR
    (work / "nuevos").mkdir(parents=True)
    original_stat = os.stat

    def failing_stat(path, *args, **kwargs):
        if os.path.basename(str(path)) == "operacion.json":
            raise PermissionError("sin permiso")
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", failing_stat)
    with pytest.raises(rec.RestoreError, match="mano"):
        rec.recover_pending(str(root))
    assert (work / "nuevos").exists()


def test_bytes_copiados_distintos_del_inventario_es_error(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    root.mkdir()
    before = _snapshot(root)
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"contenido", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    original_copy = rec.fotos.copy_file

    def bad_copy(source, target, mtime_ns, cancel=None):
        original_copy(source, target, mtime_ns, cancel)
        return contents.files[_key("Media Cache\\a.mcdb")].size - 1

    monkeypatch.setattr(rec.fotos, "copy_file", bad_copy)
    with pytest.raises(rec.RestoreError):
        rec.restore(str(root), photo, contents, diff)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


def test_diario_hace_fsync(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"contenido", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    original_fsync = os.fsync
    calls = {"n": 0}

    def counting_fsync(fd):
        calls["n"] += 1
        return original_fsync(fd)

    monkeypatch.setattr(os, "fsync", counting_fsync)
    rec.restore(str(root), photo, contents, diff)
    assert calls["n"] >= 2


def _restored(tmp_path: Path, before: dict[str, bytes], after: dict[str, bytes]):
    """Caché con `before` y comparación contra una foto con `after`, sin recuperar."""
    root = tmp_path / "cache"
    root.mkdir()
    for rel, data in before.items():
        _write_rel(root, rel, data)
    photo, contents = _photo_fixture(
        tmp_path, {rel: (data, T0) for rel, data in after.items()}
    )
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    return root, photo, contents, diff


BEFORE = {"Media Cache\\c.mcdb": b"viejo", "Media Cache\\s.mcdb": b"sobra"}
AFTER = {"Media Cache\\c.mcdb": b"nuevo!!", "Media Cache\\f.mcdb": b"falta"}


def _fail_lstat(monkeypatch, *parts: str) -> None:
    """Hace que mirar una ruta acabada en `parts` dé PermissionError."""
    original = os.lstat
    suffix = os.path.join(*parts)

    def failing(path, *args, **kwargs):
        if str(path).endswith(suffix):
            raise PermissionError("sin permiso")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", failing)


def _fail_rename(monkeypatch, suffix: str) -> None:
    original = os.rename

    def failing(source, target):
        if str(target).endswith(suffix):
            raise PermissionError("carpeta bloqueada")
        return original(source, target)

    monkeypatch.setattr(os, "rename", failing)


@pytest.mark.parametrize("action", ["undo", "recover"])
def test_error_al_mirar_previos_no_borra_el_original(tmp_path, monkeypatch, action):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    before = _snapshot(root)
    rec.restore(str(root), photo, contents, diff)
    if action == "recover":
        journal = root / rec.UNDO_DIR / "operacion.json"
        journal.write_text(
            journal.read_text(encoding="utf-8").replace('"completa"', '"moviendo"'),
            encoding="utf-8",
        )
        os.rename(root / rec.UNDO_DIR, root / rec.WORK_DIR)
    _fail_lstat(monkeypatch, "previos", "Media Cache", "s.mcdb")
    with pytest.raises(rec.RestoreError, match="sin permiso") as caught:
        if action == "undo":
            rec.undo(str(root))
        else:
            rec.recover_pending(str(root))
    assert "Quedan ficheros" not in str(caught.value)
    saved = root / rec.WORK_DIR / "previos" / "Media Cache" / "s.mcdb"
    monkeypatch.undo()
    assert saved.read_bytes() == b"sobra"
    rec.recover_pending(str(root))
    assert _snapshot(root) == before


def test_error_al_mirar_un_alta_en_la_cache_no_da_exito(tmp_path, monkeypatch):
    root, photo, contents, diff = _restored(tmp_path, {}, {"Media Cache\\f.mcdb": b"falta"})
    rec.restore(str(root), photo, contents, diff)
    _fail_lstat(monkeypatch, "cache", "Media Cache", "f.mcdb")
    with pytest.raises(rec.RestoreError, match="sin permiso"):
        rec.undo(str(root))
    monkeypatch.undo()
    assert rec.has_pending(str(root))
    rec.recover_pending(str(root))
    assert _snapshot(root) == {}


def test_error_al_mirar_el_destino_no_pisa_lo_creado(tmp_path, monkeypatch):
    root, photo, contents, diff = _restored(tmp_path, {}, {"Media Cache\\f.mcdb": b"falta"})

    def on_progress(done, total):
        _write_rel(root, "Media Cache\\f.mcdb", b"de premiere")
        _fail_lstat(monkeypatch, "cache", "Media Cache", "f.mcdb")

    with pytest.raises(rec.RestoreError):
        rec.restore(str(root), photo, contents, diff, progress=on_progress)
    monkeypatch.undo()
    assert (root / "Media Cache" / "f.mcdb").read_bytes() == b"de premiere"


def test_error_al_mirar_la_carpeta_de_trabajo_es_restore_error(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    (root / rec.WORK_DIR).mkdir(parents=True)
    _fail_lstat(monkeypatch, rec.WORK_DIR)
    with pytest.raises(rec.RestoreError, match="sin permiso"):
        rec.has_pending(str(root))
    with pytest.raises(rec.RestoreError, match="sin permiso"):
        rec.recover_pending(str(root))


def test_vuelta_atras_con_ficheros_aun_guardados_conserva_la_carpeta(tmp_path):
    root = tmp_path / "cache"
    work = root / rec.WORK_DIR
    saved = work / "previos" / "Media Cache" / "olvidado.mcdb"
    _write_file(saved, b"guardado")
    journal = {
        "version": 1, "state": "moviendo", "title": "foto", "mode": rec.MODE_EXACT,
        "created": "2026.12.23T10:00:00+01:00", "displaced": [], "placed": [],
    }
    (work / "operacion.json").write_text(json.dumps(journal), encoding="utf-8")
    with pytest.raises(rec.RestoreError, match="Quedan ficheros"):
        rec.recover_pending(str(root))
    assert saved.read_bytes() == b"guardado"


def test_carpeta_bloqueada_tras_vuelta_atras_de_restore_avisa(tmp_path, monkeypatch):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    before = _snapshot(root)
    original = os.replace

    def move_failure(source, target):
        if "nuevos" in str(source) and not _is_copy_temp(str(source)):
            raise PermissionError("en uso")
        return original(source, target)

    monkeypatch.setattr(os, "replace", move_failure)
    _fail_rename(monkeypatch, ".borrar")
    with pytest.raises(rec.RestoreError, match="bloqueada") as caught:
        rec.restore(str(root), photo, contents, diff)
    assert "estado anterior" in str(caught.value)
    assert rec.WORK_DIR in str(caught.value)
    assert _snapshot(root) == before
    monkeypatch.undo()
    assert rec.has_pending(str(root))
    rec.recover_pending(str(root))
    assert not rec.has_pending(str(root))
    assert _snapshot(root) == before


def test_carpeta_bloqueada_tras_deshacer_avisa(tmp_path, monkeypatch):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    before = _snapshot(root)
    rec.restore(str(root), photo, contents, diff)
    _fail_rename(monkeypatch, ".borrar")
    with pytest.raises(rec.RestoreError, match="bloqueada"):
        rec.undo(str(root))
    with pytest.raises(rec.RestoreError, match="bloqueada"):
        rec.recover_pending(str(root))
    monkeypatch.undo()
    rec.recover_pending(str(root))
    assert not rec.has_pending(str(root))
    assert _snapshot(root) == before


@pytest.mark.parametrize("name", ["s.mcdb", "c.mcdb"])
def test_sobrante_o_cambiado_modificado_tras_comparar(tmp_path, name):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    _write_rel(root, "Media Cache\\" + name, b"tocado despues")
    before = _snapshot(root)
    with pytest.raises(rec.RestoreError, match="ha cambiado desde la comparación"):
        rec.restore(str(root), photo, contents, diff)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


def test_restore_y_undo_con_recuperacion_pendiente(tmp_path):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    rec.restore(str(root), photo, contents, diff)
    (root / rec.WORK_DIR).mkdir()
    before = _snapshot(root)
    with pytest.raises(rec.RestoreError, match="pendiente"):
        rec.restore(str(root), photo, contents, diff)
    with pytest.raises(rec.RestoreError, match="pendiente"):
        rec.undo(str(root))
    assert _snapshot(root) == before
    assert (root / rec.UNDO_DIR / "operacion.json").exists()


def test_error_al_limpiar_restos_es_restore_error(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    root.mkdir()

    def failing(path):
        raise PermissionError("sin permiso")

    monkeypatch.setattr(os, "scandir", failing)
    with pytest.raises(rec.RestoreError, match="limpiar restos"):
        rec.recover_pending(str(root))


def test_error_al_renombrar_al_finalizar_es_restore_error(tmp_path, monkeypatch):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    _fail_rename(monkeypatch, rec.UNDO_DIR)
    with pytest.raises(rec.RestoreError, match="recover_pending"):
        rec.restore(str(root), photo, contents, diff)
    monkeypatch.undo()
    assert "terminada" in rec.recover_pending(str(root))


def test_error_al_renombrar_al_deshacer_pide_reintentar_deshacer(tmp_path, monkeypatch):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    before = _snapshot(root)
    rec.restore(str(root), photo, contents, diff)
    _fail_rename(monkeypatch, rec.WORK_DIR)
    with pytest.raises(rec.RestoreError, match="Reintenta deshacer"):
        rec.undo(str(root))
    monkeypatch.undo()
    assert not rec.has_pending(str(root))
    rec.undo(str(root))
    assert _snapshot(root) == before


def test_carpeta_gestionada_como_union_no_se_toca(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    real = tmp_path / "real"
    _make_junction(real, root / "Media Cache")
    photo, contents = _photo_fixture(tmp_path, {"Media Cache\\a.mcdb": (b"a", T0)})
    diff = rec.compare({}, photo.title, contents, rec.MODE_EXACT)
    try:
        with pytest.raises(rec.RestoreError, match="carpeta gestionada"):
            rec.restore(str(root), photo, contents, diff)
    finally:
        _remove_junction(root / "Media Cache")
    assert list(real.iterdir()) == []
    assert not (root / rec.WORK_DIR).exists()


def test_restore_borra_las_carpetas_vacias_de_peak_files(tmp_path):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    (root / "Peak Files" / "vacia" / "dentro").mkdir(parents=True)
    _write_file(root / "Peak Files" / "llena" / "x.pek", b"x")
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_KEEP,
                       keep_keys=frozenset({_key("Peak Files\\llena\\x.pek")}))
    rec.restore(str(root), photo, contents, diff)
    assert not (root / "Peak Files" / "vacia").exists()
    assert (root / "Peak Files" / "llena" / "x.pek").exists()
    assert (root / "Peak Files").is_dir()


def test_no_poder_leer_peak_files_al_final_no_es_fallo(tmp_path, monkeypatch):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    (root / "Peak Files").mkdir()
    original_rename = os.rename
    original_scandir = os.scandir

    def failing_scandir(path):
        if str(path).endswith("Peak Files"):
            raise PermissionError("sin permiso")
        return original_scandir(path)

    def rename_then_block(source, target):
        original_rename(source, target)
        monkeypatch.setattr(os, "scandir", failing_scandir)

    monkeypatch.setattr(os, "rename", rename_then_block)
    result = rec.restore(str(root), photo, contents, diff)
    assert result.replaced == 1
    assert not rec.has_pending(str(root))


@pytest.mark.parametrize("after", [{"Media Cache\\c.mcdb": b"viejo"}, AFTER],
                         ids=["sin_copias", "tras_la_ultima_copia"])
def test_cancelar_justo_antes_del_diario(tmp_path, after):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, after)
    before = _snapshot(root)
    cancel = threading.Event()
    if not diff.add and not diff.replace:
        cancel.set()

    def on_progress(done, total):
        if done >= total:
            cancel.set()

    with pytest.raises(cache.AnalysisCancelled):
        rec.restore(str(root), photo, contents, diff, progress=on_progress, cancel=cancel)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


def test_deshacer_sobre_un_destino_de_solo_lectura(tmp_path):
    root, photo, contents, diff = _restored(tmp_path, BEFORE, AFTER)
    before = _snapshot(root)
    rec.restore(str(root), photo, contents, diff)
    created = root / "Media Cache" / "s.mcdb"
    _write_file(created, b"de premiere")
    os.chmod(created, 0o444)
    rec.undo(str(root))
    assert _snapshot(root) == before


DB_REL = "Media Cache Files\\proyecto.prmdc2"


def _make_wal_state(tmp_path: Path, name: str, rows: list[str]) -> dict[str, bytes]:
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
        state: dict[str, bytes] = {}
        for suffix in ("", "-wal", "-shm"):
            path = Path(str(db_path) + suffix)
            if path.exists():
                state[suffix] = path.read_bytes()
        return state
    finally:
        conn.close()


def _make_checkpoint_state(tmp_path: Path, name: str, rows: list[str]) -> dict[str, bytes]:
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
    return {"": db_path.read_bytes()}


def _write_state(root: Path, state: dict[str, bytes]) -> None:
    for suffix, data in state.items():
        _write_rel(root, DB_REL + suffix, data, T0)


def _state_entries(
    state: dict[str, bytes], mtime_ns: int = T0
) -> dict[str, tuple[bytes, int]]:
    return {
        DB_REL + suffix: (data, mtime_ns) for suffix, data in state.items()
    }


def _current_db_state(root: Path) -> dict[str, bytes]:
    state: dict[str, bytes] = {}
    folder = root.joinpath(*DB_REL.split("\\"))
    for suffix in ("", "-wal", "-shm"):
        path = folder.with_name("proyecto.prmdc2" + suffix)
        if path.exists():
            state[suffix] = path.read_bytes()
    return state


def _assert_sqlite_ok(tmp_path: Path, state: dict[str, bytes], rows: set[str]) -> None:
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as folder:
        db_path = Path(folder) / "proyecto.prmdc2"
        for suffix, data in state.items():
            Path(str(db_path) + suffix).write_bytes(data)
        conn = sqlite3.connect(db_path)
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            found = {row[0] for row in conn.execute("SELECT v FROM datos")}
            assert found == rows
        finally:
            conn.close()


@pytest.mark.parametrize("mode", [rec.MODE_EXACT, rec.MODE_PARTIAL])
def test_sqlite_wal_es_una_unidad_al_recuperar_y_deshacer(tmp_path, mode):
    live_state = _make_wal_state(tmp_path, "vivo", ["a", "b"])
    photo_state = _make_checkpoint_state(tmp_path, "foto", ["a", "b"])
    root = tmp_path / "cache"
    root.mkdir()
    _write_state(root, live_state)
    entries = _state_entries(photo_state)
    keys = [_key(rel) for rel in entries]
    photo, contents = _photo_fixture(
        tmp_path, entries, membership={key: (0,) for key in keys}
    )
    group_ids = frozenset({0}) if mode == rec.MODE_PARTIAL else frozenset()
    diff = rec.compare(
        _disk_live(root), photo.title, contents, mode, group_ids=group_ids
    )
    assert _key(DB_REL + "-wal") in diff.remove
    assert _key(DB_REL + "-shm") in diff.remove
    assert _key(DB_REL) in diff.replace

    rec.restore(str(root), photo, contents, diff)

    state = _current_db_state(root)
    assert set(state) == {""}
    _assert_sqlite_ok(tmp_path, state, {"a", "b"})
    previos = root / rec.UNDO_DIR / "previos"
    assert previos.joinpath(*DB_REL.split("\\")).with_name(
        "proyecto.prmdc2-wal"
    ).exists()

    rec.undo(str(root))
    state = _current_db_state(root)
    assert state == live_state
    _assert_sqlite_ok(tmp_path, state, {"a", "b"})


def test_sqlite_wal_conservar_no_mezcla_companeros(tmp_path):
    live_state = _make_wal_state(tmp_path, "vivo", ["vivo"])
    photo_state = _make_wal_state(tmp_path, "foto", ["foto-distinta"])
    root = tmp_path / "cache"
    root.mkdir()
    _write_state(root, live_state)
    photo, contents = _photo_fixture(
        tmp_path, _state_entries(photo_state, T0 + 10_000_000_000)
    )
    keep = frozenset({_key(DB_REL)})
    diff = rec.compare(
        _disk_live(root), photo.title, contents, rec.MODE_KEEP, keep_keys=keep
    )
    assert diff.remove == ()
    assert diff.add == ()
    assert diff.replace == ()
    rec.restore(str(root), photo, contents, diff)
    state = _current_db_state(root)
    assert state == live_state
    _assert_sqlite_ok(tmp_path, state, {"vivo"})


def test_sqlite_undo_retira_companeros_creados_despues(tmp_path):
    live_state = _make_checkpoint_state(tmp_path, "vivo", ["a"])
    photo_state = _make_checkpoint_state(tmp_path, "foto", ["b"])
    root = tmp_path / "cache"
    root.mkdir()
    _write_state(root, live_state)
    photo, contents = _photo_fixture(
        tmp_path, _state_entries(photo_state, T0 + 10_000_000_000)
    )
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    assert _current_db_state(root) == photo_state
    base_dir = root / "Media Cache Files"
    (base_dir / "proyecto.prmdc2-wal").write_bytes(b"wal-nuevo")
    (base_dir / "proyecto.prmdc2-shm").write_bytes(b"shm-nuevo")

    rec.undo(str(root))

    state = _current_db_state(root)
    assert state == live_state
    _assert_sqlite_ok(tmp_path, state, {"a"})


def test_restore_rechaza_junction_en_subcarpeta(tmp_path):
    root = tmp_path / "cache"
    (root / "Peak Files").mkdir(parents=True)
    outside = tmp_path / "fuera"
    outside.mkdir()
    junction = root / "Peak Files" / "2026-01-01"
    _make_junction(outside, junction)
    try:
        photo, contents = _photo_fixture(tmp_path, {
            "Peak Files\\2026-01-01\\a.pek": (b"contenido", T0),
        })
        diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.restore(str(root), photo, contents, diff)
        assert list(outside.iterdir()) == []
        assert not (root / rec.WORK_DIR).exists()
    finally:
        _remove_junction(junction)


def test_undo_rechaza_junction_en_componente(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Peak Files\\sub\\a.pek": (b"contenido", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    folder = root / "Peak Files" / "sub"
    shutil.rmtree(folder)
    outside = tmp_path / "fuera"
    outside.mkdir()
    (outside / "a.pek").write_bytes(b"ajeno")
    junction = folder
    _make_junction(outside, junction)
    try:
        with pytest.raises(rec.RestoreError, match="enlace o unión"):
            rec.undo(str(root))
        assert (outside / "a.pek").read_bytes() == b"ajeno"
    finally:
        _remove_junction(junction)


class _AppsOpen(Exception):
    pass


def test_restore_comprueba_apps_antes_del_diario(tmp_path):
    root = tmp_path / "cache"
    root.mkdir()
    photo, contents = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"contenido", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    before = _snapshot(root)

    def check():
        raise _AppsOpen("apps abiertas")

    with pytest.raises(_AppsOpen):
        rec.restore(str(root), photo, contents, diff, check=check)
    assert _snapshot(root) == before
    assert not (root / rec.WORK_DIR).exists()


def test_undo_quita_carpeta_vacia_donde_toca_fichero(tmp_path):
    root = tmp_path / "cache"
    _write_rel(root, "Peak Files\\a", b"archivo", T0)
    photo, contents = _photo_fixture(tmp_path, {
        "Peak Files\\a\\b.pek": (b"dentro", T0),
    })
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    assert (root / "Peak Files" / "a" / "b.pek").read_bytes() == b"dentro"

    rec.undo(str(root))

    assert (root / "Peak Files" / "a").read_bytes() == b"archivo"
    assert rec.undo_info(str(root)) is None


def test_recuperacion_terminada_avisa_solo_falta_limpieza(tmp_path, monkeypatch):
    root = tmp_path / "cache"
    _write_rel(root, "Media Cache\\a.mcdb", b"v0", T0)
    photo1, contents1 = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"v1-largo", T0),
    }, title="2026.12.23 - uno")
    diff1 = rec.compare(_disk_live(root), photo1.title, contents1, rec.MODE_EXACT)
    rec.restore(str(root), photo1, contents1, diff1)
    photo2, contents2 = _photo_fixture(tmp_path, {
        "Media Cache\\a.mcdb": (b"v2-mas-largo-aun", T0),
    }, title="2026.12.23 - dos")
    diff2 = rec.compare(_disk_live(root), photo2.title, contents2, rec.MODE_EXACT)
    _fail_rename(monkeypatch, ".borrar")
    with pytest.raises(rec.RestoreError) as caught:
        rec.restore(str(root), photo2, contents2, diff2)
    message = str(caught.value)
    assert "ya está hecha" in message
    assert "limpiar" in message
    assert (root / "Media Cache" / "a.mcdb").read_bytes() == b"v2-mas-largo-aun"
    monkeypatch.undo()
    assert "terminada" in rec.recover_pending(str(root))
    assert rec.undo_info(str(root)).title == photo2.title


def _photo_with_wal_over_same_base(tmp_path):
    """La foto tiene la misma base que la caché y además su `-wal`."""
    photo_state = _make_wal_state(tmp_path, "foto", ["a", "b"])
    root = tmp_path / "cache"
    root.mkdir()
    _write_state(root, {"": photo_state[""]})
    photo, contents = _photo_fixture(tmp_path, _state_entries(photo_state))
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    return root, photo, contents, diff, photo_state


def test_deshacer_conserva_la_base_que_ya_era_igual(tmp_path):
    root, photo, contents, diff, photo_state = _photo_with_wal_over_same_base(tmp_path)
    assert diff.replace == (_key(DB_REL),)
    rec.restore(str(root), photo, contents, diff)
    assert _current_db_state(root) == photo_state
    # Premiere toca la base después: deshacer trae la de antes, no esta.
    (root / "Media Cache Files" / "proyecto.prmdc2").write_bytes(b"tocada")

    rec.undo(str(root))

    assert _current_db_state(root) == {"": photo_state[""]}


def test_restore_se_detiene_si_aparece_un_wal_durante_la_copia(tmp_path):
    root, photo, contents, diff, photo_state = _photo_with_wal_over_same_base(tmp_path)
    shm = root / "Media Cache Files" / "proyecto.prmdc2-shm"

    with pytest.raises(rec.RestoreError, match="durante la copia"):
        rec.restore(
            str(root), photo, contents, diff, check=lambda: shm.write_bytes(b"nuevo")
        )

    assert _current_db_state(root) == {"": photo_state[""], "-shm": b"nuevo"}
    assert not (root / rec.WORK_DIR).exists()


def _checkpoint_diff(tmp_path):
    """La caché y la foto tienen la misma base en dos estados, sin `-wal`."""
    live_state = _make_checkpoint_state(tmp_path, "vivo", ["a"])
    photo_state = _make_checkpoint_state(tmp_path, "foto", ["b"])
    root = tmp_path / "cache"
    root.mkdir()
    _write_state(root, live_state)
    photo, contents = _photo_fixture(
        tmp_path, _state_entries(photo_state, T0 + 10_000_000_000)
    )
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    return root, photo, contents, diff, live_state


def test_restore_rechaza_un_wal_nacido_tras_comparar(tmp_path):
    root, photo, contents, diff, live_state = _checkpoint_diff(tmp_path)
    _write_rel(root, DB_REL + "-wal", b"trabajo nuevo")

    with pytest.raises(rec.RestoreError, match="desde la comparación"):
        rec.restore(str(root), photo, contents, diff)

    assert _current_db_state(root) == {**live_state, "-wal": b"trabajo nuevo"}


def test_recover_pending_respeta_el_wal_de_una_base_que_no_se_movio(
    tmp_path, monkeypatch
):
    root, photo, contents, diff, live_state = _checkpoint_diff(tmp_path)

    def crash(*_args):
        raise Crash("corte")

    monkeypatch.setattr(rec, "_apply_moves", crash)
    with pytest.raises(Crash):
        rec.restore(str(root), photo, contents, diff)
    _write_rel(root, DB_REL + "-wal", b"trabajo nuevo")

    assert "estado anterior" in rec.recover_pending(str(root))
    assert _current_db_state(root) == {**live_state, "-wal": b"trabajo nuevo"}


def test_disco_desconectado_a_mitad_no_se_da_por_devuelto(tmp_path, monkeypatch):
    root, photo, contents, diff, live_state = _checkpoint_diff(tmp_path)
    away = tmp_path / "desconectada"

    def disconnect(root_path, work, displaced, placed):
        source = Path(rec._rel_path(root_path, displaced[0]))
        target = Path(rec._rel_path(os.path.join(work, "previos"), displaced[0]))
        target.parent.mkdir(parents=True)
        source.rename(target)
        root.rename(away)
        raise rec._MoveFailure(displaced[0], OSError("sin disco"))

    monkeypatch.setattr(rec, "_apply_moves", disconnect)
    with pytest.raises(rec.RestoreError) as caught:
        rec.restore(str(root), photo, contents, diff)
    assert "ha vuelto a su estado anterior" not in str(caught.value)
    assert "vuelve a conectar" in str(caught.value)

    away.rename(root)
    assert "estado anterior" in rec.recover_pending(str(root))
    assert _current_db_state(root) == live_state


def _premiere(tmp_path: Path, root: Path, how: str) -> None:
    """Abre la base de la caché con SQLite, como haría Premiere.

    `leer` solo consulta, `wal` escribe y deja el `-wal`, `volcar` escribe y cierra.
    """
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as folder:
        db_path = Path(folder) / "proyecto.prmdc2"
        before = _current_db_state(root)
        for suffix, data in before.items():
            Path(str(db_path) + suffix).write_bytes(data)

        def state() -> dict[str, bytes]:
            paths = {suffix: Path(str(db_path) + suffix) for suffix in ("", "-wal", "-shm")}
            return {suffix: path.read_bytes() for suffix, path in paths.items() if path.exists()}

        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA synchronous=OFF")
        try:
            if how == "leer":
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            else:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA wal_autocheckpoint=0")
                conn.execute("CREATE TABLE IF NOT EXISTS datos (v TEXT)")
                conn.execute("INSERT INTO datos VALUES ('nuevo')")
                conn.commit()
            after = state()
        finally:
            conn.close()
        if how != "wal":
            after = state()
    base = root.joinpath(*DB_REL.split("\\"))
    base.parent.mkdir(exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        path = base.with_name(base.name + suffix)
        if suffix not in after:
            path.unlink(missing_ok=True)
        elif after[suffix] != before.get(suffix):
            path.write_bytes(after[suffix])


def _db_rows(tmp_path: Path, state: dict[str, bytes]) -> set[str]:
    if not state.get(""):
        return set()
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as folder:
        db_path = Path(folder) / "proyecto.prmdc2"
        for suffix, data in state.items():
            Path(str(db_path) + suffix).write_bytes(data)
        conn = sqlite3.connect(db_path)
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            return {row[0] for row in conn.execute("SELECT v FROM datos")}
        finally:
            conn.close()


def _saved_unit(root: Path) -> set[str]:
    """Sufijos con datos (base y -wal) que siguen guardados en `previos`."""
    base = (root / rec.WORK_DIR / "previos").joinpath(*DB_REL.split("\\"))
    return {
        suffix for suffix in ("", "-wal") if base.with_name(base.name + suffix).exists()
    }


@pytest.mark.parametrize("operation", ["restore", "undo", "undo_volcado"])
@pytest.mark.parametrize("live_kind", ["base", "wal", "nada"])
@pytest.mark.parametrize("photo_kind", ["base", "wal"])
@pytest.mark.parametrize("how", ["leer", "wal", "volcar"])
def test_corte_y_premiere_antes_de_recuperar_no_pierde_filas(
    tmp_path, operation, live_kind, photo_kind, how
):
    makers = {"base": _make_checkpoint_state, "wal": _make_wal_state}
    # Con el esquema ya volcado, perder el -wal quita filas sin dar error.
    live_rows = {"v1", "v2"} if live_kind != "nada" else set()
    live = makers[live_kind](tmp_path, "vivo", sorted(live_rows)) if live_rows else {}
    photo_state = makers[photo_kind](tmp_path, "foto", ["f1", "f2"])
    photo, contents = _photo_fixture(tmp_path, _state_entries(photo_state, T0 + 10**10))
    root = tmp_path / "cache"
    other = {"Media Cache\\otro.mcdb": (b"otro", T0)}
    finished = False
    for crash_at in range(1, 40):
        _reset_root(root, other)
        _write_state(root, live)
        diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
        action = lambda: rec.restore(str(root), photo, contents, diff)
        if operation != "restore":
            action()
            if operation == "undo_volcado":
                _premiere(tmp_path, root, "volcar")
            action = lambda: rec.undo(str(root))
        crashed, _ = _run_patched(crash_at, action)
        if not crashed:
            finished = True
            break
        in_cache = _current_db_state(root)
        settled = rec.has_pending(str(root)) and not _saved_unit(root) and bool(live_rows)
        settled = settled and in_cache.get("") == live[""]
        _premiere(tmp_path, root, how)
        try:
            rec.recover_pending(str(root))
        except rec.RestoreError as exc:
            # Solo vale pararse si la base cambió, y con el -wal a salvo.
            assert "ya no encaja" in str(exc), crash_at
            assert how != "leer" and _saved_unit(root) == {"-wal"}, crash_at
            continue
        rows = _db_rows(tmp_path, _current_db_state(root))
        if rec.undo_info(str(root)) is not None:
            assert {"f1", "f2"} <= rows, crash_at
            rec.undo(str(root))
            rows = _db_rows(tmp_path, _current_db_state(root))
        assert live_rows <= rows, crash_at
        assert not rows & {"f1", "f2"}, crash_at
        if settled and how != "leer":
            assert "nuevo" in rows, crash_at
    assert finished


def test_carpeta_bloqueada_tras_deshacer_respeta_el_wal_nuevo(tmp_path, monkeypatch):
    live = _make_checkpoint_state(tmp_path, "vivo", ["v1"])
    photo_state = _make_wal_state(tmp_path, "foto", ["f1"])
    root = tmp_path / "cache"
    root.mkdir()
    _write_state(root, live)
    photo, contents = _photo_fixture(tmp_path, _state_entries(photo_state, T0 + 10**10))
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    _premiere(tmp_path, root, "volcar")
    with monkeypatch.context() as patch:
        _fail_rename(patch, ".borrar")
        with pytest.raises(rec.RestoreError, match="bloqueada"):
            rec.undo(str(root))
    _premiere(tmp_path, root, "wal")

    rec.recover_pending(str(root))

    assert _db_rows(tmp_path, _current_db_state(root)) == {"v1", "nuevo"}


@pytest.mark.parametrize(
    "field", [{"absent": "x"}, {"absent": ["..\\x"]}, {"bases": {"a": [1]}}, {"bases": []}]
)
def test_diario_con_campos_opcionales_invalidos(tmp_path, field):
    root, photo, contents, diff, _ = _checkpoint_diff(tmp_path)
    rec.restore(str(root), photo, contents, diff)
    journal = root / rec.UNDO_DIR / "operacion.json"
    data = json.loads(journal.read_text(encoding="utf-8"))
    journal.write_text(json.dumps({**data, **field}), encoding="utf-8")
    with pytest.raises(rec.RestoreError, match="no son válidos"):
        rec.undo(str(root))


def test_diario_que_falla_al_completar_sigue_en_moviendo(tmp_path, monkeypatch):
    root, photo, contents, diff, live_state = _checkpoint_diff(tmp_path)
    original = rec._write_journal

    def fail_complete(folder, data):
        if data["state"] == "completa":
            # Premiere quita entretanto el fichero traído de la foto.
            root.joinpath(*DB_REL.split("\\")).unlink()
            raise rec.RestoreError("disco lleno")
        original(folder, data)

    def crash(*_args):
        raise Crash("corte")

    with monkeypatch.context() as patch:
        patch.setattr(rec, "_write_journal", fail_complete)
        patch.setattr(rec, "_return_unit", crash)
        with pytest.raises(Crash):
            rec.restore(str(root), photo, contents, diff)

    assert "estado anterior" in rec.recover_pending(str(root))
    assert _current_db_state(root) == live_state


def test_undo_con_diario_sin_bases_no_junta_un_wal_ajeno(tmp_path):
    live = _make_wal_state(tmp_path, "vivo", ["v1", "v2"])
    photo_state = _make_checkpoint_state(tmp_path, "foto", ["f1"])
    root = tmp_path / "cache"
    root.mkdir()
    _write_state(root, live)
    photo, contents = _photo_fixture(tmp_path, _state_entries(photo_state, T0 + 10**10))
    diff = rec.compare(_disk_live(root), photo.title, contents, rec.MODE_EXACT)
    rec.restore(str(root), photo, contents, diff)
    journal = root / rec.UNDO_DIR / "operacion.json"
    data = json.loads(journal.read_text(encoding="utf-8"))
    del data["bases"]
    journal.write_text(json.dumps(data), encoding="utf-8")
    original = rec._move_over

    def crash_before_wal(source, target):
        if "previos" in source and source.endswith("-wal"):
            raise Crash("corte")
        original(source, target)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(rec, "_move_over", crash_before_wal)
        with pytest.raises(Crash):
            rec.undo(str(root))
    _premiere(tmp_path, root, "volcar")

    with pytest.raises(rec.RestoreError, match="ya no encaja"):
        rec.recover_pending(str(root))
    assert _saved_unit(root) == {"-wal"}
