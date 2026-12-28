"""Focused executable CL contracts for reading freshness and live-change preservation."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .reading_freshness import WINDOWS, limit_rows, reading
from .subprocess_utils import hidden_windows_subprocess_kwargs

CONTRACTS = ("control.reading-freshness", "control.apply-keeps-live-changes")
REPO = Path(__file__).resolve().parents[2]


def require(condition, contract, message):
    if not condition:
        raise ValueError(contract + ": " + message)


def _freshness(root):
    from .connected_sessions.live_limits import LiveLimits, LimitsUnavailable
    from .connected_sessions.plan_limits import record_claude_mod, claude_limits
    c = CONTRACTS[0]
    now = time.time()
    row = {"app": "codex", "window": "weekly", "label": "Weekly", "usedPercent": 71,
           "at": now - 7200, "resetsAt": now + 7200, "source": "codex-rollout"}
    old = limit_rows([row], now=now)[0]
    require(old["stale"] and old["readAt"] == row["at"] and old["freshnessNote"] == "may be out of date", c, "old 71% looked current")
    require(not limit_rows([{**row, "resetsAt": now - 1}], now=now), c, "reset window survived")
    require(limit_rows([{**row, "at": now - 360}], now=now)[0]["stale"] is False, c, "360-second boundary moved")
    require(limit_rows([{**row, "at": now - 361}], now=now)[0]["stale"], c, "overdue reading stayed fresh")
    require(all(reading(None, source)["stale"] for source in WINDOWS), c, "unknown read time looked fresh")
    require(reading(now + 60, "limits", now=now)["stale"], c, "future clock looked current")
    require(all(reading(now - window - 1, source, now=now)["stale"] for source, (_, window) in WINDOWS.items()), c, "source window ignored")
    def offline(_):
        raise LimitsUnavailable("Scratch reader deliberately unavailable")
    service = LiveLimits(root / "readings", readers={app: offline for app in ("codex", "claude-code", "opencode")})
    service.rows[("codex", "weekly")] = row
    service.providers["codex"] = {"app": "codex", "status": "ready"}
    before = service.snapshot()["limits"][0]
    service.collect()
    after = service.snapshot()["limits"][0]
    require(after["readAt"] == before["readAt"] and after["usedPercent"] == 71 and after["stale"], c, "failed refresh rejuvenated the reading")
    restarted = LiveLimits(root / "readings", readers=service.readers)
    require(restarted.snapshot()["limits"][0]["readAt"] == row["at"], c, "restart rejuvenated the reading")
    service.rows[("codex", "weekly")] = {**row, "at": now, "usedPercent": 3}
    service.providers["codex"]["status"] = "ready"
    require(service.snapshot()["limits"][0]["usedPercent"] == 3 and not service.snapshot()["limits"][0]["stale"], c, "fresh 3% did not replace old 71%")
    # A delayed mod delivery keeps the measure event's time, never its arrival time.
    from datetime import datetime, timezone
    at = datetime.fromtimestamp(now - 7200, timezone.utc).isoformat()
    record_claude_mod([{"window": "seven_day", "usedPercent": 71, "at": at}], root / "mod")
    require(claude_limits(root / "mod")[0]["readAt"] == at and claude_limits(root / "mod")[0]["stale"], c, "mod receipt laundered an old measure time")
    return {"oldPercent": 71, "freshPercent": 3, "failedRefreshRetainedReadAt": True,
            "resetDropped": True, "restartRetainedReadAt": True, "sourceWindows": WINDOWS}


def _promotion(root):
    from .live_change_guard import verify_unchanged
    c = CONTRACTS[1]
    candidate, live = root / "candidate", root / "live"
    candidate.mkdir(); live.mkdir()
    # Load the real production promoter with only the file inventory/base seam
    # supplied by this disposable case; the merge, stop, backup and write paths are real.
    spec = importlib.util.spec_from_file_location("guard_contract_promoter", REPO / "scripts/nx_promote.py")
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    module.SANDBOX, module.MAIN, module.PROMOTIONS = candidate, live, live / ".agent_control/promotions"
    name = "src/guard-planted.txt"
    bases = {name: b"header\n" + b"unchanged\n" * 20 + b"footer\n"}
    module._base_bytes = bases.get
    module.changed_paths = lambda: [("M", name)]
    (candidate / "src").mkdir(); (live / "src").mkdir()
    ours = bases[name].replace(b"header", b"live harness hang fix")
    theirs = bases[name].replace(b"footer", b"worktree addition")
    (live / name).write_bytes(ours); (candidate / name).write_bytes(theirs)
    # Old shortcut used *any* historical promotion hash; planting one must no longer bypass the stop.
    import hashlib
    historical = module.PROMOTIONS / "old"; historical.mkdir(parents=True)
    (historical / "manifest.json").write_text(json.dumps({"files": [{"path": name, "after": hashlib.sha256(ours).hexdigest()}]}))
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        status = module.apply(True)
    require(status == 2 and (live / name).read_bytes() == ours, c, "default promotion lost the planted fix")
    require(all(word in output.getvalue() for word in (name, "Keep them (merge first)", "Overwrite anyway")), c, "stop omitted paths or choices")
    # _git only supplies receipt identity after the stop; no repository commits.
    module._git = lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, b"contract-fixture\n")
    with contextlib.redirect_stdout(io.StringIO()):
        status = module.apply(True, keep_live_changes=True)
    merged = (live / name).read_bytes()
    require(status == 0 and b"live harness hang fix" in merged and b"worktree addition" in merged, c, "keep option lost a side of a clean merge")
    (live / name).write_bytes(ours)
    entries = module.plan()
    (live / name).write_bytes(ours + b"new concurrent edit\n")
    try:
        verify_unchanged(entries, live, candidate)
    except ValueError:
        pass
    else:
        raise ValueError(c + ": concurrent live edit bypassed preflight")
    (candidate / name).write_bytes(b"worktree conflict\n")
    with contextlib.redirect_stdout(io.StringIO()):
        require(module.apply(True, keep_live_changes=True) == 2, c, "conflicting keep was not refused")
    before = (live / name).read_bytes()
    # Separate stamp avoids replacing the earlier fixture's receipt.
    old_promotions = module.PROMOTIONS
    module.PROMOTIONS = live / ".agent_control/overwrite"
    with contextlib.redirect_stdout(io.StringIO()):
        require(module.apply(True, overwrite_live_changes=True) == 0, c, "explicit overwrite failed")
    require((live / name).read_bytes() == b"worktree conflict\n", c, "overwrite did not replace")
    backups = list(module.PROMOTIONS.glob("*/backup/" + name))
    require(len(backups) == 1 and backups[0].read_bytes() == before, c, "explicit overwrite lost its backup")
    (candidate / name).unlink(); (live / name).unlink()
    return {"stop": output.getvalue(), "historicalPromotionBypassRefused": True,
            "mergeKeptBothSides": True, "concurrentEditRefused": True,
            "conflictingMergeRefused": True, "overwriteBackupMatches": True, "plantedFileRemoved": True}


def self_check(root):
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="control-guards-", dir=root) as folder:
        scratch = Path(folder)
        result = {CONTRACTS[0]: _freshness(scratch), CONTRACTS[1]: _promotion(scratch)}
    node = shutil.which("node")
    require(node is not None, CONTRACTS[0], "Node is required for the shared frontend reading contract")
    # Exercise the shipped reading model directly; the former script path was never carried in this source.
    script = r'''
import assert from 'node:assert/strict';
const {readingState, readingTime, currentLimits, READING_WINDOWS} = await import(process.argv[1]);
const now = 1793600000000, at = now / 1000;
const checks = [];
assert.equal(readingTime(at), now);
assert.equal(readingTime(now), now);
assert.equal(readingTime(new Date(now).toISOString()), now);
for (const [source, window] of Object.entries(READING_WINDOWS)) {
  const row = {readAt: at - window};
  assert.equal(readingState(row, source, now).stale, false);
  const aged = readingState(row, source, now + 1000);
  assert.equal(aged.stale, true);
  assert.match(aged.text, /may be out of date/);
  assert.equal(aged.at, row.readAt);
  assert.equal(readingState({}, source, now).stale, true);
  assert.equal(readingState({readAt: at + 60}, source, now).stale, true);
  checks.push(source);
}
assert.equal(readingState({readAt: at, stale: true}, 'limits', now).stale, true);
assert.equal(readingState({readAt: at - 6, staleAfterSeconds: 5}, 'limits', now).stale, true);
assert.equal(readingState({readAt: at, at: at - 7200}, 'limits', now).stale, false);
const expired = {readAt: at, resetsAt: at};
assert.equal(readingState(expired, 'limits', now).expired, true);
assert.deepEqual(currentLimits([expired, {readAt: at, resetsAt: at + 60}], now), [{readAt: at, resetsAt: at + 60}]);
console.log(JSON.stringify({sources: checks, retainedTimestamp: true, agedInPlace: true, resetRemoved: true}));
'''
    frontend = subprocess.run([node, "--input-type=module", "-e", script,
                               (REPO / "web/src/neyvia/next/nxReadingModel.js").as_uri()],
                              capture_output=True, text=True, timeout=20, **hidden_windows_subprocess_kwargs())
    require(frontend.returncode == 0, CONTRACTS[0], "frontend freshness model failed: " + frontend.stderr[-500:])
    result[CONTRACTS[0]]["frontend"] = json.loads(frontend.stdout)
    return {"ok": True, "contracts": list(CONTRACTS),
            "checks": [{"contract": contract, "ok": True} for contract in CONTRACTS], "observed": result}
