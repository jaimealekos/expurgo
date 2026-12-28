# Módulo `ui`

Responsabilidad: ventana de escritorio (pywebview) con la interfaz HTML/CSS/JS de Expurgo y el puente entre JavaScript y `servicio.Expurgo`.

## Ficheros
- Código: `expurgo/ui/__init__.py` (vacío), `expurgo/ui/app.py` (ventana y `Api`), `expurgo/ui/web/index.html`, `expurgo/ui/web/estilo.css`, `expurgo/ui/web/tema.css`, `expurgo/ui/web/app.js`, `consulta.js` (pestañas de consulta), `acerca.js` (marca de la cabecera y «Acerca de») y `marca.js` (motor de la marca, fichero generado).
- Pruebas: `tests/test_ui_api.py` (la clase `Api` con una ventana falsa, sin pywebview real) y `tests/ui_demo.js` (datos simulados para generar `tmp/ui_demo.html` con `tests/make_ui_demo.py`, que carga los ficheros de `expurgo/ui/web/` con una `pywebview.api` simulada; sirve para capturas en un navegador headless).
- Referencia visual: la interfaz de `expurgo/ui/web/` y la captura `docs/screenshots/01-ventana.png`.

## Diseño
- Estructura, de arriba abajo: cabecera (marca animada, suciedad y Fotos); origen (carpeta de caché, resumen del análisis y «Analizar»); balance (se conserva / se purga y barra proporcional); a la izquierda, proyectos; a la derecha, pestañas de consulta (mapa, Peak Files por día en escala logarítmica, registro con su cuenta de avisos) y purga (detalle, opciones, simular y purgar); barra inferior de estado y atajos. Los números de panel que siguen son los nombres internos: 1 origen, 2 proyectos, 3 mapa, 4 Peak Files, 5 balance y purga, 6 registro.
- Marca: entera y quieta en reposo. Con el puntero encima, el viento se lleva las semillas; al salir, también a mitad del vuelo, la cabeza se abre de nuevo desde el capullo. Con el foco del teclado, un solo soplo. Es el botón de «Acerca de», una ventana modal donde los atajos de la aplicación no actúan. Con movimiento reducido no se anima.
- Acento verde de la marca = se conserva y foco; rojo y rayado = se purga.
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
    def about(self) -> dict              # {"version", "synopsis", "description", "repository"}, de expurgo/__init__.py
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
    def adobe_apps(self) -> dict         # {"apps", "writing", "writing_error"} (la interfaz lo consulta cada 5 s, también con una tarea en curso)

class Dialogs(Protocol):
    def pick_folder(self) -> str | None
    def pick_project(self) -> str | None

def run() -> None   # crea Expurgo, la ventana (webview.create_window con js_api=Api) y webview.start()
```
- Tareas largas (analyze, refresh_projects, purge) en un `threading.Thread(daemon=True)`; solo una a la vez. Emiten eventos con `emit(dict)`:
  - `{"type": "progress", "phase": "ficheros"|"fichas"|"proyectos"|"purga", "done": n, "total": n}`
  - `{"type": "analysis", "view": <vista de servicio>}`
  - `{"type": "purge", "result": <resultado>}`; con `cancelled`, la interfaz avisa de purga parcial y el análisis posterior se hace igualmente
  - `{"type": "log", "level": "info"|"ok"|"warn"|"error", "text": str}`
  - `{"type": "error", "message": str}` y `{"type": "cancelled"}`
  - `{"type": "busy", "value": bool}` al empezar y acabar cada tarea.
- Al cerrar la ventana con una tarea viva, `events.closing` devuelve `False` (impide el cierre), activa la cancelación y rechaza tareas nuevas con `{"error": "La ventana se está cerrando."}`. `CloseCoordinator` avisa en el registro desde otro hilo (nunca llama a `evaluate_js` desde el hilo de la ventana dentro de `closing`) y cierra con `window.destroy()` cuando la tarea termina. Sin tarea, permite el cierre.
- En `run()`, `emit` = `window.evaluate_js("window.expurgo.onEvent(" + json.dumps(evento) + ")")`. Las excepciones de `ServiceError`, `CacheFolderError`, `ConfigError`, `AnalysisCancelled` se convierten en eventos/`{"error"}` con su mensaje; cualquier otra excepción también, con su tipo y mensaje, y además se escribe en `<data_dir>/errores.log`. Nunca se tragan.
- Diálogos reales: `window.create_file_dialog(webview.FOLDER_DIALOG)` y `webview.OPEN_DIALOG` con `file_types=("Proyectos de Premiere (*.prproj)",)`.

## Interfaz (`app.js`)
- Al cargar (`pywebviewready`): `get_state()`; pinta carpeta, selector de ubicaciones detectadas (cada una con su `source`), última purga, estado de apps. Si hay carpeta, lanza `analyze()` automáticamente.
- Panel 1: selector de ubicaciones + «Cambiar…» (`choose_cache_dir`) + «Analizar» (pasa a «Cancelar» mientras hay tarea) + barra de progreso por fase + línea «análisis: N fichas · N ficheros · X GB · T s».
- Panel 2: filas de `view.plan.rows` agrupadas por `group` en el orden recibido (grupos de proyectos, luego «Medios sin proyecto», luego «Especiales»). Cada grupo plegable con casilla de tres estados (marca/desmarca todas sus filas en un solo `set_keep`). Filas `project` y `media_folder` con casilla «conservar» (`set_keep`); especiales sin casilla (orphans muestra `[×]` y «siempre»). Columnas: conservar, nombre, barra de tamaño relativa, tamaño, medios, estado (`conserva` / `purga` / `falta` / `error`), y `note` como `title`. Botones «Añadir proyecto…», «Añadir carpeta…»; en filas de proyectos añadidos a mano, «quitar». Teclado: flechas para moverse, Espacio conserva/desconserva.
  - Columna «actualizado», entre «medios» y «estado»: `row.updated` en hora local como `yy.mm.dd hh:mm:ss`; `—` si es 0. En la fila de grupo, la fecha más reciente de sus filas.
  - Orden: cada título de columna (cons., proyecto, caché, tamaño, medios, actualizado, estado) es un botón. Clics seguidos en el mismo: ascendente (▲), descendente (▼), orden original del plan. Otra columna empieza en ascendente. No se guarda: al abrir el programa, orden original; se mantiene al reanalizar o marcar.
  - Se ordenan las filas dentro de cada grupo y los grupos según su primera fila ya ordenada (por «proyecto», según el nombre del grupo). «Especiales» queda siempre al final. Las filas sin fecha van al final de su grupo en los dos sentidos, y los grupos sin ninguna fecha, tras los demás. Empates: orden original. Textos con `localeCompare` en español y números naturales (`2` antes que `10`).
  - Las flechas recorren las filas en el orden visible. Mapa y barras no cambian con el orden.
  - Tamaño mostrado (columnas «caché» y «tamaño», su orden y la suma del grupo): `bytes` en filas conservadas, `freed_bytes` en las demás. `title` de la celda de tamaño cuando ambos difieren: «de <bytes> que usa; el resto se conserva».
  - Estado `shared`: texto «compartida», en tono neutro (`--dim`, no el de purga), también su punto. Grupo sin filas conservadas: «compartida» si todas sus filas marcables son `shared`; si no, «purga».
  - Ventanita de la fila: si `freed_bytes < bytes` y no se conserva, el pie dice «libera <freed_bytes> de <bytes>» en lugar del tamaño. La nota (`note`) ya se muestra.
- Panel 3: treemap (algoritmo squarified simple en JS) sin repetir ficheros: por fila, un bloque sólido de `map_keep_bytes` y uno rayado de `map_purge_bytes`, los que sean mayores que 0. Las barras del panel 5 usan los mismos dos valores (la de detalle, solo `map_purge_bytes`).
- Panel 4: barras de `view.plan.peak_days` en escala logarítmica con etiquetas de día y tamaño.
- Panel 5: «Se conserva» y «Se purga» (`keep_bytes`, `purge_bytes`, `orphan_mcdb`), porcentaje, barras; opciones «Mandar a la papelera» (casilla) y «Caché sin ficha: purgar con más de [N] días» (`set_options`); «Simular purga» → `simulate()` y muestra nº de ficheros y fichas y una muestra de rutas en el registro; «Purgar» desactivado hasta simular, desactivado si hay app de Adobe abierta, tarea en curso o `plan.blockers` no vacía (`view.plan.blockers` o resultado de `simulate`; clave ausente = lista vacía). Los `blockers` se muestran en `#sumHint` con texto escapado. Cualquier `set_keep`/`set_options`/alta o baja de proyecto invalida la simulación en la interfaz. Primera pulsación cambia a «Confirmar purga de X» durante 5 s, segunda pulsación → `purge(fingerprint)`. El resultado de `purge` con `warning` se escribe como aviso (nivel `warn`) en el registro.
- Panel 6: registro con hora `HH:MM:SS.mmm`, nivel coloreado y texto; guarda las últimas 500 líneas.
- Confirmaciones de dos pasos (Purgar en la ventana principal; Borrar foto, Recuperar y Liberar espacio en Fotos): función compartida `allowTwoStepPress(ev, armedAt)` con constante `TWO_STEP_MIN_MS = 600`. Ignora autorrepetición de tecla (`ev.repeat`), doble clic (`ev.detail > 1`) y confirmaciones antes de 600 ms desde que se armó.
- Tareas de la ventana principal: `state.busy` solo lo fija el evento `busy`; mientras la llamada de arranque está pendiente, un `state.pendingStart` evita lanzar otra. Si `busy false` llega antes de resolverse la promesa, la interfaz queda libre.
- Al añadir o quitar proyectos/carpetas, al arrancar la actualización se invalida la simulación (`simulated`, `fingerprint` y confirmación armada). Si `set_cache_dir` falla, el selector vuelve a pintar la carpeta actual. Cualquier error de una tarea va al panel de la última acción; `cancel` no cambia `lastAction`. `swallowClick` solo se activa con `ev.button === 0`. Si falla `about()`, el error se escribe en el registro.
- Barra inferior: dos luces, visibles también en la vista Fotos: roja «Premiere abierto» (apagada: «Premiere cerrado») y ámbar «escribiendo caché» (apagada: «sin escribir caché»; solo se enciende con la roja), «última purga: <fecha> · <tamaño>» o «nunca», atajos (`a` analizar, `s` simular, `p` purgar, `Espacio` conservar, `↑↓` moverse).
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
