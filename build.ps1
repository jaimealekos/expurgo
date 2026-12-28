# Compila Expurgo con PyInstaller y lo despliega en %LOCALAPPDATA%\Programs\Expurgo conservando su carpeta datos.
# Uso: powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
$build = Join-Path $root 'build'
$dist = Join-Path $build 'dist'
$deploy = Join-Path $env:LOCALAPPDATA 'Programs\Expurgo'
$icon = Join-Path $root 'recursos\expurgo.ico'

# Con el programa abierto sus ficheros están bloqueados y el despliegue quedaría a medias.
$running = Get-Process -Name 'Expurgo', 'expurgo-cli' -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith($deploy + '\', [StringComparison]::OrdinalIgnoreCase) }
if ($running) { throw "Expurgo está abierto en $deploy. Ciérralo y vuelve a compilar." }

if (-not (Test-Path $py)) {
    python -m venv (Join-Path $root '.venv')
    & $py -m pip install -q -r (Join-Path $root 'requirements-dev.txt')
    if ($LASTEXITCODE) { throw 'No se pudieron instalar las dependencias.' }
}

& $py -m pytest -q $root
if ($LASTEXITCODE) { throw 'Pruebas en rojo: no se compila.' }

$web = (Join-Path $root 'expurgo\ui\web') + ';expurgo\ui\web'
$common = @('--noconfirm', '--onedir', '--distpath', $dist, '--workpath', (Join-Path $build 'work'),
            '--specpath', $build, '--add-data', $web, '--paths', $root, '--icon', $icon)
# Ventana (sin consola) y línea de órdenes (con consola), mismo contenido.
& $py -m PyInstaller @common --windowed --name Expurgo (Join-Path $root 'expurgo\__main__.py')
if ($LASTEXITCODE) { throw 'PyInstaller falló (Expurgo).' }
& $py -m PyInstaller @common --console --name expurgo-cli (Join-Path $root 'expurgo\__main__.py')
if ($LASTEXITCODE) { throw 'PyInstaller falló (expurgo-cli).' }
Copy-Item (Join-Path $dist 'expurgo-cli\expurgo-cli.exe') (Join-Path $dist 'Expurgo') -Force

# Despliegue: espejo solo de _internal y copia de los dos .exe.
# No se usa /MIR sobre toda la carpeta porque borraría datos\, Cache_Archivo\
# y cualquier carpeta de fotos que el usuario ponga ahí.
New-Item -ItemType Directory -Force -Path $deploy | Out-Null
$internal = Join-Path $deploy '_internal'
New-Item -ItemType Directory -Force -Path $internal | Out-Null
robocopy (Join-Path $dist 'Expurgo\_internal') $internal /MIR /R:2 /W:2 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy falló con código $LASTEXITCODE." }
Copy-Item (Join-Path $dist 'Expurgo\Expurgo.exe') $deploy -Force
Copy-Item (Join-Path $dist 'Expurgo\expurgo-cli.exe') $deploy -Force
Write-Output "Desplegado en $deploy"
