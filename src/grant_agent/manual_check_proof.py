"""Prove a manual's own authored checks against real tool results.

A check in a CL manual is only as good as what it asserts. These helpers read the check from the CL source (never a
stale artifact), resolve its observer arguments with the procedure's inputs and saved results, and evaluate its
expectation with the same function the manual runner uses: it must pass on the real result of the goal and fail on a
result that misses the goal (a task that is already armed, a receipt that never ran, an echo of the input).
"""
from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _check_row(manual_id, chapter, key):
    from .cl.manuals import cl_to_manual
    data = cl_to_manual((REPO / "manuals" / "cl" / (manual_id + ".cl")).read_text(encoding="utf-8"))
    return data["chapters"][chapter]["checks"][key]


def evaluate(manual_id, chapter, key, observed, *, inputs=None, results=None, root=None) -> dict:
    from .neyvia_manuals import expect, resolve
    row = _check_row(manual_id, chapter, key)
    inputs, results, root = inputs or {}, results or {}, Path(root or REPO)
    return {"check": manual_id + "/" + chapter + "/" + key, "tool": row["tool"], "args": resolve(row["args"], inputs, results, root),
            "passed": bool(expect(observed, row["expect"], inputs, results, root))}


def require(manual_id, chapter, key, observed, *, misses=(), inputs=None, results=None, root=None, tool=None, args=None) -> dict:
    """The check passes on the observed goal result and fails on every result in ``misses``; ``tool`` and ``args``
    (when given) must be what the check really observes through."""
    hit = evaluate(manual_id, chapter, key, observed, inputs=inputs, results=results, root=root)
    if tool is not None and hit["tool"] != tool:
        raise AssertionError(f"{hit['check']} observes through {hit['tool']}, not {tool}")
    if args is not None and hit["args"] != args:
        raise AssertionError(f"{hit['check']} calls its observer with {hit['args']}, not {args}")
    if not hit["passed"]:
        raise AssertionError(f"{hit['check']} fails on the real result of its goal")
    for miss in misses:
        if evaluate(manual_id, chapter, key, miss, inputs=inputs, results=results, root=root)["passed"]:
            raise AssertionError(f"{hit['check']} also passes on a result that misses its goal: {str(miss)[:300]}")
    return {"check": hit["check"], "tool": hit["tool"], "passesOnGoal": True, "failsOnMisses": len(tuple(misses))}
