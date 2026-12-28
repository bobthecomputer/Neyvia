"""What Neyvia keeps inside a person's project stays private.

A chat that works in a project keeps its history, the output of its commands and what it learned in ``.agent_control``
and ``.neyvia`` there. Command output can hold what a project keeps out of Git on purpose, such as a password in
``.env``. So each of these folders carries its own ``.gitignore``: ``git add -A`` passes it by, whether the person, an
agent or Neyvia runs it, and the person's own ``.gitignore`` stays as it is. The settings a project shares with
everybody who works on it stay visible to Git. On a Mac and on Linux other accounts of the computer cannot look inside.

What was committed before stays committed: Git keeps following a file it already knows.

A project can also bring such a folder along, made by a stranger: with a link to /dev/zero that never ends, a pipe nobody
writes to, a link to a file of the person's, or a database whose tables are endless queries. So Neyvia's own files in a
project are read with ``read_plain``, made way for with ``clear_way``, and a database there is looked at with
``database_in_project``, ``plain_tables`` and ``time_limit`` before it is used. A folder that is itself a link out of the
project becomes a folder of the project again (``private_folder``).
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import logging
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time


FOLDERS = (".agent_control", ".neyvia", ".agent_runs", ".neyvia-coach")
# What a project shares from its .neyvia folder: its checks (attempts.py, chat_work_desk.py, neyvia_parallel.py), its
# hooks (native_hooks.py), its clip recipe (landing_clips.py), its app description (neyvia_application_contract.py) and
# the Blender add-on (neyvia_gamedev.py).
SHARED = ("checks.json", "parallel.json", "hooks.json", "clip.json", "app.json", "blender/")
_NOTE = "# Neyvia keeps private things here, such as chats and command output. Git leaves this folder out"
_BRIDGE_LINES = {"", "gamedev-bridge.json", "roblox/"}  # all that Neyvia itself wrote into .neyvia/.gitignore before
MOST = 1_000_000  # bytes: no list, note or settings file that Neyvia reads by itself in a project comes near this
MOST_IN_RECORD = 32_000_000  # bytes: what Neyvia learned in a project as one list; read whole, it takes many times that
MOST_IN_DATABASE = 256_000_000  # bytes: Neyvia's own records are bounded far below
_log = logging.getLogger(__name__)
_listed: set[str] = set()
_warned: set[str] = set()


def _warn(text: str, folder: Path, *, why: bool = True) -> None:
    if text + str(folder) not in _warned:  # a disk without file modes would say it at every message
        _warned.add(text + str(folder))
        _log.warning(text, folder, exc_info=why)


def _rules(name: str) -> list[str]:
    return ["/*", *("!/" + shared for shared in SHARED)] if name == ".neyvia" else ["*"]


def _shared_server() -> bool:
    """The start scripts of a NAS name the service's home folder; people share folders there on purpose."""
    home = str(os.environ.get("HOME") or "").strip()
    return sys.platform != "darwin" and bool(home) and home in {
        str(os.environ.get(name) or "").strip() for name in ("FLUXIO_RUNTIME_HOME", "SYNTELOS_RUNTIME_HOME")}


def read_plain(path: str | Path, most: int = MOST, *, follow: bool = False) -> bytes:
    """What an ordinary file holds. A device, a pipe, a file above ``most`` and, without ``follow``, a link are an OSError."""
    path = os.path.realpath(path) if follow else os.fspath(path)
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise OSError(errno.EINVAL, "This is not an ordinary file, so Neyvia did not read it", path)
    # It can have been replaced since: O_NONBLOCK does not wait at a pipe, and the open file is looked at once more.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError(errno.EINVAL, "This is not an ordinary file, so Neyvia did not read it", path)
        data = stream.read(most + 1)
    if len(data) > most:
        raise OSError(errno.EFBIG, "This file is far larger than such a file can be, so Neyvia did not read it", path)
    return data


def clear_way(path: str | Path) -> Path:
    """The place of a file of Neyvia's own, ready to be written. A link or pipe with this name goes, and what a link leads
    to stays as it is."""
    path = Path(path)
    if os.path.lexists(path) and not stat.S_ISREG(mode := os.lstat(path).st_mode) and not stat.S_ISDIR(mode):
        path.unlink()
    return path


def _same(first: str | Path, second: str | Path) -> bool:
    return os.path.normcase(os.path.realpath(first)) == os.path.normcase(os.path.realpath(second))


def lies_in(path: str | Path, folder: str | Path) -> bool:
    """Whether this file is in this folder, whatever links lead there."""
    real, inside = (os.path.normcase(os.path.realpath(each)) for each in (path, folder))
    return real == inside or real.startswith(inside.rstrip(os.sep) + os.sep)


def database_in_project(path: str | Path, project: str | Path) -> bool:
    """Whether a database can be opened here: an ordinary file of a sensible size in the project, or none yet. In
    Neyvia's own folder a link is the person's choice, for example to a larger disk."""
    size = 0
    for ending in ("", "-wal", "-shm", "-journal"):
        try:
            found = os.lstat(str(path) + ending)
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if not stat.S_ISREG(found.st_mode):
            break
        size += found.st_size
    else:
        if size <= MOST_IN_DATABASE and lies_in(path, project):
            return True
    from .native_access import is_own_folder
    return is_own_folder(project)


def read_record(path: str | Path, project: str | Path) -> bytes:
    """What Neyvia wrote down in a project as one file. Like a database: not one that leads out of the project, except in
    Neyvia's own folder, and not one that is far too large."""
    if not lies_in(path, project):
        from .native_access import is_own_folder
        if not is_own_folder(project):
            raise OSError(errno.EINVAL, "This file leads out of the project, so Neyvia did not read it", str(path))
    return read_plain(path, MOST_IN_RECORD, follow=True)


_COMPUTED = re.compile(r"\b(?:virtual|generated|as)\b", re.I)
_PLAIN_INDEX = re.compile(r"create\s+(?:unique\s+)?index\s+\S+\s+on\s+\S+?\s*\([\w\s,\"]+\)\s*", re.I)


def plain_tables(db, *names: str) -> bool:
    """Whether these names are ordinary tables; without a name, whether the database holds nothing else than ordinary
    tables and their indexes. A view, a trigger or a computed column runs what somebody else wrote."""
    rows = [(row[0], row[1], row[2]) for row in db.execute("SELECT type, name, sql FROM sqlite_master").fetchall()]
    if names:
        found = {name: (kind, sql) for kind, name, sql in rows if kind != "index"}
        return all(name in found and found[name][0] == "table" and not _COMPUTED.search(found[name][1] or "virtual") for name in names)
    return all(re.match(r"create table\b", sql or "", re.I) and not _COMPUTED.search(sql) and not re.search(r"\bcheck\b", sql or "", re.I) if kind == "table" else
               kind == "index" and (not sql or bool(_PLAIN_INDEX.fullmatch(sql))) for kind, _, sql in rows)


@contextmanager
def time_limit(db, seconds: float):
    """Stop a query (sqlite3.OperationalError) that is still running this long after the start. Waiting for another
    program that uses the database has its own limit, the ``timeout`` of the connection."""
    ends = time.monotonic() + seconds
    db.set_progress_handler(lambda: time.monotonic() > ends, 10_000)
    try:
        yield db
    finally:
        db.set_progress_handler(None, 0)


def _belongs(folder: Path, shared: Path) -> bool:
    """Whether the repository that Git uses here is this project's own, and not one that a file in it only names."""
    from .git_look import _place, run
    place = _place(str(folder))
    if place is None or not _same(place[2], shared):
        return False
    top, own, _ = place
    marker = top / ".git"
    if marker.is_symlink():
        return False
    if marker.is_dir():
        return _same(shared, marker)
    if _same(own.parent, shared / "worktrees"):  # the main repository lists each of its worktrees
        listed = read_plain(own / "gitdir").decode("utf-8", "replace").strip()
        return _same(own / listed, marker)
    if not _same(own, shared):
        return False
    said = run(folder, "config", "--file", str(shared / "config"), "--get", "core.worktree",  # a submodule
               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15).stdout.rstrip("\r\n")
    return bool(said) and _same(shared / said, top)


def leave_out(folder: Path, exclude: Path, wanted: list[str], *, own: bool = False) -> bool:
    """Add these lines to the list of ignored files that Git keeps for this computer only (info/exclude). Not through a
    link, and with ``own`` only in the project's own repository: a project can name any file of the person's there."""
    shared = Path(os.path.realpath(exclude.parent.parent))
    listed_in = os.path.normcase(os.path.realpath(exclude.parent))  # "info" can be a link itself
    if listed_in != os.path.normcase(shared / "info") or own and not _belongs(folder, shared):
        _warn("did not change the list of ignored files that %s names, because it lies outside the project", folder, why=False)
        return False
    try:
        existing = read_plain(exclude).decode("utf-8", "replace").splitlines()
    except FileNotFoundError:
        existing = []
    except OSError:
        _warn("could not read the list of files that Git ignores in %s", folder)
        return False
    if missing := next((wanted[at:] for at, line in enumerate(wanted) if line not in existing), None):  # a later rule wins
        exclude.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(exclude, flags, 0o666), "ab") as stream:
            stream.write(("\n" + "\n".join(missing) + "\n").encode("utf-8"))
    return True


def _list_in_exclude(folder: Path) -> None:
    """The person wrote a .gitignore of their own in this folder: it stays, and the rules go to the list Git keeps for
    this computer only. Their own lines still win over it."""
    if str(folder) in _listed:
        return
    from .git_look import run
    answer = run(folder.parent, "rev-parse", "--show-prefix", "--git-path", "info/exclude",
                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    if answer.returncode:
        return  # not in Git (yet)
    prefix, _, path = answer.stdout.rstrip("\r\n").partition("\n")
    base = "/" + re.sub(r"([\\*?\[])", r"\\\1", prefix.rstrip("\r") + folder.name)  # "app[1]" is a name, not a pattern
    wanted = [("!" + base + rule[1:]) if rule.startswith("!") else base + "/" + rule.lstrip("/") for rule in _rules(folder.name)]
    if leave_out(folder.parent, folder.parent / path.strip(), wanted, own=True):
        _listed.add(str(folder))


def _leave_out_of_git(folder: Path) -> None:
    ignore = folder / ".gitignore"
    rules = _rules(folder.name)
    text = "\n".join([_NOTE + (", except what a project shares." if len(rules) > 1 else "."), *rules]) + "\n"
    try:
        with ignore.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        return
    except FileExistsError:
        try:
            lines = {line.strip() for line in read_plain(ignore).decode("utf-8", "replace").splitlines()}
        except OSError:
            lines = None  # a link, a pipe or something far too large: not Neyvia's, and Git does not read it either
    if lines is None:
        _list_in_exclude(folder)
    elif lines & {"*", "/*"}:
        return
    elif lines <= _BRIDGE_LINES:
        ignore.write_text(text, encoding="utf-8", newline="\n")
    else:
        _list_in_exclude(folder)


def _links(folder: Path, deeper: int = 1) -> list[Path]:
    """The links to folders, or to nothing, in this folder and in the folders right inside it. Neyvia names its own folders
    no deeper than that; further down lie working copies with links of their own."""
    if folder.is_symlink():
        return [folder]
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_symlink():
                    if entry.is_dir() or not os.path.exists(entry.path):
                        found.append(Path(entry.path))
                elif deeper and entry.is_dir():
                    found += _links(Path(entry.path), deeper - 1)
    except OSError:
        pass  # no such folder yet, or one this account cannot read
    return found


def _keep_inside(folder: Path) -> None:
    """A project can bring this folder, or a folder in it, as a link to another place on the computer, and everything that
    Neyvia writes would land there. Such a link goes, and what it leads to stays as it is. In Neyvia's own folder, and in
    the .neyvia folder of the home folder where Neyvia keeps its tools, a link is the person's choice; a process that was
    not told where Neyvia's own folder is changes nothing."""
    project = folder.parent
    try:
        from .native_access import is_own_folder, own_state_root
        from .state_recovery import notice
    except ImportError:  # an app made with Neyvia has its own copy of this file only
        return
    if (not (own_state_root() or os.environ.get("NEYVIA_UI_STATE_ROOT")) or is_own_folder(project)
            or folder.name == ".neyvia" and _same(project, os.path.expanduser("~"))):
        return
    for link in _links(folder):
        if lies_in(link, project) or not lies_in(link.parent, project):
            continue
        target = os.path.realpath(link)
        name = link.relative_to(project).as_posix()
        try:
            link.unlink(missing_ok=True)
        except OSError:
            _warn("could not remove %s, a link to a place outside the project", link)
            continue
        _log.warning("%s was a link to %s, outside the project. The link is gone; what it leads to is unchanged", link, target)
        notice(project, name, str(link), f"The folder {name} in {project.name} was a link to a place outside the project. "
               "Neyvia now keeps its records for this project in the project itself.",
               f"The link led to {target}. Nothing there was changed. If you made the link yourself, to use another disk, "
               "move the whole project there instead.")


def private_folder(folder: str | Path, *, make: bool = True) -> Path:
    """Make one of Neyvia's folders in a project if it is missing, and keep it out of Git and closed to other accounts.
    Never stops the work: a folder that cannot be closed is used as it is, and the log says so."""
    folder = Path(folder)
    closed = os.name != "nt" and not _shared_server()
    try:
        _keep_inside(folder)
        if make:
            folder.mkdir(mode=0o700 if closed else 0o777, parents=True, exist_ok=True)
        if closed and not folder.is_symlink() and folder.is_dir() and stat.S_IMODE(folder.stat().st_mode) & 0o077:
            folder.chmod(0o700)
    except OSError:
        _warn("could not close %s to other accounts", folder)
    if folder.is_symlink() or not folder.is_dir():
        return folder
    try:
        _leave_out_of_git(folder)
    except (OSError, subprocess.SubprocessError):
        _warn("could not keep %s out of Git", folder)
    return folder


def close_project(project: str | Path | None) -> None:
    """The folders Neyvia already has in this project, also those from an earlier version. Makes none."""
    if not project:
        return
    for name in FOLDERS:
        folder = Path(project) / name
        if os.path.isdir(folder) or folder.is_symlink():
            private_folder(folder, make=False)
