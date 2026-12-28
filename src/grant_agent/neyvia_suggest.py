"""Suggestions: concrete follow-up tasks an agent proposes, kept for the person and for Night Shift.

An agent calls ``neyvia.suggest`` with a title, a full brief someone could start from cold, and why it matters. The
suggestion is stored durably (SQLite beside the other workspace state), no model is called and nothing runs. The chat
shows it as a card: Start (a new chat with the brief), Edit, Dismiss, or Give to Night Shift. Night Shift takes given
suggestions, and auto-eligible ones while a night it was started on keeps going, as its next tasks under its usual
budgets and admission (see ``feed``); each suggestion records the Night Shift task it became.

LAYA keeps the night to the owner's intent: before Night Shift takes an auto-eligible suggestion on its own, LAYA
decides take or hold from the suggestion, the project's sticky intent notes and the originating chat's asks
(``laya_verdict``). Only a confident LAYA "take" lets it through; anything else leaves it open with ``layaHold``.
Owner-given suggestions skip this. LAYA learns from the owner's own Start, Give and Dismiss (``learn_soon``,
``backfill``), and the armed task's prompt carries the intent notes and asks (``task_args``).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import queue as _queue
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from .ui_command_bus import from_before_helpers, now, state_root
from .state_recovery import WholeRecords, database_address, in_order

TITLE_MAX, BRIEF_MAX, WHY_MAX = 160, 20000, 1000
STATUSES = ("open", "given", "taken", "started", "dismissed")
TAKE_MODES = ("off", "given", "auto")
POLICY_DEFAULTS = {"take": "auto", "harness": "neyvia", "permissionMode": "workspace", "model": None, "effort": None}
OWNER_FOR = {"codex": "Codex", "claude-code": "Claude", "neyvia": "Neyvia", "opencode": "OpenCode"}
TASK_PREFIX = "suggest-"
LIST_LIMIT = 200

FIELDS = {
    "title": {"type": "string", "minLength": 1, "maxLength": TITLE_MAX, "description": "Short name of the task (what, not how)."},
    "brief": {"type": "string", "minLength": 1, "maxLength": BRIEF_MAX,
              "description": "The full task brief someone could start from cold: goal, files or area, constraints, what done looks like."},
    "why": {"type": "string", "minLength": 1, "maxLength": WHY_MAX, "description": "Why it is worth doing, in a sentence or two."},
    "project": {"type": "string", "maxLength": 400, "description": "Absolute folder the task belongs in; defaults to this chat's folder when Neyvia knows it."},
    "autoEligible": {"type": "boolean", "description": "true only when Night Shift may take it on its own: reversible, scoped to the folder, no decision or sign-in for the person."},
    "sessionId": {"type": "string", "maxLength": 200, "description": "This chat's id when known."},
    "completionEvidence": {"type": "object", "description":
        "Optional: how Night Shift verifies the task is done when its worker finishes. One of "
        "{type:'contracts', area, contracts:[CL contract ids of that proof area]}; "
        "{type:'file', path (relative to the project), contains?}; "
        "{type:'receipt', path, expect:{tool, ...result fields}} (a saved neyvia tool receipt); "
        "{type:'commit', paths:[files the commit must change]}; "
        "{type:'result', condition (a CL goal over read-only neyvia tools), contains?}. "
        "Without it, LAYA reads the worker's report against the brief and holds anything unclear for the person."},
}
COMPLETION_TYPES = ("contracts", "file", "receipt", "commit", "result")
COMPLETION_KEYS = {"contracts": {"type", "area", "contracts"}, "file": {"type", "path", "contains", "sha256"},
                   "receipt": {"type", "path", "expect"}, "commit": {"type", "paths"}, "result": {"type", "condition", "contains"}}
DEFINITIONS = [
    ("suggest", "Propose a concrete follow-up task you noticed but are not doing now (a bug elsewhere, a cleanup, a missing check). "
                "The person sees a card in this chat and can start it as a new chat, edit, dismiss, or hand it over to work on its own (while the owner is away, a waiting question is decided on the safe path with an evaluator's OK). "
                "Write the brief so another agent could do it without this conversation; when you know how done can be checked "
                "(contracts, an output file or receipt, a commit, or a CL condition over read tools), give it as completionEvidence "
                "so Night Shift can verify the work itself. Stored only; no model call, nothing runs.",
     FIELDS, ["title", "brief", "why"]),
]

_lock = threading.RLock()
_ready: set[str] = set()


# ---------------------------------------------------------------- the store

def store_path(root) -> Path:
    return state_root(Path(root)) / ".agent_control" / "suggestions.sqlite3"


@in_order(lambda root: (store_path(root), root), "The list of suggested tasks was damaged. What could still be read is kept.",
          after=lambda root: _ready.discard(str(store_path(root))), fill=WholeRecords(suggestions="body"))
@contextmanager
def _connect(root):
    path = store_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        if str(path) not in _ready:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS suggestions (
                    id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, status TEXT NOT NULL, project TEXT,
                    session TEXT, created TEXT NOT NULL, updated TEXT NOT NULL, body TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS suggestions_fingerprint ON suggestions(fingerprint);
                CREATE INDEX IF NOT EXISTS suggestions_status ON suggestions(status);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            _ready.add(str(path))
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _row(row) -> dict:
    return {**json.loads(row["body"]), "id": row["id"], "status": row["status"], "project": row["project"],
            "sessionId": row["session"], "createdAt": row["created"], "updatedAt": row["updated"]}


def _text(args, key, limit, *, required=True):
    value = args.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        if required:
            raise ValueError(f"{key} is required: {FIELDS[key]['description']}")
        return None
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f"{key} is limited to {limit} characters")
    return value


def _project(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > 400:
        raise ValueError("project must be a folder path under 400 characters")
    path = Path(os.path.expandvars(value.strip())).expanduser()
    if not path.is_absolute():
        raise ValueError("project must be an absolute folder path")
    if not path.is_dir():
        raise ValueError("project must be an existing folder")
    return str(path.resolve())


def _relative(value, what) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 400:
        raise ValueError(what + " must be a path relative to the project folder")
    path = value.strip().replace("\\", "/")
    if Path(path).is_absolute() or path.startswith("/") or ".." in path.split("/") or re.match(r"^[A-Za-z]:", path):
        raise ValueError(what + " must stay inside the project folder (relative, no ..)")
    return path


def _condition_reads(condition) -> list[str]:
    """The observer tools a CL goal calls; each must be a read-only neyvia tool (the completion verifier only reads)."""
    import ast
    try:
        tree = ast.parse(condition, mode="eval")
    except SyntaxError as exc:
        raise ValueError("completionEvidence.condition is not a CL goal expression: " + str(exc.msg)) from None
    from .cl.goals import qname
    names = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in {"startswith", "endswith", "lower", "strip", "count"} and not isinstance(node.func.value, ast.Name):
            continue
        try:
            name = qname(node.func)
        except ValueError:
            raise ValueError("completionEvidence.condition calls something that is not a named observer tool") from None
        if name not in {"len", "base", "count", "matches"}:
            names.append(name if name.startswith("neyvia.") else "neyvia." + name)
    return list(dict.fromkeys(names))


def completion(value, project=None, root=None) -> dict | None:
    """Validate a proposing agent's completion contract; the Night Shift task carries it as ``completionEvidence``."""
    if value in (None, {}):
        return None
    if not isinstance(value, dict) or value.get("type") not in COMPLETION_TYPES:
        raise ValueError("completionEvidence.type is one of " + ", ".join(COMPLETION_TYPES))
    kind = value["type"]
    unknown = set(value) - COMPLETION_KEYS[kind]
    if unknown:
        raise ValueError(f"completionEvidence of type {kind} takes " + ", ".join(sorted(COMPLETION_KEYS[kind])) + "; not " + ", ".join(sorted(unknown)))
    if kind == "contracts":
        from .nightshift_contracts import checkout_for, validate
        return validate(value, checkout_for(project) if project else None)  # the area and every id must exist in that checkout
    out = {"type": kind}
    if kind in {"file", "receipt"}:
        out["path"] = _relative(value.get("path"), "completionEvidence.path")
    if "contains" in value:
        if not isinstance(value["contains"], str) or not value["contains"].strip() or len(value["contains"]) > 2000:
            raise ValueError("completionEvidence.contains is non-empty text of at most 2000 characters")
        out["contains"] = value["contains"]
    if kind == "file" and "sha256" in value:
        if not isinstance(value["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["sha256"]):
            raise ValueError("completionEvidence.sha256 is 64 lowercase hex characters")
        out["sha256"] = value["sha256"]
    if kind == "receipt":
        expect = value.get("expect")
        if not isinstance(expect, dict) or not isinstance(expect.get("tool"), str) or not expect["tool"].startswith("neyvia.") or len(json.dumps(expect)) > 2000:
            raise ValueError("completionEvidence.expect names the neyvia tool whose saved receipt proves the work (expect.tool)")
        out["expect"] = expect
    if kind == "commit":
        paths = value.get("paths")
        if not isinstance(paths, list) or not 1 <= len(paths) <= 40:
            raise ValueError("completionEvidence.paths lists 1-40 files the commit must change")
        out["paths"] = list(dict.fromkeys(_relative(path, "completionEvidence.paths[]") for path in paths))
    if kind == "result":
        condition = value.get("condition")
        if not isinstance(condition, str) or not condition.strip() or len(condition) > 12000:
            raise ValueError("completionEvidence.condition is a CL goal over read-only neyvia tools")
        reads = _condition_reads(condition)
        if not reads:
            raise ValueError("completionEvidence.condition must observe something through a read-only neyvia tool")
        classes = _mutability()
        for name in reads:
            if name not in classes:
                raise ValueError("completionEvidence.condition calls an unknown tool: " + name)
            if classes[name] != "read":
                raise ValueError(f"completionEvidence.condition may only call read-only tools; {name} is {classes[name]}")
        out["condition"] = condition.strip()
    return out


_classes: dict = {}
_classes_lock = threading.Lock()


def _mutability() -> dict:
    """neyvia tool name -> mutability class, from the same specs the registry serves (built once per process: building
    them takes tens of seconds while module_plugins re-reads every manifest per mod tool)."""
    with _classes_lock:
        if not _classes:
            from types import SimpleNamespace
            from .neyvia_workspace_tools import tool_specs
            _classes.update({spec.name: spec.mutability_class for spec in tool_specs(lambda **fields: SimpleNamespace(**fields), None)})
        return _classes


def _fingerprint(session, title, brief) -> str:
    return hashlib.sha256("\0".join((session or "", title, brief)).encode("utf-8")).hexdigest()


def propose(root, args, *, source="agent") -> dict:
    """neyvia.suggest: validate and store one suggestion. A retried identical call returns the saved one."""
    if not isinstance(args, dict):
        raise ValueError("Arguments must be an object")
    unknown = set(args) - set(FIELDS)
    if unknown:
        raise ValueError("Unknown suggestion field: " + ", ".join(sorted(unknown)))
    title, brief, why = _text(args, "title", TITLE_MAX), _text(args, "brief", BRIEF_MAX), _text(args, "why", WHY_MAX)
    auto = args.get("autoEligible", False)
    if not isinstance(auto, bool):
        raise ValueError("autoEligible must be true or false")
    session = args.get("sessionId") or None
    if session is not None and (not isinstance(session, str) or len(session) > 200):
        raise ValueError("sessionId must contain at most 200 characters")
    project = _project(args.get("project"))
    evidence = completion(args.get("completionEvidence"), project, root)
    fingerprint = _fingerprint(session, title, brief)
    with _lock, _connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT * FROM suggestions WHERE fingerprint=? ORDER BY created LIMIT 1", (fingerprint,)).fetchone()
        if existing is not None:
            row = _row(existing)
            return {"ok": True, "suggestionId": row["id"], "suggestion": row, "replayed": True, "providerCalls": 0}
        identity = "sug-" + uuid.uuid4().hex[:12]
        at = now()
        body = {"title": title, "brief": brief, "why": why, "autoEligible": auto, "source": str(source)[:80],
                "original": {"title": title, "brief": brief}, "edited": False, "completionEvidence": evidence}
        db.execute("INSERT INTO suggestions VALUES(?,?,?,?,?,?,?,?)",
                   (identity, fingerprint, "open", project, session, at, at, json.dumps(body, ensure_ascii=False)))
        row = _row(db.execute("SELECT * FROM suggestions WHERE id=?", (identity,)).fetchone())
    from .proofs_suggest import check_proposed
    check_proposed(args, row)
    # The id comes first so a card can find it even in a shortened transcript of this result.
    return {"ok": True, "suggestionId": identity, "suggestion": row, "providerCalls": 0}


def get(root, identity) -> dict | None:
    with _connect(root) as db:
        row = db.execute("SELECT * FROM suggestions WHERE id=?", (str(identity or ""),)).fetchone()
    return _row(row) if row else None


def suggestions(root, *, ids=None, statuses=None, project=None, limit=LIST_LIMIT) -> list[dict]:
    clauses, params = [], []
    if ids is not None:
        ids = [str(value) for value in ids][:LIST_LIMIT]
        if not ids:
            return []
        clauses.append("id IN (%s)" % ",".join("?" * len(ids)))
        params += ids
    if statuses:
        clauses.append("status IN (%s)" % ",".join("?" * len(statuses)))
        params += list(statuses)
    if project:
        clauses.append("project=?")
        params.append(_project(project))
    query = "SELECT * FROM suggestions" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY created DESC LIMIT ?"
    with _connect(root) as db:
        rows = db.execute(query, (*params, max(1, min(int(limit), LIST_LIMIT)))).fetchall()
    return [_row(row) for row in rows]


def _change(root, identity, allowed, mutate, *, expected=None) -> dict:
    """Apply one state change under a write lock; allowed is the set of statuses it may start from."""
    with _lock, _connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM suggestions WHERE id=?", (str(identity or ""),)).fetchone()
        if row is None:
            raise ValueError("Unknown suggestion")
        if expected is not None and row["updated"] != expected:
            raise ValueError("This suggestion changed meanwhile; reload it and try again")
        current = _row(row)
        if current["status"] not in allowed:
            raise ValueError(f"This suggestion is {current['status']} and can't be changed that way")
        status, body, project = mutate(current)
        body = {key: value for key, value in body.items() if key not in {"id", "status", "project", "sessionId", "createdAt", "updatedAt"}}
        db.execute("UPDATE suggestions SET status=?,project=?,updated=?,body=? WHERE id=?",
                   (status, project, now(), json.dumps(body, ensure_ascii=False), row["id"]))
        return _row(db.execute("SELECT * FROM suggestions WHERE id=?", (row["id"],)).fetchone())


def edit(root, identity, patch, expected=None) -> dict:
    if not isinstance(patch, dict) or not patch or set(patch) - {"title", "brief", "why", "project", "autoEligible", "completionEvidence"}:
        raise ValueError("Edit title, brief, why, project, autoEligible or completionEvidence")
    values = {key: _text(patch, key, limit) for key, limit in (("title", TITLE_MAX), ("brief", BRIEF_MAX), ("why", WHY_MAX)) if key in patch}
    if "autoEligible" in patch and not isinstance(patch["autoEligible"], bool):
        raise ValueError("autoEligible must be true or false")
    project = _project(patch["project"]) if "project" in patch else None
    if "completionEvidence" in patch:  # validated against the folder the suggestion will have after this edit
        values["completionEvidence"] = completion(patch["completionEvidence"], project if "project" in patch else (get(root, identity) or {}).get("project"), root)

    def mutate(row):
        body = {**row, **values, "edited": True, "nightShiftError": None, "layaHold": None}  # an edit is asked again
        if "autoEligible" in patch:
            body["autoEligible"] = patch["autoEligible"]
        return row["status"], body, project if "project" in patch else row["project"]
    return _change(root, identity, {"open", "given", "dismissed"}, mutate, expected=expected)


def _night_options(value):
    if value in (None, {}):
        return {}
    if not isinstance(value, dict) or set(value) - {"harness", "permissionMode", "model", "effort", "mode"}:
        raise ValueError("Hand-off options are harness, permissionMode, model, effort and mode")
    if value.get("mode", "autonomous") not in {"autonomous", "night"}:
        raise ValueError("mode must be autonomous or night")
    if value.get("harness") is not None and value["harness"] not in OWNER_FOR:
        raise ValueError("Unknown harness")
    return {key: item for key, item in value.items() if item not in (None, "")}


def give(root, identity, options=None) -> dict:
    options = _night_options(options)
    return _change(root, identity, {"open", "dismissed", "given"},
                   lambda row: ("given", {**row, "nightShift": options, "givenAt": now(), "nightShiftError": None}, row["project"]))


def ungive(root, identity) -> dict:
    return _change(root, identity, {"given"}, lambda row: ("open", {**row, "givenAt": None}, row["project"]))


def dismiss(root, identity) -> dict:
    return _change(root, identity, {"open", "given"}, lambda row: ("dismissed", {**row, "dismissedAt": now()}, row["project"]))


def restore(root, identity) -> dict:
    return _change(root, identity, {"dismissed"}, lambda row: ("open", {**row, "dismissedAt": None}, row["project"]))


def started(root, identity, chat=None) -> dict:
    chat = str(chat or "")[:200] or None
    return _change(root, identity, {"open", "given"}, lambda row: ("started", {**row, "chatId": chat, "startedAt": now()}, row["project"]))


def policy(root) -> dict:
    with _connect(root) as db:
        row = db.execute("SELECT value FROM meta WHERE key='policy'").fetchone()
    saved = json.loads(row["value"]) if row else {}
    if "take" not in saved and from_before_helpers(root):
        saved = {"take": "given", **saved}  # in v0.2.2 Night Shift ran only what the person started
    return {**POLICY_DEFAULTS, **saved}


def set_policy(root, patch) -> dict:
    if not isinstance(patch, dict) or not patch or set(patch) - set(POLICY_DEFAULTS):
        raise ValueError("Set take, harness, permissionMode, model or effort")
    value = {**policy(root), **patch}
    if value["take"] not in TAKE_MODES:
        raise ValueError("take is off, given or auto")
    if value["harness"] not in OWNER_FOR:
        raise ValueError("Unknown harness")
    from .neyvia_workspace_tools import harness_mode
    harness_mode(value["harness"], value["permissionMode"])
    for key in ("model", "effort"):
        if value[key] is not None and (not isinstance(value[key], str) or len(value[key]) > 80):
            raise ValueError(key + " must be a short name or null")
    with _lock, _connect(root) as db:
        db.execute("INSERT OR REPLACE INTO meta VALUES('policy',?)", (json.dumps(value),))
    return value


# ---------------------------------------------------------------- Night Shift feeding on suggestions

def task_id(suggestion_id: str) -> str:
    return TASK_PREFIX + suggestion_id.removeprefix("sug-")


def _chosen(suggestion, rules) -> dict:
    return {**{key: rules.get(key) for key in ("harness", "permissionMode", "model", "effort")}, **(suggestion.get("nightShift") or {})}


INTENT_HEADING = "The owner's lasting intent for this project. Keep to it; do not water it down or swap in an easier version:"
ASKS_HEADING = "What the owner asked for in the chat this came from:"
DONE_HEADING = "How done is checked: when you finish, Neyvia verifies this itself, and nothing else counts:"
NO_CONTRACT_NOTE = ("How done is checked: this task has no completion contract. When you finish, end with a plain report of "
                    "what you did, which files you changed and anything you left undone; LAYA reads that report against this "
                    "brief and holds anything unclear for the owner.")


def completion_text(evidence) -> str:
    """The completion contract in words, for the worker's prompt."""
    kind = evidence["type"]
    if kind == "contracts":
        return (f"the CL contracts {', '.join(evidence['contracts'])} of proof area {evidence['area']} must pass "
                f"(scripts/verify_proofs.py --area-worker {evidence['area']} with NEYVIA_GATE_CONTRACTS naming them).")
    if kind == "file":
        return f"the file {evidence['path']} must be written or changed by your work" + (f" and contain: {evidence['contains']}" if evidence.get("contains") else "") + "."
    if kind == "receipt":
        return f"the saved receipt {evidence['path']} of a successful {evidence['expect']['tool']} call made during your run."
    if kind == "commit":
        return "a new commit that changes " + ", ".join(evidence["paths"]) + "."
    return ("this read-only check must hold afterwards: " + evidence["condition"]
            + (f"; and your final report must contain: {evidence['contains']}" if evidence.get("contains") else "") + ".")


def task_args(suggestion, rules, intent=None) -> dict:
    """The Night Shift task a suggestion becomes: its brief as the stored prompt, in its folder, on the chosen harness.

    ``intent`` (``owner_intent``) travels with the work: the project's sticky intent notes and the originating chat's
    asks are appended, marked as the owner's, so an overnight worker keeps to them. The proposing agent's completion
    contract becomes the task's ``completionEvidence`` and is stated in the prompt; without one the prompt asks for
    the plain report LAYA pre-sorts (nightshift_review)."""
    chosen = _chosen(suggestion, rules)
    harness = chosen["harness"] or "neyvia"
    prompt = (suggestion["brief"].rstrip() + "\n\n---\nThis task came from a suggestion in Neyvia (" + suggestion["id"] + ")."
              + (" Why it matters: " + suggestion["why"] if suggestion.get("why") else ""))
    intent = intent or {}
    if intent.get("notes"):
        prompt += "\n\n" + INTENT_HEADING + "\n" + "\n".join("- " + note for note in intent["notes"])
    if intent.get("asks"):
        prompt += "\n\n" + ASKS_HEADING + "\n" + "\n".join("- " + ask for ask in intent["asks"])
    evidence = suggestion.get("completionEvidence") or None
    prompt += "\n\n" + (DONE_HEADING + " " + completion_text(evidence) if evidence else NO_CONTRACT_NOTE)
    return {"id": task_id(suggestion["id"]), "title": suggestion["title"], "prompt": prompt, "folder": suggestion["project"],
            # Night Shift is no longer a separate mode (waiting_agents, 19 Nov): a hand-off works on its own.
            "mode": (suggestion.get("nightShift") or {}).get("mode", "autonomous"),
            "owner": OWNER_FOR[harness], "harness": harness, "permissionMode": chosen.get("permissionMode") or "read-only",
            "model": chosen.get("model"), "effort": chosen.get("effort"), "completionEvidence": evidence}


# ---------------------------------------------------------------- the owner's intent, and LAYA's verdict on it

LAYA_TASK = "nightshift-suggestion"
LAYA_DOMAIN = "triage:" + LAYA_TASK  # the domain triage queries, so the owner's labels answer it directly
LAYA_OPTIONS = ["take", "hold"]
LAYA_QUESTION = ("Night Shift may take this suggested task on its own tonight. Take it only if it clearly serves what the "
                 "owner asked for and keeps to the owner's lasting intent for this project; otherwise hold it for the owner.")
HOLD_LABEL = {"held": "held by LAYA", "unsure": "LAYA unsure", "unavailable": "LAYA unavailable"}
HOLD_RETRY_SECONDS = 1800  # an unsure or unavailable verdict is asked again later; a LAYA hold waits for the owner or an edit
LAYA_ASKS_PER_PASS = 3     # bounded work under the dispatcher's lock
LAYA_TIMEOUT_S = 8  # a real CPU triage takes ~6 s (Phase 0 measured 6.2 s); 2 s made every verdict "unavailable"
_AREA = re.compile(r"(?:(?<![\w.-])(?<![\w.-][\\/])(?:[\w.-]+[\\/])+)?(?<![\w-])[\w-]+\.(?:py|jsx?|tsx?|mjs|css|json|md|cl|rs|toml|ya?ml|html|ps1|sh|cs|cpp|h|go|java|sql)\b")


def _memory_root(service) -> Path:
    return Path(getattr(getattr(service, "backend", None), "root", None) or service.root).resolve()


def intent_notes(service, project) -> list[str]:
    """The project's sticky intent notes (cue memory kind intent, active, unexpired), oldest first.

    Night Shift belongs to the PC owner, so only the owner's notes count when the backend names one."""
    if not project:
        return []
    path = _memory_root(service) / ".agent_control" / "private_memory" / "store.sqlite3"
    if not path.is_file():
        return []
    from .cue_memory import fingerprint
    scope = fingerprint(str(Path(project).resolve()).casefold())[:24]
    owner = str(getattr(getattr(service, "backend", None), "username", "") or "").casefold()
    try:
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
            rows = db.execute("SELECT owner,data FROM memories WHERE project=? AND status='active'", (scope,)).fetchall()
    except sqlite3.Error:
        return []
    at, notes = now(), []
    for row_owner, raw in rows:
        data = json.loads(raw)
        if data.get("kind") != "intent" or (owner and row_owner != owner) or (data.get("expiresAt") and data["expiresAt"] <= at):
            continue
        text = str(data.get("content") or "").strip()
        if text:
            notes.append((str(data.get("createdAt") or ""), text[:400]))
    return [text for _, text in sorted(notes)][:8]


def chat_asks(service, session) -> list[str]:
    """The originating chat's checklist asks (its published plan), in order."""
    if not session:
        return []
    try:
        plan = service.bus.get("plan:" + str(session)) or {}
        items = plan.get("items") or []
        if not items:
            from .claude_code_mods import RUNS
            items = ((service.bus.get(RUNS, {}) or {}).get(str(session)) or {}).get("checklist") or []
    except Exception:  # noqa: BLE001 - a missing plan never stops Night Shift
        return []
    asks = [str(item.get("text") or item.get("step") or "").strip()[:300] for item in items if isinstance(item, dict)]
    return [ask for ask in asks if ask][:12]


def owner_intent(service, suggestion) -> dict:
    try:
        return {"notes": intent_notes(service, suggestion.get("project")), "asks": chat_asks(service, suggestion.get("sessionId"))}
    except Exception as exc:  # noqa: BLE001
        logging.getLogger(__name__).warning("Owner intent unreadable for %s: %s", suggestion.get("id"), exc)
        return {"notes": [], "asks": []}


def _capped(values, total):
    kept, used = [], 0
    for value in values:
        if used + len(value) > total:
            break
        kept.append(value)
        used += len(value)
    return kept


def laya_observation(service, suggestion, rules, intent=None) -> dict:
    """What LAYA sees, the same shape triage builds ({question, context, options}), so the owner's labels answer it."""
    intent = intent if intent is not None else owner_intent(service, suggestion)
    brief = suggestion.get("brief") or ""
    item = {"title": suggestion.get("title") or "", "why": (suggestion.get("why") or "")[:400], "brief": brief[:1500],
            "project": suggestion.get("project") or "", "permissionMode": _chosen(suggestion, rules).get("permissionMode") or "read-only",
            "areas": list(dict.fromkeys(_AREA.findall(brief)))[:12]}
    context = {"suggestion": item, "intentNotes": _capped(intent.get("notes") or [], 1600), "asks": _capped(intent.get("asks") or [], 1200)}
    observation = {"question": LAYA_QUESTION, "context": context, "options": list(LAYA_OPTIONS)}
    while len(json.dumps(observation, ensure_ascii=False)) > 7600 and len(item["brief"]) > 200:
        item["brief"] = item["brief"][:len(item["brief"]) // 2]  # LAYA's encoder reads at most 8192 characters
    return observation


def laya_verdict(service, suggestion, rules, intent=None) -> dict:
    """LAYA decides take or hold. Only a confident LAYA "take" (route laya) takes; escalate and unavailable hold."""
    observation = laya_observation(service, suggestion, rules, intent)
    try:
        from . import laya_service
        answer = laya_service.triage(service.root, LAYA_TASK, LAYA_QUESTION, LAYA_OPTIONS, context=observation["context"],
                                     path="nightshift.suggestions", timeout_s=LAYA_TIMEOUT_S)
    except Exception as exc:  # noqa: BLE001 - LAYA never stops the loop; it just doesn't approve
        answer = {"route": "unavailable", "decision": None, "confidence": None, "reason": type(exc).__name__}
    route, decision = answer.get("route"), answer.get("decision")
    why = ("take" if route == "laya" and decision == "take" else "held" if route == "laya"
           else "unsure" if route == "escalate" else "unavailable")
    confidence = answer.get("confidence")
    return {"decision": "take" if why == "take" else "hold", "why": why, "route": route,
            "confidence": round(float(confidence), 4) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None,
            "at": now()}


def _hold(root, suggestion, verdict):
    hold = {"why": verdict["why"], "label": HOLD_LABEL[verdict["why"]], "route": verdict["route"],
            "confidence": verdict["confidence"], "at": verdict["at"]}
    try:
        _change(root, suggestion["id"], {"open"}, lambda row: ("open", {**row, "layaHold": hold}, row["project"]))
    except ValueError:
        pass  # the owner acted on it meanwhile


def _held(suggestion) -> bool:
    """A LAYA hold waits for the owner (or an edit); unsure and unavailable are asked again after a while."""
    hold = suggestion.get("layaHold")
    if not hold:
        return False
    if hold.get("why") == "held":
        return True
    try:
        age = time.time() - datetime.fromisoformat(str(hold.get("at")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False
    return age < HOLD_RETRY_SECONDS


# ---------------------------------------------------------------- LAYA learns from the owner's own decisions

LABEL_FOR = {"started": "take", "given": "take", "dismissed": "hold"}
_teach_jobs: "_queue.Queue" = _queue.Queue()
_teacher: list = [None]
_backfilled: set[str] = set()


def _teach_worker():
    while True:
        job = _teach_jobs.get()
        try:
            job()
        except Exception as exc:  # noqa: BLE001 - learning is best effort; the owner's action already happened
            logging.getLogger(__name__).warning("LAYA could not learn from a suggestion decision: %s", exc)
        finally:
            _teach_jobs.task_done()


def _later(job):
    with _lock:
        if _teacher[0] is None or not _teacher[0].is_alive():
            _teacher[0] = threading.Thread(target=_teach_worker, name="suggest-laya-learn", daemon=True)
            _teacher[0].start()
    _teach_jobs.put(job)


def settle(timeout=30.0) -> bool:
    """Wait for queued learning to finish (the self-check uses this); True when nothing is left."""
    deadline = time.monotonic() + timeout
    while _teach_jobs.unfinished_tasks and time.monotonic() < deadline:
        time.sleep(0.02)
    return not _teach_jobs.unfinished_tasks


def _instant_ready(limit=600.0) -> bool:
    from .laya_host import instant_ready
    deadline = time.monotonic() + limit
    while not instant_ready():  # never load LAYA's encoders before the host has warmed them
        if time.monotonic() > deadline:
            return False
        time.sleep(5)
    return True


def teach(service, suggestion, how) -> dict:
    """Teach LAYA one owner decision: Start and Give mean take, Dismiss means hold. The newest decision on a
    suggestion replaces an earlier one (same provenance)."""
    from .laya_instant import store
    observation = laya_observation(service, suggestion, policy(service.root))
    return store(str(Path(service.root).resolve())).learn(
        LAYA_DOMAIN, observation, LABEL_FOR[how], "suggestion-owner:" + suggestion["id"],
        evidence={"suggestionId": suggestion["id"], "ownerAction": how})


def learn_soon(service, suggestion, how):
    """Queue the lesson; the owner's request never waits for LAYA."""
    if how not in LABEL_FOR or not isinstance(suggestion, dict) or not suggestion.get("id"):
        return
    def job():
        if _instant_ready():
            teach(service, suggestion, how)
    _later(job)


def backfill(service) -> dict:
    """Once per store: teach LAYA the owner's past decisions already in the suggestion history."""
    root = service.root
    with _connect(root) as db:
        if db.execute("SELECT 1 FROM meta WHERE key='laya-backfill'").fetchone():
            return {"skipped": True}
    taught = []
    for row in suggestions(root, statuses=("started", "given", "taken", "dismissed")):
        how = "given" if row["status"] == "taken" and row.get("takenBy") == "given" else row["status"]
        if how not in LABEL_FOR:
            continue  # taken on its own: not the owner's decision
        result = teach(service, row, how)
        taught.append({"id": row["id"], "label": LABEL_FOR[how], "learned": bool(result.get("learned"))})
    with _lock, _connect(root) as db:
        db.execute("INSERT OR REPLACE INTO meta VALUES('laya-backfill',?)", (json.dumps({"at": now(), "taught": len(taught)}),))
    return {"skipped": False, "taught": taught}


def _backfill_soon(service):
    key = str(Path(service.root).resolve())
    with _lock:
        if key in _backfilled:
            return
        _backfilled.add(key)
    def job():
        if _instant_ready():
            backfill(service)
    _later(job)


def night_is_live(service) -> bool:
    """A night keeps going once something ran in it: auto-eligible work only continues a night, never starts one."""
    from .nightshift_ledger import period
    current = period(service)["nightId"]
    with service.connect() as db:
        rows = db.execute("SELECT t.body FROM attempts a JOIN tasks t ON t.id=a.task WHERE a.night_id=?", (current,)).fetchall()
        return any(json.loads(row[0]).get("mode") != "autonomous" for row in rows)


def _mark(root, suggestion, task, how, laya=None):
    """Refused (ValueError) when the person dismissed, started or edited the suggestion since it was read."""
    def mutate(row):
        return "taken", {**row, "taskId": task, "takenAt": now(), "takenBy": how, "nightShiftError": None, "layaHold": None,
                         **({"laya": laya} if laya else {})}, row["project"]
    return _change(root, suggestion["id"], {"open", "given"}, mutate, expected=suggestion["updatedAt"])


def _note(root, suggestion, message):
    try:
        _change(root, suggestion["id"], {"open", "given"},
                lambda row: (row["status"], {**row, "nightShiftError": str(message)[:300]}, row["project"]))
    except ValueError:
        pass


HELD = "held"  # _convert's answer when LAYA did not approve an auto pick


def _convert(service, suggestion, rules, how, *, running):
    """Create the suggestion's task (idempotent by task id), mark the suggestion as taken and only then arm the task: the
    person may dismiss, start or edit it while LAYA is asked, and then nothing of the old request may run.

    An auto pick also needs LAYA's take; without it the suggestion stays open with layaHold and HELD is returned."""
    identity = task_id(suggestion["id"])
    verdict = refused = None
    created = service.get(identity) is None
    if created:
        if not suggestion.get("project"):
            _note(service.root, suggestion, "Choose a project folder first")
            return None
        try:
            intent = owner_intent(service, suggestion)
            args = task_args(suggestion, rules, intent)
            prepared = service.prepare(args)
            if how == "auto":
                if service.resources.wait_reason(prepared, running):
                    return None  # within budgets: an auto pick waits for room instead of queueing behind a hold
                verdict = laya_verdict(service, suggestion, rules, intent)  # asked only once there is room to run it
                if verdict["decision"] != "take":
                    _hold(service.root, suggestion, verdict)
                    return HELD
            service.create(args)
        except (ValueError, KeyError) as exc:
            _note(service.root, suggestion, exc)  # stays where it is, with the reason on its card
            return None
    elif how == "auto":  # its task exists but was never marked (an interrupted take): LAYA still decides
        verdict = laya_verdict(service, suggestion, rules)
        if verdict["decision"] != "take":
            _hold(service.root, suggestion, verdict)
            try:
                service.block(identity, "LAYA held this suggestion for you")
            except ValueError:
                pass
            return HELD
    if service.get(identity)["status"] == "waiting":
        try:
            service.start([identity], validate_only=True)  # the same harness, folder and permission checks as Start
        except (ValueError, KeyError) as exc:
            refused = "Suggestion task could not start: " + str(exc)
    try:
        marked = _mark(service.root, suggestion, identity, how, verdict)
    except ValueError:
        if created:
            with service.connect() as db:
                db.execute("DELETE FROM tasks WHERE id=? AND status='waiting' AND armed=0", (identity,))
            service.bus.emit("nightshift.task.removed", {"id": identity})
        elif service.get(identity)["status"] == "waiting":
            service.block(identity, "Its suggestion was changed, dismissed or started meanwhile")
        return None
    if refused:
        service.block(identity, refused)  # visible on the board, still linked
    else:
        with service.connect() as db:
            db.execute("UPDATE tasks SET armed=1 WHERE id=? AND status='waiting'", (identity,))
    from .proofs_suggest import check_taken
    check_taken(suggestion, marked, service.get(identity), how)
    return marked


def feed(service) -> list[dict]:
    """Night Shift's next tasks from suggestions. Called by its dispatcher under its lock, before it admits work.

    Given suggestions (the owner pressed Give to Night Shift) become armed tasks at once and wait under the usual
    admission; the owner already approved them, so LAYA is not asked. Auto-eligible ones are taken one at a time,
    only while the night is live, nothing else is queued, the resource policy would admit the task now and LAYA
    approves it against the owner's intent. One LAYA did not approve stays open with the reason and the next is
    considered. Returns the suggestions taken.
    """
    _backfill_soon(service)
    rules = policy(service.root)
    if rules["take"] == "off" or service.resources.policy().get("paused"):
        return []
    tasks = service.tasks()
    running = [task for task in tasks if task["status"] == "running"]
    taken = []
    for suggestion in reversed(suggestions(service.root, statuses=("given",))):
        if suggestion.get("nightShiftError"):
            continue  # an edit or a new Give clears the reason and retries
        marked = _convert(service, suggestion, rules, "given", running=running)
        if marked:
            taken.append(marked)
    if rules["take"] != "auto" or taken:
        return taken
    queued = [task for task in service.tasks() if task["status"] == "waiting" and task["armed"] and task["owner"] != "Owner"]
    if queued or not night_is_live(service):
        return taken
    asked = 0
    for suggestion in reversed(suggestions(service.root, statuses=("open",))):
        if not suggestion.get("autoEligible") or suggestion.get("nightShiftError") or not suggestion.get("project") or _held(suggestion):
            continue
        if suggestion.get("source") == "rsi":
            continue  # the self-improvement loop builds its own candidates in isolation; never as a plain task on the folder
        if asked >= LAYA_ASKS_PER_PASS:
            break
        marked = _convert(service, suggestion, rules, "auto", running=running)
        if marked == HELD:
            asked += 1
            continue  # LAYA kept it for the owner: consider the next one
        if marked:
            taken.append(marked)
        break  # one at a time: the next is considered when this one leaves the queue
    return taken


def queue(service) -> dict:
    """What the Night Shift pane shows: suggestions waiting for it, the ones it took (with their task state), the policy."""
    rows = suggestions(service.root, statuses=("given", "open", "taken"))
    tasks = {task["id"]: task for task in service.tasks()}
    def view(row):
        task = tasks.get(row.get("taskId") or "")
        return {**row, "task": {key: task.get(key) for key in ("id", "status", "reason", "runId", "armed")} if task else None}
    return {"given": [view(row) for row in rows if row["status"] == "given"],
            "auto": [view(row) for row in rows if row["status"] == "open" and row.get("autoEligible")],
            "taken": [view(row) for row in rows if row["status"] == "taken"][:30],
            "policy": policy(service.root), "nightLive": night_is_live(service)}


# ---------------------------------------------------------------- entry points

def call(service, name, args):
    """The model tool. Stores only: no provider call, no approval, nothing runs."""
    if name != "suggest":
        raise ValueError("Unknown suggestion tool")
    return propose(service.bus.root, args, source="agent")


def request(service, body):
    """nightshift_suggestions_command / POST /api/nightshift/suggestions: the owner's side (cards and the Night Shift pane)."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "list")
    root = service.root
    if op == "list":
        ids = body.get("ids")
        if ids is not None and (not isinstance(ids, list) or not all(isinstance(value, str) for value in ids)):
            raise ValueError("ids must be a list of suggestion ids")
        if body.get("statuses") is not None and (not isinstance(body["statuses"], list) or set(body["statuses"]) - set(STATUSES)):
            raise ValueError("statuses must be a list of " + ", ".join(STATUSES))
        rows = suggestions(root, ids=ids, statuses=body.get("statuses"), project=body.get("project"), limit=body.get("limit") or LIST_LIMIT)
        tasks = {task["id"]: task for task in service.tasks()} if any(row.get("taskId") for row in rows) else {}
        return {"suggestions": [{**row, "task": {key: tasks[row["taskId"]].get(key) for key in ("id", "status", "reason", "runId", "mode")}
                                 if row.get("taskId") in tasks else None} for row in rows]}
    if op == "queue":
        return queue(service)
    if op == "policy":
        return {"policy": set_policy(root, body.get("patch") or {}) if body.get("patch") else policy(root)}
    identity = body.get("id")
    if op == "edit":
        result = edit(root, identity, body.get("patch"), body.get("expectedUpdatedAt"))
    elif op == "give":
        result = give(root, identity, body.get("nightShift"))
        learn_soon(service, result, "given")
        service.dispatch()  # Night Shift takes it now, or says why it waits
        result = get(root, identity)
    elif op == "ungive":
        result = ungive(root, identity)
    elif op == "dismiss":
        result = dismiss(root, identity)
        learn_soon(service, result, "dismissed")
    elif op == "restore":
        result = restore(root, identity)
    elif op == "started":
        result = started(root, identity, body.get("chatId"))
        learn_soon(service, result, "started")
    else:
        raise ValueError("Use op list, queue, policy, edit, give, ungive, dismiss, restore or started")
    return {"suggestion": result}
