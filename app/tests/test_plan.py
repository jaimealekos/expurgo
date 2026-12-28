"""Pruebas del módulo plan."""

import hashlib
import json
import os
import time
from dataclasses import asdict, replace

import pytest

from expurgo.cache import CacheFile, CacheInventory, McdbEntry, ProjectDb, norm
from expurgo.plan import (
    GROUP_DEPTH,
    SECONDS_PER_DAY,
    ProjectInfo,
    Selection,
    build_plan,
    media_prefix,
    plan_to_dict,
)


def _file(root, relative, size, mtime=0.0):
    return CacheFile(path=os.path.join(str(root), relative), size=size, mtime=mtime)


def _entry(root, name, original, items=(), mcdb_size=10, mcdb_mtime=0.0):
    mcdb_path = os.path.join(str(root), "Media Cache", f"{name}.mcdb")
    return McdbEntry(
        mcdb_path=mcdb_path,
        mcdb_size=mcdb_size,
        original_path=original,
        items=tuple(norm(item) for item in items),
        mcdb_mtime=mcdb_mtime,
    )


def _db(root, name, filename, size, mtime=0.0):
    path = os.path.join(str(root), "Media Cache Files", filename)
    return ProjectDb(name=name, paths=(path,), size=size, mtime=mtime)


def _inventory(root, entries=(), files=(), project_dbs=(), unreadable=()):
    return CacheInventory(
        root=str(root),
        entries=list(entries),
        files={norm(item.path): item for item in files},
        project_dbs=list(project_dbs),
        unreadable_mcdb=list(unreadable),
        elapsed_s=0.1,
    )


def _project(path, media=(), exists=True, error=""):
    return ProjectInfo(
        path=path,
        media=frozenset(norm(item) for item in media),
        exists=exists,
        error=error,
    )


def _selection(keep_projects=(), keep_prefixes=(), min_age=30, now=1_000_000.0):
    return Selection(
        keep_projects=frozenset(norm(item) for item in keep_projects),
        keep_prefixes=tuple(keep_prefixes),
        unreferenced_min_age_days=min_age,
        now=now,
    )


def _rows(plan, kind):
    return [row for row in plan.rows if row.kind == kind]


def test_public_constants():
    assert GROUP_DEPTH == 2
    assert SECONDS_PER_DAY == 86400


def test_orphan_entry_is_purged_even_if_original_belongs_to_kept_project(tmp_path):
    orphan = _entry(tmp_path, "orphan", r"C:\Proj\media.mp4", items=(), mcdb_size=7)
    project = _project(r"C:\Proj\Proj.prproj", media=[r"C:\Proj\media.mp4"])
    inv = _inventory(tmp_path, entries=[orphan])

    plan = build_plan(inv, [project], _selection([r"C:\Proj\Proj.prproj"]))

    assert plan.delete_mcdb == [orphan.mcdb_path]
    assert plan.delete_files == []
    assert plan.orphan_mcdb == 1
    row = _rows(plan, "orphans")[0]
    assert row.bytes == 7
    assert row.media_count == 1
    assert row.status == "always"


def test_entry_follows_project_kept_or_not(tmp_path):
    kept_file = _file(tmp_path, "Media Cache Files/kept.cfa", 100)
    other_file = _file(tmp_path, "Media Cache Files/other.cfa", 200)
    kept_entry = _entry(tmp_path, "kept", r"C:\A\kept.mp4", [kept_file.path], 5)
    other_entry = _entry(tmp_path, "other", r"D:\B\other.mp4", [other_file.path], 6)
    projects = [
        _project(r"C:\A\A.prproj", media=[r"C:\A\kept.mp4"]),
        _project(r"D:\B\B.prproj", media=[r"D:\B\other.mp4"]),
    ]
    inv = _inventory(
        tmp_path,
        entries=[kept_entry, other_entry],
        files=[kept_file, other_file],
    )

    plan = build_plan(inv, projects, _selection([r"C:\A\A.prproj"]))

    assert plan.delete_files == [other_file.path]
    assert plan.delete_mcdb == [other_entry.mcdb_path]
    assert plan.keep_bytes == 105
    assert plan.purge_bytes == 206


def test_prefix_keeps_only_matching_folder(tmp_path):
    raw_file = _file(tmp_path, "Media Cache Files/raw.cfa", 10)
    extra_file = _file(tmp_path, "Media Cache Files/extra.cfa", 20)
    raw_entry = _entry(tmp_path, "raw", r"a:\raw\x\c.mp4", [raw_file.path], 1)
    extra_entry = _entry(tmp_path, "extra", r"A:\RAWextra\c.mp4", [extra_file.path], 2)
    inv = _inventory(
        tmp_path, entries=[raw_entry, extra_entry], files=[raw_file, extra_file]
    )

    plan = build_plan(inv, [], _selection(keep_prefixes=[r"A:\RAW"]))

    assert raw_entry.mcdb_path not in plan.delete_mcdb
    assert raw_file.path not in plan.delete_files
    assert plan.delete_files == [extra_file.path]
    assert plan.delete_mcdb == [extra_entry.mcdb_path]


def test_selected_project_missing_or_error_does_not_conserve(tmp_path):
    missing_file = _file(tmp_path, "Media Cache Files/m.cfa", 50)
    error_file = _file(tmp_path, "Media Cache Files/e.cfa", 60)
    missing_entry = _entry(tmp_path, "m", r"C:\M\m.mp4", [missing_file.path], 3)
    error_entry = _entry(tmp_path, "e", r"C:\E\e.mp4", [error_file.path], 4)
    projects = [
        _project(r"C:\M\M.prproj", media=[r"C:\M\m.mp4"], exists=False),
        _project(
            r"C:\E\E.prproj",
            media=[r"C:\E\e.mp4"],
            exists=True,
            error="No se pudo leer",
        ),
    ]
    inv = _inventory(
        tmp_path, entries=[missing_entry, error_entry], files=[missing_file, error_file]
    )
    selection = _selection([r"C:\M\M.prproj", r"C:\E\E.prproj"])

    plan = build_plan(inv, projects, selection)

    assert plan.delete_files == sorted([missing_file.path, error_file.path])
    assert plan.delete_mcdb == sorted(
        [missing_entry.mcdb_path, error_entry.mcdb_path]
    )
    rows = {row.key: row for row in _rows(plan, "project")}
    assert rows[r"C:\M\M.prproj"].status == "missing"
    assert rows[r"C:\M\M.prproj"].note == "Proyecto no encontrado en disco"
    assert rows[r"C:\M\M.prproj"].keep is True
    assert rows[r"C:\E\E.prproj"].status == "error"
    assert rows[r"C:\E\E.prproj"].note == "No se pudo leer"
    assert len(plan.blockers) == 2
    assert all("quita la marca" in blocker for blocker in plan.blockers)
    assert r"C:\M\M.prproj" in plan.blockers[0]
    assert r"C:\E\E.prproj" in plan.blockers[1]
    assert plan_to_dict(plan)["blockers"] == plan.blockers
    assert build_plan(inv, projects, _selection()).blockers == []


def test_shared_cache_file_keeps_all_entries(tmp_path):
    shared = _file(tmp_path, "Media Cache Files/shared.cfa", 70)
    linked = _file(tmp_path, "Media Cache Files/linked.cfa", 30)
    kept_entry = _entry(tmp_path, "kept", r"C:\K\a.mp4", [shared.path], 1)
    shared_entry = _entry(
        tmp_path, "shared", r"D:\S\b.mp4", [shared.path, linked.path], 2
    )
    chain_entry = _entry(tmp_path, "chain", r"E:\C\c.mp4", [linked.path], 3)
    project = _project(r"C:\K\K.prproj", media=[r"C:\K\a.mp4"])
    inv = _inventory(
        tmp_path,
        entries=[kept_entry, shared_entry, chain_entry],
        files=[shared, linked],
    )

    plan = build_plan(inv, [project], _selection([r"C:\K\K.prproj"]))

    assert plan.delete_files == []
    assert plan.delete_mcdb == []
    assert plan.keep_bytes == plan.total_bytes


def test_unreferenced_cache_purges_old_and_keeps_new(tmp_path):
    now = 2_000_000.0
    old_file = _file(
        tmp_path,
        "Media Cache Files/old.cfa",
        30,
        mtime=now - 31 * SECONDS_PER_DAY,
    )
    new_file = _file(
        tmp_path,
        "Media Cache Files/new.cfa",
        40,
        mtime=now - 1 * SECONDS_PER_DAY,
    )
    live_file = _file(tmp_path, "Media Cache Files/live.cfa", 5)
    entry = _entry(tmp_path, "live", r"A:\RAW\c.mp4", [live_file.path], 1)
    inv = _inventory(tmp_path, [entry], [old_file, new_file, live_file])

    plan = build_plan(
        inv, [], _selection(keep_prefixes=[r"A:\RAW"], min_age=30, now=now)
    )

    assert plan.delete_files == [old_file.path]
    assert plan.keep_bytes == 46
    row = _rows(plan, "unreferenced")[0]
    assert row.bytes == 30
    assert row.media_count == 1
    assert row.status == "purge"
    assert row.note == "1 de menos de 30 días se conservan"


def test_project_db_kept_purged_and_unlisted(tmp_path):
    kept_db = _db(tmp_path, "Kept", "Kept-1111.prmdc2", 11)
    lost_db = _db(tmp_path, "Lost", "Lost-2222.prmdc2", 13)
    unlisted_db = _db(tmp_path, "Other", "Other-3333.prmdc2", 17)
    projects = [_project(r"C:\P\Kept.prproj"), _project(r"D:\P\Lost.prproj")]
    inv = _inventory(tmp_path, project_dbs=[kept_db, lost_db, unlisted_db])

    plan = build_plan(inv, projects, _selection([r"C:\P\Kept.prproj"]))

    assert plan.delete_files == sorted(
        [lost_db.paths[0], unlisted_db.paths[0]]
    )
    rows = {row.key: row for row in _rows(plan, "project")}
    assert rows[r"C:\P\Kept.prproj"].bytes == 11
    assert rows[r"D:\P\Lost.prproj"].bytes == 13
    assert rows[r"D:\P\Lost.prproj"].status == "purge"
    db_row = _rows(plan, "project_dbs")[0]
    assert db_row.bytes == 17
    assert db_row.media_count == 1
    assert db_row.status == "purge"
    assert plan.keep_bytes == 11
    assert plan.purge_bytes == 30


def test_media_prefix_examples():
    assert (
        media_prefix(r"A:\RAW\2024.01.15 - X\Proxies\c.mp4")
        == r"A:\RAW\2024.01.15 - X"
    )
    assert media_prefix(r"C:\x.mp3") == "C:\\"
    assert media_prefix(r"C:\Musica\x.mp3") == r"C:\Musica"
    assert (
        media_prefix(r"\\servidor\archivo\musica\lib\a.mp3")
        == r"\\servidor\archivo\musica\lib"
    )
    assert media_prefix("") == "(sin ruta original)"


def test_media_folder_groups_case_insensitively(tmp_path):
    file_a = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    file_b = _file(tmp_path, "Media Cache Files/b.cfa", 20)
    entry_a = _entry(tmp_path, "a", r"A:\R\d1\a.mp4", [file_a.path], 1)
    entry_b = _entry(tmp_path, "b", r"a:\r\D1\b.mp4", [file_b.path], 2)
    inv = _inventory(
        tmp_path, entries=[entry_b, entry_a], files=[file_a, file_b]
    )

    plan = build_plan(inv, [], _selection())

    rows = _rows(plan, "media_folder")
    assert len(rows) == 1
    row = rows[0]
    assert row.key == r"A:\R\d1"
    assert row.label == r"A:\R\d1"
    assert row.media_count == 2
    assert row.bytes == 30
    assert row.group == "Medios sin proyecto"


def test_media_folder_kept_by_prefix(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", r"C:\Medios\Raw\a.mp4", [cache_file.path], 1)
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [], _selection(keep_prefixes=[r"C:\Medios"]))

    row = _rows(plan, "media_folder")[0]
    assert row.keep is True
    assert row.status == "keep"
    assert plan.delete_files == []
    assert plan.delete_mcdb == []


def test_totals_and_fingerprint_change_with_selection(tmp_path):
    file_a = _file(tmp_path, "Media Cache Files/a.cfa", 100)
    file_b = _file(tmp_path, "Media Cache Files/b.cfa", 200)
    entry_a = _entry(tmp_path, "a", r"C:\A\a.mp4", [file_a.path], 5)
    entry_b = _entry(tmp_path, "b", r"D:\B\b.mp4", [file_b.path], 6)
    projects = [
        _project(r"C:\A\A.prproj", media=[r"C:\A\a.mp4"]),
        _project(r"D:\B\B.prproj", media=[r"D:\B\b.mp4"]),
    ]
    inv = _inventory(
        tmp_path, entries=[entry_a, entry_b], files=[file_a, file_b]
    )
    none = build_plan(inv, projects, _selection())
    none_again = build_plan(inv, projects, _selection())
    keep_a = build_plan(inv, projects, _selection([r"C:\A\A.prproj"]))

    assert none.keep_bytes + none.purge_bytes == none.total_bytes
    assert keep_a.keep_bytes + keep_a.purge_bytes == keep_a.total_bytes
    assert none.total_bytes == 311
    assert none.fingerprint == none_again.fingerprint
    assert none.fingerprint != keep_a.fingerprint


def test_plan_to_dict_is_json_serializable(tmp_path):
    peak = _file(tmp_path, "Peak Files/2026-12-16/p.pek", 12)
    cache = _file(tmp_path, "Media Cache Files/a.cfa", 20)
    entry = _entry(tmp_path, "a", r"C:\A\a.mp4", [cache.path], 3)
    inv = _inventory(tmp_path, entries=[entry], files=[peak, cache])
    project = _project(r"C:\A\A.prproj", media=[r"C:\A\a.mp4"])

    plan = build_plan(inv, [project], _selection([r"C:\A\A.prproj"]))
    data = plan_to_dict(plan)

    json.dumps(data)
    assert data["keep_bytes"] == plan.keep_bytes
    assert data["purge_bytes"] == plan.purge_bytes
    assert data["total_bytes"] == plan.total_bytes
    assert data["orphan_mcdb"] == plan.orphan_mcdb
    assert data["delete_files_count"] == len(plan.delete_files)
    assert data["delete_mcdb_count"] == len(plan.delete_mcdb)
    assert data["fingerprint"] == plan.fingerprint
    assert data["peak_days"] == [["2026-12-16", 12]]
    assert "delete_files" not in data
    assert "delete_mcdb" not in data
    assert data["rows"] == [asdict(row) for row in plan.rows]


def test_peak_days_sums_and_sorts_by_folder(tmp_path):
    f1 = _file(tmp_path, "Peak Files/2026-12-16/a.pek", 100)
    f2 = _file(tmp_path, "Peak Files/2026-12-16/b.pek", 50)
    f3 = _file(tmp_path, "Peak Files/2026-12-15/c.pek", 200)
    other = _file(tmp_path, "Media Cache Files/other.cfa", 999)
    inv = _inventory(tmp_path, files=[f1, f2, f3, other])

    plan = build_plan(inv, [], _selection(now=1_000_000.0))

    assert plan.peak_days == [("2026-12-15", 200), ("2026-12-16", 150)]


def test_project_rows_sorted_by_group_and_label(tmp_path):
    projects = [
        _project(r"C:\Zeta\Beta.prproj"),
        _project(r"C:\Alfa\zeta.prproj"),
        _project(r"C:\Alfa\Alpha.prproj"),
    ]

    plan = build_plan(_inventory(tmp_path), projects, _selection())

    rows = _rows(plan, "project")
    assert [(row.group, row.label) for row in rows] == [
        ("Alfa", "Alpha"),
        ("Alfa", "zeta"),
        ("Zeta", "Beta"),
    ]


def test_project_db_of_missing_conserved_project_is_purged(tmp_path):
    db = _db(tmp_path, "Kept", "Kept-1111.prmdc2", 11)
    project = _project(r"C:\P\Kept.prproj", exists=False)
    inv = _inventory(tmp_path, project_dbs=[db])

    plan = build_plan(inv, [project], _selection([r"C:\P\Kept.prproj"]))

    assert plan.delete_files == [db.paths[0]]
    assert plan.keep_bytes == 0
    assert plan.purge_bytes == 11


def test_empty_original_path_is_never_kept_by_prefix(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", "", [cache_file.path], 2)
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [], _selection(keep_prefixes=[r"A:\RAW"]))

    assert plan.delete_files == [cache_file.path]
    assert plan.delete_mcdb == [entry.mcdb_path]


def test_prefix_with_trailing_separator_works(tmp_path):
    raw_file = _file(tmp_path, "Media Cache Files/raw.cfa", 10)
    extra_file = _file(tmp_path, "Media Cache Files/extra.cfa", 20)
    raw_entry = _entry(tmp_path, "raw", r"a:\raw\x\c.mp4", [raw_file.path], 1)
    extra_entry = _entry(tmp_path, "extra", r"A:\RAWextra\c.mp4", [extra_file.path], 2)
    inv = _inventory(
        tmp_path, entries=[raw_entry, extra_entry], files=[raw_file, extra_file]
    )

    plan = build_plan(inv, [], _selection(keep_prefixes=["A:\\RAW\\"]))

    assert raw_entry.mcdb_path not in plan.delete_mcdb
    assert raw_file.path not in plan.delete_files
    assert plan.delete_files == [extra_file.path]
    assert plan.delete_mcdb == [extra_entry.mcdb_path]


def test_peak_file_at_peak_root_is_not_counted(tmp_path):
    nested = _file(tmp_path, "Peak Files/2026-12-16/a.pek", 100)
    direct = _file(tmp_path, "Peak Files/direct.pek", 500)
    inv = _inventory(tmp_path, files=[nested, direct])

    plan = build_plan(inv, [], _selection(now=1_000_000.0))

    assert plan.peak_days == [("2026-12-16", 100)]


def test_project_row_counts_unique_media_and_sizes(tmp_path):
    shared = _file(tmp_path, "Media Cache Files/shared.cfa", 5)
    first = _file(tmp_path, "Media Cache Files/first.cfa", 10)
    second = _file(tmp_path, "Media Cache Files/second.cfa", 20)
    entry_first = _entry(
        tmp_path, "first", r"C:\Media\M1.MP4", [first.path, shared.path], 1
    )
    entry_second = _entry(
        tmp_path, "second", r"C:\Media\M2.MP4", [second.path, shared.path], 1
    )
    db = _db(tmp_path, "Proj", "Proj-1111.prmdc2", 7)
    project = _project(
        r"C:\Proj\Proj.prproj", media=[r"C:\Media\M1.MP4", r"C:\Media\M2.MP4"]
    )
    inv = _inventory(
        tmp_path,
        entries=[entry_first, entry_second],
        files=[first, shared, second],
        project_dbs=[db],
    )

    plan = build_plan(inv, [project], _selection([r"C:\Proj\Proj.prproj"]))

    row = _rows(plan, "project")[0]
    assert row.media_count == 2
    assert row.bytes == 10 + 20 + 5 + 7
    assert row.keep is True
    assert row.status == "keep"


def test_build_plan_with_many_entries_and_projects_is_fast(tmp_path):
    root = str(tmp_path)
    entries = []
    files = []
    for index in range(30_000):
        cache_path = os.path.join(root, "Media Cache Files", f"f{index}.cfa")
        cache_file = CacheFile(path=cache_path, size=1, mtime=0.0)
        files.append(cache_file)
        entries.append(
            McdbEntry(
                mcdb_path=os.path.join(root, "Media Cache", f"e{index}.mcdb"),
                mcdb_size=1,
                original_path=f"C:\\Media\\m{index}.mp4",
                items=(norm(cache_path),),
            )
        )
    media_routes = [norm(f"C:\\Media\\m{index}.mp4") for index in range(30_000)]
    projects = [
        ProjectInfo(
            path=f"C:\\Projects\\P{project}.prproj",
            media=frozenset(
                media_routes[(project * 100 + offset) % 30_000]
                for offset in range(100)
            ),
            exists=True,
        )
        for project in range(400)
    ]
    inv = _inventory(tmp_path, entries=entries, files=files)

    started = time.perf_counter()
    plan = build_plan(inv, projects, _selection())
    elapsed = time.perf_counter() - started

    assert elapsed < 3.0, f"build_plan tardó {elapsed:.2f} s"
    assert len(_rows(plan, "project")) == 400


def test_updated_en_los_cinco_tipos_de_fila(tmp_path):
    now = 1_000_000_000.0

    media_file = _file(tmp_path, "Media Cache Files/a.cfa", 100, mtime=1000.0)
    media_entry = _entry(
        tmp_path, "a", "C:/P/a.mp4", [media_file.path], mcdb_mtime=50.0
    )
    db_newer = _db(tmp_path, "P", "P-1111.prmdc2", 10, mtime=5000.0)
    project = _project("C:/P/P.prproj", media=["C:/P/a.mp4"])
    empty_project = _project("C:/Q/Q.prproj")

    folder_file = _file(tmp_path, "Media Cache Files/b.cfa", 200, mtime=2000.0)
    folder_entry = _entry(
        tmp_path, "b", "D:/RAW/b.mp4", [folder_file.path], mcdb_mtime=10.0
    )
    orphan = _entry(
        tmp_path, "huerfana", "E:/H/h.mp4", items=(), mcdb_size=30, mcdb_mtime=4000.0
    )

    old_unref = _file(
        tmp_path,
        "Media Cache Files/old.cfa",
        40,
        mtime=now - 40 * SECONDS_PER_DAY,
    )
    new_unref = _file(
        tmp_path,
        "Media Cache Files/new.cfa",
        50,
        mtime=now - 1 * SECONDS_PER_DAY,
    )
    unlisted_db = _db(tmp_path, "Otro", "Otro-2222.prmdc2", 20, mtime=3000.0)

    inv = _inventory(
        tmp_path,
        entries=[media_entry, folder_entry, orphan],
        files=[media_file, folder_file, old_unref, new_unref],
        project_dbs=[db_newer, unlisted_db],
    )
    plan = build_plan(
        inv,
        [project, empty_project],
        _selection(["C:/P/P.prproj"], min_age=30, now=now),
    )

    projects = {row.key: row for row in _rows(plan, "project")}
    assert projects["C:/P/P.prproj"].updated == 5000.0
    assert projects["C:/P/P.prproj"].bytes == 110
    assert projects["C:/Q/Q.prproj"].updated == 0.0
    assert projects["C:/Q/Q.prproj"].bytes == 0

    assert _rows(plan, "media_folder")[0].updated == 2000.0
    assert _rows(plan, "orphans")[0].updated == 4000.0
    assert _rows(plan, "unreferenced")[0].updated == now - 40 * SECONDS_PER_DAY
    assert _rows(plan, "project_dbs")[0].updated == 3000.0


def test_updated_de_proyecto_con_base_mas_antigua_que_sus_medios(tmp_path):
    older = _file(tmp_path, "Media Cache Files/a.cfa", 1, mtime=1000.0)
    newer = _file(tmp_path, "Media Cache Files/b.cfa", 1, mtime=7000.0)
    entry = _entry(tmp_path, "a", "C:/P/a.mp4", [newer.path, older.path])
    inv = _inventory(
        tmp_path,
        entries=[entry],
        files=[older, newer],
        project_dbs=[_db(tmp_path, "P", "P-1111.prmdc2", 1, mtime=5000.0)],
    )
    plan = build_plan(inv, [_project("C:/P/P.prproj", media=["C:/P/a.mp4"])], _selection())
    assert _rows(plan, "project")[0].updated == 7000.0


def test_shared_row_shares_all_cache_with_kept_project(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 100)
    entry = _entry(tmp_path, "a", r"C:\Medios\a.mp4", [cache_file.path], 5)
    kept = _project(r"C:\Alfa\Uno.prproj", media=[r"C:\Medios\a.mp4"])
    other = _project(r"C:\Beta\Dos.prproj", media=[r"C:\Medios\a.mp4"])
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [kept, other], _selection([r"C:\Alfa\Uno.prproj"]))

    rows = {row.key: row for row in _rows(plan, "project")}
    kept_row = rows[r"C:\Alfa\Uno.prproj"]
    other_row = rows[r"C:\Beta\Dos.prproj"]
    assert other_row.status == "shared"
    assert other_row.freed_bytes == 0
    assert other_row.map_keep_bytes == 0
    assert other_row.map_purge_bytes == 0
    assert other_row.note == "La usan también: Uno (Alfa)"
    assert kept_row.status == "keep"
    assert kept_row.map_keep_bytes == kept_row.bytes == 100
    assert kept_row.map_purge_bytes == 0


def test_two_purged_projects_share_cache_without_double_map(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 100)
    entry = _entry(tmp_path, "a", r"C:\Medios\a.mp4", [cache_file.path], 5)
    first = _project(r"C:\Alfa\Uno.prproj", media=[r"C:\Medios\a.mp4"])
    second = _project(r"C:\Beta\Dos.prproj", media=[r"C:\Medios\a.mp4"])
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [first, second], _selection())

    rows = {row.key: row for row in _rows(plan, "project")}
    first_row = rows[r"C:\Alfa\Uno.prproj"]
    second_row = rows[r"C:\Beta\Dos.prproj"]
    assert first_row.status == "purge"
    assert second_row.status == "purge"
    assert first_row.freed_bytes == first_row.bytes == 100
    assert second_row.freed_bytes == second_row.bytes == 100
    assert first_row.map_purge_bytes == 100
    assert first_row.map_keep_bytes == 0
    assert second_row.map_purge_bytes == 0
    assert second_row.map_keep_bytes == 0


def test_partial_overlap_purges_only_own_cache_with_note(tmp_path):
    shared_file = _file(tmp_path, "Media Cache Files/shared.cfa", 100)
    own_file = _file(tmp_path, "Media Cache Files/own.cfa", 50)
    shared_entry = _entry(
        tmp_path, "shared", r"C:\Medios\a.mp4", [shared_file.path], 1
    )
    own_entry = _entry(tmp_path, "own", r"C:\Otro\b.mp4", [own_file.path], 2)
    kept = _project(r"C:\Alfa\Uno.prproj", media=[r"C:\Medios\a.mp4"])
    other = _project(
        r"C:\Beta\Dos.prproj", media=[r"C:\Medios\a.mp4", r"C:\Otro\b.mp4"]
    )
    inv = _inventory(
        tmp_path, entries=[shared_entry, own_entry], files=[shared_file, own_file]
    )

    plan = build_plan(inv, [kept, other], _selection([r"C:\Alfa\Uno.prproj"]))

    rows = {row.key: row for row in _rows(plan, "project")}
    other_row = rows[r"C:\Beta\Dos.prproj"]
    assert other_row.status == "purge"
    assert other_row.bytes == 150
    assert other_row.freed_bytes == 50
    assert 0 < other_row.freed_bytes < other_row.bytes
    assert other_row.map_keep_bytes == 0
    assert other_row.map_purge_bytes == 50
    assert other_row.note == "La usan también: Uno (Alfa)"


def test_media_folder_retained_only_by_kept_prefix_is_shared(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 12)
    entry = _entry(tmp_path, "a", r"A:\RAW\2024\sub\a.mp4", [cache_file.path], 1)
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [], _selection(keep_prefixes=[r"A:\RAW\2024\sub"]))

    row = _rows(plan, "media_folder")[0]
    assert row.keep is False
    assert row.status == "shared"
    assert row.freed_bytes == 0
    assert row.map_keep_bytes == 12
    assert row.map_purge_bytes == 0
    assert row.note == "La retiene otra caché conservada (carpeta de medios o ficha enlazada)"


def test_map_purge_sums_purge_bytes_without_duplicates(tmp_path):
    now = 2_000_000.0
    shared_file = _file(tmp_path, "Media Cache Files/shared.cfa", 100)
    own_file = _file(tmp_path, "Media Cache Files/own.cfa", 50)
    old_unref = _file(
        tmp_path,
        "Media Cache Files/old.cfa",
        30,
        mtime=now - 40 * SECONDS_PER_DAY,
    )
    entry_a = _entry(tmp_path, "a", r"C:\Proj\A\a.mp4", [shared_file.path], 3)
    entry_b = _entry(tmp_path, "b", r"C:\Proj\B\b.mp4", [shared_file.path], 4)
    entry_c = _entry(tmp_path, "c", r"C:\Proj\C\c.mp4", [own_file.path], 5)
    orphan = _entry(tmp_path, "orphan", r"C:\H\h.mp4", items=(), mcdb_size=7)
    db_a = _db(tmp_path, "A", "A-1111.prmdc2", 13)
    db_unlisted = _db(tmp_path, "Zeta", "Zeta-2222.prmdc2", 11)
    projects = [
        _project(r"C:\Proj\A\A.prproj", media=[r"C:\Proj\A\a.mp4"]),
        _project(r"C:\Proj\B\B.prproj", media=[r"C:\Proj\B\b.mp4"]),
        _project(r"C:\Proj\C\C.prproj", media=[r"C:\Proj\C\c.mp4"]),
    ]
    inv = _inventory(
        tmp_path,
        entries=[entry_a, entry_b, entry_c, orphan],
        files=[shared_file, own_file, old_unref],
        project_dbs=[db_a, db_unlisted],
    )

    plan = build_plan(inv, projects, _selection(min_age=30, now=now))

    deleted_non_orphan_mcdb = sum(
        entry.mcdb_size
        for entry in (entry_a, entry_b, entry_c)
        if entry.mcdb_path in plan.delete_mcdb
    )
    assert deleted_non_orphan_mcdb == 12
    assert sum(row.map_purge_bytes for row in plan.rows) == 211
    assert sum(row.map_keep_bytes for row in plan.rows) == 0
    assert (
        sum(row.map_purge_bytes for row in plan.rows)
        == plan.purge_bytes - deleted_non_orphan_mcdb
    )
    rows = {row.key: row for row in plan.rows if row.kind == "project"}
    assert rows[r"C:\Proj\A\A.prproj"].map_purge_bytes == 113
    assert rows[r"C:\Proj\B\B.prproj"].map_purge_bytes == 0
    assert rows[r"C:\Proj\A\A.prproj"].freed_bytes == 113
    assert rows[r"C:\Proj\B\B.prproj"].freed_bytes == 100


def test_missing_and_error_stay_so_and_note_lists_at_most_three(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 100)
    entry = _entry(tmp_path, "a", r"C:\Shared\a.mp4", [cache_file.path], 1)
    media = [r"C:\Shared\a.mp4"]
    keep_projects = [
        _project(rf"C:\K{index}\{label}.prproj", media=media)
        for index, label in enumerate(
            ["Uno", "Dos", "Tres", "Cuatro", "Cinco"], start=1
        )
    ]
    missing = _project(r"C:\M\Missing.prproj", media=media, exists=False)
    error = _project(
        r"C:\X\Error.prproj",
        media=media,
        exists=True,
        error="No se pudo leer",
    )
    purge = _project(r"C:\Z\Purge.prproj", media=media)
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(
        inv,
        keep_projects + [missing, error, purge],
        _selection([project.path for project in keep_projects]),
    )

    rows = {row.key: row for row in _rows(plan, "project")}
    assert rows[r"C:\M\Missing.prproj"].status == "missing"
    assert (
        rows[r"C:\M\Missing.prproj"].note
        == "Proyecto no encontrado en disco"
    )
    assert rows[r"C:\X\Error.prproj"].status == "error"
    assert rows[r"C:\X\Error.prproj"].note == "No se pudo leer"
    purge_row = rows[r"C:\Z\Purge.prproj"]
    assert purge_row.status == "shared"
    assert (
        purge_row.note
        == "La usan también: Uno (K1), Dos (K2), Tres (K3) y 2 más"
    )


def test_shared_fields_do_not_change_lists_totals_or_fingerprint(tmp_path):
    shared_file = _file(tmp_path, "Media Cache Files/shared.cfa", 100)
    other_file = _file(tmp_path, "Media Cache Files/other.cfa", 200)
    shared_entry = _entry(
        tmp_path, "shared", r"C:\A\a.mp4", [shared_file.path], mcdb_size=5
    )
    other_entry = _entry(
        tmp_path, "other", r"D:\B\b.mp4", [other_file.path], mcdb_size=6
    )
    kept = _project(r"C:\A\A.prproj", media=[r"C:\A\a.mp4"])
    purge = _project(
        r"D:\B\B.prproj", media=[r"C:\A\a.mp4", r"D:\B\b.mp4"]
    )
    inv = _inventory(
        tmp_path,
        entries=[shared_entry, other_entry],
        files=[shared_file, other_file],
    )

    plan = build_plan(inv, [kept, purge], _selection([r"C:\A\A.prproj"]))

    assert plan.delete_files == [other_file.path]
    assert plan.delete_mcdb == [other_entry.mcdb_path]
    assert plan.total_bytes == 311
    assert plan.purge_bytes == 206
    assert plan.keep_bytes == 105
    source = "\n".join(
        [other_file.path, "--", other_entry.mcdb_path]
    )
    assert plan.fingerprint == hashlib.sha256(source.encode("utf-8")).hexdigest()


def test_kept_row_takes_map_bytes_even_if_listed_after(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 100)
    entry = _entry(tmp_path, "a", r"C:\Medios\a.mp4", [cache_file.path], 5)
    first = _project(r"C:\Alfa\Uno.prproj", media=[r"C:\Medios\a.mp4"])
    kept = _project(r"C:\Beta\Dos.prproj", media=[r"C:\Medios\a.mp4"])
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [first, kept], _selection([kept.path]))

    first_row, kept_row = _rows(plan, "project")
    assert (first_row.status, first_row.map_keep_bytes) == ("shared", 0)
    assert (kept_row.status, kept_row.map_keep_bytes) == ("keep", 100)


@pytest.mark.parametrize("original", ["", "clip.mp4"])
def test_marked_row_without_path_or_drive_is_conserved(tmp_path, original):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", original, [cache_file.path], 2)
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])
    key = _rows(build_plan(inv, [], _selection()), "media_folder")[0].key

    plan = build_plan(inv, [], _selection(keep_prefixes=[key]))

    assert _rows(plan, "media_folder")[0].keep is True
    assert plan.delete_files == []
    assert plan.delete_mcdb == []


def test_prefix_deeper_than_the_row_still_conserves(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", r"A:\RAW\2024\sub\a.mp4", [cache_file.path], 2)
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [], _selection(keep_prefixes=[r"A:\RAW\2024\sub"]))

    assert plan.delete_files == []
    assert plan.delete_mcdb == []


@pytest.mark.parametrize("unreadable", [(), (r"C:\c\Media Cache\rota.mcdb",)])
def test_unreferenced_cache_is_kept_when_records_are_not_reliable(tmp_path, unreadable):
    old_file = _file(tmp_path, "Media Cache Files/old.cfa", 30)
    entries, files = [], [old_file]
    if unreadable:
        live = _file(tmp_path, "Media Cache Files/live.cfa", 5)
        entries, files = [_entry(tmp_path, "l", r"A:\R\c.mp4", [live.path])], [old_file, live]
    inv = _inventory(tmp_path, entries, files, unreadable=unreadable)

    plan = build_plan(inv, [], _selection(now=100 * SECONDS_PER_DAY))

    assert old_file.path not in plan.delete_files
    row = _rows(plan, "unreferenced")[0]
    assert row.bytes == 0
    assert row.note.startswith("No se purga la caché sin ficha")
    assert plan.blockers == []

    marked = build_plan(inv, [], _selection(keep_prefixes=[r"A:\Otra"]))
    assert len(marked.blockers) == len(unreadable)
    assert all(path in marked.blockers[0] for path in unreadable)


@pytest.mark.parametrize("flag", ["missing_folder", "external_file"])
def test_record_whose_files_may_be_elsewhere_is_never_deleted(tmp_path, flag):
    entry = replace(_entry(tmp_path, "a", r"A:\R\a.mp4", [r"X:\a.cfa"]), **{flag: True})
    orphan = _entry(tmp_path, "b", r"A:\R\b.mp4", [r"X:\b.cfa"])
    inv = _inventory(tmp_path, entries=[entry, orphan])

    plan = build_plan(inv, [], _selection())

    assert plan.delete_mcdb == [orphan.mcdb_path]
    assert plan.orphan_mcdb == 1


def test_kept_project_not_listed_blocks_the_purge(tmp_path):
    plan = build_plan(_inventory(tmp_path), [], _selection([r"C:\P\x.prproj"]))

    assert len(plan.blockers) == 1
    assert norm(r"C:\P\x.prproj") in plan.blockers[0]


def test_mcdb_files_relates_each_record_with_its_live_files(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", r"A:\R\a.mp4", [cache_file.path, r"X:\no.cfa"])
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])

    plan = build_plan(inv, [], _selection())

    assert plan.mcdb_files == {entry.mcdb_path: (cache_file.path,)}
