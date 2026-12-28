"""Files app: a file explorer over Home, the workspace and project folders.

The user side (Files in the Documents suite) and the bot side (neyvia.files.*) call the same
functions here, so both act on the same folders. Delete always goes to the Recycle Bin (the Trash on
a Mac); the last move, new folder or delete can be undone by either side. Each of them answers with an ``actionId``: undo
with that id takes back exactly that action, also when something else was done in Files since.
"""
from __future__ import annotations

import errno
import hashlib
import mimetypes
import json
import os
import re
import shutil
import stat as statmod
import struct
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .search_words import plain
from .ui_command_bus import bus_for, now

TEXT = {"type": "string"}
DEFINITIONS = [
    ("list", "List a folder (folders first). With no path, list the places the person can browse: Home, the workspace, "
             "Neyvia Notes and project folders.", {"path": TEXT, "showHidden": {"type": "boolean"}}, []),
    ("stat", "Read one file or folder's details; preview=true adds the first 64 KB of a text file.",
     {"path": TEXT, "preview": {"type": "boolean"}}, ["path"]),
    ("move", "Move or rename a file or folder. `to` is the new full path, or an existing folder to move into. "
             "Never overwrites. Undo with neyvia.files.undo.", {"from": TEXT, "to": TEXT}, ["from", "to"]),
    ("mkdir", "Create a new folder (parents must exist).", {"path": TEXT}, ["path"]),
    ("trash", "Send a file or folder to the Recycle Bin (never a permanent delete). Undo with neyvia.files.undo.",
     {"path": TEXT}, ["path"]),
    ("undo", "Undo the last move, rename, new folder or delete made in Files by the person or a model.", {}, []),
]

READ = {"list", "stat"}
TEXT_EXT = {".md", ".markdown", ".txt", ".log", ".json", ".jsonl", ".csv", ".tsv", ".yaml", ".yml", ".toml", ".ini", ".cfg",
            ".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".css", ".html", ".xml", ".rs", ".go", ".java", ".c", ".h",
            ".cpp", ".cs", ".sh", ".ps1", ".bat", ".sql", ".tex", ".bib", ".gitignore", ".env.example", ".lua", ".gd"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".bmp", ".ico"}
VIDEO_EXT = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm"}  # what the app's player plays
AUDIO_EXT = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".flac": "audio/flac"}
MAX_ENTRIES = 2000
LAST, RECENT, MOST_RECENT = "files:last", "files:recent", 50  # what can be undone: the last action, and others by their id
PREVIEW_BYTES = 64 * 1024
MAX_TRASH_BYTES = 2 * 1024 ** 3
GONE = "This can no longer be undone: it was undone already, or too much was done in Files since. Nothing was changed."
BIN = "Trash" if sys.platform == "darwin" else "Recycle Bin"
SYSTEM = "macOS" if sys.platform == "darwin" else "Windows"


def _media_kind(suffix: str) -> str | None:
    if suffix in AUDIO_EXT:
        return "audio"
    if suffix in VIDEO_EXT:
        return "video"
    return "image" if suffix in IMAGE_EXT else None


def _media_version(info) -> str:
    return f"{info.st_mtime_ns}:{info.st_size}"


def media_file(path: Path, info=None):
    """Bounded identity of a disk-backed version, never the media bytes.

    The raw route checks this version before streaming. The renderer reports
    this identity only after decoding media from that route.
    """
    suffix = path.suffix.lower()
    kind = _media_kind(suffix)
    if not kind or not path.is_file():
        return None
    info = info or path.stat()
    mime = AUDIO_EXT.get(suffix) or VIDEO_EXT.get(suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    version = _media_version(info)
    identity = json.dumps(["disk-media-v1", kind, str(path), version, mime], ensure_ascii=False, separators=(",", ":"))
    return {"kind": kind, "mediaType": mime, "version": version, "identity": identity}


def tool_specs(spec_type):
    return [spec_type(name="neyvia.files." + name, description=description, category="neyvia-files",
                      input_schema={"type": "object", "properties": props, "required": required},
                      mutability_class="read" if name in READ else "none",
                      capabilities=("neyvia.files." + name,), parallel_safe=False)
            for name, description, props, required in DEFINITIONS]


# ---- places -------------------------------------------------------------------------------------

PLACES_SECONDS = 5.0  # a place whose folder was removed or re-linked is noticed this much later
_PLACES: dict = {}


OPENED = "openedFolders"  # the project folders of chats shown in Neyvia's window that lie outside every other place
MAX_OPENED = 50


def remember_opened(root, folder: str) -> None:
    """Let the person's own window use a shown chat's project folder. It is no project: a chat is also read when the
    mouse rests on its row, and agents may list and read every project."""
    bus = bus_for(root)
    known = bus.get(OPENED, {})
    if folder not in known:
        bus.put(OPENED, dict([*known.items(), (folder, {"name": Path(folder).name, "path": folder})][-MAX_OPENED:]))


def places(root) -> list[dict]:
    from .local_caller import ASKED_BY_PERSON
    from .neyvia_notes_tools import notes_folder
    person = ASKED_BY_PERSON.get() is True
    bus = bus_for(root)
    rows = [("Home", Path.home(), "home"), ("Workspace", bus.root, "workspace"), ("Neyvia Notes", notes_folder(root), "notes")]
    rows += [(project.get("name") or Path(project["path"]).name, Path(project["path"]), "project")
             for project in bus.get("projects", {}).values() if project.get("path")]
    if person:
        rows += [(chat["name"], Path(chat["path"]), "project") for chat in bus.get(OPENED, {}).values()]
    # Naming one file asks for the places again, and a chat's side panel names hundreds: resolving every folder of the
    # PC each time kept the service busy for seconds (17 Dec, 5 of 5 samples). A changed list is seen at once.
    asked = (str(root), *((name, str(path)) for name, path, _ in rows))
    kept = _PLACES.get("person" if person else "last")
    if kept is not None and kept[0] == asked and time.monotonic() - kept[1] < PLACES_SECONDS:
        return [dict(row) for row in kept[2]]
    seen, result = set(), []
    for name, path, kind in rows:
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            continue
        key = os.path.normcase(str(resolved))
        if key in seen or not resolved.is_dir():
            continue
        seen.add(key)
        result.append({"name": name, "path": str(resolved), "kind": kind})
    _PLACES["person" if person else "last"] = (asked, time.monotonic(), [dict(row) for row in result])
    return result


def _protected(path: Path) -> bool:
    from .neyvia_workspace_tools import WorkspaceTools
    try:
        WorkspaceTools.safe_path(path)
        return False
    except ValueError:
        return True


def guard(root, value, *, read_media: bool = False) -> Path:
    """Resolve a path and require it inside one of the places (the live Neyvia tree stays protected)."""
    from .neyvia_workspace_tools import WorkspaceTools
    text = str(value or "").strip()
    if not text:
        raise ValueError("Give a path")
    from .caller_paths import on_other_server
    if on_other_server(text, lambda: [place["path"] for place in places(root)]):
        raise ValueError("That path is outside Home, the workspace and your project folders")
    given = Path(text).expanduser()
    # A relative path means the tool's own root (a chat's tool server runs with --root = its project), never this
    # process's working folder (2 Nov, clsb-1241: G files.stat(path="drafts") read the server's cwd, so done() never passed).
    # read_media: Quick look only shows picture/PDF/video/audio bytes, so it may read them inside the live Neyvia tree
    # (19 Nov: every First look draft lives in <Neyvia>/intent/drafts and its card showed no picture). Writes stay guarded.
    path = WorkspaceTools.safe_path(str(given if given.is_absolute() else Path(root) / given), allow_live=read_media)
    if not path.is_absolute():
        raise ValueError("Use a full path")
    allowed = [Path(place["path"]) for place in places(root)]
    if not any(path == base or base in path.parents for base in allowed):
        raise ValueError("That path is outside Home, the workspace and your project folders")
    return path


def is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def item_path(root, value) -> Path:
    """The item to move or delete. A link (a shortcut to another folder) stays the link itself: resolving it moved or
    deleted the real folder it points to and left a broken link behind."""
    given = Path(str(value or "").strip()).expanduser()
    given = given if given.is_absolute() else Path(root) / given
    if given.name in {"", ".", ".."} or not is_link(given):
        return guard(root, value)
    from .neyvia_workspace_tools import WorkspaceTools
    WorkspaceTools.safe_path(given)  # a link into the live Neyvia tree stays as protected as the tree
    return guard(root, given.parent) / given.name


def same_item(origin: Path, target: Path) -> bool:
    """Whether both paths name one item, so a move between them only changes how its name is written.

    A Mac or Windows disk takes "thesis" and "Thesis", or an accent stored in one or in two characters, for one name.
    Compared as text they are two folders, and on a Mac moving the first "into" the second deleted everything in it."""
    from .file_links import one_name
    try:
        return (one_name(origin.name, target.name) and os.path.samefile(origin.parent, target.parent)
                and os.path.samestat(os.lstat(origin), os.lstat(target)))
    except OSError:
        return False


def move_target(root, origin: Path, value) -> tuple[Path, bool]:
    """(the full path a move to `value` ends at, whether that only writes the item's present name differently)."""
    target = item_path(root, value)
    if target.is_dir() and not same_item(origin, target):
        value = guard(root, value) / origin.name  # an existing folder: into it
        target = item_path(root, value)
    if not same_item(origin, target):
        return target, False
    name = Path(str(value).strip()).name  # as asked for: Windows resolves it to the spelling already on the disk
    return (target if name in {"", ".", ".."} else target.with_name(name)), True


def _contains(folder: Path, path: Path) -> bool:
    """Whether `path` lies inside `folder`, judged by the folders themselves and not by how their names are written."""
    for parent in path.parents:
        try:
            if os.path.samefile(parent, folder):
                return True
        except OSError:
            continue
    return False


def place_of(root, path: Path) -> dict | None:
    best = None
    for place in places(root):
        base = Path(place["path"])
        if (path == base or base in path.parents) and (best is None or len(place["path"]) > len(best["path"])):
            best = place
    return best


# ---- entries ------------------------------------------------------------------------------------

def _hidden(path: Path, info) -> bool:
    if path.name.startswith("."):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & (getattr(statmod, "FILE_ATTRIBUTE_HIDDEN", 2) | getattr(statmod, "FILE_ATTRIBUTE_SYSTEM", 4)))


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def open_with(root, path: Path, is_dir: bool) -> str:
    if is_dir:
        return "folder"
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix in {".md", ".markdown"}:
        from .neyvia_notes_tools import notes_folder
        folder = notes_folder(root)
        if folder in path.parents:
            return "notes"
    if media := _media_kind(suffix):
        return media
    if suffix in TEXT_EXT or path.name.lower() in {"readme", "license", "makefile", "dockerfile"}:
        return "text"
    return "none"


def entry(root, path: Path, info=None) -> dict:
    if info is None:
        try:
            info = path.stat()
        except OSError:
            info = path.lstat()  # a link whose target is gone or closed to us is still an item
    is_dir = statmod.S_ISDIR(info.st_mode)
    viewer = open_with(root, path, is_dir)
    return {"name": path.name or str(path), "path": str(path), "kind": "folder" if is_dir else "file",
            "size": None if is_dir else info.st_size, "modified": _iso(info.st_mtime),
            "ext": "" if is_dir else path.suffix.lower().lstrip("."), "openWith": viewer,
            **({"mediaVersion": _media_version(info)} if viewer in {"audio", "video"} else {}),
            "hidden": _hidden(path, info), **({"protected": True} if is_dir and _protected(path) else {})}


def _is_folder(item) -> bool:
    try:
        return item.is_dir()
    except OSError:
        return False  # a link this account may not follow


def list_folder(root, args) -> dict:
    if not args.get("path"):
        return {"ok": True, "path": None, "places": places(root), "entries": []}
    path = guard(root, args["path"])
    if not path.is_dir():
        raise ValueError("That is not a folder")
    show_hidden = bool(args.get("showHidden"))
    find = plain(args.get("find")).strip()  # part of a name: every item of the folder is looked at, however many there are
    rows, hidden, truncated = [], 0, False
    try:
        children = list(os.scandir(path))
    except PermissionError:
        raise ValueError("This folder can't be read: this computer does not give Neyvia access to it") from None
    total = len(children)
    if find:
        children = [item for item in children if find in plain(item.name)]
    # In the order they are shown, so the ones left out of a very large folder are the last ones, not random ones.
    for item in sorted(children, key=lambda item: (not _is_folder(item), item.name.casefold())):
        try:
            info = item.stat(follow_symlinks=True)
        except OSError:
            continue
        child = Path(item.path)
        row = entry(root, child, info)
        if row["hidden"] and not show_hidden:
            hidden += 1
            continue
        if len(rows) >= MAX_ENTRIES:
            truncated = True
            break
        rows.append(row)
    rows.sort(key=lambda row: (row["kind"] != "folder", row["name"].casefold()))
    place = place_of(root, path)
    parent = None if place and os.path.normcase(str(path)) == os.path.normcase(place["path"]) else str(path.parent)
    crumbs, cursor = [], path
    while place:
        crumbs.append({"name": cursor.name if cursor != Path(place["path"]) else place["name"], "path": str(cursor)})
        if os.path.normcase(str(cursor)) == os.path.normcase(place["path"]) or cursor.parent == cursor:
            break
        cursor = cursor.parent
    return {"ok": True, "path": str(path), "parent": parent, "place": place, "crumbs": crumbs[::-1],
            "entries": rows, "hiddenCount": hidden, "truncated": truncated,
            "total": total}  # everything in the folder, hidden items too, whatever was looked for


def closed_to_agents(root, path: Path) -> bool:
    """Whether a file's text is not for a chat: Neyvia's own state (approvals, sign-ins, history) and the part of Home
    that holds this PC's settings and sign-ins. A project or notes folder the person keeps in there stays open."""
    from .native_access import in_control_folder, owns_state
    from .neyvia_devices import _private_place
    if in_control_folder(path.parts, {".agent_control"}) or owns_state(root, path):
        return True
    private = _private_place(path)
    return private is not None and not any(private in (base, *base.parents) and base in path.parents
                                           for base in (Path(place["path"]) for place in places(root)))


def stat_path(root, args, source: str = "ui") -> dict:
    path = guard(root, args["path"])
    if not path.exists():
        raise ValueError("Nothing is at that path")
    row = entry(root, path)
    result = {"ok": True, **row, "mime": mimetypes.guess_type(path.name)[0]}
    if row["kind"] == "folder":
        try:
            result["items"] = sum(1 for _ in os.scandir(path))
        except PermissionError:
            result["items"] = None
    if row["openWith"] == "pdf":
        try:
            from .neyvia_pdf_tools import safe_pdf
            safe_pdf(root, str(path))
            result["pdfApp"] = True  # the PDF app (and its bot side) can read it by path
        except ValueError:
            result["pdfApp"] = False  # shown from the file route; outside the PDF app's folders
    if args.get("preview") and row["kind"] == "file" and row["openWith"] in {"text", "notes"}:
        if source != "ui" and closed_to_agents(root, path):
            result["previewClosed"] = "This file belongs to an app's own settings, sign-ins or history, so its text is only shown to the person."
            return result
        with path.open("rb") as stream:
            data = stream.read(PREVIEW_BYTES + 1)
        from .text_encoding import part
        result["preview"] = part(data[:PREVIEW_BYTES])[0]
        result["previewTruncated"] = len(data) > PREVIEW_BYTES
    return result


# ---- changes (and the one-step undo) ------------------------------------------------------------

def _change_recent(bus, change) -> None:
    """``change`` the list of actions that can be undone by their id, in one step: two windows never lose each other's."""
    with bus.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM state WHERE key=?", (RECENT,)).fetchone()
        rows = change((json.loads(row[0]) if row else None) or [])
        db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (RECENT, json.dumps(rows[-MOST_RECENT:])))


def _remember(root, action: dict) -> str:
    bus, action = bus_for(root), {**action, "at": now(), "id": uuid.uuid4().hex}
    _change_recent(bus, lambda rows: [*rows, action])
    bus.put(LAST, action)
    return action["id"]


def to_undo(root, args=None) -> dict | None:
    """The action undo takes back: the one with this ``actionId``, else the last one. None when there is none any more."""
    bus, wanted = bus_for(root), str((args or {}).get("actionId") or "")
    last = bus.get(LAST)
    if not wanted or last and last.get("id") == wanted:
        return last
    return next((row for row in bus.get(RECENT) or [] if row.get("id") == wanted), None)


def _not_moved_on(root, action: dict) -> None:
    """Refuse to take an action back when what it made or moved has been moved or deleted in Files since. Whatever is at
    that place now is something else, and taking the action back would move or remove that."""
    rows = bus_for(root).get(RECENT) or []
    later = rows[next((number for number, row in enumerate(rows) if row.get("id") == action.get("id")), len(rows)) + 1:]
    if action["op"] == "trash":
        if action.get("bin") and any(row.get("bin") == action["bin"] for row in later):  # its place there was free again
            raise ValueError(f"It is no longer in the {BIN}")
        return
    name = Path(action["to"] if action["op"] == "move" else action["path"])
    place = Path(plain(name))
    for row in later:
        left = row.get("from") or (row["path"] if row["op"] == "trash" else "")
        if left and (place == Path(plain(left)) or Path(plain(left)) in place.parents):
            raise ValueError(f"{name.name} was moved or deleted in Files after that, so this can't be undone on its own. Nothing was changed.")


def _undone(root, action: dict) -> None:
    bus = bus_for(root)
    last = bus.get(LAST)
    if last and last.get("id") == action.get("id"):
        bus.put(LAST, None)
    _change_recent(bus, lambda rows: [row for row in rows if row.get("id") != action.get("id")])


def _not_control(root, *paths: Path, source: str):
    """A chat never creates, moves or deletes anything in a control folder, nor the folder that holds Neyvia's own state."""
    if source == "ui":
        return
    from .native_access import CONTROL_MESSAGE, in_control_folder, owns_state
    for path in paths:
        place = place_of(root, path)
        parts = path.relative_to(place["path"]).parts if place else path.parts
        if in_control_folder(parts) or owns_state(root, path):
            raise ValueError(CONTROL_MESSAGE)


def _approval(root, path: Path, verb: str, source: str):
    """A model moving or deleting outside Neyvia Notes and the workspace asks once per place."""
    if source == "ui":
        return None
    place = place_of(root, path) or {}
    if place.get("kind") in {"notes", "workspace"}:
        return None
    from .neyvia_workspace_tools import workspace_for
    return workspace_for(root).require_approval("files:" + os.path.normcase(place.get("path") or str(path)),
                                                f"Allow models to move and delete files in {place.get('path') or path}",
                                                {"verb": verb, "path": str(path)})


def _relocate(origin: Path, target: Path):
    """Rename in place. Only another disk needs a copy; a rename refused for any other reason changes nothing, where
    falling back to copy-and-delete could delete the only copy."""
    try:
        os.rename(origin, target)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
    else:
        return
    _carry(origin, target)


def _carry(origin: Path, target: Path):
    """Move to another disk: copy everything, compare the names and sizes, and only then delete the original. Whatever
    goes wrong before that takes the copy away again, so nothing is left half moved."""
    from .agent_cleanup import remove_tree
    from .proofs_notes_files import outline
    link, folder = is_link(origin), origin.is_dir() and not is_link(origin)
    try:
        before = outline(origin)
        if link:
            os.symlink(os.readlink(origin), target, target_is_directory=origin.is_dir())
        elif folder:
            target.mkdir()
        else:
            open(target, "xb").close()
    except OSError as error:  # nothing of this move is at the target yet
        raise ValueError(f"Nothing was moved: {error.strerror or error}") from None
    try:
        if folder:
            shutil.copytree(origin, target, symlinks=True, dirs_exist_ok=True)
        elif not link:
            shutil.copy2(origin, target)
        copied = outline(target) or {}
        # Windows copies what a junction shows (pnpm fills node_modules with them) and makes a folder of it. The junction
        # itself is all that is deleted afterwards; the folder it leads to stays.
        odd = next((name for name, what in before.items() if not link and copied.get(name, ())[:2] != what[:2]
                    and not (what[0] == "link" and copied.get(name, ("",))[0] == "folder")), None)
        if odd is not None or outline(origin) != before:
            raise ValueError(f"{Path(odd or origin).name} changed while it was copied to the other disk. "
                             "Close the program that writes there and try again")
    except (OSError, ValueError) as error:
        remove_tree(str(target))
        raise ValueError(f"Nothing was moved: {_copy_error(error)}") from None
    left = remove_tree(str(origin))
    if left and os.path.lexists(origin):  # on a USB disk a Mac removes the "._" companion of a file with it: gone is gone
        raise ValueError(f"{origin.name} was copied to {target}, but the original could not be deleted completely: {left[0]}")


def _copy_error(error) -> str:
    """The first file that could not be copied, and why. shutil.Error holds a list of (from, to, reason)."""
    rows = error.args[0] if isinstance(error, shutil.Error) and error.args else None
    if not isinstance(rows, list) or not rows:
        return getattr(error, "strerror", None) or str(error)
    more = f" (and {len(rows) - 1} more)" if len(rows) > 1 else ""
    reason = re.sub(r"^\[\w+ \d+\] |: '.*$", "", str(rows[0][2]))
    return f"{Path(str(rows[0][0])).name} could not be copied to the other disk{more}: {reason}"


def move(root, args, source) -> dict:
    origin = item_path(root, args["from"])
    if not os.path.lexists(origin):
        raise ValueError("Nothing is at the path to move")
    target, same = move_target(root, origin, args["to"])
    if same and target.name == origin.name:
        raise ValueError("That is already its name and place")
    if not same and origin.is_dir() and not is_link(origin) and _contains(origin, target):
        raise ValueError("A folder can't move inside itself")
    if not same and os.path.lexists(target):
        raise ValueError(f"{target.name} already exists there")
    if not target.parent.is_dir():
        raise ValueError("The destination folder does not exist")
    _not_control(root, origin, target, source=source)
    refusal = _approval(root, origin, "move", source) or _approval(root, target, "move", source)
    if refusal:
        return refusal
    _relocate(origin, target)
    action = _remember(root, {"op": "move", "from": str(origin), "to": str(target), "by": source})
    from .folder_moves import moved
    moved(root, origin, target, by_person=source == "ui")
    return {"ok": True, "from": str(origin), "to": str(target), "entry": entry(root, target), "actionId": action}


def mkdir(root, args, source) -> dict:
    if source != "ui":
        from .folder_rights import refuse_reader
        refuse_reader(root)
    path = guard(root, args["path"])
    if path.exists():
        raise ValueError(f"{path.name} already exists")
    if not path.parent.is_dir():
        raise ValueError("The parent folder does not exist")
    _not_control(root, path, source=source)
    path.mkdir()
    action = _remember(root, {"op": "mkdir", "path": str(path), "by": source})
    return {"ok": True, "entry": entry(root, path), "actionId": action}


def _size(path: Path) -> int:
    if is_link(path):
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
        if total > MAX_TRASH_BYTES:
            break
    return total


def _is_place(root, path: Path) -> bool:
    """A place itself, however its name is written. A link to one is only a shortcut, unless a project was added by it."""
    if is_link(path):
        return any(same_item(path, Path(project["path"]).expanduser())
                   for project in bus_for(root).get("projects", {}).values() if project.get("path"))
    for place in places(root):
        try:
            if os.path.samefile(path, place["path"]):
                return True
        except OSError:
            continue
    return False


def trash(root, args, source) -> dict:
    path = item_path(root, args["path"])
    if not os.path.lexists(path):
        raise ValueError("Nothing is at that path")
    if _is_place(root, path):
        raise ValueError("A place itself (Home, the workspace, a project) can't be deleted from Files")
    _not_control(root, path, source=source)
    refusal = _approval(root, path, "trash", source)
    if refusal:
        return refusal
    if sys.platform != "darwin" and _size(path) > MAX_TRASH_BYTES:  # a Mac's Trash has no size limit
        raise ValueError("This is over 2 GB and might not fit in the Recycle Bin; delete it in Explorer instead")
    binned = recycle(path)
    if os.path.lexists(path):
        raise RuntimeError(f"{SYSTEM} did not move it to the {BIN}")
    if sys.platform == "win32":
        binned = next((record["data"] for record in bin_records(path)), None)  # the newest one that came from here
    action = _remember(root, {"op": "trash", "path": str(path), "by": source, **({"bin": str(binned)} if binned else {})})
    return {"ok": True, "path": str(path), "recycled": True, "actionId": action}


def undo(root, args, source) -> dict:
    last = to_undo(root, args)
    if not last:
        raise ValueError(GONE if args.get("actionId") else "Nothing to undo")
    _not_moved_on(root, last)
    _not_control(root, *(Path(last[key]) for key in ("from", "to", "path") if last.get(key)), source=source)
    op = last["op"]
    if last.get("by") == "ui" and source != "ui":
        # What the person did themselves is asked about each time and everywhere, also where models may delete: a note
        # they deleted must not come back because a chat pressed Undo.
        from .neyvia_workspace_tools import workspace_for
        name = Path(last.get("path") or last["from"]).name
        done = {"move": "your move", "mkdir": "your new folder", "trash": "your deletion"}.get(op, "your last change")
        refusal = workspace_for(root).require_approval(
            "files:undo:" + hashlib.sha256(json.dumps(last, sort_keys=True).encode()).hexdigest(),
            f"Let a chat undo {done}: {name}", {"verb": "undo", "path": str(last.get("path") or last["from"])})
        if refusal:
            return refusal
    elif op != "mkdir":
        # Taking an action back moves or deletes too, so an agent needs the same permission for it. Its own new folder
        # is the exception: making it needed none, and only an empty folder is removed.
        for value in (last.get("from"), last.get("to"), last.get("path")):
            refusal = _approval(root, Path(value), "undo", source) if value else None
            if refusal:
                return refusal
    if op == "move":
        origin, target = Path(last["to"]), Path(last["from"])
        if not os.path.lexists(origin):
            raise ValueError(f"{origin.name} is no longer where it was moved")
        if os.path.lexists(target) and not same_item(origin, target):
            raise ValueError(f"Something new is at {target}; undo would overwrite it")
        if not target.parent.is_dir():
            raise ValueError(f"The folder {target.name} came from is gone, so it stays where it is now")
        _relocate(origin, target)
        from .folder_moves import moved
        moved(root, origin, target, by_person="ui" in (source, last.get("by")))
        message = f"Moved {target.name} back"
    elif op == "mkdir":
        path = Path(last["path"])
        if path.exists():
            if any(path.iterdir()):
                raise ValueError(f"{path.name} is no longer empty; it stays")
            path.rmdir()
        message = f"Removed the new folder {path.name}"
    elif op == "trash":
        restore(Path(last["path"]), last.get("bin"))
        message = f"Restored {Path(last['path']).name} from the {BIN}"
    else:
        raise ValueError("Unknown last action")
    _undone(root, last)
    return {"ok": True, "undone": op, "message": message, "action": last}


# ---- Recycle Bin --------------------------------------------------------------------------------

def _mac_trash(path: Path) -> Path | None:
    """Put one item in the Trash with macOS's own call (NSFileManager), and return where it is now. The system picks the
    disk's own Trash and a free name there, and refuses where a disk has none, so nothing is ever deleted for good."""
    import ctypes
    pointer, text, number, flag = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_ubyte
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ctypes.CDLL("/System/Library/Frameworks/Foundation.framework/Foundation")  # brings NSFileManager
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    for function, result, arguments in (
            (objc.objc_getClass, pointer, [text]), (objc.sel_registerName, pointer, [text]),
            (objc.objc_autoreleasePoolPush, pointer, []), (objc.objc_autoreleasePoolPop, None, [pointer]),
            (core.CFURLCreateFromFileSystemRepresentation, pointer, [pointer, text, number, flag]),
            (core.CFURLGetFileSystemRepresentation, flag, [pointer, flag, text, number]),
            (core.CFErrorCopyDescription, pointer, [pointer]), (core.CFRelease, None, [pointer]),
            (core.CFStringGetCString, flag, [pointer, text, number, ctypes.c_uint32])):
        function.restype, function.argtypes = result, arguments
    ask = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(pointer, pointer, pointer))
    put = ctypes.cast(objc.objc_msgSend, ctypes.CFUNCTYPE(ctypes.c_bool, pointer, pointer, pointer,
                                                         ctypes.POINTER(pointer), ctypes.POINTER(pointer)))
    raw, landed, error, buffer = os.fsencode(path), pointer(), pointer(), ctypes.create_string_buffer(4096)
    pool = objc.objc_autoreleasePoolPush()
    url = core.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), path.is_dir() and not path.is_symlink())
    try:
        if not url:
            raise ValueError("Nothing was deleted: macOS could not read this name")
        manager = ask(objc.objc_getClass(b"NSFileManager"), objc.sel_registerName(b"defaultManager"))
        if not put(manager, objc.sel_registerName(b"trashItemAtURL:resultingItemURL:error:"), url,
                   ctypes.byref(landed), ctypes.byref(error)):
            if error:
                detail = core.CFErrorCopyDescription(error)
                core.CFStringGetCString(detail, buffer, len(buffer), 0x08000100)  # UTF-8
                core.CFRelease(detail)
            raise ValueError("Nothing was deleted: " + (buffer.value.decode("utf-8", "replace") or "macOS could not use the Trash"))
        if landed and core.CFURLGetFileSystemRepresentation(landed, True, buffer, len(buffer)):
            return Path(os.fsdecode(buffer.value))
        return None
    finally:
        if url:
            core.CFRelease(url)
        objc.objc_autoreleasePoolPop(pool)


def recycle(path: Path) -> Path | None:
    """Put the item in the bin. Returns where it is now on a Mac; Windows keeps its own record of that (bin_records)."""
    if sys.platform == "darwin":
        return _mac_trash(path)
    if sys.platform != "win32":
        try:
            from send2trash import send2trash
        except ImportError:
            raise ValueError("No Recycle Bin is available on this system; nothing was deleted") from None
        send2trash(str(path))
        return
    import ctypes
    from ctypes import wintypes
    drive = path.anchor
    if ctypes.windll.kernel32.GetDriveTypeW(drive) != 3 or not Path(drive, "$Recycle.Bin").is_dir():
        raise ValueError("This drive has no Recycle Bin; nothing was deleted")

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    source = ctypes.create_unicode_buffer(str(path) + "\0")  # double-null terminated list
    # FO_DELETE with FOF_ALLOWUNDO (Recycle Bin), quiet, and a warning instead of a silent permanent delete.
    operation = SHFILEOPSTRUCTW(None, 3, ctypes.cast(source, wintypes.LPCWSTR), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000, False, None, None)
    code = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if code or operation.fAnyOperationsAborted:
        raise RuntimeError(f"Windows could not move it to the Recycle Bin (code {code})")


def parse_recycle_info(data: bytes) -> dict:
    """Read a Recycle Bin `$I` record: original path, size and deletion time (Vista+ v1 and Windows 10+ v2)."""
    version, size, filetime = struct.unpack_from("<qqq", data, 0)
    if version == 2:
        (length,) = struct.unpack_from("<i", data, 24)
        original = data[28:28 + length * 2].decode("utf-16-le")
    elif version == 1:
        original = data[24:24 + 520].decode("utf-16-le")
    else:
        raise ValueError("Unknown Recycle Bin record")
    from .proofs_notes_files import check_recycle_record
    return check_recycle_record(data, {"path": original.split("\0", 1)[0], "size": size, "deleted": filetime})


def bin_records(path: Path) -> list[dict]:
    rows = []
    base = Path(path.anchor, "$Recycle.Bin")
    for owner in (base.iterdir() if base.is_dir() else []):
        try:
            infos = list(owner.glob("$I*"))
        except OSError:
            continue
        for info in infos:
            try:
                record = parse_recycle_info(info.read_bytes())
            except (OSError, ValueError, struct.error):
                continue
            if os.path.normcase(record["path"]) == os.path.normcase(str(path)):
                rows.append({**record, "info": info, "data": owner / ("$R" + info.name[2:])})
    return sorted(rows, key=lambda row: row["deleted"], reverse=True)


def in_bin(path: Path, binned: str | None = None) -> list[dict]:
    """What Windows' bin still holds from this path, newest first; with ``binned`` only that one item. Two files deleted
    from one place have the same path in the bin."""
    return [record for record in bin_records(path) if os.path.lexists(record["data"])
            and (not binned or os.path.normcase(str(record["data"])) == os.path.normcase(binned))]


def binned_items(root, path: Path) -> list[Path]:
    """Where the item last deleted from `path` is now: from Windows' own records, or the place the Mac's Trash gave it."""
    if sys.platform == "win32":
        return [record["data"] for record in bin_records(path)]
    bus = bus_for(root)
    for last in (bus.get(LAST) or {}, *reversed(bus.get(RECENT) or [])):
        if last.get("bin") and last.get("path") == str(path):
            return [Path(last["bin"])]
    return []


def restore(path: Path, binned: str | None = None):
    if os.path.lexists(path):
        raise ValueError(f"Something new is at {path}; restore it from the {BIN} by hand")
    if sys.platform != "win32":
        if not binned:
            raise ValueError("Neyvia does not know where it went; restore it from the system trash by hand")
        if not path.parent.is_dir():
            raise ValueError(f"Its old folder is gone; restore it from the {BIN} by hand")
        try:
            _relocate(Path(binned), path)
        except FileNotFoundError:
            raise ValueError(f"It is no longer in the {BIN}") from None
        except PermissionError:
            raise ValueError(f"{SYSTEM} did not let Neyvia take it out of the {BIN}. Open the {BIN} and move "
                             f"{Path(binned).name} back to {path.parent}.") from None
        return
    for record in in_bin(path, binned):
        if not path.parent.is_dir():
            raise ValueError("Its old folder is gone; restore it from the Recycle Bin by hand")
        _relocate(record["data"], path)
        record["info"].unlink(missing_ok=True)  # the bin's index entry for the item just restored
        return
    raise ValueError("It is no longer in the Recycle Bin")


# ---- one entry point for both sides ------------------------------------------------------------

def _call_files_unchecked(root, name: str, args: dict, source: str = "model") -> dict:
    from .neyvia_workspace_tools import workspace_for
    if source != "ui" and workspace_for(root).backend is None and os.environ.get("NEYVIA_UI_BACKEND_URL"):
        from .neyvia_ui_client import call_tool
        return call_tool("files." + name, args)
    if name == "list":
        return list_folder(root, args)
    if name == "stat":
        return stat_path(root, args, source)
    if name == "move":
        result = move(root, args, source)
    elif name == "mkdir":
        result = mkdir(root, args, source)
    elif name == "trash":
        result = trash(root, args, source)
    elif name == "undo":
        result = undo(root, args, source)
    else:
        raise ValueError("Unknown Files action")
    if result.get("ok") and source != "ui":
        result["event"] = bus_for(root).emit("files.changed", {"op": name, "by": source,
                                                                "paths": [str(value) for value in (args.get("from"), args.get("to"), args.get("path")) if value]})
    return result


def call_files(root, name: str, args: dict, source: str = "model") -> dict:
    from .neyvia_workspace_tools import workspace_for
    if source != "ui" and workspace_for(root).backend is None and os.environ.get("NEYVIA_UI_BACKEND_URL"):
        return _call_files_unchecked(root, name, args, source)
    from .proofs_notes_files import before, after
    tool = "neyvia.files." + name
    capture = before(tool, args, root)
    result = _call_files_unchecked(root, name, args, source)
    after(tool, args, result, root, capture)
    return result


def _range_spec(header):
    """Parse one supported range; ignore malformed or unsupported headers."""
    match = re.fullmatch(r"bytes=([0-9]*)-([0-9]*)", str(header or "").strip(), re.I)
    if not match or not any(match.groups()):
        return None
    try:
        first, last = (int(value) if value else None for value in match.groups())
    except ValueError:
        return None
    if first is not None and last is not None and last < first:
        return None
    return first, last


def byte_range(header, size):
    """(start, end) inclusive for a single "bytes=a-b" / "bytes=a-" / "bytes=-n" Range header, None for the whole file."""
    spec = _range_spec(header)
    if spec is None or size <= 0:
        return None
    first, last = spec
    if first is None:
        start, end = max(0, size - last), size - 1
    else:
        start, end = first, min(last, size - 1) if last is not None else size - 1
    return (start, end) if 0 <= start <= end else None


def serve_raw(root, handler, parsed):
    """Quick look bytes for images, PDFs and videos (authenticated, sandboxed, never HTML). Videos answer Range
    requests (206) so the player can start at once and seek without reading the whole file."""
    from urllib.parse import parse_qs
    from .web_backend import _apply_security_headers, _send_cors_headers
    query = parse_qs(parsed.query)
    path = guard(root, (query.get("path") or [""])[0], read_media=True)
    kind = open_with(root, path, path.is_dir())
    if not path.is_file() or kind not in {"image", "pdf", "video", "audio"}:
        raise ValueError("Quick look serves images, PDFs, video and audio only")
    mime = AUDIO_EXT[path.suffix.lower()] if kind == "audio" else "application/pdf" if kind == "pdf" else VIDEO_EXT.get(path.suffix.lower()) if kind == "video" else (mimetypes.guess_type(path.name)[0] or "application/octet-stream")
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        size = info.st_size
        media = media_file(path, info)
        expected_version = (query.get("version") or [""])[0]
        if expected_version and (not media or expected_version != media["version"]):
            from .web_backend import _json_response
            _json_response(handler, 409, {"ok": False, "error": "This media file changed. Open it again to load the new version."})
            return
        range_header = handler.headers.get("Range")
        span = byte_range(range_header, size)
        if _range_spec(range_header) is not None and span is None:
            handler.send_response(416)
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.send_header("Content-Length", "0")
            _send_cors_headers(handler)
            _apply_security_headers(handler)
            handler.end_headers()
            return
        start, end = span or (0, size - 1)
        handler.send_response(206 if span else 200)
        handler.send_header("Content-Type", mime)
        handler.send_header("Content-Length", str(max(0, end - start + 1)))
        handler.send_header("Accept-Ranges", "bytes")
        if span:
            handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        handler.send_header("Cache-Control", "private, no-store")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'")
        _send_cors_headers(handler)
        _apply_security_headers(handler)
        handler.end_headers()
        if not span:
            shutil.copyfileobj(stream, handler.wfile, 128 * 1024)
            return
        stream.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = stream.read(min(left, 256 * 1024))
            if not chunk:
                break
            handler.wfile.write(chunk)
            left -= len(chunk)
