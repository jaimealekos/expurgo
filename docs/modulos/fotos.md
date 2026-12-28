# Módulo `fotos`

Responsabilidad: guardar, leer, actualizar y borrar «fotos» (copias completas o parciales de la caché) en la carpeta de archivo, sin que una copia a medias pueda pasar nunca por válida.

## Ficheros
- Código: `expurgo/fotos.py`.
- Pruebas: `tests/test_fotos.py`.

## Conceptos
- **Carpetas gestionadas** (`MANAGED`): `Media Cache`, `Media Cache Files`, `Peak Files`, `Analyzer Cache Files`. Todo lo demás que haya en la raíz de la caché se ignora siempre: la raíz por defecto de Adobe contiene más cosas.
- **rel**: ruta relativa a la raíz de la caché, con `\` y las mayúsculas originales. **clave**: `cache.norm(rel)`; toda comparación usa la clave.
- **Contenido idéntico**: mismo tamaño y fecha de modificación con diferencia ≤ `MTIME_TOLERANCE_NS` (2 s, por exFAT y unidades de red). No se calculan resúmenes de contenido.

Disposición en disco de una foto:
```
<archivo>\2026.12.23 - nombre\
    foto.json         resumen pequeño; se escribe el último
    inventario.json   grupos, ficheros y medios originales
    descripcion.md    descripción para personas
    cache\<rel>       copia de los ficheros
```
Una foto en creación vive en `<archivo>\.creando-<título>` y se renombra al título final cuando está entera. Una actualización usa `<foto>\.actualizando\`.

## Interfaz pública
```python
MANAGED: tuple[str, ...] = (cache.SUBFOLDER_DB,) + cache.FILE_SUBFOLDERS
MTIME_TOLERANCE_NS = 2_000_000_000
SPACE_MARGIN = 256 * 1024 * 1024
FILE_WEIGHT = 65536        # peso fijo por fichero que se suma a sus bytes en el progreso
KIND_FULL = "completa"
KIND_CLEAN = "limpia"

class PhotoError(Exception): ...

Progress = Callable[[int, int], None]     # (hecho, total) en bytes + FILE_WEIGHT por fichero

@dataclass(frozen=True)
class LiveFile:
    rel: str
    size: int
    mtime_ns: int

@dataclass(frozen=True)
class Group:
    kind: str      # "project" | "media_folder" | "special"
    key: str       # ruta del .prproj, prefijo de carpeta o identificador especial
    label: str

@dataclass
class Contents:
    """Qué se fotografía, o qué contiene una foto."""
    files: dict[str, LiveFile]                    # clave -> fichero
    groups: list[Group]
    membership: dict[str, tuple[int, ...]]        # clave -> índices en groups
    originals: dict[str, tuple[str, ...]]         # ruta del medio original -> claves de su caché

@dataclass(frozen=True)
class PhotoSummary:
    title: str            # nombre de la carpeta, "2026.12.23 - nombre"
    folder: str           # ruta absoluta
    created: str          # ISO-8601 local con segundos
    updated: str          # "" si nunca se ha actualizado
    kind: str
    note: str
    cache_root: str
    files: int
    bytes: int
    linked_bytes: int     # bytes compartidos por enlace duro con otra foto al crearla
    error: str            # "" si es válida; si no, por qué no se puede usar

def long_path(path: str) -> str
def check_rel(rel: str) -> None
def same_content(a: LiveFile, b: LiveFile) -> bool
def walk_cache(root: str) -> dict[str, LiveFile]
def copy_file(source: str, target: str, mtime_ns: int, cancel: threading.Event | None = None) -> int
def photo_title(name: str, day: datetime.date) -> str
def create_photo(archive: str, name: str, kind: str, note: str, cache_root: str, contents: Contents,
                 progress: Progress | None = None, cancel: threading.Event | None = None) -> PhotoSummary
def list_photos(archive: str) -> list[PhotoSummary]
def get_photo(archive: str, title: str) -> PhotoSummary
def load_contents(photo: PhotoSummary) -> Contents
def check_files(photo: PhotoSummary, contents: Contents, keys: Iterable[str]) -> None
def update_photo(archive: str, title: str, cache_root: str, contents: Contents,
                 progress: Progress | None = None, cancel: threading.Event | None = None) -> PhotoSummary
def delete_photo(archive: str, title: str) -> str
```
- `long_path`: ruta absoluta con prefijo `\\?\` (`\\?\UNC\` si es de red); si ya lo lleva, igual. **Toda** operación de disco sobre ficheros de fotos o de la caché usa este prefijo (con la carpeta de archivo delante, las rutas pueden pasar de 260 caracteres). Los mensajes y los campos de los objetos llevan la ruta sin prefijo.
- `check_rel`: rel relativa, sin unidad, sin componentes `.` ni `..`, con el primer componente en `MANAGED` (sin distinguir mayúsculas) y al menos dos componentes; si no → `PhotoError`.
- `walk_cache`: recorre solo `MANAGED` con `os.scandir`. Se saltan enlaces simbólicos y uniones (`is_symlink()`, `is_junction()`) dentro de ellas. Si una carpeta gestionada es ella misma enlace o unión → `PhotoError`. Carpeta gestionada ausente: se omite. Raíz inexistente → `PhotoError`. Usa `entry.stat(follow_symlinks=False)`; un fichero que desaparece durante el recorrido se omite.
- `copy_file`: copia por bloques de 8 MiB en un temporal corto `.expurgo-<aleatorio>.tmp` de la misma carpeta (no `target + ".parcial"`), hace `flush` y `fsync`, fija la fecha con `os.utime` (`mtime_ns` recibido) y termina con `os.replace`. Crea las carpetas. Comprueba `cancel` entre bloques (`cache.AnalysisCancelled("Copia cancelada")`). Ante cualquier excepción borra su temporal, sin tocar un `.parcial` ajeno. Devuelve los bytes copiados. Nunca escribe sobre un fichero existente (podría ser un enlace duro compartido con otra foto).
- `photo_title`: `f"{day:%Y.%m.%d} - {name.strip()}"`. `PhotoError` si el nombre está vacío, pasa de 80 caracteres, contiene `<>:"/\|?*` o un carácter de control, o acaba en punto.
- `create_photo`:
  1. Valida: `archive` no puede ser `cache_root` ni estar dentro de ella; `contents.files` no puede estar vacío; la foto (título con la fecha de hoy, sin distinguir mayúsculas) no puede existir. Si no → `PhotoError`. Crea `archive` si falta.
  2. Borra los restos `.creando-*` que haya en `archive`; si uno no se puede borrar, lo salta y lo reintentará la próxima vez. Termina las actualizaciones marcadas como completas de otras fotos del archivo. Si queda la carpeta `.creando-<título>` de esta foto, falla con `PhotoError`.
  3. Para cada fichero busca uno idéntico (misma clave y `same_content`) en las fotos válidas del archivo, de la más reciente a la más antigua. Si lo hay: `os.link`; si el enlace falla por cualquier `OSError` (sistema de ficheros sin enlaces, límite de enlaces), copia. Una foto anterior cuyo inventario no se puede leer se ignora como fuente. Nunca se enlaza con la caché viva.
  4. Antes de copiar comprueba el espacio: bytes por copiar + `SPACE_MARGIN` ≤ libres en `archive`; si no, `PhotoError` con los GB que faltan. Prueba primero con un fichero pequeño si el volumen admite enlaces; si no, se cuentan todos los bytes.
  5. Copia desde `cache_root`. Antes y después de copiar compara tamaño y `mtime_ns` con los previstos en `contents`; si no coinciden, o si el origen ha desaparecido → `PhotoError` «La caché ha cambiado durante la copia: <rel>. Vuelve a analizar.»
  6. Escribe `inventario.json`, `descripcion.md` y, el último, `foto.json` (con `fsync` de los JSON antes de renombrar). Antes de renombrar la carpeta al título final comprueba que están todos los ficheros previstos con su tamaño; si falta alguno → `PhotoError`.
  7. Con cancelación o error borra la carpeta `.creando-…` y relanza.
- `list_photos`: carpetas de `archive` con `foto.json`, por `created` descendente. Archivo inexistente → `[]`. Lee solo `foto.json`, no el inventario. `foto.json` ilegible, con campos de tipo incorrecto, de versión desconocida, o foto sin `inventario.json` o sin `cache` → aparece al final con `error` no vacío y `created` "". Se ignoran `.creando-*`. `title` es siempre el nombre real de la carpeta.
- `get_photo`: foto por título (sin distinguir mayúsculas); `PhotoError` si no existe o tiene `error`. `title` con separadores, `.` o `..` → `PhotoError`. Es solo lectura: no termina ni descarta actualizaciones a medias. `list_photos` también es solo lectura. Las actualizaciones marcadas como completas se terminan en la siguiente operación que escribe en el archivo (`create_photo`, `update_photo`, `delete_photo`); al actualizar una foto concreta se termina o descarta primero su `.actualizando`.
- `settle_updates(archive)`: con el archivo reservado, termina las actualizaciones marcadas y descarta las incompletas; devuelve si arregló alguna. La foto que no se pueda arreglar se deja como está y no impide trabajar con las demás; de ella no se enlaza. `is_updating(folder)`: si la foto tiene `.actualizando`. `db_base(key)`: base `.prmdc2` de una clave o de sus compañeros, o `None`.
- `load_contents`: lee `inventario.json` y valida cada rel con `check_rel`, los índices de grupo y los tipos. Si algo falla → `PhotoError`. Una foto es un fichero editable y sus rutas se usan después para escribir en la caché.
- `check_files`: cada clave existe en `cache\` con el tamaño del inventario; si no → `PhotoError` con cuántas fallan y las 5 primeras rutas.
- `update_photo`: añade a la foto los ficheros de `contents` que no tiene y sustituye los que difieren. No quita nada salvo los compañeros `.prmdc2-wal`/`.prmdc2-shm` de una base `.prmdc2` que `contents` trae con otro estado: se retiran a `.actualizando\obsoletos` antes de mover y se borran al terminar, nunca antes de que la foto nueva esté completa. Los grupos se fusionan por `(kind, cache.norm(key))`; la pertenencia de todo fichero presente en `contents` pasa a ser la nueva; los medios originales se unen. Recalcula totales, `updated` y `descripcion.md`. Antes de escribir la marca `foto.json` de `.actualizando` comprueba que están todos los ficheros previstos (los copiados en `.actualizando\cache` y los que se conservan en la foto); si falta alguno → `PhotoError` y la foto queda como estaba. Mismas comprobaciones de espacio, tamaño y cancelación que al crear. Una cancelación deja la foto como estaba.
- `delete_photo`: valida el título, renombra la carpeta a `<archivo>\.creando-borrar-<título>` y la borra; así una muerte a mitad no deja una foto aparentemente válida. Al borrar quita el atributo de solo lectura. Funciona también con fotos con `error`. Si la carpeta de la foto es enlace o unión → `PhotoError`. Devuelve `""` o un aviso si, ya renombrada, quedan restos por borrar.
- Progreso: como mucho cada 1 % del total y al final.

`descripcion.md` (castellano, tamaños con coma decimal y base 1024), generada desde el inventario: título; fecha; tipo; nota; carpeta de caché de origen; total de ficheros y tamaño; tabla por subcarpeta (ficheros y tamaño); lista de proyectos con nombre, ruta, número de medios y tamaño; lista de carpetas de medios igual; línea final que avisa de que los proyectos pueden compartir medios y sus tamaños no se suman.

## Errores
- `PhotoError` en todos los casos anteriores; mensaje con qué falló y cómo corregirlo. Los `OSError` de copia se convierten en `PhotoError` con la ruta. `cache.AnalysisCancelled` se propaga.

## Dependencias
- Internas: `expurgo.cache` (`norm`, `SUBFOLDER_DB`, `FILE_SUBFOLDERS`, `AnalysisCancelled`). Externas: ninguna.

## Cortes
- Creación: hasta el renombrado final solo existe `.creando-…`, que no se lista y se borra en la siguiente creación. Caso 5.
- Actualización: (a) copia todo lo nuevo en `.actualizando\cache\<rel>`; (b) escribe `.actualizando\inventario.json` y `.actualizando\descripcion.md`; (c) escribe de forma atómica `.actualizando\foto.json`: es la marca de «completa»; (d) mueve cada fichero a su sitio con `os.replace`; (e) mueve `inventario.json`, `descripcion.md` y, el último, `foto.json`; (f) borra `.actualizando`. Al abrir la foto: `.actualizando` sin `foto.json` → se borra (o no llegó a la marca, o ya se movió todo); con `foto.json` → se repiten (d), (e) y (f), moviendo lo que quede. Casos 9 y 10.
- Borrado: renombrar y después borrar. Caso 12.
- `.prmdc2`, `.prmdc2-wal` y `.prmdc2-shm` son una unidad: al actualizar una base se retiran los compañeros de otro estado, con copia en `.actualizando` hasta completar la actualización.
- Los JSON de estado (`inventario.json`, `foto.json`) y cada copia hacen `fsync` antes de renombrar.

## Criterio de aceptación
1. `walk_cache` con ficheros en las cuatro carpetas, uno en la raíz y una carpeta ajena → solo los gestionados.
2. Crear foto completa → mismos ficheros, tamaños y fechas (tolerancia) que el origen; `foto.json`, `inventario.json` y `descripcion.md` presentes; `load_contents` devuelve lo mismo que se pasó.
3. Títulos no válidos y título repetido (también con otras mayúsculas) → `PhotoError` y nada creado.
4. Segunda foto con un fichero idéntico y otro cambiado → el idéntico es enlace duro a la primera (`os.path.samefile`), el cambiado no; ninguno es enlace a la caché viva. Borrar la primera deja la segunda íntegra (`check_files`).
5. Cancelar a mitad o fallo de copia (parcheado) → no aparece en `list_photos` ni queda `.creando-…`; un `.creando-x` anterior se limpia al crear la siguiente.
6. Fichero de origen cuyo tamaño no coincide con `contents` → `PhotoError`.
7. Espacio insuficiente (`shutil.disk_usage` parcheado) → `PhotoError` antes de copiar.
8. `inventario.json` manipulado con `..\..\x`, `C:\x` o `Otra\x` → `PhotoError` en `load_contents`.
9. Actualizar con un fichero nuevo y uno cambiado → ambos en la foto, los antiguos siguen, totales y descripción al día; otra foto que compartía por enlace el fichero cambiado conserva su versión.
10. Corte simulado en la actualización: antes de la marca → la foto queda como antes; después de la marca, para cada movimiento posible → `get_photo` la termina y `check_files` pasa.
11. `foto.json` corrupto → en la lista con `error`; `get_photo` lanza.
12. `delete_photo("..")` y títulos con separadores → `PhotoError` sin borrar nada; borrado normal → carpeta fuera.
13. Archivo dentro de la carpeta de caché → `PhotoError`.
14. Ruta de destino de más de 260 caracteres → se crea, se comprueba y se borra bien.
15. `os.link` parcheado para fallar → copia y foto válida con `linked_bytes` 0.
16. Fichero que desaparece tras copiarse o antes de marcar la actualización → `PhotoError` y nada publicado ni marcado.
17. `get_photo` y `list_photos` no tocan `.actualizando`; la siguiente operación que escribe termina la marcada o descarta la incompleta de la foto actualizada.
18. Fichero de origen con igual tamaño pero `mtime_ns` cambiado durante la copia → `PhotoError`.
19. Fichero de solo lectura dentro de la foto o de un resto `.creando-*` → se borra; un resto imborrable se salta sin impedir crear.
20. Nombre de fichero que con `.parcial` pasaría de 255 caracteres → se copia con temporal corto.
21. Actualizar una foto con base SQLite en WAL a otro estado sin `-wal`/`-shm` → desaparecen los compañeros viejos y `pragma integrity_check` da `ok`.
22. Cada copia y cada JSON de estado llaman a `fsync` antes de renombrar.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_fotos.py`
