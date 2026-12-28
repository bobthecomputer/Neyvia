"""Bounded execution and discovery for local native commands."""

from __future__ import annotations

import codecs
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .subprocess_utils import (POWERSHELL_UTF8, batch_folder, cmd_folder, drive_letter_folder, hidden_windows_subprocess_kwargs,
                               windows_command_line)


DEFAULT_TIMEOUT_MS = 120_000  # like Claude Code's Bash; 21 Nov: 30 s killed ordinary builds
MAX_TIMEOUT_MS = 3_600_000  # an hour for long builds and installs
DEFAULT_OUTPUT_CHARS = 30_000
MAX_OUTPUT_CHARS = 200_000
MIN_OUTPUT_CHARS = 128
_READ_CHUNK = 8192
# A command that printed nothing and used no CPU
# (its whole process tree) for this long is waiting on something that will not come (a prompt, a lock, a dead
# pipe); it is stopped with that reason instead of holding the turn until the full timeout.
STALL_SECONDS = 300.0
_POLL_SECONDS = 2.0


def _own_python() -> str:
    """The Python Neyvia runs on, by the path it was started with. On a Mac a virtual environment's python is a link, and
    following it starts the bare Python without the environment's packages."""
    return os.path.abspath(sys.executable)


def _resolve_executable(shell: str) -> str:
    if shell == "python":
        return _own_python()
    elif shell == "powershell":
        candidates = ("pwsh", "powershell") if os.name == "nt" else ("pwsh",)
        executable = None
        for candidate in candidates:
            executable = shutil.which(candidate)
            if executable:
                break
    elif shell == "cmd":
        executable = shutil.which("cmd.exe") or shutil.which("cmd") if os.name == "nt" else None
    elif shell == "bash":
        executable = shutil.which("bash")
    else:
        raise ValueError(f"Unsupported command shell: {shell}")
    if not executable:
        raise RuntimeError(f"The requested shell '{shell}' is not available on this system.")
    return str(Path(executable).resolve())


def _select_shell(requested: str) -> str:
    if requested != "auto":
        return requested
    if os.name == "nt":
        for candidate in ("pwsh", "powershell"):
            if shutil.which(candidate):
                return "powershell"
        raise RuntimeError("No PowerShell executable is available for shell='auto'.")
    if shutil.which("bash"):
        return "bash"
    raise RuntimeError("No Bash executable is available for shell='auto'.")


def _build_argv(shell: str, executable: str, command: str) -> list[str]:
    if shell == "python":
        return [executable, "-c", command]
    if shell == "powershell":
        return [executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", POWERSHELL_UTF8 + command]
    if shell == "bash":
        return [executable, "--noprofile", "--norc", "-c", command]
    if shell == "cmd":
        return [executable, "/d", "/s", "/c", command]
    raise ValueError(f"Unsupported command shell: {shell}")


def _read_bounded(stream, limit: int, sink: dict[str, Any], key: str) -> None:
    decoder = codecs.getincrementaldecoder("utf-8")("console")
    kept: list[str] = []
    kept_chars = 0
    overflow = False
    try:
        while True:
            data = stream.read(_READ_CHUNK)
            if not data:
                break
            sink["lastOutput"] = time.monotonic()
            decoded = decoder.decode(data)
            if decoded:
                room = limit - kept_chars
                if room > 0:
                    kept.append(decoded[:room])
                    kept_chars += min(len(decoded), room)
                if len(decoded) > room:
                    overflow = True
        tail = decoder.decode(b"", final=True)
        if tail:
            room = limit - kept_chars
            if room > 0:
                kept.append(tail[:room])
                kept_chars += min(len(tail), room)
            if len(tail) > room:
                overflow = True
    finally:
        try:
            stream.close()
        except OSError:
            pass
    sink[key] = "".join(kept)
    sink[f"{key}Truncated"] = overflow


def _repair_utf16_misdecode(text: str) -> str:
    """Undo UTF-16 output read as UTF-8 (every other character a NUL).

    Some Windows tools ignore the console code page. Their ASCII text then
    arrives with a NUL after every letter, which neither people nor models can read.
    """
    nulls = text.count(chr(0))
    if not nulls or nulls < len(text) // 5:
        return text
    return text.replace(chr(0xFEFF), "").replace(chr(0), "")


def _stop_process_tree(process: subprocess.Popen[bytes]) -> bool:
    try:
        if os.name == "nt":
            stopped = subprocess.run(
                ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
                **hidden_windows_subprocess_kwargs(),
            )
            tree_stopped = stopped.returncode == 0
        else:
            from .process_tree import stop_tree
            tree_stopped = stop_tree(process.pid, process)
    except (OSError, subprocess.TimeoutExpired):
        tree_stopped = False
    if process.poll() is None:
        try:
            process.kill()
        except OSError:
            pass
    return tree_stopped


# A recursive walk of a big workspace outruns the command timeout (21 Oct: native lanes lost 20-30 s per
# Get-ChildItem -Recurse); workspace.search walks it with ripgrep in about a second and never times out empty.
RECURSIVE_SEARCH = re.compile(r"-Recurse\b|\s/s\b|\bgrep\s+-\w*[rR]|\bfind\s+[./\w]|\b(?:rg|findstr|tree|Select-String|dir)\b|\*\*",
                              re.IGNORECASE)
SEARCH_ROUTE = ("Recursive searches over a large folder outrun the timeout. Use the workspace.search tool instead: "
                "query plus includeGlob for text, or an empty query to find files by name (includeGlob \"**/*Name*\"); "
                "it skips generated folders and returns what it found instead of timing out. Or narrow the command to "
                "an exact folder.")
# 21 Nov, Paul: no needless whole scans. A recursive search rooted at a drive, the filesystem root or the home folder
# reads the whole disk for an answer a narrower path gives; it is refused before it starts, with the way to narrow it.
_WIDE_ROOT = re.compile(r"""(?:^|[\s"'=(])(?:[A-Za-z]:[\\/]?|/|~[\\/]?|\$HOME[\\/]?|\$env:USERPROFILE[\\/]?|%USERPROFILE%[\\/]?)(?=$|[\s"')|;])""",
                        re.IGNORECASE)


def wide_scan(command: str, cwd: Path) -> bool:
    """True for a recursive search over a whole drive or the home folder (named in the command, or as the folder)."""
    if not RECURSIVE_SEARCH.search(command):
        return False
    if _WIDE_ROOT.search(command):
        return True
    home = Path.home().resolve()
    return cwd == home or cwd.parent == cwd


def _tree_cpu_seconds(pid: int, job=None) -> float | None:
    """CPU time used so far by a process and its children; None when it cannot be read. A Windows job has counted it
    already; psutil first lists every process of the PC, which holds up this whole program for 0.1 to 0.5 s on a busy one."""
    try:
        if job is not None:
            import win32job
            used = win32job.QueryInformationJobObject(job, win32job.JobObjectBasicAccountingInformation)
            return (used["TotalUserTime"] + used["TotalKernelTime"]) / 1e7
        import psutil
        root = psutil.Process(pid)
        total = 0.0
        for proc in [root, *root.children(recursive=True)]:
            try:
                times = proc.cpu_times()
                total += times.user + times.system
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return total
    except Exception:  # noqa: BLE001 - without psutil only the timeout bounds the command
        return None


_CREATE_SUSPENDED = 0x00000004


def _own_tree(process: subprocess.Popen[bytes], watch=None):
    """Put a program that was started suspended into a Windows job that ends everything it starts when the job's handle
    closes, then let it run. Suspended first: Git's bash.exe starts the real shell at once, outside a job set later."""
    import ctypes
    job = None
    try:
        import win32job
        job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | win32job.JOB_OBJECT_LIMIT_JOB_MEMORY
        info["JobMemoryLimit"] = int(os.environ.get("NEYVIA_JOB_MEMORY_MB", "4096")) * 1024 * 1024
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
        if watch is not None:
            watch.begin(job)
        win32job.AssignProcessToJobObject(job, int(process._handle))
    except Exception:  # noqa: BLE001 - no job support here: the ordinary stop still applies
        job = None
    ctypes.WinDLL("ntdll").NtResumeProcess(ctypes.c_void_p(int(process._handle)))
    return job


def _pids() -> set[int]:
    """Every process there is now, read the quick way of each system."""
    if os.name == "nt":
        from .process_tree import parent_map
        return set(parent_map(0))
    import psutil
    return set(psutil.pids())


def _end_marked(mark: str, before: set[int]) -> None:
    """End what a Store program's command left running. PowerShell from the Microsoft Store is a packaged program, and
    whatever it starts leaves the job above (15 Dec 2026), so those processes are known by a mark in their environment.
    The same mark finds a program that started its own process group on macOS and Linux."""
    import psutil
    for _ in range(3):
        left = []
        for pid in _pids() - before:
            try:
                process = psutil.Process(pid)
                if process.environ().get("NEYVIA_COMMAND_MARK") == mark:
                    left.append(process)
                    process.kill()
            except (psutil.Error, OSError, SystemError):  # psutil raises the last one on a Mac for a program that ends while it is read
                continue
        if not left:
            return
        psutil.wait_procs(left, timeout=2)


def _peak_mb(job) -> int | None:
    import win32job
    return win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)["PeakJobMemoryUsed"] // (1024 * 1024)


def _execute_local_command(arguments: dict[str, Any], *, default_cwd: str | Path,
                          argv: list[str] | None = None, env: dict[str, str] | None = None,
                          end_tree: bool = False, watch=None) -> dict[str, Any]:
    """Run a command in a shell. `argv` (night 40, tool_repair.route) starts that program directly instead, with the
    same limits, capture and result shape, when the command is one plain program call that needs no shell.
    `env` replaces this process's environment for the command (neyvia.prove runs a check inside a copy of the
    project); with `end_tree` nothing the command started outlives it, and `watch` (prove/outside.py) follows its Windows job.
    Elsewhere there is no job: the process group is ended, and what left the group is known by the same mark."""
    command = arguments.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command must be a non-empty string")
    requested_shell = arguments.get("shell", "auto")
    if requested_shell not in {"auto", "powershell", "python", "bash", "cmd"}:
        raise ValueError("shell must be auto, powershell, python, bash, or cmd")
    shell = _select_shell(requested_shell)

    cwd_value = arguments.get("cwd") or str(default_cwd)
    cwd = Path(str(cwd_value)).expanduser()
    if not cwd.is_absolute():
        cwd = Path(default_cwd) / cwd
    cwd = cwd.resolve(strict=True)
    if not cwd.is_dir():
        raise ValueError("cwd must identify an existing directory")

    timeout_ms = arguments.get("timeoutMs", DEFAULT_TIMEOUT_MS)
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not 1 <= timeout_ms <= MAX_TIMEOUT_MS:
        raise ValueError(f"timeoutMs must be an integer between 1 and {MAX_TIMEOUT_MS}")
    max_output_chars = arguments.get("maxOutputChars", DEFAULT_OUTPUT_CHARS)
    if isinstance(max_output_chars, bool) or not isinstance(max_output_chars, int) or not MIN_OUTPUT_CHARS <= max_output_chars <= MAX_OUTPUT_CHARS:
        raise ValueError(f"maxOutputChars must be an integer between {MIN_OUTPUT_CHARS} and {MAX_OUTPUT_CHARS}")

    if arguments.get("wideScan") is not True and wide_scan(command, cwd):
        return {"ok": False, "status": "refused", "error": "This searches a whole drive or the home folder, which is slow "
                "and rarely needed. " + SEARCH_ROUTE + " Pass wideScan true only when the whole drive really is the "
                "question.", "shell": shell, "command": command, "cwd": str(cwd), "exitCode": None, "stdout": "",
                "stderr": "", "durationMs": 0, "truncated": False, "timedOut": False, "stalled": False}
    folder = drive_letter_folder(cwd)
    if shell == "cmd" or argv:
        try:
            batch_folder(argv, folder) if argv else cmd_folder(folder)
        except NotADirectoryError as error:
            return {"ok": False, "status": "refused", "error": str(error), "shell": shell, "command": command, "cwd": str(cwd),
                    "exitCode": None, "stdout": "", "stderr": "", "durationMs": 0, "truncated": False, "timedOut": False,
                    "stalled": False}
    if argv is None:
        executable = _resolve_executable(shell)
        argv = _build_argv(shell, executable, command)
    else:
        executable = argv[0]
    from .saved_keys import without
    from .tool_discovery import command_env
    # shell="python" is Neyvia's own Python and keeps Neyvia's own settings; what a command names is the person's.
    child_env = dict(env) if env is not None else os.environ.copy() if shell == "python" else command_env()
    child_env = without(child_env)  # the model's own key is not for the project's commands
    child_env.pop("NEYVIA_CHANGE_RECORD", None)  # nor the chat's list of changes, which the chat's own tools keep
    from .resource_admission import CURRENT_LEASE
    if CURRENT_LEASE.get() is not None:
        child_env["NEYVIA_RESOURCE_PARENT_ID"] = CURRENT_LEASE.get().row["id"]
    child_env["PYTHONUTF8"] = "1"
    child_env["PYTHONIOENCODING"] = "utf-8"
    # wsl.exe writes UTF-16 to pipes unless asked for UTF-8.
    child_env["WSL_UTF8"] = "1"
    captures: dict[str, Any] = {}
    started = time.perf_counter()
    start_options = hidden_windows_subprocess_kwargs(new_process_group=True)
    before: set[int] | None = None
    if end_tree and os.name == "nt":
        start_options["creationflags"] |= _CREATE_SUSPENDED
        if "\\windowsapps\\" in str(executable).lower():
            before, child_env["NEYVIA_COMMAND_MARK"] = _pids(), uuid.uuid4().hex
    elif end_tree:
        before, child_env["NEYVIA_COMMAND_MARK"] = _pids(), uuid.uuid4().hex
    process = subprocess.Popen(
        windows_command_line(argv) if os.name == "nt" else argv,
        cwd=str(folder),
        env=child_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        bufsize=0,
        start_new_session=os.name != "nt",
        **start_options,
    )
    tree = _own_tree(process, watch if before is None else None) if end_tree and os.name == "nt" else None
    from .resource_admission import CURRENT_LEASE
    lease = CURRENT_LEASE.get()
    if lease is not None:
        try:
            lease.attach(process, enforce_memory=tree is None or before is not None)  # a job has its own limit
        except BaseException:
            _stop_process_tree(process)
            raise
    assert process.stdout is not None and process.stderr is not None
    readers = [
        threading.Thread(target=_read_bounded, args=(process.stdout, max_output_chars, captures, "stdout"), daemon=True),
        threading.Thread(target=_read_bounded, args=(process.stderr, max_output_chars, captures, "stderr"), daemon=True),
    ]
    for reader in readers:
        reader.start()

    timed_out = False
    stalled = False
    tree_stopped: bool | None = None
    stall_after = float(arguments.get("stallSeconds") or STALL_SECONDS)
    try:
        deadline = time.monotonic() + timeout_ms / 1000
        own = tree if before is None else None  # what a Store program starts is not in the job
        quiet_since, cpu_seen = time.monotonic(), _tree_cpu_seconds(process.pid, own)
        while True:
            try:
                process.wait(timeout=max(0.01, min(_POLL_SECONDS, deadline - time.monotonic())))
                break
            except subprocess.TimeoutExpired:
                now = time.monotonic()
                if now >= deadline:
                    raise
                cpu = _tree_cpu_seconds(process.pid, own)
                last_output = float(captures.get("lastOutput") or 0.0)
                busy = cpu is not None and (cpu_seen is None or cpu > cpu_seen + 0.05)
                if last_output > quiet_since or busy:
                    quiet_since, cpu_seen = now, cpu
                elif cpu is not None and now - quiet_since >= stall_after:
                    stalled = True
                    raise
    except subprocess.TimeoutExpired:
        timed_out = not stalled
        tree_stopped = _stop_process_tree(process)
    except BaseException:
        _stop_process_tree(process)
        raise
    finally:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _stop_process_tree(process)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        if tree is not None:
            if watch is not None:
                watch.end()
            if before is None:  # a Store program's children are not in the job, so its peak would be wrong
                captures["peakMb"] = _peak_mb(tree)
            tree.Close()
        if end_tree and os.name != "nt":
            from .process_tree import stop_tree
            stop_tree(process.pid, process)
        if before is not None:
            _end_marked(child_env["NEYVIA_COMMAND_MARK"], before)
        for reader in readers:
            reader.join(timeout=5)
    capture_incomplete = any(reader.is_alive() for reader in readers)
    if capture_incomplete:
        _stop_process_tree(process)
        for reader in readers:
            reader.join(timeout=1)

    duration_ms = max(1, int((time.perf_counter() - started) * 1000))
    stdout = _repair_utf16_misdecode(str(captures.get("stdout", "")))
    stderr = _repair_utf16_misdecode(str(captures.get("stderr", "")))
    output_was_truncated = bool(captures.get("stdoutTruncated") or captures.get("stderrTruncated"))
    if len(stdout) + len(stderr) > max_output_chars:
        output_was_truncated = True
        stdout_budget = max_output_chars // 2
        stderr_budget = max_output_chars - stdout_budget
        stdout = stdout[:stdout_budget]
        stderr = stderr[:stderr_budget]
        remaining = max_output_chars - len(stdout) - len(stderr)
        if remaining and len(stdout) < max_output_chars:
            extra = min(remaining, max_output_chars - len(stdout))
            stdout = stdout + str(captures.get("stdout", ""))[len(stdout):len(stdout) + extra]
            remaining -= extra
        if remaining and len(stderr) < max_output_chars:
            stderr = stderr + str(captures.get("stderr", ""))[len(stderr):len(stderr) + remaining]
    exit_code = process.returncode
    ok = not timed_out and not stalled and not capture_incomplete and exit_code == 0
    if stalled:
        status = "stalled"
    elif timed_out:
        status = "timed_out"
    elif capture_incomplete:
        status = "capture_incomplete"
    elif ok:
        status = "completed"
    else:
        status = "failed"
    if stalled:
        error = (f"Command stopped: no output and no CPU use for {int(stall_after)} seconds, so it was waiting on "
                 "something that would not come (an input prompt, a lock or a network call). Run it non-interactively "
                 "(add -y / --yes / -NonInteractive, or stdin from a file), or pass stallSeconds for a long silent wait.")
    elif timed_out:
        error = f"Command timed out after {timeout_ms} ms."
        if RECURSIVE_SEARCH.search(command):
            error += " " + SEARCH_ROUTE
    elif capture_incomplete:
        error = "Command output capture was incomplete."
    elif exit_code != 0:
        error = f"Command exited with code {exit_code}."
    else:
        error = ""
    return {
        "ok": ok,
        "status": status,
        "error": error,
        "shell": shell,
        "command": command,
        "resolvedExecutable": executable,
        "cwd": str(cwd),
        "exitCode": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "durationMs": duration_ms,
        "truncated": output_was_truncated,
        "stdoutTruncated": bool(captures.get("stdoutTruncated") or len(stdout) < len(str(captures.get("stdout", "")))),
        "stderrTruncated": bool(captures.get("stderrTruncated") or len(stderr) < len(str(captures.get("stderr", "")))),
        "timedOut": timed_out,
        "stalled": stalled,
        "processTreeStopped": tree_stopped,
        "captureIncomplete": capture_incomplete,
        **({"peakMemoryMb": captures["peakMb"]} if captures.get("peakMb") else {}),
    }


def execute_local_command(arguments: dict[str, Any], *, default_cwd: str | Path,
                          argv: list[str] | None = None) -> dict[str, Any]:
    """Admit the real child tree while its parent stage yields CPU capacity."""
    from .resource_admission import ResourceAdmission, CURRENT_LEASE, caller_priority, useful_wait
    with useful_wait("managed subprocess/build/download"):
        lease = ResourceAdmission().lease(cpu=1, memory_mb=int(os.environ.get("NEYVIA_JOB_MEMORY_MB", "4096")), heavy=True, priority=caller_priority(), label="terminal.exec")
        lease.acquire(timeout=max(1, arguments.get("timeoutMs", DEFAULT_TIMEOUT_MS) / 1000))
        token = CURRENT_LEASE.set(lease)
        try:
            result = _execute_local_command(arguments, default_cwd=default_cwd, argv=argv)
            lease.checkpoint()
            return result
        finally:
            CURRENT_LEASE.reset(token)
            lease.release()


def _available(name: str) -> str | None:
    return shutil.which(name)


def inspect_local_environment(*, default_cwd: str | Path) -> dict[str, Any]:
    shells: dict[str, str | None] = {
        "powershell": _available("pwsh") or _available("powershell"),
        "cmd": (_available("cmd.exe") or _available("cmd")) if os.name == "nt" else None,
        "bash": _available("bash"),
    }
    return {
        "ok": True,
        "status": "observed",
        "operatingSystem": platform.system(),
        "platform": platform.platform(),
        "cwd": str(Path.cwd()),
        "workspaceRoot": str(Path(default_cwd).resolve()),
        "python": {"executable": _own_python(), "version": platform.python_version()},
        "executables": {
            "node": _available("node"),
            "git": _available("git"),
            "python": _own_python(),
            "shells": shells,
        },
        "environmentValuesIncluded": False,
    }
