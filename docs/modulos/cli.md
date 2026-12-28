# Módulo `cli`

Responsabilidad: órdenes de consola `analizar`, `purgar` y `fotos` sobre `servicio.Expurgo`, y punto de entrada del paquete.

## Ficheros
- Código: `expurgo/cli.py`, `expurgo/__main__.py`.
- Pruebas: `tests/test_cli.py`.

## Interfaz pública
```python
def main(argv: list[str] | None = None) -> int
def format_bytes(n: int) -> str
```
- `__main__.py`: define `def main() -> None`: si `len(sys.argv) > 1` → `sys.exit(cli.main(sys.argv[1:]))`; si no → `from expurgo.ui import app; app.run()` (importación dentro de la rama para que la consola no cargue pywebview). Termina con `if __name__ == "__main__": main()`. Usa importaciones absolutas (`from expurgo import cli`): PyInstaller lo ejecuta como script.
- `format_bytes(n)`: castellano, coma decimal, dos decimales a partir de KB: `0` → `"0 B"`, `512` → `"512 B"`, `1536` → `"1,50 KB"`, `12_080_000_000` → `"11,25 GB"` (base 1024: B, KB, MB, GB, TB).
- `main(argv)` con `argparse` (programa `expurgo`):
  - `analizar [--cache RUTA]`: si `--cache`, `set_cache_dir`. Ejecuta `analyze` con progreso en una línea (`\r`) en stderr. Imprime en stdout: carpeta, nº fichas/ficheros, una tabla de filas (`[x]`/`[ ]` conservar, etiqueta, grupo, tamaño con `format_bytes` (`bytes` en las conservadas, `freed_bytes` en las demás), nº medios, estado) y el resumen «Se conserva X · Se purga Y · Fichas huérfanas N». Devuelve 0.
  - `purgar [--cache RUTA] [--ejecutar]`: analiza, simula e imprime el resumen y el nº de ficheros/fichas a borrar. Sin `--ejecutar` termina con «Simulación: no se ha borrado nada. Repite con --ejecutar para purgar.» y 0. Con `--ejecutar` llama a `purge(huella)` e imprime lo borrado, omitidos (como mucho 20 rutas) y 0.
  - `fotos listar [--cache RUTA]`: `photos.overview()`. Imprime la carpeta de archivo y una línea por foto (`*` si es la referencia, título, tipo, tamaño, nº ficheros; las dañadas, su `error`); sin fotos, «No hay fotos.». Si `undo_error` no está vacío, va a stderr. 0.
  - `fotos crear NOMBRE [--limpia] [--nota TEXTO] [--cache RUTA]`: `analyze` y `photos.create(NOMBRE, limpia, nota)`. Imprime título, nº ficheros, tamaño y carpeta. 0.
  - `fotos recuperar TITULO [--conservar] [--ejecutar] [--cache RUTA]`: `analyze`, `photos.compare(TITULO, modo)` con modo `recuperacion.MODE_EXACT`, o `MODE_KEEP` con `--conservar`. Imprime nº y tamaño de lo que se quita y de lo que se copia, y los grupos de cada parte. Con `same`: «La caché ya coincide con la foto.» y 0. Sin `--ejecutar`: «Comparación: no se ha cambiado nada. Repite con --ejecutar para recuperar.» y 0. Con `--ejecutar`: `photos.restore(huella)`, imprime quitados, copiados y «Puedes deshacerlo desde la ventana de Expurgo.». 0.
  - Los `warnings` de `analyze` van a stderr en todas las órdenes que analizan. `fotos` sin suborden → su ayuda y código 2.
  - Errores: `servicio.PurgeBlocked` → mensaje en stderr, código 2. Otros `servicio.ServiceError`, `cache.CacheFolderError`, `config.ConfigError`, `OSError` → mensaje en stderr, código 1. Ctrl+C → activa el `cancel` de la tarea en curso, que para en su siguiente punto de control (la purga deja historial), código 130; un segundo Ctrl+C corta en el acto.
  - `purgar`: los `blockers` van a stderr; con `--ejecutar`, código 2 sin borrar nada.
  - Sin suborden → ayuda de argparse y código 2.

## Errores
- Los de arriba; nunca traza de Python para errores esperados.

## Dependencias
- Internas: `servicio`, `recuperacion` (modos), `cache`, `config`. Externas: ninguna.

## Criterio de aceptación
1. `format_bytes` con los cinco ejemplos.
2. `main(["analizar","--cache",<caché sintética>])` con `EXPURGO_DATOS` en `tmp_path` y `deteccion` parcheado → 0 y stdout con la etiqueta de un proyecto y «Se purga».
3. `main(["purgar","--cache",...])` → 0, «no se ha borrado nada», ficheros intactos.
4. `main(["purgar","--cache",...,"--ejecutar"])` → 0 y ficheros no conservados borrados.
5. Con `running_adobe_apps` → `["Adobe Premiere Pro.exe"]`, `purgar --ejecutar` → 2 y nada borrado.
6. `--cache` a carpeta no válida → 1 con mensaje en stderr.
7. `fotos crear` y `fotos listar` sobre caché sintética, con el archivo en `tmp_path` → la foto existe y se lista; `--limpia` sin nada marcado → 1.
8. `fotos recuperar` sin `--ejecutar` → caché intacta; con `--ejecutar` → la caché vuelve al contenido de la foto; con `--conservar`, respeta la caché nueva de un proyecto marcado.
9. Título desconocido → 1 con mensaje; Premiere abierto con `--ejecutar` → 2 y caché intacta.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_cli.py`
