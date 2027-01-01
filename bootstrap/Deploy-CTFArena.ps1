<#
.SYNOPSIS
    Safe, staged, idempotent deployment entry point for the CTF Arena lab.

.DESCRIPTION
    One entry point for the existing CTF Arena bootstrap and infra scripts. It is
    intentionally *not* a fully unattended installer:

      Plan       Show the ordered plan, prerequisites and commands. No side effects.
      Preflight  Check the host and assets, classify blockers / warnings / manual
                 actions and write a JSON report (unless -DryRun is given).
      Host       Ensure Hyper-V and the lab host network exist by reusing
                 bootstrap/Enable-Virtualization.ps1 and infra/Setup-LabHost.ps1.
                 Skips both when the host is already configured. Never restarts
                 Windows unless -AllowReboot is explicitly supplied.
      Assets     Run scripts/Get-CTFArenaAssets.ps1 (verify, download, extract,
                 convert). -DryRun only describes what would happen.
      Vms        Create only missing VMs from artifacts/rounds/<RoundId>/manifest*.json
                 via infra/New-ArenaVms.ps1. Existing VMs are never deleted or
                 recreated. Without a round selection the phase reports guidance and
                 does not pretend to have created anything.
      Console    Check http://127.0.0.1:8765/api/health. If a healthy console is
                 already running it is left untouched; otherwise the console is
                 started with the current Python and waited on. Logs and the PID are
                 written under artifacts/deploy/.
      All        Run Preflight, Host, Assets, Vms and Console in dependency order.
                 Stops at administrator or restart boundaries with next steps.

    Parameters:
      -Phase        Plan (default), Preflight, Host, Assets, Vms, Console or All.
      -DryRun       Never modify the host, assets, VMs, console or files (including
                    reports). Read-only checks (health probes, asset hashes) may
                    still run. Plan is always non-mutating.
      -ConfigPath   deploy.config.json path (default: deploy/deploy.config.json).
      -RoundId      Round directory under artifacts/rounds/ for the Vms phase. If
                    omitted, a round is auto-selected only when exactly one round
                    directory contains manifests.
      -ReportPath   Report path. Default: artifacts/deploy/<phase>-<UTC>.json for
                    every non-dry-run phase except Plan. Relative paths resolve
                    against the repository root.
      -AllowReboot  Permit the Host phase to request a restart through
                    Enable-Virtualization.ps1 -Restart when a restart is actually
                    required. Default is to stop and tell the operator to restart.
      -PythonPath   Explicit Python executable for the Console phase and checks.
                    Default order: this value, CTF_ARENA_PYTHON, .venv, PATH.
      -Json         Emit exactly one JSON report to stdout and no human text.

    Exit codes:
      0  phase completed / plan produced / Preflight found no hard blockers
      1  unexpected error, invalid configuration or child command failure
      2  blocked or partial: Preflight blockers, administrator/restart boundary,
         missing round selection or asset verification failure

    This script never asks for or stores passwords/API keys, never deletes VMs, and
    never stops an existing console or other process. It also does not start the
    gateway, control plane, Ollama or rounds; those remain operator steps described
    in docs/runbook.md.

    PowerShell 5.1 compatible (also runs on PowerShell 7 on Windows).

.PARAMETER Phase
    Phase to run. Default Plan.

.PARAMETER DryRun
    Show what would be done without performing side effects.

.PARAMETER ConfigPath
    Deployment config path.

.PARAMETER RoundId
    Round id for the Vms phase (artifacts/rounds/<RoundId>/manifest*.json).

.PARAMETER ReportPath
    Explicit JSON report path for non-dry-run, non-Plan runs.

.PARAMETER AllowReboot
    Allow the Host phase to schedule a restart when required.

.PARAMETER PythonPath
    Explicit Python executable for Console and Preflight checks.

.PARAMETER Json
    Emit only the machine-readable JSON report.

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Plan -Json

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Preflight -DryRun -Json

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Console -Json

.EXAMPLE
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase All -RoundId <round-id>
#>
[CmdletBinding()]
param(
    [ValidateSet('Plan', 'Preflight', 'Host', 'Assets', 'Vms', 'Console', 'All')]
    [string]$Phase = 'Plan',
    [switch]$DryRun,
    [string]$ConfigPath = '',
    [string]$RoundId = '',
    [string]$ReportPath = '',
    [switch]$AllowReboot,
    [string]$PythonPath = '',
    [switch]$Json
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$script:RepoRoot = Split-Path -Parent $PSScriptRoot
$script:JsonMode = [bool]$Json
$script:RequestedRoundId = [string]$RoundId
$script:RequestedPython = [string]$PythonPath
$script:AllowRebootFlag = [bool]$AllowReboot
$script:ReportPathParam = [string]$ReportPath
$script:ConfigFull = ''
$script:GeneratedAt = (Get-Date).ToString('o')
try {
    $script:HostExe = (Get-Process -Id $PID).Path
} catch {
    $script:HostExe = 'powershell.exe'
}

# ---------------------------------------------------------------------------
# Small generic helpers
# ---------------------------------------------------------------------------

function Get-JsonProp {
    param($Object, [string]$Name, $Default = $null)
    if ($null -eq $Object) { return $Default }
    $prop = $Object.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $Default }
    if ($null -eq $prop.Value) { return $Default }
    return $prop.Value
}

function Get-JsonPropOrEmpty {
    param($Object, [string]$Name)
    $value = Get-JsonProp $Object $Name $null
    if ($null -eq $value) { return '' }
    return [string]$value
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
    return [System.IO.Path]::GetFullPath((Join-Path $script:RepoRoot ($Path -replace '/', '\')))
}

function Resolve-ConfigFile {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) {
        return [System.IO.Path]::GetFullPath((Join-Path $script:RepoRoot 'deploy\deploy.config.json'))
    }
    if (-not [System.IO.Path]::IsPathRooted($Path)) {
        return [System.IO.Path]::GetFullPath((Join-Path $script:RepoRoot ($Path -replace '/', '\')))
    }
    return [System.IO.Path]::GetFullPath($Path)
}

function Test-VersionAtLeast {
    param([string]$Actual, [string]$Minimum)
    if ([string]::IsNullOrWhiteSpace($Actual)) { return $false }
    $a = @($Actual.Split('.') | ForEach-Object { [int](($_ -replace '[^0-9].*$', '')) })
    $m = @($Minimum.Split('.') | ForEach-Object { [int]($_ -replace '[^0-9].*$', '') })
    $count = [Math]::Max($a.Count, $m.Count)
    for ($i = 0; $i -lt $count; $i++) {
        $av = 0
        $mv = 0
        if ($i -lt $a.Count) { $av = [int]$a[$i] }
        if ($i -lt $m.Count) { $mv = [int]$m[$i] }
        if ($av -gt $mv) { return $true }
        if ($av -lt $mv) { return $false }
    }
    return $true
}

function Invoke-NativeCapture {
    param([string]$FilePath, [string[]]$Arguments = @())
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
        $lines = @()
        if ($null -ne $raw) {
            foreach ($item in @($raw)) { $lines = @($lines) + @([string]$item) }
        }
        return [ordered]@{ exitCode = [int]$code; lines = @($lines); text = ($lines -join [Environment]::NewLine) }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Invoke-ChildScript {
    param([string]$ScriptPath, [string[]]$Arguments = @())
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ScriptPath)
    foreach ($arg in @($Arguments)) { $argList = @($argList) + @([string]$arg) }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $raw = & $script:HostExe @argList 2>&1
        $code = $LASTEXITCODE
        $lines = @()
        if ($null -ne $raw) {
            foreach ($item in @($raw)) { $lines = @($lines) + @([string]$item) }
        }
        return [ordered]@{ exitCode = [int]$code; lines = @($lines); text = ($lines -join [Environment]::NewLine) }
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Test-IsAdministrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function New-PhaseResult {
    param([int]$ExitCode, [string]$Status, [string]$Summary)
    return [ordered]@{ exitCode = $ExitCode; status = $Status; summary = $Summary }
}

function New-IssueContext {
    return [ordered]@{
        checks = @()
        blockers = @()
        warnings = @()
        manualActions = @()
        nextSteps = @()
    }
}

function Add-NextStep {
    param($Ctx, [string]$Text)
    if ([string]::IsNullOrWhiteSpace($Text)) { return }
    if (@($Ctx['nextSteps']) -notcontains $Text) {
        $Ctx['nextSteps'] = @($Ctx['nextSteps']) + @($Text)
    }
}

function Add-Issue {
    param(
        $Ctx,
        [ValidateSet('blocker', 'warning', 'manual')][string]$Kind,
        [string]$Id,
        [string]$Message,
        [string]$NextStep = '',
        [string]$RemediableBy = ''
    )
    $issue = [ordered]@{ id = $Id; message = $Message; nextStep = $NextStep }
    if ($RemediableBy) { $issue['remediableBy'] = $RemediableBy }
    if ($Kind -eq 'blocker') { $Ctx['blockers'] = @($Ctx['blockers']) + @($issue) }
    elseif ($Kind -eq 'warning') { $Ctx['warnings'] = @($Ctx['warnings']) + @($issue) }
    else { $Ctx['manualActions'] = @($Ctx['manualActions']) + @($issue) }
    Add-NextStep -Ctx $Ctx -Text $NextStep
}

function Add-PreflightCheck {
    param(
        $Ctx,
        [string]$Name,
        [ValidateSet('pass', 'warn', 'fail', 'info')][string]$Status,
        [ValidateSet('pass', 'info', 'warning', 'manual', 'blocker')][string]$Severity,
        [string]$Message,
        [string]$NextStep = '',
        [string]$RemediableBy = '',
        $Detail = $null
    )
    $entry = [ordered]@{
        name = $Name
        status = $Status
        severity = $Severity
        message = $Message
    }
    if ($null -ne $Detail) { $entry['detail'] = $Detail }
    if ($NextStep) { $entry['nextStep'] = $NextStep }
    if ($RemediableBy) { $entry['remediableBy'] = $RemediableBy }
    $Ctx['checks'] = @($Ctx['checks']) + @($entry)
    if ($Severity -eq 'blocker') {
        Add-Issue -Ctx $Ctx -Kind 'blocker' -Id $Name -Message $Message -NextStep $NextStep -RemediableBy $RemediableBy
    } elseif ($Severity -eq 'warning') {
        Add-Issue -Ctx $Ctx -Kind 'warning' -Id $Name -Message $Message -NextStep $NextStep
    } elseif ($Severity -eq 'manual') {
        Add-Issue -Ctx $Ctx -Kind 'manual' -Id $Name -Message $Message -NextStep $NextStep
    }
}

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

function Initialize-DeployConfig {
    $script:ConfigFull = Resolve-ConfigFile -Path $ConfigPath
    if (-not (Test-Path -LiteralPath $script:ConfigFull)) {
        throw ("Config file not found: {0}" -f $script:ConfigFull)
    }
    try {
        $cfg = Get-Content -LiteralPath $script:ConfigFull -Raw -Encoding UTF8 | ConvertFrom-Json
    } catch {
        throw ("Could not parse config JSON {0}: {1}" -f $script:ConfigFull, $_.Exception.Message)
    }
    if ([int](Get-JsonProp $cfg 'schemaVersion' 0) -ne 1) {
        throw 'Unsupported or missing config schemaVersion (expected 1).'
    }
    $paths = Get-RequiredProp $cfg 'paths' 'paths'
    $assets = Get-RequiredProp $cfg 'assets' 'assets'
    $hostCfg = Get-RequiredProp $cfg 'host' 'host'
    $network = Get-RequiredProp $cfg 'network' 'network'
    $vmCfg = Get-RequiredProp $cfg 'vm' 'vm'
    $consoleCfg = Get-RequiredProp $cfg 'console' 'console'
    $roundCfg = Get-RequiredProp $cfg 'round' 'round'
    $phases = Get-RequiredProp $cfg 'phases' 'phases'
    if (@($phases).Count -eq 0) { throw 'Config phases list must not be empty.' }

    $script:Cfg = $cfg
    $script:ImagesDir = Resolve-RepoPath ([string](Get-RequiredProp $paths 'imagesDir' 'paths.imagesDir'))
    $script:ToolsDir = Resolve-RepoPath ([string](Get-RequiredProp $paths 'toolsDir' 'paths.toolsDir'))
    $script:DeployDir = Resolve-RepoPath ([string](Get-RequiredProp $paths 'deployDir' 'paths.deployDir'))
    $script:RoundsDir = Resolve-RepoPath ([string](Get-RequiredProp $paths 'roundsDir' 'paths.roundsDir'))

    $baseVhdx = Get-RequiredProp $assets 'baseVhdx' 'assets.baseVhdx'
    $script:BaseVhdxPath = Resolve-RepoPath ([string](Get-RequiredProp $baseVhdx 'path' 'assets.baseVhdx.path'))
    $cloudImage = Get-RequiredProp $assets 'ubuntuCloudImage' 'assets.ubuntuCloudImage'
    $script:CloudImagePath = Resolve-RepoPath ([string](Get-RequiredProp $cloudImage 'path' 'assets.ubuntuCloudImage.path'))

    $script:EnableVirtScript = Resolve-RepoPath ([string](Get-RequiredProp $vmCfg 'enableVirtualizationScript' 'vm.enableVirtualizationScript'))
    $script:SetupHostScript = Resolve-RepoPath ([string](Get-RequiredProp $vmCfg 'hostSetupScript' 'vm.hostSetupScript'))
    $script:NewVmsScript = Resolve-RepoPath ([string](Get-RequiredProp $vmCfg 'newVmsScript' 'vm.newVmsScript'))
    $script:AssetScript = Resolve-RepoPath 'scripts/Get-CTFArenaAssets.ps1'
    $script:CheckReadinessScript = Resolve-RepoPath 'bootstrap/Check-Readiness.ps1'

    $script:ServiceSwitchName = [string](Get-RequiredProp $network 'serviceSwitchName' 'network.serviceSwitchName')
    $script:SolverSwitchNames = @(Get-RequiredProp $network 'solverSwitchNames' 'network.solverSwitchNames')
    $script:HostIp = [string](Get-RequiredProp $network 'hostIp' 'network.hostIp')
    $script:PrefixLength = [int](Get-RequiredProp $network 'prefixLength' 'network.prefixLength')
    $script:ServicePorts = @(Get-RequiredProp $network 'servicePorts' 'network.servicePorts' | ForEach-Object { [int]$_ })
    $script:OllamaPort = [int](Get-JsonProp $network 'ollamaPort' 11434)
    $script:FirewallRulePrefix = [string](Get-JsonProp $network 'firewallRulePrefix' 'CTF Arena -')

    $supported = Get-RequiredProp $hostCfg 'supported' 'host.supported'
    $script:MinOsBuild = [int](Get-JsonProp $supported 'minBuild' 22000)
    $script:SupportedEditions = @(Get-JsonProp $supported 'editions' @('Professional', 'Enterprise', 'Education', 'Pro'))
    $pfCfg = Get-RequiredProp $hostCfg 'preflight' 'host.preflight'
    $script:MinFreeDiskGiB = [double](Get-JsonProp $pfCfg 'minimumFreeDiskGiB' 25)
    $script:MinRamGiB = [double](Get-JsonProp $pfCfg 'minimumRamGiB' 16)
    $script:MinPython = [string](Get-JsonProp $pfCfg 'minimumPython' '3.11')
    $script:MinNode = [string](Get-JsonProp $pfCfg 'minimumNode' '18')
    $script:MinPowerShell = [string](Get-JsonProp $pfCfg 'minimumPowerShell' '5.1')
    $hypervCfg = Get-RequiredProp $hostCfg 'hyperv' 'host.hyperv'
    $script:RequiredCmdlets = @(Get-JsonProp $hypervCfg 'requiredCmdlets' @('Get-VM', 'New-VM', 'New-VMSwitch', 'New-VHD'))
    $servicesCfg = Get-JsonProp $hostCfg 'services' $null
    $script:VmmsServiceName = [string](Get-JsonProp $servicesCfg 'vmms' 'vmms')

    $script:ConsoleHost = [string](Get-RequiredProp $consoleCfg 'host' 'console.host')
    $script:ConsolePort = [int](Get-RequiredProp $consoleCfg 'port' 'console.port')
    $consoleHealthPath = [string](Get-JsonProp $consoleCfg 'healthPath' '/api/health')
    if (-not $consoleHealthPath.StartsWith('/')) { $consoleHealthPath = '/' + $consoleHealthPath }
    $script:ConsoleUrl = ('http://{0}:{1}{2}' -f $script:ConsoleHost, $script:ConsolePort, $consoleHealthPath)
    $script:ConsoleServiceName = [string](Get-JsonProp $consoleCfg 'serviceName' 'ctf-arena-console')
    $script:ConsoleModule = [string](Get-JsonProp $consoleCfg 'module' 'arena_console')
    $script:PythonCandidates = @(Get-JsonProp $consoleCfg 'pythonCandidates' @('python', 'python3'))
    $script:ConsoleStartTimeout = [int](Get-JsonProp $consoleCfg 'startTimeoutSeconds' 45)
    $script:ConsoleCheckInterval = [int](Get-JsonProp $consoleCfg 'checkIntervalMilliseconds' 1000)

    $defaults = Get-RequiredProp $roundCfg 'defaults' 'round.defaults'
    $script:SshPubkeyFile = [string](Get-JsonProp $defaults 'sshPubkeyFile' 'artifacts/secrets/arena_ops_ed25519.pub')
    $script:DefaultSolvers = [string](Get-JsonProp $defaults 'solvers' 'solver-a,solver-b')
    $script:DefaultModel = [string](Get-JsonProp $defaults 'model' 'qwen3:8b')
    $script:DefaultDifficulty = [string](Get-JsonProp $defaults 'difficulty' 'hard')
    $script:PrepareRoundScript = [string](Get-JsonProp $defaults 'prepareScript' 'infra/prepare_round.py')

    $script:PhaseCatalog = @($phases)
}

# ---------------------------------------------------------------------------
# Host / console probes
# ---------------------------------------------------------------------------

function Get-ConsoleHealth {
    $result = [ordered]@{
        url = $script:ConsoleUrl
        reachable = $false
        statusCode = $null
        healthy = $false
        service = $null
        version = $null
        error = $null
    }
    try {
        $request = [System.Net.HttpWebRequest]::Create($script:ConsoleUrl)
        $request.Method = 'GET'
        $request.Timeout = 3000
        $request.ReadWriteTimeout = 3000
        $request.Proxy = $null
        $response = $request.GetResponse()
        try {
            $result.statusCode = [int]$response.StatusCode
            $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
            try { $body = $reader.ReadToEnd() } finally { $reader.Dispose() }
            if ($result.statusCode -eq 200) {
                try {
                    $json = $body | ConvertFrom-Json
                    $result.service = [string](Get-JsonProp $json 'service' '')
                    $result.version = [string](Get-JsonProp $json 'version' '')
                    $result.healthy = ($result.service -eq $script:ConsoleServiceName) -and ([string](Get-JsonProp $json 'status' '') -eq 'ok')
                    if (-not $result.healthy) { $result.error = 'health endpoint responded, but it is not the expected CTF Arena console service' }
                } catch {
                    $result.error = 'health response is not valid JSON'
                }
            }
        } finally {
            $response.Close()
        }
    } catch {
        $result.error = $_.Exception.Message
        try {
            if ($null -ne $_.Exception.Response) { $result.statusCode = [int]$_.Exception.Response.StatusCode }
        } catch { }
    }
    return $result
}

function Get-PortListeners {
    param([int]$Port)
    $pids = @()
    try {
        $connections = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
        foreach ($connection in $connections) {
            $owner = [int]$connection.OwningProcess
            if ($owner -gt 0 -and ($pids -notcontains $owner)) { $pids = @($pids) + @($owner) }
        }
    } catch { }
    return @($pids)
}

function Test-HyperVReady {
    $service = Get-Service -Name $script:VmmsServiceName -ErrorAction SilentlyContinue
    $serviceRunning = ($null -ne $service) -and ([string]$service.Status -eq 'Running')
    $cmdlets = [ordered]@{}
    $allCmdlets = $true
    foreach ($name in @($script:RequiredCmdlets)) {
        $found = Get-Command $name -ErrorAction SilentlyContinue
        $cmdlets[$name] = [bool]$found
        if (-not $found) { $allCmdlets = $false }
    }
    return [ordered]@{
        serviceName = $script:VmmsServiceName
        serviceRunning = [bool]$serviceRunning
        vmmsStatus = $(if ($null -ne $service) { [string]$service.Status } else { 'Missing' })
        cmdlets = $cmdlets
        ready = [bool]($serviceRunning -and $allCmdlets)
    }
}

function Get-HostNetworkState {
    $state = [ordered]@{
        switches = [ordered]@{}
        switchesOk = $false
        hostIpOk = $false
        hostIp = $null
        firewallRules = [ordered]@{}
        firewallOk = $false
        queryErrors = @()
    }
    $switchChecks = @()
    $switchChecks = @($switchChecks) + @([ordered]@{ name = $script:ServiceSwitchName; type = 'Internal' })
    foreach ($name in @($script:SolverSwitchNames)) {
        $switchChecks = @($switchChecks) + @([ordered]@{ name = $name; type = 'Private' })
    }
    try {
        $allSwitches = @(Get-VMSwitch -ErrorAction Stop)
        $switchesOk = $true
        foreach ($want in $switchChecks) {
            $foundSwitch = $null
            foreach ($candidate in $allSwitches) {
                if ([string]$candidate.Name -eq [string]$want['name']) { $foundSwitch = $candidate; break }
            }
            if ($null -ne $foundSwitch) {
                $actualType = [string]$foundSwitch.SwitchType
                $typeOk = ($actualType -eq [string]$want['type'])
                $state.switches[[string]$want['name']] = [ordered]@{
                    exists = $true
                    switchType = $actualType
                    expectedType = [string]$want['type']
                    ok = $typeOk
                }
                if (-not $typeOk) { $switchesOk = $false }
            } else {
                $state.switches[[string]$want['name']] = [ordered]@{
                    exists = $false
                    switchType = $null
                    expectedType = [string]$want['type']
                    ok = $false
                }
                $switchesOk = $false
            }
        }
        $state.switchesOk = $switchesOk
    } catch {
        $state.queryErrors = @($state.queryErrors) + @("switch query failed: " + $_.Exception.Message)
    }
    try {
        $alias = 'vEthernet ({0})' -f $script:ServiceSwitchName
        $adapter = Get-NetAdapter -Name $alias -ErrorAction Stop
        $ips = @(Get-NetIPAddress -InterfaceIndex $adapter.ifIndex -AddressFamily IPv4 -ErrorAction Stop | Where-Object {
                ([string]$_.IPAddress -eq $script:HostIp) -and ([int]$_.PrefixLength -eq $script:PrefixLength)
            })
        $state.hostIpOk = ($ips.Count -gt 0)
        if ($ips.Count -gt 0) { $state.hostIp = [string]$ips[0].IPAddress }
    } catch {
        $state.queryErrors = @($state.queryErrors) + @("host IP query failed: " + $_.Exception.Message)
    }
    try {
        $rulesOk = $true
        foreach ($port in @($script:ServicePorts)) {
            $displayName = '{0} TCP {1}' -f $script:FirewallRulePrefix, $port
            $rules = @(Get-NetFirewallRule -DisplayName $displayName -ErrorAction SilentlyContinue)
            $enabled = @($rules | Where-Object { ([string]$_.Enabled -eq 'True') -and ([string]$_.Direction -eq 'Inbound') })
            $ruleOk = ($enabled.Count -gt 0)
            $state.firewallRules[$displayName] = [ordered]@{
                exists = ($rules.Count -gt 0)
                enabled = ($enabled.Count -gt 0)
                ok = $ruleOk
            }
            if (-not $ruleOk) { $rulesOk = $false }
        }
        $icmpName = '{0} ICMP echo from services VLAN' -f $script:FirewallRulePrefix
        $icmp = @(Get-NetFirewallRule -DisplayName $icmpName -ErrorAction SilentlyContinue)
        $icmpEnabled = @($icmp | Where-Object { [string]$_.Enabled -eq 'True' })
        $icmpOk = ($icmpEnabled.Count -gt 0)
        $state.firewallRules[$icmpName] = [ordered]@{
            exists = ($icmp.Count -gt 0)
            enabled = $icmpOk
            ok = $icmpOk
        }
        if (-not $icmpOk) { $rulesOk = $false }
        $state.firewallOk = $rulesOk
    } catch {
        $state.queryErrors = @($state.queryErrors) + @("firewall query failed: " + $_.Exception.Message)
    }
    return $state
}

function Get-HostState {
    $hyperv = Test-HyperVReady
    $network = Get-HostNetworkState
    $configured = ($hyperv.ready -and $network.switchesOk -and $network.hostIpOk -and $network.firewallOk)
    return [ordered]@{
        hyperV = $hyperv
        network = $network
        configured = [bool]$configured
    }
}

function Resolve-PythonCommand {
    $candidates = @()
    if ($script:RequestedPython) { $candidates = @($candidates) + @($script:RequestedPython) }
    if ($env:CTF_ARENA_PYTHON) { $candidates = @($candidates) + @($env:CTF_ARENA_PYTHON) }
    $venvWin = Join-Path $script:RepoRoot '.venv\Scripts\python.exe'
    $venvNix = Join-Path $script:RepoRoot '.venv\bin\python'
    if (Test-Path -LiteralPath $venvWin) { $candidates = @($candidates) + @($venvWin) }
    if (Test-Path -LiteralPath $venvNix) { $candidates = @($candidates) + @($venvNix) }
    foreach ($name in @($script:PythonCandidates)) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $cmd) { $candidates = @($candidates) + @([string]$cmd.Source) }
    }
    $seen = @{}
    foreach ($candidate in $candidates) {
        $path = [string]$candidate
        if ([string]::IsNullOrWhiteSpace($path)) { continue }
        if (-not (Test-Path -LiteralPath $path)) {
            $cmd = Get-Command $path -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($null -eq $cmd) { continue }
            $path = [string]$cmd.Source
        }
        $key = $path.ToLowerInvariant()
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = $true
        $probe = Invoke-NativeCapture -FilePath $path -Arguments @('--version')
        if ($probe.exitCode -ne 0) { continue }
        $version = $null
        if ([string]$probe.text -match 'Python\s+(\d+\.\d+(?:\.\d+)?)') { $version = [string]$Matches[1] }
        if (-not $version) { continue }
        return [ordered]@{
            path = $path
            version = $version
            versionText = ([string]$probe.text).Trim()
            ok = $true
        }
    }
    return [ordered]@{ path = $null; version = $null; versionText = $null; ok = $false }
}

function Test-PythonDependencies {
    param([string]$PythonExe)
    if (-not $PythonExe) { return [ordered]@{ ok = $false; error = 'python not found' } }
    Push-Location $script:RepoRoot
    try {
        $probe = Invoke-NativeCapture -FilePath $PythonExe -Arguments @('-B', '-c', 'import arena_console, uvicorn')
        return [ordered]@{
            ok = ($probe.exitCode -eq 0)
            exitCode = $probe.exitCode
            error = $(if ($probe.exitCode -eq 0) { $null } else { ([string]$probe.text).Trim() })
        }
    } finally {
        Pop-Location
    }
}

function Get-NodeState {
    $result = [ordered]@{ found = $false; path = $null; version = $null; versionText = $null; ok = $false }
    $cmd = Get-Command node -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $cmd) { return $result }
    $result.found = $true
    $result.path = [string]$cmd.Source
    $probe = Invoke-NativeCapture -FilePath $result.path -Arguments @('--version')
    $result.versionText = ([string]$probe.text).Trim()
    if ([string]$probe.text -match 'v?(\d+\.\d+(?:\.\d+)?)') { $result.version = [string]$Matches[1] }
    $result.ok = ($probe.exitCode -eq 0) -and ($null -ne $result.version)
    return $result
}

function Get-RebootPendingState {
    $signals = @()
    try {
        if (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') {
            $signals = @($signals) + @('CBS RebootPending')
        }
    } catch { }
    try {
        if (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired') {
            $signals = @($signals) + @('WindowsUpdate RebootRequired')
        }
    } catch { }
    try {
        $pending = @((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' -Name PendingFileRenameOperations -ErrorAction SilentlyContinue).PendingFileRenameOperations)
        if ($pending.Count -gt 0) { $signals = @($signals) + @('PendingFileRenameOperations') }
    } catch { }
    return [ordered]@{ pending = ($signals.Count -gt 0); signals = @($signals) }
}

# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

function Get-PlanData {
    $roundLabel = '<round-id>'
    if ($script:RequestedRoundId) { $roundLabel = $script:RequestedRoundId }
    $deployExe = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1'
    $enableCmd = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Enable-Virtualization.ps1 -SkipWsl -NoDistro'
    $setupCmd = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra\Setup-LabHost.ps1'
    $assetCmd = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\Get-CTFArenaAssets.ps1'
    $vmsCmd = ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra\New-ArenaVms.ps1 -ManifestPath artifacts\rounds\{0}\manifest*.json -BaseVhdx artifacts\images\ubuntu-24.04-arena-base.vhdx -NoStart' -f $roundLabel)
    $consoleCmd = ('python -m {0} --host {1} --port {2}' -f $script:ConsoleModule, $script:ConsoleHost, $script:ConsolePort)
    $vmsWrapper = ('{0} -Phase Vms -RoundId {1}' -f $deployExe, $roundLabel)
    $hostNote = 'Runs only when Hyper-V or the lab network is not already configured; requires an elevated PowerShell.'
    if ($script:AllowRebootFlag) {
        $hostNote += ' -AllowReboot is set, so a required restart is requested through Enable-Virtualization.ps1 -Restart.'
    } else {
        $hostNote += ' A required restart is never scheduled implicitly.'
    }

    $phaseEntries = @()
    $flatCommands = @()

    $preflightCommands = @(
        ('{0} -Phase Preflight' -f $deployExe),
        'powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Check-Readiness.ps1'
    )
    $phaseEntries = @($phaseEntries) + @([ordered]@{
            order = 1
            name = 'Preflight'
            description = 'Check OS, PowerShell, elevation, Hyper-V, virtualization, pending reboot, RAM/disk, Python/Node, ports, assets and SSH key.'
            requiresAdmin = $false
            mayReboot = $false
            mutates = $false
            commands = @($preflightCommands)
        })
    foreach ($c in $preflightCommands) {
        $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Preflight'; command = $c; requiresAdmin = $false; note = 'Read-only checks; report goes to artifacts/deploy unless -DryRun is given.' })
    }

    $hostCommands = @(
        ('{0} -Phase Host' -f $deployExe),
        $enableCmd,
        $setupCmd
    )
    $phaseEntries = @($phaseEntries) + @([ordered]@{
            order = 2
            name = 'Host'
            description = 'Reuse Enable-Virtualization.ps1 and Setup-LabHost.ps1; skip when already configured; never restart unless -AllowReboot is given.'
            requiresAdmin = $true
            mayReboot = $true
            mutates = $true
            commands = @($hostCommands)
        })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Host'; command = $hostCommands[0]; requiresAdmin = $true; note = $hostNote })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Host'; command = $enableCmd; requiresAdmin = $true; note = 'Underlying step: enable Hyper-V only; WSL remains optional.' })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Host'; command = $setupCmd; requiresAdmin = $true; note = 'Underlying step: create Arena-* switches, host IP and firewall rules.' })

    $phaseEntries = @($phaseEntries) + @([ordered]@{
            order = 3
            name = 'Assets'
            description = 'Verify/download/extract the pinned Ubuntu cloud image and qemu-img, then verify or build the 8 GiB base VHDX.'
            requiresAdmin = $false
            mayReboot = $false
            mutates = $true
            commands = @($assetCmd)
        })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Assets'; command = $assetCmd; requiresAdmin = $false; note = 'VerifyOnly/Offline available; download is atomic (.part + SHA-256). Existing VHDX is rebuilt only with -Force.' })

    $phaseEntries = @($phaseEntries) + @([ordered]@{
            order = 4
            name = 'Vms'
            description = 'Create only missing VMs from the selected round manifests; existing VMs are skipped and never deleted or recreated.'
            requiresAdmin = $false
            mayReboot = $false
            mutates = $true
            commands = @($vmsWrapper, $vmsCmd)
        })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Vms'; command = $vmsWrapper; requiresAdmin = $false; note = 'Requires a round selection; if omitted, a round is auto-selected only when exactly one round has manifests.' })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Vms'; command = $vmsCmd; requiresAdmin = $false; note = 'Underlying step: one invocation per manifest with missing VMs; existing VM names are skipped.' })

    $phaseEntries = @($phaseEntries) + @([ordered]@{
            order = 5
            name = 'Console'
            description = 'Check the console health endpoint; skip when healthy, otherwise start it and wait for health. Never stops an existing console.'
            requiresAdmin = $false
            mayReboot = $false
            mutates = $true
            commands = @(('{0} -Phase Console' -f $deployExe), $consoleCmd, ('GET ' + $script:ConsoleUrl))
        })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Console'; command = ('{0} -Phase Console' -f $deployExe); requiresAdmin = $false; note = 'Idempotent health check first; existing console processes are never touched.' })
    $flatCommands = @($flatCommands) + @([ordered]@{ phase = 'Console'; command = $consoleCmd; requiresAdmin = $false; note = ('Underlying step when not healthy; logs and console.pid go to artifacts/deploy/; health URL ' + $script:ConsoleUrl) })

    $prerequisites = @(
        'Windows 11 Pro/Enterprise/Education (build 22000+), PowerShell 5.1+ and Python 3.11+.',
        'Administrator PowerShell is required only when the Host phase must change Hyper-V or the lab host network; a Windows restart may be required after enabling Hyper-V.',
        'About 16 GiB RAM and at least 25 GiB free disk on the repository drive for assets, the VHDX build temp copy and VM disks.',
        'Network access to the pinned Ubuntu cloud-image and qemu-img URLs for a cold Assets run, or pre-seeded files under artifacts/images and artifacts/tools for -Offline.',
        'A round directory artifacts/rounds/<round-id>/ with manifest*.json and seed ISOs (create with infra/prepare_round.py or infra/prepare_ai_round.py) before the Vms phase.',
        'SSH public key at artifacts/secrets/arena_ops_ed25519.pub for round preparation; private keys stay local and are never committed.',
        'Model/API credentials are entered by the operator in the console or provider configuration; this tool never asks for or stores passwords or API keys.',
        'Existing arena-* VMs and artifacts/rounds are preserved; only missing VMs from the selected manifests are created.'
    )
    $notes = @(
        'Plan is read-only and does not probe the host; run -Phase Preflight for actual readiness.',
        'Preflight writes a JSON report under artifacts/deploy/ unless -DryRun is given; Preflight -DryRun performs read-only checks.',
        'Host is idempotent: when Hyper-V and the lab network are already configured, Enable-Virtualization.ps1 and Setup-LabHost.ps1 are not invoked.',
        'Console checks /api/health and never stops or replaces an existing process.',
        '-AllowReboot only affects Host when a restart is actually required; it is never implied.',
        'Gateway, control plane, Ollama and round start/close remain operator steps in docs/runbook.md.'
    )
    $nextSteps = @(
        'Review the prerequisites above.',
        ('Run readiness checks: {0} -Phase Preflight -Json' -f $deployExe),
        ('If Host changes are needed, open an elevated PowerShell and run: {0} -Phase Host' -f $deployExe),
        ('Prepare assets: {0} -Phase Assets' -f $deployExe),
        ('Prepare a round (see docs/runbook.md), then create only missing VMs: {0} -Phase Vms -RoundId <round-id>' -f $deployExe),
        ('Start or verify the console: {0} -Phase Console' -f $deployExe),
        ('Or run the phases in order: {0} -Phase All -RoundId <round-id>' -f $deployExe)
    )
    return [ordered]@{
        mode = 'ordered'
        metaPhases = @('Plan', 'All')
        orderedPhases = @($phaseEntries)
        prerequisites = @($prerequisites)
        commands = @($flatCommands)
        notes = @($notes)
        nextSteps = @($nextSteps)
    }
}

# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------

function Invoke-AssetVerification {
    $res = Invoke-ChildScript -ScriptPath $script:AssetScript -Arguments @('-VerifyOnly', '-Offline', '-Json', '-ConfigPath', $script:ConfigFull)
    $parsed = $null
    try {
        if (-not [string]::IsNullOrWhiteSpace($res.text)) { $parsed = $res.text | ConvertFrom-Json }
    } catch { }
    $ok = ($res.exitCode -eq 0) -and ($null -ne $parsed) -and ([string](Get-JsonProp $parsed 'status' '') -eq 'ok')
    return [ordered]@{
        ok = [bool]$ok
        exitCode = [int]$res.exitCode
        mode = $(if ($null -ne $parsed) { [string](Get-JsonProp $parsed 'status' '') } else { $null })
        failures = @(Get-JsonProp $parsed 'failures' @())
        warnings = @(Get-JsonProp $parsed 'warnings' @())
        parsed = $parsed
    }
}

function Invoke-PreflightPhase {
    param($Report)
    $pf = New-IssueContext
    $isAdmin = Test-IsAdministrator
    $hostState = Get-HostState

    # OS
    $cv = $null
    try { $cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue } catch { }
    $build = 0
    $editionId = ''
    $displayVersion = ''
    if ($null -ne $cv) {
        [void][int]::TryParse([string](Get-JsonProp $cv 'CurrentBuild' '0'), [ref]$build)
        $editionId = [string](Get-JsonProp $cv 'EditionID' '')
        $displayVersion = [string](Get-JsonProp $cv 'DisplayVersion' '')
    }
    $osSupported = ($build -ge $script:MinOsBuild) -and (@($script:SupportedEditions) -contains $editionId)
    $osDetail = [ordered]@{ caption = [string](Get-JsonProp $cv 'ProductName' ''); build = $build; edition = $editionId; displayVersion = $displayVersion; minBuild = $script:MinOsBuild; supportedEditions = @($script:SupportedEditions) }
    if ($osSupported) {
        Add-PreflightCheck -Ctx $pf -Name 'os' -Status 'pass' -Severity 'pass' -Message ("Windows 11 {0} build {1} is supported." -f $editionId, $build) -Detail $osDetail
    } else {
        $osMsg = ("Windows build {0} edition '{1}' is not a supported lab host (need Windows 11 Pro/Enterprise/Education build {2}+)." -f $build, $editionId, $script:MinOsBuild)
        Add-PreflightCheck -Ctx $pf -Name 'os' -Status 'fail' -Severity 'blocker' -Message $osMsg -NextStep 'Use Windows 11 Pro, Enterprise or Education; Hyper-V is not available on Home or on non-Windows hosts.' -Detail $osDetail
    }

    # PowerShell
    $psVersion = $PSVersionTable.PSVersion.ToString()
    $psOk = Test-VersionAtLeast -Actual $psVersion -Minimum $script:MinPowerShell
    if ($psOk) {
        Add-PreflightCheck -Ctx $pf -Name 'powershell' -Status 'pass' -Severity 'pass' -Message ("PowerShell {0} is supported (minimum {1})." -f $psVersion, $script:MinPowerShell) -Detail ([ordered]@{ version = $psVersion; minimum = $script:MinPowerShell })
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'powershell' -Status 'fail' -Severity 'blocker' -Message ("PowerShell {0} is older than the required {1}." -f $psVersion, $script:MinPowerShell) -NextStep 'Run the scripts with Windows PowerShell 5.1 or PowerShell 7.'
    }

    # Python
    $python = Resolve-PythonCommand
    $pythonOk = $false
    if (-not $python.ok) {
        Add-PreflightCheck -Ctx $pf -Name 'python' -Status 'fail' -Severity 'blocker' -Message 'Python was not found (tried -PythonPath, CTF_ARENA_PYTHON, .venv and PATH).' -NextStep 'Install Python 3.11+ and make it available on PATH, or pass -PythonPath.'
    } elseif (-not (Test-VersionAtLeast -Actual ([string]$python.version) -Minimum $script:MinPython)) {
        Add-PreflightCheck -Ctx $pf -Name 'python' -Status 'fail' -Severity 'blocker' -Message ("Python {0} is older than the required {1}." -f $python.version, $script:MinPython) -NextStep 'Install Python 3.11+ (or point -PythonPath at a suitable interpreter).'
    } else {
        $pythonOk = $true
        Add-PreflightCheck -Ctx $pf -Name 'python' -Status 'pass' -Severity 'pass' -Message ("Python {0} found at {1}." -f $python.version, $python.path) -Detail $python
        $deps = Test-PythonDependencies -PythonExe ([string]$python.path)
        if ($deps.ok) {
            Add-PreflightCheck -Ctx $pf -Name 'pythonDeps' -Status 'pass' -Severity 'pass' -Message 'Python can import arena_console and uvicorn with this interpreter.'
        } else {
            Add-PreflightCheck -Ctx $pf -Name 'pythonDeps' -Status 'warn' -Severity 'warning' -Message 'Python cannot import arena_console/uvicorn with this interpreter.' -NextStep 'Run: python -m pip install -r requirements.txt (or use the project .venv).'
        }
    }

    # Node (optional: only used for the JS syntax check / development)
    $node = Get-NodeState
    if ($node.found -and $node.ok -and (Test-VersionAtLeast -Actual ([string]$node.version) -Minimum $script:MinNode)) {
        Add-PreflightCheck -Ctx $pf -Name 'node' -Status 'pass' -Severity 'info' -Message ("Node {0} found (optional, used for JS syntax checks)." -f $node.version)
    } elseif ($node.found) {
        Add-PreflightCheck -Ctx $pf -Name 'node' -Status 'warn' -Severity 'warning' -Message ("Node was found but its version could not be validated (minimum {0})." -f $script:MinNode) -NextStep 'Install Node 18+ if you want to run the JS syntax check; Node is not required to run the lab.'
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'node' -Status 'warn' -Severity 'warning' -Message 'Node.js was not found (optional; only used for JS syntax checks).' -NextStep 'Install Node 18+ for development/CI parity; the lab itself does not need Node.'
    }

    # Hyper-V
    if ($hostState.hyperV.ready) {
        Add-PreflightCheck -Ctx $pf -Name 'hyperv' -Status 'pass' -Severity 'pass' -Message ("Hyper-V is ready: {0} is Running and required cmdlets are available." -f $script:VmmsServiceName) -Detail $hostState.hyperV
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'hyperv' -Status 'fail' -Severity 'blocker' -Message ("Hyper-V is not ready ({0}: {1}; cmdlets: {2})." -f $script:VmmsServiceName, $hostState.hyperV.vmmsStatus, (($hostState.hyperV.cmdlets.Keys | ForEach-Object { "{0}={1}" -f $_, $hostState.hyperV.cmdlets[$_] }) -join ', ')) -NextStep 'Open an elevated PowerShell and run -Phase Host (it enables Hyper-V, then restart Windows if required), or enable Hyper-V manually and reboot.' -RemediableBy 'Host' -Detail $hostState.hyperV
    }

    # Virtualization firmware / hypervisor
    $computerSystem = $null
    $processor = $null
    try { $computerSystem = Get-CimInstance Win32_ComputerSystem -ErrorAction Stop } catch { }
    try { $processor = Get-CimInstance Win32_Processor -ErrorAction Stop | Select-Object -First 1 } catch { }
    $hypervisorPresent = $false
    if ($null -ne $computerSystem) { try { $hypervisorPresent = [bool]$computerSystem.HypervisorPresent } catch { } }
    $virtFirmware = $null
    if ($null -ne $processor) { try { $virtFirmware = $processor.VirtualizationFirmwareEnabled } catch { } }
    $cpuName = ''
    if ($null -ne $processor) { try { $cpuName = [string]$processor.Name } catch { } }
    $virtDetail = [ordered]@{ hypervisorPresent = $hypervisorPresent; virtualizationFirmwareEnabled = $virtFirmware; cpu = $cpuName }
    if ($virtFirmware -eq $false -and -not $hypervisorPresent) {
        Add-PreflightCheck -Ctx $pf -Name 'virtualization' -Status 'fail' -Severity 'blocker' -Message 'CPU virtualization appears disabled in firmware (VirtualizationFirmwareEnabled=False, no hypervisor present).' -NextStep 'Enable Intel VT-x / AMD-V (and SVM) in BIOS/UEFI, then retry.' -Detail $virtDetail
    } elseif ($virtFirmware -eq $false -and $hypervisorPresent) {
        Add-PreflightCheck -Ctx $pf -Name 'virtualization' -Status 'pass' -Severity 'pass' -Message 'A hypervisor is already active; VirtualizationFirmwareEnabled reports False, which is not reliable while Hyper-V/VBS is running.' -Detail $virtDetail
    } elseif ($virtFirmware -eq $true) {
        Add-PreflightCheck -Ctx $pf -Name 'virtualization' -Status 'pass' -Severity 'pass' -Message 'CPU virtualization is reported enabled in firmware.' -Detail $virtDetail
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'virtualization' -Status 'info' -Severity 'info' -Message 'CPU virtualization firmware state could not be read; not treated as a blocker.' -Detail $virtDetail
    }

    # Memory
    $ramGb = $null
    if ($null -ne $computerSystem) {
        try { $ramGb = [math]::Round(([double]$computerSystem.TotalPhysicalMemory) / 1GB, 2) } catch { }
    }
    if ($null -ne $ramGb -and $ramGb -lt $script:MinRamGiB) {
        Add-PreflightCheck -Ctx $pf -Name 'memory' -Status 'fail' -Severity 'blocker' -Message ("Only {0} GiB RAM detected; the lab needs at least {1} GiB." -f $ramGb, $script:MinRamGiB) -NextStep 'Add memory or lower the VM memory plan; do not start the full lab on this host.'
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'memory' -Status 'pass' -Severity 'pass' -Message ("Memory: {0} GiB detected (minimum {1} GiB)." -f $ramGb, $script:MinRamGiB)
    }

    # Disk
    $freeGb = $null
    try {
        $rootPath = [System.IO.Path]::GetPathRoot($script:RepoRoot)
        $driveInfo = New-Object System.IO.DriveInfo -ArgumentList $rootPath
        $freeGb = [math]::Round(([double]$driveInfo.AvailableFreeSpace) / 1GB, 2)
    } catch { }
    if ($null -eq $freeGb) {
        Add-PreflightCheck -Ctx $pf -Name 'disk' -Status 'warn' -Severity 'warning' -Message 'Could not read free disk space for the repository drive.' -NextStep ('Check free space manually; about {0} GiB is recommended.' -f $script:MinFreeDiskGiB)
    } elseif ($freeGb -lt $script:MinFreeDiskGiB) {
        Add-PreflightCheck -Ctx $pf -Name 'disk' -Status 'fail' -Severity 'blocker' -Message ("Only {0} GiB free on the repository drive; at least {1} GiB is recommended for assets, VHDX build temp copy and VM disks." -f $freeGb, $script:MinFreeDiskGiB) -NextStep 'Free disk space before running Assets/Vms.'
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'disk' -Status 'pass' -Severity 'pass' -Message ("Disk: {0} GiB free on the repository drive (minimum {1} GiB)." -f $freeGb, $script:MinFreeDiskGiB)
    }

    # Pending reboot
    $reboot = Get-RebootPendingState
    if ($reboot.pending) {
        Add-PreflightCheck -Ctx $pf -Name 'rebootPending' -Status 'warn' -Severity 'warning' -Message ("Pending restart signal(s) detected: {0}. This can be unrelated pending file cleanup, but reboot before changing Hyper-V or other Windows features." -f ($reboot.signals -join ', ')) -NextStep 'If Host changes are required, restart Windows first; if the lab is already set up, verify the signals before ignoring them.' -Detail $reboot
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'rebootPending' -Status 'pass' -Severity 'pass' -Message 'No common pending-reboot signal was detected.'
    }

    # Elevation / host setup
    if ($isAdmin) {
        Add-PreflightCheck -Ctx $pf -Name 'admin' -Status 'pass' -Severity 'pass' -Message 'Running elevated; Host changes are allowed if needed.'
    } elseif ($hostState.configured) {
        Add-PreflightCheck -Ctx $pf -Name 'admin' -Status 'warn' -Severity 'warning' -Message 'Running non-elevated. Hyper-V and the lab host network are already configured, so Host will be skipped; elevation is only needed for future Host changes.' -NextStep 'If Host needs changes, reopen PowerShell as Administrator.'
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'admin' -Status 'fail' -Severity 'blocker' -Message 'Running non-elevated and Host changes are required (Hyper-V and/or lab network are not configured).' -NextStep 'Open PowerShell as Administrator and run: powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Host' -RemediableBy 'Host'
    }
    if ($hostState.configured) {
        Add-PreflightCheck -Ctx $pf -Name 'hostSetup' -Status 'pass' -Severity 'pass' -Message 'Lab host network is configured (Arena-* switches and types, host IP/prefix, firewall rules).' -Detail $hostState.network
    } elseif ($isAdmin) {
        Add-PreflightCheck -Ctx $pf -Name 'hostSetup' -Status 'warn' -Severity 'warning' -Message 'The lab host network is not fully configured; Host will run Setup-LabHost.ps1.' -NextStep 'Let the Host phase configure it from this elevated PowerShell.' -RemediableBy 'Host' -Detail $hostState.network
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'hostSetup' -Status 'info' -Severity 'info' -Message 'The lab host network is not fully configured; see the admin/hyperv blockers and Host phase.' -Detail $hostState.network
    }

    # Console port and health
    $consoleHealth = Get-ConsoleHealth
    $consoleListeners = @(Get-PortListeners -Port $script:ConsolePort)
    $consoleDetail = [ordered]@{ health = $consoleHealth; listeningPids = @($consoleListeners); port = $script:ConsolePort }
    if ($consoleHealth.healthy) {
        Add-PreflightCheck -Ctx $pf -Name 'consolePort' -Status 'pass' -Severity 'pass' -Message ("Console is already healthy at {0} (version {1}); Console will skip starting it." -f $script:ConsoleUrl, $consoleHealth.version) -Detail $consoleDetail
    } elseif ($consoleListeners.Count -gt 0) {
        Add-PreflightCheck -Ctx $pf -Name 'consolePort' -Status 'fail' -Severity 'blocker' -Message ("TCP {0} is in use by process(es) {1}, but {2} is not a healthy CTF Arena console." -f $script:ConsolePort, ($consoleListeners -join ', '), $script:ConsoleUrl) -NextStep 'Do not kill unknown processes. Stop the conflicting service manually or change console.port in deploy/deploy.config.json, then retry.' -Detail $consoleDetail
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'consolePort' -Status 'pass' -Severity 'pass' -Message ("TCP {0} is free; Console will start the local console when requested." -f $script:ConsolePort) -Detail $consoleDetail
    }

    # Service ports and Ollama (informational unless something unexpected is listening)
    foreach ($port in @($script:ServicePorts)) {
        $pids = @(Get-PortListeners -Port $port)
        if ($pids.Count -gt 0) {
            Add-PreflightCheck -Ctx $pf -Name ("servicePort{0}" -f $port) -Status 'warn' -Severity 'warning' -Message ("TCP {0} is already listening (pid {1}); make sure it is the intended gateway/control-plane service. Deploy does not manage or stop it." -f $port, ($pids -join ', ')) -NextStep 'Verify the running service; stop or reconfigure it manually if it is stale.'
        } else {
            Add-PreflightCheck -Ctx $pf -Name ("servicePort{0}" -f $port) -Status 'info' -Severity 'info' -Message ("TCP {0} is free (gateway/control-plane are started separately by the operator)." -f $port)
        }
    }
    $ollamaPids = @(Get-PortListeners -Port $script:OllamaPort)
    if ($ollamaPids.Count -gt 0) {
        Add-PreflightCheck -Ctx $pf -Name 'ollamaPort' -Status 'info' -Severity 'info' -Message ("TCP {0} is listening (Ollama or another service, pid {1})." -f $script:OllamaPort, ($ollamaPids -join ', '))
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'ollamaPort' -Status 'info' -Severity 'info' -Message ("TCP {0} is not listening; use local Ollama only after starting it, or configure an external OpenAI-compatible API." -f $script:OllamaPort)
    }

    # Assets (missing assets are auto-remediable by the Assets phase, so this is a warning)
    $assetResult = Invoke-AssetVerification
    $assetSummary = [ordered]@{
        ok = $assetResult.ok
        exitCode = $assetResult.exitCode
        status = $assetResult.mode
        failures = @($assetResult.failures)
        warnings = @($assetResult.warnings)
    }
    if ($assetResult.ok) {
        Add-PreflightCheck -Ctx $pf -Name 'assets' -Status 'pass' -Severity 'pass' -Message 'Pinned assets verified (SHA256SUMS, Ubuntu cloud image, qemu-img, base VHDX).' -Detail $assetSummary
    } else {
        $firstFailure = 'see asset verification details'
        if (@($assetResult.failures).Count -gt 0) { $firstFailure = [string]@($assetResult.failures)[0] }
        Add-PreflightCheck -Ctx $pf -Name 'assets' -Status 'warn' -Severity 'warning' -Message ("Assets are not fully verified: {0}" -f $firstFailure) -NextStep 'Run: powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Assets (or scripts\Get-CTFArenaAssets.ps1 -VerifyOnly -Offline for details).' -RemediableBy 'Assets' -Detail $assetSummary
    }

    # SSH public key (needed to prepare rounds; never printed)
    $sshPath = Resolve-RepoPath $script:SshPubkeyFile
    $sshOk = $false
    if ($sshPath -and (Test-Path -LiteralPath $sshPath)) {
        try {
            $pub = (Get-Content -LiteralPath $sshPath -Raw -ErrorAction Stop).Trim()
            $sshOk = ($pub -match '^(ssh-ed25519|ssh-rsa|ecdsa-sha2-|sk-ssh-ed25519@)' -and $pub.Length -gt 20)
        } catch { }
    }
    if ($sshOk) {
        Add-PreflightCheck -Ctx $pf -Name 'sshKey' -Status 'pass' -Severity 'pass' -Message ("SSH public key found: {0}" -f $script:SshPubkeyFile)
    } else {
        Add-PreflightCheck -Ctx $pf -Name 'sshKey' -Status 'warn' -Severity 'warning' -Message ("SSH public key is missing or not a valid OpenSSH public key: {0}" -f $script:SshPubkeyFile) -NextStep 'Create an ed25519 key pair under artifacts/secrets/ before preparing rounds (for example: ssh-keygen -t ed25519 -f artifacts/secrets/arena_ops_ed25519). Never commit private keys.'
    }

    # WSL is optional; readiness is checked by bootstrap/Check-Readiness.ps1
    Add-PreflightCheck -Ctx $pf -Name 'wsl' -Status 'info' -Severity 'info' -Message 'WSL is optional and is not required by Deploy; use bootstrap\Check-Readiness.ps1 or -RequireWsl to enforce it.'

    $blockerCount = @($pf['blockers']).Count
    $warningCount = @($pf['warnings']).Count
    $manualCount = @($pf['manualActions']).Count
    $status = 'ok'
    $exitCode = 0
    if ($blockerCount -gt 0) { $status = 'blocked'; $exitCode = 2 }

    $Report.phases['Preflight'] = [ordered]@{
        status = $status
        exitCode = $exitCode
        labReady = ($blockerCount -eq 0)
        isAdmin = $isAdmin
        host = $hostState
        python = $python
        node = $node
        console = $consoleHealth
        assets = $assetSummary
        checks = @($pf['checks'])
        blockers = @($pf['blockers'])
        warnings = @($pf['warnings'])
        manualActions = @($pf['manualActions'])
        nextSteps = @($pf['nextSteps'])
    }
    $summary = ''
    if ($exitCode -eq 0) {
        $summary = ("Preflight passed with {0} warning(s) and {1} manual action(s)." -f $warningCount, $manualCount)
    } else {
        $summary = ("Preflight found {0} hard blocker(s), {1} warning(s) and {2} manual action(s)." -f $blockerCount, $warningCount, $manualCount)
    }
    return New-PhaseResult -ExitCode $exitCode -Status $status -Summary $summary
}

# ---------------------------------------------------------------------------
# Host
# ---------------------------------------------------------------------------

function Invoke-HostPhase {
    param($Report, [switch]$DryRunMode)
    $phase = [ordered]@{
        status = 'planned'
        dryRun = [bool]$DryRunMode
        alreadyConfigured = $false
        hyperVReady = $false
        isAdmin = $false
        allowReboot = $script:AllowRebootFlag
        commands = @()
        actions = @()
        outputTail = @()
        humanLines = @()
        state = $null
    }
    $state = Get-HostState
    $isAdmin = Test-IsAdministrator
    $phase.alreadyConfigured = $state.configured
    $phase.hyperVReady = $state.hyperV.ready
    $phase.isAdmin = $isAdmin
    $phase.state = $state
    $enableCmd = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Enable-Virtualization.ps1 -SkipWsl -NoDistro'
    $setupCmd = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra\Setup-LabHost.ps1'

    if ($state.configured) {
        $phase.status = 'alreadyConfigured'
        $phase.actions = @($phase.actions) + @([ordered]@{ name = 'host'; action = 'skip'; status = 'skipped'; message = 'Hyper-V and the lab host network are already configured; Enable-Virtualization.ps1 and Setup-LabHost.ps1 were not run.' })
        $phase.humanLines = @($phase.humanLines) + @('[ok] Host already configured (Hyper-V, Arena-* switches/types, host IP, firewall rules); skipped.')
        $Report.phases['Host'] = $phase
        if ($DryRunMode) { return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Host is already configured; dry-run would skip it.' }
        return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary 'Host is already configured; nothing to do.'
    }

    if ($DryRunMode) {
        if (-not $state.hyperV.ready) {
            $phase.commands = @($phase.commands) + @([ordered]@{ command = $enableCmd; requiresAdmin = $true; note = 'enable Hyper-V only; WSL stays optional' })
        }
        $networkNeeded = -not ($state.network.switchesOk -and $state.network.hostIpOk -and $state.network.firewallOk)
        if ($networkNeeded) {
            $phase.commands = @($phase.commands) + @([ordered]@{ command = $setupCmd; requiresAdmin = $true; note = 'create Arena-* switches, host IP and firewall rules' })
        }
        $phase.status = 'wouldRun'
        $phase.actions = @($phase.actions) + @([ordered]@{ name = 'host'; action = 'plan'; status = 'planned'; message = 'would configure Hyper-V and/or the lab host network (requires elevation)' })
        $phase.humanLines = @($phase.humanLines) + @('[plan] Host changes are needed; would run:')
        foreach ($c in @($phase.commands)) { $phase.humanLines = @($phase.humanLines) + @('       ' + [string]$c['command']) }
        if (-not $isAdmin) { $phase.humanLines = @($phase.humanLines) + @('       Note: elevation is required to perform these steps.') }
        $Report.phases['Host'] = $phase
        return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Dry-run: Host would configure Hyper-V and/or the lab network.'
    }

    if (-not $isAdmin) {
        $phase.status = 'blocked'
        $msg = 'Administrator rights are required to configure Hyper-V or the lab host network.'
        $next = 'Open PowerShell as Administrator, then run: powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Host'
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'admin' -Message $msg -NextStep $next -RemediableBy 'Host'
        $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg) + @('       Next: ' + $next)
        $Report.phases['Host'] = $phase
        return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
    }

    if (-not $state.hyperV.ready) {
        $res = Invoke-ChildScript -ScriptPath $script:EnableVirtScript -Arguments @('-SkipWsl', '-NoDistro')
        $actionStatus = 'failed'
        if ($res.exitCode -eq 0) { $actionStatus = 'ok' }
        $phase.actions = @($phase.actions) + @([ordered]@{ name = 'Enable-Virtualization'; action = 'run'; status = $actionStatus; exitCode = $res.exitCode; command = $enableCmd })
        $phase.outputTail = @($res.lines | Select-Object -Last 25)
        if ($res.exitCode -ne 0) {
            $phase.status = 'error'
            $msg = ("Enable-Virtualization.ps1 failed with exit code {0}." -f $res.exitCode)
            Add-Issue -Ctx $Report -Kind 'blocker' -Id 'hostEnableFailed' -Message $msg -NextStep 'Inspect the child output in the report and run bootstrap\Enable-Virtualization.ps1 manually from an elevated PowerShell.'
            $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg)
            $Report.phases['Host'] = $phase
            return New-PhaseResult -ExitCode 1 -Status 'error' -Summary $msg
        }
        $phase.humanLines = @($phase.humanLines) + @('[ok] Enable-Virtualization.ps1 ran (Hyper-V only; WSL left optional).')
        $state = Get-HostState
        $phase.state = $state
        if (-not $state.hyperV.ready) {
            if ($script:AllowRebootFlag) {
                $res2 = Invoke-ChildScript -ScriptPath $script:EnableVirtScript -Arguments @('-SkipWsl', '-NoDistro', '-Restart')
                $scheduled = ($res2.exitCode -eq 0)
                $phase.actions = @($phase.actions) + @([ordered]@{ name = 'Enable-Virtualization'; action = 'restart'; status = $(if ($scheduled) { 'ok' } else { 'failed' }); exitCode = $res2.exitCode; command = ($enableCmd + ' -Restart') })
                $phase.outputTail = @($res2.lines | Select-Object -Last 25)
                $phase['rebootScheduled'] = $scheduled
                if ($scheduled) {
                    $msg = 'Hyper-V needs a Windows restart; a restart was requested because -AllowReboot was given (Windows should reboot within 15 seconds).'
                } else {
                    $msg = 'Hyper-V needs a Windows restart and the restart request failed.'
                }
                Add-Issue -Ctx $Report -Kind 'blocker' -Id 'reboot' -Message $msg -NextStep 'After the restart, run -Phase Host (or -Phase All) again to finish host setup.'
                $phase.status = 'blocked'
                $phase.humanLines = @($phase.humanLines) + @('[!] ' + $msg)
                $Report.phases['Host'] = $phase
                return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
            }
            $msg = 'Hyper-V is enabled (or pending) but a Windows restart is still required before VMs can be used.'
            Add-Issue -Ctx $Report -Kind 'blocker' -Id 'reboot' -Message $msg -NextStep 'Restart Windows (or re-run -Phase Host with -AllowReboot), then run -Phase Host or -Phase All again.'
            $phase.status = 'blocked'
            $phase.humanLines = @($phase.humanLines) + @('[!] ' + $msg)
            $Report.phases['Host'] = $phase
            return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
        }
    }

    $networkNeeded = -not ($state.network.switchesOk -and $state.network.hostIpOk -and $state.network.firewallOk)
    if ($networkNeeded) {
        $res = Invoke-ChildScript -ScriptPath $script:SetupHostScript -Arguments @()
        $actionStatus = 'failed'
        if ($res.exitCode -eq 0) { $actionStatus = 'ok' }
        $phase.actions = @($phase.actions) + @([ordered]@{ name = 'Setup-LabHost'; action = 'run'; status = $actionStatus; exitCode = $res.exitCode; command = $setupCmd })
        $phase.outputTail = @($res.lines | Select-Object -Last 25)
        if ($res.exitCode -ne 0) {
            $phase.status = 'error'
            $msg = ("Setup-LabHost.ps1 failed with exit code {0}." -f $res.exitCode)
            Add-Issue -Ctx $Report -Kind 'blocker' -Id 'hostSetupFailed' -Message $msg -NextStep 'Inspect the child output in the report and run infra\Setup-LabHost.ps1 manually from an elevated PowerShell.'
            $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg)
            $Report.phases['Host'] = $phase
            return New-PhaseResult -ExitCode 1 -Status 'error' -Summary $msg
        }
        $phase.humanLines = @($phase.humanLines) + @('[ok] Setup-LabHost.ps1 ran (lab switches, host IP and firewall rules).')
        $state = Get-HostState
        $phase.state = $state
        if (-not $state.configured) {
            $phase.status = 'blocked'
            $msg = 'Setup-LabHost.ps1 finished, but the lab host network is not fully configured.'
            Add-Issue -Ctx $Report -Kind 'blocker' -Id 'hostSetupIncomplete' -Message $msg -NextStep 'Inspect the child output and host state in the report, then run infra\Setup-LabHost.ps1 manually as Administrator.'
            $phase.humanLines = @($phase.humanLines) + @('[!] ' + $msg)
            $Report.phases['Host'] = $phase
            return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
        }
    }

    $phase.status = 'ok'
    $phase.hyperVReady = $state.hyperV.ready
    $phase.alreadyConfigured = $state.configured
    $phase.state = $state
    $phase.humanLines = @($phase.humanLines) + @('[ok] Host configured and verified.')
    $Report.phases['Host'] = $phase
    return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary 'Host configured.'
}

# ---------------------------------------------------------------------------
# Assets
# ---------------------------------------------------------------------------

function Invoke-AssetsPhase {
    param($Report, [switch]$DryRunMode)
    $phase = [ordered]@{
        status = 'planned'
        dryRun = [bool]$DryRunMode
        humanLines = @()
        actions = @()
        warnings = @()
        failures = @()
        result = $null
    }
    if ($DryRunMode) {
        $phase.status = 'planned'
        $phase.humanLines = @(
            '[plan] Assets would verify local caches, download missing pinned files (SHA256SUMS, Ubuntu cloud image, qemu-img archive), extract qemu-img and verify/build the base VHDX if missing.',
            ('       Image: {0}' -f $script:CloudImagePath),
            ('       Base VHDX: {0}' -f $script:BaseVhdxPath)
        )
        $Report.phases['Assets'] = $phase
        return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Dry-run: Assets would verify/download/extract/convert as needed.'
    }
    $res = Invoke-ChildScript -ScriptPath $script:AssetScript -Arguments @('-Json', '-ConfigPath', $script:ConfigFull)
    $parsed = $null
    try {
        if (-not [string]::IsNullOrWhiteSpace($res.text)) { $parsed = $res.text | ConvertFrom-Json }
    } catch { }
    $phase.result = $parsed
    $phase['exitCode'] = $res.exitCode
    if ($null -ne $parsed) {
        $phase.actions = @(Get-JsonProp $parsed 'actions' @())
        $phase.warnings = @(Get-JsonProp $parsed 'warnings' @())
        $phase.failures = @(Get-JsonProp $parsed 'failures' @())
        foreach ($w in @($phase.warnings)) { Add-Issue -Ctx $Report -Kind 'warning' -Id 'assets' -Message ([string]$w) }
        foreach ($f in @($phase.failures)) {
            Add-Issue -Ctx $Report -Kind 'blocker' -Id 'assets' -Message ([string]$f) -NextStep 'Fix the asset problem, then run -Phase Assets again (or inspect with scripts\Get-CTFArenaAssets.ps1 -VerifyOnly -Offline).'
        }
        foreach ($a in @($phase.actions)) {
            $phase.humanLines = @($phase.humanLines) + @(("  [{0}] {1}: {2}" -f $a.status, $a.action, $a.message))
        }
    }
    if ($res.exitCode -eq 0 -and $null -ne $parsed -and ([string](Get-JsonProp $parsed 'status' '')) -eq 'ok') {
        $phase.status = 'ok'
        $phase.humanLines = @('[ok] Assets are verified and ready.') + @($phase.humanLines | Select-Object -Last 20)
        $Report.phases['Assets'] = $phase
        return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary 'Assets are ready.'
    }
    $phase.status = 'failed'
    if (@($phase.failures).Count -eq 0) {
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'assets' -Message ("Asset script failed with exit code {0} and no parsed failure list." -f $res.exitCode) -NextStep 'Run scripts\Get-CTFArenaAssets.ps1 -VerifyOnly -Offline -Json to inspect the asset state.'
    }
    $phase.humanLines = @($phase.humanLines) + @(("[FAIL] Asset preparation failed (exit {0}); inspect the actions and the deploy report." -f $res.exitCode))
    $Report.phases['Assets'] = $phase
    if ($res.exitCode -eq 1) { return New-PhaseResult -ExitCode 1 -Status 'error' -Summary 'Asset preparation hit an unexpected error.' }
    return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary 'Asset preparation failed; see the report.'
}

# ---------------------------------------------------------------------------
# Vms
# ---------------------------------------------------------------------------

function Resolve-RoundSelection {
    param([string]$RequestedRoundId)
    $result = [ordered]@{
        status = 'none'
        roundId = $null
        manifests = @()
        candidates = @()
        message = ''
    }
    $roundsDir = $script:RoundsDir
    if (-not (Test-Path -LiteralPath $roundsDir)) {
        $result.status = 'none'
        $result.message = ("Round directory does not exist: {0}" -f $roundsDir)
        return $result
    }
    $roundDirs = @(Get-ChildItem -LiteralPath $roundsDir -Directory -ErrorAction SilentlyContinue | Sort-Object Name)
    $roundsWith = @()
    foreach ($dir in $roundDirs) {
        $manifestsHere = @(Get-ChildItem -LiteralPath $dir.FullName -Filter 'manifest*.json' -File -ErrorAction SilentlyContinue)
        if ($manifestsHere.Count -gt 0) { $roundsWith = @($roundsWith) + @([string]$dir.Name) }
    }
    $result.candidates = @($roundsWith)
    if ($RequestedRoundId) {
        if (($RequestedRoundId -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') -or ($RequestedRoundId -match '\.\.')) {
            $result.status = 'invalid'
            $result.message = ("Invalid -RoundId '{0}': use only letters, digits, dot, dash and underscore (no path separators)." -f $RequestedRoundId)
            return $result
        }
        $dir = Join-Path $roundsDir $RequestedRoundId
        if (-not (Test-Path -LiteralPath $dir)) {
            $result.status = 'notFound'
            $result.message = ("Round directory not found: {0}" -f $dir)
            return $result
        }
        $manifests = @(Get-ChildItem -LiteralPath $dir -Filter 'manifest*.json' -File -ErrorAction SilentlyContinue | Sort-Object Name)
        if ($manifests.Count -eq 0) {
            $result.status = 'noManifests'
            $result.message = ("No manifest*.json files found under {0}" -f $dir)
            return $result
        }
        $result.status = 'selected'
        $result.roundId = $RequestedRoundId
        $result.manifests = @($manifests | ForEach-Object { $_.FullName })
        return $result
    }
    if ($roundsWith.Count -eq 1) {
        $only = [string]$roundsWith[0]
        $dir = Join-Path $roundsDir $only
        $manifests = @(Get-ChildItem -LiteralPath $dir -Filter 'manifest*.json' -File -ErrorAction SilentlyContinue | Sort-Object Name)
        $result.status = 'selected'
        $result.roundId = $only
        $result.manifests = @($manifests | ForEach-Object { $_.FullName })
        $result.message = ("Auto-selected the only round with manifests: {0}" -f $only)
        return $result
    }
    if ($roundsWith.Count -eq 0) {
        $result.status = 'none'
        $result.message = ("No round manifests found under {0}" -f $roundsDir)
    } else {
        $result.status = 'ambiguous'
        $result.message = ("Multiple rounds have manifests ({0}); pass -RoundId to choose one." -f ($roundsWith -join ', '))
    }
    return $result
}

function Invoke-VmsPhase {
    param($Report, [switch]$DryRunMode)
    $phase = [ordered]@{
        status = 'planned'
        dryRun = [bool]$DryRunMode
        roundId = $null
        manifests = @()
        vms = @()
        existingCount = 0
        missingCount = 0
        created = @()
        commands = @()
        humanLines = @()
        selection = $null
        needsRound = $false
    }
    $selection = Resolve-RoundSelection -RequestedRoundId $script:RequestedRoundId
    $phase.selection = [ordered]@{ status = $selection.status; message = $selection.message; candidates = @($selection.candidates) }
    if ($selection.status -ne 'selected') {
        $phase.needsRound = $true
        if ($DryRunMode) {
            $phase.status = 'needsRound'
            $phase.humanLines = @(
                ('[plan] Vms would be skipped: {0}' -f $selection.message),
                '       Pass -RoundId <id> (and create the round first if needed) to create missing VMs in a non-dry-run.'
            )
            $Report.phases['Vms'] = $phase
            return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary ('Dry-run: Vms needs a round selection. ' + $selection.message)
        }
        $phase.status = 'blocked'
        $next = 'Create a round (for example: python infra\prepare_round.py --round-id <id> --out artifacts\rounds\<id>), then run: powershell.exe -NoProfile -ExecutionPolicy Bypass -File bootstrap\Deploy-CTFArena.ps1 -Phase Vms -RoundId <id>'
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'round' -Message $selection.message -NextStep $next
        $phase.humanLines = @(('[FAIL] ' + $selection.message), ('       Next: ' + $next))
        $Report.phases['Vms'] = $phase
        return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary ('Vms blocked: ' + $selection.message)
    }

    $roundId = [string]$selection.roundId
    $phase.roundId = $roundId
    $phase.manifests = @($selection.manifests)
    $basePath = $script:BaseVhdxPath

    $hostVms = @()
    $vmQueryOk = $true
    $vmQueryError = $null
    try {
        $hostVms = @(Get-VM -ErrorAction Stop)
    } catch {
        $vmQueryOk = $false
        $vmQueryError = $_.Exception.Message
    }
    $phase['vmQueryOk'] = $vmQueryOk
    if (-not $vmQueryOk) { $phase['vmQueryError'] = $vmQueryError }

    $allInfos = @()
    $manifestPlans = @()
    $parseErrors = @()
    foreach ($manifestPath in @($phase.manifests)) {
        $manifest = $null
        try {
            $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
        } catch {
            $parseErrors = @($parseErrors) + @(("Could not parse manifest {0}: {1}" -f $manifestPath, $_.Exception.Message))
            continue
        }
        $manifestDir = Split-Path -Parent $manifestPath
        $vmList = @(Get-JsonProp $manifest 'vms' @())
        $infos = @()
        foreach ($vm in @($vmList)) {
            $name = [string](Get-JsonProp $vm 'name' '')
            if (-not $name) { continue }
            $exists = $false
            $vmState = $null
            if ($vmQueryOk) {
                foreach ($existingVm in $hostVms) {
                    if ([string]$existingVm.Name -eq $name) { $exists = $true; $vmState = [string]$existingVm.State; break }
                }
            }
            $diskRel = ([string](Get-JsonProp $vm 'disk' '')).Replace('/', '\')
            $seedRel = ([string](Get-JsonProp $vm 'seed_iso' '')).Replace('/', '\')
            $diskPath = Join-Path $manifestDir $diskRel
            $seedPath = Join-Path $manifestDir $seedRel
            $info = [ordered]@{
                name = $name
                role = [string](Get-JsonProp $vm 'role' '')
                manifest = $manifestPath
                exists = $exists
                state = $vmState
                disk = $diskPath
                diskExists = (Test-Path -LiteralPath $diskPath)
                seedIso = $seedPath
                seedIsoExists = (Test-Path -LiteralPath $seedPath)
            }
            $infos = @($infos) + @($info)
            $allInfos = @($allInfos) + @($info)
        }
        $manifestPlans = @($manifestPlans) + @([ordered]@{ manifestPath = $manifestPath; vms = @($infos) })
    }
    $phase.vms = @($allInfos)
    $phase['manifestPlans'] = @($manifestPlans)
    if ($parseErrors.Count -gt 0) {
        $phase.status = 'blocked'
        $msg = ($parseErrors -join '; ')
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'manifest' -Message $msg -NextStep 'Fix or regenerate the round manifests with the round preparation scripts.'
        $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg)
        $Report.phases['Vms'] = $phase
        if ($DryRunMode) { return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Dry-run: Vms found unreadable manifests.' }
        return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
    }

    $existing = @($allInfos | Where-Object { $_.exists })
    $missing = @($allInfos | Where-Object { -not $_.exists })
    $phase.existingCount = $existing.Count
    $phase.missingCount = $missing.Count
    $phase.humanLines = @($phase.humanLines) + @(("[..] Round {0}: {1} manifest(s), {2} VM(s) total; {3} already exist, {4} missing." -f $roundId, @($phase.manifests).Count, $allInfos.Count, $existing.Count, $missing.Count))
    if (-not $vmQueryOk) {
        $phase.humanLines = @($phase.humanLines) + @(("[warn] Could not query existing VMs: {0}" -f $vmQueryError))
    }
    if ($allInfos.Count -eq 0) {
        $phase.status = 'blocked'
        $msg = ("No VMs are described by the selected manifests for round {0}." -f $roundId)
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'vmsEmpty' -Message $msg -NextStep 'Regenerate the round manifests so they contain a non-empty vms list.'
        $Report.phases['Vms'] = $phase
        if ($DryRunMode) { return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Dry-run: no VMs described by selected manifests.' }
        return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
    }
    foreach ($info in $allInfos) {
        $stateLabel = 'missing'
        if ($info.exists) { $stateLabel = ("exists ({0}); left untouched" -f $info.state) }
        $phase.humanLines = @($phase.humanLines) + @(("       {0,-18} {1}" -f $info.name, $stateLabel))
    }

    if ($missing.Count -eq 0) {
        $phase.status = 'allVmsExist'
        $phase.humanLines = @($phase.humanLines) + @('[ok] All VMs in the selected manifests already exist; New-ArenaVms.ps1 was not invoked. Existing VMs are never deleted or recreated.')
        $Report.phases['Vms'] = $phase
        if ($DryRunMode) { return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Dry-run: all VMs already exist; nothing would be created.' }
        return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary 'All VMs already exist; nothing to create.'
    }

    # Determine which manifests actually have missing VMs and build commands.
    $manifestsToRun = @()
    foreach ($plan in @($manifestPlans)) {
        $missingHere = @($plan['vms'] | Where-Object { -not $_.exists })
        if ($missingHere.Count -gt 0) { $manifestsToRun = @($manifestsToRun) + @($plan) }
    }
    foreach ($plan in @($manifestsToRun)) {
        $cmd = ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra\New-ArenaVms.ps1 -ManifestPath {0} -BaseVhdx {1} -NoStart' -f $plan['manifestPath'], $basePath)
        $phase.commands = @($phase.commands) + @([ordered]@{ manifestPath = $plan['manifestPath']; command = $cmd })
        $phase.humanLines = @($phase.humanLines) + @(('       would create missing VMs from {0}' -f (Split-Path -Leaf ([string]$plan['manifestPath']))))
    }

    # Prerequisites for creating missing VMs.
    $prereqProblems = @()
    if (-not $vmQueryOk) { $prereqProblems = @($prereqProblems) + @(("Unable to query Hyper-V VMs: {0}" -f $vmQueryError)) }
    $missingSeed = @($missing | Where-Object { -not $_.seedIsoExists })
    if ($missingSeed.Count -gt 0) {
        $prereqProblems = @($prereqProblems) + @(("Seed ISO missing for: {0}" -f (($missingSeed | ForEach-Object { $_.name }) -join ', ')))
    }
    if (-not (Test-Path -LiteralPath $basePath)) {
        $prereqProblems = @($prereqProblems) + @(("Base VHDX missing: {0}" -f $basePath))
    }
    $hypervState = Test-HyperVReady
    if (-not $hypervState.ready) {
        $prereqProblems = @($prereqProblems) + @('Hyper-V is not ready.')
    }
    $phase['prereqProblems'] = @($prereqProblems)

    if ($DryRunMode) {
        if ($prereqProblems.Count -gt 0) {
            $phase.humanLines = @($phase.humanLines) + @('[plan] Prerequisites for creating missing VMs are not met yet:')
            foreach ($p in @($prereqProblems)) { $phase.humanLines = @($phase.humanLines) + @('       - ' + [string]$p) }
        }
        $phase.humanLines = @($phase.humanLines) + @('[plan] Dry-run would call New-ArenaVms.ps1 only for manifests with missing VMs; existing VMs would be skipped by name.')
        $phase.status = 'planned'
        $Report.phases['Vms'] = $phase
        return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary ('Dry-run: Vms would create {0} missing VM(s); existing VMs untouched.' -f $missing.Count)
    }

    if ($prereqProblems.Count -gt 0) {
        $phase.status = 'blocked'
        $msg = ('Cannot create missing VMs: ' + ($prereqProblems -join '; '))
        $next = 'Run -Phase Host (if Hyper-V is not ready), -Phase Assets (if the base VHDX is missing), or regenerate the round seeds; then retry -Phase Vms -RoundId <id>.'
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'vmsPrereq' -Message $msg -NextStep $next
        $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg)
        $Report.phases['Vms'] = $phase
        return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
    }

    $created = @()
    foreach ($plan in @($manifestsToRun)) {
        $manifestPath = [string]$plan['manifestPath']
        $res = Invoke-ChildScript -ScriptPath $script:NewVmsScript -Arguments @('-ManifestPath', $manifestPath, '-BaseVhdx', $basePath, '-NoStart')
        $actionStatus = 'failed'
        if ($res.exitCode -eq 0) { $actionStatus = 'ok' }
        $phase['commands'] = @($phase.commands) + @([ordered]@{ manifestPath = $manifestPath; command = ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File infra\New-ArenaVms.ps1 -ManifestPath {0} -BaseVhdx {1} -NoStart' -f $manifestPath, $basePath); exitCode = $res.exitCode; status = $actionStatus; engine = 'ChildScript' })
        if ($res.exitCode -ne 0) {
            $phase.status = 'error'
            $phase['outputTail'] = @($res.lines | Select-Object -Last 30)
            $msg = ("New-ArenaVms.ps1 failed for {0} (exit {1})." -f (Split-Path -Leaf $manifestPath), $res.exitCode)
            Add-Issue -Ctx $Report -Kind 'blocker' -Id 'vmsCreateFailed' -Message $msg -NextStep 'Inspect the child output in the report; existing VMs were not modified. Fix the reported problem and retry -Phase Vms -RoundId <id>.'
            $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg)
            $Report.phases['Vms'] = $phase
            return New-PhaseResult -ExitCode 1 -Status 'error' -Summary $msg
        }
        $phase.humanLines = @($phase.humanLines) + @(('[ok] New-ArenaVms.ps1 processed {0} (existing names were skipped by the script).' -f (Split-Path -Leaf $manifestPath)))
    }

    try {
        $afterVms = @(Get-VM -ErrorAction Stop)
    } catch {
        $afterVms = @()
    }
    foreach ($info in @($missing)) {
        $nowExists = $false
        foreach ($vm in $afterVms) {
            if ([string]$vm.Name -eq [string]$info.name) { $nowExists = $true; break }
        }
        if ($nowExists) { $created = @($created) + @([string]$info.name) }
    }
    $phase.created = @($created)
    $stillMissing = @()
    foreach ($info in @($missing)) { if ($created -notcontains [string]$info.name) { $stillMissing = @($stillMissing) + @([string]$info.name) } }
    if ($stillMissing.Count -gt 0) {
        $phase.status = 'error'
        $msg = ('New-ArenaVms.ps1 completed but these VMs are still missing: {0}' -f ($stillMissing -join ', '))
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'vmsStillMissing' -Message $msg -NextStep 'Inspect the child output and Hyper-V state in the report; retry -Phase Vms -RoundId <id>.'
        $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg)
        $Report.phases['Vms'] = $phase
        return New-PhaseResult -ExitCode 1 -Status 'error' -Summary $msg
    }
    $phase.status = 'ok'
    $phase.humanLines = @($phase.humanLines) + @(('[ok] Created {0} VM(s): {1}. Existing VMs were not modified. VMs are left stopped.' -f $created.Count, ($created -join ', ')))
    $Report.phases['Vms'] = $phase
    return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary ('Created {0} VM(s); existing VMs untouched.' -f $created.Count)
}

# ---------------------------------------------------------------------------
# Console
# ---------------------------------------------------------------------------

function Invoke-ConsolePhase {
    param($Report, [switch]$DryRunMode)
    $phase = [ordered]@{
        status = 'planned'
        dryRun = [bool]$DryRunMode
        url = $script:ConsoleUrl
        action = 'none'
        healthy = $false
        pid = $null
        humanLines = @()
        logs = @()
        python = $null
    }
    $health = Get-ConsoleHealth
    $phase['health'] = $health
    if ($health.healthy) {
        $listeners = @(Get-PortListeners -Port $script:ConsolePort)
        if ($listeners.Count -gt 0) { $phase.pid = [int]$listeners[0] }
        $phase.healthy = $true
        $phase.action = 'alreadyRunning'
        $phase.status = 'alreadyRunning'
        $phase.humanLines = @($phase.humanLines) + @(("[ok] Console already healthy at {0} (service={1}, version={2}, pid={3}); skipped. The existing process is not touched." -f $script:ConsoleUrl, $health.service, $health.version, $phase.pid))
        $Report.phases['Console'] = $phase
        if ($DryRunMode) { return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Console is already healthy; dry-run would skip it.' }
        return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary 'Console is already running and healthy; skipped.'
    }
    $listeners = @(Get-PortListeners -Port $script:ConsolePort)
    if ($listeners.Count -gt 0) {
        $phase.status = 'blocked'
        $phase.action = 'portConflict'
        $msg = ("TCP {0} is in use by process(es) {1}, but {2} is not a healthy CTF Arena console." -f $script:ConsolePort, ($listeners -join ', '), $script:ConsoleUrl)
        $next = 'Do not kill unknown processes. Stop the conflicting service manually or change console.port in deploy/deploy.config.json, then retry -Phase Console.'
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'consolePort' -Message $msg -NextStep $next
        $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg) + @('       Next: ' + $next)
        $Report.phases['Console'] = $phase
        return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
    }
    $python = Resolve-PythonCommand
    $phase.python = $python
    if (-not $python.ok) {
        $phase.status = 'blocked'
        $msg = 'Python was not found, so the console cannot be started.'
        $next = 'Install Python 3.11+, make it available on PATH (or pass -PythonPath), then retry -Phase Console.'
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'python' -Message $msg -NextStep $next
        $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg) + @('       Next: ' + $next)
        $Report.phases['Console'] = $phase
        return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary $msg
    }
    $cmdText = ('{0} -m {1} --host {2} --port {3}' -f $python.path, $script:ConsoleModule, $script:ConsoleHost, $script:ConsolePort)
    $phase['command'] = $cmdText
    if ($DryRunMode) {
        $phase.status = 'wouldStart'
        $phase.action = 'wouldStart'
        $phase.humanLines = @($phase.humanLines) + @(('[plan] Console is not running; would start: {0}' -f $cmdText)) + @(('       Health URL: {0}' -f $script:ConsoleUrl))
        $Report.phases['Console'] = $phase
        return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Dry-run: Console would be started.'
    }

    $deployDir = $script:DeployDir
    if (-not (Test-Path -LiteralPath $deployDir)) {
        New-Item -ItemType Directory -Path $deployDir -Force | Out-Null
    }
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
    $outLog = Join-Path $deployDir ("console-{0}.out.log" -f $stamp)
    $errLog = Join-Path $deployDir ("console-{0}.err.log" -f $stamp)
    $pidFile = Join-Path $deployDir 'console.pid'
    $wrapperPid = $null
    $proc = $null
    try {
        # Launch through a detached cmd.exe wrapper. Start-Process -Redirect* would make the
        # long-running console inherit the caller's captured stdout handles, so commands such
        # as "$out = & powershell -File Deploy-CTFArena.ps1 -Phase Console" would not return
        # until the console exits. Redirection happens inside the wrapper instead.
        $innerCmd = ('"{0}" -m {1} --host {2} --port {3} 1>> "{4}" 2>> "{5}"' -f ([string]$python.path), $script:ConsoleModule, $script:ConsoleHost, $script:ConsolePort, $outLog, $errLog)
        $cmdLine = '/d /c "' + $innerCmd + '"'
        $proc = Start-Process -FilePath $env:ComSpec -ArgumentList $cmdLine -WorkingDirectory $script:RepoRoot -WindowStyle Hidden -PassThru
        $wrapperPid = [int]$proc.Id
    } catch {
        $phase.status = 'error'
        $phase.action = 'startFailed'
        $msg = ("Could not start the console process: {0}" -f $_.Exception.Message)
        Add-Issue -Ctx $Report -Kind 'blocker' -Id 'consoleStart' -Message $msg -NextStep 'Check the Python interpreter and start the console manually with: python -m arena_console'
        $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg)
        $Report.phases['Console'] = $phase
        return New-PhaseResult -ExitCode 1 -Status 'error' -Summary $msg
    }
    $phase['wrapperPid'] = $wrapperPid
    $phase.pid = $wrapperPid
    $phase.action = 'started'
    $phase.logs = @($outLog, $errLog)
    $deadline = (Get-Date).AddSeconds([int]$script:ConsoleStartTimeout)
    $healthy = $false
    $lastHealth = $health
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds ([int]$script:ConsoleCheckInterval)
        $lastHealth = Get-ConsoleHealth
        if ($lastHealth.healthy) { $healthy = $true; break }
        if ($proc.HasExited) { break }
    }
    $phase['health'] = $lastHealth
    $phase.healthy = $healthy
    if ($healthy) {
        # The cmd wrapper launches the Python process (a venv launcher may add one more
        # generation). Report the actual listening PID when it can be discovered.
        $listeners = @(Get-PortListeners -Port $script:ConsolePort)
        if ($listeners.Count -gt 0) { $phase.pid = [int]$listeners[0] }
        try {
            [System.IO.File]::WriteAllText($pidFile, (([string]$phase.pid) + [Environment]::NewLine), (New-Object System.Text.UTF8Encoding($false)))
            $phase['pidFile'] = $pidFile
        } catch {
            Add-Issue -Ctx $Report -Kind 'warning' -Id 'pidFile' -Message ("Console is healthy, but the PID file could not be written: {0}" -f $_.Exception.Message)
        }
        $phase.status = 'started'
        $phase.humanLines = @($phase.humanLines) + @(("[ok] Console started (listener pid={0}, launcher pid={1}) and healthy at {2}" -f $phase.pid, $wrapperPid, $script:ConsoleUrl)) + @(("       Logs: {0} | {1}" -f $outLog, $errLog)) + @(("       PID file: {0}" -f $pidFile))
        $Report.phases['Console'] = $phase
        return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary 'Console started and healthy.'
    }
    # Health failed. The port was confirmed free before launch, so stop only processes on
    # this port whose command line is unmistakably the console we just launched.
    $cleaned = @()
    $currentListeners = @(Get-PortListeners -Port $script:ConsolePort)
    foreach ($listenerPid in $currentListeners) {
        $procInfo = Get-CimInstance Win32_Process -Filter ("ProcessId={0}" -f $listenerPid) -ErrorAction SilentlyContinue
        $cmd = ''
        if ($null -ne $procInfo) { $cmd = [string]$procInfo.CommandLine }
        if (($cmd -match [regex]::Escape($script:ConsoleModule)) -and ($cmd -match ('--port\s+' + [string]$script:ConsolePort))) {
            Stop-Process -Id $listenerPid -Force -ErrorAction SilentlyContinue
            $cleaned = @($cleaned) + @([int]$listenerPid)
        }
    }
    if ($null -ne $proc -and -not $proc.HasExited) {
        Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        $cleaned = @($cleaned) + @([int]$proc.Id)
    }
    $phase['cleanupPids'] = @($cleaned)
    $tail = @()
    foreach ($logFile in @($errLog, $outLog)) {
        if (Test-Path -LiteralPath $logFile) {
            $tail = @($tail) + @(Get-Content -LiteralPath $logFile -Tail 15 -ErrorAction SilentlyContinue)
        }
    }
    $phase.status = 'error'
    $phase['outputTail'] = @($tail | Select-Object -Last 25)
    $msg = ("Console did not become healthy at {0} within {1} seconds." -f $script:ConsoleUrl, $script:ConsoleStartTimeout)
    Add-Issue -Ctx $Report -Kind 'blocker' -Id 'consoleStart' -Message $msg -NextStep ('Inspect the console logs under artifacts/deploy/ (this run: {0} and {1}); processes launched by this attempt were stopped ({2}).' -f $outLog, $errLog, ($cleaned -join ', '))
    $phase.humanLines = @($phase.humanLines) + @('[FAIL] ' + $msg) + @(("       Logs: {0} | {1}" -f $outLog, $errLog))
    $Report.phases['Console'] = $phase
    return New-PhaseResult -ExitCode 1 -Status 'error' -Summary $msg
}

# ---------------------------------------------------------------------------
# All
# ---------------------------------------------------------------------------

function Invoke-AllDryRun {
    param($Report)
    $Report.phases['Preflight'] = [ordered]@{
        status = 'planned'
        dryRun = $true
        humanLines = @('[plan] Preflight would check host readiness (run -Phase Preflight -DryRun for the actual read-only checks).')
    }
    [void](Invoke-HostPhase -Report $Report -DryRunMode)
    [void](Invoke-AssetsPhase -Report $Report -DryRunMode)
    [void](Invoke-VmsPhase -Report $Report -DryRunMode)
    [void](Invoke-ConsolePhase -Report $Report -DryRunMode)
    return New-PhaseResult -ExitCode 0 -Status 'planned' -Summary 'Dry-run: ordered plan produced; no changes were made.'
}

function Invoke-AllPhase {
    param($Report)
    $pre = Invoke-PreflightPhase -Report $Report
    $prePhase = $Report.phases['Preflight']
    $Report['checks'] = @($prePhase['checks'])
    if ($pre.exitCode -ne 0) {
        $hard = @()
        foreach ($b in @($prePhase['blockers'])) {
            $remediable = ''
            if ($b.Contains('remediableBy')) { $remediable = [string]$b['remediableBy'] }
            if ($remediable -ne 'Host' -and $remediable -ne 'Assets') { $hard = @($hard) + @($b) }
        }
        if ($hard.Count -gt 0) {
            $Report['blockers'] = @($prePhase['blockers'])
            $Report['warnings'] = @($prePhase['warnings'])
            $Report['manualActions'] = @($prePhase['manualActions'])
            foreach ($n in @($prePhase['nextSteps'])) { Add-NextStep -Ctx $Report -Text ([string]$n) }
            return New-PhaseResult -ExitCode 2 -Status 'blocked' -Summary ("Preflight found {0} hard blocker(s); stopping before any host change." -f $hard.Count)
        }
    }

    $hostRes = Invoke-HostPhase -Report $Report
    if ($hostRes.exitCode -ne 0) {
        return New-PhaseResult -ExitCode $hostRes.exitCode -Status $hostRes.status -Summary ('Stopped at Host: ' + $hostRes.summary)
    }

    $assetsRes = Invoke-AssetsPhase -Report $Report
    if ($assetsRes.exitCode -ne 0) {
        return New-PhaseResult -ExitCode $assetsRes.exitCode -Status $assetsRes.status -Summary ('Stopped at Assets: ' + $assetsRes.summary)
    }

    $partial = $false
    $vmsRes = Invoke-VmsPhase -Report $Report
    if ($vmsRes.exitCode -ne 0) {
        $vmsPhase = $Report.phases['Vms']
        $needsRound = $false
        if ($vmsPhase.Keys -contains 'needsRound') { $needsRound = [bool]$vmsPhase['needsRound'] }
        if (-not $needsRound) {
            return New-PhaseResult -ExitCode $vmsRes.exitCode -Status $vmsRes.status -Summary ('Stopped at Vms: ' + $vmsRes.summary)
        }
        $partial = $true
    }

    $consoleRes = Invoke-ConsolePhase -Report $Report
    if ($consoleRes.exitCode -ne 0) {
        return New-PhaseResult -ExitCode $consoleRes.exitCode -Status $consoleRes.status -Summary ('Stopped at Console: ' + $consoleRes.summary)
    }

    Add-NextStep -Ctx $Report -Text ('Console: ' + $script:ConsoleUrl)
    if ($partial) {
        Add-NextStep -Ctx $Report -Text 'No round was selected for Vms; pass -RoundId <round-id> to create missing VMs (existing VMs are never recreated).'
        return New-PhaseResult -ExitCode 2 -Status 'partial' -Summary 'Deployment is partial: Preflight, Host, Assets and Console completed, but Vms was skipped because no round was selected.'
    }
    Add-NextStep -Ctx $Report -Text 'Start the gateway, control plane, Ollama (if used) and the round per docs/runbook.md; Deploy does not manage those services.'
    return New-PhaseResult -ExitCode 0 -Status 'ok' -Summary 'All phases completed; existing VMs and the existing console were preserved.'
}

# ---------------------------------------------------------------------------
# Reports and human output
# ---------------------------------------------------------------------------

function New-DeployReport {
    $ctx = New-IssueContext
    return [ordered]@{
        schemaVersion = 1
        tool = 'ctf-arena-deploy'
        generatedAt = $script:GeneratedAt
        phase = $Phase
        dryRun = [bool]$DryRun
        status = 'ok'
        exitCode = 0
        summary = ''
        repoRoot = $script:RepoRoot
        configPath = $script:ConfigFull
        reportPath = $null
        roundId = $(if ($script:RequestedRoundId) { $script:RequestedRoundId } else { $null })
        nextSteps = @($ctx['nextSteps'])
        checks = @($ctx['checks'])
        blockers = @($ctx['blockers'])
        warnings = @($ctx['warnings'])
        manualActions = @($ctx['manualActions'])
        plan = $null
        phases = [ordered]@{}
    }
}

function Resolve-DeployReportPath {
    if ($script:ReportPathParam) { return (Resolve-RepoPath -Path $script:ReportPathParam) }
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss')
    return (Join-Path $script:DeployDir ("{0}-{1}.json" -f $Phase.ToLowerInvariant(), $stamp))
}

function Write-DeployReportFile {
    param($Report, [string]$Path)
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $Report['reportPath'] = $Path
    $jsonText = $Report | ConvertTo-Json -Depth 14
    [System.IO.File]::WriteAllText($Path, $jsonText + [Environment]::NewLine, (New-Object System.Text.UTF8Encoding($false)))
}

function Write-DeployHumanSummary {
    param($Report)
    if ($script:JsonMode) { return }
    Write-Host ''
    $dryLabel = ''
    if ($Report.dryRun) { $dryLabel = ' (dry-run)' }
    Write-Host ("=== CTF Arena deploy: {0}{1} ===" -f $Report.phase, $dryLabel) -ForegroundColor Cyan
    Write-Host ("Config: {0}" -f $Report.configPath)
    Write-Host ''

    if ($Report.phase -eq 'Plan' -and $null -ne $Report.plan) {
        Write-Host 'Ordered plan:' -ForegroundColor Cyan
        foreach ($p in @($Report.plan.orderedPhases)) {
            $adminText = 'no admin'
            if ($p.requiresAdmin) { $adminText = 'admin required' }
            Write-Host ("  [{0}] {1}  ({2})" -f $p.order, $p.name, $adminText) -ForegroundColor White
            Write-Host ("       {0}" -f $p.description)
            foreach ($c in @($p.commands)) { Write-Host ("       $ {0}" -f $c) -ForegroundColor DarkGray }
        }
        Write-Host ''
        Write-Host 'Prerequisites:' -ForegroundColor Cyan
        foreach ($item in @($Report.plan.prerequisites)) { Write-Host ("  - {0}" -f $item) }
        Write-Host ''
        Write-Host 'Notes:' -ForegroundColor Cyan
        foreach ($item in @($Report.plan.notes)) { Write-Host ("  - {0}" -f $item) }
    } else {
        if (@($Report.checks).Count -gt 0) {
            Write-Host 'Preflight checks:' -ForegroundColor Cyan
            foreach ($check in @($Report.checks)) {
                $label = 'INFO'
                $color = 'Gray'
                if ($check.status -eq 'pass') { $label = 'PASS'; $color = 'Green' }
                elseif ($check.status -eq 'warn') { $label = 'WARN'; $color = 'Yellow' }
                elseif ($check.status -eq 'fail') { $label = 'FAIL'; $color = 'Red' }
                Write-Host ("  [{0}] {1}: {2}" -f $label, $check.name, $check.message) -ForegroundColor $color
            }
            Write-Host ''
        }
        foreach ($name in @('Preflight', 'Host', 'Assets', 'Vms', 'Console')) {
            if (-not ($Report.phases.Keys -contains $name)) { continue }
            $phaseData = $Report.phases[$name]
            $lines = @()
            if ($phaseData.Keys -contains 'humanLines') { $lines = @($phaseData['humanLines']) }
            if ($name -eq 'Preflight' -or $lines.Count -eq 0) { continue }
            Write-Host ("--- {0} ---" -f $name) -ForegroundColor Cyan
            foreach ($line in $lines) { Write-Host ("  " + [string]$line) }
            if ($phaseData.Keys -contains 'outputTail' -and @($phaseData['outputTail']).Count -gt 0) {
                Write-Host '  Child output (tail):' -ForegroundColor DarkGray
                foreach ($line in @($phaseData['outputTail'])) { Write-Host ("    " + [string]$line) -ForegroundColor DarkGray }
            }
            Write-Host ''
        }
        if (@($Report.blockers).Count -gt 0) {
            Write-Host 'Blockers:' -ForegroundColor Red
            foreach ($item in @($Report.blockers)) { Write-Host ("  - {0}" -f $item.message) -ForegroundColor Red }
            Write-Host ''
        }
        if (@($Report.warnings).Count -gt 0) {
            Write-Host 'Warnings:' -ForegroundColor Yellow
            foreach ($item in @($Report.warnings)) { Write-Host ("  - {0}" -f $item.message) -ForegroundColor Yellow }
            Write-Host ''
        }
        if (@($Report.manualActions).Count -gt 0) {
            Write-Host 'Manual actions:' -ForegroundColor Yellow
            foreach ($item in @($Report.manualActions)) { Write-Host ("  - {0}" -f $item.message) -ForegroundColor Yellow }
            Write-Host ''
        }
    }

    if (@($Report.nextSteps).Count -gt 0) {
        Write-Host 'Next steps:' -ForegroundColor Cyan
        foreach ($step in @($Report.nextSteps)) { Write-Host ("  - {0}" -f $step) }
        Write-Host ''
    }

    $color = 'Green'
    if ($Report.exitCode -ne 0) { $color = 'Red' }
    Write-Host ("Result: {0} - {1}" -f ([string]$Report.status).ToUpperInvariant(), $Report.summary) -ForegroundColor $color
    if ($Report.reportPath) { Write-Host ("Report: {0}" -f $Report.reportPath) }
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

$report = $null
$exitCode = 0
try {
    Initialize-DeployConfig
    $report = New-DeployReport

    if ($Phase -eq 'Plan') {
        $report['dryRun'] = $true
        $plan = Get-PlanData
        $report['plan'] = $plan
        foreach ($step in @($plan.nextSteps)) { Add-NextStep -Ctx $report -Text ([string]$step) }
        $report['exitCode'] = 0
        $report['status'] = 'planned'
        $report['summary'] = 'Deployment plan generated; no changes were made.'
        $exitCode = 0
    } elseif ($Phase -eq 'All' -and $DryRun) {
        $res = Invoke-AllDryRun -Report $report
        $report['status'] = 'planned'
        $report['exitCode'] = 0
        $report['summary'] = $res.summary
        $report['dryRun'] = $true
        foreach ($step in @(
                'Run -Phase Preflight -DryRun -Json for the actual read-only readiness checks.',
                'Run -Phase All -RoundId <round-id> to execute the phases in order; stop points are administrator elevation and a required Windows restart.'
            )) { Add-NextStep -Ctx $report -Text $step }
        $exitCode = 0
    } else {
        $res = $null
        switch ($Phase) {
            'Preflight' {
                $res = Invoke-PreflightPhase -Report $report
                foreach ($key in @('checks', 'blockers', 'warnings', 'manualActions', 'nextSteps')) {
                    $report[$key] = @($report.phases['Preflight'][$key])
                }
            }
            'Host' { $res = Invoke-HostPhase -Report $report -DryRunMode:$DryRun }
            'Assets' { $res = Invoke-AssetsPhase -Report $report -DryRunMode:$DryRun }
            'Vms' { $res = Invoke-VmsPhase -Report $report -DryRunMode:$DryRun }
            'Console' { $res = Invoke-ConsolePhase -Report $report -DryRunMode:$DryRun }
            'All' { $res = Invoke-AllPhase -Report $report }
            default { throw ("Unsupported phase: {0}" -f $Phase) }
        }
        $report['exitCode'] = [int]$res.exitCode
        $report['status'] = [string]$res.status
        $report['summary'] = [string]$res.summary
        $exitCode = [int]$res.exitCode
        if ($DryRun) { $report['dryRun'] = $true }

        if ($Phase -ne 'Plan' -and -not $DryRun) {
            $reportFile = Resolve-DeployReportPath
            try {
                Write-DeployReportFile -Report $report -Path $reportFile
            } catch {
                $writeError = ("Could not write report {0}: {1}" -f $reportFile, $_.Exception.Message)
                $report['status'] = 'error'
                $report['exitCode'] = 1
                $report['summary'] = $writeError
                $exitCode = 1
                if (-not $script:JsonMode) { Write-Host ("[ERROR] " + $writeError) -ForegroundColor Red }
            }
        }
    }
} catch {
    $message = $_.Exception.Message
    if ($null -eq $report) {
        $report = [ordered]@{
            schemaVersion = 1
            tool = 'ctf-arena-deploy'
            generatedAt = $script:GeneratedAt
            phase = $Phase
            dryRun = [bool]$DryRun
            status = 'error'
            exitCode = 1
            summary = $message
            repoRoot = $script:RepoRoot
            configPath = $script:ConfigFull
            reportPath = $null
            roundId = $(if ($script:RequestedRoundId) { $script:RequestedRoundId } else { $null })
            nextSteps = @()
            checks = @()
            blockers = @()
            warnings = @()
            manualActions = @()
            plan = $null
            phases = [ordered]@{}
            error = $message
        }
    } else {
        $report['status'] = 'error'
        $report['exitCode'] = 1
        $report['summary'] = $message
        $report['error'] = $message
    }
    $exitCode = 1
    if (-not $script:JsonMode) {
        Write-Host ("[ERROR] {0}" -f $message) -ForegroundColor Red
    }
}

if ($script:JsonMode) {
    Write-Output ($report | ConvertTo-Json -Depth 14)
    exit $exitCode
}

Write-DeployHumanSummary -Report $report
exit $exitCode
