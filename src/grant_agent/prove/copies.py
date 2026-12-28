"""Isolated copies of a project, where neyvia.prove runs a check without touching the person's files.

A copy holds the files as they are on disk now (tracked, plus new ones git does not ignore; a folder without git is
walked). It is made by copying files, not by ``git worktree add``: on the Neyvia checkout (10,805 files, busy PC) git
took 69 s and a threaded copy about 1.4 ms a file, and nothing is written into the person's ``.git``. The copy gets
its own small ``.git`` that borrows the real object store, so a check that calls git still works.

Three rules hold everywhere here:
* the person's checkout is only ever read;
* dependency folders (node_modules, .venv) are linked one entry at a time, and clean-up unlinks them, never enters them;
* every copy lives in one area folder under the temp folder with its owner's process id in it. The area goes when the
  work ends, at interpreter exit, or at the next use if its owner died.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .. import git_look
from ..agent_cleanup import remove_tree
from ..subprocess_utils import git_executable, process_is_alive

AREA = "neyvia-prove-"
# Above this many files only the parts near the change and the check are copied (the rest is named in the result).
FULL_COPY_FILES = 3000
MAX_FILES = 40_000
DISK_RESERVE = 1024 ** 3
DEPENDENCIES = ("node_modules", ".venv", "venv")
# Caches a run may leave behind in a copy: they make the next run faster and never change its answer, because every
# state written here gets its own later modification second (see ``Copy.apply``).
CACHES = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache", ".vite", "target", "obj", ".gradle", ".git"}
SKIP_WALK = CACHES | set(DEPENDENCIES) | {".neyvia", ".agent_control", ".hg", ".svn"}
TOOL_CACHES = {".cache", ".vite", ".vite-temp", ".vitest", ".bin-cache"}
COPY_THREADS = 16


class ProveError(ValueError):
    """A reason the person or the agent can act on."""


def git(root, *args, check=True, text=True, stdin=None, timeout=120):
    result = git_look.run(root, *args, git=git_executable(), input=stdin, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise ProveError(result.stderr.decode("utf-8", "replace").strip()[:400] or "git " + args[0] + " failed")
    out = result.stdout
    return out.decode("utf-8", "replace") if text else out


def is_link(path) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def link_folder(source, target) -> None:
    source = os.path.realpath(source)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(source, str(target))
    else:
        os.symlink(source, target, target_is_directory=True)


class Project:
    """Where the work lives: the repository's top folder, or the folder itself when git does not hold it."""

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        if not self.folder.is_dir():
            raise ProveError(f"There is no folder at {folder}")
        self.root, self.git, self.head = self.folder, False, ""
        try:
            top, head = (git(self.folder, "rev-parse", "--show-toplevel", "HEAD", check=False).splitlines() + ["", ""])[:2]
        except (OSError, subprocess.TimeoutExpired):
            top = head = ""
        if top:
            root = Path(top).resolve()
            # A plain folder inside somebody's home-wide repository is still a plain folder.
            if root == self.folder or git(self.folder, "ls-files", "-z", "--", ".", check=False)[:1]:
                self.root, self.git, self.head = root, True, head if re.fullmatch(r"[0-9a-f]{40,64}", head) else ""
        self.name = self.root.name or "project"

    def files(self) -> list[str]:
        if self.git:
            names = git(self.root, "ls-files", "-z", "-c", "-o", "--exclude-standard", "--deduplicate").split("\0")
            return sorted({name for name in names if name and not name.startswith((".neyvia/", ".agent_control/"))})
        found, stack = [], [""]
        while stack:
            folder = stack.pop()
            with os.scandir(self.root / folder) as entries:
                for entry in entries:
                    relative = f"{folder}/{entry.name}" if folder else entry.name
                    if entry.is_junction() or entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in SKIP_WALK:
                            stack.append(relative)
                    else:
                        found.append(relative)
                        if len(found) > MAX_FILES:
                            raise ProveError(f"{self.root} holds more than {MAX_FILES:,} files and is not a git project; "
                                             "name the folder that holds the code.")
        return sorted(found)


def _styles(path: str) -> list[str]:
    """The ways a command or a program writes a folder: C:\\\\a, C:\\a, C:/a, /mnt/c/a, /c/a."""
    forward = path.replace("\\", "/")
    out = [path.replace("\\", "\\\\"), path, forward]
    drive = re.match(r"([A-Za-z]):(/.*)", forward)
    if drive:
        out += [f"/mnt/{drive[1].lower()}{drive[2]}", f"/{drive[1].lower()}{drive[2]}"]
    return list(dict.fromkeys(out))


def spellings(path: str) -> list[re.Pattern]:
    return [re.compile(re.escape(style) + r"(?![\w-])", re.I if os.name == "nt" else 0) for style in _styles(path)]


def relocate(text: str, source: Path, target: Path) -> str:
    """``text`` with the project's folder written as the copy's folder, in the same spelling."""
    for pattern, new in zip(spellings(str(source)), _styles(str(target))):
        text = pattern.sub(lambda _m, new=new: new, text)
    return text


@dataclass
class Copy:
    """One copy: ``root`` holds the project, ``temp`` is the run's own temp folder."""
    root: Path
    temp: Path
    source: Path
    manifest: dict[str, tuple[int, int]] = field(default_factory=dict)
    stamps: dict[str, tuple[int, int]] = field(default_factory=dict)  # the source's stats when it was copied
    held: dict[str, bytes | None] = field(default_factory=dict)       # files whose content a state decides
    clock: int = 0

    def path(self, relative: str) -> Path:
        return self.root / relative

    def _write(self, relative: str, data: bytes | None) -> None:
        target = self.path(relative)
        if data is None:
            target.unlink(missing_ok=True)
            self.manifest.pop(relative, None)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        # Python trusts a .pyc by the source's size and whole-second time, and build tools compare times: every write
        # gets its own later second, or a flipped `<` would run as the old byte code.
        self.clock = max(self.clock + 1, int(time.time()) + 1)
        os.utime(target, (self.clock, self.clock))
        info = target.stat()
        self.manifest[relative] = (info.st_mtime_ns, info.st_size)

    def apply(self, state: dict[str, bytes | None]) -> None:
        """Make the named files hold exactly this content; files an earlier state changed and this one does not name
        are an error, so every state names every file of the change."""
        for relative, data in state.items():
            if relative not in self.held or self.held[relative] != data:
                self._write(relative, data)
                self.held[relative] = data

    def walk(self) -> dict[str, tuple[int, int]]:
        found, stack, base = {}, [str(self.root)], len(str(self.root)) + 1
        while stack:
            try:
                entries = list(os.scandir(stack.pop()))
            except OSError:
                continue
            for entry in entries:
                try:
                    if entry.is_junction() or entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in CACHES and entry.name not in DEPENDENCIES:
                            stack.append(entry.path)
                    elif not entry.name.endswith(".pyc"):
                        info = entry.stat(follow_symlinks=False)
                        found[entry.path[base:].replace(os.sep, "/")] = (info.st_mtime_ns, info.st_size)
                except OSError:
                    continue
        return found

    def settle(self) -> dict[str, str]:
        """What the last run wrote ({path: added|changed|deleted}), put back so the next run starts clean."""
        now, wrote = self.walk(), {}
        for relative, stamp in now.items():
            if relative not in self.manifest:
                wrote[relative] = "added"
            elif self.manifest[relative] != stamp:
                wrote[relative] = "changed"
        for relative in self.manifest.keys() - now.keys():
            wrote[relative] = "deleted"
        return wrote

    def restore(self, wrote: dict[str, str]) -> None:
        for relative, how in wrote.items():
            if how == "added":
                try:
                    self.path(relative).unlink(missing_ok=True)
                except OSError:
                    pass
            elif relative in self.held:
                self._write(relative, self.held[relative])
            else:
                source = self.source / relative
                try:
                    info = source.stat()
                except OSError:
                    info = None
                if info is None or (info.st_mtime_ns, info.st_size) != self.stamps.get(relative):
                    raise ProveError(f"{relative} changed in the project while the check ran; try again when edits stop.")
                self._write(relative, source.read_bytes())


_areas: dict[str, "Copies"] = {}
_needed: dict[str, set[str]] = {}  # project -> folders a check of it turned out to read, so the next copy has them at once
_areas_lock = threading.Lock()
_swept = False


def _area_root() -> Path:
    return Path(os.environ.get("NEYVIA_PROVE_AREA") or tempfile.gettempdir())


def sweep() -> list[str]:
    """Remove areas whose owner is gone (a killed process). Only folders this module named and signed are looked at."""
    removed = []
    for area in _area_root().glob(AREA + "*"):
        try:
            owner = json.loads((area / "owner.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Unsigned: being made right now, or half removed. Old ones are ours to finish.
            try:
                if time.time() - area.stat().st_mtime < 600:
                    continue
            except OSError:
                continue
            owner = {}
        if owner.get("pid") and process_is_alive(int(owner["pid"])) and _birth(int(owner["pid"])) == owner.get("birth"):
            continue
        if not remove_tree(str(area)):
            removed.append(str(area))
    return removed


def _birth(pid: int) -> float | None:
    try:
        import psutil
        return psutil.Process(pid).create_time()
    except Exception:  # noqa: BLE001 - unknown birth compares unequal only to a recorded one
        return None


def _close_all() -> None:
    for area in list(_areas.values()):
        area.close()


atexit.register(_close_all)


class Copies:
    """The copies one piece of work uses. ``with Copies(project, near=[...]) as copies: copy = copies.add()``."""

    def __init__(self, project: Project, *, near: list[str] | None = None, hint: str = "", partial: bool = True):
        global _swept
        if not _swept:
            _swept = True
            sweep()
        self.project = project
        self.copies: list[Copy] = []
        self.area = _area_root() / (AREA + uuid.uuid4().hex[:8])
        self.left_out: dict[str, list[str]] = {}  # top folder -> its files, where a big project was copied in part
        self.brought: set[str] = set()
        self.closed = self.widened = False
        self.most_bytes: int | None = None  # how much one copy may hold, when nobody asked for it
        files = project.files()
        if partial and len(files) > FULL_COPY_FILES:
            files = self._nearby(files, near or [], hint)
        if len(files) > MAX_FILES:
            raise ProveError(f"This project has {len(files):,} files, too many to copy.")
        self.stats = self._stat(files)
        self.bytes = sum(size for _, size in self.stats.values())
        self.seconds = 0.0
        self._folders = sorted({os.path.dirname(name) for name in self.stats})
        self._links = self._dependency_folders()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()

    def _nearby(self, files: list[str], near: list[str], hint: str) -> list[str]:
        """A big checkout: take top-level files, the top folders the change or the command names, then the smallest
        other folders while there is room. What is left out is reported, never hidden."""
        groups: dict[str, list[str]] = {}
        for name in files:
            groups.setdefault(name.split("/", 1)[0] if "/" in name else "", []).append(name)
        words = hint.replace("\\", "/")
        wanted = {name.split("/", 1)[0] for name in near if "/" in name} | _needed.get(str(self.project.root), set())
        wanted |= {top for top in groups if top and re.search(r"(?<![\w-])" + re.escape(top) + r"(?![\w-])", words)}
        chosen = list(groups.pop("", []))
        for top in sorted(groups, key=lambda top: (top not in wanted, len(groups[top]))):
            if top in wanted or len(chosen) + len(groups[top]) <= FULL_COPY_FILES:
                chosen += groups[top]
            else:
                self.left_out[top] = groups[top]
        return chosen

    def _dependency_folders(self) -> list[str]:
        folders = {""} | {folder for folder in self._folders if folder + "/package.json" in self.stats
                          or folder + "/pyproject.toml" in self.stats}
        return [f"{folder}/{name}" if folder else name for folder in sorted(folders) for name in DEPENDENCIES
                if (self.project.root / folder / name).is_dir()]

    def bring(self, said: str | None = None) -> list[str]:
        """Bring in folders that were left out: those that ``said`` (a failed run's output) names, or all of them."""
        tops = [top for top in self.left_out if said is None or re.search(r"(?<![\w-])" + re.escape(top) + r"[\\/]+\w", said)]
        if tops:
            self._include([name for top in tops for name in self.left_out.pop(top)])
            self.brought.update(tops)
        return tops

    def remember(self) -> None:
        """The check passes with what was brought in: the next copy of this project starts with it."""
        if self.brought:
            _needed.setdefault(str(self.project.root), set()).update(self.brought)

    def widen(self) -> list[str]:
        """Bring in what git ignores but a check may read (a settings file, generated code): small files and folders
        only, never caches or dependencies. Used once, when the check does not pass in a clean copy."""
        if not self.project.git or self.widened:
            return []
        self.widened = True
        added, root = [], self.project.root
        for row in git(root, "ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory", check=False).split("\0"):
            name = row.rstrip("/")
            if not name or set(name.split("/")) & (SKIP_WALK | {"coverage", "logs"}) or name.endswith((".log", ".pyc")):
                continue
            found = []
            for folder, folders, names in os.walk(root / name) if row.endswith("/") else [(str(root), [], [name])]:
                folders[:] = [f for f in folders if f not in SKIP_WALK and not is_link(os.path.join(folder, f))]
                found += [os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/") for n in names]
                if len(found) > 2000:
                    break
            if found and len(found) <= 2000 and sum(os.lstat(root / one).st_size for one in found) <= 50_000_000:
                added.append(name)
                self._include(found)
        return added

    def _include(self, names: list[str]) -> None:
        """Add files of the project to this work, and to the copies that already exist."""
        new = self._stat(names)
        self._fits(sum(size for _, size in new.values()))
        self.stats.update(new)
        self.bytes += sum(size for _, size in new.values())
        linked = set(self._links)
        self._folders = sorted({os.path.dirname(name) for name in self.stats})
        self._links = self._dependency_folders()
        for copy in self.copies:
            for folder in {os.path.dirname(name) for name in new}:
                (copy.root / folder).mkdir(parents=True, exist_ok=True)
            self._copy_files(copy, list(new))
            for relative in self._links:
                if relative not in linked:
                    self._link_dependency(relative, copy)
            copy.stamps.update(new)
            for name in new:
                try:
                    info = copy.path(name).stat()
                except OSError:
                    continue
                copy.manifest[name] = (info.st_mtime_ns, info.st_size)

    def _stat(self, names: list[str]) -> dict[str, tuple[int, int]]:
        found = {}
        for name in names:
            try:
                info = os.lstat(self.project.root / name)
            except OSError:
                continue  # a sparse checkout, or deleted since the listing
            if stat.S_ISREG(info.st_mode):
                found[name] = (info.st_mtime_ns, info.st_size)
        return found

    def _fits(self, more: int = 0) -> None:
        if self.most_bytes is not None and self.bytes + more > self.most_bytes:
            raise ProveError(f"{self.project.name} was not copied: it holds {(self.bytes + more) // 1_000_000:,} MB, and a copy nobody "
                             f"asked for may hold {self.most_bytes // 1_000_000:,} MB. neyvia.prove copies it when asked.")

    def room(self) -> int:
        """How many more copies fit on the disk, keeping a reserve."""
        _area_root().mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(_area_root()).free - DISK_RESERVE
        # Small files round up to a cluster each.
        return max(0, int(free // max(1, self.bytes + 4096 * len(self.stats))))

    def add(self) -> Copy:
        if self.closed:
            raise ProveError("The copies were already removed.")
        self._fits()
        if not self.room():
            raise ProveError(f"Not enough free disk space for a copy of {self.project.name} ({self.bytes // 1_000_000:,} MB).")
        began = time.perf_counter()
        with _areas_lock:
            if str(self.area) not in _areas:
                self.area.mkdir(parents=True)
                (self.area / "owner.json").write_text(json.dumps({"pid": os.getpid(), "birth": _birth(os.getpid()),
                                                                  "project": str(self.project.root)}), encoding="utf-8")
                _areas[str(self.area)] = self
            index = len(self.copies)
            slot = self.area / str(index)
            # The folder keeps the project's own name: some projects import themselves by it.
            copy = Copy(slot / self.project.name, slot / "temp", self.project.root, stamps=dict(self.stats))
            self.copies.append(copy)
        copy.temp.mkdir(parents=True)
        copy.root.mkdir()
        for folder in self._folders:
            (copy.root / folder).mkdir(parents=True, exist_ok=True)
        self._copy_files(copy, list(self.stats))
        for relative in self._links:
            self._link_dependency(relative, copy)
        if self.project.git:
            self._borrow_git(copy)
        copy.manifest = copy.walk()
        self.seconds = max(self.seconds, time.perf_counter() - began)
        return copy

    def _copy_files(self, copy: Copy, names: list[str]) -> None:
        source, target = str(self.project.root), str(copy.root)

        def one(name: str) -> None:
            try:
                shutil.copy2(os.path.join(source, name), os.path.join(target, name))
            except FileNotFoundError:
                pass  # removed since the listing
        with ThreadPoolExecutor(COPY_THREADS) as pool:
            list(pool.map(one, names, chunksize=32))

    def _link_dependency(self, relative: str, copy: Copy) -> None:
        source, target = self.project.root / relative, copy.root / relative
        if target.exists():
            return
        if source.name != "node_modules":
            link_folder(source, target)
            return
        # One link per package instead of one for the folder: a tool's own cache then lands in the copy, and a
        # workspace package (a link back into this project) points at the copy's source, not at the real one.
        root = os.path.normcase(os.path.realpath(self.project.root))
        target.mkdir()

        def one(entry, into: Path):
            goal = into / entry.name
            if entry.is_junction() or entry.is_symlink():
                real = os.path.normcase(os.path.realpath(entry.path))
                inside = real.startswith(root + os.sep) and "node_modules" not in real[len(root):].split(os.sep)
                if inside:
                    mine = copy.root / os.path.relpath(real, root)
                    if mine.is_dir():
                        link_folder(mine, goal)
                    return
                if os.path.isdir(real):
                    link_folder(real, goal)
            elif entry.is_dir():
                if entry.name in TOOL_CACHES:
                    return
                if entry.name.startswith("@"):
                    goal.mkdir()
                    for inner in os.scandir(entry.path):
                        one(inner, goal)
                else:
                    link_folder(entry.path, goal)
            else:
                shutil.copy2(entry.path, goal)

        for entry in os.scandir(source):
            try:
                one(entry, target)
            except OSError:
                continue

    def _borrow_git(self, copy: Copy) -> None:
        """A small .git of the copy's own: same HEAD, tags and index, objects read from the real store, no remote, no
        hooks. Nothing is registered in the person's repository, so nothing can be left behind in it."""
        root = self.project.root
        paths = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", "--git-path", "index",
                    "--git-path", "shallow", check=False).splitlines()
        if len(paths) != 3 or not self.project.head:
            return
        common, index, shallow = (Path(path) for path in paths)
        own = copy.root / ".git"
        (own / "objects" / "info").mkdir(parents=True)
        (own / "refs").mkdir()
        (own / "objects" / "info" / "alternates").write_text((common / "objects").as_posix() + "\n", encoding="utf-8")
        (own / "HEAD").write_text(self.project.head + "\n", encoding="ascii")
        settings = git(root, "config", "--get-regexp", r"^(core\.(autocrlf|eol|safecrlf|ignorecase|symlinks|longpaths|filemode)"
                       r"|extensions\.objectformat)$", check=False).splitlines()
        rows = dict(line.split(" ", 1) for line in settings if " " in line)
        sha256 = rows.pop("extensions.objectformat", "") == "sha256"
        body = f"[core]\n\trepositoryformatversion = {int(sha256)}\n\tbare = false\n"
        body += "".join(f"\t{key.split('.')[1]} = {value}\n" for key, value in rows.items())
        body += "[extensions]\n\tobjectformat = sha256\n" if sha256 else ""
        (own / "config").write_text(body, encoding="utf-8")
        for source, name in ((index, "index"), (shallow, "shallow"), (common / "packed-refs", "packed-refs")):
            if source.is_file():
                shutil.copyfile(source, own / name)

    def close(self) -> list[str]:
        """Remove every copy. Links are unlinked where they stand (agent_cleanup.remove_tree), never entered."""
        if self.closed:
            return []
        self.closed = True
        errors: list[str] = []
        for attempt in range(6):  # a program that was just stopped may hold a file for a moment
            errors = remove_tree(str(self.area)) if self.area.exists() else []
            if not self.area.exists():
                break
            time.sleep(0.25 * (attempt + 1))
        if self.area.exists():
            try:  # still held by something: signed as ownerless, so the next sweep on this PC finishes it
                (self.area / "owner.json").write_text("{}", encoding="utf-8")
            except OSError:
                pass
        with _areas_lock:
            _areas.pop(str(self.area), None)
        return errors
