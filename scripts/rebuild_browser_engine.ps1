# Rebuild and re-admit the agent browser engine (Obscura C2h) after the D: drive failed on 22 Nov 2026.
#
# Why: scripts/evidence/C2h-engine-admission.json names obscura.exe and obscura-worker.exe under
# D:\NeyviaRuns\engines\obscura-c2h\0528d8dcf72d-4e1f63e05845. D: is gone and the NAS copy was never made
# (the admission records "NAS share ... not preauthenticated"), so there is nothing to restore and the app
# shows "Browser engine missing". This rebuilds the same admitted source (v0.2.4 + the seven patches),
# stages it in the runs folder (C:\NeyviaRuns without D:), runs the ability suite and rewrites the admission.
#
# How long: about 20-30 min on this PC when it is otherwise idle.
#   - inputs: about 85 MB of downloads (source archive 19 MB, rusty_v8 39 MB, libclang 26 MB) plus any locked
#     crates missing from ~/.cargo (fetched into the build's own cargo home, 200 MB cap), 1-5 min;
#   - cargo build --release -j 2: 597 s last time (10 Nov), longer while renders run;
#   - ability suite on the new binaries: about 3.5 min.
# Uses several GB of RAM while rustc links: run it when the trailer renders are done (it refuses under 4 GB free).
#
# After it succeeds, from the checkout it ran in:
#   git add scripts/evidence/C2h-engine-admission.json scripts/evidence/RX-browser-engine-build.json
#   git commit -m "Browser engine rebuilt and re-admitted in the runs folder"
#   npm run apply        (the release reads the admission; the notice clears after the switch)
#
# Usage (from a normal checkout, not a node_modules junction worktree):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\rebuild_browser_engine.ps1 [-Jobs 2]
param(
    [int]$Jobs = 2,
    [double]$MinFreeRamGB = 4,
    [double]$MinFreeDiskGB = 15
)
$ErrorActionPreference = 'Continue'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location $repo
# A chat's inherited NEYVIA_* variables point Python at the live service: never let the build or suite write there.
Get-ChildItem Env: | Where-Object { $_.Name -like 'NEYVIA_*' -and $_.Name -ne 'NEYVIA_RUNS_ROOT' } | ForEach-Object { Remove-Item "Env:$($_.Name)" }

$freeRam = (Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB
if ($freeRam -lt $MinFreeRamGB) { throw ("Only {0:N1} GB of RAM is free; the build needs {1} GB. Run it when the renders are done." -f $freeRam, $MinFreeRamGB) }
$runs = (& python -c "import sys; sys.path.insert(0, 'src'); from grant_agent.runs_root import runs_root; print(runs_root())").Trim()
$drive = (Split-Path -Qualifier $runs).TrimEnd(':')
$freeDisk = (Get-PSDrive $drive).Free / 1GB
if ($freeDisk -lt $MinFreeDiskGB) { throw ("Only {0:N0} GB free on {1}: the build tree needs about {2} GB." -f $freeDisk, $drive, $MinFreeDiskGB) }
Write-Output ("Runs folder: {0} ({1:N0} GB free); RAM free {2:N1} GB" -f $runs, $freeDisk, $freeRam)

$started = Get-Date
Write-Output "1/2 Building the engine (cargo --offline --locked, -j $Jobs). Log: $runs\rx-browser\build\cargo-build.log"
& python scripts/rx_build_obscura_c2h.py --jobs $Jobs
if ($LASTEXITCODE) { throw "The engine build failed (exit $LASTEXITCODE). Receipt: scripts\evidence\RX-browser-engine-build.json" }
Write-Output ("   built in {0:N0} min" -f ((Get-Date) - $started).TotalMinutes)

Write-Output "2/2 Ability suite on the new binaries, then the admission is rewritten. Logs: $runs\rx-browser\admission"
& python scripts/rx_admit_obscura_c2h.py
if ($LASTEXITCODE) { throw "Admission failed (exit $LASTEXITCODE): the engine was built but not admitted; the old admission is unchanged." }

$admission = Get-Content scripts\evidence\C2h-engine-admission.json -Raw | ConvertFrom-Json
Write-Output ("Admitted: {0}" -f $admission.engineBinary.path)
Write-Output ("Done in {0:N0} min. Next: commit scripts\evidence\C2h-engine-admission.json and RX-browser-engine-build.json, then npm run apply." -f ((Get-Date) - $started).TotalMinutes)
