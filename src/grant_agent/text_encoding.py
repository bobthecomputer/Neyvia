"""How the letters of a person's text file are stored, so that a file is read as it is and saved back the same way.

Order: the file's own byte-order mark, then strict UTF-8, then Windows Western (Windows-1252), the usual format of older
Windows programs. The last one is a guess, and it is told as one; every byte has a letter of its own in it, so whatever a
change leaves alone keeps its exact bytes, even when the file really uses another older format.
"""
from __future__ import annotations

import codecs

UTF8 = "utf-8"
UTF8_MARK = "utf-8-sig"
WINDOWS = "windows-1252"
DAMAGED = "damaged-utf-8"
_MARKS = {"utf-16-le": codecs.BOM_UTF16_LE, "utf-16-be": codecs.BOM_UTF16_BE}
_GAPS = (0x81, 0x8D, 0x8F, 0x90, 0x9D)  # bytes Windows-1252 gives no letter; browsers read them as these control characters too
_LETTERS = "".join(chr(byte) if byte in _GAPS else bytes([byte]).decode("cp1252") for byte in range(256))
_BYTES = codecs.charmap_build(_LETTERS)
_NOTES = {
    "utf-16-le": "This file is saved as UTF-16, which Windows calls Unicode. A change is saved in the same format.",
    "utf-16-be": "This file is saved as UTF-16, which Windows calls Unicode. A change is saved in the same format.",
    WINDOWS: ("This file is not UTF-8 and does not say how its letters are stored, so it was read as Windows Western (Windows-1252). "
              "If accents or symbols look wrong, it uses another older format. A change is saved in the same format, and the "
              "letters it leaves alone keep their exact bytes."),
    DAMAGED: ("A few bytes of this file are not valid UTF-8 and are shown as \ufffd. Saving this text would lose them, so Neyvia "
              "does not change this file."),
}


def read(raw: bytes) -> tuple[str, str]:
    """(text without a byte-order mark, how it is stored). ValueError when its own mark says UTF-16 and it is not."""
    for kind, mark in _MARKS.items():
        if raw.startswith(mark):
            try:
                return raw[2:].decode(kind), kind
            except UnicodeDecodeError:
                raise ValueError("This is not a text file: it starts like UTF-16 text, but the rest is not.") from None
    try:
        if raw.startswith(codecs.BOM_UTF8):
            return raw[3:].decode("utf-8"), UTF8_MARK
        return raw.decode("utf-8"), UTF8
    except UnicodeDecodeError:
        pass
    shown = raw.decode("utf-8", errors="replace")
    lost = shown.count("\ufffd") - raw.count("\ufffd".encode())
    # UTF-8 with a character cut in half (a log that was cut off) still has many whole ones; older formats have next to none.
    if len(shown) - len(shown.encode("ascii", "ignore")) - shown.count("\ufffd") > 4 * lost:
        return shown, DAMAGED
    return codecs.charmap_decode(raw, "strict", _LETTERS)[0], WINDOWS


def note(kind: str) -> str:
    """What to tell whoever reads the text; empty for ordinary UTF-8."""
    return _NOTES.get(kind, "")


def store(text: str, kind: str) -> bytes:
    """The bytes of ``text`` in this format, or ValueError in plain words when they cannot hold it."""
    if kind == DAMAGED:
        raise ValueError("Nothing was written: a few bytes of this file are not valid UTF-8 text, and saving it as text would lose "
                         "them for good. Repair or convert the file first, or save the new text as another file.")
    if kind == WINDOWS:
        try:
            return codecs.charmap_encode(text, "strict", _BYTES)[0]
        except UnicodeEncodeError as error:
            raise ValueError(f"Nothing was written: this file is saved in an older Windows format (Windows-1252) that has no "
                             f"“{text[error.start]}”. Use letters and symbols that format has, save the text as a new file, or ask "
                             "the person whether this file may become UTF-8.") from None
    if kind == UTF8_MARK:
        return codecs.BOM_UTF8 + text.removeprefix("\ufeff").encode("utf-8")
    if kind in _MARKS:
        return _MARKS[kind] + text.removeprefix("\ufeff").encode(kind)
    return text.encode("utf-8")


def stored_like(before: bytes | None, text: str) -> bytes:
    """The bytes to save ``text`` as, over a file that holds ``before`` now. New files, and files that are not text, get UTF-8."""
    if not before:
        return text.encode("utf-8")
    try:
        old, kind = read(before)
    except ValueError:
        return text.encode("utf-8")
    return store(text, UTF8 if "\0" in old[:8192] else kind)


def shown(raw: bytes) -> str:
    """The text for display only, from any bytes: what cannot be read is shown as \\ufffd."""
    try:
        return read(raw)[0]
    except ValueError:
        return raw.decode("utf-8", errors="replace")


def part(raw: bytes) -> tuple[str, str]:
    """``shown`` and the format, for a piece of a file whose first and last character may be cut in half."""
    for kind, mark in _MARKS.items():
        if raw.startswith(mark):
            return codecs.getincrementaldecoder(kind)("replace").decode(raw[2:]), kind
    start = 0
    while start < min(3, len(raw)) and 0x80 <= raw[start] < 0xC0:
        start += 1
    try:
        codecs.getincrementaldecoder("utf-8")().decode(raw[start:])  # not final: an unfinished last character is no error
    except UnicodeDecodeError:
        return read(raw)
    return raw.decode("utf-8", errors="replace").removeprefix("\ufeff"), UTF8
