#Requires -Version 5.1
<#
.SYNOPSIS
    Mengecek paket `READY_FOR_PULL` di Hub API, mengunduh arsip `.agpack.zip`, memverifikasi
    SHA-256 (dengan retry otomatis maksimal 3x), lalu menjalankan `ag-unpack` ke proyek
    Windows 11 agar langsung siap dipakai kembali di Antigravity Windows.

.DESCRIPTION
    1. Mengambil daftar job berstatus `READY_FOR_PULL` dari Hub API (`GET /api/jobs?state=READY_FOR_PULL`).
    2. Memilih job berdasarkan `-JobId`, kecocokan nama folder proyek, atau menu interaktif.
    3. Mengunduh `GET /api/jobs/{job_id}/artifact?kind=outbox` menggunakan Bearer Token dan
       memverifikasi hash SHA-256 (hapus file korup & retry otomatis maksimal 3x jika gagal).
    4. Menjalankan `ag-unpack` (proteksi Zip Slip, path remapping ke Windows 11, injeksi ulang
       `brain/` & `conversations/`, backup + reset `state.vscdb` bila ditemukan, dan auto-hydration).
    5. Mengonfirmasi penarikan (`POST /api/jobs/{job_id}/ack-pull`) agar status job beralih ke `DONE`.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $false, Position = 0)]
    [string]$ProjectPath = ".",

    [Parameter(Mandatory = $false, Position = 1)]
    [string]$JobId = "",

    [Parameter(Mandatory = $false)]
    [string]$HubUrl = "",

    [Parameter(Mandatory = $false)]
    [string]$BearerToken = "",

    [Parameter(Mandatory = $false)]
    [ValidateRange(0, 10)]
    [int]$MaxRetries = 3,

    [Parameter(Mandatory = $false)]
    [int[]]$RetryDelaysSeconds = @(5, 15, 45),

    [Parameter(Mandatory = $false)]
    [string]$GeminiHome = "",

    [Parameter(Mandatory = $false)]
    [string]$VscdbPath = "",

    [Parameter(Mandatory = $false)]
    [switch]$SkipVscdbReset,

    [Parameter(Mandatory = $false)]
    [switch]$SkipHydration,

    [Parameter(Mandatory = $false)]
    [switch]$KeepReadyForPull,

    [Parameter(Mandatory = $false)]
    [switch]$ListOnly,

    [Parameter(Mandatory = $false)]
    [switch]$NonInteractive
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Step {
    param([string]$Message)
    Write-Host "[pull-from-k31] $Message" -ForegroundColor Cyan
}

function Get-ClientConfig {
    $cfgFile = Join-Path $HOME ".gemini\ag-win11-client.json"
    $saved = @{}
    if (Test-Path -LiteralPath $cfgFile) {
        try {
            $obj = Get-Content -LiteralPath $cfgFile -Raw -Encoding UTF8 | ConvertFrom-Json
            if ($obj.hub_url) { $saved["hub_url"] = [string]$obj.hub_url }
            if ($obj.bearer_token) { $saved["bearer_token"] = [string]$obj.bearer_token }
        } catch {
            # Ignore malformed optional config
        }
    }

    $resolvedHub = if ($HubUrl) { $HubUrl } elseif ($env:AG_HUB_BASE_URL) { $env:AG_HUB_BASE_URL } elseif ($saved["hub_url"]) { $saved["hub_url"] } else { "http://100.64.0.1:8765" }
    $resolvedToken = if ($BearerToken) { $BearerToken } elseif ($env:AG_DEVICE_BEARER_TOKEN) { $env:AG_DEVICE_BEARER_TOKEN } elseif ($saved["bearer_token"]) { $saved["bearer_token"] } else { "" }

    return @{
        HubUrl      = $resolvedHub.TrimEnd('/')
        BearerToken = $resolvedToken.Trim()
    }
}

function Resolve-AgUnpackExecutable {
    $cmd = Get-Command "ag-unpack" -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $monoVenvExe = Join-Path $PSScriptRoot "..\scaffolder-cli\.venv\Scripts\ag-unpack.exe"
    if (Test-Path -LiteralPath $monoVenvExe) {
        return (Resolve-Path -LiteralPath $monoVenvExe).Path
    }
    throw "Perintah 'ag-unpack' tidak ditemukan. Instal scaffolder-cli terlebih dahulu: pip install -e .\scaffolder-cli"
}

function Get-ReadyForPullJobs {
    param([string]$BaseUrl, [string]$Token)

    $headers = @{
        Accept        = "application/json"
        Authorization = "Bearer $Token"
    }
    $resp = Invoke-RestMethod -Uri "$BaseUrl/api/jobs?state=READY_FOR_PULL" -Method Get -Headers $headers -TimeoutSec 15
    return @($resp.jobs)
}

function Select-ReadyJob {
    param(
        [object[]]$ReadyJobs,
        [string]$RequestedJobId,
        [string]$ProjectFolderName,
        [bool]$AllowPrompt
    )

    if ($RequestedJobId) {
        $exact = @($ReadyJobs | Where-Object { $_.job_id -ieq $RequestedJobId })
        if ($exact.Count -eq 0) {
            throw "Job '$RequestedJobId' tidak ditemukan dalam antrean READY_FOR_PULL."
        }
        return $exact[0]
    }

    $byProject = @($ReadyJobs | Where-Object { $_.project_name -ieq $ProjectFolderName })
    if ($byProject.Count -eq 1 -and (-not $AllowPrompt -or $ReadyJobs.Count -eq 1)) {
        return $byProject[0]
    }

    if (-not $AllowPrompt -or -not [Environment]::UserInteractive) {
        if ($byProject.Count -ge 1) { return $byProject[0] }
        return $ReadyJobs[0]
    }

    if ($ReadyJobs.Count -eq 1) {
        return $ReadyJobs[0]
    }

    Write-Host "`nPaket Outbox berstatus READY_FOR_PULL di Hub:" -ForegroundColor Yellow
    for ($i = 0; $i -lt $ReadyJobs.Count; $i++) {
        $j = $ReadyJobs[$i]
        $shaShort = if ($j.outbox_sha256) { ([string]$j.outbox_sha256).Substring(0, [Math]::Min(12, ([string]$j.outbox_sha256).Length)) } else { "no-sha" }
        Write-Host ("  [{0}] {1} | project={2} | node={3} | sha256={4}... | updated={5}" -f ($i + 1), $j.job_id, $j.project_name, $j.target_device_id, $shaShort, $j.updated_at)
    }

    $defaultIdx = 1
    if ($byProject.Count -ge 1) {
        for ($k = 0; $k -lt $ReadyJobs.Count; $k++) {
            if ($ReadyJobs[$k].job_id -eq $byProject[0].job_id) {
                $defaultIdx = $k + 1
                break
            }
        }
    }

    $choice = Read-Host "Pilih nomor paket yang akan di-pull (Enter untuk [$defaultIdx])"
    if ([string]::IsNullOrWhiteSpace($choice)) {
        return $ReadyJobs[$defaultIdx - 1]
    }
    $parsedIdx = 0
    if ([int]::TryParse($choice, [ref]$parsedIdx) -and $parsedIdx -ge 1 -and $parsedIdx -le $ReadyJobs.Count) {
        return $ReadyJobs[$parsedIdx - 1]
    }
    throw "Pilihan paket tidak valid: '$choice'"
}

function Download-OutboxWithVerifiedRetry {
    param(
        [string]$BaseUrl,
        [string]$Token,
        [string]$TargetJobId,
        [string]$ExpectedSha256,
        [string]$DestinationFile,
        [int]$Retries,
        [int[]]$DelaysSec
    )

    Add-Type -AssemblyName System.Net.Http
    $normalizedExpected = if ($ExpectedSha256) { $ExpectedSha256.Trim().ToLowerInvariant() } else { "" }
    if (-not $normalizedExpected -or $normalizedExpected -notmatch '^[0-9a-f]{64}$') {
        throw "Job '$TargetJobId' tidak memiliki nilai outbox_sha256 64-hex yang valid di Hub ('$ExpectedSha256')."
    }

    $artifactUrl = "$BaseUrl/api/jobs/$TargetJobId/artifact?kind=outbox"
    $lastErr = ""

    for ($attempt = 0; $attempt -le $Retries; $attempt++) {
        $httpClient = New-Object System.Net.Http.HttpClient
        $httpClient.Timeout = [TimeSpan]::FromMinutes(10)
        $httpClient.DefaultRequestHeaders.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", $Token)

        try {
            if (Test-Path -LiteralPath $DestinationFile) {
                Remove-Item -LiteralPath $DestinationFile -Force -ErrorAction SilentlyContinue
            }

            $attemptLabel = if ($attempt -eq 0) { "percobaan awal" } else { "retry ke-$attempt dari $Retries" }
            Write-Step "Mengunduh outbox '$TargetJobId' ($attemptLabel)..."

            $response = $httpClient.GetAsync($artifactUrl, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
            if (-not $response.IsSuccessStatusCode) {
                $errText = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                throw "HTTP $([int]$response.StatusCode) dari $artifactUrl : $errText"
            }

            $netStream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
            $outStream = [System.IO.File]::Create($DestinationFile)
            try {
                $netStream.CopyTo($outStream)
            } finally {
                $outStream.Dispose()
                $netStream.Dispose()
            }

            $actualHash = (Get-FileHash -LiteralPath $DestinationFile -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualHash -ne $normalizedExpected) {
                Remove-Item -LiteralPath $DestinationFile -Force -ErrorAction SilentlyContinue
                throw "Ketidakcocokan SHA-256! Diharapkan=$normalizedExpected, diterima=$actualHash"
            }

            Write-Step "Verifikasi SHA-256 cocok: $($actualHash.Substring(0, 16))..."
            return @{
                VerifiedSha256    = $actualHash
                RetryAttemptsUsed = $attempt
            }
        } catch {
            $lastErr = $_.Exception.Message
            if (Test-Path -LiteralPath $DestinationFile) {
                Remove-Item -LiteralPath $DestinationFile -Force -ErrorAction SilentlyContinue
            }

            if ($attempt -lt $Retries) {
                $delayIdx = [Math]::Min($attempt, [Math]::Max(0, $DelaysSec.Count - 1))
                $waitSec = if ($DelaysSec.Count -gt 0) { [Math]::Max(0, $DelaysSec[$delayIdx]) } else { 5 }
                Write-Warning "[pull-from-k31] Gagal unduh/verifikasi ($lastErr). Menunggu ${waitSec}s sebelum retry berikutnya..."
                if ($waitSec -gt 0) {
                    Start-Sleep -Seconds $waitSec
                }
            }
        } finally {
            $httpClient.Dispose()
        }
    }

    throw "FAILED_INTEGRITY_HALT: Gagal mengunduh/memverifikasi paket outbox '$TargetJobId' setelah $Retries kali retry. Detail terakhir: $lastErr"
}

# ------------------------------------------------------------------------------
# Main Flow
# ------------------------------------------------------------------------------
$cfg = Get-ClientConfig
if (-not $cfg.BearerToken) {
    throw "Bearer Token belum diset. Set `$env:AG_DEVICE_BEARER_TOKEN, parameter -BearerToken, atau simpan di ~/.gemini/ag-win11-client.json."
}

Write-Step "Mengecek paket berstatus READY_FOR_PULL di Hub ($($cfg.HubUrl))..."
$readyJobs = @(Get-ReadyForPullJobs -BaseUrl $cfg.HubUrl -Token $cfg.BearerToken)

if ($ListOnly.IsPresent) {
    if ($readyJobs.Count -eq 0) {
        Write-Step "Tidak ada paket berstatus READY_FOR_PULL saat ini."
        return @()
    }
    return ($readyJobs | Select-Object job_id, project_name, target_device_id, stack, package_manager, state, outbox_sha256, updated_at)
}

if ($readyJobs.Count -eq 0) {
    Write-Step "Tidak ada paket READY_FOR_PULL di Hub saat ini."
    return $null
}

if (-not (Test-Path -LiteralPath $ProjectPath)) {
    New-Item -ItemType Directory -Path $ProjectPath -Force | Out-Null
}
$resolvedProject = (Resolve-Path -LiteralPath $ProjectPath).Path
$projectFolderName = Split-Path -Leaf $resolvedProject

$selectedJob = Select-ReadyJob `
    -ReadyJobs $readyJobs `
    -RequestedJobId $JobId `
    -ProjectFolderName $projectFolderName `
    -AllowPrompt (-not $NonInteractive.IsPresent)

$targetJobId = [string]$selectedJob.job_id
$expectedSha = [string]$selectedJob.outbox_sha256
Write-Step "Memproses paket READY_FOR_PULL: job_id=$targetJobId (proyek=$($selectedJob.project_name), node=$($selectedJob.target_device_id))"

$agUnpackExe = Resolve-AgUnpackExecutable
$stagingDir = Join-Path ([System.IO.Path]::GetTempPath()) ("ag-win11-pull-" + $targetJobId + "-" + ([guid]::NewGuid().ToString("N").Substring(0, 6)))
New-Item -ItemType Directory -Path $stagingDir -Force | Out-Null

try {
    $tempZip = Join-Path $stagingDir "$targetJobId-outbox.agpack.zip"
    $dlInfo = Download-OutboxWithVerifiedRetry `
        -BaseUrl $cfg.HubUrl `
        -Token $cfg.BearerToken `
        -TargetJobId $targetJobId `
        -ExpectedSha256 $expectedSha `
        -DestinationFile $tempZip `
        -Retries $MaxRetries `
        -DelaysSec $RetryDelaysSeconds

    $verifiedSha = [string]$dlInfo.VerifiedSha256
    Set-Content -LiteralPath "$tempZip.sha256" -Value "$verifiedSha  $([System.IO.Path]::GetFileName($tempZip))`n" -Encoding UTF8 -NoNewline

    $unpackArgs = @(
        $tempZip,
        $resolvedProject,
        "--expected-sha256", $verifiedSha,
        "--job-id", $targetJobId,
        "--hub-url", $cfg.HubUrl,
        "--bearer-token", $cfg.BearerToken
    )

    if ($GeminiHome) {
        $unpackArgs += @("--gemini-home", $GeminiHome)
    }
    if ($SkipHydration.IsPresent) {
        $unpackArgs += "--skip-hydration"
    }

    # Otomatis backup + reset cache state.vscdb Antigravity di Windows 11 bila file ditemukan
    if (-not $SkipVscdbReset.IsPresent) {
        $candidateVscdb = if ($VscdbPath) {
            $VscdbPath
        } elseif ($env:APPDATA) {
            Join-Path $env:APPDATA "Antigravity\User\globalStorage\state.vscdb"
        } else {
            ""
        }

        if ($candidateVscdb -and (Test-Path -LiteralPath $candidateVscdb -PathType Leaf)) {
            $resolvedVscdb = (Resolve-Path -LiteralPath $candidateVscdb).Path
            Write-Step "state.vscdb Antigravity terdeteksi ($resolvedVscdb) -- mengaktifkan backup & reset cache..."
            $unpackArgs += @("--reset-vscdb", "--vscdb-path", $resolvedVscdb)
        } elseif ($VscdbPath) {
            throw "File state.vscdb yang diminta pada -VscdbPath tidak ditemukan: $VscdbPath"
        }
    }

    Write-Step "Menjalankan ag-unpack ke '$resolvedProject' (proteksi Zip Slip + remap path + inject brain/conversations)..."
    $unpackRaw = & $agUnpackExe @unpackArgs
    if ($LASTEXITCODE -ne 0) {
        throw "ag-unpack gagal dengan exit code $LASTEXITCODE"
    }
    $unpackMeta = ($unpackRaw -join "`n") | ConvertFrom-Json

    $finalState = "READY_FOR_PULL"
    if (-not $KeepReadyForPull.IsPresent) {
        Write-Step "Mengirim konfirmasi ack-pull ke Hub untuk mengubah status job menjadi DONE..."
        $ackHeaders = @{
            Authorization  = "Bearer $($cfg.BearerToken)"
            "Content-Type" = "application/json"
            Accept         = "application/json"
        }
        $ackBody = @{ verified_sha256 = $verifiedSha } | ConvertTo-Json -Compress
        $ackResp = Invoke-RestMethod -Uri "$($cfg.HubUrl)/api/jobs/$targetJobId/ack-pull" -Method Post -Headers $ackHeaders -Body $ackBody -TimeoutSec 15
        $finalState = [string]$ackResp.state
    }

    Write-Step "Selesai! Proyek '$($selectedJob.project_name)' siap dilanjutkan di Antigravity Windows ($resolvedProject)."
    [pscustomobject]@{
        JobId                  = $targetJobId
        ProjectName            = $selectedJob.project_name
        TargetDir              = $unpackMeta.target_dir
        State                  = $finalState
        VerifiedSha256         = $verifiedSha
        DownloadRetriesUsed    = $dlInfo.RetryAttemptsUsed
        ExtractedFilesCount    = $unpackMeta.extracted_files_count
        RemappedFilesCount     = @($unpackMeta.remapped_files).Count
        InjectedContextCount   = @($unpackMeta.injected_context_files).Count
        HydrationCommand       = (@($unpackMeta.hydration_command) -join " ")
    }
} finally {
    if (Test-Path -LiteralPath $stagingDir) {
        Remove-Item -LiteralPath $stagingDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}
