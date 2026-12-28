"""How Neyvia itself looks at a project through Git: status, diff, show, log, ls-files, rev-parse and the like.

A project's own Git settings can name programs: a file watcher, a filter that a file passes through, a reader for a diff,
hooks. Git starts them during a plain "git status". A project somebody downloaded brings its settings along, so opening
its folder would run whatever they say. Here Git gets the same question with every program the PROJECT names switched off:
its settings are listed first (listing starts nothing) and each such setting is answered on the command line, which wins
over the files. What the person set for all their projects (Git LFS, for example) keeps working. No hook runs, nothing is
fetched, and no lock is taken.

A commit, merge, checkout, push or new worktree that the person or an approved agent asked for is not a look: there the
project's hooks and filters belong to the work, and those callers start Git as it is.

    run(folder, "status", "--porcelain")        like subprocess.run, for a look
    either(folder, *args)                       a look when the Git command only looks, otherwise Git as it is
    command(folder, *args)                      (arguments, environment) for a caller that starts the program itself
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .project_privacy import read_plain
from .subprocess_utils import git_executable, hidden_windows_subprocess_kwargs

# On every look, whatever the project says. The last three keep a look from entering a submodule or checking a signature.
ALWAYS = ("-c", "core.hooksPath=" + os.devnull, "-c", "submodule.recurse=false", "-c", "diff.submodule=short",
          "-c", "status.submoduleSummary=false", "-c", "log.showSignature=false")
# A missing object is not fetched (GIT_NO_LAZY_FETCH, since Git 2.44); an older Git may try, and finds every way out closed.
ENVIRONMENT = {"GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none", "GIT_TERMINAL_PROMPT": "0"}

LOOKS = frozenset((
    "status", "diff", "show", "log", "blame", "annotate", "grep", "shortlog", "describe", "rev-parse", "rev-list", "ls-files",
    "ls-tree", "cat-file", "merge-base", "for-each-ref", "show-ref", "name-rev", "check-ignore", "check-attr", "diff-tree",
    "diff-index", "diff-files", "hash-object", "archive", "merge-tree", "merge-file", "cherry", "count-objects", "var", "range-diff"))
_PATCHES = frozenset(("diff", "show", "log", "diff-tree", "diff-index", "diff-files", "stash"))  # take --no-ext-diff
_TEXTCONV = _PATCHES | {"blame", "annotate", "grep"}
_ENTERS_SUBMODULES = frozenset(("status", "diff", "diff-index", "diff-files", "add"))
_STAYS_OUT = re.compile(r"--ignore-submodules(?:=.*)?", re.S)
_VALUE_FOLLOWS = frozenset(("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env"))

# The last word of a setting whose value Git, or a helper it starts, runs as a program. Wider than what a look can reach today.
_PROGRAM = frozenset((
    "clean", "smudge", "process", "command", "cmd", "textconv", "driver", "external", "program", "helper", "defaultkeycommand",
    "fsmonitor", "sshcommand", "gitproxy", "askpass", "pager", "editor", "difffilter", "alternaterefscommand", "virtualfilesystem",
    "packobjectshook", "recentobjectshook", "standalonetransferagent"))
_PROGRAM_PATH = re.compile(r"(?:difftool|mergetool|guitool|browser|man|lfs\.customtransfer)\..*\.path", re.S)
_YES_OR_NO = frozenset(("", "true", "yes", "on", "1", "false", "no", "off", "0"))

_MAX_OPTIONS = 16_000   # characters of answers; Windows holds 32,767 for the whole command
_MAX_SUBMODULES = 200
_KEEP_SECONDS = 60.0
_OURS = ("local", "worktree")
_WINDOWS = os.name == "nt"

_kept: OrderedDict[tuple, tuple[float, Any, Any]] = OrderedDict()
_lock = threading.Lock()


_CANNOT = ("Neyvia did not read this folder with Git: the project's own Git settings (.git/config) name a program in a way that "
           "cannot be switched off. If you trust the project, look at it with Git yourself.")


class Refused(OSError):
    """The project's Git settings name a program that cannot be switched off, so Git was not started. The text is for the person."""


def _stamp(path) -> tuple | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ctime_ns, info.st_ino


def _place(folder: str) -> tuple[Path, Path, Path] | None:
    """(top folder, its Git folder, the Git folder its worktrees share) as Git finds them from ``folder``."""
    start = Path(os.path.realpath(folder))
    for top in (start, *start.parents):
        found = top / ".git"
        try:
            if found.is_file():
                found = Path(os.path.realpath(top / read_plain(found, follow=True).decode("utf-8").strip().removeprefix("gitdir:").strip()))
            elif not found.is_dir():
                if not ((top / "HEAD").is_file() and (top / "objects").is_dir()):
                    continue
                found = top  # a repository without a working folder
            shared = found / "commondir"
            return top, found, Path(os.path.realpath(found / read_plain(shared, follow=True).decode("utf-8").strip())) if shared.is_file() else found
        except (OSError, ValueError):
            return None
    return None


def _state(place) -> tuple:
    if place is None:
        return ()
    _, own, shared = place
    return (str(own), str(shared), _stamp(shared / "config"), _stamp(own / "config.worktree"), _stamp(own / "HEAD"),
            (shared / "objects").is_dir(), (shared / "refs").is_dir())


def _remember(key: tuple, state, value) -> None:
    with _lock:
        _kept[key] = (time.monotonic(), state, value)
        _kept.move_to_end(key)
        while len(_kept) > 1024:
            _kept.popitem(last=False)


def _known(key: tuple, state):
    with _lock:
        kept = _kept.get(key)
    return kept[2] if kept and kept[1] == state and time.monotonic() - kept[0] < _KEEP_SECONDS else None


def _ask(folder: str, env: dict[str, str], timeout: float, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([git_executable(), "--no-pager", *ALWAYS, "-c", "core.fsmonitor=false", "-C", folder, *args], env=env,
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, **hidden_windows_subprocess_kwargs())


def _settings(folder: str, env: dict[str, str], timeout: float) -> tuple[list[tuple[str, str, str, str]], str]:
    """Every setting that counts in ``folder`` as (scope, file, name, value), files it includes too; or why Git could not say."""
    done = _ask(folder, env, timeout, "config", "--list", "--show-scope", "--show-origin", "-z")
    scoped = True
    if done.returncode == 129:  # before Git 2.26 it does not say where a setting is from: then none of them starts a program
        scoped, done = False, _ask(folder, env, timeout, "config", "--list", "-z")
    if done.returncode:
        return [], done.stderr.decode("utf-8", "replace").strip() or "Git could not read this project's settings."
    parts = done.stdout.decode("utf-8", "surrogateescape").split("\0")[:-1]
    rows = zip(parts[0::3], parts[1::3], parts[2::3]) if scoped else (("local", "", part) for part in parts)
    return [(scope, origin.removeprefix("file:"), *_pair(setting)) for scope, origin, setting in rows], ""


def _pair(setting: str) -> tuple[str, str]:
    name, _, value = setting.partition("\n")
    return name, value


def _names_program(name: str) -> bool:
    lower = name.lower()
    return lower.rpartition(".")[2] in _PROGRAM or lower.startswith(("alias.", "pager.", "hook.")) or bool(_PROGRAM_PATH.fullmatch(lower))


def _unanswerable(name: str) -> bool:
    """Whether the command line cannot name this setting: it ends the name at the first equals sign, and on Windows it
    carries text only, so a name that is no UTF-8 would arrive as another one."""
    return "=" in name or _WINDOWS and not _is_text(name)


def _is_text(name: str) -> bool:
    return not any("\ud800" <= letter <= "\udfff" for letter in name)


def _answers(settings) -> tuple[dict[str, str], bool]:
    """What the command line says instead of each program the project names: the person's own setting of that name, or
    nothing. And whether the project names a reader for diffs, which only an option of the command switches off."""
    own = {name: value for scope, _, name, value in settings if scope not in _OURS}
    answers, reader = {}, False
    for scope, _, name, value in settings:
        if scope not in _OURS or not _names_program(name):
            continue
        section, _, last = name.partition(".")[0], None, name.rpartition(".")[2].lower()
        if section == "hook":  # hooks in the settings, since Git 2.54; core.hooksPath does not stop these
            answers[name.rpartition(".")[0] + ".enabled"] = "false"
        elif section == "diff":
            reader = reader or last == "textconv"  # an empty one is an error; --no-ext-diff answers the others
        elif name == "core.fsmonitor":
            if value.lower() not in _YES_OR_NO:  # yes means the watcher that is part of Git
                answers[name] = own.get(name, "false")
        else:
            answers[name] = own.get(name, "")
            if section == "filter" and not answers[name]:  # a required filter that is off would stop the whole command
                answers[name.rpartition(".")[0] + ".required"] = "false"
    return answers, reader


def _elsewhere(settings, place) -> bool:
    """Whether the settings put the project's files in another folder than the one around its .git."""
    named = [value for scope, _, name, value in settings if scope in _OURS and name == "core.worktree"]
    return bool(named) and (place is None or os.path.realpath(place[1] / named[-1]) != os.path.realpath(place[0]))


def _look_up(folder: str, env: dict[str, str], timeout: float, inner: bool = False) -> tuple[dict[str, str], bool, bool, str]:
    """(answers, whether the project names a reader for diffs, whether its files are elsewhere, why Git cannot say) for one
    repository. ``inner`` opens a submodule the way Git does: by its own .git, not by a search."""
    fixed = any(env.get(name) for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_CEILING_DIRECTORIES"))
    place = None if fixed else _place(folder)
    key = ("settings", folder, inner, *(env.get(name) for name in ("HOME", "GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME")))
    state = _state(place)
    moved = any(env.get(name) for name in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE"))  # then ``place`` says nothing
    if not (fixed or moved) and (known := _known(key, state)) is not None:
        return known
    settings, trouble = _settings(folder, {**env, "GIT_DIR": ".git"} if inner else env, timeout)
    found = (*_answers(settings), moved or _elsewhere(settings, place), trouble)
    files = {origin for scope, origin, _, _ in settings if scope in _OURS}
    if trouble or fixed or moved:
        return found
    if place is None:
        reusable = not files
    else:  # only when these files are all there is: a file they include can change without a sign here
        top, own, shared = place
        mine = {os.path.realpath(shared / "config"), os.path.realpath(own / "config.worktree")}
        reusable = bool(files) and {os.path.realpath(top / file) for file in files} <= mine and not any(
            scope in _OURS and name.lower().startswith(("include.", "includeif.")) for scope, _, name, _ in settings)
    if reusable:
        _remember(key, state, found)
    return found


def _submodules(folder: str, env: dict[str, str], timeout: float) -> list[str] | None:
    """The repositories inside this one that Git would enter, from the list of files Git keeps. None: it cannot be told
    where one is (Git for Windows gives a name that is no UTF-8 another name on the disk)."""
    place = _place(folder)
    if place is None:
        return []
    top, own, _ = place
    index = env.get("GIT_INDEX_FILE") or str(own / "index")
    key, state = ("submodules", str(top), index), _stamp(index)
    if (names := _known(key, state)) is None:
        listed = _ask(str(top), env, timeout, "ls-files", "-s", "-z")
        names = [row.partition(b"\t")[2].decode("utf-8", "surrogateescape") for row in listed.stdout.split(b"\0") if row.startswith(b"160000 ")]
        if state is not None and not listed.returncode:
            _remember(key, state, names)
    if _WINDOWS and not all(map(_is_text, names)):
        return None
    return [str(top / name) for name in names if os.path.lexists(top / name / ".git")]


def _everything(folder: str, env: dict[str, str], timeout: float, enters: bool) -> tuple[dict[str, str], bool, bool]:
    """(answers, reader, whether submodules must be left alone). Git takes the command line's answers into a submodule too,
    so what a submodule's settings name is answered with the rest."""
    answers, reader, elsewhere, trouble = _look_up(folder, env, timeout)
    if trouble:
        raise Refused(trouble)
    if not enters or elsewhere:
        return answers, reader, elsewhere
    answers, seen, waiting = dict(answers), set(), _submodules(folder, env, timeout)
    if waiting is None:
        return answers, reader, True
    env = {name: value for name, value in env.items() if name != "GIT_INDEX_FILE"}  # that one is of this repository only
    while waiting:
        inner = waiting.pop()
        if inner in seen:
            continue
        seen.add(inner)
        more, reads, elsewhere, trouble = _look_up(inner, env, timeout, inner=True)
        within = _submodules(inner, env, timeout)
        if trouble or elsewhere or within is None or len(seen) > _MAX_SUBMODULES or any(map(_unanswerable, more)):
            return answers, reader, True
        for name, value in more.items():
            answers.setdefault(name, value)
        reader = reader or reads
        waiting.extend(within)
    return answers, reader, False


def _verb(args) -> int:
    """Where the Git command stands behind Git's own options, or the end."""
    at = 0
    while at < len(args) and args[at].startswith("-"):
        at += 2 if args[at] in _VALUE_FOLLOWS else 1
    return min(at, len(args))


def _from_there(folder: str, args: tuple[str, ...], env: dict[str, str]) -> tuple[str, tuple[str, ...], dict[str, str]]:
    """The same question with the place that Git's own options name (-C, --git-dir, --work-tree) as the place to look at,
    so its settings are the ones that get an answer."""
    at, end, before, env = 0, _verb(args), [], dict(env)
    while at < end:
        words = args[at:at + (2 if args[at] in _VALUE_FOLLOWS else 1)]
        at += len(words)
        name, _, value = words[0].partition("=") if len(words) == 1 else (words[0], "", words[1])
        if name == "-C":
            folder = os.path.abspath(os.path.join(folder, value))
        elif name in ("--git-dir", "--work-tree") and value:
            env["GIT_DIR" if name == "--git-dir" else "GIT_WORK_TREE"] = value
        else:
            before += words
    return folder, (*before, *args[end:]), env


def looks(*args: str) -> bool:
    """Whether this Git command only looks."""
    at = _verb(args)
    verb, rest = (args[at] if at < len(args) else ""), args[at + 1:]
    if verb == "worktree":
        return rest[:1] == ("list",)
    if verb == "stash":
        return rest[:1] in (("list",), ("show",))
    if verb == "remote":
        return rest[:1] in ((), ("-v",), ("get-url",))
    if verb == "config":
        return any(word in ("--get", "--get-all", "--get-regexp", "--list", "-l", "get", "list") for word in rest[:3])
    if verb == "branch":
        return bool(rest) and rest[0] in ("--show-current", "--list", "-a", "-r", "-v", "-vv", "--contains", "--merged")
    if verb == "symbolic-ref":
        return len([word for word in rest if not word.startswith("-")]) == 1 and "-d" not in rest and "--delete" not in rest
    if verb == "apply":
        return "--check" in rest
    return verb in LOOKS


def filters_off(folder) -> set[str]:
    """The filters that do not run in a look at ``folder``, because only the project names their program."""
    answers = _look_up(os.path.abspath(str(folder)), {**os.environ, **ENVIRONMENT}, 15.0)[0]
    return {name[7:-9] for name in answers if name.startswith("filter.") and name.endswith(".required")}


def for_programs(folder, env: dict[str, str]) -> dict[str, str]:
    """The environment for a program that starts Git itself to look at ``folder`` (gh): the same answers, which a Git since
    2.31 reads from there. Raises Refused."""
    env = {**env, **ENVIRONMENT}
    answers, _, _ = _everything(os.path.abspath(str(folder)), env, 15.0, True)
    if _WINDOWS and not all(map(_is_text, answers)):
        raise Refused(_CANNOT)
    settled = [word.partition("=")[::2] for word in ALWAYS[1::2]] + list(answers.items())
    first = int(env.get("GIT_CONFIG_COUNT") or 0)
    for at, (name, value) in enumerate(settled, first):
        env[f"GIT_CONFIG_KEY_{at}"], env[f"GIT_CONFIG_VALUE_{at}"] = name, value
    env["GIT_CONFIG_COUNT"] = str(first + len(settled))
    return env


def command(folder, *args: str, env: dict[str, str] | None = None, git: str = "git",
            timeout: float | None = None) -> tuple[list[str], dict[str, str]]:
    """(arguments, environment) of a look, for a caller that starts the program itself. Raises Refused."""
    args = tuple(str(word) for word in args)
    folder, args, env = _from_there(os.path.abspath(str(folder)), args, {**(os.environ if env is None else env), **ENVIRONMENT})
    at = _verb(args)
    verb = args[at] if at < len(args) else ""
    behind = at + (2 if verb == "stash" else 1)  # "stash list" is two words
    before, rest = args[:behind], args[behind:]
    split = rest.index("--") if "--" in rest else len(rest)
    options, paths = rest[:split], rest[split:]
    if verb in _PATCHES:  # the full form starts another diff inside the submodule, which knows nothing of the options here
        options = tuple("--submodule=log" if word == "--submodule=diff" else word for word in options)
    enters = verb in _ENTERS_SUBMODULES or verb == "describe" and any(word.startswith(("--dirty", "--broken")) for word in options)
    ignored = [word for word in options if _STAYS_OUT.fullmatch(word)][-1:]  # the last one counts
    if {"--no-index", "--cached", "--staged"}.intersection(options) or ignored and ignored[0].partition("=")[2] in ("", "all", "dirty"):
        enters = False
    answers, reader, alone = _everything(folder, env, max(timeout or 15.0, 1.0), enters)
    stays_out = verb in ("status", "diff", "diff-index", "diff-files")  # these take an option for it
    # range-diff and the diff in a status take no word about readers; and a caller that asks for one does not get it.
    asks = "--ext-diff" in options or reader and (verb == "range-diff" or "--textconv" in options or verb == "status" and any(
        re.fullmatch(r"--verbose|-[a-z]*v[a-z]*", word) for word in options))
    if asks or alone and enters and not stays_out or any(map(_unanswerable, answers)) or \
            sum(len(name) + len(value) + 6 for name, value in answers.items()) > _MAX_OPTIONS:
        raise Refused(_CANNOT)
    if alone and enters:
        options = ("--ignore-submodules=dirty", *(word for word in options if not _STAYS_OUT.fullmatch(word)))
    extra = (*(("--no-ext-diff",) if verb in _PATCHES else ()), *(("--no-textconv",) if reader and verb in _TEXTCONV else ()))
    settled = [word for name, value in answers.items() for word in ("-c", name + "=" + value)]
    return [git, "--no-pager", *ALWAYS, *settled, "-C", folder, *before, *extra, *options, *paths], env


def run(folder, *args: str, git: str = "git", env: dict[str, str] | None = None, **options) -> subprocess.CompletedProcess:
    """``subprocess.run`` for a look at ``folder``. Settings that cannot be made safe answer like a Git that failed."""
    if "creationflags" not in options:
        options = {**hidden_windows_subprocess_kwargs(), **options}
    try:
        line, env = command(folder, *args, env=env, git=git, timeout=options.get("timeout"))
    except Refused as why:
        said = str(why) if options.get("text") or options.get("encoding") or options.get("universal_newlines") else str(why).encode()
        done = subprocess.CompletedProcess([git, "-C", str(folder), *args], 128, said[:0], said)
        if options.get("check"):
            done.check_returncode()
        return done
    return subprocess.run(line, env=env, **options)


def either(folder, *args: str, git: str = "git", env: dict[str, str] | None = None, **options) -> subprocess.CompletedProcess:
    """A look when this Git command only looks; any other runs as Git runs it, with the project's hooks and filters."""
    if looks(*map(str, args)):
        return run(folder, *args, git=git, env=env, **options)
    if "creationflags" not in options:
        options = {**hidden_windows_subprocess_kwargs(), **options}
    return subprocess.run([git, "-C", str(folder), *args], env=env, **options)


# ---------------------------------------------------------------- conflicts that nobody has settled yet

UNSETTLED = ("{files} still {hold} the marks that Git puts around a merge conflict (<<<<<<<, =======, >>>>>>>), so nothing was "
             "committed. Choose what stays there, take the marks out, then commit again.")


def unsettled_words(names: list[str]) -> str:
    """What to say about these files, for the person or an agent."""
    files = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
    return UNSETTLED.format(files=files, hold="holds" if len(names) == 1 else "hold")


def _plain(data: bytes) -> list[bytes]:
    return [line.removesuffix(b"\r") for line in data.split(b"\n")]


def marks_left(content: bytes, sides: list[bytes], size: int = 7) -> bool:
    """Whether a file that was in conflict still holds Git's marks. A line that one of the two sides has as well is that
    side's own text, and so is a new heading of about that length underlined with =======."""
    lines, middle = _plain(content), b"=" * size
    own = [_plain(side) for side in sides]
    outer = {line for line in lines if re.match(rb"(?:<{%d}|>{%d})(?: |$)" % (size, size), line)}
    if any(lines.count(line) > max((side.count(line) for side in own), default=0) for line in outer):
        return True
    if lines.count(middle) <= max((side.count(middle) for side in own), default=0):
        return False
    return any(line == middle and not (at and lines[at - 1].strip() and abs(len(lines[at - 1].decode("utf-8", "replace")) - size) <= 1)
               for at, line in enumerate(lines))


def _whole_conflict(content: bytes, ours: bytes, theirs: bytes, before: bytes, size: int) -> bool:
    """Whether the file holds a conflict just as Git wrote it, and as neither side nor the last commit shows one: between
    the marks stands what each side had, or the marks have the names that only "git stash" gives them."""
    def within(part: list[bytes], data: bytes) -> bool:
        whole = _plain(data)
        return any(whole[at:at + len(part)] == part for at in range(len(whole) - len(part) + 1))

    lines, start = _plain(content), None
    middle = other = 0
    for at, line in enumerate(lines):
        if re.match(rb"<{%d}(?: |$)" % size, line):
            start, middle, other = at, 0, 0
        elif start is not None and re.match(rb"\|{%d}(?: |$)" % size, line):
            other = at
        elif start is not None and line == b"=" * size:
            middle = at
        elif start is not None and middle and re.match(rb">{%d}(?: |$)" % size, line):
            stash = lines[start].endswith(b" Updated upstream") and line.endswith(b" Stashed changes")
            if (stash or within(lines[start + 1:other or middle], ours) and within(lines[middle + 1:at], theirs)) \
                    and not any(within(lines[start:at + 1], shown) for shown in (ours, theirs, before)):
                return True
            start = None
    return False


def unsettled(root, *, timeout: float = 60) -> list[str]:
    """The files in this repository that were in conflict and still hold Git's marks in the folder, by their names from its
    top folder ``root``. Git says which files those are, so a text that only shows such lines is never one of them: it
    lists the files still in conflict, and it remembers those that somebody staged since."""
    def asked(*args: str) -> bytes:
        done = run(root, *args, capture_output=True, timeout=timeout)
        return done.stdout if done.returncode == 0 else b""

    found: dict[str, dict[str, str]] = {}
    staged: set[str] = set()
    for option in ("--unmerged", "--resolve-undo"):
        for row in asked("ls-files", option, "-z").split(b"\0"):
            head, _, name = row.partition(b"\t")
            if len(words := head.split()) == 3 and words[0].startswith(b"100"):
                found.setdefault(os.fsdecode(name), {})[words[2].decode()] = words[1].decode()
                if option == "--resolve-undo":
                    staged.add(os.fsdecode(name))
    if not found:
        return []
    merging = any(asked("rev-parse", "--verify", "--quiet", head) for head in (
        "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "REBASE_HEAD"))
    sizes: dict[str, int] = {}
    words = asked("check-attr", "-z", "conflict-marker-size", "--", *found).split(b"\0") if len(found) <= 200 else []
    for name, value in zip(words[0::3], words[2::3]):
        if value.isdigit() and 0 < int(value) < 1000:
            sizes[os.fsdecode(name)] = int(value)
    left = []
    for name, stages in found.items():
        file = Path(root) / name
        try:
            content = b"" if file.is_symlink() else file.read_bytes()
        except OSError:
            continue  # taken away, or a folder now
        if content[:2] in (b"\xff\xfe", b"\xfe\xff"):  # Git keeps the text of such a file in UTF-8 when it is told to
            content = content.decode("utf-16", "replace").encode("utf-8")
        size = sizes.get(name, 7)
        if b"<" * size not in content and b"=" * size not in content and b">" * size not in content:
            continue
        ours, theirs = (asked("cat-file", "blob", stages[one]) if one in stages else b"" for one in "23")
        if name in staged and not merging:
            # Git remembers a settled conflict for long after its commit: then only the conflict itself counts.
            if _whole_conflict(content, ours, theirs, asked("cat-file", "blob", "HEAD:" + name), size):
                left.append(name)
        elif marks_left(content, [ours, theirs], size):
            left.append(name)
    return left
