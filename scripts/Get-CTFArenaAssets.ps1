<#
.SYNOPSIS
    Verifies and prepares the pinned CTF Arena assets without touching existing
    good files or anything outside artifacts/.

.DESCRIPTION
    Idempotent asset preparation for the CTF Arena deployment:

      * verifies the local SHA256SUMS manifest and the Ubuntu 24.04 cloud image
        against the pinned hashes in deploy/deploy.config.json;
      * downloads missing (or, with -Force, invalid) files with HTTP retries,
        a timeout, a temporary .part file and hash verification before the
        destination is replaced;
      * extracts the pinned qemu-img 2.3.0 archive only into
        artifacts/tools/qemu-img/ and verifies every extracted file hash;
      * converts the verified qcow2 to the dynamic base VHDX when it is missing
        or when -Force is given. qemu-img 2.3 cannot resize VHDX, so the script
        resizes a temporary copy of the qcow2 and never modifies the verified
        source image;
      * verifies an existing VHDX by existence, minimum size, qemu-img format
        and virtual size (and by SHA-256 only when baseVhdx.sha256 is set).

    -VerifyOnly never downloads, extracts or converts anything. -Offline never
    touches the network (local extraction/conversion from already verified
    inputs is still allowed when preparing without -VerifyOnly). Existing files
    that fail verification are never overwritten unless -Force is supplied, and
    unknown/extra files are never deleted.

    The script is compatible with Windows PowerShell 5.1 and PowerShell 7 and
    does not rely on qemu-img being on PATH.

.PARAMETER ConfigPath
    Path to deploy.config.json. Relative paths resolve against the repository
    root. Default: deploy/deploy.config.json.

.PARAMETER VerifyOnly
    Only verify local assets. Never download, extract, rebuild or write a
    report unless -ReportPath is explicitly supplied.

.PARAMETER Offline
    Do not perform network operations. Missing files are reported as failures.

.PARAMETER Force
    Rebuild the base VHDX when it already exists, and allow replacing an
    invalid cached archive/executable/manifest with a freshly verified copy.
    Valid cached downloads are still reused. Has no effect with -VerifyOnly.

.PARAMETER SkipHashUpdate
    If the same-origin SHA256SUMS lists a different image hash than the pinned
    deploy.config.json value (moving release/current channel), accept the
    manifest hash, record the drift and verify the image against that manifest.
    Without this switch, hash drift is a hard failure. The fixed
    release-20261213 URLs in the default config do not drift.

.PARAMETER Json
    Print one machine-readable JSON report to stdout and nothing else.

.PARAMETER ReportPath
    Optional path to write the JSON report. Relative paths resolve against the
    repository root. The default is to write no report; Deploy-CTFArena.ps1
    captures this script's JSON output into its own artifacts/deploy report.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\Get-CTFArenaAssets.ps1 -VerifyOnly -Offline -Json

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\Get-CTFArenaAssets.ps1

.NOTES
    Exit codes:
      0  all assets verified / prepared
      1  configuration or unexpected error
      2  asset verification or download/build failure (action required)

    Nothing outside artifacts/ is ever written. The script never deletes
    unknown files and never modifies an existing good asset.
#>
[CmdletBinding()]
param(
    [string]$ConfigPath = '',
    [switch]$VerifyOnly,
    [switch]$Offline,
    [switch]$Force,
    [switch]$SkipHashUpdate,
    [switch]$Json,
    [string]$ReportPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:RepoRoot = Split-Path -Parent $PSScriptRoot
$script:JsonMode = [bool]$Json
$script:ConfigFull = ''
$script:Failures = @()
$script:Warnings = @()
$script:Actions = @()
$script:AssetsInfo = [ordered]@{}
$script:Drift = [ordered]@{ detected = $false; details = @() }
$script:FailMarker = '__ASSET_FAIL__'

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

function Get-JsonProp {
    param($Object, [string]$Name, $Default = $null)
    if ($null -eq $Object) { return $Default }
    $prop = $Object.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $Default }
    if ($null -eq $prop.Value) { return $Default }
    return $prop.Value
}

function Get-RequiredProp {
    param($Object, [string]$Name, [string]$Label)
    $value = Get-JsonProp $Object $Name $null
    if ($null -eq $value) { throw ("Missing required config value: {0}" -f $Label) }
    if ($value -is [string] -and [string]::IsNullOrWhiteSpace([string]$value)) {
        throw ("Missing required config value: {0}" -f $Label)
    }
    return $value
}

function Resolve-RepoPath {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $null }
    if ([System.IO.Path]::IsPathRooted($Path)) { return [System.IO.Path]::GetFullPath($Path) }
    $native = $Path -replace '/', '\'
    return [System.IO.Path]::GetFullPath((Join-Path $script:RepoRoot $native))
}

function Resolve-ConfigFile {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        $Path = Join-Path $script:RepoRoot 'deploy\deploy.config.json'
    } elseif (-not [System.IO.Path]::IsPathRooted($Path)) {
        $Path = Join-Path $script:RepoRoot ($Path -replace '/', '\')
    }
    return [System.IO.Path]::GetFullPath($Path)
}

function Get-Sha256 {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Test-Sha256Text {
    param([string]$Value)
    if ([string]::IsNullOrWhiteSpace($Value)) { return $false }
    return ($Value -match '^[0-9a-fA-F]{64}$')
}

function Move-VerifiedFile {
    param(
        [Parameter(Mandatory = $true)][string]$Source,
        [Parameter(Mandatory = $true)][string]$Destination,
        [switch]$ReplaceExisting
    )
    $parent = Split-Path -Parent $Destination
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    if (Test-Path -LiteralPath $Destination) {
        if (-not $ReplaceExisting) {
            throw ("Refusing to overwrite existing file: {0}" -f $Destination)
        }
        try {
            [System.IO.File]::Replace($Source, $Destination, $null)
        } catch {
            Copy-Item -LiteralPath $Source -Destination $Destination -Force
            Remove-Item -LiteralPath $Source -Force
        }
    } else {
        [System.IO.File]::Move($Source, $Destination)
    }
}

function Add-AssetFailure {
    param([string]$Message)
    $script:Failures = @($script:Failures) + @($Message)
}

function Stop-Asset {
    param([string]$Message)
    Add-AssetFailure -Message $Message
    throw ($script:FailMarker + $Message)
}

function Add-AssetWarning {
    param([string]$Message)
    $script:Warnings = @($script:Warnings) + @($Message)
}

function Add-AssetAction {
    param(
        [string]$Name,
        [string]$Action,
        [string]$Status,
        [string]$Message,
        [string]$Path = ''
    )
    $entry = [ordered]@{
        name = $Name
        action = $Action
        status = $Status
        message = $Message
    }
    if ($Path) { $entry['path'] = $Path }
    $script:Actions = @($script:Actions) + @($entry)
}

function Write-HumanLine {
    param([string]$Text, [string]$Color = 'Gray')
    if (-not $script:JsonMode) { Write-Host $Text -ForegroundColor $Color }
}

# ---------------------------------------------------------------------------
# Config loading and validation
# ---------------------------------------------------------------------------

function Initialize-AssetConfig {
    $script:ConfigFull = Resolve-ConfigFile -Path $ConfigPath
    if (-not (Test-Path -LiteralPath $script:ConfigFull)) {
        throw ("Config file not found: {0}" -f $script:ConfigFull)
    }
    try {
        $cfg = Get-Content -LiteralPath $script:ConfigFull -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        throw ("Could not parse config JSON {0}: {1}" -f $script:ConfigFull, $_.Exception.Message)
    }
    $schema = [int](Get-JsonProp $cfg 'schemaVersion' 0)
    if ($schema -ne 1) { throw ("Unsupported config schemaVersion: {0}" -f $schema) }

    $assets = Get-RequiredProp $cfg 'assets' 'assets'
    $paths = Get-RequiredProp $cfg 'paths' 'paths'
    $cloud = Get-RequiredProp $assets 'ubuntuCloudImage' 'assets.ubuntuCloudImage'
    $sums = Get-RequiredProp $cloud 'sha256Sums' 'assets.ubuntuCloudImage.sha256Sums'
    $qemu = Get-RequiredProp $assets 'qemuImg' 'assets.qemuImg'
    $archive = Get-RequiredProp $qemu 'archive' 'assets.qemuImg.archive'
    $exe = Get-RequiredProp $qemu 'executable' 'assets.qemuImg.executable'
    $base = Get-RequiredProp $assets 'baseVhdx' 'assets.baseVhdx'
    $download = Get-JsonProp $assets 'download' $null

    $script:Cfg = $cfg
    $script:Cloud = $cloud
    $script:Sums = $sums
    $script:Qemu = $qemu
    $script:Archive = $archive
    $script:Exe = $exe
    $script:Base = $base
    $script:Paths = $paths

    $script:ImageName = [string](Get-RequiredProp $cloud 'name' 'assets.ubuntuCloudImage.name')
    $script:ImagePath = Resolve-RepoPath ([string](Get-RequiredProp $cloud 'path' 'assets.ubuntuCloudImage.path'))
    $script:PinnedImageSha = ([string](Get-RequiredProp $cloud 'sha256' 'assets.ubuntuCloudImage.sha256')).ToLowerInvariant()
    $script:ExpectedImageSize = [int64](Get-RequiredProp $cloud 'sizeBytes' 'assets.ubuntuCloudImage.sizeBytes')
    $script:CloudUrls = @(Get-RequiredProp $cloud 'urls' 'assets.ubuntuCloudImage.urls')
    $script:SumsPath = Resolve-RepoPath ([string](Get-RequiredProp $sums 'path' 'assets.ubuntuCloudImage.sha256Sums.path'))
    $script:PinnedSumsSha = ([string](Get-RequiredProp $sums 'sha256' 'assets.ubuntuCloudImage.sha256Sums.sha256')).ToLowerInvariant()
    $script:ExpectedSumsSize = [int64](Get-JsonProp $sums 'sizeBytes' 0)
    $script:SumsUrls = @(Get-RequiredProp $sums 'urls' 'assets.ubuntuCloudImage.sha256Sums.urls')
    $script:ArchivePath = Resolve-RepoPath ([string](Get-RequiredProp $archive 'path' 'assets.qemuImg.archive.path'))
    $script:PinnedArchiveSha = ([string](Get-RequiredProp $archive 'sha256' 'assets.qemuImg.archive.sha256')).ToLowerInvariant()
    $script:ExpectedArchiveSize = [int64](Get-RequiredProp $archive 'sizeBytes' 'assets.qemuImg.archive.sizeBytes')
    $script:ArchiveUrls = @(Get-RequiredProp $archive 'urls' 'assets.qemuImg.archive.urls')
    $script:ExtractDir = Resolve-RepoPath ([string](Get-RequiredProp $qemu 'extractDir' 'assets.qemuImg.extractDir'))
    $exeRelative = ([string](Get-RequiredProp $exe 'relativePath' 'assets.qemuImg.executable.relativePath')) -replace '/', '\'
    $exeRelative = $exeRelative -replace '^\.\\', ''
    if ($exeRelative -match '[\\/]' -or $exeRelative -match '\.\.') {
        throw 'assets.qemuImg.executable.relativePath must be a plain file name.'
    }
    $script:ExeName = $exeRelative
    $script:ExePath = Join-Path $script:ExtractDir $script:ExeName
    $script:ExeVersionPrefix = [string](Get-RequiredProp $exe 'versionPrefix' 'assets.qemuImg.executable.versionPrefix')
    $script:ExeSha = ([string](Get-RequiredProp $exe 'sha256' 'assets.qemuImg.executable.sha256')).ToLowerInvariant()
    $script:ExeSize = [int64](Get-RequiredProp $exe 'sizeBytes' 'assets.qemuImg.executable.sizeBytes')
    $script:BasePath = Resolve-RepoPath ([string](Get-RequiredProp $base 'path' 'assets.baseVhdx.path'))
    $script:VirtualSize = [string](Get-RequiredProp $base 'virtualSize' 'assets.baseVhdx.virtualSize')
    $script:VirtualSizeBytes = [int64](Get-RequiredProp $base 'virtualSizeBytes' 'assets.baseVhdx.virtualSizeBytes')
    $script:MinimumBaseBytes = [int64](Get-RequiredProp $base 'minimumBytes' 'assets.baseVhdx.minimumBytes')
    $script:BasePinnedSha = [string](Get-JsonProp $base 'sha256' '')
    if ($script:BasePinnedSha) {
        if (-not (Test-Sha256Text $script:BasePinnedSha)) {
            throw 'assets.baseVhdx.sha256 must be empty or a 64-character hex digest.'
        }
        $script:BasePinnedSha = $script:BasePinnedSha.ToLowerInvariant()
    }

    $requiredFiles = @(Get-RequiredProp $qemu 'requiredFiles' 'assets.qemuImg.requiredFiles')
    if ($requiredFiles.Count -eq 0) { throw 'assets.qemuImg.requiredFiles must not be empty.' }
    $seenNames = @{}
    foreach ($req in $requiredFiles) {
        $name = [string](Get-RequiredProp $req 'name' 'assets.qemuImg.requiredFiles[].name')
        if ($name -match '[\\/]' -or $name -match '\.\.') {
            throw ("Invalid requiredFiles name (must be a plain file name): {0}" -f $name)
        }
        if ($seenNames.ContainsKey($name)) { throw ("Duplicate requiredFiles entry: {0}" -f $name) }
        $seenNames[$name] = $true
        $sha = ([string](Get-RequiredProp $req 'sha256' 'assets.qemuImg.requiredFiles[].sha256')).ToLowerInvariant()
        if (-not (Test-Sha256Text $sha)) { throw ("Invalid requiredFiles sha256 for {0}" -f $name) }
        [void](Get-RequiredProp $req 'sizeBytes' ("assets.qemuImg.requiredFiles[{0}].sizeBytes" -f $name))
    }
    $script:RequiredFiles = $requiredFiles

    foreach ($pair in @(
            @('assets.ubuntuCloudImage.sha256', $script:PinnedImageSha),
            @('assets.ubuntuCloudImage.sha256Sums.sha256', $script:PinnedSumsSha),
            @('assets.qemuImg.archive.sha256', $script:PinnedArchiveSha),
            @('assets.qemuImg.executable.sha256', $script:ExeSha)
        )) {
        if (-not (Test-Sha256Text ([string]$pair[1]))) {
            throw ("{0} must be a 64-character hex digest." -f $pair[0])
        }
    }
    if ($script:CloudUrls.Count -eq 0) { throw 'assets.ubuntuCloudImage.urls must not be empty.' }
    if ($script:SumsUrls.Count -eq 0) { throw 'assets.ubuntuCloudImage.sha256Sums.urls must not be empty.' }
    if ($script:ArchiveUrls.Count -eq 0) { throw 'assets.qemuImg.archive.urls must not be empty.' }

    $drift = Get-JsonProp $cloud 'drift' $null
    $script:CurrentImageUrls = @(Get-JsonProp $drift 'currentChannelImageUrls' @())

    $script:DownloadCfg = [ordered]@{
        connectTimeoutSeconds = [int](Get-JsonProp $download 'connectTimeoutSeconds' 30)
        readTimeoutSeconds = [int](Get-JsonProp $download 'readTimeoutSeconds' 180)
        maxAttempts = [int](Get-JsonProp $download 'maxAttempts' 3)
        retryDelaySeconds = [int](Get-JsonProp $download 'retryDelaySeconds' 3)
        partSuffix = [string](Get-JsonProp $download 'partSuffix' '.part')
        userAgent = [string](Get-JsonProp $download 'userAgent' 'ctf-arena-asset-fetcher/1.0')
    }
    if ($script:DownloadCfg.maxAttempts -lt 1) { $script:DownloadCfg.maxAttempts = 1 }
    if (-not $script:DownloadCfg.partSuffix) { $script:DownloadCfg.partSuffix = '.part' }
}

# ---------------------------------------------------------------------------
# Download helpers
# ---------------------------------------------------------------------------

function Invoke-AssetDownload {
    param(
        [Parameter(Mandatory = $true)][string]$Uri,
        [Parameter(Mandatory = $true)][string]$Destination,
        [string]$ExpectedSha256 = ''
    )
    $cfg = $script:DownloadCfg
    $part = $Destination + [string]$cfg.partSuffix
    $parent = Split-Path -Parent $Destination
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $lastError = ''
    for ($attempt = 1; $attempt -le [int]$cfg.maxAttempts; $attempt++) {
        try {
            if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
            $request = [System.Net.WebRequest]::Create($Uri)
            if ($request -is [System.Net.HttpWebRequest]) {
                $request.Method = 'GET'
                $request.Timeout = [int]([int]$cfg.connectTimeoutSeconds * 1000)
                $request.ReadWriteTimeout = [int]([int]$cfg.readTimeoutSeconds * 1000)
                $request.UserAgent = [string]$cfg.userAgent
                $request.AllowAutoRedirect = $true
            }
            $response = $request.GetResponse()
            try {
                $stream = $response.GetResponseStream()
                $file = [System.IO.File]::Create($part)
                try {
                    $buffer = New-Object byte[] 1048576
                    while ($true) {
                        $read = $stream.Read($buffer, 0, $buffer.Length)
                        if ($read -le 0) { break }
                        $file.Write($buffer, 0, $read)
                    }
                } finally {
                    $file.Dispose()
                    if ($null -ne $stream) { $stream.Dispose() }
                }
            } finally {
                $response.Close()
            }
            $actual = Get-Sha256 -Path $part
            if ($ExpectedSha256) {
                if ($actual -ne $ExpectedSha256.ToLowerInvariant()) {
                    throw ("sha256 mismatch: expected {0}, got {1}" -f $ExpectedSha256.ToLowerInvariant(), $actual)
                }
            }
            $size = (Get-Item -LiteralPath $part).Length
            Move-VerifiedFile -Source $part -Destination $Destination -ReplaceExisting
            return [ordered]@{
                ok = $true
                uri = $Uri
                destination = $Destination
                sizeBytes = [int64]$size
                sha256 = $actual
                attempts = $attempt
            }
        } catch {
            $lastError = $_.Exception.Message
            if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue }
            if ($attempt -lt [int]$cfg.maxAttempts) {
                Start-Sleep -Seconds ([int]$cfg.retryDelaySeconds)
            }
        }
    }
    throw ("Download failed after {0} attempt(s): {1} ({2})" -f $cfg.maxAttempts, $Uri, $lastError)
}

function Get-FileSummary {
    param([string]$Path)
    $r = [ordered]@{
        path = $Path
        exists = $false
        sizeBytes = $null
        actualSha256 = $null
    }
    if (Test-Path -LiteralPath $Path) {
        $r.exists = $true
        $r.sizeBytes = [int64](Get-Item -LiteralPath $Path).Length
        $r.actualSha256 = Get-Sha256 -Path $Path
    }
    return $r
}

# ---------------------------------------------------------------------------
# Manifest / hash helpers
# ---------------------------------------------------------------------------

function Get-ManifestImageHash {
    param([string]$ManifestPath, [string]$FileName)
    if (-not (Test-Path -LiteralPath $ManifestPath)) { return $null }
    $text = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8
    foreach ($line in ($text -split "`r?`n")) {
        if ($line -match '^([0-9a-fA-F]{64})\s+[* ]?(.+?)\s*$') {
            $candidate = $Matches[2].Trim()
            if ($candidate -eq $FileName) { return $Matches[1].ToLowerInvariant() }
        }
    }
    return $null
}

function Read-ManifestState {
    $state = [ordered]@{
        path = $script:SumsPath
        fileName = 'SHA256SUMS'
        exists = $false
        sizeBytes = $null
        actualSha256 = $null
        expectedSha256 = $script:PinnedSumsSha
        expectedSizeBytes = $script:ExpectedSumsSize
        pinnedOk = $false
        manifestImageSha256 = $null
        imageEntryFound = $false
        ok = $false
        error = $null
    }
    if (-not (Test-Path -LiteralPath $script:SumsPath)) {
        $state.error = 'file not found'
        return $state
    }
    $state.exists = $true
    $state.sizeBytes = [int64](Get-Item -LiteralPath $script:SumsPath).Length
    $state.actualSha256 = Get-Sha256 -Path $script:SumsPath
    $state.pinnedOk = ($state.actualSha256 -eq $script:PinnedSumsSha)
    $entry = Get-ManifestImageHash -ManifestPath $script:SumsPath -FileName $script:ImageName
    if ($entry) {
        $state.manifestImageSha256 = $entry
        $state.imageEntryFound = $true
    } else {
        $state.error = ("manifest does not contain an entry for {0}" -f $script:ImageName)
    }
    return $state
}

# ---------------------------------------------------------------------------
# qemu-img helpers
# ---------------------------------------------------------------------------

function Invoke-QemuCommand {
    param(
        [Parameter(Mandatory = $true)][string]$ExePath,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & $ExePath @Arguments 2>&1
        $code = $LASTEXITCODE
        $text = (($raw | ForEach-Object { "$_" }) -join [Environment]::NewLine)
        return [ordered]@{
            exitCode = $code
            output = $text
            command = ("{0} {1}" -f $ExePath, ($Arguments -join ' '))
        }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Get-QemuImageInfo {
    param([string]$ExePath, [string]$ImagePath)
    $result = [ordered]@{
        ok = $false
        format = $null
        virtualSizeBytes = $null
        virtualSizeText = $null
        error = $null
    }
    if (-not (Test-Path -LiteralPath $ExePath)) {
        $result.error = 'qemu-img executable not found'
        return $result
    }
    if (-not (Test-Path -LiteralPath $ImagePath)) {
        $result.error = 'image not found'
        return $result
    }
    $res = Invoke-QemuCommand -ExePath $ExePath -Arguments @('info', $ImagePath)
    if ($res.exitCode -ne 0) {
        $result.error = ("qemu-img info exited {0}: {1}" -f $res.exitCode, ([string]$res.output).Trim())
        return $result
    }
    foreach ($line in (([string]$res.output) -split "`r?`n")) {
        if ($line -match '^file format:\s*(\S+)') {
            $result.format = $Matches[1]
        } elseif ($line -match '^virtual size:\s*(.+?)\s*\((\d+)\s+bytes\)') {
            $result.virtualSizeText = $Matches[1]
            $result.virtualSizeBytes = [int64]$Matches[2]
        }
    }
    if ($result.format -and $null -ne $result.virtualSizeBytes) {
        $result.ok = $true
    } else {
        $result.error = 'could not parse qemu-img info output'
    }
    return $result
}

function Get-QemuVersionState {
    $state = [ordered]@{
        path = $script:ExePath
        exists = $false
        versionText = $null
        expectedPrefix = $script:ExeVersionPrefix
        versionOk = $false
        error = $null
    }
    if (-not (Test-Path -LiteralPath $script:ExePath)) {
        $state.error = 'qemu-img executable not found'
        return $state
    }
    $state.exists = $true
    $res = Invoke-QemuCommand -ExePath $script:ExePath -Arguments @('--version')
    $text = ([string]$res.output).Trim()
    $state.versionText = $text
    $state.versionOk = ($res.exitCode -eq 0) -and ($text -match [regex]::Escape($script:ExeVersionPrefix))
    if (-not $state.versionOk) {
        $state.error = ("unexpected qemu-img version output (exit {0}): {1}" -f $res.exitCode, $text)
    }
    return $state
}

function Get-QemuFilesState {
    $files = @()
    $allOk = $true
    foreach ($req in @($script:RequiredFiles)) {
        $name = [string](Get-JsonProp $req 'name' '')
        $expectedSha = ([string](Get-JsonProp $req 'sha256' '')).ToLowerInvariant()
        $expectedSize = [int64](Get-JsonProp $req 'sizeBytes' 0)
        $path = Join-Path $script:ExtractDir $name
        $entry = [ordered]@{
            name = $name
            path = $path
            exists = $false
            expectedSizeBytes = $expectedSize
            expectedSha256 = $expectedSha
            actualSizeBytes = $null
            actualSha256 = $null
            ok = $false
        }
        if (Test-Path -LiteralPath $path) {
            $entry.exists = $true
            $entry.actualSizeBytes = [int64](Get-Item -LiteralPath $path).Length
            $entry.actualSha256 = Get-Sha256 -Path $path
            $entry.ok = ($entry.actualSizeBytes -eq $expectedSize) -and ($entry.actualSha256 -eq $expectedSha)
        }
        if (-not $entry.ok) { $allOk = $false }
        $files = @($files) + @($entry)
    }
    return [ordered]@{ allOk = $allOk; files = @($files) }
}

function Expand-QemuArchive {
    param([switch]$AllowReplace)
    if (-not (Test-Path -LiteralPath $script:ExtractDir)) {
        New-Item -ItemType Directory -Path $script:ExtractDir -Force | Out-Null
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction Stop
    # Use the same parent as the destination directory for safe same-volume moves.
    $extractRoot = Split-Path -Parent $script:ExtractDir
    $tempDir = Join-Path $extractRoot ('.qemu-extract-' + [guid]::NewGuid().ToString('N'))
    try {
        [System.IO.Compression.ZipFile]::ExtractToDirectory($script:ArchivePath, $tempDir)
        foreach ($req in @($script:RequiredFiles)) {
            $name = [string](Get-JsonProp $req 'name' '')
            $expectedSha = ([string](Get-JsonProp $req 'sha256' '')).ToLowerInvariant()
            $src = Join-Path $tempDir $name
            if (-not (Test-Path -LiteralPath $src)) {
                throw ("archive does not contain {0}" -f $name)
            }
            $srcHash = Get-Sha256 -Path $src
            if ($srcHash -ne $expectedSha) {
                throw ("extracted file {0} failed verification: expected {1}, got {2}" -f $name, $expectedSha, $srcHash)
            }
        }
        foreach ($req in @($script:RequiredFiles)) {
            $name = [string](Get-JsonProp $req 'name' '')
            $expectedSha = ([string](Get-JsonProp $req 'sha256' '')).ToLowerInvariant()
            $src = Join-Path $tempDir $name
            $target = Join-Path $script:ExtractDir $name
            if (Test-Path -LiteralPath $target) {
                $existingHash = Get-Sha256 -Path $target
                if ($existingHash -eq $expectedSha) { continue }
                if (-not $AllowReplace) {
                    throw ("refusing to overwrite existing file {0}; pass -Force to replace it from the verified archive" -f $name)
                }
                Move-VerifiedFile -Source $src -Destination $target -ReplaceExisting
            } else {
                Move-VerifiedFile -Source $src -Destination $target
            }
        }
    } finally {
        if (Test-Path -LiteralPath $tempDir) {
            Remove-Item -LiteralPath $tempDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

function Get-BaseVhdxState {
    $state = [ordered]@{
        path = $script:BasePath
        exists = $false
        sizeBytes = $null
        minimumBytes = $script:MinimumBaseBytes
        expectedVirtualSize = $script:VirtualSize
        expectedVirtualSizeBytes = $script:VirtualSizeBytes
        virtualSizeBytes = $null
        format = $null
        sha256 = $null
        expectedSha256 = $script:BasePinnedSha
        hashChecked = $false
        hashOk = $null
        ok = $false
        error = $null
    }
    if (-not (Test-Path -LiteralPath $script:BasePath)) {
        $state.error = 'file not found'
        return $state
    }
    $state.exists = $true
    $state.sizeBytes = [int64](Get-Item -LiteralPath $script:BasePath).Length
    $problems = @()
    if ($state.sizeBytes -lt $script:MinimumBaseBytes) {
        $problems += ("file size {0} bytes is below the minimum {1} bytes" -f $state.sizeBytes, $script:MinimumBaseBytes)
    }
    $info = Get-QemuImageInfo -ExePath $script:ExePath -ImagePath $script:BasePath
    if ($info.ok) {
        $state.format = $info.format
        $state.virtualSizeBytes = $info.virtualSizeBytes
        if ($info.format -ne 'vhdx') {
            $problems += ("format is {0}, expected vhdx" -f $info.format)
        }
        if ([int64]$info.virtualSizeBytes -ne $script:VirtualSizeBytes) {
            $problems += ("virtual size is {0} bytes, expected {1} bytes" -f $info.virtualSizeBytes, $script:VirtualSizeBytes)
        }
    } else {
        $problems += ("qemu-img info failed: {0}" -f $info.error)
    }
    if ($script:BasePinnedSha) {
        $state.hashChecked = $true
        $state.sha256 = Get-Sha256 -Path $script:BasePath
        $state.hashOk = ($state.sha256 -eq $script:BasePinnedSha)
        if (-not $state.hashOk) {
            $problems += ("sha256 mismatch: expected {0}, got {1}" -f $script:BasePinnedSha, $state.sha256)
        }
    }
    $state.ok = ($problems.Count -eq 0)
    if (-not $state.ok) { $state.error = ($problems -join '; ') }
    return $state
}

function Build-BaseVhdx {
    $imagesDir = Split-Path -Parent $script:BasePath
    if (-not (Test-Path -LiteralPath $imagesDir)) {
        New-Item -ItemType Directory -Path $imagesDir -Force | Out-Null
    }
    $guid = [guid]::NewGuid().ToString('N')
    $work = Join-Path $imagesDir ('.asset-build-' + $guid + '.qcow2')
    $tmp = $script:BasePath + '.part'
    try {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force }
        Copy-Item -LiteralPath $script:ImagePath -Destination $work -Force
        $resize = Invoke-QemuCommand -ExePath $script:ExePath -Arguments @('resize', $work, $script:VirtualSize)
        if ([int]$resize.exitCode -ne 0) {
            throw ("qemu-img resize exited {0}: {1}" -f $resize.exitCode, ([string]$resize.output).Trim())
        }
        $convert = Invoke-QemuCommand -ExePath $script:ExePath -Arguments @('convert', '-f', 'qcow2', '-O', 'vhdx', '-o', 'subformat=dynamic', $work, $tmp)
        if ([int]$convert.exitCode -ne 0) {
            throw ("qemu-img convert exited {0}: {1}" -f $convert.exitCode, ([string]$convert.output).Trim())
        }
        $info = Get-QemuImageInfo -ExePath $script:ExePath -ImagePath $tmp
        if (-not $info.ok -or $info.format -ne 'vhdx' -or [int64]$info.virtualSizeBytes -ne $script:VirtualSizeBytes) {
            throw ("rebuilt VHDX failed validation: format={0}, virtualSize={1}" -f $info.format, $info.virtualSizeBytes)
        }
        $tmpSize = [int64](Get-Item -LiteralPath $tmp).Length
        if ($tmpSize -lt $script:MinimumBaseBytes) {
            throw ("rebuilt VHDX is too small: {0} bytes" -f $tmpSize)
        }
        Move-VerifiedFile -Source $tmp -Destination $script:BasePath -ReplaceExisting
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
        if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Force -ErrorAction SilentlyContinue }
    }
}

# ---------------------------------------------------------------------------
# Verification-only mode
# ---------------------------------------------------------------------------

function Invoke-VerifyMode {
    # 1) SHA256SUMS + image hash relationship.
    $sumsState = Read-ManifestState
    $expectedImageSha = $script:PinnedImageSha
    $manifestDrift = $false
    if (-not $sumsState.exists) {
        Add-AssetFailure ("SHA256SUMS is missing: {0}" -f $script:SumsPath)
    } elseif ($sumsState.pinnedOk) {
        if (-not $sumsState.imageEntryFound) {
            Add-AssetFailure ("SHA256SUMS has no entry for {0}" -f $script:ImageName)
        } elseif ($sumsState.manifestImageSha256 -ne $script:PinnedImageSha) {
            if ($script:SkipHashUpdateMode) {
                $expectedImageSha = $sumsState.manifestImageSha256
                $manifestDrift = $true
                Add-AssetWarning ("SHA256SUMS image hash differs from the pinned config hash; accepting the manifest hash because -SkipHashUpdate was given.")
            } else {
                Add-AssetFailure ("Hash drift: SHA256SUMS lists {0} for {1}, config pins {2}. Re-pin the config or pass -SkipHashUpdate explicitly." -f $sumsState.manifestImageSha256, $script:ImageName, $script:PinnedImageSha)
            }
        }
    } else {
        if ($script:SkipHashUpdateMode -and $sumsState.imageEntryFound) {
            $expectedImageSha = $sumsState.manifestImageSha256
            $manifestDrift = $true
            Add-AssetWarning ("SHA256SUMS hash differs from the pinned manifest hash; accepting the same-origin manifest because -SkipHashUpdate was given.")
        } else {
            Add-AssetFailure ("SHA256SUMS hash mismatch: expected {0}, got {1}" -f $script:PinnedSumsSha, $sumsState.actualSha256)
        }
    }
    $sumsState.ok = ($sumsState.exists -and (($sumsState.pinnedOk) -or ($script:SkipHashUpdateMode -and $sumsState.imageEntryFound)))

    $imageState = [ordered]@{
        path = $script:ImagePath
        name = $script:ImageName
        exists = $false
        sizeBytes = $null
        expectedSizeBytes = $script:ExpectedImageSize
        actualSha256 = $null
        expectedSha256 = $expectedImageSha
        pinnedSha256 = $script:PinnedImageSha
        matchesPinned = $false
        hashSource = 'config-pin'
        ok = $false
        error = $null
    }
    if (Test-Path -LiteralPath $script:ImagePath) {
        $imageState.exists = $true
        $imageState.sizeBytes = [int64](Get-Item -LiteralPath $script:ImagePath).Length
        $imageState.actualSha256 = Get-Sha256 -Path $script:ImagePath
        $imageState.matchesPinned = ($imageState.actualSha256 -eq $script:PinnedImageSha)
        if ($manifestDrift) { $imageState.hashSource = 'same-origin-sha256sums' }
        $imageState.ok = ($imageState.actualSha256 -eq $script:PinnedImageSha) -or ($imageState.actualSha256 -eq $expectedImageSha)
        if (-not $imageState.ok) {
            $imageState.error = ("sha256 mismatch: expected {0}, got {1}" -f $expectedImageSha, $imageState.actualSha256)
            Add-AssetFailure ("Cloud image hash mismatch: {0}" -f $imageState.error)
        } elseif ($manifestDrift) {
            $script:Drift.detected = $true
            $script:Drift.details = @($script:Drift.details) + @("cloud image verified against a same-origin SHA256SUMS hash, not the pinned config hash")
        }
    } else {
        $imageState.error = 'file not found'
        Add-AssetFailure ("Cloud image is missing: {0}" -f $script:ImagePath)
    }

    $archiveState = Get-FileSummary -Path $script:ArchivePath
    $archiveState['expectedSha256'] = $script:PinnedArchiveSha
    $archiveState['expectedSizeBytes'] = $script:ExpectedArchiveSize
    $archiveState['ok'] = ($archiveState.exists -and $archiveState.actualSha256 -eq $script:PinnedArchiveSha)
    if (-not $archiveState.exists) {
        Add-AssetFailure ("qemu-img archive is missing: {0}" -f $script:ArchivePath)
    } elseif (-not $archiveState.ok) {
        Add-AssetFailure ("qemu-img archive hash mismatch: expected {0}, got {1}" -f $script:PinnedArchiveSha, $archiveState.actualSha256)
    }

    $fileState = Get-QemuFilesState
    $exeHashEntry = $null
    foreach ($f in @($fileState.files)) {
        if ($f.name -eq $script:ExeName) { $exeHashEntry = $f }
    }
    if (-not $fileState.allOk) {
        foreach ($f in @($fileState.files)) {
            if (-not $f.ok) {
                if (-not $f.exists) {
                    Add-AssetFailure ("qemu-img file is missing: {0}" -f $f.path)
                } else {
                    Add-AssetFailure ("qemu-img file failed verification: {0} (expected {1}, got {2})" -f $f.name, $f.expectedSha256, $f.actualSha256)
                }
            }
        }
    }
    $versionState = Get-QemuVersionState
    if (-not $versionState.versionOk) {
        Add-AssetFailure ("qemu-img runtime check failed: {0}" -f $versionState.error)
    }

    $fileStateForReport = [ordered]@{
        allOk = $fileState.allOk
        executable = $versionState
        files = @($fileState.files)
    }
    if ($null -ne $exeHashEntry -and (-not $exeHashEntry.ok)) {
        $fileStateForReport.allOk = $false
    }
    $fileStateForReport['ok'] = ($fileState.allOk -and $versionState.versionOk)

    $baseState = Get-BaseVhdxState
    if (-not $baseState.ok) {
        if ($baseState.exists) {
            Add-AssetFailure ("Base VHDX failed verification: {0}" -f $baseState.error)
        } else {
            Add-AssetFailure ("Base VHDX is missing: {0} (run without -VerifyOnly, or run -Phase Assets, to build it)" -f $script:BasePath)
        }
    }

    $script:AssetsInfo['sha256Sums'] = $sumsState
    $script:AssetsInfo['cloudImage'] = $imageState
    $script:AssetsInfo['qemuArchive'] = $archiveState
    $script:AssetsInfo['qemuExecutable'] = $fileStateForReport
    $script:AssetsInfo['baseVhdx'] = $baseState
    Add-AssetAction -Name 'assets' -Action 'verify' -Status $(if ($script:Failures.Count -eq 0) { 'ok' } else { 'failed' }) -Message 'verify local assets without downloading or modifying anything'
}

# ---------------------------------------------------------------------------
# Prepare mode
# ---------------------------------------------------------------------------

function Get-LocalOrDownloadedSums {
    $state = Read-ManifestState
    $needsManifest = $false
    if (-not $state.exists) {
        $needsManifest = $true
    } elseif ($state.pinnedOk) {
        # Good pinned manifest.
    } elseif ($script:SkipHashUpdateMode -and $state.imageEntryFound) {
        Add-AssetWarning ("Local SHA256SUMS hash differs from the pinned manifest hash; trusting the existing same-origin manifest because -SkipHashUpdate was given.")
    } elseif ($script:ForceMode -and -not $script:OfflineMode) {
        $needsManifest = $true
    } else {
        Stop-Asset ("Local SHA256SUMS hash mismatch: expected {0}, got {1}. Not overwriting it. Use -Force (online) to re-fetch the pinned manifest, or pass -SkipHashUpdate to trust the existing same-origin manifest." -f $script:PinnedSumsSha, $state.actualSha256)
    }
    if ($needsManifest) {
        if ($script:OfflineMode) {
            Stop-Asset ("SHA256SUMS is missing or invalid and -Offline forbids downloading it: {0}" -f $script:SumsPath)
        }
        $errors = @()
        $downloaded = $null
        foreach ($uri in @($script:SumsUrls)) {
            try {
                $downloaded = Invoke-AssetDownload -Uri $uri -Destination $script:SumsPath -ExpectedSha256 $script:PinnedSumsSha
                break
            } catch {
                $errors = @($errors) + @($_.Exception.Message)
            }
        }
        if ($null -eq $downloaded) {
            Stop-Asset ("Could not download the pinned SHA256SUMS. Errors: {0}" -f ($errors -join ' | '))
        }
        Add-AssetAction -Name 'sha256Sums' -Action 'download' -Status 'ok' -Message ("downloaded and verified SHA256SUMS from {0}" -f $downloaded.uri) -Path $script:SumsPath
        $state = Read-ManifestState
    }
    if (-not $state.exists) { Stop-Asset ("SHA256SUMS is missing: {0}" -f $script:SumsPath) }
    if (-not $state.imageEntryFound) {
        Stop-Asset ("SHA256SUMS has no entry for {0}" -f $script:ImageName)
    }
    return $state
}

function Get-ExpectedImageSha {
    param($SumsState)
    if ($SumsState.pinnedOk) {
        if ($SumsState.manifestImageSha256 -eq $script:PinnedImageSha) { return $script:PinnedImageSha }
        if ($script:SkipHashUpdateMode) {
            Add-AssetWarning ("Hash drift: SHA256SUMS lists {0} for {1}, config pins {2}; accepting the manifest hash because -SkipHashUpdate was given." -f $SumsState.manifestImageSha256, $script:ImageName, $script:PinnedImageSha)
            $script:Drift.detected = $true
            $script:Drift.details = @($script:Drift.details) + @("manifest image hash {0} differs from pinned {1}" -f $SumsState.manifestImageSha256, $script:PinnedImageSha)
            return $SumsState.manifestImageSha256
        }
        Stop-Asset ("Hash drift: SHA256SUMS lists {0} for {1}, config pins {2}. Re-pin the config or pass -SkipHashUpdate explicitly." -f $SumsState.manifestImageSha256, $script:ImageName, $script:PinnedImageSha)
    }
    if ($script:SkipHashUpdateMode) { return $SumsState.manifestImageSha256 }
    Stop-Asset ("SHA256SUMS hash mismatch: expected {0}, got {1}" -f $script:PinnedSumsSha, $SumsState.actualSha256)
}

function Ensure-CloudImage {
    param([string]$ExpectedImageSha)
    $summary = Get-FileSummary -Path $script:ImagePath
    $ok = $false
    $replace = $false
    $downloaded = $null
    $drifted = ($ExpectedImageSha -ne $script:PinnedImageSha)
    if ($summary.exists) {
        if ($summary.actualSha256 -eq $script:PinnedImageSha) {
            $ok = $true
        } elseif ($summary.actualSha256 -eq $ExpectedImageSha) {
            $ok = $true
            $drifted = $true
        } elseif ($script:ForceMode -and -not $script:OfflineMode) {
            $replace = $true
        } else {
            Stop-Asset ("Existing cloud image failed verification: expected {0}, got {1}. Refusing to overwrite it. Pass -Force (online) to re-download and replace it after verification." -f $ExpectedImageSha, $summary.actualSha256)
        }
    } else {
        $replace = $true
        if ($script:OfflineMode) {
            Stop-Asset ("Cloud image is missing and -Offline forbids downloading it: {0}" -f $script:ImagePath)
        }
    }
    if ($replace) {
        $urls = @($script:CloudUrls)
        if ($script:SkipHashUpdateMode -and $drifted -and $script:CurrentImageUrls.Count -gt 0) {
            $urls = @($urls) + @($script:CurrentImageUrls)
        }
        $errors = @()
        $downloaded = $null
        foreach ($uri in $urls) {
            try {
                $downloaded = Invoke-AssetDownload -Uri $uri -Destination $script:ImagePath -ExpectedSha256 $ExpectedImageSha
                break
            } catch {
                $errors = @($errors) + @($_.Exception.Message)
            }
        }
        if ($null -eq $downloaded) {
            Stop-Asset ("Could not download the Ubuntu cloud image. Tried {0} URL(s). Errors: {1}" -f @($urls).Count, ($errors -join ' | '))
        }
        Add-AssetAction -Name 'cloudImage' -Action 'download' -Status 'ok' -Message ("downloaded and verified {0}" -f $script:ImageName) -Path $script:ImagePath
        $summary = Get-FileSummary -Path $script:ImagePath
        $ok = ($summary.actualSha256 -eq $ExpectedImageSha) -or ($summary.actualSha256 -eq $script:PinnedImageSha)
    }
    if (-not $ok) {
        Stop-Asset ("Cloud image verification failed: {0}" -f $script:ImagePath)
    }
    if ($summary.actualSha256 -eq $script:PinnedImageSha -and $ExpectedImageSha -ne $script:PinnedImageSha) {
        $drifted = $false
    }
    $sourceUrl = ''
    if ($null -ne $downloaded) { $sourceUrl = [string]$downloaded.uri }
    $state = [ordered]@{
        path = $script:ImagePath
        name = $script:ImageName
        exists = $true
        sizeBytes = $summary.sizeBytes
        expectedSizeBytes = $script:ExpectedImageSize
        actualSha256 = $summary.actualSha256
        expectedSha256 = $ExpectedImageSha
        pinnedSha256 = $script:PinnedImageSha
        matchesPinned = ($summary.actualSha256 -eq $script:PinnedImageSha)
        hashSource = $(if ($drifted) { 'same-origin-sha256sums' } else { 'config-pin' })
        sourceUrl = $sourceUrl
        ok = $true
        error = $null
    }
    if ($drifted) {
        $script:Drift.detected = $true
        $script:Drift.details = @($script:Drift.details) + @("cloud image verified against a same-origin SHA256SUMS hash, not the pinned config hash")
        Add-AssetWarning ("Cloud image was verified against a same-origin SHA256SUMS hash, not the pinned config hash (-SkipHashUpdate).")
    }
    return $state
}

function Ensure-QemuArchive {
    $summary = Get-FileSummary -Path $script:ArchivePath
    $replace = $false
    if ($summary.exists) {
        if ($summary.actualSha256 -eq $script:PinnedArchiveSha) {
            $summary['expectedSha256'] = $script:PinnedArchiveSha
            $summary['expectedSizeBytes'] = $script:ExpectedArchiveSize
            $summary['ok'] = $true
            return $summary
        }
        if ($script:ForceMode -and -not $script:OfflineMode) {
            $replace = $true
        } else {
            Stop-Asset ("Existing qemu-img archive failed verification: expected {0}, got {1}. Refusing to overwrite it. Pass -Force (online) to re-download and replace it." -f $script:PinnedArchiveSha, $summary.actualSha256)
        }
    } else {
        $replace = $true
        if ($script:OfflineMode) {
            Stop-Asset ("qemu-img archive is missing and -Offline forbids downloading it: {0}" -f $script:ArchivePath)
        }
    }
    if ($replace) {
        $errors = @()
        $downloaded = $null
        foreach ($uri in @($script:ArchiveUrls)) {
            try {
                $downloaded = Invoke-AssetDownload -Uri $uri -Destination $script:ArchivePath -ExpectedSha256 $script:PinnedArchiveSha
                break
            } catch {
                $errors = @($errors) + @($_.Exception.Message)
            }
        }
        if ($null -eq $downloaded) {
            Stop-Asset ("Could not download the qemu-img archive. Errors: {0}" -f ($errors -join ' | '))
        }
        Add-AssetAction -Name 'qemuArchive' -Action 'download' -Status 'ok' -Message ("downloaded and verified {0}" -f (Split-Path -Leaf $script:ArchivePath)) -Path $script:ArchivePath
        $summary = Get-FileSummary -Path $script:ArchivePath
    }
    $summary['expectedSha256'] = $script:PinnedArchiveSha
    $summary['expectedSizeBytes'] = $script:ExpectedArchiveSize
    $summary['ok'] = ($summary.exists -and $summary.actualSha256 -eq $script:PinnedArchiveSha)
    if (-not $summary.ok) { Stop-Asset ("qemu-img archive verification failed: {0}" -f $script:ArchivePath) }
    return $summary
}

function Ensure-QemuExtraction {
    $fileState = Get-QemuFilesState
    $badExisting = @()
    foreach ($f in @($fileState.files)) {
        if ($f.exists -and -not $f.ok) { $badExisting = @($badExisting) + @($f.name) }
    }
    if ($fileState.allOk) {
        Add-AssetAction -Name 'qemuImg' -Action 'extract' -Status 'skipped' -Message 'qemu-img files are already present and verified' -Path $script:ExtractDir
    } else {
        if ($badExisting.Count -gt 0 -and -not $script:ForceMode) {
            Stop-Asset ("Existing qemu-img file(s) failed verification: {0}. Refusing to overwrite them. Pass -Force to replace them from the verified archive, or remove them manually." -f ($badExisting -join ', '))
        }
        try {
            Expand-QemuArchive -AllowReplace:$script:ForceMode
        } catch {
            Stop-Asset ("Could not extract qemu-img from the verified archive: {0}" -f $_.Exception.Message)
        }
        $fileState = Get-QemuFilesState
        if (-not $fileState.allOk) {
            $stillBad = @()
            foreach ($f in @($fileState.files)) { if (-not $f.ok) { $stillBad = @($stillBad) + @($f.name) } }
            Stop-Asset ("qemu-img extraction did not produce all verified files: {0}" -f ($stillBad -join ', '))
        }
        Add-AssetAction -Name 'qemuImg' -Action 'extract' -Status 'ok' -Message 'extracted qemu-img files only into the dedicated tool directory and verified every hash' -Path $script:ExtractDir
    }
    $versionState = Get-QemuVersionState
    if (-not $versionState.versionOk) {
        Stop-Asset ("qemu-img runtime check failed after extraction: {0}" -f $versionState.error)
    }
    return [ordered]@{
        allOk = $fileState.allOk
        executable = $versionState
        files = @($fileState.files)
        ok = ($fileState.allOk -and $versionState.versionOk)
    }
}

function Ensure-BaseVhdx {
    $state = Get-BaseVhdxState
    $rebuild = $false
    if (-not $state.exists) {
        $rebuild = $true
    } elseif (-not $state.ok) {
        if (-not $script:ForceMode) {
            Stop-Asset ("Existing base VHDX failed verification: {0}. Refusing to overwrite it. Pass -Force to rebuild it from the verified qcow2." -f $state.error)
        }
        $rebuild = $true
    } elseif ($script:ForceMode) {
        $rebuild = $true
    }
    if ($rebuild) {
        Add-AssetAction -Name 'baseVhdx' -Action 'convert' -Status 'started' -Message ("building {0} (8 GiB virtual) from the verified qcow2" -f (Split-Path -Leaf $script:BasePath)) -Path $script:BasePath
        try {
            Build-BaseVhdx
        } catch {
            Stop-Asset ("Base VHDX build failed: {0}" -f $_.Exception.Message)
        }
        $state = Get-BaseVhdxState
        if (-not $state.ok) {
            Stop-Asset ("Rebuilt base VHDX failed verification: {0}" -f $state.error)
        }
        Add-AssetAction -Name 'baseVhdx' -Action 'convert' -Status 'ok' -Message 'rebuilt and verified base VHDX' -Path $script:BasePath
    } else {
        Add-AssetAction -Name 'baseVhdx' -Action 'convert' -Status 'skipped' -Message 'existing base VHDX verified; not rebuilt' -Path $script:BasePath
    }
    return $state
}

function Invoke-PrepareMode {
    $sumsState = Get-LocalOrDownloadedSums
    if ($sumsState.pinnedOk) {
        Add-AssetAction -Name 'sha256Sums' -Action 'verify' -Status 'ok' -Message 'SHA256SUMS matches the pinned manifest hash' -Path $script:SumsPath
    }
    $expectedImageSha = Get-ExpectedImageSha -SumsState $sumsState
    $sumsState['ok'] = ($sumsState.pinnedOk) -or $script:SkipHashUpdateMode
    $script:AssetsInfo['sha256Sums'] = $sumsState

    $imageState = Ensure-CloudImage -ExpectedImageSha $expectedImageSha
    $script:AssetsInfo['cloudImage'] = $imageState

    $archiveState = Ensure-QemuArchive
    $script:AssetsInfo['qemuArchive'] = $archiveState

    $fileState = Ensure-QemuExtraction
    $script:AssetsInfo['qemuExecutable'] = $fileState

    $baseState = Ensure-BaseVhdx
    $script:AssetsInfo['baseVhdx'] = $baseState
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

$script:VerifyMode = [bool]$VerifyOnly
$script:OfflineMode = [bool]$Offline
$script:ForceMode = [bool]$Force
$script:SkipHashUpdateMode = [bool]$SkipHashUpdate
$exitCode = 0
$status = 'ok'
$summary = ''
$reportPathFull = ''

try {
    Initialize-AssetConfig
    if ($script:VerifyMode -and $script:ForceMode) {
        Add-AssetWarning '-Force has no effect with -VerifyOnly; nothing will be modified.'
    }
    if ($script:VerifyMode) {
        Invoke-VerifyMode
        if ($script:Failures.Count -gt 0) {
            $status = 'failed'
            $exitCode = 2
            $summary = ("Asset verification failed with {0} problem(s)." -f @($script:Failures).Count)
        } else {
            $summary = 'All assets verified; nothing was downloaded, extracted, rebuilt or modified.'
        }
    } else {
        Invoke-PrepareMode
        if ($script:Failures.Count -gt 0) {
            $status = 'failed'
            $exitCode = 2
            $summary = ("Asset preparation failed with {0} problem(s)." -f @($script:Failures).Count)
        } else {
            $summary = 'All assets verified and prepared.'
        }
    }
} catch {
    $message = $_.Exception.Message
    if ($message.StartsWith($script:FailMarker)) {
        $message = $message.Substring($script:FailMarker.Length)
        $status = 'failed'
        $exitCode = 2
        if (-not $summary) { $summary = $message }
    } else {
        Add-AssetFailure -Message $message
        $status = 'error'
        $exitCode = 1
        $summary = $message
    }
}

if (@($script:Failures).Count -gt 0 -and $exitCode -eq 0) {
    $status = 'failed'
    $exitCode = 2
    $summary = ("Asset operation failed with {0} problem(s)." -f @($script:Failures).Count)
}

$report = [ordered]@{
    schemaVersion = 1
    tool = 'ctf-arena-assets'
    mode = $(if ($script:VerifyMode) { 'verifyOnly' } else { 'prepare' })
    offline = [bool]$script:OfflineMode
    force = [bool]$script:ForceMode
    skipHashUpdate = [bool]$script:SkipHashUpdateMode
    generatedAt = (Get-Date).ToString('o')
    configPath = $script:ConfigFull
    repoRoot = $script:RepoRoot
    status = $status
    exitCode = $exitCode
    summary = $summary
    assets = $script:AssetsInfo
    actions = @($script:Actions)
    warnings = @($script:Warnings)
    failures = @($script:Failures)
    drift = $script:Drift
    reportPath = $null
}

if ($ReportPath) {
    try {
        $reportPathFull = Resolve-RepoPath -Path $ReportPath
        $parent = Split-Path -Parent $reportPathFull
        if ($parent -and -not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        $report['reportPath'] = $reportPathFull
        $jsonText = $report | ConvertTo-Json -Depth 12
        [System.IO.File]::WriteAllText($reportPathFull, $jsonText + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding($false)))
    } catch {
        Add-AssetFailure -Message ("Could not write report {0}: {1}" -f $ReportPath, $_.Exception.Message)
        $report['failures'] = @($script:Failures)
        $report['status'] = 'error'
        $report['exitCode'] = 1
        $report['summary'] = ("Report write failed after asset operation: {0}" -f $_.Exception.Message)
        $exitCode = 1
        $status = 'error'
    }
}

if ($script:JsonMode) {
    Write-Output ($report | ConvertTo-Json -Depth 12)
    exit $exitCode
}

Write-Host ''
Write-Host '=== CTF Arena assets ===' -ForegroundColor Cyan
Write-Host ("Mode     : {0}{1}" -f $report.mode, $(if ($report.offline) { ' (offline)' } else { '' }))
Write-Host ("Config   : {0}" -f $report.configPath)
Write-Host ("Status   : {0}" -f $report.status)
Write-Host ''
if ($script:AssetsInfo.Contains('sha256Sums')) {
    $s = $script:AssetsInfo['sha256Sums']
    $color = if ($s.ok) { 'Green' } else { 'Red' }
    Write-Host ("[{0}] SHA256SUMS  {1}" -f $(if ($s.ok) { 'ok' } else { 'FAIL' }), $s.path) -ForegroundColor $color
}
if ($script:AssetsInfo.Contains('cloudImage')) {
    $i = $script:AssetsInfo['cloudImage']
    $color = if ($i.ok) { 'Green' } else { 'Red' }
    Write-Host ("[{0}] cloud image {1}  sha256={2}" -f $(if ($i.ok) { 'ok' } else { 'FAIL' }), $i.name, $i.actualSha256) -ForegroundColor $color
}
if ($script:AssetsInfo.Contains('qemuArchive')) {
    $a = $script:AssetsInfo['qemuArchive']
    $color = if ($a.ok) { 'Green' } else { 'Red' }
    Write-Host ("[{0}] qemu archive  sha256={1}" -f $(if ($a.ok) { 'ok' } else { 'FAIL' }), $a.actualSha256) -ForegroundColor $color
}
if ($script:AssetsInfo.Contains('qemuExecutable')) {
    $q = $script:AssetsInfo['qemuExecutable']
    $color = if ($q.ok) { 'Green' } else { 'Red' }
    Write-Host ("[{0}] qemu-img.exe  version={1}" -f $(if ($q.ok) { 'ok' } else { 'FAIL' }), $q.executable.versionText) -ForegroundColor $color
}
if ($script:AssetsInfo.Contains('baseVhdx')) {
    $b = $script:AssetsInfo['baseVhdx']
    $color = if ($b.ok) { 'Green' } else { 'Red' }
    Write-Host ("[{0}] base VHDX  {1} bytes, virtual={2} bytes, format={3}" -f $(if ($b.ok) { 'ok' } else { 'FAIL' }), $b.sizeBytes, $b.virtualSizeBytes, $b.format) -ForegroundColor $color
}
Write-Host ''
foreach ($action in @($script:Actions)) {
    Write-Host ("  [{0}] {1}: {2}" -f $action.status, $action.action, $action.message)
}
if (@($script:Warnings).Count -gt 0) {
    Write-Host ''
    Write-Host 'Warnings:' -ForegroundColor Yellow
    foreach ($w in @($script:Warnings)) { Write-Host ("  - {0}" -f $w) -ForegroundColor Yellow }
}
if (@($script:Failures).Count -gt 0) {
    Write-Host ''
    Write-Host 'Failures:' -ForegroundColor Red
    foreach ($f in @($script:Failures)) { Write-Host ("  - {0}" -f $f) -ForegroundColor Red }
}
Write-Host ''
Write-Host ("Result   : {0} - {1}" -f $report.status.ToUpperInvariant(), $report.summary) -ForegroundColor $(if ($exitCode -eq 0) { 'Green' } else { 'Red' })
if ($report.reportPath) { Write-Host ("Report   : {0}" -f $report.reportPath) }
exit $exitCode
