"""Compile data-only shortcut chapters from a sacrificial window's observations."""

from __future__ import annotations

import json
import re
from collections import Counter

from ....cua_adaptation import Adaptation
from ...manuals import cl_to_manual, manual_to_cl, render_chapter
from ..maker import chapter
from ..surface import digest
from .filters import checksum

PARTS = {
    "labels": ("labels",),
    "effects": ("effects",),
    "both": ("labels", "effects"),
    "checks": ("labels", "effects", "checks"),
}
KEY = re.compile(r"(?:(?:Ctrl|Alt|Shift|Meta)\+){0,3}[A-Za-z0-9]{1,14}")


def first(capture):
    controls = []
    for row in capture["surface"]["tree"]:
        role = row["role"]
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,50}", role):
            continue
        if role in {"QToolButton", "QPushButton", "QMenuBar", "QComboBox"}:
            controls.append(
                {
                    "role": "Button" if "Button" in role else role[1:],
                    "className": role,
                    "automationId": row["id"],
                    "actions": ["click"],
                }
            )
        elif "Edit" in role:
            controls.append(
                {
                    "role": "Edit",
                    "className": role,
                    "automationId": row["id"],
                    "actions": ["input"],
                }
            )
    observed = Adaptation.chapter(None, {"processName": capture["name"]}, controls)
    return render_chapter(
        observed, {}, layer="computer-use", tool_metadata={}, source_version="1.1"
    )


def _panes(state):
    return [p["role"] for p in state["panels"]]


def _buffer(state):
    return next((p["text"] for p in state["panels"] if not p["readOnly"]), None)


def _literal(s):
    if not isinstance(s, str) or len(s) > 300:
        raise ValueError("Expected bounded display text")
    return json.dumps(s, ensure_ascii=True)


def difference(before, after):
    changes = []
    if _panes(before) != _panes(after):
        changes.append("visible " + ", ".join(map(_literal, _panes(after))))
    if _buffer(before) != _buffer(after) and _buffer(after) is not None:
        changes.append("editable text " + _literal(_buffer(after)))
    for title, old, new in [("on", before, after), ("off", after, before)]:
        keys = [s for s in new["checked"] if s not in old["checked"]]
        if keys:
            changes.append(title + " " + ", ".join(map(_literal, keys)))
    return ", ".join(changes)


def parts(capture):
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,39}", capture["name"]):
        raise ValueError("Invalid app name")
    start = capture["initial"]
    menu = capture["surface"]["menu"]
    if len(menu) > 384 or not 1 <= len(capture["events"]) <= 64:
        raise ValueError("Expected a bounded observation")
    names = {}
    for row in menu:
        if row["enabled"] and row["key"]:
            names.setdefault(row["key"], []).append(" > ".join(row["path"]))
    paths = {}
    for event in capture["events"]:
        path = tuple(event["keys"])
        if (
            not 1 <= len(path) <= 2
            or len(path) != len(event["states"])
            or path in paths
        ):
            raise ValueError("Invalid replay")
        if any(not KEY.fullmatch(k) or len(names.get(k, [])) != 1 for k in path):
            raise ValueError("Missing or ambiguous shortcut")
        if len(path) == 2 and paths.get(path[:1]) != event["states"][0]:
            raise ValueError("Changed first step")
        paths[path] = event["states"][-1]
    labels = []
    effects = []
    if _buffer(start) is not None:
        effects.append(
            "On a separate document starting with " + _literal(_buffer(start))
        )
    checks = []
    for keys, state in paths.items():
        key = keys[0]
        if len(keys) == 1:
            change = difference(start, state)
            if not change:
                continue
            labels.append(_literal(names[key][0]) + " → " + key)
            effects.append(key + " → " + change)
        elif keys[0] == keys[1]:
            if state == start and paths[(key,)] != start:
                checks.append(
                    f"{key} twice restored the initial display. Check the menu tick before repeating."
                )
        elif keys[::-1] in paths and state != paths[keys[::-1]] and keys < keys[::-1]:
            other = paths[keys[::-1]]
            one = difference(start, state) or "unchanged"
            two = difference(start, other) or "unchanged"
            if one != two:
                checks.append(f"{key} then {keys[1]} → {one}. Reversing them → {two}.")
    if not labels:
        raise ValueError("No visible effects")
    return {"labels": labels, "effects": effects, "checks": checks}


def render(parts, mode):
    if not mode:
        return ""
    return "\n".join(line for section in PARTS[mode] for line in parts[section])


def candidates(capture):
    blocks = parts(capture)
    return {
        "none": "",
        "first": first(capture),
        **{mode: render(blocks, mode) for mode in PARTS},
    }


def source(capture, mode):
    if not mode:
        return ""
    name = capture["name"]
    manual = {
        "schema": "neyvia.manual.v1",
        "id": "shortcuts-" + name,
        "kind": "environment",
        "schemas": {},
        "chapters": {
            "overview": chapter(
                name + " keyboard actions", render(parts(capture), mode).splitlines()
            )
        },
    }
    text = manual_to_cl(manual, tool_metadata={})
    if cl_to_manual(text) != manual:
        raise ValueError("Lossy shortcut chapter")
    return text


def qualify(capture, reader, trials):
    """The host supplies paired app states. Never score a reader's self-assessment."""
    if not reader or not reader.isprintable():
        raise ValueError("Missing reader identity")
    references = candidates(capture)
    seen = set()
    goals = set()
    outcomes = set()
    wins = Counter({k: 0 for k in references})
    for row in trials:
        key, arm = row["goal"], row["arm"]
        if (
            arm not in references
            or (key, arm) in seen
            or key != digest([row["initial"], row["expected"]])
        ):
            raise ValueError("Duplicate or changed exercise")
        if row["reference"] != checksum(references[arm]):
            raise ValueError("Changed practice reference")
        if not row["expected"] or row["expected"] == row["initial"]:
            raise ValueError("Empty exercise")
        seen.add((key, arm))
        outcomes.add(digest(row["expected"]))
        goals.add(key)
        wins[arm] += int(row["observed"] == row["expected"])
    if (
        len(goals) != 8
        or len(outcomes) != 8
        or len(seen) != len(goals) * len(references)
    ):
        raise ValueError("Expected complete paired practice")
    minimum = max(4, wins["none"], wins["first"])
    chosen = None
    for v in sorted(("labels", "effects"), key=lambda k: len(references[k])):
        if wins[v] > minimum:
            chosen, minimum = v, wins[v]
    if wins["both"] > minimum:
        chosen, minimum = "both", wins["both"]
    if (
        chosen == "both"
        and wins["checks"] > minimum
        and references["checks"] != references["both"]
    ):
        chosen = "checks"
    return dict(
        schema="neyvia.shortcut.admission.v1",
        name=capture["name"],
        identity=capture["identity"],
        reader=reader,
        capture=digest(capture),
        trials=digest(trials),
        wins=dict(wins),
        new=chosen,
        source=source(capture, chosen),
    )
