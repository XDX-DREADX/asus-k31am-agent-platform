# ==============================================================================
# build-android.ps1 -- Compile Tauri v2 Android APK (.apk) -- Khusus MAIN_DEVICE
# Dijalankan di Windows 11 (membutuhkan Rust + Android SDK + NDK + JAVA_HOME).
# ==============================================================================
$ErrorActionPreference = "Stop"
$FrontendDir = Resolve-Path (Join-Path $PSScriptRoot "..\frontend")

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Write-Error "Rust toolchain (cargo) belum terpasang di Windows 11."
    exit 1
}
if (-not $env:ANDROID_HOME -and -not $env:ANDROID_SDK_ROOT) {
    Write-Error "ANDROID_HOME / ANDROID_SDK_ROOT belum diset di Windows 11."
    exit 1
}

Write-Host "[build-android] Building Head Control Tauri v2 Android APK (Main Device Controller)..."
Push-Location $FrontendDir
try {
    if (-not (Test-Path "node_modules")) {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    if (-not (Test-Path "src-tauri\gen\android")) {
        Write-Host "[build-android] Initializing Tauri Android project..."
        npx tauri android init
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npx tauri android build --apk
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "[build-android] APK selesai dibangun di src-tauri\gen\android\app\build\outputs\apk\"
} finally {
    Pop-Location
}
