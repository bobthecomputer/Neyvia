"""The words of a text for search, also in writing without spaces between the words (Chinese, Japanese, Thai, Lao,
Khmer, Burmese, Tibetan).

SQLite's word index takes a whole run of such writing for one word, so only its beginning was found. Here every sign of
such a run is a word of its own, and a searched word is the signs one after the other. An accent typed as its own sign is
joined to its letter first, and half an emoji never keeps a text out (``shown_text.well_formed``).
"""
from __future__ import annotations

import re
from typing import Any
import unicodedata

from .shown_text import well_formed

_SIGNS = ("\u0e01-\u0eff\u0f00-\u109f\u1780-\u17ff\u19e0-\u19ff\u2e80-\u2fdf\u3005-\u3007\u3021-\u3029\u3041-\u30fa\u30fc-\u30ff"
          "\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\ua9e0-\ua9ff\uaa60-\uaa7f\uf900-\ufaff\uff66-\uff9f\U00020000-\U000323af")
_SIGN = re.compile(f"[{_SIGNS}]")
# Between the signs in the index: invisible, and no word sign for SQLite (an older Neyvia reads the same index).
SPLIT = "\u200b"
_RUN = re.compile(f"{SPLIT}*[{_SIGNS}](?:{SPLIT}*[{_SIGNS}])*{SPLIT}*")
_BETWEEN = re.compile(f"(?<=[{_SIGNS}]){SPLIT}+(?=[{_SIGNS}])")  # Thai and Khmer texts can hold it between their words
_WORD = re.compile(f"[{_SIGNS}]+|[^\\W_{_SIGNS}]+")
_NAME = re.compile(f"[{_SIGNS}]+|[^\\W{_SIGNS}]+")  # some_name stays one word


def unspaced(text: str) -> bool:
    """Whether the text holds writing that puts no spaces between words."""
    return not text.isascii() and _SIGN.search(text) is not None


def plain(value: Any) -> str:
    """One spelling for the same text: composed accents, no capitals, no invisible break inside writing without spaces."""
    text = str("" if value is None else value)
    if text.isascii():
        return text.casefold()
    text = unicodedata.normalize("NFC", unicodedata.normalize("NFC", well_formed(text)).casefold())
    return _BETWEEN.sub("", text) if SPLIT in text else text


def indexed(value: Any) -> str:
    """The text as the word index gets it; the same when it is given an indexed text."""
    text = str("" if value is None else value)
    if text.isascii():
        return text
    text = unicodedata.normalize("NFC", well_formed(text))
    return _RUN.sub(lambda run: SPLIT + SPLIT.join(run[0].replace(SPLIT, "")) + SPLIT, text) if _SIGN.search(text) else text


def terms(value: Any, *, names: bool = False) -> list[str]:
    """The words a person searches for, once each; a run without spaces is one. ``names``: some_name is one word."""
    found = (_NAME if names else _WORD).findall(plain(value))
    return [word for word in dict.fromkeys(found) if any(map(str.isalnum, word))]


def pieces(value: Any, *, names: bool = False) -> set[str]:
    """The words of a text to compare with another text: a run without spaces is every two signs that stand together."""
    words: set[str] = set()
    for word in terms(value, names=names):
        words.update(map("".join, zip(word, word[1:])) if len(word) > 1 and _SIGN.match(word) else (word,))
    return words


def quoted(term: str) -> str:
    """One searched word for SQLite's MATCH."""
    return '"' + indexed(term).replace('"', '""') + '"'


def said(term: str, words: set[str], text: str) -> bool:
    """Whether a searched word is one of these words, or stands inside writing without spaces (``text`` is plain())."""
    return term in words or _SIGN.match(term) is not None and term in text


def readable(text: str) -> str:
    """An excerpt of the index as the person reads it."""
    return text.replace(SPLIT, "")
