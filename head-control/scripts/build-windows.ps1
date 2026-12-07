# ==============================================================================
# build-windows.ps1 -- Build Frontend + Tauri v2 Windows (.exe Installer & Program)
# Output disalin ke head-control/releases/windows/
# Prasyarat di Windows 11: Node.js 20+, Rust (cargo/rustc), & MSVC Build Tools.
# ==============================================================================
$ErrorActionPreference = "Stop"
$FrontendDir = (Resolve-Path (Join-Path $PSScriptRoot "..\frontend")).Path
$ReleaseOutDir = Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..")).Path "releases\windows"

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Write-Error "Rust toolchain (cargo) belum terpasang di Windows 11. Instal melalui https://rustup.rs terlebih dahulu."
    exit 1
}

Write-Host "[build-windows] Building Head Control (Website dist/ + Tauri v2 Windows .exe)..."
Push-Location $FrontendDir
try {
    if (-not (Test-Path "node_modules")) {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    npx tauri build --bundles nsis
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    New-Item -ItemType Directory -Path $ReleaseOutDir -Force | Out-Null

    $standaloneExe = Join-Path $FrontendDir "src-tauri\target\release\head-control.exe"
    if (Test-Path -LiteralPath $standaloneExe) {
        $dstExe = Join-Path $ReleaseOutDir "head-control.exe"
        Copy-Item -LiteralPath $standaloneExe -Destination $dstExe -Force
        $h1 = (Get-FileHash -LiteralPath $dstExe -Algorithm SHA256).Hash
        Write-Host "[build-windows] Program Executable : $dstExe (SHA256=$h1)"
    }

    $nsisDir = Join-Path $FrontendDir "src-tauri\target\release\bundle\nsis"
    if (Test-Path -LiteralPath $nsisDir) {
        foreach ($inst in Get-ChildItem -LiteralPath $nsisDir -Filter "*-setup.exe" -File) {
            $dstInst = Join-Path $ReleaseOutDir $inst.Name
            Copy-Item -LiteralPath $inst.FullName -Destination $dstInst -Force
            $h2 = (Get-FileHash -LiteralPath $dstInst -Algorithm SHA256).Hash
            Write-Host "[build-windows] NSIS .exe Installer: $dstInst (SHA256=$h2)"
        }
    }
} finally {
    Pop-Location
}
