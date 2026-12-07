#Requires -Version 5.1
<#
.SYNOPSIS
    Mapping drive Samba SMB3 LAN (`\\asus-ag.local\personal`) untuk Personal Vault di ASUS K31AM-J
    serta panduan singkat setup Tailscale, RustDesk, dan aplikasi Windows Head Control.

.DESCRIPTION
    - Memetakan share Samba LAN `\\asus-ag.local\personal` (khusus user terisolasi `ag-vault` pada
      ASUS K31AM-J) ke huruf drive Windows 11 (default `Z:`).
    - Mengecek keterjangkauan TCP port 445 secara cepat terlebih dahulu agar Windows Explorer tidak
      membeku saat laptop berada di luar jaringan rumah.
    - Bila dijalankan dengan `-ShowGuide` (atau saat di luar LAN rumah), menampilkan panduan ringkas
      setup Tailscale, RustDesk (sesi X11 `DISPLAY=:0`), dan instalasi Windows Head Control.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $false, Position = 0)]
    [ValidatePattern('^[A-Za-z]$')]
    [string]$DriveLetter = "Z",

    [Parameter(Mandatory = $false)]
    [string]$UncPath = "\\asus-ag.local\personal",

    [Parameter(Mandatory = $false)]
    [string]$FallbackLanIp = "",

    [Parameter(Mandatory = $false)]
    [string]$Username = "ag-vault",

    [Parameter(Mandatory = $false)]
    [pscredential]$Credential = $null,

    [Parameter(Mandatory = $false)]
    [switch]$NoPersist,

    [Parameter(Mandatory = $false)]
    [switch]$Unmount,

    [Parameter(Mandatory = $false)]
    [switch]$ShowGuide,

    [Parameter(Mandatory = $false)]
    [switch]$OpenExplorer,

    [Parameter(Mandatory = $false)]
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host "[mount-drives] $Message" -ForegroundColor Cyan
}

function Show-Win11QuickSetupGuide {
    $guide = @"

================================================================================
 PANDUAN SINGKAT SETUP WINDOWS 11 (MAIN DEVICE -- ASUS K31AM-J AGENT PLATFORM)
================================================================================

1. SETUP TAILSCALE (Jaringan Privat LAN & Luar Rumah)
   - Unduh & instal Tailscale untuk Windows 11: https://tailscale.com/download/windows
   - Login ke akun Tailnet yang sama dengan ASUS K31AM-J & Laptop Agent.
   - Cek IP Tailscale Hub dengan:
       tailscale status
   - Pastikan API Hub dapat dijangkau:
       Invoke-RestMethod http://<TAILSCALE_IP_K31AM>:8765/api/health
   - Saat di luar rumah, akses Personal Vault melalui FileBrowser via Tailscale:
       http://<TAILSCALE_IP_K31AM>:8484

2. SETUP RUSTDESK (Kendali Visual X11 DISPLAY=:0 & Login Sesi UX)
   - Instal RustDesk Client di Windows 11: https://rustdesk.com
   - Aktifkan "Direct IP Access" di RustDesk pada ASUS K31AM-J (port 21118 hanya
     terbuka untuk LAN & interface tailscale0 melalui UFW).
   - Hubungkan langsung dari Windows 11 ke `<TAILSCALE_IP_K31AM>` (tanpa relay publik).
   - Gunakan sesi XFCE4 X11 (`DISPLAY=:0`) untuk login awal Google Stitch / UX Pilot
     pada profil Chromium `/srv/ag/ssd-state/chromium-ux-profile` atau memantau GUI.

3. INSTALASI APLIKASI WINDOWS HEAD CONTROL (.exe / .msi)
   - Prasyarat build di Windows 11: Node.js 20+, Rust (`rustup`), MSVC Build Tools.
   - Jalankan skrip build dari root monorepo:
       .\head-control\scripts\build-windows.ps1
   - Jalankan installer hasil build di:
       head-control\frontend\src-tauri\target\release\bundle\nsis\*.exe  (atau msi\*.msi)
   - Saat pertama kali dibuka (layar Onboarding / Mode Setup):
     * Pilih peran "Main Device"
     * Masukkan URL Hub (`http://<TAILSCALE_IP_K31AM>:8765`)
     * Masukkan Pairing Token 15 menit (atau Bearer Token perangkat) untuk mengaktifkan
       Fleet Dashboard, Plan Approval Gate, Wi-Fi Switcher, dan Power Control.

4. SIMPAN KONFIGURASI CLI (`send_to_k31.ps1` & `pull_from_k31.ps1`)
   - Buat file `$HOME\.gemini\ag-win11-client.json`:
     {
       "hub_url": "http://<TAILSCALE_IP_K31AM>:8765",
       "bearer_token": "ag_dev_xxxxxxxxxxxxxxxxxxxxxxxx",
       "smb_inbox_unc": "\\\\asus-ag.local\\ag-inbox"
     }
================================================================================
"@
    Write-Host $guide -ForegroundColor Yellow
}

function Test-TcpPortFast {
    param([string]$HostName, [int]$Port, [int]$TimeoutMs = 1000)
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)) {
            return $false
        }
        $client.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-UncHostName {
    param([string]$PathValue)
    if (-not $PathValue.StartsWith("\\")) {
        throw "Format UNC tidak valid (wajib diawali '\\'): $PathValue"
    }
    $segments = $PathValue.TrimStart('\').Split('\')
    if ($segments.Length -lt 2 -or [string]::IsNullOrWhiteSpace($segments[0])) {
        throw "Format UNC harus memuat host dan nama share (contoh: \\asus-ag.local\personal): $PathValue"
    }
    return @{
        Host  = $segments[0]
        Share = $segments[1]
    }
}

# ------------------------------------------------------------------------------
# Main Flow
# ------------------------------------------------------------------------------
if ($ShowGuide.IsPresent) {
    Show-Win11QuickSetupGuide
    if (-not $PSBoundParameters.ContainsKey("DriveLetter") -and
        -not $PSBoundParameters.ContainsKey("UncPath") -and
        -not $Unmount.IsPresent -and
        -not $DryRun.IsPresent) {
        return
    }
}

$driveName = $DriveLetter.ToUpperInvariant()
$driveColon = "${driveName}:"

if ($Unmount.IsPresent) {
    Write-Step "Melepas mapping drive $driveColon ..."
    if ($DryRun.IsPresent) {
        Write-Step "[DRY-RUN] Akan melepas PSDrive '$driveName' / net use $driveColon /delete"
        return [pscustomobject]@{
            Action      = "Unmount"
            DriveLetter = $driveColon
            DryRun      = $true
        }
    }

    $existingPsDrive = Get-PSDrive -Name $driveName -ErrorAction SilentlyContinue
    if ($existingPsDrive) {
        Remove-PSDrive -Name $driveName -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath "$driveColon\") {
        & net.exe use $driveColon /delete /y | Out-Null
    }
    Write-Step "Drive $driveColon berhasil dilepas."
    return [pscustomobject]@{
        Action      = "Unmount"
        DriveLetter = $driveColon
        Unmounted   = $true
    }
}

$parsedUnc = Get-UncHostName -PathValue $UncPath
$targetUnc = $UncPath
$targetHost = [string]$parsedUnc.Host
$shareName = [string]$parsedUnc.Share

if ($DryRun.IsPresent) {
    Write-Step "[DRY-RUN] Akan memetakan '$targetUnc' ke drive '$driveColon' (user='$Username', persist=$(-not $NoPersist.IsPresent))."
    return [pscustomobject]@{
        Action      = "Mount"
        DriveLetter = $driveColon
        UncPath     = $targetUnc
        Username    = $Username
        Persistent  = (-not $NoPersist.IsPresent)
        DryRun      = $true
    }
}

Write-Step "Memeriksa keterjangkauan Samba SMB3 (TCP :445) pada '$targetHost'..."
$smbReachable = Test-TcpPortFast -HostName $targetHost -Port 445 -TimeoutMs 1200

if (-not $smbReachable -and $FallbackLanIp) {
    Write-Step "Host mDNS '$targetHost' tidak merespons port 445; mencoba Fallback LAN IP '$FallbackLanIp'..."
    if (Test-TcpPortFast -HostName $FallbackLanIp -Port 445 -TimeoutMs 1200) {
        $targetHost = $FallbackLanIp
        $targetUnc = "\\$FallbackLanIp\$shareName"
        $smbReachable = $true
    }
}

if (-not $smbReachable) {
    Write-Warning "Share Samba LAN '$targetUnc' (TCP :445) tidak terjangkau dari jaringan saat ini."
    Write-Host "Catatan Keamanan Arsitektur:" -ForegroundColor Yellow
    Write-Host "  - Sesuai kebijakan UFW pada ASUS K31AM-J, Samba SMB3 hanya dibuka di jaringan LAN rumah."
    Write-Host "  - Jika Anda sedang di luar rumah, buka Personal Vault secara aman melalui Tailscale FileBrowser:"
    Write-Host "    http://<TAILSCALE_IP_K31AM>:8484" -ForegroundColor Green
    Write-Host "  - Jalankan '.\win11-client\mount_drives.ps1 -ShowGuide' untuk panduan lengkap Tailscale & Head Control."
    throw "Gagal memetakan drive ${driveColon}: host Samba LAN '$targetHost' port 445 tidak dapat dijangkau."
}

$existingDrive = Get-PSDrive -Name $driveName -ErrorAction SilentlyContinue
if ($existingDrive) {
    $currentRoot = if ($existingDrive.DisplayRoot) { $existingDrive.DisplayRoot } else { $existingDrive.Root }
    if ($currentRoot -ieq $targetUnc) {
        Write-Step "Drive $driveColon sudah terpetakan ke '$targetUnc'."
        if ($OpenExplorer.IsPresent) {
            Start-Process explorer.exe -ArgumentList "$driveColon\"
        }
        return [pscustomobject]@{
            Action      = "AlreadyMounted"
            DriveLetter = $driveColon
            UncPath     = $targetUnc
            Persistent  = (-not $NoPersist.IsPresent)
        }
    }
    throw "Huruf drive $driveColon sedang dipakai oleh '$currentRoot'. Gunakan -DriveLetter lain atau jalankan dengan -Unmount terlebih dahulu."
}

$resolvedCred = $Credential
if (-not $resolvedCred -and [Environment]::UserInteractive) {
    Write-Step "Masukkan kredensial Samba Personal Vault (user: $Username)..."
    $resolvedCred = Get-Credential -UserName $Username -Message "Password Samba Personal Vault ($targetUnc)"
}

$psDriveParams = @{
    Name       = $driveName
    PSProvider = "FileSystem"
    Root       = $targetUnc
    Scope      = "Global"
}
if (-not $NoPersist.IsPresent) {
    $psDriveParams["Persist"] = $true
}
if ($resolvedCred) {
    $psDriveParams["Credential"] = $resolvedCred
}

Write-Step "Memetakan '$targetUnc' ke drive $driveColon ..."
$mounted = New-PSDrive @psDriveParams
Write-Step "Berhasil! Personal Vault kini terpasang di $driveColon -> $targetUnc"

if ($OpenExplorer.IsPresent) {
    Start-Process explorer.exe -ArgumentList "$driveColon\"
}

[pscustomobject]@{
    Action      = "Mounted"
    DriveLetter = $driveColon
    UncPath     = $mounted.DisplayRoot
    Username    = $Username
    Persistent  = (-not $NoPersist.IsPresent)
}
