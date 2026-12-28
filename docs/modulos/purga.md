# Módulo `purga`

Responsabilidad: ejecutar un `Plan` sobre el disco con salvaguardas (solo dentro de la carpeta de caché, ficheros bloqueados se saltan, borrado definitivo o papelera) y anotar el historial.

## Ficheros
- Código: `expurgo/purga.py`.
- Pruebas: `tests/test_purga.py`.

## Interfaz pública
```python
from expurgo.plan import Plan

RECYCLE_BATCH = 200   # rutas por llamada a la papelera

@dataclass
class PurgeResult:
    deleted_files: int
    deleted_mcdb: int
    deleted_bytes: int
    removed_dirs: int
    skipped: list[tuple[str, str]]   # (ruta, motivo)
    recycled: bool
    cancelled: bool                  # se paró a medias: quedan rutas del plan sin tratar
    elapsed_s: float
    warning: str = ""                # purga hecha, pero no se pudo escribir el historial

def is_inside(path: str, root: str) -> bool
def execute_plan(plan: Plan, cache_root: str, use_recycle_bin: bool, log_path: str,
                 progress: Callable[[int, int], None] | None = None,
                 cancel: threading.Event | None = None) -> PurgeResult
def recycle_bin_available(root: str) -> bool   # la unidad admite papelera
def no_recycle_bin_message(root: str) -> str
def read_history(log_path: str) -> list[dict]
```
- `is_inside(path, root)`: compara tras `os.path.realpath` de ambas. True si `os.path.commonpath([norm(abspath(path)), norm(abspath(root))]) == norm(abspath(root))` y `path` no es la propia `root`. `ValueError` de `commonpath` (unidades distintas) → False.
- `execute_plan`:
  1. Lista de trabajo: primero `plan.delete_files`, después `plan.delete_mcdb` (si muere a medias quedan fichas huérfanas, que la siguiente purga quita). Una ficha con algún fichero omitido (`plan.mcdb_files`) no se borra: `skipped` `"alguno de sus ficheros no se pudo borrar"`.
  2. Cada ruta fuera de `cache_root` (`is_inside` False) → `skipped` con motivo `"fuera de la carpeta de caché"`, nunca se toca.
  2b. Ruta con algún componente enlace o junction entre la raíz y el fichero → `skipped` `"enlace o unión de directorio"`; ruta que no es fichero regular → `skipped` `"no es un fichero"`.
  3. Ruta que ya no existe → no cuenta como borrada ni como omitida.
  4. Borrado definitivo: `os.remove`. `PermissionError`/`OSError` → `skipped` con motivo `"en uso o sin permiso: <error>"` y sigue.
  5. Papelera (`use_recycle_bin=True`): `SHFileOperationW` de `shell32` vía `ctypes` con `FO_DELETE` y flags `FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING`, en lotes de `RECYCLE_BATCH` rutas (lista doble-nul terminada). Tras cada lote, las rutas que siguen existiendo → `skipped` `"no se pudo mover a la papelera"`, con el código si la llamada falló o se anuló. Unidad sin papelera → `PurgeBlocked` antes de borrar nada. La llamada real va en una función interna `_recycle(paths: list[str]) -> None` para poder sustituirla en pruebas.
  6. El tamaño se mide con `os.path.getsize` justo antes de borrar; `deleted_bytes` suma lo realmente borrado. `deleted_files`/`deleted_mcdb` cuentan lo borrado de cada lista.
  7. Al acabar: borra las carpetas vacías dentro de `<cache_root>\Peak Files` (solo subcarpetas, nunca `Peak Files` misma); `removed_dirs` = cuántas.
  8. `progress(hechos, total)` como mucho cada 200 rutas y al final. `cancel.is_set()` antes de cada ruta: si está activo se para (sin excepción), se anota igualmente el historial con `"cancelada": true` y se devuelve el resultado parcial.
  9. Añade una línea JSON a `log_path` (crea carpeta y fichero si faltan; modo `"a"`, UTF-8): `{"fecha": ISO-8601 local con segundos, "carpeta": cache_root, "ficheros": n, "fichas": n, "bytes": n, "carpetas": n, "omitidos": n, "papelera": bool, "cancelada": bool, "huella": plan.fingerprint}`.
  10. El historial se escribe también si la purga acaba en excepción (con `"cancelada": true`), que se propaga. Si lo que falla es escribirlo tras una purga completa, no hay excepción: va en `warning`.
- `read_history(log_path)`: lista de dicts del fichero, más reciente primero; fichero inexistente → `[]`; línea ilegible → se salta.

## Errores
- `execute_plan` no lanza por ficheros individuales (van a `skipped`). `cache_root` inexistente → `FileNotFoundError("La carpeta de caché no existe: <ruta>")`.

## Dependencias
- Internas: `expurgo.plan.Plan`, `expurgo.cache.norm`, `expurgo.errores.PurgeBlocked`. Externas: ninguna (`ctypes`).

## Cortes
- Cada borrado es independiente; muerte a mitad: lo borrado queda borrado, lo pendiente sigue en disco y la siguiente simulación lo vuelve a proponer. Las fichas van después de sus ficheros, así que nunca queda un fichero de caché sin ficha por un corte (queda, como mucho, una ficha huérfana). Caso 7.

## Criterio de aceptación
1. Plan con 3 ficheros y 2 fichas dentro de la caché → todo borrado, contadores y `deleted_bytes` correctos.
2. Ruta fuera de `cache_root` (incluida otra unidad y `cache_root\..\x`) → no se toca y aparece en `skipped`.
3. Fichero abierto en exclusiva o `os.remove` parcheado para lanzar `PermissionError` → en `skipped`, el resto se borra.
4. `use_recycle_bin=True` con `_recycle` parcheado: recibe lotes de como mucho `RECYCLE_BATCH`; rutas que siguen existiendo → `skipped`.
5. Carpetas vacías de `Peak Files` borradas; las no vacías y `Peak Files` se quedan.
6. Línea de historial escrita con los campos; `read_history` devuelve la más reciente primero y salta una línea corrupta.
7. `cancel` activado tras el primer lote → resultado parcial, historial con `"cancelada": true`, fichas de ficheros no borrados siguen en disco.
8. Ruta inexistente en el plan → ni borrada ni omitida.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_purga.py`
