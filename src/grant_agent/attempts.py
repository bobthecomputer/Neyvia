"""Several attempts at once for hard tasks (plan 40 idea 33).

A Claude Code chat turn with ``attempts`` 2-4 (per turn) or NEYVIA_ATTEMPTS=N (default 0, off) first runs N lean
``claude -p`` attempts of the same request at the same time, each in its own copy of the chat's folder. The project's
own check command judges every copy; the best one (passed, then fewest failures, then the smallest change, then the
quickest) is copied back into the folder, and the others are deleted. The chat's own model then gets one ordinary turn
in the same thread: what ran, which attempt was kept and why, and the request, so it checks the result and finishes.

Only a real judge may pick: with no check command (``.neyvia/checks.json`` or ``.neyvia/parallel.json``
``checkCommand``, else pytest tests or an npm ``test`` script), the turn runs once, as usual, and says so. The models
lane measured a weak judge (a self-test the attempts wrote) at 13/15 against 23/23 for one attempt (1-2 Nov), so this is
off by default and is measured again on the hard set before anything changes that.

Each attempt is capped at MEMORY_CAP bytes for its process tree and at the time limit, and is stopped by PID."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import tool_discovery
from .project_privacy import read_plain
from .subprocess_utils import hidden_windows_subprocess_kwargs

SCHEMA = "neyvia.attempts.v1"
MEMORY_CAP = 4 * 1024 ** 3
SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", ".neyvia-worktrees", ".agent_control", ".pytest_cache",
        ".mypy_cache", "dist", "build"}
EDIT_MODES = ("bypassPermissions", "acceptEdits")


def wanted(options: Any) -> int:
    """How many attempts this turn asks for: the turn's own option, else NEYVIA_ATTEMPTS, else 1."""
    asked = getattr(options, "attempts", None)
    if isinstance(asked, int) and asked >= 1:
        return min(asked, 4)
    try:
        return max(1, min(int(os.environ.get("NEYVIA_ATTEMPTS", "0") or 0), 4))
    except ValueError:
        return 1


def saved_check(folder: str | Path) -> str | None:
    """The checkCommand the project's own files name."""
    folder = Path(folder)
    for name in ("checks.json", "parallel.json"):
        saved = folder / ".neyvia" / name
        if saved.is_file():
            try:
                command = json.loads(read_plain(saved, follow=True)).get("checkCommand")
            except (OSError, ValueError, AttributeError):
                command = None
            if isinstance(command, str) and command.strip():
                return command.strip()
    return None


def check_command(folder: str | Path) -> str | None:
    """The project's own check: a saved checkCommand, else its pytest tests, else its npm test script."""
    folder = Path(folder)
    if command := saved_check(folder):
        return command
    if any(folder.glob("test_*.py")) or any(folder.glob("tests/test_*.py")) or any(folder.glob("*_test.py")):
        return "python -m pytest -q -x --no-header -p no:cacheprovider"
    package = folder / "package.json"
    if package.is_file():
        try:
            script = (json.loads(read_plain(package, follow=True)).get("scripts") or {}).get("test", "")
        except (OSError, ValueError, AttributeError):
            script = ""
        if script and "no test specified" not in script:
            return "npm test --silent"
    return None


def _files(folder: Path) -> dict[str, str]:
    found = {}
    for base, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for name in names:
            if name == ".git":  # in a linked git worktree this is a file; an attempt never gets or changes it
                continue
            path = Path(base) / name
            try:
                found[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
    return found


def _left_out(folder: str, names: list[str]) -> set[str]:
    """What an attempt's copy leaves out: the folders _files skips too, .git, and whatever cannot be copied: a link to
    something that is gone, or to a folder it is itself in, also when it got there through other links."""
    left, here = set(), os.path.realpath(folder)
    for name in names:
        path = os.path.join(folder, name)
        if not os.path.isdir(path):
            if name == ".git" or not os.path.isfile(path):
                left.add(name)
            continue
        real = os.path.realpath(path)
        if name in SKIP:
            left.add(name)
        elif real != os.path.join(here, name) and any(  # a link: is it to one of the folders this copy came through?
                (os.path.realpath(above) + os.sep).startswith(real.rstrip(os.sep) + os.sep) for above in (folder, *Path(folder).parents)):
            left.add(name)
    return left


def _digest(path: Path) -> str | None:
    """What a file in the person's folder holds now; None when there is none, "" when it cannot be compared."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError:  # a folder of that name, or a file that may not be read
        return ""


def _put(source: Path, target: Path) -> None:
    """Copy a file in one step: when the disk is full or the file is open elsewhere, what was there stays whole."""
    target = Path(os.path.realpath(target))  # through a link, as an ordinary write goes
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f".{uuid.uuid4().hex[:8]}.neyvia-part")
    try:
        shutil.copy2(source, part)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


def _tree_rss(process) -> int:
    import psutil
    try:
        root = psutil.Process(process.pid)
        return sum(p.memory_info().rss for p in [root, *root.children(recursive=True)])
    except psutil.Error:
        return 0


class Attempts:
    def __init__(self, count: int, model: str, cwd: Path, asked: str, check: str, permission_mode: str, timeout: float):
        self.count, self.model, self.cwd, self.asked, self.check = count, model, cwd, asked, check
        self.permission_mode, self.timeout = permission_mode, timeout
        self.root: str | Path | None = None  # Neyvia's own folder, where the person's answers are
        self.rows: list[dict[str, Any]] = []
        self.kept: int | None = None
        self.began = time.time()
        self.applied: dict[str, list[str]] = {}
        self.work = Path(tempfile.mkdtemp(prefix="neyvia-attempts-"))

    @classmethod
    def for_turn(cls, run_data: dict[str, Any], options: Any, asked: str, cwd: str | None,
                 root: str | Path | None = None) -> tuple["Attempts | None", str]:
        """(attempts, why). None with the reason when this turn runs once."""
        count = wanted(options)
        if count < 2:
            return None, ""
        if run_data.get("app") != "claude-code":
            return None, "Several attempts run for Claude Code chats only; this turn ran once."
        if not cwd or not Path(cwd).is_dir():
            return None, "Several attempts need the chat's folder; this turn ran once."
        mode = getattr(options, "permission_mode", None) or ""
        if mode not in EDIT_MODES:
            return None, "Several attempts need a chat that may edit files; this turn ran once."
        check = check_command(cwd)
        if not check:
            return None, ("Several attempts need the project's own checks to pick the best one (none found: add "
                          "checkCommand to .neyvia/checks.json); this turn ran once.")
        if mode != "bypassPermissions" and check == saved_check(cwd):
            # This chat may edit but still asks before commands, so a command from the project's files asks as well.
            from .neyvia_workspace_tools import workspace_for
            from .project_commands import refusal
            why = refusal(workspace_for(Path(root or cwd)), cwd, check)
            if why:
                return None, "Several attempts need the project's own check. " + why + " This turn ran once."
        model = getattr(options, "model", None) or run_data.get("model") or "claude-haiku-5-5"
        found = cls(count, model, Path(cwd), asked, check, mode, float(os.environ.get("NEYVIA_ATTEMPT_SECONDS", "900")))
        found.root = root
        return found, ""

    # -- running -------------------------------------------------------------------------------------

    def _command(self, folder: Path) -> list[str]:
        from .project_programs import claude as without_programs, claude_limits
        own_text = without_programs(self.root, self.cwd, limit=6000)
        command = [*tool_discovery.command("claude"), "-p", self.asked, "--model", self.model,
                   "--permission-mode", self.permission_mode, "--setting-sources=" + ("project" if own_text is None else ""), "--strict-mcp-config",
                   "--mcp-config", '{"mcpServers":{}}', "--output-format", "stream-json", "--verbose",
                   *(claude_limits(folder) if own_text is not None else [])]
        try:
            from .learned_rules import instructions
            rules = instructions(scope=str(self.cwd))
        except Exception:  # noqa: BLE001 - an attempt runs without the standing rules rather than not at all
            rules = ""
        rules = "\n\n".join(part for part in (rules, own_text) if part)
        return command + (["--append-system-prompt", rules] if rules else [])

    def _one(self, index: int, stopped) -> None:
        from .model_router import side_env
        row = self.rows[index]
        folder = Path(row["folder"])
        began = time.time()
        with tempfile.TemporaryFile() as out:
            command = self._command(folder)
            process = subprocess.Popen(command, cwd=folder, env=tool_discovery.agent_env(command[0], side_env(os.environ)), stdout=out,
                                       stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            row["pid"] = process.pid
            while process.poll() is None:
                why = ("stopped" if callable(stopped) and stopped() else "time limit" if time.time() - began > self.timeout
                       else "memory cap" if _tree_rss(process) > MEMORY_CAP else "")
                if why:
                    from .connected_sessions.claude_stream import kill_process_tree
                    kill_process_tree(process)  # by PID, with what it started
                    row["cut"] = why
                    break
                time.sleep(1)
            process.wait()
            out.seek(0)
            lines = out.read().decode("utf-8", "replace").splitlines()
        row["seconds"] = round(time.time() - began, 1)
        row["exit"] = process.returncode
        for line in reversed(lines):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "result":
                row["costUsd"] = event.get("total_cost_usd")
                row["report"] = str(event.get("result") or "")[:1500]
                usage = event.get("usage") or {}
                row["tokens"] = {k: usage.get(k) for k in ("input_tokens", "output_tokens", "cache_read_input_tokens",
                                                           "cache_creation_input_tokens")}
                break
        row["toolCalls"] = sum(line.count('"type":"tool_use"') for line in lines)

    def judge(self, index: int) -> None:
        row = self.rows[index]
        began, after = time.time(), _files(Path(row["folder"]))  # before the check: what that writes is no work of the attempt
        try:
            done = subprocess.run(self.check, shell=True, cwd=row["folder"], env=tool_discovery.command_env(), capture_output=True, text=True,
                                  encoding="utf-8", errors="console", timeout=300,
                                  **hidden_windows_subprocess_kwargs())
            output = (done.stdout + done.stderr)[-4000:]
            row["check"] = {"passed": done.returncode == 0, "exit": done.returncode, "output": output[-1200:]}
        except subprocess.TimeoutExpired:
            output = ""
            row["check"] = {"passed": False, "exit": None, "output": "the check took longer than 300 s"}
        failed = re.search(r"(?<!\d)(\d+) failed", output)
        row["check"]["failures"] = int(failed.group(1)) if failed else (0 if row["check"]["passed"] else 1)
        row["check"]["seconds"] = round(time.time() - began, 1)
        before = self.snapshot
        row["changed"] = sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))

    def run(self, stopped=None, progress=None) -> str:
        """Run every attempt at once, judge them, copy the best back. Returns the message for the chat's own turn."""
        try:
            return self._run(stopped, progress)
        finally:  # every copy, the kept one included (its files are in the folder by now), also when this stopped early
            shutil.rmtree(self.work, ignore_errors=True)

    def _run(self, stopped, progress) -> str:
        for index in range(self.count):
            folder = self.work / str(index + 1) / self.cwd.name
            shutil.copytree(self.cwd, folder, ignore=_left_out)
            if not index:
                self.snapshot = _files(folder)  # what the attempts start from: only a file they had can count as changed
            self.rows.append({"attempt": index + 1, "folder": str(folder), "model": self.model})
        if progress:
            progress(f"Running {self.count} attempts at once, each in its own copy; `{self.check}` picks the best")
        threads = [threading.Thread(target=self._one, args=(i, stopped), daemon=True) for i in range(self.count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for index in range(self.count):
            self.judge(index)
        ranked = sorted(range(self.count), key=lambda i: (not self.rows[i]["check"]["passed"], self.rows[i]["check"]["failures"],
                                                         not self.rows[i]["changed"], len(self.rows[i]["changed"]),
                                                         self.rows[i].get("seconds", 1e9)))
        best = ranked[0]
        if self.rows[best]["changed"] and not (callable(stopped) and stopped()):
            self.kept = best
            self._apply(Path(self.rows[best]["folder"]))
        if progress:
            progress(self.summary())
        return self.hand_back()

    def _apply(self, winner: Path) -> None:
        """Put the winner's changes in the person's folder. A file that is no longer what the attempts started from was
        edited meanwhile, by the person or another chat: it stays as it is and is named, so the chat's turn merges it."""
        after = _files(winner)
        written, removed, skipped = [], [], []
        self.applied = {"written": written, "removed": removed, "skipped": skipped}
        for path in sorted(self.rows[self.kept]["changed"], key=lambda name: name in after):  # removals make room first
            target = self.cwd / path
            now = _digest(target)
            if now == after.get(path):
                continue
            if now != self.snapshot.get(path):
                skipped.append(path)
                continue
            try:
                if path in after:
                    _put(winner / path, target)
                    written.append(path)
                else:
                    target.unlink()
                    removed.append(path)
            except OSError:  # open in another program, or its folder is now a file
                skipped.append(path)

    # -- telling ---------------------------------------------------------------------------------------

    def summary(self) -> str:
        passed = sum(1 for row in self.rows if row.get("check", {}).get("passed"))
        if self.kept is None:
            return f"{self.count} attempts ran; none changed anything worth keeping ({passed} passed `{self.check}`)"
        return (f"{self.count} attempts ran at once; {passed} passed `{self.check}`; kept attempt {self.kept + 1} "
                f"({len(self.rows[self.kept]['changed'])} files)")

    def hand_back(self) -> str:
        lines = [f"Neyvia ran {self.count} attempts at this request at once, each in its own copy of this folder, and "
                 f"judged each with the project's check `{self.check}`:"]
        for row in self.rows:
            check = row.get("check", {})
            lines.append(f"- attempt {row['attempt']}: check {'passed' if check.get('passed') else 'failed'}"
                         f"{', ' + str(check.get('failures')) + ' failures' if not check.get('passed') else ''}, "
                         f"{len(row.get('changed') or [])} files changed{', cut: ' + row['cut'] if row.get('cut') else ''}")
        if self.kept is None:
            lines.append("None was kept; the folder is as it was. Do the request yourself.")
        else:
            lines.append(f"Attempt {self.kept + 1} was kept: its changes are now in this folder "
                         f"({', '.join(self.applied.get('written', [])[:20]) or 'no files written'}"
                         f"{'; removed ' + ', '.join(self.applied['removed']) if self.applied.get('removed') else ''}). "
                         "Read them, run the check once, fix only what is still wrong, and say what you finished.")
            if self.applied.get("skipped"):
                lines.append("Not taken over, because they were edited in this folder while the attempts ran or could not "
                             f"be written: {', '.join(self.applied['skipped'])}. Those edits are not yours: keep them, make "
                             "what the request still needs in these files by hand, and tell the person which files they are.")
        lines.append("\nThe request was:\n" + self.asked)
        return "\n".join(lines)

    def receipt(self) -> dict[str, Any]:
        costs = [row["costUsd"] for row in self.rows if isinstance(row.get("costUsd"), (int, float))]
        return {"schema": SCHEMA, "count": self.count, "model": self.model, "check": self.check,
                "kept": None if self.kept is None else self.kept + 1, "applied": self.applied,
                "attempts": [{k: v for k, v in row.items() if k != "folder"} for row in self.rows],
                "seconds": round(time.time() - self.began, 1), "costUsd": round(sum(costs), 6) if costs else None}
