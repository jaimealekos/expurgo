# Módulo `cache`

Responsabilidad: inventariar una carpeta de caché de medios de Premiere (fichas `.mcdb`, ficheros de caché y bases `.prmdc2`) sin modificar nada.

## Ficheros
- Código: `expurgo/cache.py`.
- Pruebas: `tests/test_cache.py` (con una función de ayuda en `tests/fabrica.py` que crea cachés sintéticas; ver abajo).

## Formato de una ficha `.mcdb`
```xml
<?xml version="1.0" encoding="UTF-8"?>
<PremiereData Version="3">
	<MediaAcceleratorDatabaseEntry ObjectRef="1"/>
	<MediaAcceleratorDatabaseEntry ObjectID="1" ClassID="e727e14d-731c-47f8-9d24-2cb69e8c5323" Version="4">
		<Stream.ID1>0</Stream.ID1>
		<Item.WinPath1>D:\Cache\Premiere\Peak Files\2026-12-16\CLIP0001_Proxy.MP4 48000.pek</Item.WinPath1>
		<Item.MacPath1></Item.MacPath1>
		<Item.Path1>D:\Cache\Premiere\Peak Files\2026-12-16\CLIP0001_Proxy.MP4 48000.pek</Item.Path1>
		<Item.Count1>1</Item.Count1>
		<Item.Key1>pek48000</Item.Key1>
		<OriginalPath>D:\RAW\Proxies\CLIP0001_Proxy.MP4</OriginalPath>
		<OriginalWinPath>D:\RAW\Proxies\CLIP0001_Proxy.MP4</OriginalWinPath>
	</MediaAcceleratorDatabaseEntry>
</PremiereData>
```
Puede haber `Item.WinPath2`, etc. (hijos con etiqueta que encaja en `Item\.WinPath\d+`).

## Interfaz pública
```python
SUBFOLDER_DB = "Media Cache"
FILE_SUBFOLDERS = ("Media Cache Files", "Peak Files", "Analyzer Cache Files")
PROJECT_DB_RE = re.compile(r"^(?P<name>.*?)(?P<guid>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.prmdc2(?:-shm|-wal)?$", re.I)

class CacheFolderError(Exception): ...
class AnalysisCancelled(Exception): ...

def is_being_written(root: str, now: float) -> bool   # algún fichero de medios cambió hace ≤ WRITING_WINDOW_S (15 s); .prmdc2 no cuentan
def norm(path: str) -> str          # normcase(normpath(path)) sin prefijo \\?\ (\\?\UNC\ pasa a \\); solo para comparar

@dataclass(frozen=True)
class CacheFile:
    path: str      # ruta absoluta real en disco
    size: int
    mtime: float

@dataclass(frozen=True)
class McdbEntry:
    mcdb_path: str            # ruta absoluta de la ficha
    mcdb_size: int
    original_path: str        # OriginalWinPath (o OriginalPath si aquel falta/vacío); "" si ninguno
    items: tuple[str, ...]    # claves norm() de los ficheros de caché, ya reubicados (ver abajo)
    mcdb_mtime: float = 0.0   # fecha de modificación de la ficha; 0.0 = desconocida
    missing_folder: bool = False  # falta (o es enlace) la carpeta gestionada de alguno de sus ficheros
    external_file: bool = False   # alguno de sus ficheros existe, pero fuera de la raíz

@dataclass(frozen=True)
class ProjectDb:
    name: str                 # nombre del proyecto (grupo "name" del regex)
    paths: tuple[str, ...]    # .prmdc2 y sus -shm/-wal existentes, rutas absolutas, ordenadas
    size: int                 # suma de tamaños
    mtime: float = 0.0        # la más reciente de sus ficheros; 0.0 = desconocida

@dataclass
class CacheInventory:
    root: str                           # ruta absoluta de la carpeta de caché
    entries: list[McdbEntry]
    files: dict[str, CacheFile]         # clave norm(path); NO incluye .prmdc2* ni las .mcdb
    project_dbs: list[ProjectDb]        # agrupados por (name, guid) en minúsculas
    unreadable_mcdb: list[str]          # fichas que no se pudieron parsear (nunca se purgan)
    elapsed_s: float

def scan_cache(root: str,
               progress: Callable[[str, int, int], None] | None = None,
               cancel: threading.Event | None = None) -> CacheInventory
def relocate(item_path: str, root: str) -> str
```
- `relocate(item_path, root)`: si `norm(item_path)` ya empieza por `norm(root) + os.sep`, devuelve `item_path`. Si no, busca (sin mayúsculas) el último segmento `\Media Cache Files\`, `\Peak Files\` o `\Analyzer Cache Files\` en `item_path` y devuelve `os.path.join(root, <ese segmento sin barras>, <resto>)`. Si no encuentra ninguno, devuelve `item_path` sin cambios. (Sirve cuando la caché se movió de sitio.)
- `scan_cache(root, progress, cancel)`:
  1. `root` debe existir y contener al menos `SUBFOLDER_DB` o alguna de `FILE_SUBFOLDERS`; si no → `CacheFolderError`.
  2. Recorre recursivamente las `FILE_SUBFOLDERS` existentes con `os.scandir`. Ficheros cuyo nombre encaja en `PROJECT_DB_RE` → a `project_dbs`; el resto → `files`.
  3. Lee cada `*.mcdb` de `root\Media Cache` (no recursivo) con `xml.etree.ElementTree`. Por cada ficha: el elemento `MediaAcceleratorDatabaseEntry` que tiene atributo `ObjectID`; `items` = textos no vacíos de hijos `Item.WinPathN` (orden de N); si un `Item.WinPathN` está vacío se usa `Item.PathN`; cada uno pasa por `relocate` y luego `norm`. Error de parseo, sin ese elemento o sin ningún ítem → ruta a `unreadable_mcdb`.
  4. `progress(fase, hechos, total)` se llama con fase `"ficheros"` y `"fichas"`, como mucho cada 500 elementos y al terminar cada fase. `cancel.is_set()` se mira con la misma frecuencia; si está activo → `AnalysisCancelled("Análisis cancelado")`.
  5. Ficheros que desaparecen entre listar y medir (`FileNotFoundError`) se saltan. Otros `OSError` se propagan.

## Errores
- `CacheFolderError("No parece una carpeta de caché de medios de Premiere: <ruta>. Debe contener 'Media Cache' o 'Media Cache Files'.")`.
- `AnalysisCancelled` (arriba).

## Dependencias
- Internas: ninguna. Externas: ninguna.

## `tests/fabrica.py` (ayuda de pruebas, la usarán otros módulos)
```python
def make_mcdb(root: str, name: str, original: str, items: list[str]) -> str  # escribe Media Cache/<name>.mcdb con el XML de arriba; devuelve su ruta
def make_file(path: str, size: int, age_days: float = 0) -> str            # crea fichero de `size` bytes y ajusta mtime a ahora - age_days
```

## Criterio de aceptación
1. Caché sintética con 3 fichas (una con 2 items), 4 ficheros en `Media Cache Files` y `Peak Files\2026-12-16`, 1 `.prmdc2` con `-wal` → 3 entries con sus items en `norm`, 4 `files` con tamaños, 1 `ProjectDb` con nombre correcto (`"DOCUMENTAL"` para `DOCUMENTAL00000000-1111-2222-3333-444444444444.prmdc2`), 2 paths y tamaño sumado.
2. Ficha con XML roto → en `unreadable_mcdb`, el resto se lee.
3. Ficha con `Item.WinPath1` vacío y `Item.Path1` lleno → usa `Item.Path1`. `OriginalWinPath` vacío → usa `OriginalPath`.
4. `relocate("D:\\Vieja\\Peak Files\\2026-12-16\\a.pek", "C:\\Nueva")` → `"C:\\Nueva\\Peak Files\\2026-12-16\\a.pek"`; ruta ya bajo `root` → igual; ruta sin segmento conocido → igual.
5. Carpeta sin subcarpetas de caché → `CacheFolderError`.
6. `cancel` activado antes de empezar → `AnalysisCancelled`.
7. `progress` recibe al menos una llamada final por fase con `hechos == total`.
8. Nombres con tildes y espacios (`Canción de prueba - Año Nuevo.mp3 44100.cfa`) funcionan.

9. Rutas con `\\?\` y `\\?\UNC\` se comparan igual que sin prefijo.
10. `missing_folder` y `external_file` se marcan solo en la ficha afectada.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_cache.py`
