# ==============================================================================
# build-android.ps1 -- Sync Frontend + Compile Tauri v2 Android APK (.apk)
# Output disalin ke head-control/releases/android/
# Dijalankan di Windows 11 (membutuhkan Rust + Android SDK + NDK + JAVA_HOME).
# ==============================================================================
$ErrorActionPreference = "Stop"
$FrontendDir = (Resolve-Path (Join-Path $PSScriptRoot "..\frontend")).Path
$ReleaseOutDir = Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..")).Path "releases\android"

if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    Write-Error "Rust toolchain (cargo) belum terpasang di Windows 11."
    exit 1
}
if (-not $env:ANDROID_HOME -and -not $env:ANDROID_SDK_ROOT) {
    Write-Error "ANDROID_HOME / ANDROID_SDK_ROOT belum diset di Windows 11."
    exit 1
}

Write-Host "[build-android] Syncing frontend dist/ & building Tauri v2 Android APK..."
Push-Location $FrontendDir
try {
    if (-not (Test-Path "node_modules")) {
        npm install --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    if (-not (Test-Path "src-tauri\gen\android")) {
        Write-Host "[build-android] Initializing Tauri Android project..."
        npx tauri android init
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    npx tauri android build --apk
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    New-Item -ItemType Directory -Path $ReleaseOutDir -Force | Out-Null
    $apkRoot = Join-Path $FrontendDir "src-tauri\gen\android\app\build\outputs\apk"
    if (Test-Path -LiteralPath $apkRoot) {
        foreach ($apk in Get-ChildItem -LiteralPath $apkRoot -Filter "*.apk" -Recurse -File) {
            $dstApk = Join-Path $ReleaseOutDir $apk.Name
            Copy-Item -LiteralPath $apk.FullName -Destination $dstApk -Force
            $h = (Get-FileHash -LiteralPath $dstApk -Algorithm SHA256).Hash
            Write-Host "[build-android] APK Output: $dstApk (SHA256=$h)"
        }
    }
} finally {
    Pop-Location
}
