"""Observe real workspace/job safety before reversible sidebar cleanup."""

from __future__ import annotations

import copy
import os
import json
import subprocess
import threading
import time
from collections import OrderedDict, deque
from pathlib import Path

from ..project_privacy import read_plain
from ..subprocess_utils import git_probe

DEFAULT_POLICY = {"noFolderDays": 7, "projectDays": 30, "tidyThreshold": 30, "autoArchive": False}
MARKERS = (".git", "package.json", "pyproject.toml", "Cargo.toml", "go.mod", ".project")


def worktree_project(cwd):
    """The repository a known worktree folder belongs to, read from its path alone (no disk or git access), so a lane
    folder such as <repo>/.neyvia-worktrees/<run>/<lane> or <repo>/.claude/worktrees/<name> is not named as its own
    project before the folder has been observed."""
    parts = Path(str(cwd or "")).parts
    for index, part in enumerate(parts):
        name = part.lower()
        if name == ".neyvia-worktrees" and index > 1:
            root = Path(*parts[:index])
        elif name == "worktrees" and index > 2 and parts[index - 1].lower() in {".claude", ".codex"}:
            root = Path(*parts[:index - 1])
        else:
            continue
        return {"project_name": root.name, "project_root": str(root)}
    return {}


def gone_folder_project(path):
    """Where the repository of a folder that no longer exists lives now: a removed worktree lane belongs to its
    repository, and a project moved one level down (C:/Users/me/App -> C:/Users/me/Projects/App) is found by name."""
    found = worktree_project(path)
    if found:
        return found if Path(found["project_root"]).is_dir() else {}
    try:
        children = [child for _, child in zip(range(400), path.parent.iterdir())]
    except OSError:
        return {}
    for child in children:
        candidate = child / path.name
        if child.is_dir() and (candidate / ".git").exists():
            candidate = candidate.resolve()  # a junction names the real folder
            return {"project_name": candidate.name, "project_root": str(candidate)}
    return {}


def _owner(path, projects):
    """The deepest project folder at or above a path. ``projects`` is a set: one look per parent, not one per project."""
    return next((folder for folder in (path, *path.parents) if folder in projects), None)


def folder_project(path, projects=()):
    """The project a folder outside any git repository belongs to: the deepest sidebar project holding it, or the
    nearest folder at or above it with a project marker (never a drive root or the home folder), so a chat in
    <project>/systems/ui/standin shows in <project> instead of as a one-chat project of its own."""
    path = Path(path)
    owner = _owner(path, projects)
    home = Path.home()
    for folder in [path, *path.parents][:8]:
        if folder == Path(folder.anchor) or folder == home or owner is not None and len(folder.parts) <= len(owner.parts):
            break
        if any((folder / marker).exists() for marker in MARKERS):
            owner = folder
            break
    return {"project_name": owner.name, "project_root": str(owner)} if owner is not None else {}


def known_project(path, projects=()):
    """folder_project without touching the disk: only the sidebar's own projects (for a folder not observed yet)."""
    owner = _owner(Path(path), projects)
    return {"project_name": owner.name, "project_root": str(owner), "project_known": True} if owner is not None else {}
_SNAPSHOT_LOCK = threading.Lock()
_SNAPSHOTS = OrderedDict()
_PENDING = set()
_QUEUE = deque()
_WORKER = None
# A chat folder's git state changes rarely and an archive or confirm always observes afresh, so a display row is
# reobserved every 30 s: at 5 s every listed chat folder started a git process every 5 s while the sidebar was
# open (10 Dec: one of the busiest paths of the idle service).
_SNAPSHOT_TTL = 30.0
# A folder that keeps giving the same answer is looked at half as often each time, down to once per _SNAPSHOT_REST: with
# two hundred chat folders the fixed 30 s started seven git processes a second, all day (16 Dec). A commit, a staged
# file, a switched branch or a running chat brings it back to 30 s; an edit nobody staged may show that much later.
_SNAPSHOT_REST = 600.0
_SNAPSHOTS_MOST = 4096  # well above the folders a list can show: at 512, 700 folders pushed each other out on every list
# A folder on a sleeping or dropped network disk answers after minutes or never. Only the worker's threads touch a disk,
# never a list request, and after this long the worker goes on to the next folder and leaves that one waiting.
_LOOK_S = 5.0
# Looks that took longer, with the disk and the folder above each. One of these keeps the next look at its disk away. A
# link in the home folder can lead to such a disk too, and its path does not say so: there two beside each other do, and
# _WAITING_MOST in all, so a disk that never answers can't use up the threads of the whole service.
_WAITING: list[tuple[threading.Thread, str, str]] = []
_WAITING_MOST = 16
# Display refreshes share one process-folder scan per _SNAPSHOT_TTL instead of walking every process's cwd once
# per chat folder (2 Nov: psutil cwd reads were the top cost of a chat list). Fresh observe() calls (archive and
# confirm) still scan for themselves.
_PROCESS_DIRS: list = [0.0, None]


def _git_files(cwd):
    """The files git rewrites on a commit, a staged file or a switched branch; for a folder outside git, where one would start."""
    folder = Path(os.path.abspath(str(cwd)))
    for place in (folder, *folder.parents):
        git = place / ".git"
        if git.is_dir():
            return git / "index", git / "HEAD"
        if git.is_file():
            try:
                own = place / read_plain(git, follow=True).decode("utf-8").strip().removeprefix("gitdir: ")
            except (OSError, ValueError):
                break
            return own / "index", own / "HEAD"
    return (folder / ".git",)


def _stamps(paths):
    found = []
    for path in paths:
        try:
            seen = path.stat()
            found.append((seen.st_mtime_ns, seen.st_size))
        except OSError:
            found.append(None)
    return found


def _disk(cwd):
    """The disk a folder is on, from its path alone; "" for the one that holds the home folder."""
    path = os.path.abspath(str(cwd))
    drive = os.path.splitdrive(path)[0]
    parts = Path(path).parts
    if not drive and len(parts) > 2 and parts[1] in {"Volumes", "mnt", "media"}:
        return "/".join(parts[1:4 if parts[1] == "media" else 3])
    home = os.path.splitdrive(os.path.expanduser("~"))[0]
    return "" if os.path.normcase(drive) == os.path.normcase(home) else os.path.normcase(drive)


def _held_up(disk, above):
    """Whether so many looks already wait beside this folder that another would only wait too."""
    return (len(_WAITING) >= _WAITING_MOST or bool(disk) and any(disk == row[1] for row in _WAITING)
            or sum(above == row[2] for row in _WAITING) >= 2)


def _refresh_snapshots():
    global _WORKER
    while True:
        with _SNAPSHOT_LOCK:
            if not _QUEUE:
                _WORKER = None
                return
            key, observer, cwd, resting = _QUEUE.popleft()
            _WAITING[:] = [row for row in _WAITING if row[0].is_alive()]
            disk, above = _disk(cwd), os.path.dirname(key[1])
            if _held_up(disk, above):
                _PENDING.discard(key)  # nothing there answers now; the next list asks for this folder again
                continue
        if not resting:
            try:
                observer._jobs(Path())  # the shared list of running programs, made once here and not in every look
            except Exception:
                pass  # the look says what is unknown
        look = threading.Thread(target=_look, args=(key, observer, cwd, resting), name="sidebar-folder", daemon=True)
        try:
            look.start()
        except RuntimeError:  # no more threads: asked for again by the next list
            with _SNAPSHOT_LOCK:
                _PENDING.discard(key)
            continue
        look.join(_LOOK_S)
        if look.is_alive():
            with _SNAPSHOT_LOCK:
                _WAITING.append((look, disk, above))


def _look(key, observer, cwd, resting):
    """One folder, in a thread of its own. Until it returns the folder stays pending, so no second one waits for it."""
    try:
        with _SNAPSHOT_LOCK:
            before = _SNAPSHOTS.get(key)
        if resting and before is not None:
            if _stamps(before[3]) == before[4]:
                with _SNAPSHOT_LOCK:
                    _SNAPSHOTS[key] = (*before[:5], time.monotonic())
                return
            with _SNAPSHOT_LOCK:
                _SNAPSHOTS[key] = (*before[:2], 0.0, *before[3:])  # no longer resting: shown as refreshing until the look is done
        files = _git_files(cwd)
        stamps = _stamps(files)  # before the look: a commit during it is seen by the next one
        result = observer.observe(cwd)
        with _SNAPSHOT_LOCK:
            same = before is not None and before[4] == stamps and _answer(before[1]) == _answer(result)
            now = time.monotonic()
            _SNAPSHOTS[key] = (now, result, min(_SNAPSHOT_REST, before[2] * 2) if same else _SNAPSHOT_TTL, files, stamps, now)
            _SNAPSHOTS.move_to_end(key)
            while len(_SNAPSHOTS) > _SNAPSHOTS_MOST:
                _SNAPSHOTS.popitem(last=False)
    except Exception:
        pass  # The display remains unknown; fresh archive checks still refuse.
    finally:
        with _SNAPSHOT_LOCK:
            _PENDING.discard(key)


def _answer(result):
    return {name: value for name, value in result.items() if name != "cleanup_safety"}, (result.get("cleanup_safety") or {}).get("status")


def under(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def normalize_policy(raw):
    raw = raw if isinstance(raw, dict) else {}
    policy = dict(DEFAULT_POLICY)
    for key in ("noFolderDays", "projectDays", "tidyThreshold"):
        value = raw.get(key, policy[key])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 365:
            raise ValueError(f"{key} must be between 1 and 365")
        policy[key] = int(value)
    policy["autoArchive"] = raw.get("autoArchive") is True
    return policy


class SidebarSafetyObserver:
    def __init__(self, projects=(), *, excluded_roots=None, allowed_roots=None):
        self.projects = {Path(row["path"]).absolute() for row in projects if row.get("path")}
        self.excluded_roots = [Path(value).absolute() for value in (
            excluded_roots if excluded_roots is not None else json.loads(os.environ.get("NEYVIA_SIDEBAR_EXCLUDED_ROOTS", "[]")))]
        self.allowed_roots = [Path(value).absolute() for value in (
            allowed_roots if allowed_roots is not None else json.loads(os.environ.get("NEYVIA_SIDEBAR_ALLOWED_ROOTS", "[]")))]
        self.scope = tuple(tuple(sorted(str(path) for path in paths)) for paths in
                           (self.projects, self.excluded_roots, self.allowed_roots))
        self.process_dirs = None
        self.shared_processes = False
        self.cache = {}

    def observe_cached(self, cwd, *, active=False):
        """Sidebar display only. Archive/confirm paths must use fresh observe(). ``active``: a chat is at work there."""
        global _WORKER
        if not cwd:
            return self.observe(cwd)
        key = (self.scope, os.path.normcase(os.path.abspath(str(cwd))))
        with _SNAPSHOT_LOCK:
            cached = _SNAPSHOTS.get(key)
            now = time.monotonic()
            # By age alone: a look at the disk here held up every list behind one slow folder. A resting folder is shown
            # as it was, and the worker looks whether git changed anything there (see _SNAPSHOT_REST).
            resting = cached is not None and not active and now - cached[0] < cached[2]
            fresh = cached is not None and now - cached[0] < _SNAPSHOT_TTL or resting
            if not (fresh and now - max(cached[0], cached[5]) < _SNAPSHOT_TTL) and key not in _PENDING:
                _PENDING.add(key)
                # A new observer keeps process observations fresh each refresh.
                observer = copy.copy(self)
                observer.process_dirs, observer.shared_processes, observer.cache = None, True, {}
                _QUEUE.append((key, observer, cwd, resting))
                if _WORKER is None or not _WORKER.is_alive():
                    _WORKER = threading.Thread(target=_refresh_snapshots, name="sidebar-folders", daemon=True)
                    _WORKER.start()
            # Not observed yet is unknown, not "no project": the sidebar keeps a chat with a branch in its project.
            result = dict(cached[1]) if cached else {"project_known": None, "has_uncommitted": None,
                                                   "has_running_jobs": None,
                                                   **(worktree_project(cwd) or known_project(Path(str(cwd)).absolute(), self.projects))}
            safety = dict(result.get("cleanup_safety") or {})
            safety.update(cached=True, refreshing=not fresh)
            if not fresh:
                # A cached display row is never sufficient authority to archive.
                safety["status"] = "refreshing"
            result["cleanup_safety"] = safety
            return result

    def _jobs(self, path):
        if self.process_dirs is None and self.shared_processes:
            with _SNAPSHOT_LOCK:
                if _PROCESS_DIRS[1] is not None and time.monotonic() - _PROCESS_DIRS[0] < _SNAPSHOT_TTL:
                    self.process_dirs = _PROCESS_DIRS[1]
        if self.process_dirs is None:
            try:
                import psutil
                # Every folder a process is working in, with its parents: "a job runs under this folder" is then one
                # lookup instead of walking every process's parents again for every chat.
                busy = set()
                for process in psutil.process_iter(["pid", "cwd"], ad_value=None):
                    if process.info["pid"] != os.getpid() and process.info.get("cwd"):
                        folder = Path(process.info["cwd"]).absolute()
                        if folder not in busy:
                            busy.add(folder)
                            busy.update(folder.parents)
                self.process_dirs = busy
            except (ImportError, OSError):
                return None
            if self.shared_processes:
                with _SNAPSHOT_LOCK:
                    _PROCESS_DIRS[:] = [time.monotonic(), self.process_dirs]
        return path in self.process_dirs

    def observe(self, cwd):
        key = str(cwd or "")
        if key in self.cache:
            return dict(self.cache[key])
        result = {"project_known": False, "has_uncommitted": None, "has_running_jobs": None,
                  "cleanup_safety": {"status": "unknown", "observedAt": time.time()}}
        if not cwd:
            result.update(has_uncommitted=False, has_running_jobs=False)
            result["cleanup_safety"]["status"] = "observed"
        else:
            path = Path(cwd).absolute()
            if any(under(path, root) for root in self.excluded_roots):
                result["cleanup_safety"]["status"] = "protected_path"
            elif self.allowed_roots and not any(under(path, root) for root in self.allowed_roots):
                result["cleanup_safety"]["status"] = "out_of_scope"
            elif not path.is_dir():
                result["cleanup_safety"]["status"] = "folder_unavailable"
                result.update(gone_folder_project(path))
            else:
                path = path.resolve()
                if any(under(path, root) for root in self.excluded_roots) or self.allowed_roots and not any(under(path, root.resolve()) for root in self.allowed_roots):
                    result["cleanup_safety"]["status"] = "out_of_scope"
                    self.cache[key] = result
                    return dict(result)
                result["project_known"] = _owner(path, self.projects) is not None or any((path / marker).exists() for marker in MARKERS)
                try:
                    top = git_probe(path, "rev-parse", "--show-toplevel", "--path-format=absolute", "--git-common-dir",
                                    cached=self.shared_processes)
                    if top.returncode == 0:
                        lines = top.stdout.strip().splitlines()
                        tree = Path(lines[0]).absolute()
                        # A linked worktree (a Parallel lane, a Claude or Codex worktree) belongs to its main repository.
                        common = Path(lines[1]).absolute() if len(lines) > 1 else None
                        main = common.parent if common is not None and common.name == ".git" else tree
                        result.update(project_name=main.name, project_root=str(main))
                        if any(under(tree, root) for root in self.excluded_roots) or self.allowed_roots and not any(under(tree, root) for root in self.allowed_roots):
                            result["cleanup_safety"]["status"] = "protected_path"
                            self.cache[key] = result
                            return dict(result)
                        status = git_probe(tree, "status", "--porcelain", "--untracked-files=normal", cached=self.shared_processes)
                        result.update(project_known=True, has_uncommitted=bool(status.stdout) if status.returncode == 0 else None)
                        path = tree
                    else:
                        result["has_uncommitted"] = False if "not a git repository" in top.stderr.lower() else None
                        found = folder_project(path, self.projects)
                        if found:
                            result.update(found, project_known=True)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                result["has_running_jobs"] = self._jobs(path)
                if result["has_uncommitted"] is not None and result["has_running_jobs"] is not None:
                    result["cleanup_safety"]["status"] = "observed"
        self.cache[key] = result
        return dict(result)


def archive_blocker(row, now=None):
    now = time.time() if now is None else now
    if row.get("pinned"):
        return "pinned"
    if row.get("status") in {"working", "waiting_approval", "waiting_input"}:
        return "running_or_needs_you"
    if row.get("status") == "failed" and now - updated_epoch(row) < 86400:
        return "recent_failure"
    if row.get("has_uncommitted"):
        return "dirty_worktree"
    if row.get("has_running_jobs"):
        return "running_jobs"
    if (row.get("cleanup_safety") or {}).get("status") != "observed":
        return "safety_unknown"
    return ""


def updated_epoch(row):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(row.get("updated_at") or "").replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return time.time()


def stale(row, policy, now):
    project = row.get("projectOverride") if "projectOverride" in row else row.get("project_known")
    days = policy["projectDays" if project else "noFolderDays"]
    return now - updated_epoch(row) > days * 86400
