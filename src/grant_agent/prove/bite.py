"""bite: does this check notice the change?

The check runs on the change as it is, then with pieces of it taken out. A piece the check passes without is not
proven by that check, and that has two readings, always both said: nothing checks it yet, or it is not needed. Nothing
is ever taken out of the person's files. Pieces that are only needed by another unproven piece (a helper and its
caller) are found by taking them out together. With time left, small breakages are tried inside the lines the check
does notice.

The runs go in the order that settles most first, so a check that takes a minute still gets an answer from its first
few: everything out, then all lines the check never reaches, then the pieces one by one, the largest first.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .change import BRACES, PYTHON, SCRIPT, Change, Unit, mask
from .checks import Run, failure, plain
from .session import Session

NAMES = re.compile(r"[A-Za-z_$][\w$]*")
DEFINES = re.compile(r"\b(?:def|class|function|func|fn|const|let|var|struct|enum|trait|interface|type)\s+\*?\s*([A-Za-z_$][\w$]*)|^[^\S\n]*([A-Za-z_]\w*)\s*(?::[^=\n]+)?=(?!=)", re.M)
HEADER = re.compile(r"^\s*(?:@|(?:async\s+)?def\b|class\b|import\b|from\b)")
QUIET_CALL = re.compile(r"^(?:print|log|logger|logging|console|warnings)\b")


def coverage_probe(change: Change) -> dict | None:
    files = [file.path for file in change.files if file.text and file.suffix in PYTHON | SCRIPT]
    return {"files": files, "lines": True} if files else None


class Ran:
    """Which changed lines the check ran: True, False, or None where this check's program cannot say."""

    def __init__(self, change: Change, run: Run):
        self._lines: dict[str, set[int]] = {}
        self._loaded = {row["f"] for row in run.records if row["k"] in {"loaded", "line"}}
        self._python = any(row["k"] == "python" for row in run.records)
        self._files = {file.path: file for file in change.files}
        for row in run.records:
            if row["k"] == "line":
                file = self._files.get(row["f"])
                if not HEADER.match(_text(file, row["n"])):
                    self._lines.setdefault(row["f"], set()).add(row["n"])
            elif row["k"] == "ranges":
                self._loaded.add(row["f"])
                self._lines.setdefault(row["f"], set()).update(row["lines"])

    def unit(self, unit: Unit) -> bool | None:
        if not self.known(unit.path) or unit.kind != "edit" or unit.end < unit.start:
            return None
        rows, file = self._lines.get(unit.path, set()), self._files[unit.path]
        body = [number for _a, _b, c, d in unit.spans for number in range(c + 1, d + 1) if not HEADER.match(_text(file, number))]
        return any(number in rows for number in body) if any(_text(file, number).strip() for number in body) else None

    def line(self, path: str, number: int) -> bool:
        return not self.known(path) or number in self._lines.get(path, set())

    def loaded(self, path: str) -> bool | None:
        return path in self._loaded if self.known(path) else None

    def known(self, path: str) -> bool:
        return path in self._loaded or self._python and Path(path).suffix.lower() in PYTHON


def _text(file, number: int) -> str:
    return file._after[number - 1].decode("utf-8", "replace") if file and number <= len(file._after) else ""


def small_breakages(change: Change, unit: Unit, ran: Ran) -> list[tuple[int, int, str, str, bytes]]:
    """(rank, line, the line as it is, the line broken, the whole file) for small breakages inside a piece."""
    file = next(row for row in change.files if row.path == unit.path)
    if not file.text or file.after is None:
        return []
    wanted = {number for _a, _b, c, d in unit.spans for number in range(c + 1, d + 1) if ran.line(unit.path, number)}
    edits = _python_edits(file, wanted) if file.suffix in PYTHON else _brace_edits(file, wanted) if file.suffix in BRACES else []
    out = []
    for rank, number, start, end, new in edits:
        line = file._after[number - 1]
        broken = line[:start] + new + line[end:]
        if broken != line:
            rows = [*file._after[:number - 1], broken, *file._after[number:]]
            out.append((rank, number, line.decode("utf-8", "replace").strip(), broken.decode("utf-8", "replace").strip(), b"".join(rows)))
    return out


_FLIP = {b"==": b"!=", b"!=": b"==", b"<": b"<=", b"<=": b"<", b">": b">=", b">=": b">", b"in": b"not in", b"not in": b"in",
         b"is": b"is not", b"is not": b"is", b"and": b"or", b"or": b"and", b"+": b"-", b"-": b"+", b"*": b"+", b"/": b"*", b"//": b"*", b"%": b"*"}


def _python_edits(file, wanted: set[int]):
    try:
        tree = ast.parse(b"".join(file._after))
    except (SyntaxError, ValueError):
        return []
    lines, out = file._after, []

    def between(left, right, rank):
        if left.end_lineno == right.lineno and right.lineno in wanted:
            gap = lines[right.lineno - 1][left.end_col_offset:right.col_offset]
            match = re.search(rb"not in|is not|==|!=|<=|>=|//|[<>+\-*/%]|\b(?:in|is|and|or)\b", gap)
            if match and match[0] in _FLIP:
                out.append((rank, right.lineno, left.end_col_offset + match.start(), left.end_col_offset + match.end(), _FLIP[match[0]]))

    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if not line:
            continue
        single = line == node.end_lineno and line in wanted
        if isinstance(node, ast.Compare):
            between(node.left, node.comparators[0], 0)
        elif isinstance(node, ast.BoolOp):
            between(node.values[0], node.values[1], 1)
        elif isinstance(node, ast.BinOp) and not isinstance(node.left, ast.Constant | ast.JoinedStr):
            between(node.left, node.right, 2)
        elif isinstance(node, ast.Return) and single and node.value is not None and not (isinstance(node.value, ast.Constant) and node.value.value is None):
            out.append((1, line, node.value.col_offset, node.value.end_col_offset, b"None"))
        elif isinstance(node, ast.Expr) and single and isinstance(node.value, ast.Call) and not QUIET_CALL.match(ast.unparse(node.value.func)):
            out.append((1, line, node.col_offset, node.end_col_offset, b"pass"))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and single:
            out.append((1, line, node.col_offset, node.operand.col_offset, b""))
        elif isinstance(node, ast.Constant) and single and type(node.value) in (bool, int):
            new = str(not node.value) if type(node.value) is bool else str(node.value + 1)
            out.append((3, line, node.col_offset, node.end_col_offset, new.encode()))
    return out


_BRACE_FLIPS = [(0, r"(?<![=!<>])(===|!==|==|!=|<=|>=)(?!=)", {"===": "!==", "!==": "===", "==": "!=", "!=": "==", "<=": "<", ">=": ">"}),
                (0, r"(?<=\s)([<>])(?=\s)", {"<": "<=", ">": ">="}), (1, r"(&&|\|\|)", {"&&": "||", "||": "&&"}),
                (2, r"(?<=[\w)\]]\s)([+\-*/])(?=\s[\w(])", {"+": "-", "-": "+", "*": "+", "/": "*"}),
                (3, r"\b(true|false)\b", {"true": "false", "false": "true"})]


def _brace_edits(file, wanted: set[int]):
    plain_lines = mask(b"".join(file._after).decode("utf-8", "replace"), file.suffix).split("\n")
    out = []

    def add(rank, number, start, end, new):
        line = file._after[number - 1].decode("utf-8", "replace")
        out.append((rank, number, len(line[:start].encode()), len(line[:end].encode()), new.encode()))
    for number in sorted(wanted):
        line = plain_lines[number - 1] if number <= len(plain_lines) else ""
        for rank, pattern, swap in _BRACE_FLIPS:
            for match in list(re.finditer(pattern, line))[:1]:
                add(rank, number, match.start(), match.end(), swap[match[1]])
        if file.suffix in SCRIPT:
            match = re.search(r"\breturn\s+(?=\S)([^;]+?)(?=;?\s*\}?\s*$)", line)
            if match and match[1].count("(") == match[1].count(")") and match[1].count("{") == match[1].count("}"):
                add(1, number, match.start(1), match.end(1), "undefined")
            match = re.match(r"\s*((?:await\s+)?([\w$.]+)\(.*\));?\s*$", line)
            if match and not QUIET_CALL.match(match[2]) and match[1].count("(") == match[1].count(")") and match[2] not in {"if", "for", "while", "switch", "super"}:
                add(1, number, match.start(1), match.end(1), "void 0")
    return out


def bite(work: Session, *, small: int = 12, twice: bool = True) -> dict:
    change, runner = work.change, work.runner
    units = change.code
    left_alone = {role: sum(unit.role == role for unit in change.units) for role in ("check", "words", "lock")}
    left_alone = {role: count for role, count in left_alone.items() if count}
    if not units:
        what = "only touches tests, notes or lock files" if change.units else f"is empty: nothing differs from {change.since}"
        return work.finish(verdict="nothing", line=f"The change {what}, so there is nothing for the check to notice.", unproven=[], leftAlone=left_alone)
    as_is = change.state()
    first = runner.start(as_is, probe=coverage_probe(change), runs=len(units) + 3, passes=True)
    if not first.ok:
        why = f"was stopped after {first.ms / 1000:.0f} s (runSeconds gives one run more)" if first.status == "stopped" else f"ended with code {first.code}"
        return work.finish(verdict="failing", line=f"The check {why} with your change in place, so it proves nothing yet. "
                           "narrow finds which of your edits breaks it.", unproven=[], output=first.tail())
    base, ran = _said(first), Ran(change, first)
    flaky = noisy = False
    asked_twice = not twice

    def again() -> None:
        """The change as it is, a second time: does the check answer the same, and print the same?"""
        nonlocal flaky, noisy, asked_twice
        if not asked_twice and not runner.stopped():
            asked_twice, run = True, runner.many([as_is], workers=1, fresh=True)[0]
            if run is not None and not (run.status == "stopped" and runner.stopped()):
                flaky = not run.ok
                noisy = flaky or _said(run) != base

    def verdict(run: Run | None) -> str:
        if run is None:
            return "unknown"
        if not run.ok:
            return "noticed"
        if _said(run) != base:
            again()
            return "unproven" if noisy else "shown"
        return "unproven"

    def ask(groups: list[set[int]]) -> list[tuple[str, Run | None]]:
        runs = runner.many([change.state(group) for group in groups])
        if flaky:  # a failure may be chance: it counts only when it comes three times
            for _ in range(2):
                again = [index for index, run in enumerate(runs) if run is not None and not run.ok]
                if not again or runner.stopped():
                    break
                for index, run in zip(again, runner.many([change.state(groups[index]) for index in again], fresh=True)):
                    runs[index] = run or runs[index]
        return [(verdict(run), run) for run in runs]

    everything = {unit.id for unit in units}
    found: dict[int, str] = {}
    failures: dict[int, Run] = {}
    out_together: set[int] = set()
    whole, _ = ask([everything])[0]
    if whole == "unproven":
        found, out_together = dict.fromkeys(everything, "unproven"), everything
    else:
        plenty = runner.fits(len(units) + 2)
        if plenty:
            again()
        never = {unit.id for unit in units if ran.unit(unit) is False}
        groups = [never] if len(never) > 1 else []
        if len(units) > 8:
            by_file = [[unit for unit in units if unit.path == path] for path in dict.fromkeys(unit.path for unit in units)]
            groups += [group for rows in by_file if len(rows) > 1 and (plenty or all(ran.unit(unit) is None for unit in rows))
                       and (group := {unit.id for unit in rows}) != never]
        groups = [group for group in groups if group != everything and change.readable(group)]
        for group, (answer, _run) in zip(groups, ask(groups)):
            if answer == "unproven":
                found.update(dict.fromkeys(group, "unproven"))
        alone = [unit for unit in units if unit.id not in found]
        alone.sort(key=lambda unit: (ran.unit(unit) is True, -unit.size, unit.id))

        def each(some: list[Unit]) -> set[int]:
            for unit, (answer, run) in zip(some, ask([{unit.id} for unit in some])):
                found[unit.id] = answer
                failures.pop(unit.id, None)
                if answer == "noticed":
                    failures[unit.id] = run
            return {number for number, answer in found.items() if answer == "unproven"}
        out_together = each(alone)
        if len(out_together) > 1 and ask([out_together])[0][0] not in {"unproven", "unknown"}:
            run = runner.many([change.state(out_together)], workers=1, fresh=True)[0]
            if run is not None and run.ok:  # the same files gave both answers, so what failed once before may have been chance too
                flaky = True
                out_together = each([unit for unit in alone if unit.id in failures])
            else:
                kept: set[int] = set()
                for number in sorted(out_together):
                    if runner.stopped() or ask([kept | {number}])[0][0] == "unproven":
                        kept.add(number)
                out_together = kept
        _with_their_callers(change, units, found, failures, out_together, ask)
    again()

    unproven = [unit for unit in units if found.get(unit.id) == "unproven"]
    shown = [unit for unit in units if found.get(unit.id) == "shown"]
    unknown = [unit for unit in units if found.get(unit.id, "unknown") == "unknown"]
    noticed = work.noticed = [unit for unit in units if found.get(unit.id) == "noticed"]
    small_rows, tried = _try_small(change, noticed, ran, runner, verdict, small) if small and noticed else ([], 0)
    notes = []
    if flaky:
        notes.append("The check gave both answers on the same files, so each failure here was seen three times before it counted." if whole == "unproven" or plenty else
                     "The check gave both answers on the same files, so some of this may be chance.")
    if len(unproven) > 1 and {unit.id for unit in unproven} != out_together:
        notes.append("It passes without each of these on its own, not without all of them together.")
    if unknown:
        notes.append(f"{runner.late()} Ask again with a larger seconds, or name a check that is faster." if not runner.short else runner.short)
    if work.runner.copies.left_out:
        notes.append("The project is large, so the copy left out " + ", ".join(sorted(work.runner.copies.left_out)) + ".")
    return work.finish(
        verdict="unproven" if unproven else "unknown" if unknown and not noticed else "noticed", line=_headline(units, unproven, shown, unknown, small_rows, whole),
        unproven=[{"where": unit.where, **({"in": unit.owner} if unit.owner else {}), **_instead(unit, ran)} for unit in unproven],
        **({"onlyPrinted": [unit.where for unit in shown]} if shown else {}),
        **({"notTried": [{"where": unit.where, **({"ran": False, "why": "this check never runs these lines"} if ran.unit(unit) is False else {})} for unit in unknown]} if unknown else {}),
        **({"smallBreakages": {"tried": tried, "passed": small_rows}} if tried else {}),
        noticed=len(noticed), of=len(units), checkMs=first.ms, leftAlone=left_alone, notes=notes)


def _said(run: Run):
    return plain(run.out + run.err), sorted(run.wrote.items())


def _with_their_callers(change, units, found, failures, out_together, ask) -> None:
    """A helper whose removal only breaks the line that calls it is as unproven as that line: try them out together."""
    tied = [unit for unit in units if unit.id in failures and failure(failures[unit.id]).loading]
    if not tied:
        return
    everyone = out_together | {unit.id for unit in tied}
    if len(everyone) < len(units) and len(tied) > 1 and ask([everyone])[0][0] == "unproven":
        found.update(dict.fromkeys(everyone, "unproven"))
        out_together |= everyone
        return
    groups = []
    for unit in tied:
        names = {first or second for first, second in DEFINES.findall("\n".join(unit.after))}
        users = {other.id for other in units if other.id != unit.id and names & set(NAMES.findall("\n".join(other.after)))}
        group = out_together | {unit.id} | users
        if users and len(group) < len(units) and change.readable(group):
            groups.append(group)
    for group, (answer, _run) in zip(groups, ask(groups)):
        if answer == "unproven":
            found.update(dict.fromkeys(group, "unproven"))
            out_together |= group


def _try_small(change, noticed, ran, runner, verdict, limit) -> tuple[list[dict], int]:
    queues = [sorted(small_breakages(change, unit, ran), key=lambda row: (row[0], row[1])) for unit in noticed]
    paths, chosen, lines = [unit.path for unit in noticed], [], set()
    while any(queues) and len(chosen) < limit:  # one from each piece in turn, so a long one does not use them all
        for path, queue in zip(paths, queues):
            row = next((row for row in queue if (path, row[1]) not in lines), None)
            if row is None:
                queue.clear()
            elif len(chosen) < limit:
                lines.add((path, row[1]))
                chosen.append((path, row))
                queue.remove(row)
    runs = runner.many([change.state(replace={path: row[4]}) for path, row in chosen])
    rows = [{"where": f"{path} {row[1]}", "was": row[2][:160], "stillPassesAs": row[3][:160]}
            for (path, row), run in zip(chosen, runs) if verdict(run) == "unproven"]
    return rows, sum(run is not None for run in runs)


def _list(units: list[Unit]) -> str:
    names = [unit.where for unit in units]
    return ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")


def _headline(units, unproven, shown, unknown, small_rows, whole) -> str:
    tail = f" {len(unknown)} more could not be tried in time." if unknown else ""
    if unproven and len(unproven) == len(units):
        return "The check passes without any of your change, so it proves nothing about it. Either nothing proves the change yet, or it isn't needed."
    if unproven:
        what = f"{len(unproven)} of your {len(units)} changes" if len(units) > 1 else "your change"
        reading = "nothing proves it yet, or it isn't needed" if len(unproven) == 1 else "nothing proves them yet, or they aren't needed"
        return f"The check passes without {what}: {_list(unproven)}. Either {reading}." + tail
    if shown:
        tail += f" {len(shown)} of them only change what it prints; its pass does not depend on them."
    if small_rows:
        tail += f" It still passes with {len(small_rows)} small breakage{'s' * (len(small_rows) != 1)} inside them."
    count = len(units) - len(unknown)
    if not unknown:
        return f"The check notices every part of your change ({count} of {count})." + tail
    if not count:
        return "The check passes with your change" + (", and there was no time to try it without." if whole == "unknown" else
                                                      " and fails without it. Which parts it needs could not be tried in time.")
    return f"The check notices {count} of your {len(units)} changes." + tail


def _instead(unit: Unit, ran: Ran) -> dict:
    name = unit.owner.split(".<locals>.")[0]
    if ran.loaded(unit.path) is False:
        return {"ran": False, "instead": f"This check never loads {unit.path}. Run something that uses {name or 'it'}."}
    answer = ran.unit(unit)
    if answer is False:
        return {"ran": False, "instead": f"These lines never run in this check. Use a case that reaches them{f' through {name}' if name else ''}."}
    if answer:
        return {"ran": True, "instead": f"They run, but nothing looks at what they do. Check what {name or Path(unit.path).name} returns, writes or raises."}
    return {"instead": f"Nothing in this check depends on it. Check what {name or Path(unit.path).name} does now that it did not do before."}

