param(
    [Parameter(Mandatory=$true)][int]$BackendPid,
    [Parameter(Mandatory=$true)][string]$Output,
    [int]$Seconds = 30,
    [ValidateSet('Auto','Complete','Sampled')][string]$TraceMode = 'Auto'
)
# Read-only process observation. No cursor, desktop, service or process mutation.
# Prefer a complete process-start provider. An explicit sampled fallback can
# miss short children and is never sufficient for the strict CL idle contract.
$ErrorActionPreference = 'Stop'
if ($Seconds -lt 30) { throw 'Observe at least 30 seconds' }
$identity = Get-CimInstance Win32_Process -Filter "ProcessId=$BackendPid"
if (-not $identity) { throw 'Backend process is not running' }
$source = 'cursor-idle-' + [guid]::NewGuid().ToString('N')
$started = Get-Date
$rows = [System.Collections.Generic.List[object]]::new()
$owned = [System.Collections.Generic.HashSet[int]]::new()
[void]$owned.Add($BackendPid)
$existing = @(Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId)
do {
    $changed = $false
    foreach ($p in $existing) {
        if ($owned.Contains([int]$p.ParentProcessId) -and $owned.Add([int]$p.ProcessId)) { $changed = $true }
    }
} while ($changed)
$initialDescendants = @($owned | Where-Object {$_ -ne $BackendPid})
$complete = $false
$fallbackReason = $null
try {
    if ($TraceMode -ne 'Sampled') {
        try {
            Register-WmiEvent -Query 'SELECT * FROM Win32_ProcessStartTrace' -SourceIdentifier $source | Out-Null
            $complete = $true
        } catch {
            if ($TraceMode -eq 'Complete') { throw }
            $fallbackReason = $_.Exception.Message
        }
    }
    if (-not $complete) {
        Register-WmiEvent -Query "SELECT * FROM __InstanceCreationEvent WITHIN 0.1 WHERE TargetInstance ISA 'Win32_Process'" -SourceIdentifier $source | Out-Null
    }
    $started = Get-Date
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    while ($watch.Elapsed.TotalSeconds -lt $Seconds) {
        Wait-Event -SourceIdentifier $source -Timeout 1 | Out-Null
        foreach ($event in @(Get-Event -SourceIdentifier $source -ErrorAction SilentlyContinue)) {
            $p = if ($complete) {$event.SourceEventArgs.NewEvent} else {$event.SourceEventArgs.NewEvent.TargetInstance}
            # Do not record unrelated chats' command lines or credentials.
            $name = if ($complete) {$p.ProcessName} else {$p.Name}
            $rows.Add([pscustomobject]@{time=(Get-Date).ToUniversalTime().ToString('o');pid=[int]$p.ProcessId;parent=[int]$p.ParentProcessId;name=$name})
            Remove-Event -EventIdentifier $event.EventIdentifier
        }
    }
    $watch.Stop()
} finally {
    Unregister-Event -SourceIdentifier $source -ErrorAction SilentlyContinue
    Get-Event -SourceIdentifier $source -ErrorAction SilentlyContinue | Remove-Event
}
$after = Get-CimInstance Win32_Process -Filter "ProcessId=$BackendPid"
if (-not $after -or $after.CreationDate -ne $identity.CreationDate) { throw 'Backend identity changed during capture; repeat after it is stable' }
do {
    $changed = $false
    foreach ($row in $rows) {
        if ($owned.Contains($row.parent) -and $owned.Add($row.pid)) { $changed = $true }
    }
} while ($changed)
$children = @($rows | Where-Object { $owned.Contains($_.pid) })
$result = [ordered]@{
    backendPid=$BackendPid;backendStarted=$identity.CreationDate.ToUniversalTime().ToString('o');
    observedAt=$started.ToUniversalTime().ToString('o');durationSeconds=$watch.Elapsed.TotalSeconds;
    method=$(if ($complete) {'Win32_ProcessStartTrace'} else {'WMI intrinsic creation watch WITHIN 0.1; short children may be missed'});
    fallbackReason=$fallbackReason;
    initialDescendantPids=$initialDescendants;
    descendantCount=$children.Count;limitPerMinute=12;completeCapture=$complete;withinObservedBudget=($children.Count -le ($watch.Elapsed.TotalSeconds / 60 * 12));
    counts=@($children | Group-Object name | Select-Object Count,Name);starts=@($children)
}
$path = [System.IO.Path]::GetFullPath($Output)
if (-not [System.IO.Directory]::Exists([System.IO.Path]::GetDirectoryName($path))) { throw 'Output directory must already exist' }
$result | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $path -Encoding UTF8
[pscustomobject]$result | Select-Object backendPid,descendantCount,withinObservedBudget,completeCapture,durationSeconds,counts | ConvertTo-Json -Depth 4
