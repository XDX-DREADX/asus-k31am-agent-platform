# ==============================================================================
# build-web.ps1 -- Build & Verify Static Website Bundle (PrakosoDrive/frontend/dist/)
# ==============================================================================
$ErrorActionPreference = "Stop"
$FrontendDir = (Resolve-Path (Join-Path $PSScriptRoot "..\frontend")).Path

Write-Host "[build-web] Building PrakosoDrive static Web bundle in $FrontendDir..."
Push-Location $FrontendDir
try {
    if (-not (Test-Path "node_modules")) {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $indexHtml = Join-Path $FrontendDir "dist\index.html"
    if (-not (Test-Path -LiteralPath $indexHtml)) {
        throw "Build frontend selesai tetapi dist\index.html tidak ditemukan."
    }
    Write-Host "[build-web] Done! Website static bundle siap disajikan FastAPI (:8484) di $FrontendDir\dist"
} finally {
    Pop-Location
}
