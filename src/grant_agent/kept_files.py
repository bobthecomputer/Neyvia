"""What stood in the way when a tool writes where an agent told it to.

An agent names the file or folder a tool writes into, and it can name one that already holds the person's own work.
``around`` runs the tool and keeps a copy of every file it replaced or removed, except a file the tools themselves had
written there and nobody changed since. A file the tool left alone gets no copy.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()
_MOST = 40000  # rows; a forgotten row only means one copy more


def _ledger() -> Path:
    """Beside the person's other Neyvia data: the program folder may be read-only, and an update replaces it."""
    root = os.environ.get("NEYVIA_RUNTIME_ROOT", "").strip()
    return (Path(root) if root else Path.home() / ".neyvia") / "files-written-by-tools.txt"


def _written() -> list[str]:
    try:
        return _ledger().read_text(encoding="ascii").splitlines()
    except (OSError, ValueError, RuntimeError):  # RuntimeError: this computer names no home folder
        return []


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _row(path: Path, digest: str) -> str:
    """This content at this place. The same picture saved elsewhere under the person's own name is theirs."""
    place = os.path.normcase(os.path.abspath(path))
    return hashlib.sha256((place + "\0" + digest).encode("utf-8", "surrogatepass")).hexdigest()


def _remember(rows: list[str]) -> None:
    if not rows:
        return
    try:
        with _LOCK:
            path, old = _ledger(), _written()
            path.parent.mkdir(parents=True, exist_ok=True)
            if len(old) + len(rows) > _MOST:
                from .durability import atomic_write_text
                atomic_write_text(path, "\n".join([*old[-_MOST // 2:], *rows]) + "\n")
            else:
                with path.open("a", encoding="ascii", newline="\n") as stream:
                    stream.write("\n".join(rows) + "\n")
    except (OSError, RuntimeError):
        pass  # the next run then keeps a copy it did not need


def _found(target) -> dict[Path, Path | None]:
    """The files a target covers, each with the folder it was named by (None for a single file)."""
    if isinstance(target, tuple):
        folder, *patterns = target
        folder = Path(folder)
        # A disk of a Mac or a Windows PC takes Hero.png and hero.png for one file.
        return {path: folder for pattern in patterns for path in folder.glob(pattern, case_sensitive=False) if path.is_file()}
    return {Path(target): None} if Path(target).is_file() else {}


def _free(path: Path) -> Path:
    kept, number = path, 2
    while os.path.lexists(kept):
        kept, number = path.with_name(f"{path.stem}-{number}{path.suffix}"), number + 1
    return kept


def around(targets, work):
    """``work()``'s answer, with ``keptFiles`` and ``keptNote`` added when it replaced something of the person's.

    A target is a file, or ``(folder, pattern, ...)`` for the names a tool may write in a folder. Copies lie beside the file
    as ``name.before-<time>.ext``, or in the folder under ``before-<time>``, so a pattern or an engine that reads the
    folder does not take them for results. When a copy cannot be made, nothing is run."""
    targets = list(targets)
    stamp = "before-" + time.strftime("%Y%m%d-%H%M%S")
    known, before, copies = set(_written()), {}, {}
    folders: dict[Path, Path] = {}  # a target folder -> its folder of copies
    path = None
    try:
        for target in targets:
            for path, folder in _found(target).items():
                if path in before or folder is not None and path.relative_to(folder).parts[0].startswith("before-"):
                    continue
                before[path] = _digest(path)
                if _row(path, before[path]) in known:
                    continue
                if folder is None:
                    copy = _free(path.with_name(f"{path.stem}.{stamp}{path.suffix}"))
                else:
                    if folder not in folders:
                        folders[folder] = _free(folder / stamp)
                    copy = folders[folder] / path.relative_to(folder)
                    copy.parent.mkdir(parents=True, exist_ok=True)
                copies[path] = copy
                shutil.copy2(path, copy)
    except OSError as error:
        _settle(copies, folders, unneeded=set(copies))
        raise ValueError(f"{path.name if path else 'A file'} is already there and Neyvia could not keep a copy of it "
                         f"({error.strerror or error}), so nothing was written. Choose another place.") from None
    replaced = {}
    try:
        answer = work()
    finally:
        after = {}
        for target in targets:
            for path in _found(target):
                try:
                    after[path] = _digest(path)
                except OSError:
                    continue
        unneeded = {path for path in copies if after.get(path) == before[path]}
        replaced = {path: copy for path, copy in copies.items() if path not in unneeded}
        _settle(copies, folders, unneeded)
        _remember([_row(path, digest) for path, digest in after.items()
                   if before.get(path) != digest and path not in replaced.values()
                   and not any(path.is_relative_to(folder) for folder in folders.values())])
    if replaced and isinstance(answer, dict):
        kept = [str(copy) for copy in replaced.values()]
        answer = {**answer, "keptFiles": kept, "keptNote":
                  "There was already " + ("a file" if len(kept) == 1 else f"{len(kept)} files") + " with a name this tool writes. "
                  "The version before is kept as " + ", ".join(kept[:4]) + (" and others" if len(kept) > 4 else "") +
                  ". Tell the person."}
    return answer


def _settle(copies: dict[Path, Path], folders: dict[Path, Path], unneeded: set[Path]) -> None:
    """Take away the copies of files that are still as they were, and the folders that held only those."""
    for path in unneeded:
        try:
            copies[path].unlink(missing_ok=True)
        except OSError:
            pass  # one copy too many
    for folder in folders.values():
        for base, _, _ in os.walk(folder, topdown=False):
            try:
                os.rmdir(base)  # only ever an empty one
            except OSError:
                pass
