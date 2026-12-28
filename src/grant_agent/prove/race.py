"""race: several fixes tried at once, each in its own copy, with the same check.

The files as they are now run too. If the check already passes without any fix, it cannot tell the fixes apart, and the
answer says so. Nothing reaches the person's files unless the caller asks for one fix to be applied.
"""
from __future__ import annotations

import difflib
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..caller_paths import on_other_server
from ..change_history import Hunk, UndoRefused, _decode, _encode, apply_hunks, apply_replace, parse_patch
from ..undo_file_guard import FileGuardError, replace_checked
from .behaviour import calls_probe, compare_calls
from .change import Change, FileChange
from .checks import MOST_S, Check, Runner, failure
from .copies import Copies, Project, ProveError

MAX_FIXES = 6


@dataclass
class Fix:
    name: str
    files: dict[str, bytes | None]


class Raced:
    """The last races of this process, so one fix can be applied by name after the caller has read the answer."""
    rows: OrderedDict[str, tuple[Project, dict[str, bytes | None], dict[str, Fix]]] = OrderedDict()

    @classmethod
    def keep(cls, project, now, fixes) -> str:
        key = uuid.uuid4().hex[:8]
        cls.rows[key] = (project, now, {fix.name: fix for fix in fixes})
        while len(cls.rows) > 20:
            cls.rows.popitem(last=False)
        return key


def _inside(project: Project, path: str) -> str:
    full = Path(path) if Path(path).is_absolute() else project.folder / path
    if on_other_server(full, lambda: (project.folder, project.root)):  # only looking at it signs in to that computer
        raise ProveError(f"{path} is not a file of this project.")
    try:
        relative = full.resolve().relative_to(project.root).as_posix()
    except ValueError:
        relative = ""
    if not relative or ".git" in PurePosixPath(relative).parts:
        raise ProveError(f"{path} is not a file of this project.")
    return relative


def _from_patch(text: str | None, hunks: list[Hunk], name: str) -> str | None:
    if text is None:
        if any(hunk.old for hunk in hunks):
            raise ProveError(f"the patch changes {name}, which does not exist")
        return "".join(line + "\n" for hunk in hunks for line in hunk.new)
    return apply_hunks(text, hunks, reverse=False)


def read_fix(project: Project, index: int, raw) -> Fix:
    """One fix: {name, patch | edits: [{path, old, new}] | files: {path: content}}."""
    raw = {"patch": raw} if isinstance(raw, str) else raw
    if not isinstance(raw, dict):
        raise ProveError("Each fix is an object with a name and one of: patch, edits, files.")
    name = str(raw.get("name") or chr(ord("A") + index))[:40]
    files: dict[str, bytes | None] = {}

    def current(path):
        data = files[path] if path in files else (project.root / path).read_bytes() if (project.root / path).is_file() else None
        return (None, "\n") if data is None else _decode(data)
    try:
        if raw.get("patch"):
            for path, hunks in parse_patch(str(raw["patch"])).items():
                path = _inside(project, path)
                text, newline = current(path)
                new = _from_patch(text, hunks, path)
                gone = f"--- a/{path}\n+++ /dev/null" in str(raw["patch"]).replace("\r\n", "\n")
                files[path] = None if gone else _encode(new, newline)
        for edit in raw.get("edits") or []:
            path = _inside(project, str(edit.get("path") or edit.get("file_path") or ""))
            text, newline = current(path)
            old, new = (str(edit.get(a, edit.get(b, ""))).replace("\r\n", "\n") for a, b in (("old", "old_string"), ("new", "new_string")))
            if text is None and old:
                raise ProveError(f"{path} does not exist")
            if edit.get("all") or edit.get("replace_all"):
                if old not in (text or ""):
                    raise ProveError(f"the old text is not in {path}")
                text = text.replace(old, new)
            else:
                text = new if text is None else apply_replace(text, [(old, new)], reverse=False)
            files[path] = _encode(text, newline)
        for path, content in (raw.get("files") or {}).items():
            path = _inside(project, path)
            files[path] = None if content is None else _encode(str(content).replace("\r\n", "\n"), current(path)[1])
    except (UndoRefused, ProveError, UnicodeDecodeError) as error:
        raise ProveError(f"Fix {name} does not fit the files as they are now: {error}") from error
    if not files:
        raise ProveError(f"Fix {name} changes nothing. Give it a patch, edits or files.")
    return Fix(name, files)


def race(folder, command: str, fixes: list, *, cwd: str = "", shell: str = "auto", limit_s: float | None = None, seconds: float | None = None,
         apply: str = "", cancelled=None) -> dict:
    began = time.perf_counter()
    project = Project(folder)
    check = Check.read(project, command, cwd=cwd, shell=shell, limit_s=limit_s)
    if not isinstance(fixes, list) or not 2 <= len(fixes) <= MAX_FIXES:
        raise ProveError(f"race compares 2 to {MAX_FIXES} fixes; give them in fixes.")
    fixes = [read_fix(project, index, raw) for index, raw in enumerate(fixes)]
    if len({fix.name for fix in fixes}) < len(fixes):
        raise ProveError("Give each fix its own name.")
    paths = sorted({path for fix in fixes for path in fix.files})
    now = {path: (project.root / path).read_bytes() if (project.root / path).is_file() else None for path in paths}
    changes = {fix.name: Change(project, [FileChange(path, now[path], data) for path, data in fix.files.items()], "now", check.command) for fix in fixes}
    probe = calls_probe(list(changes.values()))
    with Copies(project, near=paths, hint=check.command) as copies:
        runner = Runner(project, check, paths, copies, seconds=seconds or MOST_S, cancelled=cancelled)
        states = [now] + [{**now, **fix.files} for fix in fixes]
        began_runs = time.perf_counter()
        runs = runner.many(states, workers=runner.workers(len(states), all_at_once=True), probe=probe)
        while not any(run and run.ok for run in runs) and any([runner.fill(run, every=True) for run in runs if run]):
            began_runs = time.perf_counter()  # no fix passed: the copy may lack something the check reads
            runs = runner.many(states, workers=runner.workers(len(states), all_at_once=True), probe=probe)
        wall = time.perf_counter() - began_runs
        if any(run and run.ok for run in runs):
            copies.remember()
        if not any(runs):
            raise ProveError(runner.late())
        as_is, tried = runs[0], list(zip(fixes, runs[1:]))
        order = {fix.name: index for index, fix in enumerate(fixes)}

        def size(fix):
            return sum(unit.size for unit in changes[fix.name].units)

        def rank(row):
            fix, run = row
            return (run is None, not (run and run.ok), len(failure(run).tests) if run and not run.ok else 0, size(fix), run.ms if run else 0, order[fix.name])
        tried.sort(key=rank)
        best = tried[0][0] if tried[0][1] is not None and tried[0][1].ok else None
        steady = True
        if best is not None:
            again = runner.many([{**now, **best.files}], workers=1, fresh=True)[0]
            steady = again is None or again.ok
        cost = runner.cost()
    key = Raced.keep(project, now, fixes)
    rows = []
    best_run = next((run for fix, run in tried if best is not None and fix.name == best.name), None)
    for fix, run in tried:
        row = {"name": fix.name, "passes": None if run is None else run.ok, "lines": size(fix), "files": sorted(fix.files)}
        if run is not None:
            row["seconds"] = round(run.ms / 1000, 2)
            if not run.ok:
                why = failure(run)
                row["fails"] = (sorted(why.tests) or sorted(why.words) or [f"ended with code {run.code}"])[:3]
                row["output"] = run.tail(6)
            elif best_run is not None and fix.name != best.name:
                told = compare_calls(best_run, run, probe)
                row["differs"] = [f"with {best.name} {part['what'].replace(', now ', f', with {fix.name} ')}" for part in told["changed"] if "because" not in part][:3] or \
                    ["every recorded call gives the same answer"] * bool(told["calls"])
        rows.append(row)
    passing = [row["name"] for row in rows if row["passes"]]
    if as_is is not None and as_is.ok:
        breaks = [row["name"] for row in rows if row["passes"] is False]
        line = "The check already passes without any of these fixes" + (f". {_and(breaks)} break{'s' * (len(breaks) == 1)} it." if breaks else ", so it cannot tell them apart.")
    elif not passing:
        line = f"None of the {len(fixes)} fixes makes the check pass. Closest: {rows[0]['name']}."
    else:
        failing = [row["name"] for row in rows if row["passes"] is False]
        line = f"{_and(passing)} make{'s' * (len(passing) == 1)} the check pass" + (f", {_and(failing)} {'do' if len(failing) > 1 else 'does'} not" if failing else "") + "."
        if len(passing) > 1:
            line += f" {best.name} is the smallest, with {rows[0]['lines']} changed lines."
    spent = sum(run.ms for run in runs if run is not None) / 1000
    count = sum(run is not None for run in runs)
    notes = [f"{count} runs in {wall:.1f} s; one after another they take {spent:.1f} s." if wall < spent else
             f"{count} runs, one at a time, and making the copy took {wall:.1f} s: this PC had no room for more at once."]
    if None in runs:
        notes.append(f"{'The files as they are and ' * (as_is is None)}{sum(run is None for run in runs[1:])} of the fixes could not be tried. {runner.late()}")
    if not steady:
        notes.append(f"{best.name} passed once and failed once, so this check does not answer the same way every time.")
    result = {"ok": True, "verdict": "already" if as_is is not None and as_is.ok else "won" if passing else "none", "line": line, "race": key, "fixes": rows,
              "check": check.command, "notes": notes + runner.reached(), "cost": {"seconds": round(time.perf_counter() - began, 1), **cost}}
    if apply:
        chosen = (best.name if best is not None else "") if apply == "best" else apply
        result["applied"] = take(key, chosen) if chosen and result["verdict"] == "won" else {"ok": False, "why": "Nothing was applied: no fix won."}
    return result


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def edits_of(key: str, name: str) -> tuple[Project, dict[str, tuple[bytes | None, bytes | None]]]:
    if key not in Raced.rows:
        raise ProveError("That race is no longer known here; run it again.")
    project, now, fixes = Raced.rows[key]
    if name not in fixes:
        raise ProveError(f"That race had no fix called {name}. It had {_and(list(fixes))}.")
    return project, {path: (now[path], data) for path, data in fixes[name].files.items()}


def take(key: str, name: str) -> dict:
    """Write one raced fix into the project, only where the files are still exactly what the race started from."""
    project, rows = edits_of(key, name)
    written, path = [], ""
    try:
        for path, (before, after) in rows.items():
            (project.root / path).parent.mkdir(parents=True, exist_ok=True)
            replace_checked(project.root, project.root / path, before, after, max_bytes=20_000_000)
            written.append((path, before, after))
    except (FileGuardError, OSError) as error:
        for name_, before, after in reversed(written):
            replace_checked(project.root, project.root / name_, after, before, max_bytes=20_000_000)
        if getattr(error, "code", "") == "unsupported_host":
            return {"ok": False, "why": "Nothing was applied: Neyvia writes a raced fix itself only on Windows so far. Make this change with your own edit tool.", "patch": as_patch(key, name)}
        return {"ok": False, "why": f"Nothing was applied: {path} changed since the race, or another program holds it."}
    return {"ok": True, "name": name, "files": sorted(rows)}


def as_patch(key: str, name: str) -> str:
    """The same fix as a diff, for a caller that edits with its own tools."""
    _project, rows = edits_of(key, name)
    out = []
    for path, (before, after) in rows.items():
        old, new = ((data or b"").decode("utf-8", "replace").replace("\r\n", "\n").splitlines(keepends=True) for data in (before, after))
        out += difflib.unified_diff(old, new, f"a/{path}" if before is not None else "/dev/null", f"b/{path}" if after is not None else "/dev/null")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in out)
