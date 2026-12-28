"""Where a new chat can run: recent folders, local git projects, GitHub repos.

GitHub data comes only from the user's own signed-in `gh` CLI; Neyvia never
reads or stores a token. Cloning and worktree creation require confirm=True.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from ..project_privacy import read_plain
from ..subprocess_utils import capture_bounded_process, hidden_windows_subprocess_kwargs
from .. import proofs_a_sessions as _proofs, tool_discovery

_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()
_GITHUB = re.compile(r"github\.com[:/](?P<owner>[\w.-]+)/(?P<name>[\w.-]+?)(?:\.git)?/?$", re.IGNORECASE)
_BRANCH = re.compile(r"^[\w][\w./-]{0,120}$")


def projects_root() -> Path:
    configured = os.environ.get("NEYVIA_PROJECTS_DIR")
    home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home())
    return Path(configured).expanduser() if configured else home / "Projects"


def _run(args: list[str], cwd: Path | None = None, timeout: float = 15) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **hidden_windows_subprocess_kwargs())


def _cached(key: str, ttl: float, produce):
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
    value = produce()
    with _LOCK:
        _CACHE[key] = (time.monotonic(), value)
    return value


def _text(path: Path) -> str:
    """One of Git's small files. A downloaded project can bring a link to /dev/zero or a pipe with its name."""
    return read_plain(path, follow=True).decode("utf-8", "replace")


def _git_dir(path: Path) -> Path | None:
    marker = path / ".git"
    if marker.is_dir():
        return marker
    if marker.is_file():  # a worktree: ".git" names the real git dir
        text = _text(marker).strip()
        if text.startswith("gitdir:"):
            target = Path(text[7:].strip())
            return target if target.is_absolute() else (path / target).resolve()
    return None


@_proofs.checked_result(lambda args, kwargs, result: _proofs.check_folder_info(args[0], result))
def _git_info(path: Path) -> dict[str, Any] | None:
    """Branch and GitHub remote read from git's own files: no process per folder."""
    git_dir = _git_dir(path)
    if git_dir is None:
        return None
    branch = None
    try:
        head = _text(git_dir / "HEAD").strip()
        if head.startswith("ref: refs/heads/"):
            branch = head[len("ref: refs/heads/"):]
    except OSError:
        pass
    config_dir = git_dir
    commondir = git_dir / "commondir"
    if commondir.is_file():
        config_dir = (git_dir / _text(commondir).strip()).resolve()
    github = None
    try:
        section = ""
        for line in _text(config_dir / "config").splitlines():
            line = line.strip()
            if line.startswith("["):
                section = line
            elif section == '[remote "origin"]' and line.startswith("url"):
                match = _GITHUB.search(line.split("=", 1)[1].strip())
                github = f"{match['owner']}/{match['name']}" if match else None
    except OSError:
        pass
    return {"branch": branch, "github": github}


def local_projects(limit: int = 60) -> list[dict[str, Any]]:
    def produce():
        root = projects_root()
        if not root.is_dir():
            return []
        rows = []
        for child in root.iterdir():
            if not child.is_dir() or child.name.startswith("."):
                continue
            try:
                updated = child.stat().st_mtime
            except OSError:
                continue
            rows.append((updated, child))
        rows.sort(reverse=True)
        result, selected, infos = [], rows[:limit], []
        for updated, child in selected:
            info = _git_info(child)
            infos.append(info)
            result.append({
                "path": str(child), "name": child.name, "isGit": info is not None,
                "branch": (info or {}).get("branch"), "github": (info or {}).get("github"),
                "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(updated)),
            })
        _proofs.check_catalogue(selected, infos, result)
        return result
    # Picker calls are already debounced. Observe the directory on every open
    # so folders created by another process are immediately selectable.
    return produce()


def github_status() -> dict[str, Any]:
    def produce():
        gh = tool_discovery.which("gh")
        if not gh:
            return {"installed": False, "authenticated": False, "reason": "Connect GitHub in Settings, Connections to see your repositories."}
        status = _run([gh, "auth", "status"], timeout=10)
        ok = status.returncode == 0
        return {"installed": True, "authenticated": ok,
                "reason": None if ok else "Sign in to GitHub in Settings, Connections to see your repositories."}
    return _cached("gh-status", 60, produce)


def github_repos(limit: int = 40) -> list[dict[str, Any]]:
    status = github_status()
    if not status["authenticated"]:
        return []

    def produce():
        result = _run([tool_discovery.which("gh") or "gh", "repo", "list", "--limit", str(limit), "--json",
                       "nameWithOwner,description,updatedAt,url,isPrivate,defaultBranchRef"], timeout=20)
        if result.returncode != 0:
            return []
        try:
            rows = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            return []
        local = {row["github"].lower(): row["path"] for row in local_projects() if row.get("github")}
        return [{
            "repo": row.get("nameWithOwner"), "description": (row.get("description") or "")[:200],
            "updatedAt": row.get("updatedAt"), "url": row.get("url"), "private": bool(row.get("isPrivate")),
            "defaultBranch": (row.get("defaultBranchRef") or {}).get("name"),
            "localPath": local.get(str(row.get("nameWithOwner") or "").lower()),
        } for row in rows if row.get("nameWithOwner")]
    return _cached("gh-repos", 120, produce)


def _matches(needle: str, *values: Any) -> bool:
    return not needle or any(needle in str(value or "").lower() for value in values)


def candidates(recent: list[dict[str, Any]] | None = None, query: str = "") -> dict[str, Any]:
    """Fast part of the folder picker: recent chat folders and local projects."""
    needle = query.strip().lower()
    local = local_projects()
    # A typed absolute path is independent of the Projects catalogue and drive.
    path = Path(query.strip()).expanduser()
    direct = None
    if query.strip() and path.is_absolute() and path.is_dir():
        info = _git_info(path)
        direct = {"path": str(path), "name": path.name or str(path), "isGit": info is not None,
                  "branch": (info or {}).get("branch"), "github": (info or {}).get("github")}
    result = {
        "recent": [row for row in (recent or []) if _matches(needle, row.get("path"), row.get("name"))][:8],
        "local": [row for row in local if _matches(needle, row["name"], row.get("github"))][:30],
        "projectsRoot": str(projects_root()),
        "direct": direct,
    }
    _proofs.check_candidates(recent, local, query, result, projects_root())
    return result


def github_candidates(query: str = "") -> dict[str, Any]:
    """Slow part (one `gh` call, cached): the user's GitHub repositories."""
    needle = query.strip().lower()
    return {"gh": github_status(), "repos": [row for row in github_repos() if _matches(needle, row["repo"], row.get("description"))][:30]}


def clone(repo: str, *, confirm: bool) -> dict[str, Any]:
    if not confirm:
        raise ValueError("Cloning needs confirmation.")
    if not re.fullmatch(r"[A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*", repo or ""):
        raise ValueError("Choose a repository as owner/name.")
    if not github_status()["authenticated"]:
        raise ValueError("Connect GitHub in Settings, Connections first.")
    owner, name = repo.split("/", 1)
    with _CLONING:  # a second press waits, and then finds the folder
        for target in (projects_root() / name, projects_root() / f"{owner}-{name}"):
            _aside_if_cut_off(target, repo)
            if str((_git_info(target) or {}).get("github") or "").lower() == repo.lower():
                return {"path": str(target), "existed": True}
            if not target.exists() or target.is_dir() and not any(target.iterdir()):
                _clone_into(target, repo)
                return {"path": str(target), "existed": False}
    raise ValueError(f"There are already other folders called {name} and {owner}-{name} in your projects folder. Rename one of them, then try again.")


_CLONING = threading.Lock()
_CLONE_SECONDS = 3600  # a large project over a slow connection; one that hangs ends with everything it started


def _aside_if_cut_off(target: Path, repo: str) -> None:
    """A download that was cut off (before 25 Dec it was made in place) looks like a project and is none. It is renamed, not
    deleted. Only what a cut-off Git leaves behind counts: nothing yet, a half pack, or a first checkout that never ended."""
    git_dir = target / ".git"
    if not git_dir.is_dir() or (git_dir / "index").exists() or str((_git_info(target) or {}).get("github") or repo).lower() != repo.lower():
        return
    begun = "[branch " not in _text(git_dir / "config") and not any((git_dir / "refs").rglob("*/*")) and [p.name for p in target.iterdir()] == [".git"]
    if begun or any((git_dir / "objects" / "pack").glob("tmp_pack_*")) or (git_dir / "index.lock").exists():
        n = next(n for n in range(1, 1000) if not target.with_name(f"{target.name}-incomplete-{n}").exists())
        target.rename(target.with_name(f"{target.name}-incomplete-{n}"))


def _clone_into(target: Path, repo: str) -> None:
    """Download beside the place where the project goes, and give it its name only when it is whole: whatever ends Neyvia
    meanwhile, no half project ever stands there."""
    from ..chat_run_control import process_started_at
    target.parent.mkdir(parents=True, exist_ok=True)
    for left in target.parent.glob(".*.neyvia-clone-*"):  # of a Neyvia that has ended
        pid = left.name.rpartition("-")[2]
        if pid.isdigit() and process_started_at(int(pid)) is None:
            shutil.rmtree(left, onerror=_unlocked)
    half = target.with_name(f".{target.name}.neyvia-clone-{os.getpid()}")
    if half.exists():
        shutil.rmtree(half, onerror=_unlocked)
    try:
        done = capture_bounded_process([tool_discovery.which("gh") or "gh", "repo", "clone", repo, str(half)], cwd=target.parent, env=None,
                                       input_text=None, timeout=_CLONE_SECONDS)
        if done["timedOut"]:
            raise ValueError(f"The download of {repo} took more than an hour and was stopped. Nothing was left behind. Try it again.")
        if done["returncode"] != 0:
            logging.getLogger(__name__).warning("clone of %s failed: %s", repo, (done["stderr"] or done["stdout"])[-800:])
            raise ValueError(f"GitHub did not give {repo}. Check your connection, and on GitHub that you can open it. Then try again.")
        if target.exists():
            target.rmdir()  # it was empty
        half.rename(target)
    finally:
        if half.exists():
            shutil.rmtree(half, onerror=_unlocked)
    with _LOCK:
        _CACHE.pop("local", None)
        _CACHE.pop("gh-repos", None)


def _unlocked(remove, path, _error) -> None:
    """Windows does not delete Git's read-only files as they are."""
    try:
        os.chmod(path, 0o700)
        remove(path)
    except OSError:
        pass  # tried again at the next download


def create_worktree(path: str, branch: str, *, confirm: bool, state_root: Path | None = None) -> dict[str, Any]:
    """Create `<repo>-<branch>` beside the repository on a new branch."""
    if not confirm:
        raise ValueError("Creating a worktree needs confirmation.")
    repo = Path(path).resolve()
    if not (repo / ".git").exists():
        raise ValueError("That folder isn't a git repository.")
    if not _BRANCH.fullmatch(branch or "") or ".." in branch:
        raise ValueError("Use a simple branch name, like fix/login-copy.")
    target = repo.parent / f"{repo.name}-{branch.replace('/', '-')}"
    if target.exists():
        raise ValueError(f"{target} already exists.")
    from .folder_jobs import start
    return start(state_root or repo, repo, target, branch)
