"""Use new advice only for the requests where it beat the mounted guide."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass

from ..surface import digest
from .learn import KEYS
from .profile import MAX_BYTES, SLUG, OfflineProfile, _read

# Only recognize a command followed by two coordinates. Some formats put
# a state number before the comma (e.g. P0,4,2) and others use a word (TL4,2).
_EDIT = re.compile(r"([a-zA-Z][a-zA-Z0-9+-]*,|[a-zA-Z]+)([0-9]{1,6}),([0-9]{1,6})")


def _kind(moves, labels):
    if not isinstance(moves, list) or len(moves) != 2 or moves[0] == moves[1]:
        return None
    places = []
    for move in moves:
        match = _EDIT.fullmatch(move) if isinstance(move, str) else None
        if not match or match[1] not in labels:
            return None
        places.append(match.groups()[1:])
    return "same" if places[0] == places[1] else "different"


def _hash_guidance(name, text):
    prefix = f"M offline-{name} "
    lines = text.splitlines()
    if not all(line.startswith(prefix) for line in lines):
        raise ValueError("Unexpected quoted guidance")
    raw = "\n".join(json.loads(line[len(prefix) :]) for line in lines)
    return hashlib.sha256(raw.encode()).hexdigest()


def _previous(name, rows, expected):
    by_goal = {}
    for row in rows:
        goal = row["seed"], tuple(row["want"])
        if (
            goal in by_goal
            or row["name"] != name
            or row["arm"] != "current"
            or row["refHash"] != expected
        ):
            raise ValueError("Wrong baseline for this comparison")
        valid = isinstance(row["keys"], str) and KEYS.fullmatch(row["keys"]) is not None
        if valid:
            observed = row["observed"]
            if (
                hashlib.sha256(observed.encode()).hexdigest() != row["save"]
                or re.findall(r"^MOVE +:[0-9]+:(.*)$", observed, re.M) != row["moves"]
            ):
                raise ValueError("Invalid previous export")
        won = valid and row["moves"] == row["want"]
        if row["win"] is not won:
            raise ValueError("Previous score contradicts the observed moves")
        by_goal[goal] = won
    return by_goal


def _scopes(bundle, rows, old_hash):
    """Compare only paired trials. Both guides must have the same reader."""
    capture = bundle["capture"]
    labels = {
        m[1]
        for event in capture["events"]
        for move in event["moves"]
        if (m := _EDIT.fullmatch(move))
    }
    previous = _previous(capture["name"], rows, old_hash)
    scores = defaultdict(dict)
    for trial in bundle["trials"]:
        goal = trial["seed"], tuple(trial["want"])
        scores[goal][trial["arm"]] = trial["win"]
    if scores.keys() != previous.keys():
        raise ValueError("Incomplete paired trials")

    mode = bundle["decision"]["new"]
    groups = defaultdict(list)
    for goal, row in scores.items():
        row["current"] = previous[goal]
        kind = _kind(list(goal[1]), labels)
        if kind:
            groups[kind].append(row)

    approved = []
    for kind, group in groups.items():
        wins = sum(r[mode] for r in group)
        if (
            wins >= 2
            and all(
                wins > sum(r[a] for r in group) for a in ("current", "none", "first")
            )
            and all(not r["current"] or r[mode] for r in group)
        ):
            approved.append(kind)
    return sorted(approved), labels


@dataclass(frozen=True)
class RefinedProfile:
    """An opt-in comparison between two independent, trusted private libraries.

    The ordinary profile remains intact. A failed comparison or an unrecognized
    request always leaves the existing guidance in control.
    """

    original: OfflineProfile
    candidate: OfflineProfile

    def __post_init__(self):
        if (
            self.original.reader != self.candidate.reader
            or self.original.assets.resolve() != self.candidate.assets.resolve()
            or self.original.library.resolve() == self.candidate.library.resolve()
        ):
            raise ValueError("Expected distinct libraries for the same reader and apps")

    def _checked(self, name):
        profile = self.candidate
        identity = profile._identity(name, ".wasm")
        path = profile._receipt(name, identity)
        bundle = json.loads(_read(path))
        decision = profile._verify(bundle, name, identity)
        if not decision["new"] or bundle["decision"] != decision:
            raise ValueError("Missing or stale candidate")
        return bundle, path.with_suffix(".comparison")

    def compare(self, name, previous):
        """Store the observer's earlier-guide results next to the new receipt."""
        bundle, path = self._checked(name)
        task = f"Restore two moves from {name} {bundle['capture']['params']}"
        old_hash = _hash_guidance(name, self.original.guidance(task))
        types, _ = _scopes(bundle, previous, old_hash)
        if not types:
            return []
        proof = dict(candidate=digest(bundle), previous=previous, types=types)
        proof["checksum"] = digest(proof)
        data = json.dumps(proof, ensure_ascii=False).encode()
        if len(data) > MAX_BYTES:
            raise ValueError("Comparison too large")
        with tempfile.NamedTemporaryFile(dir=path.parent) as staged:
            staged.write(data)
            staged.flush()
            try:
                os.link(staged.name, path)
            except FileExistsError:
                if _read(path) != data:
                    raise ValueError("A different comparison already exists")
        return types

    def guidance(self, task):
        original = self.original.guidance(task)
        if not isinstance(task, str) or not task or len(task) > 65536:
            return original
        try:
            data = json.loads(task.strip().splitlines()[-1])
            name = data["id"]
            if not SLUG.fullmatch(name) or not data.get("want"):
                return original
            extra = self.candidate.guidance(task)
            if not extra.startswith(f"M offline-{name} "):
                return original
            bundle, path = self._checked(name)
            capture = bundle["capture"]
            if (data.get("game"), data.get("settings")) != (
                capture["game"],
                capture["params"],
            ):
                return original
            proof = json.loads(_read(path))
            stamp = proof.pop("checksum")
            if digest(proof) != stamp or digest(bundle) != proof["candidate"]:
                return original
            approved, labels = _scopes(
                bundle, proof["previous"], _hash_guidance(name, original)
            )
            if approved == proof["types"] and _kind(data["want"], labels) in approved:
                return extra
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
            IndexError,
        ):
            pass
        return original
