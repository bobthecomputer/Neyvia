"""Orchestration in the chat: write to a sub-agent and read its own thread; delivery metadata without message text.

Native tools (orchestra manual): ``agents.message`` delivers one message to a sub-agent (a chat of its own, or a Claude
Code sub-agent through its parent); ``agents.thread`` reads that sub-agent's thread with the last exchange (the last
message it got and what it answered after it). ``agents.deliveries`` (neyvia_agents_tools) reads the delivery record.
"""
from __future__ import annotations

import json

# A message carries what the sender wrote, whole: a findings report or a relayed answer is often longer than the
# 2,000 characters this once allowed (8 Dec). The bound only keeps one message inside one model turn.
MESSAGE_MAX = 100_000
WAIT_MAX = 600

DEFINITIONS = [
    ("agents.message", "Write exact text (up to 100,000 characters) to one sub-agent of an orchestrating chat. childId: a sub-agent that is a chat of its own (Codex collab "
                       "thread, Neyvia lane, any connected chat) gets the text mid-turn when its running turn can take it ('steered'), "
                       "else as its next turn ('new turn'); a working chat that cannot take a message mid-step gets it as its "
                       "next turn the moment the current one ends ('next turn', status queued; a Stop drops it). Every send "
                       "answers one status (delivered, queued, failed, uncertain) and a requestId that agents.deliveries "
                       "reads later. Your own helpers and any chat on this PC take plain messages directly; no CL goal. "
                       "action 'steer' aims at the running turn and, like any message, goes in as the next turn when it cannot; a chat "
                       "waiting on a person keeps the message for when that turn ends; only stop is limited to the chat that started "
                       "it. id+toolId: a "
                       "Claude Code sub-agent, relayed through its parent addressed for SendMessage ('relayed' mid-turn, else 'queued' "
                       "in the parent's mod inbox). Starts or steers a model turn in that chat.",
     {"text": {"type": "string", "minLength": 1, "maxLength": MESSAGE_MAX}, "childId": {"type": "string"}, "id": {"type": "string"},
      "toolId": {"type": "string"}, "agentId": {"type": "string"}, "title": {"type": "string"},
      "action": {"type": "string", "enum": ["message", "ask", "steer", "stop", "review"]},
      "workId": {"type": "string"}, "workerId": {"type": "string"},
      "expectedRunId": {"type": "string"}, "scopeDigest": {"type": "string", "minLength": 64, "maxLength": 64},
      "decision": {"type": "string", "enum": ["accept", "reject"]},
      "requestId": {"type": "string", "minLength": 1, "maxLength": 160},
      "waitSeconds": {"type": "integer", "minimum": 0, "maximum": WAIT_MAX}}, ["text"]),
    ("agents.thread", "Read one sub-agent's own thread. childId reads that chat (its items and latest run) through the broker; "
                      "id+toolId reads a Claude Code sub-agent's transcript inside its parent chat. Returns items, run {runId, state, "
                      "canSteer}, exchange {message, reply, replied} (the last message it was given and the replies after it) and the "
                      "last delivery record. The reply fits one tool answer: long item texts are shortened and older items are left "
                      "out, saying so in omitted; next.beforeSeq reads the page before. waitSeconds (0-600) first waits for its "
                      "running turn to end. Read-only.",
     {"childId": {"type": "string"}, "id": {"type": "string"}, "toolId": {"type": "string"}, "agentId": {"type": "string"},
      "requestId": {"type": "string", "minLength": 1, "maxLength": 160},
      "limit": {"type": "integer", "minimum": 1, "maximum": 200},
      "beforeSeq": {"type": "integer", "minimum": 1},
      "waitSeconds": {"type": "integer", "minimum": 0, "maximum": WAIT_MAX}}, []),
]


def call(service, name, args):
    if name == "agents.message":
        broker = service.broker()
        chat = _chat_asked(broker, args.get("childId") or args.get("id"))
        from .chat_reading import asking, one_work, why_not, why_not_sent
        from .connected_sessions.authors import current_sender
        # An agent that nothing names is refused below, in the words for that (agent_message_authority.same_team).
        named = asking(broker.root) or current_sender().author == "person"
        if args.get("action") not in ("stop", "review") and chat and named and (why := why_not_sent(broker.root, chat)):
            raise PermissionError(why)
        result = message_subagent(service, args, broker=broker)
        if isinstance(result, dict) and result.get("exchange") and (why := why_not(broker.root, chat)) and not one_work(broker.root, chat):
            result = {**result, "exchange": {**result["exchange"], "reply": None}, "notShown": "The answer is not shown here: " + why}
        return result
    if name == "agents.thread":
        return thread(service, args, broker=service.broker())
    raise ValueError("Unknown agents action")


def _chat_asked(broker, chat):
    """The chat an agent wants to read or write to, for ``chat_reading``; "" for the person, who is never asked."""
    from .agent_message_authority import resolve_destination
    from .chat_reading import asking
    # a helper's pending id stands for its real chat, which is the one that says where it ran
    return resolve_destination(broker, chat) if chat and asking(broker.root) is not None else ""


def _text(item):
    return str((item.get("data") or {}).get("text") or "")


def exchange(items):
    """The last message given to the sub-agent (a user row; the brief counts when nothing came after it) and every
    assistant reply after it, joined."""
    rows = [item for item in items if item.get("kind") in {"user", "assistant"} and _text(item).strip()]
    last = max((index for index, item in enumerate(rows) if item["kind"] == "user"), default=None)
    if last is None:
        return {"message": None, "reply": None, "replied": False}
    replies = [item for item in rows[last + 1:] if item["kind"] == "assistant"]
    message = rows[last]
    return {"message": {"seq": message.get("seq"), "text": _text(message), "brief": bool((message.get("data") or {}).get("brief"))},
            "reply": {"seq": replies[0].get("seq"), "text": "\n".join(_text(item) for item in replies)} if replies else None,
            "replied": bool(replies)}


# One tool answer travels through the MCP and command bridges, which cap a reply near 60,000 characters. A thread page
# stays well inside that, as valid JSON, and says what it left out (3 Dec: a 67k reply was cut mid-JSON, unparseable).
THREAD_BUDGET = 40_000
ITEM_TEXT = 4_000
ITEM_FIELD = 1_500


def _shorten(value, limit):
    """value with every string longer than limit cut, and how many characters were cut in all."""
    if isinstance(value, str):
        return (value, 0) if len(value) <= limit else (value[:limit] + f" …[{len(value) - limit} more characters]", len(value) - limit)
    if isinstance(value, dict):
        cut, out = 0, {}
        for key, inner in value.items():
            out[key], lost = _shorten(inner, ITEM_TEXT if key == "text" else limit)
            cut += lost
        return out, cut
    if isinstance(value, list):
        cut, out = 0, []
        for inner in value:
            short, lost = _shorten(inner, limit)
            out.append(short)
            cut += lost
        return out, cut
    return value, 0


def fit_items(items, budget=THREAD_BUDGET):
    """The newest items that fit budget characters of JSON, long fields shortened: (kept, dropped count, characters cut)."""
    kept, cut, used = [], 0, 2
    for item in reversed(items):
        short, lost = _shorten(item, ITEM_FIELD)
        size = len(json.dumps(short, ensure_ascii=False, default=str)) + 1
        if kept and used + size > budget:
            break
        kept.append(short)
        cut += lost
        used += size
    kept.reverse()
    return kept, len(items) - len(kept), cut


def _fit_exchange(value):
    if not value:
        return value
    out = dict(value)
    for key, limit in (("message", ITEM_TEXT), ("reply", 12_000)):
        row = out.get(key)
        if isinstance(row, dict) and isinstance(row.get("text"), str) and len(row["text"]) > limit:
            out[key] = {**row, "text": row["text"][:limit] + f" …[{len(row['text']) - limit} more characters]", "chars": len(row["text"])}
    return out


def thread(service, args, broker=None):
    from .connected_sessions.broker import ConnectedError
    limit = args.get("limit", 80)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("limit is 1-200")
    wait = args.get("waitSeconds", 0)
    if type(wait) is not int or not 0 <= wait <= 120:
        raise ValueError("waitSeconds is 0-600")
    before = args.get("beforeSeq")
    if before is not None and (type(before) is not int or before < 1):
        raise ValueError("beforeSeq is a positive item seq (next.beforeSeq of the previous reply)")
    broker = broker or service.broker()
    child, parent, tool = str(args.get("childId") or ""), str(args.get("id") or ""), str(args.get("toolId") or "")
    from .agent_message_authority import admit, resolve_destination
    if child:
        child = resolve_destination(broker, child)  # a pending id reads the real thread it became
    admit(broker, child or parent, observe=True)
    from .chat_reading import is_helper, why_not
    asked = _chat_asked(broker, child or parent)
    why = why_not(broker.root, asked) if asked else ""
    if why and not (child and is_helper(broker.root, asked)):
        raise PermissionError("This chat was not opened: " + why)
    if why:  # the helper's own answer comes back to the chat that asked for it, whatever page was asked for
        before, limit = None, 200
    import time
    deadline = time.monotonic() + wait
    if wait and (child or parent):
        while time.monotonic() < deadline:
            latest = broker.latest_run(child or parent)
            if not latest or latest.get("state") not in ACTIVE:
                break
            time.sleep(0.1)
    if child:
        page = broker.read(child, limit=limit, before_seq=before)
        items, run, target, kind, agent = page.get("items") or [], page.get("run"), child, "chat", None
    elif parent and tool:
        from .agents_subthread import read
        page = read(broker, parent, tool, agent_hint=args.get("agentId"), limit=limit, before_seq=before)
        items, run, kind, agent = page["items"], broker.latest_run(parent), "subagent", page["agent"]
        target = parent + "#" + agent["agentId"]
    else:
        raise ConnectedError("invalid_request", "Supply childId, or the parent chat id and the sub-agent's toolId.")
    root = service.bus.root if hasattr(service, "bus") else service.root
    talk = exchange(items)
    shown, dropped, cut = fit_items(items)
    earlier = bool(page.get("has_earlier") or page.get("hasEarlier")) or dropped > 0
    first = next((row.get("seq") for row in shown if isinstance(row.get("seq"), int)), None)
    result = {"ok": True, "kind": kind, "to": target, "agent": agent, "items": shown,
            "run": {key: run.get(key) for key in ("runId", "state", "canSteer")} if run else None,
            "exchange": _fit_exchange(talk), "delivery": deliveries(root, target)["last"],
            "hasEarlier": earlier, "next": {"beforeSeq": first} if earlier and first else None}
    if dropped or cut:
        result["omitted"] = {"olderItems": dropped, "charactersCut": cut,
                             "why": "One tool answer holds about 40,000 characters of items; long texts are shortened "
                                    "and older items left out. Read them with beforeSeq=next.beforeSeq or a smaller limit."}
    if why:
        reply = next((item for item in reversed(items) if item.get("kind") in {"user", "assistant"} and _text(item).strip()), None)
        done = not run or run.get("state") not in ACTIVE
        given = {"seq": reply.get("seq"), "text": _text(reply)} if done and reply and reply["kind"] == "assistant" else None
        result.update(items=[], hasEarlier=False, next=None, exchange=_fit_exchange({**talk, "reply": given, "replied": bool(given)}),
                      notShown="Only what this helper was asked and its answer are shown here: " + why)
        result.pop("omitted", None)
    if args.get("requestId"):
        from .connected_sessions.authors import current_sender
        from .agent_message_authority import message_sender
        principal = message_sender(broker, current_sender())
        receipt = delivery_record(root, args["requestId"], sender=principal)
        if not receipt or receipt["to"] != target or receipt["sender"][1] != principal.identity:
            raise PermissionError("That request does not belong to this sender and destination")
        if wait:
            while time.monotonic() < deadline:
                receipt = delivery_record(root, args['requestId'], sender=principal)
                if receipt.get('action') == 'stop' and receipt.get('runId'):
                    stopped = broker.get_run(receipt['runId'])
                    _observe_stop(receipt, stopped)
                elif receipt.get('transport') != 'claude-mod':
                    receipt = _refresh_delivery(broker, receipt, root)
                needs_reply = receipt.get('action') == 'ask'
                if (receipt.get('status') in {'failed', 'uncertain'}
                        or receipt.get('status') == 'delivered' and (not needs_reply or reply_for(broker, receipt)['replied'])):
                    break
                time.sleep(min(.1, max(0, deadline - time.monotonic())))
        if receipt.get('action') == 'stop' and receipt.get('runId'):
            stopped = broker.get_run(receipt['runId'])
            _observe_stop(receipt, stopped)
        elif receipt.get('transport') != 'claude-mod':
            receipt = _refresh_delivery(broker, receipt, root)
        _save_delivery(root, _delivery_key(principal, args['requestId']), receipt)
        result["receipt"] = receipt
        result["exchange"] = _fit_exchange(reply_for(broker, receipt))
    return result


def deliveries(root, target):
    """The latest delivery to one session. A session's own id (a raw Claude Code uuid) and its canonical
    ``external:<app>:<device>:<id>`` identity name the same session: either finds deliveries recorded under the
    canonical one, and ``last.to`` answers in the form asked (``last.session`` keeps the recorded identity)."""
    from urllib.parse import quote
    from .ui_command_bus import bus_for
    target = str(target)
    with bus_for(root).connect() as db:
        if target.startswith("external:"):
            rows = db.execute("SELECT id,payload FROM events WHERE action='agents.message.sent' "
                              "AND json_extract(payload,'$.to')=? ORDER BY id DESC LIMIT 1", (target,)).fetchall()
        else:
            suffix = ":" + quote(target, safe="-_.~")
            rows = db.execute("SELECT id,payload FROM events WHERE action='agents.message.sent' "
                              "AND (json_extract(payload,'$.to')=? OR (json_extract(payload,'$.to') LIKE 'external:%' "
                              "AND substr(json_extract(payload,'$.to'), -?)=?)) ORDER BY id DESC LIMIT 1",
                              (target, len(suffix), suffix)).fetchall()
    last = json.loads(rows[0][1]) if rows else None
    if last is not None and last.get("to") != target:
        last = {**last, "session": last.get("to"), "to": target}
    return {"lastId": rows[0][0] if rows else 0, "last": last}


ACTIVE = ("queued", "running", "waiting_approval", "waiting_input")
NOT_TAKEN = {'not_supported', 'turn_not_ready', 'run_not_active'}  # a steer refused so never reached the app


def _clip(text, limit=2000):
    return " ".join(str(text or "").split())[:limit]


def message_subagent(backend, args, broker=None):
    """Write to one sub-agent from its card in the parent chat (``connected_subagent_message_command``).

    A sub-agent that is a chat of its own (``childId``: Codex collab thread, Neyvia lane) gets the text mid-turn when
    its run can be steered, else as its next turn. A Claude Code sub-agent lives inside its parent's process, so the
    text goes to the parent, addressed to the sub-agent's id for SendMessage: mid-turn when Neyvia runs the parent,
    else queued in the parent's mod inbox with ``toAgent`` so the mod can hand it straight to that sub-agent.
    """
    import uuid
    if args.get('action') == 'review':
        from .chat_work import service_for
        from .chat_work_team import review_handin
        if broker is None:  # the app's own route has the web backend; the plans live with the chat tools
            from .neyvia_workspace_tools import workspace_for
            backend = workspace_for(backend.root, backend)
        return review_handin(service_for(backend), args)
    from . import claude_code_host as host
    from .connected_sessions.broker import ConnectedError, broker_for
    from .connected_sessions.registry import parse_session_id
    from .connected_sessions.authors import current_sender
    principal = current_sender()
    author = principal.author
    text = args.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ConnectedError("invalid_message", "Write a message for the agent first.")
    if len(text) > MESSAGE_MAX:
        raise ConnectedError("invalid_message", f"A message is at most {MESSAGE_MAX:,} characters; send the rest as a file path.")
    broker = broker or broker_for(backend.root, backend)
    from .agent_message_authority import message_sender
    principal = message_sender(broker, principal)
    author = principal.author
    child = str(args.get("childId") or "")
    parent = str(args.get("id") or "")
    from .agent_message_authority import admit
    if child:
        parsed = parse_session_id(child)
        if parsed is None:
            raise ConnectedError("invalid_session", "That sub-agent is not a chat Neyvia can reach.")
        return deliver_chat(backend, child, text, broker=broker, sender=principal,
                            request_id=args.get("requestId"), action=args.get("action", "message"),
                            wait=args.get("waitSeconds", 60 if args.get("action") == "ask" else 0), via=parent or None)
    if args.get("action", "message") != "message" or args.get("requestId"):
        raise ValueError("Actions and correlated requests require a child chat identity")
    admit(broker, parent, sender=principal)
    from .agents_subthread import locate
    found = locate(broker, parent, str(args.get("toolId") or ""), args.get("agentId"))
    title = _clip(args.get("title") or found["meta"].get("description") or "your sub-agent", 120)
    from .connected_sessions.authors import display_name
    sender = display_name(principal) + ' (' + principal.identity + ')'
    framed = (f"Message for your sub-agent “{title}” from {sender}, via Neyvia (SendMessage to: '{found['agentId']}'): {text}\n"
              f"Pass it on to that sub-agent now with SendMessage, word for word, then carry on.")
    run = broker.latest_run(parent)
    if run and run.get("state") in ACTIVE and run.get("canSteer"):
        try:
            broker.steer(run["runId"], framed, sender=principal)
            delivery = "relayed"
        except ConnectedError as exc:
            if exc.code not in NOT_TAKEN:
                raise
            send_next(broker, parent, run["runId"], framed, sender=principal)  # its turn is just ending
            delivery = "queued"
    else:
        event = host.queue_message(found["sid"], framed, display_name(principal), principal=principal)
        with host._lock:
            event["toAgent"] = found["agentId"]
            event["toAgentText"] = text
        delivery = "queued"
    if delivery == 'relayed':
        _sent(backend, parent, f"{parent}#{found['agentId']}", delivery)
    return {"ok": delivery == 'relayed', "status": 'accepted-by-parent' if delivery == 'relayed' else 'queued',
            "delivery": delivery, "to": found["agentId"], "via": parent}


def _sent(backend, sender, target, delivery):
    from .ui_command_bus import bus_for, now
    from .connected_sessions.authors import current_sender
    principal = current_sender()
    try:
        bus_for(backend.bus.root if hasattr(backend, "bus") else backend.root).emit("agents.message.sent", {"from": principal.identity, "author": principal.author, "channel": principal.channel, "to": target, "via": sender, "delivery": delivery, "at": now()})
    except Exception:  # noqa: BLE001
        pass


def _sender_key(sender):
    return [sender.author, sender.identity, sender.channel]


def _delivery_key(sender, request_id):
    import hashlib
    return 'agent-delivery:' + hashlib.sha256(json.dumps([sender.identity, request_id], separators=(',', ':')).encode()).hexdigest()


def delivery_record(root, request_id, sender=None):
    from .connected_sessions.authors import current_sender
    from .ui_command_bus import bus_for
    return bus_for(root).get(_delivery_key(current_sender(sender), request_id))


def _save_delivery(root, key, receipt):
    from .ui_command_bus import bus_for
    with bus_for(root).connect() as db:
        db.execute('BEGIN IMMEDIATE')
        saved = db.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
        saved = json.loads(saved[0]) if saved else {}
        if saved.get('status') == 'delivered':
            receipt.update(status='delivered', acknowledgement=saved.get('acknowledgement'))
        elif (saved.get('runId') and not receipt.get('runId') and receipt.get('delivery') == 'next turn'
              and saved.get('status') in {'queued', 'failed', 'uncertain'}):
            # A reader holding the receipt from before its queued message was dispatched never undoes the dispatch.
            for field in ('runId', 'run', 'delivery', 'status', 'error', 'after'):
                if field in saved:
                    receipt[field] = saved[field]
        elif saved.get('status') == 'failed' and saved.get('delivery') == 'dropped by Stop' and receipt.get('delivery') == 'next turn':
            receipt.update(status='failed', delivery=saved['delivery'], error=saved.get('error'))
        for field in ('reply', 'repliedAt'):
            if field in saved:
                receipt[field] = saved[field]
        if saved.get('eventId'):
            receipt['eventId'] = saved['eventId']
        minted = False
        if (receipt.get('status') == 'delivered' and not receipt.get('eventId') and receipt.get('action') != 'stop'
                and receipt.get('sender') and receipt.get('requestId')):
            # The success event is minted with the first save that sees the acknowledgement, whoever saves it (the
            # sending call, a later read, or the thread that sent a queued message as the next turn).
            from .ui_command_bus import now
            payload = {'from': receipt.get('displaySender') or receipt['sender'][1], 'author': receipt['sender'][0],
                       'sender': {'identity': receipt['sender'][1], 'channel': receipt['sender'][2]}, 'to': receipt['to'],
                       'via': receipt.get('via'), 'delivery': receipt.get('delivery'), 'requestId': receipt['requestId'], 'at': now()}
            receipt['eventId'] = int(db.execute('INSERT INTO events(ts,action,payload) VALUES(?,?,?)',
                                                (now(), 'agents.message.sent', json.dumps(payload))).lastrowid)
            minted = True
        db.execute('INSERT OR REPLACE INTO state VALUES(?,?)', (key, json.dumps(receipt)))
        _list_waiting(db, {key: receipt})
    if minted:
        bus = bus_for(root)
        with bus.changed:
            bus.changed.notify_all()


# The messages waiting for a chat's next turn, {key: [order, sent at, chat]}: what must go in before a later message is
# found without reading every saved message once a second.
WAITING = 'agent-delivery-waiting'
ORDER = 'agent-delivery-order'  # counts the messages, so their order is known across restarts and clock changes
STUCK_SECONDS = 60  # a message that every try fails to send holds the later ones of its chat back no longer than this
_FAILING = {}  # {key: when it first failed}


def _waits(receipt):
    return receipt.get('status') == 'queued' and receipt.get('delivery') == 'next turn' and not receipt.get('runId')


def _order(receipt):
    return [receipt.get('order') or 0, receipt.get('at') or '']


def _next_order(db):
    last = db.execute('SELECT value FROM state WHERE key=?', (ORDER,)).fetchone()
    order = (json.loads(last[0]) if last else 0) + 1
    db.execute('INSERT OR REPLACE INTO state VALUES(?,?)', (ORDER, json.dumps(order)))
    return order


def _list_waiting(db, receipts):
    row = db.execute('SELECT value FROM state WHERE key=?', (WAITING,)).fetchone()
    before = json.loads(row[0]) if row else {}
    after = {key: value for key, value in before.items() if key not in receipts}
    after.update({key: [*_order(receipt), receipt['to']] for key, receipt in receipts.items() if _waits(receipt)})
    if after != before:
        db.execute('INSERT OR REPLACE INTO state VALUES(?,?)', (WAITING, json.dumps(after)))


def _chat_of(broker, target):
    """The chat a saved message goes to: one sent while the chat was starting names it by its first id."""
    from .agent_message_authority import resolve_destination
    if 'pending' not in str(target):
        return target
    try:
        return resolve_destination(broker, target)
    except Exception:  # noqa: BLE001 - it still stands for itself
        return target


def _sent_before(broker, root, receipt):
    """[(key, receipt)] of the messages to the same chat that were sent before this one and still wait, oldest first."""
    from .ui_command_bus import bus_for
    bus, own, place = bus_for(root), _key_of(receipt), _order(receipt)
    earlier = sorted((row[:2], key, row[2]) for key, row in (bus.get(WAITING) or {}).items() if key != own and row[:2] < place)
    if not earlier:
        return []
    chat = _chat_of(broker, receipt['to'])
    rows = [(key, bus.get(key)) for _, key, target in earlier if _chat_of(broker, target) == chat]
    return [(key, saved) for key, saved in rows if saved and _waits(saved)]


def _earlier_first(broker, root, receipt, join=False):
    """Send what was sent to this chat before this message. False while one of those has to wait for the chat.

    Two things never hold a later message back for good: one that cannot be sent at all is passed by after a minute
    (it keeps being tried), and a person's own message does not wait for an agent's message that waits for a person.
    Call it under the chat's lock."""
    import time
    for key, earlier in _sent_before(broker, root, receipt):
        try:
            earlier = _dispatch_next_locked(broker, root, earlier, key, join)
            _FAILING.pop(key, None)
        except Exception:  # noqa: BLE001 - its own follower logs it
            if time.monotonic() - _FAILING.setdefault(key, time.monotonic()) < STUCK_SECONDS:
                return False
            continue
        if _waits(earlier):
            if receipt['sender'][0] == 'person' and (broker.latest_run(receipt['to']) or {}).get('state') not in ACTIVE:
                continue
            return False
    return True


def send_next(broker, target, run_id, text, *, sender=None, options=None, request_id=None):
    """Keep a message that the chat's turn ``run_id`` can take no more, and send it as the chat's next turn once that one is
    over: after what already waits for the chat, over a restart of Neyvia as well, never twice, and not after a Stop.
    Answers the key of its receipt."""
    import uuid
    from .agent_message_authority import sender_session
    from .connected_sessions.authors import current_sender, display_name
    from .ui_command_bus import bus_for, now
    principal = current_sender(sender)
    receipt = {'schema': 'neyvia.agent-delivery.v1', 'requestId': request_id or uuid.uuid4().hex,
               'sender': _sender_key(principal), 'author': principal.author, 'to': target, 'text': text, 'action': 'message',
               'fingerprint': None, 'via': None, 'displaySender': display_name(principal), 'status': 'queued',
               'delivery': 'next turn', 'after': run_id, 'runId': None, 'at': now(), 'queuedAt': now()}
    if options is not None:
        receipt['options'] = options
    if principal.author not in ('person', 'agent') and not sender_session(broker, principal):
        receipt['service'] = True  # a part of Neyvia, not a chat: it writes to its chats without asking `admit` anyway
    key = _key_of(receipt)
    with bus_for(broker.root).connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM state WHERE key=?', (key,)).fetchone():
            return key
        receipt['order'] = _next_order(db)
        db.execute('INSERT INTO state(key,value) VALUES (?,?)', (key, json.dumps(receipt)))
        _list_waiting(db, {key: receipt})
    _follow_next_turn(broker, broker.root, key)
    return key


def reply_for(broker, receipt):
    """Correlate to the sent message in its run, never the last unrelated reply."""
    empty = {'message': None, 'reply': None, 'replied': False}
    if receipt.get('transport') == 'claude-mod':
        reply = receipt.get('reply') or {}
        if (receipt.get('status') == 'delivered' and reply.get('reason') == 'answer' and reply.get('text')
                and reply.get('turnId') == (receipt.get('acknowledgement') or {}).get('providerTurnId')):
            return {'message': {'text': receipt['text'], 'requestId': receipt['requestId']},
                    'reply': {'text': reply['text'], 'turnId': reply['turnId']}, 'replied': True}
        return empty
    if receipt.get('status') != 'delivered' or not receipt.get('runId'):
        return empty
    run = broker.get_run(receipt['runId'])
    if run.get('state') in {'failed', 'interrupted', 'cancelled'}:
        return empty
    page = broker.read(receipt['to'], limit=200)
    rows = page.get('items') or []
    before = set(receipt.get('beforeItems') or [])
    for _ in range(7):
        if (any(row.get('kind') == 'user' and _text(row) == receipt['text'] and row.get('id') not in before
                and int(row.get('seq') or 0) > receipt.get('beforeSeq', 0) for row in rows)
                or not rows or min(int(row.get('seq') or 0) for row in rows) <= receipt.get('beforeSeq', 0)):
            break
        oldest = min(int(row.get('seq') or 0) for row in rows)
        older = broker.read(receipt['to'], before_seq=oldest, limit=200).get('items') or []
        known = {row.get('id') for row in rows}
        older = [row for row in older if row.get('id') not in known]
        if not older:
            break
        rows = older + rows
    matches = [i for i, row in enumerate(rows) if row.get('id') not in before
               and int(row.get('seq') or 0) > receipt.get('beforeSeq', 0)
               and row.get('kind') == 'user' and _text(row) == receipt['text']]
    if len(matches) != 1:
        return empty
    index = matches[0]
    # A later user message makes association ambiguous; never borrow its answer.
    replies = []
    for row in rows[index + 1:]:
        if row.get('kind') == 'user':
            break
        if row.get('kind') == 'assistant' and _text(row).strip():
            replies.append(row)
    if not replies:
        return {**empty, 'message': {'text': receipt['text'], 'id': rows[index].get('id')}}
    finals = [row for row in replies if (row.get('data') or {}).get('phase') in {'final', 'final_answer'}]
    replies = finals or (replies if run.get('state') == 'completed' else [])
    if not replies:
        return empty
    return {'message': {'text': receipt['text'], 'id': rows[index].get('id')},
            'reply': {'text': '\n'.join(_text(row) for row in replies), 'id': replies[-1].get('id')}, 'replied': True}


def _observe_stop(receipt, run):
    receipt['run'] = run
    state = run.get('state')
    if state in ACTIVE:
        return
    confirmed = (state in {'completed', 'cancelled'} or state == 'interrupted'
                 and run.get('app') in {'codex', 'claude-code'} and run.get('error') in (None, 'Stopped.'))
    if confirmed:
        receipt.update(status='delivered', delivery='stopped', acknowledgement={'state': state, 'runId': run['runId']})
    else:
        receipt.update(status='uncertain', delivery='stop unconfirmed', error=run.get('error') or 'The worker ended without confirming its stop')


def _key_of(receipt):
    import hashlib
    return 'agent-delivery:' + hashlib.sha256(json.dumps([receipt['sender'][1], receipt['requestId']], separators=(',', ':')).encode()).hexdigest()


def _sender_of(receipt):
    from .connected_sessions.authors import Sender
    author, identity, channel = receipt['sender'][:3]
    return Sender(author, identity, channel)


def _steer_or_queue(broker, target, run, text, action, receipt, principal, hold=False):
    """Put a message into the running turn when it can take one; otherwise queue it for the chat's next turn.

    8 Dec: a message to a chat busy in a step that takes no steer answered "This chat cannot take a message mid-step;
    nothing was sent" (10 times in 3 days), and a steer that met a turn just ending or not yet open failed the same way.
    Each of those refusals means nothing reached the app, so the message now waits durably and goes in as the next
    turn the moment this one ends (``_dispatch_next``). Returns True when it was steered into the running turn."""
    from .connected_sessions.broker import ConnectedError
    from .connected_sessions.registry import parse_session_id
    from .ui_command_bus import now
    if not hold and (run.get('canSteer') or run.get('state') == 'queued'):
        app = parse_session_id(target)[0]
        terminal = app == 'claude-code' and (run.get('options') or {}).get('transport') == 'terminal'
        exact = not (app in {'codex', 'neyvia'} and text != text.strip() or terminal and text != ' '.join(text.split()))
        # A steer whose whitespace that transport would alter goes in as the next turn, exactly as written.
        if exact:
            images = (receipt.get('options') or {}).get('images')
            try:
                result = broker.steer(run['runId'], text, *([{'images': images}] if images else []), sender=principal)
            except ConnectedError as exc:
                # These three answer before anything reaches the app; any other failure may have delivered it.
                if exc.code not in NOT_TAKEN:
                    raise
            else:
                ack = result.get('lastSteer') or {}
                if ack.get('delivery') not in {'accepted', 'queued'}:
                    raise ConnectedError('delivery_unconfirmed', 'The runtime did not acknowledge the message; do not resend', 409)
                receipt.update(runId=run['runId'], run=result, status='delivered' if ack['delivery'] == 'accepted' else 'queued',
                               delivery='steered', acknowledgement=ack)
                return True
    receipt.update(status='queued', delivery='next turn', after=run['runId'], runId=None, queuedAt=now())
    return False


def _dispatch_next(broker, root, receipt):
    """Send a message queued behind a busy turn once that turn has ended, after the ones that were sent to the chat
    before it. Safe to call from any reader: the send uses the request's own id, so a second caller gets the same run
    back (broker replay), never a second message."""
    import time
    if receipt.get('status') != 'queued' or receipt.get('delivery') != 'next turn':
        return receipt
    key = _key_of(receipt)
    with _dispatch_lock(_chat_of(broker, receipt['to'])):
        from .ui_command_bus import bus_for
        saved = bus_for(root).get(key) or receipt
        if saved.get('status') != 'queued' or saved.get('delivery') != 'next turn':
            receipt.update(saved)  # another reader or the follower already sent it (or Stop dropped it)
            return receipt
        if not _earlier_first(broker, root, receipt):
            return receipt
        try:
            receipt = _dispatch_next_locked(broker, root, receipt, key)
        except Exception:
            _FAILING.setdefault(key, time.monotonic())
            raise
        _FAILING.pop(key, None)
        return receipt


_DISPATCH_LOCKS = {}


def _dispatch_lock(chat):
    """One message at a time goes to a chat from the queue: two at once could change places."""
    import threading
    return _DISPATCH_LOCKS.setdefault(chat, threading.Lock())


# The transport may have taken the message although its answer never came: say so, and never send it again.
UNCONFIRMED = {'steer_failed', 'steer_unconfirmed', 'delivery_unconfirmed', 'adapter_timeout', 'rpc_timeout',
               'desktop_delivery_unconfirmed'}


def _join_turn(broker, root, target, run, receipt, sender, key):
    from .connected_sessions.broker import ConnectedError
    try:
        _steer_or_queue(broker, target, run, receipt['text'], 'message', receipt, sender)
    except ConnectedError as exc:
        receipt.update(status='uncertain' if exc.code in UNCONFIRMED else 'failed', error=str(exc)[:400])
    _save_delivery(root, key, receipt)
    return receipt


def _dispatch_next_locked(broker, root, receipt, key, join=False):
    """``join``: a later message can go into the running turn now, so this one goes into it first."""
    from .connected_sessions.broker import ConnectedError
    from .agent_message_authority import admit
    target = receipt['to']
    own = key.removeprefix('agent-delivery:')
    try:
        awaited = broker.get_run(receipt['after']) if receipt.get('after') else {'state': 'completed'}
    except ConnectedError:
        awaited = {'state': 'interrupted'}
    if awaited.get('state') in ACTIVE:
        if not join or not awaited.get('canSteer'):
            return receipt
        try:
            if not receipt.get('service') and admit(broker, target, sender=_sender_of(receipt), requested=target) == 'hold':
                return receipt
        except PermissionError:
            return receipt  # decided when the turn ends, as before
        return _join_turn(broker, root, target, awaited, receipt, _sender_of(receipt), key)
    if awaited.get('state') == 'cancelled' or awaited.get('paused'):
        # The owner's Stop (or Pause) drops what waited behind the turn: a queued message must not restart a stopped chat.
        receipt.update(status='failed', delivery='dropped by Stop',
                       error='The chat was stopped before this message went in, so it was not sent. If it should still '
                             'go, send it again (a new requestId); it starts the chat\'s next turn.')
        _save_delivery(root, key, receipt)
        return receipt
    sender = _sender_of(receipt)
    latest = broker.latest_run(target)
    if latest and latest.get('runId') == own:
        # This message's own turn (sent by another process before a restart): follow it, never fold it in again.
        receipt.update(runId=own, run=latest, delivery='new turn', status='queued')
        _save_delivery(root, key, receipt)
        return receipt
    if latest and latest.get('state') in ACTIVE:
        # Another turn began first: join it if it takes messages, else wait for that one.
        return _join_turn(broker, root, target, latest, receipt, sender, key)
    try:
        if not receipt.get('service'):
            admit(broker, target, sender=sender, requested=target)
    except PermissionError as exc:
        if 'awaiting a person' in str(exc):
            return receipt  # it goes in once the person has answered
        receipt.update(status='failed', error='Not sent: ' + str(exc))
        _save_delivery(root, key, receipt)
        return receipt
    try:
        result = broker.send(target, receipt['text'], key.removeprefix('agent-delivery:'), receipt.get('options'), sender=sender)
    except ConnectedError as exc:
        if exc.code == 'session_busy':
            return receipt  # a turn started in between; the next look joins or waits for it
        receipt.update(status='failed', error='Not sent: ' + exc.message)
        _save_delivery(root, key, receipt)
        return receipt
    receipt.update(runId=result['runId'], run=result, delivery='new turn', status='queued')
    _save_delivery(root, key, receipt)
    return receipt


def _follow_next_turn(broker, root, key):
    """Deliver a queued message as soon as the busy turn ends, without waiting for anyone to read its receipt."""
    import logging
    import threading
    import time
    from .ui_command_bus import bus_for

    def follow():
        deadline, failed = time.monotonic() + 24 * 3600, False
        while time.monotonic() < deadline:
            receipt = bus_for(root).get(key)
            if not receipt or receipt.get('status') != 'queued' or receipt.get('delivery') != 'next turn':
                return
            pause = 1.0
            try:
                receipt = _dispatch_next(broker, root, receipt)
            except Exception:  # noqa: BLE001 - the receipt stays queued and is tried again
                if not failed:
                    logging.getLogger('neyvia.agents').exception('queued message %s could not be dispatched', key[-12:])
                failed, pause = True, 15.0
            if receipt.get('delivery') != 'next turn':
                return
            time.sleep(pause)
    threading.Thread(target=follow, name='agent-next-turn-' + key[-8:], daemon=True).start()


def _queued(root, run_id=None):
    """{key: receipt} of the messages still queued, or of those that went to one turn."""
    from .ui_command_bus import bus_for
    with bus_for(root).connect() as db:
        rows = db.execute("SELECT key, value FROM state WHERE key >= 'agent-delivery:' AND key < 'agent-delivery;' "
                          "AND json_extract(value,'$.status')='queued'" + (" AND json_extract(value,'$.runId')=?" if run_id else ""),
                          (run_id,) if run_id else ()).fetchall()
    return {row[0]: json.loads(row[1]) for row in rows}


def resume_queued(broker, root):
    """After a restart: follow every message still queued behind a turn (their threads died with the old service), and
    write down what became of those whose turn ended meanwhile."""
    rows = _queued(root)
    from .ui_command_bus import bus_for
    with bus_for(root).connect() as db:  # also those an earlier version queued, which kept no list
        db.execute('BEGIN IMMEDIATE')
        _list_waiting(db, rows)
    waiting = [key for key, receipt in rows.items() if receipt.get('delivery') == 'next turn' and not receipt.get('runId')]
    for key in waiting:
        _follow_next_turn(broker, root, key)
    sent = {key: receipt for key, receipt in rows.items() if receipt.get('runId')}
    if sent:
        _settle(broker, root, sent)
    return len(waiting)


def run_ended(broker, root, run_id):
    """A turn ended: its messages read delivered or failed from now on. Before, only the sender asking again by request
    id wrote that down, so 42 messages whose turn had finished still read 'queued' (8 Dec)."""
    rows = _queued(root, run_id)
    if rows:
        _settle(broker, root, rows)


def _settle(broker, root, rows):
    import logging
    import threading
    import time

    def settle():
        for pause in (0, 125):  # Native sends a correction the turn never took as the next message within two minutes
            if not rows:
                return
            time.sleep(pause)
            for key, receipt in list(rows.items()):
                try:
                    receipt = _refresh_delivery(broker, receipt, root)
                    _save_delivery(root, key, receipt)
                except Exception:  # noqa: BLE001 - the next read of the receipt looks again
                    logging.getLogger('neyvia.agents').exception('message %s could not be settled', key[-12:])
                    rows.pop(key)
                    continue
                if receipt.get('status') != 'queued':
                    rows.pop(key)
    threading.Thread(target=settle, name='agent-message-settle', daemon=True).start()


def _refresh_delivery(broker, receipt, root=None):
    if receipt['status'] == 'queued' and receipt.get('delivery') == 'next turn' and root is not None:
        receipt = _dispatch_next(broker, root, receipt)
    if receipt['status'] != 'queued' or not receipt.get('runId'):
        return receipt
    from .connected_sessions.broker import _epoch
    run = broker.get_run(receipt['runId'])
    receipt['run'] = run
    ack = receipt.get('acknowledgement') or {}
    if (receipt.get('delivery') == 'steered' and ack.get('id') and run.get('state') not in ACTIVE
            and run.get('app') == 'neyvia' and not ack.get('beforeStart')):
        # Native hands a correction the turn ended without taking to the chat as its next message (run steer-<id>).
        try:
            follow = broker.get_run('steer-' + ack['id'])
        except Exception:  # noqa: BLE001 - not resent (yet)
            follow = None
        if follow:
            receipt.update(runId=follow['runId'], delivery='new turn', resentAfter=run['runId'])
            return _refresh_delivery(broker, receipt, root)
        import time
        ended = _epoch(run.get('updatedAt')) or 0
        if run.get('state') != 'cancelled' and time.time() - ended < 120:
            return receipt  # the turn just ended; Native is about to send the correction as the next message
    if receipt.get('delivery') == 'steered' and ack.get('id') and run.get('app') == 'claude-code' and not ack.get('beforeStart'):
        # Claude Code says for each correction whether it began on it, and the turn's end names the ones it did not.
        left = next((row for row in run.get('notTaken') or [] if row.get('id') == ack['id']), None)
        if left and left.get('next') and root is not None:
            from .ui_command_bus import bus_for
            again = bus_for(root).get(left['next']) or {}
            receipt.update(runId=again.get('runId') or receipt['runId'], resentAfter=run['runId'])
            if again.get('runId'):
                receipt['delivery'] = again.get('delivery') or 'new turn'
                return _refresh_delivery(broker, receipt, root) if again['runId'] != run['runId'] else receipt
            if again.get('status') == 'failed':
                receipt.update(status='failed', error=again.get('error'))
            return receipt
        if left:
            receipt.update(status='failed', error='The turn ended before the agent began on this message, so it was not delivered.')
            return receipt
        if run.get('state') not in ACTIVE:
            receipt.update(status='delivered', acknowledgement={'runId': run['runId'], 'state': run['state']})
            return receipt
    steer = run.get('lastSteer') or {}
    if run.get('state') in {'interrupted', 'cancelled'} and (
            receipt.get('delivery') == 'new turn' and run.get('lastActivityAt')
            or receipt.get('delivery') == 'steered' and steer.get('delivery') == 'accepted'
            and (_epoch(steer.get('at')) or 0) >= (_epoch(receipt.get('at')) or float('inf'))):
        # Cut off or stopped after the chat had the message and was working on it: that turn did not finish, but the
        # message arrived. A correction counts once the turn took it or a later one.
        receipt.update(status='delivered', acknowledgement={'runId': run['runId'], 'state': run['state'],
                                                            'at': run.get('lastActivityAt') or steer.get('at'), 'by': 'turn started'})
    elif run.get('state') in {'failed', 'interrupted', 'cancelled'}:
        receipt.update(status='failed', error=run.get('error') or 'The destination turn ended without delivery confirmation')
    elif (run.get('delivery') or {}).get('status') == 'accepted':
        receipt.update(status='delivered', acknowledgement=run['delivery'])
    elif (receipt.get('delivery') == 'steered' and ack.get('id') and run.get('state') in ACTIVE
          and (run.get('lastSteer') or {}).get('id') == ack['id'] and (run.get('lastSteer') or {}).get('delivery') == 'accepted'):
        # The model's next step took the queued correction (broker.steer_applied); no need to wait for the turn to end.
        receipt.update(status='delivered', acknowledgement=dict(run['lastSteer']))
    elif (receipt.get('delivery') == 'new turn' and not run.get('delivery') and not run.get('waiting')
          and run.get('state') in {'running', 'waiting_approval', 'waiting_input'} and run.get('lastActivityAt')):
        # The app is working on the turn this message opened: it has the message. Before, a new turn read 'queued'
        # until it finished, so a 20-minute turn looked undelivered for 20 minutes (44 'queued' sends in 3 days).
        receipt.update(status='delivered', acknowledgement={'runId': run['runId'], 'state': run['state'],
                                                            'at': run['lastActivityAt'], 'by': 'turn started'})
    elif run.get('state') == 'completed' and not run.get('delivery'):
        if receipt.get('delivery') == 'steered' and (receipt.get('acknowledgement') or {}).get('delivery') == 'queued':
            page = broker.read(receipt['to'], limit=200)
            before = set(receipt.get('beforeItems') or [])
            # A steer folded into a queued turn's first message (broker beforeStart) is delivered by that message,
            # which carries "Correction before start:" and the text; the turn's lastSteer may since have moved on.
            folded = ((receipt.get('acknowledgement') or {}).get('beforeStart') is True
                      and any((row or {}).get('text') == receipt['text'] for row in run.get('correctionsBeforeStart') or []))
            marker = 'Correction before start:' + ('\n' + receipt['text'] if receipt['text'] else '')
            rows = [item for item in page.get('items') or [] if item.get('id') not in before
                    and item.get('kind') == 'user' and (marker in _text(item) if folded else _text(item) == receipt['text'])]
            if len(rows) != 1 or not folded and (rows[0].get('data') or {}).get('steerDelivery') != 'accepted':
                receipt.update(status='uncertain', error='The turn ended without confirming that its queued message was applied; it has not been resent')
                return receipt
        # A natural completion proves the admitted turn ran. A failed turn is
        # never promoted just because its user row was optimistically projected.
        receipt.update(status='delivered', acknowledgement={'runId': run['runId'], 'state': 'completed'})
    return receipt


def deliver_chat(service, target, text, *, broker=None, sender=None, request_id=None,
                 action='message', wait=0, via=None, options=None):
    """One durable send intent, one transport attempt, truthful acknowledgement.

    A duplicate pending/uncertain intent is inspected, never resent. The caller
    can read the same request after a timeout or restart. No locks span IO.
    """
    import hashlib
    import time
    import uuid
    from .agent_message_authority import admit
    from .connected_sessions.authors import current_sender, display_name
    from .connected_sessions.broker import ConnectedError
    from .ui_command_bus import bus_for, now
    principal = current_sender(sender)
    if action not in {'message', 'ask', 'steer', 'stop'}:
        raise ValueError('Use message, ask, steer or stop')
    if not isinstance(text, str) or not text.strip() or len(text) > MESSAGE_MAX:
        raise ValueError(f'Write the message (1 to {MESSAGE_MAX:,} characters)')
    if type(wait) is not int or not 0 <= wait <= WAIT_MAX:
        raise ValueError(f'waitSeconds is 0-{WAIT_MAX}')
    request_id = request_id or uuid.uuid4().hex
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 160:
        raise ValueError('requestId is 1-160 characters')
    broker = broker or service.broker()
    from .agent_message_authority import message_sender, resolve_destination
    principal = message_sender(broker, principal)
    target = resolve_destination(broker, target)  # a helper's pending id continues its real thread
    root = service.bus.root if hasattr(service, 'bus') else service.root
    # Scope, Stop and denials apply even to an idempotent replay. Stop itself
    # may be repeated against a stopped owned worker to inspect its receipt.
    # Only stop is control. A steer is a message aimed at the running turn, which any message to a running chat
    # already does, so refusing a "steer" from anyone who may message protected nothing (8 Dec).
    hold = admit(broker, target, sender=principal, requested=target, control=action == 'stop', observe=action == 'stop') == 'hold'
    if hold:
        receipt_note = 'The chat is waiting for a person (an approval or a question); the message goes in when that turn ends.'
    else:
        receipt_note = None
    if action == 'stop':
        from .agent_message_authority import same_team
        same_team(broker, target, principal, control=True)
    key = _delivery_key(principal, request_id)
    fingerprint = hashlib.sha256(json.dumps([target, text, action, via, options], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    bus = bus_for(root)
    with bus.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        found = db.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()
        if found:
            receipt = json.loads(found[0])
            if receipt['fingerprint'] != fingerprint:
                raise ValueError('requestId was already used for different message bytes or destination')
            fresh = False
        else:
            receipt = {'schema': 'neyvia.agent-delivery.v1', 'requestId': request_id,
                       'sender': _sender_key(principal), 'author': principal.author,
                       'to': target, 'text': text, 'action': action, 'fingerprint': fingerprint,
                       'via': via, 'displaySender': display_name(principal),
                       'status': 'pending', 'at': now()}
            receipt['order'] = _next_order(db)
            db.execute('INSERT INTO state(key,value) VALUES (?,?)', (key, json.dumps(receipt)))
            fresh = True
    if fresh:
        try:
            try:
                before = broker.read(target, limit=200)
            except ConnectedError as exc:
                # The transcript baseline only helps match the reply later. A slow read ("The app did not answer
                # (read) in time") happens before anything is sent, so it must not turn the send into 'uncertain'
                # (2 of them in 3 days). Without a baseline, an ambiguous reply match is reported as no reply yet.
                if exc.code not in {'adapter_timeout', 'rpc_timeout', 'adapter_busy'}:
                    raise
                before = {'items': []}
                receipt['baseline'] = 'unavailable: ' + exc.message
            receipt['beforeItems'] = [item['id'] for item in before.get('items') or [] if item.get('id')]
            receipt['beforeSeq'] = max((int(item.get('seq') or 0) for item in before.get('items') or []), default=0)
            first = True
            if action != 'stop' and _sent_before(broker, root, receipt):
                with _dispatch_lock(_chat_of(broker, target)):
                    first = _earlier_first(broker, root, receipt, join=not hold)
            run = broker.latest_run(target)
            if action == 'stop':
                if not run or run.get('state') not in ACTIVE or broker._active_live(run['runId']) is None:
                    raise ConnectedError('run_not_owned', 'There is no live worker owned by this Neyvia host to stop; inspect the owning app', 409)
                stopped = broker.stop(run['runId'])
                receipt.update(runId=run['runId'], run=stopped, status='queued', delivery='stop requested')
            elif not first:
                # Messages reach a chat in the order they were sent: an earlier one still waits, so this one waits too.
                if options is not None:
                    receipt['options'] = options
                receipt.update(status='queued', delivery='next turn', runId=None, queuedAt=now(),
                               after=run['runId'] if run and run.get('state') in ACTIVE else None)
                if receipt_note:
                    receipt['note'] = receipt_note
            elif run and run.get('state') in ACTIVE:
                if options is not None:
                    receipt['options'] = options
                if not _steer_or_queue(broker, target, run, text, action, receipt, principal, hold=hold) and receipt_note:
                    receipt['note'] = receipt_note
            else:
                # An idle chat has no turn to steer: a steer starts its next turn like a message (8 Dec: it was refused).
                # Broker owns foreign-desktop routing, writer exclusion and the
                # original provider/model. Do not start a competing harness.
                from .connected_sessions.registry import parse_session_id
                parsed = parse_session_id(target)
                summary = broker.require_summary(target)
                from . import claude_code_host as host
                if (parsed[0] == 'claude-code' and summary.live_owner in {'app', 'cli'}
                        and (host._links.get(parsed[2]) or {}).get('adhoc')):
                    receipt.update(transport='claude-mod', status='queued', delivery='inbox',
                                   runId=run.get('runId') if run else None)
                else:
                    try:
                        result = broker.send(target, text, key.removeprefix('agent-delivery:'), options, sender=principal)
                        receipt.update(runId=result['runId'], run=result, status='queued', delivery='new turn')
                    except ConnectedError as exc:
                        # A turn started between the look and the send (another sender, a resumed helper): the message
                        # joins that turn or waits for it, instead of "session_busy; nothing was sent".
                        busy = broker.latest_run(target) if exc.code == 'session_busy' else None
                        if not busy or busy.get('state') not in ACTIVE:
                            raise
                        if options is not None:
                            receipt['options'] = options
                        _steer_or_queue(broker, target, busy, text, action, receipt, principal)
            _save_delivery(root, key, receipt)
            if receipt.get('delivery') == 'next turn':
                _follow_next_turn(broker, root, key)
        except Exception as exc:
            receipt.update(status='uncertain' if getattr(exc, 'code', '') in UNCONFIRMED else 'failed', error=str(exc)[:400])
            extra = getattr(exc, 'extra', None) or {}
            if extra.get('next'):
                receipt['next'] = extra['next']
            if extra.get('runId') and not receipt.get('runId'):
                receipt['activeRunId'] = extra['runId']
            _save_delivery(root, key, receipt)
    deadline = time.monotonic() + wait
    while receipt['status'] in {'queued', 'delivered'}:
        if action == 'stop':
            current = broker.get_run(receipt['runId'])
            receipt['run'] = current
            # A request to interrupt is not confirmation that the process ended.
            _observe_stop(receipt, current)
        elif receipt.get('transport') == 'claude-mod':
            receipt = bus.get(key)
        else:
            receipt = _refresh_delivery(broker, receipt, root)
        if action == 'ask' and receipt['status'] == 'delivered':
            receipt['exchange'] = reply_for(broker, receipt)
        ready = receipt['status'] != 'queued' and (action != 'ask' or receipt.get('exchange', {}).get('replied'))
        if ready or time.monotonic() >= deadline:
            break
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    # A success event is minted only after acknowledgement. Replays retain it.
    if receipt['status'] == 'delivered' and not receipt.get('eventId') and action != 'stop':
        payload = {'from': display_name(principal), 'author': principal.author,
                         'sender': {'identity': principal.identity, 'channel': principal.channel}, 'to': target,
                         'via': via, 'delivery': receipt['delivery'], 'requestId': request_id, 'at': now()}
        with bus.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            saved = json.loads(db.execute('SELECT value FROM state WHERE key=?', (key,)).fetchone()[0])
            receipt['eventId'] = saved.get('eventId') or int(db.execute(
                'INSERT INTO events(ts,action,payload) VALUES(?,?,?)',
                (now(), 'agents.message.sent', json.dumps(payload))).lastrowid)
            db.execute('UPDATE state SET value=? WHERE key=?', (json.dumps(receipt), key))
        with bus.changed:
            bus.changed.notify_all()
    if fresh or receipt['status'] != 'pending':
        _save_delivery(root, key, receipt)
    public = {k: v for k, v in receipt.items() if k not in {'text', 'beforeItems', 'fingerprint', 'sender', 'order'}}
    public['writer'] = {'identity': receipt['sender'][1], 'channel': receipt['sender'][2], 'author': receipt['sender'][0]}
    if receipt['status'] == 'queued' and not public.get('error'):
        # Not delivered yet is not a failure: without this the tool receipt read "Tool reported failure" and callers
        # resent under a new requestId, duplicating the message (7 Dec, lead -> Heist mod chat via pack_inbox).
        public['message'] = queued_words(receipt, target)
    elif receipt['status'] in {'failed', 'uncertain'} and receipt.get('error'):
        public['message'] = receipt['error']
    # Accepted (queued) is a success for the caller: Neyvia holds the message and delivers it once. `delivered` says
    # whether the recipient has it yet; `status` is the one state (delivered, queued, failed, uncertain).
    return {'ok': receipt['status'] in {'delivered', 'queued'}, 'delivered': receipt['status'] == 'delivered', **public,
            'displaySender': display_name(principal),
            'receipt': {k: public.get(k) for k in ('schema', 'requestId', 'status', 'runId', 'acknowledgement', 'eventId')},
            'session': target}


def queued_words(receipt, target):
    """Where a queued message is and when it goes in, plus how to read it later. One sentence per fact."""
    follow = ('Do not resend it; read its state with agents.deliveries(to=' + json.dumps(target) + ', requestId='
              + json.dumps(receipt.get('requestId')) + '), or repeat this call with the same requestId.')
    run = receipt.get('run') or {}
    if receipt.get('delivery') == 'next turn' and not receipt.get('after'):
        return 'Queued: an earlier message to this chat has not gone in yet, and this one follows it. ' + follow
    if receipt.get('delivery') == 'next turn':
        return ('Queued: the chat is in a step that cannot take a message, so it goes in as the chat\'s next turn the moment '
                'turn ' + str(receipt.get('after')) + ' ends. A Stop of that turn drops it. ' + follow)
    if receipt.get('delivery') == 'steered':
        return 'Queued in the running turn: the model reads it at its next step. ' + follow
    if receipt.get('delivery') == 'inbox':
        return 'Queued in that chat\'s Neyvia inbox: it reads it at its next tool call or turn. ' + follow
    waiting = (run.get('waiting') or {}).get('reason')
    if waiting == 'elsewhere':
        return 'Queued: the chat is busy in another app; the message goes in when that app lets go of it. ' + follow
    if waiting == 'capacity':
        return 'Queued: the model is at capacity; Neyvia retries in the same chat on its own. ' + follow
    if run.get('state') == 'queued':
        return 'Queued: the turn waits for room on this PC and starts on its own. ' + follow
    return 'Accepted: the turn with this message is starting; the app has not shown work on it yet. ' + follow
