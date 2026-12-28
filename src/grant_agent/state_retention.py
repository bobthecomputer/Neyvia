"""How long Neyvia keeps its own working records, and what happens to them after that.

One step of the clean-up sweep (``agent_cleanup.sweep``), which decides when it runs. Nothing here touches a chat, a
memory, a record another record cites, or work a person or an agent made. It goes in small batches with rests between
them, so a large backlog never takes over the disk; what is left when the time is up waits for the next sweep.

What goes away by itself, and why it can:
  - tool receipts whose time is up (``tool_receipts``), and receipts of background model calls that failed;
  - window events older than their use (``UICommandBus.prune``);
  - copies: a terminal's copied program, a read-only copy of a project whose turn died, a thumbnail, a manual pinned for
    a chat that has been quiet for two months, a replaced app build, what an agent saw in apps and pictures two weeks ago;
  - a picture copy no chat moment points at, to the Recycle Bin or Trash: its original may be gone;
  - words typed in the file editor and never saved, three months after they were last changed (file_drafts.py);
  - in a saved version that was beaten, the files a package manager or a compiler makes again;
  - the copy earlier versions made of every chat they listed, when nobody opened that chat here and the chat itself is
    still complete in its own app (``connected_recall.drop_unopened_copy`` reads it through before anything goes).
The file of window events gets smaller once most of it is empty (``UICommandBus.shrink``).
What gets smaller: turn records older than two weeks and the other files of beaten versions are stored compressed by
the system (Windows or macOS). They keep their path, and every program reads them as before.
What goes only when the person asks (``old_versions``): the files of saved versions that were beaten and are neither
delivered nor the newest. They can be the only copy of an earlier page, game or document.
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import file_drafts
from .state_recovery import read_saved

log = logging.getLogger(__name__)
EVERY_SECONDS = 6 * 3600
SECONDS = 900                  # the longest one run works, rests included
BATCH = 50
BUSY_SHARE = 0.25              # work at most this share of the time
SEEN_DAYS = 14                 # what an agent saw in an app, a picture or a file; it looks again when it needs to
# (kind, folder, names, days after the last change inside)
COPIES = (
    ("terminal-copy", ".agent_control/limits-terminal/.agent_control/private-conpty", r"[0-9a-f]{32}", 1),
    ("terminal-copy", ".agent_control/private-conpty", r"[0-9a-f]{32}", 1),
    ("read-copy", ".agent_control/read_only_workspaces", r"neyvia-readonly-[a-z0-9_]{8}", 2),
    ("thumbnail", ".agent_control/run-view/thumbs", r"[0-9a-f]{24}\.webp", 60),
    ("guide-copy", ".neyvia/manual-session-pins", r"[0-9a-f]{64}", 60),
    ("unsaved-words", file_drafts.FOLDER, file_drafts.NAME, file_drafts.DAYS),
    ("unsaved-words", file_drafts.FOLDER, r"\.[0-9a-f]{32}\.json\.\w+\.tmp", 1),  # half written when the power went
    # What agents saw while they worked: pictures of app windows, frames of a video, the text read from both and the
    # observations a later look is compared with. The record of what an agent did is kept apart (receipts.jsonl).
    ("window-picture", ".neyvia/cua/frames", r"s-[0-9a-f]{24}-\d+\.png", SEEN_DAYS),
    ("picture-reading", ".neyvia/cua/adaptation/visual", r"visual-\w+", SEEN_DAYS),
    ("picture-reading", ".neyvia/perception-visual", r"visual-\w+", SEEN_DAYS),
    ("picture-reading", ".neyvia/cua/adaptation/visual/cache", r"[0-9a-f]{64}\.json", SEEN_DAYS),
    ("picture-reading", ".neyvia/perception-visual/cache", r"[0-9a-f]{64}\.json", SEEN_DAYS),
    ("picture-reading", ".neyvia/perception-visual/local", r"[\w.+-]+\.json", SEEN_DAYS),
    ("picture-reading", ".neyvia/perception-video", r"frame-\w+", SEEN_DAYS),
    ("observation", ".neyvia/perception/manual-state", r"[0-9a-f]{32}\.json", SEEN_DAYS),
    ("observation", ".neyvia/cua-state/manual-state", r"[0-9a-f]{32}\.json", SEEN_DAYS),
)
BINNED = {"picture-copy"}      # can be the last copy there is, so it goes where it can be brought back from
PICTURES, PICTURE_DAYS = ".agent_control/run-view/media", 30
APP_BUILDS, APP_BUILDS_KEPT = ".agent_control/desktop-updates", 3
RECORDS = (".agent_control/chat_streams", ".agent_control/chat_changes", ".agent_control/chat_runs", ".agent_control/runtime_compartments")
RECORD_DAYS, RECORD_MIN_BYTES = 14, 64 * 1024
MODEL_RECEIPTS, MODEL_RECEIPT_DAYS = ".neyvia/autopilot-model", 30
EVENTS = ".agent_control/ui_commands.sqlite3"
CHAT_COPIES = ".agent_control/continuity"
WORDS = {"tool-receipt": ("old tool receipt", "old tool receipts"), "window-event": ("old window event", "old window events"),
         "model-receipt": ("receipt of a failed model call", "receipts of failed model calls"),
         "beaten-version": ("beaten saved version", "beaten saved versions"),
         "rebuilt-file": ("rebuildable file of a beaten version", "rebuildable files of beaten versions"),
         "packed-version": ("file of a beaten version", "files of beaten versions"),
         "packed-record": ("old turn record", "old turn records"),
         "terminal-copy": ("copied terminal program", "copied terminal programs"),
         "read-copy": ("left-over read-only copy", "left-over read-only copies"), "thumbnail": ("old thumbnail", "old thumbnails"),
         "guide-copy": ("guide copy of a quiet chat", "guide copies of quiet chats"),
         "unsaved-words": ("old text you never saved", "old texts you never saved"),
         "window-picture": ("old picture of an app window", "old pictures of app windows"),
         "picture-reading": ("old reading of a picture", "old readings of pictures"),
         "observation": ("old observation by an agent", "old observations by agents"),
         "chat-copy": ("copy of a chat nobody opened here", "copies of chats nobody opened here"),
         "event-space": ("window event file made smaller", "window event files made smaller"),
         "picture-copy": ("unused picture copy", "unused picture copies"), "app-build": ("replaced app build", "replaced app builds")}


class _Job:
    """One run over one state folder: what it found, when to rest and when to stop. ``dry`` only looks."""
    def __init__(self, root: Path, now: float, seconds: float, rest: Callable[[float], object], stop: Callable[[], bool], dry: bool):
        self.root, self.now, self.rest, self.stop, self.dry = root, now, rest, stop, dry
        self.end, self.rows, self.count, self.turn = time.monotonic() + seconds, {}, 0, time.monotonic()

    def left(self) -> float:
        return self.end - time.monotonic()

    def over(self) -> bool:
        return self.stop() or self.left() <= 0

    def add(self, kind: str, folder: str, size: int | None, count: int = 1, holds: int = 0) -> None:
        if size is None or not count:
            return
        row = self.rows.setdefault(kind, {"kind": kind, "path": str(self.root / folder), "bytes": 0, "count": 0, "holds": 0,
                                          "how": "packed" if kind.startswith("packed-") else
                                                 "recycle bin" if kind in BINNED else "deleted",
                                          "reason": "stored compressed, same path and same content" if kind.startswith("packed-")
                                          else "the chat itself is still complete in its own app" if kind == "chat-copy"
                                          else "empty space inside the file, given back to the disk" if kind == "event-space"
                                          else "Neyvia's own record, its time is up"})
        row["bytes"] += size
        row["count"] += count
        row["holds"] += holds

    def more(self) -> bool:
        """One item is done. False when there is no time for another."""
        self.count += 1
        if self.count % BATCH == 0:
            if not self.dry:
                self.rest((time.monotonic() - self.turn) * (1 - BUSY_SHARE) / BUSY_SHARE)
            self.turn = time.monotonic()
        return not self.over()

    def delete(self, kind: str, folder: str, path: str, days: float) -> bool:
        """Delete a file or folder in which nothing changed for ``days``; returns ``more()``."""
        from . import agent_cleanup
        size = agent_cleanup.measure(path, 5)
        if not size["partial"] and size["newest"] <= self.now - days * 86400 and (
                self.dry or (agent_cleanup.recycle(path) if kind in BINNED else not agent_cleanup.remove_tree(path))):
            self.add(kind, folder, size["bytes"])
        return self.more()


def _entries(folder: Path) -> list[os.DirEntry]:
    from .agent_cleanup import _is_link
    if _is_link(str(folder)):
        return []
    try:
        with os.scandir(folder) as found:
            return [entry for entry in found if not entry.is_symlink() and not entry.is_junction()]
    except OSError:
        return []


def _copies(job: _Job) -> None:
    for kind, folder, names, days in COPIES:
        for entry in _entries(job.root / folder):
            if re.fullmatch(names, entry.name) and entry.stat().st_mtime < job.now - days * 86400:
                if not job.delete(kind, folder, entry.path, days):
                    return


def _pictures(job: _Job) -> None:
    """A picture copy stays while a chat moment points at it. A chat that shows one of the others copies its original
    again."""
    old = [entry for entry in _entries(job.root / PICTURES) if entry.stat().st_mtime < job.now - PICTURE_DAYS * 86400]
    if not old:
        return
    cited: set[str] = set()
    for index in _entries(job.root / ".agent_control/run-view/story-media"):
        try:
            cited.update(str(known.get("snapshot")) for known in json.loads(Path(index.path).read_text(encoding="utf-8")).values())
        except (OSError, ValueError, AttributeError):
            return  # an index that cannot be read may point at any of them
    for entry in old:
        if entry.name not in cited and not job.delete("picture-copy", PICTURES, entry.path, PICTURE_DAYS):
            return


def _model_receipts(job: _Job) -> None:
    """The receipt of an answer stays, a recap or a decision may point at it. A failed call answered nothing."""
    for entry in _entries(job.root / MODEL_RECEIPTS):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", entry.name) or entry.stat().st_mtime >= job.now - MODEL_RECEIPT_DAYS * 86400:
            continue
        try:
            failed = json.loads(Path(entry.path).read_text(encoding="utf-8")).get("status") == "failed"
        except (OSError, ValueError, AttributeError):
            continue
        if failed and not job.delete("model-receipt", MODEL_RECEIPTS, entry.path, MODEL_RECEIPT_DAYS):
            return


def _app_builds(job: _Job) -> None:
    for port in _entries(job.root / APP_BUILDS):
        if not re.fullmatch(r"port-\d+", port.name):
            continue
        builds = sorted((entry for entry in _entries(Path(port.path)) if re.fullmatch(r"\d{8}-\d{6}", entry.name)),
                        key=lambda entry: entry.name, reverse=True)
        named = ""
        for note in _entries(Path(port.path)):
            if note.name.endswith(".json"):
                try:
                    named += Path(note.path).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    named += " ".join(build.name for build in builds)
        for build in builds[APP_BUILDS_KEPT:]:
            if build.name not in named and not job.delete("app-build", APP_BUILDS, build.path, 1):
                return


def _packed(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_COMPRESSED
                or getattr(info, "st_flags", 0) & getattr(stat, "UF_COMPRESSED", 0x20))


def _pack_mac(path: str) -> int | None:
    """macOS keeps a compressed file as an ordinary one that every program reads as before; only its own ditto writes
    one, while unpacking an archive. The copy replaces the file once it is proved to be the same."""
    import filecmp
    import subprocess
    info = os.stat(path)
    if info.st_nlink > 1 or _packed(info):                               # shared with another name: a copy would use more
        return None
    with tempfile.TemporaryDirectory(prefix="neyvia-pack-") as work:       # agent_cleanup.OWN_TEMP knows the name
        archive, out = os.path.join(work, "a"), os.path.join(work, "out")
        for command in (["-c", "-z", path, archive], ["-x", "-z", "--hfsCompression", archive, out]):
            if subprocess.run(["/usr/bin/ditto", *command], capture_output=True, timeout=300, stdin=subprocess.DEVNULL).returncode:
                return None
        made = os.path.join(out, os.path.basename(path))
        if not os.path.isfile(made) or not filecmp.cmp(path, made, shallow=False):
            return None
        os.chmod(made, stat.S_IMODE(info.st_mode))
        os.utime(made, ns=(info.st_atime_ns, info.st_mtime_ns))
        saved, now = (info.st_blocks - os.stat(made).st_blocks) * 512, os.stat(path)
        if saved <= 0 or (now.st_ino, now.st_size, now.st_mtime_ns) != (info.st_ino, info.st_size, info.st_mtime_ns):
            return None
        try:
            os.replace(made, path)
        except OSError:                                                  # the records are kept on another disk
            return None
    return saved


def pack(path: str) -> int | None:
    """Let the system store one file compressed; the bytes saved, None where the disk cannot do that."""
    if sys.platform == "darwin":
        return _pack_mac(path)
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.HANDLE]
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                       wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetCompressedFileSizeW.restype = wintypes.DWORD

    def stored() -> int:
        high = wintypes.DWORD()
        low = kernel.GetCompressedFileSizeW(path, ctypes.byref(high))
        return (high.value << 32) + low
    before, mode = stored(), os.stat(path).st_mode
    if not mode & stat.S_IWRITE:
        os.chmod(path, stat.S_IWRITE)                                    # a read-only file cannot be opened for this
    handle = kernel.CreateFileW(path, 0xC0000000, 7, None, 3, 0, None)   # read and write, shared, must exist
    try:
        if handle == wintypes.HANDLE(-1).value:
            return None
        wanted, done = wintypes.USHORT(1), wintypes.DWORD()              # COMPRESSION_FORMAT_DEFAULT
        if not kernel.DeviceIoControl(handle, 0x9C040, ctypes.byref(wanted), 2, None, 0, ctypes.byref(done), None):
            return None                                                  # FSCTL_SET_COMPRESSION: not an NTFS disk
    finally:
        if handle != wintypes.HANDLE(-1).value:
            kernel.CloseHandle(handle)
        if not mode & stat.S_IWRITE:
            os.chmod(path, stat.S_IREAD)
    return max(0, before - stored())


def _records(job: _Job) -> None:
    from . import agent_cleanup
    held, looked = set(), 0.0
    for folder in RECORDS:
        for entry in _entries(job.root / folder):
            info = entry.stat()
            if (entry.is_file() and info.st_size >= RECORD_MIN_BYTES and info.st_mtime < job.now - RECORD_DAYS * 86400
                    and not _packed(info)):
                if sys.platform == "darwin" and not job.dry:
                    # The file is replaced there, so one that a program still has open is left for a later sweep.
                    if time.monotonic() - looked > 10:
                        places, looked = agent_cleanup._open_places(), time.monotonic()
                        if places is None:
                            raise RuntimeError("open files couldn't be checked, so old turn records were left as they are")
                        held = {place for _pid, place in places}
                    if agent_cleanup._place(entry.path) in held:
                        continue
                job.add("packed-record", folder, 0 if job.dry else pack(entry.path), holds=info.st_size)
                if not job.more():
                    return


def _receipts(job: _Job) -> bool:
    from . import tool_receipts
    if not tool_receipts.folder(job.root).is_dir():
        return True
    from .native_tools import NativeToolRegistry
    with tempfile.TemporaryDirectory(prefix="neyvia-tools-", ignore_cleanup_errors=True) as scratch:  # it makes its stores
        reads = [name for name, spec in NativeToolRegistry(scratch)._specs.items() if spec.mutability_class == "read"]
    done = tool_receipts.sweep(job.root, reads=reads, now=job.now, stop=job.stop, seconds=job.left(), rest=job.rest, dry=job.dry)
    job.add("tool-receipt", ".agent_control/tool_receipts", done["bytes"], done["removed"])
    return done["finished"]


def _events(job: _Job) -> None:
    from .ui_command_bus import bus_for, prunable
    if not (job.root / EVENTS).is_file():
        return
    if job.dry:
        return job.add("window-event", EVENTS, 0, prunable(job.root / EVENTS, job.now))
    while not job.over():
        began = time.monotonic()
        removed = bus_for(job.root).prune(job.now)
        if not removed:
            break
        job.add("window-event", EVENTS, 0, removed)
        job.rest((time.monotonic() - began) * (1 - BUSY_SHARE) / BUSY_SHARE)
    before, more = (job.root / EVENTS).stat().st_size, True
    while more and not job.over():
        began = time.monotonic()
        more = bus_for(job.root).shrink()
        job.rest((time.monotonic() - began) * (1 - BUSY_SHARE) / BUSY_SHARE)
    freed = before - (job.root / EVENTS).stat().st_size
    if freed >= 1024 * 1024:
        job.add("event-space", EVENTS, freed)


def _chat_copies(job: _Job) -> bool:
    """Only the running service can read the chats, so without it nothing is looked at."""
    from .agent_cleanup import measure, remove_tree
    from .connected_recall import GONE, drop_unopened_copy
    from .connected_sessions.broker import loaded_broker
    from .continuity_capsule import ContinuityCapsule
    copies = {entry.name for entry in _entries(job.root / CHAT_COPIES)}
    for name in copies:
        if name.endswith(GONE) and not job.dry:  # Neyvia was closed while it removed this one
            remove_tree(str(job.root / CHAT_COPIES / name))
    broker = loaded_broker(job.root) if copies else None
    if broker is None:
        return True
    for chat in broker.list_sessions(limit=None, include_harness=True, include_archived=True, observe=False)["sessions"]:
        if job.over():
            return False
        cwd, identity = chat.get("cwd"), chat["id"]
        if chat["app"] == "neyvia" or not cwd or chat.get("status") not in {"idle", "failed", "interrupted", "unknown"}:
            continue
        folder = ContinuityCapsule(cwd, identity, state_root=job.root).directory
        if folder.name not in copies or broker.opened_here(identity):
            continue
        began, size = time.monotonic(), measure(str(folder), 5)["bytes"]
        try:
            if drop_unopened_copy(broker.root, broker._adapter(chat["app"]), identity, cwd, dry=job.dry):
                job.add("chat-copy", CHAT_COPIES, size)
        except Exception as error:  # noqa: BLE001 - a chat that cannot be read right now keeps its copy, and holds up no other
            log.info("The copy of chat %s stays, its original could not be read: %s", identity, type(error).__name__)
        if not job.dry:
            job.rest((time.monotonic() - began) * (1 - BUSY_SHARE) / BUSY_SHARE)
    return True


def _versions(job: _Job, remove: bool = False) -> None:
    from . import best_so_far
    for found in best_so_far.thin(best_so_far.store_in(job.root), remove=remove, now=job.now, dry=job.dry):
        for kind, (count, size, holds) in found.items():
            job.add(kind, "intent-versions", size, count, holds)
        if not job.more():
            return


def run(root: Any, *, force: bool = False, dry: bool = False, old_versions: bool = False, now: float | None = None,
        seconds: float = SECONDS, stop: Callable[[], bool] = lambda: False, rest: Callable[[float], object] = time.sleep) -> list[dict[str, Any]]:
    """Go through one state folder; one row per kind of record: how many went and how many bytes that gave back.
    ``dry`` changes nothing and says what would go (receipts are judged by name and date only, so a failed one is
    counted although it stays). ``old_versions``: the person asked for the files of beaten versions to go."""
    root, now = Path(root).resolve(), time.time() if now is None else now
    stamp = root / ".agent_control" / "retention.json"
    if not stamp.parent.is_dir():
        return []
    try:
        # Which kinds the person wants kept is lost with a damaged note, so all of them stay until they say otherwise.
        last = read_saved(stamp, root, "The note of which records you want kept could not be read, so Neyvia keeps them all.",
                          instead={"keep": ["window-event", "tool-receipt"]}) or {}
    except OSError:
        return []  # cannot be read right now: nothing is thrown away before that is known
    if not force and not dry and 0 <= now - float(last.get("at") or 0) < EVERY_SECONDS:
        return []
    keep = [str(kind) for kind in last.get("keep") or []]  # kinds the person wants kept on this PC, whatever their age
    job, finished, problems = _Job(root, now, seconds, rest, stop, dry), True, []
    held = {_events: "window-event", _receipts: "tool-receipt"}
    for step in (lambda each: _versions(each, old_versions), _copies, _pictures, _model_receipts, _app_builds, _events, _records, _receipts, _chat_copies):
        if held.get(step) in keep:
            continue
        if job.over():
            finished = False
            break
        try:
            finished = step(job) is not False and finished
        except Exception as error:  # noqa: BLE001 - one store that cannot be read never keeps the others growing
            problems.append(f"{type(error).__name__}: {error}"[:200])
    rows = list(job.rows.values())
    if not dry:
        from .agent_cleanup import _write_json
        _write_json(stamp, {"at": now, "finished": finished and not problems and not job.over(), "problems": problems,
                            "last": [{key: row[key] for key in ("kind", "count", "bytes")} for row in rows],
                            **({"keep": keep} if keep else {})})
    return rows


def old_versions(root: Any) -> dict[str, int]:
    """What asking for it would remove: beaten versions, and the bytes their own files give back."""
    job = _Job(Path(root).resolve(), time.time(), SECONDS, time.sleep, lambda: False, True)
    _versions(job, True)
    row = job.rows.get("beaten-version") or {}
    return {"count": row.get("count", 0), "bytes": row.get("bytes", 0)}


def self_check(base: Any) -> list[str]:
    """The promises above on a made-up state folder; what failed. A cited, fresh, best or delivered thing always stays,
    an old path keeps working, and a second run inside six hours does nothing."""
    import hashlib
    import sqlite3
    from . import agent_cleanup, best_so_far
    from .ui_command_bus import bus_for
    failures: list[str] = []
    binned: list[str] = []
    recycle = agent_cleanup.recycle

    def bin_stand_in(path: str) -> bool:                      # this folder is made up: nothing of it goes to the real one
        binned.append(Path(path).name)
        os.unlink(path)
        return True

    def require(ok: bool, what: str) -> None:
        if not ok:
            failures.append("records: " + what)
    now, day = time.time(), 86400
    root = Path(base) / "records"
    control = root / ".agent_control"

    def put(path: Path, text: str, days: float) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.utime(path, (now - days * day, now - days * day))
        return path

    def receipt(number: int, tool: str, ok: bool, days: float, place: str = "") -> Path:
        name = f"tool_{number:012x}_{tool.replace('.', '_')}.json"
        return put(control / "tool_receipts" / place / name, json.dumps({"tool": tool, "ok": ok, "status": "x"}, indent=2), days)
    old_read, failed = receipt(1, "neyvia.timer.list", True, 20), receipt(2, "neyvia.timer.read", False, 20)
    changed, cited = receipt(3, "neyvia.timer.start", True, 20), receipt(4, "neyvia.timer.list", True, 20)
    fresh, ancient = receipt(5, "neyvia.timer.list", True, 2), receipt(6, "neyvia.timer.start", True, 400)
    filed = receipt(7, "neyvia.timer.list", False, 20, time.strftime("%Y-%m-%d", time.localtime(now - 20 * day)))
    with sqlite3.connect(control / "nightshift.sqlite3") as db:
        db.execute("CREATE TABLE tasks(evidence TEXT, body TEXT)")
        db.execute("INSERT INTO tasks VALUES (?, '')", (json.dumps([str(cited)]),))
    db.close()

    terminal, running = (control / "limits-terminal/.agent_control/private-conpty" / (letter * 32) for letter in "ab")
    put(terminal / "python.exe", "x" * 1000, 3)
    os.utime(terminal, (now - 3 * day, now - 3 * day))
    put(running / "python.exe", "x", 0)
    media = control / "run-view/media"
    shown, unused = put(media / ("a" * 64 + ".png"), "x", 90), put(media / ("b" * 64 + ".png"), "x", 90)
    put(control / "run-view/story-media/one.json", json.dumps({"step": {"snapshot": shown.name}}), 90)
    stream = put(control / "chat_streams/chat-turn-old.jsonl", '{"kind": "text", "text": "hello"}\n' * 8000, 30)
    said = stream.read_bytes()

    bus = bus_for(root)
    with bus.connect() as db:
        for action, count in (("sidebar.refreshed", 300), ("pane.show", 2), ("notify", 2)):
            for number in range(count):
                db.execute("INSERT INTO events(ts,action,payload) VALUES(?,?,'{}')",
                           (time.strftime("%Y-%m-%dT%H:%M:%S.000000Z", time.gmtime(now - 10 * day + number)), action))
        db.execute("INSERT INTO acks SELECT id,'window',1,'',ts FROM events")

    # Four versions of one quiet run: 1 was beaten, 2 is the best, 3 was delivered, 4 is the newest. The beaten one
    # shares a file with the best one, and holds a page only it has and a file npm makes again.
    store = root / "intent-versions"
    folder = store / hashlib.sha256(b"run").hexdigest()
    files = {}
    store.mkdir()
    page, package = folder / ("1" * 32) / "1-draft.html", folder / ("1" * 32) / "2-index.js"
    with best_so_far.database(store) as db:
        saved = {**best_so_far._run(db, "run"), "best": "2" * 32, "versions": [number * 32 for number in "1234"],
                 "deliveries": [{"version": "3" * 32}]}
        for number in "1234":
            files[number] = folder / (number * 32) / "0-page.html"
            files[number].parent.mkdir(parents=True)
            if number in "12":                                # the beaten version shares its bytes with the best one
                os.link(files["1"], files["2"]) if number == "2" else files["1"].write_text("same", encoding="utf-8")
            else:
                files[number].write_text(number, encoding="utf-8")
            value = {"version": number * 32, "at": "2026-01-01T00:00:00+00:00", "findings": [],
                     "artifacts": [{"source": "C:/work/page.html", "path": str(files[number]), "sha256": number}]}
            if number == "1":
                page.write_text("<p>an earlier idea</p>\n" * 2000, encoding="utf-8")
                package.write_text("made by npm", encoding="utf-8")
                value["artifacts"] += [{"source": "C:/work/draft.html", "path": str(page), "sha256": "d"},
                                       {"source": "C:/work/node_modules/a/index.js", "path": str(package), "sha256": "e"}]
                for path in (page, package):
                    path.chmod(0o444)
            db.execute("INSERT INTO versions VALUES (?,?,?)", (number * 32, "run", json.dumps(value)))
            files[number].chmod(0o444)
        best_so_far._save(db, saved)

    def files_now() -> dict[str, float]:
        return {str(path): path.stat().st_mtime for path in root.rglob("*") if path.is_file() and not path.name.endswith(("-shm", "-wal"))}
    before = files_now()
    seen = {row["kind"]: row["count"] for row in run(root, dry=True, now=now)}
    touched = {path for path, at in files_now().items() if before.get(path) != at}
    require(not touched, f"looking changes nothing: {touched}")
    kept_note = control / "retention.json"
    kept_note.write_text(json.dumps({"keep": ["tool-receipt", "window-event"]}), encoding="utf-8")
    held = {row["kind"] for row in run(root, dry=True, now=now)}
    require(not held & {"tool-receipt", "window-event"} and "packed-record" in held, f"a kind the person keeps is left alone: {held}")
    kept_note.unlink()
    agent_cleanup.recycle = bin_stand_in
    try:
        rows = {row["kind"]: row for row in run(root, force=True, now=now, rest=lambda _: None)}
    finally:
        agent_cleanup.recycle = recycle
    require(binned == [unused.name] and rows["picture-copy"]["how"] == "recycle bin", f"only unused pictures go to the Recycle Bin: {binned}")
    require(seen.pop("tool-receipt", 0) == 4 and seen == {kind: row["count"] for kind, row in rows.items() if kind != "tool-receipt"},
            f"looking names what the sweep then does: {seen}")
    require(not old_read.exists() and not filed.exists() and not ancient.exists(), "receipts whose time is up go, in either layout")
    require(all(path.is_file() for path in (failed, changed, cited, fresh)), "failed, changing, cited and fresh receipts stay where they were")
    require(not terminal.exists() and running.is_dir(), "only an ended terminal's copy goes")
    require(shown.is_file() and not unused.exists(), "a picture copy stays while a chat moment shows it")
    require(stream.read_bytes() == said and rows.get("packed-record", {}).get("bytes", 0) > len(said) / 2
            and abs(stream.stat().st_mtime - (now - 30 * day)) < 2, "an old turn record reads the same and takes less than half")
    with bus.connect() as db:
        left = dict(db.execute("SELECT action,count(*) FROM events GROUP BY action"))
        require(left == {"sidebar.refreshed": 1, "pane.show": 2, "notify": 2}, f"old signals go but the newest stays: {left}")
        require(db.execute("SELECT count(*) FROM acks").fetchone()[0] == 5, "acknowledgements go with their events")
    bus.close_kept()
    def version_files_kept() -> bool:
        return all(files[number].read_text(encoding="utf-8") == text and not files[number].stat().st_mode & 0o222
                   for number, text in (("2", "same"), ("3", "3"), ("4", "4")))
    require(page.read_text(encoding="utf-8") == "<p>an earlier idea</p>\n" * 2000 and not page.stat().st_mode & 0o222
            and files["1"].read_text(encoding="utf-8") == "same" and rows.get("packed-version", {}).get("bytes", 0) > 0,
            "by itself the sweep keeps a beaten version's own files: same bytes, still read-only, stored smaller")
    require(not package.exists() and version_files_kept(), "only what npm makes again goes from a beaten version")
    require(old_versions(root)["count"] == 1 and page.is_file(), "the preview counts the beaten version and leaves it")
    asked = {row["kind"]: row for row in run(root, force=True, old_versions=True, now=now, rest=lambda _: None)}
    require(not page.exists() and not files["1"].exists() and version_files_kept() and asked.get("beaten-version", {}).get("count") == 1
            and old_versions(root)["count"] == 0, "asked, a beaten version's files go; the best, delivered and newest keep theirs")
    require(run(root, now=now + 60, rest=lambda _: None) == [], "nothing is done twice within six hours")
    return failures

