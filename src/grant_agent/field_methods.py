"""Methods borrowed from other fields, built into tool behaviour.

Differential diagnosis (medicine) for debugging: from a failure's own output, list the rival causes that produce it
and order the checks so the cheapest one that tells rivals apart runs first. Each check says what each outcome
means, so the next step is decided by evidence, not by retrying the same command.

Pre-registration (clinical trials, psychology) for runs: before work starts, write down what will count as success.
The criteria are frozen with a hash and a time. Changing them later is allowed only with a stated reason, and every
change stays visible next to the original, so a result cannot quietly move the goalposts. The judge's free quick
check reads the frozen criteria when an agent says it is done and names any criterion with no evidence.

Both are plain local code: no model call, no network.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from .plain_names import plain_name

# ---------------------------------------------------------------- differential diagnosis

# Each family: what the failure looks like, then rival causes. A rival has a check (a short command or action),
# its cost in seconds of work, and what the check's result means. Commands use {name}/{path}/{port}/{host}
# placeholders filled from the failure text when they can be read from it.
FAMILIES = [
    {"id": "missing-module", "match": r"ModuleNotFoundError|No module named|Cannot find module|ImportError: cannot import",
     "rivals": [
         {"cause": "The package is not installed in the interpreter that ran", "check": "python -c \"import sys; print(sys.executable)\" then python -m pip show {name}",
          "cost": 5, "separates": ["wrong interpreter", "not installed"], "means": "pip show finds nothing: install it there. It is found: the run used another interpreter."},
         {"cause": "A different interpreter or virtual environment ran the code", "check": "Compare sys.executable printed inside the failing run with the one you installed into",
          "cost": 10, "separates": ["wrong interpreter"], "means": "They differ: run with the right interpreter instead of reinstalling."},
         {"cause": "A local file shadows the package (same name in the working folder)", "check": "Look for {name}.py or a {name}/ folder in the current directory",
          "cost": 5, "separates": ["shadowing"], "means": "Found: rename the local file."},
         {"cause": "The name is wrong or the import path is relative to the wrong folder", "check": "Search the project for the defining module (grep for the name)",
          "cost": 15, "separates": ["typo or path"], "means": "Defined under another path: fix the import or the working directory."}]},
    {"id": "file-not-found", "match": r"FileNotFoundError|No such file or directory|ENOENT|cannot find the (?:file|path)|does not exist",
     "rivals": [
         {"cause": "The command ran from another working directory", "check": "Print the working directory where it ran (pwd) and list the expected path",
          "cost": 3, "separates": ["cwd", "missing"], "means": "The path exists from the project root: use an absolute path or the right cwd."},
         {"cause": "The file was never created by an earlier step", "check": "List the folder that should hold {path}", "cost": 3,
          "separates": ["not created"], "means": "Absent: the producing step failed or wrote elsewhere; check that step first."},
         {"cause": "Path separators or quoting broke the path (spaces, backslashes)", "check": "Echo the exact path the program received",
          "cost": 5, "separates": ["quoting"], "means": "Mangled: quote it or use forward slashes."}]},
    {"id": "permission", "match": r"PermissionError|Permission denied|Access is denied|EACCES|EPERM|being used by another process",
     "rivals": [
         {"cause": "Another process holds the file open (Windows locks)", "check": "Find the process holding the file (handle/Resource Monitor) or retry after closing editors",
          "cost": 10, "separates": ["lock"], "means": "A holder is found: stop only a process you started, or wait."},
         {"cause": "The file or folder is read-only or owned by another account", "check": "Read the file's attributes and owner", "cost": 5,
          "separates": ["rights"], "means": "Read-only or foreign owner: write somewhere you own instead."},
         {"cause": "The path is a protected system location", "check": "Check whether the path is under Program Files, Windows or another user's profile",
          "cost": 2, "separates": ["protected"], "means": "Protected: change the target folder; never change security settings."}]},
    {"id": "port-in-use", "match": r"EADDRINUSE|address already in use|Only one usage of each socket address|port \d+ is (?:already )?in use",
     "rivals": [
         {"cause": "An earlier run of the same server is still listening", "check": "List the process listening on {port} (netstat -ano | findstr :{port})",
          "cost": 3, "separates": ["own leftover", "other program"], "means": "It is a process you started: stop it by PID. Another program: pick another port."},
         {"cause": "Another program owns that port", "check": "Look up the listening PID's program name", "cost": 5,
          "separates": ["other program"], "means": "Not yours: use an assigned free port instead."}]},
    {"id": "connection", "match": r"ECONNREFUSED|Connection refused|actively refused|ConnectionResetError|Failed to establish a new connection|getaddrinfo|Name or service not known",
     "rivals": [
         {"cause": "The server is not running or not listening yet", "check": "Check that something listens on the target port", "cost": 3,
          "separates": ["not running", "wrong address"], "means": "Nothing listens: start it or wait for its ready line."},
         {"cause": "Wrong host or port in the client", "check": "Print the exact URL the client used", "cost": 3,
          "separates": ["wrong address"], "means": "It differs from where the server listens: fix the address."},
         {"cause": "Name resolution or the network is down", "check": "Resolve the host name and reach a known public address", "cost": 10,
          "separates": ["network"], "means": "Resolution fails: the network or DNS is the problem, not the code."}]},
    {"id": "timeout", "match": r"TimeoutError|timed out|Timeout|deadline exceeded|ETIMEDOUT",
     "rivals": [
         {"cause": "The other side is slow or overloaded", "check": "Time the same request once by hand", "cost": 10,
          "separates": ["slow peer", "hang"], "means": "It answers slowly: raise the time box or reduce the work."},
         {"cause": "A deadlock or a wait that never ends in our code", "check": "Dump the stack while it waits (py-spy dump or faulthandler)", "cost": 20,
          "separates": ["hang"], "means": "Threads wait on each other: fix the lock order."},
         {"cause": "The time box is too small for the work", "check": "Read how long a successful run takes in an earlier receipt", "cost": 5,
          "separates": ["budget"], "means": "A normal run takes longer: the limit is wrong, not the code."}]},
    {"id": "syntax", "match": r"SyntaxError|IndentationError|Unexpected token|ParseError|unexpected EOF|TabError",
     "rivals": [
         {"cause": "A typo in the file and line the error names", "check": "Open the named line and the line before it", "cost": 3,
          "separates": ["typo"], "means": "A visible typo: fix it."},
         {"cause": "Mixed line endings, tabs or a byte-order mark from an editing tool", "check": "Show the line's raw bytes (repr)", "cost": 5,
          "separates": ["encoding"], "means": "Stray bytes: rewrite the line with exact bytes."},
         {"cause": "The file is run by an older language version", "check": "Print the interpreter version", "cost": 3,
          "separates": ["version"], "means": "Too old for the syntax: run with the right version."}]},
    {"id": "type-attribute", "match": r"TypeError|AttributeError|NameError|KeyError|IndexError|undefined is not|is not a function|NoneType",
     "rivals": [
         {"cause": "A value is None or empty where data was expected", "check": "Print the value and its type just before the failing line", "cost": 5,
          "separates": ["missing data", "wrong shape"], "means": "None or empty: trace where it should have been filled."},
         {"cause": "The data has another shape than the code assumes (renamed key, list vs dict)", "check": "Print the keys or the first item of the input", "cost": 5,
          "separates": ["wrong shape"], "means": "Different keys: adapt to the real shape."},
         {"cause": "A library version changed its interface", "check": "Print the installed version and read its changelog for that name", "cost": 15,
          "separates": ["api change"], "means": "Renamed in this version: use the new name."}]},
    {"id": "check-failed", "match": r"AssertionError|assert |FAILED|expected .* (?:but )?(?:got|received)|mismatch|contract .* false",
     "rivals": [
         {"cause": "The code is wrong for the case the check covers", "check": "Run only the failing check and read its first difference", "cost": 10,
          "separates": ["code", "check"], "means": "The difference points at the code path: fix the code."},
         {"cause": "The check's expectation is stale (behaviour changed on purpose)", "check": "Read when and why the expected value was written", "cost": 10,
          "separates": ["stale check"], "means": "Intended change: update the expectation and say so."},
         {"cause": "State leaks between runs (cache, leftover files, live data)", "check": "Run the same check once in a fresh folder", "cost": 20,
          "separates": ["leak"], "means": "Passes fresh: clean the leaking state."}]},
    {"id": "memory", "match": r"MemoryError|out of memory|OOM|Cannot allocate memory|paging file is too small|commit limit",
     "rivals": [
         {"cause": "Other heavy processes use the memory", "check": "List the biggest processes by memory", "cost": 5,
          "separates": ["others", "this job"], "means": "Others are big: wait or run fewer jobs at once."},
         {"cause": "This job loads more than it needs", "check": "Run it on a tenth of the input and watch peak memory", "cost": 20,
          "separates": ["this job"], "means": "Peak scales with input: stream or chunk it."}]},
    {"id": "command-not-found", "match": r"command not found|is not recognized as an internal or external command|CommandNotFoundException|No such command",
     "rivals": [
         {"cause": "The program is not installed", "check": "Look for it: where/which {name}", "cost": 3,
          "separates": ["not installed", "PATH"], "means": "Nowhere on disk: install it or use another tool."},
         {"cause": "It is installed but not on this shell's PATH", "check": "Search the usual install folders for the executable", "cost": 10,
          "separates": ["PATH"], "means": "Found off PATH: call it by full path."},
         {"cause": "Wrong shell syntax (PowerShell vs bash)", "check": "Check which shell ran the command", "cost": 2,
          "separates": ["shell"], "means": "Another shell: use that shell's form of the command."}]},
    {"id": "encoding", "match": r"UnicodeDecodeError|UnicodeEncodeError|codec can't|charmap|invalid start byte|mojibake",
     "rivals": [
         {"cause": "The file is read with the system code page instead of UTF-8", "check": "Open it with encoding='utf-8' (or utf-8-sig) explicitly", "cost": 3,
          "separates": ["reader"], "means": "Reads fine: pass the encoding everywhere."},
         {"cause": "The file really is in another encoding", "check": "Look at the first bytes (BOM, high bytes)", "cost": 5,
          "separates": ["file"], "means": "Not UTF-8: convert it once, on purpose."},
         {"cause": "The console cannot print the characters", "check": "Write the output to a file instead of the console", "cost": 3,
          "separates": ["console"], "means": "The file is fine: only printing fails; set PYTHONIOENCODING=utf-8."}]},
    {"id": "http-error", "match": r"HTTP Error (\d{3})|status(?: code)?[: ]+(4\d\d|5\d\d)|\b(401|403|404|429|500|502|503)\b",
     "rivals": [
         {"cause": "Rate limit or block (429, 403)", "check": "Read the status code and Retry-After header; try once later", "cost": 5,
          "separates": ["rate limit", "wrong request"], "means": "429 or a block page: slow down or use another free route; never bypass a check page."},
         {"cause": "Wrong URL or parameters (404, 400)", "check": "Open the exact URL once by hand", "cost": 5,
          "separates": ["wrong request"], "means": "Also fails by hand: the address is wrong."},
         {"cause": "Missing or expired credentials (401)", "check": "Check whether the request carried its key or sign-in", "cost": 5,
          "separates": ["auth"], "means": "No credential sent: connect the provider; never paste a key into a field yourself."},
         {"cause": "The service is down (5xx)", "check": "Check the service once more after a short wait", "cost": 30,
          "separates": ["outage"], "means": "Still 5xx: report it and use another route."}]},
    {"id": "merge-conflict", "match": r"CONFLICT|merge conflict|Automatic merge failed|<<<<<<<",
     "rivals": [
         {"cause": "Both sides edited the same lines", "check": "git diff --name-only --diff-filter=U, then read each conflict", "cost": 10,
          "separates": ["real conflict"], "means": "Resolve keeping both sides' intent."},
         {"cause": "Generated files conflict (maps, builds, locks)", "check": "Check whether the conflicted file is generated", "cost": 3,
          "separates": ["generated"], "means": "Generated: take one side and regenerate it."}]},
]
GENERIC = {"id": "unrecognized", "rivals": [
    {"cause": "The error text is above what was captured", "check": "Rerun once capturing the full output (stderr too), and read the first error line, not the last",
     "cost": 10, "separates": ["unknown"], "means": "The first error line names the real failure; diagnose that one."},
    {"cause": "A recent change broke it", "check": "Compare with the last version that worked (git diff or the earlier receipt)", "cost": 15,
     "separates": ["regression", "environment"], "means": "It worked before the change: the change is the cause."},
    {"cause": "The environment differs from where it worked (variables, folder, versions)", "check": "Print the working directory, interpreter and relevant variables", "cost": 5,
     "separates": ["environment"], "means": "They differ: fix the environment, not the code."}]}


def _fill(text, failure):
    found = {
        "name": (re.search(r"No module named ['\"]?([\w.\-]+)|Cannot find module ['\"]([^'\"]+)|(?:['\"]|(?<![\w.\-]))([\w.\-]+)['\"]?(?:: command not found| is not recognized)", failure) or [None]),
        "path": re.search(r"(?:No such file or directory|FileNotFoundError[^'\"]*)[: ]*['\"]([^'\"]+)['\"]", failure),
        "port": re.search(r"(?:port|:)\s?(\d{2,5})\b", failure),
    }
    values = {}
    for key, match in found.items():
        if match and match[0] is not None:
            groups = [group for group in match.groups() if group] if hasattr(match, "groups") else []
            if groups:
                values[key] = groups[0]
    return re.sub(r"\{(name|path|port|host)\}", lambda m: values.get(m.group(1), "<" + m.group(1) + ">"), text)


def differential(failure, command="", attempts=1):
    """Rival causes for one failure, checks ordered cheapest-discriminating first. Pure; no model, no network."""
    failure = str(failure or "")[-12000:]
    families = [family for family in FAMILIES if re.search(family["match"], failure, re.I)]
    picked = families[:2] or [GENERIC]
    rivals = []
    for family in picked:
        for rival in family["rivals"]:
            rivals.append({**rival, "family": family["id"], "check": _fill(rival["check"], failure)})
    # Cheapest first; among equal cost, the check that separates more rivals first.
    ordered = sorted(rivals, key=lambda rival: (rival["cost"], -len(rival["separates"])))
    for index, rival in enumerate(ordered, start=1):
        rival["order"] = index
    first = ordered[0]
    excerpt = next((line.strip() for line in failure.splitlines()
                    if re.search("|".join(family.get("match", "$^") for family in picked if "match" in family) or r"error|fail", line, re.I)), "")
    return {"schema": "neyvia.differential.v1", "families": [family["id"] for family in picked],
            "recognized": picked[0] is not GENERIC, "command": str(command or "")[:300], "attempts": int(attempts or 1),
            "evidence": excerpt[:300], "rivals": ordered, "firstCheck": first["check"],
            "nextAction": f"Run the cheapest check that tells the causes apart first: {first['check']}. {first['means']}",
            "rule": "Retrying the same command tests nothing; run one check, read its result, cross off the causes it rules out."}


# ---------------------------------------------------------------- pre-registration

def _root(root=None):
    return Path(root or os.environ.get("NEYVIA_UI_STATE_ROOT") or Path.cwd())


def _store(root):
    folder = _root(root) / ".agent_control" / "preregistrations"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _key(run_key):
    if not str(run_key or "").strip():
        raise ValueError("runKey must name the run")
    return plain_name(run_key, _plain_key, fallback="run", limit=120)


def _plain_key(run_key):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(run_key).strip())[:120].strip("-.")


def _record(run_key, root):
    """The key of a run and the file with its criteria. A key that is not in plain letters used to lose them; a file from
    then does not say which name it was asked for by, and still counts for this one."""
    key, old = _key(run_key), _plain_key(run_key)
    path = _store(root) / f"{key}.json"
    if old and old != key and not path.exists():
        kept = _store(root) / f"{old}.json"
        try:
            if "askedAs" not in json.loads(kept.read_text(encoding="utf-8")):
                return old, kept
        except (OSError, ValueError):
            pass
    return key, path


def _criteria(criteria):
    rows = []
    for index, item in enumerate(criteria or [], start=1):
        if isinstance(item, str):
            item = {"text": item}
        text = re.sub(r"\s+", " ", str(item.get("text") or "")).strip()
        if not text:
            raise ValueError(f"criterion {index} needs text saying what counts as success")
        rows.append({"id": str(item.get("id") or f"c{index}"), "text": text[:500],
                     "measure": re.sub(r"\s+", " ", str(item.get("measure") or "")).strip()[:300]})
    if not rows:
        raise ValueError("Write at least one criterion before the run starts")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("criterion ids must be unique")
    return rows


def _digest(criteria, hypothesis):
    return hashlib.sha256(json.dumps({"criteria": criteria, "hypothesis": hypothesis}, sort_keys=True).encode()).hexdigest()


def bound(default_root=None):
    """(root, chat) the way the judge binds them: the gateway's host context for neyvia.judge.* calls, never arguments."""
    try:
        from .trajectory_judge_tools import HOST
        context = HOST.get()
    except Exception:
        context = None
    if not context:
        return default_root, ""
    root, scope = context
    session = None
    try:
        from .connected_sessions.broker import broker_for
        from .connected_sessions.authors import current_sender
        from .agent_message_authority import sender_session
        sender = current_sender()
        session = sender_session(broker_for(root), sender) if sender.author != "person" else None
    except Exception:
        session = None
    return root, str(session or scope or "")


def preregister(run_key, criteria, *, hypothesis="", amend_reason="", session_id="", root=None):
    """Freeze what counts as success before the run. Same criteria again: same receipt. Changed: needs a reason."""
    key, path = _record(run_key, root)
    rows = _criteria(criteria)
    hypothesis = re.sub(r"\s+", " ", str(hypothesis or "")).strip()[:600]
    digest = _digest(rows, hypothesis)
    now = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    if path.exists():
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["current"]["sha256"] == digest:
            return {**record, "status": "unchanged", "path": str(path)}
        if not str(amend_reason or "").strip():
            return {"ok": False, "status": "refused", "runKey": key, "path": str(path),
                    "reason": "These criteria differ from the ones frozen before the run. Pass amendReason to change them; the change stays visible.",
                    "frozen": record["current"]}
        before = {row["id"]: row["text"] for row in record["current"]["criteria"]}
        after = {row["id"]: row["text"] for row in rows}
        change = {"at": now, "reason": str(amend_reason).strip()[:500], "fromSha256": record["current"]["sha256"], "toSha256": digest,
                  "added": sorted(set(after) - set(before)), "removed": sorted(set(before) - set(after)),
                  "reworded": sorted(name for name in set(before) & set(after) if before[name] != after[name]),
                  "afterEvidence": bool(record.get("checks"))}
        record["amendments"].append(change)
        record["current"] = {"criteria": rows, "hypothesis": hypothesis, "sha256": digest, "at": now}
        status = "amended"
    else:
        frozen = {"criteria": rows, "hypothesis": hypothesis, "sha256": digest, "at": now}
        record = {"schema": "neyvia.preregistration.v1", "runKey": key, "askedAs": str(run_key).strip(), "sessionId": str(session_id or ""),
                  "original": frozen, "current": frozen, "amendments": [], "checks": []}
        status = "frozen"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return {**record, "ok": True, "status": status, "path": str(path)}


def load(run_key, root=None):
    path = _record(run_key, root)[1]
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def for_session(session_id, root=None):
    if not session_id:
        return []
    rows = []
    for path in sorted(_store(root).glob("*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[:50]:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if record.get("sessionId") == session_id:
            rows.append(record)
    return rows


def check(run_key, evidence, *, root=None):
    """Judge the run against the criteria frozen before it, not against criteria written afterwards."""
    key, path = _record(run_key, root)
    if not path.exists():
        return {"ok": False, "status": "not_registered", "runKey": key,
                "reason": "Nothing was pre-registered for this run, so success was never defined in advance."}
    record = json.loads(path.read_text(encoding="utf-8"))
    evidence = {str(name): str(value or "").strip() for name, value in dict(evidence or {}).items()}
    known = {row["id"] for row in record["current"]["criteria"]}
    rows = []
    for row in record["current"]["criteria"]:
        shown = evidence.get(row["id"], "")
        rows.append({**row, "evidence": shown[:600], "status": "met" if len(shown) >= 8 else "no_evidence"})
    unknown = sorted(set(evidence) - known)
    moved = [change for change in record["amendments"] if change["afterEvidence"] or change["removed"] or change["reworded"]]
    original_ids = {row["id"] for row in record["original"]["criteria"]}
    dropped = sorted(original_ids - known)
    verdict = "met" if rows and all(row["status"] == "met" for row in rows) else "not_met"
    entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "verdict": verdict, "met": sum(row["status"] == "met" for row in rows),
             "of": len(rows), "criteriaSha256": record["current"]["sha256"]}
    record["checks"].append(entry)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    notes = []
    if dropped:
        notes.append("Criteria frozen before the run were later removed: " + ", ".join(dropped) + ". Say so when reporting.")
    if moved:
        notes.append(f"The criteria changed {len(moved)} time(s) after they were frozen; each change and its reason is in amendments.")
    if unknown:
        notes.append("Evidence was given for criteria that were never registered: " + ", ".join(unknown) + ".")
    return {"ok": True, "status": verdict, "runKey": key, "criteria": rows, "met": entry["met"], "of": entry["of"],
            "originalSha256": record["original"]["sha256"], "currentSha256": record["current"]["sha256"],
            "goalpostsMoved": bool(moved or dropped), "amendments": record["amendments"], "unregisteredEvidence": unknown,
            "notes": notes, "path": str(path),
            "rule": "A criterion counts as met only with written evidence (a path, a command and its result, a number). Evidence is the caller's statement; the judge can check it against recorded steps."}


def unmet_for_claim(session_id, root=None):
    """For the judge's quick check: frozen criteria in this chat whose latest check did not pass, or never ran."""
    findings = []
    for record in for_session(session_id, root):
        last = record["checks"][-1] if record.get("checks") else None
        if last and last["verdict"] == "met" and last["criteriaSha256"] == record["current"]["sha256"]:
            continue
        findings.append({"runKey": record["runKey"], "criteria": [row["text"] for row in record["current"]["criteria"]],
                         "lastCheck": last, "amendments": len(record.get("amendments") or [])})
    return findings


# ---------------------------------------------------------------- tools

SCHEMAS = {
    "neyvia.debug.differential": {"type": "object", "additionalProperties": False, "required": ["failure"], "properties": {
        "failure": {"type": "string", "minLength": 1, "maxLength": 20000, "description": "The failing command's output or error text, as printed."},
        "command": {"type": "string", "maxLength": 2000, "description": "The command that failed."},
        "attempts": {"type": "integer", "minimum": 1, "maximum": 100, "description": "How many times it has failed the same way."}}},
    "neyvia.judge.preregister": {"type": "object", "additionalProperties": False, "required": ["runKey", "criteria"], "properties": {
        "runKey": {"type": "string", "minLength": 1, "maxLength": 120, "description": "A name for the run, reused when checking."},
        "criteria": {"type": "array", "minItems": 1, "maxItems": 20, "items": {"anyOf": [
            {"type": "string", "minLength": 1, "maxLength": 500},
            {"type": "object", "required": ["text"], "properties": {"id": {"type": "string"}, "text": {"type": "string"}, "measure": {"type": "string"}}}]},
            "description": "What will count as success, written before the run."},
        "hypothesis": {"type": "string", "maxLength": 600, "description": "What you expect to happen and why."},
        "amendReason": {"type": "string", "maxLength": 500, "description": "Needed only to change criteria already frozen; the change stays visible."}}},
    "neyvia.judge.preregister_check": {"type": "object", "additionalProperties": False, "required": ["runKey", "evidence"], "properties": {
        "runKey": {"type": "string", "minLength": 1, "maxLength": 120},
        "evidence": {"type": "object", "additionalProperties": {"type": "string", "maxLength": 2000},
                     "description": "Criterion id -> what shows it is met (a path, a command and its result, a number)."}}},
    "neyvia.field-methods.contracts": {"type": "object", "additionalProperties": False, "properties": {}},
}
DESCRIPTIONS = {
    "neyvia.debug.differential": ("When something fails, especially twice the same way: give its error output and get the rival causes that produce "
                                  "that error, with the cheapest check that tells them apart first and what each result means. Local, instant, no model."),
    "neyvia.judge.preregister": ("Before a run, experiment or fix attempt: write down what will count as success. The criteria are frozen with a hash and a time; "
                           "changing them later needs a reason and stays visible. The judge's quick check reminds you of unmet criteria when you say done."),
    "neyvia.judge.preregister_check": ("After the run: check it against the criteria frozen before it, with written evidence per criterion. Reports met or not, "
                                 "and says plainly if criteria were changed or dropped after the run started."),
    "neyvia.field-methods.contracts": "Run the plural search and field-method contracts (merge, grades, counter-search, differential, pre-registration) offline.",
}


def call(name, args, root=None):
    root, session = bound(root)
    if name == "neyvia.debug.differential":
        return differential(args["failure"], args.get("command", ""), args.get("attempts", 1))
    if name == "neyvia.judge.preregister":
        return preregister(args["runKey"], args["criteria"], hypothesis=args.get("hypothesis", ""),
                           amend_reason=args.get("amendReason", ""), session_id=session, root=root)
    if name == "neyvia.judge.preregister_check":
        return check(args["runKey"], args.get("evidence") or {}, root=root)
    if name == "neyvia.field-methods.contracts":
        from .field_methods_contracts import self_check
        return self_check()
    raise ValueError("Unknown field-method tool")


def attach(registry, spec_type):
    # Like the judge's ledger, a pre-registration is an internal receipt, so read-only chats may freeze criteria too.
    mutability = {"neyvia.debug.differential": "read", "neyvia.judge.preregister": "read",
                  "neyvia.judge.preregister_check": "read", "neyvia.field-methods.contracts": "read"}
    aliases = {"neyvia.debug.differential": ("debug", "why does it fail", "differential diagnosis", "same error again", "rival causes"),
               "neyvia.judge.preregister": ("pre-register", "success criteria", "define done before", "what counts as success"),
               "neyvia.judge.preregister_check": ("check against criteria", "did it meet the criteria", "goalposts"),
               "neyvia.field-methods.contracts": ()}
    for name, schema in SCHEMAS.items():
        registry._specs[name] = spec_type(name=name, description=DESCRIPTIONS[name],
                                          category="manuals" if name.endswith(".contracts") else "judge",
                                          aliases=aliases[name], mutability_class=mutability[name], input_schema=schema,
                                          parallel_safe=name != "neyvia.field-methods.contracts")
        registry._handlers[name] = lambda args, name=name: call(name, args, root=getattr(registry, "root", None))
