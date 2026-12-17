# Expurgo

Expurgo es una aplicación de escritorio para Windows que limpia de forma selectiva la caché de medios de Adobe Premiere Pro.

La caché de medios acumula fichas, archivos intermedios y bases de datos de proyectos que Premiere ya no necesita. Expurgo analiza esa carpeta, relaciona cada elemento con el proyecto o la carpeta de medios al que pertenece y permite conservar lo que interesa. Todo lo demás se purga tras una simulación previa.

## Descarga

La versión compilada para Windows 64 bits está en [Releases](https://github.com/jaimealekos/expurgo/releases/latest). Descarga el zip, descomprímelo y ejecuta `Expurgo.exe`.

![Interfaz de Expurgo](docs/captura.png)

## Qué hace

- Detecta la carpeta de caché configurada en Premiere Pro y también permite elegirla a mano.
- Lee los proyectos recientes de Premiere, los proyectos y carpetas que se añadan en la aplicación y los proyectos que ya estaban marcados para conservar.
- Clasifica el contenido de la caché: fichas de medios, archivos de caché, carpetas de Peak Files y bases de datos de proyectos.
- Muestra qué parte de la caché corresponde a cada proyecto o carpeta de medios y agrupa el resto como caché sin proyecto, fichas huérfanas o bases de proyectos no listados.
- Conserva lo que el usuario marque y purga todo lo demás. La selección se guarda entre ejecuciones.

## Qué conserva y qué purga

- **Proyectos y carpetas de medios marcados como conservar**: se conservan su caché y sus fichas. Si un medio lo usa cualquier proyecto marcado, se conserva; una ficha compartida por caché conservada y no conservada se conserva entera.
- **Fichas huérfanas**: se purgan siempre, porque el archivo de caché al que apuntan ya no existe.
- **Caché sin ficha**: se purga cuando supera la edad mínima configurada (30 días por defecto).
- **Bases de proyectos (`.prmdc2`, con `-wal` y `-shm`)**: se conservan si corresponden a un proyecto conservado; si no, se purgan.
- **Fichas ilegibles**: nunca se purgan.

No toca los archivos de vista previa de render (`Adobe Premiere Pro Preview Files`) ni los proxies. Solo funciona en Windows.

## Uso

### Ventana

Sin argumentos se abre la ventana de la aplicación:

```
.venv\Scripts\python -m expurgo
```

1. Elige la carpeta de caché detectada o pulsa «Cambiar…» para indicar otra.
2. Pulsa «Analizar» y espera a que termine.
3. Marca «conservar» en los proyectos y carpetas de medios que quieras mantener.
4. Pulsa «Simular purga» para revisar qué se conservaría y qué se borraría. La simulación no modifica el disco.
5. Si el resultado es correcto, pulsa «Purgar» y confirma la acción.

La interfaz también permite añadir proyectos o carpetas de proyectos, quitar los proyectos añadidos a mano, cambiar el número de días de la caché sin ficha, enviar los archivos a la papelera en lugar de borrarlos definitivamente y consultar el historial de purgas.

### Línea de órdenes

Con argumentos, el programa usa la línea de órdenes:

```
.venv\Scripts\python -m expurgo analizar [--cache RUTA]
.venv\Scripts\python -m expurgo purgar [--cache RUTA] [--ejecutar]
```

- `analizar` muestra los proyectos, las carpetas de medios, el contenido especial y el resumen de lo que se conservaría y se purgaría.
- `purgar` sin `--ejecutar` solo simula e indica cuántos archivos y fichas se borrarían.
- `purgar --ejecutar` ejecuta la purga simulada.
- `--cache RUTA` permite indicar la carpeta de caché directamente.

Ejemplo:

```
.venv\Scripts\python -m expurgo analizar --cache D:\Cache\Premiere
.venv\Scripts\python -m expurgo purgar --cache D:\Cache\Premiere
.venv\Scripts\python -m expurgo purgar --cache D:\Cache\Premiere --ejecutar
```

## Salvaguardas

- La purga exige una simulación previa. Si se cambia la selección o cualquier opción después de simular, hay que volver a simular. La purga solo ejecuta el plan exacto de la última simulación, identificado con una huella SHA-256.
- No se puede purgar mientras Adobe Premiere Pro o Adobe Media Encoder estén abiertos.
- Solo se borran rutas situadas dentro de la carpeta de caché. Si una ruta queda fuera, se omite y se anota.
- Los enlaces y uniones de directorio intermedios se detectan y se omiten. Los archivos en uso o sin permiso también se omiten sin detener el resto de la purga.
- El borrado es definitivo por defecto; se puede activar el envío a la papelera en las opciones.

## Datos y configuración

Los datos del programa se guardan en la subcarpeta `datos\` situada junto al programa:

- `config.json`: carpeta de caché, proyectos y carpetas conservados, proyectos añadidos a mano, edad mínima de la caché sin ficha y uso de la papelera.
- `indice\`: índice de medios de los proyectos, para no releerlos en cada análisis.
- `purgas.log`: historial de purgas, una línea JSON por purga.

La carpeta de datos es portátil: no se usa `%APPDATA%`. La variable de entorno `EXPURGO_DATOS` permite usar otra carpeta de datos en pruebas o usos alternativos.

## Compilar y desplegar

Desde la raíz del proyecto, en Windows:

```
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

El script crea el entorno `.venv` si no existe, instala las dependencias, ejecuta las pruebas y compila con PyInstaller dos ejecutables: `Expurgo.exe` (ventana) y `expurgo-cli.exe` (línea de órdenes). El resultado queda en `build/dist/Expurgo/` y se copia a la carpeta indicada en la variable `$deploy` de `build.ps1`, conservando los datos que ya hubiera en su subcarpeta `datos\`.

## Desarrollo y pruebas

Requisitos: Python 3.12 en Windows.

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
```

Ejecutar las pruebas, que no usan la red:

```
.venv\Scripts\python -m pytest -q
```

Ejecutar en desarrollo:

```
.venv\Scripts\python -m expurgo
.venv\Scripts\python -m expurgo analizar --cache D:\Cache\Premiere
```

La arquitectura y los contratos de los módulos están en `docs/ARQUITECTURA.md` y `docs/modulos/`.

## Licencia

MIT. Consulta `LICENSE`.
