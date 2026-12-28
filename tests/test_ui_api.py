"""Pruebas del puente `Api` del módulo ui con servicio, emisor y diálogos falsos."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

import pytest

from expurgo.cache import AnalysisCancelled
from expurgo.servicio import ServiceError
from expurgo.ui import app as ui_app
from expurgo.ui.app import Api


class Events:
    """Recoge los eventos emitidos y permite esperar a que llegue uno."""

    def __init__(self) -> None:
        self.items: list[dict] = []
        self._condition = threading.Condition()

    def emit(self, event: dict) -> None:
        with self._condition:
            self.items.append(event)
            self._condition.notify_all()

    def wait_for(self, predicate, timeout: float = 3.0) -> list[dict]:
        deadline = time.monotonic() + timeout
        with self._condition:
            while not predicate(self.items):
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AssertionError(
                        f"evento esperado no recibido; eventos: {self.items}"
                    )
                self._condition.wait(left)
            return list(self.items)

    def snapshot(self) -> list[dict]:
        with self._condition:
            return list(self.items)


def _busy_false(items: list[dict]) -> bool:
    return any(item.get("type") == "busy" and item.get("value") is False for item in items)


class FakePhotos:
    """Servicio de fotos falso con respuestas y llamadas registradas."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail: dict[str, Exception] = {}
        self.block_create = False
        self.create_started = threading.Event()
        self.release = threading.Event()
        self.cancel_during: str = ""
        self.overview_value = {"photos": [], "reference": "", "dirt_limit_gb": 5}

    def _check(self, action: str) -> None:
        if action in self.fail:
            raise self.fail[action]

    def overview(self) -> dict:
        self.calls.append(("overview",))
        self._check("overview")
        return dict(self.overview_value)

    def detail(self, title: str) -> dict:
        self.calls.append(("detail", title))
        self._check("detail")
        return {"photo": {"title": title}, "groups": []}

    def set_archive_dir(self, path: str) -> dict:
        self.calls.append(("set_archive_dir", path))
        self._check("set_archive_dir")
        return {"archive_dir": path}

    def set_dirt_limit(self, gigabytes: int) -> dict:
        self.calls.append(("set_dirt_limit", gigabytes))
        self._check("set_dirt_limit")
        return {"dirt_limit_gb": gigabytes}

    def set_reference(self, title: str) -> dict:
        self.calls.append(("set_reference", title))
        self._check("set_reference")
        return {"reference": title}

    def create(self, name, clean, note, progress=None, cancel=None) -> dict:
        self.calls.append(("create", name, clean, note))
        self.create_started.set()
        while self.block_create and not self.release.is_set():
            time.sleep(0.005)
        self._check("create")
        if progress is not None:
            progress("foto", 1, 2)
        return {"photo": {"title": name}, "overview": {"action": "create"}}

    def update(self, title, progress=None, cancel=None) -> dict:
        self.calls.append(("update", title))
        self._check("update")
        return {"photo": {"title": title}, "overview": {"action": "update"}}

    def delete(self, title) -> dict:
        self.calls.append(("delete", title))
        self._check("delete")
        return {"action": "delete"}

    def missing_media(self, title, progress=None, cancel=None) -> dict:
        self.calls.append(("missing_media", title))
        self._check("missing_media")
        return {"missing": 3}

    def compare(self, title, mode, groups, progress=None, cancel=None) -> dict:
        self.calls.append(("compare", title, mode, groups))
        self._check("compare")
        return {"title": title, "mode": mode, "fingerprint": "f1"}

    def restore(self, fingerprint, progress=None, cancel=None) -> dict:
        self.calls.append(("restore", fingerprint))
        if self.cancel_during == "restore" and cancel is not None:
            cancel.set()
        self._check("restore")
        return {"result": {"removed": 1}, "overview": {"action": "restore"}}

    def undo(self, title, created) -> dict:
        self.calls.append(("undo", title, created))
        self._check("undo")
        return {"action": "undo"}

    def discard_undo(self, title, created) -> dict:
        self.calls.append(("discard_undo", title, created))
        self._check("discard_undo")
        return {"action": "discard_undo"}


class FakeService:
    """Servicio falso con las llamadas que usa la interfaz."""

    def __init__(self) -> None:
        self.photos = FakePhotos()
        self.state_value = {
            "cache_dir": r"C:\cache",
            "cache_source": "elegida a mano",
            "analyzed": False,
            "simulated": False,
            "options": {
                "use_recycle_bin": False,
                "unreferenced_min_age_days": 30,
            },
            "last_purge": None,
            "data_dir": "datos",
        }
        self.locations_value = [{"path": r"C:\cache", "source": "elegida a mano"}]
        self.history_value: list[dict] = []
        self.apps_value: list[str] = []
        self.cancel_purge = False
        self.writing_value: bool | Exception = False
        self.view = {
            "inventory": {
                "mcdb": 2,
                "unreadable": 0,
                "files": 3,
                "project_dbs": 0,
                "elapsed_s": 0.1,
            },
            "plan": {
                "keep_bytes": 10,
                "purge_bytes": 5,
                "total_bytes": 15,
                "orphan_mcdb": 0,
                "delete_files_count": 1,
                "delete_mcdb_count": 0,
                "fingerprint": "abc",
                "peak_days": [],
                "rows": [],
            },
            "warnings": [],
            "apps": [],
            "state": self.state_value,
        }
        self.calls: list[tuple] = []
        self.analyze_calls = 0
        self.analyze_started = threading.Event()
        self.block_analyze = False
        self.release = threading.Event()
        self.analyze_exc: Exception | None = None
        self.simulate_exc: Exception | None = None
        self.purge_exc: Exception | None = None
        self.set_cache_dir_calls: list[str] = []
        self.purge_calls: list[str] = []

    def state(self) -> dict:
        return dict(self.state_value)

    def locations(self) -> list[dict]:
        return list(self.locations_value)

    def set_cache_dir(self, path: str) -> dict:
        self.set_cache_dir_calls.append(path)
        self.state_value["cache_dir"] = path
        return dict(self.state_value)

    def analyze(self, progress=None, cancel=None) -> dict:
        self.analyze_calls += 1
        self.analyze_started.set()
        if cancel is not None and cancel.is_set():
            raise AnalysisCancelled("Análisis cancelado por el usuario.")
        if self.analyze_exc is not None:
            raise self.analyze_exc
        if progress is not None:
            progress("fichas", 1, 2)
        if self.block_analyze:
            while not self.release.is_set():
                if cancel is not None and cancel.is_set():
                    raise AnalysisCancelled("Análisis cancelado por el usuario.")
                time.sleep(0.005)
        return self.view

    def refresh_projects(self, progress=None, cancel=None) -> dict:
        self.calls.append(("refresh_projects",))
        return self.view

    def set_keep(self, changes: list) -> dict:
        self.calls.append(("set_keep", changes))
        return self.view

    def add_project(self, path: str) -> None:
        self.calls.append(("add_project", path))

    def add_project_folder(self, folder: str) -> None:
        self.calls.append(("add_project_folder", folder))

    def remove_project(self, path: str) -> None:
        self.calls.append(("remove_project", path))

    def set_options(self, use_recycle_bin=None, unreferenced_min_age_days=None) -> dict:
        self.calls.append(("set_options", use_recycle_bin, unreferenced_min_age_days))
        return dict(self.state_value)

    def simulate(self) -> dict:
        self.calls.append(("simulate",))
        if self.simulate_exc is not None:
            raise self.simulate_exc
        result = dict(self.view["plan"])
        result["simulated"] = True
        result["sample"] = []
        return result

    def purge(self, fingerprint: str, progress=None, cancel=None) -> dict:
        self.purge_calls.append(fingerprint)
        if self.purge_exc is not None:
            raise self.purge_exc
        if self.cancel_purge and cancel is not None:
            cancel.set()
        if progress is not None:
            progress("purga", 1, 1)
        return {
            "deleted_files": 1,
            "deleted_mcdb": 0,
            "deleted_bytes": 5,
            "removed_dirs": 0,
            "skipped": [],
            "recycled": False,
            "cancelled": self.cancel_purge,
            "elapsed_s": 0.01,
        }

    def history(self) -> list:
        return list(self.history_value)

    def adobe_apps(self) -> list:
        return list(self.apps_value)

    def cache_writing(self) -> bool:
        if isinstance(self.writing_value, Exception):
            raise self.writing_value
        return self.writing_value


class FakeDialogs:
    def __init__(self) -> None:
        self.folder: str | None = None
        self.project: str | None = None

    def pick_folder(self) -> str | None:
        return self.folder

    def pick_project(self) -> str | None:
        return self.project


def test_analyze_emits_busy_progress_analysis_busy_and_rejects_second_run():
    service = FakeService()
    service.block_analyze = True
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    assert api.analyze() == {"started": True}
    assert service.analyze_started.wait(2.0)

    second = api.analyze()
    assert second == {"error": "Ya hay una tarea en curso."}

    service.release.set()
    events.wait_for(_busy_false)
    items = events.snapshot()
    relevant = [e for e in items if e["type"] in ("busy", "progress", "analysis")]
    kinds = [e["type"] for e in relevant]
    assert kinds[0] == "busy" and relevant[0]["value"] is True
    assert kinds[-1] == "busy" and relevant[-1]["value"] is False
    assert kinds.index("progress") < kinds.index("analysis")
    assert kinds.count("analysis") == 1
    assert kinds.count("busy") == 2


def test_cancel_during_analysis_emits_cancelled_and_busy_false():
    service = FakeService()
    service.block_analyze = True
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    api.analyze()
    assert service.analyze_started.wait(2.0)

    result = api.cancel()
    assert isinstance(result, dict) and "error" not in result

    events.wait_for(_busy_false)
    items = events.snapshot()
    types = [e["type"] for e in items]
    assert "cancelled" in types
    assert "analysis" not in types
    last_busy_false = max(
        i for i, e in enumerate(items)
        if e["type"] == "busy" and e["value"] is False
    )
    assert types.index("cancelled") < last_busy_false


def test_simulate_service_error_returns_error_message(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.simulate_exc = ServiceError("Simula la purga antes de purgar.")
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    result = api.simulate()

    assert result == {"error": "Simula la purga antes de purgar."}
    assert not (tmp_path / "errores.log").exists()


def test_unexpected_thread_exception_emits_error_and_writes_log(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.analyze_exc = RuntimeError("fallo inesperado")
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    api.analyze()
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e.get("type") == "error" for e in items)
    )

    items = events.snapshot()
    errors = [e for e in items if e.get("type") == "error"]
    assert errors, items
    message = errors[0]["message"]
    assert "RuntimeError" in message and "fallo inesperado" in message

    log_path = tmp_path / "errores.log"
    assert log_path.is_file()
    text = log_path.read_text(encoding="utf-8")
    assert "RuntimeError" in text and "fallo inesperado" in text


def test_choose_cache_dir_cancelled_and_selected(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    dialogs = FakeDialogs()
    events = Events()
    api = Api(service, events.emit, dialogs)

    dialogs.folder = None
    assert api.choose_cache_dir() == {"cancelled": True}
    assert service.set_cache_dir_calls == []

    dialogs.folder = r"D:\nueva-cache"
    result = api.choose_cache_dir()
    assert service.set_cache_dir_calls == [r"D:\nueva-cache"]
    assert result.get("cache_dir") == r"D:\nueva-cache"
    assert "error" not in result


def test_purge_emits_purge_then_new_analysis(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    api.purge("huella-1")
    events.wait_for(_busy_false)

    items = events.snapshot()
    types = [e["type"] for e in items]
    assert "purge" in types and "analysis" in types
    assert types.index("purge") < types.index("analysis")
    assert service.purge_calls == ["huella-1"]
    assert service.analyze_calls == 1


def test_set_options_passes_values(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    result = api.set_options(
        {"use_recycle_bin": True, "unreferenced_min_age_days": 7}
    )

    assert service.calls == [("set_options", True, 7)]
    assert result == service.state_value


def test_add_project_starts_refresh_in_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    dialogs = FakeDialogs()
    dialogs.project = r"D:\proyectos\Nuevo.prproj"
    events = Events()
    api = Api(service, events.emit, dialogs)

    result = api.add_project()

    assert result == {"started": True}
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e.get("type") == "analysis" for e in items)
    )
    assert ("add_project", r"D:\proyectos\Nuevo.prproj") in service.calls
    assert ("refresh_projects",) in service.calls
    types = [e["type"] for e in events.snapshot()]
    assert "busy" in types and "analysis" in types


def test_add_project_folder_starts_refresh_in_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    dialogs = FakeDialogs()
    dialogs.folder = r"D:\proyectos"
    events = Events()
    api = Api(service, events.emit, dialogs)

    result = api.add_project_folder()

    assert result == {"started": True}
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e.get("type") == "analysis" for e in items)
    )
    assert ("add_project_folder", r"D:\proyectos") in service.calls
    assert ("refresh_projects",) in service.calls


def test_remove_project_starts_refresh_in_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    result = api.remove_project(r"C:\proyectos\Viejo.prproj")

    assert result == {"started": True}
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e.get("type") == "analysis" for e in items)
    )
    assert ("remove_project", r"C:\proyectos\Viejo.prproj") in service.calls
    assert ("refresh_projects",) in service.calls


def test_purge_exception_emits_error_without_analysis(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.purge_exc = ServiceError("Purga bloqueada por el servicio.")
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    assert api.purge("huella-x") == {"started": True}
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e.get("type") == "error" for e in items)
    )

    items = events.snapshot()
    types = [e["type"] for e in items]
    errors = [e for e in items if e.get("type") == "error"]
    assert errors[0]["message"] == "Purga bloqueada por el servicio."
    assert "purge" not in types and "analysis" not in types
    assert service.analyze_calls == 0


def test_new_task_after_previous_finishes(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    assert api.analyze() == {"started": True}
    events.wait_for(_busy_false)

    assert api.analyze() == {"started": True}
    events.wait_for(
        lambda items: sum(
            1
            for e in items
            if e.get("type") == "busy" and e.get("value") is False
        )
        >= 2
    )
    assert service.analyze_calls == 2


def test_error_log_write_failure_is_reported_in_error_event(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    blocker = tmp_path / "bloqueo"
    blocker.write_text("no es una carpeta", encoding="utf-8")
    monkeypatch.setattr(ui_app.config, "data_dir", lambda: str(blocker))
    service = FakeService()
    service.analyze_exc = RuntimeError("fallo inesperado")
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    api.analyze()
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e.get("type") == "error" for e in items)
    )

    items = events.snapshot()
    error = next(e for e in items if e.get("type") == "error")
    assert "RuntimeError: fallo inesperado" in error["message"]
    assert "no se pudo escribir errores.log" in error["message"]


def test_error_log_data_dir_failure_does_not_break_event(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))

    def broken_data_dir() -> str:
        raise RuntimeError("directorio de datos roto")

    monkeypatch.setattr(ui_app.config, "data_dir", broken_data_dir)
    service = FakeService()
    service.analyze_exc = RuntimeError("fallo inesperado")
    events = Events()
    api = Api(service, events.emit, FakeDialogs())

    api.analyze()
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e.get("type") == "error" for e in items)
    )

    items = events.snapshot()
    error = next(e for e in items if e.get("type") == "error")
    assert "RuntimeError: fallo inesperado" in error["message"]
    assert "no se pudo escribir errores.log" in error["message"]
    assert "directorio de datos roto" in error["message"]


def test_closing_with_task_cancels_warns_and_closes_when_finished(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.block_analyze = True
    events = Events()
    main_thread = threading.get_ident()
    emit_threads: list[int] = []

    def emit(event: dict) -> None:
        emit_threads.append(threading.get_ident())
        events.emit(event)

    api = Api(service, emit, FakeDialogs())
    closed = threading.Event()
    closer = ui_app.CloseCoordinator(api, emit, closed.set)

    assert api.analyze() == {"started": True}
    assert service.analyze_started.wait(2.0)

    assert closer.on_closing() is False
    assert not closed.is_set()
    events.wait_for(
        lambda items: any(
            e.get("type") == "log"
            and e.get("text") == ui_app.CLOSING_MESSAGE
            for e in items
        )
    )
    assert main_thread not in emit_threads

    events.wait_for(_busy_false)
    assert closed.wait(2.0)
    assert any(e.get("type") == "cancelled" for e in events.snapshot())


def test_closing_without_task_allows_close(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    events = Events()
    api = Api(service, events.emit, FakeDialogs())
    closed = threading.Event()
    closer = ui_app.CloseCoordinator(api, events.emit, closed.set)

    assert closer.on_closing() is None
    assert not closed.is_set()


def test_estilo_css_has_no_literal_colors():
    root = Path(__file__).resolve().parent.parent
    text = (root / "expurgo" / "ui" / "web" / "estilo.css").read_text(encoding="utf-8")
    assert "#" not in text
    assert not re.search(r"\brgba?\s*\(", text, re.IGNORECASE)
    assert not re.search(r"\bhsla?\s*\(", text, re.IGNORECASE)
    names = (
        "black", "white", "red", "green", "blue", "yellow", "orange",
        "purple", "pink", "gray", "grey", "cyan", "magenta", "brown",
        "silver", "maroon", "navy", "teal", "olive", "lime", "aqua",
        "fuchsia",
    )
    pattern = re.compile(
        r"(?<![-\w])(" + "|".join(names) + r")(?![-\w])", re.IGNORECASE
    )
    assert not pattern.search(text)


def test_make_ui_demo_generates_from_index(tmp_path, monkeypatch):
    from tests import make_ui_demo

    output = tmp_path / "ui_demo.html"
    monkeypatch.setattr(make_ui_demo, "OUTPUT", output)
    make_ui_demo.main()
    html = output.read_text(encoding="utf-8")
    assert 'href="../expurgo/ui/web/tema.css"' in html
    assert 'href="../expurgo/ui/web/estilo.css"' in html
    assert 'src="../expurgo/ui/web/fotos.js"' in html
    assert 'src="../expurgo/ui/web/app.js"' in html
    assert html.index("fotos.js") < html.index("app.js")
    assert 'src="../tests/ui_demo.js"' in html
    assert html.count('<h2 id="t2">') == 1


def test_photo_tasks_emit_busy_photos_result_busy_in_order(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    cases = [
        ("create", lambda api: api.photo_create("limpia", True, "nota"),
         ("create", "limpia", True, "nota")),
        ("update", lambda api: api.photo_update("limpia"),
         ("update", "limpia")),
        ("delete", lambda api: api.photo_delete("limpia"),
         ("delete", "limpia")),
        ("missing_media", lambda api: api.photo_missing_media("limpia"),
         ("missing_media", "limpia")),
        ("compare", lambda api: api.photo_compare("limpia", "exacta", None),
         ("compare", "limpia", "exacta", None)),
        ("discard_undo", lambda api: api.photo_discard_undo("limpia", "ayer"),
         ("discard_undo", "limpia", "ayer")),
    ]
    for action, invoke, expected_call in cases:
        service = FakeService()
        events = Events()
        api = Api(service, events.emit, FakeDialogs())
        assert invoke(api) == {"started": True}, action
        events.wait_for(_busy_false)
        items = events.snapshot()
        types = [e["type"] for e in items]
        assert types[0] == "busy" and items[0]["value"] is True, action
        assert types.count("busy") == 2, action
        photos = [e for e in items if e["type"] == "photos"]
        assert len(photos) == 1 and photos[0]["action"] == action, action
        assert photos[0]["result"], action
        assert types.index("photos") < len(types) - 1, action
        assert expected_call in service.photos.calls, action


def test_photo_delete_receives_only_title_and_create_arguments(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    events = Events()
    api = Api(service, events.emit, FakeDialogs())
    api.photo_create("Ruta del Agua", False, "nota x")
    events.wait_for(_busy_false)
    assert ("create", "Ruta del Agua", False, "nota x") in service.photos.calls


def test_photo_restore_and_undo_emit_photos_then_analysis(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    for action, invoke, expected in (
        ("restore", lambda api: api.photo_restore("huella"), ("restore", "huella")),
        ("undo", lambda api: api.photo_undo("limpia", "ayer"), ("undo", "limpia", "ayer")),
    ):
        service = FakeService()
        events = Events()
        api = Api(service, events.emit, FakeDialogs())
        assert invoke(api) == {"started": True}
        events.wait_for(_busy_false)
        items = events.snapshot()
        types = [e["type"] for e in items]
        assert types[0] == "busy" and items[0]["value"] is True, action
        assert types[-1] == "busy" and items[-1]["value"] is False, action
        assert "photos" in types and "analysis" in types, action
        assert types.index("photos") < types.index("analysis"), action
        photos_event = next(e for e in items if e["type"] == "photos")
        assert photos_event["action"] == action, action
        assert photos_event["result"], action
        assert service.analyze_calls == 1, action
        assert expected in service.photos.calls, action


def test_purge_cancelled_midway_still_analyzes(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.cancel_purge = True
    events = Events()
    api = Api(service, events.emit, FakeDialogs())
    api.purge("huella")
    events.wait_for(_busy_false)
    items = events.snapshot()
    types = [e["type"] for e in items]
    assert next(e for e in items if e["type"] == "purge")["result"]["cancelled"] is True
    assert "cancelled" not in types
    assert types.index("purge") < types.index("analysis")


@pytest.mark.parametrize(
    "cancelled, text",
    [(True, "purga parcial, cancelada a medias: 3 ficheros"), (False, "purga completada: 3 ficheros")],
)
def test_purge_result_in_log(demo_env, cancelled, text):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """(cancelled) => window.expurgo.onEvent({type: 'purge', result: {
              deleted_files: 3, deleted_mcdb: 0, deleted_bytes: 5, removed_dirs: 0,
              skipped: [], recycled: false, cancelled, elapsed_s: 0.1
            }})""",
            cancelled,
        )
        page.wait_for_function(
            "(text) => document.getElementById('log').textContent.includes(text)",
            arg=text,
            timeout=3000,
        )
        assert ("simula y purga otra vez" in page.locator("#log").inner_text()) is cancelled
        assert not errors, errors
    finally:
        context.close()


def test_photo_restore_cancel_during_recovery_does_not_cancel_analysis(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.photos.cancel_during = "restore"
    events = Events()
    api = Api(service, events.emit, FakeDialogs())
    api.photo_restore("huella")
    events.wait_for(_busy_false)
    types = [e["type"] for e in events.snapshot()]
    assert "photos" in types and "analysis" in types
    assert "cancelled" not in types
    assert types.index("photos") < types.index("analysis")


def test_photo_service_error_in_task_emits_error_and_in_sync_returns_error(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.photos.fail["create"] = ServiceError("No se puede crear.")
    events = Events()
    api = Api(service, events.emit, FakeDialogs())
    assert api.photo_create("x", True, "") == {"started": True}
    events.wait_for(
        lambda items: _busy_false(items)
        and any(e["type"] == "error" for e in items)
    )
    items = events.snapshot()
    error = next(e for e in items if e["type"] == "error")
    assert error["message"] == "No se puede crear."
    assert not any(e["type"] == "photos" for e in items)

    service2 = FakeService()
    service2.photos.fail["overview"] = ServiceError("Archivo ilegible.")
    api2 = Api(service2, Events().emit, FakeDialogs())
    assert api2.photo_overview() == {"error": "Archivo ilegible."}


def test_second_photo_task_rejected_while_one_running(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.photos.block_create = True
    events = Events()
    api = Api(service, events.emit, FakeDialogs())
    assert api.photo_create("x", True, "") == {"started": True}
    assert service.photos.create_started.wait(2.0)
    assert api.photo_update("y") == {"error": "Ya hay una tarea en curso."}
    service.photos.release.set()
    events.wait_for(_busy_false)


def test_photo_choose_archive_dir_cancelled_and_selected(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    dialogs = FakeDialogs()
    api = Api(service, events := Events(), dialogs)
    dialogs.folder = None
    assert api.photo_choose_archive_dir() == {"cancelled": True}
    assert not any(c[0] == "set_archive_dir" for c in service.photos.calls)
    dialogs.folder = r"D:\Archivo"
    result = api.photo_choose_archive_dir()
    assert ("set_archive_dir", r"D:\Archivo") in service.photos.calls
    assert result == {"archive_dir": r"D:\Archivo"}


def test_photo_sync_methods_delegate_arguments(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    api = Api(service, Events().emit, FakeDialogs())
    assert api.photo_set_archive_dir("") == {"archive_dir": ""}
    assert api.photo_set_dirt_limit(7) == {"dirt_limit_gb": 7}
    assert api.photo_set_reference("Foto") == {"reference": "Foto"}
    assert api.photo_detail("Foto") == {"photo": {"title": "Foto"}, "groups": []}
    assert ("set_archive_dir", "") in service.photos.calls
    assert ("set_dirt_limit", 7) in service.photos.calls
    assert ("set_reference", "Foto") in service.photos.calls
    assert ("detail", "Foto") in service.photos.calls


# ──────────────────── demostración con Playwright ────────────────────

ROOT = Path(__file__).resolve().parent.parent
REF_TITLE = "2026.12.20 - Ruta del Agua limpia"
EXPECTED_TEXT = {
    "normal": "suciedad 1,20 GB",
    "pasado": "suciedad 6,10 GB",
    "vacia": "sin foto de referencia",
    "error": "la referencia no se puede leer",
    "premiere": "suciedad 1,20 GB",
    "lenta": "suciedad 1,20 GB",
    "final": "suciedad 1,20 GB",
}


@pytest.fixture(scope="module")
def demo_env():
    from tests import make_ui_demo

    tmp = ROOT / "tmp"
    tmp.mkdir(exist_ok=True)
    html_path = tmp / f"ui_demo_fotos_{os.getpid()}.html"
    index_text = (
        ROOT / "expurgo" / "ui" / "web" / "index.html"
    ).read_text(encoding="utf-8")
    html_path.write_text(make_ui_demo.build_html(index_text), encoding="utf-8")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        try:
            yield {
                "browser": browser,
                "url": html_path.resolve().as_uri(),
            }
        finally:
            browser.close()
            html_path.unlink(missing_ok=True)


def _open_demo(
    env,
    scenario="normal",
    viewport=(1264, 761),
    init_script=None,
    wait_text=None,
):
    context = env["browser"].new_context(
        viewport={"width": viewport[0], "height": viewport[1]}
    )
    if init_script:
        context.add_init_script(init_script)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    page.goto(f"{env['url']}?fotos={scenario}")
    expected = wait_text or EXPECTED_TEXT.get(scenario, "suciedad 1,20 GB")
    page.wait_for_function(
        "(exp) => (document.getElementById('dirtText')?.textContent || '').startsWith(exp)",
        arg=expected,
        timeout=4000,
    )
    page.wait_for_function(
        "() => !document.getElementById('analyzeBtn').textContent.includes('Cancelar')",
        timeout=4000,
    )
    page.wait_for_timeout(60)
    return page, errors, context


def _rect(page, selector):
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector
    return [
        round(box["x"]),
        round(box["y"]),
        round(box["width"]),
        round(box["height"]),
    ]


def _layout_problems(page):
    return page.evaluate(
        """() => {
      const problems = [];
      const overlaps = (a, b) =>
        a.left < b.right - 1 && b.left < a.right - 1 &&
        a.top < b.bottom - 1 && b.top < a.bottom - 1;
      const vw = window.innerWidth, vh = window.innerHeight;
      const inside = (r, w, h) =>
        r.left >= -1 && r.top >= -1 && r.right <= w + 1 && r.bottom <= h + 1;
      const mainPanels = [
        ...document.querySelectorAll('.top, .source, .balance, .main .panel, .status')
      ].filter((el) => el.getClientRects().length);
      for (const panel of mainPanels) {
        const r = panel.getBoundingClientRect();
        if (!inside(r, vw, vh)) problems.push(['fuera', panel.className]);
      }
      for (let i = 0; i < mainPanels.length; i++) {
        for (let j = i + 1; j < mainPanels.length; j++) {
          if (overlaps(mainPanels[i].getBoundingClientRect(), mainPanels[j].getBoundingClientRect())) {
            problems.push(['solape', mainPanels[i].className, mainPanels[j].className]);
          }
        }
      }
      const view = document.getElementById('photosView');
      if (view && !view.hidden) {
        const panels = [...view.querySelectorAll('.panel')].filter((p) => p.getClientRects().length);
        for (const panel of panels) {
          const r = panel.getBoundingClientRect();
          if (!inside(r, vw, vh)) problems.push(['vista-fuera', panel.getAttribute('aria-labelledby')]);
        }
        for (let i = 0; i < panels.length; i++) {
          for (let j = i + 1; j < panels.length; j++) {
            if (overlaps(panels[i].getBoundingClientRect(), panels[j].getBoundingClientRect())) {
              problems.push(['vista-solape', panels[i].getAttribute('aria-labelledby'), panels[j].getAttribute('aria-labelledby')]);
            }
          }
        }
        for (const el of view.querySelectorAll('button,input,select,textarea,[tabindex]')) {
          if (!el.getClientRects().length || el.hidden) continue;
          const panel = el.closest('.panel');
          if (!panel) continue;
          const pr = panel.getBoundingClientRect();
          const clip = el.closest('.ph-scroll');
          if (clip) {
            const cr = clip.getBoundingClientRect();
            if (cr.left < pr.left - 1 || cr.right > pr.right + 1 || cr.top < pr.top - 1 || cr.bottom > pr.bottom + 1) {
              problems.push(['scroll-fuera', clip.id || el.id || el.tagName]);
            }
            continue;
          }
          const r = el.getBoundingClientRect();
          if (r.left < pr.left - 1 || r.right > pr.right + 1 || r.top < pr.top - 1 || r.bottom > pr.bottom + 1) {
            problems.push(['control-fuera', el.id || el.tagName]);
          }
        }
      }
      return problems;
    }"""
    )


def _view_panel_rects(page):
    return {
        n: _rect(page, f'.panel[aria-labelledby="t{n}"]')
        for n in (7, 8, 9, 10)
    }


VIEW_RECTS = {
    (1264, 761): {
        7: [24, 24, 1216, 54],
        8: [24, 102, 554, 463],
        9: [602, 102, 638, 569],
        10: [24, 589, 554, 82],
    },
    (1084, 661): {
        7: [24, 24, 1036, 54],
        8: [24, 90, 476, 399],
        9: [512, 90, 548, 493],
        10: [24, 501, 476, 82],
    },
}


def _close(a, b, tolerance=1):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def test_demo_layout_in_four_sizes_and_all_views(demo_env):
    viewports = [(1280, 800), (1264, 761), (1100, 700), (1084, 661)]
    tmp = ROOT / "tmp"
    shots: list[Path] = []

    def shot(page, name, w, h):
        path = tmp / f"ui_fotos_{name}_{w}x{h}_{os.getpid()}.png"
        page.screenshot(path=str(path))
        shots.append(path)

    try:
        for width, height in viewports:
            page, errors, context = _open_demo(
                demo_env, "normal", (width, height)
            )
            try:
                shot(page, "principal", width, height)
                assert not errors, errors
                assert not _layout_problems(page)

                page.click("#photosBtn")
                page.wait_for_selector("#paneDetail:not([hidden])")
                page.wait_for_function(
                    "document.querySelectorAll('#detailGroups .ph-row.ph-group:not(.head)').length > 0",
                    timeout=3000,
                )
                shot(page, "detalle", width, height)
                assert not errors, errors
                assert not _layout_problems(page)
                if (width, height) in VIEW_RECTS:
                    view_rects = _view_panel_rects(page)
                    for n, rect in VIEW_RECTS[(width, height)].items():
                        assert _close(view_rects[n], rect), (
                            width,
                            height,
                            n,
                            view_rects[n],
                            rect,
                        )
                    photos_rect = _rect(page, "#photosView")
                    expected_page = (
                        [0, 0, 1264, 733]
                        if (width, height) == (1264, 761)
                        else [0, 0, 1084, 633]
                    )
                    assert _close(photos_rect, expected_page), photos_rect

                page.click("#newPhotoBtn")
                page.wait_for_selector("#paneNew:not([hidden])")
                shot(page, "nueva", width, height)
                assert not errors, errors
                assert not _layout_problems(page)
                page.click("#paneNew [data-back]")
                page.wait_for_selector("#paneDetail:not([hidden])")

                page.click("#recoverBtn")
                page.wait_for_selector("#paneMode:not([hidden])")
                shot(page, "paso1", width, height)
                assert not errors, errors
                assert not _layout_problems(page)

                page.click("#compareBtn")
                page.wait_for_selector("#paneDiff:not([hidden])")
                shot(page, "paso2", width, height)
                assert not errors, errors
                assert not _layout_problems(page)
                page.click("#diffBackBtn")
                page.wait_for_selector("#paneMode:not([hidden])")
                page.click("#paneMode [data-back]")
                page.wait_for_selector("#paneDetail:not([hidden])")

                page.click("#mediaBtn")
                page.wait_for_selector("#paneMedia:not([hidden])")
                shot(page, "medios", width, height)
                assert not errors, errors
                assert not _layout_problems(page)
            finally:
                context.close()

            page, errors, context = _open_demo(
                demo_env, "vacia", (width, height)
            )
            try:
                page.click("#photosBtn")
                page.wait_for_selector("#paneEmpty:not([hidden])")
                page.wait_for_selector("#photosEmpty:not([hidden])")
                shot(page, "sinfotos", width, height)
                assert not errors, errors
                assert not _layout_problems(page)
            finally:
                context.close()
    finally:
        for path in shots:
            path.unlink(missing_ok=True)


def test_meter_seven_cases(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        assert page.locator("#dirt").get_attribute("class") == "dirt ok"
        assert page.locator("#dirtText").inner_text() == "suciedad 1,20 GB · límite 5 GB"
        assert page.locator("#dirtBar").is_visible()
        assert page.locator("#dirt").get_attribute("title") == (
            "1.204 ficheros no están en «2026.12.20 - Ruta del Agua limpia» (1,20 GB). "
            "Faltan 12 ficheros de la foto (3,00 MB)."
        )
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.fill("#dirtLimit", "0")
        page.dispatch_event("#dirtLimit", "change")
        page.wait_for_function(
            "document.getElementById('dirtText').textContent === 'suciedad 1,20 GB · sin límite'"
        )
        assert page.locator("#dirt").get_attribute("class") == "dirt ok"
        assert page.locator("#dirtBar").is_hidden()

        page.evaluate(
            """() => window.expurgo.onEvent({
              type: 'analysis',
              view: {
                inventory: {mcdb: 0, unreadable: 0, files: 0, project_dbs: 0, elapsed_s: 0},
                plan: {keep_bytes: 0, purge_bytes: 0, total_bytes: 0, orphan_mcdb: 0,
                       delete_files_count: 0, delete_mcdb_count: 0, fingerprint: 'x',
                       peak_days: [], rows: []},
                warnings: [], apps: [], dirt: null
              }
            })"""
        )
        page.wait_for_function(
            "document.getElementById('dirtText').textContent === 'suciedad: analiza para medirla'"
        )
        assert page.locator("#dirt").get_attribute("class") == "dirt"
        assert page.locator("#dirtBar").is_hidden()
        page.evaluate(
            """() => window.expurgo.onEvent({
              type: 'analysis',
              view: {
                inventory: {mcdb: 0, unreadable: 0, files: 0, project_dbs: 0, elapsed_s: 0},
                plan: {keep_bytes: 0, purge_bytes: 0, total_bytes: 0, orphan_mcdb: 0,
                       delete_files_count: 0, delete_mcdb_count: 0, fingerprint: 'x',
                       peak_days: [], rows: []},
                warnings: [], apps: [],
                dirt: {reference: 'otra foto', extra_files: 1, extra_bytes: 1,
                       missing_files: 0, missing_bytes: 0, over_limit: false}
              }
            })"""
        )
        page.wait_for_function(
            "document.getElementById('dirtText').textContent === 'suciedad: analiza para medirla'"
        )
        assert page.locator("#dirt").get_attribute("class") == "dirt"
        assert page.locator("#dirtBar").is_hidden()
        assert not errors, errors
    finally:
        context.close()

    page, errors, context = _open_demo(demo_env, "pasado")
    try:
        assert page.locator("#dirtText").inner_text() == "suciedad 6,10 GB · pasa de 5 GB"
        assert page.locator("#dirt").get_attribute("class") == "dirt over"
        assert page.locator("#dirtBar").is_visible()
        assert not errors, errors
    finally:
        context.close()

    page, errors, context = _open_demo(demo_env, "vacia")
    try:
        assert page.locator("#dirtText").inner_text() == "sin foto de referencia"
        assert page.locator("#dirt").get_attribute("class") == "dirt"
        assert page.locator("#dirtBar").is_hidden()
        assert not errors, errors
    finally:
        context.close()

    page, errors, context = _open_demo(demo_env, "error")
    try:
        assert page.locator("#dirtText").inner_text() == "la referencia no se puede leer"
        assert page.locator("#dirt").get_attribute("class") == "dirt error"
        assert page.locator("#dirtBar").is_hidden()
        assert not errors, errors
    finally:
        context.close()

    script = """
      Object.defineProperty(window, 'pywebview', {
        configurable: true,
        get() { return window.__pw; },
        set(value) {
          value.api.photo_overview = () => new Promise(() => {});
          window.__pw = value;
        }
      });
    """
    context = demo_env["browser"].new_context(
        viewport={"width": 1264, "height": 761}
    )
    context.add_init_script(script)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(f"{demo_env['url']}?fotos=normal")
    page.wait_for_function(
        "document.getElementById('analyzeBtn') && !document.getElementById('analyzeBtn').textContent.includes('Cancelar')",
        timeout=4000,
    )
    page.wait_for_timeout(120)
    try:
        assert page.locator("#dirtText").inner_text() == "suciedad: sin medir"
        assert page.locator("#dirt").get_attribute("class") == "dirt"
        assert page.locator("#dirtBar").is_hidden()
        assert not errors, errors
    finally:
        context.close()


def test_clean_button_compares_without_restoring(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#cleanBtn")
        page.wait_for_selector("#paneDiff:not([hidden])", timeout=3000)
        calls = page.evaluate("window.demoCalls")
        assert ["photo_compare", REF_TITLE, "exacta", None] in calls, calls
        assert not any(call[0] == "photo_restore" for call in calls)
        assert page.locator("#paneDiff").is_visible()
        assert page.locator("#diffTitle").inner_text() == f"Recuperar «{REF_TITLE}»"
        assert page.locator("#modeTitle").count() == 1
        assert not errors, errors
    finally:
        context.close()


def test_double_press_arm_and_timeout(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.clock.install()
        page.click("#cleanBtn")
        page.clock.run_for(900)
        page.wait_for_selector("#paneDiff:not([hidden])", timeout=2000)
        page.locator("#restoreBtn").focus()
        calls = page.evaluate("window.demoCalls")
        assert not any(c[0] == "photo_restore" for c in calls)
        assert page.locator("#restoreBtn").inner_text() == "Recuperar"

        page.click("#restoreBtn")
        label = "Confirmar: quitar 1,20 GB y traer 340,00 MB"
        assert page.locator("#restoreBtn").inner_text() == label
        assert page.locator("#photosLive").inner_text() == label
        calls = page.evaluate("window.demoCalls")
        assert not any(c[0] == "photo_restore" for c in calls)
        page.locator("#restoreBtn").focus()
        for key in ("Enter", " "):
            # La primera pulsación con repetición no debe confirmar.
            page.keyboard.press("Escape")
            assert page.locator("#restoreBtn").inner_text() == "Recuperar"
            for _ in range(4):
                page.keyboard.down(key)
            page.keyboard.up(key)
            assert page.locator("#restoreBtn").inner_text() == label
        assert not any(
            c[0] == "photo_restore" for c in page.evaluate("window.demoCalls")
        )

        page.clock.fast_forward(5100)
        assert page.locator("#restoreBtn").inner_text() == "Recuperar"

        page.click("#restoreBtn")
        page.clock.fast_forward(650)
        page.click("#restoreBtn")
        page.clock.run_for(600)
        calls = page.evaluate("window.demoCalls")
        restores = [c for c in calls if c[0] == "photo_restore"]
        assert restores == [["photo_restore", "demo-fp"]], restores
        assert "Recuperada:" in page.locator("#photosMsg").inner_text()
        assert not errors, errors
    finally:
        context.close()


def test_double_press_delete_and_discard(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_function(
            "document.querySelectorAll('#detailGroups .ph-row.ph-group:not(.head)').length > 0",
            timeout=3000,
        )
        page.clock.install()
        page.click("#deleteBtn")
        assert page.locator("#deleteBtn").inner_text() == "Confirmar borrado de 11,54 GB"
        assert page.locator("#photosLive").inner_text() == "Confirmar borrado de 11,54 GB"
        assert not any(
            c[0] == "photo_delete" for c in page.evaluate("window.demoCalls")
        )
        page.clock.fast_forward(5100)
        assert page.locator("#deleteBtn").inner_text() == "Borrar foto"
        page.click("#deleteBtn")
        page.clock.fast_forward(650)
        page.click("#deleteBtn")
        page.clock.run_for(400)
        calls = page.evaluate("window.demoCalls")
        deletes = [c for c in calls if c[0] == "photo_delete"]
        assert deletes == [["photo_delete", REF_TITLE]], deletes
        assert page.locator("#photosMsg").inner_text() == f"Foto borrada: {REF_TITLE}"
        assert page.locator(".ph-photo").count() == 3
        assert not errors, errors
    finally:
        context.close()

    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.clock.install()
        page.click("#discardBtn")
        assert page.locator("#discardBtn").inner_text() == "Confirmar: ya no se podrá deshacer"
        assert not any(
            c[0] == "photo_discard_undo"
            for c in page.evaluate("window.demoCalls")
        )
        page.clock.fast_forward(5100)
        assert page.locator("#discardBtn").inner_text() == "Liberar espacio"
        page.click("#discardBtn")
        page.clock.fast_forward(650)
        page.click("#discardBtn")
        page.clock.run_for(400)
        calls = page.evaluate("window.demoCalls")
        discards = [c for c in calls if c[0] == "photo_discard_undo"]
        assert len(discards) == 1 and len(discards[0]) == 3 and all(discards[0]), discards
        assert page.locator("#photosMsg").inner_text() == "Espacio liberado: 1,20 GB"
        assert not errors, errors
    finally:
        context.close()

    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.click("#photo-2")
        page.wait_for_function(
            "document.getElementById('detailWhy').textContent.includes('foto.json no se puede leer')"
        )
        assert page.locator("#updateBtn").is_hidden()
        assert page.locator("#recoverBtn").is_hidden()
        assert page.locator("#deleteBtn").is_visible()
        page.clock.install()
        page.click("#deleteBtn")
        assert page.locator("#deleteBtn").inner_text() == "Confirmar borrado"
        assert not errors, errors
    finally:
        context.close()


def test_view_traps_keys_tab_and_returns_focus(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.mainCalls = [];
              for (const name of ['analyze','cancel','set_keep','simulate','purge',
                'choose_cache_dir','set_cache_dir','add_project','add_project_folder',
                'remove_project','set_options']) {
                const api = window.pywebview.api;
                const original = api[name];
                api[name] = (...args) => {
                  window.mainCalls.push([name, ...args]);
                  return original.apply(api, args);
                };
              }
            }"""
        )
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        assert page.locator("#mainKeys").is_hidden()
        assert page.locator("#photoKeys").is_visible()
        assert page.evaluate("document.activeElement.id") == "photoList"
        assert page.locator("#photoList").get_attribute("aria-activedescendant") == "photo-0"
        for key in ["a", "s", "p", "c", "f", " ", "ArrowDown", "ArrowUp"]:
            page.keyboard.press(key)
        page.wait_for_timeout(80)
        assert page.evaluate("window.mainCalls") == []
        assert page.locator("#photoList").get_attribute("aria-activedescendant") == "photo-0"

        page.locator("#photoList").focus()
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(250)
        assert page.locator("#photoList").get_attribute("aria-activedescendant") == "photo-1"
        assert page.locator("#photo-1").get_attribute("aria-selected") == "true"
        page.keyboard.press("End")
        page.wait_for_timeout(250)
        assert page.locator("#photoList").get_attribute("aria-activedescendant") == "photo-3"
        page.keyboard.press("Home")
        page.wait_for_timeout(250)
        assert page.locator("#photoList").get_attribute("aria-activedescendant") == "photo-0"

        for _ in range(40):
            page.keyboard.press("Tab")
            assert page.evaluate(
                "document.getElementById('photosView').contains(document.activeElement)"
            )
        page.keyboard.press("Escape")
        page.wait_for_timeout(80)
        assert page.locator("#photosView").is_hidden()
        assert page.evaluate("document.activeElement.id") == "photosBtn"
        assert page.locator("#mainKeys").is_visible()
        assert page.locator("#photoKeys").is_hidden()
        assert not errors, errors
    finally:
        context.close()


def test_premiere_blocks_create_update_restore_undo_only(demo_env):
    page, errors, context = _open_demo(demo_env, "premiere")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        assert page.locator("#recoverBtn").is_enabled()
        assert page.locator("#updateBtn").is_disabled()
        assert page.locator("#mediaBtn").is_enabled()
        assert page.locator("#deleteBtn").is_enabled()
        assert page.locator("#detailWhy").inner_text() == (
            "Cierra Premiere Pro para actualizar: usa la caché."
        )
        assert page.locator("#undoBtn").is_disabled()
        assert page.locator("#undoWhy").inner_text() == (
            "Cierra Premiere Pro para deshacer: usa la caché."
        )

        page.click("#newPhotoBtn")
        page.wait_for_selector("#paneNew:not([hidden])")
        assert page.locator("#createBtn").is_disabled()
        assert page.locator("#newWhy").inner_text() == (
            "Cierra Premiere Pro para crear la foto: usa la caché."
        )
        page.click("#paneNew [data-back]")
        page.wait_for_selector("#paneDetail:not([hidden])")

        page.click("#recoverBtn")
        page.wait_for_selector("#paneMode:not([hidden])")
        assert page.locator("#compareBtn").is_enabled()
        page.click("#compareBtn")
        page.wait_for_selector("#paneDiff:not([hidden])")
        assert page.locator("#restoreBtn").is_disabled()
        assert page.locator("#diffWhy").inner_text() == (
            "Cierra Premiere Pro para recuperar: usa la caché."
        )
        assert not errors, errors
    finally:
        context.close()


def test_without_analysis_blocks_create_update_and_keep_mode(demo_env):
    script = """
      Object.defineProperty(window, 'pywebview', {
        configurable: true,
        get() { return window.__pw; },
        set(value) {
          value.api.analyze = () => {
            setTimeout(() => {
              if (window.expurgo) window.expurgo.onEvent({type: 'busy', value: false});
            }, 30);
            return Promise.resolve({started: true});
          };
          window.__pw = value;
        }
      });
    """
    context = demo_env["browser"].new_context(
        viewport={"width": 1264, "height": 761}
    )
    context.add_init_script(script)
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: errors.append(msg.text) if msg.type == "error" else None,
    )
    page.goto(f"{demo_env['url']}?fotos=normal")
    page.wait_for_function(
        "(document.getElementById('dirtText')?.textContent || '') === 'suciedad: analiza para medirla'",
        timeout=4000,
    )
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        assert page.locator("#updateBtn").is_disabled()
        assert page.locator("#detailWhy").inner_text() == (
            "Analiza la caché en la pantalla principal para actualizar."
        )
        page.click("#newPhotoBtn")
        page.wait_for_selector("#paneNew:not([hidden])")
        assert page.locator("#createBtn").is_disabled()
        assert page.locator("#newWhy").inner_text() == (
            "Analiza la caché en la pantalla principal para crear la foto."
        )
        assert page.locator("#newClean").is_disabled()
        assert page.locator("#newFull").is_checked()
        page.click("#paneNew [data-back]")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.click("#recoverBtn")
        page.wait_for_selector("#paneMode:not([hidden])")
        assert page.locator("#modeKeep").is_disabled()
        assert page.locator("#modeKeepHelp").inner_text() == (
            "Necesita un análisis: pulsa Analizar en la pantalla principal."
        )
        assert not errors, errors
    finally:
        context.close()


@pytest.mark.parametrize(
    ("button", "call_name"),
    [("#deleteBtn", "photo_delete"), ("#discardBtn", "photo_discard_undo")],
)
def test_premiere_allows_double_press_delete_and_discard(
    demo_env, button, call_name
):
    page, errors, context = _open_demo(demo_env, "premiere")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.click(button)
        assert page.locator(button).inner_text().startswith("Confirmar")
        page.wait_for_timeout(650)
        page.click(button)
        page.wait_for_function(
            "(name) => window.demoCalls.some((c) => c[0] === name)",
            arg=call_name,
            timeout=3000,
        )
        assert not errors, errors
    finally:
        context.close()


def test_compare_is_discarded_if_selection_changes(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.click("#recoverBtn")
        page.evaluate(
            """() => {
              document.getElementById('compareBtn').click();
              document.getElementById('photo-1').click();
            }"""
        )
        page.wait_for_function(
            "document.getElementById('photosMsg').textContent.startsWith('Comparación')",
            timeout=3000,
        )
        assert page.locator("#photosMsg").inner_text().startswith(
            "Comparación descartada"
        )
        assert page.locator("#paneDiff").is_hidden()
        assert page.locator("#paneDetail").is_visible()
        assert not errors, errors
    finally:
        context.close()


def test_update_reference_invalidates_meter(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.click("#updateBtn")
        page.wait_for_function(
            "document.getElementById('photosMsg').textContent.startsWith('Foto actualizada')",
            timeout=3000,
        )
        assert (
            page.locator("#dirtText").text_content()
            == "suciedad: analiza para medirla"
        )
        assert not errors, errors
    finally:
        context.close()


def test_slow_task_shows_percentage_and_cancels(demo_env):
    page, errors, context = _open_demo(demo_env, "lenta")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.click("#recoverBtn")
        page.wait_for_selector("#paneMode:not([hidden])")
        page.click("#compareBtn")
        page.wait_for_function(
            "document.getElementById('photosMsg').textContent.includes('42 %')",
            timeout=3000,
        )
        text = page.locator("#photosMsg").inner_text()
        assert text == "comparando · 42 %", text
        assert "ficheros" not in text and "fichas" not in text
        assert page.locator("#photosBar").is_visible()
        assert page.locator("#photosCancelBtn").is_visible()
        page.click("#photosCancelBtn")
        page.wait_for_function("window.demoCancelCalls === 1", timeout=3000)
        page.wait_for_function(
            "document.getElementById('photosBar').hidden", timeout=3000
        )
        assert page.locator("#photosCancelBtn").is_hidden()
        assert not errors, errors
    finally:
        context.close()


def test_final_restore_cannot_be_cancelled(demo_env):
    page, errors, context = _open_demo(demo_env, "final")
    try:
        page.click("#cleanBtn")
        page.wait_for_selector("#paneDiff:not([hidden])", timeout=3000)
        page.click("#restoreBtn")
        page.wait_for_timeout(650)
        page.click("#restoreBtn")
        page.wait_for_function(
            "document.getElementById('photosMsg').textContent === 'colocando los ficheros · ya no se puede cancelar'",
            timeout=3000,
        )
        assert page.locator("#photosCancelBtn").is_visible()
        assert page.locator("#photosCancelBtn").get_attribute("aria-disabled") == "true"
        page.evaluate("document.getElementById('photosCancelBtn').click()")
        page.wait_for_timeout(120)
        assert page.evaluate("window.demoCancelCalls") == 0
        assert page.locator("#photosBar").is_visible()
        assert not errors, errors
    finally:
        context.close()


def test_busy_false_before_promise_resolves_leaves_ui_free(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.evaluate(
            """() => {
              window.pywebview.api.photo_update = () => new Promise((resolve) => {
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: true}), 10);
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: false}), 40);
                setTimeout(() => resolve({started: true}), 180);
              });
            }"""
        )
        page.click("#updateBtn")
        page.wait_for_timeout(320)
        assert page.locator("#photosBar").is_hidden()
        assert page.locator("#photosCancelBtn").is_hidden()
        assert page.locator("#updateBtn").is_enabled()
        assert page.locator("#detailWhy").inner_text() == ""
        assert not errors, errors
    finally:
        context.close()


def _api_with_apps(apps, writing):
    service = FakeService()
    service.apps_value = apps
    service.writing_value = writing
    return Api(service, Events().emit, FakeDialogs())


def test_adobe_apps_reports_writing_only_with_apps_open():
    premiere = ["Adobe Premiere Pro.exe"]
    assert _api_with_apps(premiere, True).adobe_apps() == {
        "apps": premiere, "writing": True, "writing_error": "",
    }
    assert _api_with_apps([], True).adobe_apps()["writing"] is False


def test_adobe_apps_survives_writing_check_failure():
    premiere = ["Adobe Premiere Pro.exe"]
    result = _api_with_apps(premiere, ServiceError("sin acceso")).adobe_apps()
    assert result == {"apps": premiere, "writing": False, "writing_error": "sin acceso"}


@pytest.mark.parametrize(
    "scenario, lit, texts",
    [
        ("normal", [False, False], ["Premiere cerrado", "sin escribir caché"]),
        ("premiere", [True, False], ["Premiere abierto", "sin escribir caché"]),
        ("escribiendo", [True, True], ["Premiere abierto", "escribiendo caché"]),
    ],
)
def test_lamps(demo_env, scenario, lit, texts):
    page, errors, context = _open_demo(demo_env, scenario)
    try:
        lamps = [page.locator("#appsLamp"), page.locator("#writingLamp")]
        page.wait_for_function(
            "(text) => document.getElementById('writingLamp').textContent === text",
            arg=texts[1],
            timeout=3000,
        )
        assert [lamp.inner_text() for lamp in lamps] == texts
        assert ["on" in lamp.get_attribute("class").split() for lamp in lamps] == lit
        assert not errors, errors
    finally:
        context.close()


def test_lamps_fit_at_minimum_width(demo_env):
    page, errors, context = _open_demo(demo_env, "escribiendo", viewport=(1084, 661))
    try:
        page.wait_for_selector("#writingLamp.on")
        assert page.evaluate(
            """() => {
              const bar = document.querySelector('.status');
              const lamp = document.getElementById('writingLamp').getBoundingClientRect();
              return bar.scrollWidth <= bar.clientWidth && lamp.right <= bar.getBoundingClientRect().right;
            }"""
        )
        assert not errors, errors
    finally:
        context.close()


def test_lamps_follow_apps_during_a_task(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.expurgo.onEvent({type: 'busy', value: true});
              window.pywebview.api.adobe_apps = () => Promise.resolve({
                apps: ['Adobe Premiere Pro.exe', 'Adobe Media Encoder.exe'],
                writing: true, writing_error: ''
              });
            }"""
        )
        page.wait_for_selector("#writingLamp.on", timeout=7000)
        assert page.locator("#appsLamp").inner_text() == "Premiere + Media Encoder abierto"
        assert not errors, errors
    finally:
        context.close()


def _visible_groups(page):
    return page.evaluate(
        """() => {
          const groups = [];
          let current = null;
          for (const el of document.querySelectorAll('#rows > .row')) {
            if (el.classList.contains('group')) {
              const name = (el.querySelector('.name').childNodes[0].textContent || '').trim();
              current = { name, labels: [] };
              groups.push(current);
            } else if (current) {
              const label = el.querySelector('.name .label');
              current.labels.push(
                label ? label.textContent : el.querySelector('.name').textContent.trim()
              );
            }
          }
          return groups;
        }"""
    )


def _group_labels(groups, name):
    return next(group["labels"] for group in groups if group["name"] == name)


def test_demo_sort_por_tamano_tres_estados_y_cambio_de_columna(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        original = _visible_groups(page)
        assert _group_labels(original, "ANUNCIOS") == [
            "SPOT 2024",
            "spot version larga",
            "SPOT TIENDA",
            "SPOT ANTIGUO",
        ]

        size_btn = page.locator('.colhead .sort[data-sort="bytes"]')
        size_btn.click()
        assert size_btn.locator(".arrow").text_content() == "▲"
        label = size_btn.get_attribute("aria-label")
        assert "tamaño" in label and "ascendente" in label
        assert _group_labels(_visible_groups(page), "ANUNCIOS") == [
            "SPOT ANTIGUO",
            "spot version larga",
            "SPOT TIENDA",
            "SPOT 2024",
        ]
        assert not page.evaluate(
            "document.activeElement && document.activeElement.classList.contains('sort')"
        )

        size_btn.click()
        assert size_btn.locator(".arrow").text_content() == "▼"
        assert _group_labels(_visible_groups(page), "ANUNCIOS") == [
            "SPOT 2024",
            "SPOT TIENDA",
            "spot version larga",
            "SPOT ANTIGUO",
        ]

        size_btn.click()
        assert size_btn.locator(".arrow").text_content() == ""
        assert _visible_groups(page) == original

        page.locator('.colhead .sort[data-sort="bytes"]').click()
        page.locator('.colhead .sort[data-sort="updated"]').click()
        updated_btn = page.locator('.colhead .sort[data-sort="updated"]')
        assert updated_btn.locator(".arrow").text_content() == "▲"

        page.locator('.colhead .sort[data-sort="keep"]').click()
        keep_btn = page.locator('.colhead .sort[data-sort="keep"]')
        assert keep_btn.locator(".arrow").text_content() == "▲"
        labels = _group_labels(_visible_groups(page), "DOCUMENTALES / RUTA DEL AGUA")
        assert labels[:2] == ["DESCARTES", "_MONTAJE"]
        assert not errors, errors
    finally:
        context.close()


def test_demo_sort_actualizado_sin_fecha_al_final_y_especiales_ultimo(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        updated_btn = page.locator('.colhead .sort[data-sort="updated"]')
        updated_btn.click()
        groups = _visible_groups(page)
        assert groups[-1]["name"] == "Especiales"
        assert _group_labels(groups, "ANUNCIOS") == [
            "SPOT TIENDA",
            "spot version larga",
            "SPOT 2024",
            "SPOT ANTIGUO",
        ]

        updated_btn.click()
        groups = _visible_groups(page)
        assert groups[-1]["name"] == "Especiales"
        assert _group_labels(groups, "ANUNCIOS") == [
            "SPOT 2024",
            "spot version larga",
            "SPOT TIENDA",
            "SPOT ANTIGUO",
        ]

        page.locator('.colhead .sort[data-sort="bytes"]').click()
        page.locator('.colhead .sort[data-sort="bytes"]').click()
        assert _visible_groups(page)[-1]["name"] == "Especiales"
        assert not errors, errors
    finally:
        context.close()


def test_demo_con_orden_activo_casilla_marca_esa_fila_y_flecha_sigue_visible(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.keepCalls = [];
              const api = window.pywebview.api;
              const original = api.set_keep;
              api.set_keep = (changes) => {
                window.keepCalls.push(changes);
                return original.call(api, changes);
              };
            }"""
        )
        page.locator('.colhead .sort[data-sort="bytes"]').click()
        labels = page.evaluate(
            "() => [...document.querySelectorAll('#rows .row.item .name .label')].map((el) => el.textContent)"
        )
        assert len(labels) >= 3
        target, following = labels[1], labels[2]
        before_checked = page.evaluate(
            "() => [...document.querySelectorAll('#rows .row.item')].map((el) => el.querySelector('input').checked)"
        )
        page.locator("#rows .row.item").nth(1).locator(".box").click()

        calls = page.evaluate("window.keepCalls")
        assert len(calls) == 1 and len(calls[0]) == 1, calls
        assert page.locator("#rows .row.cursor .label").text_content() == target
        after_checked = page.evaluate(
            "() => [...document.querySelectorAll('#rows .row.item')].map((el) => el.querySelector('input').checked)"
        )
        assert after_checked[1] != before_checked[1]
        assert after_checked[:1] + after_checked[2:] == before_checked[:1] + before_checked[2:]

        page.keyboard.press("ArrowDown")
        assert page.locator("#rows .row.cursor .label").text_content() == following
        assert not errors, errors
    finally:
        context.close()


def test_demo_fecha_actualizado_formato_local(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        data = page.evaluate(
            """() => {
              const rows = [...document.querySelectorAll('#rows .row.item')];
              const find = (label) => rows.find(
                (el) => el.querySelector('.name .label')?.textContent === label
              );
              const group = [...document.querySelectorAll('#rows .row.group')].find(
                (el) => el.querySelector('.name').childNodes[0].textContent.trim() === 'ANUNCIOS'
              );
              return {
                nac: find('NACIMIENTO').querySelector('.when').title,
                missing: find('SPOT ANTIGUO').querySelector('.when').title,
                group: group.querySelector('.when').title,
              };
            }"""
        )
        assert data == {
            "nac": "26.12.23 13:55:07",
            "missing": "—",
            "group": "26.12.12 17:05:49",
        }
        assert page.locator("#rows .row.item .when").first.inner_text() == "26.12.23"
        assert not errors, errors
    finally:
        context.close()


def test_demo_orden_se_mantiene_tras_analysis(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        size_btn = page.locator('.colhead .sort[data-sort="bytes"]')
        size_btn.click()
        size_btn.click()
        before = _visible_groups(page)
        log_before = page.evaluate(
            "(document.getElementById('log').textContent.match(/análisis terminado/g) || []).length"
        )
        page.evaluate("() => window.pywebview.api.analyze()")
        page.wait_for_function(
            "(n) => ((document.getElementById('log').textContent.match(/análisis terminado/g) || []).length) > n",
            arg=log_before,
            timeout=3000,
        )
        page.wait_for_timeout(30)
        assert _visible_groups(page) == before
        assert not errors, errors
    finally:
        context.close()


@pytest.mark.parametrize("viewport", [(1084, 661), (1264, 761)])
def test_demo_cabecera_y_fecha_no_se_recortan(demo_env, viewport):
    page, errors, context = _open_demo(demo_env, "normal", viewport)
    try:
        page.locator('.colhead .sort[data-sort="updated"]').click()
        overflow = page.evaluate(
            """() => {
              const bad = [];
              for (const el of document.querySelectorAll('.colhead .sort, #rows .when')) {
                if (el.scrollWidth > el.clientWidth) {
                  bad.push([el.className, el.textContent.trim(), el.scrollWidth, el.clientWidth]);
                }
              }
              return bad;
            }"""
        )
        assert overflow == []
        assert not errors, errors
    finally:
        context.close()


def _show_rows(page, rows, last_purge=None):
    """Muestra un análisis con filas (grupo, nombre, bytes, medios, fecha, estado)."""
    page.evaluate(
        """([rows, lastPurge]) => window.expurgo.onEvent({
          type: 'analysis',
          view: {
            inventory: {mcdb: 0, unreadable: 0, files: 0, project_dbs: 0, elapsed_s: 0},
            plan: {
              keep_bytes: 0, purge_bytes: 0, total_bytes: 0, orphan_mcdb: 0,
              delete_files_count: 0, delete_mcdb_count: 0, fingerprint: 'x', peak_days: [],
              rows: rows.map(([group, label, bytes, media, updated, status]) => ({
                kind: group === 'Especiales' ? 'orphans' : 'project', key: group + label,
                label, group, bytes, media_count: media, updated, status,
                keep: status === 'keep', note: ''
              }))
            },
            warnings: [], apps: [], dirt: null,
            state: {analyzed: true, last_purge: lastPurge}
          }
        })""",
        [rows, last_purge],
    )


SORT_ROWS = [
    ("Beta", "Toma 10", 30, 5, 300, "keep"),
    ("Beta", "toma 2", 10, 5, 100, "purge"),
    ("Sin fecha", "Vacio", 0, 0, 0, "missing"),
    ("Alfa", "Uno", 20, 9, 200, "purge"),
    ("Alfa", "Dos", 40, 1, 0, "purge"),
    ("Especiales", "Huérfanas", 99, 99, 999, "always"),
]


@pytest.mark.parametrize(
    "column, clicks, expected",
    [
        ("bytes", 1, ["Sin fecha: Vacio", "Beta: toma 2, Toma 10", "Alfa: Uno, Dos"]),
        ("bytes", 2, ["Alfa: Dos, Uno", "Beta: Toma 10, toma 2", "Sin fecha: Vacio"]),
        ("bytes", 3, ["Beta: Toma 10, toma 2", "Sin fecha: Vacio", "Alfa: Uno, Dos"]),
        ("bar", 2, ["Alfa: Dos, Uno", "Beta: Toma 10, toma 2", "Sin fecha: Vacio"]),
        ("label", 1, ["Alfa: Dos, Uno", "Beta: toma 2, Toma 10", "Sin fecha: Vacio"]),
        ("label", 2, ["Sin fecha: Vacio", "Beta: Toma 10, toma 2", "Alfa: Uno, Dos"]),
        ("updated", 1, ["Beta: toma 2, Toma 10", "Alfa: Uno, Dos", "Sin fecha: Vacio"]),
        ("updated", 2, ["Beta: Toma 10, toma 2", "Alfa: Uno, Dos", "Sin fecha: Vacio"]),
        ("media", 2, ["Alfa: Uno, Dos", "Beta: Toma 10, toma 2", "Sin fecha: Vacio"]),
        ("status", 1, ["Beta: Toma 10, toma 2", "Sin fecha: Vacio", "Alfa: Uno, Dos"]),
        ("keep", 1, ["Beta: toma 2, Toma 10", "Sin fecha: Vacio", "Alfa: Uno, Dos"]),
    ],
)
def test_orden_de_grupos_y_filas(demo_env, column, clicks, expected):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        _show_rows(page, SORT_ROWS)
        for _ in range(clicks):
            page.locator(f'.colhead .sort[data-sort="{column}"]').click()
        shown = [f"{g['name']}: {', '.join(g['labels'])}" for g in _visible_groups(page)]
        assert shown == expected + ["Especiales: Huérfanas"]
        assert not errors, errors
    finally:
        context.close()


def test_ultima_purga_parcial(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        record = {"fecha": "2026-12-23T10:00:00+01:00", "bytes": 0, "cancelada": True}
        _show_rows(page, SORT_ROWS, record)
        assert page.locator("#lastPurge").inner_text().endswith("· parcial")
        _show_rows(page, SORT_ROWS, {**record, "cancelada": False})
        assert "parcial" not in page.locator("#lastPurge").inner_text()
        assert not errors, errors
    finally:
        context.close()


@pytest.mark.parametrize("viewport", [(1264, 761), (1084, 661)])
def test_dias_de_peak_files_no_se_recortan(demo_env, viewport):
    page, errors, context = _open_demo(demo_env, "normal", viewport)
    try:
        assert page.evaluate(
            "[...document.querySelectorAll('.hday')].every((el) => el.scrollWidth <= el.clientWidth)"
        )
        assert not errors, errors
    finally:
        context.close()


def test_textos_de_acerca_de_iguales_en_codigo_y_readme():
    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    about = Api.about(None)
    for mark, text in (("SINOPSIS_PROGRAMA", about["synopsis"]), ("DESARROLLO_PROGRAMA", about["description"])):
        found = re.search(rf"<!-- {mark} -->(.*?)<!-- /{mark} -->", readme, re.S)[1]
        if mark == "DESARROLLO_PROGRAMA":  # En el README, cada frase es un bloque sin punto final.
            found = re.sub(r"<br/?><br/?>", ". ", found) + "."
        assert re.sub(r"<br/?>|&nbsp;", " ", found) == text


def test_acerca_de_se_abre_desde_la_marca_y_bloquea_los_atajos(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.locator("#aboutBtn").click()
        page.wait_for_function("document.getElementById('aboutView').open")
        assert page.locator("#aboutName").inner_text() == f"Expurgo {Api.about(None)['version']}"
        page.evaluate("window.shortcut = 0; window.addEventListener('keydown', () => { window.shortcut += 1; })")
        page.keyboard.press("s")
        assert page.evaluate("window.shortcut") == 0
        page.keyboard.press("Escape")
        assert not page.evaluate("document.getElementById('aboutView').open")
        assert page.evaluate("document.activeElement.id") == "aboutBtn"
        page.keyboard.press("s")
        assert page.evaluate("window.shortcut") == 1
        assert not errors, errors
    finally:
        context.close()


def test_marca_entera_en_reposo_vuela_con_el_puntero_y_se_rehace_al_salir(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    # Fracción con tinta de la zona de la cabeza, a la izquierda del letrero.
    ink = """() => {
      const c = document.getElementById("mark"), w = Math.round(c.width * .16), h = Math.round(c.height * .6);
      const d = c.getContext("2d").getImageData(0, 0, w, h).data;
      let n = 0; for (let i = 3; i < d.length; i += 4) n += d[i] > 40; return n / (w * h);
    }"""
    picture = "document.getElementById('mark').toDataURL()"
    try:
        page.mouse.move(700, 700)
        page.evaluate("document.fonts.ready")
        page.wait_for_function(f"({ink})() > .2")
        whole, resting = page.evaluate(ink), page.evaluate(picture)
        page.wait_for_timeout(300)
        assert page.evaluate(picture) == resting  # Quieta sin puntero.
        page.locator("#aboutBtn").hover()
        page.wait_for_function(f"({ink})() < {whole * .4}", timeout=10000)
        page.mouse.move(700, 700)
        # Al releer el lienzo cambia algún redondeo: se compara la tinta, no cada píxel.
        page.wait_for_function(f"Math.abs(({ink})() - {whole}) < .002", timeout=15000)
        page.wait_for_function(f"new Promise((r) => {{ const a = {picture}; setTimeout(() => r(a === {picture}), 300); }})")
        assert not errors, errors
    finally:
        context.close()


@pytest.mark.parametrize("motion, flies", [("no-preference", True), ("reduce", False)])
def test_marca_con_el_foco_da_un_solo_soplo_y_respeta_el_movimiento_reducido(demo_env, motion, flies):
    # Se anota en cada fotograma cuántas semillas dibuja al vuelo (cada una lleva un asterisco).
    count = """window.stars = 0; const text = CanvasRenderingContext2D.prototype.fillText;
      CanvasRenderingContext2D.prototype.fillText = function (ch, ...rest) {
        if (ch === "*") { window.stars += 1; window.last = performance.now(); } return text.call(this, ch, ...rest); };"""
    page, errors, context = _open_demo(demo_env, "normal", init_script=count)
    try:
        page.emulate_media(reduced_motion=motion)
        page.mouse.move(700, 700)
        page.keyboard.press("Shift")
        page.locator("#aboutBtn").focus()
        page.wait_for_timeout(1000)
        assert (page.evaluate("window.stars") > 0) == flies
        if flies:  # Sin quitar el foco, acaba: pasa un segundo sin ninguna semilla en el aire.
            page.wait_for_function("performance.now() - window.last > 1000", timeout=12000)
        assert not errors, errors
    finally:
        context.close()


def test_marca_en_todo_momento_acaba_entera_aunque_el_puntero_salga_a_mitad(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        # Escena sin reloj: entradas y salidas en cualquier instante, y al final siempre entera.
        result = page.evaluate("""() => [.05, .5, 1.2, 2, 6].map((wind) => {
          const scene = ExpurgoMark.createScene();
          const wait = (s) => { for (let t = 0; t < s; t += 1 / 30) scene.advance(1 / 30); };
          scene.blow(true); wait(wind); scene.blow(false); wait(.7); scene.blow(true); wait(wind); scene.blow(false); wait(8);
          return scene.settled() && scene.states.every((p) => p.grow === 1 && p.fly === null);
        })""")
        assert result == [True] * 5
        assert not errors, errors
    finally:
        context.close()


def test_pestanas_de_consulta_ensenan_un_panel_cada_vez(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        tabs = page.locator("[role=tab]")
        assert tabs.count() == 3
        for index in range(3):
            tabs.nth(index).click()
            shown = [page.locator(f"#{tabs.nth(i).get_attribute('aria-controls')}").is_visible() for i in range(3)]
            assert shown == [i == index for i in range(3)]
        assert not errors, errors
    finally:
        context.close()


def test_purge_double_click_repeat_and_early_confirmation_do_not_purge(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#simBtn")
        page.wait_for_function(
            "document.getElementById('purgeBtn') && !document.getElementById('purgeBtn').disabled",
            timeout=3000,
        )
        page.clock.install()
        page.click("#purgeBtn", click_count=2)
        assert "Confirmar purga" in page.locator("#purgeBtn").inner_text()
        assert not any(c[0] == "purge" for c in page.evaluate("window.demoCalls"))
        page.evaluate(
            "() => document.dispatchEvent(new KeyboardEvent('keydown', {key: 'p', repeat: true, bubbles: true}))"
        )
        assert not any(c[0] == "purge" for c in page.evaluate("window.demoCalls"))
        page.clock.fast_forward(300)
        page.click("#purgeBtn")
        assert not any(c[0] == "purge" for c in page.evaluate("window.demoCalls"))
        page.clock.fast_forward(400)
        page.click("#purgeBtn")
        page.clock.run_for(50)
        page.wait_for_function(
            "window.demoCalls.some((c) => c[0] === 'purge')", timeout=3000
        )
        asserts = [c for c in page.evaluate("window.demoCalls") if c[0] == "purge"]
        assert len(asserts) == 1, asserts
        assert not errors, errors
    finally:
        context.close()


def test_demo_blockers_scenario_shows_reasons_and_disables_purge(demo_env):
    page, errors, context = _open_demo(demo_env, "bloqueo")
    try:
        page.click("#simBtn")
        page.wait_for_function(
            "document.getElementById('sumHint').textContent.includes('no se puede saber qué conservar')",
            timeout=3000,
        )
        hint = page.locator("#sumHint").inner_text()
        assert "Premiere guarda las fichas" in hint
        assert "E:\\Cache\\Otra" in hint
        assert page.locator("#purgeBtn").is_disabled()
        page.click("#purgeBtn", force=True)
        assert not any(c[0] == "purge" for c in page.evaluate("window.demoCalls"))
        assert not errors, errors
    finally:
        context.close()


def test_purge_blockers_are_shown_escaped_and_disable_purge(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.pywebview.api.simulate = () => Promise.resolve({
                keep_bytes: 0, purge_bytes: 0, total_bytes: 0, orphan_mcdb: 0,
                delete_files_count: 0, delete_mcdb_count: 0, fingerprint: "f-bloqueo",
                peak_days: [], rows: [], simulated: true, sample: [],
                blockers: ["motivo <b>uno</b>", '<img src=x onerror="window.xss=1">']
              });
            }"""
        )
        page.click("#simBtn")
        page.wait_for_function(
            "document.getElementById('sumHint').textContent.includes('motivo <b>uno</b>')",
            timeout=3000,
        )
        assert page.locator("#purgeBtn").is_disabled()
        assert page.locator("#sumHint b").count() == 0
        assert page.locator("#sumHint img").count() == 0
        assert page.evaluate("window.xss") is None
        assert not errors, errors
    finally:
        context.close()


def test_purge_result_warning_shown_as_warn_log(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => window.expurgo.onEvent({type: 'purge', result: {
              deleted_files: 1, deleted_mcdb: 0, deleted_bytes: 5, removed_dirs: 0,
              skipped: [], recycled: false, cancelled: false, elapsed_s: 0.1,
              warning: "algunos ficheros no se pudieron borrar"
            }})"""
        )
        page.wait_for_function(
            "document.getElementById('log').textContent.includes('algunos ficheros no se pudieron borrar')",
            timeout=3000,
        )
        row = page.evaluate(
            """() => {
              const row = [...document.querySelectorAll('#log > div')].find(
                (r) => r.textContent.includes('algunos ficheros')
              );
              return row ? row.querySelector('.lv').className : "";
            }"""
        )
        assert "warn" in row and "error" not in row
        assert page.locator("#error5").is_hidden()
        assert not errors, errors
    finally:
        context.close()


def test_add_project_failure_invalidates_simulation_in_ui(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        for button, method in (
            ("#addProjectBtn", "add_project"),
            ("#addFolderBtn", "add_project_folder"),
        ):
            page.click("#simBtn")
            page.wait_for_function(
                "document.getElementById('purgeBtn') && !document.getElementById('purgeBtn').disabled",
                timeout=3000,
            )
            page.evaluate(
                """(name) => {
                  window.pywebview.api[name] = () => {
                    setTimeout(() => window.expurgo.onEvent({type: 'busy', value: true}), 10);
                    setTimeout(() => window.expurgo.onEvent({type: 'error', message: 'fallo al actualizar'}), 20);
                    setTimeout(() => window.expurgo.onEvent({type: 'busy', value: false}), 30);
                    return Promise.resolve({started: true});
                  };
                }""",
                method,
            )
            page.click(button)
            page.wait_for_timeout(80)
            assert page.locator("#purgeBtn").is_disabled()
        assert not errors, errors
    finally:
        context.close()


def test_cache_selector_reverts_when_set_cache_dir_fails(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.pywebview.api.set_cache_dir = () => Promise.resolve({
                error: "No parece una carpeta de caché de medios de Premiere: E:\\Cache\\Media Cache"
              });
            }"""
        )
        page.select_option("#locSelect", "E:\\Cache\\Media Cache")
        page.wait_for_function(
            "document.getElementById('error1').textContent.includes('No parece una carpeta de caché')",
            timeout=3000,
        )
        assert page.locator("#locSelect").input_value() == "D:\\Cache\\Premiere"
        assert not errors, errors
    finally:
        context.close()


def test_busy_false_before_started_resolves_leaves_main_ui_free(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.pywebview.api.analyze = () => new Promise((resolve) => {
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: true}), 10);
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: false}), 30);
                setTimeout(() => resolve({started: true}), 90);
              });
            }"""
        )
        page.click("#analyzeBtn")
        page.wait_for_timeout(220)
        assert "Cancelar" not in page.locator("#analyzeBtn").inner_text()
        assert page.locator("#simBtn").is_enabled()
        assert not errors, errors
    finally:
        context.close()


def test_right_click_on_path_popover_outside_does_not_swallow_next_click(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.keepCalls = [];
              const api = window.pywebview.api;
              const original = api.set_keep;
              api.set_keep = (changes) => {
                window.keepCalls.push(changes);
                return original.call(api, changes);
              };
            }"""
        )
        page.locator("#rows .row.item .label").first.click()
        assert page.locator(".pathpop").count() == 1
        page.mouse.click(800, 500, button="right")
        assert page.locator(".pathpop").count() == 0
        page.locator("#rows .row.item .box").first.click()
        page.wait_for_function("window.keepCalls.length === 1", timeout=3000)
        assert not errors, errors
    finally:
        context.close()


def test_about_failure_is_logged(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            "() => { window.pywebview.api.about = () => Promise.reject(new Error('sin datos')); }"
        )
        page.locator("#aboutBtn").click()
        page.wait_for_function(
            "document.getElementById('log').textContent.includes('No se pudo abrir «Acerca de»: sin datos')",
            timeout=3000,
        )
        assert not page.evaluate("document.getElementById('aboutView').open")
        assert not errors, errors
    finally:
        context.close()


def test_armed_delete_clears_when_overview_changes_selection(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_function(
            "document.querySelectorAll('#detailGroups .ph-row.ph-group:not(.head)').length > 0",
            timeout=3000,
        )
        page.click("#deleteBtn")
        assert page.locator("#deleteBtn").inner_text() == "Confirmar borrado de 11,54 GB"
        page.evaluate(
            """() => {
              const api = window.pywebview.api;
              api.photo_choose_archive_dir = async () => {
                const ov = await api.photo_overview();
                ov.archive_dir = "D:\\ArchivoDemo2";
                ov.photos = ov.photos.filter(
                  (p) => p.title !== "2026.12.20 - Ruta del Agua limpia"
                );
                return ov;
              };
            }"""
        )
        page.click("#archiveChangeBtn")
        page.wait_for_function(
            "document.querySelector('.ph-photo[aria-selected=\"true\"] b')?.textContent.includes('Antes de purgar')",
            timeout=3000,
        )
        assert page.locator("#deleteBtn").inner_text() == "Borrar foto"
        assert not any(c[0] == "photo_delete" for c in page.evaluate("window.demoCalls"))
        assert not errors, errors
    finally:
        context.close()


def test_overview_selection_change_clears_stale_diff_and_panel(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_function(
            "document.querySelectorAll('#detailGroups .ph-row.ph-group:not(.head)').length > 0",
            timeout=3000,
        )
        page.click("#recoverBtn")
        page.wait_for_selector("#paneMode:not([hidden])")
        page.click("#compareBtn")
        page.wait_for_selector("#paneDiff:not([hidden])", timeout=3000)
        page.keyboard.press("Escape")
        page.wait_for_function("document.getElementById('photosView').hidden")
        page.evaluate(
            """() => {
              const api = window.pywebview.api;
              const original = api.photo_overview.bind(api);
              api.photo_overview = async () => {
                const ov = await original();
                ov.photos = ov.photos.filter(
                  (p) => p.title !== "2026.12.20 - Ruta del Agua limpia"
                );
                return ov;
              };
            }"""
        )
        page.click("#photosBtn")
        page.wait_for_function(
            "document.querySelector('.ph-photo[aria-selected=\"true\"] b')?.textContent.includes('Antes de purgar')",
            timeout=3000,
        )
        assert page.locator("#paneDetail").is_visible()
        assert page.locator("#paneDiff").is_hidden()
        page.wait_for_function(
            "document.getElementById('detailTitle').textContent.includes('Antes de purgar')",
            timeout=3000,
        )
        assert not errors, errors
    finally:
        context.close()


def test_failed_compare_error_survives_automatic_detail_load(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            """() => {
              window.pywebview.api.photo_compare = () => {
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: true}), 10);
                setTimeout(() => window.expurgo.onEvent({type: 'error', message: 'fallo comparando'}), 20);
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: false}), 30);
                return Promise.resolve({started: true});
              };
            }"""
        )
        page.click("#cleanBtn")
        page.wait_for_timeout(320)
        assert page.locator("#errorPhotos").is_visible()
        assert "fallo comparando" in page.locator("#errorPhotos").inner_text()
        assert not errors, errors
    finally:
        context.close()


def test_failed_restore_reloads_overview_and_discards_analysis(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_function(
            "document.querySelectorAll('#detailGroups .ph-row.ph-group:not(.head)').length > 0",
            timeout=3000,
        )
        page.click("#recoverBtn")
        page.wait_for_selector("#paneMode:not([hidden])")
        page.click("#compareBtn")
        page.wait_for_selector("#paneDiff:not([hidden])", timeout=3000)
        page.evaluate(
            """() => {
              window.overviewCalls = 0;
              window.restoreFailed = false;
              const api = window.pywebview.api;
              const originalOverview = api.photo_overview.bind(api);
              api.photo_overview = async () => {
                window.overviewCalls += 1;
                const ov = await originalOverview();
                if (window.restoreFailed) ov.undo = null;
                return ov;
              };
              api.photo_restore = () => {
                window.restoreFailed = true;
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: true}), 10);
                setTimeout(() => window.expurgo.onEvent({type: 'error', message: 'no se pudo restaurar'}), 20);
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: false}), 30);
                return Promise.resolve({started: true});
              };
            }"""
        )
        page.click("#restoreBtn")
        page.wait_for_timeout(650)
        page.click("#restoreBtn")
        page.wait_for_function(
            "document.getElementById('errorPhotos').textContent.includes('no se pudo restaurar')",
            timeout=3000,
        )
        page.wait_for_function("window.overviewCalls > 0", timeout=3000)
        assert page.locator("#undoText").inner_text() == "No hay ninguna recuperación que deshacer."
        assert page.locator("#simBtn").is_disabled()
        assert not errors, errors
    finally:
        context.close()


def test_failed_restore_clears_previous_success_message(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_function(
            "document.querySelectorAll('#detailGroups .ph-row.ph-group:not(.head)').length > 0",
            timeout=3000,
        )
        page.click("#recoverBtn")
        page.wait_for_selector("#paneMode:not([hidden])")
        page.click("#compareBtn")
        page.wait_for_selector("#paneDiff:not([hidden])", timeout=3000)
        assert page.locator("#photosMsg").inner_text() == (
            "Comparación terminada. Todavía no se ha cambiado nada."
        )
        page.evaluate(
            """() => {
              window.pywebview.api.photo_restore = () => {
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: true}), 10);
                setTimeout(() => window.expurgo.onEvent({type: 'error', message: 'no se pudo restaurar'}), 20);
                setTimeout(() => window.expurgo.onEvent({type: 'busy', value: false}), 30);
                return Promise.resolve({started: true});
              };
            }"""
        )
        page.click("#restoreBtn")
        page.wait_for_timeout(650)
        page.click("#restoreBtn")
        page.wait_for_function(
            "document.getElementById('errorPhotos').textContent.includes('no se pudo restaurar')",
            timeout=3000,
        )
        page.wait_for_function("document.getElementById('photosBar').hidden", timeout=3000)
        assert page.locator("#photosMsg").inner_text() == ""
        assert "ok" not in page.locator("#photosMsg").get_attribute("class").split()
        assert not errors, errors
    finally:
        context.close()


def test_cancel_keeps_error_panel_in_photos(demo_env):
    page, errors, context = _open_demo(demo_env, "lenta")
    try:
        page.click("#photosBtn")
        page.wait_for_selector("#paneDetail:not([hidden])")
        page.click("#recoverBtn")
        page.wait_for_selector("#paneMode:not([hidden])")
        page.click("#compareBtn")
        page.wait_for_function(
            "document.getElementById('photosMsg').textContent.includes('42 %')",
            timeout=3000,
        )
        page.click("#photosCancelBtn")
        page.wait_for_function("window.demoCancelCalls === 1", timeout=3000)
        page.wait_for_function(
            "document.getElementById('photosBar').hidden", timeout=3000
        )
        page.evaluate(
            "() => window.expurgo.onEvent({type: 'error', message: 'fallo tras cancelar'})"
        )
        page.wait_for_function(
            "document.getElementById('errorPhotos').textContent.includes('fallo tras cancelar')",
            timeout=3000,
        )
        assert page.locator("#errorPhotos").is_visible()
        assert page.locator("#error1").is_hidden()
        assert not errors, errors
    finally:
        context.close()


def test_double_click_does_not_confirm_photo_delete(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.wait_for_function(
            "document.querySelectorAll('#detailGroups .ph-row.ph-group:not(.head)').length > 0",
            timeout=3000,
        )
        page.clock.install()
        page.click("#deleteBtn", click_count=2)
        assert page.locator("#deleteBtn").inner_text().startswith("Confirmar borrado")
        assert not any(c[0] == "photo_delete" for c in page.evaluate("window.demoCalls"))
        page.clock.fast_forward(650)
        page.click("#deleteBtn")
        page.clock.run_for(400)
        calls = page.evaluate("window.demoCalls")
        deletes = [c for c in calls if c[0] == "photo_delete"]
        assert deletes == [["photo_delete", REF_TITLE]], deletes
        assert not errors, errors
    finally:
        context.close()


def test_closing_while_task_ends_does_not_deadlock(tmp_path, monkeypatch):
    """Emitir espera al hilo de la ventana, que a la vez está cerrando."""
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    finished: list[bool] = []

    def emit(event: dict) -> None:
        if event == {"type": "busy", "value": False}:
            window_thread = threading.Thread(target=api.begin_close, daemon=True)
            window_thread.start()
            window_thread.join(2.0)
            finished.append(not window_thread.is_alive())

    api = Api(FakeService(), emit, FakeDialogs())
    api.analyze()
    api.wait_idle()

    assert finished == [True]


def test_busy_rejection_does_not_hold_the_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.block_analyze = True
    finished: list[bool] = []

    def emit(event: dict) -> None:
        if event.get("text") == ui_app.BUSY_MESSAGE:
            window_thread = threading.Thread(target=api.begin_close, daemon=True)
            window_thread.start()
            window_thread.join(2.0)
            finished.append(not window_thread.is_alive())

    api = Api(service, emit, FakeDialogs())
    api.analyze()
    assert api.analyze() == {"error": ui_app.BUSY_MESSAGE}
    api.wait_idle()

    assert finished == [True]


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_window_closes_even_if_last_event_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    service.block_analyze = True

    def emit(event: dict) -> None:
        if event == {"type": "busy", "value": False}:
            raise RuntimeError("la página ya no responde")

    api = Api(service, emit, FakeDialogs())
    closed = threading.Event()
    api.analyze()
    assert service.analyze_started.wait(2.0)

    assert ui_app.CloseCoordinator(api, emit, closed.set).on_closing() is False
    assert closed.wait(2.0)


@pytest.mark.parametrize("action", ["purge", "photo_restore", "photo_undo"])
def test_closing_skips_the_analysis_after_the_task(tmp_path, monkeypatch, action):
    monkeypatch.setenv("EXPURGO_DATOS", str(tmp_path))
    service = FakeService()
    events = Events()

    def emit(event: dict) -> None:
        events.emit(event)
        if event["type"] in ("purge", "photos"):
            assert api.begin_close() is True

    api = Api(service, emit, FakeDialogs())
    getattr(api, action)(*(["foto", "ayer"] if action == "photo_undo" else ["f1"]))
    api.wait_idle()

    assert service.analyze_calls == 0
    assert events.snapshot()[-1] == {"type": "busy", "value": False}


def _simulate_in_demo(page):
    page.click("#simBtn")
    page.wait_for_function(
        "!document.getElementById('purgeBtn').disabled", timeout=3000
    )


def _purge_calls(page):
    return [c for c in page.evaluate("window.demoCalls") if c[0] == "purge"]


def test_holding_enter_on_purge_only_arms(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        _simulate_in_demo(page)
        page.focus("#purgeBtn")
        page.keyboard.down("Enter")
        page.wait_for_timeout(750)
        page.keyboard.down("Enter")  # Playwright la manda como repetición
        page.wait_for_timeout(100)
        page.keyboard.up("Enter")
        assert "Confirmar purga" in page.locator("#purgeBtn").inner_text()
        assert _purge_calls(page) == []
        assert not errors, errors
    finally:
        context.close()


def test_simulating_again_disarms_purge(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        _simulate_in_demo(page)
        page.click("#purgeBtn")
        assert "Confirmar purga" in page.locator("#purgeBtn").inner_text()
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("s")
        page.wait_for_function(
            "!document.getElementById('purgeBtn').disabled", timeout=3000
        )
        assert "Confirmar purga" not in page.locator("#purgeBtn").inner_text()
        page.wait_for_timeout(700)
        page.click("#purgeBtn")
        assert _purge_calls(page) == []
        assert not errors, errors
    finally:
        context.close()


@pytest.mark.parametrize(
    "method, trigger",
    [
        ("simulate", "document.getElementById('simBtn').click()"),
        ("set_keep", "document.querySelector('#list .row[data-row-index]').click()"),
        ("add_project", "document.getElementById('addProjectBtn').click()"),
        ("add_project_folder", "document.getElementById('addFolderBtn').click()"),
        ("remove_project", "document.querySelector('#list .remove').click()"),
        ("set_options", "document.getElementById('optRecycle').click()"),
    ],
)
def test_error_turns_purge_off(demo_env, method, trigger):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        _simulate_in_demo(page)
        recycle = page.locator("#optRecycle").is_checked()
        page.evaluate(
            "(name) => { window.pywebview.api[name] = () => Promise.resolve({error: 'no se pudo'}); }",
            method,
        )
        page.evaluate(f"() => {{ {trigger}; }}")
        page.wait_for_function(
            "document.getElementById('log').textContent.includes('no se pudo')",
            timeout=3000,
        )
        page.wait_for_timeout(50)
        assert page.locator("#purgeBtn").is_disabled()
        assert page.locator("#optRecycle").is_checked() == recycle
        assert not errors, errors
    finally:
        context.close()


@pytest.mark.parametrize("viewport", [(1264, 761), (1084, 661)])
def test_blockers_look_like_a_warning_and_go_away_with_the_option(demo_env, viewport):
    page, errors, context = _open_demo(demo_env, "normal", viewport)
    try:
        page.evaluate(
            """() => {
              const simulate = window.pywebview.api.simulate;
              const reason = "La unidad no tiene papelera de reciclaje. ".repeat(6);
              window.pywebview.api.simulate = async () =>
                ({...(await simulate()), blockers: [reason, reason]});
            }"""
        )
        page.click("#simBtn")
        page.wait_for_selector("#sumHint.alert", timeout=3000)
        page.click("#tab-mapa")  # simular pasa al registro
        assert page.locator("#tmap").bounding_box()["height"] >= 40
        page.evaluate("document.getElementById('optRecycle').click()")
        page.wait_for_selector("#sumHint:not(.alert)", timeout=3000)
        assert page.locator("#purgeBtn").is_disabled()
        assert not errors, errors
    finally:
        context.close()


def test_closing_notice_is_visible_in_photos(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.click("#photosBtn")
        page.evaluate(
            "() => window.expurgo.onEvent({type: 'log', level: 'warn', text: 'cerrando', closing: true})"
        )
        assert page.locator("#errorPhotos").is_visible()
        assert page.locator("#errorPhotos").inner_text() == "cerrando"
        assert not errors, errors
    finally:
        context.close()


def test_photo_result_warning_is_logged(demo_env):
    page, errors, context = _open_demo(demo_env, "normal")
    try:
        page.evaluate(
            "() => window.expurgo.onEvent({type: 'photos', action: 'delete',"
            " result: {warning: 'historial sin escribir'}})"
        )
        assert "historial sin escribir" in page.locator("#log").text_content()
        assert not errors, errors
    finally:
        context.close()
