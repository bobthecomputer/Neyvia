"""Owner-approved, scoped PC file access over the tailnet.

Inbound capabilities are salted hashes. Outbound capabilities use Windows DPAPI or a key
held by the Mac login keychain. No plaintext token reaches disk.

PCs signed in to the same Tailscale account join each other without a code
(one network): the PC being asked decides from the identity Tailscale Serve
attaches to the request, never from what the asking PC claims about itself.
"""
from __future__ import annotations

import base64
import contextlib
import ctypes
import functools
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler

from .local_caller import asked_by_person
from .native_pairing import _digest
from .neyvia_files_tools import TEXT_EXT, entry, guard, is_link, list_folder, stat_path
from .ui_command_bus import bus_for, now

CHUNK = 8 * 1024 * 1024
HELLO_SECONDS = 8  # how long discovery waits for another PC's hello, asked twice
MAX_TOTAL = 50 * 1024 ** 3
MAX_OPEN_UPLOADS = 64  # files one linked PC has begun to send here and not finished; a transfer sends one at a time
MAX_OPEN_BYTES = 4 * MAX_TOTAL  # how big those files will be together
MAX_FILES = 5000
SMALL_FILE = 1024 * 1024  # files up to this size travel many in one request (files/many): on its own each costs several
MANY_FILES, MANY_BYTES = 250, 4 * 1024 * 1024
KEPT_COPIES = 200  # finished and cancelled copies the list remembers
KEPT_UPLOADS = 500  # finished uploads remembered for a sender that asks about its last file again
TEXT = {"type": "string"}
DEVICE = {"device": TEXT}
_LEFT_OUT = "A folder that can't go whole is first refused with what would be left out and why, and the leaveOut value that copies the rest."
_WANTED = {"leaveOut": TEXT, "rebuildable": {"type": "boolean", "description": "Also copy node_modules, .venv and other folders that programs make again."}}
DEFINITIONS = [
    ("list", "List paired PCs, requests and recent transfers.", {}, []),
    ("files.list", "Browse only the folders another paired PC shares.", {**DEVICE, "path": TEXT, "showHidden": {"type": "boolean"}}, ["device"]),
    ("files.stat", "Inspect a shared remote file; optional preview and SHA-256.", {**DEVICE, "path": TEXT, "preview": {"type": "boolean"}, "hash": {"type": "boolean"}}, ["device", "path"]),
    ("files.read", "Read up to 1 MiB of a shared file at a byte offset.", {**DEVICE, "path": TEXT, "offset": {"type": "integer"}, "length": {"type": "integer"}}, ["device", "path"]),
    ("files.fetch", "Take a remote file or folder into a local folder without overwriting. " + _LEFT_OUT, {**DEVICE, "from": TEXT, "to": TEXT, "wait": {"type": "number"}, **_WANTED}, ["device", "from"]),
    ("files.send", "Send a local file or folder to the paired PC inbox or an allowed writable folder; first use needs approval. " + _LEFT_OUT, {**DEVICE, "from": TEXT, "to": TEXT, "wait": {"type": "number"}, **_WANTED}, ["device", "from"]),
    ("transfers", "Inspect transfers, including progress, errors and verified SHA-256.", {"id": TEXT}, []),
    ("controls", "Read saved optional controls for a voice UI client without recording or acting.", {"clientId": TEXT}, ["clientId"]),
    ("ownership", "Read the owning device, epoch and current handoff for a local or pc: chat without changing it.", {"id": TEXT}, ["id"]),
    ("handoff", "Request, accept, transfer, release or cancel chat control. Use the current epoch and a stable requestId; the executor and provider run stay in place.",
     {"id": TEXT, "operation": {"type": "string", "enum": ["acquire", "request", "accept", "transfer", "release", "cancel"]},
      "controller": {"type": "object"}, "epoch": {"type": "integer"}, "requestId": TEXT, "draft": TEXT,
      "choice": {"type": "object"}, "digest": TEXT}, ["id", "operation", "controller", "epoch", "requestId"]),
    ("network", "Your own PCs on the same Tailscale account: online state and the chats and agents running on each.", {}, []),
]


def tool_specs(spec_type):
    return [spec_type(name="neyvia.devices." + name, description=description, category="neyvia-devices",
                     input_schema={"type": "object", "properties": props, "required": required},
                     mutability_class="external_action" if name in {"files.send", "handoff"} else "artifact_write" if name == "files.fetch" else "read",
                     capabilities=("neyvia.devices." + name,), parallel_safe=False)
            for name, description, props, required in DEFINITIONS]


class PeerError(ValueError):
    def __init__(self, message, status=400, code=""):
        super().__init__(message)
        self.status = status
        self.code = code


class DevicesContractError(RuntimeError):
    """A postcondition of PC discovery or pairing failed (manuals/cl/cross-pc.cl, proof contracts)."""


def contract(identity, ok):
    """Executable postconditions, checked on every real invocation; the id names the manual contract."""
    if not ok:
        raise DevicesContractError("Devices contract " + identity + " failed")


def _vault_helper():
    """The Mac program that keeps pair tokens under a key in the login keychain (native/macos/PeerVault.swift)."""
    return Path(__file__).resolve().parents[2] / "bin" / "neyvia-peer-vault"


def can_link():
    """False in a Mac copy made without its keychain helper: no pair token can be kept there, so no link can hold."""
    return sys.platform != "darwin" or _vault_helper().is_file()


def _protect(value, decrypt=False):
    if sys.platform == "darwin":
        helper = _vault_helper()
        if not helper.is_file():
            raise PeerError("This copy of Neyvia was made without its Mac keychain helper, so it can't link other PCs or keep passwords. Everything else works.", 501)
        try:
            done = subprocess.run(
                [str(helper), "open" if decrypt else "seal"], input=value.encode("utf-8"),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=30,
                env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
            )
            if not done.stdout:
                raise ValueError("No protected value")
            return done.stdout.decode("utf-8")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise PeerError("Neyvia could not use this Mac's login keychain. Unlock it in Keychain Access, then try again.", 503) from exc
    if os.name != "nt":
        raise PeerError("Pairing needs OS protected secret storage on this platform")
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]
    data = base64.b64decode(value) if decrypt else value.encode()
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    function = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise PeerError("OS protected secret storage failed")
    try:
        result = ctypes.string_at(output.data, output.size)
        return result.decode() if decrypt else base64.b64encode(result).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(output.data)


def _opens_here(sealed):
    """Can this computer open a kept token? None when its secret storage doesn't work at all just now (a locked keychain)."""
    for last in (False, True):
        try:
            _protect(sealed, True)
            return True
        except (OSError, ValueError):
            pass
        if not last:
            try:
                if _protect(_protect("check"), True) != "check":
                    return None
            except (OSError, ValueError):
                return None
    return False


# What some makers leave in place of a board's own number.
_NO_BOARD_ID = {"00020003000400050006000700080009", "03000200040005000006000700080009", "785634123412785690abcddeefaabbcc"}


def _board_id(tables):
    """The board's own number from Windows' copy of the firmware tables (the UUID of the first "system" entry), or ""."""
    data, at = tables[8:8 + int.from_bytes(tables[4:8], "little")], 0
    while at + 4 <= len(data) and data[at + 1] >= 4:
        if data[at] == 1:
            value = data[at + 8:at + 24] if data[at + 1] >= 24 else b""
            return value.hex() if len(value) == 16 and len(set(value)) > 5 and value.hex() not in _NO_BOARD_ID else ""
        end = data.find(b"\0\0", at + data[at + 1])  # an entry ends with its texts and an empty one
        if end < 0:
            break
        at = end + 2
    return ""


@functools.lru_cache(maxsize=1)
def _machine_mark():
    """What belongs to this computer and not to the data folder, hashed: its board, and on Windows the installation too.

    A new network name, a system update or a restored backup changes neither. {} where it can't be read (and on Linux,
    where no PC can be linked): then nobody is ever taken for another computer."""
    found = {}
    if sys.platform == "darwin":
        try:
            class Wait(ctypes.Structure):
                _fields_ = [("seconds", ctypes.c_long), ("nanoseconds", ctypes.c_long)]
            value = (ctypes.c_ubyte * 16)()
            if ctypes.CDLL(None).gethostuuid(value, ctypes.byref(Wait(2, 0))) == 0 and any(value):
                found["board"] = bytes(value).hex()
        except (OSError, AttributeError):
            pass
    elif os.name == "nt":
        try:
            read = ctypes.windll.kernel32.GetSystemFirmwareTable
            size = read(0x52534D42, 0, None, 0)  # "RSMB"
            if 8 < size < 1 << 20:
                buffer = ctypes.create_string_buffer(size)
                if 0 < read(0x52534D42, 0, buffer, size) <= size:
                    found["board"] = _board_id(buffer.raw)
        except (OSError, AttributeError):
            pass
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                found["install"] = str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except OSError:
            pass
    return {kind: hashlib.sha256(("neyvia computer " + value).encode()).hexdigest() for kind, value in found.items() if value}


def _from_other_computer(state):
    """True when this state was last used on another computer. The board decides; the installation only where a board has
    no number of its own, so Windows installed again on the same computer stays that computer. Marks with nothing in common
    are a PC without such a number and a Mac."""
    saved, mine = state.get("machine"), _machine_mark()
    saved = {kind: saved[kind] for kind in ("board", "install") if saved.get(kind)} if isinstance(saved, dict) else {}
    for kind in saved:
        if mine.get(kind):
            return saved[kind] != mine[kind]
    return bool(saved and mine)


def _atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    from .durability import _replace_complete_file
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_complete_file(temporary, path)  # waits while a virus scanner holds the old file
    finally:
        temporary.unlink(missing_ok=True)


def _keep(path, value):
    """Write a state file only when it changed: most steps only read it, and each write waits for the disk."""
    try:
        if path.read_text(encoding="utf-8") == json.dumps(value, ensure_ascii=False):
            return
    except (OSError, UnicodeDecodeError):
        pass
    _atomic(path, value)


def _patience(size):
    """Seconds to wait for an answer that needs the whole file read there first: 15, and more for a big file."""
    return 15 + int(size) // 25_000_000


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(CHUNK):
            digest.update(data)
    return digest.hexdigest()


def _inside(path, base):
    return path == base or base in path.parents


def _filename(value):
    name = str(value)
    if not name or name in {".", ".."} or any(char in name for char in "/\\:"):
        raise PeerError("Use a file or folder name")
    return name


def _local(root, value, within=None, own=False):
    """`within` is a folder this let through before: what is inside it is open too, so only the rest is asked again.
    A copy asks about thousands of files, and which folders are open is read from the disk each time.
    `own`: the owner takes a file themself, so the .neyvia folders count too, where chats put what they make."""
    text = str(value or "")
    # casefold, not lower: a Mac disk opens ".ssh" for a name written with the old long s as well.
    normalized = text.replace("\\", "/").casefold().rstrip("/")
    forbidden = tuple((Path.home() / "Projects" / name).as_posix().casefold() for name in ("neyvia", "neyvia-next"))
    if any(normalized == base or normalized.startswith(base + "/") for base in forbidden):
        raise PeerError("That tree is protected", 403)
    if ".." in normalized.split("/"):
        raise PeerError("That path is protected", 403)
    if within is None:
        path = guard(root, text)
    else:
        from .neyvia_workspace_tools import WorkspaceTools
        path = WorkspaceTools.safe_path(text)
        if not _inside(path, within):
            raise PeerError("That path is outside the folder of this copy", 403)
    resolved = str(path).replace("\\", "/").casefold()
    if any(resolved == base or resolved.startswith(base + "/") for base in forbidden):
        raise PeerError("That tree is protected", 403)
    # A selected workspace can itself live under an agent scratch directory.
    # Protect secret/state descendants of that workspace; its already-selected
    # ancestry is not a share. Outside it, keep the full absolute-path guard.
    workspace = Path(root).resolve()
    parts = path.relative_to(workspace).parts if path.is_relative_to(workspace) else path.parts
    kept = {".agent_control", ".ssh", ".codex", ".claude", "credentials"} | (set() if own else {".neyvia"})
    if any(part.casefold() in kept for part in parts):
        raise PeerError("That path is protected", 403)
    return path


def _owners_file(root, value):
    """A file for the owner, who is signed in to this PC on their phone. They choose it in Files or a chat's outputs, which show
    everything in Home and the projects, so no folder has to be shared first. Neyvia's own state and the part of Home that
    holds settings and sign-ins stay here."""
    from .neyvia_files_tools import closed_to_agents
    path, chats = _local(root, value, own=True), Path(root).resolve() / ".neyvia" / "chats"
    made = chats in path.parents and path.parent != chats  # by a chat without a project, which works in a folder of its own there
    if closed_to_agents(root, path) and not made:
        raise PeerError("That path is protected", 403)
    return path


def _owners_phone(backend, handler, peer):
    """Whether the shared phone entry asks on behalf of a browser that is signed in to this PC as its owner. The entry's pair
    token alone reads only what is shared with it, and so does any other PC, whatever it sends."""
    if peer.get("role") != "phone-entry" or not peer.get("network") or not same_owner(handler.headers):
        return False
    session = backend.authenticated_session(handler)
    return bool(session) and str(session.get("username") or "").casefold() == backend.username.casefold()


def _private_place(path):
    """The part of Home that holds this PC's own settings and sign-ins and that this path is in, or None.

    Any dot-named entry (.netrc, .aws, .gnupg, .zshrc), Library on a Mac and AppData on Windows: key files, browser
    profiles, and the places a program can put itself to start at the next sign-in. Case is ignored, as the disks do."""
    home, parts = Path.home().resolve().parts, path.parts
    count = len(home)
    if len(parts) <= count or [part.casefold() for part in parts[:count]] != [part.casefold() for part in home]:
        return None
    first = parts[count].casefold()
    return Path(*parts[:count + 1]) if first.startswith(".") or first in {"library", "appdata"} else None


def _unique(path):
    original, number = path, 2
    while path.exists() or path.with_name(path.name + ".neyvia-part").exists():
        path = original.with_name(f"{original.stem} ({number}){original.suffix}")
        number += 1
    return path


# Folders a program makes again from the rest of the project. A Python environment (pyvenv.cfg) and a folder marked as a
# cache (CACHEDIR.TAG) count too, whatever they are called.
REBUILDABLE = frozenset({"node_modules", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".nox"})
WHY_LEFT_OUT = {
    "rebuildable": "Folders that programs make again",
    "private": "Private to an agent, to Neyvia or to the PC it is on",
    "outside": "Links to something outside this folder",
    "folder-link": "Links to another folder in it",
    "broken": "Links to something that is gone",
    "unreadable": "Can't be opened right now",
    "special": "Not ordinary files",
    "name": "Names the other PC can't use",
    "twin": "Names that differ from another one only in capitals or accents",
    "older": "That PC has an older Neyvia, which can't say what it leaves out: private folders, links and empty folders may be missing",
}
_DEVICE_NAMES = re.compile(r"(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)")


def _name_fits(name, windows):
    if ":" in name or "\\" in name:
        return False
    return not windows or not (re.search(r'[<>"|?*\x00-\x1f]|[ .]$', name) or _DEVICE_NAMES.match(name))


def _made_again(folder):
    return folder.name.casefold() in REBUILDABLE or (folder / "pyvenv.cfg").is_file() or (folder / "CACHEDIR.TAG").is_file()


def _why_left_out(child, base, admit, folder, rebuildable, windows):
    """Why a copy goes without this entry, or None when it goes along."""
    if not _name_fits(child.name, windows):
        return "name"
    try:
        if is_link(child):
            try:
                real = child.resolve(strict=True)
            except (OSError, RuntimeError):
                return "broken"
            if not _inside(real, base):
                return "outside"  # a link must not carry along what the person did not choose
            if real.is_dir():
                return "folder-link"
        try:
            admit(child)
        except ValueError:
            return "private"
        if folder:
            return "rebuildable" if not rebuildable and _made_again(child) else None
        if not stat.S_ISREG(child.stat().st_mode):
            return "special"
        with child.open("rb"):
            return None
    except OSError:
        return "unreadable"


def _survey(base, admit, rebuildable=False, windows=False):
    """What a copy of this folder takes along, and what it goes without and why. It changes nothing.

    `admit` refuses what may not leave this PC. A link to a file inside the folder goes along as that file's contents."""
    files, empty, left, names, total, links = [], [], [], set(), 0, 0
    rebuildable = rebuildable or _made_again(base)  # a node_modules folder chosen itself is wanted with those inside it

    def leave(path, why):
        left.append({"path": Path(path).relative_to(base).as_posix(), "why": why})

    for directory, folders, found in os.walk(base, onerror=lambda error: leave(error.filename, "unreadable")):
        here, kept, before = Path(directory), [], len(files)
        for name, folder in [(name, True) for name in sorted(folders)] + [(name, False) for name in sorted(found)]:
            child = here / name
            rel = child.relative_to(base).as_posix()
            why = _why_left_out(child, base, admit, folder, rebuildable, windows)
            same = unicodedata.normalize("NFC", rel).casefold()
            if not why and same in names:
                why = "twin"
            if why:
                leave(child, why)
                continue
            names.add(same)
            if folder:
                kept.append(name)
                continue
            info = child.stat()
            total += info.st_size
            links += child.is_symlink()
            files.append({"rel": rel, "size": info.st_size, "mtime": info.st_mtime_ns})
            if len(files) > MAX_FILES or total > MAX_TOTAL:
                raise PeerError("Folder copies are limited to 5000 files and 50 GB")
        folders[:] = kept
        if not kept and len(files) == before and here != base:
            empty.append(here.relative_to(base).as_posix())
            if len(empty) > MAX_FILES:
                raise PeerError("Folder copies are limited to 5000 empty folders")
    return {"files": files, "folders": empty, "leftOut": left, "links": links}


def _goes_without(left):
    """The things a copy goes without, by reason, as sentences."""
    lines = []
    for why, label in WHY_LEFT_OUT.items():
        rows = [row for row in left if row.get("why") == why]
        named = [str(row["path"]) for row in rows if row.get("path")]
        if not rows:
            continue
        more = len(rows) - len(named[:3])
        text = ", ".join(named[:3]) + (f" and {more} more" if named and more else "" if named or why == "older" else str(more))
        lines.append(label + (": " + text if text else "") + ".")
    return " ".join(lines)


def _rel(value):
    """A path inside a copied folder, as another PC wrote it."""
    relative = str(value).replace("\\", "/")
    if not relative or relative.startswith("/") or ":" in relative or any(part in {"", ".", ".."} for part in relative.split("/")):
        raise PeerError("Remote folder contains an unsafe relative path", 403)
    return relative


def _same_place(one, other):
    """Whether two PCs mean the same path: Windows writes it with backslashes, and disks differ in capitals and accents."""
    one, other = (unicodedata.normalize("NFC", str(path).replace("\\", "/")).casefold() for path in (one, other))
    return one == other


def _packed(head, parts=()):
    """Many small files as one request body: a line that names them, then their bytes one after another."""
    return json.dumps(head).encode() + b"\n" + b"".join(parts)


def _unpacked(data):
    head, _, rest = data.partition(b"\n")
    try:
        head = json.loads(head)
        folders = [_rel(name) for name in head.get("folders", [])]
        rows = [{"rel": _rel(row["rel"]), "size": int(row["size"]), "sha256": str(row["sha256"])} for row in head["files"]]
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise exc if isinstance(exc, PeerError) else PeerError("Those files did not arrive as they were sent") from None
    if len(rows) + len(folders) > MANY_FILES or any(row["size"] < 0 for row in rows) or sum(row["size"] for row in rows) != len(rest):
        raise PeerError("Those files did not arrive as they were sent")
    files, at = [], 0
    for row in rows:
        content = rest[at:at + row["size"]]
        at += row["size"]
        if not hmac.compare_digest(hashlib.sha256(content).hexdigest(), row["sha256"]):
            raise PeerError("File SHA-256 mismatch", 409)
        files.append((row, content))
    return folders, files


def _save_many(base, folders, files, admit):
    """Put small files into the folder of a copy. One that is there already with the same contents stays (a request can
    come twice); another file is never replaced. `admit` lets only what is inside the folder through."""
    free = []
    for row, content in files:
        path = admit(base / row["rel"])
        if not path.exists():
            free.append((row, content, path))
        elif not path.is_file() or path.stat().st_size != row["size"] or _hash(path) != row["sha256"]:
            raise _taken(row["rel"])
    for rel in folders:
        admit(base / rel).mkdir(parents=True, exist_ok=True)
    for row, content, path in free:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(".neyvia-" + hashlib.sha256(str(path).encode("utf-8", "surrogatepass")).hexdigest()[:16] + ".neyvia-part")
        try:
            with part.open("wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            if _hash(part) != row["sha256"]:
                raise PeerError("File SHA-256 mismatch", 409)
            from .file_links import publish_new
            publish_new(part, path)
        except FileExistsError:
            raise _taken(row["rel"]) from None
        finally:
            part.unlink(missing_ok=True)


def _taken(rel):
    return PeerError(f'Another "{rel}" was put into the folder of this copy meanwhile. Cancel this copy and start it again.', 409)


# The file list of a copy that has not ended lives in a file of its own, and each file that arrived adds a line beside
# it. In peers.json it was read and written again at every step, by every request from another PC, and stayed for good.
def _plan_file(folder, identity):
    return folder / "copies" / (identity + ".json")


def _save_plan(folder, identity, files, folders=()):
    _atomic(_plan_file(folder, identity), {"files": files, "folders": list(folders)})


def _load_plan(folder, identity):
    path = _plan_file(folder, identity)
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
        done = path.with_suffix(".done")
        lines = done.read_text(encoding="utf-8").splitlines() if done.exists() else []
    except (OSError, ValueError):
        raise PeerError("The list of files of this copy is gone. Start the copy again.") from None
    for line in lines:
        try:
            number, digest, place = json.loads(line)
        except ValueError:  # an empty line, or one that was cut off when the PC stopped
            continue
        if number == -1:
            plan["folders"] = []
        elif number == -2:
            plan.setdefault("made", []).append(place)
        else:
            plan["files"][number].update(finished=True, sha256=digest, actualTo=place)
    return plan


def _mark(folder, identity, rows):
    with _plan_file(folder, identity).with_suffix(".done").open("a", encoding="utf-8") as stream:
        stream.write("".join("\n" + json.dumps(row) for row in rows))


def _drop_plan(folder, identity):
    path = _plan_file(folder, identity)
    for file in (path, path.with_suffix(".done")):
        try:
            file.unlink(missing_ok=True)
        except OSError:  # a virus scanner holds it: that doesn't undo the copy, and the next start drops it
            pass


def _tidy(folder, state):
    """Keep the devices file small: no file lists in it (an earlier Neyvia left those of every copy there), and only the
    newest copies and uploads that ended."""
    rows = state["transfers"]
    for identity, row in rows.items():
        if "plan" not in row:
            continue
        if row["status"] not in {"done", "cancelled"}:
            try:
                files = []
                for item in row["plan"]:
                    rel = str(item["to"])[len(row["to"]):].replace("\\", "/").strip("/") if row["kind"] == "folder" else ""
                    files.append({**item, "rel": rel, **({"actualTo": item.get("actualTo") or item["to"]} if item.get("finished") else {})})
                _save_plan(folder, identity, files)
            except OSError:  # a full disk: the next start tries again
                continue
            except (AttributeError, KeyError, TypeError):  # not a list of files: resuming it says so
                pass
        del row["plan"]
    ended = _newest([row for row in rows.values() if row["status"] in {"done", "cancelled"}], None)
    for row in ended[KEPT_COPIES:]:
        rows.pop(row["id"], None)
        _drop_plan(folder, row["id"])
    finished = [key for key, row in state["uploads"].items() if row.get("finished")]
    for key in finished[:-KEPT_UPLOADS]:  # written in the order they began
        del state["uploads"][key]


def _tailnet(ip):
    address = ipaddress.ip_address(ip.split("%")[0])
    return address in ipaddress.ip_network("100.64.0.0/10") or address in ipaddress.ip_network("fd7a:115c:a1e0::/48")


def network_allowed(ip, headers):
    try:
        address = ipaddress.ip_address(ip.split("%")[0])
        return _tailnet(ip) or (address.is_loopback and (os.environ.get("NEYVIA_PEER_ALLOW_LOOPBACK") == "1" or bool(headers.get("Tailscale-User-Login"))))
    except ValueError:
        return False


def _loopback(ip):
    try:
        return ipaddress.ip_address(str(ip).split("%")[0]).is_loopback
    except ValueError:
        return False


def serve_caller(ip, headers):
    """The tailnet address behind a request that came through this PC's own Tailscale Serve, which is always 127.0.0.1
    itself; None for any other request. Serve writes both headers, and one from the internet (Funnel) carries no login."""
    if not _loopback(ip) or not headers.get("Tailscale-User-Login") or headers.get("Tailscale-Funnel-Request"):
        return None
    address = str(headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
    try:
        return address if _tailnet(address) else None
    except ValueError:
        return None


_identity = {"at": -1e9, "value": None}
_identity_lock = threading.Lock()


def tailnet_identity(fresh=False):
    """Who owns this PC in Tailscale, read from tailscaled itself (cached 30 s).

    None when Tailscale is missing, logged out, or this PC is a tagged node; then nothing joins on its own."""
    with _identity_lock:
        # Coalesce simultaneous phone requests. A slow, failed lookup must
        # never overwrite a newer success or look like a revoked pairing.
        ttl = 30 if _identity["value"] else 1
        if not fresh and time.monotonic() - _identity["at"] < ttl:
            return _identity["value"]
        value = _read_tailnet_identity()
        _identity.update(at=time.monotonic(), value=value)
        return value


def _read_tailnet_identity():
    from .connected_device_inventory import _tailscale_executable, _tailscale_json
    value, executable = None, _tailscale_executable()
    if executable:
        try:
            # Only the local account matters. Starting the CLI on a busy
            # Windows PC can take longer than a normal inventory refresh.
            status = _tailscale_json(executable, "status", "--peers=false", timeout=12)
            me = status.get("Self") or {}
            user = (status.get("User") or {}).get(str(me.get("UserID"))) or {}
            if status.get("BackendState", "Running") == "Running" and me.get("UserID") and not me.get("Tags") and user.get("LoginName"):
                value = {"userId": me["UserID"], "login": str(user["LoginName"]), "dns": str(me.get("DNSName") or "").rstrip(".").lower(),
                         "node": str(me.get("ID") or ""), "addresses": [str(address) for address in me.get("TailscaleIPs") or []]}
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            pass
    return value


def same_owner(headers, *, report_unavailable=False):
    """True when Tailscale Serve vouches that the caller is signed in to this PC's own Tailscale account.

    Serve replaces any Tailscale-User-Login a client sends with the real login (checked 27 Oct 2026 with a forged
    header), Funnel requests from the internet carry none, and the backend listens on loopback only."""
    login = str(headers.get("Tailscale-User-Login") or "").strip().lower()
    if not login or headers.get("Tailscale-Funnel-Request"):
        return False
    identity = tailnet_identity()
    if not identity and report_unavailable:
        raise PeerError("This PC could not verify its Tailscale account. Try again shortly.", 503)
    return bool(identity) and login == identity["login"].lower()


def _whois(forwarded):
    """Tailscale's own record of the node behind the tailnet address Serve forwarded: its stable id and owner, its name and
    every address it has."""
    from .connected_device_inventory import _tailscale_executable, _tailscale_process
    executable = _tailscale_executable()
    try:
        address = str(ipaddress.ip_address(str(forwarded or "").split(",")[-1].strip()))
        if not executable or not _tailnet(address):
            return None
        completed = subprocess.run([executable, "whois", "--json", address], capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=10, check=False, **_tailscale_process())
        value = json.loads(completed.stdout) if not completed.returncode else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    record = value.get("Node") or {}
    node = str(record.get("StableID") or "")
    return {"node": node, "login": str((value.get("UserProfile") or {}).get("LoginName") or ""),
            "name": str(record.get("Name") or "").rstrip(".").lower(),
            "addresses": [str(row).split("/")[0] for row in record.get("Addresses") or []]} if node else None


def end_sign_ins(backend, identity):
    """Sign an unlinked PC out of this PC's page too: the sessions that began there, or that came through it when it was the
    phone entry, with everything else such a sign-in had."""
    with devices_for(backend.root).state() as state:
        entry = dict(state["blocked"].get(str(identity)) or {})
    sessions = getattr(backend, "web_auth_sessions", None)
    if sessions is None or not entry or entry.get("asked"):
        return 0
    node, addresses = entry.get("node"), entry.get("addresses") or []
    gone = [row for row in sessions.sessions() if node and node in (row["node"], row["via"])
            or row["address"] in addresses and (not node or not row["node"])]
    from .signed_out_devices import end_with
    # The device itself too: its messages and its remote control may have begun with a sign-in that ran out since.
    itself = [{"id": "", "node": node or "", "address": address} for address in addresses or [""]]
    try:
        end_with(backend, gone + itself, record=False)
    finally:
        ended = sessions.revoke_ids([row["id"] for row in gone])
    return ended


def _node_behind(peer):
    """Tailscale's stable id and addresses of a linked PC: what the last scan saved, else asked now."""
    from .connected_device_inventory import _tailscale_executable, _tailscale_json
    if peer.get("node") and peer.get("addresses"):
        return {"node": peer["node"], "addresses": peer["addresses"]}
    dns, executable = urlsplit(peer.get("url") or "").hostname, _tailscale_executable()
    try:
        rows = (_tailscale_json(executable, "status", timeout=12).get("Peer") or {}).values() if executable else ()
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        rows = ()
    found = next((row for row in rows if (peer.get("node") and row.get("ID") == peer["node"])
                  or (not peer.get("node") and dns and str(row.get("DNSName") or "").rstrip(".").lower() == dns)), {})
    # The name stays known also while Tailscale is silent, see signed_out_devices.
    return {"node": peer.get("node") or found.get("ID"), "addresses": list(found.get("TailscaleIPs") or peer.get("addresses") or []),
            "dns": (dns or "").rstrip(".").lower() if str(dns or "").endswith(".ts.net") else ""}


def _own_node(ip, headers):
    """The Tailscale node behind a request that came through this PC's own Serve, signed in as this PC's owner; else None."""
    node = _whois(headers.get("X-Forwarded-For")) if _loopback(ip) and same_owner(headers) else None
    return node if node and node["login"].lower() == str(headers.get("Tailscale-User-Login")).strip().lower() else None


def _own_pc_at(url):
    """What Tailscale itself records of the PC at this address, when it is signed in to this PC's own account; else {}."""
    from .connected_device_inventory import _tailscale_executable, _tailscale_json
    name, executable = (urlsplit(url).hostname or "").rstrip("."), _tailscale_executable()
    try:
        ipaddress.ip_address(name)
        return {}  # Tailscale is asked by name
    except ValueError:
        pass
    try:
        status = _tailscale_json(executable, "status", timeout=12) if executable else {}
        me, rows = status.get("Self") or {}, (status.get("Peer") or {}).values()
    except (OSError, ValueError, RuntimeError, AttributeError, subprocess.TimeoutExpired):
        return {}
    if not me.get("UserID") or me.get("Tags"):
        return {}
    row = next((row for row in rows if str(row.get("DNSName") or "").rstrip(".").lower() == name
                and row.get("UserID") == me["UserID"] and not row.get("Tags")), None)
    return {"sameOwner": True, "node": str(row.get("ID") or ""), "os": row.get("OS"), "addresses": list(row.get("TailscaleIPs") or [])} if row else {}


def _kept_out(state, identity, node):
    """True for a PC that may not link by itself: unlinked here under this Neyvia id, or as the same PC to Tailscale. A new
    installation there has another id, and any PC can answer hello with an id of its choice. One that was signed out here
    doesn't get round the password by linking either."""
    from .signed_out_devices import link_waits
    return identity in state["blocked"] or bool(node) and (any(entry.get("node") == node for entry in state["blocked"].values())
                                                           or link_waits(state, {"node": node, "network": True}))


def _listed_once(state, peer):
    """The PC may have been listed under its Tailscale id before its Neyvia answered. It is one PC, so that row goes."""
    for key in [key for key, row in state["peers"].items() if row.get("status") in {"available", "offline", "not-neyvia", "no-answer"}
                and peer.get("node") and row.get("node") == peer["node"] and key != peer["id"]]:
        del state["peers"][key]


def _unblock(state, identity, node):
    """Linking a PC by hand brings it back, also when a new installation there has another Neyvia id."""
    for key in [key for key, entry in state["blocked"].items() if key == identity or (node and entry.get("node") == node)]:
        del state["blocked"][key]
    if state.get("moved"):  # linked again: nothing is left to say about its earlier link
        state["moved"]["links"] = [link for link in state["moved"]["links"] if link["id"] != identity]
    from .signed_out_devices import trust_in
    trust_in(state, node)


def _forget_old_requests(state, keep=3600):
    """Drop link requests an hour past their ten minutes, and PCs known only from a request that is over."""
    current = time.time()
    for key in [key for key, row in state["requests"].items() if row["expires"] + keep < current]:
        del state["requests"][key]
    asking = {row["fromId"] for row in state["requests"].values() if row["status"] == "pending" and row["expires"] > current}
    for key in [key for key, peer in state["peers"].items() if peer.get("status") == "asked-you" and key not in asking]:
        del state["peers"][key]


def _url(value):
    parsed = urlsplit(str(value or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
        raise PeerError("Use a tailnet Neyvia URL")
    addresses = {row[4][0] for row in socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)}
    if not addresses or not all(_tailnet(ip) or (ipaddress.ip_address(ip).is_loopback and os.environ.get("NEYVIA_PEER_ALLOW_LOOPBACK") == "1") for ip in addresses):
        raise PeerError("Only tailnet addresses are allowed", 403)
    return str(value).rstrip("/")


def _site(url):
    """The computer and port of an address, however it is written (capitals, a last dot, a left-out port)."""
    parsed = urlsplit(url)
    return (parsed.hostname or "").rstrip("."), parsed.port or (443 if parsed.scheme == "https" else 80)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise PeerError("Peer redirects are not allowed", 403)


def _request(url, route, token="", body=None, method=None, headers=None, timeout=15, raw=False):
    url = _url(url)
    request_headers = {"Authorization": "Neyvia-Peer " + token} if token else {}
    request_headers.update(headers or {})
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        request_headers["Content-Type"] = "application/json"
    request = Request(url + "/api/peer/v1/" + route, data=body, method=method, headers=request_headers)
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=timeout) as response:
            if raw:
                data = response.read(CHUNK + 1)
                if len(data) > CHUNK:
                    raise PeerError("Peer chunk exceeds the limit")
                return data, dict(response.headers)
            result = json.load(response)
            if result.get("ok") is False:
                raise PeerError(result.get("error") or "Peer request failed", code=result.get("code", ""))
            return result
    except HTTPError as exc:
        try:
            failure = json.load(exc)
            message, code = failure.get("error"), failure.get("code", "")
        except (ValueError, OSError):
            message, code = "Peer request failed", ""
        raise PeerError(message, exc.code, code) from None


_STATE_TABLES = ("peers", "requests", "transfers", "uploads", "blocked")
# The fields every reader of a row takes for granted. A row written by an older or interrupted Neyvia may lack some;
# a transfer without a status reads as failed (it can't say how far it got), a request without one as expired.
_ROW_DEFAULTS = {
    "transfers": lambda key: {"id": key, "status": "failed", "error": "This transfer's record was incomplete.", "direction": "",
                              "device": "", "deviceName": "", "from": "", "to": "", "name": "", "kind": "", "size": 0, "done": 0,
                              "files": {"done": 0, "total": 0}, "sha256": "", "bytesPerSecond": 0, "startedAt": "",
                              "updatedAt": "", "finishedAt": None, "by": ""},
    "requests": lambda key: {"id": key, "status": "expired", "expires": 0, "fromId": "", "fromName": "", "fromUrl": "", "code": "",
                             "at": "", "expiresAt": ""},
}


def _same_kind(value, default) -> bool:
    if isinstance(default, bool) or isinstance(value, bool):
        return isinstance(value, bool) and isinstance(default, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float))
    return isinstance(value, type(default))


def _load_state(path: Path) -> dict:
    """peers.json as a state every reader can use. A file that doesn't parse, or has the wrong shape (a list at the
    top, "here" as a number, "peers" as a list...), becomes a fresh state for the parts that are wrong; the original
    bytes are kept beside it as peers.json.bad-<time> first, since the next write replaces the file. One that another
    program holds raises OSError: it is not damaged, and nothing may be saved over it."""
    from .state_recovery import _read_patiently
    raw = _read_patiently(path)
    try:
        # utf-8-sig: a file saved by an editor that adds a byte order mark keeps this PC's id.
        text = "" if raw is None else raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = None
    try:
        loaded = json.loads(text) if text else {}
    except ValueError:
        loaded = None
    repaired = text is None or (bool(text) and not isinstance(loaded, dict))
    state = dict(loaded) if isinstance(loaded, dict) else {}
    if raw is not None and not isinstance(loaded, dict) or raw == b"":
        # Which devices were signed out is lost with the file, so each of them types the password once.
        state["signIn"] = {"since": now()}
    here = state.get("here")
    if here is not None and not (isinstance(here, dict) and isinstance(here.get("id"), str) and here["id"]):
        # No usable id: Devices makes a new one, keeping a readable name.
        repaired = True
        state.pop("here", None)
        if isinstance(here, dict) and isinstance(here.get("name"), str) and here["name"]:
            state["pendingName"] = here["name"]
    for key in _STATE_TABLES:
        value = state.get(key, {})
        rows = {k: v for k, v in value.items() if isinstance(v, dict)} if isinstance(value, dict) else {}
        repaired = repaired or not isinstance(value, dict) or len(rows) != len(value)
        if key in _ROW_DEFAULTS:
            for row_key, row in rows.items():
                # Missing, or of the wrong type ("startedAt": null): a number may be any number, a null default anything.
                missing = {field: default for field, default in _ROW_DEFAULTS[key](row_key).items()
                           if field not in row or (default is not None and not _same_kind(row[field], default))}
                if missing:
                    row.update(missing)
                    repaired = True
        state[key] = rows
    if not isinstance(state.get("machine", {}), dict):
        del state["machine"]
    moved = state.get("moved", {"links": []})
    if not (isinstance(moved, dict) and isinstance(moved.get("links"), list) and all(isinstance(link, dict) and link.get("id") and link.get("name") for link in moved["links"])):
        del state["moved"]  # only a word about earlier links
    if repaired and path.exists():
        try:
            path.with_name(f"{path.name}.bad-{int(time.time())}").write_bytes(path.read_bytes())
        except OSError:
            pass
    return state


_this_pcs = {}


def this_pc(root, here=None) -> dict:
    """Release QA H5: who "this PC" is, the same in the chat list and the PCs list. Its id is the devices id, the one
    paired PCs stored when pairing and the one other PCs' chats carry as pc.id. The sessions host id stays the prefix
    inside every chat id (it can't change without renaming every chat), so it travels along as sessionsHostId."""
    from .external_chat_inventory import _host

    key = str(Path(root).resolve())
    if here is None and key in _this_pcs:
        return dict(_this_pcs[key])
    if here is None:
        here = _saved_here(Path(key) / ".neyvia" / "devices")
    if here is None:
        with devices_for(root).state() as state:
            here = dict(state["here"])
    host = _host(key)
    _this_pcs[key] = {"id": here["id"], "name": here.get("name") or host["deviceName"], "sessionsHostId": host["deviceId"]}
    return dict(_this_pcs[key])


def _saved_here(folder):
    """This PC's saved id, read under the devices lock and written nowhere: the first chat list after a restart waited
    0.6 s for two fsync'd writes of an unchanged file (18 Dec). None when the file is missing or unusable; then the
    caller takes the full path, which makes and saves it."""
    path = folder / "peers.json"
    if not path.is_file():
        return None
    try:
        with _file_lock(folder):
            loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    here = loaded.get("here") if isinstance(loaded, dict) and not _from_other_computer(loaded) else None
    return dict(here) if isinstance(here, dict) and isinstance(here.get("id"), str) and here["id"] else None


def reachable_address(root) -> str:
    """The https address this person's other devices open this PC at, or "" while they may not reach it."""
    folder = Path(root).resolve() / ".neyvia" / "devices"
    if not (folder / "peers.json").is_file():
        return ""
    try:
        with _file_lock(folder):
            state = json.loads((folder / "peers.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    address = state.get("url") if isinstance(state, dict) and state.get("reachable") is True and not _from_other_computer(state) else ""
    return address.rstrip("/") if isinstance(address, str) and address.startswith("https://") else ""


@contextmanager
def _file_lock(folder):
    """The devices folder's lock across processes, held while peers.json is read or replaced."""
    if os.name != "nt":
        from .durability import file_transaction
        with file_transaction(folder / "state.lock"):
            yield
        return
    import msvcrt
    with (folder / "state.lock").open("a+b") as lock:
        lock.seek(0)
        # Reading byte zero before acquiring its Windows byte-range lock
        # fails when another Neyvia process currently owns that byte.
        # File length can be inspected without reading the locked range.
        if os.fstat(lock.fileno()).st_size == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


class Devices:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.folder = self.root / ".neyvia" / "devices"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.workers = set()
        self.rates = {}
        self.heard = {}  # by PC: when its last request was written down
        self.hashes = {}
        self.finishing = [threading.Lock() for _ in range(16)]  # by upload: one finish or cancel at a time
        self.progress_events = {}
        self.wake = threading.Event()  # set when the person lets this PC join, so the first join doesn't wait for the next sweep
        self.port = 47881  # the backend's own port; the first UI or peer request sets the real one
        with self.state() as state:
            if _from_other_computer(state):
                self._start_over_here(state)
            if not isinstance(state.get("network"), dict):
                # Decided once. A PC that already joined this person's other PCs by itself keeps doing so and sharing Home
                # with them. Any other one opens nothing and joins nothing until this person says so (network.reachable): the
                # public v0.2.2 linked PCs only by hand, and its file has this PC's id and address but never a joining.
                earlier = "network" not in state and (bool(state.get("joinedAt"))
                                                      or any(peer.get("network") for peer in state["peers"].values()))
                self._ask_each_device(state, earlier)
                state["network"] = {"on": earlier, "home": earlier, "at": now()}
            if not state.get("here"):
                state["here"] = {"id": uuid.uuid4().hex, "name": state.pop("pendingName", None) or socket.gethostname()}
            state.pop("pendingName", None)
            for transfer in state["transfers"].values():
                if transfer["status"] in {"running", "queued", "verifying"}:
                    transfer.update(status="paused", error="Backend restarted; resume continues from verified chunks")
            _tidy(self.folder, state)
            going = {key for key, row in state["transfers"].items() if row["status"] not in {"done", "cancelled"}}
            for path in (self.folder / "copies").glob("*.*"):  # lists of copies that ended while Neyvia was being stopped
                if path.name.split(".")[0] not in going:
                    _drop_plan(self.folder, path.name.split(".")[0])
            waiting = [peer["id"] for peer in state["peers"].values() if peer.get("status") == "waiting"]
            # A folder from before Neyvia noted its computer: whether its links open here tells if it was moved, see _settle.
            unsure = not isinstance(state.get("machine"), dict) and any(peer.get("status") == "paired" for peer in state["peers"].values())
            if not unsure and _machine_mark():
                state["machine"] = {**(state.get("machine") or {}), **_machine_mark()}
            untold = bool((state.get("moved") or {}).get("untold"))
        if unsure:
            settling = threading.Thread(target=self._settle, daemon=True)
            settling.start()
            settling.join(3)  # normally done by then, so not even the first answer goes out under the other computer's id
        elif untold:
            threading.Thread(target=self._tell_moved, daemon=True).start()
        for identity in waiting:
            threading.Thread(target=self.poll, args=(identity,), daemon=True).start()

    @contextmanager
    def state(self):
        with self.lock, _file_lock(self.folder):
            path = self.folder / "peers.json"
            state = _load_state(path)
            try:
                yield state
            finally:
                _keep(path, state)
                _keep(self.folder / "transfers.json", state["transfers"])

    def _ask_each_device(self, state, opened):
        """Once, with the first ``network`` answer: whether each phone and PC types the password before it opens Neyvia by
        itself (``once`` in signed_out_devices). The public v0.2.2 asked every device, so its folder goes on asking, and a new
        installation asks until this person opens it. One that already let them in (``opened``: it linked PCs by itself, or
        it ran the helper no public version had) goes on as it is."""
        from .ui_command_bus import earlier_installation, from_before_helpers
        if opened or earlier_installation(self.root, "approvals") or not isinstance(state.get("signIn", {}), dict):
            return
        asked = bool(state.get("here")) or from_before_helpers(self.root)
        state["signIn"] = {**state.get("signIn", {}), "once": "always" if asked else "closed"}

    def _start_over_here(self, state):
        """This data folder woke up on another computer. The one it came from may still run and keeps its name and links; this
        one gets its own. Chats, settings and the PCs kept out stay. What was agreed for that computer (its links, being open
        to other PCs) isn't agreed for this one, so the person makes the links again."""
        kept = ("id", "name", "os", "url", "node", "addresses", "online", "lastSeen", "neyviaSeenAt")
        state["peers"] = {key: {**{field: peer.get(field) for field in kept}, "status": "available"} for key, peer in state["peers"].items()
                          if peer.get("status") in {"paired", "waiting"} and peer.get("role") != "phone-entry"}
        links = [{"id": peer["id"], "name": peer.get("name") or "a PC"} for peer in state["peers"].values()]
        was_open = isinstance(state.get("network"), dict) and bool(state["network"].get("on"))
        state["requests"] = {}
        for key in ("url", "reachable", "joinedAt", "tailnet", "owner", "detail"):
            state.pop(key, None)
        state["here"] = {"id": uuid.uuid4().hex, "name": socket.gethostname()}
        state["network"] = {"on": False, "home": False, "at": now()}
        if isinstance(state.get("signIn", {}), dict):  # a phone that opened that computer types the password here once
            state["signIn"] = {"once": "closed", **state.get("signIn", {})}
        state["machine"] = dict(_machine_mark())
        state["moved"] = {"at": now(), "links": links, "wasOpen": was_open, "untold": bool(links) or was_open}

    def _settle(self):
        """Once, for a folder that never noted its computer: it was moved here when none of its links opens on this computer,
        though this computer's secret storage works, and this computer has another name than the saved one."""
        with self.state() as state:
            links = [peer.get("outbound") for peer in state["peers"].values() if peer.get("status") == "paired" and peer.get("outbound")]
            name = str(state["here"].get("name") or "")
        opens = []
        for link in links:
            opens.append(_opens_here(link))
            if opens[-1] is not False:
                break
        if None in opens or not _machine_mark():
            return  # can't tell just now; asked again at the next start
        moved = bool(opens) and True not in opens and name.split(".")[0].casefold() != socket.gethostname().split(".")[0].casefold()
        with self.state() as state:
            if moved:
                self._start_over_here(state)
                here = dict(state["here"])
            else:
                state["machine"] = dict(_machine_mark())
        if moved:
            this_pc(self.root, here)
            bus_for(self.root).emit("devices.changed", {"status": "moved"})
            threading.Thread(target=self._tell_moved, daemon=True).start()

    def _tell_moved(self):
        """Say it once, in the notices: which links have to be made again on this computer."""
        with self.state() as state:
            moved, identity = dict(state.get("moved") or {}), state["here"]["id"]
        names = [link["name"] for link in moved.get("links") or []]
        for link in moved.get("links") or []:  # as after Unlink: models ask again before they send files to that PC
            bus_for(self.root).put("grant:devices:send:" + link["id"], False)
        listed = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        text = "Your chats and settings came along. " + (
            f"Links stay with your earlier computer, so link again here: {listed}. Open Settings, Other PCs and phones." if names else
            "Your other PCs can't reach this computer yet. Open Settings, Other PCs and phones, and choose Let them reach it.")
        from .neyvia_notify import raise_attention
        raise_attention(self.root, "job", "job:pcs-moved:" + identity, "done", "Neyvia now runs on this computer", text, phase="reminder")
        with self.state() as state:
            if isinstance(state.get("moved"), dict):
                state["moved"].pop("untold", None)

    def _link_lost(self, identity, pair_id):
        """This computer can't open that link's token any more: the link is over here, and can be made again."""
        with self.state() as state:
            peer = state["peers"].get(identity) or {}
            if peer.get("status") != "paired" or peer.get("pairId") != pair_id:
                return
            for key in ("outbound", "pairId", "salt", "hash", "network"):
                peer.pop(key, None)
            peer.update(status="available", error="This computer can't open the link it had with that PC any more. Link it again.")
        bus_for(self.root).emit("devices.changed", {"device": identity, "status": "expired"})

    def public(self, peer):
        return {key: peer.get(key) for key in ("id", "name", "os", "online", "status", "url", "lastSeen", "pairedAt", "theyShare", "iShare", "error",
                                               "code", "sameOwner", "network", "role", "neyviaSeenAt", "version", "continuityProtocol", "features")}

    def snapshot(self):
        from .phone_entry_discovery import shared_phone_entry
        from .connected_device_bridge import continuity_version
        phone_entry = shared_phone_entry(self.root)
        with self.state() as state:
            joins = bool(state["network"].get("on"))
            requests = [{**{key: row[key] for key in ("id", "fromId", "fromName", "fromUrl", "code", "at", "expiresAt")},
                         "chats": bool(row.get("whole") and joins)}  # an own PC: a yes also shows it what runs here and the chats
                        for row in state["requests"].values() if row["status"] == "pending" and row["expires"] > time.time()]
            again = {link["id"] for link in (state.get("moved") or {}).get("links") or []}
            from .signed_out_devices import link_waits
            shown = {"here": {**state["here"], **this_pc(self.root, state["here"]), **continuity_version()},
                    "devices": [{**self.public(row),
                                 **({"error": "Signed out here, so this link waits until that PC types this Neyvia's password in its browser, or you link it again."}
                                    if row.get("status") == "paired" and not row.get("error") and link_waits(state, row) else {}), **({"error": "The link with it stayed on your earlier computer. Link it again here."}
                                                        if row.get("id") in again and row.get("status") in {"available", "no-answer", "offline"} and not row.get("error") else {})}
                                for row in state["peers"].values()], "requests": requests,
                    "transfers": _newest(state["transfers"].values()),
                    "tailnet": state.get("tailnet"),
                    "detail": state.get("detail", "Open Settings, Other PCs and phones, Add a PC, and choose Look for it now to find your other computers."),
                    "owner": state.get("owner"), "joins": joins, "reachable": state.get("reachable") if joins else bool(state.get("reachable")), "joinedAt": state.get("joinedAt"), "address": state.get("url"), "phoneEntry": phone_entry,
                    **({"nasWorkspace": phone_entry + "?nas=work"} if phone_entry and sys.platform == "darwin"
                       and os.environ.get("NEYVIA_PRIVATE_MAC") == "1" else {}),
                    "removed": [{"id": key, **value} for key, value in state["blocked"].items()]}
        # Before the first scan, ask tailscaled (cached) rather than answer "unknown"; never while holding the devices lock.
        shown["tailnet"] = shown["tailnet"] or ("ok" if tailnet_identity() else "missing")
        return shown

    def shares(self, args, own=False):
        """What another PC can see and save here. Without a choice of folders, one of this person's own PCs (`own`) can
        read Home; anybody else's only reaches the inbox until this person picks folders for it."""
        default = os.environ.get("NEYVIA_PEER_DEFAULT_SHARE") or (str(Path.home()) if own else "")
        folders = args.get("folders", [{"path": default, "write": False}] if default else [])
        if not isinstance(folders, list) or len(folders) > 30:
            raise PeerError("Choose at most 30 shared folders")
        normalized = []
        for row in folders:
            path = _local(self.root, row["path"])
            if not path.is_dir():
                raise PeerError("Shared paths must be folders")
            normalized.append({"name": path.name, "path": str(path), "write": bool(row.get("write"))})
        inbox = _local(self.root, args.get("inbox") or os.environ.get("NEYVIA_PEER_DEFAULT_INBOX") or Path.home() / "Downloads" / "Neyvia inbox")
        inbox.mkdir(parents=True, exist_ok=True)
        return {"folders": normalized, "inbox": str(inbox), "writeAnywhere": bool(args.get("writeAnywhere"))}

    def own_share(self):
        """What this person's own PCs can see here when they join by themselves: the folders chosen with the yes. Without a
        choice that is Home on a PC that already shared it before Neyvia asked, and only the inbox on a new installation."""
        with self.state() as state:
            network = dict(state["network"])
        return network.get("share") or self.shares({}, own=bool(network.get("home")))

    def peer(self, identity):
        with self.state() as state:
            peer = state["peers"].get(str(identity))
            if not peer or peer["status"] != "paired":
                raise PeerError("Pair with that PC first", 401)
            return dict(peer)

    def auth(self, authorization):
        if not authorization.startswith("Neyvia-Peer "):
            raise PeerError("Bad or revoked pair token", 401)
        token = authorization.removeprefix("Neyvia-Peer ")
        identity, _, secret = token.partition(".")
        with self.state() as state:
            for peer in state["peers"].values():
                if peer.get("pairId") == identity and peer["status"] == "paired" and hmac.compare_digest(_digest(secret, peer["salt"]), peer["hash"]):
                    if time.monotonic() - self.heard.get(peer["id"], -1e9) > 15:  # not at every request of a copy
                        self.heard[peer["id"]] = time.monotonic()
                        peer["lastSeen"] = now()
                    from .signed_out_devices import link_state
                    return {**peer, "signedOut": link_state(state, peer)}
        raise PeerError("Bad or revoked pair token", 401)

    def remote(self, peer, route, **kwargs):
        try:
            token = _protect(peer["outbound"], True)
        except PeerError:
            if _opens_here(peer["outbound"]) is not False:
                raise
            self._link_lost(peer["id"], peer.get("pairId"))
            raise PeerError("This computer can't open its link with that PC any more. Open Settings, Other PCs and phones, and link that PC again.", 401, "link_again") from None
        return _request(peer["url"], route, token, **kwargs)

    def scoped(self, peer, value, write=False, within=None):
        if peer.get("signedIn") and not write:
            with contextlib.suppress(PeerError):  # else it may still be in a folder that is shared
                return _owners_file(self.root, value)
        path = _local(self.root, value, within)
        shares = peer["iShare"]
        inbox = Path(shares["inbox"])
        # writeAnywhere means every folder the other PC can see, never one it can't.
        open_folders = [inbox] + [Path(row["path"]) for row in shares["folders"] if not write or row["write"] or shares["writeAnywhere"]]
        bases = [base for base in open_folders if _inside(path, base)]
        if not bases:
            raise PeerError(f"That PC only takes files in its inbox ({inbox})" if write else "That folder is not shared with this pair", 403)
        # Sharing Home doesn't share its private places. A folder chosen inside one (~/.config/nvim) is shared on purpose.
        private = _private_place(path)
        if private and not any(_inside(base, private) for base in bases):
            raise PeerError(f"{private.name} holds that PC's own settings and sign-ins, so sharing Home leaves it out", 403)
        return path

    def incoming(self, body, ip, headers=None):
        current, headers = time.time(), headers or {}
        # Only a request that came through this PC's own Tailscale Serve, signed in as this PC's owner, joins without a code.
        # The node Tailscale says sent it (Serve overwrites X-Forwarded-For too), so a removed PC can't come back under a new id.
        node = _own_node(ip, headers)
        # Behind Serve every caller is 127.0.0.1; the address Serve forwards tells them apart. Each gets its own turn, and
        # this person's own PCs always get one, however many requests somebody else sends.
        sender = serve_caller(ip, headers) or ip
        if not node:
            recent = {key: [stamp for stamp in stamps if current - stamp < 60] for key, stamps in list(self.rates.items())}
            if len(recent.get(sender, [])) >= 5:
                raise PeerError("Too many pairing requests; try again in a minute", 429)
            self.rates = {**{key: stamps for key, stamps in recent.items() if stamps}, sender: recent.get(sender, []) + [current]}
        url = _url(body.get("fromUrl"))
        token = str(body.get("token") or "")
        if not 40 <= len(token) <= 256 or "." not in token or not str(body.get("code", "")).isdigit() or len(str(body["code"])) != 4 \
                or not 0 < len(str(body.get("fromId") or "")) <= 128 or len(json.dumps(body.get("share"))) > 32768:
            raise PeerError("Invalid pairing request")
        joining = bool(body.get("join")) and bool(node)
        if joining and body.get("role") != "phone-entry":
            with self.state() as state:
                on = bool(state["network"].get("on"))
            if not on:
                raise PeerError("That PC doesn't link by itself yet. In Neyvia there, open Other PCs and choose Let them reach it, or link the two by hand.", 409)
        elif joining:
            with self.state() as state:
                joining = bool(state["network"].get("on"))
        share = self.own_share() if joining else None
        joined = False
        with self.state() as state:
            _forget_old_requests(state)
            for row in state["requests"].values():
                # The same PC asks again: only its newest request can still make a link that works.
                if row["status"] == "pending" and row["fromId"] == str(body["fromId"]) and row.get("sender") == sender:
                    row["status"] = "expired"
            waiting = [row.get("sender") for row in state["requests"].values() if row["status"] == "pending" and row["expires"] > current]
            if not node and (waiting.count(sender) >= 5 or len(waiting) >= 25):
                raise PeerError("Five requests are already waiting" if waiting.count(sender) >= 5 else "Too many requests are already waiting", 429)
            identity, salt = uuid.uuid4().hex, secrets.token_hex(16)
            row = {"id": identity, "fromId": str(body["fromId"]), "fromName": str(body["fromName"])[:100], "fromUrl": url,
                   "code": str(body["code"]), "at": now(), "expiresAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(current + 600)),
                   "expires": current + 600, "status": "pending", "outbound": _protect(token), "proofSalt": salt, "proofHash": _digest(token, salt), "fromShare": body.get("share"),
                   "sender": sender, "node": node and node["node"]}
            if joining and body.get("role") == "phone-entry":
                row["role"] = "phone-entry"
            # An own PC that wants the whole link, chats included. If it has to ask first, this person's yes gives it that.
            row["whole"] = bool(node) and (joining if body.get("role") == "phone-entry" else bool(body.get("join") or body.get("whole")))
            state["requests"][identity] = row
            if joining and not _kept_out(state, row["fromId"], node["node"]):
                # Same owner, vouched for by Tailscale: approve now. A PC the owner removed falls back to asking.
                self._admit(state, row, share, network=True)
                joined = True
            # An unauthenticated request may ask for a new pairing, but cannot replace an established capability
            # before the owner approves it, nor a link this PC is waiting for, nor what Tailscale said of an own PC.
            elif not (state["peers"].get(row["fromId"], {}).get("status") in {"paired", "waiting"}
                      or not node and state["peers"].get(row["fromId"], {}).get("sameOwner")):
                state["peers"][row["fromId"]] = {"id": row["fromId"], "name": row["fromName"], "url": url, "status": "asked-you", "online": True, "lastSeen": now()}
        public = {key: row[key] for key in ("id", "fromId", "fromName", "fromUrl", "code", "at", "expiresAt")}
        if joined:
            bus_for(self.root).emit("devices.changed", {"device": row["fromId"], "status": "joined"})
            return {"request": public, "joined": True}
        bus_for(self.root).emit("devices.pair_request", {"id": identity, "fromName": row["fromName"], "code": row["code"]})
        return {"request": public}

    def status(self, identity, authorization):
        if not authorization.startswith("Neyvia-Pair "):
            raise PeerError("The requesting PC's proof is required", 401)
        proof = authorization.removeprefix("Neyvia-Pair ")
        with self.state() as state:
            row = state["requests"].get(identity)
            if not row or not hmac.compare_digest(_digest(proof, row["proofSalt"]), row["proofHash"]):
                raise PeerError("The requesting PC's proof is required", 401)
            if row["expires"] < time.time() and row["status"] == "pending":
                row["status"] = "expired"
            result = {"status": row["status"]}
            if row["status"] == "approved" and row.get("issued"):
                result.update(token=_protect(row.pop("issued"), True), share=state["peers"][row["fromId"]]["iShare"], network=bool(row.get("network")))
            return result

    def poll(self, identity):
        while True:
            with self.state() as state:
                peer = dict(state["peers"].get(identity, {}))
            if peer.get("status") != "waiting":
                return
            if peer.get("expires", 0) < time.time():
                with self.state() as state:
                    state["peers"][identity].update(status="available", error="Pair request expired")
                    state["peers"][identity].pop("proof", None)
                bus_for(self.root).emit("devices.changed", {"device": identity, "status": "expired"})
                return
            try:
                result = _request(peer["url"], "pair/status?" + urlencode({"request": peer["request"]}),
                                  headers={"Authorization": "Neyvia-Pair " + _protect(peer["proof"], True)})
                if result["status"] != "pending":
                    with self.state() as state:
                        row = state["peers"].get(identity)
                        if row and row["status"] == "waiting":
                            if result["status"] == "approved" and result.get("token"):
                                row.update(status="paired", pairedAt=now(), outbound=_protect(result["token"]), theyShare=result["share"],
                                           network=bool(result.get("network") and row.get("sameOwner") and state["network"].get("on")))
                                row.pop("code", None)
                                _unblock(state, identity, row.get("node"))  # only a link that was made brings an unlinked PC back
                                # Both people asked at once and one yes was enough: approving the other request as well
                                # would replace the token this link was just made with.
                                for request in state["requests"].values():
                                    if request["fromId"] == identity and request["status"] == "pending":
                                        request["status"] = "denied"
                            else:
                                row.update(status="available", error=result["status"])
                            row.pop("proof", None)
                    bus_for(self.root).emit("devices.changed", {"device": identity, "status": result["status"]})
                    return
            except (OSError, PeerError):
                pass
            time.sleep(2)

    def own_url(self):
        """The address other PCs use for this one: the name Tailscale itself gives this PC."""
        with self.state() as state:
            saved = state.get("url")
        if os.environ.get("NEYVIA_PEER_ALLOW_LOOPBACK") == "1":  # two test services on one PC
            return saved or f"http://127.0.0.1:{self.port}"
        identity = tailnet_identity()
        if identity and identity.get("dns"):
            saved = "https://" + identity["dns"] + ":8443"
            with self.state() as state:
                state["url"] = saved
        if not saved:
            raise PeerError("Neyvia could not read this PC's Tailscale address. Check that Tailscale is signed in, then try again.", 409)
        return saved

    def _already_paired(self, identity):
        """Refuse a second link with a paired PC, unless this computer can't open the first one any more."""
        with self.state() as state:
            peer = dict(state["peers"].get(identity) or {})
        if peer.get("status") == "paired":
            if _opens_here(peer.get("outbound") or "") is not False:
                raise PeerError("That PC is already paired", 409)
            self._link_lost(identity, peer.get("pairId"))

    def pair(self, args):
        with self.state() as state:
            old = state["peers"].get(str(args.get("device")), {})
            here = state["here"]
            url = _url(args.get("url") or old.get("url"))
            # Tailscale's own record (discover), not what the other PC says: is this another PC of the same person?
            own = next((dict(row) for row in state["peers"].values()
                        if row.get("sameOwner") and row.get("url") == url and row.get("status") in {"available", "no-answer"}), None)
        self_url, known = self.own_url(), bool(own)
        own = own or _own_pc_at(url)  # an address typed before any look around, or right after unlinking
        hello = _request(url, "hello")
        if hello.get("neyvia") and hello.get("id") == here["id"] and _site(url) != _site(self_url):
            # Two computers with one copied data folder, from before Neyvia noted its computer. Without links here a new id
            # costs nothing; if this was only another address of this PC, it now says the new id and is refused below.
            with self.state() as state:
                if any(row.get("status") in {"paired", "waiting"} for row in state["peers"].values()):
                    raise PeerError("Both PCs use one copied data folder, so they can't be told apart. Unlink the PCs linked here, then link again.", 409)
                state["here"]["id"] = uuid.uuid4().hex
                here = dict(state["here"])
            this_pc(self.root, here)
            hello = _request(url, "hello")
        if not hello.get("neyvia") or hello["id"] == here["id"]:
            raise PeerError("Choose another Neyvia PC")
        for identity in {hello["id"], old.get("id")} - {None}:
            self._already_paired(identity)
        join = bool(args.get("join"))
        with self.state() as state:
            # Linked by hand, an own PC gets what it gets when it joins by itself, if this PC links to own PCs at all.
            whole = bool(own) and bool(state["network"].get("on"))
            if state["peers"].get(hello["id"], {}).get("status") == "paired":
                raise PeerError("That PC is already paired", 409)
            if join and _kept_out(state, hello["id"], old.get("node")):
                raise PeerError("You removed that PC; pair it by hand to bring it back", 409)
        pair_id, secret, salt = uuid.uuid4().hex, secrets.token_urlsafe(40), secrets.token_hex(16)
        token = pair_id + "." + secret
        code = f"{secrets.randbelow(10000):04d}"
        proof = _protect(token)  # before asking: a PC that can't keep the token must not leave the other one half linked
        share = self.own_share() if join or known or whole else self.shares({})
        response = _request(url, "pair/request", body={"fromId": here["id"], "fromName": here["name"], "fromUrl": self_url, "code": code, "token": token,
                                                       "share": share, **({"join": True} if join else {"whole": True} if whole else {})})
        with self.state() as state:
            peer = {"id": hello["id"], "name": args.get("name") or hello["name"], "os": old.get("os") or own.get("os"), "online": True,
                    "status": "waiting", "url": url, "lastSeen": now(), "iShare": share, "theyShare": None,
                    "pairId": pair_id, "salt": salt, "hash": _digest(secret, salt), "proof": proof,
                    "request": response["request"]["id"], "expires": time.time() + 600, "code": code,
                    "node": own.get("node") or old.get("node"), "sameOwner": bool(own or old.get("sameOwner") and join)}
            if state["peers"].get(hello["id"], {}).get("status") == "paired":
                raise PeerError("That PC is already paired", 409)
            state["peers"][hello["id"]] = peer
            _listed_once(state, peer)
        threading.Thread(target=self.poll, args=(hello["id"],), daemon=True).start()
        return {"device": self.public(peer), "code": code, "joined": bool(response.get("joined"))}

    def approve(self, args):
        share = self.shares(args)
        with self.state() as state:
            row = state["requests"].get(str(args.get("request")))
            if not row or row["status"] != "pending" or row["expires"] < time.time():
                raise PeerError("That request is no longer waiting", 409)
            # The whole link only for the PC Tailscale vouched for when it asked, and only while this PC links to own PCs.
            peer = self._admit(state, row, share, network=bool(row.get("whole") and row.get("node") and state["network"].get("on")))
        bus_for(self.root).emit("devices.changed", {"device": peer["id"], "status": "approved"})
        return {"device": self.public(peer)}

    def _admit(self, state, row, share, network=False):
        mine = state["peers"].get(row["fromId"]) or {}
        if mine.get("status") == "waiting" and mine.get("proof"):
            # Both PCs asked each other at once: keep the token this PC already sent, so the two sides' credentials match.
            pair_id, salt, digest, issued = mine["pairId"], mine["salt"], mine["hash"], mine["proof"]
        else:
            pair_id, secret, salt = uuid.uuid4().hex, secrets.token_urlsafe(40), secrets.token_hex(16)
            digest, issued = _digest(secret, salt), _protect(pair_id + "." + secret)
        peer = {"id": row["fromId"], "name": row["fromName"], "url": row["fromUrl"], "online": True, "status": "paired",
                "lastSeen": now(), "pairedAt": now(), "pairId": pair_id, "salt": salt, "hash": digest,
                "outbound": row["outbound"], "iShare": share, "theyShare": row.get("fromShare"), "network": network, "sameOwner": network,
                "node": row.get("node") or mine.get("node"), "role": row.get("role") if network else None}
        state["peers"][peer["id"]] = peer
        _listed_once(state, peer)
        _unblock(state, peer["id"], peer["node"])
        row.update(status="approved", issued=issued, network=network)
        return peer

    def admit_linked(self, peer, node):
        """An own PC that is already linked for files asks for the rest of the link: what runs here and the chats.

        It gets that as if it had just joined: Tailscale vouches for it, this PC links to own PCs, and it isn't kept out."""
        if not node:
            raise PeerError("Only PCs on the same Tailscale account see the chats here", 403)
        with self.state() as state:
            row = state["peers"].get(peer["id"])
            if not state["network"].get("on") or not row or row["status"] != "paired" or _kept_out(state, peer["id"], node["node"]):
                raise PeerError("That PC doesn't link by itself yet. In Neyvia there, open Other PCs and choose Let them reach it.", 409)
            changed = not row.get("network")
            row.update(network=True, sameOwner=True, node=node["node"])
        if changed:
            bus_for(self.root).emit("devices.changed", {"device": peer["id"], "status": "joined"})
        return {"network": True}

    def _finish_links(self):
        """Own PCs linked by hand while one side didn't link by itself yet: ask each for the chats too. What it may see stays."""
        with self.state() as state:
            links = [dict(row) for row in state["peers"].values() if row.get("status") == "paired" and row.get("sameOwner")
                     and not row.get("network") and row.get("online") and row.get("role") != "phone-entry"]
        for link in links:
            try:
                granted = self.remote(link, "network/join", body={}).get("network") is True
            except (OSError, ValueError):  # an older Neyvia, or nobody said yes there yet: the files keep working
                continue
            with self.state() as state:
                row = state["peers"].get(link["id"]) or {}
                if granted and row.get("status") == "paired" and row.get("pairId") == link["pairId"] and state["network"].get("on"):
                    row["network"] = True

    def revoke(self, identity, notify=True):
        with self.state() as state:
            old = state["peers"].pop(identity, None)
            asked = bool(old) and old.get("status") == "waiting"
            if old and old.get("status") in {"paired", "waiting"} and not (asked and _kept_out(state, identity, old.get("node"))):
                # A PC removed here (or that removed this one) never joins back on its own; pairing by hand does. One that was
                # only asked, and never linked, doesn't join by itself either, but it isn't signed out of this PC's page.
                state["blocked"][identity] = {"name": old.get("name"), "node": old.get("node"), "at": now(), "by": "you" if notify else "them",
                                              **({"asked": True} if asked else {})}
            for row in state["requests"].values():
                if row["fromId"] == identity:
                    row.update(status="denied")
                    row.pop("issued", None)
                    row.pop("outbound", None)
        if old and old.get("status") in {"paired", "waiting"}:
            behind = _node_behind(old)  # outside the lock: it may ask Tailscale
            with self.state() as state:
                if identity in state["blocked"]:  # what isn't known now never replaces what an earlier unlink kept
                    state["blocked"][identity].update({key: value for key, value in behind.items() if value})
        if notify and old and old.get("outbound"):
            try:
                self.remote(old, "revoke", body={})
            except (OSError, PeerError):
                pass
        bus_for(self.root).emit("devices.changed", {"device": identity, "status": "revoked"})
        bus_for(self.root).put("grant:devices:send:" + identity, False)
        return {"ok": True}

    def discover(self):
        """Look for Neyvia on every PC of the tailnet; refresh paired PCs' online state."""
        from .connected_device_inventory import _tailscale_executable, _tailscale_json, connected_device_snapshot
        roster = connected_device_snapshot(backend_port=self.port)
        executable = _tailscale_executable()
        try:
            status = _tailscale_json(executable, "status") if executable else {}
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            status = {}
        me = status.get("Self") or {}
        owner = (status.get("User") or {}).get(str(me.get("UserID")), {}).get("LoginName")
        with self.state() as state:
            # Nodes that answered hello as Neyvia before; one slow or missed answer never forgets that.
            seen = [dict(peer) for peer in state["peers"].values()
                    if peer.get("status") in {"available", "no-answer", "offline"} and (peer.get("neyviaSeenAt") or peer.get("status") == "available")]

        def earlier(row):
            return next((peer for peer in seen if row["node"] and peer.get("node") == row["node"]
                         or row["dns"] and urlsplit(peer.get("url") or "").hostname == row["dns"]), None)

        def hello_from(url):
            """(hello, answered): waited on for HELLO_SECONDS, asked again once if nothing (or a server error) came back."""
            # Only Tailscale Serve's https address: backends listen on 127.0.0.1, so a tailnet IP:port never answers.
            contract("devices.hello-serve-only", url.startswith("https://") and url.endswith(":8443"))
            for _ in range(2):
                try:
                    hello = _request(url, "hello", timeout=HELLO_SECONDS)
                    return (hello, True) if hello.get("neyvia") is True and hello.get("id") else (None, True)
                except PeerError as exc:
                    if exc.status < 500:
                        return None, True  # it answered, as something that isn't Neyvia
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    pass
            return None, False

        def probe(raw):
            if raw.get("OS", "").lower() not in {"windows", "macos", "linux"}:
                return None
            dns = str(raw.get("DNSName") or "").rstrip(".")
            url = "https://" + dns + ":8443" if dns else ""
            row = {"id": str(raw.get("ID") or raw.get("HostName")), "node": str(raw.get("ID") or ""), "dns": dns.lower(), "name": raw.get("HostName"),
                   "os": raw.get("OS"), "online": bool(raw.get("Online")), "url": url, "lastSeen": raw.get("LastSeen"), "status": "offline",
                   "addresses": list(raw.get("TailscaleIPs") or []),
                   # Tailscale's own record of who owns that node; a tagged node belongs to no person.
                   "sameOwner": bool(me.get("UserID")) and raw.get("UserID") == me.get("UserID") and not raw.get("Tags")}
            before = earlier(row)
            if row["online"] and url:
                hello, answered = hello_from(url)
                if hello:
                    row.update(id=hello["id"], name=hello.get("name") or row["name"], status="available", neyviaSeenAt=now(),
                               version=hello.get("version"), continuityProtocol=hello.get("continuityProtocol", 0), features=hello.get("features", []))
                    return row
                # Something else answered there, or nothing did in time: only the first says Neyvia isn't running.
                row["status"] = "not-neyvia" if answered else "no-answer"
            if before:
                # Neyvia ran there before: keep that PC's id, name and when it last answered, and say what happened now.
                row.update(id=before["id"], name=before.get("name") or row["name"], url=before.get("url") or url,
                           neyviaSeenAt=before.get("neyviaSeenAt") or before.get("lastSeen"),
                           status="no-answer" if row["online"] else "offline")
            contract("devices.neyvia-kept", not before or row["status"] != "not-neyvia" and bool(row.get("neyviaSeenAt")))
            return row
        with ThreadPoolExecutor(max_workers=8) as pool:
            rows = [row for row in pool.map(probe, list((status.get("Peer") or {}).values())) if row]
        with self.state() as state:
            _forget_old_requests(state)
            state.update(tailnet="ok" if roster["source"] == "tailscale" else "missing", detail=roster["detail"], owner=owner,
                         reachable=roster.get("remoteStatus") == "configured")
            nodes, removed = {row["node"] for row in rows}, {entry.get("node") for entry in state["blocked"].values()}

            def same_pc(peer, row):
                """Is this link with that PC? Tailscale's record decides. The id is what the PC says of itself, and any device can
                say another PC's, so it counts only for a PC Tailscale doesn't list any more, and never from somebody else's
                device or from one that was unlinked here."""
                if row["node"] and peer.get("node") == row["node"] or row["dns"] and urlsplit(peer.get("url") or "").hostname == row["dns"]:
                    return True
                return (peer["id"] == row["id"] and peer.get("node") not in nodes and row["node"] not in removed
                        and (row["sameOwner"] or not peer.get("sameOwner")))
            for row in rows:
                known = [peer for peer in state["peers"].values() if peer.get("status") in {"paired", "waiting", "asked-you"} and same_pc(peer, row)]
                for peer in known:
                    # A paired PC keeps its pairing; Tailscale only tells whether it is on right now.
                    peer.update(online=row["online"], lastSeen=row["lastSeen"] or peer.get("lastSeen"), node=row["node"] or peer.get("node"),
                                addresses=row["addresses"] or peer.get("addresses"), os=row["os"], sameOwner=row["sameOwner"])
                if known:
                    continue
                other = state["peers"].get(row["id"]) or {}
                if other.get("status") in {"paired", "waiting", "asked-you"} or other.get("sameOwner") and not row["sameOwner"]:
                    row["id"] = row["node"]  # another PC's id: listed beside that PC, never in its place
                state["peers"][row["id"]] = row
                _listed_once(state, row)
            if me.get("DNSName"):
                state["url"] = "https://" + str(me["DNSName"]).rstrip(".") + ":8443"
                contract("devices.self-url-https", urlsplit(state["url"]).scheme == "https" and urlsplit(state["url"]).port == 8443)
        return rows

    def join_network(self):
        """Pair with every other PC signed in to the same Tailscale account, without a code.

        The other PC decides for itself from the identity Tailscale Serve gives the request. A PC removed by hand
        stays removed, and nothing joins while the other PCs could not reach this one back. Once this person let the
        other PCs reach this one, it keeps that on by itself (tailnet only; NEYVIA_NO_AUTO_REACH=1 leaves it to
        Let them reach it). Before that it only looks which PCs are there."""
        self.discover()
        with self.state() as state:
            on = bool(state["network"].get("on"))
            if not on:
                state["detail"] = "This PC doesn't link to your other PCs by itself yet. Choose Let them reach it to link the ones on your Tailscale account."
        if not on:
            return self.snapshot()
        if not can_link():
            # Port 8443 isn't opened for links that can't be made.
            with self.state() as state:
                state["detail"] = "This copy of Neyvia was made without its Mac keychain helper, so it can't link other PCs."
            return self.snapshot()
        with self.state() as state:
            reachable = state.get("reachable")
        problem = ""
        if not reachable and os.environ.get("NEYVIA_NO_AUTO_REACH", "").strip().lower() not in {"1", "true", "yes"}:
            try:
                self.make_reachable()
            except (OSError, PeerError, subprocess.SubprocessError) as exc:
                problem = str(exc)[:300]
        with self.state() as state:
            reachable_here = bool(state.get("reachable"))
            if not reachable_here:
                state["detail"] = (f"Your other PCs can't reach this one yet: {problem}" if problem
                                   else "Your other PCs can't reach this one yet. Choose Let them reach it.")
                candidates = []
            else:
                # A PC that didn't answer in time is still asked: pairing waits longer for its hello and checks it is Neyvia.
                candidates = [dict(row) for row in state["peers"].values()
                              if row.get("sameOwner") and row.get("status") in {"available", "no-answer"} and not _kept_out(state, row["id"], row.get("node"))]
        for row in candidates:
            try:
                self.pair({"device": row["id"], "join": True})
            except (OSError, PeerError) as exc:
                with self.state() as state:
                    if row["id"] in state["peers"]:
                        state["peers"][row["id"]]["error"] = str(exc)[:200]
        if reachable_here:
            self._finish_links()
        with self.state() as state:
            state["joinedAt"] = now()
        bus_for(self.root).emit("devices.changed", {"status": "network"})
        return self.snapshot()

    def network(self):
        """This PC and each PC joined through the same account, with what runs on it right now."""
        with self.state() as state:
            members = [dict(row) for row in state["peers"].values() if row.get("status") == "paired" and row.get("network") and row.get("role") != "phone-entry"]
            here = dict(state["here"])

        def ask(peer):
            row = self.public(peer)
            if not peer.get("online", True):
                return {**row, "agents": [], "reached": False}
            try:
                result = self.remote(peer, "network", timeout=6)
                with self.state() as state:
                    if peer["id"] in state["peers"]:
                        state["peers"][peer["id"]].update(online=True, lastSeen=now())
                return {**row, "online": True, "reached": True, "agents": result.get("agents", []), "totals": result.get("totals", {}),
                        "loading": result.get("loading", False), "version": result.get("version"), "continuityProtocol": result.get("continuityProtocol", 0), "features": result.get("features", [])}
            except PeerError as exc:
                return {**row, "agents": [], "reached": False, "error": str(exc)[:200] if exc.status != 404 else
                        "That PC runs an older Neyvia; update it to see its chats here."}
            except OSError:
                return {**row, "agents": [], "reached": False, "error": "It didn't answer just now."}
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(ask, members))
        identity = tailnet_identity()
        from .connected_device_bridge import continuity_version
        return {"here": {**here, **continuity_version(), **agents_here(self.root)}, "members": rows, "owner": identity and identity["login"]}

    def chat_call(self, peer_id, command, payload):
        """Run one chat command on another PC of the network, for a chat this PC shows as pc:<that PC>:<chat>."""
        if command not in NETWORK_CHAT_COMMANDS:
            raise PeerError("That works only on the PC the chat runs on", 409)
        with self.state() as state:
            peer = state["peers"].get(str(peer_id))
            peer = dict(peer) if peer and peer.get("status") == "paired" and peer.get("network") and peer.get("role") != "phone-entry" else None
        if not peer:
            raise PeerError("That PC is no longer in your network", 404)
        prefix = f"pc:{peer['id']}:"
        body = _chat_ids({key: value for key, value in (payload or {}).items() if not str(key).startswith("_")},
                         lambda value: value[len(prefix):] if value.startswith(prefix) else value)
        body = _plain_choices(body, prefix)
        if command == "connected_session_media_command":
            body = _picture_request(body, prefix)
        if command == "conductor_review_command" and isinstance(body.get("task"), str):
            body["task"] = body["task"].removeprefix(prefix)  # a step reads as pc:<that PC>:<step> here, as every id does
        if len(json.dumps(body)) > 60000:
            raise PeerError("Nothing was sent: this is too large for a chat on another PC. Send fewer or smaller pictures and files or a "
                            "shorter message, or open the chat on that PC", 413)
        from .connected_device_bridge import CONTINUITY_MUTATIONS
        if command in CONTINUITY_MUTATIONS or body.get("continuity"):
            hello = self.remote(peer, "hello", timeout=6)
            if hello.get("continuityProtocol") != 1:
                raise PeerError("Update Neyvia on that PC before changing its chats or handing over control; reading remains available.", 426)
        result = self.remote(peer, "network/chat", body={"command": command, "payload": body},
                             timeout=45 if command == "connected_session_send_command" else 20)
        with self.state() as state:
            if peer["id"] in state["peers"]:
                state["peers"][peer["id"]].update(online=True, lastSeen=now())
        if command == "connected_session_media_command":
            return _picture_response(result.get("data"))
        if command == "connected_provider_options_command":
            return result.get("data")  # models, access levels and ways to run: names of that PC's programs, no chat in them
        return _chat_ids(result.get("data"), lambda value: value if value.startswith("pc:") else prefix + value, _CHOICE_KEYS)

    def network_chats(self, limit=60, *, depths=None):
        """Read recent chats, or a longer list for a PC the person expanded. Keep the last list while offline."""
        depths = depths if isinstance(depths, dict) else {}
        with self.state() as state:
            members = [dict(row) for row in state["peers"].values() if row.get("status") == "paired" and row.get("network") and row.get("role") != "phone-entry"]
        cache_path = self.folder / "network-chats.json"
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = {}

        def ask(peer):
            row = {"id": peer["id"], "name": peer.get("name") or "Other PC"}
            seen = cached.get(peer["id"]) or {}
            try:
                if not peer.get("online", True):
                    raise PeerError("Offline right now", 503)
                # Only paired computers take part. Never forward the search words
                # or a peer-supplied command. Bound the work like the local list.
                requested = depths.get(peer["id"])
                wanted = min(6000, max(limit, requested)) if type(requested) is int else limit
                sessions, seen_ids = [], set()
                offset, more = 0, False
                for _ in range(20):
                    query = {"limit": min(300, wanted - len(sessions))}
                    if offset:
                        query["offset"] = offset
                    data = self.chat_call(peer["id"], "connected_sessions_list_command", query)
                    page = data.get("sessions") if isinstance(data, dict) else None
                    if not isinstance(page, list):
                        raise PeerError("That PC didn't send a chat list.", 502)
                    before = len(sessions)
                    for chat in page[:query["limit"]]:
                        if not isinstance(chat, dict) or not isinstance(chat.get("id"), str) or not chat["id"]:
                            raise PeerError("That PC sent an incomplete chat list.", 502)
                        if chat["id"] in seen_ids:
                            continue
                        seen_ids.add(chat["id"])
                        sessions.append(chat)
                    following = data.get("nextOffset")
                    more = type(following) is int and following > offset and len(sessions) > before
                    if not more or len(sessions) >= wanted:
                        break
                    offset = following
                total = data.get("total")
                if type(total) is not int or total < len(sessions):
                    total = len(sessions)
                return {**row, "online": True, "sessions": sessions, "total": total,
                        "more": more and len(sessions) >= wanted and len(sessions) < 6000, "at": now()}
            except PeerError as exc:
                error = "That PC runs an older Neyvia; update it to see its chats here." if exc.status == 404 else str(exc)[:200]
            except OSError:
                error = "It didn't answer just now."
            return {**row, "online": False, "error": error, "sessions": seen.get("sessions", []), "total": seen.get("total", 0), "at": seen.get("at")}

        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(ask, members))
        keep = {row["id"]: {key: row[key] for key in ("sessions", "total", "at")} for row in rows if row.get("sessions")}
        if keep != cached:
            _atomic(cache_path, keep)
        for row in rows:
            row["sessions"] = [{**session, "pc": {"id": row["id"], "name": row["name"], "online": row["online"]}} for session in row["sessions"]]
        return {"members": rows}

    def make_reachable(self):
        """Point Tailscale Serve's tailnet-only port 8443 at this backend, unless 8443 already serves something else.

        Tailnet only: Funnel (the public internet) is never turned on here."""
        from .connected_device_inventory import _tailscale_executable, _tailscale_process
        executable = _tailscale_executable()
        identity = tailnet_identity(fresh=True)
        if not executable or not identity:
            raise PeerError("Install Tailscale and sign in to it first", 409)
        target = f"http://127.0.0.1:{self.port}"
        use, proxy = self._port_use(executable, identity["dns"])
        mine = proxy in {target, target.replace("127.0.0.1", "localhost")}
        if proxy and not mine:
            # No web address in it: the window drops a reason that holds one.
            raise PeerError(f"Another program on this PC ({proxy.split('://')[-1].split('/')[0]}) already uses Tailscale's port 8443, so Neyvia left it alone.", 409)
        # Neyvia is served there already, beside another folder or site of this person: nothing has to change.
        beside = mine and use == "occupied" and not (sys.platform == "darwin" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1")
        if use not in {"empty", "ours"} and not beside:
            raise PeerError("Port 8443 of Tailscale is open to the whole internet on this PC, so Neyvia didn't put itself there." if use == "public" else
                            "Tailscale already serves something else on port 8443 of this PC; Neyvia left it alone", 409)
        if not proxy:
            completed = subprocess.run([executable, "serve", "--bg", "--https=8443", target], capture_output=True, text=True,
                                       encoding="utf-8", errors="replace", timeout=30, check=False, **_tailscale_process())
            if completed.returncode:
                if sys.platform == "darwin" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1":
                    raise PeerError("Tailscale Serve did not start. Check Tailscale on this Mac.", 502)
                raise PeerError("Tailscale Serve refused: " + (completed.stderr or completed.stdout).strip()[:300], 502)
        self.discover()
        return self.snapshot()

    def allow_network(self, args):
        """This person said yes: their other PCs and phone may reach this PC, and their PCs link by themselves.

        `folders` (and `inbox`, `writeAnywhere`), when given, is what those PCs can see, as in shares.set."""
        share = self.shares(args) if "folders" in args else None
        self.make_reachable()
        with self.state() as state:
            state["network"].update(on=True, at=now(), **({"share": share} if share else {}))
        self.wake.set()
        return self.snapshot()

    def close_network(self):
        """Take the yes back: join nothing by itself, and close port 8443 again if it is Neyvia that it serves."""
        from .connected_device_inventory import _tailscale_executable, _tailscale_process
        with self.state() as state:
            state["network"].update(on=False, at=now())
        executable, still = _tailscale_executable(), "Neyvia stopped linking PCs by itself, but port 8443 may still be open: "
        if executable:
            identity = tailnet_identity(fresh=True)
            if not identity:
                raise PeerError(still + "Tailscale didn't answer or is signed out. Check it, then try again.", 503)
            try:
                use, proxy = self._port_use(executable, identity["dns"])
                if use != "ours" and proxy in {f"http://{host}:{self.port}" for host in ("127.0.0.1", "localhost")}:
                    raise PeerError("Tailscale opens it to the whole internet. Turn that off in Tailscale." if use == "public" else
                                    "Tailscale serves something else there too, so Neyvia left it alone. Take Neyvia off it in Tailscale.", 409)
                if use == "ours":
                    completed = subprocess.run([executable, "serve", "--https=8443", "off"], capture_output=True, text=True, encoding="utf-8",
                                               errors="replace", timeout=30, check=False, **_tailscale_process())
                    if completed.returncode:
                        raise PeerError((completed.stderr or completed.stdout).strip()[:300], 502)
            except (OSError, PeerError, subprocess.SubprocessError) as exc:
                raise PeerError(still + str(exc)[:300], 502) from None
        with self.state() as state:
            state.update(reachable=False, detail="This PC isn't open to your other PCs. Choose Let them reach it to link the ones on your Tailscale account.")
        bus_for(self.root).emit("devices.changed", {"status": "network"})
        return self.snapshot()

    def _port_use(self, executable, dns):
        """What Tailscale serves on this PC's port 8443: ("empty" | "ours" | "occupied" | "public" | "unknown", the site proxied there now)."""
        from .connected_device_inventory import _private_serve_route, _tailscale_serve
        try:
            serve = _tailscale_serve(executable)
            web, address = dict(serve.get("Web") or {}), f"{dns}:8443"
            ours = [{"/": {"Proxy": f"http://{host}:{self.port}{end}"}} for host in ("127.0.0.1", "localhost") for end in ("", "/")]
            for name in [name for name in web if name != address and name.endswith(":8443") and (web[name] or {}).get("Handlers") in ours]:
                web.setdefault(address, web.pop(name))  # Neyvia itself, under the name this PC had before it was renamed in Tailscale
            use = _private_serve_route({**serve, "Web": web}, dns, 8443, self.port)
            route = ((serve.get("Web") or {}).get(address) or {}).get("Handlers") or {}
            return use, str((route.get("/") or {}).get("Proxy") or "").rstrip("/")
        except (OSError, ValueError, RuntimeError, AttributeError, TypeError, subprocess.TimeoutExpired):
            raise PeerError("Neyvia could not read what Tailscale serves on this PC, so it changed nothing. Try again in a minute.", 503) from None

    def file_list(self, peer, args):
        share = peer["iShare"]
        places = [{**row, "kind": "shared"} for row in share["folders"]] + [{"name": "Inbox", "path": share["inbox"], "kind": "inbox", "write": True}]
        if not args.get("path"):
            return {"ok": True, "device": peer["id"], "path": None, "places": places, "entries": [], "share": share}
        path = self.scoped(peer, args["path"])
        result = list_folder(self.root, {**args, "path": str(path)})
        result["entries"] = [row for row in result["entries"] if self._readable(peer, row["path"])]
        place = max((row for row in places if _inside(path, Path(row["path"]))), key=lambda row: len(row["path"]))
        result.update(device=peer["id"], place=place, parent=None if path == Path(place["path"]) else str(path.parent))
        result["crumbs"] = [row for row in result["crumbs"] if _inside(Path(row["path"]), Path(place["path"]))]
        return result

    def _readable(self, peer, path):
        try:
            self.scoped(peer, path)
            return True
        except (ValueError, OSError):
            return False

    def destination(self, peer, args):
        # Writes may be permitted where reads are not. Reserve a destination
        # without exposing an unshared folder's directory listing.
        folder = self.scoped(peer, args["path"], write=True)
        name = _filename(args["name"])
        if not folder.is_dir():
            raise PeerError("Send needs an existing destination folder")
        wanted = self.scoped(peer, str(folder / name), write=True)  # the name itself may be a private place of Home
        with self.state():
            target = _unique(wanted)
            if args.get("kind") == "folder":
                while True:
                    try:
                        target.mkdir()
                        break
                    except FileExistsError:
                        target = _unique(target)
        return {"path": str(target)}

    def file_stat(self, peer, args):
        path = self.scoped(peer, args["path"])
        result = stat_path(self.root, {**args, "path": str(path)})
        result["device"] = peer["id"]
        if args.get("hash") and path.is_file():
            if path.stat().st_size > 2 * 1024 ** 3:
                raise PeerError("Hash inspection is limited to 2 GB")
            result["sha256"] = self.file_hash(path)
        return result

    def file_hash(self, path):
        info = path.stat()
        key = (str(path), info.st_size, info.st_mtime_ns)
        if key not in self.hashes:
            self.hashes[key] = _hash(path)
            if len(self.hashes) > 1000:
                self.hashes = {key: self.hashes[key]}
        return self.hashes[key]

    def tree(self, peer, path, rebuildable=False, windows=False):
        base = self.scoped(peer, path)
        if not base.is_dir():
            raise PeerError("Choose a folder")
        found = _survey(base, lambda child: self.scoped(peer, child, within=base), rebuildable, windows)
        for row in found["leftOut"]:
            private = _private_place(base / row["path"])
            if private and not _inside(base, private):
                row.update(path="", why="private")  # what this PC keeps for itself in Home is not named to another one
        return {**found, "leftOut": found["leftOut"][:MAX_FILES]}

    def many(self, peer, args):
        """The small files of a folder another PC takes, in one answer."""
        base = self.scoped(peer, args["path"])
        rows, parts, total = [], [], 0
        if not isinstance(args.get("files"), list) or len(args["files"]) > MANY_FILES:
            raise PeerError("Ask for fewer files at once")
        for asked in args["files"]:
            path = self.scoped(peer, base / _rel(asked["rel"]), within=base)
            if not path.exists():
                raise PeerError(f'"{asked["rel"]}" is not in that folder any more. Start the copy again.', 409)
            info = path.stat()
            total += info.st_size
            if not stat.S_ISREG(info.st_mode):
                raise PeerError("Choose files in that folder", 403)
            if total > MANY_BYTES:
                raise PeerError("Ask for fewer files at once")
            data = path.read_bytes()
            if (len(data), path.stat().st_mtime_ns) != (int(asked["size"]), int(asked["mtime"])):
                raise PeerError(f'The remote source changed ("{asked["rel"]}"); start a new transfer', 409)
            rows.append({"rel": asked["rel"], "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            parts.append(data)
        return _packed({"files": rows}, parts)

    def upload_many(self, peer, query, data, chunk_hash):
        """Small files and empty folders for a folder this PC made for a copy (destination), many in one request."""
        base = self.scoped(peer, query["path"], write=True)
        digest = hashlib.sha256(data).hexdigest()
        if not chunk_hash or not hmac.compare_digest(digest, chunk_hash):
            raise PeerError("Chunk SHA-256 mismatch", 409)
        folders, files = _unpacked(data)
        if not base.is_dir():
            raise PeerError("The folder of this copy is gone. Cancel it and start it again.", 409)
        with self._finish_lock(str(base)):  # a sender that gave up waiting sends the same files again
            _save_many(base, folders, files, lambda path: self.scoped(peer, path, write=True, within=base))
        return {"ok": True, "files": len(files), "sha256": digest}

    def upload(self, peer, query, data, chunk_hash):
        identity = query["id"]
        if not identity.isalnum() or len(identity) > 100:
            raise PeerError("Invalid transfer id")
        path = self.scoped(peer, query["path"], write=True)
        offset, total = int(query["offset"]), int(query["total"])
        digest = hashlib.sha256(data).hexdigest()
        if len(data) > CHUNK or not 0 <= offset <= total <= MAX_TOTAL or offset + len(data) > total:
            raise PeerError("Invalid upload range")
        if not chunk_hash or not hmac.compare_digest(digest, chunk_hash):
            raise PeerError("Chunk SHA-256 mismatch", 409)
        with self.state() as state:
            row = state["uploads"].get(identity)
            if not row:
                _forget_old_uploads(state)
                if _too_many_begun(state, peer["id"], total):
                    _forget_old_uploads(state, keep_unfinished=86400, device=peer["id"])  # what nobody touched since yesterday makes room
                    if _too_many_begun(state, peer["id"], total):
                        raise PeerError("The other PC already holds many unfinished files from this one. Finish or cancel some of those transfers, then try again.", 429)
                path.parent.mkdir(parents=True, exist_ok=True)
                path = _unique(path)
                row = {"device": peer["id"], "path": str(path), "requested": query["path"], "total": total, "chunks": []}
                state["uploads"][identity] = row
            if row["device"] != peer["id"] or row["requested"] != query["path"] or row["total"] != total:
                raise PeerError("Transfer id belongs to another file", 409)
            if row.get("finished"):
                raise PeerError("That upload is finished", 409)
            if len(row["chunks"]) > total // CHUNK + 1000:  # each piece is written down; a sender uses whole ones
                raise PeerError("That file arrives in too many small pieces", 429)
            target = self.scoped(peer, row["path"], write=True)
            received = _received(target, row)
            if offset != received:
                raise PeerError(f"Resume at verified offset {received}", 409)
            part = target.with_name(target.name + ".neyvia-part")
            with part.open("ab") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            row["chunks"].append({"length": len(data), "sha256": digest})
            row["at"] = time.time()
            _atomic(part.with_name(part.name + ".json"), row)
            return {"received": offset + len(data), "sha256": digest}

    def upload_status(self, peer, identity):
        with self.state() as state:
            row = state["uploads"].get(identity)
            if not row:
                return {"received": 0}
            if row["device"] != peer["id"]:
                raise PeerError("That transfer belongs to another PC", 403)
            path = self.scoped(peer, row["path"], True)
            if row.get("finished"):
                return {"received": row["total"], "finished": True, "path": row["path"], "sha256": row["sha256"]}
            return {"received": _received(path, row)}

    def _finish_lock(self, identity):
        return self.finishing[hash(str(identity)) % len(self.finishing)]

    def finish(self, peer, args):
        """Check the whole file against the sender's SHA-256, then give it its name.

        A big file takes minutes to read, so that happens outside the devices lock: every other request from a linked
        PC needs it. A repeated finish waits here and finds the first one's answer."""
        def upload(state):
            row = state["uploads"].get(args["id"])
            if not row or row["device"] != peer["id"]:
                raise PeerError("Unknown upload", 404)
            known = state["peers"].get(peer["id"]) or {}
            if known.get("status") != "paired":
                raise PeerError("Bad or revoked pair token", 401)
            return row, self.scoped(known, row["path"], True)

        with self._finish_lock(args["id"]):
            with self.state() as state:
                row, path = upload(state)
                if row.get("finished"):
                    return {"ok": True, "path": str(path)}
                part = path.with_name(path.name + ".neyvia-part")
                complete = _received(path, row) == row["total"] and part.exists()
            matches = complete and hmac.compare_digest(_hash(part), str(args.get("sha256")))
            with self.state() as state:
                row, path = upload(state)  # the pair may have been unlinked, or its folders changed, in the meantime
                if not matches:
                    _drop_part(path)
                    state["uploads"].pop(args["id"])
                    raise PeerError("File SHA-256 mismatch; partial copy dropped", 409)
                destination = _publish(part, _unique_finished(path))
                part.with_name(part.name + ".json").unlink(missing_ok=True)
                row.update(finished=True, finishedAt=time.time(), path=str(destination), sha256=args["sha256"])
                row.pop("chunks", None)
                return {"ok": True, "path": str(destination)}

    def cancel_upload(self, peer, args):
        with self._finish_lock(args["id"]), self.state() as state:
            row = state["uploads"].get(args["id"])
            if row and row["device"] == peer["id"]:
                if not row.get("finished"):
                    _drop_part(self.scoped(peer, row["path"], True))
                state["uploads"].pop(args["id"])
        return {"ok": True}


def _received(target, row):
    """How much of an upload is here. Every chunk was checked when it arrived and finish() checks the whole file, so
    what is here is read again only when some of it is missing. More than was recorded is a chunk that was cut off."""
    recorded = sum(chunk["length"] for chunk in row.get("chunks", []))
    part = target.with_name(target.name + ".neyvia-part")
    size = part.stat().st_size if part.is_file() else 0
    if size < recorded:
        return _verified_part(target, row)
    if size > recorded:
        os.truncate(part, recorded)
    return recorded


def _too_many_begun(state, device, total):
    begun = [row["total"] for row in state["uploads"].values() if row["device"] == device and not row.get("finished")]
    return len(begun) >= MAX_OPEN_UPLOADS or sum(begun) + total > MAX_OPEN_BYTES


def _forget_old_uploads(state, keep=7 * 86400, keep_unfinished=30 * 86400, device=None, most=KEPT_UPLOADS):
    """A finished upload's row only answers a sender that asks again; after a week nobody does. An unfinished one waits a
    month for its sender: then the part that arrived goes too, and a sender that comes back starts that file again."""
    current = time.time()
    finished = sorted((row.get("finishedAt") or current, key) for key, row in state["uploads"].items() if row.get("finished"))
    for _, key in finished[:-most]:
        del state["uploads"][key]
    for key, row in list(state["uploads"].items()):
        if row.get("finished"):
            row.pop("chunks", None)
            if row.setdefault("finishedAt", current) + keep < current:
                del state["uploads"][key]
        elif device in (None, row["device"]) and row.setdefault("at", current) + keep_unfinished < current:
            try:
                _drop_part(Path(row["path"]))
            except OSError:  # a program holds it, or its disk refuses: try again with the next file
                continue
            del state["uploads"][key]


def _verified_part(target, row):
    part = target.with_name(target.name + ".neyvia-part")
    offset, good = 0, []
    if part.exists():
        with part.open("r+b") as stream:
            for chunk in row.get("chunks", []):
                data = stream.read(chunk["length"])
                if len(data) != chunk["length"] or hashlib.sha256(data).hexdigest() != chunk["sha256"]:
                    break
                offset += len(data)
                good.append(chunk)
            stream.truncate(offset)
    row["chunks"] = good
    return offset


def _drop_part(path):
    part = path.with_name(path.name + ".neyvia-part")
    part.unlink(missing_ok=True)
    part.with_name(part.name + ".json").unlink(missing_ok=True)


def _unique_finished(path):
    original, index = path, 2
    while path.exists():
        path = original.with_name(f"{original.stem} ({index}){original.suffix}")
        index += 1
    return path


def _publish(part, target):
    # Refuses a destination that appeared after naming.
    from .file_links import publish_new
    while True:
        try:
            publish_new(part, target)
            return target
        except FileExistsError:
            target = _unique_finished(target)


_instances = {}
_instances_lock = threading.Lock()


def _newest(rows, limit=30):
    """Newest transfer first (the manual reads .transfers.0); same-second starts keep the later one first."""
    return sorted(list(rows)[::-1], key=lambda row: str(row["startedAt"]), reverse=True)[:limit]


def devices_for(root):
    key = str(Path(root).resolve())
    with _instances_lock:
        if key not in _instances:
            _instances[key] = Devices(root)
        return _instances[key]


# A chat on another PC of the network shows here as pc:<that PC's id>:<its id>. These are the chat commands
# such a PC may run here; the peer route checks it is still a same-account member on every call.
NETWORK_CHAT_COMMANDS = frozenset({
    "connected_network_chats_command",
    "conductor_get_command",
    "conductor_control_command",
    "conductor_review_command",
    "connected_sessions_list_command",
    "connected_session_read_command",
    "connected_session_media_command",
    "connected_session_tool_output_command",
    "connected_session_send_command",
    "connected_session_steer_command",
    "connected_session_stop_command",
    "connected_session_answer_command",
    "connected_session_mark_seen_command",
    # What the chat screen reads beside the messages: the model list, context use, a turn's steps, helpers and changes.
    "connected_provider_options_command",
    "connected_session_context_command",
    "connected_session_turn_activity_command",
    "connected_session_run_view_command",
    "connected_session_story_command",
    "connected_subagent_read_command",
    "connected_session_workspace_command",
    "connected_session_file_diff_command",
})
_CHAT_ID_KEYS = frozenset({"id", "sessionId", "runId", "itemId", "session_id", "run_id"})
_REMOTE_CHAT = re.compile(r"pc:([0-9A-Za-z_-]{1,64}):.")


# What is chosen or answered, and what a tool was given: an "id" in there names a choice, never a chat, run or item.
_CHOICE_KEYS = frozenset({"models", "permissionModes", "transports", "runtimes", "efforts", "plugins", "skills", "mcpServers",
                          "questions", "options", "answers", "choices", "permissions", "input", "arguments"})


def _chat_ids(value, change, choices=frozenset(), ids=_CHAT_ID_KEYS):
    """Every chat, run and item id in a chat command's payload or answer, changed by `change`. A plain "id" under a key in
    `choices` stays as it is."""
    if isinstance(value, list):
        return [_chat_ids(row, change, choices, ids) for row in value]
    if isinstance(value, dict):
        return {key: row if key in {"device", "owner", "from", "to", "executor"} and isinstance(row, dict) and "id" in row
                else change(row) if key in ids and isinstance(row, str) and row
                else _chat_ids(row, change, choices, ids - {"id"} if key in choices else ids)
                for key, row in value.items()}
    return value


def _plain_choices(body, prefix):
    """A message's choices and an answer without `prefix`. Neyvia before 25 Dec put the PC's name in front of every "id" it
    showed, those of models, access levels and questions too; an open window or a saved choice still sends them so."""
    def plain(value):
        if isinstance(value, str):
            return value.removeprefix(prefix)
        if isinstance(value, list):
            return [plain(row) for row in value]
        return {plain(key): plain(row) for key, row in value.items()} if isinstance(value, dict) else value
    return {key: plain(row) if key in {"options", "response"} else row for key, row in body.items()}


def _picture_request(payload, prefix=""):
    """A reference in a chat on this computer, never a path or a request to a third computer."""
    from .connected_sessions.registry import parse_session_id
    identity = payload.get("id")
    media = str(payload.get("mediaRef") or "").removeprefix(prefix)
    if not parse_session_id(identity) or not re.fullmatch(r"[0-9a-f]{64}", media):
        raise PeerError("This picture needs a chat and its picture reference.", 400)
    return {"id": identity, "mediaRef": media}


def _picture_response(data):
    from .connected_sessions.api import MAX_MEDIA_COMMAND_BYTES
    if not isinstance(data, dict) or data.get("mime") not in ("image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp"):
        raise PeerError("Only pictures can be viewed here. Open this file on the other computer.", 415)
    encoded = data.get("data")
    if not isinstance(encoded, str) or not encoded or len(encoded) > ((MAX_MEDIA_COMMAND_BYTES + 2) // 3) * 4:
        raise PeerError("This picture is empty or too large to show here.", 413)
    return {"mime": data["mime"], "data": encoded}


def remote_chat(payload):
    """The network PC a chat command is for (its id), or None for a chat on this PC."""
    for key in ("id", "sessionId", "runId"):
        match = _REMOTE_CHAT.match(str((payload or {}).get(key) or ""))
        if match:
            return match.group(1)
    return None


def agents_here(root, backend=None):
    """The top-level chats and agents on this PC, trimmed for another PC of the same owner."""
    from .agents_overview import overview
    from .neyvia_workspace_tools import workspace_for
    try:
        value = overview(workspace_for(root, backend))
    except Exception as exc:  # the network view still lists the PC when its agent graph can't be read
        return {"agents": [], "totals": {}, "loading": False, "error": str(exc)[:200]}
    keep = ("id", "title", "state", "activity", "app", "project", "lastActivityAt", "model", "sessionId")  # sessionId: the chat's own title
    rows = [{key: row.get(key) for key in keep} for row in value.get("nodes", []) if not row.get("parentId")]
    return {"agents": rows[:25], "totals": value.get("totals", {}), "loading": bool(value.get("loading"))}


RETRY_SECONDS = 30  # a same-account PC that didn't answer is asked again this soon, then less often


def _needs_retry(service):
    """True while one of this person's online PCs didn't answer hello or answered as something else."""
    with service.state() as state:
        return any(row.get("sameOwner") and row.get("online") and row.get("status") in {"no-answer", "not-neyvia"}
                   and not _kept_out(state, row.get("id"), row.get("node")) for row in state["peers"].values())


def keep_network(root, port, interval=300, start=20):
    """Join this PC's same-account PCs shortly after start, then every few minutes (tailscale missing, or this person never
    let their other PCs reach this one: nothing happens, not even a look around).

    A same-account PC that didn't answer is asked again after 30 s, then 60 s, 120 s... up to the normal interval."""
    service = devices_for(root)
    service.port = port
    service.wake.wait(start)
    misses = 0
    while True:
        service.wake.clear()
        wait = interval
        try:
            with service.state() as state:
                on = bool(state["network"].get("on"))
            if on and tailnet_identity(fresh=True):
                service.join_network()
                misses = misses + 1 if _needs_retry(service) else 0
                if misses:
                    wait = min(interval, RETRY_SECONDS * 2 ** (misses - 1))
                contract("devices.retry-soon", misses != 1 or wait <= RETRY_SECONDS)
                # Search for the shared phone entry here, in the background, so no snapshot or hello waits on it.
                from .phone_entry_discovery import shared_phone_entry
                shared_phone_entry(root)
        except Exception:  # a background sweep never takes the backend down; the next sweep retries
            pass
        service.wake.wait(wait)


def bind_peer_backend(backend, handler):
    """The devices service, told which port this backend really listens on.

    This PC's own address is never learned here: any device of the tailnet can say hello with a Host of its choice, and
    the saved address is where this person's other PCs send their pair token. Only Tailscale names this PC (discover, own_url)."""
    devices = devices_for(backend.root)
    try:
        devices.port = int(handler.server.server_address[1])
    except (AttributeError, IndexError, TypeError, ValueError):
        pass
    return devices


def _transfer_update(service, identity, **changes):
    with service.state() as state:
        row = state["transfers"][identity]
        previous = row["status"]
        if row["status"] in {"paused", "cancelled"}:
            changes.pop("status", None)
        row.update(changes, updatedAt=now())
        result = dict(row)
    current = time.monotonic()
    if previous != result["status"] or not changes or current - service.progress_events.get(identity, 0) >= 1:
        service.progress_events[identity] = current
        bus_for(service.root).emit("devices.transfer", result)
    return result


def _active(service, identity):
    with service.state() as state:
        return state["transfers"][identity]["status"] not in {"paused", "cancelled"}


def _batch(files, number):
    """The small files from here on that fit in one request."""
    rows, size, words = [], 0, 0
    for item in files[number:number + MANY_FILES]:
        size, words = size + item["size"], words + 100 + len(json.dumps(item["rel"]))  # the list of names has a limit too
        if item.get("finished") or not item["rel"] or item["size"] > SMALL_FILE or size > MANY_BYTES or (rows and words > 60000):
            break
        rows.append(item)
    return rows


def _send_many(service, peer, transfer, batch, folders=()):
    rows, parts, base = [], [], _local(service.root, transfer["from"])
    for item in batch:
        origin = _local(service.root, item["from"], base)
        data = origin.read_bytes()
        if (len(data), origin.stat().st_mtime_ns) != (item["size"], item["mtime"]):
            raise PeerError(f'The source changed ("{item["rel"]}"); start a new transfer')
        rows.append({"rel": item["rel"], "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        parts.append(data)
    body = _packed({"files": rows, "folders": list(folders)}, parts)
    digest = hashlib.sha256(body).hexdigest()
    answer = service.remote(peer, "files/many?" + urlencode({"path": transfer["to"]}), method="PUT", body=body,
                            headers={"X-Neyvia-Chunk-Sha256": digest}, timeout=90)
    if answer.get("sha256") != digest:
        raise PeerError("The remote PC did not verify these files")
    return [row["sha256"] for row in rows]


def _take_many(service, peer, transfer, batch):
    asked = [{key: item[key] for key in ("rel", "size", "mtime")} for item in batch]
    data, headers = service.remote(peer, "files/many", body={"path": transfer["from"], "files": asked}, raw=True, timeout=90)
    if hashlib.sha256(data).hexdigest() != headers["X-Neyvia-Chunk-Sha256"]:
        raise PeerError("Remote chunk SHA-256 mismatch")
    _, files = _unpacked(data)
    if [(row["rel"], row["size"]) for row, _ in files] != [(item["rel"].replace("\\", "/"), item["size"]) for item in batch]:
        raise PeerError("The remote PC answered with other files")
    base = _local(service.root, transfer["to"])
    _save_many(base, [], files, lambda path: _local(service.root, path, base))
    return [row["sha256"] for row, _ in files]


def _copies_many(service, peer):
    try:
        return bool(service.remote(peer, "files/many").get("files"))
    except PeerError as exc:
        if exc.status == 404:  # an older Neyvia: one file at a time
            return False
        raise


def _make_folders(service, peer, transfer, plan, many):
    """The folders with nothing in them; the others come with their files."""
    folders = plan["folders"]
    if transfer["direction"] == "take":
        for rel in folders:
            _local(service.root, Path(transfer["to"]) / rel).mkdir(parents=True, exist_ok=True)
    elif many:
        for start in range(0, len(folders), 50):
            _send_many(service, peer, transfer, [], folders[start:start + 50])
    else:
        made = set(plan.get("made", []))  # asked for twice, that PC makes a second one beside it
        for rel in folders:
            parts = rel.split("/")
            for depth in range(1, len(parts) + 1):
                place = "/".join([transfer["to"], *parts[:depth]])
                if place in made:
                    continue
                parent, _, name = place.rpartition("/")
                if not _same_place(service.remote(peer, "files/destination", body={"path": parent, "name": name, "kind": "folder"})["path"], place):
                    raise _taken(rel)
                made.add(place)
                _mark(service.folder, transfer["id"], [[-2, "", place]])


def _drop_cancelled(service, identity):
    """What a cancelled copy leaves behind: its file list here, and the piece of the one file that was on its way.
    Files are copied in order, so only the first unfinished one can have a piece."""
    with service.state() as state:
        row = dict(state["transfers"][identity])
    try:
        plan = _load_plan(service.folder, identity)
    except PeerError:  # dropped already
        return
    number = next((number for number, item in enumerate(plan["files"]) if not item.get("finished")), None)
    if number is not None and not row.get("held"):
        try:
            if row["direction"] == "take":
                _drop_part(_local(service.root, Path(row["to"]) / plan["files"][number]["rel"]))
            else:
                service.remote(service.peer(row["device"]), "files/upload/cancel", body={"id": identity + str(number)})
        except (OSError, ValueError):
            kept = (f"{row['deviceName']} didn't answer, so a piece of one file may stay there for up to a month." if row["direction"] == "send"
                    else f"A piece of one file could not be removed; it ends in .neyvia-part and is in {row['to']}.")
            with service.state() as state:
                state["transfers"][identity]["error"] = "Cancelled. " + kept
    _drop_plan(service.folder, identity)


def _why_stopped(exc):
    """What the person reads when a copy stops: a file that is gone or closed by its name, not as an error code."""
    if isinstance(exc, FileNotFoundError) and exc.filename:
        return f'"{Path(exc.filename).name}" is not there any more. Start the copy again.'
    if isinstance(exc, OSError) and exc.filename and exc.strerror:
        return f'"{Path(exc.filename).name}" could not be opened or saved: {exc.strerror}'
    return str(exc)[:500]


def _copy_worker(service, identity):
    try:
        with service.state() as state:
            transfer = dict(state["transfers"][identity])
        if transfer["status"] == "done":  # Resume was pressed twice, and the first press brought it to its end
            return
        peer = service.peer(transfer["device"])
        plan = _load_plan(service.folder, identity)
        files, folder, target_root = plan["files"], transfer["kind"] == "folder", transfer["to"]
        base = _local(service.root, transfer["from"] if transfer["direction"] == "send" else target_root) if folder else None
        progress, completed, skipped, ahead, started = 0, 0, 0, 0, time.monotonic()

        def speed(done):
            return int((done - skipped) / max(.001, time.monotonic() - started))

        _transfer_update(service, identity, status="running", error="")
        many = folder and (bool(plan["folders"]) or any(not item.get("finished") for item in files)) and _copies_many(service, peer)
        if plan["folders"]:
            _make_folders(service, peer, transfer, plan, many)
            _mark(service.folder, identity, [[-1, "", ""]])
        for number, item in enumerate(files):
            if number < ahead:  # went along with the files before it
                continue
            if transfer["direction"] == "send" and item.get("finished"):
                progress += item["size"]
                skipped += item["size"]
                completed += 1
                continue
            if not _active(service, identity):
                return
            batch = _batch(files, number) if many else []
            if batch:
                digests = (_send_many if transfer["direction"] == "send" else _take_many)(service, peer, transfer, batch)
                _mark(service.folder, identity, [[number + index, digest, str(Path(target_root) / batch[index]["rel"])] for index, digest in enumerate(digests)])
                ahead = number + len(batch)
                progress += sum(row["size"] for row in batch)
                completed += len(batch)
                _transfer_update(service, identity, done=progress, files={"done": completed, "total": len(files)}, sha256=digests[-1], bytesPerSecond=speed(progress))
                continue
            upload_id = identity + str(number)
            if transfer["direction"] == "send":
                place = target_root + ("/" + item["rel"] if item["rel"] else "")
                origin = _local(service.root, item["from"], base)  # a link may lead elsewhere by now
                digest = _hash(origin)
                info = origin.stat()
                if info.st_size != item["size"] or info.st_mtime_ns != item["mtime"]:
                    raise PeerError("The source changed; start a new transfer")
                status = service.remote(peer, "files/upload?" + urlencode({"id": upload_id}), timeout=_patience(item["size"]))
                offset = int(status["received"])
                if status.get("finished"):
                    if status.get("sha256") != digest:
                        raise PeerError("The completed remote file has a different SHA-256")
                    actual = status["path"]
                else:
                    with origin.open("rb") as stream:
                        stream.seek(offset)
                        while offset < item["size"] or (item["size"] == 0 and offset == 0):
                            if not _active(service, identity):
                                return
                            data = stream.read(min(CHUNK, item["size"] - offset))
                            if not data and item["size"]:
                                raise PeerError("The source changed while copying")
                            chunk_hash = hashlib.sha256(data).hexdigest()
                            result = service.remote(peer, "files/upload?" + urlencode({"id": upload_id, "path": place, "offset": offset, "total": item["size"]}),
                                                    method="PUT", body=data, headers={"X-Neyvia-Chunk-Sha256": chunk_hash})
                            if result.get("sha256") != chunk_hash or int(result["received"]) != offset + len(data):
                                raise PeerError("The remote PC did not verify this chunk")
                            offset += len(data)
                            _transfer_update(service, identity, done=progress + offset, bytesPerSecond=speed(progress + offset))
                            if not item["size"]:
                                break
                    if origin.stat().st_mtime_ns != info.st_mtime_ns:
                        raise PeerError("The source changed while copying")
                    if not _active(service, identity):
                        return
                    _transfer_update(service, identity, status="verifying")
                    actual = service.remote(peer, "files/upload/finish", body={"id": upload_id, "sha256": digest}, timeout=_patience(item["size"]))["path"]
                if folder and not _same_place(actual, place):  # it got another name there, so this is not the folder that was sent
                    raise _taken(item["rel"])
            else:
                target = _local(service.root, item.get("actualTo") or Path(target_root) / item["rel"], base)
                if item.get("finished"):
                    if target.is_file() and _hash(target) == item["sha256"]:
                        progress += item["size"]
                        skipped += item["size"]
                        completed += 1
                        continue
                    raise PeerError("A completed local copy changed; start a new transfer")
                target.parent.mkdir(parents=True, exist_ok=True)
                metadata_path = target.with_name(target.name + ".neyvia-part.json")
                metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {"chunks": [], "from": item["from"], "size": item["size"]}
                if metadata.get("from") != item["from"] or metadata.get("size") != item["size"]:
                    raise PeerError("Partial file belongs to a different source")
                offset = _verified_part(target, metadata)
                part = target.with_name(target.name + ".neyvia-part")
                digest = metadata.get("sha256")
                wait = _patience(item["size"])  # that PC reads the whole file before its first answer, then remembers its SHA-256
                while offset < item["size"] or (item["size"] == 0 and not digest):
                    if not _active(service, identity):
                        return
                    data, headers = service.remote(peer, "files/raw?" + urlencode({"path": item["from"], "offset": offset, "length": min(CHUNK, item["size"] - offset)}), raw=True, timeout=wait)
                    wait = 15
                    if int(headers["X-Neyvia-Size"]) != item["size"] or str(headers["X-Neyvia-Mtime"]) != str(item["mtime"]):
                        raise PeerError("The remote source changed; start a new transfer")
                    whole_hash = headers["X-Neyvia-Sha256"]
                    if digest and whole_hash != digest:
                        raise PeerError("The remote source changed between chunks")
                    digest = whole_hash
                    chunk_hash = hashlib.sha256(data).hexdigest()
                    if chunk_hash != headers["X-Neyvia-Chunk-Sha256"]:
                        raise PeerError("Remote chunk SHA-256 mismatch")
                    if len(data) != min(CHUNK, item["size"] - offset):
                        raise PeerError("Remote chunk range is incomplete")
                    with part.open("ab") as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                    metadata["chunks"].append({"length": len(data), "sha256": chunk_hash})
                    metadata["sha256"] = digest
                    _atomic(metadata_path, metadata)
                    offset += len(data)
                    _transfer_update(service, identity, done=progress + offset, bytesPerSecond=speed(progress + offset))
                    if not item["size"]:
                        break
                if not _active(service, identity):
                    return
                _transfer_update(service, identity, status="verifying")
                if _hash(part) != digest:
                    _drop_part(target)
                    raise PeerError("File SHA-256 mismatch; partial copy dropped", 409)
                if folder and target.exists():
                    if not target.is_file() or _hash(target) != digest:
                        raise _taken(item["rel"])
                    part.unlink()  # it arrived just before this PC stopped
                else:
                    target = _publish(part, _unique_finished(target))
                metadata_path.unlink(missing_ok=True)
                actual = str(target)
            _mark(service.folder, identity, [[number, digest, actual]])
            progress += item["size"]
            completed += 1
            _transfer_update(service, identity, status="running", done=progress, files={"done": completed, "total": len(files)}, sha256=digest,
                             **({} if folder else {"to": actual}))
        if _transfer_update(service, identity, status="done", finishedAt=now(), done=transfer["size"])["status"] == "done":
            _drop_plan(service.folder, identity)
    except (OSError, ValueError, KeyError) as exc:
        if _active(service, identity):
            _transfer_update(service, identity, status="failed", error=_why_stopped(exc), finishedAt=now())
    finally:
        try:
            with service.state() as state:
                cancelled = state["transfers"].get(identity, {}).get("status") == "cancelled"
            if cancelled:
                _drop_cancelled(service, identity)
        finally:
            with service.lock:
                service.workers.discard(identity)


def _start_worker(service, identity):
    with service.lock:
        if identity in service.workers:
            return
        service.workers.add(identity)
        threading.Thread(target=_copy_worker, args=(service, identity), daemon=True).start()


def _place(service, peer, transfer):
    """Make the place the copy goes to, once everything else about it is settled: a refused copy leaves nothing behind."""
    if transfer["direction"] == "send":
        return service.remote(peer, "files/destination", body={"path": transfer["into"], "name": transfer["name"], "kind": transfer["kind"]})["path"]
    folder = _local(service.root, transfer["into"])
    folder.mkdir(parents=True, exist_ok=True)
    if not folder.is_dir():
        raise PeerError("Take needs a local destination folder")
    with service.state():
        target = _unique(folder / transfer["name"])
        while True:
            try:
                if transfer["kind"] == "folder":
                    target.mkdir()
                else:
                    target.with_name(target.name + ".neyvia-part").open("xb").close()
                return str(target)
            except FileExistsError:
                target = _unique(target)


def _start_transfer(service, direction, args, source):
    """Copy a file or folder to or from another PC.

    A folder that can't go whole is announced first. The window gets a paused copy (transfer.resume copies the rest) and a
    notice; look=true only answers with what would be copied and left out. An agent is refused with the same words, and
    passes `leaveOut` back, which stands for exactly the list it was told."""
    look, rebuildable = source == "ui" and bool(args.get("look")), args.get("rebuildable") is True
    survey = {"folders": [], "leftOut": [], "links": 0}
    peer = service.peer(args["device"])
    if direction == "send" and source != "ui":
        from .neyvia_workspace_tools import workspace_for
        approval = workspace_for(service.root).require_approval("devices:send:" + peer["id"], "Allow models to send files to " + peer["name"], {"device": peer["id"]})
        if approval:
            return approval
    origin = str(args["from"])
    if direction == "take":
        info = service.remote(peer, "files/stat", body={"path": origin})
        info["name"] = _filename(info["name"])
        folder = _local(service.root, args.get("to") or Path.home() / "Downloads" / ("From " + "".join(c for c in peer["name"] if c.isalnum() or c in " -_")[:80]))
        if args.get("to") and source != "ui":
            from .neyvia_gamedev import asking_first, project_path
            from .neyvia_workspace_tools import workspace_for
            refusal = asking_first(workspace_for(service.root), lambda: project_path(service.root, folder), lambda place: None,
                                   "Let this chat work in {}: make files there, and change or replace files that are there",
                                   "A chat wants to work in another folder", "writes")
            if refusal:
                return refusal
        into = str(folder)
        if info["kind"] == "folder":
            survey = service.remote(peer, "files/tree?" + urlencode({"path": origin, "rebuildable": int(rebuildable), "windows": int(os.name == "nt")}), timeout=60)
            if "leftOut" not in survey:
                survey = {"files": survey["files"], "folders": [], "links": 0, "leftOut": [{"path": "", "why": "older"}]}
            files, survey["folders"] = survey["files"], [_rel(name) for name in survey["folders"]]
            survey["leftOut"] = [{"path": str(row["path"])[:300], "why": row["why"] if row["why"] in WHY_LEFT_OUT else "special"}
                                 for row in survey["leftOut"][:MAX_FILES]]
            for row in files:
                _rel(row["rel"])
            if len(survey["folders"]) > MAX_FILES:
                raise PeerError("Folder copies are limited to 5000 empty folders")
        else:
            # The raw response supplies nanosecond mtime without leaking local path APIs.
            _, headers = service.remote(peer, "files/raw?" + urlencode({"path": origin, "offset": 0, "length": 0}), raw=True, timeout=_patience(info["size"]))
            files = [{"rel": "", "size": info["size"], "mtime": int(headers["X-Neyvia-Mtime"])}]
        plan = [{"from": origin.rstrip("/\\") + ("/" + row["rel"] if row["rel"] else ""), "rel": row["rel"], "size": row["size"], "mtime": row["mtime"]} for row in files]
    else:
        path = _local(service.root, origin)
        if not path.exists():
            raise PeerError("Nothing is at the source path")
        info = {"name": path.name, "kind": "folder" if path.is_dir() else "file"}
        listing = service.remote(peer, "files/list", body={})
        into = args.get("to") or listing["places"][-1]["path"]
        if path.is_dir():
            survey = _survey(path, lambda child: _local(service.root, child, path), rebuildable, bool(re.match(r"[A-Za-z]:[\\/]|\\\\", str(into))))
            files = survey["files"]
        else:
            found = path.stat()
            files = [{"rel": "", "size": found.st_size, "mtime": found.st_mtime_ns}]
        plan = [{"from": str(path / row["rel"] if row["rel"] else path), "rel": row["rel"], "size": row["size"], "mtime": row["mtime"]} for row in files]
    if any(row["size"] < 0 for row in plan) or sum(row["size"] for row in plan) > MAX_TOTAL or len(plan) > MAX_FILES:
        raise PeerError("Transfers are limited to 5000 files and 50 GB")
    plan.sort(key=lambda row: row["size"] > SMALL_FILE)  # the small ones side by side, so many go in one request
    left, size = survey["leftOut"], sum(row["size"] for row in plan)
    note = _goes_without(left)
    links = int(survey["links"])
    if links:
        note = (note + f" {links} {'link' if links == 1 else 'links'} inside it {'arrives as a file' if links == 1 else 'arrive as files'} with the same contents.").strip()
    agreed = hashlib.sha256(json.dumps(left, sort_keys=True).encode()).hexdigest()[:12] if left else ""
    if look:
        return {"copy": {"name": info["name"], "kind": info["kind"], "files": len(plan), "size": size, "folders": len(survey["folders"]), "leftOut": left[:500],
                         "leftOutTotal": len(left), "links": links, "note": note, "leaveOut": agreed}}
    if left and not plan:
        raise PeerError(f"Nothing in \"{info['name']}\" can be copied. {note}", 409, "left-out")
    held = bool(left) and args.get("leaveOut") != agreed
    rest = "the other file" if len(plan) == 1 else f"the other {len(plan)} files"
    if held and source != "ui":
        rebuilt = " Add rebuildable=true if the person wants the folders that programs make again too." if any(row["why"] == "rebuildable" for row in left) else ""
        raise PeerError(f"Nothing was copied yet, because \"{info['name']}\" can't go whole. Left out would be: {note} Tell the person. "
                        f"To copy {rest}, call again with leaveOut=\"{agreed}\".{rebuilt}", 409, "left-out")
    identity = uuid.uuid4().hex
    transfer = {"id": identity, "direction": direction, "device": peer["id"], "deviceName": peer["name"], "from": origin, "to": str(into), "into": str(into),
                "name": info["name"], "kind": info["kind"], "size": size, "done": 0, "files": {"done": 0, "total": len(plan)},
                "status": "queued", "sha256": "", "bytesPerSecond": 0, "error": "", "startedAt": now(), "updatedAt": now(), "finishedAt": None, "by": source,
                "note": note, "leftOut": left[:20], "leftOutTotal": len(left)}
    if held:
        transfer.update(status="paused", held=True)
    else:
        transfer["to"] = _place(service, peer, transfer)
    with service.state() as state:
        _tidy(service.folder, state)
        _save_plan(service.folder, identity, plan, survey["folders"])
        state["transfers"][identity] = transfer
    if note:
        bus_for(service.root).emit("notify", {"level": "warning" if held else "info", "message": (
            f"\"{info['name']}\" is not copied yet. {note} Press Resume on this copy in Files to copy {rest}, or Cancel." if held
            else f"Copying \"{info['name']}\". {note}")})
    if held:
        return {"transfer": transfer}
    _start_worker(service, identity)
    deadline = time.monotonic() + max(0, min(120, float(args.get("wait", 0 if source == "ui" else 30))))
    while time.monotonic() < deadline:
        with service.state() as state:
            transfer = dict(state["transfers"][identity])
        if transfer["status"] in {"done", "failed", "paused", "cancelled"}:
            break
        time.sleep(.1)
    return {"transfer": transfer}


def call_devices(root, name, args, source="model"):
    service = devices_for(root)
    name = name.removeprefix("neyvia.devices.")
    args = args or {}
    if source != "ui" and name not in {row[0] for row in DEFINITIONS}:
        raise PeerError("Pairing and share changes need the owner's UI", 403)
    if name == "controls":
        from .connected_device_bridge import ContinuityStore
        return {"profile": ContinuityStore(root).client(str(args["clientId"]))}
    if name in {"ownership", "handoff"}:
        from types import SimpleNamespace
        from .connected_device_bridge import CONTINUITY_COMMAND, continuity_dispatch
        body = {key: value for key, value in args.items() if key not in {"operation", "controller"}}
        body.update(continuity="inspect" if name == "ownership" else args["operation"])
        if name == "handoff":
            body["device"] = args["controller"]
        if remote_chat(body):
            return service.chat_call(remote_chat(body), CONTINUITY_COMMAND, body)
        return continuity_dispatch(SimpleNamespace(root=Path(root)), CONTINUITY_COMMAND, body, lambda: None)[1]
    if name in {"list", "requests"}:
        return service.snapshot() if name == "list" else {"requests": service.snapshot()["requests"]}
    if name == "discover":
        service.discover()
        return service.snapshot()
    if name == "network.join":
        return service.join_network()
    if name == "network":
        from .chat_reading import shown
        return shown(root, "devices.network", service.network())
    if name == "network.reachable":
        return service.allow_network(args)
    if name == "network.unreachable":
        return service.close_network()
    if name == "network.chats":
        return service.network_chats()
    if name == "pair":
        return service.pair(args)
    if name == "approve":
        return service.approve(args)
    if name in {"revoke", "pair.cancel"}:
        return service.revoke(str(args["device"]))
    if name == "deny":
        with service.state() as state:
            row = state["requests"].get(str(args["request"]))
            if not row or row["status"] != "pending":
                raise PeerError("That request is no longer waiting", 409)
            row["status"] = "denied"
            if state["peers"].get(row["fromId"], {}).get("status") == "asked-you":
                state["peers"].pop(row["fromId"], None)
        bus_for(service.root).emit("devices.changed", {"device": row["fromId"], "status": "denied"})
        return {"ok": True}
    if name == "shares.set":
        share = service.shares(args)
        with service.state() as state:
            peer = state["peers"][args["device"]]
            peer["iShare"] = share
            result = service.public(peer)
        bus_for(service.root).emit("devices.changed", {"device": peer["id"], "status": "shares"})
        return {"device": result}
    if name in {"files.list", "files.stat"}:
        peer = service.peer(args["device"])
        result = service.remote(peer, name.replace(".", "/", 1), body=args)
        # The other PC answers with the id it knows the caller by; the result is about that paired PC.
        result["device"] = peer["id"]
        if name == "files.list" and result.get("share"):
            with service.state() as state:
                state["peers"][peer["id"]]["theyShare"] = result["share"]
        return result
    if name == "files.read":
        peer = service.peer(args["device"])
        offset, length = int(args.get("offset", 0)), int(args.get("length", 65536))
        if offset < 0 or not 0 <= length <= 1024 * 1024:
            raise PeerError("Read range must be nonnegative and at most 1 MiB")
        data, headers = service.remote(peer, "files/raw?" + urlencode({"path": args["path"], "offset": offset, "length": length}), raw=True)
        text = Path(args["path"]).suffix.lower() in TEXT_EXT
        from .text_encoding import part
        content, kind = part(data) if text else ("\0", "")
        if "\0" in content:  # not text: a later piece of a UTF-16 file has NULs too
            content, kind = base64.b64encode(data).decode(), "base64"
        return {"ok": True, "device": peer["id"], "path": args["path"], "offset": offset, "length": len(data), "size": int(headers["X-Neyvia-Size"]),
                "eof": offset + len(data) >= int(headers["X-Neyvia-Size"]), "encoding": kind,
                "content": content}
    if name in {"files.fetch", "files.send"}:
        return _start_transfer(service, "take" if name == "files.fetch" else "send", args, source)
    if name == "transfers":
        with service.state() as state:
            return {"transfers": _newest(row for row in state["transfers"].values() if not args.get("id") or row["id"] == args["id"])}
    if name in {"transfer.pause", "transfer.resume", "transfer.cancel"}:
        identity = args["id"]
        with service.state() as state:
            row = state["transfers"].get(identity)
            if not row or row["status"] in {"done", "cancelled"}:
                raise PeerError("That transfer cannot be changed", 409)
            if name != "transfer.resume":
                row["status"] = "paused" if name == "transfer.pause" else "cancelled"
        if name == "transfer.resume":
            # The previous worker can still be returning from an in-flight chunk.
            deadline = time.monotonic() + 20
            while identity in service.workers and time.monotonic() < deadline:
                time.sleep(.05)
            if identity in service.workers:
                raise PeerError("The previous chunk is still finishing; try resume again", 409)
            with service._finish_lock(identity):  # two presses make one folder over there
                with service.state() as state:
                    row = dict(state["transfers"][identity])
                place = _place(service, service.peer(row["device"]), row) if row.get("held") and row["status"] == "paused" else row["to"]
                with service.state() as state:
                    row = state["transfers"][identity]
                    if row["status"] == "cancelled":
                        raise PeerError("That transfer cannot be changed", 409)
                    if row["status"] != "done":  # else an earlier press brought it to its end meanwhile
                        row.update(to=place, status="queued")
                        row.pop("held", None)
            _start_worker(service, identity)
        elif name == "transfer.cancel":
            deadline = time.monotonic() + 20
            while identity in service.workers and time.monotonic() < deadline:
                time.sleep(.05)
            if identity not in service.workers:  # else the copy itself clears up as soon as its last request ends
                _drop_cancelled(service, identity)
        return {"transfer": _transfer_update(service, identity)}
    raise PeerError("Unknown devices operation")


def _refuse_signed_out(service, peer, handler):
    """A linked PC that was signed out here gets nothing over its link until the password was typed there."""
    waits = peer.get("signedOut")
    if waits == "ask":  # linked before Tailscale named it. While that can't be told now, it waits like a signed-out one.
        from .signed_out_devices import link_waits, node_at
        node = node_at(serve_caller(handler.client_address[0], handler.headers))
        with service.state() as state:
            waits = not node or link_waits(state, peer, node)
    if waits:
        from .signed_out_devices import WAITS
        raise PeerError(WAITS, 403, "signed_out")


def serve_peer(backend, handler, parsed, method):
    from .web_backend import _json_response, _read_json_body
    if not parsed.path.startswith("/api/peer/v1/"):
        return False
    if not network_allowed(handler.client_address[0], handler.headers):
        _json_response(handler, 403, {"ok": False, "error": "tailnet only"})
        return True
    from .connected_device_bridge import continuity_version
    service = bind_peer_backend(backend, handler)
    route = parsed.path[len("/api/peer/v1/"):]
    query = {key: values[0] for key, values in parse_qs(parsed.query, keep_blank_values=True).items()}
    try:
        if method == "POST" and (not 0 <= int(handler.headers.get("Content-Length", 0)) <= 65536 or handler.headers.get("Content-Encoding")):
            handler.close_connection = True
            raise PeerError("Peer JSON bodies must be plain JSON up to 64 KiB", 413)
        if route == "hello" and method == "GET":
            # Answered at once from who this PC is: no snapshot, no Tailscale call, no network work. Another PC's
            # discovery waits only a few seconds for this, and a slow hello means it never pairs.
            result = {"neyvia": True, **this_pc(service.root), **continuity_version(), "peerApi": 1}
            contract("devices.hello-instant", {"neyvia", "id", "name", "sessionsHostId", "version", "peerApi", "continuityProtocol", "features"} <= set(result))
        elif route == "pair/request" and method == "POST":
            from .local_caller import OTHER, from_browser, peer_account
            # Another account on this PC can write Tailscale's headers itself, and so can a web page whose own address
            # was pointed at this PC. Only a PC's Neyvia pairs, never a page; anything else waits for the owner's code.
            vouched = {} if from_browser(handler.headers) or peer_account(handler) == OTHER else handler.headers
            result = service.incoming(_read_json_body(handler), handler.client_address[0], vouched)
        elif route == "pair/status" and method == "GET":
            result = service.status(query.get("request", ""), handler.headers.get("Authorization", ""))
        else:
            peer = service.auth(handler.headers.get("Authorization", ""))
            if route != "revoke":
                _refuse_signed_out(service, peer, handler)
            if route == "revoke" and method == "POST":
                result = service.revoke(peer["id"], notify=False)
                end_sign_ins(backend, peer["id"])
            elif route == "network/check" and method == "GET":
                # A bounded grant check for the private phone entry. Do not list
                # agents or read transcripts merely to check pairing liveness.
                if not peer.get("network") or not same_owner(handler.headers, report_unavailable=True):
                    raise PeerError("Only PCs on the same Tailscale account can use this entry", 403)
                result = {"neyvia": True, "network": True}
                if peer.get("role") == "phone-entry":  # its own pages stay closed to a phone that was signed out here
                    from .signed_out_devices import shared_lists
                    with service.state() as state:
                        result["signedOut"] = shared_lists(state)
            elif route == "network/join" and method == "POST":
                from .local_caller import OTHER, from_browser, peer_account
                vouched = {} if from_browser(handler.headers) or peer_account(handler) == OTHER else handler.headers
                result = service.admit_linked(peer, _own_node(handler.client_address[0], vouched))
            elif route == "network" and method == "GET":
                # What runs here is shown only to the owner's own PCs, and only while Tailscale still says so.
                if not peer.get("network") or not same_owner(handler.headers):
                    raise PeerError("Only PCs on the same Tailscale account see what runs here", 403)
                result = {"neyvia": True, **this_pc(service.root), **continuity_version(), **agents_here(backend.root, backend)}
            elif route == "network/chat" and method == "POST":
                # The owner's other PC lists, reads and continues the chats here, as the owner would on this PC.
                if not peer.get("network") or not same_owner(handler.headers):
                    raise PeerError("Only PCs on the same Tailscale account see the chats here", 403)
                args = _read_json_body(handler)
                command, payload = str(args.get("command") or ""), args.get("payload")
                if command not in NETWORK_CHAT_COMMANDS or not isinstance(payload, dict):
                    raise PeerError("That chat action isn't shared between PCs", 403)
                if command == "connected_session_media_command":
                    payload = _picture_request(payload)
                if command == "connected_network_chats_command" and not payload.get("continuity"):
                    raise PeerError("Only continuity operations use this peer command.", 400)
                payload = {key: value for key, value in payload.items() if not str(key).startswith("_")}
                payload = _plain_choices(payload, f"pc:{this_pc(service.root)['id']}:")  # the other PC may be the older one
                from .connected_device_bridge import CONTINUITY_MUTATIONS
                if command in CONTINUITY_MUTATIONS and not payload.get("deviceControl"):
                    raise PeerError("Update the controlling PC to use fenced, retry-safe chat actions.", 426)
                if command == "connected_session_send_command":
                    payload.update(_memoryUser=str(backend.username or ""), _quiet=False)
                from .connected_sessions.registry import ConnectedError
                try:
                    from .connected_device_bridge import _continuity_peer
                    peer_token = _continuity_peer.set(True)
                    try:
                        data = backend.dispatch(command, payload)
                        result = {"data": _picture_response(data) if command == "connected_session_media_command" else data}
                    finally:
                        _continuity_peer.reset(peer_token)
                except ConnectedError as exc:
                    raise PeerError(exc.message, exc.status, exc.code) from None
            elif route in {"files/list", "files/stat"} and method == "POST":
                args = _read_json_body(handler)
                if route == "files/list":
                    result = service.file_list(peer, args)
                else:
                    signed_in = _owners_phone(backend, handler, peer)
                    with asked_by_person(signed_in):
                        result = service.file_stat({**peer, "signedIn": signed_in}, args)
            elif route == "files/destination" and method == "POST":
                result = service.destination(peer, _read_json_body(handler))
            elif route == "files/tree" and method == "GET":
                result = service.tree(peer, query["path"], query.get("rebuildable") != "0", query.get("windows") == "1")  # an older Neyvia can't ask, nor say what is missing
            elif route == "files/many" and method == "GET":
                result = {"ok": True, "files": MANY_FILES, "bytes": MANY_BYTES}  # how another PC sees that this one can
            elif route == "files/many" and method == "POST":
                data = service.many(peer, _read_json_body(handler))
                handler.send_response(200)
                for key, value in {"Content-Type": "application/octet-stream", "Content-Length": len(data),
                                   "X-Neyvia-Chunk-Sha256": hashlib.sha256(data).hexdigest(),
                                   "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}.items():
                    handler.send_header(key, str(value))
                handler.end_headers()
                handler.wfile.write(data)
                return True
            elif route == "files/raw" and method == "GET":
                signed_in = _owners_phone(backend, handler, peer)
                with asked_by_person(signed_in):
                    path = service.scoped({**peer, "signedIn": signed_in}, query["path"])
                if not path.is_file():
                    raise PeerError("Choose a file")
                info = path.stat()
                offset, length = int(query.get("offset", 0)), int(query.get("length", CHUNK))
                if offset < 0 or offset > info.st_size or not 0 <= length <= CHUNK:
                    raise PeerError("Invalid file range", 416)
                # Asking for no bytes of a file asks only for its size and date, so it isn't read for its SHA-256.
                digest = service.file_hash(path) if length or not info.st_size else ""
                with path.open("rb") as stream:
                    stream.seek(offset)
                    data = stream.read(length)
                if path.stat().st_mtime_ns != info.st_mtime_ns:
                    raise PeerError("The file changed while reading", 409)
                handler.send_response(200)
                for key, value in {"Content-Type": "application/octet-stream", "Content-Length": len(data), "X-Neyvia-Size": info.st_size,
                                   "X-Neyvia-Mtime": info.st_mtime_ns, "X-Neyvia-Sha256": digest, "X-Neyvia-Chunk-Sha256": hashlib.sha256(data).hexdigest(),
                                   "Content-Range": f"bytes {offset}-{offset + len(data) - 1}/{info.st_size}" if data else f"bytes */{info.st_size}",
                                   "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}.items():
                    handler.send_header(key, str(value))
                handler.end_headers()
                handler.wfile.write(data)
                return True
            elif route in {"files/upload", "files/many"} and method == "PUT":
                length = int(handler.headers.get("Content-Length", -1))
                if not 0 <= length <= CHUNK or handler.headers.get("Transfer-Encoding"):
                    raise PeerError("Upload chunks must be at most 8 MiB", 413)
                data = handler.rfile.read(length)
                if len(data) != length:
                    raise PeerError("Incomplete upload chunk")
                receive = service.upload if route == "files/upload" else service.upload_many
                result = receive(peer, query, data, handler.headers.get("X-Neyvia-Chunk-Sha256"))
            elif route == "files/upload" and method == "GET":
                result = service.upload_status(peer, query["id"])
            elif route == "files/upload/finish" and method == "POST":
                result = service.finish(peer, _read_json_body(handler))
            elif route == "files/upload/cancel" and method == "POST":
                result = service.cancel_upload(peer, _read_json_body(handler))
            else:
                raise PeerError("Unknown peer route", 404)
        _json_response(handler, 200, result)
    except (ValueError, KeyError, OSError) as exc:
        _json_response(handler, getattr(exc, "status", 400), {"ok": False, "error": str(exc)[:500], "code": getattr(exc, "code", "")})
    return True


def serve_raw(root, handler, parsed):
    query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
    service = devices_for(root)
    peer = service.peer(query["device"])
    info = service.remote(peer, "files/stat", body={"path": query["path"]})
    if info.get("openWith") not in {"image", "pdf"} or info.get("size", 0) > 64 * 1024 * 1024:
        raise PeerError("Quick look serves images/PDFs up to 64 MB")
    handler.send_response(200)
    handler.send_header("Content-Type", mimetypes.guess_type(info["name"])[0] or "application/octet-stream")
    handler.send_header("Content-Length", str(info["size"]))
    handler.send_header("Cache-Control", "private, no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Security-Policy", "sandbox; default-src 'none'; style-src 'unsafe-inline'")
    from .web_backend import _apply_security_headers, _send_cors_headers
    _send_cors_headers(handler)
    _apply_security_headers(handler)
    handler.end_headers()
    offset, digest = 0, None
    while offset < info["size"]:
        data, headers = service.remote(peer, "files/raw?" + urlencode({"path": query["path"], "offset": offset, "length": min(CHUNK, info["size"] - offset)}), raw=True)
        if not data or (digest and digest != headers["X-Neyvia-Sha256"]) or hashlib.sha256(data).hexdigest() != headers["X-Neyvia-Chunk-Sha256"]:
            raise PeerError("The remote preview changed while reading")
        digest = headers["X-Neyvia-Sha256"]
        handler.wfile.write(data)
        offset += len(data)
