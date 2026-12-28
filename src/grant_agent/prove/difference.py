"""difference: what the code does now that it did not do before.

The same program runs on the files before the change and after it, and the functions the change touched are watched in
both: what they were given, what they gave back or raised, what they changed in their arguments, how long they took.
The answer is behaviour, not text. The new version runs twice, so what differs by itself (a time, a random id) is not
reported as a difference.
"""
from __future__ import annotations

from .behaviour import SHOW, calls_probe, compare_calls, compare_files, compare_text, names
from .session import Session


def difference(work: Session, *, twice: bool = True) -> dict:
    change, runner = work.change, work.runner
    off = {unit.id for unit in change.units if unit.role != "check"}
    if not off:
        return work.finish(verdict="nothing", line=f"Nothing but tests differs from {change.since}, so there is no behaviour to compare.", differences=[])
    probe = calls_probe([change])
    after = runner.start(change.state(), probe=probe, keep=True, runs=2)
    rest = runner.many([change.state(off)] + ([change.state()] if twice else []), probe=probe, keep=True, fresh=twice)
    before, noise = rest[0], rest[1] if twice else None
    if before is None:
        return work.finish(verdict="unknown", line="The version before the change could not be run. " + runner.late(), differences=[])
    calls = compare_calls(before, after, probe, noise=noise)
    printed = compare_text(before.out + before.err, after.out + after.err)
    if noise is not None and compare_text(noise.out + noise.err, after.out + after.err):
        printed = []
    files = compare_files(before, after, noise)
    ended = [f"ended with code {before.code}, now {after.code}"] if (before.code, before.status) != (after.code, after.status) else []
    causes = [row for row in calls["changed"] if "because" not in row]
    knock_on = [row for row in calls["changed"] if "because" in row]
    new_inputs = [row for row in calls["onlyAfter"] if not row["new"]]
    rows = [row["what"] for row in causes] + ended + files + printed + calls["slower"]
    touched = names(change)
    silent = [] if calls["calls"] or not probe else touched
    if rows:
        line = (causes[0]["brief"] if causes else rows[0][0].upper() + rows[0][1:]) + "."
        if len(rows) > 1:
            line += f" {len(rows) - 1} more difference{'s' * (len(rows) > 2)}."
    elif silent:
        line = f"No difference shows, but this run never calls what you changed ({', '.join(silent[:4])}). Run something that does."
    elif probe:
        line = f"No difference: {calls['calls']} calls to what you changed gave the same answers, with the same output and files."
    else:
        line = "No difference: the same output, the same files and the same exit code. This language has no call record, so only those were compared."
    notes = []
    if twice and noise is None:
        notes.append("The new version ran once, not twice, so a time or a random value may show up as a difference.")
    if knock_on:
        notes.append(f"{len(knock_on)} caller{'s' * (len(knock_on) > 1)} answer{'s' * (len(knock_on) == 1)} differently because of {', '.join(sorted({row['because'] for row in knock_on}))}.")
    escaped = sorted({row["f"] for row in after.records if row["k"] == "escaped"})
    if escaped:
        notes.append(f"This run loaded {escaped[0]} from the real folder, not from the copy, so its answers may not show the change.")
    return work.finish(
        verdict="different" if rows else "same", line=line, differences=rows[:12], since=change.since,
        **({"callers": [row["what"] for row in knock_on[:SHOW]]} if knock_on else {}),
        **({"newInputs": [row["what"] for row in new_inputs[:SHOW]]} if new_inputs else {}),
        **({"newFunctions": [row["what"] for row in calls["onlyAfter"] if row["new"]][:SHOW]} if any(row["new"] for row in calls["onlyAfter"]) else {}),
        calls=calls["calls"], functions=touched[:12], notes=notes)
