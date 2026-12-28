"""Private file homes, not projects, for chats started without a folder."""
import functools
import hashlib
import os
from pathlib import Path

from ..service_handover import _former, now_at


def home(root, app, request_id):
    root = Path(root).resolve()
    base = (root / ".neyvia" / "chats").resolve()
    if not base.is_relative_to(root):
        raise ValueError("The private chat storage cannot point outside this service's state")
    name = hashlib.sha256((str(app) + "\0" + str(request_id)).encode()).hexdigest()[:24]
    folder = (base / name).resolve()
    if folder.parent != base:
        raise ValueError("The private chat folder must stay inside Neyvia's chat storage")
    folder.mkdir(parents=True, exist_ok=True)
    return str(folder)


def availability(root):
    try:
        root = Path(root).resolve()
        base = (root / ".neyvia" / "chats").resolve()
        if not base.is_relative_to(root):
            raise ValueError("Private chat storage points outside Neyvia's files.")
        parent = base
        while not parent.exists():
            parent = parent.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
            raise ValueError("Neyvia cannot write its private chat folders.")
        return {"available": True}
    except (OSError, ValueError) as exc:
        return {"available": False, "reason": str(exc) + " Choose a writable project folder before sending."}


_HEX = frozenset("0123456789abcdef")


def _private_name(name):
    return len(name) == 24 and all(c in _HEX for c in name)


@functools.lru_cache(maxsize=16)
def _chats_base(root):
    """The resolved private chat storage of a state folder, or None when it points outside it."""
    root = Path(root).resolve()
    base = (root / ".neyvia" / "chats").resolve()
    return base if base.is_relative_to(root) else None


@functools.lru_cache(maxsize=16)
def _former_base(root):
    """Where these homes were before the data left the program's folder (service_handover.py). A chat from then goes on
    in its old one while that is there: its agent knows the conversation by that path."""
    from ..service_handover import moved_from
    before = moved_from(str(root))
    return (before / ".neyvia" / "chats").resolve() if before else None


def owns(root, cwd):
    """True only for a private chat home this service made. A listing asks this for every chat, so a folder
    whose name cannot be a private home is refused without touching the disk; resolving every chat's folder
    took about two minutes on a first listing (6 Nov). Candidates are still checked by their real path."""
    if not cwd or not _private_name(Path(str(cwd)).name.lower()):
        return False
    base = _chats_base(str(root))
    if base is None:
        return False
    if now_at(root, cwd) != Path(cwd):  # it lay in an earlier place of the data folder; only the text is compared
        return True
    folder = Path(cwd).resolve()
    return folder.parent in (base, _former_base(str(root))) and _private_name(folder.name)


def here(root, cwd):
    """The folder a chat goes on in. The private home of a chat came along when Neyvia's data folder was moved or copied
    (service_handover.settle), so the chat goes on in the one that is here now and leaves the earlier copy alone. What was
    allowed for the old folder is not allowed for this one. Every other folder stays the one it is."""
    if not cwd or not _private_name(Path(str(cwd)).name.lower()):
        return cwd
    now = now_at(root, cwd)
    if now == Path(cwd) or not now.is_dir():
        return cwd
    program = os.path.normcase(Path(cwd).parents[2])
    return cwd if program in _former(str(root))[0] and Path(cwd).is_dir() else str(now)
