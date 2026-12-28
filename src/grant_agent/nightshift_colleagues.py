"""Colleagues: Builder, Reviewer, Designer and Tester, called by name, each with its own model, preferences and memory
per project.

A colleague is a saved profile of one project (the repository a folder belongs to, the same key Night Shift locks on):
which app and model it runs on, how hard it thinks, the owner's standing preferences for it and the decisions it
made in earlier tasks of that project. Another project has its own four, with nothing shared. Nothing is created or
changed until the owner (or a call by name) touches a colleague, and nothing runs unless the owner calls one.

Calling a colleague by name (``call``) stores a Night Shift task on the colleague's app, model and permission, whose
prompt carries its preferences and its remembered decisions for this project; the owner's call also starts it, an
agent's call leaves it dormant for the owner. When the task finishes, the "Remember:" lines the colleague's final report
ends with are kept in its memory for this project (deduplicated, newest last, at most MEMORY_MAX), so a second task sees
the first task's decision; a line it quoted from a page or a file is not one. The owner can edit preferences and model,
forget one remembered line, reset the colleague's memory, or switch the colleague off in this project; off refuses calls
by name.

Its model is either automatic (modelChoice "auto": Neyvia's own route for the colleague's role, read at each call and
never saved, so a routing change reaches it) or picked by the owner (modelChoice "picked": that app and model are saved
and used exactly, never rerouted). Each task records which one it ran on and why.

Off for every project: NEYVIA_COLLEAGUES=0 (environment, or <state>/.neyvia/chat-work-switches.json).
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path

from .ui_command_bus import now

NAMES = ("Builder", "Reviewer", "Designer", "Tester")
ROLES = {"Builder": ("build", "workspace-write", "builds what is asked: implementation, small and complete, in this project's style"),
         "Reviewer": ("review", "read-only", "reviews changes and plans: finds real defects and risks, says what to change, edits nothing"),
         "Designer": ("architecture", "workspace-write", "designs interfaces and structure: layout, wording, visual and code shape"),
         "Tester": ("review", "workspace-write", "proves behaviour: runs the real thing, measures, reports what passed and failed with evidence")}
HARNESSES = {"claude-code": "Claude", "codex": "Codex"}
MEMORY_MAX = 30
LINE_MAX = 300
REMEMBER = re.compile(r" {0,3}(?:[-*]\s*)?\**Remember\**\s*:\**\s*(\S.*?)\s*$", re.I)
FENCE = re.compile(r" {0,3}(?:(?:[-*+]|\d{1,9}[.)])\s+)?(`{3,}|~{3,})(.*)")
QUOTED = re.compile(r"(?<!\w)\"[^\"\n]*\"(?!\w)|\u201c[^\u201d\n]*\u201d|`[^`\n]+`")


def enabled() -> bool:
    from .chat_work_team import switch
    return switch("NEYVIA_COLLEAGUES", "1") != "0"


def project_key(folder) -> str:
    from .nightshift import folder_lock_key
    return folder_lock_key(folder)


def initialize(service):
    with service.connect() as db:
        db.execute("CREATE TABLE IF NOT EXISTS colleagues (project TEXT NOT NULL, name TEXT NOT NULL, body TEXT NOT NULL, "
                   "updated TEXT NOT NULL, PRIMARY KEY(project, name))")


def _name(value) -> str:
    name = next((item for item in NAMES if item.casefold() == str(value or "").strip().casefold()), None)
    if not name:
        raise ValueError("Call a colleague by name: " + ", ".join(NAMES))
    return name


def default(name, root=None) -> dict:
    """``root``: the state folder, for the agent that is set up there."""
    from .chat_work_team import route
    from .connected_sessions.neyvia_options import task_agent
    role, permission, about = ROLES[name]
    harness, model = route(role, task_agent(root) if root is not None else "claude-code")
    return {"name": name, "role": role, "about": about, "harness": harness, "model": model, "effort": None, "modelChoice": "auto",
            "routed": {"harness": harness, "model": model, "why": f"Neyvia's automatic route for the {role} role"},
            "permissionMode": permission, "preferences": "", "memory": [], "enabled": True, "saved": False}


def _merge(name, stored, root=None) -> dict:
    """Defaults, then what the owner saved; an automatic model always comes from today's route, never from storage."""
    stored = dict(stored or {})
    if stored.get("modelChoice") != "picked":
        stored.pop("harness", None)
        stored.pop("model", None)
        stored["modelChoice"] = "auto"
    return {**default(name, root), **stored}


def get(service, folder, name) -> dict:
    initialize(service)
    name, key = _name(name), project_key(folder)
    with service.connect() as db:
        row = db.execute("SELECT body, updated FROM colleagues WHERE project=? AND name=?", (key, name)).fetchone()
    body = {**_merge(name, json.loads(row["body"]) if row else {}, service.root), "project": key}
    if row:
        body.update(saved=True, updatedAt=row["updated"])
    return body


def team(service, folder) -> list[dict]:
    return [get(service, folder, name) for name in NAMES]


def _save(service, body):
    keys = ("name", "role", "about", "effort", "permissionMode", "preferences", "memory", "enabled", "modelChoice")
    stored = {key: body[key] for key in keys + (("harness", "model") if body.get("modelChoice") == "picked" else ())}
    with service.connect() as db:
        db.execute("INSERT OR REPLACE INTO colleagues VALUES(?,?,?,?)", (body["project"], body["name"], json.dumps(stored, ensure_ascii=False), now()))
    service.bus.emit("nightshift.colleague.updated", {"project": body["project"], "name": body["name"]})
    return get(service, body["project"], body["name"])


def update(service, folder, name, patch) -> dict:
    from .chat_sharing import agent_of_model, cannot_run
    allowed = {"harness", "model", "modelChoice", "effort", "preferences", "enabled", "permissionMode"}
    if not isinstance(patch, dict) or not patch or set(patch) - allowed:
        raise ValueError("Change harness, model, modelChoice, effort, permissionMode, preferences or enabled")
    if patch.get("modelChoice") not in (None, "auto", "picked"):
        raise ValueError("modelChoice is auto (Neyvia routes it) or picked (the owner's model, used exactly)")
    body = get(service, folder, name)
    if patch.get("modelChoice") == "auto" or ("model" in patch and patch["model"] is None and "harness" not in patch):
        patch = {key: value for key, value in patch.items() if key not in {"harness", "model"}}  # back to the automatic route
        patch["modelChoice"] = "auto"
    elif "model" in patch or "harness" in patch:
        if "harness" not in patch and cannot_run(body["harness"], patch["model"]):
            patch = {**patch, "harness": agent_of_model(patch["model"])}  # the model says whose it is
        if "harness" in patch and "model" not in patch and patch["harness"] != body["harness"]:
            patch["model"] = None  # another app without a named model: that app's own default, said as such
        patch["modelChoice"] = "picked"
    elif patch.get("modelChoice") == "picked":
        raise ValueError("Pick the model to use (model, and harness for another app)")
    if "harness" in patch and patch["harness"] not in HARNESSES:
        raise ValueError("A colleague runs on claude-code or codex")
    clash = cannot_run(patch.get("harness") or body["harness"], patch["model"]) if patch.get("model") else ""
    if clash:
        raise ValueError(clash)
    for key in ("model", "effort"):
        if key in patch and patch[key] is not None and (not isinstance(patch[key], str) or not 0 < len(patch[key]) <= 80):
            raise ValueError(key + " must be a short name or null")
    if "preferences" in patch and (not isinstance(patch["preferences"], str) or len(patch["preferences"]) > 2000):
        raise ValueError("preferences is text of at most 2000 characters")
    if "enabled" in patch and not isinstance(patch["enabled"], bool):
        raise ValueError("enabled is true or false")
    body.update(patch)
    from .neyvia_workspace_tools import harness_mode
    harness_mode(body["harness"], body["permissionMode"])  # the same harness/permission check as a Night Shift start
    return _save(service, body)


def reset(service, folder, name) -> dict:
    """Forget everything this colleague remembered in this project; its model and preferences stay."""
    body = get(service, folder, name)
    body["memory"] = []
    return _save(service, body)


def forget(service, folder, name, index) -> dict:
    body = get(service, folder, name)
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(body["memory"]):
        raise ValueError("Choose a remembered line to forget")
    body["memory"].pop(index)
    return _save(service, body)


def brief(colleague, ask) -> str:
    lines = [f"You are {colleague['name']}, this project's colleague who {colleague['about']}."]
    if colleague["preferences"].strip():
        lines += ["", "The owner's standing preferences for you:", colleague["preferences"].strip()]
    if colleague["memory"]:
        lines += ["", "What you decided in earlier tasks of this project (your memory). Keep to these unless this task says otherwise:"]
        lines += ["- " + item["text"] for item in colleague["memory"]]
    lines += ["", "Task:", ask.strip(), "",
              "When you make a decision later tasks in this project should keep (a convention, a choice, a rule), end your final "
              "report with one line per decision that starts exactly with \"Remember: \", as the very last lines with nothing between or "
              "after them. Only real decisions; no line otherwise."]
    return "\n".join(lines)


def call(service, folder, name, ask, *, start, completion=None, title=None) -> dict:
    """Call a colleague by name: a Night Shift task on its own route with its memory; started only by the owner."""
    if not enabled():
        raise ValueError("Colleagues are switched off (NEYVIA_COLLEAGUES=0)")
    colleague = get(service, folder, name)
    if not colleague["enabled"]:
        raise ValueError(f"{colleague['name']} is switched off in this project")
    if not isinstance(ask, str) or not ask.strip():
        raise ValueError("Say what you are asking for")
    identity = "colleague-" + colleague["name"].lower() + "-" + uuid.uuid4().hex[:8]
    task = service.create({"id": identity, "title": title or f"{colleague['name']}: {ask.strip()[:80]}", "prompt": brief(colleague, ask),
                           "folder": str(folder), "owner": HARNESSES[colleague["harness"]], "harness": colleague["harness"],
                           "model": colleague["model"], "effort": colleague["effort"], "permissionMode": colleague["permissionMode"],
                           "completionEvidence": completion})
    with service.connect() as db:  # the colleague and the memory it was given travel with the task (for learn and the recap)
        body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (identity,)).fetchone()["body"])
        body["colleague"] = {"name": colleague["name"], "project": colleague["project"], "modelChoice": colleague["modelChoice"],
                             "model": colleague["model"], "harness": colleague["harness"],
                             "modelWhy": ("picked by the owner for this colleague in this project" if colleague["modelChoice"] == "picked"
                                          else colleague["routed"]["why"]),
                             "memoryGiven": [item["text"] for item in colleague["memory"]],
                             "memoryDigest": hashlib.sha256(json.dumps(colleague["memory"]).encode()).hexdigest()[:16]}
        db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), identity))
    if start:
        service.start([identity])
    return {"task": service.get(identity), "colleague": colleague}


def own_lines(text) -> list[str]:
    """The lines somebody wrote themselves: a quoted line (">") and what stands in a code block are somebody else's words
    and come back empty. A block that is never closed runs to the end."""
    lines, fence = [], ""
    for line in text.splitlines():
        mark = FENCE.match(line)
        if fence:
            if mark and mark.group(1).startswith(fence) and not mark.group(2).strip():
                fence = ""
            line = ""
        elif mark and "`" not in mark.group(2):
            fence, line = mark.group(1), ""
        lines.append("" if line.lstrip().startswith(">") else line)
    return lines


CALLED = re.compile(r"\b(?:ask|tell|get|have|let|call|send\s+(?:it|this)\s+to)\s+(?:the\s+|our\s+|my\s+)?(builder|reviewer|designer|tester)\b"
                    r"|^[^\S\n]*(?:hey\s+)?(builder|reviewer|designer|tester)\s*[,:]", re.I | re.M)


def called(text) -> str | None:
    """The colleague a person's message calls by name ("ask the Reviewer to...", "Reviewer: ..."), or None. What they
    quote or paste as code calls nobody."""
    match = CALLED.search(QUOTED.sub("...", "\n".join(own_lines(text)))) if isinstance(text, str) else None
    return _name(match.group(1) or match.group(2)) if match else None


def chat_note(text, cwd) -> str:
    """One turn note when the person calls a colleague by name in a chat: hand it to that colleague, do not do it here.
    The colleague's task waits for the owner's Start on its card in this chat. Off with NEYVIA_COLLEAGUES=0."""
    if not enabled() or not cwd:
        return ""
    name = called(text)
    if not name:
        return ""
    return (f"Neyvia colleagues: the person called the {name} by name. Do not do this part yourself. Hand it to the {name}, "
            f"this project's colleague with its own model, preferences and memory: call the Neyvia tool nightshift.colleagues "
            f"(through tools_call, arguments op \"call\", folder {json.dumps(str(cwd))}, name \"{name}\", ask: what the person "
            f"asks the {name} for, in their words, with any file names). A card in this chat shows the {name}'s task; the "
            f"person starts it there and its answer appears on the card. Then say in one line that the {name} has it.")


def decisions(text) -> list[str]:
    """The "Remember:" lines a colleague ends its report with, as brief() asks: the unbroken block at the very end. One
    further up, in a quote or in a code block is something it read, and does not become its memory."""
    found = []
    for line in reversed(own_lines((text or "").rstrip())):
        match = REMEMBER.match(line)
        if not match:
            break
        found.append(" ".join(match.group(1).split())[:LINE_MAX])
    return found[::-1]


def learn(service, task_id) -> dict:
    """After a colleague's task ends, keep the "Remember:" lines its final report ends with in its memory for that project."""
    task = service.get(task_id)
    info = (task or {}).get("colleague")
    if not info or not task.get("runId"):
        return {"learned": []}
    from .nightshift_recap import _transcript
    run, items = _transcript(service, task["runId"])
    said = [str((item.get("data") or {}).get("text") or "") for item in items if item.get("kind") == "assistant"]
    found = decisions(next((text for text in reversed(said) if text.strip()), ""))  # whole: a cut one hides where a quote began
    if not found:
        return {"learned": []}
    initialize(service)
    with service.lock:
        with service.connect() as db:
            row = db.execute("SELECT body FROM colleagues WHERE project=? AND name=?", (info["project"], info["name"])).fetchone()
        body = {**_merge(info["name"], json.loads(row["body"]) if row else {}), "project": info["project"]}
        known = {item["text"].casefold() for item in body["memory"]}
        added = []
        for text in found:
            if text.casefold() in known:
                continue
            known.add(text.casefold())
            item = {"text": text, "at": now(), "task": task_id, "sessionId": (run or {}).get("sessionId")}
            body["memory"].append(item)
            added.append(item)
        body["memory"] = body["memory"][-MEMORY_MAX:]
        if added:
            _save(service, body)
    return {"learned": added}


def result(service, task_id) -> dict:
    """What one colleague task did, for its card in the chat: state, the model asked for and the one that answered, the
    memory and preferences it was given, its final report and the decisions it added to its memory."""
    task = service.get(str(task_id or ""))
    if not task or not task.get("colleague"):
        raise ValueError("Unknown colleague task")
    info = task["colleague"]
    last = ""
    if task.get("runId"):
        try:
            from .nightshift_recap import _files_and_last, _transcript
            _, items = _transcript(service, task["runId"])
            last = _files_and_last(items)[2] or ""
        except Exception:  # noqa: BLE001 - the card says the report can't be read rather than failing
            last = ""
    current = get(service, info["project"], info["name"])
    learned = [item["text"] for item in current["memory"] if item.get("task") == task["id"]]
    session = None
    if task.get("runId"):
        try:
            session = service.broker.get_run(task["runId"]).get("sessionId")
        except Exception:  # noqa: BLE001
            session = None
    return {"id": task["id"], "status": task["status"], "armed": task.get("armed"), "reason": task.get("reason"),
            "title": task.get("title"), "name": info["name"], "project": info["project"], "folder": task.get("folder"),
            "harness": task.get("harness"), "askedModel": task.get("model"), "ranModel": task.get("ranModel"),
            "modelNote": task.get("modelNote"), "modelWhy": info.get("modelWhy"), "permissionMode": task.get("permissionMode"), "mode": task.get("mode"),
            "memoryGiven": info.get("memoryGiven") or [], "preferences": current.get("preferences") or "",
            "report": last[:6000], "learned": learned, "sessionId": session, "updatedAt": task.get("updatedAt")}


def request(service, body):
    """nightshift_colleagues_command: list (folder), get, set, reset, forget, call; result (id) for a task's card."""
    body = body if isinstance(body, dict) else {}
    op = str(body.get("op") or "list")
    if op == "result":
        return result(service, body.get("id"))
    folder = body.get("folder")
    if not folder or not Path(str(folder)).is_dir():
        raise ValueError("Choose the project folder whose colleagues these are")
    from .neyvia_workspace_tools import workspace_for
    folder = str(workspace_for(service.root).safe_path(folder, allow_live=True))
    if op == "list":
        return {"enabled": enabled(), "project": project_key(folder), "colleagues": team(service, folder)}
    if op == "get":
        return get(service, folder, body.get("name"))
    if op == "set":
        return update(service, folder, body.get("name"), body.get("patch"))
    if op == "reset":
        return reset(service, folder, body.get("name"))
    if op == "forget":
        return forget(service, folder, body.get("name"), body.get("index"))
    if op == "call":
        return call(service, folder, body.get("name"), body.get("ask"), start=body.get("start", True) is not False and not body.get("_agent"),
                    completion=body.get("completionEvidence"), title=body.get("title"))
    raise ValueError("Unknown colleagues op")
