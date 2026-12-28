"""Editable permission proposals, owner grants and fresh dispatch enforcement.

Scopes constrain existing grants, never replace Full/Danger or guarded authority.
Only an approved scope binds a chat, and it binds until another is approved: asking changes nothing.
SQLite transactions serialize approval/edit/revoke across service processes.
"""
from __future__ import annotations

import json
import os
from contextlib import closing, contextmanager
from contextvars import ContextVar
import hashlib
from pathlib import Path
import sqlite3
import time
from urllib.parse import quote, urlsplit
import uuid

from .state_recovery import WholeRecords, database_address, in_order

AXES = ("folders", "commands", "network", "apps", "tools")
CONTROL_TOOLS = {"neyvia.permissions.propose", "neyvia.permissions.status", "neyvia.permissions.check", "neyvia.maturity.status"}
TRANSPORT_TOOLS = {"neyvia.cl", "neyvia.cl.describe", "neyvia.program.run", "neyvia.native.call",
                   "neyvia.manual.run", "neyvia.manual.observe", "neyvia.manual.script.run", "neyvia.manual.recover"}
NETWORK_SCOPE = ContextVar("permission_network_scope", default=None)


LOST = "scope-lost"  # the one row about every chat from before the damage; "approved" is the person's word that they may go on
_LOST_REASON = ("The saved limits for agents were damaged, and nobody can tell which chats had one. Until you allow this, Neyvia's "
                "tools refuse in every chat from before. Allow it and those chats get back what they could do before. It counts until "
                "you stop it, not only for the minutes below. New chats work as usual, except Claude Code chats and agents outside Neyvia: "
                "they share one sign-in with older ones, so new ones wait too.")


def _path(root) -> Path:
    return Path(root) / ".agent_control" / "permission_scopes.sqlite3"


def _tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS scopes (id TEXT PRIMARY KEY, project TEXT, subject TEXT, "
               "body TEXT, state TEXT, revision INTEGER, created REAL, expires REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS audit (at REAL, id TEXT, action TEXT, reason TEXT, body TEXT)")


def _limits_lost(_, fresh):
    """A limit that is gone must not become no limit: every chat from before the damage waits for the person."""
    scope = {"folders": ["*"], "commands": [], "network": ["*"], "apps": ["*"], "tools": [], "durationMinutes": 1440}
    with closing(sqlite3.connect(fresh)) as db:
        _tables(db)
        db.execute("INSERT OR REPLACE INTO scopes VALUES (?,?,?,?,?,?,?,?)",
                   (LOST, "", "Every chat from before", json.dumps({"scope": scope, "reason": _LOST_REASON}), "proposed", 1, time.time(), 0))
        db.commit()


def _whole_from_the_start(path):
    """A new store appears complete, in one step. An empty file is what a power cut left of one that had limits, or what
    a kill left of a new one in an earlier version: nobody can tell, so it counts as lost."""
    try:
        if path.stat().st_size:
            return
        empty = True
    except FileNotFoundError:
        empty = False
    from .durability import _replace_complete_file, file_transaction
    from .state_recovery import notice
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_transaction(path.with_name(path.name + ".recovery")):
        if path.exists() and (not empty or path.stat().st_size):
            return  # somebody else made it while this one waited
        fresh = path.with_name(path.name + ".new")
        fresh.unlink(missing_ok=True)
        try:
            if empty:
                _limits_lost(path, fresh)
            else:
                with closing(sqlite3.connect(fresh)) as db, db:
                    _tables(db)
            _replace_complete_file(fresh, path)
        finally:
            fresh.unlink(missing_ok=True)
        if empty:
            notice(path.parents[1], path.name, time.strftime("%Y%m%d-%H%M%S"), _LOST_SENTENCE, f"The file was empty: {path}.", apart=True)


_LOST_SENTENCE = ("The saved limits for agents were damaged: allow earlier chats again in Settings, Privacy, Access agents asked for. "
                  "To be safe, Neyvia's tools refuse in them until then. New chats work as usual, except Claude Code chats and agents "
                  "outside Neyvia: they share one sign-in with older ones, so new ones wait too.")


@in_order(lambda root: (_path(root), root), _LOST_SENTENCE, fill=WholeRecords(_limits_lost, scopes="body"))
@contextmanager
def _connect(root):
    path = _path(root)
    _whole_from_the_start(path)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    _tables(db)
    try:
        with db:
            yield db
    finally:
        db.close()


def project_key(project):
    return os.path.normcase(str(Path(project).resolve()))


def _folder_key(project, folder):
    """A folder an agent asks for. One on another computer is written down as it is named: only looking at it signs in there."""
    from .caller_paths import on_other_server
    if on_other_server(folder, lambda: [project]):
        return os.path.normcase(os.path.normpath(folder))
    return project_key(Path(project) / folder)


def subject_key(subject):
    # Native gateway binds the raw conversation id; broker records its qualified id.
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(subject)
    return parsed[2] if parsed and parsed[0] == "neyvia" else str(subject)


def _chat_ids(root, subject):
    """Every name one chat's limits may be stored under. The tools of a chat that began in Codex or OpenCode know it by its
    first turn (``codex-run:<run>``), while the service and its later tools know the id it got then. The id also carried
    another name of this computer once: a limit is about the chat, so it holds under each of them."""
    from .connected_sessions.registry import chat_of_turn, parse_session_id
    key = subject_key(subject)
    app, _, run = key.partition("-run:")
    if not run:
        app = (parse_session_id(key) or ("",))[0]
    path = Path(root) / ".agent_control" / "connected_chats.sqlite3"
    if app not in ("codex", "opencode") or not path.is_file():
        return _under_each_id(root, [key])
    try:
        with closing(sqlite3.connect(database_address(path.absolute()), uri=True, timeout=5)) as db:
            chat = chat_of_turn(db, run) if run else key
            first = db.execute("SELECT run_id FROM connected_session_runs WHERE session_key=? ORDER BY rowid LIMIT 1", (chat,)).fetchone()
    except sqlite3.Error:  # no runs yet, or the service is repairing them: the name it was asked for still counts
        return _under_each_id(root, [key])
    return _under_each_id(root, list(dict.fromkeys([key, *([chat] if chat else []), *([f"{app}-run:{first[0]}"] if first else [])])))


def _under_each_id(root, names):
    """These names, and the ids with another computer's name in them under which limits of the same chat are saved."""
    from .connected_sessions.registry import parse_session_id
    chats = {(parsed[0], parsed[2]) for parsed in map(parse_session_id, names) if parsed}
    if not chats or not _path(root).is_file():
        return names
    try:
        with closing(sqlite3.connect(database_address(_path(root).absolute()), uri=True, timeout=5)) as db:
            saved = [row[0] for row in db.execute("SELECT DISTINCT subject FROM scopes WHERE subject LIKE 'external:%'")]
    except sqlite3.Error:  # _connect, which every caller comes to next, repairs it or says so
        return names
    return list(dict.fromkeys([*names, *(name for name in saved if (parsed := parse_session_id(name)) and (parsed[0], parsed[2]) in chats)]))


def _marks(names):
    return ",".join("?" for _ in names)


AGENT_MINUTES = 1440  # the longest an agent may ask for: one day
OWNER_MINUTES = 365 * 1440  # the owner may let a yes run longer, in hours or days


def _minutes(value, longest):
    if type(value) is not int or not 1 <= value <= longest:
        raise ValueError(f"Duration must be 1 to {longest} minutes")
    return value


def _scope(scope, project, longest=AGENT_MINUTES):
    if not isinstance(scope, dict) or set(scope) - {*AXES, "durationMinutes"}:
        raise ValueError("Choose folders, commands, network, apps, tools and durationMinutes")
    result = {}
    for key in AXES:
        values = scope.get(key, [])
        if not isinstance(values, list) or len(values) > 100 or any(not isinstance(v, str) or not v.strip() or len(v) > 2000 for v in values):
            raise ValueError(key + " must be a list of at most 100 non-empty choices")
        result[key] = list(dict.fromkeys(v.strip() for v in values))
        if key in {"folders", "network", "apps"} and "*" in result[key] and result[key] != ["*"]:
            raise ValueError("Use * by itself for unrestricted " + key)
        if key == "tools" and "*" in result[key]:
            raise ValueError("Tools must be exact names, never *")
    result["folders"] = [v if v == "*" else _folder_key(project, v) for v in result["folders"]]
    for host in result["network"]:
        if host != "*" and ("/" in host or "@" in host or any(c.isspace() for c in host)):
            raise ValueError("Network choices are exact hostnames, without URLs or paths")
    result["network"] = [h.lower() for h in result["network"]]
    result["durationMinutes"] = _minutes(scope.get("durationMinutes", 5), longest)
    return result


def _row(row):
    if row is None:
        return None
    result = dict(row)
    result.update(json.loads(result.pop("body")))
    if result["state"] == "approved" and result["expires"] <= time.time() and result["id"] != LOST:
        result["state"] = "expired"
    return result


def _audit(db, identity, action, reason, body):
    db.execute("INSERT INTO audit VALUES (?,?,?,?,?)", (time.time(), identity, action, reason, json.dumps(body)))


def propose(root, *, project, subject, scope=None, reason, model=None):
    if not subject or len(subject) > 500 or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 2000:
        raise ValueError("A proposal needs a bound agent and a reason")
    project = project_key(project)
    subject = subject_key(subject)
    if scope is None:
        from .agent_maturity import defaults
        scope = defaults(root, "agent:" + subject, project, model)
    body = {"scope": _scope(scope, project), "reason": reason.strip()}
    identity, names = "scope-" + uuid.uuid4().hex, _chat_ids(root, subject)
    with _connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        for previous in db.execute(f"SELECT id FROM scopes WHERE project=? AND subject IN ({_marks(names)}) AND state='proposed'",
                                   (project, *names)).fetchall():
            db.execute("UPDATE scopes SET state='superseded',revision=revision+1 WHERE id=?", (previous["id"],))
            _audit(db, previous["id"], "superseded", "Replaced by proposal " + identity, {})
        db.execute("INSERT INTO scopes VALUES (?,?,?,?,?,?,?,?)",
                   (identity, project, subject, json.dumps(body), "proposed", 1, time.time(), 0))
        _audit(db, identity, "proposed", reason, body)
        return _row(db.execute("SELECT * FROM scopes WHERE id=?", (identity,)).fetchone())


def change(root, payload):
    """Called only on the authenticated owner command surface, never exposed as a model tool."""
    action = payload.get("action")
    if action not in {"scope_edit", "scope_approve", "scope_revoke", "scope_time"}:
        raise ValueError("Choose edit, approve, change the time or revoke")
    with _connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        row = _row(db.execute("SELECT * FROM scopes WHERE id=?", (payload.get("id"),)).fetchone())
        if row is None:
            raise ValueError("That permission proposal no longer exists")
        if type(payload.get("revision")) is not int or payload["revision"] != row["revision"]:
            raise ValueError("Permissions changed. Refresh and review the latest choices")
        if action in {"scope_edit", "scope_approve"} and row["state"] != "proposed":
            raise ValueError("Only a pending proposal can be edited or approved; propose a replacement")
        chosen = payload.get("durationMinutes")
        if chosen is not None or action == "scope_time":
            if row["id"] == LOST:
                raise ValueError("This one counts until you stop it; it has no time to set")
            _minutes(chosen, OWNER_MINUTES)
        if action == "scope_edit":
            if row["id"] == LOST:
                raise ValueError("This one is about every chat from before: allow it, or leave it waiting")
            row["scope"] = _scope(payload.get("scope"), row["project"], OWNER_MINUTES)
        elif action == "scope_approve":
            if "scope" in payload:
                raise ValueError("Save edits before approving the reviewed revision")
            if chosen is not None:  # how long is the owner's choice at the click; what it may reach stays as reviewed
                row["scope"]["durationMinutes"] = chosen
            row.update(state="approved", expires=time.time() + (3650 * 86400 if row["id"] == LOST else row["scope"]["durationMinutes"] * 60))
            names = _chat_ids(root, row["subject"])
            for previous in db.execute(f"SELECT id FROM scopes WHERE project=? AND subject IN ({_marks(names)}) AND state='approved'",
                                       (row["project"], *names)).fetchall():
                db.execute("UPDATE scopes SET state='superseded',revision=revision+1 WHERE id=?", (previous["id"],))
                _audit(db, previous["id"], "superseded", "Replaced by approved scope " + row["id"], {})
        elif action == "scope_time":  # also gives an ended yes more time: the same reviewed choices, counted from now
            if row["state"] not in {"approved", "expired"}:
                raise ValueError("Only a yes you gave can get a new time")
            row["scope"]["durationMinutes"] = chosen
            row.update(state="approved", expires=time.time() + chosen * 60)
        else:
            # What became of the lost limits stays a question: the person can allow those chats later.
            row.update(state="proposed" if row["id"] == LOST else "revoked", expires=0)
        body = {"scope": row["scope"], "reason": row["reason"]}
        db.execute("UPDATE scopes SET body=?,state=?,revision=revision+1,expires=? WHERE id=?",
                   (json.dumps(body), row["state"], row["expires"], row["id"]))
        _audit(db, row["id"], action, "Owner " + action.removeprefix("scope_"), body)
    return snapshot(root)


def follow_folder(root, where):
    """A project folder was renamed: what limits its chats goes on in the new place (folder_moves). A scope only ever takes
    something away. A chat that has one for the new folder already keeps that one."""
    with _connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT id,project,subject,body FROM scopes WHERE id<>?", (LOST,)).fetchall()
        has = {(row["project"], row["subject"]) for row in rows}
        for row in rows:
            place = where(row["project"])
            if not place or (project_key(place), row["subject"]) in has:
                continue
            body = json.loads(row["body"])
            scope = body.get("scope") or {}
            folders = [project_key(there) if (there := where(folder, named=True)) else folder for folder in scope.get("folders") or []]
            db.execute("UPDATE scopes SET project=?,body=?,revision=revision+1 WHERE id=?",
                       (project_key(place), json.dumps({**body, "scope": {**scope, "folders": folders}}), row["id"]))


def snapshot(root, *, project=None, subject=None):
    names = [] if subject is None else _chat_ids(root, subject)
    with _connect(root) as db:
        rows = [_row(r) for r in db.execute("SELECT * FROM scopes ORDER BY rowid DESC")]
        history = [dict(r) for r in db.execute("SELECT * FROM audit ORDER BY rowid DESC LIMIT 200")]
    rows = [r for r in rows if (project is None or r["project"] == project_key(project)) and
            (subject is None or r["subject"] in names)]
    ids = {r["id"] for r in rows}
    return {"proposals": rows, "history": [r for r in history if r["id"] in ids],
            "enforcement": "Neyvia tool dispatch and provider approval cards. Restricted scopes refuse opaque code and unclassified tools. Existing mode and guarded grants still apply."}


def current(root, project, subject):
    """The newest request, whatever became of it. What binds a chat is in_force()."""
    if not subject:
        return None
    names = _chat_ids(root, subject)
    with _connect(root) as db:
        return _row(db.execute(f"SELECT * FROM scopes WHERE project=? AND subject IN ({_marks(names)}) ORDER BY rowid DESC LIMIT 1",
                               (project_key(project), *names)).fetchone())


def in_force(root, project, subject):
    """The scope that binds a chat: the last one the owner approved, also once it has ended or was stopped. A request that
    waits or was refused gives nothing and takes nothing away. None: the chat keeps its ordinary permissions.
    With project=None: in any project."""
    if not subject:
        return None
    names = _chat_ids(root, subject)
    with _connect(root) as db:
        row = db.execute("SELECT scopes.* FROM scopes JOIN audit ON audit.id=scopes.id AND audit.action='scope_approve' "
                         f"WHERE subject IN ({_marks(names)}) AND (? IS NULL OR project=?) ORDER BY audit.rowid DESC LIMIT 1",
                         (*names, *[None if project is None else project_key(project)] * 2)).fetchone()
        lost = db.execute("SELECT * FROM scopes WHERE id=? AND state<>'approved'", (LOST,)).fetchone()
        if lost is not None:
            since = db.execute("SELECT max(at) FROM audit WHERE id=? AND action='scope_approve'", (row["id"],)).fetchone()[0] if row else None
            if (since or 0) <= lost["created"] and not any(_began_after(root, name, lost["created"]) for name in {subject, *names}):
                nothing = {**{axis: [] for axis in AXES}, "durationMinutes": 1}
                return {**dict(lost), "body": None, "scope": nothing, "reason": _LOST_REASON, "state": "lost"}
        if row is None:
            return None
        # Earlier versions put an approved scope aside as soon as another was asked for. No later one was approved, so it still counts.
        return _row({**dict(row), "state": "approved"} if row["state"] == "superseded" else row)


def _began_after(root, subject, moment) -> bool:
    """Whether this chat was started after ``moment``. One nobody knows anything about counts as older."""
    from datetime import datetime
    from .connected_sessions.registry import parse_session_id
    # The broker names a chat external:<app>:<computer>:<id>; the tools of a chat know it by the last part alone.
    parsed = parse_session_id(subject)
    native = parsed[2] if parsed else str(subject)

    def rows(name, table, columns, *names):
        path = Path(root) / ".agent_control" / name
        if not path.is_file():
            return []
        with closing(sqlite3.connect(database_address(path.absolute()), uri=True, timeout=5)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                return []
            return db.execute(columns, names).fetchall()
    try:
        made = rows("crashproof.sqlite3", "conversations", "SELECT created_at FROM conversations WHERE conversation_id=?", native)
        began = [at if isinstance(at, (int, float)) else datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp() for at, in made if at]
        # Runs are kept for a month, and a chat may come from another app: only one whose first message made it is new.
        ending = ":" + quote(native, safe="-_.~")
        runs = rows("connected_chats.sqlite3", "connected_session_runs",
                    "SELECT started, CASE WHEN json_valid(data) THEN json_extract(data,'$.pendingSessionId') END FROM connected_session_runs "
                    "WHERE session_key IN (?,?) OR (session_key LIKE 'external:%' AND substr(session_key,-length(?))=?) ORDER BY started, rowid",
                    str(subject), native, ending, ending)
    except (sqlite3.Error, ValueError):
        return False
    if runs:
        if not made and not runs[0][1]:
            return False
        began.append(runs[0][0] or 0)
    return bool(began) and min(began) > moment


def _binding(gateway):
    """The scope that binds this gateway's calls. A sign-in shares its gateway between outside agents and the app's own
    buttons: what the person does in the app is not held to a scope an agent asked for."""
    scope = str(gateway.work_scope or "")
    from .local_caller import ASKED_BY_PERSON
    from .neyvia_agentview import AGENT_CLIENT
    if scope.startswith(("http-owner:", "claude-")) and ASKED_BY_PERSON.get() is True and AGENT_CLIENT.get() is None:
        return None
    return in_force(getattr(gateway, "permission_root", gateway.work_root), gateway.root, scope)


def _inside(path, folders, project):
    from .caller_paths import on_other_server
    if on_other_server(path, lambda: [project, *folders]):  # judged before the first look, which signs in there
        return False
    target = Path(project) / str(path)
    target = target.resolve()
    for folder in folders:
        if folder == "*":
            return True
        try:
            # Stored folders were resolved when proposed/edited. Resolving them
            # again would let a replaced directory symlink widen the grant.
            target.relative_to(Path(folder))
            return True
        except ValueError:
            pass
    return False


def refusal(root, *, project, subject, tool, arguments=None, resource_app=None):
    """None means no scope or in scope. Legacy grants are always checked separately."""
    if tool in CONTROL_TOOLS or tool in TRANSPORT_TOOLS:
        return None
    row = in_force(root, project, subject)
    if row is None:
        return None
    if row["state"] == "lost":
        return ("The saved limits for this chat were damaged, so Neyvia's tools wait for the person: in Settings, Privacy, Access agents "
                "asked for, they can allow every chat from before, or a new request of this chat.")
    if row["state"] != "approved":
        return "Permission scope is " + row["state"] + ". Review a new proposal in Settings → Privacy."
    scope = row["scope"]
    args = arguments or {}
    if tool not in scope["tools"]:
        return "The approved scope does not include tool " + tool + "."
    # Arbitrary code can ignore path/host arguments. Never pretend to sandbox it.
    if tool in {"terminal.exec", "python.kernel", "neyvia.prove"}:
        command = args.get({"terminal.exec": "command", "python.kernel": "code", "neyvia.prove": "check"}[tool])
        if not isinstance(command, str) or command not in scope["commands"]:
            return "This exact command was not approved. Propose it before running."
        if any(scope[key] != ["*"] for key in ("folders", "network", "apps")):
            return "Arbitrary code needs unrestricted folders, network and apps; Neyvia cannot sandbox this command."
        from .owner_trust import still_asks
        asks = still_asks({"command": command, "category": "command"}, str(project))
        if asks:
            return "This action still needs separate owner approval (" + asks + "); a scope grant does not cover it."
        return None
    if tool in {"workspace.read", "workspace.search", "workspace.write", "workspace.patch", "workspace.edit"}:
        paths = [args.get("path") or args.get("directory") or "."]
        for key in ("from", "to", "source", "destination"):
            if args.get(key):
                paths.append(args[key])
        from .owner_trust import still_asks
        asks = still_asks({"files": paths}, str(project))
        if asks:
            return "This file needs separate owner approval (" + asks + "); a scope grant does not cover it."
        if any(not _inside(path, scope["folders"], project) for path in paths):
            return "The target folder is outside the approved folders."
        if tool in {"workspace.write", "workspace.patch", "workspace.edit"}:
            from .native_access import in_control_folder
            for path in paths:
                resolved = (Path(project) / path).resolve()
                try:
                    parts = resolved.relative_to(Path(project).resolve()).parts
                except ValueError:
                    parts = resolved.parts
                if in_control_folder(parts):
                    return "Permission, host and Git control files cannot be edited through a modular grant."
        return None
    if tool.startswith("neyvia.nativeapp."):
        if any(scope[key] != ["*"] for key in ("folders", "network")):
            return "Native applications need unrestricted folders and network; Neyvia cannot sandbox their process."
        app = args.get("app") if tool == "neyvia.nativeapp.open" else resource_app
        if app not in {"Microsoft Word", "Microsoft Excel", "Microsoft PowerPoint"}:
            return "This application cannot be verified under a modular scope; shell apps also execute commands."
        if app not in scope["apps"] and "*" not in scope["apps"]:
            return "The application is outside the approved apps."
        return None
    if tool in {"web.fetch", "web.search"}:
        url = args.get("url")
        if tool == "web.search":
            return "Search uses provider-selected hosts; approve an unrestricted network to search." if scope["network"] != ["*"] else None
        host = urlsplit(str(url or "")).hostname
        if not host or host.lower() not in scope["network"] and "*" not in scope["network"]:
            return "The network host is outside the approved network choices."
        return None
    # No guessed resource extraction for composite workflows, connectors or native apps.
    # Their own guarded authority still applies when owner explicitly selects all resources.
    if any(scope[key] != ["*"] for key in ("folders", "network", "apps")):
        return "Neyvia cannot verify this tool's resources against a restricted scope. Choose a supported scoped tool."
    return None


def gateway_check(gateway, tool, arguments):
    from .tool_doors import door_of
    if door_of(tool):
        return  # the exact tool a door calls is checked here under its own name
    root = getattr(gateway, "permission_root", gateway.work_root)
    app = None
    row = _binding(gateway)
    if row is None:
        return
    if row["state"] == "approved" and tool.startswith("neyvia.nativeapp.") and tool != "neyvia.nativeapp.open":
        session = gateway.native.native_applications.list_sessions({"sessionId": (arguments or {}).get("sessionId")}).get("session")
        app = session.get("app") if session else None
    reason = refusal(root, project=gateway.root, subject=str(gateway.work_scope or ""),
                     tool=tool, arguments=arguments, resource_app=app)
    if reason and row["state"] == "lost":
        raise PermissionError(reason)  # nothing the agent did wrong
    if reason:
        from .agent_maturity import record
        digest = hashlib.sha256(json.dumps([arguments, reason], sort_keys=True, default=str).encode()).hexdigest()[:24]
        event = "refusal:" + row["id"] + ":" + tool + ":" + str(row["revision"]) + ":" + digest
        subjects = ["agent:" + subject_key(str(gateway.work_scope))]
        model = host_model(gateway)
        if model:
            subjects.append("model:" + model)
        for subject in subjects:
            record(root, subject, event, "refused", reason)
        raise PermissionError(reason)


@contextmanager
def resource_context(gateway):
    row = _binding(gateway)
    token = NETWORK_SCOPE.set(row["scope"]["network"] if row else None)
    try:
        yield
    finally:
        NETWORK_SCOPE.reset(token)


def network_request(url):
    hosts = NETWORK_SCOPE.get()
    if hosts is not None:
        host = urlsplit(url).hostname
        if not host or "*" not in hosts and host.lower() not in hosts:
            raise PermissionError("The network host is outside the approved network choices.")


def network_opener():
    """Constrain every redirect before it is followed, preserving system proxy/TLS handlers."""
    import urllib.request
    from .outgoing import opener
    class ScopedRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, request, fp, code, msg, headers, newurl):
            network_request(newurl)
            return super().redirect_request(request, fp, code, msg, headers, newurl)
    return opener(ScopedRedirect())


def attach(registry, spec_type):
    """Discoverable model surface. Approval and outcome recording are deliberately absent."""
    definitions = [
        ("neyvia.permissions.propose", "Ask the owner for a permission scope before risky work. Asking gives nothing and takes nothing away: until the owner allows it in Settings > Privacy, what you could do before stays as it was. Once allowed, only what the scope names works, and when it ends or is stopped everything else stays refused until another is allowed.",
         {"scope": {"type": "object", "properties": {**{axis: {"type": "array", "items": {"type": "string"}, "maxItems": 100} for axis in AXES},
                    "durationMinutes": {"type": "integer", "minimum": 1, "maximum": 1440}}, "additionalProperties": False},
          "reason": {"type": "string", "minLength": 1, "maxLength": 2000}}, ["reason"]),
        ("neyvia.permissions.status", "Read your proposed and granted permissions and revocation history: current is your newest request, inForce the approved scope that binds you now.", {}, []),
        ("neyvia.permissions.check", "Check whether an action fits your modular scope without executing it. Existing mode/grant checks still apply.",
         {"tool": {"type": "string"}, "arguments": {"type": "object"}}, ["tool"]),
        ("neyvia.maturity.status", "Read your measured maturity, outcome reasons and proposed defaults. Levels confer no authority.", {}, []),
    ]
    for name, description, properties, required in definitions:
        registry._specs[name] = spec_type(name=name, description=description, category="permissions",
                                        input_schema={"type": "object", "properties": properties, "required": required,
                                                      "additionalProperties": False}, mutability_class="none")
        registry._handlers[name] = _unbound_call


def _unbound_call(args):
    raise PermissionError("Permission tools require a host-bound gateway")


def model_call(gateway, tool, args):
    root, project, subject = getattr(gateway, "permission_root", gateway.work_root), gateway.root, subject_key(str(gateway.work_scope or ""))
    if not subject:
        raise PermissionError("Permission proposals need a host-bound chat identity")
    if tool == "neyvia.permissions.propose":
        return {"ok": True, "proposal": propose(root, project=project, subject=subject, model=host_model(gateway), **args),
                "message": "Waiting for the owner in Settings → Privacy → Access agents asked for. Until then your permissions stay as they were."}
    if tool == "neyvia.permissions.status":
        return {"ok": True, **snapshot(root, project=project, subject=subject), "current": current(root, project, subject),
                "inForce": in_force(root, project, subject)}
    if tool == "neyvia.permissions.check":
        row = in_force(root, project, subject)
        reason = refusal(root, project=project, subject=subject, **args)
        return {"ok": True, "withinScope": reason is None, "reason": reason or "Within the modular scope; existing grants still apply.",
                "scopeId": row["id"] if row else None, "scopeState": row["state"] if row else "legacy"}
    from .agent_maturity import defaults, status
    model = host_model(gateway)
    model_summary = status(root, "model:" + model)["agents"][0] if model else None
    if model_summary:
        model_summary = {key: model_summary[key] for key in ("subject", "level", "label", "points", "counts")}
    return {"ok": True, **status(root, "agent:" + subject),
            "model": model_summary,
            "defaults": defaults(root, "agent:" + subject, project, model)}


def host_model(gateway):
    """Attribute to the model admitted by the host, never a tool's asserted model name."""
    root = getattr(gateway, "permission_root", gateway.work_root)
    run = host_run(root, getattr(gateway, "cl_task_id", ""))
    if run:
        return str(run.get("model") or "")
    return str(getattr(gateway, "maturity_model", ""))


def host_run(root, run_id):
    path = Path(root) / ".agent_control" / "connected_chats.sqlite3"
    if run_id and path.is_file():
        db = sqlite3.connect(path)
        try:
            row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
        finally:
            db.close()
        if row:
            return json.loads(row[0])
    return None


def device_refusal(root, command):
    """An existing signature never overrides scope revocation while a device command queues."""
    subject = str(command["session_id"] or "")
    if not in_force(root, None, subject):
        return None
    run = host_run(root, command["run_id"])
    if not run or subject_key(str(run.get("sessionId") or "")) not in _chat_ids(root, subject) or not run.get("workspaceRoot"):
        return "The device command cannot be bound to its scoped chat and project."
    return refusal(root, project=run["workspaceRoot"], subject=subject,
                   tool="native.device.commands.enqueue", arguments=json.loads(command["arguments_json"]))


def approval_refusal(root, project, subject, pending):
    row = in_force(root, project, subject)
    if row is None or row["state"] == "lost":  # lost: the person answers each card themselves (see limits_lost)
        return None
    tool = str(pending.get("tool") or "")
    args = {"command": pending.get("command"), "path": pending.get("blockedPath")}
    if pending.get("command"):
        tool = "terminal.exec"
    elif pending.get("category") in {"edit", "read"}:
        tool = "workspace.write" if pending["category"] == "edit" else "workspace.read"
    paths = pending.get("files") or [args.get("path")]
    for path in paths:
        reason = refusal(root, project=project, subject=subject, tool=tool, arguments={**args, "path": path})
        if reason:
            return reason
    return None


def limits_lost(root, project, subject) -> bool:
    """Nobody can tell what this chat was allowed: no saved mode or rule may answer a card for the person."""
    row = in_force(root, project, subject)
    return row is not None and row["state"] == "lost"


def owner_command(root, payload):
    action = payload.get("action")
    if action in {"scope_edit", "scope_approve", "scope_revoke", "scope_time"}:
        return {"ok": True, **change(root, payload)}
    if action == "scope_list":
        from .agent_maturity import status
        return {"ok": True, "stateRoot": str(Path(root).resolve()), **snapshot(root), "maturity": status(root)}
    if action == "maturity_regression":
        # Explicit owner observation is labelled as such. No endpoint can manufacture success.
        from .agent_maturity import record, status
        kind = payload.get("kind")
        if kind not in {"rollback", "correction"}:
            raise ValueError("Only owner-observed rollback or correction may be recorded here")
        if any(not isinstance(payload.get(key), str) or not payload[key].strip() for key in ("subject", "source", "reason")):
            raise ValueError("Choose an agent/model, an outcome source and a plain reason")
        known = {agent["subject"] for agent in status(root)["agents"]}
        if payload["subject"] not in known:
            raise ValueError("Choose an agent or model with measured work")
        record(root, payload["subject"], "owner:" + kind + ":" + payload["source"], kind,
               "Owner report: " + payload["reason"])
        return {"ok": True, "maturity": status(root)}
    raise ValueError("Unknown permission or maturity action")


def require_supported_runtime(root, project, subject, app, model=None):
    """External Full/Danger runtimes bypass per-action approval; never claim containment there."""
    supported = app == "neyvia"
    if supported and model:
        from .connected_sessions.neyvia_options import is_native, parse_route_id
        route = parse_route_id(model)
        supported = route is None or is_native(route[0])
    row = None if supported else in_force(root, project, subject)
    if row is not None and row["state"] != "lost":  # lost: the chat goes on, and Neyvia's tools refuse in it
        raise PermissionError("This chat has a modular permission scope. Continue in Neyvia Native, where every tool is checked; "
                              "this external runtime cannot enforce its folders, network and apps.")
