"""Git and GitHub state for a connected session's folder.

Every child process is hidden on Windows, time-limited, and never prompts. Reads never take
a git lock. Mutating actions (commit, push, create a pull request) run only with an explicit
``confirm: true`` and return the real command output. Neyvia never reads or stores GitHub
tokens: ``gh`` keeps its own sign-in and is only asked for read-only status.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from ..project_privacy import close_project
from ..subprocess_utils import GIT_NOT_INSTALLED, capture_bounded_process, git_missing, hidden_windows_subprocess_kwargs
from .. import git_look, proofs_a_sessions as _proofs, tool_discovery

_STATE_TTL = 5.0
_PR_TTL = 15.0
_GH_AUTH_TTL = 60.0
_GIT_TIMEOUT = 15
_GH_TIMEOUT = 20
_ACTION_TIMEOUT = 180
MAX_CHANGES = 300
MAX_NEW_FILES = 200  # named in one commit
MAX_PATCH_BYTES = 256 * 1024
MAX_OUTPUT_CHARS = 20_000
_UNTRACKED_COUNT_FILES = 50
_UNTRACKED_COUNT_BYTES = 512 * 1024

_CACHE_LOCK = threading.RLock()
_STATE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_PR_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any] | None, str | None]] = {}
_GH_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_LISTS: OrderedDict[str, dict[str, str]] = OrderedDict()  # the last lists of changes that were read: their id -> what each file was
_SHOWN: OrderedDict[str, str] = OrderedDict()  # chat -> the id of the list that its panel got last
_NEW_FILES_LOOKED_AT = 5_000
_LISTED_FILES = 200_000  # in all lists together
_TOLD: OrderedDict[str, str] = OrderedDict()  # repository -> the partly staged files that the person was told about


class WorkspaceError(Exception):
    """A refused or failed workspace request, with a stable machine code."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _which(name: str) -> str | None:
    return None if name == "git" and git_missing() else tool_discovery.which(name)


def _env(*, read_only: bool) -> dict[str, str]:
    env = dict(os.environ)
    env.update({
        "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_PAGER": "cat", "GH_PAGER": "cat",
        "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GH_SPINNER_DISABLED": "1", "NO_COLOR": "1",
    })
    if read_only:
        env["GIT_OPTIONAL_LOCKS"] = "0"
    if os.name == "nt":
        # Command-scoped Git configuration supports nested workspaces without
        # changing the user's global or repository configuration.
        count = int(env.get("GIT_CONFIG_COUNT", "0"))
        env[f"GIT_CONFIG_KEY_{count}"] = "core.longpaths"
        env[f"GIT_CONFIG_VALUE_{count}"] = "true"
        env["GIT_CONFIG_COUNT"] = str(count + 1)
    return env


def _run(args: list[str], cwd: str | Path, timeout: float, *, read_only: bool = True,
         env: dict[str, str] | None = None) -> dict[str, Any]:
    """Run one hidden child; ``code`` is None when it could not finish."""
    try:
        env = env or _env(read_only=read_only)
        _proofs.check_cli_invocation(args, env)
        result = capture_bounded_process(args, cwd=cwd, env=env, input_text=None, timeout=timeout)
    except OSError as exc:
        return {"code": None, "out": "", "err": str(exc), "timedOut": False}
    return {"code": None if result["timedOut"] else result["returncode"], "out": result["stdout"] or "",
            "err": result["stderr"] or "", "timedOut": bool(result["timedOut"])}


def _run_capped(git: str, cwd: str | Path, args: list[str], timeout: float, max_bytes: int) -> tuple[int | None, bytes, bool]:
    """Look with Git and keep at most ``max_bytes`` of its answer; (code, output, truncated)."""
    try:
        args, env = git_look.command(cwd, *args, env=_env(read_only=True), git=git, timeout=timeout)
        process = subprocess.Popen(
            args, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **hidden_windows_subprocess_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, b"", False
    timer = threading.Timer(timeout, process.kill)
    timer.start()
    try:
        data = process.stdout.read(max_bytes + 1) if process.stdout else b""
        truncated = len(data) > max_bytes
        if truncated:
            process.kill()
        process.wait(timeout=10)
        return (None if truncated else process.returncode), data[:max_bytes], truncated
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        return None, b"", False
    finally:
        timer.cancel()
        if process.stdout:
            process.stdout.close()


def _git(cwd: str | Path, *args: str, timeout: float = _GIT_TIMEOUT, read_only: bool = True) -> dict[str, Any]:
    git = _which("git")
    if not git:
        return {"code": None, "out": "", "err": git_missing() or GIT_NOT_INSTALLED, "timedOut": False, "missing": True}
    if not read_only:  # the person's own commit or push: with the project's hooks and filters, as Git does it
        return _run([git, *args], cwd, timeout, read_only=False)
    try:
        line, env = git_look.command(cwd, *args, env=_env(read_only=True), git=git, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"code": None, "out": "", "err": "", "timedOut": True}
    except OSError as exc:
        return {"code": 128 if isinstance(exc, git_look.Refused) else None, "out": "", "err": str(exc), "timedOut": False}
    return _run(line, cwd, timeout, env=env)


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + "\n... [output truncated]"


def _strip_credentials(url: str) -> str:
    """Drop ``user:token@`` from a remote URL before it is shown or stored anywhere."""
    return re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)[^/\s]+@", r"\1", url.strip())


_GITHUB_REMOTE = re.compile(
    r"^(?:https?://(?:www\.)?github\.com/|(?:ssh://)?(?:[\w.-]+@)?github\.com[:/])([\w.-]+)/([\w.-]+?)(?:\.git)?/?$"
)


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_remote(args[0], result))
def _github_from_remote(url: str) -> dict[str, str] | None:
    match = _GITHUB_REMOTE.match(_strip_credentials(url))
    if not match:
        return None
    owner, name = match.group(1), match.group(2)
    return {"owner": owner, "name": name, "url": f"https://github.com/{owner}/{name}"}


def _repo_root(cwd: str) -> tuple[str | None, str | None]:
    """(git top-level folder, error). Error is None for a plain non-repository folder."""
    result = _git(cwd, "rev-parse", "--show-toplevel")
    if result["code"] == 0 and result["out"].strip():
        return os.path.normpath(result["out"].strip()), None
    if result.get("missing"):
        return None, result["err"]
    err = result["err"].strip()
    if "not a git repository" in err.lower():
        return None, None
    return None, _clip(err, 400) or "Git could not read this folder."


def _parse_status(raw: str) -> dict[str, Any]:
    """``inner``: projects inside this one (submodules) that only have changes of their own. A commit here takes none of
    those, so they are no entries: they are committed in that project itself."""
    branch: dict[str, Any] = {"oid": None, "head": None, "upstream": None, "ahead": None, "behind": None}
    entries: list[dict[str, Any]] = []
    inner: list[str] = []
    tokens = raw.split("\0")
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token:
            continue
        if token.startswith("# "):
            key, _, value = token[2:].partition(" ")
            if key == "branch.oid":
                branch["oid"] = value
            elif key == "branch.head":
                branch["head"] = value
            elif key == "branch.upstream":
                branch["upstream"] = value
            elif key == "branch.ab":
                match = re.match(r"\+(\d+) -(\d+)", value)
                if match:
                    branch["ahead"], branch["behind"] = int(match.group(1)), int(match.group(2))
            continue
        kind = token[0]
        if kind == "1":
            parts = token.split(" ", 8)
            if len(parts) == 9 and parts[1] == ".M" and parts[2].startswith("S."):
                inner.append(parts[8].replace("\\", "/"))
            elif len(parts) == 9:
                entries.append({"path": parts[8], "xy": parts[1], "was": parts[2:4] + parts[6:7], "index": parts[7]})
        elif kind == "2":
            parts = token.split(" ", 9)
            old = tokens[index] if index < len(tokens) else ""
            index += 1
            if len(parts) == 10:
                entries.append({"path": parts[9], "xy": parts[1], "oldPath": old, "was": parts[2:4] + [parts[6], old], "index": parts[7]})
        elif kind == "u":
            parts = token.split(" ", 10)
            if len(parts) == 11:
                entries.append({"path": parts[10], "xy": "UU", "was": parts[1:3] + parts[7:10]})
        elif kind == "?":
            entries.append({"path": token[2:], "xy": "??"})
    return {"branch": branch, "entries": entries, "inner": inner}


def _keep(store: OrderedDict, key: str, value: Any, limit: int = 200) -> None:
    with _CACHE_LOCK:
        store[key] = value
        store.move_to_end(key)
        while len(store) > limit:
            store.popitem(last=False)


def _in_new_folders(root: str, folders: list[str]) -> dict[str, str]:
    """For each new folder in the list, one mark for the new files in it: the list has one row for all of them."""
    listed = _git(root, "ls-files", "--others", "--exclude-standard", "-z") if folders else {"code": None}
    if listed["code"] != 0:
        return {}
    found = {folder: hashlib.sha256() for folder in folders}
    for at, path in enumerate(sorted(filter(None, listed["out"].split("\0")))):
        place = next((path[:cut + 1] for cut, one in enumerate(path) if one == "/" and path[:cut + 1] in found), None)
        if place is None:
            continue
        seen = path
        if at < _NEW_FILES_LOOKED_AT:  # of more, only the names count
            try:
                info = os.lstat(Path(root) / path)
                seen += f"\0{info.st_mtime_ns} {info.st_size} {info.st_mode & 0o100}"
            except OSError:
                pass
        found[place].update((seen + "\0\0").encode("utf-8", "surrogateescape"))
    return {folder: mark.hexdigest()[:32] for folder, mark in found.items()}


def _list_of(root: str, parsed: dict[str, Any]) -> dict[str, str]:
    """What a commit made now would take: the branch, and for each changed file what it was and which file is there now.
    A new file starts with "?", because only a chosen one is committed. Staging a file changes nothing here."""
    marks = {"": str(parsed["branch"].get("head"))}
    inside = _in_new_folders(root, [entry["path"] for entry in parsed["entries"] if entry["xy"] == "??" and entry["path"].endswith("/")])
    for entry in parsed["entries"]:
        try:
            info = os.lstat(Path(root) / entry["path"])
            now = f"{info.st_mtime_ns} {info.st_size} {info.st_mode & 0o100}"
        except OSError:
            now = "gone"
        if entry["path"] in inside:
            now = inside[entry["path"]]
        marks[entry["path"].replace("\\", "/")] = " ".join(["?" if entry["xy"] == "??" else "=", *entry.get("was", ()), now])
    return marks


def _list_id(marks: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(sorted(marks.items())).encode("utf-8", "surrogateescape")).hexdigest()[:32]


def list_shown(chat: str, state: dict[str, Any]) -> None:
    """This chat's panel got this list of changes. A commit from there is held to it (``last_shown``)."""
    if state.get("listId"):
        _keep(_SHOWN, chat, state["listId"])


def last_shown(chat: str) -> str | None:
    with _CACHE_LOCK:
        return _SHOWN.get(chat)


def _as_shown(root: str, seen: str, chosen: list[str] | None) -> None:
    """Refuse a commit that would hold something else than the list with the id ``seen``, and once one with files that are
    staged only in part: a commit here takes whole files."""
    status = _git(root, "status", "--porcelain=v2", "--branch", "-z")
    if status["code"] != 0:
        raise WorkspaceError("changes_unreadable", "Git could not list the changes. Nothing was committed.", 502)
    parsed = _parse_status(status["out"])
    now = _list_of(root, parsed)
    with _CACHE_LOCK:
        was = _LISTS.get(seen)
    again = "Nothing was committed. Look at the new list, then commit again."
    if was is None:
        if _list_id(now) != seen:
            raise WorkspaceError("changed_since_shown", "The project changed after this list was shown. " + again, 409)
    elif was[""] != now[""]:
        raise WorkspaceError("changed_since_shown", "The project is on another branch than when this list was shown. " + again, 409)
    else:
        counts = {path for marks in (was, now) for path, mark in marks.items() if path and mark[:1] == "="}
        counts |= {str(path).replace("\\", "/") for path in chosen or () if isinstance(chosen, list)}
        if names := sorted(path for path in counts if was.get(path) != now.get(path)):
            files = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
            raise WorkspaceError("changed_since_shown", files + " changed after this list was shown. " + again, 409)
    parts = {entry["path"]: entry["index"] for entry in parsed["entries"] if entry.get("index") and "." not in entry["xy"]}
    if parts:
        told = _list_id({**parts, "": _list_id(now)})
        with _CACHE_LOCK:
            known = _TOLD.get(_norm(root))
        if known != told:
            _keep(_TOLD, _norm(root), told)
            names = ", ".join(list(parts)[:5]) + (f" and {len(parts) - 5} more" if len(parts) > 5 else "")
            raise WorkspaceError("partly_staged", f"{names} {'is' if len(parts) == 1 else 'are'} staged only in part, and a commit here takes "
                                 "whole files. Nothing was committed. Commit again to take everything in the list, or run git commit in a "
                                 "terminal to commit only what is staged.", 409)


def _status_word(xy: str) -> str:
    if xy == "??":
        return "untracked"
    for letter, word in (("U", "conflicted"), ("R", "renamed"), ("C", "copied"), ("D", "deleted"),
                         ("A", "added"), ("T", "typechange"), ("M", "modified")):
        if letter in xy:
            return word
    return "modified"


def _parse_numstat(raw: str) -> dict[str, tuple[int | None, int | None]]:
    counts: dict[str, tuple[int | None, int | None]] = {}
    tokens = raw.split("\0")
    index = 0
    while index < len(tokens):
        match = re.match(r"^(\d+|-)\t(\d+|-)\t(.*)$", tokens[index], re.S)
        index += 1
        if not match:
            continue
        added = None if match.group(1) == "-" else int(match.group(1))
        removed = None if match.group(2) == "-" else int(match.group(2))
        path = match.group(3)
        if path == "":  # rename or copy: the next two tokens are the old and the new path
            path = tokens[index + 1] if index + 1 < len(tokens) else ""
            index += 2
        if path:
            counts[path] = (added, removed)
    return counts


def _count_lines(path: Path) -> tuple[int | None, int | None]:
    try:
        if path.stat().st_size > _UNTRACKED_COUNT_BYTES or not path.is_file():
            return None, None
        data = path.read_bytes()
    except OSError:
        return None, None
    if b"\0" in data[:8000]:
        return None, None  # binary
    return len(data.splitlines()), 0


def _worktrees(root: str) -> list[dict[str, Any]]:
    result = _git(root, "worktree", "list", "--porcelain")
    if result["code"] != 0:
        return []
    rows, current = [], None
    for line in result["out"].splitlines() + [""]:
        if line.startswith("worktree "):
            current = {"path": os.path.normpath(line[9:]), "branch": None, "current": False}
        elif line.startswith("branch ") and current is not None:
            current["branch"] = line[7:].removeprefix("refs/heads/")
        elif line == "" and current is not None:
            current["current"] = _norm(current["path"]) == _norm(root)
            rows.append(current)
            current = None
    return rows


def _remote_url(root: str, branch: str | None, upstream: str | None) -> str | None:
    names: list[str] = []
    if branch:
        configured = _git(root, "config", "--get", f"branch.{branch}.remote")
        if configured["code"] == 0 and configured["out"].strip():
            names.append(configured["out"].strip())
    listed = _git(root, "remote")
    remotes = listed["out"].split() if listed["code"] == 0 else []
    names += [name for name in ("origin", *remotes) if name in remotes]
    for name in dict.fromkeys(names):
        if name == ".":
            continue
        url = _git(root, "remote", "get-url", name)
        if url["code"] == 0 and url["out"].strip():
            return _strip_credentials(url["out"].strip())
    return None


def _gh_state() -> dict[str, Any]:
    gh = _which("gh")
    if not gh:
        return {"installed": False, "authenticated": False, "reason": "GitHub is not set up. Connect it in Settings, Connections."}
    with _CACHE_LOCK:
        cached = _GH_CACHE.get(gh)
        if cached and time.monotonic() - cached[0] < _GH_AUTH_TTL:
            return dict(cached[1])
    result = _run([gh, "auth", "status"], os.getcwd(), _GH_TIMEOUT)
    if result["code"] == 0:
        state = {"installed": True, "authenticated": True, "reason": None}
    elif result["timedOut"]:
        state = {"installed": True, "authenticated": False, "reason": "The GitHub CLI did not answer in time."}
    else:
        state = {"installed": True, "authenticated": False,
                 "reason": "GitHub is not signed in. Connect it in Settings, Connections."}
    with _CACHE_LOCK:
        _GH_CACHE[gh] = (time.monotonic(), state)
    return dict(state)


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_rollup(args[0], result))
def _checks_summary(rollup: Any) -> str | None:
    if not isinstance(rollup, list) or not rollup:
        return None
    failing = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}
    pending = {"QUEUED", "IN_PROGRESS", "PENDING", "WAITING", "REQUESTED", "EXPECTED"}
    state = "passing"
    for check in rollup:
        if not isinstance(check, dict):
            continue
        status = str(check.get("status") or "").upper()
        outcome = str(check.get("conclusion") or check.get("state") or "").upper()
        if outcome in failing:
            return "failing"
        if (status and status != "COMPLETED") or outcome in pending:
            state = "pending"
    return state


def _pull_request(gh: str, root: str, branch: str) -> tuple[dict[str, Any] | None, str | None]:
    key = (_norm(root), branch)
    with _CACHE_LOCK:
        cached = _PR_CACHE.get(key)
        if cached and time.monotonic() - cached[0] < _PR_TTL:
            return cached[1], cached[2]
    try:  # gh asks Git about the folder, so its Git gets the same answers
        env = git_look.for_programs(root, _env(read_only=True))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    result = _run([gh, "pr", "view", "--json", "number,title,url,state,statusCheckRollup"], root, _GH_TIMEOUT, env=env)
    pull: dict[str, Any] | None = None
    error: str | None = None
    if result["code"] == 0:
        try:
            data = json.loads(result["out"])
            pull = {"number": data.get("number"), "title": data.get("title"), "url": data.get("url"),
                    "state": str(data.get("state") or "").lower() or None,
                    "checks": _checks_summary(data.get("statusCheckRollup"))}
        except (ValueError, AttributeError):
            error = "The GitHub CLI returned an unreadable pull request."
    elif result["timedOut"]:
        error = "The GitHub CLI did not answer in time."
    elif "no pull requests found" not in result["err"].lower():
        error = _clip(result["err"].strip(), 300) or "The GitHub CLI could not read the pull request."
    _proofs.check_github_result(result, pull, error)
    with _CACHE_LOCK:
        _PR_CACHE[key] = (time.monotonic(), pull, error)
    return pull, error


def _empty(cwd: str | None, exists: bool) -> dict[str, Any]:
    return {
        "cwd": cwd, "exists": exists, "repo": None, "branch": None, "detached": False, "upstream": None,
        "ahead": None, "behind": None, "worktrees": [], "changes": [], "changesTruncated": False,
        "pullRequest": None, "gh": {"installed": False, "authenticated": False, "reason": None},
    }


def invalidate(cwd: str | None = None) -> None:
    with _CACHE_LOCK:
        if cwd is None:
            _STATE_CACHE.clear()
            _PR_CACHE.clear()
        else:
            _STATE_CACHE.pop(_norm(cwd), None)
            _PR_CACHE.clear()


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_state(result))
def workspace_state(cwd: str | None) -> dict[str, Any]:
    """Read-only git and GitHub picture of ``cwd``, cached for a few seconds."""
    if not cwd or not isinstance(cwd, str):
        return _empty(None, False)
    key = _norm(cwd)
    with _CACHE_LOCK:
        cached = _STATE_CACHE.get(key)
        if cached and time.monotonic() - cached[0] < _STATE_TTL:
            return json.loads(json.dumps(cached[1]))
    state = _compute_state(cwd)
    with _CACHE_LOCK:
        _STATE_CACHE[key] = (time.monotonic(), state)
    return json.loads(json.dumps(state))


def _compute_state(cwd: str) -> dict[str, Any]:
    if not os.path.isdir(cwd):
        return _empty(cwd, False)
    state = _empty(cwd, True)
    # `gh auth status` asks GitHub, so it runs beside the local git reads.
    gh_result: dict[str, Any] = {}
    gh_thread = threading.Thread(target=lambda: gh_result.update(_gh_state()), name="connected-gh-auth", daemon=True)
    gh_thread.start()
    root, problem = _repo_root(cwd)
    if problem:
        state["gitError"] = problem
    if root is None:
        gh_thread.join(_GH_TIMEOUT + 5)
        state["gh"] = dict(gh_result) or state["gh"]
        return state
    for folder in dict.fromkeys((cwd, root)):
        close_project(folder)  # chats from an earlier version are no new files to commit

    status = _git(root, "status", "--porcelain=v2", "--branch", "-z")
    parsed = _parse_status(status["out"]) if status["code"] == 0 else {"branch": {}, "entries": []}
    if status["code"] != 0 and not state.get("gitError"):
        state["gitError"] = (str(status.get("err") or "").strip().splitlines() or ["Git could not read this folder's status."])[-1][:300]
    head = parsed["branch"].get("head")
    detached = head in (None, "(detached)")
    branch = None if detached else head
    upstream = parsed["branch"].get("upstream")
    state.update(branch=branch, detached=bool(head == "(detached)"), upstream=upstream,
                 ahead=parsed["branch"].get("ahead") if upstream else None,
                 behind=parsed["branch"].get("behind") if upstream else None)

    entries = parsed["entries"]
    if status["code"] == 0:
        marks = _list_of(root, parsed)  # before the lines are counted, so that a change in between is not missed
        state["listId"] = _list_id(marks)
        _keep(_LISTS, state["listId"], marks)
        with _CACHE_LOCK:  # a project can have very many new files, and each list of them is kept
            while len(_LISTS) > 1 and sum(map(len, _LISTS.values())) > _LISTED_FILES:
                _LISTS.popitem(last=False)
    has_head = parsed["branch"].get("oid") not in (None, "(initial)")
    if has_head:
        counts = _parse_numstat(_git(root, "diff", "--numstat", "-z", "HEAD", "--")["out"])
    else:
        counts = _parse_numstat(_git(root, "diff", "--numstat", "-z", "--cached", "--")["out"])
        counts.update(_parse_numstat(_git(root, "diff", "--numstat", "-z", "--")["out"]))
    changes, counted, observed_untracked = [], 0, {}
    for entry in entries[:MAX_CHANGES]:
        path = entry["path"]
        if entry["xy"] == "??":
            if counted < _UNTRACKED_COUNT_FILES:
                added, removed = _count_lines(Path(root) / path)
                counted += 1
            else:
                added, removed = None, None
            observed_untracked[path] = (added, removed)
        else:
            added, removed = counts.get(path, (None, None))
        row: dict[str, Any] = {"path": path.replace("\\", "/"), "status": _status_word(entry["xy"]),
                               "additions": added, "deletions": removed, "staged": entry["xy"][:1] not in (".", "?")}
        if entry.get("oldPath"):
            row["oldPath"] = entry["oldPath"]
        if entry.get("index") and "." not in entry["xy"]:
            row["partlyStaged"] = True
        changes.append(row)
    state["changes"] = changes
    state["changesTruncated"] = len(entries) > MAX_CHANGES
    if parsed.get("inner"):
        state["innerProjects"] = parsed["inner"][:MAX_CHANGES]
    state["worktrees"] = _worktrees(root)

    remote = _remote_url(root, branch, upstream)
    github = _github_from_remote(remote) if remote else None
    state["repo"] = {"root": root, "name": github["name"] if github else Path(root).name,
                     "remoteUrl": remote, "github": github}

    gh_thread.join(_GH_TIMEOUT + 5)
    gh_state = dict(gh_result) or state["gh"]
    state["gh"] = gh_state
    if gh_state["installed"] and gh_state["authenticated"] and github and branch:
        # Direct API with ETag/conditional reads and one shared rate gate (github_client, after T3 Code);
        # the gh CLI stays only as the fallback when the API path cannot answer.
        from ..github_client import pull_request_state
        pull, error = pull_request_state(remote, branch)
        if error and pull is None and not error.startswith("GitHub is limiting"):
            pull, error = _pull_request(_which("gh") or "gh", root, branch)
        state["pullRequest"] = pull
        if error:
            state["pullRequestError"] = error
    _proofs.check_state(state, parsed=parsed, counts=counts, root=root, untracked=observed_untracked)
    return state


def _safe_relpath(root: str, path: str) -> str:
    """Repo-relative POSIX path for ``path``, refusing anything that leaves the repo."""
    if not isinstance(path, str) or not path.strip() or "\0" in path:
        raise WorkspaceError("invalid_path", "A file path is required.")
    candidate = Path(path) if os.path.isabs(path) else Path(root) / path
    real_root, real = os.path.realpath(root), os.path.realpath(candidate)
    try:
        inside = os.path.commonpath([_norm(real_root), _norm(real)]) == _norm(real_root)
    except ValueError:  # different drives
        inside = False
    if not inside or _norm(real) == _norm(real_root):
        raise WorkspaceError("path_outside_repo", "That path is outside this session's repository.")
    return Path(os.path.relpath(real, real_root)).as_posix()


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_diff(result))
def file_diff(cwd: str | None, path: str) -> dict[str, Any]:
    """Bounded unified diff of one file against HEAD (or the whole file when untracked)."""
    if not cwd or not os.path.isdir(cwd):
        raise WorkspaceError("no_workspace", "This session has no folder on this PC.", 404)
    root, problem = _repo_root(cwd)
    if root is None:
        raise WorkspaceError("not_a_repo", problem or "This session's folder is not a git repository.")
    rel = _safe_relpath(root, path)
    git = _which("git")
    if not git:
        raise WorkspaceError("git_missing", git_missing() or GIT_NOT_INSTALLED, 503)
    tracked = _git(root, "ls-files", "--error-unmatch", "--", rel)["code"] == 0
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD")["code"] == 0
    common = ["--no-color", "--no-ext-diff", "--unified=3"]
    if tracked or (head and _git(root, "cat-file", "-e", f"HEAD:{rel}")["code"] == 0):
        # A staged rename only reads as one when both of its paths are named.
        moved = [entry["oldPath"] for entry in _parse_status(
            _git(root, "status", "--porcelain=v2", "-z")["out"])["entries"]
            if entry.get("oldPath") and entry["path"] == rel]
        paths = [rel, *moved[:1]]
        args = (["diff", *common, "-M", "HEAD", "--", *paths] if head
                else ["diff", *common, "-M", "--cached", "--", *paths])
    else:
        args = ["diff", *common, "--no-index", "--", "/dev/null", rel]
    code, data, truncated = _run_capped(git, root, args, _GIT_TIMEOUT, MAX_PATCH_BYTES)
    if code is None and not truncated:
        raise WorkspaceError("diff_failed", "Git did not produce a diff for this file.", 502)
    patch = data.decode("utf-8", errors="replace")
    if truncated:
        patch = patch.rsplit("\n", 1)[0] + "\n... [diff truncated]\n"
    return {"path": rel, "patch": patch, "truncated": truncated}


def _new_files(root: str, chosen: Any) -> list[str]:
    """The chosen new files, by the names the Changes list gives them; a new folder ("notes/") stands for the files in it."""
    if not isinstance(chosen, list) or not 0 < len(chosen) <= MAX_NEW_FILES or any(not isinstance(path, str) or not path for path in chosen):
        raise WorkspaceError("invalid_path", f"Choose 1 to {MAX_NEW_FILES} new files from the list.")
    listed = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if listed["code"] != 0:
        raise WorkspaceError("changes_unreadable", "Git could not list the new files. Nothing was committed.", 502)
    new = [path for path in listed["out"].split("\0") if path]
    names = list(dict.fromkeys(path.replace("\\", "/") for path in chosen))
    for name in names:
        folder = name.endswith("/")
        found = [path for path in new if path == name or folder and path.startswith(name)]
        if any(path.endswith("/") for path in found):
            raise WorkspaceError("nested_repo", f"{name} is or holds a Git project of its own, so it is not added here.")
        if not found or folder and _git(root, "--literal-pathspecs", "ls-files", "--", name)["out"]:
            raise WorkspaceError("not_a_new_file", f"{name} is not new here any more. Refresh the list and choose again.", 409)
    return names


def _commits_whole(root: str) -> bool:
    """Whether Git finishes what was begun here only as a whole: a commit then holds all that is staged."""
    return any(_git(root, "rev-parse", "-q", "--verify", ref)["code"] == 0 for ref in ("MERGE_HEAD", "CHERRY_PICK_HEAD"))


def _settled(root: str, only: list[str] | None = None) -> None:
    """Refuse a commit that would store Git's conflict marks as if they were the text of the project."""
    try:
        left = git_look.unsettled(root)
        whole = _commits_whole(root)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WorkspaceError("changes_unreadable", "Git could not say whether files are still in conflict. Nothing was committed.", 502) from exc
    if only and not whole:  # what is in other folders is not in this commit
        left = [name for name in left if any(name == part or name.startswith(part.rstrip("/") + "/") for part in only)]
    if left:
        raise WorkspaceError("conflict_not_settled", git_look.unsettled_words(left), 409)


def git_action(cwd: str | None, action: str, *, message: str | None = None, title: str | None = None,
               body: str | None = None, confirm: Any = False, only: list[str] | None = None,
               new_files: list[str] | None = None, seen: str | None = None) -> dict[str, Any]:
    """Commit tracked changes, push the branch, or open a pull request. Needs ``confirm: true``.
    ``only`` (repository-relative paths) limits a commit to those files and folders. ``new_files`` are the new files the
    person chose: exactly these join the tracked changes, and they are new files again if the commit fails. ``seen``: the
    ``listId`` of the list that the person confirmed; when something changed since, nothing is committed."""
    if action not in {"commit", "push", "create_pr"}:
        raise WorkspaceError("unknown_action", "Choose commit, push or create_pr.")
    if confirm is not True:
        raise WorkspaceError("confirmation_required", "This action changes your repository. Confirm it to continue.")
    if not cwd or not os.path.isdir(cwd):
        raise WorkspaceError("no_workspace", "This session has no folder on this PC.", 404)
    root, problem = _repo_root(cwd)
    if root is None:
        raise WorkspaceError("not_a_repo", problem or "This session's folder is not a git repository.")
    if not _which("git"):
        raise WorkspaceError("git_missing", git_missing() or GIT_NOT_INSTALLED, 503)
    try:
        if action == "commit":
            for folder in dict.fromkeys((cwd, root)):
                close_project(folder)
            text = str(message or "").strip()
            if not text or len(text) > 5000:
                raise WorkspaceError("message_required", "A commit message of 1 to 5,000 characters is required.")
            _settled(root, only)
            if seen:
                _as_shown(root, seen, new_files)
            if new_files:
                added = _new_files(root, new_files)
                staged = _git(root, "--literal-pathspecs", "add", "--", *added, timeout=_ACTION_TIMEOUT, read_only=False)
                result = staged if staged["code"] != 0 else _git(root, "commit", "-a", "-m", text, timeout=_ACTION_TIMEOUT, read_only=False)
                if result["code"] != 0 and not result["timedOut"]:
                    _git(root, "--literal-pathspecs", "rm", "-r", "-q", "--cached", "--force", "--ignore-unmatch", "--", *added, read_only=False)
                return _action_result(result)
            if not only:
                result = _git(root, "commit", "-a", "-m", text, timeout=_ACTION_TIMEOUT, read_only=False)
                return _action_result(result)
            named = [":(literal)" + path for path in only]
            if _commits_whole(root):  # stage these files, then commit exactly what is staged
                staged = _git(root, "add", "-u", "--", *named, read_only=False)
                if staged["code"] != 0:
                    return _action_result(staged)
                named = []
            result = _git(root, "commit", "-m", text, *(["--", *named] if named else []), timeout=_ACTION_TIMEOUT, read_only=False)
            return _action_result(result)
        if action == "push":
            branch = _git(root, "symbolic-ref", "--short", "HEAD")["out"].strip()
            if not branch:
                raise WorkspaceError("detached_head", "Switch to a branch before pushing.")
            upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
            if upstream["code"] == 0 and upstream["out"].strip():
                result = _git(root, "push", timeout=_ACTION_TIMEOUT, read_only=False)
            else:
                remotes = _git(root, "remote")["out"].split()
                remote = "origin" if "origin" in remotes else remotes[0] if len(remotes) == 1 else None
                if not remote:
                    raise WorkspaceError("no_remote", "This repository has no remote to push to.")
                result = _git(root, "push", "--set-upstream", remote, branch, timeout=_ACTION_TIMEOUT, read_only=False)
            return _action_result(result, _not_pushed(root, branch, result))
        heading = str(title or "").strip()
        if not heading or len(heading) > 500:
            raise WorkspaceError("title_required", "A pull request title of 1 to 500 characters is required.")
        gh = _which("gh")
        if not gh:
            raise WorkspaceError("gh_missing", "GitHub is not set up. Connect it in Settings, Connections, then open the pull request again.", 503)
        if not _gh_state()["authenticated"]:
            raise WorkspaceError("gh_not_signed_in", "GitHub is not signed in. Connect it in Settings, Connections, then open the pull request again.", 503)
        result = _run([gh, "pr", "create", "--title", heading, "--body", str(body or "")], root, _ACTION_TIMEOUT)
        outcome = _action_result(result)
        urls = re.findall(r"https://github\.com/\S+", result["out"])
        if urls and outcome["ok"]:
            outcome["url"] = urls[-1].rstrip(".,")
        return outcome
    finally:
        invalidate(cwd)


def _not_pushed(root: str, branch: str, result: dict[str, Any]) -> str:
    """Why a push did not go, for a person: Git's own words speak of refs and hints. The remote is asked for its commits, so
    that the numbers in the panel are right from here on."""
    if result["code"] == 0 or result["timedOut"]:
        return ""
    fetched = _git(root, "fetch", timeout=_ACTION_TIMEOUT, read_only=False)
    known = [ref for ref in _git(root, "for-each-ref", "--format=%(refname)", "refs/remotes")["out"].splitlines() if ref.split("/", 3)[-1] == branch]
    upstream = _git(root, "rev-parse", "--symbolic-full-name", "@{upstream}")["out"].strip() or (known[0] if len(known) == 1 else "")
    count = _git(root, "rev-list", "--count", "HEAD.." + upstream)["out"].strip() if fetched["code"] == 0 and upstream else ""
    if count.isdigit() and int(count):
        more = "a commit" if count == "1" else count + " commits"
        return (f"Nothing was pushed: {upstream.split('/', 3)[-1]} has {more} online that this PC does not have. Bring {'it' if count == '1' else 'them'} in first, "
                "for example by asking for it in this chat, then push again.")
    return "Nothing was pushed. This is what Git said:"


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_action(args[0], result, *args[1:]))
def _action_result(result: dict[str, Any], said: str = "") -> dict[str, Any]:
    output = "\n".join(part for part in (result["out"].strip(), result["err"].strip()) if part)
    if result["timedOut"]:
        output = (output + "\n" if output else "") + "The command did not finish in time and was stopped."
    return {"ok": result["code"] == 0, "output": (said + "\n\n" if said else "") + _clip(output)}
