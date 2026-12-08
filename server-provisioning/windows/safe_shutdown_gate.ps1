#Requires -Version 5.1
<#
.SYNOPSIS
    Safe-Idle Shutdown Gate & Penjaga Baterai Darurat Laptop untuk Windows Agent.
    Padanan Windows untuk server-provisioning/safe_shutdown_gate.sh.

.DESCRIPTION
    1. Penjaga Baterai Darurat (khusus AG_IS_LAPTOP=true):
       Memeriksa Win32_Battery; jika tidak tersambung charger dan kapasitas < 20%,
       mengemas workspace aktif dengan ag-pack, kirim notifikasi aman ntfy.sh, lalu
       menjalankan Stop-Computer -Force.
    2. Safe-Idle Shutdown Gate (19:00 s/d 05:30):
       Mengevaluasi 5 gerbang bersih selama 2 siklus berturut-turut:
       - Gerbang 1: Hub API / SQLite tidak ada job aktif
       - Gerbang 2: Tidak ada mutasi file di workspaces\ dalam 10 menit terakhir
       - Gerbang 3: Get-SmbOpenFile kosong, tidak ada koneksi aktif di port 8484 (PrakosoDrive), dan tidak ada file *.agpart
       - Gerbang 4: Tidak ada proses zip/7z/robocopy/ag-pack/ag-unpack/ag-worker
       - Gerbang 5: power_hold.lock / hold_awake_until tidak aktif
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [string]$EnvFile = "C:\ag-platform\ag.env",

    [Parameter(Mandatory = $false)]
    [switch]$ForceWindow,

    [Parameter(Mandatory = $false)]
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Gate {
    param([string]$Message)
    Write-Host "[win-shutdown-gate] $Message" -ForegroundColor Cyan
}

function Read-AgEnv {
    param([string]$Path)
    $map = @{}
    if (Test-Path -LiteralPath $Path) {
        foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
            $t = $line.Trim()
            if (-not $t -or $t.StartsWith("#") -or ($t -notmatch "=")) { continue }
            $kv = $t -split "=", 2
            $map[$kv[0].Trim()] = $kv[1].Trim().Trim('"').Trim("'")
        }
    }
    return $map
}

$cfg = Read-AgEnv -Path $EnvFile
$baseRoot = if ($cfg["AG_SSD_STATE_ROOT"]) { Split-Path -Parent $cfg["AG_SSD_STATE_ROOT"] } else { "C:\ag-platform" }
$wsActive = if ($cfg["AG_WORKSPACES_ACTIVE"]) { $cfg["AG_WORKSPACES_ACTIVE"] } else { Join-Path $baseRoot "workspaces\active" }
$wsOutbox = if ($cfg["AG_WORKSPACES_OUTBOX"]) { $cfg["AG_WORKSPACES_OUTBOX"] } else { Join-Path $baseRoot "workspaces\outbox" }
$ssdRoot = if ($cfg["AG_SSD_STATE_ROOT"]) { $cfg["AG_SSD_STATE_ROOT"] } else { Join-Path $baseRoot "ssd-state" }
$vaultDir = if ($cfg["AG_PERSONAL_VAULT_PATH"]) { $cfg["AG_PERSONAL_VAULT_PATH"] } else { Join-Path $baseRoot "personal" }
$prakosoDrivePort = if ($cfg["AG_PRAKOSODRIVE_PORT"]) { [int]$cfg["AG_PRAKOSODRIVE_PORT"] } else { 8484 }
$prakosoDriveStateDir = if ($cfg["AG_PRAKOSODRIVE_DB_PATH"]) { Split-Path -Parent $cfg["AG_PRAKOSODRIVE_DB_PATH"] } else { Join-Path $baseRoot "prakosodrive-state" }
$runtimeDir = Join-Path $ssdRoot "runtime"
if (-not (Test-Path -LiteralPath $runtimeDir)) {
    New-Item -ItemType Directory -Path $runtimeDir -Force | Out-Null
}

$isLaptop = ($cfg["AG_IS_LAPTOP"] -eq "true")
$streakFile = Join-Path $runtimeDir "idle_clean_streak.state"
$holdLockFile = Join-Path $runtimeDir "power_hold.lock"
$ntfyEnabled = ($cfg["AG_NTFY_ENABLED"] -eq "true")
$ntfyServer = if ($cfg["AG_NTFY_SERVER"]) { $cfg["AG_NTFY_SERVER"].TrimEnd('/') } else { "https://ntfy.sh" }
$ntfyTopic = if ($cfg["AG_NTFY_TOPIC"]) { $cfg["AG_NTFY_TOPIC"] } else { "" }

function Send-SafeNtfy {
    param([string]$Title, [string]$Body, [int]$Priority = 3)
    if (-not $ntfyEnabled -or -not $ntfyTopic) { return }
    if ($ntfyTopic -notmatch '^[A-Za-z0-9_-]{24,64}$') { return }
    if ($Body -match 'C:\\' -or $Body -match '/srv/' -or $Body -match '```') { return }
    if ($DryRun) {
        Write-Gate "[DRY-RUN] ntfy -> $Title : $Body"
        return
    }
    try {
        $headers = @{ Title = $Title; Priority = "$Priority" }
        Invoke-RestMethod -Uri "$ntfyServer/$ntfyTopic" -Method Post -Headers $headers -Body $Body -TimeoutSec 8 | Out-Null
    } catch {
        # Best effort
    }
}

# 1. Penjaga Baterai Darurat Laptop (< 20% & tidak tercolok AC)
if ($isLaptop) {
    $batteries = @(Get-CimInstance -ClassName Win32_Battery -ErrorAction SilentlyContinue)
    if ($batteries.Count -gt 0) {
        $bat = $batteries[0]
        $pct = [int]$bat.EstimatedChargeRemaining
        $onBattery = ([int]$bat.BatteryStatus -eq 1)
        if ($onBattery -and $pct -lt 20) {
            Write-Warning "[win-shutdown-gate] Baterai kritis ($pct%) tanpa charger! Memulai auto-pack darurat..."
            $agPack = Get-Command ag-pack -ErrorAction SilentlyContinue
            if ($agPack -and (Test-Path -LiteralPath $wsActive) -and -not $DryRun) {
                foreach ($proj in Get-ChildItem -LiteralPath $wsActive -Directory) {
                    $outZip = Join-Path $wsOutbox "$($proj.Name)-emergency.agpack.zip"
                    & $agPack.Source $proj.FullName --output $outZip | Out-Null
                }
            }
            Send-SafeNtfy -Title "[AG-Node] Low Battery Shutdown" -Body "Windows laptop node battery critical ($pct%). Emergency pack complete." -Priority 5
            if ($DryRun) {
                Write-Gate "[DRY-RUN] Stop-Computer -Force (low battery)"
            } else {
                Stop-Computer -Force
            }
            return
        }
    }
}

# 2. Cek Jendela Waktu Idle (19:00 s/d 05:30)
$now = Get-Date
$inWindow = $ForceWindow.IsPresent -or ($now.Hour -ge 19) -or ($now.Hour -lt 5) -or ($now.Hour -eq 5 -and $now.Minute -le 30)
if (-not $inWindow) {
    Set-Content -LiteralPath $streakFile -Value "0" -Encoding UTF8
    Write-Gate "Di luar jendela idle 19:00-05:30. Gerbang dilewati."
    return [pscustomobject]@{ InWindow = $false; Clean = $false; Streak = 0; DryRun = [bool]$DryRun.IsPresent }
}

# Evaluasi 5 Gerbang Bersih
$gate1HubIdle = $true
if ($cfg["AG_HUB_BASE_URL"] -and $cfg["AG_DEVICE_BEARER_TOKEN"]) {
    try {
        $hdr = @{ Authorization = "Bearer $($cfg['AG_DEVICE_BEARER_TOKEN'])" }
        $jobsResp = Invoke-RestMethod -Uri "$($cfg['AG_HUB_BASE_URL'])/api/jobs" -Headers $hdr -TimeoutSec 5
        $activeJobs = @($jobsResp.jobs | Where-Object { $_.state -notin @("DONE", "FAILED_INTEGRITY_HALT", "READY_FOR_PULL", "CANCELLED") })
        if ($activeJobs.Count -gt 0) { $gate1HubIdle = $false }
    } catch {
        $gate1HubIdle = $true
    }
}

$gate2NoRecentIo = $true
if (Test-Path -LiteralPath $wsActive) {
    $cutoff = (Get-Date).AddMinutes(-10)
    $recentFiles = @(Get-ChildItem -LiteralPath $wsActive -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt $cutoff } | Select-Object -First 1)
    if ($recentFiles.Count -gt 0) { $gate2NoRecentIo = $false }
}

$gate3NoVaultTransfer = $true
if (Get-Command Get-SmbOpenFile -ErrorAction SilentlyContinue) {
    try {
        $openSmb = @(Get-SmbOpenFile -ErrorAction SilentlyContinue)
        if ($openSmb.Count -gt 0) { $gate3NoVaultTransfer = $false }
    } catch {
        # Best effort
    }
}
if ($gate3NoVaultTransfer -and (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue)) {
    try {
        $driveIn = @(Get-NetTCPConnection -LocalPort $prakosoDrivePort -State Established -ErrorAction SilentlyContinue)
        $driveOut = @(Get-NetTCPConnection -RemotePort $prakosoDrivePort -State Established -ErrorAction SilentlyContinue)
        if (($driveIn.Count + $driveOut.Count) -gt 0) { $gate3NoVaultTransfer = $false }
    } catch {
        # Best effort
    }
}
if ($gate3NoVaultTransfer) {
    foreach ($vPath in @($vaultDir, $prakosoDriveStateDir)) {
        if ($vPath -and (Test-Path -LiteralPath $vPath)) {
            $agPartFiles = @(Get-ChildItem -LiteralPath $vPath -Filter "*.agpart" -Recurse -File -Force -ErrorAction SilentlyContinue | Select-Object -First 1)
            if ($agPartFiles.Count -gt 0) {
                $gate3NoVaultTransfer = $false
                break
            }
        }
    }
}
if ($gate3NoVaultTransfer) {
    try {
        $actResp = Invoke-RestMethod -Uri "http://127.0.0.1:$prakosoDrivePort/api/activity" -Method Get -TimeoutSec 2 -ErrorAction SilentlyContinue
        if ($actResp -and ($actResp.busy -eq $true -or $actResp.safe_to_shutdown -eq $false)) {
            $gate3NoVaultTransfer = $false
        }
    } catch {
        # Best effort when PrakosoDrive service is offline
    }
}
$gate3NoSmbOpen = $gate3NoVaultTransfer

$gate4NoPackProc = $true
$busyProcs = @(Get-Process -Name "zip","7z","robocopy","ag-pack","ag-unpack","ag-worker" -ErrorAction SilentlyContinue)
if ($busyProcs.Count -gt 0) { $gate4NoPackProc = $false }

$gate5NoPowerHold = -not (Test-Path -LiteralPath $holdLockFile)

$allClean = $gate1HubIdle -and $gate2NoRecentIo -and $gate3NoSmbOpen -and $gate4NoPackProc -and $gate5NoPowerHold
$prevStreak = 0
if (Test-Path -LiteralPath $streakFile) {
    [void][int]::TryParse((Get-Content -LiteralPath $streakFile -Raw -Encoding UTF8).Trim(), [ref]$prevStreak)
}
$newStreak = if ($allClean) { $prevStreak + 1 } else { 0 }
Set-Content -LiteralPath $streakFile -Value "$newStreak" -Encoding UTF8

Write-Gate "Gates: hub=$gate1HubIdle io=$gate2NoRecentIo smb=$gate3NoSmbOpen proc=$gate4NoPackProc hold=$gate5NoPowerHold | streak=$newStreak/2"

if ($allClean -and $newStreak -ge 2) {
    Send-SafeNtfy -Title "[AG-Node] Safe Idle Shutdown" -Body "Windows node idle for 2 consecutive cycles. Shutting down safely." -Priority 3
    if ($DryRun) {
        Write-Gate "[DRY-RUN] Menjalankan Stop-Computer -Force"
    } else {
        Stop-Computer -Force
    }
}

[pscustomobject]@{
    InWindow = $true
    AllClean = $allClean
    Streak   = $newStreak
    Gates    = @{
        HubIdle         = $gate1HubIdle
        NoRecentIo      = $gate2NoRecentIo
        NoSmbOpen       = $gate3NoSmbOpen
        NoVaultTransfer = $gate3NoVaultTransfer
        NoPackProc      = $gate4NoPackProc
        NoHold          = $gate5NoPowerHold
    }
    DryRun   = [bool]$DryRun.IsPresent
}
