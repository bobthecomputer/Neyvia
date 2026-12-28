"""Open Claude Code's real CLI for the person: ``neyvia.claude.open_cli`` and its UI button.

Two ways, both only on the person's click:

* **View** (a Neyvia-started turn is running): the turn's hidden ConPTY is shown in Neyvia's terminal pane through a
  ``LiveView`` registered next to the pane's own terminals. It is read-only. "Take over" lets the person's own
  keystrokes through (their input, nothing Neyvia types). Attaching resizes the ConPTY to the pane, which makes Claude
  Code redraw cleanly.
* **Terminal** (the session is idle or finished): a generated script (``.cmd``, on a Mac ``.command``) that sets the
  environment and runs ``claude --plugin-dir <mod> --resume <session>`` in a new terminal window. Neyvia holds the session
  (it starts no turn in it) until the mod reports the session ended, or the script says Claude Code is gone. A window that
  could not be opened holds nothing.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import claude_code_host as host
from . import tool_discovery

BUFFER_CHARS = 512 * 1024
HOLD_SECONDS = 6 * 3600
UNSAFE = '"%^&|<>\r\n'


class LiveView:
    """A running Claude Code turn's ConPTY as a pane terminal. Duck-types ``neyvia_panes.Terminal``."""

    def __init__(self, run_id: str, cwd: str, term: Any, title: str = "Claude Code"):
        self.id = "claude:" + run_id
        self.run_id = run_id
        self.cwd = str(cwd)
        self.shell = "claude"
        self.title = title
        self.term = term
        self.created = self.last_output = time.time()
        self.chunks: list[str] = []
        self.start = 0
        self.total = 0
        self.alive = True
        self.exit_code = None
        self.cond = threading.Condition()
        self.target = ""
        self.typed = ""
        self.readonly = True
        self.takeover = False
        self.size: tuple[int, int] | None = None

    # fed by the run's reader thread
    def feed(self, data: str) -> None:
        with self.cond:
            self.chunks.append(data)
            self.total += len(data)
            self.last_output = time.time()
            size = self.total - self.start
            while size > BUFFER_CHARS and len(self.chunks) > 1:
                dropped = self.chunks.pop(0)
                self.start += len(dropped)
                size -= len(dropped)
            self.cond.notify_all()

    def finish(self, code: int | None = None) -> None:
        with self.cond:
            self.alive = False
            self.exit_code = code
            self.cond.notify_all()

    def since(self, cursor: int) -> tuple[str, int, bool]:
        with self.cond:
            reset = cursor < self.start
            text = "".join(self.chunks)
            return text[max(0, cursor - self.start):], self.total, reset

    def write(self, data: str) -> None:
        if not self.alive:
            raise ValueError("This Claude Code turn has ended")
        if not self.takeover:
            raise ValueError("Read-only view. Press Take over to type into Claude Code yourself.")
        self.term.write(data)  # the person's own keystrokes

    def resize(self, cols: int, rows: int) -> None:
        if self.alive and (cols, rows) != self.size:
            self.size = (cols, rows)
            self.term.setwinsize(rows, cols)

    def close(self) -> None:
        unregister(self.id)  # closing the tab never ends the turn

    def summary(self) -> dict[str, Any]:
        return {"id": self.id, "cwd": self.cwd, "target": self.target, "typed": "", "shell": "claude", "alive": self.alive,
                "exitCode": self.exit_code, "created": self.created, "lastOutput": self.last_output, "cursor": self.total,
                "readonly": self.readonly, "takeover": self.takeover, "claude": True, "title": self.title}


def register(view: LiveView) -> None:
    from . import neyvia_panes
    with neyvia_panes._terminal_lock:
        neyvia_panes._terminals[view.id] = view


def unregister(identity: str) -> None:
    from . import neyvia_panes
    with neyvia_panes._terminal_lock:
        neyvia_panes._terminals.pop(identity, None)


def retire(view: LiveView, delay: float = 90.0) -> None:
    """The ended view stays readable for a minute and a half, then leaves the pane's list."""
    view.finish(getattr(getattr(view.term, "proc", None), "exitstatus", None))
    timer = threading.Timer(delay, unregister, args=(view.id,))
    timer.daemon = True
    timer.start()


def set_takeover(identity: str, on: bool) -> dict[str, Any]:
    from . import neyvia_panes
    found = neyvia_panes._terminals.get(str(identity))
    if not isinstance(found, LiveView):
        raise ValueError("That is not a Claude Code view")
    found.takeover = bool(on)
    return {"ok": True, "takeover": found.takeover}


# ---------------------------------------------------------------- the idle-session launcher

def _plugin_env() -> dict[str, str]:
    from .claude_code_mods import launch_env
    env = launch_env()
    env.pop("NEYVIA_RUN_ID", None)  # a session of the person's own: the mod reports as adhoc
    return env


def _quote(value: str) -> str:
    if any(ch in value for ch in '"%^&|<>\r\n'):
        raise ValueError("A path contains a character the launcher cannot quote safely")
    return '"' + value + '"'


def launcher_script(state_root: Path, session: str, cwd: str, claude: str) -> Path:
    from .claude_code_mods import PLUGIN_DIR
    env = _plugin_env()
    # chcp: cmd.exe reads the rest of this file as UTF-8, so a folder such as C:\Users\Rémi keeps its name.
    lines = ["@echo off", "chcp 65001 >nul", "title Claude Code (opened from Neyvia)"]
    for key, value in env.items():
        if any(ch in value for ch in UNSAFE):
            raise ValueError(f"{key} holds a character the launcher cannot quote safely")
        lines.append(f'set "{key}={value}"')
    folder = Path(state_root) / ".neyvia" / "cli"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"open-{session}.cmd"
    # call: npm installs claude as a .cmd file, and without it the lines after it would never run.
    lines += [f"cd /d {_quote(cwd)}", f"call {_quote(claude)} --plugin-dir {_quote(str(PLUGIN_DIR))} --resume {session}",
              f"del {_quote(str(running_file(path)))}", "pause"]
    path.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))
    return path


def shell_script(state_root: Path, session: str, cwd: str, claude: str) -> Path:
    """The same launcher for a Mac or Linux terminal."""
    from .claude_code_mods import PLUGIN_DIR
    folder = Path(state_root) / ".neyvia" / "cli"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"open-{session}.command"
    # A terminal starts with the person's own PATH; Neyvia's comes after it, for a tool that only Neyvia installed.
    lines = ["#!/bin/sh", f"trap {shlex.quote('rm -f ' + shlex.quote(str(running_file(path))))} EXIT", "trap exit HUP INT TERM",
             f'export PATH="$PATH":{shlex.quote(os.environ.get("PATH") or os.defpath)}',
             *(f"export {key}={shlex.quote(value)}" for key, value in _plugin_env().items()),
             f"cd {shlex.quote(cwd)} || exit 1", shlex.join([claude, "--plugin-dir", str(PLUGIN_DIR), "--resume", session])]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    path.chmod(0o700)
    return path


def running_file(script: Path) -> Path:
    """There from the click until Claude Code ends in that window (the script removes it)."""
    return script.with_suffix(".running")


def _from_its_folder(script: Path, cwd: str) -> tuple[str, str]:
    """Where cmd starts and what it runs there. It takes the quotes off a path with ( ) in it, as in C:\\Users\\Ana (Pro),
    and then looks for C:\\Users\\Ana: so it starts beside the script and gets its bare name. The script itself goes on
    to the project. cmd cannot start in a network folder; a script there keeps its whole path."""
    return (cwd, str(script)) if str(script).startswith("\\\\") else (str(script.parent), ".\\" + script.name)


def terminal_argv(script: Path, cwd: str) -> list[str]:
    if os.name == "nt":
        folder, name = _from_its_folder(script, cwd)
        return ["wt", "-w", "new", "-d", folder, "cmd", "/k", name]
    return ["/usr/bin/open", "-a", "Terminal", str(script)] if sys.platform == "darwin" else [str(script)]


def _open_window(argv: list[str], script: Path, cwd: str) -> None:
    if os.name == "nt":
        from .person_windows import for_the_person
        try:
            for_the_person(subprocess.Popen(argv, cwd=cwd, close_fds=True))
        except OSError:  # no Windows Terminal on this PC, or only the shortcut of one: a plain console window
            folder, name = _from_its_folder(script, cwd)
            for_the_person(subprocess.Popen(["cmd", "/k", name], cwd=folder, close_fds=True,
                                            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)))
    elif sys.platform == "darwin":
        subprocess.run(argv, check=True, capture_output=True, timeout=30)
    else:
        from .hermes_subscription_route import _open_interactive_terminal
        _open_interactive_terminal(str(script), [], Path(cwd), dict(os.environ))


def open_cli(service, args: dict[str, Any]) -> dict[str, Any]:
    """The tool behind the "Open CLI" button. ``fromClick`` must be true: it is the person's action, never an agent's."""
    if args.get("fromClick") is not True:
        raise ValueError("Open CLI is for the person to start: use the Open CLI button in the session")
    from .connected_sessions.claude_items import parse_identity
    from .claude_code_activity import _active_runs
    target = str(args.get("session") or "").strip()
    try:
        raw = parse_identity(target) if target.startswith("external:") else target
    except ValueError as exc:
        raise ValueError("session is a Claude Code session id") from exc
    mode = args.get("mode") or "auto"
    broker = service.broker()
    running = next((run for run in _active_runs(broker) if (run.get("app") == "claude-code") and raw in str(run.get("sessionId") or "")), None)
    if running and mode in {"auto", "view"}:
        from . import neyvia_panes
        view = neyvia_panes._terminals.get("claude:" + running["runId"])
        if view is None:
            return {"ok": False, "error": "This turn does not run in a terminal (it uses Agent SDK credit, not plan limits), so there is no CLI to show. Its event log is in the session."}
        return {"ok": True, "mode": "view", "terminalId": view.id, "target": view.id, "readonly": True}
    if running:
        raise ValueError("A Neyvia turn is running in this session; open the live view instead")
    claude = tool_discovery.which("claude.exe", "claude.cmd", "claude")
    if not claude:
        raise ValueError("Claude Code is not installed on this PC")
    from .connected_sessions.claude_items import session_identity
    cwd = str(args.get("cwd") or "") or (broker.session_cwd(target if target.startswith("external:") else session_identity(raw)) or "")
    if not cwd or not os.path.isdir(cwd):
        raise ValueError("The folder for this session does not exist any more")
    raw = host._session(raw)  # it becomes part of a script and a file name
    script = (launcher_script if os.name == "nt" else shell_script)(service.bus.root, raw, cwd, claude)
    argv = terminal_argv(script, cwd)
    opened = {"ok": True, "mode": "terminal", "argv": argv, "script": str(script)}
    if args.get("dryRun"):
        return {**opened, "launched": False, "held": False, "note": "Nothing was opened."}
    running = running_file(script)
    running.write_bytes(b"")
    host.hold(raw, "Open in a terminal window", running)  # before the window opens, so no Neyvia turn slips in between
    try:
        _open_window(argv, script, cwd)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        host.release(raw)
        running.unlink(missing_ok=True)
        raise ValueError("The terminal window could not be opened. Nothing changed: you can go on in this chat here.") from exc
    return {**opened, "launched": True, "held": True, "note": "Neyvia starts no turn in this session until it ends in the terminal."}
