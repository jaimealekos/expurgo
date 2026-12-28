# Módulo `proyectos`

Responsabilidad: obtener el conjunto de medios originales que usa un proyecto `.prproj`, con un índice en disco para no releer proyectos que no han cambiado.

## Ficheros
- Código: `expurgo/proyectos.py`.
- Pruebas: `tests/test_proyectos.py`.

## Formato
Un `.prproj` es XML UTF-8 comprimido con gzip (empieza por los bytes `1f 8b`). Puede pesar cientos de MB descomprimido: se lee por líneas en streaming (`gzip.open(path, "rt", encoding="utf-8", errors="replace")`), nunca entero en memoria. Si no empieza por `1f 8b`, se lee como XML de texto plano igual, por líneas. Los medios están en `<ActualMediaFilePath>VALOR</ActualMediaFilePath>` (una o varias por línea). VALOR puede llevar entidades XML (`&amp;`, `&apos;`…): se decodifican con `html.unescape`. Valores formados solo por dígitos se ignoran (son referencias internas).

## Interfaz pública
```python
INDEX_VERSION = 2   # formato del índice; una entrada de otra versión se relee
MEDIA_TAG_RE = re.compile(r"<ActualMediaFilePath>([^<]+)</ActualMediaFilePath>")

class ProjectReadError(Exception): ...

def read_project_media(prproj_path: str) -> frozenset[str]

class ProjectIndex:
    def __init__(self, index_dir: str) -> None
    def media(self, prproj_path: str) -> frozenset[str]
    def forget(self, prproj_path: str) -> None
```
- `read_project_media(path)`: devuelve el conjunto de rutas de medios aplicando `expurgo.cache.norm` a cada una.
- `ProjectIndex(index_dir)`: crea `index_dir` si falta. Cada proyecto se guarda en `index_dir/<sha1 hex de norm(prproj_path) en UTF-8>.json` con `{"version": INDEX_VERSION, "path": <ruta>, "size": <int>, "mtime": <float>, "media": [<rutas norm ordenadas>]}`.
- `media(path)`: si el índice tiene entrada con el mismo `size` y `mtime` (`os.stat`) que el fichero actual, devuelve esos medios sin abrir el `.prproj`; si no, llama a `read_project_media`, guarda la entrada (escritura atómica: `.tmp` + `os.replace`) y devuelve. Una entrada de índice ilegible (JSON corrupto) se trata como inexistente y se reescribe.
- `forget(path)`: borra la entrada del índice si existe.

## Errores
- `ProjectReadError("No se puede leer el proyecto <ruta>: <motivo>")` si el fichero no existe, no se puede abrir o el gzip está corrupto (`OSError`, `EOFError`, `gzip.BadGzipFile`).

- `ProjectReadError` también si falta la raíz `<PremiereData` o su cierre (vacío, a ceros o cortado): nunca se lee como proyecto sin medios.

## Dependencias
- Internas: `expurgo.cache.norm`. Externas: ninguna.

## Cortes
- `media` hace una escritura (índice) tras leer. Muerte antes del `os.replace`: queda `.tmp` y no hay entrada; la siguiente llamada relee y escribe. Caso 6.

## Criterio de aceptación
1. `.prproj` sintético gzip con 3 etiquetas (dos en la misma línea, una con `&amp;`) y una con valor `"1112293707"` → 3 rutas norm, `&` decodificado, el número ignorado.
2. `.prproj` sin comprimir con el mismo contenido → mismo resultado.
3. `ProjectIndex.media` dos veces seguidas: la segunda no abre el `.prproj` (monkeypatch de `read_project_media` que cuenta llamadas: 1).
4. Tras modificar el `.prproj` (cambia mtime/size), `media` relee (contador 2) y devuelve los medios nuevos.
5. Fichero inexistente → `ProjectReadError`; gzip truncado → `ProjectReadError`.
6. Entrada de índice corrupta o `.tmp` residual → `media` relee y devuelve bien.
7. `forget` y luego `media` → relee.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_proyectos.py`
