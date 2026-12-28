"""Own grants for harness chats Neyvia starts and controls.

A Codex chat Neyvia starts runs Neyvia's tools in its own process. Without a credential every forwarded call landed on
the owner channel, whose outside-harness keep-outs refused the agent browser (external_action tools) even in a chat
the person had set to Full access. Each turn now gets the same kind of host-issued, revocable credential a native
Neyvia chat gets (agent_call_binding), bound to the chat's own recorded permission mode and folder:

- the broker's live run is the only source of the session, folder and mode (never the model, a header or the child);
- the secret goes to a file the chat's tool process reads on every call (NEYVIA_AGENT_BINDING_FILE); one stable file per
  chat, so a tool process Codex keeps across turns reads the new turn's secret;
- the run's end revokes it (connected_sessions.runs), and the ingress checks the run is still live on every call.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

# Harness apps whose Neyvia-started chats get their own grants. Each adapter passes the binding file to its Neyvia tool
# server and calls issue_when_ready: Codex (its gateway's env), Claude Code and OpenCode (the turn's environment, which
# their Neyvia tool server inherits; plugins/neyvia-core/mcp/neyvia_mcp.agent_binding sends it).
CONNECTED_LAUNCH_APPS = frozenset({"codex", "claude-code", "opencode"})
SOURCE = "connected-launch-v1"
MODES = ("read-only", "workspace", "full-access")
# Codex records its own names (ask/auto/full; the gateway maps them the same way, chat_gateway_config), Claude Code
# its CLI names. Only modes that already let the chat change things become a grant (GRANTED); an asking or planning
# chat keeps the route it had, so nothing it could do before is taken away.
_ALIASES = {"ask": "read-only", "auto": "workspace", "full": "full-access", "workspace-write": "workspace",
            "danger-full-access": "full-access", "bypassPermissions": "full-access", "acceptEdits": "workspace",
            "default": "read-only", "manual": "read-only", "plan": "read-only"}
GRANTED = ("workspace", "full-access")


def normalize_mode(mode):
    mode = _ALIASES.get(str(mode or ""), mode)
    return mode if mode in MODES else None


def _directory(state_root) -> Path:
    return Path(state_root).resolve() / ".agent_control" / "agent-bindings"


def binding_file(state_root, session_id: str | None, run_id: str) -> Path:
    """The chat's stable credential file: the one its first turn used when known, else one named after the chat."""
    directory = _directory(state_root)
    if session_id:
        try:
            saved = json.loads((directory / "index.json").read_text(encoding="utf-8")).get(session_id)
        except (OSError, ValueError, AttributeError):
            saved = None
        if isinstance(saved, str) and Path(saved).parent == directory:
            return Path(saved)
    key = session_id or ("codex-run:" + run_id)
    return directory / (hashlib.sha256(key.encode("utf-8")).hexdigest()[:24] + ".secret")


def _remember(state_root, session_id: str, path: Path) -> None:
    directory = _directory(state_root)
    index = directory / "index.json"
    try:
        rows = json.loads(index.read_text(encoding="utf-8"))
        rows = rows if isinstance(rows, dict) else {}
    except (OSError, ValueError):
        rows = {}
    if rows.get(session_id) == str(path):
        return
    rows[session_id] = str(path)
    temp = index.with_suffix(".tmp")
    temp.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    os.replace(temp, index)


def _write_secret(path: Path, secret: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    fd = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write(secret)
    os.replace(temp, path)


def _authority(state_root, project: str, mode: str) -> dict:
    from .native_access import FULL_ACCESS_DENIED, mutation_tools_for_mode
    if mode == "full-access":
        # As a native chat's launch (warm_sessions.launch_agent_binding): freeze the execution and host registries
        # now, so later registrations do not widen this turn.
        from .native_tools import NativeToolRegistry
        names = set(NativeToolRegistry(Path(project))._specs)
        names.update(name for name in NativeToolRegistry(Path(state_root))._specs if name.startswith("neyvia."))
        tools = names - FULL_ACCESS_DENIED
    else:
        tools = set(mutation_tools_for_mode(mode))
    return {"source": SOURCE, "permissionMode": mode, "allowMutations": mode != "read-only",
            "mutationTools": sorted(tools), "executionRoot": str(Path(project).resolve())}


def adapter_matches(run) -> bool:
    """A live run of a wired harness adapter whose credential this module issued."""
    from .connected_sessions.claude import ClaudeAdapter
    from .connected_sessions.codex import CodexAdapter
    from .connected_sessions.opencode import OpenCodeAdapter
    adapter = getattr(run, "adapter", None)
    return (isinstance(adapter, (CodexAdapter, ClaudeAdapter, OpenCodeAdapter)) and run.data.get("app") == adapter.app
            and run.data.get("app") in CONNECTED_LAUNCH_APPS
            and (run.data.get("nativeAuthority") or {}).get("source") == SOURCE)


def issue(state_root, run_id: str, path: Path, *, wait_seconds: float = 60.0) -> str | None:
    """Issue this turn's credential once the broker knows the run's chat; None when the run ended or is not one."""
    from .agent_call_binding import issue as issue_secret
    from .connected_sessions.broker import broker_for
    broker = broker_for(state_root)
    deadline = time.monotonic() + wait_seconds
    while True:
        with broker._lock:
            run = broker._live.get(run_id)
            if run is None or run.terminal or run.stop_requested:
                return None
            data = run.data
            session_id, project, recorded = data.get("sessionId"), data.get("workspaceRoot"), data.get("permissionMode")
        if session_id and project:
            break
        if time.monotonic() > deadline:
            return None
        time.sleep(0.1)
    mode = normalize_mode(recorded)
    if data.get("app") not in CONNECTED_LAUNCH_APPS or mode not in GRANTED or data.get("toolScope"):
        # A look-only delegated turn (toolScope) keeps its narrower profile.
        return None   # an unknown mode never becomes a grant; the chat keeps the owner channel's narrower rules
    authority = _authority(state_root, project, mode)
    with broker._lock:
        live = broker._live.get(run_id)
        if (live is None or live.terminal or live.stop_requested or live.data.get("sessionId") != session_id
                or Path(live.data.get("workspaceRoot") or "").resolve() != Path(project).resolve()
                or live.data.get("permissionMode") != recorded):
            return None
        if live.data.get("nativeAuthority") not in (None, authority):
            raise ValueError("Connected chat authority changed within the turn")
        live.data["nativeAuthority"] = authority
        broker._persist(live)
        secret = issue_secret(state_root, run_id=run_id, session_id=session_id, project=project)
        if live.stop_requested:  # stopped while it was made: whoever stopped it may have looked before it was there
            from .agent_call_binding import revoke
            revoke(state_root, secret)
            return None
    _write_secret(path, secret)
    _remember(state_root, session_id, path)
    return secret


def _close_when_ended(state_root, run_id: str, path: Path, secret: str) -> None:
    """As a native turn's launch seam does: when the turn ends, revoke its credential and remove its file (only if
    it still holds this turn's secret). Calls in between are also refused by the ingress's live-run check."""
    from .agent_call_binding import revoke
    from .connected_sessions.broker import broker_for
    broker = broker_for(state_root)
    while True:
        with broker._lock:
            run = broker._live.get(run_id)
            if run is None or run.terminal or run.stop_requested:
                break
        time.sleep(1.0)
    try:
        if path.read_text(encoding="ascii") == secret:
            path.unlink()
    except (OSError, UnicodeError):
        pass
    revoke(state_root, secret)


def issue_when_ready(state_root, run_id: str, path: Path) -> None:
    """Issue in the background: the turn starts at once and its first tool call follows a model step."""
    def work():
        try:
            secret = issue(state_root, run_id, path)
            if secret:
                _close_when_ended(state_root, run_id, path, secret)
        except Exception as exc:  # noqa: BLE001 - without a credential the chat keeps the owner channel's rules
            from .connected_sessions.broker import broker_for
            broker = broker_for(state_root)
            with broker._lock:
                run = broker._live.get(run_id)
                if run is not None:
                    run.data["bindingError"] = str(exc)[:300]
    threading.Thread(target=work, name="connected-binding-" + run_id[:12], daemon=True).start()
