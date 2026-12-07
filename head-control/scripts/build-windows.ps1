# ==============================================================================
# build-windows.ps1 -- Compile Tauri v2 Windows 11 Desktop Installer (.exe / .msi)
# Prasyarat di Windows 11: Node.js 20+, Rust (cargo/rustc), & MSVC Build Tools.
# ==============================================================================
$ErrorActionPreference = "Stop"
$FrontendDir = Resolve-Path (Join-Path $PSScriptRoot "..\frontend")

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Write-Error "Rust toolchain (cargo) belum terpasang di Windows 11. Instal melalui https://rustup.rs terlebih dahulu."
    exit 1
}

Write-Host "[build-windows] Building Head Control Tauri v2 Windows Desktop (.exe / .msi)..."
Push-Location $FrontendDir
try {
    if (-not (Test-Path "node_modules")) {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npx tauri build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "[build-windows] Build selesai! Installer tersedia di src-tauri\target\release\bundle\"
} finally {
    Pop-Location
}
