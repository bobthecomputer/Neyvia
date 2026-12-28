"""Server-side destination decisions for messages from non-person senders."""
from __future__ import annotations


def sender_session(broker, sender):
    """Resolve an exact host launcher identity, with ambiguous raw IDs refused."""
    from .connected_sessions.registry import parse_session_id
    source = sender.identity
    if parse_session_id(source) is not None:
        return source
    run = broker.store.run_binding(source.removeprefix('codex-run:'))
    if run:
        return run.get('sessionId')
    with broker.store.connect() as db:
        rows = db.execute('SELECT DISTINCT session_key FROM connected_session_runs').fetchall()
    matches = [row[0] for row in rows if parse_session_id(row[0]) and parse_session_id(row[0])[2] == source]
    if len(matches) == 1:
        return matches[0]
    if not matches and sender.channel == 'mcp':
        # Ordinary Native main chats need not have a broker-run row. The
        # gateway's launch scope is their exact saved conversation identity.
        from .neyvia_conversations import NeyviaConversationStore
        from .connected_sessions.registry import make_session_id
        from .external_chat_inventory import _host
        try:
            row = NeyviaConversationStore(broker.root).get_conversation(source)
        except (KeyError, FileNotFoundError, ValueError):
            return None
        if row.get('conversationId') == source:
            return make_session_id('neyvia', _host()['deviceId'], source)
    return None


UNKNOWN_DESTINATION = ("Use the chat's full id, external:<app>:<device>:<id>: agents.state and neyvia.activity list "
                       "it, and every send answers it as `session`.")


def resolve_destination(broker, target):
    """The canonical chat a message or a delivery read names.

    A helper's pending id (external:<app>:<device>:pending:<run>) stands for its real thread once that exists: its first
    run is the pending record, but later turns run under the real id, so looking at the pending id saw an idle chat,
    sent, and met session_busy ("nothing was sent") or a run of a different session (7 Dec). A bare provider id that
    exactly one known chat has is that chat (agents.deliveries answered "The message destination is uncertain" for
    it, 9 times in 3 days). Anything else is refused with the id to use; nothing is guessed from titles or prefixes."""
    from .connected_sessions.registry import parse_session_id
    text = str(target or '').strip()
    if not text:
        raise PermissionError('Name the destination chat. ' + UNKNOWN_DESTINATION)
    if parse_session_id(text) is not None:
        lookup = getattr(broker, '_pending_record', None)  # a broker without pending chats: the id is the chat
        pending = lookup(text) if callable(lookup) else None
        if pending:
            try:
                real = broker._pending_target(pending)
            except Exception:  # noqa: BLE001 - the pending id still stands for itself
                real = None
            if real and parse_session_id(real) is not None:
                return real
        return text
    try:
        run = broker.store.run_binding(text)
    except Exception:  # noqa: BLE001
        run = None
    if run and parse_session_id(run.get('sessionId')) is not None:
        return run['sessionId']
    with broker.store.connect() as db:
        rows = db.execute('SELECT DISTINCT session_key FROM connected_session_runs').fetchall()
    matches = {row[0] for row in rows if parse_session_id(row[0]) and parse_session_id(row[0])[2] == text}
    if len(matches) == 1:
        return matches.pop()
    if len(matches) > 1:
        raise PermissionError(f'More than one chat has the id {text!r} (one per app). ' + UNKNOWN_DESTINATION)
    raise PermissionError(f'No chat Neyvia knows has the id {text!r}. ' + UNKNOWN_DESTINATION)


def same_team(broker, canonical, sender, *, control=False):
    """Who may message or control a chat.

    Messages: any chat Neyvia knows (it runs in Neyvia's harness or calls
    Neyvia's tools, so it has a host-recorded identity) may message, and read
    the delivery/reply of, any other chat Neyvia knows on this PC. Whether the
    sender started the destination does not matter. Other PCs stay out, and
    ``admit`` still applies plan Pause/Stop, pending person decisions and
    denials.

    Control (steer/stop): only the plan's main chat or the chat that started
    the destination. A shared folder is not a team. A plan's explicit session
    mappings also cover adopted workers and workers whose recovery kept the
    same chat.
    """
    from .connected_sessions.registry import parse_session_id
    from .ui_command_bus import bus_for
    if sender.author == "person":
        return
    source = sender_session(broker, sender)
    if not source or parse_session_id(source) is None:
        raise PermissionError("The sending chat is not a chat Neyvia knows: it has no host-recorded identity")
    if not control:
        target = parse_session_id(canonical)
        if target is None:
            raise PermissionError("The message destination is not a full chat id: " + repr(str(canonical)) + ". " + UNKNOWN_DESTINATION)
        device = (getattr(broker, "host", None) or {}).get("deviceId")
        if not device or target[1] != device:
            raise PermissionError("The destination is a chat on another PC; Neyvia only connects chats on this PC")
        return
    with bus_for(broker.root).connect() as db:
        rows = db.execute("SELECT value FROM state WHERE key LIKE 'chat-work:%'").fetchall()
    import json
    assigned = False
    for saved, in rows:
        plan = json.loads(saved)
        members = {w.get('sessionId') for w in plan.get('workers', [])}
        if canonical not in members | {plan.get('mainChatId')}:
            continue
        assigned = assigned or canonical in members
        if canonical in members and source == plan.get('mainChatId'):
            return
    if assigned:
        raise PermissionError('Only the plan main chat that owns this worker may stop it; historical parentage is not authority. A message (it steers a running turn) is allowed')
    target = broker.store.first(canonical) or {}
    if target.get("parentSessionId") == source:
        return
    raise PermissionError("Only the chat that started this chat, or its plan's main chat, may stop it; "
                          "a message (it steers a running turn) is allowed")


def message_sender(broker, sender):
    """A chat keeps its writer identity across host runs and harness channels."""
    from .connected_sessions.authors import Sender
    if sender.author == 'person':
        return sender
    source = sender_session(broker, sender)
    return Sender('agent', source, sender.channel) if source else sender


def admit(broker, canonical, *, sender=None, requested=None, control=False, observe=False):
    """Check the actual destination, not a caller-supplied author or public run summary.

    This is an admission check, not a grant and not a replacement for the
    transport's own authorization. Person controls retain their normal path.
    """
    from .connected_sessions.authors import current_sender
    principal = current_sender(sender)
    if principal.author == "person":
        return
    same_team(broker, canonical, principal, control=control)
    if observe:
        return
    if not plan_destination(broker.root, canonical):
        raise PermissionError('The destination plan is paused, stopped or observational')
    from .connected_sessions.registry import parse_session_id
    from .connected_sessions.broker import _epoch
    from .connected_sessions.answers import answer_receipts

    try:
        parsed = parse_session_id(canonical)
        if parsed is None:
            raise PermissionError("The message destination is not a full chat id: " + repr(str(canonical)) + ". " + UNKNOWN_DESTINATION)
        broker._host_check(canonical)
        record = broker.store.latest(canonical)
        if record is None:
            # 19 Nov: a chat running in the Codex or Claude app, which Neyvia
            # observes but never ran, has no run record. Paul: any active chat
            # may message any other. Its observed state stands in for the run;
            # broker.send then delivers through that app or holds the message.
            observed(broker, canonical, parsed, requested)
            return
        if not isinstance(record, dict) or record.get("sessionId") != canonical or not record.get("runId"):
            raise PermissionError("The destination's durable authority is unavailable")
        if record.get("state") not in {"queued", "running", "waiting_approval", "waiting_input",
                                       "completed", "failed", "interrupted", "cancelled"}:
            raise PermissionError("The destination's state is unavailable")
        # Fuzzy title/prefix resolution can select the wrong chat. The exact
        # canonical id, raw id, or current run id are the only safe aliases.
        if not same_destination(broker, requested, canonical, parsed, record["runId"]):
            raise PermissionError("Use an exact destination identity")
        with broker._lock:
            stopping = any(live.data.get("sessionId") == canonical and live.stop_requested
                           for live in broker._live.values())
        pending = broker.stored_questions()
        if not isinstance(pending, dict):
            raise PermissionError("The destination's questions are unavailable")
        if stopping or record.get("stopSource") == "person" or record.get("state") == "cancelled":
            raise PermissionError("Not sent: the person stopped this chat's last turn, and an agent message would restart "
                                  "it. Tell the person what you wanted it to do; they can send it or restart the chat.")
        # The idle watchdog's stop (stopSource idle_watchdog) is not a person's: its lead may still message the chat.
        awaiting = (record.get("pendingRequest") or pending.get(canonical) or pending.get(parsed[2])
                    or record.get("state") in {"waiting_approval", "waiting_input"})
        if awaiting and record.get("state") in {"queued", "running", "waiting_approval", "waiting_input"}:
            # 8 Dec: a turn waiting on a person keeps the message for when it
            # ends ('hold': the caller queues it as the next turn), so nothing interrupts the person's decision and
            # nothing is refused. Stop stays possible for the owner.
            hold = not control
        elif awaiting and not control:
            raise PermissionError("Not sent: the destination is awaiting a person's decision (an approval or a "
                                  "question) and has no turn running to wait for. Send again after the person has answered.")
        else:
            hold = False
        started = _epoch(record.get("startedAt"))
        if started is None:
            raise PermissionError("The destination's authority time is unavailable")
        for answer in answer_receipts(broker.root, canonical):
            if answer.get("kind") == "approval" and (answer.get("data") or {}).get("decision") in {"deny", "cancel"}:
                at = _epoch(answer.get("at"))
                if at is None or at >= started:
                    raise PermissionError("A person denied this destination's current authority request")
        return "hold" if hold else None
    except PermissionError:
        raise
    except Exception as exc:
        raise PermissionError("The destination's authority could not be read") from exc


def same_destination(broker, requested, canonical, parsed, run_id=None):
    """Whether the id the caller wrote names this exact chat: its full id, raw id, current run id, or any id
    resolve_destination maps to it (a just-started helper's pending id, before its run record moves to the real
    thread; 8 Dec: a sibling's message to such a chat was refused "Use an exact destination identity"). Titles and
    prefixes still never match."""
    if requested is None or requested in {canonical, parsed[2], run_id}:
        return True
    try:
        return resolve_destination(broker, requested) == canonical
    except PermissionError:
        return False


def observed(broker, canonical, parsed, requested):
    """Admit a chat Neyvia sees on this PC but has never run (no run record)."""
    from .connected_sessions.broker import ConnectedError
    try:
        summary = broker.require_summary(canonical)
    except ConnectedError as exc:
        raise PermissionError("The destination is not a chat Neyvia can see on this PC: " + str(exc)) from exc
    if summary.id != canonical or not same_destination(broker, requested, canonical, parsed):
        raise PermissionError("Use an exact destination identity")
    if summary.archived:
        raise PermissionError("The destination chat is archived")
    pending = broker.stored_questions()
    if not isinstance(pending, dict):
        raise PermissionError("The destination's questions are unavailable")
    if summary.status in {"waiting_approval", "waiting_input"} or pending.get(canonical) or pending.get(parsed[2]):
        raise PermissionError("The destination is stopped or awaiting a person's decision")


def mod_call_admission(workspace, body, auth):
    """Stamp Claude's transport identity before model arguments enter CL.

    A scoped launch token cannot name another run/chat. The adhoc plugin uses
    the actual local Claude session; its typed provenance never comes from an
    action's ``from`` or ``author`` argument. Existing owner grants stay with
    the same authenticated account, in a separate interpreter slot per chat.
    """
    import hashlib
    if not isinstance(body, dict) or not isinstance(auth, dict):
        raise ValueError('Mod calls require authenticated object envelopes')
    from .connected_sessions.authors import Sender
    from .connected_sessions.claude_items import session_identity
    from .connected_sessions.registry import parse_session_id
    saved = auth.get('_neyviaModSender')
    if isinstance(saved, Sender):
        return saved, body, auth
    token = str(auth.get('sessionId') or '')
    bound_run = token.split(':', 1)[1] if token.startswith('modtoken:') else None
    claimed_run = body.get('run')
    claimed_session = str(body.get('session') or '')
    broker = workspace.broker()
    if bound_run and bound_run != 'adhoc':
        if claimed_run not in (None, '', bound_run):
            raise PermissionError('The mod token belongs to another launch')
        record = broker.store.run_binding(bound_run) or {}
        parsed = parse_session_id(record.get('sessionId'))
        if not parsed or parsed[0] != 'claude-code':
            raise PermissionError('The mod launch has no recorded Claude Code chat')
        if claimed_session not in ('', 'unscoped', parsed[2]) and not claimed_session.startswith('mcp-'):
            raise PermissionError('The mod launch belongs to another chat')
        canonical, raw = record['sessionId'], parsed[2]
    else:
        if bound_run == 'adhoc' and claimed_run not in (None, '', 'adhoc'):
            raise PermissionError('An adhoc token cannot borrow a worker launch')
        canonical, raw = session_identity(claimed_session), claimed_session
        summary = broker.require_summary(canonical)
        if summary.app != 'claude-code':
            raise PermissionError('The sending mod is not a known Claude Code chat')
    principal = Sender('agent', canonical, 'claude-plugin')
    scoped = {**auth, 'sessionId': 'modchat:' + hashlib.sha256((token + '\0' + canonical).encode()).hexdigest(),
              '_neyviaModSender': principal}
    return principal, {**body, 'session': raw, **({'run': bound_run} if bound_run else {})}, scoped


def admit_plan(broker, row, *, control=False):
    from .connected_sessions.authors import current_sender
    principal = current_sender()
    if principal.author == 'person':
        return
    source = sender_session(broker, principal)
    if source and source == row.get('mainChatId'):
        return
    if not control and source and source in {worker.get('sessionId') for worker in row.get('workers', [])}:
        return
    raise PermissionError('Only this plan team may inspect it, and only its main chat may control it')


def plan_destination(root, target):
    """A remembered parent relation cannot override a later plan Pause/Stop."""
    import json
    from .ui_command_bus import bus_for
    with bus_for(root).connect() as db:
        rows = db.execute("SELECT value FROM state WHERE key LIKE 'chat-work:%'").fetchall()
    for saved, in rows:
        row = json.loads(saved)
        for worker in row.get('workers', []):
            if worker.get('sessionId') == target:
                if worker.get('adopted') or worker.get('stopRequested') or row.get('status') in {'paused', 'stopping', 'stopped', 'denied'}:
                    return False
    return True
