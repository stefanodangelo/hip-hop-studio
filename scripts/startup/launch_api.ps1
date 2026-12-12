# Start the app: backend API and web page on http://localhost:8100. Ctrl+C stops it.
#   -Lan      also listen on your Wi-Fi and print a link for the phone
#   -Rebuild  rebuild the web app first (do this after changing anything in web/)
param(
    [switch]$Lan,
    [switch]$Rebuild
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$envFile = Join-Path $repo '.env'

if (Get-NetTCPConnection -LocalPort 8100 -State Listen -ErrorAction SilentlyContinue) {
    Write-Host 'Something is already listening on port 8100, so the app is probably running: http://localhost:8100'
    exit 0
}

if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $repo '.env.example') $envFile
    Write-Host 'Created .env from .env.example. Check the paths in it if something fails.'
}

# The app defaults to the ACE-Step API. Without an ACE-Step install, use ComfyUI instead.
$configured = @(Get-Content $envFile -Encoding UTF8) -match '^\s*HHS_(ENGINE|ACESTEP_ROOT)\s*=\s*\S'
if (-not $configured -and -not $env:HHS_ENGINE -and -not $env:HHS_ACESTEP_ROOT) {
    $env:HHS_ENGINE = 'comfyui'
    Write-Host 'No engine configured, using ComfyUI.'
}

Push-Location $repo
try {
    if ($Rebuild -or -not (Test-Path 'web\dist\index.html')) {
        Push-Location 'web'
        try {
            npm install
            if ($LASTEXITCODE -ne 0) { throw 'npm install failed' }
            npm run build
            if ($LASTEXITCODE -ne 0) { throw 'web build failed' }
        }
        finally {
            Pop-Location
        }
    }

    $serve = @('serve')
    if ($Lan) { $serve += '--lan' }
    uv run hhs @serve
}
finally {
    Pop-Location
}
exit $LASTEXITCODE
