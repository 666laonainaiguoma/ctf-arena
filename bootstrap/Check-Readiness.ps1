<#
.SYNOPSIS
    Reports whether this Windows host is ready for the CTF Arena Hyper-V lab.
.DESCRIPTION
    Safe to run without administrator rights. Writes artifacts/readiness.json and
    prints a short pass/fail summary.

    Hyper-V is the hard requirement for the lab. WSL is optional (it was only
    planned for admin-side tooling; the lab VMs run on Hyper-V). Therefore the
    default run succeeds when Hyper-V is ready even if WSL is not installed.
    Pass -RequireWsl to keep the old semantics (both Hyper-V and WSL required).

    Exit codes: 0 = labReady; 2 = a required component is not ready.
.PARAMETER OutputPath
    Report path. Default: artifacts/readiness.json under the repository root.
.PARAMETER RequireWsl
    Also require a usable WSL runtime and at least one distribution. Exit code 2
    is returned if WSL is not ready, even when Hyper-V is ready.
#>
[CmdletBinding()]
param(
    [string]$OutputPath,
    [switch]$RequireWsl
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'SilentlyContinue'

$projectRoot = Split-Path -Parent $PSScriptRoot
if (-not $OutputPath) {
    $OutputPath = Join-Path $projectRoot 'artifacts\readiness.json'
}
New-Item -ItemType Directory -Path (Split-Path -Parent $OutputPath) -Force | Out-Null

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

$cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$build = 0
[void][int]::TryParse([string]$cv.CurrentBuild, [ref]$build)
$osCaption = if ($build -ge 22000) { 'Windows 11' } else { 'Windows 10' }
$edition = [string]$cv.EditionID
$displayVersion = [string]$cv.DisplayVersion

$ramGb = $null
$cpuName = $null
$logicalCpus = [Environment]::ProcessorCount
try {
    $cs = Get-CimInstance Win32_ComputerSystem -ErrorAction Stop
    $ramGb = [math]::Round($cs.TotalPhysicalMemory / 1GB, 2)
    $cpu = Get-CimInstance Win32_Processor -ErrorAction Stop | Select-Object -First 1
    $cpuName = $cpu.Name
    $logicalCpus = $cpu.NumberOfLogicalProcessors
} catch { }

$serviceStates = [ordered]@{}
foreach ($name in @('vmms', 'vmcompute', 'hvhost', 'WslService', 'LxssManager')) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($svc) { $serviceStates[$name] = $svc.Status.ToString() } else { $serviceStates[$name] = 'Missing' }
}

$featureStates = [ordered]@{}
$featureNames = @(
    'Microsoft-Hyper-V',
    'Microsoft-Windows-Subsystem-Linux',
    'VirtualMachinePlatform',
    'HypervisorPlatform'
)
if ($isAdmin) {
    foreach ($name in $featureNames) {
        try {
            $f = Get-WindowsOptionalFeature -Online -FeatureName $name -ErrorAction Stop
            $featureStates[$name] = $f.State.ToString()
        } catch {
            $featureStates[$name] = 'QueryFailed'
        }
    }
} else {
    foreach ($name in $featureNames) { $featureStates[$name] = 'UnknownNonAdmin' }
}

$hypervCmdlets = [ordered]@{}
foreach ($cmd in @('Get-VM', 'New-VM', 'New-VMSwitch', 'New-VHD')) {
    $c = Get-Command $cmd -ErrorAction SilentlyContinue
    $hypervCmdlets[$cmd] = [bool]$c
}

$wslVersionOk = $false
$wslVersionText = ''
$wslDistros = @()
try {
    $env:WSL_UTF8 = '1'
    $raw = (& wsl.exe --version 2>&1 | Out-String)
    $wslVersionOk = ($LASTEXITCODE -eq 0)
    $wslVersionText = (($raw -replace "`0", '') -replace "`r", '').Trim()
    $distroLines = @(& wsl.exe --list --quiet 2>$null)
    if ($LASTEXITCODE -eq 0) {
        $wslDistros = @($distroLines | ForEach-Object { ($_ -replace "`0", '').Trim() } | Where-Object { $_ })
    }
} catch { }

$hyperVReady = ($serviceStates['vmms'] -eq 'Running') -and ($hypervCmdlets['New-VM'])
$wslReady = $wslVersionOk -and ($wslDistros.Count -gt 0)

$wslRequired = [bool]$RequireWsl
$labReady = [bool]$hyperVReady
$ok = $labReady -and ((-not $wslRequired) -or $wslReady)

$blockers = @()
$warnings = @()
if (-not $hyperVReady) {
    $blockers = @($blockers) + @('Hyper-V is not ready: vmms must be Running and the Hyper-V cmdlets (Get-VM, New-VM, New-VMSwitch, New-VHD) must be available.')
}
if ($wslRequired -and -not $wslReady) {
    $blockers = @($blockers) + @('WSL is required by -RequireWsl, but no usable WSL runtime and distribution were detected.')
}
if (-not $wslReady) {
    $warnings = @($warnings) + @('WSL is optional for the lab and is not ready; Hyper-V alone is sufficient.')
}

$report = [ordered]@{
    checkedAt = (Get-Date).ToString('o')
    user = $identity.Name
    isAdmin = $isAdmin
    os = [ordered]@{
        caption = $osCaption
        edition = $edition
        displayVersion = $displayVersion
        build = $build
        ubr = [int]$cv.UBR
    }
    hardware = [ordered]@{
        cpu = $cpuName
        logicalCpus = $logicalCpus
        ramGb = $ramGb
    }
    features = $featureStates
    services = $serviceStates
    hypervCmdlets = $hypervCmdlets
    wsl = [ordered]@{
        versionCommandOk = $wslVersionOk
        versionText = $wslVersionText
        distros = $wslDistros
    }
    labReady = $labReady
    requireWsl = $wslRequired
    ready = [ordered]@{
        hyperV = $hyperVReady
        wsl = $wslReady
        labReady = $labReady
        fullyReady = ($hyperVReady -and $wslReady)
        requireWsl = $wslRequired
        ok = $ok
        blockers = @($blockers)
        warnings = @($warnings)
    }
}

$report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $OutputPath -Encoding UTF8

Write-Host '=== CTF Arena readiness ===' -ForegroundColor Cyan
Write-Host ("OS: {0} {1} {2} (build {3}.{4})" -f $osCaption, $edition, $displayVersion, $build, $cv.UBR)
Write-Host ("Resources: {0} logical CPUs, {1} GB RAM" -f $logicalCpus, $ramGb)
Write-Host ("Admin: {0}; DSH session normally runs non-admin" -f $isAdmin)
Write-Host ''
Write-Host 'Services:'
foreach ($key in $serviceStates.Keys) { Write-Host ("  {0,-16} {1}" -f $key, $serviceStates[$key]) }
Write-Host 'Features (admin query only):'
foreach ($key in $featureStates.Keys) { Write-Host ("  {0,-36} {1}" -f $key, $featureStates[$key]) }
Write-Host ("Hyper-V ready : {0} (required)" -f $hyperVReady)
Write-Host ("WSL ready     : {0} (optional; required only with -RequireWsl; distros: {1})" -f $wslReady, ($wslDistros -join ', '))
Write-Host ("Lab ready     : {0} (Hyper-V ready: {1}; WSL required: {2})" -f $labReady, $hyperVReady, $wslRequired)
if ($blockers.Count -gt 0) {
    Write-Host ''
    Write-Host 'Blockers:' -ForegroundColor Red
    foreach ($item in $blockers) { Write-Host ("  - {0}" -f $item) -ForegroundColor Red }
}
if ($warnings.Count -gt 0) {
    Write-Host ''
    Write-Host 'Warnings:' -ForegroundColor Yellow
    foreach ($item in $warnings) { Write-Host ("  - {0}" -f $item) -ForegroundColor Yellow }
}
Write-Host ("Report: {0}" -f $OutputPath)

if ($ok) { exit 0 } else { exit 2 }
