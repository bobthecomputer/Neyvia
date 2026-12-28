"""Confirmed choices, scoped to a connected chat; never replays a consumed approval."""
import threading
from pathlib import Path
from datetime import datetime, timezone
from ..agent_questions import _lock, _exclusive_job_lock, _read, _write, list_questions, _RELATIVE_PATH
from ..shown_text import shown, shown_request
from ..state_recovery import database_address

# Every chat read asks for its answers; a sidebar page reads 20 chats at once and each waited for the cross-process
# store lock just to read two unchanged files (2 Nov sidebar sample: ~11 s of thread time). A file is read again,
# under its locks, only when its size or change time moved; writers still replace it under the same locks.
_kept: dict[str, tuple[tuple[int, int, int], object]] = {}
_kept_lock = threading.Lock()


def _stamp(path: Path):
    try:
        status = path.stat()
    except FileNotFoundError:
        return (0, -1, 0)  # no file yet is also a state to keep
    return (status.st_mtime_ns, status.st_size, status.st_ino)  # a replaced file is a new file


def _unchanged(path: Path, load):
    stamp, key = _stamp(path), str(path)
    with _kept_lock:
        kept = _kept.get(key)
    if kept and kept[0] == stamp:
        return kept[1]
    value = load()
    if _stamp(path) == stamp:  # unchanged while it was read
        with _kept_lock:
            _kept[key] = (stamp, value)
    return value


def _answers_file(path: Path):
    def load():
        with _lock(path), _exclusive_job_lock(path):
            return _read(path)
    return _unchanged(path, load)


def public_answer(request, response, at=None):
    request = shown_request(request)
    secret = {q.get("id") for q in request.get("questions", []) if q.get("isSecret")}
    answers = {key: "Private answer saved" if key in secret else shown(value) for key, value in response.get("answers", {}).items()}
    return {"requestId": request["requestId"], "at": at or datetime.now(timezone.utc).isoformat(),
            **({"runId": request["runId"]} if request.get("runId") else {}),
            "kind": "question" if request.get("questions") else "approval",
            "data": {"title": request.get("title"), "command": request.get("command"),
                     "questions": request.get("questions", []), "decision": response.get("decision"), "answers": answers,
                     # Neyvia answered while Paul was away (waiting_agents): the card says so and why.
                     **({"answeredBy": "neyvia", "settledBecause": str(response.get("settledBecause") or "")[:900]}
                        if response.get("answeredBy") == "neyvia" else {})}}


def record_answer(root, session_id, request, response):
    if not session_id or not request or not request.get("requestId"):
        return
    from ..neyvia_notify import notifier
    notifier(root).resolve(request_id=request["requestId"], session_id=session_id)
    path = Path(root) / ".agent_control" / "connected_answers.json"
    receipt = {"sessionId": session_id, **public_answer(request, response)}
    with _lock(path), _exclusive_job_lock(path):
        rows = _read(path)
        identity = (session_id, receipt.get("runId"), receipt["requestId"])
        rows = [row for row in rows if (row.get("sessionId"), row.get("runId"), row.get("requestId")) != identity]
        _write(path, [*rows, receipt])


def answer_receipts(root, session_id):
    path = Path(root) / ".agent_control" / "connected_answers.json"
    saved = {(row.get("runId"), row["requestId"]): {key: value for key, value in row.items() if key != "sessionId"}
             for row in _answers_file(path) if row.get("sessionId") == session_id and row.get("requestId")}
    if str(session_id).startswith("external:neyvia:"):
        cid = str(session_id).split(":")[-1]
        from .neyvia import pending_request_for
        for row in _unchanged(Path(root) / _RELATIVE_PATH, lambda: list_questions(root, pending_only=False)):
            if row.get("status") == "answered" and cid in (row.get("sessionId"), row.get("conversationId")):
                request = pending_request_for(row)
                receipt = public_answer(request, {"answers": {request["requestId"]: row.get("answer", "")}}, row.get("answeredAt"))
                # A question answer is not an approval. Legacy rows did not
                # record who answered, so do not attribute them to the user.
                provenance = row.get("answeredBy") if row.get("answeredBy") in {"neyvia", "user"} else "unknown"
                receipt["data"].update(answeredBy=provenance, settledBecause=row.get("settledBecause") or None)
                # Durable Neyvia questions have their own distinct IDs, including
                # when the person answered one during a later turn.
                identity = next((key for key in reversed(saved) if key[1] == request["requestId"]), (None, request["requestId"]))
                existing = saved.get(identity)
                if existing:
                    receipt = {**existing, "data": {**existing.get("data", {}), **receipt["data"]}}
                saved[identity] = receipt
    return sorted(saved.values(), key=lambda row: row.get("at") or "")


def mod_message_events(root, session, *, ack=None, turn_id=None, failed=None):
    """Durable foreign-Claude inbox, acknowledged only after its prompt hook returns.

    These are model context notes with explicit writers, not fabricated user
    transcript rows. Merely polling the inbox does not acknowledge delivery.
    """
    import json
    from ..ui_command_bus import bus_for, now
    from .authors import display_name, Sender
    from .registry import parse_session_id
    bus = bus_for(root)
    events = []
    acknowledge = set((ack or '').split(','))
    refused = set((failed or '').split(','))
    with bus.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute("SELECT key,value FROM state WHERE key GLOB 'agent-delivery:*' "
                          "AND json_extract(value,'$.transport')='claude-mod' AND json_extract(value,'$.status')='queued' ORDER BY json_extract(value,'$.at'),key").fetchall()
        for key, saved in rows:
            receipt = json.loads(saved)
            parsed = parse_session_id(receipt['to'])
            if not parsed or parsed[0] != 'claude-code' or parsed[2] != session:
                continue
            if not _mod_destination_ready(root, receipt):
                receipt.update(status='failed', error='The destination was stopped or is awaiting a person; the queued message was not admitted')
                db.execute('UPDATE state SET value=? WHERE key=?', (json.dumps(receipt), key))
                continue
            message_id = key.removeprefix('agent-delivery:')
            if message_id in refused and receipt['status'] == 'queued':
                receipt.update(status='failed', error='Claude Code refused the message prompt; nothing was delivered')
                db.execute('UPDATE state SET value=? WHERE key=?', (json.dumps(receipt), key))
            if message_id in acknowledge and receipt['status'] == 'queued' and isinstance(turn_id, str) and turn_id:
                receipt.update(status='delivered', acknowledgement={'via': 'claude-mod', 'messageId': message_id,
                               'providerTurnId': turn_id, 'at': now()})
                if not receipt.get('eventId'):
                    principal = Sender(*receipt['sender'])
                    payload = {'from': display_name(principal), 'author': principal.author,
                               'sender': {'identity': principal.identity, 'channel': principal.channel}, 'to': receipt['to'],
                               'delivery': receipt['delivery'], 'requestId': receipt['requestId'], 'at': now()}
                    receipt['eventId'] = int(db.execute('INSERT INTO events(ts,action,payload) VALUES(?,?,?)',
                        (now(), 'agents.message.sent', json.dumps(payload))).lastrowid)
                db.execute('UPDATE state SET value=? WHERE key=?', (json.dumps(receipt), key))
            if receipt['status'] == 'queued':
                principal = Sender(*receipt['sender'])
                events.append({'id': message_id, 'kind': 'message', 'text': receipt['text'], 'from': display_name(principal),
                               'author': principal.author, 'sender': {'identity': principal.identity, 'channel': principal.channel},
                               'durable': True})
    return events[:20]


def _mod_destination_ready(root, receipt):
    if receipt.get('author') == 'person':
        return True  # A fresh authenticated person message is an explicit continuation.
    from ..agent_message_authority import plan_destination
    if not plan_destination(root, receipt['to']):
        return False
    import json
    import sqlite3
    path = Path(root).resolve() / '.agent_control' / 'connected_chats.sqlite3'
    try:
        with sqlite3.connect(database_address(path), uri=True, timeout=10) as db:
            saved = db.execute('SELECT data FROM connected_session_runs WHERE session_key=? ORDER BY rowid DESC LIMIT 1',
                               (receipt['to'],)).fetchone()
        run = json.loads(saved[0]) if saved else None
        return bool(run and not run.get('stopSource') and not run.get('pendingRequest')
                    and run.get('state') not in {'cancelled', 'waiting_input', 'waiting_approval'})
    except (OSError, sqlite3.Error, ValueError):
        return False


def mod_message_reply(root, body):
    """Bind the plugin's actual turn.complete answer to its acknowledged inputs."""
    import json
    from ..ui_command_bus import bus_for, now
    from .registry import parse_session_id
    session, turn = body.get('session'), body.get('turnId')
    ids, answer, reason = body.get('messageIds'), body.get('answer'), body.get('reason')
    if (not isinstance(session, str) or not session or not isinstance(turn, str) or not turn
            or not isinstance(ids, list) or not 1 <= len(ids) <= 20
            or any(not isinstance(key, str) or len(key) != 64 or any(c not in '0123456789abcdef' for c in key) for key in ids)
            or len(set(ids)) != len(ids) or not isinstance(answer, str) or len(answer) > 100000
            or reason not in {'answer', 'aborted', 'refusal', 'error'}):
        raise ValueError('Invalid Claude Code message reply')
    bus = bus_for(root)
    with bus.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        saved = []
        for key in ids:
            found = db.execute('SELECT value FROM state WHERE key=?', ('agent-delivery:' + key,)).fetchone()
            receipt = json.loads(found[0]) if found else {}
            parsed = parse_session_id(receipt.get('to'))
            if (not parsed or parsed[0] != 'claude-code' or parsed[2] != session
                    or receipt.get('status') != 'delivered' or receipt.get('transport') != 'claude-mod'
                    or (receipt.get('acknowledgement') or {}).get('providerTurnId') != turn):
                raise ValueError('Reply is not bound to the acknowledged Claude Code turn')
            reply = {'turnId': turn, 'text': answer, 'reason': reason}
            if receipt.get('reply') and receipt['reply'] != reply:
                raise ValueError('This Claude Code turn already has a different reply')
            receipt.update(reply=reply, repliedAt=receipt.get('repliedAt') or now())
            saved.append(('agent-delivery:' + key, receipt))
        for key, receipt in saved:
            db.execute('UPDATE state SET value=? WHERE key=?', (json.dumps(receipt), key))
    return {'ok': True, 'turnId': turn, 'messageIds': ids}
