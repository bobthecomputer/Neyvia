"""One checkable, nonblocking brief for every Neyvia work route.

Existing checklist, project history and learned corrections are inputs, not
competing briefs. No provider call, objection prediction, or file crawl here.
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

from .durability import atomic_write_json, file_transaction

REPO = Path(__file__).resolve().parents[2]
_CHAT_CACHE = {}
_PLACES = {}  # what the pages read of each chat say about where its kept cards stand (decorate_page)
_PLACES_LOCK = threading.Lock()
_NO_PLACE = 3  # a card kept without knowing how far its chat was has one of the first numbers; its time says more
_WINDOW_PAGE = 40  # a window opens a chat with this many rows; shorter reads are other parts of Neyvia looking
CONTEXT_START = "\n\nM Neyvia intent context (not a new request):\n"
COMPARE = "Compare the result with "
CHOSEN = "Chosen direction: "
FIRST_VERSION = "There is a first version to look at"
QUESTION = "Answer the question: "
FAULT = "Put right: "
TEXT = {"type": "string", "minLength": 1, "maxLength": 4000}
SESSION = {"type": "string", "minLength": 1, "maxLength": 240}
DONE = {"type": "object", "properties": {"id": TEXT, "text": TEXT,
        "check": {"type": ["string", "null"]}}, "required": ["id", "text", "check"], "additionalProperties": False}
BRIEF_SCHEMA = {"type": "object", "properties": {
    "id": TEXT, "sessionId": SESSION, "outcome": TEXT,
    "done": {"type": "array", "minItems": 1, "items": DONE},
    "keep": {"type": "array", "items": TEXT},
    "references": {"type": "array", "items": {"type": "object", "properties": {
        "path": TEXT, "note": {"type": "string"}}, "required": ["path", "note"], "additionalProperties": False}},
    "unknowns": {"type": "array", "maxItems": 2, "items": TEXT},
    "feeling": {"type": "array", "items": TEXT}, "onPurpose": {"type": "array", "items": TEXT},
    "bold": {"type": "number", "minimum": 0, "maximum": 1}},
    "required": ["id", "sessionId", "outcome", "done", "keep", "references", "unknowns", "feeling", "onPurpose", "bold"],
    "additionalProperties": False}


def runtime_root(root=None):
    """Use the app's state-root resolver and override; standalone calls use user state."""
    from .ui_command_bus import state_root
    fallback = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "Neyvia"
    base = Path(root) if root is not None else fallback
    if base.resolve() == REPO:
        base = fallback
    return state_root(base)


def path_for(session_id, root=None):
    if not isinstance(session_id, str) or not 1 <= len(session_id) <= 240:
        raise ValueError("A sessionId of 1–240 characters is required")
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(session_id)
    if parsed:
        session_id = parsed[2]
    elif session_id.startswith("neyvia:"):
        session_id = session_id.removeprefix("neyvia:")
    folder = runtime_root(root) / "intent"
    for _ in range(4):
        key = hashlib.sha256(session_id.encode()).hexdigest()
        path = folder / (key + ".json")
        try:
            alias = json.loads(path.read_text(encoding="utf-8")).get("redirectSessionId")
        except (OSError, ValueError, AttributeError):
            alias = None
        if not isinstance(alias, str) or not alias or alias == session_id:
            return path
        session_id = alias
    raise ValueError("Intent session alias cycle")


def read_record(session_id, root=None):
    try:
        value = json.loads(path_for(session_id, root).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def load(session_id, *, root=None):
    """SPEC §1: absent/corrupt state means run every check."""
    brief = read_record(session_id, root).get("brief")
    if brief:
        try:
            validate(brief)
            return brief
        except ValueError:
            pass
    return None


def validate(brief):
    from jsonschema import Draft202012Validator, ValidationError
    try:
        Draft202012Validator(BRIEF_SCHEMA).validate(brief)
    except ValidationError as exc:
        raise ValueError("Invalid intent brief: " + exc.message) from exc
    if len({row["id"] for row in brief["done"]}) != len(brief["done"]):
        raise ValueError("Done item ids must be distinct")
    import math
    if not math.isfinite(brief["bold"]):
        raise ValueError("Bold must be finite")
    return brief


@lru_cache(maxsize=8)
def _manual(identity, stamp):
    return json.loads((REPO / "manuals" / (identity + ".manual.json")).read_text(encoding="utf-8"))


def manual(identity):
    path = REPO / "manuals" / (identity + ".manual.json")
    return _manual(identity, path.stat().st_mtime_ns)


def policy(identity, name):
    prefix = name + " "
    for chapter in manual(identity)["chapters"].values():
        for line in chapter["guidance"]:
            if line.startswith(prefix):
                return json.loads(line[len(prefix):])
    raise ValueError("Missing authored policy: " + name)


def manual_note():
    """The exact authored CL lines, shared by all harnesses, without taste rules in code."""
    data = manual("intent")
    # Keep authored order and invalidate on any change to the render inputs.
    return _route_note(json.dumps([data["chapters"]["brief"], data["schemas"]], ensure_ascii=False))


@lru_cache(maxsize=1)
def _route_note(source):
    from .cl.manuals import render_chapter
    brief, schemas = json.loads(source)
    lines = render_chapter(brief, schemas, "intent", tool_metadata={})
    return "\n".join(line for line in lines.splitlines() if line.startswith("M ") and "Route contract:" in line)


def extend_policy(value):
    """Add owned tools to the live mod policy without rewriting generated parity files."""
    return {**value, "tools": sorted(set(value["tools"]) | set(tool_schemas())), "intentNote": manual_note()}


def _plain(value, cap=4000):
    return " ".join(str(value or "").split())[:cap]


def authored(request):
    """The person's own words: the host's intent note and provider packets (memory, coach brief) removed; of comments
    sent to the chat, what they say and not where they are."""
    from .memory_recall import visible_chat_text
    from .neyvia_comments import said
    request = str(request or "").split(CONTEXT_START, 1)[0]
    return said(request) or visible_chat_text(request)


def _long_policy():
    return policy("intent", "brief-policy")["long"]


def is_long(text):
    """A pasted prompt (long, many lines or with headings) is read by its structure, not line by line."""
    rules = _long_policy()
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    return (len(str(text or "")) > rules["minChars"] or len(lines) >= rules["minLines"]
            or any(_is_heading(line, rules) for line in lines))


def _is_heading(line, rules):
    line = line.strip()
    return (bool(line) and len(line) <= 100 and not line.endswith((".", ",", ";"))
            and bool(re.match(rules["heading"], line)) and not re.match(r"^\s*[-*•·]\s", line))


def _units(text):
    """Wrapped lines re-joined into whole items: headings, bullets, numbered items and paragraphs, with their section."""
    rules = _long_policy()
    units, section, preamble = [], None, True
    for raw in str(text or "").replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            if units and units[-1]["kind"] != "heading":
                units[-1]["closed"] = True
            continue
        previous = units[-1] if units else None
        ended = previous is None or previous.get("closed") or previous["kind"] == "heading" or \
            previous["text"].rstrip().endswith((".", "!", "?", ":"))
        if _is_heading(line, rules):
            heading = re.sub(r"^#{1,6}\s+", "", line)
            section = {"text": heading, "numbered": bool(re.match(r"^\d+[.)]\s*", heading))}
            preamble = False
            units.append({"kind": "heading", "text": heading, "section": section, "preamble": False})
            continue
        bullet = re.match(r"^(?:[-*•·]|\d+[.)])\s+", line)
        label = re.match(rules["label"], line)
        if bullet or previous is None or previous.get("closed") or previous["kind"] == "heading" or (label and ended):
            units.append({"kind": "item" if bullet else "para", "text": line[bullet.end():] if bullet else line,
                          "section": section, "preamble": preamble,
                          "label": label.group(1).strip().lower() if label and not bullet else None})
        else:
            previous["text"] += " " + line
    for unit in units:
        unit["text"] = _plain(unit["text"])
    return units


def _sentences(text):
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(\[])", _plain(text)) if part.strip()]


def _cased(heading, body):
    """A shouted heading in sentence case, keeping the casing its words have elsewhere (Wi-Fi, IMU, Paul)."""
    seen = {}
    for match in re.finditer(r"[A-Za-z][\w'-]*", body):
        before = body[max(0, match.start() - 3):match.start()].rstrip()  # words are one space apart here
        if before and before[-1] not in ".!?:" and match.group(0).lower() not in seen:
            seen[match.group(0).lower()] = match.group(0)
    words = re.sub(r"^\d+[.)]\s*", "", heading).strip().rstrip(":")
    if re.search(r"[a-z]", words):
        return words
    out = re.sub(r"[A-Za-z][\w'-]*", lambda m: seen.get(m.group(0).lower(), m.group(0).lower()), words)
    return out[:1].upper() + out[1:]


def _context_unit(unit, rules, numbered, headed):
    """Meta lines, reference lists, preamble facts and background sections are context, never done items."""
    section = unit.get("section")
    if section and numbered and not section["numbered"]:
        return True
    label = unit.get("label")
    if label and re.match(rules["deliverable"], label):
        return False
    preamble = headed and unit.get("preamble")
    if label and (re.match(rules["context"], label) or preamble):
        return True
    return bool(preamble and not re.search(rules["directive"], unit["text"], re.I))


def long_reading(text):
    """Outcome sentence and at most maxDone done items for a long prompt, read by its sections and whole sentences."""
    rules = _long_policy()
    units = _units(text)
    if units and re.match(rules["meta"], units[0]["text"], re.I):
        units = units[1:]
    headed = any(unit["kind"] == "heading" for unit in units)
    numbered = any(unit["kind"] == "heading" and unit["section"]["numbered"] for unit in units)
    body = " ".join(unit["text"] for unit in units if unit["kind"] != "heading")
    usable = [unit for unit in units if unit["kind"] != "heading" and not _context_unit(unit, rules, numbered, headed)]
    directive = [sentence for unit in usable for sentence in _sentences(unit["text"])
                 if re.search(rules["directive"], sentence, re.I)]
    outcome = directive[0] if directive else next((s for unit in usable for s in _sentences(unit["text"])), "")
    done = []
    for unit in units:
        section = unit.get("section")
        if unit["kind"] == "heading":
            if numbered and not section["numbered"]:
                continue
            title = _cased(unit["text"], body)
            content = [u for u in units if u.get("section") is section and u["kind"] != "heading"]
            if len(title.split()) < 6:
                first = next((s for u in content for s in _sentences(u["text"])
                              if not re.match(rules["background"], s, re.I)), "")
                done.append(title + ": " + first if first else title.rstrip(".") + ".")
            else:
                done.append(title.rstrip(".") + ".")
            continue
        if unit.get("label") and re.match(rules["deliverable"], unit["label"]):
            done.append(_sentences(unit["text"])[0])
        elif section is None and not _context_unit(unit, rules, numbered, headed):
            if unit["kind"] == "item" and not headed:
                done.append(_sentences(unit["text"])[0])
            else:
                done.extend(s for s in _sentences(unit["text"]) if re.search(rules["directive"], s, re.I))
    if not done:
        done = [sentence for unit in usable for sentence in _sentences(unit["text"])[:1]]
    return {"outcome": outcome, "done": list(dict.fromkeys(done))[:rules["maxDone"]]}


_GREETING = re.compile(r"(?:hi|hello|hey|good (?:morning|afternoon|evening))\b[\s,:!-]*", re.I)
_PRAISE = re.compile(r"(?:thanks|thank you|ok(?:ay)?|(?:great|perfect|nice|cool|good)(?=\s*(?:[,.!;:-]|$|(?:job|work|one|stuff|start|idea|that|this|it|thanks)\b)))\b[\s,:!-]*", re.I)
_LEAD = re.compile(r"(?:(?:oh|well|now|ok(?:ay)?|and|also|then|please|so(?! (?:far|long|that|much|many)\b))\b[\s,:]+)+", re.I)
_POLITE = re.compile(r"(?:can|could|would|will) you (?:please |kindly )?(?=\w)", re.I)
_TELLS = re.compile(r"\b(?:is|are|was|were|has|have|had|does|do|did|(?:is|are|was|were|has|have|does|do|did|can|won?)n?['’]t|cannot|"
                    r"(?:it|that|there)['’]s)\b", re.I)
_ORDER = re.compile(r"(?:do not|don['’]t|never|avoid|leave|stop|no)\b(?!,)", re.I)
# What somebody only tells because it has to be put right ("The title is too small"). About themselves ("I was too late") it is none.
_FAULT = re.compile(r"(?!(?:i|we|he|she)\b(?! (?:can['’]?t|cannot)\b))(?:.*?)(?:\btoo [a-z]+|\b(?:broken|missing|wrong|slow|unreadable|cut off|crash(?:es|ed|ing)?|"
                    r"fail(?:s|ed|ing)?)\b|(?:n['’]?t|\bnot|\bcannot|\bnever) (?:[a-z]+ )?(?:work|load|open|show|fit|save|start|respond|appear|update|connect|"
                    r"run|play|send|readable|visible|aligned|cent(?:er|r)ed|correct)(?:s|ed|ing)?\b)", re.I)
# Where a sentence ends: not after a short form, and not inside words somebody quotes.
_BREAK = re.compile(r"\"[^\"\n]{0,300}\"|“[^”\n]{0,300}”|(?P<end>(?<=[.!?;])(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\betc\.)(?<!\bvs\.)(?<!\bdr\.)(?<!\bmr\.)"
                    r"(?<!\bms\.)(?<!\bmrs\.)(?<!\bst\.)(?<!\bapprox\.)\s+|\band also\b)", re.I)
_LIKE = re.compile(r"\b(?:like|compared?|match(?:es|ing)?|same as|as in|based on|inspired by|reference|follow(?:s|ing)?)\b", re.I)


def _parts(line):
    start = 0
    for found in _BREAK.finditer(line):
        if found.group("end") is not None:
            yield line[start:found.start()]
            start = found.end()
    yield line[start:]


def _beside_greeting(part, directive):
    """What is asked in a sentence that begins with a greeting or thanks ("Great, now fix the search"), "" when nothing is."""
    hello = _GREETING.match(part)
    opening = hello or _PRAISE.match(part)
    if not opening:
        return part
    rest = _LEAD.sub("", part[opening.end():], count=1) if _LEAD.match(part, opening.end()) else part[opening.end():]

    def asks(words):
        verb = re.match(directive, words, re.I)
        return bool(verb and words[verb.end():].strip(" .!?")) or bool(_POLITE.match(words) or re.match(r"(?:i|we) (?:want|need)\b", words, re.I))

    named = re.match(r"\w+[\s,:]+(?:(?:now|then|please|and)\s+)*", rest, re.I)  # "Hello Neyvia make ...", "Nice work, now make ..."
    if named and not asks(rest) and asks(rest[named.end():]):
        return rest[named.end():]
    if asks(rest) or part.endswith("?") and len(rest.split()) > 1 or _FAULT.match(rest) or hello and len(rest.split()) > 2:
        return rest
    return "" if len(rest) <= 40 else part


def asks_in(text):
    """What a short message asks for: its goal, and each ask once, as a whole sentence in the person's own words.

    A greeting is no ask. A sentence that only tells how things are is none beside one that asks for something, unless it
    names what is wrong.
    """
    rules, signals = _long_policy(), policy("intent", "brief-policy")
    asked, told = [], []
    for line in str(text or "").splitlines():
        bullet = re.match(r"\s*(?:\d+[.)]|[-*•·])\s+(?:\[ \]\s+)?", line)
        for part in _parts(line[bullet.end():] if bullet else line):
            part = part.strip(" \t,;:")
            if not part or re.fullmatch(signals["intentOnly"], part, re.I):
                continue
            part = _beside_greeting(part, rules["directive"])
            if not part:
                continue
            part = _LEAD.sub("", part, count=1) if _LEAD.match(part) else part
            asking = part.endswith("?")
            polite = _POLITE.match(part)
            if polite and re.match(rules["directive"], part[polite.end():], re.I):
                part, asking = part[polite.end():].rstrip("?"), False
            directive = re.search(rules["directive"], part, re.I)
            starts = directive and directive.start() == 0 and not re.match(r"(?:should|must|i want|we want)\b", part, re.I)
            part = part.rstrip(" .!;,") or part
            if re.match(r"[a-z]+(?![\w./\\-])", part):
                part = part[0].upper() + part[1:]
            if asking and not starts:
                asked.append((QUESTION + part, part))
            elif directive or bullet or _ORDER.match(part) or not _TELLS.search(part) and not _FAULT.match(part):
                before = asked[-1][1] if asked else ""
                about = set(re.findall(r"\w+", part.casefold())[1:]) - {"the", "a", "an", "it", "this", "that", "them", "these", "those", "please", "now"}
                if directive and before and asked[-1][0] == FAULT + before and about <= set(re.findall(r"\w+", before.casefold())):
                    asked[-1] = (before + ". " + part,) * 2  # "The login page is broken. Fix it.": one ask
                else:
                    asked.append((part, part))
            elif _FAULT.match(part):
                asked.append((FAULT + part, part))
            else:
                told.append(part)
    # Two words ("Build it") name no goal without the sentence before them.
    goal = asked[0][1] if asked else told[0] if told else ""
    if asked and told and len(goal.split()) < 4:
        goal = told[0] + ". " + goal
    return {"outcome": goal, "done": list(dict.fromkeys(done for done, _ in asked)) or list(dict.fromkeys(told))}


def _clauses(text):
    if is_long(text):
        return [sentence for unit in _units(text) if unit["kind"] != "heading" for sentence in _sentences(unit["text"])]
    return [part.strip(" -*•\t\r\n") for part in re.split(r"\n+|(?<=[.!?;])\s+|\band also\b", text) if part.strip()]


def _check_for(text, signals):
    return next((row["check"] for row in signals["checks"] if re.search(row["match"], text, re.I)), None)


def _on_purpose(texts, signals, previous=()):
    result = list(previous)
    for text in texts:
        for clause in _clauses(text):
            for row in signals["checks"]:
                if not re.search(row["match"], clause, re.I):
                    continue
                if re.search(signals["negation"], clause, re.I):
                    result = [check for check in result if check != row["check"]]
                elif re.search(row.get("onPurpose", r"(?!)"), clause, re.I):
                    result.append(row["check"])
    return list(dict.fromkeys(result))


def substantial(request):
    from .neyvia_intent_plan import needs_checklist
    from .first_look import applies
    signals = policy("intent", "brief-policy")
    return bool(needs_checklist(request) or applies(request) or re.search(signals["substantial"], request, re.I))


def _inputs(request, project, root, chat, attachments, references):
    """Only supplied attachment content; paths and URLs are references, never auto-opened."""
    from .learned_rules import active, wording
    from .corrections import brief_context as corrections_context
    from .project_brief import brief_context as project_context
    from .task_briefing import brief_context as task_context
    root = runtime_root(root)
    sources, warnings = [], []
    for provider, call in (("learned_rules", lambda: [{"text": wording(r), "check": r.get("check")} for r in active(root, scope=str(project or "pc"))]),
                           ("corrections", lambda: corrections_context(project or "pc", state_root=root)),
                           ("project_brief", lambda: project_context(project, state_root=root) if project else []),
                           ("task_briefing", lambda: task_context(request, root=project) if project else [])):
        try:
            sources.extend({"source": provider, **row} for row in call()[:12])
        except (OSError, ValueError, ImportError):
            warnings.append(provider + " unavailable")
    from .connected_sessions.attachments import without_files
    history = [_plain(without_files(t.get("text") or t.get("content") or (t.get("data") or {}).get("text"))[0])
               for t in chat[-12:] if t.get("role", t.get("who", t.get("kind"))) in {"user", "person"}]
    refs, supplied = [], []
    for entry in [*references, *attachments]:
        entry = {"path": entry} if isinstance(entry, str) else entry
        path = str(entry.get("path") or entry.get("src") or entry.get("name") or "").strip()
        if path:
            refs.append({"path": path[:4000], "note": _plain(entry.get("note") or "Attached reference", 300)})
        if entry.get("text") or entry.get("content"):
            content = _plain(entry.get("text") or entry["content"])
            supplied.append(content)
            if path:
                refs[-1]["note"] += "; supplied excerpt: " + content[:240]
    # Whole tokens only: a path that ends without a file name (a folder, a key) is not cut back to a shorter one.
    for value in re.findall(r"https?://[^\s<>()]+|(?:[A-Za-z]:[\\/]|/|(?:docs|src|web)/)[^\s`<>(),;]+", request):
        value = value.rstrip(".,:;)")
        if value.startswith(("http://", "https://")) or re.search(r"[^\\/]\.[A-Za-z0-9]{1,8}$", value):
            refs.append({"path": value, "note": "Named in request; not read by brief builder"})
    refs = list({row["path"]: row for row in refs}.values())[:24]
    return sources, history, supplied, refs, warnings


def build(request, session_id, *, root=None, project=None, chat=(), attachments=(), references=(),
          checklist=None, questions=(), assumptions=(), request_at=None, brief_id=None):
    """Build locally now. Only explicitly decision-changing questions enter the card.

    ``brief_id`` refines this turn's existing brief in place: same id, so the chat keeps one card.
    """
    if not isinstance(request, str) or not request.strip():
        raise ValueError("A nonblank request is required")
    request = authored(request) or request.split(CONTEXT_START, 1)[0]
    path = path_for(session_id, root)
    signals = policy("intent", "brief-policy")
    sources, history, supplied, refs, warnings = _inputs(request, project, root, list(chat), attachments, references)
    from .paul_intent_judge import brief_items
    done = brief_items(request, checklist=checklist)
    if not done:
        done = [{"id": "done-1", "text": FIRST_VERSION, "check": None}]
    long = is_long(request)
    attached = list(dict.fromkeys(str(row if isinstance(row, str) else row.get("path") or row.get("src") or row.get("name") or "").strip()[:4000]
                                  for row in attachments))
    for reference in refs:
        # What a message merely names (a reading list, a device address, the file to change) or somebody attached is
        # there to read; it is compared with only where the words say so.
        named = reference["note"].startswith("Named in request")
        if reference["path"] not in attached and not (named and (long or not any(
                reference["path"] in clause and _LIKE.search(clause) for clause in _clauses(request)))):
            done.append({"id": "reference", "text": (COMPARE + reference["path"])[:4000], "check": None})
    outcome = (long_reading(request)["outcome"] if long else "") or asks_in(request)["outcome"] or request
    context = [*history, *supplied, request]  # current words win
    keep = []
    for text in context:
        keep.extend(_plain(part, 500) for part in _clauses(text) if re.search(signals["keep"], part, re.I))
    # Standing lines (learned rules, corrections, project conventions) are already in every turn's context. Copied
    # into this task's keep list they filled the Pause card with every rule as "Keep: ..." (19 Nov), so they stay
    # beside the brief as "standing" and the keep list holds what this task's own words ask to keep.
    standing = list(dict.fromkeys(_plain(source.get("keep") or source["text"], 500) for source in sources
                                  if source.get("keep") or re.search(signals["keep"], source["text"], re.I)))
    for item in done:
        item["check"] = _check_for(item["text"], signals)
    intentional = _on_purpose(context, signals)
    bold = .5
    for text in context:
        matches = [(match.start(), row["value"]) for row in signals["bold"] for match in re.finditer(row["match"], text, re.I)]
        if matches:
            bold = max(matches)[1]
    feeling = list(dict.fromkeys(match.group(0).lower() for text in context for match in re.finditer(signals["feeling"], text, re.I)))[:8]
    if not feeling:
        feeling = [_plain(row["text"], 200) for row in sources if row.get("preference")][:3]
    material = [q for q in questions if isinstance(q, dict) and q.get("changesMade") and q.get("question")]
    unknowns = [_plain(q["question"], 300) for q in material[:2]]
    assumed = [*assumptions, *[str(q.get("assumption") or "My best guess, until you say otherwise: " + str(q["question"])) for q in material[2:]]]
    brief = {"id": brief_id or uuid.uuid4().hex, "sessionId": session_id,
             "outcome": _plain(outcome, 600), "done": [], "keep": list(dict.fromkeys(keep)),
             "references": refs, "unknowns": unknowns, "feeling": feeling,
             "onPurpose": list(dict.fromkeys(intentional)), "bold": bold}
    for index, item in enumerate({row["text"]: row for row in done}.values(), 1):
        brief["done"].append({**item, "id": "done-" + str(index)})
    validate(brief)
    record = {"brief": brief, "request": request, "requestAt": request_at if request_at is not None else time.time(),
              "assumptions": list(dict.fromkeys(_plain(v, 500) for v in assumed)), "sources": sources, "standing": standing, "attached": attached,
              "warnings": warnings, "updatedAt": datetime.now(timezone.utc).isoformat(), "reports": []}
    with file_transaction(path):
        previous = read_record(session_id, root)
        # A route and its tool may enter the same work; preserve Paul's edits and pick.
        if (brief_id is None and previous.get("request") == request and previous.get("brief")
                and (request_at is None or request_at == previous.get("requestAt"))):
            return previous["brief"]
        record["reports"] = previous.get("reports", [])
        if previous.get("turn"):
            record["turn"] = previous["turn"]
        if brief_id is not None and (previous.get("brief") or {}).get("id") == brief_id:
            # Refining this turn's brief keeps its pick, corrections and first look.
            record = {**previous, **record, "requestAt": previous.get("requestAt", record["requestAt"])}
        atomic_write_json(path, record)
    return brief


def update(session_id, changes=None, *, words="", direction=None, root=None):
    """A click/correction changes this brief, without replacing its acceptance or keep list."""
    path = path_for(session_id, root)
    with file_transaction(path):
        record = read_record(session_id, root)
        if not record.get("brief"):
            raise ValueError("Create a brief first")
        brief = dict(record["brief"])
        changes = changes or {}
        if set(changes) - (set(BRIEF_SCHEMA["properties"]) - {"id", "sessionId"}):
            raise ValueError("Unknown or immutable brief field")
        brief.update(changes)
        if direction:
            record["direction"] = direction
            record["assumptions"] = [*record.get("assumptions", []), CHOSEN + _plain(direction.get("title"))]
            brief["outcome"] = _plain(record["brief"]["outcome"] + " — " + direction["title"], 1200)
        if words.strip():
            record.setdefault("corrections", []).append(words[:4000])
            from .paul_intent_judge import brief_items
            signals = policy("intent", "brief-policy")
            for item in brief_items(words):
                check = _check_for(item["text"], signals)
                opposite = next((row for row in brief["done"] if check and row["check"] == check
                                 and bool(re.search(signals["negation"], row["text"], re.I)) !=
                                 bool(re.search(signals["negation"], item["text"], re.I))), None)
                if opposite:
                    opposite["text"] = item["text"]
                    continue
                if item["text"] not in {row["text"] for row in brief["done"]}:
                    brief["done"].append({**item, "id": "done-" + uuid.uuid4().hex[:8], "check": check})
            brief["keep"] = list(dict.fromkeys([*brief["keep"], *[p for p in _clauses(words) if re.search(signals["keep"], p, re.I)]]))
            for row in signals["bold"]:
                if re.search(row["match"], words, re.I):
                    brief["bold"] = row["value"]
            brief["onPurpose"] = _on_purpose([words], signals, brief["onPurpose"])
            feelings = list(dict.fromkeys(m.group(0).lower() for m in re.finditer(signals["feeling"], words, re.I)))
            if feelings:
                brief["feeling"] = feelings
        record.update(brief=validate(brief), updatedAt=datetime.now(timezone.utc).isoformat())
        atomic_write_json(path, record)
    return brief


def fence(card):
    return "```neyvia-ui\n" + json.dumps(card, ensure_ascii=False) + "\n```"


_ON_PURPOSE = {"overlap": "things that overlap", "contrast": "low contrast", "text-overflow": "text that is cut off",
               "ears.clipping": "distorted sound", "ears.missing": "silence"}


def worth_a_card(record):
    """Whether the brief card helps the person: it holds something their message does not say (an open question, an
    assumption, a source they did not name, finish lines the agent wrote), or it reads a message with many parts back,
    so a missed part shows. A short message said back helps nobody; its brief still guides the work."""
    from .paul_intent_judge import brief_items
    brief, request = record["brief"], str(record.get("request") or "")
    done = {row["text"] for row in brief["done"] if not row["text"].startswith(COMPARE)}
    return bool(brief["unknowns"] or is_long(request) or len(done) >= 3
                or any(not text.startswith(CHOSEN) for text in record.get("assumptions") or [])
                or any(row["path"] not in request and row["path"] not in (record.get("attached") or []) for row in brief["references"])
                or done - {row["text"] for row in brief_items(request)} - {FIRST_VERSION})


def _card_shown(record, brief):
    return any(row.get("id") == "intent-report:" + brief["id"] for row in record.get("reports") or [])


def _list(values, most):
    """The first few, and how many more there are."""
    shown = [str(value).rstrip(" .") for value in values[:most]]
    return " \u00b7 ".join(shown) + (f" \u00b7 and {len(values) - most} more" if len(values) > most else "")


def _source_name(path):
    return path if path.startswith(("http://", "https://")) else re.split(r"[\\/]", path.rstrip("\\/"))[-1] or path


def card_for(brief, *, root=None):
    record = read_record(brief["sessionId"], root)
    done, goal = [row["text"].rstrip(" .") for row in brief["done"]], brief["outcome"].rstrip(" .")
    body = [{"type": "text", "text": brief["outcome"]}] if goal not in done or done == [goal] else []
    if done != [goal]:
        body.append({"type": "text", "text": "Finished when these are done: " + _list(done, 8)})
    listed = " ".join(done).casefold()  # a line that is listed already is not said twice
    keep = [line for line in brief["keep"] if _LEAD.sub("", line, count=1).rstrip(" .!;,").casefold() not in listed]
    for label, values in (("Keep in mind", keep), ("I'm assuming", record.get("assumptions", [])),
                          ("Looking at", [_source_name(row["path"]) for row in brief["references"]]),
                          ("You want this on purpose", [_ON_PURPOSE.get(name, name) for name in brief["onPurpose"]])):
        if values:
            body.append({"type": "text", "text": label + ": " + _list(values, 3)})
    # Paul decides from the card alone (3 Dec): why it is asked, what each answer does, the default and what is open.
    body.append({"type": "context", "why": "This is how I understood your message. The work goes on meanwhile, so you only need to answer if something is wrong or missing.",
                 "options": [{"label": "Use this brief", "effect": "The work goes on as described here."},
                             {"label": "Update brief", "effect": "The work follows what you write under Change anything."}],
                 "recommended": {"choice": "Use this brief", "why": "It is what you asked for" + (", with the open questions below." if brief["unknowns"] else ".")},
                 "affects": ["what this chat makes, and when it counts as finished"],
                 "unknown": list(brief["unknowns"][:3])})
    body.extend([{"type": "input", "bind": "words", "label": "Change anything", "placeholder": "Optional correction"},
                 {"type": "button", "label": "Use this brief", "set": {"choice": "keep"}, "send": True, "tone": "primary"}])
    # ``needs``: Update brief has nothing to send until something is written in that field.
    return {"title": "Brief", "report": "brief", "id": brief["id"], "dismissible": True,
            "state": {"words": "", "choice": "keep"}, "ui": body,
            "send": {"label": "Update brief", "text": "Brief correction", "needs": "words"}}


def inspect(session_id, *, root=None):
    record = read_record(session_id, root)
    brief = load(session_id, root=root)
    return {"brief": brief, "exists": brief is not None, "valid": brief is not None,
            "questionCount": len(brief["unknowns"]) if brief else 0, "questionRounds": 1 if brief and brief["unknowns"] else 0,
            "withinQuestionLimit": bool(brief and len(brief["unknowns"]) <= 2), "directionChosen": bool(record.get("direction")),
            "blocksStart": False, "doneCheckable": bool(brief and all(row["text"] for row in brief["done"])),
            "assumptions": record.get("assumptions", []), "direction": record.get("direction"),
            "warnings": record.get("warnings", [])}


def tool_schemas():
    def obj(props, required):
        return {"type": "object", "properties": props, "required": required, "additionalProperties": False}
    return {
        "neyvia.intent.brief": obj({"sessionId": SESSION, "request": TEXT, "project": TEXT,
            "attachments": {"type": "array", "items": {"type": "object"}},
            "references": {"type": "array", "items": {"type": "object"}},
            "chat": {"type": "array", "items": {"type": "object"}}, "checklist": {"type": "object"},
            "questions": {"type": "array", "items": {"type": "object"}},
            "assumptions": {"type": "array", "items": TEXT}}, ["sessionId", "request"]),
        "neyvia.intent.update": obj({"sessionId": SESSION, "changes": {"type": "object"}, "reply": {"type": "string"},
                                     "words": {"type": "string"}}, ["sessionId"]),
        "neyvia.intent.inspect": obj({"sessionId": SESSION}, ["sessionId"]),
        "neyvia.first_look.start": obj({"sessionId": SESSION, "request": TEXT, "kind": {"enum": ["auto", "image", "text", "plan"]},
                                       "count": {"type": "integer", "minimum": 2, "maximum": 3}}, ["sessionId"]),
        "neyvia.first_look.inspect": obj({"sessionId": SESSION}, ["sessionId"])}


def register_tools(registry, spec_type):
    descriptions = {"intent.brief": "Create the checkable brief at the start of substantial work. No provider call; at most two material questions; never blocks work.",
                    "intent.update": "Apply a correction or structured first-look pick to the same brief; remembers chosen and rejected directions.",
                    "intent.inspect": "Read this chat's brief, acceptance items, questions, assumptions and chosen direction.",
                    "first_look.start": "Show two or three small parallel rough drafts for open creative work, including a labelled bold one. Skip fixes and lookups.",
                    "first_look.inspect": "Read drafts, bold choice, selected direction and measured request-to-card seconds."}
    for name, schema in tool_schemas().items():
        short = name.removeprefix("neyvia.")
        registry._specs[name] = spec_type(name=name, description=descriptions[short], category="intent", input_schema=schema,
                                         mutability_class="read" if short.endswith("inspect") else "none", parallel_safe=False)
        registry._handlers[name] = lambda args, op=short: call_tool(op, args, root=registry.root)


# -- one brief card per turn -------------------------------------------------------------------------
# A turn is one broker run (its runId), not a session id: the session id changes from pending to real
# while the run is going, and the same run reaches this module from the broker, the provider adapter
# (native agent, Codex) and the model's own intent.brief tool. Each turn has one small file while it runs.
TURN_HOURS = 12


def _turn_path(root, key):
    return runtime_root(root) / "intent" / "turns" / (hashlib.sha256(str(key).encode()).hexdigest() + ".json")


def _turn(root, key):
    try:
        value = json.loads(_turn_path(root, key).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or time.time() - float(value.get("openedAt") or 0) > TURN_HOURS * 3600:
        return None  # a run that never ended (a crash) stops holding its chat after a while
    return value


def open_turn(root, key, session_id):
    """Claim this turn. False when it already began (the same run seen again, maybe under the real chat id)."""
    path = _turn_path(root, key)
    with file_transaction(path):
        if _turn(root, key):
            return False
        atomic_write_json(path, {"key": str(key), "sessionId": session_id, "briefId": None, "openedAt": time.time()})
    record_path = path_for(session_id, root)
    with file_transaction(record_path):
        record = read_record(session_id, root)
        record["turn"] = {"key": str(key)}
        atomic_write_json(record_path, record)
    return True


def mark_turn(root, key, brief_id):
    if key is None:
        return
    path = _turn_path(root, key)
    with file_transaction(path):
        value = _turn(root, key)
        if value:
            atomic_write_json(path, {**value, "briefId": brief_id})


def live_turn(session_id, *, root=None):
    """The running turn this chat is in, when a broker run opened one and has not ended."""
    key = (read_record(session_id, root).get("turn") or {}).get("key")
    return _turn(root, key) if key else None


def end_turn(root, key):
    """The run ended: the next message is a new turn. Leftovers older than TURN_HOURS are removed too."""
    try:
        _turn_path(root, key).unlink(missing_ok=True)
        folder = runtime_root(root) / "intent" / "turns"
        for stale in folder.glob("*.json"):
            if time.time() - stale.stat().st_mtime > TURN_HOURS * 3600:
                stale.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass  # ending a run never fails on its brief bookkeeping


def _refine(session, values, root):
    """The model's intent.brief inside a running turn refines that turn's brief (same id, one card).

    The person's own words stay the source of outcome, done and keep; the model adds its checklist,
    questions, assumptions and references.
    """
    turn = live_turn(session, root=root)
    current = load(session, root=root)
    record = read_record(session, root)
    if not turn or not current or turn.get("briefId") != current["id"] or not record.get("request"):
        return None
    extra = {key: values[key] for key in ("project", "chat", "checklist", "questions", "assumptions") if key in values}
    # What the person attached or named stays with their brief.
    before, attached = current["references"], record.get("attached") or []
    extra["attachments"] = [*[row for row in before if row["path"] in attached], *(values.get("attachments") or [])]
    extra["references"] = [*[row for row in before if row["path"] not in attached], *(values.get("references") or [])]
    return build(record["request"], session, root=root, brief_id=current["id"], **extra)


def _own_or_readable(session, root):
    """The brief of another chat is in that chat's words, so an agent opens it only when its model may read the chat."""
    from .chat_reading import asking, chat_named, kept, why_not
    state = runtime_root(root)
    chat = asking(state)
    name = chat_named(state, session, sure=True) if chat is not None else ""  # None: the person
    if not name or chat.get("app") and kept(state, [name])[name] not in ("local", "company"):
        return  # a chat that only begins has no id yet by which to know its own brief, so only what is surely another's is refused
    if why := why_not(state, name):
        raise PermissionError("The brief of this chat was not opened: " + why)


def call_tool(operation, args, *, root=None, from_person=False):
    from . import first_look
    session = args["sessionId"]
    _own_or_readable(session, root)
    values = {k: v for k, v in args.items() if k != "sessionId"}
    if operation == "intent.brief":
        brief = _refine(session, values, root)
        if brief is None:
            brief = build(session_id=session, root=root, **values)
            turn = live_turn(session, root=root)
            if turn:
                mark_turn(root, turn["key"], brief["id"])
        record = read_record(session, root)
        if not (_card_shown(record, brief) or worth_a_card(record)):
            return {"brief": brief, "card": None, "text": "",
                    "note": "No card to show: this brief only says the message back. It guides the work; go on."}
        publish_card(session, card_for(brief, root=root), root=root)
        return {"brief": brief, "card": card_for(brief, root=root), "text": fence(card_for(brief, root=root))}
    if operation == "intent.update":
        if args.get("reply"):
            reply = first_look.parse_reply(args["reply"])
            if reply and reply.get("report") == "first-look":
                return first_look.accept_reply(args["reply"], session, root=root, from_person=from_person)
            brief = load(session, root=root)
            if not reply or reply.get("report") != "brief" or not brief or reply.get("id") != brief["id"]:
                raise ValueError("Reply does not belong to this brief")
            values["words"] = str((reply.get("state") or {}).get("words") or "")
        brief = update(session, args.get("changes"), words=values.get("words", ""), root=root)
        return {"brief": brief, "card": card_for(brief, root=root)}
    if operation == "intent.inspect":
        return inspect(session, root=root)
    if operation == "first_look.start":
        return first_look.start(session, root=root, **values,
            emit=lambda card: publish_card(session, card, root=root, seq=1))
    if operation == "first_look.inspect":
        return first_look.inspect(session, root=root)
    raise ValueError("Unknown intent operation")


def context_for(session_id, *, root=None):
    record = read_record(session_id, root)
    brief = load(session_id, root=root)
    if not brief:
        return ""
    return "M Current intent brief " + json.dumps(brief, ensure_ascii=False, separators=(",", ":")) + (
        "\nM Chosen direction " + json.dumps(record["direction"], ensure_ascii=False) if record.get("direction") else "")


def publish_card(session_id, card, *, root=None, emit=None, seq=0):
    """Persist our own ordinary chat item and publish through the existing event path."""
    path = path_for(session_id, root)
    with file_transaction(path):
        record = read_record(session_id, root)
        rows = record.setdefault("reports", [])
        old = next((row for row in rows if row["id"] == "intent-report:" + card["id"]), None)
        item = {"id": "intent-report:" + card["id"], "seq": old["seq"] if old else seq + 1,
                "kind": "assistant", "at": old["at"] if old else datetime.now(timezone.utc).isoformat(),
                "data": {"text": fence(card), "intentReport": True}}
        rows[:] = [row for row in rows if row["id"] != item["id"]] + [item]
        record["reports"] = rows[-24:]
        atomic_write_json(path, record)
    if emit:
        emit({"type": "item.updated" if old else "item.added", "sessionId": session_id, "item": item})


def _cards_here(session_id, rows, data, before, incremental, limit):
    """The kept cards that stand on this page, each with the number of its place.

    A window asks for the messages before the first row it shows. A card from longer ago would make it skip every message
    in between, so it waits for the page of its own place; a page that only brings news holds none older than the windows show."""
    from .connected_sessions.seen import _epoch
    numbered = sorted((item["seq"], _epoch(item.get("at"))) for item in data.get("items") or [] if isinstance(item.get("seq"), int)
                      and _epoch(item.get("at")) is not None)
    numbers = [item["seq"] for item in data.get("items") or [] if isinstance(item.get("seq"), int)]
    earlier = bool(data.get("has_earlier") or data.get("hasEarlier"))
    # The chats read last are kept: a sweep over many others must not forget the one a window follows.
    known = _PLACES.pop(session_id, None) or {"first": None, "since": None, "last": (0, None), "placed": {}, "above": {}}
    _PLACES[session_id] = known
    if len(_PLACES) > 128:
        _PLACES.pop(next(iter(_PLACES)), None)
    if not incremental and earlier and not numbers:
        return []
    if before is None and not incremental:
        first = min(numbers) if earlier else 0
        # The window opened last begins furthest on: what is news to it is news to every other one.
        if limit >= _WINDOW_PAGE and (known["first"] is None or first >= known["first"] or known["first"] > max(numbers, default=0)):
            known.update(first=first, since=0 if not earlier else numbered[0][1] if numbered else None)
    elif incremental:
        if known["first"] is None and not numbers:
            return []
        first = known["first"] if known["first"] is not None else min(numbers)
        if len(numbers) >= limit and numbered and known["since"] is not None:
            # More news than one page holds: what came before it is missing here, so older cards wait for their own page.
            known["since"] = max(known["since"], numbered[0][1])
    else:
        first = min(numbers, default=0) if earlier else 0
    found = []
    for row in rows:
        seq, made = row.get("seq") or 0, _epoch(row.get("at"))
        if row["id"] in known["placed"]:
            seq = known["placed"][row["id"]]
        elif seq <= _NO_PLACE and made is not None and (numbered or incremental):
            seq = _place_by_time(row["id"], seq, made, numbered, min(numbers, default=0), known, before, incremental, earlier)
            if seq is None:
                continue
        if seq >= first and (before is None or seq < before):
            found.append({**row, "seq": seq})
    if before is None:
        newest = max(numbers, default=0)
        if not incremental or newest > known["last"][0]:
            known["last"] = (newest, dict(numbered).get(newest))
    return found


def _place_by_time(ident, seq, made, numbered, first, known, before, incremental, earlier):
    """The number of the message this card was made after, or None when it stands on another page."""
    after = [number for number, at in numbered if at <= made]
    if incremental:
        since = known["since"] if known["first"] is not None else numbered[0][1] if numbered else None
        if since is None or made < since:
            return None
        # News also repeats older rows that changed (a tool that finished), so the last row read before counts too.
        last, at = known["last"]
        place = max(after[-1:] + [last]) if not after or at is None or at <= made else after[-1]
        if known["first"] is not None:  # before a window opened the chat, the news alone does not say it for sure
            known["placed"][ident] = place
        return place
    if not after:
        if earlier:
            known["above"][ident] = min(first, known["above"].get(ident, first))  # it stands before this page
            return None
        return seq if before is None else min(seq, before - 1)
    if not earlier and first <= seq <= after[-1] and dict(numbered)[after[-1]] == numbered[0][1]:
        return seq  # made while the chat's first turn began: its first numbers are right
    if before is not None and after[-1] == numbered[-1][0]:
        # Newer than this whole page. It stands at its end if the page after this one said "before me".
        above = known["above"].get(ident)
        if above is None or above < before:
            return after[-1]
        if above > before:
            return None
    known["placed"][ident] = after[-1]
    return after[-1]


def decorate_page(root, session_id, data, before=None, *, incremental=False, limit=_WINDOW_PAGE):
    """Provider transcripts stay intact; persisted report items rejoin normal chat reads, each at its place."""
    # Earlier pages and empty follow polls are not replacements for the most
    # recent conversation. In a delta, prefer a newer copy of the same item.
    if before is None:
        recent = _CHAT_CACHE.get(session_id, []) if incremental else []
        incoming = [*(data.get("items") or []), *(data.get("updated_items") or [])]
        if incoming or not incremental:
            by_id = {row["id"]: row for row in [*recent, *incoming] if row.get("id")
                     and row.get("kind") in {"user", "assistant"} and not row.get("data", {}).get("intentReport")}
            _CHAT_CACHE[session_id] = sorted(by_id.values(), key=lambda row: row.get("seq", 0))[-12:]
    if len(_CHAT_CACHE) > 128:
        _CHAT_CACHE.pop(next(iter(_CHAT_CACHE)))
    rows = read_record(session_id, root).get("reports", [])
    items = list(data.get("items") or [])
    known = {row.get("id") for row in items}
    # Asked also while the chat has no card: a card made later is then news to the windows that follow it.
    with _PLACES_LOCK:
        cards = _cards_here(session_id, [row for row in rows if row["id"] not in known], data, before, incremental, limit)
        placed = set(_PLACES[session_id]["placed"])
    if not cards:
        return data
    items.extend(cards)
    return {**data, "items": sorted(items, key=lambda row: (row.get("seq", 0), row.get("id") in placed, row.get("at") or ""))}


def begin_work(request, session_id, *, root=None, project=None, chat=(), attachments=(),
               emit=None, seq=0, request_at=None, turn=None, author=None):
    """Shared turn boundary. A card answer updates work; it never becomes a new task.

    ``author``: who the host received ``request`` from; None when only an agent says what it is. Another agent's or a
    script's card answer is not the person's choice (first_look.accept_reply).

    ``turn`` names the run. One turn makes at most one brief card and one first-look card, however
    many routes reach this boundary during the run and whatever chat id they use.
    """
    from . import first_look
    from .connected_sessions.attachments import without_files
    request, files = without_files(authored(request))  # a saved file's path is for the agent, no words of the person's
    attachments = [*attachments, *[{"name": name, "note": "Attached file"} for name in files]]
    if turn is not None:
        if not open_turn(root, turn, session_id):
            began = (_turn(root, turn) or {}).get("sessionId")
            return context_for(session_id, root=root) or (context_for(began, root=root) if began else "")
    elif live_turn(session_id, root=root):
        # The provider side of a running turn (the native agent, the Codex adapter) sees the same message
        # again with host context added; the broker already briefed this turn from the person's words.
        return context_for(session_id, root=root)
    reply = first_look.parse_reply(request)
    if reply:
        if reply.get("report") in {"brief", "first-look"} and author in {"person", None}:
            call_tool("intent.update", {"sessionId": session_id, "reply": request}, root=root, from_person=author == "person")
            current = load(session_id, root=root)
            if current:
                mark_turn(root, turn, current["id"])
                if _card_shown(read_record(session_id, root), current):
                    publish_card(session_id, card_for(current, root=root), root=root, emit=emit, seq=seq)
        return context_for(session_id, root=root)
    from .chat_work_team import HANDED_IN
    from .connected_sessions.runs import RESUME_NOTE
    if not request or not substantial(request) or request.startswith((RESUME_NOTE, HANDED_IN)):  # the last two are Neyvia's own: the turn goes on with its brief
        return context_for(session_id, root=root)
    brief = build(request, session_id, root=root, project=project, chat=chat, attachments=attachments, request_at=request_at)
    mark_turn(root, turn, brief["id"])
    # Cards that learn (card_sense.py): a card kind Paul kept removing or skipping for this kind of task is held back;
    # the brief still guides the work, only its card is not drawn.
    from . import card_sense
    task = card_sense.task_kind(request)
    card = card_for(brief, root=root)
    if not worth_a_card(read_record(session_id, root)):
        pass  # it only says the message back: the brief guides the work and no card is drawn
    elif root is None or card_sense.decide(root, "brief", task)["show"]:
        publish_card(session_id, card, root=root, emit=emit, seq=seq)
        if root is not None:
            card_sense.shown(root, session_id, str(card.get("id") or ""), "brief", task)
    else:
        card_sense.shown(root, session_id, str(card.get("id") or ""), "brief", task, held=True)

    def first_look_card(look_card):
        if root is not None and not card_sense.decide(root, "first-look", task)["show"]:
            card_sense.shown(root, session_id, str(look_card.get("id") or ""), "first-look", task, held=True)
            return
        publish_card(session_id, look_card, root=root, emit=emit, seq=seq + 1)
        if root is not None:
            card_sense.shown(root, session_id, str(look_card.get("id") or ""), "first-look", task)
    first_look.start(session_id, root=root, emit=first_look_card)
    return context_for(session_id, root=root)


def begin_connected(broker, run, request, options, cwd, message, emit, *, latest_seq=0):
    """One broker call covers Neyvia, Codex and Claude Code before their first tool."""
    import logging
    session = run.data.get("sessionId") or run.data["pendingSessionId"]
    try:
        history = _CHAT_CACHE.get(session, [])
        # These are Neyvia reports, not provider events. In particular a pending
        # report must never make _learn_session adopt a pending id as the real id.
        def report_event(event):
            broker._publish({**event, "runId": run.data["runId"]})
        note = begin_work(request, session, root=broker.root, project=cwd,
            chat=history, attachments=[{"name": image.get("name") or "Attached image", "note": "Image supplied with request"}
                                       for image in options.images], emit=report_event,
            seq=max(latest_seq, max((row.get("seq", 0) for row in history), default=0)),
            request_at=run.data.get("startedAt"),
            turn=run.data["runId"], author=getattr(options, "author", "person"))
        run.data["intentBriefId"] = (load(session, root=broker.root) or {}).get("id")
        return message + (CONTEXT_START + note if note else "")
    except Exception as exc:
        # A disk problem or malformed reply never prevents the first real tool.
        run.data["intentBriefError"] = type(exc).__name__
        logging.getLogger(__name__).warning("Intent brief unavailable: %s", type(exc).__name__)
        return message


def _bind_session(root, pending_session, session_id):
    """A newly created provider chat inherits its pending brief and reports."""
    if not pending_session or pending_session == session_id:
        return
    record = read_record(pending_session, root)
    if not record.get("brief") and not record.get("turn"):
        return
    path = path_for(session_id, root)
    pending_path = path_for(pending_session, root)
    with file_transaction(path):
        current = read_record(session_id, root)
        if current.get("brief"):
            return
        if record.get("brief"):
            record["brief"]["sessionId"] = session_id
        if record.get("firstLook"):
            record["firstLook"]["sessionId"] = session_id
        # The running turn moves with the chat, so its later routes find it under the real id.
        atomic_write_json(path, {**current, **record})
        atomic_write_json(pending_path, {"redirectSessionId": session_id})


def bind_session(root, pending_session, session_id):
    try:
        _bind_session(root, pending_session, session_id)
    except (OSError, ValueError):
        import logging
        logging.getLogger(__name__).warning("Intent state could not follow the new chat id")


def begin_pack(backend, body, result):
    """The installed harness's existing pack_context(query) is a real turn boundary."""
    request = str(body.get("query") or "")
    if not request:
        return {}
    try:
        note = begin_work(request, result["sessionId"], root=backend.root, project=body.get("cwd"))
        return {"intent": inspect(result["sessionId"], root=backend.root),
                "standingLines": [*result.get("standingLines", []), *([note] if note else [])]}
    except Exception as exc:
        return {"intent": {"error": type(exc).__name__, "blocksStart": False}}


def feed_plan(root, session_id, steps):
    """The existing agent-authored checklist supplies this brief's acceptance."""
    if not load(session_id, root=root) or not steps:
        return
    from .paul_intent_judge import brief_items
    done = brief_items("", checklist={"items": [{"doneWhen": row.get("doneWhen") or
                       row["step"]} for row in steps]})
    signals = policy("intent", "brief-policy")
    for item in done:
        item["check"] = _check_for(item["text"], signals)
    try:
        update(session_id, {"done": done}, root=root)
    except (OSError, ValueError):
        pass  # The checklist was already published; briefing cannot revoke it.


def prepare_context(request, session_id, *, root=None, project=None):
    """A legacy launcher's context cannot turn optional briefing into a gate."""
    try:
        request = request.split(CONTEXT_START, 1)[0]
        return begin_work(request, session_id, root=root, project=project)
    except (OSError, ValueError, ImportError) as exc:
        return 'M Intent brief unavailable ' + json.dumps(type(exc).__name__) + '; work can start.'
