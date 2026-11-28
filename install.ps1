param(
  [ValidateSet('install','update','uninstall')][string]$Action = 'install',
  [switch]$Desktop,
  [switch]$RemoveData,
  [switch]$DryRun,
  [string]$Python = '',
  [ValidatePattern('\A[0-9a-f]{32}\z')][string]$TestInstance
)
$ErrorActionPreference = 'Stop'
$installedScope = Split-Path (Split-Path $PSScriptRoot) -Leaf
if ($installedScope -match '\AINK14-Test-([0-9a-f]{32})\z') {
    if ($TestInstance -and $TestInstance -ne $Matches[1]) { throw 'Instancia de prueba incorrecta.' }
    $TestInstance = $Matches[1]
}
$homeDir = Join-Path $env:LOCALAPPDATA 'INK14'
$name = 'INK 14'
$task = 'INK14-Maintenance'
if ($TestInstance) {
    $TestInstance = $TestInstance.ToLowerInvariant()
    $homeDir = Join-Path ([IO.Path]::GetTempPath()) "INK14-Test-$TestInstance"
    $name = "INK 14 Test $TestInstance"
    $task = "INK14-Test-$TestInstance"
}
$app = Join-Path $homeDir 'app'
$start = Join-Path ([Environment]::GetFolderPath('Programs')) "$name.lnk"
$desktopLink = Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) "$name.lnk"
$pythonw = Join-Path $app '.venv\Scripts\pythonw.exe'
$icon = Join-Path $app 'ink14app\ink14.ico'
$sourceIcon = Join-Path $PSScriptRoot 'ink14app\ink14.ico'
$marker = Join-Path $app '.ink14-managed'
if ($RemoveData -and $Action -ne 'uninstall') { throw '-RemoveData solo se acepta al desinstalar.' }
if ($Action -ne 'uninstall') {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'No se encontró uv.' }
    if (-not $Python) {
        $Python = & uv python find 3.13 --no-managed-python 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $Python) {
            throw 'No se encontró Python 3.13. Instálalo o indica su ruta con -Python.'
        }
    }
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw "No se encontró Python: $Python" }
    & $Python -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'Se requiere Python 3.13.' }
}
if ($DryRun) {
    [pscustomobject]@{ Action=$Action; App=$app; Data=(Join-Path $homeDir 'data'); Start=$start;
        Desktop=$Desktop.IsPresent; PreserveData=(-not $RemoveData); Task=$task; Python=$Python; Icon=$icon }
    return
}
if ($TestInstance -and (Test-Path -LiteralPath $homeDir)) {
    $scopeMarker = Join-Path $homeDir '.ink14-test'
    foreach ($target in @($homeDir, $app, (Join-Path $homeDir 'data'), $scopeMarker, $marker)) {
        $item = Get-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'La instancia de prueba no admite enlaces en sus rutas de instalación o datos.'
        }
    }
    if (-not (Test-Path -LiteralPath $scopeMarker -PathType Leaf) -or
        (Get-Content -LiteralPath $scopeMarker -Raw).Trim() -cne $TestInstance) {
        throw 'La carpeta de prueba existe y no pertenece a esta instancia.'
    }
}
$shell = New-Object -ComObject WScript.Shell
$launcher = Join-Path $app 'launch.pyw'
foreach ($path in @($start, $desktopLink)) {
    if (-not (Test-Path -LiteralPath $path)) { continue }
    $link = $shell.CreateShortcut($path)
    if ($link.TargetPath -ne $pythonw -or $link.Arguments -ne ('"{0}" gui' -f $launcher)) {
        if ($TestInstance -or $Action -ne 'uninstall') { throw "Ya existe un acceso ajeno en $path" }
    }
}
if ($TestInstance -and $Action -eq 'uninstall' -and -not (Test-Path -LiteralPath $homeDir)) { return }
& (Join-Path $PSScriptRoot 'task.ps1') verify $pythonw $TestInstance
if ($Action -eq 'uninstall') {
    & (Join-Path $PSScriptRoot 'task.ps1') remove $pythonw $TestInstance
    foreach ($link in @($start,$desktopLink)) {
        if (Test-Path -LiteralPath $link -PathType Leaf) {
            $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
            if ($shortcut.TargetPath -eq $pythonw -and $shortcut.Arguments -eq ('"{0}" gui' -f $launcher)) {
                Remove-Item -LiteralPath $link
            }
        }
    }
    if (Test-Path -LiteralPath (Join-Path $app '.ink14-managed') -PathType Leaf) {
        Remove-Item -LiteralPath $app -Recurse
    }
    $data = Join-Path $homeDir 'data'
    if ($RemoveData -and (Test-Path -LiteralPath $data -PathType Container)) {
        Remove-Item -LiteralPath $data -Recurse
    }
    return
}
if ((Test-Path -LiteralPath $app) -and -not (Test-Path -LiteralPath $marker -PathType Leaf)) {
    throw "La carpeta $app existe y no pertenece a este instalador."
}
if (-not (Test-Path -LiteralPath $sourceIcon -PathType Leaf)) { throw "No se encontró el icono: $sourceIcon" }
New-Item -ItemType Directory -Path $app -Force | Out-Null
if ($TestInstance) {
    Set-Content -LiteralPath (Join-Path $homeDir '.ink14-test') -Value $TestInstance
}
Set-Content -LiteralPath $marker -Value 'INK14'
foreach ($file in @('launch.pyw','task.ps1','install.ps1','pyproject.toml','uv.lock','README.md','ENVIRONMENT.md','LICENSE')) {
    $source = Join-Path $PSScriptRoot $file
    if ($source -ne (Join-Path $app $file)) { Copy-Item -LiteralPath $source -Destination $app -Force }
}
if ($PSScriptRoot -ne $app) {
    New-Item -ItemType Directory -Path (Join-Path $app 'ink14app') -Force | Out-Null
    Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'ink14app') -Filter '*.py' | Copy-Item -Destination (Join-Path $app 'ink14app') -Force
    Copy-Item -LiteralPath $sourceIcon -Destination $icon -Force
}
$previousEnv = $env:UV_PROJECT_ENVIRONMENT
try {
    $env:UV_PROJECT_ENVIRONMENT = Join-Path $app '.venv'
    & uv sync --project $app --locked --no-dev --python $Python
    if ($LASTEXITCODE -ne 0) { throw 'uv no pudo instalar las dependencias.' }
} finally {
    $env:UV_PROJECT_ENVIRONMENT = $previousEnv
}
$pythonExe = Join-Path $app '.venv\Scripts\python.exe'
& $pythonExe (Join-Path $app 'launch.pyw') status
if ($LASTEXITCODE -ne 0) { throw 'El estado inicial no se pudo abrir.' }
& (Join-Path $app 'task.ps1') register $pythonw $TestInstance
$links = @($start)
if ($Desktop) { $links += $desktopLink }
foreach ($path in $links) {
    $shortcut = $shell.CreateShortcut($path)
    if ((Test-Path -LiteralPath $path) -and $shortcut.TargetPath -ne $pythonw) {
        throw "Ya existe un acceso ajeno en $path"
    }
    $shortcut.TargetPath = $pythonw
    $shortcut.Arguments = '"{0}" gui' -f (Join-Path $app 'launch.pyw')
    $shortcut.WorkingDirectory = $app
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = 'INK / 14 — mantenimiento de impresora'
    $shortcut.Save()
}
