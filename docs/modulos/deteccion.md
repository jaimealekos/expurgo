# Módulo `deteccion`

Responsabilidad: encontrar en el sistema las carpetas de caché de Adobe, los proyectos recientes de Premiere, los `.prproj` de una carpeta y las apps de Adobe abiertas.

## Ficheros
- Código: `expurgo/deteccion.py`.
- Pruebas: `tests/test_deteccion.py`.

## Interfaz pública
```python
ADOBE_PROCESSES = (...)        # ejecutables de Premiere Pro, Media Encoder y After Effects, también «(Beta)»
ADOBE_PROCESS_NAMES = {...}    # ejecutable -> nombre legible
CACHE_SUBFOLDERS = ("Media Cache", "Media Cache Files", "Peak Files")
AUTOSAVE_FOLDER = "Adobe Premiere Pro Auto-Save"

@dataclass(frozen=True)
class CacheLocation:
    path: str     # ruta absoluta, sin barra final
    source: str   # p. ej. "registro · Common 24.0" o "ubicación por defecto"

def find_cache_locations() -> list[CacheLocation]
def recent_projects() -> list[str]
def list_projects_in(folder: str) -> list[str]
def running_adobe_apps() -> list[str]   # nombres legibles
def split_database(cache_dir: str) -> str

# Funciones puras de apoyo (públicas para probarlas):
def is_cache_folder(path: str) -> bool
def parse_registry_versions(entries: list[tuple[str, str]]) -> list[CacheLocation]
def parse_prefs_mru(text: str) -> list[str]
def parse_tasklist_csv(text: str) -> list[str]
```
- `split_database(cache_dir)`: si alguna versión del registro separa ficheros (`FolderPath`) y fichas (`DatabasePath`) y `cache_dir` es una de las dos, devuelve la otra; `""` si no. El servicio bloquea la purga con ella.
- `is_cache_folder(path)`: True si `path` es carpeta y contiene al menos una de `CACHE_SUBFOLDERS`.
- `parse_registry_versions(entries)`: `entries` = lista de `(versión, FolderPath)` p. ej. `[("24.0", "D:\\Cache\\Premiere"), ("27.0", "")]`. Descarta valores vacíos, quita barras finales, ordena por versión descendente (numérica: "27.0" > "24.0" > "9.0"), elimina rutas repetidas (comparación con `os.path.normcase(os.path.normpath)`, se queda la de versión más alta) y devuelve `CacheLocation(path, f"registro · Common {versión}")`. No comprueba el disco.
- `find_cache_locations()`: lee con `winreg` todas las subclaves de `HKCU\Software\Adobe` cuyo nombre sea `Common <versión>` y su subclave `Media Cache`, valor `FolderPath` (falta clave o valor → se salta). Pasa por `parse_registry_versions`, se queda con las que cumplen `is_cache_folder`, y con `prefer_premiere(locs, premiere_versions())` pone primero las de versiones de Premiere instaladas (carpetas de `Documents\Adobe\Premiere Pro`), con source `"registro · Premiere Pro <ver>"`, y después las demás con source `"registro · Common <ver> (otra app de Adobe)"`; y añade al final `%APPDATA%\Adobe\Common` como `"ubicación por defecto"` si cumple `is_cache_folder` y no está ya. Sin resultados → lista vacía (no es error).
- `parse_prefs_mru(text)`: extrae con regex `MRU\.Document\.(\d+)>(?:\\\\\?\\)?([^<]+?\.prproj)<` (ignorar mayúsculas), ordena por el número N ascendente (N=1 es el más reciente) decodifica las entidades XML y quita el prefijo `\\?\` (`\\?\UNC\` pasa a `\\`). Devuelve rutas sin repetir (normcase), en ese orden.
- `recent_projects()`: para cada `Documents\Adobe\Premiere Pro\<ver>` (Documents = `os.path.expanduser("~\\Documents")`), versiones de mayor a menor, cada `Profile-*\Adobe Premiere Pro Prefs` (leer como texto UTF-8 con `errors="replace"`): concatena `parse_prefs_mru`, quita repetidas (normcase) y las que no existen en disco.
- `list_projects_in(folder)`: todos los `*.prproj` bajo `folder` (recursivo, mayúsculas indiferentes), excluyendo cualquiera con un componente de ruta igual a `AUTOSAVE_FOLDER` (normcase). Ordenados alfabéticamente. Carpeta inexistente → `FileNotFoundError` con mensaje `"No existe la carpeta de proyectos: <ruta>"`.
- `parse_tasklist_csv(text)`: salida de `tasklist /FO CSV /NH`; devuelve los nombres legibles de los `ADOBE_PROCESSES` presentes (comparación sin mayúsculas), sin repetir, en el orden de `ADOBE_PROCESSES`.
- `running_adobe_apps()`: ejecuta `tasklist /FO CSV /NH` con `subprocess.run(..., capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)` y aplica `parse_tasklist_csv`. Si `tasklist` falla → `RuntimeError("No se pudo comprobar si Premiere está abierto (tasklist): <detalle>")`.

## Errores
- `FileNotFoundError` en `list_projects_in` (arriba). `RuntimeError` en `running_adobe_apps` (arriba). Errores de lectura de un fichero de preferencias concreto: se salta ese fichero (no se silencia todo: solo `OSError` de ese fichero).

## Dependencias
- Internas: ninguna. Externas: ninguna (`winreg`, `subprocess`, `re`, `glob`, `os`).

## Criterio de aceptación
1. `parse_registry_versions([("23.0","C:\\A\\"),("24.0","C:\\B"),("27.0","")])` → `[CacheLocation("C:\\B","registro · Common 24.0"), CacheLocation("C:\\A","registro · Common 23.0")]`.
2. Misma ruta en dos versiones (distinta capitalización) → una sola entrada, la de versión mayor. Orden numérico: "10.0" va antes que "9.0".
3. `parse_prefs_mru` con texto que tiene `MRU.Document.2>\\?\C:\X\b.prproj<` y `MRU.Document.1>\\?\C:\X\a.prproj<` → `["C:\\X\\a.prproj", "C:\\X\\b.prproj"]`; ignora líneas que no son `.prproj`.
4. `is_cache_folder`: carpeta con `Peak Files` → True; carpeta vacía → False; ruta inexistente → False.
5. `list_projects_in` sobre árbol en `tmp_path` con `a.prproj`, `sub/B.PRPROJ`, `Adobe Premiere Pro Auto-Save/c.prproj`, `x.txt` → las dos primeras, ordenadas. Carpeta inexistente → `FileNotFoundError`.
6. `parse_tasklist_csv` con líneas `"Adobe Premiere Pro.exe","1234",...` y `"explorer.exe",...` → `["Adobe Premiere Pro"]`; texto sin Adobe → `[]`.
7. `recent_projects` con `expanduser` parcheado a un `tmp_path` con dos versiones de Prefs → orden por versión descendente, sin repetidas y sin inexistentes.
8. `find_cache_locations` con `winreg` parcheado (función interna que devuelve `entries`) y `APPDATA` en `tmp_path` → incluye la del registro y la por defecto, en ese orden, solo las que existen.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_deteccion.py`
