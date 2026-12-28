"""Pruebas del módulo de purga."""

import json
import os
import re
import threading
from datetime import datetime

import pytest

import expurgo.purga as purga
from expurgo.errores import PurgeBlocked
from expurgo.plan import Plan

from tests.fabrica import make_file, make_junction


def make_plan(delete_files: list[str], delete_mcdb: list[str], fingerprint: str = "huella") -> Plan:
    return Plan(
        delete_files=delete_files,
        delete_mcdb=delete_mcdb,
        keep_bytes=0,
        purge_bytes=0,
        orphan_mcdb=0,
        total_bytes=0,
        rows=[],
        peak_days=[],
        fingerprint=fingerprint,
    )


def test_deletes_files_and_mcdb_with_counts(tmp_path):
    cache = tmp_path / "cache"
    files = [
        make_file(str(cache / "Media Cache Files" / f"f{i}.cfa"), size)
        for i, size in enumerate((10, 20, 30))
    ]
    mcdb = [
        make_file(str(cache / "Media Cache" / f"m{i}.mcdb"), size)
        for i, size in enumerate((40, 50))
    ]
    plan = make_plan(files, mcdb)

    result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

    assert result.deleted_files == 3
    assert result.deleted_mcdb == 2
    assert result.deleted_bytes == 150
    assert result.skipped == []
    assert result.recycled is False
    assert result.elapsed_s >= 0
    assert all(not os.path.exists(path) for path in files + mcdb)


def test_paths_outside_cache_are_skipped(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    inside = make_file(str(cache / "Media Cache Files" / "ok.cfa"), 5)
    outside = make_file(str(tmp_path / "fuera.txt"), 5)
    traversal = make_file(str(tmp_path / "x.txt"), 5)
    traversal_path = os.path.join(str(cache), "..", "x.txt")
    other_drive = "Z:\\otra\\unidad.txt"
    plan = make_plan([inside, str(outside), traversal_path, other_drive], [])

    result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

    assert result.deleted_files == 1
    assert not os.path.exists(inside)
    assert os.path.exists(outside)
    assert os.path.exists(traversal)
    reasons = dict(result.skipped)
    assert reasons[str(outside)] == "fuera de la carpeta de caché"
    assert reasons[traversal_path] == "fuera de la carpeta de caché"
    assert reasons[other_drive] == "fuera de la carpeta de caché"
    assert purga.is_inside(str(inside), str(cache))
    assert purga.is_inside(str(inside), str(cache).upper())
    assert purga.is_inside(str(inside), str(cache) + os.sep)
    assert not purga.is_inside(str(cache), str(cache))
    assert not purga.is_inside(traversal_path, str(cache))
    assert not purga.is_inside(other_drive, str(cache))


def test_recycle_skips_outside_paths_before_calling_recycle(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    inside = make_file(str(cache / "Media Cache Files" / "ok.cfa"), 5)
    outside = make_file(str(tmp_path / "fuera.txt"), 5)
    traversal = os.path.join(str(cache), "..", "fuera.txt")
    other_drive = "Z:\\otra\\unidad.txt"
    called: list[list[str]] = []

    def fake_recycle(paths):
        called.append(list(paths))
        for path in paths:
            os.remove(path)

    monkeypatch.setattr(purga, "_recycle", fake_recycle)
    plan = make_plan([inside, str(outside), traversal, other_drive], [])

    result = purga.execute_plan(plan, str(cache), True, str(tmp_path / "purgas.log"))

    assert called == [[os.path.abspath(inside)]]
    assert result.deleted_files == 1
    assert not os.path.exists(inside)
    assert os.path.exists(outside)
    reasons = dict(result.skipped)
    assert reasons[str(outside)] == "fuera de la carpeta de caché"
    assert reasons[traversal] == "fuera de la carpeta de caché"
    assert reasons[other_drive] == "fuera de la carpeta de caché"


def test_junction_component_is_skipped_and_target_untouched(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    outside = tmp_path / "fuera"
    outside.mkdir()
    victim = make_file(str(outside / "victima.cfa"), 5)
    junction = cache / "Media Cache Files" / "enlace"
    junction.parent.mkdir(parents=True)
    make_junction(junction, outside)
    inside = make_file(str(cache / "Media Cache Files" / "normal.cfa"), 3)
    through_junction = str(junction / "victima.cfa")
    plan = make_plan([through_junction, inside], [])

    try:
        result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

        assert os.path.exists(victim)
        assert not os.path.exists(inside)
        assert result.deleted_files == 1
        assert result.skipped == [(through_junction, "enlace o unión de directorio")]
        assert not purga.is_inside(through_junction, str(cache))
    finally:
        os.rmdir(junction)


def test_empty_dirs_do_not_follow_junctions(tmp_path):
    cache = tmp_path / "cache"
    peak = cache / "Peak Files"
    peak.mkdir(parents=True)
    target = tmp_path / "objetivo"
    target.mkdir()
    target_empty = target / "vacia"
    target_empty.mkdir()
    junction = peak / "enlace"
    make_junction(junction, target)
    normal_empty = peak / "vacia"
    normal_empty.mkdir()
    plan = make_plan([], [])

    try:
        result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

        assert result.removed_dirs == 1
        assert not normal_empty.exists()
        assert os.path.isjunction(str(junction))
        assert os.path.isdir(target)
        assert os.path.isdir(target_empty)
    finally:
        os.rmdir(junction)


def test_permission_error_skips_file_and_continues(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    locked = make_file(str(cache / "Media Cache Files" / "bloqueado.cfa"), 10)
    free = make_file(str(cache / "Media Cache Files" / "libre.cfa"), 20)
    real_remove = os.remove

    def fake_remove(path):
        if os.path.normcase(str(path)) == os.path.normcase(locked):
            raise PermissionError("acceso denegado")
        real_remove(path)

    monkeypatch.setattr(os, "remove", fake_remove)
    plan = make_plan([locked, free], [])

    result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

    assert result.deleted_files == 1
    assert result.deleted_bytes == 20
    assert os.path.exists(locked)
    assert not os.path.exists(free)
    assert len(result.skipped) == 1
    path, reason = result.skipped[0]
    assert path == locked
    assert reason.startswith("en uso o sin permiso: ")


def test_recycle_uses_batches_and_reports_stuck(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    files = [
        make_file(str(cache / "Media Cache Files" / f"r{i}.cfa"), 10)
        for i in range(5)
    ]
    stuck = files[2]
    batches: list[list[str]] = []

    def fake_recycle(paths):
        batches.append(list(paths))
        for path in paths:
            if path != stuck:
                os.remove(path)

    monkeypatch.setattr(purga, "RECYCLE_BATCH", 2)
    monkeypatch.setattr(purga, "_recycle", fake_recycle)
    plan = make_plan(files, [])

    result = purga.execute_plan(plan, str(cache), True, str(tmp_path / "purgas.log"))

    assert all(len(batch) <= 2 for batch in batches)
    assert [path for batch in batches for path in batch] == files
    assert result.deleted_files == 4
    assert result.deleted_bytes == 40
    assert result.recycled is True
    assert result.skipped == [(stuck, "no se pudo mover a la papelera")]
    assert os.path.exists(stuck)


def test_empty_peak_dirs_removed_but_not_peak_or_nonempty(tmp_path):
    cache = tmp_path / "cache"
    peak = cache / "Peak Files"
    empty_a = peak / "2026-12-01"
    empty_b = peak / "2026-12-02"
    nonempty = peak / "2026-12-03"
    empty_a.mkdir(parents=True)
    empty_b.mkdir()
    nonempty.mkdir()
    kept_file = make_file(str(nonempty / "dia.pek"), 7)
    plan = make_plan([], [])

    result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

    assert result.removed_dirs == 2
    assert not empty_a.exists()
    assert not empty_b.exists()
    assert nonempty.exists()
    assert os.path.exists(kept_file)
    assert peak.exists()


def test_history_line_and_read_skips_corrupt(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    cache.mkdir()
    log_path = tmp_path / "datos" / "purgas.log"
    plan_a = make_plan([], [], fingerprint="aaa")
    plan_b = make_plan([], [], fingerprint="bbb")
    recycled: list[list[str]] = []
    monkeypatch.setattr(purga, "_recycle", lambda paths: recycled.append(list(paths)))

    purga.execute_plan(plan_a, str(cache), False, str(log_path))
    purga.execute_plan(plan_b, str(cache), True, str(log_path))
    assert recycled == []
    with open(log_path, "a", encoding="utf-8") as handle:
        handle.write("{linea corrupta\n")

    with open(log_path, encoding="utf-8") as handle:
        first_line = handle.readline()
    record = json.loads(first_line)
    assert set(record) == {
        "fecha", "carpeta", "ficheros", "fichas", "bytes",
        "carpetas", "omitidos", "papelera", "cancelada", "huella",
    }
    assert record["carpeta"] == str(cache)
    assert record["papelera"] is False
    assert record["cancelada"] is False
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", record["fecha"])
    datetime.fromisoformat(record["fecha"])

    history = purga.read_history(str(log_path))
    assert [item["huella"] for item in history] == ["bbb", "aaa"]
    assert history[0]["papelera"] is True
    assert purga.read_history(str(tmp_path / "no-existe.log")) == []


def test_cancel_after_first_batch_returns_partial(tmp_path):
    cache = tmp_path / "cache"
    files = [
        make_file(str(cache / "Media Cache Files" / f"c{i}.cfa"), 1)
        for i in range(201)
    ]
    mcdb = [
        make_file(str(cache / "Media Cache" / f"m{i}.mcdb"), 1)
        for i in range(2)
    ]
    log_path = tmp_path / "purgas.log"
    cancel = threading.Event()

    def progress(done, total):
        if done >= 200:
            cancel.set()

    plan = make_plan(files, mcdb)
    result = purga.execute_plan(
        plan, str(cache), False, str(log_path), progress=progress, cancel=cancel
    )

    assert result.cancelled is True
    assert result.deleted_files == 200
    assert result.deleted_mcdb == 0
    assert os.path.exists(files[200])
    assert all(os.path.exists(path) for path in mcdb)
    assert purga.read_history(str(log_path))[0]["cancelada"] is True


def test_missing_plan_path_is_neither_deleted_nor_skipped(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    missing = str(cache / "Media Cache Files" / "fantasma.cfa")
    plan = make_plan([missing], [str(cache / "Media Cache" / "nada.mcdb")])

    result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

    assert result.deleted_files == 0
    assert result.deleted_mcdb == 0
    assert result.deleted_bytes == 0
    assert result.skipped == []


def test_directory_in_plan_is_skipped_and_root_itself_too(tmp_path):
    cache = tmp_path / "cache"
    folder = cache / "Media Cache Files" / "carpeta"
    folder.mkdir(parents=True)
    plan = make_plan([str(folder), str(cache)], [])

    result = purga.execute_plan(plan, str(cache), False, str(tmp_path / "purgas.log"))

    assert result.deleted_files == 0
    assert folder.exists()
    assert cache.exists()
    reasons = dict(result.skipped)
    assert reasons[str(folder)] == "no es un fichero"
    assert reasons[str(cache)] == "fuera de la carpeta de caché"


def test_missing_cache_root_raises(tmp_path):
    plan = make_plan([], [])
    with pytest.raises(FileNotFoundError, match="La carpeta de caché no existe"):
        purga.execute_plan(plan, str(tmp_path / "no-existe"), False, str(tmp_path / "h.log"))


def _locked_remove(monkeypatch, locked):
    real_remove = os.remove

    def fake_remove(path):
        if purga.norm(str(path)) == purga.norm(locked):
            raise PermissionError("acceso denegado")
        real_remove(path)

    monkeypatch.setattr(os, "remove", fake_remove)


@pytest.mark.parametrize("use_bin", [False, True])
def test_record_of_a_skipped_file_is_kept(tmp_path, monkeypatch, use_bin):
    cache = tmp_path / "cache"
    locked = make_file(str(cache / "Media Cache Files" / "bloqueado.cfa"), 10)
    free = make_file(str(cache / "Media Cache Files" / "libre.cfa"), 20)
    locked_db = make_file(str(cache / "Media Cache" / "bloqueado.mcdb"), 1)
    free_db = make_file(str(cache / "Media Cache" / "libre.mcdb"), 1)

    def fake_recycle(paths):
        for path in paths:
            if path != locked:
                os.remove(path)

    monkeypatch.setattr(purga, "_recycle", fake_recycle)
    monkeypatch.setattr(purga, "recycle_bin_available", lambda root: True)
    _locked_remove(monkeypatch, locked)
    plan = make_plan([locked, free], [locked_db, free_db])
    plan.mcdb_files = {locked_db: (locked,), free_db: (free,)}

    result = purga.execute_plan(plan, str(cache), use_bin, str(tmp_path / "purgas.log"))

    assert os.path.exists(locked_db)
    assert not os.path.exists(free_db)
    assert result.deleted_mcdb == 1
    assert dict(result.skipped)[locked_db] == "alguno de sus ficheros no se pudo borrar"


def test_drive_without_recycle_bin_stops_before_deleting(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    path = make_file(str(cache / "Media Cache Files" / "a.cfa"), 10)
    monkeypatch.setattr(purga, "recycle_bin_available", lambda root: False)

    with pytest.raises(PurgeBlocked, match="papelera"):
        purga.execute_plan(make_plan([path], []), str(cache), True, str(tmp_path / "p.log"))

    assert os.path.exists(path)
    assert not (tmp_path / "p.log").exists()


@pytest.mark.parametrize("answer", [(5, False), (0, True)])
def test_failed_recycle_is_reported_not_counted(tmp_path, monkeypatch, answer):
    cache = tmp_path / "cache"
    path = make_file(str(cache / "Media Cache Files" / "a.cfa"), 10)
    monkeypatch.setattr(purga, "recycle_bin_available", lambda root: True)
    monkeypatch.setattr(purga, "_shell_delete", lambda source: answer)

    result = purga.execute_plan(make_plan([path], []), str(cache), True, str(tmp_path / "p.log"))

    assert result.deleted_files == 0
    assert len(result.skipped) == 1
    assert "SHFileOperationW" in result.skipped[0][1]


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_history_is_written_even_if_progress_fails(tmp_path, error):
    cache = tmp_path / "cache"
    path = make_file(str(cache / "Media Cache Files" / "a.cfa"), 10)
    log_path = str(tmp_path / "purgas.log")

    def progress(done, total):
        raise error("fallo")

    with pytest.raises(error):
        purga.execute_plan(make_plan([path], []), str(cache), False, log_path, progress=progress)

    record = purga.read_history(log_path)[0]
    assert record["ficheros"] == 1
    assert record["cancelada"] is True


def test_history_failure_is_a_warning(tmp_path):
    cache = tmp_path / "cache"
    path = make_file(str(cache / "Media Cache Files" / "a.cfa"), 10)
    log_path = tmp_path / "purgas.log"
    log_path.mkdir()

    result = purga.execute_plan(make_plan([path], []), str(cache), False, str(log_path))

    assert result.deleted_files == 1
    assert "no se pudo escribir el historial" in result.warning


def test_cancel_before_starting_deletes_nothing(tmp_path):
    cache = tmp_path / "cache"
    files = [make_file(str(cache / "Media Cache Files" / f"{i}.cfa"), 1) for i in range(3)]
    cancel = threading.Event()
    cancel.set()

    result = purga.execute_plan(
        make_plan(files, []), str(cache), False, str(tmp_path / "p.log"), cancel=cancel
    )

    assert result.cancelled is True
    assert result.deleted_files == 0
    assert all(os.path.exists(path) for path in files)
