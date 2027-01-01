<#
.SYNOPSIS
    Reports whether this Windows host is ready for the CTF Arena Hyper-V + WSL lab.
.DESCRIPTION
    Safe to run without administrator rights. Writes artifacts/readiness.json and
    prints a short pass/fail summary. Exit code 0 means Hyper-V management and WSL
    look ready; exit code 2 means something still needs attention.
#>
[CmdletBinding()]
param(
    [string]$OutputPath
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
    ready = [ordered]@{
        hyperV = $hyperVReady
        wsl = $wslReady
        fullyReady = ($hyperVReady -and $wslReady)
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
Write-Host ("Hyper-V ready : {0}" -f $hyperVReady)
Write-Host ("WSL ready     : {0} (distros: {1})" -f $wslReady, ($wslDistros -join ', '))
Write-Host ("Report: {0}" -f $OutputPath)

if ($hyperVReady -and $wslReady) { exit 0 } else { exit 2 }
