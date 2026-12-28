"""Interface files of earlier versions in an installed Windows copy.

An update there copies its files over the old ones and removes none. The interface has new file names in every build, so
without this each update would leave another copy of it behind. On a Mac an update replaces the whole app.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

# A page that was open during the update may still ask for a file of the version before.
KEEP_SECONDS = 30 * 24 * 3600
SAME_BUILD_SECONDS = 3600
COPIES_OVER = os.name == "nt"


def leftovers(program: Path) -> list[Path]:
    """What the build's own list does not name and an earlier build wrote. Empty for a source checkout."""
    page = Path(program) / "web" / "dist"
    if not (Path(program) / "backend-bundle-manifest.json").is_file():
        return []
    try:
        listed = json.loads((page / ".vite" / "manifest.json").read_text(encoding="utf-8")).values()
        named = {name.casefold() for row in listed for name in [row["file"], *row.get("css", []), *row.get("assets", [])]}
        files = [(path, path.stat().st_mtime) for path in (page / "assets").iterdir() if path.is_file() and not path.is_symlink()]
        ours = [changed for path, changed in files if f"assets/{path.name}".casefold() in named]
        # A file the list forgot was written together with the others, so its time gives it away.
        before = min(min(ours) - SAME_BUILD_SECONDS, time.time() - KEEP_SECONDS)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return [path for path, changed in files if changed < before and f"assets/{path.name}".casefold() not in named]


def clear(program: Path) -> int:
    """Remove them. A file that cannot be removed is tried again at the next start."""
    removed = 0
    for path in leftovers(program) if COPIES_OVER else []:
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed
