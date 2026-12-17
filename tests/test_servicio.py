"""Pruebas del módulo servicio."""

import gzip
import json
import os
import threading
from xml.sax.saxutils import escape

import pytest

from expurgo import cache, config, deteccion, servicio

from tests.fabrica import make_file, make_mcdb

GUID = "12345678-1234-1234-1234-123456789abc"


@pytest.fixture
def datos(tmp_path, monkeypatch):
    data_dir = tmp_path / "datos"
    monkeypatch.setenv("EXPURGO_DATOS", str(data_dir))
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
        handle.write(body)
    return path


def new_service(datos, cache_root=None):
    svc = servicio.Expurgo(data_dir=str(datos))
    if cache_root is not None:
        svc.set_cache_dir(str(cache_root))
    return svc


def add_project_cache(tmp_path, cache_root, name):
    project_path = tmp_path / "proyectos" / f"{name}.prproj"
    media_path = tmp_path / "medios" / f"{name}.mp4"
    make_prproj(project_path, [media_path])
    cache_file = make_file(
        str(cache_root / "Media Cache Files" / f"{name}.cfa"), 100
    )
    mcdb = make_mcdb(cache_root, name, str(media_path), [cache_file])
    return project_path, cache_file, mcdb


def row_of(plan_dict, kind, key=None):
    for row in plan_dict["rows"]:
        if row["kind"] == kind and (key is None or row["key"] == key):
            return row
    raise AssertionError(f"No hay fila {kind!r} ({key!r})")


def test_init_takes_first_detected_location_and_saves(tmp_path, datos, monkeypatch):
    cache_root = make_cache(tmp_path)
    monkeypatch.setattr(
        deteccion,
        "find_cache_locations",
        lambda: [
            deteccion.CacheLocation(
                str(cache_root), "registro · Premiere Pro 24.0"
            )
        ],
    )

    svc = servicio.Expurgo()

    state = svc.state()
    assert state["cache_dir"] == str(cache_root)
    assert state["cache_source"] == "registro · Premiere Pro 24.0"
    assert state["data_dir"] == str(datos)
    saved = config.load_config(str(datos / "config.json"))
    assert saved.cache_dir == str(cache_root)


def test_analyze_returns_rows_and_coherent_totals(tmp_path, datos, monkeypatch):
    cache_root = make_cache(tmp_path)
    project_path = tmp_path / "proyectos" / "Alpha.prproj"
    media_path = tmp_path / "medios" / "alpha.mp4"
    make_prproj(project_path, [media_path])
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])

    alpha_file = make_file(
        str(cache_root / "Media Cache Files" / "alpha.cfa"), 100
    )
    make_mcdb(cache_root, "alpha", str(media_path), [alpha_file])

    folder_file = make_file(
        str(cache_root / "Media Cache Files" / "folder.cfa"), 50
    )
    make_mcdb(
        cache_root,
        "folder",
        str(tmp_path / "carpeta" / "sub" / "video.mp4"),
        [folder_file],
    )

    make_mcdb(
        cache_root,
        "huerfana",
        str(tmp_path / "medios" / "fantasma.mp4"),
        [str(cache_root / "Media Cache Files" / "no-existe.cfa")],
    )
    make_file(
        str(cache_root / "Media Cache Files" / "suelta.cfa"),
        70,
        age_days=40,
    )
    make_file(
        str(cache_root / "Media Cache Files" / f"Gamma{GUID}.prmdc2"), 30
    )
    make_file(str(cache_root / "Peak Files" / "2026-12-01" / "p.pek"), 25)

    svc = new_service(datos, cache_root)
    view = svc.analyze()

    assert set(view) == {"inventory", "plan", "warnings", "apps", "state"}
    inventory = view["inventory"]
    assert inventory["mcdb"] == 3
    assert inventory["unreadable"] == 0
    assert inventory["files"] == 4
    assert inventory["project_dbs"] == 1
    assert inventory["elapsed_s"] >= 0

    plan_dict = view["plan"]
    kinds = {row["kind"] for row in plan_dict["rows"]}
    assert {"project", "media_folder", "orphans", "unreferenced",
            "project_dbs"} <= kinds
    project_row = row_of(plan_dict, "project", str(project_path))
    assert project_row["status"] == "purge"
    assert project_row["media_count"] == 1
    assert plan_dict["keep_bytes"] + plan_dict["purge_bytes"] == (
        plan_dict["total_bytes"]
    )
    assert view["warnings"] == []
    assert view["apps"] == []
    assert view["state"]["analyzed"] is True


def test_set_keep_project_persists_and_conserves_cache(tmp_path, datos, monkeypatch):
    cache_root = make_cache(tmp_path)
    project_path, alpha_file, alpha_mcdb = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    svc = new_service(datos, cache_root)
    svc.analyze()

    view = svc.set_keep(
        [{"kind": "project", "key": str(project_path), "keep": True}]
    )

    row = row_of(view["plan"], "project", str(project_path))
    assert row["keep"] is True
    assert row["status"] == "keep"
    simulated = svc.simulate()
    assert cache.norm(alpha_file) not in {
        cache.norm(path) for path in simulated["sample"]
    }
    assert config.load_config(str(datos / "config.json")).keep_projects == [
        str(project_path)
    ]

    fresh = servicio.Expurgo(data_dir=str(datos))
    fresh_view = fresh.analyze()
    assert row_of(fresh_view["plan"], "project", str(project_path))["keep"] is True
    fresh_sim = fresh.simulate()
    assert cache.norm(alpha_file) not in {
        cache.norm(path) for path in fresh_sim["sample"]
    }


def test_purge_requires_matching_simulation(tmp_path, datos, monkeypatch):
    cache_root = make_cache(tmp_path)
    project_path, alpha_file, _ = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    svc = new_service(datos, cache_root)
    svc.analyze()

    with pytest.raises(servicio.SimulationRequired):
        svc.purge("cualquiera")

    simulated = svc.simulate()
    fingerprint = simulated["fingerprint"]
    assert simulated["simulated"] is True
    assert "sample" in simulated

    svc.set_keep(
        [{"kind": "project", "key": str(project_path), "keep": True}]
    )
    with pytest.raises(servicio.SimulationRequired):
        svc.purge(fingerprint)

    svc.simulate()
    with pytest.raises(servicio.SimulationRequired):
        svc.purge("0" * 64)
    assert os.path.exists(alpha_file)


def test_purge_blocked_when_adobe_app_is_running(tmp_path, datos, monkeypatch):
    cache_root = make_cache(tmp_path)
    project_path, alpha_file, _ = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    svc = new_service(datos, cache_root)
    svc.analyze()
    fingerprint = svc.simulate()["fingerprint"]
    monkeypatch.setattr(
        deteccion, "running_adobe_apps", lambda: ["Adobe Premiere Pro.exe"]
    )

    with pytest.raises(servicio.PurgeBlocked) as excinfo:
        svc.purge(fingerprint)

    assert str(excinfo.value) == (
        "Cierra Adobe Premiere Pro.exe antes de purgar: usan la caché."
    )
    assert os.path.exists(alpha_file)
    assert svc.state()["analyzed"] is True


def test_full_flow_keeps_selected_project_and_records_history(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    alpha_project, alpha_file, alpha_mcdb = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    beta_project, beta_file, beta_mcdb = add_project_cache(
        tmp_path, cache_root, "Beta"
    )
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(alpha_project), str(beta_project)],
    )
    svc = new_service(datos, cache_root)
    svc.analyze()
    svc.set_keep(
        [{"kind": "project", "key": str(alpha_project), "keep": True}]
    )
    simulated = svc.simulate()
    assert cache.norm(beta_file) in {
        cache.norm(path) for path in simulated["sample"]
    }
    assert cache.norm(alpha_file) not in {
        cache.norm(path) for path in simulated["sample"]
    }

    result = svc.purge(simulated["fingerprint"])

    assert result["deleted_files"] == 1
    assert result["deleted_mcdb"] == 1
    assert result["skipped"] == []
    assert os.path.exists(alpha_file)
    assert os.path.exists(alpha_mcdb)
    assert not os.path.exists(beta_file)
    assert not os.path.exists(beta_mcdb)

    history = svc.history()
    assert len(history) == 1
    assert history[0]["huella"] == simulated["fingerprint"]
    with open(datos / "purgas.log", encoding="utf-8") as handle:
        assert len(handle.readlines()) == 1
    state = svc.state()
    assert state["analyzed"] is False
    assert state["simulated"] is False
    assert state["last_purge"] == history[0]


def test_set_cache_dir_validates_saves_and_clears_analysis(tmp_path, datos):
    cache_a = make_cache(tmp_path, "cache_a")
    cache_b = make_cache(tmp_path, "cache_b")
    invalid = tmp_path / "invalida"
    invalid.mkdir()
    svc = new_service(datos, cache_a)
    svc.analyze()

    with pytest.raises(servicio.ServiceError, match="No parece una carpeta de caché"):
        svc.set_cache_dir(str(invalid))
    state = svc.state()
    assert state["cache_dir"] == str(cache_a)
    assert state["analyzed"] is True

    state = svc.set_cache_dir(str(cache_b))

    assert state["cache_dir"] == str(cache_b)
    assert state["analyzed"] is False
    assert state["simulated"] is False
    assert servicio.Expurgo(data_dir=str(datos)).state()["cache_dir"] == str(
        cache_b
    )


def test_missing_kept_project_is_marked_and_does_not_conserve_cache(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    project_path, alpha_file, _ = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    svc = new_service(datos, cache_root)
    svc.analyze()
    svc.set_keep(
        [{"kind": "project", "key": str(project_path), "keep": True}]
    )
    os.remove(project_path)

    view = svc.refresh_projects()

    row = row_of(view["plan"], "project", str(project_path))
    assert row["status"] == "missing"
    assert row["keep"] is True
    simulated = svc.simulate()
    assert cache.norm(alpha_file) in {
        cache.norm(path) for path in simulated["sample"]
    }


def test_add_project_folder_and_refresh_lists_projects_without_autosave(
    tmp_path, datos
):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)
    svc.analyze()
    folder = tmp_path / "proyectos"
    clip = make_prproj(folder / "clip.prproj", [])
    autosave = make_prproj(
        folder / "Adobe Premiere Pro Auto-Save" / "auto.prproj", []
    )

    svc.add_project_folder(str(folder))
    view = svc.refresh_projects()

    keys = {
        cache.norm(row["key"])
        for row in view["plan"]["rows"]
        if row["kind"] == "project"
    }
    assert cache.norm(clip) in keys
    assert cache.norm(autosave) not in keys


def test_set_options_validates_min_age_and_persists(tmp_path, datos):
    svc = servicio.Expurgo(data_dir=str(datos))

    with pytest.raises(servicio.ServiceError):
        svc.set_options(unreferenced_min_age_days=-1)
    with pytest.raises(servicio.ServiceError):
        svc.set_options(unreferenced_min_age_days=True)
    assert svc.state()["options"]["unreferenced_min_age_days"] == 30

    state = svc.set_options(
        use_recycle_bin=True, unreferenced_min_age_days=5
    )

    assert state["options"] == {
        "use_recycle_bin": True,
        "unreferenced_min_age_days": 5,
    }
    saved = json.loads((datos / "config.json").read_text(encoding="utf-8"))
    assert saved["use_recycle_bin"] is True
    assert saved["unreferenced_min_age_days"] == 5


def test_locations_includes_detected_and_manual_source(tmp_path, datos, monkeypatch):
    cache_a = make_cache(tmp_path, "cache_a")
    cache_b = make_cache(tmp_path, "cache_b")
    monkeypatch.setattr(
        deteccion,
        "find_cache_locations",
        lambda: [deteccion.CacheLocation(str(cache_a), "registro · 24.0")],
    )
    svc = servicio.Expurgo(data_dir=str(datos))
    assert svc.state()["cache_source"] == "registro · 24.0"
    assert svc.locations() == [
        {"path": str(cache_a), "source": "registro · 24.0"}
    ]

    state = svc.set_cache_dir(str(cache_b))

    assert state["cache_source"] == "elegida a mano"
    assert svc.locations() == [
        {"path": str(cache_a), "source": "registro · 24.0"},
        {"path": str(cache_b), "source": "elegida a mano"},
    ]


def test_operations_without_analysis_and_without_cache_dir(datos):
    svc = servicio.Expurgo(data_dir=str(datos))

    with pytest.raises(servicio.ServiceError, match="Elige la carpeta de caché"):
        svc.analyze()
    with pytest.raises(servicio.NotAnalyzed, match="Analiza la caché primero"):
        svc.refresh_projects()
    with pytest.raises(servicio.NotAnalyzed, match="Analiza la caché primero"):
        svc.set_keep([])
    with pytest.raises(servicio.NotAnalyzed, match="Analiza la caché primero"):
        svc.simulate()
    with pytest.raises(servicio.NotAnalyzed, match="Analiza la caché primero"):
        svc.purge("x")


def test_adobe_apps_wraps_runtime_error(tmp_path, datos, monkeypatch):
    def fail():
        raise RuntimeError("fallo tasklist")

    monkeypatch.setattr(deteccion, "running_adobe_apps", fail)
    svc = servicio.Expurgo(data_dir=str(datos))

    with pytest.raises(servicio.ServiceError, match="fallo tasklist"):
        svc.adobe_apps()


def test_add_and_remove_project_config_and_validation(tmp_path, datos):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)
    svc.analyze()
    project_path = tmp_path / "suelto" / "extra.prproj"
    make_prproj(project_path, [])
    other_file = tmp_path / "suelto" / "notas.txt"
    other_file.parent.mkdir(parents=True, exist_ok=True)
    other_file.write_text("x", encoding="utf-8")

    with pytest.raises(servicio.ServiceError):
        svc.add_project(str(tmp_path / "no-existe.prproj"))
    with pytest.raises(servicio.ServiceError):
        svc.add_project(str(other_file))
    with pytest.raises(servicio.ServiceError):
        svc.add_project_folder(str(tmp_path / "no-existe"))

    svc.add_project(str(project_path))
    svc.add_project(str(project_path))
    view = svc.refresh_projects()
    keys = {
        cache.norm(row["key"])
        for row in view["plan"]["rows"]
        if row["kind"] == "project"
    }
    assert cache.norm(project_path) in keys
    svc.set_keep(
        [{"kind": "project", "key": str(project_path), "keep": True}]
    )
    simulated = svc.simulate()
    assert svc.state()["simulated"] is True

    svc.remove_project(str(project_path))

    assert svc.state()["simulated"] is False
    with pytest.raises(servicio.SimulationRequired):
        svc.purge(simulated["fingerprint"])
    saved = config.load_config(str(datos / "config.json"))
    assert saved.extra_projects == []
    assert saved.keep_projects == []
    view = svc.refresh_projects()
    assert not any(
        row["kind"] == "project"
        and cache.norm(row["key"]) == cache.norm(project_path)
        for row in view["plan"]["rows"]
    )


def test_set_keep_media_folder_and_invalid_kind(tmp_path, datos):
    cache_root = make_cache(tmp_path)
    folder_file = make_file(
        str(cache_root / "Media Cache Files" / "folder.cfa"), 50
    )
    make_mcdb(
        cache_root,
        "folder",
        str(tmp_path / "carpeta" / "sub" / "video.mp4"),
        [folder_file],
    )
    svc = new_service(datos, cache_root)
    view = svc.analyze()
    prefix = row_of(view["plan"], "media_folder")["key"]

    for bad_change in (
        {"kind": "otro", "key": "x", "keep": True},
        {"kind": "project", "key": "x", "keep": "false"},
        {"kind": "project", "key": "", "keep": True},
        {"kind": "project", "key": "   ", "keep": True},
        {"kind": "project", "key": 5, "keep": True},
        "no-es-un-cambio",
    ):
        with pytest.raises(servicio.ServiceError):
            svc.set_keep([bad_change])
    saved = config.load_config(str(datos / "config.json"))
    assert saved.keep_projects == []
    assert saved.keep_media_prefixes == []

    view = svc.set_keep(
        [{"kind": "media_folder", "key": prefix, "keep": True}]
    )

    assert row_of(view["plan"], "media_folder")["keep"] is True
    simulated = svc.simulate()
    assert cache.norm(folder_file) not in {
        cache.norm(path) for path in simulated["sample"]
    }
    assert config.load_config(str(datos / "config.json")).keep_media_prefixes == [
        prefix
    ]


def test_simulate_sample_is_limited_to_50(tmp_path, datos):
    cache_root = make_cache(tmp_path)
    for index in range(55):
        make_file(
            str(cache_root / "Media Cache Files" / f"suelta{index}.cfa"),
            1,
            age_days=40,
        )
    svc = new_service(datos, cache_root)
    view = svc.analyze()
    assert view["plan"]["delete_files_count"] == 55

    simulated = svc.simulate()

    assert len(simulated["sample"]) == 50


def test_analyze_cancel_between_projects_and_progress_phase(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    first = make_prproj(tmp_path / "proyectos" / "uno.prproj", [])
    second = make_prproj(tmp_path / "proyectos" / "dos.prproj", [])
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(first), str(second)]
    )
    svc = new_service(datos, cache_root)
    cancel = threading.Event()
    phases = []

    def progress(phase, done, total):
        phases.append((phase, done, total))
        if phase == "proyectos" and done >= 1:
            cancel.set()

    with pytest.raises(cache.AnalysisCancelled):
        svc.analyze(progress=progress, cancel=cancel)

    assert any(phase == "proyectos" for phase, _, _ in phases)
    assert svc.state()["analyzed"] is False


def test_set_options_invalidates_simulation(tmp_path, datos):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)
    svc.analyze()
    simulated = svc.simulate()
    assert svc.state()["simulated"] is True

    state = svc.set_options(unreferenced_min_age_days=10)

    assert state["simulated"] is False
    with pytest.raises(servicio.SimulationRequired):
        svc.purge(simulated["fingerprint"])


def test_refresh_projects_invalidates_simulation(tmp_path, datos):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)
    svc.analyze()
    simulated = svc.simulate()
    assert svc.state()["simulated"] is True

    svc.refresh_projects()

    assert svc.state()["simulated"] is False
    with pytest.raises(servicio.SimulationRequired):
        svc.purge(simulated["fingerprint"])


def test_set_cache_dir_invalidates_simulation(tmp_path, datos):
    cache_a = make_cache(tmp_path, "cache_a")
    cache_b = make_cache(tmp_path, "cache_b")
    svc = new_service(datos, cache_a)
    svc.analyze()
    simulated = svc.simulate()
    assert svc.state()["simulated"] is True

    state = svc.set_cache_dir(str(cache_b))

    assert state["analyzed"] is False
    assert state["simulated"] is False
    with pytest.raises(servicio.NotAnalyzed):
        svc.purge(simulated["fingerprint"])


def test_missing_project_folder_is_warned(tmp_path, datos):
    cache_root = make_cache(tmp_path)
    missing = tmp_path / "no-existe"
    cfg = config.Config(
        cache_dir=str(cache_root), project_folders=[str(missing)]
    )
    config.save_config(cfg, str(datos / "config.json"))
    svc = servicio.Expurgo(data_dir=str(datos))

    view = svc.analyze()

    assert len(view["warnings"]) == 1
    assert str(missing) in view["warnings"][0]


def test_same_project_with_different_case_is_listed_once(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    project_path = make_prproj(tmp_path / "proyectos" / "Alpha.prproj", [])
    alternate = tmp_path / "proyectos" / "ALPHA.PRPROJ"
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [str(project_path)])
    cfg = config.Config(
        cache_dir=str(cache_root), extra_projects=[str(alternate)]
    )
    config.save_config(cfg, str(datos / "config.json"))
    svc = servicio.Expurgo(data_dir=str(datos))

    view = svc.analyze()

    rows = [row for row in view["plan"]["rows"] if row["kind"] == "project"]
    assert len(rows) == 1
    assert cache.norm(rows[0]["key"]) == cache.norm(project_path)


def test_analyze_and_refresh_fetch_apps_before_mutating_state(
    tmp_path, datos, monkeypatch
):
    cache_root = make_cache(tmp_path)
    svc = new_service(datos, cache_root)

    def fail():
        raise RuntimeError("fallo tasklist")

    monkeypatch.setattr(deteccion, "running_adobe_apps", fail)
    with pytest.raises(servicio.ServiceError, match="fallo tasklist"):
        svc.analyze()
    assert svc.state()["analyzed"] is False

    monkeypatch.setattr(deteccion, "running_adobe_apps", lambda: [])
    svc.analyze()
    svc.simulate()
    monkeypatch.setattr(deteccion, "running_adobe_apps", fail)
    with pytest.raises(servicio.ServiceError, match="fallo tasklist"):
        svc.refresh_projects()
    assert svc.state()["simulated"] is True


def test_state_lists_manually_added_projects(datos, tmp_path):
    project = make_prproj(tmp_path / "proyectos" / "Mano.prproj", [])
    svc = new_service(datos)
    svc.add_project(str(project))
    assert svc.state()["extra_projects"] == [str(project)]
