<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.svg">
    <img alt="Expurgo" src="docs/assets/wordmark.svg" width="633">
  </picture>
</h1>

<p align="center">
  <a href="docs/CHANGELOG.md"><img alt="Versión" src="https://img.shields.io/github/v/release/jaimealekos/expurgo"></a>
  <a href="LICENSE"><img alt="Licencia: MIT" src="https://img.shields.io/badge/license-MIT-green"></a>
  <img alt="Plataforma: Windows" src="https://img.shields.io/badge/platform-Windows-lightgrey">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776ab">
</p>

<p align="center"><strong><!-- SINOPSIS_PROGRAMA -->Limpieza selectiva de la caché de medios de Adobe Premiere Pro<!-- /SINOPSIS_PROGRAMA --></strong></p>

<p align="center"><!-- DESARROLLO_PROGRAMA -->Analiza la caché y muestra qué parte corresponde a cada proyecto o carpeta&nbsp;de&nbsp;medios<br><br>Conserva lo que se marque y purga el resto, siempre con una&nbsp;simulación&nbsp;previa<br><br>Guarda copias de la caché en un&nbsp;momento&nbsp;dado,<br>a las que se puede volver por entero o&nbsp;en&nbsp;parte<!-- /DESARROLLO_PROGRAMA --></p>

Expurgo es una aplicación de escritorio para Windows que limpia de forma selectiva la caché de medios de Adobe Premiere Pro.

La caché de medios acumula fichas, archivos intermedios y bases de datos de proyectos que Premiere ya no necesita. Expurgo analiza esa carpeta, relaciona cada elemento con el proyecto o la carpeta de medios al que pertenece y permite conservar lo que interesa. Todo lo demás se purga tras una simulación previa.

También guarda «fotos» de la caché: copias de su contenido en un momento dado, a las que se puede volver más tarde, por entero o en parte.

## Descarga

La versión compilada para Windows 64 bits está en [Releases](https://github.com/jaimealekos/expurgo/releases/latest). Descarga el zip, descomprímelo y ejecuta `Expurgo.exe`.

![Interfaz de Expurgo](docs/screenshots/01-ventana.png)

## Qué hace

- Detecta la carpeta de caché configurada en Premiere Pro y también permite elegirla a mano.
- Lee los proyectos recientes de Premiere, los proyectos y carpetas que se añadan en la aplicación y los proyectos que ya estaban marcados para conservar.
- Clasifica el contenido de la caché: fichas de medios, archivos de caché, carpetas de Peak Files y bases de datos de proyectos.
- Muestra qué parte de la caché corresponde a cada proyecto o carpeta de medios y agrupa el resto como caché sin proyecto, fichas huérfanas o bases de proyectos no listados.
- Conserva lo que el usuario marque y purga todo lo demás. La selección se guarda entre ejecuciones.

## Qué conserva y qué purga

- **Proyectos y carpetas de medios marcados como conservar**: se conservan su caché y sus fichas. Si un medio lo usa cualquier proyecto marcado, se conserva; una ficha compartida por caché conservada y no conservada se conserva entera. En la lista, una fila sin marcar muestra lo que se liberaría de verdad; si toda su caché la usa algo conservado, pone «compartida» y 0 B, y un clic en el nombre dice quién la usa.
- **Fichas huérfanas**: se purgan siempre, porque el archivo de caché al que apuntan ya no existe.
- **Caché sin ficha**: se purga cuando supera la edad mínima configurada (30 días por defecto).
- **Bases de proyectos (`.prmdc2`, con `-wal` y `-shm`)**: se conservan si corresponden a un proyecto conservado; si no, se purgan.
- **Fichas ilegibles**: nunca se purgan.

No toca los archivos de vista previa de render (`Adobe Premiere Pro Preview Files`) ni los proxies. Solo funciona en Windows.

## Fotos de la caché

Una foto es una carpeta llamada `AAAA.MM.DD - nombre` con los ficheros de la caché tal cual, un inventario y un `descripcion.md` que explica qué contiene. Se puede leer y copiar sin el programa.

![Recuperar una foto](docs/screenshots/02-recuperar-foto.png)

- **Completa o limpia.** La completa guarda toda la caché. La limpia guarda solo la de los proyectos y carpetas marcados «conservar».
- **Foto de referencia.** Con ella se mide la «suciedad»: cuánto ocupa lo que hay en la caché y no está en la foto. Se puede fijar un límite en GB a partir del cual la aplicación avisa.
- **Volver al estado limpio.** Compara la caché con la foto de referencia y, tras confirmarlo, la deja igual que ella.
- **Recuperar.** Hay tres modos: toda la foto, toda la foto sin tocar la caché de lo marcado «conservar», o solo algunos proyectos o carpetas. Siempre se muestra antes qué se quita y qué se trae. Solo se copian las diferencias.
- **Deshacer.** Lo que se quita al recuperar se guarda dentro de la carpeta de caché. La última recuperación se puede deshacer hasta que se haga otra o se pulse «Liberar espacio».
- **Actualizar.** Añade a una foto la caché actual de lo marcado «conservar», sin quitar nada de lo que ya tenía.
- **Buscar medios desaparecidos.** Indica qué medios originales de la foto ya no están en el disco.

Las fotos se guardan en `Cache_Archivo\`, junto al programa; la carpeta se puede cambiar en la vista «Fotos». Los ficheros idénticos entre fotos se comparten mediante enlaces duros cuando el disco lo permite, para que ocupen una sola vez.

Un fichero se considera igual si coinciden su ruta, su tamaño y su fecha de modificación; no se compara el contenido.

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

La interfaz también permite añadir proyectos o carpetas de proyectos, quitar los proyectos añadidos a mano, cambiar el número de días de la caché sin ficha, enviar los archivos a la papelera en lugar de borrarlos definitivamente y consultar el historial de purgas. El botón «Fotos» abre la vista de las fotos de la caché.

### Línea de órdenes

Con argumentos, el programa usa la línea de órdenes:

```
.venv\Scripts\python -m expurgo analizar [--cache RUTA]
.venv\Scripts\python -m expurgo purgar [--cache RUTA] [--ejecutar]
.venv\Scripts\python -m expurgo fotos listar [--cache RUTA]
.venv\Scripts\python -m expurgo fotos crear NOMBRE [--limpia] [--nota TEXTO] [--cache RUTA]
.venv\Scripts\python -m expurgo fotos recuperar TITULO [--conservar] [--ejecutar] [--cache RUTA]
```

- `analizar` muestra los proyectos, las carpetas de medios, el contenido especial y el resumen de lo que se conservaría y se purgaría.
- `purgar` sin `--ejecutar` solo simula e indica cuántos archivos y fichas se borrarían.
- `purgar --ejecutar` ejecuta la purga simulada.
- `fotos listar` muestra las fotos guardadas y marca con `*` la de referencia.
- `fotos crear` guarda una foto completa o, con `--limpia`, solo de lo marcado «conservar».
- `fotos recuperar` sin `--ejecutar` solo compara. Con `--conservar` no toca la caché de lo marcado. Recuperar solo algunos proyectos y deshacer se hacen desde la ventana.
- `--cache RUTA` permite indicar la carpeta de caché directamente.

Ejemplo:

```
.venv\Scripts\python -m expurgo analizar --cache D:\Cache\Premiere
.venv\Scripts\python -m expurgo purgar --cache D:\Cache\Premiere
.venv\Scripts\python -m expurgo purgar --cache D:\Cache\Premiere --ejecutar
```

## Salvaguardas

- La purga exige una simulación previa. Si se cambia la selección o cualquier opción después de simular, hay que volver a simular. La purga solo ejecuta el plan exacto de la última simulación, identificado con una huella SHA-256.
- No se puede purgar, ni crear, actualizar, recuperar o deshacer fotos, mientras Adobe Premiere Pro, Adobe Media Encoder o Adobe After Effects estén abiertos.
- Ante la duda, no se borra: si un proyecto marcado para conservar no aparece o no se puede leer, la purga queda bloqueada hasta que vuelva o se le quite la marca. Si un proyecto o la caché cambian después de simular, hay que repetir la simulación o el análisis.
- Solo una ventana u orden de Expurgo puede escribir a la vez en la misma caché o el mismo archivo de fotos.
- Recuperar exige una comparación previa y solo ejecuta esa comparación. Si el proceso se interrumpe a mitad, la aplicación lo detecta en el siguiente análisis y devuelve la caché a su estado anterior o, si ya estaban movidos todos los ficheros, termina la recuperación.
- Solo se borran rutas situadas dentro de la carpeta de caché. Si una ruta queda fuera, se omite y se anota.
- Los enlaces y uniones de directorio intermedios se detectan y se omiten. Los archivos en uso o sin permiso también se omiten sin detener el resto de la purga.
- El borrado es definitivo por defecto; se puede activar el envío a la papelera en las opciones.

## Datos y configuración

Los datos del programa se guardan en la subcarpeta `datos\` situada junto al programa:

- `config.json`: carpeta de caché, proyectos y carpetas conservados, proyectos añadidos a mano, edad mínima de la caché sin ficha y uso de la papelera.
- `indice\`: índice de medios de los proyectos, para no releerlos en cada análisis.
- `purgas.log`: historial de purgas, una línea JSON por purga.
- `fotos.log`: historial de operaciones con fotos.

La carpeta de datos es portátil: no se usa `%APPDATA%`. La variable de entorno `EXPURGO_DATOS` permite usar otra carpeta de datos en pruebas o usos alternativos.

## Compilar y desplegar

Desde la carpeta `app/`, en Windows:

```
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
```

El script crea el entorno `.venv` si no existe, instala las dependencias, ejecuta las pruebas y compila con PyInstaller dos ejecutables: `Expurgo.exe` (ventana) y `expurgo-cli.exe` (línea de órdenes). El resultado queda en `app/build/dist/Expurgo/` y se copia a la carpeta indicada en la variable `$deploy` de `build.ps1`, sin tocar las carpetas `datos\` ni `Cache_Archivo\` que ya hubiera en ella.

## Desarrollo y pruebas

Requisitos: Python 3.12 en Windows. El programa está en `app/`, y desde ahí se lanzan todas las órdenes de este documento.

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
