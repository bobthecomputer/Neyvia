"""What the person reads is what runs: signs nobody can see, and signs that turn the order of a line around, are written
out before a text reaches a card, a notice, a phone message or a chat.

A command such as ``echo start <U+2067><U+2066>; rm -rf ~/Documents`` is drawn with its parts in another order than the
shell reads them, a carriage return lets a line cover itself, and tag characters are not drawn at all. ``shown`` writes
each of them as ``⟨U+202E⟩``. It is for reading only: what runs, what is saved in a file and what the permission rules
judge stays exactly as it came. Everyday text stays as it is: joined emoji and flags, Arabic and Hebrew file names, and
the joiners Persian and the Indian scripts write inside a word.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any
from urllib.parse import quote

MARK = "⟨U+"
NOTE = "Signs that cannot be seen, or that change the order in which a line is drawn, are written here as ⟨U+…⟩."

# Control and format characters, line and paragraph separators, and letters that are drawn as nothing. The number signs
# of Arabic, Syriac and Kaithi are format characters too, but they are drawn (U+0600-0605, 06DD, 070F, 0890-0891, 08E2,
# 110BD, 110CD), so they are not here.
_UNSEEN = (r"\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e"
           r"\u2060-\u206f\u2800\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb\U00013430-\U0001343f\U0001bca0-\U0001bca3"
           r"\U0001d173-\U0001d17a\U000e0000-\U000e0fff\ud800-\udfff")
_ONE = re.compile("[" + _UNSEEN + "]")
_FLAG = "\U0001f3f4\U000e0067\U000e0062(?:\U000e0065\U000e006e\U000e0067|\U000e0073\U000e0063\U000e0074|\U000e0077\U000e006c\U000e0073)\U000e007f"
_RUNS = re.compile(_FLAG + r"|\r\n|([" + _UNSEEN + r"])\1*")
_COLOUR = re.compile(r"\x1b\[[0-9;:]*m")  # a terminal's colours: they move nothing

_JOINING = re.compile(r"[\u0600-\u085f\u0870-\u08ff\u0900-\u0dff\u1000-\u109f\u1780-\u18af\ufb50-\ufdff\ufe70-\ufefc]")
_NO_SPACES = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\uaa60-\uaa7f]")  # Thai, Lao, Burmese, Khmer
_SKIN = re.compile("[\U0001f3fb-\U0001f3ff\ufe0f]")
_VARIANTS = re.compile("[\ufe00-\ufe0f\u180b-\u180d\u180f\U000e0100-\U000e01ef]")
# Letters that have a second drawing: Burmese, Mongolian, letterlike signs, Chinese and Japanese, Phags-pa, Manichaean. Behind
# any other letter such a sign changes nothing the person sees, only the name: "Café" and "Café<U+FE0F>" are two folders.
_VARIED = re.compile("[\u1000-\u109f\u1800-\u18af\u2100-\u214f\u2e80-\u9fff\ua840-\ua87f\uaa60-\uaa7f\uf900-\ufaff"
                     "\U00010ac0-\U00010aff\U00020000-\U000323af]")


def _pictured(sign: str) -> bool:
    return bool(sign) and (unicodedata.category(sign) == "So" or bool(_SKIN.match(sign)) or "\u2190" <= sign <= "\u21ff")


def _belongs(text: str, start: int, sign: str) -> bool:
    """Whether this one sign is ordinary spelling where it stands."""
    before, after = text[start - 1:start] if start else "", text[start + 1:start + 2]
    if _VARIANTS.match(sign):  # how the character before it is drawn: ❤️, 1️⃣, 葛󠄀
        if sign >= "\U000e0100":  # only Chinese and Japanese letters have these
            return before >= "\u2e80" and bool(_VARIED.match(before))
        return bool(before) and (before in "0123456789#*" or bool(_VARIED.match(before)) or
                                 before > "\x9f" and unicodedata.category(before)[0] in "SP" and not _ONE.match(before))
    if sign in "\u200c\u200d" and before and after and _JOINING.match(before) and _JOINING.match(after):
        return True
    if sign == "\u200d":
        return _pictured(before) and _pictured(after)
    if sign == "\u200b":
        return bool(before and after and _NO_SPACES.match(before) and _NO_SPACES.match(after))
    return sign == "\u180e" and "\u1800" <= before <= "\u18aa" and "\u1800" <= after <= "\u18aa"


def _marks(text: str):
    for found in _RUNS.finditer(text):
        sign = found[1]
        if sign is None:  # a flag or an ordinary Windows line end
            continue
        count = found.end() - found.start()
        if count == 1 and _belongs(text, found.start(), sign):
            continue
        yield found.start(), found.end(), f"⟨U+{ord(sign):04X}" + (f" ×{count}⟩" if count > 1 else "⟩")


def unseen(text: Any) -> bool:
    """Whether the text holds a sign the person would not see, or that changes the order they read it in."""
    return isinstance(text, str) and bool(_ONE.search(text)) and next(_marks(text), None) is not None


def shown(text: str) -> str:
    """The text with every such sign written out. Unchanged (the same object) when it has none."""
    if not isinstance(text, str) or not _ONE.search(text):
        return text
    parts, at = [], 0
    for start, end, mark in _marks(text):
        parts += [text[at:start], mark]
        at = end
    return "".join([*parts, text[at:]]) if parts else text


def shown_notice(text: str) -> str:
    """The same for a notice or an error text: a program's colours are left out, and a line that would cover the one
    before it gets a line of its own, and an emoji that a length limit cut in half is one replacement character."""
    return shown(re.sub(r"\r(?!\n)", "\n", _COLOUR.sub("", well_formed(text)))) if isinstance(text, str) else text


# Names Neyvia and the interface work with; they are compared, never read by a person.
CUT = "... [truncated]"  # how a text that was cut on the way ends (connected_sessions.events, owner_trust reads it)
CUT_NOTE = "This command is longer than a card can hold: its end is not shown here."
_NAMES = frozenset({"requestId", "id", "kind", "choices", "sessionId", "runId", "toolUseId", "itemId", "questionId"})


def shown_all(value: Any, skip: frozenset[str] = _NAMES) -> Any:
    """Every text inside a JSON value as it is shown, without changing the value itself."""
    if isinstance(value, str):
        return shown(value)
    if isinstance(value, dict):
        return {shown(key) if isinstance(key, str) else key: each if key in skip else
                shown_url(each) if key == "url" else shown_all(each, skip) for key, each in value.items()}
    if isinstance(value, (list, tuple)):
        return [shown_all(each, skip) for each in value]
    return value


def shown_url(url: Any) -> Any:
    """An address stays the same address: its unseen signs are percent-encoded, as a browser sends them."""
    return _ONE.sub(lambda sign: quote(sign[0], errors="replace"), url) if isinstance(url, str) and unseen(url) else shown_all(url)


def unseen_in(value: Any) -> bool:
    """Whether any text inside a JSON value holds such a sign, or was already written out by ``shown``."""
    if isinstance(value, str):
        return MARK in value or unseen(value)
    if isinstance(value, dict):
        return any(unseen_in(key) or unseen_in(each) for key, each in value.items())
    return isinstance(value, (list, tuple)) and any(map(unseen_in, value))


def shown_detail(detail: str) -> str:
    """A detail that is JSON (a diff, a tool's inputs) holds its signs as ``\\u202e``, which a card draws after reading it."""
    if "\\u" in detail and detail[:1] in "{[":
        try:
            read = json.loads(detail)
            clear = shown_all(read, frozenset())
        except (ValueError, RecursionError):  # not JSON after all, or nested deeper than Python reads
            return shown(detail)
        if clear != read:
            return json.dumps(clear, ensure_ascii=False)
    return shown(detail)


def shown_request(pending: Any) -> Any:
    """An approval or question as the person reads it. The caller keeps the one it got: that one is judged and answered."""
    if not isinstance(pending, dict):
        return pending
    clear = shown_all(pending)
    detail = pending.get("detail")
    if isinstance(detail, str):
        clear["detail"] = shown_detail(detail)
    said = str(clear.get("detail") or "")
    notes = [NOTE] if clear != pending else []
    if str(pending.get("command") or "").endswith(CUT):
        notes.append(CUT_NOTE)
    notes = [note for note in notes if note not in said]
    if notes and said[:1] not in {"{", "["}:  # a detail in JSON is read by the card, which shows the marks themselves
        clear["detail"] = "\n\n".join(filter(None, [*notes, said]))
    return clear


def cut(text: Any, limit: int) -> str:
    """At most ``limit`` characters; a cut one says so in the words the permission rules know as "not all of it is here"."""
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - len(CUT) - 1] + "\n" + CUT


def answers_as_asked(asked: Any, answers: dict[str, str]) -> dict[str, str]:
    """The chosen options in the asker's own words: the card sends back the label it showed."""
    labels = [option.get("label") if isinstance(option, dict) else option
              for question in (asked or {}).get("questions") or [] if isinstance(question, dict)
              for option in question.get("options") or []]
    changed = [(shown(label), label) for label in labels if unseen(label)]
    if not changed:
        return answers
    result = {}
    for key, value in answers.items():
        for seen, label in changed:
            value = value.replace(seen, label)
        result[key] = value
    return result


def well_formed(text: Any) -> Any:
    """Text that can be saved: the two halves of an emoji are put together, a half that lost the other becomes U+FFFD."""
    if not isinstance(text, str) or text.isascii():
        return text
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return re.sub("[\ud800-\udfff]", "\ufffd", text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass"))


def well_formed_all(value: Any) -> Any:
    """The same for every text inside a JSON value."""
    if isinstance(value, str):
        return well_formed(value)
    if isinstance(value, dict):
        return {well_formed(key): well_formed_all(each) for key, each in value.items()}
    if isinstance(value, list):
        return [well_formed_all(each) for each in value]
    return value
