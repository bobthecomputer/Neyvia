"""Bind a qualified guide to one exact terminal, without registering actions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from ..manuals import cl_to_manual
from .gate import first_use, select
from .maker import brief, draft
from .reader import request
from .surface import Surface, digest, explore, self_explaining


@dataclass(frozen=True)
class Guide:
    surface: Surface
    candidate: dict
    variant: str
    outputs: frozenset

    @property
    def layer(self):
        return "learn-" + self.surface.name

    def load(self, goal=None, section=None):
        """Refuse stale data and unknown goals. Only the exact requested chapter is read."""
        if self.surface.identity != self.candidate["identity"]:
            return ""
        if goal is not None and (
            set(goal) != set(self.surface.fields) or digest(goal) not in self.outputs
        ):
            return ""
        if not section and goal is not None:
            return brief(self.candidate, self.variant, goal)
        manual = cl_to_manual(self.candidate["source"])
        chapter = manual["chapters"].get(section or "overview")
        if not chapter:
            return ""
        if not section:
            return (
                "Offline practice only. " + chapter["guidance"][1] + "\n"
                f'help("{self.layer}", "controls"), "decisions", "recovery" or "practice".'
            )
        lines = list(chapter["guidance"])
        lines.extend(m["failure"] + " -> " + m["recovery"] for m in chapter["pitfalls"])
        # Never put reference prose in an executable CL line.
        return "\n".join("M untrusted " + json.dumps(line, ensure_ascii=False) for line in lines)


def restore(surface, receipt):
    """Check integrity and replay predictions before reuse. Only use local trusted receipts.

    This detects accidental damage and stale advice. A JSON receipt does not authenticate
    a model or confer authority. The contents never become actions or grants.
    """
    if receipt["schema"] != "neyvia.teaching.v1" or receipt["identity"] != surface.identity:
        raise ValueError("Surface changed. Relearn on a fresh copy.")
    # Also suppress previously qualified advice when the screen is sufficient.
    if self_explaining(surface):
        return None
    rows = receipt["trials"]
    if not 27 <= len(rows) <= 384:
        raise ValueError("Missing or excessive qualification trials")
    goals = {digest(row["goal"]) for row in rows}
    seeds = {row["seed"] for row in rows}
    if not 3 <= len(goals) <= 12 or not 3 <= len(seeds) <= 8:
        raise ValueError("Missing distinct exercises or seeds")
    variant, wins = select(rows)
    arms = (
        {"none", "first", "static"}
        if variant == "static"
        else {"none", "first", "static", "focused"}
    )
    required = {(arm, goal, seed) for arm in arms for goal in goals for seed in seeds}
    observed = {(row["arm"], digest(row["goal"]), row["seed"]) for row in rows}
    if required != observed or len(rows) != len(required):
        raise ValueError("Incomplete paired qualification")
    if len({(r["fingerprint"], r["model"]) for r in rows}) != 1:
        raise ValueError("Inconsistent reader")
    candidate = draft(surface)
    baseline = first_use(surface)
    outputs = frozenset(digest(dict(zip(surface.fields, g))) for g in explore(surface))
    for row in rows:
        arm, goal = row["arm"], row["goal"]
        text = "" if arm == "none" else baseline if arm == "first" else brief(candidate, arm, goal)
        payload = request(
            surface.name, surface.screens[0], " ".join(surface.keys), goal, text, row["seed"]
        )
        keys = row["answer"].split()
        end = surface.try_keys(keys)
        if (
            row["app"] != surface.name
            or digest(goal) not in outputs
            or row["cached"] != 0
            or not 1 <= len(keys) <= 10
            or not set(keys).issubset(surface.keys)
            or hashlib.sha256(json.dumps(payload).encode()).hexdigest() != row["promptHash"]
            or row["end"] != end
            or row["success"] is not (end == {"phase": "done", **goal})
        ):
            raise ValueError("Qualification replay failed")
    if (
        variant != receipt["variant"]
        or wins != receipt["wins"]
        or receipt["candidate"] != (candidate if variant else None)
    ):
        raise ValueError("Qualification summary or guide changed")
    return Guide(surface, candidate, variant, outputs) if variant else None
