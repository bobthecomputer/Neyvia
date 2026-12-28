"""agent_cleanup.py - Neyvia clears away what it made itself (3 Dec 2026; only its own things since 24 Dec).

It runs soon after a chat or helper finishes (the broker calls ``schedule`` when a run retires, archiving a chat calls
it too) and on a slow periodic sweep (``tick`` from the workspace timer). Its switch and its report live in
``~/.neyvia/file-cleanup/`` and one sweep runs at a time on this PC.

THE RULE: by itself it removes only what Neyvia can prove it made, inside Neyvia's own folders:

  worktree    a git worktree in <repository>/.neyvia-worktrees/<run>/ (or the self-improvement folder) that Neyvia's
              own record of that run names (``made_worktrees``): no uncommitted or untracked changes, its commit is also
              on another branch (merged or pushed), idle for ``worktreeIdleHours``, nothing using it, its run ended, not
              pinned, not locked. The branch is kept, so ``git worktree add <path> <branch>`` brings it back. Untouched
              for ``oldDays`` it goes with changes too, once every change is saved in git and proved complete.
              However old, it stays while a chat there is pinned, works, waits or cannot be read (``Context.held``), and
              while it is a project somebody added, planned work names it or a note links to it (``Context.named``).
  build       regenerable output (node_modules, dist, target) inside such a worktree when it has to be kept.
  leftover    such a worktree that git already let go of, holding only Neyvia's own working state; and a folder an
              earlier clean-up had set aside for removal (``parked.json`` says which).
  temp        temp folders with the exact name Neyvia's code gives them (``OWN_TEMP``), untouched for ``tempDays``.
  host-log    logs and socket folders of detached Codex app-servers that no longer run (~/.neyvia-codex-host); idle
              hosts are stopped first by codex_host.retire_orphans (record key + PID, never by name).
  engine-cache  idle caches of Neyvia's own isolated browsers and update previews in the state folder.
  records     Neyvia's own old tool receipts, window events, copies and beaten versions, each after its set time, and
              old turn records stored compressed in place (``state_retention``, at most every six hours).

EVERYTHING ELSE is only listed, in the preview, for the person to choose from (verdict ``ask``): worktrees the person, the
Codex app or Claude Code made, build output of projects under ~/Projects, other agents' scratch and temp folders. An
automatic sweep does not even look there. What the person ticks (``chosen``) goes to the Recycle Bin or Trash.

Never touched: main checkouts, the running install, a worktree with another repository inside, anything pinned (Settings
keep list, a ``.neyvia-keep`` file, or a pinned chat's folder) and anything in use or whose run has not ended. What cannot be checked counts as in
use. Links are unlinked, never followed, so a shared node_modules is safe. Every run writes a plain-words report with
what was removed, how much space came back, and what was kept and why.

CLI:  python -m grant_agent.agent_cleanup            (preview; deletes nothing)
      python -m grant_agent.agent_cleanup --run      (sweep now; Neyvia's own things only)
"""
from __future__ import annotations

import argparse
import filecmp
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Callable, Iterable

from . import git_look
from .state_recovery import database_address
from .state_retention import WORDS as RECORD_WORDS

GB = 1024 ** 3
MB = 1024 ** 2
# protect: glob patterns matched against every folder name in a path and against a worktree's branch. A match is
# never removed. The person names their own; none is built in.
DEFAULT_PROTECT: list[str] = []
EARLIER_PROTECT = ["dp47-*", "nx47*"]    # built in until December 2026: a PC that cleaned up with them keeps them (nothing_saved)
# enabled is safe for a new installation because of THE RULE above: a sweep by itself only takes Neyvia's own things.
# oldDays: work untouched this long is old. An old worktree of Neyvia's goes even with uncommitted changes or unmerged
# commits: every change is first saved as a commit under refs/neyvia-cleanup/, so it comes back with one command.
DEFAULTS: dict[str, Any] = {"enabled": True, "worktreeIdleHours": 6, "tempDays": 2, "buildIdleDays": 3, "oldDays": 30,
                            "keep": [], "protect": DEFAULT_PROTECT}
READER_SUFFIXES = ("-shm", "-wal", "-journal")   # SQLite opens these for readers too: not a sign of work
SALVAGE_MAX_BYTES = 500 * MB             # ignored files that may matter, set aside before an old worktree goes
SECRET_NAME = re.compile(r"(auth|cookie|credential|secret|password|api[-_]?key)[^\\/]*$", re.I)
SNAPSHOT_MAX_UNTRACKED = 200 * MB        # untracked files bigger than this together are not copied into git
OPEN_CHECK_MAX_FILES = 2500              # Restart Manager costs ~15 ms a file; past this a worktree is kept
# Files a program may hold open for a long time (databases, logs, weights, locks); tracked source is not held.
HELD_SUFFIXES = (".sqlite", ".sqlite3", ".db", ".wal", ".shm", "-wal", "-shm", ".journal", ".log", ".lock", ".pid",
                 ".pt", ".pth", ".bin", ".onnx", ".safetensors", ".ckpt", ".npy", ".npz", ".h5", ".gguf", ".wav", ".mp4")
LIMITS = {"worktreeIdleHours": (1, 720), "tempDays": (1, 60), "buildIdleDays": (1, 120), "oldDays": (7, 365)}
PARKED_MARK = ".cleanup-"                # a folder renamed for removal: .<name>.cleanup-<pid>
RECYCLE_MAX_BYTES = 64 * MB          # small items go to the Recycle Bin, bigger regenerable ones are deleted
BIN = "Trash" if sys.platform == "darwin" else "Recycle Bin"
AFTER_RUN_DELAY = 90                 # a finished chat triggers a sweep this many seconds later (debounced)
AFTER_RUN_MIN_GAP = 15 * 60          # at most one finish-triggered sweep per this many seconds
PERIODIC_SECONDS = 6 * 3600          # the slow sweep for leftovers nobody's finish caught
LOCK_STALE_SECONDS = 3600
MEASURE_BUDGET = 8.0                 # seconds spent measuring one item
HISTORY = 30

# Ignored content a worktree may hold and still be removed: caches, Neyvia's own working state, and build output that
# provably comes back (OUTPUTS). Output folders (out, logs, tmp, runs, data) and Neyvia's .neyvia results are NOT here:
# an experiment can keep its only copy there (3 Dec: a dictation worktree lost mathwrite/out when "out" was throwaway).
THROWAWAY_NAMES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".turbo", ".next", ".parcel-cache",
                   ".vite", ".agent_control"}
THROWAWAY_SUFFIXES = (".pyc", ".pyo", ".egg-info", ".tsbuildinfo")
# A folder with one of these names is build output only when what rebuilds it stands beside it (or, for a Python
# environment, inside it): a stranger's folder of documents can be called "target" too (24 Dec audit).
_WEB, _PYTHON = ("package.json",), ("pyproject.toml", "setup.py", "setup.cfg")
OUTPUTS: dict[str, tuple[str, ...]] = {
    "node_modules": _WEB, "dist": _WEB + _PYTHON, "build": _WEB + _PYTHON + ("CMakeLists.txt", "build.gradle", "build.gradle.kts"),
    "target": ("Cargo.toml", "pom.xml"), "obj": ("*.csproj", "*.fsproj", "*.vbproj", "*.vcxproj"),
    "coverage": _WEB + _PYTHON, ".cache": _WEB + _PYTHON, "venv": ("venv/pyvenv.cfg",), ".venv": (".venv/pyvenv.cfg",)}
# A finished release in an output folder (perhaps signed, perhaps the only copy) does not come back with a build.
RELEASE_IN = {"dist", "build", "target", "obj"}
RELEASE_SUFFIXES = (".zip", ".tgz", ".tar.gz", ".tar.xz", ".7z", ".dmg", ".pkg", ".msi", ".msix", ".appx", ".appimage", ".deb",
                    ".rpm", ".apk", ".aab", ".ipa", ".whl", ".nupkg", ".crate", ".vsix", ".sig", ".asc", ".pdf", ".docx", ".xlsx")
NEYVIA_STATE = {".agent_control", ".neyvia"}
BUILD_DIRS = ("node_modules", "web/node_modules", "dist", "web/dist", "target", "src-tauri/target", "rust/target")
# Temp folders Neyvia's own code makes: tempfile adds eight letters, digits or underscores to exactly these beginnings
# (they stay behind only when a process is ended half-way). Any other name in the temp folder is not Neyvia's to remove.
OWN_TEMP = ("agy", "agy-probe", "agy-signin", "answer", "attempts", "autopilot-judgement", "bpy-probe", "c5", "child",
            "claim-contract", "claude-[0-9a-f]{8}", "codex-index", "continuation-contract", "cosign-verify", "design-deal",
            "design-search", "desk", "dictation", "ears-frames", "ears-planted", "glm-pages", "harness-workspace",
            "host-history-contract", "image-judge", "info-used", "information-contract", "inline-contract", "kimi-home",
            "kimi-workspace", "luau-parse", "mcp", "meditation-check", "meditation-codex", "meditation-key", "merge",
            "node-install", "ocr-page", "ocr-pdf", "pack", "paddle-ocr", "paddle-pages", "pdf", "probe", "project", "prove-seed", "q6",
            "rar", "readonly", "references-check", "report-cards", "research-right", "review", "screens", "signin", "tools")
OWN_TEMP_NAME = re.compile(r"neyvia-(?:%s)-(?=[a-z0-9_]*[a-z])(?=[a-z0-9_]*[0-9_])[a-z0-9_]{8}" % "|".join(OWN_TEMP))
# Temp folders agents and their tools are known to leave: listed for the person, never removed by themselves.
AGENT_TEMP = ("remotion-webpack-bundle-*", "playwright_chromiumdev_profile-*", "playwright-*", "pulse-watch-*",
              "neyvia-*", "nx-*", "codex-*", "vite-*")
LIVE_STATUSES = {"running", "working", "starting", "waiting", "waiting_input", "waiting_approval", "needs_you", "needs-you", "queued"}
CHATS_FRESH_SECONDS = 3600           # an app's last good chat list counts for as long as the shortest idle time in Settings
NOTE_MAX_BYTES = 20 * MB

_lock = threading.Lock()
_pending: dict[str, Any] = {"timer": None, "last": 0.0}


# --------------------------------------------------------------------------------------------- PC-wide state
def home_dir() -> Path:
    return Path(os.environ.get("NEYVIA_CLEANUP_HOME") or Path.home() / ".neyvia" / "file-cleanup")


def _temp_base() -> Path:
    configured = os.environ.get("NEYVIA_CLEANUP_TEMP")
    if configured:
        return Path(configured)
    if os.name != "nt":
        return Path(tempfile.gettempdir())
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Temp"


def _state_root(root: Any = None) -> Path:
    """The state folder whose own caches, records and worktrees a sweep may clear."""
    return Path(root or os.environ.get("NEYVIA_UI_STATE_ROOT") or _projects_root() / "Neyvia")


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path: Path, value: Any) -> None:
    from .durability import atomic_write_text
    atomic_write_text(path, json.dumps(value, indent=1))


def saved_settings() -> dict[str, Any] | None:
    """What the person saved, None when nothing was. Raises ValueError when the file is there but cannot be read."""
    path = home_dir() / "settings.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise ValueError(f"the saved clean-up settings cannot be read ({type(error).__name__})") from None
    if not isinstance(saved, dict):
        raise ValueError("the saved clean-up settings cannot be read")
    return saved


def read_settings() -> dict[str, Any]:
    """The PC-wide cleanup settings (Settings > Clean-up writes them), merged over the defaults. A damaged file means
    the person's choice is unknown, perhaps "off" or a folder to keep, so nothing is removed until it is saved again."""
    try:
        saved = saved_settings()
    except ValueError:
        return {**merged({}), "enabled": False}
    return merged(nothing_saved() if saved is None else saved)


def nothing_saved() -> dict[str, Any]:
    """What stands on a PC where nothing was saved yet. One that already cleaned up did so with two names built in that a
    new installation does not have, so they keep protecting there; the first clean-up writes the answer down (_record)."""
    return {"protect": list(EARLIER_PROTECT)} if (home_dir() / "report.json").exists() else {}


def merged(saved: dict[str, Any] | None) -> dict[str, Any]:
    saved = saved if isinstance(saved, dict) else {}
    value = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
    value["keep"] = [str(p) for p in value.get("keep") or [] if isinstance(p, str)][:100]
    value["protect"] = [str(p) for p in value.get("protect") if isinstance(p, str) and p.strip()][:50] \
        if isinstance(value.get("protect"), list) else list(DEFAULT_PROTECT)
    return value


def validate(current: dict[str, Any] | None, patch: Any) -> dict[str, Any]:
    """An owner settings patch for fileCleanup (neyvia_settings.validate calls this)."""
    if not isinstance(patch, dict) or set(patch) - set(DEFAULTS):
        raise ValueError("Unknown clean-up field; known: " + ", ".join(DEFAULTS))
    if "enabled" in patch and not isinstance(patch["enabled"], bool):
        raise ValueError("fileCleanup.enabled must be true or false")
    for key, (low, high) in LIMITS.items():
        if key in patch and (type(patch[key]) is not int or not low <= patch[key] <= high):
            raise ValueError(f"fileCleanup.{key} must be a whole number from {low} to {high}")
    if "protect" in patch:
        protect = patch["protect"]
        if not isinstance(protect, list) or len(protect) > 50 or any(
                not isinstance(p, str) or not 1 <= len(p.strip()) <= 80 for p in protect):
            raise ValueError("fileCleanup.protect is a list of at most 50 name patterns such as my-project-* (1 to 80 characters each)")
    if "keep" in patch:
        keep = patch["keep"]
        if not isinstance(keep, list) or len(keep) > 100 or any(not isinstance(p, str) or not Path(p).is_absolute() for p in keep):
            raise ValueError("fileCleanup.keep is a list of at most 100 absolute folder paths")
    return merged({**merged(current), **patch})


def save_settings(value: dict[str, Any], root: Any = None) -> bool:
    """Write the PC-wide switch. A proof or scratch root's settings never reach it."""
    if root is not None and _disposable(root):
        return False
    _write_json(home_dir() / "settings.json", merged(value))
    return True


def _disposable(root: Any) -> bool:
    try:
        from .ui_command_bus import _disposable as disposable
        return bool(disposable(Path(root)))
    except Exception:  # noqa: BLE001
        return False


def last_report() -> dict[str, Any]:
    """The newest report plus running totals, for Settings and the tools."""
    data = _read_json(home_dir() / "report.json", {})
    return data if isinstance(data, dict) else {}


def disabled_by_env() -> bool:
    return os.environ.get("NEYVIA_FILE_CLEANUP", "").strip().lower() in {"0", "off", "false", "no"}


# --------------------------------------------------------------------------------------------- small helpers
def _norm(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")


def _place(path: str | os.PathLike) -> str:
    """One spelling for one place, to compare folders with what other programs report: a Mac ignores capitals, hands out
    names in either Unicode form and reports a folder behind a link (/tmp, /var) by its real path."""
    if os.name == "nt":
        return _norm(path)
    return _spelled(os.path.realpath(str(path)))


def _spelled(real: str) -> str:
    """``_place`` of a path that is already real, as the system reports a program's folder and open files."""
    if os.name == "nt":
        return _norm(real)
    real = unicodedata.normalize("NFC", real).rstrip("/")
    return real.casefold() if sys.platform == "darwin" else real


def _within(place: str, folder: str) -> bool:
    return place == folder or place.startswith(folder + os.sep)


def _long(path: str) -> str:
    path = os.path.abspath(path)
    if os.name == "nt" and not path.startswith("\\\\?\\"):
        return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
    return path


def _is_link(path: str) -> bool:
    try:
        return os.path.islink(path) or os.path.isjunction(path)
    except OSError:
        return False


def _hidden() -> dict[str, Any]:
    try:
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        return hidden_windows_subprocess_kwargs()
    except Exception:  # noqa: BLE001 - outside the package (plain CLI) the flags are enough
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}


def _git(cwd: str, *args: str, timeout: float = 60, extra: dict[str, str] | None = None, feed: str | None = None) -> tuple[int, str]:
    # Nobody asked for this work, so the project starts nothing in it, not even where it saves a change (git_look). That also
    # keeps a status from taking index.lock from a working chat.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "NEYVIA_"))}
    env.update(extra or {})
    try:
        done = git_look.run(cwd, *args, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout, env=env,
                            **({"stdin": subprocess.DEVNULL} if feed is None else {"input": feed}))
    except (OSError, subprocess.TimeoutExpired) as error:
        return 1, str(error)
    return done.returncode, done.stdout if done.returncode == 0 else (done.stderr or done.stdout)


def measure(path: str, budget: float | None = None) -> dict[str, Any]:
    """Bytes, files and the newest change inside, never following junctions or symlinks; deadline-bounded. ``holds``
    names what keeps the whole folder: "keep" (a .neyvia-keep file) or "repository" (another repository's own .git)
    below its top."""
    if budget is None:
        budget = MEASURE_BUDGET
    began, total, files, newest, holds = time.monotonic(), 0, 0, 0.0, set()
    def found(partial: bool) -> dict[str, Any]:
        return {"bytes": total, "files": files, "newest": newest, "partial": partial, "holds": sorted(holds)}
    try:
        info = os.lstat(path)
    except OSError:
        return found(True)
    newest = info.st_mtime
    if not stat.S_ISDIR(info.st_mode) or _is_link(path):
        total, files = info.st_size, 1
        return found(False)
    top = _long(path)
    stack = [top]
    while stack:
        if time.monotonic() - began > budget:
            return found(True)
        folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.name == ".neyvia-keep":
                            holds.add("keep")
                        elif entry.name == ".git" and folder != top:
                            holds.add("repository")
                        meta = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0) & 1024:
                            continue
                        if stat.S_ISDIR(meta.st_mode):
                            stack.append(entry.path)     # a folder's own date moves when a reader opens a database
                        else:                            # inside (WAL files come and go), so only files count
                            total += meta.st_size
                            files += 1
                            if not entry.name.endswith(READER_SUFFIXES):
                                newest = max(newest, meta.st_mtime)
                    except OSError:
                        return found(True)
        except OSError:
            return found(True)
    return found(False)


def remove_tree(path: str) -> list[str]:
    """Delete a folder bottom-up. Junctions and symlinks are unlinked where they stand and never entered, so a
    worktree's node_modules junction can't empty the shared node_modules. Returns the errors (empty when gone)."""
    errors: list[str] = []
    root = _long(path)
    # Only Windows unlinks a junction or a link to a folder with rmdir; elsewhere every link is a file of its own.
    windows = os.name == "nt"
    if _is_link(path):
        try:
            os.rmdir(root) if windows and os.path.isdir(root) else os.unlink(root)
        except OSError as error:
            errors.append(str(error))
        return errors
    if not os.path.isdir(root):
        try:
            _unlink_file(root)
        except OSError as error:
            errors.append(str(error))
        return errors
    stack: list[tuple[str, bool]] = [(root, False)]
    while stack:
        folder, emptied = stack.pop()
        if emptied:
            try:
                os.rmdir(folder)
            except OSError as error:
                errors.append(str(error))
            continue
        stack.append((folder, True))
        try:
            if not windows and os.lstat(folder).st_mode & stat.S_IRWXU != stat.S_IRWXU:
                os.chmod(folder, stat.S_IRWXU)               # a read-only folder keeps its files there on a Mac
            entries = list(os.scandir(folder))
        except OSError as error:
            errors.append(str(error))
            continue
        for entry in entries:
            try:
                if entry.is_junction() or entry.is_symlink():
                    # rmdir unlinks a directory junction/symlink itself; the target is untouched.
                    os.rmdir(entry.path) if windows and (entry.is_dir() or entry.is_junction()) else os.unlink(entry.path)
                elif entry.is_dir(follow_symlinks=False):
                    stack.append((entry.path, False))
                else:
                    _unlink_file(entry.path)
            except OSError as error:
                errors.append(str(error))
    return errors[:20]


def _unlink_file(path: str) -> None:
    """Delete one file; a read-only file is made writable first. A file in use raises OSError for the caller."""
    try:
        os.unlink(path)
    except PermissionError:
        mode = os.lstat(path).st_mode
        if mode & stat.S_IWRITE:
            raise                                            # in use by another program, not read-only
        os.chmod(path, stat.S_IWRITE)
        os.unlink(path)


def recycle(path: str) -> bool:
    """Send one file or folder to the Recycle Bin (the Trash on a Mac), silently. False when it could not go there."""
    if sys.platform == "darwin":
        bin_folder = Path.home() / ".Trash"
        item = Path(os.path.abspath(path))
        # The Trash cannot be listed without the person's leave, so the name never depends on what is already there.
        name = f"{item.stem} (Neyvia {time.strftime('%Y-%m-%d %H.%M.%S')} {os.urandom(3).hex()}){item.suffix}"
        try:
            bin_folder.mkdir(mode=0o700, exist_ok=True)
            os.rename(item, bin_folder / name)               # refuses another disk: the item then stays where it is
        except OSError:
            return False
        return not os.path.lexists(path)
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    source = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0")   # double-NUL terminated list
    operation = SHFILEOPSTRUCTW(hwnd=None, wFunc=3, pFrom=ctypes.cast(source, wintypes.LPCWSTR), pTo=None,
                                fFlags=0x0004 | 0x0010 | 0x0040 | 0x0400)  # SILENT|NOCONFIRMATION|ALLOWUNDO|NOERRORUI
    try:
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    except OSError:
        return False
    return result == 0 and not operation.fAnyOperationsAborted and not os.path.lexists(path)


# --------------------------------------------------------------------------------------------- what is in use
class Context:
    """One sweep's view of the PC: running programs, chats and pins. What cannot be read counts as in use."""

    def __init__(self, settings: dict[str, Any], chats: Iterable[dict[str, Any]] | None = None, now: float | None = None):
        self.settings = settings
        self.now = now or time.time()
        self.look_again()
        self.keep = {_place(p) for p in settings.get("keep") or []}
        here = Path(__file__).resolve()
        # Started from the top of the disk, the service would hold every folder on a Mac: that is no folder of its own.
        self.runtime_roots = {_place(here.parents[2]), _place(os.getcwd())} - {_place(os.path.abspath(os.sep))}
        self.read_chats: Callable[[], list[dict[str, Any]] | None] | None = None    # how to read the chats anew (sweep)
        self.root: Any = None                              # the state folder whose records ``named`` asks; None asks none
        self._named: tuple[float, dict[str, str] | None, list[str] | None] | None = None
        self.open: tuple[float, list[tuple[int, str]] | None] | None = None     # _open_inside: when, and what was open
        self.made: dict[str, dict[str, Any]] = {}          # made_worktrees: the folders a sweep may take by itself
        self.take_chats(chats)

    def take_chats(self, chats: Iterable[dict[str, Any]] | None) -> None:
        self.chats_known = chats is not None
        self.chats_read = time.monotonic()
        self.chat_activity: dict[str, float] = {}
        self.archived_activity: dict[str, float] = {}
        self.chat_holds: dict[str, str] = {}               # folder -> why its chat keeps it however old it is
        for row in chats or ():
            status = str(row.get("status") or "").lower()
            live, archived = status in LIVE_STATUSES, bool(row.get("archived"))
            words = ("pinned: a pinned chat works here" if row.get("pinned") else
                     "an open chat works here or waits for you" if live else
                     "it couldn't be read whether the chat here still works" if status == "unknown" and not archived else "")
            for cwd in (row.get("cwd"), *(row.get("folders") or ())):
                if not cwd:
                    continue
                key = _place(cwd)
                if words and not self.chat_holds.get(key, "").startswith("pinned"):
                    self.chat_holds[key] = words
                when = self.now if live else float(row.get("updatedEpoch") or 0)
                # An archived chat no longer holds its folder, only the work it left there uncommitted (judge_worktree).
                activity = self.archived_activity if archived and not live else self.chat_activity
                activity[key] = max(activity.get(key, 0.0), when)

    def look_again(self) -> None:
        """Read the running programs anew: a long sweep must not decide on what ran when it began."""
        self.procs, self.looked = _processes(), time.monotonic()

    def look_at_chats_again(self) -> None:
        """The same for the chats: one may have been pinned, or have come back, since the sweep began."""
        if self.read_chats is not None and time.monotonic() - self.chats_read > 5:
            self.take_chats(self.read_chats())

    def protected(self, path: str, branch: str = "") -> str | None:
        """The protect pattern matching any folder name in ``path`` or the branch, else None."""
        names = [part.casefold() for part in re.split(r"[\\/]", os.path.abspath(path)) if part]
        branch = branch.casefold()
        for pattern in self.settings.get("protect") or ():
            wanted = pattern.strip().casefold()
            if any(fnmatch.fnmatchcase(name, wanted) for name in names) or (branch and (
                    fnmatch.fnmatchcase(branch, wanted) or fnmatch.fnmatchcase(branch.rsplit("/", 1)[-1], wanted))):
                return pattern
        return None

    def pinned(self, path: str, *, engine_cache: bool = False) -> bool:
        """Inside a kept folder, or with one inside: removing the folder around it would take the kept one too."""
        key = _place(path)
        # The service starts from the main project. Its own isolated caches are safe
        # to consider below that root, but an explicit pin must always win.
        keep = self.keep if engine_cache else self.keep | self.runtime_roots
        if any(_within(key, k) or not engine_cache and _within(k, key) for k in keep):
            return True
        return os.path.exists(os.path.join(path, ".neyvia-keep"))

    def held(self, path: str, *, inside: bool = True) -> str:
        """Why a chat keeps ``path`` however old it is: one that is pinned, works, waits or cannot be read has its folder at
        or below it. With ``inside`` also what lies in such a folder, but not a worktree of another run kept there, and
        not everything below the home folder because a chat was started in it."""
        parked = re.fullmatch(r"\.(.+)\.cleanup-\d+", os.path.basename(path))         # the chat knows it by its own name
        key, home, why = _place(os.path.join(os.path.dirname(path), parked[1]) if parked else path), _place(Path.home()), ""
        for folder, words in self.chat_holds.items():
            if _within(folder, key) or (inside and _within(key, folder) and not _within(home, folder)
                                        and not {".neyvia-worktrees", "worktrees"} & set(key[len(folder):].split(os.sep))):
                if words.startswith("pinned"):
                    return words
                why = why or words
        return why

    def named(self, path: str) -> str:
        """Why Neyvia's own records or the person's notes keep the folder ``path``: a project somebody added, planned work
        or a note that links to it."""
        if self.root is None:
            return ""
        if self._named is None or time.monotonic() - self._named[0] > 60:
            self._named = (time.monotonic(), _recorded_folders(self.root), _note_texts(self.root))
        _, folders, notes = self._named
        if folders is None:
            return "your projects and planned work couldn't be checked"
        key = _place(path)
        if why := next((words for folder, words in folders.items() if _within(folder, key)), ""):
            return why
        if notes is None:
            return "your notes couldn't be checked for a link to it"
        spelled = {_note_words(form) for form in (key, os.path.abspath(path), os.path.realpath(path))}
        home = _note_words(str(Path.home()))
        spelled |= {"~" + form[len(home):] for form in spelled if form.startswith(home + "/")}
        link = re.compile("(?:" + "|".join(re.escape(form) for form in sorted(spelled)) + r")(?![\w-])")
        return "one of your notes links to it" if any(link.search(text) for text in notes) else ""

    def busy(self, path: str) -> str:
        """Why ``path`` counts as in use, in plain words; empty when no program works in it or names it."""
        if self.procs is None:
            return "the running programs couldn't be checked"
        key = _place(path)
        named = {form.casefold() for form in (key, key.replace("\\", "/"), unicodedata.normalize("NFC", os.path.abspath(path)))}
        for pid, cwd, line in self.procs:
            if cwd and _within(cwd, key) or any(name in line for name in named):
                return f"a program is running inside it (PID {pid})"
        return ""

    def chat_recent(self, path: str, window: float, *, archived: bool = False) -> bool:
        key, activity = _place(path), self.archived_activity if archived else self.chat_activity
        return any(_within(folder, key) and self.now - when < window for folder, when in activity.items())


def _processes() -> list[tuple[int, str, str]] | None:
    """(PID, working folder, command line) of every program that can be read; None when they cannot be listed."""
    try:
        import psutil
        rows = []
        for process in psutil.process_iter():
            try:
                told = []
                for ask in (process.cwd, process.cmdline):
                    try:
                        told.append(ask())
                    except psutil.AccessDenied:
                        told.append(None)
                folder, parts = told[0] or "", [str(part) for part in told[1] or []]
                # ``python serve.py --dir site-review`` names the folder too, seen from where it was started.
                parts += [os.path.normpath(os.path.join(folder, part)) for part in parts[1:40]
                          if folder and len(part) < 1000 and not part.startswith("-") and not os.path.isabs(part)]
                cwd = _spelled(folder) if folder else ""
                line = unicodedata.normalize("NFC", " ".join(parts)).casefold()
            except Exception:  # noqa: BLE001 - a process that went away or is not ours
                continue
            rows.append((process.pid, cwd, line))
        return rows or None
    except Exception:  # noqa: BLE001 - no psutil, or the list itself failed: nothing is known
        return None


# --------------------------------------------------------------------------------------------- finding candidates
def _projects_root() -> Path:
    return Path(os.environ.get("NEYVIA_CLEANUP_PROJECTS") or (Path.home() / "Projects"))


RUN_ENDED = {"completed", "finished", "settled", "stopped", "failed", "merged", "promoted", "rolled_back", "watched", "declined"}


def made_worktrees(root: Any) -> dict[str, dict[str, Any]]:
    """The worktrees Neyvia made, from its own record of each: parallel runs, a chat's workers and the self-improvement
    loop. A record counts only for the folder of that very run inside Neyvia's own container, reached through no link;
    those names hold the run's random id, so nobody else's folder can stand there. ``open``: the run has not ended."""
    from .ui_command_bus import state_root
    root = state_root(_state_root(root))
    made: dict[str, dict[str, Any]] = {}

    def add(folder: Any, container: Path, state: Any) -> None:
        folder = Path(str(folder))
        if folder.parent == container and not any(_is_link(str(p)) for p in (container.parent, container, folder)):
            made[_place(folder)] = {"path": str(folder), "open": str(state) not in RUN_ENDED}
    try:
        runs = [path for path in (root / ".agent_control" / "parallel").iterdir() if re.fullmatch(r"parallel-[a-f0-9]{12}\.json", path.name)]
    except OSError:
        runs = []
    for path in runs:
        run = _read_json(path, {})
        if not isinstance(run, dict) or run.get("id") != path.stem or not run.get("repo"):
            continue
        for lane in [run.get("main"), *(run.get("tracks") or [])]:
            if isinstance(lane, dict) and lane.get("worktree") and lane.get("checkoutReady") is not False:
                add(lane["worktree"], Path(run["repo"]) / ".neyvia-worktrees" / run["id"], run.get("state"))
    for row in _saved_rows(root / ".agent_control" / "ui_commands.sqlite3", "SELECT value FROM state WHERE key LIKE 'chat-work:%'"):
        team = row.get("team")
        if not isinstance(team, dict) or not team.get("repo") or not re.fullmatch(r"[0-9a-f]{8,64}", str(row.get("id") or "")):
            continue
        container = Path(team["repo"]) / ".neyvia-worktrees" / ("cw-" + row["id"][:10])
        for worker in row.get("workers") or []:
            if isinstance(worker, dict) and worker.get("folder"):
                add(worker["folder"], container, row.get("status"))
        if row.get("desk"):
            add(container / "desk", container, row.get("status"))
    try:
        if (root / ".agent_control" / "rsi-loop").is_dir():
            from .rsi_loop import candidates, worktrees_dir
            for candidate in candidates(root, limit=500):
                isolation = candidate.get("isolation") or {}
                if isolation.get("isolated") and Path(str(isolation.get("path"))).name == candidate["id"]:
                    add(isolation["path"], worktrees_dir(root), candidate["state"])
    except Exception:  # noqa: BLE001 - a record that cannot be read proves nothing, so its folders are left alone
        pass
    return made


def _saved_rows(database: Path, query: str) -> list[dict[str, Any]]:
    """JSON rows of a store, read without changing it; none when it cannot be read."""
    import sqlite3
    if not database.is_file():
        return []
    try:
        db = sqlite3.connect(database_address(database.resolve()), uri=True, timeout=10)
        try:
            rows = [json.loads(value) for (value,) in db.execute(query)]
        finally:
            db.close()
    except (sqlite3.Error, ValueError):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _records(root: Any, name: str, query: str) -> list[tuple]:
    """Rows of one of Neyvia's stores, read without changing it; none when there is no such store, an error when it cannot
    be read."""
    import sqlite3
    from .ui_command_bus import state_root
    database = state_root(_state_root(root)) / ".agent_control" / name
    if not database.exists():
        return []
    db = sqlite3.connect(database_address(database.resolve()), uri=True, timeout=10)
    try:
        return db.execute(query).fetchall()
    finally:
        db.close()


def _recorded_folders(root: Any) -> dict[str, str] | None:
    """Folders Neyvia's own records still point at, each with the reason to keep it; None when they cannot be read."""
    found: dict[str, str] = {}

    def note(folder: Any, words: str) -> None:
        if isinstance(folder, str) and folder.strip():
            found.setdefault(_place(folder), words)
    try:
        saved = {key: json.loads(value) for key, value in
                 _records(root, "ui_commands.sqlite3", "SELECT key, value FROM state WHERE key IN ('projects', 'activeProject', 'schedules')")}
        for path, project in (saved.get("projects") or {}).items():
            # Every folder a chat was started in is noted there too, each worker's worktree with it: that alone keeps none.
            if (project or {}).get("added") or (project or {}).get("screenControl"):
                note(project.get("path") or path, "it is one of your projects in the sidebar")
        note(saved.get("activeProject"), "it is the project you have open")
        for row in (saved.get("schedules") or {}).values():
            if row.get("status") == "waiting":
                note((row.get("scope") or {}).get("folder"), "work planned for later runs here")
        for (body,) in _records(root, "nightshift.sqlite3", "SELECT body FROM tasks WHERE status != 'done'"):
            note(json.loads(body).get("folder"), "a Night Shift task that is not done works here")
    except Exception:  # noqa: BLE001 - which folders they name is then unknown, so no worktree goes
        return None
    return found


def _note_words(text: str) -> str:
    """Text and paths in one spelling, to find a folder in a note: capitals, accents, slashes and %20 written either way."""
    from urllib.parse import unquote
    return unicodedata.normalize("NFC", re.sub(r"[\\/]+", "/", unquote(text))).casefold().rstrip("/")


def _note_texts(root: Any) -> list[str] | None:
    """Every note in the notes folder, spelled by ``_note_words``; None when one of them cannot be read."""
    from .neyvia_notes_tools import NOTE_EXT
    from .text_encoding import shown

    def refuse(error: OSError) -> None:
        raise error
    try:
        chosen = _records(root, "ui_commands.sqlite3", "SELECT value FROM state WHERE key = 'notes:folder'")
        chosen = json.loads(chosen[0][0]) if chosen else None                  # as neyvia_notes_tools.notes_folder
        folder = Path(chosen or os.environ.get("NEYVIA_NOTES_DIR") or Path.home() / "Neyvia Notes").expanduser()
        if not folder.exists():
            return None if chosen else []                                      # its disk may only be unplugged
        texts = []
        for base, dirs, files in os.walk(folder, onerror=refuse):
            dirs[:] = [name for name in dirs if not name.startswith(".") and name != "node_modules"]
            for name in files:
                path = Path(base, name)
                if name.startswith((".", "~")) or path.suffix.lower() not in NOTE_EXT:
                    continue
                if path.stat().st_size > NOTE_MAX_BYTES:
                    return None
                texts.append(_note_words(shown(path.read_bytes())))
        return texts
    except Exception:  # noqa: BLE001 - which folders the notes name is then unknown, so no worktree goes
        return None


def _parked() -> dict[str, str]:
    """Folders an earlier sweep had renamed for removal and did not finish, by its own note of each."""
    noted = _read_json(home_dir() / "parked.json", {})
    return {str(k): str(v) for k, v in noted.items()} if isinstance(noted, dict) else {}


def _note_parked(path: str, keep: bool) -> None:
    noted = {key: folder for key, folder in _parked().items() if os.path.lexists(folder)}
    if keep:
        noted[_norm(path)] = path
    else:
        noted.pop(_norm(path), None)
    _write_json(home_dir() / "parked.json", noted)


def _unpark(parked: str, path: str) -> str:
    """Give a folder its own name back; the words to add when that failed. Either way no later sweep may take it."""
    _note_parked(parked, False)
    try:
        os.rename(parked, path)
        return ""
    except OSError as error:
        return f"; it could not get its name back ({type(error).__name__}) and is now {parked}"


def _folders_in(place: Path) -> list[Path]:
    """The folders directly in ``place``, links left out; none when it is not there or may not be read."""
    try:
        return [p for p in place.iterdir() if os.path.isdir(p) and not _is_link(str(p))]
    except OSError:
        return []


def _worktree_folders() -> list[str]:
    """Folders that look like worktrees somebody made, for the preview's list: every registered linked worktree of the
    repositories under ~/Projects, plus folders with a ``.git`` file and the .claude/.codex worktree folders."""
    seen: dict[str, str] = {}
    places: list[Path] = []
    mains = []
    for child in _folders_in(_projects_root()):
        git = child / ".git"
        if PARKED_MARK in child.name and child.name.startswith("."):
            places.append(child)
        elif os.path.isfile(git):
            places.append(child)
        elif os.path.isdir(git):
            mains.append(child)
            for nested in (child / ".claude" / "worktrees", child / ".codex" / "worktrees"):
                places.extend(_folders_in(nested))
        else:
            # A group folder (nx40, nx48) of worktrees.
            places.extend(p for p in _folders_in(child) if os.path.isfile(p / ".git"))
    codex = Path(os.environ.get("NEYVIA_CLEANUP_CODEX") or Path.home() / ".codex" / "worktrees")
    for group in _folders_in(codex):
        places.extend(_folders_in(group))
    for main in mains:
        code, out = _git(str(main), "worktree", "list", "--porcelain")
        if code == 0:
            for line in out.splitlines():
                if line.startswith("worktree "):
                    path = Path(line[9:])
                    if _norm(path) != _norm(main):
                        places.append(path)
    for place in places:
        seen.setdefault(_norm(place), str(place))
    return list(seen.values())


def _gitdir(folder: str) -> Path | None:
    try:
        from .project_privacy import read_plain
        text = read_plain(Path(folder) / ".git", follow=True).decode("utf-8", "replace").strip()
    except OSError:
        return None
    if not text.startswith("gitdir:"):
        return None
    path = Path(text[7:].strip())
    return path if path.is_absolute() else (Path(folder) / path).resolve()


def _linked(folder: str, gitdir: Path) -> bool:
    """Whether git's own note says ``folder`` is this linked worktree. A checkout whose .git file only points at a
    folder elsewhere (``git init --separate-git-dir``), a submodule and a copied or moved worktree are not."""
    try:
        back = Path((gitdir / "gitdir").read_text(encoding="utf-8", errors="replace").strip())
    except OSError:
        return False
    back, pointer = back if back.is_absolute() else gitdir / back, Path(folder) / ".git"
    try:
        same = _place(back) == _place(pointer) or os.path.samefile(back, pointer)    # on Windows a folder can be a link too
    except OSError:
        same = False
    return same and gitdir.parent.name == "worktrees"


def _head_branch(gitdir: Path | None) -> str:
    """The branch a worktree has checked out, read from its HEAD file (no git call)."""
    try:
        head = (gitdir / "HEAD").read_text(encoding="utf-8", errors="replace").strip() if gitdir else ""
    except OSError:
        return ""
    return head[16:] if head.startswith("ref: refs/heads/") else ""


def open_file_holders(folder: str, ignored: Iterable[str] = (), ctx: Context | None = None) -> tuple[list[int] | None, str]:
    """PIDs holding a file inside ``folder`` open, asked of the Windows Restart Manager (psutil's open_files
    crashes Python on this PC). It checks the files a program can plausibly keep open: everything git ignores
    plus databases, logs, locks and weights anywhere. On a Mac macOS itself answers (mac_open_files), on Linux
    ``lsof``, for every open file and working folder. (None, reason) when the check could not be done."""
    if os.name != "nt":
        return _open_inside(folder, ctx)
    files: list[str] = []
    roots = [os.path.join(folder, *p.rstrip("/").split("/")) for p in ignored]
    def add_tree(top: str, everything: bool) -> bool:
        if os.path.isfile(top):
            files.append(top)
            return len(files) <= OPEN_CHECK_MAX_FILES
        for current, dirs, names in os.walk(top):
            dirs[:] = [d for d in dirs if d != ".git" and not _is_link(os.path.join(current, d))]
            files.extend(os.path.join(current, n) for n in names if everything or n.casefold().endswith(HELD_SUFFIXES))
            if len(files) > OPEN_CHECK_MAX_FILES:
                return False
        return True
    for root in roots:
        # An ignored file is checked itself; inside an ignored folder only files a program keeps open (databases,
        # logs, weights) are, so a big .agent_control tree stays checkable. The rename probe covers the rest.
        if not _is_link(root) and not add_tree(root, False):
            return None, "too many files to check for open handles"
    if not add_tree(folder, False):
        return None, "too many files to check for open handles"
    files = list(dict.fromkeys(files))
    if not files:
        return [], ""
    try:
        return _restart_manager(files), ""
    except OSError as error:
        return None, f"couldn't check for open files ({error})"


def _open_places() -> list[tuple[int, str]] | None:
    """(PID, place) of every open file, program file and working folder of this person's programs, from one look at
    everything (about a second, whatever the folder's size); None when that could not be done."""
    if sys.platform == "darwin":
        from .mac_open_files import open_places
        found = open_places()
        return None if found is None else [(pid, _spelled(path)) for pid, path in found]
    tool = shutil.which("lsof") or next((p for p in ("/usr/sbin/lsof", "/usr/bin/lsof") if os.path.isfile(p)), None)
    if tool is None:
        return None
    try:
        done = subprocess.run([tool, "-w", "-n", "-P", "-F0pn"], capture_output=True, timeout=120, stdin=subprocess.DEVNULL,
                              env={**os.environ, "LC_ALL": "en_US.UTF-8"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    pid, seen, places = 0, set(), []
    for field in re.split(rb"[\0\n]+", done.stdout):
        if field[:1] == b"p" and field[1:].isdigit():
            pid = int(field[1:])
            seen.add(pid)
        elif field[:2] == b"n/":
            # Without a UTF-8 locale it writes an accented letter as \xc3\xa9.
            name = re.sub(rb"\\x([0-9a-f]{2})", lambda found: bytes([int(found[1], 16)]), field[1:])
            places.append((pid, _spelled(name.decode("utf-8", "replace"))))
    # Its exit code says little; that it saw this very program says it could look.
    return places if os.getpid() in seen else None


def _open_inside(path: str, ctx: Context | None = None) -> tuple[list[int] | None, str]:
    """PIDs holding something open at or under ``path``; (None, reason) when that could not be checked. With ``ctx`` one
    look serves every folder judged within a minute; the last check before a removal (``_remove``) always looks anew."""
    if ctx is None:
        places = _open_places()
    else:
        if ctx.open is None or time.monotonic() - ctx.open[0] > 60:
            places = _open_places()
            ctx.open = (time.monotonic(), places)
        places = ctx.open[1]
    key = _place(path)
    if places is None:
        return None, "open files couldn't be checked"
    return sorted({pid for pid, place in places if _within(place, key)}), ""


def _restart_manager(paths: list[str]) -> list[int]:
    import ctypes
    from ctypes import wintypes

    class RM_UNIQUE_PROCESS(ctypes.Structure):
        _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", wintypes.FILETIME)]

    class RM_PROCESS_INFO(ctypes.Structure):
        _fields_ = [("Process", RM_UNIQUE_PROCESS), ("strAppName", wintypes.WCHAR * 256),
                    ("strServiceShortName", wintypes.WCHAR * 64), ("ApplicationType", ctypes.c_int),
                    ("AppStatus", wintypes.ULONG), ("TSSessionId", wintypes.DWORD), ("bRestartable", wintypes.BOOL)]

    manager = ctypes.WinDLL("rstrtmgr")
    session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
    code = manager.RmStartSession(ctypes.byref(session), 0, key)
    if code:
        raise OSError(f"Restart Manager error {code}")
    try:
        for start in range(0, len(paths), 500):
            chunk = paths[start:start + 500]
            code = manager.RmRegisterResources(session, len(chunk), (wintypes.LPCWSTR * len(chunk))(*chunk), 0, None, 0, None)
            if code:
                raise OSError(f"Restart Manager error {code}")
        needed, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD(0)
        code = manager.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
        if code == 0:
            return []
        if code != 234:                                    # ERROR_MORE_DATA: there are holders
            raise OSError(f"Restart Manager error {code}")
        infos = (RM_PROCESS_INFO * needed.value)()
        count = wintypes.UINT(needed.value)
        code = manager.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), infos, ctypes.byref(reasons))
        if code:
            raise OSError(f"Restart Manager error {code}")
        return sorted({int(infos[i].Process.dwProcessId) for i in range(count.value)})
    finally:
        manager.RmEndSession(session)


def _only_neyvia_state(folder: str) -> bool:
    try:
        names = {entry.name for entry in os.scandir(folder)}
    except OSError:
        return False
    return bool(names) and names <= NEYVIA_STATE or not names


def _ignored_ok(folder: str, path: str) -> bool:
    """Whether an ignored item in ``folder`` comes back by itself: a cache, or build output with what builds it beside
    it and no finished release inside."""
    parts = [p for p in re.split(r"[\\/]", path.rstrip("/\\")) if p]
    for depth, part in enumerate(parts):
        if part in THROWAWAY_NAMES or part.endswith(THROWAWAY_SUFFIXES):
            return True
        if part in OUTPUTS:
            place = os.path.join(folder, *parts[:depth + 1])
            return _is_link(place) or _rebuilds(place)       # a link goes, what it points at stays
    return False


def _rebuilds(place: str) -> bool:
    name, beside = os.path.basename(place), os.path.dirname(place)
    # A compiler's own folders are full of programs; in dist one is the finished thing (Info.plist: inside every Mac app).
    finished = RELEASE_SUFFIXES + ((".exe", ".jar", ".war", ".iso", ".run", ".snap", "info.plist") if name == "dist" else ())
    try:
        there = os.listdir(beside)
    except OSError:
        return False
    if not any(os.path.isfile(os.path.join(beside, mark)) if "/" in mark else fnmatch.filter(there, mark) for mark in OUTPUTS[name]):
        return False
    return name not in RELEASE_IN or not _holds_file(place, lambda file: file.casefold().endswith(finished))


def _holds_file(top: str, wanted: Callable[[str], bool]) -> str:
    """The first file at or under ``top`` whose name is ``wanted``; what cannot be read counts as one."""
    if not os.path.isdir(top) or _is_link(top):
        return top if wanted(os.path.basename(top)) else ""
    unread: list[str] = []
    for current, dirs, names in os.walk(_long(top), onerror=lambda error: unread.append(str(error.filename))):
        if unread:
            break
        for name in names:
            if wanted(name):
                return os.path.join(current, name)
    return unread[0] if unread else ""


def _free_name(name: str, taken: Callable[[str], bool]) -> str:
    """``name``, or the first of name-2, name-3 ... that nothing uses: two worktrees called "main" can go on one day."""
    number, chosen = 1, name
    while taken(chosen):
        number += 1
        chosen = f"{name}-{number}"
    return chosen


def _aside_for(folder: str, now: float) -> str:
    """A fresh folder under salvage/ for what is kept of ``folder``."""
    base = home_dir() / "salvage"
    name = f"{re.sub(r'[^A-Za-z0-9._-]+', '-', os.path.basename(folder))}-{time.strftime('%Y%m%d', time.localtime(now))}"
    return str(base / _free_name(name, lambda each: os.path.lexists(base / each)))


def _git_activity(gitdir: Path, folder: str) -> float:
    newest = 0.0
    # HEAD and index move when a chat checks out, stages or commits; the reflog does not count (a branch
    # clean-up elsewhere rewrites every worktree's logs/HEAD), nor do reads.
    for path in (gitdir / "HEAD", gitdir / "index", Path(folder)):
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            pass
    return newest


def judge_worktree(folder: str, ctx: Context) -> dict[str, Any]:
    """remove / keep for one worktree folder, with the reason in plain words."""
    row = _judged(folder, ctx)
    if row["verdict"] == "remove" and (why := ctx.named(folder)):
        return {"kind": row["kind"], "path": folder, "verdict": "keep", "reason": why}
    return row


def _judged(folder: str, ctx: Context) -> dict[str, Any]:
    row: dict[str, Any] = {"kind": "worktree", "path": folder}
    idle_window = ctx.settings["worktreeIdleHours"] * 3600
    pattern = ctx.protected(folder, _head_branch(_gitdir(folder)))
    if pattern:
        return {**row, "verdict": "keep", "reason": f"Protected: {pattern}"}
    if ctx.pinned(folder):
        return {**row, "verdict": "keep", "reason": "pinned"}
    if why := ctx.held(folder):
        return {**row, "verdict": "keep", "reason": why}
    if re.fullmatch(r"\..+\.cleanup-\d+", os.path.basename(folder)):
        if busy := ctx.busy(folder):
            return {**row, "kind": "leftover", "verdict": "keep", "reason": busy}
        return {**row, "kind": "leftover", "verdict": "remove", "reason": "an earlier clean-up started removing it"}
    gitdir = _gitdir(folder)
    if gitdir is None or not gitdir.exists():
        if _only_neyvia_state(folder):
            if busy := ctx.busy(folder):
                return {**row, "kind": "leftover", "verdict": "keep", "reason": busy}
            if not ctx.chats_known or ctx.chat_recent(folder, idle_window):
                return {**row, "kind": "leftover", "verdict": "keep",
                        "reason": "an open chat worked here recently" if ctx.chats_known else "the open chats couldn't be checked"}
            row = {**row, "kind": "leftover", "verdict": "remove",
                   "reason": "git already let go of this folder; only Neyvia's own working state is left"}
            # Chat histories are memory, and .neyvia can hold the only copy of an experiment's results.
            keep = [part for part in (".agent_control/continuity/", ".neyvia/") if os.path.isdir(os.path.join(folder, *part.rstrip("/").split("/")))]
            if keep:
                aside = _aside_for(folder, ctx.now)
                row.update(salvage=keep, salvageTo=aside)
                row["reason"] += f"; its chat history and results are set aside in {aside}"
            return row
        return {**row, "verdict": "keep", "reason": "git no longer knows this folder, so its changes can't be checked"}
    if not _linked(folder, gitdir):
        return {**row, "verdict": "keep", "reason": "a repository of its own, not a worktree"}
    if (gitdir / "locked").exists():
        return {**row, "verdict": "keep", "reason": "locked in git"}
    if any((gitdir / name).exists() for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply", "sequencer")):
        return {**row, "verdict": "keep", "reason": "a merge, rebase or bisect is half done here"}
    if (gitdir / "modules").exists():
        return {**row, "verdict": "keep", "reason": "another repository inside it (a submodule) can hold work of its own"}
    if busy := ctx.busy(folder):
        return {**row, "verdict": "keep", "reason": busy}
    idle = ctx.now - _git_activity(gitdir, folder)
    if idle < idle_window:
        return {**row, "verdict": "keep", "reason": f"used {idle / 3600:.1f} h ago", "idleHours": round(idle / 3600, 1)}
    # Git metadata is not enough: a training run or a chat's own history writes files without touching git.
    # The newest file anywhere inside (junctions not followed) has to be idle too.
    tree = measure(folder, MEASURE_BUDGET * 2)
    if tree["partial"]:
        return {**row, "verdict": "keep", "reason": "too big to check in time; next sweep tries again"}
    idle = ctx.now - max(tree["newest"], _git_activity(gitdir, folder))
    if idle < idle_window:
        return {**row, "verdict": "keep", "reason": f"a file inside changed {idle / 3600:.1f} h ago",
                "idleHours": round(idle / 3600, 1)}
    if "keep" in tree["holds"]:
        return {**row, "verdict": "keep", "reason": "pinned"}
    if "repository" in tree["holds"]:
        return {**row, "verdict": "keep", "reason": "another repository inside it can hold work of its own"}
    if not ctx.chats_known:
        return {**row, "verdict": "keep", "reason": "the open chats couldn't be checked"}
    if ctx.chat_recent(folder, idle_window):
        return {**row, "verdict": "keep", "reason": "an open chat worked here recently"}
    # -z: without it git writes an accented file name in quotes and escapes, and the file is then never found again.
    code, status = _git(folder, "status", "--porcelain=v1", "-z", "--no-renames", "--ignored=matching", "--untracked-files=normal")
    if code != 0:
        return {**row, "verdict": "keep", "reason": "git status failed: " + status.strip()[:160]}
    changed = [line for line in status.split("\0") if line and not line.startswith("!! ")]
    ignored = [line[3:] for line in status.split("\0") if line.startswith("!! ")]
    row["idleHours"] = round(idle / 3600, 1)
    old = idle >= ctx.settings["oldDays"] * 86400
    if (ctx.made.get(_place(folder)) or {}).get("open"):     # however old: it can be waiting for the person
        return {**row, "verdict": "keep", "reason": "its run has not ended"}
    code, listed = _git(folder, "ls-files", "-v", "-z")
    if code != 0:
        return {**row, "verdict": "keep", "reason": "git could not list its files"}
    # Told to overlook a file (assume-unchanged, or skip-worktree with the file there), git reports no change in it.
    unseen = [line[2:] for line in listed.split("\0") if line[:1].islower() or line[:1] == "S" and os.path.lexists(os.path.join(folder, line[2:]))]
    if unseen:
        return {**row, "verdict": "keep", "reason": "git was told to overlook changes here: " + ", ".join(unseen[:3])}
    if filtered := _past_filter(folder, [line[3:] for line in changed]):
        return {**row, "verdict": "keep", "reason": f"a git filter of the project decides what git keeps of {filtered}, and it is not run here"}
    if changed and not old:
        return {**row, "verdict": "keep", "reason": f"{len(changed)} uncommitted change{'s' if len(changed) != 1 else ''}",
                "changes": changed[:5]}
    if changed and ctx.chat_recent(folder, idle_window, archived=True):
        # Putting a chat away never decides about work it has not committed: the folder waits as if the chat were open.
        return {**row, "verdict": "keep", "reason": "a chat archived recently left uncommitted changes here", "changes": changed[:5]}
    if any(line[0] not in " ?" and line[1] != " " for line in changed):
        return {**row, "verdict": "keep", "reason": "files that were staged and then changed again: one copy can't hold both"}
    odd = [path for path in ignored if not _ignored_ok(folder, path)]
    if odd and not old:
        return {**row, "verdict": "keep", "reason": "ignored files that may matter: " + ", ".join(odd[:3])}
    # Old work: every ignored file that may matter is set aside first ("take what's good, delete what's bad").
    salvage = list(odd)
    # Chat histories (.agent_control/continuity) are memory, not cache: they are set aside too.
    for path in ignored:
        parts = path.rstrip("/").split("/")
        if ".agent_control" in parts:
            history = "/".join(parts[:parts.index(".agent_control") + 1]) + "/continuity/"
            if history not in salvage and os.path.isdir(os.path.join(folder, *history.rstrip("/").split("/"))):
                salvage.append(history)
    salvage = [path for path in salvage if not any(path != other and path.startswith(other.rstrip("/") + "/") for other in salvage)]
    # Sign-in and key files are not copied to a second place, so the worktree with them stays (24 Dec: they used to go
    # with the folder, without a word, even as the only copy).
    for path in salvage:
        if secret := _holds_file(os.path.join(folder, *path.rstrip("/").split("/")), SECRET_NAME.search):
            return {**row, "verdict": "keep", "reason": f"holds a sign-in or key file that would be lost: {os.path.basename(secret)}"}
    if salvage:
        size = sum(measure(os.path.join(folder, *p.rstrip("/").split("/")), MEASURE_BUDGET)["bytes"] for p in salvage)
        if size > SALVAGE_MAX_BYTES:
            return {**row, "verdict": "keep", "reason": f"old, but its ignored files that may matter are too big to set aside ({size // MB} MB): " + ", ".join(salvage[:3])}
        row["salvage"], row["salvageBytes"] = salvage, size
    # A running program may hold a file open without its working folder or command line pointing here (3 Dec:
    # a worktree lost everything but a chat history database a Python process had open).
    holders, why = open_file_holders(folder, ignored, ctx)
    if holders is None:
        return {**row, "verdict": "keep", "reason": why}
    if holders:
        return {**row, "verdict": "keep", "reason": f"a program has a file open inside (PID {holders[0]})"}
    code, head = _git(folder, "rev-parse", "HEAD")
    if code != 0:
        return {**row, "verdict": "keep", "reason": "no commit to check"}
    head = head.strip()
    code, branch = _git(folder, "symbolic-ref", "-q", "HEAD")
    own = branch.strip() if code == 0 else ""
    code, refs = _git(folder, "for-each-ref", "--contains", head, "--format=%(refname)", timeout=120)
    if code != 0:
        return {**row, "verdict": "keep", "reason": "couldn't check where its commits are"}
    others = [ref for ref in refs.split() if ref != own and not ref.endswith("/HEAD") and not ref.startswith(("refs/stash", "refs/neyvia-cleanup/"))]
    if not others and not old:
        return {**row, "verdict": "keep", "reason": "has commits that are on no other branch (not merged or pushed)"}
    if not changed and (partial := _held_back(folder)):
        return {**row, "verdict": "keep", "reason": f"a git filter leaves out part of {partial}, so git does not have all of it"}
    code, common = _git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    main = Path(common.strip()) if code == 0 and common.strip() else gitdir.parent.parent
    main = main.parent if main.name == ".git" else main     # git runs in a bare or separate repository folder too
    branch_name = own.removeprefix("refs/heads/") or head[:12]
    if salvage:
        aside = _aside_for(folder, ctx.now)
        row["salvageTo"] = aside
        row["note"] = f"; {len(salvage)} ignored item{'s' if len(salvage) != 1 else ''} ({row['salvageBytes'] // MB} MB) set aside in {aside}"
    if changed or not others:
        days = idle / 86400
        what = (f"{len(changed)} uncommitted change{'s' if len(changed) != 1 else ''}" if changed else "") + \
               (" and " if changed and not others else "") + ("commits only on its own branch" if not others else "")
        ref = _free_name(f"refs/neyvia-cleanup/{re.sub(r'[^A-Za-z0-9._-]+', '-', os.path.basename(folder))}-{time.strftime('%Y%m%d', time.localtime(ctx.now))}",
                         lambda each: _git(folder, "rev-parse", "-q", "--verify", each)[0] == 0)
        # A detached HEAD with commits on no ref would be left to git's garbage collector: pin it under a ref too.
        pin = not changed and not others and not own
        saved = changed or pin
        return {**row, "verdict": "remove", "old": True, "snapshot": bool(changed), "pin": pin, "branch": branch_name,
                "commit": head, "main": str(main), "ref": ref if saved else "",
                "reason": f"untouched {days:.0f} days; {what} " + ("saved to " + ref if saved else f"kept on branch {branch_name}") + row.get("note", ""),
                "restore": f"git -C \"{main}\" worktree add \"{folder}\" " + (ref if saved else branch_name)}
    return {**row, "verdict": "remove", "reason": f"clean, idle {idle / 3600:.0f} h, its work is on {others[0].removeprefix('refs/')}" + row.get("note", ""),
            "branch": branch_name, "commit": head, "main": str(main),
            "restore": f"git -C \"{main}\" worktree add \"{folder}\" {branch_name}"}


def _past_filter(folder: str, names: list[str], extra: dict[str, str] | None = None) -> str:
    """The first of these changed files that belongs through a filter only the project names. Nobody asked for this work, so
    that filter does not run (git_look); saved without it, the file could end up in git unencrypted. LFS keeps every byte."""
    off = git_look.filters_off(folder) - {"lfs"} if names else set()
    if not off:
        return ""
    code, told = _git(folder, "check-attr", "-z", "--stdin", "filter", extra=extra, feed="".join(name + "\0" for name in names))
    fields = told.split("\0")
    return names[0] if code != 0 else next((name for name, value in zip(fields[0::3], fields[2::3]) if value in off), "")


def _held_back(folder: str, extra: dict[str, str] | None = None) -> str:
    """The first file of which git, by a filter of the project's, keeps something else than what is in the folder (nbstripout
    drops a notebook's results). Git reports such a file as unchanged or saved, so only its bytes tell. Empty when none;
    LFS keeps every byte."""
    code, listed = _git(folder, "ls-files", "-s", "-z", extra=extra)
    if code != 0:
        return "(git could not list its files)"
    kept = {name: about.split()[1] for about, _, name in (line.partition("\t") for line in listed.split("\0") if line)}
    code, told = _git(folder, "check-attr", "-z", "--stdin", "filter", extra=extra, feed="".join(name + "\0" for name in kept)) if kept else (0, "")
    if code != 0:
        return "(git could not tell which filters it uses)"
    fields = told.split("\0")
    names = [name for name, value in zip(fields[0::3], fields[2::3]) if value not in ("unspecified", "unset", "lfs")
             and os.path.isfile(os.path.join(folder, name)) and not _is_link(os.path.join(folder, name))]
    if not names:
        return ""
    code, hashes = _git(folder, "hash-object", "--no-filters", "--stdin-paths", timeout=600, feed="".join(name + "\n" for name in names))
    found = hashes.split()
    if code != 0 or len(found) != len(names):
        return names[0]
    return next((name for name, blob in zip(names, found) if kept.get(name) != blob), "")


def set_aside(folder: str, relatives: list[str], target: str) -> int:
    """Copy ignored files that may matter out of ``folder`` into ``target`` (same relative paths; links are copied as
    links), and prove every byte arrived. Raises OSError otherwise. Returns the bytes copied."""
    copied = 0
    for relative in relatives:
        parts = relative.rstrip("/").split("/")
        source, dest = os.path.join(folder, *parts), os.path.join(target, *parts)
        if not os.path.lexists(source):
            raise OSError(f"{relative} could not be found")
        if _holds_file(source, SECRET_NAME.search):
            raise OSError(f"{relative} holds a sign-in or key file")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.isdir(source) and not _is_link(source):
            # A Windows junction would be copied as all that is behind it: left out here, it is missed below.
            shutil.copytree(_long(source), _long(dest), symlinks=True,
                            ignore=lambda where, names: [n for n in names if os.path.isjunction(os.path.join(where, n))])
        else:
            shutil.copy2(_long(source), _long(dest), follow_symlinks=False)
        copied += _same_copy(source, dest, relative)
    return copied


def _same_copy(source: str, dest: str, name: str) -> int:
    """The bytes in ``dest`` once it is proved to hold everything ``source`` does; OSError when anything differs."""
    source, dest = _long(source), _long(dest)
    if _is_link(source):
        if not _is_link(dest) or os.readlink(source) != os.readlink(dest):
            raise OSError(f"copy of {name} is incomplete")
        return 0
    if os.path.isdir(source):
        there = sorted(os.listdir(source))
        if there != sorted(os.listdir(dest)):
            raise OSError(f"copy of {name} is incomplete")
        return sum(_same_copy(os.path.join(source, each), os.path.join(dest, each), name) for each in there)
    if not filecmp.cmp(source, dest, shallow=False):
        raise OSError(f"copy of {name} is incomplete")
    return os.path.getsize(dest)


def snapshot(folder: str, ref: str) -> str:
    """Save every uncommitted change in ``folder`` (edits, deletions, new files git doesn't ignore) as one commit
    on top of HEAD under ``ref``, through a private index so the worktree's own index is untouched. Raises
    RuntimeError unless the saved commit provably holds the whole working tree. ``ref`` is never overwritten."""
    gitdir = _gitdir(folder)
    if gitdir is None:
        raise RuntimeError("not a worktree")
    code, untracked = _git(folder, "ls-files", "--others", "--exclude-standard", "-z")
    if code != 0:
        raise RuntimeError("couldn't list new files")
    total = 0
    for name in filter(None, untracked.split("\0")):
        try:
            total += os.lstat(os.path.join(folder, name)).st_size
        except OSError:
            pass
    if total > SNAPSHOT_MAX_UNTRACKED:
        raise RuntimeError(f"its new files are too big to save in git ({total // MB} MB)")
    index = str(gitdir / "neyvia-cleanup.index")
    extra = {"GIT_INDEX_FILE": index}
    who = {"GIT_AUTHOR_NAME": "Neyvia clean-up", "GIT_AUTHOR_EMAIL": "cleanup@neyvia.local",
           "GIT_COMMITTER_NAME": "Neyvia clean-up", "GIT_COMMITTER_EMAIL": "cleanup@neyvia.local"}
    try:
        # Start from a copy of the worktree's own index: it keeps sparse-checkout (skip-worktree) entries and
        # staged work; a fresh read-tree would make every file outside a sparse checkout look deleted.
        steps = [("add", "--sparse", "-A", "--", ".")]    # --sparse: new files outside a sparse checkout count too
        if (gitdir / "index").is_file():
            shutil.copyfile(gitdir / "index", index)
        else:
            steps.insert(0, ("read-tree", "HEAD"))
        for args in steps:
            code, out = _git(folder, *args, timeout=600, extra=extra)
            if code != 0:
                raise RuntimeError(f"git {args[0]} failed: {out.strip()[:120]}")
        code, tree = _git(folder, "write-tree", extra=extra)
        if code != 0:
            raise RuntimeError("git write-tree failed")
        # A repository inside the folder is saved as nothing but the number of its last commit (mode 160000).
        code, held = _git(folder, "ls-tree", "-r", "-z", tree.strip())
        if code != 0 or any(line.startswith("160000 ") for line in held.split("\0")):
            raise RuntimeError("another repository inside it can't be saved with it")
        code, staged = _git(folder, "diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD", extra=extra)
        if code != 0:
            raise RuntimeError("git couldn't list what was saved")
        if partial := _past_filter(folder, [name for name in staged.split("\0") if name], extra) or _held_back(folder, extra):
            raise RuntimeError(f"a git filter leaves out part of {partial}")
        # Proof before anything is removed: with the saved tree as the index, nothing differs and nothing is new.
        code_diff, _ = _git(folder, "diff", "--quiet", extra=extra, timeout=600)
        code_new, new = _git(folder, "ls-files", "--others", "--exclude-standard", extra=extra)
        if code_diff != 0 or code_new != 0 or new.strip():
            raise RuntimeError("the saved copy doesn't match the folder")
        message = f"Neyvia clean-up: uncommitted work of {folder} on {time.strftime('%Y-%m-%d %H:%M')}"
        code, commit = _git(folder, "commit-tree", tree.strip(), "-p", "HEAD", "-m", message, extra=who)
        if code != 0:
            raise RuntimeError("git commit-tree failed")
        commit = commit.strip()
        code, out = _git(folder, "update-ref", ref, commit, "")  # "": only while nothing has that name yet
        if code != 0:
            raise RuntimeError("git update-ref failed: " + out.strip()[:120])
        code, back = _git(folder, "rev-parse", ref)
        if code != 0 or back.strip() != commit:
            raise RuntimeError("the saved commit can't be read back")
        return commit
    finally:
        try:
            os.unlink(index)
        except OSError:
            pass


def _rebuildable(folder: str, relative: str) -> bool:
    """Build output that provably comes back: git ignores it and tracks nothing in it, and ``_ignored_ok``."""
    path = os.path.join(folder, *relative.split("/"))
    if not os.path.isdir(path) or _is_link(path) or not _ignored_ok(folder, relative):
        return False                                       # a link to the shared node_modules is not a copy
    code, tracked = _git(folder, "ls-files", "--", relative)
    return code == 0 and not tracked.strip() and _git(folder, "check-ignore", "-q", "--", relative)[0] == 0


def _build_rows(folder: str, ctx: Context) -> list[dict[str, Any]]:
    """Regenerable build output inside a worktree of Neyvia's that has to stay, once it has been idle long enough."""
    gitdir = _gitdir(folder)
    if gitdir is None or not gitdir.exists() or not _linked(folder, gitdir) or ctx.pinned(folder) or ctx.held(folder) \
            or ctx.busy(folder) \
            or ctx.protected(folder, _head_branch(gitdir)):
        return []
    window = ctx.settings["buildIdleDays"] * 86400
    if ctx.now - _git_activity(gitdir, folder) < window or not ctx.chats_known or ctx.chat_recent(folder, window) \
            or (ctx.made.get(_place(folder)) or {}).get("open"):
        return []
    found = [relative for relative in BUILD_DIRS if _rebuildable(folder, relative)]
    if found:
        # Whoever edits a file here works with this node_modules, though nothing in it or in git changes.
        tree = measure(folder, MEASURE_BUDGET * 2)
        if tree["partial"] or ctx.now - tree["newest"] < window:
            return []
    return [{"kind": "build", "path": os.path.join(folder, *relative.split("/")), "window": window,
             "reason": f"{relative} rebuilds; the worktree around it is idle and kept"} for relative in found]


def _old_project_rows(ctx: Context) -> list[dict[str, Any]]:
    """For the preview's list: build output in git repositories under ~/Projects nobody touched for ``oldDays``. A
    folder that is not a repository is left out: nothing there says its "target" is not somebody's documents. So is a
    repository with linked worktrees: their node_modules links may point at its node_modules."""
    rows: list[dict[str, Any]] = []
    window = ctx.settings["oldDays"] * 86400
    for child in _folders_in(_projects_root()):
        folder = str(child)
        if not os.path.isdir(child / ".git") or child.name.startswith(".") or ctx.protected(folder) or ctx.pinned(folder) \
                or ctx.held(folder):
            continue
        code, listed = _git(folder, "worktree", "list", "--porcelain")
        if code != 0 or listed.count("\nworktree ") > 0:
            continue
        found = [rel for rel in BUILD_DIRS if _rebuildable(folder, rel)]
        if not found:
            continue
        tree = measure(folder, MEASURE_BUDGET * 2)
        if tree["partial"] or ctx.now - tree["newest"] < window or ctx.busy(folder):
            continue
        rows += [{"kind": "build", "path": os.path.join(folder, *rel.split("/")), "verdict": "remove",
                  "reason": f"{child.name} untouched {(ctx.now - tree['newest']) / 86400:.0f} days; {rel} rebuilds"} for rel in found]
    return rows


def _scratchpad_rows(ctx: Context) -> list[dict[str, Any]]:
    base = _temp_base() / "claude"
    rows = []
    window = ctx.settings["tempDays"] * 86400
    try:
        groups = [p for p in base.iterdir() if p.is_dir() and not _is_link(str(p))]
    except OSError:
        return rows
    for group in groups:
        try:
            sessions = [p for p in group.iterdir() if not _is_link(str(p))]
        except OSError:
            continue
        if not sessions and ctx.now - group.stat().st_mtime > window:
            rows.append({"kind": "scratchpad", "path": str(group), "verdict": "remove", "reason": "empty scratch folder"})
            continue
        for session in sessions:
            rows.append({"kind": "scratchpad", "path": str(session), "window": window})
    return rows


_BROWSER_CACHES = ("component_crx_cache", "ShaderCache", "GrShaderCache", "GraphiteDawnCache",
                   "Default/Cache", "Default/Code Cache", "Default/GPUCache")


def _engine_rows(ctx: Context, root: Any = None) -> list[dict[str, Any]]:
    """Only generated caches in Neyvia's isolated browsers and update previews, in its state folder ``root``."""
    root = Path(os.path.realpath(_state_root(root)))
    cua = root / ".neyvia/cua"
    preview = root / ".agent_control/neyvia-update/preview"
    rows = []
    if not ctx.procs or ctx.pinned(str(root), engine_cache=True):
        return rows  # cannot establish whether a profile is in use
    window = max(7, ctx.settings["tempDays"]) * 86400
    for parent in (cua, cua / "profiles", preview):
        try:
            if parent.resolve(strict=True) != parent or ctx.pinned(str(parent), engine_cache=True):
                continue
            children = list(parent.iterdir())
        except OSError:
            continue
        for owner in children:
            try:
                if (not owner.is_dir() or owner.resolve(strict=True) != owner or ctx.busy(str(owner))
                        or ctx.pinned(str(owner), engine_cache=True) or ctx.chat_recent(str(owner), window)):
                    continue
                if parent == preview:
                    if not (re.fullmatch(r"\d{8}-\d{6}", owner.name) and (owner / "preview.log").is_file()
                            and (owner / "interface-check.json").is_file()):
                        continue
                    parts = (".agent_control", ".neyvia", "providers")  # keep the log and UI check
                elif (owner / "Local State").is_file():
                    parts = _BROWSER_CACHES
                else:
                    continue
                for part in parts:
                    cache = owner / part
                    if cache.is_dir() and cache.resolve(strict=True) == cache:
                        rows.append({"kind": "engine-cache", "path": str(cache), "owner": str(owner),
                                     "window": window, "reason": "idle Neyvia browser cache or isolated preview state"})
            except OSError:
                continue
    return rows


def _temp_rows(ctx: Context, others: bool = False) -> list[dict[str, Any]]:
    """Temp folders with the exact name Neyvia's own code gives them. With ``others``, for the preview's list, the ones
    agents are known to leave instead. Anything else in the temp folder belongs to some other program."""
    rows, noted = [], _parked()
    try:
        entries = list(os.scandir(_temp_base()))
    except OSError:
        return rows
    for entry in entries:
        try:
            if _is_link(entry.path) or os.name != "nt" and entry.stat(follow_symlinks=False).st_uid != os.getuid():
                continue
        except OSError:
            continue
        name, own = entry.name.casefold(), _own_temp(entry.path)
        known = any(fnmatch.fnmatch(name, pattern) for pattern in AGENT_TEMP) or re.fullmatch(r"\..+\.cleanup-\d+", name)
        if own if not others else known and not own and _norm(entry.path) not in noted:
            rows.append({"kind": "temp", "path": entry.path, "window": ctx.settings["tempDays"] * 86400})
    return rows


def _own_temp(path: str) -> bool:
    if not OWN_TEMP_NAME.fullmatch(os.path.basename(path)) or _place(os.path.dirname(path)) != _place(_temp_base()):
        return False
    try:
        # "neyvia-review-notes_v2" fits too. Python makes its temp folders for their owner alone, a person's are open to read.
        return os.name == "nt" or stat.S_IMODE(os.lstat(path).st_mode) == 0o700
    except OSError:
        return False


def _hosts_dir() -> Path:
    try:
        from .connected_sessions.codex_host import base_dir
        return Path(os.environ.get("NEYVIA_CLEANUP_HOSTS") or base_dir())
    except Exception:  # noqa: BLE001 - outside the package
        return Path(os.environ.get("NEYVIA_CLEANUP_HOSTS") or Path.home() / ".neyvia-codex-host")


def _host_rows(ctx: Context) -> list[dict[str, Any]]:
    folder = _hosts_dir()
    rows = []
    if not folder.is_dir():
        return rows
    live = {p.name[:-5] for p in folder.glob("*.json") if not p.name.endswith(".spec.json")}
    window = ctx.settings["tempDays"] * 86400
    for entry in folder.iterdir():
        key = entry.name.split(".")[0]
        if key in live or entry.name.endswith(".json") or not re.fullmatch(r"[0-9a-f]{12}", key):
            continue                                       # not a host's own name (CodexHost._key)
        if entry.suffix == ".log" or entry.is_dir():
            rows.append({"kind": "host-log", "path": str(entry), "window": window,
                         "reason": "log of a Codex app-server that no longer runs"})
    return rows


def _own(row: dict[str, Any], ctx: Context) -> bool:
    """Whether Neyvia can prove it made what ``row`` names: the last word before anything goes by itself."""
    path, kind = row["path"], row["kind"]
    key = _place(path)
    if _norm(path) in _parked():
        return True
    if kind in ("worktree", "leftover"):
        return key in ctx.made
    if kind == "build":
        return any(_within(key, made) and key != made for made in ctx.made)
    if kind == "temp":
        return _own_temp(path)
    if kind == "host-log":
        return _place(os.path.dirname(path)) == _place(_hosts_dir())
    return kind == "engine-cache" and bool(row.get("owner"))


def plan(settings: dict[str, Any] | None = None, chats: Iterable[dict[str, Any]] | None = None,
         now: float | None = None, root: Any = None, others: bool = True) -> dict[str, Any]:
    """Every candidate with its verdict and size. Deletes nothing. ``remove`` is what Neyvia made and may take by itself;
    ``ask`` is what others made and looks finished, for the person to choose from (only looked for with ``others``)."""
    settings = merged(settings) if settings is not None else read_settings()
    ctx = Context(settings, chats, now)
    ctx.made, ctx.root = made_worktrees(root), _state_root(root)
    rows: list[dict[str, Any]] = []
    folders = [made["path"] for made in ctx.made.values()]
    folders += [path for path in _parked().values() if re.fullmatch(r"\..+\.cleanup-\d+", os.path.basename(path))]
    if others:
        mine = {_place(folder) for folder in folders}
        folders += [folder for folder in _worktree_folders() if _place(folder) not in mine]
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        try:
            verdict = judge_worktree(folder, ctx)
        except OSError as error:                             # one folder nobody may read does not stop the others
            verdict = {"kind": "worktree", "path": folder, "verdict": "keep", "reason": f"it couldn't be read ({type(error).__name__})"}
        rows.append(verdict)
        if verdict["verdict"] == "keep" and verdict["kind"] == "worktree" and _own(verdict, ctx):
            rows.extend(_build_rows(folder, ctx))
    rows += _temp_rows(ctx) + _host_rows(ctx) + _engine_rows(ctx, root)
    if others:
        rows += _old_project_rows(ctx) + _scratchpad_rows(ctx) + _temp_rows(ctx, others=True)
    for row in rows:
        size = measure(row["path"])
        row["bytes"], row["files"] = size["bytes"], size["files"]
        if size["partial"]:
            row["partial"] = True
        window = row.pop("window", None)
        if window is None:
            continue
        # Age-ruled kinds: untouched for the window, nothing running inside, not pinned.
        age = ctx.now - size["newest"]
        if (pattern := ctx.protected(row["path"])):
            row.update(verdict="keep", reason=f"Protected: {pattern}")
        elif ctx.pinned(row["path"], engine_cache=row["kind"] == "engine-cache") or "keep" in size["holds"]:
            row.update(verdict="keep", reason="pinned")
        elif why := ctx.held(row["path"], inside=row["kind"] == "build"):
            row.update(verdict="keep", reason=why)
        elif age < window:
            row.update(verdict="keep", reason=f"touched {age / 3600:.0f} h ago")
        elif size["partial"]:
            row.update(verdict="keep", reason="too big to check in time; next sweep tries again")
        elif busy := ctx.busy(row["path"]):
            row.update(verdict="keep", reason=busy)
        else:
            row.update(verdict="remove", reason=row.get("reason") or f"untouched for {age / 86400:.0f} days")
    stuck = _read_json(home_dir() / "stuck.json", {})
    for row in rows:
        if row.get("verdict") == "remove" and isinstance(stuck, dict) and int(stuck.get(_norm(row["path"]), 0)) >= 2:
            row.update(verdict="keep", reason="it could not be removed twice (access denied or in use); left alone")
        elif row.get("verdict") == "remove" and not _own(row, ctx):
            row.update(verdict="ask", goes="bin" if _fits_bin(row) else "deleted")
    remove, ask = ([r for r in rows if r.get("verdict") == verdict] for verdict in ("remove", "ask"))
    keep = [r for r in rows if r.get("verdict") not in ("remove", "ask")]
    return {"settings": settings, "remove": remove, "ask": ask, "keep": keep,
            "removableBytes": sum(r["bytes"] for r in remove), "observedAt": ctx.now, "context": ctx}


def _fits_bin(row: dict[str, Any]) -> bool:
    """The Mac's Trash takes anything; Windows destroys what is too big for its Recycle Bin without a word."""
    return sys.platform == "darwin" or row.get("bytes", 0) <= RECYCLE_MAX_BYTES


# --------------------------------------------------------------------------------------------- doing it
def _remove(row: dict[str, Any], ctx: Context) -> dict[str, Any]:
    """Remove one planned item. What Neyvia did not make goes only when the person chose it (``chosen``)."""
    path, chosen = row["path"], bool(row.get("chosen"))
    if not os.path.lexists(path):
        return {**row, "how": "already gone", "bytes": 0}
    if not chosen and not _own(row, ctx):
        return {**row, "how": "kept", "busy": "Neyvia did not make it, so it goes only when you choose it"}
    if time.monotonic() - ctx.looked > 5:
        ctx.look_again()                                     # a chat or a program may have come back since the plan
    if row["kind"] in ("worktree", "leftover", "build"):
        ctx.look_at_chats_again()
        started = PARKED_MARK in os.path.basename(path)        # an earlier sweep decided about it and began
        if why := ctx.held(path) or ("" if ctx.chats_known or started else "the open chats couldn't be checked"):
            return {**row, "how": "kept", "busy": why}
    if row["kind"] == "engine-cache":
        owner = row["owner"]
        size = measure(path)
        if (Path(path).resolve(strict=True) != Path(path) or not os.path.isdir(path)
                or ctx.pinned(path, engine_cache=True) or ctx.pinned(owner, engine_cache=True)
                or ctx.protected(path) or ctx.busy(owner)
                or size["partial"] or ctx.now - size["newest"] < max(7, ctx.settings["tempDays"]) * 86400):
            return {**row, "how": "kept", "busy": "cache changed, protected or in use"}
    elif row["kind"] != "worktree" and (busy := ctx.busy(path)):
        return {**row, "how": "kept", "busy": busy}
    # Set aside by an earlier sweep that did not finish: deleted as it is, whatever kind of row found it. Renaming it
    # again each time grew one scratch folder's name to 252 letters, after which Windows could neither rename nor
    # recycle it and it was kept for good as "a program has a file open" (6 to 15 Dec, 0.7 GB).
    parked_before = bool(re.fullmatch(r"\..+\.cleanup-\d+", os.path.basename(path)))
    # Everything below decides on what is here now. A sweep can take minutes, so it is compared once more at the end.
    here = measure(path, MEASURE_BUDGET * 2)
    if not parked_before and (here["partial"] or here["newest"] > ctx.now):
        return {**row, "how": "kept", "busy": "too big to check in time; next sweep tries again" if here["partial"] else "a file inside changed just now"}
    saved: list[Callable[[], Any]] = []                      # copies made here, undone when the original stays

    def stays(why: str) -> dict[str, Any]:
        for undo in saved:
            undo()
        return {**row, "how": "kept", "busy": why}
    if row["kind"] == "worktree":
        again = judge_worktree(path, ctx)                  # re-check right before: a chat may have come back
        if again["verdict"] != "remove":
            return stays(again["reason"])
        row = {**row, **again}                             # names the copies made now, not the ones planned
        if again.get("salvage"):
            saved.append(lambda: remove_tree(again["salvageTo"]))
            try:
                set_aside(path, again["salvage"], again["salvageTo"])
            except OSError as error:
                return stays("its ignored files couldn't be set aside: " + str(error)[:120])
        ref = again.get("ref")
        if again.get("snapshot"):
            try:
                row = {**row, "savedCommit": snapshot(path, ref)}
            except RuntimeError as error:
                return stays("old, but its changes couldn't be saved: " + str(error))
        elif again.get("pin"):
            code, _ = _git(path, "update-ref", ref, again["commit"], "")
            check, back = _git(path, "rev-parse", ref)
            if code != 0 or check != 0 or back.strip() != again["commit"]:
                return stays("old, but its commit couldn't be pinned to a ref")
        if ref:
            saved.append(lambda: _git(again["main"], "update-ref", "-d", ref))
    elif row.get("salvage"):
        # A name of its own: two leftovers called "w1" were planned with the same one, and undoing the second copy
        # would take the first with it.
        aside = _aside_for(path, ctx.now)
        row = {**row, "salvageTo": aside, "reason": str(row.get("reason") or "").replace(row["salvageTo"], aside)}
        saved.append(lambda: remove_tree(aside))
        try:
            set_aside(path, row["salvage"], aside)
        except OSError as error:
            return stays("its chat history couldn't be set aside: " + str(error)[:120])
    big = row["kind"] in ("worktree", "build", "engine-cache") or row["bytes"] > RECYCLE_MAX_BYTES or parked_before
    if chosen:
        big = not _fits_bin(row)                             # somebody else's: where they can take it back from
    original = parked = path
    if parked_before:
        if ctx.busy(path) or _is_link(path):
            return stays("leftover is in use or linked")
    elif os.path.isdir(path) and not _is_link(path):
        # Rename first, every folder whatever its size (3 Dec: a small leftover lost all but an open chat history):
        # Windows refuses to rename a folder while any program has a file inside open, so an open database or a
        # running job keeps the whole folder instead of losing everything but the open file.
        parked = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}{PARKED_MARK}{os.getpid()}")
        _note_parked(parked, True)
        try:
            os.rename(path, parked)
        except OSError as error:
            _note_parked(parked, False)
            return stays("a program has a file open inside (" + type(error).__name__ + ")")
    if os.name != "nt":
        # A Mac renames a folder under a running program, so it is asked who is inside, now that nothing new can come in.
        holders, why = _open_inside(parked)
        if holders is None or holders:
            back = "" if parked == path else _unpark(parked, path)
            return stays((why or f"a program has a file open inside (PID {holders[0]})") + back)
    if parked != path:
        # Nobody can add to it under this name: what came or changed since it was checked and copied keeps it.
        last = measure(parked, MEASURE_BUDGET * 2)
        if last["partial"] or (last["files"], last["bytes"]) != (here["files"], here["bytes"]) \
                or last["newest"] > max(here["newest"], os.lstat(_long(parked)).st_mtime):
            return stays("a file inside changed while it was being cleared away" + _unpark(parked, path))
    if parked != path and not big:
        if back := _unpark(parked, path):                # small: it goes to the Recycle Bin under its own name
            return stays("it was left alone" + back)
        parked = path
    if big and os.path.isdir(parked) and not _is_link(parked):
        errors, how, path = remove_tree(parked), "deleted", parked
    elif not big and recycle(path):
        errors, how = [], "recycle bin"
    elif chosen and not big:
        return stays(f"it could not go to the {BIN}, so it was left where it is")
    else:
        errors, how = remove_tree(path), "deleted"
    if row["kind"] == "worktree" and row.get("main") and not os.path.lexists(original):
        # Only this one: "worktree prune" would also forget the person's worktrees on a disk that is not plugged in.
        _git(row["main"], "worktree", "remove", original)
    if os.path.lexists(path):
        left = measure(path, 3)
        return {**row, "how": how, "bytes": max(0, row["bytes"] - left["bytes"]),
                "error": "partly removed: " + (errors[0] if errors else "files in use")}
    if parked != original or parked_before:
        _note_parked(parked, False)
    return {**row, "how": how}


def _acquire() -> Path | None:
    path = home_dir() / "sweep.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(handle, json.dumps({"pid": os.getpid(), "at": time.time()}).encode())
            os.close(handle)
            return path
        except FileExistsError:
            try:
                if abs(time.time() - path.stat().st_mtime) > LOCK_STALE_SECONDS:      # from the future: the clock was put back
                    path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            return None
    return None


def _free(path: str = "") -> int:
    try:
        return shutil.disk_usage(path or (os.environ.get("SystemDrive", "C:") + os.sep if os.name == "nt" else Path.home())).free
    except OSError:
        return 0


def sweep(*, reason: str = "manual", chats: Iterable[dict[str, Any]] | Callable[[], Any] | None = None, dry_run: bool = False,
          settings: dict[str, Any] | None = None, force: bool = False, root: Any = None,
          old_versions: bool = False, chosen: Iterable[str] = ()) -> dict[str, Any]:
    """Plan, remove what Neyvia made and no longer needs, write the report. ``force`` runs even when the switch is off
    (Clean up now). ``chats`` are the rows of ``_chats_from_broker``, or how to read them: then they are read again right
    before a worktree goes. ``root`` is the state folder whose own old records are let go too (``state_retention``);
    ``old_versions`` is the person's word that the files of beaten saved versions may go with them, ``chosen`` the paths
    they ticked in the preview's list of things others made. Without it an actual sweep does not look at those."""
    settings = merged(settings) if settings is not None else read_settings()
    if not dry_run and not force and (not settings["enabled"] or disabled_by_env()):
        return {"ok": True, "status": "off", "summary": "Clean-up is off in Settings."}
    lock = None if dry_run else _acquire()
    if not dry_run and lock is None:
        return {"ok": True, "status": "busy", "summary": "Another clean-up is running on this PC."}
    try:
        try:
            from .connected_sessions.codex_host import retire_orphans
            stopped = [] if dry_run else retire_orphans()
        except Exception:  # noqa: BLE001 - optional; logs are still handled below
            stopped = []
        before = _free()
        ticked = {_norm(path) for path in chosen}
        found = plan(settings, chats() if callable(chats) else chats, root=root, others=dry_run or bool(ticked))
        ctx = found.pop("context")
        ctx.read_chats = chats if callable(chats) else None
        picked = [{**row, "chosen": True} for row in found["ask"] if _norm(row["path"]) in ticked]
        removed, failed = [], []
        if not dry_run:
            for row in sorted(found["remove"] + picked, key=lambda r: -r["bytes"]):
                try:
                    done = _remove(row, ctx)
                except Exception as error:  # noqa: BLE001 - one stubborn item never stops the sweep
                    done = {**row, "how": "kept", "error": str(error)[:200]}
                if done.get("busy"):
                    # Without the copies that were planned: the ones made were taken back with it.
                    found["keep"].append({"kind": row["kind"], "path": row["path"], "bytes": row["bytes"], "verdict": "keep", "reason": done["busy"]})
                else:
                    (failed if done.get("error") else removed).append(done)
        from . import state_retention
        # Someone who asked is waiting for the answer; the quiet sweep may take its time.
        records = state_retention.run(_state_root(root), force=force, dry=dry_run, old_versions=old_versions,
                                      seconds=60 if reason in ("asked", "manual") else state_retention.SECONDS)
        if dry_run:
            found["remove"] = records + found["remove"]
            found["removableBytes"] += sum(row["bytes"] for row in records)
        else:
            removed = records + removed
        after = _free()
        if not dry_run:
            stuck = _read_json(home_dir() / "stuck.json", {})
            stuck = stuck if isinstance(stuck, dict) else {}
            for row in removed:
                stuck.pop(_norm(row["path"]), None)
            for row in failed:
                stuck[_norm(row["path"])] = int(stuck.get(_norm(row["path"]), 0)) + 1
            _write_json(home_dir() / "stuck.json", dict(list(stuck.items())[-500:]))
        report = {"ok": True, "status": "preview" if dry_run else "done", "reason": reason, "at": time.time(),
                  "removed": removed if not dry_run else found["remove"], "kept": found["keep"], "failed": failed,
                  "yours": found["ask"] if dry_run else [],
                  "stoppedHosts": stopped, "freedBytes": sum(r["bytes"] for r in removed if r.get("how") in ("deleted", "packed")),
                  "recycledBytes": sum(r["bytes"] for r in removed if r.get("how") == "recycle bin"),
                  "removableBytes": found["removableBytes"], "diskFree": after,
                  # Settings says "free on C:" beside this one, so it is Windows' own; diskFree is right everywhere.
                  "freeBefore": before if os.name == "nt" else 0, "freeAfter": after if os.name == "nt" else 0}
        report["summary"] = summary(report)
        if not dry_run:
            _record(report)
        return report
    finally:
        if lock is not None:
            lock.unlink(missing_ok=True)


def _gb(value: float) -> str:
    return f"{value / GB:.1f} GB" if value >= 0.1 * GB else f"{value / MB:.0f} MB"


KIND_WORDS = {"worktree": ("finished worktree", "finished worktrees"), "leftover": ("leftover folder", "leftover folders"),
              "scratchpad": ("old scratch folder", "old scratch folders"), "temp": ("old temp item", "old temp items"),
              "host-log": ("dead Codex host log", "dead Codex host logs"), "build": ("idle build folder", "idle build folders"),
              "old-worktree": ("old worktree (changes saved in git)", "old worktrees (changes saved in git)"),
              "engine-cache": ("idle browser or preview cache", "idle browser or preview caches"), **RECORD_WORDS}


def summary(report: dict[str, Any]) -> str:
    rows = report.get("removed") or []
    counts: dict[str, int] = {}
    packed = [row for row in rows if row.get("how") == "packed"]
    for row in rows:
        if row in packed:
            continue
        kind = "old-worktree" if row.get("old") else row["kind"]
        counts[kind] = counts.get(kind, 0) + row.get("count", 1)
    parts = [f"{n:,} {KIND_WORDS.get(kind, (kind, kind))[n != 1]}" for kind, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    kept = report.get("kept") or []
    big_kept = sum(1 for row in kept if row.get("bytes", 0) >= 100 * MB)
    if report.get("status") == "preview":
        head = (f"Would remove {', '.join(parts)} and free {_gb(report['removableBytes'])}." if parts
                else "Nothing to remove right now.")
    else:
        recycled = report.get("recycledBytes") or 0
        head = (f"Removed {', '.join(parts)}; freed {_gb(report['freedBytes'])}"
                + (f" ({_gb(recycled)} more is in the {BIN})." if recycled >= MB else ".") if parts else "Nothing needed removing.")
    for row in packed:
        words = f"{row['count']:,} {RECORD_WORDS[row['kind']][row['count'] != 1]}"
        head += (f" {words} ({_gb(row['holds'])}) would be stored smaller, not removed." if report.get("status") == "preview"
                 else f" {words} now take {_gb(row['bytes'])} less.")
    tail = f" Kept {len(kept)} that are in use, changed or recent" + (f" ({big_kept} over 100 MB)." if big_kept else ".")
    if yours := report.get("yours"):
        one = len(yours) == 1
        tail += (f" {len(yours)} other item{'' if one else 's'} ({_gb(sum(row.get('bytes', 0) for row in yours))}) {'looks' if one else 'look'} finished"
                 f" but {'was' if one else 'were'} not made by Neyvia: {'it stays' if one else 'they stay'} unless you choose {'it' if one else 'them'}.")
    if report.get("failed"):
        tail += f" {len(report['failed'])} couldn't be removed (files in use); the next sweep tries again."
    if report.get("stoppedHosts"):
        tail += f" Stopped {len(report['stoppedHosts'])} idle Codex host{'s' if len(report['stoppedHosts']) != 1 else ''}."
    return head + tail


def _record(report: dict[str, Any]) -> None:
    settings = home_dir() / "settings.json"
    if not settings.exists():
        _write_json(settings, {"protect": nothing_saved().get("protect", [])})   # before the first report is there to be found
    previous = last_report()
    totals = previous.get("totals") if isinstance(previous.get("totals"), dict) else {}
    history = previous.get("history") if isinstance(previous.get("history"), list) else []
    totals = {"runs": int(totals.get("runs", 0)) + 1, "freedBytes": int(totals.get("freedBytes", 0)) + report["freedBytes"],
              "since": totals.get("since") or report["at"]}
    line = {"at": report["at"], "reason": report["reason"], "freedBytes": report["freedBytes"],
            "removed": len(report["removed"]), "summary": report["summary"]}
    if report["removed"] or not history or history[-1].get("removed"):
        history = (history + [line])[-HISTORY:]
    slim = lambda rows: [{k: v for k, v in r.items() if k in ("kind", "path", "bytes", "count", "reason", "how", "restore", "branch", "error", "ref", "salvageTo")}
                         for r in rows][:400]
    _write_json(home_dir() / "report.json", {
        "last": {**{k: v for k, v in report.items() if k not in ("removed", "kept", "failed", "yours")},
                 "removed": slim(report["removed"]), "kept": slim(sorted(report["kept"], key=lambda r: -r.get("bytes", 0))),
                 "failed": slim(report["failed"])},
        "totals": totals, "history": history})


# --------------------------------------------------------------------------------------------- when it runs
def _chats_from_broker(broker) -> list[dict[str, Any]] | None:
    """Folders of every chat (open, archived, pinned, helpers' too) as the sidebar knows them; None when they cannot be
    read, when one app's chats cannot, or while an app is still loading them, as in the first minutes after a start."""
    import contextvars
    try:
        # In a context of its own: asked for by one account, a list leaves out the private chats of the others.
        return contextvars.Context().run(_read_chats, broker)
    except Exception:  # noqa: BLE001 - which folders the open chats use is then unknown, so no worktree goes
        return None


def _read_chats(broker) -> list[dict[str, Any]] | None:
    from .connected_sessions.registry import ConnectedError, parse_session_id
    from .connected_sessions.sidebar_cleanup import updated_epoch
    from .ui_command_bus import bus_for
    page = broker.list_sessions(include_archived=True, include_harness=True, limit=None, observe=False)
    missing = []
    for source in page.get("sources") or []:
        if source.get("stale"):
            if float(source.get("readSecondsAgo") or 0) > CHATS_FRESH_SECONDS:
                return None
        elif source.get("state") in ("loading", "offline", "off"):
            return None
        elif source.get("state") == "missing":
            missing.append(source["app"])
        if (source.get("olderChats") or {}).get("state") in ("loading", "unread"):
            return None
    root = getattr(broker, "root", None)
    # A pin is Neyvia's own note about a chat (session.pin), kept beside the list the apps give and not in it.
    saved = bus_for(root).get("sessions", {}) or {} if root is not None else {}
    waiting = {str(job.get("sessionId")) for job in broker.jobs.list("open", limit=1000)} if hasattr(broker, "jobs") else set()
    rows, seen = [], set()

    def add(identity: str, cwd: Any, archived: bool, status: Any, updated: float) -> None:
        own = saved.get(identity) or {}
        seen.add(identity)
        rows.append({"cwd": cwd, "folders": [own.get("folder"), own.get("executionFolder")], "archived": archived,
                     "pinned": bool(own.get("pinned")), "status": "waiting" if identity in waiting else status, "updatedEpoch": updated})
    told = getattr(broker, "_summaries", {})
    for listed in page.get("sessions") or []:
        identity, status = str(listed.get("id")), listed.get("status")
        own = getattr(told.get(identity), "status", None)
        if status == "idle" and own in ("waiting_input", "waiting_approval") and not (listed.get("attention") or {}).get("reason"):
            status = own                                     # the list shows only what can be answered in Neyvia as waiting
        add(identity, listed.get("cwd"), bool(listed.get("archived")), status, updated_epoch(listed))
    # An app that is not installed, or that Local-only keeps off, lists nothing. The folders its chats last ran in are
    # still in Neyvia's own record of their runs, and nobody can say how those chats stand.
    for app in missing if hasattr(broker, "store") else ():
        for identity, folder in broker.store.last_folders(app).items():
            if identity not in seen and parse_session_id(identity):      # else a chat that never started
                add(identity, folder, bool((saved.get(identity) or {}).get("archived")), "unknown", 0)
    for identity in [key for key, own in saved.items() if isinstance(own, dict) and own.get("pinned") and key not in seen]:
        parsed = parse_session_id(identity)
        if parsed and parsed[1] != broker.host["deviceId"]:
            continue                                         # a chat of another PC has no folder here
        try:
            cwd = broker.require_summary(identity).cwd
        except ConnectedError as error:
            if error.code != "session_not_found":
                raise                                        # it exists or may exist, and its folder is unknown
            cwd = None
        add(identity, cwd, False, "idle", 0)
    for run in broker.store.active() if hasattr(broker, "store") else ():
        rows.append({"cwd": run.get("workspaceRoot"), "status": "working"})
    return rows


def _allowed(root: Any) -> bool:
    if disabled_by_env() or not read_settings()["enabled"]:
        return False
    return root is None or not _disposable(root)          # proof and scratch roots never sweep the PC


def schedule(root: Any = None, reason: str = "chat-finished", broker: Any = None,
             chats: Callable[[], list[dict[str, Any]]] | None = None, delay: float = AFTER_RUN_DELAY) -> bool:
    """Queue a sweep shortly after a chat or helper finishes (debounced, at most one per AFTER_RUN_MIN_GAP).
    Cheap and never raises: the run that called it has already ended."""
    try:
        if not _allowed(root):
            return False
        with _lock:
            # A finished turn is frequent, so it waits out the gap; archiving a chat or the periodic sweep does not.
            gap = AFTER_RUN_MIN_GAP if reason == "chat-finished" else 60
            if _pending["timer"] is not None or 0 <= time.time() - _pending["last"] < gap:     # negative: the clock was put back
                return False
            def fire():
                try:
                    read = chats or ((lambda: _chats_from_broker(broker)) if broker is not None else None)
                    sweep(reason=reason, chats=read, root=root)
                except Exception:  # noqa: BLE001 - background housekeeping must not crash the service
                    pass
                finally:
                    with _lock:
                        _pending["timer"] = None
                        _pending["last"] = time.time()
            timer = threading.Timer(delay, fire)
            timer.daemon = True
            timer.name = "agent-cleanup"
            _pending["timer"] = timer
            timer.start()
        return True
    except Exception:  # noqa: BLE001
        return False


def tick(service) -> float | None:
    """The workspace timer's slow sweep: returns seconds until the next one, None while clean-up is off."""
    try:
        root = getattr(getattr(service, "bus", None), "root", None)
        if not _allowed(root):
            return None
        last = float((last_report().get("last") or {}).get("at") or 0)
        since = time.time() - last
        remaining = PERIODIC_SECONDS - since
        if since >= 0 and remaining > 0:                     # a last run in the future: the clock was put back since
            return remaining
        broker_fn = getattr(service, "broker", None)
        broker = broker_fn() if callable(broker_fn) else None
        schedule(root, "periodic", broker=broker, delay=5)
        return PERIODIC_SECONDS
    except Exception:  # noqa: BLE001
        return None


# --------------------------------------------------------------------------------------------- tool + CLI
def tool_result(args: dict[str, Any], broker: Any = None) -> dict[str, Any]:
    """neyvia.files.cleanup: preview (default), run now, or read the last report. The preview says what the beaten
    saved versions hold; their files go only with ``oldVersions``. ``yours`` lists what Neyvia did not make; the ones
    whose paths come back in ``items`` go too, on the person's own click only."""
    action = str(args.get("action") or "preview")
    if action == "report":
        return {"ok": True, "report": last_report(), "settings": read_settings()}
    items = [str(path) for path in args.get("items") or []] if action == "run" else []
    if items:
        from .neyvia_sidebar_cleanup import PERSON_ACTION
        if not PERSON_ACTION.get():
            return {"ok": False, "status": "person_only", "error": "Neyvia did not make these, so only the person can choose "
                    "to remove them, in Settings under Clean-up. Tell them what you found and let them decide."}
    chats = (lambda: _chats_from_broker(broker)) if broker is not None else None
    root = getattr(broker, "root", None)
    report = sweep(reason="asked", chats=chats, dry_run=action != "run", force=action == "run", root=root,
                   old_versions=action == "run" and args.get("oldVersions") is True, chosen=items)
    from .state_retention import old_versions
    return {"oldVersions": old_versions(_state_root(root)),
            **{k: v for k, v in report.items() if k not in ("removed", "kept", "failed", "yours")},
            "removed": [{k: r.get(k) for k in ("kind", "path", "bytes", "count", "reason", "how")} for r in report.get("removed") or []][:60],
            # goes: "bin" (Recycle Bin or Trash) or "deleted" (for good; an old worktree's changes are saved in git first).
            "yours": [{k: r.get(k) for k in ("kind", "path", "bytes", "reason", "goes")} for r in
                      sorted(report.get("yours") or [], key=lambda r: -r.get("bytes", 0))][:200],
            "protected": [{k: r.get(k) for k in ("kind", "path", "bytes", "reason")} for r in report.get("kept") or []
                          if str(r.get("reason", "")).startswith("Protected:")],
            "kept": [{k: r.get(k) for k in ("kind", "path", "bytes", "reason")} for r in
                     sorted(report.get("kept") or [], key=lambda r: -r.get("bytes", 0))][:40],
            "failed": report.get("failed") or []}


def self_check(root: Any) -> dict[str, Any]:
    """Contract check on a throwaway fixture (never the PC's real folders): a clean merged idle worktree Neyvia made,
    with a node_modules junction, is removed and the junction's target survives; uncommitted, unmerged and pinned ones
    are kept with their reason; a git-orphaned one holding only Neyvia state, an old temp folder of Neyvia's and a dead
    Codex host's log are removed; a live host's log is kept; what the person or another program made (a worktree beside
    the repository, a scratch folder, an old project's node_modules) is only listed; the removed worktree's branch
    remains so it can be restored; bad settings are refused."""
    global RECYCLE_MAX_BYTES, recycle
    if os.name == "nt":
        import _winapi  # noqa: PLC0415 - Windows junctions, the case that emptied the shared node_modules before
        link = _winapi.CreateJunction
    else:
        link = os.symlink
    base = Path(tempfile.mkdtemp(prefix="file-cleanup-", dir=Path(root)))
    projects, temp, hosts = base / "Projects", base / "Temp", base / "hosts"
    saved_env = {k: os.environ.get(k) for k in ("NEYVIA_CLEANUP_PROJECTS", "NEYVIA_CLEANUP_TEMP", "NEYVIA_CLEANUP_HOSTS",
                                                 "NEYVIA_CLEANUP_CODEX", "NEYVIA_CLEANUP_HOME")}
    saved_recycle, real_recycle = RECYCLE_MAX_BYTES, recycle
    failures: list[str] = []
    def require(ok: bool, what: str) -> None:
        if not ok:
            failures.append(what)
    try:
        os.environ.update({"NEYVIA_CLEANUP_PROJECTS": str(projects), "NEYVIA_CLEANUP_TEMP": str(temp),
                           "NEYVIA_CLEANUP_HOSTS": str(hosts), "NEYVIA_CLEANUP_CODEX": str(base / "codex"),
                           "NEYVIA_CLEANUP_HOME": str(base / "state")})
        RECYCLE_MAX_BYTES = -1                               # the fixture never reaches the real Recycle Bin or Trash
        recycle = lambda path: not remove_tree(path)
        repo = projects / "repo"
        repo.mkdir(parents=True)
        run = lambda cwd, *a: _git(str(cwd), *a)
        run(repo, "init", "-q", "-b", "main")
        (repo / ".gitignore").write_text("node_modules\nout\n__pycache__\n.agent_control\n", encoding="utf-8")
        (repo / "a.txt").write_text("a", encoding="utf-8")
        run(repo, "add", "-A")
        run(repo, "-c", "user.name=fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "base")
        lanes, home = repo / ".neyvia-worktrees" / "parallel-0123456789ab", base / "home"
        for name in ("done", "dirty", "solo", "pinned", "results", "fresh", "open", "late"):
            run(repo, "worktree", "add", "-q", "-b", name, str(lanes / f"repo-{name}"))
        run(repo, "worktree", "add", "-q", "-b", "by-hand", str(projects / "repo-by-hand"))   # the person's own
        run(repo, "worktree", "add", "-q", "-b", "plain-1", str(lanes / "mine-fixture"))   # protected by folder name
        run(repo, "worktree", "add", "-q", "-b", "draft/side", str(lanes / "repo-branchy"))  # protected by branch
        run(repo, "worktree", "add", "-q", "--detach", str(lanes / "repo-detached"))
        lane_names = [each.name for each in lanes.iterdir()] + ["gone-1"]
        _write_json(home / ".agent_control" / "parallel" / (lanes.name + ".json"), {
            "id": lanes.name, "repo": str(repo), "state": "stopped", "tracks": [{"worktree": str(lanes / name)} for name in lane_names]})
        (lanes / "repo-detached" / "c.txt").write_text("c", encoding="utf-8")
        run(lanes / "repo-detached", "add", "-A")
        run(lanes / "repo-detached", "-c", "user.name=fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "detached work")
        detached_commit = run(lanes / "repo-detached", "rev-parse", "HEAD")[1].strip()
        (temp / "mine-cache").mkdir(parents=True)
        (temp / "mine-cache" / "f.txt").write_text("t", encoding="utf-8")
        shared = base / "shared_node_modules"
        shared.mkdir()
        (shared / "keep.txt").write_text("shared", encoding="utf-8")
        link(str(shared), str(lanes / "repo-done" / "node_modules"))
        (lanes / "repo-dirty" / "new.txt").write_text("work", encoding="utf-8")
        (lanes / "repo-solo" / "b.txt").write_text("b", encoding="utf-8")
        run(lanes / "repo-solo", "add", "-A")
        run(lanes / "repo-solo", "-c", "user.name=fixture", "-c", "user.email=fixture@localhost", "commit", "-qm", "solo")
        (lanes / "repo-pinned" / ".neyvia-keep").write_text("", encoding="utf-8")
        (lanes / "repo-results" / "out").mkdir()
        (lanes / "repo-results" / "out" / "result.txt").write_text("only copy", encoding="utf-8")
        (lanes / "repo-fresh" / "__pycache__").mkdir()
        (lanes / "repo-fresh" / "__pycache__" / "x.pyc").write_text("x", encoding="utf-8")
        (lanes / "repo-open" / ".agent_control").mkdir()
        held = open(lanes / "repo-open" / ".agent_control" / "history.sqlite3", "w", encoding="utf-8")
        leftover = lanes / "gone-1" / ".agent_control" / "continuity"
        leftover.mkdir(parents=True)
        (leftover / "x").write_text("x", encoding="utf-8")
        (leftover / "h1" / "history").mkdir(parents=True)
        (leftover / "h1" / "history" / "connected.sqlite3").write_text("chat", encoding="utf-8")
        old, fresh = temp / "claude" / "group" / "old-session", temp / "claude" / "group" / "fresh-session"
        own_temp = temp / "neyvia-review-a1b2_c3d"
        for folder in (old, fresh, own_temp, temp / "neyvia-my-notes"):
            folder.mkdir(parents=True)
            folder.chmod(0o700)                              # as Python makes a temp folder
            (folder / "f.txt").write_text("t", encoding="utf-8")
        hosts.mkdir()
        (hosts / "deadbeef0001.log").write_text("dead", encoding="utf-8")
        (hosts / "livebeef0002.json").write_text("{}", encoding="utf-8")
        (hosts / "livebeef0002.log").write_text("live", encoding="utf-8")
        later = time.time() + 4 * 86400                      # the sweep looks from four days ahead: all fixture items idle
        os.utime(fresh / "f.txt", (later, later))            # ... except these, touched "now"
        os.utime(lanes / "repo-fresh" / "__pycache__" / "x.pyc", (later, later))
        protect = merged({"protect": ["mine-*", "draft*"]})
        found = plan(protect, chats=[], now=later, root=home)
        ctx = found.pop("context")
        removed = {_norm(r["path"]): r for r in found["remove"]}
        kept = {_norm(r["path"]): r for r in found["keep"]}
        asked = {_norm(r["path"]) for r in found["ask"]}
        for path in (projects / "repo-by-hand", old, temp / "neyvia-my-notes"):
            require(_norm(path) in asked and _norm(path) not in removed, f"only lists {path.name}: Neyvia did not make it")
        expect_removed = [lanes / "repo-done", lanes / "repo-late", lanes / "gone-1", own_temp, hosts / "deadbeef0001.log"]
        for path in expect_removed:
            require(_norm(path) in removed, f"would remove {path.name}")
        for path, words in ((lanes / "repo-dirty", "uncommitted"), (lanes / "repo-solo", "no other branch"),
                            (lanes / "repo-pinned", "pinned"), (fresh, "touched"), (hosts / "livebeef0002.log", None),
                            (lanes / "repo-results", "may matter"), (lanes / "repo-fresh", "changed"),
                            (lanes / "repo-open", "file open"), (lanes / "mine-fixture", "Protected: mine-*"),
                            (lanes / "repo-branchy", "Protected: draft*"), (temp / "mine-cache", None)):
            row = kept.get(_norm(path))
            require(row is not None and (words is None or words in row.get("reason", "")) or (words is None and _norm(path) not in removed),
                    f"keeps {path.name}" + (f" because {words}" if words else ""))
        require(_norm(repo) not in removed, "never removes the main checkout")
        (lanes / "repo-late" / ".agent_control").mkdir()
        late = open(lanes / "repo-late" / ".agent_control" / "late.sqlite3", "w", encoding="utf-8")  # opened after the plan
        for row in found["remove"]:
            done = _remove(row, ctx)
            if _norm(row["path"]) == _norm(lanes / "repo-late"):
                require(bool(done.get("busy")), "a worktree with an open file is kept whole, not half-deleted")
                continue
            require(not done.get("error") and not done.get("busy"), f"removes {Path(row['path']).name}: {done.get('error')}")
        # The rename probe on its own (no Restart Manager re-check for build output): an open file keeps the folder.
        probe = lanes / "repo-dirty" / "node_modules"
        probe.mkdir()
        with open(probe / "held.bin", "w", encoding="utf-8"):
            done = _remove({"kind": "build", "path": str(probe), "bytes": 0, "reason": "fixture"}, ctx)
        require(bool(done.get("busy")) and (probe / "held.bin").is_file(), "rename probe keeps a folder with an open file whole")
        small = base / "Temp" / "small-leftover"
        small.mkdir(parents=True)
        (small / "other.txt").write_text("x", encoding="utf-8")
        RECYCLE_MAX_BYTES = 1 << 30                       # small enough for the Recycle Bin path, never reached here
        with open(small / "held.sqlite3", "w", encoding="utf-8"):
            done = _remove({"kind": "leftover", "path": str(small), "bytes": 2, "reason": "fixture", "chosen": True}, ctx)
        RECYCLE_MAX_BYTES = -1
        require(bool(done.get("busy")) and (small / "other.txt").is_file(), "a small folder with an open file is kept whole too")
        aside = base / "Temp" / (".old" + ".cleanup-123456" * 15)   # as six days of sweeps left one
        (aside / "deep").mkdir(parents=True)
        with open(_long(str(aside / "deep" / ("f" * 60))), "w", encoding="utf-8") as file:
            file.write("x")
        _note_parked(str(aside), True)
        done = _remove({"kind": "scratchpad", "path": str(aside), "bytes": 1, "reason": "fixture"}, ctx)
        require(done["how"] == "deleted" and not done.get("error") and not os.path.lexists(_long(str(aside))),
                f"a folder an earlier sweep set aside is deleted as it is, not renamed again: {done.get('busy') or done.get('error')}")
        held.close()
        late.close()
        for name, file in (("repo-open", "history.sqlite3"), ("repo-late", "late.sqlite3")):
            require((lanes / name / ".agent_control" / file).is_file() and (lanes / name / ".git").is_file(),
                    f"{name} with an open file is intact")
        require(all((lanes / n).is_dir() for n in ("mine-fixture", "repo-branchy")) and (temp / "mine-cache").is_dir(),
                "protected folders untouched")
        require((lanes / "repo-results" / "out" / "result.txt").is_file(), "an output folder's only copy survives")
        require((shared / "keep.txt").is_file(), "junction target survives (shared node_modules)")
        require(any(home_dir().glob("salvage/gone-1-*/.agent_control/continuity/h1/history/connected.sqlite3")),
                "a leftover folder's chat history is set aside before it goes")
        require(not (lanes / "repo-done").exists(), "finished worktree folder is gone")
        code, listed = run(repo, "worktree", "list", "--porcelain")
        require(code == 0 and "repo-done" not in listed, "git forgot the removed worktree")
        code, _ = run(repo, "rev-parse", "--verify", "refs/heads/done")
        require(code == 0, "branch kept so the worktree can be restored")
        require((lanes / "repo-dirty" / "new.txt").is_file() and (lanes / "repo-solo").is_dir(), "kept worktrees untouched")
        for bad in ({"tempDays": 0}, {"enabled": "yes"}, {"keep": ["relative/path"]}, {"surprise": 1}):
            try:
                validate({}, bad)
                failures.append(f"refuses {bad}")
            except ValueError:
                pass
        require(validate({}, {"enabled": False})["enabled"] is False, "accepts the off switch")
        # Old work (oldDays): looked at 40 days ahead, the dirty worktree goes only after its changes are saved in
        # git, the unmerged one goes with its branch kept, and an old project's build output waits for the person.
        (lanes / "repo-dirty" / "a.txt").write_text("edited", encoding="utf-8")
        oldproj = projects / "oldproj"
        (oldproj / "node_modules" / "pkg").mkdir(parents=True)
        (oldproj / "node_modules" / "pkg" / "index.js").write_text("x", encoding="utf-8")
        (oldproj / "package.json").write_text("{}", encoding="utf-8")
        (oldproj / ".gitignore").write_text("node_modules", encoding="utf-8")
        run(oldproj, "init", "-q")
        (oldproj / "src").mkdir()
        (oldproj / "src" / "main.py").write_text("print(1)", encoding="utf-8")
        # An old worktree's ignored results are set aside first; one with a sign-in file stays whole.
        (lanes / "repo-pinned" / ".neyvia-keep").unlink()
        (lanes / "repo-pinned" / "out").mkdir()
        (lanes / "repo-pinned" / "out" / "auth-token.json").write_text("secret", encoding="utf-8")
        history = lanes / "repo-results" / ".agent_control" / "continuity" / "abc" / "history"
        history.mkdir(parents=True)
        (history / "connected.sqlite3").write_text("chat", encoding="utf-8")
        reader = lanes / "repo-solo" / ".agent_control" / "continuity" / "x" / "history"
        reader.mkdir(parents=True)
        (reader / "connected.sqlite3-shm").write_text("", encoding="utf-8")
        far = time.time() + 40 * 86400
        os.utime(reader / "connected.sqlite3-shm", (far, far))   # a reader opened it "now": not a sign of work
        found = plan(protect, chats=[], now=far, root=home)
        ctx = found.pop("context")
        rows = {_norm(r["path"]): r for r in found["remove"]}
        require("sign-in" in next((r["reason"] for r in found["keep"] if _norm(r["path"]) == _norm(lanes / "repo-pinned")), ""),
                "an old worktree with a sign-in file stays")
        build_row = next((r for r in found["ask"] if _norm(r["path"]) == _norm(oldproj / "node_modules")), None)
        require(build_row is not None, "an old project's node_modules is only listed")
        require(bool(_remove({"kind": "build", "path": str(oldproj / "node_modules"), "bytes": 0}, ctx).get("busy")),
                "what Neyvia did not make never goes by itself")
        if build_row:
            rows[_norm(oldproj / "node_modules")] = {**build_row, "chosen": True}   # the person ticked it
        dirty_row = rows.get(_norm(lanes / "repo-dirty"))
        require(bool(dirty_row and dirty_row.get("snapshot") and dirty_row.get("ref")), "old dirty worktree planned with a saved copy")
        require(_norm(lanes / "repo-solo") in rows, "old unmerged worktree planned (its branch stays)")
        detached_row = rows.get(_norm(lanes / "repo-detached"))
        require(bool(detached_row and detached_row.get("pin") and detached_row.get("ref")), "old detached worktree planned with its commit pinned")
        require(_norm(lanes / "mine-fixture") not in rows, "protected stays protected when old")
        results_row = rows.get(_norm(lanes / "repo-results"))
        require(bool(results_row and results_row.get("salvage") and results_row.get("salvageTo")),
                "old worktree with results planned with its results set aside")
        for key in (_norm(lanes / "repo-dirty"), _norm(lanes / "repo-solo"), _norm(oldproj / "node_modules"),
                    _norm(lanes / "repo-detached"), _norm(lanes / "repo-results")):
            if key in rows:
                done = _remove(rows[key], ctx)
                require(not done.get("error") and not done.get("busy"), f"removes old {Path(key).name}: {done.get('busy') or done.get('error')}")
        require(not (lanes / "repo-dirty").exists() and not (oldproj / "node_modules").exists(), "old items removed")
        require((oldproj / "src" / "main.py").is_file(), "old project's source untouched")
        if detached_row and detached_row.get("ref"):
            code, pinned = run(repo, "rev-parse", "--verify", detached_row["ref"])
            require(code == 0 and pinned.strip() == detached_commit and not (lanes / "repo-detached").exists(),
                    "a detached commit is pinned to a ref before its worktree goes")
        if results_row and results_row.get("salvageTo"):
            aside = Path(results_row["salvageTo"])
            require(not (lanes / "repo-results").exists() and (aside / "out" / "result.txt").is_file()
                    and (aside / "out" / "result.txt").read_text(encoding="utf-8") == "only copy",
                    "an old worktree's only results are copied aside before it goes")
            require((aside / ".agent_control" / "continuity" / "abc" / "history" / "connected.sqlite3").is_file(),
                    "an old worktree's chat history is set aside")
        code, solo = run(repo, "rev-parse", "--verify", "refs/heads/solo")
        require(code == 0, "unmerged branch kept")
        if dirty_row and dirty_row.get("ref"):
            back = projects / "repo-dirty-back"
            code, _ = run(repo, "worktree", "add", "-q", "--detach", str(back), dirty_row["ref"])
            require(code == 0 and (back / "new.txt").is_file() and (back / "new.txt").read_text(encoding="utf-8") == "work"
                    and (back / "a.txt").read_text(encoding="utf-8").strip() == "edited", "the saved changes come back with one command")
        from .state_retention import self_check as records_check
        failures += records_check(base)
    finally:
        RECYCLE_MAX_BYTES, recycle = saved_recycle, real_recycle
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        remove_tree(str(base))
    return {"ok": not failures, "failures": failures, "contract": "file-cleanup.safe-sweep"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remove what Neyvia made and no longer needs (preview by default).")
    parser.add_argument("--run", action="store_true", help="remove now (default: preview only)")
    parser.add_argument("--json", action="store_true", help="print the whole report as JSON")
    parser.add_argument("--old-days", type=int, help="one run only: treat work untouched this many days as old (min 7)")
    parser.add_argument("--measure-seconds", type=float, help="one run only: time allowed to look through one big folder")
    args = parser.parse_args(argv)
    settings = read_settings()
    if args.old_days:
        settings = validate(settings, {"oldDays": args.old_days})
    if args.measure_seconds:
        global MEASURE_BUDGET
        MEASURE_BUDGET = max(MEASURE_BUDGET, args.measure_seconds / 2)
    report = sweep(reason="cli", dry_run=not args.run, force=args.run, settings=settings)
    if args.json:
        print(json.dumps(report, indent=1, default=str))
        return 0
    print(report.get("summary", report.get("status")))
    for title, rows in (("REMOVED" if args.run else "WOULD REMOVE", report.get("removed") or []),
                        ("NOT MADE BY NEYVIA, YOUR CHOICE", report.get("yours") or []),
                        ("KEPT", sorted(report.get("kept") or [], key=lambda r: -r.get("bytes", 0))),
                        ("FAILED", report.get("failed") or [])):
        if rows:
            print(f"\n{title} ({len(rows)})")
            for row in rows:
                print(f"  {_gb(row.get('bytes', 0)):>9}  {row['kind']:<10} {row['path']}  - {row.get('reason', '')}"
                      + (f" [{row['how']}]" if row.get("how") else "") + (f" ERROR {row['error']}" if row.get("error") else ""))
    if args.run:
        print(f"\nFree now: {_gb(report.get('diskFree', 0))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
