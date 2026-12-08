#Requires -Version 5.1
<#
.SYNOPSIS
    Mengemas proyek lokal + konteks Antigravity (`ag-pack`) di Windows 11 lalu mengirimkannya
    ke ASUS K31AM-J atau Laptop Agent tertentu di klaster Hub.

.DESCRIPTION
    1. Membaca daftar node online (`HUB_AGENT` & `LAPTOP_AGENT`) dari Hub API (`GET /api/devices`).
    2. Memilih node tujuan berdasarkan `-TargetDevice` (ID atau nama node) atau memilih node IDLE terbaik.
    3. Memanggil `ag-pack` dengan `conversationId` untuk SQLite WAL checkpoint & normalisasi path.
    4. Mengirim `.agpack.zip` + `.sha256` secara otomatis:
       - Mode LAN SMB cepat jika share inbox LAN terjangkau (khusus target Hub di jaringan rumah).
       - Mode HTTP REST Multipart API (`POST /api/jobs` dengan Bearer Token) via Tailscale / LAN.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [Alias("ProjectDir")]
    [string]$ProjectPath,

    [Parameter(Mandatory = $false, Position = 1)]
    [string]$ConversationId = "",

    [Parameter(Mandatory = $false)]
    [ValidateSet("new", "handoff")]
    [string]$Mode = "new",

    [Parameter(Mandatory = $false)]
    [string]$TargetDevice = "",

    [Parameter(Mandatory = $false)]
    [Alias("ResumePrompt")]
    [string]$Prompt = "Execute project task according to Antigravity context.",

    [Parameter(Mandatory = $false)]
    [switch]$UxDesign,

    [Parameter(Mandatory = $false)]
    [ValidateSet("stitch", "ux_pilot")]
    [string]$UxProvider = "stitch",

    [Parameter(Mandatory = $false)]
    [switch]$AutoApprove,

    [Parameter(Mandatory = $false)]
    [string]$HubUrl = "",

    [Parameter(Mandatory = $false)]
    [string]$BearerToken = "",

    [Parameter(Mandatory = $false)]
    [string]$SmbInboxUnc = "",

    [Parameter(Mandatory = $false)]
    [ValidateSet("Auto", "SMB", "API")]
    [string]$Transport = "Auto",

    [Parameter(Mandatory = $false)]
    [switch]$NonInteractive,

    [Parameter(Mandatory = $false)]
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host "[send-to-k31] $Message" -ForegroundColor Cyan
}

function Get-ClientConfig {
    $cfgFile = Join-Path $HOME ".gemini\ag-win11-client.json"
    $saved = @{}
    if (Test-Path -LiteralPath $cfgFile) {
        try {
            $obj = Get-Content -LiteralPath $cfgFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($obj.hub_url) { $saved["hub_url"] = [string]$obj.hub_url }
            if ($obj.bearer_token) { $saved["bearer_token"] = [string]$obj.bearer_token }
            if ($obj.smb_inbox_unc) { $saved["smb_inbox_unc"] = [string]$obj.smb_inbox_unc }
        } catch {
            # Ignore malformed optional config
        }
    }

    $resolvedHub = if ($HubUrl) { $HubUrl } elseif ($env:AG_HUB_BASE_URL) { $env:AG_HUB_BASE_URL } elseif ($saved["hub_url"]) { $saved["hub_url"] } else { "http://100.64.0.1:8765" }
    $resolvedToken = if ($BearerToken) { $BearerToken } elseif ($env:AG_DEVICE_BEARER_TOKEN) { $env:AG_DEVICE_BEARER_TOKEN } elseif ($saved["bearer_token"]) { $saved["bearer_token"] } else { "" }
    $resolvedSmb = if ($SmbInboxUnc) { $SmbInboxUnc } elseif ($env:AG_SMB_INBOX_UNC) { $env:AG_SMB_INBOX_UNC } elseif ($saved["smb_inbox_unc"]) { $saved["smb_inbox_unc"] } else { "\\asus-ag.local\ag-inbox" }

    return @{
        HubUrl      = $resolvedHub.TrimEnd('/')
        BearerToken = $resolvedToken.Trim()
        SmbInboxUnc = $resolvedSmb
    }
}

function Resolve-AgPackExecutable {
    $cmd = Get-Command "ag-pack" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $monoVenvExe = Join-Path $PSScriptRoot "..\scaffolder-cli\.venv\Scripts\ag-pack.exe"
    if (Test-Path -LiteralPath $monoVenvExe) {
        return (Resolve-Path -LiteralPath $monoVenvExe).Path
    }
    throw "Perintah 'ag-pack' tidak ditemukan. Instal scaffolder-cli terlebih dahulu: pip install -e .\scaffolder-cli"
}

function Resolve-LatestConversationId {
    $geminiRoot = Join-Path $HOME ".gemini"
    if (-not (Test-Path -LiteralPath $geminiRoot -PathType Container)) {
        return ""
    }
    $bestId = ""
    $bestTime = [datetime]::MinValue
    $agDirs = @(Get-ChildItem -LiteralPath $geminiRoot -Directory -Filter "antigravity*" -ErrorAction SilentlyContinue)
    foreach ($ag in $agDirs) {
        $brainDir = Join-Path $ag.FullName "brain"
        if (-not (Test-Path -LiteralPath $brainDir -PathType Container)) { continue }
        foreach ($convDir in @(Get-ChildItem -LiteralPath $brainDir -Directory -ErrorAction SilentlyContinue)) {
            $ts = $convDir.LastWriteTimeUtc
            foreach ($probe in @("task.md", "implementation_plan.md", ".system_generated\logs\transcript.jsonl")) {
                $pFile = Join-Path $convDir.FullName $probe
                if (Test-Path -LiteralPath $pFile -PathType Leaf) {
                    $fTime = (Get-Item -LiteralPath $pFile).LastWriteTimeUtc
                    if ($fTime -gt $ts) { $ts = $fTime }
                }
            }
            if ($ts -gt $bestTime) {
                $bestTime = $ts
                $bestId = $convDir.Name
            }
        }
    }
    return $bestId
}

function Test-TcpPortFast {
    param([string]$HostName, [int]$Port, [int]$TimeoutMs = 750)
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

function Test-SmbInboxReachable {
    param([string]$UncPath)
    if (-not $UncPath -or -not $UncPath.StartsWith("\\")) { return $false }
    $parts = $UncPath.TrimStart('\').Split('\')
    if ($parts.Length -lt 2) { return $false }
    $serverHost = $parts[0]
    if (-not (Test-TcpPortFast -HostName $serverHost -Port 445 -TimeoutMs 750)) {
        return $false
    }
    return (Test-Path -LiteralPath $UncPath -ErrorAction SilentlyContinue)
}

function Select-TargetAgentNode {
    param([string]$BaseUrl, [string]$Token, [string]$RequestedTarget, [bool]$AllowPrompt)

    $headers = @{ Accept = "application/json" }
    if ($Token) { $headers["Authorization"] = "Bearer $Token" }

    $resp = Invoke-RestMethod -Uri "$BaseUrl/api/devices" -Method Get -Headers $headers -TimeoutSec 10
    $agentDevices = @($resp.devices | Where-Object { $_.role -in @("HUB_AGENT", "LAPTOP_AGENT") })
    $onlineAgents = @($agentDevices | Where-Object { $_.status -in @("ONLINE", "BUSY") })

    if ($onlineAgents.Count -eq 0) {
        throw "Tidak ada node Agent (HUB_AGENT / LAPTOP_AGENT) yang berstatus ONLINE di Hub ($BaseUrl)."
    }

    if ($RequestedTarget) {
        $matched = @($onlineAgents | Where-Object {
            $_.device_id -ieq $RequestedTarget -or
            $_.name -ieq $RequestedTarget -or
            $_.name -ilike "*$RequestedTarget*"
        })
        if ($matched.Count -eq 0) {
            $availableNames = ($onlineAgents | ForEach-Object { "$($_.name) [$($_.device_id)]" }) -join ", "
            throw "Target device '$RequestedTarget' tidak ditemukan atau sedang OFFLINE. Node online: $availableNames"
        }
        return $matched[0]
    }

    if ($onlineAgents.Count -eq 1 -or -not $AllowPrompt -or -not [Environment]::UserInteractive) {
        $idleFirst = @($onlineAgents | Sort-Object @{ Expression = { if ($_.worker_state -eq "IDLE") { 0 } else { 1 } } })
        return $idleFirst[0]
    }

    Write-Host "`nDaftar Agent Node Online di AG Fleet:" -ForegroundColor Yellow
    for ($i = 0; $i -lt $onlineAgents.Count; $i++) {
        $n = $onlineAgents[$i]
        $batInfo = if ($n.is_laptop -and $null -ne $n.battery_pct) { " | Bat $($n.battery_pct)%" } else { "" }
        Write-Host ("  [{0}] {1} ({2} | {3} | {4}{5})" -f ($i + 1), $n.name, $n.role, $n.worker_state, $n.tailscale_ip, $batInfo)
    }
    $choice = Read-Host "Pilih nomor node tujuan (Enter untuk [1])"
    if ([string]::IsNullOrWhiteSpace($choice)) { return $onlineAgents[0] }
    $idx = 0
    if ([int]::TryParse($choice, [ref]$idx) -and $idx -ge 1 -and $idx -le $onlineAgents.Count) {
        return $onlineAgents[$idx - 1]
    }
    throw "Pilihan nomor node tidak valid: '$choice'"
}

function Send-ArchiveViaHubApi {
    param(
        [string]$BaseUrl,
        [string]$Token,
        [string]$ArchivePath,
        [string]$ArchiveSha256,
        [string]$ManifestJsonString,
        [string]$TargetDeviceId,
        [string]$JobMode = "new",
        [string]$ConvId = "",
        [string]$ResumeInstruction = "",
        [bool]$UxEnabledFlag = $false,
        [string]$UxProv = "stitch",
        [bool]$AutoApproveFlag = $false
    )
    Add-Type -AssemblyName System.Net.Http

    $httpClient = New-Object System.Net.Http.HttpClient
    $httpClient.Timeout = [TimeSpan]::FromMinutes(10)
    if ($Token) {
        $httpClient.DefaultRequestHeaders.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", $Token)
    }

    $endpoint = if ($JobMode -eq "handoff") { "$BaseUrl/api/jobs/handoff" } else { "$BaseUrl/api/jobs" }
    $multipart = New-Object System.Net.Http.MultipartFormDataContent
    $fileStream = [System.IO.File]::OpenRead($ArchivePath)
    try {
        $strManifest = New-Object System.Net.Http.StringContent($ManifestJsonString, [System.Text.Encoding]::UTF8)
        $strSha = New-Object System.Net.Http.StringContent($ArchiveSha256, [System.Text.Encoding]::UTF8)
        $strTarget = New-Object System.Net.Http.StringContent($TargetDeviceId, [System.Text.Encoding]::UTF8)

        $multipart.Add($strManifest, "manifest_json")
        $multipart.Add($strSha, "archive_sha256")
        $multipart.Add($strTarget, "target_device_id")

        if ($JobMode -eq "handoff") {
            $multipart.Add((New-Object System.Net.Http.StringContent("handoff", [System.Text.Encoding]::UTF8)), "job_type")
            if ($ConvId) {
                $multipart.Add((New-Object System.Net.Http.StringContent($ConvId, [System.Text.Encoding]::UTF8)), "source_conversation_id")
            }
            if ($ResumeInstruction) {
                $multipart.Add((New-Object System.Net.Http.StringContent($ResumeInstruction, [System.Text.Encoding]::UTF8)), "resume_prompt")
            }
            $multipart.Add((New-Object System.Net.Http.StringContent(($UxEnabledFlag.ToString().ToLowerInvariant()), [System.Text.Encoding]::UTF8)), "ux_enabled")
            $multipart.Add((New-Object System.Net.Http.StringContent($UxProv, [System.Text.Encoding]::UTF8)), "ux_provider")
            $multipart.Add((New-Object System.Net.Http.StringContent(($AutoApproveFlag.ToString().ToLowerInvariant()), [System.Text.Encoding]::UTF8)), "auto_approve")
        }

        $streamContent = New-Object System.Net.Http.StreamContent($fileStream)
        $streamContent.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse("application/zip")
        $fileName = [System.IO.Path]::GetFileName($ArchivePath)
        $multipart.Add($streamContent, "archive", $fileName)

        $response = $httpClient.PostAsync($endpoint, $multipart).GetAwaiter().GetResult()
        $respBody = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
        if (-not $response.IsSuccessStatusCode) {
            throw "POST $endpoint gagal (HTTP $([int]$response.StatusCode)): $respBody"
        }
        return ($respBody | ConvertFrom-Json)
    } finally {
        $fileStream.Dispose()
        $multipart.Dispose()
        $httpClient.Dispose()
    }
}

# ------------------------------------------------------------------------------
# Main Flow
# ------------------------------------------------------------------------------
$resolvedProject = (Resolve-Path -LiteralPath $ProjectPath).Path
if (-not (Test-Path -LiteralPath $resolvedProject -PathType Container)) {
    throw "Path proyek tidak valid atau bukan direktori: $ProjectPath"
}

$cfg = Get-ClientConfig
if (-not $cfg.BearerToken -and -not $DryRun) {
    throw "Bearer Token belum diset. Set `$env:AG_DEVICE_BEARER_TOKEN, parameter -BearerToken, atau simpan di ~/.gemini/ag-win11-client.json."
}

$resolvedConvId = $ConversationId.Trim()
if ($Mode -eq "handoff" -and -not $resolvedConvId) {
    $resolvedConvId = Resolve-LatestConversationId
    if ($resolvedConvId) {
        Write-Step "Mode handoff: auto-detect conversationId terbaru = $resolvedConvId"
    }
}

$agPackExe = Resolve-AgPackExecutable
$jobPrefix = if ($Mode -eq "handoff") { "agh_" } else { "agt_" }
$jobId = $jobPrefix + ([guid]::NewGuid().ToString("N").Substring(0, 8))
$stagingRoot = Join-Path ([System.IO.Path]::GetTempPath()) "ag-win11-send-$jobId"
New-Item -ItemType Directory -Path $stagingRoot -Force | Out-Null

try {
    $selectedNode = $null
    if ($DryRun) {
        $selectedNode = [pscustomobject]@{
            device_id    = if ($TargetDevice) { $TargetDevice } else { "hub-k31am-primary" }
            name         = if ($TargetDevice) { $TargetDevice } else { "ASUS K31AM-J" }
            role         = "HUB_AGENT"
            worker_state = "IDLE"
        }
    } else {
        Write-Step "Memeriksa daftar Agent Node online di Hub ($($cfg.HubUrl))..."
        $selectedNode = Select-TargetAgentNode `
            -BaseUrl $cfg.HubUrl `
            -Token $cfg.BearerToken `
            -RequestedTarget $TargetDevice `
            -AllowPrompt (-not $NonInteractive.IsPresent)
    }

    Write-Step "Target terpilih: $($selectedNode.name) [$($selectedNode.device_id)] ($($selectedNode.role))"

    $outArchive = Join-Path $stagingRoot "$jobId.agpack.zip"
    $packArgs = @(
        $resolvedProject,
        "--output", $outArchive,
        "--job-id", $jobId,
        "--prompt", $Prompt
    )
    if ($resolvedConvId) {
        $packArgs += @("--conversation-id", $resolvedConvId)
    }
    if ($UxDesign.IsPresent) {
        $packArgs += "--ux-design"
    }
    if ($AutoApprove.IsPresent) {
        $packArgs += "--no-plan-approval"
    }

    Write-Step "Menjalankan ag-pack (SQLite WAL checkpoint + normalisasi token)..."
    $packRaw = & $agPackExe @packArgs
    if ($LASTEXITCODE -ne 0) {
        throw "ag-pack gagal dengan exit code $LASTEXITCODE"
    }
    $packMeta = ($packRaw -join "`n") | ConvertFrom-Json
    $archivePath = [string]$packMeta.archive_path
    $shaFilePath = [string]$packMeta.sha256_path
    $archiveSha = [string]$packMeta.archive_sha256

    Write-Step "Paket terbentuk: $archivePath (SHA-256: $($archiveSha.Substring(0, 16))...)"

    if ($DryRun) {
        Write-Step "[DRY-RUN] Melewati pengiriman jaringan ke $($cfg.HubUrl)."
        [pscustomobject]@{
            DryRun         = $true
            Mode           = $Mode
            ConversationId = $resolvedConvId
            JobId          = $jobId
            TargetDeviceId = $selectedNode.device_id
            ArchivePath    = $archivePath
            Sha256         = $archiveSha
            Stack          = $packMeta.stack_name
            PackageManager = $packMeta.package_manager
        }
        return
    }

    # Pilih jalur pengiriman otomatis: SMB saat di LAN (mode 'new' ke Hub) vs API (atau wajib API untuk mode 'handoff')
    $useSmb = $false
    if ($Mode -ne "handoff") {
        if ($Transport -eq "SMB") {
            if (-not (Test-SmbInboxReachable -UncPath $cfg.SmbInboxUnc)) {
                throw "Mode Transport=SMB dipilih namun share '$($cfg.SmbInboxUnc)' tidak dapat dijangkau."
            }
            $useSmb = $true
        } elseif ($Transport -eq "Auto" -and $selectedNode.role -eq "HUB_AGENT") {
            $useSmb = Test-SmbInboxReachable -UncPath $cfg.SmbInboxUnc
        }
    }

    if ($useSmb) {
        Write-Step "LAN SMB terdeteksi! Menyalin .agpack.zip + .sha256 langsung ke $($cfg.SmbInboxUnc)..."
        $smbZipDst = Join-Path $cfg.SmbInboxUnc ([System.IO.Path]::GetFileName($archivePath))
        $smbShaDst = Join-Path $cfg.SmbInboxUnc ([System.IO.Path]::GetFileName($shaFilePath))
        Copy-Item -LiteralPath $archivePath -Destination $smbZipDst -Force
        Copy-Item -LiteralPath $shaFilePath -Destination $smbShaDst -Force

        $remoteHash = (Get-FileHash -LiteralPath $smbZipDst -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($remoteHash -ne $archiveSha.ToLowerInvariant()) {
            Remove-Item -LiteralPath $smbZipDst, $smbShaDst -Force -ErrorAction SilentlyContinue
            throw "Verifikasi SHA-256 pada share SMB gagal ($remoteHash != $archiveSha)!"
        }

        # Daftarkan job ke Hub API agar tercatat di SQLite & didelegasikan ke worker
        $headers = @{
            Authorization  = "Bearer $($cfg.BearerToken)"
            "Content-Type" = "application/json"
        }
        $jobBody = @{
            job_id           = $jobId
            inbox_sha256     = $archiveSha.ToLowerInvariant()
            project_name     = (Split-Path -Leaf $resolvedProject)
            target_device_id = $selectedNode.device_id
            stack            = $packMeta.stack_name
            package_manager  = $packMeta.package_manager
            prompt           = $Prompt
            ux_enabled       = [bool]$UxDesign.IsPresent
            ux_provider      = $UxProvider
            auto_approve     = [bool]$AutoApprove.IsPresent
        } | ConvertTo-Json -Depth 6

        $jobResp = Invoke-RestMethod -Uri "$($cfg.HubUrl)/api/jobs" -Method Post -Headers $headers -Body $jobBody -TimeoutSec 20
        Write-Step "Berhasil dikirim via LAN SMB & terdaftar di Hub! job_id=$($jobResp.job_id)"
        $jobResp
    } else {
        Write-Step "Mengirim .agpack.zip + .sha256 melalui REST API ($($cfg.HubUrl)/api/jobs) via Tailscale/HTTP..."
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $zipObj = [System.IO.Compression.ZipFile]::OpenRead($archivePath)
        $manifestText = "{}"
        try {
            $entry = $zipObj.Entries | Where-Object { $_.FullName -eq "ag-manifest.json" } | Select-Object -First 1
            if ($entry) {
                $reader = New-Object System.IO.StreamReader($entry.Open(), [System.Text.Encoding]::UTF8)
                $manifestObj = $reader.ReadToEnd() | ConvertFrom-Json
                $reader.Dispose()
                # Sisipkan pilihan ux_provider ke manifest sebelum dikirim ke Hub
                if ($null -ne $manifestObj.ux_design) {
                    $manifestObj.ux_design | Add-Member -NotePropertyName "provider" -NotePropertyValue $UxProvider -Force
                }
                $manifestText = $manifestObj | ConvertTo-Json -Depth 10 -Compress
            }
        } finally {
            $zipObj.Dispose()
        }

        $apiResult = Send-ArchiveViaHubApi `
            -BaseUrl $cfg.HubUrl `
            -Token $cfg.BearerToken `
            -ArchivePath $archivePath `
            -ArchiveSha256 $archiveSha `
            -ManifestJsonString $manifestText `
            -TargetDeviceId $selectedNode.device_id `
            -JobMode $Mode `
            -ConvId $resolvedConvId `
            -ResumeInstruction $Prompt `
            -UxEnabledFlag ([bool]$UxDesign.IsPresent) `
            -UxProv $UxProvider `
            -AutoApproveFlag ([bool]$AutoApprove.IsPresent)

        Write-Step "Paket terkirim & diverifikasi SHA-256 oleh Hub! job_id=$($apiResult.job_id) -> state=$($apiResult.state)"
        $apiResult
    }
} finally {
    if (-not $DryRun -and (Test-Path -LiteralPath $stagingRoot)) {
        Remove-Item -LiteralPath $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
