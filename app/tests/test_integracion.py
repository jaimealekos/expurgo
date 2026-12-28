"""Pruebas de integración de Expurgo de extremo a extremo, sin red ni caché real."""

import gzip
import json
import re
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from expurgo import cli, config, deteccion, fotos, plan, purga, recuperacion, servicio

from tests.fabrica import make_file, make_mcdb

GUID_ALPHA = "11111111-1111-1111-1111-111111111111"
GUID_BETA = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def datos(tmp_path, monkeypatch):
    data_dir = tmp_path / "datos"
    monkeypatch.setenv("EXPURGO_DATOS", str(data_dir))
    monkeypatch.setattr(config, "app_dir", lambda: str(tmp_path / "app"))
    monkeypatch.setattr(deteccion, "find_cache_locations", lambda: [])
    monkeypatch.setattr(deteccion, "recent_projects", lambda: [])
    monkeypatch.setattr(deteccion, "running_adobe_apps", lambda: [])
    return data_dir


def make_prproj(path: Path, media=()) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(
        f"<ActualMediaFilePath>{escape(str(item))}</ActualMediaFilePath>"
        for item in media
    )
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(f"<PremiereData>\n{body}\n</PremiereData>\n")
    return path


def make_cache(tmp_path: Path, name="cache") -> Path:
    root = tmp_path / name
    (root / "Media Cache").mkdir(parents=True, exist_ok=True)
    (root / "Media Cache Files").mkdir(parents=True, exist_ok=True)
    (root / "Peak Files").mkdir(parents=True, exist_ok=True)
    return root


def make_scenario(tmp_path: Path) -> dict:
    """Caché sintética con dos proyectos, huérfana, sin ficha vieja/nueva y bases."""
    cache = make_cache(tmp_path)

    alpha_project = tmp_path / "proyectos" / "Alpha.prproj"
    alpha_media = tmp_path / "medios" / "Alpha" / "clip.mp4"
    make_prproj(alpha_project, [alpha_media])
    alpha_cfa = Path(
        make_file(str(cache / "Media Cache Files" / "alpha.cfa"), 100)
    )
    alpha_pek = Path(
        make_file(
            str(cache / "Peak Files" / "2026-12-16" / "alpha.pek"), 30
        )
    )
    alpha_mcdb = Path(
        make_mcdb(
            cache,
            "alpha",
            str(alpha_media),
            [str(alpha_cfa), str(alpha_pek)],
        )
    )
    alpha_db = Path(
        make_file(
            str(cache / "Media Cache Files" / f"Alpha{GUID_ALPHA}.prmdc2"), 20
        )
    )
    alpha_wal = Path(
        make_file(
            str(cache / "Media Cache Files" / f"Alpha{GUID_ALPHA}.prmdc2-wal"),
            10,
        )
    )

    beta_project = tmp_path / "proyectos" / "Beta.prproj"
    beta_media = tmp_path / "medios" / "Beta" / "clip.mp4"
    make_prproj(beta_project, [beta_media])
    beta_cfa = Path(
        make_file(str(cache / "Media Cache Files" / "beta.cfa"), 200)
    )
    beta_pek = Path(
        make_file(
            str(cache / "Peak Files" / "2026-12-15" / "beta.pek"), 40
        )
    )
    beta_mcdb = Path(
        make_mcdb(
            cache,
            "beta",
            str(beta_media),
            [str(beta_cfa), str(beta_pek)],
        )
    )
    beta_db = Path(
        make_file(
            str(cache / "Media Cache Files" / f"Beta{GUID_BETA}.prmdc2"), 20
        )
    )
    beta_wal = Path(
        make_file(
            str(cache / "Media Cache Files" / f"Beta{GUID_BETA}.prmdc2-wal"),
            10,
        )
    )

    orphan_mcdb = Path(
        make_mcdb(
            cache,
            "huerfana",
            str(tmp_path / "medios" / "Fantasma" / "x.mp4"),
            [str(cache / "Media Cache Files" / "no-existe.cfa")],
        )
    )
    old_unreferenced = Path(
        make_file(
            str(cache / "Media Cache Files" / "vieja-sin-ficha.cfa"),
            300,
            age_days=40,
        )
    )
    new_unreferenced = Path(
        make_file(
            str(cache / "Media Cache Files" / "nueva-sin-ficha.cfa"),
            50,
            age_days=1,
        )
    )
    return {
        "cache": cache,
        "alpha_project": alpha_project,
        "alpha_media": alpha_media,
        "alpha_cfa": alpha_cfa,
        "alpha_pek": alpha_pek,
        "alpha_mcdb": alpha_mcdb,
        "alpha_db": alpha_db,
        "alpha_wal": alpha_wal,
        "beta_project": beta_project,
        "beta_media": beta_media,
        "beta_cfa": beta_cfa,
        "beta_pek": beta_pek,
        "beta_mcdb": beta_mcdb,
        "beta_db": beta_db,
        "beta_wal": beta_wal,
        "orphan_mcdb": orphan_mcdb,
        "old_unreferenced": old_unreferenced,
        "new_unreferenced": new_unreferenced,
    }


def read_log(log_path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def assert_alpha_intact(scenario: dict) -> None:
    for key in (
        "alpha_cfa",
        "alpha_pek",
        "alpha_mcdb",
        "alpha_db",
        "alpha_wal",
        "new_unreferenced",
    ):
        assert scenario[key].exists(), f"debía quedar {key}"


def assert_beta_purged(scenario: dict) -> None:
    for key in (
        "beta_cfa",
        "beta_pek",
        "beta_mcdb",
        "beta_db",
        "beta_wal",
        "orphan_mcdb",
        "old_unreferenced",
    ):
        assert not scenario[key].exists(), f"debía borrarse {key}"


def undo_shown(svc):
    """Deshace la recuperación que muestra la vista general."""
    shown = svc.photos.overview()["undo"]
    return svc.photos.undo(shown["title"], shown["created"])


def test_servicio_recorrido_completo(tmp_path, datos, monkeypatch):
    scenario = make_scenario(tmp_path)
    cache = scenario["cache"]
    log_path = datos / "purgas.log"
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(scenario["alpha_project"]), str(scenario["beta_project"])],
    )

    svc = servicio.Expurgo()
    svc.set_cache_dir(str(cache))
    view = svc.analyze()

    assert view["inventory"]["mcdb"] == 3
    assert view["inventory"]["files"] == 6
    assert view["inventory"]["project_dbs"] == 2
    assert view["apps"] == []
    rows = view["plan"]["rows"]
    alpha_row = next(
        row
        for row in rows
        if row["kind"] == "project"
        and row["key"] == str(scenario["alpha_project"])
    )
    assert alpha_row["keep"] is False
    assert alpha_row["status"] == "purge"
    orphan_row = next(row for row in rows if row["kind"] == "orphans")
    assert orphan_row["media_count"] == 1
    assert (
        view["plan"]["keep_bytes"] + view["plan"]["purge_bytes"]
        == view["plan"]["total_bytes"]
    )

    kept_view = svc.set_keep(
        [{"kind": "project", "key": str(scenario["alpha_project"]), "keep": True}]
    )
    alpha_row = next(
        row
        for row in kept_view["plan"]["rows"]
        if row["kind"] == "project"
        and row["key"] == str(scenario["alpha_project"])
    )
    assert alpha_row["keep"] is True
    assert alpha_row["status"] == "keep"
    saved = config.load_config(str(datos / "config.json"))
    assert saved.keep_projects == [str(scenario["alpha_project"])]

    simulated = svc.simulate()
    assert simulated["simulated"] is True
    assert simulated["delete_files_count"] == 5
    assert simulated["delete_mcdb_count"] == 2
    assert simulated["peak_days"] == [
        ["2026-12-15", 40],
        ["2026-12-16", 30],
    ]
    expected_bytes = sum(
        scenario[key].stat().st_size
        for key in (
            "beta_cfa",
            "beta_pek",
            "beta_mcdb",
            "beta_db",
            "beta_wal",
            "orphan_mcdb",
            "old_unreferenced",
        )
    )

    result = svc.purge(simulated["fingerprint"])
    assert result["deleted_files"] == 5
    assert result["deleted_mcdb"] == 2
    assert result["skipped"] == []
    assert result["removed_dirs"] == 1
    assert result["recycled"] is False

    assert_alpha_intact(scenario)
    assert_beta_purged(scenario)
    assert scenario["alpha_pek"].exists()
    assert not (cache / "Peak Files" / "2026-12-15").exists()
    assert (cache / "Peak Files" / "2026-12-16").exists()

    records = read_log(log_path)
    assert len(records) == 1
    record = records[0]
    assert record["carpeta"] == str(cache)
    assert record["ficheros"] == 5
    assert record["fichas"] == 2
    assert record["bytes"] == expected_bytes
    assert record["carpetas"] == 1
    assert record["omitidos"] == 0
    assert record["papelera"] is False
    assert record["cancelada"] is False
    assert record["huella"] == simulated["fingerprint"]
    assert record["fecha"]

    state = svc.state()
    assert state["analyzed"] is False
    assert state["simulated"] is False
    assert state["last_purge"] == record
    assert svc.history() == [record]


def test_purga_sin_simular_se_rechaza(tmp_path, datos, monkeypatch):
    scenario = make_scenario(tmp_path)
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(scenario["alpha_project"]), str(scenario["beta_project"])],
    )
    svc = servicio.Expurgo()
    svc.set_cache_dir(str(scenario["cache"]))
    view = svc.analyze()

    with pytest.raises(servicio.SimulationRequired):
        svc.purge(view["plan"]["fingerprint"])

    assert scenario["beta_cfa"].exists()
    assert scenario["beta_mcdb"].exists()
    assert not (datos / "purgas.log").exists()


def test_purga_con_seleccion_cambiada_se_rechaza(tmp_path, datos, monkeypatch):
    scenario = make_scenario(tmp_path)
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(scenario["alpha_project"]), str(scenario["beta_project"])],
    )
    svc = servicio.Expurgo()
    svc.set_cache_dir(str(scenario["cache"]))
    svc.analyze()
    simulated = svc.simulate()

    svc.set_keep(
        [{"kind": "project", "key": str(scenario["beta_project"]), "keep": True}]
    )
    with pytest.raises(servicio.SimulationRequired):
        svc.purge(simulated["fingerprint"])

    assert scenario["alpha_cfa"].exists()
    assert scenario["beta_cfa"].exists()
    assert not (datos / "purgas.log").exists()


def test_purga_bloqueada_con_app_de_adobe_abierta(tmp_path, datos, monkeypatch):
    scenario = make_scenario(tmp_path)
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(scenario["alpha_project"]), str(scenario["beta_project"])],
    )
    svc = servicio.Expurgo()
    svc.set_cache_dir(str(scenario["cache"]))
    svc.analyze()
    simulated = svc.simulate()

    monkeypatch.setattr(
        deteccion, "running_adobe_apps", lambda: ["Adobe Premiere Pro.exe"]
    )
    with pytest.raises(servicio.PurgeBlocked) as error:
        svc.purge(simulated["fingerprint"])

    assert "Adobe Premiere Pro.exe" in str(error.value)
    assert scenario["beta_cfa"].exists()
    assert scenario["beta_mcdb"].exists()
    assert not (datos / "purgas.log").exists()


def test_ruta_fuera_de_la_cache_nunca_se_borra(tmp_path, datos):
    cache = make_cache(tmp_path, "cache-segura")
    inside_file = Path(
        make_file(str(cache / "Media Cache Files" / "borrar.cfa"), 10)
    )
    outside_file = Path(make_file(str(tmp_path / "fuera.txt"), 10))
    traverse = str(cache / "Media Cache Files" / ".." / ".." / "fuera.txt")
    plan_obj = plan.Plan(
        delete_files=[str(outside_file), traverse, str(inside_file)],
        delete_mcdb=[],
        keep_bytes=0,
        purge_bytes=20,
        orphan_mcdb=0,
        total_bytes=20,
        rows=[],
        peak_days=[],
        fingerprint="externa",
    )

    result = purga.execute_plan(
        plan_obj, str(cache), False, str(datos / "purgas.log")
    )

    assert outside_file.exists()
    assert not inside_file.exists()
    assert result.deleted_files == 1
    reasons = dict(result.skipped)
    assert reasons[str(outside_file)] == "fuera de la carpeta de caché"
    assert reasons[traverse] == "fuera de la carpeta de caché"
    records = read_log(datos / "purgas.log")
    assert len(records) == 1
    assert records[0]["omitidos"] == 2


def test_cli_recorrido_completo(tmp_path, datos, monkeypatch, capsys):
    scenario = make_scenario(tmp_path)
    cache = scenario["cache"]
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(scenario["alpha_project"]), str(scenario["beta_project"])],
    )
    config.save_config(
        config.Config(keep_projects=[str(scenario["alpha_project"])]),
        str(datos / "config.json"),
    )

    code = cli.main(["analizar", "--cache", str(cache)])
    output = capsys.readouterr()
    assert code == 0
    assert str(cache) in output.out
    assert "Alpha" in output.out
    assert "Beta" in output.out
    assert "[x]" in output.out
    assert "[ ]" in output.out
    assert "Se conserva" in output.out
    assert "Se purga" in output.out
    assert "Fichas huérfanas 1" in output.out
    assert_alpha_intact(scenario)
    assert scenario["beta_cfa"].exists()
    assert not (datos / "purgas.log").exists()

    code = cli.main(["purgar", "--cache", str(cache)])
    output = capsys.readouterr()
    assert code == 0
    assert "no se ha borrado nada" in output.out
    assert_alpha_intact(scenario)
    assert scenario["beta_cfa"].exists()
    assert not (datos / "purgas.log").exists()

    code = cli.main(["purgar", "--cache", str(cache), "--ejecutar"])
    output = capsys.readouterr()
    assert code == 0
    assert "Borrados" in output.out
    assert_alpha_intact(scenario)
    assert_beta_purged(scenario)
    records = read_log(datos / "purgas.log")
    assert len(records) == 1
    assert records[0]["carpeta"] == str(cache)
    assert records[0]["ficheros"] == 5
    assert records[0]["fichas"] == 2
    assert records[0]["omitidos"] == 0


def managed_state(root: Path) -> dict[str, tuple[bytes, int]]:
    """Contenido y fecha de modificación de cada fichero gestionado, por clave."""
    state: dict[str, tuple[bytes, int]] = {}
    for key, item in fotos.walk_cache(str(root)).items():
        path = root.joinpath(*item.rel.split("\\"))
        state[key] = (path.read_bytes(), item.mtime_ns)
    return state


def tree_state(root: Path) -> dict[str, tuple[bytes, int]]:
    """Contenido y fecha de todos los ficheros de un árbol."""
    state: dict[str, tuple[bytes, int]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            state[rel] = (path.read_bytes(), path.stat().st_mtime_ns)
    return state


def assert_cache_matches_photo(cache_root: Path, photo_folder: Path) -> None:
    """La caché y la foto tienen los mismos ficheros gestionados, byte a byte."""
    cached = managed_state(cache_root)
    stored = managed_state(photo_folder / "cache")
    assert cached.keys() == stored.keys()
    for key, (content, mtime) in stored.items():
        assert cached[key][0] == content, f"contenido distinto en {key}"
        assert abs(cached[key][1] - mtime) <= fotos.MTIME_TOLERANCE_NS


def setup_service(tmp_path: Path, monkeypatch) -> tuple:
    scenario = make_scenario(tmp_path)
    archive = tmp_path / "archivo"
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(scenario["alpha_project"]), str(scenario["beta_project"])],
    )
    svc = servicio.Expurgo()
    svc.set_cache_dir(str(scenario["cache"]))
    svc.photos.set_archive_dir(str(archive))
    return svc, scenario, archive


def setup_clean_photo(tmp_path: Path, monkeypatch) -> tuple:
    svc, scenario, archive = setup_service(tmp_path, monkeypatch)
    svc.analyze()
    svc.set_keep(
        [
            {
                "kind": "project",
                "key": str(scenario["alpha_project"]),
                "keep": True,
            }
        ]
    )
    result = svc.photos.create("limpia", True, "nota de prueba")
    return svc, scenario, result, archive


def test_foto_limpia_recorrido_completo_y_suciedad_a_cero(
    tmp_path, datos, monkeypatch
):
    svc, scenario, created, archive = setup_clean_photo(tmp_path, monkeypatch)
    cache_root = scenario["cache"]
    photo = created["photo"]
    title = photo["title"]
    assert re.match(r"^\d{4}\.\d{2}\.\d{2} - limpia$", title)
    assert photo["is_reference"] is True
    assert created["overview"]["reference"] == title
    folder = Path(photo["folder"])
    assert folder.name == title
    desc = folder / "descripcion.md"
    assert desc.is_file()
    text = desc.read_text(encoding="utf-8")
    assert title in text and "Alpha" in text and "nota de prueba" in text
    contents = fotos.load_contents(fotos.get_photo(str(archive), title))
    assert any(key.endswith("alpha.cfa") for key in contents.files)
    assert not any(key.endswith("beta.cfa") for key in contents.files)

    extra = Path(
        make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 55)
    )
    scenario["alpha_wal"].unlink()
    scenario["alpha_cfa"].write_bytes(b"contenido cambiado" * 5)

    view = svc.analyze()
    dirt = view["dirt"]
    assert dirt is not None
    assert dirt["reference"] == title
    assert dirt["extra_files"] >= 2
    assert dirt["extra_bytes"] >= 55
    assert dirt["missing_files"] == 1
    assert dirt["missing_bytes"] == 10

    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    assert diff["same"] is False
    assert diff["remove"] >= 1
    assert diff["add"] == 1
    # `alpha.cfa` y la base `.prmdc2`, que se sustituye entera con su `-wal`.
    assert diff["replace"] == 2
    restored = svc.photos.restore(diff["fingerprint"])
    assert restored["result"]["removed"] >= 1
    assert not extra.exists()
    assert_cache_matches_photo(cache_root, folder)

    after = svc.analyze()
    dirt_after = after["dirt"]
    assert dirt_after["extra_files"] == 0
    assert dirt_after["extra_bytes"] == 0
    assert dirt_after["missing_files"] == 0
    assert dirt_after["missing_bytes"] == 0


def test_deshacer_recuperacion_vuelve_al_estado_sucio(tmp_path, datos, monkeypatch):
    svc, scenario, created, archive = setup_clean_photo(tmp_path, monkeypatch)
    cache_root = scenario["cache"]
    title = created["photo"]["title"]
    Path(make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 55))
    scenario["alpha_wal"].unlink()
    scenario["alpha_cfa"].write_bytes(b"otro contenido" * 4)
    dirty = managed_state(cache_root)

    svc.analyze()
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    svc.photos.restore(diff["fingerprint"])
    assert_cache_matches_photo(cache_root, Path(created["photo"]["folder"]))

    overview = undo_shown(svc)
    assert overview["undo"] is None
    restored = managed_state(cache_root)
    assert restored.keys() == dirty.keys()
    for key, (content, mtime) in dirty.items():
        assert restored[key][0] == content, f"contenido distinto en {key}"
        assert restored[key][1] == mtime, f"fecha distinta en {key}"


def test_purgar_tras_foto_completa_y_recuperarla_trae_todo(
    tmp_path, datos, monkeypatch
):
    svc, scenario, archive = setup_service(tmp_path, monkeypatch)
    cache_root = scenario["cache"]
    svc.analyze()
    created = svc.photos.create("todo", False, "")
    title = created["photo"]["title"]
    before = managed_state(cache_root)

    simulated = svc.simulate()
    svc.purge(simulated["fingerprint"])
    after_purge = managed_state(cache_root)
    assert len(after_purge) < len(before)
    assert set(after_purge) <= set(before)

    svc.analyze()
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    assert diff["remove"] == 0
    assert diff["replace"] == 0
    assert diff["add"] == len(before) - len(after_purge)
    svc.photos.restore(diff["fingerprint"])

    restored = managed_state(cache_root)
    assert restored.keys() == before.keys()
    for key, (content, _mtime) in before.items():
        assert restored[key][0] == content, f"contenido distinto en {key}"


def test_recuperacion_parcial_trae_lo_elegido_y_no_quita_nada(
    tmp_path, datos, monkeypatch
):
    svc, scenario, archive = setup_service(tmp_path, monkeypatch)
    cache_root = scenario["cache"]
    svc.analyze()
    created = svc.photos.create("todo", False, "")
    title = created["photo"]["title"]
    scenario["alpha_cfa"].unlink()
    scenario["alpha_pek"].unlink()
    scenario["beta_cfa"].unlink()
    dirt = Path(make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 33))

    diff = svc.photos.compare(
        title,
        recuperacion.MODE_PARTIAL,
        [{"kind": "project", "key": str(scenario["alpha_project"])}],
    )
    assert diff["mode"] == recuperacion.MODE_PARTIAL
    assert diff["remove"] == 0 and diff["remove_bytes"] == 0
    assert diff["add"] == 2
    assert diff["copy_bytes"] == 100 + 30

    restored = svc.photos.restore(diff["fingerprint"])
    assert restored["result"]["removed"] == 0
    assert scenario["alpha_cfa"].exists()
    assert scenario["alpha_pek"].exists()
    assert not scenario["beta_cfa"].exists()
    assert dirt.exists()


def test_modo_conservar_no_toca_la_cache_del_proyecto_marcado(
    tmp_path, datos, monkeypatch
):
    svc, scenario, created, archive = setup_clean_photo(tmp_path, monkeypatch)
    cache_root = scenario["cache"]
    title = created["photo"]["title"]
    new_cfa = Path(
        make_file(str(cache_root / "Media Cache Files" / "Alpha_nueva.cfa"), 60)
    )
    new_mcdb = Path(
        make_mcdb(
            cache_root,
            "Alpha_nueva",
            str(scenario["alpha_media"]),
            [str(new_cfa)],
        )
    )
    dirt = Path(make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 30))
    new_state = (
        new_cfa.read_bytes(),
        new_cfa.stat().st_mtime_ns,
        new_mcdb.read_bytes(),
        new_mcdb.stat().st_mtime_ns,
    )

    view = svc.analyze()
    assert view["dirt"]["extra_bytes"] >= 90
    diff = svc.photos.compare(title, recuperacion.MODE_KEEP)
    assert diff["mode"] == recuperacion.MODE_KEEP
    assert diff["remove"] >= 1
    svc.photos.restore(diff["fingerprint"])

    assert not dirt.exists()
    assert new_cfa.exists() and new_mcdb.exists()
    assert (
        new_cfa.read_bytes(),
        new_cfa.stat().st_mtime_ns,
        new_mcdb.read_bytes(),
        new_mcdb.stat().st_mtime_ns,
    ) == new_state
    assert scenario["alpha_cfa"].exists()
    assert scenario["alpha_mcdb"].exists()


def test_apps_de_adobe_abiertas_rechazan_operaciones_sin_tocar_disco(
    tmp_path, datos, monkeypatch
):
    svc, scenario, created, archive = setup_clean_photo(tmp_path, monkeypatch)
    cache_root = scenario["cache"]
    title = created["photo"]["title"]
    monkeypatch.setattr(
        deteccion, "running_adobe_apps", lambda: ["Adobe Premiere Pro.exe"]
    )
    cache_before = tree_state(cache_root)
    archive_before = tree_state(archive)

    with pytest.raises(servicio.PurgeBlocked):
        svc.photos.create("otra", False, "")
    assert tree_state(cache_root) == cache_before
    assert tree_state(archive) == archive_before

    with pytest.raises(servicio.PurgeBlocked):
        svc.photos.update(title)
    assert tree_state(cache_root) == cache_before
    assert tree_state(archive) == archive_before

    extra = Path(
        make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 44)
    )
    dirty_cache = tree_state(cache_root)
    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    assert tree_state(cache_root) == dirty_cache
    with pytest.raises(servicio.PurgeBlocked):
        svc.photos.restore(diff["fingerprint"])
    assert tree_state(cache_root) == dirty_cache
    assert extra.exists()
    assert not (cache_root / recuperacion.WORK_DIR).exists()
    assert not (cache_root / recuperacion.UNDO_DIR).exists()

    monkeypatch.setattr(deteccion, "running_adobe_apps", lambda: [])
    svc.photos.restore(diff["fingerprint"])
    assert not extra.exists()
    restored_cache = tree_state(cache_root)
    monkeypatch.setattr(
        deteccion, "running_adobe_apps", lambda: ["Adobe Premiere Pro.exe"]
    )
    with pytest.raises(servicio.PurgeBlocked):
        undo_shown(svc)
    assert tree_state(cache_root) == restored_cache
    assert not extra.exists()

    monkeypatch.setattr(deteccion, "running_adobe_apps", lambda: [])
    undo_shown(svc)
    assert extra.exists()


def test_fichero_ajeno_en_la_raiz_sobrevive_a_recuperar_y_deshacer(
    tmp_path, datos, monkeypatch
):
    svc, scenario, archive = setup_service(tmp_path, monkeypatch)
    cache_root = scenario["cache"]
    foreign = cache_root / "ajeno.txt"
    foreign.write_bytes(b"fichero ajeno a las subcarpetas gestionadas")
    foreign_mtime = foreign.stat().st_mtime_ns
    svc.analyze()
    created = svc.photos.create("todo", False, "")
    title = created["photo"]["title"]
    extra = Path(make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 21))

    diff = svc.photos.compare(title, recuperacion.MODE_EXACT)
    svc.photos.restore(diff["fingerprint"])
    assert foreign.read_bytes() == b"fichero ajeno a las subcarpetas gestionadas"
    assert foreign.stat().st_mtime_ns == foreign_mtime
    assert not extra.exists()

    undo_shown(svc)
    assert foreign.read_bytes() == b"fichero ajeno a las subcarpetas gestionadas"
    assert foreign.stat().st_mtime_ns == foreign_mtime
    assert extra.exists()


def test_cli_fotos_crear_listar_y_recuperar_con_o_sin_ejecutar(
    tmp_path, datos, monkeypatch, capsys
):
    scenario = make_scenario(tmp_path)
    cache_root = scenario["cache"]
    monkeypatch.setattr(
        deteccion,
        "recent_projects",
        lambda: [str(scenario["alpha_project"]), str(scenario["beta_project"])],
    )
    pristine = tree_state(cache_root)
    code = cli.main(
        ["fotos", "crear", "Base", "--nota", "desde consola", "--cache", str(cache_root)]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "Título:" in out and "Base" in out
    assert tree_state(cache_root) == pristine
    photos = fotos.list_photos(config.default_archive_dir())
    assert len(photos) == 1
    title = photos[0].title
    assert re.match(r"^\d{4}\.\d{2}\.\d{2} - Base$", title)
    folder = Path(photos[0].folder)
    assert (folder / "descripcion.md").is_file()
    assert title in (folder / "descripcion.md").read_text(encoding="utf-8")

    code = cli.main(["fotos", "listar", "--cache", str(cache_root)])
    out = capsys.readouterr().out
    assert code == 0
    assert title in out
    assert str(config.default_archive_dir()) in out
    assert tree_state(cache_root) == pristine

    extra = Path(make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 66))
    scenario["alpha_wal"].unlink()
    dirty = tree_state(cache_root)
    code = cli.main(["fotos", "recuperar", title, "--cache", str(cache_root)])
    out = capsys.readouterr().out
    assert code == 0
    assert "no se ha cambiado nada" in out
    assert tree_state(cache_root) == dirty
    assert not (cache_root / recuperacion.UNDO_DIR).exists()

    code = cli.main(
        ["fotos", "recuperar", title, "--ejecutar", "--cache", str(cache_root)]
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "Puedes deshacerlo" in out
    assert not extra.exists()
    assert scenario["alpha_wal"].exists()
    assert_cache_matches_photo(cache_root, folder)
    assert (cache_root / recuperacion.UNDO_DIR).exists()
