"""Read-only CL chapters for observed stdin-to-stdout filters."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from os.path import commonprefix

from ...manuals import cl_to_manual, manual_to_cl
from ..maker import chapter
from ..surface import digest

VARIANTS = {
    "labels": ("labels",),
    "examples": ("examples",),
    "together": ("labels", "examples"),
    "diagnostics": ("labels", "examples", "diagnostics"),
}


def checksum(text):
    return hashlib.sha256(text.encode()).hexdigest()


def literal(text):
    return json.dumps(text, ensure_ascii=True)


def difference(before, after):
    """Show an actual output change, keeping whitespace visible."""
    left = len(commonprefix([before, after]))
    right = len(commonprefix([before[left:][::-1], after[left:][::-1]]))

    def window(text):
        lo = max(0, left - 9)
        hi = min(len(text), len(text) - right + 11)
        part = text[lo:hi]
        return literal(part[:95]) + ("…" if len(part) > 95 else "")

    return window(before), window(after)


def observations(capture):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,40}", capture["name"]):
        raise ValueError("Invalid command")
    if not re.fullmatch("[a-f0-9]{64}", capture["identity"]):
        raise ValueError("A pinned package is required")
    probes = {tuple(p["argv"]): p for p in capture["probes"]}
    anchor = tuple(capture["anchor"])
    if len(probes) != len(capture["probes"]) or any(
        p["hash"] != checksum(p["out"]) for p in probes.values()
    ):
        raise ValueError("Inconsistent observation")
    baseline = probes[anchor]
    if baseline["status"] != 0 or not baseline["out"]:
        raise ValueError("Expected a visible baseline")
    for option in capture["controls"]:
        values = tuple(option["argv"])
        if not (
            1 <= len(values) <= 2
            and re.fullmatch(r"--[A-Za-z0-9_-]+", values[0])
            and all(re.fullmatch(r"[A-Za-z0-9_-]+", v) for v in values[1:])
        ):
            raise ValueError("Invalid observed control")
        p = probes.get(anchor + values)
        if p and p["status"] == 0 and p["out"] != baseline["out"]:
            yield (
                " ".join(values),
                option["summary"],
                difference(baseline["out"], p["out"]),
            )


def prepare(capture, combinations):
    """Inputs contain neither requested examples nor a field for correct answers."""
    if (capture["identity"], capture["name"]) != (
        combinations["identity"],
        combinations["name"],
    ):
        raise ValueError("Different filter versions")
    prefix = " ".join(capture["anchor"])
    labels, examples = [], []
    for key, label, (before, after) in observations(capture):
        labels.append(key + "  " + literal(label))
        examples.append(key + "  " + before + " → " + after)
    if not examples:
        raise ValueError("No visible effects")
    hints = []
    same = {}
    for row in combinations["rows"]:
        pair = " ".join(row["argv"])
        if row["code"] != 0:
            hints.append(f"{pair} failed with status {row['code']}.")
        elif row["same"] is not None:
            hints.append(
                pair + " gave exactly the output of " + " ".join(row["same"]) + "."
            )
        elif row["hash"] in same:
            hints.append(pair + " and " + same[row["hash"]] + " gave identical output.")
        else:
            same[row["hash"]] = pair
    hints.append(
        "Check both status and exact output. A successful command can ignore an option. Compare whitespace too."
    )
    lead = [
        "Match the requested output on new stdin. Each space separates arguments. These are observed options."
    ]
    if prefix:
        lead.append("Start with " + prefix + " for the compact output used here.")
    return {"labels": labels, "examples": examples, "diagnostics": hints, "lead": lead}


def render(parts, mode):
    if not mode:
        return ""
    return "\n".join(line for k in ("lead", *VARIANTS[mode]) for line in parts[k])


def source(name, parts, mode):
    if not mode:
        return ""
    manual = dict(
        schema="neyvia.manual.v1",
        kind="environment",
        id="filter-" + name,
        schemas={},
        chapters={
            "overview": chapter(name + " formatting", render(parts, mode).splitlines())
        },
    )
    result = manual_to_cl(manual, tool_metadata={})
    if cl_to_manual(result) != manual:
        raise ValueError("Lossy round trip")
    return result


def qualify(capture, combinations, reader, trials):
    """Require paired independent practice on four distinct document pairs.

    The host owns the receipt writer. No reader-supplied scores are accepted.
    """
    parts = prepare(capture, combinations)
    arms = ("none", "first", *VARIANTS)
    paired = set()
    wins = Counter({k: 0 for k in arms})
    distinct = set()
    for trial in trials:
        goal, arm = trial["goal"], trial["arm"]
        if arm not in arms or (arm, goal) in paired:
            raise ValueError("Malformed qualification rows")
        if arm in VARIANTS and trial["reference"] != checksum(render(parts, arm)):
            raise ValueError("Changed reference")
        if arm == "none" and trial["reference"] != checksum(""):
            raise ValueError("Baseline was not blank")
        want, got = trial["want"], trial["got"]
        if (
            len(want) != 2
            or len(got) != 2
            or any(not re.fullmatch("[a-f0-9]{64}", h) for h in want)
        ):
            raise ValueError("Expect two output checks")
        if digest(want) != goal:
            raise ValueError("Mismatched target")
        distinct.add(goal)
        paired.add((arm, goal))
        wins[arm] += int(
            all(r["status"] == 0 and r["hash"] == w for w, r in zip(want, got))
        )
    if not reader or len(distinct) != 4 or len(paired) != 4 * len(arms):
        raise ValueError("Require full qualification for this reader")
    floor = max(2, wins["none"], wins["first"])
    chosen = None
    for v in sorted(("labels", "examples"), key=lambda m: len(render(parts, m))):
        if wins[v] > floor:
            chosen, floor = v, wins[v]
    if wins["together"] > floor:
        chosen, floor = "together", wins["together"]
    if chosen == "together" and wins["diagnostics"] > floor:
        chosen = "diagnostics"
    return dict(
        schema="neyvia.filter.admission.v1",
        name=capture["name"],
        identity=capture["identity"],
        reader=reader,
        capture=digest([capture, combinations]),
        trials=digest(trials),
        wins=dict(wins),
        new=chosen,
        source=source(capture["name"], parts, chosen),
    )
