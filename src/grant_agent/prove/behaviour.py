"""What changed functions were given and gave back, and how two runs differ in it."""
from __future__ import annotations

import difflib
from collections import defaultdict
from pathlib import Path

from .change import PYTHON, Change
from .checks import Run, plain

SHOW = 5


def calls_probe(changes: list[Change]) -> dict | None:
    """Record the functions these changes touch, in whichever version defines them."""
    calls: dict[str, set[str]] = {}
    for change in changes:
        for path, names in change.functions().items():
            calls.setdefault(path, set()).update(names)
    return {"files": sorted(calls), "calls": {path: sorted(names) for path, names in calls.items()}} if calls else None


def _cut(value: str, most: int) -> str:
    return value if len(value) <= most else value[:most - 2] + "…" + (value[0] if value[0] in "'\"" else "")


def _call(row: dict, most: int = 240) -> str:
    given = [(name, _cut(value, most)) for name, value in row["given"] if name not in {"self", "cls"}]
    args = ", ".join(value if index < 2 or name.isdigit() else f"{name}={value}" for index, (name, value) in enumerate(given))
    return f"{row['q'].split('.<locals>.')[-1]}({_cut(args, 2 * most)})"


def _outcome(row: dict, most: int = 240) -> str:
    value = _cut(row["value"], most)
    if row["how"] == "raised":
        return f"raised {value}"
    text = f"returned {value}"
    if row["yields"]:
        text = f"yielded {_cut(', '.join(row['yields']), most)}" + (f" and {text}" if row["value"] != "None" else "")
    return text


def _left(row: dict) -> dict[str, str]:
    return {name: value for name, value in row["changed"]}


def _by_input(run: Run, probe: dict) -> dict[tuple, list[dict]]:
    wanted = {path: set(names) for path, names in (probe.get("calls") or {}).items()}
    out: dict[tuple, list[dict]] = defaultdict(list)
    for row in run.records:
        # Node reports every export of a changed file; the ones the change did not touch are noise.
        if row["k"] == "call" and (Path(row["f"]).suffix.lower() in PYTHON or {row["q"], row["q"].split(".")[0]} & wanted.get(row["f"], set())):
            out[(row["f"], row["q"], tuple(map(tuple, row["given"])))].append(row)
    return out


def _same(one: list[dict], two: list[dict]) -> bool:
    view = [[(row["how"], row["value"], tuple(row["yields"]), tuple(map(tuple, row["changed"]))) for row in rows] for rows in (one, two)]
    return view[0] == view[1] or set(view[0]) == set(view[1])


def _told(first: dict, second: dict, times: int, times_now: int, most: int) -> str:
    """How one call differs, with each value cut to ``most`` characters."""
    call, rows = _call(second, most), []
    if (first["how"], first["value"], first["yields"]) != (second["how"], second["value"], second["yields"]):
        rows.append(f"{call} {_outcome(first, most)}, now {_outcome(second, most).replace('returned', 'returns', 1).replace('raised', 'raises', 1)}")
    before, after = _left(first), _left(second)
    for name in sorted(before.keys() | after.keys()):
        if before.get(name) != after.get(name):
            was, now = (_cut(side.get(name) or "as it was", most) for side in (before, after))
            rows.append(f"{call} left {name} {was}, now leaves it {now}")
    if times != times_now and not rows:
        rows.append(f"{call} ran {times} times, now {times_now}")
    return "; ".join(rows)


def compare_calls(before: Run, after: Run, probe: dict | None, *, noise: Run | None = None) -> dict:
    """``changed``: same input, other outcome, deepest cause first. Then inputs seen on one side only."""
    if not probe:
        return {"changed": [], "onlyBefore": [], "onlyAfter": [], "calls": 0, "slower": []}
    old, new = _by_input(before, probe), _by_input(after, probe)
    shaky = set()
    if noise is not None:  # the new version against itself: what differs there says nothing about the change
        twin = _by_input(noise, probe)
        shaky = {key for key in new.keys() | twin.keys() if key not in new or key not in twin or not _same(new[key], twin[key])}
        shaky_names = {key[:2] for key in shaky if key not in new or key not in twin}
    else:
        shaky_names = set()
    differing = {key for key in old.keys() & new.keys() if key not in shaky and not _same(old[key], new[key])}
    by_number = {(row["process"], row["n"]): row for rows in new.values() for row in rows}
    cause: dict[tuple, str] = {}
    for key in differing:
        for row in new[key]:
            up = by_number.get((row["process"], row["up"]))
            while up is not None:
                above = (up["f"], up["q"], tuple(map(tuple, up["given"])))
                if above in differing and above != key:
                    cause.setdefault(above, row["q"])
                up = by_number.get((up["process"], up["up"]))
    changed = []
    for key in sorted(differing, key=lambda key: (key in cause, new[key][0]["n"])):
        first, second = next(((a, b) for a, b in zip(old[key], new[key]) if not _same([a], [b])), (old[key][0], new[key][0]))
        what, brief = (_told(first, second, len(old[key]), len(new[key]), most) for most in (240, 60))
        changed.append({"what": what, "brief": brief, "file": key[0], **({"because": cause[key]} if key in cause else {})})
    both = {key[:2] for key in old} & {key[:2] for key in new}

    def only(mine, theirs):
        rows = [mine[key][0] for key in mine if key not in theirs and key not in shaky and key[:2] not in shaky_names]
        return [{"what": f"{_call(row)} {_outcome(row)}", "file": row["f"], "new": (row["f"], row["q"]) not in both} for row in sorted(rows, key=lambda row: row["n"])]

    slower = []
    for name in sorted(both):
        spent = [sum(row["ms"] for key in old.keys() & new.keys() if key[:2] == name for row in rows[key]) for rows in (old, new)]
        if abs(spent[1] - spent[0]) > 20 and (spent[1] > 2 * spent[0] or spent[0] > 2 * spent[1]):
            slower.append(f"{name[1]} took {spent[0]:.0f} ms in all, now {spent[1]:.0f} ms")
    return {"changed": changed, "onlyBefore": only(old, new), "onlyAfter": only(new, old), "slower": slower, "calls": sum(map(len, new.values()))}


def compare_text(before: str, after: str) -> list[str]:
    """The first lines that differ, as was and now."""
    old, new = plain(before).splitlines(), plain(after).splitlines()
    rows = []
    for tag, a, b, c, d in difflib.SequenceMatcher(None, old[:2000], new[:2000], autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        for index in range(max(b - a, d - c)):
            was, now = (old[a + index] if a + index < b else None), (new[c + index] if c + index < d else None)
            rows.append(f"no longer prints {was[:160]!r}" if now is None else f"now also prints {now[:160]!r}" if was is None
                        else f"printed {was[:160]!r}, now {now[:160]!r}")
            if len(rows) >= SHOW:
                return rows
    return rows


def compare_files(before: Run, after: Run, noise: Run | None = None) -> list[str]:
    rows = []
    for name in sorted(before.wrote.keys() | after.wrote.keys()):
        was, now = before.wrote.get(name), after.wrote.get(name)
        if noise is not None and (noise.wrote.get(name) != now or noise.content.get(name) != after.content.get(name)):
            continue
        if was is None or now is None:
            verb = {"added": "writes", "changed": "changes", "deleted": "deletes"}[was or now]
            rows.append(f"now {verb} {name}" if was is None else f"no longer {verb} {name}")
        elif before.content.get(name) != after.content.get(name):
            old, new = before.content.get(name), after.content.get(name)
            detail = ""
            if old is not None and new is not None and b"\0" not in old[:4000] + new[:4000]:
                detail = "; ".join(compare_text(old.decode("utf-8", "replace"), new.decode("utf-8", "replace"))[:2]).replace("printed", "had").replace("now also prints", "now also has").replace("no longer prints", "no longer has")
            rows.append(f"writes {name} differently" + (f": {detail}" if detail else ""))
    return rows[:12]


def names(change: Change) -> list[str]:
    return [name for path, found in change.functions().items() for name in found]

