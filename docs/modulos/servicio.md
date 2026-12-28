# Módulo `servicio`

Responsabilidad: orquestar detección, análisis, selección, simulación y purga con el estado de la sesión, para que la interfaz y la línea de órdenes solo llamen a métodos y reciban diccionarios aptos para JSON.

## Ficheros
- Código: `expurgo/servicio.py`.
- Pruebas: `tests/test_servicio.py` (caché y proyectos sintéticos en `tmp_path` con `tests/fabrica.py`; `deteccion.find_cache_locations`, `deteccion.recent_projects` y `deteccion.running_adobe_apps` sustituidos con monkeypatch; `EXPURGO_DATOS` apuntando a `tmp_path`).

## Interfaz pública
```python
from expurgo import config, deteccion, cache, proyectos, plan, purga   # importar módulos, no nombres, para que monkeypatch funcione

class ServiceError(Exception): ...
class NotAnalyzed(ServiceError): ...       # "Analiza la caché primero."
class SimulationRequired(ServiceError): ...# "Simula la purga con la selección actual antes de purgar."
class PurgeBlocked(ServiceError): ...      # "Cierra <apps> antes de purgar: usan la caché."

Progress = Callable[[str, int, int], None]   # (fase, hechos, total)

class Expurgo:
    def __init__(self, data_dir: str | None = None) -> None
    def state(self) -> dict
    def locations(self) -> list[dict]
    def set_cache_dir(self, path: str) -> dict
    def analyze(self, progress: Progress | None = None, cancel: threading.Event | None = None) -> dict
    def refresh_projects(self, progress: Progress | None = None, cancel: threading.Event | None = None) -> dict
    def set_keep(self, changes: list[dict]) -> dict
    def add_project(self, path: str) -> None
    def add_project_folder(self, folder: str) -> None
    def remove_project(self, path: str) -> None
    def set_options(self, use_recycle_bin: bool | None = None, unreferenced_min_age_days: int | None = None) -> dict
    def simulate(self) -> dict
    def purge(self, fingerprint: str, progress: Progress | None = None, cancel: threading.Event | None = None) -> dict
    def history(self) -> list[dict]
    def adobe_apps(self) -> list[str]
```

### Comportamiento
- Todas las llamadas públicas se serializan con un `threading.Lock` interno (la interfaz llama desde hilos). `data_dir` por defecto `config.data_dir()`; config en `<data_dir>/config.json`, índice en `<data_dir>/indice`, historial en `<data_dir>/purgas.log`.
- `__init__`: carga la config (`config.load_config(path)`; `ConfigError` se propaga). Si `cache_dir` está vacío y `deteccion.find_cache_locations()` da alguna, toma la primera y guarda.
- `state()`: `{"cache_dir", "cache_source" (source de la ubicación detectada que coincide, o "elegida a mano"), "analyzed": bool, "simulated": bool, "options": {"use_recycle_bin", "unreferenced_min_age_days"}, "last_purge": historial[0] o None, "data_dir", "extra_projects": lista de rutas añadidas a mano}`.
- `locations()`: `[{"path", "source"}]` de `find_cache_locations()`, más la actual al final con source `"elegida a mano"` si no está entre ellas y no es vacía.
- `set_cache_dir(path)`: si `not deteccion.is_cache_folder(path)` → `ServiceError("No parece una carpeta de caché de medios de Premiere: <ruta>")`. Guarda, borra análisis y simulación, devuelve `state()`.
- **Proyectos listados** (función interna): orden y sin repetir por `cache.norm`: `deteccion.recent_projects()` + `extra_projects` + `deteccion.list_projects_in(f)` por cada `f` de `project_folders` (carpeta inexistente: se salta y se anota en `warnings`) + `keep_projects`. Para cada uno, `ProjectInfo(path, media, exists, error)`: `exists = os.path.isfile(path)`; si existe, `media = ProjectIndex.media(path)`; `ProjectReadError` → `media=frozenset()`, `error=str(e)`. Progreso con fase `"proyectos"`, `cancel` entre proyecto y proyecto (`cache.AnalysisCancelled`).
- `analyze()`: sin `cache_dir` → `ServiceError("Elige la carpeta de caché.")`. `cache.scan_cache(cache_dir, progress, cancel)`, proyectos listados, plan con la selección actual (`now=time.time()`). Guarda inventario, proyectos y plan; borra simulación. Devuelve la **vista**: `{"inventory": {"mcdb": nº fichas legibles, "unreadable": nº, "files": nº ficheros, "project_dbs": nº, "elapsed_s"}, "plan": plan.plan_to_dict(p), "warnings": [str], "apps": adobe_apps(), "state": state()}`.
- `refresh_projects()`: como `analyze` pero sin volver a escanear la caché (requiere análisis previo, si no `NotAnalyzed`). Lo usan añadir/quitar proyectos.
- `set_keep(changes)`: cada cambio `{"kind": "project"|"media_folder", "key": str, "keep": bool}`. `project` → añade/quita `key` en `keep_projects` (comparando por `norm`, guardando la ruta tal cual); `media_folder` → igual en `keep_media_prefixes`. Otro `kind` → `ServiceError`. Guarda config, rehace el plan sin escanear (requiere análisis: `NotAnalyzed`), borra la simulación y devuelve la vista.
- `add_project(path)`: debe ser fichero `.prproj` existente (si no `ServiceError`); se añade a `extra_projects` y se guarda. `add_project_folder(folder)`: debe existir (si no `ServiceError`); a `project_folders`. `remove_project(path)`: lo quita de `extra_projects` y `keep_projects`. Ninguno de los tres reanaliza: el llamador llama después a `refresh_projects()`.
- `set_options(...)`: valida (`unreferenced_min_age_days` int ≥ 0, si no `ServiceError`), guarda; si hay análisis rehace el plan y borra la simulación. Devuelve `state()`.
- Todo cambio de configuración anula antes la simulación, se guarda y solo entonces vale en memoria: si el guardado falla, no queda ni la marca ni una huella con la que purgar. Se aplica sobre lo que haya en `config.json`, no sobre la copia en memoria: así dos ventanas no se pisan las marcas. `cache_dir` es siempre la de la sesión.
- Marcar (`keep: true`) un proyecto que no está listado → `ServiceError`.
- `simulate()`: requiere análisis (`NotAnalyzed`). Exige que la caché siga como al analizar (`NotAnalyzed` si no), relee la configuración y los proyectos, rehace el plan con `now=time.time()`, lo guarda como **plan simulado** y devuelve `plan_to_dict` + `{"simulated": True, "sample": primeras 50 rutas de delete_files}`. `blockers` lleva los motivos por los que no se puede purgar; a los de `plan` se suma que Premiere guarde las fichas en otra carpeta (`deteccion.split_database`) y que la unidad no tenga papelera si está pedida.
- `purge(fingerprint, ...)`: reserva caché, archivo de fotos y configuración entre procesos (`bloqueo.exclusive`; `Busy` si otro las tiene). Sin análisis → `NotAnalyzed`; configuración cambiada por otra instancia → `SimulationRequired`; sin plan simulado o huella distinta → `SimulationRequired`; plan con `blockers` → `PurgeBlocked`; apps de Adobe abiertas → `PurgeBlocked`; algún proyecto cambiado desde la simulación → `SimulationRequired`; caché cambiada desde el análisis → `NotAnalyzed`; y otra vez las apps, justo antes de borrar. Ejecuta `purga.execute_plan(...)`. Termine bien o falle, después borra análisis y simulación (hay que reanalizar). Devuelve `dataclasses.asdict(result)` (las tuplas de `skipped` como listas).
- `history()`: `purga.read_history(log_path)`. `adobe_apps()`: `deteccion.running_adobe_apps()`; si lanza `RuntimeError`, se propaga como `ServiceError` con el mismo mensaje. `cache_writing() -> bool`: `cache.is_being_written(cache_dir, ahora)`; sin carpeta, `False`; `OSError` → `ServiceError`. Las dos, sin cerrojo.

## Errores
- Los de arriba. `cache.AnalysisCancelled` y `cache.CacheFolderError` se dejan propagar tal cual.

## Dependencias
- Internas: `bloqueo`, `config`, `deteccion`, `cache`, `proyectos`, `plan`, `purga`. Externas: ninguna.

## Cortes
- `set_keep`, `add_*`, `set_options` guardan la config con escritura atómica (`config.save_config`). La purga escribe historial al final (ver `purga`).

## Criterio de aceptación
1. Arranque sin config y con una ubicación detectada → `cache_dir` = la detectada y guardada en `config.json` de `data_dir`.
2. `analyze` sobre caché sintética con un proyecto reciente (gzip sintético) → vista con filas de proyecto, `media_folder` y especiales; totales coherentes.
3. `set_keep([{"kind":"project","key":ruta,"keep":True}])` → persiste en config (nueva instancia de `Expurgo` la ve) y el plan conserva su caché.
4. `purge` sin simular → `SimulationRequired`; tras `simulate` y otro `set_keep` → `SimulationRequired`; con huella distinta → `SimulationRequired`.
5. `purge` con `running_adobe_apps` devolviendo `["Adobe Premiere Pro.exe"]` → `PurgeBlocked` y nada borrado.
6. Recorrido completo: analizar, conservar un proyecto, simular, purgar → en disco quedan solo la caché del conservado; historial con una línea; `state()["analyzed"]` False tras purgar.
7. `set_cache_dir` a carpeta que no es de caché → `ServiceError`; a una válida → guardada y análisis borrado.
8. Proyecto conservado que ya no existe → fila `missing`, no conserva caché.
9. `add_project_folder` + `refresh_projects` → aparecen sus `.prproj` sin los de `Auto-Save`.
10. `set_options(unreferenced_min_age_days=-1)` → `ServiceError`.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_servicio.py`
