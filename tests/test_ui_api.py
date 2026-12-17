"""Pruebas del puente `Api` del módulo ui con servicio, emisor y diálogos falsos."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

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


class FakeService:
    """Servicio falso con las llamadas que usa la interfaz."""

    def __init__(self) -> None:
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
        if progress is not None:
            progress("purga", 1, 1)
        return {
            "deleted_files": 1,
            "deleted_mcdb": 0,
            "deleted_bytes": 5,
            "removed_dirs": 0,
            "skipped": [],
            "recycled": False,
            "elapsed_s": 0.01,
        }

    def history(self) -> list:
        return list(self.history_value)

    def adobe_apps(self) -> list:
        return list(self.apps_value)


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
    assert 'src="../expurgo/ui/web/app.js"' in html
    assert 'src="../tests/ui_demo.js"' in html
    assert html.count('<h2 id="t1">') == 1
