"""Pruebas del módulo grupos."""

import os
import time

from expurgo.cache import CacheFile, CacheInventory, McdbEntry, ProjectDb, norm
from expurgo.fotos import Group, LiveFile
from expurgo.grupos import (
    GROUP_ORPHANS,
    GROUP_PROJECT_DBS,
    GROUP_UNREFERENCED,
    describe,
    kept_keys,
    subset,
)
from expurgo.plan import ProjectInfo, Selection, media_prefix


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


def _inventory(root, entries=(), files=(), project_dbs=()):
    return CacheInventory(
        root=str(root),
        entries=list(entries),
        files={norm(item.path): item for item in files},
        project_dbs=list(project_dbs),
        unreadable_mcdb=[],
        elapsed_s=0.1,
    )


def _project(path, media=(), exists=True, error=""):
    return ProjectInfo(
        path=path,
        media=frozenset(norm(item) for item in media),
        exists=exists,
        error=error,
    )


def _key(root, path):
    return norm(os.path.relpath(path, str(root)))


def _live(root, paths):
    result = {}
    for path in paths:
        result[_key(root, path)] = LiveFile(
            rel=os.path.relpath(path, str(root)), size=1, mtime_ns=0
        )
    return result


def _groups_of(contents, key):
    return {contents.groups[index] for index in contents.membership[key]}


def test_media_used_by_two_projects_and_folder_without_project(tmp_path):
    shared = _file(tmp_path, "Media Cache Files/shared.cfa", 10)
    clip = _file(tmp_path, "Media Cache Files/clip.cfa", 20)
    shared_entry = _entry(tmp_path, "shared", r"C:\Media\shared.mp4", [shared.path])
    clip_entry = _entry(tmp_path, "clip", r"D:\RAW\2024\clip.mp4", [clip.path])
    projects = [
        _project(r"C:\A\Uno.prproj", media=[r"C:\Media\shared.mp4"]),
        _project(r"C:\B\Dos.prproj", media=[r"C:\Media\shared.mp4"]),
    ]
    inv = _inventory(
        tmp_path, entries=[shared_entry, clip_entry], files=[shared, clip]
    )
    live = _live(
        tmp_path,
        [shared_entry.mcdb_path, shared.path, clip_entry.mcdb_path, clip.path],
    )

    contents = describe(live, inv, projects)

    uno = Group("project", r"C:\A\Uno.prproj", "Uno")
    dos = Group("project", r"C:\B\Dos.prproj", "Dos")
    prefix = media_prefix(r"D:\RAW\2024\clip.mp4")
    folder = Group("media_folder", prefix, prefix)
    assert _groups_of(contents, _key(tmp_path, shared.path)) == {uno, dos}
    assert _groups_of(contents, _key(tmp_path, shared_entry.mcdb_path)) == {uno, dos}
    assert _groups_of(contents, _key(tmp_path, clip.path)) == {folder}


def test_shared_file_accumulates_groups_from_two_entries(tmp_path):
    shared = _file(tmp_path, "Media Cache Files/shared.cfa", 10)
    project_entry = _entry(tmp_path, "p", r"C:\Proj\a.mp4", [shared.path])
    folder_entry = _entry(tmp_path, "f", r"D:\RAW\b.mp4", [shared.path])
    project = _project(r"C:\Proj\Proj.prproj", media=[r"C:\Proj\a.mp4"])
    inv = _inventory(
        tmp_path, entries=[project_entry, folder_entry], files=[shared]
    )
    live = _live(
        tmp_path,
        [
            project_entry.mcdb_path,
            folder_entry.mcdb_path,
            shared.path,
        ],
    )

    contents = describe(live, inv, [project])

    project_group = Group("project", r"C:\Proj\Proj.prproj", "Proj")
    prefix = media_prefix(r"D:\RAW\b.mp4")
    folder_group = Group("media_folder", prefix, prefix)
    key = _key(tmp_path, shared.path)
    assert _groups_of(contents, key) == {project_group, folder_group}
    assert list(contents.membership[key]) == sorted(set(contents.membership[key]))
    assert _groups_of(contents, _key(tmp_path, project_entry.mcdb_path)) == {
        project_group
    }
    assert _groups_of(contents, _key(tmp_path, folder_entry.mcdb_path)) == {
        folder_group
    }


def test_media_folders_differing_only_in_case_merge_with_first_mcdb_spelling(tmp_path):
    file_late = _file(tmp_path, "Media Cache Files/late.cfa", 1)
    file_early = _file(tmp_path, "Media Cache Files/early.cfa", 1)
    late = _entry(tmp_path, "z_late", r"d:\RAW\b.mp4", [file_late.path])
    early = _entry(tmp_path, "a_early", r"D:\Raw\a.mp4", [file_early.path])
    inv = _inventory(
        tmp_path, entries=[late, early], files=[file_late, file_early]
    )
    live = _live(
        tmp_path,
        [late.mcdb_path, file_late.path, early.mcdb_path, file_early.path],
    )

    contents = describe(live, inv, [])

    assert contents.groups == [Group("media_folder", r"D:\Raw", r"D:\Raw")]
    assert _groups_of(contents, _key(tmp_path, file_late.path)) == set(
        contents.groups
    )
    assert _groups_of(contents, _key(tmp_path, file_early.path)) == set(
        contents.groups
    )


def test_project_db_matches_project_name_case_insensitively(tmp_path):
    db = _db(tmp_path, "MYPROJ", "MYPROJ-1111.prmdc2", 5)
    project = _project(r"C:\P\MyProj.prproj")
    inv = _inventory(tmp_path, project_dbs=[db])
    live = _live(tmp_path, [db.paths[0]])

    contents = describe(live, inv, [project])

    expected = Group("project", r"C:\P\MyProj.prproj", "MyProj")
    assert _groups_of(contents, _key(tmp_path, db.paths[0])) == {expected}
    assert contents.groups == [expected]


def test_orphan_unreferenced_and_project_dbs_get_special_groups(tmp_path):
    orphan = _entry(tmp_path, "orphan", r"C:\Media\old.mp4", [])
    unreferenced = _file(tmp_path, "Media Cache Files/lonely.cfa", 30)
    listed_db = _db(tmp_path, "Proj", "Proj-1111.prmdc2", 5)
    unlisted_db = _db(tmp_path, "Other", "Other-2222.prmdc2", 6)
    project = _project(r"C:\P\Proj.prproj")
    inv = _inventory(
        tmp_path,
        entries=[orphan],
        files=[unreferenced],
        project_dbs=[listed_db, unlisted_db],
    )
    live = _live(
        tmp_path,
        [
            orphan.mcdb_path,
            unreferenced.path,
            listed_db.paths[0],
            unlisted_db.paths[0],
        ],
    )

    contents = describe(live, inv, [project])

    assert _groups_of(contents, _key(tmp_path, orphan.mcdb_path)) == {GROUP_ORPHANS}
    assert _groups_of(contents, _key(tmp_path, unreferenced.path)) == {
        GROUP_UNREFERENCED
    }
    assert _groups_of(contents, _key(tmp_path, listed_db.paths[0])) == {
        Group("project", r"C:\P\Proj.prproj", "Proj")
    }
    assert _groups_of(contents, _key(tmp_path, unlisted_db.paths[0])) == {
        GROUP_PROJECT_DBS
    }


def test_every_live_key_has_group_and_indices_are_valid(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", r"C:\Proj\a.mp4", [cache_file.path])
    orphan = _entry(tmp_path, "orphan", r"C:\Media\old.mp4", [])
    folder_entry = _entry(tmp_path, "f", r"D:\RAW\b.mp4", [])
    unreferenced = _file(tmp_path, "Media Cache Files/lonely.cfa", 5)
    db = _db(tmp_path, "Other", "Other-2222.prmdc2", 7)
    project = _project(r"C:\Proj\Proj.prproj", media=[r"C:\Proj\a.mp4"])
    inv = _inventory(
        tmp_path,
        entries=[entry, orphan, folder_entry],
        files=[cache_file, unreferenced],
        project_dbs=[db],
    )
    live = _live(
        tmp_path,
        [
            entry.mcdb_path,
            cache_file.path,
            orphan.mcdb_path,
            unreferenced.path,
            db.paths[0],
        ],
    )

    contents = describe(live, inv, [project])

    assert contents.files == live
    assert set(contents.membership) == set(live)
    for indices in contents.membership.values():
        assert indices
        assert all(0 <= index < len(contents.groups) for index in indices)
        assert list(indices) == sorted(set(indices))
    used = {index for indices in contents.membership.values() for index in indices}
    assert used == set(range(len(contents.groups)))
    assert contents.groups == [
        Group("project", r"C:\Proj\Proj.prproj", "Proj"),
        GROUP_ORPHANS,
        GROUP_UNREFERENCED,
        GROUP_PROJECT_DBS,
    ]


def test_originals_include_ficha_and_live_files_but_not_orphans(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", r"C:\Media\Original.MP4", [cache_file.path])
    no_original = _entry(tmp_path, "b", "", [cache_file.path])
    orphan = _entry(tmp_path, "orphan", r"D:\Media\old.mp4", [])
    inv = _inventory(
        tmp_path,
        entries=[entry, no_original, orphan],
        files=[cache_file],
    )
    live = _live(
        tmp_path,
        [entry.mcdb_path, cache_file.path, no_original.mcdb_path, orphan.mcdb_path],
    )

    contents = describe(live, inv, [])

    expected = tuple(
        sorted(
            [
                _key(tmp_path, entry.mcdb_path),
                _key(tmp_path, cache_file.path),
            ]
        )
    )
    assert contents.originals == {r"C:\Media\Original.MP4": expected}


def test_groups_order_projects_folders_then_specials(tmp_path):
    file_a = _file(tmp_path, "Media Cache Files/a.cfa", 1)
    file_b = _file(tmp_path, "Media Cache Files/b.cfa", 1)
    file_c = _file(tmp_path, "Media Cache Files/c.cfa", 1)
    file_d = _file(tmp_path, "Media Cache Files/d.cfa", 1)
    entry_z = _entry(tmp_path, "z", r"C:\Z\z.mp4", [file_a.path])
    entry_a = _entry(tmp_path, "a", r"C:\A\a.mp4", [file_b.path])
    folder_zeta = _entry(tmp_path, "fz", r"D:\Zeta\z.mp4", [file_c.path])
    folder_alfa = _entry(tmp_path, "fa", r"A:\Alfa\a.mp4", [file_d.path])
    projects = [
        _project(r"C:\Z\Zeta.prproj", media=[r"C:\Z\z.mp4"]),
        _project(r"C:\A\alfa.prproj", media=[r"C:\A\a.mp4"]),
    ]
    orphan = _entry(tmp_path, "orphan", r"C:\O\o.mp4", [])
    inv = _inventory(
        tmp_path,
        entries=[entry_z, entry_a, folder_zeta, folder_alfa, orphan],
        files=[file_a, file_b, file_c, file_d],
    )
    live = _live(
        tmp_path,
        [
            entry_z.mcdb_path,
            file_a.path,
            entry_a.mcdb_path,
            file_b.path,
            folder_zeta.mcdb_path,
            file_c.path,
            folder_alfa.mcdb_path,
            file_d.path,
            orphan.mcdb_path,
        ],
    )

    contents = describe(live, inv, projects)

    assert [group.label for group in contents.groups] == [
        "alfa",
        "Zeta",
        r"A:\Alfa",
        r"D:\Zeta",
        GROUP_ORPHANS.label,
    ]
    assert [group.kind for group in contents.groups] == [
        "project",
        "project",
        "media_folder",
        "media_folder",
        "special",
    ]


def test_describe_with_40000_entries_is_fast(tmp_path):
    root = str(tmp_path)
    entries = []
    files = []
    live = {}
    for index in range(40_000):
        cache_path = os.path.join(root, "Media Cache Files", f"f{index}.cfa")
        cache_file = CacheFile(path=cache_path, size=1, mtime=0.0)
        files.append(cache_file)
        mcdb_path = os.path.join(root, "Media Cache", f"e{index}.mcdb")
        entries.append(
            McdbEntry(
                mcdb_path=mcdb_path,
                mcdb_size=1,
                original_path=f"C:\\Media\\m{index}.mp4",
                items=(norm(cache_path),),
            )
        )
        live[norm(os.path.relpath(cache_path, root))] = LiveFile(
            rel=f"Media Cache Files/f{index}.cfa", size=1, mtime_ns=0
        )
        live[norm(os.path.relpath(mcdb_path, root))] = LiveFile(
            rel=f"Media Cache/e{index}.mcdb", size=1, mtime_ns=0
        )
    inv = _inventory(root, entries=entries, files=files)

    started = time.perf_counter()
    contents = describe(live, inv, [])
    elapsed = time.perf_counter() - started

    assert elapsed < 5.0, f"describe tardó {elapsed:.2f} s"
    assert len(contents.files) == 80_000
    assert contents.membership


def _selection(keep_projects=(), keep_prefixes=(), min_age=30, now=1_000_000.0):
    return Selection(
        keep_projects=frozenset(norm(item) for item in keep_projects),
        keep_prefixes=tuple(keep_prefixes),
        unreferenced_min_age_days=min_age,
        now=now,
    )


def test_kept_keys_keeps_marked_project_cache_fichas_and_db(tmp_path):
    now = 2_000_000.0
    kept_file = _file(tmp_path, "Media Cache Files/kept.cfa", 10)
    other_file = _file(tmp_path, "Media Cache Files/other.cfa", 20)
    recent_file = _file(tmp_path, "Media Cache Files/recent.cfa", 30, mtime=now)
    kept_entry = _entry(tmp_path, "kept", r"C:\P\a.mp4", [kept_file.path])
    other_entry = _entry(tmp_path, "other", r"D:\Q\b.mp4", [other_file.path])
    orphan = _entry(tmp_path, "orphan", r"C:\P\o.mp4", [])
    kept_db = _db(tmp_path, "Kept", "Kept-1111.prmdc2", 11)
    unlisted_db = _db(tmp_path, "Extra", "Extra-2222.prmdc2", 12)
    projects = [
        _project(r"C:\P\Kept.prproj", media=[r"C:\P\a.mp4"]),
        _project(r"D:\Q\Other.prproj", media=[r"D:\Q\b.mp4"]),
    ]
    inv = _inventory(
        tmp_path,
        entries=[kept_entry, other_entry, orphan],
        files=[kept_file, other_file, recent_file],
        project_dbs=[kept_db, unlisted_db],
    )

    result = kept_keys(inv, projects, _selection([r"C:\P\Kept.prproj"], now=now))

    assert result == frozenset(
        {
            _key(tmp_path, kept_entry.mcdb_path),
            _key(tmp_path, kept_file.path),
            _key(tmp_path, kept_db.paths[0]),
        }
    )
    assert _key(tmp_path, recent_file.path) not in result
    assert _key(tmp_path, orphan.mcdb_path) not in result


def test_kept_keys_empty_without_selection(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", r"C:\P\a.mp4", [cache_file.path])
    project = _project(r"C:\P\P.prproj", media=[r"C:\P\a.mp4"])
    db = _db(tmp_path, "P", "P-1111.prmdc2", 5)
    inv = _inventory(
        tmp_path, entries=[entry], files=[cache_file], project_dbs=[db]
    )

    assert kept_keys(inv, [project], _selection()) == frozenset()


def test_kept_keys_with_marked_prefix_excludes_project_db(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/raw.cfa", 10)
    entry = _entry(tmp_path, "raw", r"A:\RAW\2024\clip.mp4", [cache_file.path])
    project = _project(r"A:\RAW\2024\clip.prproj")
    db = _db(tmp_path, "clip", "clip-1111.prmdc2", 5)
    inv = _inventory(
        tmp_path, entries=[entry], files=[cache_file], project_dbs=[db]
    )

    result = kept_keys(inv, [project], _selection(keep_prefixes=[r"A:\RAW"]))

    assert result == frozenset(
        {_key(tmp_path, entry.mcdb_path), _key(tmp_path, cache_file.path)}
    )


def test_subset_renumbers_and_drops_empty_groups_and_originals(tmp_path):
    file_a = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    file_b = _file(tmp_path, "Media Cache Files/b.cfa", 20)
    entry_a = _entry(tmp_path, "a", r"C:\A\a.mp4", [file_a.path])
    entry_b = _entry(tmp_path, "b", r"C:\B\b.mp4", [file_b.path])
    orphan = _entry(tmp_path, "orphan", r"C:\A\o.mp4", [])
    projects = [
        _project(r"C:\A\Uno.prproj", media=[r"C:\A\a.mp4"]),
        _project(r"C:\B\Dos.prproj", media=[r"C:\B\b.mp4"]),
    ]
    inv = _inventory(
        tmp_path, entries=[entry_a, entry_b, orphan], files=[file_a, file_b]
    )
    live = _live(
        tmp_path,
        [
            entry_a.mcdb_path,
            file_a.path,
            entry_b.mcdb_path,
            file_b.path,
            orphan.mcdb_path,
        ],
    )
    contents = describe(live, inv, projects)
    kept = frozenset(
        {_key(tmp_path, entry_b.mcdb_path), _key(tmp_path, file_b.path)}
    )

    reduced = subset(contents, kept)

    assert set(reduced.files) == kept
    assert reduced.groups == [Group("project", r"C:\B\Dos.prproj", "Dos")]
    assert reduced.membership == {key: (0,) for key in kept}
    assert reduced.originals == {r"C:\B\b.mp4": tuple(sorted(kept))}


def test_subset_reduces_originals_and_empty_result(tmp_path):
    cache_file = _file(tmp_path, "Media Cache Files/a.cfa", 10)
    entry = _entry(tmp_path, "a", r"C:\Media\a.mp4", [cache_file.path])
    inv = _inventory(tmp_path, entries=[entry], files=[cache_file])
    live = _live(tmp_path, [entry.mcdb_path, cache_file.path])
    contents = describe(live, inv, [])
    file_key = _key(tmp_path, cache_file.path)

    reduced = subset(contents, frozenset({file_key}))

    assert reduced.originals == {r"C:\Media\a.mp4": (file_key,)}
    assert reduced.files == {file_key: live[file_key]}
    assert reduced.groups == contents.groups
    assert reduced.membership == {file_key: contents.membership[file_key]}

    empty = subset(contents, frozenset({"no-existe"}))

    assert empty.files == {}
    assert empty.groups == []
    assert empty.membership == {}
    assert empty.originals == {}
