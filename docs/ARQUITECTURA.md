# Arquitectura — Expurgo

## Objetivo y alcance
Hace: limpia de forma selectiva la caché de medios de Adobe Premiere Pro en Windows. Detecta la carpeta de caché, la analiza, enseña qué caché pertenece a qué proyecto o carpeta de medios, deja marcar qué se conserva (se recuerda entre arranques) y purga todo lo demás tras una simulación obligatoria. Guarda «fotos» de la caché en una carpeta de archivo y permite volver a ellas, por entero o en parte, con deshacer. Aplicación de escritorio (ventana pywebview con interfaz HTML) y línea de órdenes con la misma lógica.
No hace: archivos de previsualización de render (`Adobe Premiere Pro Preview Files`), proxies, Mac, purgas con Premiere Pro o Media Encoder abiertos.

## Hechos de la caché en los que se apoya (formato observado en Premiere Pro 2024)
- Carpeta de caché = raíz con subcarpetas `Media Cache` (fichas `.mcdb`), `Media Cache Files` (`.cfa`, `.mpgindex`, `.mcvideoindex`, `.prmdc2` con `-shm`/`-wal`), `Peak Files\AAAA-MM-DD\` (`.pek`) y `Analyzer Cache Files`.
- Cada `.mcdb` es XML UTF-8: `PremiereData/MediaAcceleratorDatabaseEntry[@ObjectID]` con hijos `Item.WinPath1..N` (fichero de caché, 1 o 2) y `OriginalWinPath` (medio original).
- `.prmdc2` = SQLite de metadatos de un proyecto; nombre = `<nombre del proyecto><GUID 36 car.>.prmdc2`.
- `.prproj` = XML comprimido con gzip; los medios están en `<ActualMediaFilePath>` (algunos valores son solo dígitos: se ignoran).
- Registro: `HKCU\Software\Adobe\Common <ver>\Media Cache`, valor `FolderPath`. Por defecto `%APPDATA%\Adobe\Common`.
- Proyectos recientes: `Documents\Adobe\Premiere Pro\<ver>\Profile-*\Adobe Premiere Pro Prefs`, líneas `MRU.Document.N>\\?\<ruta>.prproj<`.

## Módulos
| Módulo | Responsabilidad (una frase) | Depende de | Contrato |
|---|---|---|---|
| `config` | Carpeta portátil de datos y fichero de configuración persistente. | — | docs/modulos/config.md |
| `deteccion` | Encuentra carpetas de caché, proyectos recientes y apps de Adobe abiertas. | — | docs/modulos/deteccion.md |
| `cache` | Inventaria una carpeta de caché: fichas, ficheros y bases de proyecto. | — | docs/modulos/cache.md |
| `proyectos` | Lee los medios de un `.prproj`, con índice persistente. | `cache` (solo `norm`) | docs/modulos/proyectos.md |
| `plan` | Decide, sin tocar disco, qué se conserva y qué se purga, y agrupa para la interfaz. | `cache` | docs/modulos/plan.md |
| `purga` | Ejecuta un plan con seguridad y anota el historial. | `plan`, `cache` (solo `norm`) | docs/modulos/purga.md |
| `fotos` | Guarda, lee, actualiza y borra fotos de la caché en la carpeta de archivo. | `cache` | docs/modulos/fotos.md |
| `recuperacion` | Compara la caché con una foto, la recupera moviendo solo diferencias y lo deshace. | `fotos`, `cache` | docs/modulos/recuperacion.md |
| `grupos` | Atribuye cada fichero de caché a sus proyectos o carpetas de medios, sin tocar disco. | `plan`, `cache`, `fotos` (tipos) | docs/modulos/grupos.md |
| `errores` | Excepciones comunes de los servicios. | — | docs/modulos/servicio_fotos.md |
| `bloqueo` | Cerrojo entre procesos: una sola instancia escribe a la vez en una caché o un archivo de fotos. | `cache` (`norm`), `errores` | docs/modulos/bloqueo.md |
| `servicio_fotos` | Orquesta las fotos con el estado de la sesión; vive en `Expurgo.photos`. | `fotos`, `recuperacion`, `grupos`, `config`, `cache`, `errores` | docs/modulos/servicio_fotos.md |
| `servicio` | Orquesta todo para la interfaz y la línea de órdenes; guarda el estado de la sesión. | todos los anteriores | docs/modulos/servicio.md |
| `cli` | Órdenes `analizar`, `purgar` y `fotos`. | `servicio`, `recuperacion` (y `cache`, `config` para sus errores) | docs/modulos/cli.md |
| `ui` | Ventana pywebview, puente JS↔Python e interfaz HTML/CSS/JS. | `servicio` (y `cache`, `config` para errores y `data_dir`) | docs/modulos/ui.md |

El programa está en `app/`: paquete Python `expurgo/` (un fichero por módulo, `ui` es subpaquete), pruebas en `tests/` e iconos en `recursos/`. En este documento y en los de `modulos/`, las rutas que empiezan por `expurgo/`, `tests/`, `recursos/`, `build/` o `tmp/` parten de `app/`.

Sin dependencias circulares.

## Dependencias entre módulos (firmas exactas)
| Usuario | Proveedor | Firma usada |
|---|---|---|
| proyectos | cache | `norm(path: str) -> str` |
| plan | cache | `CacheInventory`, `McdbEntry`, `CacheFile`, `ProjectDb`, `norm` |
| purga | plan | `Plan` (campos `delete_files`, `delete_mcdb`, `purge_bytes`, `fingerprint`) |
| purga | cache | `norm(path: str) -> str` |
| servicio | config | `Config`, `load_config(path: str \| None = None) -> Config`, `save_config(cfg: Config, path: str \| None = None) -> None`, `data_dir() -> str`, `ConfigError` |
| servicio | deteccion | `find_cache_locations() -> list[CacheLocation]`, `recent_projects() -> list[str]`, `running_adobe_apps() -> list[str]`, `list_projects_in(folder: str) -> list[str]`, `is_cache_folder(path: str) -> bool` |
| servicio | cache | `scan_cache(root, progress=None, cancel=None) -> CacheInventory`, `CacheFolderError`, `AnalysisCancelled`, `norm` |
| servicio | proyectos | `ProjectIndex(index_dir: str)`, `ProjectIndex.media(prproj_path: str) -> frozenset[str]`, `ProjectReadError` |
| servicio | plan | `ProjectInfo`, `Selection`, `build_plan(inv, projects, sel) -> Plan`, `plan_to_dict(plan) -> dict` |
| servicio | purga | `execute_plan(plan, cache_root, use_recycle_bin, log_path, progress=None, cancel=None) -> PurgeResult`, `read_history(log_path: str) -> list[dict]` |
| recuperacion | fotos | `walk_cache(root) -> dict[str, LiveFile]`, `same_content(a, b) -> bool`, `check_files(photo, contents, keys) -> None`, `check_rel(rel) -> None`, `copy_file(source, target, mtime_ns, cancel=None) -> int`, `long_path(path) -> str`, `LiveFile`, `Contents`, `PhotoSummary`, `MANAGED`, `SPACE_MARGIN`, `PhotoError` |
| grupos | plan | `build_plan(inv, projects, sel) -> Plan`, `media_prefix(original_path) -> str`, `ProjectInfo`, `Selection` |
| grupos | fotos | `Contents`, `Group`, `LiveFile` |
| servicio_fotos | fotos | `create_photo`, `update_photo`, `delete_photo`, `list_photos`, `get_photo`, `load_contents`, `walk_cache`, `same_content`, `PhotoError` (firmas en su contrato) |
| servicio_fotos | recuperacion | `compare`, `restore`, `has_pending`, `recover_pending`, `undo_info`, `undo`, `discard_undo`, `RestoreError` (firmas en su contrato) |
| servicio_fotos | grupos | `describe(live, inv, projects) -> Contents`, `kept_keys(inv, projects, sel) -> frozenset[str]`, `subset(contents, keys) -> Contents` |
| servicio | servicio_fotos | `PhotoService(owner)`, `settle_pending() -> str`, `dirt(live) -> dict \| None` |
| servicio, servicio_fotos | bloqueo | `exclusive(*paths) -> ContextManager[None]`; `errores.Busy` si otro proceso las tiene |
| servicio | deteccion | `split_database(cache_dir: str) -> str` (carpeta de fichas si está en otro sitio; `""` si no) |
| cli, ui | servicio | `Expurgo` y sus métodos (contrato servicio); `Expurgo.photos` (contrato servicio_fotos) |
| cli, ui | cache, config | `CacheFolderError`, `AnalysisCancelled`, `ConfigError`, `data_dir()` (solo para informar errores) |

## Integración
Punto de entrada: `python -m expurgo` (sin argumentos abre la ventana; con `analizar`, `purgar` o `fotos` usa la línea de órdenes: `python -m expurgo fotos listar|crear|recuperar`). Empaquetado: `build.ps1` → PyInstaller onedir en `build/dist/Expurgo/` (`Expurgo.exe` sin consola y `expurgo-cli.exe` con consola, mismo `_internal`); despliegue a la carpeta configurada en `build.ps1` (variable `$deploy`): espejo solo de `_internal` y copia de los `.exe`, sin tocar `datos\`, `Cache_Archivo\` ni nada más. Icono `recursos/expurgo.ico` (SVG en `recursos/`), también usado por la ventana.
Configuración y datos: `<carpeta del programa>\datos\` (`config.json`, `indice\`, `purgas.log`, `fotos.log`). Fotos en `<carpeta del programa>\Cache_Archivo\` salvo que se elija otra carpeta. Nunca en `%APPDATA%`: la carpeta del programa es portátil. `EXPURGO_DATOS` sustituye la ruta (pruebas).
Pruebas de integración previstas: caché sintética en `tmp_path` (fichas, `.cfa`, `.pek`, `.prmdc2`, huérfanas, sin ficha, viejas y nuevas) + `.prproj` sintéticos gzip → analizar, conservar uno, simular, purgar → comprobar disco y `purgas.log`; purga rechazada con app de Adobe abierta, sin simulación o con selección cambiada; ruta fuera de la caché nunca borrada. Fotos: analizar, conservar, crear foto limpia (referencia), ensuciar la caché, analizar y medir suciedad, comparar, recuperar y deshacer; crear foto completa, purgar y recuperar todo lo purgado; recuperación parcial y modo conservar; apps de Adobe abiertas rechazan crear, actualizar, recuperar y deshacer sin tocar disco; fichero ajeno en la raíz sobrevive a recuperar y deshacer; línea de órdenes `fotos crear|listar|recuperar` sin y con `--ejecutar`; la foto lleva `descripcion.md` legible y carpeta `AAAA.MM.DD - nombre`.

## Interfaz de usuario
Diseño: tema grafito (panel tipo btop) con la paleta en `expurgo/ui/web/tema.css`; la paleta vive en variables CSS de un solo bloque `:root` para poder cambiarla sin tocar la estructura.
Pantalla principal con paneles: 1 carpeta de caché (selector de las detectadas, Cambiar…, Analizar, progreso, Cancelar), 2 proyectos y carpetas de medios con casillas «conservar» (grupos de tres estados), 3 mapa de la caché, 4 Peak Files por día, 5 resumen (conserva / purga, Simular purga, Purgar), 6 registro. En la cabecera, en lugar del subtítulo fijo, medidor de suciedad (barra y texto con ficheros y bytes que sobran o faltan respecto a la foto de referencia, límite configurable en GB y aviso al superarlo) y botones «Fotos» y «Volver al estado limpio». Barra inferior: estado de Premiere/Media Encoder, última purga, atajos.
Vista Fotos (capa fija sobre la pantalla principal, conserva la barra de estado): panel 7 carpeta de archivo (ruta, Cambiar…, Usar la predeterminada, límite de aviso y Cerrar); 8 fotos (lista con referencia, tipo, tamaño, ficheros y errores; Nueva foto); 9 detalle (datos de la foto, grupos por proyecto, carpeta de medios o especiales con ficheros, medios y tamaño; Recuperar, Actualizar, Marcar o quitar referencia, Buscar medios desaparecidos y Borrar), que cambia a nueva foto, pasos 1 y 2 de recuperar (toda la foto, respetando «conservar» o solo algunos grupos; reparto de lo que se quita y lo que se trae) y medios desaparecidos; 10 última recuperación (foto, fecha, tamaño y Deshacer o Liberar espacio).
Estados: sin carpeta; carpeta sin analizar; analizando (progreso, cancelable); analizado; simulado (Purgar activo); purgando; purgado (resultado e historial); error (mensaje en el registro y aviso). Purgar se desactiva si cambia la selección tras simular o si hay una app de Adobe abierta. En Fotos: sin fotos; foto con error; detalle, nueva foto, comparación y medios desaparecidos; crear, actualizar, recuperar y deshacer bloqueados con app de Adobe abierta (comparar, detalle, borrar y liberar siguen disponibles), y sin análisis se bloquean crear, actualizar y el modo conservar; una recuperación pendiente bloquea las operaciones que tocan la caché.

## Decisiones de diseño
- **Ante la duda no se borra.** `Plan.blockers` reúne los motivos por los que no se sabe con certeza qué conservar (proyecto marcado ausente o ilegible, fichas en otra carpeta); con alguno, simular vale y purgar no. Antes de borrar se vuelve a comprobar que proyectos y caché siguen como en la simulación.
- Interfaz HTML en pywebview — permite dar el acabado visual de la interfaz con Python.
- Conservar = unión de proyectos marcados y prefijos de carpeta de medios marcados — un medio se conserva si lo usa cualquier proyecto marcado.
- Proyectos listados = recientes de Premiere ∪ añadidos a mano ∪ `.prproj` de carpetas añadidas (sin `Auto-Save`) ∪ conservados — leer cientos de proyectos en cada análisis es inviable; el índice evita releer.
- Fichas huérfanas se purgan siempre; caché sin ficha solo con más de 30 días (configurable).
- Borrado definitivo por defecto; papelera opcional.
- Purgar solo ejecuta el plan exacto de la última simulación (huella SHA-256).
- Toda ruta a borrar debe estar dentro de la carpeta de caché; si no, se omite.
- Foto = carpeta normal con los ficheros tal cual, un inventario y un `.md`; se puede leer y copiar sin el programa.
- Recuperar mueve solo las diferencias; el resultado es el mismo que borrar todo e implantar la foto. Lo desplazado se guarda dentro de la raíz de la caché (mismo volumen: renombrar, no copiar) hasta la siguiente recuperación.
- Un diario en disco permite volver atrás si el proceso muere a mitad de una recuperación.
- Enlaces duros solo entre fotos, nunca con la caché viva: una escritura de Premiere en el fichero estropearía la foto.
- Las fotos solo tratan las cuatro subcarpetas conocidas: la raíz por defecto de Adobe contiene otros datos.
- Identidad de un fichero por ruta, tamaño y fecha, sin calcular resúmenes del contenido.
