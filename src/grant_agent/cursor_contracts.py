"""Executable contracts for background probes and private CUA helper discovery.

Run against a fresh disposable root, never the live workspace's data. OS starts
on the public backend are a separate receipt, not inferred from these checks.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from .proofs_e_wz import require


def check_idle_budget(starts, *, backend_pid, seconds, complete, limit_per_minute=12, initial_descendants=()):
    """Check an actual warmed idle backend process-start capture, descendants included."""
    require(seconds >= 30, "cursor.idle-budget", "capture is shorter than 30 seconds")
    require(complete is True, "cursor.idle-budget", "sampled process polling is not a complete start trace")
    owned = {int(backend_pid), *(int(pid) for pid in initial_descendants)}
    for _ in range(len(starts) + 1):
        found = {int(row["pid"]) for row in starts if int(row["parent"]) in owned}
        if found <= owned:
            break
        owned.update(found)
    count = sum(int(row["pid"]) in owned for row in starts)
    require(count <= limit_per_minute * seconds / 60, "cursor.idle-budget",
            f"idle backend started {count} processes in {seconds}s; limit {limit_per_minute}/min")
    return {"count": count, "seconds": seconds, "limitPerMinute": limit_per_minute}


def self_check(root, *, idle_seconds=30):
    """Real Git and pinned driver, including recreated callers and failure paths."""
    inherited = [key for key in os.environ if key.startswith(("NEYVIA_", "NX_", "FLUXIO_"))]
    require(not inherited, "cursor.scratch", "clear inherited application environment before running")
    root = Path(root).resolve()
    require(root.is_dir() and not any(root.iterdir()), "cursor.scratch", "a fresh empty scratch root is required")
    repo, state = root / "repo", root / "state"
    for path in (repo, state):
        require(path.resolve().is_relative_to(root), "cursor.scratch", "write escaped scratch root")
        path.mkdir()
    from .subprocess_utils import hidden_windows_subprocess_kwargs, git_probe, git_executable
    from .connected_sessions.sidebar_cleanup import SidebarSafetyObserver
    from .code_map import CodeMap
    from .connected_sessions.claude import ClaudeAdapter
    kwargs = hidden_windows_subprocess_kwargs()
    require(kwargs["startupinfo"].dwFlags & 0x80, "cursor.hidden-feedback", "no-feedback flag is absent")
    from .subprocess_utils import install_hidden_subprocess_default
    install_hidden_subprocess_default()
    hidden_probe = '''import ctypes,json
from grant_agent.cua_desktop import _STARTUPINFO
s=_STARTUPINFO(); ctypes.windll.kernel32.GetStartupInfoW(ctypes.byref(s))
print(json.dumps({'flags':s.dwFlags,'show':s.wShowWindow,'console':ctypes.windll.kernel32.GetConsoleWindow()}))
'''
    startups = []
    caller_startup = subprocess.STARTUPINFO()
    caller_startup.dwFlags = 0x40  # FORCEONFEEDBACK must not override the hidden policy.
    for options in ({}, {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP},
                    {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": caller_startup}):
        hidden = subprocess.run([sys.executable, "-c", hidden_probe], capture_output=True, text=True, timeout=15, **options)
        startup = json.loads(hidden.stdout) if hidden.returncode == 0 else {}
        require(startup.get("flags", 0) & 0x80 and not startup.get("flags", 0) & 0x40 and startup.get("console") == 0,
                "cursor.hidden-feedback", "real hidden child startup did not suppress feedback and console")
        startups.append(startup)
    require(caller_startup.dwFlags == 0x40, "cursor.hidden-feedback", "caller-owned startup info was mutated")
    positional = subprocess.Popen([sys.executable, "-c", hidden_probe], -1, None, None,
        subprocess.PIPE, subprocess.PIPE, None, True, False, None, None, False,
        caller_startup, subprocess.CREATE_NO_WINDOW)
    output, _ = positional.communicate(timeout=15)
    startup = json.loads(output) if positional.returncode == 0 else {}
    require(startup.get("flags", 0) & 0x80 and not startup.get("flags", 0) & 0x40
            and startup.get("console") == 0 and caller_startup.dwFlags == 0x40,
            "cursor.hidden-feedback", "positional hidden startup lost feedback suppression or mutated caller")
    startups.append(startup)
    subprocess.run([git_executable(), "init", str(repo)], check=True, capture_output=True, **kwargs)
    claude_config = state / "claude"
    claude_config.mkdir()
    (claude_config / "sessions").mkdir()
    def claude_probe():
        adapter = ClaudeAdapter(config_dir=claude_config, extra_env={"CLAUDE_CONFIG_DIR": str(claude_config)})
        return adapter._agents_entries()
    launches = []
    active = [True]
    def audit(event, args):
        if active[0] and event == "subprocess.Popen":
            launches.append({"at": time.monotonic(), "args": args[1]})
    sys.addaudithook(audit)
    try:
        def display():
            observer = SidebarSafetyObserver([{"path": str(repo)}])
            return observer.observe_cached(repo)
        clean = display()
        deadline = time.monotonic() + 10
        while clean["has_uncommitted"] is None and time.monotonic() < deadline:
            time.sleep(.05)
            clean = display()
        require(clean["has_uncommitted"] is False, "cursor.display-cache", "initial clean Git state not observed")
        CodeMap(repo, db_path=state / "map.sqlite3")._source_paths()
        claude_rows = claude_probe()
        warm_count = len(launches)
        started = time.monotonic()
        refreshes = 0
        while time.monotonic() - started < idle_seconds:
            display()
            CodeMap(repo, db_path=state / "map.sqlite3")._source_paths()
            claude_probe()
            refreshes += 1
            time.sleep(.25)
        idle_count = len(launches) - warm_count
        # Claude's explicit 30-second crash-recovery recheck may fall at the
        # final boundary. Unchanged Git probes must never recur in this window.
        idle_git = [row for row in launches[warm_count:] if Path(row["args"][0]).name.lower() == "git.exe"]
        require(not idle_git and idle_count <= 1, "cursor.idle-budget", "unchanged recreated callers exceeded idle probe budget")
        target = repo / "added.py"
        require(target.resolve().is_relative_to(root), "cursor.scratch", "write escaped scratch root")
        target.write_text("def current_symbol(): pass\n", encoding="utf-8")
        fresh = SidebarSafetyObserver([{"path": str(repo)}]).observe(repo)
        require(fresh["has_uncommitted"] is True, "cursor.fresh-safety", "archive safety reused the stale clean display")
        paths = CodeMap(repo, db_path=state / "map.sqlite3")._source_paths()
        require("added.py" in paths, "cursor.map-invalidation", "new source file was hidden by shared cache")
        subprocess.run([git_executable(), "-C", str(repo), "add", "added.py"], check=True, capture_output=True, **kwargs)
        require(git_probe(repo, "status", "--porcelain", cached=True).stdout.startswith("A "),
                "cursor.metadata-invalidation", "index change did not invalidate cached Git status")
        result = {"warmLaunches": warm_count, "idleLaunches": idle_count, "idleSeconds": idle_seconds,
                  "refreshes": refreshes, "freshSafetyDirty": fresh["has_uncommitted"],
                  "newSourceVisible": True, "noFeedback": True, "git": git_executable()}
        result.update(idleGitLaunches=len(idle_git), claudeDiscovery="observed" if claude_rows is not None else "unknown")
        result["realChildStartup"] = startups
    finally:
        active[0] = False
    if os.name == "nt":
        result["privateDriver"] = private_driver_check(state)
    return result


def private_driver_check(root):
    """Discover the real pinned helper's tools on a private desktop, then reap only it."""
    import psutil
    from .cua_desktop import AgentDesktop
    from .cua_upstream import UpstreamDriver
    root = Path(root).resolve()
    try:
        UpstreamDriver(root)
    except RuntimeError as error:
        require("isolated_desktop_required" in str(error), "cursor.driver-isolation", "missing desktop failure was imprecise")
    else:
        require(False, "cursor.driver-isolation", "driver started without a private desktop")
    desktop = AgentDesktop(profile_root=root)
    driver = None
    try:
        driver = UpstreamDriver(root, desktop=desktop)
        tools = driver.list_tools()
        proc = driver._transport._proc
        windows = driver.call("list_windows", {}).get("structuredContent", {}).get("windows")
        names, unreadable = [], 0
        for thread in psutil.Process(proc.pid).threads():
            handle = desktop.u.GetThreadDesktop(thread.id)
            if handle:
                names.append(desktop._object_name(handle))
            else:
                unreadable += 1
        require(set(names) <= {desktop.desktop_name} and desktop.owns_pid(proc.pid) and windows == [],
                "cursor.driver-isolation", "driver saw owner windows or escaped its private job")
        # Windows denies cross-process GetThreadDesktop on private threads here.
        # Obtain an independent self-report through the exact same launch path,
        # rather than relabelling access-denied as a verified desktop name.
        probe = r'''import ctypes,json
from ctypes import wintypes as W
u=ctypes.WinDLL('user32',use_last_error=True); k=ctypes.WinDLL('kernel32')
u.GetThreadDesktop.argtypes=[W.DWORD]; u.GetThreadDesktop.restype=W.HANDLE
u.GetUserObjectInformationW.argtypes=[W.HANDLE,ctypes.c_int,ctypes.c_void_p,W.DWORD,ctypes.POINTER(W.DWORD)]
h=u.GetThreadDesktop(k.GetCurrentThreadId()); b=ctypes.create_unicode_buffer(256); n=W.DWORD()
assert u.GetUserObjectInformationW(h,2,b,ctypes.sizeof(b),ctypes.byref(n))
print(json.dumps({'desktop':b.value}),flush=True)
'''
        child = desktop.launch_stdio([sys.executable, "-I", "-c", probe], cwd=str(root), env={},
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    expected_sha256=hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest())
        try:
            observed = json.loads(child.stdout.readline())
            require(child.wait(10) == 0 and observed["desktop"] == desktop.desktop_name,
                    "cursor.driver-isolation", "same-path native child reported the owner's desktop")
        finally:
            if child.poll() is None:
                child.terminate(); child.wait(3)
            for stream in (child.stdin, child.stdout, child.stderr):
                stream.close()
        pid = proc.pid
        driver.close()
        require(proc.poll() is not None, "cursor.driver-isolation", "owned helper survived close")
        return {"pid": pid, "tools": len(tools), "readableThreadDesktops": sorted(set(names)),
                "unreadableThreads": unreadable, "sameLaunchPathSelfReport": observed,
                "privateDriverWindows": windows,
                "jobOwned": True, "reaped": True, "missingDesktopRefused": True}
    finally:
        if driver:
            driver.close()
        desktop.close()
