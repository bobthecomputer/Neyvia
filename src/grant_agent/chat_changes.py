"""What a chat of Neyvia's own agent changed in files, with the text before and after.

Claude Code and Codex write every edit into their own transcript, and change_history lists and undoes it from there.
Neyvia's own agent has no such transcript, so its turns keep one here, beside the turn's stream: one line per changed
file, in the same shape as the other apps' ``diff`` items. change_history reads these lines as items of the chat, so
"Files changed today", undo and redo follow one set of rules for every app.

Where the lines come from:
- workspace.write, workspace.edit and workspace.patch: the file's bytes before and after the call (``watched``).
- A file change of the Codex runtime: Codex's own patch (``codex_change``).
- Everything else, a command or a Python cell for example: the files that changed while it ran, which the turn's
  completion gate sees anyway (``Watch``). No project is copied. What a file held before comes from the few files the
  call names, from the files that differ from Git (copied once, up to a limit), or from Git itself.

A file that was moved may keep all its dates, and Git forgets a file that ``git mv`` or ``git rm`` takes: ``_calls`` finds the
command by the file's old place, and ``_from_git`` asks the list of files that Git had before. What is no plain file of the
project (a link, a file with secrets, one that Git ignores) is not recorded, but a folder that went with one says so.

A line whose earlier text is not known for certain says so and is listed without an undo. A file that changed while a
command ran, but that nothing connects with the command, may be somebody else's work: undoing the last minutes leaves it.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import re
import stat
import sys
import tempfile
import threading
import time
import unicodedata
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ENV = "NEYVIA_CHANGE_RECORD"  # the running turn's file, set by the service for each turn
FOLDER = ".agent_control/chat_changes"
WRITES = frozenset({"workspace.write", "workspace.edit", "workspace.patch"})
RUNS_CODE = re.compile(r"(?:^|[._])(?:kernel|program[._]run|run|cl)$")  # may change any file, like a command
MAX_TEXT = 4 * 1024 * 1024  # as change_history: a larger file is not undone
MAX_CALL_FILES, MAX_CALL_BYTES = 200, 16 * 1024 * 1024  # with their text, for one call; the others are listed by name
MAX_CALL_ROWS = 2000
HELD_FILE, HELD_BYTES, HELD_FILES = 1024 * 1024, 32 * 1024 * 1024, 2000
QUICK_SCAN_S = 0.2
UNKNOWN = object()
_SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")

NOT_BEFORE = "What this file held before is not recorded, so it cannot be put back."
NOT_KEPT = "This file may hold passwords or keys, so what it held is not kept."
NOT_TEXT = "This is not a text file, so what it held is not recorded."
TOO_LARGE = "This file is too large to keep what it held before."
TOO_MANY = "Too many files changed at once to keep what each of them held."
NOT_EXACT = "This change cannot be put back exactly, for example because the line endings changed too."
MOVED = "This file may have been moved here, and its old place cannot be put back, so undo leaves it here."
REPLACED = "There is a link or a folder at this place now, so undo does not write there."
RESPELLED = "Only the spelling of this name changed, from {old}. Undo leaves the name as it is now."
WRITTEN_SINCE = "This file was written after the command had ended, so undo leaves it here."
UNCLEAR = "This file came here while more than one tool ran, and which one brought it is not known, so undo leaves it here."
UNCLEAR_GONE = "This file went away while more than one tool ran, and which one took it is not known, so undo does not bring it back."
ELSEWHERE = "This file may have been moved here from a place that is not listed for this chat, so undo leaves it here."
EARLIER = "This file had also changed before that, and what it held then is not recorded, so undo does not go back further."
LINK_MADE = "A link was made here. Undo leaves links as they are."
LINK_GONE = "A link was taken away here. Undo does not make it again."
HELD_TOO = "The folder {folder} also held links or files that Neyvia does not record: {names}. {where}"
HOLDS_TOO = "The folder {folder} also holds files that Neyvia does not record: {names}. Undo leaves them there."
MADE_AGAIN = frozenset({"__pycache__", ".DS_Store", "Thumbs.db"})  # nobody misses these


# --------------------------------------------------------------------------- the file


def record_path(root: Any, conversation: Any, turn: Any) -> Path | None:
    names = [str(conversation or ""), str(turn or "")]
    return Path(root) / FOLDER / ("~".join(names) + ".jsonl") if all(_SAFE.fullmatch(name) for name in names) else None


def current() -> Path | None:
    """The file of the turn this process works for; None outside a chat of Neyvia's own agent."""
    value = os.environ.get(ENV, "")
    return Path(value) if value and os.path.isabs(value) else None


def _append(path: Path, rows: list[dict[str, Any]]) -> None:
    from .harness_jobs import _exclusive_job_lock
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=True, separators=(",", ":")) + "\n" for row in rows)
    with _exclusive_job_lock(path, timeout_seconds=30), open(
            path, "a", encoding="utf-8", newline="\n", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
        stream.write(text)


def _files(root: Any, conversation: Any) -> list[tuple[float, int, Path]]:
    if not _SAFE.fullmatch(str(conversation or "")):
        return []
    found = []
    try:
        with os.scandir(Path(root) / FOLDER) as entries:
            for entry in entries:
                if entry.name.startswith(f"{conversation}~") and entry.name.endswith(".jsonl"):
                    info = entry.stat()
                    found.append((info.st_mtime, info.st_size, Path(entry.path)))
    except OSError:
        return []
    return sorted(found)


def stamp(root: Any, conversation: Any) -> list[tuple[float, int]]:
    """Changes whenever a line is added for this chat."""
    return [(at, size) for at, size, _ in _files(root, conversation)]


def items(root: Any, conversation: Any, since: float | None = None) -> list[dict[str, Any]]:
    """This chat's recorded changes as ``diff`` items, oldest first; ``since``: turns that changed nothing after it are left out."""
    out: list[dict[str, Any]] = []
    for at, _, path in _files(root, conversation):
        if since is not None and at < since:
            continue
        turn = path.stem.partition("~")[2]
        try:
            with path.open("rb") as stream:
                for number, raw in enumerate(stream):
                    try:
                        row = json.loads(raw)
                        out.append({"id": f"{turn}#change-{number:06d}", "kind": "diff", "at": row["at"], "data": row["data"]})
                    except (ValueError, KeyError, TypeError):
                        continue  # a line cut off by a crash
        except OSError:
            continue
    out.sort(key=lambda item: (str(item["at"]), item["id"]))
    for number, item in enumerate(out, 1):
        item["seq"] = number
    return out


# --------------------------------------------------------------------------- one change


def _lines(text: str) -> list[str]:
    parts = text.split("\n")
    last = parts.pop()
    return [part + "\n" for part in parts] + ([last] if last else [])


def _patch(path: str, before: str | None, after: str | None) -> tuple[str, int, int]:
    """(unified diff, lines added, lines removed). Only "\\n" ends a line here, so every other byte stays in its line."""
    a, b = _lines(before or ""), _lines(after or "")
    top = 0
    while top < min(len(a), len(b)) and a[top] == b[top]:
        top += 1
    end = 0
    while end < min(len(a), len(b)) - top and a[-1 - end] == b[-1 - end]:
        end += 1
    a_mid, b_mid = a[top:len(a) - end], b[top:len(b) - end]
    if len(a_mid) * len(b_mid) <= 4_000_000:
        middle = difflib.SequenceMatcher(None, a_mid, b_mid).get_opcodes()
    else:  # two large and different texts: comparing them line by line could take minutes
        middle = [("replace", 0, len(a_mid), 0, len(b_mid))]
    matcher = difflib.SequenceMatcher()
    matcher.opcodes = ([("equal", 0, top, 0, top)] if top else []) + [
        (tag, i1 + top, i2 + top, j1 + top, j2 + top) for tag, i1, i2, j1, j2 in middle] + (
        [("equal", len(a) - end, len(a), len(b) - end, len(b))] if end else [])
    out = [f"diff --git a/{path} b/{path}\n", "--- /dev/null\n" if before is None else f"--- a/{path}\n",
           "+++ /dev/null\n" if after is None else f"+++ b/{path}\n"]
    added = removed = 0

    def put(tag: str, rows: list[str]) -> None:
        for row in rows:
            out.append(tag + row if row.endswith("\n") else tag + row + "\n\\ No newline at end of file\n")

    for group in matcher.get_grouped_opcodes(3):
        i1, i2, j1, j2 = group[0][1], group[-1][2], group[0][3], group[-1][4]
        out.append(f"@@ -{i1 + (i2 > i1)},{i2 - i1} +{j1 + (j2 > j1)},{j2 - j1} @@\n")
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                put(" ", a[i1:i2])
                continue
            put("-", a[i1:i2])
            put("+", b[j1:j2])
            removed, added = removed + i2 - i1, added + j2 - j1
    return "".join(out), added, removed


def may_hold_secrets(path: str) -> bool:
    from .opencode_coach import CODE_SUFFIX
    from .task_memory import _private_path
    from .turn_completion import SECRET_NAME
    *folders, name = path.split("/")
    return bool(_private_path(name) or {".ssh", ".aws", "credentials"} & {folder.casefold() for folder in folders}
                or SECRET_NAME.search(path) and not CODE_SUFFIX.search(name))


def change_data(path: str, before: Any, after: bytes | None, tool: str, *, sure: bool = True, reason: str = "") -> dict[str, Any] | None:
    """The data of one ``diff`` item, or None when nothing changed. ``before``: bytes, None (there was no file), or UNKNOWN.
    A change that could not be put back byte for byte is found here, by trying it, and is listed without an undo."""
    from . import change_history as history
    from .connected_sessions.transparency import PAYLOAD_LIMIT, whole_file_mark
    if before is not UNKNOWN and before == after:
        return None
    kind = "delete" if after is None else "create" if before is None else "update"
    entry: dict[str, Any] = {"path": path, "kind": kind, "additions": 0, "deletions": 0}
    data: dict[str, Any] = {"provider": "neyvia", "tool": tool, "files": [entry], "patch": None, "truncated": False}
    if not sure:
        data["sure"] = False
    if not reason and before is UNKNOWN:
        reason = NOT_BEFORE
    if reason:
        return {**data, "reason": reason}
    texts: list[str | None] = []
    for raw in (before, after):
        if raw is None:
            texts.append(None)
            continue
        if len(raw) > MAX_TEXT:
            return {**data, "reason": TOO_LARGE}
        try:
            text, newline, stored = history._open(raw)
            if "\0" in text:
                raise ValueError
        except ValueError:
            return {**data, "reason": NOT_TEXT}
        texts.append(text.replace("\n", "\r\n") if newline == "\r\n" else text)
        data["stored"] = stored
    patch, entry["additions"], entry["deletions"] = _patch(path, *texts)
    if len(patch) > PAYLOAD_LIMIT:
        return {**data, "reason": TOO_LARGE}
    data["patch"] = patch
    if kind != "update":
        data["wholeFiles"] = {path: whole_file_mark(texts[0] if after is None else texts[1])}
    change = history.changes_from_items("", [{"id": "x", "kind": "diff", "data": data}])[0]
    if history.rehearse(change, after, reverse=True) != (before,):
        return {**data, "reason": NOT_EXACT}
    if history.rehearse(change, before, reverse=False) != (after,):
        data["redo"] = "saved"  # Redo takes the bytes that the undo saved
    return data


def _row(path: str, before: Any, after: bytes | None, tool: str, **more: Any) -> dict[str, Any] | None:
    if not more.get("reason") and may_hold_secrets(path):
        more["reason"] = NOT_KEPT
    data = change_data(path, before, after, tool, **more)
    return data and {"at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "path": path,
                     "after": None if after is None else hashlib.sha256(after).hexdigest(), "data": data}


def _keep(path: Path, rows: list[dict[str, Any] | None]) -> None:
    rows = [row for row in rows if row]
    if rows:
        try:
            _append(path, rows)
        except (OSError, TimeoutError):  # the change itself is done; it must not look failed because it could not be listed
            log.warning("A change could not be added to the chat's list of changes", exc_info=True)


def _bytes(path: Path) -> Any:
    try:
        if not path.exists():
            return None
        return path.read_bytes() if path.is_file() and path.stat().st_size <= MAX_TEXT + 1 else UNKNOWN
    except OSError:
        return UNKNOWN


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def watched(root: Any, tool: str, arguments: Any, run: Any) -> Any:
    """``run()``, one of the file tools, with what it changed added to the chat's record. A call that failed or was refused
    changed nothing: what differs then is somebody else's work."""
    record = current() if tool in WRITES else None
    name = str((arguments or {}).get("path") or "").strip() if isinstance(arguments, dict) else ""
    if record is None or not name:
        return run()
    from .file_links import own_spelling
    file = Path(str(own_spelling(Path(root), name))).expanduser()
    file = file if file.is_absolute() else Path(root) / file
    if not any(file.is_relative_to(place) for place in (Path(root), Path(root).resolve())):
        return run()  # these tools refuse it, and only looking at a path on another computer would already sign in there
    before = _bytes(file)
    answer = run()
    after = _bytes(file) if not isinstance(answer, dict) or answer.get("ok") is not False else before
    if after is not UNKNOWN and before is not UNKNOWN and before != after:
        try:
            expected = str(arguments.get("expectedSha256") or "").strip().lower()
            if expected and isinstance(before, bytes) and _sha(before) != expected:
                before = UNKNOWN  # somebody saved it between the look above and the write
            _keep(record, [_row(file.resolve().as_posix(), before, after, tool)])
        except Exception:  # noqa: BLE001 - the write happened; its record never breaks it
            log.warning("A change could not be recorded", exc_info=True)
    return answer


def codex_change(item: Any) -> None:
    """A finished file change of the Codex runtime, as Codex reports it: the same patch its own chats are undone from."""
    record = current()
    if record is None or not isinstance(item, dict) or item.get("type") != "fileChange" or item.get("error") \
            or str(item.get("status") or "completed").lower() != "completed" or not item.get("changes"):
        return
    try:
        from .connected_sessions.codex_items import diff_from_changes
        at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        rows = []
        for change in item["changes"]:
            data = diff_from_changes([change], None)
            if not data["files"]:
                continue
            path = Path(data["files"][0].get("movedTo") or data["files"][0]["path"]).resolve()
            after = _bytes(path)
            data = {**data, "provider": "codex", "tool": "fileChange"}
            if any(may_hold_secrets(Path(str(row[side])).as_posix()) for row in data["files"] for side in ("path", "movedTo") if row.get(side)):
                data = {**{key: value for key, value in data.items() if key != "wholeFiles"}, "patch": None, "reason": NOT_KEPT}
            rows.append({"at": at, "path": path.as_posix(), "after": _sha(after) if isinstance(after, bytes) else None, "data": data})
        _keep(record, rows)
    except Exception:  # noqa: BLE001 - as above
        log.warning("A change could not be recorded", exc_info=True)


# --------------------------------------------------------------------------- what a command changed


_NAMES = re.compile(r"\"([^\"\n]{1,300})\"|'([^'\n]{1,300})'|([^\s\"'`;|&()<>=,:{}\[\]]{1,300})")
_PARTS = re.compile(r"&&|\|\||[;|\n]")
_CD = re.compile(r"(?:^|[;&|\n])\s*(?:cd|Set-Location)\s+(?:\"([^\"\n]+)\"|'([^'\n]+)'|(\S+))", re.I)
# A program that is started does not change its own file: `python tool.py out.txt` says something about out.txt only.
_STARTED = re.compile(r"((?:^|[\s/\\])(?:python[\d.]*|py|node|bun|deno\s+run|bash|sh|zsh|pwsh|powershell|ruby|perl|php)(?:\.exe)?\s+(?:-\S+\s+)*)"
                      r"(\"[^\"]*\"|'[^']*'|[^\s;|&]+)", re.I)


_INDEXED = re.compile(rb"(\d{6}) ([0-9a-f]{40,64}) 0\t([^\0]+)\0\s*ctime: \d+:\d+\s+mtime: (\d+):(\d+)\s[^\0]*?size: (\d+)\s")
_MOVES = re.compile(r"\b(?:mv|ren|mi|robocopy|rsync)\b|(?<!re)move|rename|replace\(", re.I)
# Commands that work on every file of a folder they name.
_FOLDER_WORK = re.compile(r"^\s*(?:sudo\s+)?(?:rm|mv|cp|rsync|ditto|unzip|tar|git\s+(?:rm|mv)|Remove-Item|Move-Item|Copy-Item|Expand-Archive|del|rd|rmdir|move|xcopy|robocopy)\b", re.I)


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for key, row in value.items() for text in [str(key), *_texts(row)]]
    return [text for row in value for text in _texts(row)] if isinstance(value, (list, tuple)) else []


def _words(text: str, depth: int = 0) -> Any:
    """What a command or a piece of code may name as a file: its quoted texts, what they quote, and its words."""
    for match in _NAMES.finditer(text):
        word = next(part for part in match.groups() if part)
        yield word
        if depth < 2 and match[3] is None and re.search(r"[\s\"'=]", word):
            yield from _words(word, depth + 1)


def _key(path: str) -> str:
    """One key for one file: these disks take capitals and both forms of an accent for one name."""
    return unicodedata.normalize("NFC", path).casefold() if sys.platform in ("darwin", "win32") else path


def _last(name: str) -> str:
    return name.rpartition("/")[2]


def _stamps(info: os.stat_result) -> tuple[int, ...]:
    # The second one also tells a file that was moved or unpacked here with its old date. On Windows it is the creation time.
    return (info.st_mtime_ns, info.st_ctime_ns)


class Watch:
    """The files that the calls of one turn changed, from what the turn's completion gate sees of the project."""

    def __init__(self, gate: Any, record: Path):
        self.gate, self.record, self.root = gate, record, gate.root
        self.lock = threading.RLock()
        self.open: dict[str, dict[str, Any]] = {}
        self.closed: deque[dict[str, Any]] = deque(maxlen=500)
        self.saw: dict[str, dict[str, Any]] = {}
        # Links, files that Git ignores or that may hold secrets, folders nobody looks into -> whether it is a link
        self.unlisted: dict[str, bool] = gate._besides
        self.hidden: dict[str, bool] | None = None  # the same before the last looks; None: no look since
        self.unlisted_was, self.hidden_was = gate._besides_was, {}  # the date and size of the files among them, now and before
        self.hidden_looked = 0
        self.told: set[tuple[str, str]] = set()  # (what was said, about which file)
        self.spelled: dict[str, str] = {}
        self.index_file: Path | None = None
        self.indexes: list[tuple[bytes, int]] = []
        self.held: dict[str, tuple[tuple[int, int], bytes]] = {}
        self.held_bytes = 0
        self.modes: dict[str, int] = {}  # who may read, write and run these files, for one that is put back
        self.busy = (0, 0)
        self.copying: threading.Thread | None = None
        self._read, self._done = 0, {}

    # -- what files hold now, for when one of them changes ---------------------------------------------------------

    def start(self) -> None:
        """Copy the files that Git does not have as they are, beside the turn. In a small folder without Git: every file."""
        self.copying = threading.Thread(target=self._hold_start, name="chat-changes-copy", daemon=True)
        self.copying.start()

    def _hold_start(self) -> None:
        try:
            if self.gate.use_git:
                from . import git_look
                index = git_look.run(self.root, "rev-parse", "--git-path", "index", capture_output=True, timeout=10)
                self.index_file = self.root / os.fsdecode(index.stdout).strip() if index.returncode == 0 else None
                self._keep_index()
                found = git_look.run(self.root, "ls-files", "--modified", "--others", "--exclude-standard", "--exclude=.agent_control/",
                                     "--exclude=.neyvia/", "-z", capture_output=True, timeout=30)
                names = [os.fsdecode(name) for name in found.stdout.split(b"\0") if name] if found.returncode == 0 else []
            else:
                names = list(self.gate.metadata) if len(self.gate.metadata) <= HELD_FILES else []
            for name in names[:HELD_FILES]:
                if self.gate._named_safe(name) and self.gate._safe(name) and not self._hold(name):
                    break
        except Exception:  # noqa: BLE001 - without the copies a change is listed, and says that it cannot be put back
            log.info("The changed files of the project could not be copied", exc_info=True)

    def _keep_index(self) -> None:
        """Git's list of the project's files as it is now. ``git mv`` and ``git rm`` take a file out of it, and then only
        the list from before the command says what the file held."""
        try:
            if self.index_file is None:
                return
            info = self.index_file.stat()
            with self.lock:
                if info.st_size > HELD_BYTES or self.indexes and (self.indexes[-1][1], len(self.indexes[-1][0])) == (info.st_mtime_ns, info.st_size):
                    return
                raw, after = self.index_file.read_bytes(), self.index_file.stat()
                if (after.st_mtime_ns, len(raw)) == (info.st_mtime_ns, info.st_size):  # else Git is writing a new one
                    self.indexes = [*self.indexes[-2:], (raw, info.st_mtime_ns)]
        except OSError:
            return

    def _hold(self, name: str, info: os.stat_result | None = None, raw: bytes | None = None) -> bool:
        """Keep what this file holds now; False when there is no room for more."""
        try:
            info = info or (self.root / name).stat()
            self.modes[name] = info.st_mode & 0o777
            if info.st_size > HELD_FILE:
                return True
            raw = (self.root / name).read_bytes() if raw is None else raw
            after = (self.root / name).stat()
        except OSError:
            return True
        if (after.st_mtime_ns, after.st_size) != (info.st_mtime_ns, info.st_size) or len(raw) != info.st_size:
            return True  # written meanwhile
        with self.lock:
            old = self.held.pop(name, None)
            self.held_bytes += len(raw) - (len(old[1]) if old else 0)
            if self.held_bytes > HELD_BYTES or len(self.held) >= HELD_FILES:
                self.held_bytes -= len(raw)
                return False
            self.held[name] = ((info.st_mtime_ns, info.st_size), raw)
        return True

    def _named(self, texts: list[str], folders: list[Path]) -> dict[str, tuple[os.stat_result | None, bytes | None]]:
        """The files a call names, as they are now; a name of no file is kept too, for one that the call creates."""
        from .caller_paths import on_other_server
        found: dict[str, tuple[os.stat_result | None, bytes | None]] = {}
        size, own = 0, _key(self.root.name)
        for piece in list(dict.fromkeys(word for text in texts for word in _words(text[:40_000])))[:200]:
            for folder in folders:
                try:
                    # By its text alone first: an address in a page or a folder on a network drive is not looked at.
                    whole = os.path.normpath(os.path.join(folder, piece))
                    if own and own not in _key(whole).replace("\\", "/").split("/") or on_other_server(whole, lambda: [self.root]):
                        continue
                    name = Path(whole).resolve().relative_to(self.root).as_posix()
                    if name == "." or name in found or len(found) >= 64 or not self.gate._named_safe(name):
                        continue
                    file = self.root / name
                    if not os.path.lexists(file):
                        if file.parent.is_dir():
                            found[name] = (None, None)
                    elif file.is_file() and file.stat().st_size <= HELD_FILE and size < HELD_BYTES // 2:
                        info = file.stat()
                        raw = file.read_bytes()
                        size += len(raw)
                        found[name] = (info, raw)
                except (OSError, ValueError, RuntimeError):
                    continue
        return found

    # -- calls -----------------------------------------------------------------------------------------------------

    def begin(self, identity: str, tool: str, arguments: dict[str, Any], command: Any, *, reported: bool) -> None:
        """``reported``: the call runs in another program that says when it starts, so it may already be running."""
        if self.copying is not None and not reported and not self.gate.only_looks(tool):
            self.copying.join(timeout=1.0)  # the first tool of a turn
        began = time.time_ns()
        if reported and began - self.busy[1] < 50_000_000:
            began = min(began, self.busy[0])  # the message may have waited while the gate looked at the project
        if not self.gate.only_looks(tool):
            self._keep_index()
        texts = _texts(arguments) + ([str(command)] if command else [])
        folders = [self.root]
        for text in [str(arguments.get("cwd") or "")] + [next(p for p in m.groups() if p) for t in texts for m in _CD.finditer(t[:40_000])]:
            if text and len(folders) < 6:
                folders.append(self.root / os.path.expanduser(text))
        call = {"tool": tool, "from": began, "looked": time.perf_counter_ns(), "to": None, "texts": texts, "exact": not reported,
                "ended": None, "runs": False, "writes": not self.gate.only_looks(tool) and tool not in WRITES,
                "named": self._named(texts, folders) if command or not self.gate.only_looks(tool) else {}}
        with self.lock:
            self.open[identity] = call

    def changed(self, name: str, was: tuple[int, int] | None, known: bool, looked: int) -> None:
        with self.lock:
            self.saw.setdefault(name, {"was": was, "known": known, "looked": looked})

    def respelled(self, old: str, new: str, looked: int) -> None:
        """The file ``old`` has other capitals (or another form of an accent) in its name now. For these disks that is one name."""
        with self.lock:
            self.saw.setdefault(new, {"was": None, "known": True, "looked": looked})["old"] = old
            self.spelled[old] = new
            self.spelled.pop(new, None)

    def besides(self, unlisted: dict[str, bool], was: dict[str, tuple[int, int]], looked: int) -> None:
        """What is in the project besides the files the gate looks at."""
        with self.lock:
            if self.hidden is None:
                self.hidden, self.hidden_was, self.hidden_looked = {}, {}, looked
            self.hidden, self.hidden_was = {**self.unlisted, **self.hidden}, {**self.unlisted_was, **self.hidden_was}
            self.unlisted, self.unlisted_was = unlisted, was

    def _was_hidden(self, name: str) -> bool:
        return any(place in (self.hidden or ()) for place in (name, *map(Path.as_posix, Path(name).parents[:-1])))

    def look_first(self, tool: str) -> bool:
        """Whether to look at the project before this tool runs: one that runs code, while a look costs next to nothing."""
        return bool(RUNS_CODE.search(tool)) and self.gate.last_scan < QUICK_SCAN_S

    def end(self, identity: str) -> None:
        with self.lock:
            if call := self.open.pop(identity, None):
                call["to"], call["ended"] = time.time_ns(), time.perf_counter_ns()
                self.closed.append(call)
                size = 0
                for earlier in reversed(self.closed):  # what the calls named is kept for the last ones only
                    size += sum(len(raw or b"") for _, raw in earlier["named"].values())
                    if size > HELD_BYTES:
                        earlier["named"] = {}

    def settle(self, *, last: bool = False) -> None:
        """Give each changed file to the call that ran when it was written. One that was written at another time is not this
        chat's: the person's, or another program's. ``last``: the turn is over, also for a call that never said it ended."""
        try:
            with self.lock:
                if last:
                    for identity in list(self.open):
                        self.end(identity)
                self._settle()
                for call in self.open.values():
                    call["runs"] = True  # the look before the call is over
        except Exception:  # noqa: BLE001 - a list that misses a change never breaks the turn that made it
            log.warning("A change could not be recorded", exc_info=True)

    def _settle(self) -> None:
        with self.lock:
            waiting, self.saw = self.saw, {}
            wait = self._not_recorded(waiting)
            if not waiting:
                self.hidden = self.hidden if wait else None
                return
            links: dict[str, bool] = {}
            now = {name: self._now(name, links) for name in waiting}
            for name, row in waiting.items():
                if row["was"] is None and row["known"] and self._was_hidden(name):
                    row["known"], row["hidden"] = False, True  # it was there: only the rules that hid it have changed
            self._same_stamp(waiting, now, links)
            calls = self._calls(waiting, now)
            mine: list[tuple[str, dict[str, Any], dict[str, Any], os.stat_result | None]] = []
            for name, row in waiting.items():
                info, _, replaced = now[name]
                if (new := self.spelled.get(name)) in waiting and "old" not in waiting[new]:
                    continue  # the same file, listed under the name it has now
                if replaced and row["was"] is None:
                    continue  # a new link, and a link is no file of the project
                if replaced:
                    row["reason"] = REPLACED
                call = calls.get(name)
                if call is not None and call["to"] is None:
                    self.saw[name] = row  # that call still runs
                elif call is not None:
                    mine.append((name, row, call, info))
                elif info is not None:
                    self._hold(name, info)
            if mine:
                self._write(mine)
            if not self.saw and not wait:
                self.hidden = None

    def _same_stamp(self, waiting: dict[str, dict[str, Any]], now: dict[str, Any], links: dict[str, bool]) -> None:
        """A file that was moved over another one with the same date and size, as unpacked files can have: the look at the
        project sees no change there. Added when what was held says that there is one."""
        went = {tuple(row["was"]): row["looked"] for name, row in waiting.items() if row["was"] and now[name][0] is None}
        for name, known in list(self.gate.metadata.items()) if went else ():
            if known in went and known[1] and name not in waiting and (held := self.held.get(name)) and held[0] == known:
                text = _bytes(self.root / name)
                if isinstance(text, bytes) and len(text) == known[1] and text != held[1]:
                    waiting[name] = {"was": known, "known": True, "looked": went[known]}
                    now[name] = self._now(name, links)

    def _not_recorded(self, waiting: dict[str, Any]) -> bool:
        """List what a call made or took away of the things that are not recorded: links, files that may hold secrets, and
        folders with nothing else in them. True: a call that did still runs, so they are looked at again."""
        hidden, rows, wait, told = self.hidden, [], False, set(self.told)
        if hidden is None:
            return False
        now, was = ({name for name, link in names.items() if link} for names in (self.unlisted, hidden))
        folders: dict[str, list[str]] = {}
        single = {name for name in now ^ was if name not in waiting and (name in was or not self._was_hidden(name))}
        for name in hidden:
            if name in self.unlisted or os.path.lexists(self.root / name):
                single.discard(name)
            elif not (self.root / name).parent.is_dir():
                single.discard(name)
                folder = next(one for one in reversed(Path(name).parents[:-1]) if not (self.root / one).is_dir()).as_posix()
                if _last(name) not in MADE_AGAIN and not os.path.lexists(self.root / folder):
                    folders.setdefault(folder, []).append(name[len(folder) + 1:])
            elif not self.gate._named_safe(name):
                single.add(name)
        ran = [call for call in self.closed if call["writes"] and call["ended"] >= self.hidden_looked]

        def by(name: str) -> dict[str, Any] | None:
            nonlocal wait
            try:
                times = _stamps(os.lstat(self.root / name)) if name in now else ((self.root / name).parent.stat().st_mtime_ns,)
            except OSError:
                return None
            wait = wait or self._call_at(times, self.open.values()) is not None
            old = name not in now or ran and max(times) < ran[0]["from"]  # a link that was moved keeps its date
            return self._call_at(times, ran) or (ran[0] if len(ran) == 1 and old else None)
        for name in sorted(single)[:MAX_CALL_FILES]:
            if call := by(name):
                rows.append(_row((self.root / name).as_posix(), UNKNOWN, None, call["tool"], sure=self._sure(name, call), reason=(
                    LINK_MADE if name in now else LINK_GONE if name in was else NOT_KEPT)))
                rows[-1]["data"]["files"][0]["kind"] = "create" if name in now else "delete"
        for folder, inside in sorted(folders.items())[:MAX_CALL_FILES]:
            if not any(name.startswith(folder + "/") for name in waiting) and (call := by(folder)):
                places = {name[:-len(inside[0]) - 1] for name in self.unlisted if name not in hidden and name.endswith("/" + inside[0])}
                rows.append(self._line(folder, inside, call, HELD_TOO, sorted(places)))
        for name, was in self.hidden_was.items():  # a file with secrets that a command names and wrote in
            if self.unlisted_was.get(name, was) != was and not self.gate._named_safe(name):
                try:
                    times = _stamps(os.lstat(self.root / name))
                except OSError:
                    continue
                if (call := self._call_at(times, self.open.values()) or self._call_at(times, ran)) and self._sure(name, call):
                    wait = wait or call["to"] is None
                    rows.append(_row((self.root / name).as_posix(), UNKNOWN, b"", call["tool"], reason=NOT_KEPT))
        if wait:
            self.told = told  # nothing is written down yet
        else:
            _keep(self.record, rows)
        return wait

    def _line(self, folder: str, inside: list[str], call: dict[str, Any], text: str, places: list[str]) -> dict[str, Any] | None:
        """One line for the things in a folder that are not recorded; the first of them gives it its name in the list."""
        start = folder + "/" if folder != "." else ""
        inside = sorted(one for one in inside if (text, start + one) not in self.told)
        if not inside:
            return None
        self.told.update((text, start + one) for one in inside)
        names = ", ".join(inside[:3]) + (f" and {len(inside) - 3} more" if len(inside) > 3 else "")
        first = start + inside[0]
        where = f"Undo leaves them in {' and '.join(places)}." if 0 < len(places) <= 3 else "Undo does not bring them back."
        return _row((self.root / first).as_posix(), UNKNOWN, None, call["tool"], sure=self._sure(first, call),
                    reason=text.format(folder=folder if folder != "." else self.root.name, names=names, where=where))

    def _now(self, name: str, links: dict[str, bool]) -> tuple[os.stat_result | None, tuple[int, ...], bool]:
        """(the file, the dates that say when this change was made, whether something else than a file is there now)"""
        parts = name.split("/")
        for count in range(1, len(parts) + 1):
            place = "/".join(parts[:count])
            if place not in links:
                file = self.root / place
                links[place] = file.is_symlink() or file.is_junction()
            if links[place]:
                try:
                    return None, _stamps(os.lstat(self.root / place)), True
                except OSError:
                    return None, (), True
        file = self.root / name
        try:
            info = file.stat()
            return (info, _stamps(info), False) if stat.S_ISREG(info.st_mode) else (None, _stamps(info), True)
        except OSError:
            folder = file.parent
            while folder != self.root and not folder.is_dir():
                folder = folder.parent
            try:
                return None, (folder.stat().st_mtime_ns,), False
            except OSError:
                return None, (), False

    def _calls(self, waiting: dict[str, dict[str, Any]], now: dict[str, tuple[os.stat_result | None, tuple[int, ...], bool]]) -> dict[str, dict[str, Any]]:
        """The call that made each of these changes, as far as it can be told. The dates say so for a file that was written.
        A file that was moved here may keep all its dates (always on Windows, and on a Mac when its folder was renamed). Its
        old place, with the same date and size, says then which call moved it, or the only tool that ran in between."""
        calls, over, busy = {}, {}, {}
        for looked in {row["looked"] for row in waiting.values()}:
            # A call that was over before the last look did not make this change, even if the file has a date from its time: it
            # wrote or made the file, and another one moved it, or somebody else wrote in it since.
            over[looked] = [call for call in self.closed if call["ended"] >= looked]
            busy[looked] = [call for call in (*over[looked], *(call for call in self.open.values() if call["runs"])) if call["writes"]]
        old, new = {}, {}  # a date and size, also with a name -> the places that had it, and that have it now
        for name, row in waiting.items():
            info, times, _ = now[name]
            if call := self._call_at(times, over[row["looked"]]) or self._call_at(times, self.open.values()):
                calls[name] = call
            for places, stamp in ((old, tuple(row["was"] or ())), (new, info and (info.st_mtime_ns, info.st_size))):
                for key in ((stamp, _last(name)), stamp) if stamp else ():
                    places.setdefault(key, []).append(name)

        def with_stamp(places: dict[Any, list[str]], stamp: Any, name: str) -> list[str]:
            same = places.get((stamp, _last(name)), ())
            return [one for one in (same if set(same[:2]) - {name} else places.get(stamp, ()))[:20] if one != name]  # enough to tell
        dated = dict(calls)
        clock = time.time_ns() - time.perf_counter_ns()
        for name, row in waiting.items():
            info, times, _ = now[name]
            here = with_stamp(old, (info.st_mtime_ns, info.st_size), name) if info is not None else []
            there = with_stamp(new, tuple(row["was"]), name) if row["was"] else []
            row["from"] = here
            if name in dated or row.get("hidden"):
                continue
            ran = busy[row["looked"]]
            if info is not None and any(row["looked"] + clock + 20_000_000 <= at <= clock + time.perf_counter_ns() for at in times):
                # Written at a time when none of the calls ran: somebody else's work, but maybe in a file that a call brought here.
                if call := self._call_at(times[:1], self.closed):
                    calls[name] = call  # something that it had started was still writing
                elif row["was"] is None and row["known"] and (by := [call for call in ran if call["to"] and self._sure(name, call)]):
                    calls[name], row["reason"] = by[-1], WRITTEN_SINCE
                continue
            found = {id(dated[one]): dated[one] for one in (*here, *there) if one in dated}
            if len(found) == 1:
                calls[name] = next(iter(found.values()))
                continue
            if info is not None and row["was"] is None and row["known"] and (call := self._came_with_folder(self.root / name, row["looked"])):
                calls[name] = call
                continue
            by = ran if len(ran) == 1 and row["looked"] >= ran[0]["looked"] else [call for call in ran if self._sure(name, call)]
            other = {*here, *there}
            if len(by) > 1 and len(other) == 1:  # the call that names both places is the one that moved it
                by = [call for call in by if self._sure(*other, call)] or by
            if len(by) == 1:
                calls[name] = by[0]
            elif ran and row["known"] and (info is not None or other or by):
                calls[name] = next((call for call in ran if call["to"] is None), ran[-1])
                row["reason"] = UNCLEAR if info is not None else UNCLEAR_GONE
        self._with_their_folder(waiting, now, calls, busy)
        return calls

    def _with_their_folder(self, waiting: dict[str, dict[str, Any]], now: dict[str, Any], calls: dict[str, Any], busy: dict[int, Any]) -> None:
        """Files that went or came together with others of their folder, but that somebody has written since: they are named."""
        folders: dict[tuple[str, bool], dict[str, Any]] = {}
        rest = [name for name, row in waiting.items() if name not in calls and row["known"] and busy[row["looked"]]]
        for name, call in calls.items() if rest else ():
            if (gone := now[name][0] is None) or waiting[name]["was"] is None:
                folders[name.rpartition("/")[0], gone] = call
        for name in rest:
            folder, gone = name.rpartition("/")[0], now[name][0] is None
            if folder and (folder, gone) in folders and (not (self.root / folder).is_dir() if gone else waiting[name]["was"] is None):
                calls[name], waiting[name]["reason"] = folders[folder, gone], UNCLEAR_GONE if gone else WRITTEN_SINCE

    def _came_with_folder(self, file: Path, looked: int) -> dict[str, Any] | None:
        """The call that renamed a folder above this new file: that changes the date of neither the file nor what the
        folder holds, only the folder's own (not on Windows, where that one says when it was made)."""
        folder, since = file.parent, [call for call in self.closed if call["ended"] >= looked]
        while folder != self.root and sys.platform != "win32":
            try:
                info = folder.stat()
            except OSError:
                return None
            for calls in (since, self.open.values()):
                if self._call_at((info.st_mtime_ns,), calls) is None and (call := self._call_at((info.st_ctime_ns,), calls)):
                    return call
            folder = folder.parent
        return None

    @staticmethod
    def _call_at(times: tuple[int, ...], calls: Any) -> dict[str, Any] | None:
        for call in reversed(list(calls)):
            for at in times:
                early = 2_000_000_000 if at % 1_000_000_000 == 0 else 50_000_000  # some disks keep whole seconds only
                if call["from"] - early <= at <= (call["to"] or time.time_ns()) + 50_000_000:
                    return call
        return None

    def _write(self, mine: list[tuple[str, dict[str, Any], dict[str, Any], os.stat_result | None]]) -> None:
        self._read_done()
        rows, others, moved = [], None, []
        # All or none: half of a large change put back is worse than none of it.
        many = len(mine) > MAX_CALL_FILES or sum(size for _, row, _, info in mine for size in (
            row["was"][1] if row["was"] else 0, info.st_size if info else 0) if size <= MAX_TEXT) > MAX_CALL_BYTES
        texts = {name: None if info is None else _bytes(self.root / name) for name, _, _, info in mine[:MAX_CALL_ROWS]} if not many else {}
        lacking = [(name, row["was"]) for name, row, call, _ in mine[:MAX_CALL_FILES] if row["was"] and row["looked"] >= call["looked"]
                   and self._before(name, row, call) is UNKNOWN]
        earlier = self._moved_texts(lacking, mine, texts)
        earlier |= self._from_git([(name, was) for name, was in lacking if name not in earlier])
        sources, brought = self._sources(mine), self._from_elsewhere(mine)
        sure = {name: self._sure(name, call) for name, _, call, _ in mine[:MAX_CALL_ROWS]}
        for name, row, _, _ in mine[:MAX_CALL_ROWS]:
            for one in row.get("from", ()):  # a move is one act: what connects one of its two places with the call connects both
                if one in sure:
                    sure[name] = sure[one] = sure[name] or sure[one]
        for name, row, call, info in mine[:MAX_CALL_ROWS]:
            path = (self.root / name).as_posix()
            after = texts[name] if name in texts else None if info is None else _bytes(self.root / name)
            digest = _sha(after) if isinstance(after, bytes) else None
            if any(what == digest and at >= call["from"] - 50_000_000 for what, at in self._done.get(_key(path), ())):
                if isinstance(after, bytes):
                    self._hold(name, info, after)
                continue  # the tool wrote it down itself
            before = self._before(name, row, call)
            before = earlier.get(name, UNKNOWN) if before is UNKNOWN else before
            if row["was"] is None and row["known"] and isinstance(before, bytes) and not row.get("old"):
                # It came since the last look, but it was here when this call began.
                rows.append(_row(path, UNKNOWN, after if isinstance(after, bytes) else None, call["tool"], sure=sure[name], reason=UNCLEAR))
            elif row["was"] and (first := call["named"].get(name, (None,))[0]) and (first.st_mtime_ns, first.st_size) != tuple(row["was"]) \
                    and isinstance(before, bytes):
                rows.append(_row(path, UNKNOWN, after if isinstance(after, bytes) else None, call["tool"], sure=sure[name], reason=EARLIER))
            if not sure[name]:
                others = self._by_others(min(call["from"] for _, _, call, _ in mine)) if others is None else others
                if (_key(path), digest) in others:
                    continue  # another chat of this folder wrote it
            reason = RESPELLED.format(old=row["old"]) if row.get("old") else row.get("reason") or (TOO_MANY if many else ELSEWHERE if name in brought else "")
            if after is UNKNOWN:
                rows.append(_row(path, UNKNOWN, None, call["tool"], sure=sure[name], reason=reason or TOO_LARGE))
                rows[-1]["data"]["files"][0]["kind"] = "update"
            else:
                rows.append(_row(path, None if row.get("old") else before, after, call["tool"], sure=sure[name], reason=reason))
                known = call["named"].get(name, (None,))[0]
                if after is None and rows[-1] and sys.platform != "win32" and (mode := known.st_mode & 0o777 if known else self.modes.get(name)):
                    rows[-1]["data"]["mode"] = mode
                elif known and info and rows[-1] and sys.platform != "win32" and (known.st_mode ^ info.st_mode) & 0o777:
                    rows[-1]["data"]["mode"] = known.st_mode & 0o777  # a new file took its place, or it was changed as well
                if after is None and rows[-1] and (gone := self._gone_folders(name)):
                    rows[-1]["data"]["foldersGone"] = gone  # Undo makes these again, and no others
                moved.append((len(rows) - 1, name, path, row["was"], after, call["tool"]))
            if isinstance(after, bytes):
                self._hold(name, info, after)
        for name, _, call, info in mine[MAX_CALL_ROWS:MAX_CALL_ROWS + 1]:
            rows.append(_row((self.root / name).as_posix(), UNKNOWN, None if info is None else b"", call["tool"], reason=TOO_MANY + (
                f" {len(mine) - MAX_CALL_ROWS - 1:,} more files that changed with it are not listed." if len(mine) > MAX_CALL_ROWS + 1 else "")))
        # A file that was moved is one that went and one that came. If the first cannot be put back, undo must not take the
        # second away: its text would be gone from the project.
        lost = {name: after for at, name, _, was, after, _ in moved if was and rows[at] and rows[at]["data"].get("reason")}
        sizes = {was[1] for _, name, _, was, after, _ in moved if after is None and name in lost} - {0}
        for at, name, path, was, after, tool in moved:
            if after is None or not rows[at] or rows[at]["data"].get("reason"):
                continue
            if len(after) in sizes or any(one in lost for one in sources.get(name, ())):
                rows[at] = _row(path, UNKNOWN if was else None, after, tool, sure=sure[name], reason=MOVED)
            elif sources.get(name):
                rows[at]["data"]["movedFrom"] = [(self.root / one).as_posix() for one in sources[name]]
        for at, _, _, was, _, _ in moved:
            if was and rows[at] and rows[at]["data"].get("reason"):
                rows[at]["data"]["heldBytes"] = was[1]  # so that Undo leaves what may be the only copy of it
        _keep(self.record, rows + self._left_behind(mine, sources))

    def _moved_texts(self, lacking: list[tuple[str, tuple[int, int]]], mine: list[Any], texts: dict[str, Any]) -> dict[str, bytes]:
        """What these files held, read at the place they were moved to: a file there with the same date and size."""
        places: dict[tuple[int, int], list[str]] = {}
        for name, _, _, info in mine if lacking else ():
            if info is not None and isinstance(texts.get(name), bytes):
                places.setdefault((info.st_mtime_ns, info.st_size), []).append(name)
        out = {}
        for name, was in lacking:
            here = [one for one in places.get(tuple(was), ()) if one != name]
            # Some disks and archives keep whole seconds only; such a date and a size alone could be another file's.
            here = [one for one in here if _last(one) == _last(name)] or (here if was[0] % 1_000_000_000 else [])
            found = {texts[one] for one in here}
            if len(found) == 1:
                out[name] = found.pop()
        return out

    @staticmethod
    def _sources(mine: list[Any]) -> dict[str, list[str]]:
        """The places that each new file may have been moved from in the same call: by its date and size, else by its name, else
        the only one left with the same ending."""
        out, went, came = {}, {}, {}
        for name, row, call, info in mine:
            if info is None:
                went.setdefault(id(call), []).append(name)
            elif row["was"] is None:
                came.setdefault(id(call), []).append(name)
        by_name: dict[tuple[int, str], list[str]] = {}
        for call, names in went.items():
            for name in names:
                by_name.setdefault((call, _last(name)), []).append(name)
        changed = {name for name, *_ in mine}
        for name, row, call, info in mine:
            found = [one for one in row.get("from", ()) if one in changed]
            if found:
                out[name] = [one for one in found if _last(one) == _last(name)] or found
            elif info is not None and row["was"] is None and (id(call), _last(name)) in by_name:
                out[name] = by_name[id(call), _last(name)]
        used = {one for found in out.values() for one in found}
        for call, names in came.items():
            for name in (new := [name for name in names if name not in out]):
                ending = os.path.splitext(name)[1]
                left = [one for one in went.get(call, ()) if one not in used and os.path.splitext(one)[1] == ending]
                if len(left) == 1 and sum(os.path.splitext(one)[1] == ending for one in new) == 1:
                    out[name] = left
        return out

    def _from_elsewhere(self, mine: list[Any]) -> set[str]:
        """The files that a call seems to have moved here from a place nobody looked at, outside the project for example.
        Undo cannot put them back there, so it must not take them away here."""
        vanished = [name for name, link in (self.hidden or {}).items() if not link and name not in self.unlisted
                    and not os.path.lexists(self.root / name)]
        old, gone, sizes = {}, bool(vanished), {}
        for name in vanished:
            if size := self.hidden_was.get(name, (0, 0))[1]:
                sizes.setdefault(size, []).append(name)
        for name, row, call, info in mine:
            # A copy has a new date, so only its size says that it may be all that is left of such a file. After many of
            # them went, as with a build folder, the name must fit too.
            if info is not None and not row.get("from") and (same := sizes.get(info.st_size)) and (len(vanished) <= 20 or any(
                    os.path.splitext(one)[1] == os.path.splitext(name)[1] for one in same)):
                old[name] = (info.st_mtime_ns, info.st_size)
                continue
            if info is not None and not row.get("from") and info.st_mtime_ns < call["from"] - 50_000_000:
                # A copy and an unpacked file can have an old date too, but not in all of their dates.
                if self._call_at(_stamps(info), (call,)) is None or gone or self._moves(call):
                    old[name] = (info.st_mtime_ns, info.st_size)
        if old:
            wanted, news = set(old.values()), {name for name, *_ in mine}
            copied = {known for name, known in self.gate.metadata.items() if known in wanted and name not in news}
            old = {name: known for name, known in old.items() if known not in copied}
        return set(old)

    def _moves(self, call: dict[str, Any]) -> bool:
        if "moves" not in call:
            call["moves"] = any(_MOVES.search(self.gate._check_text(text) if len(text) < 40_000 else text) for text in call["texts"])
        return call["moves"]

    def _left_behind(self, mine: list[Any], sources: dict[str, list[str]]) -> list[dict[str, Any] | None]:
        """One line for each folder that went, or came, with more than the files listed here: undo says what it does not do."""
        rows, places, hidden = [], {}, self.hidden or {}
        vanished = {name: link for name, link in hidden.items() if name not in self.unlisted and not os.path.lexists(self.root / name)}
        for name, _, call, info in mine[:MAX_CALL_ROWS] if vanished else ():
            if info is None:
                gone = next((one for one in reversed(Path(name).parents[:-1]) if not os.path.lexists(self.root / one)), Path(name).parent)
                places.setdefault(gone.as_posix(), (call, set()))
        for name, found in sources.items() if places else ():
            for one in found:
                for folder in places:
                    if one.startswith(folder + "/") and name.endswith(one[len(folder):]):
                        places[folder][1].add(name[:-len(one) + len(folder)])
        listed, there = set(), set()
        for folder, (call, now) in sorted(places.items(), key=lambda place: len(place[0])):
            start = "" if folder == "." else folder + "/"
            inside = sorted(one[len(start):] for one, link in vanished.items() if one.startswith(start) and one not in listed
                            and not (link and (self.root / one).parent.is_dir()))
            if folder == ".":
                inside = [one for one in inside if "/" not in one]
            now = [place for place in now if place and inside and os.path.lexists(self.root / place / inside[0])]
            if inside and not now:  # nothing recorded came with them, so only their own names say where they are
                now = sorted({name[:-len(inside[0]) - 1] for name in self.unlisted if name not in hidden and name.endswith("/" + inside[0])})
            inside = [one for one in inside if now or _last(one) not in MADE_AGAIN]
            if inside:
                listed.update(start + one for one in inside)
                there.update(now)
                rows.append(self._line(folder, inside, call, HELD_TOO, now))
        # A folder that was copied or made here can hold such things too, and stays because of them.
        came = [name for name, link in self.unlisted.items() if not link and name not in hidden and _last(name) not in MADE_AGAIN
                and "/" in name] if self.hidden is not None else []
        new = {name: call for name, row, call, info in mine if info is not None and row["was"] is None} if came else {}
        above: dict[str, dict[str, Any]] = {}
        for name, call in new.items():
            above.update((folder.as_posix(), call) for folder in Path(name).parents[:-1])
        for name, known in self.gate.metadata.items() if above else ():
            cut = name.find("/") if known and name not in new else -1
            while cut > 0:
                above.pop(name[:cut], None)  # it holds a file from before
                cut = name.find("/", cut + 1)
        found: dict[str, list[str]] = {}
        for name in came if above else ():
            for folder in reversed(Path(name).parents[:-1]):
                if (own := folder.as_posix()) in there:
                    break  # named with the folder they came from
                if own in above:
                    found.setdefault(own, []).append(name[len(own) + 1:])
                    break
        for folder, inside in found.items():
            rows.append(self._line(folder, inside, above[folder], HOLDS_TOO, []))
        for folder, (call, inside) in self._out_of_sight(mine).items():
            if folder not in there and folder not in found:
                rows.append(self._line(folder, sorted(inside), call, HOLDS_TOO, []))
        return rows

    def _out_of_sight(self, mine: list[Any]) -> dict[str, tuple[dict[str, Any], set[str]]]:
        """The files that a call moved to where nobody looks, a folder that Git ignores for example: folder -> their names there.
        Undo puts them back where they were, and does not take them away there."""
        gone = [(name, tuple(row["was"]), call) for name, row, call, info in mine[:MAX_CALL_ROWS] if info is None and row["was"]]
        out: dict[str, tuple[dict[str, Any], set[str]]] = {}
        if not gone or self.hidden is None:
            return out

        def add(folder: str, inside: str, call: dict[str, Any]) -> None:
            out.setdefault(folder or ".", (call, set()))[1].add(inside)
        by_stamp = {was: call for _, was, call in gone if was[1]}
        by_name: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        for name, was, call in gone:
            by_name.setdefault(_last(name), []).append((was[1], call))
        for name, was in self.unlisted_was.items():
            if name not in self.hidden and (call := by_stamp.get(was) or next(
                    (call for size, call in by_name.get(_last(name), ()) if size == was[1] or self._moves(call)), None)):
                add(name.rpartition("/")[0], _last(name), call)
        # A folder that is left out as a whole is only asked for the names that went, as they were in the folder that moved.
        folders = {name: name not in self.hidden for name, link in self.unlisted.items()
                   if not link and name not in self.unlisted_was and _last(name) not in MADE_AGAIN}
        for call in {id(call): call for _, _, call in gone}.values():
            folders.update((name, True) for name, (info, raw) in call["named"].items() if info is None and raw is None
                           and any(one.as_posix() in folders for one in Path(name).parents))
        tails: dict[str, list[tuple[str, tuple[int, int], dict[str, Any]]]] = {}  # the folder that went -> what was in it
        there: dict[Path, bool] = {}
        for name, was, call in gone if folders else ():
            above = Path(name).parents
            for one in above:
                if one not in there:
                    there[one] = os.path.lexists(self.root / one)
            moved = next((one for one in reversed(above[:-1]) if not there[one]), None)  # the outermost folder that went
            for start in (moved, moved.parent) if moved else (above[0],):
                tails.setdefault("" if start == Path(".") else start.as_posix(), []).append((name, was, call))
        for folder, new in list(folders.items())[:200] if any(self._moves(call) for _, _, call in gone) else ():
            for start, files in tails.items():
                for number, (name, was, call) in enumerate(files):
                    inside = name[len(start) + 1:] if start else name
                    try:
                        info = os.stat(self.root / folder / inside)
                        if new or (info.st_mtime_ns, info.st_size) == was:
                            add(folder, inside, call)
                    except OSError:
                        if number >= 4 and folder not in out:
                            break  # enough to tell
        return out

    def _gone_folders(self, name: str) -> list[str]:
        """The folders above a file that went which went with it, the outermost first."""
        folders = list(Path(name).parents)[:-1]
        return [(self.root / folder).as_posix() for folder in reversed(folders) if not (self.root / folder).is_dir() or (self.root / folder).is_symlink()]

    def _before(self, name: str, row: dict[str, Any], call: dict[str, Any]) -> Any:
        info, raw = call["named"].get(name, (None, UNKNOWN))
        if raw is None and row["was"] is None:
            return None
        if isinstance(raw, bytes) and (call["exact"] or max(_stamps(info)) < call["from"]):
            return raw
        if row["looked"] < call["looked"]:
            return UNKNOWN  # somebody may have changed it after the last look and before the call
        if row["was"] is None:
            return None if row["known"] else UNKNOWN
        held = self.held.get(name)
        return held[1] if held and held[0] == tuple(row["was"]) else UNKNOWN

    def _sure(self, name: str, call: dict[str, Any]) -> bool:
        """Whether something connects the file with the call besides the time: the call, or a script it runs, names it."""
        from .turn_completion import LOOKS, PROJECT_CHECK
        if re.search(r"workspace[._](?:write|edit|patch)$", call["tool"]):
            return False  # these write their own change down; anything else in that moment is not theirs
        if "words" not in call:
            texts = []
            for text in call["texts"]:
                for part in _PARTS.split(self.gate._check_text(text) if len(text) < 40_000 else text):
                    if word_part := _STARTED.sub(r"\1", part):
                        if not LOOKS.fullmatch(word_part) and not PROJECT_CHECK.search(part):
                            texts.append(unicodedata.normalize("NFC", word_part))
            whole, work = "\n".join(texts), "\n".join(text for text in texts if _FOLDER_WORK.search(text))
            call["words"] = whole, whole.lower(), work
        whole, lower, work = call["words"]
        *folders, last = unicodedata.normalize("NFC", name).split("/")

        def named(what: str, then: str, text: str) -> bool:
            return bool(what.lower() in lower and re.search(r"(?<![\w.-])" + re.escape(what) + then, text, re.I))
        if named(last, r"(?![\w-]|\.\w)", whole):
            return True
        return any(named("/".join(folders[start:count]), r"/\*" if count == len(folders) else r"/\*\*", whole)
                   or named("/".join(folders[start:count]), r"/?(?=$|[\s\"'])", work)
                   for count in range(1, len(folders) + 1) for start in range(count))

    def _read_done(self) -> None:
        """What the tools wrote down themselves, also those that run in another process."""
        try:
            with self.record.open("rb") as stream:
                stream.seek(self._read)
                for raw in stream:
                    if not raw.endswith(b"\n"):
                        break
                    self._read += len(raw)
                    row = json.loads(raw)
                    at = datetime.fromisoformat(row["at"].replace("Z", "+00:00")).timestamp()
                    self._done.setdefault(_key(row["path"]), []).append((row["after"], int(at * 1e9)))
        except (OSError, ValueError, KeyError):
            return

    def _by_others(self, since: int) -> set[tuple[str, str | None]]:
        """The files that Neyvia's other chats wrote down since then."""
        found = set()
        try:
            with os.scandir(self.record.parent) as entries:
                recent = [Path(entry.path) for entry in entries if entry.name.endswith(".jsonl") and entry.name != self.record.name
                          and entry.stat().st_mtime_ns >= since]
            for path in recent[:20]:
                for raw in path.read_bytes().splitlines()[-200:]:
                    row = json.loads(raw)
                    found.add((_key(row["path"]), row["after"]))
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return found

    def _from_git(self, wanted: list[tuple[str, tuple[int, int]]]) -> dict[str, bytes]:
        """What these files held when they had this date and size, as far as Git's index knows them with the same two."""
        if not wanted or not self.gate.use_git:
            return {}
        from . import git_look
        self._keep_index()
        out: dict[str, bytes] = {}
        try:
            with tempfile.TemporaryDirectory(prefix="neyvia-index-") as folder:
                for number, (raw, written) in enumerate(reversed(self.indexes)):
                    if left := [one for one in wanted if one[0] not in out]:
                        index = Path(folder) / str(number)
                        index.write_bytes(raw)
                        out |= self._from_index(git_look, index, written, left)
        except (OSError, ValueError):
            pass
        except Exception as error:  # noqa: BLE001 - a Git that takes too long
            log.info("Git could not say what the changed files held: %s", type(error).__name__)
        return out

    def _from_index(self, git_look: Any, index: Path, written: int, wanted: list[tuple[str, tuple[int, int]]]) -> dict[str, bytes]:
        listed = git_look.run(self.root, "ls-files", "--stage", "--debug", "-z", "--", *(":(literal)" + name for name, _ in wanted),
                              env={**os.environ, "GIT_INDEX_FILE": str(index)}, capture_output=True, timeout=20)
        was, blobs = dict(wanted), []
        for match in _INDEXED.finditer(listed.stdout):
            name, (at, size) = os.fsdecode(match[3]), was.get(os.fsdecode(match[3]), (0, -1))
            # Written in the same moment as the index: Git itself then compares the contents, so the date says nothing.
            if match[1].startswith(b"100") and at % 1_000_000_000 and int(match[4]) * 1_000_000_000 + int(match[5]) == at < written \
                    and int(match[6]) == size <= HELD_FILE:
                blobs.append((name, match[2], size))
                if match[1] == b"100755":
                    self.modes.setdefault(name, 0o755)
        if not blobs:
            return {}
        found = git_look.run(self.root, "cat-file", "--batch", input=b"".join(blob + b"\n" for _, blob, _ in blobs),
                             capture_output=True, timeout=20).stdout
        out, at = {}, 0
        for name, blob, size in blobs:
            end = found.find(b"\n", at)
            head = found[at:end].split()
            if end < 0 or len(head) != 3 or head[0] != blob:
                break
            raw = found[end + 1:end + 1 + int(head[2])]
            at = end + 2 + int(head[2])
            for text in (raw, raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")):  # Git for Windows may store other line endings
                if len(text) == size:
                    out[name] = text
                    break
        return out


def watch(gate: Any) -> Watch | None:
    """A watch over the turn this process works for, or None when the turn is not one of Neyvia's own agent."""
    record = current()
    if record is None:
        return None
    found = Watch(gate, record)
    found.start()
    return found
