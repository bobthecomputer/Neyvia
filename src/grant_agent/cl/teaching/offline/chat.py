"""Delivery for private CL chats, including ordinary version punctuation."""

from __future__ import annotations

import re

from .profile import KEYBOARD, SLUG, OfflineProfile, _matches

# A period can end a sentence or separate version fields. Parse the entire
# token first. Removing all punctuation up front could turn a different build
# into the one that was qualified.
_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+)+")
_OTHER = re.compile(r"(?<![\w.])v?([0-9]+\.[0-9]+[^\s,;:?!()\[\]{}\"']*)", re.I)


def _editor_task(name, task):
    token = re.compile(
        r"(?<![\w-])"
        + re.escape(name)
        + r"\s+(?:version\s+)?v?([0-9][^\s,;:?!()\[\]{}\"']*)",
        re.I,
    )
    versions = {m[1].removesuffix(".") for m in token.finditer(task)}
    if len(versions) != 1:
        return ""
    version = versions.pop()
    if not _VERSION.fullmatch(version):
        return ""
    if any(m[1].removesuffix(".") != version for m in _OTHER.finditer(task)):
        return ""
    # Only for lookup. Leave the actual request supplied to the reader intact.
    return token.sub(name + " " + version + " ", task)


class ChatProfile(OfflineProfile):
    """Mount on a test gateway. Reuse the frozen verification and storage path."""

    def guidance(self, task):
        if not isinstance(task, str) or not task or len(task) > 65536:
            return ""
        if KEYBOARD.search(task) and self.library.is_dir():
            try:
                lower = task.lower()
                editors = [
                    p.stem
                    for p in self.assets.iterdir()
                    if p.suffix == ".qt"
                    and SLUG.fullmatch(p.stem)
                    and _matches(p.stem, lower)
                ]
            except OSError:
                return ""
            if len(editors) > 1:
                return ""
            if editors:
                task = _editor_task(editors[0], task)
        return super().guidance(task)
