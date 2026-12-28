"""Real scratch watchdog launch and Windows zero-disturbance contract.

No provider, notification, credential, NAS, or live service is used. The owned
loop is stopped only after its first complete JSON receipt has been inspected.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import time


@contextmanager
def _pythonpath(value):
    previous = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = value
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = previous


def self_check(root):
    """Run only in disposable state; return the real cycle and guard receipts."""
    import psutil
    from .mission_watchdog import ensure_watchdog_supervisor_loop
    from .models import Mission, MissionStateSnapshot, WorkspaceProfile

    base = Path(root).resolve()
    base.mkdir(parents=True, exist_ok=True)
    state_root = base / "root"
    control = state_root / ".agent_control"
    control.mkdir(parents=True, exist_ok=True)
    if (control / "mission_watchdog_supervisor.json").exists():
        raise ValueError("Watchdog proof requires fresh scratch state")
    workspace = WorkspaceProfile(workspace_id="scratch", name="Scratch watchdog",
        root_path=str(state_root), default_runtime="codex", workspace_type="generic")
    old = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
    mission = Mission(mission_id="stale-no-output", workspace_id="scratch", runtime_id="codex",
        objective="Inspect scratch output", success_checks=["Output exists"],
        created_at=old, updated_at=old, state=MissionStateSnapshot(status="running"))
    (control / "workspaces.json").write_text(json.dumps([asdict(workspace)]), encoding="utf-8")
    (control / "missions.json").write_text(json.dumps([asdict(mission)]), encoding="utf-8")
    events = [{"mission_id": mission.mission_id, "kind": "mission.output-missing",
        "created_at": old, "metadata": {"artifactGateStatus": "missing_required_output"}} for _ in range(3)]
    (control / "mission_events.jsonl").write_text("".join(json.dumps(row) + "\n" for row in events), encoding="utf-8")
    cadence = control / "self_improvement_evidence"
    cadence.mkdir(exist_ok=True)
    (cadence / "watchdog_latest.json").write_text(json.dumps({
        "lastAttemptAt": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")

    # Executed by the real child interpreter before -m imports the CLI. The
    # launcher must prepend its source ahead of this inherited Python path.
    bootstrap = base / "bootstrap"
    bootstrap.mkdir(exist_ok=True)
    source = r'''
import os, sys, time, json, subprocess, importlib.util, traceback
from pathlib import Path
base = Path(__file__).resolve().parent.parent
root = base / 'root'
sys.dont_write_bytecode = True
for key in list(os.environ):
    if key.startswith(('FLUXIO_', 'NEYVIA_', 'HERMES_', 'CODEX_', 'CLAUDE_')):
        os.environ.pop(key, None)
os.environ['FLUXIO_CONTROL_PROJECT_ROOT'] = str(root)
os.environ['FLUXIO_DISABLE_WSL_AUTH_DISCOVERY'] = '1'
os.environ['FLUXIO_WATCHDOG_AUTO_PARALLEL_LIMIT'] = '0'
for key in ('HOME', 'USERPROFILE', 'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'HERMES_HOME'):
    os.environ[key] = str(base / 'home')
def audit(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        path = os.fsdecode(args[0]); lower = path.lower().replace(chr(92), '/')
        if any(v in lower for v in ('auth.json', 'credential', 'nas_access_runbook')) or lower.startswith('//'):
            raise RuntimeError('Protected file refused in watchdog proof')
        if (args[2] or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            if not Path(path).absolute().is_relative_to(base) and lower != 'nul':
                raise RuntimeError('Non-scratch write refused in watchdog proof')
    if event == 'socket.connect':
        raise RuntimeError('Network refused in watchdog proof')
sys.addaudithook(audit)
def record(row):
    with (base / 'child-launches.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(row) + '\n')
record({'pid': os.getpid(), 'cliSource': importlib.util.find_spec('grant_agent.cli').origin})
original = subprocess.Popen.__init__
def traced(self, *args, **kwargs):
    si = kwargs.get('startupinfo'); flags = kwargs.get('creationflags', args[13] if len(args) > 13 else 0)
    row = {'flags': flags, 'show': getattr(si, 'wShowWindow', None),
        'startupFlags': getattr(si, 'dwFlags', 0), 'command': args[0] if args else kwargs.get('args'),
        'stack': traceback.format_stack(limit=8)}
    record(row)
    if os.name == 'nt' and (not flags & subprocess.CREATE_NO_WINDOW or flags & (subprocess.CREATE_NEW_CONSOLE | subprocess.DETACHED_PROCESS)
            or si is None or not si.dwFlags & subprocess.STARTF_USESHOWWINDOW or si.wShowWindow != subprocess.SW_HIDE):
        raise RuntimeError('Unhidden watchdog child refused before launch')
    original(self, *args, **kwargs)
    record({'pid': self.pid})
subprocess.Popen.__init__ = traced
(base / 'child-ready').write_text(str(os.getpid()), encoding='utf-8')
deadline = time.monotonic() + 20
while not (base / 'observe-ready').exists():
    if time.monotonic() >= deadline: raise RuntimeError('Watchdog observer did not register PID')
    time.sleep(.01)
'''
    (bootstrap / "sitecustomize.py").write_text(source, encoding="utf-8")
    guard = None
    if os.name == "nt":
        from .cua_guard import ZeroDisturbanceGuard
        guard = ZeroDisturbanceGuard(external_log=base / "external-guard.jsonl").start()
    owned = None
    try:
        with _pythonpath(str(bootstrap)):
            launch = ensure_watchdog_supervisor_loop(state_root, interval_seconds=1200,
                notify_telegram=False, notify_ntfy=False)
        if not launch.get("started"):
            raise ValueError("Scratch watchdog was not launched")
        owned = psutil.Process(launch["pid"])
        if guard:
            guard.register_pid(owned.pid)
        (base / "observe-ready").write_text(str(owned.pid), encoding="utf-8")
        deadline = time.monotonic() + 45
        cycle = None
        output = Path(launch["stdoutPath"])
        while time.monotonic() < deadline:
            text = output.read_text(encoding="utf-8").strip()
            if text:
                try:
                    cycle = json.loads(text.splitlines()[0])
                    break
                except json.JSONDecodeError:
                    pass
            if not owned.is_running():
                break
            time.sleep(.05)
        rows = [json.loads(line) for line in (base / "child-launches.jsonl").read_text(encoding="utf-8").splitlines()]
        expected = str(Path(__file__).with_name("cli.py"))
        if not cycle or rows[0].get("cliSource") != expected:
            raise ValueError("Watchdog cycle missing or imported a different checkout")
        report = cycle["watchdog"]
        if report["selfImprovementCadence"]["status"] != "skipped_not_due" or not report.get("fakeRunningBlocks"):
            raise ValueError("Watchdog proof did not exercise stale-output enforcement and skipped cadence")
        receipt = {"ok": True, "area": "watchdog", "launch": launch,
            "cliSource": expected, "cycle": cycle, "launches": rows,
            "guard": guard.snapshot() if guard else {"ok": None, "reason": "windows_required"}}
        if guard and not receipt["guard"]["ok"]:
            receipt["ok"] = False
        (base / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        if not receipt["ok"]:
            raise ValueError("Watchdog disturbed the input desktop; inspect receipt.json")
        return receipt
    finally:
        if owned is not None and owned.is_running():
            owned.terminate()
            owned.wait(timeout=10)
        if guard:
            guard.close()
