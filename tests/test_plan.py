"""Pruebas del módulo plan."""

import json
import os
import time
from dataclasses import asdict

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


def _entry(root, name, original, items=(), mcdb_size=10):
    mcdb_path = os.path.join(str(root), "Media Cache", f"{name}.mcdb")
    return McdbEntry(
        mcdb_path=mcdb_path,
        mcdb_size=mcdb_size,
        original_path=original,
        items=tuple(norm(item) for item in items),
    )


def _db(root, name, filename, size):
    path = os.path.join(str(root), "Media Cache Files", filename)
    return ProjectDb(name=name, paths=(path,), size=size)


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
    inv = _inventory(tmp_path, files=[old_file, new_file])

    plan = build_plan(inv, [], _selection(min_age=30, now=now))

    assert plan.delete_files == [old_file.path]
    assert plan.keep_bytes == 40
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
        media_prefix(r"A:\RAW\2024.03.24 - X\Proxies\c.mp4")
        == r"A:\RAW\2024.03.24 - X"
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
