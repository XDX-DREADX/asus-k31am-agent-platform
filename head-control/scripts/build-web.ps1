# ==============================================================================
# build-web.ps1 -- Build Static Web Frontend (`dist/`) dari Windows 11
# ==============================================================================
$ErrorActionPreference = "Stop"
$FrontendDir = Resolve-Path (Join-Path $PSScriptRoot "..\frontend")

Write-Host "[build-web] Building static Web bundle in $FrontendDir..."
Push-Location $FrontendDir
try {
    if (-not (Test-Path "node_modules")) {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "[build-web] Done! Static site generated at $FrontendDir\dist"
} finally {
    Pop-Location
}
