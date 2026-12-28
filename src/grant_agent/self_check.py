"""The self-check: every proof group of this version, each with its own result, its reason in plain words and its time.

* One failing group never stops the others.
* Order: what failed last time, what the last run had no time for, what changed since it passed, what never ran here.
* A group whose code and inputs are unchanged since it passed keeps that pass and is not run again.
* A group that could not run (no free memory, no disk, a missing program, no time left) is "not run": neither a pass
  nor a failure.
* It checks this version's own files. It asks no git and needs no build, so an installed release can check itself;
  the old run asked git, which answered for the source checkout around the release and compared other chats' edits.

It runs as its own hidden idle-priority process (``python -m grant_agent.self_check``), so reading and hashing the
sources never holds up the service that started it. proof_readiness starts it and reads what it writes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

from .proof_contracts import REPO

MANUALS = "manuals"  # the group that compares every compiled manual with its source
LANES = 2  # groups at once, when memory allows
# Every group opens an internal wake-up connection, so two at once need different ports. Fixture services know the first.
PORT_BLOCKS = ((49081, 49089), (48880, 48889))
GROUP_SECONDS = 300.0  # the longest one group may take when its own time is not known yet
FIRST_MEMORY_MB, MOST_MEMORY_MB = 1024, 4096  # doubled each time a group needs more than it was given
PATIENCE = 60.0  # how long a group waits for room while others could run
DISK_FLOOR = 1024**3
ASIDE_LOOK = 5.0  # how often a check that waits for the person looks again
LONGEST_ASIDE = 12 * 3600.0  # after this long in all, what is left waits for the next start
LOOKING = 0.15  # of the run's time at most goes to seeing which earlier passes still hold


# ---- why something failed -------------------------------------------------------------------------------------

_BOX = re.compile(r"[─-▟]+|\x1b\[[0-9;]*[A-Za-z]")
_NOISE = re.compile(r"DeprecationWarning|--trace-deprecation|^\(node:\d+\)|ExperimentalWarning|No span to add|^Node\.js v|^at |"
                    r"^Traceback \(most recent|^File \"|^[\s~^{}()\[\],;]+$|^Call log:|^- |^Looks like Playwright|npx playwright install|"
                    r"^Please run the following|Playwright Team|^<3 ")
_ERROR = re.compile(r"\b\w*(?:Error|Exception|Violation)\b\s*:|doesn't exist|not found|cannot find|could not|refuse|denied|failed|missing", re.I)


def what_matters(text, limit=300):
    """The one line of a check's output that says why it failed, never a stack frame or a banner's drawn border."""
    lines = [" ".join(_BOX.sub(" ", line).split()) for line in str(text or "").splitlines()]
    lines = [line for line in lines if line and not _NOISE.search(line)]
    if not lines:
        return ""
    named = [line for line in lines if _ERROR.search(line)]
    # The first line is the check's own message when it names an error; a process log ends with its error, and a
    # warning logged before it (a failed story summary) once stood in for it.
    ended = "Traceback (most recent call last)" in str(text) and named
    line = named[-1] if ended else lines[0] if lines[0] in named else named[-1] if named else lines[-1]
    if line.endswith(":"):  # "Contract x:" followed by the reason on its own line
        after = [item for item in lines[lines.index(line) + 1:] if item]
        line = " ".join([line, *after[:1]])
    return line[:limit]


_MISSING = (
    (re.compile(r"Executable doesn't exist at .*ms-playwright|playwright install", re.I), "the test browser (Playwright) is not installed on this PC"),
    (re.compile(r"No space left on device|WinError 112|ENOSPC|There is not enough space", re.I), "the disk is full"),
    (re.compile(r"background browser is not installed|Browser engine missing|No real admitted engine is available|ENOENT[^\n]*obscura[\w-]*\.exe", re.I), "the old agent browser engine is not on this PC"),
    (re.compile(r"node_modules.{1,4}vite.{1,4}bin.{1,4}vite\.js|has no available public LLVM compiler", re.I), "an installed Neyvia does not carry the build tools it needs"),
    (re.compile(r"Poppler \(pdftotext\) is not installed", re.I), "the PDF text reader (Poppler) is not installed on this PC"),
    (re.compile(r"the Codex CLI is not installed", re.I), "the Codex program is not on this PC"),
    (re.compile(r"Tectonic is not installed", re.I), "the PDF builder (Tectonic) is not installed on this PC"),
    (re.compile(r"Filename too long", re.I), "Windows does not allow a path that long here"),
    (re.compile(r"recorded captures missing|No such file or directory: '[^']*docs[\\/]+evidence[\\/]+", re.I), "the pictures or records it compares with are not on this PC"),
    (re.compile(r"Physical RAM refused", re.I), "the PC had no free memory for it"),
    (re.compile(r"\b(?:MemoryError|Cannot allocate memory|WinError 1455|paging file is too small)", re.I), "the PC ran out of memory"),
    (re.compile(r"^(?:\w+: )?(?:Command .* timed out after [\d.]+ seconds|Waiting for CPU/RAM/GPU headroom)", re.I | re.M), "a step ran out of its own time while the PC was busy"),
    (re.compile(r"ENOENT[^\n]*(?:engine-admission|resource-proof)\.json", re.I), "this copy came without Neyvia's own browser engine"),
    (re.compile(r"needs Chrome or Edge installed|with Chrome, Edge, Brave or Chromium, and none of them is installed", re.I), "neither Chrome nor Edge is installed on this PC"),
    (re.compile(r"Installed o200k tokenizer cache missing"),
     "the word list that counts tokens is not on this PC"),
    (re.compile(r"No installed local OCR; text remains unknown"),
     "no program that reads text in a picture (Tesseract) is installed on this PC"),
    (re.compile(r"No such file or directory: 'ffmpeg'|FFmpeg and FFprobe must be installed|Install ffmpeg or set NEYVIA_FFMPEG|HyperFrames headless renderer is unavailable", re.I),
     "the video tools (FFmpeg, HyperFrames) are not installed on this PC"),
    (re.compile(r"ECONNREFUSED 127\.0\.0\.1:1454\b"), "it needs the interface's development server, which only runs while the interface is being built"),
    (re.compile(r"the pinned sentence model is not installed|No module named 'tokenizers'|No such file or directory: '[^']*shared-state[\\/]+manifest\.json'"),
     "the small language model that compares meanings is not on this PC"),
    (re.compile(r"Blender is not installed|needs the Android SDK", re.I), "Blender or the Android tools are not installed on this PC"),
)
if os.name != "nt":  # on Windows itself these are real failures
    _MISSING += ((re.compile(r"Safe undo writes are not available on this host|No Recycle Bin is available on this system|"
                             r"without its Mac keychain helper|could not use this Mac's login keychain", re.I), "this PC does not offer what it checks"),
                 (re.compile(r"requires Windows\b|Windows [\w ]{1,40} (?:is|are) required|SO_EXCLUSIVEADDRUSE|works? on Windows only|"
                             r"No such file or directory: '(?:cmd'|[A-Z]:[\\/])|Permission denied: '[^']*\.cmd'"), "this check is written for Windows"),)


def could_not_run(text):
    """Why a check never got to look at its claim (a missing program, a full disk), or an empty string."""
    return next((words for pattern, words in _MISSING if pattern.search(str(text or ""))), "")


# ---- what a pass depends on ----------------------------------------------------------------------------------

_SKIP_PARTS = {".git", ".agent_control", "node_modules", "__pycache__", ".neyvia"}


class Inputs:
    """What one group's own process read, listed and started under the repository (an audit hook; imports are left to
    the trace, which knows which functions really ran)."""

    def __init__(self, repo=REPO):
        self.base = os.path.normcase(str(Path(repo).resolve())) + os.sep
        self.repo = Path(repo).resolve()
        self.read, self.listed, self.started = set(), set(), set()
        sys.addaudithook(self._seen)

    def _inside(self, name):
        path = os.path.abspath(os.fsdecode(name))
        if not (os.path.normcase(path) + os.sep).startswith(self.base):
            return None
        inside = path[len(self.base):].replace("\\", "/")
        return None if _SKIP_PARTS & set(inside.split("/")) else inside

    def _seen(self, event, args):
        try:
            if event == "open":
                if isinstance(args[0], int) or (isinstance(args[1], str) and set(args[1]) & set("wax+")):
                    return
                if sys._getframe(1).f_code.co_filename.startswith("<frozen importlib"):
                    return
                name = self._inside(args[0])
                if name:
                    self.read.add(name)
            elif event in ("os.listdir", "os.scandir"):
                name = self._inside(args[0] if args[0] is not None else ".")
                if name is not None:
                    self.listed.add(name)
            elif event == "subprocess.Popen":
                self.started.add(Path(str(args[0] or (args[1][0] if not isinstance(args[1], str) else args[1].split(" ")[0])).strip('"')).stem.lower())
        except Exception:  # noqa: BLE001 - an audit hook that raises would break the check it watches
            return

    def rows(self):
        read, listed, started = set(self.read), set(self.listed), set(self.started)  # the group's threads may still be reading
        return {"read": sorted(name for name in read if (self.repo / name).is_file()), "listed": sorted(listed), "started": sorted(started)}


def _listing(folder):
    try:
        names = sorted(entry.name for entry in os.scandir(folder) if entry.name not in _SKIP_PARTS)
    except OSError:
        names = ["<gone>"]
    return hashlib.sha256("\n".join(names).encode()).hexdigest()[:20]


_TREES = {"web": ("web/src", "web/index.html", "scripts"), "data": ("config", "manuals")}
_tree_digests = {}


def _tree(name):
    """One digest of everything a child program may read: a page built from web/src, or the settings a child loads."""
    if name not in _tree_digests:
        digest = hashlib.sha256()
        for part in _TREES[name]:
            start = REPO / part
            for path in ([start] if start.is_file() else sorted(p for p in start.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                                                                 and "evidence" not in p.parts and "proofs" not in p.parts)):
                digest.update(path.relative_to(REPO).as_posix().encode())
                digest.update(hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).digest())
        _tree_digests[name] = digest.hexdigest()
    return _tree_digests[name]


def pass_record(contracts, identities, trace, inputs):
    """What this pass rests on: the claims, the functions that ran, and every file, folder and program it used."""
    from .contract_gate import sites
    from .contract_measurements import digest, reach_bindings, spec_digest
    names = set(inputs["read"])
    for identity in identities:
        names |= {contracts[identity].get("source")} | {name for site in contracts[identity].get("checkedAt", []) for name in sites(site)}
    present = {name for name in names if name and (REPO / name).is_file()}
    started = set(inputs["started"])
    trees = (["web"] if "node" in started else []) + (["data"] if any(name.startswith("python") for name in started) else [])
    return {"contracts": sorted(identities), "specs": {i: spec_digest(contracts[i]) for i in identities},
            "sourceBindings": {name: digest(REPO / name) for name in sorted(present)}, "absentSources": sorted(names - present - {None}),
            "reach": reach_bindings(REPO, trace), "listed": {name: _listing(REPO / name) for name in inputs["listed"]},
            "trees": {name: _tree(name) for name in trees}}


def still_holds(record, identities, contracts, snapshot, until=float("inf")):
    """True while nothing the pass rested on has changed, so running it again would do exactly the same. Looking stops
    at ``until``: on a busy disk reading thousands of files takes minutes, and those belong to the checks."""
    from .contract_measurements import bound_digest, inputs_unchanged
    if not record or set(record["contracts"]) != set(identities):
        return False
    for name in record["sourceBindings"]:
        if time.monotonic() > until:
            return False
        bound_digest(REPO, name, snapshot)
    return (inputs_unchanged(record, REPO, contracts, snapshot=snapshot)
            and all(_listing(REPO / name) == value for name, value in record.get("listed", {}).items())
            and all(_tree(name) == value for name, value in record.get("trees", {}).items()))


# ---- one group -----------------------------------------------------------------------------------------------

def groups():
    """{group: its contract ids} for every group with a registered runner, plus the manuals' own check, and the
    contracts no group runs."""
    from .contract_gate import inventory
    from .proof_verifier import ADAPTERS, RUNNERS
    contracts, manifests = inventory()
    found, unwatched = {MANUALS: []}, []
    for identity, row in contracts.items():
        runnable = [area for area in row.get("areas", []) if area in ADAPTERS or area in RUNNERS]
        for area in runnable:
            found.setdefault(area, []).append(identity)
        if not runnable:
            unwatched.append(identity)
    return found, contracts, manifests, sorted(unwatched)


def _words(contract, error):
    text = what_matters(error) or "it gave no reason"
    return re.sub(r"^(?:\w+: )?(?:Contract )?" + re.escape(str(contract)) + r":?\s*", "", text)[:300] or text


def verdict(report, captured, identities):
    """One group's result from what its worker wrote: {verdict, reason, failed:[{contract, why}], notRun:[{contract, why}]}."""
    from .contract_gate import witnessed_contracts
    if captured.get("timedOut"):
        return {"verdict": "not run", "why": "time", "reason": f"It did not finish in {captured['limit']:.0f} s.", "failed": [], "notRun": []}
    if captured.get("memoryExceeded"):
        return {"verdict": "not run", "why": "memory", "failed": [], "notRun": [],
                "reason": f"It needed more than the {captured['memoryMb']} MB it was given."}
    if captured.get("reason") == "memorywatch-unavailable":  # exit code 125 with nothing written: the watch stopped it, not a check
        return {"verdict": "not run", "why": "memory", "failed": [], "notRun": [],
                "reason": "Its memory use could not be followed, so it was stopped before it ended."}
    if report is None:
        text = captured.get("stderr") or captured.get("stdout") or ""
        missing = could_not_run(text)
        if missing:
            return {"verdict": "not run", "why": "missing", "reason": missing[0].upper() + missing[1:] + ".", "failed": [], "notRun": []}
        why = what_matters(text) or f"it stopped with exit code {captured.get('returncode')} and wrote no reason"
        return {"verdict": "failed", "reason": why, "failed": [{"contract": "", "why": why}], "notRun": []}
    failed, skipped = {}, {}
    for row in report.get("skipped") or []:
        if isinstance(row, dict):
            skipped[str(row.get("contract") or row.get("id"))] = str(row.get("reason") or "it cannot run on this PC")[:300]
    for field in ("cases", "checks", "outcomes", "contracts", "procedures", "failures"):
        for row in report.get(field) or []:
            if not isinstance(row, dict) or not (row.get("ok") is False or str(row.get("status", "")).casefold() in {"fail", "failed", "error"}):
                continue
            error = row.get("error") or row.get("reason") or row.get("detail") or row.get("message") or ""
            for contract in row.get("contracts") or [row.get("contract") or row.get("id") or ""]:
                missing = could_not_run(error)
                if missing:
                    skipped.setdefault(str(contract), missing)
                else:
                    failed.setdefault(str(contract), _words(contract, error))
    witnessed = witnessed_contracts(report)
    silent = [i for i in identities if i not in witnessed and i not in failed and i not in skipped]
    raised = str(report.get("error") or "")
    if raised and not failed:
        missing = could_not_run(raised)
        named = next((i for i in sorted(silent, key=len, reverse=True) if i in raised), "")
        if missing:
            skipped.update({i: missing for i in silent})
        else:
            failed[named] = _words(named, raised)
            skipped.update({i: "not reached: the group stopped at the failure above" for i in silent if i != named})
        silent = []
    elif failed and silent and raised:
        skipped.update({i: "not reached: the group stopped at the failure above" for i in silent})
        silent = []
    failed.update({i: "its group finished without ever reporting on this contract" for i in silent})
    if not failed and report.get("ok") is not True and not skipped:
        failed[""] = "the group said it did not pass and gave no reason"
    rows = {"failed": [{"contract": k, "why": v} for k, v in sorted(failed.items())],
            "notRun": [{"contract": k, "why": v} for k, v in sorted(skipped.items())]}
    if failed:
        first = next(iter(rows["failed"]))
        return {"verdict": "failed", "reason": (first["contract"] + ": " if first["contract"] else "") + first["why"], **rows}
    if skipped and not (set(identities) & witnessed):
        return {"verdict": "not run", "why": "missing", "reason": next(iter(skipped.values())), **rows}
    return {"verdict": "passed", "reason": "", **rows}


def _environment(work):
    """The worker's environment: no live pointers, no credentials, its own temp folder and the fixture ports."""
    from .worker_wall import strip_live
    # A release carries its compiled Python; a source checkout may not, and 130 workers compiling it again each time is
    # minutes of disk and processor, so those share one cache in the scratch folder.
    compiled = ({"PYTHONDONTWRITEBYTECODE": "1"} if any((REPO / "src/grant_agent/__pycache__").glob("*.pyc"))
                else {"PYTHONPYCACHEPREFIX": str(work / "pycache")})
    env = dict(strip_live(site="self-check", credentials=True), **compiled, PYTHONPATH=str(REPO / "src"), PYTHONIOENCODING="utf-8",
               NEYVIA_TOOL_AUTO_UPDATE="0", FLUXIO_WATCHDOG_AUTOSTART="0", NEYVIA_COORDINATOR_AUTOSTART="0",
               NEYVIA_BROWSER_PROOF_PORTS="49081-49089", NEYVIA_GATE_ASSIGNED_PORTS="49081-49089",
               NEYVIA_GATE_WORKER_PORTS=json.dumps([49087, 49088]), TEMP=str(work / "temp"), TMP=str(work / "temp"))
    from .contract_gate import bind_tokenizer_cache
    (work / "temp").mkdir(parents=True, exist_ok=True)
    if "PYTHONPYCACHEPREFIX" in compiled:
        env.pop("PYTHONDONTWRITEBYTECODE", None)
    tokenizer = bind_tokenizer_cache(work)
    return env if tokenizer is None else {**env, "TIKTOKEN_CACHE_DIR": str(tokenizer)}


def _on_block(env, block):
    first, last = block
    return {**env, "NEYVIA_GATE_ASSIGNED_PORTS": f"{first}-{last}", "NEYVIA_BROWSER_PROOF_PORTS": f"{first}-{last}",
            "NEYVIA_GATE_WORKER_PORTS": json.dumps([last - 2, last - 1])}


def run_group(name, identities, work, env, *, seconds, memory_mb):
    """Run one group in its own process with its own state folder; returns (report or None, how the process went)."""
    from .contract_resources import capture_resource_bounded
    folder, state = work / name, work.parent.parent / "state" / work.name / name
    for old in (folder, state):
        shutil.rmtree(old, ignore_errors=True)
        old.mkdir(parents=True, exist_ok=True)
    if name == MANUALS:
        from .contract_gate import is_release
        command = [sys.executable, str(REPO / "scripts/cl_compile_manuals.py"), "--check", *(["--manuals-only"] if is_release(REPO) else [])]
    else:
        scope = folder / "scope.json"
        scope.write_text(json.dumps({"schema": "neyvia.python-trace-scope.v1", "source": "self-check", "files": {}}), encoding="utf-8")
        (folder / "job.json").write_text(json.dumps({"area": name, "contracts": sorted(identities), "measure": True, "inputs": True,
                                                     "stateRoot": str(state), "traceScope": str(scope)}), encoding="utf-8")
        command = [sys.executable, str(REPO / "scripts/gate.py"), "--worker", str(folder / "job.json")]
    # What a check starts asks for room in a ledger of its own: its stand-in chats must not pause the person's real work.
    # The whole group's room was reserved in the real one before this.
    env = {**env, "NEYVIA_PROOF_AREA_TIMEOUT": str(seconds), "NEYVIA_RESOURCE_DIR": str(folder / "resources")}
    captured = capture_resource_bounded(command, cwd=REPO, env=env, input_text=None, timeout=seconds,
                                        logs_root=folder, acquire_slot=False, limit_bytes=min(memory_mb, 3072) * 1024**2, reservation_mb=memory_mb,
                                        low_priority=True)
    captured.update(limit=seconds, memoryMb=min(memory_mb, 3072))
    if name == MANUALS:
        report = {"ok": True, "contracts": []} if captured["returncode"] == 0 else None
    else:
        try:
            report = json.loads((folder / "outcomes.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
    _remove(state)
    return report, captured


def _uses_ports(name, manifests):
    """Groups that start fixture services share one block of ports, so only one of them runs at a time."""
    from .contract_gate import group_uses_ports
    return name != MANUALS and group_uses_ports(name, manifests.get(name) or {})


# ---- the whole run ------------------------------------------------------------------------------------------

def _folder(root):
    return Path(root) / ".agent_control/proofs/groups"


def last_results(root):
    rows = {}
    for path in _folder(root).glob("*.json"):
        try:
            rows[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return rows


def order(found, before, holds):
    """Failed last time first, then what the last run never reached, then what changed, then what never ran; the quicker
    one first inside each, so a short run still answers for as many groups as it can."""
    def rank(name):
        row = before.get(name) or {}
        kind = (0 if row.get("verdict") == "failed" or row.get("lastFailed") else 1 if row.get("missed") else 2 if row.get("verdict") == "passed" else 3)
        return kind, row.get("seconds") or 30.0, name
    return sorted((name for name in found if name not in holds), key=rank)


def _public(name, row, contracts):
    return {"group": name, "verdict": row["verdict"], "reason": row.get("reason", ""), "seconds": row.get("seconds"), "at": row.get("at"),
            "contracts": contracts, **({"failed": row["failed"]} if row.get("failed") else {}),
            **({"notRun": len(row["notRun"])} if row.get("notRun") else {}), **({"earlier": True} if row.get("earlier") else {})}


def summary(rows, unwatched):
    """The receipt's counts and lists from every group's row."""
    failed = [row for row in rows if row["verdict"] == "failed"]
    missed = [row for row in rows if row["verdict"] == "not run"]
    waiting = [row for row in missed if row.get("why") in {"time", "memory", "room", "aside"}]
    failures = [{"claim": row["group"] + (" / " + item["contract"] if item["contract"] else ""), "error": item["why"], "count": 1}
                for row in failed for item in row["failed"]]
    single = sum(row.get("notRun") or 0 for row in rows if row["verdict"] != "not run")  # contracts that cannot run here
    # Passed means every group and every contract ran and passed; anything else that did not fail is partial.
    complete = not failed and not missed and not single
    return {"state": "failed" if failed else "passed" if complete else "partial", "contractsOk": not failed, "complete": complete,
            "waiting": len(waiting), "failures": failures[:50], "failureCount": len(failures),
            "notRun": [{"claim": row["group"], "error": row["reason"]} for row in missed],
            "counts": {"groups": len(rows), "passed": sum(row["verdict"] == "passed" for row in rows), "failed": len(failed), "notRun": len(missed), "cannot": single,
                       "unchanged": sum(bool(row.get("earlier")) for row in rows)},
            "ran": sum(row["contracts"] - len(row.get("failed", [])) - (row.get("notRun") or 0) for row in rows if row["verdict"] != "not run"),
            "unwatched": len(unwatched)}


def work_folders(root):
    """The two scratch folders of this state folder's self-check: what its groups are given, and what they write."""
    from .runs_root import p22
    name = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:8]
    return p22() / "selfcheck" / name, p22() / "state" / name


def _remove(folder):
    """Remove a scratch folder whole, also what a check left read-only in it (never following a link out of it)."""
    shutil.rmtree(folder, ignore_errors=True)
    if not os.path.isdir(folder):
        return
    for place, folders, files in os.walk(folder):
        for name in [".", *folders, *(files if os.name == "nt" else ())]:
            path = os.path.join(place, name)
            if not os.path.islink(path):
                try:
                    os.chmod(path, 0o700)
                except OSError:
                    pass
    shutil.rmtree(folder, ignore_errors=True)


def clear_work(root):
    """Leave nothing behind: the scratch folders, and each folder above them that is empty now."""
    from .runs_root import p22, runs_root
    for folder in work_folders(root):
        _remove(folder)
    # Windows keeps its runs on D: only while that folder stands, and a folder named in the environment is the person's.
    own = [runs_root()] if os.name != "nt" and not os.environ.get("NEYVIA_RUNS_ROOT") else []
    for folder in (p22() / "selfcheck", p22() / "state", p22(), *own):
        try:
            folder.rmdir()
        except OSError:
            pass  # another check's work, or the person's


def _keep_logs(root, name, folder):
    """A failed group's own words stay beside its result for whoever fixes it; its scratch files do not."""
    kept = _folder(root).with_name("group-logs") / name
    shutil.rmtree(kept, ignore_errors=True)
    for path in sorted(Path(folder).glob("*")) if folder else ():
        if path.is_file() and path.suffix in {".log", ".txt", ".json"} and path.name not in {"execution.json", "inputs.json", "scope.json"} \
                and path.stat().st_size <= 2 * 1024**2:
            kept.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, kept / path.name)


def run(root, *, seconds, publish=lambda payload: None, alive=lambda: True, only=None, lanes=LANES, hold=lambda: ""):
    """Check every group within ``seconds``; returns the receipt. ``publish`` gets the receipt so far after each group.
    While ``hold`` names a reason nothing new starts, and that time is not taken from ``seconds``."""
    from .durability import atomic_write_json
    from .resource_admission import CURRENT_LEASE, ResourceAdmission
    started = time.monotonic()
    deadline = started + seconds
    found, contracts, manifests, unwatched = groups()
    if only:
        found = {name: ids for name, ids in found.items() if name in set(only)}
    before, snapshot = last_results(root), {}
    kept = sorted((name for name in found if name != MANUALS and (before.get(name) or {}).get("record")),
                  key=lambda name: len(before[name]["record"]["sourceBindings"]))
    holds = {name for name in kept if still_holds(before[name]["record"], found[name], contracts, snapshot, started + seconds * LOOKING)}
    queue = order(found, before, holds)
    for left_over in work_folders(root):  # of a run that was stopped with its computer
        _remove(left_over)
    work = work_folders(root)[0]
    work.mkdir(parents=True, exist_ok=True)
    env = _environment(work)
    rows = {name: {**before[name], "verdict": "passed", "reason": "", "earlier": True} for name in holds}
    lock, ports, changed = threading.Lock(), threading.Lock(), threading.Condition()
    free_blocks = list(PORT_BLOCKS)
    asks = {}  # the memory a group that stepped aside is waiting for
    standing_aside, waited, paused = threading.Lock(), 0.0, ""

    def report(state=None):
        public = [_public(name, row, len(found[name])) | ({"why": row["why"]} if row.get("why") else {}) for name, row in sorted(rows.items())]
        result = {**summary(public, unwatched), "scope": "every group", "groups": public, "todo": len(found) - len(rows),
                  **({"paused": paused} if paused and state else {})}
        return {**result, "state": state} if state else result

    def keep(name, row):
        saved = {**row, "at": time.time()}
        with lock:
            rows[name] = saved
            atomic_write_json(_folder(root) / (name + ".json"), saved)
            publish(report("running"))

    def stand_aside():
        """Start nothing new while the person needs the computer (a group already running ends at its low priority).
        False when it waited as long as it may."""
        nonlocal deadline, waited, paused
        with standing_aside:  # the lanes wait together, and the time is given back once
            began = time.monotonic()
            while alive() and waited + time.monotonic() - began < LONGEST_ASIDE:
                reason = hold()
                if reason != paused:
                    with lock:
                        paused = reason
                        publish(report("running"))
                if not reason:
                    break
                time.sleep(ASIDE_LOOK)
            spent = time.monotonic() - began
            deadline, waited = deadline + spent, waited + spent
            return not paused

    def take():
        """The next group this lane may start and its ports: skips one that needs the fixture ports while another has them."""
        with changed:
            while queue:
                for name in queue:
                    block = PORT_BLOCKS[0] if _uses_ports(name, manifests) else next(iter(reversed(free_blocks)), None)
                    if block not in free_blocks:
                        continue
                    queue.remove(name)
                    free_blocks.remove(block)
                    return name, block
                changed.wait(1.0)
            return None, None

    def missed(name, why, reason):
        row = before.get(name) or {}
        failed = row.get("failed") or row.get("lastFailed")
        if failed:
            reason += " It failed last time: " + failed[0]["why"]
        # A failure seen last time stays known, and so does what an earlier pass rested on: it counts again once nothing
        # in it turns out to have changed.
        keep(name, {"verdict": "not run", "why": why, "reason": reason, "failed": [], "notRun": [], "missed": True,
                    "seconds": row.get("seconds"), "peakMb": row.get("peakMb"), "lastFailed": failed,
                    **({"record": row["record"]} if row.get("record") else {})})

    def no_room(name, memory):
        missed(name, "room", "The PC had no room for it: a chat, dictation or another job was busy, or less than "
                             f"{(memory + 2560) / 1024:.1f} GB of memory was free.")

    def check(name, block):
        """Run one group and keep its result. True: the PC has no room for it yet, so it goes behind the others."""
        row = before.get(name) or {}
        known, peak = row.get("seconds"), row.get("peakMb")
        memory = asks.get(name) or (int(min(MOST_MEMORY_MB, max(512, peak * 1.5))) if peak else FIRST_MEMORY_MB)
        unwatched_once = False
        while True:
            left = deadline - time.monotonic()
            if left < min(known or 5, 20) or not alive():
                return no_room(name, asks[name]) if name in asks else missed(
                    name, "time", "There was no time left for it in this run; it goes first in the next one.")
            while shutil.disk_usage(work).free < DISK_FLOOR:  # another program's export can fill it for a minute
                if time.monotonic() > deadline - 20 or not alive():
                    return missed(name, "room", "The disk has less than 1 GB free.")
                time.sleep(5)
            # One reservation for the whole group: its worker and everything that starts share it.
            lease = ResourceAdmission().lease(cpu=1, memory_mb=memory, heavy=True, label="self-check: " + name)
            # One that needed 4 GB once waited the whole run for it while 150 others that needed one never started.
            patience = min(left, PATIENCE) if queue else left
            try:
                lease.acquire(timeout=patience)
            except TimeoutError:
                if patience < left:
                    asks[name] = memory
                    return True
                return no_room(name, memory)
            token, began = CURRENT_LEASE.set(lease), time.monotonic()
            try:
                limit = min(deadline - began, max(GROUP_SECONDS, 2.5 * (known or 0)))
                result, captured = run_group(name, found[name], work, _on_block(env, block), seconds=max(limit, 1.0), memory_mb=memory)
            finally:
                CURRENT_LEASE.reset(token)
                lease.release()
            spent = round(time.monotonic() - began, 1)
            if captured.get("memoryExceeded") and memory < MOST_MEMORY_MB:
                memory = min(MOST_MEMORY_MB, memory * 2)
            elif captured.get("reason") == "memorywatch-unavailable" and not unwatched_once:
                unwatched_once = True
            else:
                break
        outcome = verdict(result, captured, found[name])
        done = {**outcome, "seconds": spent, "peakMb": round((captured.get("peakPrivateBytes") or 0) / 2**20)}
        if outcome["verdict"] == "not run" and outcome.get("why") == "time":
            done.update(missed=True, seconds=max(spent, known or 0))
        if outcome["verdict"] == "passed" and name != MANUALS:
            try:
                trace = json.loads((work / name / "execution.json").read_text(encoding="utf-8"))
                inputs = json.loads((work / name / "inputs.json").read_text(encoding="utf-8"))
                done["record"] = pass_record(contracts, found[name], trace, inputs)
            except (OSError, ValueError, KeyError):
                pass  # a pass without a full record is simply run again next time
        _keep_logs(root, name, work / name if outcome["verdict"] == "failed" else None)
        _remove(work / name)
        keep(name, done)

    def lane():
        while True:
            if queue and not stand_aside():
                with changed:
                    left = list(queue)
                    queue.clear()
                for name in left:
                    missed(name, "aside", f"It waited, because {paused}; it goes first in the next run.")
                return
            name, block = take()
            if name is None:
                return
            aside = False
            try:
                aside = check(name, block)
            except Exception as error:  # noqa: BLE001 - one broken group never stops the others
                keep(name, {"verdict": "failed", "reason": what_matters(f"{type(error).__name__}: {error}"), "notRun": [],
                            "failed": [{"contract": "", "why": what_matters(f"{type(error).__name__}: {error}")}]})
            finally:
                with changed:
                    free_blocks.append(block)
                    free_blocks.sort(reverse=True)  # the fixture services' block is given away last
                    if aside:
                        queue.append(name)
                    changed.notify_all()
    publish(report("running"))
    threads = [threading.Thread(target=lane, name=f"self-check-{index}") for index in range(lanes)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return report()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="The state folder whose receipt is written")
    parser.add_argument("--seconds", type=float, default=600.0)
    parser.add_argument("--wait", type=float, default=0.0, help="Let the service that started this settle first")
    parser.add_argument("--owner", type=int, default=0, help="Stop when this process (the service) ends")
    parser.add_argument("--considerate", action="store_true", help="Wait while the person uses Neyvia or the computer runs on its battery")
    parser.add_argument("--only", nargs="+", help="Only these groups")
    args = parser.parse_args(argv)
    from . import proof_readiness
    return proof_readiness.run_here(args.root, seconds=args.seconds, wait=args.wait, owner=args.owner, only=args.only,
                                    considerate=args.considerate)


if __name__ == "__main__":
    raise SystemExit(main())
