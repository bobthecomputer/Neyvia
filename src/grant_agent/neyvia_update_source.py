"""Resolve the editable checkout without mistaking an installed bundle for one."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import time

from .native_access import is_program_folder
from .subprocess_utils import git_missing

NO_SOURCE = ("Neyvia cannot find an editable copy. Apply update is for a Neyvia that runs from its source. An installed Neyvia gets a "
             "new version as a new installer, and Settings can look for one. If you built this app from your own checkout, install it "
             "from there once more.")
WITHOUT_GIT = ("This copy of Neyvia was downloaded without Git, so it cannot update itself. Its README says under Install how to get a copy "
               "that can, and how to take your chats along.")
PACKAGE_NAME = "neyvia-desktop"
_verified = {}


def _source_folder(value) -> Path | None:
    """The folder of Neyvia's source that ``value`` names, whether Git knows it or not."""
    if not isinstance(value, (str, Path)) or not str(value).strip():
        return None
    text = str(value).strip()
    if text.startswith("\\\\?\\") and not text.upper().startswith("\\\\?\\UNC\\"):
        # The desktop app passes --root as an extended-length path (\\?\C:\...); git reports C:/..., so compare plain.
        text = text[4:]
    path = Path(text).expanduser()
    if not path.is_absolute():
        return None
    path = path.resolve()
    if not (path / "scripts/nx_promote.py").is_file():
        return None
    # A copied promotion script does not identify the product. Check this even
    # on cache hits, so replacing the folder cannot reuse a previous verdict.
    try:
        package = json.loads((path / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(package, dict) or package.get("name") != PACKAGE_NAME:
        return None
    return path


def _checkout(value) -> Path | None:
    path = _source_folder(value)
    if path is None:
        return None
    try:
        marker = (path / ".git").stat()
    except OSError:
        return None
    key = (str(path), marker.st_ino, marker.st_mtime_ns)
    if time.monotonic() - _verified.get(key, float("-inf")) < 30:
        return path
    try:
        from .git_look import run
        result = run(path, "rev-parse", "--show-toplevel", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if result.returncode == 0 and Path(result.stdout.strip()).resolve() == path:
            _verified[key] = time.monotonic()
            return path
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


def _why_not(folders) -> str:
    """Why nothing here can be updated from its source, for somebody who may be running exactly that."""
    for folder in filter(None, map(_source_folder, folders)):
        if not (folder / ".git").exists():
            # An installed app and a release made of a checkout have the same files, and a list of them that no source has.
            if not (folder / "backend-bundle-manifest.json").is_file() and not (folder.parent / "release.json").is_file():
                return WITHOUT_GIT
        elif missing := git_missing():
            return "This copy of Neyvia needs Git to update itself. " + missing
    return NO_SOURCE


def editable_source(backend) -> Path:
    override = os.environ.get("NX_MAIN_TREE")
    if override:
        source = _checkout(override)
        if source:
            return source
        raise ValueError(_why_not([override]))
    # An installed Neyvia keeps its state in a folder where a chat can write any file, so neither a checkout nor a note about
    # one counts there: the update's own scripts are run from it.
    source = _checkout(backend.root) if is_program_folder(backend.root) else None
    if source:
        return source
    # State may live elsewhere. The installed module and active release also
    # carry provenance, so discovery never depends on the data folder being git.
    package_root = Path(__file__).resolve().parents[2]
    folders = [package_root, package_root.parent]
    named = [backend.root] if is_program_folder(backend.root) else []
    static_root = getattr(backend, "static_root", None)
    if static_root:
        folders.append(Path(static_root).resolve().parent)
    for folder in dict.fromkeys(folders):
        for name in ("backend-bundle-manifest.json", "release.json"):
            try:
                data = json.loads((folder / name).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                named.append(data.get("sourceCheckout") or data.get("source"))
                source = _checkout(named[-1])
                if source:
                    return source
    source = _checkout(package_root)
    if source:
        return source
    raise ValueError(_why_not([*named, package_root]))
