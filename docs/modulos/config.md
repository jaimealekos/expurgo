# Módulo `config`

Nivel: trivial.
Responsabilidad: localizar la carpeta portátil de datos del programa y leer/guardar la configuración persistente.

## Ficheros
- Código: `expurgo/config.py` (y `expurgo/__init__.py` vacío si no existe).
- Pruebas: `tests/test_config.py`.

## Interfaz pública
```python
DATA_ENV = "EXPURGO_DATOS"
DEFAULT_UNREFERENCED_MIN_AGE_DAYS = 30

class ConfigError(Exception): ...

def app_dir() -> str
def data_dir() -> str

@dataclass
class Config:
    cache_dir: str = ""
    keep_projects: list[str] = field(default_factory=list)       # rutas .prproj a conservar
    keep_media_prefixes: list[str] = field(default_factory=list) # carpetas de medios a conservar
    extra_projects: list[str] = field(default_factory=list)      # .prproj añadidos a mano
    project_folders: list[str] = field(default_factory=list)     # carpetas cuyos .prproj se listan
    unreferenced_min_age_days: int = DEFAULT_UNREFERENCED_MIN_AGE_DAYS
    use_recycle_bin: bool = False

def config_path() -> str
def load_config(path: str | None = None) -> Config
def save_config(cfg: Config, path: str | None = None) -> None
```
- `app_dir()`: si `getattr(sys, "frozen", False)`, `os.path.dirname(sys.executable)`; si no, la carpeta padre del paquete `expurgo` (raíz del repositorio).
- `data_dir()`: `os.environ[DATA_ENV]` si existe y no está vacía; si no, `os.path.join(app_dir(), "datos")`. Crea la carpeta si falta (`os.makedirs(..., exist_ok=True)`) y devuelve su ruta absoluta. Nunca usa `%APPDATA%` ni el registro: la carpeta del programa es portátil.
- `config_path()`: `os.path.join(data_dir(), "config.json")`.
- `load_config(path)`: `path` por defecto `config_path()`. Fichero inexistente → `Config()` por defecto. Claves desconocidas se ignoran; claves que faltan toman el valor por defecto. JSON UTF-8.
- `save_config(cfg, path)`: escritura atómica: escribe `path + ".tmp"` (UTF-8, `ensure_ascii=False`, `indent=2`) y `os.replace` sobre `path`. Crea la carpeta padre si falta.

## Errores
- `ConfigError` cuando el JSON no se puede leer o no es un objeto, o un campo tiene tipo incorrecto (p. ej. `keep_projects` no es lista de str, `unreferenced_min_age_days` no es int ≥ 0). Mensaje: `"config.json no válido (<ruta>): <motivo>. Corrígelo o bórralo para empezar de cero."`.

## Dependencias
- Internas: ninguna. Externas: ninguna (biblioteca estándar).

## Cortes
- `save_config` hace una sola escritura visible (`os.replace`). Si el proceso muere antes del replace queda `config.json.tmp` y `config.json` intacto; la siguiente `save_config` lo sobrescribe. Caso 6.

## Criterio de aceptación
1. Con `EXPURGO_DATOS=<tmp>`, `data_dir()` devuelve `<tmp>` (absoluta) y la crea si no existe.
2. Sin la variable y sin `sys.frozen`, `data_dir()` == `<raíz del repo>/datos` (raíz = padre de la carpeta `expurgo`).
3. Con `sys.frozen=True` y `sys.executable=<x>/Expurgo.exe` (monkeypatch), `app_dir()` == `<x>`.
4. `load_config` de fichero inexistente → `Config()` por defecto.
5. Ida y vuelta: `save_config` + `load_config` devuelve un `Config` igual, con rutas con tildes y barras invertidas.
6. Con `config.json.tmp` residual y `config.json` válido, `load_config` lee `config.json` y `save_config` funciona.
7. JSON corrupto → `ConfigError` con la ruta en el mensaje. Tipo incorrecto en un campo → `ConfigError`.
8. Claves desconocidas se ignoran; claves que faltan, valor por defecto.

## Comando de pruebas
`.venv/Scripts/python -m pytest -q tests/test_config.py`
