"""Pruebas del módulo servicio_fotos."""

import gzip
import json
import os
import threading
from xml.sax.saxutils import escape

import pytest

from expurgo import bloqueo, cache, config, deteccion, fotos, grupos, recuperacion, servicio
from expurgo.errores import (
    Busy,
    NotAnalyzed,
    PurgeBlocked,
    ServiceError,
    SimulationRequired,
)

from tests.fabrica import make_file, make_mcdb


def as_json(value):
    json.dumps(value, ensure_ascii=False)
    return value


@pytest.fixture
def datos(tmp_path, monkeypatch):
    data_dir = tmp_path / "datos"
    monkeypatch.setenv("EXPURGO_DATOS", str(data_dir))
    monkeypatch.setattr(config, "app_dir", lambda: str(tmp_path / "app"))
    monkeypatch.setattr(deteccion, "find_cache_locations", lambda: [])
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [])
    monkeypatch.setattr(deteccion, "running_adobe_apps", lambda: [])
    return data_dir


def make_cache(tmp_path, name="cache"):
    root = tmp_path / name
    (root / "Media Cache").mkdir(parents=True, exist_ok=True)
    (root / "Media Cache Files").mkdir(parents=True, exist_ok=True)
    (root / "Peak Files").mkdir(parents=True, exist_ok=True)
    return root


def make_prproj(path, media=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(
        f"<ActualMediaFilePath>{escape(str(item))}</ActualMediaFilePath>"
        for item in media
    )
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(f"<PremiereData>\n{body}\n</PremiereData>\n")
    return path


def add_project_cache(tmp_path, cache_root, name, size=100):
    project_path = tmp_path / "proyectos" / f"{name}.prproj"
    media_path = tmp_path / "medios" / f"{name}.mp4"
    make_prproj(project_path, [media_path])
    cache_file = make_file(
        str(cache_root / "Media Cache Files" / f"{name}.cfa"), size
    )
    mcdb = make_mcdb(cache_root, name, str(media_path), [cache_file])
    return project_path, media_path, cache_file, mcdb


def new_service(datos, cache_root=None):
    svc = servicio.Expurgo(data_dir=str(datos))
    if cache_root is not None:
        svc.set_cache_dir(str(cache_root))
    return svc


def prepare_clean_photo(tmp_path, datos, monkeypatch, name="Limpia"):
    cache_root = make_cache(tmp_path)
    project_path, media_path, cache_file, mcdb = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    svc = new_service(datos, cache_root)
    svc.analyze()
    svc.set_keep([{"kind": "project", "key": str(project_path), "keep": True}])
    result = as_json(svc.photos.create(name, True, "nota"))
    return svc, cache_root, project_path, media_path, cache_file, mcdb, result


def undo_shown(svc):
    """Deshace la recuperación que muestra la vista general."""
    shown = svc.photos.overview()["undo"]
    return svc.photos.undo(shown["title"], shown["created"])


def read_log(datos):
    path = datos / "fotos.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def put_pending_journal(cache_root):
    work = cache_root / recuperacion.WORK_DIR
    work.mkdir(exist_ok=True)
    (work / "operacion.json").write_text(
        json.dumps(
            {
                "version": 1,
                "state": "moviendo",
                "title": "foto",
                "mode": recuperacion.MODE_EXACT,
                "created": "2026-01-01T00:00:00",
                "displaced": [],
                "placed": [],
            }
        ),
        encoding="utf-8",
    )
    return work


def test_overview_and_settings_validate_and_persist(tmp_path, datos, monkeypatch):
    svc = new_service(datos)
    overview = as_json(svc.photos.overview())
    assert overview["archive_dir"] == config.default_archive_dir()
    assert overview["archive_is_default"] is True
    assert overview["reference"] == ""
    assert overview["reference_missing"] is False
    assert overview["dirt_limit_gb"] == 5
    assert overview["undo"] is None
    assert overview["undo_error"] == ""
    assert overview["pending"] is False
    assert overview["photos"] == []

    custom = tmp_path / "archivo" / "propio"
    overview = as_json(svc.photos.set_archive_dir(str(custom)))
    assert custom.is_dir()
    assert overview["archive_dir"] == str(custom)
    assert overview["archive_is_default"] is False
    assert config.load_config(str(datos / "config.json")).archive_dir == str(custom)

    overview = as_json(svc.photos.set_archive_dir(""))
    assert overview["archive_dir"] == config.default_archive_dir()
    assert overview["archive_is_default"] is True

    for bad in (-1, "5", True, 1.5):
        with pytest.raises(ServiceError):
            svc.photos.set_dirt_limit(bad)
    overview = as_json(svc.photos.set_dirt_limit(0))
    assert overview["dirt_limit_gb"] == 0
    assert config.load_config(str(datos / "config.json")).dirt_limit_gb == 0


def test_set_archive_dir_inside_cache_raises_service_error(
    tmp_path, datos
):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)
    for bad in (cache_root, cache_root / "Fotos"):
        with pytest.raises(ServiceError, match="dentro de la carpeta de caché"):
            svc.photos.set_archive_dir(str(bad))
    saved = config.load_config(str(datos / "config.json"))
    assert saved.archive_dir == ""


def test_create_full_contains_all_and_clean_empty_raises(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    project_path, _, cache_file, mcdb = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    stray = make_file(
        str(cache_root / "Media Cache Files" / "suelta.cfa"), 30
    )
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    svc = new_service(datos, cache_root)
    svc.analyze()

    with pytest.raises(ServiceError, match="Marca antes"):
        svc.photos.create("Limpia", True, "")

    result = as_json(svc.photos.create("Completa", False, "todo"))
    photo = result["photo"]
    assert result["overview"]["reference"] == ""
    assert len(result["overview"]["photos"]) == 1
    assert photo["kind"] == fotos.KIND_FULL
    assert photo["bytes"] == sum(
        item.size for item in fotos.walk_cache(str(cache_root)).values()
    )
    assert {photo["folder"].lower()} <= {
        item["folder"].lower() for item in result["overview"]["photos"]
    }
    stored = fotos.get_photo(config.default_archive_dir(), photo["title"])
    contents = fotos.load_contents(stored)
    assert set(contents.files) == set(fotos.walk_cache(str(cache_root)))
    assert "media cache files\\alpha.cfa" in contents.files
    assert "media cache\\alpha.mcdb" in contents.files
    assert "media cache files\\suelta.cfa" in contents.files
    log = read_log(datos)
    assert len(log) == 1
    assert log[0]["accion"] == "crear"
    assert log[0]["foto"] == photo["title"]
    assert "fecha" in log[0] and log[0]["bytes"] == photo["bytes"]


def test_clean_photo_becomes_reference_and_detail_groups(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    photo_title = result["photo"]["title"]
    assert result["photo"]["kind"] == fotos.KIND_CLEAN
    assert result["photo"]["is_reference"] is True
    assert result["overview"]["reference"] == photo_title
    assert result["overview"]["photos"][0]["is_reference"] is True
    assert result["photo"]["files"] == 2
    assert result["photo"]["bytes"] == 100 + os.path.getsize(mcdb)

    detail = as_json(svc.photos.detail(photo_title))
    assert detail["photo"]["title"] == photo_title
    groups_out = detail["groups"]
    assert groups_out
    kinds = [item["kind"] for item in groups_out]
    assert kinds == sorted(
        kinds, key=lambda kind: {"project": 0, "media_folder": 1, "special": 2}[kind]
    )
    project_group = next(item for item in groups_out if item["kind"] == "project")
    assert project_group["label"] == "Alpha"
    assert project_group["key"] == str(project_path)
    assert project_group["files"] == 2
    assert project_group["media"] == 1
    assert project_group["bytes"] == 100 + os.path.getsize(mcdb)

    overview = as_json(svc.photos.set_reference(""))
    assert overview["reference"] == ""
    overview = as_json(svc.photos.set_reference(photo_title.lower()))
    assert overview["reference"] == photo_title
    with pytest.raises(ServiceError):
        svc.photos.set_reference("no existe")


def test_update_adds_marked_cache_and_delete_removes_reference(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    extra = make_file(
        str(cache_root / "Media Cache Files" / "nueva.cfa"), 60
    )
    make_mcdb(cache_root, "alpha_nueva", str(media_path), [extra])
    svc.analyze()

    updated = as_json(svc.photos.update(title))
    assert updated["photo"]["title"] == title
    assert updated["photo"]["files"] == 4
    log = read_log(datos)
    assert log[-1]["accion"] == "actualizar"
    assert log[-1]["foto"] == title
    assert log[-1]["bytes"] == updated["photo"]["bytes"]

    overview = as_json(svc.photos.delete(title))
    assert overview["photos"] == []
    assert overview["reference"] == ""
    log = read_log(datos)
    assert log[-1]["accion"] == "borrar"
    assert log[-1]["foto"] == title
    assert not os.path.exists(result["photo"]["folder"])


def test_full_flow_analyze_create_dirty_compare_restore_undo(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    folder = result["photo"]["folder"]
    assert result["overview"]["reference"] == title
    copied = os.path.join(
        folder, "cache", "Media Cache Files", "Alpha.cfa"
    )
    assert os.path.isfile(copied)

    extra = make_file(
        str(cache_root / "Media Cache Files" / "sucio.cfa"), 40
    )
    os.remove(cache_file)
    view = as_json(svc.analyze())
    dirt = view["dirt"]
    assert dirt["reference"] == title
    assert dirt["extra_files"] == 1
    assert dirt["extra_bytes"] == 40
    assert dirt["missing_files"] == 1
    assert dirt["missing_bytes"] == 100
    assert dirt["over_limit"] is False

    compare_progress = []
    diff = as_json(
        svc.photos.compare(
            title,
            recuperacion.MODE_EXACT,
            progress=lambda phase, done, total: compare_progress.append(
                (phase, done, total)
            ),
        )
    )
    assert "comparar" in {phase for phase, _, _ in compare_progress}
    assert diff["mode"] == recuperacion.MODE_EXACT
    assert diff["remove"] == 1
    assert diff["add"] == 1
    assert diff["replace"] == 0
    assert diff["remove_bytes"] == 40
    assert diff["copy_bytes"] == 100
    assert diff["same"] is False
    assert diff["other_root"] is False
    assert sum(row["bytes"] for row in diff["remove_groups"]) == 40
    assert sum(row["bytes"] for row in diff["copy_groups"]) == 100

    restore_progress = []
    restored = as_json(
        svc.photos.restore(
            diff["fingerprint"],
            progress=lambda phase, done, total: restore_progress.append(
                (phase, done, total)
            ),
        )
    )
    assert "recuperar" in {phase for phase, _, _ in restore_progress}
    assert restored["result"]["removed"] == 1
    assert restored["result"]["added"] == 1
    assert restored["overview"]["undo"] is not None
    assert os.path.exists(cache_file)
    assert not os.path.exists(extra)
    stored = fotos.get_photo(config.default_archive_dir(), title)
    contents = fotos.load_contents(stored)
    assert set(fotos.walk_cache(str(cache_root))) == set(contents.files)
    log = read_log(datos)
    assert log[-1]["accion"] == "recuperar"
    assert log[-1]["foto"] == title
    assert log[-1]["modo"] == recuperacion.MODE_EXACT
    assert log[-1]["quitados"] == 1
    assert log[-1]["copiados"] == 1
    assert log[-1]["bytes"] == 100

    undone = as_json(undo_shown(svc))
    assert undone["undo"] is None
    assert not os.path.exists(cache_file)
    assert os.path.exists(extra)
    log = read_log(datos)
    assert log[-1]["accion"] == "deshacer"
    assert log[-1]["foto"] == title
    assert "fecha" in log[-1]


def test_apps_open_blocks_create_update_restore_and_undo_without_changes(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    apps = ["Adobe Premiere Pro.exe", "Adobe Media Encoder.exe"]

    def open_apps():
        monkeypatch.setattr(deteccion, "running_adobe_apps", lambda: list(apps))

    def close_apps():
        monkeypatch.setattr(deteccion, "running_adobe_apps", lambda: [])

    open_apps()
    with pytest.raises(PurgeBlocked, match="antes de crear la foto"):
        svc.photos.create("Otra", False, "")
    assert len(svc.photos.overview()["photos"]) == 1

    with pytest.raises(PurgeBlocked, match="antes de actualizar"):
        svc.photos.update(title)
    assert read_log(datos)[-1]["accion"] == "crear"
    close_apps()

    extra = make_file(
        str(cache_root / "Media Cache Files" / "sucio.cfa"), 40
    )
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    open_apps()
    with pytest.raises(PurgeBlocked, match="antes de recuperar"):
        svc.photos.restore(diff["fingerprint"])
    assert os.path.exists(extra)
    assert svc.photos.overview()["undo"] is None
    close_apps()
    svc.photos.restore(diff["fingerprint"])
    assert not os.path.exists(extra)

    open_apps()
    with pytest.raises(PurgeBlocked, match="antes de deshacer"):
        undo_shown(svc)
    assert not os.path.exists(extra)
    assert svc.photos.overview()["undo"] is not None
    close_apps()
    undo_shown(svc)
    assert os.path.exists(extra)


def test_cache_changed_since_analysis_raises_in_create_update_and_keep(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    project_path, media_path, cache_file, mcdb = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    svc = new_service(datos, cache_root)
    svc.analyze()
    svc.set_keep(
        [{"kind": "project", "key": str(project_path), "keep": True}]
    )
    created = svc.photos.create("Base", False, "")
    title = created["photo"]["title"]
    make_file(str(cache_root / "Media Cache Files" / "nueva.cfa"), 25)
    message = "La caché ha cambiado desde el análisis. Analiza otra vez."

    with pytest.raises(ServiceError) as exc:
        svc.photos.create("Otra", False, "")
    assert str(exc.value) == message
    with pytest.raises(ServiceError) as exc:
        svc.photos.update(title)
    assert str(exc.value) == message
    with pytest.raises(ServiceError) as exc:
        svc.photos.compare(title, recuperacion.MODE_KEEP)
    assert str(exc.value) == message


def test_restore_requires_current_comparison(tmp_path, datos, monkeypatch):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    message = "Compara la foto con la caché antes de recuperarla."
    with pytest.raises(SimulationRequired) as exc:
        svc.photos.restore("sin-comparar")
    assert str(exc.value) == message

    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    with pytest.raises(SimulationRequired) as exc:
        svc.photos.restore("otra-huella")
    assert str(exc.value) == message

    svc.set_keep([])
    with pytest.raises(SimulationRequired) as exc:
        svc.photos.restore(diff["fingerprint"])
    assert str(exc.value) == message


def test_keep_mode_preserves_marked_new_cache_and_removes_dirt(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    new_cfa = make_file(
        str(cache_root / "Media Cache Files" / "Alpha_nueva.cfa"), 60
    )
    new_mcdb = make_mcdb(
        cache_root, "Alpha_nueva", str(media_path), [new_cfa]
    )
    dirt_file = make_file(
        str(cache_root / "Media Cache Files" / "sucio.cfa"), 30
    )
    view = as_json(svc.analyze())
    assert view["dirt"]["extra_bytes"] >= 90

    diff = as_json(svc.photos.compare(title, recuperacion.MODE_KEEP))
    assert diff["remove"] == 1
    assert diff["add"] == 0
    assert diff["replace"] == 0
    assert diff["remove_bytes"] == 30
    assert sum(row["bytes"] for row in diff["remove_groups"]) == 30
    assert sum(row["bytes"] for row in diff["copy_groups"]) == 0

    as_json(svc.photos.restore(diff["fingerprint"]))
    assert not os.path.exists(dirt_file)
    assert os.path.exists(new_cfa)
    assert os.path.exists(new_mcdb)
    assert os.path.exists(cache_file)
    assert os.path.exists(mcdb)


def test_partial_restores_only_selected_group_and_unknown_group_raises(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    alpha_project, _, alpha_file, alpha_mcdb = add_project_cache(
        tmp_path, cache_root, "Alpha", 100
    )
    beta_project, _, beta_file, beta_mcdb = add_project_cache(
        tmp_path, cache_root, "Beta", 200
    )
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(alpha_project), str(beta_project)],
    )
    svc = new_service(datos, cache_root)
    svc.analyze()
    full = as_json(svc.photos.create("Todo", False, ""))
    title = full["photo"]["title"]
    alpha_mcdb_size = os.path.getsize(alpha_mcdb)
    for path in (alpha_file, alpha_mcdb, beta_file, beta_mcdb):
        os.remove(path)

    with pytest.raises(ServiceError):
        svc.photos.compare(
            title,
            recuperacion.MODE_PARTIAL,
            [{"kind": "project", "key": r"C:\no\existe.prproj"}],
        )
    with pytest.raises(ServiceError):
        svc.photos.compare(
            title,
            recuperacion.MODE_PARTIAL,
            [
                {"kind": "project", "key": str(alpha_project)},
                {"kind": "project", "key": r"C:\no\existe.prproj"},
            ],
        )
    with pytest.raises(ServiceError):
        svc.photos.compare(title, recuperacion.MODE_PARTIAL, [])

    diff = as_json(
        svc.photos.compare(
            title,
            recuperacion.MODE_PARTIAL,
            [{"kind": "project", "key": str(alpha_project)}],
        )
    )
    assert diff["mode"] == recuperacion.MODE_PARTIAL
    assert diff["remove"] == 0
    assert diff["add"] == 2
    assert diff["replace"] == 0
    assert diff["remove_bytes"] == 0
    assert diff["copy_bytes"] == 100 + alpha_mcdb_size
    assert sum(row["bytes"] for row in diff["copy_groups"]) == diff["copy_bytes"]
    assert diff["copy_groups"][0]["label"] == "Alpha"

    as_json(svc.photos.restore(diff["fingerprint"]))
    assert os.path.exists(alpha_file)
    assert os.path.exists(alpha_mcdb)
    assert not os.path.exists(beta_file)
    assert not os.path.exists(beta_mcdb)


def test_pending_recovery_analyze_warns_and_purge_blocked_with_apps(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    work = cache_root / recuperacion.WORK_DIR
    work.mkdir()
    svc = new_service(datos, cache_root)

    view = as_json(svc.analyze())
    assert not work.exists()
    assert any("recuperación" in item.lower() for item in view["warnings"])
    assert view["state"]["analyzed"] is True

    work.mkdir()
    monkeypatch.setattr(
        deteccion,
        "running_adobe_apps",
        lambda: ["Adobe Premiere Pro.exe"],
    )
    view = as_json(svc.analyze())
    assert work.exists()
    assert any("recuperación" in item.lower() for item in view["warnings"])
    assert as_json(svc.photos.overview())["pending"] is True
    with pytest.raises(PurgeBlocked):
        svc.purge("x")
    assert work.exists()


def test_discard_undo_removes_restore_point_and_serializes(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    extra = make_file(
        str(cache_root / "Media Cache Files" / "sucio.cfa"), 40
    )
    diff = as_json(svc.photos.compare(title, recuperacion.MODE_EXACT))
    svc.photos.restore(diff["fingerprint"])
    assert svc.photos.overview()["undo"] is not None
    assert not os.path.exists(extra)

    shown = svc.photos.overview()["undo"]
    overview = as_json(svc.photos.discard_undo(shown["title"], shown["created"]))
    assert overview["undo"] is None
    assert not os.path.exists(extra)


def test_missing_media_existing_missing_and_offline_counted_separately(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    media_dir = tmp_path / "medios"
    media_dir.mkdir()
    existing_media = media_dir / "existe.mp4"
    existing_media.write_bytes(b"video")
    missing_one = media_dir / "desaparecido.mp4"
    missing_two = media_dir / "desaparecido2.mp4"
    offline_media = r"Q:\medios\offline.mp4"

    files_dir = cache_root / "Media Cache Files"
    existing_cache = make_file(str(files_dir / "existe.cfa"), 10)
    make_mcdb(cache_root, "existe", str(existing_media), [existing_cache])
    missing_cache = make_file(str(files_dir / "falta.cfa"), 20)
    make_mcdb(cache_root, "falta1", str(missing_one), [missing_cache])
    make_mcdb(cache_root, "falta2", str(missing_two), [missing_cache])
    offline_cache = make_file(str(files_dir / "offline.cfa"), 30)
    make_mcdb(cache_root, "offline", offline_media, [offline_cache])

    svc = new_service(datos, cache_root)
    svc.analyze()
    created = svc.photos.create("Medios", False, "")
    title = created["photo"]["title"]
    stored = fotos.get_photo(config.default_archive_dir(), title)
    contents = fotos.load_contents(stored)

    real_isdir = os.path.isdir

    def fake_isdir(path):
        if str(path).upper().startswith("Q:"):
            return False
        return real_isdir(path)

    monkeypatch.setattr(os.path, "isdir", fake_isdir)
    phases = []
    result = as_json(
        svc.photos.missing_media(
            title,
            progress=lambda phase, done, total: phases.append(
                (phase, done, total)
            ),
        )
    )
    assert "medios" in {phase for phase, _, _ in phases}
    assert result["missing"] == 2
    assert result["offline"] == 1
    assert result["offline_roots"] == ["Q:\\"]
    assert result["unknown"] == 0
    keys = set()
    for original in (str(missing_one), str(missing_two)):
        keys.update(contents.originals[original])
    expected_bytes = sum(contents.files[key].size for key in keys)
    assert result["missing_bytes"] == expected_bytes
    per_media = sum(
        contents.files[key].size
        for original in (str(missing_one), str(missing_two))
        for key in contents.originals[original]
    )
    assert expected_bytes < per_media
    assert result["folders"] == [
        {
            "folder": str(media_dir),
            "count": 2,
            "bytes": expected_bytes,
        }
    ]


def test_missing_media_unknown_on_permission_and_path_without_drive(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    files_dir = cache_root / "Media Cache Files"
    relative_cache = make_file(str(files_dir / "relativa.cfa"), 10)
    make_mcdb(
        cache_root,
        "relativa",
        r"relativa\x.mp4",
        [relative_cache],
    )
    permission_cache = make_file(str(files_dir / "permiso.cfa"), 15)
    permission_media = tmp_path / "sinpermiso" / "x.mp4"
    make_mcdb(
        cache_root, "permiso", str(permission_media), [permission_cache]
    )
    svc = new_service(datos, cache_root)
    svc.analyze()
    created = svc.photos.create("Raras", False, "")
    title = created["photo"]["title"]

    real_scandir = os.scandir

    def fake_scandir(path):
        if "sinpermiso" in str(path).lower():
            raise PermissionError("sin permiso")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", fake_scandir)
    result = as_json(svc.photos.missing_media(title))
    assert result["unknown"] == 2
    assert result["missing"] == 0
    assert result["offline"] == 0
    assert result["folders"] == []


def test_missing_reference_is_reported_in_overview_and_dirt(
    tmp_path, datos, monkeypatch
):
    import shutil

    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    shutil.rmtree(result["photo"]["folder"])
    view = as_json(svc.analyze())
    assert view["dirt"] is not None
    assert view["dirt"]["reference"] == title
    assert "error" in view["dirt"]
    overview = as_json(svc.photos.overview())
    assert overview["reference"] == title
    assert overview["reference_missing"] is True


def test_overview_corrupt_undo_journal_reports_error_and_operations_succeed(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    undo_dir = cache_root / recuperacion.UNDO_DIR
    undo_dir.mkdir(exist_ok=True)
    (undo_dir / "operacion.json").write_text("{corrupto", encoding="utf-8")

    overview = as_json(svc.photos.overview())
    assert overview["undo"] is None
    assert "operacion.json" in overview["undo_error"]
    assert overview["pending"] is False

    created = as_json(svc.photos.create("Otra", False, "x"))
    assert "operacion.json" in created["overview"]["undo_error"]
    new_title = created["photo"]["title"]
    reference = as_json(svc.photos.set_reference(new_title))
    assert "operacion.json" in reference["undo_error"]
    deleted = as_json(svc.photos.delete(new_title))
    assert "operacion.json" in deleted["undo_error"]


def test_overview_pending_error_sets_pending_and_undo_error(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)

    def fail_pending(cache_root):
        raise recuperacion.RestoreError("no se pudo comprobar")

    monkeypatch.setattr(recuperacion, "has_pending", fail_pending)
    overview = as_json(svc.photos.overview())
    assert overview["undo"] is None
    assert overview["pending"] is True
    assert overview["undo_error"] == "no se pudo comprobar"


def test_overview_list_photos_oserror_becomes_service_error_and_analyze_works(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)
    archive = tmp_path / "archivo_fotos"
    svc.photos.set_archive_dir(str(archive))
    real_scandir = os.scandir

    def fail_scandir(path):
        if str(archive).lower() in str(path).lower():
            raise PermissionError("sin acceso")
        return real_scandir(path)

    monkeypatch.setattr(fotos.os, "scandir", fail_scandir)
    with pytest.raises(ServiceError) as exc:
        svc.photos.overview()
    assert str(archive) in str(exc.value)
    assert "sin acceso" in str(exc.value)
    view = as_json(svc.analyze())
    assert view["state"]["analyzed"] is True


def test_purge_clears_comparison(tmp_path, datos, monkeypatch):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    make_file(
        str(cache_root / "Media Cache Files" / "vieja.cfa"),
        40,
        age_days=40,
    )
    svc.analyze()
    simulated = svc.simulate()
    diff = as_json(svc.photos.compare(title, recuperacion.MODE_EXACT))
    as_json(svc.purge(simulated["fingerprint"]))
    with pytest.raises(SimulationRequired):
        svc.photos.restore(diff["fingerprint"])


def test_pending_recovery_after_simulate_clears_state_and_purge_needs_analysis(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    svc.simulate()
    diff = as_json(svc.photos.compare(title, recuperacion.MODE_EXACT))
    work = put_pending_journal(cache_root)

    with pytest.raises(NotAnalyzed) as exc:
        svc.purge("x")
    message = str(exc.value)
    assert "Recuperación interrumpida" in message
    assert message.endswith(" Analiza otra vez.")
    assert not work.exists()
    state = as_json(svc.state())
    assert state["analyzed"] is False
    assert state["simulated"] is False
    with pytest.raises(SimulationRequired):
        svc.photos.restore(diff["fingerprint"])


def test_dirt_over_limit_true_and_false(tmp_path, datos, monkeypatch):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    svc.photos.set_dirt_limit(1)
    live = dict(fotos.walk_cache(str(cache_root)))
    live["media cache files\\enorme.cfa"] = fotos.LiveFile(
        rel="Media Cache Files\\enorme.cfa",
        size=1024 ** 3 + 1,
        mtime_ns=0,
    )
    dirt = as_json(svc.photos.dirt(live))
    assert dirt["extra_bytes"] == 1024 ** 3 + 1
    assert dirt["over_limit"] is True
    svc.photos.set_dirt_limit(2)
    assert as_json(svc.photos.dirt(live))["over_limit"] is False


def test_create_update_delete_and_analyze_clear_comparison(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]

    def fingerprint():
        return svc.photos.compare(
            title, recuperacion.MODE_EXACT
        )["fingerprint"]

    old = fingerprint()
    svc.analyze()
    with pytest.raises(SimulationRequired):
        svc.photos.restore(old)

    old = fingerprint()
    svc.photos.update(title)
    with pytest.raises(SimulationRequired):
        svc.photos.restore(old)

    old = fingerprint()
    svc.photos.create("Otra", False, "")
    with pytest.raises(SimulationRequired):
        svc.photos.restore(old)

    old = fingerprint()
    svc.photos.delete(title)
    with pytest.raises(SimulationRequired):
        svc.photos.restore(old)


def test_pending_with_apps_blocks_create_update_compare_restore_and_undo(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    work = cache_root / recuperacion.WORK_DIR
    work.mkdir()
    monkeypatch.setattr(
        deteccion,
        "running_adobe_apps",
        lambda: ["Adobe Premiere Pro.exe"],
    )
    actions = [
        lambda: svc.photos.create("Otra", False, ""),
        lambda: svc.photos.update(title),
        lambda: svc.photos.compare(title, recuperacion.MODE_EXACT),
        lambda: svc.photos.restore("x"),
        lambda: svc.photos.undo("x", "y"),
    ]
    for action in actions:
        with pytest.raises(PurgeBlocked, match="recuperación"):
            action()
    assert work.exists()


def test_write_operations_take_lock_and_reads_do_not(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    started = threading.Event()
    release = threading.Event()

    def hold():
        with bloqueo.exclusive(
            str(cache_root), config.default_archive_dir()
        ):
            started.set()
            release.wait(5)

    thread = threading.Thread(target=hold)
    thread.start()
    assert started.wait(5)
    staging = os.path.join(result["photo"]["folder"], ".actualizando")
    os.mkdir(staging)
    try:
        as_json(svc.photos.overview())
        as_json(svc.photos.detail(title))
        assert os.path.isdir(staging)
        with pytest.raises(Busy):
            svc.photos.create("Otra", False, "")
        with pytest.raises(Busy):
            svc.photos.delete(title)
        with pytest.raises(Busy):
            svc.photos.settle_pending()
    finally:
        release.set()
        thread.join()


def test_overview_settles_pending_photo_update_and_detail_does_not(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    folder = result["photo"]["folder"]
    staging = os.path.join(folder, ".actualizando")
    make_file(
        os.path.join(staging, "cache", "Media Cache Files", "nuevo.cfa"), 5
    )

    as_json(svc.photos.detail(title))
    assert os.path.isdir(staging)

    as_json(svc.photos.overview())
    assert not os.path.exists(staging)


def test_restore_asks_to_compare_again_if_another_instance_updated_the_photo(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    extra = make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 40)
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    other = new_service(datos, cache_root)
    other.analyze()
    other.photos.update(title)

    with pytest.raises(servicio.SimulationRequired):
        svc.photos.restore(diff["fingerprint"])
    assert os.path.exists(extra)


def test_photo_with_stuck_update_is_neither_compared_nor_restored(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    extra = make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 40)
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    staging = os.path.join(result["photo"]["folder"], ".actualizando")
    os.mkdir(staging)
    for name, text in (("foto.json", "{}"), ("inventario.json", "no es JSON")):
        with open(os.path.join(staging, name), "w", encoding="utf-8") as handle:
            handle.write(text)

    with pytest.raises(ServiceError, match="sin terminar"):
        svc.photos.restore(diff["fingerprint"])
    with pytest.raises(ServiceError, match="sin terminar"):
        svc.photos.compare(title, recuperacion.MODE_EXACT)
    assert os.path.exists(extra)


@pytest.mark.parametrize("change", ["limite", "referencia", "archivo", "crear"])
def test_photo_settings_do_not_hide_what_another_instance_marked(
    tmp_path, datos, monkeypatch, change
):
    cache_root = make_cache(tmp_path)
    alpha = add_project_cache(tmp_path, cache_root, "Alpha")
    beta = add_project_cache(tmp_path, cache_root, "Beta")
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(alpha[0]), str(beta[0])]
    )
    svc = new_service(datos, cache_root)
    svc.analyze()
    svc.set_keep([{"kind": "project", "key": str(alpha[0]), "keep": True}])
    fingerprint = svc.simulate()["fingerprint"]
    other = new_service(datos, cache_root)
    other.analyze()
    other.set_keep([{"kind": "project", "key": str(beta[0]), "keep": True}])

    if change == "limite":
        svc.photos.set_dirt_limit(7)
    elif change == "referencia":
        svc.photos.set_reference("")
    elif change == "archivo":
        svc.photos.set_archive_dir(str(tmp_path / "otro archivo"))
    else:
        created = svc.photos.create("Limpia", True, "")
        groups = svc.photos.detail(created["photo"]["title"])["groups"]
        assert not any("Beta" in group["key"] for group in groups)

    with pytest.raises(servicio.SimulationRequired):
        svc.purge(fingerprint)
    assert os.path.exists(beta[2])
    stored = config.load_config(str(datos / "config.json"))
    assert len(stored.keep_projects) == 2


def test_undo_and_discard_reject_an_undo_that_is_not_the_one_shown(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    extra = make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 40)
    diff = svc.photos.compare(result["photo"]["title"], recuperacion.MODE_EXACT)
    svc.photos.restore(diff["fingerprint"])
    shown = svc.photos.overview()["undo"]

    for action in (svc.photos.undo, svc.photos.discard_undo):
        with pytest.raises(ServiceError, match="ya no es la que se mostraba"):
            action(shown["title"], "2020-01-01T00:00:00+01:00")
    assert not os.path.exists(extra)
    assert svc.photos.overview()["undo"] == shown


def test_unreadable_undo_can_be_discarded(tmp_path, datos, monkeypatch):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    folder = cache_root / recuperacion.UNDO_DIR
    folder.mkdir()
    (folder / "operacion.json").write_text("roto", encoding="utf-8")
    assert svc.photos.overview()["undo_error"]

    svc.photos.discard_undo("", "")
    assert not folder.exists()


def test_delete_with_leftovers_warns_and_clears_the_reference(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    real_remove = fotos._remove_tree

    def fail_on_leftovers(path):
        if ".creando-borrar-" in path and os.path.exists(path):
            raise PermissionError("en uso")
        real_remove(path)

    monkeypatch.setattr(fotos, "_remove_tree", fail_on_leftovers)
    overview = svc.photos.delete(result["photo"]["title"])
    assert "quedan restos" in overview["warning"]
    assert overview["reference"] == ""
    assert overview["photos"] == []


def test_history_failure_returns_warning_without_failing_restore(
    tmp_path, datos, monkeypatch
):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    extra = make_file(
        str(cache_root / "Media Cache Files" / "sucio.cfa"), 40
    )
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    log_path = datos / "fotos.log"
    log_path.unlink()
    log_path.mkdir()

    restored = as_json(svc.photos.restore(diff["fingerprint"]))

    assert restored["result"]["removed"] == 1
    assert not os.path.exists(extra)
    assert "historial" in restored["warning"]


def test_delete_failure_keeps_reference(tmp_path, datos, monkeypatch):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    assert svc.photos.overview()["reference"] == title

    def fail_delete(archive, name):
        raise fotos.PhotoError("No se pudo borrar la foto: en uso.")

    monkeypatch.setattr(fotos, "delete_photo", fail_delete)
    with pytest.raises(ServiceError):
        svc.photos.delete(title)
    overview = svc.photos.overview()
    assert overview["reference"] == title
    assert len(overview["photos"]) == 1


def test_restore_blocks_if_apps_open_during_copy(tmp_path, datos, monkeypatch):
    svc, cache_root, project_path, media_path, cache_file, mcdb, result = (
        prepare_clean_photo(tmp_path, datos, monkeypatch)
    )
    title = result["photo"]["title"]
    extra = make_file(
        str(cache_root / "Media Cache Files" / "sucio.cfa"), 40
    )
    os.remove(cache_file)
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    apps_open = {"value": False}
    monkeypatch.setattr(
        deteccion,
        "running_adobe_apps",
        lambda: ["Adobe Premiere Pro.exe"] if apps_open["value"] else [],
    )

    def on_progress(phase, done, total):
        if phase == "recuperar":
            apps_open["value"] = True

    with pytest.raises(PurgeBlocked, match="antes de recuperar"):
        svc.photos.restore(diff["fingerprint"], progress=on_progress)
    assert not os.path.exists(cache_file)
    assert os.path.exists(extra)
    assert not (cache_root / recuperacion.WORK_DIR).exists()
    assert svc.photos.overview()["undo"] is None


def test_referencia_rechazada_si_otra_ventana_cambio_el_archivo(
    tmp_path, datos, monkeypatch
):
    svc, *_, result = prepare_clean_photo(tmp_path, datos, monkeypatch)
    title = result["photo"]["title"]
    path = str(datos / "config.json")
    other = config.load_config(path)
    other.archive_dir = str(tmp_path / "otro archivo")
    other.reference_photo = ""
    config.save_config(other, path)

    with pytest.raises(ServiceError, match="Otra ventana"):
        svc.photos.set_reference(title)

    saved = config.load_config(path)
    assert (saved.archive_dir, saved.reference_photo) == (other.archive_dir, "")


def test_guardar_no_resuelve_el_nombre_del_fichero_de_configuracion(
    tmp_path, datos, monkeypatch
):
    svc, *_ = prepare_clean_photo(tmp_path, datos, monkeypatch)
    resolved = []
    original = os.path.realpath

    def spy(path, **kwargs):
        resolved.append(str(path))
        return original(path, **kwargs)

    monkeypatch.setattr(os.path, "realpath", spy)
    svc.photos.set_dirt_limit(7)
    assert resolved
    assert not [path for path in resolved if path.endswith("config.json")]
