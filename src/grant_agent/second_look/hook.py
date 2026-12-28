"""Claude Code Stop parity, including sessions launched outside Neyvia.

Callable as a standard Stop hook or from the Neyvia mod's existing classic.Stop
endpoint. State is keyed by the last real user turn, not stop_hook_active, so a
coach round can precede the single Second look round without a loop.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import sqlite3
import time
from pathlib import Path

from ..state_recovery import database_address
from .engine import Capture, check, grade_next, unfinished
from .sources import claude_turns
from .store import Store, identity


def stop(root, body):
    if os.environ.get('NEYVIA_SECOND_LOOK_CHILD') == '1':
        return {}
    store = Store(root)
    if not store.settings()['enabled']:
        return {}
    # Broker-owned sessions already run the same check after their coach. Never double-review them in a plugin.
    run_id = body.get('run') or os.environ.get('NEYVIA_RUN_ID')
    run_database = Path(root)/'.agent_control/connected_chats.sqlite3'
    if run_id and run_database.exists():
        with sqlite3.connect(database_address(run_database), uri=True) as db:
            managed = db.execute("SELECT 1 FROM connected_session_runs WHERE run_id=? AND state IN ('queued','running','waiting_approval','waiting_input')", (run_id,)).fetchone()
        if managed:
            return {}
    raw = str(body.get('transcript_path') or body.get('transcriptPath') or '')
    session = str(body.get('session_id') or body.get('session') or '')
    if not raw and session and all(c.isalnum() or c in '-_.' for c in session):
        matches = list((Path.home()/'.claude/projects').glob('*/'+session+'.jsonl'))
        raw = str(matches[0]) if len(matches) == 1 else ''
    if not raw:
        return {}
    path = Path(raw).resolve()
    # The local mod may name only its own Claude transcript, never another local file.
    try:
        path.relative_to((Path.home()/'.claude/projects').resolve())
    except ValueError:
        return {}
    if path.suffix != '.jsonl' or (session and path.stem != session):
        return {}
    turns = list(claude_turns(path, include_harness=True))
    if not turns:
        return {}
    turn = turns[-1]
    key = 'claude-stop:' + identity(path.stem + turn['timestamp'] + turn['request'])
    session = 'claude-stop:' + path.stem
    from ..connected_sessions.claude_items import session_identity
    session = session_identity(path.stem)
    with store.db() as db:
        db.execute('CREATE TABLE IF NOT EXISTS hook_rounds (id TEXT PRIMARY KEY, coach INTEGER NOT NULL DEFAULT 0, reviewed INTEGER NOT NULL DEFAULT 0)')
        db.execute('INSERT OR IGNORE INTO hook_rounds(id) VALUES (?)', (key,))
        state = dict(db.execute('SELECT * FROM hook_rounds WHERE id=?', (key,)).fetchone())
    draft = str(turn['prev'] or body.get('last_assistant_message') or body.get('lastMessage') or '')
    if state['reviewed']:
        record = store.turn(key)
        if record and record.get('fire'):
            from .turn import change_summary
            from .receipts import bind
            record.update(final=draft, finalAt=turn.get('replyTimestamp'), revised=bool(draft and draft != record['draft']),
                          changes=change_summary([f for f in turn['facts'] if f['id'] not in record.get('receiptIds', [])]),
                          finalClaims=bind(draft, turn['facts']))
            record['unresolvedClaims'] = [c['text'] for c in record['finalClaims'] if not c['bound'] and not c['unknown']]
            if record['unresolvedClaims']:
                record['explanation'] = 'It took a second look, but some claims still have no matching check.'
            store.put(record)
        return {}
    capture = Capture()
    capture.items['final'] = {'id': 'final', 'kind': 'assistant', 'data': {'text': draft}}
    capture.order = ['final']
    capture.facts = lambda: turn['facts']
    follow = unfinished(capture, [turn['request']])
    if follow:
        with store.db() as db:
            if state['coach']:
                db.execute('UPDATE hook_rounds SET reviewed=1 WHERE id=?', (key,))
                return {}
            db.execute('UPDATE hook_rounds SET coach=1 WHERE id=?', (key,))
        return {'decision': 'block', 'reason': follow}
    # Claim the review before invoking a model: concurrent Stop deliveries cannot spend a second round.
    with store.db() as db:
        changed = db.execute('UPDATE hook_rounds SET reviewed=1 WHERE id=? AND reviewed=0', (key,)).rowcount
    if not changed:
        return {}
    pending = store.pending(session)
    record = check(root, session=session, turn_id=key, requests=[turn['request']], draft=draft, facts=turn['facts'])
    if record.get('fire'):
        record['draftAt'] = turn.get('replyTimestamp')
        store.put(record)
    if pending and pending['id'] != key:
        threading.Thread(target=grade_next, args=(root, session, turn['request'], pending), name='second-look-stop-grade', daemon=True).start()
    return {'decision': 'block', 'reason': record['continuation']} if record.get('fire') else {}


def main():
    try:
        body = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace') or '{}')
        root = Path(os.environ.get('NEYVIA_SECOND_LOOK_ROOT') or Path(__file__).resolve().parents[3])
        value = stop(root, body)
        if value:
            print(json.dumps(value))
    except (OSError, ValueError, RuntimeError):
        # Advisory failure is never permission to trap a user in Stop.
        pass


if __name__ == '__main__':
    main()
