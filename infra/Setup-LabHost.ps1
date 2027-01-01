<#
.SYNOPSIS
    One-time, idempotent Windows host setup for the CTF Arena lab network.
.DESCRIPTION
    Run as Administrator AFTER the reboot that enables Hyper-V.
    Creates one internal services switch (with host vNIC) and private per-solver
    switches, assigns the host's services IP, and adds narrowly scoped firewall
    rules for the gateway/control-plane ports. No external switch or Internet
    forwarding is created.
.NOTES
    Defaults:
      Services network : 172.31.10.0/24, host .1, router .254
      Solver networks  : Arena-Solver-1/2/3 (private, VM-only)
      Allowed inbound  : 172.31.10.0/24 only (router SNATs solver traffic to its
                         services IP, so solver networks never get direct access
                         to host services).
#>
[CmdletBinding()]
param(
    [string]$ServiceSwitchName = 'Arena-Services',
    [string[]]$SolverSwitchNames = @('Arena-Solver-1', 'Arena-Solver-2', 'Arena-Solver-3'),
    [string]$HostIp = '172.31.10.1',
    [int]$PrefixLength = 24,
    [int[]]$ServicePorts = @(8080, 8081),
    [string]$AllowedRemote = '172.31.10.0/24'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Administrator rights are required. Run this script from an elevated PowerShell.'
}

Write-Host '=== CTF Arena: lab host network setup ===' -ForegroundColor Cyan

# This also covers the case where the group was not created until after the feature reboot.
$groupName = 'Hyper-V Administrators'
$account = '{0}\{1}' -f $env:USERDOMAIN, $env:USERNAME
try {
    Get-LocalGroup -Name $groupName -ErrorAction Stop | Out-Null
    $sid = $identity.User.Value
    $already = $false
    foreach ($member in @(Get-LocalGroupMember -Group $groupName -ErrorAction SilentlyContinue)) {
        if ($null -ne $member.SID -and $member.SID.Value -eq $sid) { $already = $true; break }
    }
    if (-not $already) {
        Add-LocalGroupMember -Group $groupName -Member $account -ErrorAction Stop
        Write-Host ("[ok] Added {0} to {1} (reopen your shell/DSH to pick up the group)" -f $account, $groupName)
    } else {
        Write-Host ("[ok] {0} is in {1}" -f $account, $groupName)
    }
} catch {
    Write-Warning ("Could not update '{0}': {1}" -f $groupName, $_.Exception.Message)
}

$vmms = Get-Service -Name vmms -ErrorAction SilentlyContinue
if (-not $vmms -or $vmms.Status -ne 'Running') {
    throw 'Hyper-V Virtual Machine Management service (vmms) is not running. Reboot after enabling Hyper-V and run this script again.'
}

function Ensure-VMSwitch {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][ValidateSet('Internal', 'Private')][string]$SwitchType
    )
    $existing = Get-VMSwitch -Name $Name -ErrorAction SilentlyContinue
    if ($existing) {
        if ([string]$existing.SwitchType -ne $SwitchType) {
            throw ("Virtual switch '{0}' exists with type {1}, expected {2}. Refusing to modify it." -f $Name, $existing.SwitchType, $SwitchType)
        }
        Write-Host ("[ok] Switch {0} already exists ({1})" -f $Name, $SwitchType)
    } else {
        New-VMSwitch -Name $Name -SwitchType $SwitchType -ErrorAction Stop | Out-Null
        Write-Host ("[ok] Created switch {0} ({1})" -f $Name, $SwitchType)
    }
}

Ensure-VMSwitch -Name $ServiceSwitchName -SwitchType Internal
foreach ($name in $SolverSwitchNames) {
    Ensure-VMSwitch -Name $name -SwitchType Private
}

$alias = 'vEthernet ({0})' -f $ServiceSwitchName
$adapter = $null
for ($i = 0; $i -lt 10; $i++) {
    $adapter = Get-NetAdapter -Name $alias -ErrorAction SilentlyContinue
    if ($adapter) { break }
    Start-Sleep -Milliseconds 500
}
if (-not $adapter) {
    throw ("Host vNIC '{0}' was not found after creating the internal switch." -f $alias)
}

$existingIp = @(Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -eq $HostIp })
if ($existingIp.Count -eq 0) {
    New-NetIPAddress -InterfaceIndex $adapter.ifIndex -IPAddress $HostIp -PrefixLength $PrefixLength -ErrorAction Stop | Out-Null
    Write-Host ("[ok] Assigned {0}/{1} to {2}" -f $HostIp, $PrefixLength, $alias)
} else {
    Write-Host ("[ok] {0} already has {1}" -f $alias, $HostIp)
}

# Do not route between lab subnets on the Windows host. The router VM is the only
# L3 boundary between solver networks and services.
try {
    Set-NetIPInterface -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -Forwarding Disabled -ErrorAction Stop
} catch {
    Write-Warning ("Could not force IPv4 forwarding off on {0}: {1}" -f $alias, $_.Exception.Message)
}

foreach ($port in $ServicePorts) {
    $ruleName = 'CTF Arena - TCP {0}' -f $port
    $oldRules = @(Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue)
    foreach ($old in $oldRules) {
        Remove-NetFirewallRule -Name $old.Name -ErrorAction SilentlyContinue
    }
    New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow `
        -Protocol TCP -LocalPort $port -RemoteAddress $AllowedRemote -Profile Any -Enabled True `
        -Description 'CTF Arena gateway/control-plane access from the services VLAN only.' | Out-Null
    Write-Host ("[ok] Firewall: inbound TCP {0} allowed only from {1}" -f $port, $AllowedRemote)
}

$icmpRuleName = 'CTF Arena - ICMP echo from services VLAN'
foreach ($old in @(Get-NetFirewallRule -DisplayName $icmpRuleName -ErrorAction SilentlyContinue)) {
    Remove-NetFirewallRule -Name $old.Name -ErrorAction SilentlyContinue
}
New-NetFirewallRule -DisplayName $icmpRuleName -Direction Inbound -Action Allow `
    -Protocol ICMPv4 -IcmpType 8 -RemoteAddress $AllowedRemote -Profile Any -Enabled True `
    -Description 'CTF Arena connectivity checks from the services VLAN only.' | Out-Null
Write-Host ("[ok] Firewall: ICMP echo allowed only from {0}" -f $AllowedRemote)

Write-Host ''
Write-Host '=== Summary ==='
Get-VMSwitch | Where-Object { $_.Name -eq $ServiceSwitchName -or $SolverSwitchNames -contains $_.Name } |
    Select-Object Name, SwitchType | Format-Table -AutoSize
Write-Host ("Host services IP : {0}" -f $HostIp)
Write-Host ("Open ports        : {0}" -f ($ServicePorts -join ', '))
Write-Host ("Allowed remote    : {0}" -f $AllowedRemote)
Write-Host 'Solver switches are VM-only private switches; they have no host vNIC.'
Write-Host 'Gateway and control-plane services must bind to the host services IP (or be placed behind the router VM).'
