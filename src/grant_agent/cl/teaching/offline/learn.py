"""Compile observed edits into advice. Never inspect a goal or run an action here."""

from __future__ import annotations

import re
from collections import Counter
from html.parser import HTMLParser

from ...manuals import cl_to_manual, manual_to_cl
from ..maker import chapter
from ..surface import digest

CODE = re.compile(r"[A-Za-z0-9.,;:+/=()_ -]{1,48}")
KEYS = re.compile(r"[RDLUESAB]{1,12}")
VARIANTS = ("map", "sequence", "repair", "chain")
SECTIONS = {
    "map": ("map",),
    "sequence": ("map", "sequence"),
    "repair": ("map", "sequence", "repair"),
    "chain": ("sequence",),
}


class _Help(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in {"h1", "h2"}:
            self.active = False
        if tag == "a" and dict(attrs).get("name", "").endswith("-controls"):
            self.active = True

    def handle_data(self, data):
        if self.active:
            self.text.append(data)


def controls(html):
    parser = _Help()
    parser.feed(html)
    text = " ".join(" ".join(parser.text).split())
    if not text or len(text) > 16000:
        raise ValueError("Missing or oversized controls chapter")
    return text


def samples(capture):
    """Deduplicate equivalent exports, preferring short observed sequences."""
    events = capture["events"]
    if not 1 <= len(events) <= 256:
        raise ValueError("Expected bounded exploration")
    results = {}
    paths = {}
    for row in sorted(events, key=lambda e: len(e["keys"])):
        keys = row["keys"]
        edits = tuple(row["moves"])
        if (
            not KEYS.fullmatch(keys)
            or len(edits) > 12
            or not all(CODE.fullmatch(m) for m in edits)
        ):
            raise ValueError("Unsupported key or record")
        if paths.setdefault(keys, edits) != edits:
            raise ValueError("Non-repeatable export")
        if edits:
            results.setdefault(edits, keys)
    return results, paths


def _varied(rows, limit):
    """Show at least one observation for different control modes before repetitions."""
    shown = Counter()
    remaining = list(rows)
    while remaining and limit:

        def rank(item):
            keys, moves = item
            signature = re.sub(r"[RDLU]+", ".", keys)
            verbs = tuple(re.sub("[0-9]+", "#", m) for m in moves)
            return (shown[verbs], shown[signature], len(keys))

        item = min(remaining, key=rank)
        remaining.remove(item)
        keys, moves = item
        shown[re.sub(r"[RDLU]+", ".", keys)] += 1
        shown[tuple(re.sub("[0-9]+", "#", m) for m in moves)] += 1
        yield keys + " → " + " then ".join(moves)
        limit -= 1


def _repair(paths):
    for keys, moves in paths.items():
        if len(moves) != 2:
            continue
        for alt, other in paths.items():
            if len(other) == 1 and moves[:1] == other and len(alt) == len(keys):
                if sum(a != b for a, b in zip(keys, alt)) == 1:
                    return f"{alt} stops at {other[0]}. {keys} also records {moves[1]}."
    for keys, moves in paths.items():
        if len(moves) == 1 and keys[1:] in paths and not paths[keys[1:]]:
            return f"{keys[1:]} alone records nothing. {keys} records {moves[0]}."
    return ""


def draft(capture):
    """A fixed guide, independent of screen, practice and held requests."""
    name = capture["name"]
    if not re.fullmatch("[a-z][a-z0-9_-]{0,30}", name):
        raise ValueError("Invalid surface name")
    results, paths = samples(capture)
    single = [(k, m) for m, k in results.items() if len(m) == 1]
    pairs = [(k, m) for m, k in results.items() if len(m) == 2]
    if not single and not pairs:
        return {}
    first = list(_varied(single or pairs, 20))
    next_steps = list(_varied(pairs, 8)) if single else []
    pitfall = _repair(paths)
    title = f"{name} keyboard restoration"
    notes = [
        "Restore the two saved edits in order. Match each verb and number, including signs.",
        "On a separate board, keys from reset → exported MOVE values",
        " | ".join(first),
    ]
    if next_steps:
        extra = [
            "The second edit starts where the first left off. Compare these uninterrupted runs.",
            " | ".join(next_steps),
        ]
    else:
        extra = []
    recovery = [
        (pitfall + " " if pitfall else "")
        + "Inspect the save after each edit. A missing or extra MOVE is a mismatch. Reset the copy and retry."
    ]
    return {
        "title": title,
        "parts": {"map": notes, "sequence": extra, "repair": recovery},
        "capture": digest(capture),
    }


def render(candidate, mode):
    if not candidate or not mode:
        return ""
    return "\n".join(line for k in SECTIONS[mode] for line in candidate["parts"][k])


def source(candidate, mode):
    """Persist only admitted material, as data-only CL chapters."""
    if not mode:
        return ""
    name = candidate["title"].split()[0]
    sections = {
        "overview": chapter(candidate["title"], render(candidate, mode).splitlines())
    }
    for key in SECTIONS[mode]:
        if candidate["parts"][key]:
            sections[key] = chapter(key, candidate["parts"][key])
    doc = dict(
        schema="neyvia.manual.v1",
        id="offline-" + name,
        kind="environment",
        schemas={},
        chapters=sections,
    )
    raw = manual_to_cl(doc, tool_metadata={})
    if cl_to_manual(raw) != doc:
        raise ValueError("Lossy manual serialization")
    return raw


def select(wins, candidate):
    """Choose one sufficient block first. Combining them must improve on each."""
    floor = max(1, wins["none"], wins["first"])
    best = None
    for mode in sorted(("map", "chain"), key=lambda v: len(render(candidate, v))):
        if render(candidate, mode) and wins[mode] > floor:
            best, floor = mode, wins[mode]
    if wins["sequence"] > floor and candidate and candidate["parts"]["sequence"]:
        best, floor = "sequence", wins["sequence"]
    if best == "sequence" and wins["repair"] > floor:
        best = "repair"
    return best
