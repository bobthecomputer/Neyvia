"""Fast path and quiet repair for model tool calls (night 40, plan ideas 26 and 27).

Measured on 31 Oct in 16 native chats: three quarters of all tool calls were shell commands at a median of 3.7 s,
and most of those were plain file reads, searches and listings. Every command starts a new shell (about 0.6-0.9 s
for PowerShell alone, 2-3 s under load). This module does three things for `terminal.exec`:

1. classify(): says what a command really is (file read, search, listing, write, git, script, real run). The
   measuring script scripts/tool_stats.py uses the same classifier.
2. route(): serves a plain read, search or listing without starting a shell. Files are read in this process, rg/git/
   python and friends are started directly (no PowerShell in between). A command it does not fully understand is
   never served here; it runs in the shell exactly as before.
3. repair(): when a call fails for a known reason, fix it and retry once before the model sees the error, and record
   the repair (in the result and in `.agent_control/tool_repairs.jsonl`).

Nothing here widens authority: it runs only inside `terminal.exec`, after the gateway has already allowed it.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .subprocess_utils import hidden_windows_subprocess_kwargs

# --------------------------------------------------------------------------------------------------------------
# Classification
# --------------------------------------------------------------------------------------------------------------

READ = {"get-content", "gc", "cat", "type", "head", "tail", "more", "sed"}
SEARCH = {"rg", "grep", "egrep", "fgrep", "findstr", "select-string", "sls", "ack", "fd"}
LIST = {"get-childitem", "gci", "ls", "dir", "test-path", "get-item", "gi", "pwd", "get-location", "resolve-path",
        "split-path", "join-path", "get-filehash", "get-itemproperty", "stat", "wc", "tree"}
WRITE = {"set-content", "sc", "add-content", "ac", "out-file", "new-item", "ni", "copy-item", "cp", "copy",
         "move-item", "mv", "move", "rename-item", "ren", "remove-item", "rm", "del", "erase", "rmdir", "rd", "mkdir",
         "md", "tee-object", "tee", "clear-content", "apply_patch", "patch", "touch", "set-itemproperty"}
NAV = {"set-location", "cd", "sl", "pushd", "popd", "write-output", "echo", "write-host", "get-date", "start-sleep",
       "sleep", "out-null", "true", "exit", "set-variable", "clear", "cls"}
GIT_READ = {"status", "diff", "log", "show", "branch", "rev-parse", "ls-files", "remote", "blame", "describe", "rev-list",
            "cat-file", "shortlog", "diff-tree", "ls-tree", "merge-base", "symbolic-ref", "for-each-ref", "grep",
            "check-ignore", "whatchanged", "name-rev", "ls-remote", "count-objects", "var", "version", "--version",
            "config"}
SYSTEM = {"get-process", "get-ciminstance", "get-wmiobject", "tasklist", "taskkill", "stop-process", "get-counter",
          "get-service", "nvidia-smi", "get-command", "where", "which", "hostname", "whoami", "ipconfig", "netstat",
          "get-psdrive", "get-volume", "wmic", "systeminfo", "get-netTCPConnection", "get-nettcpconnection", "ping",
          "curl", "invoke-webrequest", "iwr", "invoke-restmethod", "irm", "wsl"}
# Highest first: a chain is as consequential as its most consequential part.
PRIORITY = ["run", "git-write", "script-write", "write", "script", "system", "git-read", "search", "read", "list", "nav"]
FILE_KINDS = {"read", "search", "list", "write"}
GENERATED_FOLDERS = {"node_modules", ".git", "target", "__pycache__", ".venv", "venv", "dist", ".next", ".cache",
                     ".mypy_cache", ".pytest_cache", "build", ".gradle", "Pods"}

_PY_WRITE = re.compile(r"write_text|write_bytes|open\([^)]*['\"][wax]b?\+?['\"]|shutil\.(?:copy|move|rmtree)|os\.(?:remove|rename|replace|makedirs|unlink)|\.mkdir\(|\.unlink\(|subprocess|urlretrieve|\.to_csv|\.save\(|json\.dump\(")


def unwrap(raw: str) -> tuple[str, str]:
    """Split a recorded command line (the form Codex streams show) into (shell, inner command)."""
    text = (raw or "").strip()
    match = re.match(r'^"?[^"]*?(powershell|pwsh)(?:\.exe)?"?\s+((?:-\w+(?:\s+\w+)?\s+)*?)-Command\s+(.*)$', text, re.S | re.I)
    if match:
        inner = match.group(3).strip()
        shell = "powershell"
    else:
        match = re.match(r'^"?[^"]*?cmd(?:\.exe)?"?\s+(?:/\w\s+)*?/c\s+(.*)$', text, re.S | re.I)
        if match:
            inner, shell = match.group(1).strip(), "cmd"
        else:
            return "", text
    if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in "\"'":
        quote = inner[0]
        inner = inner[1:-1]
        if quote == '"':
            inner = inner.replace('\\"', '"')
        else:
            inner = inner.replace("''", "'")
    return shell, inner


NEWLINES = (chr(10), chr(13))


def _segments(command: str, *, pipes: bool = True, chains: bool = True, conditions: bool = True) -> list[str]:
    """Top-level pieces of a command, split outside quotes and here-strings. `chains` splits on ; && || and newlines
    (without `conditions` not on && and ||), `pipes` splits on a single |."""
    pieces: list[str] = []
    current: list[str] = []
    index, quote, length = 0, "", len(command)
    while index < length:
        char = command[index]
        if quote:
            current.append(char)
            if char == quote:
                if quote == "'" and command[index + 1:index + 2] == "'":
                    current.append("'")
                    index += 1
                else:
                    quote = ""
            elif char == "`" and quote == '"':
                current.append(command[index + 1:index + 2])
                index += 1
            index += 1
            continue
        if char in "\"'":
            if current and current[-1] == "@" and command[index + 1:index + 2] in NEWLINES:
                end = command.find(char + "@", index + 1)
                end = length if end < 0 else end + 2
                current.append(command[index:end])
                index = end
                continue
            quote = char
            current.append(char)
            index += 1
            continue
        double = command[index:index + 2] in ("&&", "||")
        if chains and (char in ";" + "".join(NEWLINES) or double and conditions) or pipes and char == "|" and not double:
            if "".join(current).strip():
                pieces.append("".join(current).strip())
            current = []
            index += 2 if double else 1
            continue
        current.append(char)
        index += 1
    if "".join(current).strip():
        pieces.append("".join(current).strip())
    return pieces


def _words(segment: str) -> list[str]:
    return re.findall(r"""'(?:[^']|'')*'|"(?:[^"\\`]|\\.|`.)*"|\S+""", segment)


def _segment_kind(segment: str) -> str:
    text = segment.strip()
    if not text:
        return "nav"
    if text.startswith(("@'", '@"')):
        return "script-write" if _PY_WRITE.search(text) else "script"
    words = _words(text)
    if not words:
        return "nav"
    first = words[0].strip("'\"&").lower()
    while first in {"&", "."} and len(words) > 1:
        words = words[1:]
        first = words[0].strip("'\"").lower()
    if first.startswith("$") and "=" in first:
        return "nav"
    if first.startswith("$") or first.startswith("(") or first.startswith("["):
        return "other"
    first = os.path.basename(first.replace("\\", "/"))
    first = re.sub(r"\.(exe|cmd|bat|ps1)$", "", first)
    if first == "git":
        rest = [w.strip("'\"") for w in words[1:] if not w.startswith("-")]
        sub = rest[0].lower() if rest else ""
        if sub in {"stash", "worktree", "remote", "branch", "config", "tag"}:
            flags = " ".join(words[2:]).lower()
            if sub == "stash" and "list" in flags or sub == "worktree" and "list" in flags:
                return "git-read"
            if sub in {"remote", "branch", "config", "tag"} and not re.search(r"\b(add|delete|-d|-D|-m|-M|set|unset|--set|--unset|-f|-a)\b|=|\s[^-\s]\S+\s+\S+", " ".join(words[2:])):
                return "git-read"
            return "git-write" if sub in {"stash", "worktree"} or rest[1:] else "git-read"
        if sub == "grep":
            return "search"
        return "git-read" if sub in GIT_READ else "git-write"
    if first in {"python", "python3", "py", "node"} and re.search(r"\s-c\s", " " + text):
        return "script-write" if _PY_WRITE.search(text) else "script"
    if first in READ:
        return "read"
    if first in SEARCH:
        return "search"
    if first in LIST:
        return "list"
    if first in WRITE:
        return "write"
    if first in NAV:
        return "nav"
    if first in SYSTEM:
        return "system"
    return "run"


def _has_redirect(command: str) -> bool:
    stripped = re.sub(r"""'(?:[^']|'')*'|"(?:[^"\\`]|\\.|`.)*\"""", "", command)
    stripped = re.sub(r"\d?>&\d|2>\s*\$null|\d?>\s*/dev/null|\|\s*Out-Null", "", stripped, flags=re.I)
    return bool(re.search(r"(?<![-=<])>{1,2}", stripped))


def classify(command: str) -> dict[str, Any]:
    """What a command really is. `kind` is the most consequential part; `fileWork` is true for plain file reading,
    searching, listing or writing; `readOnly` is true when nothing is changed."""
    kinds: list[str] = []
    # Only the first stage of a pipeline is a command; later stages are filters (Select-Object, Sort-Object).
    for chunk in _segments(command, pipes=False):
        stages = _segments(chunk, chains=False)
        kinds.append(_segment_kind(stages[0]) if stages else "nav")
        kinds.extend("write" for stage in stages[1:] if _segment_kind(stage) == "write")
    if _has_redirect(command):
        kinds.append("write")
    kind = next((candidate for candidate in PRIORITY if candidate in kinds), "nav")
    return {
        "kind": kind,
        "kinds": kinds,
        "fileWork": kind in FILE_KINDS,
        "readOnly": kind in {"read", "search", "list", "nav", "git-read"},
    }


# --------------------------------------------------------------------------------------------------------------
# Quiet repair: a call that fails for a known reason is fixed and retried once before the model sees the error
# --------------------------------------------------------------------------------------------------------------

REPAIR_LOG = "tool_repairs.jsonl"
_NOT_FOUND = re.compile(r"is not recognized|CommandNotFoundException|n.est pas reconnu|command not found|"
                        r"ObjectNotFound: \(\w+:String\)", re.I)
_PARAM_ERROR = re.compile(r"A parameter cannot be found|ParameterBindingException", re.I)
_QUOTING = re.compile(r"SyntaxError|unterminated|EOL while scanning|unexpected EOF|ParserError|UnexpectedToken|"
                      r"Missing (?:closing|terminator)", re.I)
_CHAIN = re.compile(r"is not a valid statement separator", re.I)
_MISSING = [
    re.compile(r"Cannot find path '([^']+)'"),
    re.compile(r"can't open file '([^']+)'"),
    re.compile(r"rg: ([^\r\n:]+?): (?:The system cannot find|No such file|Le fichier sp)"),
    re.compile(r"No such file or directory: '([^']+)'"),
    re.compile(r"FileNotFoundError:.*?'([^']+)'"),
]
_GREP_FLAGS = {"-r": "", "-R": "", "-n": "-n", "-i": "-i", "-l": "-l", "-w": "-w", "-v": "-v", "-c": "-c", "-E": "",
               "-rn": "-n", "-nr": "-n", "-rl": "-l", "-ri": "-i", "-rin": "-in", "-rni": "-in", "-in": "-in"}


def _record(root: str | Path, row: dict[str, Any]) -> None:
    try:
        folder = Path(root) / ".agent_control"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / REPAIR_LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": round(time.time(), 3), **row}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _quoted(word: str) -> str | None:
    """``word`` in quotes that PowerShell, cmd and bash all read the same way, or None when there are none. A doubled '
    is an apostrophe in PowerShell only: in bash it is nothing, so "it's" arrived as "its"."""
    if not re.search(r'["$`\u201c-\u201e]|\\\\|\\$', word):
        return f'"{word}"'
    return None if re.search(r"['\u2018-\u201b]", word) else f"'{word}'"


def _replace_word(command: str, old: str, new: str) -> str:
    # A folder may be called x$(...) or a&b, and one that came with a project would be a command of its own here.
    plain = re.fullmatch(r"[\w./:~\\-]+" if os.name == "nt" else r"[\w./:~-]+", new)
    quoted = new if plain else _quoted(new)
    if quoted is None:
        return command
    for variant in (f"'{old}'", f'"{old}"', old):
        if variant in command:
            return command.replace(variant, quoted, 1)
    return command


def _unique_named(name: str, base: Path) -> Path | None:
    """The only file or folder called `name` under `base` (generated folders skipped), or None."""
    found: list[Path] = []
    deadline = time.monotonic() + 1.5
    seen = 0
    for folder, dirs, files in os.walk(base):
        dirs[:] = [item for item in dirs if item not in GENERATED_FOLDERS]
        for entry in (*dirs, *files):
            seen += 1
            if entry.lower() == name.lower():
                found.append(Path(folder) / entry)
        if len(found) > 1 or seen > 80_000 or time.monotonic() > deadline:
            break
    return found[0] if len(found) == 1 else None


def _fix_path(command: str, text: str, cwd: Path, root: Path) -> tuple[str, str] | None:
    """A read-only command named a path that does not exist: use the path that was meant, when it is certain."""
    if not classify(command)["readOnly"]:
        return None
    missing = next((m.group(1) for pattern in _MISSING for m in [pattern.search(text)] if m), None)
    if not missing:
        return None
    from .tool_fastpath import tokenize
    wanted = Path(missing)
    for chain in _segments(command, pipes=False):
        for stage in _segments(chain, chains=False):
            for word in tokenize(stage, lenient=True) or []:
                if word.startswith("-") or not word:
                    continue
                candidate = Path(word) if Path(word).is_absolute() else cwd / word
                if os.path.normcase(os.path.normpath(candidate)) != os.path.normcase(os.path.normpath(wanted)):
                    continue
                options: list[tuple[Path, str]] = []
                swapped = Path(word.replace("/", "\\") if "/" in word else word.replace("\\", "/"))
                alt = swapped if swapped.is_absolute() else cwd / swapped
                if alt.exists():
                    options.append((alt, "the same path with the other slash direction"))
                if not Path(word).is_absolute() and (root / word).exists() and root != cwd:
                    options.append((root / word, "the same path under the workspace root"))
                if not options:
                    unique = _unique_named(Path(word).name, cwd if cwd.is_dir() else root)
                    if unique is not None:
                        options.append((unique, f"the only item named {Path(word).name} under {cwd}"))
                if options:
                    path, why = options[0]
                    return _replace_word(command, word, str(path)), f"'{word}' does not exist; used {path} ({why})"
    return None


def _fix_python_quoting(command: str, text: str, cwd: Path, root: Path) -> tuple[str, str] | None:
    """python -c "..." that PowerShell or cmd quoting broke: put the code in a file and run that instead."""
    if not _QUOTING.search(text):
        return None
    chains = _segments(command, pipes=False)
    if len(chains) != 1:
        return None
    from .tool_fastpath import tokenize
    ends: list[int] = []
    words = tokenize(chains[0], lenient=True, ends=ends)
    if not words or os.path.basename(words[0]).lower().removesuffix(".exe") not in {"python", "python3", "py"}:
        return None
    flags = [i for i, w in enumerate(words) if w == "-c"]
    if not flags or flags[0] + 1 >= len(words):
        return None
    index = flags[0]
    code = words[index + 1]
    # Everything around the code stays as it was typed: the shell still has to read its quotes, *.txt and ~ itself.
    before, after = chains[0][:ends[index - 1]], chains[0][ends[index + 1]:]
    if os.name == "nt" and '\\"' in before + after:
        return None  # PowerShell ends the word at \", so the program would get other words than were meant
    import hashlib
    folder = root / ".agent_control" / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / ("repair-" + hashlib.sha256(code.encode("utf-8")).hexdigest()[:12] + ".py")
    named = _quoted(str(script))
    if named is None:
        return None
    script.write_text(code + "\n", encoding="utf-8")
    return f"{before} {named}{after}", "the code of python -c was run from a file because the shell quoting broke it"


def _fix_unix_in_powershell(command: str, text: str, cwd: Path, root: Path) -> tuple[str, str] | None:
    if not (_NOT_FOUND.search(text) or _PARAM_ERROR.search(text)):
        return None
    stripped = command.strip()
    if re.match(r"python3(\.exe)?\s", stripped) and _NOT_FOUND.search(text):
        return re.sub(r"^python3(\.exe)?", "python", stripped, count=1), "python3 is not on this PC; python is"
    match = re.match(r"(?:ls|ll|dir)\s+-([la1hAFtr]+)(?:\s+|$)", stripped)
    if match and _PARAM_ERROR.search(text):
        letters, rest = match.group(1), stripped[match.end():]
        if "t" in letters and not re.search(r"[|;&\n]", rest):
            return (f"Get-ChildItem -Force {rest}".rstrip() + " | Sort-Object LastWriteTime" + ("" if "r" in letters else " -Descending"),
                    "ls -t is not PowerShell; Get-ChildItem -Force with Sort-Object LastWriteTime lists in the same order")
        if not set(letters) & {"t", "r"}:
            return "Get-ChildItem -Force " + rest, "ls -la is not PowerShell; Get-ChildItem -Force lists the same"
    match = re.match(r"which\s+(\S+)\s*$", stripped)
    if match:
        return f"Get-Command {match.group(1)} | Select-Object -ExpandProperty Source", "which is not PowerShell; Get-Command finds it"
    if re.match(r"grep\s", stripped) and _NOT_FOUND.search(text) and shutil.which("rg"):
        from .subprocess_utils import powershell_quoted
        from .tool_fastpath import tokenize
        words = tokenize(stripped)
        if words and all(w in _GREP_FLAGS or not w.startswith("-") for w in words[1:]):
            mapped = [_GREP_FLAGS[w] for w in words[1:] if w in _GREP_FLAGS and _GREP_FLAGS[w]]
            rest = [w for w in words[1:] if not w.startswith("-")]
            if rest:
                quoted = [powershell_quoted(w) for w in rest]
                return " ".join(["rg", *mapped, *quoted]), "grep is not installed here; rg searches the same way"
    return None


def _fix_chain_operator(command: str, text: str, cwd: Path, root: Path) -> tuple[str, str] | None:
    """Windows PowerShell 5.1 has no && or ||."""
    if not _CHAIN.search(text) or "||" in command:
        return None
    parts = [part.strip() for part in re.split(r"\s&&\s", command) if part.strip()]
    if len(parts) < 2 or parts != _segments(command, pipes=False):
        # A quoted && is data. Do not reinterpret a mixed chain either.
        return None
    rebuilt = parts[-1]
    for part in reversed(parts[:-1]):
        rebuilt = f"{part}; if ($?) {{ {rebuilt} }}"
    return rebuilt, "this PowerShell has no &&; each step now runs only if the one before succeeded"


def _fix_git_identity(command: str, text: str, cwd: Path, root: Path) -> tuple[str, str] | None:
    if "Author identity unknown" not in text and "unable to auto-detect email" not in text:
        return None
    match = re.match(r"git\s+commit\b", command.strip())
    if not match or " -c user." in command:
        return None
    return ('git -c user.name=Neyvia -c user.email=neyvia@localhost commit' + command.strip()[match.end():],
            "git had no author configured; committed as Neyvia <neyvia@localhost> (no git setting was changed)")


REPAIRS: list[tuple[str, Callable[..., tuple[str, str] | None]]] = [
    ("unix-command-in-powershell", _fix_unix_in_powershell),
    ("chain-operator", _fix_chain_operator),
    ("quoting-broke-python", _fix_python_quoting),
    ("path-not-found", _fix_path),
    ("git-identity", _fix_git_identity),
]


_PYTHON3_MISSING = re.compile(  # as PowerShell, cmd, sh or bash, and zsh say it
    r"(?:\x1b\[[\d;]*m)*python3(?:\.exe)? ?: (?:\x1b\[[\d;]*m)*[^\n]{0,20}python3|'python3(?:\.exe)?' |"
    r"\S*sh: (?:line )?(?:\d+: )?python3: |\S*sh:(?:\d+:)? command not found: python3")


_LOOKS = {"read", "search", "list", "nav", "git-read"}
_FILTER = re.compile(r"(?:select|sort|where|measure|format)-\w+|out-(?:null|string)|sort|uniq|cut|tr|nl|jq", re.I)


def _only_looks_after_failure(command: str, *, whole: bool = False) -> bool:
    """Whether running this command again repeats nothing but looking, when its first part is the one that failed. What
    stands behind ``&&`` did not run then; what stands behind ``;``, ``|``, ``||``, ``&`` or on a new line did. With
    ``whole`` the failed part can be any of them, so all of them must only look."""
    if "$(cat <<" not in command and re.search(r"\$\((?!cat\b)|`", re.sub(r"'[^']*'", "", command)):
        return False  # a command inside the command ran before the outer one failed
    plain = re.sub(r"'[^']*'|\"(?:[\\`].|[^\"])*\"", "''", command)
    plain = re.sub(r"\d?>&\d|\d?>\s*(?:/dev/null|\$null)", "", plain, flags=re.I)
    pieces = re.split(r"(&&|\|\||[;&|\r\n])", plain)
    ran = whole
    for at in range(0, len(pieces), 2):
        ran = ran or at > 0 and pieces[at - 1] != "&&"
        piece = pieces[at].strip()
        if not ran or not piece:
            continue
        if re.search(r"[$(<>]", piece):
            return False  # it writes a file, or runs something this reading does not see
        words = piece.split()
        if words[0].lower() in {"sed", "fd", "sort"} and any(re.match(r"-\w*[ixXo]|--(?:in-place|exec|output)", word) for word in words[1:]):
            return False
        if _segment_kind(piece) not in _LOOKS and not _FILTER.fullmatch(words[0]):
            return False
    return True


def _never_started(cause: str, command: str, said: str, shell: str = "") -> bool:
    """Whether the failed command certainly did nothing yet that would matter twice. A repaired command runs again from its
    beginning, and one that got part of the way would then do that part twice: send twice, add twice. ``said`` is all it
    printed."""
    said = said.strip()
    if cause == "chain-operator":
        return said.startswith(("At ", "The token "))  # PowerShell read all of it and ran none; not a program that says so
    if cause == "path-not-found":
        return _only_looks_after_failure(command, whole=True)
    if cause == "quoting-broke-python":
        if shell == "bash" and _bash_kept_the_words(command):
            return False  # Python got this very code, so the mistake it found is somewhere else
        if "Traceback (most recent call last)" in said:
            return False
        # Python reads all of the code before it runs any, and says so first. What it says about another file, or after
        # other words, came from code that was running.
        if re.match(r'(?:\S+ : )?\s*File "<string>", line \d+', said):
            return True
        # PowerShell reads all of a command first as well.
        return said.startswith("ParserError:") or re.search(r"CategoryInfo\s*:\s*ParserError", said) is not None
    if cause == "unix-command-in-powershell" and re.match(r"python3(\.exe)?\s", command.strip()):
        # A script that ran can say the same words about a program of its own.
        return _PYTHON3_MISSING.match(said) is not None and _only_looks_after_failure(command)
    # The first program did nothing; what stands after it may have run.
    return _only_looks_after_failure(command)


def _bash_kept_the_words(command: str) -> bool:
    from .tool_fastpath import tokenize
    try:
        return not re.search(r"[$`]", command) and shlex.split(command) == tokenize(command, lenient=True)
    except ValueError:
        return False


def applies_to_shell(cause: str, shell: str) -> bool:
    """A rule learned from one interpreter need not apply to the next command."""
    if cause not in {"chain-operator", "unix-command-in-powershell"}:
        return True
    return shell == "powershell" or (shell == "auto" and os.name == "nt")


def repair(arguments: dict[str, Any], result: dict[str, Any], *, default_cwd: str | Path,
           attempt: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Fix a failed terminal.exec call for a known reason and retry once. The result says what changed."""
    if result.get("ok") or os.environ.get("NEYVIA_TOOL_REPAIR", "1") == "0":
        return result
    command = str(arguments.get("command") or "")
    stdout, stderr = str(result.get("stdout") or ""), str(result.get("stderr") or "")
    root = Path(default_cwd)
    info = classify(command)
    if info["kind"] == "search" and result.get("exitCode") == 1 and not stdout.strip() and not stderr.strip() \
            and not result.get("timedOut"):
        note = {"cause": "search-no-match", "change": "exit code 1 from a search means nothing matched; "
                                                      "reported as a finished search with no matches"}
        _record(root, {**note, "command": command, "worked": True})
        # The verified-operation check wants exit code 0 from a command that succeeded, so report 0 and keep the real one.
        return {**result, "ok": True, "status": "completed", "error": "", "exitCode": 0, "originalExitCode": result.get("exitCode"),
                "noMatch": True, "repairs": [note]}
    if result.get("timedOut") or result.get("captureIncomplete"):
        return result
    text = stdout + "\n" + stderr
    try:
        cwd = Path(str(arguments.get("cwd") or default_cwd)).expanduser()
        cwd = (root / cwd if not cwd.is_absolute() else cwd).resolve()
    except OSError:
        cwd = root
    for cause, fix in REPAIRS:
        if not applies_to_shell(cause, result.get("shell") or arguments.get("shell", "auto")):
            continue
        try:
            fixed = fix(command, text, cwd, root)
        except (OSError, ValueError):
            fixed = None
        if not fixed or fixed[0] == command or not _never_started(cause, command, text, str(result.get("shell") or "")):
            continue
        new_command, change = fixed
        retry = attempt({**arguments, "command": new_command})
        worked = bool(retry.get("ok"))
        row = {"cause": cause, "change": change, "was": command, "now": new_command}
        _record(root, {**row, "worked": worked})
        if worked:
            # Plan 41 (idea 27): a repair seen in two chats becomes a standing rule (learned_rules.py).
            try:
                from . import learned_rules
                learned_rules.learn_repair({**row, "at": round(time.time(), 3)}, chat=_chat_identity())
            except (OSError, ValueError):
                pass
        if worked:
            return {**retry, "command": command, "repairedCommand": new_command, "repairs": [row]}
        return {**result, "repairs": [{**row, "worked": False}]}
    return result


def run_command(arguments: dict[str, Any], *, default_cwd: str | Path,
                execute: Callable[..., dict[str, Any]]) -> dict[str, Any]:
    """terminal.exec with the fast path and quiet repair. `execute` is the shell runner; its errors are unchanged."""
    from . import tool_fastpath

    def attempt(args: dict[str, Any]) -> dict[str, Any]:
        served = tool_fastpath.route(args, default_cwd=default_cwd)
        return served if served is not None else execute(args, default_cwd=default_cwd)

    # Plan 41 (idea 27): standing rules learned from earlier repairs rewrite a known habit before the first run.
    from . import learned_rules
    original = str(arguments.get("command") or "")
    command, applied = learned_rules.before_run(original, cwd=arguments.get("cwd") or default_cwd, root=default_cwd,
                                               shell=arguments.get("shell", "auto"))
    if applied:
        arguments = {**arguments, "command": command}
    result = repair(arguments, attempt(arguments), default_cwd=default_cwd, attempt=attempt)
    if applied:
        result = {**result, "command": original, "ruledCommand": command, "learnedRules": applied}
    return result


def _chat_identity() -> str:
    """Which chat a repair happened in, as far as this process knows; the day when it does not."""
    for name in ("NEYVIA_CHAT_ID", "NEYVIA_SESSION_ID", "NEYVIA_TURN_ID", "CODEX_THREAD_ID"):
        if os.environ.get(name):
            return f"{name.lower()}:{os.environ[name]}"
    return "day:" + time.strftime("%Y-%m-%d")
