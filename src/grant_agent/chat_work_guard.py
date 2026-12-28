"""The shared board of one in-chat plan, and the hook that keeps its workers apart.

Standard library only: Claude Code runs this file as a PreToolUse hook (``python -I chat_work_guard.py
<board> <worker> <folder>``) in every worker folder, and the service imports the same functions, so both
read and write one board file under one lock.

What the hook refuses:
- an edit to a file another worker of the plan owns (declared in its Files: line, or claimed automatically
  by its first edit), and any edit by a read-only worker;
- stopping processes by name (taskkill /IM, Stop-Process -Name or piped from Get-Process, pkill, killall,
  tskill, wmic delete) or by looking them up first (kill $(pgrep node), lsof -ti:3000 | xargs kill). On 1 Nov a
  tested model ran ``taskkill /F /IM python.exe`` twice and stopped every Neyvia on the PC. Stopping one process by
  its id stays allowed.
Every edit that is allowed claims its file for that worker, so the next worker to try it is refused.
Off: NEYVIA_CHAT_WORK_GUARD=0 in the service environment (the hook is then not written into worker folders).
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

SCHEMA = "neyvia.chat-work-board.v1"
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SHELL_TOOLS = {"Bash", "PowerShell"}
KINDS = ("finding", "decision", "question", "note")
MAX_POSTS = 200
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()

# A list of processes: $(pgrep node), `lsof -ti:3000`, $(ps aux | grep node | awk ...). The repeats are bounded, so a long
# command is judged at once.
_LOOKUP = r"(?:[^)`\n]{0,300}?[\s|(/])?(?:pgrep|pidof|ps|lsof|ss|netstat)\s"
_KILLS = r"(?<!docker )(?<!podman )(?<!compose )\bkill\b[^\n;&|`]{0,200}?"  # docker kill stops a container, not a process

# Stopping processes by name or in bulk. One process by id (taskkill /PID n, Stop-Process -Id n) is allowed.
_KILL = [
    (re.compile(r"\btaskkill(?:\.exe)?\b(?=[^\n;&|]*\s[/-]im\b)", re.I), "taskkill by image name"),
    (re.compile(r"\btaskkill(?:\.exe)?\b(?![^\n;&|]*\s[/-]pid\s+\d)", re.I), "taskkill without /PID"),
    (re.compile(r"\|\s*(?:stop-process|spps|kill)\b", re.I), "a process list piped into a kill"),
    # xargs kill, xargs -n 1 sudo kill, xargs sh -c 'kill $0'; not xargs grep kill.
    (re.compile(r"\bxargs\b(?:\s+(?:-[nPLIJsa]\s+\S+|-\S+)){0,8}\s+(?:(?:sudo|env|\S{0,40}sh\s+-\w*c)\s+){0,3}[\"']?(?:\S{0,40}/)?kill\b", re.I),
     "a process list piped into a kill"),
    # kill $(pgrep node), and the same through a variable or a loop. kill $(cat server.pid) names one process and stays allowed.
    (re.compile(_KILLS + r"(?:\$\(|`)\s*" + _LOOKUP, re.I), "kill with a looked-up process list"),
    (re.compile(r"\b(\w{1,60})(?:=\(?[\"']?(?:\$\(|`)|\s+in\s+[\"']?(?:\$\(|`)|\s*<\s*<\()\s*" + _LOOKUP + r"[\s\S]{0,2000}?" + _KILLS + r"\$\{?\1\b", re.I),
     "kill with a looked-up process list"),
    (re.compile(r"\b(?:pgrep|pidof|ps|lsof|ss|netstat)\s[^\n;&]{0,300}?\|[^\n;&|]{0,80}?\bread\s+(?:-\w+\s+){0,3}(\w{1,60})\b[\s\S]{0,500}?" + _KILLS + r"\$\{?\1\b", re.I),
     "kill with a looked-up process list"),
    (re.compile(r"\bkill\s+(?:-s\s+\S+\s+|-\S+\s+)(?:--\s+)?-1(?!\d)"), "kill -1, which means every process"),
    (re.compile(r"\bfuser\b[^\n;&|]*\s-\w*k|(?:^|[;&|(]\s*|\n[^\S\n]*|\b(?:npx|bunx|pnpx|dlx|exec)\s+(?:-\S+\s+){0,4})kill-port\b", re.I), "whatever uses a port"),
    (re.compile(r"\bosascript\b[^\n]*(?:\bto\s+quit\b|\bquit\s+app|[\"']\s*quit\s*[\"'])", re.I), "quitting an app by name"),
    (re.compile(r"\b(?:stop-process|spps)\b(?![^\n;|]*\s-id\s+\d)", re.I), "Stop-Process without -Id"),
    (re.compile(r"\bkill\s[^\n;&|]{0,200}?-(?:name|processname)\b", re.I), "kill -Name"),
    (re.compile(r"\b(?:pkill|killall|tskill)\b", re.I), "pkill / killall / tskill"),
    (re.compile(r"\bwmic\b[^\n]*\b(?:delete|terminate)\b", re.I), "wmic process delete"),
    (re.compile(r"\bget-process\b[^\n]*(?:\.kill\(\)|[{;|]\s*kill\b)", re.I), "Get-Process and a kill"),
    (re.compile(r"\b(?:invoke-cimmethod|invoke-wmimethod)\b[^\n]*\bterminate\b", re.I), "WMI Terminate"),
]


def kill_reason(command: str) -> str | None:
    """Why a shell command is refused, or None when it does not stop processes by name."""
    text = str(command or "")
    for pattern, reason in _KILL:
        if pattern.search(text):
            return reason
    return None


@contextmanager
def locked(path: Path):
    """Lock a persistent byte beside the board; the OS releases it when its owner exits.

    Never unlink the lock file: a waiter must lock the same file object as the writer.
    This follows transition_memory's stdlib OS-lock pattern, also usable by the -I hook.
    """
    guard = Path(str(path) + ".lock")
    guard.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 5
    with _LOCKS_GUARD:
        mutex = _LOCKS.setdefault(os.path.normcase(str(guard.resolve())), threading.Lock())
    if not mutex.acquire(timeout=max(0, deadline - time.monotonic())):
        raise TimeoutError("The plan board is busy; try again")
    try:
        with guard.open("a+b") as handle:
            while True:
                try:
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except (BlockingIOError, PermissionError):
                    if time.monotonic() >= deadline:
                        raise TimeoutError("The plan board is busy; try again")
                    time.sleep(0.02)
            try:
                yield
            finally:
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        mutex.release()


def read(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    data.setdefault("schema", SCHEMA)
    for key in ("claims", "refusals", "posts"):
        data.setdefault(key, [])
    data.setdefault("workers", {})
    return data


def write(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex[:6] + ".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        output.write(json.dumps(data, indent=1, ensure_ascii=False))
        output.flush()
        os.fsync(output.fileno())
    os.replace(temporary, path)
    if os.name != "nt":
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def require_settled(board: dict) -> None:
    """Do not grant ownership while a cross-store transition needs reconciliation."""
    if board.get("transition") is not None:
        raise PermissionError("Plan ownership transition is unresolved; inspect and reconcile it before changing ownership")


def norm(value: str) -> str:
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text.rstrip("/")


def _covers(owned: str, path: str) -> bool:
    a, b = norm(owned).casefold(), norm(path).casefold()
    return a in {"", "."} or a == b or b.startswith(a + "/")


def owner(board: dict, path: str, *, exclude: str | None = None) -> tuple[str | None, str]:
    """Find an owner other than exclude, including retained automatic claims."""
    for identity, worker in board.get("workers", {}).items():
        if identity == exclude or worker.get("readOnly"):
            continue
        if any(_covers(owned, path) for owned in worker.get("files") or []):
            return identity, "declared"
    for claim in board.get("claims", []):
        if claim["worker"] != exclude and norm(claim["path"]).casefold() == norm(path).casefold():
            return claim["worker"], "automatic"
    return None, ""


def claim(path: Path, worker: str, files: list[str]) -> dict:
    """Claim files for one worker; refuse the ones another worker owns, or all of them for a read-only worker."""
    with locked(Path(path)):
        board = read(path)
        require_settled(board)
        me = board["workers"].get(str(worker))
        if not me or me.get("state") == "cancelled":
            raise PermissionError("Only a current worker of this plan can claim files")
        claimed, refused = [], []
        for raw in files:
            target = norm(raw)
            # Do not let alternate Windows or relative spellings bypass owner().
            # Reject traversal rather than resolving it against an untrusted cwd.
            if (not target or target.startswith("/") or ":" in target or
                    any(not part or part in {".", ".."} or part.endswith((".", " "))
                        for part in target.split("/"))):
                refused.append({"path": raw, "owner": None, "reason": "outside this worker's folder"})
                continue
            if me.get("readOnly"):
                refused.append({"path": target, "owner": None, "reason": "this worker is read-only"})
                continue
            # A later declaration must not hide an earlier automatic claim (or
            # vice versa). In an inconsistent board, refuse both writers.
            holder, how = owner(board, target, exclude=str(worker))
            if holder:
                title = (board["workers"].get(holder) or {}).get("title") or ("worker " + holder)
                refused.append({"path": target, "owner": holder, "how": how,
                                "reason": f"worker {holder} ({title}) owns it"})
                continue
            if not owner(board, target)[0]:
                board["claims"].append({"path": target, "worker": str(worker), "at": time.time(), "how": "automatic"})
            claimed.append(target)
        for row in refused:
            board["refusals"].append({**row, "worker": str(worker), "at": time.time()})
        board["refusals"] = board["refusals"][-50:]
        write(path, board)
    return {"ok": not refused, "claimed": claimed, "refused": refused}


def post(path: Path, worker: str, kind: str, text: str, files: list[str] | None = None) -> dict:
    kind = kind if kind in KINDS else "note"
    words = " ".join(str(text or "").split())
    if not 1 <= len(words) <= 1200:
        raise ValueError("A board post is one to 1200 characters")
    with locked(Path(path)):
        board = read(path)
        if str(worker) != "you" and str(worker) not in board["workers"]:
            raise ValueError("Unknown worker for this plan: " + str(worker))
        row = {"id": "p" + str(len(board["posts"]) + 1), "worker": str(worker), "kind": kind, "text": words,
               "files": [norm(f) for f in (files or [])][:20], "at": time.time(), "readBy": []}
        board["posts"] = (board["posts"] + [row])[-MAX_POSTS:]
        write(path, board)
    return row


def read_posts(path: Path, worker: str, since: str | None = None) -> dict:
    """Posts by others (and the owner), marked as read by this worker; the worker's own posts come back as "yours".

    Without "yours", a native worker read an empty board right after posting and reported its post as lost (2 Nov)."""
    with locked(Path(path)):
        board = read(path)
        if str(worker) != "you" and str(worker) not in board["workers"]:
            raise ValueError("Unknown worker for this plan: " + str(worker))
        rows = board["posts"]
        if since and any(p["id"] == since for p in rows):
            rows = rows[[p["id"] for p in rows].index(since) + 1:]
        others = [p for p in rows if p["worker"] != str(worker)]
        for row in others:
            if str(worker) not in row["readBy"]:
                row["readBy"].append(str(worker))
        write(path, board)
    yours = [{k: p[k] for k in ("id", "kind", "text")} for p in board["posts"] if p["worker"] == str(worker)]
    return {"posts": others, "yours": yours, "claims": board["claims"], "owners": {k: v.get("files") or [] for k, v in board["workers"].items()}}


def _on_other_server(folder: str, file_path: str, *, windows: bool = os.name == "nt") -> bool:
    """A path on a server that is not the one this folder lies on, by its text: on Windows a look at it signs in there."""
    text = str(file_path).strip().replace("/", "\\")
    text = "\\\\?\\" + text[4:] if text.startswith("\\??\\") else text
    text = re.sub(r"^\\\\\?\\UNC\\", r"\\\\", text, flags=re.I)
    if not windows or not text.startswith("\\\\") or re.match(r"\\\\[?.]\\[A-Za-z]:", text) and ".." not in text:
        return False
    return PureWindowsPath(text).drive.lower() not in {PureWindowsPath(str(place)).drive.lower() for place in (folder, Path(folder).resolve())}


def _relative(folder: str, file_path: str) -> str:
    try:
        if _on_other_server(folder, file_path):
            raise ValueError
        return Path(file_path).resolve().relative_to(Path(folder).resolve()).as_posix()
    except ValueError:
        return "../" + Path(file_path).name


def hook(argv: list[str], stdin) -> int:
    """PreToolUse: exit 2 with the reason on stderr refuses the tool call; Claude Code shows it to the model."""
    board, worker, folder = Path(argv[1]), argv[2], argv[3]
    try:
        # Bytes: Claude Code sends UTF-8. Read in a Windows code page, a letter it does not have made the event unreadable,
        # and an unreadable event lets the call through.
        raw = stdin.read()
        event = json.loads(raw if isinstance(raw, str) else raw.decode("utf-8", "replace"))
    except ValueError:
        return 0
    name = str(event.get("tool_name") or "")
    data = event.get("tool_input") or {}
    if name in SHELL_TOOLS:
        reason = kill_reason(data.get("command"))
        if reason:
            by_id = "taskkill /PID <n> or Stop-Process -Id <n>" if os.name == "nt" else "kill <n>"
            sys.stderr.write(f"Refused: {reason}. Stopping processes by name can stop other people's work on this PC. "
                             f"Stop only a process you started, by its id ({by_id}).")
            return 2
        return 0
    if name in EDIT_TOOLS:
        target = data.get("file_path") or data.get("notebook_path") or ""
        result = claim(board, worker, [_relative(folder, target)])
        if not result["ok"]:
            row = result["refused"][0]
            sys.stderr.write(f"Refused: {row['path']}: {row['reason']}. Do not edit it. Post what you need on the plan "
                             "board (agents.work_board, action post) so its owner or the parent can decide.")
            return 2
    return 0


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")  # a refusal names a file
    sys.exit(hook(sys.argv, sys.stdin.buffer))
