# Módulo `recuperacion`

Responsabilidad: comparar la caché viva con una foto, llevar la caché a ese estado moviendo solo las diferencias y poder deshacerlo.

## Ficheros
- Código: `expurgo/recuperacion.py`.
- Pruebas: `tests/test_recuperacion.py`.

## Interfaz pública
```python
from expurgo import cache, fotos

MODE_EXACT = "exacta"        # la caché queda igual que la foto
MODE_KEEP = "conservar"      # igual, pero respeta los ficheros vivos de keep_keys
MODE_PARTIAL = "parcial"     # trae solo los grupos elegidos y no quita nada
WORK_DIR = "_expurgo_recuperacion"   # preparación, dentro de la raíz de la caché
UNDO_DIR = "_expurgo_deshacer"       # estado anterior, dentro de la raíz de la caché

class RestoreError(Exception): ...

@dataclass(frozen=True)
class Diff:
    title: str                   # foto
    mode: str
    remove: tuple[str, ...]      # claves vivas que sobran, ordenadas
    add: tuple[str, ...]         # claves de la foto que no están en la caché
    replace: tuple[str, ...]     # claves en ambos con distinto contenido
    remove_bytes: int            # tamaño vivo de remove
    copy_bytes: int              # tamaño en la foto de add + replace
    unchanged: int
    fingerprint: str

@dataclass(frozen=True)
class RestoreResult:
    removed: int
    added: int
    replaced: int
    copied_bytes: int
    elapsed_s: float

@dataclass(frozen=True)
class UndoInfo:
    title: str        # foto que se recuperó
    mode: str
    created: str      # ISO-8601 local con segundos
    files: int        # ficheros guardados
    bytes: int

def compare(live: dict[str, fotos.LiveFile], title: str, photo: fotos.Contents, mode: str,
            keep_keys: frozenset[str] = frozenset(), group_ids: frozenset[int] = frozenset()) -> Diff
def restore(cache_root: str, photo: fotos.PhotoSummary, contents: fotos.Contents, diff: Diff,
            progress: fotos.Progress | None = None, cancel: threading.Event | None = None,
            check: Callable[[], None] | None = None) -> RestoreResult
def has_pending(cache_root: str) -> bool
def recover_pending(cache_root: str) -> str
def undo_info(cache_root: str) -> UndoInfo | None
def undo(cache_root: str) -> None
def discard_undo(cache_root: str) -> None
```
- `compare` no toca disco.
  - Exacta: `remove` = vivos que no están en la foto; `add` = de la foto que no están vivos; `replace` = en ambos sin `fotos.same_content`.
  - Conservar: como exacta, pero ninguna clave de `keep_keys` aparece en `remove` ni en `replace`.
   - Parcial: solo ficheros de la foto cuya pertenencia incluye algún índice de `group_ids`; `remove` vacío salvo los compañeros `.prmdc2-wal`/`.prmdc2-shm` de otro estado de una unidad SQLite seleccionada. `group_ids` vacío → `RestoreError`.
   - Modo desconocido → `RestoreError`.
   - **Unidad SQLite**: `.prmdc2`, `.prmdc2-wal` y `.prmdc2-shm` de una misma base se comparan, traen, conservan y deshacen juntos. En `conservar`, si alguna clave viva de la unidad está en `keep_keys`, la unidad entera se conserva (no se quitan, sustituyen ni añaden compañeros). En `parcial`, seleccionar cualquier miembro selecciona la unidad completa y retira los compañeros vivos que no estén en la foto. En `exacta` se quitan los vivos que sobran, se añaden los de la foto y se sustituyen los distintos. Si cambia algo de la unidad se sustituye entera, también los miembros iguales, para que deshacer la devuelva completa. Tras la copia y antes del diario se comprueba que ninguna base que se va a mover ha cambiado ni ha ganado compañeros; si no → `RestoreError` sin mover nada. Un miembro nacido después de comparar → «La caché ha cambiado desde la comparación».
  - `fingerprint`: SHA-256 de título, modo y, para cada clave de las tres listas: acción, clave, tamaño y `mtime_ns` del fichero vivo (si lo hay) y del de la foto (si lo hay).
- `restore`:
  1. `has_pending` → `RestoreError`. Raíz inexistente → `RestoreError`. Alguna carpeta gestionada es enlace o unión → `RestoreError` (los movimientos deben ser renombrados en el mismo volumen).
  2. Vuelve a recorrer la caché (`fotos.walk_cache`) y recalcula la huella de las claves de `diff` con la misma función interna que usa `compare`; ninguna clave de `add` debe existir ya. Si la huella no coincide → `RestoreError` «La caché ha cambiado desde la comparación. Compara otra vez.»
  3. `fotos.check_files` sobre todas las claves que se van a copiar, **antes de tocar nada**.
  4. Espacio: `copy_bytes` + `fotos.SPACE_MARGIN` ≤ libres en el volumen de la caché; si no, `RestoreError` con lo que falta.
  5. Antes de mover, rechaza enlaces o uniones en cualquier componente entre la raíz y cada fichero de `displaced` o `placed`. Prepara `WORK_DIR\nuevos\<rel>` con `fotos.copy_file` (siempre copia, nunca enlace duro). Se puede cancelar: se borra `WORK_DIR` y la caché queda intacta. Igual ante cualquier error, incluido el de escribir el diario en el paso 6. Los bytes copiados deben ser los del inventario; si no → `RestoreError`.
  6. Justo antes de escribir el diario llama a `check()` si no es `None` (por ejemplo, para volver a mirar si Premiere se abrió durante la copia). Si lanza una excepción, se borra `WORK_DIR`, no se mueve nada y se propaga. Después escribe el diario `WORK_DIR\operacion.json` de forma atómica: `{"version": 1, "state": "moviendo", "title", "mode", "created", "displaced": [rel…], "placed": [rel…], "bases": {rel: [tamaño, mtime_ns]}}`. `bases` lleva cada `.prmdc2` de `displaced`. `displaced` = `remove` + `replace` con las mayúsculas vivas; `placed` = `add` + `replace` con las de la foto. Desde aquí ya no se atiende a `cancel`.
  7. Mueve cada `displaced` a `WORK_DIR\previos\<rel>` (`os.replace`): primero los `-wal`, después los `-shm` y al final el resto. Un corte nunca debe dejar un `-wal` sin su base, porque SQLite lo borra al abrirla.
  8. Mueve cada `placed` de `nuevos` a la caché (crea carpetas), en el orden inverso: la base antes que sus compañeros. Si el destino ya existe (lo ha creado Premiere durante la copia) no se pisa: vuelta atrás y `RestoreError`.
  9. Reescribe el diario, de forma atómica, con `"state": "completa"`.
  10. Finaliza: borra `UNDO_DIR` si existe, renombra `WORK_DIR` a `UNDO_DIR` y borra las subcarpetas vacías de `Peak Files`. Si falla al apartar el `UNDO_DIR` anterior o al renombrar, el mensaje dice que la recuperación ya está hecha y solo falta la limpieza, y pide reintentar con `recover_pending`.
  - `OSError` en 7, 8 o 9 (fichero en uso): vuelve atrás con el mismo algoritmo que `recover_pending` y lanza `RestoreError` con la ruta y el motivo. Si la vuelta atrás también falla, el mensaje lo dice y `WORK_DIR` se conserva para reintentar.
  - Sin diferencias (tres listas vacías): no crea nada, no toca el deshacer anterior y devuelve ceros.
- **Vuelta atrás** (función interna que usan el error de `restore`, `recover_pending` y `undo`), idempotente y en este orden:
  0. Antes de mover nada, rechaza enlaces o uniones en cualquier componente entre la raíz y los ficheros de `placed` o `displaced` (`RestoreError`). Al empezar y al terminar comprueba que la raíz y el diario siguen accesibles; si no → `RestoreError`: un disco desconectado no es una vuelta atrás terminada.
  1. Apunta en `absent` (diario) los `placed` que no están ni en `nuevos` ni en la caché. Si reaparecen después, son trabajo nuevo de Premiere y no se tocan. Si el diario no lleva `bases`, las completa con las guardadas en `previos`.
     - **Bases SQLite**, unidad a unidad. Si no queda nada en `previos` ni nada traído de la foto en la caché, la unidad no llegó a moverse o ya se devolvió: no se toca. Si no: retira a `nuevos` lo que haya en la caché (`-wal`, `-shm`, base) y devuelve lo de `previos` (base, `-wal`, `-shm`). Si la base original ya está en su sitio y falta su `-wal`, solo los junta si la base conserva el tamaño y la fecha de `bases`; si no → `RestoreError`, sin mover esa unidad y con `WORK_DIR` conservado. Si solo falta el `-shm` y ya hay otro, manda el que hay.
     - **Resto de `placed`**: si está en `absent` o en `nuevos` → nada. Si está también en `displaced` y ya no en `previos` → nada (ya restaurado). Si está en la caché → a `nuevos\<rel>`.
  2. Para cada `rel` de `displaced` que no sea de una base SQLite: si `previos\<rel>` existe → `os.replace` a la caché (crea carpetas). Si el destino es una carpeta vacía, se quita con `os.rmdir` antes de restaurar el fichero.
  3. Borra la carpeta de trabajo: primero la renombra a `WORK_DIR + ".borrar"` para que una muerte durante el borrado no parezca una operación pendiente. Los restos `.borrar` se eliminan en la siguiente llamada a `restore`, `undo` o `recover_pending`. Al borrar se quita el atributo de solo lectura. Un resto que no se puede borrar nunca impide operar ni cuenta como fallo: la caché ya está bien; se usa otro nombre (`.borrar-2`…) y se reintenta la próxima vez.
- `has_pending`: existe `WORK_DIR`; si no se puede mirar → `RestoreError` (nunca se toma un error por ausencia). `recover_pending` devuelve un mensaje para el registro y deja la caché coherente:
  - sin `operacion.json` y sin ficheros en `previos` → no se llegó a mover nada: borra `WORK_DIR`. Con ficheros en `previos` → `RestoreError` que pide revisar la carpeta a mano; no borra nada. «Recuperación interrumpida antes de tocar la caché: descartada.»
  - `"moviendo"` → vuelta atrás. «Recuperación interrumpida: la caché ha vuelto a su estado anterior.»
  - `"completa"` → paso 10. «Recuperación terminada tras una interrupción.»
  - diario ilegible → `RestoreError` que pide revisar la carpeta a mano; no borra nada.
  - sin pendiente → `""`.
- `undo_info`: lee `UNDO_DIR\operacion.json`; `None` si no hay. `files` y `bytes` cuentan lo que hay en `previos`.
- `undo`: sin `UNDO_DIR` → `RestoreError`; con pendiente → `RestoreError`. Primero cambia el estado del diario a `"moviendo"`, luego renombra `UNDO_DIR` a `WORK_DIR` y aplica la vuelta atrás; si el proceso muere, `recover_pending` la termina. Si muere entre las dos escrituras, `UNDO_DIR` sigue siendo un deshacer válido. Los ficheros que Premiere haya creado después de la recuperación se quedan, salvo los que ocupan el sitio de uno guardado y los compañeros `.prmdc2-wal`/`.prmdc2-shm` de una base restaurada: vuelve el original.
- `discard_undo`: renombra `UNDO_DIR` a `UNDO_DIR + ".borrar"` y lo borra; sin él no hace nada. El borrado de `UNDO_DIR` en el paso 10 se hace igual.
- Al leer un diario se valida cada rel con `fotos.check_rel`; si falla → `RestoreError`. `WORK_DIR` o `UNDO_DIR` que sean enlace o unión → `RestoreError`.
- Todas las operaciones de disco con `fotos.long_path`.

## Errores
- `RestoreError` según lo anterior; todo `OSError` sale como `RestoreError` con la ruta. `fotos.PhotoError` y `cache.AnalysisCancelled` se propagan.

## Dependencias
- Internas: `expurgo.cache` (`norm`, `AnalysisCancelled`), `expurgo.fotos` (`LiveFile`, `Contents`, `PhotoSummary`, `MANAGED`, `SPACE_MARGIN`, `same_content`, `walk_cache`, `check_files`, `check_rel`, `copy_file`, `long_path`, `PhotoError`). Externas: ninguna.

## Cortes
- Muerte durante la copia → `WORK_DIR` sin diario → se descarta. Entre dos movimientos cualesquiera → diario `"moviendo"` → vuelta atrás exacta. Tras `"completa"`, antes o en medio de finalizar → se finaliza. En mitad de `undo` → se completa la vuelta atrás. En mitad de la propia vuelta atrás → es idempotente. Casos 7, 8 y 9.

## Criterio de aceptación
1. `compare` en los tres modos con fichero igual, cambiado, sobrante y ausente → listas, bytes y `unchanged` correctos; `keep_keys` fuera de `remove` y `replace`.
2. `restore` exacta → `walk_cache` equivale a la foto (claves, tamaños, fechas con tolerancia) y los ficheros iguales no se reescriben (mismo `st_ino`).
3. Ficheros sueltos en la raíz de la caché y carpetas no gestionadas → intactos.
4. Los ficheros recuperados no son enlace duro a la foto: escribir en ellos no cambia la foto.
5. `undo` tras `restore` → contenido byte a byte igual al anterior; `undo_info` pasa a `None`.
6. Caché cambiada entre comparar y recuperar, fichero de la foto ausente o de otro tamaño, y espacio insuficiente → error y caché intacta, sin `WORK_DIR`.
7. **Corte en cada movimiento**: con `os.replace` (y el renombrado de carpetas) parcheado para lanzar una excepción derivada de `BaseException` en la llamada n, para todo n de los pasos 6 a 10, `recover_pending` deja la caché exactamente en el estado anterior o en el de la foto. El escenario tiene al menos dos `add`, dos `replace` y dos `remove`, y un deshacer anterior.
8. Lo mismo para `undo`, incluida una segunda interrupción durante `recover_pending`, para todo par (n, m) desde un estado limpio.
9. Corte durante la copia → `recover_pending` descarta y la caché queda intacta.
10. `PermissionError` en un movimiento → vuelta atrás completa y `RestoreError`.
11. Cancelar durante la copia → `AnalysisCancelled`, caché intacta y sin `WORK_DIR`.
12. Parcial de un grupo → aparecen sus ficheros y no se quita nada.
13. Segunda recuperación → el deshacer es el de la segunda.
14. Diario manipulado con `..\x` → `RestoreError` sin mover nada.
15. Fichero de solo lectura entre lo desplazado, y resto `.borrar` imborrable → `restore`, `undo` y `discard_undo` siguen funcionando.
16. Fichero creado en el destino de un `add` durante la copia → `RestoreError`, el fichero nuevo intacto y la caché como estaba.
17. `replace` borrado tras recuperar y `undo` cortado en cada movimiento → vuelve el original.
18. Bases SQLite reales en modo WAL: `compare`/`restore`/`undo` en exacta, parcial y conservar, y `update`, mantienen base, `-wal` y `-shm` como una unidad y `pragma integrity_check` da `ok`; los compañeros de otro estado se guardan en `previos`.
19. Un `-wal`/`-shm` creado en la caché después de recuperar desaparece al deshacer.
20. Junction en una subcarpeta entre la raíz y un fichero → `RestoreError` antes de mover o de volver atrás, sin tocar la carpeta externa.
21. `restore` con `check` que falla justo antes del diario → borra `WORK_DIR`, no mueve nada y propaga el error.
22. Deshacer sustituye una carpeta vacía por el fichero original.
23. Fallo al apartar el deshacer anterior → mensaje que indica que la recuperación está hecha y falta limpieza.
24. Bases SQLite reales, con corte en cada movimiento de `restore` y `undo` y Premiere abriendo la base (leer, dejar `-wal`, volcar) antes de `recover_pending`: no se pierde ninguna fila anterior, o se detiene con el `-wal` guardado en `previos`. Lo escrito tras devolver la unidad se conserva.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_recuperacion.py`
