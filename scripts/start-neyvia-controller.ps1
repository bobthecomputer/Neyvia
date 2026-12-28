[CmdletBinding()]
param(
    [string]$PythonExe = 'C:\Users\user\AppData\Local\Programs\Python\Python313\python.exe',
    [int]$Port = 47881,
    [int]$PollSeconds = 5,
    # Overridable so the release swap can be tested beside the live supervisor.
    [string]$StateDir = (Join-Path $env:LOCALAPPDATA 'Neyvia\controller-supervisor'),
    # Disposable verification uses a separate data root, never the operator's chats.
    [string]$WorkspaceRoot = '',
    [string]$BackendEntry = '',
    [switch]$SkipProofSelfCheck,
    [string]$MutexName = 'Local\NeyviaRemoteControllerSupervisor'
)

$ErrorActionPreference = 'Stop'
# Task Scheduler starts this at priority 7 (below normal); the service raises its own disk priority, this keeps
# the supervisor's polling from lagging behind a busy PC.
try { (Get-Process -Id $PID).PriorityClass = 'Normal' } catch { }
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$dataRoot = if ($WorkspaceRoot) { (Resolve-Path -LiteralPath $WorkspaceRoot).Path } else { $root }
$entry = if ($BackendEntry) { $BackendEntry } else { Join-Path $root 'scripts\run_web_backend.py' }
$logs = $StateDir
New-Item -ItemType Directory -Force -Path $logs | Out-Null
# Promotion writes release.json to serve a frozen release instead of this checkout.
$releasePointer = Join-Path $logs 'release.json'
$readyFile = Join-Path $logs 'supervisor-ready.json'

# One supervisor per logon session. Task Scheduler is also configured IgnoreNew.
$mutex = [Threading.Mutex]::new($false, $MutexName)
if (-not $mutex.WaitOne(0)) { exit 0 }

function Write-SupervisorLog([string]$Message) {
    $line = '{0:o} {1}' -f [DateTimeOffset]::Now, $Message
    Add-Content -LiteralPath (Join-Path $logs 'supervisor.log') -Value $line -Encoding UTF8
}

function Get-PortOwners {
    # Windows 11 26300 reports many listeners with no known state; a listener has no remote port.
    @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue |
        Where-Object { $_.State -eq 'Listen' -or $_.RemotePort -eq 0 } |
        Select-Object -ExpandProperty OwningProcess -Unique)
}

function Test-ExpectedBackendProcess([int]$ProcessId) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if (-not $proc) { return $false }
    $command = [string]$proc.CommandLine
    return ($command -match 'scripts[\\/]run_web_backend\.py' -and
        $command -match [regex]::Escape($root))
}

function Test-ControllerHealth {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3 -UseBasicParsing
        return ($response.StatusCode -ge 200 -and $response.StatusCode -lt 300)
    } catch { return $false }
}

function Get-ReleaseLaunch {
    if (Test-Path -LiteralPath $releasePointer -PathType Leaf) {
        try {
            $release = Get-Content -LiteralPath $releasePointer -Raw -Encoding UTF8 | ConvertFrom-Json
            $releaseEntry = [string]$release.entry
            $staticRoot = [string]$release.staticRoot
            if ((Test-Path -LiteralPath $releaseEntry -PathType Leaf) -and (Test-Path -LiteralPath $staticRoot -PathType Container)) {
                return @{ Entry = $releaseEntry; StaticRoot = $staticRoot; Label = [string]$release.stamp }
            }
            Write-SupervisorLog "Release pointer names missing files; serving the workspace checkout instead."
        } catch {
            Write-SupervisorLog "Release pointer is unreadable ($($_.Exception.Message)); serving the workspace checkout instead."
        }
    }
    return @{ Entry = $entry; StaticRoot = ''; Label = 'workspace' }
}

function Get-BackendProcess {
    foreach ($owner in (Get-PortOwners)) {
        if (Test-ExpectedBackendProcess -ProcessId ([int]$owner)) {
            return Get-Process -Id ([int]$owner) -ErrorAction SilentlyContinue
        }
    }
    return $null
}

try {
    Write-SupervisorLog "Supervisor started for root=$root port=$Port."
    if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) {
        throw "Configured Python executable is missing: $PythonExe"
    }
    if (-not (Test-Path -LiteralPath $entry -PathType Leaf)) {
        throw "Backend entrypoint is missing: $entry"
    }
    # Apply waits for this acknowledgement before stopping the healthy service.
    # An existing pointer or scheduled task alone does not prove a launcher exists.
    & $PythonExe -c 'import sys' 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'The service Python could not start.' }
    $started = ([DateTimeOffset](Get-Process -Id $PID).StartTime).ToUnixTimeMilliseconds() / 1000.0
    $readyJson = @{ pid = $PID; startedAt = $started; port = $Port; workspaceRoot = $dataRoot;
       stateDir = (Resolve-Path -LiteralPath $logs).Path;
       python = $PythonExe; entry = $entry } | ConvertTo-Json
    [IO.File]::WriteAllText("$readyFile.tmp", $readyJson, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath "$readyFile.tmp" -Destination $readyFile -Force

    while ($true) {
        $backend = Get-BackendProcess
        if (-not $backend -and (Test-ControllerHealth)) {
            # A healthy process owned by another launcher is already serving this
            # port. Leave it untouched; this supervisor checks again if it exits.
            Write-SupervisorLog 'A healthy controller is already serving the port; leaving its process untouched.'
            Start-Sleep -Seconds $PollSeconds
            continue
        }

        if (-not $backend) {
            $owners = @(Get-PortOwners)
            if ($owners.Count -gt 0) {
                Write-SupervisorLog "Port $Port is occupied by an unrelated process; waiting without terminating it."
                Start-Sleep -Seconds $PollSeconds
                continue
            }

            $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
            $stdout = Join-Path $logs "backend-$stamp.out.log"
            $stderr = Join-Path $logs "backend-$stamp.err.log"
            Get-ChildItem -LiteralPath $logs -Filter 'backend-*.log' -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending | Select-Object -Skip 20 |
                Remove-Item -Force -ErrorAction SilentlyContinue
            try {
                $launch = Get-ReleaseLaunch
                $arguments = '"{0}" --host 127.0.0.1 --port {1} --root "{2}" --skip-runtime-auto-update' -f $launch.Entry, $Port, $dataRoot
                if ($launch.StaticRoot) { $arguments += (' --static-root "{0}"' -f $launch.StaticRoot) }
                if ($SkipProofSelfCheck) { $arguments += ' --skip-proof-self-check' }
                # The service publishes the Claude mod token (~/.neyvia/claude-mod.json) only when it knows its own
                # address; without this, every supervised restart left Claude Code edit hooks on a dead token.
                $env:NEYVIA_UI_BACKEND_URL = 'http://127.0.0.1:{0}' -f $Port
                $backend = Start-Process -FilePath $PythonExe `
                    -ArgumentList $arguments `
                    -WorkingDirectory $root -WindowStyle Hidden -PassThru `
                    -RedirectStandardOutput $stdout -RedirectStandardError $stderr
                Write-SupervisorLog "Started backend process $($backend.Id) from $($launch.Label)."
            } catch {
                Write-SupervisorLog "Backend start failed: $($_.Exception.Message)"
                Start-Sleep -Seconds $PollSeconds
                continue
            }
        }

        # Do not run a second copy while the owned process is alive. If it exits,
        # the next iteration checks the port and restarts it when safe.
        $observedAt = Get-Date
        # Keep the native handle before waiting so Windows PowerShell can read the exit code afterwards.
        try {
            $null = $backend.Handle
            $backend.WaitForExit()
            $exitCode = $backend.ExitCode
        } catch {
            if (-not $backend.HasExited) { throw }
            $exitCode = 'unavailable (process exited before observation)'
        }
        Write-SupervisorLog "Backend process $($backend.Id) exited with code ${exitCode}; checking for restart."
        if ($exitCode -ne 0 -and ((Get-Date) - $observedAt).TotalSeconds -lt 3) {
            Start-Sleep -Seconds 2  # Bound repeated startup failures.
        }
    }
} catch {
    Write-SupervisorLog "Supervisor stopped with error: $($_.Exception.Message)"
    throw
} finally {
    try {
        $ready = Get-Content -LiteralPath $readyFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($ready.pid -eq $PID) { Remove-Item -LiteralPath $readyFile -Force }
    } catch { }
    try { $mutex.ReleaseMutex() } catch { }
    $mutex.Dispose()
}
