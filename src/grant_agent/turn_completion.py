"""Current, deterministic completion evidence shared by OWN, SDK and connected turns.

Transport completion is a reported fact, never an acceptance check. Only observed
tool results and fresh CL observers enter this gate; prose and prior receipts do not.
"""
from __future__ import annotations

from functools import cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid
import weakref

from . import opencode_coach as coach
from . import git_look
from .task_memory import _private_path, strip_secrets

log = logging.getLogger(__name__)

CLAIM = re.compile(r"^[^\S\n]*\**done:|\b(?:I (?:have )?(?:changed|fixed|updated|created|implemented)|(?:changed|fixed|updated|created|implemented|built)\s+(?:the |a |an )?\S+\.(?:py|js|ts|tsx|html|css|md))", re.I | re.M)
DATA_SUFFIXES = {".json", ".toml", ".yaml", ".yml"}
READBACK_BYTES = 2_000_000
# Generated manifests can be larger than we should parse automatically.
# A command that checks them can still be bound to their full contents.
DATA_HASH_BYTES = 16 * 1024 * 1024
UI = re.compile(r"\.(?:html?|css|scss|jsx|tsx|vue|svelte)$", re.I)
PROJECT_CHECK = re.compile(r"\b(?:npm|pnpm|yarn)\s+(?:run\s+)?(?:build|check|lint|test)\b|\b(?:cargo|go|dotnet)\s+(?:build|check|test)\b|\b(?:compileall|unittest|pytest|proofs_\w+)\b", re.I)
# Codex runs every command as `"...\pwsh.exe" -Command "..."`; the wrapper is how it runs, not what it runs.
WRAPPER = re.compile(r"""^\s*(?:"[^"]*[\\/]|"?(?:[^\s"]*[\\/])?)(?:pwsh|powershell|bash|sh|zsh|cmd)(?:\.exe)?"?\s+(?:-{1,2}[\w-]+\s+)*?(?:-Command|-c|-lc|/c)\s+""", re.I)
# A program run where a statement starts, not a word inside a string ('... passed via node x.cjs') or a file copy.
RUNS = re.compile(r"""(?:(?:^|[;&|({}]|\$\(|=|\b(?:then|do)\b)\s*|\n[^\S\n]*)(?:&\s*)?(?:[A-Za-z_]\w*=\S*\s+)*(?:(?:sudo|time|env|exec|timeout\s+\S+)\s+)*"""
                  r"""(?:["'](?=[^"'\s]*[\\/]))?(?:[^\s"';|&(){}=]*[\\/])?(?:(?:python[\d.]*|py|pytest|node|deno|bun|npm|pnpm|yarn|npx|uvx?|cargo|go|dotnet"""
                  r"""|make|cmake|ruff|mypy|tsc|bash|sh|zsh|pwsh|powershell|java|ruby|php)(?:\.exe)?|(?:[^\s"';|&(){}=\\/]+|(?<=[\\/{}=]))\.(?:exe|ps1|sh|bat|cmd))["']?(?=\s|$|[;|&)])""", re.I)
SCRIPT_PATH = re.compile(r"""(?<![^\s"'`;|&()<>=,])[^\s"'`;|&()<>=,]+\.(?:py|pyw|js|mjs|cjs|ts|mts|cts|sh|ps1|rb|php|lua)\b""", re.I)
SHELL_TOOL = re.compile(r"(?:^|[._])(?:commandExecution|command_execution|shell|bash|exec_command|terminal\.exec|shell_command|neyvia_terminal_exec)$")
# Tools that only look: their completion needs no rescan of the checkout.
READ_ONLY_TOOL = re.compile(r"(?:^|[._/-])(?:read|search|grep|glob|find|list|ls|view|describe|fetch|recall|status|inspect|query|screenshot|observe|webSearch)(?:$|[._/-])", re.I)
WALK_SKIP = {"node_modules", ".venv", "venv", "__pycache__", ".git", ".neyvia", ".agent_control"}  # .agent_control: Neyvia's own
# runtime state and frozen releases (tens of thousands of files in the Neyvia checkout), as SKIP already says
SCAN_BUDGET_S = float(os.environ.get("NEYVIA_TURN_SCAN_BUDGET_S") or 10)
# Past the budget, scans may take this part of the turn: more around a command that runs a program, because a check is
# only evidence when the files before and after it are known. The scan at the end always runs.
SCAN_SHARE, SCAN_SHARE_RUNS = 0.1, 0.5
MANY_IGNORED = 2000  # files the walk saw and git left out, before git is asked which folders it ignores
SECRET_NAME = re.compile(r"(?:^|/)(?:[^/]*(?:password|secret|credential)[^/]*|auth\.json)$", re.I)
SKIP = {"node_modules", ".venv", "venv", "__pycache__", ".git", ".agent_control", ".neyvia", "dist", "build"}
# Isolated builds put their cache and temp directories inside the workspace.
# Exclude only the compiler's scratch tree and publish locks from discovery.
# Git-tracked files and paths explicitly named by tools remain in the inventory.
_BLOOD_LOCK = re.compile(r"blood-publish-[0-9]+/lock\.[a-f0-9]{16}")


def _blood_scratch(path):
    return path.startswith(".cache/blood/") or (path.startswith("blood-publish-") and _BLOOD_LOCK.fullmatch(path) is not None)

# Which turn (or the person) left a file with which bytes, for the turns that run in this service. Two chats can work in
# one folder: a file is left to the other one only when it is written down here, never because it is merely not explained.
FILE_EDIT = re.compile(r"^(?:edit|write|patch|multiedit|apply_patch|fileChange|(?:neyvia_)?workspace[._](?:write|patch|edit))$")
# Stamps that say what came before what use perf_counter_ns: on Windows monotonic_ns moves only every 16 ms (before
# Python 3.13), so a command that had ended looked as if it ran while another chat wrote its file.
_EDITS: dict[str, list[tuple[str, int, str]]] = {}
_EDITS_LOCK = threading.Lock()
MANY_EDITS = 5000
# Tools that change no file of the project, besides READ_ONLY_TOOL. Any other tool may have written, or started something
# that writes later.
CHANGES_NOTHING = re.compile(r"(?:^|__|[._/])(?:TodoWrite|TaskCreate|TaskUpdate|TaskList|TaskGet|ToolSearch|WebFetch|WebSearch|AskUserQuestion|EnterPlanMode"
                             r"|ExitPlanMode|LS|NotebookRead|update_plan|contextCompaction|imageView|pack_context|pack_inbox|pack_report|look|tools_search"
                             r"|tools_describe)$")
LOOKS = re.compile(r"\s*(?:ls|cat|pwd|head|tail|wc|grep|egrep|stat|Get-Content|Get-ChildItem|git\s+(?:status|diff|log|show))\b(?!.*--(?:output|ext))[^;&|<>`$(){}\n]*", re.I)
# A tool that says it changes something changes it, also when its name holds a word of READ_ONLY_TOOL ("search_replace").
CHANGES = re.compile(r"(?:^|[._/-])(?:write|edit|replace|insert|update|create|delete|remove|rename|move|patch|apply|save|set)(?:$|[._/-])", re.I)
STAYS_OPEN = re.compile(r"(?<![&>])&(?![&>])|\b(?:nohup|setsid|disown|daemon|tmux|screen|Start-Process|Start-Job|start)\b", re.I)

WENT_ON = re.compile(r"\bbackground(?:ed)?\b.{0,40}\bID\b", re.I)  # Claude Code moves a command that takes long to the background by itself


def _inner(command):
    """The command the shell wrapper runs, with its outer quotes removed."""
    match = WRAPPER.match(command)
    if not match:
        return command
    inner = command[match.end():].strip()
    return inner[1:-1] if len(inner) > 1 and inner[0] in "'\"" and inner[-1] == inner[0] else inner


def _runs(command):
    """Whether a command starts a program that can be a check, and does not only look at or move files."""
    inner = _inner(str(command or ""))
    return bool(RUNS.search(inner) or PROJECT_CHECK.search(inner))


def _object(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def note_edit(who, path, digest):
    """``who`` (a run id, or "person") just left this file with these bytes."""
    if not digest or digest == "unreadable":
        return
    key = os.path.normcase(str(path))
    with _EDITS_LOCK:
        rows = _EDITS.pop(key, [])[-49:] + [(who, time.perf_counter_ns(), digest)]
        _EDITS[key] = rows  # the file edited last stands last
        while len(_EDITS) > MANY_EDITS:
            del _EDITS[next(iter(_EDITS))]


def _folders(names):
    """Every folder above these files."""
    folders = set()
    for name in names:
        cut = name.rfind("/")
        while cut > 0 and name[:cut] not in folders:
            folders.add(name[:cut])
            cut = name.rfind("/", 0, cut)
    return folders


class _CheckoutWatch:
    """Fast negative check on Windows. Notifications never establish evidence.

    Arm before each walk. A change during it invalidates the next read. Watch
    root names separately so private journal writes do not fire on every event.
    Any change or unavailable watch sends us back to the full walk.
    """
    def __init__(self, root, own_versions):
        import win32con as flags
        import win32event
        import win32file
        self._event = win32event
        self._handles = []
        self.close = weakref.finalize(self, self._release, win32file, self._handles)
        mask = (flags.FILE_NOTIFY_CHANGE_DIR_NAME | flags.FILE_NOTIFY_CHANGE_FILE_NAME
                | flags.FILE_NOTIFY_CHANGE_ATTRIBUTES | flags.FILE_NOTIFY_CHANGE_SIZE
                | flags.FILE_NOTIFY_CHANGE_LAST_WRITE)

        def watch(path, recursive):
            # A root last-write subscription also fires on the private state
            # folders. Check top-level files directly and watch names instead.
            events = mask if recursive else flags.FILE_NOTIFY_CHANGE_FILE_NAME | flags.FILE_NOTIFY_CHANGE_DIR_NAME
            self._handles.append(win32file.FindFirstChangeNotification(str(path), recursive, events))

        try:
            self._root = root
            watch(root, False)
            self._files = self._root_files()
            with os.scandir(root) as entries:
                for entry in entries:
                    if (_private_path(entry.name) or entry.name == ".neyvia"
                            or (own_versions and entry.name == "intent-versions")
                            or not entry.is_dir(follow_symlinks=False)
                            or getattr(entry, "is_junction", lambda: False)()):
                        continue
                    if len(self._handles) >= 64:
                        raise OSError("Too many directories for one notification set")
                    watch(entry.path, True)
            self._index = root / ".git/index"
            self._stamp = self._index_stamp()
        except Exception:
            self.close()
            raise

    @staticmethod
    def _release(api, handles):
        while handles:
            try:
                api.FindCloseChangeNotification(handles.pop())
            except Exception:
                log.debug("Change notification already closed", exc_info=True)

    def _index_stamp(self):
        try:
            return self._index.stat().st_mtime_ns
        except (FileNotFoundError, NotADirectoryError):
            return None

    def _root_files(self):
        found = {}
        with os.scandir(self._root) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=False):
                    stat = entry.stat(follow_symlinks=False)
                    found[entry.name] = (stat.st_mtime_ns, stat.st_size)
        return found

    def unchanged(self):
        return (self._index_stamp() == self._stamp
                and self._root_files() == self._files
                and self._event.WaitForMultipleObjects(self._handles, False, 0) == self._event.WAIT_TIMEOUT)


class TurnCompletion:
    """One caller-owned turn, including at most one repair in the same session.

    File metadata detects shell writes, including initially dirty files. Hashes are
    read only for changed safe files; credentials, private state and symlinks are
    excluded. Results bind the exact bytes at check completion and are re-read at
    finalization. This is evidence of the checks run, not a semantic correctness oracle.
    """
    def __init__(self, root, *, run_id=None, initial_metadata=None, use_git=None, began_ns=None):
        self.root = Path(root).resolve()
        self._watch = None
        self._can_watch = os.name == "nt" and not str(self.root).startswith("\\\\")
        self._watched_extras = frozenset()
        self.reused_scans = 0
        # Older installs saved their own immutable snapshots beside the editable
        # checkout. Never give an unrelated project's similarly named folder this exemption.
        self._own_versions = ((self.root / "intent-versions/versions.sqlite3").is_file()
                              and (self.root / "src/grant_agent/best_so_far.py").is_file()
                              and (self.root / ".agent_control/releases").is_dir())
        self.run_id = run_id or uuid.uuid4().hex
        self.began_ns = began_ns or time.time_ns()  # when the turn began, by the clock that files are stamped with
        self.calls, self.checks, self.ui = [], [], []
        # Every other shell command seen (a folder listing, a git status): context for the second checker only, never a
        # check and never a failed run (2 Nov, scratch steer-1338: a requested listing read as not run).
        self.seen_commands: list[dict] = []
        self.observed_tools: list[dict] = []  # checker context, never an automatic effect/coverage pass
        self.pending = {}
        self.browser_actions = []
        self.browser_pending = {}
        self.files = {}
        self.metadata = {}
        self.extra_paths = set()
        self.use_git = use_git
        # A folder's symlink answer, asked once per turn instead of once per file and depth (7 Dec: a lane chat in the
        # Neyvia checkout spent every step in these stats, so its run never saw approvals or the turn's end).
        self._links: dict[str, bool] = {}
        self._besides: dict[str, bool] = {}  # what the last walk saw and did not list -> whether it is a link
        self._besides_was: dict[str, tuple[int, int]] = {}  # the files among them -> date and size
        self._spelled: dict[str, str] = {}  # a file's name as this turn knows it -> as the folder has it, in other capitals
        self.scan_off = False  # set when one rescan took over SCAN_BUDGET_S: later steps keep only named file changes
        self.began = time.perf_counter()
        self.scan_spent = 0.0  # seconds all scans of this turn took together
        self.last_scan = 0.0  # seconds of the last one
        self.changes = None  # chat_changes.Watch, for a chat whose changes are written down as they happen
        self.scans_left_out = 0  # steps that looked only at known files, because the scans took too much of the turn
        self._ignored = frozenset()  # folders git ignores as a whole and holds no file of: no walk enters them
        self.own_edits = set()  # files this turn's own tools named and did not only read
        self.unsure = False  # a tool of this turn went unseen
        self._writers = []  # [from, to] of each tool of this turn that may have written any file; to is None while it may go on
        self._looked = time.perf_counter_ns()  # when the last whole scan began
        self._seen = {}  # file -> [(not changed before, seen changed at, digest)]
        self.repairs = 0
        self.repair_reasons = []  # what the gate saw when it asked for the repair
        self.overhead_ms = 0.0
        self.answer = ""
        started = time.perf_counter()
        if initial_metadata is None:
            self._scan(initial=True)
        else:
            self.metadata = {p: tuple(v) if v is not None else None for p, v in initial_metadata.items() if self._safe(p)}
        self.baseline = set(self.metadata)
        self.overhead_ms += (time.perf_counter() - started) * 1000

    def _safe(self, path):
        try:
            path = Path(path)
            path = path if path.is_absolute() else self.root / path
            relative = path.relative_to(self.root).as_posix()
            if (_private_path(relative) or ".neyvia" in Path(relative).parts
                    or re.search(r"(?:^|/)(?:[^/]*(?:password|secret|credential)[^/]*|auth\.json)$", relative, re.I)
                    or any(self._link(Path(*Path(relative).parts[:i]).as_posix())
                                               for i in range(1, len(Path(relative).parts) + 1))):
                return None
            path.resolve().relative_to(self.root)
            return relative
        except (ValueError, OSError):
            return None

    def _link(self, relative):
        known = self._links.get(relative)
        if known is None:
            known = self._links[relative] = (self.root / relative).is_symlink()
        return known

    def _paths(self, listed=None, fallback=None, inventory=None):
        # git ls-files takes ~3 s in a checkout with many untracked files and runs after every agent step. Its answer
        # can only change when a file appears or disappears (the walk sees that), or .gitignore or the index changes.
        if listed is not None and self.use_git is not False:
            index = self.root / ".git" / "index"
            try:
                index_stamp = index.stat().st_mtime_ns
            except OSError:
                index_stamp = None
            ignores = frozenset((name, stat) for name, stat in listed.items()
                                if name == ".gitignore" or name.endswith("/.gitignore"))
            key = (hash(frozenset(listed)), ignores, index_stamp)
            cached = getattr(self, "_git_paths", None)
            if cached and cached[0] == key:
                return cached[1] | self.extra_paths
            found = inventory if inventory is not None else self._paths(fallback=listed)
            if self.use_git:
                self._ignored = self._ignored_folders(listed, found)
                if self._ignored:  # the next walk leaves these out, so the answer is kept for the list without them
                    key = (hash(frozenset(name for name in listed if not self._in_ignored(name))), *key[1:])
                self._git_paths = (key, found - self.extra_paths)
            return found
        if self.use_git is not False:
            try:
                # Filter private runtime trees before Git walks them. These exclusions
                # only affect untracked paths; tracked and explicitly named paths stay visible.
                exclusions = ["--exclude=.agent_control/", "--exclude=.neyvia/", "--exclude=/.cache/blood/",
                              "--exclude=/blood-publish-[0-9]*/lock." + "[a-f0-9]" * 16]
                if self._own_versions:
                    exclusions.append("--exclude=/intent-versions/")
                result = git_look.run(self.root, "ls-files", "--cached", "--others", "--exclude-standard", *exclusions, "-z",
                                      capture_output=True, timeout=10)
                self.use_git = result.returncode == 0 and bool(result.stdout)
                if self.use_git:
                    return {os.fsdecode(p) for p in result.stdout.split(b"\0") if p} | self.extra_paths
            except (OSError, subprocess.TimeoutExpired):
                self.use_git = False
        if fallback is not None or listed is not None:
            # git timed out or is absent: the scandir walk already listed this project's files (nested checkouts left
            # out). The old full os.walk re-entered every worktree, 70k extra paths each checked one by one (7 Dec).
            names = fallback if fallback is not None else listed
            return {p for p in names if not _blood_scratch(p)} | self.extra_paths
        paths = set(self.extra_paths)
        for folder, directories, names in os.walk(self.root, followlinks=False):
            directories[:] = [d for d in directories if d not in SKIP and not _private_path(d)
                              and not (Path(folder) / d).is_symlink()]
            paths.update((Path(folder) / name).relative_to(self.root).as_posix() for name in names)
        return {p for p in paths if not _blood_scratch(p)} | self.extra_paths

    def _in_ignored(self, name):
        cut = name.find("/")
        while cut > 0:
            if name[:cut] in self._ignored:
                return True
            cut = name.find("/", cut + 1)
        return False

    def _ignored_folders(self, listed, found):
        """Folders the next walks need not enter: git's own rules exclude the folder itself (so nothing in it can count
        as this project's work) and git holds no file in it. A project with a large build folder or dataset spent nearly
        all of every scan there. Asked again whenever git is, that is when a file appears or goes, or .gitignore or the
        index changes. A file a tool names in such a folder is still looked at."""
        folders = set(self._ignored)
        if len(listed.keys() - found) > MANY_IGNORED:
            folders |= _folders(listed)
        folders -= _folders(found - self.extra_paths)
        if not folders:
            return frozenset()
        try:
            # Not `ls-files --ignored --directory`: that also names a folder that only happens to hold ignored files.
            result = git_look.run(self.root, "check-ignore", "-z", "--stdin", capture_output=True, timeout=10,
                                  input=b"".join(os.fsencode(folder) + b"\0" for folder in sorted(folders)))
        except (OSError, subprocess.TimeoutExpired):
            return frozenset()
        if result.returncode != 0:
            return frozenset()
        named = {os.fsdecode(folder) for folder in result.stdout.split(b"\0") if folder}
        return frozenset(folder for folder in named if folder.rpartition("/")[0] not in named)

    def _hash(self, path):
        try:
            target = self.root / path
            if not target.exists():
                return "deleted"
            limit = DATA_HASH_BYTES if target.suffix.lower() in DATA_SUFFIXES else READBACK_BYTES
            if target.stat().st_size > limit or not self._safe(path) or not target.is_file():
                return "unreadable"
            with target.open("rb") as stream:
                return hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError:
            return "unreadable"

    def _stats(self):
        """One scandir walk: size and mtime come with the directory listing (no per-file syscall on Windows), and
        symlinked folders and files are never entered, so walk-found paths need only the name checks."""
        found, root, besides = {}, str(self.root), {}
        cut, stack = len(root) + 1, [root]
        while stack:
            folder = stack.pop()
            # Another checkout inside this one (a Claude Code worktree under .claude/worktrees, a submodule, a cloned
            # tool) is never this project's files: git lists it as one folder, and a path named in it is still
            # stat'ed directly by _scan. Walking it cost 8 s per scan in the Neyvia checkout (44k of 75k files).
            try:
                with os.scandir(folder) as listing:
                    entries = list(listing)
            except OSError:
                continue
            # Use the same directory listing for the checkout boundary. A
            # separate stat(".git") per folder cost thousands of system calls.
            if folder != root and any(os.path.normcase(e.name) == ".git" for e in entries):
                besides[folder[cut:].replace(os.sep, "/")] = False
                continue
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if getattr(entry, "is_junction", lambda: False)():
                            besides[entry.path[cut:].replace(os.sep, "/")] = True
                            continue
                        if self._own_versions and folder == root and entry.name == "intent-versions":
                            continue
                        if (entry.name not in WALK_SKIP and not _private_path(entry.name)
                                and not (self._ignored and entry.path[cut:].replace(os.sep, "/") in self._ignored)):
                            stack.append(entry.path)
                        elif entry.name not in {".git", ".neyvia", ".agent_control"}:
                            besides[entry.path[cut:].replace(os.sep, "/")] = False
                    elif entry.is_file(follow_symlinks=False):
                        stat = entry.stat(follow_symlinks=False)
                        found[entry.path[cut:].replace(os.sep, "/")] = (stat.st_mtime_ns, stat.st_size)
                    elif entry.is_symlink():
                        besides[entry.path[cut:].replace(os.sep, "/")] = True
                except OSError:
                    continue
        for name in self._besides.keys() ^ besides.keys():
            self._links.pop(name, None)  # a link came or went there
        self._besides = besides
        return found

    def _other_spelling(self, path, listed, names):
        """The name in ``listed`` that these disks take for the same file as ``path``. ``names`` is filled once per scan."""
        from .chat_changes import _key
        if not names:
            names.update((_key(name), name) for name in listed)
        return names.get(_key(path))

    def _named_safe(self, relative):
        return not (_private_path(relative) or ".neyvia" in relative.split("/") or SECRET_NAME.search(relative))

    def _close_watch(self):
        if self._watch is not None:
            self._watch.close()
            self._watch = None

    def _scan_known(self):
        """The step's own files, without a walk: those a tool named and those this turn already changed."""
        for path in sorted(self.extra_paths | self.files.keys()):
            try:
                stat = (self.root / path).stat()
                now = (stat.st_mtime_ns, stat.st_size) if (self.root / path).is_file() else None
            except OSError:
                now = None
            if now != self.metadata.get(path):
                self._changed(path)
                self.metadata[path] = now

    def _note_read(self, paths, whole):
        """Files a tool only read and no scan had listed. One that a whole scan leaves out too (git ignores it) and that
        was last touched before this turn is as it was: from here it is watched. Any other one counts as changed."""
        self.extra_paths.update(paths)
        for path in paths:
            try:
                stat = (self.root / path).stat()
            except OSError:
                continue
            if whole and path not in self.metadata and max(stat.st_mtime_ns, stat.st_ctime_ns) < self.began_ns:
                self.metadata[path] = (stat.st_mtime_ns, stat.st_size)
                self.baseline.add(path)
        if any(path not in self.metadata for path in paths):
            self._scan_known()

    def _too_much(self, runs):
        """Whether the scans have taken more of this turn than they may. They run again once the turn has gone on for
        a while, and the scan at the end is never left out."""
        share = SCAN_SHARE_RUNS if runs else SCAN_SHARE
        if self.scan_spent <= SCAN_BUDGET_S or self.scan_spent <= share * (time.perf_counter() - self.began):
            return False
        if not self.scans_left_out:
            log.warning("turn_completion: scans of %s took %.1f s of this turn; some steps now look only at named files and "
                        "files already changed, and the whole folder is looked at again at the end", self.root, self.scan_spent)
        self.scans_left_out += 1
        return True

    def _scan(self, *, initial=False, final=False, runs=False):
        """Whether the files are now known as the whole folder has them, not only the step's own."""
        if self.scan_off and not (initial or final):
            self._scan_known()
            return False
        began, looked = time.perf_counter(), time.perf_counter_ns()
        try:
            if self._watch is not None:
                try:
                    if not final and self.extra_paths == self._watched_extras and self._watch.unchanged():
                        self.reused_scans += 1
                        self._looked = looked
                        return True
                except Exception:
                    self._can_watch = False
            if not (initial or final) and self._too_much(runs):
                self._scan_known()
                return False
            self._close_watch()
            if final and self._ignored:
                self._git_paths = None  # what no walk entered is asked of git once more before the turn is judged
            if self._can_watch and not final:
                try:
                    self._watch = _CheckoutWatch(self.root, self._own_versions)
                    self._watched_extras = frozenset(self.extra_paths)
                except Exception:
                    self._can_watch = False  # optional Windows optimization
            self._scan_once(initial=initial)
            self._looked = looked
            return True
        except Exception:
            self._close_watch()
            raise
        finally:
            spent = self.last_scan = time.perf_counter() - began
            self.scan_spent += spent
            if spent > SCAN_BUDGET_S and not self.scan_off:
                self._close_watch()
                self.scan_off = True
                log.warning("turn_completion: a scan of %s took %.1f s; later steps record only named file changes",
                            self.root, spent)

    def _scan_once(self, *, initial=False):
        # A 3,000-file checkout took 4-5 s per scan with a stat, is_file, symlink walk and resolve per file; this is
        # one listing walk, and the full _safe check only for paths the walk did not see.
        current, inventory = {}, None
        if initial and self._watch is not None and self.use_git is not False and (self.root / ".git").exists():
            # The first Git inventory and metadata walk are independent disk
            # reads. Join both before any tool can receive its baseline.
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="turn-inventory") as pool:
                pending = pool.submit(self._paths, fallback=())
                listed = self._stats()
                inventory = pending.result()
            # If files appeared while Git enumerated, do not cache a partial list.
            try:
                if not self._watch.unchanged():
                    inventory = None
            except Exception:
                inventory = None
        else:
            listed = self._stats()
        spelled, names = {}, {}
        for raw in self._paths(listed, inventory=inventory) | self.metadata.keys():
            if not os.path.isabs(raw) and not self._named_safe(raw):
                continue  # .neyvia state, private or secret-named: _safe would refuse it too, after several stats
            if raw in listed:
                path = raw
                current[path] = listed[raw]
            else:
                path = self._safe(raw)
                if not path:
                    if self.changes is not None and self.metadata.get(raw):
                        self.changes.changed(raw, self.metadata[raw], True, self._looked)  # a link took its place, or its folder's
                    continue
                if path in listed:
                    current[path] = listed[path]
                else:
                    try:
                        stat = (self.root / path).stat()
                        if not (self.root / path).is_file():
                            if self.changes is not None and self.metadata.get(path):
                                self.changes.changed(path, self.metadata[path], True, self._looked)  # a folder did
                            continue
                        current[path] = (stat.st_mtime_ns, stat.st_size)
                        if sys.platform in ("darwin", "win32") and (other := self._other_spelling(path, listed, names)) \
                                and os.path.samefile(self.root / path, self.root / other):
                            spelled[path] = other
                            if self.changes is not None and self._spelled.get(path) != other:
                                self.changes.respelled(path, other, self._looked)
                    except OSError:
                        current[path] = None
            if not initial and current[path] != self.metadata.get(path):
                self._changed(path)
        self.metadata, self._spelled = current, spelled
        self._besides_was = {name: listed[name] for name in listed.keys() - current.keys() - set(spelled.values())}
        self._besides.update(dict.fromkeys(self._besides_was, False))
        if self.changes is not None:
            self.changes.besides(self._besides, self._besides_was, self._looked)

    def _changed(self, path):
        digest = self._hash(path)
        known = path in self.metadata or path not in self.extra_paths  # else no scan had listed it: it may have changed long ago
        self._seen.setdefault(path, []).append((self._looked if known else 0, time.perf_counter_ns(), digest))
        if self.changes is not None:
            self.changes.changed(path, self.metadata.get(path), known, self._looked)
        if digest == "deleted" and path not in self.baseline:
            # Created and removed within the turn (a check's temp files): nothing changed, nothing to verify.
            self.files.pop(path, None)
        elif digest != self.files.get(path):
            self.files[path] = digest
            self.calls.append(self._call("edit", file=path))

    def _changed_by_others(self):
        """Changed files that this turn is known not to have changed: another run, or the person, left each of the versions
        seen here, and nothing of this turn that could have written them ran meanwhile. Whatever cannot be told counts as
        this turn's own and stays checked."""
        found = {}
        if self.unsure:
            return found
        for path, digest in self.files.items():
            seen = self._seen.get(path)
            if not seen or path in self.own_edits or digest == "unreadable" or seen[-1][2] != digest:
                continue
            with _EDITS_LOCK:
                edits = list(_EDITS.get(os.path.normcase(str(self.root / path)), ()))
            if any(who == self.run_id for who, _, _ in edits):
                continue
            if all(any(since <= at and left == now for _, at, left in edits)
                   and not any(start <= until and (end is None or end >= since) for start, end in self._writers)
                   for since, until, now in seen):
                found[path] = digest
        return found

    def _may_write(self, name, data):
        """Whether a tool may write files it does not name: "no", "while it runs" or "from then on"."""
        arguments = _object(data.get("input"))
        command = data.get("command") or arguments.get("command") or arguments.get("cmd")
        if command and (SHELL_TOOL.search(name) or data.get("command")):
            inner = _inner(str(command))
            if data.get("readback") or LOOKS.fullmatch(inner):
                return "no"
            return "from then on" if (arguments.get("run_in_background") or data.get("background") or STAYS_OPEN.search(inner)
                                      or WENT_ON.search(str(data.get("output") or "")[:400])) else "while it runs"
        if READ_ONLY_TOOL.search(name) and not CHANGES.search(name) or CHANGES_NOTHING.search(name) or FILE_EDIT.search(name):
            return "no"
        return "from then on"

    @staticmethod
    def only_looks(name):
        """Whether this tool changes no file, by its name."""
        return bool(READ_ONLY_TOOL.search(name) and not CHANGES.search(name) or CHANGES_NOTHING.search(name))

    @staticmethod
    def _call(tool, **fields):
        return {"tool": tool, "status": "completed", "file": "", "command": "", "output": "", "error": "", "atNs": time.perf_counter_ns(), **fields}

    def observe_codex(self, method, params):
        item = params.get("item") or {}
        if item.get("type") == "agentMessage" and method == "item/completed" and item.get("phase") != "commentary":
            self.answer = str(item.get("text") or "")
        if method not in {"item/started", "item/completed"}:
            return
        kind = item.get("type")
        if kind in {"agentMessage", "reasoning", "userMessage", "plan", "todoList"}:
            return  # words, not tools: they change no file, so no rescan (each one cost a full scan)
        paths = [c.get("path") for c in item.get("changes", []) if isinstance(c, dict) and c.get("path")]
        self.observe({"tool": item.get("tool") or item.get("name") or kind,
            "callId": item.get("callId") or item.get("id"),
            "status": "started" if method == "item/started" else (
                "error" if item.get("error") or item.get("status") in {"failed", "declined"} else "completed"),
            "input": item.get("arguments") or item.get("input") or {}, "files": paths,
            "command": item.get("command"), "exitCode": item.get("exitCode"),
            "output": item.get("aggregatedOutput") or item.get("result") or item.get("output"),
            "error": item.get("error")})
        # Codex can write before the concurrent starting scan reaches this
        # directory. The scan then sees identical metadata on both passes.
        # Use a completed patch to name the file, and read its actual bytes.
        if (kind == "fileChange" and method == "item/completed"
                and item.get("status") == "completed" and not item.get("error")):
            for change in item.get("changes") or []:
                if not isinstance(change, dict) or not change.get("path") or not change.get("diff"):
                    continue
                patch = change.get("kind")
                if not isinstance(patch, dict) or patch.get("type") not in {"add", "update"} or patch.get("move_path"):
                    continue  # after a removal or move, a new file at that name can belong to somebody else
                path = self._safe(change["path"])
                if path in self.baseline and path not in self.files and (self.root / path).is_file():
                    self._changed(path)
                    note_edit(self.run_id, self.root / path, self.files[path])

    def observe(self, data):
        """Consume full tool envelopes before display clipping; never accept model-authored evidence fields."""
        started, clock = time.perf_counter(), time.time_ns()
        try:
            self._observe(data)
        finally:
            self.overhead_ms += (time.perf_counter() - started) * 1000
            if self.changes is not None:
                self.changes.busy = (clock, time.time_ns())

    def _observe(self, data):
        identity = str(data.get("callId") or data.get("itemId") or "")
        if data.get("status") == "started":
            # A command's evidence needs the files as they were when it started (edits made outside any observed tool
            # included); other tools reuse the snapshot of the last mutating completion.
            name = str(data.get("tool") or "")
            asked = _object(data.get("input"))
            command = data.get("command") or asked.get("command") or asked.get("cmd")
            if self.changes is not None:
                self.changes.begin(identity, name, asked, command, reported=not data.get("here"))
            if command or SHELL_TOOL.search(name) or self.changes is not None and self.changes.look_first(name):
                self._scan(runs=_runs(command))
            if self.changes is not None:
                self.changes.settle()
            self.pending[identity] = {**data, "startFiles": dict(self.files)}
            if self._may_write(name, data) != "no":
                self.pending[identity]["writer"] = writer = [data.get("atNs") or time.perf_counter_ns(), None]
                self._writers.append(writer)
            return
        if self.changes is not None:
            self.changes.end(identity)  # before the look below: what is written during that look is somebody else's
        data = {**self.pending.pop(identity, {}), **{k: v for k, v in data.items() if v is not None}}
        arguments = _object(data.get("input"))
        name = str(data.get("tool") or "")
        if name.endswith("neyvia_native_call"):
            name = str(arguments.get("tool_id") or name)
            arguments = _object(arguments.get("arguments_json"))
        paths = list(data.get("files") or [])
        for key in ("path", "filePath", "file_path"):
            if arguments.get(key):
                paths.append(arguments[key])
        safe_paths = [p for p in (self._safe(p) for p in paths) if p]
        if (not READ_ONLY_TOOL.search(name) or CHANGES.search(name)) and not data.get("readback"):
            self.own_edits.update(safe_paths)
        may_write, writer = self._may_write(name, {**data, "input": arguments}), data.get("writer")
        if may_write == "no":  # known only now, for a tool called through another one
            self._writers = [row for row in self._writers if row is not writer]
        else:
            if writer is None:  # its start was not seen
                writer = [0, None]
                self._writers.append(writer)
            writer[1] = time.perf_counter_ns() if may_write == "while it runs" else None
        only_read = [p for p in safe_paths if p not in self.extra_paths | self.metadata.keys()] if READ_ONLY_TOOL.search(name) else []
        self.extra_paths.update(p for p in safe_paths if p not in only_read)
        if not READ_ONLY_TOOL.search(name) or safe_paths:
            whole = self._scan(runs=_runs(data.get("command") or arguments.get("command") or arguments.get("cmd")))
            self._note_read(only_read, whole)
        if self.changes is not None:
            self.changes.settle()
        error = data.get("error")
        output = data.get("output") or ""
        parsed = _object(output)
        # MCP content wraps native JSON; unwrap it without trusting prose claims.
        if isinstance(parsed.get("content"), list):
            parsed = _object("\n".join(c.get("text", "") for c in parsed["content"] if isinstance(c, dict)))
        replayed = parsed.get("duplicateSuppressed") is True
        if parsed.get("ok") is False or parsed.get("isError") is True:
            error = error or parsed.get("error") or "tool failed"
        for _ in range(8):
            inner = parsed.get("toolResult") or (parsed.get("result") if "tool" in parsed else None) or parsed.get("structuredContent")
            if not isinstance(inner, dict):
                break
            parsed = inner
        if parsed.get("timedOut") or parsed.get("captureIncomplete") or parsed.get("ok") is False:
            error = error or "Command failed or capture incomplete"
        exit_code = data.get("exitCode", parsed.get("exitCode", parsed.get("exit_code")))
        if exit_code is None:
            match = re.search(r"(?:Process exited with code|exit code[: ]+)\s*(-?\d+)", str(output), re.I)
            exit_code = int(match[1]) if match else None
        failed = bool(error) or data.get("status") in {"failed", "error"} or (isinstance(exit_code, int) and exit_code != 0)
        if FILE_EDIT.search(name) and not failed and not replayed:
            for path in safe_paths:
                note_edit(self.run_id, self.root / path, self.files.get(path))
        command = str(data.get("command") or arguments.get("command") or arguments.get("cmd") or "")
        shell = name in {"commandExecution", "command_execution", "shell", "bash", "exec_command", "terminal.exec", "neyvia_terminal_exec"} or name.endswith(("terminal.exec", "shell_command"))
        if not shell and parsed:
            from .native_tools import _receipt_arguments
            sensitive = bool(re.search(r"vault|password|credential|secret|auth", name, re.I) or
                             any(SECRET_NAME.search(str(arguments.get(key) or '').replace('\\', '/'))
                                 for key in ('path', 'filePath', 'file_path')))
            safe_args = _receipt_arguments({}, arguments)
            result = '[sensitive contents withheld]' if sensitive else json.dumps(_receipt_arguments({}, parsed), ensure_ascii=False, default=str)
            if len(result) > 1800:
                result = result[:1800] + ' [truncated; not a complete result]'
            subject = json.dumps([name, safe_args], sort_keys=True, default=str)
            self.observed_tools = [row for row in self.observed_tools if row['subject'] != subject][-31:] + [
                self._call('native', name=name, subject=subject, arguments=safe_args,
                           status='error' if failed else 'replayed' if replayed else 'completed', output=result)]
        if shell and command:
            inner = _inner(command)
            runs = _runs(command)
            # A failed copy, archive, hash or `git diff --no-index` (exit 1 means "differs") ran no check: no failed run.
            if runs or (not failed and any(p in command or Path(p).name in command for p in self.files)):
                self.calls.append(self._call("shell", command=strip_secrets(command)[:2000], exit=exit_code,
                    status="error" if failed else "completed", output=strip_secrets(str(output))[-3000:], error=strip_secrets(str(error or ""))))
                forwarded = set()
                text = self._check_text(inner, forwarded) if runs else inner
                covered = [p for p in self.files if (p in forwarded or self._names(p, text) or PROJECT_CHECK.search(inner))
                           and (runs if coach.CODE_SUFFIX.search(p) else True)]
                if covered and "startFiles" in data and data["startFiles"] != self.files:
                    covered = self._entries_with_new_data(inner, data["startFiles"])
                if not failed and not replayed and exit_code == 0 and output and covered:
                    self.checks.append({"runId": self.run_id, "callId": identity, "kind": "command",
                        "command": strip_secrets(command)[:1000], "exitCode": 0,
                        "output": strip_secrets(str(output))[-1500:], "files": {p: self.files[p] for p in covered}})
            elif not replayed:
                self.seen_commands = self.seen_commands[-39:] + [self._call("shell", command=strip_secrets(command)[:600], exit=exit_code,
                    status="error" if failed else "completed", output=strip_secrets(str(output))[-1200:])]
        if failed and (name in coach.EDIT_TOOLS or name == "fileChange" or "write" in name or "patch" in name):
            for path in safe_paths or [""]:
                self.calls.append(self._call("edit", file=path, status="error", error=strip_secrets(str(error or output))[-1500:]))
        if not replayed and ("preview" in name or "browser" in name):
            self._observe_ui(name, arguments, parsed, identity, failed, output)

    def _entries_with_new_data(self, command, before):
        """A successful Node chain can create data while checking its own unchanged entry files.

        Only the directly executed scripts get credit. New data still needs its own
        readback. An edited input, replacement, deletion or new code needs another check.
        """
        if not isinstance(before, dict) or not before:
            return []
        entries = []
        for part in command.split("&&"):
            match = re.fullmatch(r"node[ \t]+(?:\./)?([\w./-]+\.(?:js|mjs|cjs))", part.strip())
            if not match or before.get(match[1]) in {None, "deleted", "unreadable"} or not self._safe(match[1]):
                return []
            entries.append(match[1])
        added = self.files.keys() - before.keys()
        if not added or any(self.files.get(p) != digest for p, digest in before.items()):
            return []
        for path in added:
            if (path in self.baseline or self.files[path] in {"deleted", "unreadable"}
                    or Path(path).suffix.lower() not in DATA_SUFFIXES | {".bin", ".txt", ".csv", ".jsonl"}):
                return []
        return entries

    @staticmethod
    def _names(path, text):
        """A check names a file by path or name, or imports it as a module: `from store.orders import`, `-m store.main`,
        `require('./cache')`. No word boundary before from/import: a snippet inside PowerShell reads "`nfrom store...".
        """
        if path in text or Path(path).name in text:
            return True
        module = Path(path).with_suffix("").as_posix().replace("/", ".")
        module = module[:-len(".__init__")] if module.endswith(".__init__") else module
        parent, _, stem = module.rpartition(".")
        pattern = (r"(?:from|import)\s+" + re.escape(module) + r"\b|-m\s+" + re.escape(module) + r"\b"
                   + r"|['\"`](?:[^'\"`\s]*/)?" + re.escape(Path(path).with_suffix("").name) + r"(?:\.\w+)?['\"`]")
        if parent:
            pattern += r"|from\s+" + re.escape(parent) + r"\s+import\s+[^\n;]*\b" + re.escape(stem) + r"\b"
        return bool(re.search(pattern, text))

    def _forwarded_modules(self, entry, source):
        """One local ESM hop: a test imports a module that only re-exports another module.

        Accept a leading block of static imports and a single unconditional re-export.
        Never add arbitrary module text to the filename heuristic, or search dependencies.
        """
        for line in source.splitlines()[:32]:
            line = line.strip()
            if not line or line.startswith("//"):
                continue
            if len(line) > 512:
                break
            match = re.fullmatch(r"""import\s+[\w$*,{}\t ]+from\s*(['"])([^'"\\]+)\1;?""", line)
            if not match:
                break
            spec = match[2]
            if not re.fullmatch(r"\./[\w./-]+\.m?js", spec) or ".." in spec.split("/"):
                continue
            bridge = entry.parent / spec
            try:
                if (not self._safe(bridge) or bridge.resolve() != bridge or not bridge.is_file()
                        or bridge.stat().st_size > 4096):
                    continue
                export = re.fullmatch(
                    r"""export\s*(?:\*|\{[\w$,\s]+\})\s*from\s*(['"])(\./[\w./-]+\.m?js)\1;?""",
                    bridge.read_text(encoding="utf-8").strip())
                if export and ".." not in export[2].split("/"):
                    destination = bridge.parent / export[2]
                    relative = self._safe(destination)
                    if relative and destination.resolve() == destination and destination.is_file():
                        yield relative
            except (OSError, ValueError, RuntimeError):
                continue

    def _check_text(self, command, forwarded=None):
        """The command plus the scripts it runs: a check kept in .agent_control/verify.cjs still shows what it exercises."""
        from .caller_paths import on_other_server
        texts = [command]
        for token in SCRIPT_PATH.findall(command)[:8]:
            if on_other_server(token, lambda: [self.root]):
                continue  # an address in a page reads like one, and a look there would already sign in to that computer
            target = Path(token.replace("\\", "/"))
            target = target if target.is_absolute() else self.root / target
            try:
                relative = target.resolve().relative_to(self.root).as_posix()
                if (target.is_symlink() or SECRET_NAME.search(relative) or not target.is_file()
                        or target.stat().st_size > 256_000):
                    continue
                source = target.read_text(encoding="utf-8", errors="replace")
                texts.append(source)
                if (forwarded is not None and target.suffix in {".js", ".mjs"}
                        and re.fullmatch(r"node\s+(?:(?:--test|--unhandled-rejections=strict)\s+)*"
                                         + re.escape(token) + r"(?:\s*&&[^|;]*)?", command.strip())):
                    forwarded.update(self._forwarded_modules(target, source))
            except (OSError, ValueError):
                continue
        return "\n".join(texts)

    def attach_gateway(self, gateway):
        """Observe native dispatch, also inside CL, without changing SDK streaming or existing hooks."""
        original = gateway.call_native
        def call(tool_id, arguments=None, *, action_id=""):
            identity = uuid.uuid4().hex
            self.observe({"tool": tool_id, "callId": identity, "input": arguments or {}, "status": "started"})
            try:
                result = original(tool_id, arguments, action_id=action_id)
            except Exception as exc:
                self.observe({"callId": identity, "status": "failed", "error": type(exc).__name__})
                raise
            self.observe({"callId": identity, "status": "completed", "output": result})
            if getattr(self, "publish_native", False):
                from .turn_completion_journal import publish
                publish(self)
            return result
        gateway.call_native = call

    def _observe_ui(self, name, arguments, result, identity, failed, output):
        observation = result.get("observation") or _object(result.get("result")).get("observation") or {}
        url = str(result.get("url") or observation.get("url") or arguments.get("url") or "")
        action_id = str(result.get("actionId") or result.get("id") or arguments.get("actionId") or "")
        status = result.get("status")
        if status in {"queued", "sent", "running", "pending"}:
            self.browser_pending[action_id] = (name, arguments)
            return
        if name.endswith((".receipt", ".wait")) and action_id in self.browser_pending:
            if status != "done":
                return
            name, arguments = self.browser_pending.pop(action_id)
        if (status not in {None, "done", "completed", "ok", "live", "success", "passed"}
                or result.get("error") or result.get("cached") or arguments.get("cached")
                or result.get("readyState", "complete") != "complete"):
            return
        if url:
            self.ui.append({"kind": "preview", "url": url})
        if not failed and output:
            action = str(arguments.get("op") or arguments.get("action") or re.split(r"[._]", name.lower())[-1]).lower()
            if action in {"observe", "dom", "reader"}:
                action = "readback"
            page = str(arguments.get("tabId") or result.get("tabId") or url)
            if action in {"click", "fill", "type", "select", "press", "reload", "refresh", "snapshot", "inspect", "readback"}:
                self.browser_actions.append({"action": action, "callId": identity, "url": url,
                    "page": page, "output": strip_secrets(str(output))[-2000:], "files": dict(self.files)})
            if action in {"snapshot", "inspect", "readback"}:
                reloads = [n for n, a in enumerate(self.browser_actions) if a["action"] in {"reload", "refresh"}]
                reload_index = reloads[-1] if reloads else -1
                interactions = [a for a in self.browser_actions[:max(0, reload_index)]
                                if a["action"] in {"click", "fill", "type", "select", "press"} and a["page"] == page]
                if (interactions and interactions[-1]["files"] == self.files
                        and all(a["files"] == self.files and a["page"] == page for a in self.browser_actions[reload_index:])):
                    self.checks.append({"runId": self.run_id, "callId": identity, "kind": "ui-interaction-reload",
                        "url": url, "readback": strip_secrets(str(output))[-2000:],
                        "actions": self.browser_actions[-12:], "files": dict(self.files)})
        # Native preview.taste returns the actual policy-scoped journey steps.
        journey = result.get("journey") or result
        steps = journey.get("steps") or journey.get("results") or []
        if not failed and journey.get("passed") is True and isinstance(steps, list):
            actions = [str(s.get("action") or s.get("kind") or s.get("type") or "").lower() for s in steps if isinstance(s, dict)]
            interacted = any(a in {"click", "fill", "type", "select", "press"} for a in actions)
            reloaded = any(a in {"reload", "refresh"} for a in actions)
            readback = journey.get("observations") or journey.get("expectations") or journey.get("readback")
            if interacted and reloaded and readback:
                self.checks.append({"runId": self.run_id, "callId": identity, "kind": "ui-interaction-reload",
                    "url": url, "readback": strip_secrets(json.dumps(readback))[:2000], "files": dict(self.files)})

    def assess(self, output, *, reported="completed", cl=None, pending=False, failure=False):
        started = time.perf_counter()
        if not getattr(self, "publish_native", False):
            from .turn_completion_journal import merge
            merge(self)
        self._scan(final=True)  # independently re-read at the acceptance boundary
        if self.changes is not None:
            self.changes.settle(last=True)
        others = self._changed_by_others()
        files = {p: h for p, h in self.files.items() if p not in others}
        calls = [c for c in self.calls if not (c["tool"] == "edit" and c["file"] in others)]
        attempt = {"calls": calls, "final": output, "finishes": ["stop"], "errors": []}
        issues = coach.assess(attempt, reviewed=True)
        issues = [i for i in issues if i["code"] not in {"stopped", "unverified"}]
        last_edit = max((n for n, call in enumerate(calls) if call["tool"] == "edit" and call["status"] == "completed"), default=-1)
        for call in calls[last_edit + 1:]:
            if call["tool"] == "edit" and call["status"] == "error" and not call["file"]:
                issues.append({"code": "edit-failed", "file": "(unreported path)", "evidence": call["error"]})
        # Many checks share the same inputs. Read each again once per assessment.
        current_hash = cache(self._hash)
        current = [c for c in self.checks if c["runId"] == self.run_id and c["files"]
                   and all(h != "unreadable" and current_hash(p) == h for p, h in c["files"].items() if p in files)]
        cl_ok = bool(cl and cl.get("active") and cl.get("status") == "completed"
                     and cl.get("goalChecks") and all(c.get("passed") and c.get("observed") for c in cl["goalChecks"]))
        current += self._harness_readbacks(current, files)
        missing = [p for p in files if not any(p in c["files"] for c in current)]
        if missing and not cl_ok:
            issues.append({"code": "unverified", "files": sorted(missing)[:20], "claimed": bool(coach.CLAIM.search(output))})
        if cl and cl.get("active") and not cl_ok:
            issues.append({"code": "acceptance", "evidence": cl.get("reason") or "Current CL observers did not pass"})
        preview_exists = bool(self.ui) or any(Path(p).suffix.lower() in {".html", ".htm"} and (self.root / p).is_file() for p in files)
        if any(UI.search(p) for p in files) and preview_exists and not any(c["kind"] == "ui-interaction-reload" for c in current):
            issues.append({"code": "ui-readback", "evidence": "Preview exists: exercise a real control, reload, and read the resulting state"})
        claimed = bool(CLAIM.search(output)) and not re.search(r"\bno (?:code )?changes (?:were |are )?(?:needed|made|required)\b", output, re.I)
        if claimed and not files and not cl_ok:
            issues.append({"code": "unsupported-claim", "evidence": "A completion claim has no current output evidence"})
        applicable = bool(files or claimed or (cl and cl.get("active")))
        outcome = ("failed" if failure or any(i["code"] in {"failed-run", "edit-failed", "shell"} for i in issues)
                   else "unverified" if issues else "not_applicable" if pending or not applicable else "done")
        self.overhead_ms += (time.perf_counter() - started) * 1000
        return {"schema": "neyvia.turn-completion/v1", "runId": self.run_id, "reportedOutcome": reported,
            "verifiedOutcome": outcome, "doneStatus": "ok" if outcome == "done" else outcome,
            "applicable": applicable, "issues": issues, "changedFiles": files, **({"changedByOthers": others} if others else {}),
            "evidence": current, "clReadback": cl if cl and cl.get("active") else None,
            "repairAttempts": self.repairs, "repairReasons": self.repair_reasons, "overheadMs": round(self.overhead_ms + getattr(self, "native_overhead_ms", 0), 3),
            "extraModelCalls": 0 if not self.repairs else None, "verificationModelCalls": 0, "verificationTokens": 0}

    def _harness_readbacks(self, current, files):
        """Data and prose edits are checked here, with no model call: data files must parse, other non-code files must
        exist, be readable and be non-empty. Code still needs a command that exercises it."""
        checks = []
        for path, digest in files.items():
            if digest == "unreadable" or any(path in c["files"] for c in current):
                continue
            suffix = Path(path).suffix.lower()
            if coach.CODE_SUFFIX.search(path) and suffix not in DATA_SUFFIXES:
                continue
            try:
                target = self.root / path
                if target.stat().st_size > READBACK_BYTES:
                    continue  # large data needs a check that ran
                text = target.read_bytes()
                if suffix == ".json":
                    json.loads(text.decode("utf-8-sig"))
                elif suffix == ".toml":
                    import tomllib
                    tomllib.loads(text.decode("utf-8-sig"))
                elif suffix in {".yaml", ".yml"}:
                    try:
                        import yaml
                    except ImportError:
                        yaml = None
                    if yaml is not None:
                        yaml.safe_load(text.decode("utf-8-sig"))
                elif not text.strip():
                    continue
            except Exception:  # unreadable, or a data file that does not parse: no harness evidence
                continue
            checks.append({"runId": self.run_id, "callId": "harness-readback", "kind": "harness-readback",
                           "parsed": suffix in DATA_SUFFIXES, "files": {path: digest}})
        return checks

    def repair_prompt(self, receipt, *, allowed=True):
        if (not allowed or self.repairs or not receipt["applicable"]
                or receipt["verifiedOutcome"] not in {"failed", "unverified"}):
            return None
        self.repairs += 1
        self.repair_reasons.append({"outcome": receipt["verifiedOutcome"], "issues": receipt["issues"][:5],
                                    "changedFiles": sorted(receipt["changedFiles"])[:20]})
        known = [i for i in receipt["issues"] if i["code"] in {"unverified", "failed-run", "edit-failed", "shell"}]
        extra = [i["evidence"] for i in receipt["issues"] if i not in known]
        return (coach.continuation(known) + "\n" + "\n".join(extra)
                + "\nContinue only this same authorized task in this session. Do not broaden authority or repeat completed effects. "
                  "This is the single completion repair; if evidence remains missing or failing, report the gap honestly.")


def apply_completion(receipt, completion):
    """Attach independent reported/verified outcomes without rewriting transport history."""
    receipt.update(turnCompletion=completion, reportedOutcome=completion["reportedOutcome"],
                   verifiedOutcome=completion["verifiedOutcome"], doneStatus=completion["doneStatus"])
    if completion["applicable"] and completion["verifiedOutcome"] in {"failed", "unverified"}:
        if receipt.get("status") == "completed":
            receipt["status"] = "incomplete"
        gap = "; ".join(i.get("evidence") or i["code"] for i in completion["issues"])
        receipt["output"] = str(receipt.get("output") or "") + "\n\nCompletion " + completion["verifiedOutcome"] + ": " + gap
    return receipt
