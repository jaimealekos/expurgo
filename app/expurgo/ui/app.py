"""Ventana de escritorio y puente entre la interfaz web y el servicio."""

from __future__ import annotations

import ctypes
import datetime
import json
import os
import sys
import threading
import traceback
from typing import Any, Callable, Protocol

import webview

import expurgo
from expurgo import config, servicio
from expurgo.cache import AnalysisCancelled, CacheFolderError
from expurgo.config import ConfigError
from expurgo.servicio import Expurgo, ServiceError

BUSY_MESSAGE = "Ya hay una tarea en curso."
CLOSING_MESSAGE = (
    "Hay una tarea en curso: se cancela y la ventana se cerrará al terminar."
)
DARK_TITLEBAR_ATTRIBUTE = 20
WINDOW_TITLE = "Expurgo"
WINDOW_SIZE = (1280, 800)
WINDOW_MIN_SIZE = (1100, 700)
_KNOWN_ERRORS = (ServiceError, CacheFolderError, ConfigError, AnalysisCancelled)


class Dialogs(Protocol):
    """Diálogos nativos que usa la interfaz para elegir carpeta y proyecto."""

    def pick_folder(self) -> str | None:
        ...

    def pick_project(self) -> str | None:
        ...


class Api:
    """Métodos que JavaScript invoca a través de `pywebview.api`."""

    def __init__(
        self,
        service: Expurgo,
        emit: Callable[[dict], None],
        dialogs: Dialogs,
    ) -> None:
        self._service = service
        self._emit_callback = emit
        self._dialogs = dialogs
        self._task_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._running = False
        self._cancel_event: threading.Event | None = None
        self._closing = False

    # ──────────────────── eventos y errores ────────────────────

    def _emit(self, event: dict) -> None:
        self._emit_callback(event)

    def _write_error_log(self, exc: BaseException) -> str:
        """Escribe el fallo en errores.log; devuelve un aviso si no pudo."""
        try:
            path = os.path.join(config.data_dir(), "errores.log")
            stamp = datetime.datetime.now().isoformat(sep=" ", timespec="seconds")
            details = "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(f"{stamp} {type(exc).__name__}: {exc}\n{details}")
        except Exception as log_exc:
            return (
                f"no se pudo escribir errores.log: "
                f"{type(log_exc).__name__}: {log_exc}"
            )
        return ""

    def _describe_error(self, exc: BaseException) -> str:
        if isinstance(exc, _KNOWN_ERRORS):
            return str(exc) or type(exc).__name__
        message = f"{type(exc).__name__}: {exc}"
        log_warning = self._write_error_log(exc)
        if log_warning:
            return f"{message} ({log_warning})"
        return message

    def _sync(self, func: Callable[[], Any]) -> Any:
        try:
            return func()
        except Exception as exc:  # se convierte en {"error"} para JavaScript
            message = self._describe_error(exc)
            self._emit({"type": "log", "level": "error", "text": message})
            return {"error": message}

    def _start_task(
        self,
        work: Callable[[Callable[[str, int, int], None], threading.Event], Any],
        on_result: Callable[[Any], None],
    ) -> dict:
        # Nunca se emite con el cerrojo cogido: emitir espera al hilo de la
        # ventana, que puede estar en `begin_close` esperando este cerrojo.
        with self._task_lock:
            if self._closing:
                return {"error": "La ventana se está cerrando."}
            busy = self._running
            if not busy:
                self._launch(work, on_result)
        if busy:
            self._emit({"type": "log", "level": "error", "text": BUSY_MESSAGE})
            return {"error": BUSY_MESSAGE}
        return {"started": True}

    def _launch(
        self,
        work: Callable[[Callable[[str, int, int], None], threading.Event], Any],
        on_result: Callable[[Any], None],
    ) -> None:
        """Arranca el hilo de la tarea; se llama con `_task_lock` cogido."""
        cancel = threading.Event()
        previous = self._thread

        def progress(phase: str, done: int, total: int) -> None:
            self._emit(
                {"type": "progress", "phase": phase, "done": done, "total": total}
            )

        def runner() -> None:
            if previous is not None:
                # Su «busy false» tiene que llegar antes que este «busy true».
                previous.join()
            try:
                self._emit({"type": "busy", "value": True})
                on_result(work(progress, cancel))
            except AnalysisCancelled:
                self._emit({"type": "cancelled"})
            except Exception as exc:  # se convierte en evento error
                self._emit({"type": "error", "message": self._describe_error(exc)})
            finally:
                with self._task_lock:
                    self._running = False
                    self._cancel_event = None
                self._emit({"type": "busy", "value": False})

        self._cancel_event = cancel
        self._running = True
        self._thread = threading.Thread(target=runner, daemon=True)
        self._thread.start()

    def _continue_after_cancel(self, cancel: threading.Event) -> None:
        """Cancelar detiene lo hecho hasta aquí, no el análisis que lo muestra.

        Si la ventana se está cerrando, no se analiza.
        """
        with self._task_lock:
            if self._closing:
                raise AnalysisCancelled("La ventana se está cerrando.")
            cancel.clear()

    def begin_close(self) -> bool:
        """Impide cerrar si hay tarea viva: pide cancelarla y rechaza tareas nuevas."""
        with self._task_lock:
            if not self._running:
                return False
            self._closing = True
            if self._cancel_event is not None:
                self._cancel_event.set()
            return True

    def wait_idle(self) -> None:
        """Espera a que acabe la tarea en curso."""
        with self._task_lock:
            thread = self._thread
        if thread is not None:
            thread.join()

    # ──────────────────── métodos públicos ────────────────────

    def get_state(self) -> dict:
        def call() -> dict:
            return {
                "state": self._service.state(),
                "locations": self._service.locations(),
                "history": self._service.history(),
                "apps": self._service.adobe_apps(),
            }

        return self._sync(call)

    def about(self) -> dict:
        return {
            "version": expurgo.__version__,
            "synopsis": expurgo.SINOPSIS_PROGRAMA,
            "description": expurgo.DESARROLLO_PROGRAMA,
            "repository": expurgo.REPOSITORY_URL,
        }

    def choose_cache_dir(self) -> dict:
        def pick() -> dict:
            path = self._dialogs.pick_folder()
            if not path:
                return {"cancelled": True}
            return self._service.set_cache_dir(path)

        return self._sync(pick)

    def set_cache_dir(self, path: str) -> dict:
        return self._sync(lambda: self._service.set_cache_dir(path))

    def analyze(self) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.analyze(progress=progress, cancel=cancel)

        return self._start_task(
            work,
            lambda view: self._emit({"type": "analysis", "view": view}),
        )

    def cancel(self) -> dict:
        with self._task_lock:
            event = self._cancel_event
        if event is not None:
            event.set()
        return {"ok": True}

    def set_keep(self, changes: list) -> dict:
        return self._sync(lambda: self._service.set_keep(changes))

    def _refresh_projects_task(self) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.refresh_projects(progress=progress, cancel=cancel)

        return self._start_task(
            work,
            lambda view: self._emit({"type": "analysis", "view": view}),
        )

    def add_project(self) -> dict:
        def pick() -> Any:
            path = self._dialogs.pick_project()
            if not path:
                return {"cancelled": True}
            self._service.add_project(path)
            return None

        result = self._sync(pick)
        if result is not None:
            return result
        return self._refresh_projects_task()

    def add_project_folder(self) -> dict:
        def pick() -> Any:
            folder = self._dialogs.pick_folder()
            if not folder:
                return {"cancelled": True}
            self._service.add_project_folder(folder)
            return None

        result = self._sync(pick)
        if result is not None:
            return result
        return self._refresh_projects_task()

    def remove_project(self, path: str) -> dict:
        def drop() -> Any:
            self._service.remove_project(path)
            return None

        result = self._sync(drop)
        if result is not None:
            return result
        return self._refresh_projects_task()

    def set_options(self, options: dict) -> dict:
        def call() -> dict:
            kwargs = {
                key: options[key]
                for key in ("use_recycle_bin", "unreferenced_min_age_days")
                if key in options
            }
            return self._service.set_options(**kwargs)

        return self._sync(call)

    def simulate(self) -> dict:
        return self._sync(self._service.simulate)

    def purge(self, fingerprint: str) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            result = self._service.purge(
                fingerprint, progress=progress, cancel=cancel
            )
            self._emit({"type": "purge", "result": result})
            self._continue_after_cancel(cancel)
            return self._service.analyze(progress=progress, cancel=cancel)

        return self._start_task(
            work,
            lambda view: self._emit({"type": "analysis", "view": view}),
        )

    def history(self) -> list:
        return self._sync(self._service.history)

    def adobe_apps(self) -> dict:
        """Apps abiertas y si además se escribe caché; un fallo de lo segundo no oculta lo primero."""

        def call() -> dict:
            result = {"apps": self._service.adobe_apps(), "writing": False, "writing_error": ""}
            if result["apps"]:
                try:
                    result["writing"] = self._service.cache_writing()
                except ServiceError as exc:
                    result["writing_error"] = str(exc)
            return result

        return self._sync(call)

    # ──────────────────── fotos ────────────────────

    def photo_overview(self) -> dict:
        return self._sync(self._service.photos.overview)

    def photo_detail(self, title: str) -> dict:
        return self._sync(lambda: self._service.photos.detail(title))

    def photo_choose_archive_dir(self) -> dict:
        def pick() -> dict:
            path = self._dialogs.pick_folder()
            if not path:
                return {"cancelled": True}
            return self._service.photos.set_archive_dir(path)

        return self._sync(pick)

    def photo_set_archive_dir(self, path: str) -> dict:
        return self._sync(lambda: self._service.photos.set_archive_dir(path))

    def photo_set_dirt_limit(self, gigabytes: int) -> dict:
        return self._sync(
            lambda: self._service.photos.set_dirt_limit(gigabytes)
        )

    def photo_set_reference(self, title: str) -> dict:
        return self._sync(lambda: self._service.photos.set_reference(title))

    def _photos_task(self, action: str, work: Callable) -> dict:
        return self._start_task(
            work,
            lambda result: self._emit(
                {"type": "photos", "action": action, "result": result}
            ),
        )

    def photo_create(self, name: str, clean: bool, note: str) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.photos.create(
                name, clean, note, progress=progress, cancel=cancel
            )

        return self._photos_task("create", work)

    def photo_update(self, title: str) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.photos.update(
                title, progress=progress, cancel=cancel
            )

        return self._photos_task("update", work)

    def photo_delete(self, title: str) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.photos.delete(title)

        return self._photos_task("delete", work)

    def photo_missing_media(self, title: str) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.photos.missing_media(
                title, progress=progress, cancel=cancel
            )

        return self._photos_task("missing_media", work)

    def photo_compare(self, title: str, mode: str, groups: list | None) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.photos.compare(
                title, mode, groups, progress=progress, cancel=cancel
            )

        return self._photos_task("compare", work)

    def _restore_after_task(self, action: str, run: Callable) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            result = run(progress, cancel)
            self._emit({"type": "photos", "action": action, "result": result})
            self._continue_after_cancel(cancel)
            return self._service.analyze(progress=progress, cancel=cancel)

        return self._start_task(
            work,
            lambda view: self._emit({"type": "analysis", "view": view}),
        )

    def photo_restore(self, fingerprint: str) -> dict:
        def run(progress, cancel):
            return self._service.photos.restore(
                fingerprint, progress=progress, cancel=cancel
            )

        return self._restore_after_task("restore", run)

    def photo_undo(self, title: str, created: str) -> dict:
        def run(progress, cancel):
            return self._service.photos.undo(title, created)

        return self._restore_after_task("undo", run)

    def photo_discard_undo(self, title: str, created: str) -> dict:
        def work(progress: Callable[[str, int, int], None], cancel: threading.Event):
            return self._service.photos.discard_undo(title, created)

        return self._photos_task("discard_undo", work)


def _first_selected(result: Any) -> str | None:
    if not result:
        return None
    if isinstance(result, (list, tuple)):
        return str(result[0]) if result else None
    return str(result)


class _NativeDialogs:
    """Diálogos reales de pywebview sobre la ventana activa."""

    def __init__(self, window_ref: Callable[[], Any]) -> None:
        self._window_ref = window_ref

    def pick_folder(self) -> str | None:
        window = self._window_ref()
        if window is None:
            return None
        return _first_selected(window.create_file_dialog(webview.FOLDER_DIALOG))

    def pick_project(self) -> str | None:
        window = self._window_ref()
        if window is None:
            return None
        result = window.create_file_dialog(
            webview.OPEN_DIALOG,
            allow_multiple=False,
            file_types=("Proyectos de Premiere (*.prproj)",),
        )
        return _first_selected(result)


def _set_dark_titlebar(window: Any, emit: Callable[[dict], None]) -> None:
    """Activa la barra de título oscura en Windows; si falla, lo registra."""
    if sys.platform != "win32":
        emit(
            {
                "type": "log",
                "level": "warn",
                "text": "La barra de título oscura solo está disponible en Windows.",
            }
        )
        return
    try:
        native = getattr(window, "native", None)
        handle = getattr(native, "Handle", None)
        if handle is None:
            raise RuntimeError("la ventana no tiene identificador nativo")
        if hasattr(handle, "ToInt64"):
            hwnd = int(handle.ToInt64())
        elif hasattr(handle, "ToInt32"):
            hwnd = int(handle.ToInt32())
        else:
            hwnd = int(handle)
        value = ctypes.c_int(1)
        result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            DARK_TITLEBAR_ATTRIBUTE,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        if result != 0:
            raise OSError(f"DwmSetWindowAttribute devolvió {result}")
    except Exception as exc:
        emit(
            {
                "type": "log",
                "level": "warn",
                "text": f"No se pudo poner la barra de título oscura: {exc}",
            }
        )


ICON_FILE = "expurgo.ico"


class CloseCoordinator:
    """Impide cerrar con una tarea en marcha, la cancela y avisa; cierra al acabar."""

    def __init__(
        self,
        api: Api,
        emit: Callable[[dict], None],
        destroy: Callable[[], None],
    ) -> None:
        self._api = api
        self._emit = emit
        self._destroy = destroy
        self._thread: threading.Thread | None = None

    def on_closing(self) -> bool | None:
        if not self._api.begin_close():
            return None
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._finish, daemon=True)
            self._thread.start()
        return False

    def _finish(self) -> None:
        try:
            self._emit(
                {
                    "type": "log",
                    "level": "warn",
                    "text": CLOSING_MESSAGE,
                    "closing": True,
                }
            )
        finally:
            self._api.wait_idle()
            self._destroy()


def run() -> None:
    """Abre la ventana principal de Expurgo."""
    web_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
    index_path = os.path.join(web_dir, "index.html")
    service = servicio.Expurgo()
    holder: dict[str, Any] = {"window": None}
    pending: list[dict] = []
    pending_lock = threading.Lock()
    loaded = {"value": False}

    def dispatch(window: Any, event: dict) -> None:
        script = (
            "window.expurgo ? (window.expurgo.onEvent("
            + json.dumps(event, ensure_ascii=False)
            + "), true) : false"
        )
        window.evaluate_js(script)

    def emit(event: dict) -> None:
        with pending_lock:
            window = holder["window"]
            if window is None or not loaded["value"]:
                pending.append(event)
                return
        dispatch(window, event)

    def on_loaded() -> None:
        with pending_lock:
            loaded["value"] = True
            queued = list(pending)
            pending.clear()
            window = holder["window"]
        if window is None:
            return
        for event in queued:
            dispatch(window, event)

    dialogs = _NativeDialogs(lambda: holder["window"])
    api = Api(service, emit, dialogs)
    window = webview.create_window(
        WINDOW_TITLE,
        url=index_path,
        js_api=api,
        width=WINDOW_SIZE[0],
        height=WINDOW_SIZE[1],
        min_size=WINDOW_MIN_SIZE,
        resizable=True,
    )
    holder["window"] = window
    window.events.loaded += on_loaded

    # El identificador nativo solo existe cuando la ventana ya se ha mostrado.
    window.events.shown += lambda: _set_dark_titlebar(window, emit)
    closer = CloseCoordinator(api, emit, window.destroy)
    window.events.closing += closer.on_closing
    webview.start(icon=os.path.join(web_dir, ICON_FILE))
