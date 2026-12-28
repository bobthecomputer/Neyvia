"""Private, revocable credentials for an already admitted connected run.

Only trusted host code may call ``issue``.  A run id obtained from a client,
environment variable or prompt is not evidence that the caller owns the run.
This module never stores the bearer secret, only its digest.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .connected_sessions.authors import Sender
from .state_recovery import database_address, mend, once_more

_credential = ContextVar("agent_call_credential", default=None)
_read: dict[str, str] = {}  # what this worker's own binding file last held


@contextmanager
def credential_scope(secret: str):
    """Bind a host-delivered secret to this execution context, not a prompt."""
    marker = _credential.set(secret)
    try:
        yield
    finally:
        _credential.reset(marker)


def current_credential():
    credential = _credential.get()
    if credential is not None:
        return credential
    path = os.environ.get("NEYVIA_AGENT_BINDING_FILE")
    if not path:
        if os.environ.get("NEYVIA_AGENT_BINDING_REQUIRED"):
            raise ValueError("Agent binding channel is required")
        return None
    try:
        secret = Path(path).read_text(encoding="ascii")
    except FileNotFoundError as exc:
        # The file lies in the project, and the agent's own `git clean` takes it away in the middle of a turn. What it held
        # is still this turn's credential; after the turn the service has revoked it and refuses it like any other.
        if os.environ.get("NEYVIA_AGENT_BINDING_REQUIRED") and _read.get(path):
            return _read[path]
        # A harness chat Neyvia starts is told its file before the host issues the turn's credential
        # (connected_binding); until then, or when its mode never becomes a grant, it keeps the owner channel.
        if os.environ.get("NEYVIA_AGENT_BINDING_REQUIRED"):
            raise ValueError("Agent binding channel is unavailable") from exc
        return None
    except (OSError, UnicodeError) as exc:
        raise ValueError("Agent binding channel is unavailable") from exc
    if not secret:
        raise ValueError("Agent binding channel is empty")
    _read[path] = secret
    return secret


def _path(root):
    return Path(root).resolve() / ".agent_control" / "connected_chats.sqlite3"


def _project(path):
    if not path:
        raise ValueError("A stored project root is required for agent provenance")
    return os.path.normcase(str(Path(path).expanduser().resolve()))


def _snapshot(row, session_id, project):
    if not row:
        raise ValueError("Agent run is not recorded")
    record = json.loads(row[1])
    app = record.get("app")
    from .connected_sessions.registry import HARNESS_APPS, parse_session_id
    parsed = parse_session_id(session_id)
    catalog_source = isinstance(app, str) and app in HARNESS_APPS and parsed is not None and parsed[0] == app
    from .connected_binding import CONNECTED_LAUNCH_APPS, SOURCE as CONNECTED_SOURCE, normalize_mode
    authority = record.get("nativeAuthority")
    # A signed-in harness chat Neyvia started and controls (Paul, 2 Dec 2026): its own recorded mode, never read-only only.
    connected_launch = (isinstance(app, str) and app in CONNECTED_LAUNCH_APPS and parsed is not None and parsed[0] == app
                        and isinstance(authority, dict) and authority.get("source") == CONNECTED_SOURCE)
    if (row[0] not in {"running", "waiting_approval", "waiting_input"}
            or record.get("state") != row[0] or record.get("stopSource")
            or record.get("sessionId") != session_id or (app != "neyvia" and not catalog_source and not connected_launch)
            or _project(record.get("workspaceRoot")) != _project(project)):
        raise ValueError("Agent run is stopped or outside the requested scope")
    # Bind the actual stored grant fields, not model-provided values.  Mutable
    # tool-scope refusal receipts are not grants and are deliberately omitted.
    scope = record.get("toolScope")
    scope = ({k: scope.get(k) for k in ("name", "tools", "app", "permissionMode")}
             if isinstance(scope, dict) else scope)
    if (not isinstance(authority, dict)
            or authority.get("source") != (CONNECTED_SOURCE if connected_launch else "native-launch-v1")
            or authority.get("permissionMode") not in {"read-only", "workspace", "full-access"}
            or type(authority.get("allowMutations")) is not bool
            or not isinstance(authority.get("mutationTools"), list)
            or any(not isinstance(name, str) for name in authority["mutationTools"])
            or not authority.get("executionRoot")):
        raise ValueError("The trusted launch did not record effective native authority")
    grants = {"permissionMode": record.get("permissionMode"), "toolScope": scope,
              "options": record.get("options"), "nativeAuthority": authority}
    if catalog_source:
        if (record.get("permissionMode") != "read-only" or authority["permissionMode"] != "read-only"
                or authority["allowMutations"] or authority["mutationTools"]):
            raise ValueError("Catalog CLI tool bindings are read-only")
        grants["sourceHarness"] = app  # A changed source invalidates the channel too.
    if connected_launch:
        if authority["permissionMode"] != normalize_mode(record.get("permissionMode")):
            raise ValueError("The connected chat's authority does not match its recorded mode")
        grants["sourceHarness"] = app
    return hashlib.sha256(json.dumps(grants, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode()).hexdigest()


@once_more(lambda state_root, **_: _path(state_root))
def issue(state_root, *, run_id, session_id, project):
    """Issue for a host-selected stored run; caller must own the launch seam.

    ``project`` and ``session_id`` come from the trusted adapter's launch, not
    an HTTP body or the worker. Missing persisted project/session fails closed.
    """
    path = _path(state_root)
    if not path.is_file():
        raise ValueError("Connected run store is unavailable")
    secret = secrets.token_urlsafe(32)
    digest = hashlib.sha256(secret.encode("ascii")).hexdigest()
    with sqlite3.connect(path, timeout=10) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT state, data FROM connected_session_runs WHERE run_id=?", (run_id,)).fetchone()
        grants = _snapshot(row, session_id, project)
        db.execute("CREATE TABLE IF NOT EXISTS agent_call_bindings (digest TEXT PRIMARY KEY, run_id TEXT NOT NULL, "
                   "session_id TEXT NOT NULL, project TEXT NOT NULL, grants TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL)")
        from .agent_host_history import prepare_origin
        prepare_origin(state_root, db=db, run_id=run_id, grant_digest=grants,
            native_binding=json.loads(row[1]).get('nativeExecutionBinding'),
            prior_bindings=db.execute('SELECT count(*) FROM agent_call_bindings WHERE run_id=?', (run_id,)).fetchone()[0])
        db.execute("INSERT INTO agent_call_bindings VALUES (?, ?, ?, ?, ?, 0, ?)",
                   (digest, run_id, session_id, _project(project), grants, time.time()))
    return secret


def validate(state_root, secret, *, project=None, is_live, again=True):
    """Return a server-constructed sender and stored grants, or refuse.

    The ingress must enforce these grants for every action, including nested CL
    actions. A valid identity alone does not confer owner authority.
    """
    if not isinstance(secret, str) or not secret or len(secret) > 256:
        raise ValueError("Invalid agent credential")
    try:
        digest = hashlib.sha256(secret.encode("ascii")).hexdigest()
    except UnicodeEncodeError as exc:
        raise ValueError("Invalid agent credential") from exc
    path = _path(state_root)
    if not path.is_file():
        raise ValueError("Connected run store is unavailable")
    try:
        with sqlite3.connect(path, timeout=10) as db:
            row = db.execute("SELECT run_id, session_id, project, grants, revoked FROM agent_call_bindings WHERE digest=?", (digest,)).fetchone()
            if not row or row[4] or (project is not None and row[2] != _project(project)):
                raise ValueError("Invalid or revoked agent credential")
            # Stop requests are also held in the broker's live object and may
            # precede a durable state transition. Never rely on SQLite alone.
            if not callable(is_live) or not is_live(row[0], row[1]):
                raise ValueError("Agent run is no longer live")
            run = db.execute("SELECT state, data FROM connected_session_runs WHERE run_id=?", (row[0],)).fetchone()
            if _snapshot(run, row[1], row[2]) != row[3]:
                raise ValueError("Agent run grants changed")
            record = json.loads(run[1])
        from .danger_access import mode_now, over
        ended = over(state_root, record)
    except sqlite3.Error as exc:
        if again and mend(path, exc):  # looked up once more in what could be kept: one that is not there any more is refused
            return validate(state_root, secret, project=project, is_live=is_live, again=False)
        raise ValueError("Agent credential store unavailable") from exc
    return Sender("agent", row[1], "neyvia-run:" + row[0]), {
        "permissionMode": record.get("permissionMode"), "toolScope": record.get("toolScope"),
        "options": record.get("options"), "runId": row[0], "project": row[2],
        "grantDigest": row[3], "sessionId": row[1], "nativeAuthority": record["nativeAuthority"],
        "taskText": record.get("taskText") or "",
        # Its full access came from Danger mode, which is off by now: from here on its calls get no more than this.
        "narrowedTo": mode_now(state_root, record) if ended else None,
        "nativeExecutionBinding": read_native_binding(state_root, row[0]) if record.get('nativeExecutionBinding') is not None else None}


@once_more(lambda state_root, *_: _path(state_root))
def read_native_binding(state_root, run_id):
    """Read a dual-persisted Native association, not a grant or liveness claim."""
    from .chat_run_control import _run_path
    path = _path(state_root)
    with sqlite3.connect(database_address(path), uri=True, timeout=10) as db:
        found = db.execute('SELECT data FROM connected_session_runs WHERE run_id=?', (run_id,)).fetchone()
    record = json.loads(found[0]) if found else None
    binding = record.get('nativeExecutionBinding') if isinstance(record, dict) else None
    keys = {'schema', 'runId', 'sessionId', 'nativeTurnId', 'nativeTokenDigest', 'nativeStartedAt',
            'nativeOwnerPid', 'nativeOwnerStartedAt', 'stateRoot', 'projectRoot'}
    if (not isinstance(binding, dict) or set(binding) != keys or binding.get('schema') != 'neyvia.native-broker-binding.v1'
            or binding.get('runId') != run_id or record.get('runId') != run_id or record.get('app') != 'neyvia'
            or not all(isinstance(binding.get(k), str) and binding[k] for k in
                       ['runId', 'sessionId', 'nativeTurnId', 'nativeTokenDigest', 'stateRoot', 'projectRoot'])
            or binding['sessionId'] != record.get('sessionId') or Path(binding['stateRoot']).resolve() != Path(state_root).resolve()
            or _project(binding['projectRoot']) != _project(record.get('workspaceRoot'))):
        raise ValueError('The run has no complete canonical Native association')
    native_path = _run_path(Path(state_root), binding['nativeTurnId'])
    if native_path.is_symlink() or native_path.stat().st_size > 256 * 1024:
        raise ValueError('Native association registration is invalid')
    native = json.loads(native_path.read_text(encoding='utf-8'))
    token = native.get('token') if isinstance(native, dict) else None
    if (not isinstance(native, dict) or native.get('turnId') != binding['nativeTurnId']
            or native.get('brokerRunBinding') != binding or not isinstance(token, str)
            or hashlib.sha256(token.encode('ascii')).hexdigest() != binding['nativeTokenDigest']
            or native.get('startedAt') != binding['nativeStartedAt'] or native.get('processId') != binding['nativeOwnerPid']
            or native.get('processStartedAt') != binding['nativeOwnerStartedAt']):
        raise ValueError('Native and broker execution registrations do not agree')
    expected = native.get('codexInventoryExpected')
    if expected is not None and (not isinstance(expected, dict) or expected.get('sessionId') != binding['sessionId'].rsplit(':', 1)[-1]):
        raise ValueError('Native provider session differs from its broker binding')
    return dict(binding)


@once_more(lambda state_root, *_: _path(state_root))
def revoke_run(state_root, run_id):
    """Revoke every credential of a run that is being stopped."""
    with sqlite3.connect(_path(state_root), timeout=10) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_call_bindings'").fetchone():
            db.execute("UPDATE agent_call_bindings SET revoked=1 WHERE run_id=?", (run_id,))


@once_more(lambda state_root, *_: _path(state_root))
def revoke(state_root, secret):
    """Revoke a credential without recording the bearer secret."""
    digest = hashlib.sha256(secret.encode("ascii")).hexdigest()
    with sqlite3.connect(_path(state_root), timeout=10) as db:
        db.execute("UPDATE agent_call_bindings SET revoked=1 WHERE digest=?", (digest,))
