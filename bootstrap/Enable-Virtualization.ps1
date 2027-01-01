<#
.SYNOPSIS
    Enables Windows Hyper-V and WSL2 features for CTF Arena.
.DESCRIPTION
    Must be run from an elevated Windows PowerShell session.
    Enables Microsoft-Hyper-V, WSL, VirtualMachinePlatform and HypervisorPlatform.
    Adds the current user to the local "Hyper-V Administrators" group.
    Creates a conservative .wslconfig if none exists (admin-side WSL only).
    Does NOT reboot unless -Restart is supplied.
.PARAMETER Distro
    WSL distribution to install when features are already enabled. Default Ubuntu-24.04.
.PARAMETER Restart
    Reboot Windows after the script finishes. Default is to only print instructions.
#>
[CmdletBinding()]
param(
    [string]$Distro = 'Ubuntu-24.04',
    [switch]$SkipHyperV,
    [switch]$SkipWsl,
    [switch]$NoDistro,
    [switch]$Restart
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $projectRoot 'artifacts\bootstrap'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$logPath = Join-Path $logDir ("enable-virtualization-{0}.log" -f (Get-Date -Format 'yyyyMMdd-HHmmss'))

$transcriptStarted = $false
try {
    Start-Transcript -Path $logPath -Force | Out-Null
    $transcriptStarted = $true
} catch {
    Write-Warning ("Could not start transcript: {0}" -f $_.Exception.Message)
}

$exitCode = 0
try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Administrator rights are required. Open PowerShell as Administrator and run this script again.'
    }

    Write-Host '=== CTF Arena: Windows virtualization bootstrap ===' -ForegroundColor Cyan
    Write-Host ("User: {0}  Computer: {1}" -f $env:USERNAME, $env:COMPUTERNAME)

    $os = Get-CimInstance Win32_OperatingSystem
    Write-Host ("OS: {0} build {1}" -f $os.Caption, $os.BuildNumber)
    try {
        $cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
        Write-Host ("CPU: {0} ({1} logical)" -f $cpu.Name, $cpu.NumberOfLogicalProcessors)
        Write-Host ("VirtualizationFirmwareEnabled: {0}" -f $cpu.VirtualizationFirmwareEnabled)
        if ($cpu.VirtualizationFirmwareEnabled -eq $false) {
            Write-Warning 'Hardware virtualization appears disabled in firmware. Enable Intel VT-x / AMD-V in BIOS before continuing.'
        }
    } catch {
        Write-Warning ("Could not read CPU virtualization state: {0}" -f $_.Exception.Message)
    }

    function Enable-OptionalFeatureSafe {
        param([Parameter(Mandatory = $true)][string]$Name)
        $feature = Get-WindowsOptionalFeature -Online -FeatureName $Name -ErrorAction Stop
        if ($feature.State -eq 'Enabled') {
            Write-Host ("[ok] {0} already enabled" -f $Name)
            return $false
        }
        Write-Host ("[..] Enabling {0} (state: {1})" -f $Name, $feature.State)
        $result = Enable-WindowsOptionalFeature -Online -FeatureName $Name -All -NoRestart -WarningAction SilentlyContinue -ErrorAction Stop
        if ($result.RestartNeeded) {
            Write-Host ("[ok] {0} enabled; restart required" -f $Name)
            return $true
        }
        Write-Host ("[ok] {0} enabled" -f $Name)
        return $false
    }

    $restartNeeded = $false
    if (-not $SkipHyperV) {
        if (Enable-OptionalFeatureSafe -Name 'Microsoft-Hyper-V') { $restartNeeded = $true }
    } else {
        Write-Host '[skip] Hyper-V feature'
    }

    if (-not $SkipWsl) {
        if (Enable-OptionalFeatureSafe -Name 'Microsoft-Windows-Subsystem-Linux') { $restartNeeded = $true }
        if (Enable-OptionalFeatureSafe -Name 'VirtualMachinePlatform') { $restartNeeded = $true }
        if (Enable-OptionalFeatureSafe -Name 'HypervisorPlatform') { $restartNeeded = $true }
    } else {
        Write-Host '[skip] WSL features'
    }

    # Let the normal (non-elevated) DSH session manage Hyper-V VMs after reboot.
    $groupName = 'Hyper-V Administrators'
    $account = '{0}\{1}' -f $env:USERDOMAIN, $env:USERNAME
    try {
        Get-LocalGroup -Name $groupName -ErrorAction Stop | Out-Null
        $sid = $identity.User.Value
        $members = @(Get-LocalGroupMember -Group $groupName -ErrorAction SilentlyContinue)
        $already = $false
        foreach ($member in $members) {
            if ($null -ne $member.SID -and $member.SID.Value -eq $sid) {
                $already = $true
                break
            }
        }
        if ($already) {
            Write-Host ("[ok] {0} is already in {1}" -f $account, $groupName)
        } else {
            Add-LocalGroupMember -Group $groupName -Member $account -ErrorAction Stop
            Write-Host ("[ok] Added {0} to {1}; effective after restart" -f $account, $groupName)
        }
    } catch {
        Write-Warning ("Could not add {0} to '{1}': {2}" -f $account, $groupName, $_.Exception.Message)
    }

    # WSL is used for admin-side Linux tooling only. Lab VMs live in Hyper-V.
    $wslConfig = Join-Path $env:USERPROFILE '.wslconfig'
    if (-not (Test-Path -LiteralPath $wslConfig)) {
        $lines = @(
            '[wsl2]',
            '# Admin-side WSL only. Hyper-V hosts the isolated lab VMs.',
            'memory=4GB',
            'processors=4',
            'swap=2GB'
        )
        Set-Content -LiteralPath $wslConfig -Value $lines -Encoding ASCII
        Write-Host ("[ok] Created {0} (4GB memory, 4 vCPU)" -f $wslConfig)
    } else {
        Write-Host ("[ok] Keeping existing {0}" -f $wslConfig)
    }

    # WSL distro installation usually only works after the reboot that enables WSL.
    if (-not $SkipWsl -and -not $NoDistro -and -not $restartNeeded) {
        try {
            $wsl = Get-Command wsl.exe -ErrorAction Stop
            Write-Host ("[..] Using {0}" -f $wsl.Source)
            & $wsl.Source --set-default-version 2 2>&1 | Out-Host
            $installed = @(& $wsl.Source --list --quiet 2>$null)
            $listExit = $LASTEXITCODE
            $hasDistro = $false
            foreach ($line in $installed) {
                if (-not [string]::IsNullOrWhiteSpace(($line -replace "`0", ''))) { $hasDistro = $true; break }
            }
            if ($listExit -ne 0 -or -not $hasDistro) {
                Write-Host ("[..] Installing WSL distro {0} ..." -f $Distro)
                & $wsl.Source --install -d $Distro --no-launch 2>&1 | Out-Host
                if ($LASTEXITCODE -ne 0) {
                    Write-Warning ("wsl --install returned exit code {0}. After reboot run: wsl --install -d {1}" -f $LASTEXITCODE, $Distro)
                } else {
                    Write-Host ("[ok] WSL distro {0} requested" -f $Distro)
                }
            } else {
                Write-Host '[ok] At least one WSL distro is already installed'
            }
        } catch {
            Write-Warning ("Could not install WSL distro now: {0}. Run 'wsl --install -d {1}' after reboot." -f $_.Exception.Message, $Distro)
        }
    } elseif (-not $SkipWsl -and -not $NoDistro) {
        Write-Host ("[info] After reboot install the distro with: wsl --install -d {0}" -f $Distro)
    }

    Write-Host ''
    if ($restartNeeded) {
        Write-Host 'RESTART REQUIRED before Hyper-V or WSL can be used.' -ForegroundColor Yellow
    } else {
        Write-Host 'No feature change needs a restart right now.'
    }

    if ($Restart) {
        Write-Host 'Restarting Windows in 15 seconds (run shutdown /a to cancel)...' -ForegroundColor Yellow
        & shutdown.exe /r /t 15 /c 'CTF Arena: enabling Hyper-V and WSL' | Out-Host
    } else {
        Write-Host 'Reboot Windows manually when convenient, then run bootstrap\Check-Readiness.ps1.'
    }
    Write-Host ("Log: {0}" -f $logPath)
} catch {
    $exitCode = 1
    Write-Host ("[ERROR] {0}" -f $_.Exception.Message) -ForegroundColor Red
} finally {
    if ($transcriptStarted) {
        try { Stop-Transcript | Out-Null } catch { }
    }
}
exit $exitCode
