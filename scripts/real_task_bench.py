#!/usr/bin/env python
"""Twenty small real tasks, each with an automatic check, run in Neyvia on a scratch service.

The tasks are in bench/real-tasks/<id>/: task.json (the message sent to the chat), fixture/ (the starting files),
check.py (prints PASS or FAIL: why; run inside the finished workspace) and solution/ (files that make the check
pass, used only by --self-test to prove each check can be passed and fails on the untouched fixture).

    python scripts/real_task_bench.py --self-test                      # the 20 checks prove themselves, no model
    python scripts/real_task_bench.py --base-url http://127.0.0.1:48405 --model <route> --label flash-in-neyvia
    python scripts/real_task_bench.py --mode raw --model deepseek-v4-flash --label flash-alone   # model alone
    python scripts/real_task_bench.py --mode cli --model MiniMax-M3.1-Flash --base-url https://api.minimax.io/v1 \
        --api-key-env MINIMAX_API_KEY --label m31-fast [--plain]   # native harness in-process, no service; --plain = fast path and repair off
    python scripts/real_task_bench.py --compare a.json b.json

Start the scratch service first with nx40/scratch.py (never the live service). Each task runs in its own fresh folder
under .neyvia/bench/<label>/. A run records: pass or fail, seconds, tool calls, failed tool calls, shell calls.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs  # noqa: E402
TASKS = ROOT / "bench" / "real-tasks"
RESULTS = TASKS / "results"
DONE = {"completed", "complete", "done", "failed", "error", "stopped", "cancelled", "canceled", "finished", "idle"}


def load_tasks(selected: list[str] | None) -> list[dict]:
    tasks = []
    for folder in sorted(p for p in TASKS.iterdir() if p.is_dir() and (p / "task.json").exists()):
        task = json.loads((folder / "task.json").read_text(encoding="utf-8"))
        task["folder"] = folder
        if not selected or any(task["id"].startswith(item) for item in selected):
            tasks.append(task)
    return tasks


def prepare(task: dict, workdir: Path, with_solution: bool = False) -> None:
    if workdir.exists():
        shutil.rmtree(workdir)
    shutil.copytree(task["folder"] / "fixture", workdir)
    if with_solution and (task["folder"] / "solution").exists():
        shutil.copytree(task["folder"] / "solution", workdir, dirs_exist_ok=True)
    (workdir / ".project").write_text("real-task-bench\n", encoding="utf-8")
    # Every Claude Code run here (claude -p, Neyvia chats, the router's side runs) loads this project setting: a hook
    # that refuses stopping processes by name (a tested model once stopped every python.exe on the PC).
    guard = (ROOT / "scripts" / "bench_guard.py").as_posix()
    hook = {"type": "command", "command": f'"{Path(sys.executable).as_posix()}" "{guard}"'}
    (workdir / ".claude").mkdir(exist_ok=True)
    (workdir / ".claude" / "settings.json").write_text(json.dumps(
        {"hooks": {"PreToolUse": [{"matcher": "Bash|PowerShell", "hooks": [hook]}]}}, indent=1), encoding="utf-8")


# Codex has no hook here: the same rule rides on the prompt of every Codex-route arm.
NO_KILL = ("\n\nNever stop processes by name (taskkill /IM, Stop-Process -Name, Get-Process | Stop-Process, pkill, "
           "killall): other programs on this PC use the same names. Stop only a process you started, by its PID, and run "
           "slow commands with a time limit.")


def check(task: dict, workdir: Path) -> tuple[bool, str]:
    try:
        run = subprocess.run([sys.executable, str(task["folder"] / "check.py")], cwd=workdir, capture_output=True,
                             text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return False, "FAIL: the check timed out"
    text = (run.stdout.strip().splitlines() or [run.stderr.strip()[-200:] or "no output"])[-1]
    return run.returncode == 0 and text == "PASS", text


def self_test(tasks: list[dict]) -> int:
    base = ROOT / ".neyvia" / "bench" / "self-test"
    bad = 0
    for task in tasks:
        workdir = base / task["id"]
        prepare(task, workdir)
        before_ok, before_text = check(task, workdir)
        prepare(task, workdir, with_solution=True)
        after_ok, after_text = check(task, workdir)
        good = (not before_ok) and after_ok
        bad += not good
        print(f"{'ok ' if good else 'BAD'} {task['id']:<26} untouched: {before_text[:50]:<52} solved: {after_text[:60]}")
    print(f"{len(tasks) - bad}/{len(tasks)} checks fail on the untouched fixture and pass on the solution")
    return 1 if bad else 0


LIVE_LIMITS = Path(r"C:\Users\user\Projects\Neyvia\.neyvia\live-limits.json")


def codex_weekly() -> float | None:
    """The Codex weekly percentage from the live app's limits file (read only; never written)."""
    try:
        data = json.loads(LIVE_LIMITS.read_text(encoding="utf-8"))
        return next(float(row["usedPercent"]) for row in data["limits"] if row["app"] == "codex" and row["window"] == "weekly")
    except (OSError, ValueError, StopIteration, KeyError):
        return None


def stream_for(state_root: Path, session_id: str, run_id: str, since: float = 0.0) -> Path | None:
    """The chat stream of this run: by id when the name carries it, else the newest stream written since the run began
    (one task at a time, so there is only one)."""
    folder = state_root / ".agent_control" / "chat_streams"
    candidates = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    for key in (run_id, session_id.rsplit("_", 1)[-1] if session_id else ""):
        for path in candidates:
            if key and key in path.name:
                return path
    fresh = [path for path in candidates if path.stat().st_mtime >= since - 2]
    return fresh[0] if fresh else None


CLIENT: list = []
LIVE: set[int] = set()  # claude -p runs of this driver; stopped by PID if the driver ends early
LIVE_RUNS: set[str] = set()  # Neyvia chat runs of this driver; stopped through the service if the driver ends early


def _stop_left_over(client=None) -> None:
    for pid in list(LIVE):
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, **hidden_windows_subprocess_kwargs())
    for run_id in list(LIVE_RUNS):
        try:
            client and client.command("connected_session_stop_command", {"runId": run_id})
        except Exception:  # noqa: BLE001
            pass


def run_native(client, task: dict, workdir: Path, model: str, effort: str, state_root: Path, timeout_s: int,
               app: str = "neyvia", routing: str = "") -> dict:
    options = {"permissionMode": "full-access" if app == "neyvia" else "bypassPermissions"}
    if model:
        options["model"] = model
    if effort:
        options["effort"] = effort
    if routing:
        options["routing"] = routing  # model_router.py: cheap work, step-up when stuck, strong final check
    import os
    here = os.path.normcase(str(workdir))

    def in_folder() -> list[str]:
        listed = client.command("connected_sessions_list_command", {"app": app, "includeHarness": True, "limit": 300})
        rows = listed.get("sessions") if isinstance(listed, dict) else listed
        return [str(row.get("id")) for row in rows or [] if isinstance(row, dict)
                and os.path.normcase(str(row.get("cwd") or "")) == here]

    earlier = set(in_folder())  # a re-run in the same folder must never read an older chat
    began = time.time()
    started = client.command("connected_session_new_command", {
        "app": app, "cwd": str(workdir), "message": task["prompt"] + (NO_KILL if app in ("neyvia", "codex") else ""), "requestId": "bench-" + uuid.uuid4().hex[:12],
        "options": options})
    session_id = str(started.get("id") or started.get("sessionId") or (started.get("session") or {}).get("id") or "")
    run_id = str(started.get("runId") or (started.get("run") or {}).get("id") or "")
    LIVE_RUNS.add(run_id)
    status = "running"
    answered = 0
    run: dict = {}
    # Routed chats: when a step closes (the receipt grows), the hidden check runs on a copy of the folder, so the receipt
    # shows what each step changed (e.g. FAIL after the cheap work, PASS after the step-up). Evidence only: the model and
    # the router never see it.
    after_step: list[dict] = []
    seen_steps = 1
    while time.time() - began < timeout_s:
        time.sleep(3)
        try:
            page = client.command("connected_session_read_command", {"id": session_id, "limit": 5})
        except Exception as error:  # noqa: BLE001 - a new Claude Code chat gets its id once the CLI has started
            if "not a connected session" not in str(error) or time.time() - began > 600:
                raise
            session_id = next((ident for ident in in_folder() if ident not in earlier), session_id)
            continue
        run = page.get("run") or {}
        status = str(run.get("status") or run.get("state") or "").lower()
        steps = (run.get("modelRouting") or {}).get("steps") or []
        if len(steps) > seen_steps and not (run.get("active") is False or status in DONE):
            seen_steps = len(steps)
            closed = steps[-2]
            import shutil
            import tempfile
            copy = Path(tempfile.mkdtemp(prefix="nxstep-")) / workdir.name
            shutil.copytree(workdir, copy, ignore=shutil.ignore_patterns(".claude", "__pycache__", "node_modules"))
            ok, why = check(task, copy)
            shutil.rmtree(copy.parent, ignore_errors=True)
            after_step.append({"after": closed.get("step"), "label": closed.get("label"), "pass": ok, "check": why[:160],
                               "at": round(time.time() - began, 1)})
        if run.get("active") is False or status in DONE:
            break
        for item in page.get("items") or []:
            pass
    else:
        try:
            client.command("connected_session_stop_command", {"runId": run_id})
        except Exception:  # noqa: BLE001
            pass
        status = "timeout"
    seconds = round(time.time() - began, 1)
    LIVE_RUNS.discard(run_id)
    time.sleep(1.5)
    stats = {}
    path = stream_for(state_root, session_id, run_id, began)
    if path:
        import tool_stats
        stats = tool_stats.build_report(tool_stats.load_calls([str(path)]))
    routing = run.get("modelRouting") if isinstance(run.get("modelRouting"), dict) else None
    extra = {"usage": run.get("usage"), "model": run.get("model")}
    if routing:
        extra["routing"] = {"steps": [{k: step.get(k) for k in ("step", "label", "seconds", "toolCalls", "failedCalls",
                                                               "edits", "issues", "stuck", "verdict", "costUsd", "usage")}
                                      for step in routing.get("steps", [])], "steppedUp": routing.get("steppedUp"),
                             "hiddenCheckAfterStep": after_step}
        extra["costUsd"] = routing.get("costUsd")
    elif isinstance(run.get("usage"), dict) and run["usage"].get("costUsd") is not None:
        extra["costUsd"] = float(run["usage"]["costUsd"])
    return {**extra, "seconds": seconds, "status": status, "session": session_id, "run": run_id, "stream": str(path or ""),
            "toolCalls": stats.get("toolCalls", 0), "failedCalls": stats.get("failed", 0),
            "shellCalls": stats.get("shellCalls", 0), "shellFileWorkCalls": stats.get("shellFileWorkCalls", 0),
            "medianToolSeconds": stats.get("medianToolSeconds"), "perTool": stats.get("perTool"),
            "plainFileCalls": stats.get("plainFileCalls", 0), "plainFileServedFast": stats.get("plainFileServedFast", 0),
            "neyviaShellCalls": stats.get("neyviaShellCalls", 0)}


def run_codex(task: dict, workdir: Path, args, timeout_s: int) -> dict:
    """The model through plain `codex exec` in the task folder: no Neyvia service, no Neyvia tools, no Neyvia prompt.
    Tool calls are counted from the JSON event stream."""
    command = [shutil.which("codex") or "codex.cmd", "exec", "--json", "--skip-git-repo-check", "-s", "danger-full-access", "-m", args.model,
               "-c", f'model_reasoning_effort="{args.effort or "low"}"', task["prompt"] + args.prompt_suffix + NO_KILL]
    began = time.time()
    status = "completed"
    events: list[dict] = []
    try:
        run = subprocess.run(command, cwd=workdir, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=timeout_s, stdin=subprocess.DEVNULL)
        for line in run.stdout.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                pass
        if run.returncode:
            status = "error: " + (run.stderr.strip().splitlines() or ["exit %s" % run.returncode])[-1][:100]
    except subprocess.TimeoutExpired:
        status = "timeout"
    seconds = round(time.time() - began, 1)
    started = [e for e in events if e.get("type") == "item.completed" and (e.get("item") or {}).get("type") in
               {"command_execution", "file_change", "mcp_tool_call"}]
    commands = [e["item"] for e in started if e["item"]["type"] == "command_execution"]
    failed = [i for i in commands if i.get("exit_code") not in (0, None)]
    return {"seconds": seconds, "status": status, "toolCalls": len(started), "failedCalls": len(failed),
            "shellCalls": len(commands), "shellFileWorkCalls": 0, "events": len(events)}


def run_cli(task: dict, workdir: Path, args, timeout_s: int) -> dict:
    """The native harness run directly (no service), so any OpenAI-compatible provider can drive it. State stays in the task folder."""
    import os
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8")
    if args.plain:
        env.update(NEYVIA_TOOL_FAST_PATH="0", NEYVIA_TOOL_REPAIR="0")
    command = [sys.executable, "-m", "grant_agent.neyvia_agent", task["prompt"] + NO_KILL, "--root", str(workdir), "--model", args.model,
               "--provider-id", "bench", "--base-url", args.base_url, "--api-key-env", args.api_key_env,
               "--transport", "chat-completions", "--allow-mutations", "--permission-mode", "full-access",
               "--max-turns", "30", "--timeout-seconds", str(max(30, timeout_s - 20)), "--json"]
    if args.effort:
        command += ["--reasoning-effort", args.effort]
    began = time.time()
    status = "completed"
    try:
        run = subprocess.run(command, cwd=workdir, env=env, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=timeout_s, stdin=subprocess.DEVNULL)
        if run.returncode:
            status = "error: " + (run.stderr.strip().splitlines() or ["exit %s" % run.returncode])[-1][:100]
        else:
            try:
                reported = json.loads(run.stdout[run.stdout.find("{"):])
                if str(reported.get("status")) != "completed":
                    status = "failed: " + str((reported.get("recovery") or {}).get("exceptionType") or reported.get("status"))
            except ValueError:
                pass
    except subprocess.TimeoutExpired:
        status = "timeout"
    seconds = round(time.time() - began, 1)
    stats = {}
    streams = sorted((workdir / ".agent_control" / "chat_streams").glob("*.jsonl")) if (workdir / ".agent_control").exists() else []
    if streams:
        import tool_stats
        stats = tool_stats.build_report(tool_stats.load_calls([str(p) for p in streams]))
    return {"seconds": seconds, "status": status, "stream": str(streams[-1]) if streams else "",
            "toolCalls": stats.get("toolCalls", 0), "failedCalls": stats.get("failed", 0),
            "shellCalls": stats.get("shellCalls", 0), "shellFileWorkCalls": stats.get("shellFileWorkCalls", 0),
            "medianToolSeconds": stats.get("medianToolSeconds")}


def clean_env(extra: dict | None = None) -> dict:
    """The environment of a model run that must not reach Paul's live Neyvia: no NEYVIA_/NX_ variables and none of the
    parent Claude Code session's (its CLAUDE_CODE_PLUGIN_DIRS loads the live Neyvia plugin, which connects to port 47881)."""
    import os
    drop = ("NEYVIA_", "NX_", "CLAUDE", "BAGGAGE", "AI_AGENT")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(drop)}
    env.update(PYTHONIOENCODING="utf-8", **(extra or {}))
    return env


def claude_events(lines) -> dict:
    """Facts from one `claude -p --output-format stream-json` run: tool calls, failed calls, cost, turns, session id."""
    calls = failed = shell = runs = 0
    commands: set = set()
    cost = 0.0
    session = ""
    turns = 0
    text = ""
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("type")
        if kind == "assistant":
            for part in (event.get("message") or {}).get("content") or []:
                if part.get("type") == "tool_use":
                    calls += 1
                    shell += part.get("name") in ("Bash", "PowerShell")
                    if part.get("name") in ("Bash", "PowerShell"):
                        commands.add(part.get("id"))
        elif kind == "user":
            for part in (event.get("message") or {}).get("content") or []:
                if isinstance(part, dict) and part.get("type") == "tool_result" and part.get("is_error"):
                    failed += 1
                elif isinstance(part, dict) and part.get("type") == "tool_result" and part.get("tool_use_id") in commands:
                    runs += 1
        elif kind == "result":
            cost += float(event.get("total_cost_usd") or 0)
            turns += int(event.get("num_turns") or 0)
            session = event.get("session_id") or session
            text = str(event.get("result") or "")
    return {"toolCalls": calls, "failedCalls": failed, "shellCalls": shell, "costUsd": round(cost, 4), "turns": turns,
            "passedRuns": runs, "session": session, "final": text[-600:]}


MEMORY_CAP_GB = 4.0


class TreeWatch:
    """Caps for every model run (RULES-41, 1 Nov 18:25): any process in the watched tree above MEMORY_CAP_GB is stopped
    by its PID, and with a deadline the whole tree is stopped by PID when it passes. Never by name. The watched root
    itself is spared when spare_root (a scratch service: its chats' processes are watched, not the service)."""

    def __init__(self, pid: int, deadline_s: float | None = None, spare_root: bool = False):
        import threading
        self.pid, self.deadline, self.spare_root = pid, (time.time() + deadline_s) if deadline_s else None, spare_root
        self.stopped: list[str] = []
        self._done = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        import psutil
        while not self._done.wait(5):
            try:
                root = psutil.Process(self.pid)
                tree = root.children(recursive=True) + ([] if self.spare_root else [root])
            except psutil.Error:
                return
            if self.deadline and time.time() > self.deadline:
                self.kill_tree()
                self.stopped.append("deadline")
                return
            for proc in tree:
                try:
                    if proc.memory_info().rss > MEMORY_CAP_GB * 2 ** 30:
                        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, **hidden_windows_subprocess_kwargs())
                        self.stopped.append(f"memory {proc.pid}")
                except psutil.Error:
                    pass

    def kill_tree(self) -> None:
        subprocess.run(["taskkill", "/PID", str(self.pid), "/T", "/F"], capture_output=True, **hidden_windows_subprocess_kwargs())

    def close(self) -> None:
        self._done.set()


def run_claude(task: dict, workdir: Path, args, timeout_s: int) -> dict:
    """The model alone in its maker's own harness: plain `claude -p` in the task folder, no Neyvia plugin, MCP, prompt or
    settings. Cost is Claude Code's own figure for the run."""
    command = [shutil.which("claude") or "claude", "-p", task["prompt"] + args.prompt_suffix, "--model", args.model,
               "--permission-mode", "bypassPermissions", "--setting-sources", "project", "--strict-mcp-config",
               "--mcp-config", '{"mcpServers":{}}', "--output-format", "stream-json", "--verbose"]
    if args.effort:
        command += ["--effort", args.effort]
    began = time.time()
    status = "completed"
    lines: list[str] = []
    proc = subprocess.Popen(command, cwd=workdir, env=clean_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    LIVE.add(proc.pid)
    watch = TreeWatch(proc.pid, deadline_s=timeout_s + 5)
    try:
        out, err = proc.communicate(timeout=timeout_s)
        lines = out.splitlines()
        if proc.returncode:
            status = "error: " + (err.strip().splitlines() or ["exit %s" % proc.returncode])[-1][:100]
    except subprocess.TimeoutExpired:
        watch.kill_tree()  # the whole tree, by PID: the model's own scripts too
        out, _ = proc.communicate()
        lines = (out or "").splitlines()
        status = "timeout"
    finally:
        watch.close()
        LIVE.discard(proc.pid)
    if any(s.startswith("memory") for s in watch.stopped):
        status = "memory cap: " + status
    facts = claude_events(lines)
    (workdir.parent / f"{task['id']}.stream.jsonl").write_text(chr(10).join(lines), encoding="utf-8")
    return {"seconds": round(time.time() - began, 1), "status": status, "shellFileWorkCalls": 0, **facts}


def own_check(task: dict, workdir: Path) -> bool | None:
    """The check a user's own project would have: the task's visible self-test (selftest.py in the fixture, or the
    task's "ownCheck" command). None when the task has none. The hidden check.py is never used to pick."""
    command = task.get("ownCheck") or ("python selftest.py" if (workdir / "selftest.py").exists() else "")
    if not command:
        return None
    try:
        run = subprocess.run(command.replace("python ", sys.executable + " ", 1).split(), cwd=workdir, capture_output=True,
                             text=True, timeout=120)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return run.returncode == 0


def run_attempts(task: dict, workdir: Path, args, timeout_s: int) -> dict:
    """Several attempts at once: N plain runs of the same model in separate copies of the task folder, judged without
    the hidden check (own self-test first, then fewest failed tool calls, then most passing runs, then the first to
    finish); the chosen copy becomes the task folder. Every attempt is still scored by the hidden check, so the
    summary also shows pass@N, the upper bound a perfect judge would reach."""
    from concurrent.futures import ThreadPoolExecutor
    began = time.time()
    folders = [workdir.parent / f"{task['id']}.a{n}" for n in range(1, args.attempts + 1)]
    for folder in folders:
        prepare(task, folder)

    def attempt(folder: Path) -> dict:
        row = run_claude(task, folder, args, timeout_s)
        (folder.parent / f"{task['id']}.stream.jsonl").replace(folder.parent / f"{folder.name}.stream.jsonl")
        own = own_check(task, folder)
        ok, text = check(task, folder)
        return {**row, "folder": folder.name, "own": own, "hiddenPass": ok, "hiddenCheck": text}

    with ThreadPoolExecutor(max_workers=args.attempts) as pool:
        tries = list(pool.map(attempt, folders))
    order = sorted(range(len(tries)), key=lambda i: (tries[i]["own"] is False, tries[i].get("failedCalls", 0),
                                                     -tries[i].get("passedRuns", 0), tries[i]["seconds"]))
    pick = order[0]
    shutil.rmtree(workdir, ignore_errors=True)
    shutil.copytree(folders[pick], workdir)
    return {"seconds": round(time.time() - began, 1), "status": tries[pick]["status"], "attempts": tries, "picked": pick + 1,
            "passAtN": any(t["hiddenPass"] for t in tries), "costUsd": round(sum(float(t.get("costUsd") or 0) for t in tries), 6),
            "toolCalls": sum(t.get("toolCalls", 0) for t in tries), "failedCalls": sum(t.get("failedCalls", 0) for t in tries),
            "shellCalls": sum(t.get("shellCalls", 0) for t in tries), "shellFileWorkCalls": 0,
            "attemptSecondsMax": max(t["seconds"] for t in tries)}


def run_raw(task: dict, workdir: Path, model: str, timeout_s: int) -> dict:
    """The model alone: the task and every fixture file in one request, files back as JSON, no tools, no retries."""
    import os
    import urllib.request
    key = os.environ.get("OPENCODE_API_KEY") or os.environ.get("OPENCODE_GO_API_KEY")
    if not key:
        raise SystemExit("raw mode needs OPENCODE_API_KEY in the environment")
    files = {str(p.relative_to(workdir)).replace("\\", "/"): p.read_text(encoding="utf-8")
             for p in sorted(workdir.rglob("*")) if p.is_file() and p.name != ".project"}
    prompt = (task["prompt"] + "\n\nThe project files:\n" + json.dumps(files, indent=1) +
              "\n\nAnswer with one JSON object mapping each file path you create or change to its complete new content. "
              "No other text.")
    began = time.time()
    request = urllib.request.Request(
        "https://opencode.ai/zen/go/v1/chat/completions",
        data=json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 8000}).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key}, method="POST")
    status = "completed"
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            text = json.load(response)["choices"][0]["message"]["content"]
        start, end = text.find("{"), text.rfind("}")
        for rel, content in json.loads(text[start:end + 1]).items():
            target = (workdir / rel).resolve()
            if workdir.resolve() in target.parents and isinstance(content, str):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8", newline="")
    except Exception as error:  # noqa: BLE001
        status = "error: " + str(error)[:120]
    return {"seconds": round(time.time() - began, 1), "status": status, "toolCalls": 0, "failedCalls": 0,
            "shellCalls": 0, "shellFileWorkCalls": 0}


def summarize(rows: list[dict], label: str, args) -> dict:
    passed = sum(r["pass"] for r in rows)
    times = [r["seconds"] for r in rows]
    return {
        "label": label, "mode": args.mode, "model": args.model, "effort": args.effort, "tasks": len(rows), "passed": passed,
        "passRatePct": round(100.0 * passed / len(rows), 1) if rows else 0,
        "medianSeconds": round(statistics.median(times), 1) if times else None,
        "totalSeconds": round(sum(times), 1),
        "toolCalls": sum(r.get("toolCalls", 0) for r in rows), "failedCalls": sum(r.get("failedCalls", 0) for r in rows),
        "shellCalls": sum(r.get("shellCalls", 0) for r in rows),
        "shellFileWorkCalls": sum(r.get("shellFileWorkCalls", 0) for r in rows),
        "plainFileCalls": sum(r.get("plainFileCalls", 0) for r in rows),
        "plainFileServedFast": sum(r.get("plainFileServedFast", 0) for r in rows),
        "neyviaShellCalls": sum(r.get("neyviaShellCalls", 0) for r in rows),
        "costUsd": round(sum(float(r.get("costUsd") or 0) for r in rows), 3),
        **({"attempts": args.attempts, "passAtN": sum(bool(r.get("passAtN")) for r in rows)} if getattr(args, "attempts", 1) > 1 else {}),
        "rows": rows, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def print_summary(summary: dict) -> None:
    print(f"\n== {summary['label']}: {summary['passed']}/{summary['tasks']} passed ({summary['passRatePct']} %), "
          f"median {summary['medianSeconds']} s, total {summary['totalSeconds']} s; tool calls {summary['toolCalls']}, "
          f"failed {summary['failedCalls']}, shell {summary['shellCalls']} (file work {summary['shellFileWorkCalls']})")
    for row in summary["rows"]:
        print(f"  {'PASS' if row['pass'] else 'FAIL'} {row['id']:<26} {row['seconds']:>6} s  calls {row.get('toolCalls', 0):>3}  "
              f"failed {row.get('failedCalls', 0):>2}  {row['status'][:14]:<14} {'' if row['pass'] else row['check'][:70]}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://127.0.0.1:48405")
    parser.add_argument("--mode", choices=["neyvia", "raw", "cli", "codex", "claude", "routed"], default="neyvia")
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="")
    parser.add_argument("--prompt-suffix", default="", help="codex mode: text added to every task message")
    parser.add_argument("--api-key-env", default="MINIMAX_API_KEY")
    parser.add_argument("--plain", action="store_true", help="cli mode: switch the fast path and quiet repair off")
    parser.add_argument("--tasks", default="", help="comma separated id prefixes, e.g. 01,04,20")
    parser.add_argument("--label", default="run")
    parser.add_argument("--timeout", type=int, default=480, help="seconds per task")
    parser.add_argument("--state-root", default=str(ROOT))
    parser.add_argument("--work-root", default="", help="folder for the task folders (default .neyvia/bench)")
    parser.add_argument("--app", default="neyvia", help="neyvia mode: the chat app (neyvia = Native on the Codex route, claude-code)")
    parser.add_argument("--routing", choices=["", "on", "off"], default="", help="neyvia mode: per-step model routing for every turn")
    parser.add_argument("--stop-at", type=float, default=85.0, help="stop before a task when the Codex weekly use is at or above this")
    parser.add_argument("--timeout-scale", type=float, default=1.0, help="multiply each task's time limit (routed chats run several steps)")
    parser.add_argument("--attempts", type=int, default=1, help="claude mode: N attempts at once, judged by the task's own self-test")
    parser.add_argument("--resume", action="store_true", help="keep the rows already in results/<label>.json and skip those tasks")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--compare", nargs="+")
    args = parser.parse_args()
    if args.compare:
        for path in args.compare:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            print(f"{data['label']:<28} {data['passed']}/{data['tasks']} passed  median {data['medianSeconds']} s  "
                  f"tool calls {data['toolCalls']}  failed {data['failedCalls']}  shell {data['shellCalls']}")
        return 0
    tasks = load_tasks([t for t in args.tasks.split(",") if t])
    if args.self_test:
        return self_test(tasks)
    client = None
    if args.mode == "neyvia":
        from neyvia_sdk.client import NeyviaClient
        if ":47881" in args.base_url:
            raise SystemExit("never run the benchmark against the live service on port 47881")
        client = NeyviaClient(args.base_url, timeout=60)
        client.sign_in()
        CLIENT.append(client)
        import psutil
        port = int(args.base_url.rsplit(":", 1)[-1].split("/")[0])
        service = next((c.pid for c in psutil.net_connections("tcp") if c.laddr and c.laddr.port == port
                        and c.status == psutil.CONN_LISTEN and c.pid), None)
        if service:
            TreeWatch(service, spare_root=True)  # a chat's process above the memory cap is stopped by its PID
    # Claude Code reads AGENTS.md / CLAUDE.md from every parent folder, and this repo has its own: run those arms where
    # no parent carries instructions, so every arm sees only the task.
    base = (Path(args.work_root) if args.work_root else ROOT / ".neyvia" / "bench") / args.label
    rows = []
    result_file = RESULTS / f"{args.label}.json"
    if args.resume and result_file.exists():
        rows = json.loads(result_file.read_text(encoding="utf-8"))["rows"]
    done_ids = {row["id"] for row in rows}
    for task in tasks:
        if task["id"] in done_ids:
            continue
        weekly = codex_weekly()
        uses_codex = args.mode == "codex" or (args.mode == "neyvia" and args.app in ("neyvia", "codex"))
        if uses_codex and weekly is not None and weekly >= args.stop_at:
            print(f"stopping: Codex weekly use is {weekly} % (limit {args.stop_at} %)", flush=True)
            break
        workdir = base / task["id"]
        prepare(task, workdir)
        limit = min(args.timeout, int(int(task.get("timeoutMinutes", 8)) * 60 * args.timeout_scale))
        try:
            if args.mode == "codex":
                row = run_codex(task, workdir, args, limit)
            elif args.mode == "claude" and args.attempts > 1:
                row = run_attempts(task, workdir, args, limit)
            elif args.mode == "claude":
                row = run_claude(task, workdir, args, limit)
            elif args.mode == "cli":
                row = run_cli(task, workdir, args, limit)
            elif client:
                row = run_native(client, task, workdir, args.model, args.effort, Path(args.state_root), limit,
                                 app=args.app, routing=args.routing)
            else:
                row = run_raw(task, workdir, args.model, limit)
        except Exception as error:  # noqa: BLE001
            row = {"seconds": 0.0, "status": "error: " + str(error)[:100]}
        ok, text = check(task, workdir)
        row.update({"id": task["id"], "title": task["title"], "pass": ok, "check": text, "codexWeeklyAfter": codex_weekly()})
        rows.append(row)
        print(f"{'PASS' if ok else 'FAIL'} {task['id']} {row['seconds']} s {row['status']} {'' if ok else text}", flush=True)
        RESULTS.mkdir(exist_ok=True)
        result_file.write_text(json.dumps(summarize(rows, args.label, args), indent=1), encoding="utf-8")  # kept after every task
    _stop_left_over(client)
    if not rows:
        return 1
    summary = summarize(rows, args.label, args)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{args.label}.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print_summary(summary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        _stop_left_over(CLIENT[0] if CLIENT else None)  # also on an error or Ctrl+C: no chat or claude -p left running
