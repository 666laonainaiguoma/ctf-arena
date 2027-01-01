<#
.SYNOPSIS
    Create the Hyper-V VMs described by an artifacts/rounds/<id>/manifest.json.
.DESCRIPTION
    Requires the Hyper-V feature (vmms running) and the Arena-Services and
    Arena-Solver-1/2/3 switches created by infra/Setup-LabHost.ps1.
    Copies the base VHDX per VM, creates a Gen-2 VM, attaches network adapters
    with fixed MACs, attaches the cloud-init seed ISO, and leaves VMs stopped.
    Safe to re-run: existing VMs with the same name are skipped.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ManifestPath,
    [string]$BaseVhdx = '',
    [switch]$NoStart
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$manifestFull = (Resolve-Path -LiteralPath $ManifestPath).Path
$roundDir = Split-Path -Parent $manifestFull
$manifest = Get-Content -LiteralPath $manifestFull -Raw -Encoding UTF8 | ConvertFrom-Json

if (-not $manifest.PSObject.Properties.Name.Contains('vms') -or @($manifest.vms).Count -eq 0) {
    throw "Manifest has no VMs: $manifestFull"
}

$vmms = Get-Service -Name vmms -ErrorAction SilentlyContinue
if (-not $vmms -or $vmms.Status -ne 'Running') {
    throw 'Hyper-V VM management service (vmms) is not running. Enable Hyper-V, reboot, and rerun this script.'
}
foreach ($name in @('Arena-Services', 'Arena-Solver-1', 'Arena-Solver-2', 'Arena-Solver-3')) {
    if (-not (Get-VMSwitch -Name $name -ErrorAction SilentlyContinue)) {
        throw "Required virtual switch '$name' is missing. Run infra/Setup-LabHost.ps1 as Administrator first."
    }
}

if (-not $BaseVhdx) {
    $BaseVhdx = Join-Path $projectRoot ([string]$manifest.paths.base_vhdx_expected)
} elseif (-not [System.IO.Path]::IsPathRooted($BaseVhdx)) {
    $BaseVhdx = Join-Path $projectRoot $BaseVhdx
}
if (-not (Test-Path -LiteralPath $BaseVhdx)) {
    throw "Base VHDX not found: $BaseVhdx (run infra/wsl_prepare_image.sh inside the WSL admin distro first)"
}
$baseInfo = Get-Item -LiteralPath $BaseVhdx
Write-Host ("Base VHDX: {0} ({1:N1} MB on disk)" -f $baseInfo.FullName, ($baseInfo.Length / 1MB))

$vmsDir = Join-Path $roundDir 'vms'
New-Item -ItemType Directory -Path $vmsDir -Force | Out-Null

$created = @()
foreach ($vm in @($manifest.vms)) {
    $name = [string]$vm.name
    $existing = Get-VM -Name $name -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host ("[skip] VM {0} already exists (state={1})" -f $name, $existing.State)
        continue
    }
    $seedRel = ([string]$vm.seed_iso).Replace('/', '\')
    $seedIso = Join-Path $roundDir $seedRel
    if (-not (Test-Path -LiteralPath $seedIso)) {
        throw "Seed ISO for $name not found: $seedIso"
    }
    $diskRel = ([string]$vm.disk).Replace('/', '\')
    $diskPath = Join-Path $roundDir $diskRel
    if (-not (Test-Path -LiteralPath $diskPath)) {
        Write-Host ("[..] Copying base VHDX for {0} ..." -f $name)
        Copy-Item -LiteralPath $BaseVhdx -Destination $diskPath -Force
    }

    $memoryBytes = [int64]$vm.memory_mb * 1MB
    Write-Host ("[..] Creating VM {0}: {1} vCPU, {2} MB RAM, {3} NIC(s), {4}" -f $name, $vm.cpus, $vm.memory_mb, @($vm.interfaces).Count, $vm.role)
    New-VM -Name $name -Generation 2 -MemoryStartupBytes $memoryBytes -VHDPath $diskPath -Path $vmsDir | Out-Null
    Set-VMProcessor -VMName $name -Count ([int]$vm.cpus) | Out-Null
    Set-VMFirmware -VMName $name -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority | Out-Null
    Set-VM -VMName $name -AutomaticCheckpointsEnabled $false -AutomaticStartAction Nothing -AutomaticStopAction TurnOff | Out-Null

    # New-VM may create a default NIC; remove it, then create exactly the planned NICs in order.
    foreach ($oldAdapter in @(Get-VMNetworkAdapter -VMName $name -ErrorAction SilentlyContinue)) {
        Remove-VMNetworkAdapter -VMName $name -Name $oldAdapter.Name | Out-Null
    }
    foreach ($iface in @($vm.interfaces)) {
        Add-VMNetworkAdapter -VMName $name -Name ([string]$iface.name) -SwitchName ([string]$iface.switch) | Out-Null
        Set-VMNetworkAdapter -VMName $name -Name ([string]$iface.name) -StaticMacAddress ([string]$iface.mac_hyperv) | Out-Null
    }

    $dvds = @(Get-VMDvdDrive -VMName $name -ErrorAction SilentlyContinue)
    if ($dvds.Count -gt 0) {
        Set-VMDvdDrive -VMName $name -Path $seedIso | Out-Null
    } else {
        Add-VMDvdDrive -VMName $name -Path $seedIso | Out-Null
    }
    $diskDrive = Get-VMHardDiskDrive -VMName $name | Select-Object -First 1
    $dvdDrive = Get-VMDvdDrive -VMName $name | Select-Object -First 1
    Set-VMFirmware -VMName $name -BootOrder @($diskDrive, $dvdDrive) | Out-Null

    # Do not expose host-to-guest file copy integration to untrusted guests.
    try {
        $gsi = Get-VMIntegrationService -VMName $name -Name 'Guest Service Interface' -ErrorAction SilentlyContinue
        if ($gsi) { Disable-VMIntegrationService -VMIntegrationService $gsi -ErrorAction SilentlyContinue | Out-Null }
    } catch {
        Write-Warning ("Could not disable Guest Service Interface on {0}: {1}" -f $name, $_.Exception.Message)
    }

    $created += $name
    Write-Host ("[ok] Created {0}" -f $name)
}

Write-Host ''
Write-Host '=== VMs in this round ==='
foreach ($vm in @($manifest.vms)) {
    $v = Get-VM -Name ([string]$vm.name) -ErrorAction SilentlyContinue
    if ($v) {
        $nics = @(Get-VMNetworkAdapter -VMName $v.Name).Count
        Write-Host ("  {0,-20} state={1,-8} nics={2} mem={3}MB" -f $v.Name, $v.State, $nics, $v.MemoryStartup)
    } else {
        Write-Host ("  {0,-20} MISSING" -f $vm.name)
    }
}
if ($created.Count -eq 0) {
    Write-Host 'No new VMs were created (all already existed).'
} else {
    Write-Host ("Created {0} VM(s), left stopped. Start router and targets first, then gateway/control and solver VMs." -f $created.Count)
}
