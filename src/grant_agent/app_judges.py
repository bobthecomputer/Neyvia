"""LAYA judges for the integrated apps: a Unity run, a Roblox place with its play test, a security scan and a file
read by Decompiling.

Each judge turns what actually happened (run receipts and frames, the reach check, scan findings, the parsed file) into
a Scene and runs the shared predicate evaluator in scene_core, the LAYA path the Craft apps use. ``goal`` is true only
when no error predicate fired and every goal the caller asked for is a measured fact of the result; false when an error
fired or a goal is missed; None when something the answer needs was not seen. ``unobserved`` says what that is and what
to do about it.
"""
from __future__ import annotations

import calendar
import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

from .read_apart import read_apart

DOMAINS = ("unity-run", "roblox-run", "security-scan", "decompile")
_SEVERITY = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "MODERATE": 2, "LOW": 1, "NONE": 0}


def _rule(identity: str, kind: str, field: str, op: str, value: Any, severity: str, text: str, action: str) -> dict:
    condition = {"all": [{"field": "kind", "op": "eq", "value": kind}, {"field": field, "op": op, "value": value}]}
    return {"id": identity, "condition": condition, "severity": severity, "evidence": [field], "fix": {"action": action}, "text": text}


VOCABULARY: dict[str, list[dict]] = {
    "unity-run": [
        _rule("run-not-passed", "unity-run", "measurements.passed", "eq", 0, "error", "Unity did not finish the run: a stage failed.", "read-the-log"),
        _rule("compile-errors", "unity-run", "measurements.compileErrors", "gt", 0, "error", "The scripts do not compile.", "fix-the-scripts"),
        _rule("play-errors", "unity-run", "measurements.playErrors", "gt", 0, "error", "Errors were logged while the scene played.", "read-the-console"),
        _rule("flat-frame", "frame", "measurements.contrast", "lt", 3, "error", "A picture is one flat colour: the camera sees nothing.", "aim-the-camera"),
        _rule("black-frame", "frame", "measurements.brightness", "lt", 6, "error", "A picture is black.", "add-a-light"),
        _rule("magenta-frame", "frame", "measurements.magenta", "gt", 0.02, "error", "Magenta on screen: a material or shader is missing.", "fix-the-material"),
    ],
    "roblox-run": [
        _rule("script-errors", "place", "measurements.scriptErrors", "gt", 0, "error", "A script has a syntax error.", "fix-the-script"),
        _rule("unreachable-parts", "place", "measurements.unreachable", "gt", 0, "error", "Some parts cannot be reached from the spawn.", "tune"),
        _rule("goal-unreachable", "place", "measurements.goalBlocked", "gt", 0, "error", "The goal cannot be reached from the spawn.", "tune"),
        _rule("place-problems", "place", "measurements.problems", "gt", 0, "warning", "The place check found problems.", "read-the-check"),
        _rule("test-did-not-finish", "playtest", "measurements.played", "eq", 0, "error", "The play test did not run to the end.", "play-test-again"),
        _rule("test-errors", "playtest", "measurements.errors", "gt", 0, "error", "Errors were logged during the play test.", "fix-the-script"),
        _rule("goal-missed", "playtest", "measurements.missedGoal", "gt", 0, "error", "The character never reached the goal.", "tune"),
        _rule("test-failed", "playtest", "measurements.saidNo", "gt", 0, "error", "The place's own test says that it did not pass.", "read-the-test"),
        _rule("blank-screenshot", "playtest", "measurements.badShots", "gt", 0, "error", "A screenshot is blank or missing.", "check-the-camera"),
    ],
    "security-scan": [
        _rule("known-exploited", "vulnerability", "measurements.kev", "eq", 1, "error", "Attackers are using this one now (it is on CISA's list).", "update-the-package"),
        _rule("critical", "vulnerability", "measurements.severity", "ge", 4, "error", "Critical severity.", "update-the-package"),
        _rule("high", "vulnerability", "measurements.severity", "eq", 3, "error", "High severity.", "update-the-package"),
        _rule("moderate", "vulnerability", "measurements.severity", "eq", 2, "warning", "Moderate severity.", "update-the-package"),
        _rule("low", "vulnerability", "measurements.severity", "eq", 1, "warning", "Low severity.", "review"),
        _rule("unrated", "vulnerability", "measurements.rated", "eq", 0, "warning", "How serious this one is, is not known here.", "review"),
        _rule("none-checked", "scan", "measurements.noneChecked", "eq", 1, "error", "None of the packages listed here could be checked.", "use-a-lockfile"),
        _rule("not-asked", "scan", "measurements.unanswered", "gt", 0, "error", "Some packages could not be checked (offline, or the database did not answer).", "scan-online"),
        _rule("not-read", "scan", "measurements.unread", "gt", 0, "error", "Some files or folders could not be read, so the packages in them were not checked.", "make-them-readable"),
        _rule("stopped-early", "scan", "measurements.stoppedEarly", "eq", 1, "error", "There is too much here for one scan: the rest was not checked.", "scan-the-subfolders"),
        _rule("not-looked-up", "scan", "measurements.undetailed", "gt", 0, "error", "Some known problems were found but not looked up, so how serious they are is not known.", "fix-these-and-scan-again"),
        _rule("not-covered", "scan", "measurements.uncovered", "gt", 0, "warning", "Some packages are of a kind this scan cannot check.", "check-them-yourself"),
        _rule("no-exact-version", "scan", "measurements.unpinned", "gt", 0, "warning", "Some packages have no exact version, so they were not checked.", "use-a-lockfile"),
        _rule("writable-code", "binary", "measurements.writableCode", "gt", 0, "warning", "A program has a section that can be both written and run.", "review"),
        _rule("weak-build", "binary", "measurements.missingProtections", "gt", 0, "warning", "A program is built without some memory protections.", "rebuild-with-protections"),
    ],
    "decompile": [
        _rule("cut-off", "file", "measurements.cutOff", "gt", 0, "error", "The file ends before it should, so only a part of it was read.", "get-a-whole-copy"),
        _rule("unknown-format", "file", "measurements.known", "eq", 0, "error", "This file is not a format Neyvia can read.", "try-strings"),
        _rule("packed", "file", "measurements.packedSections", "gt", 0, "warning", "It looks packed or compressed, so text and imports may be hidden.", "unpack-first"),
        _rule("writable-code", "file", "measurements.writableCode", "gt", 0, "warning", "It has a section that can be both written and run.", "review"),
        _rule("unsigned", "file", "measurements.unsigned", "gt", 0, "warning", "No signature inside the file. Windows' own files are often signed through a catalog, which is not checked here.", "check-where-it-came-from"),
    ],
}


# ---- what happened, as a Scene ---------------------------------------------------------------------------------

def _newer(paths, since: float):
    """Those of these files that were written, moved in or copied in after ``since``."""
    for path in paths:
        try:
            stat = os.lstat(path)
        except OSError:
            continue
        if max(stat.st_mtime, stat.st_ctime) > since:  # a file moved or copied in keeps its old mtime
            yield Path(path)


def unity_run_dir(project: str | Path, run: str | None = None) -> Path:
    base = (Path(project).expanduser() / ".neyvia" / "unity-runs").resolve()
    if run:
        folder = (Path(run) if Path(run).is_absolute() else base / run).resolve()
        if folder.parent != base:
            raise ValueError("That run does not belong to this project")
    else:
        done = sorted((p for p in base.glob("*") if (p / "result.json").is_file()), reverse=True)
        if not done:
            raise ValueError("No finished Unity run to judge: run gamedev.unity_change first")
        folder = done[0]
    if not (folder / "result.json").is_file():
        raise ValueError("That Unity run has no result yet")
    return folder


def _frame(path: Path) -> dict:
    from PIL import Image, ImageStat
    with Image.open(path) as opened:
        image = opened.convert("RGB").resize((160, 90))
    grey = ImageStat.Stat(image.convert("L"))
    pixels = image.tobytes()
    magenta = sum(1 for i in range(0, len(pixels), 3) if pixels[i] > 200 and pixels[i + 1] < 70 and pixels[i + 2] > 200)
    return {"brightness": round(grey.mean[0], 1), "contrast": round(grey.stddev[0], 1), "magenta": round(magenta / (160 * 90), 4)}


def _difference(a: Path, b: Path) -> float:
    from PIL import Image, ImageChops, ImageStat
    with Image.open(a) as first, Image.open(b) as second:
        x, y = first.convert("L").resize((160, 90)), second.convert("L").resize((160, 90))
    return round(ImageStat.Stat(ImageChops.difference(x, y)).mean[0], 2)


def _project_files(project: Path):
    """What a person or an agent changes in a Unity project. The time of a folder is the only trace of a deleted file."""
    for top in ("Assets", "Packages", "ProjectSettings"):
        for folder, folders, names in os.walk(project / top):
            folders[:] = [f for f in folders if f != "com.neyvia.bridge"]  # Neyvia's own; it refreshes it by itself
            if ".DS_Store" not in names:  # Finder writes one when somebody only looks into the folder
                yield folder
            yield from (os.path.join(folder, name) for name in names if not name.startswith("."))


def _names(paths) -> set[str]:
    """Each object by its path in the scene and by its own name."""
    paths = {str(p) for p in paths if p}
    return paths | {p.rsplit("/", 1)[-1] for p in paths}


def _after(ops: list[dict]) -> tuple[set[str], set[str]]:
    """The objects that these ops, all done, left in the scene, and those that they deleted, by their paths."""
    there, gone = set(), set()
    for op in ops:
        path = op.get("target")
        if op.get("op") in {"create", "import", "light"}:
            path = op.get("name")
            if path and op.get("parent") and op["op"] != "light":  # Unity puts a new light at the top of the scene
                path = f"{op['parent']}/{path}"
        if path and op.get("op") == "delete":
            gone.add(path)
            there = {p for p in there if not f"{p}/".startswith(f"{path}/")}
        elif path:
            there.add(path)
    return there, gone


def _unity(source: dict) -> tuple[list[dict], dict]:
    folder = unity_run_dir(source["project"], source.get("run"))
    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    try:
        job = json.loads((folder / "job.json").read_text(encoding="utf-8"))  # what the run was asked to look at
    except (OSError, ValueError):
        job = {}
    frames, pictures = [Path(f) for f in result.get("frames") or []], {}
    for frame in frames:
        try:
            pictures[frame] = _frame(frame)
        except (OSError, SyntaxError):  # deleted or damaged since the run
            continue
    played = bool(result.get("playedSeconds"))
    unobserved = []
    if result.get("ok"):  # a run that failed has its answer
        if not frames:
            unobserved.append("No picture was captured, so nobody has seen the scene. Add a camera to it, then play the project again.")
        elif len(pictures) < len(frames):
            unobserved.append(f"Only {len(pictures)} of the {len(frames)} pictures of this run could be opened; the others are gone or damaged. Play the project again.")
        if not played:
            unobserved.append("The scene was not played in this run, so nobody knows whether it plays without errors. Play it for a few seconds.")
        if folder == unity_run_dir(source["project"]):  # an earlier run is history: every later one changed the project
            newer = next(_newer(_project_files(folder.parents[2]), (folder / "result.json").stat().st_mtime), None)
            if newer:
                unobserved.append(f"The project is newer than this run ({newer.name}), so the run may not show it as it is now. Play the project again.")
    nodes = [{"id": "run", "kind": "unity-run", "attributes": {"intent": str(result.get("intent") or "")[:400], "run": folder.name},
              "measurements": {"passed": int(bool(result.get("ok"))), "compileErrors": len(result.get("compileErrors") or []),
                               "playErrors": int(result.get("playErrors") or 0) if played else None, "frames": len(pictures)}}]
    nodes += [{"id": "frame:" + f.stem, "kind": "frame", "attributes": {"name": f.stem}, "measurements": facts} for f, facts in pictures.items()]
    edit = next((f for f in pictures if f.stem == "edit"), None)
    motion = result.get("motion") or []
    ops = [op for op in job.get("ops") or [] if isinstance(op, dict)]
    # Unity stops at the first op that fails, so a run that got past them did them all. The receipt's own list is not
    # enough: it leaves out, without a word, an object that lies in another one or shares its name.
    applied = result.get("ok") or any(row.get("name") == "apply" and row.get("ok") for row in result.get("stages") or [])
    there, gone = _after(ops) if applied else (set(), set())
    there |= {str(row["path"]) for row in (result.get("receipt") or {}).get("objects") or [] if isinstance(row, dict) and row.get("path")}
    there |= {m["path"] for m in motion}
    holders = {path[:i] for path in there for i, letter in enumerate(path) if letter == "/"}
    info = {"run": str(folder), "sheet": result.get("sheet"), "paths": there, "objects": _names(there | holders), "gone": gone, "played": played,
            "looked": {str(p) for p in [*(job.get("track") or []), *(op.get(key) for op in ops for key in ("name", "target"))]}, "followed": _names(m["path"] for m in motion),
            "moving": _names(m["path"] for m in motion if m.get("travelled", 0) > 0.01 or m.get("turnedDegrees", 0) > 1),
            "changed": max((_difference(edit, f) for f in pictures if f != edit), default=None) if edit else None, "unobserved": unobserved,
            "details": [str(line)[:300] for line in (result.get("compileErrors") or [])[:3]] + ([str(result["error"])[:300]] if result.get("error") else [])}
    return nodes, info


def play_tests(place: Path) -> list[dict]:
    """Saved play tests of this place file (hidden Studio tests and bridge play tests), newest first."""
    home = place.parent / ".neyvia" / "roblox"
    paths = list((home / "studio-tests").glob("*/receipt.json")) + list((home / "playtests").glob("*.json"))
    rows = []
    for path in sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if Path(str(data.get("place") or "")).name.casefold() == place.name.casefold():
            rows.append({**data, "receiptPath": str(path)})
    return rows


def _ran(test: dict) -> bool:
    """Whether the place itself ran. A Studio that is signed out, updating or closed too early says nothing about it."""
    status = test.get("status", "played")
    if status == "played":
        return True
    # Ended early means that nothing was heard from the place, unless its scripts logged errors. A failed swap played an older version.
    silent = status == "warm-swap-failed" or status == "ended-early" and not test.get("errors")
    return test.get("startedPlayAfter") is not None and not silent


def _latest_test(place: Path, digest: str) -> dict | None:
    """The newest play test of this exact version of the place; one that never started only when there is no other."""
    rows = [row for row in play_tests(place) if row.get("placeSha256") and digest.startswith(str(row["placeSha256"]))]
    return next((row for row in rows if _ran(row)), rows[0] if rows else None)


def _play_line(test: dict) -> str | None:
    from .app_desks import _play_line as line
    return line(test)


def _roblox(source: dict) -> tuple[list[dict], dict]:
    import hashlib
    from .roblox_studio import check_place
    root = Path(source["root"])
    place = Path(source["place"])
    place = place if place.is_absolute() else root / place
    if not place.is_file():
        raise ValueError(f"No place at {place}")
    check = check_place(place)
    test = _latest_test(place, hashlib.sha256(place.read_bytes()).hexdigest())
    ran = bool(test) and _ran(test)
    reach = check.get("reach") or {}
    broken = [row for row in check.get("scripts") or [] if any(f.get("severity") == "error" for f in row.get("findings") or [])]
    nodes = [{"id": "place", "kind": "place", "attributes": {"name": place.name},
              "measurements": {"scriptErrors": len(broken), "unreachable": len(reach.get("unreachable") or []),
                               "goalBlocked": int(bool(reach.get("goal")) and not reach.get("goalReachable")),
                               "problems": len(check.get("problems") or [])}}]
    played = None if test and not ran else ran and test.get("status", "played") == "played"
    info = {"place": str(place), "test": test, "check": check, "played": played,
            "reachedGoal": None, "unobserved": [], "details": [str(p)[:300] for p in (check.get("problems") or [])[:4]]}
    if ran:
        value = test.get("value") if isinstance(test.get("value"), dict) else test
        errors = test.get("errors") or value.get("errors") or []
        missed = "reachedGoal" in value and not value.get("reachedGoal")
        said = value.get("reachedGoal", value.get("passed"))  # a place with its own test script reports only passed
        info["reachedGoal"] = None if said is None else bool(said)
        nodes.append({"id": "playtest", "kind": "playtest", "attributes": {"at": test.get("at")},
                      "measurements": {"played": int(info["played"] and bool(test.get("succeeded"))), "errors": len(errors),
                                       "missedGoal": int(missed), "saidNo": int(value.get("passed") is False and not missed),
                                       "badShots": len(test.get("shotProblems") or [])}})
        if info["played"] and test.get("succeeded") and said is None:
            info["unobserved"].append("The play test ran but did not say whether it passed. Let its script end with "
                                      "EndTest({passed = true}) when all is well, then play test again.")
        info["details"] += [str(line)[:300] for line in errors[:3]]
        info["details"] += [str(_play_line(test))[:300]] if test.get("plain") and test.get("status") != "ended-early" else []
    elif test:
        info["unobserved"].append("The play test of this version did not start, so nobody has seen the place run. Play test it again. "
                                  + str(_play_line(test) or "")[:300])
    else:
        info["unobserved"].append("This version has not been play tested, so nobody has seen the place run. Play test it, then ask again.")
    return nodes, info


def scan_record(root: Path, source: dict) -> dict:
    """The saved Evidence of a security scan: by evidenceId, or the newest one for this folder."""
    from .neyvia_rea import Evidence
    ledger = Evidence(Path(root))
    identity = source.get("evidenceId")
    if not identity:
        wanted = str(Path(str(source.get("path") or "")).expanduser().resolve()).casefold()
        rows = [r for r in ledger.rows() if r.get("operation") == "rea.security_scan"
                and str((r.get("subject") or {}).get("path") or "").casefold() == wanted]
        if not source.get("path") or not rows:
            raise ValueError("No security scan of that folder yet: run rea.security_scan first")
        identity = sorted(rows, key=lambda r: r.get("recordedAt") or "")[-1]["evidenceId"]
    record = ledger.get(str(identity))
    if record.get("operation") != "rea.security_scan":
        raise ValueError("That Evidence record is not a security scan")
    if (record.get("result") or {}).get("truncated"):
        raise ValueError("That scan was too large to keep whole: scan again with a smaller detailLimit")
    return record


def _cvss(vector: str) -> int:
    """The severity in a CVSS 3 vector, by the published formula for its base score; 0 when it cannot be read. Many
    advisories, most of those for Rust, give the vector and no word."""
    if not vector.startswith("CVSS:3."):
        return 0
    part = dict(piece.split(":", 1) for piece in vector.split("/") if ":" in piece)
    changed = part.get("S") == "C"
    try:
        kept = math.prod(1 - {"H": 0.56, "L": 0.22, "N": 0}[part[key]] for key in "CIA")
        reach = (8.22 * {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}[part["AV"]] * {"L": 0.77, "H": 0.44}[part["AC"]] * {"N": 0.85, "R": 0.62}[part["UI"]]
                 * ({"N": 0.85, "L": 0.68, "H": 0.5} if changed else {"N": 0.85, "L": 0.62, "H": 0.27})[part["PR"]])
    except KeyError:
        return 0
    impact = 7.52 * (0.971 - kept) - 3.25 * (0.98 - kept) ** 15 if changed else 6.42 * (1 - kept)
    score = min((impact + reach) * (1.08 if changed else 1), 10) if impact > 0 else 0
    score = math.ceil(round(score * 100000) / 10000) / 10  # up to one decimal, as the standard rounds
    return 4 if score >= 9 else 3 if score >= 7 else 2 if score >= 4 else 1 if score > 0 else 0


def _some(names) -> str:
    names = list(dict.fromkeys(names))
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def _changed(result: dict, target: Path, since: float) -> set[str]:
    """The lists of packages that were written, moved in or taken away since the scan began."""
    from .rea_security import _walk
    read = {str(source["file"]) for source in result.get("inventorySources") or []}
    lists = {str(path) for path in ([target] if target.is_file() else _walk(target)) if not path.name.lower().endswith((".exe", ".dll", ".so", ".dylib"))}
    return {str(path) for path in _newer(read | lists, since)} | {path for path in read if not os.path.lexists(path)}


def _security(source: dict) -> tuple[list[dict], dict]:
    from .rea_security import CACHE_TTL
    record = scan_record(Path(source["root"]), source)
    result = record["result"]
    summary = result.get("summary") or {}
    binaries = result.get("binaries") or []
    unknown = result.get("unknown") or []
    findings, unobserved, changed = result.get("findings") or [], [], set()
    since = result.get("startedAt") or calendar.timegm(time.strptime(record["recordedAt"], "%Y-%m-%dT%H:%M:%SZ"))
    target = Path(result["target"]) if result.get("target") else None  # the oldest records do not name it
    if target and not target.exists():
        unobserved.append(f"{target.name} is not where it was scanned any more. Scan it where it is now.")
    elif target:
        changed = _changed(result, target, since)
    if changed:
        unobserved.append(f"Changed since this scan: {_some(sorted(Path(path).name for path in changed))}. Scan the folder again.")
        findings = [row for row in findings if not row.get("sources") or not changed.issuperset(row["sources"])]
    days = max(CACHE_TTL.values()) // 86400  # online, the scanner itself trusts no saved answer longer
    if time.time() - min(since, (result.get("cache") or {}).get("oldest", since)) > days * 86400:
        unobserved.append(f"What this scan knows is more than {days} days old, and new problems are published every day. Scan again while online.")
    # The scan counts what it left out; the list itself is cut at 500. Older records have only the list.
    missed = {"unread": 0, "uncovered": 0, **(summary.get("notChecked") or {
        "unanswered": sum(1 for u in unknown if str(u.get("reason", "")).startswith("not queried")),
        "unpinned": sum(1 for u in unknown if str(u.get("reason", "")).startswith("no exact version"))})}
    if not int(summary.get("packages") or 0) + len(binaries) + sum(missed.values()):
        unobserved.append("No lockfile or other list of packages was found here, so nothing was checked. Pick the project's own folder, or add its lockfile.")
    none_checked = "notChecked" in summary and not summary.get("queried") and not missed["unanswered"] and (missed["uncovered"] or missed["unpinned"])
    if changed:  # what was left out then can be in order now
        missed, summary, none_checked = dict.fromkeys(missed, 0), {}, False
    if missed["unpinned"] > summary.get("settled", missed["unpinned"]) and not none_checked:
        loose = [os.path.relpath(u["file"], target) if target and u.get("file") else str(u.get("package")) for u in unknown if u.get("why") == "unpinned" and not u.get("settled")]
        unobserved.append(f"Not checked, because no exact version is known: {_some(loose) or 'some packages'}. Add a lockfile or pin the versions, then scan again.")

    def names(row: dict) -> set:
        return {(row.get("package"), name) for name in (row.get("id"), *(row.get("aliases") or []))}
    ranks = [_SEVERITY.get(str(row.get("severity") or "").upper(), 0) or _cvss(str(row.get("cvss") or "")) for row in findings]
    # One problem is often published twice (PYSEC and GHSA) and rated only once: the twin says how serious it is.
    known = {name: rank for rank, row in sorted(zip(ranks, findings), key=lambda pair: pair[0]) for name in names(row)}
    severity = [rank or max(known[name] for name in names(row)) or None for rank, row in zip(ranks, findings)]
    unrated = [str(row.get("id")) for rank, row in zip(severity, findings) if not rank]
    if unrated:
        unobserved.append(f"How serious these are is not known here: {_some(unrated)}. Look them up on osv.dev, or update the packages.")
    # What the rules above call an error or a warning still leaves open what a goal asks about.
    left = [str(u.get("package")) for u in unknown if u.get("why") == "uncovered"]
    open_goals = bool(unobserved or not summary.get("queried") or summary.get("stoppedEarly") or summary.get("undetailed")
                      or sum(missed.values()) > summary.get("settled", 0))
    compared = not findings or not ((result.get("sources") or {}).get("kev") or {}).get("stale")
    if not compared:
        unobserved.append("The list of problems that attackers use now (CISA's) was not available, so the known problems were not compared with it. Scan again while online.")
    nodes = [{"id": "scan", "kind": "scan", "attributes": {"target": result.get("target")},
              "measurements": {**missed, "noneChecked": int(bool(none_checked)), "stoppedEarly": int(bool(summary.get("stoppedEarly"))),
                               "undetailed": int(summary.get("undetailed") or 0)}}]
    for i, row in enumerate(findings[:1500]):
        nodes.append({"id": f"vuln:{i}", "kind": "vulnerability",
                      "attributes": {"package": row.get("package"), "id": row.get("id"), "summary": str(row.get("summary") or "")[:300]},
                      "measurements": {"kev": 1 if row.get("kev") else 0 if compared else None, "severity": severity[i], "rated": int(bool(severity[i]))}})
    weak: dict[str, dict] = {}
    for row in result.get("binaryFindings") or []:
        entry = weak.setdefault(str(row.get("path")), {"writableCode": 0, "missingProtections": 0})
        if row.get("kind") == "writable-executable-section":
            entry["writableCode"] += 1
        if row.get("kind") == "missing-mitigations":
            entry["missingProtections"] += len(row.get("missing") or [])
    nodes += [{"id": f"binary:{i}", "kind": "binary", "attributes": {"path": path}, "measurements": facts}
              for i, (path, facts) in enumerate(list(weak.items())[:400])]
    info = {"evidenceId": record["evidenceId"], "target": result.get("target"), "worst": max((rank or 0 for rank in severity), default=0), "open": open_goals, "compared": compared,
            "left": f"Not checked here: {_some(left)}. Look these up yourself." if left else "" if summary.get("queried") or unobserved else "No package was looked up here.",
            "exploited": any(f.get("kev") for f in findings), "unobserved": unobserved, "details": []}
    return nodes, info


# The words that a goal can use for the format of a file: those of the reader, and those that people use for the same.
_FORMATS = {"pe", "elf", "macho", "zip", "asar", "pdf", "png", "sqlite", "wasm", "dex", "java-class", "javascript", "text", "pak", "heaps-pak",
            "hashlink", "godot-pck", "unity-assetbundle"}
_ALIASES = {"mach-o": "macho", "exe": "pe", "dll": "pe"}
_PACKED = {"tar", "tgz", "gz"}  # the reader calls every gzip a tar, so these are looked at here
_INSIDE_ZIP = {"docx": "word/", "xlsx": "xl/", "pptx": "ppt/", "apk": "AndroidManifest.xml", "jar": "META-INF/MANIFEST.MF"}


def _is_tar(path: Path, mode: str = "r") -> bool:
    import tarfile
    try:
        with tarfile.open(path, mode) as opened:
            return opened.firstmember is not None  # a file of zeros opens as a tar with nothing in it
    except (OSError, EOFError, tarfile.TarError):
        return False


def _is_format(info: dict, word: str) -> bool:
    if word in _PACKED or word in _INSIDE_ZIP:
        return read_apart("app_judges", "holds_format", str(info["path"]), word)
    return info["format"] == _ALIASES.get(word, word) and (word not in {"exe", "dll"} or info["dll"] == (word == "dll"))


def holds_format(path: str, word: str) -> bool:
    """``_is_format`` for a file that holds others, inside a reader process."""
    import zipfile
    if word in _PACKED:
        with open(path, "rb") as file:
            zipped = file.read(2) == b"\x1f\x8b"
        return (word == "tar" or zipped) and (word == "gz" or _is_tar(path))
    try:  # every .docx is a zip, but not every zip is a .docx
        with zipfile.ZipFile(path) as opened:
            return any(name.startswith(_INSIDE_ZIP[word]) for name in opened.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


def read_file(path: Path) -> dict:
    """What Decompiling can say about one file without running it."""
    from .neyvia_rea import guard_path
    path = guard_path(str(path))
    if not path.is_file():
        raise ValueError("Pick one file to judge")
    return read_apart("app_judges", "file_facts", str(path))


def file_facts(path: str) -> dict:
    """The facts of ``read_file``, inside a reader process."""
    from .rea_formats import Mapped, cut_off, detect_format, parse_elf, parse_macho, parse_pe
    path = Path(path)
    detected = detect_format(path)
    fmt = "tar" if detected["format"] == "unknown" and _is_tar(path) else detected["format"]  # the reader knows only a gzip as one
    facts = {"format": fmt, "bytes": path.stat().st_size, "imports": None, "numbered": [], "packed": [], "writable": [], "unsigned": False, "dll": False, "cutOff": False}
    if fmt in {"pe", "elf", "macho"}:
        with Mapped(path) as mapped:
            parsed = {"pe": parse_pe, "elf": parse_elf, "macho": parse_macho}[fmt](mapped)
        facts["cutOff"] = bool(cut_off(parsed))
        for section in parsed.get("sections") or []:
            if section.get("executable") and section.get("writable"):
                facts["writable"].append(section.get("name"))
            least = 4 * 1024 if section.get("executable") else 64 * 1024  # code is never that dense; a small table or picture can be
            if (section.get("entropy") or 0) > 7.2 and (section.get("rawSize") or section.get("size") or 0) > least and section.get("name") != ".rsrc":
                facts["packed"].append(section.get("name"))
        if fmt == "pe":
            libraries = [*(parsed.get("imports") or []), *(parsed.get("delayImports") or [])]
            facts["imports"] = [f["name"] for lib in libraries for f in lib.get("functions") or [] if f.get("name")]
            facts["numbered"] = [str(lib.get("library")) for lib in libraries if any("ordinal" in f for f in lib.get("functions") or [])]
            facts["unsigned"] = not (parsed.get("signature") or {}).get("authenticodePresent")
            facts["dll"] = parsed["header"]["isDll"]
    return facts


def _has_text(path: Path, needle: str) -> bool | None:
    return read_apart("app_judges", "holds_text", str(path), needle)


def holds_text(path: str, needle: str) -> bool | None:
    """``_has_text``, inside a reader process. None: it is not there as Unicode or as the usual text of Western Windows, and other old encodings are not searched."""
    import unicodedata
    from .rea_formats import Mapped
    kinds = ("utf-8", "utf-16-le", "utf-16-be")  # the last one is how a binary .plist of the Mac holds every text that is not ASCII
    ways, covered = {needle.encode(kind) for kind in kinds}, needle.isascii()
    for form in ("NFC", "NFD") if not covered else ():  # a Mac may write an accent as a letter of its own
        text = unicodedata.normalize(form, needle)
        ways |= {text.encode(kind) for kind in kinds}
        try:
            ways.add(text.encode("cp1252"))
            covered = True
        except UnicodeEncodeError:
            pass
    with Mapped(Path(path)) as mapped:
        if any(mapped.data.find(way) >= 0 for way in ways):
            return True
        try:
            if not covered:
                str(mapped.data, "utf-8")  # a file that is Unicode from end to end holds no older text
            return False
        except UnicodeDecodeError:
            return None


def _hides_text(info: dict) -> bool:
    return bool(info["packed"]) or read_apart("app_judges", "holds_packed_parts", str(info["path"]), info["format"])


def holds_packed_parts(path: str, fmt: str) -> bool:
    """``_hides_text``, inside a reader process. Whether text can be in the file and still not be found: it is packed, or holds compressed parts. An installer
    carries them behind the program, among its resources or in the middle, so the whole file is sampled."""
    import zlib
    from .rea_formats import Mapped
    if fmt in {"zip", "tar", "pdf", "pak", "godot-pck", "unity-assetbundle"} and not (fmt == "tar" and _is_tar(path, "r:")):
        return True  # a plain .tar holds its files as they are
    block, piece = 64 * 1024, 16 * 1024
    with Mapped(Path(path)) as mapped:
        dense = hidden = total = 0
        for start in range(0, mapped.size, max(block, mapped.size // 512)):  # every block of a file up to 32 MB
            sample = bytes(mapped.data[start:start + block])
            parts = [(len(zlib.compress(part, 1)), len(part)) for part in (sample[at:at + piece] for at in range(0, len(sample), piece))]
            size = sum(small for small, _ in parts)
            dense = dense + len(sample) if size > 0.95 * len(sample) else 0  # it cannot get any smaller
            if dense > block:  # one block alone can be a picture or a table of keys
                return True
            total += size
            hidden += sum(small for small, whole in parts if small > 0.95 * whole and whole >= 1024)  # a few words cannot get smaller either
    return hidden > total / 2  # unless it is most of what the file holds: a small packed program has nothing else


def _decompile(source: dict) -> tuple[list[dict], dict]:
    path = Path(source["path"]).expanduser()
    path = path if path.is_absolute() else Path(source["root"]) / path
    facts = read_file(path)
    known = facts["format"] not in {"unknown", "data", None, ""}
    nodes = [{"id": "file", "kind": "file", "attributes": {"name": path.name, "format": facts["format"]},
              "measurements": {"known": int(known), "packedSections": len(facts["packed"]), "writableCode": len(facts["writable"]),
                               "unsigned": int(facts["unsigned"]), "cutOff": int(facts["cutOff"])}}]
    return nodes, {**facts, "path": str(path.resolve()), "details": []}


_TRANSCRIBE = {"unity-run": _unity, "roblox-run": _roblox, "security-scan": _security, "decompile": _decompile}


def _scene(domain: str, source: dict) -> tuple[dict, dict]:
    nodes, info = _TRANSCRIBE[domain](source)
    left = info.setdefault("unobserved", [])
    # Truncated is scene_core's word for not complete: such a scene is never admitted as fine, or learned as an example of it.
    return {"surface": domain, "nodes": nodes, "truncated": bool(left), "unobserved": left}, info


def adapter(domain: str):
    """The scene_core adapter, so neyvia.scene.transcribe and neyvia.laya.judge work on these domains too."""
    from .scene_core import Adapter
    return Adapter(transcribe=lambda source: _scene(domain, source)[0],
                   vocabulary=lambda: VOCABULARY[domain])


# ---- goals -----------------------------------------------------------------------------------------------------

def _goals(domain: str, brief: dict, info: dict) -> tuple[list[str], list[str], list[str], list[str]]:
    """The goals that are met, missed and not known, and what else to say about the last ones."""
    met, misses, unknown, why = [], [], [], []

    def say(ok: bool | None, text: str, reason: str = ""):
        (unknown if ok is None else met if ok else misses).append(text)
        if ok is None and reason and reason not in why:
            why.append(reason)

    if domain == "unity-run":
        def reason(name: str) -> str:
            own = name.rsplit("/", 1)[-1]
            path = min((p for p in info["paths"] if p.endswith(f"/{own}")), default=f"Parent/{own}")
            if name in info["looked"]:
                return (f"This run looked for {name} and found none, or several, {'at that place' if '/' in name else 'at the top of the scene'}. Play the "
                        f"project again with its full path in track, for example {path}. Objects that share a name need names of their own.")
            other = min((p for p in info["gone"] if p.endswith(f"/{name}")), default="")  # there can be another one of this name
            return ((f"This run deleted {other}, but it" if other else "This run") + f" did not look for {name}. "
                    f"Play the project again with its full path in track: {own} at the top of the scene, {path} inside another object.")
        for name in brief.get("objects") or []:
            deleted = any(f"{name}/".startswith(f"{path}/") for path in info["gone"])
            say(True if name in info["objects"] else False if deleted else None, f"{name} is in the scene", reason(name))
        for name in brief.get("moves") or []:
            say(True if name in info["moving"] else False if name in info["followed"] else None, f"{name} moves while playing",
                reason(name) if info["played"] else "")
        if brief.get("visibleChange"):
            say(None if info["changed"] is None else info["changed"] > 1.5, "the picture changes while playing")
    elif domain == "roblox-run":
        if brief.get("played"):
            say(info["played"], "a play test of this version ran")
        if brief.get("reachedGoal"):
            say(info["reachedGoal"], "the character reached the goal")
    elif domain == "security-scan":
        if brief.get("noKnownExploited"):
            say(False if info["exploited"] else None if info["open"] or not info["compared"] else True, "nothing attackers are known to use now", info["left"])
        if brief.get("maxSeverity") is not None:
            limit = _SEVERITY[str(brief["maxSeverity"]).upper()]
            say(False if info["worst"] > limit else None if info["open"] else True, f"nothing worse than {brief['maxSeverity']}", info["left"])
    else:
        if brief.get("format"):
            say(_is_format(info, str(brief["format"]).lower()), f"it is a {brief['format']} file")
        packed = "This file, or a part of it, is packed or compressed, so what is inside cannot be searched. Unpack it first, then ask about what came out."
        for name in brief.get("imports") or []:
            found = name in (info["imports"] or [])
            say(None if info["imports"] is None or (info["packed"] or info["numbered"]) and not found else found, f"it imports {name}",
                packed if info["packed"] else f"This program takes some functions of {_some(info['numbered'])} by number, not by name, so {name} can be one of them. "
                "Look up those numbers for that library." if info["numbered"] else
                "Only the imports of a Windows program (.exe, .dll) are read, and this is another kind of file. Ask for the name in strings.")
        for text in map(str, brief.get("strings") or []):
            found = _has_text(Path(info["path"]), text)
            say(None if found is False and _hides_text(info) else found, f"it contains the text {text!r}", packed if found is False else
                f"{text!r} was not found as Unicode text, and an older encoding, which can hold it too, is not searched. Open the file in the program that made it.")
    return met, misses, unknown, why


_GOAL_KEYS = {"unity-run": {"objects", "moves", "visibleChange"}, "roblox-run": {"played", "reachedGoal"},
              "security-scan": {"noKnownExploited", "maxSeverity"}, "decompile": {"format", "imports", "strings"}}


def judge(root: str | Path, domain: str, source: dict, brief: dict | None = None, *, record: bool = True) -> dict:
    """LAYA's verdict on one finished result: {goal, errors, warnings, unobserved, goals: {met, misses, undecided}, ...}."""
    from . import scene_core
    brief = brief or {}
    strange = set(brief) - _GOAL_KEYS[domain]
    if strange:
        raise ValueError(f"A {domain} goal can ask about {', '.join(sorted(_GOAL_KEYS[domain]))}; not {', '.join(sorted(strange))}")
    if brief.get("maxSeverity") is not None and str(brief["maxSeverity"]).upper() not in _SEVERITY:
        raise ValueError(f"maxSeverity takes none, low, moderate (or medium), high or critical; not {brief['maxSeverity']}")
    if brief.get("format") and str(brief["format"]).lower() not in {*_FORMATS, *_ALIASES, *_PACKED, *_INSIDE_ZIP}:
        raise ValueError(f"format takes {', '.join(sorted({*_FORMATS, *_ALIASES, *_PACKED, *_INSIDE_ZIP}))}; not {brief['format']}")
    raw, info = _scene(domain, {**source, "root": str(root)})
    scene = scene_core.normalize(domain, raw)
    verdict = scene_core.judge(scene, VOCABULARY[domain], root=str(root), record=record)
    words = {rule["id"]: rule["text"] for rule in VOCABULARY[domain]}
    by_id = {node["id"]: node for node in raw["nodes"]}
    errors, warnings = [], []
    for finding in verdict["findings"]:
        node = by_id.get(finding["node"], {})
        attributes = node.get("attributes") or {}
        subject = attributes.get("package") or attributes.get("name") or attributes.get("path") or ""
        row = {"id": finding["predicate"], "node": finding["node"], "text": words.get(finding["predicate"], finding["predicate"]),
               **({"subject": str(subject)[:200]} if subject else {}), **({"advisory": attributes["id"]} if attributes.get("id") else {})}
        (errors if finding["severity"] == "error" else warnings).append(row)
    met, misses, unknown, why = _goals(domain, brief, info)
    unobserved = [*info["unobserved"], *why]
    goal = False if errors or misses else None if unobserved or unknown else True
    return {"ok": True, "judge": "laya", "domain": domain, "goal": goal,
            "verdict": "undecided" if goal is None else "passed" if goal else "failed",
            "errors": errors[:100], "warnings": warnings[:100], "errorCount": len(errors), "warningCount": len(warnings),
            "unobserved": unobserved, "goals": {"met": met, "misses": misses, "undecided": unknown},
            # The screen prints details under every verdict that is not passed, so what was not seen is said there too.
            "details": [*unobserved, *(info.get("details") or [])], "sceneSha256": scene["sha256"],
            **{key: info[key] for key in ("run", "sheet", "place", "evidenceId", "target", "path", "format") if info.get(key)}}
