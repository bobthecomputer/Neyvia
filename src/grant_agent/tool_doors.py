"""Eleven doors instead of a thousand tools (15 Dec 2026).

An agent meeting Neyvia faced 1,066 tools in 168 families and had called 301 of them since September. A door is named
for what the agent wants (look, find, change, run, check, make, remember, agents, plan, show, apps). It takes `do` (one
of its rows, an exact tool name, or plain words) with the inputs at the top level, picks the exact tool, reads inputs
sent under a near name or the wrong nesting, and passes the call on. The rows are config/neyvia_tool_doors.json.

A door grants nothing. `through` calls the exact tool by its own name through the route the caller already uses, so the
grants, approvals, action ids, effect checks and receipts are the ones that tool always had. `look` and `find` reach
tools that only read; a page screenshot is the one exception, with its output path left to Neyvia, the rule a read-only
run already has in neyvia_gateway.

What it never does: pick a target, recipient, path or amount the caller did not send. A path or address found in the
words of `do` is used for reading; for a change it comes back in the filled example to confirm.

`fit` is also what repairs a call to an exact name (`read_arguments`): only a call that would have been refused is
touched, and the answer says what was read as what.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from difflib import get_close_matches
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, NamedTuple

from .plain_names import plain_name

CONFIG = Path(__file__).resolve().parents[2] / "config" / "neyvia_tool_doors.json"
READ_DOORS = ("look", "find")
# Looking that writes only Neyvia's own proof picture, when the caller names no place for it.
OBSERVES = {"preview.screenshot": ("outputPath",)}
# What look and find may reach by exact name besides their own rows: read tools whose last word says they only read. A
# read class alone is not enough, because neyvia.program.run and the model judges carry it too.
READING = frozenset("state status list read get stat info inspect observe history log receipt search find timeline overview summary "
                    "recap stats board index library commands describe files sessions windows tasks runs feed catalog".split())
# Words that say nothing about which job is meant; the inputs decide.
ANY_VERB = frozenset("read open see view show get look check make create do run use find search list give fetch load the a it this that file".split())
SEARCH = "neyvia.tools.search"
# A refusal that carries its own checked neyvia.cl call is run at once, except where the person decides first.
PERSON_FIRST = ("neyvia.update.", "neyvia.system_prompts.", "neyvia.settings.", "neyvia.connections.", "neyvia.mods")
WRAPPERS = ("arguments", "args", "inputs", "input", "params", "parameters", "with", "options", "payload", "data")
DO_NAMES = ("do", "action", "op", "operation", "what", "command_name")

# Names agents use for the same input. A name moves only when the tool has exactly one of the others free.
SAME = (("path", "file", "filepath", "filename", "source", "src", "location"), ("paths", "files", "filepaths", "filelist"),
        ("folder", "dir", "directory", "cwd", "workdir", "repo", "project"), ("url", "link", "address", "href", "uri", "page"),
        ("query", "q", "search", "term", "terms", "keywords", "pattern", "question", "request"),
        ("text", "message", "body", "content", "msg", "words", "detail"),
        ("prompt", "brief", "task", "instructions", "instruction", "description", "goal", "request", "want", "subject"),
        ("title", "name", "label", "headline"), ("limit", "max", "count", "maxresults", "top", "n", "size"),
        ("timeoutseconds", "timeout", "seconds", "timeoutms", "waitseconds"),
        ("out", "output", "outputpath", "outpath", "dest", "destination", "saveto", "to", "target"),
        ("reason", "why", "intent"), ("lines", "code", "program", "script"), ("image", "picture", "img", "path", "file"),
        ("question", "ask"), ("proposal", "choice", "proposed", "proposedchoice", "recommended", "recommendation"),
        ("options", "choices"), ("claim", "statement", "summary"), ("app", "application", "program"),
        ("agent", "harness", "app"), ("edits", "changes", "replacements"), ("steps", "plan", "items", "todos", "tasks"))
ENUM_WORDS = {"claude": "claude-code", "claude code": "claude-code", "gpt": "codex", "openai": "codex", "done": "completed",
              "complete": "completed", "todo": "pending", "doing": "in_progress", "in progress": "in_progress",
              "active": "in_progress", "png": "image", "info": "info", "warn": "warning", "web": "web-page"}
SMALL = {"a", "an", "the", "to", "of", "in", "on", "for", "with", "my", "is", "it", "and", "or", "from", "neyvia", "this", "that", "me", "i"}
WRITTEN = {"brief", "content", "body"}  # two leftover words of `do` are not a brief or a fact worth keeping
# A row named by one of these says what to do; the nouns around it only say to what.
VERBS = {"stop", "cancel", "archive", "wait", "send", "read", "rename", "move", "delete", "undo", "open", "close", "pause", "resume"}
# Words alone start a change only when they order it: "make a lamp model" does, "lamp model status" does not.
ORDER = VERBS | set("""make create generate build draw write design compose produce render start spawn delegate launch run tell ask
    remind remember save store keep learn add append set schedule copy trash remove edit change update improve rephrase rewrite amplify
    hand post notify show claim reserve lock release publish animate cut convert combine merge pack narrate record turn give try
    draft plan click type press fill select submit go navigate reload restart install register record mark pin restore apply""".split())
POLITE = set("please can could you i we will want need to now lets let us kindly just then a an the new me my".split())
LINK = {"of", "for", "to", "about", "with", "from", "named", "called"}
# Never read loosely: what a call may do, and where it goes.
EXACT_FIELDS = re.compile(r"permission|access|approv|confirm|consent|scope|grant", re.I)
PATHS = {"path", "image", "file", "video", "source", "from", "model", "place", "dir", "folder", "project", "repo", "before",
         "after", "reference", "candidate", "input", "voice", "bed"}
_URL = re.compile(r"https?://[^\s\"'<>]+", re.I)
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|\.{0,2}/|~/)[^\s\"'<>|]+|(?<![\w./\\-])[\w./\\-]+\.[A-Za-z][A-Za-z0-9]{1,5}\b")
_UNIT = {"ms": .001, "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1, "m": 60, "min": 60, "mins": 60, "minute": 60,
         "minutes": 60, "h": 3600, "hr": 3600, "hour": 3600, "hours": 3600}


# --------------------------------------------------------------------------- the rows

@lru_cache(maxsize=1)
def table() -> dict[str, dict[str, Any]]:
    doors = json.loads(CONFIG.read_text(encoding="utf-8"))["doors"]
    for door in doors.values():
        for op in door["ops"]:
            op["phrases"] = [_plain(phrase) for phrase in (op["do"], *op.get("say", ()))]
            op["words"] = {word.rstrip("s") for phrase in (*op["phrases"], *(_plain(re.sub(r"[._]", " ", tool)) for tool in op["tool"])) for word in phrase.split()} - SMALL
        for op in door["ops"]:  # a word only this job has says more than one half the door shares
            op["share"] = {word: 1 / sum(word in other["words"] for other in door["ops"]) for word in op["words"]}
    return doors


class Row(NamedTuple):
    """A tool as a route lists it, with the names a registered spec has."""
    name: str
    description: str
    input_schema: dict[str, Any]
    mutability_class: str
    aliases: tuple[str, ...] = ()


def listed_specs(rows: list[dict[str, Any]]) -> dict[str, Row]:
    """The catalogue rows of the Claude Code mod and the packs (neyviaName, inputSchema, mutability) as specs."""
    return {row["neyviaName"]: Row(row["neyviaName"], row["description"], row["inputSchema"], row.get("mutability") or "external_action")
            for row in rows}


def may_look(door: str, tool: str, spec) -> bool:
    """Whether a read door may reach this tool: one of its own rows, or a read tool that only reads."""
    if any(tool in op["tool"] for op in table()[door]["ops"]):
        return spec.mutability_class == "read" or tool in OBSERVES
    return spec.mutability_class == "read" and tool.rsplit(".", 1)[-1] in READING


def door_of(name: str) -> str:
    """'look' for neyvia.look, '' for any other tool."""
    short = str(name or "").removeprefix("neyvia.")
    return short if name.startswith("neyvia.") and short in table() else ""


def welcome() -> str:
    """What a new session reads about the doors. Kept beside the pack's server, which is standard library only."""
    import runpy
    page = runpy.run_path(str(CONFIG.parents[1] / "plugins/neyvia-core/mcp/parity.py"))
    return page["INTRO"] + page["HABITS"]


def tool_names() -> list[str]:
    return ["neyvia." + name for name in table()]


@lru_cache(maxsize=1)
def tools_behind() -> dict[str, str]:
    """Exact tool -> the door call that reaches it, e.g. 'change(do="move")'."""
    found: dict[str, str] = {}
    for name, door in table().items():
        for op in door["ops"]:
            for tool in op["tool"]:
                found.setdefault(tool, f'{name}(do="{op["do"]}")')
    return found


def described(name: str) -> tuple[str, dict[str, Any]]:
    """The text and schema an agent reads for one door."""
    door = table()[name]
    rows = ", ".join(op["do"] for op in door["ops"])
    text = (f"{door['about']} `do` picks the job: {rows}. Plain words work too, and so does an exact tool name. Put the "
            "inputs beside `do`; a missing one is named back with a filled example.")
    fields = {key: {"type": "array" if key in {"plan", "files"} else "string", "description": value} for key, value in door["fields"].items()}
    for key in fields:
        if fields[key]["type"] == "array":
            fields[key]["items"] = {}
    return text, {"type": "object", "properties": {"do": {"type": "string", "description": "A job above, or plain words"}, **fields},
                  "additionalProperties": True}


def specs(spec_type) -> list[Any]:
    """The doors as registered tools. Only the read doors are declared read; the rest carry the strictest class, so a
    path that does not know doors treats them as a change."""
    rows = []
    for name in table():
        text, schema = described(name)
        rows.append(spec_type(name="neyvia." + name, description=text, category="doors", input_schema=schema,
                              mutability_class="read" if name in READ_DOORS else "external_action",
                              capabilities=("door." + name,), parallel_safe=name in READ_DOORS))
    return rows


def registry_handler(registry, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """A door called on the bare registry, past the gateway's grants: reading is passed on, a change is not."""
    def call(tool, args):
        if registry._specs[tool].mutability_class != "read":
            return {"ok": False, "status": "use_gateway", "error": f"{tool} changes something: call it through the Neyvia gateway."}
        from .native_access import project_addon_refusal
        if refused := project_addon_refusal(getattr(getattr(registry, "service", None), "root", registry.root), tool):
            return {"ok": False, "status": "approval_required", "error": refused}
        return registry._call(tool, args)
    return through("neyvia." + name, arguments, call, registry._specs)


# --------------------------------------------------------------------------- words and names

def _plain(text: Any) -> str:
    return " ".join(re.sub(r"[_\-]+", " ", re.sub(r"[^\w\s./:\\-]", " ", str(text or "").lower())).split())


def _letters(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def resolve_name(name: Any, have) -> str:
    """The exact tool a name means when only its separators, case or the neyvia. prefix differ; '' when none or two do."""
    text = str(name or "").strip()
    text = re.sub(r"^mcp__.*?__", "", text)
    if text in have:
        return text
    if "neyvia." + text in have:
        return "neyvia." + text
    wanted = _letters(text)
    if not wanted or " " in text:
        return ""
    found = _by_letters(tuple(sorted(have))).get(wanted.removeprefix("neyvia") or wanted, ())
    return found[0] if len(found) == 1 else ""


@lru_cache(maxsize=8)
def _by_letters(have: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    found: dict[str, tuple[str, ...]] = {}
    for name in have:
        key = _letters(name.removeprefix("neyvia."))
        found[key] = found.get(key, ()) + (name,)
    return found


def nearest(name: Any, have, limit: int = 3) -> list[str]:
    """Real tools a wrong name may have meant: close spellings first, then tools that share most of its words."""
    text = _plain(re.sub(r"^mcp__.*?__", "", str(name or ""))).replace(".", " ").removeprefix("neyvia ")
    names = {_plain(row).replace(".", " ").removeprefix("neyvia "): row for row in have}
    close = get_close_matches(text, names, n=limit, cutoff=0.72)
    words = set(text.split())
    shared = sorted((row for row in names if words & set(row.split())),
                    key=lambda row: (-len(words & set(row.split())) / len(words | set(row.split())), row))
    return [names[row] for row in dict.fromkeys([*close, *shared])][:limit]


def unknown(name: Any, have) -> str:
    """What to answer a name no tool has."""
    near = nearest(name, have)
    return (f"No tool is named {str(name)[:120]!r}. " + ("Nearest: " + ", ".join(near) + ". " if near else "")
            + "tools_search finds tools by what they do.")


# --------------------------------------------------------------------------- the inputs

def _types(schema: dict[str, Any]) -> tuple[str, ...]:
    kind = schema.get("type")
    return tuple(kind) if isinstance(kind, list) else (kind,) if kind else ()


def _says(schema: dict[str, Any]) -> str:
    """A field's type in words."""
    if schema.get("enum"):
        return "one of " + ", ".join(json.dumps(item, ensure_ascii=False) for item in schema["enum"][:24])
    kind = next(iter(_types(schema)), "")
    if kind == "array":
        item = schema.get("items") or {}
        inner = item.get("required") or list(item.get("properties") or {})[:4]
        return "list of " + ("{" + ", ".join(inner) + "}" if inner else {"string": "text", "integer": "whole numbers", "number": "numbers"}.get(
            next(iter(_types(item)), ""), "values"))
    if kind == "object":
        inner = schema.get("required") or list(schema.get("properties") or {})[:6]
        return "object" + (" {" + ", ".join(inner) + "}" if inner else "")
    return {"string": "text", "integer": "whole number", "number": "number", "boolean": "true or false"}.get(kind, "value")


def _value(field: str, value: Any, schema: dict[str, Any], notes: list[str], reads: bool) -> Any:
    """One value in the shape its field asks for. Only the form changes, never the content."""
    types = _types(schema)
    if isinstance(value, str) and types and "string" not in types:
        text = value.strip()
        if {"array", "object"} & set(types) and text[:1] in "[{":
            try:
                return _value(field, json.loads(text), schema, notes, reads)
            except ValueError:
                pass
        if {"integer", "number"} & set(types):
            time = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([a-z]+)", text.lower())
            lower = field.lower()
            if time and time[2] in _UNIT and re.search(r"second|minute|ms$|dur", lower):
                seconds = float(time[1]) * _UNIT[time[2]]
                amount = seconds * 1000 if lower.endswith("ms") else seconds / 60 if "minute" in lower else seconds
                notes.append(f"{field} {value!r} as {amount:g}")
                return int(amount) if "integer" in types or amount.is_integer() else amount
            try:
                number = float(text)
                return int(number) if number.is_integer() else number
            except ValueError:
                return value
        if "boolean" in types and text.lower() in {"true", "yes", "on", "false", "no", "off"}:
            return text.lower() in {"true", "yes", "on"}
    if "array" in types:
        item = schema.get("items") if isinstance(schema.get("items"), dict) else {}
        if isinstance(value, dict) and not (set(value) == {"item"}):
            notes.append(f"{field} as a list of one")
            value = [value]
        elif not isinstance(value, (list, dict)):
            rows = [row for row in re.split(r"\r?\n", value) if row.strip()] if isinstance(value, str) and "object" in _types(item) else [value]
            notes.append(f"{field} as a list")
            value = rows
        if isinstance(value, list) and "object" in _types(item):
            value = _rows(field, value, item, notes)
        elif isinstance(value, list) and _types(item) and not isinstance(schema.get("items"), bool):
            value = [_value(field, row, item, notes, reads) if not isinstance(row, (dict, list)) else row for row in value]
        return value
    if isinstance(value, list) and len(value) == 1 and types and not {"array", "object"} & set(types):
        notes.append(f"{field} as its one item")
        value = value[0]
    if "string" in types and isinstance(value, (int, float)) and not isinstance(value, bool) and not {"integer", "number"} & set(types):
        value = str(value)
    if schema.get("enum") and value not in schema["enum"] and isinstance(value, str):
        names = {_plain(row): row for row in schema["enum"] if isinstance(row, str)}
        wanted = _plain(value)
        found = names.get(wanted)
        if found is None and not EXACT_FIELDS.search(field):
            found = names.get(_plain(ENUM_WORDS.get(wanted, "")))
            near = get_close_matches(wanted, names, n=2, cutoff=0.8)
            if found is None and len(near) == 1:
                found = names[near[0]]
        if found is not None:
            if found.lower() != value.lower():
                notes.append(f"{field} {value!r} as {found!r}")
            return found
    if reads and isinstance(value, (int, float)) and not isinstance(value, bool):
        high = schema.get("maximum")
        if isinstance(high, (int, float)) and value > high and re.search(r"limit|max|count|chars|seconds", field, re.I):
            notes.append(f"{field} {value} as its most, {high}")
            return high
    return value


def _rows(field: str, value: list[Any], item: dict[str, Any], notes: list[str]) -> list[Any]:
    """Text rows for a list of objects (a checklist sent as lines): each line is the object's first required text."""
    props = item.get("properties") or {}
    required = item.get("required") or []
    main = next((key for key in [*required, *props] if "string" in _types(props.get(key) or {}) and not (props[key] or {}).get("enum")), None)
    if main is None:
        return value
    rows, changed = [], False
    for row in value:
        if isinstance(row, str):
            mark = re.match(r"^\s*+(?:[-*]\s*|\d+[.)]\s*)?(?:\[(x|X| |~)\]\s*)?(.*\S)", row)
            new = {main: mark[2] if mark else row}
            if "status" in props:
                state = {"x": "completed", "X": "completed", "~": "in_progress"}.get(mark[1] if mark else "", "pending")
                new["status"] = state if state in ((props["status"] or {}).get("enum") or [state]) else (props["status"].get("enum") or [""])[0]
            row, changed = new, True
        elif isinstance(row, dict):
            for key in [key for key in row if key not in props]:
                target = _other_name(key, props, row)
                if target:
                    row = {**{name: val for name, val in row.items() if name != key}, target: row[key]}
                    changed = True
            if "status" in props:
                state = row.get("status") if "status" in row else "pending" if "status" in required else None
                if state is not None:
                    row = {**row, "status": _value("status", state, props["status"], [], False)}
        rows.append(row)
    if changed:
        notes.append(f"{field} rows as {{{', '.join(required or [main])}}}")
    return rows


def _other_name(key: str, props: dict[str, Any], taken) -> str:
    """The one free field a wrong name means, or ''."""
    letters = _letters(key)
    free = {name: _letters(name) for name in props if name not in taken}
    same = [name for name, text in free.items() if text == letters]
    if len(same) == 1:
        return same[0]
    for group in SAME:
        if letters in group:
            found = [name for name, text in free.items() if text in group]
            if len(found) == 1:
                return found[0]
    if letters.endswith("id") and letters != "requestid":
        ids = [name for name, text in free.items() if text.endswith("id") and text != "requestid"]
        if len(ids) == 1:
            return ids[0]
    near = get_close_matches(letters, free.values(), n=2, cutoff=0.86)
    found = [name for name, text in free.items() if near and text == near[0]]
    return found[0] if len(near) == 1 and len(found) == 1 else ""


def fit(spec, given: dict[str, Any], *, op: dict[str, Any] | None = None, words: str = "", do: str = "", door: bool = False) -> tuple[dict[str, Any], list[str], list[str]]:
    """(arguments, what was read as what, names the tool does not have) for one call. `door` also fills what a door row
    says it fills; a repair of an exact call never adds a value."""
    op = op or {}
    if op.get("unless") in given:  # two ways to name one thing: with toolId, id is the parent chat
        op = {key: value for key, value in op.items() if key not in {"as", "need"}}
    schema = spec.input_schema
    props = schema.get("properties") or {}
    required = [*(schema.get("required") or []), *op.get("need", ())]
    reads = spec.mutability_class == "read" or spec.name in OBSERVES
    notes: list[str] = []
    given = dict(given)
    for key in WRAPPERS:
        value = given.get(key)
        if key in props or value is None:
            continue
        if isinstance(value, str) and value.strip()[:1] == "{":
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if isinstance(value, dict):
            given.pop(key)
            for name, inner in value.items():
                given.setdefault(name, inner)
            notes.append(f"{key}.* at the top level")
    named = {key: target for key, target in (op.get("as") or {}).items() if target in props}
    args: dict[str, Any] = {}
    left: list[str] = []
    for key, value in given.items():
        target = named.get(key)
        if target and target not in given and target not in args and (key not in props or target in required):
            args[target] = value
            if _letters(key) != _letters(target):
                notes.append(f"{key} as {target}")
        elif key in props:
            args[key] = value
        else:
            left.append(key)
    strangers = []
    for key in left:
        target = _other_name(key, props, {**args, **{name: 1 for name in given if name in props}})
        if not target:
            inside = [name for name, part in props.items() if "object" in _types(part) and key in (part.get("properties") or {})]
            if len(inside) == 1 and isinstance(args.get(inside[0], {}), dict):
                args[inside[0]] = {**args.get(inside[0], {}), key: given[key]}
                notes.append(f"{key} inside {inside[0]}")
                continue
            strangers.append(key)
            continue
        args[target] = given[key]
        if _letters(key) != _letters(target):
            notes.append(f"{key} as {target}")
    for key in list(args):
        if args[key] is None and key not in (schema.get("required") or []):
            args.pop(key)  # null means "not given" for an optional input
            continue
        value = args[key]
        if key == "timeoutSeconds" and "timeout" in given and isinstance(value, (int, float)) and value >= 1000:
            args[key] = value = round(value / 1000)
            notes.append("timeout in milliseconds as seconds")
        if key == "timeoutMs" and "timeout" in given and isinstance(value, (int, float)) and 0 < value < 1000:
            args[key] = value = int(value * 1000)
            notes.append("timeout in seconds as milliseconds")
        args[key] = _value(key, value, props[key], notes, reads)
    if door:
        field = op.get("text")
        if words and field in props and args.get(field) in (None, "") and (reads or field not in WRITTEN or len(words.split()) > 2):
            args[field] = _value(field, words, props[field], notes, reads)
        if words and reads:
            for name, found in (("url", _URL.search(words)), ("path", _PATH.search(words)), ("image", _PATH.search(words))):
                if name in props and name in required and not args.get(name) and found:
                    args[name] = found.group(0).rstrip(".,;)")
                    notes.append(f"{name} from the words of do")
        for name, value in (op.get("set") or {}).get(spec.name, {}).items():
            args.setdefault(name, value)
        for name in required:
            # "click" or "dark mode" already says which one of a closed list is meant.
            closed = {str(row).lower(): row for row in (props.get(name) or {}).get("enum") or ()}
            said = {closed[word] for word in _plain(do).split() if word in closed}
            if args.get(name) in (None, "") and len(said) == 1:
                args[name] = said.pop()
                notes.append(f"{name} {args[name]!r} from do")
        if op.get("name"):
            name, source = op["name"]
            if not args.get(name) and isinstance(args.get(source), str):
                args[name] = plain_name(args[source], lambda text: "-".join(re.findall(r"[a-z0-9]+", text.lower())[:5])[:60], fallback="item", limit=60)
                notes.append(f"{name} made from {source}: {args[name]}")
        make = op.get("request") or ("requestId" if "requestId" in (schema.get("required") or []) else "")
        if make and not args.get(make) and all(args.get(name) not in (None, "") for name in required if name != make):
            args[make] = _request_id(spec.name, args)
    return args, notes, strangers


_REQUESTS: dict[str, tuple[str, float]] = {}
_REQUESTS_LOCK = threading.Lock()


def _request_id(tool: str, args: dict[str, Any]) -> str:
    """An id for a call that came without the one its tool needs. The same call within ten minutes keeps its id, so a
    repeat after a lost answer is answered from the first one; later it is a new wish."""
    key = hashlib.sha256(json.dumps([tool, args], sort_keys=True, default=str).encode()).hexdigest()
    with _REQUESTS_LOCK:
        now = time.monotonic()
        for old in [name for name, (_, at) in _REQUESTS.items() if now - at > 600]:
            _REQUESTS.pop(old)
        identity = _REQUESTS.get(key, ("door-" + uuid.uuid4().hex[:16],))[0]
        _REQUESTS[key] = (identity, now)
    return identity


def problem(spec, args: dict[str, Any], need=()) -> tuple[list[str], str]:
    """(missing fields, what else is wrong) before a call is sent; ([], '') when it can run."""
    from jsonschema import Draft202012Validator
    from .native_arguments import normalize
    from .native_tools import EMPTY_ALLOWED, _validation_detail
    schema = spec.input_schema
    args = normalize(schema, dict(args))
    missing = [name for name in dict.fromkeys([*(schema.get("required") or []), *need])
               if args.get(name) is None or args.get(name) == "" and (spec.name, name) not in EMPTY_ALLOWED]
    if missing:
        return missing, ""
    error = next(Draft202012Validator(schema).iter_errors(args), None)
    if error is None:
        return [], ""
    where = ".".join(map(str, error.absolute_path))
    return [], (f"{where}: " if where else "") + (_validation_detail(error) or f"breaks the rule {error.validator}")


def read_arguments(spec, arguments: Any) -> tuple[Any, list[str]]:
    """The arguments of an exact call, repaired only when they would have been refused. Nothing is invented or dropped:
    when the repaired call would still be refused, the caller's own arguments go on and get the tool's own refusal."""
    if not isinstance(arguments, dict) or spec is None or not arguments or os.environ.get("NEYVIA_TOOL_REPAIR", "1") == "0":
        return arguments, []
    try:
        missing, wrong = problem(spec, arguments)
        strange = [key for key in arguments if key not in (spec.input_schema.get("properties") or {})]
        if not missing and not wrong and not strange:
            return arguments, []
        args, notes, strangers = fit(spec, arguments)
        if not notes or problem(spec, args) != ([], "") or strangers and (missing or wrong) and spec.input_schema.get("additionalProperties") is False:
            return arguments, []
    except Exception:  # noqa: BLE001 - a repair that fails leaves the call exactly as it came
        return arguments, []
    return {**args, **{key: arguments[key] for key in strangers if key in arguments}}, notes


def entering(spec, arguments: Any, folder: Any, own: Any = None) -> tuple[Any, list[str]]:
    """An exact call as it enters Neyvia: its inputs read as meant, its relative paths read from the caller's folder."""
    from .caller_paths import full_paths
    if spec is None or not isinstance(arguments, dict):
        return arguments, []
    arguments, notes = read_arguments(spec, arguments) if spec.name != "neyvia.cl" else (arguments, [])  # cl_repair reads a program's own forms
    arguments, places = full_paths(spec.name, spec.input_schema, arguments, folder, own)
    return arguments, [*notes, *places]


def noted(answer: Any, notes: list[str]) -> Any:
    """The answer of an exact call with what was read as what, inside the result the caller sees."""
    if not notes or not isinstance(answer, dict):
        return answer
    inner = answer.get("result")
    if isinstance(inner, dict):
        return {**answer, "result": {"readAs": notes, **inner}}
    if answer.get("ok") is False and isinstance(answer.get("error"), str):
        return {**answer, "error": answer["error"] + " (read " + "; ".join(notes) + ")"}
    return answer


# --------------------------------------------------------------------------- choosing

def _usable(op: dict[str, Any], have, given: dict[str, Any] | None = None) -> str:
    """The exact tool a row uses for this caller: the one its inputs pick, else the first the caller has."""
    for key, tool in (op.get("pick") or {}).items():
        if given and any(name in given for name in (key, *(k for k, v in (op.get("as") or {}).items() if v == key))) and tool in have:
            return tool
    return next((tool for tool in op["tool"] if tool in have), "")


def _ordered(text: str, op: dict[str, Any] | None = None) -> bool:
    """Whether the words tell Neyvia to do it: they start with a verb, or name the job and then its subject ("a 3D model of a lamp")."""
    plain = _plain(text).replace(":", " of ")
    words = plain.split()
    while words and words[0] in POLITE:
        words.pop(0)
    if words and words[0] in ORDER:
        return True
    starts = {plain, " ".join(words)}
    return any(start.startswith(phrase + " ") and start[len(phrase):].split()[0] in LINK for phrase in (op or {}).get("phrases", ()) for start in starts)


def _by_words(door: dict[str, Any], text: str, changes=()) -> tuple[dict[str, Any] | None, str]:
    """The row whose name or phrase is in the words, and the words left once it is taken out. The longest phrase counts
    most, then how many of the other words are that row's own: "helper wait result" is the wait, not a new helper."""
    op, rest, _ = _weighed(door, text, changes=changes)
    return op, rest


def _weighed(door: dict[str, Any], text: str, *, verbs: bool = True, changes=()) -> tuple[dict[str, Any] | None, str, float]:
    best, rest, size = None, text, 0
    plain = _plain(text)
    calm = not _ordered(text)  # words that order nothing are about a thing: a row that reads it is the better guess
    head = re.split(r"\s(?:" + "|".join(sorted(LINK)) + r")\s|:", plain, maxsplit=1)[0]  # what follows "helper to" is the subject, not the job
    asked = {word.rstrip("s") for word in re.split(r"[\s./\\-]+", head) if word}
    if job := next((op for op in door["ops"] if plain in op["phrases"]), None):  # before the plurals: a sprite is not "sprites", the sheet
        return job, "", 1000
    for op in door["ops"]:
        for phrase in op["phrases"]:
            if plain == phrase or plain.rstrip("s") == phrase.rstrip("s"):
                return op, "", 1000
            if phrase in VERBS and not verbs:
                continue
            one = phrase[:-1] if phrase.endswith("s") and not phrase.endswith("ss") else phrase
            found = one in plain and re.search(rf"(?<![\w]){re.escape(one)}s?(?![\w])", plain)
            named, share = [word.rstrip("s") for word in phrase.split()], op.get("share", {})
            weight = sum(4 + 6 * share.get(word, 1) for word in named) + 8 * sum(share.get(word, 0) for word in asked - set(named)) + (10 if phrase in VERBS else 5 if found and found.start() == 0 else 0) + len(phrase) / 100
            if found and calm and op["tool"][0] in changes:
                weight = weight + 6 if _ordered(text, op) else max(weight - 9, .5)
            if found and weight > size:
                best, size = op, weight
                # Words before the phrase say what to do ("search the web for X"); what follows is the subject.
                after = plain[found.end():].strip()
                rest = re.sub(r"^(?:for|about|of|on|to|that|with|named|called|from|in|at|:)\s+", "", after) if after else ""
                if not rest and after != ":":  # "make a low poly lamp 3D model": the subject came first
                    before = plain[:found.start()].split()
                    while before and before[0] in POLITE | ORDER | LINK:
                        before.pop(0)
                    while before and before[-1] in POLITE | LINK:
                        before.pop()
                    rest = " ".join(before)
                if rest:
                    start = text.lower().rfind(rest.split()[0])
                    rest = text[start:].strip() if start >= 0 and _plain(text[start:]) == rest else rest
    return best, rest, size


def _by_inputs(door: dict[str, Any], given: dict[str, Any], folder) -> dict[str, Any] | None:
    """The row a call means by what it carries: a file ending first, then the named input."""
    rows = {op["do"]: op for op in door["ops"]}
    for key in ("path", "file", "image", "source", "video", "filePath", "file_path", "files"):
        value = given.get(key)
        value = value[0] if isinstance(value, list) and value else value
        if isinstance(value, str) and value:
            ending = os.path.splitext(value.split("?")[0])[1].lower()
            found = next((op for op in door["ops"] if ending and ending in op.get("ext", ())), None)
            if found:
                return found
            if "folder" in rows and "file" in rows and not ending:
                from .caller_paths import on_other_server
                if not on_other_server(value, lambda: [folder] if folder else []) and os.path.isdir(os.path.join(folder or "", value)):
                    return rows["folder"]
            break
    letters = {_letters(key) for key, value in given.items() if value not in (None, "", [], {})}
    for rule in door["when"]:
        if _letters(rule["has"]) in letters or rule["has"] == "path" and letters & {"file", "filepath"}:
            return rows[rule["do"]]
    for rule in door["when"]:  # the same inputs under the other names their rows read: script for code, task for brief
        if any(_letters(other) in letters for other, field in (rows[rule["do"]].get("as") or {}).items() if field == rule["has"]):
            return rows[rule["do"]]
    return None


def choose(name: str, given: dict[str, Any], have, spec_rows, folder=None) -> dict[str, Any]:
    """What one door call means: {op, tool, words} to run, {menu} to list, {elsewhere} or {choices} to answer."""
    doors = table()
    door = doors[name]
    given = dict(given)
    do = ""
    for key in DO_NAMES:
        if isinstance(given.get(key), str) and given[key].strip() and (key == "do" or "do" not in given):
            do = given.pop(key) if key == "do" else given[key]
            if key != "do":
                probe = resolve_name(do, have) or _by_words(door, do)[0]
                if not probe:
                    do = ""
                    continue
                given.pop(key)
            break
    given.pop("do", None)
    flat = dict(given)
    for key in WRAPPERS:
        if isinstance(flat.get(key), dict):
            flat = {**flat.pop(key), **flat}
    do = " ".join(str(do).split())
    if not do and not flat or _plain(do) in {"help", "menu", "list jobs", "what can you do", "?"}:
        return {"menu": True}
    exact = resolve_name(do, have) if do and " " not in do else ""
    op = next((row for row in door["ops"] if exact in row["tool"]), None) if exact else None
    if exact and op is None and any(row["do"] == do.lower() for row in door["ops"]):
        exact = ""  # this door's own job of that name, not a tool of another door that shares it (mods)
    if exact and not door_of(exact):
        if op is not None and op["do"] == _plain(do):  # a job that shares its tool's name: what was sent still picks the tool
            exact = _usable(op, have, flat)
        return {"op": op, "tool": exact, "words": "", "given": given}
    changes = {tool for tool, spec in spec_rows.items() if spec.mutability_class != "read" and tool not in OBSERVES}
    op, words = _by_words(door, do, changes) if do else (None, "")
    hopped, said = "", _plain(do)  # once: a long text was cleaned again for every phrase of every door
    if op is None and do and not (set(said.split()) <= ANY_VERB and _by_inputs(door, flat, folder)):
        for other, rows in doors.items():  # the right job asked at the wrong door
            if other != name and any(said == phrase for row in rows["ops"] for phrase in row["phrases"]):
                op, hopped, words = next(row for row in rows["ops"] if said in row["phrases"]), other, ""
                break
        if op is None and name != "find":  # find searches with the words; every other door says whose job they name
            other, (row, rest, weight) = max(((other, _weighed(rows, do, verbs=False, changes=changes)) for other, rows in doors.items() if other != name), key=lambda found: found[1][2])
            tool = _usable(row, have, flat) if row is not None and weight >= 18 else ""  # more than one shared word
            if tool and (tool not in spec_rows or spec_rows[tool].mutability_class == "read"):
                op, hopped, words = row, other, rest
            elif tool:
                return {"door": other, "op": row, "tool": tool, "given": given}
    if op is None or op.get("generic"):
        told = {**({"url": _URL.search(do).group(0)} if _URL.search(do) and "url" not in flat else {}),
                **({"path": _PATH.search(do).group(0)} if not _URL.search(do) and _PATH.search(do) and "path" not in flat else {}), **flat}
        by = _by_inputs(door, told, folder)
        if by is not None:
            op, words = by, words if op is not None else do
    if op is not None:
        tool = _usable(op, have, {**flat, op["text"]: words} if words and op.get("text") else flat)
        if not tool:
            return {"elsewhere": op.get("elsewhere") or f"{op['do']} is not offered to this app.", "op": op}
        return {"op": op, "tool": tool, "words": words, "given": given, "hopped": hopped, "do": do}
    if not do:
        # No job named: what was sent says it ("a 3D model of an axe") when only one row's words are in it.
        do = next((str(flat[key]) for key in ("prompt", "description", "subject", "want", "task", "text", "query") if isinstance(flat.get(key), str)), "")
        named = [row for row in door["ops"] if _by_words({"ops": [row]}, do)[0] and _usable(row, have)] if do else []
        if len(named) == 1:
            return {"op": named[0], "tool": _usable(named[0], have), "words": "", "given": given}
        if named:
            return {"choices": [{"name": _usable(row, have), "do": row["do"]} for row in named[:4]]}
        if not do:
            return {"menu": True, "lost": True}
    rows = _ranked(do, have, spec_rows, name)
    if not rows:
        return {"menu": True, "lost": True}
    if _clear(do, rows, spec_rows):
        tool = rows[0]["name"]
        return {"op": next((row for row in door["ops"] if tool in row["tool"]), None), "tool": tool, "words": do, "given": given, "guessed": True,
                "choices": rows}
    if next((row for row in door["ops"] if row.get("generic") and _usable(row, have)), None) and name == "find":
        row = next(row for row in door["ops"] if row.get("generic"))
        return {"op": row, "tool": _usable(row, have), "words": do, "given": given}
    return {"choices": rows}


def _ranked(words: str, have, spec_rows, name: str) -> list[dict[str, Any]]:
    from .tool_intent import rank
    from .tool_map import door_for, listed
    rows = [{"name": tool, "description": spec_rows[tool].description, "aliases": list(getattr(spec_rows[tool], "aliases", ()) or ()),
             "category": ""} for tool in sorted(have) if tool in spec_rows and listed(tool)
            and (may_look(name, tool, spec_rows[tool]) if name in READ_DOORS else name not in ("change", "make") or spec_rows[tool].mutability_class != "read")]
    own = {tool for op in table()[name]["ops"] for tool in op["tool"]}
    near = [row for row in rows if row["name"] in own or door_for(row["name"]) == name]
    return rank(near, words, 3) or rank(rows, words, 3)


def _clear(words: str, rows: list[dict[str, Any]], spec_rows) -> bool:
    """One tool stands out for reading: the words name it (two of its own name's words, or the whole of a one-word name)."""
    from .tool_intent import terms
    if spec_rows[rows[0]["name"]].mutability_class != "read":
        return False
    asked = set(terms(words))
    def own(row):
        name = set(terms(row["name"].removeprefix("neyvia.").replace(".", " ").replace("_", " ")))
        return len(name & asked) if len(name & asked) >= min(2, len(name)) else 0
    return own(rows[0]) > max((own(row) for row in rows[1:]), default=0)


def seen(tool: str, arguments: Any) -> tuple[str, Any]:
    """A door call read from a chat's transcript, as the tools_call it stands for, so cards, recaps and measures name the
    tool that ran (a helper's card, not "agents"). Any other call, and one no row explains, comes back as it is."""
    name = str(tool or "")
    given = arguments if isinstance(arguments, dict) else {}
    if re.search(r"tools_(?:call|invoke)$|tools\.invoke$", name):
        inner, args = given.get("tool"), given.get("arguments")
        if door_of(str(inner or "")) and isinstance(args, dict):
            _, exact = seen(str(inner), args)
            return (name, exact) if exact is not args else (tool, arguments)
        return tool, arguments
    found = re.fullmatch(r"(mcp__(?:\w+_)?neyvia__|neyvia[._])(?:neyvia[._])?(\w+)", name)
    if not found or found[2] not in table():
        return tool, arguments
    every = {row for door in table().values() for op in door["ops"] for row in op["tool"]}
    meant = choose(found[2], given, every, {})
    op = meant.get("op") or {}
    exact = meant.get("tool") or ("neyvia." + given["do"].removeprefix("neyvia.") if re.fullmatch(r"[\w-]+(?:\.[\w-]+)+", str(given.get("do") or "")) else "")
    if not exact:
        return tool, arguments
    args = {(op.get("as") or {}).get(key, key): value for key, value in (meant.get("given") or {k: v for k, v in given.items() if k != "do"}).items()}
    if meant.get("words") and op.get("text"):
        args.setdefault(op["text"], meant["words"])
    return (found[1] if found[1].startswith("mcp__") else "neyvia.") + "tools_call", {"tool": exact, "arguments": args}


# --------------------------------------------------------------------------- answering

def _example(op: dict[str, Any] | None, spec, args: dict[str, Any], missing: list[str]) -> dict[str, Any]:
    """The caller's own inputs with the missing ones filled from a worked example."""
    from .tool_map import example
    shown = {**((op or {}).get("ex") or {})} or example(spec.name, spec.input_schema) or {}
    schema = spec.input_schema.get("properties") or {}
    filled = {key: value for key, value in args.items() if value not in (None, "")}
    for name in missing:
        filled[name] = shown[name] if name in shown else _stand_in(name, schema.get(name) or {})
    return filled


def _stand_in(name: str, schema: dict[str, Any]) -> Any:
    if schema.get("enum"):
        return schema["enum"][0]
    kind = next(iter(_types(schema)), "string")
    if kind == "array":
        return [_stand_in(name, schema.get("items") or {})]
    if kind == "object":
        return {key: _stand_in(key, (schema.get("properties") or {}).get(key) or {}) for key in schema.get("required") or []}
    if kind in {"integer", "number"}:
        return schema.get("minimum", 1)
    return kind == "boolean" or f"<{name}>"


def ask(name: str, op: dict[str, Any] | None, spec, args: dict[str, Any], missing: list[str], wrong: str, notes: list[str],
        unknown_names: list[str] = ()) -> dict[str, Any]:
    """Nothing ran: which inputs are needed, their type, and the same call filled in."""
    props = spec.input_schema.get("properties") or {}
    rows = [{"field": field, "type": _says(props.get(field) or {}),
             **({"about": props[field]["description"][:160]} if (props.get(field) or {}).get("description") else {})} for field in missing]
    call = {"do": op["do"] if op else spec.name.removeprefix("neyvia."), **_example(op, spec, args, missing)}
    if missing:
        said = f"{spec.name} needs " + ", ".join(f"{row['field']} ({row['type']})" for row in rows) + "."
    elif unknown_names:
        said = (f"{spec.name} has no input named " + ", ".join(unknown_names) + ". Its inputs: " + ", ".join(list(props)[:20]) + ".")
    else:
        said = f"{spec.name}: {wrong.rstrip('.')}."
    if wrong and not missing and not unknown_names:
        field = wrong.split(":")[0].split(".")[0]
        shown = (op or {}).get("ex") or {}
        if field in props and field in shown:
            call[field] = shown[field]
    return {"ok": False, "status": "inputs_needed", "used": spec.name, "error": said + " Nothing ran. The example is this call filled in: put your own values in and send it.",
            **({"missing": rows} if rows else {}), "example": {"tool": "neyvia." + name, "arguments": call}, **({"readAs": notes} if notes else {})}


def menu(name: str, have) -> dict[str, Any]:
    door = table()[name]
    rows = []
    for op in door["ops"]:
        tool = _usable(op, have)
        rows.append({"do": op["do"], "tool": tool, "example": {"do": op["do"], **op["ex"]}} if tool
                    else {"do": op["do"], "note": op.get("elsewhere") or "not offered to this app"})
    return {"ok": True, "status": "menu", "door": "neyvia." + name, "about": door["about"], "can": rows}


def recipe(tool: str, answer: Any) -> dict[str, Any] | None:
    """The checked neyvia.cl call a refusal carries, when it may run without the person deciding first."""
    from .cl_repair import enabled
    inner = answer
    for _ in range(3):
        if isinstance(inner, dict) and inner.get("status") == "cl_goal_required":
            recovery = inner.get("recovery") or {}
            lines = (recovery.get("arguments") or {}).get("lines")
            if enabled() and recovery.get("tool") == "neyvia.cl" and isinstance(lines, str) and not tool.startswith(PERSON_FIRST):
                return dict(recovery["arguments"])
            return None
        inner = inner.get("result") if isinstance(inner, dict) else None
    return None


def mark(answer: Any, used: str, notes: list[str], how: str = "") -> Any:
    """The answer with the exact tool it came from, and what was read as what, where the caller reads it."""
    extra = {"used": used, **({"readAs": notes} if notes else {}), **({"how": how} if how else {})}
    if not isinstance(answer, dict):
        return {**extra, "result": answer}
    inner = answer.get("result")
    if "ok" in answer and isinstance(inner, dict) and "receipt_path" not in answer and "schema" not in answer:
        return {**answer, "result": {**extra, **inner}, **({"used": used} if answer.get("ok") is False else {})}
    if "ok" in answer and isinstance(inner, str) and len(answer) <= 3:
        return {**answer, "result": f"used {used}" + (f"; read {'; '.join(notes)}" if notes else "") + "\n" + inner}
    return {**extra, **answer}


def through(tool_name: str, arguments: Any, call: Callable[[str, dict[str, Any]], Any], spec_rows, *, have=None,
            folder: str | None = None, search: Callable[[str, int], Any] | None = None) -> Any:
    """Run one door call. `call(tool, arguments)` is the caller's own route by exact name; `have` the names it offers."""
    name = door_of(tool_name)
    given = arguments if isinstance(arguments, dict) else {"do": arguments} if isinstance(arguments, str) else {}
    have = set(have if have is not None else spec_rows) - set(tool_names())
    if search is not None:
        have.add(SEARCH)
    meant = choose(name, given, have, spec_rows, folder)
    if meant.get("menu"):
        jobs = menu(name, have)
        return {**jobs, "ok": False, "error": f"It is not clear which job you mean, so nothing ran. Send neyvia.{name} again with one of these as do."} if meant.get("lost") else jobs
    if meant.get("door"):
        op = meant["op"]
        return {"ok": False, "status": "which_one", "error": f"That is a job for {meant['door']} ({meant['tool']}), so nothing ran. Put your own values in the example and send it.",
                "example": {"tool": "neyvia." + meant["door"], "arguments": {"do": op["do"], **op["ex"], **meant["given"]}},
                "jobs": ", ".join(row["do"] for row in table()[name]["ops"])}
    if meant.get("elsewhere"):
        return {"ok": False, "status": "not_here", "error": meant["elsewhere"]}
    if "tool" not in meant:
        return _pick(name, meant["choices"], spec_rows)
    tool, op, words, given = meant["tool"], meant.get("op"), meant["words"], meant["given"]
    if tool == SEARCH and search is not None:
        query = words or next((str(given[key]) for key in ("query", "q", "text", "what", "name") if given.get(key)), "")
        if not query:
            return menu(name, have)
        return mark(search(query, int(given.get("limit") or 5)), SEARCH, [])
    spec = spec_rows[tool]
    reads = spec.mutability_class == "read" or tool in OBSERVES
    if name in READ_DOORS and not may_look(name, tool, spec):
        door = tools_behind().get(tool)
        target, _, rest = door.partition("(") if door else ("run", "", "")
        op = next((row for row in table()[target]["ops"] if tool in row["tool"]), None)
        return {"ok": False, "status": "changes_something", "used": tool,
                "error": f"{name} only reads, and {tool} does more than that. Nothing ran. Send the example to {target}.",
                "example": {"tool": "neyvia." + target, "arguments": {"do": op["do"] if op else tool.removeprefix("neyvia."), **((op or {}).get("ex") or {}), **given}}}
    args, notes, strangers = fit(spec, given, op=op, words=words, do=meant.get("do", ""), door=True)
    if name in READ_DOORS:
        for field in OBSERVES.get(tool, ()):
            if args.pop(field, None):
                notes.append(f"{field} left to Neyvia (look saves only its own picture)")
    said = meant.get("do", "")
    if said and words and (not reads or (op or {}).get("order")) and not _ordered(said, op) and (not given or op.get("text") in args and op["text"] not in fit(spec, given, op=op)[0]):
        return _say_so(name, op, spec, args, said, have, spec_rows)
    if meant.get("hopped"):
        notes.insert(0, f"asked at {name}, done by {meant['hopped']}")
    missing, wrong = problem(spec, args, () if (op or {}).get("unless") in args else (op or {}).get("need", ()))
    if len(missing) > 1:  # what the door fills itself once the rest is there is not asked for
        own = {"requestId", (op or {}).get("request"), ((op or {}).get("name") or [None])[0]}
        missing = [field for field in missing if field not in own] or missing
    if meant.get("guessed") and (missing or wrong):
        return _pick(name, meant["choices"], spec_rows)
    if strangers and not reads and not missing and not wrong:
        return ask(name, op, spec, args, [], "", notes, strangers)
    if missing or wrong:
        told = {} if reads else _targets(words, missing)
        return _confirm(name, op, spec, {**args, **told}, missing, told, notes) if told else ask(name, op, spec, args, missing, wrong, notes)
    if strangers:
        notes.append("left out " + ", ".join(strangers) + f" ({tool} has no such input)")
    answer = call(tool, args)
    lines = recipe(tool, answer)
    if lines is not None:
        answer = call("neyvia.cl", lines)
        return mark(answer, tool, notes, "ran as its checked neyvia.cl call: " + lines["lines"].replace("\n", " | ")[:600])
    return mark(answer, tool, notes)


def _targets(words: str, missing: list[str]) -> dict[str, str]:
    """Paths and addresses named in the words of a change, for the inputs it still needs."""
    paths = [found.group(0).rstrip(".,;)") for found in _PATH.finditer(_URL.sub(" ", words or ""))]
    found = {}
    for field in missing:
        if field in {"url", "target"} and _URL.search(words or ""):
            found[field] = _URL.search(words).group(0)
        elif field in PATHS | {"to", "out"} and paths:
            found[field] = paths.pop(0)
    return found


def _confirm(name, op, spec, args, missing, told, notes):
    """A change whose target was only in the words: the call is ready, and the caller says it is the right one."""
    rest = [field for field in missing if field not in told]
    answer = ask(name, op, spec, args, rest, "", notes) if rest else {
        "ok": False, "status": "confirm_target", "used": spec.name, "example": {"tool": "neyvia." + name, "arguments": {"do": op["do"] if op else spec.name, **args}},
        "error": ""}
    answer["error"] = ((answer["error"] + " ") if answer["error"] else "") + (
        f"{spec.name} changes something, so " + ", ".join(f"{key} {value!r}" for key, value in told.items())
        + " read from your words was not used. Nothing ran. Send the example if it is right.")
    return answer


def _say_so(name, op, spec, args, said, have, spec_rows):
    """Words that name a change without ordering it: the call is ready, beside what else they may mean."""
    missing, _ = problem(spec, args, op.get("need", ()))
    others = [row for row in _ranked(said, have, spec_rows, name) if row["name"] != spec.name][:2]
    return {"ok": False, "status": "confirm_target", "used": spec.name,
            "error": f"Those words name {spec.name} without telling it to run, so nothing ran. Send the example to run it, or one of the choices.",
            "example": {"tool": "neyvia." + name, "arguments": {"do": op["do"], **_example(op, spec, args, missing)}},
            **({"choices": _pick(name, others, spec_rows)["choices"]} if others else {})}


def _pick(name: str, rows: list[dict[str, Any]], spec_rows) -> dict[str, Any]:
    from .tool_map import example
    shown = []
    for row in rows:
        spec = spec_rows[row["name"]]
        job = row.get("do") or next((op["do"] for op in table()[name]["ops"] if op["tool"][0] == row["name"]), "") or row["name"].removeprefix("neyvia.")
        ready = example(row["name"], spec.input_schema) or {key: _stand_in(key, (spec.input_schema.get("properties") or {}).get(key) or {})
                                         for key in spec.input_schema.get("required") or []}
        shown.append({"do": job, "for": re.split(r"(?<=[a-z)])[.:] ", spec.description)[0][:160], "example": {"do": job, **ready}})
    return {"ok": False, "status": "which_one", "error": f"It is not clear which job you mean, so nothing ran. Send neyvia.{name} again with one of these as do.",
            "choices": shown, "jobs": ", ".join(op["do"] for op in table()[name]["ops"])}
