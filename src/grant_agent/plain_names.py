"""Short plain names (for files, folders and ids) for a title written in any script.

A name reduced to the letters a to z loses everything else: two titles in Chinese end up with the same name, or with
none. Here such a name gets a short mark made from the whole title, so different titles keep different names and no name
is empty. A title written in plain letters keeps exactly the name it always had.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable

# Windows keeps these names for itself, with any ending and in any case.
_WINDOWS_OWN = re.compile(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", re.I | re.S)

# Letters without an accent to take off, written the way their languages write them in plain letters.
_WRITTEN = str.maketrans({"ß": "ss", "ẞ": "SS", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L",
                          "đ": "d", "Đ": "D", "ð": "d", "Ð": "D", "þ": "th", "Þ": "Th", "ı": "i"})


def same_text(text: object) -> str:
    """The text as it is compared: an accent typed as one or as two characters, and capitals, make no difference."""
    return " ".join(unicodedata.normalize("NFC", str(text or "")).lower().split())


def fold(text: object) -> str:
    """The nearest plain letters: Café becomes Cafe. Letters of other scripts stay as they are."""
    parts = unicodedata.normalize("NFKD", str(text or "").translate(_WRITTEN))
    return "".join(char for char in parts if not unicodedata.combining(char))


def loses(text: object) -> bool:
    """Whether a plain name would leave out something that tells this text from another one."""
    whole = unicodedata.normalize("NFC", str(text or ""))
    return any(not char.isascii() and unicodedata.category(char)[0] in "LMNS" for char in whole)


def mark(text: object) -> str:
    """Eight characters that belong to this text."""
    return hashlib.sha256(same_text(text).encode("utf-8", "surrogatepass")).hexdigest()[:8]


def windows_own(name: str) -> bool:
    return bool(_WINDOWS_OWN.fullmatch(name))


def plain_name(text: object, make: Callable[[str], str], *, fallback: str, limit: int, sep: str = "-",
               folder: bool = False) -> str:
    """The plain name of ``text``. ``make`` is the caller's own rule for plain letters and decides the name whenever
    nothing is lost; a longer name than ``limit`` is cut and marked. ``folder``: the name becomes a file or folder, so a
    name Windows keeps for itself gets a mark too."""
    text = str(text or "")
    lost = loses(text)
    name = make(fold(text) if lost else text)
    if not lost and name and len(name) <= limit and not (folder and windows_own(name)):
        return name
    if not text.strip():
        return name or fallback
    return (name or fallback)[:max(1, limit - 8 - len(sep))].rstrip(" .-_") + sep + mark(text)


def phone_identity(name: object, limit: int = 40) -> str:
    """The identity a new app gets on a phone. Phones take plain letters and digits only, and Android wants a letter first.
    An app that has one keeps it: this is only for making a new one."""
    word = plain_name(name, lambda text: re.sub(r"[^a-z0-9]", "", text.casefold()), fallback="app", limit=limit, sep="")
    return "com.neyvia." + (word if word[0].isalpha() else "app" + word)


def plain_file(name: object, make: Callable[[str], str], *, fallback: str, limit: int) -> str:
    """The same for a file's name: its ending stays what it is."""
    name = str(name or "").strip()
    if not loses(name) and not windows_own(name):
        return make(name)[:limit] or fallback
    ending = re.search(r"(?<=.)\.[A-Za-z0-9]{1,12}$", name, re.S)
    ending = ending.group() if ending else ""
    # The whole name decides the mark, so two files that differ only in their ending stay two files.
    stem = plain_name(name, lambda text: make(text[:len(text) - len(ending)] if ending else text), fallback=fallback,
                      limit=limit - len(ending), folder=True)
    return stem + ending
