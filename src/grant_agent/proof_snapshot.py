"""Pinned declarations for long proof campaigns (scripts/verify_c7_edges.py).

A campaign reads every manual and proof manifest. Other sessions edit those while it runs, so binding them as "must not
change until the end" failed every long campaign on a busy tree. Instead the declarations are read once into a snapshot
whose digests are taken around the read (retried until no file moved during it); the run then uses only that snapshot,
so a later edit neither mixes two states nor fails the run. It is reported as ``declarationsChangedDuringRun`` and the
receipt stays bound to the digests it actually read. Code must still stay unchanged for the whole run.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Iterable

DECLARATION_PREFIXES = ("manuals/", "config/proofs/")
DECLARATION_FILES = {"config/neyvia_manuals.json"}


def is_declaration(name: str) -> bool:
    return name.startswith(DECLARATION_PREFIXES) or name in DECLARATION_FILES


def pin(root: Path, sources: Iterable[str], load: Callable[[], object], digest: Callable[[Path], str], *, attempts: int = 3):
    """(digests read, snapshot): ``load`` runs between two digest passes and is retried when a declaration moved."""
    names = sorted(set(sources))
    for _ in range(attempts):
        before = {name: digest(Path(root) / name) for name in names}
        snapshot = load()
        if all(digest(Path(root) / name) == before[name] for name in names if is_declaration(name)):
            return before, snapshot
    raise RuntimeError("Manuals or proof manifests kept changing while the campaign read them; run it again")


def settle(root: Path, before: dict, digest: Callable[[Path], str]) -> dict:
    """What moved during the run: code that changed fails the receipt, a declaration edit is only reported."""
    drifted = sorted(name for name, value in before.items() if digest(Path(root) / name) != value)
    code = [name for name in drifted if not is_declaration(name)]
    return {"sourceStable": not code, "codeChangedDuringRun": code,
            "declarationsChangedDuringRun": [name for name in drifted if is_declaration(name)]}
