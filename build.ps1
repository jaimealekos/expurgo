# Compila Expurgo con PyInstaller y lo despliega en %LOCALAPPDATA%\Programs\Expurgo conservando su carpeta datos.
# Uso: powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = Join-Path $root '.venv\Scripts\python.exe'
$build = Join-Path $root 'build'
$dist = Join-Path $build 'dist'
$deploy = Join-Path $env:LOCALAPPDATA 'Programs\Expurgo'
$icon = Join-Path $root 'recursos\expurgo.ico'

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

# Despliegue: espejo de la compilación sin tocar datos\ (config, índice, historial).
New-Item -ItemType Directory -Force -Path $deploy | Out-Null
robocopy (Join-Path $dist 'Expurgo') $deploy /MIR /XD datos /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy falló con código $LASTEXITCODE." }
Write-Output "Desplegado en $deploy"
