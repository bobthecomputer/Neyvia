"""The owner's input tag: a random number Paul's own input tools (dictation) put in every keystroke they send
(KBDLLHOOKSTRUCT.dwExtraInfo), so the zero-disturbance guard can tell his dictation from agent input.

It separates the owner's tools from accidental agent input. It is not authentication: any process running as
Paul can read the file, so the guard reports tagged events separately and never folds them into a clean count.
"""
import os
import secrets
from pathlib import Path


def tag_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Neyvia" / "owner-input-tag"


def owner_tag(create: bool = True) -> int:
    """The tag, created once (62 random bits, never 0, which is what untagged senders pass)."""
    path = tag_path()
    try:
        value = int(path.read_text(encoding="ascii").strip())
        if 0 < value < 2 ** 62:
            return value
    except (OSError, ValueError):
        pass
    if not create:
        return 0
    value = secrets.randbits(62) or 1
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x", encoding="ascii") as handle:  # first writer wins; a racing reader re-reads below
            handle.write(str(value))
        return value
    except FileExistsError:
        return owner_tag(create=False)
