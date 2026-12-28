# Módulo `plan`

Responsabilidad: a partir del inventario de la caché, los proyectos listados y la selección del usuario, decidir qué se conserva y qué se purga (sin tocar disco) y preparar las filas que muestra la interfaz.

## Ficheros
- Código: `expurgo/plan.py`.
- Pruebas: `tests/test_plan.py` (construye `CacheInventory` a mano, sin disco; puede usar `tests/fabrica.py` si le conviene).

## Interfaz pública
```python
from expurgo.cache import CacheInventory, CacheFile, McdbEntry, ProjectDb, norm

GROUP_DEPTH = 2          # carpetas tras la unidad para agrupar medios sin proyecto
SECONDS_PER_DAY = 86400

@dataclass(frozen=True)
class ProjectInfo:
    path: str                 # ruta del .prproj tal como se muestra
    media: frozenset[str]     # rutas norm de sus medios; vacío si no se pudo leer
    exists: bool
    error: str = ""           # mensaje si no se pudo leer

@dataclass(frozen=True)
class Selection:
    keep_projects: frozenset[str]     # norm() de rutas .prproj marcadas
    keep_prefixes: tuple[str, ...]    # carpetas de medios marcadas (cualquier forma; se normalizan dentro)
    unreferenced_min_age_days: int
    now: float                        # time.time() del momento del plan

@dataclass
class Row:
    kind: str         # "project" | "media_folder" | "orphans" | "unreferenced" | "project_dbs"
    key: str          # project: ruta .prproj; media_folder: prefijo; especiales: igual que kind
    label: str
    group: str
    keep: bool
    bytes: int
    media_count: int
    status: str       # "keep" | "purge" | "shared" | "missing" | "error" | "always"
    note: str = ""
    updated: float = 0.0   # última actualización (segundos Unix); 0.0 = sin caché

@dataclass
class Plan:
    delete_files: list[str]
    delete_mcdb: list[str]
    keep_bytes: int
    purge_bytes: int
    orphan_mcdb: int
    total_bytes: int
    rows: list[Row]
    peak_days: list[tuple[str, int]]
    fingerprint: str
    blockers: list[str]                       # motivos por los que no se puede purgar; vacía = se puede
    mcdb_files: dict[str, tuple[str, ...]]    # ficha -> rutas de sus ficheros vivos

def media_prefix(original_path: str) -> str
def build_plan(inv: CacheInventory, projects: list[ProjectInfo], sel: Selection) -> Plan
def plan_to_dict(plan: Plan) -> dict
```

### `media_prefix(original_path)`
Unidad (`os.path.splitdrive`: `"A:"` o `"\\\\server\\share"`) + como mucho `GROUP_DEPTH` carpetas siguientes, sin contar el nombre del fichero. Conserva mayúsculas originales.
- `"A:\\RAW\\2024.01.15 - X\\Proxies\\c.mp4"` → `"A:\\RAW\\2024.01.15 - X"`.
- `"C:\\x.mp3"` → `"C:\\"`. `"C:\\Musica\\x.mp3"` → `"C:\\Musica"`.
- `"\\\\servidor\\archivo\\musica\\lib\\a.mp3"` → `"\\\\servidor\\archivo\\musica\\lib"`.
- `""` → `"(sin ruta original)"`.

### Reglas de `build_plan`
1. **Ítems vivos** de una ficha = sus `items` que son clave de `inv.files`. Ficha sin ítems vivos = **huérfana** → a `delete_mcdb` siempre. `inv.unreadable_mcdb` nunca se toca. Una ficha con `missing_folder` o `external_file` no es huérfana y nunca se borra: sus ficheros pueden existir donde ahora no se ven.
2. **Medios conservados** = unión de `media` de los `ProjectInfo` con `norm(path)` en `sel.keep_projects`, `exists=True` y `error==""`. Un proyecto marcado que no existe, no se puede leer o no está en la lista añade a `blockers` un motivo que lo nombra y dice qué hacer.
3. **Prefijos conservados**: cada `p` de `sel.keep_prefixes` → `norm(p)` con `os.sep` final añadido si no lo tiene.
4. Ficha no huérfana **conservada** si `norm(original_path)` está en los medios conservados o empieza por algún prefijo conservado. También si la clave de su fila (`media_prefix`) empieza por un prefijo conservado: así valen las filas «(sin ruta original)» y las de rutas sin unidad.
5. **Ficheros conservados** = ítems vivos de las fichas conservadas. Una ficha no conservada con algún ítem vivo en ficheros conservados se conserva entera (caché compartida). El resto de fichas no conservadas → sus ítems vivos a `delete_files` (por `CacheFile.path`) y la ficha a `delete_mcdb`.
6. **Caché sin ficha** = ficheros de `inv.files` que no son ítem vivo de ninguna ficha. Se purgan si `sel.now - mtime > unreferenced_min_age_days * SECONDS_PER_DAY`; si no, se conservan. Con alguna ficha ilegible, o sin ninguna ficha legible habiendo ficheros, no se purga ninguno y la nota de la fila dice por qué (no es un bloqueo). Si además hay algo marcado, cada ficha ilegible sí añade un motivo a `blockers`: puede ser la de un medio marcado.
7. **Bases de proyecto** (`inv.project_dbs`): se conservan si `name.lower()` es igual al nombre sin extensión (minúsculas) de algún proyecto conservado que existe; si no, todas sus `paths` a `delete_files`.
8. `delete_files` y `delete_mcdb` ordenados y sin repetidos. `total_bytes` = suma de tamaños de `inv.files` + `project_dbs` + `mcdb_size` de todas las fichas legibles. `purge_bytes` = tamaños de `delete_files` + `mcdb_size` de `delete_mcdb`. `keep_bytes = total_bytes - purge_bytes`. `orphan_mcdb` = nº de huérfanas.
9. `fingerprint` = SHA-256 hex de `"\n".join(delete_files + ["--"] + delete_mcdb)` en UTF-8.
10. `peak_days`: por cada fichero de `inv.files` dentro de `<root>\Peak Files\<carpeta>\`, suma de bytes por `<carpeta>`; lista ordenada por nombre ascendente.

### Filas (`rows`), en este orden
1. **Una fila `project` por `ProjectInfo`**, ordenadas por `group` y luego `label` (sin mayúsculas). `label` = nombre del fichero sin `.prproj`; `group` = nombre de la carpeta padre del `.prproj` (solo el último componente); `key` = `path`; `keep` = `norm(path) in sel.keep_projects`; `bytes` = tamaños únicos de los ítems vivos de fichas cuyo `norm(original_path)` está en `media` + tamaños de las bases de proyecto con su nombre; `media_count` = nº de `original_path` distintos de esas fichas. `status`: `"missing"` si `exists` es False (`note="Proyecto no encontrado en disco"`); si no, `"error"` si `error` (`note=error`); si no, `"keep"` o `"purge"` según `keep`.
2. **Filas `media_folder`**: fichas no huérfanas cuyo `norm(original_path)` no está en los `media` de ningún `ProjectInfo`, agrupadas por `media_prefix(original_path)` (agrupación sin distinguir mayúsculas; `label` y `key` con la grafía de la primera ficha en orden de `mcdb_path`). `group = "Medios sin proyecto"`. `keep` = el prefijo (con separador final) empieza por algún prefijo conservado normalizado. `bytes` y `media_count` como en proyectos. `status` `"keep"`/`"purge"`. Ordenadas por `bytes` descendente.
3. **Tres filas especiales**, `group = "Especiales"`, `keep=False`, siempre presentes:
   - `orphans`: `label="Fichas huérfanas (su caché ya no existe)"`, `bytes` = suma `mcdb_size` de huérfanas, `media_count` = nº, `status="always"`.
   - `unreferenced`: `label="Caché sin ficha"`, `bytes`/`media_count` = de los que se purgan, `status="purge"`, `note=f"{n} de menos de {días} días se conservan"` (n = los conservados por edad).
   - `project_dbs`: `label="Bases de proyectos no listados"`, bases cuyo nombre no coincide con ningún `ProjectInfo` listado (y por tanto se purgan), `bytes`/`media_count` = suma / nº de bases, `status="purge"`.

### Caché compartida entre filas

Premiere guarda la caché por medio, no por proyecto: varias filas pueden contar los mismos ficheros en `bytes`. Tres campos más de `Row` (enteros, por defecto 0) y un estado dicen qué ocurre de verdad. Los «ficheros de la fila» son los mismos que suman en `bytes` (caché y `.prmdc2`).

- `freed_bytes`: de los ficheros de la fila, los que están en `delete_files`. Dos filas sin conservar que comparten un fichero lo cuentan ambas.
- `map_keep_bytes` y `map_purge_bytes`: reparto sin repetidos para el mapa y las barras. Cada fichero se asigna a una sola fila: primero las filas con `status == "keep"` y después las demás, siempre en el orden final de `rows`. Suma en `map_purge_bytes` si está en `delete_files`; si no, en `map_keep_bytes`. Una fila puede tener los dos.
- Filas especiales: `freed_bytes = map_purge_bytes = bytes`, `map_keep_bytes = 0`.
- `status = "shared"`: fila `project` o `media_folder` que sería `"purge"`, con `bytes > 0` y `freed_bytes == 0`. No cambia `keep`, ni `"missing"`, ni `"error"`.
- `note` en filas `"shared"` y en filas `"purge"` con `freed_bytes < bytes`: `"La usan también: A, B"`, con las filas `status == "keep"` que tienen algún fichero en común, en el orden de `rows`. Cada nombre: `label (group)` en proyectos y `label` en carpetas de medios. Más de 3: los 3 primeros y ` y N más`. Si ninguna fila conservada lo comparte (lo retiene un prefijo conservado o una cadena de fichas enlazadas): `"La retiene otra caché conservada (carpeta de medios o ficha enlazada)"`.

Esto solo describe filas: `delete_files`, `delete_mcdb`, los totales y `fingerprint` no cambian.

`updated` = fecha de modificación más reciente de los mismos ficheros que suman en `bytes`: en proyectos, los de sus fichas y sus bases de proyecto; en carpetas de medios, los de sus fichas; en `orphans`, las propias fichas (`mcdb_mtime`); en `unreferenced`, los que se purgan; en `project_dbs`, las bases no listadas. Sin ficheros, `0.0`.

### `plan_to_dict(plan)`
Dict apto para JSON: `keep_bytes`, `purge_bytes`, `total_bytes`, `orphan_mcdb`, `delete_files_count`, `delete_mcdb_count`, `fingerprint`, `blockers`, `peak_days` (lista de `[nombre, bytes]`), `rows` (lista de dicts con todos los campos de `Row`). No incluye las listas de rutas.

## Errores
- Ninguno propio: entrada mal formada es error de programación (deja propagar).

## Dependencias
- Internas: `expurgo.cache`. Externas: ninguna.

## Criterio de aceptación
1. Ficha huérfana → en `delete_mcdb`, contada en `orphan_mcdb` y en la fila `orphans`; se purga aunque su original sea de un proyecto conservado.
2. Ficha cuyo original está en un proyecto conservado → ni la ficha ni sus ficheros se purgan; mismo caso con el proyecto no conservado → se purgan ficheros y ficha.
3. Prefijo `"A:\\RAW"` conserva `"a:\\raw\\x\\c.mp4"` pero no `"A:\\RAWextra\\c.mp4"`.
4. Proyecto conservado con `exists=False` o `error` → `status` `"missing"` / `"error"` y un motivo en `blockers`: la purga queda bloqueada.
5. Fichero compartido por una ficha conservada y otra no → no se borra ni el fichero ni ninguna de las dos fichas.
6. Caché sin ficha: viejo (31 días con umbral 30) → se purga; nuevo (1 día) → se conserva y cuenta en la nota.
7. Base `.prmdc2` con nombre de proyecto conservado → se conserva; con nombre de proyecto no conservado → se purga y suma en la fila del proyecto; sin proyecto listado → fila `project_dbs`.
8. `media_prefix` con los cinco ejemplos de arriba.
9. Fila `media_folder`: dos fichas `A:\\R\\d1\\a.mp4` y `a:\\r\\D1\\b.mp4` sin proyecto → una sola fila con `media_count=2`.
10. Totales: `keep_bytes + purge_bytes == total_bytes`; `fingerprint` cambia si cambia la selección y es igual con la misma selección.
11. `plan_to_dict` pasa por `json.dumps` sin error.
12. `peak_days` suma por carpeta de día y ordena.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_plan.py`
