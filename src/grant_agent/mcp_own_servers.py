"""The person's own list of tool servers (MCP): one file in Neyvia's own folder, used in every chat.

A chat can only propose a server. The person sees the exact command or address on a card and says yes in their own window;
only then is it saved, and only a chat that uses it starts it. A key is named on the card and typed in by the person, so it
never goes through a chat.

A chat without a project works in Neyvia's own folder and could write this file itself. So a server that appears in it in
another way is started only after the same yes. What stood there when this version first ran is used as before.
"""
from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import shlex
import threading
import uuid
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

FILES = ("mcp_broker.json", "mcp_servers.json")  # the first one that exists is the list
ASKED = "mcp-server:"  # a proposal of a chat, in the approvals
WATCHED = "mcp.own-servers.watched"  # set once: from then on a server that is new in the file needs a yes
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,39}")
_SECRET = re.compile(r"key|token|secret|password|passwd|auth|credential", re.IGNORECASE)  # a setting that can only be a key
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_lock = threading.RLock()
_brokers: dict[str, Any] = {}


def home_for(root: str | Path) -> Path:
    """Neyvia's own folder for somebody who works in ``root``: the person's list lies there."""
    from .native_access import own_state_root
    from .ui_command_bus import state_root
    return Path(own_state_root() or state_root(Path(root))).resolve()


def file_of(home: Path) -> Path:
    places = [home / ".agent_control" / name for name in FILES]
    return next((path for path in places if path.is_file()), places[-1])


def read(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))  # Windows' Notepad can put a mark in front
    except ValueError as exc:
        raise ValueError(f"Neyvia cannot read the list of tool servers in {path}: {exc}. Correct that place in the file.") from None
    if not isinstance(payload, dict):
        raise ValueError(f"Neyvia cannot read the list of tool servers in {path}: it has to be an object with \"mcpServers\".")
    return payload


def _on_the_web(raw: dict[str, Any]) -> bool:
    from .mcp_broker import _transport_kind
    return _transport_kind(raw) != "stdio" and bool(raw.get("url"))


def missing_keys(raw: dict[str, Any]) -> list[str]:
    """The keys this server was added with that nobody has filled in yet."""
    web = _on_the_web(raw)
    filled = raw.get("headers") if web else raw.get("env")
    filled = filled if isinstance(filled, dict) else {}
    named = raw.get("keys") if isinstance(raw.get("keys"), list) else []
    return [str(name) for name in named if not str(filled.get(name) or "").strip() and (web or not os.environ.get(str(name)))]


def started(raw: dict[str, Any], home: Path) -> str:
    """What is approved for a server of the list: its command and folder or its address, and the names of its settings. A
    setting counts with its value unless it is a named key and can only be one, because others (NODE_OPTIONS) decide what a
    program runs."""
    from .mcp_broker import _normalize_command
    keys = {str(name) for name in raw.get("keys") or []} if isinstance(raw.get("keys"), list) else set()
    web = _on_the_web(raw)  # as the broker sees it: an entry can name an address and still start its command
    said = raw.get("env") if not web else raw.get("headers") or raw.get("http_headers")
    said = {str(name): str(value) for name, value in said.items()} if isinstance(said, dict) else {}
    line = str(raw["url"]) if web else shlex.join(_normalize_command(raw)) + " in " + str(raw.get("cwd") or raw.get("workingDirectory") or home)
    if names := sorted(keys | said.keys()):
        line += " with " + ", ".join(names)
    if other := {name: value for name, value in said.items() if name not in keys or not _SECRET.search(name)}:
        line += f" ({hashlib.sha256(json.dumps(other, sort_keys=True).encode('utf-8')).hexdigest()[:8]})"
    return line


def _question(name: str) -> str:
    return f"Use the tool server \"{name}\" from your own list in "


def refusal(service: Any, home: Path, name: str, raw: dict[str, Any]) -> str | None:
    """Why this server of the person's list may not be started yet; None once it may."""
    from .project_commands import refusal as asks
    if not service.owner_bus().get(WATCHED, False):
        return None
    return asks(service, home, started(raw, home), _question(name),
                f"The tool server \"{name}\" is new in your list, so Neyvia starts it only after you approve it.",
                f"You declined the tool server \"{name}\".")


def _allow(service: Any, home: Path, name: str, raw: dict[str, Any]) -> None:
    from .project_commands import approve
    approve(service, home, started(raw, home), _question(name))


def watch(service: Any) -> None:
    """At the start of the service: from now on a server that somebody else puts into the list needs the person's yes. The
    ones that are there already were in use and stay so; each is listed with the person's answers, where it can be taken back."""
    from .mcp_broker import _servers_from_config
    bus, home = service.owner_bus(), Path(service.bus.root).resolve()
    if bus.get(WATCHED, False):
        return
    try:
        servers = _servers_from_config(read(file_of(home))) if file_of(home).is_file() else {}
    except (OSError, ValueError):
        servers = {}  # it could not be used either; once corrected, each of its servers asks
    for name, raw in servers.items():
        if raw.get("command") or raw.get("url"):
            _allow(service, home, name, raw)
    bus.put(WATCHED, True)


def _change(home: Path, change: Callable[[dict[str, Any]], Any]) -> Any:
    """Change the list in the form its file has, and write it whole. It can hold keys, so only this account may read it."""
    from .durability import _replace_complete_file
    with _lock:
        path = file_of(home).resolve()  # a link stays a link
        payload = read(path) if path.is_file() else {"mcpServers": {}}
        place = next((name for name in ("servers", "mcp_servers", "mcpServers") if isinstance(payload.get(name), (dict, list))), None)
        if place is None:
            place, payload["mcpServers"] = "mcpServers", {}
        rows = payload[place]
        if isinstance(rows, list):  # the short form, a list of names or of entries that carry their name
            rows = {str(item["name"]): {key: value for key, value in item.items() if key != "name"} if len(item) > 1 else {"configured": True}
                    if isinstance(item, dict) else {"configured": True, "transport": "unknown"}
                    for item in ({"name": item} if isinstance(item, str) else item for item in rows) if isinstance(item, dict) and item.get("name")}
            payload[place] = rows
        answer = change(rows)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
            _replace_complete_file(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return answer


def _windows_words(line: str) -> list[str]:
    """The words of a line as Windows people write them: a backslash is part of a path, and a quote may open inside a word,
    as in --root="C:\\My Files"."""
    if line.count('"') % 2:
        raise ValueError("No closing quotation")
    return [word.replace('"', "") for word in re.findall(r'(?:[^\s"]|"[^"]*")+', line)]


def _entry(args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The server a chat proposes, or a plain reason why it cannot be proposed like this."""
    from .task_memory import strip_secrets
    name, url = str(args.get("server") or "").strip(), str(args.get("url") or "").strip()
    command, rest = args.get("command"), args.get("args")
    if not _NAME.fullmatch(name) or name.lower() == "rea":
        raise ValueError("Give the server a short name of its own in server: letters, digits, spaces, - and _.")
    if rest is not None and not (isinstance(rest, list) and all(isinstance(item, (str, int, float)) for item in rest)):
        raise ValueError("args is a list of texts.")
    words = [str(item) for item in command] if isinstance(command, list) else [str(command or "").strip()]
    from .caller_paths import on_other_server
    if not rest and len(words) == 1 and " " in words[0] and (on_other_server(words[0], lambda: ()) or not Path(words[0]).is_file()):
        try:  # the whole line in one piece
            words = _windows_words(words[0]) if os.name == "nt" else shlex.split(words[0])
        except ValueError:
            raise ValueError("The command cannot be read: a quotation mark is not closed. Send the program in command and the rest in args.") from None
    words = [word for word in [*words, *map(str, rest or [])] if word]
    if bool(url) == bool(words):
        raise ValueError("Give either command (with args) for a program on this computer, or url for a web address.")
    keys = args.get("keys") or []
    if not isinstance(keys, list) or not all(isinstance(key, str) and _KEY.fullmatch(key) for key in keys):
        raise ValueError("keys is a list of names such as GITHUB_TOKEN, never their values. The person fills those in.")
    if url:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
            raise ValueError("url has to be a whole http or https address without a name and password in it.")
    if not all(word.isprintable() for word in [*words, url]):
        raise ValueError("The command holds a character that cannot be shown to the person, such as a line break.")
    if any(strip_secrets(text) != text for text in (shlex.join(words), url)):
        raise ValueError("This looks like it holds a key or a password. Leave it out and give its name in keys: the person fills it in "
                         "in Neyvia, and it never goes through a chat.")
    entry: dict[str, Any] = {"url": url} if url else {"command": words[0], "args": words[1:]}
    return name, {**entry, **({"keys": list(dict.fromkeys(keys))} if keys else {})}


def _same(raw: dict[str, Any], entry: dict[str, Any]) -> bool:
    from .mcp_broker import _normalize_command
    return (str(raw.get("url") or "") == str(entry.get("url") or "") and _normalize_command(raw) == _normalize_command(entry)
            and set(entry.get("keys") or []) <= {*(raw.get("keys") or []), *(raw.get("env") or {}), *(raw.get("headers") or {})})


def _listed(home: Path) -> dict[str, dict[str, Any]]:
    from .mcp_broker import _servers_from_config
    path = file_of(home)
    return _servers_from_config(read(path)) if path.is_file() else {}


def _taken(name: str) -> ValueError:
    return ValueError(f"There is already another tool server named \"{name}\" in the list. Choose another name.")


def propose(service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """A chat asks the person for a server. Nothing is saved or started here."""
    home = home_for(service.bus.root)
    name, entry = _entry(args)
    known = _listed(home).get(name)
    if known is not None:
        if not _same(known, entry):
            raise _taken(name)
        return {"ok": True, "status": "added", "server": name, "missingKeys": missing_keys(known),
                "message": f"\"{name}\" is in the person's list. Use op tools with this server to see what it can do."}
    key = ASKED + hashlib.sha256(json.dumps([str(home), name, entry], sort_keys=True).encode("utf-8")).hexdigest()
    line = entry.get("url") or shlex.join([entry["command"], *entry["args"]])
    shown = line if len(line) <= 500 else f"{line[:500]} ... and {len(line) - 500} more characters, see the details"
    needs = f" It needs {', '.join(entry['keys'])}, which you fill in yourself, never in a chat." if entry.get("keys") else ""
    what = (f"Neyvia adds this address to your tool servers, and chats can use it from then on: {shown} . What a chat asks its tools goes there."
            if entry.get("url") else
            f"Neyvia adds this command to your tool servers, and starts it when a chat uses it: {shown} . It runs on this computer "
            "outside the chat's limits, with everything you may do yourself.")
    refused = service.require_approval(key, f"Add the tool server \"{name}\"? {what}{needs}",
                                       {"server": name, "line": line, **entry}, always_ask=True, title=f"Add the tool server \"{name}\"?")
    if refused is None:  # a yes whose window could not save it itself
        _save(service, home, name, entry)
        return propose(service, args)
    return {**refused, "message": (
        "The person said no to this server. Nothing was added." if refused["status"] == "denied" else
        "The person now sees the exact command and decides in their own window. Nothing was saved or started yet. "
        "Make the same call again after they allow it.")}


def _save(service: Any, home: Path, name: str, entry: dict[str, Any]) -> None:
    def add(rows: dict[str, Any]) -> None:
        # Somebody can have put it there since the question, with a folder or settings the card did not show.
        if name in rows and not (isinstance(rows[name], dict) and started(rows[name], home) == started(entry, home)):
            raise _taken(name)
        rows.setdefault(name, entry)
    _change(home, add)
    _allow(service, home, name, entry)


def approve_and_save(service: Any, identity: str, asked: dict[str, Any]) -> dict[str, Any]:
    """The person's yes to a proposal, in their window, the bell or on the phone. It counts for this one server."""
    details = asked.get("details") or {}
    entry = {key: details[key] for key in ("url", "command", "args", "keys") if key in details}
    with service.lock:
        if asked.get("decision") == "decline":
            raise ValueError("This request was already declined")
        _save(service, Path(service.bus.root).resolve(), str(details["server"]), entry)  # first: a list that cannot be written leaves the question open
        answer = service._approve(identity)
        service.owner_bus().put("grant:" + asked["key"], False)
    return answer


# -- the person's own controls ---------------------------------------------------------------------

def owner_request(service: Any, body: dict[str, Any]) -> dict[str, Any]:
    """server-key fills in one key of a server, server-remove takes a server out of the list. Never for an agent."""
    if body.get("fromClick") is not True or body.get("byAgent") is True:
        raise ValueError("That is for the person to do, in Neyvia's own window")
    home, name = Path(service.bus.root).resolve(), str(body.get("id") or "")
    raw = _listed(home).get(name)
    if raw is None:
        raise ValueError(f"There is no tool server named \"{name}\" in your list.")
    if body["operation"] == "server-remove":
        from .project_commands import _folder_and_key
        _change(home, lambda rows: rows.pop(name, None))
        service.owner_bus().put("grant:" + _folder_and_key(home, started(raw, home))[1], False)
        return {"ok": True, "id": name, "removed": True}
    key, secret = str(body.get("key") or ""), str(body.get("secret") or "").strip()
    if _on_the_web(raw) and key.lower() == "authorization" and secret and " " not in secret:
        secret = "Bearer " + secret  # the key alone was pasted; this header also names its kind
    if key not in (raw.get("keys") or []):
        raise ValueError(f"\"{name}\" does not ask for a key with this name.")
    if not secret or not secret.isprintable():
        raise ValueError("Paste the whole key: it is one line of text.")

    def fill(rows: dict[str, Any]) -> None:
        rows[name].setdefault("headers" if _on_the_web(raw) else "env", {})[key] = secret
    from .project_commands import _folder_and_key, approved
    allowed = approved(service, home, started(raw, home))
    _change(home, fill)
    filled = _listed(home)[name]
    if allowed and started(filled, home) != started(raw, home):  # the value is the person's own, so their yes goes on with it
        _allow(service, home, name, filled)
        service.owner_bus().put("grant:" + _folder_and_key(home, started(raw, home))[1], False)
    return {"ok": True, "id": name, "missingKeys": missing_keys(filled)}


# -- the tool of a chat ----------------------------------------------------------------------------

DEFINITIONS = [
    ("connections.tool_server",
     "Tool servers (MCP) in every chat. op=add proposes one when the person asks for it: the person sees the exact command or address and "
     "decides in their own window, then it is there without a restart. op=list shows how each one stands and why one does not answer; "
     "op=tools finds tools on one, op=describe reads one tool's inputs, op=call runs it (a change asks the person first). "
     "Name the keys a server needs in keys, such as GITHUB_TOKEN; never send a key itself. Use whole paths in args.",
     {"op": {"type": "string", "enum": ["add", "list", "tools", "describe", "call"]},
      "server": {"type": "string", "description": "The server's short name"},
      "command": {"type": "string", "description": "add: the program, such as npx or uvx"},
      "args": {"type": "array", "items": {"type": "string"}, "description": "add: what follows the program"},
      "url": {"type": "string", "description": "add: the address of a server on the web, in place of command"},
      "keys": {"type": "array", "items": {"type": "string"},
               "description": "add: names of the settings (for url: of the headers) the person has to fill in"},
      "query": {"type": "string"}, "tool": {"type": "string"}, "arguments": {"type": "object"}}, ["op"]),
]


def broker_of(service: Any) -> Any:
    """The service's own one, so that the screen and the chats talk to the same running servers."""
    from .mcp_broker import McpOutboundBroker
    capabilities = getattr(service.backend, "capability_os", None)
    if hasattr(capabilities, "mcp_broker"):
        return capabilities.mcp_broker()
    root = str(service.bus.root)
    with _lock:
        if root not in _brokers:
            _brokers[root] = McpOutboundBroker(root, include_default_demo=False)
            atexit.register(_brokers[root].close)
        return _brokers[root]


def call(service: Any, args: dict[str, Any]) -> dict[str, Any]:
    op, server, tool = args.get("op"), str(args.get("server") or "").strip(), str(args.get("tool") or "").strip()
    if op == "add":
        return propose(service, args)
    broker = broker_of(service)
    if op == "list":
        shown = ("name", "standing", "reason", "toolCountCached", "missingKeys")
        return {"ok": True, "servers": [{key: row[key] for key in shown if row.get(key)} for row in broker.list_servers()],
                **({"error": broker.config_error} if broker.config_error else {})}
    if not server or op in {"describe", "call"} and not tool:
        raise ValueError("Name the server" + (" and its tool" if op in {"describe", "call"} else "") + ". op=list shows the servers.")
    if op == "call":
        from .mcp_broker import call_from_model
        from .progressive_tools import CALLER_APPROVES
        asks = CALLER_APPROVES.set(False)  # this tool has no "approved" of its own: a change asks in a Full-access chat too
        try:
            return call_from_model(broker, server, tool, args.get("arguments") if isinstance(args.get("arguments"), dict) else {})
        finally:
            CALLER_APPROVES.reset(asks)
    try:
        if op == "describe":
            return {"ok": True, **broker.describe(server, tool)}
        return {"ok": True, "server": server, "tools": broker.search(str(args.get("query") or ""), limit=20, server=server)}
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from None
    except (RuntimeError, OSError) as exc:  # it does not answer, or waits for the person's yes: the reason is the answer
        return {"ok": False, "status": "approval_required" if isinstance(exc, PermissionError) else "not_ready", "server": server, "error": str(exc)}
