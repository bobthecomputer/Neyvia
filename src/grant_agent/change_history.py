"""What agents changed today, and a scoped, recoverable undo of one change or an agent's last minutes.

Built only on records that already exist: every agent edit is already a chat item (Claude Code Edit/MultiEdit/Write
tool input and its tool-result patch, Codex fileChange diffs, OpenCode diffs). A chat of Neyvia's own agent keeps the
same diff items beside its turns (chat_changes). Nothing here watches files or keeps a second event history.

Undo is strict and scoped:
- Only the chosen chat's own edits are reversed, newest first, in memory, before anything is written.
- An edit is reversed only where its exact text is still there, at the place the agent made it: the same words
  somewhere else in the file are not the agent's. If a later edit (the owner's or another worker's) touched that text,
  or the place cannot be told, that change is a conflict. Undoing chosen changes is then refused as a whole; undoing
  the last minutes leaves that change as it is, says so, and undoes the others. A later edit elsewhere in the same
  file is kept as it is.
- A preview is required: it returns per-file results and a token over the current bytes of every file involved.
  Undo refuses when any of those files changed after the preview.
- Writing is serialized (one undo/redo/restore at a time across requests). Just before each file is written or
  deleted its path is resolved again inside the chat's current folder (a link or junction swapped in is refused) and
  its bytes must still be exactly the previewed ones; otherwise the operation stops there.
- Before writing, the current bytes of every touched file are saved under the state root (never in the project), so
  the undo itself can be redone. A stopped operation puts back only files still exactly as it wrote them; a file
  someone edited meanwhile is left alone and the receipt says recovery is needed, with the saved bytes kept.
- Redo and restore are bound to the chat's current folder: a moved project or a receipt whose paths no longer
  resolve to the same files is refused. Redo re-applies the same edits strictly; where that conflicts it may only
  restore the saved bytes if the file is still exactly what the undo wrote.
- Whole-file creations and deletions are undone only when the exact content, line endings and end of file were
  recorded (an empty file, a patch with its "No newline at end of file" marker, or the mark of the whole file that
  Claude Code and Codex records carry); otherwise they are listed as not safely undoable.
- A folder that went together with a file (deleted or renamed) is made again for that file: only a folder the undone
  change took away itself, inside the chat's folder, where nothing is now. Redo takes away again only the folders that
  the undo made, and only when they are empty.
- A moved file is one that went and one that came. Both are undone or neither: where the old place cannot be filled again,
  the file stays at its new one. What an undo leaves in another place than before is always among ``refused``.
- No git reset/clean/stash/checkout, no whole-tree rollback, no deletes outside the chat's folder.

Off switch: NEYVIA_CHANGE_UNDO=0 refuses preview/undo/redo (today's read-only list stays).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
import unicodedata
import uuid
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from . import text_encoding
from .caller_paths import on_other_server
from .connected_sessions.transparency import whole_file_mark

SCHEMA = "neyvia.change-history.v1"
RECEIPT_SCHEMA = "neyvia.change-undo-receipt.v1"
HUNK = re.compile(r"^@@(?: -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@)?")  # Codex patches may carry a bare "@@"
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_SESSIONS = 40
LOCK_WAIT_S = 10.0
_LOCK = threading.Lock()


class UndoRefused(ValueError):
    def __init__(self, code: str, message: str, **detail: Any):
        super().__init__(message)
        self.code, self.detail = code, detail


def enabled() -> bool:
    return os.environ.get("NEYVIA_CHANGE_UNDO", "1") != "0"


def _stamp(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value) / (1000 if value > 1e12 else 1)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- reading changes from chat items


@dataclass
class Change:
    id: str
    session: str
    at: str | None
    path: str  # as recorded
    kind: str  # replace | hunks | create | delete
    ops: list[Any] = field(default_factory=list)  # replace: [(before, after)], hunks: [Hunk], create/delete: [text]
    undoable: bool = True
    reason: str = ""
    additions: int = 0
    deletions: int = 0
    tool: str = ""
    original: str | None = None  # replace: the whole file as it was before the edit, when the app recorded it
    hunks: list[Any] = field(default_factory=list)  # replace: the same edit as a patch with its place in the file
    stored: str = text_encoding.UTF8  # create/delete: how the file's letters are stored
    sure: bool = True  # False: it changed while a command of the chat ran, and nothing else connects the two
    trimmed: str | None = None  # hunks without the indentation all their lines share: the text that the edit replaced
    redoable: bool = True  # False: Redo takes the bytes that the undo saved, because the edit alone does not give them
    folders: list[str] = field(default_factory=list)  # delete: the folders that went with the file, as recorded
    direct: bool = False  # the recorded path leads through no link, so a link that is there now came later
    moved_from: list[str] = field(default_factory=list)  # the places this file may have been moved here from, as recorded
    mode: int | None = None  # the permissions before this change, when they were recorded and it took them away
    held: int = 0  # a file whose earlier text cannot be put back: how many bytes that text had

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "at": self.at, "path": self.path, "kind": self.kind, "undoable": self.undoable,
                "reason": self.reason or None, "additions": self.additions, "deletions": self.deletions, "tool": self.tool}


@dataclass
class Hunk:
    old_start: int
    old: list[str]   # lines before the edit (context + removed), without newline
    new: list[str]   # lines after the edit (context + added)
    old_cr: list[bool] = field(default_factory=list)  # each old line ended with \r\n
    new_cr: list[bool] = field(default_factory=list)
    old_noeol: bool = False  # the old side's last line had an explicit "No newline at end of file" marker
    new_noeol: bool = False
    marked: bool = False     # the patch carries end-of-file markers at all (so their absence means a final newline)


def exact_content(lines: list[str], crs: list[bool], noeol: bool, marked: bool, whole: str | None = None) -> str | None:
    """A whole file's exact text from one side of a patch, or None when its end of file was not recorded. ``whole``: the
    mark of that text, which Claude Code and Codex records carry; it says which of the two possible ends is the real one."""
    out = "".join(line + ("\r\n" if cr else "\n") for line, cr in zip(lines, crs))
    if whole:
        return next((text for text in (out, out[:-1]) if whole_file_mark(text) == whole), None)
    if not lines:
        return ""  # no lines at all: the file was empty (a lone newline is recorded as one empty line)
    if not noeol and not marked:
        return None  # "a\nb" and "a\nb\n" are recorded identically
    if noeol:
        out = out[:-2] if crs[-1] else out[:-1]
    return out


def parse_patch(patch: str) -> dict[str, list[Hunk]]:
    """Unified diff text -> {path: [Hunk]}. A path is the b/ side (a/ side for a deletion)."""
    files: dict[str, list[Hunk]] = {}
    current, hunk, old_path, last_tag = None, None, None, None
    marked = "\\ No newline at end of file" in patch
    # split("\n"), not splitlines(): a CRLF file's lines keep their "\r", so line endings are known exactly.
    for raw in patch.split("\n"):
        cr = raw.endswith("\r")
        line = raw[:-1] if cr else raw
        if line.startswith("diff --git "):
            current, hunk = None, None
            continue
        if line.startswith("--- ") and (hunk is None or line.startswith(("--- a/", "--- /dev/null"))):
            old_path = line[4:].strip()
            continue
        if line.startswith("+++ ") and old_path is not None:
            new_path = line[4:].strip()
            chosen = old_path if new_path == "/dev/null" else new_path
            chosen = chosen[2:] if chosen[:2] in {"a/", "b/"} else chosen
            current = files.setdefault(chosen, [])
            hunk, old_path = None, None
            continue
        match = HUNK.match(line)
        if match:
            if current is None:
                current = files.setdefault("", [])
            hunk = Hunk(int(match.group(1) or 0), [], [], marked=marked)  # 0: position not recorded, matched by content only
            current.append(hunk)
            continue
        if line.startswith("\\"):
            if hunk is not None and last_tag in {" ", "-"}:
                hunk.old_noeol = True
            if hunk is not None and last_tag in {" ", "+"}:
                hunk.new_noeol = True
            continue
        if hunk is None:
            if current is None or not line[:1] in {" ", "+", "-"}:
                continue
            hunk = Hunk(0, [], [], marked=marked)  # a file diff with no "@@" line at all
            current.append(hunk)
        if not line:
            continue  # a bare empty line is a block separator, not a context line (context lines start with a space)
        tag, text = line[:1], line[1:]
        last_tag = tag
        if tag in {" ", "-"}:
            hunk.old.append(text); hunk.old_cr.append(cr)
        if tag in {" ", "+"}:
            hunk.new.append(text); hunk.new_cr.append(cr)
    return files


def _args(item: dict[str, Any]) -> dict[str, Any] | None:
    data = item.get("data") or {}
    if data.get("argsTruncated"):
        return None
    raw = data.get("args")
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _permissions(value: Any) -> int | None:
    """Recorded permissions, only the plain ones: who may read, write and run a file."""
    return value if type(value) is int and 0 < value <= 0o777 else None


NO_PLACE = "Where in the file this edit was made is not recorded, so undoing it could change another place."


def _place_of(tool_data: dict[str, Any], diff: dict[str, Any]) -> tuple[str | None, list[Hunk]]:
    """(the file before a Claude Code edit, its hunks), as far as the edit's result recorded them. The diff made from the
    edit's input alone has no place: its line numbers count from the edited words."""
    try:
        result = None if tool_data.get("resultTruncated") else json.loads(tool_data.get("result") or "null")
    except (TypeError, ValueError):
        result = None
    original = result.get("originalFile") if isinstance(result, dict) else None
    hunks = []
    if diff.get("source") == "tool-result" and not diff.get("truncated"):
        hunks = [hunk for file in parse_patch(str(diff.get("patch") or "")).values() for hunk in file]
    return original if isinstance(original, str) else None, hunks


def changes_from_items(session: str, items: list[dict[str, Any]]) -> list[Change]:
    """Every recorded file edit in a chat's items, oldest first. Unusable records are kept, marked not undoable."""
    tools = {str(item.get("id")): item for item in items if item.get("kind") == "tool"}
    out: list[Change] = []
    for item in sorted(items, key=lambda row: (row.get("seq") or 0)):
        if item.get("kind") != "diff":
            continue
        data = item.get("data") or {}
        item_id = str(item.get("id") or "")
        tool = tools.get(item_id[:-5]) if item_id.endswith(":diff") else None
        tool_data = (tool or {}).get("data") or {}
        if tool_data.get("status") == "error":
            continue
        name = str(tool_data.get("name") or tool_data.get("tool") or tool_data.get("title") or "")
        args = _args(tool) if tool else None
        provider = data.get("provider")
        files = [f.get("path") if isinstance(f, dict) else f for f in data.get("files") or []]
        adds = sum(int((f or {}).get("additions") or 0) for f in data.get("files") or [] if isinstance(f, dict))
        dels = sum(int((f or {}).get("deletions") or 0) for f in data.get("files") or [] if isinstance(f, dict))
        base = dict(session=session, at=item.get("at"), additions=adds, deletions=dels, tool=name or str(data.get("tool") or ""),
                    sure=data.get("sure") is not False, direct=provider == "neyvia", redoable=data.get("redo") != "saved",
                    moved_from=[str(one) for one in data["movedFrom"]] if isinstance(data.get("movedFrom"), list) else [],
                    held=data["heldBytes"] if isinstance(data.get("heldBytes"), int) else 0)
        if data.get("reason"):  # whoever wrote the change down also said why it cannot be undone
            out.append(Change(item_id, kind="hunks", path=str(files[0] if files else ""), undoable=False, reason=str(data["reason"]), **base))
            continue
        # Claude Code Edit/MultiEdit: the exact strings it replaced are in the tool input.
        if provider == "claude-code" and args and (args.get("old_string") is not None or args.get("edits")):
            path = str(args.get("file_path") or (files[0] if files else ""))
            edits = args.get("edits") if isinstance(args.get("edits"), list) else [args]
            ops = [(str(e.get("old_string") or ""), str(e.get("new_string") or "")) for e in edits if isinstance(e, dict)]
            reason = ""
            if any(e.get("replace_all") for e in edits if isinstance(e, dict)):
                reason = "This edit replaced every match at once; undo it by hand."
            elif any(not after for _, after in ops):
                reason = "This edit only removed text, so where to put it back is not recorded exactly."
            if not adds and not dels:
                import difflib
                for before, after in ops:
                    for line in difflib.ndiff(before.splitlines(), after.splitlines()):
                        base["additions"] += line.startswith("+ ")
                        base["deletions"] += line.startswith("- ")
            original, hunks = _place_of(tool_data, data)
            if not reason and original is None and not hunks:
                reason = NO_PLACE
            out.append(Change(item_id, kind="replace", path=path, ops=ops, undoable=not reason, reason=reason,
                              original=original, hunks=hunks, **base))
            continue
        patch = data.get("patch")
        if not isinstance(patch, str) or not patch.strip():
            out.append(Change(item_id, kind="hunks", path=str(files[0] if files else ""), undoable=False,
                              reason="No diff text was recorded for this change.", **base))
            continue
        if data.get("truncated"):
            out.append(Change(item_id, kind="hunks", path=str(files[0] if files else ""), undoable=False,
                              reason="The recorded diff was cut short, so it cannot be reversed safely.", **base))
            continue
        # Claude Code Write: a whole new file. With no before-state recorded it can only be undone if it created the file.
        if provider == "claude-code" and data.get("scope") == "new-content":
            content = str((args or {}).get("content") or "") if args else None
            if content is None:
                out.append(Change(item_id, kind="create", path=str(files[0] if files else ""), undoable=False,
                                  reason="The written content was not recorded in full.", **base))
            else:
                out.append(Change(item_id, kind="create", path=str((args or {}).get("file_path") or files[0]), ops=[content],
                                  undoable=False, reason="Undo of a whole-file write is only offered when it created the file.",
                                  **base))
            continue
        parsed = parse_patch(patch)
        kinds = {f.get("path"): f.get("kind") for f in data.get("files") or [] if isinstance(f, dict)}
        wholes = data.get("wholeFiles") if isinstance(data.get("wholeFiles"), dict) else {}
        for index, (path, hunks) in enumerate(parsed.items()):
            path = path or str(files[0] if files else "")
            cid = item_id if len(parsed) == 1 else f"{item_id}#{index}"
            kind = kinds.get(path) or ("create" if hunks and hunks[0].old_start == 0 and not any(h.old for h in hunks) else "hunks")
            if kind in {"add", "create", "delete"}:
                side = "old" if kind == "delete" else "new"
                lines = [line for h in hunks for line in getattr(h, side)]
                crs = [cr for h in hunks for cr in getattr(h, side + "_cr")]
                text = exact_content(lines, crs, bool(hunks) and getattr(hunks[-1], side + "_noeol"), bool(hunks) and hunks[-1].marked,
                                     wholes.get(path))
                reason = "" if text is not None else ("Whether the file ended with a newline was not recorded, so the whole "
                                                      "file cannot be " + ("put back" if kind == "delete" else "removed") + " exactly.")
                mode = _permissions(data.get("mode"))
                if mode is None and len(parsed) == 1 and re.search(r"^deleted file mode 100755\r?$", patch, re.M):
                    mode = 0o755
                gone = data.get("foldersGone") if kind == "delete" and isinstance(data.get("foldersGone"), list) else []
                out.append(Change(cid, kind="delete" if kind == "delete" else "create", path=path, ops=[text], mode=mode,
                                  folders=[str(folder) for folder in gone], undoable=not reason, reason=reason, stored=str(data.get("stored") or text_encoding.UTF8), **base))
            elif not hunks or not any(h.old != h.new or h.old_noeol != h.new_noeol for h in hunks):
                out.append(Change(cid, kind="hunks", path=path, undoable=False,
                                  reason="The recorded diff has no changed lines to reverse.", **base))
            else:
                out.append(Change(cid, kind="hunks", path=path, ops=hunks, trimmed=data.get("trimmed"), mode=_permissions(data.get("mode")), **base))
    return out


# --------------------------------------------------------------------------- strict reversal


def _decode(data: bytes) -> tuple[str, str]:
    """(text, newline). Only a file whose every line ends in CRLF is worked on as LF (a lossless round trip); a file
    with mixed endings is worked on byte-exactly, so no unrelated line ending is ever rewritten."""
    return _plain_lines(data.decode("utf-8"))


def _plain_lines(text: str) -> tuple[str, str]:
    crlf = text.count("\r\n")
    if crlf and crlf == text.count("\n"):
        return text.replace("\r\n", "\n"), "\r\n"
    return text, "\n"


def _open(data: bytes) -> tuple[str, str, str]:
    """(text, newline, how it is stored), also for a file in an older Windows format or UTF-16."""
    try:
        return *_decode(data), text_encoding.UTF8
    except UnicodeDecodeError:
        text, kind = text_encoding.read(data)
    if kind == text_encoding.DAMAGED or "\0" in text:
        raise ValueError("Not a text file.")
    return *_plain_lines(text), kind


def _find_own_block(lines: list[str], hunk: Hunk, block: list[str], expected: int) -> int | None:
    """Where the lines of a recorded edit are now, or None when that cannot be told: a changed line can also stand at a
    place the agent never touched, so the lines recorded around it must be there with it, and only once in the file.
    Away from the recorded line number, one of them must be a line the file has nowhere else."""
    if block == lines:
        return 0
    hits = [i for i in range(len(lines) - len(block) + 1) if lines[i:i + len(block)] == block] if block else []
    if len(hits) != 1:
        return None
    short = min(len(hunk.old), len(hunk.new))
    before = next((i for i in range(short) if hunk.old[i] != hunk.new[i]), short)
    after = next((i for i in range(short - before) if hunk.old[-1 - i] != hunk.new[-1 - i]), short - before)
    around = [line for line in block[:before] + block[len(block) - after:] if line.strip()]
    if hits[0] != expected:
        around = [line for line in around if re.search(r"\w", line) and lines.count(line) == 1]
    return hits[0] if around else None


def _find_block(lines: list[str], block: list[str], expected: int) -> int | None:
    if not block:  # a pure insertion into an empty file
        return expected if 0 <= expected <= len(lines) else (0 if not lines else None)
    hits = [i for i in range(len(lines) - len(block) + 1) if lines[i:i + len(block)] == block]
    if len(hits) == 1:
        return hits[0]
    if expected in hits:
        return expected
    return None


def _with_endings(hunk: Hunk) -> Hunk:
    """The hunk for a file whose lines end in different ways: there "\\r" belongs to the line."""
    lines = {side: [line + "\r" if cr else line for line, cr in zip(getattr(hunk, side), getattr(hunk, side + "_cr"))] for side in ("old", "new")}
    return replace(hunk, **lines) if hunk.old_cr and len(hunk.old_cr) == len(hunk.old) and len(hunk.new_cr) == len(hunk.new) else hunk


def apply_hunks(text: str, hunks: list[Hunk], *, reverse: bool, own_place: bool = False) -> str:
    """Swap each hunk's after-lines for its before-lines (reverse) or the other way. Exact match only, no fuzz.
    ``own_place``: for an edit already made, only at the place it was made."""
    trailing = text.endswith("\n")
    if own_place and "\r" in text:
        hunks = [_with_endings(hunk) for hunk in hunks]
    lines = text.split("\n") if text else []
    if trailing:
        lines = lines[:-1]
    offset = 0
    for hunk in hunks:
        find, put = (hunk.new, hunk.old) if reverse else (hunk.old, hunk.new)
        expected = hunk.old_start - 1 + offset if hunk.old_start else -1
        at = _find_own_block(lines, hunk, find, expected) if own_place else _find_block(lines, find, expected)
        if at is None:
            raise UndoRefused("conflict", "The changed lines are no longer there as the agent left them.")
        found_noeol, put_noeol = (hunk.new_noeol, hunk.old_noeol) if reverse else (hunk.old_noeol, hunk.new_noeol)
        if own_place and hunk.marked and found_noeol != put_noeol and at + len(find) == len(lines) and found_noeol != trailing:
            trailing = not put_noeol  # the edit also added or took away the newline at the end of the file
        elif own_place and find == put:
            raise UndoRefused("conflict", "The changed lines are no longer there as the agent left them.")
        lines[at:at + len(find)] = put
        # old_start counts in the file before the edit. Going back, the lines above are that file's again already.
        offset += 0 if reverse else len(put) - len(find)
        if hunk.old_start:
            offset += at - expected  # what moved this hunk moved the next one too
    return "\n".join(lines) + ("\n" if trailing and lines else "")  # the file's own end of file is kept


def apply_replace(text: str, ops: list[tuple[str, str]], *, reverse: bool) -> str:
    for before, after in (reversed(ops) if reverse else ops):
        before, after = before.replace("\r\n", "\n"), after.replace("\r\n", "\n")
        find, put = (after, before) if reverse else (before, after)
        if not find:
            raise UndoRefused("unknown_position", "This edit's position is not recorded exactly.")
        count = text.count(find)
        if count != 1:
            raise UndoRefused("conflict", "The edited text is no longer there exactly once." if count else
                              "The edited text is no longer there as the agent left it.")
        text = text.replace(find, put, 1)
    return text


def _same_place(text: str, reference: str, position: int, find: str) -> int | None:
    """Where the words at ``position`` in ``reference`` (the file as the edit left it) stand in ``text``, or None when it
    cannot be told. Unchanged lines must join them to a line both files have only once, or to the start or end of the
    file. The same words anywhere else are somebody else's."""
    def lines_of(value: str) -> list[str]:
        return ["", *(line.removesuffix("\r") for line in value.removeprefix("\ufeff").split("\n")), ""]  # with its two ends

    was, now = lines_of(reference), lines_of(text)
    first = reference.count("\n", 0, position) + 1
    size = find.count("\n") + 1
    block = was[first:first + size]
    count_was, count_now = Counter(was), Counter(now)

    def known(lines: list[str], at: int, step: int) -> int:
        """The nearest line from there that both files have only once, or the file's end."""
        while 0 < at < len(lines) - 1 and not (lines[at].strip() and count_was[lines[at]] == count_now[lines[at]] == 1):
            at += step
        return at

    def times(part: list[str], lines: list[str]) -> int:
        return sum(lines[i:i + len(part)] == part for i in range(len(lines) - len(part) + 1)) if part else 0

    top, bottom = known(was, first - 1, -1), known(was, first + size, 1)
    above, below = was[top + 1:first], was[first + size:bottom]
    from_top = (now.index(was[top]) if top else 0) + 1 + len(above)
    from_bottom = (now.index(was[bottom]) if bottom < len(was) - 1 else len(now) - 1) - len(below) - size
    places = set()
    for at in {from_top, from_bottom}:
        if at < 1 or now[at:at + size] != block:
            continue
        under = now[at + size:known(now, at + size, 1)]
        over = now[known(now, at - 1, -1) + 1:at]
        same_above, same_below = above == over, below == under
        # The unchanged lines on one side are enough, unless they or the words stand on the other side more or fewer times
        # than before: a person may have copied the whole passage and changed one of the two, or deleted one of two equal
        # lines, so that a line of the file now stands where the agent's was.
        unclear = (same_above and (any(times(part, under) != times(part, below) for part in (above, block))
                                   or under.count(block[-1]) < below.count(block[-1]))
                   or same_below and (any(times(part, over) != times(part, above) for part in (below, block))
                                      or over.count(block[0]) < above.count(block[0])))
        if same_above and same_below or (same_above or same_below) and not unclear:
            places.add(at)
    if len(places) != 1:
        return None
    start = 0
    for _ in range(places.pop() - 1):
        start = text.index("\n", start) + 1
    if not start:
        start = text.startswith("\ufeff") - reference.startswith("\ufeff")  # the mark some editors put before the first line
    start += position - (reference.rfind("\n", 0, position) + 1)
    return start if text.startswith(find, start) else None


def _replace_in_place(change: Change, text: str, *, reverse: bool) -> str:
    """Undo or redo a recorded replacement, only at the place where the agent made it."""
    ops = [(before.replace("\r\n", "\n"), after.replace("\r\n", "\n")) for before, after in change.ops]
    if any(not (after if reverse else before) for before, after in ops):
        raise UndoRefused("unknown_position", "This edit's position is not recorded exactly.")
    gone = "The edited text is no longer there as the agent left it."
    steps, file = [], None if change.original is None else change.original.replace("\r\n", "\n")
    for before, after in ops:
        if file is None or file.count(before) != 1:
            steps = []  # the recorded file does not fit the edit
            break
        position = file.index(before)
        file, earlier = file[:position] + after + file[position + len(before):], file
        steps.append((file, position, after, before) if reverse else (earlier, position, before, after))
    if steps:
        for reference, position, find, put in reversed(steps) if reverse else steps:
            at = _same_place(text, reference, position, find)
            if at is None:
                raise UndoRefused("conflict", gone if find not in text else "The same text is in the file, but whether that "
                                  "is the place the agent edited cannot be told.")
            text = text[:at] + put + text[at + len(find):]
        return text
    if not change.hunks:
        raise UndoRefused("unknown_position", NO_PLACE)
    old, new = ("\n".join(line for hunk in change.hunks for line in getattr(hunk, side)) for side in ("old", "new"))
    if any(before not in old or after not in new for before, after in ops):
        raise UndoRefused("unknown_position", NO_PLACE)
    return apply_hunks(text, change.hunks, reverse=reverse, own_place=True)


def _with_indentation(change: Change, text: str) -> list[list[Hunk]]:
    """OpenCode shows an edit without the indentation that all its lines share. The same hunks with each indentation that
    the file has at such a line; what the edit replaced must not have been indented in another way."""
    first = next((line for hunk in change.ops for line in hunk.new + hunk.old if line.strip()), "")
    lines = text.replace("\r\n", "\n").split("\n")
    found = {line[:len(line) - len(first)] for line in lines if first and line.endswith(first)}
    was = change.trimmed.replace("\r\n", "\n").split("\n")[1:]  # the first may start in the middle of a line
    out = []
    for space in sorted(space for space in found if space and not space.strip()):
        hunks = [replace(hunk, **{side: [space + line if line else line for line in getattr(hunk, side)] for side in ("old", "new")})
                 for hunk in change.ops]
        gone = [line for hunk in hunks for line in hunk.old if line not in hunk.new]
        if not any(old != line and old.strip() == line.strip() and line not in was for line in gone for old in was):
            out.append(hunks)
    return out


def _apply(change: Change, text: str | None, *, reverse: bool, newline: str = "\n") -> str | None:
    """New text (None = file absent) for one change, or raise UndoRefused. Whole files compare byte-exactly."""
    if not change.undoable:
        raise UndoRefused("not_undoable", change.reason or "This change cannot be reversed.")
    if not reverse and not change.redoable:
        raise UndoRefused("not_redoable", "This edit does not say exactly how the file ended up.")
    if change.kind in {"create", "delete"}:
        content = change.ops[0] if change.ops else None
        if content is None:
            raise UndoRefused("not_undoable", "The exact file content was not recorded.")
        raw = None if text is None else (text.replace("\n", "\r\n") if newline == "\r\n" else text)  # exact text
        if (change.kind == "create") == reverse:  # the change's result is a file that must now be removed
            if raw is None:
                raise UndoRefused("conflict", "The file is already gone.")
            if raw != content:
                raise UndoRefused("conflict", "The file was edited after the agent wrote it (a line ending or a trailing "
                                              "newline counts too), so it is not removed.")
            return None
        if raw is not None:
            raise UndoRefused("conflict", "A file exists at that path again, so it is not overwritten.")
        return content  # exact text; a new file is encoded without line-ending conversion
    if text is None:
        raise UndoRefused("conflict", "The file is gone.")
    if change.kind == "replace":
        return _replace_in_place(change, text, reverse=reverse)
    try:
        return apply_hunks(text, change.ops, reverse=reverse, own_place=True)
    except UndoRefused:
        if change.trimmed is None:
            raise
        results = set()
        for hunks in _with_indentation(change, text):
            try:
                results.add(apply_hunks(text, hunks, reverse=reverse, own_place=True))
            except UndoRefused:
                continue
        if len(results) != 1:
            raise
        return results.pop()


def rehearse(change: Change, data: bytes | None, *, reverse: bool) -> tuple[bytes | None] | None:
    """What undoing (or redoing) this one change makes of a file that holds ``data``, or None when it is refused."""
    try:
        text, newline, kind = _open(data) if data is not None else (None, "\n", change.stored)
        result = _apply(change, text, reverse=reverse, newline=newline)
        if result is None:
            return (None,)
        if text is None:
            result, newline = _plain_lines(result)
        return (_encode(result, newline, kind),)
    except ValueError:
        return None


# --------------------------------------------------------------------------- planning over files


def _resolve(cwd: str | None, recorded: str) -> Path:
    if not cwd:
        raise UndoRefused("no_folder", "This chat has no project folder, so its changes cannot be undone here.")
    root = Path(cwd).resolve()
    if not root.is_dir():
        raise UndoRefused("no_folder", "This chat's project folder no longer exists.")
    if on_other_server(root / recorded, lambda: (cwd, root)):  # judged before the first look, which signs in there
        raise UndoRefused("outside_folder", f"{recorded} is outside this chat's folder.")
    path = (root / recorded).resolve()  # links and junctions are followed
    if path == root or root not in path.parents:
        raise UndoRefused("outside_folder", f"{recorded} is outside this chat's folder.")
    return path


def label(cwd: str | None, recorded: str) -> str:
    """A path as the owner reads it: relative to the chat's folder when inside it."""
    try:
        root = Path(cwd).resolve()
        if on_other_server(root / recorded, lambda: (cwd, root)):
            raise ValueError
        path = (root / recorded).resolve()
        return path.relative_to(root).as_posix()
    except (TypeError, ValueError, OSError):
        return str(recorded).replace("\\", "/")


def shown(cwd: str | None, change: Change) -> str:
    """The path of a change as the owner reads it. For a line about a link: the link, not what it leads to."""
    return change.direct and not change.undoable and cwd and _link_at(Path(cwd).resolve(), change) or label(cwd, change.path)


def _read(path: Path) -> bytes | None:
    if not path.exists():
        return None
    if path.stat().st_size > MAX_FILE_BYTES:
        raise UndoRefused("too_large", f"{path.name} is too large to undo here.")
    return path.read_bytes()


def _can_write(path: Path) -> None:
    if path.stat().st_nlink > 1:
        raise UndoRefused("linked_file", "This file has another hard link, so undo leaves it unchanged.")
    if not os.access(path, os.W_OK):
        raise UndoRefused("file_busy", "The file is read-only. Allow changes to it, then look again.")


def _missing_folders(root: Path, path: Path) -> list[Path]:
    """The folders between the project and this file that are not there, the outermost first."""
    return [folder for folder in reversed(path.parents) if root in folder.parents and not os.path.lexists(folder)]


def _put_back_folders(root: Path, path: Path, change: Change, made: set[str]) -> None:
    """Whether undo may make the folders this file needs: only those that went with the file in this very change, or that
    another change of the same undo makes. Anything else that is gone was somebody else's doing."""
    went = {str(folder) for folder in map(Path, change.folders) if root in folder.parents}
    if any(os.path.islink(folder) or os.path.isjunction(folder) for folder in went):
        raise UndoRefused("conflict", "The folder this file was in is a link to another place now, so nothing is put there.")
    if path.parent.is_dir():
        return
    missing = _missing_folders(root, path)
    if not missing or not missing[0].parent.is_dir() or not {str(folder) for folder in missing} <= went | made:
        raise UndoRefused("conflict", "The folder this file was in is gone. Make the folder again, then look again.")
    made.update(map(str, missing))


NOT_CERTAIN = ("It changed while a command of this chat ran, but it may be somebody else's change. If it is the chat's, undo this "
               "change by itself.")


LINK_NOW = "There is a link to another place here now, so nothing is changed there."


def _leave_unknown(files: dict[str, dict[str, Any]], refused: list[dict[str, Any]], order: list[Change]) -> None:
    """A file that was here before the chat changed it is not taken away when what it held then cannot be put back."""
    left = {row["change"] for row in refused}
    oldest = {change.path: change.id for change in order}  # the newest comes first, so the last one stays
    paths = {change.id: change.path for change in order}
    for entry in files.values():
        if entry["text"] is None and entry["beforeText"] is not None and any(oldest[paths[one]] in left for one in entry["changes"]):
            refused += [{"change": one, "path": entry["label"], "code": "conflict", "reason":
                         "What was here before cannot be put back, so this file stays as it is."} for one in entry["changes"]]
            entry.update(text=entry["beforeText"], changes=[])


def _leave_moved(cwd: str | None, files: dict[str, dict[str, Any]], refused: list[dict[str, Any]], changes: dict[str, Change]) -> None:
    """A moved file is one that went and one that came. When the first cannot be put back, the second is not taken away:
    its text would be nowhere in the project any more."""
    left = len(refused)
    lost = [changes[row["change"]] for row in refused]
    gone = {change.ops[0]: change.path for change in lost if change.kind == "delete" and change.ops and change.ops[0]}
    places = {change.path for change in lost}
    held = {(change.held, os.path.splitext(change.path)[1]): change.path for change in lost if change.held}
    for entry in files.values() if gone or places else ():
        came = [changes[one] for one in entry["changes"]]
        source = next((gone[change.ops[0]] for change in came if change.kind == "create" and change.ops[0] in gone), None) \
            or next((place for change in came for place in change.moved_from if place in places), None)
        copied = held and held.get((len(entry["before"] or b""), os.path.splitext(entry["path"])[1]))
        if (source or copied) and entry["beforeText"] is not None and entry["text"] != entry["beforeText"]:
            reason = f"It was moved here from {label(cwd, source)}, which cannot be put back, so it stays." if source else \
                f"It may be the only copy of what {label(cwd, copied)} held, which cannot be put back, so it stays."
            refused += [{"change": one, "path": entry["label"], "code": "moved_here", "reason": reason} for one in entry["changes"]]
            entry.update(text=entry["beforeText"], changes=[])
    if len(refused) > left:  # what these held before may have been moved on to yet another place
        _leave_moved(cwd, files, refused, changes)


def _link_at(root: Path, change: Change) -> str | None:
    """The name of a file that was made or deleted, when a link has its place now: what the link leads to is another file."""
    path = root / change.path
    if root not in path.parents or change.kind not in {"create", "delete"} and change.undoable:
        return None
    places = [path, *path.parents][:len(path.parts) - len(root.parts)] if change.direct else [path]
    return path.relative_to(root).as_posix() if any(os.path.islink(place) or os.path.isjunction(place) for place in places) else None


def _one_spelling(path: str, spelled: dict[str, str]) -> str:
    """The spelling already used for this file, where the disk takes other capitals for the same name."""
    if sys.platform not in ("darwin", "win32"):
        return path
    first = spelled.setdefault(unicodedata.normalize("NFC", path).casefold(), path)
    try:
        return first if first == path or os.path.samefile(first, path) else path
    except OSError:
        return path if os.path.lexists(first) or os.path.lexists(path) else first


def plan(cwd: str | None, selected: list[Change], *, reverse: bool = True, partial: bool = False,
         named: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
    """Dry run over the chosen changes (newest first when reversing). Writes nothing. ``partial``: what cannot be done
    is left out and listed, and the rest can still go ahead; otherwise one refused change refuses them all. ``named``: the
    made files that then stay, because an earlier file of that name may have been lost (_named_before)."""
    order = sorted(selected, key=lambda c: (_stamp(c.at) or 0, c.id), reverse=reverse)
    files: dict[str, dict[str, Any]] = {}
    refused: list[dict[str, Any]] = []
    made: set[str] = set()
    stays: set[str] = set()
    spelled: dict[str, str] = {}
    for change in order:
        if partial and not change.sure and change.undoable:
            refused.append({"change": change.id, "path": label(cwd, change.path), "code": "not_certain", "reason": NOT_CERTAIN})
            continue
        if partial and change.undoable and (change.id in named or change.path in stays):  # what is older was in the file that is gone
            stays.add(change.path)
            refused.append({"change": change.id, "path": label(cwd, change.path), "code": "named_before", "reason": NAMED_BEFORE})
            continue
        try:
            path = _resolve(cwd, change.path)
        except UndoRefused as exc:
            link = _link_at(Path(cwd).resolve(), change) if change.direct and exc.code == "outside_folder" else None  # it leads out of the folder
            refused.append({"change": change.id, "path": link or change.path, "code": exc.code,
                            "reason": link and (change.reason or LINK_NOW) or str(exc)})
            continue
        if link := _link_at(Path(cwd).resolve(), change):
            refused.append({"change": change.id, "path": link, "code": "conflict" if change.undoable else "not_undoable",
                            "reason": change.reason or LINK_NOW})
            continue
        key = _one_spelling(str(path), spelled)
        path = Path(key)
        if key not in files:
            try:
                raw = _read(path)
                if partial and raw is not None:
                    _can_write(path)  # else this one file would stop the undo of all the others when it is written
                text, newline, kind = _open(raw) if raw is not None else (None, "\n", text_encoding.UTF8)
            except (UndoRefused, ValueError, OSError) as exc:
                reason = str(exc) if isinstance(exc, UndoRefused) else "The file cannot be read." if isinstance(exc, OSError) else "Not a text file."
                refused.append({"change": change.id, "path": label(cwd, change.path), "code": getattr(exc, "code", "not_text"),
                                "reason": reason if change.undoable else change.reason or reason})
                continue
            files[key] = {"path": key, "label": label(cwd, change.path), "before": raw, "beforeText": text, "text": text,
                          "newline": newline, "kind": kind, "changes": []}
        entry = files[key]
        try:
            if (change.kind == ("create" if reverse else "delete")) and entry["text"] is not None and entry["kind"] != change.stored:
                raise UndoRefused("conflict", "The file was saved in another format after the agent wrote it, so it is not removed.")
            if entry["text"] is None:
                entry["newline"], entry["kind"] = "\n", change.stored  # a file being (re)created is written exactly as recorded
            text = _apply(change, entry["text"], reverse=reverse, newline=entry["newline"])
            if entry["text"] is None or reverse and change.mode is not None:
                entry["mode"] = change.mode
            if text is not None and entry["text"] is None:  # the next change of this file works on it as on one that was read
                _put_back_folders(Path(cwd).resolve(), path, change if reverse else replace(change, folders=[]), made)
                text, entry["newline"] = _plain_lines(text)
            _encode(text or "", entry["newline"], entry["kind"])  # a letter this file cannot hold is said before anything is written
            entry["text"] = text
            if text is None:
                entry["newline"] = "\n"
            entry["changes"].append(change.id)
        except (UndoRefused, ValueError) as exc:
            refused.append({"change": change.id, "path": label(cwd, change.path), "code": getattr(exc, "code", "not_text"), "reason": str(exc)})
    if partial:
        _leave_unknown(files, refused, order)
        _leave_moved(cwd, files, refused, {change.id: change for change in order})
    import difflib
    out = []
    for entry in files.values():
        before, after = entry["beforeText"], entry["text"]
        diff = "".join(difflib.unified_diff((before or "").splitlines(True), (after or "").splitlines(True),
                                            fromfile="now/" + entry["label"], tofile="after undo/" + entry["label"]))
        out.append({"path": entry["label"], "changes": entry["changes"], "removes": after is None and before is not None,
                    "restores": before is None and after is not None, "diff": diff[:20000],
                    "currentSha": _sha(entry["before"]) if entry["before"] is not None else None})
    token = _sha(json.dumps(sorted((e["path"], _sha(e["before"]) if e["before"] is not None else None)
                                   for e in files.values())).encode() + "|".join(sorted(c.id for c in selected)).encode())
    can = any(e["changes"] for e in files.values()) if partial else not refused and bool(files)
    root = Path(cwd).resolve() if cwd else None
    folders = {folder for e in files.values() if e["changes"] and e["before"] is None and e["text"] is not None
               for folder in _missing_folders(root, Path(e["path"]))}
    folders = [folder.relative_to(root).as_posix() for folder in sorted(folders, key=lambda folder: (len(folder.parts), str(folder)))]
    return {"files": out, "refused": refused, "ok": can, "token": token, "_entries": files, **({"folders": folders} if folders else {})}


# --------------------------------------------------------------------------- receipts (recovery)


def _receipts(state_root: Path) -> Path:
    path = Path(state_root) / ".neyvia" / "change-undo"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _atomic(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    temp.write_bytes(data)
    os.replace(temp, path)


def _encode(text: str, newline: str, kind: str = text_encoding.UTF8) -> bytes:
    return text_encoding.store(text.replace("\n", "\r\n") if newline == "\r\n" else text, kind)


def _replace_checked(root, path, before, after, mode=None):
    from .undo_file_guard import FileGuardError, replace_checked
    try:
        # _resolve() gave the file's real path, so the folder needs its real path too (/tmp is a link on a Mac).
        replace_checked(Path(root).resolve(), Path(path), before, after, max_bytes=MAX_FILE_BYTES, mode=mode)
    except FileGuardError as error:
        raise UndoRefused(error.code, str(error), partialWrite=error.partial) from error


@contextmanager
def _serialized(state_root: Path, wait: float | None = None):
    """One undo/redo/restore at a time: a thread lock for this service plus an OS file lock for other processes.
    The OS releases the file lock when its process ends, so holding it proves no operation on this state is writing."""
    wait = LOCK_WAIT_S if wait is None else wait
    if not _LOCK.acquire(timeout=wait):
        raise UndoRefused("busy", "Another undo or redo is running. Try again in a moment.")
    handle = None
    try:
        handle = open(_receipts(state_root) / ".lock", "a+b")
        deadline = time.time() + wait
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > deadline:
                    raise UndoRefused("busy", "Another undo or redo is running. Try again in a moment.") from None
                time.sleep(0.05)
        yield
    finally:
        if handle is not None:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            handle.close()
        _LOCK.release()


def _mode_now(path: Path) -> int | None:
    """Who may read, write and run this file. Windows keeps that with the folder, where it stays."""
    try:
        return None if os.name == "nt" else _permissions(path.stat().st_mode & 0o777)
    except OSError:
        return None


def _mode_in_git(root: str, label: str) -> int | None:
    """For a file that is put back without recorded permissions (Codex writes none down): whether Git knows it as one that
    can be run. Never open to more people than its folder is."""
    if os.name == "nt":
        return None
    from . import git_look
    try:
        for asked in (("ls-files", "--stage", "-z", "--", ":(literal)" + label), ("ls-tree", "-z", "HEAD", "--", label)):
            found = git_look.run(root, *asked, capture_output=True, timeout=10)
            if found.returncode == 0 and found.stdout:
                return 0o755 & ((Path(root) / label).parent.stat().st_mode | 0o700) if found.stdout.startswith(b"100755 ") else None
    except Exception:  # noqa: BLE001 - no Git, or it takes too long: the text comes back all the same
        pass
    return None


def _guarded_folder(act: str, root: str, label: str) -> bool:
    from . import undo_file_guard as guard
    base = Path(root).resolve()
    try:
        return getattr(guard, act)(base, base / label)
    except guard.FileGuardError as error:
        raise UndoRefused(error.code, str(error)) from error


def _commit(state_root: Path, root: str, rows: list[dict[str, Any]], meta: dict[str, Any], *,
            makes: list[str] = (), drops: list[str] = ()) -> dict[str, Any]:
    """Write planned contents, one file at a time. Row: path (resolved when planned), label, before (exact preimage
    bytes, None = absent), after (bytes, None = remove), changes, mode (the permissions of a file that is made again, when
    they are known), remode (a file that is there gets them too). Call only inside _serialized().

    Re-resolve inside ``root`` and compare its bytes, then compare/write through the same native guarded handle.
    Folder/file handles protect the write interval from redirection and competing opens; links, missing parents,
    busy files and unsupported hosts refuse. Rollback uses the same protection and puts back only files still
    exactly as this operation wrote them. Partial write/restore failures retain recovery-needed receipts.
    ``makes``: folders inside ``root`` to make first where they are missing, the outermost first; the ones really made are
    in the receipt. ``drops``: folders to take away at the end, each only when it is empty."""
    receipt_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    folder = _receipts(state_root) / receipt_id
    folder.mkdir()
    files = []
    for index, row in enumerate(rows):
        saved = None
        if row["before"] is not None:
            saved = f"{index}.before"
            _atomic(folder / saved, row["before"])
        files.append({"path": row["path"], "label": row["label"], "saved": saved,
                      "beforeSha": _sha(row["before"]) if row["before"] is not None else None,
                      "afterSha": _sha(row["after"]) if row["after"] is not None else None, "changes": row.get("changes", []),
                      **({"mode": mode} if (mode := _mode_now(Path(row["path"])) if row["before"] is not None else None) else {}),
                      **({"remode": True} if row.get("remode") else {})})
    receipt = {"schema": RECEIPT_SCHEMA, "id": receipt_id, **meta, "cwd": str(Path(root).resolve()),
               "at": datetime.now().astimezone().isoformat(timespec="seconds"), "state": "writing", "files": files,
               **({"drops": list(drops)} if drops else {})}

    def save():
        _atomic(folder / "receipt.json", json.dumps(receipt, indent=1).encode())
    save()
    written: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
    stop: Exception | None = None
    made: list[str] = []
    try:
        for label in makes:
            receipt["made"] = [*made, label]  # written down first: a stop right after it still knows whose folder it is
            save()
            if _guarded_folder("make_folder", root, label):
                made.append(label)
    except (UndoRefused, OSError) as exc:
        stop = exc
    if makes:
        receipt["made"] = made
        save()
    for row, entry in zip(rows, files) if stop is None else ():
        try:
            fresh = _resolve(root, row["label"])
            if str(fresh) != str(Path(row["path"])):
                raise UndoRefused("path_changed", f"{row['label']} now resolves somewhere else (a link or junction changed).")
            if _read(fresh) != row["before"]:
                raise UndoRefused("changed_during_write", f"{row['label']} was edited after the preview.")
            if row["before"] is row["after"] is None and not os.path.lexists(fresh.parent):
                continue  # made and deleted again with its folder: there is nothing to write
            _replace_checked(root, fresh, row["before"], row["after"], row.get("mode") if row["before"] is None or row.get("remode") else None)
            written.append(entry)
        except (UndoRefused, OSError) as exc:
            if isinstance(exc, UndoRefused) and exc.detail.get('partialWrite'):
                partial.append({'path': entry['label'], 'reason': str(exc)})
            stop = exc
            break
    if stop is None:
        for label in sorted(drops, key=lambda label: label.count("/"), reverse=True):
            _guarded_folder("remove_folder", root, label)
        receipt["state"] = "done"
        save()
        from .turn_completion import note_edit
        for entry in written:  # so a chat at work in this folder is not asked to prove what an undo changed
            note_edit("person", entry["path"], entry["afterSha"] or "deleted")
        return receipt
    unrestored = list(partial)
    for entry in reversed(written):
        try:
            target = _resolve(root, entry["label"])
            if str(target) != entry["path"]:
                raise UndoRefused("path_changed", f"{entry['label']} now resolves somewhere else; rollback refused.")
            current = _read(target)
            if (_sha(current) if current is not None else None) != entry["afterSha"]:
                unrestored.append({"path": entry["label"], "reason": "Edited by someone else after this operation wrote it; left as it is."})
                continue
            _replace_checked(root, target, current, (folder / entry['saved']).read_bytes() if entry['saved'] else None,
                             entry.get("mode") if current is None or entry.get("remode") else None)
        except (UndoRefused, OSError) as exc:
            unrestored.append({"path": entry["label"], "reason": f"Could not be put back: {exc}"})
    for label in reversed(made):
        _guarded_folder("remove_folder", root, label)
    code = getattr(stop, "code", "write_failed")
    receipt.update(state="recovery-needed" if unrestored else "rolled-back", error=str(stop), stoppedAt=code,
                   unrestored=unrestored, writtenBeforeStop=[e["label"] for e in written])
    save()
    if unrestored:
        raise UndoRefused("recovery_needed", f"Stopped part way: {stop} Some files could not be put back because they "
                          f"were edited meanwhile; their earlier bytes are kept in undo record {receipt_id}.",
                          receipt=receipt_id, unrestored=unrestored)
    raise UndoRefused(code, f"{stop} Nothing was changed.", receipt=receipt_id)


def write(state_root: Path, session: str, cwd: str, planned: dict[str, Any], *, action: str, selected: list[str],
          redo_of: str | None = None, drops: list[str] = (), commands: int = 0, undone: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """``undone``: for a redo, the rows of the undo's receipt by label; they know the permissions that the undo found."""
    def permissions(e: dict[str, Any]) -> dict[str, Any]:
        row = (undone or {}).get(e["label"]) or {}
        if e["text"] is None:
            return {}
        if e["before"] is None:
            return {"mode": row.get("mode") or e.get("mode") or _mode_in_git(cwd, e["label"])}
        mode = e.get("mode") if undone is None else row.get("mode") if row.get("remode") else None
        return {"mode": mode, "remode": True} if mode and mode != _mode_now(Path(e["path"])) else {}

    rows = [{"path": e["path"], "label": e["label"], "before": e["before"], "changes": e["changes"],
             **permissions(e),
             "after": None if e["text"] is None else _encode(e["text"], e["newline"], e["kind"])}
            for e in planned["_entries"].values() if e["changes"]]  # a file whose every change was left out is not written
    return _commit(Path(state_root), cwd, rows, {"action": action, "session": session, "changes": selected, "redoOf": redo_of,
                                                   **({"commands": commands} if commands else {})},
                   makes=planned.get("folders") or [], drops=drops)


def load_receipt(state_root: Path, receipt_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}", str(receipt_id or "")):
        raise UndoRefused("invalid_receipt", "That undo record id is not valid.")
    path = _receipts(state_root) / receipt_id / "receipt.json"
    if not path.exists():
        raise UndoRefused("receipt_missing", "That undo record was not found.")
    return json.loads(path.read_text(encoding="utf-8"))


def receipts(state_root: Path, limit: int = 20) -> list[dict[str, Any]]:
    rows = []
    for path in sorted(_receipts(state_root).glob("*/receipt.json"), reverse=True)[:limit]:
        try:
            rows.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return rows


RECEIPT_SAVED = re.compile(r"[0-9]+\.before")
SHA = re.compile(r"[0-9a-f]{64}")


def bound_receipt(broker: Any, state_root: Path, receipt_id: str, session: str | None = None) -> dict[str, Any]:
    """A receipt checked against the chat's CURRENT folder before any saved path is opened: well formed, the same
    chat, the same folder, and every file still resolving (links followed) to the same place inside it."""
    receipt = load_receipt(Path(state_root), receipt_id)
    rows = receipt.get("files")
    well_formed = (isinstance(receipt.get("session"), str) and isinstance(receipt.get("cwd"), str)
                   and isinstance(rows, list) and bool(rows)
                   and all(isinstance(r, dict) and isinstance(r.get("path"), str) and isinstance(r.get("label"), str)
                           and (r.get("saved") is None or isinstance(r["saved"], str) and RECEIPT_SAVED.fullmatch(r["saved"]))
                           and all(r.get(k) is None or isinstance(r[k], str) and SHA.fullmatch(r[k]) for k in ("beforeSha", "afterSha"))
                           and (r.get("mode") is None or _permissions(r["mode"]) is not None)
                           for r in rows)
                   and all(isinstance(receipt.get(key, []), list) and all(isinstance(one, str) for one in receipt.get(key, []))
                           for key in ("made", "drops")))
    if not well_formed:
        raise UndoRefused("invalid_receipt", "That undo record is damaged, so nothing was done.")
    if session is not None and session != receipt["session"]:
        raise UndoRefused("wrong_chat", "That undo record belongs to another chat.")
    current = broker.session_cwd(receipt["session"])
    try:
        same = bool(current) and Path(current).resolve() == Path(receipt["cwd"]).resolve() and Path(current).is_dir()
    except OSError:
        same = False
    if not same:
        raise UndoRefused("project_changed", "This chat's project folder changed or is gone since the undo, so nothing was done.")
    for row in rows:
        if str(_resolve(current, row["label"])) != row["path"]:
            raise UndoRefused("path_changed", f"{row['label']} no longer resolves to the same file, so nothing was done.")
    for label in (*receipt.get("made", ()), *receipt.get("drops", ())):
        if label != Path(label).as_posix() or _resolve(current, label) != Path(current).resolve() / label:
            raise UndoRefused("path_changed", f"{label} no longer resolves to the same folder, so nothing was done.")
    return {**receipt, "cwd": current}


def restore_saved(state_root: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    """Put back the bytes saved before an undo, only for files still exactly as the undo left them. Takes a receipt
    from bound_receipt(); call inside _serialized(). It goes through _commit, so the restore is itself recoverable."""
    rows, conflicts = [], []
    for row in receipt["files"]:
        current = _read(Path(row["path"]))
        if (_sha(current) if current is not None else None) != row["afterSha"]:
            conflicts.append({"path": row["label"], "reason": "Edited after the undo; restoring would overwrite that."})
            continue
        rows.append({"path": row["path"], "label": row["label"], "before": current, "changes": row.get("changes") or [],
                     "after": saved_bytes(state_root, receipt, row), "mode": row.get("mode"), "remode": row.get("remode")})
    if conflicts:
        raise UndoRefused("conflict", "Some files changed after the undo.", conflicts=conflicts)
    done = _commit(Path(state_root), receipt["cwd"], rows, {"action": "restore", "session": receipt["session"],
                                                             "changes": receipt.get("changes") or [], "redoOf": receipt["id"]},
                   drops=receipt.get("made") or [])
    return {"ok": True, "restored": [row["label"] for row in receipt["files"]], "receipt": done}


# --------------------------------------------------------------------------- recovery of an unfinished operation
# A crash or a stop part way leaves a receipt "writing" or "recovery-needed" with every file's earlier bytes saved.
# Nothing is put back on its own: the owner previews current vs saved per file, then restores the files they choose.
# The restore is itself an operation with its own receipt, so it can be reviewed and reversed the same way.


def host_supported() -> bool:
    from .undo_file_guard import supported
    return supported()


def saved_bytes(state_root: Path, receipt: dict[str, Any], row: dict[str, Any]) -> bytes | None:
    """A file's saved earlier bytes, only from a plain file directly inside this receipt's own folder in the store
    (no link or junction on the way) whose hash matches the receipt. None = the file did not exist before."""
    if row.get("saved") is None:
        if row.get("beforeSha") is not None:
            raise UndoRefused("saved_damaged", f"The saved copy of {row.get('label')} is missing from its undo record.")
        return None
    import stat
    store = _receipts(Path(state_root))
    folder = store / str(receipt["id"])
    path = folder / str(row["saved"])
    try:
        infos = [os.lstat(store), os.lstat(folder), os.lstat(path)]
    except OSError:
        raise UndoRefused("saved_damaged", f"The saved copy of {row.get('label')} is missing from its undo record.") from None
    linked = any(stat.S_ISLNK(i.st_mode) or getattr(i, "st_file_attributes", 0) & 0x400 for i in infos)  # 0x400: reparse point
    if linked or not stat.S_ISREG(infos[2].st_mode) or path.resolve().parent != store.resolve() / str(receipt["id"]):
        raise UndoRefused("saved_untrusted", f"The saved copy of {row.get('label')} is not a plain file inside its undo record.")
    if infos[2].st_size > MAX_FILE_BYTES:
        raise UndoRefused("too_large", f"The saved copy of {row.get('label')} is too large.")
    data = path.read_bytes()
    if _sha(data) != row.get("beforeSha"):
        raise UndoRefused("saved_damaged", f"The saved copy of {row.get('label')} does not match its undo record.")
    return data


def recovery_kind(receipt: dict[str, Any]) -> str | None:
    if receipt.get("state") in {"writing", "recovery-needed"}:
        return receipt["state"]
    if receipt.get("action") == "recover" and receipt.get("state") == "done":
        return "reverse-recovery"  # a restore, reversed the same way
    return None


def _recovery_rows(state_root: Path, receipt: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for row in receipt["files"]:
        current = _read(Path(row["path"]))
        found = _sha(current) if current is not None else None
        saved = saved_bytes(state_root, receipt, row)
        status = "same" if found == row["beforeSha"] else "written" if found == row["afterSha"] else "different"
        rows.append({**row, "current": current, "savedBytes": saved, "status": status})
    return rows


def _recovery_token(receipt_id: str, rows: list[dict[str, Any]]) -> str:
    return _sha(json.dumps([receipt_id] + [[r["label"], _sha(r["current"]) if r["current"] is not None else None]
                                           for r in rows]).encode())


def _text(data: bytes | None) -> str:
    return "" if data is None else text_encoding.shown(data)


RECOVERY_STATUS = {
    "same": "Already as it was before. Nothing to put back.",
    "written": "Exactly as the unfinished operation wrote it. Restoring puts back the saved earlier copy.",
    "different": ("Different from the saved earlier copy and from what the operation meant to write: it was edited "
                  "afterwards, or the write was cut off part way. Restoring replaces what is there now with the saved "
                  "earlier copy (what is there now is saved first, so the restore can be reversed)."),
}


def _bound_recoverable(broker: Any, state_root: Path, receipt_id: str, session: str) -> tuple[dict[str, Any], str]:
    if not session:
        raise UndoRefused("invalid_request", "Say which chat this undo record belongs to.")
    receipt = bound_receipt(broker, state_root, receipt_id, session)
    kind = recovery_kind(receipt)
    if not kind:
        raise UndoRefused("not_recoverable", "This undo record finished, so there is nothing to recover. Use Redo instead.")
    return receipt, kind


def recovery_preview(broker: Any, state_root: Path, receipt_id: str, session: str) -> dict[str, Any]:
    """Read only. Taken under the undo lock, so a receipt still being written by a running operation is reported as
    running, not as interrupted, however old it is."""
    if not enabled():
        raise UndoRefused("off", "Undo is switched off (NEYVIA_CHANGE_UNDO=0).")
    import difflib
    try:
        with _serialized(Path(state_root), wait=0.5):
            receipt, kind = _bound_recoverable(broker, Path(state_root), receipt_id, session)
            rows = _recovery_rows(Path(state_root), receipt)
    except UndoRefused as exc:
        if exc.code != "busy":
            raise
        return {"ok": False, "running": True, "receipt": receipt_id,
                "message": "An undo or redo is writing files right now. Look again when it has finished."}
    files = []
    for row in rows:
        diff = "".join(difflib.unified_diff(_text(row["current"]).splitlines(True), _text(row["savedBytes"]).splitlines(True),
                                            fromfile="now/" + row["label"], tofile="saved earlier/" + row["label"]))
        files.append({"path": row["label"], "status": row["status"], "note": RECOVERY_STATUS[row["status"]],
                      "exists": row["current"] is not None, "savedExists": row["savedBytes"] is not None,
                      "suggested": row["status"] == "written", "diff": diff[:20000]})
    open_rows = [f for f in files if f["status"] != "same"]
    return {"ok": bool(open_rows), "receipt": receipt["id"], "kind": kind, "action": receipt.get("action"),
            "session": receipt["session"], "at": receipt.get("at"), "stoppedAt": receipt.get("stoppedAt"),
            "error": receipt.get("error"), "recoveredBy": receipt.get("recoveredBy") or [],
            "token": _recovery_token(receipt["id"], rows), "files": files, "hostSupported": host_supported(),
            **({} if open_rows else {"message": "Every file is already as it was before; nothing to recover."})}


def recover(broker: Any, state_root: Path, receipt_id: str, session: str, *, token: str, files: list[str]) -> dict[str, Any]:
    """The owner's explicit restore of chosen files to their saved earlier bytes, after a recovery preview. Refused if
    any file of the record changed after that preview. Written through the guarded _commit, so it has its own receipt."""
    if not enabled():
        raise UndoRefused("off", "Undo is switched off (NEYVIA_CHANGE_UNDO=0).")
    if not host_supported():
        raise UndoRefused("unsupported_host", "Safe restore is not available on this computer yet; nothing was changed.")
    chosen = {str(f) for f in files or []}
    with _serialized(Path(state_root)):
        receipt, kind = _bound_recoverable(broker, Path(state_root), receipt_id, session)
        rows = _recovery_rows(Path(state_root), receipt)
        if _recovery_token(receipt["id"], rows) != token:
            raise UndoRefused("changed_since_preview", "Files changed after the recovery preview. Look at it again.")
        open_labels = {r["label"] for r in rows if r["status"] != "same"}
        if not chosen or not chosen <= open_labels:
            raise UndoRefused("invalid_request", "Choose files from the recovery preview that still differ.")
        done = _commit(Path(state_root), receipt["cwd"],
                       [{"path": r["path"], "label": r["label"], "before": r["current"], "after": r["savedBytes"], "mode": r.get("mode"), "remode": r.get("remode"),
                         "changes": r.get("changes") or []} for r in rows if r["label"] in chosen],
                       {"action": "recover", "session": receipt["session"], "changes": receipt.get("changes") or [],
                        "redoOf": None, "recovers": receipt["id"], "recoveryKind": kind},
                       makes=[label for label in sorted(receipt.get("drops") or [], key=lambda label: label.count("/"))
                              if any(r["savedBytes"] is not None and r["label"] in chosen and r["label"].startswith(label + "/") for r in rows)],
                       drops=receipt.get("made") or [])
        stored = load_receipt(Path(state_root), receipt["id"])
        stored["recoveredBy"] = [*(stored.get("recoveredBy") or []), {"id": done["id"], "files": sorted(chosen)}]
        _atomic(_receipts(Path(state_root)) / receipt["id"] / "receipt.json", json.dumps(stored, indent=1).encode())
    return {"ok": True, "receipt": done, "restored": sorted(chosen), "left": sorted(open_labels - chosen)}


def undo_states(state_root: Path, limit: int = 10) -> list[dict[str, Any]]:
    """Recent undo records with a plain state. A record still "writing" is "running" while an operation holds the undo
    lock and "interrupted" only when none does (the lock ends with its process), never judged by age."""
    rows = receipts(Path(state_root), limit)
    running = False
    if any(r.get("state") == "writing" for r in rows):
        try:
            with _serialized(Path(state_root), wait=0.2):
                pass
        except UndoRefused:
            running = True
    out = []
    for r in rows:
        state = r.get("state")
        shown = ("running" if running else "interrupted") if state == "writing" else state
        out.append({**{k: r.get(k) for k in ("id", "action", "session", "changes", "at", "redoneBy", "recovers", "stoppedAt")},
                    "state": shown, "recorded": state, "files": [f.get("label") for f in r.get("files") or [] if isinstance(f, dict)],
                    "unrestored": r.get("unrestored") or [], "recoveredBy": r.get("recoveredBy") or [],
                    "recoverable": bool(recovery_kind(r)) and shown != "running"})
    return out

# --------------------------------------------------------------------------- selection over a chat


def session_items(broker: Any, session: str, *, since: float | None = None, pages: int = 10) -> list[dict[str, Any]]:
    """A chat's items, newest pages first, until older than ``since`` (or ``pages`` pages)."""
    items: list[dict[str, Any]] = []
    before = None
    for _ in range(pages):
        page = broker.read(session, before_seq=before, recent=before is None, limit=200)
        rows = page.get("items") or []
        items = rows + items
        if not page.get("has_earlier") or not rows:
            break
        oldest = min((_stamp(r.get("at")) or 0) for r in rows)
        if since is not None and oldest and oldest < since:
            break
        before = min(int(r.get("seq") or 0) for r in rows)
    seen, unique = set(), []
    for row in items:
        key = row.get("id")
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
    return unique


def recorded_items(broker: Any, session: str, since: float | None = None) -> list[dict[str, Any]]:
    """The file changes a chat of Neyvia's own agent wrote down beside its turns (chat_changes); other chats have none."""
    read = getattr(broker, "recorded_changes", None)
    return read(session, since) if read else []


def chat_changes(broker: Any, session: str, **how: Any) -> list[Change]:
    return _with_items(broker, session, **how)[0]


def _with_items(broker: Any, session: str, **how: Any) -> tuple[list[Change], list[dict[str, Any]]]:
    items = session_items(broker, session, **how)
    return changes_from_items(session, items) + changes_from_items(session, recorded_items(broker, session, how.get("since"))), items


# Claude Code, Codex and OpenCode write down what their file tools changed, but not what their commands changed. Only a chat
# of Neyvia's own agent has that too (recorded_items). So a list or an undo of another app's chat says which part is missing.

_NOT_COMMANDS = {"BashOutput", "KillShell"}  # they look at, or end, a command that was counted when it began
NAMED_BEFORE = "An earlier command of this chat may have removed a file of this name, so what it held before may not be recorded. The file " \
               "stays. If the chat really made it, undo this change by itself."
# Output that is thrown away changes no file.
_QUIET = re.compile(r"(?:\d|&|\*)?>{1,2}\s*(?:&\d|/dev/null|\$null|nul)(?![\w./\\-])", re.I)
# Beside turn_completion.LOOKS: steps that go somewhere or only show something.
_SHOWS = re.compile(r"\s*(?:#[^\n]*|(?:cd|pushd|popd|chdir|Set-Location|Push-Location|Pop-Location|which|type|file|du|test|\[|echo|printf|true"
                    r"|Test-Path|Select-String|Get-Item|Get-Location|Resolve-Path|Select-Object|Sort-Object|Measure-Object|rg(?!.*--pre)"
                    r"|git\s+(?:ls-files|rev-parse|blame|grep|describe)|find(?!.*\s-(?:delete|exec|ok|fprint|fls)))(?![\w-])[^;&|<>`$(){}\n]*)", re.I)
_AT = r"(?:^|[({`!\\]|(?<!\S)(?:then|do|else|sudo|doas|env|command|time|nohup|xargs|-exec(?:dir)?|-ok|(?:-\w*c|/c|-Command)\s+[\"']?)(?!\w))"  # where a program's name stands
_REMOVES = re.compile(_AT + r"\s*(?:-\S+\s+|\w+=\S*\s+)*(?:[^\s\"']*[/\\])?(?:(?:npx\s+)?rimraf|rm|mv|rmdir|unlink|trash|git\s+(?:-C\s+\S+\s+)?(?:rm|mv|clean)"
                      r"|Remove-Item|Move-Item|Rename-Item|ri|mi|del|erase|rd|move|ren)(?![\w.-])|\brmtree\(|\brm(?:dir)?Sync\(", re.I)
_REMOVED_AT_ALL = re.compile(r"(?<![\w.-])(?:rm|mv|rmdir|unlink|trash|git\s+clean|Remove-Item|Move-Item|Rename-Item|ri|mi|del|erase|rd|move|ren)(?![\w-])"
                             r"|-delete\b|remove|unlink|rename|rmtree|rimraf|rm(?:dir)?Sync", re.I)
_TO_LAST = re.compile(r"(?<![\w.-])(?:mv|move|mi|ren|Move-Item|Rename-Item)(?![\w-])", re.I)  # its last word is where the file goes
_PIPED = re.compile(r"\|\s*(?:(?:sudo\s+)?xargs(?=[^|;&\n]*[\s\"'/](?:rm|mv|rmdir|unlink|trash|git)\b)|while|rm|del|ri|Remove-Item|mv|mi|Move-Item|(?:ForEach-Object|foreach|%)\s*\{)(?![\w-])", re.I)
_FIND = re.compile(r"\s*(?:sudo\s+)?find\s+((?:-[HLP]\s+)*)(.*)", re.S)
_GOES_TO = re.compile(r"(?:^|[;&|\n({]|\b(?:then|do)\b)\s*(?:cd|pushd|chdir|sl|Set-Location|Push-Location|git\s+-C)\s+(?:/d\s+|--\s+|-(?:Literal)?Path\s+)?"
                      r"(?:\"([^\"\n]+)\"|'([^'\n]+)'|([^\s;&|)]+))", re.I)
_HERE = re.compile(r"\$\{?PWD\}?|\$\(pwd\)|`pwd`|%cd%", re.I)
_BRACES = re.compile(r"(?<![^\s\"'`;|&()<>{}])([^\s\"'`;|&()<>{}]*)\{([^\s\"'{}]*)\}([^\s\"'`;|&()<>{}]*)")
_ESCAPED = re.compile(r"(?<!\S)(?:[^\s\"'\\;|&]|\\[ ()&'\[\]])*\\[ ()&'\[\]](?:[^\s\"'\\;|&]|\\[ ()&'\[\]])*")
_CODE = re.compile(r"\s(?:-\w*[ce]|-Command|--eval|--print)\s+$", re.I)  # what follows is code, not the program's own file


def _only_looks(text: str) -> bool:
    """Whether every step of this command only goes somewhere or shows something. Anything unclear is no."""
    from .chat_changes import _PARTS
    from .turn_completion import LOOKS
    text = _QUIET.sub(" ", text)
    if not re.search(r"\\[\"']|`", text):  # else a quote may not end where it seems to
        text = re.sub(r"\bsed\s+-n\s+([\"']?)\d+(?:,\d+)?p\1(?!\S)", "cat", text)
        text = re.sub(r"\"[^\"$\n]*\"|'[^'\n]*'", "x", text)
    return bool(text.strip()) and all(not step.strip() or LOOKS.fullmatch(step) or _SHOWS.fullmatch(step) for step in _PARTS.split(text))


def _command(item: dict[str, Any]) -> str | None:
    """The command that a chat's item ran, or None when it ran none, was declined, or only looked at something."""
    from .turn_completion import _inner
    data = item.get("data") or {}
    if item.get("kind") != "tool" or data.get("category") != "command" or data.get("declined") or data.get("onlyLooks") \
            or data.get("name") in _NOT_COMMANDS:
        return None
    text = data.get("command") or (_args(item) or {}).get("command") or data.get("input") or data.get("title") or ""
    text = str(_inner(text) or text) if isinstance(text, str) else str(text)
    return None if _only_looks(text) else text


def commands_run(broker: Any, session: str, items: list[dict[str, Any]], since: float) -> int:
    """How many commands since then may have changed files that nothing here knows of; 0 for a chat of Neyvia's own agent."""
    own = getattr(broker, "_own_chat", None)
    if own and own(session):
        return 0
    count = 0
    for item in items:
        if (at := _stamp(item.get("at"))) and _command(item) is not None:
            took = (item.get("data") or {}).get("durationMs")
            count += at + (took / 1000 if isinstance(took, (int, float)) else 0) >= since
    return count


def _commands_note(count: int, alone: bool = False) -> dict[str, Any]:
    if not count:
        return {}
    ran = f"{count} command{'' if count == 1 else 's'}"
    note = f"No file edits of this chat are recorded for that time, but it ran {ran}. Files that a command changed or deleted are not " \
        "recorded, so they cannot be listed or put back here." if alone else \
        f"This chat also ran {ran}. Files that a command changed or deleted are not recorded, so they are not listed and do not come back."
    return {"commands": count, "commandsNote": note}


def _named_before(cwd: str | None, items: list[dict[str, Any]], changes: list[Change]) -> set[str]:
    """The files made by the chat whose name stood in a command after the last recorded change there: it may have removed or
    moved away an earlier file of that name, and then the new one is all that is left. A guess by the names alone."""
    from .chat_changes import _PARTS, _STARTED, _key, _words
    made = [change for change in changes if change.kind == "create" and change.undoable]
    if not cwd or not made:
        return set()
    bases = [(base, _key(base).replace("\\", "/").rstrip("/")) for base in dict.fromkeys([os.path.normpath(cwd), str(Path(cwd).resolve())])]
    wanted = {_key(one) for change in made for one in re.split(r"[\\/]", change.path)}

    def parts(name: str, folder: str) -> tuple[str, ...] | None:
        """The folders and the name inside the project, () for the project itself, or None for a place outside it."""
        if os.name == "nt":
            name = re.sub(r"^/([A-Za-z])/", r"\1:/", name)  # as Git Bash writes a drive
        whole = _key(os.path.normpath(os.path.join(folder, name))).replace("\\", "/")
        for _, base in bases:
            if whole == base:
                return ()
            if whole.startswith(base + "/"):
                return tuple(whole[len(base) + 1:].split("/"))
        return None

    def matters(word: str) -> bool:
        last = _key(re.split(r"[\\/]", word.rstrip("\\/"))[-1])
        return last in wanted or last in {"", ".", ".."} or "*" in last or "?" in last

    def lost(file: tuple[str, ...]) -> bool:
        return file in named or any(named.get(file[:at]) for at in range(len(file))) \
            or any((len(name) == len(file) or whole and len(name) < len(file)) and all(map(fnmatchcase, file, name)) for name, whole in globs) \
            or any(file[:len(folder)] == folder and any(fnmatchcase(one, sign) for one in file[len(folder):]) for folder, sign in deep)

    by_item: dict[str, list[Change]] = {}
    for change in changes:
        by_item.setdefault(change.id.split("#")[0], []).append(change)
    folders = [bases[0][0]]
    named: dict[tuple[str, ...], bool] = {}  # a place -> whether a folder there went with all its files
    globs: dict[tuple[tuple[str, ...], bool], None] = {}
    deep: dict[tuple[tuple[str, ...], str], None] = {}  # (a folder, what the names under it look like)
    held: set[str] = set()
    for item in sorted(items, key=lambda row: row.get("seq") or 0):
        for change in by_item.get(str(item.get("id") or ""), ()):
            file = parts(change.path, bases[0][0])
            if file is None:
                continue
            if change.kind == "create" and lost(file):
                held.add(change.id)
            named.pop(file, None)
        if not (text := _command(item)):
            continue
        text = _ESCAPED.sub(lambda match: '"' + re.sub(r"\\(.)", r"\1", match[0]) + '"', _HERE.sub(".", _QUIET.sub(" ", text[:40_000])))
        text = re.sub(r"(?<![\w/])~(?=/)|\$\{?HOME\}?|%USERPROFILE%", lambda _: os.path.expanduser("~"), text)
        for _ in range(3):
            text = _BRACES.sub(lambda match: " ".join(match[1] + one + match[3] for one in match[2].split(",")[:50])
                              if "," in match[2] else match[0], text)
        went: list[str] = []
        for at, folder in enumerate([(item.get("data") or {}).get("cwd"), *(next(p for p in found.groups() if p) for found in _GOES_TO.finditer(text))]):
            if isinstance(folder, str) and folder:
                there = list(dict.fromkeys(os.path.normpath(os.path.join(base, folder)) for base in [*folders[-3:], *went[-3:]]))
                folders += [place for place in there if place not in folders]
                went += there if at else []
        places = folders[:1] + folders[1:][-6:]
        everywhere = list(dict.fromkeys(went))[-6:] or places  # "*" and "." mean the folder that this command went to
        removed = bool(_REMOVED_AT_ALL.search(text))
        piped = removed and bool(_PIPED.search(text))  # what a step only lists goes to the one that removes it
        for piece in _PARTS.split(text)[:400]:
            goes = piped or bool(_REMOVES.search(piece)) and not re.search(r"\s--(?:cached|dry-run)\b", piece)
            if not goes and _only_looks(piece):
                continue
            if (find := _FIND.match(piece)) and (goes or re.search(r"\s-delete\b", piece)):
                starts = list(_words(re.split(r"(?:^|\s)[-!(\\]", find[2], maxsplit=1)[0])) or ["."]
                signs = re.findall(r"(?:(!|-not)\s+)?-i?name\s+(\"[^\"]*\"|'[^']*'|\S+)", find[2])
                for place in {place for folder in everywhere for start in starts if (place := parts(start, folder)) is not None}:
                    if signs and not any(no for no, _ in signs):
                        deep.update(dict.fromkeys((place, _key(sign.strip("\"'").replace("\\", ""))) for _, sign in signs))
                    else:
                        named[place] = True
                continue
            words = list(_words(_STARTED.sub(lambda match: match[0] if _CODE.search(match[1]) else match[1], piece)))
            last = words[-1] if goes and words and _TO_LAST.search(piece) else None
            if goes and (clean := re.search(r"\bgit\s+(?:-C\s+\S+\s+)?clean\b(.*)", piece, re.S)):
                if not re.search(r"\s-\w*f|\s--force", clean[1]) or re.search(r"\s-\w*n", clean[1]):
                    continue
                words = [word for word in _words(clean[1]) if word[0] != "-"] or ["."]
            for word in dict.fromkeys(filter(matters, words)):
                whole = goes and word != last
                for folder in places if re.search(r"\w", word) and not re.search(r"[*?]", word) else everywhere:
                    if (name := parts(word, folder)) is None:
                        continue
                    if not any(sign in one for one in name for sign in "*?"):
                        named[name] = whole or named.get(name, False)
                    elif removed and "**" in name:
                        deep[(name[:name.index("**")], name[-1])] = None
                    elif removed:
                        globs[(name, whole)] = None
    return held


def undone_ids(state_root: Path | None, session: str) -> set[str]:
    """Changes of this chat that a finished undo already reversed and no redo put back. "Undo last N minutes" leaves
    them out: before (2 Nov) undoing one change and then the last 10 minutes refused, calling Neyvia's own undo
    'someone edited these lines after the agent did'."""
    if state_root is None:
        return set()
    gone: set[str] = set()
    for row in receipts(Path(state_root), 200):
        if row.get("action") == "undo" and row.get("state") == "done" and row.get("session") == session and not row.get("redoneBy"):
            gone.update(str(c) for c in row.get("changes") or [])
    return gone


def select(changes: list[Change], *, ids: list[str] | None = None, minutes: float | None = None,
           now: float | None = None, undone: set[str] | None = None) -> list[Change]:
    if ids:
        wanted = set(ids)
        chosen = [c for c in changes if c.id in wanted]
        missing = wanted - {c.id for c in chosen}
        if missing:
            raise UndoRefused("unknown_change", "Some changes were not found in this chat.", missing=sorted(missing))
        return chosen
    if minutes:
        cutoff = (now or time.time()) - float(minutes) * 60
        return [c for c in changes if (_stamp(c.at) or 0) >= cutoff and c.id not in (undone or ())]
    raise UndoRefused("invalid_request", "Choose changes or a number of minutes.")


def _public_plan(planned: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in planned.items() if not k.startswith("_")}


def _left_note(planned: dict[str, Any], what: str) -> dict[str, Any]:
    """What an undo of the last minutes did or will do, and exactly what it leaves as it is."""
    left = planned["refused"]
    if not (planned["ok"] and left):
        return {}
    files = list(dict.fromkeys(row["path"] for row in left))
    names = ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
    done = sum(len(entry["changes"]) for entry in planned["_entries"].values())
    return {"partial": True, "message": f"{done} {'change' if done == 1 else 'changes'} {what}. {len(left)} "
            f"{'stays as it is' if len(left) == 1 else 'stay as they are'}: {names}."}


def preview(broker: Any, session: str, *, ids=None, minutes=None, state_root: Path | None = None) -> dict[str, Any]:
    if not enabled():
        raise UndoRefused("off", "Undo is switched off (NEYVIA_CHANGE_UNDO=0).")
    cutoff = time.time() - float(minutes) * 60 - 60 if minutes else None
    changes, items = _with_items(broker, session, since=cutoff)
    ran = commands_run(broker, session, items, cutoff + 60) if cutoff else 0
    selected = select(changes, ids=ids, minutes=minutes, undone=undone_ids(state_root, session) if minutes else None)
    if not selected:
        unknown, note = getattr(broker, "changes_not_recorded", None), _commands_note(ran, alone=True)
        return {"ok": False, "files": [], "refused": [], "token": None, "empty": True,
                "message": unknown and unknown(session) or note.get("commandsNote") or "This agent changed no files in that time.", **note}
    cwd = broker.session_cwd(session)
    planned = plan(cwd, selected, partial=not ids, named=_named_before(cwd, items, changes))
    return {**_public_plan(planned), **_left_note(planned, "can be undone"), **_commands_note(ran), "session": session,
            "selected": [{**c.public(), "path": shown(cwd, c)} for c in selected]}


def undo(broker: Any, state_root: Path, session: str, *, token: str, ids=None, minutes=None) -> dict[str, Any]:
    if not enabled():
        raise UndoRefused("off", "Undo is switched off (NEYVIA_CHANGE_UNDO=0).")
    cutoff = time.time() - float(minutes) * 60 - 60 if minutes else None
    changes, items = _with_items(broker, session, since=cutoff)
    ran = commands_run(broker, session, items, cutoff + 60) if cutoff else 0
    selected = select(changes, ids=ids, minutes=minutes, undone=undone_ids(state_root, session) if minutes else None)
    cwd = broker.session_cwd(session)
    with _serialized(Path(state_root)):
        planned = plan(cwd, selected, partial=not ids, named=_named_before(cwd, items, changes))
        if planned["token"] != token:
            raise UndoRefused("changed_since_preview", "Files changed after the preview. Look at the preview again.")
        if not planned["ok"]:
            raise UndoRefused("conflict", "Some changes cannot be undone safely, so nothing was changed.",
                              refused=planned["refused"])
        left = {row["change"] for row in planned["refused"]}  # not in the record, so that Redo and the next undo know
        receipt = write(Path(state_root), session, str(cwd), planned, action="undo", selected=[c.id for c in selected if c.id not in left],
                        commands=ran)
    return {"ok": True, "receipt": receipt, "files": [f for f in planned["files"] if f["changes"]], "refused": planned["refused"],
            **_left_note(planned, "undone"), **_commands_note(ran)}


def redo(broker: Any, state_root: Path, receipt_id: str, session: str | None = None) -> dict[str, Any]:
    """Re-apply what an undo reversed: same edits, forward, strict; falls back to the saved bytes only for untouched
    files. Bound to the chat's current folder (bound_receipt) and serialized with every other undo/redo/restore."""
    if not enabled():
        raise UndoRefused("off", "Undo is switched off (NEYVIA_CHANGE_UNDO=0).")
    with _serialized(Path(state_root)):
        receipt = bound_receipt(broker, Path(state_root), receipt_id, session)
        if receipt.get("action") != "undo" or receipt.get("state") != "done":
            raise UndoRefused("not_redoable", "Only a finished undo can be redone.")
        if receipt.get("redoneBy"):
            raise UndoRefused("already_redone", "This undo was already redone.")
        chat = receipt["session"]
        changes = chat_changes(broker, chat, pages=20)
        selected = select(changes, ids=[str(c) for c in receipt.get("changes") or []])
        planned = plan(receipt["cwd"], selected, reverse=False)
        if planned["ok"]:
            done = write(Path(state_root), chat, receipt["cwd"], planned, action="redo",
                         selected=[c.id for c in selected], redo_of=receipt["id"], drops=receipt.get("made") or [],
                         undone={row["label"]: row for row in receipt["files"]})
            how = "re-applied"
        else:
            done = restore_saved(Path(state_root), receipt)["receipt"]
            how = "restored"
        stored = load_receipt(Path(state_root), receipt["id"])
        stored["redoneBy"] = done["id"]
        _atomic(_receipts(Path(state_root)) / receipt["id"] / "receipt.json", json.dumps(stored, indent=1).encode())
    ran = receipt.get("commands")
    return {"ok": True, "how": how, "receipt": done, **({"commands": ran, "commandsNote": f"What the {ran} commands of this chat changed in that time "
            "was not taken back, so it is as they left it." if ran > 1 else "What the command of this chat changed in that time was not taken "
            "back, so it is as it left it."} if type(ran) is int and ran > 0 else {})}


# --------------------------------------------------------------------------- today


def local_midnight(now: float | None = None) -> datetime:
    # Local time without an offset, converted last: on the day the clocks change, midnight had the other offset.
    current = datetime.fromtimestamp(now or time.time())
    return current.replace(hour=0, minute=0, second=0, microsecond=0, fold=0).astimezone()


def active_seconds(items: list[dict[str, Any]], since: float, gap: float = 300) -> int:
    """Time inside the turns: from each message to the last step before the next one, and nothing between turns.
    A stretch over ``gap`` seconds without a step counts while something ran in it (a long test, a long thought): an
    agent that a timer wakes hours after its answer did not work in between."""
    steps = sorted(((at, item) for at, item in ((_stamp(i.get("at")), i) for i in items) if at and at >= since), key=lambda row: row[0])
    total = busy = 0.0
    for (start, step), (end, after) in zip(steps, steps[1:]):
        took = (step.get("data") or {}).get("durationMs") if step.get("kind") == "tool" else None
        if isinstance(took, (int, float)) and not isinstance(took, bool):
            busy = max(busy, start + took / 1000)
        elif step.get("kind") in {"user", "reasoning", "tool"}:
            busy = max(busy, end)
        if after.get("kind") == "user":
            busy = 0.0
            continue
        total += end - start if end - start <= gap else max(0.0, min(end, busy) - start)
    return int(total)


def limits_today(state_root: Path, rows: list[dict[str, Any]], now: float | None = None) -> list[dict[str, Any]]:
    """Plan windows with what was used today and a time-left estimate that names its basis.

    The first reading seen each day per window is kept (one small file) so "used today" and the pace are measured,
    not guessed. Unknown when there is no earlier reading in the same reset window or no measurable rise.
    """
    now = now or time.time()
    day = local_midnight(now).date().isoformat()
    path = _receipts(state_root).parent / "limits-day.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict) or saved.get("day") != day or not isinstance(saved.get("first"), dict):
        saved = {"day": day, "first": {}}
    out = []
    for row in rows or []:
        key = f"{row.get('app')}:{row.get('window')}"
        used = row.get("usedPercent")
        reset = _stamp(row.get("resetsAt"))
        at = _stamp(row.get("at")) or now
        first = saved["first"].get(key)
        if used is not None and (not first or first.get("resetsAt") != row.get("resetsAt")):
            first = saved["first"][key] = {"usedPercent": used, "at": at, "resetsAt": row.get("resetsAt")}
        result = {"app": row.get("app"), "window": row.get("window"), "label": row.get("label") or row.get("window"),
                  "usedPercent": used, "resetsAt": row.get("resetsAt"), "source": row.get("source"), "at": row.get("at")}
        if used is None:
            result["timeLeft"] = {"kind": "unknown", "basis": "No reading from the app yet."}
        else:
            if first and first["at"] < at:
                result["usedToday"] = round(max(0.0, used - first["usedPercent"]), 1)
                result["usedTodaySince"] = datetime.fromtimestamp(first["at"]).astimezone().isoformat(timespec="minutes")
            reset_left = max(0, int(reset - now)) if reset else None
            rate = None
            if first and at - first["at"] >= 1800 and used > first["usedPercent"]:
                rate = (used - first["usedPercent"]) / (at - first["at"])
            if rate:
                runout = int((100 - used) / rate)
                result["timeLeft"] = {"kind": "estimate", "seconds": runout, "resetSeconds": reset_left,
                                      "limitedBy": "reset" if reset_left is not None and reset_left < runout else "pace",
                                      "basis": f"Today's pace: {first['usedPercent']:.0f}% → {used:.0f}% between "
                                               f"{datetime.fromtimestamp(first['at']).strftime('%H:%M')} and "
                                               f"{datetime.fromtimestamp(at).strftime('%H:%M')}.",
                                      "uncertainty": "Rough: assumes the same pace continues."}
            elif reset_left is not None:
                result["timeLeft"] = {"kind": "reset", "seconds": reset_left,
                                      "basis": f"Reset time reported by {row.get('source') or 'the app'}; "
                                               "pace not measurable yet (needs a rise over 30 minutes)."}
            else:
                result["timeLeft"] = {"kind": "unknown", "basis": "No reset time reported and no measured pace."}
        out.append(result)
    try:
        _atomic(path, json.dumps(saved).encode())
    except OSError:
        pass
    return out


SCAN_PAGES = 3          # at most 600 items per chat per read
SCAN_BUDGET_S = 2.5     # one Today/summary read never scans longer than this; the rest is listed as not scanned
_SCANS: dict[tuple[str, float], dict[str, Any]] = {}
_SCANS_LOCK = threading.Lock()


def scan(broker: Any, session: str, updated_at: Any, since: float) -> dict[str, Any]:
    """A chat's file changes since ``since`` and its active seconds, cached per chat until the chat's own updated
    time changes, so Today and the summaries share one bounded read instead of re-reading every chat each time."""
    written = getattr(broker, "recorded_stamp", None)
    key = (str(updated_at), since, str(written(session)) if written else "")
    with _SCANS_LOCK:
        hit = _SCANS.get((session, since))  # Today (from midnight) and a summary (from 18:00/05:00) keep separate entries
    if hit and hit["key"] == key:
        return {**hit, "cached": True}
    items = session_items(broker, session, since=since, pages=SCAN_PAGES)
    found = [c for c in changes_from_items(session, items) + changes_from_items(session, recorded_items(broker, session, since))
             if (_stamp(c.at) or 0) >= since]
    oldest = min((_stamp(i.get("at")) or 0 for i in items), default=0)
    entry = {"key": key, "changes": found, "commands": commands_run(broker, session, items, since), "activeSeconds": active_seconds(items, since),
             "complete": not items or oldest <= since or len(items) < SCAN_PAGES * 200}
    with _SCANS_LOCK:
        _SCANS[(session, since)] = entry
        if len(_SCANS) > 400:
            _SCANS.pop(next(iter(_SCANS)))
    return {**entry, "cached": False}


SCAN_ONE_S = 20          # one chat's read; past it the chat is listed as unread and the day goes on (2 Nov: one hung
_INFLIGHT: dict[tuple[str, float], threading.Thread] = {}   # OpenCode read kept Today at "0 of 118" for 50 minutes)


def scan_bounded(broker: Any, session: str, updated_at: Any, since: float, timeout: float = SCAN_ONE_S) -> dict[str, Any]:
    """``scan`` with a time bound. A read still running from an earlier pass is not started again; it fills the
    cache when it ends, so the next pass gets it at once."""
    key = (session, since)
    with _SCANS_LOCK:
        running = _INFLIGHT.get(key)
    if running is not None and running.is_alive():
        raise TimeoutError("Still reading this chat from an earlier pass; it shows when that read ends.")
    box: dict[str, Any] = {}

    def work():
        try:
            box["result"] = scan(broker, session, updated_at, since)
        except Exception as exc:  # noqa: BLE001 - handed to the caller below
            box["error"] = exc
        finally:
            with _SCANS_LOCK:
                if _INFLIGHT.get(key) is worker:
                    _INFLIGHT.pop(key, None)

    worker = threading.Thread(target=work, name="neyvia-today-scan", daemon=True)
    with _SCANS_LOCK:
        _INFLIGHT[key] = worker
    worker.start()
    worker.join(max(0.1, timeout))
    if worker.is_alive():
        raise TimeoutError(f"Reading this chat took longer than {max(0.1, timeout):.0f} s; it is read again next time.")
    if "error" in box:
        raise box["error"]
    return box["result"]


def today(broker: Any, state_root: Path, *, now: float | None = None, limits: list[dict[str, Any]] | None = None,
          session_tokens: dict[str, int] | None = None, budget: float = SCAN_BUDGET_S, max_sessions: int = MAX_SESSIONS,
          progress: dict[str, Any] | None = None) -> dict[str, Any]:
    """Today's changes per agent chat. ``budget`` bounds the scanning (listing the chats is timed separately, as
    listMs); chats past the budget or past ``max_sessions`` are named as not read, never silently dropped."""
    started = time.time()
    now = now or time.time()
    midnight = local_midnight(now)
    since = midnight.timestamp()
    listing = broker.list_sessions(limit=200, observe=False)
    listed = time.time()
    sessions = [s for s in listing.get("sessions") or [] if (_stamp(s.get("updated_at") or s.get("updatedAt")) or 0) >= since]
    sessions.sort(key=lambda s: _stamp(s.get("updated_at") or s.get("updatedAt")) or 0, reverse=True)
    agents, unread, skipped, partial, only_commands = [], [], [], [], []
    scanned = cached = 0
    if progress is not None:
        progress.update(read=0, total=min(len(sessions), max_sessions))
    for summary in sessions[:max_sessions]:
        sid = summary.get("id")
        if progress is not None:
            progress["read"] = scanned + len(unread)
        if time.time() - listed > budget:
            skipped.append({"sessionId": sid, "title": summary.get("title")})
            continue
        try:
            result = scan_bounded(broker, sid, summary.get("updated_at") or summary.get("updatedAt"), since,
                                  min(SCAN_ONE_S, max(0.5, budget - (time.time() - listed))))
        except Exception as exc:  # noqa: BLE001 - one unreadable chat must not hide the others
            unread.append({"sessionId": sid, "title": summary.get("title"), "error": str(exc)[:200]})
            continue
        scanned += 1
        cached += result["cached"]
        if not result["complete"]:
            partial.append({"sessionId": sid, "title": summary.get("title")})
        found, ran = result["changes"], result["commands"]
        if not found:
            if ran:
                only_commands.append({"sessionId": sid, "title": summary.get("title"), "app": summary.get("app"), **_commands_note(ran, alone=True)})
            continue
        raw_id = str(sid).rsplit(":", 1)[-1]
        tokens = next((v for k, v in (session_tokens or {}).items() if k == raw_id or k.endswith(raw_id)), None)
        cwd = summary.get("cwd")
        public = [{**c.public(), "path": shown(cwd, c)} for c in reversed(found)]
        files = sorted({row["path"] for row in public})
        agents.append({"sessionId": sid, "title": summary.get("title"), "app": summary.get("app"),
                       "model": summary.get("model"), "project": summary.get("project"), "status": summary.get("status"),
                       "changes": public, "files": files, **_commands_note(ran),
                       "additions": sum(c.additions for c in found), "deletions": sum(c.deletions for c in found),
                       "activeSeconds": result["activeSeconds"],
                       "activeBasis": "Time in its turns today, from each message to the last step after it. The time between turns is not counted.",
                       "chatTokens": tokens, "chatTokensScope": "Whole chat, this PC (not split by day)" if tokens is not None else None,
                       "lastAt": max((c.at for c in found if c.at), default=None)})
    agents.sort(key=lambda a: _stamp(a["lastAt"]) or 0, reverse=True)
    return {"schema": SCHEMA, "day": midnight.date().isoformat(), "timezone": str(midnight.tzinfo),
            "utcOffset": midnight.strftime("%z"), "agents": agents, "unread": unread,
            "notScanned": skipped + [{"sessionId": s.get("id"), "title": s.get("title")} for s in sessions[max_sessions:]],
            "partlyScanned": partial, "onlyCommands": only_commands, "sessionsScanned": scanned, "fromCache": cached, "sessionsToday": len(sessions),
            "limits": limits_today(Path(state_root), limits or [], now), "undoEnabled": enabled(),
            "recentUndos": undo_states(Path(state_root), 10),
            "builtMs": int((time.time() - started) * 1000), "listMs": int((listed - started) * 1000)}


# A Today read on a busy PC (dozens of chats, some with long transcripts) can take longer than Home may wait. One
# background build per state root reads every chat of the day into the scan cache; a request waits at most
# SCAN_BUDGET_S for it, otherwise it gets the last full result (or "reading n of m") marked refreshing, and asks again.
TODAY_FRESH_S = 30       # a full result younger than this is served without starting a new build
TODAY_BUILD_CAP_S = 120  # scanning cap of one background build
_TODAY: dict[str, dict[str, Any]] = {}
_TODAY_LOCK = threading.Lock()


def today_live(broker: Any, state_root: Path, extras: Any = None, *, wait: float = SCAN_BUDGET_S,
               fresh_s: float = TODAY_FRESH_S, cap_s: float = TODAY_BUILD_CAP_S) -> dict[str, Any]:
    """``extras()`` -> (limits, session_tokens), read inside the background build. Undo records and the off switch are
    always read fresh, so an undo just made shows at once even when the change list comes from the last build."""
    key = os.path.normcase(str(Path(state_root).resolve()))
    asked = time.time()
    with _TODAY_LOCK:
        slot = _TODAY.setdefault(key, {"result": None, "at": 0.0, "job": None, "progress": {}, "error": None})
        job = slot["job"]
        stale = slot["result"] is None or asked - slot["at"] >= fresh_s
        if stale and (job is None or not job.is_alive()):
            progress: dict[str, Any] = {"read": 0, "total": None}

            def build():
                try:
                    limits, tokens = extras() if extras else ([], {})
                    result = today(broker, state_root, limits=limits, session_tokens=tokens, budget=cap_s,
                                   max_sessions=200, progress=progress)
                    with _TODAY_LOCK:
                        slot.update(result=result, at=time.time(), error=None)
                except Exception as exc:  # noqa: BLE001 - shown on the card, the last good result stays
                    with _TODAY_LOCK:
                        slot["error"] = str(exc)[:300]
            job = threading.Thread(target=build, name="neyvia-today-build", daemon=True)
            slot.update(job=job, progress=progress, started=asked)
            job.start()
    if job is not None and job.is_alive():
        job.join(wait)
    with _TODAY_LOCK:
        result, at, error = slot["result"], slot["at"], slot["error"]
        running = slot["job"] is not None and slot["job"].is_alive()
        progress = dict(slot["progress"])
    if result is None:
        midnight = local_midnight()
        result = {"schema": SCHEMA, "day": midnight.date().isoformat(), "timezone": str(midnight.tzinfo),
                  "utcOffset": midnight.strftime("%z"), "agents": [], "unread": [], "notScanned": [], "partlyScanned": [], "onlyCommands": [],
                  "sessionsScanned": 0, "fromCache": 0, "sessionsToday": None, "limits": [], "pending": True}
    return {**result, "recentUndos": undo_states(Path(state_root), 10), "undoEnabled": enabled(),
            "refreshing": running, "progress": progress if running else None, "buildError": error,
            "readAgeS": round(time.time() - at, 1) if at else None, "waitedMs": int((time.time() - asked) * 1000)}


# --------------------------------------------------------------------------- HTTP


def http(backend: Any, method: str, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """GET /api/ui/changes (today) | POST {op: preview|undo|redo|recovery|recover, session, ids?|minutes?, token?,
    receipt?, files?}. Every op is bound to the chat's own folder through the broker; no folder or path comes from the body."""
    from .connected_sessions.broker import broker_for
    broker = broker_for(backend.root, backend)
    state_root = Path(backend.root)
    try:
        if method == "GET":
            def extras():
                from .connected_sessions.live_limits import service_for
                try:
                    rows = service_for(backend.root).snapshot().get("limits") or []
                except Exception:  # noqa: BLE001
                    rows = []
                try:
                    from .usage_report import overview_usage
                    tokens = overview_usage(backend.root).get("sessionNewTokens") or {}
                except Exception:  # noqa: BLE001
                    tokens = {}
                return rows, tokens
            return {"ok": True, **today_live(broker, state_root, extras)}
        op = str(body.get("op") or "")
        ids = [str(v) for v in body.get("ids") or []] or None
        minutes = body.get("minutes")
        if minutes is not None and (type(minutes) not in (int, float) or not 0 < minutes <= 24 * 60):
            raise UndoRefused("invalid_request", "minutes must be between 1 and 1440.")
        session = str(body.get("session") or "")
        if op == "preview":
            return preview(broker, session, ids=ids, minutes=minutes, state_root=state_root)
        if op == "undo":
            return undo(broker, state_root, session, token=str(body.get("token") or ""), ids=ids, minutes=minutes)
        if op == "redo":
            return redo(broker, state_root, str(body.get("receipt") or ""), session or None)
        if op == "recovery":
            return recovery_preview(broker, state_root, str(body.get("receipt") or ""), session)
        if op == "recover":
            files = body.get("files")
            if not isinstance(files, list) or not all(isinstance(f, str) for f in files):
                raise UndoRefused("invalid_request", "files must be a list of file names from the recovery preview.")
            return recover(broker, state_root, str(body.get("receipt") or ""), session,
                           token=str(body.get("token") or ""), files=files)
        raise UndoRefused("invalid_request", "op must be preview, undo, redo, recovery or recover.")
    except UndoRefused as exc:
        return {"ok": False, "code": exc.code, "error": str(exc), **exc.detail}
