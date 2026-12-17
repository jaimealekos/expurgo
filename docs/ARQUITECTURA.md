# Arquitectura — Expurgo

## Objetivo y alcance
Hace: limpia de forma selectiva la caché de medios de Adobe Premiere Pro en Windows. Detecta la carpeta de caché, la analiza, enseña qué caché pertenece a qué proyecto o carpeta de medios, deja marcar qué se conserva (se recuerda entre arranques) y purga todo lo demás tras una simulación obligatoria. Aplicación de escritorio (ventana pywebview con interfaz HTML) y línea de órdenes con la misma lógica.
No hace: archivos de previsualización de render (`Adobe Premiere Pro Preview Files`), proxies, Mac, purgas con Premiere Pro o Media Encoder abiertos.

## Hechos de la caché en los que se apoya (medidos sobre una caché real de Premiere Pro 2024)
- Carpeta de caché = raíz con subcarpetas `Media Cache` (fichas `.mcdb`), `Media Cache Files` (`.cfa`, `.mpgindex`, `.mcvideoindex`, `.prmdc2` con `-shm`/`-wal`), `Peak Files\AAAA-MM-DD\` (`.pek`) y `Analyzer Cache Files`.
- Cada `.mcdb` es XML UTF-8: `PremiereData/MediaAcceleratorDatabaseEntry[@ObjectID]` con hijos `Item.WinPath1..N` (fichero de caché, 1 o 2) y `OriginalWinPath` (medio original).
- `.prmdc2` = SQLite de metadatos de un proyecto; nombre = `<nombre del proyecto><GUID 36 car.>.prmdc2`.
- `.prproj` = XML comprimido con gzip; los medios están en `<ActualMediaFilePath>` (algunos valores son solo dígitos: se ignoran).
- Registro: `HKCU\Software\Adobe\Common <ver>\Media Cache`, valor `FolderPath`. Por defecto `%APPDATA%\Adobe\Common`.
- Proyectos recientes: `Documents\Adobe\Premiere Pro\<ver>\Profile-*\Adobe Premiere Pro Prefs`, líneas `MRU.Document.N>\\?\<ruta>.prproj<`.

## Módulos
| Módulo | Responsabilidad (una frase) | Nivel | Depende de | Contrato |
|---|---|---|---|---|
| `config` | Carpeta portátil de datos y fichero de configuración persistente. | trivial | — | docs/modulos/config.md |
| `deteccion` | Encuentra carpetas de caché, proyectos recientes y apps de Adobe abiertas. | normal | — | docs/modulos/deteccion.md |
| `cache` | Inventaria una carpeta de caché: fichas, ficheros y bases de proyecto. | normal | — | docs/modulos/cache.md |
| `proyectos` | Lee los medios de un `.prproj`, con índice persistente. | normal | `cache` (solo `norm`) | docs/modulos/proyectos.md |
| `plan` | Decide, sin tocar disco, qué se conserva y qué se purga, y agrupa para la interfaz. | normal | `cache` | docs/modulos/plan.md |
| `purga` | Ejecuta un plan con seguridad y anota el historial. | normal | `plan`, `cache` (solo `norm`) | docs/modulos/purga.md |
| `servicio` | Orquesta todo para la interfaz y la línea de órdenes; guarda el estado de la sesión. | normal | todos los anteriores | docs/modulos/servicio.md |
| `cli` | Órdenes `analizar` y `purgar`. | trivial | `servicio` (y `cache`, `config` para sus errores) | docs/modulos/cli.md |
| `ui` | Ventana pywebview, puente JS↔Python e interfaz HTML/CSS/JS. | normal | `servicio` (y `cache`, `config` para errores y `data_dir`) | docs/modulos/ui.md |

Paquete Python `expurgo/` (un fichero por módulo, `ui` es subpaquete). Pruebas en `tests/`.

## Orden de implementación
1. `config`, `deteccion`, `cache` (en paralelo; sin dependencias).
2. `proyectos`, `plan` (en paralelo).
3. `purga`.
4. `servicio`.
5. `cli`, `ui` (en paralelo).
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
| cli, ui | servicio | `Expurgo` y sus métodos (contrato servicio) |
| cli, ui | cache, config | `CacheFolderError`, `AnalysisCancelled`, `ConfigError`, `data_dir()` (solo para informar errores) |

## Integración
Punto de entrada: `python -m expurgo` (sin argumentos abre la ventana; con `analizar` o `purgar` usa la línea de órdenes). Empaquetado: `build.ps1` → PyInstaller onedir en `build/dist/Expurgo/` (`Expurgo.exe` sin consola y `expurgo-cli.exe` con consola, mismo `_internal`); despliegue: espejo a la carpeta configurada en `build.ps1` (variable `$deploy`) conservando su `datos\`. Icono `recursos/expurgo.ico` (SVG en `recursos/`), también usado por la ventana.
Configuración y datos: `<carpeta del programa>\datos\` (`config.json`, `indice\`, `purgas.log`). Nunca en `%APPDATA%`: la carpeta del programa es portátil y sobrevive a formatear Windows. `EXPURGO_DATOS` sustituye la ruta (pruebas).
Pruebas de integración previstas: caché sintética en `tmp_path` (fichas, `.cfa`, `.pek`, `.prmdc2`, huérfanas, sin ficha, viejas y nuevas) + `.prproj` sintéticos gzip → analizar, conservar uno, simular, purgar → comprobar disco y `purgas.log`; purga rechazada con app de Adobe abierta, sin simulación o con selección cambiada; ruta fuera de la caché nunca borrada.

## Interfaz de usuario
Diseño: tema grafito (panel tipo btop) con la paleta en `expurgo/ui/web/tema.css`; la paleta vive en variables CSS de un solo bloque `:root` para poder cambiarla sin tocar la estructura.
Pantalla única con paneles: 1 carpeta de caché (selector de las detectadas, Cambiar…, Analizar, progreso, Cancelar), 2 proyectos y carpetas de medios con casillas «conservar» (grupos de tres estados), 3 mapa de la caché, 4 Peak Files por día, 5 resumen (conserva / purga, Simular purga, Purgar), 6 registro. Barra inferior: estado de Premiere/Media Encoder, última purga, atajos.
Estados: sin carpeta; carpeta sin analizar; analizando (progreso, cancelable); analizado; simulado (Purgar activo); purgando; purgado (resultado e historial); error (mensaje en el registro y aviso). Purgar se desactiva si cambia la selección tras simular o si hay una app de Adobe abierta.

## Decisiones de diseño
- Interfaz HTML en pywebview — permite dar el acabado visual de la interfaz con Python.
- Conservar = unión de proyectos marcados y prefijos de carpeta de medios marcados — un medio se conserva si lo usa cualquier proyecto marcado.
- Proyectos listados = recientes de Premiere ∪ añadidos a mano ∪ `.prproj` de carpetas añadidas (sin `Auto-Save`) ∪ conservados — leer cientos de proyectos en cada análisis es inviable; el índice evita releer.
- Fichas huérfanas se purgan siempre; caché sin ficha solo con más de 30 días (configurable).
- Borrado definitivo por defecto; papelera opcional.
- Purgar solo ejecuta el plan exacto de la última simulación (huella SHA-256).
- Toda ruta a borrar debe estar dentro de la carpeta de caché; si no, se omite.
