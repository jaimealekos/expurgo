# Módulo `grupos`

Responsabilidad: decir, sin tocar disco, a qué proyectos o carpetas de medios pertenece cada fichero de la caché y cuáles pertenecen a lo marcado «conservar».

## Ficheros
- Código: `expurgo/grupos.py`. Pruebas: `tests/test_grupos.py`.

## Interfaz pública
```python
from expurgo.cache import CacheInventory
from expurgo.fotos import Contents, Group, LiveFile
from expurgo.plan import ProjectInfo, Selection

GROUP_ORPHANS = Group("special", "orphans", "Fichas huérfanas")
GROUP_UNREFERENCED = Group("special", "unreferenced", "Caché sin ficha")
GROUP_PROJECT_DBS = Group("special", "project_dbs", "Bases de proyectos no listados")

def describe(live: dict[str, LiveFile], inv: CacheInventory, projects: list[ProjectInfo]) -> Contents
def kept_keys(inv: CacheInventory, projects: list[ProjectInfo], sel: Selection) -> frozenset[str]
def subset(contents: Contents, keys: frozenset[str]) -> Contents
```
- Clave de un fichero: `cache.norm(os.path.relpath(ruta, inv.root))`, igual que las de `fotos.walk_cache`.
- `describe`: `files = live`.
  - Ficha con caché viva (algún `item` en `inv.files`): si su medio original (`cache.norm`) está en `media` de uno o más proyectos, la ficha y sus ficheros pertenecen a esos proyectos (`Group("project", ruta, nombre sin extensión)`); si no está en ninguno, a `Group("media_folder", prefijo, prefijo)` con `plan.media_prefix`. Los prefijos que solo difieren en mayúsculas son un único grupo, con la grafía de la primera ficha por `mcdb_path`, como en las filas del plan.
  - Un fichero referenciado por varias fichas acumula los grupos de todas, sin repetir y ordenados.
  - Ficha sin caché viva → `GROUP_ORPHANS`.
  - Base `.prmdc2` (`inv.project_dbs`): a los proyectos cuyo nombre sin extensión coincide (sin distinguir mayúsculas) o a `GROUP_PROJECT_DBS`.
  - Cualquier otra clave de `live` → `GROUP_UNREFERENCED`.
  - Toda clave de `live` acaba con al menos un grupo; no se crean entradas para claves que no estén en `live`.
  - En `groups` solo aparecen los que tienen algún fichero; orden: proyectos por etiqueta, carpetas por etiqueta, especiales.
  - `originals`: medio original (texto tal cual) → claves de sus fichas y ficheros vivos; las fichas sin ruta original y las huérfanas no entran.
- `kept_keys`: lo que la purga conservaría por estar marcado (incluye lo que arrastra un fichero compartido con algo marcado), más las bases `.prmdc2` de los proyectos marcados. Se calcula como las fichas, los ficheros de `inv.files` referenciados por alguna ficha y las bases que `plan.build_plan` **no** borra. La caché reciente sin ficha no se considera conservada, aunque la purga la respete.
- `subset`: contenido limitado a `keys` (∩ `files`), sin grupos vacíos, con índices renumerados y `originals` reducido a las claves que quedan (sin claves → fuera).

## Errores
Ninguno propio.

## Dependencias
- Internas: `cache` (`norm`, `CacheInventory`), `plan` (`build_plan`, `media_prefix`, `ProjectInfo`, `Selection`), `fotos` (`Contents`, `Group`, `LiveFile`). Externas: ninguna.

## Criterio de aceptación
1. Medio usado por dos proyectos → sus ficheros pertenecen a ambos; medio sin proyecto → a su carpeta.
2. Fichero compartido por dos fichas de grupos distintos → acumula los dos.
3. Huérfana, sin ficha, base de proyecto listado y no listado → su grupo.
4. Toda clave de `live` tiene grupo y todos los índices son válidos.
5. `kept_keys` con un proyecto marcado → su caché, sus fichas y su base; no la caché sin ficha reciente ni las huérfanas. Sin nada marcado → vacío.
6. `subset` renumera y no deja grupos sin ficheros.
7. 40.000 fichas sintéticas en memoria → `describe` en menos de 5 s.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_grupos.py`
