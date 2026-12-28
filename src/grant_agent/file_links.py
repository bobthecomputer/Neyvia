"""Materialize an owned local dependency without requiring symlink privilege."""
from __future__ import annotations
import errno
import os
import shutil
import sys
import unicodedata
import uuid
from pathlib import Path


def one_name(first: str, second: str) -> bool:
    """Whether two names differ at most in capitals and in how an accent is stored, so a disk may take them for one."""
    return unicodedata.normalize("NFC", first).casefold() == unicodedata.normalize("NFC", second).casefold()


def own_spelling(root: Path, value):
    """``value`` unchanged, or, for an absolute path into ``root`` that names an upper folder another way, the same path
    beginning with ``root`` as Neyvia writes it.

    A Mac disk takes capitals and both forms of an accent for one name, and Finder stores the form that people and models
    do not type, so a project's own files looked like files outside it. The folders themselves are compared here; the
    caller's checks of the path come after this and stay as strict as they are.
    """
    if sys.platform != "darwin" or not str(value or "").strip():
        return value
    path = Path(str(value).strip()).expanduser()
    if not path.is_absolute() or path.is_relative_to(root):
        return value
    for folder in (*reversed(path.parents), path):
        try:
            if os.path.samefile(folder, root):
                return str(Path(root) / path.relative_to(folder))
        except OSError:
            break  # nothing further down exists either
    return value


def open_beside(target: Path) -> tuple[int, Path]:
    """Open a new temporary file beside ``target``, to be renamed to it once complete: (descriptor, its path).

    It has the permissions the finished file should have: those of the file it replaces, so a script stays executable,
    or the system's usual ones for a new file. ``tempfile.mkstemp`` makes a file only its owner may read, and that
    replaced the person's own permissions.
    """
    existing = target.stat().st_mode & 0o777 if target.exists() else None
    temporary = target.with_name(f".~{uuid.uuid4().hex[:12]}.tmp")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    descriptor = os.open(temporary, flags, 0o666 if existing is None else 0o600)
    if existing is not None and os.name != "nt":
        try:
            os.fchmod(descriptor, existing)
        except OSError:
            pass  # a disk without permissions (exFAT, some shares)
    return descriptor, temporary


def save_whole(target: Path, data: bytes, recheck=None) -> None:
    """Put these bytes in ``target`` once all of them are on the disk. When that fails, for example on a full disk, the
    old file stays (or there is still none) and nothing is left beside it. ``recheck``: see _replace_complete_file, which
    waits while a virus scanner holds the old file."""
    from .durability import _replace_complete_file
    handle, temporary = open_beside(target)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_complete_file(temporary, target, recheck)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def publish_new(complete: str | Path, destination: str | Path) -> None:
    """Rename a complete file, and refuse a destination that already exists.

    A hard link takes the new name in one step. A disk without hard links (exFAT: most USB sticks and external disks;
    many network shares) has the name taken by an empty file instead, which only works while the name is free, and that
    is then replaced by the complete one.
    """
    try:
        os.link(complete, destination)
    except FileExistsError:
        raise
    except OSError:  # each system reports "no hard links here" with a code of its own
        with open(destination, "xb"):
            pass
        try:
            os.replace(complete, destination)
        except BaseException:
            os.unlink(destination)
            raise
    else:
        os.unlink(complete)


def link_or_copy(source: str | Path, destination: str | Path) -> str:
    """Prefer a symlink, then a file hardlink, then an independent copy.

    Never overwrite a destination. Only permission/unsupported-link errors
    select a fallback; missing inputs, full disks and other failures propagate.
    Callers must authorize the source tree before materializing a directory.
    """
    source, destination = Path(source).resolve(strict=True), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    directory = source.is_dir()
    try:
        destination.symlink_to(source, target_is_directory=directory)
        return "symlink"
    except OSError as error:
        if getattr(error, "winerror", None) != 1314 and error.errno not in {errno.EPERM, errno.EACCES, errno.ENOTSUP}:
            raise
    if not directory:
        try:
            os.link(source, destination)
            return "hardlink"
        except OSError as error:
            if error.errno not in {errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.EXDEV}:
                raise
        # Exclusive creation preserves the no-overwrite contract under races.
        with source.open("rb") as incoming, destination.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing)
        shutil.copystat(source, destination)
    else:
        shutil.copytree(source, destination)
    return "copy"
