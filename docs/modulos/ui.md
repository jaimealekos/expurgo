# Módulo `ui`

Nivel: normal.
Responsabilidad: ventana de escritorio (pywebview) con la interfaz HTML/CSS/JS de Expurgo y el puente entre JavaScript y `servicio.Expurgo`.

## Ficheros
- Código: `expurgo/ui/__init__.py` (vacío), `expurgo/ui/app.py` (ventana y `Api`), `expurgo/ui/web/index.html`, `expurgo/ui/web/estilo.css`, `expurgo/ui/web/tema.css`, `expurgo/ui/web/app.js`.
- Pruebas: `tests/test_ui_api.py` (la clase `Api` con una ventana falsa, sin pywebview real) y `tests/ui_demo.js` (datos simulados para generar `tmp/ui_demo.html` con `tests/make_ui_demo.py`, que carga los ficheros de `expurgo/ui/web/` con una `pywebview.api` simulada; sirve para capturas en un navegador headless).
- Referencia visual: la interfaz de `expurgo/ui/web/` y la captura `docs/captura.png`.

## Diseño
- Estructura: cabecera con marca EXPURGO; panel 1 carpeta de caché; panel 2 proyectos (lista con casillas); panel 3 mapa de la caché (treemap); panel 4 Peak Files por día (barras, escala logarítmica); panel 5 resumen (Se conserva / Se purga, barra proporcional, barra ampliada de lo que se purga, Simular purga, Purgar); panel 6 registro; barra inferior de estado y atajos.
- Sin barra de título dibujada en HTML: la ventana usa el marco nativo de Windows (título «Expurgo»). Tras crearla, barra de título oscura con `DwmSetWindowAttribute(hwnd, 20, 1)` vía `ctypes`; si falla, se escribe un aviso en el registro de la interfaz y se sigue.
- **Toda la paleta** en `tema.css`, un único bloque `:root { --… }` (tema grafito). `estilo.css` solo usa variables, ningún color literal. Cambiar de tema = sustituir `tema.css`.
- Tipografía: `"Cascadia Code", "Cascadia Mono", Consolas, monospace`. Sin recursos remotos.
- Accesibilidad: contraste AA, foco visible, lo que se purga se distingue sin color (rayado + texto «purga»), `prefers-reduced-motion` desactiva animaciones.
- Ventana: 1280x800 por defecto, mínimo 1100x700, redimensionable; el diseño se adapta (la lista y el registro se desplazan, los paneles no se solapan).

## Puente Python (`expurgo/ui/app.py`)
```python
class Api:
    def __init__(self, service: Expurgo, emit: Callable[[dict], None], dialogs: Dialogs) -> None
    # Métodos llamados desde JS (pywebview js_api). Todos devuelven dict/list JSON o {"error": mensaje}.
    def get_state(self) -> dict          # {"state", "locations", "history", "apps"}
    def choose_cache_dir(self) -> dict   # diálogo de carpeta; cancelado → {"cancelled": True}; si no → set_cache_dir
    def set_cache_dir(self, path: str) -> dict
    def analyze(self) -> dict            # arranca hilo; devuelve {"started": True}; si ya hay tarea → {"error": "Ya hay una tarea en curso."}
    def cancel(self) -> dict             # activa el Event de la tarea en curso
    def set_keep(self, changes: list) -> dict          # vista (síncrono)
    def add_project(self) -> dict        # diálogo de fichero .prproj; luego refresh_projects en hilo
    def add_project_folder(self) -> dict # diálogo de carpeta; luego refresh_projects en hilo
    def remove_project(self, path: str) -> dict        # luego refresh_projects en hilo
    def set_options(self, options: dict) -> dict
    def simulate(self) -> dict
    def purge(self, fingerprint: str) -> dict          # hilo; al acabar, analyze automático
    def history(self) -> list
    def adobe_apps(self) -> dict         # {"apps": [...]} (la interfaz lo consulta cada 5 s)

class Dialogs(Protocol):
    def pick_folder(self) -> str | None
    def pick_project(self) -> str | None

def run() -> None   # crea Expurgo, la ventana (webview.create_window con js_api=Api) y webview.start()
```
- Tareas largas (analyze, refresh_projects, purge) en un `threading.Thread(daemon=True)`; solo una a la vez. Emiten eventos con `emit(dict)`:
  - `{"type": "progress", "phase": "ficheros"|"fichas"|"proyectos"|"purga", "done": n, "total": n}`
  - `{"type": "analysis", "view": <vista de servicio>}`
  - `{"type": "purge", "result": <resultado>}`
  - `{"type": "log", "level": "info"|"ok"|"warn"|"error", "text": str}`
  - `{"type": "error", "message": str}` y `{"type": "cancelled"}`
  - `{"type": "busy", "value": bool}` al empezar y acabar cada tarea.
- En `run()`, `emit` = `window.evaluate_js("window.expurgo.onEvent(" + json.dumps(evento) + ")")`. Las excepciones de `ServiceError`, `CacheFolderError`, `ConfigError`, `AnalysisCancelled` se convierten en eventos/`{"error"}` con su mensaje; cualquier otra excepción también, con su tipo y mensaje, y además se escribe en `<data_dir>/errores.log`. Nunca se tragan.
- Diálogos reales: `window.create_file_dialog(webview.FOLDER_DIALOG)` y `webview.OPEN_DIALOG` con `file_types=("Proyectos de Premiere (*.prproj)",)`.

## Interfaz (`app.js`)
- Al cargar (`pywebviewready`): `get_state()`; pinta carpeta, selector de ubicaciones detectadas (cada una con su `source`), última purga, estado de apps. Si hay carpeta, lanza `analyze()` automáticamente.
- Panel 1: selector de ubicaciones + «Cambiar…» (`choose_cache_dir`) + «Analizar» (pasa a «Cancelar» mientras hay tarea) + barra de progreso por fase + línea «análisis: N fichas · N ficheros · X GB · T s».
- Panel 2: filas de `view.plan.rows` agrupadas por `group` en el orden recibido (grupos de proyectos, luego «Medios sin proyecto», luego «Especiales»). Cada grupo plegable con casilla de tres estados (marca/desmarca todas sus filas en un solo `set_keep`). Filas `project` y `media_folder` con casilla «conservar» (`set_keep`); especiales sin casilla (orphans muestra `[×]` y «siempre»). Columnas: conservar, nombre, barra de tamaño relativa, tamaño, medios, estado (`conserva` / `purga` / `no encontrado` / `error`), y `note` como `title`. Botones «Añadir proyecto…», «Añadir carpeta…»; en filas de proyectos añadidos a mano, «quitar». Teclado: flechas para moverse, Espacio conserva/desconserva.
- Panel 3: treemap (algoritmo squarified simple en JS) de filas con `bytes > 0`; conservadas en color sólido, purgadas rayadas.
- Panel 4: barras de `view.plan.peak_days` en escala logarítmica con etiquetas de día y tamaño.
- Panel 5: «Se conserva» y «Se purga» (`keep_bytes`, `purge_bytes`, `orphan_mcdb`), porcentaje, barras; opciones «Mandar a la papelera» (casilla) y «Caché sin ficha: purgar con más de [N] días» (`set_options`); «Simular purga» → `simulate()` y muestra nº de ficheros y fichas y una muestra de rutas en el registro; «Purgar» desactivado hasta simular, desactivado si hay app de Adobe abierta o tarea en curso; primera pulsación cambia a «Confirmar purga de X» durante 5 s, segunda pulsación → `purge(fingerprint)`. Cualquier `set_keep`/`set_options` invalida la simulación en la interfaz.
- Panel 6: registro con hora `HH:MM:SS.mmm`, nivel coloreado y texto; guarda las últimas 500 líneas.
- Barra inferior: «Premiere Pro cerrado ✓» o «Abierto: <apps> — no se puede purgar» (aviso), «última purga: <fecha> · <tamaño>» o «nunca», atajos (`a` analizar, `s` simular, `p` purgar, `Espacio` conservar, `↑↓` moverse).
- Formato de tamaños como en la CLI: base 1024, coma decimal, dos decimales (`12,08 GB`).

## Errores
- Todo error llega al registro (nivel error) y, si bloquea la acción, a un aviso visible en el panel afectado.

## Dependencias
- Internas: `servicio`, `config`, `cache`. Externas: `pywebview==6.2.1`.

## Criterio de aceptación
1. `Api.analyze` con servicio falso: emite `busy true`, `progress`, `analysis`, `busy false` en ese orden; una segunda llamada mientras corre → `{"error": ...}`.
2. `Api.cancel` durante el análisis → evento `cancelled` y `busy false`.
3. Excepción `ServiceError` en `simulate` → `{"error": mensaje}`; excepción inesperada en un hilo → evento `error` y línea en `errores.log`.
4. `choose_cache_dir` con diálogo que devuelve `None` → `{"cancelled": True}`; con ruta → llama a `set_cache_dir`.
5. `purge` correcto → evento `purge` y después un `analysis` nuevo.
6. `tests/ui_demo.html` abierto en Edge headless a 1280x800 y a 1100x700: sin errores de consola, todos los paneles visibles y sin solaparse; marcar una casilla llama a `set_keep` simulado y actualiza resumen y treemap; «Purgar» desactivado antes de simular.
7. `estilo.css` no contiene colores literales (`#`, `rgb(`, `hsl(`) fuera de `tema.css`.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_ui_api.py`
