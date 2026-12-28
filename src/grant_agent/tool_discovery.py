"""Where command-line tools are, for Connections, chats and bridges alike.

A program opened from the Dock or the Start menu gets a short PATH: on a Mac /usr/bin:/bin:/usr/sbin:/sbin, on Windows
the PATH from before the last installer ran. claude, codex, opencode, gh, npm and node are usually somewhere else, so
one screen found them and the next one said they were missing. The service now adds the folders installers use to its
own PATH, after what is already there: every lookup and every program it starts sees the same tools. The person's
login shell is never run for this; it is slow, can ask questions and runs their start-up files.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import NamedTuple

_PATH_LOCK = threading.Lock()


def _claude_app() -> Path:
    return Path.home() / "Library/Application Support/Claude"


def _app_folders() -> tuple[str, ...]:
    return tuple(_same(str(_claude_app() / name)) + os.sep for name in ("claude-code-fixed", "claude-code"))


def _claude_app_copy() -> Path | None:
    """macOS: the folder of the newest Claude Code the Claude app keeps for itself.

    The app updates the copy it is not using, so the newest one moves between claude-code-fixed/a and /b. The Mac shell
    always named a: on 23 Dec that was 2.1.353, where "opus" is Opus 5.5, while b (2.1.355) already had Opus 5.6.
    An app that has no fixed copy yet keeps claude-code/<version>/<hash>; one it has checked goes first."""
    if sys.platform != "darwin":
        return None
    import plistlib
    for pattern in ("claude-code-fixed/*/claude.app/Contents", "claude-code/*/*/claude.app/Contents"):
        found = []
        for contents in _claude_app().glob(pattern):
            try:
                version = plistlib.loads((contents / "Info.plist").read_bytes())["CFBundleShortVersionString"]
                if os.access(contents / "MacOS/claude", os.X_OK):
                    checked = (contents.parents[1] / ".verified").exists()
                    found.append((checked, tuple(int(piece) for piece in version.split(".")), str(contents / "MacOS")))
            except (OSError, ValueError, KeyError, AttributeError, plistlib.InvalidFileException):
                continue  # a copy being replaced right now
        if found:
            return Path(max(found)[2])
    return None


def registry_path() -> list[Path]:
    """Windows: the PATH a program started now would get. An installer can change it while the service stays running."""
    if os.name != "nt":
        return []
    import winreg
    folders: list[Path] = []
    for hive, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(hive, key) as handle:
                named = [os.path.expandvars(part) for part in winreg.QueryValueEx(handle, "Path")[0].split(";") if part]
        except OSError:
            continue
        folders += [Path(part) for part in named if "%" not in part]  # a variable this process never got names no folder
    return folders


def _place(variable: str, *fallback: Path) -> list[Path]:
    """The folder a tool manager was told to use, else the ones it uses by itself."""
    chosen = os.environ.get(variable, "").strip()
    return [Path(chosen)] if chosen else list(fallback)


def _versions(root: Path, pattern: str) -> list[Path]:
    """Every Node version a version manager keeps, newest first: a tool lives with the version that installed it."""
    def number(folder: Path) -> tuple[int, ...]:
        return tuple(int(piece) for piece in re.findall(r"\d+", folder.relative_to(root).parts[0]))
    try:
        return sorted(root.glob(pattern), key=number, reverse=True)
    except OSError:
        return []


def own_node(managed: Path) -> list[Path]:
    """Where the Node.js that Neyvia downloads for itself keeps node and npm: Windows archives have no bin folder."""
    return [managed / "bootstrap" / "node" if os.name == "nt" else managed / "bootstrap" / "node" / "bin"]


def tool_folders() -> list[Path]:
    """The folders installers put command-line tools in, best first.

    The usual ones are named even before they exist, so an install made while Neyvia runs is found without a restart."""
    from .runtimes.base import neyvia_managed_runtime_root
    home, managed = Path.home(), neyvia_managed_runtime_root()
    usual = [managed / "bin", *own_node(managed), home / ".local" / "bin"]
    others = [managed / "bootstrap" / name for name in ("Scripts", "bin", "uv")]
    if os.name == "nt":
        roaming = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        programs = Path(os.environ.get("ProgramFiles") or "C:/Program Files")
        others += [programs / "nodejs", roaming / "npm", local / "Microsoft" / "WinGet" / "Links",
                   programs / "GitHub CLI", *(root / "shims" for root in _place("SCOOP", home / "scoop")), *_place("NVM_SYMLINK"),
                   *(root / "bin" for root in _place("VOLTA_HOME", local / "Volta")), *_place("PNPM_HOME", local / "pnpm")]
        # Not C:/ProgramData/chocolatey or /scoop: anybody with an account can create those on a computer without them.
        # Their installers put them in the computer's PATH, which registry_path reads.
        for root in _place("FNM_DIR", roaming / "fnm"):
            others += _versions(root / "node-versions", "*/installation")
    else:
        if sys.platform == "darwin":
            usual += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
        data = home / ("Library" if sys.platform == "darwin" else ".local/share")
        others += [Path("/usr/local/bin"), *(root / "bin" for root in _place("VOLTA_HOME", home / ".volta")),
                   *_place("PNPM_HOME", data / "pnpm"), home / ".npm-global" / "bin", Path("/opt/local/bin")]
        for root in _place("NVM_DIR", home / ".nvm"):
            others += _versions(root / "versions" / "node", "*/bin")
        for root in _place("FNM_DIR", home / "Library/Application Support/fnm", home / ".local/share/fnm", home / ".fnm"):
            others += _versions(root / "node-versions", "*/installation/bin")
        others += [root / "shims" for root in _place("ASDF_DATA_DIR", home / ".asdf")]
        others += [home / ".local/share/mise/shims"]
    if sys.platform == "darwin":  # the Codex that comes with the ChatGPT app; one the person installed stands before it
        others.append(Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin"))
    others += [home / ".opencode" / "bin", *(root / "bin" for root in _place("BUN_INSTALL", home / ".bun"))]
    return [*usual, *registry_path(), *(folder for folder in others if folder.is_absolute() and folder.is_dir())]


def _same(part: str) -> str:
    return os.path.normcase(os.path.normpath(part))


def join_path(*paths: str) -> str:
    """One PATH from several, each folder once and where it first stands."""
    kept: dict[str, str] = {}
    for part in os.pathsep.join(paths).split(os.pathsep):
        if part:
            kept.setdefault(_same(part), part)
    return os.pathsep.join(kept.values())


def with_tool_folders(path: str) -> str:
    """``path`` and, after it, every tool folder it lacks. What ``path`` already names stays the copy that is used.

    The Claude app's own Claude Code comes last, so one the person installed wins. Where ``path`` already names the
    app's copy, the newest one takes its place."""
    parts, app = [part for part in path.split(os.pathsep) if part], _claude_app_copy()
    if app:
        copies = _app_folders()
        old = [index for index, part in enumerate(parts) if _same(part).startswith(copies)]
        if old:
            parts[old[0]] = str(app)
            parts = [part for index, part in enumerate(parts) if index not in old[1:]]
    return join_path(*parts, *map(str, tool_folders()), *([str(app)] if app else []))


def adopt() -> bool:
    """Give the service, and what it starts from now on, the tool folders. True when that changed its PATH."""
    with _PATH_LOCK:
        current = os.environ.get("PATH", "")
        wider = with_tool_folders(current)
        if wider == current:
            return False
        os.environ["PATH"] = wider
        return True


def _own_programs(part: str) -> bool:
    """Is this folder of a PATH where Neyvia keeps the Python and Node it brings: in the Mac app, or downloaded?"""
    from .runtimes.base import neyvia_managed_runtime_root
    place = _same(part)
    return place.endswith(".app/Contents/Resources/runtime/bin") or place in [
        _same(str(folder)) for folder in own_node(neyvia_managed_runtime_root())]


def _apples(part: str) -> bool:
    return _same(part) in {"/usr/bin", "/bin", "/usr/sbin", "/sbin"} or _same(part).startswith(
        ("/System/", "/Library/Apple/", "/var/run/com.apple."))


def person_first(path: str) -> str:
    """``path`` for a command an agent, a check or a terminal runs on a Mac: what the person installed, then Neyvia's own
    Python and Node, then Apple's folders.

    Neyvia starts with its own copies first, for its own work. In a project they hide the person's python3 and node, with
    every package installed for them. They stay before Apple's: /usr/bin/python3 only offers to install developer tools."""
    parts = [part for part in path.split(os.pathsep) if part]
    own = [part for part in parts if _own_programs(part)] if sys.platform == "darwin" else []
    if not own:
        return path
    apple = [part for part in parts if _apples(part)]
    # pyenv names its folder only in the person's shell start-up files, which are never run for this.
    pyenv = [str(folder) for root in _place("PYENV_ROOT", Path.home() / ".pyenv") if (folder := root / "shims").is_dir()]
    return join_path(*pyenv, *(part for part in parts if part not in own and part not in apple), *own, *apple)


def command_env(env: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for a command run for the person's project; ``env`` is the service's own when it is left out."""
    env = dict(os.environ if env is None else env)
    path = person_first(env.get("PATH", ""))
    if path != env.get("PATH", ""):
        env["PATH"] = path
        # Set for Neyvia's own Python only: it would hide what "pip install --user" put in the person's.
        env.pop("PYTHONNOUSERSITE", None)
    env.pop("NEYVIA_CHANGE_RECORD", None)  # the chat's own tools keep its list of changes (chat_changes)
    return env


def agent_env(program: str | os.PathLike[str], env: dict[str, str] | None = None) -> dict[str, str]:
    """The environment to start an agent's ``program`` with, whose commands find the person's programs first.

    PYTHONNOUSERSITE stays: the agent starts Neyvia's tools too, with Neyvia's Python. An agent Neyvia installed that is
    a Node script keeps Neyvia's Node first, because the person's may be too old to run it."""
    env = dict(os.environ if env is None else env)
    if str(program) == sys.executable:  # a part of Neyvia, which hands the agent this environment itself
        return env
    env.pop("NEYVIA_CHANGE_RECORD", None)
    path = person_first(env.get("PATH", ""))
    if path != env.get("PATH", "") and not _runs_on_own_node(str(program), env["PATH"]):
        env["PATH"] = path
    return env


def _runs_on_own_node(program: str, path: str) -> bool:
    from .runtimes.base import neyvia_managed_runtime_root
    found = installed(program, path)
    script = Path((launch_argv(found) or [found])[0]).resolve() if found else None
    return bool(script and script.is_relative_to(neyvia_managed_runtime_root().resolve())
                and re.match(r"#!\s*/usr/bin/env (?:-S )?node\b", _read(script, 80)))


def own_programs_first() -> None:
    """Undo ``person_first`` for this process: a tool server that an agent started does Neyvia's own work again."""
    parts = [part for part in os.environ.get("PATH", "").split(os.pathsep) if part]
    own = [part for part in parts if _own_programs(part)] if sys.platform == "darwin" else []
    if own:
        os.environ["PATH"] = join_path(*own, *parts)


def without_tool_folders(path: str | None) -> list[str]:
    """The entries of ``path`` that ``adopt`` does not manage."""
    ours, copies = {_same(str(folder)) for folder in tool_folders()}, _app_folders()
    return [part for part in join_path(path or "").split(os.pathsep)
            if part and _same(part) not in ours and not _same(part).startswith(copies)]


def installed(name: str, path: str | None = None) -> str | None:
    """``shutil.which`` without the folder this program happens to run in.

    Windows looks there before the PATH, and a chat runs in the project: a codex.cmd lying in a downloaded project
    would be started instead of the person's own."""
    found = shutil.which(name, path=path)
    if os.name != "nt" or os.path.dirname(name) or not found or os.path.dirname(found) != os.curdir:
        return found
    folders = (os.environ.get("PATH", "") if path is None else path).split(os.pathsep)
    return next((found for folder in folders if os.path.isabs(folder)
                 and (found := shutil.which(os.path.join(folder, name)))), None)


_NEVER_THE_PROJECTS = {"git", "node"}  # started by Neyvia itself, also where the person has none


def _from_the_path(command, folder: str = os.curdir):
    """A command whose program is a bare name that also lies in ``folder``, with the installed program in its place."""
    first = command[0] if isinstance(command, (list, tuple)) and command else command if isinstance(command, str) else None
    if not isinstance(first, str):
        return command
    text = isinstance(command, str)
    name, rest = re.match(r'"([^"]*)"?(.*)|(\S*)(.*)', first, re.S).group(*((1, 2) if first.startswith('"') else (3, 4))) if text else (first, "")
    file = name if os.path.splitext(name)[1] else name + ".exe"  # what Windows looks for
    if not name or os.path.dirname(name) or os.path.splitdrive(name)[0] or not os.path.isfile(os.path.join(folder, file)):
        return command
    found = installed(file)
    if not found or os.path.dirname(found) in ("", os.curdir):
        if os.path.splitext(name)[0].lower() in _NEVER_THE_PROJECTS:
            raise FileNotFoundError(2, "Not installed on this PC", name)
        return command  # a program of the project, asked for by its name
    return f'"{found}"{rest}' if text else [found, *command[1:]]


def never_from_this_folder() -> None:
    """For Neyvia's own programs that run in a project. Windows starts a program given by its bare name from the folder
    it stands in before the PATH, so a git.exe in a downloaded project would run instead of the person's own. Windows'
    own switch for it (NoDefaultCurrentDirectoryInExePath) is not used: everything started from here would inherit it,
    and "gradlew build" would stop working in a project's checks. A batch file gets its arguments safely here too."""
    if os.name != "nt" or getattr(shutil.which, "_neyvia_path_only", False):
        return
    import functools
    import subprocess

    from .subprocess_utils import batch_file_as_line
    look, start = shutil.which, subprocess.Popen.__init__

    @functools.wraps(look)
    def path_only(cmd, mode=os.F_OK | os.X_OK, path=None):
        found = look(cmd, mode, path)
        if not isinstance(found, str) or os.path.dirname(os.fspath(cmd)) or os.path.dirname(found) != os.curdir:
            return found
        folders = (os.environ.get("PATH", "") if path is None else os.fspath(path)).split(os.pathsep)
        return next((found for folder in folders if os.path.isabs(folder)
                     and (found := look(os.path.join(folder, os.fspath(cmd)), mode))), None)

    @functools.wraps(start)
    def __init__(self, *args, **kwargs):
        if not kwargs.get("shell") and not (len(args) > 8 and args[8]) and not kwargs.get("executable") and not (len(args) > 2 and args[2]):
            if args:
                args = (_from_the_path(args[0]), *args[1:])
            elif "args" in kwargs:
                kwargs["args"] = _from_the_path(kwargs["args"])
        args, kwargs = batch_file_as_line(args, kwargs)
        start(self, *args, **kwargs)

    path_only._neyvia_path_only = True
    shutil.which, subprocess.Popen.__init__ = path_only, __init__


def which(*names: str) -> str | None:
    """The first of ``names`` on the PATH; when there is none, the tool folders are looked up again first, so a tool
    installed a moment ago is found. Callers keep the answer for a while; a miss reads some thirty folders."""
    def look() -> str | None:
        return next((found for name in names if (found := installed(name))), None)
    return look() or (look() if adopt() else None)


# ------------------------------------------------------------------------------------ the program behind a launcher
_BATCH = {".cmd", ".bat"}
# "C:\...\agy.exe" acp %*   or   "C:\...\node.exe" "C:\...\agent.js" %*
_DIRECT = re.compile(r'^[ \t]*@?"([^"%\r\n]+\.exe)"((?:[ \t]+(?:"[^"%\r\n]*"|[^\s"%&|<>^()]+))*)[ \t]+%\*[ \t]*\r?$', re.I | re.M)
# call "%~dp0..\packages\...\claude.cmd" %*   or npm's   "%_prog%" "%dp0%\node_modules\...\codex.js" %*
_TARGET = re.compile(r'(?:"%_prog%"((?:[ \t]+[^\s"%&|<>^()]+)*)[ \t]+)?"(?:(%~dp0|%dp0%)\\?)?([^"%\r\n]+)"[ \t]+%\*', re.I)
_NOTE = re.compile(r'^[ \t]*@?(?:rem\b|::).*$', re.I | re.M)
# set ANTHROPIC_BASE_URL=...   or   call "C:\...\work-account.cmd"   but not what npm's and pnpm's own files set
_SETUP = re.compile(r'(?:^|[&(])[ \t@]*(?:set[ \t]+(?![ \t"]*(?:dp0|_prog|pathext|node_path)=)|call[ \t]+(?![ \t]*:find_dp0\b|[^\r\n]*%\*))',
                    re.I | re.M)
# 2026.12.23-045d656   or   2026.06.11-03-15-00-241fc09
_CURSOR_VERSION = re.compile(r"(\d{4})\.(\d{1,2})\.(\d{1,2})(?:-(\d\d)-(\d\d)-(\d\d))?-[0-9a-f]+", re.I)
_OWN = re.compile(r'#!/bin/sh\nexec (.+) "\$@"\n')
_PASSES_ON = re.compile(r'^[ \t]*(?:exec[ \t]+)?([^#\s][^\r\n]*?)[ \t]+"\$@"[ \t]*\r?$', re.M)


def _read(path: Path, size: int) -> str:
    try:
        with path.open("rb") as handle:
            return handle.read(size).decode("utf-8", "replace")
    except OSError:
        return ""


def _cursor_argv(path: Path, text: str) -> list[str] | None:
    """Cursor's own launcher goes through PowerShell to the newest versions\\<date>-<id>\\node.exe index.js beside it."""
    if path.stem.lower() not in {"cursor-agent", "agent"} or "powershell" not in text.lower():
        return None
    try:
        found = [(tuple(int(part or 0) for part in match.groups()), folder) for folder in (path.parent / "versions").iterdir()
                 if (match := _CURSOR_VERSION.fullmatch(folder.name)) and (folder / "node.exe").is_file() and (folder / "index.js").is_file()]
    except OSError:
        return None
    newest = max(found, default=None, key=lambda row: row[0])
    return [str(newest[1] / "node.exe"), str(newest[1] / "index.js")] if newest else None


def launch_argv(program: str | os.PathLike[str]) -> list[str] | None:
    """The real program behind a launcher, ready to be given arguments: [program] or [node, script].

    cmd.exe reads a batch file's arguments again: a line break ends the command and & starts another one. So prompts go
    to the program itself, found through Neyvia's own launcher, npm's or pnpm's .cmd, or a one-line .cmd. On macOS and
    Linux Neyvia's launcher is followed too, because a chat compares running programs with this one. None when the
    batch file is of another kind or what it names is gone, and when it sets something up first: a person's own wrapper
    can name the account or address the agent must use, and going around it would send their chat elsewhere. Anything
    that is not a launcher is returned as it is, and so is a person's own script on macOS and Linux, such as
    exec /path/claude --model opus "$@": there the script itself can be started and takes every argument whole."""
    path = Path(program)
    if path.suffix.lower() == ".ps1" and path.with_suffix(".cmd").is_file():
        path = path.with_suffix(".cmd")
    if path.suffix.lower() not in _BATCH:
        own = _OWN.fullmatch(_read(path, 4096)) if os.name != "nt" else None
        try:
            target = shlex.split(own[1]) if own else []
        except ValueError:
            target = []
        # Neyvia writes one full path and nothing else (cli_installer._launcher_text).
        return target if len(target) == 1 and os.path.isabs(target[0]) and Path(target[0]).is_file() else [str(program)]
    for _ in range(4):
        text = _NOTE.sub("", _read(path, 65536))
        cursor = _cursor_argv(path, text)
        if cursor:
            return cursor
        if _SETUP.search(text):
            return None
        direct = _DIRECT.search(text)
        if direct:
            words = [quoted or bare for quoted, bare in re.findall(r'"([^"]*)"|(\S+)', direct[2])]
            scripts = [word for word in words if word.lower().endswith((".js", ".cjs", ".mjs"))]
            return [direct[1], *words] if all(Path(item).is_file() for item in (direct[1], *scripts)) else None
        found = list(_TARGET.finditer(text))
        if not found:
            return None
        options, beside, name = found[-1].groups()
        name = name.replace("\\", os.sep)
        target = Path(os.path.normpath(path.parent / name if beside else name))
        if not target.is_absolute() or not target.is_file():
            return None
        native = target.with_name(target.name + ".exe")
        if not target.suffix and native.is_file():  # opencode-ai ships both; the program needs no Node
            return [str(native)]
        if target.suffix.lower() in {".js", ".cjs", ".mjs"} or _read(target, 80).startswith("#!/usr/bin/env node"):
            node = path.parent / "node.exe"
            node = str(node) if node.is_file() else installed("node")
            return [node, *(options or "").split(), str(target)] if node else None
        if target.suffix.lower() not in _BATCH:
            return [str(target)] if target.suffix.lower() in {".exe", ".com"} else None
        path = target
    return None


def programs_behind(program: str | os.PathLike[str]) -> list[list[str]]:
    """What the system shows as running once somebody started a small shell script: for each line that passes on the
    script's arguments, the files it names by their real paths, such as [claude] or [node, cli.js]. [[program]] when it
    is no such script. Only for telling what runs; to start it, use launch_argv."""
    found, look = [], [os.path.realpath(program)]
    for path in look:  # a person's script may lead to Neyvia's own launcher
        text = "" if os.name == "nt" else _beside(_read(Path(path), 4096), Path(path))
        for line in _PASSES_ON.findall(text) if re.match(r"#![^\r\n]*sh\b", text) else ():
            try:
                words = [os.path.expanduser(os.path.expandvars(word)) for word in shlex.split(line)]
            except ValueError:
                continue
            files = [os.path.realpath(word) for word in words if os.path.isabs(word) and os.path.isfile(word)]
            if files:
                found.append(files)
                look += [file for file in files if file not in look and len(look) < 8]
    return found or [look[0:1]]


# ------------------------------------------------------------------------- what a start script starts, read and never run
class Start(NamedTuple):
    """What a command comes down to. ``argv``: the program and the words it is given before the person's own, [] when the
    script does not tell. ``env``: what the scripts on the way set for it, "" for what they take away. ``unsure``: one of
    them does something first that cannot be told by reading it; going around it could use another account."""
    argv: list[str]
    env: dict[str, str]
    unsure: bool


_SHELL = re.compile(r"#![^\r\n]*\b(?:ba|da|k|z)?sh\b")
_ITSELF = r'"?\$(?:0|\{0\}|BASH_SOURCE|\{BASH_SOURCE(?:\[0\])?\})"?'
_ITSELF = (rf'(?:{_ITSELF}|"?\$\((?:readlink -f|realpath)(?: --)? {_ITSELF}\)"?|"?\$\(echo {_ITSELF} *\| *sed [^()\n]*\)"?)')
# $(dirname "$0"), $(cd "$(dirname "$0")" && pwd) and ${0%/*}: the folder the script is in
_IN_ITS_FOLDER = re.compile(rf'\$\((?:CDPATH=\S* )?cd (?:-P )?(?:-- )?"?\$\(dirname (?:-- )?{_ITSELF}\)"?(?: *>/dev/null(?: 2>&1)?)? *&& *pwd(?: -P)?\)'
                            rf'|\$\(dirname (?:-- )?{_ITSELF}\)|\$\{{0%/\*\}}')
_PYTHON = re.compile(r"(?:python|pypy)w?[\d.]*(?:\.exe)?", re.I)
_NAME = re.compile(r"[A-Za-z_]\w*")
_SETTING = re.compile(r"([A-Za-z_]\w*)=(.*)", re.S)
_VARIABLE = re.compile(r"\$(?:\{(\w+)(?::?-([^{}$`\"']*))?\}|(\w+)|(@))")
_PREPARES = re.compile(r"(?:^|[\s;&|({])(?:(?:export|unset|source|\.|eval|cd|pushd|read|declare|typeset|alias|readonly|shift|printf[ \t]+-v)[ \t]|set[ \t]+-|[A-Za-z_]\w*=)|\$@")
_GIVEN = "\0"  # stands for "$@", the person's own arguments
_WHOLE_LINE = re.compile(r"""(?:[^'"\\\n]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")*""", re.S)  # up to the first line end that is not inside quotes


def _beside(text: str, path: Path) -> str:
    """The script's text with its own folder written out, also where it first gives it a name, as npm's and pnpm's do."""
    folder = os.path.dirname(path)
    text = _IN_ITS_FOLDER.sub(lambda found: os.path.dirname(os.path.realpath(path)) if re.search(r"readlink|realpath|pwd -P", found[0]) else folder, text)
    for name in re.findall(rf'^[ \t]*([A-Za-z_]\w*)="?{re.escape(folder)}"?[ \t]*\r?$', text, re.M):
        text = re.sub(rf"\$(?:\{{{name}\}}|{name}\b)", lambda _: folder, text)
    return text


def _shell_words(line: str, values: dict[str, str]) -> list[str] | None:
    """The words of one simple line of a shell script, its variables filled in; None for anything more than that."""
    words: list[str] = []
    word, quote, at = None, "", 0
    while at < len(line):
        sign = line[at]
        at += 1
        if quote == "'":
            if sign == quote:
                quote = ""
            else:
                word += sign
        elif sign == "$":
            found = _VARIABLE.match(line, at - 1)
            name = found and (found[1] or found[3])
            if not found or name and (name.isdigit() and name != "0" or name in {"PWD", "OLDPWD"}):  # the folder the chat works in
                return None
            word = (word or "") + (_GIVEN if found[4] else values.get(name) or found[2] or "")
            at = found.end()
        elif sign == "`" or not quote and sign in ";&|<>()":
            return None
        elif sign == '"' or not quote and sign == "'":
            quote, word = "" if quote else sign, word or ""
        elif sign == "\\":
            following = line[at:at + 1]
            if quote and following not in tuple('$`"\\'):
                word += sign
            else:
                word, at = (word or "") + following, at + 1
        elif not quote and sign.isspace():
            words, word = words + ([] if word is None else [word]), None
        elif not quote and sign == "#" and word is None:
            break
        elif not quote and sign == "~" and (word is None or _SETTING.fullmatch(word) and word.endswith("=")) and line[at:at + 1] in ("", "/", " "):
            word = (word or "") + (values.get("HOME") or str(Path.home()))
        else:
            word = (word or "") + sign
    return None if quote else words + ([] if word is None else [word])


def _program(word: str, path: str) -> str | None:
    """The file a script starts. A name alone is looked up in the whole folders of the PATH, and a path that begins nowhere
    is none: both would be taken from the folder the chat works in, which can be anybody's project."""
    if not os.path.dirname(word):
        word = installed(word, os.pathsep.join(part for part in path.split(os.pathsep) if os.path.isabs(part))) or ""
    return word if os.path.isabs(word) and os.path.isfile(word) else None


def _shell_lines(text: str) -> list[str]:
    """The lines after the first. An exec line goes on to the end of its last quoted word: Hermes' own start script holds a
    whole Python program there."""
    lines, at = [], text.find("\n") + 1 or len(text)
    while at < len(text):
        end = text.find("\n", at)
        end = len(text) if end < 0 else end
        if re.match(r"[ \t]*exec\b", text[at:end]):
            end = max(end, _WHOLE_LINE.match(text, at).end())
        lines.append(text[at:end].rstrip("\r"))
        at = end + 1
    return lines


def _shell_start(path: Path, text: str, env: dict[str, str]) -> Start:
    text = re.sub(r"\\\r?\n", " ", _beside(text.replace('${1+"$@"}', '"$@"'), path))
    values, sets, unsure, inside, missing = {**env, "0": str(path)}, {}, False, 0, False

    def put(name: str, value: str, exported: bool) -> None:
        values[name] = value
        if exported or name in env or name in sets:
            sets[name] = value
    for line in _shell_lines(text):
        words = _shell_words(line, values)
        if words is None:
            unsure = unsure or bool(_PREPARES.search(line))
            inside += bool(re.match(r"\s*(?:if|for|while|until|case)\b", line)) and not re.search(r"\b(?:fi|done|esac)\s*$", line)
            continue
        while words and words[0] in {"then", "else", "do", "{", "}"}:
            words = words[1:]
        if words and words[0] in {"if", "for", "while", "until", "case", "fi", "done", "esac"}:
            inside += 1 if words[0] not in {"fi", "done", "esac"} else -1
            continue
        alone: dict[str, str] = {}
        ends = bool(words) and words[0] == "exec"
        while words:  # exec, env and A=b before the program itself
            if found := _SETTING.fullmatch(words[0]):
                alone[found[1]], words = found[2], words[1:]
            elif words[0] in {"exec", "command", "nohup"}:
                words = words[3:] if words[1:2] == ["-a"] else words[1:]
            elif os.path.basename(words[0]) == "env":
                words = words[1:]
                while words and words[0].startswith("-"):
                    if words[0] == "-u" and len(words) > 1:
                        alone[words[1]], words = "", words[2:]
                    else:
                        unsure, words = unsure or words[0] != "-S", words[1:]
            else:
                break
        if not words:
            unsure = unsure or bool(alone and inside > 0)  # only in some cases, and which one is not known
            for name, value in alone.items():
                put(name, value, False)
        elif words[0] in {"export", "unset"}:
            unsure = unsure or inside > 0
            for word in words[1:]:
                found = _SETTING.fullmatch(word)
                if words[0] == "unset" and _NAME.fullmatch(word):
                    if values.pop(word, None) is not None or word in env:
                        sets[word] = ""
                elif found or _NAME.fullmatch(word):
                    put(found[1] if found else word, found[2] if found else values.get(word, ""), True)
        elif words[0] in {"source", ".", "eval", "cd", "pushd", "read", "declare", "typeset", "alias", "readonly", "shift"} or words[:2] == ["printf", "-v"] or words[0] == "set" and any(
                word in {"--", "allexport"} or re.fullmatch(r"-\w*a\w*", word) for word in words[1:]):
            unsure = True
        elif _GIVEN in words:
            given = words.index(_GIVEN)
            program = _program(words[0], alone.get("PATH") or values.get("PATH", "")) if given else None
            if program:
                return Start([program, *words[1:given]], {**sets, **alone}, unsure or bool(words[given + 1:]))
            missing = True
            if ends and inside <= 0:
                break
    return Start([], sets, unsure or not missing)  # a script that names no program does the work itself


def _windows_start(path: Path, text: str, env: dict[str, str]) -> Start:
    """The same for a .cmd, .bat or .ps1 that holds only settings and the start itself."""
    if re.search(r"%_prog%|\bNODE_PATH\b", text) and (known := launch_argv(path)):  # npm's or pnpm's own file
        return Start(known, {}, False)
    batch, folder, sets, unsure, missing = path.suffix.lower() in _BATCH, str(path.parent), {}, False, False
    fill = lambda value: re.sub(  # noqa: E731
        r"%~dp0\\?|%(\w+)%" if batch else r"\$PSScriptRoot[\\/]?|\$\{?env:(\w+)\}?",
        lambda found: {**env, **sets}.get(found[1].upper(), "") if found[1] else folder + os.sep, value, flags=re.I)
    for line in text.splitlines():
        line = line.strip().lstrip("@").strip() if batch else line.strip()
        if not line or re.match(r"(?:rem\b|::|echo\b|setlocal\b|endlocal\b|exit\b|chcp\b|title\b|goto\s+:?eof\b)" if batch else r"(?:#|exit\b)", line, re.I):
            continue
        setting = re.fullmatch(r'set\s+(?:"(\w+)=([^"]*)"|(\w+)=([^"&|<>^]*))' if batch else
                               r'\$env:(\w+)\s*=\s*(?:"([^"`]*)"|\'([^\']*)\')()', line, re.I)
        if setting:
            name = setting[1] or setting[3]
            sets[name.upper()] = fill(setting[2] if setting[1] and setting[2] is not None else setting[4] if batch else setting[3])
            continue
        run = re.fullmatch(r"(?:call\s+)?([^&|<>^]+?)\s+%\*" if batch else r"&\s*([^&|<>;`]+?)\s+[@$]args", line, re.I)
        words = [quoted or single or bare for quoted, single, bare in re.findall(r'"([^"]*)"|\'([^\']*)\'|(\S+)', fill(run[1]))] if run else []
        if not words:
            unsure = True
            continue
        if program := _program(words[0].replace("\\", os.sep), sets.get("PATH") or env.get("PATH", "")):
            return Start([program, *words[1:]], sets, unsure)
        missing = True
    return Start([], sets, unsure or not missing)


def start_of(program: str | os.PathLike[str], env: dict[str, str] | None = None) -> Start:
    """What starting ``program`` comes down to, however it was installed: a link, a small shell script (Hermes' and
    Homebrew's), a .cmd or .ps1, Scoop's .shim. The scripts are only read. To start it, use launch_argv."""
    env = {**os.environ, **(env or {})}
    argv, sets, unsure, seen = [os.path.abspath(program)], {}, False, set()
    while os.path.realpath(argv[0]) not in seen and len(seen) < 8:
        path = Path(argv[0])
        seen.add(os.path.realpath(path))
        suffix, step = path.suffix.lower(), None
        if _PYTHON.fullmatch(path.name):
            pass  # it runs the program, also where a version manager put a script of its own in its place
        elif suffix in _BATCH or suffix == ".ps1":
            step = _windows_start(path, _read(path, 65536), {**env, **sets})
        elif suffix == ".exe" and (shim := _read(path.with_suffix(".shim"), 4096)):
            named = dict(re.findall(r'^\s*(path|args)\s*=\s*"?(.*?)"?\s*$', shim, re.M))
            step = Start([named["path"], *named.get("args", "").split()], {}, False) if os.path.isfile(named.get("path", "")) else None
        elif suffix != ".exe" and _SHELL.match(_read(path, 200)):
            step = _shell_start(path, _read(path, 65536), {**env, **sets})
        if step is None:
            return Start(argv, sets, unsure)
        sets, unsure = {**sets, **step.env}, unsure or step.unsure
        if not step.argv:
            return Start([], sets, unsure)
        argv = [*step.argv, *argv[1:]]
    return Start([], sets, True)  # scripts that start each other


# What pip's, pipx's and uv's small .exe files on Windows carry inside: the full path of the Python they start.
_PYTHON_INSIDE = re.compile(rb'[A-Za-z]:[\\/][^\x00-\x1f"<>|?*:]{0,400}?[\\/]pythonw?[\d.]*\.exe', re.I)


def _python_named_in(program: Path, path: str) -> str | None:
    """The Python that this file itself names: in its first line, or inside a small Windows program."""
    try:
        with program.open("rb") as handle:
            start = handle.read(1000)
            if start[:2] == b"MZ" and os.path.getsize(program) < 4_000_000:
                found = _PYTHON_INSIDE.findall(start + handle.read())
                return found[-1].decode("utf-8", "replace") if found else None
    except OSError:
        return None
    line = start.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
    if not line.startswith("#!"):
        return None
    words = line[2:].split()
    if words and os.path.basename(words[0]) == "env":
        words = [word for word in words[1:] if not word.startswith("-")]
    word = line[2:].strip() if os.path.isfile(line[2:].strip()) else words[0] if words else ""
    return _program(word, path) if _PYTHON.fullmatch(os.path.basename(word)) else None


def python_of(program: str | os.PathLike[str], env: dict[str, str] | None = None) -> Start:
    """start_of an agent that is written in Python, with the Python it runs on as the program: the one the script or the
    small .exe itself names, else the one beside it, as in every virtual environment. ``argv`` is [] when there is none."""
    start = start_of(program, env)
    if not start.argv:
        return start
    first, rest = start.argv[0], start.argv[1:]
    if _PYTHON.fullmatch(os.path.basename(first)):  # python -m package, or python file: what follows is for the agent
        while rest and rest[0].startswith("-") and rest[0] != "-m":
            rest = rest[2:] if rest[0] in {"-X", "-W"} else rest[1:]
        return start._replace(argv=[first, *rest[2 if rest[:1] == ["-m"] else 1:]])
    real = Path(os.path.realpath(first))
    named = _python_named_in(real, start.env.get("PATH") or (env or {}).get("PATH") or os.environ.get("PATH", ""))
    found = next((str(place) for place in (*([Path(named)] if named else []), *map(real.with_name, ("python.exe", "python", "python3")))
                  if place.is_file()), None)
    return start._replace(argv=[found, *rest] if found else [])


def command(name: str) -> list[str]:
    """How to start ``name`` with a prompt as an argument.

    The bare name when it is missing, so the start says so. The same for a batch file launch_argv cannot follow: Windows
    looks for name.exe only, finds none and starts nothing, where cmd.exe would run what follows an & in the prompt."""
    found = which(name)
    return (launch_argv(found) if found else None) or [name]


def prompt_argv(args: list[str]) -> list[str]:
    """``args`` ready for Popen, so that a prompt among them arrives whole.

    Windows runs a .cmd launcher through cmd.exe, which stops at the first line break and reads quotes, & and % in its own
    way. The program behind it is started instead. RuntimeError, before anything is sent, when that program cannot be
    told and an argument would arrive changed."""
    if os.name != "nt" or not args or Path(args[0]).suffix.lower() not in _BATCH:
        return args
    program = launch_argv(args[0])
    if program:
        return [*program, *args[1:]]
    from .subprocess_utils import _batch_misreads
    changed = "\r\n\"&|<>^%" + _batch_misreads(args[0])
    if any(sign in changed for value in args[1:] for sign in str(value)):
        raise RuntimeError(f"Neyvia does not know how {Path(args[0]).name} starts its program, so your message could reach it "
                           "cut or changed. Nothing was sent. Choose another agent. If that program no longer starts by itself "
                           "either, install it again.")
    return args


def prompt_too_long(text: str, *, wsl: bool = False) -> bool:
    """Does this text not fit in a command line? Windows ends one at 32,767 characters, Linux one argument at 131,072
    bytes, a Mac everything together at 1 MB. A mission's line is itself an argument of the program that watches it, so
    the text is quoted twice; the rest of the line needs a little room too."""
    if os.name == "nt":
        line = subprocess.list2cmdline([subprocess.list2cmdline([shlex.quote(text) if wsl else text])])
        return len(line.encode("utf-16-le", "surrogatepass")) // 2 > 28_000
    line = shlex.quote(shlex.quote(text))
    return len(line.encode("utf-8", "surrogatepass")) > (700_000 if sys.platform == "darwin" else 120_000)


def _prompt_file(project: str | Path, text: str) -> Path:
    from uuid import uuid4

    from .project_privacy import private_folder
    folder = private_folder(Path(project).resolve() / ".agent_control") / "long_prompts"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid4().hex}.txt"
    path.write_bytes(text.encode("utf-8", "replace"))
    return path


def prompt_file_args(project: str | Path, prompt: str) -> list[str]:
    """For Neyvia's own programs: ``--prompt-file=...`` when the prompt is too long for a command line or starts with a
    dash and would be read as an option; else nothing, and it goes along as it is. read_prompt_file reads it."""
    if prompt.startswith("-") or prompt_too_long(prompt):
        return [f"--prompt-file={_prompt_file(project, prompt)}"]
    return []


def read_prompt_file(path: str | Path) -> str:
    """The prompt as it was written, with its own line ends. The file is used once."""
    text = Path(path).read_bytes().decode("utf-8")
    Path(path).unlink(missing_ok=True)
    return text


def prompt_in_file(project: str | Path, prompt: str, *, wsl: bool = False) -> tuple[Path, str]:
    """The file that a long prompt lies in, and what the agent is told instead."""
    path = _prompt_file(project, prompt)
    name = str(path)
    drive = re.match(r"([A-Za-z]):[\\/](.*)", name) if wsl else None
    if drive:
        name = f"/mnt/{drive[1].lower()}/" + drive[2].replace("\\", "/")
    return path, f"Your task is in the file {name}. Read that file to its end first, then do what it says."


def prompt_text(project: str | Path, prompt: str, *, wsl: bool = False) -> str:
    """For another maker's program, which takes the prompt only as an argument: one too long for a command line lies in a
    file that the agent is told to read. A space in front of a first dash keeps it from being read as an option."""
    if prompt_too_long(prompt, wsl=wsl):
        return prompt_in_file(project, prompt, wsl=wsl)[1]
    return " " + prompt if prompt.startswith("-") else prompt


def batch_misreads(argument: str) -> bool:
    """Would cmd.exe hand this argument on changed, or read part of it as a command of its own?"""
    return not argument or bool(re.search(r'[\s"&|<>^%]', argument))
