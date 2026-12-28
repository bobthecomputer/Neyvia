"""neyvia.agents.state: the bot side of the agents dashboard, on the same read the UI shows."""
from __future__ import annotations

DEFINITIONS = [
    ("agents.apply_check", "Check whether promoting this worktree would replace live-only changes. Read-only; lists files and Keep them (merge first) or Overwrite anyway. Never applies or restarts.",
     {"worktree": {"type": "string"}, "liveRoot": {"type": "string"}, "paths": {"type": "array", "items": {"type": "string"}}}, ["worktree", "liveRoot"]),
    ("agents.deliveries", "Read the latest successful message delivery metadata for a canonical session; no message text.", {"to": {"type": "string"}, "requestId": {"type": "string", "minLength": 1, "maxLength": 160}}, ["to"]),
    ("agents.overview", "Read the cached live agent tree across connected sessions, subagents, Conductor, Missions, Night Shift and Parallel. Includes edges, source availability, plan limits and measured new tokens; no provider launches.", {}, []),
    ("agents.limits", "Read live subscription limits from the installed CLIs, or refresh them on demand. "
                      "Timestamped last-known values survive restart. Missing quotas remain unavailable.",
     {"refresh": {"type": "boolean"}, "wait": {"type": "boolean"}}, []),
    ("agents.state", "Everything working right now: each running chat (Claude Code, Codex, Neyvia) with what it is doing, "
                     "its checklist progress, context tokens and its sub-agents; the 5-hour and weekly plan limits the apps "
                     "last reported; and work-board claims when that board exists. Read-only.",
     {"limit": {"type": "integer", "minimum": 1, "maximum": 100},
      "offset": {"type": "integer", "minimum": 0}}, []),
]
# What Neyvia has switched on, one-click off, and Remove for What's running rows (agents_switched_on.py).
from .agents_switched_on import DEFINITIONS as _SWITCHED_ON
DEFINITIONS += _SWITCHED_ON
SWITCHED_ON = frozenset(row[0] for row in _SWITCHED_ON)
# Usage as a read-only agent tool (usage_report.tool_report).
from .usage_report import DEFINITIONS as _USAGE
DEFINITIONS += _USAGE


def _known_folder(service, given):
    """A folder to compare: in Neyvia's workspace, its own source or a project the person added."""
    from pathlib import Path
    from .caller_paths import on_other_server
    roots = [Path(service.bus.root), Path(__file__).resolve().parents[2],
             *[Path(row["path"]) for row in service.bus.get("projects", {}).values() if row.get("path")]]
    if not on_other_server(given, lambda: roots):
        path = service.safe_path(given, allow_live=True)  # only compared, never written
        if any(path.is_relative_to(root.resolve()) for root in roots):
            return path
    raise ValueError(f"{given} is not in a project you added to Neyvia, so it was not read. Add the folder as a project first.")


def call(service, name, args):
    if name == "usage.read":
        from .usage_report import tool_report
        return tool_report(service, args)
    if name in SWITCHED_ON:
        from .agents_switched_on import call as switched_on
        return switched_on(service, name, args)
    if name == "agents.deliveries":
        from .agents_message import deliveries
        from .agent_message_authority import admit, resolve_destination
        broker = service.broker()
        asked = str(args['to'])
        target = resolve_destination(broker, asked)  # raw provider ids and pending ids name their chat
        admit(broker, target, observe=True)
        result = deliveries(service.bus.root, target)
        if args.get('requestId'):
            from .agents_message import delivery_record, _refresh_delivery, _save_delivery, _key_of, queued_words
            from .agent_message_authority import message_sender
            from .connected_sessions.authors import current_sender
            receipt = delivery_record(service.bus.root, args['requestId'], sender=message_sender(broker, current_sender()))
            if not receipt:
                raise PermissionError('This sender has no message with requestId ' + repr(args['requestId'])
                                      + '; a requestId belongs to the chat that sent it.')
            if receipt['to'] not in {target, asked}:
                raise PermissionError('Request ' + repr(args['requestId']) + ' went to ' + receipt['to'] + ', not to '
                                      + asked + '; read it with to=' + receipt['to'] + '.')
            if receipt.get('status') == 'queued' and receipt.get('transport') != 'claude-mod' and receipt.get('action') != 'stop':
                # Reading a queued receipt settles it from the run (delivered, or sent now that the busy turn ended).
                receipt = _refresh_delivery(broker, receipt, service.bus.root)
                _save_delivery(service.bus.root, _key_of(receipt), receipt)
            result['receipt'] = {key: value for key, value in receipt.items() if key not in {'text', 'beforeItems', 'sender', 'fingerprint', 'order'}}
            result['receipt']['writer'] = {'identity': receipt['sender'][1], 'channel': receipt['sender'][2], 'author': receipt['sender'][0]}
            if receipt.get('status') == 'queued':
                result['receipt']['message'] = queued_words(receipt, receipt['to'])
        return result
    if name == "agents.overview":
        from .agents_overview import overview
        return overview(service)
    if name == "agents.limits":
        for key in ("refresh", "wait"):
            if key in args and type(args[key]) is not bool:
                raise ValueError(key + " must be boolean")
        from .connected_sessions.live_limits import service_for
        live = service_for(service.bus.root)
        return live.refresh(wait=args.get("wait", False)) if args.get("refresh") else live.snapshot()
    if name == "agents.apply_check":
        from .live_change_guard import preview
        return preview(*(_known_folder(service, args[key]) for key in ("worktree", "liveRoot")), args.get("paths"))
    if name != "agents.state":
        raise ValueError("Unknown agents action")
    limit = args.get("limit", 16)
    offset = args.get("offset", 0)
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit is 1-100")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset is a nonnegative integer")
    from .connected_sessions.dashboard import build
    return build(service.broker(), service=service, limit=limit, offset=offset)
