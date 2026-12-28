"""Keep agent checks in the existing hidden harness inventory, with direct chat access."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path

from .main_chat import state
from .ui_command_bus import bus_for


def check_request(request_id):
    return bool(re.search(r'(?:^|[-_:])(proof|live-new|live-send|real-request|worker-check|chat-work)(?:[-_:]|$)', str(request_id or '')))


def protected(root, row, main=None):
    # Never reclassify the owner's main chat or game lanes from a later proof send.
    folder = row.get('cwd') or row.get('workspaceRoot')
    main = state(root) if main is None else main
    # A game lane is a folder that holds a playable build's receipt.
    return (row.get('id') == (main.get('sessionId') or main.get('id'))
            or bool(folder) and Path(folder, 'PLAYABLE.json').is_file())


def remember(broker, row, request_id):
    if not row.get('id') or protected(broker.root, row):
        return False
    bus = bus_for(broker.root)
    saved = bus.get('sessions', {}).get(row['id'], {})
    if not saved.get('checkRequestId'):
        bus.update('sessions', {row['id']: {**saved, 'origin': 'neyvia-harness', 'checkRequestId': request_id}})
    return True


def classify(broker, row, facts=None):
    """``facts`` from classify_facts() lets one listing classify every row from one read of the state."""
    if facts is None:
        facts = classify_facts(broker, [row])
    saved = facts['sessions'].get(row['id'], {})
    check = row.get('origin') == 'neyvia-harness' or bool(saved.get('checkRequestId'))
    if not check:  # remember() refuses the main chat and game lanes, so only a candidate costs a disk look
        first = facts['first'].get(row['id'])
        if first and str(first.get('startedAt') or '') >= facts['since'] and check_request(first.get('runId')):
            check = remember(broker, row, first['runId'])
    return {**row, 'origin': 'neyvia-harness'} if check else row


def classify_facts(broker, rows):
    """Read once per listing: per row this was five state reads, ~100 ms each on a 331-chat sidebar."""
    bus = bus_for(broker.root)
    since = bus.get('checks:since')
    if not since:
        since = datetime.now(timezone.utc).isoformat()
        bus.put('checks:since', since)
    sessions = bus.get('sessions', {})
    pending = [row['id'] for row in rows if row.get('origin') != 'neyvia-harness'
               and not sessions.get(row['id'], {}).get('checkRequestId')]
    return {'since': since, 'sessions': sessions, 'first': broker.store.first_many(pending)}


def list_sessions(broker, body, *, observe=True):
    """Filter before paging; hidden checks remain available by ID and includeHarness. ``limit`` None: every chat."""
    limit, start = body.get('limit', 100), int(body.get('offset', 0))
    result = broker.list_sessions(query=str(body.get('query') or ''), app=str(body.get('app') or ''),
        category=str(body.get('category') or ''), include_archived=bool(body.get('includeArchived')),
        include_harness=True, limit=None, offset=0, observe=False)
    listed = result.get('sessions', [])
    facts = classify_facts(broker, listed)
    rows = [row for row in (classify(broker, row, facts) for row in listed)
            if body.get('includeHarness') or row.get('origin') != 'neyvia-harness']
    page = rows[max(0, start):] if limit is None else rows[max(0, start):max(0, start) + max(1, min(int(limit), 500))]
    if observe:
        for row in page:
            summary = broker.find_summary(row['id'], refresh=False)
            if summary:
                row.update(broker.sidebar_observation(summary, cached=True))
    end = max(0, start) + len(page)
    return {**result, 'sessions': page, 'total': len(rows), 'nextOffset': end if end < len(rows) else None}
