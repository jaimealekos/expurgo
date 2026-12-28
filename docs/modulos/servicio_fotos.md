# Módulo `servicio_fotos`

Responsabilidad: orquestar las fotos (crear, listar, comparar, recuperar, deshacer, referencia y medidor) para la interfaz y la línea de órdenes, con diccionarios aptos para JSON.

## Ficheros
- Código: `expurgo/servicio_fotos.py` y `expurgo/errores.py`; `expurgo/servicio.py`, `expurgo/config.py`, `.gitignore` y `build.ps1`.
- Pruebas: `tests/test_servicio_fotos.py`; ampliar `tests/test_config.py`.

## Lo que usa de otros módulos
- `errores.py`: `ServiceError`, `NotAnalyzed`, `SimulationRequired`, `PurgeBlocked` se mueven aquí; `servicio` las importa y siguen accesibles como `servicio.ServiceError`, etc. (misma clase). Evita la importación circular.
- `config.Config`: campos nuevos `archive_dir: str = ""` (vacío = carpeta por defecto), `reference_photo: str = ""` (título) y `dirt_limit_gb: int = 5` (0 = sin aviso; entero ≥ 0, `bool` no vale). Constante `ARCHIVE_FOLDER = "Cache_Archivo"` y función `default_archive_dir() -> str` = `<app_dir()>\Cache_Archivo`. Misma validación y errores que los campos actuales. Un `config.json` antiguo sin ellos sigue siendo válido.
- `servicio.Expurgo`: `self.photos = PhotoService(self)`. Al empezar `analyze` y `purge`, con el lock ya tomado, se llama a `self.photos.settle_pending()`; en `analyze` el mensaje no vacío va a `warnings` de la vista. `analyze` guarda `self._snapshot = fotos.walk_cache(cache_dir)`, tomado justo **antes** de `scan_cache`; `_clear_analysis` lo borra. La vista gana `"dirt"`: `photos.dirt(self._snapshot)`. Un `fotos.PhotoError` al tomar la instantánea o al medir va a `warnings`, deja `dirt` en `None` y no impide analizar.
- `config.save_config`: un `OSError` al escribir sale como `ConfigError` con la ruta y la causa.
- `fotos.list_photos`: un `OSError` al leer el archivo sale como `PhotoError` con la ruta y la causa.
- `build.ps1`: el despliegue deja de usar `/MIR` sobre toda la carpeta (borraría `Cache_Archivo` y cualquier carpeta de fotos que el usuario ponga ahí). Queda: espejo solo de `_internal` (`robocopy <dist>\Expurgo\_internal <deploy>\_internal /MIR …`) y copia de los dos `.exe`. Comentario que explique el motivo.
- `.gitignore`: `Cache_Archivo/`.

## Interfaz pública
```python
class PhotoService:
    def __init__(self, owner: "servicio.Expurgo") -> None
    # Con el lock del dueño YA tomado (los llama Expurgo):
    def settle_pending(self) -> str
    def dirt(self, live: dict[str, fotos.LiveFile]) -> dict | None
    # Públicos (toman el lock del dueño):
    def overview(self) -> dict
    def set_archive_dir(self, path: str) -> dict
    def set_dirt_limit(self, gigabytes: int) -> dict
    def set_reference(self, title: str) -> dict            # "" la quita
    def create(self, name: str, clean: bool, note: str, progress=None, cancel=None) -> dict
    def update(self, title: str, progress=None, cancel=None) -> dict
    def delete(self, title: str) -> dict
    def detail(self, title: str) -> dict
    def missing_media(self, title: str, progress=None, cancel=None) -> dict
    def compare(self, title: str, mode: str, groups: list[dict] | None = None, progress=None, cancel=None) -> dict
    def restore(self, fingerprint: str, progress=None, cancel=None) -> dict
    def undo(self, title: str, created: str) -> dict
    def discard_undo(self, title: str, created: str) -> dict
```
`progress(fase, hechos, total)` y `cancel` como en `servicio`. Los módulos se importan enteros (`from expurgo import fotos, …`) para que monkeypatch funcione.

- Todo `PhotoError` y `RestoreError` sale como `ServiceError` con el mismo mensaje. `AnalysisCancelled` se propaga. `Busy` (de `bloqueo.exclusive`) se propaga.
- **Cerrojo entre instancias**: toda operación que escribe (`create`, `update`, `delete`, `restore`, `undo`, `discard_undo` y `settle_pending`) toma `bloqueo.exclusive(cache_dir, archivo de fotos)` antes de mirar pendientes y lo mantiene toda la operación. `overview` termina o descarta las actualizaciones a medias si el cerrojo está libre; si está ocupado, solo lee. `compare` también, con el cerrojo tomado. `detail`, `dirt` y `missing_media` no escriben actualizaciones de fotos: nunca limpian ni terminan actualizaciones a medias; `fotos.get_photo` y `fotos.list_photos` son solo lectura. Las actualizaciones de foto marcadas como completas se terminan en la siguiente operación que escribe; las incompletas se descartan al operar esa foto. Si `settle_pending` no consigue el cerrojo, deja pasar `Busy`.
- **Bloqueo por apps**: `create`, `update`, `restore`, `undo` con Premiere o Media Encoder abiertos → `PurgeBlocked("Cierra <apps> antes de <acción>: usan la caché.")`. `restore` vuelve a comprobar las apps con el callable `check` de `recuperacion.restore` justo antes de escribir el diario; si se abrieron durante la copia, se descarta lo preparado y no se mueve nada. `compare`, `detail`, `overview`, `delete`, `discard_undo` y `missing_media` se permiten.
- **Análisis vigente**: `create`, `update` y `compare` en modo `conservar` exigen análisis (`NotAnalyzed`) y que el `walk_cache` actual coincida con la instantánea (mismas claves y `same_content`); si no → `ServiceError("La caché ha cambiado desde el análisis. Analiza otra vez.")`.
- `settle_pending`: si `recuperacion.has_pending(cache_dir)`: con apps abiertas devuelve un aviso sin tocar nada; si no, `recover_pending`. Sin `cache_dir` → `""`. Lo llaman también `create`, `update`, `restore`, `undo` y `compare`. Si la recuperación sigue pendiente tras la llamada, `purge` y esas cinco operaciones lanzan `PurgeBlocked`. Si `recover_pending` ha actuado, la caché ya no es la analizada: `settle_pending` borra análisis, simulación y comparación; `purge` lanza entonces `NotAnalyzed("<mensaje> Analiza otra vez.")`.
- `overview()`: `{"archive_dir", "archive_is_default": bool, "reference": título o "", "reference_missing": bool, "dirt_limit_gb", "undo": {UndoInfo} | None, "undo_error": str, "pending": bool, "photos": [asdict(PhotoSummary) + {"is_reference": bool, "other_root": bool}]}`. `other_root`: `cache_root` de la foto distinta de la carpeta de caché actual. Un `RestoreError` de `undo_info` o `has_pending` no hace fallar `overview()`: su mensaje va a `undo_error` (si no, `""`), `undo` queda en `None` y, si falló `has_pending`, `pending` es `True`.
- `set_archive_dir(path)`: `""` vuelve a la carpeta por defecto. No puede ser la carpeta de caché ni estar dentro. La crea si falta. No mueve las fotos existentes. Devuelve `overview()`. Se guarda absoluta. Los ajustes de fotos se escriben sobre lo guardado, pero en la sesión solo entra ese ajuste: así la purga sigue viendo lo que haya marcado otra instancia.
- `create`: contenido con `grupos.describe(instantánea, inventario, proyectos)`; con `clean`, `grupos.subset(contenido, grupos.kept_keys(...))` y, si queda vacío, `ServiceError("Marca antes qué proyectos o carpetas se conservan.")`. Si no hay referencia y la foto es limpia, pasa a ser la referencia. Devuelve `{"photo": {...}, "overview": overview()}`. Fase `"foto"`.
- `update(title)`: contenido limpio actual (como `create` con `clean`) → `fotos.update_photo`. Misma respuesta. Fase `"foto"`.
- `delete`: si era la referencia, la quita; si el borrado de la foto falla, repone la referencia anterior antes de propagar el error. Devuelve `overview()`. Si la foto se borra pero quedan restos, no es error: `"warning"`.
- `detail(title)`: `{"photo": {...}, "groups": [{"kind", "key", "label", "files", "bytes", "media"}]}`; tipos en orden proyecto, carpeta, especial, y dentro de cada uno por bytes descendente. `media` = medios originales con caché en el grupo.
- `missing_media(title)`: medios originales de la foto que ya no existen. Agrupa por carpeta y lista cada carpeta una sola vez con `os.scandir`. Si la raíz de la unidad o recurso de red no responde (`os.path.isdir(splitdrive(ruta)[0] + "\\")` falso), sus medios cuentan como `offline`, no como desaparecidos. Error de permiso al listar una carpeta, o ruta sin unidad → `unknown`. Devuelve `{"missing": n, "missing_bytes": n, "offline": n, "offline_roots": [str], "unknown": n, "folders": [{"folder", "count", "bytes"}] por bytes descendente}`; un fichero de caché compartido por varios medios se cuenta una vez en `missing_bytes`. Fase `"medios"`.
- `compare`: `groups` (solo parcial) = `[{"kind", "key"}]` de `detail`; clave desconocida → `ServiceError`. Guarda la comparación como vigente (foto, contenido y `Diff`) y devuelve `{"title", "mode", "fingerprint", "remove": n, "add": n, "replace": n, "remove_bytes", "copy_bytes", "unchanged", "same": bool (sin diferencias), "other_root": bool, "remove_groups": [{"label", "files", "bytes"}], "copy_groups": [...]}`. Reparto por grupo sin contar dos veces: un fichero de un solo grupo va a su etiqueta; el de varios, a `"Varios proyectos"`. `copy_groups` sale de la pertenencia guardada en la foto. `remove_groups`, de `grupos.describe` si hay análisis vigente; si no, por subcarpeta gestionada. Ambas por bytes descendente. Fase `"comparar"`.
- `restore(fingerprint)`: debe ser la de la comparación vigente; si no → `SimulationRequired("Compara la foto con la caché antes de recuperarla.")`. Ejecuta `recuperacion.restore`, borra la comparación, el análisis y la simulación, y devuelve `{"result": asdict(RestoreResult), "overview": overview()}`. Fase `"recuperar"`. Con el cerrojo tomado relee la foto: si difiere de la comparada, borra la comparación y lanza `SimulationRequired`. `compare` y `restore` terminan antes las actualizaciones a medias; si la foto sigue con una atascada → `ServiceError`.
- `undo(title, created)`, `discard_undo(title, created)` → `overview()`. `undo` borra el análisis y la comparación. Reciben el deshacer mostrado (vacíos si es ilegible); si el guardado es otro → `ServiceError` sin tocar nada.
- Borran la comparación vigente: cambio de carpeta de caché, `set_keep`, `create`, `update`, `delete`, `purge` y un análisis nuevo.
- Historial: `create`, `update`, `delete`, `restore` y `undo` añaden una línea JSON a `<data_dir>\fotos.log` con `fecha`, `accion`, `foto` y los campos que apliquen (`modo`, `quitados`, `copiados`, `bytes`). Si no se puede escribir, la operación no falla: devuelve un aviso en el campo `"warning"` de la respuesta (en `delete` y `undo`, sobre el diccionario de `overview`).
- `dirt(live)`: sin referencia → `None`. Referencia desaparecida o no válida → `{"reference", "error": mensaje}`. Si no: `{"reference", "extra_files", "extra_bytes", "missing_files", "missing_bytes", "over_limit": bool}`; `extra` = vivos ausentes de la foto o distintos (bytes vivos), `missing` = de la foto ausentes de la caché. `over_limit`: `dirt_limit_gb > 0` y `extra_bytes > dirt_limit_gb · 1024³`.

## Dependencias
- Internas: `cache`, `config`, `fotos`, `grupos`, `recuperacion`, `errores`. Externas: ninguna.

## Cortes
- Foto y referencia: si el proceso muere entre crear la foto y guardar la configuración, la foto existe y no es la referencia; se marca a mano. Borrar: primero se quita la referencia de la configuración y después se borra la foto.
- Recuperación: la resuelve `recuperacion`; `settle_pending` lo aplica en el siguiente uso.

## Criterio de aceptación
1. Recorrido completo sobre caché sintética: analizar, marcar un proyecto, foto limpia (pasa a ser la referencia), ensuciar la caché, analizar (`dirt.extra_bytes` correcto), comparar, recuperar, deshacer; disco correcto en cada paso.
2. Foto completa contiene todo; limpia sin nada marcado → `ServiceError`.
3. Apps abiertas → `PurgeBlocked` en crear, actualizar, recuperar y deshacer, sin cambios.
4. Caché cambiada desde el análisis → `ServiceError` en crear, actualizar y comparar `conservar`.
5. `restore` sin comparar, con otra huella o tras `set_keep` → `SimulationRequired`.
6. Modo `conservar` respeta caché nueva de un proyecto marcado y quita la suciedad.
7. Parcial de un proyecto → solo su caché; clave desconocida → `ServiceError`.
8. `missing_media`: existente, desaparecido y unidad no conectada, contados por separado.
9. `config.json` antiguo se carga; `dirt_limit_gb` negativo, texto o booleano → `ConfigError`.
10. `set_archive_dir` dentro de la caché → `ServiceError`.
11. Los importes de `remove_groups` y `copy_groups` suman `remove_bytes` y `copy_bytes`.
12. Recuperación pendiente: `analyze` la resuelve y lo avisa; con apps abiertas no toca nada y `purge` lanza `PurgeBlocked`.
13. Todas las respuestas pasan por `json.dumps`.
14. Las pruebas existentes siguen verdes sin cambiar lo que comprueban.
15. Con el cerrojo ocupado por otro hilo o proceso, `overview` y `detail` funcionan; `create`, `delete` y `settle_pending` lanzan `Busy`.
16. `overview` termina o descarta `.actualizando` con el cerrojo libre y no lo toca con el cerrojo ocupado; `detail` nunca lo toca.
17. Si `fotos.log` no se puede escribir, `restore` termina bien y devuelve `"warning"`.
18. Si falla el borrado de la foto de referencia, la referencia anterior se conserva.
19. Si Premiere se abre durante la copia de `restore`, se lanza `PurgeBlocked` antes del diario y no se mueve nada.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_servicio_fotos.py tests/test_config.py tests/test_servicio.py`
