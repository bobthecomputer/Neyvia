"""The self-improvement loop (plan 32 Phase 1-2): observe use → find a weakness → propose → build in isolation →
verify with CL contracts → LAYA keep / hold → promote → watch for regression, roll back.

Every step is a real mechanism with a receipt under ``.agent_control/rsi-loop/<candidate>/``:

- observe: weaknesses from normal use only (Night Shift tasks that needed review or blocked, the startup
  contract self-check's failures, agents' own suggestions LAYA held, native tool error rates, LAYA escalations,
  capacity retries). Nothing is asked of the owner.
- propose: one proposal per weakness, stored as a suggestion (source ``rsi``) so the usual cards, Give and LAYA
  take/hold apply; a contract-bound repair is marked auto-eligible because it is verified by its contracts.
- build: an isolated git worktree of this checkout (HEAD plus the live tree's tracked changes, committed as the
  candidate's baseline), then a Night Shift repair task in that worktree (nightshift_repair) whose completion
  evidence is the contracts themselves. Night Shift's budgets, quiet hours and capacity resume apply.
- verify: Night Shift ran the contracts in the worktree when the worker finished (nightshift_contracts); the loop
  then captures the candidate as a patch against its baseline with a diffstat.
- decide: LAYA triage ``rsi-promotion`` (keep / hold) on the proposal, the contracts before and after, the files
  changed and the owner's intent notes; only a confident keep promotes; contracts failing is a hard hold.
- promote: ``git apply --3way`` of the patch onto the live tree, then the same contracts on the live tree at once;
  a failure rolls the patch back (``git apply -R``) and records the regression. ``watch`` re-runs them later.
- The owner's Keep and Roll back teach LAYA (laya_instant, domain ``triage:rsi-promotion``) from normal use.

Night Shift calls ``on_task_event`` when a repair task finishes, so a cycle continues on its own.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .nightshift_resume import retries_of
from .rsi_policy import DEFINITIONS as POLICY_DEFINITIONS
from .ui_command_bus import now, state_root
from .state_recovery import WholeRecords, in_order
from .plain_names import plain_name

SCHEMA = "neyvia.rsi-loop.v1"
STATES = ("observed", "proposed", "building", "built", "failed", "kept", "held", "promoted", "rolled_back", "watched", "declined")
TASK_PREFIX = "rsi-"
LAYA_TASK = "rsi-promotion"
LAYA_DOMAIN = "triage:" + LAYA_TASK
LAYA_OPTIONS = ["keep", "hold"]
LAYA_QUESTION = ("A self-improvement candidate passed its CL contracts in isolation. Keep it (promote the patch to the live "
                 "tree) only if it clearly fixes the weakness it was built for, stays inside the files the proposal names, "
                 "and keeps to the owner's lasting intent; otherwise hold it for the owner.")
LAYA_TIMEOUT_S = 8
LABEL_FOR = {"keep": "keep", "promote": "keep", "rollback": "hold", "hold": "hold", "decline": "hold"}
MAX_PATCH_BYTES = 4 * 1024 * 1024
# What decides whether a change is good: the proofs and their contracts, the manuals, the tests, the gate and the loops' own
# scoring. A change that also touches one of these passed a test it could have written itself, so a person looks at it.
JUDGE_PATHS = re.compile(
    r"(?:^|/)(?:config/(?:proofs/|neyvia\.modules\.json)|manuals/|tests?/|conftest\.py$|[^/]+\.(?:test|spec)\.[cm]?[jt]sx?$"
    r"|scripts/(?:[^/]+/)*(?:[^/]*[_-])?(?:gate|verify|proofs?|checks?)(?![a-z])"
    r"|src/[^/]+\.py$"  # beside the package a file takes the place of Python's own module of that name, for the checks too
    r"|src/grant_agent/(?:[^/]+/)*(?:(?:proofs?|contract|edge_fixture|self_check|rsi|task_loop|version_loop)[^/]*"
    r"|(?:[^/]*_)?(?:gate|contracts?|proofs?|checks?|judges?|selfcheck)|laya_service)\.py$"
    r"|src/grant_agent/(?:[^/]+/)*judges/)", re.I)
_lock = threading.RLock()
_log = logging.getLogger(__name__)


# ---------------------------------------------------------------- the ledger

def base_dir(root) -> Path:
    return state_root(Path(root)) / ".agent_control" / "rsi-loop"


@in_order(lambda root: (base_dir(root) / "loop.sqlite3", root),
          "The list of improvements Neyvia tried on itself was damaged. What could still be read is kept.",
          fill=WholeRecords(candidates="body", events="body"))
@contextmanager
def _db(root):
    base = base_dir(root)
    base.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(base / "loop.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    try:
        db.execute("CREATE TABLE IF NOT EXISTS candidates (id TEXT PRIMARY KEY, state TEXT NOT NULL, created TEXT NOT NULL, "
                   "updated TEXT NOT NULL, body TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, candidate TEXT NOT NULL, at TEXT NOT NULL, "
                   "kind TEXT NOT NULL, body TEXT NOT NULL)")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _row(row) -> dict:
    return {**json.loads(row["body"]), "id": row["id"], "state": row["state"], "createdAt": row["created"], "updatedAt": row["updated"]}


def get(root, identity) -> dict | None:
    with _db(root) as db:
        row = db.execute("SELECT * FROM candidates WHERE id=?", (str(identity or ""),)).fetchone()
    return _row(row) if row else None


def candidates(root, *, states=None, limit=100) -> list[dict]:
    with _db(root) as db:
        rows = db.execute("SELECT * FROM candidates ORDER BY created DESC LIMIT ?", (max(1, min(int(limit), 500)),)).fetchall()
    found = [_row(row) for row in rows]
    return [row for row in found if not states or row["state"] in states]


def _save(root, candidate, state=None, event=None, **changes) -> dict:
    with _lock, _db(root) as db:
        body = {key: value for key, value in {**candidate, **changes}.items() if key not in {"id", "state", "createdAt", "updatedAt"}}
        state = state or candidate.get("state") or "observed"
        at = now()
        db.execute("INSERT INTO candidates(id,state,created,updated,body) VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, "
                   "updated=excluded.updated, body=excluded.body", (candidate["id"], state, candidate.get("createdAt") or at, at, json.dumps(body, ensure_ascii=False)))
        if event:
            db.execute("INSERT INTO events(candidate,at,kind,body) VALUES(?,?,?,?)", (candidate["id"], at, event[0], json.dumps(event[1] if len(event) > 1 else {}, ensure_ascii=False)))
        row = _row(db.execute("SELECT * FROM candidates WHERE id=?", (candidate["id"],)).fetchone())
    _receipt(root, row)
    return row


def _receipt(root, candidate):
    folder = base_dir(root) / candidate["id"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "candidate.json").write_text(json.dumps(candidate, ensure_ascii=False, indent=1), encoding="utf-8")


def events(root, identity) -> list[dict]:
    with _db(root) as db:
        rows = db.execute("SELECT * FROM events WHERE candidate=? ORDER BY seq", (identity,)).fetchall()
    return [{"at": row["at"], "kind": row["kind"], **json.loads(row["body"])} for row in rows]


# ---------------------------------------------------------------- observe: weaknesses from normal use

def _readiness(root) -> dict:
    path = state_root(Path(root)) / ".agent_control" / "proofs" / "readiness.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def observe(service, args=None) -> dict:
    """Weaknesses seen in normal use, scored; each names its evidence and, when known, the contracts that would prove a fix."""
    args = args if isinstance(args, dict) else {}
    root = service.root
    limit = max(1, min(int(args.get("limit") or 20), 100))
    found = []

    # 1. Night Shift tasks whose work could not be verified or stopped on an error: the reason names the weakness.
    from .nightshift import AGENT_STOP, person_stopped
    for task in service.tasks():
        if task["status"] not in {"needs_review", "blocked"} or person_stopped(task) or task.get("reason") == AGENT_STOP:
            continue
        reason = str(task.get("reason") or "")
        expected = task.get("completionEvidence") or {}
        found.append({"kind": "nightshift", "title": "Night Shift could not finish: " + str(task.get("title") or task["id"])[:80],
                      "detail": reason[:300], "evidence": [{"kind": "task", "ref": task["id"]}], "score": 0.6 if task["status"] == "needs_review" else 0.4,
                      "area": expected.get("area"), "contracts": expected.get("contracts") or [], "folder": task.get("folder"),
                      "capacityRetries": retries_of(task)})

    # 2. The startup contract self-check: areas that failed, with their first error (readiness.json).
    readiness = _readiness(root)
    for failure in (readiness.get("failures") or [])[:30]:
        claim, error = str(failure.get("claim") or ""), str(failure.get("error") or "")
        if not claim or error.startswith("Stopped after first failure"):
            continue
        found.append({"kind": "contracts", "title": "Contracts failed in " + claim, "detail": error[:300],
                      "evidence": [{"kind": "file", "ref": str(state_root(Path(root)) / ".agent_control" / "proofs" / "readiness.json")}],
                      "score": 0.7, "area": claim if claim in _areas(root) else None, "contracts": []})

    # 3. Suggestions agents made that LAYA held or that wait: repeated asks are a weakness in the product, not the agent.
    try:
        from . import neyvia_suggest as s
        for row in s.suggestions(root, statuses=("open",), limit=100):
            if row.get("source") == "rsi":
                continue
            hold = row.get("layaHold") or {}
            found.append({"kind": "suggestion", "title": str(row.get("title") or "")[:120], "detail": str(row.get("why") or "")[:300],
                          "evidence": [{"kind": "suggestion", "ref": row["id"]}], "score": 0.3 if hold else 0.35,
                          "suggestionId": row["id"], "folder": row.get("project"), "contracts": [],
                          "area": None, "brief": row.get("brief")})
    except Exception as exc:  # noqa: BLE001
        _log.warning("RSI observe: suggestions unreadable: %s", exc)

    # 4. Native tool receipts: tools that fail often in real use. A tool whose latest failure is a *refusal* (it
    #    answered, with a reason, and nothing let the agent see or clear that reason first) is a gap a new tool can
    #    fill; a tool that crashes or rejects its arguments is a repair. (The receipt summary keeps one latest failure
    #    per tool, so the shape reads that one; LAYA's shape judgement sees the same evidence.)
    try:
        from .runtime_diagnostics import summarize_receipts
        telemetry = summarize_receipts(root, limit=500)
        for tool in telemetry.get("tools") or []:
            calls, successes = int(tool.get("calls") or 0), int(tool.get("successfulCalls") or 0)
            failures = max(0, calls - successes)
            failure = tool.get("latestFailure") or {}
            if calls >= 5 and failures / calls >= 0.3:
                shape = "tool" if _refusal(failure) else "repair"
                found.append({"kind": "tool", "title": f"{tool.get('tool')} fails {failures} of {calls} calls", "detail": str(failure.get("message") or "")[:300],
                              "evidence": [{"kind": "receipts", "ref": ".agent_control/tool_receipts", "latest": tool.get("latestReceipt")}],
                              "score": min(0.9, 0.4 + failures / calls / 2), "tool": tool.get("tool"), "contracts": [], "area": None, "shape": shape,
                              "gap": {"tool": tool.get("tool"), "calls": calls, "failures": failures, "failureKind": failure.get("kind"),
                                      "message": str(failure.get("message") or "")[:300], "observedAt": telemetry.get("observedAt")}})
    except Exception as exc:  # noqa: BLE001
        _log.debug("RSI observe: tool receipts unreadable: %s", exc)

    # 5. LAYA escalations and unavailability per task: where LAYA cannot decide, the product asks the owner instead.
    try:
        from .laya_ledger import rows as ledger_rows
        by_task = {}
        for row in ledger_rows(root, limit=2000):
            entry = by_task.setdefault(str(row.get("task") or "unscoped"), {"n": 0, "escalated": 0, "unavailable": 0})
            entry["n"] += 1
            if row.get("outcome") == "escalated":
                entry["escalated"] += 1
            elif row.get("outcome") == "unavailable":
                entry["unavailable"] += 1
        for task, entry in by_task.items():
            if entry["n"] >= 10 and (entry["escalated"] + entry["unavailable"]) / entry["n"] >= 0.5:
                found.append({"kind": "laya", "title": f"LAYA cannot decide {task} ({entry['escalated']} escalated, {entry['unavailable']} unavailable of {entry['n']})",
                              "detail": "More owner decisions on this question, or a better observation, would let LAYA answer it.",
                              "evidence": [{"kind": "file", "ref": ".neyvia/laya/decisions.jsonl"}], "score": 0.3, "contracts": [], "area": None})
    except Exception as exc:  # noqa: BLE001
        _log.debug("RSI observe: LAYA ledger unreadable: %s", exc)

    found.sort(key=lambda row: -row["score"])
    weaknesses = []
    for row in found[:limit]:
        identity = "wk-" + hashlib.sha256((row["kind"] + "\0" + row["title"]).encode("utf-8")).hexdigest()[:10]
        weaknesses.append({"id": identity, **row})
    # What the loop can build itself, best first: a contract-bound repair (its area and contracts are known) or a
    # refusal gap a new tool can fill. Anything else becomes a suggestion only (propose makes it kind "task", which
    # build refuses), so a one-pass improve must start from this list, not from the top weakness.
    buildable = [row["id"] for row in weaknesses if (row.get("area") and row.get("contracts")) or row.get("shape") == "tool"]
    receipt = {"schema": SCHEMA, "at": now(), "weaknesses": weaknesses, "buildable": buildable,
               "sources": ["nightshift", "readiness", "suggestions", "tool_receipts", "laya_ledger"]}
    base = base_dir(root)
    base.mkdir(parents=True, exist_ok=True)
    (base / "observe.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=1), encoding="utf-8")
    return receipt


REFUSAL_KINDS = {"unknown", "refused", "policy", "guard", "blocked"}


def _refusal(failure) -> bool:
    """A failure that is the tool's own answer (a guard or policy said no, with a reason) rather than a crash, a
    timeout or a rejected argument."""
    kind = str((failure or {}).get("kind") or "")
    message = str((failure or {}).get("message") or "")
    return bool(message) and kind in REFUSAL_KINDS and not re.search(r"Traceback|Error:|timed out|violates", message)


def _areas(root):
    from .nightshift_contracts import areas
    try:
        return areas()
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------- propose

def propose(service, args) -> dict:
    """One proposal per weakness: what to build, where, and the contracts that prove it; stored as a suggestion too."""
    args = args if isinstance(args, dict) else {}
    weakness = args.get("weakness")
    if not isinstance(weakness, dict) and args.get("weaknessId"):
        observed = observe(service, {"limit": 100})
        weakness = next((row for row in observed["weaknesses"] if row["id"] == args["weaknessId"]), None)
    if not isinstance(weakness, dict) or not weakness.get("title"):
        raise ValueError("Supply a weakness (from observe) or its weaknessId")
    area = args.get("area") or weakness.get("area")
    contracts = list(args.get("contracts") or weakness.get("contracts") or [])
    if area and contracts:
        from .nightshift_contracts import validate
        validate({"type": "contracts", "area": area, "contracts": contracts})
    shape = _shape(service, weakness, args)
    kind = "repair" if area and contracts else "tool" if shape["shape"] == "tool" else "task"
    tool = None
    if kind == "tool":
        area, contracts = TOOL_AREA, list(TOOL_CONTRACTS)
        tool = _tool_spec(weakness, args)
    folder = args.get("folder") or weakness.get("folder") or str(service.root)
    title = str(args.get("title") or (("New tool: " + tool["name"]) if tool else ("Fix: " + weakness["title"])))[:160]
    brief = str(args.get("brief") or weakness.get("brief") or "").strip()
    if not brief:
        brief = (_tool_brief(weakness, tool) if kind == "tool" else
                 "Weakness seen in normal use: " + weakness["title"] + "\n" + (weakness.get("detail") or "") +
                 "\n\nFix the product so this stops happening. " +
                 (("Prove it with the CL contracts " + ", ".join(contracts) + " of proof area " + area + ".") if kind == "repair"
                  else "Add or extend a CL contract in the owning manual that would have caught it, then make it pass.") +
                 "\nNever read credential files or the NAS runbook; no commits; keep every save loadable.")
    identity = "cand-" + hashlib.sha256((weakness["id"] + "\0" + title + "\0" + brief).encode("utf-8")).hexdigest()[:12]
    existing = get(service.root, identity)
    if existing:
        return {"ok": True, "candidate": existing, "replayed": True}
    from . import neyvia_suggest as s
    suggestion = None
    try:
        folder_ok = Path(folder).is_dir()
        suggestion = s.propose(service.root, {"title": title, "brief": brief, "why": "Found by the self-improvement loop: " + (weakness.get("detail") or weakness["title"])[:900],
                                              "project": folder if folder_ok else None, "autoEligible": False}, source="rsi")["suggestion"]
        # never auto-eligible: a generic conversion would edit the live folder outside the loop's isolation and contracts
    except ValueError as exc:
        _log.warning("RSI propose: suggestion not stored: %s", exc)
    candidate = {"id": identity, "kind": kind, "title": title, "brief": brief, "weakness": weakness, "area": area, "contracts": contracts,
                 "folder": folder, "suggestionId": suggestion["id"] if suggestion else None, "publicPromotion": False, "shape": shape, "tool": tool}
    return {"ok": True, "candidate": _save(service.root, candidate, "proposed", ("proposed", {"weakness": weakness["id"], "shape": shape}))}


# ---------------------------------------------------------------- the shape of an improvement: a fix or a new tool

TOOL_AREA = "nightshift-loop"
TOOL_CONTRACTS = ("rsi.tool.created-from-gap",)
SHAPE_TASK = "rsi-shape"
SHAPE_OPTIONS = ["repair", "tool"]
SHAPE_QUESTION = ("A weakness was seen in normal use. Is it best answered by repairing what exists (repair) or by a new tool "
                  "that gives agents what they were missing (tool)?")


def _shape(service, weakness, args) -> dict:
    """What to build for a weakness. The caller's explicit kind wins; otherwise LAYA judges (triage rsi-shape) when it
    is available and confident, else the observation's own heuristic (a repeated refusal is a missing tool). Always says
    who decided."""
    explicit = args.get("kind")
    if explicit in SHAPE_OPTIONS:
        return {"shape": explicit, "by": "owner"}
    if weakness.get("contracts") and weakness.get("area"):
        return {"shape": "repair", "by": "contracts"}
    heuristic = "tool" if weakness.get("shape") == "tool" else "repair"
    try:
        from . import laya_service
        context = {"weakness": {key: weakness.get(key) for key in ("kind", "title", "detail", "tool", "gap", "shape")}}
        answer = laya_service.triage(service.root, SHAPE_TASK, SHAPE_QUESTION, SHAPE_OPTIONS, context=context, path="rsi.loop", timeout_s=LAYA_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        answer = {"route": "unavailable", "decision": None, "confidence": None, "error": type(exc).__name__}
    if answer.get("route") == "laya" and answer.get("decision") in SHAPE_OPTIONS:
        confidence = answer.get("confidence")
        return {"shape": answer["decision"], "by": "laya", "confidence": round(float(confidence), 4) if isinstance(confidence, (int, float)) else None}
    return {"shape": heuristic, "by": "heuristic", "layaRoute": answer.get("route")}


def _tool_spec(weakness, args) -> dict:
    """Name, slug and goal of the tool a gap calls for (deterministic from the gap; the owner may rename)."""
    source = str(args.get("toolName") or weakness.get("tool") or weakness.get("title") or "tool")
    slug = str(args.get("slug") or (plain_name(source, lambda text: re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:36], fallback="tool", limit=36) + "-helper")).strip("-")
    if not re.fullmatch(r"[a-z][a-z0-9-]*", slug):
        raise ValueError("A tool slug is lowercase letters, digits and dashes")
    gap = weakness.get("gap") or {}
    goal = str(args.get("goal") or (
        ("Let agents see why " + source + " refuses (" + str(gap.get("message") or weakness.get("detail") or "")[:120] + ") and what clears it, before they call it.")
        if gap else "Give agents what they were missing: " + str(weakness.get("detail") or weakness.get("title"))[:200]))
    return {"slug": slug, "name": str(args.get("toolName") or (source.split(".")[-1].replace("_", " ").title() + " helper"))[:100], "goal": goal,
            "path": "apps/" + slug, "gapTool": weakness.get("tool")}


def _tool_brief(weakness, tool) -> str:
    gap = weakness.get("gap") or {}
    return ("Gap seen in normal use: " + weakness["title"] + "\n" + (weakness.get("detail") or "") +
            ("\nLatest refusal: " + str(gap.get("message")) if gap.get("message") else "") +
            "\n\nThe loop has already scaffolded a Neyvia SDK app for the new tool at " + tool["path"] + " (neyvia.app.json, manual.cl, "
            "host-contract.json, www/, server.py) with the gap receipt " + tool["path"] + "/neyvia.gap.json. Make it a real tool: " + tool["goal"] +
            "\nImplement it inside that folder (www/app.js and server.py; keep manual.cl's G line equal to host-contract.json's goal, extend the "
            "manual's A lines and the contract's actions for what the tool does), explain the gap and the use in README.md under '## What gap this fills', "
            "and record in neyvia.gap.json an object implementedBy {how: <what the tool does and how it fills the gap, at least 40 characters>, files: [...]}. "
            "Prove it with the CL contract " + ", ".join(TOOL_CONTRACTS) + " of proof area " + TOOL_AREA + " (it checks the app, its manual, contracts and "
            "gap receipt in this checkout).\nNever read credential files or the NAS runbook; no commits; no package installs; keep every save loadable.")


def _template_hash(name="app.js") -> str:
    from .app_sdk import TEMPLATES
    try:
        return hashlib.sha256((TEMPLATES / "web" / name).read_bytes()).hexdigest()
    except OSError:
        return ""


def scaffold_tool(worktree, candidate) -> dict:
    """The new tool's skeleton through the Neyvia app SDK, inside the candidate's worktree: the SDK app (manual.cl,
    host-contract.json, www, server.py), a store-safe instance id, the gap receipt and the README section. The worker
    then fills it in; the contract rsi.tool.created-from-gap stays unmet until it does."""
    from .app_sdk import new_app
    from .durability import atomic_write_json
    tool = candidate["tool"]
    project = Path(worktree) / tool["path"]
    if project.exists():
        if _is_link(project) or Path(worktree).resolve() not in project.resolve().parents:
            raise ValueError("The tool path " + tool["path"] + " is a link or leaves the worktree")
        try:
            owner = json.loads((project / "neyvia.gap.json").read_text(encoding="utf-8")).get("candidateId")
        except (OSError, ValueError):
            owner = None
        if owner != candidate["id"]:
            raise ValueError("apps/" + tool["slug"] + " already exists and belongs to " + str(owner or "someone else") + "; choose another slug")
        return {"path": str(project), "reused": True}
    created = new_app(Path(worktree), {"path": tool["path"], "name": tool["name"], "kind": "web"})
    instance = "rsi-" + candidate["id"].removeprefix("cand-")  # the source store wants a lowercase id starting with a letter
    descriptor = json.loads((project / "neyvia.app.json").read_text(encoding="utf-8"))
    descriptor.update(instance=instance, purpose=tool["goal"])
    atomic_write_json(project / "neyvia.app.json", descriptor)
    atomic_write_json(project / "www" / "identity.json", {"instance": instance, "standard": "CL-1.1"})
    weakness = candidate["weakness"]
    receipt = {"schema": GAP_SCHEMA, "candidateId": candidate["id"], "createdBy": "rsi-loop", "createdAt": now(), "tool": tool,
               "gap": {"weaknessId": weakness.get("id"), "kind": weakness.get("kind"), "title": weakness.get("title"), "detail": weakness.get("detail"),
                       "evidence": weakness.get("evidence") or [], **(weakness.get("gap") or {})},
               "measuredBefore": weakness.get("title"), "shape": candidate.get("shape"), "implementedBy": None,
               "templateHashes": {"app.js": hashlib.sha256((project / "www" / "app.js").read_bytes()).hexdigest()}}  # the scaffold as made (the SDK fills placeholders)
    atomic_write_json(project / "neyvia.gap.json", receipt)
    readme = project / "README.md"
    readme.write_text(readme.read_text(encoding="utf-8").rstrip() + "\n\n## What gap this fills\n" + str(weakness.get("title")) + ": " +
                      str(weakness.get("detail") or "")[:300] + "\n\nGoal: " + tool["goal"] + "\n", encoding="utf-8")
    return {"path": str(project), "instance": instance, "manual": created["manual"], "contract": str(project / "host-contract.json"),
            "gapReceipt": str(project / "neyvia.gap.json"), "reused": False}


GAP_SCHEMA = "neyvia.rsi-gap.v1"


def tool_check(project: Path) -> dict:
    """Is a loop-made tool complete? The SDK descriptor reads, manual.cl's G line equals the contract goal, the contract
    has a journey and actions, the gap receipt names the gap and who implemented it, the README explains the gap, and
    the app's code is no longer the SDK template."""
    problems = []
    project = Path(project)
    try:
        from .app_sdk import descriptor
        info = descriptor(project)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "problems": ["descriptor: " + str(exc)[:200]]}
    try:
        contract_path, manual_path = project / str(info.get("contract") or "host-contract.json"), project / str(info.get("manual") or "manual.cl")
        if any(project.resolve() not in path.resolve().parents for path in (contract_path, manual_path)):
            return {"ok": False, "problems": ["the descriptor's manual or contract path leaves the project"]}
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
        manual = manual_path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return {"ok": False, "problems": ["manual or contract unreadable: " + str(exc)[:200]]}
    goal = str(contract.get("goal") or "")
    if not goal or not any(line.startswith("G ") and line.split(":", 1)[-1].strip() == goal for line in manual.splitlines()):
        problems.append("manual.cl has no G line equal to host-contract.json's goal")
    if not contract.get("journey") or not isinstance(contract.get("actions"), dict) or not contract["actions"]:
        problems.append("host-contract.json needs a journey and actions")
    procedure = str(((contract.get("procedure") or {}).get("name")) or "")
    if not procedure or procedure == "app.counter" or set(contract.get("actions") or {}) <= {"increment", "decrement", "reset"}:
        problems.append("host-contract.json still describes the SDK counter: declare the tool's own procedure and actions")
    elif not re.search(r"^P\s+" + re.escape(procedure) + r"\(", manual, re.MULTILINE):
        problems.append("manual.cl needs a P line for the contract's procedure " + procedure)
    try:
        gap = json.loads((project / "neyvia.gap.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        gap = None
    if not isinstance(gap, dict) or gap.get("schema") != GAP_SCHEMA or not (gap.get("gap") or {}).get("title"):
        problems.append("neyvia.gap.json must name the gap (schema " + GAP_SCHEMA + ")")
        gap = gap if isinstance(gap, dict) else {}
    implemented = gap.get("implementedBy") if isinstance(gap.get("implementedBy"), dict) else None
    if not implemented or len(str(implemented.get("how") or "").strip()) < 40:
        problems.append("neyvia.gap.json.implementedBy.how must say how the tool fills the gap (40+ characters)")
    try:
        readme = (project / "README.md").read_text(encoding="utf-8")
    except OSError:
        readme = ""
    if "## What gap this fills" not in readme:
        problems.append("README.md needs a '## What gap this fills' section")
    template = str((gap.get("templateHashes") or {}).get("app.js") or _template_hash())
    try:
        current = hashlib.sha256((project / "www" / "app.js").read_bytes()).hexdigest()
    except OSError:
        current = ""
    if not current or current == template:
        problems.append("www/app.js is still the SDK template: the tool does nothing yet")
    return {"ok": not problems, "problems": problems, "instance": info.get("instance"), "goal": goal[:200], "implementedBy": implemented}


def tool_projects(checkout) -> list[Path]:
    """Every loop-made tool in a checkout: apps/*/neyvia.gap.json next to a neyvia.app.json."""
    base = Path(checkout) / "apps"
    if not base.is_dir():
        return []
    return sorted(folder for folder in base.iterdir() if not _is_link(folder) and (folder / "neyvia.gap.json").is_file() and (folder / "neyvia.app.json").is_file())


# ---------------------------------------------------------------- build in isolation (a git worktree)

def _git(cwd, *args, timeout=120, check=True):
    from .git_look import either
    done = either(cwd, "-c", "core.longpaths=true", *args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if check and done.returncode:
        raise ValueError("git " + " ".join(args[:2]) + " failed: " + (done.stderr.strip() or done.stdout.strip())[-500:])
    return done


def repo_for(root) -> Path:
    """The git checkout the loop isolates from and promotes to: the service root, or NEYVIA_RSI_REPO when an isolated
    backend (scratch state root) drives the loop on another checkout."""
    configured = os.environ.get("NEYVIA_RSI_REPO")
    return Path(configured).resolve() if configured else Path(root).resolve()


def worktrees_dir(root) -> Path:
    configured = os.environ.get("NEYVIA_RSI_WORKTREES")
    if configured:
        return Path(configured).resolve()
    live = repo_for(root)
    return live.parent / (live.name + "-rsi")


def _live_changes(live: Path) -> list[tuple[str, str]]:
    """(state, path) for every tracked change and every non-ignored untracked file of the live tree, as the files are now."""
    out = _git(live, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", timeout=300).stdout
    rows = []
    for entry in out.split("\0"):
        if len(entry) > 3:
            rows.append((entry[:2], entry[3:]))
    return rows


RUNTIME_STATE_DIRS = (".neyvia", ".agent_control", "proof", "dist", "build", "target", "__pycache__")
MAX_CARRY_BYTES = 32 * 1024 * 1024


def _runtime_state(relative: str, source: Path) -> bool:
    """Untracked files the candidate must not carry: runtime state and build outputs (the first real run copied 2 GB of
    LAYA weights and databases), and anything above 32 MB."""
    parts = relative.replace("\\", "/").split("/")
    if any(part in RUNTIME_STATE_DIRS for part in parts[:-1]):
        return True
    try:
        return source.is_file() and source.stat().st_size > MAX_CARRY_BYTES
    except OSError:
        return True


SECRET_NAMES = re.compile(r"(^|/)(\.env(\..*)?|auth\.json|credentials(\..*)?|secrets?(\..*)?|[^/]*\.(pem|key|p12|pfx)|[^/]*token[^/]*\.(json|txt))$", re.IGNORECASE)


def _secret_like(relative: str) -> bool:
    """Untracked files that look like credentials never travel into a candidate (tracked files are the repository's own choice)."""
    return bool(SECRET_NAMES.search(relative.replace("\\", "/")))


def _junction(link: Path, source: Path):
    """A directory junction through the Windows API (no shell: a path with & or ^ never becomes a command)."""
    import _winapi
    _winapi.CreateJunction(str(source), str(link))
    if not link.is_dir():
        raise OSError("junction " + str(link) + " was not created")


def _is_link(path: Path) -> bool:
    """A symlink or a Windows reparse point (junction). A path that cannot be inspected counts as a link: safer to leave
    behind (isolate) or to stop on (discard) than to follow."""
    try:
        if path.is_symlink():
            return True
        stat = path.stat(follow_symlinks=False)
        return os.name == "nt" and bool(getattr(stat, "st_file_attributes", 0) & 0x400)
    except OSError:
        return True


def _through_link(live: Path, relative: str) -> bool:
    """True when any directory on the way to the file is a link (copying through it would follow it)."""
    parts = relative.replace("\\", "/").split("/")[:-1]
    current = live
    for part in parts:
        current = current / part
        if _is_link(current):
            return True
    return False


def isolate(root, candidate) -> dict:
    """A worktree at HEAD carrying the live tree's changes (tracked edits and non-ignored new files, copied as they are on
    disk; deletions removed) committed as the candidate's baseline. A patch would not do: the live tree mixes line endings
    and its index rarely matches its files. node_modules is linked in (a junction; never delete a worktree without
    unlinking it first, see memory 'worktree junction cleanup' and ``discard``)."""
    live = repo_for(root)
    target = worktrees_dir(root) / candidate["id"]
    if target.exists():
        return {"path": str(target), "reused": True}
    target.parent.mkdir(parents=True, exist_ok=True)
    head = _git(live, "rev-parse", "HEAD").stdout.strip()
    _git(live, "worktree", "add", "--detach", str(target), head, timeout=600)
    copied, deleted, skipped, size, left = 0, 0, [], 0, []
    target_resolved = target.resolve()
    for state, relative in _live_changes(live):
        source, destination = live / relative, target / relative
        try:
            if not source.exists() and not source.is_symlink():  # deleted on the live tree
                if destination.exists():
                    destination.unlink()
                    deleted += 1
                continue
            if state == "??" and _runtime_state(relative, source):
                left.append(relative)  # untracked runtime state (LAYA weights, databases, logs, proof captures): not source
                continue
            if _is_link(source) or _through_link(live, relative) or (state == "??" and _secret_like(relative)):
                left.append(relative)  # links (or files behind one) are never followed into the baseline; credential-looking files never travel
                continue
            if target_resolved not in destination.resolve().parents:
                left.append(relative)  # a destination that resolves outside the worktree (a link on the way) is not written
                continue
            if source.is_file():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination, follow_symlinks=False)
                copied += 1
                size += source.stat().st_size
        except OSError as exc:
            skipped.append(relative + ": " + str(exc)[:80])
    for name in ("node_modules",):
        source, link = live / name, target / name
        if source.is_dir() and not link.exists() and os.name == "nt":
            _junction(link, source)
    _git(target, "add", "-A", timeout=600)
    _git(target, "-c", "user.email=rsi@neyvia.local", "-c", "user.name=Neyvia RSI", "commit", "-q", "--allow-empty", "-m", "RSI baseline for " + candidate["id"], timeout=600)
    baseline = _git(target, "rev-parse", "HEAD").stdout.strip()
    return {"path": str(target), "head": head, "baseline": baseline, "carriedTrackedChanges": True, "copied": copied, "deleted": deleted,
            "bytes": size, "skipped": skipped[:20], "leftBehind": len(left), "leftBehindSample": left[:20], "reused": False}


def _links_in(target: Path) -> list[Path]:
    """Every junction or symlink under the worktree, found without descending into any of them."""
    found = []

    def stop(exc):  # a folder that cannot be listed could hide a link: the discard must not proceed blind
        raise ValueError("Could not inspect " + str(getattr(exc, "filename", target)) + ": " + str(exc)[:100])

    for folder, dirs, files in os.walk(target, onerror=stop):
        base = Path(folder)
        for name in list(dirs):
            if _is_link(base / name):
                found.append(base / name)
                dirs.remove(name)
        for name in files:
            if (base / name).is_symlink():
                found.append(base / name)
    return found


def discard(root, candidate) -> dict:
    """Remove a candidate's worktree: unlink every junction or symlink inside it first (a junction into the live
    node_modules would otherwise be emptied), then git worktree remove --force. Only this one: "worktree prune" would
    also forget the person's worktrees on a disk that is not plugged in."""
    live = repo_for(root)
    target = Path((candidate.get("isolation") or {}).get("path") or (worktrees_dir(root) / candidate["id"]))
    if not target.exists():
        return {"path": str(target), "removed": False, "reason": "absent"}
    if worktrees_dir(root).resolve() not in target.resolve().parents:
        raise ValueError("Refusing to discard a folder outside the loop's worktrees directory")
    unlinked, stuck = [], []
    for path in _links_in(target):
        try:
            os.rmdir(path) if path.is_dir() else path.unlink()
            unlinked.append(str(path.relative_to(target)))
        except OSError as exc:
            stuck.append(str(path.relative_to(target)) + ": " + str(exc)[:80])
    if stuck:  # removing the tree now could follow the link into the live node_modules: stop here
        raise ValueError("Could not detach " + ", ".join(stuck)[:300] + "; the worktree is left in place")
    removed = _git(live, "worktree", "remove", "--force", str(target), timeout=600, check=False)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
        if not target.exists():
            _git(live, "worktree", "remove", str(target), timeout=300, check=False)  # git kept its note of the folder
    return {"path": str(target), "removed": not target.exists(), "unlinked": unlinked, "git": removed.stderr.strip()[-200:]}


def build(service, args) -> dict:
    """Prepare the isolated worktree and store the Night Shift repair task for a proposed candidate; arm it when asked."""
    args = args if isinstance(args, dict) else {}
    candidate = get(service.root, args.get("candidateId") or args.get("id"))
    if not candidate:
        raise ValueError("Unknown candidate")
    if candidate["state"] not in {"proposed", "failed", "building"}:
        raise ValueError("This candidate is " + candidate["state"] + "; build applies to proposed or failed ones")
    if candidate["state"] == "building":
        current = service.get(candidate.get("taskId") or "")
        if current and (current["status"] == "running" or (current["status"] == "waiting" and current.get("armed"))):
            raise ValueError("The candidate's task " + current["id"] + " is still " + current["status"] + "; one worker per worktree")
    if candidate.get("kind") not in {"repair", "tool"}:
        raise ValueError("Only a contract-bound repair or a new tool can be built by the loop; start the suggestion as a chat instead")
    try:  # always isolated: the loop never lets a worker edit the live tree directly
        isolation = {**isolate(service.root, candidate), "isolated": True}
        if candidate["kind"] == "tool":
            isolation["tool"] = scaffold_tool(isolation["path"], candidate)
    except (ValueError, OSError, FileExistsError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Isolation failed: " + str(exc)[:300]) from exc
    from .nightshift_repair import create as repair
    task_identity = _next_task_id(service, candidate)
    notes = ["Weakness: " + candidate["weakness"].get("title", "") + " — " + (candidate["weakness"].get("detail") or "")[:300],
             "This checkout is an isolated worktree; the loop promotes your patch to the live tree only after the contracts pass here and LAYA agrees.",
             "node_modules is the live tree's (linked in): never install, update or remove packages here."]
    if candidate["kind"] == "tool":
        notes.append("The new tool's SDK app is scaffolded at " + candidate["tool"]["path"] + " with its gap receipt neyvia.gap.json; the loop lists it "
                     "privately in the owner's library after promotion, and only the owner publishes it.")
    result = repair(service, {"area": candidate["area"], "contracts": candidate["contracts"], "folder": isolation["path"], "id": task_identity,
                              "title": candidate["title"][:100], "harness": args.get("harness"), "model": args.get("model"),
                              "effort": args.get("effort"), "goal": candidate["brief"][:2000], "notes": notes, "limits": args.get("limits") or {}},
                    start=False)
    # The candidate is linked to its task before the task may run: a fast worker's completion then finds it building.
    saved = _save(service.root, candidate, "building", ("built-task", {"task": task_identity, "started": False}),
                  isolation=isolation, taskId=task_identity, harness=result["task"]["harness"], model=args.get("model"), startedAt=None)
    started = False
    if args.get("start") and result["task"]["status"] in {"waiting", "blocked"} and not result["task"].get("runId"):
        service.start([task_identity])
        started = True
        with _lock:  # the start marker goes onto the ledger's current row: a fast worker may already have advanced it
            saved = _save(service.root, get(service.root, candidate["id"]) or saved, None, ("started", {"task": task_identity}), startedAt=now())
        result["task"] = service.get(task_identity)
    return {"ok": True, "candidate": saved, "task": result["task"], "started": started}


def _next_task_id(service, candidate) -> str:
    """rsi-<candidate> for the first build; rsi-<candidate>-<n> once that task has run (a finished task is never reused)."""
    base = TASK_PREFIX + candidate["id"].removeprefix("cand-")
    for attempt in range(0, 50):
        identity = base if attempt == 0 else f"{base}-{attempt + 1}"
        existing = service.get(identity)
        if existing is None or (existing["status"] in {"waiting", "blocked"} and not existing.get("runId")):
            return identity
    raise ValueError("Too many build attempts for " + candidate["id"])


def candidate_for_task(task_id) -> str | None:
    """The candidate a loop task belongs to (rsi-<hex>[-<n>] → cand-<hex>)."""
    text = str(task_id)
    if not text.startswith(TASK_PREFIX):
        return None
    return "cand-" + text[len(TASK_PREFIX):].split("-")[0]


# ---------------------------------------------------------------- verify: the patch and its proof

def verify(service, candidate) -> dict:
    """After Night Shift verified the contracts in the worktree, capture the candidate as a patch with a diffstat."""
    task = service.get(candidate.get("taskId") or "")
    if not task or task["status"] != "done":
        raise ValueError("The candidate's repair task is not done")
    evidence = task.get("evidence") or {}
    inner = evidence.get("evidence") if evidence.get("type") == "run" else evidence
    if not inner or inner.get("type") != "contracts" or not inner.get("verified"):
        raise ValueError("The task finished without verified contracts evidence")
    isolation = candidate.get("isolation") or {}
    folder = Path(isolation.get("path") or candidate["folder"])
    patch_text, stat, names = "", "", ""
    if isolation.get("isolated"):
        _git(folder, "add", "-A", timeout=300)
        patch_text = _git(folder, "diff", "--cached", "--binary", timeout=300).stdout
        stat = _git(folder, "diff", "--cached", "--stat", timeout=300).stdout.strip()
        # Each file by its real name, also the old name of one that was moved: moving a check away is a change to it.
        names = _git(folder, "diff", "--cached", "--name-only", "-z", "--no-renames", timeout=300).stdout
        _git(folder, "reset", "-q", timeout=300, check=False)
    folder_receipts = base_dir(service.root) / candidate["id"]
    folder_receipts.mkdir(parents=True, exist_ok=True)
    patch_path = folder_receipts / "candidate.patch"
    patch_path.write_text(patch_text, encoding="utf-8", newline="\n")
    if len(patch_text.encode("utf-8")) > MAX_PATCH_BYTES:
        raise ValueError("Candidate patch is larger than 4 MB; hold for the owner")
    files = [name for name in names.split("\0") if name]  # --stat abbreviates long paths with "..."
    before = ((task.get("evidenceBefore") or {}).get("contracts") or {})
    proof = {"receipt": inner.get("receipt"), "sha256": inner.get("sha256"), "results": inner.get("results"), "contracts": inner.get("contracts"),
             "failedBefore": inner.get("failedBefore") or [], "before": before, "elapsedSeconds": inner.get("elapsedSeconds")}
    return _save(service.root, candidate, "built", ("verified", {"files": files, "patchBytes": len(patch_text)}),
                 patch=str(patch_path), patchSha256=hashlib.sha256(patch_text.encode("utf-8")).hexdigest(), diffstat=stat, files=files,
                 proof=proof, measure=measure(candidate, proof), runId=task.get("runId"), verifiedAt=now())


def measure(candidate, proof) -> dict:
    """The before → after the owner reads in the history: what the contracts measured, never the worker's own word."""
    contracts = list(candidate.get("contracts") or [])
    failed_before = [identity for identity in (proof.get("failedBefore") or []) if identity in contracts] or list(proof.get("failedBefore") or [])
    results = proof.get("results") or {}
    failing_after = [identity for identity in contracts if not (results.get(identity) or {}).get("ok")]
    baseline = proof.get("before") or {}
    if baseline.get("known") is False:
        failed_before = None
    if candidate.get("kind") == "tool":
        weakness = candidate.get("weakness") or {}
        return {"metric": "gap", "before": str(weakness.get("title") or "a missing tool")[:160] + " (no tool for it)",
                "after": "tool " + str((candidate.get("tool") or {}).get("path") or "") + (" verified by " + ", ".join(contracts) if not failing_after else " still failing " + ", ".join(failing_after))}
    return {"metric": "contracts", "before": ("baseline unknown (" + str(len(contracts)) + " contracts)") if failed_before is None else
            f"{len(failed_before)} of {len(contracts)} contracts failing" + (" (" + ", ".join(failed_before)[:120] + ")" if failed_before else ""),
            "after": ("all " + str(len(contracts)) + " pass") if not failing_after else "still failing " + ", ".join(failing_after)[:120]}


# ---------------------------------------------------------------- decide: LAYA keep / hold

def laya_observation(service, candidate) -> dict:
    from .neyvia_suggest import intent_notes, _capped
    proof = candidate.get("proof") or {}
    context = {"candidate": {"title": candidate.get("title"), "weakness": (candidate.get("weakness") or {}).get("title"),
                             "area": candidate.get("area"), "contracts": candidate.get("contracts"), "files": (candidate.get("files") or [])[:20],
                             "diffstat": str(candidate.get("diffstat") or "")[-800:], "failedBefore": proof.get("failedBefore") or [],
                             "contractsAfter": {key: bool((value or {}).get("ok")) for key, value in (proof.get("results") or {}).items()}},
               "intentNotes": _capped(intent_notes(service, candidate.get("folder")) or [], 1600)}
    observation = {"question": LAYA_QUESTION, "context": context, "options": list(LAYA_OPTIONS)}
    while len(json.dumps(observation, ensure_ascii=False)) > 7600 and len(context["candidate"]["diffstat"]) > 100:
        context["candidate"]["diffstat"] = context["candidate"]["diffstat"][-len(context["candidate"]["diffstat"]) // 2:]
    return observation


def decide(service, candidate, *, laya_fn=None) -> dict:
    """Contracts passing is required; LAYA's confident keep promotes, anything else holds for the owner."""
    if candidate["state"] not in {"built", "held"}:
        raise ValueError("Decide applies to a built (verified) candidate")
    proof = candidate.get("proof") or {}
    results = proof.get("results") or {}
    if not candidate.get("contracts") or not all((results.get(identity) or {}).get("ok") for identity in candidate["contracts"]):
        return _save(service.root, candidate, "held", ("held", {"why": "contracts"}), decision={"decision": "hold", "why": "contracts", "at": now()},
                     reason="Its contracts did not all pass; nothing is promoted without them")
    if not candidate.get("files"):
        return _save(service.root, candidate, "held", ("held", {"why": "empty"}), decision={"decision": "hold", "why": "empty", "at": now()},
                     reason="The worker changed nothing, so there is nothing to promote")
    judges = [str(name) for name in candidate["files"] if JUDGE_PATHS.search(str(name).replace("\\", "/"))]
    if judges:
        return _save(service.root, candidate, "held", ("held", {"why": "judge", "files": judges[:20]}),
                     decision={"decision": "hold", "why": "judge", "files": judges[:20], "at": now(), "by": "owner-pending"},
                     reason="It also changes what checks it (" + ", ".join(judges[:3]) + (f" and {len(judges) - 3} more" if len(judges) > 3 else "")
                            + "), so it waits for you")
    observation = laya_observation(service, candidate)
    try:
        if laya_fn is not None:
            answer = laya_fn(observation)
        else:
            from . import laya_service
            answer = laya_service.triage(service.root, LAYA_TASK, LAYA_QUESTION, LAYA_OPTIONS, context=observation["context"], path="rsi.loop", timeout_s=LAYA_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001
        answer = {"route": "unavailable", "decision": None, "confidence": None, "reason": type(exc).__name__}
    route, decision = answer.get("route"), answer.get("decision")
    why = "keep" if route == "laya" and decision == "keep" else "held" if route == "laya" else "unsure" if route == "escalate" else "unavailable"
    confidence = answer.get("confidence")
    verdict = {"decision": "keep" if why == "keep" else "hold", "why": why, "route": route,
               "confidence": round(float(confidence), 4) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None, "at": now(),
               "by": "laya" if route == "laya" else "owner-pending"}
    label = {"keep": "LAYA keeps it", "held": "held by LAYA", "unsure": "LAYA unsure: your call", "unavailable": "LAYA unavailable: your call"}[why]
    return _save(service.root, candidate, "kept" if why == "keep" else "held", ("decided", verdict), decision=verdict, reason=label,
                 decidedBy="laya" if route == "laya" else None)


# ---------------------------------------------------------------- promote, watch, roll back

def _contracts_on_live(service, candidate, label):
    from .nightshift_contracts import run_area
    return run_area(repo_for(service.root), candidate["area"], candidate["contracts"], label=label)


def _apply(live, patch, *, check_only=True, reverse=False):
    """Plain git apply on the working tree (--check first when asked). Never --3way: a failed three-way merge leaves
    conflict markers and index changes on the live tree, so a hunk the live tree moved meanwhile holds the candidate."""
    flags = ["--whitespace=nowarn"] + (["-R"] if reverse else []) + (["--check"] if check_only else [])
    return _git(live, "apply", *flags, str(patch), timeout=300, check=False)


def _live_lock(service, live) -> str | None:
    """The Night Shift task that owns the live checkout right now (its write lock), if any."""
    from .nightshift import folder_lock_key
    key = folder_lock_key(live)
    with service.connect() as db:
        for row in db.execute("SELECT folder, task FROM locks"):
            if os.path.normcase(str(row["folder"])) == key:
                return str(row["task"])
    return None


@contextmanager
def _reserve_live(service, live, candidate):
    """Hold Night Shift's write lock on the live checkout (the same locks row its dispatcher honours) while the patch is
    applied, verified or reversed; yields the owning task id instead when another task has it."""
    from .nightshift import folder_lock_key
    key, holder = folder_lock_key(live), "rsi:" + candidate["id"]
    with service.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        owner = next((str(row["task"]) for row in db.execute("SELECT folder, task FROM locks") if os.path.normcase(str(row["folder"])) == key), None)
        if owner is None:
            db.execute("INSERT INTO locks VALUES(?,?)", (key, holder))
    if owner is not None:
        yield owner
        return
    try:
        yield None
    finally:
        with service.connect() as db:
            db.execute("DELETE FROM locks WHERE folder=? AND task=?", (key, holder))


def promote(service, candidate, *, by="loop") -> dict:
    """Apply the patch to the live tree, run the contracts there at once, and roll back on a regression."""
    if candidate["state"] not in {"kept", "held"}:
        raise ValueError("Promote applies to a kept candidate (or a held one the owner keeps)")
    if by != "owner" and (candidate.get("decision") or {}).get("decision") != "keep":
        raise ValueError("Only LAYA's keep or the owner promotes a candidate")
    live = repo_for(service.root)
    patch = Path(candidate.get("patch") or "")
    if not patch.is_file() or hashlib.sha256(patch.read_bytes()).hexdigest() != candidate.get("patchSha256"):
        raise ValueError("The candidate patch is missing or changed")
    if not patch.read_text(encoding="utf-8").strip():
        raise ValueError("The candidate patch is empty")
    with _reserve_live(service, live, candidate) as owner:
        if owner:
            return _save(service.root, candidate, "held", ("held", {"why": "live-locked", "task": owner}),
                         reason="The live checkout is being edited by Night Shift task " + owner + "; keep it again when that run is over")
        # The live tree carries uncommitted work (its index rarely matches its files), so the patch goes onto the working tree itself.
        check = _apply(live, patch)
        if check.returncode:
            return _save(service.root, candidate, "held", ("held", {"why": "conflict"}), reason="The patch no longer applies to the live tree: " + check.stderr.strip()[-300:])
        applied = _apply(live, patch, check_only=False)
        if applied.returncode:
            return _save(service.root, candidate, "held", ("held", {"why": "apply-failed"}), reason="Applying the patch failed: " + applied.stderr.strip()[-300:])
        promoted = _save(service.root, candidate, "promoted", ("promoted", {"by": by}), promotedAt=now(), promotedBy=by,
                         decidedBy=by if by == "owner" else candidate.get("decidedBy") or "laya")
        promoted = _remember(service, promoted, "promoted")
        watched = _watch_locked(service, promoted, label="after-promote")
        if watched["state"] == "watched" and watched.get("kind") == "tool":
            watched = _list_privately(service, watched)
        return watched


# ---------------------------------------------------------------- the store: a private listing, publishing is the owner's click

def _list_privately(service, candidate) -> dict:
    """A promoted tool goes into the owner's private library (the source store, origin developer-source, publisher
    local-owner) as a listing draft. Nothing is published: that is the owner's separate click (``publish``)."""
    tool = candidate.get("tool") or {}
    source = repo_for(service.root) / str(tool.get("path") or "")
    listing = {"store": "source-marketplace", "visibility": "private", "publish": {"state": "draft"}, "listedAt": now(), "source": str(source)}
    try:
        from .source_marketplace import SourceMarketplace
        item = SourceMarketplace(service.root).install(str(source))["item"]
        listing.update(itemId=item["id"], name=item.get("name"), summary=item.get("summary"), enabled=item.get("enabled"), state="listed")
    except Exception as exc:  # noqa: BLE001 - the promotion stands; the listing says what went wrong
        listing.update(state="failed", error=str(exc)[:300])
    return _save(service.root, candidate, None, ("listed", listing), listing=listing)


def _unlist(service, candidate) -> dict | None:
    """Rolling a tool back takes its listing out of the library (switched off first: the store refuses to remove an
    enabled item) and withdraws a store proposal the owner had made."""
    listing = candidate.get("listing")
    if not listing or listing.get("state") != "listed" or not listing.get("itemId"):
        return listing
    publish_state = dict(listing.get("publish") or {})
    if publish_state.get("applicationId"):
        try:
            from .neyvia_application_contract import unregister_sdk_application
            unregister_sdk_application(service.root, publish_state["applicationId"])
            publish_state.update(state="withdrawn", withdrawnAt=now())
        except Exception as exc:  # noqa: BLE001
            publish_state.update(withdrawError=str(exc)[:200])
    try:
        from .source_marketplace import SourceMarketplace
        store = SourceMarketplace(service.root)
        if store._load()["items"].get(listing["itemId"], {}).get("enabled"):
            store.set_enabled(listing["itemId"], False)
        store.remove(listing["itemId"])
        return {**listing, "state": "removed", "removedAt": now(), "publish": publish_state, "visibility": "private"}
    except Exception as exc:  # noqa: BLE001
        return {**listing, "state": "remove-failed", "error": str(exc)[:300], "publish": publish_state}


def publish(service, candidate) -> dict:
    """The owner's explicit publish click: the tool is proposed to the store through the application registry
    (marketplaceProposed, version, publisher = the owner); the registry's own validation decides and its problems are
    recorded on the listing instead of being hidden. A proposal is not a signed store package: the store's packaging
    and signing steps still follow, so the listing says "proposed", never "published". Never called by the loop."""
    listing = dict(candidate.get("listing") or {})
    if candidate["state"] not in {"promoted", "watched"} or listing.get("state") != "listed":
        raise ValueError("Publish applies to a promoted tool that is listed in your library")
    tool = candidate.get("tool") or {}
    request_receipt = {"state": "requested", "by": "owner", "at": now()}
    try:
        from .neyvia_application_contract import register_sdk_application
        answer = register_sdk_application(service.root, {
            "applicationId": "rsi." + str(listing.get("itemId") or tool.get("slug")), "name": listing.get("name") or tool.get("name"),
            "summary": listing.get("summary") or tool.get("goal"), "version": "0.1.0", "marketplaceProposed": True,
            "publisher": {"id": "local-owner"}, "provenance": {"publisher": "local-owner", "origin": "rsi-loop", "candidateId": candidate["id"]},
            "projectRoot": listing.get("source")})
        if answer.get("registered"):
            request_receipt.update(state="proposed", registry="sdk-applications", applicationId=answer.get("applicationId"),
                                   next="store packaging and signing")
        else:
            request_receipt.update(state="refused", problems=answer.get("problems") or [answer.get("detail") or "refused"])
    except Exception as exc:  # noqa: BLE001
        request_receipt.update(state="failed", error=str(exc)[:300])
    listing["publish"] = request_receipt
    listing["visibility"] = "proposed" if request_receipt["state"] == "proposed" else "private"
    return _save(service.root, candidate, None, ("publish", request_receipt), listing=listing)


def _keepable(row) -> bool:
    """A held change the owner's Keep can put live: its verified patch is still on disk, unchanged and not empty."""
    patch = Path(row.get("patch") or "")
    try:
        data = patch.read_bytes() if row.get("patch") and patch.is_file() else b""
    except OSError:
        return False
    return bool(data.strip()) and hashlib.sha256(data).hexdigest() == row.get("patchSha256")


def history(root, *, limit=50) -> dict:
    """What got better: first the built changes held for the owner's Keep or Don't keep, then every promoted change
    (live or rolled back) with its before → after measure, who decided and what the owner can still do about it.
    Read by the chat's history card and by the read tool rsi.history."""
    rows, waiting = [], []
    with _db(root) as db:
        found = [_row(row) for row in db.execute("SELECT * FROM candidates WHERE state IN ('promoted','watched','rolled_back','held')").fetchall()]
    for row in found:
        if row["state"] == "held":
            if row.get("patch"):  # built and verified; a held proposal without a patch has nothing to keep yet
                keepable = _keepable(row)
                waiting.append({"id": row["id"], "title": row.get("title"), "kind": row.get("kind"), "state": "held", "measure": row.get("measure"),
                                "decidedBy": None, "decision": row.get("decision"), "heldAt": row.get("updatedAt"),
                                "reason": row.get("reason") if keepable else "Its patch is missing or changed, so it can no longer go live; Don't keep clears it",
                                "files": (row.get("files") or [])[:12], "contracts": row.get("contracts") or [],
                                "canKeep": keepable, "canDecline": True, "canRollBack": False, "canPublish": False})
            continue
        if not row.get("promotedAt"):
            continue
        listing = row.get("listing") or {}
        rows.append({"id": row["id"], "title": row.get("title"), "kind": row.get("kind"), "state": row["state"], "measure": row.get("measure"),
                     "decidedBy": row.get("decidedBy") or ("owner" if row.get("promotedBy") == "owner" else "laya"), "decision": row.get("decision"),
                     "promotedAt": row.get("promotedAt"), "rolledBackAt": row.get("rolledBackAt"), "rolledBackBy": row.get("rolledBackBy"),
                     "reason": row.get("reason"), "files": (row.get("files") or [])[:12], "contracts": row.get("contracts") or [],
                     "lastWatch": row.get("lastWatch"), "listing": listing or None,
                     "canRollBack": row["state"] in {"promoted", "watched"}, "canPublish": listing.get("state") == "listed" and (listing.get("publish") or {}).get("state") == "draft"})
    rows.sort(key=lambda row: row.get("promotedAt") or "", reverse=True)
    waiting.sort(key=lambda row: row.get("heldAt") or "", reverse=True)
    stop = max(1, min(int(limit), 200))
    return {"schema": SCHEMA, "rows": waiting[:stop] + rows[:stop], "waiting": len(waiting), "publicPromotion": False}


def watch(service, candidate, *, label="watch") -> dict:
    """Run the candidate's contracts on the live tree; a failure after promotion rolls the patch back and records it."""
    if candidate["state"] not in {"promoted", "watched"}:
        raise ValueError("Watch applies to a promoted candidate")
    with _reserve_live(service, repo_for(service.root), candidate) as owner:
        if owner:
            raise ValueError("The live checkout is being edited by Night Shift task " + owner + "; watch when that run is over")
        return _watch_locked(service, candidate, label=label)


def _watch_locked(service, candidate, *, label):
    try:
        receipt = _contracts_on_live(service, candidate, label)
    except Exception as exc:  # noqa: BLE001 - a verifier that cannot run must not leave the patch on the live tree unwatched
        _log.warning("RSI watch could not run for %s: %s", candidate["id"], exc)
        receipt = {"ok": False, "receipt": None, "failing": list(candidate.get("contracts") or []), "error": "The verifier could not run: " + str(exc)[:300]}
    watches = list(candidate.get("watches") or []) + [{"at": now(), "ok": receipt["ok"], "receipt": receipt["receipt"], "failing": receipt["failing"], "label": label}]
    if receipt["ok"]:
        return _save(service.root, candidate, "watched", ("watched", {"ok": True, "receipt": receipt["receipt"]}), watches=watches, lastWatch=watches[-1])
    return _rollback_locked(service, {**candidate, "watches": watches}, "Regression on the live tree: " + (receipt["error"] or "contracts failed"), by="loop")


def rollback(service, candidate, reason, *, by="owner") -> dict:
    """Reverse the patch on the live tree. A reversal that fails leaves the candidate promoted with the reason (the
    owner reverts by hand or tries again); only a clean reversal records rolled_back."""
    if candidate["state"] not in {"promoted", "watched"}:
        raise ValueError("Roll back applies to a promoted candidate")
    with _reserve_live(service, repo_for(service.root), candidate) as owner:
        if owner and by == "owner":
            raise ValueError("The live checkout is being edited by Night Shift task " + owner + "; roll back when that run is over")
        return _rollback_locked(service, candidate, reason, by=by, owner=owner)


def _rollback_locked(service, candidate, reason, *, by, owner=None) -> dict:
    live = repo_for(service.root)
    patch = Path(candidate.get("patch") or "")
    reverted, detail = None, None
    if owner:
        detail = "live checkout locked by task " + owner
    else:
        try:
            reverted = _apply(live, patch, check_only=False, reverse=True)
            detail = None if reverted.returncode == 0 else reverted.stderr.strip()[-200:]
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            detail = "reversal did not run: " + str(exc)[:200]
    if detail is not None and not owner and candidate.get("kind") == "tool":
        # A tool's patch only adds its folder; when the reverse patch no longer applies (the regression edited the tool's
        # own files), removing that folder is the exact reversal.
        fallback = _remove_tool_files(live, candidate)
        detail = None if fallback is None else detail + "; " + fallback
    if detail is not None:
        return _save(service.root, candidate, "promoted", ("rollback-failed", {"by": by, "error": detail}),
                     reason=reason + " (still on the live tree; manual revert needed: " + detail + ")", revertClean=False,
                     watches=candidate.get("watches"), lastWatch=(candidate.get("watches") or [None])[-1])
    rolled = _save(service.root, candidate, "rolled_back", ("rolled_back", {"by": by, "reverted": True}),
                   rolledBackAt=now(), rolledBackBy=by, reason=reason, revertClean=True, listing=_unlist(service, candidate),
                   decidedBy=by if by == "owner" else candidate.get("decidedBy"))
    return _remember(service, rolled, "rolled_back")


def _remove_tool_files(live, candidate) -> str | None:
    """Reverse a tool promotion by removing its folder, only when every file the patch touched lives in that folder
    and nothing inside is a link. Returns why it could not, or None when done."""
    path = str((candidate.get("tool") or {}).get("path") or "").replace("\\", "/").rstrip("/")
    try:  # the patch names every file in full (the stored diffstat abbreviates long paths)
        files = re.findall(r"^diff --git a/(\S+) b/", Path(candidate.get("patch") or "").read_text(encoding="utf-8"), re.MULTILINE)
    except OSError:
        files = []
    if not path or not files or not all(f.startswith(path + "/") for f in files):
        return "the patch touches files outside the tool folder"
    folder = Path(live) / path
    if not folder.is_dir() or _is_link(folder) or Path(live).resolve() not in folder.resolve().parents:
        return "the tool folder is missing or a link"
    try:
        if _links_in(folder):
            return "links inside the tool folder"
        shutil.rmtree(folder)
    except (OSError, ValueError) as exc:
        return "removing the tool folder failed: " + str(exc)[:120]
    return None if not folder.exists() else "the tool folder is still there"


# ---------------------------------------------------------------- memory: later chats recall what the loop changed

def _owner(service) -> str | None:
    """The signed-in owner whose memory scope gets the record (Night Shift's backend, else the live workspace's)."""
    name = getattr(getattr(service, "backend", None), "username", None)
    if not name:
        try:
            from .neyvia_workspace_tools import _services
            workspace = _services.get(str(state_root(Path(service.root))))
            name = getattr(getattr(workspace, "backend", None), "username", None)
        except Exception:  # noqa: BLE001
            name = None
    return name if isinstance(name, str) and name.strip() else None


def _memory_record(candidate, event) -> dict:
    title = str(candidate.get("title") or candidate["id"])[:200]
    files = [str(name).replace("\\", "/") for name in candidate.get("files") or []
             if name and not Path(str(name)).is_absolute() and ".." not in str(name).replace("\\", "/").split("/")][:10]
    contracts = [str(c) for c in candidate.get("contracts") or []][:8]
    when = datetime.now().astimezone().strftime("%d %b %Y %H:%M")
    proven = (" Proven by the CL contracts " + ", ".join(contracts) + " of area " + str(candidate.get("area")) + ".") if contracts else ""
    measure = candidate.get("measure") or {}
    measured = (" Measured: " + str(measure.get("before")) + " -> " + str(measure.get("after")) + ".") if measure.get("before") else ""
    touched = (" Files: " + ", ".join(files) + ".") if files else ""
    if event == "promoted":
        who = "the owner's Keep" if candidate.get("promotedBy") == "owner" else "LAYA's keep"
        key = "Self-improvement promoted " + candidate["id"]
        content = (f"On {when} Neyvia's self-improvement loop promoted \u201c{title}\u201d to the live tree ({who})." + touched + proven + measured +
                   " Its contracts are checked again on a cadence and the patch is rolled back if they fail; the owner can roll it back from What got better.")
        kind = "fact"
    else:
        who = "the owner" if candidate.get("rolledBackBy") == "owner" else "the loop's watch"
        key = "Self-improvement rolled back " + candidate["id"]
        reason = " ".join(str(candidate.get("reason") or "").split()).rstrip(".")[:300]
        content = (f"On {when} the self-improvement change \u201c{title}\u201d was rolled back by {who}: " + reason + "." +
                   touched + " The patch is off the live tree; do not apply it again without fixing why" + (" its contracts " + ", ".join(contracts) if contracts else " it") + " failed."
                   # Recall lists past work by its labelled outcome, so the reason stays in view instead of behind the first 120 characters.
                   + ("\noutcome: rolled back: " + reason + "." if reason else ""))
        kind = "pitfall"
    entities = list(dict.fromkeys([candidate["id"], *([str(candidate["area"])] if candidate.get("area") else []), *contracts]))[:12]
    cues = {"intent": ["self-improvement", "rsi"], "entities": entities}
    if files:
        cues["files"] = files
    return {"key": key, "content": content[:2000], "kind": kind, "cues": cues, "exportPolicy": "provider", "requestId": "rsi:" + candidate["id"] + ":" + event}


def _remember(service, candidate, event) -> dict:
    """A promotion or a roll back becomes a memory record in the owner's scope for the live checkout (the memory
    ledger's public store API), so later chats there recall what the loop changed, or undid and why. Active at once
    (the owner switched the loop on; like the project map it is an observed fact, not an agent's guess) and shared with
    the chat's provider. The record's receipt goes onto the candidate; a memory that cannot be written never undoes the
    promotion or the roll back."""
    try:
        from .cue_memory import CueMemoryStore, MemoryContext
        owner = _owner(service)
        if not owner:
            raise ValueError("no signed-in owner on this PC")
        project = repo_for(service.root)
        context = MemoryContext(Path(service.root), owner, project if project.is_dir() else Path(service.root), source_id="rsi:" + candidate["id"],
                                source_kind="rsi_loop", explicit_write=True, provider_export_authorized=True)
        body = _memory_record(candidate, event)
        written = CueMemoryStore(context).mutate("remember", body)
        memory = {"event": event, "written": True, "id": written["memory"]["id"], "key": body["key"], "status": written["memory"]["status"],
                  "kind": body["kind"], "project": str(context.project_path), "at": now()}
    except Exception as exc:  # noqa: BLE001
        _log.warning("RSI loop could not remember %s of %s: %s", event, candidate.get("id"), exc)
        memory = {"event": event, "written": False, "error": str(exc)[:200], "at": now()}
    return _save(service.root, candidate, None, None, memories=[*(candidate.get("memories") or []), memory])


# ---------------------------------------------------------------- LAYA learns from the owner's keep / roll back

def teach(service, candidate, how):
    """The owner's Keep teaches keep, Roll back teaches hold, on the same observation triage asks with."""
    if how not in LABEL_FOR:
        return
    def job():
        try:
            from .neyvia_suggest import _instant_ready
            from .laya_instant import store
            if _instant_ready():
                store(str(Path(service.root).resolve())).learn(LAYA_DOMAIN, laya_observation(service, candidate), LABEL_FOR[how],
                                                              "rsi-owner:" + candidate["id"], evidence={"candidateId": candidate["id"], "ownerAction": how})
        except Exception as exc:  # noqa: BLE001
            _log.warning("LAYA could not learn from an RSI decision: %s", exc)
    threading.Thread(target=job, name="rsi-laya-learn", daemon=True).start()


# ---------------------------------------------------------------- the cycle continues on Night Shift's events

def on_task_event(service, task_id):
    """Night Shift finished a loop task: verify → decide → promote (on LAYA's keep) → watch; failures hold or fail."""
    identity = candidate_for_task(task_id)
    if not identity:
        return
    with _lock:
        candidate = get(service.root, identity)
        if not candidate or candidate["state"] not in {"building"} or candidate.get("taskId") != str(task_id):
            return  # not this candidate's current build (an earlier attempt's task finishing late)
        task = service.get(task_id)
        if not task:
            return
        try:
            if task["status"] == "done":
                candidate = verify(service, candidate)
                candidate = decide(service, candidate)
                if candidate["state"] == "kept":
                    candidate = promote(service, candidate, by="loop")
            elif task["status"] in {"needs_review", "blocked"}:
                _save(service.root, candidate, "failed", ("failed", {"task": task["status"]}), reason=str(task.get("reason") or task["status"])[:400])
        except Exception as exc:  # noqa: BLE001 - the loop records its own failure instead of raising into Night Shift
            _log.warning("RSI loop step failed for %s: %s", identity, exc)
            current = get(service.root, identity) or candidate
            if current["state"] in {"promoted", "watched"}:  # the patch is on the live tree: say so, never downgrade to failed
                _save(service.root, current, None, ("error", {"error": str(exc)[:400]}), reason="Step after promotion failed: " + str(exc)[:300])
            else:
                _save(service.root, current, "failed", ("failed", {"error": str(exc)[:400]}), reason=str(exc)[:400])


# ---------------------------------------------------------------- recap and entry points

def recap_rows(root, since) -> dict:
    rows = candidates(root, limit=200)
    def brief(row):
        return {"id": row["id"], "title": row.get("title"), "reason": row.get("reason"), "contracts": row.get("contracts") or [], "state": row["state"],
                "at": row.get("updatedAt"), "files": row.get("files") or [], "taskId": row.get("taskId"), "decision": row.get("decision"),
                "kind": row.get("kind"), "measure": row.get("measure"), "decidedBy": row.get("decidedBy"), "listing": row.get("listing")}
    return {"promoted": [brief(r) for r in rows if r["state"] in {"promoted", "watched"} and (r.get("promotedAt") or "") >= since],
            "rolledBack": [brief(r) for r in rows if r["state"] == "rolled_back" and (r.get("rolledBackAt") or "") >= since],
            "held": [brief(r) for r in rows if r["state"] in {"held", "failed"} and (r.get("updatedAt") or "") >= since],
            "building": [brief(r) for r in rows if r["state"] in {"building", "built", "kept"}]}


def status(root) -> dict:
    rows = candidates(root, limit=100)
    return {"schema": SCHEMA, "ok": True, "counts": {state: sum(1 for row in rows if row["state"] == state) for state in STATES},
            "candidates": [{key: row.get(key) for key in ("id", "state", "kind", "title", "area", "contracts", "taskId", "reason", "files", "updatedAt", "decision", "decidedBy", "measure", "listing")} for row in rows],
            "worktrees": str(worktrees_dir(root)), "repo": str(repo_for(root)), "publicPromotion": False}


DEFINITIONS = [
    ("rsi.observe", "Find weaknesses from normal use: Night Shift tasks that needed review, failed contract areas, suggestions LAYA held, failing tools, LAYA escalations. Read-only.",
     {"limit": {"type": "integer", "minimum": 1, "maximum": 100}}, []),
    ("rsi.propose", "Turn one observed weakness into a candidate improvement (a contract-bound repair when its contracts are known); stored as a suggestion the owner sees. Nothing runs.",
     {"weaknessId": {"type": "string"}, "weakness": {"type": "object"}, "area": {"type": "string"}, "contracts": {"type": "array", "items": {"type": "string"}},
      "title": {"type": "string"}, "brief": {"type": "string"}, "folder": {"type": "string"}}, []),
    ("rsi.build", "Prepare an isolated worktree and the Night Shift repair task for a proposed candidate (always isolated). Nothing runs until the owner starts it.",
     {"candidateId": {"type": "string"}, "harness": {"type": "string"}, "model": {"type": "string"}, "effort": {"type": "string"}}, ["candidateId"]),
    ("rsi.status", "Read the loop's candidates, their states, decisions, patches and receipts.", {}, []),
    ("rsi.history", "Read What got better: every change Neyvia made to itself (live or rolled back) with its before → after measure and who "
     "decided, and first the built changes held for the owner's Keep or Don't keep. Read-only.",
     {"limit": {"type": "integer", "minimum": 1, "maximum": 200}}, []),
    *POLICY_DEFINITIONS,  # rsi.policy / rsi.policy_set: the owner's nightly policy (rsi_policy; dispatched with the workspace)
]


def call(service, name, args):
    args = args if isinstance(args, dict) else {}
    if name == "rsi.observe":
        return observe(service, args)
    if name == "rsi.propose":
        return propose(service, args)
    if name == "rsi.build":
        return build(service, {**args, "start": False})
    if name == "rsi.status":
        return status(service.root)
    if name == "rsi.history":
        return history(service.root, limit=args.get("limit") or 50)
    raise ValueError("Unknown RSI loop tool")


def request(service, body) -> dict:
    """rsi_loop_command (owner): observe, propose, build (start allowed), verify, decide, promote, watch, rollback, keep, decline, publish,
    hold, discard, history, status, events, policy."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "status")
    root = service.root
    if op == "status":
        return status(root)
    if op == "history":
        return history(root, limit=body.get("limit") or 50)
    if op == "observe":
        return observe(service, body)
    if op == "policy":  # the owner's own screen: read, or set with the owner's authority (the command is the signed-in owner's)
        from . import rsi_policy
        if body.get("patch") is None:
            return rsi_policy.view(root)
        from .neyvia_workspace_tools import workspace_for
        return rsi_policy.set_policy(workspace_for(root, service.backend), body["patch"], person=True)
    if op == "propose":
        return propose(service, body)
    if op == "build":
        return build(service, body)
    identity = body.get("candidateId") or body.get("id")
    if op == "events":
        return {"events": events(root, identity)}
    if op in {"promote", "keep", "watch", "publish", "rollback", "hold", "decline", "discard"}:
        with _lock:  # one owner action at a time, on the candidate as it is now (a publish must not resurrect a rolled-back row)
            return _owner_op(service, op, identity, body)
    candidate = get(root, identity)
    if not candidate:
        raise ValueError("Unknown candidate")
    if op == "get":
        return {"candidate": candidate, "events": events(root, identity)}
    if op == "verify":
        return {"candidate": verify(service, candidate)}
    if op == "decide":
        return {"candidate": decide(service, candidate)}
    raise ValueError("Use op status, history, observe, propose, build, get, events, verify, decide, promote, keep, decline, watch, publish, rollback, hold or discard")


def _owner_op(service, op, identity, body) -> dict:
    root = service.root
    candidate = get(root, identity)
    if not candidate:
        raise ValueError("Unknown candidate")
    if op in {"promote", "keep"}:  # the owner's keep promotes a held candidate and teaches LAYA
        result = promote(service, candidate, by="owner")
        teach(service, candidate, "keep")
        return {"candidate": result}
    if op == "watch":
        return {"candidate": watch(service, candidate)}
    if op == "publish":  # the owner's one click; the loop itself never publishes
        return {"candidate": publish(service, candidate)}
    if op == "rollback":
        result = rollback(service, candidate, str(body.get("reason") or "Rolled back by the owner"), by="owner")
        teach(service, candidate, "rollback")
        return {"candidate": result}
    if op == "hold":
        if candidate["state"] not in {"proposed", "built", "kept", "held", "failed"}:
            raise ValueError("Hold applies before promotion; a promoted candidate is rolled back instead" if candidate["state"] in {"promoted", "watched"}
                             else "The candidate is " + candidate["state"] + "; stop its task before holding it")
        teach(service, candidate, "hold")
        return {"candidate": _save(root, candidate, "held", ("held", {"by": "owner"}), reason="Held by the owner")}
    if op == "decline":  # the owner's Don't keep: it never goes live, LAYA learns hold, its worktree and suggestion go
        if candidate["state"] not in {"proposed", "built", "kept", "held", "failed"}:
            raise ValueError("A promoted change is rolled back instead" if candidate["state"] in {"promoted", "watched"}
                             else "Already decided: " + candidate["state"].replace("_", " ") if candidate["state"] in {"rolled_back", "declined"}
                             else "The candidate's task is still running; stop it first")
        task = service.get(candidate.get("taskId") or "")
        if task and task["status"] == "running":
            raise ValueError("The candidate's task is still running; stop it first")
        teach(service, candidate, "decline")
        try:
            cleared = discard(root, candidate)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            cleared = {"removed": False, "reason": str(exc)[:300]}
        if candidate.get("suggestionId"):
            from . import neyvia_suggest as s
            try:
                s.dismiss(root, candidate["suggestionId"])
            except ValueError:
                pass  # already started, dismissed or gone
        return {"candidate": _save(root, candidate, "declined", ("declined", {"by": "owner", "discard": cleared}), reason="Not kept: you said no",
                                   declinedAt=now(), isolation={**(candidate.get("isolation") or {}), "discarded": cleared.get("removed")}), "discard": cleared}
    if op == "discard":  # the owner drops a candidate's worktree once its patch is promoted, rolled back or not wanted
        task = service.get(candidate.get("taskId") or "")
        if candidate["state"] in {"building"} or (task and task["status"] == "running"):
            raise ValueError("The candidate's task is still running; stop it first")
        result = discard(root, candidate)
        return {"candidate": _save(root, candidate, None, ("discarded", result), isolation={**(candidate.get("isolation") or {}), "discarded": result["removed"]}), "discard": result}
    raise ValueError("Unknown owner op " + op)


COMMANDS = frozenset({"rsi_loop_command"})


def handle_command(backend, name, args):
    if name not in COMMANDS:
        raise ValueError("Unknown RSI loop command")
    from .nightshift import nightshift_for
    expected = args.get("_expectedStateRoot")
    if expected and Path(expected).resolve() != Path(backend.root).resolve():
        raise ValueError("RSI loop belongs to a different workspace")
    return request(nightshift_for(backend.root, backend), {key: value for key, value in args.items() if key != "_expectedStateRoot"})
