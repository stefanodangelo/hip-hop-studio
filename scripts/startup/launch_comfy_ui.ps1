# Start ComfyUI with the settings from .env. Ctrl+C stops it.
# The app uses a ComfyUI that is already running, and leaves it running when the app stops.

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$envFile = Join-Path $repo '.env'

if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $repo '.env.example') $envFile
    Write-Host 'Created .env from .env.example. Check the paths in it if something fails.'
}

# Same rules as the app: KEY=VALUE lines, and real environment variables win over the file.
$settings = @{}
foreach ($line in Get-Content $envFile -Encoding UTF8) {
    if ($line -match '^\s*(HHS_\w+)\s*=(.*)$') {
        $settings[$Matches[1]] = $Matches[2].Trim().Trim('"', "'")
    }
}
function Get-Setting([string]$name, [string]$default) {
    $value = [Environment]::GetEnvironmentVariable("HHS_$name")
    if (-not $value) { $value = $settings["HHS_$name"] }
    if ($value) { $value } else { $default }
}

$root = Get-Setting 'COMFY_ROOT' ''
if (-not $root -or -not (Test-Path (Join-Path $root 'main.py'))) {
    throw "HHS_COMFY_ROOT in .env does not point to a ComfyUI folder: '$root'"
}

$python = Get-Setting 'COMFY_PYTHON' ''
if (-not $python) {
    $python = 'venv\Scripts\python.exe', '.venv\Scripts\python.exe', '..\python_embeded\python.exe' |
        ForEach-Object { Join-Path $root $_ } |
        Where-Object { Test-Path $_ } |
        Select-Object -First 1
}
if (-not $python) {
    throw "No Python found for ComfyUI in $root. Set HHS_COMFY_PYTHON in .env."
}

$hostName = Get-Setting 'COMFY_HOST' '127.0.0.1'
$port = Get-Setting 'COMFY_PORT' '8188'
$extra = @((Get-Setting 'COMFY_ARGS' '') -split '\s+' | Where-Object { $_ })

if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
    Write-Host "Something is already listening on port $port, so ComfyUI is probably running."
    exit 0
}

Write-Host "Starting ComfyUI on http://${hostName}:$port"
Push-Location $root
try {
    & $python main.py --listen $hostName --port $port --disable-auto-launch @extra
}
finally {
    Pop-Location
}
exit $LASTEXITCODE
