"""Answer plain file reads, listings and program calls without starting a shell (night 40, plan idea 26).

Every `terminal.exec` command starts a new shell (about 0.6-0.9 s for PowerShell, 2-3 s under load) and, measured on
31 Oct, a third of all tool calls were plain file reads, searches or listings. `route()` answers those directly:

* a file read (Get-Content, cat, type, head, tail, sed -n), a listing (ls, dir, Get-ChildItem without -Recurse,
  Test-Path, pwd) is served inside this process, in milliseconds;
* one plain program call (rg, git, python, node, ...) is started directly, with no PowerShell in between;
* anything else (pipes, variables, redirects, loops, unknown commands, writes) returns None and runs in the shell
  exactly as before. A command is never guessed at: if one word is not understood, the shell runs it.

Only runs inside `terminal.exec`, after the gateway has allowed it, so it grants nothing new. Set
NEYVIA_TOOL_FAST_PATH=0 to switch it off.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .tool_repair import _segments

_SYNTAX = set("|&<>(){}$`;,")
READ_FULL_LIMIT = 4 * 1024 * 1024
TAIL_FILE_LIMIT = 64 * 1024 * 1024
DEFAULT_TIMEOUT_MS = 30_000
PART_LIMIT = 50_000  # one part of a command is read this far; the caller's limit then applies to the whole answer
DIRECT_PROGRAMS = {"rg", "git", "python", "py", "node", "uv", "cargo", "rustc", "ffmpeg", "ffprobe", "magick", "pip",
                   "pytest", "ruff", "gh", "jq", "7z", "tar"}


_BACKTICK = {"n": "\n", "t": "\t", "r": "\r", "0": "\0", '"': '"', "`": "`", "'": "'", "$": "$"}


def tokenize(segment: str, *, lenient: bool = False, escapes: bool = False,
             ends: list[int] | None = None) -> list[str] | None:
    """The words of one plain command with quotes removed, or None when it uses shell syntax this module will not
    interpret (variables, subexpressions, pipes, redirects, arrays, backtick escapes). `lenient` also reads a
    backslash-escaped double quote inside double quotes the way a C program would (used only to repair quoting).
    `escapes` reads PowerShell's backtick escapes inside double quotes (`n, `t, `", ...), as the shell itself does.
    `ends` receives where each word stops in the stripped segment, quotes included."""
    text = segment.strip()
    words: list[str] = []
    current: list[str] = []
    started = False
    quote = ""
    index = 0
    while index < len(text):
        char = text[index]
        if quote == "'":
            if char == "'":
                if text[index + 1:index + 2] == "'":
                    current.append("'")
                    index += 2
                    continue
                quote = ""
            else:
                current.append(char)
        elif quote == '"':
            if char == "\\" and text[index + 1:index + 2] == '"':
                if not lenient:
                    return None
                current.append('"')
                index += 2
                continue
            if char == '"':
                if text[index + 1:index + 2] == '"':
                    current.append('"')
                    index += 2
                    continue
                quote = ""
            elif escapes and char == "`" and text[index + 1:index + 2] in _BACKTICK and index + 1 < len(text):
                current.append(_BACKTICK[text[index + 1]])
                index += 2
                continue
            elif char in "$`":
                return None
            else:
                current.append(char)
        elif char in "'\"":
            quote, started = char, True
        elif char.isspace():
            if current or started:
                words.append("".join(current))
                current, started = [], False
                if ends is not None:
                    ends.append(index)
        elif char in _SYNTAX or (char in "@#" and not current and not started):
            return None
        else:
            current.append(char)
        index += 1
    if quote:
        return None
    if current or started:
        words.append("".join(current))
        if ends is not None:
            ends.append(index)
    return words or None


class _Refuse(Exception):
    """The command is not one the fast path can answer exactly; the shell runs it."""


class _Failed(Exception):
    def __init__(self, text: str, silent: bool = False):
        super().__init__(text)
        self.text = text
        self.silent = silent


def _flag(word: str) -> str:
    return word.lower() if word.startswith("-") and len(word) > 1 else ""


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _decode(raw: bytes) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    from .text_encoding import shown
    return shown(raw)  # an older Windows file keeps its accents here too


def _resolve(path: str, cwd: Path, *, wildcard: bool) -> list[Path]:
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = cwd / candidate
    if wildcard and any(ch in path for ch in "*?["):
        hits = sorted(Path(item) for item in glob.glob(str(candidate)))
        if not hits:
            raise _Failed(f"Cannot find path '{candidate}' because it does not exist.")
        return hits
    return [candidate]


def _refuse_odd_encoding(path: Path) -> None:
    """UTF-16/32 and binary files are decoded by PowerShell in ways this module does not reproduce."""
    with open(path, "rb") as handle:
        start = handle.read(4096)
    if start.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in start:
        raise _Refuse("encoding")


def _unix_lines(path: Path) -> list[str]:
    """The lines of a file as head, tail and sed print them: bytes as they are, line endings kept, no newline invented
    after a last line that has none. Files with a byte order mark or a lone carriage return go to the shell."""
    if not path.exists():
        raise _Failed(f"{path}: No such file or directory")
    if path.is_dir():
        raise _Refuse("directory")
    if path.stat().st_size > READ_FULL_LIMIT:
        raise _Refuse("large")
    _refuse_odd_encoding(path)
    data = path.read_bytes()
    if data.startswith(b"\xef\xbb\xbf") or re.search(rb"\r(?!\n)", data):
        raise _Refuse("encoding")
    return re.findall(r"[^\n]*\n|[^\n]+", _decode(data))


def _lines_out(lines: list[str]) -> str:
    return "\n".join(lines) + "\n" if lines else ""


def _read_lines(path: Path, *, head: int | None, tail: int | None, raw: bool) -> str:
    if not path.exists():
        raise _Failed(f"Cannot find path '{path}' because it does not exist.")
    if path.is_dir():
        raise _Refuse("directory")
    size = path.stat().st_size
    _refuse_odd_encoding(path)
    if raw:
        if size > READ_FULL_LIMIT:
            raise _Refuse("large")
        text = _decode(path.read_bytes())
        return text + "\n" if text else ""  # PowerShell writes a newline after the raw string
    if head is not None and tail is None:
        if head <= 0:
            return ""
        collected: list[str] = []
        with open(path, "rb") as handle:
            for chunk in handle:
                collected.append(_decode(chunk).rstrip("\r\n"))
                if len(collected) >= head:
                    break
        return _lines_out(collected)
    if tail is not None:
        if size > TAIL_FILE_LIMIT:
            raise _Refuse("large")
        lines = _decode(path.read_bytes()).splitlines()
        return _lines_out(lines[-tail:] if tail > 0 else [])
    if size > READ_FULL_LIMIT:
        raise _Refuse("large")
    return _lines_out(_decode(path.read_bytes()).splitlines())


def _apply_select(text: str, select: list[tuple] | None) -> str:
    """Run the pipe stages after a command, in the order written: Select-Object -Skip/-First/-Last. (Select-String is left to the shell: it wraps and spaces its lines in ways
    only PowerShell reproduces.)"""
    if not select:
        return text
    if any(op[0] in {"props", "expand"} for op in select):
        raise _Refuse("property select on text")  # only listings carry objects with properties
    lines = text.splitlines()
    for op in select:
        if op[0] == "skip":
            lines = lines[op[1]:]
        elif op[0] == "first":
            lines = lines[:op[1]]
        elif op[0] == "last":
            lines = lines[-op[1]:] if op[1] > 0 else []
    return _lines_out(lines)


# File and folder properties a listing can be narrowed to (Select-Object Name,Length / -ExpandProperty FullName).
_PROPS = {name.lower(): name for name in ("Name", "FullName", "Length", "Mode", "LastWriteTime", "Extension",
                                          "BaseName", "DirectoryName")}
_PROP_LIST = re.compile(r"\s*(?:select-object|select)\s+(?:-property\s+)?([A-Za-z]+(?:\s*,\s*[A-Za-z]+)+)(?=\s|$)", re.I)


def _select_stage(stage: str) -> list[tuple]:
    props: list[str] | None = None
    listed = _PROP_LIST.match(stage)
    if listed:  # a comma is shell syntax to tokenize(), so the property list is read first
        props = [part.strip() for part in listed.group(1).split(",")]
        stage = stage[:listed.start(1)] + "__props__" + stage[listed.end(1):]
    words = tokenize(stage, escapes=True)
    if not words:
        raise _Refuse("pipe")
    if words[0].lower() not in {"select-object", "select"}:
        raise _Refuse("pipe")
    found: dict[str, int] = {}
    expand = ""
    index = 1
    while index < len(words):
        word = words[index]
        flag = _flag(word)
        value = _int(words[index + 1]) if index + 1 < len(words) else None
        if flag in {"-first", "-last", "-skip"} and value is not None and flag[1:] not in found:
            found[flag[1:]] = value
            index += 2
        elif flag == "-expandproperty" and index + 1 < len(words) and not expand:
            expand = words[index + 1]
            index += 2
        elif flag == "-property" and index + 1 < len(words) and words[index + 1] == "__props__":
            index += 2
        elif flag == "-property" and index + 1 < len(words) and props is None:
            props = [words[index + 1]]
            index += 2
        elif word == "__props__" and listed:
            index += 1
        elif not flag and props is None and re.fullmatch(r"[A-Za-z]+", word):
            props = [word]
            index += 1
        else:
            raise _Refuse("select")
    if "first" in found and "last" in found or props and expand:
        raise _Refuse("select")
    ops: list[tuple] = []
    if "skip" in found:
        ops.append(("skip", found["skip"]))
    for name in ("first", "last"):
        if name in found:
            ops.append((name, found[name]))
    for name in ([expand] if expand else props or []):
        if name.lower() not in _PROPS:
            raise _Refuse("property " + name)
    if expand:
        ops.append(("expand", _PROPS[expand.lower()]))
    elif props:
        ops.append(("props", [_PROPS[name.lower()] for name in props]))
    return ops


def _get_content(words: list[str], cwd: Path, select: list[tuple] | None) -> str:
    paths: list[tuple[str, bool]] = []
    head = tail = None
    raw = False
    index = 1
    while index < len(words):
        word = words[index]
        flag = _flag(word)
        value = words[index + 1] if index + 1 < len(words) else None
        if flag in {"-literalpath", "-pspath", "-lp"} and value is not None:
            paths.append((value, False))
            index += 2
        elif flag == "-path" and value is not None:
            paths.append((value, True))
            index += 2
        elif flag in {"-totalcount", "-head", "-first"} and _int(value) is not None:
            head = _int(value)
            index += 2
        elif flag in {"-tail", "-last"} and _int(value) is not None:
            tail = _int(value)
            index += 2
        elif flag == "-raw":
            raw = True
            index += 1
        elif flag in {"-encoding", "-readcount"} and value is not None:
            index += 2
        elif flag == "-force":
            index += 1
        elif flag:
            raise _Refuse("flag " + flag)
        else:
            paths.append((word, True))
            index += 1
    if not paths:
        raise _Refuse("no path")
    out = []
    for text, wildcard in paths:
        for path in _resolve(text, cwd, wildcard=wildcard):
            out.append(_read_lines(path, head=head, tail=tail, raw=raw))
    return _apply_select("".join(out), select)


def _unix_head_tail(words: list[str], cwd: Path, which: str) -> str:
    count = 10
    paths: list[str] = []
    index = 1
    while index < len(words):
        word = words[index]
        if which == "tail" and word in {"-n", "--lines"} and index + 1 < len(words) and words[index + 1].startswith(("+", "-")):
            raise _Refuse("tail from a line")  # +N counts from the start of the file
        if word in {"-n", "--lines"} and _int(words[index + 1].lstrip("+") if index + 1 < len(words) else None) is not None:
            count = int(words[index + 1].lstrip("+"))
            index += 2
        elif re.fullmatch(r"-n\d+|-\d+", word):
            count = int(word.lstrip("-n"))
            index += 1
        elif word.startswith("-"):
            raise _Refuse("flag " + word)
        else:
            paths.append(word)
            index += 1
    if not paths:
        raise _Refuse("stdin")
    out = []
    for position, text in enumerate(paths):
        path = _resolve(text, cwd, wildcard=False)[0]
        if len(paths) > 1:
            out.append(("\n" if position else "") + f"==> {text} <==\n")
        lines = _unix_lines(path)
        out.append("".join(lines[:count] if which == "head" else (lines[-count:] if count > 0 else [])))
    return "".join(out)


def _sed_range(words: list[str], cwd: Path) -> str:
    if len(words) != 4 or words[1] != "-n":
        raise _Refuse("sed")
    match = re.fullmatch(r"(\d+)(?:,(\d+))?p", words[2])
    if not match:
        raise _Refuse("sed")
    first = int(match.group(1))
    last = int(match.group(2) or first)
    path = _resolve(words[3], cwd, wildcard=False)[0]
    return "".join(_unix_lines(path)[first - 1:last])


def _mode(path: Path, stat: os.stat_result) -> str:
    """The Mode column of the PowerShell terminal.exec would start (native_commands picks pwsh when it is on PATH):
    PowerShell 7 prints link-or-folder, archive, read-only, hidden, system (d----); Windows PowerShell 5.1 prints
    folder, archive, read-only, hidden, system, link (d-----)."""
    attributes = getattr(stat, "st_file_attributes", 0)
    if not attributes:  # no Windows attributes: the old guess (files archived, folders not)
        attributes = 0 if path.is_dir() else 0x20
    middle = ("a" if attributes & 0x20 else "-") + ("r" if attributes & 1 else "-") + \
             ("h" if attributes & 2 else "-") + ("s" if attributes & 4 else "-")
    if shutil.which("pwsh"):
        return ("l" if attributes & 0x400 else "d" if path.is_dir() else "-") + middle
    return ("d" if path.is_dir() else "-") + middle + ("l" if attributes & 0x400 else "-")


RECURSE_LIMIT = 20_000


def _walk(directory: Path, *, force: bool, depth: int | None) -> list[tuple[Path, os.stat_result, bool]]:
    """Get-ChildItem -Recurse order: a folder's own items (folders first), then each subfolder in turn. Hidden items
    are skipped (and not entered) without -Force; links are not followed, as in PowerShell 7. Too many items: refuse."""
    rows: list[tuple[Path, os.stat_result, bool]] = []

    def visit(folder: Path, level: int) -> None:
        try:
            entries = sorted(folder.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))
        except OSError:
            return
        here = []
        for entry in entries:
            try:
                stat = entry.lstat()
            except OSError:
                continue
            attributes = getattr(stat, "st_file_attributes", 0)
            if attributes & 2 and not force:
                continue
            is_dir = entry.is_dir()
            here.append((entry, stat, is_dir, bool(attributes & 0x400)))
        for entry, stat, is_dir, _ in here:
            rows.append((entry, stat, is_dir))
            if len(rows) > RECURSE_LIMIT:
                raise _Refuse("too many items")
        if depth is None or level < depth:
            for entry, _, is_dir, link in here:
                if is_dir and not link:
                    visit(entry, level + 1)

    visit(directory, 0)
    return rows


def _prop(entry: Path, stat: os.stat_result, is_dir: bool, name: str) -> Any:
    full = os.path.normpath(str(entry))
    leaf = entry.name
    dot = leaf.rfind(".")
    if name == "Name":
        return leaf
    if name == "FullName":
        return full
    if name == "Length":
        return None if is_dir else stat.st_size
    if name == "Mode":
        return _mode(entry, stat)
    if name == "LastWriteTime":
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime))
    if name == "Extension":
        return leaf[dot:] if dot >= 0 else ""
    if name == "BaseName":
        return leaf if is_dir or dot <= 0 else leaf[:dot]
    if name == "DirectoryName":
        return None if is_dir else os.path.dirname(full)
    raise _Refuse("property " + name)


def _property_view(rows: list[tuple[Path, os.stat_result, bool]], props: list[str]) -> str:
    """Select-Object A,B output: a table for up to four properties, a list for more (as PowerShell chooses)."""
    if not rows:
        return ""
    values = [[_prop(entry, stat, is_dir, name) for name in props] for entry, stat, is_dir in rows]
    if len(props) > 4:
        width = max(len(name) for name in props)
        blocks = ["\n".join(f"{name:<{width}} : {'' if value is None else value}" for name, value in zip(props, row))
                  for row in values]
        return "\n" + "\n\n".join(blocks) + "\n\n"
    widths = [max([len(name)] + [len("" if row[i] is None else str(row[i])) for row in values]) for i, name in enumerate(props)]

    def line(cells: list[str]) -> str:  # pwsh left-aligns every column of a Select-Object table, numbers too
        return " ".join(cell.ljust(widths[i]) for i, cell in enumerate(cells)).rstrip()

    out = ["", line(props), line(["-" * len(name) for name in props])]
    out += [line(["" if value is None else str(value) for value in row]) for row in values]
    return "\n".join(out) + "\n\n"


def _listing(words: list[str], cwd: Path, name: str, select: list[tuple] | None = None) -> str:
    force = names_only = recurse = False
    only = ""
    target = ""
    pattern = ""
    depth: int | None = None
    index = 1
    while index < len(words):
        word = words[index]
        flag = _flag(word)
        value = words[index + 1] if index + 1 < len(words) else None
        if flag in {"-path", "-literalpath"} and value is not None:
            target = value
            index += 2
        elif flag in {"-force", "-hidden"}:
            force = True
            index += 1
        elif flag == "-recurse":
            recurse = True
            index += 1
        elif flag == "-depth" and _int(value) is not None and _int(value) >= 0:
            recurse, depth = True, _int(value)
            index += 2
        elif flag == "-filter" and value is not None and not pattern and not re.search(r"[\[\]]", value):
            pattern = value
            index += 2
        elif flag == "-name":
            names_only = True
            index += 1
        elif flag == "-file":
            only = "file"
            index += 1
        elif flag == "-directory":
            only = "dir"
            index += 1
        elif flag == "-erroraction" and value is not None:
            index += 2
        elif re.fullmatch(r"-[la1hAF]+", word) and name in {"ls", "dir"}:  # -r is -Recurse here, and -t another order
            force = force or "a" in word or "A" in word
            index += 1
        elif flag:
            raise _Refuse("flag " + flag)
        elif target:
            raise _Refuse("two targets")
        else:
            target = word
            index += 1
    if any(ch in target for ch in "*?["):
        raise _Refuse("wildcard")
    directory = _resolve(target or ".", cwd, wildcard=False)[0]
    if not directory.exists():
        raise _Failed(f"Cannot find path '{directory}' because it does not exist.")
    shape = [op for op in select or [] if op[0] in {"props", "expand"}]
    if recurse and not (shape or names_only):
        raise _Refuse("recursive table")  # PowerShell groups it by folder; the shell prints that
    if recurse and directory.is_dir():
        found = _walk(directory, force=force, depth=depth)
    else:
        try:
            entries = [directory] if directory.is_file() else list(directory.iterdir())
        except OSError as error:
            raise _Failed(str(error)) from error
        found = []
        for entry in sorted(entries, key=lambda item: (not item.is_dir(), item.name.lower())):  # PowerShell 7 lists folders first
            try:
                stat = entry.lstat()
            except OSError:
                continue
            if bool(getattr(stat, "st_file_attributes", 0) & 2) and not force:
                continue
            found.append((entry, stat, entry.is_dir()))
    import fnmatch
    rows = [(entry, stat, is_dir) for entry, stat, is_dir in found
            if not (only == "file" and is_dir or only == "dir" and not is_dir)
            and (not pattern or fnmatch.fnmatchcase(entry.name.lower(), pattern.lower()))]
    for op in select or []:  # Select-Object -Skip/-First/-Last count items, not printed lines
        if op[0] == "skip":
            rows = rows[op[1]:]
        elif op[0] == "first":
            rows = rows[:op[1]]
        elif op[0] == "last":
            rows = rows[-op[1]:] if op[1] > 0 else []
    if shape and shape[-1][0] == "expand":
        values = [_prop(entry, stat, is_dir, shape[-1][1]) for entry, stat, is_dir in rows]
        if any(value is None for value in values):
            raise _Refuse("missing property")  # PowerShell reports an error for each folder; the shell does that
        return "".join(f"{value}\n" for value in values)
    if shape:
        return _property_view(rows, shape[-1][1])
    if names_only:
        base = directory if directory.is_dir() else directory.parent
        return "".join((os.path.relpath(entry, base) if recurse else entry.name) + "\n" for entry, _, _ in rows)
    if not rows:
        return ""
    lines = ["", f"    Directory: {directory if directory.is_dir() else directory.parent}", "",
             "Mode          LastWriteTime            Length Name", "----          -------------            ------ ----"]
    for entry, stat, is_dir in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(stat.st_mtime))
        lines.append(f"{_mode(entry, stat):<6}   {when}   {'' if is_dir else stat.st_size:>12} {entry.name}")
    return "\n".join(lines) + "\n\n"


def _test_path(words: list[str], cwd: Path) -> str:
    target = ""
    kind = ""
    index = 1
    while index < len(words):
        word = words[index]
        flag = _flag(word)
        value = words[index + 1] if index + 1 < len(words) else None
        if flag in {"-path", "-literalpath"} and value is not None:
            target = value
            index += 2
        elif flag == "-pathtype" and value is not None:
            kind = value.lower()
            index += 2
        elif flag:
            raise _Refuse("flag " + flag)
        else:
            target = word
            index += 1
    if not target or any(ch in target for ch in "*?["):
        raise _Refuse("path")
    path = _resolve(target, cwd, wildcard=False)[0]
    ok = path.exists() and (kind != "leaf" or path.is_file()) and (kind != "container" or path.is_dir())
    return "True\n" if ok else "False\n"


def _merged_select(filters: list[str]) -> list[tuple] | None:
    ops: list[tuple] = []
    for stage in filters:
        ops += _select_stage(stage)
    return ops or None


_QUOTED = re.compile(r"'(?:[^']|'')*'|" + '"(?:[^"`$]|`.|"")*"')


def _in_process(first: str, filters: list[str], cwd: Path) -> str:
    words = tokenize(first, escapes=True)
    if not words:
        raise _Refuse("syntax")
    if _QUOTED.fullmatch(first.strip()) and len(words) == 1 and not filters:
        return words[0] + chr(10)  # a bare string is printed, as Codex does for '--- section ---' separators
    name = words[0].lower()
    select = _merged_select(filters)
    silent = False
    for position, word in enumerate(words):
        if _flag(word) == "-erroraction" and position + 1 < len(words):
            silent = words[position + 1].lower() in {"silentlycontinue", "ignore"}
            words = words[:position] + words[position + 2:]
            break
    try:
        return _dispatch(words, name, cwd, select)
    except _Failed as failure:
        raise _Failed("" if silent else failure.text, silent) from None


_DATE_PARTS = (("yyyy", "%Y"), ("MM", "%m"), ("dd", "%d"), ("HH", "%H"), ("mm", "%M"), ("ss", "%S"))


def _get_date(words: list[str]) -> str:
    """Get-Date -Format <pattern>. Agents use it to stamp a log line; only patterns made of the usual parts are served
    (a bare Get-Date prints in the PC's language, so that one is left to the shell)."""
    import datetime
    if len(words) != 3 or _flag(words[1]) != "-format":
        raise _Refuse("get-date form")
    now = datetime.datetime.now().astimezone()
    pattern = words[2]
    if pattern in {"o", "O"}:
        offset = now.isoformat()[-6:]
        return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond:06d}0" + offset + chr(10)
    runs = re.findall(r"[A-Za-z]+", pattern)
    if any(not re.fullmatch(r"(yyyy|MM|dd|HH|mm|ss|T)+", run) or re.search(r"yyyyy|MMM|ddd|HHH|mmm|sss", run) for run in runs) \
            or re.search(r"[^A-Za-z\-:/ _.]", pattern):
        raise _Refuse("date pattern")
    out = pattern
    for token, code in _DATE_PARTS:
        out = out.replace(token, now.strftime(code))
    return out + chr(10)


def _write_output(words: list[str]) -> str:
    rest = words[1:]
    if not rest or any(re.match(r"-[^-]", word) or "$" in word or "`" in word for word in rest):
        raise _Refuse("write-output form")
    return "".join(word + "\n" for word in rest)


def _dispatch(words: list[str], name: str, cwd: Path, select: list[tuple] | None) -> str:
    if name in {"get-content", "gc", "cat", "type"}:
        return _get_content(words, cwd, select)
    if name in {"head", "tail"}:
        return _apply_select(_unix_head_tail(words, cwd, name), select)
    if name == "sed":
        return _apply_select(_sed_range(words, cwd), select)
    if name in {"ls", "dir", "gci", "get-childitem"}:
        return _listing(words, cwd, name, select)
    if name == "test-path" and not select:
        return _test_path(words, cwd)
    if name == "get-date" and not select:
        return _get_date(words)
    if name in {"write-output", "echo"} and not select:
        return _write_output(words)
    if name in {"pwd", "get-location"} and len(words) == 1 and not select:
        return f"\nPath\n----\n{cwd}\n\n"
    raise _Refuse("unknown command")


def direct_executable(name: str) -> str | None:
    """A real program (not a script or Store stub) a plain call can start without a shell."""
    base = name.lower()
    base = base[:-4] if base.endswith(".exe") else base
    if base not in DIRECT_PROGRAMS:
        return None
    found = shutil.which(base)
    if not found or not found.lower().endswith((".exe", ".com")) or "windowsapps" in found.lower():
        return None
    return found


def _checked_limits(arguments: dict[str, Any]) -> tuple[int, int] | None:
    timeout = arguments.get("timeoutMs", DEFAULT_TIMEOUT_MS)
    limit = arguments.get("maxOutputChars", 12_000)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 120_000:
        return None
    if isinstance(limit, bool) or not isinstance(limit, int) or not 128 <= limit <= 50_000:
        return None
    return timeout, limit


def _envelope(command: str, cwd: Path, served_by: str, started: float, *, exit_code: int, stdout: str,
              stderr: str, limit: int) -> dict[str, Any]:
    truncated = False
    if len(stdout) + len(stderr) > limit:
        truncated = True
        keep = max(limit // 2, limit - len(stderr)) if len(stdout) > limit // 2 else len(stdout)
        stdout = stdout[:keep]
        stderr = stderr[:max(0, limit - len(stdout))]
    ok = exit_code == 0
    return {
        "ok": ok, "status": "completed" if ok else "failed",
        "error": "" if ok else f"Command exited with code {exit_code}.",
        "shell": "powershell", "command": command, "resolvedExecutable": "(in-process)", "cwd": str(cwd),
        "exitCode": exit_code, "stdout": stdout, "stderr": stderr,
        "durationMs": max(1, int((time.perf_counter() - started) * 1000)), "truncated": truncated,
        "stdoutTruncated": truncated, "stderrTruncated": False, "timedOut": False, "processTreeStopped": None,
        "captureIncomplete": False, "servedBy": served_by, "fastPath": True,
    }


def guess_cwd(command: str) -> str | None:
    """A folder to run a recorded command in: the first absolute path in it that exists (used by the replay)."""
    for match in re.finditer(r"[A-Za-z]:[\\/][^\s'\";|]+", command):
        path = Path(match.group(0))
        for candidate in (path, path.parent):
            if candidate.is_dir():
                return str(candidate)
    return None


def route(arguments: dict[str, Any], *, default_cwd: str | Path) -> dict[str, Any] | None:
    """Answer one plain read, listing or program call without a shell. Returns the terminal.exec result, or None
    when the command is anything else (it then runs in the shell exactly as before)."""
    if os.environ.get("NEYVIA_TOOL_FAST_PATH", "1") == "0":
        return None
    command = arguments.get("command")
    requested = arguments.get("shell", "auto")
    if not isinstance(command, str) or not command.strip() or requested not in {"auto", "powershell"}:
        return None
    limits = _checked_limits(arguments)
    if limits is None:
        return None
    _, limit = limits
    try:
        cwd = Path(str(arguments.get("cwd") or default_cwd)).expanduser()
        if not cwd.is_absolute():
            cwd = Path(default_cwd) / cwd
        cwd = cwd.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    if not cwd.is_dir():
        return None
    from .native_commands import _select_shell
    try:
        if _select_shell(requested) != "powershell":
            return None
    except RuntimeError:
        return None
    chains = _segments(command, pipes=False)
    if not chains or len(chains) > 12:
        return None
    if _segments(command, pipes=False, conditions=False) != chains:
        return None  # && and ||: whether a part runs depends on the one before it, and the shell decides that
    started = time.perf_counter()
    # Plan every part first; nothing runs unless the whole command can be served.
    from .tool_repair import _segment_kind
    plan: list[tuple[str, Any, Any, list[str]]] = []
    try:
        for chain in chains:
            stages = _segments(chain, chains=False)
            words = tokenize(stages[0], escapes=True)
            if not words:
                return None
            executable = direct_executable(words[0])
            if executable:
                # Several parts: only read-only programs are started directly (order cannot matter for them).
                # And only those can be asked again by the shell when their text turns out too long for a filter here.
                if len(chains) + len(stages) > 2 and _segment_kind(stages[0]) not in {"search", "git-read"}:
                    return None
                _merged_select(stages[1:])
                plan.append(("direct", [executable, *words[1:]], stages[0], stages[1:]))
            else:
                plan.append(("inproc", None, stages[0], stages[1:]))
    except _Refuse:
        return None
    if len(plan) == 1 and plan[0][0] == "direct" and not plan[0][3]:
        from .native_commands import execute_local_command
        result = execute_local_command({**arguments, "cwd": str(cwd), "shell": "powershell"},
                                       default_cwd=default_cwd, argv=plan[0][1])
        return {**result, "servedBy": "direct", "fastPath": True}
    out: list[str] = []
    errors = ""
    exit_code = 0
    kinds = set()
    try:
        for kind, argv, first, filters in plan:
            kinds.add(kind)
            if kind == "direct":
                from .native_commands import execute_local_command
                part = execute_local_command({**arguments, "command": first, "cwd": str(cwd), "shell": "powershell",
                                              "maxOutputChars": PART_LIMIT}, default_cwd=default_cwd, argv=argv)
                if part["status"] not in {"completed", "failed"}:  # refused, stalled, out of time or only partly read
                    return {**part, "command": command}
                if part["truncated"]:
                    return None  # the lines asked for may be in what was cut off
                out.append(_apply_select(part["stdout"], _merged_select(filters)) if filters else part["stdout"])
                errors += part["stderr"]
                exit_code = part["exitCode"]
                continue
            try:
                out.append(_in_process(first, filters, cwd))
                exit_code = 0
            except _Failed as failure:
                errors += (failure.text + chr(10)) if failure.text else ""
                exit_code = 1
    except (_Refuse, OSError):
        return None
    return _envelope(command, cwd, "mixed" if len(kinds) > 1 else ("direct" if "direct" in kinds else "in-process"),
                     started, exit_code=exit_code, stdout="".join(out), stderr=errors, limit=limit)
