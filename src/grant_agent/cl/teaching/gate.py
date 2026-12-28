"""Fresh reader admission. The exercise provider never supplies an action or score."""

from __future__ import annotations

from ...cua_adaptation import Adaptation
from ..manuals import render_chapter
from .maker import brief, draft
from .reader import read
from .surface import digest, explore, self_explaining


def first_use(surface):
    controls = [dict(role="Button", actions=["click"], automationId=k) for k in surface.keys]
    chapter = Adaptation.chapter(None, {"processName": surface.name}, controls)
    return render_chapter(chapter, {}, layer="computer-use", tool_metadata={}, source_version="1.1")


def select(rows):
    wins = {}
    for row in rows:
        arm = row["arm"]
        wins[arm] = wins.get(arm, 0) + int(row["success"])
    for arm in ("static", "focused"):
        covered = {digest(row["goal"]) for row in rows if row["arm"] == arm and row["success"]}
        if len(covered) >= 2 and wins[arm] > max(wins["none"], wins["first"]):
            return arm, wins
    return None, wins


def encounter(surface, goals, socket, seeds=(181, 379, 701), record=None):
    """Learn before opening the qualification panel. Discard guides without a gain."""
    if self_explaining(surface):
        return {
            "schema": "neyvia.teaching.v1",
            "identity": surface.identity,
            "variant": None,
            "wins": {},
            "trials": [],
            "candidate": None,
            "reason": "The screen already gives the complete literal sequence.",
        }
    candidate = draft(surface)
    observed = explore(surface)
    goals = list(goals)
    if not 3 <= len(goals) <= 12 or len({digest(g) for g in goals}) != len(goals):
        raise ValueError("Provide 3–12 distinct practice outputs")
    if not 3 <= len(seeds) <= 8 or len(set(seeds)) != len(seeds):
        raise ValueError("Provide 3–8 distinct sampling seeds")
    for goal in goals:
        if (
            set(goal) != set(surface.fields)
            or tuple(goal[f] for f in surface.fields) not in observed
        ):
            raise ValueError("Practice needs a reachable output")
    rows = []
    baseline = first_use(surface)
    for arm in ("none", "first", "static", "focused"):
        for goal in goals:
            help_text = (
                "" if arm == "none" else baseline if arm == "first" else brief(candidate, arm, goal)
            )
            for seed in seeds:
                receipt = read(
                    socket,
                    surface.name,
                    surface.screens[0],
                    " ".join(surface.keys),
                    goal,
                    help_text,
                    seed,
                )
                keys = receipt["answer"].split()
                if not 1 <= len(keys) <= 10 or not set(keys).issubset(surface.keys):
                    raise ValueError("Reader returned an invalid plan")
                end = surface.try_keys(keys)
                row = dict(
                    app=surface.name,
                    arm=arm,
                    goal=goal,
                    seed=seed,
                    **receipt,
                    end=end,
                    success=end == {"phase": "done", **goal},
                )
                rows.append(row)
                if record:
                    record(row)
        if arm == "static" and select(rows)[0]:
            break
    if len({(r["fingerprint"], r["model"]) for r in rows}) != 1:
        raise ValueError("Reader changed during qualification")
    variant, wins = select(rows)
    return {
        "schema": "neyvia.teaching.v1",
        "identity": surface.identity,
        "variant": variant,
        "wins": wins,
        "trials": rows,
        "candidate": candidate if variant else None,
    }
