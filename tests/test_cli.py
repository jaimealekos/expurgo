"""Pruebas del módulo cli."""

import gzip
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from expurgo import cli, config, deteccion, servicio

from tests.fabrica import make_file, make_mcdb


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
