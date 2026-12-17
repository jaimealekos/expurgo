# Módulo `cli`

Nivel: trivial.
Responsabilidad: órdenes de consola `analizar` y `purgar` sobre `servicio.Expurgo`, y punto de entrada del paquete.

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
  - `analizar [--cache RUTA]`: si `--cache`, `set_cache_dir`. Ejecuta `analyze` con progreso en una línea (`\r`) en stderr. Imprime en stdout: carpeta, nº fichas/ficheros, una tabla de filas (`[x]`/`[ ]` conservar, etiqueta, grupo, tamaño con `format_bytes`, nº medios, estado) y el resumen «Se conserva X · Se purga Y · Fichas huérfanas N». Devuelve 0.
  - `purgar [--cache RUTA] [--ejecutar]`: analiza, simula e imprime el resumen y el nº de ficheros/fichas a borrar. Sin `--ejecutar` termina con «Simulación: no se ha borrado nada. Repite con --ejecutar para purgar.» y 0. Con `--ejecutar` llama a `purge(huella)` e imprime lo borrado, omitidos (como mucho 20 rutas) y 0.
  - Errores: `servicio.PurgeBlocked` → mensaje en stderr, código 2. Otros `servicio.ServiceError`, `cache.CacheFolderError`, `config.ConfigError` → mensaje en stderr, código 1. `KeyboardInterrupt` → activa el `cancel` del análisis o purga en curso, «Cancelado.», código 130.
  - Sin suborden → ayuda de argparse y código 2.

## Errores
- Los de arriba; nunca traza de Python para errores esperados.

## Dependencias
- Internas: `servicio`, `cache`, `config`. Externas: ninguna.

## Criterio de aceptación
1. `format_bytes` con los cinco ejemplos.
2. `main(["analizar","--cache",<caché sintética>])` con `EXPURGO_DATOS` en `tmp_path` y `deteccion` parcheado → 0 y stdout con la etiqueta de un proyecto y «Se purga».
3. `main(["purgar","--cache",...])` → 0, «no se ha borrado nada», ficheros intactos.
4. `main(["purgar","--cache",...,"--ejecutar"])` → 0 y ficheros no conservados borrados.
5. Con `running_adobe_apps` → `["Adobe Premiere Pro.exe"]`, `purgar --ejecutar` → 2 y nada borrado.
6. `--cache` a carpeta no válida → 1 con mensaje en stderr.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_cli.py`
