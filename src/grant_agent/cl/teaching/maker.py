"""Learn reusable decision clauses from observed terminal screens, without task labels."""

from __future__ import annotations

import re
from itertools import combinations

from ..manuals import cl_to_manual, manual_to_cl
from .surface import explore


def segments(paths):
    """Align varying runs around a common, unique delimiter (e.g. lock and save)."""
    if len(set(map(len, paths))) == 1:
        return [[(key,) for key in column] for column in zip(*paths)]
    for anchor in paths[0]:
        if all(path.count(anchor) == 1 for path in paths):
            before = [p[: p.index(anchor)] for p in paths]
            after = [p[p.index(anchor) + 1 :] for p in paths]
            return segments(before) + [[(anchor,)] * len(paths)] + segments(after)
    return [paths]


def factor(fields, outputs):
    """Find the smallest subset of fields explaining each segment consistently."""
    clauses = []
    for column in segments(list(outputs.values())):
        for size in range(len(fields) + 1):
            for indices in combinations(range(len(fields)), size):
                table = {}
                for goal, keys in zip(outputs, column):
                    condition = tuple(goal[i] for i in indices)
                    if table.setdefault(condition, keys) != keys:
                        break
                else:
                    break
            else:
                continue
            break
        if len(table) > 16 or (
            len(indices) == len(fields)
            and len(clauses) == 0
            and len(column) > 1
            and max(map(len, column)) > 1
        ):
            raise ValueError("Could not separate reusable decisions")
        clauses.append(
            {
                "fields": [fields[i] for i in indices],
                "options": [[list(c), list(keys)] for c, keys in sorted(table.items())],
            }
        )
    return clauses


def procedure(clauses, goal=None):
    """A fixed manual, or just its matching decision rows. No graph search at load time."""
    steps = []
    for clause in clauses:
        fields = clause["fields"]
        options = clause["options"]
        if not fields:
            steps.append(
                (" ".join(options[0][1]), "fixed") if goal is not None else " ".join(options[0][1])
            )
        elif goal is None:
            rows = ["/".join(values) + "=" + (" ".join(keys) or "skip") for values, keys in options]
            steps.append("[" + "/".join(fields) + " " + ", ".join(rows) + "]")
        else:
            wanted = [goal.get(field) for field in fields]
            matches = [keys for values, keys in options if values == wanted]
            if len(matches) != 1:
                return ""
            if matches[0]:
                steps.append((" ".join(matches[0]), "/".join(wanted)))
    if goal is not None:
        return "\n".join(f"{i}. Press {keys} ({label})" for i, (keys, label) in enumerate(steps, 1))
    return " then ".join(steps)


def chapter(title, notes, pitfalls=()):
    return {
        "title": title,
        "state": {},
        "actions": {},
        "checks": {},
        "procedures": {},
        "judge": {},
        "pitfalls": list(pitfalls),
        "frontier": [],
        "guidance": notes,
    }


def draft(surface):
    outputs = explore(surface)
    clauses = factor(surface.fields, outputs)
    for result, path in outputs.items():
        goal = dict(zip(surface.fields, result))
        assembled = [
            k
            for c in clauses
            for values, keys in c["options"]
            if values == [goal[f] for f in c["fields"]]
            for k in keys
        ]
        if tuple(assembled) != path or surface.try_keys(assembled) != {"phase": "done", **goal}:
            raise ValueError("Inconsistent inferred sequence")

    # Reference text is quoted as evidence. Only observed transitions create advice.
    purpose = surface.docs.splitlines()[0]
    descriptions = dict(re.findall(r"(?:^|\s)([A-Z][A-Z0-9_]{0,11}):\s*([^\n.]+)", surface.docs))
    controls, mistakes = [], []
    for key in surface.keys:
        effects, refused = [], []
        for screen, row in zip(surface.screens, surface.edges):
            if screen["phase"] == "done":
                continue
            if key not in row:
                refused.append(screen["phase"])
                continue
            after = surface.screens[row[key]]
            changes = ", ".join(f"{f}={after[f]}" for f in after if screen[f] != after[f])
            if changes:
                effects.append(screen["phase"] + " -> " + changes)
        label = descriptions.get(key, "No matching reference entry")
        controls.append(
            f"{key} — reference: {label}. Observed example: "
            + (effects[0] if effects else "no visible effect")
        )
        if effects and refused:
            mistakes.append(
                {
                    "failure": f"{key} has no effect in a sampled {refused[0]} state",
                    "recovery": "Check phase and settings. A working example was " + effects[0],
                }
            )
    mistakes.append(
        {
            "failure": "Output fields differ at done",
            "recovery": "Stop. Reset a disposable copy and recheck each decision before finishing.",
        }
    )
    sample, keys = next(iter(outputs.items()))
    example = ", ".join(f"{f}={v}" for f, v in zip(surface.fields, sample))
    observe = (
        "Watch phase and "
        + ", ".join(surface.fields)
        + ". Finish only at done with both settings matched."
        if len(surface.fields) == 2
        else ("Watch phase and " + ", ".join(surface.fields) + ". Match every field at done.")
    )
    manual = {
        "schema": "neyvia.manual.v1",
        "id": "learn-" + surface.name,
        "kind": "environment",
        "schemas": {},
        "chapters": {
            "overview": chapter(
                "First use", [purpose, observe, "Keys in order: " + procedure(clauses)]
            ),
            "controls": chapter("Reference and screen evidence", controls),
            "decisions": chapter(
                "Choose by output",
                [
                    "Read left to right. Pick one matching option per bracket. Skip means no key.",
                    procedure(clauses),
                ],
            ),
            "recovery": chapter("When a key does nothing", [], mistakes),
            "practice": chapter(
                "First exercise",
                [
                    "On a reset copy, make " + example + ".",
                    "Try " + " ".join(keys) + ". " + observe,
                ],
            ),
        },
    }
    source = manual_to_cl(manual, tool_metadata={})
    if cl_to_manual(source) != manual:
        raise ValueError("Guide changed on CL round trip")
    return {"identity": surface.identity, "source": source, "clauses": clauses}


def brief(candidate, variant, goal):
    if variant == "static":
        recipe = procedure(candidate["clauses"])
        return (
            "Choose one key group per bracket for the requested fields. Skip means no key.\nKeys in order: "
            + recipe
        )
    if variant == "focused":
        recipe = procedure(candidate["clauses"], goal)
        return (
            ("Follow the steps from top to bottom. Keep repeated keys.\n" + recipe)
            if recipe
            else ""
        )
    raise ValueError("Unknown format")
