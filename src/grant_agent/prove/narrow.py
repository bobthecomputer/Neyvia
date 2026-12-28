"""narrow: which of the edits broke it.

Starting from the files as they were, where the check passes, it finds the smallest set of edits that brings the same
failure back (delta debugging over the pieces of the change). A state that fails in another way, such as a missing
import because only half the edits are in, counts as neither answer. Works in any language: only the check runs.
"""
from __future__ import annotations

import re

from .change import Unit
from .checks import Run, failure
from .session import Session


def _clue(unit: Unit, text: str) -> int:
    """How directly a failure's own text points at a piece: its line, its function, its file, or nothing."""
    name = re.escape(unit.path.rsplit("/", 1)[-1])
    lines = [int(number) for number in re.findall(name + r"""["']?(?:,? line |:|\()(\d+)""", text)]
    if any(unit.start - 1 <= number <= max(unit.start, unit.end) + 1 for number in lines):
        return 0
    if unit.owner and re.search(rf"(?<![\w$]){re.escape(unit.owner.rsplit('.', 1)[-1])}(?![\w$])", text):
        return 1
    return 2 if re.search(name, text) else 3


def _smallest(items: list[int], fails) -> list[int]:
    """Delta debugging: a set of items that still fails and stops failing when any one is left out. ``fails(sets)``
    answers with the first set that fails, trying several at once."""
    size = 2
    while len(items) > 1:
        step = len(items) / size
        parts = [items[round(index * step):round((index + 1) * step)] for index in range(size)]
        hit = fails(parts)
        if hit is None and size > 2:
            hit = fails([[item for item in items if item not in part] for part in parts])
            if hit is not None:
                size = max(size - 1, 2)
                items = hit
                continue
        if hit is not None:
            items, size = hit, 2
        elif size >= len(items):
            break
        else:
            size = min(len(items), size * 2)
    return items


def narrow(work: Session, *, twice: bool = True) -> dict:
    change, runner = work.change, work.runner
    units, everything = change.units, {unit.id for unit in change.units}
    if not units:
        return work.finish(verdict="nothing", line=f"Nothing differs from {change.since}, so no edit of yours broke it.", edits=[])
    now = runner.start(change.state(), runs=min(12, len(units) + 3))
    good = runner.one(change.state(everything))
    while runner.fill(good, every=True):  # it must pass without the edits; if not, the copy may lack something
        now, good = runner.one(change.state()), runner.one(change.state(everything))
    target = failure(now)
    if good.ok:
        runner.copies.remember()
    if now.ok:
        return work.finish(verdict="passes", line="The check passes with all your edits in place, so there is nothing to find.", edits=[])
    if not good.ok:
        same = target.same(failure(good))
        return work.finish(verdict="before", line=f"The check also fails on the files as they were at {change.since}"
                           + (", in the same way, so your edits did not break it." if same else ", but in another way. Name an earlier commit in since, where it passed."),
                           edits=[], output=good.tail())
    flaky = False

    def again() -> None:
        """A second run with every edit in place: a check that also passes sometimes answers by chance."""
        nonlocal flaky, twice
        if twice and not runner.stopped():
            twice, run = False, runner.many([change.state()], workers=1, fresh=True)[0]
            flaky = bool(run and run.ok)
    if runner.fits(len(units) + 3):
        again()
    answers: dict[frozenset, bool] = {frozenset(everything): True, frozenset(): False}

    def is_it(run: Run | None) -> bool:
        return run is not None and not run.ok and target.same(failure(run))

    def fails(sets):
        for one in sets:
            if answers.get(frozenset(one)):
                return one
        todo = [one for one in sets if frozenset(one) not in answers and change.readable(everything - set(one))]
        runs = runner.many([change.state(everything - set(one)) for one in todo], until=lambda _index, run: is_it(run))
        for one, run in zip(todo, runs):
            if run is not None:
                answers[frozenset(one)] = is_it(run)
        return next((one for one in todo if answers.get(frozenset(one))), None)

    text = now.out + "\n" + now.err
    found: list[list[int]] = []
    left = sorted(everything, key=lambda number: (_clue(units[number], text), number))
    cured: Run | None = None
    while left and len(found) < 3 and not runner.stopped():
        pointed = [[number] for number in left if _clue(units[number], text) < 2][:4]
        cause = (fails(pointed) if pointed else None) or _smallest(left, fails)
        found.append(sorted(cause))
        gone = {number for group in found for number in group}
        cured = runner.many([change.state(gone)])[0] if change.readable(gone) else None
        if cured is None or not is_it(cured):
            break
        left = [number for number in left if number not in gone]  # a second edit breaks it in the same way
        answers = {key: value for key, value in answers.items() if not value}
    again()
    edits = [units[number] for group in found for number in group]
    ended = runner.stopped() and (cured is None or not cured.ok)
    names = ", ".join(unit.where for unit in edits)
    many = len(edits) > 1
    if len(edits) == len(units) and len(units) > 1:
        line = f"It takes all {len(units)} of your edits together to break it."
    else:
        line = (f"{len(edits)} of your {len(units)} edits break{'s' * (not many)} it: {names}."
                if len(units) > 1 else f"Your one edit breaks it: {names}.")
    if len(found) > 1:
        line += " Each breaks it on its own."
    elif many and len(edits) < len(units):
        line += " They only break it together."
    if cured is not None and cured.ok:
        line += f" Without {'them' if many else 'it'} the check passes."
    elif cured is not None:
        line += f" Without {'them' if many else 'it'} the check fails in another way, because other edits rely on {'them' if many else 'it'}."
    notes = []
    if ended:
        notes.append(f"{runner.late()} So this may be more than it has to be.")
    if flaky:
        notes.append("The same files passed once and failed once, so this check does not answer the same way every time. Treat this as a hint.")
    return work.finish(verdict="found", line=line, edits=[_show(unit) for unit in edits], of=len(units), since=change.since,
                       failure=sorted(target.tests or target.kinds or target.words)[:3], output=now.tail(), notes=notes)


def _show(unit: Unit) -> dict:
    return {"where": unit.where, **({"in": unit.owner} if unit.owner else {}),
            **({"was": "\n".join(unit.before[:8])[:600]} if unit.before else {}), **({"now": "\n".join(unit.after[:8])[:600]} if unit.after else {})}
