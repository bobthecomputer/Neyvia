"""Notes app: a folder of Markdown notes (default ~/Neyvia Notes) shared by Paul and models.

The user side (Notes in the Documents suite) and the bot side (neyvia.notes.*) call the same
functions here, so both read and write the same files. Pins live in the folder itself
(`.neyvia-notes.json`) so they travel with it.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
from contextlib import contextmanager
from functools import wraps
from datetime import datetime, timezone
from pathlib import Path

from .search_words import plain
from .state_recovery import keep_if_damaged
from .ui_command_bus import bus_for

TEXT = {"type": "string"}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 500}
DEFINITIONS = [
    ("list", "List notes: pinned first, then most recently changed. Filter by text (title and body) or #tag. "
             "Also returns the notes folder and every tag with its count.", {"query": TEXT, "tag": TEXT, "limit": LIMIT}, []),
    ("read", "Read one note's Markdown, title, tags and `modified` (pass it back as expectedModified when writing).",
     {"path": TEXT}, ["path"]),
    ("write", "Create or change a note. No path = new note named from title. mode=append adds to the end "
              "(good for dictation). Replacing a note that has text needs expectedModified, the `modified` you read with it.",
     {"path": TEXT, "title": TEXT, "body": TEXT, "mode": {"type": "string", "enum": ["replace", "append"]},
      "expectedModified": TEXT}, ["body"]),
    ("search", "Search note titles and bodies; every word must match. Returns snippets.", {"query": TEXT, "limit": LIMIT}, ["query"]),
    ("open", "Show the person a note in the Notes app.", {"path": TEXT}, ["path"]),
    ("pin", "Pin or unpin a note (pinned notes list first).", {"path": TEXT, "pinned": {"type": "boolean"}}, ["path"]),
    ("folder", "Read the notes folder, or move Notes to another folder with `folder` (created if missing; files are not moved).",
     {"folder": TEXT}, []),
]
READ = {"list", "read", "search"}
NOTE_EXT = {".md", ".markdown", ".txt"}
MAX_NOTES = 100_000             # a folder with more is no notes folder; the answer says when it was cut
MAX_KNOWN_TEXT = 64 * 1024 * 1024  # bytes of notes kept in memory to search in; the others are read again each time
MAX_BYTES = 2 * 1024 * 1024
META = ".neyvia-notes.json"
TAG = re.compile(r"(?<![\w&/#'\"=])#([^\W\d_][\w-]{0,48})")
FENCE = re.compile(r"```.*?(```|\Z)|`[^`\n]*`", re.S)
HEADING = re.compile(r"^#{1,2}\s+(.+?)\s*#*\s*$")
_folder_locks = {}
_folder_locks_guard = threading.Lock()
_held = threading.local()


@contextmanager
def _notes_lock(root):
    """Serialize cooperating writers across threads/processes, including observers.

    The hidden lock file persists: unlinking it can split waiters across two inodes.
    The OS releases its byte lock on process exit, including interrupted runs.
    """
    folder = notes_folder(root)
    key = os.path.normcase(str(folder))
    with _folder_locks_guard:
        lock = _folder_locks.setdefault(key, threading.RLock())
    with lock:
        held = getattr(_held, "folders", set())
        if key in held:
            yield
            return
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / ".neyvia-notes.lock").open("a+b") as stream:
            stream.seek(0, 2)
            if not stream.tell():
                stream.write(b"\0")
                stream.flush()
            deadline = time.monotonic() + 10
            while True:
                try:
                    stream.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Notes folder is busy; retry the action") from None
                    time.sleep(0.01)
            _held.folders = held | {key}
            try:
                yield
            finally:
                _held.folders = held
                stream.seek(0)
                if os.name == "nt":
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _serialized(action):
    @wraps(action)
    def invoke(root, *args, **kwargs):
        with _notes_lock(root):
            return action(root, *args, **kwargs)
    return invoke


def tool_specs(spec_type):
    return [spec_type(name="neyvia.notes." + name, description=description, category="neyvia-notes",
                      input_schema={"type": "object", "properties": props, "required": required},
                      mutability_class="read" if name in READ else "none",
                      capabilities=("neyvia.notes." + name,), parallel_safe=False)
            for name, description, props, required in DEFINITIONS]


# ---- parsing (pure) -----------------------------------------------------------------------------

def tags_of(body: str) -> list[str]:
    """#tags in prose; headings, code, links (`page#part`) and hex colours like #a1b2c3 are not tags."""
    found = []
    for match in TAG.finditer(FENCE.sub(" ", body)):
        tag = match.group(1).rstrip("-").casefold()
        if re.fullmatch(r"[0-9a-f]{3}|[0-9a-f]{6}", tag) and re.search(r"\d", tag):
            continue
        if tag and tag not in found:
            found.append(tag)
    from .proofs_notes_files import check_tags
    return check_tags(body, found)


def title_of(body: str, path: Path) -> str:
    for line in body.splitlines()[:6]:
        match = HEADING.match(line.strip())
        if match:
            from .proofs_notes_files import check_title
            return check_title(body, path, match.group(1).strip()[:120])
    from .proofs_notes_files import check_title
    return check_title(body, path, path.stem)


def excerpt_of(body: str, length: int = 140) -> str:
    # The start of a long note is enough, unless it is all headings and tags; a little to spare hides where it was cut.
    size = 4000
    while size < len(body):
        text = _plain_start(body[:size])
        if len(text) > length + 100:
            return text[:length] + "…"
        size *= 8
    text = _plain_start(body)
    return text[:length] + ("…" if len(text) > length else "")


def _plain_start(body: str) -> str:
    lines = [line for line in body.splitlines() if line.strip() and not HEADING.match(line.strip())]
    lines = [re.sub(r"^\s*(?:[-*+]|\d+[.)]|>)\s+(?:\[[ xX]\]\s+)?", "", line) for line in lines]
    text = re.sub(r"(?<![\w&/])#[^\W\d_][\w-]*", "", " ".join(lines))
    text = re.sub(r"[*_`>#\[\]]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def snippet(body: str, term: str, width: int = 70) -> str:
    at = plain(body).find(plain(term))
    if at < 0:
        return excerpt_of(body)
    start, end = max(0, at - width), min(len(body), at + len(term) + width)
    text = re.sub(r"\s+", " ", body[start:end]).strip()
    return ("…" if start else "") + text + ("…" if end < len(body) else "")


def file_name(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*#\x00-\x1f]+', " ", title).strip().strip(".")
    name = re.sub(r"\s+", " ", name)[:80].strip()
    if not name or name.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        name = "Note " + datetime.now().strftime("%Y-%m-%d %H%M")
    return name


# ---- the folder ---------------------------------------------------------------------------------

def notes_folder(root) -> Path:
    saved = bus_for(root).get("notes:folder")
    default = os.environ.get("NEYVIA_NOTES_DIR") or str(Path.home() / "Neyvia Notes")
    return Path(saved or default).expanduser().resolve()


def _note_path(root, value) -> tuple[Path, Path]:
    folder = notes_folder(root)
    text = str(value or "").strip().replace("\\", "/")
    if not text:
        raise ValueError("Give the note's path")
    candidate = Path(text)
    path = (candidate if candidate.is_absolute() else folder / candidate).resolve()
    if folder not in path.parents:
        raise ValueError("Notes live in the notes folder: " + str(folder))
    if path.suffix.lower() not in NOTE_EXT:
        raise ValueError("A note is a .md, .markdown or .txt file")
    return folder, path


def _rel(folder: Path, path: Path) -> str:
    return path.relative_to(folder).as_posix()


def _modified(path: Path) -> str:
    return str(path.stat().st_mtime_ns)


def _meta(folder: Path) -> dict:
    try:
        data = json.loads((folder / META).read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_text(path: Path) -> str:
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("This note is over 2 MB; open it as a file instead")
    from .text_encoding import shown
    return shown(path.read_bytes())


def _stored(path: Path, text: str) -> bytes:
    """The bytes to save over this note: in the format it has, so an older note keeps its accents in every other program."""
    from .text_encoding import read, stored_like
    raw = path.read_bytes()
    try:
        unreadable = "\0" in read(raw)[0]  # plain letters in UTF-16 without its mark: a NUL beside each
    except ValueError:
        unreadable = True
    if unreadable:
        raise ValueError("Neyvia cannot tell how this note's letters are stored, so it left the note unchanged: saving it here "
                         "would damage them. Save it as UTF-8 in a text editor, then try again.")
    return stored_like(raw, text)


def _atomic_write(path: Path, text: str | bytes):
    from .durability import ChangedMeanwhile, _replace_complete_file
    from .file_links import open_beside
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = path.stat().st_mtime_ns if path.exists() else 0
    handle, temp = open_beside(path)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(text if isinstance(text, bytes) else text.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        # An accepted replacement must invalidate every previous read stamp,
        # even on filesystems whose clock resolution aliases adjacent writes.
        stamp = max(time.time_ns(), previous + 1_000_000)
        os.utime(temp, ns=(stamp, stamp))

        def still_the_same() -> None:
            if previous and path.exists() and path.stat().st_mtime_ns != previous:
                raise ChangedMeanwhile("Another program saved this just now, so nothing was changed. Try again.")
        _replace_complete_file(temp, path, still_the_same)  # waits while a virus scanner holds the old note
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _parts(path: Path, body: str) -> tuple[str, list[str], str]:
    """What a list shows of a note's text: its title, tags and first words."""
    return title_of(body, path), tags_of(body), excerpt_of(body)


def _summary(folder: Path, path: Path, body: str, pinned: set, parts=None) -> dict:
    info = path.stat()
    title, tags, excerpt = parts or _parts(path, body)
    rel = _rel(folder, path)
    return {"path": rel, "title": title, "tags": list(tags), "pinned": rel in pinned,
            "modified": str(info.st_mtime_ns), "changed": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat().replace("+00:00", "Z"),
            "size": info.st_size, "excerpt": excerpt}


# Notes folder -> {note: (its times and size, _parts, its text to search in or None)}, from the last list: only notes that
# changed since are read again.
_KNOWN: dict[str, dict[str, tuple]] = {}


def _files(folder: Path):
    """(path as text, stat) of each note, the ones beside each other first. Asking the folder for both keeps a list of
    20,000 notes quick, on Windows above all, where asking file by file does not."""
    waiting = [str(folder)]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as found:
                entries = sorted(found, key=lambda entry: entry.name)
        except OSError:
            continue
        below = []
        for entry in entries:
            try:
                if entry.is_dir():
                    if not entry.name.startswith((".", "_")) and entry.name != "node_modules" and not entry.is_symlink() and not entry.is_junction():
                        below.append(entry.path)
                elif not entry.name.startswith((".", "~")) and os.path.splitext(entry.name)[1].lower() in NOTE_EXT and entry.is_file():
                    yield entry.path, entry.stat()
            except OSError:
                continue
        waiting.extend(reversed(below))


def _all(folder: Path, *, texts: bool):
    """(path as text, stat, _parts, text to search in) of each note, one at a time. The text is None where nobody needs it
    (``texts`` False)."""
    known, seen, kept = _KNOWN.get(str(folder), {}), {}, 0
    for number, (path, info) in enumerate(_files(folder)):
        if number >= MAX_NOTES:
            yield None
            break
        if info.st_size > MAX_BYTES:
            continue
        stamp = (info.st_mtime_ns, info.st_ctime_ns, info.st_size)
        before, parts, hay = known.get(path, (None, None, None))
        if before != stamp or texts and hay is None:
            try:
                body = _read_text(Path(path)).replace("\r\n", "\n")
            except (OSError, ValueError):
                continue
            if before != stamp:
                parts = _parts(Path(path), body)
            hay = plain(parts[0] + "\n" + body)
        size = sys.getsizeof(hay) if hay is not None else 0
        kept += size
        seen[path] = (stamp, parts, hay if kept <= MAX_KNOWN_TEXT else None)
        yield path, info, parts, hay
    if len(_KNOWN) > 3:
        _KNOWN.clear()
    _KNOWN[str(folder)] = seen


# ---- actions ------------------------------------------------------------------------------------

def _found(folder: Path, args) -> tuple[list[tuple], dict, list[str], bool]:
    """(every note that matches as (path, stat, _parts), the count of each tag, the words asked for, whether all were seen)."""
    query = str(args.get("query") or "").strip()
    terms = [plain(term) for term in query.split() if not term.startswith("#")]
    wanted = {plain(term[1:]) for term in query.split() if term.startswith("#") and len(term) > 1}
    if args.get("tag"):
        wanted.add(plain(str(args["tag"]).lstrip("#")))
    counts, rows, whole = {}, [], True
    for note in _all(folder, texts=bool(terms)):
        if note is None:
            whole = False
            continue
        path, info, parts, hay = note
        for tag in parts[1]:
            counts[tag] = counts.get(tag, 0) + 1
        if all(term in hay for term in terms) and (not wanted or wanted <= set(map(plain, parts[1]))):
            rows.append((path, info, parts))
    return rows, counts, terms, whole


def _shown(folder: Path, rows: list[tuple], terms: list[str], pinned: set) -> list[dict]:
    """The notes of one answer, each with the place where the first word stands."""
    shown = []
    for path, _info, parts in rows:
        try:
            row = _summary(folder, Path(path), "", pinned, parts)
            if terms:
                row["snippet"] = snippet(_read_text(Path(path)).replace("\r\n", "\n"), terms[0])
        except (OSError, ValueError):
            continue  # gone since it was found
        shown.append(row)
    return shown


def _limited(rows: list, limit: int, whole: bool) -> dict:
    """How much of what was found an answer holds. ``truncated``: not all of it, so whoever shows it says so."""
    return {"total": len(rows), "truncated": len(rows) > limit or not whole, **({} if whole else {"looked": MAX_NOTES})}


def list_notes(root, args) -> dict:
    folder = notes_folder(root)
    pinned = set(_meta(folder).get("pinned") or [])
    on_top = {str(folder / str(entry)) for entry in pinned}
    rows, counts, terms, whole = _found(folder, args)
    rows.sort(key=lambda row: (row[0] not in on_top, -row[1].st_mtime_ns))
    limit = int(args.get("limit") or 500)
    return {"ok": True, "folder": str(folder), "exists": folder.is_dir(), **_limited(rows, limit, whole),
            "notes": _shown(folder, rows[:limit], terms, pinned),
            "tags": sorted(({"tag": tag, "count": count} for tag, count in counts.items()),
                           key=lambda row: (-row["count"], row["tag"]))}


def search_notes(root, args) -> dict:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("Give words to search for")
    folder = notes_folder(root)
    rows, _counts, terms, whole = _found(folder, {"query": query})
    # Title matches rank above body-only matches; recency breaks ties.
    rows.sort(key=lambda row: (-sum(term in plain(row[2][0]) for term in terms), -row[1].st_mtime_ns))
    limit = int(args.get("limit") or 20)
    return {"ok": True, "folder": str(folder), "query": query, **_limited(rows, limit, whole),
            "hits": _shown(folder, rows[:limit], terms, set(_meta(folder).get("pinned") or []))}


def read_note(root, args) -> dict:
    folder, path = _note_path(root, args["path"])
    if not path.is_file():
        raise ValueError("No note at " + _rel(folder, path))
    body = _read_text(path)
    pinned = set(_meta(folder).get("pinned") or [])
    return {"ok": True, **_summary(folder, path, body, pinned), "body": body, "file": str(path), **_format(path)}


def _format(path: Path) -> dict:
    """How an older note is stored, for whoever reads it; nothing for ordinary UTF-8."""
    from .text_encoding import UTF8, note, read
    try:
        kind = read(path.read_bytes())[1]
    except ValueError:
        return {}
    return {} if kind == UTF8 else {"encoding": kind, **({"encodingNote": note(kind)} if note(kind) else {})}


def _unique(folder: Path, name: str) -> Path:
    path, count = folder / f"{name}.md", 2
    while path.exists():
        path, count = folder / f"{name} {count}.md", count + 1
    return path


@_serialized
def write_note(root, args) -> dict:
    from .durability import ChangedMeanwhile
    folder = notes_folder(root)
    body = args.get("body")
    if not isinstance(body, str):
        raise ValueError("body must be text")
    title = str(args.get("title") or "").strip()
    created = False
    if args.get("path"):
        folder, path = _note_path(root, args["path"])
        created = not path.exists()
    else:
        folder.mkdir(parents=True, exist_ok=True)
        first = next((line.strip() for line in body.splitlines() if line.strip()), "")
        path = _unique(folder, file_name(title or (HEADING.match(first).group(1) if HEADING.match(first) else first[:60])))
        created = True
        if title and not HEADING.match(first):
            body = f"# {title}\n\n{body}" if body.strip() else f"# {title}\n\n"
    if not created:
        expected = args.get("expectedModified")
        current = _modified(path)
        if expected and str(expected) != current:
            return {"ok": False, "status": "conflict", "error": "This note changed since it was opened",
                    "path": _rel(folder, path), "modified": current}
        if args.get("mode") == "append":
            old = _read_text(path)
            body = old + ("" if not old or old.endswith("\n\n") else "\n" if old.endswith("\n") else "\n\n") + body
    data = body.encode("utf-8") if created else _stored(path, body)
    if max(len(data), len(body.encode("utf-8"))) > MAX_BYTES:
        raise ValueError("A note can be up to 2 MB")
    try:
        _atomic_write(path, data)
    except ChangedMeanwhile:
        return {"ok": False, "status": "conflict", "error": "Another program saved this note just now, so nothing was changed",
                "path": _rel(folder, path), "modified": _modified(path)}
    pinned = set(_meta(folder).get("pinned") or [])
    return {"ok": True, "created": created, **_summary(folder, path, body, pinned), "file": str(path)}


@_serialized
def pin_note(root, args) -> dict:
    folder, path = _note_path(root, args["path"])
    if not path.is_file():
        raise ValueError("No note at " + _rel(folder, path))
    meta = _meta(folder)
    pinned = [entry for entry in meta.get("pinned") or [] if (folder / entry).is_file()]
    rel = _rel(folder, path)
    pinned = [entry for entry in pinned if entry != rel] + ([rel] if args.get("pinned", True) is not False else [])
    keep_if_damaged(folder / META, Path(root), "The list of pinned notes could not be read, so Neyvia started a new one. Pin them again.")
    _atomic_write(folder / META, json.dumps({**meta, "pinned": pinned}, indent=2))
    return {"ok": True, "path": rel, "pinned": rel in pinned}


def set_folder(root, args, source: str = "model") -> dict:
    if not args.get("folder"):
        folder = notes_folder(root)
        return {"ok": True, "folder": str(folder), "exists": folder.is_dir()}
    from .neyvia_workspace_tools import WorkspaceTools
    from .caller_paths import on_other_server, own_places
    # A folder on another computer is asked about by its text: only looking at it signs in there.
    unseen = source != "ui" and on_other_server(args["folder"], lambda: own_places(root))
    folder = Path(str(args["folder"]).strip()) if unseen else WorkspaceTools.safe_path(str(args["folder"]))
    if not folder.is_absolute():
        raise ValueError("Use a full folder path")
    if not unseen and folder.exists() and not folder.is_dir():
        raise ValueError("That is a file, not a folder")
    if source != "ui" and folder != notes_folder(root):
        # Chats may write, move and delete in the notes folder without asking, so moving it is the person's choice.
        from .native_access import CONTROL_MESSAGE, in_control_folder, owns_state
        from .neyvia_workspace_tools import workspace_for
        if in_control_folder(folder.parts) or owns_state(root, folder):
            raise ValueError(CONTROL_MESSAGE)
        refusal = workspace_for(root).require_approval(
            "notes-folder:" + os.path.normcase(str(folder)),
            f"Keep your notes in {folder}? Chats can then write, move and delete files there without asking you.",
            {"folder": str(folder)}, always_ask=True)
        if refusal:
            return refusal
    if unseen:
        folder = WorkspaceTools.safe_path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    bus_for(root).put("notes:folder", str(folder))
    return {"ok": True, "folder": str(folder), "exists": True}


def _unread_replace(root, args) -> dict | None:
    """A chat that replaces a note without saying which text it read (it left out mode=append, or sends only the new line)
    would throw the person's text away. It gets the same answer as for a note that changed meanwhile."""
    if not args.get("path") or args.get("mode") == "append" or args.get("expectedModified"):
        return None
    folder, path = _note_path(root, args["path"])
    if not path.is_file() or path.read_bytes() in {b"", str(args.get("body")).encode("utf-8", "replace")}:
        return None
    return {"ok": False, "status": "conflict", "path": _rel(folder, path), "modified": _modified(path),
            "error": "This note already has text and body would replace all of it. To add to it, use mode=append. To replace it, "
                     "read it first and pass its `modified` as expectedModified."}


def _call_notes_unchecked(root, name: str, args: dict, source: str = "model", *, local: bool = False) -> dict:
    from .neyvia_workspace_tools import workspace_for
    if not local and source != "ui" and workspace_for(root).backend is None and os.environ.get("NEYVIA_UI_BACKEND_URL"):
        from .neyvia_ui_client import call_tool
        return call_tool("notes." + name, args)
    if name == "list":
        return list_notes(root, args)
    if name == "search":
        return search_notes(root, args)
    if name == "read":
        return read_note(root, args)
    bus = bus_for(root)
    if source != "ui" and name in {"write", "pin"} and args.get("path"):
        from .native_access import CONTROL_MESSAGE, in_control_folder
        folder, path = _note_path(root, args["path"])
        if in_control_folder(path.relative_to(folder).parts):
            raise ValueError(CONTROL_MESSAGE)
    if name == "open":
        note = read_note(root, args)
        return {"ok": True, "path": note["path"], "title": note["title"], "uiVerified": False,
                "event": bus.emit("notes.open", {"path": note["path"]})}
    if name == "write":
        result = (_unread_replace(root, args) if source != "ui" else None) or write_note(root, args)
    elif name == "pin":
        result = pin_note(root, args)
    elif name == "folder":
        result = set_folder(root, args, source)
    else:
        raise ValueError("Unknown Notes action")
    if result.get("ok") and source != "ui":
        result["event"] = bus.emit("notes.changed", {"op": name, "path": result.get("path"), "by": source})
    return result


def call_notes(root, name: str, args: dict, source: str = "model", *, local: bool = False) -> dict:
    from .neyvia_workspace_tools import workspace_for
    # Remote actions are checked at their owning host, where durable state lives.
    if not local and source != "ui" and workspace_for(root).backend is None and os.environ.get("NEYVIA_UI_BACKEND_URL"):
        return _call_notes_unchecked(root, name, args, source)
    from .proofs_notes_files import before, after
    tool = "neyvia.notes." + name
    if name in {"write", "pin"}:
        with _notes_lock(root):
            capture = before(tool, args, root)
            result = _call_notes_unchecked(root, name, args, source)
            after(tool, args, result, root, capture)
            return result
    capture = before(tool, args, root)
    result = _call_notes_unchecked(root, name, args, source, local=local)
    after(tool, args, result, root, capture)
    return result
