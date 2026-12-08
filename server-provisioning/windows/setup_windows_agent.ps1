#Requires -Version 5.1
<#
.SYNOPSIS
    Provisioning idempotent Agent Device untuk Windows 10/11 & Windows Server
    (asus-k31am-agent-platform).

.DESCRIPTION
    1. Menyiapkan hirarki folder C:\ag-platform\workspaces\{inbox,active,outbox,pkg-cache}
       dan C:\ag-platform\ssd-state\{chromium-ux-profile,runtime}.
    2. Mendaftarkan Windows Task Scheduler (LogonType Interactive) agar Antigravity GUI
       dan Playwright Chromium tampil normal pada sesi desktop interaktif:
       - AG-Node-Daemon (AtLogOn)
       - AG-UX-Healthcheck (AtLogOn & harian 07:05)
       - AG-Safe-Shutdown-Gate (harian mulai 19:00 tiap 2 menit)
       - AG-Head-Control-Hub (jika role 'hub' aktif)
    3. Jika -DeviceType laptop: mengatur powercfg lid-close pada AC agar tidak sleep.
    4. Jika role 'vault' aktif: menerapkan isolasi NTFS ACL (icacls), membuat SMB share,
       dan mengatur Windows Defender Firewall terbatas ke LAN privat & Tailscale (100.64.0.0/10).
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $false)]
    [ValidateSet("pc", "laptop")]
    [string]$DeviceType = "laptop",

    [Parameter(Mandatory = $false)]
    [string[]]$Roles = @("agent"),

    [Parameter(Mandatory = $false)]
    [string]$HubUrl = "",

    [Parameter(Mandatory = $false)]
    [string]$PairToken = "",

    [Parameter(Mandatory = $false)]
    [string]$DriveHubUrl = "",

    [Parameter(Mandatory = $false)]
    [string]$BaseRoot = "C:\ag-platform",

    [Parameter(Mandatory = $false)]
    [string]$AgentUser = $env:USERNAME,

    [Parameter(Mandatory = $false)]
    [string]$VaultUser = "ag-vault",

    [Parameter(Mandatory = $false)]
    [ValidateSet("novnc", "rdp", "rustdesk")]
    [string]$RemoteProtocol = "novnc",

    [Parameter(Mandatory = $false)]
    [int]$NoVncPort = 6080,

    [Parameter(Mandatory = $false)]
    [int]$TightVncPort = 5900,

    [Parameter(Mandatory = $false)]
    [string]$RustDeskId = "",

    [Parameter(Mandatory = $false)]
    [switch]$SkipRemoteDesktop,

    [Parameter(Mandatory = $false)]
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host "[setup-windows-agent] $Message" -ForegroundColor Cyan
}

# Normalisasi parameter -Roles (mendukung CSV maupun array PowerShell)
$normalizedRoles = New-Object System.Collections.Generic.List[string]
foreach ($item in $Roles) {
    foreach ($part in ($item -split ",")) {
        $clean = $part.Trim().ToLowerInvariant()
        if (-not $clean) { continue }
        if ($clean -notin @("agent", "hub", "vault")) {
            throw "Role tidak dikenal: '$clean'. Hanya mendukung: agent, hub, vault."
        }
        if (-not $normalizedRoles.Contains($clean)) {
            $normalizedRoles.Add($clean)
        }
    }
}
if ($normalizedRoles.Count -eq 0) {
    $normalizedRoles.Add("agent")
}

$hasAgent = $normalizedRoles.Contains("agent")
$hasHub = $normalizedRoles.Contains("hub")
$hasVault = $normalizedRoles.Contains("vault")
$rolesCsv = ($normalizedRoles.ToArray()) -join ","
$deviceRole = if ($hasHub) { "HUB_AGENT" } else { "LAPTOP_AGENT" }
$isLaptop = ($DeviceType -eq "laptop")

$scriptDir = $PSScriptRoot
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
$agEnvPath = Join-Path $BaseRoot "ag.env"
$binDir = Join-Path $BaseRoot "bin"
$wsRoot = Join-Path $BaseRoot "workspaces"
$ssdRoot = Join-Path $BaseRoot "ssd-state"
$vaultDir = Join-Path $BaseRoot "personal"
$prakosoDriveStateDir = Join-Path $BaseRoot "prakosodrive-state"

$dirsToCreate = @(
    $BaseRoot,
    $binDir,
    (Join-Path $wsRoot "inbox"),
    (Join-Path $wsRoot "active"),
    (Join-Path $wsRoot "outbox"),
    (Join-Path $wsRoot "pkg-cache\npm"),
    (Join-Path $wsRoot "pkg-cache\pnpm-store"),
    (Join-Path $wsRoot "pkg-cache\pip"),
    (Join-Path $wsRoot "pkg-cache\uv"),
    (Join-Path $wsRoot "pkg-cache\pub-cache"),
    (Join-Path $wsRoot "pkg-cache\flutter-cache"),
    (Join-Path $ssdRoot "chromium-ux-profile"),
    (Join-Path $ssdRoot "runtime")
)

if (-not $DryRun) {
    Write-Step "Menyiapkan struktur direktori $BaseRoot ..."
    foreach ($d in $dirsToCreate) {
        if (-not (Test-Path -LiteralPath $d)) {
            New-Item -ItemType Directory -Path $d -Force | Out-Null
        }
    }
    Copy-Item -LiteralPath (Join-Path $scriptDir "safe_shutdown_gate.ps1") -Destination (Join-Path $binDir "safe_shutdown_gate.ps1") -Force
}

function Set-EnvKvIdempotent {
    param([string]$FilePath, [string]$Key, [string]$Value)
    $lines = @()
    if (Test-Path -LiteralPath $FilePath) {
        $lines = @(Get-Content -LiteralPath $FilePath -Encoding UTF8)
    }
    $found = $false
    $updated = @()
    foreach ($ln in $lines) {
        if ($ln -match "^$([regex]::Escape($Key))=") {
            $updated += "$Key=$Value"
            $found = $true
        } else {
            $updated += $ln
        }
    }
    if (-not $found) {
        $updated += "$Key=$Value"
    }
    Set-Content -LiteralPath $FilePath -Value ($updated -join "`n") -Encoding UTF8
}

function Resolve-PythonExecutable {
    $venvPy = Join-Path $repoRoot "scaffolder-cli\.venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPy) { return $venvPy }
    $cmdPy = Get-Command python -ErrorAction SilentlyContinue
    if ($cmdPy) { return $cmdPy.Source }
    return "python.exe"
}

$pythonExe = Resolve-PythonExecutable
$tsIp = ""
$tsCmd = Get-Command tailscale -ErrorAction SilentlyContinue
if ($tsCmd) {
    try {
        $tsIp = (& $tsCmd.Source ip -4 2>$null | Select-Object -First 1)
        if ($tsIp) { $tsIp = $tsIp.Trim() }
    } catch {
        $tsIp = ""
    }
}

$hostSlug = $env:COMPUTERNAME.ToLowerInvariant()
$resolvedHubUrl = if ($HubUrl) { $HubUrl.TrimEnd('/') } elseif ($hasHub) { "http://127.0.0.1:8765" } else { "http://100.64.0.1:8765" }
$resolvedDriveHubUrl = if ($DriveHubUrl) {
    $DriveHubUrl.TrimEnd('/')
} elseif ($hasHub) {
    "http://127.0.0.1:8484"
} elseif ($resolvedHubUrl -match ':\d+$') {
    ($resolvedHubUrl -replace ':\d+$', ':8484')
} else {
    "$resolvedHubUrl:8484"
}

if (-not $DryRun) {
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_DEVICE_OS" -Value "windows"
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_DEVICE_TYPE" -Value $DeviceType
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_ENABLED_ROLES" -Value $rolesCsv
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_DEVICE_ROLE" -Value $deviceRole
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_DEVICE_ID" -Value "$($DeviceType)-win-$hostSlug"
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_DEVICE_NAME" -Value "$($env:COMPUTERNAME)"
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_IS_LAPTOP" -Value ($isLaptop.ToString().ToLowerInvariant())
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_ENABLE_PERSONAL_VAULT" -Value ($hasVault.ToString().ToLowerInvariant())
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_HUB_BASE_URL" -Value $resolvedHubUrl
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_HUB_PORT" -Value "8765"
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_WORKSPACES_INBOX" -Value (Join-Path $wsRoot "inbox")
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_WORKSPACES_ACTIVE" -Value (Join-Path $wsRoot "active")
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_WORKSPACES_OUTBOX" -Value (Join-Path $wsRoot "outbox")
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_WORKSPACES_PKG_CACHE" -Value (Join-Path $wsRoot "pkg-cache")
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_SSD_STATE_ROOT" -Value $ssdRoot
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_CHROMIUM_UX_PROFILE_PATH" -Value (Join-Path $ssdRoot "chromium-ux-profile")
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_SQLITE_DB_PATH" -Value (Join-Path $ssdRoot "hub.db")
    if ($hasVault) {
        $vaultTier = if ($hasHub) { "primary_hot" } else { "secondary_warm" }
        $driveBaseUrl = if ($tsIp) { "http://${tsIp}:8484" } else { "http://127.0.0.1:8484" }
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_PERSONAL_VAULT_PATH" -Value $vaultDir
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_PRAKOSODRIVE_PORT" -Value "8484"
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_PRAKOSODRIVE_DB_PATH" -Value (Join-Path $prakosoDriveStateDir "drive.db")
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_PRAKOSODRIVE_HUB_URL" -Value $resolvedDriveHubUrl
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_PRAKOSODRIVE_NODE_TIER" -Value $vaultTier
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_PRAKOSODRIVE_BASE_URL" -Value $driveBaseUrl
    }
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_REMOTE_PROTOCOL" -Value $RemoteProtocol
    Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_REMOTE_PORT" -Value "$NoVncPort"
    if ($RustDeskId) {
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_RUSTDESK_ID" -Value $RustDeskId
    }
    if ($tsIp) {
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_TAILSCALE_IP" -Value $tsIp
        Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_REMOTE_DESKTOP_URL" -Value "ws://${tsIp}:${NoVncPort}/websockify"
    }

    if (-not $SkipRemoteDesktop) {
        $wsRunnerPath = Join-Path $binDir "run_windows_websockify.ps1"
        $bindHost = if ($tsIp) { $tsIp } else { "0.0.0.0" }
        $wsScriptContent = @"
#Requires -Version 5.1
`$ErrorActionPreference = 'Stop'
if (Get-Service -Name 'tvnserver' -ErrorAction SilentlyContinue) {
    Start-Service -Name 'tvnserver' -ErrorAction SilentlyContinue
}
& "$pythonExe" -m websockify ${bindHost}:${NoVncPort} 127.0.0.1:${TightVncPort}
"@
        Set-Content -LiteralPath $wsRunnerPath -Value $wsScriptContent -Encoding ASCII
    }
}

# ------------------------------------------------------------------------------
# 1. Powercfg Lid-Close Ignore untuk Laptop
# ------------------------------------------------------------------------------
if ($isLaptop) {
    if ($DryRun) {
        Write-Step "[DRY-RUN] Akan menjalankan powercfg lid-close ignore (AC) untuk Laptop."
    } else {
        Write-Step "Mengatur powercfg agar tutup layar (lid-close) pada daya AC tidak sleep..."
        & powercfg.exe /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0 | Out-Null
        & powercfg.exe /setactive SCHEME_CURRENT | Out-Null
    }
}

# ------------------------------------------------------------------------------
# 2. Personal Vault (NTFS ACL Isolation + SMB Share + Defender Firewall)
# ------------------------------------------------------------------------------
$allowedCidrs = @("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12", "100.64.0.0/10")
if ($hasVault) {
    if ($DryRun) {
        Write-Step "[DRY-RUN] Akan menyiapkan Personal Vault ($vaultDir), NTFS ACL icacls, SMB share, & Defender Firewall."
    } else {
        Write-Step "Menyiapkan Personal Vault di $vaultDir dengan isolasi NTFS ACL..."
        foreach ($vSub in @($vaultDir, (Join-Path $vaultDir "users"), (Join-Path $vaultDir "shared"), (Join-Path $vaultDir ".trash"), (Join-Path $vaultDir ".thumbnails"), $prakosoDriveStateDir)) {
            if (-not (Test-Path -LiteralPath $vSub)) {
                New-Item -ItemType Directory -Path $vSub -Force | Out-Null
            }
        }
        $vaultAcc = Get-LocalUser -Name $VaultUser -ErrorAction SilentlyContinue
        foreach ($aclTarget in @($vaultDir, $prakosoDriveStateDir)) {
            & icacls.exe $aclTarget /inheritance:r | Out-Null
            & icacls.exe $aclTarget /grant "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F" | Out-Null
            if ($vaultAcc) {
                & icacls.exe $aclTarget /grant "${VaultUser}:(OI)(CI)M" | Out-Null
            }
            if ($AgentUser -and ($AgentUser -ine $VaultUser) -and ($AgentUser -ine "SYSTEM")) {
                & icacls.exe $aclTarget /deny "${AgentUser}:(OI)(CI)(W,AD,WD)" | Out-Null
            }
        }

        if (Get-Command New-SmbShare -ErrorAction SilentlyContinue) {
            $existingShare = Get-SmbShare -Name "personal" -ErrorAction SilentlyContinue
            if (-not $existingShare) {
                $smbArgs = @{
                    Name        = "personal"
                    Path        = $vaultDir
                    EncryptData = $true
                    Description = "AG Personal Vault (Isolated)"
                }
                if ($vaultAcc) { $smbArgs["FullAccess"] = $VaultUser } else { $smbArgs["FullAccess"] = "Administrators" }
                New-SmbShare @smbArgs | Out-Null
            }
        }
    }
}

# Firewall Rules (terbatas ke LAN privat & Tailscale 100.64.0.0/10)
if (-not $DryRun -and (Get-Command New-NetFirewallRule -ErrorAction SilentlyContinue)) {
    Write-Step "Mengatur Windows Defender Firewall untuk subnet LAN & Tailscale (100.64.0.0/10)..."
    $fwSpecs = @(
        @{ Name = "AG-Agent-Daemon-8766"; Port = 8766; Enabled = $hasAgent },
        @{ Name = "AG-Head-Control-Hub-8765"; Port = 8765; Enabled = $hasHub },
        @{ Name = "AG-Personal-Vault-SMB-445"; Port = 445; Enabled = $hasVault },
        @{ Name = "AG-PrakosoDrive-Vault-8484"; Port = 8484; Enabled = $hasVault },
        @{ Name = "AG-Remote-noVNC-6080"; Port = $NoVncPort; Enabled = (-not $SkipRemoteDesktop) },
        @{ Name = "AG-Remote-RDP-3389"; Port = 3389; Enabled = (-not $SkipRemoteDesktop) },
        @{ Name = "AG-Remote-RustDesk-21118"; Port = 21118; Enabled = (-not $SkipRemoteDesktop) }
    )
    foreach ($fw in $fwSpecs) {
        if (-not $fw.Enabled) { continue }
        $existingRule = Get-NetFirewallRule -DisplayName $fw.Name -ErrorAction SilentlyContinue
        if ($existingRule) {
            Set-NetFirewallRule -DisplayName $fw.Name -RemoteAddress $allowedCidrs -Enabled True | Out-Null
        } else {
            New-NetFirewallRule -DisplayName $fw.Name -Direction Inbound -Action Allow -Protocol TCP -LocalPort $fw.Port -RemoteAddress $allowedCidrs | Out-Null
        }
    }
}

# ------------------------------------------------------------------------------
# 3. Windows Task Scheduler (Sesi Desktop Interaktif AtLogOn)
# ------------------------------------------------------------------------------
$tasksPlanned = @()
if ($hasAgent) {
    $tasksPlanned += "AG-Node-Daemon"
    $tasksPlanned += "AG-UX-Healthcheck"
    $tasksPlanned += "AG-Safe-Shutdown-Gate"
}
if (-not $SkipRemoteDesktop) {
    $tasksPlanned += "AG-Remote-Desktop"
}
if ($hasHub) {
    $tasksPlanned += "AG-Head-Control-Hub"
}

if ($DryRun) {
    Write-Step "[DRY-RUN] Akan mendaftarkan Windows Task Scheduler (Interactive): $($tasksPlanned -join ', ')"
} else {
    Write-Step "Mendaftarkan Windows Task Scheduler pada sesi desktop interaktif..."
    $principal = New-ScheduledTaskPrincipal -UserId $AgentUser -LogonType Interactive -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

    if ($hasAgent) {
        $actDaemon = New-ScheduledTaskAction -Execute $pythonExe -Argument "-m ag_orchestrator.node_agent --env-file `"$agEnvPath`"" -WorkingDirectory $repoRoot
        $trgLogon = New-ScheduledTaskTrigger -AtLogOn -User $AgentUser
        Register-ScheduledTask -TaskName "AG-Node-Daemon" -Action $actDaemon -Trigger $trgLogon -Principal $principal -Settings $settings -Force | Out-Null

        $actUx = New-ScheduledTaskAction -Execute $pythonExe -Argument "-m ag_orchestrator.ux_healthcheck --env-file `"$agEnvPath`"" -WorkingDirectory $repoRoot
        $trgUxDaily = New-ScheduledTaskTrigger -Daily -At "07:05"
        Register-ScheduledTask -TaskName "AG-UX-Healthcheck" -Action $actUx -Trigger @($trgLogon, $trgUxDaily) -Principal $principal -Settings $settings -Force | Out-Null

        $gateScript = Join-Path $binDir "safe_shutdown_gate.ps1"
        $actGate = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$gateScript`" -EnvFile `"$agEnvPath`""
        $trgGate = New-ScheduledTaskTrigger -Daily -At "19:00"
        $trgGate.Repetition = (New-ScheduledTaskTrigger -Once -At "19:00" -RepetitionInterval (New-TimeSpan -Minutes 2) -RepetitionDuration (New-TimeSpan -Hours 11)).Repetition
        Register-ScheduledTask -TaskName "AG-Safe-Shutdown-Gate" -Action $actGate -Trigger $trgGate -Principal $principal -Settings $settings -Force | Out-Null
    }

    if (-not $SkipRemoteDesktop) {
        $wsRunnerPath = Join-Path $binDir "run_windows_websockify.ps1"
        $actRd = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$wsRunnerPath`""
        $trgRd = New-ScheduledTaskTrigger -AtLogOn -User $AgentUser
        Register-ScheduledTask -TaskName "AG-Remote-Desktop" -Action $actRd -Trigger $trgRd -Principal $principal -Settings $settings -Force | Out-Null
    }

    if ($hasHub) {
        $actHub = New-ScheduledTaskAction -Execute $pythonExe -Argument "-m head_control_backend.app" -WorkingDirectory $repoRoot
        $trgHub = New-ScheduledTaskTrigger -AtLogOn -User $AgentUser
        Register-ScheduledTask -TaskName "AG-Head-Control-Hub" -Action $actHub -Trigger $trgHub -Principal $principal -Settings $settings -Force | Out-Null
    }
}

# ------------------------------------------------------------------------------
# 4. Pairing Token Otomatis (-PairToken)
# ------------------------------------------------------------------------------
$pairedDeviceId = ""
if ($PairToken -and -not $DryRun) {
    Write-Step "Menukarkan PairToken ke $resolvedHubUrl/api/devices/pair ..."
    try {
        $pairBody = @{
            pairing_token = $PairToken.Trim()
            name          = $env:COMPUTERNAME
            os_type       = "windows"
            tailscale_ip  = $tsIp
            is_laptop     = $isLaptop
        } | ConvertTo-Json -Compress
        $pairResp = Invoke-RestMethod -Uri "$resolvedHubUrl/api/devices/pair" -Method Post -ContentType "application/json" -Body $pairBody -TimeoutSec 15
        if ($pairResp.device_id -and $pairResp.access_token) {
            $pairedDeviceId = [string]$pairResp.device_id
            Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_DEVICE_ID" -Value $pairedDeviceId
            Set-EnvKvIdempotent -FilePath $agEnvPath -Key "AG_DEVICE_BEARER_TOKEN" -Value ([string]$pairResp.access_token)
            Write-Step "Pairing berhasil! device_id=$pairedDeviceId"
        }
    } catch {
        Write-Warning "Hub belum dapat dihubungi; menyimpan PairToken sementara ke $BaseRoot\pending_pair_token"
        Set-Content -LiteralPath (Join-Path $BaseRoot "pending_pair_token") -Value $PairToken.Trim() -Encoding UTF8
    }
}

# ------------------------------------------------------------------------------
# 5. Registrasi Multi-Node Vault ke Hub PrakosoDrive (jika role vault tanpa hub)
# ------------------------------------------------------------------------------
if ($hasVault) {
    $regScriptPath = Join-Path $binDir "register_vault_node.ps1"
    if (-not $DryRun) {
        $regScriptContent = @"
#Requires -Version 5.1
`$ErrorActionPreference = 'Stop'
`$driveRoot = (Get-Item -LiteralPath '$vaultDir').PSDrive.Root
`$driveInfo = New-Object System.IO.DriveInfo(`$driveRoot)
`$body = @{
    node_id        = '$($DeviceType)-win-$hostSlug'
    node_name      = '$($env:COMPUTERNAME)'
    os_type        = 'windows'
    is_laptop      = $(if ($isLaptop) { '$true' } else { '$false' })
    drive_base_url = '$(if ($tsIp) { "http://${tsIp}:8484" } else { "http://127.0.0.1:8484" })'
    storage_root   = '$vaultDir'
    storage_tier   = '$(if ($hasHub) { "primary_hot" } else { "secondary_warm" })'
    total_bytes    = [int64]`$driveInfo.TotalSize
    free_bytes     = [int64]`$driveInfo.AvailableFreeSpace
} | ConvertTo-Json -Compress
Invoke-RestMethod -Uri '$resolvedDriveHubUrl/api/drive/nodes/register' -Method Post -ContentType 'application/json' -Body `$body -TimeoutSec 10 | Out-Null
"@
        Set-Content -LiteralPath $regScriptPath -Value $regScriptContent -Encoding ASCII
    }

    if (-not $hasHub) {
        if ($DryRun) {
            Write-Step "[DRY-RUN] Akan mendaftarkan Vault Windows ($vaultDir) ke Hub PrakosoDrive ($resolvedDriveHubUrl/api/drive/nodes/register)."
        } else {
            Write-Step "Mendaftarkan Vault Windows ($vaultDir) ke Hub PrakosoDrive ($resolvedDriveHubUrl/api/drive/nodes/register) ..."
            $driveRoot = (Get-Item -LiteralPath $vaultDir).PSDrive.Root
            $driveInfo = New-Object System.IO.DriveInfo($driveRoot)
            $regNodeId = if ($pairedDeviceId) { $pairedDeviceId } else { "$($DeviceType)-win-$hostSlug" }
            $regPayload = @{
                node_id        = $regNodeId
                node_name      = $env:COMPUTERNAME
                os_type        = "windows"
                is_laptop      = $isLaptop
                drive_base_url = if ($tsIp) { "http://${tsIp}:8484" } else { "http://127.0.0.1:8484" }
                storage_root   = $vaultDir
                storage_tier   = "secondary_warm"
                total_bytes    = [int64]$driveInfo.TotalSize
                free_bytes     = [int64]$driveInfo.AvailableFreeSpace
            } | ConvertTo-Json -Compress
            try {
                Invoke-RestMethod -Uri "$resolvedDriveHubUrl/api/drive/nodes/register" -Method Post -ContentType "application/json" -Body $regPayload -TimeoutSec 10 | Out-Null
                Write-Step "Node Vault Windows berhasil terdaftar di Hub PrakosoDrive."
            } catch {
                Write-Warning "Hub PrakosoDrive belum dapat dihubungi; menyimpan registrasi tertunda ke $BaseRoot\pending_vault_registration.json"
                Set-Content -LiteralPath (Join-Path $BaseRoot "pending_vault_registration.json") -Value $regPayload -Encoding ASCII
            }
        }
    }
}

Write-Step "Provisioning Windows selesai (device=$DeviceType, roles=$rolesCsv)."
[pscustomobject]@{
    OsType        = "windows"
    DeviceType    = $DeviceType
    Roles         = $rolesCsv
    DeviceRole    = $deviceRole
    BaseRoot      = $BaseRoot
    DriveHubUrl   = if ($hasVault) { $resolvedDriveHubUrl } else { "" }
    TasksPlanned  = $tasksPlanned
    PairedId      = $pairedDeviceId
    DryRun        = [bool]$DryRun.IsPresent
}
