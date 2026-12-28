"""Pruebas del módulo cli."""

import gzip
import os
import signal
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from expurgo import cli, config, deteccion, fotos, servicio

from tests.fabrica import make_file, make_mcdb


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


def add_project_cache(tmp_path, cache_root, name):
    project_path = tmp_path / "proyectos" / f"{name}.prproj"
    media_path = tmp_path / "medios" / f"{name}.mp4"
    make_prproj(project_path, [media_path])
    cache_file = make_file(
        str(cache_root / "Media Cache Files" / f"{name}.cfa"), 100
    )
    mcdb = make_mcdb(cache_root, name, str(media_path), [cache_file])
    return project_path, Path(cache_file), Path(mcdb)


def test_format_bytes_examples():
    assert cli.format_bytes(0) == "0 B"
    assert cli.format_bytes(512) == "512 B"
    assert cli.format_bytes(1536) == "1,50 KB"
    assert cli.format_bytes(1024**2) == "1,00 MB"
    assert cli.format_bytes(12_080_000_000) == "11,25 GB"
    assert cli.format_bytes(1024**4) == "1,00 TB"


def test_analyze_prints_project_label_and_summary(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    project_path, _, _ = add_project_cache(tmp_path, cache_root, "Alpha")
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(project_path)]
    )

    code = cli.main(["analizar", "--cache", str(cache_root)])

    captured = capsys.readouterr()
    assert code == 0
    assert "Alpha" in captured.out
    assert "Se purga" in captured.out
    assert str(cache_root) in captured.out
    assert "[ ]" in captured.out
    assert "[x]" not in captured.out


def test_analyze_prints_freed_bytes_for_shared_row(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    media_path = tmp_path / "medios" / "compartido.mp4"
    alpha = tmp_path / "proyectos" / "Alpha.prproj"
    beta = tmp_path / "proyectos" / "Beta.prproj"
    make_prproj(alpha, [media_path])
    make_prproj(beta, [media_path])
    cache_file = make_file(
        str(cache_root / "Media Cache Files" / "compartido.cfa"), 100
    )
    make_mcdb(cache_root, "compartido", str(media_path), [cache_file])
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(alpha), str(beta)]
    )
    config.save_config(
        config.Config(keep_projects=[str(alpha)]),
        str(datos / "config.json"),
    )

    code = cli.main(["analizar", "--cache", str(cache_root)])

    out = capsys.readouterr().out
    assert code == 0
    beta_line = next(
        line for line in out.splitlines() if line.startswith("[ ] Beta\t")
    )
    assert "\t0 B\t" in beta_line
    assert beta_line.endswith("shared")


def test_purge_without_execute_does_not_delete(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    project_path, cache_file, mcdb = add_project_cache(
        tmp_path, cache_root, "Beta"
    )
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(project_path)]
    )

    code = cli.main(["purgar", "--cache", str(cache_root)])

    out = capsys.readouterr().out
    assert code == 0
    assert "no se ha borrado nada" in out
    assert cache_file.exists()
    assert mcdb.exists()


def test_purge_with_execute_deletes_non_kept_files(
    tmp_path, datos, monkeypatch, capsys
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
    config.save_config(
        config.Config(keep_projects=[str(alpha_project)]),
        str(datos / "config.json"),
    )

    code = cli.main(["purgar", "--cache", str(cache_root), "--ejecutar"])

    out = capsys.readouterr().out
    assert code == 0
    assert "Borrados" in out
    assert alpha_file.exists()
    assert alpha_mcdb.exists()
    assert not beta_file.exists()
    assert not beta_mcdb.exists()


def test_purge_blocked_by_running_adobe_app(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    project_path, cache_file, _ = add_project_cache(
        tmp_path, cache_root, "Beta"
    )
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(project_path)]
    )
    monkeypatch.setattr(
        deteccion, "running_adobe_apps", lambda: ["Adobe Premiere Pro.exe"]
    )

    code = cli.main(["purgar", "--cache", str(cache_root), "--ejecutar"])

    captured = capsys.readouterr()
    assert code == 2
    assert "Adobe Premiere Pro.exe" in captured.err
    assert cache_file.exists()


def test_invalid_cache_folder_returns_one_with_stderr_message(
    tmp_path, datos, capsys
):
    invalid = tmp_path / "no-es-cache"
    invalid.mkdir()

    code = cli.main(["analizar", "--cache", str(invalid)])

    captured = capsys.readouterr()
    assert code == 1
    assert "No parece una carpeta de caché" in captured.err
    assert captured.out == ""


def test_no_subcommand_prints_help_and_returns_two(capsys):
    code = cli.main([])

    captured = capsys.readouterr()
    assert code == 2
    assert "usage" in captured.out.lower()


def test_keyboard_interrupt_cancels_and_returns_130(
    tmp_path, datos, monkeypatch, capsys
):
    def interrupted(self, progress=None, cancel=None):
        raise KeyboardInterrupt

    monkeypatch.setattr(servicio.Expurgo, "analyze", interrupted)

    code = cli.main(["analizar"])

    captured = capsys.readouterr()
    assert code == 130
    assert "Cancelado." in captured.err


def test_fotos_crear_y_listar(tmp_path, datos, monkeypatch, capsys):
    cache_root = make_cache(tmp_path)
    project_path, _, _ = add_project_cache(tmp_path, cache_root, "Alpha")
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(project_path)]
    )

    code = cli.main(
        ["fotos", "crear", "Limpia", "--limpia", "--cache", str(cache_root)]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "Marca antes" in captured.err
    assert not fotos.list_photos(config.default_archive_dir())

    code = cli.main(
        ["fotos", "crear", "Completa", "--nota", "hola", "--cache", str(cache_root)]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "Completa" in captured.out
    assert "Carpeta:" in captured.out
    stored = fotos.list_photos(config.default_archive_dir())
    assert len(stored) == 1
    assert "Completa" in stored[0].title

    code = cli.main(["fotos", "listar", "--cache", str(cache_root)])
    captured = capsys.readouterr()
    assert code == 0
    assert str(config.default_archive_dir()) in captured.out
    assert "Completa" in captured.out
    assert "2 ficheros" in captured.out


def test_fotos_listar_sin_fotos(tmp_path, datos, capsys):
    cache_root = make_cache(tmp_path)

    code = cli.main(["fotos", "listar", "--cache", str(cache_root)])

    captured = capsys.readouterr()
    assert code == 0
    assert "No hay fotos." in captured.out


def test_fotos_recuperar_sin_y_con_ejecutar(tmp_path, datos, monkeypatch, capsys):
    cache_root = make_cache(tmp_path)
    project_path, alpha_file, _ = add_project_cache(tmp_path, cache_root, "Alpha")
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(project_path)]
    )
    config.save_config(
        config.Config(keep_projects=[str(project_path)]),
        str(datos / "config.json"),
    )
    code = cli.main(
        ["fotos", "crear", "Base", "--limpia", "--cache", str(cache_root)]
    )
    assert code == 0
    extra = Path(
        make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 40)
    )
    alpha_file.unlink()

    title = fotos.list_photos(config.default_archive_dir())[0].title
    code = cli.main(
        ["fotos", "recuperar", title, "--cache", str(cache_root)]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "no se ha cambiado nada" in captured.out
    assert extra.exists()
    assert not alpha_file.exists()

    code = cli.main(
        ["fotos", "recuperar", title, "--ejecutar", "--cache", str(cache_root)]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "Puedes deshacerlo" in captured.out
    assert alpha_file.exists()
    assert not extra.exists()


def test_fotos_recuperar_con_conservar_respeta_cache_nueva(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    project_path, alpha_file, alpha_mcdb = add_project_cache(
        tmp_path, cache_root, "Alpha"
    )
    media_path = tmp_path / "medios" / "Alpha.mp4"
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(project_path)]
    )
    config.save_config(
        config.Config(keep_projects=[str(project_path)]),
        str(datos / "config.json"),
    )
    code = cli.main(
        ["fotos", "crear", "Base", "--limpia", "--cache", str(cache_root)]
    )
    assert code == 0
    new_cfa = Path(
        make_file(
            str(cache_root / "Media Cache Files" / "Alpha_nueva.cfa"), 60
        )
    )
    new_mcdb = Path(
        make_mcdb(cache_root, "Alpha_nueva", str(media_path), [str(new_cfa)])
    )
    dirt = Path(
        make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 30)
    )

    title = fotos.list_photos(config.default_archive_dir())[0].title
    code = cli.main(
        [
            "fotos",
            "recuperar",
            title,
            "--conservar",
            "--ejecutar",
            "--cache",
            str(cache_root),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "Puedes deshacerlo" in captured.out
    assert not dirt.exists()
    assert new_cfa.exists()
    assert new_mcdb.exists()
    assert alpha_file.exists()
    assert alpha_mcdb.exists()


def test_fotos_titulo_desconocido_y_premiere_bloquea_recuperar(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    project_path, alpha_file, _ = add_project_cache(tmp_path, cache_root, "Alpha")
    monkeypatch.setattr(
        deteccion, "recent_projects", lambda: [str(project_path)]
    )
    code = cli.main(
        ["fotos", "crear", "Base", "--cache", str(cache_root)]
    )
    assert code == 0
    capsys.readouterr()

    code = cli.main(
        ["fotos", "recuperar", "NoExiste", "--cache", str(cache_root)]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.err.strip()

    extra = Path(
        make_file(str(cache_root / "Media Cache Files" / "sucio.cfa"), 40)
    )
    alpha_file.unlink()
    monkeypatch.setattr(
        deteccion, "running_adobe_apps", lambda: ["Adobe Premiere Pro.exe"]
    )
    title = fotos.list_photos(config.default_archive_dir())[0].title
    code = cli.main(
        ["fotos", "recuperar", title, "--ejecutar", "--cache", str(cache_root)]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "Adobe Premiere Pro.exe" in captured.err
    assert extra.exists()
    assert not alpha_file.exists()


def test_fotos_sin_subcomando_muestra_ayuda_y_devuelve_dos(datos, capsys):
    code = cli.main(["fotos"])

    captured = capsys.readouterr()
    assert code == 2
    assert "usage" in captured.out.lower()


def test_fotos_recuperar_cuenta_los_reemplazos_como_copiados(tmp_path, datos, capsys):
    cache_root = make_cache(tmp_path)
    _, alpha_file, _ = add_project_cache(tmp_path, cache_root, "Alpha")
    assert cli.main(["fotos", "crear", "Base", "--cache", str(cache_root)]) == 0
    make_file(str(alpha_file), 70)
    title = fotos.list_photos(config.default_archive_dir())[0].title
    capsys.readouterr()

    code = cli.main(["fotos", "recuperar", title, "--cache", str(cache_root)])

    assert code == 0
    assert "Se copia: 1 ficheros · 100 B" in capsys.readouterr().out


def test_fotos_listar_marca_referencia_danada_y_error_de_deshacer(
    datos, monkeypatch, capsys
):
    photo = {"title": "Buena", "kind": "limpia", "bytes": 10, "files": 1,
             "is_reference": True, "error": ""}
    broken = {**photo, "title": "Rota", "is_reference": False, "error": "foto.json ilegible"}
    monkeypatch.setattr(
        "expurgo.servicio_fotos.PhotoService.overview",
        lambda self: {"archive_dir": "X", "photos": [photo, broken], "undo_error": "diario ilegible"},
    )

    assert cli.main(["fotos", "listar"]) == 0

    captured = capsys.readouterr()
    assert "* Buena" in captured.out
    assert "  Rota" in captured.out and "foto.json ilegible" in captured.out
    assert "diario ilegible" in captured.err


def test_avisos_del_analisis_van_a_stderr(tmp_path, datos, monkeypatch, capsys):
    cache_root = make_cache(tmp_path)
    original = servicio.Expurgo.analyze

    def with_warning(self, *args, **kwargs):
        view = original(self, *args, **kwargs)
        view["warnings"].append("aviso de prueba")
        return view

    monkeypatch.setattr(servicio.Expurgo, "analyze", with_warning)

    for command in (["analizar"], ["purgar"], ["fotos", "crear", "Base"]):
        cli.main([*command, "--cache", str(cache_root)])
        assert "aviso de prueba" in capsys.readouterr().err, command


def test_ctrl_c_durante_la_purga_para_en_orden_y_deja_historial(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    for name in ("Alpha", "Beta"):
        add_project_cache(tmp_path, cache_root, name)
    real_purge = servicio.Expurgo.purge

    def interrupted(self, fingerprint, progress=None, cancel=None):
        signal.raise_signal(signal.SIGINT)
        assert cancel.is_set()
        return real_purge(self, fingerprint, progress, cancel)

    monkeypatch.setattr(servicio.Expurgo, "purge", interrupted)
    previous = signal.getsignal(signal.SIGINT)

    code = cli.main(["purgar", "--ejecutar", "--cache", str(cache_root)])

    assert code == 130
    assert "a medias" in capsys.readouterr().err
    assert servicio.purga.read_history(str(datos / "purgas.log"))[0]["ficheros"] == 0
    assert signal.getsignal(signal.SIGINT) is previous


def test_ctrl_c_durante_el_analisis_devuelve_130(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    real_analyze = servicio.Expurgo.analyze

    def interrupted(self, progress=None, cancel=None):
        signal.raise_signal(signal.SIGINT)
        return real_analyze(self, progress, cancel)

    monkeypatch.setattr(servicio.Expurgo, "analyze", interrupted)
    assert cli.main(["analizar", "--cache", str(cache_root)]) == 130
    assert "Cancelado." in capsys.readouterr().err


def test_error_de_permisos_sale_como_mensaje(tmp_path, datos, monkeypatch, capsys):
    def denied(self, progress=None, cancel=None):
        raise PermissionError("Acceso denegado")

    monkeypatch.setattr(servicio.Expurgo, "analyze", denied)
    assert cli.main(["analizar"]) == 1
    assert "Acceso denegado" in capsys.readouterr().err


def test_proyecto_conservado_ausente_bloquea_la_purga(
    tmp_path, datos, monkeypatch, capsys
):
    cache_root = make_cache(tmp_path)
    project_path, cache_file, _ = add_project_cache(tmp_path, cache_root, "Alpha")
    config.save_config(
        config.Config(
            cache_dir=str(cache_root), keep_projects=[str(project_path)]
        ),
        str(datos / "config.json"),
    )
    os.remove(project_path)

    assert cli.main(["purgar"]) == 0
    assert "Alpha" in capsys.readouterr().err
    assert cli.main(["purgar", "--ejecutar"]) == 2
    assert os.path.exists(cache_file)
