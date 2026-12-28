"""Model-specific admission from local, independently observed practice sessions."""

from __future__ import annotations

import hashlib
import re
from collections import Counter

from ..surface import digest
from .learn import KEYS, VARIANTS, draft, render, select, source

ARMS = ("none", "first", *VARIANTS)


def qualify(capture, reader, trials):
    """Recompute every win from exported records, never from a reader assertion.

    The caller must own the observer. Receipt hashes detect drift, not forgery.
    """
    if not reader or not isinstance(reader, str) or not reader.isprintable():
        raise ValueError("Missing reader identity")
    candidate = draft(capture)
    goals = set()
    seen = set()
    wins = Counter({arm: 0 for arm in ARMS})
    for row in trials:
        arm = row["arm"]
        seed = row["seed"]
        goal = (seed, tuple(row["want"]))
        if arm not in ARMS or type(seed) is not int or seed == capture["seed"]:
            raise ValueError("Invalid arm or board")
        if (
            (arm, goal) in seen
            or len(goal[1]) != 2
            or not all(isinstance(s, str) for s in goal[1])
        ):
            raise ValueError("Duplicate or incomplete practice")
        goals.add(goal)
        seen.add((arm, goal))
        if arm in VARIANTS:
            expected = render(candidate, arm)
            if row["refHash"] != hashlib.sha256(expected.encode()).hexdigest():
                raise ValueError("Practice used different guidance")
        keys = row["keys"]
        if isinstance(keys, str) and KEYS.fullmatch(keys):
            if not re.fullmatch("[0-9a-f]{64}", row["save"]):
                raise ValueError("Missing observed save")
            success = tuple(row["moves"]) == goal[1]
        else:
            success = False
        if row["win"] is not success:
            raise ValueError("Score contradicts exported records")
        wins[arm] += int(success)

    if not (
        3 <= len(goals) <= 12
        and len(seen) == len(goals) * len(ARMS)
        and len({s for s, _ in goals}) == len(goals) == len({g for _, g in goals})
    ):
        raise ValueError("Need complete, paired and distinct practice")
    mode = select(wins, candidate)
    return {
        "schema": "neyvia.offline.admission.v1",
        "name": capture["name"],
        "identity": capture["identity"],
        "reader": reader,
        "capture": digest(capture),
        "trials": digest(trials),
        "wins": dict(wins),
        "new": mode,
        "source": source(candidate, mode),
    }
