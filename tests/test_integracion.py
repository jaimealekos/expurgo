"""Pruebas de integración de Expurgo de extremo a extremo, sin red ni caché real."""

import gzip
import json
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from expurgo import cli, config, deteccion, plan, purga, servicio

from tests.fabrica import make_file, make_mcdb

GUID_ALPHA = "11111111-1111-1111-1111-111111111111"
GUID_BETA = "22222222-2222-2222-2222-222222222222"


@pytest.fixture
def datos(tmp_path, monkeypatch):
    data_dir = tmp_path / "datos"
    monkeypatch.setenv("EXPURGO_DATOS", str(data_dir))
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
        handle.write(body)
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
