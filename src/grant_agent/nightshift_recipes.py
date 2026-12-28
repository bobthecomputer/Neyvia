"""Recipes: an orchestration that really succeeded, saved and rerun in one click on another project.

A recipe is saved from an in-chat plan (chat_work) only when the plan earned it: every worker completed, the merge
desk's checks passed, the owner accepted the change into the project (one commit), and nothing the plan recorded is
still unresolved. Anything else (failed or stopped workers, a rejected or never-accepted desk, failing checks, open
review findings) is refused with the reason, so failed or unkept work is never offered as a recipe.

The recipe keeps the plan's inputs, not its outputs: the goal, the approach line, and each worker's role, kind and
task (its Files / Read only / After / Done when lines). The owner can read and edit them. The old commit and checks
are kept only as where the recipe came from.

Rerun is one owner click in a chat of the target project: it asks orchestra's own planner for a new plan with the
recipe's inputs (``ChatWork.plan``: fresh request id, its ownership validation against the target folder, memory,
options gate and lessons) and approves it (``ChatWork.control`` start), so new workers start in fresh folders of
that project, report on a new board and meet a new merge desk. From there it is an ordinary plan of that chat: its card
stands in the chat (``orchestration_planner.place_card``), the chat's agent is told to read the hand-ins
(``chat_work_team.ask_for_review``), and the owner accepts the one change. Nothing of the original run counts as the rerun's
proof. If the options gate or capacity holds the plan, the card says why and waits, as for any plan.

Off: NEYVIA_RECIPES=0 (environment, or <state>/.neyvia/chat-work-switches.json) refuses saving and rerunning.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

from .ui_command_bus import now

NAME_MAX = 120


def enabled() -> bool:
    from .chat_work_team import switch
    return switch("NEYVIA_RECIPES", "1") != "0"


def initialize(service):
    with service.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS recipes (id TEXT PRIMARY KEY, body TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL)")


def _workspace(service):
    from .neyvia_workspace_tools import workspace_for
    return workspace_for(service.root, service.backend)


def _work_row(service, work_id):
    row = _workspace(service).bus.get("chat-work:" + str(work_id or ""))
    if not row:
        raise ValueError("Unknown plan")
    return row


def why_not(row) -> list[str]:
    """Every reason this plan is not a success worth repeating; empty when it is."""
    reasons = []
    workers = row.get("workers") or []
    if not workers:
        reasons.append("the plan has no workers")
    unfinished = [w for w in workers if w.get("status") != "completed"]
    if unfinished:
        reasons.append(", ".join(f"worker {w.get('id')} {w.get('status')}" for w in unfinished[:4]) + " (every worker must complete)")
    desk = row.get("desk") or {}
    if desk.get("status") != "accepted":
        reasons.append("its change was not accepted into the project" + (f" (desk: {desk.get('status')})" if desk.get("status") else " (no merge desk result)"))
    elif not desk.get("passed"):
        reasons.append("the merge desk's checks did not pass")
    for key, words in (("findings", "review findings"), ("risks", "risks")):  # both lists: a resolved one never hides the other
        still_open = [item for item in (row.get(key) or []) if not (isinstance(item, dict) and item.get("resolved"))]
        if still_open:
            reasons.append(f"{len(still_open)} {words} still open")
    if desk.get("unresolved"):
        reasons.append("the merge desk reports unresolved findings")
    return reasons


def save(service, work_id, name=None) -> dict:
    if not enabled():
        raise ValueError("Recipes are switched off (NEYVIA_RECIPES=0)")
    row = _work_row(service, work_id)
    reasons = why_not(row)
    if reasons:
        raise ValueError("Not saved as a recipe: " + "; ".join(reasons))
    initialize(service)
    with service.connect() as db:
        for existing in db.execute("SELECT body FROM recipes"):
            if json.loads(existing["body"]).get("fromWork") == row["id"]:
                raise ValueError("This plan is already a recipe")
    desk = row["desk"]
    identity = "recipe-" + uuid.uuid4().hex[:10]
    body = {"id": identity, "name": str(name or row["goal"])[:NAME_MAX], "goal": row["goal"], "idea": row.get("idea") or row["goal"],
            "workers": [{"role": w["role"], "task": w["task"], "kind": w.get("kind")} for w in row["workers"]],
            "permissionMode": row.get("permissionMode") or "workspace",
            "fromWork": row["id"], "fromProject": row["cwd"], "fromChat": row.get("mainChatId"),
            "origin": {"commit": desk.get("appliedCommit"), "checks": [c.get("name") for c in desk.get("checks") or [] if c.get("ok")],
                       "files": desk.get("files") or [], "acceptedAt": desk.get("acceptedAt")},
            "reruns": [], "edited": False}
    stamp = now()
    with service.connect() as db:
        db.execute("INSERT INTO recipes VALUES(?,?,?,?)", (identity, json.dumps(body, ensure_ascii=False), stamp, stamp))
    return get(service, identity)


def recipes(service) -> list[dict]:
    initialize(service)
    with service.connect() as db:
        rows = db.execute("SELECT body, created, updated FROM recipes ORDER BY created DESC").fetchall()
    return [{**json.loads(row["body"]), "createdAt": row["created"], "updatedAt": row["updated"]} for row in rows]


def get(service, identity) -> dict:
    found = next((row for row in recipes(service) if row["id"] == identity), None)
    if not found:
        raise ValueError("Unknown recipe")
    return found


def _store(service, body):
    with service.connect() as db:
        db.execute("UPDATE recipes SET body=?, updated=? WHERE id=?",
                   (json.dumps({k: v for k, v in body.items() if k not in {"createdAt", "updatedAt"}}, ensure_ascii=False), now(), body["id"]))
    return get(service, body["id"])


def edit(service, identity, patch) -> dict:
    """Change a recipe's inputs: name, goal, idea, or worker tasks/roles/kinds (checked against the target at rerun)."""
    body = get(service, identity)
    if not isinstance(patch, dict) or not patch or set(patch) - {"name", "goal", "idea", "workers"}:
        raise ValueError("Edit name, goal, idea or workers")
    for key in ("name", "goal", "idea"):
        if key in patch and (not isinstance(patch[key], str) or not patch[key].strip()):
            raise ValueError(key + " must be text")
    if "workers" in patch:
        workers = patch["workers"]
        if (not isinstance(workers, list) or not 1 <= len(workers) <= 8
                or any(not isinstance(w, dict) or set(w) - {"role", "task", "kind"} or not str(w.get("task") or "").strip()
                       or w.get("role") not in {"build", "review", "volume", "architecture"} for w in workers)):
            raise ValueError("workers is 1-8 entries of role (build, review, volume, architecture), task and an optional kind")
    body.update({key: (value.strip()[:NAME_MAX] if key == "name" else value) for key, value in patch.items()}, edited=True)
    return _store(service, body)


def remove(service, identity) -> dict:
    get(service, identity)
    with service.connect() as db:
        db.execute("DELETE FROM recipes WHERE id=?", (identity,))
    return {"removed": identity}


def with_input(body, text) -> tuple[str, str, list[dict]]:
    """The recipe's goal, idea and worker tasks for this run's new input (what to do it on, said by the owner), or as saved.
    The input goes into the goal and into each worker's task above its Done when line, so every worker sees it."""
    workers = [{key: value for key, value in w.items() if value is not None} for w in body["workers"]]
    text = " ".join(str(text or "").split())[:600]
    if not text:
        return body["goal"], body["idea"], workers
    line = "This run's input: " + text
    for w in workers:
        task = w["task"]
        at = task.lower().find("done when")
        w["task"] = (task[:at].rstrip() + "\n" + line + "\n" + task[at:]) if at > 0 else task.rstrip() + "\n" + line
    return body["goal"] + " (" + line + ")", body["idea"] + "\n" + line, workers


def rerun(service, identity, main_chat_id, text=None) -> dict:
    """The owner's one click: a new plan with the recipe's inputs (and an optional new input) in that chat's project,
    approved and started."""
    if not enabled():
        raise ValueError("Recipes are switched off (NEYVIA_RECIPES=0)")
    body = get(service, identity)
    from .chat_work import CALLER, main_summary, resolve_chat, service_for
    workspace = _workspace(service)
    work = service_for(workspace)
    main_id = resolve_chat(main_chat_id)
    main = main_summary(workspace.broker(), main_id)
    if not main.cwd:
        raise ValueError("Choose a chat in the project to run the recipe on")
    request_id = "recipe-" + identity.removeprefix("recipe-") + "-" + uuid.uuid4().hex[:8]
    goal, idea, workers = with_input(body, text)
    token = CALLER.set({"permissionMode": body["permissionMode"], "scope": None, "ownerChannel": True, "memory": None})
    try:
        planned = work.plan({"mainChatId": main_id, "requestId": request_id, "goal": goal, "idea": idea, "workers": workers,
                             "recipe": identity})
        try:
            started = work.control({"workId": planned["id"], "action": "start"})
            hold = started.get("message") if started.get("status") == "planned" else None
        except (ValueError, PermissionError) as exc:  # the options gate or capacity holds it, visibly, on the card
            started, hold = planned, str(exc)
    finally:
        CALLER.reset(token)
    run = {"workId": planned["id"], "mainChatId": main_id, "project": main.cwd, "at": now(), "sameProject":
           Path(main.cwd).resolve() == Path(body["fromProject"]).resolve(), "status": started.get("status"), "held": hold,
           "input": " ".join(str(text or "").split())[:600] or None}
    body["reruns"] = (body.get("reruns") or [])[-19:] + [run]
    _store(service, body)
    return {"recipe": get(service, identity), "work": started, "held": hold}


def request(service, body):
    """nightshift_recipes_command: list, get, save (workId, name), edit (id, patch), remove (id), rerun (id, mainChatId)."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "list")
    if op == "list":
        return {"enabled": enabled(), "recipes": recipes(service)}
    if op == "get":
        return get(service, str(body.get("id") or ""))
    if op == "candidates":  # finished in-chat plans, newest first, each with whether it can be saved and why not
        with _workspace(service).bus.connect() as db:
            rows = [json.loads(value[0]) for value in db.execute(
                "SELECT value FROM state WHERE key LIKE 'chat-work:%' AND json_extract(value,'$.status') IN ('completed','stopped')")]
        saved = {recipe["fromWork"] for recipe in recipes(service)}
        rows.sort(key=lambda row: row.get("updatedAt") or 0, reverse=True)
        return {"plans": [{"workId": row["id"], "goal": row.get("goal"), "project": row.get("cwd"), "mainChatId": row.get("mainChatId"),
                           "workers": len(row.get("workers") or []), "saved": row["id"] in saved, "reasons": why_not(row)} for row in rows[:30]]}
    if op == "check":  # can this plan be saved? the reasons it cannot, without saving
        row = _work_row(service, body.get("workId"))
        saved = next((recipe["id"] for recipe in recipes(service) if recipe.get("fromWork") == row["id"]), None)
        reasons = why_not(row)
        return {"saveable": not reasons and not saved, "reasons": reasons, "saved": saved, "enabled": enabled()}
    if op == "save":
        return save(service, body.get("workId"), body.get("name"))
    if op == "edit":
        return edit(service, str(body.get("id") or ""), body.get("patch"))
    if op == "remove":
        return remove(service, str(body.get("id") or ""))
    if op == "rerun":
        return rerun(service, str(body.get("id") or ""), body.get("mainChatId"), body.get("input"))
    raise ValueError("Unknown recipes op")
