from __future__ import annotations

import codecs
import errno
import functools
import copy
import os
import re
import subprocess
import shutil
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any


def _console_bytes(error: UnicodeError) -> tuple[str, int]:
    """What ``errors="console"`` puts where a program's text is not UTF-8: the letters Windows meant.

    PowerShell, cmd and taskkill write their messages in the console's own code page. Read as UTF-8 a French error was
    full of replacement marks, and under Python's UTF-8 mode the strict reader died on the first accent and left no
    message at all. Accents are never valid UTF-8 on their own, so each one lands here alone.
    """
    if not isinstance(error, UnicodeDecodeError):
        raise error
    data, at = error.object, error.start
    if os.name == "nt":
        # Programs that use the Windows page instead (Python, git) put their letters at C0-FE, where a western console
        # page only has borders and a few capitals.
        ansi = 0xC0 <= data[at] <= 0xFE and _console_page() in (437, 850, 858)
        for width in (1, 2):  # two bytes a letter in Chinese, Japanese and Korean pages
            try:
                return bytes(data[at:at + width]).decode("mbcs" if ansi else "oem"), min(at + width, len(data))
            except UnicodeDecodeError:
                continue
    return "\ufffd", error.end


@functools.lru_cache(maxsize=1)
def _console_page() -> int:
    import ctypes
    return ctypes.windll.kernel32.GetOEMCP()


codecs.register_error("console", _console_bytes)

# Put before a PowerShell command: Windows PowerShell writes to a pipe in the console's code page, not in UTF-8.
POWERSHELL_UTF8 = ("$utf8 = New-Object System.Text.UTF8Encoding($false); [Console]::OutputEncoding = $utf8; "
                   "$OutputEncoding = $utf8; ")


def cli_error_line(stderr: str) -> str:
    """Keep the CLI's diagnostic when Node appends stack frames and its own version."""
    for raw in reversed(stderr.splitlines()):
        line = raw.strip()
        if line and not line.startswith(("at ", "Node.js v")):
            from .cluster import _redact_provider_circuit_text
            return _redact_provider_circuit_text(line, limit=300)
    return ""


def stop_owned_process(process: subprocess.Popen, *, timeout: float = 5.0) -> bool:
    """Confirm termination of an owned tree and reap its parent, including exit races."""
    from .contract_resources import _kill_owned_tree
    stopped = _kill_owned_tree(process.pid, process, grace=1.0)
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return bool(stopped)


def capture_bounded_process(args, *, cwd, env, input_text, timeout, shell=False, started=None):
    """Capture a bounded executor, including partial output after a timeout. ``started`` gets the process once it runs.

    Stop the owned process tree before draining pipes. Never include the command
    (which can contain private instructions) in an exception or recovery record.
    A stopped process does not imply that its external side effects were undone.
    """
    process = subprocess.Popen(
        args, cwd=str(cwd), env=env, shell=shell, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="console", start_new_session=os.name != "nt",
        **hidden_windows_subprocess_kwargs(new_process_group=True),
    )
    if started is not None:
        started(process)
    timed_out = False
    tree_stopped = None
    try:
        stdout, stderr = process.communicate(input=input_text, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        def decoded(value):
            return value.decode("utf-8", errors="console") if isinstance(value, bytes) else value or ""
        stdout, stderr = decoded(exc.stdout), decoded(exc.stderr)
        try:
            if os.name == "nt":
                stopped = subprocess.run(
                    ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True, timeout=10, check=False,
                    **hidden_windows_subprocess_kwargs(),
                )
                tree_stopped = stopped.returncode == 0
            else:
                from .process_tree import stop_tree
                tree_stopped = stop_tree(process.pid, process)
        except (OSError, subprocess.TimeoutExpired):
            tree_stopped = False
        if process.poll() is None:
            process.kill()
        try:
            # communicate returns the complete captured stream, not just a tail.
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            tree_stopped = False
            for pipe in (process.stdout, process.stderr):
                if pipe:
                    pipe.close()
    return {"stdout": stdout, "stderr": stderr, "returncode": process.poll(),
            "timedOut": timed_out, "processTreeStopped": tree_stopped}


def stable_working_path(path: str | os.PathLike[str]) -> Path:
    """Return an absolute cwd without replacing a Windows mapped drive by UNC.

    ``Path.resolve()`` expands mapped NAS drives such as ``Y:`` into a UNC path.
    Windows ``cmd.exe`` cannot use a UNC current directory and silently falls back
    to the Windows directory, so shell-based package commands then run in the
    wrong project.  Drive-letter paths are already unambiguous and should remain
    drive-letter paths; other platforms keep their canonical resolved behavior.
    """

    candidate = Path(path).expanduser()
    if os.name == "nt" and candidate.drive and not str(candidate).startswith("\\\\"):
        return candidate.absolute()
    return candidate.resolve()


def _mapped_drives() -> dict[str, str]:
    """Windows: each connected network drive and the share behind it. Asks this PC only, never the network."""
    import ctypes
    from ctypes import wintypes
    kernel32, mpr = ctypes.WinDLL("kernel32"), ctypes.WinDLL("mpr")
    connection = mpr.WNetGetConnectionW
    connection.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    connection.restype = wintypes.DWORD
    present, found = kernel32.GetLogicalDrives(), {}
    for index in range(26):
        letter = chr(ord("A") + index) + ":"
        if present >> index & 1:
            share, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            if connection(letter, share, ctypes.byref(size)) == 0:
                found[letter] = share.value
    return found


def drive_letter_folder(path: str | os.PathLike[str]) -> Path:
    """The same folder by its drive letter, where Windows has one for its network share.

    Folders are kept resolved, which turns Y:\\proj into \\\\server\\share\\proj. cmd.exe, and so every npm script,
    cannot work there and runs in the Windows folder instead. A child therefore starts in the drive-letter form."""
    text = str(path)
    if os.name != "nt" or not text.startswith("\\\\"):
        return Path(path)
    # The long form of a name (\\?\C:\proj, \\?\UNC\server\share): cmd.exe refuses it too.
    if text[:8].upper() == "\\\\?\\UNC\\":
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\") and text[5:7] == ":\\":
        return Path(text[4:])
    for letter, share in sorted(_mapped_drives().items(), key=lambda row: -len(row[1])):
        share = share.rstrip("\\")
        rest = text[len(share):]
        if share and text[:len(share)].casefold() == share.casefold() and rest[:1] in ("", "\\"):
            return Path(letter + (rest or "\\"))
    return Path(text)


def cmd_folder(path: str | os.PathLike[str]) -> str:
    """The working folder for a command cmd.exe runs (``shell=True`` too). NotADirectoryError where it would silently
    run in the Windows folder instead."""
    folder = str(drive_letter_folder(path))
    if os.name == "nt" and folder.startswith("\\\\"):
        raise NotADirectoryError(f"The command did not run: Windows' command prompt cannot work in the network folder {folder} "
                                 "and would use the Windows folder instead. Connect the share to a drive letter in "
                                 "Explorer, then try again.")
    return folder


def batch_folder(argv: list[str], path: str | os.PathLike[str]) -> str:
    """The working folder for ``argv`` started directly: Windows hands a .cmd or .bat, such as npm.cmd, to cmd.exe."""
    if os.name == "nt" and argv and is_batch_file(argv[0]):
        return cmd_folder(path)
    return str(path)


def is_batch_file(program: str | os.PathLike[str]) -> bool:
    """Does Windows hand ``program`` to cmd.exe? It ignores dots and spaces at the end of a name, so x.bat. is one too."""
    return bool(re.search(r"\.(?:cmd|bat)[. ]*$", os.fsdecode(program), re.I))


_PLAIN_WORD = re.compile(r"[\w#$*+./:?@\\-]*[\w#$*+./:?@-]")


# %% | %~1 %2 %* (and %~dp0, which is no argument) | %name% %name:~0,5%
_BATCH_VALUE = re.compile(r'%(?:%|(~[a-z]*(?:\$\w+:)?)?([\d*])|([^%\s:="]+)(:[^%"]*)?%)', re.I)


def _batch_misreads(program: str) -> str:
    """The signs that ``program``, a batch file, would change or run as a command, however well cmd.exe was told.

    Most batch files give their arguments to one program with %*. One that hands them on with "call" has % and ^ read
    once more, one with delayed expansion also !, and in "%1", or in %~1 without quotes, the argument stands outside them.
    The same holds for a variable it keeps an argument in. A bracket means something only behind an opened one."""
    try:
        with open(program, "rb") as handle:
            text = handle.read(65536).decode("utf-8", "replace")
    except OSError:
        return ""
    signs = "!^" if re.search(r"\benabledelayedexpansion\b", text, re.I) else ""
    lines = [line for line in text.splitlines() if not re.match(r"[\s@]*(?:rem\b|::)", line, re.I)]
    kept: dict[str, bool] = {}  # the variables that hold an argument, and whether its quotes are off
    for _ in range(2):  # a loop with goto reads a variable above the line that sets it
        opened = False
        for line in lines:
            call = re.search(r"\bcall\b", line, re.I)
            for found in _BATCH_VALUE.finditer(line):
                quotes_off, number, name, part = found.groups()
                if number is None and (name or "").lower() not in kept or number == "0":
                    continue
                before = line[:found.start()]
                bare = bool(quotes_off) if number else kept[name.lower()]
                if call and call.start() < found.start():
                    signs += "%^"
                if before.count('"') % 2 != bare or part and not bare:
                    signs += '"&|<>^' + ("()" if opened or "(" in before else "")
                into = re.search(r'\bset\s+(?:/\w\s+)*"?([^\s"=]+)=(.*)$', before, re.I)
                if into:
                    into_name = into[1].lower()
                    kept[into_name] = kept.get(into_name, False) or bare and into[2].count('"') % 2 == 0
            opened = opened or "(" in re.sub(r'"[^"]*"', "", line)
    return signs


def _batch_word(text: str) -> str:
    """One argument of a batch file, as both cmd.exe and the program behind the batch file read it.

    cmd.exe reads the line, and the batch file's %* gives it to cmd.exe once more, so nothing may stand outside quotes that
    means something there. It does not know Python's \\", which it takes for the end of the quotes: "" is a quote for both.
    % is read inside quotes too; with an empty part of a variable behind it, it names none."""
    if _PLAIN_WORD.fullmatch(text):
        return text
    text = re.sub(r'(\\*)"', r'\1\1""', text)
    text += "\\" * (len(text) - len(text.rstrip("\\")))
    return '"' + text.replace("%", "%%cd:~,%") + '"'


def _batch_line(argv: list[str]) -> str:
    """The line for cmd.exe that starts the batch file ``argv[0]`` with the other words as its arguments, each arriving as
    it is. OSError where that cannot be done: nothing is started then."""
    name = re.split(r"[\\/]", argv[0])[-1]
    if any(re.search(r"[\0\r\n]", word) for word in argv) or '"' in argv[0]:
        raise OSError(f"Windows cannot give a line break to {name}, which is a batch file: it would end the command there. "
                      "Nothing was started. Take the line break out")
    misread = _batch_misreads(argv[0])
    sign = next((sign for word in argv[1:] for sign in word if sign in misread), "")
    if sign:
        raise OSError(f"{name} is a batch file that reads what it is given a second time, so the {sign} in it would arrive "
                      f"changed or start another command. Nothing was started. Use the program behind {name}, or leave out the {sign}")
    # A path is quoted also without a space: & is allowed in a folder's name and would end the command there. A bare name
    # is not, because cmd.exe then tells the batch file a wrong folder of its own.
    program = argv[0] if _PLAIN_WORD.fullmatch(argv[0]) and not re.search(r"[\\/]", argv[0]) else (
        '"' + argv[0].replace("%", "%%cd:~,%") + '"')
    # The two switches: what stands behind % above needs the first, and the second leaves ! alone.
    shell = [os.environ.get("COMSPEC") or "cmd.exe", "/d", "/e:on", "/v:off", "/s", "/c"]
    return f'{subprocess.list2cmdline(shell)} "{" ".join([program, *map(_batch_word, argv[1:])])}"'


def batch_file_as_line(args: tuple, kwargs: dict[str, Any]) -> tuple[tuple, dict[str, Any]]:
    """What Popen is given, with a list that starts a batch file made into its line for cmd.exe (Windows).

    Python joins a list for a program and Windows then hands npm.cmd and its kind to cmd.exe, which ends the command at an
    & in an address and runs what follows. This stands in front of every start in Neyvia's own programs
    (install_hidden_subprocess_default, never_from_this_folder), so no caller has to know what its program is."""
    command = args[0] if args else kwargs.get("args")
    if (not command or not isinstance(command, (list, tuple, os.PathLike)) or kwargs.get("shell") or kwargs.get("executable")
            or len(args) > 8 and args[8] or len(args) > 2 and args[2]):
        return args, kwargs
    argv = [command] if isinstance(command, os.PathLike) else list(command)
    if not isinstance(argv[0], (str, bytes, os.PathLike)) or not is_batch_file(argv[0]):
        return args, kwargs
    argv = [os.fsdecode(word) for word in argv]
    if not os.path.dirname(argv[0]):  # cmd.exe would look in the folder it starts in, the project, before the PATH
        from .tool_discovery import installed
        argv[0] = installed(argv[0]) or argv[0]
    if not os.path.isfile(argv[0]):  # cmd.exe would start and only then say so
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), argv[0])
    argv[0] = os.path.abspath(argv[0])
    line = _batch_line(argv)
    return ((line, *args[1:]), kwargs) if args else (args, {**kwargs, "args": line})


def windows_command_line(argv: list[str]) -> str:
    """The one line Windows starts ``argv`` with, also where cmd.exe reads it.

    A list becomes a line in which a quote is written \\". cmd.exe does not know that: after /s /c it takes off the first
    and the last quote and reads the rest as typed. So a batch file (_batch_line), and a line meant for cmd itself
    ([cmd, "/d", "/s", "/c", line]), go inside one plain pair of quotes."""
    argv = [str(item) for item in argv]
    if is_batch_file(argv[0]):
        return _batch_line(argv)
    if len(argv) == 5 and [item.lower() for item in argv[1:4]] == ["/d", "/s", "/c"]:
        return f'{subprocess.list2cmdline(argv[:4])} "{argv[4]}"'
    return subprocess.list2cmdline(argv)


def powershell_quoted(value: object) -> str:
    """``value`` as one '...' string in a PowerShell script. PowerShell ends such a string at a curly quote too, so a
    folder called Marie\u2019s would cut the line there."""
    return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", str(value)) + "'"


def own_python_path(inherited: str | None = None) -> str:
    """PYTHONPATH for a Python program of Neyvia's own: its source, then the folders that were set before.

    Python takes an empty entry (``export PYTHONPATH=lib:$PYTHONPATH`` leaves one at the end) and a relative one from the
    folder the program starts in, before its own library and despite -P. That folder is the project, whose files must
    never run in place of Neyvia's: an empty entry is left out and a relative one means the folder it means here."""
    inherited = os.environ.get("PYTHONPATH", "") if inherited is None else inherited
    folders = [os.path.abspath(entry) for entry in str(inherited or "").split(os.pathsep) if entry.strip()]
    return os.pathsep.join(dict.fromkeys([str(Path(__file__).resolve().parents[1]), *folders]))


def own_interpreter() -> str:
    """This Python itself. On Windows a virtual environment's python.exe only starts the base Python as a second
    process, and only finds it through the pyvenv.cfg beside it: a copy of it cannot run, and a job for one process
    refuses the second. What needs just the standard library runs on the base Python instead."""
    if os.name == "nt" and sys.prefix != sys.base_prefix:
        base = getattr(sys, "_base_executable", "") or ""
        if base and os.path.normcase(base) != os.path.normcase(sys.executable) and Path(base).is_file():
            return base
    return sys.executable


def hidden_windows_subprocess_kwargs(
    *,
    new_process_group: bool = False,
) -> dict[str, Any]:
    if os.name != "nt":
        from .proofs_e_wz import check_hidden_kwargs
        check_hidden_kwargs({}, False, new_process_group)
        return {}

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if new_process_group:
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    payload: dict[str, Any] = {"creationflags": flags}
    startupinfo_type = getattr(subprocess, "STARTUPINFO", None)
    if startupinfo_type is not None:
        startupinfo = startupinfo_type()
        startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 0) | 0x80  # STARTF_FORCEOFFFEEDBACK
        startupinfo.wShowWindow = getattr(subprocess, "SW_HIDE", 0)
        payload["startupinfo"] = startupinfo
    from .proofs_e_wz import check_hidden_kwargs
    check_hidden_kwargs(payload, True, new_process_group)
    return payload


@functools.lru_cache(maxsize=1)
def _find_git() -> str:
    found = shutil.which("git") or "git"
    if os.name == "nt":
        candidate = Path(found).parent.parent / "mingw64/bin/git.exe"
        if Path(found).parent.name.lower() in {"cmd", "bin"} and candidate.is_file():
            return str(candidate)
    return found


def git_executable() -> str:
    """Bypass Git for Windows' console-launching cmd/git.exe shim when present. Looked up once, and again when that
    program is gone: Git can be moved or installed anew while Neyvia runs."""
    found = _find_git()
    if os.path.isabs(found) and not os.path.isfile(found):
        _find_git.cache_clear()
        found = _find_git()
    return found


git_executable.cache_clear = _find_git.cache_clear


GIT_NOT_INSTALLED = "Git is not installed on this PC."
GIT_NEEDS_APPLE_TOOLS = ("Git needs Apple's command line tools. Run xcode-select --install in Terminal, follow the window, "
                         "then try again.")
_apple_tools_seen = False


def git_missing() -> str:
    """Why Git cannot run here, or an empty text. A Mac has a /usr/bin/git before it has Git: running it opens Apple's
    install window, so what it needs is looked up instead, which opens nothing. A no is asked again every time, so
    installing the tools needs no restart."""
    global _apple_tools_seen
    found = shutil.which("git")
    if not found:
        return GIT_NOT_INSTALLED
    if sys.platform != "darwin" or _apple_tools_seen or found != "/usr/bin/git" and Path(found).parent.name != "apple-git":
        return ""
    try:
        tools = subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""
    _apple_tools_seen = bool(tools) and os.access(Path(tools) / "usr/bin/git", os.X_OK)
    return "" if _apple_tools_seen else GIT_NEEDS_APPLE_TOOLS


def without_apple_install_window(folder: str | os.PathLike[str]) -> bool:
    """Where a Mac has no Git yet, a stand-in goes first on the path of this service and of every program it starts. It
    says what is missing, where Apple's own would open an install window nobody asked for, and hands over to the real
    Git once that is there."""
    if git_missing() != GIT_NEEDS_APPLE_TOOLS:
        return False
    stand_in = Path(folder) / "apple-git" / "git"
    stand_in.parent.mkdir(parents=True, exist_ok=True)
    stand_in.write_text('#!/bin/sh\ntools=$(/usr/bin/xcode-select -p 2>/dev/null)\n'
                        '[ -n "$tools" ] && [ -x "$tools/usr/bin/git" ] && exec /usr/bin/git "$@"\n'
                        f'echo "{GIT_NEEDS_APPLE_TOOLS}" >&2\nexit 1\n', encoding="utf-8")
    stand_in.chmod(0o755)
    os.environ["PATH"] = os.pathsep.join([str(stand_in.parent), os.environ.get("PATH") or os.defpath])
    git_executable.cache_clear()
    return True


_GIT_PROBES = OrderedDict()
_GIT_PROBE_LOCK = threading.RLock()
GIT_PROBE_TTL_SECONDS = 60.0


def git_probe(root, *args, cached=False, timeout=5):
    """Bounded shared display probes. Destructive/safety decisions always bypass.

    Repository metadata invalidates early (including linked-worktree refs).
    Unstaged content is deliberately bounded by the display TTL, never authority.
    """
    root = Path(root).absolute()
    directory = root
    while not (directory / ".git").exists() and directory.parent != directory:
        directory = directory.parent
    gitdir = directory / ".git"
    try:
        if gitdir.is_file():
            gitdir = (directory / gitdir.read_text(encoding="utf-8").strip().removeprefix("gitdir: ")).resolve()
        common = gitdir
        if (gitdir / "commondir").is_file():
            common = (gitdir / (gitdir / "commondir").read_text(encoding="utf-8", errors="replace").strip()).resolve()
        head = (gitdir / "HEAD").read_text(encoding="utf-8", errors="replace").strip() if (gitdir / "HEAD").is_file() else ""
        watched = [gitdir / "index", gitdir / "HEAD", common / "packed-refs", common / "config"]
        if head.startswith("ref: "):
            watched.append(common / head[5:])
        signature = []
        for path in watched:
            try:
                info = path.stat()
                signature.append((info.st_mtime_ns, info.st_size))
            except OSError:
                signature.append(None)
    except OSError:
        signature = []
    key = (os.path.normcase(str(root)), args)
    def run():
        from .git_look import run as look  # which asks this module where Git is
        return look(root, *args, git=git_executable(), capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=timeout)
    if not cached:
        return run()
    with _GIT_PROBE_LOCK:
        previous = _GIT_PROBES.get(key)
        if previous and previous[1] == signature and time.monotonic() - previous[0] < (GIT_PROBE_TTL_SECONDS if previous[2].returncode == 0 else 5):
            return previous[2]
    result = run()  # outside the lock: a git that hangs on a dropped network disk must not stop the others
    with _GIT_PROBE_LOCK:
        _GIT_PROBES[key] = (time.monotonic(), signature, result)
        _GIT_PROBES.move_to_end(key)
        while len(_GIT_PROBES) > 512:
            _GIT_PROBES.popitem(last=False)
    return result


def background_creationflags() -> int:
    if os.name != "nt":
        return 0
    return getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
        subprocess,
        "CREATE_NO_WINDOW",
        0,
    )


# ``creationflags`` is the 14th positional Popen parameter (after ``self``).
_POPEN_CREATIONFLAGS_POSITION = 13
_HIDDEN_DEFAULT_MARKER = "_neyvia_hidden_default"


def _hidden_popen_init(original, no_window: int):
    @functools.wraps(original)
    def __init__(self, *args, **kwargs):
        args, kwargs = batch_file_as_line(args, kwargs)
        original_kwargs = dict(kwargs)
        original_args = args
        if len(args) <= _POPEN_CREATIONFLAGS_POSITION and not kwargs.get("creationflags"):
            kwargs["creationflags"] = no_window
        flags = args[13] if len(args) > 13 else kwargs["creationflags"]
        # Explicit hidden launches need the same pointer policy. Keep visible
        # consoles/detached launches and caller-owned STARTUPINFO untouched.
        if flags & no_window and not flags & (0x10 | 0x8):
            startup = args[12] if len(args) > 12 else kwargs.get("startupinfo")
            startup = copy.copy(startup) if startup is not None else hidden_windows_subprocess_kwargs()["startupinfo"]
            startup.dwFlags = (startup.dwFlags & ~0x40) | 0x80
            if len(args) > 12:
                args = (*args[:12], startup, *args[13:])
            else:
                kwargs["startupinfo"] = startup
        from .proofs_e_wz import check_spawn_flags
        check_spawn_flags(original_args, original_kwargs, args, kwargs, no_window)
        original(self, *args, **kwargs)

    setattr(__init__, _HIDDEN_DEFAULT_MARKER, True)
    return __init__


def install_hidden_subprocess_default() -> bool:
    """Make ``subprocess.Popen`` start console children without a window on Windows.

    A backend without a console (pythonw, a detached or service launch) makes
    every console child it starts, such as git.exe or wsl.exe, open a visible
    console window. This is the safety net behind ``hidden_windows_subprocess_kwargs``:
    it wraps ``Popen.__init__`` to add ``CREATE_NO_WINDOW`` only when the caller
    passed no creationflags. It also gives a batch file its arguments safely
    (``batch_file_as_line``). Explicit hidden launches also suppress pointer
    feedback; explicit flags and visible/detached startup stay intact. ``run``, ``check_output``
    and asyncio subprocesses go through ``Popen`` and are covered too. Calling it
    again is a no-op, and it does nothing off Windows. Returns True when the
    default is active.
    """
    from .proofs_e_wz import check_hidden_install
    original = subprocess.Popen.__init__
    if os.name != "nt":
        check_hidden_install(original, subprocess.Popen.__init__, False, False)
        return False
    if getattr(original, _HIDDEN_DEFAULT_MARKER, False):
        check_hidden_install(original, subprocess.Popen.__init__, True, True)
        return True
    subprocess.Popen.__init__ = _hidden_popen_init(
        original, getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
    check_hidden_install(original, subprocess.Popen.__init__, True, True)
    return True



def split_process_command(command: str) -> list[str]:
    """Decode the platform command line produced by shell_join/list2cmdline."""
    import shlex
    if not command.strip():
        return []
    if os.name != "nt":
        return shlex.split(command)
    import ctypes
    from ctypes import wintypes
    argc = ctypes.c_int()
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    parse = shell32.CommandLineToArgvW
    parse.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    parse.restype = ctypes.POINTER(wintypes.LPWSTR)
    argv = parse(command, ctypes.byref(argc))
    if not argv:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return [argv[index] for index in range(argc.value)]
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(argv)


def windows_pid_alive(pid: int) -> bool | None:
    """Check Windows process state without depending on tasklist permissions."""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        open_process = kernel32.OpenProcess
        open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        open_process.restype = wintypes.HANDLE
        get_exit_code = kernel32.GetExitCodeProcess
        get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        get_exit_code.restype = wintypes.BOOL
        close_handle = kernel32.CloseHandle
        close_handle.argtypes = [wintypes.HANDLE]
        close_handle.restype = wintypes.BOOL

        process_query_limited_information = 0x1000
        still_active = 259
        handle = open_process(process_query_limited_information, False, int(pid))
        if not handle:
            error = ctypes.get_last_error()
            if error == 5:  # Access denied still proves that the PID exists.
                return True
            if error == 87:  # Invalid parameter means there is no such PID.
                return False
            return None
        try:
            exit_code = wintypes.DWORD()
            if not get_exit_code(handle, ctypes.byref(exit_code)):
                return None
            return exit_code.value == still_active
        finally:
            close_handle(handle)
    except (AttributeError, ImportError, OSError, TypeError, ValueError):
        return None



def process_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        return windows_pid_alive(pid) is True
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True
