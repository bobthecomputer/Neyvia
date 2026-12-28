"""What a failed turn says in its chat: the provider's or the agent's own sentence, and the next step.

The window shows a failure as written only when it reads as one plain sentence (web/src/neyvia/next/nxErrorModel.js,
``plainSentence``). A status number, a web address, a variable's name, JSON or more than 200 characters makes it show
"Something went wrong while handling this request" instead, so a refused key looked like a crash. ``chat_failure`` says
the same thing within those limits. Keys, addresses of people and private folders never pass.
"""
from __future__ import annotations

import ast
import json
import re
from typing import Any

LIMIT = 200  # nxErrorModel.js plainSentence: shorter than this, counted as JavaScript counts
CUT_ANSWER = "The answer was cut off, because the model reached its length limit. Send \"continue\" to get the rest."
_READ = 60_000  # characters of an answer that are looked at for its own sentence
_LOOK = 4_000  # characters that are cleaned; the sentence stands at the start

_TECHNICAL = re.compile(
    r"Traceback|Exception|HTTP\s*\d|[{}\[\]<>]|\bat\s+\w+\s*\(|^\w*Error\b|^[A-Z][A-Z_]{2,}:|\b[a-z]+_[a-z_]+\b"
    r"|[a-z][A-Z]\w*\(|https?://|\\|/\w+/")
_BROWSER = re.compile(
    r"^Cannot (?:read|set|access|convert|destructure|assign|delete|create)\b"
    r"|\bis not (?:a function|defined|iterable|a constructor|an object|extensible)\b|\bundefined\b|\bnull\b|\bNaN\b"
    r"|Unexpected (?:token|end|identifier)|Minified React|Maximum (?:call stack|update depth)|Rendered (?:more|fewer) hooks"
    r"|Failed to (?:execute|construct|fetch)|is not valid JSON|before initialization")
_INNER = re.compile(r"\bContract\s+[\w.-]+:|\b[a-z]+\.[a-z]+(?:[-.][a-z]+)+\b")

_KEYS = (
    (re.compile(r"\b(Bearer|Basic)\s+(?=[^\s]*\d)[A-Za-z0-9._~+/=-]{8,}(?<![.])", re.I), r"\1 (hidden)"),
    (re.compile(r"""((?:api[_ -]?key|x-api-key|\bkey|authorization|token|secret|password|passphrase|cookie|session|credential)["']?\s*(?:[=:]|provided:?)\s*["']?)"""
                r"(?:(?=[^\s\"',;]*[\d*_-])[^\s\"',;]{6,}|[A-Za-z]{16,})(?<![.])", re.I), r"\1(hidden)"),
    (re.compile(r"""((?:\bkey|token|secret|password|passphrase)\s+(?:is\s+|was\s+)?["']?)"""
                r"(?:(?=[^\s\"',;]*\d)(?=[^\s\"',;]*[A-Za-z])[^\s\"',;]{8,}|[A-Za-z+/=]{20,})(?<![.])", re.I), r"\1(hidden)"),
    (re.compile(r"\b(?:sk|rk|pk|gsk|xai|sess|pat|ghp|gho|ghs|github_pat|hf|tgp|fw|csk|AKIA|ASIA|AIza|ya29|eyJ)[-_.]?[A-Za-z0-9*][A-Za-z0-9*._-]{6,}"
                r"(?<![.])"), "(hidden)"),
    (re.compile(r"(?<![\w/.-])(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}"), "(hidden)"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "(hidden address)"),
)
_FOLDER = r"(?:[A-Za-z]:[\\/]|\\\\|~[\\/]|/(?=[\w.@~-]+/))"
_QUOTED_PATH = re.compile(rf"""(["'`“‘])({_FOLDER}[^"'`”’\n]*)(["'`”’])""")
_PATH = re.compile(rf"(?<![\w/.]){_FOLDER}(?:[^\s\"'`,;:()<>]|:(?=\d)|\s(?=[^\s\"'`,;:()<>]*[\\/]))+")
_FILE_URL = re.compile(r"\bfile:/{2,3}(?=[A-Za-z]:)|\bfile://", re.I)
_URL = re.compile(r"https?://([^\s/\"'<>()\]}?#,]+)[^\s\"'<>()\]}]*")


def _last_name(path: str) -> str:
    parts = [part for part in re.split(r"[\\/]+", path.rstrip(".")) if part and part != "~"]
    if len(parts) > 1 and parts[-2].lower() in {"users", "home"} or not parts:
        return "your own folder"  # its name is the person's
    return parts[-1]


def without_private(text: Any) -> str:
    """The text without keys, addresses of people and folders. A file keeps its name, never where it lies."""
    text = str(text or "")
    # A web address goes to its host first: it is no folder, and a key can stand in it.
    text = _URL.sub(lambda found: "https://" + found[1].rpartition("@")[2] + ("." if found[0].endswith(".") else ""), text)
    text = _FILE_URL.sub("", text)
    text = _QUOTED_PATH.sub(lambda found: found[1] + _last_name(found[2]) + found[3], text)
    text = _PATH.sub(lambda found: _last_name(found[0]), text)
    for pattern, instead in _KEYS:
        text = pattern.sub(instead, text)
    return text


def shown_as_written(text: str) -> bool:
    """Whether the window shows this failure itself. Keep in step with ``plainSentence``."""
    line = str(text or "").strip()
    return bool(line and len(line.encode("utf-16-le")) // 2 < LIMIT and "\n" not in line and not _TECHNICAL.search(line) and not _BROWSER.search(line)
                and not _INNER.search(line) and len(line.split()) >= 4 and re.match(r"[A-Z\"“']", line))


def _message_in(value: Any, depth: int = 0) -> str:
    """The provider's own sentence in the JSON it answered with."""
    if depth > 8:
        return ""
    if isinstance(value, str):
        inner = _json_in(value)
        return (_message_in(inner, depth + 1) if inner is not None else "") or value
    if isinstance(value, list):
        return next((found for found in (_message_in(item, depth + 1) for item in value[:3]) if found), "")
    if not isinstance(value, dict):
        return ""
    metadata = value.get("metadata")
    if isinstance(metadata, dict) and metadata.get("raw"):  # OpenRouter: "Provider returned error", the reason is inside
        if found := _message_in(metadata["raw"], depth + 1):
            return found
    for name in ("error", "message", "detail", "error_description", "msg", "reason", "data"):
        if value.get(name) and (found := _message_in(value[name], depth + 1)):
            return found
    return ""


_CUT_MESSAGE = re.compile(r"""["'](?:message|detail)["']\s*:\s*(["'])((?:(?!\1)[^\\]|\\.){4,})\1""")


def _json_in(text: str) -> Any:
    start = min((at for at in (text.find("{"), text.find("[{")) if at >= 0), default=-1)
    if start < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[start:])[0]
    except (ValueError, RecursionError):
        pass
    try:  # the openai package prints the answer as Python writes it
        return ast.literal_eval(text[start:text.rfind("}" if text[start] == "{" else "]") + 1])
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        pass
    if not (said := _CUT_MESSAGE.search(text, start)):  # a long answer that was cut off on its way here
        return None
    try:
        return {"message": json.loads('"' + said[2] + '"')}
    except ValueError:
        return {"message": said[2]}


# What is wrong and what helps. The words of the provider or a status number say which; the first that fits counts.
_KEY = "Paste a valid key or renew the login in Settings, Connections, then send the message again."
_MODEL = "Choose another model, then send the message again."
_CAUSES = (
    (re.compile(r"status=401|unauthori[sz]ed|authentication_error|invalid (?:x-)?api[ -]?key|incorrect api key|invalid credential|api[ _-]key.{0,20}(?:expired|invalid)|not logged in", re.I),
     "The provider did not accept your key or login.", _KEY),
    (re.compile(r"status=402|payment required|insufficient[ _](?:quota|credits?|balance|funds)|credit balance|billing", re.I),
     "The provider says this account has no credit left.", "Add credit there or choose another model, then send the message again."),
    (re.compile(r"\bmodel\b.{0,80}(?:not (?:found|supported|available|exist)|does ?n[o']t exist|unavailable)|(?:unknown|unsupported|invalid) model|model_not_found", re.I),
     "The provider does not offer this model to you.", _MODEL),
    (re.compile(r"status=403|\bforbidden\b|\bcountry\b", re.I),
     "The provider refused this request.", "Choose another model, or ask the provider what your key may use."),
    (re.compile(r"status=(?:429|5\d\d)|rate[ _-]?limit|too many requests|overloaded|temporarily unavailable|service unavailable", re.I),
     "The provider could not take the request just now.", "Wait a moment, then send the message again."),
)
_STATUS = re.compile(r"""(?:^|(?:code|status|http|error)["':=\s]*)([45]\d\d)\b""", re.I)
_BUSY = "The provider is at capacity: wait a moment, then send the message again."
_OTHER = "Check what is already done, then send the message again."
_UNSURE = re.compile(r"unconfirmed|could not be confirmed|could not.*stop", re.I)
_STOPPED = re.compile(r"(?:the run|[\w-]+) stopped on an error:", re.I)  # sending it again does not help a known cause
_NEXT_STEP = re.compile(r"(?:\b(?:please|send|try|sign|log|start|stop|choose|paste|check|open|close|press|install|reinstall|restart|reconnect|connect|wait|run|update|switch|upgrade|shorten|reduce|contact|use|pick|add|set|free|raise|turn (?:on|off)|ask|remove|continue)\b.*)", re.I)
_LEAD = re.compile(
    r"^(?:(?:the run|[\w-]+) stopped on an error:\s*|(?:[A-Za-z_][\w.]*(?:Error|Exception|Exit|Violation)|error|fatal|api error|stream error|provider error|ai_\w+)\s*:\s*"
    r"|error code:?\s*\d{3}\s*[-:]*\s*|(?:unexpected status|status code|http(?: error| status)?|api error)?:?\s*\b[45]\d\d\b(?:\s+(?:unauthorized|forbidden|not found|"
    r"payment required|too many requests|bad request|internal server error|bad gateway|service unavailable|gateway timeout))?\s*[-:,.]*\s*)+", re.I)
_TAIL = re.compile(r"[,;(\s]+(?:url|cf-ray|request[ _-]?id|req_id|trace[ _-]?id|session[ _-]?id)\s*[:=].*$", re.I | re.S)


def error_message(event: Any) -> str:
    """The sentence in an agent's own error event, or "" when it has none."""
    text = _message_in({**event, "message": event.get("message") or event.get("result")} if isinstance(event, dict) else event)
    return text if len(text.split()) > 2 else ""


def _own_words(raw: str) -> str:
    """The sentence somebody wrote in a technical text without its keys and folders, or ""."""
    found = _json_in(raw)
    text = without_private(_message_in(found)[:_LOOK]) if found is not None else ""
    if text:
        before = _LEAD.sub("", _start(raw[:min(at for at in (raw.find("{"), raw.find("[{")) if at >= 0)]).strip(" :-,"))
        if len(before.split()) >= 4 and before.lower() not in text.lower():
            text = f"{before.rstrip('.')}: {text}"
    else:
        whole = without_private(raw[-_LOOK:].partition("\n")[2]) if "Traceback" in raw and len(raw) > _LOOK else _start(raw)
        lines = [line.strip() for line in whole.splitlines() if line.strip() and not line.strip().startswith(("Traceback", 'File "', "^", "at "))]
        if not lines:
            return ""
        text = lines[-1] if "Traceback" in raw else " ".join(lines)
    text = " ".join(text.split())
    text = re.sub(r"\[(?:Errno|WinError|SSL:?)[^\]]*\]\s*", "", text)
    text = re.sub(r"\s*\(\s*(?:HTTP\s*)?(?:status\s*)?\d{3}\s*\)", "", text, flags=re.I)
    text = _TAIL.sub("", text)
    text = _LEAD.sub("", text)
    text = re.sub(r"\s*\(\s*https?://[^\s()]*\s*\)", "", text)
    text = re.sub(r"https?://(?:[\w-]+\.)*([\w-]+\.[A-Za-z]{2,})(?::\d+)?", r"\1", text)
    text = re.sub(r"https?://", "", text)  # a computer without a name: 127.0.0.1:11434
    text = re.sub(r"\bHTTP\s*(\d)", r"error \1", text)
    text = re.sub(r"\b(at\s+\w+)\s*\(", r"\1, (", text)
    text = re.sub(r"\s+>\s+", ", ", text)
    text = re.sub(r"[{}\[\]<>]", "", text)
    text = re.sub(r"\b[a-z]+(?:_[a-z]+)+\b", lambda name: name[0].replace("_", " "), text)
    text = " ".join(text.split()).strip(" ,;:-|")
    return text[:1].upper() + text[1:]


def failure_notice(text: Any) -> dict[str, str]:
    """A failure's row in the chat; ``detail`` keeps what the shorter words left out, without keys and folders."""
    words, detail = chat_failure(text), _start(text)[:1000]
    return {"text": words, "level": "error", **({"detail": detail} if detail != words else {})}


def _start(text: Any) -> str:
    """The start of a text without keys and folders. A long one ends at a space: half a key is no longer known as one."""
    raw = str(text or "").strip()
    return without_private(raw if len(raw) <= _LOOK else raw[:_LOOK].rpartition(" ")[0])


def _busy(text: str) -> bool:
    from .model_capacity import is_capacity
    return is_capacity(text)


def _sentences(text: str) -> list[str]:
    return [part if part[-1] in ".!?…。！？" else part + "." for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part]


def _cut(text: str, room: int) -> str:
    text = text.rstrip(" .")
    if len(text) < room:
        return text + ("" if text[-1:] in "。！？" else ".")
    return text[:room - 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…" if room > 20 else ""


def chat_failure(text: Any) -> str:
    """The failure as the chat says it: what is wrong in the provider's own words and what helps, in under 200 characters.
    A sentence the window already shows stays as it is."""
    raw = str(text or "").strip()
    if len(raw) > _READ:
        raw = raw[:_READ // 2] + "\n" + raw[-_READ // 2:]
    if not raw:
        return ""
    safe = _start(raw)
    status = _STATUS.search(raw)
    about = f"{raw} status={status[1]}" if status else raw
    cause = next(((what, step) for pattern, what, step in _CAUSES if pattern.search(about)), None)
    if shown_as_written(safe) and not (cause and _STOPPED.match(safe)):
        return safe
    said = _sentences(_own_words(raw))
    said = [row for row in said if shown_as_written(row) or not (_TECHNICAL.search(row) or _BROWSER.search(row) or _INNER.search(row))]
    step = ""
    if said and said[-1].startswith("Finished steps are kept"):
        said.pop()  # said with every stopped run; the cause's own step helps more
    if len(said) > 1 and _NEXT_STEP.match(said[-1]):
        if not (cause and said[-1].startswith("Please")):  # "Please obtain a new token" does not say where
            step = said.pop()  # the text brought its own next step
    unsure = next((row for row in said if _UNSURE.search(row)), "")
    if unsure:  # whether the work stopped decides what the person may do next (nxTurnControl.js reads these words)
        said.remove(unsure)
        said.insert(0, unsure)
    if not step or len(step) > 120:
        step = "" if len(said) == 1 and re.search(r"\b(?:send (?:it|the message|a message)|try) again\b", said[0], re.I) else cause[1] if cause else _OTHER
    room = LIMIT - 1 - len(step) - 1
    first = ""
    for sentence in said:
        if len(first) + len(sentence) + 1 > room:
            break
        first = f"{first} {sentence}".strip()
    if not first and said:
        first = _cut(said[0], room)
    if len(first.split()) < 2 and not re.search(r"[^\W\d_a-zA-Z]{4}", first):  # Chinese has no spaces
        first = cause[0] if cause else "The agent stopped on an error."
    answer = f"{first} {step}".strip()
    if first and not re.match(r"[A-Z\"“']", first):  # Chinese, or a French "É": the window wants a plain letter first
        answer = f"The message was: {_cut(first, room - 17)} {step}"
    if not shown_as_written(answer):
        answer = f"{cause[0]} {cause[1]}" if cause else f"The agent stopped on an error. {_OTHER}"
    # Night Shift goes on by itself after a busy provider, and it reads that in these words (nightshift_resume.py).
    if _busy(raw) and not _busy(answer):
        what = first if shown_as_written(f"{first} {_BUSY}") else "The provider could not take the request just now."
        answer = f"{what} {_BUSY}"
    return answer
