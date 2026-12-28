"""Where every tool belongs, what discovery shows first, and one worked example for each tool (15 Dec 2026).

The data is config/neyvia_tool_map.json (categories, what search leaves out and why, which of two overlapping tools to
pick) and the rows of config/neyvia_tool_doors.json. Every route's tools_search and tools_describe answers from here:
the door calls first, then the exact tools with when to use each.
"""
from __future__ import annotations

import fnmatch
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from .tool_doors import door_of, table, tools_behind

CONFIG = Path(__file__).resolve().parents[2] / "config" / "neyvia_tool_map.json"
EXAMPLES = CONFIG.with_name("neyvia_tool_examples.json")
# What a tool with only optional inputs is about, first match.
SUBJECT = ("path", "paths", "file", "files", "query", "text", "url", "id", "sessionId", "project", "workId")


@lru_cache(maxsize=1)
def _map() -> dict[str, Any]:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def _fits(name: str, pattern: str) -> bool:
    return name.startswith(pattern) if pattern.endswith(".") and "*" not in pattern else fnmatch.fnmatchcase(name, pattern)


@lru_cache(maxsize=4096)
def category(name: str) -> str:
    """The category id a tool is in; '' when the map has no family for it (a mod's own tool)."""
    if door_of(name):
        return "doors"
    best, size = "", 0
    for identity, row in _map()["categories"].items():
        for family in row["families"]:
            if (name.startswith(family) or name == family.rstrip(".")) and len(family) > size:
                best, size = identity, len(family)
    return best or ("neyvia" if name.startswith("neyvia.") else "")


def door_for(name: str) -> str:
    """The door a tool's category sits behind, or ''."""
    return _map()["categories"].get(category(name), {}).get("door", "")


def category_name(name: str) -> str:
    found = category(name)
    return "Doors" if found == "doors" else _map()["categories"].get(found, {}).get("name", "Other")


@lru_cache(maxsize=4096)
def left_out(name: str) -> str:
    """Why search does not list this tool, or ''. It still runs when called by name."""
    for row in _map()["hidden"]:
        if name not in row.get("keep", ()) and any(_fits(name, pattern) for pattern in row["tools"]):
            return row["why"]
    return ""


def listed(name: str) -> bool:
    return not left_out(name)


@lru_cache(maxsize=1)
def _aliases() -> dict[str, tuple[str, ...]]:
    found: dict[str, list[str]] = {name: list(words) for name, words in _map().get("also", {}).items()}
    for door in table().values():
        for op in door["ops"]:
            found.setdefault(op["tool"][0], []).extend([op["do"], *op.get("say", ())])
    return {name: tuple(dict.fromkeys(words)) for name, words in found.items()}


def aliases(name: str) -> tuple[str, ...]:
    """Other words for a tool: its door row's phrases and the map's own."""
    return _aliases().get(name, ())


def everyday(name: str) -> bool:
    return name in tools_behind()


def when(name: str) -> str:
    """One line on which tool to pick where two overlap."""
    return _map()["prefer"].get(name, "")


@lru_cache(maxsize=1)
def _examples() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """(whole calls by tool, believable input values by tool family)."""
    found = {}
    for door in table().values():
        for op in door["ops"]:
            for tool in op["tool"][:1]:
                found.setdefault(tool, {**op.get("set", {}).get(tool, {}), **op["ex"]})
    written = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    return {**found, **written["calls"]}, written["inputs"]


def value(name: str, field: str, schema: dict[str, Any]) -> Any:
    """A believable value for one input of one tool, or None when nobody wrote one and the schema does not say."""
    families = _examples()[1]
    for family in sorted((key for key in families if name.startswith(key)), key=len, reverse=True):
        if field in families[family] and _accepts(schema, families[family][field]):
            return families[family][field]
    if schema.get("enum"):
        return schema["enum"][0]
    if "default" in schema:
        return schema["default"]
    inner = {key: value(name, key, (schema.get("properties") or {}).get(key) or {}) for key in schema.get("required") or []}
    return inner if schema.get("type") == "object" and None not in inner.values() else None


def example(name: str, schema: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """A real, short call of this tool that its own schema accepts, or None. With the schema, a tool without a written
    call gets one from the values of its needed inputs, or of the input it is about when none is needed."""
    written = _examples()[0].get(name)
    if schema is None:
        return written
    props = schema.get("properties") or {}
    if written is not None:  # a door row leaves out what the door fills itself, such as a request id
        rest = {field: value(name, field, props.get(field) or {}) for field in schema.get("required") or [] if field not in written}
        return {**written, **rest}
    wanted = list(schema.get("required") or []) or [field for field in SUBJECT if field in props][:1]
    call = {field: value(name, field, props.get(field) or {}) for field in wanted}
    return call if None not in call.values() and _accepts(schema, call) else None


def _accepts(schema: dict[str, Any], given: Any) -> bool:
    from jsonschema import Draft202012Validator
    return Draft202012Validator(schema).is_valid(given)


def door_call(name: str, query: str = "") -> dict[str, Any] | None:
    """The door call that reaches this exact tool, ready to send; the row closest to the words when two doors have it."""
    from .tool_intent import terms
    asked = set(terms(query))
    rows = [(door, op) for door, row in table().items() for op in row["ops"] if name == op["tool"][0]]
    if not rows:
        return None
    door, op = max(rows, key=lambda row: len(asked & {*terms(row[0]), *(word for phrase in (row[1]["do"], *row[1].get("say", ())) for word in terms(phrase))}))
    return {"tool": "neyvia." + door, "arguments": {"do": op["do"], **op["ex"]}}


def found(rows: list[dict[str, Any]], query: str = "", *, about: int = 200) -> dict[str, Any]:
    """Search results as an agent reads them: the door calls that do it, then the exact tools with when to use each."""
    doors, tools = [], []
    for row in rows:
        name = str(row.get("name") or "")
        if door_of(name):
            continue
        call = door_call(name, query)
        if call and len(doors) < 3:
            doors.append({**call, "uses": name})
        line = {key: row[key] for key in ("name", "learnedContrast") if row.get(key) not in (None, "")}
        line["description"] = str(row.get("description") or "")[:about]
        if when(name):
            line["when"] = when(name)
        line["category"] = category_name(name)
        if row.get("available") is False:
            line["available"] = False
            line["why"] = str(row.get("availabilityDetail") or "")[:160]
        tools.append(line)
    return {**({"doors": doors} if doors else {}), "tools": tools}


def search(rows: list[dict[str, Any]], query: str, limit: int, root: Any = None) -> dict[str, Any]:
    """What tools_search answers on every route: the doors, the tools, and what their manuals say is not built yet."""
    from .progressive_tools import cannot_yet, correction_lines
    from .tool_intent import rank
    query = str(query or "").strip()
    if not query:
        return {"categories": overview([str(row["name"]) for row in rows]), "next": "tools_search(query=what you want to do)"}
    hits = [{key: row[key] for key in ("name", "description", "available", "availabilityDetail") if key in row}
            for row in rank(rows, query, max(1, min(int(limit or 8), 20)))]
    result = {**found(correction_lines(root, hits) if root else hits, query), "next": "call a door as shown, or tools_describe(name) for an exact tool"}
    cannot = cannot_yet([row["name"] for row in hits])
    if cannot:
        result["cannotYet"] = cannot
        result["cannotYetNote"] = ("What these tools' manuals say is not built yet. Say so plainly (\"Not yet\") "
                                   "and offer what does work, rather than promising it.")
    return result


def describe(name: str, description: str, schema: dict[str, Any]) -> dict[str, Any]:
    """What tools_describe answers: what it is, when to pick it, one call that works, and the schema."""
    shown = example(name, schema)
    return {"name": name, "description": description, **({"when": when(name)} if when(name) else {}),
            **({"example": shown} if shown is not None else {}), **({"door": door_call(name)} if door_call(name) else {}),
            "inputSchema": schema}


def overview(have) -> list[dict[str, Any]]:
    """Every category with its size and door, for a search with no words."""
    rows = []
    for identity, row in _map()["categories"].items():
        names = [name for name in have if category(name) == identity and listed(name)]
        if names:
            rows.append({"category": row["name"], "tools": len(names), **({"door": "neyvia." + row["door"]} if row["door"] else {}),
                         "some": sorted(names, key=lambda name: (not everyday(name), name))[:4]})
    return rows
